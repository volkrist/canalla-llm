"""A specification rule belongs to the artifact it names.

The live run's `REPORT.md` inherited `min_lines: 20` from the index rule because the extractor
searched the whole document for "one line per file". A correct report of a few lines would then be
rejected forever.
"""

from __future__ import annotations

from app.tools.local.obligations import artifacts_in

SPEC = """1. Read every file in `inbox/`.
2. Create `index.md` at the root: one line per inbox file, sorted by name.
3. For each file in `legacy/`, count its data rows.
4. Create `totals.json` with {"files": 0, "legacy_rows": {}}.
5. Do not modify `inbox/`.
6. Create `REPORT.md` with what you fixed and the final test line.
"""


def _workspace(tmp_path):
    (tmp_path / "inbox").mkdir()
    (tmp_path / "legacy").mkdir()
    for index in range(3):
        (tmp_path / "inbox" / f"n{index}.txt").write_text("token: X\n", encoding="utf-8")
        (tmp_path / "legacy" / f"l{index}.csv").write_text("id,v\n1,2\n", encoding="utf-8")
    return tmp_path


def _by_target(items):
    return {item.target: item for item in items}


def test_index_gets_the_line_rule_but_report_does_not(tmp_path):
    items = _by_target(artifacts_in(SPEC, base=_workspace(tmp_path)))
    assert '"min_lines": 3' in items["index.md"].detail
    assert "min_lines" not in items["REPORT.md"].detail


def test_totals_keeps_the_coverage_rule(tmp_path):
    items = _by_target(artifacts_in(SPEC, base=_workspace(tmp_path)))
    detail = items["totals.json"].detail
    assert '"per_file_key": "legacy_rows"' in detail
    assert '"per_file_dir": "legacy"' in detail
