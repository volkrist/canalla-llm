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
    # An installed product is the strongest of the two: acceptance for A30 is satisfied by either a
    # packaged staging install or the production install, never by a bare source-tree backend.
    "A30": ("PACKAGED", "PRODUCTION"),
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


def _resolve_evidence(path: str) -> Path | None:
    if not path:
        return None
    candidate = Path(path)
    if candidate.is_absolute():
        # An evidence path from another worktree is history, not proof for this tree. Compare
        # resolved paths: a recorded path uses forward slashes and `str(REPO)` uses backslashes on
        # Windows, so a raw substring test called every absolute path in this very tree missing.
        if not candidate.is_file():
            return None
        try:
            resolved = str(candidate.resolve()).casefold()
        except OSError:
            return None
        return candidate if str(REPO).casefold() in resolved else None
    target = REPO / candidate
    return target if target.is_file() else None


def evidence_exists(path: str) -> bool:
    return _resolve_evidence(path) is not None


FAILURE_WORDS = {"fail", "failed", "failure", "stopped", "error", "aborted"}


def evidence_ok(path: str, *, negative_test: bool = False) -> tuple[bool, str]:
    """Does this evidence say the scenario succeeded?

    Existence is not proof. A JSON file that records a FAILED or STOPPED result — or a `false`
    verdict — is evidence *against* the claim, however green the queue row is. A negative test is
    the one legitimate exception, and it must say so explicitly in the queue.
    """
    target = _resolve_evidence(path)
    if target is None:
        return False, "missing"
    if target.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        return target.stat().st_size > 0, "empty image" if target.stat().st_size == 0 else "ok"
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False, "unreadable"
    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            data = json.loads(text)
        except ValueError:
            return False, "invalid JSON"
        if negative_test:
            return True, "ok (negative test)"
        if isinstance(data, dict):
            for key in ("verdict", "status", "result", "ok"):
                if key not in data:
                    continue
                value = data[key]
                if value is False:
                    return False, f"{key}=false"
                if isinstance(value, str) and value.strip().casefold() in FAILURE_WORDS:
                    return False, f"{key}={value}"
            for item in data.get("tasks") or []:
                if isinstance(item, dict) and str(item.get("status") or "").upper() in {
                    "FAILED",
                    "STOPPED",
                }:
                    return False, f"task {item.get('task_id') or item.get('id')} is {item.get('status')}"
            for key in ("failed", "errors"):
                value = data.get(key)
                if isinstance(value, list) and value:
                    return False, f"{key} is not empty"
                if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                    return False, f"{key}={value}"
        return True, "ok"
    lowered = text.casefold()
    for phrase in ("verdict: fail", "verdict=fail", "status: failed", "status: stopped"):
        if phrase in lowered:
            return False, phrase
    return True, "ok"


