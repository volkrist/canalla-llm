"""Context compaction for a long task, built from the task's own checkpoint (1.2.7).

A task does not lose its thread because the conversation outgrew one window. When the planning
transcript approaches the model's window, the product replaces it with a structured summary of
what the task *is* and what it has already done, and continues the same task id.

The summary is deterministic (no extra model call): it is assembled from the task row, the plan,
the checkpoint and the journal, so it cannot invent an accomplishment. It keeps the things a
reasonable engineer would keep — the original request, the owner's scope, the plan and its state,
files changed, test results, errors, completed tool calls (so nothing is replayed) and what is
still open.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

# Roughly three characters per token is the same estimate the provider uses for its own bound.
CHARS_PER_TOKEN = 3
DEFAULT_THRESHOLD = 0.8
# Keep the newest exchanges verbatim after the summary: they are the immediate working set.
KEEP_TAIL = 2


def content_chars(messages) -> int:
    total = 0
    for message in messages or []:
        content = message.get("content")
        if isinstance(content, str):
            total += len(content)
        for call in message.get("tool_calls") or []:
            total += len(json.dumps(call, ensure_ascii=False))
    return total


def should_compact(messages, *, window: int, threshold: float = DEFAULT_THRESHOLD) -> bool:
    if window <= 0:
        return False
    return content_chars(messages) / CHARS_PER_TOKEN >= window * threshold


@dataclass
class Compaction:
    messages: list[dict]
    before_chars: int
    after_chars: int
    completed_tools: int

    def to_dict(self) -> dict:
        return {
            "before_chars": self.before_chars,
            "after_chars": self.after_chars,
            "completed_tools": self.completed_tools,
        }


def _steps(db, task_id: str) -> list[dict]:
    from ..models import TaskStep

    rows = db.query(TaskStep).filter(TaskStep.task_id == task_id).order_by(TaskStep.position).all()
    return [{"title": row.title, "status": row.status, "tool": row.tool_category} for row in rows]


def _completed_tools(db, task_id: str) -> list[dict]:
    """Every tool call the task already ran, with its digest — the replay guard."""
    from ..models import ToolRun

    rows = db.query(ToolRun).filter(ToolRun.task_id == task_id).order_by(ToolRun.started_at).all()
    seen: list[dict] = []
    for row in rows:
        seen.append(
            {
                "tool": row.tool_name,
                "status": row.status,
                "digest": (row.input_digest or "")[:16],
            }
        )
    return seen[-60:]


def summarise(
    db, context, *, messages=None, keep_tail: int = KEEP_TAIL, max_chars: int = 24000
) -> Compaction | None:
    """Build the replacement transcript. `None` when there is no task to summarise."""
    from ..models import LocalTask

    task = db.get(LocalTask, getattr(context, "task_id", None) or "")
    if task is None:
        return None
    facts = dict(task.facts or {})
    checkpoint = dict(task.checkpoint or {})
    steps = _steps(db, task.id)
    done = [step for step in steps if step.get("status") == "COMPLETED"]
    open_steps = [step for step in steps if step.get("status") in {"PENDING", "RUNNING"}]
    tools = _completed_tools(db, task.id)
    scope = (facts.get("scope") or {}) if isinstance(facts.get("scope"), dict) else {}
    roots = scope.get("roots") or []
    files = list(checkpoint.get("changed_files") or [])[-40:]
    commands = list(checkpoint.get("commands") or [])[-20:]
    tests = checkpoint.get("test_results") or []
    failures = (facts.get("last_failures") or "")[:2000]

    lines = [
        "CONTEXT COMPACTED — continue the same task. Do not restart it and do not repeat a tool "
        "call listed as completed.",
        "",
        "ORIGINAL REQUEST:",
        (task.original_user_request or task.title or "")[:6000],
        "",
        f"TASK: id={task.id} status={task.status} plan_revision={task.plan_revision} "
        f"tool_calls_used={task.tool_calls_used} files_changed={task.files_changed}",
        f"WORKSPACE: {task.workspace or ', '.join(str(root) for root in roots)}",
    ]
    if facts.get("constraints"):
        lines += ["OWNER CONSTRAINTS:", str(facts["constraints"])[:1500]]
    lines += ["", "PLAN:"]
    for step in steps:
        lines.append(f"- [{step['status']}] {step['title']}")
    if not steps:
        lines.append("- (no explicit plan; continue from the request)")
    lines += ["", f"COMPLETED STEPS: {len(done)}; OPEN: {len(open_steps)}"]
    if files:
        lines += ["", "FILES CHANGED:"] + [f"- {path}" for path in files]
    if tests:
        lines += ["", "TESTS:"] + [f"- {json.dumps(item, ensure_ascii=False)[:400]}" for item in tests[-5:]]
    if commands:
        lines += ["", "LAST COMMANDS:"]
        lines += [f"- {json.dumps(item, ensure_ascii=False)[:300]}" for item in commands]
    if failures:
        lines += ["", "LAST FAILURES:", failures]
    lines += ["", "COMPLETED TOOL CALLS (never repeat these exact calls):"]
    for item in tools:
        lines.append(f"- {item['tool']} [{item['status']}] digest={item['digest']}")
    if not tools:
        lines.append("- (none yet)")
    lines += [
        "",
        "NEXT: choose the next action that advances the open steps. If the work is done, verify it "
        "and finish. Do not ask the user to repeat the request.",
    ]
    summary = {"role": "user", "content": "\n".join(lines)[:max_chars]}

    messages = list(messages or [])
    head = [messages[0]] if messages else []
    if head and head[0].get("role") != "system":
        head = []
    tail = [
        message for message in messages[-keep_tail:] if message.get("role") in {"assistant", "tool", "user"}
    ]
    replacement = head + [summary] + tail
    return Compaction(
        messages=replacement,
        before_chars=content_chars(messages),
        after_chars=content_chars(replacement),
        completed_tools=len(tools),
    )
