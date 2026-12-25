import asyncio
import logging
import re
import socket
import threading
from datetime import timedelta
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import CursorResult, select, update
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models import Chat, Message, User, now
from ..security import current_user
from .contracts import ToolError
from .executor import (
    MAX_TOOL_ARGUMENT_CHARS,
    ExecutionContext,
    ToolExecutor,
    public_job,
    public_run,
    public_source,
)
from .local.devices import HostClaim, HostResult, PairRequest, public_device, require_device
from .models import PairedDevice, ToolPreferences, ToolRun, WebSourceSnapshot
from .policy import ToolLimits, WebSettings, preferences
from .tor.browser import browser_status

router = APIRouter(tags=["tools"])
logger = logging.getLogger(__name__)

# The window a live chat turn has to consume an approval before a parked task is resumed instead.
RESUME_DELAY_SECONDS = 3.0


def _device(
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
    device_id: str | None = Header(default=None, alias="X-Alex-Device-Id"),
    credential: str | None = Header(default=None, alias="X-Alex-Device-Credential"),
):
    return require_device(db, user, device_id, credential)


def _tor_connected(settings):
    try:
        with socket.create_connection((settings.tor_socks_host, settings.tor_socks_port), 0.25):
            return True
    except OSError:
        return False


def tor_service(request: Request):
    """The running Tor service, created on demand for a process that started without one."""
    service = getattr(request.app.state, "tor", None)
    if service is None:
        from .tor.service import TorService

        service = TorService(get_settings())
        request.app.state.tor = service
    return service


def tor_snapshot(request: Request) -> dict:
    """Read-only Tor health for the UI: state, endpoint, proof, binary. Never starts anything."""
    return tor_service(request).snapshot()


@router.get("/tools/tor")
async def tor_health(request: Request, user: User = Depends(current_user)):
    """The Tor service health the chip and its popover show. Read-only."""
    return tor_snapshot(request)


@router.post("/tools/tor/ensure")
async def tor_ensure(request: Request, user: User = Depends(current_user)):
    """Ask the service to (re)establish Tor now: the manual recovery action behind «Повторить».

    It cannot widen a route: the same discovery, the same managed process and the same proof the
    supervisor uses, with no clearnet fallback. A cold Tor bootstraps for a minute or more, so the
    call returns the current state at once and the work continues in the background — the chip
    shows «Tor подключается…» instead of a request that hangs for minutes.
    """
    service = tor_service(request)
    snapshot = service.snapshot()
    existing = getattr(request.app.state, "tor_ensure_task", None)
    if existing is None or existing.done():
        request.app.state.tor_ensure_task = asyncio.create_task(service.ensure(reason="manual"))
    return {"requested": True, **snapshot}


