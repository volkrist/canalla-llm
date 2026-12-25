import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select

from ...config import get_settings
from ...models import Chat, now
from ..contracts import ToolError
from ..models import LocalTask, TaskCheckpoint, TaskEvent, TaskStep, ToolRun
from . import machine
from . import status as task_status
from .journal import append_event
from .locks import acquire_write, enqueue_write, owns_write, reconcile_locks, release, waiter_position
from .plan import (
    default_plan,
    is_coding_request,
    looks_like_autonomous,
    looks_like_commit_request,
    looks_like_computer,
    looks_like_file_task,
    looks_like_push_request,
    looks_like_write,
    needs_research,
    revision_steps,
)
from .workspace import workspace_from_settings

STEP_DONE = {"COMPLETED", "SKIPPED", "CANCELLED"}
COMPLETION_NUDGES = 3
WRITE_TOOLS = {"write_file", "patch_file", "create_directory", "copy_file", "move_file", "delete_file"}
# A request that asks to *fix* existing behaviour, as opposed to one that asks to create or build
# something that may already be present. Only the former treats a red baseline with no patch as a
# non-completion.
REPAIR_REQUEST = re.compile(
    r"(?i)(исправ|почини|fix\b|bug\b|падает|падают|failing|broken|неправильно|сломан)"
)


def checkpoint_of(row) -> dict:
    """The task checkpoint, treated as untrusted input.

    A restored backup, a hand-edited row or a future schema can leave a JSON value that is not an
    object. Every reader used `row.checkpoint or {}`, which is only safe for `None`: a string or a
    list got past it and the next `.get` raised, turning a resumable task into a crash. `checkpoint_of`
    makes a corrupt checkpoint mean "nothing was saved yet", which is the honest reading and leaves
    the controller to rebuild from verified facts instead of trusting garbage.
    """
    value = getattr(row, "checkpoint", None)
    return value if isinstance(value, dict) else {}


VERIFY_TOOLS = {
    "run_python",
    "run_process",
    "run_powershell",
    "git_status",
    "git_diff",
    # The independent verifier *is* the generic plan's verification step. Leaving it out meant a
    # task could call it, get VERIFY_PASSED, and still owe the step forever.
    "verify_result",
}
RETRYABLE = {
    "timeout",
    "database_busy",
    "provider_unavailable",
    "provider_timeout",
    "rate_limited",
    "llm_timeout",
    "llm_unavailable",
}


def _project_python() -> str:
    """The interpreter a `run_python` step would use, when this process is one.

    The host resolves `run_python` through `ALEX_PYTHON` (set by the dev and LIVE harnesses) or a
    Python installed on the machine. A packaged backend is `alex-backend.exe`, which must never
    be handed `-m pytest`: the command check is omitted instead of producing a false failure.
    """
    configured = os.environ.get("ALEX_PYTHON") or ""
    if configured and os.path.isfile(configured):
        return configured
    executable = sys.executable or ""
    if os.path.basename(executable).lower().startswith("python"):
        return executable
    return ""


def _tests_root(workspace_root: str) -> str:
    """Where the project's own tests live: the workspace root, or the child that holds them.

    A model that builds `taskdesk/app/__init__.py` with `taskdesk/tests/` runs `pytest` from
    `taskdesk/`, not from the workspace root (the backend is installed editable as `app`, so the
    root run imports the product instead of the project). A forced retest from the wrong
    directory would report a passing suite as an ImportError, so the same choice is made here.
    """
    root = Path(workspace_root)
    if not root.is_dir():
        return workspace_root

    def has_tests(base: Path) -> bool:
        return (base / "tests").is_dir() or any(base.glob("test_*.py"))

    if has_tests(root):
        return str(root)
    skip = {"__pycache__", ".venv", "venv", "node_modules", "data", "dist", "build"}
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith(".") or child.name in skip:
            continue
        if has_tests(child):
            return str(child)
    return str(root)


# A parked WAITING_LLM task is retried automatically with a bounded exponential backoff, and only
# inside a window. The retry resumes a model turn (never a completed tool call), so it cannot
# repeat a file change; the window keeps a genuinely dead session from asking forever.
LLM_RETRY_WINDOW_SECONDS = 30 * 60
LLM_RETRY_MAX_DELAY_SECONDS = 60
# These are compute-readiness states, not model outages: the task waits for the session the user
# is allowed to start, and resumes as soon as it exists (no time-based retry can expire first).
# The set lives with the status derivation so the payload and the wait decision cannot drift.
COMPUTE_WAIT_CODES = task_status.COMPUTE_WAIT_CODES


# A task parked on something the user or the device owns cannot jump to RETRYING: RETRYING means the
# same call will be retried automatically, and nothing here is waiting for a retry. The legal,
# meaningful move after a failed tool from a parked state is back into EXECUTING, where the model
# owns the next step. The state machine already allows it from all four parked states.
PARKED_STATES = {
    machine.WAITING_CONFIRMATION,
    machine.WAITING_DEVICE,
    machine.WAITING_LLM,
    machine.WAITING_WORKSPACE,
}


def llm_retry_delay(attempts: int) -> int:
    return min(LLM_RETRY_MAX_DELAY_SECONDS, 5 * (2 ** min(max(attempts, 0), 4)))


def llm_retry_due(facts: dict, reference: datetime | None = None) -> bool:
    current = reference or now()
    since = (facts or {}).get("llm_retry_since")
    if since:
        try:
            started = datetime.fromisoformat(str(since))
        except ValueError:
            started = None
        if started is not None:
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            if (current - started).total_seconds() >= LLM_RETRY_WINDOW_SECONDS:
                return False
    at = (facts or {}).get("llm_retry_at")
    if not at:
        return True
    try:
        due = datetime.fromisoformat(str(at))
    except ValueError:
        return True
    if due.tzinfo is None:
        due = due.replace(tzinfo=timezone.utc)
    return current >= due


def reset_llm_retry(facts: dict) -> dict:
    payload = dict(facts or {})
    for key in ("llm_retry_at", "llm_retry_since", "llm_retry_attempts"):
        payload.pop(key, None)
    return payload


def _gap_actions(gaps: list[str]) -> list[str]:
    """Turn a controller gap into the concrete next action the model must take."""
    actions: list[str] = []
    for gap in gaps[:8]:
        text = str(gap)
        if text == "editor_menu_save_required":
            actions.append(
                "Open the exact document using run_process (for Windows Notepad: notepad.exe with "
                "the absolute filename as one argument). Wait for its unique window. Perform the "
                "requested UI edits, then window_act invoke name=Save control_type=MenuItem."
            )
        elif text == "editor_readback_required":
            actions.append("Read the same document from disk after the Save action and confirm its contents.")
        elif text.startswith("browser_field:"):
            name = text.split(":", 1)[1]
            actions.append(f"Fill the control named {name} with the exact requested value, then snapshot it.")
        elif text == "browser_submit":
            actions.append(
                "Click the form's submit control (or press Enter inside a field) and wait for a real "
                "submit event or a navigation; a radio/checkbox click is not a submit."
            )
        elif text.startswith("browser_click:"):
            actions.append("Perform the remaining requested click(s) on the named controls.")
        elif text.startswith("browser_result"):
            actions.append(
                "After the submit, take a snapshot of the resulting page and read the confirmation "
                "message it actually shows."
            )
        elif text.startswith("contract_file_missing:"):
            path = text.split(":", 1)[1]
            actions.append(f"Create {path} in the workspace with the requested content.")
        elif text.startswith("contract_file_content:"):
            _, path, needles = (text.split(":", 2) + [""])[:3]
            actions.append(f"Write the required value(s) {needles} into {path}, then read it back.")
        elif text.startswith("contract_directory_missing:"):
            actions.append("Create the missing directory and put the requested output inside it.")
        elif text.startswith("contract_browser"):
            actions.append("Complete the remaining browser deliverable through the browser tools.")
        elif text.startswith("contract_custom_unverified") or text.startswith(
            "contract_outcome_unverified"
        ) or text.startswith("contract_constraint_unverified"):
            actions.append(
                "This requirement has no check the controller can evaluate. Re-declare the goal "
                "contract with a supported check for it: file_exists {path}, file_contains "
                "{path,text}, file_sha256 {path,sha256}, tests_passed, browser_value {target,value}, "
                "answer_contains {text}, command {target}, http_ok {target}, port_open {target}, "
                "db_row {target}. If it is not a requirement the user actually stated, remove it "
                "instead of inventing evidence."
            )
        elif text.startswith("contract_verification_missing"):
            actions.append(
                "The contract declares verification but nothing was independently checked. Run "
                "verify_result against the real result (file, command, port or page) and keep its "
                "evidence."
            )
        elif text.startswith("contract_evidence_missing"):
            actions.append(
                "No recorded verification matches this requirement yet. Run verify_result for it "
                "with the same kind and target; the controller reuses that evidence instead of "
                "asking again."
            )
        elif text == "evidence_failed":
            actions.append(
                "Find the earlier failed verify_result check. Fix its cause and repeat that check "
                "using verify_result with the SAME file or exact original command argv and cwd. "
                "A different command or run_process will not clear it. Do not reinstall the tool "
                "or rewrite the output unless the check demonstrates that they are broken."
            )
        elif text.startswith("contract_evidence_failed"):
            actions.append(
                "The recorded verification for this requirement failed. Fix the cause and re-run "
                "verify_result for the same target."
            )
        elif text.startswith("contract_evidence_value"):
            actions.append(
                "The recorded evidence exists but does not contain the required value. Re-check "
                "the actual output and correct either the work or the requirement."
            )
        elif text.startswith("contract_overflow"):
            actions.append(
                "The contract hit its physical entry bound and part of the assignment was not "
                "recorded. Split the work into subtasks and re-declare the missing part before "
                "finishing."
            )
        elif text.startswith("contract_check_unverified"):
            actions.append(
                "Re-declare this requirement with one of the supported check kinds: file_exists, "
                "file_contains, file_sha256, tests_passed, browser_value, answer_contains."
            )
        elif text.startswith("contract_file_sha256"):
            actions.append(
                "The named file's content does not match the expected digest: restore the required "
                "content, then verify the sha256 again."
            )
        elif text.startswith("contract_file_scope_unknown"):
            actions.append(
                "The deliverable is outside the granted workspace. Produce it inside the workspace "
                "root, or report that this scope was not granted."
            )
        elif text.startswith("contract_answer:"):
            actions.append("Include the requested observed value in the final answer.")
        elif text == "contract_tests_not_verified":
            actions.append("Run the project's own tests and record the real pass/fail result.")
        elif text.startswith("artifact_missing"):
            actions.append("Produce the named missing artifact inside the workspace.")
        elif text in {"tests_not_verified", "verification_required"}:
            actions.append("Run the verification the task requires and record its real output.")
        elif text == "git_not_reviewed":
            actions.append("Run git_diff (and git_status) and review the actual change before finishing.")
        elif text == "no_actions":
            actions.append("Take at least one real action; a text reply alone is not a result.")
        else:
            actions.append(f"Resolve {text} with a real observation, not a prose claim.")
    return actions


