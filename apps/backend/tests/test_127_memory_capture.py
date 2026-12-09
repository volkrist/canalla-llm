"""A fact the user explicitly asked to keep is stored, and a normal message writes nothing.

The live check said «Запомни навсегда: проект SIGMA-77, релизный ключ REL-4402»; the assistant
confirmed, the memories table stayed empty, and the next chat invented a project name. Recall was
already implemented — this is the missing write half.
"""

from __future__ import annotations

from app.memory_capture import capture, explicit_fact


def test_the_live_instruction_becomes_a_fact():
    fact = explicit_fact(
        "Запомни навсегда для этого проекта: кодовое имя проекта SIGMA-77, "
        "релизный ключ REL-4402, дедлайн 14 марта. Ничего не создавай."
    )
    assert fact is not None
    assert "SIGMA-77" in fact and "REL-4402" in fact
    assert not fact.startswith("навсегда")
    assert "Ничего не создавай" not in fact


def test_an_ordinary_message_is_not_a_memory():
    assert explicit_fact("Сколько будет 17 умножить на 23?") is None
    assert explicit_fact("Fix calc/stats.py so the tests pass.") is None
    assert explicit_fact("") is None


def test_a_bare_instruction_without_a_fact_is_refused():
    assert explicit_fact("Запомни это.") is None
    assert explicit_fact("Remember!") is None


def test_capture_writes_one_row_and_deduplicates():
    from app.database import SessionLocal
    from app.models import Memory, User

    with SessionLocal() as db:
        user = db.query(User).filter(User.email == "mem@example.com").first()
        if user is None:
            user = User(email="mem@example.com", password_hash="test-only")
            db.add(user)
            db.commit()
        first = capture(
            db,
            user_id=user.id,
            chat_id=None,
            message_id=None,
            text="Запомни: кодовое имя проекта SIGMA-77 и релизный ключ REL-4402.",
        )
        assert first
        second = capture(
            db,
            user_id=user.id,
            chat_id=None,
            message_id=None,
            text="Запомни: кодовое имя проекта SIGMA-77 и релизный ключ REL-4402.",
        )
        assert second == first
        rows = db.query(Memory).filter(Memory.user_id == user.id).all()
        assert len(rows) == 1
        assert rows[0].category == "fact"
        assert rows[0].importance == 4
        assert "SIGMA-77" in rows[0].content
