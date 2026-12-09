"""A connected host ends the wait; a stopped or paused task is never revived.

`WAITING_DEVICE` used to have no automatic exit, so a task stayed parked until the user pressed
Continue. The evidence that the wait is over is the same thing that proved it began: the device
heartbeat. The owner's Stop and Pause must still win over that heartbeat.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.database import SessionLocal
from app.models import User
from app.tools.local import machine
from app.tools.local.continue_task import revive_waiting_device
from app.tools.models import LocalTask, PairedDevice, TaskEvent


def _user(db, email: str = "revive@example.com") -> User:
    row = db.scalar(select(User).where(User.email == email))
    if row is None:
        row = User(email=email, password_hash="test-only")
        db.add(row)
        db.commit()
    return row


def _device(db, user, *, age_seconds: int = 0) -> PairedDevice:
    row = PairedDevice(
        user_id=user.id,
        credential_hash="c" * 64,
        last_seen=datetime.now(timezone.utc) - timedelta(seconds=age_seconds),
    )
    db.add(row)
    db.commit()
    return row


def _task(db, user, status: str, **extra) -> LocalTask:
    row = LocalTask(
        user_id=user.id,
        status=status,
        current_phase=status,
        title="revive",
        original_user_request="read the file",
        **extra,
    )
    db.add(row)
    db.commit()
    return row


def test_a_reachable_host_revives_the_same_task():
    with SessionLocal() as db:
        user = _user(db)
        _device(db, user)
        task = _task(db, user, machine.WAITING_DEVICE)
        task_id = task.id
        revived = revive_waiting_device(db)
        assert revived == [task_id]

    with SessionLocal() as db:
        row = db.get(LocalTask, task_id)
        assert row.status == machine.READY
        assert (row.facts or {}).get("auto_continue") is True
        assert (row.facts or {}).get("resumed_by") == "host_reconnected"
        kinds = [event.kind for event in db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id))]
        assert "RESUMED" in kinds
        assert row.id == task_id


def test_a_stale_device_does_not_revive_anything():
    with SessionLocal() as db:
        user = _user(db, "revive-stale@example.com")
        device = _device(db, user, age_seconds=600)
        task = _task(db, user, machine.WAITING_DEVICE, device_id=device.id)
        task_id = task.id
        assert revive_waiting_device(db) == []

    with SessionLocal() as db:
        assert db.get(LocalTask, task_id).status == machine.WAITING_DEVICE


def test_another_online_device_does_not_revive_a_bound_task():
    """The wait ends on the host that was actually running the task, not any device of the user."""
    with SessionLocal() as db:
        user = _user(db, "revive-other@example.com")
        _device(db, user)  # online, but not this task's host
        offline = _device(db, user, age_seconds=600)
        task = _task(db, user, machine.WAITING_DEVICE, device_id=offline.id)
        task_id = task.id
        assert revive_waiting_device(db) == []

    with SessionLocal() as db:
        row = db.get(LocalTask, task_id)
        assert row.status == machine.WAITING_DEVICE
        assert row.device_id == offline.id


def test_an_unbound_task_binds_to_the_live_device_on_revive():
    with SessionLocal() as db:
        user = _user(db, "revive-bind@example.com")
        device = _device(db, user)
        task = _task(db, user, machine.WAITING_DEVICE)
        task_id = task.id
        assert revive_waiting_device(db) == [task_id]

    with SessionLocal() as db:
        assert db.get(LocalTask, task_id).device_id == device.id


def test_a_repair_moves_open_tasks_to_the_new_device():
    """A deliberate re-pair is the same installation, so automatic revive keeps working."""
    from app.tools.local.devices import PairRequest
    from app.tools.routes import pair_device

    with SessionLocal() as db:
        user = _user(db, "repair@example.com")
        old = _device(db, user, age_seconds=600)
        task = _task(db, user, machine.WAITING_DEVICE, device_id=old.id)
        task_id, old_id = task.id, old.id
        new = pair_device(
            PairRequest(display_name="same machine", previous_device_id=old_id), user, db
        )
        new_id = new["device_id"]

    with SessionLocal() as db:
        row = db.get(LocalTask, task_id)
        assert row.device_id == new_id
        assert db.get(PairedDevice, old_id).revoked_at
        assert revive_waiting_device(db) == [task_id]

    with SessionLocal() as db:
        assert db.get(LocalTask, task_id).status == machine.READY


def test_a_stopped_or_paused_task_is_not_revived_by_a_heartbeat():
    with SessionLocal() as db:
        user = _user(db, "revive-stopped@example.com")
        _device(db, user)
        stopped = _task(db, user, machine.WAITING_DEVICE, stop_requested=True)
        paused = _task(db, user, machine.WAITING_DEVICE, pause_requested=True)
        stopped_id, paused_id = stopped.id, paused.id
        assert revive_waiting_device(db) == []

    with SessionLocal() as db:
        assert db.get(LocalTask, stopped_id).status == machine.WAITING_DEVICE
        assert db.get(LocalTask, paused_id).status == machine.WAITING_DEVICE
