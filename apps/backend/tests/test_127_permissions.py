"""Saved permissions: scoped, revocable, and never a blanket yes.

The user story is exact: click allow once, optionally remember the choice for this workspace, and
then the same class of work runs without a dialog while a different workspace, a different tool, a
changed payload or an irreversible action still asks. Ghost approvals must not survive their TTL.
"""

from __future__ import annotations

import asyncio
import os
from datetime import timedelta
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, ConfigDict, Field

from app.database import SessionLocal
from app.models import now
from app.tools.confirmation import expire_stale, payload_digest
from app.tools.contracts import RiskLevel, ToolDefinition, ToolRegistry
from app.tools.executor import ExecutionContext, ToolExecutor
from app.tools.local import machine
from app.tools.local.task import LocalTaskController
from app.tools.models import LocalTask, ToolRun
from app.tools.permissions import (
    active_rule,
    consume_for_task,
    grant_for_task,
    normalize_workspace,
    remember,
    revoke,
    revoke_all,
    rule_allows,
    scope_host,
    task_workspace,
)
from app.tools.policy import ToolLimits
from tests.test_tools_core import FakeProvider, public_dns

WORKSPACE = os.path.normcase(os.path.normpath("C:/work/alpha"))
OTHER_WORKSPACE = os.path.normcase(os.path.normpath("C:/work/beta"))


class SensitiveArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(default="notes.txt")


def sensitive_definition(risk=RiskLevel.SENSITIVE):
    return ToolDefinition(
        "test_sensitive",
        "Sensitive action",
        SensitiveArgs,
        "external_purchase",
        risk,
        "free",
        10,
        "fake",
    )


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
            title="permission task",
            status=machine.EXECUTING,
            original_user_request="write a file",
            facts={"scope": {"primary_root": "C:/work/alpha"}},
            tool_budget=40,
            file_change_budget=20,
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        context.task_id = task.id
    return headers, context, client, user_id


# --------------------------------------------------------------------------- rule semantics


def test_a_saved_rule_survives_a_new_session(scope):
    """The rule is a row, not process memory: a backend restart must not re-ask."""
    _, context, _, user_id = scope
    with SessionLocal() as db:
        remember(
            db,
            user_id=user_id,
            workspace=WORKSPACE,
            tool_name="write_file",
            capability="local_fs",
            constraints={},
        )
        db.commit()
    # Simulate the restart: a new session, no identity map, and the row read fresh.
    with SessionLocal() as db:
        db.expire_all()
        rule = active_rule(db, user_id=user_id, workspace=WORKSPACE, tool_name="write_file")
        assert rule is not None and rule.tool_name == "write_file"
        definition = ToolDefinition(
            "write_file",
            "write",
            SensitiveArgs,
            "local_fs",
            RiskLevel.NORMAL_CHANGE,
            "free",
            10,
            "fake",
        )
        assert rule_allows(rule, definition, WORKSPACE)


def test_revoking_a_rule_is_visible_after_a_reload(scope):
    _, context, _, user_id = scope
    with SessionLocal() as db:
        rule = remember(
            db,
            user_id=user_id,
            workspace=WORKSPACE,
            tool_name="write_file",
            capability="local_fs",
            constraints={},
        )
        db.commit()
        revoke(db, user_id=user_id, rule_id=rule.id)
        db.commit()
    with SessionLocal() as db:
        db.expire_all()
        assert active_rule(db, user_id=user_id, workspace=WORKSPACE, tool_name="write_file") is None


def test_access_modes_are_three_different_scopes():
    """workspace, selected and all_user_files are not synonyms, and none bypasses risk."""
    from app.tools.policy import inside_trusted_scope

    class Args(BaseModel):
        model_config = ConfigDict(extra="forbid")
        path: str

    definition = ToolDefinition(
        "test_file", "file", Args, "local_fs", RiskLevel.NORMAL_CHANGE, "free", 10, "fake"
    )
    outside = "C:/Users/someone/Documents/report.txt"
    selected_path = "C:/Users/someone/Projects/alpha"
    args = SimpleNamespace(path=outside)
    assert inside_trusted_scope(definition, args, [WORKSPACE], "workspace") is False
    assert (
        inside_trusted_scope(definition, args, [WORKSPACE], "selected", [selected_path]) is False
    )
    inside_selected = SimpleNamespace(path=selected_path + "/notes.txt")
    assert (
        inside_trusted_scope(definition, inside_selected, [WORKSPACE], "selected", [selected_path])
        is True
    )
    assert inside_trusted_scope(definition, args, [WORKSPACE], "all_user_files") is True
    # A SENSITIVE action is outside every trusted scope, including the widest one.
    sensitive = ToolDefinition(
        "test_delete", "delete", Args, "local_fs", RiskLevel.SENSITIVE, "free", 10, "fake"
    )
    assert inside_trusted_scope(sensitive, args, [WORKSPACE], "all_user_files") is False


