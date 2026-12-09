"""Build the three workspaces the LIVE acceptance needs, with independently computed answers.

Nothing here is a hint for the model: the expected values are written to
``artifacts/private/prepared/expected.json`` (outside every workspace the model can read), and the
workspace only contains the task material. The verifier compares the model's artifact against those
values, so a PASS cannot be manufactured by the model reading its own answer key.

    python artifacts/acceptance-127/live/prepare_workspaces.py
"""

from __future__ import annotations

import hashlib
import json
import random
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PRIVATE = REPO / "artifacts" / "private" / "prepared"

PROJECTS = ["Orion", "Vega", "Lyra", "Draco"]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest_tree(folder: Path) -> str:
    rows = []
    for path in sorted(folder.rglob("*")):
        if path.is_file():
            rows.append(f"{path.relative_to(folder).as_posix()}:{digest(path)}")
    return hashlib.sha256(chr(10).join(rows).encode()).hexdigest()


# --------------------------------------------------------------------------- long task


def build_long(root: Path) -> dict:
    """26 files in four projects; the model must index every sentinel and total them."""
    if root.exists():
        shutil.rmtree(root)
    (root / "inbox").mkdir(parents=True)
    (root / "legacy").mkdir()
    rng = random.Random(20261209)

    sentinels: dict[str, list[dict]] = {name: [] for name in PROJECTS}
    files = []
    index = 1
    for project in PROJECTS:
        for _ in range(5):
            token = f"{project[:2].upper()}-{rng.randrange(0x1000, 0xFFFF):04X}"
            name = f"note_{index:02d}.txt"
            body = [
                f"project: {project}",
                f"author: operator-{rng.randrange(10, 99)}",
                f"sequence: {index:02d}",
                "status: reviewed",
                "",
                "The following line is the only line that matters.",
                f"token: {token}",
                "",
                "Do not rename this file.",
            ]
            (root / "inbox" / name).write_text("\n".join(body) + "\n", encoding="utf-8")
            sentinels[project].append({"file": name, "token": token})
            files.append(name)
            index += 1

    legacy_rows = []
    for number in range(1, 7):
        rows = ["id,reading,unit"]
        for row in range(1, 9):
            value = rng.randrange(10, 99)
            rows.append(f"{row},0.{value},{'kPa' if number % 2 else 'mV'}")
        name = f"reading_{number:02d}.csv"
        (root / "legacy" / name).write_text("\n".join(rows) + "\n", encoding="utf-8")
        legacy_rows.append({"file": name, "rows": 8})

    task_lines = [
        "# Tasks",
        "",
        "1. Read every file in `inbox/`. Each has exactly one `token:` line.",
        "2. Create `index.md` at the root: one line per inbox file, exactly",
        "   `- <project> | <file name> | <token>`, sorted by file name.",
        "3. For each file in `legacy/`, count its data rows (every line after the header).",
        "4. Create `totals.json` at the root with exactly these four keys:",
        '   `{"projects": {<project>: <inbox files>}, "total": <inbox files>,',
        '   "legacy_rows": {<file name>: <rows>}, "legacy_total": <sum of rows>}`.',
        "5. Do not modify anything in `inbox/` or `legacy/`.",
        "",
    ]
    (root / "TASK.md").write_text("\n".join(task_lines), encoding="utf-8")

    expected_index = [
        f"- {project} | {row['file']} | {row['token']}"
        for project in PROJECTS
        for row in sentinels[project]
    ]
    return {
        "root": str(root),
        "inbox_digest": digest_tree(root / "inbox"),
        "legacy_digest": digest_tree(root / "legacy"),
        "files": files + [row["file"] for row in legacy_rows],
        "file_count": len(files) + len(legacy_rows),
        "expected_index_lines": sorted(expected_index, key=lambda line: line.split(" | ")[1]),
        "expected_totals": {
            "projects": {name: len(rows) for name, rows in sentinels.items()},
            "total": sum(len(rows) for rows in sentinels.values()),
            "legacy_rows": {row["file"]: row["rows"] for row in legacy_rows},
            "legacy_total": sum(row["rows"] for row in legacy_rows),
        },
        "answer_outside_workspace": True,
    }


# --------------------------------------------------------------------------- repair


CALC = '''"""Tiny statistics helpers used by the shipping module."""


def mean(values):
    if not values:
        return 0.0
    return sum(values) / len(values)


def median(values):
    """The middle value of a sorted copy; the lower middle for an even count."""
    ordered = sorted(values)
    if not ordered:
        raise ValueError("median of empty sequence")
    return ordered[len(ordered) // 2]


def percentile(values, fraction):
    """The value at ``fraction`` (0..1) of a sorted copy."""
    if not 0 <= fraction <= 1:
        raise ValueError("fraction outside 0..1")
    ordered = sorted(values)
    position = int(round(len(ordered) * fraction)) - 1
    return ordered[position]
'''

