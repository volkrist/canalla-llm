"""Cumulative GPU spend for the owner's directive, verified at the provider.

The cap is cumulative, not per process: the directive allows **$4.00 of new GPU money across every
paid window**, and a harness that only compared its own `--max-spend` allowed a later window after
earlier ones had already spent most of it. The provider's own billing is the authority
(`GET /v2/billing/pods` returns `gpuAmount` per Pod), and the ledger records *which* Pods belong to
the directive so the sum is reproducible after a restart or on another machine.

The six windows of 14 Dec 2026 are seeded because they were paid under this directive's budget:

    7cbrtwo4jn1ops  0.304991   16.79 min  L40S
    pmo58vrg6w0ad5  0.305645    8.37 min  A100
    bi7lknrraiu9sp  0.172947    9.52 min  L40S
    gawnihnhktkdt3  0.899637   49.52 min  L40S   (aborted window, omitted from the first report)
    5dlyeg0prs1qqe  0.517123   14.17 min  A100
    1xjh1f65zmoxlz  0.186115    5.10 min  A100
    ---------------------------------------
    GPU total       2.386458

A previous report said 2.301 because it omitted `gawnihnhktkdt3`; that is corrected here.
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

LEDGER = ROOT / "artifacts" / "private" / "gpu-spend-ledger.json"
DIRECTIVE_START = "2026-12-14T00:00:00Z"
SEED_PODS = (
    "7cbrtwo4jn1ops",
    "pmo58vrg6w0ad5",
    "bi7lknrraiu9sp",
    "gawnihnhktkdt3",
    "5dlyeg0prs1qqe",
    "1xjh1f65zmoxlz",
)
CAP_USD = Decimal("4.00")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load() -> dict:
    if LEDGER.is_file():
        try:
            data = json.loads(LEDGER.read_text(encoding="utf-8"))
        except ValueError:
            data = {}
    else:
        data = {}
    pods = data.get("pods") if isinstance(data.get("pods"), list) else []
    known = {str(item.get("pod_id") or "") for item in pods if isinstance(item, dict)}
    for pod_id in SEED_PODS:
        if pod_id not in known:
            pods.append({"pod_id": pod_id, "seeded": True})
    data = {"directive_start": DIRECTIVE_START, "cap_usd": str(CAP_USD), "pods": pods}
    save(data)
    return data


def save(data: dict) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def register(pod_id: str, **meta) -> None:
    data = load()
    pods = data["pods"]
    for item in pods:
        if str(item.get("pod_id") or "") == pod_id:
            item.update({key: value for key, value in meta.items() if value is not None})
            save(data)
            return
    pods.append({"pod_id": pod_id, "registered_at": _now(), **meta})
    save(data)


def provider_costs(key: str) -> dict[str, Decimal]:
    """GPU amount per Pod, straight from the provider's billing records."""
    status, body = call("/v2/billing/pods", key)
    if status != 200 or not isinstance(body, dict):
        raise SystemExit(f"billing read failed: HTTP {status}")
    costs: dict[str, Decimal] = {}
    for row in body.get("records") or []:
        if not isinstance(row, dict):
            continue
        pod_id = str(row.get("podId") or "")
        if not pod_id:
            continue
        costs[pod_id] = costs.get(pod_id, Decimal(0)) + Decimal(str(row.get("gpuAmount") or 0))
    return costs


def directive_spend(key: str) -> tuple[Decimal, list[dict]]:
    """(GPU spend of every directive window, per-window rows). Fails closed on no answer."""
    data = load()
    costs = provider_costs(key)
    rows = []
    total = Decimal(0)
    for item in data["pods"]:
        pod_id = str(item.get("pod_id") or "")
        amount = costs.get(pod_id, Decimal(0))
        total += amount
        rows.append({"pod_id": pod_id, "gpu_usd": str(amount), "seeded": bool(item.get("seeded"))})
    return total, rows


def main() -> int:
    key = key_or_exit()
    total, rows = directive_spend(key)
    remaining = CAP_USD - total
    print(
        json.dumps(
            {
                "read_at": _now(),
                "cap_usd": str(CAP_USD),
                "directive_gpu_spent_usd": str(total),
                "remaining_usd": str(remaining),
                "windows": rows,
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0 if remaining > 0 else 4


if __name__ == "__main__":
    raise SystemExit(main())
