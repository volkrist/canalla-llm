"""No fixed task limits, category-scoped permissions, and typed path errors (1.2.7).

These are the three user-facing defects this slice fixes:

* a task used to stop at 40 calls / 20 files / 30 minutes and call it a budget;
* a saved permission covered one exact tool, so every `run_process` asked again;
* every path refusal was the same sentence, so neither the model nor the user could tell a
  relative path from a Windows denial.
"""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.database import SessionLocal
from app.tools.contracts import RiskLevel, ToolDefinition, ToolError, ToolRegistry
from app.tools.executor import ExecutionContext, ToolExecutor
from app.tools.local import machine
from app.tools.local.paths import assert_local_path
from app.tools.models import LocalTask
from app.tools.permissions import (
    category_of_name,
    category_rule_allows,
    remember,
)
from app.tools.policy import ToolLimits, WebSettings, inside_trusted_scope
from tests.test_tools_core import FakeProvider, public_dns

WORKSPACE = os.path.normcase(os.path.normpath("C:/work/alpha"))
OTHER_WORKSPACE = os.path.normcase(os.path.normpath("C:/work/beta"))


class ProcessArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    argv: list[str] = Field(default_factory=list)
    cwd: str = ""


def command_definition():
    return ToolDefinition(
        "run_process",
        "Run a command",
        ProcessArgs,
        "local_process",
        RiskLevel.NORMAL_CHANGE,
        "free",
        10,
        "fake",
    )


def python_definition():
    return ToolDefinition(
        "run_python",
        "Run Python",
        ProcessArgs,
        "local_process",
        RiskLevel.NORMAL_CHANGE,
        "free",
        10,
        "fake",
    )


def write_definition(risk=RiskLevel.NORMAL_CHANGE):
    class WriteArgs(BaseModel):
        model_config = ConfigDict(extra="forbid")
        path: str = "notes.txt"

    return ToolDefinition(
        "write_file",
        "Write a file",
        WriteArgs,
        "local_fs",
        risk,
        "free",
        10,
        "fake",
    )


# --------------------------------------------------------------------------- task limits


def test_an_unset_limit_is_none_and_zero_is_refused():
    settings = WebSettings(
        task_max_tools=None,
        task_max_files=None,
        task_max_seconds=None,
        task_max_plan_revisions=None,
    )
    assert settings.task_max_tools is None
    assert settings.task_max_files is None
    assert settings.task_max_seconds is None
    assert settings.task_max_plan_revisions is None
    for field in ("task_max_tools", "task_max_files", "task_max_seconds"):
        with pytest.raises(ValidationError):
            WebSettings(**{field: 0})


def test_preferences_keep_unlimited_and_selected_paths(client, auth):
    headers = auth()
    before = client.get("/tools/preferences", headers=headers).json()
    body = {
        **before,
        "task_max_tools": None,
        "task_max_files": None,
        "task_max_seconds": None,
        "task_max_plan_revisions": None,
        "access_mode": "selected",
        "allowed_paths": ["C:/work/other"],
    }
    saved = client.put("/tools/preferences", headers=headers, json=body).json()
    assert saved["task_max_tools"] is None
    assert saved["task_max_seconds"] is None
    assert saved["access_mode"] == "selected"
    assert saved["allowed_paths"] == ["C:/work/other"]
    # A default install is still the workspace-only mode.
    fresh = {**before, "access_mode": "workspace", "allowed_paths": []}
    assert client.put("/tools/preferences", headers=headers, json=fresh).json()["access_mode"] == "workspace"


# --------------------------------------------------------------------------- categories


def test_category_of_run_rows_is_what_the_dialog_offers():
    assert category_of_name("write_file", "local_fs", "NORMAL_CHANGE") == "write"
    assert category_of_name("read_file", "local_fs", "READ") == "read"
    assert category_of_name("run_python") == "python"
    assert category_of_name("run_process") == "command"
    assert category_of_name("git_status") == "git"
    assert category_of_name("install_package") == "install"
    assert category_of_name("browser_read") == "browser"
    assert category_of_name("web_fetch") == "network"
    assert category_of_name("write_registry") == "other"


def test_a_category_rule_covers_commands_in_scope_only():
    with SessionLocal() as db:
        user = _user(db)
        rule = remember(
            db,
            user_id=user,
            workspace=WORKSPACE,
            tool_name="*",
            capability="command",
            kind="category",
        )
        definition = command_definition()
        assert category_rule_allows(rule, definition, WORKSPACE, {"cwd": "C:/work/alpha/sub"})
        assert category_rule_allows(rule, definition, WORKSPACE, {})
        # A different workspace, a cwd outside it, an irreversible action, or another category.
        assert not category_rule_allows(rule, definition, OTHER_WORKSPACE, {})
        assert not category_rule_allows(rule, definition, WORKSPACE, {"cwd": "C:/Windows"})
        assert not category_rule_allows(rule, write_definition(), WORKSPACE, {})
        assert not category_rule_allows(rule, write_definition(RiskLevel.SENSITIVE), WORKSPACE, {})
        assert not category_rule_allows(rule, python_definition(), WORKSPACE, {})


