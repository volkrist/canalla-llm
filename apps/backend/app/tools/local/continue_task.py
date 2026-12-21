"""Promote WAITING_WORKSPACE → READY → execute without a new user message."""

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import select, update

from ...config import get_settings
from ...context_builder import ContextBuilder
from ...database import SessionLocal
from ...models import Chat, Message, User, now
from ...providers import LLMError
from ..executor import ExecutionContext
from ..models import LocalTask
from ..policy import effective_limits, preferences
from . import machine
from .facts import bump_metric
from .journal import append_event
from .public_text import public_assistant_text
from .task import LocalTaskController, llm_retry_due

logger = logging.getLogger(__name__)

# A turn that ends without concluding leaves the task in an active phase with no driver: nothing
# calls the model again, and the queue monitor only continues READY tasks. Six minutes is longer
# than any single model call (the HTTP timeout is 120 s and the startup deadline is 300 s), so a
# live turn can never be mistaken for a stall. The verdict is INTERRUPTED — recoverable, honest
# and resumable — never a silent "working" that can last forever.
STALL_SECONDS = 360
# A whole-window prompt is not a stall. On this runtime prefill measured ~10.5 ms/token, so a
# 32k-token request legitimately keeps the model busy for ~6 minutes before the first byte — and a
# live run was interrupted at 361 s while it was still prefilling. The sweep therefore allows the
# prefill a window can cost, plus a full provider timeout, before it calls the task dead.
PREFILL_MS_PER_TOKEN = 15.0
STALL_ALLOWANCE_SECONDS = 180


def stall_threshold(context_window: int | None = None) -> int:
    window = int(context_window or 0)
    if window <= 0:
        return STALL_SECONDS
    return max(STALL_SECONDS, int(window * PREFILL_MS_PER_TOKEN / 1000) + STALL_ALLOWANCE_SECONDS)
# A task that has already started (or requested) paid compute may not sit in WAITING_DEVICE while
# the Pod bills. The host had its chance at the start; after this bounded recovery window the task
# is stopped, not revived, so a missing host cannot repeat the 47-minute paid wait.
WAITING_DEVICE_COMPUTE_LIMIT_SECONDS = 60
DRIVEN_PHASES = {
    machine.PLANNING,
    machine.INSPECTING,
    machine.EXECUTING,
    machine.VERIFYING,
    machine.RETRYING,
    machine.RESEARCHING,
    # A confirmation that expired or whose run died left the task waiting forever: no process
    # owned it and no pending run could ever answer it. It is swept only when it has no live
    # confirmation; a real open dialog is left to the user.
    machine.WAITING_CONFIRMATION,
}


def sweep_stalled(threshold_seconds: int | None = None) -> list[str]:
    """Mark tasks that stopped making progress as interrupted, so they can be resumed."""
    from sqlalchemy import func

    from ..models import TaskEvent

    if threshold_seconds is None:
        try:
            from ...config import get_settings

            threshold_seconds = stall_threshold(get_settings().llm_context_window)
        except Exception:
            threshold_seconds = STALL_SECONDS

    stalled: list[str] = []
    cutoff = now() - timedelta(seconds=threshold_seconds)
    with SessionLocal() as db:
        rows = db.scalars(select(LocalTask).where(LocalTask.status.in_(DRIVEN_PHASES))).all()
        for row in rows:
            last = db.scalar(select(func.max(TaskEvent.created_at)).where(TaskEvent.task_id == row.id))
            reference = last or row.updated_at or row.started_at
            if reference is None:
                continue
            if reference.tzinfo is None:
                reference = reference.replace(tzinfo=timezone.utc)
            if reference > cutoff:
                continue
            if row.status in machine.TERMINAL:
                continue
            if row.status == machine.WAITING_CONFIRMATION:
                from ..models import ToolRun

                live = db.scalar(
                    select(func.count())
                    .select_from(ToolRun)
                    .where(
                        ToolRun.task_id == row.id,
                        ToolRun.status.in_(("waiting_confirmation", "approved")),
                    )
                )
                if live:
                    continue
            machine.transition(row, machine.INTERRUPTED)
            row.last_error = "stalled"
            row.updated_at = now()
            append_event(db, row.id, "INTERRUPTED", {"reason": "stalled"})
            stalled.append(row.id)
        db.commit()
        # Nothing is driving these tasks any more, so their workspace reservation is dead as well.
        # Leaving it behind let a queued task wait behind an INTERRUPTED owner forever, because
        # promotion only ever ran on release and an interrupted task was never released.
        from .locks import release

        for task_id in stalled:
            release(db, task_id)
    return stalled


