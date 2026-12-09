"""The exact payload a paid LIVE run would send, proven without creating a Pod."""

from __future__ import annotations

import asyncio
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from app.compute import lease
from app.compute.runpod_api import RunPodAPI
from app.compute.schemas import GpuOption
from app.config import Settings

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from live_preflight import config_errors  # noqa: E402

KEY = "k" * 48
MODEL = "orcarouter-qwen38-27b-q5km"
VOLUME = "uwgeaie5b0"


def _settings(**overrides) -> Settings:
    values = {
        "jwt_secret": "s" * 48,
        "llm_provider": "llamacpp",
        "llm_api_key": KEY,
        "llm_model": MODEL,
        "runpod_network_volume_id": VOLUME,
        "runpod_datacenter": "US-TX-3",
        "runpod_lease_timeout": 120,
        "runpod_heartbeat_port": 9001,
        "runpod_gateway_port": 9000,
        "runpod_llm_port": 8080,
        "runpod_startup_timeout": 900,
    }
    values.update(overrides)
    return Settings(**values)


def _capture(settings: Settings, *, name: str = "alex-llm-live-preflight"):
    api = RunPodAPI(settings)
    captured: dict = {}

    async def fake_request(method, path, **kwargs):
        captured.update({"method": method, "path": path, **kwargs})
        return {
            "id": "pod-preflight",
            "name": name,
            "status": "RUNNING",
            "cost": 1.09,
            "mounts": {"network": [{"volumeId": VOLUME}]},
        }

    api.request = fake_request  # type: ignore[method-assign]
    gpu = GpuOption(
        id="NVIDIA L40S",
        name="L40S",
        vram_gb=48,
        hourly_rate=Decimal("1.09"),
        availability="LOW",
        compatible=True,
        selectable=True,
    )
    pod = asyncio.run(
        api.create_pod(name, gpu, datacenter="US-TX-3", volume_id=VOLUME, timeout=15)
    )
    return captured, pod


def test_the_live_payload_uses_the_authenticated_runtime_and_publishes_both_ports():
    settings = _settings()
    captured, pod = _capture(settings)
    body = captured["json"]

    assert pod.id == "pod-preflight"
    assert captured["method"] == "POST" and captured["path"] == "/pods"
    assert body["dataCenterIds"] == ["US-TX-3"]
    assert body["gpu"]["id"] == "NVIDIA L40S"
    assert body["cloud"] == "SECURE"
    assert body["ports"] == ["9000/http", "9001/http"]
    assert body["mounts"]["network"] == [{"volumeId": VOLUME, "path": "/workspace"}]
    # The runtime stages the 20 GB GGUF locally before loading it. A 10 GB disk would make that
    # impossible and silently return the Pod to the 18-61 minute mmap path.
    assert body["disk"] >= 60

    env = body["env"]
    assert env["ALEX_GATEWAY_KEY"] == KEY
    assert env["ALEX_LEASE_TOKEN"] == lease.session_token(KEY, "alex-llm-live-preflight")
    assert len(env["ALEX_LEASE_TOKEN"]) == 64
    assert env["ALEX_LEASE_TOKEN"] != KEY
    assert env["ALEX_LEASE_TIMEOUT"] == "120"
    assert env["ALEX_HEARTBEAT_PORT"] == "9001"
    assert env["ALEX_GATEWAY_PORT"] == "9000"
    assert env["ALEX_LLM_PORT"] == "8080"
    assert env["ALEX_LLM_MODEL"] == MODEL
    assert env["ALEX_STARTUP_TIMEOUT"] == "900"
    assert env["ALEX_LLM_ROOT"] == "/workspace"
    assert env["ALEX_LLM_MODEL_PATH"].endswith(
        "models/orcarouter-qwen38/orcarouter_Qwen3.8-27B-Uncensored-Q5_K_M.gguf"
    )

    # The authenticated gateway, not the bare launch script, is the container command.
    assert body["args"].startswith("python3 -u -c ")
    assert "alex-runtime" in body["args"]
    assert "base64.b64decode" in body["args"]


def test_a_mock_provider_cannot_be_mistaken_for_a_live_run():
    """The exact previous-session trap: mock publishes no ports and installs no runtime."""
    settings = _settings(llm_provider="mock")
    captured, _pod = _capture(settings)
    body = captured["json"]
    assert body["ports"] == []
    assert "ALEX_LEASE_TOKEN" not in body["env"]
    assert not body["args"].startswith("python3 -u -c ")
    assert config_errors(settings, datacenter="US-TX-3", volume_id=VOLUME) == [
        "llm_provider_not_llamacpp"
    ]


def test_the_preflight_accepts_the_real_configuration():
    settings = _settings()
    assert config_errors(settings, datacenter="US-TX-3", volume_id=VOLUME) == []
    assert config_errors(_settings(llm_api_key="short"), datacenter="US-TX-3", volume_id=VOLUME) == [
        "llm_api_key_too_short"
    ]
    assert config_errors(_settings(runpod_datacenter=""), datacenter="", volume_id=VOLUME) == [
        "datacenter_missing"
    ]
    assert config_errors(
        _settings(runpod_network_volume_id=""), datacenter="US-TX-3", volume_id=""
    ) == ["network_volume_missing"]
    fake = SimpleNamespace(
        llm_provider="llamacpp",
        llm_api_key=KEY,
        llm_model=MODEL,
        runpod_network_volume_id=VOLUME,
        runpod_datacenter="US-TX-3",
        runpod_lease_timeout=30,
        runpod_startup_timeout=900,
    )
    assert config_errors(fake) == ["lease_timeout_too_short"]


def test_the_lease_token_is_per_pod_name():
    first = lease.session_token(KEY, "alex-llm-session-a")
    second = lease.session_token(KEY, "alex-llm-session-b")
    assert first != second
    assert first == lease.session_token(KEY, "alex-llm-session-a")
