import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import context_builder  # noqa: F401
from .auth import router as auth_router
from .backup.routes import router as backup_router
from .chats import router as chats_router
from .cloud.client import CloudError
from .cloud.demand import SharedDemand
from .cloud.provider import GatewayBalanceSource, GatewayProvider
from .cloud.routes import router as cloud_router
from .cloud.state import CloudAi, CloudState
from .compute.controller import RunPodController
from .compute.routes import admin as admin_router
from .compute.routes import router as compute_router
from .compute.runpod_api import RunPodError
from .config import get_settings
from .documents.limits import UploadLimit
from .documents.routes import router as documents_router
from .documents.service import reconcile_jobs
from .models import now
from .personal import router as personal_router
from .presence import PresenceManager
from .presence import router as presence_router
from .product import PRODUCT, RUNTIME_PROTOCOL_VERSION, VERSION
from .providers import LLMError, make_provider
from .runtime_log import RedactTicket
from .security import current_user
from .status.balance import RunPodBalanceService
from .status.routes import router as status_router
from .tools.executor import reconcile_tools
from .tools.registry import make_registry
from .tools.routes import router as tools_router
from .tools.task_routes import router as tasks_router

for logger_name in ("uvicorn.access", "uvicorn.error"):
    logging.getLogger(logger_name).addFilter(RedactTicket())

settings = get_settings()


@asynccontextmanager
async def lifespan(application):
    reconcile_jobs()
    reconcile_tools()
    application.state.tools = getattr(application.state, "tools_override", None) or make_registry()
    application.state.presence = PresenceManager(settings)
    application.state.presence.reconcile()
    # When this backend started: the host-connect grace window is measured from here, so a fresh
    # app shows "Компьютер подключается…" instead of a red chip while the first heartbeat lands.
    application.state.boot_time = now()
    presence_task = asyncio.create_task(application.state.presence.monitor())
    # Tor is kept ready by the backend itself: discovery, a managed process when nothing answers,
    # a verified route and bounded recovery. Nothing here starts compute or blocks startup.
    from .tools.tor.service import TorService, set_active_service

    application.state.tor = getattr(application.state, "tor_override", None) or TorService(settings)
    set_active_service(application.state.tor)
    # The first pass runs immediately, which is what makes Tor ready after a normal launch. Tests
    # and the e2e stub backend never supervise: no test may spawn a real Tor or reach the network.
    tor_task = (
        asyncio.create_task(application.state.tor.supervise())
        if settings.app_env != "test" and settings.tor_managed_enabled
        else None
    )
    compute: RunPodController = getattr(application.state, "compute_override", None) or RunPodController(
        settings
    )
    application.state.compute = compute
    if compute.llm:
        application.state.provider = compute.llm
    cloud: CloudState = getattr(application.state, "cloud_override", None) or CloudState(settings)
    application.state.cloud = cloud
    if cloud.shared:
        # Production shared mode: inference and balance come from Alex Cloud, and the local
        # RunPod credential is deliberately ignored (it stays as the private/direct path).
        application.state.provider = GatewayProvider(
            settings, cloud.client, compute_state=cloud.compute_state
        )
        application.state.ai_status_source = CloudAi(cloud)
        # One bounded ensure lifecycle for the whole installation: the chat path and the manual
        # «Запустить AI» share it, so they can never run two searches or create two Pods.
        application.state.cloud_demand = getattr(
            application.state, "cloud_demand_override", None
        ) or SharedDemand(cloud)
        # Readiness for a generation in shared mode is the Gateway's own state, never the
        # local session row (which does not exist here).
        compute.shared_ready = lambda: cloud.compute_state() in {"ready", "generating"}
        application.state.balance = getattr(
            application.state, "balance_override", None
        ) or RunPodBalanceService(GatewayBalanceSource(cloud.client), cloud.active, lambda: None)
        await cloud.start()
    else:
        application.state.ai_status_source = compute
        application.state.balance = getattr(
            application.state, "balance_override", None
        ) or RunPodBalanceService(compute.api, compute.gpu_active, compute.active_session)
    if settings.balance_background_enabled:
        await application.state.balance.start()

    async def queue_monitor():
        from .compute.demand import resume_parked_demand
        from .tools.local.continue_task import continue_pending, sweep_stalled
        from .tools.registry import make_orchestrator

        while True:
            await asyncio.sleep(2)
            try:
                await resume_parked_demand(application.state.compute)
                sweep_stalled()
                await continue_pending(
                    make_orchestrator(application.state.tools),
                    application.state.provider,
                    host_online=True,
                )
            except Exception as error:
                logging.getLogger(__name__).warning("queue_monitor_failure type=%s", type(error).__name__)

    # A restart leaves any actively driven task without its driver. Recover it before the queue
    # monitor starts so the same task_id continues instead of sitting EXECUTING forever.
    try:
        from .tools.local.continue_task import recover_orphaned_tasks

        recovered = recover_orphaned_tasks()
        if recovered:
            logging.getLogger(__name__).info("recovered_orphaned_tasks count=%s", len(recovered))
    except Exception as error:  # noqa: BLE001 - recovery must never abort startup
        logging.getLogger(__name__).warning(
            "orphan_task_recovery_failed type=%s", type(error).__name__
        )
    queue_task = asyncio.create_task(queue_monitor()) if settings.app_env != "test" else None
    try:
        await compute.recover()
    except RunPodError as error:
        logging.getLogger(__name__).warning("compute_recovery_failure code=%s", error.code)
    except Exception as error:  # noqa: BLE001 - recovery must never abort the application
        # A hard-killed backend leaves its compute lease behind. `operation()` refuses a second
        # owner with 409 and that exception used to escape: uvicorn reported "Application startup
        # failed" and exited, so a backend killed with a live Pod could not come back at all. The
        # lease is short (120 s) and the monitor retries, so skipping one recovery tick is safe;
        # dying is not.
        logging.getLogger(__name__).warning(
            "compute_recovery_skipped type=%s detail=%s", type(error).__name__, str(error)[:200]
        )

    async def monitor():
        while True:
            await asyncio.sleep(settings.compute_poll_seconds)
            try:
                await compute.tick()
            except Exception as error:
                logging.getLogger(__name__).warning("compute_monitor_failure type=%s", type(error).__name__)

    task = asyncio.create_task(monitor()) if settings.compute_background_enabled else None
    try:
        yield
    finally:
        await application.state.tools.close()
        presence_task.cancel()
        tor = getattr(application.state, "tor", None)
        if tor is not None:
            try:
                # Only the process we own is stopped; an external Tor is left alone.
                await tor.stop()
            except Exception:
                logging.getLogger(__name__).warning("tor_stop_failed")
            from .tools.tor.service import set_active_service

            set_active_service(None)
        if tor_task is not None:
            tor_task.cancel()
            with suppress(asyncio.CancelledError):
                await tor_task
        with suppress(asyncio.CancelledError):
            await presence_task
        stopping_cloud = getattr(application.state, "cloud", None)
        if stopping_cloud is not None:
            await stopping_cloud.stop()
        if queue_task:
            queue_task.cancel()
            with suppress(asyncio.CancelledError):
                await queue_task
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await application.state.balance.stop()


