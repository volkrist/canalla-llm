"""Regressions from the 14 Dec 2026 live Windows task (task 58e3a656-…).

That run asked Canalla to open Notepad, create `notes.txt` in the project folder and read it back.
The controller produced an eight-step *code scaffold* plan ("Write the tests", "Write the README"),
then refused completion forever with `tests_not_verified` — while its own verification said the
tests were `not_applicable`. The same run also recorded two `CHECK_INVALID` verifications and a
contract whose checks lived under `verification:` (with the verifier's own field names) instead of
`check:` (with the contract's field names), so the controller saw no check at all.

Each test below pins one of those causes to the observable behaviour that fixes it.
"""

from __future__ import annotations

import json

from app.tools.local import goal_contract
from app.tools.local.plan import default_plan, is_coding_request, looks_like_greenfield

NOTEPAD_PROMPT = (
    "Открой Блокнот. Создай в папке проекта файл notes.txt с текстом: Canalla wrote this line. "
    "Сохрани файл именно в эту папку. Затем прочитай файл с диска и подтверди, что содержимое "
    "совпадает."
)


def test_a_file_in_the_project_folder_is_not_a_greenfield_project():
    assert not looks_like_greenfield(NOTEPAD_PROMPT)
    assert not is_coding_request(NOTEPAD_PROMPT)

    plan = default_plan(NOTEPAD_PROMPT, coding=False, research=False, tor=False)
    keys = [item["key"] for item in plan]
    assert "scaffold" not in keys
    assert "tests" not in keys
    assert "readme" not in keys


def test_a_build_from_scratch_is_still_greenfield():
    """The fix above must not turn real project builds into file tasks."""
    h1 = (
        "В папке C:\\work\\h1 создай рабочий Python CLI-проект h1_cli: пакет "
        "h1_cli/__main__.py, h1_cli/core.py, tests/test_core.py и README.md. "
        "python -m h1_cli должен печатать H1_CLI_OK, pytest -q должен проходить."
    )
    assert looks_like_greenfield(h1)
    assert is_coding_request(h1)
    keys = [item["key"] for item in default_plan(h1, coding=True, research=False, tor=False)]
    assert "scaffold" in keys and "tests" in keys


def test_create_a_file_named_like_a_project_is_not_greenfield():
    assert not looks_like_greenfield("Создай в папке проекта файл project.json с настройками")
    assert not looks_like_greenfield("Create a file in the project folder called app.py")


def test_a_not_applicable_test_state_does_not_block_the_task(tmp_path, client, auth):
    """The verdict and the recorder must agree.

    `verification["tests"] == "not_applicable"` means this task never had a test deliverable. The
    task verdict re-derived "coding" from the prompt text and turned that into an eternal
    `tests_not_verified` gap with no legal move for the model.
    """
    from app.database import SessionLocal
    from app.tools.local.task import LocalTaskController
    from app.tools.models import LocalTask

    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    root = tmp_path / "ws"
    root.mkdir()
    (root / "notes.txt").write_text("Canalla wrote this line.\n", encoding="utf-8")

    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="notepad",
            status="EXECUTING",
            original_user_request=NOTEPAD_PROMPT,
            tool_calls_used=3,
            facts={"scope": {"primary_root": str(root)}},
            verification={"tests": "not_applicable", "evidence_ok": True},
            checkpoint={"commands": [{"tool": "write_file"}], "test_command": []},
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        missing = LocalTaskController().final_review(task)["missing"]

    assert "tests_not_verified" not in missing
    assert "verification_required" not in missing


def test_contract_accepts_the_verification_spelling_and_verifier_fields():
    payload = {
        "goal": "Create notes.txt and read it back",
        "required_outcomes": [
            {
                "id": "exists",
                "text": "notes.txt exists",
                # The model wrote `verification` with `target`, as `verify_result` does.
                "verification": {"kind": "file_exists", "target": "notes.txt"},
            },
            {
                "id": "content",
                "text": "content matches",
                # `contains` is the verifier's spelling; the contract stores it as `text`.
                "check": {
                    "kind": "file_contains",
                    "path": "notes.txt",
                    "contains": "Canalla wrote this line.",
                },
            },
            {
                "id": "readback",
                "text": "readback digest",
                "verification": {
                    "kind": "file_sha256",
                    "target": "notes.txt",
                    "expected": "a" * 64,
                },
            },
            {
                "id": "window",
                "text": "notepad window",
                "check": {"kind": "window_present", "target": "notes.txt — Блокнот"},
            },
        ],
    }

    contract = goal_contract.from_model(payload, "/work")
    assert contract is not None
    checks = {item["id"]: item.get("check") for item in contract["required_outcomes"]}
    assert checks["exists"]["kind"] == "file_exists"
    assert checks["exists"]["path"] == "notes.txt"
    assert checks["content"]["kind"] == "file_contains"
    assert checks["content"]["text"] == "Canalla wrote this line."
    assert checks["readback"]["sha256"] == "a" * 64
    assert checks["window"]["target"] == "notes.txt — Блокнот"
    # A check that can be evaluated means the outcome is not reported as unverified.
    assert goal_contract.has_enforced(contract)


