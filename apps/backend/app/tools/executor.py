import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta, timezone
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..models import Chat, Message, User, now
from .contracts import ToolError, ToolResult
from .local import workspace_diff
from .models import ToolRun, WebSourceSnapshot
from .policy import ToolPolicy, effective_risk, network_channel, preferences
from .security import digest, input_summary, sanitized, validate_url
from .web_router import canonical_url

logger = logging.getLogger(__name__)

# The bound on the raw tool-call argument string. It must exceed the largest write payload
# (`MAX_WRITE_CONTENT_CHARS`, 200k) even when every character is JSON-escaped. The old 16,000-character
# limit rejected a single real source file before parsing, which is exactly how the LIVE attempt
# lost its TaskDesk: the model's `write_file` became `invalid_arguments`.
MAX_TOOL_ARGUMENT_CHARS = 400_000

# Tools that run a process, so they change files without reporting a digest of what they wrote.
PROCESS_TOOLS = frozenset({"run_python", "run_process", "run_powershell"})

TERMINAL = {"completed", "stopped", "failed", "denied", "interrupted"}
STATES = {
    "search": "searching",
    "fetch": "reading",
    "tor_search": "searching",
    "tor_fetch": "reading",
    "tor_browser": "browser_working",
    "agent": "running_agent",
    "browser": "browser_working",
    "local_fs": "running",
    "local_process": "running",
    "local_info": "running",
    "local_registry": "running",
    "local_service": "running",
    "local_install": "running",
    "local_system": "running",
    "local_git": "running",
}


def public_run(row):
    from .host_protocol import job_state

    metadata = dict(getattr(row, "result_metadata", None) or {})
    metadata.pop("host_args", None)
    payload = {
        key: getattr(row, key)
        for key in (
            "id",
            "chat_id",
            "generation_id",
            "tool_name",
            "provider",
            "risk_level",
            "status",
            "started_at",
            "finished_at",
            "cancelled_at",
            "input_summary",
            "input_digest",
            "cost_estimate",
            "cost_actual",
            "provider_run_id",
            "error_code",
            "origin",
            "assigned_device_id",
        )
        if hasattr(row, key)
    }
    payload["state"] = job_state(row)
    payload["result_metadata"] = metadata
    # The category the dialog offers to remember ("commands", "python", …). Derived here so a run
    # shown to the user can be described without a second lookup.
    from .permissions import category_of_name

    payload["category"] = category_of_name(row.tool_name, "", row.risk_level)
    return payload


def public_job(row):
    payload = public_run(row)
    payload["host_args"] = (row.result_metadata or {}).get("host_args") or {}
    # The lease id travels only to the paired device polling for work, never to the UI: it binds
    # the device's result delivery to the claim it was granted.
    payload["claim_id"] = getattr(row, "claim_id", None)
    return payload


def public_source(row):
    return {
        key: getattr(row, key)
        for key in (
            "id",
            "generation_id",
            "tool_run_id",
            "label",
            "url",
            "final_url",
            "title",
            "excerpt",
            "publisher",
            "published_at",
            "fetched_at",
            "searched_at",
            "rank",
            "provider",
            "etag",
            "last_modified",
            "channel",
            "authority",
            "canonical_url",
            "kind",
            "details",
        )
        if hasattr(row, key)
    }


def _run_row(db: Session, run_id: str) -> ToolRun:
    """Load a tool run the executor just created in this same request."""
    row = db.get(ToolRun, run_id)
    if row is None:  # pragma: no cover - create_run commits the row before any read
        raise RuntimeError("tool run missing")
    return row


def _task_scratch(context) -> str:
    """The Alex-owned scratch directory of this task, if it has one.

    It lives under the app data root, is created with the task and removed when the task ends, so
    a helper written there is neither the user's project nor a system change.
    """
    task_id = getattr(context, "task_id", None)
    if not task_id or task_id == "pending":
        return ""
    from .local.scope import scratch_dir

    return scratch_dir(str(task_id), create=False)


def _web_accounting(definition, args, result):
    """What this call asked for and what actually came back.

    The UI needs requested/opened/failed separately: a search that found links has not read a
    single page, and a fetch that asked for three URLs may have opened one. Counting only the
    call makes those two states indistinguishable.
    """
    if definition.capability not in {"search", "fetch", "tor_search", "tor_fetch"}:
        return None
    return {
        "requested": len(getattr(args, "urls", None) or []),
        "opened": len(getattr(result, "sources", None) or []),
        "failed": len(getattr(result, "errors", None) or []),
    }


def reconcile_tools():
    from .host_protocol import PRESERVED_ON_RESTART
    from .local.continue_task import recover_orphaned_tasks
    from .local.task import recover_interrupted

    # A restart leaves any actively driven task without its driver. Recover those FIRST:
    # recover_interrupted() below marks every non-terminal task INTERRUPTED, and once a task was
    # INTERRUPTED the orphan recovery (which scans active phases only) could no longer see it.
    # That ordering left the 1.2.16 controlled-restart task parked as INTERRUPTED, so the queue
    # monitor never continued it. A recovered task becomes READY with auto_continue, keeps its
    # workspace lock and is claimed by the queue monitor; recover_interrupted() skips it.
    recovered: list[str] = []
    try:
        recovered = recover_orphaned_tasks()
        if recovered:
            logger.info("recovered_orphaned_tasks count=%s", len(recovered))
    except Exception as error:  # noqa: BLE001 - recovery must never abort startup
        logger.warning(
            "orphan_task_recovery_failed type=%s detail=%s",
            type(error).__name__,
            str(error)[:200],
        )

    with SessionLocal() as db:
        # A backend restart must not discard a host job whose side effect may already have run: the
        # claimed/started/result_awaiting_ack/unknown rows are preserved so the host can still
        # deliver (or explicitly decline) the result. Only runs that never left the backend are
        # failed, so nothing is silently re-planned around a live claim.
        db.execute(
            update(ToolRun)
            .where(ToolRun.status.not_in(TERMINAL | PRESERVED_ON_RESTART))
            .values(status="failed", finished_at=now(), error_code="backend_interrupted")
        )
        db.commit()
    recover_interrupted()
    return recovered


Emit = Callable[[str, Any], Awaitable[None]]


