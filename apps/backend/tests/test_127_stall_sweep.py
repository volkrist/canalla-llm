"""A task that lost its driver must become resumable, not stay "working" forever.

The LIVE window of 2026-11-25 resumed a task after a backend restart, the real model wrote six
files, and then the turn ended without concluding: the task stayed EXECUTING, the queue monitor
only continues READY tasks, and the window showed «Работает · нет событий 25 мин назад». Nothing
was going to call the model again.

`sweep_stalled` is the missing safety: an active task with no event for longer than any single
model call is marked INTERRUPTED, which is recoverable and offers Resume. A live turn can never hit
the threshold, because the per-call HTTP timeout and the startup deadline are both shorter.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.database import SessionLocal
from app.models import User
from app.tools.local import machine
from app.tools.local.continue_task import sweep_stalled
from app.tools.models import LocalTask, TaskEvent


def _user(db) -> User:
    user = User(email=f"stall-{datetime.now().timestamp()}@example.com", password_hash="unused", role="admin")
    db.add(user)
    db.commit()
    return user


def _task(db, user, status, *, last_event_age_seconds: int):
    row = LocalTask(
        user_id=user.id,
        status=status,
        current_phase=status,
        title="Stalled",
        original_user_request="собери проект",
        facts={},
        checkpoint={},
    )
    db.add(row)
    db.flush()
    event = TaskEvent(
        task_id=row.id,
        kind="TOOL_COMPLETED",
        payload={},
        created_at=datetime.now(timezone.utc) - timedelta(seconds=last_event_age_seconds),
    )
    db.add(event)
    db.commit()
    return row


def test_an_active_task_without_progress_becomes_resumable():
    with SessionLocal() as db:
        user = _user(db)
        row = _task(db, user, machine.EXECUTING, last_event_age_seconds=900)
    sweep_stalled()
    with SessionLocal() as db:
        stored = db.get(LocalTask, row.id)
        assert stored is not None
        assert stored.status == machine.INTERRUPTED, stored.status
        assert stored.last_error == "stalled"
        kinds = [item.kind for item in db.query(TaskEvent).filter(TaskEvent.task_id == row.id).all()]
        assert "INTERRUPTED" in kinds


def test_a_task_that_is_still_working_is_left_alone():
    with SessionLocal() as db:
        user = _user(db)
        row = _task(db, user, machine.EXECUTING, last_event_age_seconds=5)
    sweep_stalled()
    with SessionLocal() as db:
        stored = db.get(LocalTask, row.id)
        assert stored is not None
        assert stored.status == machine.EXECUTING, stored.status


def test_a_long_prefill_is_not_a_stall():
    """Live evidence (13 Dec 2026): a turn was killed at 361 s while it was prefilling a full window.

    Prefill on this runtime measured ~10.5 ms/token, so 32k tokens is ~6 minutes before the first
    byte and the journal has no event during it. The threshold must cover that, not assume the
    90 s HTTP timeout is the longest silence a live turn can produce.
    """
    from app.tools.local.continue_task import stall_threshold

    assert stall_threshold(32768) > 360
    assert stall_threshold(32768) > 420
    assert stall_threshold(0) == 360

    with SessionLocal() as db:
        user = _user(db)
        row = _task(db, user, machine.EXECUTING, last_event_age_seconds=361)
    sweep_stalled(threshold_seconds=stall_threshold(32768))
    with SessionLocal() as db:
        stored = db.get(LocalTask, row.id)
        assert stored is not None
        assert stored.status == machine.EXECUTING, stored.status


def test_a_terminal_task_is_never_reopened():
    with SessionLocal() as db:
        user = _user(db)
        row = _task(db, user, machine.COMPLETED, last_event_age_seconds=3600)
    sweep_stalled()
    with SessionLocal() as db:
        stored = db.get(LocalTask, row.id)
        assert stored is not None
        assert stored.status == machine.COMPLETED
