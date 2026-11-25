"""The compute lease is a correctness rule, not a reason to fail a user's turn.

A1  the monitor holds the lease while a request arrives           -> ComputeBusy, immediately
A2  the lease is released inside the window                      -> the request proceeds
A3  it is never released inside the window                        -> honest 409, bounded
A4  two requests arrive together                                 -> never two holders at once
A5  the demand path runs its single guarded step exactly once    -> no second provisioning
A8  a slow (not failing) generation start survives a short wait   -> no exception
A10 waiting is bounded                                           -> it ends, it never loops

The money policy is out of scope here and is not touched: these tests hold no Pod and fake no
provider; they prove only that lease contention is transient and coalesced.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import update

from app.compute.controller import ComputeBusy, control_row
from app.compute.models import ComputeControl


@pytest.fixture
def compute(database):  # `database` first: the control row needs the tables to exist
    """A controller of its own: its asyncio.Lock must belong to the loop this test runs."""
    from app.compute.controller import RunPodController
    from app.config import get_settings

    ctl = RunPodController(get_settings())
    ctl.initialize()
    return ctl


def hold_lease(compute, *, seconds=120):
    """Take the lease the way another operation would: as a different owner."""
    with compute.sessions() as db:
        db.execute(
            update(ComputeControl)
            .where(ComputeControl.id == 1)
            .values(
                lease_owner="someone-else-" + uuid.uuid4().hex,
                lease_until=compute.clock() + timedelta(seconds=seconds),
            )
        )
        db.commit()


def lease_owner(compute):
    with compute.sessions() as db:
        return control_row(db).lease_owner


def test_a_busy_lease_answers_immediately_and_is_a_409(compute):
    """A1: contention is typed, honest and does not hang the caller."""
    hold_lease(compute)
    started = time.monotonic()
    with pytest.raises(ComputeBusy) as raised:

        async def run():
            async with compute.operation():
                pytest.fail("the lease was not free")

        asyncio.run(run())
    assert time.monotonic() - started < 1.0
    assert raised.value.status_code == 409
    assert isinstance(raised.value, HTTPException)


def test_the_lease_is_taken_once_it_frees_inside_the_window(compute):
    """A2: a transient collision resolves instead of failing the turn."""
    hold_lease(compute)

    async def run():
        async def release():
            await asyncio.sleep(0.4)
            with compute.sessions() as db:
                db.execute(
                    update(ComputeControl)
                    .where(ComputeControl.id == 1)
                    .values(lease_owner=None, lease_until=None)
                )
                db.commit()

        releaser = asyncio.create_task(release())
        async with compute.operation(wait_seconds=5):
            inside = lease_owner(compute)
        await releaser
        return inside

    owner = asyncio.run(run())
    assert owner and not owner.startswith("someone-else-")
    assert lease_owner(compute) is None  # released on the way out


def test_a_lease_that_never_frees_ends_as_a_bounded_refusal(compute):
    """A3/A10: the wait is a bound, never a loop."""
    hold_lease(compute)
    started = time.monotonic()

    async def run():
        async with compute.operation(wait_seconds=0.5):
            pytest.fail("the lease was not free")

    with pytest.raises(ComputeBusy):
        asyncio.run(run())
    elapsed = time.monotonic() - started
    assert 0.5 <= elapsed < 2.5


def test_two_callers_never_hold_the_lease_at_the_same_time(compute):
    """A4: waiting must not buy a second concurrent operation."""
    hold_lease(compute)
    concurrent = 0
    peak = 0

    async def worker(delay):
        nonlocal concurrent, peak
        await asyncio.sleep(delay)
        async with compute.operation(wait_seconds=5):
            concurrent += 1
            peak = max(peak, concurrent)
            await asyncio.sleep(0.15)
            concurrent -= 1

    async def run():
        async def release():
            await asyncio.sleep(0.2)
            with compute.sessions() as db:
                db.execute(
                    update(ComputeControl)
                    .where(ComputeControl.id == 1)
                    .values(lease_owner=None, lease_until=None)
                )
                db.commit()

        tasks = [
            asyncio.create_task(worker(0.0)),
            asyncio.create_task(worker(0.0)),
            asyncio.create_task(release()),
        ]
        await asyncio.gather(*tasks)

    asyncio.run(run())
    assert peak == 1


def test_the_demand_path_runs_its_guarded_step_once(compute, monkeypatch):
    """A5/A9: waiting for the lease must not become a second provisioning attempt."""
    from app.compute import controller as module
    from app.models import User

    calls = []

    async def fake_locked(self, user, *, chat_id=None, task_id=None, confirm=False):
        calls.append((chat_id, task_id))
        return {"kind": "ready", "state": "ready"}

    class FakeApi:
        configured = True

    monkeypatch.setattr(module, "can_start_compute", lambda user: True)
    monkeypatch.setattr(type(compute), "_ensure_on_demand_locked", fake_locked)
    monkeypatch.setattr(type(compute), "_manual_off", lambda self: False)
    compute.api = FakeApi()

    with compute.sessions() as db:
        user = User(email="lease-owner@example.com", password_hash="x")
        db.add(user)
        db.commit()
        db.refresh(user)

    hold_lease(compute)

    async def run():
        async def release():
            await asyncio.sleep(0.3)
            with compute.sessions() as db:
                db.execute(
                    update(ComputeControl)
                    .where(ComputeControl.id == 1)
                    .values(lease_owner=None, lease_until=None)
                )
                db.commit()

        task = asyncio.create_task(release())
        result = await compute.ensure_on_demand(user, chat_id="chat-1", task_id="task-1")
        await task
        return result

    result = asyncio.run(run())
    assert result == {"kind": "ready", "state": "ready"}
    assert calls == [("chat-1", "task-1")]


def test_a_generation_start_survives_a_short_collision(compute):
    """A8: the failure that started this — 409 in ensure became generation_failed."""
    hold_lease(compute)
    chat_id = "chat-" + uuid.uuid4().hex
    from app.models import Chat, User

    with compute.sessions() as db:
        user = User(email="generation@example.com", password_hash="x")
        db.add(user)
        db.commit()
        db.refresh(user)
        db.add(Chat(id=chat_id, user_id=user.id, title="lease"))
        db.commit()

    async def run():
        async def release():
            await asyncio.sleep(0.2)
            with compute.sessions() as db:
                db.execute(
                    update(ComputeControl)
                    .where(ComputeControl.id == 1)
                    .values(lease_owner=None, lease_until=None)
                )
                db.commit()

        task = asyncio.create_task(release())
        usage = await compute.begin_generation(user.id, chat_id, provider="mock")
        await task
        return usage

    usage = asyncio.run(run())
    assert usage is not None


def test_the_wait_setting_is_bounded():
    """A7: the wait is configuration with a ceiling, never an unbounded retry."""
    from app.config import Settings

    assert Settings(compute_lease_wait_seconds=0).compute_lease_wait_seconds == 0
    assert Settings(compute_lease_wait_seconds=30).compute_lease_wait_seconds == 30
    with pytest.raises(Exception):
        Settings(compute_lease_wait_seconds=31)
    with pytest.raises(Exception):
        Settings(compute_lease_wait_seconds=-1)
