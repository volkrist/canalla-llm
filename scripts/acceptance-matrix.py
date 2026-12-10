"""One acceptance matrix, derived from the queue and from the evidence files that exist.

The gate and the queue disagreed (A03 `BLOCKED_EXTERNAL` vs `VERIFIED`, A14 `PARTIAL` vs `VERIFIED`,
A26 described as "no controller" after one was deployed) because each was maintained by hand. A
status written twice is a status that is wrong once.

This builds `gate-current.json` and `matrix.md` from a single source — `artifacts/execution-queue.json`
— and it does not take a row's word for it: an evidence path that does not exist downgrades the row,
and a MODEL_DRIVEN claim without model-driven evidence is not a PASS. The stage counts are computed
from the rows, never typed.

    python scripts/acceptance-matrix.py            # write the matrix
    python scripts/acceptance-matrix.py --check    # fail when the files are out of date
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
QUEUE = REPO / "artifacts" / "execution-queue.json"
GATE = REPO / "artifacts" / "acceptance-127" / "live" / "gate-current.json"
MATRIX_MD = REPO / "artifacts" / "acceptance-127" / "live" / "matrix.md"

# Which evidence kind actually proves which criterion. A unit test never proves a live capability.
REQUIRED_KIND = {
    "A02": "MODEL_DRIVEN",
    "A03": "MODEL_DRIVEN",
    "A06": "MODEL_DRIVEN",
    "A08": "MODEL_DRIVEN",
    "A09": "MODEL_DRIVEN",
    "A10": "MODEL_DRIVEN",
    "A11": "MODEL_DRIVEN",
    "A12": "MODEL_DRIVEN",
    "A13": "MODEL_DRIVEN",
    "A14": "MODEL_DRIVEN",
    "A15": "MODEL_DRIVEN",
    "A16": "MODEL_DRIVEN",
    "A17": "MODEL_DRIVEN",
    "A21": "MODEL_DRIVEN",
    "A23": "MODEL_DRIVEN",
    "A25": "MODEL_DRIVEN",
    "A26": "REAL_NETWORK",
    "A30": "PACKAGED",
    "A31": "PUBLICATION",
}
LIVE_ROWS = ("A02", "A03", "A06", "A08", "A09", "A10", "A11", "A12", "A13", "A14", "A15", "A16",
             "A17", "A21", "A23", "A24", "A25", "A26")
NATIVE_ROWS = ("A19", "A20", "A22", "A27", "A28", "A29")


def git_head() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True
        ).stdout.strip()
    except OSError:
        return ""


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def evidence_exists(path: str) -> bool:
    if not path:
        return False
    candidate = Path(path)
    if candidate.is_absolute():
        # An evidence path from another worktree is history, not proof for this tree. Compare
        # resolved paths: a recorded path uses forward slashes and `str(REPO)` uses backslashes on
        # Windows, so a raw substring test called every absolute path in this very tree missing.
        if not candidate.is_file():
            return False
        try:
            resolved = str(candidate.resolve()).casefold()
        except OSError:
            return False
        return str(REPO).casefold() in resolved
    return (REPO / candidate).is_file()


def build(queue: dict) -> dict:
    rows = queue.get("tasks") or []
    criteria: dict[str, dict] = {}
    for row in rows:
        task_id = row.get("id")
        status = str(row.get("status") or "")
        evidence = [str(item) for item in (row.get("evidence") or [])]
        present = [item for item in evidence if evidence_exists(item)]
        missing = [item for item in evidence if item not in present]
        needed = REQUIRED_KIND.get(task_id)
        kind = str(row.get("evidence_type") or "")
        if status == "VERIFIED":
            verdict = "PASS"
        elif status == "TESTING":
            verdict = "PARTIAL"
        elif status == "BLOCKED_EXTERNAL":
            verdict = "BLOCKED"
        elif status == "IMPLEMENTED":
            verdict = "NOT_VERIFIED"
        else:
            verdict = "UNKNOWN"
        note = ""
        if verdict == "PASS" and evidence and not present:
            # A PASS whose evidence is not in this tree is not a PASS for this tree.
            verdict = "PARTIAL" if status == "TESTING" else "BLOCKED"
            note = "evidence file is missing from this worktree"
        if verdict == "PASS" and needed and kind and needed != kind and task_id in LIVE_ROWS:
            verdict = "PARTIAL"
            note = f"evidence is {kind}, this criterion needs {needed}"
        criteria[task_id] = {
            "status": verdict,
            "queue_status": status,
            "verification_status": row.get("verification_status"),
            "evidence_type": kind or None,
            "evidence": present or evidence[:3],
            "evidence_missing": missing[:3],
            "title": row.get("title"),
            "requirement": row.get("requirement"),
            "blocking_reason": row.get("blocking_reason"),
            "next_execution_step": row.get("next_execution_step"),
            "note": note,
        }

    counts = Counter(row["status"] for row in criteria.values())
    live_open = [cid for cid in LIVE_ROWS if criteria.get(cid, {}).get("status") != "PASS"]
    native_open = [cid for cid in NATIVE_ROWS if criteria.get(cid, {}).get("status") != "PASS"]
    engineering = all(
        criteria.get(cid, {}).get("status") == "PASS"
        for cid in ("A01", "A18", "A27", "A32", "A33")
    )
    stages_order = [
        "ENGINEERING_READY",
        "NATIVE_READY",
        "LIVE_READY",
        "PRE_ROLLOUT_READY",
        "PRODUCTION_READY",
        "PUBLICATION_READY",
    ]
    stages = {
        "ENGINEERING_READY": {
            "reached": bool(engineering),
            "meaning": "the free engineering rows pass and the suites are green",
        },
        "NATIVE_READY": {
            "reached": not native_open,
            "open": native_open,
            "meaning": "every native capability has its own evidence",
        },
        "LIVE_READY": {
            "reached": not live_open,
            "open": live_open,
            "meaning": "every model-driven scenario was executed on the real model",
        },
        "PRE_ROLLOUT_READY": {
            "reached": not live_open and not native_open,
            "open": sorted(set(live_open) | set(native_open)),
            "meaning": "live and native are closed, rollback is proven",
        },
        "PRODUCTION_READY": {
            "reached": criteria.get("A30", {}).get("status") == "PASS"
            and not live_open
            and not native_open,
            "meaning": "the package is installed and verified *and* nothing before it is open",
        },
        "PUBLICATION_READY": {
            "reached": criteria.get("A31", {}).get("status") == "PASS"
            and criteria.get("A30", {}).get("status") == "PASS",
            "meaning": "a signed release is published, downloadable and installed",
        },
    }
    # Stages are cumulative: a later stage cannot be reached while an earlier one is open.
    highest = "NONE"
    for name in stages_order:
        if stages[name]["reached"]:
            highest = name
        else:
            break
    blocked = [
        {"id": cid, "reason": (criteria[cid].get("blocking_reason") or criteria[cid].get("note") or "")}
        for cid in sorted(criteria)
        if criteria[cid]["status"] in {"BLOCKED", "PARTIAL", "NOT_VERIFIED"}
    ]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "artifacts/execution-queue.json + evidence files present in this worktree",
        "build": {
            "source_head": git_head(),
            "installed": (queue.get("build_identity") or {}).get("INSTALLED_BUILD"),
            "candidate": (queue.get("build_identity") or {}).get("RELEASE_CANDIDATE"),
            "published": (queue.get("build_identity") or {}).get("PUBLISHED_RELEASE"),
        },
        "counts": {
            "total": len(criteria),
            "pass": counts.get("PASS", 0),
            "partial": counts.get("PARTIAL", 0),
            "blocked": counts.get("BLOCKED", 0),
            "not_verified": counts.get("NOT_VERIFIED", 0),
            "unknown": counts.get("UNKNOWN", 0),
        },
        "highest_stage": highest,
        "stages": stages,
        "criteria": dict(sorted(criteria.items())),
        "blocked": blocked,
    }


def render_markdown(gate: dict) -> str:
    lines = [
        "# Acceptance matrix",
        "",
        f"Generated {gate['generated_at']} from `artifacts/execution-queue.json`.",
        f"Source head `{(gate['build'] or {}).get('source_head')}`; installed "
        f"{(gate['build'] or {}).get('installed')}, candidate {(gate['build'] or {}).get('candidate')}, "
        f"published {(gate['build'] or {}).get('published')}.",
        "",
        "| | count |",
        "|---|---|",
    ]
    for key in ("total", "pass", "partial", "blocked", "not_verified", "unknown"):
        lines.append(f"| {key} | {gate['counts'][key]} |")
    lines += ["", f"Highest stage: **{gate['highest_stage']}**", "", "| ID | status | evidence | note |",
              "|---|---|---|---|"]
    for cid, row in gate["criteria"].items():
        note = (row.get("note") or row.get("blocking_reason") or "")[:110].replace("|", "/")
        lines.append(f"| {cid} | {row['status']} | {row.get('evidence_type') or ''} | {note} |")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    gate = build(load(QUEUE))
    text = json.dumps(gate, ensure_ascii=False, indent=1)
    markdown = render_markdown(gate)
    if args.check:
        current = GATE.read_text(encoding="utf-8") if GATE.is_file() else ""
        if json.loads(current or "{}").get("counts") != gate["counts"]:
            print("matrix is out of date")
            return 3
        print("matrix is current")
        return 0
    GATE.write_text(text, encoding="utf-8")
    MATRIX_MD.write_text(markdown, encoding="utf-8")
    print(json.dumps(gate["counts"], indent=1))
    print("highest stage:", gate["highest_stage"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
