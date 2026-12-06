"""Context compaction for a long task, built from the task's own checkpoint (1.2.7).

A task does not lose its thread because the conversation outgrew one window. When the planning
transcript approaches the model's window, the product replaces it with a structured summary of
what the task *is* and what it has already done, and continues the same task id.

The summary is deterministic (no extra model call): it is assembled from the task row, the plan,
the checkpoint and the journal, so it cannot invent an accomplishment.

The owner's original request is never silently shortened. If the budget is tight, optional
sections (command excerpts, the tail of the tool log) are shortened first and the reduction is
recorded, so the summary says what it left out instead of quietly rewriting the task.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

# Roughly three characters per token is the same conservative estimate the provider uses. It is
# labelled as an estimate everywhere it is reported; the product never presents it as a tokenizer.
CHARS_PER_TOKEN = 3
DEFAULT_THRESHOLD = 0.8
# Keep the newest exchanges verbatim after the summary: they are the immediate working set.
KEEP_TAIL = 2
# The tail of the action log that travels in the prompt. The full log stays in `tool_runs`; the
# controller's replay guard reads that table, not this excerpt.
ACTION_LOG_TAIL = 60
SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")


def estimate_tokens(text: str) -> int:
    return max(1, len(text or "") // CHARS_PER_TOKEN)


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
    # Estimation and honesty about what was reduced.
    token_estimate: str = f"chars/{CHARS_PER_TOKEN}"
    estimated_tokens_before: int = 0
    estimated_tokens_after: int = 0
    request_preserved: bool = True
    sections_truncated: list[str] = field(default_factory=list)
    action_log_total: int = 0

    def to_dict(self) -> dict:
        return {
            "before_chars": self.before_chars,
            "after_chars": self.after_chars,
            "completed_tools": self.completed_tools,
            "token_estimate": self.token_estimate,
            "estimated_tokens_before": self.estimated_tokens_before,
            "estimated_tokens_after": self.estimated_tokens_after,
            "request_preserved": self.request_preserved,
            "sections_truncated": list(self.sections_truncated),
            "action_log_total": self.action_log_total,
        }


def _steps(db, task_id: str) -> list[dict]:
    from ..models import TaskStep

    rows = db.query(TaskStep).filter(TaskStep.task_id == task_id).order_by(TaskStep.position).all()
    return [{"title": row.title, "status": row.status, "tool": row.tool_category} for row in rows]


def _completed_tools(db, task_id: str) -> tuple[list[dict], int]:
    """Every tool call the task already ran, with its digest — the replay guard's own history.

    The prompt gets the newest slice, but the total is reported: the full journal lives in the
    `tool_runs` table and the progress guard reads all of it, so replay detection is not limited
    to the excerpt the model happens to see.
    """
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
    return seen[-ACTION_LOG_TAIL:], len(rows)


def _requirements(text: str) -> list[str]:
    """A structured checklist from the owner's own words, never a paraphrase."""
    rows: list[str] = []
    for line in (text or "").splitlines():
        trimmed = line.strip()
        if not trimmed:
            continue
        if BULLET.match(trimmed):
            rows.append(trimmed)
        elif len(trimmed) > 40:
            rows.extend(part.strip() for part in SENTENCE.split(trimmed) if part.strip())
        else:
            rows.append(trimmed)
    return rows[:80]