def test_a_rule_is_bound_to_one_workspace_one_tool(scope):
    _headers, context, _client, user_id = scope
    with SessionLocal() as db:
        rule = remember(
            db,
            user_id=user_id,
            workspace=WORKSPACE,
            tool_name="test_sensitive",
            capability="external_purchase",
        )
        assert rule_allows(rule, sensitive_definition(), WORKSPACE)
        assert not rule_allows(rule, sensitive_definition(), OTHER_WORKSPACE), "no cross-workspace reach"
        assert not rule_allows(rule, sensitive_definition(risk=RiskLevel.CRITICAL), WORKSPACE)
        other = ToolDefinition(
            "test_other", "other", SensitiveArgs, "external_purchase", RiskLevel.SENSITIVE, "free", 10, "fake"
        )
        assert not rule_allows(rule, other, WORKSPACE)


def test_a_revoked_rule_stops_immediately(scope):
    _headers, _context, _client, user_id = scope
    with SessionLocal() as db:
        rule = remember(db, user_id=user_id, workspace=WORKSPACE, tool_name="test_sensitive")
        assert revoke(db, user_id=user_id, rule_id=rule.id) is True
        assert active_rule(db, user_id=user_id, workspace=WORKSPACE, tool_name="test_sensitive") is None
        assert revoke_all(db, user_id=user_id) == 0
        db.refresh(rule)
        assert rule.revoked_at is not None


def test_remember_refreshes_the_same_rule_instead_of_piling_up(scope):
    _headers, _context, _client, user_id = scope
    with SessionLocal() as db:
        first = remember(db, user_id=user_id, workspace=WORKSPACE, tool_name="test_sensitive")
        second = remember(db, user_id=user_id, workspace=WORKSPACE, tool_name="test_sensitive")
        assert first.id == second.id


def test_a_saved_rule_skips_the_dialog_and_runs_once(scope):
    headers, context, client, user_id = scope
    with SessionLocal() as db:
        remember(db, user_id=user_id, workspace=WORKSPACE, tool_name="test_sensitive")
        LocalTaskController().checkpoint(db, context, machine.EXECUTING)
        LocalTaskController().checkpoint(db, context, machine.WAITING_CONFIRMATION)

    from app.tools.permissions import workspace_of

    with SessionLocal() as db:
        ws = workspace_of(context)
        found = active_rule(db, user_id=user_id, workspace=ws, tool_name="test_sensitive")
        print("DEBUG ws", repr(ws), "expected", repr(WORKSPACE), "rule", found and found.id)
        assert ws == WORKSPACE
        assert found is not None

    provider, registry = FakeProvider(), ToolRegistry()
    registry.register(sensitive_definition(), provider)
    seen: list[str] = []

    async def no_dialog(event, value):
        if value.get("status") == "waiting_confirmation":
            seen.append(value["id"])

    context.emit = no_dialog
    result = asyncio.run(ToolExecutor(registry).execute("test_sensitive", {"path": "notes.txt"}, context))
    assert provider.called == 1
    assert not seen, "a saved rule must not open a dialog"
    assert result.sources

    with SessionLocal() as db:
        rule = active_rule(db, user_id=user_id, workspace=WORKSPACE, tool_name="test_sensitive")
        assert rule is not None and rule.uses == 1


def test_the_same_tool_in_another_workspace_still_asks(scope):
    _headers, context, _client, user_id = scope
    with SessionLocal() as db:
        remember(db, user_id=user_id, workspace=WORKSPACE, tool_name="test_sensitive")
    context.task_scope = SimpleNamespace(primary_root="C:/work/beta")

    provider, registry = FakeProvider(), ToolRegistry()
    registry.register(sensitive_definition(), provider)
    asked: list[str] = []

    async def answer(event, value):
        if value.get("status") == "waiting_confirmation":
            asked.append(value["id"])

    context.emit = answer
    with pytest.raises(Exception):
        # No route approves it, so the bounded confirmation wait is what stops the call; the
        # important assertion is that it asked at all.
        asyncio.run(ToolExecutor(registry).execute("test_sensitive", {"path": "notes.txt"}, context))
    assert asked, "another workspace must not inherit the rule"
    assert provider.called == 0


