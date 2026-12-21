"""The remaining LEVEL 7 negative scenarios that had no test.

Required by the 1.2.7 acceptance list: a checkpoint that is missing *or corrupt*, a resume invoked
twice, and a resume asked of a task that is already finished. Each one must leave the task honest —
recoverable or terminal as appropriate — and must never replay completed work or record work that
did not happen.
"""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select

from app.database import SessionLocal
from app.tools.local import machine
from app.tools.local.task import LocalTaskController
from app.tools.models import LocalTask, TaskEvent


def _context(user_id, chat_id):
    async def emit(event, value):
        return None

    return SimpleNamespace(
        user_id=user_id,
        chat_id=chat_id,
        generation_id=None,
        user_prompt="Создай приложение TaskDesk",
        limits=SimpleNamespace(calls=1, max_calls=40, max_seconds=900, remaining=900),
        settings=SimpleNamespace(workspace_roots=[]),
        secrets=(),
        sources=[],
        completed_tool_calls=0,
        task_id=None,
        autonomous=True,
        coding_task=True,
        files_changed=0,
        task_title="",
        emit=emit,
    )


def _task(db, user_id, chat_id, status, checkpoint=None):
    row = LocalTask(
        user_id=user_id,
        chat_id=chat_id,
        status=status,
        current_phase=status,
        title="TaskDesk",
        original_user_request="Создай приложение TaskDesk",
        facts={},
        checkpoint=checkpoint,
    )
    db.add(row)
    db.commit()
    return row


def _events(db, task_id):
    return [item.kind for item in db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id)).all()]


def _identity(client, auth):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    return user_id, chat_id


def test_a_corrupt_checkpoint_does_not_crash_the_resume(client, auth):
    """A string or a list is not a checkpoint; it must read as "nothing was saved"."""
    user_id, chat_id = _identity(client, auth)
    context = _context(user_id, chat_id)
    controller = LocalTaskController()
    with SessionLocal() as db:
        row = _task(db, user_id, chat_id, machine.INTERRUPTED, checkpoint="not-an-object")
        context.task_id = row.id
        resumed = controller._resume_row(db, context, row)
        db.commit()

        assert resumed is not None
        stored = db.get(LocalTask, row.id)
        assert stored is not None
        assert stored.status == machine.READY, stored.status
        assert context.task_commands == []
        assert context.resume_transcript == []
        assert "COMPLETED" not in _events(db, row.id)


def test_a_corrupt_checkpoint_survives_a_tool_observation(client, auth):
    """The writer paths must not be the next thing to trip over the same value."""
    user_id, chat_id = _identity(client, auth)
    context = _context(user_id, chat_id)
    controller = LocalTaskController()
    with SessionLocal() as db:
        row = _task(db, user_id, chat_id, machine.EXECUTING, checkpoint=["wrong", "shape"])
        context.task_id = row.id
        controller.observe_tool(
            db,
            context,
            "run_python",
            {"text": "pid=4242", "metadata": {"exit_code": 0, "pid": 4242}},
            arguments={"argv": ["-m", "pytest", "-q"]},
        )
        db.commit()

        stored = db.get(LocalTask, row.id)
        assert stored is not None
        assert isinstance(stored.checkpoint, dict)
        owned = stored.checkpoint.get("owned_processes") or []
        assert owned and owned[-1]["pid"] == 4242


def test_resuming_a_finished_task_records_no_resume(client, auth):
    """A double click, or a stale window, must not write a resume into the journal."""
    user_id, chat_id = _identity(client, auth)
    controller = LocalTaskController()
    with SessionLocal() as db:
        row = _task(db, user_id, chat_id, machine.COMPLETED)
        controller.resume(db, row, user_id)
        db.commit()

        stored = db.get(LocalTask, row.id)
        assert stored is not None
        assert stored.status == machine.COMPLETED
        assert "RESUMED" not in _events(db, row.id)


def test_resuming_twice_records_one_resume(client, auth):
    user_id, chat_id = _identity(client, auth)
    controller = LocalTaskController()
    with SessionLocal() as db:
        row = _task(db, user_id, chat_id, machine.INTERRUPTED)
        controller.resume(db, row, user_id)
        controller.resume(db, row, user_id)
        db.commit()

        stored = db.get(LocalTask, row.id)
        assert stored is not None
        assert stored.status == machine.READY
        assert _events(db, row.id).count("RESUMED") == 1
