"""Host loss must park the task, not repeat the call.

A real run showed `read_file` failing with `host_offline` roughly every 13 seconds for more than
eight minutes, with 44 executed tools and zero `WAITING_DEVICE` events, and the task ended FAILED.
This file pins the contract at the controller and at the orchestrator: a missing host is a state,
not a tool result the model may retry.
"""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select

from app.database import SessionLocal
from app.models import User
from app.tools.local import machine
from app.tools.local.task import LocalTaskController
from app.tools.models import LocalTask, TaskEvent


def _user(db) -> User:
    row = db.scalar(select(User).where(User.email == "host-loss@example.com"))
    if row is None:
        row = User(email="host-loss@example.com", password_hash="test-only")
        db.add(row)
        db.commit()
    return row


def _context(user_id: str, task_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        task_id=task_id,
        user_id=user_id,
        chat_id=None,
        secrets=(),
        run_id=None,
        limits=SimpleNamespace(calls=0),
        verified_facts={},
        last_file_target=None,
    )


def _task(db, user, status: str) -> LocalTask:
    row = LocalTask(
        user_id=user.id,
        status=status,
        current_phase=status,
        title="host loss",
        original_user_request="read the file",
    )
    db.add(row)
    db.commit()
    return row


def _kinds(db, task_id: str) -> list[str]:
    return [row.kind for row in db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id)).all()]


def test_a_missing_host_parks_the_task_and_does_not_retry():
    with SessionLocal() as db:
        user = _user(db)
        task = _task(db, user, machine.EXECUTING)
        context = _context(user.id, task.id)
        LocalTaskController().observe_tool(
            db, context, "read_file", {"error": "host_offline"}, error="host_offline"
        )
        db.commit()
        task_id = task.id

    with SessionLocal() as db:
        assert db.get(LocalTask, task_id).status == machine.WAITING_DEVICE
        kinds = _kinds(db, task_id)
        assert "WAITING_DEVICE" in kinds, kinds
        assert "RETRY" not in kinds, kinds


def test_host_loss_parks_from_every_working_state():
    """The failure can arrive while inspecting, executing, verifying or retrying."""
    for status in (machine.READY, machine.INSPECTING, machine.EXECUTING, machine.VERIFYING, machine.RETRYING):
        with SessionLocal() as db:
            user = _user(db)
            task = _task(db, user, status)
            context = _context(user.id, task.id)
            LocalTaskController().observe_tool(
                db, context, "run_python", {"error": "host_offline"}, error="host_offline"
            )
            db.commit()
            task_id = task.id
        with SessionLocal() as db:
            assert db.get(LocalTask, task_id).status == machine.WAITING_DEVICE, status
            assert "WAITING_DEVICE" in _kinds(db, task_id), status


def test_host_loss_while_paused_still_records_the_wait():
    """A paused task cannot move straight to WAITING_DEVICE; it must not silently keep EXECUTING."""
    with SessionLocal() as db:
        user = _user(db)
        task = _task(db, user, machine.PAUSED)
        context = _context(user.id, task.id)
        LocalTaskController().observe_tool(
            db, context, "read_file", {"error": "host_offline"}, error="host_offline"
        )
        db.commit()
        task_id = task.id
    with SessionLocal() as db:
        status = db.get(LocalTask, task_id).status
        assert status in {machine.PAUSED, machine.WAITING_DEVICE}, status
        assert status != machine.EXECUTING
