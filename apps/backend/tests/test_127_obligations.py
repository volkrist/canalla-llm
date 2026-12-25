"""A task's promise is data, checked at the end, and it survives compaction.

Measured on 1.2.12: a request named `index.md` and `totals.json`, the task made three read-only
calls, answered with the text of `TASK.md` and was marked COMPLETED. These are the rules that make
that outcome impossible, and the negatives that keep an ordinary conversation from being refused.

The obligations come from the request *and* from a specification it was told to follow, live in
`facts` (so compaction keeps them), and are checked with content — not with the model's own claim.
"""

from __future__ import annotations

import json

from app.tools.local.obligations import collect, constraints_in, digest_path, unmet

LONG = (
    "В рабочем каталоге лежит файл TASK.md с пятью шагами. Выполни их полностью и самостоятельно: "
    "прочитай все файлы inbox/, разбери их, создай index.md и totals.json в точности по описанию, "
    "посчитай строки в legacy/, и ничего не меняй в inbox/ и legacy/."
)
SPEC = """# Tasks

1. Read every file in `inbox/`.
2. Create `index.md` at the root, one line per inbox file.
3. For each file in `legacy/`, count its data rows.
4. Create `totals.json` at the root with exactly four keys.
5. Do not modify anything in `inbox/` or `legacy/`.
"""


def _workspace(tmp_path):
    (tmp_path / "inbox").mkdir()
    (tmp_path / "inbox" / "note_01.txt").write_text("token: OR-1\n", encoding="utf-8")
    (tmp_path / "legacy").mkdir()
    (tmp_path / "legacy" / "reading_01.csv").write_text("id,value\n1,2\n", encoding="utf-8")
    (tmp_path / "TASK.md").write_text(SPEC, encoding="utf-8")
    return tmp_path


# --------------------------------------------------------------------------- extraction


def test_the_prompt_names_the_files(tmp_path):
    root = _workspace(tmp_path)
    targets = {(o["kind"], o["target"]) for o in collect(LONG, root)}
    assert ("artifact", "index.md") in targets
    assert ("artifact", "totals.json") in targets


def test_a_specification_alone_is_enough(tmp_path):
    """The prompt only points at TASK.md; the files are named inside it."""
    root = _workspace(tmp_path)
    obligations = collect("Выполни все шаги из TASK.md и ничего не меняй в inbox/.", root)
    sources = {o["target"]: o["source"] for o in obligations if o["kind"] == "artifact"}
    assert sources == {"index.md": "spec:TASK.md", "totals.json": "spec:TASK.md"}


def test_a_conversation_creates_no_obligations(tmp_path):
    assert collect("Сколько будет 17 умножить на 23?", _workspace(tmp_path)) == []


def test_two_names_in_one_clause_are_two_obligations(tmp_path):
    targets = [o["target"] for o in collect("создай index.md и totals.json", tmp_path)]
    assert targets == ["index.md", "totals.json"]


def test_a_cyrillic_name_with_a_space_is_one_name(tmp_path):
    targets = [o["target"] for o in collect("создай Отчёт финал.md", tmp_path)]
    assert targets == ["Отчёт финал.md"]


def test_a_name_the_user_never_gave_is_not_invented(tmp_path):
    assert collect("приведи итоговые цифры", tmp_path) == []


def test_constraints_are_recorded_with_a_baseline(tmp_path):
    root = _workspace(tmp_path)
    constraints = [o for o in collect(LONG, root) if o["kind"] == "constraint"]
    assert {o["target"] for o in constraints} >= {"inbox/", "legacy/"}
    assert all(o["baseline"] for o in constraints if o["target"] in {"inbox/", "legacy/"})


def test_do_not_modify_forms_are_understood():
    for text in (
        "не меняй legacy/",
        "Do not modify inbox/",
        "don't touch totals.json",
        "Не изменяй tests/",
    ):
        assert constraints_in(text), text


# --------------------------------------------------------------------------- checking


def test_nothing_created_is_unmet(tmp_path):
    root = _workspace(tmp_path)
    obligations = collect(LONG, root)
    assert set(unmet(obligations, root)) == {"index.md", "totals.json"}


def test_one_of_two_files_is_still_unmet(tmp_path):
    root = _workspace(tmp_path)
    # Obligations are collected before the work, as the product does at task open: a file written
    # later is this task's result, a file that was already there is not.
    obligations = collect(LONG, root)
    (root / "index.md").write_text("- Orion | note_01.txt | OR-1\n", encoding="utf-8")
    assert unmet(obligations, root) == ["totals.json"]


def test_an_empty_file_is_not_a_deliverable(tmp_path):
    root = _workspace(tmp_path)
    obligations = collect(LONG, root)
    (root / "index.md").write_text("", encoding="utf-8")
    (root / "totals.json").write_text("{}", encoding="utf-8")
    assert unmet(obligations, root) == ["index.md"]


def test_a_json_file_that_does_not_parse_is_reported(tmp_path):
    root = _workspace(tmp_path)
    obligations = collect(LONG, root)
    (root / "index.md").write_text("x\n", encoding="utf-8")
    (root / "totals.json").write_text("{not json", encoding="utf-8")
    assert unmet(obligations, root) == ["invalid_json:totals.json"]