def recover_orphaned_tasks() -> list[str]:
    """Recover tasks whose driving turn died with the previous backend process.

    A controlled restart (or a crash) leaves a task in PLANNING/EXECUTING/RESEARCHING/... with no
    process driving it. On startup this backend is the only driver, so such a row is orphaned: the
    same task_id is kept, an in-flight tool run is marked `interrupted` (its external effect is
    unknown and must be inspected before it is repeated), and the task is queued for automatic
    continuation. WAITING_CONFIRMATION is left for the user's click, STOPPED stays stopped.
    """
    from ...models import now as _now
    from ..models import ToolRun

    phases = DRIVEN_PHASES - {machine.WAITING_CONFIRMATION}
    recovered: list[str] = []
    with SessionLocal() as db:
        # A crash can happen after claiming a continuation but before starting its first step.
        # Only reclaim this driver's claims, never a user's unclaimed READY task.
        for row in db.scalars(select(LocalTask).where(LocalTask.status == machine.READY)):
            facts = dict(row.facts or {})
            if not facts.pop("continuation_claimed", False):
                continue
            if not row.stop_requested and not row.pause_requested:
                facts["auto_continue"] = True
            row.facts = facts
        rows = db.scalars(select(LocalTask).where(LocalTask.status.in_(phases))).all()
        for row in rows:
            if row.stop_requested:
                if machine.can_transition(row.status, machine.STOPPING):
                    machine.transition(row, machine.STOPPING)
                if machine.can_transition(row.status, machine.STOPPED):
                    machine.transition(row, machine.STOPPED)
                append_event(db, row.id, "STOPPED", {"reason": "backend_restart"})
                row.updated_at = _now()
                continue
            if row.pause_requested:
                if machine.can_transition(row.status, machine.PAUSED):
                    machine.transition(row, machine.PAUSED)
                append_event(db, row.id, "PAUSED", {"reason": "backend_restart"})
                row.updated_at = _now()
                continue
            runs = db.scalars(
                select(ToolRun).where(
                    ToolRun.task_id == row.id,
                    ToolRun.status.in_(("running", "waiting_host", "approved", "planning")),
                )
            ).all()
            in_flight = []
            for run in runs:
                run.status = "interrupted"
                run.error_code = "backend_restart"
                run.finished_at = _now()
                in_flight.append(run.tool_name)
            phase = row.status
            facts = dict(row.facts or {})
            facts["auto_continue"] = True
            facts["task_continuation"] = True
            facts["interrupted_by_restart"] = {
                "at": _now().isoformat(),
                "phase": phase,
                "in_flight": in_flight[:8],
            }
            row.facts = facts
            if machine.can_transition(row.status, machine.INTERRUPTED):
                machine.transition(row, machine.INTERRUPTED)
            machine.transition(row, machine.RECOVERING)
            machine.transition(row, machine.READY)
            row.updated_at = _now()
            append_event(
                db,
                row.id,
                "RECOVERED",
                {"reason": "backend_restart", "phase": phase, "in_flight": in_flight[:8]},
            )
            recovered.append(row.id)
        db.commit()
    return recovered


def mark_auto_continue(task: LocalTask):
    facts = dict(task.facts or {})
    facts["auto_continue"] = True
    facts = bump_metric(facts, "queue_promotions")
    task.facts = facts


def pending(db, user_id: str | None = None):
    rows = db.scalars(select(LocalTask).where(LocalTask.status == machine.READY)).all()
    out = []
    for row in rows:
        if not (row.facts or {}).get("auto_continue"):
            continue
        if user_id and row.user_id != user_id:
            continue
        out.append(row)
    return out