def evidence_build(path: str) -> str:
    """The build a JSON evidence file says it measured, if it says anything."""
    target = _resolve_evidence(path)
    if target is None or target.suffix.lower() != ".json":
        return ""
    try:
        data = json.loads(target.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    for key in ("source_head", "product_commit", "commit", "head"):
        value = data.get(key)
        if isinstance(value, str) and len(value.strip()) >= 7:
            return value.strip()
    build = data.get("build")
    if isinstance(build, dict):
        for key in ("source_head", "product_commit", "commit", "head"):
            value = build.get(key)
            if isinstance(value, str) and len(value.strip()) >= 7:
                return value.strip()
    return ""


def suite_result() -> dict:
    """The newest backend suite result, as a named input of ENGINEERING_READY."""
    candidates = sorted(REPO.glob("artifacts/full-suite-*.log"), key=lambda p: p.stat().st_mtime)
    if not candidates:
        return {"ok": False, "reason": "no full-suite log"}
    path = candidates[-1]
    import re

    text = path.read_text(encoding="utf-8", errors="replace")
    match = re.search(r"(\d+) passed(?:, (\d+) failed)?", text)
    if not match:
        return {"ok": False, "file": str(path.relative_to(REPO)), "reason": "no summary line"}
    passed = int(match.group(1))
    failed = int(match.group(2) or 0)
    return {
        "ok": failed == 0 and passed >= 1600,
        "file": str(path.relative_to(REPO)),
        "passed": passed,
        "failed": failed,
    }


def build(queue: dict) -> dict:
    rows = queue.get("tasks") or []
    current = git_head()
    criteria: dict[str, dict] = {}
    for row in rows:
        task_id = row.get("id")
        status = str(row.get("status") or "")
        evidence = [str(item) for item in (row.get("evidence") or [])]
        present = [item for item in evidence if evidence_exists(item)]
        missing = [item for item in evidence if item not in present]
        needed = REQUIRED_KIND.get(task_id)
        needed_set = {needed} if isinstance(needed, str) else set(needed or ())
        kind = str(row.get("evidence_type") or "")
        negative = bool(row.get("negative_test"))
        verdicts = [evidence_ok(item, negative_test=negative) for item in present]
        rejected = [f"{present[index]}: {note}" for index, (ok, note) in enumerate(verdicts) if not ok]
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
        if verdict == "PASS" and not present:
            # A PASS with no evidence in this tree is not a PASS for this tree.
            verdict = "PARTIAL" if status == "TESTING" else "BLOCKED"
            note = "no evidence file is present in this worktree"
        if verdict == "PASS" and rejected:
            verdict = "PARTIAL"
            note = "evidence reports a failure: " + "; ".join(rejected[:2])
        if verdict == "PASS" and needed_set and kind not in needed_set:
            # A missing evidence_type is not a wildcard: an untyped claim cannot prove that this
            # criterion was measured at the level it requires.
            verdict = "PARTIAL"
            note = f"evidence is {kind or 'untyped'}, this criterion needs {'/'.join(sorted(needed_set))}"
        build_match = "UNKNOWN"
        recorded = next((value for value in map(evidence_build, present) if value), "")
        if recorded and current:
            build_match = "MATCH" if current.startswith(recorded) or recorded.startswith(current) else "HISTORICAL"
        if (
            verdict == "PASS"
            and build_match == "HISTORICAL"
            # Only model-driven claims depend on the current source. A packaged/production row is
            # evidence about a shipped artefact, whose own hashes identify it; comparing it to HEAD
            # would fail forever after the next commit.
            and needed_set & {"MODEL_DRIVEN"}
            and not row.get("historical_applicable")
        ):
            verdict = "PARTIAL"
            note = f"evidence was measured on {recorded[:12]}, not on {current[:12]}"
        criteria[task_id] = {
            "status": verdict,
            "queue_status": status,
            "verification_status": row.get("verification_status"),
            "evidence_type": kind or None,
            "evidence": present or evidence[:3],
            "evidence_missing": missing[:3],
            "evidence_rejected": rejected[:3],
            "evidence_build": recorded or None,
            "build_match": build_match,
            "title": row.get("title"),
            "requirement": row.get("requirement"),
            "blocking_reason": row.get("blocking_reason"),
            "next_execution_step": row.get("next_execution_step"),
            "note": note,
        }

    counts = Counter(row["status"] for row in criteria.values())
    live_open = [cid for cid in LIVE_ROWS if criteria.get(cid, {}).get("status") != "PASS"]
    native_open = [cid for cid in NATIVE_ROWS if criteria.get(cid, {}).get("status") != "PASS"]
    suite = suite_result()
    engineering_rows = [
        cid
        for cid, row in criteria.items()
        if (row.get("evidence_type") or "") in {"UNIT", "SIMULATOR"}
    ]
    engineering_open = [cid for cid in engineering_rows if criteria[cid]["status"] != "PASS"]
    engineering = bool(engineering_rows) and not engineering_open and bool(suite.get("ok"))
    stages_order = [
        "ENGINEERING_READY",
        "NATIVE_READY",
        "LIVE_READY",
        "PRE_ROLLOUT_READY",
        "PRODUCTION_VERIFIED",
        "PUBLICATION_VERIFIED",
        "FULL_ACCEPTANCE_VERIFIED",
    ]
    all_pass = all(row["status"] == "PASS" for row in criteria.values())
    stages = {
        "ENGINEERING_READY": {
            "reached": engineering,
            "open": engineering_open,
            "suite": suite,
            "meaning": "every unit/simulator row passes and the full backend suite is green",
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
        "PRODUCTION_VERIFIED": {
            "reached": criteria.get("A30", {}).get("status") == "PASS"
            and not live_open
            and not native_open,
            "meaning": "the package is installed and verified and nothing before it is open",
        },
        "PUBLICATION_VERIFIED": {
            "reached": criteria.get("A31", {}).get("status") == "PASS"
            and criteria.get("A30", {}).get("status") == "PASS",
            "meaning": "a signed release is published, downloadable and installed",
        },
        "FULL_ACCEPTANCE_VERIFIED": {
            "reached": all_pass,
            "open": sorted(cid for cid, row in criteria.items() if row["status"] != "PASS"),
            "meaning": "every one of the 33 criteria is PASS",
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
        "engineering_rows": engineering_rows,
        "suite": suite,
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
        current = json.loads(GATE.read_text(encoding="utf-8")) if GATE.is_file() else {}
        # Compare the whole derived document, not only its counts: a criterion can change from PASS
        # to PARTIAL without changing the totals, and `--check` must notice that.
        current.pop("generated_at", None)
        fresh = dict(gate)
        fresh.pop("generated_at", None)
        if current != fresh:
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
