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
        {"role": "tool", "tool_call_id": f"c{index}", "content": "x" * 4000}
        for index in range(12)
    ]
    assert should_compact(planning[1:], window=1000)
    assert content_chars(planning) > 3000

    with SessionLocal() as db:
        context = SimpleNamespace(task_id=task_id, secrets=())
        compacted = summarise(db, context, messages=planning)

    assert compacted is not None
    assert compacted.after_chars < compacted.before_chars
    assert compacted.completed_tools == 3
    text = "\n".join(
        str(message.get("content") or "") for message in compacted.messages
    )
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