def claim_pending(db, user_id: str | None = None) -> list[str]:
    ids = []
    for row in pending(db, user_id):
        facts = dict(row.facts or {})
        if not facts.get("auto_continue"):
            continue
        facts["auto_continue"] = False
        facts["task_continuation"] = True
        facts["continuation_claimed"] = True
        result = db.execute(
            update(LocalTask)
            .where(
                LocalTask.id == row.id,
                LocalTask.status == machine.READY,
                LocalTask.facts["auto_continue"].as_boolean().is_(True),
                LocalTask.stop_requested.is_(False),
                LocalTask.pause_requested.is_(False),
                LocalTask.updated_at == row.updated_at,
            )
            .values(facts=facts, updated_at=now())
            .execution_options(synchronize_session=False)
        )
        if result.rowcount == 1:
            ids.append(row.id)
    db.commit()
    db.expire_all()
    return ids


async def continue_task(task_id: str, orchestrator, provider, *, host_online=True, emit=None):
    async def _emit(event, value):
        if emit:
            await emit(event, value)

    with SessionLocal() as db:
        row = db.get(LocalTask, task_id)
        if not row:
            return None
        from .devices import active_device

        settings = preferences(db, row.user_id)
        device = active_device(db, row.user_id)
        device_id = device.id if device else row.device_id
        if device:
            row.device_id = device.id
            db.commit()
        snapshot = SimpleNamespace(
            user_id=row.user_id,
            chat_id=row.chat_id,
            generation_id=row.generation_id,
            original=row.original_user_request,
            budget=row.tool_budget,
            seconds=row.runtime_budget,
            files=row.file_change_budget,
            computer_mode=getattr(settings, "computer_mode", "trusted") or "trusted",
            settings=settings,
            device_id=device_id,
        )
    events = []

    async def capture(event, value):
        events.append((event, value))
        await _emit(event, value)

    # A resumed task keeps the owner's own limits, through the *same* policy the original turn
    # used: None means no fixed limit, so neither the call counter nor the search/fetch/page/Tor
    # quotas may fall back to a dataclass default. That old fallback is why a resumed unlimited
    # task stopped again on its fourth search.
    limits = effective_limits(
        snapshot.settings,
        get_settings(),
        tool_task=True,
        torish=bool(getattr(snapshot.settings, "tor_enabled", False)),
    )
    context = ExecutionContext(
        snapshot.user_id,
        snapshot.chat_id,
        snapshot.generation_id,
        limits,
        capture,
        mode=getattr(snapshot.settings, "default_mode", "auto"),
        computer_mode=snapshot.computer_mode,
        tor_mode=getattr(snapshot.settings, "tor_mode", "off"),
        tor_enabled=getattr(snapshot.settings, "tor_mode", "off") != "off",
        settings=snapshot.settings,
        user_prompt=snapshot.original,
        host_online=host_online,
        resume_task_id=task_id,
        resuming=True,
        autonomous=True,
        task_id=task_id,
    )
    # The answer is generated after the tool phase, so the task can still park on a fresh
    # LLM failure instead of being concluded before its answer exists.
    context.defer_conclusion = True
    context.assigned_device_id = snapshot.device_id
    # Re-attach the controller state the original turn had. Without this a resumed task lost
    # `coding_task`, so it no longer owed the independent verification: a real LEVEL 7 run came
    # back COMPLETED with tests passed and `evidence_ok` null.
    LocalTaskController().attach(context)
    history = _answer_history(task_id, snapshot.original)
    usage = {}
    try:
        enriched = await orchestrator.prepare(provider, history, 1, context, usage)
    except Exception:
        with SessionLocal() as db:
            row = db.get(LocalTask, task_id)
            if row and row.status == machine.READY:
                facts = dict(row.facts or {})
                facts["auto_continue"] = True
                row.facts = facts
                db.commit()
        raise
    has_tool_results = any(
        message.get("role") == "tool" for message in (getattr(context, "resume_transcript", None) or [])
    )
    answer_deferred = (
        not getattr(context, "skip_final_stream", False) and not getattr(context, "task_halt", None)
    ) or getattr(context, "final_after_halt", False)
    # A resumed task whose planner went silent again still has its completed tool results. The
    # answer request is cheap compared with keeping the user without the result they asked for.
    if getattr(context, "task_halt", None) == "llm_unavailable" and has_tool_results:
        answer_deferred = True
    if answer_deferred:
        text = await finish_resumed_task(task_id, provider, enriched, context)
        if text is None:
            return SimpleNamespace(context=context, events=events)
        with SessionLocal() as db:
            LocalTaskController().conclude(db, context)
    return SimpleNamespace(context=context, events=events)


