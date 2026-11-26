"""READ-ONLY preflight across both Network Volumes and both datacenters.

The previous session checked only US-TX-3. This one treats US-TX-3 and US-MO-1 as equal
placements, confirms that both volumes exist with their real size and datacenter, and asks the
product's own allocation policy what is bookable at each of them. Nothing here creates, resumes,
stops or deletes anything.

    python artifacts/acceptance-127/live/preflight-both.py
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

from app.compute.candidates import Placement, build_plan
from app.compute.runpod_api import RunPodAPI, RunPodError
from app.config import get_settings
from runpod_api_tools import read_provider_secret

sys.path.insert(0, str(Path(__file__).resolve().parent))
import finance_policy

CAP_USD = finance_policy.SERIES_CAP_USD
RESERVE_USD = finance_policy.RESERVE_USD
AUTHORIZED_CEILING = str(finance_policy.MAX_HOURLY_PRICE_USD)
CEILINGS = ("0.52", "1.20", AUTHORIZED_CEILING, "5.00")
KNOWN = (
    ("uwgeaie5b0", "US-TX-3"),
    ("y92bt25ru8", "US-MO-1"),
)


async def volume_detail(api: RunPodAPI, volume_id: str) -> dict:
    try:
        payload = await api.request("GET", f"/network-volumes/{volume_id}")
        if isinstance(payload, dict):
            return {
                "id": payload.get("id", volume_id),
                "name": payload.get("name"),
                "size_gb": payload.get("size"),
                "datacenter": payload.get("dataCenter") or payload.get("data_center"),
                "type": payload.get("type"),
            }
        return {"id": volume_id, "raw": str(payload)[:200]}
    except RunPodError as error:
        return {"id": volume_id, "error": f"{error.code}: {error}"[:300]}


async def collect() -> dict:
    key = read_provider_secret()
    settings = get_settings()
    settings.runpod_api_key = type(settings.runpod_api_key)(key)
    api = RunPodAPI(settings)
    report: dict = {
        "at": datetime.now(timezone.utc).isoformat(),
        "credential_present": bool(key),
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
        listing = await api.request("GET", "/network-volumes")
        report["volume_list"] = (
            listing if isinstance(listing, (list, dict)) else str(listing)[:300]
        )
    except RunPodError as error:
        report["volume_list_error"] = f"{error.code}: {error}"[:200]

    report["volumes"] = {}
    for volume_id, expected_dc in KNOWN:
        detail = await volume_detail(api, volume_id)
        detail["expected_datacenter"] = expected_dc
        report["volumes"][volume_id] = detail

    offers = await api.gpu_offers()
    report["catalogue_rows"] = len(offers)
    report["placement_plans"] = {}
    for volume_id, datacenter in KNOWN:
        placement = Placement(datacenter=datacenter, volume_id=volume_id)
        plans = {}
        for ceiling in CEILINGS:
            plan = build_plan(
                offers,
                min_vram_gb=48,
                max_hourly_price=Decimal(ceiling),
                placements=(placement,),
                tiers=("SECURE",),
            )
            plans[ceiling] = {
                "reason": plan.reason,
                "candidates": [candidate.audit() for candidate in plan.candidates[:5]],
            }
        report["placement_plans"][f"{datacenter}/{volume_id}"] = plans
    compatible = sorted(
        (
            {
                "gpu": row.get("id"),
                "vram_gb": row.get("vram_gb"),
                "secure_price": str((row.get("price") or {}).get("secure")),
                "bookable_in": {
                    center: state
                    for center, state in (row.get("data_centers") or {}).items()
                    if state in {"LOW", "MEDIUM", "HIGH"}
                },
            }
            for row in offers
            if int(row.get("vram_gb") or 0) >= 48
        ),
        key=lambda row: float(row["secure_price"] or 999),
    )
    report["compatible_offers"] = compatible

    money = json.loads((REPO / "artifacts" / "agent-state.json").read_text(encoding="utf-8"))
    spent = Decimal(str((money.get("money") or {}).get("spent_usd") or 0))
    task_spent = Decimal(str((money.get("money") or {}).get("task_spend_usd") or 0))
    balance_usd = Decimal(report["balance_usd"])
    # The cheapest bookable candidate inside the authorized ceiling decides the required window; a
    # preflight with no candidate still reports the authorization so the shortfall is explicit.
    accepted = (
        (report["placement_plans"].get("US-MO-1/y92bt25ru8") or {}).get(AUTHORIZED_CEILING) or {}
    )
    candidates = accepted.get("candidates") or []
    hourly = (
        min(Decimal(str(row["hourly_rate"])) for row in candidates)
        if candidates
        else finance_policy.MAX_HOURLY_PRICE_USD
    )
    verdict = finance_policy.assess(balance_usd, spent, hourly, task_spent=task_spent)
    report["budget"] = {
        "series_cap_usd": str(CAP_USD),
        "series_spent_usd": str(spent),
        "series_remaining_usd": str(verdict.series_remaining_usd),
        "task_spent_usd": str(task_spent),
        "task_remaining_usd": str(
            finance_policy.TASK_SPEND_CAP_USD - task_spent
        ),
        "reserve_usd": str(RESERVE_USD),
        "balance_usd": str(balance_usd),
        "above_reserve_usd": str(verdict.above_reserve_usd),
        "affordable_usd": str(verdict.affordable_usd),
        "max_hourly_price_usd": str(finance_policy.MAX_HOURLY_PRICE_USD),
        "per_task_cap_usd": str(verdict.per_task_cap_usd),
        "planned_hourly_usd": str(hourly),
        "worst_case_with_retry_usd": str(verdict.worst_case_usd),
        "required_above_reserve_usd": str(verdict.required_usd),
        "shortfall_usd": str(finance_policy.shortfall_usd(balance_usd, hourly)),
        "verdict": "GO" if verdict.ok else "NO-GO",
        "reasons": list(verdict.reasons),
    }
    return report


def main() -> int:
    report = asyncio.run(collect())
    out = Path(__file__).with_name("preflight-both.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    summary = {
        "volumes": report["volumes"],
        "pods_active": len(report["pods_active"]),
        "plans": {
            key: {ceiling: value["reason"] for ceiling, value in plans.items()}
            for key, plans in report["placement_plans"].items()
        },
        "budget": report["budget"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