class LocalTaskController:
    """Task-level loop on top of ToolOrchestrator. Not a second agent stack."""

    def attach(self, context):
        settings = getattr(context, "settings", None)
        workspace = workspace_from_settings(settings)
        context.workspace = workspace
        context.files_changed = getattr(context, "files_changed", 0)
        context.task_commands = getattr(context, "task_commands", [])
        # Tools the model enabled with `find_tools`; restored from the task's facts on resume.
        context.discovered_tools = list(getattr(context, "discovered_tools", ()) or ())
        prompt = getattr(context, "user_prompt", "") or ""
        context.coding_task = is_coding_request(prompt)
        from ...security_assessment.scope import looks_like_security

        context.security_task = looks_like_security(prompt)
        git_task = looks_like_commit_request(prompt) or looks_like_push_request(prompt)
        context.file_task = looks_like_file_task(prompt)
        context.autonomous = bool(
            getattr(context, "autonomous", False)
            or looks_like_autonomous(prompt)
            or looks_like_computer(prompt)
            or context.file_task
            or context.coding_task
            or context.security_task
            or git_task
        )
        return workspace

    def open(self, db, context):
        prompt = getattr(context, "user_prompt", "") or ""
        from ...security_assessment.scope import looks_like_security

        security = looks_like_security(prompt)
        git_task = looks_like_commit_request(prompt) or looks_like_push_request(prompt)
        file_task = bool(getattr(context, "file_task", False) or looks_like_file_task(prompt))
        autonomous = bool(
            getattr(context, "autonomous", False)
            or looks_like_autonomous(prompt)
            or looks_like_computer(prompt)
            or file_task
            or getattr(context, "coding_task", False)
            or security
            or git_task
        )
        computer = getattr(context, "computer_mode", "off") != "off"
        if not autonomous:
            return None
        workspace = getattr(context, "workspace", None) or workspace_from_settings(context.settings)
        resume_id = getattr(context, "resume_task_id", None)
        if resume_id:
            row = db.get(LocalTask, resume_id)
            if not row or row.user_id != context.user_id:
                raise ToolError("not_found")
            if row.status == machine.PAUSED and not getattr(context, "resuming", False):
                context.task_id = row.id
                context.autonomous = True
                context.task_title = row.title
                return row
            return self._resume_row(db, context, row)
        if getattr(context, "task_id", None):
            existing = db.get(LocalTask, context.task_id)
            if existing and existing.user_id == context.user_id:
                context.task_title = existing.title
                existing.device_id = getattr(context, "assigned_device_id", None) or existing.device_id
                self._bind_runtime(context, existing)
                return existing
        secrets = getattr(context, "secrets", ())
        cfg = get_settings()
        prefs = getattr(context, "settings", None)
        chat = db.get(Chat, context.chat_id) if context.chat_id else None
        write = computer and looks_like_write(prompt)
        computer_only = (
            (looks_like_computer(prompt) or file_task) and not bool(context.coding_task) and not git_task
        )
        from .scope import build_scope

        roots = list(getattr(getattr(context, "settings", None), "workspace_roots", None) or [])
        access_mode = getattr(getattr(context, "settings", None), "access_mode", "workspace")
        allowed_paths = getattr(getattr(context, "settings", None), "allowed_paths", ()) or ()
        preview_scope = build_scope(
            prompt, roots, "pending", access_mode=access_mode, allowed_paths=allowed_paths
        )
        if git_task and workspace.git_root:
            lock_key = workspace.git_root
        elif computer_only and preview_scope.primary_root:
            lock_key = preview_scope.primary_root
        elif computer_only:
            lock_key = f"user:{context.user_id}:computer"
        else:
            lock_key = workspace.root or f"user:{context.user_id}:computer"
        queued = False
        if write:
            from .locks import busy_writer

            if busy_writer(db, lock_key):
                queued = True
        # The task's promise, extracted once and kept as data: it survives compaction and it is
        # what the final review checks, instead of relying on the model's own claim.
        from .obligations import collect as collect_obligations

        obligation_root = (
            getattr(preview_scope, "primary_root", None) or workspace.root or ""
        )
        obligations = (
            collect_obligations(prompt, obligation_root)
            if obligation_root and computer
            else []
        )
        row = LocalTask(
            user_id=context.user_id,
            chat_id=context.chat_id,
            generation_id=context.generation_id,
            project_id=getattr(chat, "project_id", None),
            device_id=getattr(context, "assigned_device_id", None),
            status=machine.CREATED,
            workspace=lock_key[:500],
            title=(prompt[:80] or "Task"),
            original_user_request=prompt[:16000],
            current_phase=machine.PLANNING,
            # The owner's own limits, not a product ceiling. None means "no fixed limit": the
            # column is nullable on purpose and nothing here may substitute a number for it.
            tool_budget=getattr(prefs, "task_max_tools", None),
            runtime_budget=getattr(prefs, "task_max_seconds", None),
            file_change_budget=getattr(prefs, "task_max_files", None),
            retry_budget=cfg.tools_task_max_retries,
            success_criteria=self._criteria(prompt, context.coding_task, needs_research(prompt)),
            facts={"obligations": obligations} if obligations else {},
            verification={},
            checkpoint={
                "workspace": workspace.root,
                "git_root": workspace.git_root,
                "changed_files": [],
                "commands": [],
                "test_results": [],
                "digests_completed": [],
                "owned_processes": [],
                "owned_browser": False,
                "test_command": list(workspace.test_command),
                "test_via": workspace.test_via,
            },
        )
        db.add(row)
        db.flush()
        if write and not queued:
            try:
                acquire_write(db, context.user_id, lock_key, row.id)
            except ToolError:
                queued = True
        if write and queued:
            enqueue_write(db, context.user_id, lock_key, row.id)
            facts = dict(row.facts or {})
            facts["waiting_workspace"] = True
            row.facts = facts
        extra = _git_snapshot(workspace.git_root)
        if extra:
            row.checkpoint = {**checkpoint_of(row), **extra}
        machine.transition(row, machine.PLANNING)
        lowered = prompt.lower()
        steps = default_plan(
            prompt,
            coding=bool(context.coding_task) or is_coding_request(prompt),
            research=needs_research(prompt),
            tor=getattr(context, "tor_mode", "off") != "off" and ("tor" in lowered or ".onion" in lowered),
            security=security,
        )
        self._store_plan(db, row, steps)
        if security:
            row.success_criteria = {
                **(row.success_criteria or {}),
                "security": [
                    "Scope is authorized and limited to the allowed workspace",
                    "Dependency advisories were checked for the exact versions",
                    "Every finding records file, line and evidence",
                    "The assessment was re-run after the last change",
                    "No high-risk finding remains open",
                ],
            }
        if queued:
            machine.transition(row, machine.WAITING_WORKSPACE)
        else:
            machine.transition(row, machine.READY)
        row.updated_at = now()
        append_event(db, row.id, "TASK_CREATED", {"title": row.title}, secrets)
        append_event(
            db, row.id, "PLAN_CREATED", {"revision": row.plan_revision, "steps": len(steps)}, secrets
        )
        if write and not queued:
            append_event(db, row.id, "WORKSPACE_LOCK_ACQUIRED", {"workspace": lock_key}, secrets)
        if queued:
            append_event(db, row.id, "WAITING_WORKSPACE", {"workspace": lock_key}, secrets)
        db.commit()
        context.task_id = row.id
        context.autonomous = autonomous
        context.task_title = row.title
        from .scope import build_scope

        scope = build_scope(prompt, roots, row.id, access_mode=access_mode, allowed_paths=allowed_paths)
        context.task_scope = scope
        facts = dict(row.facts or {})
        facts["scope"] = {
            "primary_root": scope.primary_root,
            "scratch": scope.scratch,
            "access_mode": scope.access_mode,
            "allowed_paths": list(allowed_paths),
        }
        facts["autonomy"] = "HIGH"
        facts["research_depth"] = "DEEP"
        row.facts = facts
        db.commit()
        self._bind_runtime(context, row)
        if queued:
            context.skip_final_stream = True
            context.task_halt = "waiting_workspace"
        return row

    def _resume_row(self, db, context, row):
        secrets = getattr(context, "secrets", ())
        row.pause_requested = False
        row.stop_requested = False
        row.generation_id = context.generation_id
        row.device_id = getattr(context, "assigned_device_id", None) or row.device_id
        facts = dict(row.facts or {})
        facts.pop("promoted_from_queue", None)
        if row.status == machine.WAITING_WORKSPACE:
            if owns_write(db, row.workspace, row.id):
                machine.transition(row, machine.RECOVERING)
                machine.transition(row, machine.READY)
            else:
                context.skip_final_stream = True
                context.task_halt = "waiting_workspace"
                row.facts = facts
                db.commit()
                context.task_id = row.id
                context.autonomous = True
                context.task_title = row.title
                return row
        elif row.status in {
            machine.INTERRUPTED,
            machine.PAUSED,
            machine.WAITING_LLM,
            machine.WAITING_DEVICE,
            machine.STOPPED,
            machine.FAILED,
        }:
            facts["task_continuation"] = True
            if row.status != machine.PAUSED:
                machine.transition(row, machine.RECOVERING)
            machine.transition(row, machine.READY)
        row.facts = facts
        row.updated_at = now()
        append_event(db, row.id, "RESUMED", {"from": row.current_phase}, secrets)
        db.commit()
        context.task_id = row.id
        context.autonomous = True
        context.task_title = row.title
        context.files_changed = row.files_changed
        context.task_commands = list(checkpoint_of(row).get("commands") or [])
        context.completed_digests = list(checkpoint_of(row).get("digests_completed") or [])
        self._bind_runtime(context, row)
        return row

    def _bind_runtime(self, context, row):
        from .scope import build_scope

        facts = row.facts or {}
        roots = list(getattr(getattr(context, "settings", None), "workspace_roots", None) or [])
        access_mode = getattr(getattr(context, "settings", None), "access_mode", "workspace")
        allowed_paths = getattr(getattr(context, "settings", None), "allowed_paths", ()) or ()
        scope = build_scope(
            row.original_user_request or getattr(context, "user_prompt", "") or "",
            roots,
            row.id,
            access_mode=access_mode,
            allowed_paths=allowed_paths,
        )
        stored = facts.get("scope") or {}
        if stored.get("access_mode"):
            scope.access_mode = stored["access_mode"]
        if stored.get("primary_root"):
            scope.primary_root = stored["primary_root"]
        if stored.get("scratch"):
            scope.scratch = stored["scratch"]
        context.task_scope = scope
        # A resumed task keeps its budget accounting. Starting the counter at zero made a task that
        # had already run 37 tools report 37 even after it ran 39 more: the row kept `max(old, new)`
        # of two partial counts, and the journal held 76 calls against a reported 37.
        limits = getattr(context, "limits", None)
        if limits is not None:
            limits.calls = max(int(getattr(limits, "calls", 0) or 0), int(row.tool_calls_used or 0))
            context.completed_tool_calls = max(
                int(getattr(context, "completed_tool_calls", 0) or 0), int(row.tool_calls_used or 0)
            )
        from .targets import last_file_target

        context.verified_facts = facts
        context.discovered_tools = list(facts.get("discovered_tools") or [])
        transcript = checkpoint_of(row).get("tool_transcript")
        context.resume_transcript = list(transcript) if isinstance(transcript, list) else []
        context.llm_retry_at = facts.get("llm_retry_at")
        context.llm_retry_since = facts.get("llm_retry_since")
        context.last_file_target = last_file_target(facts) or self.previous_file_target(
            row.user_id, row.chat_id
        )
        owned = list(checkpoint_of(row).get("owned_processes") or [])
        if owned:
            context.owned_process = owned[-1]
        else:
            context.owned_process = self.last_owned_process(row.user_id)

    def save_transcript(self, db, context, transcript):
        """Keep the tool transcript of an unfinished task across a model outage.

        The in-memory planning list is lost when a turn parks on `llm_unavailable`; without this
        the resumed model only sees verified facts and may repeat a completed call. Messages are
        already sanitized by the orchestrator; the per-message cap keeps the checkpoint bounded.
        """
        from ..security import sanitized

        row = self._row(db, context)
        if not row:
            return
        secrets = getattr(context, "secrets", ())
        items = []
        for message in transcript or []:
            if not isinstance(message, dict) or message.get("role") == "system":
                continue
            # The per-turn state message is generated again on every request. Saving it would
            # freeze one turn's snapshot into the resumed transcript, so the model would read a
            # stale list of gaps next to the live one.
            if str(message.get("content") or "").startswith("CURRENT TASK STATE (authoritative"):
                continue
            entry = {"role": message.get("role")}
            content = message.get("content")
            if isinstance(content, str):
                # The per-turn live state is appended to the newest message for the request and
                # removed afterwards. A transcript saved while that scope is active must keep the
                # real message, not a frozen copy of one turn's state.
                marker = "\n\nCURRENT TASK STATE (authoritative"
                if marker in content:
                    content = content.split(marker, 1)[0]
                entry["content"] = sanitized(content, secrets, 6000)
            calls = message.get("tool_calls")
            if isinstance(calls, list) and calls:
                kept = []
                for call in calls[:4]:
                    if not isinstance(call, dict):
                        continue
                    function = call.get("function")
                    if isinstance(function, dict):
                        function = {
                            **function,
                            "arguments": sanitized(function.get("arguments") or "", secrets, 6000),
                        }
                    kept.append({**call, "function": function})
                entry["tool_calls"] = kept
            if message.get("tool_call_id"):
                entry["tool_call_id"] = str(message["tool_call_id"])[:80]
            items.append(entry)
        checkpoint = dict(checkpoint_of(row))
        checkpoint["tool_transcript"] = items[-24:]
        row.checkpoint = checkpoint
        db.commit()

    def clear_transcript(self, db, context):
        """A finished turn needs no recovery transcript; a successful model call resets retries."""
        row = self._row(db, context)
        if not row:
            return
        checkpoint = dict(checkpoint_of(row))
        checkpoint.pop("tool_transcript", None)
        row.checkpoint = checkpoint
        row.facts = reset_llm_retry(row.facts or {})
        db.commit()

    def last_owned_process(self, user_id: str):
        from ...database import SessionLocal

        with SessionLocal() as db:
            rows = db.scalars(
                select(LocalTask)
                .where(LocalTask.user_id == user_id)
                .order_by(LocalTask.updated_at.desc())
                .limit(8)
            ).all()
            for row in rows:
                owned = list(checkpoint_of(row).get("owned_processes") or [])
                if owned:
                    return owned[-1]
        return None

    def previous_file_target(self, user_id: str, chat_id: str | None = None):
        from ...database import SessionLocal
        from .targets import last_file_target

        with SessionLocal() as db:
            query = select(LocalTask).where(LocalTask.user_id == user_id)
            if chat_id:
                query = query.where(LocalTask.chat_id == chat_id)
            rows = db.scalars(query.order_by(LocalTask.updated_at.desc()).limit(8)).all()
            for row in rows:
                path = last_file_target(row.facts)
                if path:
                    return path
        return None

    def _store_plan(self, db, row, steps, revision=1):
        row.plan_revision = revision
        # Whether this plan contains a step whose whole point is verification. A task that
        # changed files and never verified anything cannot be called complete (`final_review`
        # and `_goal_satisfied` both read this flag).
        facts = dict(row.facts or {})
        facts["plan_has_verification"] = any(bool(item.get("verification_required")) for item in steps)
        row.facts = facts
        for index, item in enumerate(steps):
            db.add(
                TaskStep(
                    task_id=row.id,
                    position=index,
                    title=item["title"][:200],
                    description=item.get("description") or "",
                    status=item.get("status") or "PENDING",
                    tool_category=item.get("tool_category") or "",
                    depends_on=item.get("depends_on") or [],
                    max_attempts=int(item.get("max_attempts") or 3),
                    verification_required=bool(item.get("verification_required")),
                    key=item.get("key") or "",
                )
            )

    def _criteria(self, prompt, coding, research):
        from .browser_goal import goal_from_prompt

        items = []
        browser = goal_from_prompt(prompt)
        if browser:
            items.extend([item for item in browser.get("criteria") or [] if item])
        if not items:
            # "The request was addressed" proved nothing: it is a sentence the controller could
            # not check, and a task was closed on it after one of two fields was filled. A
            # fallback criterion names what this controller can actually observe.
            items.append("Every concrete output the user named exists and was verified")
        if coding:
            items.extend(
                [
                    "All affected tests pass",
                    "No uncommitted unintended changes",
                    "Final git status and git diff reviewed",
                ]
            )
        if research:
            items.append("Claims are backed by collected sources")
        return {"all": items, "prompt": prompt[:500], "browser": browser}

    def note_files(self, context, count, *, enforce_limit: bool = False):
        """Add files a process actually changed to the task's own counter.

        Used when a tool has no result metadata to carry the number (it raised after writing). The
        budget is enforced by `note_command` on the success path; here a boolean decides, because
        raising a limit error would mask the failure that is already in flight.
        """
        files = int(count or 0)
        if files <= 0:
            return
        context.files_changed = getattr(context, "files_changed", 0) + files
        limits = getattr(context, "limits", None)
        maximum = getattr(limits, "max_files_changed", 20)
        if enforce_limit and maximum and context.files_changed > maximum:
            raise ToolError("task_file_limit")
        task_id = getattr(context, "task_id", None)
        if not task_id:
            return
        from ...database import SessionLocal

        with SessionLocal() as db:
            row = db.get(LocalTask, task_id)
            if row and row.user_id == getattr(context, "user_id", None):
                row.files_changed = context.files_changed
                db.commit()

    def note_command(self, context, name, digest_value, metadata=None):
        commands = getattr(context, "task_commands", None)
        if commands is None:
            context.task_commands = commands = []
        commands.append({"tool": name, "digest": digest_value})
        files = int((metadata or {}).get("files_changed") or 0)
        if name in WRITE_TOOLS and not files:
            files = 1 if (metadata or {}).get("after_sha256") else 0
        context.files_changed = getattr(context, "files_changed", 0) + files
        limits = context.limits
        maximum = getattr(limits, "max_files_changed", 20)
        if maximum and context.files_changed > maximum:
            raise ToolError("task_file_limit")
        task_id = getattr(context, "task_id", None)
        if task_id:
            completed = getattr(context, "completed_digests", None)
            if completed is None:
                context.completed_digests = completed = []
            if digest_value and digest_value not in completed:
                completed.append(digest_value)

    def checkpoint(self, db, context, status="EXECUTING"):
        task_id = getattr(context, "task_id", None)
        if not task_id:
            return
        row = db.get(LocalTask, task_id)
        if not row or row.user_id != context.user_id:
            return
        if row.status not in machine.TERMINAL:
            machine.transition(row, status)
        self._refresh_checkpoint(db, context, row)
        row.updated_at = now()
        db.commit()

    def _refresh_checkpoint(self, db, context, row):
        runs = []
        if context.generation_id or row.id:
            query = select(ToolRun).where(ToolRun.user_id == context.user_id)
            if row.id:
                query = query.where(
                    (ToolRun.task_id == row.id) | (ToolRun.generation_id == context.generation_id)
                )
            runs = [
                {
                    "tool": item.tool_name,
                    "status": item.status,
                    "digest": item.input_digest,
                    "path": (item.input_summary or {}).get("target")
                    or (item.input_summary or {}).get("path"),
                    "before": (item.result_metadata or {}).get("before_sha256"),
                    "after": (item.result_metadata or {}).get("after_sha256"),
                    "exit_code": (item.result_metadata or {}).get("exit_code"),
                }
                for item in db.scalars(query)
            ]
        elapsed = 0
        if row.started_at:
            started = row.started_at
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            elapsed = int(max(0, (now() - started).total_seconds()))
        row.elapsed_runtime = elapsed
        row.tool_calls_used = max(
            row.tool_calls_used,
            int(getattr(context.limits, "calls", 0)),
            # The journal is the source of truth: a tool that completed is a tool that was used,
            # whatever the per-context counter believed.
            int(getattr(context, "completed_tool_calls", 0) or 0),
        )
        row.files_changed = getattr(context, "files_changed", row.files_changed)
        row.generation_id = context.generation_id or row.generation_id
        completed = [
            item["digest"] for item in runs if item.get("status") == "completed" and item.get("digest")
        ]
        row.checkpoint = {
            **checkpoint_of(row),
            "changed_files": [item for item in runs if item.get("before") or item.get("after")],
            "commands": list(getattr(context, "task_commands", [])),
            "files_changed": row.files_changed,
            "digests_completed": completed,
            "git_root": getattr(getattr(context, "workspace", None), "git_root", None),
        }
        snapshot = TaskCheckpoint(
            task_id=row.id,
            plan_revision=row.plan_revision,
            current_step=row.current_step or "",
            completed_steps=[step.key for step in self.steps(db, row.id) if step.status == "COMPLETED"],
            workspace_state={
                "workspace": row.workspace,
                "git_head": checkpoint_of(row).get("git_head"),
                "changed_files": checkpoint_of(row).get("changed_files"),
            },
            verification=row.verification or {},
        )
        db.add(snapshot)
        append_event(
            db, row.id, "CHECKPOINT_CREATED", {"status": row.status}, getattr(context, "secrets", ())
        )

    def finish(self, db, context, status="COMPLETED"):
        task_id = getattr(context, "task_id", None)
        if not task_id:
            return
        row = db.get(LocalTask, task_id)
        if not row or row.user_id != context.user_id:
            return
        if row.status in machine.TERMINAL:
            # Two finish paths exist (the tool loop and the answer stream, and a resumed process can
            # race the one that died). A second call must not add a second completion event: the
            # user gets one result, not two "готово". A conflicting request is recorded, never
            # allowed to rewrite a verdict that was already reached.
            if row.status != status:
                append_event(
                    db,
                    row.id,
                    "FINISH_IGNORED",
                    {"current": row.status, "requested": status},
                    getattr(context, "secrets", ()),
                )
                db.commit()
            return
        if row.status not in machine.TERMINAL:
            try:
                machine.transition(row, status)
            except ToolError:
                row.status = status
                row.current_phase = status
                row.finished_at = now()
        row.updated_at = now()
        kind = "COMPLETED" if status == "COMPLETED" else "FAILED" if status == "FAILED" else "STOPPED"
        append_event(db, row.id, kind, {"status": status}, getattr(context, "secrets", ()))
        if status in machine.TERMINAL:
            promoted = release(db, row.id)
            if promoted:
                from .continue_task import mark_auto_continue

                mark_auto_continue(promoted)
                if context is not None:
                    context.promoted_task_id = promoted.id
        from .scope import cleanup_scratch

        cleanup_scratch(row.id)
        db.commit()

    def steps(self, db, task_id):
        return db.scalars(
            select(TaskStep).where(TaskStep.task_id == task_id).order_by(TaskStep.position, TaskStep.id)
        ).all()

    def events(self, db, task_id, limit: int | None = 80):
        from ..models import TaskEvent

        query = (
            select(TaskEvent)
            .where(TaskEvent.task_id == task_id)
            .order_by(TaskEvent.created_at.desc(), TaskEvent.id.desc())
        )
        if limit is not None:
            query = query.limit(limit)
        return db.scalars(query).all()

    def blocked(self, context) -> str | None:
        task_id = getattr(context, "task_id", None)
        if not task_id:
            return None
        from ...database import SessionLocal

        with SessionLocal() as db:
            row = db.get(LocalTask, task_id)
            if not row:
                return None
            if row.stop_requested or row.status in {machine.STOPPING, machine.STOPPED}:
                return "task_stopped"
            if row.pause_requested or row.status == machine.PAUSED:
                return "task_paused"
            if row.status == machine.WAITING_WORKSPACE:
                return "waiting_workspace"
            if row.status == machine.WAITING_LLM:
                return "llm_unavailable"
            if row.status == machine.WAITING_DEVICE:
                return "host_offline"
            cfg = get_settings()
            # The owner's limit, then whatever hard bound this turn carries. Unlimited is a
            # sentinel here, not a product number: a per-generation bound still applies.
            call_ceiling = row.tool_budget if row.tool_budget is not None else 10**9
            hard = int(getattr(context.limits, "hard_max_calls", 0) or call_ceiling)
            if row.tool_calls_used >= min(call_ceiling, hard):
                return "task_budget"
            elapsed = 0
            if row.started_at:
                started = row.started_at
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                elapsed = int(max(0, (now() - started).total_seconds()))
            if row.runtime_budget is not None and elapsed >= row.runtime_budget:
                return "task_runtime_limit"
            if row.file_change_budget is not None and row.files_changed >= row.file_change_budget:
                return "task_file_limit"
            from ..policy import WebSettings
            from ..tinyfish.budget import exhausted

            prefs = getattr(context, "settings", None) or WebSettings()
            if exhausted(checkpoint_of(row), cfg, prefs):
                return "task_budget"
        return None

    def preflight(self, db, context, name, digest_value):
        row = self._row(db, context)
        if not row:
            return
        code = self.blocked(context)
        if code:
            if code == "task_paused":
                self.pause(db, context)
            elif code == "task_stopped":
                self.stop(db, context)
            elif code in {"task_budget", "task_runtime_limit", "task_file_limit"}:
                row.last_error = code
                machine.transition(row, machine.FAILED)
                append_event(db, row.id, "BUDGET_EXHAUSTED", {"code": code}, getattr(context, "secrets", ()))
                release(db, row.id)
                db.commit()
            raise ToolError(code)
        same = [
            item
            for item in checkpoint_of(row).get("commands") or []
            if item.get("digest") == digest_value and item.get("tool") == name
        ]
        if len(same) >= get_settings().tools_task_max_same_payload + 1:
            raise ToolError("task_budget")
        prompt = row.original_user_request or getattr(context, "user_prompt", "") or ""
        settings = getattr(context, "settings", None)
        if name == "git_commit":
            if not (looks_like_commit_request(prompt) or getattr(settings, "auto_commit", False)):
                raise ToolError("git_commit_not_requested")
            if getattr(context, "coding_task", False):
                verification = row.verification or {}
                if verification.get("tests") != "passed" or not verification.get("git_reviewed"):
                    raise ToolError("git_commit_unverified")
        if name == "git_push":
            if not (looks_like_push_request(prompt) or getattr(settings, "allow_push", False)):
                raise ToolError("git_push_not_requested")
            if getattr(context, "coding_task", False):
                verification = row.verification or {}
                if verification.get("tests") != "passed" or not verification.get("git_reviewed"):
                    raise ToolError("git_push_unverified")

    def _observe_transition(self, db, row, dest, *, secrets=(), reason=""):
        """Move the task if the machine allows it; never turn a refusal into a dead turn.

        `observe_tool` runs *after* a tool failed, and the task may be in a state that has no
        edge to the state a plain failure implies — a retryable timeout arriving while the task
        waits for a confirmation is exactly that. The refusal used to escape as
        `invalid_task_transition` and kill the generation (T4 LIVE, 2026-11-11); the honest
        outcome is to keep the state the task is really in and record why it did not move.
        """
        from . import machine

        try:
            machine.transition(row, dest)
            return True
        except ToolError as error:
            if error.code != "invalid_task_transition":
                raise
            append_event(
                db,
                row.id,
                "TRANSITION_REJECTED",
                {"from": row.status, "to": dest, "error": reason},
                secrets,
            )
            return False

    def observe_tool(self, db, context, name, output, error=None, arguments=None):
        row = self._row(db, context)
        if not row:
            return
        secrets = getattr(context, "secrets", ())
        row.tool_calls_used = max(
            row.tool_calls_used,
            int(getattr(context.limits, "calls", 0)),
            # The journal is the source of truth: a tool that completed is a tool that was used,
            # whatever the per-context counter believed.
            int(getattr(context, "completed_tool_calls", 0) or 0),
        )
        meta = (output or {}).get("metadata") or {}
        if name in WRITE_TOOLS and (meta.get("after_sha256") or meta.get("files_changed")):
            append_event(
                db, row.id, "FILE_CHANGED", {"tool": name, "path": str(meta.get("path") or "")[:200]}, secrets
            )
            from .security_flow import mark_dirty_row

            mark_dirty_row(row)
        if error == "conflict":
            facts = dict(row.facts or {})
            retries = int(facts.get("conflict_retries") or 0) + 1
            facts["conflict_retries"] = retries
            facts["conflict_path"] = str((arguments or {}).get("path") or meta.get("path") or "")
            row.facts = facts
            row.last_error = "conflict"
            append_event(db, row.id, "CONFLICT", {"tool": name, "retries": retries}, secrets)
            self._advance_step(db, row, name, failed=True, summary="conflict: re-read before patching")
            if retries <= 3 and facts.get("conflict_path"):
                self._observe_transition(db, row, machine.INSPECTING, secrets=secrets, reason="conflict")
            else:
                self._observe_transition(db, row, machine.CONFLICT, secrets=secrets, reason="conflict")
        elif error:
            if error in {"page_limit", "search_limit", "tool_limit", "task_runtime_limit"}:
                facts = dict(row.facts or {})
                facts["last_limit"] = getattr(context, "limit_hit", None) or {"code": error}
                row.facts = facts
            if name == "web_browser":
                from .facts import from_tool as facts_from_tool

                row.facts = facts_from_tool(
                    row.facts or {},
                    name,
                    {"error": error, "metadata": meta, "text": ""},
                    arguments or {},
                    getattr(context, "run_id", None),
                )
            append_event(db, row.id, "TOOL_COMPLETED", {"tool": name, "error": error}, secrets)
            if error in RETRYABLE:
                row.retry_count += 1
                append_event(db, row.id, "RETRY", {"tool": name, "error": error}, secrets)
                if row.retry_count >= row.retry_budget:
                    row.last_error = error
                    if self._observe_transition(db, row, machine.FAILED, secrets=secrets, reason=error):
                        release(db, row.id)
                else:
                    target = machine.EXECUTING if row.status in PARKED_STATES else machine.RETRYING
                    self._observe_transition(db, row, target, secrets=secrets, reason=error)
            elif error == "confirmation_required":
                self._observe_transition(db, row, machine.WAITING_CONFIRMATION, secrets=secrets, reason=error)
                append_event(db, row.id, "CONFIRMATION_REQUESTED", {"tool": name}, secrets)
            elif error == "host_offline":
                self.waiting_device(db, context)
            elif error == "workspace_scope":
                from .facts import bump_metric

                row.facts = bump_metric(row.facts, "workspace_scope_violations_blocked")
                self._advance_step(db, row, name, failed=True, summary=error)
            else:
                self._advance_step(db, row, name, failed=True, summary=error)
        else:
            append_event(db, row.id, "TOOL_COMPLETED", {"tool": name}, secrets)
            self._capture_facts(row, name, output, arguments=arguments, context=context)
            self._advance_step(
                db, row, name, failed=False, summary=str((output or {}).get("text") or "")[:200]
            )
            phase = machine.VERIFYING if name in VERIFY_TOOLS else machine.EXECUTING
            if name in {"web_search", "web_fetch", "tor_search", "tor_fetch", "tor_browser"}:
                phase = machine.RESEARCHING
            elif name in {"list_directory", "read_file", "search_code"}:
                phase = machine.INSPECTING
            if row.status not in machine.TERMINAL | {
                machine.PAUSED,
                machine.WAITING_CONFIRMATION,
                machine.WAITING_DEVICE,
                machine.WAITING_LLM,
                machine.WAITING_WORKSPACE,
            }:
                self._observe_transition(db, row, phase, secrets=secrets, reason="success")
        row.updated_at = now()
        db.commit()

    def _capture_facts(self, row, name, output, arguments=None, context=None):
        from .facts import bump_metric, from_tool

        facts = from_tool(
            row.facts or {}, name, output or {}, arguments or {}, getattr(context, "run_id", None)
        )
        meta = (output or {}).get("metadata") or {}
        text = str((output or {}).get("text") or "")
        args = arguments if isinstance(arguments, dict) else {}
        learned = facts.get("application_learned") or {}
        if learned and not (output or {}).get("error"):
            if (name == "run_process" and meta.get("exit_code") == 0
                    and str(args.get("executable") or "").casefold() == str(learned.get("program")).casefold()
                    and not any(str(a).lower() in {"--help", "-h", "--version", "/?"} for a in args.get("argv", []))):
                facts["application_used"] = True
            if (name == "window_act" and meta.get("ok") and learned.get("pid")
                    and (meta.get("gui_window") or {}).get("process_id") == learned["pid"]
                    and args.get("action") not in {"focus", "close_window", "expand"}):
                facts["application_used"] = True
        purpose = str(args.get("purpose") or "")
        argv = " ".join(str(item) for item in (args.get("argv") or []))
        testish = bool(
            re.search(
                r"(?i)(pytest|unittest|cargo test|npm test|go test|verify project tests)",
                f"{purpose} {argv}",
            )
            or "-m pytest" in argv
        )
        if (
            meta.get("exit_code") is not None
            and name in {"run_python", "run_process", "run_powershell"}
            and testish
        ):
            facts["last_exit_code"] = meta.get("exit_code")
            facts["tests_passed"] = meta.get("exit_code") == 0
            if facts.get("baseline_tests") is None:
                facts["baseline_tests"] = facts["tests_passed"]
            facts["verification_stale"] = False
        spec = facts.get("output_spec")
        if spec and name in WRITE_TOOLS:
            facts.pop("checked_digest", None)
            facts.pop("output_process", None)
        if (spec and name in {"run_python", "run_process", "run_powershell"}
                and meta.get("exit_code") == 0 and not testish):
            root = (facts.get("scope") or {}).get("primary_root")
            if root and (Path(root) / spec["dest"]).is_file():
                facts["output_process"] = str(getattr(context, "run_id", None) or "")
        failures = (output or {}).get("failures") or []
        if failures:
            facts["last_failures"] = failures[:8]
        if meta.get("after_sha256"):
            facts.setdefault("file_hashes", {})
            path = str(meta.get("path") or "")
            if path:
                facts["file_hashes"][path] = meta.get("after_sha256")
        if name == "git_status":
            facts["git_status"] = text[:400]
        if name == "git_diff":
            facts["git_diff_seen"] = True
        if (output or {}).get("sources"):
            facts["source_count"] = facts.get("source_count", 0) + len(output["sources"])
        facts = bump_metric(facts, "tool_calls_total")
        facts = bump_metric(
            facts, "tool_calls_success" if not (output or {}).get("error") else "tool_calls_failed"
        )
        facts = bump_metric(facts, "verified_facts", 0)
        facts["verified_facts"] = len(facts.get("verified") or [])
        row.facts = facts
        pid = meta.get("pid")
        if not pid:
            match = re.search(r"pid=(\d+)", text)
            pid = int(match.group(1)) if match else None
        run_id = meta.get("tool_run_id") or getattr(context, "run_id", None)
        if pid or (run_id and name in {"run_python", "run_process", "run_powershell"}):
            checkpoint = dict(checkpoint_of(row))
            owned = list(checkpoint.get("owned_processes") or [])
            owned.append({"pid": pid, "tool_run_id": run_id, "started_by_alex": True})
            checkpoint["owned_processes"] = owned[-8:]
            row.checkpoint = checkpoint
            if context is not None:
                context.owned_process = owned[-1]
        if name in WRITE_TOOLS:
            # A coding task's exit code is invalidated by an edit. A research/file task has no
            # suite to invalidate, but it still owes a fresh check of what it wrote, so the
            # write marks the obligation through `verification_stale` without claiming the
            # project tests failed.
            if getattr(context, "coding_task", False):
                facts["tests_passed"] = False
            facts["verification_stale"] = True
            # A verification that predates the last edit does not describe the workspace any
            # more, so the controller owes a fresh independent check before it closes.
            facts["verification_recorded"] = False
            facts.pop("conflict_path", None)
        # Reading back a file whose digest we recorded is a real verification of the write; a
        # passing `verify_result` is one for whatever it checked. Without this, a resumed task
        # stayed "stale" after its own verification and could never close honestly.
        if name == "read_file":
            path = str(meta.get("path") or "")
            digest = meta.get("sha256") or meta.get("before_sha256")
            if path and digest and digest == (facts.get("file_hashes") or {}).get(path):
                facts["verification_stale"] = False
        verify_failed = False
        if name == "verify_result" and not (output or {}).get("error"):
            verify_failed = "verification_failed" in ((output or {}).get("errors") or [])
            # Only a passing independent check retires the obligation. The old code cleared
            # `verification_stale` even when the check itself failed, which let a failed
            # verification look like the fresh check the controller was waiting for.
            facts["verification_stale"] = verify_failed
            if verify_failed:
                facts["verification_recorded"] = False
            else:
                facts["verification_recorded"] = True
        row.facts = facts
        verification = dict(row.verification or {})
        if facts.get("verification_stale"):
            verification["tests"] = "stale" if getattr(context, "coding_task", False) else "not_applicable"
        elif facts.get("tests_passed"):
            verification["tests"] = "passed"
        elif facts.get("last_exit_code") not in (None, 0) and testish:
            verification["tests"] = "failed"
        elif name == "verify_result" and not verify_failed:
            # A non-coding task that has just passed its own deliverable check has no test
            # status to report; `not_applicable` is the honest value, not a lingering `stale`.
            verification["tests"] = "not_applicable"
        if facts.get("git_diff_seen"):
            verification["git_reviewed"] = True
        row.verification = verification

    def _advance_step(self, db, row, name, failed, summary):
        steps = self.steps(db, row.id)
        current = next((step for step in steps if step.status == "RUNNING"), None)
        if current is None:
            current = next((step for step in steps if step.status in {"PENDING", "WAITING"}), None)
            if current:
                current.status = "RUNNING"
                current.started_at = now()
                current.attempts += 1
                row.current_step = current.key or current.title
                append_event(db, row.id, "STEP_STARTED", {"step": current.title})
        if current is None:
            return
        current.result_summary = (summary or "")[:500]
        category = current.tool_category
        mapped = {
            "local_fs": name in WRITE_TOOLS | {"list_directory", "read_file", "search_code", "search_files"},
            "local_git": name.startswith("git_"),
            "local_process": name in {"run_python", "run_process", "run_powershell"},
            "search": name in {"web_search", "tor_search"},
            "fetch": name in {"web_fetch", "tor_fetch", "tor_browser"},
            "tor_search": name.startswith("tor_"),
            "verify": name in VERIFY_TOOLS,
            "plan": True,
            "execute": True,
        }
        # A failure may only fail a step the tool actually belongs to. A policy-issued search is
        # an auxiliary lookup: a real build died because `web_search` found nothing for the task
        # prompt while the "Inspect the workspace" step was current, and the controller failed
        # that step and then the whole task. `plan` and `execute` stay generic by design; `verify`
        # does not, so an unrelated failure cannot fail a verification step.
        belongs = bool(mapped.get(category)) or category in {"plan", "execute"}
        if failed:
            if not belongs:
                return
            if current.attempts >= current.max_attempts:
                current.status = "FAILED"
                current.finished_at = now()
                append_event(db, row.id, "STEP_FAILED", {"step": current.title})
            else:
                current.status = "WAITING"
            return
        if mapped.get(category) or category in {"plan", "execute", "verify"}:
            if (
                name in WRITE_TOOLS
                and category == "local_fs"
                and current.key in {"inspect", "diagnose", "discover"}
            ):
                return
            if name in {"list_directory", "read_file"} and current.key == "fix":
                return
            current.status = "COMPLETED"
            current.finished_at = now()
            append_event(db, row.id, "STEP_COMPLETED", {"step": current.title})

    def pending_promises(self, context) -> list[str]:
        """Obligations the task promised and has not produced yet.

        Read by the planner loop when the model stops calling tools: the work continues with a
        reminder that names the missing files, instead of failing a task that is one write away.
        Empty when the task has no promise, no root, or does not use the computer.
        """
        task_id = getattr(context, "task_id", None)
        if not task_id:
            return []
        from app.database import SessionLocal

        from .obligations import unmet as unmet_obligations

        with SessionLocal() as db:
            row = db.get(LocalTask, task_id)
            if not row or row.status in machine.TERMINAL:
                return []
            facts = row.facts or {}
            obligations = facts.get("obligations") or []
            root = str((facts.get("scope") or {}).get("primary_root") or "")
            if not obligations or not root:
                return []
            return unmet_obligations(
                obligations,
                root,
                request=str(row.original_user_request or getattr(context, "user_prompt", "") or ""),
                facts=facts,
                verification=row.verification or {},
            )

    def workset(self, context, *, limit: int = 64, per_item: int = 400) -> list[dict]:
        """The inputs this task has already read, newest read per path.

        The model's own tool results are the working set. Compaction is allowed to forget the raw
        transcript; it is not allowed to force a re-read of data the task already collected. This
        is the durable form of that data (path, digest, bounded excerpt), read from `facts`.
        """
        task_id = getattr(context, "task_id", None)
        if not task_id:
            return []
        from app.database import SessionLocal

        with SessionLocal() as db:
            row = db.get(LocalTask, task_id)
            if not row:
                return []
            verified = list((row.facts or {}).get("verified") or [])
        latest: dict[str, dict] = {}
        for item in verified:
            if item.get("kind") != "FILE_READ" or not item.get("path"):
                continue
            latest[str(item["path"]).casefold()] = {
                "path": item.get("path"),
                "sha256": item.get("sha256") or "",
                "excerpt": str(item.get("content_excerpt") or "")[:per_item],
            }
        return list(latest.values())[-limit:]

    def workset_paths(self, context) -> set[str]:
        return {str(item["path"]).casefold() for item in self.workset(context, limit=200)}

    def next_forced_action(self, context):
        task_id = getattr(context, "task_id", None)
        if not task_id or not getattr(context, "autonomous", False):
            return None
        workspace = getattr(context, "workspace", None)
        if not workspace or not workspace.root:
            return None
        from app.database import SessionLocal

        with SessionLocal() as db:
            row = db.get(LocalTask, task_id)
            if not row or row.status in machine.TERMINAL | {
                machine.PAUSED,
                machine.STOPPED,
                machine.WAITING_DEVICE,
                machine.WAITING_LLM,
                machine.WAITING_CONFIRMATION,
                machine.WAITING_WORKSPACE,
                machine.CONFLICT,
            }:
                return None
            facts = row.facts or {}
            command = list(checkpoint_of(row).get("test_command") or workspace.test_command)
            via = checkpoint_of(row).get("test_via") or workspace.test_via
            commands = checkpoint_of(row).get("commands") or []
            last_tool = commands[-1]["tool"] if commands else ""
            tests_ok = facts.get("tests_passed") is True and (row.verification or {}).get("tests") == "passed"
            if (
                context.coding_task
                and tests_ok
                and not facts.get("verification_recorded")
                and not (row.verification or {}).get("agent")
                and last_tool != "verify_result"
            ):
                # A green suite is necessary, not sufficient: the acceptance contract requires an
                # *independent* verifier. This runs before the `computer_mode` guard because the
                # verifier is a backend check, not a device action: a task with Computer off still
                # owes it, and that guard used to make it unreachable.
                checks = self._acceptance_checks(row, workspace)
                if checks:
                    return (
                        "verify_result",
                        {
                            "checks": checks,
                            "purpose": "Independent verification of the deliverable",
                        },
                    )
            if getattr(context, "computer_mode", "off") == "off":
                return None
            # A coding task whose suite is green still owes a review of the final diff. The model
            # may stop after `git_status`; the controller runs the one read that proves the change.
            if (
                context.coding_task
                and tests_ok
                and self._has_git_workspace(row)
                and not (row.verification or {}).get("git_reviewed")
                and last_tool != "git_diff"
            ):
                return ("git_diff", {"purpose": "Review the final diff before completion"})
            conflict_path = (facts or {}).get("conflict_path")
            if conflict_path and int(facts.get("conflict_retries") or 0) <= 3 and last_tool != "read_file":
                return (
                    "read_file",
                    {"path": conflict_path, "purpose": "reread current file after stale patch"},
                )
            write_tools = {"write_file", "patch_file", "create_directory"}
            if not context.coding_task and facts.get("verification_stale"):
                # A research/file task has no suite to run, but the deliverables it wrote still
                # need a fresh independent check. Re-derive the checks from the newest digest of
                # each written file: a stale SHA is never reused, and a check that already failed
                # is never reported as the pass the controller is waiting for.
                checks: list[dict] = []
                seen: set[str] = set()
                # The task's own scratch directory is Alex-owned and removed when the task ends.
                # A helper written there is not a deliverable, and the verifier's own workspace
                # policy refuses it. Re-verifying it produced two CHECK_REFUSED rows that kept a
                # finished task from completing while its real artefacts had already passed.
                from .scope import scratch_dir

                scratch = scratch_dir(str(row.id), create=False).lower()
                for item in reversed(facts.get("verified") or []):
                    if item.get("kind") not in {"FILE_CREATED", "FILE_WRITTEN"}:
                        continue
                    path = str(item.get("path") or "")
                    if not path or path in seen:
                        continue
                    if scratch and os.path.normcase(os.path.abspath(path)).startswith(scratch):
                        continue
                    seen.add(path)
                    checks.append({"kind": "file_exists", "target": path, "min_bytes": 1})
                    digest = str(item.get("after_sha") or item.get("expected_sha256") or "")
                    if digest:
                        checks.append({"kind": "file_sha256", "target": path, "expected": digest})
                    if len(checks) >= 12:
                        break
                if checks and (last_tool != "verify_result" or not facts.get("verification_recorded")):
                    return (
                        "verify_result",
                        {
                            "checks": checks,
                            "purpose": "Re-verify written deliverables after the last change",
                        },
                    )
            if context.coding_task and not tests_ok:
                if last_tool in {"run_python", "run_process"}:
                    return None
                tested = any(item.get("tool") in {"run_python", "run_process"} for item in commands)
                # A write after the last test makes the verification stale even when the model
                # then only lists or reads files. Deciding this on `last_tool` alone ended a live
                # LA run right after its final edit: the plan still had a re-test step, nothing
                # forced it, and the controller closed the task as `verification_required`.
                stale = (
                    bool(facts.get("verification_stale")) or (row.verification or {}).get("tests") == "stale"
                )
                if tested and last_tool not in write_tools and not stale:
                    return None
                if via == "run_python":
                    return (
                        "run_python",
                        {
                            "argv": command,
                            "cwd": _tests_root(workspace.root),
                            "purpose": "Verify project tests",
                        },
                    )
                return (
                    "run_process",
                    {
                        "executable": command[0],
                        "argv": command[1:],
                        "cwd": _tests_root(workspace.root),
                        "purpose": "Verify project tests",
                    },
                )
            if (
                context.coding_task
                and tests_ok
                and not facts.get("git_diff_seen")
                and self._has_git_workspace(row)
            ):
                if last_tool != "git_status":
                    return ("git_status", {"cwd": workspace.root, "purpose": "Final git review"})
                return ("git_diff", {"cwd": workspace.root, "purpose": "Final git review"})
            # A green suite is a claim, not a verification. A paid LIVE run closed as COMPLETED
            # after writing, running and serving the app while provenance stayed
            # INCOMPLETE_TRACE, because the model never called `verify_result` and nothing else
            # owed that step. The controller now forces it once, with checks derived from what
            # the task actually wrote; a later edit clears the flag and owes it again.
            if context.coding_task and tests_ok and not facts.get("verification_recorded"):
                checks = self._acceptance_checks(row, workspace)
                if checks:
                    return (
                        "verify_result",
                        {"checks": checks, "purpose": "Independent acceptance check"},
                    )
        return None

    def _acceptance_checks(self, row, workspace) -> list[dict]:
        """The independent checks a finished build owes, from the workspace itself.

        Only facts the controller already holds are used: the files whose digest it recorded and
        the project's own test command. Nothing is invented, and nothing is read from the model's
        answer. When no interpreter can be resolved (a packaged backend is not a `python.exe`),
        the command check is omitted rather than faked.
        """
        facts = row.facts or {}
        checks: list[dict] = []
        for path in list((facts.get("file_hashes") or {}).keys())[:12]:
            if os.path.isabs(path):
                checks.append({"kind": "file_exists", "target": path, "min_bytes": 1})
        command = list(checkpoint_of(row).get("test_command") or workspace.test_command)
        via = checkpoint_of(row).get("test_via") or workspace.test_via
        if command and workspace.root:
            cwd = _tests_root(workspace.root)
            if via == "run_python":
                python = _project_python()
                if python:
                    checks.append(
                        {
                            "kind": "command",
                            "target": " ".join(command),
                            "argv": [python, *command],
                            "cwd": cwd,
                            "exit_code": 0,
                            "timeout": 300,
                        }
                    )
            else:
                checks.append(
                    {
                        "kind": "command",
                        "target": " ".join(command),
                        "argv": command,
                        "cwd": cwd,
                        "exit_code": 0,
                        "timeout": 300,
                    }
                )
        return checks

    def maybe_revise_plan(self, db, context):
        row = self._row(db, context)
        if not row:
            return
        facts = row.facts or {}
        if (
            facts.get("last_progress_error") == "no_progress"
            and checkpoint_of(row).get("revised_for") != "no_progress"
        ):
            from .facts import bump_metric

            row.facts = bump_metric(facts, "replans")
            row.plan_revision += 1
            row.checkpoint = {**checkpoint_of(row), "revised_for": "no_progress"}
            append_event(
                db,
                row.id,
                "PLAN_UPDATED",
                {"revision": row.plan_revision, "reason": "no_progress"},
                getattr(context, "secrets", ()),
            )
            db.commit()
            facts = row.facts or {}
        if not getattr(context, "coding_task", False):
            return
        last = (checkpoint_of(row).get("commands") or [])[-1:]
        if not last or last[0].get("tool") not in {"run_python", "run_process"}:
            return
        if facts.get("tests_passed") is False and facts.get("last_failures"):
            signature = str(facts["last_failures"][:1])
            if checkpoint_of(row).get("revised_for") == signature:
                return
            # The owner's own revision limit; None means no fixed limit. A stalled task is still
            # detected by the progress checks, which is the real safety net.
            revision_limit = getattr(getattr(context, "settings", None), "task_max_plan_revisions", None)
            if revision_limit is not None and row.plan_revision >= revision_limit:
                return
            extra = revision_steps(str(facts["last_failures"][:1]))
            start = len(self.steps(db, row.id))
            row.plan_revision += 1
            row.checkpoint = {**checkpoint_of(row), "revised_for": signature}
            for index, item in enumerate(extra):
                db.add(
                    TaskStep(
                        task_id=row.id,
                        position=start + index,
                        title=item["title"],
                        description=item["description"],
                        status="PENDING",
                        tool_category=item["tool_category"],
                        depends_on=[],
                        verification_required=item.get("verification_required") or False,
                        key=item["key"],
                    )
                )
            append_event(
                db, row.id, "PLAN_UPDATED", {"revision": row.plan_revision}, getattr(context, "secrets", ())
            )
            db.commit()

    def pause(self, db, context=None, task=None, user_id=None):
        row = task or self._row(db, context)
        if not row:
            return None
        if user_id and row.user_id != user_id:
            raise ToolError("not_found")
        row.pause_requested = True
        if row.status == machine.WAITING_WORKSPACE:
            append_event(db, row.id, "PAUSED", {"queued": True})
            row.updated_at = now()
            db.commit()
            return row
        if row.status not in machine.TERMINAL:
            machine.transition(row, machine.PAUSED)
        append_event(db, row.id, "PAUSED", {})
        row.updated_at = now()
        db.commit()
        return row

    def resume(self, db, task, user_id, context=None):
        if task.user_id != user_id:
            raise ToolError("not_found")
        task.pause_requested = False
        task.stop_requested = False
        changed = False
        if task.status == machine.WAITING_WORKSPACE:
            if owns_write(db, task.workspace, task.id):
                machine.transition(task, machine.RECOVERING)
                machine.transition(task, machine.READY)
                changed = True
        elif task.status in {
            machine.PAUSED,
            machine.INTERRUPTED,
            machine.STOPPED,
            machine.WAITING_LLM,
            machine.WAITING_DEVICE,
            machine.WAITING_USER,
            machine.FAILED,
        }:
            if task.status in {
                machine.STOPPED,
                machine.INTERRUPTED,
                machine.WAITING_LLM,
                machine.WAITING_DEVICE,
                machine.WAITING_USER,
                machine.FAILED,
            }:
                machine.transition(task, machine.RECOVERING)
            machine.transition(task, machine.READY)
            changed = True
        # A resume of a task that is not resumable (already COMPLETED, already READY, still
        # waiting for its workspace lock) is a no-op. Recording RESUMED for it made the journal
        # claim work that never restarted — the second click of a double-pressed button, or a
        # stale window re-sending the request.
        if changed:
            facts = dict(task.facts or {})
            facts.pop("waiting_device_since", None)
            task.facts = facts
            append_event(db, task.id, "RESUMED", {})
        task.updated_at = now()
        db.commit()
        return task

    def stop(self, db, context=None, task=None, user_id=None):
        row = task or self._row(db, context)
        if not row:
            return None
        if user_id and row.user_id != user_id:
            raise ToolError("not_found")
        row.stop_requested = True
        if row.status not in machine.TERMINAL:
            if machine.can_transition(row.status, machine.STOPPING):
                machine.transition(row, machine.STOPPING)
            machine.transition(row, machine.STOPPED)
        for step in self.steps(db, row.id):
            if step.status in {"PENDING", "RUNNING", "WAITING"}:
                step.status = "CANCELLED"
        # A stopped task must not keep a live confirmation behind it: an approval sent after the
        # stop would otherwise execute an effect for a task the user already cancelled, and a
        # pending row also holds the shared compute session open.
        for pending in db.scalars(
            select(ToolRun).where(
                ToolRun.task_id == row.id,
                ToolRun.status.in_(("waiting_confirmation", "approved")),
            )
        ).all():
            pending.status = "stopped"
            pending.cancelled_at = now()
            pending.finished_at = now()
            pending.error_code = "task_stopped"
            pending.result_metadata = {**(pending.result_metadata or {}), "reserved_budget": 0}
        append_event(db, row.id, "STOPPED", {})
        release(db, row.id)
        row.updated_at = now()
        db.commit()
        return row

    def consume_tinyfish(self, db, context, definition, result):
        row = self._row(db, context)
        if not row:
            return
        from ..tinyfish.budget import load_budget, store_budget

        budget = load_budget(checkpoint_of(row))
        secrets = getattr(context, "secrets", ())
        cost = float(result.cost_estimate or 0)
        if definition.capability == "agent":
            steps = int((result.metadata or {}).get("steps") or 0)
            budget.agent_runs += 1
            budget.agent_steps += steps
            budget.paid_spent += cost
            budget.active_agent_run_id = ""
            append_event(
                db,
                row.id,
                "TINYFISH_AGENT_COMPLETED",
                {"steps": steps, "estimated_provider_cost": cost},
                secrets,
            )
        elif definition.name in {"web_browser", "browser_start"}:
            session_id = (result.metadata or {}).get("session_id") or ""
            if definition.name == "browser_start" or (result.metadata or {}).get("started_by_alex"):
                if not budget.active_browser_session_id:
                    budget.browser_sessions += 1
                budget.active_browser_session_id = session_id
                append_event(db, row.id, "TINYFISH_BROWSER_STARTED", {"session": session_id[:12]}, secrets)
                append_event(db, row.id, "TINYFISH_BROWSER_CONNECTED", {"session": session_id[:12]}, secrets)
            if (result.metadata or {}).get("local_controller_stopped") or (result.metadata or {}).get(
                "supplier_stop_confirmed"
            ):
                seconds = float((result.metadata or {}).get("duration_seconds") or 0)
                budget.browser_seconds += seconds
                budget.paid_spent += cost
                budget.active_browser_session_id = ""
                append_event(
                    db,
                    row.id,
                    "TINYFISH_BROWSER_CLOSED",
                    {"estimated_provider_cost": cost},
                    secrets,
                )
        row.checkpoint = store_budget(checkpoint_of(row), budget)
        append_event(
            db,
            row.id,
            "BUDGET_UPDATED",
            {"paid_spent": round(budget.paid_spent, 4), "agent_steps": budget.agent_steps},
            secrets,
        )
        db.commit()

    def waiting_device(self, db, context):
        """Record that the task is waiting for its host, without raising on an awkward state.

        This used a bare transition. When the task was PAUSED (or in another state without an
        edge to WAITING_DEVICE) the transition raised `invalid_task_transition` *before* the event
        was written, so the wait was invisible, the state did not change, and the orchestrator's
        own `halt == host_offline` check never saw it. A real run then retried `read_file` every
        13 seconds for eight minutes. Losing the host is a fact; recording it must never fail.
        """
        row = self._row(db, context)
        if not row or row.status in machine.TERMINAL:
            return
        moved = self._observe_transition(db, row, machine.WAITING_DEVICE, reason="host_offline")
        row.last_error = "host_offline"
        facts = dict(row.facts or {})
        # The clock starts at the first observation, not at every retry: a stuck executor calls
        # this repeatedly and must not be able to postpone the bounded paid wait forever.
        facts.setdefault("waiting_device_since", now().isoformat())
        row.facts = facts
        # The wait is recorded in every case, with the state the task actually kept. A paused task
        # stays paused; that is still a true "nothing can run until the host returns".
        append_event(db, row.id, "WAITING_DEVICE", {"from": row.status, "moved": moved})
        row.updated_at = now()
        db.commit()

    def promote_for_answer(self, db, context):
        """Leave WAITING_LLM so the finished answer can conclude the task.

        The answer after a planner stall is generated in the same turn as the tool work.
        ``conclude`` deliberately refuses to close a parked task, so the state is promoted first;
        if the answer fails, ``waiting_llm`` parks it again with the same backoff.
        """
        row = self._row(db, context)
        if not row:
            return
        if row.status == machine.WAITING_LLM:
            machine.transition(row, machine.RECOVERING)
            machine.transition(row, machine.READY)
            row.last_error = None
        row.updated_at = now()
        db.commit()

    # Gaps a model cannot fix on its own: they need the owner to grant a scope, reconnect a host or
    # answer a question. Only these justify WAITING_USER; the rest are the agent's own unfinished
    # work and end as a named failure that keeps its task, facts and browser state for a resume.
    OWNER_GAPS = (
        "contract_file_scope_unknown",
        "contract_directory_scope_unknown",
        "host_offline",
        "waiting_device",
        "workspace_scope",
        "login_required",
        "credentials_required",
        "confirmation_required",
    )

    @staticmethod
    def needs_owner(gaps) -> bool:
        return any(str(gap).startswith(LocalTaskController.OWNER_GAPS) for gap in gaps or [])

    def park_incomplete(self, db, context, gaps) -> str:
        """End a task the controller still refuses, honestly and without losing it.

        `WAITING_USER` is reserved for an *objective* owner action: a scope the user has not
        granted, a host that is offline, a login. When the model simply failed to finish its own
        work, the honest terminal state is `FAILED` with the named gaps — parking it as “waiting
        for you” hid an agent failure behind a request for the owner to intervene. The row keeps
        its facts, contract and browser state either way, so `resume` continues the same task.
        """
        row = self._row(db, context)
        if not row or row.status in machine.TERMINAL:
            return ""
        if row.status in {
            machine.CONFLICT,
            machine.WAITING_CONFIRMATION,
            machine.WAITING_DEVICE,
            machine.WAITING_LLM,
            machine.WAITING_WORKSPACE,
            machine.PAUSED,
            machine.INTERRUPTED,
            machine.STOPPED,
        }:
            return ""
        facts = dict(row.facts or {})
        facts["completion_missing"] = list(gaps)[:16]
        row.facts = facts
        self._finish_open_steps(db, row, success=False)
        if self.needs_owner(gaps):
            machine.transition(row, machine.WAITING_USER)
            row.last_error = "completion_blocked"
            facts["waiting_user_since"] = now().isoformat()
            row.facts = facts
            append_event(
                db,
                row.id,
                "COMPLETION_PARKED",
                {"missing": list(gaps)[:8], "needs_owner": True},
                getattr(context, "secrets", ()),
            )
            row.updated_at = now()
            db.commit()
            return "waiting_user"
        machine.transition(row, machine.FAILED)
        row.last_error = "completion_blocked"
        append_event(
            db,
            row.id,
            "COMPLETION_BLOCKED_TERMINAL",
            {"missing": list(gaps)[:8], "needs_owner": False},
            getattr(context, "secrets", ()),
        )
        row.updated_at = now()
        db.commit()
        release(db, row.id)
        return "failed"

    def waiting_llm(self, db, context, code="llm_unavailable"):
        row = self._row(db, context)
        if not row or row.status in machine.TERMINAL:
            return
        machine.transition(row, machine.WAITING_LLM)
        row.last_error = code
        facts = dict(row.facts or {})
        # Compute being off is not a transient model failure: the task waits for the user's next
        # explicit start, with no retry window that could expire while the GPU is stopped.
        if code in COMPUTE_WAIT_CODES:
            for key in ("llm_retry_at", "llm_retry_since", "llm_retry_attempts"):
                facts.pop(key, None)
            facts["waiting_for_compute"] = True
            attempts = 0
        else:
            attempts = int(facts.get("llm_retry_attempts") or 0)
            if not facts.get("llm_retry_since"):
                facts["llm_retry_since"] = now().isoformat()
            facts["llm_retry_attempts"] = attempts + 1
            facts["llm_retry_at"] = (now() + timedelta(seconds=llm_retry_delay(attempts))).isoformat()
            facts["waiting_for_compute"] = False
        row.facts = facts
        append_event(db, row.id, "WAITING_LLM", {"code": code, "attempt": attempts + 1})
        row.updated_at = now()
        db.commit()

    def conclude(self, db, context):
        row = self._row(db, context)
        if not row:
            return
        if row.stop_requested:
            self.stop(db, context)
            return
        if row.pause_requested:
            self.pause(db, context)
            return
        if row.status in {
            machine.WAITING_CONFIRMATION,
            machine.WAITING_DEVICE,
            machine.WAITING_LLM,
            machine.WAITING_WORKSPACE,
            machine.WAITING_USER,
            machine.PAUSED,
            machine.INTERRUPTED,
            machine.CONFLICT,
        }:
            return
        if row.status in machine.TERMINAL:
            return
        coding = is_coding_request(row.original_user_request) or bool(getattr(context, "coding_task", False))
        facts = row.facts or {}
        if not getattr(context, "autonomous", False) and not coding and self._trivial(row):
            machine.transition(row, machine.COMPLETED)
            append_event(db, row.id, "COMPLETED", {})
            release(db, row.id)
            row.updated_at = now()
            db.commit()
            return
        review = self.final_review(row)
        row.completion_summary = review["summary"]
        if not review["ok"]:
            exhausted = self.blocked(context) in {"task_budget", "task_runtime_limit", "task_file_limit"}
            facts = dict(row.facts or {})
            facts["completion_missing"] = list(review.get("missing") or [])
            row.facts = facts
            row.last_error = "task_budget" if exhausted else review["reason"]
            if exhausted:
                append_event(db, row.id, "BUDGET_EXHAUSTED", {"code": row.last_error})
            self._finish_open_steps(db, row, success=False)
            machine.transition(row, machine.FAILED)
            append_event(db, row.id, "FAILED", {"reason": row.last_error})
            promoted = release(db, row.id)
        else:
            self._finish_open_steps(db, row, success=True)
            machine.transition(row, machine.COMPLETED)
            append_event(db, row.id, "COMPLETED", {})
            promoted = release(db, row.id)
        if promoted:
            from .continue_task import mark_auto_continue

            mark_auto_continue(promoted)
            if context is not None:
                context.promoted_task_id = promoted.id
        from .scope import cleanup_scratch

        cleanup_scratch(row.id)
        row.updated_at = now()
        db.commit()

    @staticmethod
    def _trivial(row) -> bool:
        """A turn with nothing to verify: no tool, no promised output, no obligation.

        The old shortcut completed *any* non-coding turn without a review, which is how a
        browser assignment that filled one of two fields and never submitted closed as COMPLETED.
        """
        facts = getattr(row, "facts", None) or {}
        return not (
            getattr(row, "tool_calls_used", 0)
            or facts.get("verified")
            or (getattr(row, "success_criteria", None) or {}).get("browser")
            or facts.get("goal_contract")
            or facts.get("obligations")
            or facts.get("security_scope")
            or facts.get("security_scope_error")
        )

    def _finish_open_steps(self, db, row, *, success: bool):
        for step in self.steps(db, row.id):
            if step.status in STEP_DONE | {"FAILED"}:
                continue
            if success:
                if step.status == "RUNNING":
                    step.status = "COMPLETED"
                    append_event(db, row.id, "STEP_COMPLETED", {"step": step.title})
                else:
                    step.status = "SKIPPED"
            else:
                step.status = "CANCELLED"
            if step.finished_at is None:
                step.finished_at = now()

    @staticmethod
    def _has_git_workspace(row) -> bool:
        """Is the workspace itself a repository a git review could describe?

        A build into a plain folder has no `git status` to review. So does a file task whose
        workspace happens to sit inside someone else's checkout: walking up to the parent made
        every acceptance folder look like a git project and failed a correct task with
        `git_not_reviewed`. Only a `.git` at the workspace root (or in the project the user
        opened) makes the review mandatory; the model may still use git tools anywhere.
        """
        facts = row.facts or {}
        root = str((facts.get("scope") or {}).get("primary_root") or "")
        if not root:
            return False
        return os.path.isdir(os.path.join(os.path.abspath(root), ".git")) or os.path.isfile(
            os.path.join(os.path.abspath(root), ".git")
        )

    def final_review(self, row) -> dict:
        facts = row.facts or {}
        verification = row.verification or {}
        # A security assessment is its own workflow. "Проверь и исправь" matches the coding
        # heuristics, but a project without a test suite is not a failed security review: the
        # security verdict (fresh assessment, advisories checked, no open high-risk finding) is
        # the gate that matters here.
        security_task = bool(facts.get("security_scope") or facts.get("security_scope_error"))
        coding = is_coding_request(row.original_user_request) and not security_task
        # `verification["tests"] == "not_applicable"` is the runtime's own statement that this task
        # never carried a test deliverable (`context.coding_task` was false when it ran). The task
        # verdict and that recorder must agree: in the 14 Dec 2026 live run a Notepad file task was
        # planned as a code scaffold (greenfield false positive) and then blocked forever with
        # `tests_not_verified` while its own verification said the tests were not applicable.
        tests_required = coding and verification.get("tests") != "not_applicable"
        missing = []
        from .grounding import editor_gap

        if facts.get("output_spec"):
            from .outcomes import ready

            if not ready(row):
                missing.append("output_not_verified")
        if facts.get("application_learned") and any(
            d.get("kind") in {"file", "directory"} for d in (facts.get("goal_contract") or {}).get("deliverables", [])
        ) and (not facts.get("application_used") or not verification.get("evidence_ok")
               or facts.get("verification_stale")):
            missing.append("application_result_not_verified")
        if gap := editor_gap(row.original_user_request or "", facts):
            missing.append(gap)
        if row.original_user_request and not (row.tool_calls_used or facts):
            missing.append("no_actions")
        if tests_required and verification.get("tests") != "passed":
            missing.append(
                "verification_required"
                if (facts.get("verification_stale") or verification.get("tests") == "stale")
                else "tests_not_verified"
            )
        if coding and facts.get("verification_stale"):
            if "verification_required" not in missing:
                missing.append("verification_required")
        # The plan itself says verification is part of the deliverable. A task that changed the
        # workspace and never verified it is not complete, whatever the request looked like.
        if facts.get("verification_stale") and facts.get("plan_has_verification"):
            if "verification_required" not in missing:
                missing.append("verification_required")
        if coding:
            commands = checkpoint_of(row).get("commands") or []
            changed = any(item.get("tool") in WRITE_TOOLS for item in commands) or bool(
                facts.get("file_hashes")
            )
            # A red baseline only means "this task did nothing" for a *repair* request. A create
            # request whose files already exist from an earlier run legitimately makes no change:
            # the first pytest invocation can exit 5 (no tests collected) and the verified pass
            # afterwards is the deliverable. Failing it with `no_effective_change` ended a real
            # LEVEL 7 run whose ledger.py and test_ledger.py were present and green.
            repair = bool(REPAIR_REQUEST.search(row.original_user_request or ""))
            if repair and facts.get("baseline_tests") is False and not changed:
                missing.append("no_effective_change")
        if coding and self._has_git_workspace(row):
            if not verification.get("git_reviewed"):
                missing.append("git_not_reviewed")
        browser_goal = (row.success_criteria or {}).get("browser")
        if browser_goal:
            from .browser_goal import unmet as browser_unmet

            missing.extend(browser_unmet(facts, browser_goal))
        if facts.get("security_scope") or facts.get("security_scope_error"):
            from .security_flow import SecurityAssessment

            verdict = SecurityAssessment(None).verdict(row)
            if not verdict["ok"]:
                missing.append(verdict["reason"] or "security_assessment_required")
        # A research *hint* in a coding request is not a deliverable, and with the web disabled it
        # is not even possible. The 71a9f3db build wrote, ran and browser-verified its app and was
        # still refused completion with `sources_missing` because the request contained the word
        # «документацию». Sources are required when research was used, or when the task itself is a
        # research task - never as an impossible condition inside a build.
        research_used = any(
            str(item.get("tool") or "").startswith(("web_", "tor_"))
            for item in (checkpoint_of(row).get("commands") or [])
        )
        if (
            (research_used or not coding)
            and needs_research(row.original_user_request)
            and not (
                facts.get("source_count")
                or any(item.get("kind") == "RESEARCH_SOURCE" for item in facts.get("verified") or [])
            )
        ):
            missing.append("sources_missing")
        # 1.2.7: if the task used the independent verifier, its verdict gates completion. A failed
        # check is never a completed task, whatever the model wrote in the final answer.
        if (row.verification or {}).get("agent") and not (row.verification or {}).get("evidence_ok"):
            missing.append("evidence_failed")
        # 1.2.7: a confirmed active finding is an open defect, not a report. The task cannot be
        # completed while the probe still reproduces it, and FIXED is only set by a retest.
        active = (row.verification or {}).get("security") or {}
        if active.get("open"):
            missing.append("security_findings_open")
        # 1.2.12: what the task promised has to be true. Obligations are extracted from the request
        # *and* from a specification it was told to follow, kept in `facts` (so compaction cannot
        # drop them), and checked here: a file must exist, be non-empty and be valid JSON where the
        # name says JSON, and an input the user said not to touch must be byte-identical.
        from .obligations import collect as collect_obligations
        from .obligations import unmet as unmet_obligations

        obligation_root = str((facts.get("scope") or {}).get("primary_root") or "")
        # A task opened before obligations existed (or resumed from an older row) still gets the
        # check: the request is the same source the task was opened from.
        obligations = facts.get("obligations")
        if not obligations and obligation_root:
            obligations = collect_obligations(
                row.original_user_request or "", obligation_root, record_baseline=False
            )
        outstanding = unmet_obligations(
            obligations or [],
            obligation_root,
            request=str(row.original_user_request or ""),
            facts=facts,
            verification=verification,
        )
        if outstanding:
            missing.append("artifact_missing:" + ",".join(outstanding))
        # The model-built contract is the universal gate: deliverables the user asked for are
        # checked against the real workspace and the live browser state, never against the
        # model's claim that the request was addressed.
        contract = facts.get("goal_contract")
        if isinstance(contract, dict):
            from .goal_contract import has_enforced as contract_has_enforced
            from .goal_contract import unmet as unmet_contract

            scope = facts.get("scope") or {}
            roots = [
                str(item)
                for item in [*(scope.get("allowed_roots") or []), row.workspace]
                if item
            ]
            missing.extend(
                unmet_contract(
                    contract,
                    obligation_root,
                    facts,
                    verification=row.verification or {},
                    roots=roots,
                )
            )
            # An execution task with a contract that promises nothing observable is not a
            # completed task: the model may not simplify the user's assignment into an empty
            # contract. A plain informational answer never reaches this branch.
            verified_kinds = {
                str(item.get("kind") or "")
                for item in facts.get("verified") or []
                if isinstance(item, dict)
            }
            execution = bool(
                (row.success_criteria or {}).get("browser")
                or coding
                or facts.get("security_scope")
                or facts.get("security_scope_error")
                or verified_kinds
                & {
                    "FILE_CREATED",
                    "FILE_WRITTEN",
                    "DIRECTORY_CREATED",
                    "BROWSER_ACTION",
                    "BROWSER_PAGE",
                    "PROCESS_STARTED",
                }
            )
            # Only a *model-declared* contract is subject to this rule: the guard exists so the
            # model cannot simplify the user's assignment into an empty contract. A deterministic
            # seed that found no browser verbs is not a claim about the task, and a coding task is
            # already verified by its plan, tests and independent evidence.
            if (
                execution
                and str(contract.get("source") or "") == "model"
                and not contract_has_enforced(contract)
            ):
                missing.append("contract_empty")
        # The browser goal, the contract and the obligations can name the same gap. The model
        # should receive it once, and the completion summary should not repeat it.
        missing = list(dict.fromkeys(str(item) for item in missing if item))
        report = {
            "files": [
                item
                for item in facts.get("verified") or []
                if str(item.get("kind") or "").startswith("FILE_")
            ],
            "system": [item for item in facts.get("verified") or [] if item.get("kind") == "SYSTEM_INFO"],
            "hash": [item for item in facts.get("verified") or [] if item.get("kind") == "HASH_RESULT"],
            "process": [
                item
                for item in facts.get("verified") or []
                if item.get("kind") in {"PROCESS_STARTED", "PROCESS_STOPPED"}
            ],
            "sources": [
                item
                for item in facts.get("verified") or []
                if item.get("kind") in {"BROWSER_PAGE", "RESEARCH_SOURCE"}
            ],
        }
        row.verification = {**(row.verification or {}), "report": report}
        ok = not missing
        summary = (
            "Completed: "
            + "; ".join(
                (row.success_criteria or {}).get("all")
                or ["every observed deliverable is present and verified"]
            )
            if ok
            else "Incomplete: " + ", ".join(missing)
        )
        return {"ok": ok, "reason": missing[0] if missing else "", "summary": summary[:1500], "missing": list(missing)}

    def _verified(self, row):
        return self.final_review(row)["ok"]

    def completion_gaps(self, context) -> list[str]:
        """The exact obligations that still block completion, as the controller sees them."""
        from ...database import SessionLocal

        with SessionLocal() as db:
            row = self._row(db, context)
            if row is None:
                return []
            review = self.final_review(row)
            db.commit()
            return [] if review.get("ok") else list(review.get("missing") or [])

    def browser_next_action(self, context) -> str:
        """A concrete browser call that would advance an unmet contract, derived from facts.

        The model may keep opening and snapshotting the same page. Naming the exact selector and
        value is the controller doing its job — it does not invent a requirement, it reads the
        model's own contract and the live snapshot.
        """
        task_id = getattr(context, "task_id", None)
        if not task_id:
            return ""
        from ...database import SessionLocal

        with SessionLocal() as db:
            row = db.get(LocalTask, task_id)
            if not row or row.status in machine.TERMINAL:
                return ""
            facts = dict(row.facts or {})
            contract = facts.get("goal_contract") or {}
            browser = (row.success_criteria or {}).get("browser") or {}
        from .browser_goal import status as browser_status

        state = browser_status(facts)
        typed_values = {str(item.get("text") or "").strip() for item in state["typed_actions"]}
        latest = next(
            (
                item
                for item in reversed(facts.get("verified") or [])
                if isinstance(item, dict) and item.get("kind") == "BROWSER_STATE"
            ),
            {},
        )
        elements = latest.get("elements") or []

        def match_selector(target: str) -> str:
            value = str(target or "").strip()
            if value.startswith(("#", ".", "[")) or " > " in value:
                return value
            words = [word for word in re.findall(r"[a-z]{3,}", value.casefold()) if word]
            for element in elements:
                haystack = " ".join(
                    str(element.get(key) or "")
                    for key in ("text", "name", "id", "selector")
                ).casefold()
                if words and any(word in haystack for word in words):
                    selector = str(element.get("selector") or "")
                    if selector:
                        return selector
            return ""

        fills = [
            item
            for item in contract.get("deliverables") or []
            if item.get("kind") == "browser_fill"
        ]
        # A hint is only worth the reminder budget when it names a call the model can issue right
        # now. "Snapshot again to find the control" was issued before any snapshot existed, spent
        # every reminder on a no-op, and then left the real field write with no budget at all.
        if not elements:
            return ""
        for item in fills:
            value = str(item.get("value") or "").strip()
            target = str(item.get("target") or "")
            if value and value in typed_values:
                continue
            selector = match_selector(target)
            if selector:
                return (
                    f'web_browser operation=type selector={json.dumps(selector)} '
                    f'text={json.dumps(value)}  # {target}'
                )
        submit_missing = any(
            item.get("kind") == "browser_submit" for item in contract.get("deliverables") or []
        ) and not state["submitted"]
        if not submit_missing and browser.get("submit") and not state["submitted"]:
            submit_missing = True
        if submit_missing:
            for element in elements:
                text = str(element.get("text") or "").casefold()
                selector = str(element.get("selector") or "")
                if not selector:
                    continue
                # Only a control the policy would treat as a submit is offered: the hint must not
                # push the model into a SENSITIVE click it would then have to ask about.
                submit_like = any(
                    word in text or word in selector.casefold()
                    for word in ("submit", "send", "save", "отправ", "сохран")
                ) or str(element.get("type") or "").casefold() == "submit"
                if submit_like and str(element.get("tag") or "") in {"button", "input"}:
                    return f"web_browser operation=click selector={json.dumps(selector)}  # submit"
        return ""

    def browser_progress(self, context) -> str:
        """A signature of how much of the browser goal is actually done.

        The reminder budget is per *advance*, not per task: writing the first field earns the
        controller the right to ask for the second, while a loop that changes nothing consumes
        its budget and stops.
        """
        task_id = getattr(context, "task_id", None)
        if not task_id:
            return ""
        from ...database import SessionLocal

        with SessionLocal() as db:
            row = db.get(LocalTask, task_id)
            if not row:
                return ""
            facts = dict(row.facts or {})
            contract = facts.get("goal_contract") or {}
            browser = (row.success_criteria or {}).get("browser") or {}
            scope = facts.get("scope") or {}
            roots = [str(item) for item in [*(scope.get("allowed_roots") or []), row.workspace] if item]
        deliverables = [
            item
            for item in contract.get("deliverables") or []
            if str(item.get("kind") or "").startswith("browser_")
        ]
        if deliverables:
            from .goal_contract import unmet as unmet_contract

            gaps = [
                gap
                for gap in unmet_contract(
                    contract, "", facts, verification=row.verification or {}, roots=roots
                )
                if "browser" in gap
            ]
            return f"{len(deliverables) - len(gaps)}/{len(deliverables)}"
        if browser:
            from .browser_goal import unmet as browser_unmet

            total = len(browser.get("fields") or []) + (1 if browser.get("submit") else 0) + int(
                browser.get("clicks") or 0
            )
            gaps = browser_unmet(facts, browser)
            return f"{max(0, total - len(gaps))}/{total}"
        return ""

    def completion_intervention(self, context, prompt: str) -> tuple[str, list[str]]:
        """Turn a silent planner into one more bounded, informed attempt.

        The model may suggest completion, but the controller decides whether the user's goal is
        met. When it is not, the exact gaps are handed back with the live state, and the loop
        continues. The nudge budget resets only when the gap set actually shrinks, so a task that
        makes progress may take as long as it genuinely needs, while an impossible obligation
        still ends honestly instead of looping forever.
        """
        from ...database import SessionLocal
        from .journal import append_event

        gaps = self.completion_gaps(context)
        if not gaps:
            return "", []
        with SessionLocal() as db:
            row = self._row(db, context)
            if row is None:
                return "", gaps
            facts = dict(row.facts or {})
            previous = list(facts.get("completion_last_gaps") or [])
            used = int(facts.get("completion_nudges") or 0)
            # Rewording a gap or alternating between two wrong checks isn't progress.
            # Only beating the best count can renew the reminder budget.
            best = int(facts.get("completion_best_count") or len(previous) or len(gaps))
            if len(gaps) < best:
                used = 0
            facts["completion_best_count"] = min(best, len(gaps))
            if used >= COMPLETION_NUDGES:
                facts["completion_last_gaps"] = gaps
                row.facts = facts
                append_event(db, row.id, "COMPLETION_EXHAUSTED", {"missing": gaps[:8], "nudges": used})
                db.commit()
                return "", gaps
            facts["completion_nudges"] = used + 1
            facts["completion_last_gaps"] = gaps
            row.facts = facts
            append_event(
                db, row.id, "COMPLETION_BLOCKED", {"missing": gaps[:8], "nudge": used + 1}
            )
            db.commit()
        goal = " ".join(str(prompt or "").split())[:400]
        actions = _gap_actions(gaps)
        browser_hint = self.browser_next_action(context)
        text = (
            "Continuation required: the controller checked the task against the user's own goal "
            "and it is not finished.\n"
            f"Original goal: {goal}\n"
            "Still missing:\n" + "\n".join(f"- {item}" for item in gaps[:8]) + "\n"
            + ("Required action for each gap:\n" + "\n".join(f"- {item}" for item in actions) + "\n")
            + (f"Concrete next browser call: {browser_hint}\n" if browser_hint else "")
            + "Your previous reply proposed no tool call, so it cannot be the end of this task. "
            "Do not answer yet, do not claim success, and do not close the browser. "
            "Take the next concrete action now, with one tool call. "
            "For a browser goal: take a fresh snapshot, act on the returned selector "
            "(type/select/click), then snapshot again and confirm the live value and the "
            "resulting page. A submit counts only with a real form event or navigation. "
            "If an action failed, read the error, choose another selector or method, and continue. "
            f"This is continuation attempt {used + 1} of {COMPLETION_NUDGES}."
        )
        return text, gaps

    def _row(self, db, context):
        task_id = getattr(context, "task_id", None) if context is not None else None
        if not task_id:
            return None
        row = db.get(LocalTask, task_id)
        if not row or (context and row.user_id != context.user_id):
            return None
        return row

    def public(self, db, row, include_events=False):
        steps = self.steps(db, row.id)
        last_event_at = db.scalar(select(func.max(TaskEvent.created_at)).where(TaskEvent.task_id == row.id))
        described = task_status.describe(row, steps, last_event_at=last_event_at)
        payload = {
            "id": row.id,
            "title": row.title,
            "status": row.status,
            "chat_id": row.chat_id,
            "generation_id": row.generation_id,
            "project_id": row.project_id,
            "workspace": row.workspace,
            "current_step": row.current_step,
            "current_phase": row.current_phase,
            "plan_revision": row.plan_revision,
            "tool_calls_used": row.tool_calls_used,
            "tool_budget": row.tool_budget,
            "files_changed": row.files_changed,
            "file_change_budget": row.file_change_budget,
            "elapsed_runtime": row.elapsed_runtime,
            "runtime_budget": row.runtime_budget,
            "retry_count": row.retry_count,
            "last_error": row.last_error,
            "completion_summary": row.completion_summary,
            "pause_requested": row.pause_requested,
            "stop_requested": row.stop_requested,
            "created_at": row.started_at,
            "updated_at": row.updated_at,
            "started_at": row.started_at,
            "finished_at": row.finished_at,
            "success_criteria": row.success_criteria,
            "verification": row.verification,
            "message": status_message(row),
            **described,
            "web": task_status.web_accounting(db, row.id),
            "security": (row.verification or {}).get("security") or None,
            "security_scope": (row.facts or {}).get("security_scope") or None,
            "queue_position": waiter_position(db, row.id),
            "promoted_from_queue": bool((row.facts or {}).get("promoted_from_queue")),
            "metrics": (row.facts or {}).get("metrics") or {},
            "tinyfish": checkpoint_of(row).get("tinyfish") or {},
            "steps": [
                {
                    "id": step.id,
                    "title": step.title,
                    "description": step.description,
                    "status": step.status,
                    "tool_category": step.tool_category,
                    "verification_required": step.verification_required,
                    "attempts": step.attempts,
                    "result_summary": step.result_summary,
                    "key": step.key,
                }
                for step in steps
            ],
        }
        if include_events:
            # The detail view is the user's history, not a bounded prompt tail: it must show the
            # whole task. Internal callers keep the 80-event default for prompts and summaries.
            payload["events"] = [
                {"id": item.id, "kind": item.kind, "payload": item.payload, "created_at": item.created_at}
                for item in reversed(list(self.events(db, row.id, limit=None)))
            ]
        return payload

    def context_prompt(self, db, context) -> str:
        from .facts import public_block

        row = self._row(db, context)
        if not row:
            return ""
        steps = self.steps(db, row.id)
        plan = "; ".join(f"{step.status}:{step.title}" for step in steps[:12])
        facts = row.facts or {}
        scope = facts.get("scope") or {}
        metrics = facts.get("metrics") or {}
        checkpoint = checkpoint_of(row)
        current = next((step.title for step in steps if step.status == "RUNNING"), row.current_step or "none")
        criteria = "; ".join((row.success_criteria or {}).get("all") or [])
        browser_state = ""
        browser = (row.success_criteria or {}).get("browser")
        if browser:
            from .browser_goal import status as browser_status
            from .browser_goal import unmet as browser_unmet

            live = browser_status(facts)
            gaps = browser_unmet(facts, browser)
            done = "; ".join(
                f"{item.get('selector')}={item.get('text')}"
                for item in live["typed_actions"][-6:]
            )
            browser_state = (
                f" BROWSER GOAL STATE: filled={live['typed']}/{browser.get('fills')} "
                f"submitted={live['submitted']} observed_pages={len([f for f in facts.get('verified') or [] if f.get('kind') == 'BROWSER_PAGE'])} "
                f"open_gaps={gaps or 'none'}. Already written: {done or 'nothing'}. "
                "A field is done only when the live snapshot shows its requested value; "
                "submit is done only after a real submit event/navigation and an observed result page. "
                "If an action failed, read the error and choose another selector or method."
            )
        verified = public_block(facts)
        continuation = (
            " This is TASK CONTINUATION after restart or pause, not token-stream continuation. "
            "Do not repeat completed tool digests or rewrite already changed files. "
            if facts.get("task_continuation") or getattr(context, "resuming", False)
            else ""
        )
        return (
            f" TASK GOAL: {(row.original_user_request or '')[:500]}. "
            f"CURRENT STEP: {current}. "
            f"SUCCESS CRITERIA: {criteria or 'every concrete output the user named exists and was verified'}. "
            f"{browser_state}"
            f"WORKSPACE SCOPE: primary={scope.get('primary_root') or row.workspace} "
            f"scratch={scope.get('scratch') or ''} write_outside=false. "
            f"{verified + ' ' if verified else ''}"
            f"LAST ERROR: {row.last_error or 'none'}. "
            f"REMAINING BUDGET: tool_calls={row.tool_calls_used}/"
            f"{row.tool_budget if row.tool_budget is not None else 'unlimited'} "
            f"files={row.files_changed}/"
            f"{row.file_change_budget if row.file_change_budget is not None else 'unlimited'} "
            f"runtime_s={row.elapsed_runtime}/"
            f"{row.runtime_budget if row.runtime_budget is not None else 'unlimited'}. "
            f"Autonomy=HIGH research_depth=DEEP. Propose one next action only. "
            f"Plan: {plan}. Changed files: {str(checkpoint.get('changed_files') or [])[:300]}. "
            f"Metrics={metrics}. TinyFish cost is enforced by the server. "
            "Never claim lack of access when VERIFIED_RESULTS list a success. "
            "Never disable SENSITIVE/CRITICAL confirmations. "
            f"Use only paths inside the primary workspace ({scope.get('primary_root') or row.workspace}); "
            "for run_process pass cwd=<primary workspace> and a relative argv, and never search or "
            "write outside that root. "
            "COMPLETENESS: derive a list or count from the actual source with a deterministic tool "
            "(Python/CSV/JSON), verify the item count before writing it, and never reconstruct a "
            "long list from memory. If an independent check names missing items, repair exactly "
            "those items and rerun the check instead of rewriting from scratch or claiming success. "
            "TOOL CHOICE: prefer one batch script over dozens of separate reads; use browser "
            "snapshot (interactive elements and selectors) before clicking an unfamiliar page; "
            "search documentation before guessing an API or a CLI flag. "
            "Do not write helper files on the Desktop." + continuation
        )