# --------------------------------------------------------------------------- persistent approval


def test_confirm_with_remember_creates_a_workspace_rule_and_lists_it(scope):
    headers, context, client, user_id = scope
    provider, registry = FakeProvider(), ToolRegistry()
    registry.register(sensitive_definition(), provider)

    async def approve_and_remember(event, value):
        if value.get("status") != "waiting_confirmation":
            return
        response = client.post(
            f"/tools/runs/{value['id']}/confirm",
            headers=headers,
            json={"allow": True, "remember": True},
        )
        assert response.status_code == 200
        assert response.json()["remembered"], "the rule id must come back"

    context.emit = approve_and_remember
    asyncio.run(ToolExecutor(registry).execute("test_sensitive", {"path": "notes.txt"}, context))
    assert provider.called == 1

    listed = client.get("/tools/permissions", headers=headers).json()
    assert len(listed) == 1
    assert listed[0]["tool_name"] == "test_sensitive"
    assert listed[0]["workspace"] == WORKSPACE
    assert listed[0]["revoked"] is False

    assert client.delete(f"/tools/permissions/{listed[0]['id']}", headers=headers).status_code == 200
    after = client.get("/tools/permissions", headers=headers).json()
    assert after[0]["revoked"] is True
    assert client.delete("/tools/permissions", headers=headers).json()["revoked"] == 0


def test_a_run_without_a_task_never_saves_a_rule(scope):
    headers, context, client, _user = scope
    context.task_scope = None
    context.task_id = None
    provider, registry = FakeProvider(), ToolRegistry()
    registry.register(sensitive_definition(), provider)

    async def approve(event, value):
        if value.get("status") == "waiting_confirmation":
            body = client.post(
                f"/tools/runs/{value['id']}/confirm",
                headers=headers,
                json={"allow": True, "remember": True},
            ).json()
            assert body["remembered"] is None

    context.emit = approve
    asyncio.run(ToolExecutor(registry).execute("test_sensitive", {"path": "notes.txt"}, context))
    assert client.get("/tools/permissions", headers=headers).json() == []


def test_stale_pending_approvals_are_expired_and_released(scope):
    headers, context, client, user_id = scope
    with SessionLocal() as db:
        stale = ToolRun(
            user_id=user_id,
            chat_id=context.chat_id,
            tool_name="test_sensitive",
            provider="fake",
            risk_level="SENSITIVE",
            status="waiting_confirmation",
            input_summary={},
            input_digest=payload_digest("test_sensitive", {"path": "x"}),
            result_metadata={},
            task_id=context.task_id,
        )
        db.add(stale)
        db.commit()
        stale.started_at = now() - timedelta(minutes=15)
        db.commit()
        stale_id = stale.id

    client.get("/tools/runs", headers=headers)
    with SessionLocal() as db:
        row = db.get(ToolRun, stale_id)
        assert row.status == "stopped"
        assert row.error_code == "confirmation_expired"


def test_expire_stale_never_touches_an_approved_row(scope):
    _headers, context, _client, user_id = scope
    with SessionLocal() as db:
        approved = ToolRun(
            user_id=user_id,
            chat_id=context.chat_id,
            tool_name="test_sensitive",
            provider="fake",
            risk_level="SENSITIVE",
            status="approved",
            input_summary={},
            input_digest=payload_digest("test_sensitive", {"path": "x"}),
            result_metadata={},
        )
        db.add(approved)
        db.commit()
        approved.started_at = now() - timedelta(minutes=60)
        db.commit()
        approved_id = approved.id

    with SessionLocal() as db:
        assert expire_stale(db, user_id=user_id) == []
        assert db.get(ToolRun, approved_id).status == "approved"


# --------------------------------------------------------------------------- ephemeral grant


def test_an_ephemeral_grant_is_used_exactly_once(scope):
    _headers, context, _client, user_id = scope
    digest = payload_digest("test_sensitive", {"path": "notes.txt"})
    with SessionLocal() as db:
        task = db.get(LocalTask, context.task_id)
        grant_for_task(db, task, tool_name="test_sensitive", digest_value=digest)
        assert consume_for_task(db, task, tool_name="test_sensitive", digest_value=digest) is True
        assert consume_for_task(db, task, tool_name="test_sensitive", digest_value=digest) is False
        grant_for_task(db, task, tool_name="test_sensitive", digest_value=digest)
        assert consume_for_task(db, task, tool_name="test_sensitive", digest_value="changed") is False


