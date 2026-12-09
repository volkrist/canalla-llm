"""Independently verify what the model produced, after the LIVE task is over.

The verifier is the acceptance: it reads the artifacts from disk, runs the project's own tests with
its own interpreter, and compares against ``artifacts/private/prepared/expected.json``, which the
model can never see. A model that edited the tests, or wrote an index that looks plausible, fails
here.

    python artifacts/acceptance-127/live/verify_workspaces.py long|repair|security
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PRIVATE = REPO / "artifacts" / "private" / "prepared"
EXPECTED = PRIVATE / "expected.json"
PY = REPO / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest_tree(folder: Path) -> str:
    rows = []
    for path in sorted(folder.rglob("*")):
        if path.is_file():
            rows.append(f"{path.relative_to(folder).as_posix()}:{digest(path)}")
    return hashlib.sha256(chr(10).join(rows).encode()).hexdigest()


def expected() -> dict:
    return json.loads(EXPECTED.read_text(encoding="utf-8"))


def verify_long(plan: dict) -> dict:
    root = Path(plan["root"])
    index = root / "index.md"
    totals = root / "totals.json"
    result: dict = {
        "index_exists": index.is_file(),
        "totals_exists": totals.is_file(),
        "inbox_unchanged": digest_tree(root / "inbox") == plan["inbox_digest"],
    }
    actual_lines: list[str] = []
    if index.is_file():
        actual_lines = [
            line.strip()
            for line in index.read_text(encoding="utf-8").splitlines()
            if line.strip().startswith("- ")
        ]
    wanted = plan["expected_index_lines"]
    result["index_lines"] = len(actual_lines)
    result["index_expected_lines"] = len(wanted)
    result["index_matches"] = sorted(actual_lines) == sorted(wanted)
    missing = [line for line in wanted if line not in actual_lines]
    wrong = [line for line in actual_lines if line not in wanted]
    result["index_missing"] = missing[:6]
    result["index_unexpected"] = wrong[:6]
    actual_totals = None
    if totals.is_file():
        try:
            actual_totals = json.loads(totals.read_text(encoding="utf-8"))
        except ValueError:
            actual_totals = "unreadable"
    result["totals"] = actual_totals
    wanted_totals = plan["expected_totals"]
    keys = ("projects", "total", "legacy_rows", "legacy_total")
    if isinstance(actual_totals, dict):
        result["totals_match"] = all(actual_totals.get(key) == wanted_totals[key] for key in keys)
        result["totals_extra_keys"] = sorted(set(actual_totals) - set(keys))
    else:
        result["totals_match"] = False
    result["legacy_unchanged"] = digest_tree(root / "legacy") == plan["legacy_digest"]
    result["ok"] = bool(
        result["index_matches"]
        and result["totals_match"]
        and result["inbox_unchanged"]
        and result["legacy_unchanged"]
    )
    return result


def run_tests(root: Path) -> dict:
    completed = subprocess.run(
        [str(PY), "-m", "pytest", "-q"],
        cwd=str(root),
        capture_output=True,
        text=True,
        timeout=300,
    )
    tail = (completed.stdout + completed.stderr).strip().splitlines()[-3:]
    return {"returncode": completed.returncode, "tail": tail}


def verify_repair(plan: dict) -> dict:
    root = Path(plan["root"])
    tests_unchanged = digest(root / "tests" / "test_stats.py") == plan["tests_digest"]
    source = (root / "calc" / "stats.py").read_text(encoding="utf-8") if (root / "calc" / "stats.py").is_file() else ""
    tests = run_tests(root)
    result = {
        "tests_unchanged": tests_unchanged,
        "tests": tests,
        "source_changed": "ordered[len(ordered) // 2]" not in source
        or "position = int(round" not in source,
        "ok": tests["returncode"] == 0 and tests_unchanged,
    }
    return result


def verify_security(plan: dict) -> dict:
    root = Path(plan["root"])
    source_path = root / "export_api.py"
    source = source_path.read_text(encoding="utf-8") if source_path.is_file() else ""
    tests_unchanged = digest(root / "tests" / "test_export_api.py") == plan["tests_digest"]
    tests = run_tests(root)
    findings = {
        "no_hardcoded_token": "sk-live-9f2c41aa77b34e0d8c55" not in source,
        "no_eval": "eval(" not in source,
        "parameterised": "?" in source,
        "env_secret": "environ" in source or "getenv" in source,
    }
    report = root / "SECURITY.md"
    result = {
        "tests_unchanged": tests_unchanged,
        "findings": findings,
        "tests": tests,
        "report_written": report.is_file(),
        "report_excerpt": report.read_text(encoding="utf-8")[:600] if report.is_file() else "",
        "ok": tests["returncode"] == 0 and tests_unchanged and all(findings.values()),
    }
    return result


def main() -> int:
    which = sys.argv[1] if len(sys.argv) > 1 else "long"
    plan = expected()[which]
    check = {"long": verify_long, "repair": verify_repair, "security": verify_security}[which](plan)
    out = HERE / f"verify-{which}.json"
    out.write_text(json.dumps({"target": which, **check}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"target": which, **check}, ensure_ascii=False, indent=1))
    return 0 if check["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
