"""A second placement must be visible to the *search*, not only to the create walk.

The staging run of 2026-11-25 pointed the product at US-MO-1/y92bt25ru8, where an L40S was
bookable at $1.09/h, while the configured US-TX-3 volume had no compatible stock at all. The
window answered `gpu_unavailable` and never created a Pod, because the quote was projected from
the configured datacenter alone: `gpu_options()` -> `project_options()`. The create walk already
honoured the placement list; the search did not.

These tests pin both directions: a card bookable only in the added placement is offered and is
created there, and a catalogue where nothing is bookable still reports capacity, not a defect.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.compute.controller import RunPodController
from app.compute.runpod_api import RunPodAPI
from app.compute.schemas import ComputePreferences, StartRequest
from app.config import get_settings
from app.database import SessionLocal
from app.models import User


class TwoDatacenterSupplier:
    """L40S is bookable in US-MO-1 only; the configured US-TX-3 has no compatible stock."""

    def __init__(self):
        self.time = datetime(2026, 11, 25, tzinfo=timezone.utc)
        self.creates: list[dict] = []
        self.pods: list[dict] = []
        self.mo1_stock = "LOW"

    def handle(self, request):
        path = request.url.path
        assert request.url.host == "api.runpod.io"
        if path.endswith("/catalog/gpus"):
            return httpx.Response(
                200,
                json={
                    "gpus": [
                        {
                            "id": "NVIDIA L40S",
                            "name": "NVIDIA L40S",
                            "manufacturer": "NVIDIA",
                            "secure": True,
                            "memory": 48,
                            "price": {"secure": 1.09},
                            "dataCenters": [
                                {"id": "US-TX-3", "availability": "NONE"},
                                {"id": "US-MO-1", "availability": self.mo1_stock},
                            ],
                        },
                        {
                            "id": "NVIDIA H100 80GB HBM3",
                            "name": "NVIDIA H100 80GB HBM3",
                            "manufacturer": "NVIDIA",
                            "secure": True,
                            "memory": 80,
                            "price": {"secure": 4.39},
                            "dataCenters": [{"id": "US-MO-1", "availability": "LOW"}],
                        },
                        {
                            "id": "tiny",
                            "name": "tiny",
                            "manufacturer": "NVIDIA",
                            "secure": True,
                            "memory": 16,
                            "price": {"secure": 0.2},
                            "dataCenters": [{"id": "US-MO-1", "availability": "HIGH"}],
                        },
                    ]
                },
            )
        if "/network-volumes/" in path:
            return httpx.Response(
                200,
                json={
                    "id": "uwgeaie5b0",
                    "name": "storage",
                    "size": 50,
                    "dataCenter": "US-TX-3",
                    "type": "STANDARD",
                },
            )
        if "/catalog/datacenters/" in path:
            return httpx.Response(200, json={"networkVolumeTypes": ["STANDARD"]})
        if path.endswith("/pods") and request.method == "POST":
            body = json.loads(request.content)
            self.creates.append(body)
            pod = {
                "id": "pod-live-test",
                "name": body["name"],
                "status": "RUNNING",
                "cost": 1.09,
                "startedAt": self.time.isoformat(),
                "mounts": body["mounts"],
                "gpu": body["gpu"],
            }
            self.pods.append(pod)
            return httpx.Response(201, json=pod)
        if path.endswith("/pods"):
            return httpx.Response(200, json={"pods": self.pods})
        raise AssertionError(f"Unexpected supplier request {request.method} {path}")


def _controller(supplier: TwoDatacenterSupplier) -> tuple[RunPodController, User]:
    settings = get_settings().model_copy(
        update={
            "runpod_api_key": SecretStr("test-only-fake-key"),
            "runpod_datacenters": "US-MO-1:y92bt25ru8",
        }
    )
    api = RunPodAPI(settings, httpx.MockTransport(supplier.handle))
    controller = RunPodController(settings, api=api, clock=lambda: supplier.time)
    with SessionLocal() as db:
        user = User(email="two-dc@example.com", password_hash="unused", role="admin")
        db.add(user)
        db.commit()
    return controller, user


@pytest.fixture
def two_dc():
    supplier = TwoDatacenterSupplier()
    controller, user = _controller(supplier)
    return controller, supplier, user


def test_the_search_offers_a_card_bookable_only_in_the_added_placement(two_dc):
    controller, _supplier, user = two_dc
    prefs = ComputePreferences(max_hourly_price=Decimal("1.20"))
    controller.save_preferences(user.id, prefs)
    options = asyncio.run(controller.list_gpu_options(user.id))
    selectable = [option for option in options if option.selectable]
    assert [option.id for option in selectable] == ["NVIDIA L40S"]
    assert selectable[0].hourly_rate == Decimal("1.09")


def test_the_quote_reports_gpu_found_not_unavailable(two_dc):
    controller, _supplier, user = two_dc

    async def scenario():
        quote = await controller.search_gpu(user, ComputePreferences(max_hourly_price=Decimal("1.20")))
        status = controller.get_compute_status(user)
        return quote, status

    quote, status = asyncio.run(scenario())
    offered = [option for option in quote["options"] if option.selectable]
    assert [option.id for option in offered] == ["NVIDIA L40S"]
    assert status["state"] == "gpu_found"
    assert status.get("error_code") is None


def test_the_approved_card_is_created_in_that_placement(two_dc):
    controller, supplier, user = two_dc

    async def scenario():
        quote = await controller.search_gpu(user, ComputePreferences(max_hourly_price=Decimal("1.20")))
        request = StartRequest(
            quote_id=quote["quote_id"],
            gpu_id="NVIDIA L40S",
            idempotency_key=str(uuid4()),
            confirmed=True,
        )
        return await controller.start_compute(user, request)

    result = asyncio.run(scenario())
    assert result["state"] == "starting_pod"
    assert supplier.creates, "the product created no Pod at all"
    assert supplier.creates[0]["mounts"]["network"][0]["volumeId"] == "y92bt25ru8"


def test_no_stock_anywhere_is_still_reported_as_capacity(two_dc):
    controller, supplier, user = two_dc
    supplier.mo1_stock = "NONE"

    async def scenario():
        quote = await controller.search_gpu(user, ComputePreferences(max_hourly_price=Decimal("1.20")))
        return quote, controller.get_compute_status(user)

    quote, status = asyncio.run(scenario())
    assert not [option for option in quote["options"] if option.selectable]
    assert status["state"] in {"no_gpu", "searching", "offline"}
    assert supplier.creates == []
