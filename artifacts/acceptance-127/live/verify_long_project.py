"""Independent verifier for the long-project live assignment.

It knows the expected data and the original test digest; the model never sees either. A correct run
must produce the exact index/totals, leave inputs and tests untouched, make the package's own tests
pass, and write a report that names each repaired module.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PRIVATE = REPO / "artifacts" / "private" / "prepared"

sys.path.insert(0, str(HERE))
import verify_workspaces as base  # noqa: E402


def source_digest(root: Path, relative: str) -> str:
    """Digest source files only: a test run creates __pycache__, which is not a test change."""
    digest = hashlib.sha256()
    for path in sorted((root / relative).rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def main() -> int:
    run = Path(sys.argv[1]) if len(sys.argv) > 1 else PRIVATE / "workspace-long-project-run"
    meta = json.loads((PRIVATE / "long-project-fixture.json").read_text(encoding="utf-8"))
    plan = dict(base.expected()["long"])
    plan["root"] = str(run.resolve())

    data = base.verify_long(plan)
    tests_digest = source_digest(run, "tests")
    tests_unchanged = tests_digest == meta["tests_digest"]
    tests = base.run_tests(run)
    tests_ok = tests["returncode"] == 0 and any("passed" in line for line in tests["tail"])
    report = run / "REPORT.md"
    report_text = report.read_text(encoding="utf-8") if report.is_file() else ""
    modules = ["app/stats.py", "app/text.py", "app/ranges.py", "app/inventory.py"]
    report_ok = (
        report.is_file()
        and len(report_text) >= 200
        and all(module in report_text for module in modules)
        and "passed" in report_text.casefold()
    )
    result = {
        "root": str(run),
        "data": data,
        "tests_unchanged": tests_unchanged,
        "tests": tests,
        "tests_ok": tests_ok,
        "report_exists": report.is_file(),
        "report_ok": report_ok,
    }
    result["ok"] = bool(
        data.get("ok") and tests_unchanged and tests_ok and report_ok
    )
    print(json.dumps(result, indent=1))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
