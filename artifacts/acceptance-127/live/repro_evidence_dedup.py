"""Reproduce the evidence-ledger PASS -> FAIL -> PASS question on the real module.

Free, no backend, no GPU: it imports `apps/backend/app/agent/evidence.py` directly.

Case 1: one requirement checked PASS, then FAIL with the same expected/observed strings as the
first PASS, then PASS again with identical data. Deduplication is keyed on
(kind, target, expected, observed), so the third record can be dropped before it becomes the newest
record of its subject.

Case 2 (control): PASS, then FAIL with different data, then PASS with the original data.

Run:  apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/repro_evidence_dedup.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "apps" / "backend"))

from app.agent.evidence import EvidenceLedger  # noqa: E402


def case(sequence):
    ledger = EvidenceLedger()
    for ok, observed in sequence:
        ledger.record(
            "command",
            "pytest -q",  # a label, not the identity: identity is detail.argv + cwd
            ok,
            expected="exit 0",
            observed=observed,
            detail={"argv": ["pytest", "-q"], "cwd": "C:/work"},
        )
    latest = ledger.latest()
    return {
        "sequence": [{"ok": ok, "observed": observed} for ok, observed in sequence],
        "ledger_len": len(ledger),
        "latest": [
            {"kind": item.kind, "subject": item.subject.replace("\x00", "|"), "ok": item.ok, "observed": item.observed}
            for item in latest
        ],
        "verdict_ok": ledger.ok,
    }


def main() -> int:
    # Identical strings is exactly what a real re-check produces when the same pytest invocation
    # fails the same way and then passes: "exit 0" expected, "exit 1" observed.
    c1 = case([(True, "exit 0"), (False, "exit 1"), (True, "exit 0")])
    # The control case keeps the final PASS distinguishable from the first one.
    c2 = case([(True, "exit 0"), (False, "exit 1 [1 failed]"), (True, "exit 0")])
    out = {"identical_data": c1, "distinguishable_data": c2}
    defect_present = not (c1["verdict_ok"] and c2["verdict_ok"])
    out["defect_present"] = defect_present
    print(json.dumps(out, ensure_ascii=False, indent=1))
    (HERE / "repro-evidence-dedup.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    # Exit 0 means the ledger now records the repaired PASS in both orderings.
    return 1 if defect_present else 0


if __name__ == "__main__":
    raise SystemExit(main())
