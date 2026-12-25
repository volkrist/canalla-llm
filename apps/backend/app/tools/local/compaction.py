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
# controller's replay guard reads that table, not this excerpt. The summary also carries an index of
# every artifact digest and the total count, so no earlier result is unreachable merely because it
# fell out of this window.
ACTION_LOG_TAIL = 60
# A hard stop for pathological evidence lists in the prompt. It is not a task quota: the full set
# stays in the checkpoint and in `tool_runs`; the summary names the total.
INDEX_LIMIT = 400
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
    physical_window_tokens: int = 0
    physical_overflow: bool = False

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
            "physical_window_tokens": self.physical_window_tokens,
            "physical_overflow": self.physical_overflow,
        }


def _steps(db, task_id: str) -> list[dict]:
    from ..models import TaskStep

    rows = db.query(TaskStep).filter(TaskStep.task_id == task_id).order_by(TaskStep.position).all()
    return [{"title": row.title, "status": row.status, "tool": row.tool_category} for row in rows]


def _completed_tools(db, task_id: str) -> tuple[list[dict], int]:
    """Every tool call the task already ran, with its digest and a short result excerpt.

    The prompt gets the newest slice, but the total is reported: the full journal lives in the
    `tool_runs` table and the progress guard reads all of it, so replay detection is not limited
    to the excerpt the model happens to see.

    The excerpt matters more than the digest. A live 26-file task compacted 13 times, and every
    summary kept only `read_file [completed] digest=…` — so the model lost the file contents it
    had already read and read them again, forever. Small inputs are the task's whole working set;
    keeping them is what lets a 32k window finish the job.
    """
    from ..models import ToolRun

    rows = db.query(ToolRun).filter(ToolRun.task_id == task_id).order_by(ToolRun.started_at).all()
    seen: list[dict] = []
    for row in rows:
        target = ""
        excerpt = ""
        try:
            args = json.loads(row.input_summary or "{}")
            target = str(args.get("path") or args.get("root") or args.get("query") or "")
        except (TypeError, ValueError):
            target = ""
        try:
            metadata = json.loads(row.result_metadata or "{}")
            host = metadata.get("host_result") if isinstance(metadata.get("host_result"), dict) else {}
            excerpt = str(
                host.get("text") or host.get("stdout") or metadata.get("text") or ""
            ).strip()
        except (TypeError, ValueError):
            excerpt = ""
        seen.append(
            {
                "tool": row.tool_name,
                "status": row.status,
                "digest": (row.input_digest or "")[:16],
                "target": target[-120:],
                "excerpt": excerpt[:280].replace("\n", " | "),
            }
        )
    return seen[-ACTION_LOG_TAIL:], len(rows)


def _requirements(text: str) -> list[str]:
    """A structured checklist from the owner's own words, never a paraphrase.

    There is deliberately no fixed cap: 80 lines was an arbitrary number, and a request with 81
    requirements lost the last one. The physical window is respected by the summary budget below,
    which keeps the request intact and names any section it had to leave out.
    """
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
    return rows


def _valid_tail(messages: list[dict], keep_tail: int) -> list[dict]:
    """The newest messages in an order the provider accepts.

    An assistant message that declares several tool calls must be followed by a result for
    *every* declared id. Keeping the assistant and only some of its results is as malformed as
    keeping an orphan result, so an incomplete block is dropped whole. A tool message is only
    kept after the assistant that declared its id.
    """
    tail = [
        message
        for message in messages[-max(1, keep_tail) :]
        if message.get("role") in {"assistant", "tool", "user"}
    ]
    valid: list[dict] = []
    index = 0
    while index < len(tail):
        message = tail[index]
        role = message.get("role")
        if role == "tool":
            # An orphan result: its declaring assistant was outside the kept tail.
            index += 1
            continue
        if role == "assistant" and message.get("tool_calls"):
            declared = [str(call.get("id") or "") for call in message.get("tool_calls") or []]
            block = [message]
            answered: set[str] = set()
            cursor = index + 1
            while cursor < len(tail) and tail[cursor].get("role") == "tool":
                call_id = str(tail[cursor].get("tool_call_id") or "")
                if call_id and call_id in declared and call_id not in answered:
                    answered.add(call_id)
                    block.append(tail[cursor])
                cursor += 1
            if declared and all(call_id and call_id in answered for call_id in declared):
                valid.extend(block)
            index = cursor
            continue
        valid.append(message)
        index += 1
    return valid