def status_message(row: LocalTask) -> str:
    mapping = {
        machine.WAITING_DEVICE: "Device offline",
        machine.WAITING_CONFIRMATION: "Waiting for confirmation",
        machine.WAITING_LLM: "LLM unavailable",
        machine.WAITING_WORKSPACE: "Workspace занят. Задача в очереди.",
        machine.PAUSED: "Paused",
        machine.STOPPED: "Stopped",
        machine.INTERRUPTED: "Interrupted",
        machine.CONFLICT: "Conflict: file changed externally",
        machine.FAILED: {
            "task_budget": "Budget exhausted",
            "task_runtime_limit": "Budget exhausted",
            "task_file_limit": "Budget exhausted",
            "page_limit": "Page budget exhausted",
            "search_limit": "Search budget exhausted",
            "tool_limit": "Tool call budget exhausted",
            "verification_required": "Verification required",
            "host_offline": "Device offline",
            "timeout": "Tool timed out",
            "tests_not_verified": "Tests still failing",
            "conflict": "Conflict: file changed externally",
            "llm_unavailable": "LLM unavailable",
            "tor_unavailable": "Tor unavailable",
            "web_disabled": "Web unavailable",
        }.get(row.last_error or "", "Task failed"),
        machine.COMPLETED: "Completed",
        machine.EXECUTING: "Working",
        machine.VERIFYING: "Working",
        machine.PLANNING: "Working",
        machine.READY: "Working",
        machine.INSPECTING: "Working",
        machine.RESEARCHING: "Working",
        machine.RETRYING: "Working",
        machine.RECOVERING: "Interrupted",
    }
    return mapping.get(row.status, row.status)


