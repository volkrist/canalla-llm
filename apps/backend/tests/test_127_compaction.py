"""Compaction keeps the task, not the transcript (1.2.7)."""

from __future__ import annotations

from types import SimpleNamespace

from app.database import SessionLocal
from app.tools.local import machine
from app.tools.local.compaction import content_chars, should_compact, summarise
from app.tools.models import LocalTask, TaskStep, ToolRun


def _seed(chat_id: str, user_id: str) -> str:
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="Long build",
            status=machine.EXECUTING,
            original_user_request="Build the ledger service and prove it with pytest.",
            workspace="C:/work/alpha",
            tool_budget=None,
            runtime_budget=None,
            file_change_budget=None,
            facts={
                "scope": {"primary_root": "C:/work/alpha", "roots": ["C:/work/alpha"]},
                "last_failures": "assert 1 == 2",
            },
            checkpoint={
                "changed_files": ["C:/work/alpha/ledger.py", "C:/work/alpha/test_ledger.py"],
                "commands": [{"tool": "run_python", "argv": ["-m", "pytest", "-q"]}],
                "test_results": [{"passed": False}],
            },
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        db.add(TaskStep(task_id=task.id, position=1, title="Inspect", status="COMPLETED"))
        db.add(TaskStep(task_id=task.id, position=2, title="Implement", status="RUNNING"))
        for index in range(3):
            db.add(
                ToolRun(
                    user_id=user_id,
                    chat_id=chat_id,
                    tool_name="write_file",
                    provider="local_device",
                    status="completed",
                    risk_level="NORMAL_CHANGE",
                    input_digest=f"digest{index:058d}",
                    task_id=task.id,
                )
            )
        db.commit()
        return task.id


def test_compaction_keeps_the_request_plan_and_completed_tools(client, auth):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    task_id = _seed(chat_id, user_id)

    planning = [{"role": "system", "content": "policy"}] + [
        {"role": "tool", "tool_call_id": f"c{index}", "content": "x" * 4000} for index in range(12)
    ]
    assert should_compact(planning[1:], window=1000)
    assert content_chars(planning) > 3000

    with SessionLocal() as db:
        context = SimpleNamespace(task_id=task_id, secrets=())
        compacted = summarise(db, context, messages=planning)

    assert compacted is not None
    assert compacted.after_chars < compacted.before_chars
    assert compacted.completed_tools == 3
    text = "\n".join(str(message.get("content") or "") for message in compacted.messages)
    assert "Build the ledger service" in text
    assert "[RUNNING] Implement" in text
    assert "C:/work/alpha/ledger.py" in text
    assert "digest0" in text, "a completed call must stay visible so it is not replayed"
    assert compacted.messages[0]["role"] == "system"
    assert sum(1 for message in compacted.messages if message["role"] == "system") == 1


def test_compaction_is_skipped_without_a_task(client, auth):
    headers = auth()
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    with SessionLocal() as db:
        context = SimpleNamespace(task_id="", secrets=())
        assert summarise(db, context, messages=[{"role": "system", "content": "p"}]) is None
    assert chat_id


def test_the_original_request_is_never_truncated(client, auth):
    """A compaction may shorten transcripts, never the owner's requirements."""
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    request = "\n".join(f"Требование номер {index}: сохранить это условие целиком." for index in range(400))
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="Long request",
            status=machine.EXECUTING,
            original_user_request=request,
            tool_budget=None,
            runtime_budget=None,
            file_change_budget=None,
            facts={},
            checkpoint={},
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        compacted = summarise(
            db,
            SimpleNamespace(task_id=task.id, secrets=()),
            messages=[{"role": "user", "content": "x" * 5000}],
            max_chars=6000,
        )
    assert compacted is not None
    assert compacted.request_preserved is True
    text = "\n".join(str(message.get("content") or "") for message in compacted.messages)
    assert request.strip().splitlines()[0] in text
    assert request.strip().splitlines()[-1] in text
    assert compacted.after_chars >= len(request)