class ExplicitTool(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chat_id: str = Field(max_length=36)
    name: str = Field(max_length=80)
    arguments: dict
    # An explicit caller may *require* the Tor route; it can never lower the route the chat itself
    # requires (see ``explicit_route_policy``).
    network_route: str = Field(default="", max_length=16)


def explicit_route_policy(db: Session, chat_id: str, prefs: WebSettings, requested: str) -> str:
    """The route an explicit tool call has to honour, derived from the chat it belongs to.

    The planner path classifies the user's prompt — «…через Tor» is ``TOR_ONLY`` there — and the
    explicit path has no prompt of its own, so it inherits the chat's newest user message instead of
    trusting the caller to declare it. The body may only raise the floor to ``TOR_ONLY``; any other
    value is refused, so a client can neither bypass nor invent a route.
    """
    from .tor.router import classify_tor, looks_like_tor

    if requested and requested != "TOR_ONLY":
        raise HTTPException(422, "Неизвестный маршрут сети")
    requires_tor = requested == "TOR_ONLY"
    if not requires_tor:
        prompt = (
            db.scalar(
                select(Message.content)
                .where(Message.chat_id == chat_id, Message.role == "user")
                .order_by(Message.created_at.desc(), Message.id.desc())
                .limit(1)
            )
            or ""
        )
        mode = (
            prefs.tor_mode
            if prefs.tor_mode in {"off", "auto", "on"}
            else ("auto" if prefs.tor_enabled else "off")
        )
        requires_tor = bool(looks_like_tor(prompt) or classify_tor(prompt, mode).required)
    return "TOR_ONLY" if requires_tor else ""


@router.post("/tools/execute")
async def execute_tool(
    body: ExplicitTool, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    import asyncio
    import json

    import anyio

    if not db.scalar(select(Chat.id).where(Chat.id == body.chat_id, Chat.user_id == user.id)):
        raise HTTPException(404, "Диалог не найден")
    if len(json.dumps(body.arguments)) > MAX_TOOL_ARGUMENT_CHARS:
        raise HTTPException(422, "Слишком большой запрос инструмента")
    owner = user.id
    prefs = preferences(db, user.id)
    route_policy = explicit_route_policy(db, body.chat_id, prefs, body.network_route)

    async def stream():
        queue = asyncio.Queue(maxsize=64)

        async def emit(event, value):
            if queue.full():
                queue.get_nowait()
            queue.put_nowait((event, jsonable_encoder(value)))

        settings = get_settings()
        context = ExecutionContext(
            owner,
            body.chat_id,
            None,
            ToolLimits(max_calls=1, max_seconds=settings.tools_max_seconds),
            emit,
            mode="on",
            computer_mode=prefs.computer_mode,
            tor_enabled=prefs.tor_enabled,
            tor_mode=prefs.tor_mode,
            explicit=True,
            # The same route policy the task path would have applied: an explicit tool call can
            # never be the way around TOR_ONLY.
            network_route=route_policy,
            settings=prefs,
            secrets=(
                settings.tinyfish_api_key.get_secret_value(),
                settings.jwt_secret,
                settings.runpod_api_key.get_secret_value(),
                settings.llm_api_key,
            ),
            resolver=getattr(request.app.state, "tool_dns_override", None),
        )
        task = asyncio.create_task(
            ToolExecutor(request.app.state.tools).execute(
                body.name, body.arguments, context, origin="explicit"
            )
        )
        try:
            while not task.done() or not queue.empty():
                try:
                    event, data = await asyncio.wait_for(queue.get(), 0.25)
                    yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                except TimeoutError:
                    if await request.is_disconnected():
                        raise asyncio.CancelledError()
            result = await task
            yield (
                "event: tool_result\ndata: "
                + json.dumps(
                    {
                        "text": result.text,
                        "metadata": result.metadata,
                        "sources": result.sources,
                        "errors": result.errors,
                    },
                    ensure_ascii=False,
                )
                + "\n\n"
            )
            yield "event: done\ndata: {}\n\n"
        except ToolError as error:
            yield "event: tool_error\ndata: " + json.dumps({"code": error.code}) + "\n\n"
        finally:
            if not task.done():
                task.cancel()
            with anyio.CancelScope(shield=True):
                try:
                    await task
                except (asyncio.CancelledError, ToolError):
                    pass

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.post("/tools/browser/{session_id}/stop")
async def stop_browser(session_id: str, request: Request, user: User = Depends(current_user)):
    try:
        _, provider = request.app.state.tools.get("browser_start")
        return await provider.stop(session_id, user.id)
    except ToolError as error:
        raise HTTPException(404 if error.code == "not_found" else 409, error.code) from None


@router.get("/tools/browser/{session_id}/screenshot")
def browser_screenshot(session_id: str, request: Request, user: User = Depends(current_user)):
    try:
        _, provider = request.app.state.tools.get("browser_start")
        session = provider.owned(session_id, user.id)
        if not session.image:
            raise ToolError("not_found")
        return Response(session.image, media_type="image/png", headers={"Cache-Control": "no-store"})
    except ToolError:
        raise HTTPException(404, "Снимок не найден") from None


@router.get("/tools/preferences")
def get_preferences(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return preferences(db, user.id)


class ComputerModeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    computer_mode: Literal["off", "ask", "trusted"]


@router.patch("/tools/preferences/computer")
def set_computer_mode(body: ComputerModeUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    current = preferences(db, user.id)
    current.computer_mode = body.computer_mode
    if body.computer_mode != "off":
        if body.computer_mode == "trusted":
            current.autonomy_mode = "trusted"
        elif current.autonomy_mode == "trusted":
            current.autonomy_mode = "remember"
    return put_preferences(current, user, db)


@router.put("/tools/preferences")
def put_preferences(body: WebSettings, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if body.agent_run_budget > body.agent_daily_budget:
        raise HTTPException(422, "Бюджет одного запуска превышает дневной")
    settings = get_settings()
    body.tinyfish_paid_task_budget_usd = min(
        body.tinyfish_paid_task_budget_usd, settings.tinyfish_paid_hard_usd
    )
    body.agent_max_steps = min(body.agent_max_steps, settings.tinyfish_agent_hard_steps)
    body.browser_max_minutes = min(body.browser_max_minutes, settings.tinyfish_browser_hard_minutes)
    row = db.get(ToolPreferences, user.id)
    if not row:
        row = ToolPreferences(user_id=user.id)
        db.add(row)
    row.values = body.model_dump()
    db.commit()
    return body


@router.get("/tools/status")
def provider_status(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    settings = get_settings()
    prefs = preferences(db, user.id)
    tor = tor_snapshot(request)
    configured = bool(settings.tinyfish_api_key.get_secret_value())
    return {
        "provider": "TinyFish",
        "configured": configured,
        "search_fetch_free": settings.tinyfish_search_fetch_free,
        "agent_step_price": settings.tinyfish_agent_step_price,
        "browser_minute_price": settings.tinyfish_browser_minute_price,
        "agent_max_steps_supported": settings.tinyfish_agent_max_steps_supported,
        "agent_read_only_enforced": False,
        "agent_preaction_approval": bool(settings.tinyfish_agent_preaction_approval),
        "agent_side_effect_blocked_before_run": True,
        "agent_budget_enforcement": "provider_steps_and_local"
        if settings.tinyfish_agent_max_steps_supported
        else "local_soft",
        "browser_delete_supported": settings.tinyfish_browser_delete_supported,
        "pricing_checked_at": "2026-09-19",
        "vault_enabled": False,
        "profile_enabled": False,
        "capabilities": {
            "tinyfish_search": {
                "configured": configured,
                "enabled": prefs.search_enabled,
                "available": configured and prefs.search_enabled,
                "paid": False,
                "risk": "READ",
            },
            "tinyfish_fetch": {
                "configured": configured,
                "enabled": prefs.fetch_enabled,
                "available": configured and prefs.fetch_enabled,
                "paid": False,
                "risk": "READ",
            },
            "tinyfish_agent": {
                "configured": configured,
                "enabled": prefs.agent_mode != "off",
                "available": configured and prefs.agent_mode != "off",
                "paid": True,
                "risk": "READ",
                "mode": "READ_ONLY",
            },
            "tinyfish_browser": {
                "configured": configured,
                "enabled": prefs.browser_mode != "off",
                "available": configured and prefs.browser_mode != "off",
                "paid": True,
                "risk": "READ",
            },
        },
        "task_limits": {
            "paid_budget": prefs.tinyfish_paid_task_budget_usd,
            "agent_steps": prefs.agent_max_steps,
            "browser_minutes": prefs.browser_max_minutes,
            "agent_mode": prefs.agent_mode,
            "browser_mode": prefs.browser_mode,
        },
        "tor_search_configured": bool(settings.tor_search_providers),
        "tor_status": "Connected" if tor.get("state") == "ready" else "Unavailable",
        "tor": tor,
        "limits": {
            "calls": settings.tools_max_calls,
            "searches": settings.tools_max_search,
            "fetches": settings.tools_max_fetch,
            "pages": settings.tools_max_pages,
            "chars": settings.tools_max_chars,
            "seconds": settings.tools_max_seconds,
            "coding_calls": settings.tools_max_coding_calls,
            "hard_calls": settings.tools_hard_max_calls,
            "local_calls": settings.tools_max_local_calls,
            "files_changed": settings.tools_max_files_changed,
            "file_bytes": settings.tools_max_file_bytes,
            "process_seconds": settings.tools_max_process_seconds,
            "tor_search": settings.tools_max_tor_search,
            "tor_fetch": settings.tools_max_tor_fetch,
            "tor_calls": settings.tools_max_tor_calls,
            "tor_follow": settings.tools_max_tor_follow,
            "tor_depth": settings.tools_max_tor_depth,
        },
        "tor_browser": browser_status(),
    }


@router.get("/tools/runs")
def runs(
    chat_id: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    from .confirmation import expire_stale

    # A dialog that outlived its TTL is a ghost: nothing can drive it and it would stay in front of
    # every later visit. Expire before reading, so the list is what can still be answered.
    expire_stale(db, user_id=user.id)
    query = select(ToolRun).where(ToolRun.user_id == user.id)
    if chat_id:
        query = query.where(ToolRun.chat_id == chat_id)
    return [public_run(row) for row in db.scalars(query.order_by(ToolRun.started_at.desc()).limit(limit))]


@router.get("/tools/runs/{key}")
def run(key: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = db.scalar(select(ToolRun).where(ToolRun.id == key, ToolRun.user_id == user.id))
    if not row:
        raise HTTPException(404, "Запуск не найден")
    return public_run(row)


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allow: bool
    digest: str | None = Field(default=None, max_length=64)
    # "Remember my choice" from the dialog. It never widens the scope by itself: the rule is bound
    # to this user, this run's own workspace and this exact tool, and irreversible actions ignore it.
    remember: bool = False
    # "Allow this category of action here": one approval for ordinary commands, Python, tests or
    # writes in this workspace instead of one click per invocation. Never for an irreversible,
    # credential or system action.
    remember_category: bool = False


def _confirm_error(error: ToolError):
    status = 404 if error.code == "not_found" else 409
    raise HTTPException(status, detail={"code": error.code, "message": error.code}) from error


def resume_if_unconsumed(key: str, user_id: str) -> None:
    """After a click, let a parked task continue when no live turn took the approval.

    A live chat turn consumes the approval inside ``wait_confirmation`` within a quarter second.
    If the row is still approved a few seconds later, the request that created it is gone (reload,
    reconnect, backend restart) and nothing would ever execute it — the exact "I clicked allow and
    nothing happens" case. The task is promoted to READY with auto-continue and the approved
    payload is granted to it once, so the retry does not ask the same question again.
    """
    from ..database import SessionLocal
    from ..tools.local import machine
    from ..tools.local.journal import append_event
    from ..tools.models import LocalTask
    from .confirmation import supersede
    from .permissions import grant_for_task

    with SessionLocal() as session:
        row = session.get(ToolRun, key)
        if row is None or row.user_id != user_id or row.status != "approved":
            return
        task = session.get(LocalTask, row.task_id) if row.task_id else None
        # A live turn consumes the approval and drives the tool itself. Only a task that is *parked*
        # on this confirmation needs the resume, and touching anything else would race that turn.
        if task is None or task.status != machine.WAITING_CONFIRMATION or task.stop_requested:
            return
        grant_for_task(session, task, tool_name=row.tool_name, digest_value=row.input_digest)
        supersede(session, row, reason="task_resume")
        facts = dict(task.facts or {})
        facts["auto_continue"] = True
        facts["task_continuation"] = True
        task.facts = facts
        if machine.can_transition(task.status, machine.RECOVERING):
            machine.transition(task, machine.RECOVERING)
        machine.transition(task, machine.READY)
        task.updated_at = now()
        append_event(session, task.id, "RESUMED", {"reason": "confirmation_approved"})
        session.commit()


def _schedule_resume(key: str, user_id: str) -> None:
    """Run the resume off the request path.

    It must not hold the confirm response open: the answer is already committed, and a client
    (or a test) that waits three more seconds for its 200 would look like the click did nothing.
    """

    def run() -> None:
        try:
            resume_if_unconsumed(key, user_id)
        except Exception:  # noqa: BLE001 - a resume failure is retried by the next click/monitor
            logger.warning("confirmation_resume_failed", exc_info=True)

    timer = threading.Timer(RESUME_DELAY_SECONDS, run)
    timer.daemon = True
    timer.start()


@router.post("/tools/runs/{key}/confirm")
def confirm(
    key: str,
    body: Confirmation,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    from .confirmation import confirm_allow, confirm_deny
    from .models import LocalTask
    from .permissions import (
        AUTO_CATEGORIES,
        category_of_name,
        grant_for_task,
        remember,
        scope_host,
        task_workspace,
    )

    remembered = None
    remembered_category = None
    try:
        if body.allow:
            row = confirm_allow(db, run_id=key, user_id=user.id, digest_value=body.digest)
            task = db.get(LocalTask, row.task_id) if row.task_id else None
            workspace = task_workspace(task)
            reversible = str(row.risk_level or "") != "CRITICAL"
            host = scope_host(dict(row.input_summary or {}))
            if body.remember and workspace and reversible:
                rule = remember(
                    db,
                    user_id=user.id,
                    workspace=workspace,
                    tool_name=row.tool_name,
                    capability=(row.result_metadata or {}).get("capability", ""),
                    constraints={"host": host} if host else {},
                )
                remembered = rule.id if rule is not None else None
            if (
                body.remember_category
                and workspace
                and str(row.risk_level or "") not in {"CRITICAL", "SENSITIVE"}
            ):
                category = category_of_name(row.tool_name, "", row.risk_level)
                if category in AUTO_CATEGORIES:
                    rule = remember(
                        db,
                        user_id=user.id,
                        workspace=workspace,
                        tool_name="*",
                        capability=category,
                        constraints={"host": host} if host else {},
                        kind="category",
                    )
                    remembered_category = category if rule is not None else None
            # A resumed retry of this exact payload is already answered.
            grant_for_task(db, task, tool_name=row.tool_name, digest_value=row.input_digest)
            _schedule_resume(key, user.id)
        else:
            confirm_deny(db, run_id=key, user_id=user.id)
    except ToolError as error:
        db.rollback()
        # A second click on a decision that is already made is not an error: the click did what it
        # says. Reporting 409 here made a double submit look like a failure.
        if error.code == "confirmation_already_used":
            existing = db.get(ToolRun, key)
            if (
                existing is not None
                and existing.user_id == user.id
                and existing.status
                in {
                    "approved",
                    "consumed",
                }
            ):
                return {"status": "approved", "already": True, "remembered": None}
        _confirm_error(error)
    db.commit()
    return {
        "status": "approved" if body.allow else "stopped",
        "already": False,
        "remembered": remembered,
        "remembered_category": remembered_category,
    }


class PermissionOut(BaseModel):
    id: str
    tool_name: str
    workspace: str
    capability: str
    kind: str = "tool"
    constraints: dict
    created_at: Any = None
    last_used_at: Any = None
    uses: int = 0
    revoked: bool = False


def _permission_out(row) -> dict:
    return {
        "id": row.id,
        "tool_name": row.tool_name,
        "workspace": row.workspace,
        "capability": row.capability,
        "kind": getattr(row, "kind", "tool") or "tool",
        "constraints": row.constraints or {},
        "created_at": row.created_at,
        "last_used_at": row.last_used_at,
        "uses": int(row.uses or 0),
        "revoked": row.revoked_at is not None,
    }


@router.get("/tools/permissions")
def permissions(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Everything the user has saved, including revoked rows, so the state is honest."""
    from .models import ToolPermission

    rows = db.scalars(
        select(ToolPermission)
        .where(ToolPermission.user_id == user.id)
        .order_by(ToolPermission.created_at.desc())
        .limit(200)
    ).all()
    return [_permission_out(row) for row in rows]


@router.delete("/tools/permissions/{key}")
def revoke_permission(key: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from .permissions import revoke

    if not revoke(db, user_id=user.id, rule_id=key):
        raise HTTPException(404, "Правило не найдено")
    return {"revoked": True}


@router.delete("/tools/permissions")
def revoke_every_permission(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from .permissions import revoke_all

    return {"revoked": revoke_all(db, user_id=user.id)}


@router.post("/tools/devices/{key}/forget")
def forget_device(key: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = db.scalar(select(PairedDevice).where(PairedDevice.id == key, PairedDevice.user_id == user.id))
    if not row or row.revoked_at:
        raise HTTPException(404, "Устройство не найдено")
    row.revoked_at = now()
    db.commit()
    return {"revoked": True, "device_id": row.id}


@router.post("/tools/devices/{key}/rotate")
def rotate_device(key: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from .local.devices import hash_credential, issue_credential, public_device

    row = db.scalar(select(PairedDevice).where(PairedDevice.id == key, PairedDevice.user_id == user.id))
    if not row or row.revoked_at:
        raise HTTPException(404, "Устройство не найдено")
    credential = issue_credential()
    row.credential_hash = hash_credential(credential)
    row.last_seen = now()
    db.commit()
    payload = public_device(row)
    payload["credential"] = credential
    return payload


def _label_used(content: str | None, label: str) -> bool:
    """Did the answer actually cite this source?

    A source that was fetched but never referenced informed nothing. Detecting the citation the
    product already asks the model to write (`[W1]`, `[T1]`) is the only honest way to claim
    «использовано», and it cannot overcount a page that was merely downloaded.
    """
    if not content or not label:
        return False
    return re.search(r"\[" + re.escape(label) + r"\]", content) is not None


@router.get("/messages/{key}/web-sources")
def sources(key: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    message = db.scalar(select(Message).join(Chat).where(Message.id == key, Chat.user_id == user.id))
    if not message:
        raise HTTPException(404, "Сообщение не найдено")
    return [
        {**public_source(row), "used": _label_used(message.content, row.label)}
        for row in db.scalars(
            select(WebSourceSnapshot)
            .where(WebSourceSnapshot.generation_id == key, WebSourceSnapshot.user_id == user.id)
            .order_by(WebSourceSnapshot.rank)
        )
    ]


@router.post("/tools/devices/pair")
def pair_device(body: PairRequest, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from .local.devices import hash_credential, issue_credential

    credential = issue_credential()
    if body.previous_device_id:
        previous = db.scalar(
            select(PairedDevice).where(
                PairedDevice.id == body.previous_device_id,
                PairedDevice.user_id == user.id,
                PairedDevice.revoked_at.is_(None),
            )
        )
        if previous is not None:
            # A deliberate re-pair supersedes the old row. It is revoked, never deleted: the
            # audit trail and any historical tool runs keep a valid device reference.
            previous.revoked_at = now()
    row = PairedDevice(
        user_id=user.id,
        display_name=body.display_name,
        platform=body.platform,
        capabilities={"tools": body.capabilities},
        credential_hash=hash_credential(credential),
        last_seen=now(),
    )
    db.add(row)
    db.commit()
    if body.previous_device_id:
        # A re-pair is the same installation asking for a new credential, so open tasks that were
        # bound to the old row belong to this host. Moving them here keeps automatic revive
        # working without ever letting an unrelated device adopt someone else's task.
        from .local import machine
        from .models import LocalTask

        for task in db.scalars(
            select(LocalTask).where(
                LocalTask.user_id == user.id,
                LocalTask.device_id == body.previous_device_id,
                LocalTask.status.notin_(machine.TERMINAL),
            )
        ):
            task.device_id = row.id
        db.commit()
    payload = public_device(row)
    payload["credential"] = credential
    return payload


@router.get("/tools/devices")
def list_devices(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [
        public_device(row)
        for row in db.scalars(select(PairedDevice).where(PairedDevice.user_id == user.id))
        if not row.revoked_at
    ]


@router.post("/tools/devices/heartbeat")
def device_heartbeat(device: PairedDevice = Depends(_device)):
    return public_device(device)


@router.get("/tools/devices/jobs")
def device_jobs(
    user: User = Depends(current_user), db: Session = Depends(get_db), device: PairedDevice = Depends(_device)
):
    """Hand the device the jobs it may run, claiming an unclaimed one at most once.

    The claim is the durable guard against a duplicate side effect: a poll that does not
    change the stored claim hands back the *same* lease, so a device that lost its result
    POST can retry delivery without a second execution. An expired lease that never began
    executing is released so the job can be claimed again; a started lease is never
    released, because its effect may already have run.
    """
    from .host_protocol import (
        CLAIM_TTL_SECONDS,
        CLAIMED,
        PENDING,
        RESULT_AWAITING_ACK,
        STARTED,
        claim_expired,
        new_claim_id,
    )

    current = now()
    candidates = db.scalars(
        select(ToolRun)
        .where(
            ToolRun.user_id == user.id,
            ToolRun.assigned_device_id == device.id,
            ToolRun.status.in_([PENDING, CLAIMED, STARTED, RESULT_AWAITING_ACK]),
        )
        .order_by(ToolRun.started_at)
    ).all()
    jobs = []
    for row in candidates:
        if row.status != PENDING:
            released = False
            if (
                row.status == CLAIMED
                and row.claim_owner == device.id
                and row.exec_started_at is None
                and claim_expired(row.claim_expires_at, current)
            ):
                db.execute(
                    update(ToolRun)
                    .where(ToolRun.id == row.id, ToolRun.status == CLAIMED, ToolRun.claim_id == row.claim_id)
                    .values(
                        status=PENDING,
                        claim_id=None,
                        claim_owner=None,
                        claimed_at=None,
                        claim_expires_at=None,
                    )
                    .execution_options(synchronize_session=False)
                )
                db.commit()
                # expire_on_commit is off, so the in-session row is still the pre-UPDATE copy.
                db.refresh(row)
                released = True
            if not released:
                # This device's own in-flight job: it must be able to finish or retry delivery.
                jobs.append(public_job(row))
                continue
        claim_id = new_claim_id()
        changed = db.execute(
            update(ToolRun)
            .where(ToolRun.id == row.id, ToolRun.status == PENDING)
            .values(
                status=CLAIMED,
                claim_id=claim_id,
                claim_owner=device.id,
                claimed_at=now(),
                claim_expires_at=now() + timedelta(seconds=CLAIM_TTL_SECONDS),
                attempt_count=ToolRun.attempt_count + 1,
            )
            .execution_options(synchronize_session=False)
        )
        db.commit()
        # An UPDATE always runs on a cursor; the base Result type does not expose rowcount.
        if cast("CursorResult[Any]", changed).rowcount != 1:
            # Another poll claimed it first. Nothing was created and nothing will run here.
            continue
        db.refresh(row)
        jobs.append(public_job(row))
    return jobs


def _load_host_run(db: Session, key: str, user: User, device: PairedDevice) -> ToolRun:
    row = db.scalar(
        select(ToolRun).where(
            ToolRun.id == key,
            ToolRun.user_id == user.id,
            ToolRun.assigned_device_id == device.id,
        )
    )
    if not row:
        raise HTTPException(404, "Запуск не найден")
    return row


@router.post("/tools/runs/{key}/host-started")
def host_started(
    key: str,
    body: HostClaim,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    device: PairedDevice = Depends(_device),
):
    """Record that the device is about to perform the effect.

    After this the lease is no longer releasable: a crash from here on leaves an effect of
    unknown outcome, so the backend must not hand the job to anyone else to run again.
    """
    from .host_protocol import CLAIMED, STARTED

    row = _load_host_run(db, key, user, device)
    if row.claim_id and body.claim_id and body.claim_id != row.claim_id:
        raise HTTPException(409, "claim_mismatch")
    if row.status == STARTED:
        return {"status": STARTED, "claim_id": row.claim_id}
    if row.status != CLAIMED:
        # Already delivered, unknown or terminal: never claim a start that did not happen.
        return {"status": row.status, "claim_id": row.claim_id}
    changed = db.execute(
        update(ToolRun)
        .where(ToolRun.id == key, ToolRun.status == CLAIMED, ToolRun.claim_id == row.claim_id)
        .values(status=STARTED, exec_started_at=now())
        .execution_options(synchronize_session=False)
    )
    db.commit()
    if cast("CursorResult[Any]", changed).rowcount != 1:
        raise HTTPException(409, "claim_mismatch")
    return {"status": STARTED, "claim_id": row.claim_id}


@router.post("/tools/runs/{key}/host-result")
def host_result(
    key: str,
    body: HostResult,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    device: PairedDevice = Depends(_device),
):
    from .host_protocol import (
        CLAIMED,
        IN_FLIGHT,
        RESULT_AWAITING_ACK,
        STARTED,
        UNKNOWN,
        result_digest,
    )
    from .security import sanitized

    row = _load_host_run(db, key, user, device)
    if row.claim_id and body.claim_id and body.claim_id != row.claim_id:
        raise HTTPException(409, "claim_mismatch")
    if row.input_digest != body.digest:
        raise HTTPException(409, "confirmation_mismatch")
    if row.status == UNKNOWN:
        # Idempotent: a device retrying a delivery of an unknown outcome gets the same answer.
        return {"status": UNKNOWN, "claim_id": row.claim_id}
    if row.status not in IN_FLIGHT:
        raise HTTPException(409, "already_delivered")
    metadata = {
        **row.result_metadata,
        "host_result": {
            "exit_code": body.exit_code,
            "stdout": sanitized(body.stdout, (), 20000),
            "stderr": sanitized(body.stderr, (), 20000),
            "text": sanitized(body.text or body.stdout, (), 20000),
            **{
                field: body.metadata[field]
                for field in (
                    "cwd",
                    "before_sha256",
                    "after_sha256",
                    "sha256",
                    "digest",
                    "path",
                    "pid",
                    "os_version",
                    "cpu_logical_processors",
                    "ram_total_mb",
                    "ram_avail_mb",
                    "system_disk_free_gb",
                    "desktop",
                    "documents",
                    "downloads",
                    "files_changed",
                    "conflict",
                    "error",
                    "reference",
                    "available",
                    "executed",
                    "armed",
                    "branch",
                    "dirty",
                    "status",
                    "started_by_alex",
                    "verified_dead",
                    *(("package_id", "version", "verified") if row.tool_name == "install_software" else ()),
                    "tool_run_id",
                )
                if field in body.metadata
            },
        },
    }
    delivered = metadata["host_result"]
    digest_value = result_digest(
        status=body.status,
        exit_code=body.exit_code,
        stdout=delivered["stdout"],
        stderr=delivered["stderr"],
        text=delivered["text"],
        metadata=delivered,
    )
    if body.status == UNKNOWN:
        # The device cannot tell whether its effect ran. Record that honestly and stop: nothing
        # here is a success and nothing repeats the command.
        changed = db.execute(
            update(ToolRun)
            .where(
                ToolRun.id == key, ToolRun.status.in_([CLAIMED, STARTED]), ToolRun.claim_id == row.claim_id
            )
            .values(
                status=UNKNOWN,
                error_code="host_result_unknown",
                result_metadata=metadata,
                finished_at=now(),
            )
            .execution_options(synchronize_session=False)
        )
        db.commit()
        if cast("CursorResult[Any]", changed).rowcount != 1:
            raise HTTPException(409, "claim_mismatch")
        return {"status": UNKNOWN, "claim_id": row.claim_id}
    if row.status == RESULT_AWAITING_ACK:
        # A re-delivery of the same result is not a conflict; a different one is.
        if row.result_digest != digest_value:
            raise HTTPException(409, "result_conflict")
        return {"status": RESULT_AWAITING_ACK, "claim_id": row.claim_id}
    changed = db.execute(
        update(ToolRun)
        .where(ToolRun.id == key, ToolRun.status.in_([CLAIMED, STARTED]), ToolRun.claim_id == row.claim_id)
        .values(status=RESULT_AWAITING_ACK, result_digest=digest_value, result_metadata=metadata)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    if cast("CursorResult[Any]", changed).rowcount != 1:
        raise HTTPException(409, "Результат уже принят")
    return {"status": RESULT_AWAITING_ACK, "claim_id": row.claim_id}


@router.post("/tools/runs/{key}/host-ack")
def host_ack(
    key: str,
    body: HostClaim,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    device: PairedDevice = Depends(_device),
):
    """Acknowledge a delivered result so the device may clear its local journal.

    Idempotent and accepted after the executor has already consumed the result, so a device
    that lost the response can confirm receipt on its next poll without a second execution.
    """
    from .host_protocol import ACKNOWLEDGED, COMPLETED, RESULT_AWAITING_ACK

    row = _load_host_run(db, key, user, device)
    if row.claim_id and body.claim_id and body.claim_id != row.claim_id:
        raise HTTPException(409, "claim_mismatch")
    if row.status == ACKNOWLEDGED or row.acknowledged_at is not None:
        return {"status": ACKNOWLEDGED, "claim_id": row.claim_id}
    if row.status not in {RESULT_AWAITING_ACK, COMPLETED}:
        raise HTTPException(409, "not_delivered")
    row.status = ACKNOWLEDGED
    row.acknowledged_at = now()
    db.commit()
    return {"status": ACKNOWLEDGED, "claim_id": row.claim_id}