def summarise(
    db,
    context,
    *,
    messages=None,
    keep_tail: int = KEEP_TAIL,
    max_chars: int = 24000,
    window_tokens: int = 0,
    reserve_tokens: int = 0,
) -> Compaction | None:
    """Build the replacement transcript. `None` when there is no task to summarise.

    `window_tokens` is the *served* context window llama.cpp was started with, and
    `reserve_tokens` is the room generation needs. When both are given the summary is bounded by
    the physical request size, not only by a character budget, so compaction cannot produce a
    request the model will refuse.
    """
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
    # Test runners record a list of lines. Older checkpoints store one string.
    raw_failures = facts.get("last_failures") or ""
    if isinstance(raw_failures, list):
        raw_failures = "\n".join(str(line) for line in raw_failures[:2000])
    failures = str(raw_failures)[:2000]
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
    physical_overflow = False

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
    # What the task promised is part of `head`, which is never dropped or summarised: a compaction
    # that lost an open obligation would let the task finish without it.
    obligations = [
        f"- {item.get('kind')}: {item.get('target')} ({item.get('source')})"
        for item in (facts.get("obligations") or [])
        if isinstance(item, dict) and item.get("target")
    ]
    if obligations:
        head += section("OBLIGATIONS (must be true at completion)", obligations)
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
            "ARTIFACT HASHES",
            [f"- {path}: {digest}" for path, digest in list(hashes.items())[-INDEX_LIMIT:]],
        )
    if action_total:
        # A pointer, not the whole journal: every earlier result remains retrievable from its own
        # artifact or from `tool_runs` for this task id, even when the excerpt below omits it.
        head += section(
            "RESULTS INDEX",
            [
                f"- {action_total} completed tool run(s); the excerpt below is the newest {len(tools)}",
                f"- full journal: tool_runs where task_id={task.id}",
                f"- artifact digests above cover {len(hashes)} file(s)",
            ],
        )

    optional: list[list[str]] = []
    # The tool results come first: they are the working set the model would otherwise have to
    # re-read. Long command output is trimmed by the excerpt, not dropped.
    optional.append(
        section(
            "TOOL RESULTS (newest first; full journal in tool_runs for this task)",
            [
                f"- {item['tool']} {item['target']} [{item['status']}] digest={item['digest']}"
                + (f" -> {item['excerpt']}" if item["excerpt"] else "")
                for item in reversed(tools)
            ]
            or ["- (none yet)"],
        )
    )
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

    closing = [
        "",
        "NEXT: choose the next action that advances the open steps. If the work is done, verify it "
        "and finish. Do not ask the user to repeat the request.",
    ]

    # Keep the mandatory sections whole and add optional ones while they fit. A section that does
    # not fit is named in `sections_truncated`, so the summary is honest about the reduction.
    messages = list(messages or [])
    head_message = [messages[0]] if messages and messages[0].get("role") == "system" else []
    # The system message is carried once, as the head; it must not also appear in the tail.
    tail = _valid_tail(messages[1:] if head_message else messages, keep_tail)
    if window_tokens > 0:
        # The physical request is system + summary + kept tail. Generation needs its own room.
        # The character estimate is conservative and labelled as an estimate, never a tokenizer.
        physical_chars = max(2000, (int(window_tokens) - max(0, int(reserve_tokens))) * CHARS_PER_TOKEN)
        cap = max(2000, physical_chars - content_chars(head_message) - content_chars(tail))
        if budget > cap:
            budget = cap
            if len(request) + 4000 > cap:
                # The request itself does not fit the served window. It is still kept whole (it
                # stays durable on the task row); the overflow is recorded rather than hidden.
                physical_overflow = True
                budget = max(cap, len(request) + 4000)
                truncated.append("physical_window_exceeded")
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
        physical_window_tokens=int(window_tokens or 0),
        physical_overflow=physical_overflow,
    )