@dataclass
class ExecutionContext:
    user_id: str
    chat_id: str
    generation_id: str | None
    limits: object
    emit: Emit
    mode: str = "auto"
    computer_mode: str = "off"
    tor_enabled: bool = False
    tor_mode: str = "off"
    explicit: bool = False
    secrets: tuple = ()
    resolver: object = None
    run_id: str | None = None
    # The counters of the last refused call. A refused call is not a broken tool; the numbers
    # let the task state name the exact budget that ran out.
    limit_hit: dict = field(default_factory=dict)
    settings: object = None
    source_count: int = 0
    web_source_count: int = 0
    tor_source_count: int = 0
    sources: list = field(default_factory=list)
    preview: dict = field(default_factory=dict)
    action_fingerprint: str | None = None
    origin: str = "model"
    assigned_device_id: str | None = None
    host_online: bool = False
    web_search_done: bool = False
    web_fetch_done: bool = False
    tor_search_done: bool = False
    tor_fetch_done: bool = False
    tor_browser_done: bool = False
    tor_browser_navigated: bool = False
    seen_canonical: set = field(default_factory=set)
    tor_visited: set = field(default_factory=set)
    tor_visited_hosts: set = field(default_factory=set)
    tor_candidates: list = field(default_factory=list)
    tor_queries: list = field(default_factory=list)
    # The pages this turn has already asked for, and how many bounded research batches it spent.
    # A continuation reads the *next* sources instead of re-fetching the same three URLs.
    research_fetched: set = field(default_factory=set)
    research_batches: int = 0
    user_prompt: str = ""
    network_route: str = ""
    workspace: object = None
    task_id: str | None = None
    files_changed: int = 0
    task_commands: list = field(default_factory=list)
    coding_task: bool = False
    autonomous: bool = False
    resume_task_id: str | None = None
    task_title: str = ""
    completed_digests: list = field(default_factory=list)
    # `(tool, args_digest) -> result_digest` for read-only observations this task already made.
    # Repeating an identical observation that returned the identical result is not new evidence;
    # sending the full payload again is pure prefill cost (a live Notepad run sent the same UIA
    # tree five times, ~5 500 characters each).
    observation_digests: dict = field(default_factory=dict)
    # The tool transcript of a task that was interrupted by a model outage. Restored on resume
    # so a completed tool call is never executed twice for lack of its result.
    resume_transcript: list = field(default_factory=list)
    # The tool messages produced by this turn (including a restored transcript), so a background
    # resume can answer from them instead of from a prompt that never saw the tool output.
    tool_transcript: list = field(default_factory=list)
    llm_retry_at: str | None = None
    llm_retry_since: str | None = None
    # A background resume generates its answer before the task is concluded.
    defer_conclusion: bool = False
    resuming: bool = False
    skip_final_stream: bool = False
    task_halt: str | None = None
    # Tools that already succeeded in this turn. A planner stall after real work must still
    # produce an answer (and must never look like the whole task failed).
    completed_tool_calls: int = 0
    # The planner went silent, but the tool phase had already done real work: the final answer is
    # attempted in this same turn, and the task is concluded only after it exists.
    final_after_halt: bool = False
    # Provenance of the model turn that proposed the call now being executed. Set by the
    # orchestrator from what the provider reported, never by a tool.
    model_provenance: dict = field(default_factory=dict)
    current_tool_call_id: str = ""
    provenance_step: int = 0
    # How many times this turn has been shown its unfinished obligations. Bounded so an impossible
    # obligation ends as FAILED instead of a loop that spends money on the same reminder.
    promise_reminders: int = 0
    # Consecutive turns that executed only reads whose content the task already had. Two of them
    # mean the model is re-reading instead of producing, and the working set is sent again.
    stall_rounds: int = 0
    # The browser equivalent, kept separate: a coding stall and a browser no-op must not spend one
    # another's budget. `browser_progress` resets it whenever the browser goal actually advances.
    browser_reminders: int = 0
    browser_progress: str = ""

    async def progress(self, **values):
        # Providers pass only documented, allowlisted metadata, never raw responses.
        allowed = {
            k: v
            for k, v in values.items()
            if k
            in {
                "provider_run_id",
                "steps",
                "supplier_state",
                "supplier_stop_confirmed",
                "budget_enforcement",
                "event_kind",
                "session_id",
                "estimated_provider_cost",
            }
        }
        with SessionLocal() as db:
            row = db.get(ToolRun, self.run_id)
            if row:
                run_id_value = allowed.get("provider_run_id")
                if run_id_value:
                    row.provider_run_id = sanitized(str(run_id_value), self.secrets, 160)
                    allowed = {k: v for k, v in allowed.items() if k != "provider_run_id"}
                row.result_metadata = {**row.result_metadata, **allowed}
                db.commit()
                if self.task_id and allowed.get("event_kind"):
                    from .local.journal import append_event
                    from .models import LocalTask
                    from .tinyfish.budget import load_budget, store_budget

                    mapped = {
                        "STARTED": "TINYFISH_AGENT_STARTED",
                        "PROGRESS": "TINYFISH_AGENT_STEP",
                        "COMPLETE": "TINYFISH_AGENT_COMPLETED",
                        "CANCELLED": "TINYFISH_AGENT_CANCELLED",
                        "BROWSER_STARTED": "TINYFISH_BROWSER_STARTED",
                        "BROWSER_CONNECTED": "TINYFISH_BROWSER_CONNECTED",
                        "BROWSER_CLOSED": "TINYFISH_BROWSER_CLOSED",
                    }.get(str(allowed.get("event_kind")))
                    if mapped:
                        stored_run = row.provider_run_id or run_id_value
                        append_event(
                            db,
                            self.task_id,
                            mapped,
                            {
                                "steps": allowed.get("steps"),
                                "run": stored_run,
                                "session": allowed.get("session_id"),
                            },
                            self.secrets,
                        )
                        task = db.get(LocalTask, self.task_id)
                        if task:
                            budget = load_budget(task.checkpoint)
                            if mapped == "TINYFISH_AGENT_STARTED" and stored_run:
                                budget.active_agent_run_id = str(stored_run)[:160]
                            if mapped in {"TINYFISH_AGENT_COMPLETED", "TINYFISH_AGENT_CANCELLED"}:
                                budget.active_agent_run_id = ""
                            if mapped == "TINYFISH_BROWSER_STARTED":
                                budget.active_browser_session_id = str(
                                    allowed.get("session_id") or stored_run or ""
                                )[:160]
                            if mapped == "TINYFISH_BROWSER_CLOSED":
                                budget.active_browser_session_id = ""
                            task.checkpoint = store_budget(task.checkpoint, budget)
                        db.commit()
                await self.emit("tool", public_run(row))


