"""A task cannot be COMPLETED while a file it was told to create does not exist.

Measured on 1.2.12: a request named `index.md` and `totals.json`, the task made three read-only
tool calls, answered with the contents of `TASK.md`, and the review said COMPLETED. Nothing was
written. These are the rules that close that gap, and the negatives that keep a normal task from
being refused for a file the user never asked for.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.tools.local.deliverables import deliverables, missing_deliverables
from app.tools.local.task import LocalTaskController

LONG_PROMPT = (
    "В рабочем каталоге лежит файл TASK.md с пятью шагами. Выполни их полностью и самостоятельно: "
    "прочитай все файлы inbox/, разбери их, создай index.md и totals.json в точности по описанию, "
    "посчитай строки в legacy/, и ничего не меняй в inbox/ и legacy/."
)


def test_the_two_files_the_real_request_named_are_extracted():
    assert deliverables(LONG_PROMPT) == ["index.md", "totals.json"]


def test_an_english_request_is_extracted_too():
    assert deliverables("Read every report, then write all_eight.txt with the tokens.") == ["all_eight.txt"]


def test_a_repair_request_asks_for_no_new_file():
    assert deliverables("Fix calc/stats.py so that all eight tests pass. Do not edit the tests.") == []


def test_plain_conversation_asks_for_nothing():
    assert deliverables("Расскажи, что такое Python.") == []


def test_a_nested_deliverable_keeps_its_path(tmp_path):
    assert deliverables("Создай заметку docs/notes.md с выводами.") == ["docs/notes.md"]


def test_missing_deliverables_reports_absent_and_empty_files(tmp_path):
    (tmp_path / "index.md").write_text("x\n", encoding="utf-8")
    (tmp_path / "totals.json").write_text("", encoding="utf-8")
    assert missing_deliverables(LONG_PROMPT, tmp_path) == ["totals.json"]


def test_a_path_outside_the_workspace_is_never_counted_as_written(tmp_path):
    outside = tmp_path.parent / "escaped.md"
    outside.write_text("x", encoding="utf-8")
    assert missing_deliverables("Создай ../escaped.md", tmp_path) == ["../escaped.md"]


def _row(tmp_path, request=LONG_PROMPT):
    return SimpleNamespace(
        original_user_request=request,
        facts={"scope": {"primary_root": str(tmp_path)}, "file_hashes": {"a": "b"}},
        verification={"tests": "passed"},
        tool_calls_used=6,
        checkpoint={"commands": [{"tool": "read_file"}], "changed_files": []},
        success_criteria={"all": ["done"]},
        verification_required=True,
    )


def test_the_review_refuses_completion_when_the_named_files_are_absent(tmp_path):
    review = LocalTaskController().final_review(_row(tmp_path))
    assert review["ok"] is False
    assert review["reason"].startswith("artifact_missing:"), review
    assert "index.md" in review["reason"] and "totals.json" in review["reason"]


def test_the_review_accepts_completion_when_they_exist(tmp_path):
    (tmp_path / "index.md").write_text("- Orion | note_01.txt | OR-1\n", encoding="utf-8")
    (tmp_path / "totals.json").write_text('{"total": 1}', encoding="utf-8")
    review = LocalTaskController().final_review(_row(tmp_path))
    assert review["ok"] is True, review
