"""READ-ONLY RunPod preflight for a paid acceptance window.

Nothing here creates, resumes, stops or adopts anything. It answers the questions the money policy
requires before a Pod may exist: what is the balance, is anything already running, what does the
cheapest compatible GPU cost, and how much of the authorised series is actually left.

Budget arithmetic uses the observed balance, never an assumption:

    affordable = min(cap - spent, balance - reserve)

The reserve is the owner's $8.50 and is never spent. The series cap is $5.00 across every related
run; the spent figure comes from the append-only ledger in artifacts/agent-state.json.

    python artifacts/acceptance-127/live/preflight.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "apps" / "backend"))
sys.path.insert(0, str(REPO / "scripts"))

from app.compute.runpod_api import RunPodAPI  # noqa: E402
from app.config import get_settings  # noqa: E402
from runpod_api_tools import read_provider_secret  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import finance_policy  # noqa: E402

# The only money limit is the real balance (owner, 26 Nov 2026 final). No series cap, no reserve
# line and no working floor live in this script: they all come from the one policy module.


def ledger() -> dict:
    state = json.loads((REPO / "artifacts" / "agent-state.json").read_text(encoding="utf-8"))
    return state.get("money") or {}


async def collect() -> dict:
    key = read_provider_secret()
    settings = get_settings()
    settings.runpod_api_key = type(settings.runpod_api_key)(key)
    api = RunPodAPI(settings)
    report: dict = {
        "at": datetime.now(timezone.utc).isoformat(),
        "credential_present": bool(key),
        "volume_id": settings.runpod_network_volume_id,
        "datacenter": settings.runpod_datacenter,
        "min_vram_gb": settings.runpod_min_vram_gb,
    }
    balance = await api.account_balance()
    report["balance_usd"] = str(balance["balance"])
    report["current_spend_per_hr"] = (
        None if balance["current_spend_per_hr"] is None else str(balance["current_spend_per_hr"])
    )
    pods = await api.list_pods()
    report["pods"] = [
        {
            "name": str(pod.get("name") or "")[:60],
            "status": pod.get("desiredStatus") or pod.get("status"),
            "gpu": str(pod.get("machine", {}).get("gpuTypeId") or "")[:40],
        }
        for pod in pods
    ]
    report["pods_active"] = [
        pod
        for pod in report["pods"]
        if str(pod.get("status") or "").upper() in {"RUNNING", "STARTING", "PROVISIONING", "CREATED"}
    ]
    try:
        volume = await api.volume()
        payload = volume.model_dump() if hasattr(volume, "model_dump") else dict(volume)
        report["volume"] = {
            "id": payload.get("id"),
            "size_gb": payload.get("size"),
            "datacenter": payload.get("dataCenter") or payload.get("data_center"),
            "mount": payload.get("mountPath") or payload.get("mount_path"),
        }
    except Exception as error:  # noqa: BLE001 - a read failure is evidence, not a crash
        report["volume_error"] = f"{type(error).__name__}: {error}"[:300]
    try:
        offers = await api.gpu_offers()
        compatible = []
        for row in offers:
            if int(row.get("vram_gb") or 0) < 48:
                continue
            price = (row.get("price") or {}).get("secure")
            if price is None:
                continue
            centers = {
                center: state
                for center, state in (row.get("data_centers") or {}).items()
                if state not in {"NONE", ""}
            }
            compatible.append(
                {
                    "gpu": row.get("id"),
                    "vram_gb": row.get("vram_gb"),
                    "price_per_hour": str(price),
                    "available_in": centers,
                }
            )
        compatible.sort(key=lambda item: float(item["price_per_hour"]))
        report["cheapest_compatible"] = compatible[:5]
        report["tx3_or_mo1"] = [
            row
            for row in compatible
            if {"US-TX-3", "US-MO-1"} & set(row["available_in"])
        ][:5]
    except Exception as error:  # noqa: BLE001
        report["offers_error"] = f"{type(error).__name__}: {error}"[:300]

    money = ledger()
    spent = Decimal(str(money.get("spent_usd") or 0))
    balance_usd = Decimal(report["balance_usd"])
    cheapest = (report.get("cheapest_compatible") or [{}])[0]
    hourly = Decimal(str(cheapest.get("price_per_hour") or finance_policy.MAX_HOURLY_PRICE_USD))
    verdict = finance_policy.assess(balance_usd, hourly)
    report["budget"] = {
        "authorization": "owner 26 Nov 2026 (final): the whole positive RunPod balance",
        "balance_usd": str(balance_usd),
        "planned_hourly_usd": str(hourly),
        "max_hourly_price_usd": str(finance_policy.MAX_HOURLY_PRICE_USD),
        "window_usd": str(verdict.window_usd),
        "stop_margin_usd": str(verdict.stop_margin_usd),
        "required_usd": str(verdict.required_usd),
        "affordable_usd": str(verdict.affordable_usd),
        "shortfall_usd": str(finance_policy.shortfall_usd(balance_usd, hourly)),
        "historical_spend_usd": str(spent),
        "verdict": "GO" if verdict.ok else "NO-GO",
        "reasons": list(verdict.reasons),
    }
    blockers = []
    if not report["credential_present"]:
        blockers.append("credential_missing")
    if report["pods_active"]:
        blockers.append("pod_already_running")
    blockers.extend(verdict.reasons)
    report["blockers"] = blockers
    report["verdict"] = "READY_FOR_ONE_POD" if not blockers else "DO_NOT_CREATE_POD"
    return report


def main() -> int:
    report = asyncio.run(collect())
    out = Path(__file__).with_name("preflight.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("verdict", "blockers", "budget", "pods_active")}, indent=1))
    return 0 if report["verdict"] == "READY_FOR_ONE_POD" else 3


if __name__ == "__main__":
    raise SystemExit(main())
