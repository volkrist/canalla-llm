"""The tool surface is scoped to the task, and the rest is one `find_tools` call away.

Measured on the 14 Dec 2026 live Windows task: a Notepad file task received 29 tools / 23 424
characters of JSON schema on every one of its 24 turns and used seven of them. The full registry is
84 tools / ~56 000 characters. Paying that on each turn is re-reading the same catalog instead of
doing the work.

These tests keep the two halves of the fix honest: the default surface is narrow, and a tool the
model actually asks for becomes callable without a restart.
"""

from __future__ import annotations

import asyncio
import json

from app.tools.orchestrator import ToolOrchestrator
from app.tools.registry import make_registry

NOTEPAD = (
    "Открой Блокнот. Создай в папке проекта файл notes.txt с текстом: Canalla wrote this line. "
    "Сохрани файл именно в эту папку. Затем прочитай файл с диска и подтверди, что содержимое "
    "совпадает."
)
FILE_ONLY = "Создай в папке проекта файл notes.txt с текстом hi"
CODING = "Исправь failing tests в этом проекте и запусти pytest"


class _Settings:
    workspace_roots: list[str] = []
    allow_push = False
    auto_commit = False


class _Workspace:
    test_via = "run_python"
    test_command = ["-m", "pytest", "-q"]
    root = ""


class _Context:
    def __init__(self, prompt: str, *, coding: bool = False, discovered: tuple = ()) -> None:
        self.user_prompt = prompt
        self.coding_task = coding
        self.mode = "off"
        self.computer_mode = "trusted"
        self.settings = _Settings()
        self.workspace = _Workspace()
        self.secrets = ()
        self.task_id = None
        self.discovered_tools = list(discovered)


def _surface(prompt: str, *, coding: bool = False, discovered: tuple = ()):
    registry = make_registry()
    definitions = ToolOrchestrator(registry, None).planner_definitions(
        _Context(prompt, coding=coding, discovered=discovered)
    )
    names = [definition.name for definition in definitions]
    chars = sum(
        len(
            json.dumps(
                {
                    "n": definition.name,
                    "d": definition.description,
                    "p": definition.input_schema,
                },
                ensure_ascii=False,
            )
        )
        for definition in definitions
    )
    return names, chars


def test_a_notepad_task_no_longer_receives_the_whole_catalog():
    names, chars = _surface(NOTEPAD)
    assert len(names) <= 20, names
    assert chars < 16_000, chars
    for unnecessary in ("git_diff", "git_status", "patch_file", "search_code", "agent_queue"):
        assert unnecessary not in names
    # The tools it actually used in the live run are still there.
    for required in ("window_inspect", "window_act", "write_file", "verify_result", "find_tools"):
        assert required in names


def test_a_plain_file_task_does_not_pay_for_the_gui_schemas():
    names, chars = _surface(FILE_ONLY)
    assert "window_act" not in names and "window_inspect" not in names
    assert chars < 12_000, chars


def test_a_coding_task_keeps_its_coding_surface():
    names, _chars = _surface(CODING, coding=True)
    for required in ("patch_file", "search_code", "git_diff", "run_python", "find_tools"):
        assert required in names


def test_a_discovered_tool_reaches_the_next_planner_surface():
    before, _ = _surface(FILE_ONLY)
    assert "git_log" not in before
    after, _ = _surface(FILE_ONLY, discovered=("git_log",))
    assert "git_log" in after


def test_find_tools_enables_real_tools_and_persists_them(tmp_path, client, auth):
    from app.database import SessionLocal
    from app.tools.discovery import FindToolsArgs, FindToolsProvider
    from app.tools.models import LocalTask

    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="discovery",
            status="EXECUTING",
            original_user_request=FILE_ONLY,
            facts={},
            verification={},
            checkpoint={},
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        task_id = task.id

    registry = make_registry()
    context = _Context(FILE_ONLY)
    context.task_id = task_id
    result = asyncio.run(
        FindToolsProvider(registry).execute(
            FindToolsArgs(query="git history and diff of a branch"), context
        )
    )

    payload = json.loads(result.text)
    enabled = payload["enabled"]
    assert "git_status" in enabled or "git_diff" in enabled or "git_log" in enabled
    assert set(enabled) <= set(context.discovered_tools)

    with SessionLocal() as db:
        row = db.get(LocalTask, task_id)
        assert set(row.facts["discovered_tools"]) == set(context.discovered_tools)


def test_an_identical_observation_is_not_resent_in_full():
    """`window_inspect` was called five times in the live Notepad run, each ~5 500 chars."""
    from types import SimpleNamespace

    context = SimpleNamespace(observation_digests={})
    call = {
        "name": "window_inspect",
        "arguments": json.dumps({"action": "list_windows", "purpose": "first look"}),
    }
    first = {"tool": "window_inspect", "result": {"windows": [{"handle": 1, "title": "x"}]}}
    assert ToolOrchestrator._collapse_unchanged_observation(context, call, first) is first

    repeat = {
        "name": "window_inspect",
        # A different `purpose` is the same call; it must not defeat the comparison.
        "arguments": json.dumps({"action": "list_windows", "purpose": "again"}),
    }
    collapsed = ToolOrchestrator._collapse_unchanged_observation(context, repeat, dict(first))
    assert collapsed.get("unchanged") is True
    assert len(json.dumps(collapsed)) < 400

    changed = {"tool": "window_inspect", "result": {"windows": [{"handle": 2, "title": "y"}]}}
    assert ToolOrchestrator._collapse_unchanged_observation(context, repeat, changed) is changed


def test_find_tools_says_so_when_nothing_matches():
    from app.tools.discovery import FindToolsArgs, FindToolsProvider

    registry = make_registry()
    context = _Context(FILE_ONLY)
    result = asyncio.run(
        FindToolsProvider(registry).execute(
            FindToolsArgs(query="zzzzz qqqqq xxxxx"), context
        )
    )
    assert result.errors == ["no_tool_match"]
    assert "Available tools:" in result.text
    assert context.discovered_tools == []
