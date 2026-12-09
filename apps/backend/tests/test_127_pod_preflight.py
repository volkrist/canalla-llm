"""The create-Pod payload and its headers must be provable without creating a Pod.

The paid failures started with configuration mistakes that a free inspection could have caught:
a mock provider, a missing key, a wrong port. `create_pod(dry_run=True)` returns the exact body the
provider would receive, and the client now sends a descriptive User-Agent.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from pydantic import SecretStr

from app.compute.runpod_api import RunPodAPI, RunPodError
from app.compute.schemas import GpuOption
from app.config import get_settings


def _settings():
    """A prepared copy, never the cached singleton.

    ``get_settings()`` is an ``lru_cache``: mutating it here left ``llm_provider=llamacpp`` in the
    one Settings object every later test shares, and every chat turn downstream then tried to
    reach a real RunPod (100 failures, all traced back to this helper).
    """
    return get_settings().model_copy(
        update={
            "llm_provider": "llamacpp",
            "llm_api_key": "k" * 48,
            "runpod_api_key": SecretStr("r" * 48),
            "runpod_image": "runpod/pytorch:test",
            "runpod_network_volume_id": "vol-mo1",
            "runpod_datacenter": "US-MO-1",
            "runpod_container_disk": 60,
            "runpod_min_cuda_version": "12.4",
        }
    )


def _gpu() -> GpuOption:
    return GpuOption(
        id="NVIDIA L40S",
        name="L40S",
        vram_gb=48,
        hourly_rate=1.09,
        availability="LOW",
        compatible=True,
        selectable=True,
    )


def test_the_dry_run_payload_is_the_real_one():
    settings = _settings()
    api = RunPodAPI(settings)
    payload = asyncio.run(
        api.create_pod("canalla-preflight", _gpu(), datacenter="US-MO-1", volume_id="vol-mo1", dry_run=True)
    )
    assert payload["image"] == "runpod/pytorch:test"
    assert payload["disk"] >= 60
    assert payload["gpu"]["id"] == "NVIDIA L40S"
    assert payload["dataCenterIds"] == ["US-MO-1"]
    assert payload["mounts"]["network"] == [{"volumeId": "vol-mo1", "path": "/workspace"}]
    assert f"{settings.runpod_gateway_port}/http" in payload["ports"]
    assert f"{settings.runpod_heartbeat_port}/http" in payload["ports"]
    assert payload["env"]["ALEX_LLM_MODEL"] == settings.llm_model
    assert payload["env"]["ALEX_LLM_ROOT"]
    assert payload["env"]["ALEX_LLM_MODEL_PATH"].endswith(".gguf")
    assert payload["env"]["ALEX_LEASE_TOKEN"]
    assert payload["startSsh"] is False
    assert payload["startJupyter"] is False


def test_a_real_provider_requires_a_real_key():
    settings = _settings().model_copy(update={"llm_api_key": "short"})
    with pytest.raises(RunPodError) as error:
        asyncio.run(api_call(settings))
    assert error.value.code == "llm_key_missing"


async def api_call(settings):
    return await RunPodAPI(settings).create_pod(
        "canalla-preflight", _gpu(), dry_run=True
    )


def test_the_provider_request_carries_a_descriptive_user_agent():
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["ua"] = request.headers.get("user-agent", "")
        return httpx.Response(200, json={"pods": []})

    api = RunPodAPI(_settings(), transport=httpx.MockTransport(handler))
    asyncio.run(api.request("GET", "/pods"))
    assert seen["ua"].startswith("Canalla-LLM/")