def _valid_tail(messages: list[dict], keep_tail: int) -> list[dict]:
    """The newest messages in an order the provider accepts.

    A tool message is only valid after the assistant message that declared its tool_call_id.
    Dropping an assistant while keeping its tool result makes the next request malformed, so a
    leading tool message is removed and an assistant whose results are missing is dropped too.
    """
    tail = [
        message
        for message in messages[-max(1, keep_tail) :]
        if message.get("role") in {"assistant", "tool", "user"}
    ]
    while tail and tail[0].get("role") == "tool":
        tail.pop(0)
    valid: list[dict] = []
    declared: set[str] = set()
    for message in tail:
        role = message.get("role")
        if role == "assistant":
            declared = {str(call.get("id") or "") for call in message.get("tool_calls") or []}
            valid.append(message)
        elif role == "tool":
            call_id = str(message.get("tool_call_id") or "")
            if declared and (not call_id or call_id in declared):
                valid.append(message)
            # A result without its declaring assistant is not a valid provider message.
        else:
            declared = set()
            valid.append(message)
    return valid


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
    tools, action_total = _completed_tools(db, task.id)
    scope = (facts.get("scope") or {}) if isinstance(facts.get("scope"), dict) else {}
    roots = scope.get("roots") or []
    request = str(task.original_user_request or task.title or "")
    requirements = _requirements(request)
    constraints = str(facts.get("constraints") or "")
    files = list(checkpoint.get("changed_files") or [])
    commands = list(checkpoint.get("commands") or [])
    tests = checkpoint.get("test_results") or []
    failures = (facts.get("last_failures") or "")[:2000]
    hashes = facts.get("file_hashes") or {}
    decisions = facts.get("decisions") or checkpoint.get("decisions") or []
    questions = facts.get("open_questions") or checkpoint.get("open_questions") or []
    dependencies = facts.get("dependencies") or checkpoint.get("external_dependencies") or []
    verified = [
        f"{item.get('kind')} {item.get('target')}"
        for item in (facts.get("verified") or [])[-40:]
        if isinstance(item, dict)
    ]
    truncated: list[str] = []

    # The request is the one thing that is never shortened. If it alone is larger than the
    # budget, the budget grows: dropping the owner's requirements is not a safe compaction.
    budget = max(int(max_chars), len(request) + 4000)

    def section(title: str, rows: list[str]) -> list[str]:
        return ["", f"{title}:"] + rows

    head = [
        "CONTEXT COMPACTED — continue the same task. Do not restart it and do not repeat a tool "
        "call listed as completed.",
        "",
        "ORIGINAL REQUEST (verbatim, never paraphrase):",
        request or "(empty)",
        "",
        "REQUIREMENTS (from the original request):",
    ]
    head += [f"- {item}" for item in requirements] or ["- (none extracted)"]
    head += [
        "",
        f"TASK: id={task.id} status={task.status} plan_revision={task.plan_revision} "
        f"tool_calls_used={task.tool_calls_used} files_changed={task.files_changed}",
        f"WORKSPACE: {task.workspace or ', '.join(str(root) for root in roots)}",
    ]
    if constraints:
        head += section("OWNER CONSTRAINTS", [constraints])
    head += section("PLAN", [f"- [{step['status']}] {step['title']}" for step in steps])
    if not steps:
        head += ["- (no explicit plan; continue from the request)"]
    head.append(f"COMPLETED STEPS: {len(done)}; OPEN: {len(open_steps)}")
    if decisions:
        head += section("DECISIONS", [f"- {item}" for item in decisions[-20:]])
    if questions:
        head += section("OPEN QUESTIONS", [f"- {item}" for item in questions[-20:]])
    if dependencies:
        head += section("EXTERNAL DEPENDENCIES", [f"- {item}" for item in dependencies[-20:]])
    if verified:
        head += section("VERIFIED FACTS", [f"- {item}" for item in verified])
    if hashes:
        head += section(
            "ARTIFACT HASHES", [f"- {path}: {digest}" for path, digest in list(hashes.items())[-20:]]
        )

    optional: list[list[str]] = []
    if files:
        optional.append(section("FILES CHANGED", [f"- {path}" for path in files]))
    if tests:
        optional.append(
            section("TESTS", [f"- {json.dumps(item, ensure_ascii=False)[:400]}" for item in tests[-5:]])
        )
    if commands:
        optional.append(
            section(
                "LAST COMMANDS",
                [f"- {json.dumps(item, ensure_ascii=False)[:300]}" for item in commands[-20:]],
            )
        )
    if failures:
        optional.append(section("LAST FAILURES", [failures]))
    optional.append(
        section(
            "COMPLETED TOOL CALLS (newest excerpt; the full journal is in the task's tool_runs)",
            [f"- {item['tool']} [{item['status']}] digest={item['digest']}" for item in tools]
            or ["- (none yet)"],
        )
    )

    closing = [
        "",
        "NEXT: choose the next action that advances the open steps. If the work is done, verify it "
        "and finish. Do not ask the user to repeat the request.",
    ]

    # Keep the mandatory sections whole and add optional ones while they fit. A section that does
    # not fit is named in `sections_truncated`, so the summary is honest about the reduction.
    body = list(head)
    for block in optional:
        candidate = body + block
        if len("\n".join(candidate + closing)) <= budget:
            body = candidate
        else:
            truncated.append(block[1].rstrip(":"))
    lines = body + closing
    text = "\n".join(lines)
    if len(text) > budget:
        # Only the optional blocks were trimmed above; this protects against a pathological
        # single optional line. The request is still intact at this point.
        text = text[:budget]
        truncated.append("summary_tail")

    messages = list(messages or [])
    head_message = [messages[0]] if messages and messages[0].get("role") == "system" else []
    tail = _valid_tail(messages, keep_tail)
    replacement = head_message + [{"role": "user", "content": text}] + tail
    before = content_chars(messages)
    after = content_chars(replacement)
    return Compaction(
        messages=replacement,
        before_chars=before,
        after_chars=after,
        completed_tools=len(tools),
        estimated_tokens_before=before // CHARS_PER_TOKEN,
        estimated_tokens_after=after // CHARS_PER_TOKEN,
        request_preserved=True,
        sections_truncated=truncated,
        action_log_total=action_total,
    )
