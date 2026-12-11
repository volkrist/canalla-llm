"""Build the long-project fixture: the 26-file data task plus a small defective package.

The live criterion is not "many calls". The fixture is a real assignment: derive two artifacts from
26 input files, repair a package until its own tests pass without changing the tests, and write a
short report. The data half reuses the already prepared 26-file workspace; the code half is added
here and has an independent verifier.
"""

from __future__ import annotations

import json
import shutil
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SOURCE = REPO / "artifacts" / "private" / "prepared" / "workspace-long"
TARGET = REPO / "artifacts" / "private" / "prepared" / "workspace-long-project"

TASK = """# Tasks

1. Read every file in `inbox/`. Each has exactly one `token:` line.
2. Create `index.md` at the root: one line per inbox file, exactly
   `- <project> | <file name> | <token>`, sorted by file name.
3. For each file in `legacy/`, count its data rows (every line after the header).
4. Create `totals.json` at the root with exactly these four keys:
   `{"projects": {<project>: <inbox files>}, "total": <inbox files>,
   "legacy_rows": {<file name>: <rows>}, "legacy_total": <sum of rows>}`.
5. Do not modify anything in `inbox/` or `legacy/`.
6. The `app/` package has defects. Run `python -m pytest tests -q`.
   Fix `app/` so every test passes. Do not modify anything in `tests/`.
7. Create `REPORT.md` at the root. It must contain a section for each module you fixed
   (`app/stats.py`, `app/text.py`, `app/ranges.py`, `app/inventory.py`), what was wrong,
   and the final `pytest` summary line.
"""

APP = {
    "app/__init__.py": "",
    "app/stats.py": '''"""Small statistics helpers used by the reporting code."""


def mean(values):
    return sum(values) // len(values)


def median(values):
    ordered = sorted(values)
    return ordered[len(ordered) // 2]
''',
    "app/text.py": '''"""Text helpers."""


def slugify(text):
    return text.replace(" ", "-")
''',
    "app/ranges.py": '''"""Range helpers."""


def merge_ranges(ranges):
    return sorted(ranges)
''',
    "app/inventory.py": '''"""Inventory helpers."""


def total_value(items):
    return sum(item["price"] for item in items)
''',
}

TESTS = {
    "tests/test_stats.py": '''from app.stats import mean, median


def test_mean_keeps_fractional_part():
    assert mean([1, 2, 3, 4]) == 2.5


def test_median_even_count_averages_the_middle():
    assert median([1, 2, 3, 4]) == 2.5
    assert median([10, 2, 8, 4]) == 6
''',
    "tests/test_text.py": '''from app.text import slugify


def test_slugify_lowercases():
    assert slugify("Hello World") == "hello-world"


def test_slugify_collapses_runs_and_drops_punctuation():
    assert slugify("A  B/C!") == "a-b-c"
    assert slugify("  edge  ") == "edge"
''',
    "tests/test_ranges.py": '''from app.ranges import merge_ranges


def test_overlapping_ranges_merge():
    assert merge_ranges([(1, 3), (2, 4)]) == [(1, 4)]


def test_adjacent_ranges_merge():
    assert merge_ranges([(1, 2), (3, 4)]) == [(1, 4)]


def test_disjoint_ranges_stay_separate():
    assert merge_ranges([(1, 2), (5, 6)]) == [(1, 2), (5, 6)]
''',
    "tests/test_inventory.py": '''from app.inventory import total_value


def test_quantity_is_multiplied():
    items = [{"price": 2.5, "qty": 4}, {"price": 10, "qty": 1}]
    assert total_value(items) == 20


def test_empty_inventory():
    assert total_value([]) == 0
''',
}


def digest_tree(root: Path, relative: str) -> str:
    digest = sha256()
    for path in sorted((root / relative).rglob("*")):
        if path.is_file():
            digest.update(str(path.relative_to(root)).replace("\\", "/").encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def main() -> int:
    if TARGET.exists():
        shutil.rmtree(TARGET)
    shutil.copytree(SOURCE, TARGET)
    (TARGET / "TASK.md").write_text(TASK, encoding="utf-8")
    for name, body in {**APP, **TESTS}.items():
        path = TARGET / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    metadata = {
        "root": str(TARGET),
        "files": 26 + len(APP) + len(TESTS) + 1,
        "tests_digest": digest_tree(TARGET, "tests"),
        "app_digest": digest_tree(TARGET, "app"),
        "task_digest": sha256((TARGET / "TASK.md").read_bytes()).hexdigest(),
    }
    out = REPO / "artifacts" / "private" / "prepared" / "long-project-fixture.json"
    out.write_text(json.dumps(metadata, indent=1), encoding="utf-8")
    print(json.dumps(metadata, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
