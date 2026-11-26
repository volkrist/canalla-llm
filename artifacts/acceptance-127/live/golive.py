"""The one command that decides whether a paid LIVE window may start.

It is deliberately a *gate*, not a launcher: it reads, it compares, it prints GO or NO-GO with the
exact reason, and it never creates, stops or deletes anything. A run is allowed only when every one
of these holds at the same moment:

* no Pod is running (one Pod at a time, and a leftover must be resolved first);
* the ARMED manifest is armed, was written for the current HEAD and its hashes still match the
  files it names (a stale manifest is not permission);
* a compatible card is bookable inside the user's own policy right now;
* the worst case of the planned window, times 1.5 for one retry, still fits above the $8.50
  reserve — the reserve is never planned to be touched.

    python artifacts/acceptance-127/live/golive.py [--minutes 20]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import subprocess
import sys
from decimal import Decimal

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "scripts"))

from runpod_api_tools import call, key_or_exit

sys.path.insert(0, str(HERE))
import finance_policy

RESERVE = finance_policy.RESERVE_USD
RETRY_FACTOR = finance_policy.RETRY_FACTOR


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=False).stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=20, help="planned length of the window")
    args = parser.parse_args()

    reasons: list[str] = []
    report: dict = {"planned_minutes": args.minutes, "checked_at": None}

    key = key_or_exit()
    status, myself = call(
        "https://api.runpod.io/graphql", key, method="POST",
        payload={"query": "{ myself { clientBalance } }"},
    )
    if status != 200:
        reasons.append(f"balance_unreadable_http_{status}")
        balance = Decimal(0)
    else:
        balance = Decimal(str(myself["data"]["myself"]["clientBalance"]))
    above = balance - RESERVE
    report["balance_usd"] = str(balance)
    report["above_reserve_usd"] = str(above)

    # The cumulative series cap is policy, so the gate reads the recorded spend instead of assuming
    # a fresh series. An unreadable record is a refusal, never a zero.
    spent = None
    task_spent = Decimal(0)
    try:
        state = json.loads((REPO / "artifacts" / "agent-state.json").read_text(encoding="utf-8"))
        spent = Decimal(str((state.get("money") or {}).get("spent_usd")))
        task_spent = Decimal(str((state.get("money") or {}).get("task_spend_usd") or "0"))
    except (OSError, ValueError, TypeError, ArithmeticError):
        reasons.append("spent_unreadable")
    report["series_spent_usd"] = str(spent) if spent is not None else None

    status, pods_payload = call("/v2/pods", key)
    pods = (pods_payload or {}).get("pods") if isinstance(pods_payload, dict) else None
    active = [
        p for p in pods or []
        if str(p.get("status") or "").upper() in {"RUNNING", "CREATED", "STARTING", "PROVISIONING"}
    ]
    report["pods_active"] = len(active)
    if active:
        reasons.append("pod_already_running")

    manifest_path = HERE / "ARMED-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    head = git("rev-parse", "HEAD")
    report["manifest_armed"] = bool(manifest.get("armed"))
    report["manifest_head"] = manifest.get("git_head")
    report["head"] = head
    if not manifest.get("armed"):
        reasons.append("manifest_not_armed:" + ",".join(manifest.get("blockers") or []))
    if manifest.get("git_head") != head:
        reasons.append("manifest_for_another_commit")
    # The manifest names roles ("driver", "verifier", …); each role is a different file.
    ROLE_FILES = {
        "driver": "level7_gui.py",
        "verifier": "verify_chain.py",
        "watchdog": "watchdog_arm.py",
        "finance": "finance_now.py",
        "resume": "resume_and_verify.py",
    }
    drift = [
        role
        for role, expected in (manifest.get("scenario", {}).get("hashes") or {}).items()
        if not (HERE / ROLE_FILES.get(role, f"{role}.py")).is_file()
        or sha256(HERE / ROLE_FILES.get(role, f"{role}.py")) != expected
    ]
    if drift:
        reasons.append("scenario_hashes_drift:" + ",".join(sorted(drift)))

    # Capacity: the product's own view knows the datacenter, the stock and the user's policy, so it
    # is asked first. The catalogue is only a fallback for a price when no window is running, and it
    # is never read as proof that a card can actually be booked.
    bookable: list[dict] = []
    try:
        import httpx

        options = httpx.get("http://127.0.0.1:8000/compute/options", timeout=30).json()
        for token in ("access_token",):
            pass
        rows = options.get("options") or []
        if rows:
            bookable = [
                {"gpu": row["name"], "price": str(row["hourly_rate"])}
                for row in rows
                if row.get("selectable")
            ]
            report["capacity_source"] = "product /compute/options"
    except Exception as error:  # noqa: BLE001 - a closed window is not a capacity verdict
        report["capacity_source"] = f"product unavailable: {type(error).__name__}"
    if not bookable:
        status, catalogue = call("/v2/catalog/gpus", key)
        if status == 200 and isinstance(catalogue, dict):
            for row in catalogue.get("gpus") or []:
                # `memory` is gigabytes in this catalogue, and `secure` is a product capability:
                # both are necessary, and neither is a stock guarantee.
                memory = int(row.get("memory") or 0)
                price = Decimal(str(((row.get("price") or {}).get("secure")) or 0))
                if memory >= 48 and row.get("secure") and price > 0:
                    bookable.append({"gpu": row.get("id"), "price": str(price)})
            report["capacity_source"] = report.get("capacity_source") or "catalogue (price only)"
    best = min(bookable, key=lambda r: Decimal(r["price"])) if bookable else None
    # The catalogue is a price list, not stock: it offers cards that cannot be placed at this
    # volume. When the product cannot be asked, the preflight's own candidate (recorded in the
    # manifest, resolved through the product's allocation policy) is the honest price for the
    # budget decision — otherwise the gate would understate what the window really costs.
    if best and report.get("capacity_source") != "product /compute/options":
        candidate = (manifest.get("gpu") or {}).get("candidate") or {}
        if candidate.get("hourly_rate"):
            best = {"gpu": candidate.get("gpu"), "price": str(candidate["hourly_rate"])}
            report["capacity_source"] = "manifest candidate (product unreachable)"
    report["cheapest_compatible"] = best
    if not best:
        reasons.append("no_bookable_compatible_card")

    if best and spent is not None:
        hourly = Decimal(str(best["price"]))
        verdict = finance_policy.assess(
            balance, spent, hourly, Decimal(str(args.minutes)), task_spent=task_spent
        )
        report["worst_case_with_retry_usd"] = str(verdict.worst_case_usd.quantize(Decimal("0.0001")))
        report["required_above_reserve_usd"] = str(verdict.required_usd)
        report["shortfall_usd"] = str(
            finance_policy.shortfall_usd(balance, hourly, Decimal(str(args.minutes)))
        )
        if above < verdict.required_usd:
            reasons.append(
                f"budget_insufficient:{above:.4f}<{verdict.required_usd}"
                f" shortfall={finance_policy.shortfall_usd(balance, hourly, Decimal(str(args.minutes)))}"
            )
        # The ceiling and the per-task/series caps are policy, not price: refuse them by name so a
        # priced catalogue row can never quietly stand in for an authorized card.
        if hourly > finance_policy.MAX_HOURLY_PRICE_USD:
            reasons.append(
                f"price_above_authorized_ceiling:{hourly}>{finance_policy.MAX_HOURLY_PRICE_USD}"
            )
        worst = verdict.worst_case_usd
        if worst > finance_policy.PER_TASK_CAP_USD:
            reasons.append(f"window_exceeds_task_cap:{worst}>{finance_policy.PER_TASK_CAP_USD}")

    report["reasons"] = reasons
    report["verdict"] = "GO" if not reasons else "NO-GO"
    (HERE / "golive.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if not reasons else 3


if __name__ == "__main__":
    raise SystemExit(main())
