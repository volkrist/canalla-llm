"""Compaction must shrink, must run before the request, and must obey `force`.

A real 69-tool task ended `prompt_too_long` after one compaction. Three separate defects allowed
that: the size was computed from `planning[2:]` and ignored the system prompt and the tool schema;
`force=True` still depended on the local "is it over?" guess, so the recovery for an unexpected 400
did nothing; and a summary that was not smaller than its input was applied anyway, which is how a
task can compact forever without making progress.
"""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select

from app.database import SessionLocal
from app.tools import orchestrator as orchestrator_module
from app.tools.local import machine
from app.tools.local.compaction import Compaction
from app.tools.models import LocalTask, TaskEvent
from app.tools.policy import ToolLimits


class FakeProvider:
    supports_tools = True

    def __init__(self, window: int = 32768):
        self.context_window = window

    def estimate_prompt_tokens(self, messages, tools=None) -> int:
        chars = sum(len(str(message.get("content") or "")) for message in messages)
        chars += len(str(tools or ""))
        return chars // 3


def _context(user_id: str, task_id: str, max_chars: int = 200000) -> SimpleNamespace:
    return SimpleNamespace(
        task_id=task_id,
        user_id=user_id,
        chat_id=None,
        secrets=(),
        limits=ToolLimits(max_chars=max_chars),
        context_compacted_chars=0,
        overflow_diagnostic=None,
        verified_facts={},
    )


def _task(db, user_id: str) -> LocalTask:
    row = LocalTask(
        user_id=user_id,
        status=machine.EXECUTING,
        current_phase=machine.EXECUTING,
        title="compaction",
        original_user_request="read eight files and write the result",
    )
    db.add(row)
    db.commit()
    return row


def _planning(chars: int) -> list[dict]:
    return [
        {"role": "system", "content": "S" * 2000},
        {"role": "user", "content": "read eight files"},
        {"role": "tool", "tool_call_id": "a", "content": "x" * chars},
    ]


def test_the_tool_schema_counts_toward_the_request_size():
    provider = FakeProvider()
    small = [{"role": "user", "content": "hi"}]
    without = provider.estimate_prompt_tokens(small, None)
    many_tools = [{"type": "function", "function": {"name": f"tool_{i}", "parameters": {}}} for i in range(200)]
    with_tools = provider.estimate_prompt_tokens(small, many_tools)
    assert with_tools > without


def test_force_compacts_even_when_the_local_guess_says_it_fits(monkeypatch):
    """`force` exists for the unexpected 400; it must not be gated by the estimate that missed it."""
    with SessionLocal() as db:
        row = _task(db, _user(db).id)
        task_id, user_id = row.id, row.user_id

    planning = _planning(60_000)  # below both the char trigger and 0.85 of a 32k window
    context = _context(user_id, task_id)

    applied: list[list[dict]] = []

    def fake_summarise(db, ctx, *, messages, **kwargs):
        before = sum(len(str(m.get("content") or "")) for m in messages)
        replacement = [{"role": "system", "content": "summary"}, {"role": "user", "content": "read eight files"}]
        applied.append(list(replacement))
        return Compaction(
            messages=replacement,
            before_chars=before,
            after_chars=100,
            completed_tools=3,
        )

    monkeypatch.setattr("app.tools.local.compaction.summarise", fake_summarise)

    notes: list[str] = []
    orchestrator = orchestrator_module.ToolOrchestrator.__new__(orchestrator_module.ToolOrchestrator)
    changed = orchestrator._compact_if_needed(
        planning, context, notes, force=True, provider=FakeProvider(), tools=[]
    )
    assert changed is True, "force must compact without the local over-window precondition"
    assert planning[0]["content"] == "summary"
    assert applied


def test_a_summary_that_does_not_shrink_is_refused(monkeypatch):
    with SessionLocal() as db:
        row = _task(db, _user(db, "noreduce@example.com").id)
        task_id, user_id = row.id, row.user_id

    planning = _planning(30_000)
    before = [dict(message) for message in planning]
    context = _context(user_id, task_id, max_chars=1000)

    def same_size(db, ctx, *, messages, **kwargs):
        size = sum(len(str(m.get("content") or "")) for m in messages)
        return Compaction(messages=list(messages), before_chars=size, after_chars=size, completed_tools=0)

    monkeypatch.setattr("app.tools.local.compaction.summarise", same_size)

    notes: list[str] = []
    orchestrator = orchestrator_module.ToolOrchestrator.__new__(orchestrator_module.ToolOrchestrator)
    changed = orchestrator._compact_if_needed(
        planning, context, notes, force=True, provider=FakeProvider(), tools=[]
    )
    assert changed is False
    assert planning == before
    with SessionLocal() as db:
        kinds = [event.kind for event in db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id))]
    assert "COMPACTION_REFUSED" in kinds
    assert "CONTEXT_COMPACTED" not in kinds


