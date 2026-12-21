"""The working set: a task that re-reads instead of producing is given its own data and continues.

Measured failure (1.2.12, task 81f6fb9e): the model read all 26 inputs correctly, a compaction
dropped their contents, and every later turn re-read the same files until the window closed. The
obligations were stored, the final review would have failed it, and nothing in the loop noticed
that the turns were making no progress.

This test reproduces that shape with a scripted planner — no model, no GPU — and pins the contract:
two turns that add no new input trigger one consolidated message containing the recorded data and
the missing obligations, and the task can then finish with a real, independently checked result.
"""

from __future__ import annotations

import asyncio
import json

from app.database import SessionLocal
from app.models import Message
from app.tools.executor import ToolExecutor
from app.tools.local import machine
from app.tools.models import LocalTask, TaskEvent
from app.tools.orchestrator import ToolOrchestrator
from app.tools.registry import make_registry
from tests.fake_host import FakeHost
from tests.test_autonomous_tasks import _call, _context, _project


class LoopThenProduce:
    """Read three inputs, re-read two of them, then produce — asserting what it was told."""

    supports_tools = True

    def __init__(self, root, inputs):
        self.root = root
        self.inputs = inputs
        self.turns = 0
        self.saw_workset = False
        self.saw_obligations = False

    async def plan_tools(self, messages, tools, usage):
        self.turns += 1
        users = [message for message in messages if message.get("role") == "user"]
        last = str(users[-1].get("content") or "") if users else ""
        if "Система:" in last and "index.md" in last:
            self.saw_workset = "token:" in last
            self.saw_obligations = "totals.json" in last
        if self.turns <= 3:
            return {
                "tool_calls": _call(
                    "read_file",
                    {"path": str(self.inputs[self.turns - 1]), "purpose": "collect"},
                    f"r{self.turns}",
                )
            }
        if self.turns == 4:
            return {
                "tool_calls": _call(
                    "read_file", {"path": str(self.inputs[0]), "purpose": "again"}, "rr1"
                )
            }
        if self.turns == 5:
            return {
                "tool_calls": _call(
                    "read_file", {"path": str(self.inputs[1]), "purpose": "again"}, "rr2"
                )
            }
        if self.turns == 6:
            lines = "\n".join(f"- {path.stem} | {path.name} | {path.read_text().strip()}" for path in self.inputs)
            return {
                "tool_calls": _call(
                    "write_file",
                    {"path": str(self.root / "index.md"), "content": lines, "purpose": "produce index"},
                    "w1",
                )
            }
        if self.turns == 7:
            totals = {"files": len(self.inputs), "names": [path.name for path in self.inputs]}
            return {
                "tool_calls": _call(
                    "write_file",
                    {
                        "path": str(self.root / "totals.json"),
                        "content": json.dumps(totals),
                        "purpose": "produce totals",
                    },
                    "w2",
                )
            }
        return {"tool_calls": []}


def test_repeated_reads_are_replaced_by_the_working_set_and_the_task_completes(client, auth, tmp_path):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    root = _project(tmp_path)
    inputs_dir = root / "in"
    inputs_dir.mkdir(exist_ok=True)
    inputs = []
    for index in range(3):
        path = inputs_dir / f"note_{index}.txt"
        path.write_text(f"token: TK-{index}\n", encoding="utf-8")
        inputs.append(path)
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
    events: list[tuple[str, dict]] = []
    prompt = (
        "Собери данные из файлов в `in/`: создай index.md (одна строка на каждый файл в `in/`) "
        "и totals.json с итогами."
    )
    context = _context(user_id, chat_id, generation_id, str(root), prompt, events)
    host = FakeHost(client, device_headers, root).start()
    planner = LoopThenProduce(root, inputs)
    try:
        asyncio.run(
            orchestrator_prepare(planner, context)
        )
    finally:
        host.close()

    with SessionLocal() as db:
        row = db.get(LocalTask, context.task_id)
        assert row is not None
        rows = db.query(TaskEvent).filter_by(task_id=row.id).all()
        kinds = [item.kind for item in rows]
        detail = [(item.kind, item.payload) for item in rows if item.kind in {'FAILED','COMPLETED','STALL_INTERVENTION'}]
    # The intervention happened exactly once and carried the data, not just the file names.
    assert "STALL_INTERVENTION" in kinds, (kinds, detail, row.status, row.last_error, sorted((row.facts or {}).keys()), planner.turns)
    assert planner.saw_workset, "the consolidated message must contain the recorded excerpts"
    assert planner.saw_obligations
    # The repeated reads were answered without touching the host again.
    assert host.handled.count("read_file") == 3, host.handled
    # And the task finished on real artefacts, not on a claim.
    assert (root / "index.md").read_text(encoding="utf-8").count("\n") >= 2
    assert json.loads((root / "totals.json").read_text(encoding="utf-8"))["files"] == 3
    assert row.status == machine.COMPLETED, (row.status, row.last_error)


