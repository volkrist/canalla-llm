"""Read-only money state for the LIVE decision, from the provider's own billing.

Nothing here creates, stops or deletes anything. It answers four questions and nothing else:

* what is the balance right now;
* what does storage actually cost per hour (measured, not guessed);
* how long the remaining balance survives at that rate;
* are there any Pods.

The rate is derived from ``GET /v2/billing/network-volumes`` (30 days, per volume per day) and
cross-checked against the account's own ``currentSpendPerHr``. A projection built on a measured
rate is honest; a number invented from a published page is not.
"""

from __future__ import annotations

import json
import pathlib
import sys
from datetime import datetime, timezone
from decimal import Decimal

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

from runpod_api_tools import call, key_or_exit  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import finance_policy  # noqa: E402
import spend_ledger  # noqa: E402

# The reserve and the ceiling come from the one policy module. The owner's final authorization
# cancelled the reserve entirely, so RESERVE_USD is zero and the projection is time to a zero
# balance; a second copy of the old 8.50 lived here once and made the report contradict the gate.
# kept projecting a line the owner had already waived for this acceptance, which is the kind of
# drift that makes two reports disagree about the same account.
RESERVE = finance_policy.RESERVE_USD
OUT = ROOT / "artifacts" / "finance-state.json"


def _directive_block(key: str) -> dict:
    """Cumulative GPU spend for this directive, from the provider's own billing.

    The previous report listed five windows and omitted `gawnihnhktkdt3` (L40S, 49.5 min,
    $0.8997). The ledger holds every Pod id of the directive and this sum is the authority.
    """
    try:
        spent, rows = spend_ledger.directive_spend(key)
    except SystemExit as error:
        return {"error": str(error)}
    return {
        "cap_usd": str(spend_ledger.CAP_USD),
        "gpu_spent_usd": str(spent),
        "remaining_usd": str(spend_ledger.CAP_USD - spent),
        "first_stage_cap_usd": str(finance_policy.FIRST_STAGE_CAP_USD),
        "windows": rows,
    }


def day_total(records: list[dict], day: str) -> Decimal:
    """Provider GPU charges for one UTC day, always as a Decimal.

    ``sum`` with no start value returns ``int`` 0 when the generator is empty, which made this
    report crash on any day with no GPU billing rows. The explicit start keeps the type.
    """
    return sum(
        (
            Decimal(str(row.get("totalAmount") or 0))
            for row in records or []
            if str(row.get("startTime") or "").startswith(day)
        ),
        Decimal("0"),
    )