def test_the_diagnostic_names_the_parts_of_the_request():
    with SessionLocal() as db:
        row = _task(db, _user(db, "diag@example.com").id)
        task_id, user_id = row.id, row.user_id
    context = _context(user_id, task_id, max_chars=1000)
    planning = _planning(50_000)
    notes: list[str] = []
    orchestrator = orchestrator_module.ToolOrchestrator.__new__(orchestrator_module.ToolOrchestrator)
    orchestrator._compact_if_needed(
        planning, context, notes, force=True, provider=FakeProvider(), tools=[{"name": "t"}]
    )
    diagnostic = context.overflow_diagnostic
    assert diagnostic["system_chars"] == 2000
    assert diagnostic["tools_chars"] > 0
    assert diagnostic["estimate_tokens"] > 0


def test_a_summary_that_still_does_not_fit_is_reduced_again(monkeypatch):
    """One level is not enough for every transcript; the second level must actually shrink the request."""
    with SessionLocal() as db:
        row = _task(db, _user(db, "level2@example.com").id)
        context = _context(row.user_id, row.id)
        task_id = row.id

    planning = _planning(50_000)

    def fake_summarise(db, ctx, *, messages, max_chars, keep_tail, **kwargs):
        after = 30_000 if max_chars > 20_000 else 5_000
        return Compaction(
            messages=[{"role": "system", "content": "s" * after}],
            before_chars=50_000,
            after_chars=after,
            completed_tools=1,
        )

    monkeypatch.setattr("app.tools.local.compaction.summarise", fake_summarise)

    class FittingProvider(FakeProvider):
        def fits(self, messages, tools=None, reserve=2048) -> bool:
            return sum(len(str(m.get("content") or "")) for m in messages) <= 6000

    notes: list[str] = []
    orchestrator = orchestrator_module.ToolOrchestrator.__new__(orchestrator_module.ToolOrchestrator)
    changed = orchestrator._compact_if_needed(
        planning, context, notes, force=True, provider=FittingProvider(), tools=[]
    )
    assert changed is True, notes
    assert len(planning[0]["content"]) == 5000
    with SessionLocal() as db:
        kinds = [event.kind for event in db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id))]
    assert "CONTEXT_COMPACTED" in kinds


def test_a_compaction_that_still_overflows_is_refused_instead_of_resent(monkeypatch):
    with SessionLocal() as db:
        row = _task(db, _user(db, "nofit@example.com").id)
        context = _context(row.user_id, row.id)
        task_id = row.id

    planning = _planning(50_000)

    def always_large(db, ctx, *, messages, max_chars, keep_tail, **kwargs):
        return Compaction(
            messages=[{"role": "system", "content": "s" * 30_000}],
            before_chars=50_000,
            after_chars=30_000,
            completed_tools=0,
        )

    monkeypatch.setattr("app.tools.local.compaction.summarise", always_large)

    class NeverFits(FakeProvider):
        def fits(self, messages, tools=None, reserve=2048) -> bool:
            return False

    notes: list[str] = []
    orchestrator = orchestrator_module.ToolOrchestrator.__new__(orchestrator_module.ToolOrchestrator)
    changed = orchestrator._compact_if_needed(
        planning, context, notes, force=True, provider=NeverFits(), tools=[]
    )
    assert changed is False
    with SessionLocal() as db:
        rows = list(db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id)))
    refused = [row for row in rows if row.kind == "COMPACTION_REFUSED"]
    assert refused and (refused[-1].payload or {}).get("reason") == "does_not_fit"


def _user(db, email: str = "compaction@example.com"):
    from app.models import User

    row = db.scalar(select(User).where(User.email == email))
    if row is None:
        row = User(email=email, password_hash="test-only")
        db.add(row)
        db.commit()
    return row