app = FastAPI(
    title="Canalla LLM API",
    version=VERSION,
    lifespan=lifespan,
    docs_url="/docs" if settings.app_env != "production" else None,
    redoc_url=None,
)
app.state.provider = make_provider(settings)
app.state.provider_name = settings.llm_provider
app.state.generating = set()
app.add_middleware(UploadLimit)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Alex-Device-Id", "X-Alex-Device-Credential"],
)
app.include_router(auth_router)
app.include_router(chats_router)
app.include_router(compute_router)
app.include_router(admin_router)
app.include_router(personal_router)
app.include_router(presence_router)
app.include_router(status_router)
app.include_router(cloud_router)
app.include_router(backup_router)
app.include_router(documents_router)
app.include_router(tools_router)
app.include_router(tasks_router)


def ai_status_source():
    """The owner of AI status: the local controller in direct mode, Alex Cloud in shared."""
    return getattr(app.state, "ai_status_source", None) or app.state.compute


@app.exception_handler(RunPodError)
async def runpod_error(request, error):
    return JSONResponse(
        status_code=error.status if error.status not in {401, 403, 404} else 502,
        content={"detail": str(error), "code": error.code, "request_id": str(uuid4())},
    )


@app.exception_handler(CloudError)
async def cloud_error(request, error):
    status_code = {
        "gateway_not_connected": 503,
        "gateway_unavailable": 503,
        "gateway_busy": 429,
        "gateway_queue_full": 429,
        "installation_revoked": 409,
        "gateway_auth_failed": 409,
        "gateway_protocol_mismatch": 409,
        "gateway_budget_denied": 409,
        "gateway_stop_forbidden": 409,
    }.get(error.code, 502)
    return JSONResponse(
        status_code=status_code,
        content={"detail": str(error) or error.code, "code": error.code, "request_id": str(uuid4())},
    )


@app.get("/llm/status")
async def llm_status(user=Depends(current_user)):
    payload = ai_status_source().llm_public_status(user)
    if settings.llm_provider == "llamacpp" and settings.llm_connection_mode == "static":
        from .compute.runtime import LABELS

        state = await app.state.provider.status()
        payload["state"] = state
        payload["available"] = state == "ready"
        payload["ai"] = (
            "ready" if state == "ready" else "starting" if state == "loading_model" else "unavailable"
        )
        payload["ai_label"] = LABELS.get(payload["ai"], payload.get("ai_label"))
    return payload


@app.post("/runtime/shutdown")
async def runtime_shutdown(request: Request):
    import hmac

    expected = os.environ.get("ALEX_RUNTIME_TOKEN") or ""
    got = request.headers.get("X-Alex-Runtime-Token") or ""
    if not expected or len(expected) != len(got) or not hmac.compare_digest(expected, got):
        raise HTTPException(403, "Forbidden")
    if settings.alex_ai_mode == "shared":
        # Shared compute is owned by Alex Cloud: one installation quitting never stops a
        # Pod other installations may be using. The Gateway applies the global idle rule.
        return {"ok": True, "stopped": False, "managed": "gateway"}
    result = await request.app.state.compute.shutdown_managed("app_quit")
    return {"ok": True, "stopped": result.get("stopped"), "managed": result.get("managed")}


@app.exception_handler(LLMError)
async def llm_error(request, error):
    return JSONResponse(
        status_code=503, content={"detail": str(error), "code": error.code, "request_id": str(uuid4())}
    )


@app.get("/health")
async def health():
    from .packaging import build_info

    return {
        "status": "ok",
        "provider": settings.llm_provider,
        "llm_ready": await app.state.provider.health(),
        "product": PRODUCT,
        "version": VERSION,
        # Which binary is answering. Non-secret hashes only, so an acceptance run can bind its
        # evidence to the sidecar it actually talked to instead of the one on disk.
        "build": build_info(),
        "runtime_protocol_version": RUNTIME_PROTOCOL_VERSION,
        "instance": os.environ.get("ALEX_BACKEND_INSTANCE") or None,
    }