def _answer_history(task_id: str, original: str) -> list[dict]:
    """The real chat context for the resumed answer, not just the original prompt."""
    from sqlalchemy import select

    with SessionLocal() as db:
        task = db.get(LocalTask, task_id)
        if task is None or not task.chat_id or not task.generation_id:
            return [{"role": "user", "content": original}]
        chat = db.get(Chat, task.chat_id)
        user = db.get(User, task.user_id)
        assistant = db.get(Message, task.generation_id)
        if chat is None or user is None or assistant is None:
            return [{"role": "user", "content": original}]
        current = db.scalars(
            select(Message)
            .where(
                Message.chat_id == task.chat_id,
                Message.role == "user",
                Message.created_at <= assistant.created_at,
            )
            .order_by(Message.created_at.desc())
            .limit(1)
        ).first()
        if current is None:
            return [{"role": "user", "content": original}]
        return ContextBuilder().build(db, user, chat, current, track=False)["messages"]


async def finish_resumed_task(task_id: str, provider, history, context) -> str | None:
    """Generate the final answer of a background resume and write it into the chat.

    The original SSE stream is gone; without this the task completed while the chat kept saying
    "LLM unavailable". A failure here parks the task again (with the same backoff) instead of
    recording a completed task with no answer.
    """
    tool_messages = [
        message
        for message in (getattr(context, "tool_transcript", None) or [])
        if message.get("role") in {"assistant", "tool"}
    ]
    if tool_messages:
        history = [*history, *tool_messages]
    parts: list[str] = []
    try:
        async for part in provider.stream_chat(history):
            parts.append(part)
    except LLMError as error:
        logger.warning("resumed_answer_waiting_llm code=%s task_id=%s", error.code, task_id)
        with SessionLocal() as db:
            LocalTaskController().waiting_llm(db, context, error.code)
        return None
    except Exception as error:
        logger.warning("resumed_answer_failed type=%s task_id=%s", type(error).__name__, task_id)
        with SessionLocal() as db:
            LocalTaskController().waiting_llm(db, context, "llm_unavailable")
        return None
    text = public_assistant_text("".join(parts)).strip()
    if not text:
        return None
    with SessionLocal() as db:
        row = db.get(LocalTask, task_id)
        if row is None:
            return None
        assistant_id = row.generation_id
        message = db.get(Message, assistant_id) if assistant_id else None
        if message is not None:
            message.content = text
            message.status = "complete"
            message.completed_at = now()
            message.first_token_at = message.first_token_at or now()
        chat = db.get(Chat, row.chat_id) if row.chat_id else None
        if chat is not None:
            chat.updated_at = now()
        row.completion_summary = text[:500]
        db.commit()
    return text


def _paid_compute_active(db):
    """The billable managed session, or None when nothing paid is running."""
    from ...compute.models import ComputeControl, ComputeSession

    control = db.get(ComputeControl, 1)
    if control is None or not control.active_session_id:
        return None
    session = db.get(ComputeSession, control.active_session_id)
    if session is None or not session.pod_id or session.stopped_at is not None:
        return None
    return session