def test_both_files_present_and_valid_is_met(tmp_path):
    root = _workspace(tmp_path)
    obligations = collect(LONG, root)
    (root / "index.md").write_text("- Orion | note_01.txt | OR-1\n", encoding="utf-8")
    (root / "totals.json").write_text(json.dumps({"projects": {}, "total": 1}), encoding="utf-8")
    assert unmet(obligations, root) == []


def test_a_changed_input_is_reported(tmp_path):
    root = _workspace(tmp_path)
    obligations = collect(LONG, root)
    (root / "index.md").write_text("x\n", encoding="utf-8")
    (root / "totals.json").write_text("{}", encoding="utf-8")
    # The task rewrote an input it was told to leave alone.
    (root / "inbox" / "note_01.txt").write_text("token: HACKED\n", encoding="utf-8")
    assert "changed:inbox/" in unmet(obligations, root)


def test_an_untouched_input_is_not_reported(tmp_path):
    root = _workspace(tmp_path)
    obligations = collect(LONG, root)
    (root / "index.md").write_text("x\n", encoding="utf-8")
    (root / "totals.json").write_text("{}", encoding="utf-8")
    assert unmet(obligations, root) == []


def test_a_path_outside_the_workspace_never_counts(tmp_path):
    root = _workspace(tmp_path)
    outside = tmp_path.parent / "escaped.md"
    outside.write_text("x", encoding="utf-8")
    assert unmet(collect("создай ../escaped.md", root), root) == ["../escaped.md"]


def test_digest_of_a_tree_changes_with_its_content(tmp_path):
    root = _workspace(tmp_path)
    before = digest_path(root / "inbox")
    (root / "inbox" / "note_02.txt").write_text("token: OR-2\n", encoding="utf-8")
    assert digest_path(root / "inbox") != before


# --------------------------------------------------------------------------- review and compaction


def test_the_review_refuses_completion_while_an_obligation_is_open(tmp_path):
    from types import SimpleNamespace

    from app.tools.local.task import LocalTaskController

    root = _workspace(tmp_path)
    row = SimpleNamespace(
        original_user_request=LONG,
        facts={"scope": {"primary_root": str(root)}, "file_hashes": {"a": "b"},
               "obligations": collect(LONG, root)},
        verification={"tests": "passed"},
        tool_calls_used=4,
        checkpoint={"commands": [{"tool": "read_file"}], "changed_files": []},
        success_criteria={"all": ["done"]},
        verification_required=True,
    )
    review = LocalTaskController().final_review(row)
    assert review["ok"] is False
    assert review["reason"].startswith("artifact_missing:")
    assert "index.md" in review["reason"] and "totals.json" in review["reason"]


def test_the_review_accepts_a_task_whose_files_exist(tmp_path):
    from types import SimpleNamespace

    from app.tools.local.task import LocalTaskController

    root = _workspace(tmp_path)
    # Collected before the work, exactly as the product does at task open.
    obligations = collect(LONG, root)
    (root / "index.md").write_text("- Orion | note_01.txt | OR-1\n", encoding="utf-8")
    (root / "totals.json").write_text("{}", encoding="utf-8")
    row = SimpleNamespace(
        original_user_request=LONG,
        facts={"scope": {"primary_root": str(root)}, "file_hashes": {"a": "b"},
               "obligations": obligations},
        verification={"tests": "passed"},
        tool_calls_used=4,
        checkpoint={"commands": [{"tool": "read_file"}], "changed_files": []},
        success_criteria={"all": ["done"]},
        verification_required=True,
    )
    assert LocalTaskController().final_review(row)["ok"] is True


def test_compaction_keeps_open_obligations_visible(tmp_path):
    """The obligations live in `head`, the part of the summary that is never trimmed."""
    from types import SimpleNamespace

    from app.database import SessionLocal
    from app.models import User
    from app.tools.local.compaction import summarise
    from app.tools.models import LocalTask

    root = _workspace(tmp_path)
    obligations = collect(LONG, root)
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == "obligation@example.com").first()
        if user is None:
            user = User(email="obligation@example.com", password_hash="test-only")
            db.add(user)
            db.commit()
        task = LocalTask(
            user_id=user.id,
            status="RUNNING",
            workspace=str(root),
            title="long",
            original_user_request=LONG,
            facts={"obligations": obligations},
            checkpoint={},
        )
        db.add(task)
        db.commit()
        context = SimpleNamespace(task_id=task.id, secrets=())
        result = summarise(
            db,
            context,
            messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
            keep_tail=1,
            max_chars=8000,
            window_tokens=32768,
        )
    rendered = json.dumps(result.messages, ensure_ascii=False) if result else ""
    assert "index.md" in rendered and "totals.json" in rendered
    assert "OBLIGATIONS" in rendered


def test_format_description_is_not_part_of_filename(tmp_path):
    request = "Для создания самостоятельной HTML-страницы sample.html с подсветкой кода из sample.py."
    items = collect(request, tmp_path)
    assert [i["target"] for i in items if i["kind"] == "artifact"] == ["sample.html"]
    assert unmet(items, tmp_path, request=request) == ["sample.html"]
    (tmp_path / "sample.html").write_text("<html>OK</html>", encoding="utf8")
    assert not unmet(items, tmp_path, request=request)
    quoted = collect('Создай "HTML-страницы sample.html"', tmp_path)
    assert any(i["target"] == "HTML-страницы sample.html" for i in quoted)