def test_an_expired_grant_is_not_honoured(scope):
    _headers, context, _client, user_id = scope
    digest = payload_digest("test_sensitive", {"path": "notes.txt"})
    with SessionLocal() as db:
        task = db.get(LocalTask, context.task_id)
        grant_for_task(db, task, tool_name="test_sensitive", digest_value=digest)
        facts = dict(task.facts or {})
        facts["approved_tools"] = [
            {"key": f"test_sensitive:{digest}", "expires_at": (now() - timedelta(minutes=1)).isoformat()}
        ]
        task.facts = facts
        db.commit()
        assert consume_for_task(db, task, tool_name="test_sensitive", digest_value=digest) is False


def test_the_task_workspace_is_read_from_its_own_scope():
    task = SimpleNamespace(facts={"scope": {"primary_root": "C:/work/alpha"}})
    assert task_workspace(task) == WORKSPACE
    assert task_workspace(SimpleNamespace(facts={})) == ""
    assert normalize_workspace("C:/work/alpha/") == WORKSPACE


# --------------------------------------------------------------------------- parked task resume


def test_a_parked_task_is_resumed_after_the_click(scope):
    from app.tools.routes import resume_if_unconsumed

    _headers, context, _client, user_id = scope
    digest = payload_digest("test_sensitive", {"path": "notes.txt"})
    with SessionLocal() as db:
        task = db.get(LocalTask, context.task_id)
        machine.transition(task, machine.WAITING_CONFIRMATION)
        row = ToolRun(
            user_id=user_id,
            chat_id=context.chat_id,
            tool_name="test_sensitive",
            provider="fake",
            risk_level="SENSITIVE",
            status="approved",
            confirmed_at=now(),
            input_summary={},
            input_digest=digest,
            result_metadata={},
            task_id=task.id,
        )
        db.add(row)
        db.commit()
        task_id, run_id = task.id, row.id

    resume_if_unconsumed(run_id, user_id)

    with SessionLocal() as db:
        task = db.get(LocalTask, task_id)
        row = db.get(ToolRun, run_id)
        assert task.status == machine.READY
        assert (task.facts or {}).get("auto_continue") is True
        assert row.status == "consumed"
        assert (row.result_metadata or {}).get("consumed_by") == "task_resume"
        assert consume_for_task(db, task, tool_name="test_sensitive", digest_value=digest) is True


def test_the_resume_leaves_a_live_task_alone(scope):
    from app.tools.routes import resume_if_unconsumed

    _headers, context, _client, user_id = scope
    digest = payload_digest("test_sensitive", {"path": "notes.txt"})
    with SessionLocal() as db:
        task = db.get(LocalTask, context.task_id)  # EXECUTING: a live turn owns it
        row = ToolRun(
            user_id=user_id,
            chat_id=context.chat_id,
            tool_name="test_sensitive",
            provider="fake",
            risk_level="SENSITIVE",
            status="approved",
            input_summary={},
            input_digest=digest,
            result_metadata={},
            task_id=task.id,
        )
        db.add(row)
        db.commit()
        task_id, run_id = task.id, row.id

    resume_if_unconsumed(run_id, user_id)

    with SessionLocal() as db:
        assert db.get(LocalTask, task_id).status == machine.EXECUTING
        assert db.get(ToolRun, run_id).status == "approved"


# --------------------------------------------------------------------------- GPU auto-start


def test_auto_start_skips_the_click_inside_the_users_own_settings(client, auth, database, monkeypatch):
    from decimal import Decimal

    from app.compute.controller import RunPodController, control_row
    from app.compute.schemas import ComputePreferences, GpuOption
    from app.config import get_settings

    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    controller = RunPodController(get_settings())
    controller.save_preferences(
        user_id,
        ComputePreferences(
            max_hourly_price=Decimal("2.19"),
            session_budget=Decimal("6.00"),
            auto_start=True,
        ),
    )

    option = GpuOption(
        id="NVIDIA A100 80GB PCIe",
        name="A100 PCIe",
        vram_gb=48,
        hourly_rate=Decimal("2.09"),
        availability="HIGH",
        compatible=True,
        selectable=True,
    )

    async def fake_search(*_args, **_kwargs):
        return {"quote_id": "00000000-0000-0000-0000-000000000001", "options": [option], "error_code": None}

    async def no_pods(*_args, **_kwargs):
        return []

    async def fake_start(*_args, **_kwargs):
        return None

    monkeypatch.setattr("app.compute.runpod_api.RunPodAPI.configured", property(lambda self: True))
    monkeypatch.setattr(controller, "_search", fake_search)
    monkeypatch.setattr(controller.api, "list_pods", no_pods)
    monkeypatch.setattr(controller, "_start_compute_locked", fake_start)

    from app.models import User as UserRow

    with SessionLocal() as db:
        user = db.get(UserRow, user_id)
    result = asyncio.run(controller.ensure_on_demand(user, chat_id="chat-auto"))
    assert result.get("kind") != "waiting_confirmation"
    with SessionLocal() as db:
        control = control_row(db)
        assert control.last_confirmed_at is not None
        assert abs(float(control.last_confirmed_hourly) - 2.09) < 1e-9
        assert (
            db.scalar(__import__("sqlalchemy").select(ToolRun).where(ToolRun.tool_name == "compute.start"))
            is None
        )


