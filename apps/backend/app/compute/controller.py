import asyncio
import hashlib
import re
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, cast
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings
from ..database import SessionLocal
from ..models import Chat, Message, User, now
from ..providers import LlamaCppProvider
from ..security import can_start_compute
from . import candidates as candidate_policy
from . import lease, lease_remote
from . import storage as storage_layout
from .models import (
    ComputeControl,
    ComputeEvent,
    ComputePreference,
    ComputeQuote,
    ComputeSession,
    GenerationUsage,
)
from .runpod_api import ERROR_MESSAGES, RunPodAPI, RunPodError
from .schemas import ComputePreferences, GpuOption, PodInfo, StartRequest, StopRequest

R9_PROFILE_INSTALLATION = "576fd860e2dbc0cbf23988282122e54588f5455cf9d63ddbf32e43e0fc9599c2"


def utc(value: datetime):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class ComputeBusy(HTTPException):
    """Another compute operation holds the global lease.

    A sibling of ``HTTPException`` on purpose: the routes already answer 409, while callers can
    tell transient lease contention from a real policy refusal and wait for it instead of failing
    the user's work. Nothing about the money policy is bypassed — a refusal is never this class.
    """

    def __init__(self, detail: str = "Операция compute уже выполняется. Дождитесь её завершения."):
        super().__init__(409, detail)


def estimate(session: ComputeSession, at: datetime):
    seconds = (
        0
        if not session.started_at
        else max(0, int((utc(session.stopped_at or at) - utc(session.started_at)).total_seconds()))
    )
    return seconds, (Decimal(seconds) / 3600 * session.hourly_rate).quantize(Decimal("0.000001"))


def control_row(db: Session) -> ComputeControl:
    """The singleton compute-control row. Created by the migration, so it always exists."""
    row = db.get(ComputeControl, 1)
    if row is None:  # pragma: no cover - the row is created by the schema
        raise RuntimeError("compute control row is missing")
    return row


def session_row(db: Session, session_id: str) -> ComputeSession:
    """Load a compute session the caller already read or inserted in this same operation."""
    row = db.get(ComputeSession, session_id)
    if row is None:  # pragma: no cover - compute sessions are never deleted
        raise RuntimeError("compute session row is missing")
    return row