def revive_waiting_device(db) -> list[str]:
    """A host that is back means the wait is over; resume the same task, never a stopped one.

    `WAITING_DEVICE` had no automatic exit at all: nothing observed the device heartbeat, so a task
    stayed parked until the user pressed Continue by hand. The wait exists because the host was
    unreachable, so the same heartbeat that proves reachability is what may end it. A task the
    owner stopped or paused is never revived here, and the same task id is kept.
    """
    from ..models import PairedDevice
    from .devices import active_device, public_device
    from .journal import append_event

    revived: list[str] = []
    rows = db.scalars(select(LocalTask).where(LocalTask.status == machine.WAITING_DEVICE)).all()
    for row in rows:
        if row.stop_requested or row.pause_requested:
            continue
        # The heartbeat that ends the wait must come from the host this task was actually using.
        # `active_device` returns the newest online device of the user, so another machine — or a
        # freshly paired host — used to revive a task whose own workspace and permissions it never
        # had. A task with no binding yet is bound to the live device here, once.
        device = None
        if row.device_id:
            bound = db.get(PairedDevice, row.device_id)
            if bound is not None and not bound.revoked_at and public_device(bound)["online"]:
                device = bound
        else:
            device = active_device(db, row.user_id)
            if device is not None:
                row.device_id = device.id
        if device is None:
            facts = dict(row.facts or {})
            since = facts.get("waiting_device_since")
            session = _paid_compute_active(db)
            if since and session is not None:
                try:
                    waited = (now() - datetime.fromisoformat(str(since))).total_seconds()
                except (TypeError, ValueError):
                    waited = 0.0
                if waited >= WAITING_DEVICE_COMPUTE_LIMIT_SECONDS:
                    facts.pop("waiting_device_since", None)
                    facts["auto_continue"] = False
                    row.facts = facts
                    # Stop the Pod as well as the task: parking alone keeps billing, and the
                    # controller tick honours `pending_stop` immediately.
                    session.pending_stop = True
                    session.stop_reason = "waiting_device_timeout"
                    session.error_code = "waiting_device_timeout"
                    append_event(
                        db,
                        row.id,
                        "WAITING_DEVICE_EXPIRED",
                        {
                            "seconds": round(waited, 1),
                            "reason": "paid_compute_without_host",
                            "limit": WAITING_DEVICE_COMPUTE_LIMIT_SECONDS,
                        },
                    )
                    LocalTaskController().stop(db, task=row)
            continue
        try:
            machine.transition(row, machine.RECOVERING)
            machine.transition(row, machine.READY)
        except Exception:  # noqa: BLE001 - an impossible state is left alone, not forced
            continue
        facts = dict(row.facts or {})
        facts["auto_continue"] = True
        facts["task_continuation"] = True
        facts["resumed_by"] = "host_reconnected"
        facts.pop("waiting_device_since", None)
        facts["resumed_device_id"] = device.id
        row.facts = facts
        row.last_error = None
        row.updated_at = now()
        append_event(db, row.id, "RESUMED", {"auto": "host_reconnected"})
        revived.append(row.id)
    db.commit()
    return revived


async def continue_pending(orchestrator, provider, *, user_id=None, host_online=True, emit=None):
    from ...compute.demand import finish_simple_chat, provider_ready
    from . import machine

    if await provider_ready(provider):
        with SessionLocal() as db:
            # A device that answers its heartbeat is the only proof the wait is over.
            revive_waiting_device(db)
            query = select(LocalTask).where(LocalTask.status == machine.WAITING_LLM)
            if user_id:
                query = query.where(LocalTask.user_id == user_id)
            for row in db.scalars(query).all():
                facts = dict(row.facts or {})
                # Backoff: an outage is not a reason to call the model every two seconds. The
                # window bounds the automatic retries; an explicit Continue still works.
                if not llm_retry_due(facts):
                    continue
                # Never race the stream that is still writing this message. A task parked by
                # `park_waiting_llm` (before any generation exists) says so in its facts; its
                # message is intentionally still `generating`.
                message = db.get(Message, row.generation_id) if row.generation_id else None
                if (
                    message is not None
                    and message.status == "generating"
                    and not facts.get("resume_generation")
                ):
                    continue
                if row.status == machine.WAITING_LLM:
                    machine.transition(row, machine.RECOVERING)
                    machine.transition(row, machine.READY)
                facts["auto_continue"] = True
                facts["waiting_for_compute"] = False
                facts["task_continuation"] = True
                row.facts = facts
                row.updated_at = now()
            db.commit()
    with SessionLocal() as db:
        ids = claim_pending(db, user_id)
        simple = []
        rest = []
        for task_id in ids:
            row = db.get(LocalTask, task_id)
            if row and (row.facts or {}).get("simple_chat"):
                simple.append(task_id)
            else:
                rest.append(task_id)
    results = []
    for task_id in simple:
        await finish_simple_chat(task_id, provider)
    for task_id in rest:
        result = await continue_task(task_id, orchestrator, provider, host_online=host_online, emit=emit)
        if result is not None:
            results.append(result)
    return results
