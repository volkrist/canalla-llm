"""A hard-killed backend must not leave its lease blocking the next request.

The real A100 run on 26 Nov 2026 exposed this: the harness killed the backend mid-task, the desktop
started a new one, and the resumed generation died with `generation_failed type=ComputeBusy` because
the dead process still owned the 120 s lease row. The task then sat in `READY` with a registered
generation and made no progress.

A new controller instance is proof that the previous owner is gone (one backend per installation), so
its first operation reclaims the stale lease — exactly once, and never a lease it is holding itself.
"""

from __future__ import annotations

import asyncio

import pytest

from app.compute.controller import RunPodController, control_row
from app.config import get_settings
from tests.test_127_compute_lease import hold_lease


@pytest.fixture
def compute(database):  # `database` first: the control row needs the tables to exist
    """A controller of its own: its asyncio.Lock must belong to the loop this test runs."""
    controller = RunPodController(get_settings())
    controller.initialize()
    return controller


def _fresh() -> RunPodController:
    controller = RunPodController(get_settings())
    controller.initialize()
    return controller


def test_a_new_process_reclaims_the_lease_left_by_the_previous_one(compute):
    hold_lease(compute, seconds=120)
    fresh = _fresh()
    with fresh.sessions() as db:
        row = control_row(db)
        assert row.lease_owner is None, "the stale lease still belongs to the killed process"
        assert row.lease_until is None


def test_the_same_controller_keeps_its_own_live_lease(compute):
    hold_lease(compute, seconds=120)
    # A second initialize on the *same* instance is not a restart and must not steal anything.
    compute.initialize()
    with compute.sessions() as db:
        assert control_row(db).lease_owner is not None


def test_recovery_runs_on_a_reclaimed_lease(compute):
    hold_lease(compute, seconds=120)
    fresh = _fresh()
    # Before the fix this raised ComputeBusy and the lifespan skipped recovery entirely.
    asyncio.run(fresh.recover())


def test_a_generation_operation_acquires_immediately_after_reclaim(compute):
    hold_lease(compute, seconds=120)
    fresh = _fresh()

    async def scenario():
        async with fresh.operation(wait_seconds=1):
            return True

    assert asyncio.run(scenario()) is True
