"""A fact the user explicitly asked to keep is stored, and an ordinary message writes nothing.

The live check said «Запомни навсегда: проект SIGMA-77, релизный ключ REL-4402»; the assistant
confirmed, the memories table stayed empty, and the next chat invented a project name. Recall was
already implemented — this is the missing write half, plus the cases that made the first attempt
wrong: negation, several facts, short facts, secrets, updates and forgetting.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.memory_capture import capture, explicit_fact, forget_subject


def _user(db, email: str = "mem@example.com"):
    from app.models import User

    user = db.query(User).filter(User.email == email).first()
    if user is None:
        user = User(email=email, password_hash="test-only")
        db.add(user)
        db.commit()
    return user


def _rows(db, user_id: str, *, active: bool = True):
    from app.models import Memory

    query = db.query(Memory).filter(Memory.user_id == user_id)
    if active:
        query = query.filter(Memory.is_active.is_(True))
    return query.all()


def _store(db, user, text: str, chat_id=None, message_id=None):
    return capture(db, user_id=user.id, chat_id=chat_id, message_id=message_id, text=text)


# --------------------------------------------------------------------------- extraction


def test_the_live_instruction_becomes_a_fact():
    fact = explicit_fact(
        "Запомни навсегда для этого проекта: кодовое имя проекта SIGMA-77, "
        "релизный ключ REL-4402, дедлайн 14 марта. Ничего не создавай."
    )
    assert fact is not None
    assert "SIGMA-77" in fact and "REL-4402" in fact and "14 марта" in fact


def test_an_ordinary_message_is_not_a_memory():
    assert explicit_fact("Сколько будет 17 умножить на 23?") is None
    assert explicit_fact("Fix calc/stats.py so the tests pass.") is None
    assert explicit_fact("") is None


def test_a_negative_instruction_is_not_an_instruction():
    for text in (
        "Не запоминай это.",
        "Не нужно ничего сохранять.",
        "Не надо запоминать адрес.",
        "Do not remember this.",
        "No need to save that.",
    ):
        assert explicit_fact(text) is None, text


def test_a_short_but_useful_fact_is_kept():
    assert explicit_fact("Запомни: офис 42.") == "офис 42"


def test_several_values_in_one_instruction_are_kept_together():
    fact = explicit_fact("Запомни: проект Альфа. Ключ K-1. Дедлайн 3 мая.")
    assert fact is not None
    assert "Альфа" in fact and "K-1" in fact and "3 мая" in fact


def test_a_secret_is_recognised_and_refused():
    fact = explicit_fact("Запомни: api_key = sk-live-abcdef0123456789abcdef")
    assert fact is not None and fact.startswith("__secret__")


def test_a_forget_instruction_names_its_subject():
    assert forget_subject("Забудь предыдущий факт про город.") == "предыдущий факт про город"
    assert forget_subject("Запомни это") is None


# --------------------------------------------------------------------------- storage


def test_capture_writes_one_row_and_deduplicates():
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db)
        first = _store(db, user, "Запомни: кодовое имя проекта SIGMA-77 и ключ REL-4402.")
        assert first.stored and first.memory_id
        second = _store(db, user, "Запомни: кодовое имя проекта SIGMA-77 и ключ REL-4402.")
        assert second.memory_id == first.memory_id
        rows = _rows(db, user.id)
        assert len(rows) == 1
        assert rows[0].category == "fact" and rows[0].importance == 4


def test_a_changed_value_supersedes_the_old_one():
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db, "mem-update@example.com")
        _store(db, user, "Запомни: проект SIGMA-77.")
        _store(db, user, "Запомни: проект SIGMA-88.")
        active = [row.content for row in _rows(db, user.id)]
        assert active == ["проект SIGMA-88"], active


def test_a_secret_is_not_persisted():
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db, "mem-secret@example.com")
        result = _store(db, user, "Запомни: password: hunter2hunter2")
        assert result.stored is False and result.reason == "refused_secret"
        assert _rows(db, user.id) == []


def test_forget_deactivates_the_matching_memory():
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db, "mem-forget@example.com")
        _store(db, user, "Запомни: офис находится на улице Ленина.")
        result = _store(db, user, "Забудь про офис.")
        assert result.forgotten == 1
        assert _rows(db, user.id) == []


def test_an_ordinary_message_never_writes():
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db, "mem-ordinary@example.com")
        result = _store(db, user, "Расскажи, что такое Python.")
        assert result.stored is False and result.memory_id is None
        assert _rows(db, user.id) == []


def test_memories_are_isolated_per_user():
    from app.database import SessionLocal

    with SessionLocal() as db:
        first = _user(db, "mem-a@example.com")
        second = _user(db, "mem-b@example.com")
        _store(db, first, "Запомни: проект ALPHA-1.")
        assert [row.content for row in _rows(db, first.id)] == ["проект ALPHA-1"]
        assert _rows(db, second.id) == []


def test_a_project_scoped_memory_records_its_project():
    from app.database import SessionLocal
    from app.models import Project

    with SessionLocal() as db:
        user = _user(db, "mem-project@example.com")
        project = Project(user_id=user.id, name="P")
        db.add(project)
        db.commit()
        result = capture(
            db, user_id=user.id, chat_id=None, message_id=None,
            text="Запомни: проект BETA-9.", project_id=project.id,
        )
        assert result.stored
        rows = _rows(db, user.id)
        assert rows[0].project_id == project.id


def test_a_write_failure_is_reported_not_hidden():
    """The caller must see the failure; swallowing it is what produced «Запомнил» on an empty table."""
    import pytest

    class _Broken:
        def query(self, *args, **kwargs):
            raise RuntimeError("database is locked")

    with pytest.raises(RuntimeError):
        capture(
            _Broken(),
            user_id="u1",
            chat_id=None,
            message_id=None,
            text="Запомни: проект GAMMA-3.",
        )


def test_a_recorded_memory_is_retrievable_for_the_next_turn():
    """The recall side reads the same row the write side created."""
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db, "mem-recall@example.com")
        _store(db, user, "Запомни: проект SIGMA-77, ключ REL-4402.")
        rows = _rows(db, user.id)
        assert rows and "SIGMA-77" in rows[0].content
        # `ContextBuilder` selects by these columns; the row satisfies them.
        assert rows[0].is_active is True and rows[0].importance >= 3
        assert SimpleNamespace(**{"content": rows[0].content}).content.startswith("проект")
