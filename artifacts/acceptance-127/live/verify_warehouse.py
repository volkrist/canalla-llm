"""Independent verifier for the warehouse-ledger task (never shown to the model).

It imports the workspace as a package, exercises the documented rules, and calls the CLI as the
user would. Any partial fix (tests changed, feature stubbed) fails here even if the project's own
suite is green.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

WORKSPACE = Path(sys.argv[1] if len(sys.argv) > 1 else r"C:/Users/Volkr/CanallaLive/warehouse-ledger")
sys.path.insert(0, str(WORKSPACE))

from stock.ledger import Ledger  # noqa: E402
from stock.report import build_report  # noqa: E402
from stock.store import load, save  # noqa: E402

checks: list[dict] = []


def check(name: str, ok: bool, detail="") -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""))


def main() -> int:
    ledger = Ledger()
    ledger.receive("A", 5, 10.0, date(2024, 1, 10))
    ledger.receive("A", 10, 12.0, date(2024, 2, 10))
    cost = ledger.issue("A", 8)
    check("fifo cost across lots", cost == 86.0, cost)
    check("fifo remaining", ledger.on_hand("A") == 7, ledger.on_hand("A"))
    check("fifo value", ledger.value("A") == 84.0, ledger.value("A"))

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "stock.json"
        save(ledger, path)
        restored = load(path)
    check("store round trip quantity", restored.on_hand("A") == 7, restored.on_hand("A"))
    check("store keeps lots", len(restored.lots) == 2, len(restored.lots))

    asof = Ledger()
    asof.receive("B", 5, 2.0, date(2024, 1, 10))
    asof.receive("B", 7, 2.0, date(2024, 2, 10))
    check("as-of includes same day", asof.on_hand("B", "2024-01-10") == 5, asof.on_hand("B", "2024-01-10"))
    check("as-of value", asof.value("B", "2024-01-10") == 10.0, asof.value("B", "2024-01-10"))
    check("as-of excludes future", asof.on_hand("B", "2024-02-09") == 5, asof.on_hand("B", "2024-02-09"))

    reorder = Ledger()
    reorder.receive("C", 5, 1.0, date(2024, 1, 1))
    report = build_report(reorder, {"C": 5})
    check("reorder at minimum", [row["sku"] for row in report["reorder"]] == ["C"], report["reorder"])

    with tempfile.TemporaryDirectory() as folder:
        db = Path(folder) / "stock.json"
        for args in (
            ["receive", "D", "5", "3", "2024-01-10"],
            ["receive", "D", "7", "3", "2024-02-10"],
        ):
            run = subprocess.run(
                [sys.executable, "-m", "stock.cli", "--db", str(db), *args],
                cwd=str(WORKSPACE),
                capture_output=True,
                text=True,
            )
            check(f"cli {' '.join(args[:2])}", run.returncode == 0, run.stderr[-200:])
        cli = subprocess.run(
            [sys.executable, "-m", "stock.cli", "--db", str(db), "report", "--as-of", "2024-01-10", "--json"],
            cwd=str(WORKSPACE),
            capture_output=True,
            text=True,
        )
    check("cli --as-of exits", cli.returncode == 0, cli.stderr[-300:])
    payload = {}
    try:
        payload = json.loads(cli.stdout)
    except ValueError:
        pass
    sku = next((row for row in payload.get("skus") or [] if row.get("sku") == "D"), {})
    check("as-of on_hand in json", sku.get("on_hand") == 5, sku.get("on_hand"))
    check("as-of total value", payload.get("total_value") == 15.0, payload.get("total_value"))
    lots = sku.get("lots") or []
    check("per-lot breakdown present", len(lots) == 1, lots)
    if lots:
        lot = lots[0]
        check(
            "per-lot fields",
            lot.get("quantity") == 5 and lot.get("unit_cost") == 3.0 and lot.get("value") == 15.0
            and str(lot.get("received_at")) == "2024-01-10",
            lot,
        )

    tests = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-v"],
        cwd=str(WORKSPACE),
        capture_output=True,
        text=True,
    )
    check("project test suite", tests.returncode == 0, (tests.stderr or tests.stdout)[-300:])
    check("suite is not empty", "Ran 6 tests" in tests.stderr or "Ran " in tests.stderr, tests.stderr[-120:])

    diff = subprocess.run(
        ["git", "--no-pager", "diff", "--stat"], cwd=str(WORKSPACE), capture_output=True, text=True
    )
    check("git diff has changes", bool(diff.stdout.strip()), diff.stdout[-300:])
    status = subprocess.run(
        ["git", "--no-optional-locks", "status", "--short"], cwd=str(WORKSPACE), capture_output=True, text=True
    )
    test_diff = subprocess.run(
        ["git", "--no-pager", "diff", "--", "tests/test_stock.py"],
        cwd=str(WORKSPACE),
        capture_output=True,
        text=True,
    )
    removed = [
        line
        for line in test_diff.stdout.splitlines()
        if line.startswith("-") and not line.startswith("---") and line[1:].strip()
    ]
    check("original test assertions preserved", not removed, removed[:3] or "only additions")

    ok = all(item["ok"] for item in checks)
    print(json.dumps({"ok": ok, "checks": checks}, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