def test_an_install_category_covers_installs_but_not_uninstalls_or_deletes():
    """The owner's "trusted tools" category must stop asking per package, nothing broader."""

    class Empty(BaseModel):
        model_config = ConfigDict(extra="forbid")

    def definition(name, capability, risk):
        return ToolDefinition(name, name, Empty, capability, risk, "free", 10, "fake")

    with SessionLocal() as db:
        user = _user(db)
        install_rule = remember(
            db,
            user_id=user,
            workspace=WORKSPACE,
            tool_name="*",
            capability="install",
            kind="category",
        )
        assert category_rule_allows(
            install_rule, definition("install_software", "local_install", RiskLevel.SENSITIVE), WORKSPACE, {}
        )
        assert not category_rule_allows(
            install_rule, definition("uninstall_software", "local_install", RiskLevel.SENSITIVE), WORKSPACE, {}
        )
        assert not category_rule_allows(
            install_rule, definition("install_software", "local_install", RiskLevel.CRITICAL), WORKSPACE, {}
        )

        write_rule = remember(
            db,
            user_id=user,
            workspace=WORKSPACE,
            tool_name="*",
            capability="write",
            kind="category",
        )
        assert not category_rule_allows(
            write_rule, definition("delete_file", "local_fs", RiskLevel.SENSITIVE), WORKSPACE, {}
        )


def test_the_confirm_route_can_remember_a_category(scope):
    headers, context, client, _user = scope
    provider, registry = FakeProvider(), ToolRegistry()
    registry.register(command_definition(), provider)

    async def approve_category(event, value):
        if value.get("status") != "waiting_confirmation":
            return
        response = client.post(
            f"/tools/runs/{value['id']}/confirm",
            headers=headers,
            json={"allow": True, "remember_category": True},
        )
        assert response.status_code == 200
        assert response.json()["remembered_category"] == "command"

    context.emit = approve_category
    context.computer_mode = "ask"
    asyncio.run(
        ToolExecutor(registry).execute(
            "run_process", {"argv": ["pytest", "-q"], "cwd": "C:/work/alpha"}, context
        )
    )
    assert provider.called == 1
    listed = client.get("/tools/permissions", headers=headers).json()
    assert len(listed) == 1
    assert listed[0]["kind"] == "category"
    assert listed[0]["capability"] == "command"
    assert listed[0]["tool_name"] == "*"
    assert listed[0]["workspace"] == WORKSPACE


# --------------------------------------------------------------------------- access modes


class PathArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = "C:/work/alpha/notes.txt"


def test_access_modes_widen_file_scope_only_when_the_owner_says_so():
    definition = ToolDefinition(
        "write_file",
        "Write",
        PathArgs,
        "local_fs",
        RiskLevel.NORMAL_CHANGE,
        "free",
        10,
        "fake",
    )
    outside = PathArgs(path="C:/elsewhere/notes.txt")
    roots = ["C:/work/alpha"]
    assert not inside_trusted_scope(definition, outside, roots)
    assert not inside_trusted_scope(definition, outside, roots, "selected", ["C:/other"])
    assert inside_trusted_scope(definition, outside, roots, "all_user_files", ())
    assert inside_trusted_scope(definition, outside, roots, "selected", ["C:/elsewhere"])
    # A secret file is refused by the path guard before any of this matters, and a SENSITIVE
    # action never becomes ordinary just because the whole profile was allowed.
    sensitive = ToolDefinition(
        "delete_file",
        "Delete",
        PathArgs,
        "local_fs",
        RiskLevel.SENSITIVE,
        "free",
        10,
        "fake",
    )
    assert not inside_trusted_scope(sensitive, outside, roots, "all_user_files", ())


# --------------------------------------------------------------------------- paths


def test_every_path_refusal_names_its_cause():
    cases = [
        ("", "path_invalid"),
        ("notes.txt", "path_not_absolute"),
        ("C:/work/alpha/../beta", "path_parent_traversal"),
        ("\\\\server\\share\\file.txt", "path_unc"),
    ]
    for value, code in cases:
        with pytest.raises(ToolError) as caught:
            assert_local_path(value)
        assert caught.value.code == code
    assert assert_local_path("C:/work/alpha/notes.txt").endswith("notes.txt")


# --------------------------------------------------------------------------- fixtures


def _user(db):
    from app.models import User

    user = db.query(User).first()
    if user is None:
        user = User(email="unlimited@example.com", password_hash="x")
        db.add(user)
        db.commit()
        db.refresh(user)
    return user.id


@pytest.fixture
def scope(client, auth):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]

    async def emit(event, value):
        del event, value

    context = ExecutionContext(user_id, chat_id, None, ToolLimits(), emit, resolver=public_dns)
    context.task_scope = SimpleNamespace(primary_root="C:/work/alpha")
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="unlimited permission task",
            status=machine.EXECUTING,
            original_user_request="run the tests",
            facts={"scope": {"primary_root": "C:/work/alpha"}},
            tool_budget=None,
            file_change_budget=None,
            runtime_budget=None,
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        context.task_id = task.id
    return headers, context, client, user_id