def test_an_unsupported_contract_check_is_still_dropped_not_faked():
    contract = goal_contract.from_model(
        {
            "goal": "g",
            "required_outcomes": [
                {"id": "x", "text": "made up", "check": {"kind": "made_up_kind", "path": "x"}},
            ],
        },
        "/work",
    )
    assert contract is not None
    assert contract["required_outcomes"][0].get("check") is None


def test_file_contains_with_only_contains_is_evaluated(tmp_path):
    """`{"contains": …}` used to leave an empty needle, which is in every file (a false PASS)."""
    from app.agent.verifier import Verifier

    target = tmp_path / "notes.txt"
    target.write_text("Canalla wrote this line.\n", encoding="utf-8")

    passed = Verifier().check(
        {"kind": "file_contains", "target": str(target), "contains": "Canalla wrote this line."}
    )
    assert passed.ok is True

    failed = Verifier().check(
        {"kind": "file_contains", "target": str(target), "contains": "something else"}
    )
    assert failed.ok is False


def test_file_contains_without_text_is_invalid_not_a_pass(tmp_path):
    from app.agent.verifier import Verifier

    target = tmp_path / "notes.txt"
    target.write_text("any content\n", encoding="utf-8")
    evidence = Verifier().check({"kind": "file_contains", "target": str(target)})
    assert evidence.kind == "CHECK_INVALID"
    assert evidence.ok is False


def test_file_sha256_accepts_the_digest_alias(tmp_path):
    import hashlib

    from app.agent.verifier import Verifier

    target = tmp_path / "notes.txt"
    target.write_text("Canalla wrote this line.\n", encoding="utf-8")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    assert Verifier().check({"kind": "file_sha256", "target": str(target), "sha256": digest}).ok


def test_verify_result_resolves_a_relative_path_in_the_workspace(tmp_path):
    """The contract says relative paths are workspace-relative; `verify_result` must agree.

    The installed-build run sent `notes.txt` and was refused because the verifier compared it to
    the sidecar's own cwd. It cost two turns and produced CHECK_REFUSED for a correct file.
    """
    import asyncio
    from types import SimpleNamespace

    from app.tools.agent_tools import VerifyArgs, VerifyProvider

    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("Canalla wrote this line.\n", encoding="utf-8")
    context = SimpleNamespace(
        settings=SimpleNamespace(workspace_roots=[str(workspace)]),
        workspace=None,
        task_id=None,
    )
    result = asyncio.run(
        VerifyProvider().execute(
            VerifyArgs(
                checks=[
                    {"kind": "file_exists", "target": "notes.txt"},
                    {
                        "kind": "file_contains",
                        "target": "notes.txt",
                        "expected": "Canalla wrote this line.",
                    },
                ]
            ),
            context,
        )
    )
    payload = json.loads(result.text)
    assert payload["ok"] is True, payload
    assert payload["summary"]["failed"] == 0


def test_verify_result_still_refuses_a_path_outside_the_workspace(tmp_path):
    import asyncio
    from types import SimpleNamespace

    from app.tools.agent_tools import VerifyArgs, VerifyProvider

    workspace = tmp_path / "ws"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")
    context = SimpleNamespace(
        settings=SimpleNamespace(workspace_roots=[str(workspace)]),
        workspace=None,
        task_id=None,
    )
    result = asyncio.run(
        VerifyProvider().execute(
            VerifyArgs(
                checks=[
                    {"kind": "file_exists", "target": str(outside)},
                    {"kind": "file_exists", "target": "../outside.txt"},
                ]
            ),
            context,
        )
    )
    payload = json.loads(result.text)
    assert payload["ok"] is False
    assert payload["summary"]["kinds"]["CHECK_REFUSED"]["failed"] == 2
    assert all(item["reason"] == "outside_workspace_roots" for item in payload["refused_detail"])
