"""Canalla 1.2.17. Regression specifications. Run outside tree with -p tests.conftest."""
import asyncio
import socket
from types import SimpleNamespace

import pytest

from app.agent.research import slots_for
from app.agent.verifier import Verifier
from app.database import SessionLocal
from app.tools.agent_tools import VerifyProvider
from app.tools.discovery import FindToolsArgs, FindToolsProvider
from app.tools.local import goal_contract as gc
from app.tools.registry import make_registry
from tests.test_127_verify_cache import _context, _run, _task


@pytest.fixture
def verification(client, auth, tmp_path):
    headers = auth("canalla-audit@example.com")
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    with SessionLocal() as db:
        task_id = _task(db, user_id, chat_id, tmp_path).id
    return VerifyProvider(), _context(task_id, tmp_path)


def test_closed_port_cannot_reuse_pass(verification):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        checks = [{"kind": "port_open", "target": f"127.0.0.1:{sock.getsockname()[1]}"}]
        assert _run(*verification, checks).metadata["ok"]
    assert not Verifier().run(checks).ok
    assert not _run(*verification, checks).metadata["ok"]


def test_refusal_survives_cache_hit(verification, tmp_path):
    output = tmp_path / "report.txt"
    output.write_text("ok")
    inside = {"kind": "file_exists", "target": str(output)}
    outside = {"kind": "file_exists", "target": str(tmp_path.parent / "outside.txt")}
    assert _run(*verification, [inside]).metadata["ok"]
    result = _run(*verification, [inside, outside])
    assert not result.metadata["ok"]
    assert result.metadata.get("refused_detail")


@pytest.mark.parametrize("name", ["tests/test_local.py", "src/cart.test.ts", "apps/api/tests/test_sum.py", "tests/ui.spec.ts"])
def test_unchanged_means_all_project_tests(tmp_path, name):
    root = str(tmp_path)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_control.py").write_text("original")
    changed = tmp_path / name
    changed.parent.mkdir(parents=True, exist_ok=True)
    changed.write_text("original")
    contract = gc.seed("Не меняй тесты", root)
    facts = {"baseline_test_hashes": gc.test_baseline(root)}
    assert not gc.unmet(contract, root, facts)
    changed.write_text("modified")
    assert any("contract_tests_changed" in s for s in gc.unmet(contract, root, facts))


@pytest.mark.parametrize("prompt,expected", [
    ("tests must change", False), ("tests must not change", True),
    ("Do not edit tests", True), ("Не трогай тесты", True),
    ("Оставь тесты без изменений", True),
])
def test_intent_polarity(prompt, expected, tmp_path):
    constraints = gc.seed(prompt, str(tmp_path))["constraints"]
    assert any(c.get("check", {}).get("kind") == "tests_unchanged" for c in constraints) == expected


@pytest.mark.parametrize("query,tool", [
    ("проверить состояние репозитория", "git_status"), ("установить библиотеку", "install_dependency"),
    ("открыть браузер", "web_browser"), ("найти программу", "which_program"),
    ("изучить документацию", "deep_research"), ("git status", "git_status"),
])
def test_discovery_top_three(query, tool):
    context = SimpleNamespace(task_id=None, discovered_tools=[])
    provider = FindToolsProvider(make_registry())
    result = asyncio.run(provider.execute(FindToolsArgs(query=query), context))
    assert tool in result.metadata.get("enabled", [])[:3]


def test_explicit_research_questions_survive():
    required = ["encoding", "error handling"]
    assert slots_for("How does Path.read_text handle encoding errors?", required) == required


def test_recovery_survives_restart_between_claim_and_dispatch(verification):
    from app.tools.executor import reconcile_tools
    from app.tools.local.continue_task import claim_pending
    from app.tools.models import LocalTask

    _, context = verification
    reconcile_tools()
    with SessionLocal() as db:
        assert context.task_id in claim_pending(db)
    # The worker disappears after the transaction, before dispatch. Startup must find the work.
    reconcile_tools()
    with SessionLocal() as db:
        row = db.get(LocalTask, context.task_id)
        assert row.status == "READY", row.status
        assert row.facts.get("auto_continue")
