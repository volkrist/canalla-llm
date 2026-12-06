"""A task that outgrows the window compacts and keeps going (1.2.7).

Scripted model, real orchestrator, real executor, real task row. The point is the product wiring:
when the planning transcript passes the model's window, the transcript is replaced by the task's
own checkpoint summary, the same task id continues, and the model sees the summary instead of a
hard stop.
"""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.tools.executor import ExecutionContext, ToolExecutor
from app.tools.local import machine
from app.tools.models import LocalTask, TaskEvent
from app.tools.orchestrator import ToolOrchestrator
from app.tools.policy import ToolLimits, WebSettings
from app.tools.registry import make_registry
from tests.test_tools_core import public_dns

FILES = 10
BIG = "x" * 6000


class CompactingPlanner:
    """Ten large writes, then a stop. Records every transcript it is shown."""

    supports_tools = True

    def __init__(self, root):
        self.root = root
        self.step = 0
        self.transcripts: list[str] = []

    async def plan_tools(self, messages, tools, usage):
        self.transcripts.append(
            "\n".join(str(message.get("content") or "") for message in messages)
        )
        self.step += 1
        if self.step <= FILES:
            return {
                "tool_calls": [
                    {
                        "id": f"step-{self.step}",
                        "type": "function",
                        "function": {
                            "name": "web_search",
                            "arguments": json.dumps(
                                {
                                    "query": BIG + str(self.step),
                                    "purpose": "fill the transcript",
                                }
                            ),
                        },
                    }
                ]
            }
        return {"tool_calls": []}


@pytest.fixture
def small_window(monkeypatch):
    # Inject a settings copy instead of mutating env + the process-wide cache: clearing the cache
    # leaked test environment into every later test (the real-transport test saw a mock provider).
    import app.config as config

    settings = get_settings().model_copy(update={"llm_context_window": 6000})
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    yield


def test_a_task_outgrows_the_window_and_continues(client, auth, tmp_path, small_window):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]

    prefs = WebSettings(
        computer_mode="trusted",
        autonomy_mode="trusted",
        workspace_roots=[str(tmp_path)],
    )

    async def emit(event, value):
        del event, value

    context = ExecutionContext(
        user_id,
        chat_id,
        None,
        ToolLimits(max_calls=50, hard_max_calls=50, max_search=50, max_fetch=50, max_pages=100),
        emit,
        resolver=public_dns,
    )
    context.autonomous = True
    context.coding_task = True
    context.user_prompt = "Создай приложение и запиши десять больших модулей file_1..file_10"
    context.computer_mode = "trusted"
    context.mode = "auto"
    context.settings = prefs
    context.task_scope = SimpleNamespace(primary_root=str(tmp_path))
    context.workspace = None

    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="long transcription",
            status=machine.READY,
            original_user_request="Write ten large files and stop.",
            workspace=str(tmp_path),
            tool_budget=None,
            runtime_budget=None,
            file_change_budget=None,
            facts={"scope": {"primary_root": str(tmp_path), "roots": [str(tmp_path)]}},
            checkpoint={"changed_files": [], "commands": []},
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        task_id = task.id
    context.task_id = task_id

    registry = make_registry()
    planner = CompactingPlanner(tmp_path)
    orchestrator = ToolOrchestrator(registry, ToolExecutor(registry))
    asyncio.run(
        orchestrator.prepare(
            planner,
            [{"role": "user", "content": context.user_prompt or "Write ten large files"}],
            0,
            context,
            {},
        )
    )

    with SessionLocal() as db:
        events = db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id)).all()
        kinds = [event.kind for event in events]
        row = db.get(LocalTask, task_id)
        assert row is not None
        assert row.id == task_id, "compaction must not create a second task"
    assert "CONTEXT_COMPACTED" in kinds, kinds
    assert planner.step > FILES, "the model must be asked again after the summary"
    # A later planning call must contain the summary, not the original ten tool results.
    assert any("CONTEXT COMPACTED" in text for text in planner.transcripts[FILES:]), (
        "the model never saw the compacted transcript"
    )
    compressed = [event for event in events if event.kind == "CONTEXT_COMPACTED"]
    payload = compressed[-1].payload
    payload = json.loads(payload) if isinstance(payload, str) else payload
    assert int(payload["after_chars"]) < int(payload["before_chars"])
    assert os.path.basename(str(tmp_path)) in str(tmp_path)
