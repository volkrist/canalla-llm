"""Raw RunPod capacity evidence: every offer, every placement, no conclusion by assertion.

Read-only catalogue calls only. No Pod is created and no GPU is started. Each offer records its
VRAM, both tier prices, the availability the provider reports for the placement's datacenter, and
the specific reason it is not selectable (or that it is).

    apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/capacity_probe.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "apps" / "backend"))
sys.path.insert(0, str(REPO / "scripts"))

OUT = Path(__file__).resolve().parent / "capacity-probe.json"
PLACEMENTS = (("US-TX-3", "uwgeaie5b0"), ("US-MO-1", "y92bt25ru8"))
IN_STOCK = {"LOW", "MEDIUM", "HIGH"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def classify(row: dict, datacenter: str, min_vram: int, max_price: Decimal, allow_community: bool) -> dict:
    availability = str((row.get("data_centers") or {}).get(datacenter) or "MISSING")
    secure = bool(row.get("secure"))
    price = row.get("price", {}).get("secure")
    community_price = row.get("price", {}).get("community")
    vram = int(row.get("vram_gb") or 0)
    effective_price = price if secure else community_price
    if not secure and not allow_community:
        exclusion = "cloud_policy_community_disabled"
    elif vram < min_vram:
        exclusion = "insufficient_vram"
    elif effective_price is None or Decimal(effective_price) > max_price:
        exclusion = "price_limit"
    elif availability not in IN_STOCK:
        exclusion = "no_stock"
    else:
        exclusion = None
    return {
        "datacenter": datacenter,
        "availability": availability,
        "secure": secure,
        "community": bool(row.get("community")),
        "vram_gb": vram,
        "secure_price_per_hr": str(price) if price is not None else None,
        "community_price_per_hr": str(community_price) if community_price is not None else None,
        "effective_price_per_hr": str(effective_price) if effective_price is not None else None,
        "compatible": vram >= min_vram,
        "within_price": effective_price is not None and Decimal(effective_price) <= max_price,
        "selectable": exclusion is None,
        "exclusion": exclusion,
    }


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--interval", type=float, default=30.0)
    args = parser.parse_args()

    from runpod_api_tools import key_or_exit

    os.environ["JWT_SECRET"] = "capacity-probe-0123456789abcdef0123456789"
    os.environ["RUNPOD_API_KEY"] = key_or_exit()
    from app.compute.runpod_api import RunPodAPI
    from app.config import get_settings

    settings = get_settings()
    api = RunPodAPI(settings)
    min_vram = int(settings.runpod_min_vram_gb)
    max_price = Decimal("2.19")
    allow_community = bool(settings.runpod_allow_community_cloud)
    result: dict = {
        "started_at": now(),
        "method": "GET /catalog/gpus include=AVAILABILITY, one read per round; no Pod created",
        "filters": {
            "min_vram_gb": min_vram,
            "max_hourly_price_usd": str(max_price),
            "allow_community": allow_community,
            "in_stock_values": sorted(IN_STOCK),
        },
        "placements": [{"datacenter": dc, "volume": vol} for dc, vol in PLACEMENTS],
        "rounds": [],
        "money_spent_usd": "0.00",
        "pod_created": False,
    }
    try:
        for index in range(max(1, args.rounds)):
            read_at = now()
            started = time.time()
            try:
                rows = await api.gpu_offers()
                error = None
            except Exception as failure:  # noqa: BLE001 - the typed failure is the evidence
                rows, error = [], f"{failure.__class__.__name__}: {failure}"
            offers = []
            summary = {
                dc: {
                    "offers": 0,
                    "compatible": 0,
                    "within_price": 0,
                    "in_stock": 0,
                    "selectable": 0,
                    "reasons": {},
                }
                for dc, _ in PLACEMENTS
            }
            for row in rows:
                record = {
                    "id": row.get("id"),
                    "name": row.get("name"),
                    "vram_gb": row.get("vram_gb"),
                    "secure": row.get("secure"),
                    "community": row.get("community"),
                    "data_centers": row.get("data_centers") or {},
                    "price": {
                        key: str(value) if value is not None else None
                        for key, value in (row.get("price") or {}).items()
                    },
                    "placements": [],
                }
                for datacenter, _volume in PLACEMENTS:
                    decision = classify(row, datacenter, min_vram, max_price, allow_community)
                    record["placements"].append(decision)
                    bucket = summary[datacenter]
                    bucket["offers"] += 1
                    bucket["compatible"] += 1 if decision["compatible"] else 0
                    bucket["within_price"] += 1 if decision["within_price"] else 0
                    bucket["in_stock"] += 1 if decision["availability"] in IN_STOCK else 0
                    bucket["selectable"] += 1 if decision["selectable"] else 0
                    reason = decision["exclusion"] or "selectable"
                    bucket["reasons"][reason] = bucket["reasons"].get(reason, 0) + 1
                offers.append(record)
            result["rounds"].append(
                {
                    "index": index + 1,
                    "read_at": read_at,
                    "elapsed_seconds": round(time.time() - started, 3),
                    "provider_error": error,
                    "offers": offers,
                    "summary": summary,
                }
            )
            if index + 1 < args.rounds:
                await asyncio.sleep(max(0.0, args.interval))
    finally:
        result["finished_at"] = now()
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(json.dumps({key: result[key] for key in ("started_at", "finished_at", "filters", "money_spent_usd", "pod_created")}, indent=1))
        for round_row in result["rounds"]:
            print(f"round {round_row['index']} at {round_row['read_at']} error={round_row['provider_error']}")
            for dc, bucket in round_row["summary"].items():
                print(f"  {dc}: {bucket}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
