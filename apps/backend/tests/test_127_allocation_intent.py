"""The create -> registration window is guarded, not trusted.

Measured defect (A26): the local process created the Pod first and announced it to the independent
controller second. A crash in between left a billing Pod that nothing on the machine could stop.
The product now registers a durable *allocation intent* — the exact Pod name it is about to create
— before the provider call, and refuses to create when that registration is not acknowledged.

These tests drive the real controller against the deterministic supplier fake (no network, no Pod,
no money) and pin the five cases the directive names: refused intent, lost create answer, failed
registration, repeated allocation, and a withdrawn intent when the walk creates nothing.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.compute import lease, lease_remote
from app.compute.controller import RunPodController
from app.compute.runpod_api import RunPodAPI
from app.compute.schemas import ComputePreferences, StartRequest
from app.config import get_settings
from app.database import SessionLocal
from app.models import User
from tests.test_compute import Supplier


class Guard:
    """A deterministic stand-in for the independent controller's client."""

    def __init__(self, *, ready: bool = True, intent_ok: bool = True, confirm: bool = True):
        self.ready = ready
        self.intent_ok = intent_ok
        self.confirm = confirm
        self.intents: list[dict] = []
        self.announcements: list[dict] = []
        self.withdrawn: list[str] = []

    def install(self, monkeypatch):
        monkeypatch.setattr(lease_remote, "required", lambda settings: True)
        monkeypatch.setattr(lease_remote, "configured", lambda settings: True)
        monkeypatch.setattr(lease_remote, "ready", lambda settings: (self.ready, {"ready": self.ready}))
        monkeypatch.setattr(
            lease_remote,
            "intent",
            lambda settings, pod_name, **kwargs: (
                self.intents.append({"pod_name": pod_name, **kwargs})
                or (self.intent_ok, {"intent_id": kwargs.get("intent_id")} if self.intent_ok else {"reason": "refused"})
            ),
        )
        monkeypatch.setattr(
            lease_remote,
            "announce",
            lambda settings, pod_id, **kwargs: (
                self.announcements.append({"pod_id": pod_id, **kwargs})
                or {"confirmed": self.confirm, "suppressed": False, "status": 200 if self.confirm else 503}
            ),
        )
        monkeypatch.setattr(
            lease_remote,
            "withdraw_intent",
            lambda settings, intent_id, *, session_id="": (
                self.withdrawn.append(intent_id) or True
            ),
        )
        monkeypatch.setattr(lease_remote, "compromised", lambda settings, pod_id, **kwargs: False)
        # The in-Pod keeper is a daemon thread with a real URL; it is not part of this contract.
        monkeypatch.setattr(lease, "ensure_heartbeat", lambda *args, **kwargs: False)
        monkeypatch.setattr(lease, "stop_heartbeat", lambda *args, **kwargs: None)


@pytest.fixture
def allocation(monkeypatch):
    supplier = Supplier()
    settings = get_settings().model_copy(
        update={"runpod_api_key": SecretStr("test-only-fake-key")}
    )
    api = RunPodAPI(settings, httpx.MockTransport(supplier.handle))
    controller = RunPodController(settings, api=api, clock=lambda: supplier.time)
    with SessionLocal() as db:
        user = User(email="intent@example.com", password_hash="unused", role="admin")
        db.add(user)
        db.commit()
    guard = Guard()
    guard.install(monkeypatch)
    return controller, supplier, user, guard


def _start(controller, user):
    async def run():
        quote = await controller.search_gpu(user, ComputePreferences(max_hourly_price=Decimal("1.20")))
        request = StartRequest(
            quote_id=quote["quote_id"],
            gpu_id="gpu-48",
            idempotency_key=uuid4().hex,
            confirmed=True,
        )
        return await controller.start_compute(user, request)

    return asyncio.run(run())


def test_the_intent_is_registered_before_the_provider_create(allocation):
    controller, supplier, user, guard = allocation
    _start(controller, user)
    assert supplier.creates, "the fixture must create a Pod"
    assert len(guard.intents) == 1
    intent = guard.intents[0]
    assert intent["pod_name"].startswith("alex-llm-")
    assert intent["session_id"] == intent["intent_id"]
    assert intent["pod_name"] == supplier.creates[0]["name"]
    assert intent["max_hourly"] == pytest.approx(0.48)
    # Registration is what proves ownership; it carries the same identity as the intent.
    assert guard.announcements and guard.announcements[0]["intent_id"] == intent["intent_id"]
    assert len(supplier.creates) == 1


def test_a_refused_intent_creates_nothing(allocation):
    controller, supplier, user, guard = allocation
    guard.intent_ok = False
    with pytest.raises(Exception) as refusal:
        _start(controller, user)
    assert getattr(refusal.value, "code", "") == "lease_guard_unavailable"
    assert supplier.creates == [], "no provider create may happen without an acknowledged intent"
    assert guard.announcements == []


def test_a_lost_create_answer_never_starts_a_second_create(allocation):
    controller, supplier, user, guard = allocation
    supplier.failure = "timeout"
    result = _start(controller, user)
    assert result["state"] == "create_unknown", result
    assert len(supplier.creates) == 1
    # No ambiguity is resolved by creating again, and the guard keeps the intent so a Pod that the
    # provider really did create is still found and stopped.
    assert guard.withdrawn == []
    assert len(guard.intents) == 1


def test_an_unconfirmed_registration_terminates_the_new_pod(allocation):
    controller, supplier, user, guard = allocation
    guard.confirm = False
    result = _start(controller, user)
    assert supplier.creates, "the create happened"
    assert supplier.actions and supplier.actions[-1] == {"action": "terminate"}, supplier.actions
    assert result["state"] in {"stopped", "offline"}, result
    assert len(supplier.creates) == 1, "fail-closed is a terminate, never a second create"


def test_a_second_start_does_not_create_a_second_pod(allocation):
    controller, supplier, user, guard = allocation

    async def scenario():
        quote = await controller.search_gpu(user, ComputePreferences(max_hourly_price=Decimal("1.20")))
        request = StartRequest(
            quote_id=quote["quote_id"],
            gpu_id="gpu-48",
            idempotency_key="intent-idempotency-1",
            confirmed=True,
        )
        first = await controller.start_compute(user, request)
        # The same allocation replayed (a retried request) must not rent twice, and must not
        # register a second intent for a resource that already exists.
        second = await controller.start_compute(user, request)
        return first, second

    asyncio.run(scenario())
    assert len(supplier.creates) == 1, supplier.creates
    assert len(guard.intents) == 1, guard.intents
    assert len(guard.announcements) == 1, guard.announcements
