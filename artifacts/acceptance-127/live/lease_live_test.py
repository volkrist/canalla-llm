"""LIVE proof that the Pod stops itself when the client heartbeat disappears.

Creates one real Pod with a short in-Pod lease, waits for the model to be ready, sends one heartbeat,
then stops refreshing. If the Pod exits by itself, the provider API will show it and billing ends.
The script terminates anything still running in a finally block.

    apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/lease_live_test.py
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
import time
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "apps" / "backend"))
sys.path.insert(0, str(REPO / "scripts"))
from runpod_api_tools import key_or_exit, read_logs  # noqa: E402
from live_preflight import config_errors  # noqa: E402

LEASE_SECONDS = 300
OUT = Path(__file__).resolve().parent / "lease-live.json"
os.environ.setdefault("JWT_SECRET", "lease-live-test-0123456789abcdef0123456789")
os.environ.setdefault("LLM_API_KEY", secrets.token_hex(24))
# Without this the provider stays `mock`: the Pod runs only start-llm.sh, never the runtime that
# publishes the gateway port, and the readiness poll can only time out.
os.environ.setdefault("LLM_PROVIDER", "llamacpp")
# The provider key lives in the Credential Manager, exactly as the installed product stores it.
os.environ["RUNPOD_API_KEY"] = key_or_exit()
os.environ["RUNPOD_LEASE_TIMEOUT"] = str(LEASE_SECONDS)
os.environ.setdefault("RUNPOD_HEARTBEAT_PORT", "9001")

from app.compute import lease as lease_client  # noqa: E402
from app.compute.runpod_api import RunPodAPI  # noqa: E402
from app.compute.schemas import ComputePreferences  # noqa: E402
from app.config import get_settings  # noqa: E402

LEASE_NAME = "alex-llm-lease-test"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ready(pod_id: str, key: str) -> bool:
    request = urllib.request.Request(
        f"https://{pod_id}-9000.proxy.runpod.net/v1/models",
        headers={"Authorization": f"Bearer {key}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status == 200
    except Exception:  # noqa: BLE001 - not ready yet
        return False


def heartbeat(pod_id: str, token: str) -> bool:
    request = urllib.request.Request(
        f"https://{pod_id}-9001.proxy.runpod.net/heartbeat",
        data=b"",
        method="POST",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status == 200
    except Exception:  # noqa: BLE001
        return False


async def main() -> int:
    settings = get_settings()
    errors = config_errors(settings)
    if errors:
        print(
            json.dumps(
                {"ok": False, "reason": "live_preflight_failed", "errors": errors}, indent=1
            )
        )
        return 2
    api = RunPodAPI(settings)
    print(
        "effective "
        + json.dumps(
            {
                "provider": settings.llm_provider,
                "key_len": len(settings.llm_api_key),
                "model": settings.llm_model,
                "lease_timeout": settings.runpod_lease_timeout,
                "gateway_port": settings.runpod_gateway_port,
                "heartbeat_port": settings.runpod_heartbeat_port,
                "startup_timeout": settings.runpod_startup_timeout,
            }
        ),
        flush=True,
    )
    prefs = ComputePreferences(
        max_hourly_price=Decimal("2.19"),
        session_budget=Decimal("20.00"),
        min_vram_gb=48,
        selection="automatic",
        strategy="cheapest",
        allow_community=False,
    )
    placements = []
    for datacenter, volume in (
        (settings.runpod_datacenter, settings.runpod_network_volume_id),
        ("US-MO-1", "y92bt25ru8"),
        ("US-TX-3", "uwgeaie5b0"),
    ):
        if (datacenter, volume) not in placements:
            placements.append((datacenter, volume))
    gpu = None
    for round_index in range(4):
        for datacenter, volume in placements:
            settings.runpod_datacenter = datacenter
            settings.runpod_network_volume_id = volume
            offers = await api.gpu_options(prefs)
            selectable = [offer for offer in offers if offer.selectable]
            if selectable:
                gpu = min(selectable, key=lambda offer: (offer.hourly_rate, offer.id))
                chosen = (datacenter, volume)
                break
        if gpu is not None:
            break
        if round_index < 3:
            await asyncio.sleep(30)
    if gpu is None:
        print(
            json.dumps(
                {
                    "ok": False,
                    "reason": "gpu_capacity_unavailable_in_both_datacenters",
                    "placements": placements,
                }
            )
        )
        return 2
    settings.runpod_datacenter, settings.runpod_network_volume_id = chosen
    print(f"gpu={gpu.id} rate={gpu.hourly_rate}", flush=True)
    result: dict = {
        "started_at": now(),
        "lease_seconds": LEASE_SECONDS,
        "gpu": {"id": gpu.id, "rate": str(gpu.hourly_rate)},
        "placement": {"datacenter": settings.runpod_datacenter, "volume": settings.runpod_network_volume_id},
        "build": {"version": getattr(settings, "product_version", "")},
    }
    pod = None
    try:
        pod = await api.create_pod(
            LEASE_NAME,
            gpu,
            cloud=gpu.cloud if hasattr(gpu, "cloud") else None,
            datacenter=gpu.datacenter if hasattr(gpu, "datacenter") else None,
            volume_id=settings.runpod_network_volume_id,
            storage_type=getattr(gpu, "storage_type", None),
        )
        result["pod_id"] = pod.id
        result["pod_created_at"] = now()
        token = lease_client.session_token(settings.llm_api_key, LEASE_NAME)
        # A real client heartbeats during startup too, and an unauthenticated request must fail.
        result["unauthenticated_heartbeat"] = heartbeat(pod.id, "0" * 64)
        startup_beats = 0
        print(f"pod={pod.id}", flush=True)
        deadline = time.time() + 3600
        last_log = time.time()
        while time.time() < deadline:
            pod = await api.get_pod(pod.id)
            if pod.status in {"EXITED", "TERMINATED", "ERROR"}:
                result["failed_before_ready"] = pod.status
                result["logs"] = await asyncio.to_thread(
                    read_logs, os.environ["RUNPOD_API_KEY"], pod.id, 5
                )
                return 3
            if heartbeat(pod.id, token):
                startup_beats += 1
            if time.time() - last_log >= 15:
                result["logs"] = await asyncio.to_thread(
                    read_logs, os.environ["RUNPOD_API_KEY"], pod.id, 8
                )
                last_log = time.time()
            if ready(pod.id, settings.llm_api_key):
                break
            await asyncio.sleep(10)
        else:
            result["failed_before_ready"] = "timeout"
            result["logs"] = await asyncio.to_thread(
                read_logs, os.environ["RUNPOD_API_KEY"], pod.id, 6
            )
            return 3
        result["startup_heartbeats"] = startup_beats
        result["ready_at"] = now()
        print("ready", flush=True)
        result["heartbeat_1"] = heartbeat(pod.id, token)
        await asyncio.sleep(60)
        result["heartbeat_2_at"] = now()
        result["heartbeat_2"] = heartbeat(pod.id, token)
        # Stop refreshing here. The Pod must decide on its own.
        result["last_heartbeat_at"] = now()
        stopped = None
        deadline = time.time() + LEASE_SECONDS + 240
        while time.time() < deadline:
            pod = await api.get_pod(pod.id)
            if pod.status in {"EXITED", "TERMINATED"}:
                stopped = pod.status
                break
            await asyncio.sleep(10)
        result["final_status"] = pod.status
        result["self_stopped"] = stopped is not None
        result["stopped_at"] = now() if stopped else None
        result["pods_after"] = [row.id for row in await api.list_pods()]
        result["ok"] = stopped is not None
        return 0 if stopped else 4
    finally:
        if pod is not None:
            try:
                current = await api.get_pod(pod.id)
                if current.status not in {"EXITED", "TERMINATED"}:
                    await api.terminate_pod(pod.id)
                    result["cleanup"] = "terminated_by_test"
            except Exception as error:  # noqa: BLE001
                result["cleanup"] = f"cleanup_failed:{error}"
            try:
                result["pods_final"] = [row.id for row in await api.list_pods()]
            except Exception:  # noqa: BLE001
                pass
        result["finished_at"] = now()
        result["ok"] = bool(result.get("self_stopped"))
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=True, indent=1, default=str))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