def test_a_rule_saved_for_one_site_does_not_cover_another(scope):
    """The significant parameter of an external action is the host it targets."""
    _headers, _context, _client, user_id = scope
    with SessionLocal() as db:
        rule = remember(
            db,
            user_id=user_id,
            workspace=WORKSPACE,
            tool_name="test_sensitive",
            constraints={"host": "example.com"},
        )
        assert rule_allows(
            rule,
            sensitive_definition(),
            WORKSPACE,
            payload={"url": "https://example.com/checkout"},
        )
        assert not rule_allows(
            rule,
            sensitive_definition(),
            WORKSPACE,
            payload={"url": "https://other.example/checkout"},
        ), "a rule for one site must not approve another"
        # A later call that names no host keeps the tool-and-workspace scope.
        assert rule_allows(rule, sensitive_definition(), WORKSPACE, payload={"session_id": "s1"})


def test_the_host_is_read_from_a_preview_or_a_url_list():
    assert scope_host({"url": "https://Example.COM/a?b=1"}) == "example.com"
    assert scope_host({"urls": ["https://a.test/x", "https://b.test/y"]}) == "a.test"
    assert scope_host({"site": "example.com"}) == "example.com"
    assert scope_host({"session_id": "s1"}) == ""


# --------------------------------------------------------------------------- autonomy mode


def _set_tools_preferences(user_id: str, **values) -> None:
    from app.tools.models import ToolPreferences

    with SessionLocal() as db:
        row = db.get(ToolPreferences, user_id)
        if row is None:
            row = ToolPreferences(user_id=user_id, values={})
            db.add(row)
        payload = dict(row.values or {})
        payload.update(values)
        row.values = payload
        db.commit()


def test_ask_mode_keeps_the_rule_but_never_applies_it(scope):
    """«Спрашивать каждый раз» is an immediate, reversible revocation of the rules."""
    _headers, context, _client, user_id = scope
    with SessionLocal() as db:
        remember(db, user_id=user_id, workspace=WORKSPACE, tool_name="test_sensitive")
    _set_tools_preferences(user_id, autonomy_mode="ask")

    provider, registry = FakeProvider(), ToolRegistry()
    registry.register(sensitive_definition(), provider)
    asked: list[str] = []

    async def answer(event, value):
        if value.get("status") == "waiting_confirmation":
            asked.append(value["id"])

    context.emit = answer
    with pytest.raises(Exception):
        asyncio.run(ToolExecutor(registry).execute("test_sensitive", {"path": "notes.txt"}, context))
    assert asked, "ask mode must still ask even though a rule exists"
    assert provider.called == 0
    with SessionLocal() as db:
        # The rule is kept on record, so switching back restores it without re-approving.
        assert active_rule(db, user_id=user_id, workspace=WORKSPACE, tool_name="test_sensitive") is not None


def test_switching_back_to_remember_applies_the_kept_rule(client, auth, scope):
    _headers, context, client, user_id = scope
    with SessionLocal() as db:
        remember(db, user_id=user_id, workspace=WORKSPACE, tool_name="test_sensitive")
    _set_tools_preferences(user_id, autonomy_mode="ask")

    body = client.get("/tools/preferences", headers=_headers).json()
    body["autonomy_mode"] = "remember"
    saved = client.put("/tools/preferences", headers=_headers, json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["autonomy_mode"] == "remember"

    provider, registry = FakeProvider(), ToolRegistry()
    registry.register(sensitive_definition(), provider)
    seen: list[str] = []

    async def no_dialog(event, value):
        if value.get("status") == "waiting_confirmation":
            seen.append(value["id"])

    context.emit = no_dialog
    asyncio.run(ToolExecutor(registry).execute("test_sensitive", {"path": "notes.txt"}, context))
    assert provider.called == 1
    assert not seen