class ManyFilesThenProduce:
    """The measured shape: read 26 inputs, re-read two, and only then produce."""

    supports_tools = True

    def __init__(self, root, inputs):
        self.root = root
        self.inputs = inputs
        self.turns = 0
        self.intervention = ""

    async def plan_tools(self, messages, tools, usage):
        self.turns += 1
        users = [message for message in messages if message.get("role") == "user"]
        last = str(users[-1].get("content") or "") if users else ""
        if "Система:" in last and "index.md" in last:
            self.intervention = last
        total = len(self.inputs)
        if self.turns <= total:
            path = self.inputs[self.turns - 1]
            return {
                "tool_calls": _call(
                    "read_file", {"path": str(path), "purpose": "collect"}, f"r{self.turns}"
                )
            }
        if self.turns == total + 1:
            return {
                "tool_calls": _call(
                    "read_file", {"path": str(self.inputs[0]), "purpose": "again"}, "rr1"
                )
            }
        if self.turns == total + 2:
            return {
                "tool_calls": _call(
                    "read_file", {"path": str(self.inputs[1]), "purpose": "again"}, "rr2"
                )
            }
        if self.turns == total + 3:
            lines = "\n".join(f"- {path.stem} | {path.name}" for path in self.inputs)
            return {
                "tool_calls": _call(
                    "write_file",
                    {"path": str(self.root / "index.md"), "content": lines, "purpose": "index"},
                    "w1",
                )
            }
        if self.turns == total + 4:
            totals = {"files": total, "names": [path.name for path in self.inputs]}
            return {
                "tool_calls": _call(
                    "write_file",
                    {
                        "path": str(self.root / "totals.json"),
                        "content": json.dumps(totals),
                        "purpose": "totals",
                    },
                    "w2",
                )
            }
        return {"tool_calls": []}


def test_twenty_six_inputs_survive_the_stall_and_reach_the_result(client, auth, tmp_path):
    """The measured failure at its real size: 26 inputs, a stall, then the artefacts."""
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    root = _project(tmp_path)
    inputs_dir = root / "in"
    inputs_dir.mkdir(exist_ok=True)
    inputs = []
    for index in range(26):
        path = inputs_dir / f"note_{index:02d}.txt"
        path.write_text(f"token: TK-{index}\n", encoding="utf-8")
        inputs.append(path)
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
    events: list[tuple[str, dict]] = []
    prompt = (
        "Собери данные из файлов в `in/`: создай index.md (одна строка на каждый файл в `in/`) "
        "и totals.json с итогами."
    )
    context = _context(
        user_id,
        chat_id,
        generation_id,
        str(root),
        prompt,
        events,
        max_calls=100,
        hard_max_calls=120,
        max_local_calls=120,
    )
    host = FakeHost(client, device_headers, root).start()
    planner = ManyFilesThenProduce(root, inputs)
    try:
        asyncio.run(orchestrator_prepare(planner, context))
    finally:
        host.close()

    with SessionLocal() as db:
        row = db.get(LocalTask, context.task_id)
        kinds = [item.kind for item in db.query(TaskEvent).filter_by(task_id=row.id).all()]
    assert kinds.count("STALL_INTERVENTION") == 1, kinds
    assert host.handled.count("read_file") == 26, host.handled
    # The consolidated message carries the collected data, including the last input.
    assert "TK-25" in planner.intervention, planner.intervention[-500:]
    index = (root / "index.md").read_text(encoding="utf-8")
    assert len([line for line in index.splitlines() if line.strip()]) == 26
    assert json.loads((root / "totals.json").read_text(encoding="utf-8"))["files"] == 26
    assert row.status == machine.COMPLETED, (row.status, row.last_error)


def orchestrator_prepare(planner, context):
    orchestrator = ToolOrchestrator(make_registry(), ToolExecutor(make_registry()))
    return orchestrator.prepare(
        planner, [{"role": "user", "content": context.user_prompt}], 0, context, {}
    )
