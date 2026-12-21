"""CSV counting uses a real parser, not physical line count.

The model was asked to count data rows in each legacy CSV. A quoted field can legally contain a
newline; a UTF-8 BOM and CRLF are normal Windows input. Counting non-empty physical lines made a
correct answer fail and pushed the model into a repeated wrong arithmetic loop.
"""

from __future__ import annotations

import json

from app.tools.local.obligations import collect, unmet

SPEC = (
    "Read every file in `inbox/`. For each file in `legacy/`, count its data rows. "
    'Create `totals.json` with {"files": 0, "legacy_rows": {"<file name>": 0}}. '
    "Do not modify `inbox/` or `legacy/`."
)


def _root(tmp_path):
    root = tmp_path / "workspace"
    (root / "inbox").mkdir(parents=True)
    (root / "legacy").mkdir()
    (root / "inbox" / "one.txt").write_text("one\n", encoding="utf-8")
    (root / "TASK.md").write_text(SPEC, encoding="utf-8")
    return root


def test_a_quoted_newline_is_one_record(tmp_path):
    root = _root(tmp_path)
    # Two data records; the second contains a quoted newline, so physical lines would say three.
    (root / "legacy" / "reading_00.csv").write_bytes(
        "\ufeffid,note\r\n1,\"first\"\r\n2,\"two\r\nlines\"\r\n".encode("utf-8")
    )
    obligations = collect("Выполни шаги из TASK.md.", root)
    (root / "totals.json").write_text(
        json.dumps({"files": 1, "legacy_rows": {"reading_00.csv": 2}}), encoding="utf-8"
    )
    assert "json_values:totals.json:legacy_rows" not in " ".join(unmet(obligations, root))


def test_the_physical_line_count_is_rejected(tmp_path):
    root = _root(tmp_path)
    (root / "legacy" / "reading_00.csv").write_bytes(
        "\ufeffid,note\r\n1,\"first\"\r\n2,\"two\r\nlines\"\r\n".encode("utf-8")
    )
    obligations = collect("Выполни шаги из TASK.md.", root)
    (root / "totals.json").write_text(
        json.dumps({"files": 1, "legacy_rows": {"reading_00.csv": 3}}), encoding="utf-8"
    )
    assert "json_values:totals.json:legacy_rows" in " ".join(unmet(obligations, root))