def test_a_tool_result_without_its_assistant_is_dropped(client, auth):
    """Provider message order survives compaction: no orphan tool message."""
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    task_id = _seed(chat_id, user_id)
    planning = [
        {"role": "system", "content": "policy"},
        {"role": "assistant", "content": "call", "tool_calls": [{"id": "call-1"}]},
        {"role": "tool", "tool_call_id": "call-1", "content": "ok" * 3000},
        {"role": "tool", "tool_call_id": "orphan", "content": "orphan" * 3000},
    ]
    with SessionLocal() as db:
        compacted = summarise(
            db, SimpleNamespace(task_id=task_id, secrets=()), messages=planning, keep_tail=4
        )
    assert compacted is not None
    roles = [message["role"] for message in compacted.messages]
    assert roles[0] == "system"
    assert "tool" in roles
    first_tool = roles.index("tool")
    assert roles[first_tool - 1] == "assistant"
    assert all(
        message.get("tool_call_id") != "orphan"
        for message in compacted.messages
        if message.get("role") == "tool"
    )


def test_the_summary_reports_the_full_action_log_total(client, auth):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    task_id = _seed(chat_id, user_id)
    with SessionLocal() as db:
        compacted = summarise(
            db,
            SimpleNamespace(task_id=task_id, secrets=()),
            messages=[{"role": "user", "content": "x" * 9000}],
        )
    assert compacted is not None
    assert compacted.action_log_total == 3
    assert compacted.token_estimate == "chars/3"


def test_an_assistant_with_multiple_calls_keeps_only_complete_blocks(client, auth):
    """A partial multi-call block is malformed for the provider: drop it whole."""
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    task_id = _seed(chat_id, user_id)
    planning = [
        {"role": "system", "content": "policy"},
        {
            "role": "assistant",
            "content": "two calls",
            "tool_calls": [{"id": "call-1"}, {"id": "call-2"}],
        },
        {"role": "tool", "tool_call_id": "call-1", "content": "one"},
    ]
    with SessionLocal() as db:
        compacted = summarise(
            db, SimpleNamespace(task_id=task_id, secrets=()), messages=planning, keep_tail=3
        )
    assert compacted is not None
    roles = [message["role"] for message in compacted.messages]
    assert "assistant" not in roles
    assert "tool" not in roles


def test_a_complete_multi_call_block_is_kept(client, auth):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    task_id = _seed(chat_id, user_id)
    planning = [
        {"role": "system", "content": "policy"},
        {
            "role": "assistant",
            "content": "two calls",
            "tool_calls": [{"id": "call-1"}, {"id": "call-2"}],
        },
        {"role": "tool", "tool_call_id": "call-1", "content": "one"},
        {"role": "tool", "tool_call_id": "call-2", "content": "two"},
    ]
    with SessionLocal() as db:
        compacted = summarise(
            db, SimpleNamespace(task_id=task_id, secrets=()), messages=planning, keep_tail=4
        )
    assert compacted is not None
    assert [m["role"] for m in compacted.messages] == ["system", "user", "assistant", "tool", "tool"]


def test_no_fixed_cap_drops_a_requirement(client, auth):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    request = "\n".join(f"- Требование {index}" for index in range(120))
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="Many requirements",
            status=machine.EXECUTING,
            original_user_request=request,
            facts={},
            checkpoint={},
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        compacted = summarise(
            db, SimpleNamespace(task_id=task.id, secrets=()), messages=[{"role": "user", "content": "x"}]
        )
    assert compacted is not None
    text = "\n".join(str(message.get("content") or "") for message in compacted.messages)
    assert "Требование 119" in text
    assert "Требование 0" in text


def test_the_physical_window_is_respected(client, auth):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    task_id = _seed(chat_id, user_id)
    with SessionLocal() as db:
        compacted = summarise(
            db,
            SimpleNamespace(task_id=task_id, secrets=()),
            messages=[{"role": "system", "content": "p" * 1000}, {"role": "user", "content": "x" * 10}],
            window_tokens=1024,
            reserve_tokens=2048,
        )
    assert compacted is not None
    assert compacted.physical_window_tokens == 1024
    assert compacted.after_chars <= 1000 + 4046 + 1200


def test_a_request_larger_than_the_window_is_kept_and_flagged(client, auth):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    request = "x" * 20000
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="Huge request",
            status=machine.EXECUTING,
            original_user_request=request,
            facts={},
            checkpoint={},
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        compacted = summarise(
            db,
            SimpleNamespace(task_id=task.id, secrets=()),
            messages=[{"role": "user", "content": "y"}],
            window_tokens=1024,
            reserve_tokens=2048,
        )
    assert compacted is not None
    assert compacted.physical_overflow is True
    assert "physical_window_exceeded" in compacted.sections_truncated
    text = "\n".join(str(message.get("content") or "") for message in compacted.messages)
    assert request in text
