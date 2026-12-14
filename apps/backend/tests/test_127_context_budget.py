"""What the prompt is actually made of, recorded on every turn.

The owner's directive requires the composition, not just a total: tool schemas, system prompt,
user text, tool results. This test runs the real orchestrator with a scripted planner and the real
tools through a fake host, then reads the recorded breakdown from the task journal.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Message
from app.tools.executor import ExecutionContext, ToolExecutor
from app.tools.models import LocalTask, TaskEvent
from app.tools.orchestrator import ToolOrchestrator
from app.tools.policy import ToolLimits, WebSettings
from app.tools.registry import make_registry

PROMPT = "Исправь падающий тест в проекте, проверь результат и покажи, что изменилось."


class Planner:
    supports_tools = True

    def __init__(self, root):
        self.root = root
        self.turn = 0

    async def plan_tools(self, messages, tools, usage):
        self.turn += 1
        if self.turn == 1:
            return {
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "list_directory",
                            "arguments": json.dumps({"path": str(self.root)}),
                        },
                    }
                ]
            }
        return {"tool_calls": [], "content": "Готово."}


def _task_id(client, auth, tmp_path, root):
    headers = auth("context-budget@example.com")
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    client.put(
        "/tools/preferences",
        headers=headers,
        json={"computer_mode": "trusted", "workspace_roots": [str(root)]},
    )
    paired = client.post("/tools/devices/pair", headers=headers, json={"platform": "windows"}).json()
    device_headers = {
        **headers,
        "X-Alex-Device-Id": paired["device_id"],
        "X-Alex-Device-Credential": paired["credential"],
    }
    client.post("/tools/devices/heartbeat", headers=device_headers)
    with SessionLocal() as db:
        message = Message(chat_id=chat_id, role="assistant", content="")
        db.add(message)
        db.commit()
        generation_id = message.id

    async def emit(event, value):
        return None

    context = ExecutionContext(
        user_id,
        chat_id,
        generation_id,
        ToolLimits(max_calls=6, hard_max_calls=8),
        emit,
        mode="off",
        computer_mode="trusted",
        settings=WebSettings(computer_mode="trusted", workspace_roots=[str(root)], default_mode="off"),
        user_prompt=PROMPT,
        host_online=True,
    )
    return context, device_headers, headers


def test_every_turn_records_where_the_request_characters_go(client, auth, tmp_path):
    from tests.fake_host import FakeHost

    root = tmp_path / "project"
    root.mkdir()
    (root / "app.py").write_text("print('hi')\n" * 200, encoding="utf-8")
    context, device_headers, _headers = _task_id(client, auth, tmp_path, root)
    host = FakeHost(client, device_headers, root).start()
    try:
        orchestrator = ToolOrchestrator(make_registry(), ToolExecutor(make_registry()))
        asyncio.run(orchestrator.prepare(Planner(root), [{"role": "user", "content": PROMPT}], 0, context, {}))
    finally:
        host.close()

    with SessionLocal() as db:
        row = db.scalar(select(LocalTask).where(LocalTask.id == context.task_id))
        assert row is not None
        events = db.scalars(
            select(TaskEvent).where(
                TaskEvent.task_id == context.task_id, TaskEvent.kind == "LLM_TURN_STARTED"
            )
        ).all()
    assert events, "no turn-start heartbeat was recorded"
    payload = events[0].payload
    if isinstance(payload, str):
        payload = json.loads(payload)
    parts = payload["context_parts"]
    if isinstance(parts, str):
        parts = json.loads(parts)
    for key in (
        "system_chars",
        "user_chars",
        "tool_chars",
        "tools_schema_chars",
        "tools_count",
        "total_chars",
    ):
        assert key in parts, parts
    assert parts["system_chars"] > 0
    assert parts["tools_schema_chars"] > 0
    assert parts["total_chars"] >= parts["tools_schema_chars"]
    print("context_parts", json.dumps(parts, ensure_ascii=False))
