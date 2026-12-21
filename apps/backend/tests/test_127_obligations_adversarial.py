"""Adversarial obligations: every wrong result named in the directive must stay non-COMPLETED.

The measured failure this guards against was a file that passed a shallow check: an empty JSON
object parses, an existing file exists, a rewritten instruction is a document. These tests build
those artefacts on purpose and assert the deterministic review refuses them — or, where only the
independent verifier can judge (the numeric values inside a correct-looking JSON), that a failed
verifier gates completion.

Nothing here uses a model, a GPU or the network.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from app.tools.local.obligations import collect, unmet
from app.tools.local.task import LocalTaskController

ROOT_PROMPT = (
    "Прочитай все файлы в inbox/ и создай index.md (одна строка на каждый файл в inbox/) "
    "и totals.json с итогами. Ничего не меняй в inbox/."
)
SPEC = """# Task

1. Read every file in `inbox/`.
2. Create `index.md` at the root, one line per file in `inbox/`.
3. Create `totals.json` at the root. It must have the shape {"files": 2, "tokens": 4}.
4. Do not modify anything in `inbox/`.
"""


def _workspace(tmp_path, *, files=("note_01.txt", "note_02.txt")):
    (tmp_path / "inbox").mkdir()
    for index, name in enumerate(files):
        (tmp_path / "inbox" / name).write_text(f"token: OR-{index}\n", encoding="utf-8")
    (tmp_path / "TASK.md").write_text(SPEC, encoding="utf-8")
    return tmp_path


def _review(root, obligations, *, verification=None, request="Выполни шаги из TASK.md."):
    row = SimpleNamespace(
        original_user_request=request,
        facts={"scope": {"primary_root": str(root)}, "obligations": obligations},
        verification=verification if verification is not None else {"tests": "passed"},
        tool_calls_used=4,
        checkpoint={"commands": [{"tool": "read_file"}], "changed_files": []},
        success_criteria={"all": ["done"]},
        verification_required=True,
    )
    return LocalTaskController().final_review(row)


def test_spec_rules_merge_into_a_target_the_prompt_named(tmp_path):
    """The prompt names the files; TASK.md carries the content rules. Both must survive."""
    root = _workspace(tmp_path)
    obligations = collect("Создай index.md и totals.json по инструкции из TASK.md.", root)
    by_target = {item["target"]: item for item in obligations if item["kind"] == "artifact"}
    index = json.loads(by_target["index.md"]["detail"] or "{}")
    totals = json.loads(by_target["totals.json"]["detail"] or "{}")
    assert index.get("min_lines") == 2, index
    assert totals.get("required_keys") == ["files", "tokens"], totals


def test_a_preexisting_file_is_not_the_result(tmp_path):
    """The user asked to create it; a file that was already there is not proof of work."""
    root = _workspace(tmp_path)
    (root / "index.md").write_text(
        "- OR-0 | note_01.txt\n- OR-1 | note_02.txt\n", encoding="utf-8"
    )
    (root / "totals.json").write_text(json.dumps({"files": 2, "tokens": 4}), encoding="utf-8")
    obligations = collect(ROOT_PROMPT, root)  # recorded *after* the files existed
    # `totals.json` has no content rule here, so an unchanged file cannot be told apart from a
    # result; `index.md` carries the one-line-per-inbox-file rule and its two lines do conform, so
    # the existing file is legitimately accepted without a pointless rewrite.
    outstanding = unmet(obligations, root, request=ROOT_PROMPT)
    assert "pre_existing:totals.json" in outstanding
    assert not any(entry.endswith(":index.md") for entry in outstanding)


def test_a_preexisting_file_whose_content_conforms_is_accepted(tmp_path):
    """No pointless rewrite when a content rule independently proves conformance."""
    root = _workspace(tmp_path)
    obligations = collect(ROOT_PROMPT, root)  # collected before any work
    (root / "index.md").write_text(
        "- OR-0 | note_01.txt\n- OR-1 | note_02.txt\n", encoding="utf-8"
    )
    (root / "totals.json").write_text(json.dumps({"files": 2, "tokens": 4}), encoding="utf-8")
    # Simulate the artefacts having been there before the task: baseline equals content, but the
    # spec's one-line-per-file and JSON-shape rules prove it is the requested result.
    for item in obligations:
        if item["kind"] == "artifact":
            item["baseline"] = "same-as-content"
    assert unmet(obligations, root, request=ROOT_PROMPT) == []


def test_an_empty_json_object_does_not_satisfy_a_shape(tmp_path):
    root = _workspace(tmp_path)
    obligations = [
        {
            "kind": "artifact",
            "target": "totals.json",
            "source": "prompt",
            "detail": json.dumps({"required_keys": ["files", "tokens"]}),
            "baseline": "",
            "met": None,
        }
    ]
    (root / "totals.json").write_text("{}", encoding="utf-8")
    assert unmet(obligations, root) == ["json_keys:totals.json:files,tokens"]


def test_a_json_with_all_values_null_is_not_a_result(tmp_path):
    root = _workspace(tmp_path)
    obligations = [
        {
            "kind": "artifact",
            "target": "totals.json",
            "source": "prompt",
            "detail": json.dumps({"required_keys": ["files", "tokens"]}),
            "baseline": "",
            "met": None,
        }
    ]
    (root / "totals.json").write_text(
        json.dumps({"files": None, "tokens": ""}), encoding="utf-8"
    )
    assert unmet(obligations, root) == ["json_keys:totals.json:files,tokens"]


def test_the_right_keys_are_accepted(tmp_path):
    root = _workspace(tmp_path)
    obligations = [
        {
            "kind": "artifact",
            "target": "totals.json",
            "source": "prompt",
            "detail": json.dumps({"required_keys": ["files", "tokens"]}),
            "baseline": "",
            "met": None,
        }
    ]
    (root / "totals.json").write_text(
        json.dumps({"files": 2, "tokens": 2}), encoding="utf-8"
    )
    assert unmet(obligations, root) == []


def test_a_restated_instruction_is_not_a_deliverable(tmp_path):
    root = _workspace(tmp_path)
    obligations = collect(ROOT_PROMPT, root)
    # The 'document' is the instruction back, one clause per line.
    (root / "index.md").write_text(
        "Прочитай все файлы в inbox/\n"
        "создай index.md (одна строка на каждый файл в inbox/)\n"
        "и totals.json с итогами\n",
        encoding="utf-8",
    )
    (root / "totals.json").write_text(json.dumps({"files": 2, "tokens": 2}), encoding="utf-8")
    assert "restates_request:index.md" in unmet(obligations, root, request=ROOT_PROMPT)


def test_one_line_per_file_is_a_content_rule_not_a_guess(tmp_path):
    root = _workspace(tmp_path, files=("a.txt", "b.txt", "c.txt"))
    obligations = collect("Выполни шаги из TASK.md.", root)
    # The spec is the source of the rule; a single line for three files is not enough.
    (root / "index.md").write_text("- only one\n", encoding="utf-8")
    (root / "totals.json").write_text(json.dumps({"files": 3, "tokens": 3}), encoding="utf-8")
    assert "too_few_lines:index.md:1/3" in unmet(obligations, root)


def test_a_json_map_must_cover_every_file_in_the_directory_it_names(tmp_path):
    root = _workspace(tmp_path)
    legacy = root / "legacy"
    legacy.mkdir()
    for index in range(3):
        (legacy / f"reading_{index:02d}.csv").write_text("id,value\n1,2\n", encoding="utf-8")
    spec = (
        "Read every file in `inbox/`. For each file in `legacy/`, count its data rows. "
        'Create `totals.json` with {"files": 0, "legacy_rows": {"<file name>": 0}}. '
        "Do not modify `inbox/` or `legacy/`."
    )
    (root / "TASK.md").write_text(spec, encoding="utf-8")
    obligations = collect("Выполни шаги из TASK.md.", root)
    (root / "totals.json").write_text(
        json.dumps(
            {
                "files": 2,
                "legacy_rows": {"reading_00.csv": 1, "reading_01.csv": 1},
            }
        ),
        encoding="utf-8",
    )
    assert "json_coverage:totals.json:legacy_rows" in unmet(obligations, root)
    # All files present but the counts are wrong: the arithmetic is recomputed from the inputs.
    (root / "totals.json").write_text(
        json.dumps(
            {
                "files": 2,
                "legacy_rows": {
                    "reading_00.csv": 9,
                    "reading_01.csv": 9,
                    "reading_02.csv": 9,
                },
            }
        ),
        encoding="utf-8",
    )
    assert "json_values:totals.json:legacy_rows" in " ".join(unmet(obligations, root))
    (root / "totals.json").write_text(
        json.dumps(
            {
                "files": 2,
                "legacy_rows": {
                    "reading_00.csv": 1,
                    "reading_01.csv": 1,
                    "reading_02.csv": 1,
                },
            }
        ),
        encoding="utf-8",
    )
    assert "json_coverage:totals.json:legacy_rows" not in unmet(obligations, root)


def test_one_line_per_inbox_file_also_sets_the_count(tmp_path):
    """The measured partial result: the model saw 20 names and wrote 12 lines."""
    root = _workspace(tmp_path, files=("a.txt", "b.txt", "c.txt", "d.txt"))
    obligations = collect(
        "Создай index.md: одна строка на каждый файл в `inbox/`, и totals.json.", root
    )
    (root / "index.md").write_text("- one\n- two\n", encoding="utf-8")
    (root / "totals.json").write_text("{}", encoding="utf-8")
    assert "too_few_lines:index.md:2/4" in unmet(obligations, root)


def test_the_english_per_directory_phrases_are_understood(tmp_path):
    root = _workspace(tmp_path, files=("a.txt", "b.txt", "c.txt"))
    for phrase in (
        "Create index.md with one line per inbox file.",
        "Create index.md with one line for each file in `inbox/`.",
    ):
        obligations = collect(phrase, root)
        (root / "index.md").write_text("- one\n", encoding="utf-8")
        assert "too_few_lines:index.md:1/3" in unmet(obligations, root), phrase


def test_requirements_from_a_spec_are_extracted_even_when_the_prompt_is_short(tmp_path):
    root = _workspace(tmp_path)
    obligations = collect("Выполни все шаги из TASK.md.", root)
    targets = {item["target"] for item in obligations if item["kind"] == "artifact"}
    assert targets == {"index.md", "totals.json"}
    keys = next(
        json.loads(item["detail"] or "{}").get("required_keys")
        for item in obligations
        if item["target"] == "totals.json"
    )
    assert keys == ["files", "tokens"]


def test_only_one_of_several_results_is_not_completion(tmp_path):
    root = _workspace(tmp_path)
    obligations = collect(ROOT_PROMPT, root)
    (root / "index.md").write_text(
        "- OR-0 | note_01.txt\n- OR-1 | note_02.txt\n", encoding="utf-8"
    )
    assert unmet(obligations, root, request=ROOT_PROMPT) == ["totals.json"]
    assert _review(root, obligations)["ok"] is False


def test_a_protected_input_change_is_reported(tmp_path):
    root = _workspace(tmp_path)
    obligations = collect(ROOT_PROMPT, root)
    (root / "index.md").write_text(
        "- OR-0 | note_01.txt\n- OR-1 | note_02.txt\n", encoding="utf-8"
    )
    (root / "totals.json").write_text(json.dumps({"files": 2, "tokens": 2}), encoding="utf-8")
    (root / "inbox" / "note_01.txt").write_text("token: TAMPERED\n", encoding="utf-8")
    assert "changed:inbox/" in unmet(obligations, root, request=ROOT_PROMPT)


def test_a_directory_in_place_of_the_file_is_a_failed_check_not_a_crash(tmp_path):
    root = _workspace(tmp_path)
    obligations = collect(ROOT_PROMPT, root)
    (root / "index.md").mkdir()
    assert "index.md" in unmet(obligations, root, request=ROOT_PROMPT)


def test_obligations_survive_a_serialisation_boundary(tmp_path):
    """`facts` is JSON in SQLite; a restart must not lose the promise or its rules."""
    root = _workspace(tmp_path)
    obligations = json.loads(json.dumps(collect("Выполни шаги из TASK.md.", root)))
    (root / "index.md").write_text("- one\n- two\n", encoding="utf-8")
    assert unmet(obligations, root) == ["totals.json"]
    (root / "totals.json").write_text(json.dumps({"files": 2, "tokens": 2}), encoding="utf-8")
    assert unmet(obligations, root) == []


def test_a_greeting_creates_no_obligation_and_no_refusal(tmp_path):
    root = _workspace(tmp_path)
    assert collect("Привет! Как дела?", root) == []
    review = _review(root, [], request="Привет! Как дела?")
    assert review["ok"] is True, review


def test_a_failed_independent_verifier_gates_completion(tmp_path):
    """A correct-looking file is not enough when the verifier that checked it failed."""
    root = _workspace(tmp_path)
    obligations = collect(ROOT_PROMPT, root)
    (root / "index.md").write_text(
        "- OR-0 | note_01.txt\n- OR-1 | note_02.txt\n", encoding="utf-8"
    )
    (root / "totals.json").write_text(json.dumps({"files": 2, "tokens": 2}), encoding="utf-8")
    review = _review(root, obligations, verification={"agent": "live", "evidence_ok": False})
    assert review["ok"] is False
    assert review["reason"] == "evidence_failed"