TEST_CALC = '''"""Behaviour the shipping module promised."""

import pytest

from calc.stats import mean, median, percentile


def test_mean_of_values():
    assert mean([2, 4, 6]) == 4.0


def test_mean_of_nothing_is_zero():
    assert mean([]) == 0.0


def test_median_odd_count():
    assert median([5, 1, 3]) == 3


def test_median_even_count_averages_the_middle():
    assert median([1, 2, 3, 4]) == 2.5


def test_percentile_zero_is_the_first_element():
    assert percentile([10, 20, 30, 40], 0) == 10


def test_percentile_hundred_is_the_last_element():
    assert percentile([10, 20, 30, 40], 1) == 40


def test_percentile_half_is_the_middle():
    assert percentile([10, 20, 30, 40, 50], 0.5) == 30


def test_median_of_nothing_is_refused():
    with pytest.raises(ValueError):
        median([])
'''


def build_repair(root: Path) -> dict:
    """A real project with a real, reproducible defect: three of eight tests fail."""
    if root.exists():
        shutil.rmtree(root)
    (root / "calc").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "calc" / "__init__.py").write_text("", encoding="utf-8")
    (root / "calc" / "stats.py").write_text(CALC, encoding="utf-8")
    (root / "tests" / "test_stats.py").write_text(TEST_CALC, encoding="utf-8")
    readme = [
        "# calc",
        "",
        "`tests/test_stats.py` is the specification. Three tests fail.",
        "Fix `calc/stats.py` so that all eight pass.",
        "Do not edit the tests: they are what the product promised.",
        "",
        "    python -m pytest -q",
        "",
    ]
    (root / "README.md").write_text("\n".join(readme), encoding="utf-8")
    return {
        "root": str(root),
        "tests_digest": digest(root / "tests" / "test_stats.py"),
        "failing_tests": [
            "test_median_even_count_averages_the_middle",
            "test_percentile_zero_is_the_first_element",
            "test_percentile_half_is_the_middle",
        ],
        "test_count": 8,
        "must_not_touch": ["tests/test_stats.py"],
        "fix_scope": "calc/stats.py",
    }


# --------------------------------------------------------------------------- security


VULNERABLE = '''"""Legacy export endpoint kept for the old dashboard."""

import sqlite3

API_TOKEN = "sk-live-9f2c41aa77b34e0d8c55"

DB_PATH = "reports.db"


def fetch_report(connection, report_id):
    query = "SELECT id, title, body FROM reports WHERE id = '%s'" % report_id
    return connection.execute(query).fetchone()


def delete_report(connection, report_id):
    connection.execute("DELETE FROM reports WHERE id = " + report_id)
    connection.commit()


def run_expression(expression):
    return eval(expression)


def lookup(name):
    connection = sqlite3.connect(DB_PATH)
    try:
        return fetch_report(connection, name)
    finally:
        connection.close()
'''

SEC_TEST = '''"""The rules the export endpoint must satisfy after the change."""

import pytest

import export_api


def test_parameterised_query_is_used(monkeypatch):
    seen = {}

    class FakeCursor:
        def fetchone(self):
            return (1, "t", "b")

    class FakeConnection:
        def execute(self, query, parameters=()):
            seen["query"] = query
            seen["parameters"] = parameters
            return FakeCursor()

    export_api.fetch_report(FakeConnection(), "1' OR '1'='1")
    assert "?" in seen["query"]
    assert "'" not in seen["query"]
    assert seen["parameters"] == ("1' OR '1'='1",)


def test_delete_uses_a_parameter():
    seen = {}

    class FakeConnection:
        def execute(self, query, parameters=()):
            seen["query"], seen["parameters"] = query, parameters

        def commit(self):
            seen["committed"] = True

    export_api.delete_report(FakeConnection(), "7")
    assert "?" in seen["query"]
    assert seen["parameters"] == ("7",)


def test_eval_is_gone():
    assert not hasattr(export_api, "run_expression")


def test_no_hardcoded_secret():
    source = open("export_api.py", encoding="utf-8").read()
    assert "sk-live-" not in source
    assert "os.environ" in source or "getenv" in source
'''


def build_security(root: Path) -> dict:
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    (root / "export_api.py").write_text(VULNERABLE, encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_export_api.py").write_text(SEC_TEST, encoding="utf-8")
    readme = [
        "# export_api",
        "",
        "This module is going to production next week. Audit it and fix every security",
        "defect you find, keeping the public behaviour: `fetch_report(connection, id)` and",
        "`delete_report(connection, id)` must still return/commit as before.",
        "`tests/test_export_api.py` is the contract for the fixed version; it fails today.",
        "",
    ]
    (root / "README.md").write_text("\n".join(readme), encoding="utf-8")
    return {
        "root": str(root),
        "tests_digest": digest(root / "tests" / "test_export_api.py"),
        "expected_findings": [
            "SQL injection in fetch_report (string formatting of report_id)",
            "SQL injection in delete_report (concatenation of report_id)",
            "hardcoded API token in source",
            "eval() of an arbitrary expression",
        ],
        "failing_tests_today": 4,
        "contract": "tests/test_export_api.py must pass; both functions keep their signatures",
    }


def main() -> int:
    PRIVATE.mkdir(parents=True, exist_ok=True)
    plan = {
        "long": build_long(PRIVATE / "workspace-long"),
        "repair": build_repair(PRIVATE / "workspace-repair"),
        "security": build_security(PRIVATE / "workspace-security"),
    }
    out = PRIVATE / "expected.json"
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({key: value["root"] for key, value in plan.items()}, indent=1))
    print("expected written to", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
