"""Regressions for the 14 Dec 2026 false COMPLETED and the financial controller.

The installed-build run (task `196edae9`) returned `window_act` with `{"ok": false,
"error": "window_not_found"}`, the host's exit code was 0, the tool was recorded as completed, the
model wrote the requested file with `write_file` and the task was marked COMPLETED — while the
user's explicit «Открой Блокнот» had never happened. Each test below pins one link of that chain.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import pathlib
from types import SimpleNamespace

import pytest

from app.tools.contracts import RiskLevel, ToolError
from app.tools.local import facts as facts_module
from app.tools.local.obligations import collect, gui_in, unmet
from app.tools.local.provider import LocalDeviceProvider
from app.tools.local.scope import TaskScope, assert_scope
from app.tools.policy import effective_risk

NOTEPAD_REQUEST = (
    "Открой Блокнот. Создай в папке проекта файл notes.txt с текстом: Canalla wrote this line. "
    "Сохрани файл именно в эту папку. Затем прочитай файл с диска и подтверди, что содержимое "
    "совпадает."
)
FAILED_UIA = {
    "exit_code": 0,
    "stdout": json.dumps(
        {"action": "set_value", "element": None, "ok": False, "observed": "window '' not found",
         "window": None, "error": "window_not_found"}
    ),
    "stderr": "",
    "text": json.dumps({"action": "set_value", "ok": False, "error": "window_not_found"}),
}
FOUR_WINDOWS = {
    "exit_code": 0,
    "stdout": json.dumps(
        {
            "observed": "2 windows",
            "ok": True,
            "action": "list_windows",
            "windows": [
                {"handle": 1, "title": "alex-llm — AI-HANDOFF.md", "class_name": "Zed::Window"},
                {"handle": 2, "title": "ChatGPT", "class_name": "Chrome_WidgetWin_1"},
            ],
        }
    ),
    "stderr": "",
    "text": "",
}
NOTEPAD_WINDOW = {
    "exit_code": 0,
    "stdout": json.dumps(
        {
            "observed": "1 windows",
            "ok": True,
            "action": "list_windows",
            "windows": [
                {"handle": 3, "title": "notes.txt — Блокнот", "class_name": "Notepad"},
            ],
        }
    ),
    "stderr": "",
    "text": "",
}


def _context(payload: dict):
    return SimpleNamespace(preview={"host_result": payload})


def test_a_failed_window_action_is_not_a_successful_tool_result():
    provider = LocalDeviceProvider("local_gui")
    with pytest.raises(ToolError) as raised:
        asyncio.run(provider.execute(None, _context(FAILED_UIA)))
    assert raised.value.code == "window_not_found"


def test_a_successful_window_inspection_reports_its_outcome():
    provider = LocalDeviceProvider("local_gui")
    result = asyncio.run(provider.execute(None, _context(NOTEPAD_WINDOW)))
    assert result.metadata["ok"] is True
    assert result.metadata["gui_action"] == "list_windows"
    assert result.metadata["windows"][0]["title"].endswith("Блокнот")


def test_a_user_process_printing_ok_false_is_not_a_tool_failure():
    """`run_process` stdout belongs to the executed program, not to the host protocol."""
    provider = LocalDeviceProvider("local_process")
    payload = {
        "exit_code": 0,
        "stdout": '{"ok": false}',
        "stderr": "",
        "text": '{"ok": false}',
    }
    result = asyncio.run(provider.execute(None, _context(payload)))
    assert result.text == '{"ok": false}'


def test_window_observations_become_facts():
    output = {
        "text": "1 windows",
        "metadata": {
            "ok": True,
            "gui_action": "list_windows",
            "observed": "1 windows",
            "windows": [{"title": "notes.txt — Блокнот", "class_name": "Notepad", "process_id": 1}],
        },
    }
    updated = facts_module.from_tool(
        {}, "window_inspect", output, arguments={"action": "list_windows"}
    )
    observed = [item for item in updated["verified"] if item["kind"] == "WINDOW_OBSERVED"]
    assert observed and observed[0]["windows"][0]["title"].endswith("Блокнот")


def test_the_notepad_request_creates_a_gui_obligation():
    obligations = gui_in(NOTEPAD_REQUEST)
    assert [item.target.rstrip(".") for item in obligations] == ["Блокнот"]
    collected = collect(NOTEPAD_REQUEST, "", read_specs=False, record_baseline=False)
    assert any(item["kind"] == "gui" for item in collected)


def test_a_file_write_does_not_satisfy_an_explicit_open_request():
    """The exact false COMPLETED: no window ever showed Notepad."""
    obligations = collect(NOTEPAD_REQUEST, "", read_specs=False, record_baseline=False)
    failed_facts = {
        "verified": [
            {
                "kind": "WINDOW_OBSERVED",
                "ok": True,
                "observed": "2 windows",
                "windows": [
                    {"title": "alex-llm — AI-HANDOFF.md", "class_name": "Zed::Window"},
                    {"title": "ChatGPT", "class_name": "Chrome_WidgetWin_1"},
                ],
            },
            {"kind": "FILE_WRITTEN", "path": "notes.txt", "after_sha": "a" * 64},
        ]
    }
    gaps = unmet(obligations, "", facts=failed_facts, verification={})
    assert any(gap.startswith("gui_not_proven") for gap in gaps), gaps


def test_an_observed_application_window_satisfies_the_gui_obligation():
    obligations = collect(NOTEPAD_REQUEST, "", read_specs=False, record_baseline=False)
    facts = {
        "verified": [
            {
                "kind": "WINDOW_OBSERVED",
                "ok": True,
                "windows": [{"title": "notes.txt — Блокнот", "class_name": "Notepad"}],
            }
        ]
    }
    assert not [gap for gap in unmet(obligations, "", facts=facts, verification={}) if gap.startswith("gui_")]


def test_a_verified_window_present_evidence_satisfies_the_gui_obligation():
    obligations = collect(NOTEPAD_REQUEST, "", read_specs=False, record_baseline=False)
    verification = {
        "evidence": [
            {"kind": "window_present", "target": "notes.txt — Блокнот", "ok": True},
        ]
    }
    assert not [gap for gap in unmet(obligations, "", facts={}, verification=verification) if gap.startswith("gui_")]


def test_launching_an_installed_program_is_not_a_workspace_write(tmp_path):
    scope = TaskScope(primary_root=str(tmp_path), allowed_roots=[str(tmp_path)])
    # Notepad lives in C:\Windows\System32, outside the task folder: launching it is legitimate.
    assert_scope(
        "run_process",
        {"executable": "notepad.exe", "argv": ["C:\\Windows\\System32\\notepad.exe"]},
        scope,
    )
    outside_script = tmp_path.parent / "outside_script.py"
    with pytest.raises(ToolError) as raised:
        assert_scope("run_python", {"argv": [str(outside_script)]}, scope)
    assert raised.value.code == "workspace_scope"


def test_the_exact_false_completed_is_refused_by_the_task_verdict(tmp_path, client, auth):
    """End to end through `final_review`: the file exists, the window never did."""
    from app.database import SessionLocal
    from app.tools.local.task import LocalTaskController
    from app.tools.models import LocalTask

    root = tmp_path / "ws"
    root.mkdir()
    (root / "notes.txt").write_text("Canalla wrote this line.\n", encoding="utf-8")
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    with SessionLocal() as db:
        row = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="notepad",
            status="EXECUTING",
            original_user_request=NOTEPAD_REQUEST,
            tool_calls_used=4,
            facts={
                "scope": {"primary_root": str(root)},
                "obligations": collect(
                    NOTEPAD_REQUEST, root, read_specs=False, record_baseline=False
                ),
                "verified": [
                    {
                        "kind": "WINDOW_OBSERVED",
                        "ok": True,
                        "windows": [
                            {"title": "alex-llm — AI-HANDOFF.md", "class_name": "Zed::Window"}
                        ],
                    },
                    {"kind": "FILE_WRITTEN", "path": str(root / "notes.txt")},
                ],
            },
            verification={"tests": "not_applicable", "evidence_ok": True},
            checkpoint={"commands": [{"tool": "write_file"}], "test_command": []},
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        review = LocalTaskController().final_review(row)

    assert review["ok"] is False, review
    assert any("gui_not_proven" in item for item in review["missing"]), review["missing"]


def _browser_definition():
    return SimpleNamespace(name="web_browser", capability="browser", risk_level=RiskLevel.NORMAL_CHANGE)


def _click(selector: str):
    return SimpleNamespace(operation="click", selector=selector, url="http://127.0.0.1:8000/form")


def test_a_buttons_name_does_not_authorise_a_click():
    """`submit`/`save`/`send` in a selector used to downgrade any click to a normal change."""
    assert effective_risk(_browser_definition(), _click("#save")) == RiskLevel.SENSITIVE
    assert effective_risk(_browser_definition(), _click("button[type=submit]")) == RiskLevel.SENSITIVE


def test_an_assignment_that_asks_to_submit_authorises_the_submit_click():
    context = SimpleNamespace(
        user_prompt="Открой в браузере http://127.0.0.1:8000/form, заполни поле title и отправь форму."
    )
    assert effective_risk(_browser_definition(), _click("#submit"), context) == RiskLevel.NORMAL_CHANGE


def test_a_link_click_is_navigation_and_a_destructive_click_is_never_authorised():
    context = SimpleNamespace(
        user_prompt="Открой https://example.test и отправь форму, затем изучи ссылки.",
        verified_facts={
            "verified": [
                {
                    "kind": "BROWSER_STATE",
                    "url": "https://example.test",
                    "elements": [
                        {"tag": "a", "text": "Documentation", "selector": "#docs-link", "href": "/docs"},
                        {"tag": "button", "text": "Delete account", "selector": "#delete-account"},
                        {"tag": "button", "type": "submit", "text": "Send", "selector": "#submit"},
                    ],
                }
            ]
        },
    )
    link = SimpleNamespace(operation="click", selector="#docs-link")
    assert effective_risk(_browser_definition(), link, context) == RiskLevel.NORMAL_CHANGE
    assert (
        effective_risk(
            _browser_definition(), SimpleNamespace(operation="click", link_id="L2"), context
        )
        == RiskLevel.NORMAL_CHANGE
    )
    # Even inside an authorised form, a destructive button stays sensitive.
    assert (
        effective_risk(
            _browser_definition(),
            SimpleNamespace(operation="click", selector="#delete-account"),
            context,
        )
        == RiskLevel.SENSITIVE
    )
    assert (
        effective_risk(
            _browser_definition(), SimpleNamespace(operation="click", selector="#submit"), context
        )
        == RiskLevel.NORMAL_CHANGE
    )


def test_find_tools_rotates_instead_of_locking_out_a_new_tool(tmp_path, client, auth):
    from app.database import SessionLocal
    from app.tools.discovery import ENABLE_LIMIT, FindToolsArgs, FindToolsProvider
    from app.tools.models import LocalTask
    from app.tools.registry import make_registry

    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    with SessionLocal() as db:
        row = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="rotation",
            status="EXECUTING",
            original_user_request="Do the work.",
            facts={},
            verification={},
            checkpoint={},
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        task_id = row.id

    context = SimpleNamespace(task_id=task_id, discovered_tools=[f"old_tool_{i}" for i in range(ENABLE_LIMIT)])
    before = list(context.discovered_tools)
    result = asyncio.run(
        FindToolsProvider(make_registry()).execute(
            FindToolsArgs(query="git diff a branch"), context
        )
    )
    payload = json.loads(result.text)
    assert payload["enabled"], payload
    assert payload["enabled"][0] in context.discovered_tools
    assert len(context.discovered_tools) <= ENABLE_LIMIT
    # The surface is full, so enabling anything must rotate something out — never silently drop
    # the newly requested tool.
    assert payload["evicted"], payload
    assert set(context.discovered_tools) <= set(before) | set(payload["enabled"])
    assert set(payload["evicted"]) <= set(before)


def _finance_policy():
    path = (
        pathlib.Path(__file__).resolve().parents[3]
        / "artifacts"
        / "acceptance-127"
        / "live"
        / "finance_policy.py"
    )
    spec = importlib.util.spec_from_file_location("finance_policy_under_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    # A dataclass resolves its own module through sys.modules while it is being created.
    import sys as _sys

    _sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_cumulative_budget_check_can_actually_fail():
    policy = _finance_policy()
    from decimal import Decimal

    # $2.386458 already spent, a 10-minute L40S window: $0.18 fits in the $1.61 left.
    fits = policy.assess_directive(
        Decimal("8.28"), Decimal("1.09"), 600, Decimal("2.386458")
    )
    assert fits.ok is True
    assert fits.session_budget_usd == Decimal("1.613542")

    # A window that costs more than the remaining budget is refused, which the old
    # `min(cap, estimated) > cap` could never express.
    refused = policy.assess_directive(
        Decimal("8.28"), Decimal("2.19"), 3600, Decimal("3.90")
    )
    assert refused.ok is False
    assert "directive_budget" in refused.reasons

    # Spending the whole balance below the protected floor is refused independently.
    floor = policy.assess_directive(
        Decimal("5.10"), Decimal("1.09"), 600, Decimal("1.00")
    )
    assert floor.ok is False
    assert "protected_balance" in floor.reasons
