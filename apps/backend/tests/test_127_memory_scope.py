"""Memory is scoped: a project fact and a global fact are independent even with the same subject.

Measured defect: `_supersede` filtered active rows by `user_id` only, so «проект SIGMA-77» in project
A retired «проект SIGMA-77» in project B, and a project update retired the global fact. The write,
the forget, the dedupe and the retrieval-side supersession now all share one rule: same user, same
scope.

No model and no network: the database and the retriever are the whole system under test.
"""

from __future__ import annotations

from app.context_builder import MemoryRetriever
from app.memory_capture import capture


def _user(db, email: str):
    from app.models import User

    user = db.query(User).filter(User.email == email).first()
    if user is None:
        user = User(email=email, password_hash="test-only")
        db.add(user)
        db.commit()
    return user


def _project(db, user, name: str):
    from app.models import Project

    project = Project(user_id=user.id, name=name)
    db.add(project)
    db.commit()
    return project


def _store(db, user, text: str, project_id=None):
    return capture(
        db, user_id=user.id, chat_id=None, message_id=None, text=text, project_id=project_id
    )


def _active(db, user, *, project_id=None):
    from app.models import Memory

    query = db.query(Memory).filter(Memory.user_id == user.id, Memory.is_active.is_(True))
    if project_id is None:
        query = query.filter(Memory.project_id.is_(None))
    else:
        query = query.filter(Memory.project_id == project_id)
    return [row.content for row in query.all()]


def test_the_same_subject_in_two_projects_is_two_facts():
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db, "scope-p1@example.com")
        first, second = _project(db, user, "A"), _project(db, user, "B")
        _store(db, user, "Запомни: проект SIGMA-77.", first.id)
        result = _store(db, user, "Запомни: проект SIGMA-88.", second.id)
        assert result.stored
        assert _active(db, user, project_id=first.id) == ["проект SIGMA-77"]
        assert _active(db, user, project_id=second.id) == ["проект SIGMA-88"]


def test_updating_one_project_does_not_retire_the_other():
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db, "scope-update@example.com")
        first, second = _project(db, user, "A"), _project(db, user, "B")
        _store(db, user, "Запомни: проект SIGMA-77.", first.id)
        _store(db, user, "Запомни: проект SIGMA-88.", second.id)
        # A new value in A supersedes A's own old value only.
        _store(db, user, "Запомни: проект SIGMA-99.", first.id)
        assert _active(db, user, project_id=first.id) == ["проект SIGMA-99"]
        assert _active(db, user, project_id=second.id) == ["проект SIGMA-88"]


def test_a_global_fact_and_a_project_fact_do_not_collide():
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db, "scope-global@example.com")
        project = _project(db, user, "A")
        _store(db, user, "Запомни: проект SIGMA-77.")
        _store(db, user, "Запомни: проект SIGMA-88.", project.id)
        assert _active(db, user) == ["проект SIGMA-77"]
        assert _active(db, user, project_id=project.id) == ["проект SIGMA-88"]


def test_dedupe_is_per_scope():
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db, "scope-dedupe@example.com")
        project = _project(db, user, "A")
        global_first = _store(db, user, "Запомни: проект SIGMA-77.")
        project_first = _store(db, user, "Запомни: проект SIGMA-77.", project.id)
        assert global_first.memory_id != project_first.memory_id
        assert _store(db, user, "Запомни: проект SIGMA-77.").memory_id == global_first.memory_id
        assert (
            _store(db, user, "Запомни: проект SIGMA-77.", project.id).memory_id
            == project_first.memory_id
        )


def test_forget_is_scoped_to_the_project_it_names():
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db, "scope-forget@example.com")
        first, second = _project(db, user, "A"), _project(db, user, "B")
        _store(db, user, "Запомни: офис на улице Ленина.", first.id)
        _store(db, user, "Запомни: офис на улице Ленина.", second.id)
        result = _store(db, user, "Забудь про офис.", first.id)
        assert result.forgotten == 1
        assert _active(db, user, project_id=first.id) == []
        assert _active(db, user, project_id=second.id) == ["офис на улице Ленина"]


def test_forgetting_globally_leaves_projects_alone():
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db, "scope-forget-global@example.com")
        project = _project(db, user, "A")
        _store(db, user, "Запомни: офис на улице Ленина.")
        _store(db, user, "Запомни: офис на улице Ленина.", project.id)
        _store(db, user, "Забудь про офис.")
        assert _active(db, user) == []
        assert _active(db, user, project_id=project.id) == ["офис на улице Ленина"]


def test_two_users_never_see_each_other():
    from app.database import SessionLocal

    with SessionLocal() as db:
        first = _user(db, "scope-user-a@example.com")
        second = _user(db, "scope-user-b@example.com")
        _store(db, first, "Запомни: проект ALPHA-1.")
        assert _active(db, second) == []


def test_a_negative_instruction_writes_nothing():
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = _user(db, "scope-negative@example.com")
        for text in ("Не запоминай это.", "Не нужно ничего сохранять.", "No need to save that."):
            assert _store(db, user, text).stored is False
        assert _active(db, user) == []


def test_retrieval_returns_global_and_own_project_only():
    from app.config import get_settings
    from app.database import SessionLocal
    from app.models import Chat

    with SessionLocal() as db:
        user = _user(db, "scope-retrieve@example.com")
        other = _user(db, "scope-retrieve-other@example.com")
        mine = _project(db, user, "mine")
        theirs = _project(db, other, "theirs")
        _store(db, user, "Запомни: проект GLOBAL-1.")
        _store(db, user, "Запомни: проект MINE-2.", mine.id)
        _store(db, other, "Запомни: проект THEIRS-3.", theirs.id)
        chat = Chat(user_id=user.id, title="scope", project_id=mine.id)
        db.add(chat)
        db.commit()
        rows = MemoryRetriever().retrieve(db, user, chat, "проект статус", get_settings())
        contents = " | ".join(row.content for row, _score in rows)
        assert "GLOBAL-1" in contents and "MINE-2" in contents
        assert "THEIRS-3" not in contents


def test_retrieval_does_not_drop_a_project_fact_as_superseded_by_a_global_one():
    """The same subject in two scopes must survive the retrieval-side suppression too."""
    from app.config import get_settings
    from app.database import SessionLocal
    from app.models import Chat

    with SessionLocal() as db:
        user = _user(db, "scope-retrieve-supersede@example.com")
        project = _project(db, user, "A")
        _store(db, user, "Запомни: проект SIGMA-77.")
        _store(db, user, "Запомни: проект SIGMA-88.", project.id)
        chat = Chat(user_id=user.id, title="scope", project_id=project.id)
        db.add(chat)
        db.commit()
        rows = MemoryRetriever().retrieve(db, user, chat, "проект SIGMA", get_settings())
        contents = {row.content for row, _score in rows}
        assert contents == {"проект SIGMA-77", "проект SIGMA-88"}, contents


def test_retrieval_after_a_restart_reads_the_same_scoped_rows():
    from app.config import get_settings
    from app.database import SessionLocal
    from app.models import Chat

    with SessionLocal() as db:
        user = _user(db, "scope-restart@example.com")
        project = _project(db, user, "A")
        _store(db, user, "Запомни: проект SIGMA-77.", project.id)
        db.commit()
        db.expire_all()
        chat = Chat(user_id=user.id, title="scope", project_id=project.id)
        db.add(chat)
        db.commit()
        rows = MemoryRetriever().retrieve(db, user, chat, "проект", get_settings())
        assert [row.content for row, _score in rows] == ["проект SIGMA-77"]