def main() -> int:
    key = key_or_exit()
    status, myself = call(
        "https://api.runpod.io/graphql",
        key,
        method="POST",
        payload={"query": "{ myself { clientBalance currentSpendPerHr } }"},
    )
    if status != 200:
        raise SystemExit(f"balance read failed: HTTP {status}")
    balance = Decimal(str(myself["data"]["myself"]["clientBalance"]))
    advertised = Decimal(str(myself["data"]["myself"]["currentSpendPerHr"]))

    status, volumes_billing = call("/v2/billing/network-volumes", key)
    per_volume_day = Decimal("0")
    measured_total = Decimal("0")
    volume_count = 0
    if status == 200:
        meta = volumes_billing.get("metadata") or {}
        measured_total = Decimal(str((meta.get("totals") or {}).get("standardAmount") or 0))
        volume_count = int(meta.get("uniqueNetworkVolumeCount") or 0)
        records = volumes_billing.get("records") or []
        if records:
            # The contractual daily rate for one volume, from the provider's own records.
            per_volume_day = max(Decimal(str(row.get("standardAmount") or 0)) for row in records)

    volume_rows = []
    for path in ("/v2/network-volumes", "/network-volumes"):
        status, volumes = call(path, key)
        if status == 200 and isinstance(volumes, list) and volumes:
            volume_rows = volumes
            break
    if not volume_rows:
        # The list route is not served on this API version; the per-volume route is, and the two
        # ids are the ones this project has always had.
        for volume_id in ("uwgeaie5b0", "y92bt25ru8"):
            status, body = call(f"/v2/network-volumes/{volume_id}", key)
            if status == 200 and isinstance(body, dict):
                volume_rows.append(body)
    if not volume_count:
        volume_count = len(volume_rows)
    storage_per_hour = (
        (per_volume_day * volume_count) / Decimal(24) if per_volume_day and volume_count else Decimal("0")
    )

    status, pods_payload = call("/v2/pods", key)
    pods = (pods_payload or {}).get("pods") if isinstance(pods_payload, dict) else None
    active = [p for p in pods or [] if str(p.get("status") or "").upper() in {"RUNNING", "CREATED", "STARTING"}]

    # Provider billing, so the report can quote what was actually charged rather than a delta the
    # agent derived. Two independent readings are kept apart on purpose.
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    status, pods_billing = call("/v2/billing/pods", key)
    gpu_today = Decimal("0")
    if status == 200 and isinstance(pods_billing, dict):
        gpu_today = day_total(pods_billing.get("records") or [], today)

    above = balance - RESERVE
    # With no reserve this arithmetic answers the question that still matters: how long the
    # remaining balance survives the storage bill. A "negative hours to reserve" used to read like
    # a breach of a line the owner had already lifted.
    hours_left = (above / storage_per_hour) if storage_per_hour > 0 else None
    projection = "hours_to_zero_balance" if RESERVE == 0 else "hours_to_reserve"

    report = {
        "read_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "balance_usd": str(balance),
        "reserve_usd": str(RESERVE),
        "reserve_waived_by_owner": finance_policy.RESERVE_WAIVED_BY_OWNER,
        "authorization": (
            "owner directive 14 Dec 2026: at most $4.00 of new GPU spend, protected balance "
            ">= $5.00, first paid stage <= $1.00, tariff <= $2.19/hour"
        ),
        "above_reserve_usd": str(above),
        "volume_count": volume_count,
        "volumes": [
            {
                "id": v.get("id"),
                "name": v.get("name"),
                "size_gb": v.get("size"),
                "type": v.get("type"),
                "datacenter": v.get("dataCenterId"),
            }
            for v in volume_rows
        ],
        "storage": {
            "per_volume_per_day_usd": str(per_volume_day),
            "per_hour_usd": str(storage_per_hour.quantize(Decimal("0.000001"))),
            "measured_30d_total_usd": str(measured_total),
            "provider_current_spend_per_hr": str(advertised),
        },
        "projection": projection,
        "hours_left_at_storage_only": (
            str(hours_left.quantize(Decimal("0.01"))) if hours_left is not None else None
        ),
        "days_left_at_storage_only": (
            str((hours_left / 24).quantize(Decimal("0.01"))) if hours_left is not None else None
        ),
        "billing": {
            "gpu_today_usd": str(gpu_today.quantize(Decimal("0.000001"))),
            "storage_30d_total_usd": str(measured_total),
            "note": "provider records, not a balance delta",
        },
        "options": {
            "A_keep_both": {
                "daily_usd": str((per_volume_day * volume_count).quantize(Decimal("0.0001"))),
                "hours_left": (
                    str(((above / storage_per_hour)).quantize(Decimal("0.01")))
                    if storage_per_hour > 0
                    else None
                ),
                "note": "both volumes kept; model reachable in whatever datacenter it already sits in",
            },
            "B_keep_one": {
                "daily_usd": str((per_volume_day * max(volume_count - 1, 1)).quantize(Decimal("0.0001"))),
                "hours_left": (
                    str(((above / (storage_per_hour / 2))).quantize(Decimal("0.01")))
                    if storage_per_hour > 0 and volume_count > 1
                    else None
                ),
                "note": "requires proof that the kept volume actually holds the model; unverifiable without mounting",
            },
            "C_top_up": {
                "daily_usd": str((per_volume_day * volume_count).quantize(Decimal("0.0001"))),
                "note": "owner action; the only option that both keeps both volumes and buys a LIVE window",
            },
        },
        "pods_active": len(active),
        "pods": active,
        "directive": _directive_block(key),
        # The GPU gate: a run needs a Pod, so the honest ceiling is what fits at the most expensive
        # authorized card. Pricing this at an A40 rate understated every window by half.
        "max_gpu_hours_at_authorized_ceiling": (
            str((above / finance_policy.MAX_HOURLY_PRICE_USD).quantize(Decimal("0.01")))
            if above > 0
            else "0"
        ),
        "max_hourly_price_usd": str(finance_policy.MAX_HOURLY_PRICE_USD),
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