class ToolExecutor:
    def __init__(self, registry, policy=None):
        self.registry = registry
        self.policy = policy or ToolPolicy()

    @staticmethod
    def _local_browser(definition, context) -> bool:
        """A browser call that will run on local Chromium, not a paid supplier.

        The registry cost class is static, but the actual provider is not: with no TinyFish key
        (or an explicit local request) the same `web_browser` call launches local Chromium. It
        must not reserve the paid daily budget, or the model is told `daily_budget` after a few
        retries even though no supplier was called.
        """
        if definition.provider != "tinyfish" or definition.capability != "browser":
            return False
        import os

        from ..config import get_settings

        if os.environ.get("ALEX_BROWSER_LOCAL") == "1":
            return True
        return not bool(get_settings().tinyfish_api_key.get_secret_value())

    def _run_metadata(self, definition, args, context, reservation):
        metadata = {"origin": getattr(context, "origin", "model") or "model"}
        channel = network_channel(definition)
        if channel:
            metadata["network"] = channel
        if reservation:
            metadata.update(reserved_budget=reservation, budget_enforcement="local_soft")
        if definition.provider == "local_device":
            metadata["host_args"] = args.model_dump(mode="json")
        return metadata

    def _preflight_tinyfish(self, definition, args, context):
        if not getattr(context, "task_id", None):
            return
        from ..config import get_settings
        from .local.journal import append_event
        from .local.task import LocalTaskController
        from .tinyfish.budget import load_budget, preflight_agent, preflight_browser

        settings = get_settings()
        prefs = getattr(context, "settings", None)
        with SessionLocal() as db:
            row = LocalTaskController()._row(db, context)
            if not row:
                return
            budget = load_budget(row.checkpoint)
            try:
                if definition.capability == "agent":
                    preflight_agent(budget, settings, prefs, requested_steps=1)
                elif definition.name == "browser_start" or (
                    definition.name == "web_browser" and getattr(args, "operation", "open") == "open"
                ):
                    if not budget.active_browser_session_id:
                        preflight_browser(budget, settings, prefs, requested_minutes=1)
            except ToolError as error:
                if error.code == "run_budget":
                    append_event(
                        db,
                        row.id,
                        "BUDGET_EXHAUSTED",
                        {"tool": definition.name},
                        getattr(context, "secrets", ()),
                    )
                    db.commit()
                raise

    def create_run(self, definition, args, context):
        with SessionLocal() as db:
            # Lock the user's budget across backend processes. SQLite obtains its writer lock
            # before reading the reservation ledger; PostgreSQL uses the user row lock.
            if db.get_bind().dialect.name == "sqlite":
                db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            user = db.scalar(select(User).where(User.id == context.user_id).with_for_update())
            chat = db.get(Chat, context.chat_id)
            message = db.get(Message, context.generation_id) if context.generation_id else None
            if (
                definition.name == "web_browser"
                and str(getattr(args, "operation", "")) == "close"
                and getattr(context, "task_id", None)
            ):
                from .local.browser_goal import unmet as browser_unmet
                from .models import LocalTask

                task_row = db.get(LocalTask, context.task_id)
                goal = (task_row.success_criteria or {}).get("browser") if task_row else None
                if (
                    task_row is not None
                    and goal
                    and task_row.status not in {"FAILED", "COMPLETED", "STOPPED", "CANCELLED"}
                ):
                    outstanding = browser_unmet(task_row.facts or {}, goal)
                    if outstanding:
                        # Closing the page would destroy the only place the goal can still be
                        # completed. Refuse and tell the model exactly what remains.
                        raise ToolError(
                            "browser_goal_incomplete",
                            "browser actions still missing: " + ",".join(outstanding[:6]),
                        )
            if (
                not user
                or not chat
                or chat.user_id != user.id
                or (context.generation_id and (not message or message.chat_id != chat.id))
            ):
                raise ToolError("not_found")
            prefs = preferences(db, user.id)
            decision = self.policy.validate(
                definition,
                prefs,
                mode=context.mode,
                computer_mode=context.computer_mode,
                tor_enabled=context.tor_enabled,
                tor_mode=getattr(context, "tor_mode", "off"),
                network_route=getattr(context, "network_route", "") or "",
                explicit=context.explicit,
                args=args,
                scratch=_task_scratch(context),
                context=context,
            )
            payload_digest_value = digest(args.model_dump(mode="json"), definition.name)
            authorized_by = ""
            if decision == "confirmation_required":
                # A saved rule or the approval of this exact payload for this task may answer the
                # question without a click. Both only downgrade "ask" to "allowed"; the policy
                # above already refused anything that is disabled or out of scope.
                from .permissions import (
                    consume_for_task,
                    covering_rule,
                    touch,
                    workspace_of,
                )

                workspace = workspace_of(context)
                # "Спрашивать каждый раз" keeps the saved rules on record but never applies them:
                # switching the mode is itself an immediate, reversible revocation.
                rules_apply = getattr(prefs, "autonomy_mode", "remember") != "ask"
                rule = (
                    covering_rule(
                        db,
                        user_id=user.id,
                        workspace=workspace,
                        definition=definition,
                        payload=args.model_dump(mode="json"),
                    )
                    if workspace and rules_apply
                    else None
                )
                if rule is not None:
                    decision = "allowed"
                    authorized_by = "rule"
                    touch(db, rule)
                elif context.task_id:
                    from .models import LocalTask

                    task = db.get(LocalTask, context.task_id)
                    if consume_for_task(
                        db,
                        task,
                        tool_name=definition.name,
                        digest_value=payload_digest_value,
                    ):
                        decision = "allowed"
                        authorized_by = "grant"
            reservation = 0
            if definition.cost_class == "paid" and not self._local_browser(definition, context):
                reservation = prefs.agent_run_budget
                midnight = now().replace(hour=0, minute=0, second=0, microsecond=0)
                runs = db.scalars(
                    select(ToolRun).where(ToolRun.user_id == user.id, ToolRun.started_at >= midnight)
                )
                spent = sum(
                    float(
                        r.cost_actual
                        if r.cost_actual is not None
                        else r.cost_estimate
                        if r.cost_estimate is not None
                        else r.result_metadata.get("reserved_budget", 0)
                    )
                    for r in runs
                )
                if spent + reservation > prefs.agent_daily_budget + 1e-9:
                    raise ToolError("daily_budget")
            row = ToolRun(
                user_id=user.id,
                chat_id=chat.id,
                generation_id=context.generation_id,
                tool_name=definition.name,
                provider=definition.provider,
                risk_level=effective_risk(definition, args, context).value,
                origin=getattr(context, "origin", "model") or "model",
                assigned_device_id=context.assigned_device_id,
                input_summary={
                    **input_summary(
                        definition,
                        args,
                        context.secrets,
                        follow=definition.capability == "tor_fetch" and bool(context.tor_fetch_done),
                    ),
                    **context.preview,
                    **(
                        {
                            key: value
                            for key, value in {
                                "task": getattr(context, "task_title", "") or "",
                                "step": getattr(context, "current_step", "") or "",
                            }.items()
                            if value
                        }
                        if getattr(context, "task_id", None)
                        else {}
                    ),
                },
                input_digest=payload_digest_value,
                status="waiting_confirmation" if decision == "confirmation_required" else "planning",
                result_metadata={
                    **self._run_metadata(definition, args, context, reservation),
                    **({"authorized_by": authorized_by} if authorized_by else {}),
                },
                task_id=getattr(context, "task_id", None),
            )
            db.add(row)
            db.flush()
            if decision == "confirmation_required":
                from .confirmation import make_envelope, store_envelope

                store_envelope(
                    row,
                    make_envelope(
                        user_id=user.id,
                        task_id=getattr(context, "task_id", None),
                        tool_name=definition.name,
                        risk_level=row.risk_level,
                        payload=args.model_dump(mode="json"),
                        confirmation_id=row.id,
                    ),
                )
                row.input_digest = (
                    (row.result_metadata or {})
                    .get("confirmation", {})
                    .get("payload_digest", row.input_digest)
                )
            db.commit()
            return row.id, prefs

    async def execute(self, name, arguments, context, origin="model"):
        """Run one tool, mapping database starvation to a typed, retryable tool error.

        A pool checkout that cannot complete is not a tool failure and must never surface as an
        untyped `TimeoutError` that kills the whole turn: one busy device poll used to do exactly
        that. The tool has not run at this point, so the controller may retry the call safely.
        """
        from sqlalchemy.exc import TimeoutError as DatabaseBusy

        try:
            return await self._execute(name, arguments, context, origin)
        except DatabaseBusy as error:
            logger.warning("tool_database_busy tool=%s", name)
            raise ToolError("database_busy") from error

    async def _execute(self, name, arguments, context, origin="model"):
        context.origin = origin
        definition, provider = self.registry.get(name)
        if isinstance(arguments, str):
            if len(arguments) > MAX_TOOL_ARGUMENT_CHARS:
                raise ToolError(
                    "arguments_too_large",
                    f"arguments are {len(arguments)} chars; the limit is "
                    f"{MAX_TOOL_ARGUMENT_CHARS}. Write a smaller file, or create it in "
                    "parts with several calls.",
                )
            try:
                arguments = json.loads(arguments)
            except ValueError as error:
                raise ToolError(
                    "invalid_json",
                    f"arguments are not valid JSON ({getattr(error, 'msg', str(error))}); "
                    "send one JSON object.",
                ) from None
        # The digest describes what the model asked for, not the schema's default values: the
        # provenance journal hashes the parsed call, so the ledger must hash the same material.
        try:
            args = definition.input_model.model_validate(arguments)
        except ValidationError as error:
            fields = ", ".join(
                f"{'.'.join(str(part) for part in item['loc']) or 'arguments'}: {item['msg']}"
                for item in error.errors()[:4]
            )
            too_long = any(item.get("type") == "string_too_long" for item in error.errors())
            if too_long:
                raise ToolError(
                    "content_too_large",
                    f"{fields}. Split the file into smaller writes: create it, then patch or "
                    "append the rest.",
                ) from None
            raise ToolError("invalid_arguments", fields[:500]) from None
        except (ValueError, TypeError):
            raise ToolError("invalid_arguments") from None
        import re

        payload = json.dumps(args.model_dump(mode="json"), ensure_ascii=False)
        if any(secret and secret in payload for secret in context.secrets) or re.search(
            r"(?i)bearer\s+|(?:password|passwd|api[_-]?key|access_token|secret)\s*[:=]", payload
        ):
            raise ToolError("sensitive_arguments")
        digest_value = digest(args.model_dump(mode="json"), definition.name)
        if getattr(context, "network_route", "") == "TOR_ONLY" and (
            definition.capability in {"search", "fetch", "browser", "agent", "research"}
            or definition.name in {"web_search", "web_fetch", "web_browser", "web_agent"}
        ):
            if getattr(context, "task_id", None):
                from .local.journal import append_event
                from .local.task import LocalTaskController

                with SessionLocal() as db:
                    row = LocalTaskController()._row(db, context)
                    if row:
                        append_event(
                            db,
                            row.id,
                            "TOR_ROUTE_VIOLATION_BLOCKED",
                            {"tool": definition.name},
                            getattr(context, "secrets", ()),
                        )
                        db.commit()
            if getattr(context, "explicit", False) or getattr(context, "origin", "") == "explicit":
                # Explicitly invoked, and architecturally unable to use the local Tor route: the
                # answer is typed. It is never quietly sent over the direct network, and never
                # reported as a Tor result.
                raise ToolError("tor_route_unsupported")
            raise ToolError("tor_route_violation_blocked")
        if definition.name in {"git_commit", "git_push"}:
            from .local.plan import looks_like_commit_request, looks_like_push_request

            prompt = getattr(context, "user_prompt", "") or ""
            settings = getattr(context, "settings", None)
            if definition.name == "git_commit" and not (
                looks_like_commit_request(prompt) or getattr(settings, "auto_commit", False)
            ):
                raise ToolError("git_commit_not_requested")
            if definition.name == "git_push" and not (
                looks_like_push_request(prompt) or getattr(settings, "allow_push", False)
            ):
                raise ToolError("git_push_not_requested")
        if getattr(context, "task_id", None) and definition.provider == "local_device":
            from .local.task import LocalTaskController

            with SessionLocal() as db:
                LocalTaskController().preflight(db, context, definition.name, digest_value)
                replay = db.scalar(
                    select(ToolRun).where(
                        ToolRun.task_id == context.task_id,
                        ToolRun.input_digest == digest_value,
                        ToolRun.status == "completed",
                    )
                )
                if replay:
                    hosted = (replay.result_metadata or {}).get("host_result") or {}
                    meta = replay.result_metadata or {}
                    return ToolResult(
                        text=str(hosted.get("text") or meta.get("text") or "already completed"),
                        metadata={
                            key: hosted.get(key, meta.get(key))
                            for key in (
                                "before_sha256",
                                "after_sha256",
                                "exit_code",
                                "files_changed",
                                "conflict",
                                "cwd",
                                "pid",
                                "digest",
                                "sha256",
                                "path",
                                "tool_run_id",
                                "verified_dead",
                            )
                            if hosted.get(key, meta.get(key)) is not None
                        },
                    )
        if definition.provider == "local_device":
            from .local.devices import active_device, public_device
            from .local.provider import _guard_paths
            from .models import PairedDevice

            bound = getattr(context, "assigned_device_id", None)
            if getattr(context, "task_id", None):
                from .models import LocalTask

                with SessionLocal() as db:
                    task = db.get(LocalTask, context.task_id)
                    bound = (task.device_id if task else None) or bound
            # A heartbeat can lapse for a few seconds while the app is busy. A local read must not
            # turn that blink into «host offline» — and an old task's device binding must not
            # shadow the device that is online now. Prefer the bound device while it is alive,
            # otherwise wait a short grace period for the active one.
            device = None
            deadline = time.monotonic() + 8.0
            while True:
                with SessionLocal() as db:
                    prefs = preferences(db, context.user_id)
                    if bound:
                        row = db.get(PairedDevice, bound)
                        if row and public_device(row)["online"]:
                            device = row
                    if device is None:
                        device = active_device(db, context.user_id)
                if device is not None or time.monotonic() >= deadline:
                    break
                await asyncio.sleep(0.25)
            if not device:
                if getattr(context, "task_id", None):
                    from .local.task import LocalTaskController

                    with SessionLocal() as db:
                        LocalTaskController().waiting_device(db, context)
                raise ToolError("host_offline")
            if bound and device.id != bound:
                # The previous device is gone; rebind the task to the live one instead of
                # failing every subsequent call against a stale identifier.
                if getattr(context, "task_id", None):
                    from .models import LocalTask

                    with SessionLocal() as db:
                        task = db.get(LocalTask, context.task_id)
                        if task:
                            task.device_id = device.id
                            db.commit()
            context.assigned_device_id = device.id
            if definition.name in {
                "read_file",
                "write_file",
                "hash_file",
                "patch_file",
                "delete_file",
            } and hasattr(args, "path"):
                from .local.targets import coerce_file_argument, last_file_target

                roots = list(prefs.workspace_roots or [])
                root = roots[0] if roots else ""
                previous = last_file_target(getattr(context, "verified_facts", None)) or getattr(
                    context, "last_file_target", None
                )
                new_path = coerce_file_argument(
                    definition.name,
                    args.path,
                    getattr(context, "user_prompt", "") or "",
                    workspace_root=root,
                    roots=roots,
                    previous_file=previous,
                )
                if new_path != args.path:
                    args = args.model_copy(update={"path": new_path})
            _guard_paths(args, prefs.workspace_roots)
            context.settings = prefs
        try:
            context.limits.consume(definition, args)
        except ToolError as error:
            if error.code in {"page_limit", "search_limit", "tool_limit", "task_runtime_limit"}:
                # A limit without its numbers is indistinguishable from a broken tool. Keep the
                # exact counters so the UI can say what is capped and by how much.
                context.limit_hit = {"code": error.code, **context.limits.snapshot()}
            raise
        context.preview, context.action_fingerprint = {}, None
        if definition.capability == "agent":
            from .tinyfish.classify import classify_agent_goal

            goal = getattr(args, "goal", "") or getattr(args, "query", "")
            classified = classify_agent_goal(goal, getattr(context, "user_prompt", "") or goal)
            if classified.kind != "READ_ONLY":
                raise ToolError("agent_side_effect_not_supported")
        if hasattr(provider, "preview"):
            context.preview = await provider.preview(args, context)
        run_id, prefs = self.create_run(definition, args, context)
        context.run_id, context.settings = run_id, prefs
        started_provider = False
        try:
            budget = context.limits.remaining
            if budget <= 0:
                raise ToolError("task_runtime_limit")
            # One call is bounded by the tool's own timeout. The task budget only caps it when
            # the task is almost over; a zero budget is a typed task outcome above, never an
            # instant per-call timeout.
            async with asyncio.timeout(min(definition.timeout, max(1.0, budget))):
                with SessionLocal() as db:
                    row = _run_row(db, run_id)
                    await context.emit("tool", public_run(row))
                    waiting = row.status == "waiting_confirmation"
                if waiting:
                    from .local.task import LocalTaskController

                    with SessionLocal() as db:
                        LocalTaskController().checkpoint(db, context, "WAITING_CONFIRMATION")
                    await self.wait_confirmation(run_id, context)
                # Revalidate permissions and the immutable payload immediately before execution.
                from .confirmation import consume_if_valid, envelope_of, payload_digest

                execution_payload = args.model_dump(mode="json")
                execution_digest = payload_digest(definition.name, execution_payload)
                with SessionLocal() as db:
                    row = _run_row(db, run_id)
                    fresh = preferences(db, context.user_id)
                    if row.status == "stopped":
                        raise ToolError("cancelled")
                    if waiting:
                        consume_if_valid(
                            db,
                            run_id=run_id,
                            user_id=context.user_id,
                            expected_digest=execution_digest,
                        )
                        row = _run_row(db, run_id)
                    elif row.input_digest != execution_digest:
                        raise ToolError("confirmation_payload_changed")
                    host_args = (row.result_metadata or {}).get("host_args")
                    envelope = envelope_of(row)
                    canonical = envelope.get("canonical_payload")
                    if (
                        host_args is not None
                        and payload_digest(definition.name, host_args) != execution_digest
                    ):
                        raise ToolError("confirmation_payload_changed")
                    if (
                        canonical is not None
                        and payload_digest(definition.name, canonical) != execution_digest
                    ):
                        raise ToolError("confirmation_payload_changed")
                    if canonical is not None:
                        metadata = dict(row.result_metadata or {})
                        metadata["host_args"] = canonical
                        row.result_metadata = metadata
                    # The authorization may have been a saved rule or this task's one-time
                    # grant rather than a click, so "confirmed_at is empty" is not by itself a
                    # refusal. Re-prove the same basis: a rule must still exist and still cover
                    # this tool and workspace; a grant was already bound to this exact payload.
                    basis = str((row.result_metadata or {}).get("authorized_by") or "")
                    authorized = basis == "grant"
                    if basis == "rule":
                        from .permissions import covering_rule, workspace_of

                        workspace = workspace_of(context)
                        authorized = (
                            covering_rule(
                                db,
                                user_id=context.user_id,
                                workspace=workspace,
                                definition=definition,
                                payload=execution_payload,
                            )
                            is not None
                            if workspace and getattr(fresh, "autonomy_mode", "remember") != "ask"
                            else False
                        )
                    if (
                        self.policy.validate(
                            definition,
                            fresh,
                            mode=context.mode,
                            computer_mode=context.computer_mode,
                            tor_enabled=context.tor_enabled,
                            tor_mode=getattr(context, "tor_mode", "off"),
                            network_route=getattr(context, "network_route", "") or "",
                            explicit=context.explicit,
                            confirmed=row.confirmed_at is not None or authorized,
                            args=args,
                            scratch=_task_scratch(context),
                            context=context,
                        )
                        != "allowed"
                    ):
                        raise ToolError("confirmation_required")
                    if definition.cost_class == "paid" and fresh.agent_run_budget < prefs.agent_run_budget:
                        raise ToolError("budget_changed")
                    if definition.cost_class == "paid" and not self._local_browser(
                        definition, context
                    ):
                        midnight = now().replace(hour=0, minute=0, second=0, microsecond=0)
                        ledger = db.scalars(
                            select(ToolRun).where(
                                ToolRun.user_id == context.user_id, ToolRun.started_at >= midnight
                            )
                        ).all()
                        reserved = sum(
                            float(
                                r.cost_actual
                                if r.cost_actual is not None
                                else r.cost_estimate
                                if r.cost_estimate is not None
                                else r.result_metadata.get("reserved_budget", 0)
                            )
                            for r in ledger
                        )
                        if reserved > fresh.agent_daily_budget + 1e-9:
                            raise ToolError("daily_budget")
                    context.settings = fresh
                    if waiting:
                        # The human approval is over; the tool is now really running. Leaving the
                        # task in WAITING_CONFIRMATION made a restart during a long tool look like
                        # "waiting for a click" and recovery kept the parked state instead of
                        # marking the in-flight run INTERRUPTED.
                        from .local.task import LocalTaskController as _ConfirmController

                        _ConfirmController().checkpoint(db, context, "EXECUTING")
                    row.status = (
                        "waiting_host"
                        if definition.provider == "local_device"
                        else STATES.get(definition.capability, "running")
                    )
                    db.commit()
                    await context.emit("tool", public_run(row))
                if (
                    definition.provider == "tinyfish"
                    and definition.cost_class == "paid"
                    and not self._local_browser(definition, context)
                ):
                    self._preflight_tinyfish(definition, args, context)
                if definition.provider == "local_device":
                    await self.wait_host(run_id, context)
                    with SessionLocal() as db:
                        hosted = _run_row(db, run_id)
                        context.preview = {
                            **context.preview,
                            "host_result": (hosted.result_metadata or {}).get("host_result", {}),
                        }
                started_provider = True
                if definition.capability == "tor_fetch":
                    self._guard_tor_fetch(args, context)
                # A process tool can write, delete or rename anything inside the workspace and does
                # not report a digest. Its effect is read from the workspace itself: the before
                # snapshot here, the after snapshot once it returns.
                changes_before = None
                workspace_root = getattr(getattr(context, "workspace", None), "root", None)
                if definition.name in PROCESS_TOOLS:
                    changes_before = workspace_diff.snapshot(workspace_root)
                try:
                    result = await provider.execute(args, context)
                except BaseException:
                    # A process that partly wrote before failing still changed the workspace. The
                    # ledger must not pretend it did not.
                    self._note_process_changes(context, changes_before, workspace_root)
                    raise
                if definition.name in PROCESS_TOOLS:
                    self._note_process_changes(context, changes_before, workspace_root, result=result)
                if definition.name == "install_software" and result.metadata.get("exit_code") != 0:
                    # The host completed delivery. A failing WinGet must not be replayed as success.
                    exit_code = result.metadata.get("exit_code")
                    output = sanitized(result.text, context.secrets).strip()[-250:]
                    scope = "" if args.elevate else " --scope user"
                    raise ToolError(
                        "install_failed",
                        f"WinGet exit_code={exit_code}. {output}\n"
                        "Check installed state first. For a missing package or incompatible installer, "
                        f"verify the ID with winget search and compatibility with winget show{scope} "
                        "--id <ID> --exact before retrying.",
                    )
                if definition.name == "write_file":
                    actual = str((result.metadata or {}).get("after_sha256") or "")
                    if getattr(args, "mode", "overwrite") == "append":
                        # The final file is `old + chunk`, so its digest cannot equal the chunk's.
                        # The host performed the merge atomically and returned the digest of the
                        # file it actually wrote; a missing digest is still a failed write.
                        if not re.fullmatch(r"[0-9a-fA-F]{64}", actual):
                            raise ToolError("write_verification_failed")
                        expected_sha256 = actual
                    else:
                        intended = (getattr(args, "content", "") or "").encode("utf-8")
                        expected_sha256 = hashlib.sha256(intended).hexdigest()
                        if actual != expected_sha256:
                            raise ToolError("write_verification_failed")
                    result.metadata = {
                        **(result.metadata or {}),
                        "expected_sha256": expected_sha256,
                        "actual_sha256": actual,
                        "verified": True,
                        "mode": getattr(args, "mode", "overwrite"),
                        "content_excerpt": (getattr(args, "content", "") or "")[:1500],
                    }
                # chars is lifetime telemetry. The cap applies to one tool response.
                result.text = sanitized(result.text, context.secrets, context.limits.max_chars)
                context.limits.chars += len(result.text)
                self._remember_tor(result, context, definition, args)
                await self.save_sources(result, context, definition)
                if definition.capability == "search":
                    context.web_search_done = True
                if definition.capability == "fetch":
                    context.web_fetch_done = True
                if definition.capability == "tor_search":
                    context.tor_search_done = True
                    query = getattr(args, "query", "")
                    if query:
                        context.tor_queries.append(query)
                if definition.capability == "tor_fetch":
                    context.tor_fetch_done = True
                    if context.limits.tor_fetches > 1:
                        context.limits.tor_follows += 1
                if definition.capability == "tor_browser":
                    context.tor_fetch_done = True
                    context.tor_browser_done = True
                    if getattr(args, "operation", "") == "search":
                        context.tor_search_done = True
                        context.tor_queries.append(args.query)
                    if getattr(args, "operation", "open") in {"click", "navigate"}:
                        context.tor_browser_navigated = True
                accounting = _web_accounting(definition, args, result)
                with SessionLocal() as db:
                    row = _run_row(db, run_id)
                    row.status, row.finished_at = "completed", now()
                    if not row.result_digest:
                        from ..agent.provenance import result_digest as provenance_result_digest

                        row.result_digest = provenance_result_digest(
                            result.text, result.metadata, result.errors
                        )
                    row.cost_actual = (
                        Decimal(str(result.cost_actual)) if result.cost_actual is not None else None
                    )
                    row.cost_estimate = (
                        Decimal(str(result.cost_estimate)) if result.cost_estimate is not None else None
                    )
                    if result.provider_run_id:
                        row.provider_run_id = sanitized(result.provider_run_id, context.secrets, 160)
                    row.result_metadata = {
                        **row.result_metadata,
                        **result.metadata,
                        **({"web": accounting} if accounting else {}),
                        "partial_errors": result.errors[:10],
                    }
                    digest_value = row.input_digest
                    db.commit()
                    await context.emit("tool", public_run(row))
                from .local.task import LocalTaskController
                from .policy import LOCAL_CAPABILITIES

                if definition.capability in LOCAL_CAPABILITIES:
                    LocalTaskController().note_command(
                        context, definition.name, digest_value, result.metadata
                    )
                    status = (
                        "VERIFYING"
                        if definition.name in {"run_python", "run_process", "run_powershell"}
                        else "EXECUTING"
                    )
                    with SessionLocal() as db:
                        LocalTaskController().checkpoint(db, context, status)
                if definition.provider == "tinyfish" and definition.cost_class == "paid":
                    with SessionLocal() as db:
                        LocalTaskController().consume_tinyfish(db, context, definition, result)
                return result
        except BaseException as error:
            cancelled = isinstance(error, asyncio.CancelledError) or (
                isinstance(error, ToolError) and error.code in {"cancelled", "confirmation_denied"}
            )
            code = (
                error.code
                if isinstance(error, ToolError)
                else "task_runtime_limit"
                if isinstance(error, TimeoutError) and context.limits.remaining <= 0
                else "timeout"
                if isinstance(error, TimeoutError)
                else "provider_error"
                if isinstance(error, (AttributeError, TypeError, KeyError))
                else "provider_unavailable"
            )
            with SessionLocal() as db:
                row = db.get(ToolRun, run_id)
                if row:
                    if code == "host_result_unknown":
                        # The effect's outcome is genuinely unknown: keep the honest state instead of
                        # collapsing it into a plain failure that a retry could act on.
                        row.status = "unknown"
                    else:
                        row.status = "stopped" if cancelled else "failed"
                    row.finished_at, row.error_code = now(), code
                    if cancelled:
                        row.cancelled_at = now()
                    if not started_provider:
                        row.result_metadata = {**row.result_metadata, "reserved_budget": 0}
                    if not isinstance(error, ToolError):
                        row.result_metadata = {
                            **row.result_metadata,
                            "exception": f"{type(error).__name__}: {error}"[:300],
                        }
                    db.commit()
                    if not isinstance(error, asyncio.CancelledError):
                        await context.emit("tool", public_run(row))
            if isinstance(error, asyncio.CancelledError):
                raise
            if (
                definition.name == "install_software"
                and isinstance(error, ToolError)
                and code == "install_failed"
            ):
                raise
            raise ToolError(code) from None

    async def wait_confirmation(self, run_id, context):
        # A person may take minutes to answer. The chat stream is the same SSE connection, and a
        # client that sees no event for its read budget closes it: a live acceptance then recorded
        # INTERRUPTED while the task was only waiting for a click. One bounded progress event is
        # enough to keep the turn alive without pretending the tool ran.
        last_notice = time.monotonic()
        while True:
            with SessionLocal() as db:
                row = db.get(ToolRun, run_id)
                if not row or row.user_id != context.user_id or row.status in TERMINAL:
                    raise ToolError("confirmation_denied")
                if row.started_at.replace(tzinfo=timezone.utc) < now() - timedelta(minutes=5):
                    raise ToolError("confirmation_expired")
                if row.status == "approved":
                    return
            if time.monotonic() - last_notice >= 15:
                last_notice = time.monotonic()
                try:
                    await context.emit(
                        "progress",
                        {
                            "state": "waiting_confirmation",
                            "text": "Ожидаю подтверждение действия",
                        },
                    )
                except Exception:  # noqa: BLE001 - a notice is never a reason to fail the wait
                    pass
            await asyncio.sleep(0.25)

    async def wait_host(self, run_id, context):
        from .host_protocol import DELIVERED, UNKNOWN

        offline_since = None
        while True:
            with SessionLocal() as db:
                row = db.get(ToolRun, run_id)
                if not row or row.user_id != context.user_id:
                    raise ToolError("host_offline")
                if row.status == "stopped":
                    raise ToolError("cancelled")
                if row.status == UNKNOWN:
                    # The host could not determine whether its side effect ran. Surfacing a typed
                    # "verify" outcome is the honest answer; the command is never retried here.
                    raise ToolError("host_result_unknown")
                if row.status in TERMINAL:
                    raise ToolError("host_offline")
                from .local.devices import active_device, public_device
                from .models import PairedDevice

                device = db.get(PairedDevice, row.assigned_device_id) if row.assigned_device_id else None
                online = bool(device and public_device(device)["online"])
                if not online and row.assigned_device_id:
                    # The task was bound to a device that has gone away, but the installed app
                    # may have paired a new one. Recover instead of failing an otherwise healthy
                    # local tool against a stale identifier.
                    live = active_device(db, row.user_id)
                    if live is not None and live.id != row.assigned_device_id:
                        row.assigned_device_id = live.id
                        if getattr(context, "task_id", None):
                            from .models import LocalTask as TaskRow

                            task = db.get(TaskRow, context.task_id)
                            if task:
                                task.device_id = live.id
                        db.commit()
                        offline_since = None
                        continue
                if not online:
                    # A heartbeat can miss a beat or two while the app is busy. Absorb that blink
                    # before declaring the host offline; a real outage still ends typed.
                    if offline_since is None:
                        offline_since = time.monotonic()
                        from .local.task import LocalTaskController

                        LocalTaskController().waiting_device(db, context)
                        await context.emit(
                            "task_status",
                            {
                                "state": "WAITING_DEVICE",
                                "code": "host_offline",
                                "task_id": context.task_id,
                            },
                        )
                    elif time.monotonic() - offline_since >= 15.0:
                        raise ToolError("host_offline")
                    await asyncio.sleep(0.25)
                    continue
                offline_since = None
                if getattr(context, "task_id", None) and row.status in {
                    "waiting_host",
                    "claimed",
                    "started",
                }:
                    from .local.machine import WAITING_DEVICE
                    from .local.task import LocalTaskController
                    from .models import LocalTask as TaskRow

                    task = db.get(TaskRow, context.task_id)
                    if task and task.status == WAITING_DEVICE:
                        LocalTaskController().checkpoint(db, context, "EXECUTING")
                timeout_at = now() - timedelta(minutes=5)
                if getattr(context, "autonomous", False):
                    if context.limits.remaining <= 0:
                        raise ToolError("task_runtime_limit")
                elif row.started_at.replace(tzinfo=timezone.utc) < timeout_at:
                    raise ToolError("timeout")
                if row.status in DELIVERED:
                    return
            await asyncio.sleep(0.25)

    async def save_sources(self, result: ToolResult, context, definition):
        if not context.generation_id:
            # A direct tool call has no generation row to attach sources to, but the caller still
            # needs to see what the tool actually returned. Keep them on the result; never invent.
            return
        saved, returned = [], []
        remaining = max(0, context.limits.max_chars - len(result.text or ""))
        channel = "tor" if definition.capability.startswith("tor") else "web"
        kind = "search" if definition.capability in {"search", "tor_search"} else "fetch"
        budget = 3 if kind == "search" else 10
        for source in result.sources[:budget]:
            url = source.get("url", "")
            final_url = source.get("final_url") or url
            if channel == "tor":
                from .tor.urls import validate_tor_url

                try:
                    await validate_tor_url(url)
                    await validate_tor_url(final_url)
                except ToolError:
                    result.errors.append("unsafe_source")
                    continue
            else:
                try:
                    await validate_url(url, context.resolver)
                    await validate_url(final_url, context.resolver)
                except ToolError:
                    result.errors.append("unsafe_source")
                    continue
            key = canonical_url(final_url)
            if not key:
                continue
            available = remaining
            excerpt = sanitized(source.get("excerpt", ""), context.secrets, min(available, 6000))
            if not excerpt and (not available or key in context.seen_canonical):
                continue
            if not excerpt:
                excerpt = sanitized(source.get("title", "") or "browser page", context.secrets, min(available, 400))
            if not excerpt:
                continue
            if key in context.seen_canonical:
                if kind == "fetch":
                    upgraded = self._upgrade_search_source(context, key, excerpt, source, definition)
                    if upgraded:
                        remaining -= len(excerpt)
                        returned.append(upgraded)
                continue
            context.seen_canonical.add(key)
            remaining -= len(excerpt)
            context.limits.chars += len(excerpt)
            if channel == "tor":
                context.tor_source_count += 1
                label = f"T{context.tor_source_count}"
            else:
                context.web_source_count += 1
                label = f"W{context.web_source_count}"
            context.source_count += 1
            row = WebSourceSnapshot(
                user_id=context.user_id,
                generation_id=context.generation_id,
                tool_run_id=context.run_id,
                label=label,
                url=sanitized(url, context.secrets, 2048),
                final_url=sanitized(final_url, context.secrets, 2048),
                title=sanitized(source.get("title", ""), context.secrets, 400),
                excerpt=excerpt,
                publisher=sanitized(source["publisher"], context.secrets, 300)
                if source.get("publisher")
                else None,
                published_at=sanitized(source["published_at"], context.secrets, 80)
                if source.get("published_at")
                else None,
                fetched_at=now() if kind != "search" else None,
                searched_at=now() if kind == "search" else None,
                rank=context.source_count,
                provider=definition.provider,
                etag=sanitized(source["etag"], context.secrets, 300) if source.get("etag") else None,
                last_modified=sanitized(source["last_modified"], context.secrets, 100)
                if source.get("last_modified")
                else None,
                channel=channel,
                authority=source.get("authority"),
                canonical_url=key[:2048],
                kind=kind,
                details=self._source_details(source, channel, kind),
            )
            with SessionLocal() as db:
                db.add(row)
                db.commit()
                public = public_source(row)
                saved.append(public)
                returned.append(public)
        result.sources = returned
        context.sources.extend(saved)

    def _upgrade_search_source(self, context, key, excerpt, source, definition):
        with SessionLocal() as db:
            row = db.scalar(
                select(WebSourceSnapshot).where(
                    WebSourceSnapshot.generation_id == context.generation_id,
                    WebSourceSnapshot.canonical_url == key,
                    WebSourceSnapshot.user_id == context.user_id,
                )
            )
            if not row:
                return None
            previous = row.excerpt or ""
            incoming = sanitized(source.get("url", ""), context.secrets, 2048)
            old_anchor = (row.url or "").partition("#")[2]
            new_anchor = incoming.partition("#")[2]
            if row.kind == "fetch" and new_anchor and new_anchor != old_anchor and previous != excerpt:
                # Two sections of one document count as one source. Most recent evidence first.
                room = min(6000, len(previous) + len(excerpt))
                excerpt = (excerpt[:3500] + "\n\n" + previous)[:room]
            if incoming:
                row.url = incoming
            context.limits.chars += max(0, len(excerpt) - len(previous))
            row.excerpt = excerpt
            row.kind = "fetch"
            row.fetched_at = now()
            row.tool_run_id = context.run_id
            row.provider = definition.provider
            if source.get("title"):
                row.title = sanitized(source.get("title", ""), context.secrets, 400)
            channel = "tor" if definition.capability.startswith("tor") else "web"
            row.details = {**(row.details or {}), **self._source_details(source, channel, "fetch")}
            db.commit()
            public = public_source(row)
        for item in context.sources:
            if item.get("canonical_url") == key or item.get("id") == public["id"]:
                item.update(public)
                break
        return public

    def _source_details(self, source, channel, kind):
        links = source.get("links") or []
        return {
            "transport": "tor" if channel == "tor" else "direct",
            "reachable": bool(source.get("reachable", True)),
            "parent_source": source.get("parent_source"),
            "depth": int(source.get("depth") or (0 if kind == "search" else 1)),
            "search_query": source.get("search_query"),
            "links": links[:40] if source.get("retrieval") == "browser" else links[:20],
            "needs_browser": bool(source.get("needs_browser")),
            "retrieval": source.get("retrieval") or ("http" if channel == "tor" else "direct"),
            "rendered": bool(source.get("rendered")),
            "browser_session_id": source.get("browser_session_id"),
        }

    def _note_process_changes(self, context, before, root, *, result=None):
        """Attribute observed workspace changes to the task ledger.

        Created, modified and deleted paths all count. A finished call carries the number in its
        metadata, where `note_command` already enforces the file budget; a call that raised has no
        result to carry it, so the task row is updated directly — a process that wrote before it
        failed still changed the workspace.
        """
        if before is None or not root:
            return 0
        count = workspace_diff.changed_count(before, workspace_diff.snapshot(root))
        if count <= 0:
            return 0
        if result is not None:
            result.metadata = {
                **(result.metadata or {}),
                "files_changed": count,
                "files_source": "workspace_diff",
            }
            return count
        from .local.task import LocalTaskController

        LocalTaskController().note_files(context, count)
        return count

    def _guard_tor_fetch(self, args, context):
        from .tor.router import blocked_link, normalize_http_url

        kept = []
        for url in list(args.urls):
            key = normalize_http_url(url)
            if blocked_link(url) or not key:
                continue
            if key in context.tor_visited:
                continue
            kept.append(url)
        if not kept:
            raise ToolError("tool_limit")
        args.urls = kept[:3]

    def _remember_tor(self, result, context, definition, args):
        if not definition.capability.startswith("tor"):
            return
        from urllib.parse import urlsplit

        from .tor.router import normalize_http_url
        from .tor.urls import is_onion

        query = getattr(args, "query", None)
        parent_depth = 0
        for url in getattr(args, "urls", []) or []:
            key = normalize_http_url(url)
            for item in context.tor_candidates:
                if normalize_http_url(item.get("url") or "") == key:
                    parent_depth = max(parent_depth, int(item.get("depth") or 0))
                    break
        for source in result.sources or []:
            url = source.get("final_url") or source.get("url") or ""
            key = normalize_http_url(url)
            host = (urlsplit(url).hostname or "").rstrip(".").lower()
            if key and definition.capability in {"tor_fetch", "tor_browser"}:
                context.tor_visited.add(key)
            if host:
                context.tor_visited_hosts.add(host)
            depth = 0 if definition.capability == "tor_search" else max(parent_depth, 1)
            source["depth"] = source.get("depth", depth)
            source["search_query"] = source.get("search_query") or query
            source.setdefault("reachable", "not reachable" not in (source.get("excerpt") or "").lower())
            if definition.capability in {"tor_fetch", "tor_browser"}:
                for item in context.tor_candidates:
                    if normalize_http_url(item.get("url") or "") == key:
                        source["parent_source"] = item.get("parent_source") or source.get("parent_source")
                        break
            for link in source.get("links") or []:
                if len(context.tor_candidates) >= context.limits.max_tor_candidates:
                    break
                link_key = normalize_http_url(link.get("url") or "")
                if not link_key or link_key in context.tor_visited:
                    continue
                context.tor_candidates.append(
                    {
                        **link,
                        "depth": depth + 1,
                        "parent_source": source.get("title") or url,
                        "authority": source.get("authority"),
                    }
                )
            if definition.capability == "tor_search" and is_onion(host):
                context.tor_candidates.append(
                    {
                        "url": key or url,
                        "text": source.get("title") or "",
                        "source_page": url,
                        "is_onion": True,
                        "is_clearnet": False,
                        "same_host": True,
                        "depth": 1,
                        "parent_source": source.get("title") or url,
                        "authority": source.get("authority"),
                    }
                )