class RunPodController:
    """Deployment-wide durable state machine; SQLite + PostgreSQL portable CAS lease.

    Every side effect has a committed intent before the HTTP call. Ambiguous create is
    reconciled by deterministic pod name and NEVER retried automatically.
    """

    def __init__(self, settings: Settings, api=None, sessions=SessionLocal, clock=now):
        self.settings, self.api, self.sessions, self.clock = (
            settings,
            api or RunPodAPI(settings),
            sessions,
            clock,
        )
        self.local_lock = asyncio.Lock()
        # A lease row outlives the process that took it. The first operation of a fresh controller
        # therefore reclaims it once: after a hard kill the old owner is provably gone, and leaving
        # the row for its 120 s would fail the first request of the new process (a resumed
        # generation) with `ComputeBusy`.
        self._lease_reclaimed = False
        # Shared mode only: the Gateway owns the Pod, so readiness for a generation is the
        # Gateway's own state, supplied by the lifespan. ``None`` means "not shared".
        self.shared_ready: Callable[[], bool] | None = None
        self.llm = (
            LlamaCppProvider(settings, target=self.connection_target)
            if settings.llm_provider == "llamacpp"
            else None
        )

    def connection_target(self):
        if self.settings.llm_connection_mode == "static":
            return self.settings.llm_base_url
        with self.sessions() as db:
            control = control_row(db)
            row = db.get(ComputeSession, control.active_session_id) if control.active_session_id else None
            if not row or not row.managed or row.pending_stop or not row.pod_id or row.stopped_at:
                return None
            if not re.fullmatch(r"[a-zA-Z0-9-]{1,64}", row.pod_id):
                return None
            return f"https://{row.pod_id}-{self.settings.runpod_gateway_port}.proxy.runpod.net"

    def initialize(self):
        with self.sessions() as db:
            if not db.get(ComputeControl, 1):
                db.add(ComputeControl(id=1, search_state="offline"))
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
            if not self._lease_reclaimed:
                # Exactly once per controller instance (one backend process). A live lease from a
                # *different* process is not honoured here because this installation runs a single
                # backend, and a restart is the only way a new instance appears.
                db.execute(
                    update(ComputeControl)
                    .where(ComputeControl.id == 1, ComputeControl.lease_owner.is_not(None))
                    .values(lease_owner=None, lease_until=None)
                )
                db.commit()
                self._lease_reclaimed = True

    @asynccontextmanager
    async def operation(self, wait_seconds: float = 0.0):
        """Run one compute operation under the single global lease.

        The lease is what makes "one Pod, one provisioning attempt" true across processes. It is
        not a user-facing lock: the background monitor holds it for every tick (up to several
        provider round trips), so a chat request that arrives in that window used to fail with 409
        and take the whole generation down with it. `wait_seconds` gives a *user-facing* caller a
        bounded window to take the lease once the tick releases it; the monitor keeps 0 and simply
        skips its tick, which is free. Policy refusals are never retried here — they are values or
        non-409 errors, not lease contention.
        """
        async with self.local_lock:
            self.initialize()
            owner = str(uuid4())
            deadline = time.monotonic() + max(0.0, wait_seconds)
            while True:
                with self.sessions() as db:
                    result = db.execute(
                        update(ComputeControl)
                        .where(
                            ComputeControl.id == 1,
                            or_(
                                ComputeControl.lease_owner.is_(None),
                                ComputeControl.lease_until < self.clock(),
                            ),
                        )
                        .values(lease_owner=owner, lease_until=self.clock() + timedelta(seconds=120))
                    )
                    db.commit()
                    # An UPDATE always runs on a cursor; the base Result type does not expose rowcount.
                    acquired = cast("CursorResult[Any]", result).rowcount == 1
                if acquired:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ComputeBusy("Операция compute уже выполняется. Дождитесь её завершения.")
                await asyncio.sleep(min(0.25, remaining))
            try:
                async with asyncio.timeout(90):
                    yield
            except TimeoutError:
                raise RunPodError("runpod_timeout", 504) from None
            finally:
                with self.sessions() as db:
                    db.execute(
                        update(ComputeControl)
                        .where(ComputeControl.id == 1, ComputeControl.lease_owner == owner)
                        .values(lease_owner=None, lease_until=None)
                    )
                    db.commit()

    def apply_r9_compute_profile(self):
        """One-time fleet setting for the enrolled second Windows installation.

        Use the public installation ID, never its credential or the PC name.
        Do not guess between local profiles or modify a running session.
        """
        settings = self.settings
        if settings.alex_ai_mode != "shared" or not settings.alex_gateway_installation_id:
            return
        fingerprint = hashlib.sha256(settings.alex_gateway_installation_id.encode()).hexdigest()
        if fingerprint != R9_PROFILE_INSTALLATION:
            return
        marker = "r9_compute_profile"
        with self.sessions() as db:
            if db.get(ComputeEvent, marker):
                return
            users = db.scalars(select(Chat.user_id).distinct().limit(2)).all()
            if len(users) != 1:
                return
            user_id = users[0]
            prefs = ComputePreferences(
                max_hourly_price=Decimal("3"), session_budget=Decimal("5"),
                selection="automatic", strategy="balanced", min_vram_gb=48,
                auto_connect=True, auto_search=True, search_interval=30,
                auto_stop_minutes=10, wait_for_capacity=True, allow_community=False,
                background_start=False, auto_start=False,
            ).enforce(settings)
            db.merge(ComputePreference(user_id=user_id, values=prefs.model_dump(mode="json")))
            db.add(ComputeEvent(id=marker, actor_id=user_id, kind=marker))
            db.commit()

    def preferences(self, user_id):
        with self.sessions() as db:
            row = db.get(ComputePreference, user_id)
            if not row:
                return ComputePreferences.defaults(self.settings)
            values = dict(row.values or {})
            return ComputePreferences.model_validate(values)

    def save_preferences(self, user_id, preferences):
        preferences.enforce(self.settings)
        with self.sessions() as db:
            row = db.get(ComputePreference, user_id)
            if row:
                row.values = preferences.model_dump(mode="json")
            else:
                db.add(ComputePreference(user_id=user_id, values=preferences.model_dump(mode="json")))
            db.commit()
        return preferences

    def _lease_wait(self) -> float:
        """Bounded wait for the global lease, for operations the user is waiting on.

        A transient collision with the 5-second monitor tick is not a policy answer, so it must not
        end a generation. The background tick itself keeps a zero wait and skips.
        """
        return max(0.0, float(getattr(self.settings, "compute_lease_wait_seconds", 12) or 0))

    async def update_preferences(self, user, preferences):
        async with self.operation(wait_seconds=self._lease_wait()):
            preferences.enforce(self.settings)
            with self.sessions() as db:
                control = control_row(db)
                row = db.get(ComputeSession, control.active_session_id) if control.active_session_id else None
                if row and row.managed and (row.started_by_user_id == user.id or user.role == "admin"):
                    # Saving your own policy never rewrites somebody else's running session.
                    row.session_budget = preferences.session_budget
                    row.max_hourly_price = preferences.max_hourly_price
                    row.auto_stop_minutes = preferences.auto_stop_minutes
                    row.updated_at = self.clock()
                if control.search_user_id == user.id:
                    searching = control.next_search_at is not None
                    control.search_settings = preferences.model_dump(mode="json")
                    control.search_quote_id = None
                    control.next_search_at = (
                        self.clock()
                        if searching and (preferences.auto_search or preferences.auto_connect)
                        else None
                    )
                    if not row:
                        control.search_state = "searching" if control.next_search_at else "offline"
                saved_preferences = db.get(ComputePreference, user.id)
                values = preferences.model_dump(mode="json")
                if saved_preferences:
                    saved_preferences.values = values
                else:
                    db.add(ComputePreference(user_id=user.id, values=values))
                db.commit()
        return preferences

    def event(self, db, kind, session=None, actor=None, code=None):
        db.add(
            ComputeEvent(
                session_id=session.id if session else None,
                actor_id=actor,
                kind=kind,
                code=code,
                created_at=self.clock(),
            )
        )

    def rate_limit(self, user_id, action):
        with self.sessions() as db:
            count = db.scalar(
                select(func.count())
                .select_from(ComputeEvent)
                .where(
                    ComputeEvent.actor_id == user_id,
                    ComputeEvent.kind.in_(["start_requested", "stop_requested"]),
                    ComputeEvent.created_at >= self.clock() - timedelta(minutes=1),
                )
            )
            if count is None:  # pragma: no cover - an aggregate COUNT always returns a row
                raise RuntimeError("compute event count is missing")
            if count >= 6:
                raise HTTPException(429, "Слишком много операций compute. Повторите через минуту.")
            self.event(db, action + "_requested", actor=user_id)
            db.commit()

    def active_generations(self, db):
        return db.scalar(
            select(func.count()).select_from(GenerationUsage).where(GenerationUsage.completed_at.is_(None))
        )

    def session_out(self, session, admin=False, user=None):
        seconds, cost = estimate(session, self.clock())
        owner = bool(user and getattr(user, "id", None) == session.started_by_user_id)
        admin = bool(admin or (user and getattr(user, "role", None) == "admin"))
        data = {
            "id": session.id,
            "gpu_type": session.gpu_type,
            "gpu_vram_mb": session.gpu_vram_mb,
            "hourly_rate": float(session.hourly_rate),
            "status": session.status,
            "started_at": utc(session.started_at).isoformat() if session.started_at else None,
            "ready_at": utc(session.ready_at).isoformat() if session.ready_at else None,
            "stopped_at": utc(session.stopped_at).isoformat() if session.stopped_at else None,
            "created_at": utc(session.created_at).isoformat(),
            "billable_seconds": seconds,
            "estimated_cost": float(cost),
            "actual_cost": float(session.actual_cost) if session.actual_cost is not None else None,
            "session_budget": float(session.session_budget),
            "max_hourly_price": float(session.max_hourly_price),
            "auto_stop_minutes": session.auto_stop_minutes,
            "pending_stop": session.pending_stop,
            "stop_reason": session.stop_reason,
            "error_code": session.error_code,
            "managed": session.managed,
            "managed_lifecycle": session.managed,
            "created_by_alex": session.created_by_alex,
            "adopted_by_alex": session.adopted_by_alex,
            "datacenter": session.datacenter,
        }
        if admin or owner:
            data["pod_id"] = session.pod_id
        if admin:
            data.update(
                network_volume_id=session.network_volume_id,
                started_by_user_id=session.started_by_user_id,
            )
        return data

    def active_session(self):
        """Read-only: the tracked compute session, if any. Never starts, adopts or stops anything."""
        with self.sessions() as db:
            control = control_row(db)
            if not control.active_session_id:
                return None
            return db.get(ComputeSession, control.active_session_id)

    def gpu_active(self):
        """Read-only: is tracked compute currently billable? Used to pick the balance refresh interval."""
        session = self.active_session()
        return bool(session and session.started_at and not session.stopped_at)

    def get_compute_status(self, user: User):
        self.initialize()
        with self.sessions() as db:
            control = control_row(db)
            session = db.get(ComputeSession, control.active_session_id) if control.active_session_id else None
            active = self.active_generations(db)
            state = session.status if session else control.search_state
            if state == "ready" and active:
                state = "generating"
            if not self.api.configured:
                state = "not_configured"
            error_code = session.error_code if session else control.error_code
            return {
                "configured": self.api.configured,
                "state": state,
                "session": self.session_out(session, user=user) if session else None,
                "can_control": can_start_compute(user),
                "active_generations": active,
                "active_users": [
                    {"id": uid, "email": email}
                    for uid, email in db.execute(
                        select(User.id, User.email)
                        .join(GenerationUsage, GenerationUsage.user_id == User.id)
                        .where(GenerationUsage.completed_at.is_(None), GenerationUsage.provider == "llamacpp")
                        .distinct()
                    )
                ]
                if user.role == "admin"
                else [],
                "queued_requests": 0,
                "error_code": error_code,
                "message": ERROR_MESSAGES.get(error_code) if error_code else None,
                "server_now": self.clock().isoformat(),
                "next_search_at": utc(control.next_search_at).isoformat() if control.next_search_at else None,
                "quote_id": control.search_quote_id if control.search_user_id == user.id else None,
                "can_cancel_search": control.search_user_id == user.id or user.role == "admin",
                "preferences": self.preferences(user.id).model_dump(mode="json"),
                "search_preferences": control.search_settings if control.next_search_at else None,
                "limits": {
                    "min_vram_gb": self.settings.runpod_min_vram_gb,
                    "max_hourly_price": 100,
                    "session_budget": 1000,
                },
                "datacenter": self.settings.runpod_datacenter,
                # What the allocator may use here, and why: the same shape the Gateway reports,
                # so the panel can state the cloud-tier policy instead of guessing at it.
                "policy": self.allocation_policy_payload(),
                "model": self.settings.llm_model,
                "technical": {
                    "runpod": "configured" if self.api.configured else "not_configured",
                    "provider": self.settings.llm_provider,
                    "storage_monthly_cost": None,
                    "storage_cost_note": "Network Volume оплачивается отдельно; API не предоставляет текущий месячный тариф.",
                },
            }

    get_current_compute = get_compute_status
    get_cost_status = get_compute_status

    def primary_placement(self) -> candidate_policy.Placement:
        """The placement this deployment runs on, from the *storage* it is configured with.

        A regional Network Volume can only be mounted in its own datacenter, so the datacenter is
        the volume's. A global volume belongs to none, so its declared home is only a preference
        and the allocator may book the card wherever the catalogue reports stock.
        """
        if self.settings.runpod_storage_mode == storage_layout.GLOBAL_VOLUME:
            return candidate_policy.Placement(
                datacenter=self.settings.runpod_datacenter,
                volume_id=self.settings.runpod_global_volume_id,
                storage_type=storage_layout.GLOBAL_VOLUME,
            )
        return candidate_policy.Placement(
            datacenter=self.settings.runpod_datacenter,
            volume_id=self.settings.runpod_network_volume_id,
            storage_type=storage_layout.REGIONAL_VOLUME,
        )

    def storage_payload(self) -> dict:
        """Where the model is mounted, derived from the configured storage, plus its verdict.

        READ-ONLY and never secret. The measured ``start-llm.sh`` writes its log and pid file next
        to the model, so a global (object-backed) mount is reported as an incompatible launch path
        until the script is changed to write elsewhere. Saying so here is the point: a switch that
        silently creates a Pod that cannot serve the model is worse than an honest refusal.
        """
        mode = self.settings.runpod_storage_mode
        is_global = mode == storage_layout.GLOBAL_VOLUME
        plan = storage_layout.resolve(
            (
                storage_layout.Attachment(
                    mode=mode,
                    volume_id=(
                        self.settings.runpod_global_volume_id
                        if is_global
                        else self.settings.runpod_network_volume_id
                    ),
                    mount_path=self.settings.runpod_global_mount_path if is_global else "",
                    has_model=True,
                    has_runtime=True,
                ),
            )
        )
        verdict, reasons = storage_layout.check_compatibility(plan)
        return {
            **plan.audit(),
            "compatibility": verdict,
            "compatibility_reasons": list(reasons),
            "launch_path_writes_to_storage": True,
            "runtime_on_storage": True,
        }

    def allocation_policy_payload(self) -> dict:
        """The allocation policy of this deployment, in the product's own words.

        Read-only and never secret. Direct mode and the Gateway report the same shape, so a panel
        can say whether the second cloud tier is available *here* and what blocks it, rather than
        offering a switch that silently does nothing.
        """
        placements = candidate_policy.parse_placements(
            self.settings.runpod_datacenters,
            primary=self.primary_placement(),
        )
        allow = bool(self.settings.runpod_allow_community_cloud)
        blocked = candidate_policy.community_blocked_by(allow_community=allow, placements=placements)
        return {
            "cloud_tiers": list(candidate_policy.cloud_tiers(allow_community=allow)),
            "community_allowed": blocked is None,
            "community_blocked_by": blocked,
            "datacenters": [item.audit() for item in placements],
            "candidate_limit": candidate_policy.MAX_CANDIDATE_ATTEMPTS,
            "candidate_call_timeout_seconds": candidate_policy.CANDIDATE_CALL_TIMEOUT_SECONDS,
            "allocation_timeout_seconds": candidate_policy.ALLOCATION_WINDOW_SECONDS,
            "storage": self.storage_payload(),
        }

    async def list_gpu_options(self, user_id):
        prefs = self.preferences(user_id).enforce(self.settings)
        await self.api.volume()
        options, _ = self.placement_options(await self.api.gpu_offers(), prefs)
        return options

    def _placement_plan(self, rows, prefs):
        """The one ordered candidate set every decision in this controller starts from."""
        placements = candidate_policy.parse_placements(
            self.settings.runpod_datacenters,
            primary=self.primary_placement(),
        )
        return candidate_policy.build_plan(
            rows,
            min_vram_gb=prefs.min_vram_gb,
            max_hourly_price=prefs.max_hourly_price,
            placements=placements,
            tiers=candidate_policy.cloud_tiers(
                allow_community=bool(prefs.allow_community and self.settings.runpod_allow_community_cloud)
            ),
            selection="manual" if prefs.gpu_id else prefs.selection,
            gpu_id=prefs.gpu_id,
            strategy=prefs.strategy,
        )

    def placement_options(self, rows, prefs) -> tuple[list[GpuOption], str | None]:
        """What the user may start right now, across every placement the model can be mounted in.

        The quote used to be projected from the configured datacenter alone. A second Network
        Volume with a bookable card was therefore invisible: the search answered
        `gpu_unavailable` for US-TX-3 while the allocator could have booked exactly that card one
        datacenter over, and the window told the user there was no GPU at all. The candidate
        policy is the one place that decides bookability, so the quote reads it too.
        """
        plan = self._placement_plan(rows, prefs)
        options: dict[str, GpuOption] = {}
        for candidate in plan.candidates:
            if candidate.gpu_id in options:
                continue
            options[candidate.gpu_id] = GpuOption(
                id=candidate.gpu_id,
                name=candidate.gpu_name,
                vram_gb=candidate.vram_gb,
                hourly_rate=candidate.hourly_rate,
                availability=candidate.availability,
                compatible=True,
                selectable=True,
            )
        # Keep every card the single-placement projection used to explain, so the GPU table can
        # still say "нет в наличии" or "выше вашего предела" instead of hiding it.
        for option in self.api.project_options(rows, prefs):
            if option.id not in options:
                options[option.id] = option
        ordered = sorted(options.values(), key=lambda gpu: (gpu.hourly_rate, gpu.id))
        code = None if any(option.selectable for option in ordered) else plan.reason
        return ordered, code

    async def _search(self, user_id, prefs):
        prefs.enforce(self.settings)
        await self.api.volume()
        options, code = self.placement_options(await self.api.gpu_offers(), prefs)
        available = [gpu for gpu in options if gpu.selectable]
        with self.sessions() as db:
            control = control_row(db)
            quote = ComputeQuote(
                user_id=user_id,
                options=[gpu.model_dump(mode="json") for gpu in options],
                preferences=prefs.model_dump(mode="json"),
                expires_at=self.clock() + timedelta(seconds=90),
                created_at=self.clock(),
            )
            db.add(quote)
            db.flush()
            control.search_user_id, control.search_settings, control.search_quote_id = (
                user_id,
                prefs.model_dump(mode="json"),
                quote.id,
            )
            control.search_state = (
                "gpu_found"
                if available
                else "searching"
                if (prefs.auto_search or prefs.auto_connect)
                else "no_gpu"
            )
            control.next_search_at = (
                self.clock() + timedelta(seconds=prefs.search_interval)
                if (prefs.auto_search or prefs.auto_connect) and (not available or prefs.auto_connect)
                else None
            )
            control.error_code = code
            db.commit()
            return {
                "quote_id": quote.id,
                "expires_at": utc(quote.expires_at).isoformat(),
                "options": options,
                "selected_gpu_id": available[0].id if available and prefs.selection == "automatic" else None,
                "preferences": prefs,
                "error_code": code,
            }

    async def search_gpu(self, user, prefs):
        # An explicit search (the Compute button) is a start request: it lifts manual-off.
        self._allow_manual()
        async with self.operation(wait_seconds=self._lease_wait()):
            with self.sessions() as db:
                control = control_row(db)
                if control.active_session_id:
                    return {"existing": True, "status": self.get_compute_status(user)}
            self.save_preferences(user.id, prefs)
            quote = await self._search(user.id, prefs)
            return await self.auto_connect(user.id, prefs, quote)

    async def auto_connect(self, user_id, prefs, quote):
        if not prefs.auto_connect:
            return quote
        with self.sessions() as db:
            user = db.get(User, user_id)
            if not user or not can_start_compute(user):
                control = control_row(db)
                control.next_search_at = None
                control.search_state = "offline"
                control.search_quote_id = None
                db.commit()
                return quote
        gpu = next((g for g in quote["options"] if g.selectable), None)
        if not gpu:
            return quote
        try:
            result = await self._start_compute_locked(
                user,
                StartRequest(
                    quote_id=quote["quote_id"],
                    gpu_id=gpu.id,
                    idempotency_key="auto-" + quote["quote_id"],
                    confirmed=True,
                ),
            )
        except RunPodError as error:
            if error.code != "price_changed":
                raise
            self.resume_search(user.id, prefs)
            result = self.get_compute_status(user)
        return {"existing": True, "status": result}

    async def cancel_gpu_search(self, user):
        async with self.operation():
            with self.sessions() as db:
                control = control_row(db)
                if control.search_user_id not in (None, user.id) and user.role != "admin":
                    raise HTTPException(403, "Поиск может отменить инициатор или администратор")
                control.search_state, control.next_search_at, control.search_quote_id = "offline", None, None
                control.error_code = None
                self.event(db, "search_cancelled", actor=user.id)
                db.commit()
        return self.get_compute_status(user)

    def quote(self, user, quote_id):
        with self.sessions() as db:
            quote = db.get(ComputeQuote, quote_id)
            if not quote or quote.user_id != user.id:
                raise HTTPException(404, "Предложение не найдено")
            return {
                "quote_id": quote.id,
                "expires_at": utc(quote.expires_at).isoformat(),
                "options": quote.options,
                "preferences": quote.preferences,
            }

    def matches_volume(self, pod):
        return any(
            mount.get("volumeId") == self.settings.runpod_network_volume_id
            for mount in pod.mounts.get("network", [])
        )

    def new_session(self, user, request, gpu, prefs, managed=True):
        sid = str(uuid4())
        return ComputeSession(
            id=sid,
            started_by_user_id=user.id,
            idempotency_key=request.idempotency_key,
            pod_name="alex-llm-" + sid,
            network_volume_id=self.settings.runpod_network_volume_id,
            datacenter=self.settings.runpod_datacenter,
            gpu_type=gpu.id,
            gpu_vram_mb=gpu.vram_gb * 1024,
            hourly_rate=gpu.hourly_rate,
            max_hourly_price=prefs.max_hourly_price,
            session_budget=prefs.session_budget,
            auto_stop_minutes=prefs.auto_stop_minutes,
            managed=managed,
            created_by_alex=managed,
            adopted_by_alex=False,
            status="creating",
            last_activity_at=self.clock(),
            created_at=self.clock(),
            updated_at=self.clock(),
        )

    def resume_search(self, user_id, prefs):
        prefs = prefs.model_copy(update={"auto_search": True, "search_interval": 30})
        with self.sessions() as db:
            control = control_row(db)
            control.search_user_id = user_id
            control.search_settings = prefs.model_dump(mode="json")
            control.search_state = "searching"
            control.search_quote_id = None
            control.error_code = "no_compatible_gpu"
            control.next_search_at = self.clock() + timedelta(seconds=30)
            db.commit()

    async def start_compute(self, user, request: StartRequest):
        if self.settings.alex_ai_mode == "shared":
            raise RunPodError("gateway_managed_compute", 409)
        # An explicit Start is a user invitation, so it lifts a previous manual stop.
        self._allow_manual()
        async with self.operation(wait_seconds=self._lease_wait()):
            return await self._start_compute_locked(user, request)

    async def _start_compute_locked(self, user, request: StartRequest, managed_lifecycle=False):
        if self.llm and len(self.settings.llm_api_key) < 32:
            raise RunPodError("llm_key_missing", 422)
        with self.sessions() as db:
            control = control_row(db)
            existing = db.scalar(
                select(ComputeSession).where(ComputeSession.idempotency_key == request.idempotency_key)
            )
            if existing:
                if existing.started_by_user_id != user.id:
                    raise HTTPException(409, "Этот ключ запроса уже использован")
                return self.get_compute_status(user)
            if control.active_session_id:
                return self.get_compute_status(user)
            quote = db.get(ComputeQuote, request.quote_id)
            if not quote or quote.user_id != user.id:
                raise HTTPException(404, "Предложение не найдено")
            if control.search_quote_id != quote.id:
                raise RunPodError("price_changed", 409)
            if utc(quote.expires_at) <= self.clock():
                raise RunPodError("price_changed", 409)
            prefs = ComputePreferences.model_validate(quote.preferences).enforce(self.settings)
            approved = next(
                (GpuOption.model_validate(g) for g in quote.options if g["id"] == request.gpu_id), None
            )
            if (
                not approved
                or not approved.selectable
                or approved.hourly_rate > prefs.max_hourly_price
                or (prefs.gpu_id and approved.id != prefs.gpu_id)
            ):
                raise RunPodError("price_limit", 409)
            if prefs.selection == "automatic":
                cheapest = min(
                    (GpuOption.model_validate(g) for g in quote.options if g["selectable"]),
                    key=lambda gpu: (gpu.hourly_rate, gpu.id),
                )
                if approved.id != cheapest.id:
                    raise RunPodError("price_changed", 409)
        self.rate_limit(user.id, "start")
        await self.api.volume()
        pods = await self.api.list_pods()
        active_pods = [
            pod for pod in pods if self.matches_volume(pod) and pod.status not in {"EXITED", "TERMINATED"}
        ]
        if active_pods:
            if len(active_pods) > 1:
                raise RunPodError("multiple_compute", 409)
            pod = active_pods[0]
            if managed_lifecycle:
                await self._adopt_managed(user, pod)
                return self.get_compute_status(user)
            session = self.new_session(user, request, approved, prefs, managed=False)
            session.created_by_alex, session.adopted_by_alex = False, False
            session.pod_id, session.pod_name, session.status = pod.id, pod.name, "external_compute"
            session.gpu_type = pod.gpu.get("id", "Unknown GPU")
            session.hourly_rate = pod.cost
            session.gpu_vram_mb = 0  # Host RAM is not VRAM; do not infer it from pod.gpu.memory.
            if pod.started_at:
                session.started_at = utc(datetime.fromisoformat(pod.started_at.replace("Z", "+00:00")))
            with self.sessions() as db:
                db.add(session)
                db.flush()
                control_row(db).active_session_id = session.id
                db.commit()
            return self.get_compute_status(user)
        # Two reads of the same catalogue, deliberately kept in this order. The first is the
        # historical re-check of the *approved* card against the user's policy (a quote is a
        # confirmation: a price that moved means a new confirmation, never a silent change), and
        # it is the call site the direct-mode tests already exercise. The second is the wider
        # placement-aware read the walk needs, because the quote projection discards the
        # datacenter/tier detail by design.
        fresh = await self.api.gpu_options(prefs)
        rows = await self.api.gpu_offers()
        selected = next((gpu for gpu in fresh if gpu.id == approved.id and gpu.selectable), None)
        if selected and selected.hourly_rate > approved.hourly_rate:
            raise RunPodError("price_changed", 409)
        # A quote is a confirmation bound to one GPU id at one price. The walk below may therefore
        # only change the *slot* of that card (its datacenter, inside one tier order), while a
        # price that moved up or a card that is affordable nowhere still means a new confirmation.
        candidates = self.placement_candidates(rows, prefs, approved)
        if not candidates:
            if any(gpu.id == approved.id for gpu in fresh):
                # The GPU still exists but no longer fits the user's own policy: say so instead of
                # silently going back to searching (no silent price escalation either way).
                raise RunPodError("price_changed", 409)
            self.resume_search(user.id, prefs)
            return self.get_compute_status(user)
        # Fail closed: a paid Pod is never created unless the independent guard has proved, with its
        # own provider credential and a live tick, that it can stop it. This is the check that the
        # directive's A26 section requires; a missing URL is not "probably fine".
        if lease_remote.required(self.settings):
            guard_ok, guard_detail = lease_remote.ready(self.settings)
            if not guard_ok:
                with self.sessions() as db:
                    self.event(db, "lease_guard_refused", None, user.id)
                    control_row(db).error_code = "lease_guard_unavailable"
                    control_row(db).search_state = "offline"
                    db.commit()
                raise RunPodError("lease_guard_unavailable", 503)
        session = self.new_session(user, request, candidates[0][0], prefs)
        session.max_hourly_price = min(prefs.max_hourly_price, approved.hourly_rate)
        with self.sessions() as db:
            db.add(session)
            db.flush()
            control = control_row(db)
            control.active_session_id = session.id
            control.next_search_at, control.search_quote_id, control.error_code = None, None, None
            self.event(db, "creating", session, user.id)
            db.commit()
        # The allocation intent is registered *before* the provider call. From this moment the
        # independent guard knows the exact Pod name that may start billing; a process that dies
        # between the create and the lease registration leaves a resource the guard will still find
        # and stop. This is the only ordering that closes that window: registering afterwards is
        # exactly the gap a crash used to fall through.
        if lease_remote.required(self.settings):
            balance = 0.0
            try:
                snapshot = await self.api.account_balance()
                balance = float(snapshot.get("balance") or 0)
            except (RunPodError, TypeError, ValueError):
                # An unreadable balance must not become a zero: 0 means "unknown" to the intent and
                # the guard then relies on the session budget, which the user set.
                balance = 0.0
            registered, detail = lease_remote.intent(
                self.settings,
                session.pod_name,
                intent_id=session.id,
                session_id=session.id,
                gpu=str(candidates[0][0].id or ""),
                max_hourly=float(session.max_hourly_price or 0),
                session_budget=float(session.session_budget or 0),
                balance_usd=balance,
                created_at=str(session.created_at or ""),
            )
            if not registered:
                with self.sessions() as db:
                    row = session_row(db, session.id)
                    row.status, row.error_code, row.stopped_at = (
                        "error",
                        "lease_guard_unavailable",
                        self.clock(),
                    )
                    control = control_row(db)
                    control.active_session_id, control.search_state = None, "offline"
                    control.error_code = "lease_guard_unavailable"
                    self.event(db, "lease_intent_refused", row, user.id)
                    db.commit()
                raise RunPodError("lease_guard_unavailable", 503)
        # One total budget for the whole walk (never per candidate), and one bounded provider
        # call at a time: a candidate can never consume the budget that belongs to the others.
        deadline = self.clock() + timedelta(seconds=candidate_policy.ALLOCATION_WINDOW_SECONDS)
        for gpu, candidate in candidates:
            remaining = (deadline - self.clock()).total_seconds()
            if remaining <= 0:
                break
            with self.sessions() as db:
                row = session_row(db, session.id)
                row.gpu_type, row.gpu_vram_mb, row.hourly_rate = (
                    gpu.id,
                    gpu.vram_gb * 1024,
                    gpu.hourly_rate,
                )
                row.datacenter, row.network_volume_id = candidate.datacenter, candidate.volume_id
                row.status = "creating"
                db.commit()
            try:
                pod = await self.api.create_pod(
                    session.pod_name,
                    gpu,
                    cloud=candidate.cloud,
                    datacenter=candidate.datacenter,
                    volume_id=candidate.volume_id,
                    storage_type=candidate.storage_type,
                    timeout=min(float(candidate_policy.CANDIDATE_CALL_TIMEOUT_SECONDS), max(1.0, remaining)),
                )
            except RunPodError as error:
                if candidate_policy.create_verdict(error) == "walk":
                    # Nothing was created, so the next placement of the *same* approved card is
                    # tried at once: a start never waits for one machine, and never substitutes a
                    # different GPU (the confirmation is bound to this card and this price).
                    with self.sessions() as db:
                        self.event(db, "placement_refused", session_row(db, session.id), user.id, error.code)
                        db.commit()
                    continue
                with self.sessions() as db:
                    row = session_row(db, session.id)
                    unknown = (
                        error.code in {"runpod_timeout", "runpod_unavailable", "malformed_response"}
                        or error.status >= 500
                    )
                    row.status, row.error_code = (
                        ("create_unknown", "create_unknown") if unknown else ("error", error.code)
                    )
                    if not unknown:
                        row.stopped_at = self.clock()
                        control_row(db).active_session_id = None
                        control_row(db).error_code = error.code
                        control_row(db).search_state = "error"
                    self.event(db, row.status, row, user.id, row.error_code)
                    db.commit()
                if not unknown and lease_remote.configured(self.settings):
                    # A definitive refusal created nothing, so the intent must not stay open.
                    lease_remote.withdraw_intent(
                        self.settings, str(session.id), session_id=str(session.id)
                    )
                return self.get_compute_status(user)
            if not isinstance(pod, PodInfo):
                # `create_pod` also returns the dry-run request body. A body is not a created Pod:
                # recording it would put a non-existent id in the session and skip every guard.
                raise RunPodError("malformed_response", 502)
            with self.sessions() as db:
                row = session_row(db, session.id)
                row.pod_id, row.status = pod.id, "starting_pod"
                watch = self.record_pod(row, pod)
                self.event(db, "starting_pod", row, user.id)
                db.commit()
            if pod.cost > min(prefs.max_hourly_price, approved.hourly_rate):
                await self._terminate(session.id, "price_violation")
            elif (
                lease_remote.required(self.settings)
                and watch is not None
                and not watch.get("confirmed")
            ):
                # A created Pod the guard did not acknowledge is a Pod nothing would stop if this
                # process died now. Refuse to keep it: the terminate is the fail-closed path.
                await self._terminate(session.id, "lease_registration_failed")
            return self.get_compute_status(user)
        if lease_remote.configured(self.settings):
            # The walk ended without a Pod: withdraw the intent so the guard does not hold a window
            # open for an allocation that never happened.
            lease_remote.withdraw_intent(self.settings, str(session.id), session_id=str(session.id))
        with self.sessions() as db:
            row = session_row(db, session.id)
            row.status, row.error_code, row.stopped_at = "error", "placement_rejected", self.clock()
            control = control_row(db)
            control.active_session_id, control.search_state, control.error_code = (
                None,
                "no_gpu",
                "no_compatible_gpu",
            )
            db.commit()
        self.resume_search(user.id, prefs)
        return self.get_compute_status(user)

    def placement_candidates(self, rows, prefs, approved) -> list[tuple[GpuOption, Any]]:
        """The approved card in every placement the shared candidate policy allows.

        Direct mode starts from a *confirmation*: the user approved one GPU id at one price, and
        that payload is immutable (docs/compute-preferences.md). So the walk here never
        substitutes a different card and never raises the price — it only refuses to wait for one
        slot of the approved card, which is exactly what the shared policy orders.
        """
        placements = candidate_policy.parse_placements(
            self.settings.runpod_datacenters,
            primary=self.primary_placement(),
        )
        plan = candidate_policy.build_plan(
            rows,
            min_vram_gb=prefs.min_vram_gb,
            max_hourly_price=prefs.max_hourly_price,
            placements=placements,
            tiers=candidate_policy.cloud_tiers(
                allow_community=bool(prefs.allow_community and self.settings.runpod_allow_community_cloud)
            ),
            selection="manual",
            gpu_id=approved.id,
            strategy=prefs.strategy,
        )
        return [
            (
                GpuOption(
                    id=item.gpu_id,
                    name=item.gpu_name,
                    vram_gb=item.vram_gb,
                    hourly_rate=item.hourly_rate,
                    availability=item.availability,
                    compatible=True,
                    selectable=True,
                ),
                item,
            )
            for item in plan.candidates
            if item.hourly_rate <= approved.hourly_rate
        ]

    def record_pod(self, row, pod):
        """Persist one observation and keep both protection layers in step.

        Returns the guard's announcement (or None when no guard is configured) so the create path
        can fail closed on an unconfirmed registration instead of waiting for a later tick.
        """
        if not row.started_at and pod.started_at and pod.cost > 0:
            row.started_at = utc(datetime.fromisoformat(pod.started_at.replace("Z", "+00:00")))
            row.hourly_rate = pod.cost
        row.billable_seconds, row.estimated_cost = estimate(row, self.clock())
        row.updated_at = self.clock()
        watch = None
        # Refresh the in-Pod lease only for the Pod this session actually owns. When this process
        # stops refreshing (sleep, crash, no network), the runtime inside the Pod exits by itself.
        if pod.status in lease.LIVE_STATUSES:
            token = lease.session_token(self.settings.llm_api_key, row.pod_name or pod.id)
            lease.ensure_heartbeat(pod.id, self.settings.runpod_heartbeat_port, token)
            # The second, independent layer: a controller that outlives this computer terminates
            # the Pod when these announcements stop. Parking alone keeps billing.
            if lease_remote.configured(self.settings):
                watch = lease_remote.announce(
                    self.settings,
                    pod.id,
                    session_id=str(row.id),
                    intent_id=str(row.id),
                    gpu=str(row.gpu_type or ""),
                    max_hourly=float(row.max_hourly_price or 0),
                    created_at=str(row.created_at or ""),
                )
                if watch.get("conflict"):
                    # The guard says another session owns this Pod. It must not be stopped from
                    # here: doing so would release someone else's allocation, which is the exact
                    # mistake the session check exists to prevent.
                    row.pending_stop = False
                    row.stop_reason = "lease_foreign"
                    row.error_code = "lease_foreign"
                elif not watch.get("confirmed") and lease_remote.compromised(self.settings, pod.id):
                    # The guard has not confirmed this Pod for most of its TTL. Nothing would stop
                    # it if this process died, so the safe direction is to stop it now. `ERROR` is
                    # not proof either way: only the guard's confirmation counts.
                    row.pending_stop = True
                    row.stop_reason = "lease_guard_lost"
                    row.error_code = "lease_guard_lost"
        elif pod.status in {"EXITED", "TERMINATED", "ERROR"}:
            lease.stop_heartbeat(pod.id, self.settings.runpod_heartbeat_port)
            if lease_remote.configured(self.settings):
                # Intent, not proof: the guard verifies the Pod before it closes its record.
                lease_remote.release(self.settings, pod.id, session_id=str(row.id))
        return watch

    def finish_stopped(self, db, row, reason):
        row.status, row.stopped_at, row.stop_reason = "stopped", self.clock(), reason
        row.pending_stop = False
        row.billable_seconds, row.estimated_cost = estimate(row, self.clock())
        row.updated_at = self.clock()
        # The keeper belongs to this Pod's lifecycle. Once the session is finished there is nothing
        # to refresh, and a thread that keeps posting to a terminated Pod is the noise the
        # session-events log showed from 06:49 to 07:19.
        if row.pod_id:
            lease.stop_heartbeat(row.pod_id, self.settings.runpod_heartbeat_port)
        if reason == "session_budget":
            row.error_code = "COMPUTE_BUDGET_REACHED"
        control = control_row(db)
        control.active_session_id, control.search_state = None, "stopped"
        control.error_code = row.error_code
        control.demand_idempotency_key = None
        control.last_confirmed_gpu = None
        control.last_confirmed_hourly = None
        control.last_confirmed_at = None
        control.last_confirm_digest = None
        control.confirmation_run_id = None
        control.create_attempts = 0
        control.demand_user_id = None
        self.event(db, "stopped", row, code=reason)

    async def _terminate(self, session_id, reason):
        with self.sessions() as db:
            row = session_row(db, session_id)
            if not row.pod_id:
                raise RunPodError("create_unknown", 409)
            row.pending_stop, row.stop_reason = True, reason
            if self.active_generations(db) and reason not in {
                "session_budget",
                "price_violation",
                "lease_lost",
            }:
                db.commit()
                return
            row.status = "stopping"
            if reason in {"startup_failed", "startup_timeout", "price_violation", "lease_lost"}:
                row.error_code = reason
            if reason == "session_budget":
                row.error_code = "COMPUTE_BUDGET_REACHED"
            pod_id = row.pod_id
            db.commit()
        try:
            await self.api.terminate_pod(pod_id)
        except RunPodError as error:
            with self.sessions() as db:
                row = session_row(db, session_id)
                row.error_code = error.code
                db.commit()
            return
        with self.sessions() as db:
            self.finish_stopped(db, session_row(db, session_id), reason)
            db.commit()

    async def stop_compute(self, user, request: StopRequest):
        if self.settings.alex_ai_mode == "shared":
            raise RunPodError("gateway_managed_compute", 409)
        async with self.operation(wait_seconds=self._lease_wait()):
            self.rate_limit(user.id, "stop")
            with self.sessions() as db:
                control = control_row(db)
                # A manual Stop/Disconnect also ends a parked retry. Leaving `next_search_at`
                # alive let the background tick start the next attempt (and create a Pod)
                # seconds after the user had stopped AI.
                control.next_search_at = None
                control.search_user_id = None
                control.search_quote_id = None
                row = db.get(ComputeSession, control.active_session_id) if control.active_session_id else None
                if not row:
                    control.search_state = "offline"
                    db.commit()
                    self._mark_manual_off()
                    return self.get_compute_status(user)
                if not row.managed and (user.role != "admin" or not request.confirm_external):
                    raise HTTPException(
                        409, "Требуется подтверждение администратора для остановки существующего Pod"
                    )
                if self.active_generations(db) and not request.after_generation:
                    raise HTTPException(409, "AI генерирует ответ. Выберите остановку после ответа.")
                sid = row.id
            await self._terminate(sid, "manual" if row.managed else "manual_confirmed_external")
            self._mark_manual_off()
        return self.get_compute_status(user)

    # The shared and direct lifecycles share one latch file: a manual stop means "do not start
    # again until the user asks", in both provider modes.
    def _manual_off_path(self):
        from ..data_paths import application_data

        return application_data(self.settings) / "runtime" / "compute.manual_off"

    def _manual_off(self) -> bool:
        try:
            return self._manual_off_path().is_file()
        except Exception:
            return False

    def _mark_manual_off(self) -> None:
        try:
            path = self._manual_off_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("manual_disconnect", encoding="utf-8")
        except OSError:
            pass

    def _allow_manual(self) -> None:
        try:
            self._manual_off_path().unlink(missing_ok=True)
        except OSError:
            pass

    async def begin_generation(self, user_id, chat_id, provider):
        async with self.operation(wait_seconds=self._lease_wait()):
            with self.sessions() as db:
                if db.scalar(
                    select(GenerationUsage.id).where(
                        GenerationUsage.chat_id == chat_id, GenerationUsage.completed_at.is_(None)
                    )
                ):
                    raise HTTPException(409, "В этом диалоге уже идёт генерация")
                control = control_row(db)
                row = db.get(ComputeSession, control.active_session_id) if control.active_session_id else None
                if row and (
                    row.pending_stop
                    or row.status == "stopping"
                    or (row.managed and estimate(row, self.clock())[1] >= row.session_budget)
                ):
                    raise HTTPException(409, "Compute останавливается или достигнут бюджет сессии")
                if provider == "llamacpp" and self.settings.llm_connection_mode == "runpod":
                    # In shared mode the Pod belongs to Canalla Cloud, so the local session row
                    # cannot prove readiness: the Gateway's own state does (``shared_ready``,
                    # bound by the lifespan). A local row is never used as a substitute.
                    ready = (
                        self.shared_ready()
                        if self.settings.alex_ai_mode == "shared" and self.shared_ready is not None
                        else bool(row and row.status == "ready")
                    )
                    if not ready:
                        raise HTTPException(409, "AI ещё не готов. Дождитесь загрузки модели.")
                usage = GenerationUsage(
                    user_id=user_id,
                    chat_id=chat_id,
                    provider=provider,
                    compute_session_id=row.id if row and provider != "mock" else None,
                    created_at=self.clock(),
                )
                db.add(usage)
                db.commit()
                return usage.id

    def finish_generation(self, usage_id, status, message_id=None, tokens=None):
        with self.sessions() as db:
            usage = db.get(GenerationUsage, usage_id)
            if usage:
                usage.status, usage.completed_at, usage.message_id = status, self.clock(), message_id
                for field, value in (tokens or {}).items():
                    if field in {"input_tokens", "output_tokens", "total_tokens"}:
                        setattr(usage, field, value)
            control = control_row(db)
            if control.active_session_id:
                row = session_row(db, control.active_session_id)
                row.last_activity_at = self.clock()
            db.commit()

    async def recover(self):
        # Chat streaming still uses the documented single-worker backend. Compute state itself
        # is protected by the shared CAS lease and survives a process restart.
        async with self.operation():
            with self.sessions() as db:
                db.execute(
                    update(GenerationUsage)
                    .where(GenerationUsage.completed_at.is_(None))
                    .values(status="interrupted", completed_at=self.clock())
                )
                from ..tools.local import machine
                from ..tools.models import LocalTask

                waiting = db.scalars(
                    select(LocalTask.generation_id).where(
                        LocalTask.status == machine.WAITING_LLM,
                        LocalTask.generation_id.is_not(None),
                    )
                ).all()
                keep = {item for item in waiting if item}
                generating = db.scalars(select(Message).where(Message.status == "generating")).all()
                for message in generating:
                    if message.id not in keep:
                        message.status = "error"
                db.commit()
        if self.api.configured:
            await self.tick()

    async def _pod_really_gone(self, pod_id: str) -> bool:
        """Confirm that a Pod is gone before a single read is allowed to close the session.

        The supplier's read path is eventually consistent: one 404 (or one `EXITED`) while a Pod is
        being registered made a live Pod look gone. The session was closed as `external_stop`, and
        the next chat ensure bought a *second* Pod while the first was still billing. Two bounded
        confirmations are cheap compared with a duplicate GPU.
        """
        for _ in range(2):
            await asyncio.sleep(2.0)
            try:
                pod = await self.api.get_pod(pod_id)
            except RunPodError as error:
                if error.code != "not_found":
                    raise
                continue
            return str(pod.status).upper() in {"EXITED", "TERMINATED", "GONE"}
        return True

    async def tick(self):
        if not self.api.configured:
            return
        async with self.operation():
            with self.sessions() as db:
                control = control_row(db)
                row = db.get(ComputeSession, control.active_session_id) if control.active_session_id else None
                if not row:
                    # No managed session means no Pod whose lease this process is responsible for
                    # refreshing. Any surviving keeper is an orphan and is stopped here.
                    lease.stop_all()
                    if self._manual_off():
                        # A parked retry must not resurrect what the user stopped by hand.
                        return
                    if (
                        control.next_search_at
                        and utc(control.next_search_at) <= self.clock()
                        and control.search_user_id
                    ):
                        user_id, prefs = (
                            control.search_user_id,
                            ComputePreferences.model_validate(control.search_settings),
                        )
                    else:
                        return
                else:
                    user_id, prefs = None, None
            if not row:
                if prefs is None:  # pragma: no cover - a parked search always has preferences
                    raise RuntimeError("search preferences are missing")
                try:
                    quote = await self._search(user_id, prefs)
                    await self.auto_connect(user_id, prefs, quote)
                except RunPodError as error:
                    with self.sessions() as db:
                        control = control_row(db)
                        control.error_code = error.code
                        control.next_search_at = self.clock() + timedelta(seconds=prefs.search_interval)
                        db.commit()
                return
            try:
                if not row.pod_id:
                    pods = await self.api.list_pods()
                    matches = [pod for pod in pods if pod.name == row.pod_name and self.matches_volume(pod)]
                    if len(matches) != 1:
                        with self.sessions() as db:
                            saved = session_row(db, row.id)
                            saved.status, saved.error_code = (
                                "create_unknown",
                                "multiple_compute" if len(matches) > 1 else "create_unknown",
                            )
                            db.commit()
                        return
                    pod = matches[0]
                else:
                    pod = await self.api.get_pod(row.pod_id)
            except RunPodError as error:
                if error.code == "not_found" and row.pod_id:
                    if not await self._pod_really_gone(row.pod_id):
                        # A transient absence is not a stop: the next tick reads again.
                        return
                with self.sessions() as db:
                    saved = session_row(db, row.id)
                    if error.code == "not_found" and row.pod_id:
                        self.finish_stopped(db, saved, saved.stop_reason or "external_stop")
                    else:
                        saved.error_code = error.code
                    db.commit()
                return
            with self.sessions() as db:
                saved = session_row(db, row.id)
                saved.pod_id = pod.id
                self.record_pod(saved, pod)
                if pod.status in {"EXITED", "TERMINATED"}:
                    if not await self._pod_really_gone(pod.id):
                        return
                    self.finish_stopped(db, saved, saved.stop_reason or "external_stop")
                    db.commit()
                    return
                saved.error_code = None
                active = self.active_generations(db)
                work = self.model_work_pending(db, saved)
                confirm_hold = self.confirmation_hold_active(db, saved)
                busy = bool(active or work or confirm_hold)
                if active or work:
                    saved.last_activity_at = self.clock()
                # Reserve one polling interval plus the supplier request timeout for shutdown.
                reserve = saved.hourly_rate * Decimal(str(self.settings.compute_poll_seconds + 15)) / 3600
                budget = saved.managed and saved.estimated_cost + reserve >= saved.session_budget
                idle_expired = (
                    saved.managed
                    and saved.status == "ready"
                    and saved.auto_stop_minutes > 0
                    and not busy
                    and (self.clock() - utc(saved.last_activity_at)).total_seconds()
                    >= saved.auto_stop_minutes * 60
                )
                reason = (
                    saved.stop_reason
                    if saved.pending_stop
                    else "session_budget"
                    if budget
                    else "idle_timeout"
                    if idle_expired
                    else None
                )
                if reason:
                    saved.pending_stop, saved.stop_reason = True, reason
                if saved.managed and pod.cost > saved.max_hourly_price:
                    reason = "price_violation"
                if (
                    not reason
                    and saved.managed
                    and (
                        pod.status == "ERROR"
                        or (
                            not saved.ready_at
                            and (self.clock() - utc(saved.created_at)).total_seconds()
                            > self.settings.runpod_startup_timeout
                        )
                    )
                ):
                    reason = "startup_failed" if pod.status == "ERROR" else "startup_timeout"
                if reason:
                    saved.pending_stop, saved.stop_reason = True, reason
                db.commit()
            if reason:
                if not active or reason in {"session_budget", "price_violation"}:
                    await self._terminate(row.id, reason)
                return
            if not row.managed:
                return
            phase = "starting_pod" if pod.status == "PROVISIONING" else "starting_environment"
            if pod.status == "RUNNING":
                phases = await self.api.phases(pod.id)
                if phases:
                    phase = phases[-1]
                elif row.ready_at:
                    phase = "health_unknown"
            if phase == "error":
                await self._terminate(row.id, "startup_failed")
                return
            if phase == "lease_expired":
                # The Pod lost its compute session and parked: it refuses inference and holds no
                # authorized work. Exiting inside the container does not stop billing (the
                # provider restarts it), so the owner of the provider key terminates it here.
                await self._terminate(row.id, "lease_lost")
                return
            llm_error = None
            if self.llm and pod.status == "RUNNING":
                observed = await self.llm.status()
                if observed == "ready":
                    phase = "ready"
                elif observed == "loading_model":
                    phase = "loading_model"
                else:
                    phase = "connecting"
                    llm_error = (
                        observed
                        if observed in {"connection_auth_failed", "model_mismatch", "malformed_response"}
                        else "connection_failed"
                    )
            with self.sessions() as db:
                saved = session_row(db, row.id)
                saved.error_code = llm_error
                if saved.status != phase:
                    self.event(db, phase, saved)
                saved.status = phase
                if phase == "ready" and not saved.ready_at:
                    saved.ready_at = self.clock()
                    saved.last_activity_at = self.clock()
                db.commit()

    async def refresh_billing(self, user):
        if user.role != "admin":
            raise HTTPException(403, "Требуются права администратора")
        async with self.operation(wait_seconds=self._lease_wait()):
            with self.sessions() as db:
                rows = db.scalars(
                    select(ComputeSession)
                    .where(
                        ComputeSession.pod_id.is_not(None),
                        ComputeSession.started_at.is_not(None),
                        ComputeSession.stopped_at.is_not(None),
                        ComputeSession.managed.is_(True),
                    )
                    .order_by(ComputeSession.created_at.desc())
                    .limit(20)
                ).all()
            for row in rows:
                started, stopped = row.started_at, row.stopped_at
                if started is None or stopped is None:  # pragma: no cover - filtered in the query
                    continue
                actual = await self.api.actual_cost(row.pod_id, utc(started), utc(stopped))
                with self.sessions() as db:
                    saved = session_row(db, row.id)
                    saved.actual_cost, saved.actual_cost_at = actual, self.clock()
                    db.commit()
        return {"updated": len(rows)}

    def model_work_pending(self, db, session):
        from ..tools.local import machine
        from ..tools.models import LocalTask

        keep = machine.WORKING | {
            machine.PLANNING,
            machine.CREATED,
            machine.WAITING_LLM,
            machine.WAITING_DEVICE,
            machine.WAITING_WORKSPACE,
            machine.RECOVERING,
        }
        return bool(db.scalar(select(LocalTask.id).where(LocalTask.status.in_(keep)).limit(1)))

    def confirmation_hold_active(self, db, session):
        from ..tools.local import machine
        from ..tools.models import LocalTask

        hold = timedelta(minutes=max(1, session.auto_stop_minutes or 10))
        row = db.scalar(
            select(LocalTask)
            .where(LocalTask.status == machine.WAITING_CONFIRMATION)
            .order_by(LocalTask.updated_at.desc())
            .limit(1)
        )
        if not row:
            return False
        return self.clock() - utc(row.updated_at) < hold

    def llm_public_status(self, user: User):
        from .runtime import compact_ai, idle_deadline

        compute = self.get_compute_status(user)
        session = None
        search_deadline = None
        search_active = False
        with self.sessions() as db:
            control = control_row(db)
            if control.active_session_id:
                session = db.get(ComputeSession, control.active_session_id)
            # Direct mode schedules its own retry, but a scheduled retry is not an operation in
            # flight: `search_active` means "an allocation is happening right now", and claiming it
            # for a parked probe is what made the badge amber for an unbounded time. The deadline is
            # still reported, because knowing when the next probe runs is useful; it is not a
            # promise that something is happening.
            if control.next_search_at:
                search_deadline = utc(control.next_search_at).isoformat()
        ai, label = compact_ai(
            provider=self.settings.llm_provider,
            app_env=self.settings.app_env,
            configured=self.api.configured,
            compute_state=compute["state"],
            error_code=compute.get("error_code"),
            search_active=search_active,
        )
        payload = {
            "provider": self.settings.llm_provider,
            "available": ai == "ready",
            "state": "mock"
            if self.settings.llm_provider == "mock" and ai == "ready"
            else compute["state"]
            if self.settings.llm_provider != "mock"
            else "unavailable",
            "model": self.settings.llm_model,
            "ai": ai,
            "ai_label": label,
            "diagnostic": {
                "pod_id": (compute.get("session") or {}).get("pod_id"),
                "gpu": (compute.get("session") or {}).get("gpu_type"),
                "datacenter": (compute.get("session") or {}).get("datacenter"),
                "price_per_hour": (compute.get("session") or {}).get("hourly_rate"),
                "estimated_spend": (compute.get("session") or {}).get("estimated_cost"),
                "started_at": (compute.get("session") or {}).get("started_at"),
                "idle_deadline": idle_deadline(session, self.clock()) if session else None,
                "managed": (compute.get("session") or {}).get("managed"),
                "last_error": compute.get("error_code"),
                "compute_state": compute.get("state"),
                "search_active": search_active,
                "search_deadline": search_deadline,
                # The same A30-A32 transition contract the Gateway reports, from the local
                # authority. `current_stage` is left None on purpose: the interface derives it
                # from `compute_state`, so there is exactly one vocabulary for both modes.
                "observed_at": compute.get("server_now"),
                "operation_id": (compute.get("session") or {}).get("id"),
                "last_success_at": (compute.get("session") or {}).get("ready_at"),
                "startup_deadline": None,
                "readiness_valid_until": None,
                "terminal_state": None,
                "typed_error": compute.get("error_code"),
            },
        }
        if self.settings.llm_provider == "llamacpp":
            payload["state"] = (
                "starting"
                if compute["state"]
                in {
                    "creating",
                    "starting_pod",
                    "starting_environment",
                    "mounting_storage",
                    "starting_llm",
                    "connecting",
                    "loading_model",
                    "searching",
                }
                else compute["state"]
            )
            if payload["state"] == "ready" and not payload["available"]:
                payload["available"] = True
            if ai != "ready":
                payload["available"] = False
        return payload

    def compatible_pods(self, pods):
        return [
            pod for pod in pods if self.matches_volume(pod) and pod.status not in {"EXITED", "TERMINATED"}
        ]

    def _demand_result(self, user, kind, code=None, tool=None, prompt=None):
        status = self.get_compute_status(user)
        from .runtime import compact_ai

        ai, _ = compact_ai(
            provider=self.settings.llm_provider,
            app_env=self.settings.app_env,
            configured=self.api.configured,
            compute_state=status["state"],
            error_code=code or status.get("error_code"),
        )
        payload = {
            "kind": kind,
            "code": code or status.get("error_code"),
            "ai": ai,
            "status": status,
            "tool": tool,
            "prompt": prompt,
        }
        return payload

    async def ensure_on_demand(self, user, *, chat_id=None, task_id=None, confirm=False):
        """Single locked coordinator: one Pod, optional paid confirmation, adopt or create."""
        if self.settings.alex_ai_mode == "shared":
            # Shared mode: compute is owned by Alex Cloud. This installation must never
            # create a provider Pod of its own, so the local demand path reports the
            # Gateway as the owner instead of spending money outside the global lease.
            return self._demand_result(user, "unavailable", "gateway_managed_compute")
        if not can_start_compute(user):
            raise HTTPException(403, "Запуск GPU доступен владельцу этого компьютера")
        if not self.api.configured:
            return self._demand_result(user, "unavailable", "not_configured")
        if self._manual_off():
            # An automatic chat request does not override a manual Stop/Disconnect.
            return self._demand_result(user, "unavailable", "manual_disconnect")
        async with self.operation(wait_seconds=self._lease_wait()):
            return await self._ensure_on_demand_locked(
                user, chat_id=chat_id, task_id=task_id, confirm=confirm
            )

    async def _ensure_on_demand_locked(self, user, *, chat_id=None, task_id=None, confirm=False):
        from ..tools.models import ToolRun
        from .demand import consume_start_confirmation, request_start_confirmation
        from .runtime import money_prompt

        with self.sessions() as db:
            control = control_row(db)
            session = db.get(ComputeSession, control.active_session_id) if control.active_session_id else None
            if session and session.status in {
                "ready",
                "generating",
                "starting_pod",
                "starting_environment",
                "mounting_storage",
                "starting_llm",
                "connecting",
                "loading_model",
                "creating",
                "external_compute",
            }:
                kind = "ready" if session.status in {"ready", "generating"} else "starting"
                if session.status == "external_compute":
                    kind = "external_compute"
                return self._demand_result(user, kind)
            if session and session.status == "multiple_compute":
                return self._demand_result(user, "multiple_compute", "multiple_compute")
            if session and session.status == "stopping":
                return self._demand_result(user, "starting")
            pending = db.get(ToolRun, control.confirmation_run_id) if control.confirmation_run_id else None
            if pending and pending.status == "waiting_confirmation" and not confirm:
                return self._demand_result(
                    user,
                    "waiting_confirmation",
                    tool=self._public_confirm(pending),
                    prompt=(pending.input_summary or {}).get("action_detail"),
                )
            if pending and pending.status == "stopped":
                control.confirmation_run_id = None
                db.commit()
                return self._demand_result(user, "denied", "confirmation_denied")
        pods = self.compatible_pods(await self.api.list_pods())
        if len(pods) > 1:
            with self.sessions() as db:
                control = control_row(db)
                control.search_state = "multiple_compute"
                control.error_code = "multiple_compute"
                db.commit()
            return self._demand_result(user, "multiple_compute", "multiple_compute")
        with self.sessions() as db:
            control = control_row(db)
            session = db.get(ComputeSession, control.active_session_id) if control.active_session_id else None
            if session and session.status == "create_unknown":
                if pods:
                    row = session
                    row.pod_id = pods[0].id
                    row.pod_name = pods[0].name
                    row.status = "starting_pod"
                    row.managed = True
                    row.adopted_by_alex = True
                    row.created_by_alex = row.created_by_alex or pods[0].name.startswith("alex-llm-")
                    self.record_pod(row, pods[0])
                    db.commit()
                    return self._demand_result(user, "starting")
                if (control.create_attempts or 0) >= 1:
                    return self._demand_result(user, "create_unknown", "create_unknown")
                control.create_attempts = (control.create_attempts or 0) + 1
                control.demand_idempotency_key = "demand-" + str(uuid4())
                control.active_session_id = None
                session.status = "stopped"
                session.stopped_at = self.clock()
                db.commit()
        prefs = self.preferences(user.id).enforce(self.settings)
        if prefs.selection == "automatic":
            prefs = prefs.model_copy(update={"gpu_id": None})
        gpu = None
        hourly = None
        quote = None
        if pods:
            hourly = pods[0].cost if pods[0].cost else prefs.max_hourly_price
            if hourly > prefs.max_hourly_price:
                return self._demand_result(user, "unavailable", "price_limit")
            from .schemas import GpuOption as Gpu

            gpu = Gpu(
                id=pods[0].gpu.get("id") or "unknown",
                name=pods[0].gpu.get("id") or "unknown",
                vram_gb=prefs.min_vram_gb,
                hourly_rate=hourly,
                availability="HIGH",
                compatible=True,
                selectable=True,
            )
        else:
            quote = await self._search(user.id, prefs)
            available = [g for g in quote["options"] if g.selectable]
            if not available:
                return self._demand_result(
                    user, "unavailable", quote.get("error_code") or "no_compatible_gpu"
                )
            gpu = available[0]
            preferred = next(
                (g for g in available if "L40S" in f"{g.id} {g.name}"),
                None,
            )
            if preferred:
                gpu = preferred
            hourly = gpu.hourly_rate
            if preferred:
                with self.sessions() as db:
                    saved_quote = db.get(ComputeQuote, quote["quote_id"])
                    if saved_quote:
                        prefs_data = dict(saved_quote.preferences or {})
                        prefs_data["selection"] = "manual"
                        prefs_data["gpu_id"] = gpu.id
                        saved_quote.preferences = prefs_data
                        db.commit()
        with self.sessions() as db:
            control = control_row(db)
            pending = db.get(ToolRun, control.confirmation_run_id) if control.confirmation_run_id else None
            already = (
                control.last_confirmed_gpu == gpu.id
                and control.last_confirmed_hourly is not None
                and abs(Decimal(control.last_confirmed_hourly) - hourly) <= Decimal("0.01")
                and control.last_confirmed_at is not None
            )
            if pending and pending.status == "approved":
                consume_start_confirmation(
                    db, user_id=user.id, run_id=pending.id, digest_value=pending.input_digest
                )
                control.last_confirmed_gpu = gpu.id
                control.last_confirmed_hourly = hourly
                control.last_confirmed_at = self.clock()
                control.last_confirm_digest = pending.input_digest
                control.confirmation_run_id = None
                db.commit()
                already = True
            if not already and not confirm and chat_id and not prefs.auto_start:
                row = request_start_confirmation(
                    db, user=user, chat_id=chat_id, task_id=task_id, gpu=gpu, hourly=hourly
                )
                if row:
                    control.confirmation_run_id = row.id
                    control.demand_user_id = user.id
                    db.commit()
                    return self._demand_result(
                        user,
                        "waiting_confirmation",
                        tool=self._public_confirm(row),
                        prompt=money_prompt(gpu.name or gpu.id, hourly),
                    )
            if not already and (confirm or prefs.auto_start):
                # ``auto_start`` is the user's own standing permission; it is recorded exactly like
                # a click so the audit shows what was spent and against which card and price.
                control.last_confirmed_gpu = gpu.id
                control.last_confirmed_hourly = hourly
                control.last_confirmed_at = self.clock()
                db.commit()
            if not control.demand_idempotency_key:
                control.demand_idempotency_key = "demand-" + str(uuid4())
                control.demand_user_id = user.id
                db.commit()
            idem = control.demand_idempotency_key
        if pods:
            return await self._adopt_managed(user, pods[0])
        if quote is None:  # pragma: no cover - the pod branch above always returns first
            raise RuntimeError("compute quote is missing")
        request = StartRequest(
            quote_id=quote["quote_id"],
            gpu_id=gpu.id,
            idempotency_key=idem,
            confirmed=True,
        )
        try:
            await self._start_compute_locked(user, request, managed_lifecycle=True)
        except RunPodError as error:
            kind = "create_unknown" if error.code == "create_unknown" else "unavailable"
            if error.code in {"multiple_compute", "error"}:
                kind = error.code
            return self._demand_result(user, kind, error.code)
        status = self.get_compute_status(user)
        kind = status["state"]
        if kind in {"ready", "generating"}:
            kind = "ready"
        elif kind == "create_unknown":
            kind = "create_unknown"
        elif kind in {"multiple_compute", "external_compute", "error"}:
            pass
        else:
            kind = "starting"
        return self._demand_result(user, kind)

    def _public_confirm(self, row):
        from ..tools.executor import public_run

        return public_run(row)

    async def _adopt_managed(self, user, pod):
        from .schemas import GpuOption

        prefs = self.preferences(user.id).enforce(self.settings)
        hourly = pod.cost if pod.cost else prefs.max_hourly_price
        if hourly > prefs.max_hourly_price:
            return self._demand_result(user, "unavailable", "price_limit")
        gpu = GpuOption(
            id=pod.gpu.get("id") or "unknown",
            name=pod.gpu.get("id") or "unknown",
            vram_gb=prefs.min_vram_gb,
            hourly_rate=hourly,
            availability="HIGH",
            compatible=True,
            selectable=True,
        )
        request = StartRequest(
            quote_id="00000000-0000-0000-0000-000000000000",
            gpu_id=gpu.id,
            idempotency_key="adopt-" + pod.id + "-managed",
            confirmed=True,
        )
        session = self.new_session(user, request, gpu, prefs, managed=True)
        session.created_by_alex = bool(pod.name.startswith("alex-llm-"))
        session.adopted_by_alex = True
        session.managed = True
        session.pod_id, session.pod_name, session.status = pod.id, pod.name, "starting_pod"
        if pod.started_at:
            session.started_at = utc(datetime.fromisoformat(pod.started_at.replace("Z", "+00:00")))
        session.hourly_rate = hourly
        with self.sessions() as db:
            existing = db.scalar(
                select(ComputeSession).where(ComputeSession.idempotency_key == request.idempotency_key)
            )
            if existing:
                control_row(db).active_session_id = existing.id
                db.commit()
                return self._demand_result(user, "starting")
            db.add(session)
            db.flush()
            control = control_row(db)
            control.active_session_id = session.id
            control.error_code = None
            db.commit()
        return self._demand_result(user, "starting")

    async def shutdown_managed(self, reason="app_quit"):
        """Stop Alex-managed compute only. Never deletes the Network Volume. Never touches external Pods."""
        async with self.operation(wait_seconds=self._lease_wait()):
            with self.sessions() as db:
                control = control_row(db)
                row = db.get(ComputeSession, control.active_session_id) if control.active_session_id else None
                if not row or not row.managed:
                    return {"stopped": False, "managed": False}
                sid = row.id
                owner_id = row.started_by_user_id
            try:
                await self._terminate(sid, reason)
            except RunPodError as error:
                return {"stopped": False, "code": error.code, "managed": True}
        dummy = SimpleUser()
        dummy.id = owner_id
        dummy.role = "admin"
        dummy.email = "runtime@local"
        # SimpleUser is the documented read-only stand-in for the runtime owner; it exposes
        # exactly the attributes get_compute_status reads.
        return {"stopped": True, "managed": True, "state": self.get_compute_status(cast("User", dummy))}


class SimpleUser:
    id = "runtime"
    role = "admin"
    email = "runtime@local"
