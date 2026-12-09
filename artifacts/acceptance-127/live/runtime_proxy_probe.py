"""Why does a ready Pod's /v1/models not answer through the RunPod proxy?

Creates one Pod with the product's own `create_pod`, waits for ALEX_LLM_PHASE=ready in the logs,
then probes both published ports from this host: the authenticated gateway and the lease heartbeat.
Deletes the Pod in a finally block. No product code is changed.

    apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/runtime_proxy_probe.py
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "apps" / "backend"))
sys.path.insert(0, str(REPO / "scripts"))
from runpod_api_tools import key_or_exit, read_logs  # noqa: E402

OUT = Path(__file__).resolve().parent / "runtime-proxy-probe.json"
PLACEMENTS = (("US-TX-3", "uwgeaie5b0"), ("US-MO-1", "y92bt25ru8"))


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def probe(url: str, token: str = "") -> dict:
    headers = {"User-Agent": "canalla-llm/1.2.10 (proxy probe)"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return {
                "url": url,
                "status": response.status,
                "headers": dict(response.headers),
                "body": response.read(2000).decode("utf-8", "replace"),
            }
    except urllib.error.HTTPError as error:
        return {
            "url": url,
            "status": error.code,
            "headers": dict(error.headers or {}),
            "body": error.read(1000).decode("utf-8", "replace"),
        }
    except Exception as error:  # noqa: BLE001
        return {"url": url, "error": f"{error.__class__.__name__}: {error}"}


async def main() -> int:
    os.environ.setdefault("JWT_SECRET", "proxy-probe-0123456789abcdef0123456789")
    os.environ.setdefault("LLM_API_KEY", secrets.token_hex(24))
    os.environ.setdefault("LLM_PROVIDER", "llamacpp")
    os.environ["RUNPOD_API_KEY"] = key_or_exit()
    from app.compute import lease
    from app.compute.runpod_api import RunPodAPI
    from app.compute.schemas import ComputePreferences
    from app.config import get_settings

    settings = get_settings()
    api = RunPodAPI(settings)
    prefs = ComputePreferences(
        max_hourly_price=Decimal("2.19"),
        session_budget=Decimal("20.00"),
        min_vram_gb=48,
        selection="automatic",
        strategy="cheapest",
        allow_community=False,
    )
    chosen = None
    for datacenter, volume in PLACEMENTS:
        settings.runpod_datacenter, settings.runpod_network_volume_id = datacenter, volume
        options = await api.gpu_options(prefs)
        selectable = [option for option in options if option.selectable]
        if selectable:
            chosen = (datacenter, volume, min(selectable, key=lambda item: (item.hourly_rate, item.id)))
            break
    if not chosen:
        print(json.dumps({"ok": False, "reason": "no_selectable_gpu"}, indent=1))
        return 2
    datacenter, volume, gpu = chosen
    settings.runpod_datacenter, settings.runpod_network_volume_id = datacenter, volume
    name = f"canalla-proxy-probe-{int(time.time())}"
    token = lease.session_token(settings.llm_api_key, name)
    result: dict = {
        "started_at": now(),
        "gpu": {"id": gpu.id, "rate": str(gpu.hourly_rate)},
        "placement": {"datacenter": datacenter, "volume": volume},
        "name": name,
        "token_len": len(token),
    }
    pod = None
    captured: dict = {}
    original = api.request

    async def capture(method, path, **kwargs):
        response = await original(method, path, **kwargs)
        if method == "POST" and path == "/pods":
            captured["response"] = response
        return response

    api.request = capture  # type: ignore[method-assign]
    try:
        pod = await api.create_pod(
            name, gpu, datacenter=datacenter, volume_id=volume, timeout=20
        )
        result["pod_id"] = pod.id
        result["create_response"] = captured.get("response")
        ready = False
        deadline = time.time() + 180
        while time.time() < deadline:
            logs = await asyncio.to_thread(read_logs, os.environ["RUNPOD_API_KEY"], pod.id, 8)
            if "ALEX_LLM_PHASE=ready" in logs:
                ready = True
                result["logs_at_ready"] = logs[-3000:]
                break
            await asyncio.sleep(5)
        result["runtime_ready"] = ready
        base = f"https://{pod.id}-9000.proxy.runpod.net"
        result["gateway_models"] = probe(f"{base}/v1/models", settings.llm_api_key)
        result["gateway_root"] = probe(f"{base}/")
        result["heartbeat"] = probe(
            f"https://{pod.id}-9001.proxy.runpod.net/heartbeat", token
        )
        result["ok"] = result["gateway_models"].get("status") == 200
    except Exception as error:  # noqa: BLE001
        result["error"] = f"{error.__class__.__name__}: {error}"
    finally:
        api.request = original  # type: ignore[method-assign]
        if pod is not None:
            try:
                result["logs_final"] = await asyncio.to_thread(
                    read_logs, os.environ["RUNPOD_API_KEY"], pod.id, 8
                )
            except Exception:
                pass
            try:
                await api.terminate_pod(pod.id)
                result["cleanup"] = "terminated"
            except Exception as error:  # noqa: BLE001
                result["cleanup"] = f"{error.__class__.__name__}: {error}"
            try:
                result["pods_after"] = [row.id for row in await api.list_pods()]
            except Exception:
                pass
        result["finished_at"] = now()
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=True, indent=1))
    return 0 if result.get("ok") else 3


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
