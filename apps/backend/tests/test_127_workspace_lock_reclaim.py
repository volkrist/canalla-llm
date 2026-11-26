"""An INTERRUPTED task must not keep the workspace reserved forever.

On 26 Nov 2026 the real LEVEL 7 run was blocked by exactly this: a task interrupted by the previous
session still owned the workspace lock, `recover_interrupted` only reconciled *terminal* owners, and
the queue only promoted on release. Every new task therefore sat in WAITING_WORKSPACE behind an
owner that nothing could ever drive — the queue said "waiting" and no code path could move it.

These tests pin both ends: a dead owner's lock is released and the waiter is promoted, while a task
the user deliberately paused keeps its reservation.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Chat, User, now
from app.tools.local import machine
from app.tools.local.continue_task import sweep_stalled
from app.tools.local.locks import acquire_write, enqueue_write, normalize_workspace
from app.tools.local.task import recover_interrupted
from app.tools.models import LocalTask, TaskEvent, WorkspaceLock, WorkspaceWaiter

WORKSPACE = "C:\\tests\\workspace-lock-reclaim"


def _owner(db, *, status: str, updated_at=None) -> LocalTask:
    user = db.scalar(select(User).where(User.email == "lock-reclaim@example.com"))
    if user is None:
        user = User(email="lock-reclaim@example.com", password_hash="test-only")
        db.add(user)
        db.flush()
    chat = Chat(user_id=user.id, title="lock reclaim")
    db.add(chat)
    db.flush()
    row = LocalTask(
        user_id=user.id,
        chat_id=chat.id,
        status=status,
        current_phase=status,
        title="dead owner",
        original_user_request="write a file",
        facts={},
        updated_at=updated_at,
    )
    db.add(row)
    db.flush()
    acquire_write(db, user.id, WORKSPACE, row.id)
    db.commit()
    return row


def _waiter(db, owner_status: str) -> LocalTask:
    user = db.scalar(select(User).where(User.email == "lock-reclaim@example.com"))
    chat = Chat(user_id=user.id, title="queued")
    db.add(chat)
    db.flush()
    row = LocalTask(
        user_id=user.id,
        chat_id=chat.id,
        status=machine.WAITING_WORKSPACE,
        current_phase=machine.WAITING_WORKSPACE,
        title="queued behind a dead owner",
        original_user_request="write another file",
        facts={},
    )
    db.add(row)
    db.flush()
    # Enqueue through the product's own helper: it stores the normalised key, and a raw key here
    # would make the fixture differ from the product in exactly the way that hid this bug.
    enqueue_write(db, user.id, WORKSPACE, row.id)
    db.commit()
    return row


def _state(task_id: str) -> tuple[str, str | None, bool]:
    """(task status, id of the task holding the workspace, waiter row present)."""
    with SessionLocal() as db:
        row = db.get(LocalTask, task_id)
        # The lock is keyed by the product's own normalised path (lower-case on Windows).
        lock = db.get(WorkspaceLock, normalize_workspace(WORKSPACE))
        waiter = db.scalar(select(WorkspaceWaiter).where(WorkspaceWaiter.task_id == task_id))
        return row.status, (lock.task_id if lock is not None else None), waiter is not None


def test_recovery_releases_the_lock_of_a_task_it_interrupts(database):
    with SessionLocal() as db:
        owner = _owner(db, status=machine.EXECUTING)
        waiter = _waiter(db, machine.EXECUTING)
        owner_id, waiter_id = owner.id, waiter.id

    recover_interrupted()

    owner_status, lock_owner, waiter_present = _state(owner_id)
    assert owner_status == machine.INTERRUPTED
    assert lock_owner != owner_id, "a dead owner must not keep the workspace reserved"
    assert waiter_present is False, "the waiter must be promoted, not left queued forever"
    waiter_status, waiter_lock_owner, _ = _state(waiter_id)
    assert waiter_status == machine.READY
    assert waiter_lock_owner == waiter_id, "the promoted waiter now owns the workspace"


def test_a_stalled_task_releases_its_lock_too(database):
    with SessionLocal() as db:
        owner = _owner(db, status=machine.EXECUTING, updated_at=now() - timedelta(hours=2))
        waiter = _waiter(db, machine.EXECUTING)
        owner_id, waiter_id = owner.id, waiter.id
        # No events at all: the task's own updated_at is the last sign of progress.
        db.query(TaskEvent).filter(TaskEvent.task_id == owner_id).delete()
        db.commit()

    stalled = sweep_stalled(threshold_seconds=60)

    assert owner_id in stalled
    owner_status, lock_owner, _ = _state(owner_id)
    assert owner_status == machine.INTERRUPTED
    assert lock_owner != owner_id
    waiter_status, waiter_lock_owner, _ = _state(waiter_id)
    assert waiter_status == machine.READY
    assert waiter_lock_owner == waiter_id


def test_a_paused_task_keeps_its_workspace(database):
    """A pause is a user decision, not a dead owner: the reservation must survive."""
    with SessionLocal() as db:
        owner = _owner(db, status=machine.PAUSED)
        owner_id = owner.id

    recover_interrupted()
    sweep_stalled(threshold_seconds=1)

    owner_status, lock_owner, _ = _state(owner_id)
    assert owner_status == machine.PAUSED
    assert lock_owner == owner_id


def test_a_live_task_is_never_released_by_recovery(database):
    """Only tasks the recovery actually interrupts may lose their lock."""
    with SessionLocal() as db:
        waiting = _owner(db, status=machine.WAITING_LLM)
        owner_id = waiting.id

    recover_interrupted()

    status, lock_owner, _ = _state(owner_id)
    assert status == machine.WAITING_LLM
    assert lock_owner == owner_id


def test_the_workspace_key_is_the_products_own_normalisation(database):
    """Guards the fixture: a differently-spelled path would hide a real failure."""
    with SessionLocal() as db:
        _owner(db, status=machine.EXECUTING)
        keys = [row.workspace for row in db.scalars(select(WorkspaceLock)).all()]
    assert keys, "the owner must hold a lock for these tests to mean anything"
    assert all(key.casefold() == WORKSPACE.casefold() for key in keys)