def _git_snapshot(root: str | None) -> dict:
    if not root:
        return {}
    import subprocess

    def run(args):
        try:
            result = subprocess.run(
                ["git", *args],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return result.stdout.strip() if result.returncode == 0 else ""

    status = run(["status", "--porcelain"])
    return {
        "git_head": run(["rev-parse", "HEAD"]),
        "git_branch": run(["rev-parse", "--abbrev-ref", "HEAD"]),
        "git_dirty": bool(status),
    }


def recover_interrupted():
    from sqlalchemy import select, update

    from ...database import SessionLocal
    from ..models import LocalTask

    abandoned = (
        LocalTask.finished_at.is_(None),
        LocalTask.status.in_(
            [
                item
                for item in machine.ACTIVE
                if item
                not in {
                    machine.PAUSED,
                    machine.WAITING_CONFIRMATION,
                    machine.WAITING_DEVICE,
                    machine.WAITING_LLM,
                    machine.WAITING_WORKSPACE,
                    machine.CONFLICT,
                }
            ]
        ),
    )
    with SessionLocal() as db:
        # The process that drove these tasks is gone, so their workspace reservation is dead too.
        # Keeping it stranded every later task behind an INTERRUPTED owner that nothing can drive:
        # the queue says "waiting" and no code path could ever promote it (observed on 26 Nov 2026,
        # when an interrupted task from the previous session blocked the whole LEVEL 7 run).
        # A task already recovered for automatic continuation (READY with auto_continue, set by
        # recover_orphaned_tasks at startup) is not abandoned: the queue monitor is about to claim
        # it and it must keep its workspace lock. Marking it INTERRUPTED here is what defeated the
        # restart continuation on 1.2.16.
        rows = db.scalars(select(LocalTask).where(*abandoned)).all()
        interrupted_ids = [
            row.id
            for row in rows
            if not (
                row.status == machine.READY and bool((row.facts or {}).get("auto_continue"))
            )
        ]
        if interrupted_ids:
            db.execute(
                update(LocalTask)
                .where(LocalTask.id.in_(interrupted_ids))
                .values(status=machine.INTERRUPTED, current_phase=machine.INTERRUPTED)
            )
            db.commit()
        for task_id in interrupted_ids:
            release(db, task_id)
        reconcile_locks(db)
        leftovers = []
        leftover_agents = []
        from sqlalchemy import select

        for row in db.scalars(select(LocalTask).where(LocalTask.finished_at.is_(None))).all():
            raw = checkpoint_of(row).get("tinyfish") or {}
            session_id = str(raw.get("active_browser_session_id") or "")
            run_id = str(raw.get("active_agent_run_id") or "")
            if session_id:
                leftovers.append(session_id)
            if run_id:
                leftover_agents.append(run_id)
            if session_id or run_id:
                updated = dict(checkpoint_of(row))
                tiny = dict(raw)
                tiny["active_browser_session_id"] = ""
                tiny["active_agent_run_id"] = ""
                updated["tinyfish"] = tiny
                row.checkpoint = updated
        if leftovers or leftover_agents:
            db.commit()
    _terminate_tinyfish_leftovers(leftovers, leftover_agents)


def _terminate_tinyfish_leftovers(sessions, agents):
    import re
    from contextlib import suppress

    import httpx

    from ...config import get_settings
    from ..tinyfish.client import AGENT, BROWSER

    key = get_settings().tinyfish_api_key.get_secret_value()
    if not key:
        return
    with httpx.Client(headers={"X-API-Key": key}, timeout=10, follow_redirects=False) as http:
        for session_id in sessions:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", session_id):
                continue
            with suppress(Exception):
                http.delete(BROWSER + "/" + session_id)
        for run_id in agents:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", run_id):
                continue
            with suppress(Exception):
                http.post(AGENT + "/runs/" + run_id + "/cancel")
