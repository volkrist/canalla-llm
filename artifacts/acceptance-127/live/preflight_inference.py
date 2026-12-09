"""Free preflight of the exact create-Pod payload, before any GPU is rented.

It reads the live catalogue (read-only), builds the body `create_pod` would send, and validates the
image, disk, ports, mount, model path, lease fields and client identity. Nothing is created and no
secret is written to the evidence file.

    python artifacts/acceptance-127/live/preflight_inference.py
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "apps" / "backend"))
sys.path.insert(0, str(REPO / "scripts"))

OUT = HERE / "preflight-inference.json"
PLACEMENTS = (("US-TX-3", "uwgeaie5b0"), ("US-MO-1", "y92bt25ru8"))
MODEL = "orcarouter-qwen38-27b-q5km"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def redacted(payload: dict) -> dict:
    clone = json.loads(json.dumps(payload))
    environment = clone.get("env") or {}
    for key in ("ALEX_GATEWAY_KEY", "ALEX_LEASE_TOKEN"):
        if key in environment:
            environment[key] = "<redacted>"
    return clone


async def main() -> int:
    os.environ.setdefault("JWT_SECRET", "preflight-0123456789abcdef0123456789")
    from runpod_api_tools import key_or_exit

    os.environ["RUNPOD_API_KEY"] = key_or_exit()
    os.environ.setdefault("LLM_PROVIDER", "llamacpp")
    os.environ.setdefault("LLM_API_KEY", secrets.token_hex(24))
    os.environ.setdefault("LLM_MODEL", MODEL)
    os.environ.setdefault("LLM_CONTEXT_WINDOW", "32768")

    from app.compute.runpod_api import RunPodAPI
    from app.compute.schemas import ComputePreferences
    from app.config import get_settings
    from app.product import VERSION

    settings = get_settings()
    problems: list[str] = []
    if settings.llm_provider != "llamacpp":
        problems.append(f"llm_provider={settings.llm_provider}")
    if settings.llm_model != MODEL:
        problems.append(f"llm_model={settings.llm_model}")
    if int(settings.llm_context_window) != 32768:
        problems.append(f"context_window={settings.llm_context_window}")
    if len(settings.llm_api_key) < 32:
        problems.append("llm_api_key_too_short")
    if int(settings.runpod_min_vram_gb) < 48:
        problems.append(f"min_vram={settings.runpod_min_vram_gb}")

    api = RunPodAPI(settings)
    prefs = ComputePreferences(
        max_hourly_price=Decimal("2.19"),
        session_budget=Decimal("20.00"),
        min_vram_gb=48,
        selection="automatic",
        strategy="cheapest",
        allow_community=False,
    )
    candidates: list[dict] = []
    for datacenter, volume in PLACEMENTS:
        settings.runpod_datacenter = datacenter
        settings.runpod_network_volume_id = volume
        try:
            offers = await api.gpu_options(prefs)
        except Exception as error:  # noqa: BLE001 - the typed failure is the evidence
            problems.append(f"catalogue:{datacenter}:{type(error).__name__}")
            continue
        for offer in offers:
            candidates.append(
                {
                    "gpu": offer.id,
                    "rate": str(offer.hourly_rate),
                    "vram_gb": offer.vram_gb,
                    "datacenter": datacenter,
                    "volume": volume,
                    "selectable": offer.selectable,
                    "reason": offer.reason,
                }
            )
    selectable = [row for row in candidates if row["selectable"]]
    compatible = [row for row in candidates if int(row["vram_gb"]) >= 48]
    chosen = min(selectable, key=lambda row: (Decimal(row["rate"]), row["gpu"])) if selectable else None
    proposed = chosen or (min(compatible, key=lambda row: (Decimal(row["rate"]), row["gpu"])) if compatible else None)
    payload = None
    if proposed is not None:
        settings.runpod_datacenter = proposed["datacenter"]
        settings.runpod_network_volume_id = proposed["volume"]

        offer = SimpleNamespace(id=proposed["gpu"], hourly_rate=Decimal(proposed["rate"]))

        payload = await api.create_pod(
            "canalla-preflight",
            offer,
            datacenter=proposed["datacenter"],
            volume_id=proposed["volume"],
            dry_run=True,
        )
        checks = {
            "image": bool(payload.get("image")),
            "disk": int(payload.get("disk") or 0) >= 60,
            "ports": f"{settings.runpod_gateway_port}/http" in payload.get("ports", [])
            and f"{settings.runpod_heartbeat_port}/http" in payload.get("ports", []),
            "network_mount": payload.get("mounts", {}).get("network")
            == [{"volumeId": proposed["volume"], "path": "/workspace"}],
            "model": payload.get("env", {}).get("ALEX_LLM_MODEL") == MODEL,
            "model_path": str(payload.get("env", {}).get("ALEX_LLM_MODEL_PATH") or "").endswith(".gguf"),
            "lease": bool(payload.get("env", {}).get("ALEX_LEASE_TOKEN")),
            "gateway_key": bool(payload.get("env", {}).get("ALEX_GATEWAY_KEY")),
            "no_ssh": payload.get("startSsh") is False,
        }
        problems.extend(name for name, ok in checks.items() if not ok)
    else:
        checks = {}
        problems.append("no_compatible_offer_in_either_placement")

    report = {
        "at": now(),
        "provider": settings.llm_provider,
        "model": settings.llm_model,
        "context_window": int(settings.llm_context_window),
        "min_vram_gb": int(settings.runpod_min_vram_gb),
        "user_agent": f"Canalla-LLM/{VERSION}",
        "placements": [{"datacenter": dc, "volume": vol} for dc, vol in PLACEMENTS],
        "candidates": sorted(candidates, key=lambda row: Decimal(row["rate"]))[:40],
        "selectable_count": len(selectable),
        "chosen": chosen,
        "proposed_for_payload": proposed,
        "payload": redacted(payload) if payload else None,
        "checks": checks,
        "problems": problems,
        "ok": not problems,
        "money_spent_usd": "0.00",
        "pod_created": False,
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"ok": report["ok"], "selectable": len(selectable), "problems": problems}, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
