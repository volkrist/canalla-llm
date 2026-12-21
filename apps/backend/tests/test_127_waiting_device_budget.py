"""A paid Pod may not sit behind WAITING_DEVICE.

The 47-minute paid wait happened because nothing bounded the wait once compute was billing. The
guard is product-level: the first observation starts a clock, and a task still waiting for its host
60 seconds later is stopped while a managed Pod is active. Without paid compute the wait remains
open, because a local user may legitimately pair the machine later.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from app.compute.models import ComputeControl, ComputeSession
from app.database import SessionLocal
from app.models import User
from app.tools.local import machine
from app.tools.local.continue_task import revive_waiting_device
from app.tools.models import LocalTask, TaskEvent


def _user(db, email: str) -> User:
    row = db.scalar(select(User).where(User.email == email))
    if row is None:
        row = User(email=email, password_hash="test-only")
        db.add(row)
        db.commit()
    return row


def _compute(db, user) -> None:
    session = ComputeSession(
        started_by_user_id=user.id,
        idempotency_key="waiting-device-test",
        pod_id="podpaid00001",
        pod_name="alex-llm-paid000001",
        network_volume_id="uwgeaie5b0",
        datacenter="US-TX-3",
        gpu_type="NVIDIA L40S",
        gpu_vram_mb=49152,
        hourly_rate=Decimal("1.09"),
        max_hourly_price=Decimal("2.19"),
        session_budget=Decimal("3.00"),
        status="ready",
    )
    db.add(session)
    db.flush()
    control = db.get(ComputeControl, 1)
    if control is None:
        control = ComputeControl(id=1)
        db.add(control)
    control.active_session_id = session.id
    db.commit()


def test_a_paid_wait_is_stopped_after_the_bounded_window():
    with SessionLocal() as db:
        user = _user(db, "waiting-paid@example.com")
        _compute(db, user)
        task = LocalTask(
            user_id=user.id,
            status=machine.WAITING_DEVICE,
            current_phase=machine.WAITING_DEVICE,
            title="paid wait",
            original_user_request="read the file",
            facts={"waiting_device_since": (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat()},
        )
        db.add(task)
        db.commit()
        task_id = task.id

        assert revive_waiting_device(db) == []

    with SessionLocal() as db:
        row = db.get(LocalTask, task_id)
        assert row.status == machine.STOPPED
        kinds = [
            event.kind
            for event in db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id))
        ]
        assert "WAITING_DEVICE_EXPIRED" in kinds
        assert (row.facts or {}).get("waiting_device_since") is None
        session = db.get(ComputeSession, db.get(ComputeControl, 1).active_session_id)
        assert session.pending_stop is True
        assert session.stop_reason == "waiting_device_timeout"


def test_a_local_wait_without_a_pod_stays_recoverable():
    with SessionLocal() as db:
        user = _user(db, "waiting-local@example.com")
        control = db.get(ComputeControl, 1)
        if control is not None:
            control.active_session_id = None
            db.commit()
        task = LocalTask(
            user_id=user.id,
            status=machine.WAITING_DEVICE,
            current_phase=machine.WAITING_DEVICE,
            title="local wait",
            original_user_request="read the file",
            facts={"waiting_device_since": (datetime.now(timezone.utc) - timedelta(seconds=600)).isoformat()},
        )
        db.add(task)
        db.commit()
        task_id = task.id
        assert revive_waiting_device(db) == []

    with SessionLocal() as db:
        assert db.get(LocalTask, task_id).status == machine.WAITING_DEVICE
