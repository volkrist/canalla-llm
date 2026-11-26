"""Write the auditable continuation of the money authorization and the ARMED execution manifest.

Nothing is created here. The files are the precondition a paid window must satisfy: the cumulative
series spend carried forward, the reserve that is never spent, exactly one Pod, the placement that
was actually bookable, and the hashes of the scenario that will run.

    python artifacts/acceptance-127/live/make_armed.py
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
import finance_policy

ORIGINAL_BATCH = finance_policy.ORIGINAL_BATCH
CAP_USD = finance_policy.SERIES_CAP_USD
RESERVE_USD = finance_policy.RESERVE_USD
MAX_PODS = finance_policy.MAX_PODS
AUTHORIZED_CEILING = str(finance_policy.MAX_HOURLY_PRICE_USD)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO, capture_output=True, text=True, check=False
    ).stdout.strip()


def main() -> int:
    preflight = json.loads((HERE / "preflight-both.json").read_text(encoding="utf-8"))
    state = json.loads((REPO / "artifacts" / "agent-state.json").read_text(encoding="utf-8"))
    money = state.get("money") or {}
    spent = Decimal(str(money.get("spent_usd") or 0))
    task_spent = Decimal(str(money.get("task_spend_usd") or 0))
    # A fresh read of the account beats a stored preflight: the balance moves every hour on its
    # own (network-volume storage), and a stale number is exactly how a reserve gets crossed.
    finance_path = REPO / "artifacts" / "finance-state.json"
    if finance_path.is_file():
        finance = json.loads(finance_path.read_text(encoding="utf-8"))
        balance = Decimal(str(finance["balance_usd"]))
        preflight_balance = Decimal(str(preflight["balance_usd"]))
        balance_note = f"finance_now {finance['read_at']}; preflight was {preflight_balance}"
    else:
        balance = Decimal(str(preflight["balance_usd"]))
        balance_note = f"preflight only ({preflight.get('at')})"
    affordable = min(CAP_USD - spent, balance - RESERVE_USD)

    mo1 = preflight["placement_plans"].get("US-MO-1/y92bt25ru8", {}).get(AUTHORIZED_CEILING) or {}
    candidates = mo1.get("candidates") or []
    hourly = (
        min(Decimal(str(row["hourly_rate"])) for row in candidates)
        if candidates
        else finance_policy.MAX_HOURLY_PRICE_USD
    )
    verdict = finance_policy.assess(balance, spent, hourly, task_spent=task_spent)
    affordable = verdict.affordable_usd
    blockers: list[str] = []
    if preflight.get("pods_active"):
        blockers.append("pod_already_running")
    blockers.extend(verdict.reasons)
    if not candidates:
        blockers.append("no_bookable_candidate_in_mo1")
    if (preflight["volumes"].get("y92bt25ru8") or {}).get("datacenter") != "US-MO-1":
        blockers.append("mo1_volume_missing")

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    authorization = {
        "schema": 1,
        "kind": "continuation",
        "original_batch_id": ORIGINAL_BATCH,
        "created_at": now,
        "inherits_cap_usd": str(CAP_USD),
        "cumulative_spend_usd": str(spent),
        "new_cap_usd": None,
        "note": (
            "The owner's $7.00 series cap (26 Nov 2026) is the only cumulative limit; this "
            "continuation adds no budget of its own, and at most $2.00 of additional GPU spend is "
            "authorized for this window. The former three-Pod technical limit is lifted by the "
            "same instruction, so a linked continuation may create the one Pod this window needs."
        ),
        "reserve_usd": str(RESERVE_USD),
        "max_concurrent_pods": MAX_PODS,
        "balance_observed_usd": str(balance),
        "affordable_usd": str(affordable),
        "max_hourly_price_usd": str(finance_policy.MAX_HOURLY_PRICE_USD),
        "per_task_cap_usd": str(verdict.per_task_cap_usd),
        "worst_case_with_retry_usd": str(verdict.worst_case_usd),
        "required_above_reserve_usd": str(verdict.required_usd),
        "historical_entries_modified": False,
    }

    scenario_files = {
        "driver": HERE / "level7_gui.py",
        "verifier": HERE / "verify_chain.py",
        "watchdog": HERE / "watchdog_arm.py",
        "finance": HERE / "finance_now.py",
        "resume": HERE / "resume_and_verify.py",
    }
    manifest = {
        "schema": 1,
        "armed_at": now,
        "git_head": git("rev-parse", "HEAD"),
        "git_branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "scenario": {
            "id": "canalla-127-live-desktop-level7",
            "prompt": "LIVE_GUI_TASK",
            "hashes": {
                name: sha256(path) for name, path in scenario_files.items() if path.is_file()
            },
        },
        "placement": {
            "datacenter": "US-MO-1",
            "volume_id": "y92bt25ru8",
            "volume_datacenter_confirmed": True,
            "model_sha256": "4ad98832b3d376dd274df5bba59dd34834f0f401593e1463f38fd5fa219293b1",
            "model_bytes": 20752787712,
            "runtime_version": "b11565",
            "prior_live_proof": "docs/report-2026-10-13-gpu-acceptance-us-mo-1.md",
        },
        "gpu": {
            "candidate": candidates[0] if candidates else None,
            "selection": "automatic, cheapest compatible inside the user's own ceiling",
        },
        "money": {
            "balance_source": balance_note,
            "cap_usd": str(CAP_USD),
            "spent_usd": str(spent),
            "reserve_usd": str(RESERVE_USD),
            "affordable_usd": str(affordable),
            "max_pods": MAX_PODS,
            "max_hourly_price_usd": str(finance_policy.MAX_HOURLY_PRICE_USD),
            "per_task_cap_usd": str(verdict.per_task_cap_usd),
            "worst_case_with_retry_usd": str(verdict.worst_case_usd),
            "required_above_reserve_usd": str(verdict.required_usd),
            "shortfall_usd": str(finance_policy.shortfall_usd(balance, hourly)),
            "budget_reasons": list(verdict.reasons),
        },
        "watchdog": {
            "path": str(HERE / "watchdog_arm.py"),
            "max_minutes": 50,
            "terminates_only": "pods whose name starts with alex-llm-",
        },
        "preflight_sha256": sha256(HERE / "preflight-both.json"),
        "blockers": blockers,
        "armed": not blockers,
    }
    (HERE / "authorization.json").write_text(
        json.dumps(authorization, indent=1), encoding="utf-8"
    )
    (HERE / "ARMED-manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(json.dumps({"armed": manifest["armed"], "blockers": blockers,
                      "affordable_usd": str(affordable), "head": manifest["git_head"]}, indent=1))
    return 0 if manifest["armed"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
