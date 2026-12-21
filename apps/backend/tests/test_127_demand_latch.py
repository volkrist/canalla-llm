"""Regression: the manual Stop latch is owner-gated, and the harness must Start explicitly.

The 1.2.8 capability batch created six tasks with `last_error=manual_disconnect` and zero tool
calls. The cause was not the product: the previous batch had stopped compute through
`/compute/stop` (which persists the latch, by design), and the next scenario sent a message
without an explicit Start. The rule "a Stop lasts until an explicit Start" is the owner's, so the
product keeps it; the batch driver now calls the same explicit Start a user does.
"""

from __future__ import annotations

import asyncio

from app.cloud.demand import SharedDemand


class Cloud:
    def __init__(self, state: str = "ready"):
        from types import SimpleNamespace

        self.settings = SimpleNamespace(alex_ai_mode="shared")
        self.compute = {"state": state}
        self.shared = True

    async def refresh(self):
        return None


def demand_for(tmp_path, monkeypatch):
    demand = SharedDemand(Cloud())
    latch = tmp_path / "manual_off"
    monkeypatch.setattr(demand, "_manual_off_path", lambda: latch)
    demand._manual_off = False
    return demand


def test_a_chat_message_does_not_override_a_manual_stop(tmp_path, monkeypatch):
    demand = demand_for(tmp_path, monkeypatch)
    demand.mark_manual_off()
    outcome = asyncio.run(demand.ensure(origin="chat"))
    assert outcome["kind"] == "blocked"
    assert outcome["code"] == "manual_disconnect"


def test_an_explicit_start_lifts_the_latch(tmp_path, monkeypatch):
    demand = demand_for(tmp_path, monkeypatch)
    demand.mark_manual_off()
    outcome = asyncio.run(demand.prewarm())
    assert demand.manual_off() is False
    assert outcome.get("state") == "ready"
    assert asyncio.run(demand.ensure(origin="chat"))["kind"] == "ready"


def test_a_background_origin_cannot_lift_it_either(tmp_path, monkeypatch):
    demand = demand_for(tmp_path, monkeypatch)
    demand.mark_manual_off()
    assert asyncio.run(demand.ensure(origin="background"))["code"] == "manual_disconnect"


def test_the_latch_survives_a_new_demand_instance(tmp_path, monkeypatch):
    # `mark_manual_off` is persisted, so a backend restart re-reads it.
    monkeypatch.setattr(SharedDemand, "_manual_off_path", lambda self: tmp_path / "manual_off")
    first = SharedDemand(Cloud())
    first.mark_manual_off()
    second = SharedDemand(Cloud())
    assert second.manual_off() is True
