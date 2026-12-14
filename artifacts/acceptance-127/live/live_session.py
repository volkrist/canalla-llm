"""One paid GPU session, kept alive deliberately and ended deliberately.

The previous harness generated a random model key and never persisted it, so a Pod that reached
`ready` could not be authenticated to afterwards, and a killed harness left it billing. This keeper
fixes both:

* it creates the Pod with an explicit key, writes the private session file, and keeps heartbeating;
* it is meant to be run detached, with `watchdog_arm.py --runner-pid <this pid>` already armed, so a
  dead keeper cannot leave the Pod behind;
* it terminates the Pod itself on exit (unless `--leave-on-exit`), and confirms with a fresh read.

The session file holds a credential, so it lives under `artifacts/private/` (git-ignored) and is
never printed. Everything written to the public evidence path is timestamped and secret-free.

    python artifacts/acceptance-127/live/live_session.py start --hourly 1.09
    python artifacts/acceptance-127/live/live_session.py status
    python artifacts/acceptance-127/live/live_session.py chat --prompt "..." [--tools tools.json]
    python artifacts/acceptance-127/live/live_session.py terminate
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "apps" / "backend"))
sys.path.insert(0, str(REPO / "scripts"))
from runpod_api_tools import call, key_or_exit  # noqa: E402
import finance_policy  # noqa: E402
import spend_ledger  # noqa: E402

HERE = Path(__file__).resolve().parent
PRIVATE = REPO / "artifacts" / "private"
SESSION = PRIVATE / "session.json"
IDENTITY = PRIVATE / "pod-identity.json"
STAMP_FILE = PRIVATE / "live-session-stamp.txt"
EVENTS = HERE / "session-events.jsonl"
PLACEMENTS = (("US-TX-3", "uwgeaie5b0"), ("US-MO-1", "y92bt25ru8"))
NAME = "alex-llm-live-session"


def _live_stamp() -> str:
    """One identity per paid window, shared by every process that imports this module.

    The previous window's intent is `claimed` in the durable registry, and the guard correctly
    refuses to reuse a closed identity. A file gives the keeper, the backend launcher and the
    recorder the same id without inventing a new one per import.
    """
    if STAMP_FILE.is_file():
        value = STAMP_FILE.read_text(encoding="utf-8").strip()
        if value:
            return value
    return rotate_stamp()


def rotate_stamp() -> str:
    """Start a genuinely new paid window.

    The lease registry deliberately refuses to reuse a claimed/abandoned intent, so a window that
    starts after another one must present a new id. Leaving the old file in place made the second
    `start` fail with `intent_closed` (14 Dec 2026) — the harness, not the product, was wrong.
    """
    value = str(int(time.time()))
    STAMP_FILE.write_text(value, encoding="utf-8")
    return value


STAMP = _live_stamp()
NAME = f"alex-llm-live-{STAMP}"
LEASE_SECONDS = 1800
# Owner directive (this session): at most $4.00 of new GPU spend, and never below $5.00 left on the
# account. The first paid stage is capped at $1.00 separately.
SESSION_GPU_CAP_USD = 4.00
PROTECTED_BALANCE_USD = 5.00
# One session id for the whole live session: the controller binds a lease to the first session that
# announced it and refuses a different one, so the harness and its keeper must agree.
LEASE_SESSION = f"live-acceptance-{STAMP}"
# The allocation intent is registered before the provider call. Its id is the same identity the
# keeper renews with; the controller refuses a lease that has no matching intent.
LEASE_INTENT = f"live-acceptance-{STAMP}"
LEASE_ENV = PRIVATE / "lease-controller.env"


def remote_guard_env() -> bool:
    """Configure the independent guard from the private file before settings are read.

    A26: a Pod must not exist without a guard that can terminate it. `product_backend.py` reads
    the same file; the create path here did not, so a Pod could be rented and announced minutes
    later, leaving exactly the unprotected window the directive forbids.
    """
    if os.environ.get("LEASE_CONTROLLER_TOKEN"):
        return True
    if not LEASE_ENV.is_file():
        return False
    token = ""
    for line in LEASE_ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith("CANALLA_LEASE_TOKEN="):
            token = line.split("=", 1)[1].strip()
    if len(token) < 32:
        return False
    os.environ.setdefault("LEASE_CONTROLLER_URL", "https://gateway.12testers.store/lease")
    os.environ["LEASE_CONTROLLER_TOKEN"] = token
    os.environ.setdefault("LEASE_CONTROLLER_TTL_SECONDS", "300")
    os.environ.setdefault("LEASE_GUARD_REQUIRED", "true")
    return True

def lease_seconds_from(args):
    return int(getattr(args, "lease_seconds", 0) or LEASE_SECONDS)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def event(kind: str, **detail) -> None:
    """A secret-free timeline, safe to publish."""
    row = {"at": now(), "kind": kind, **detail}
    EVENTS.parent.mkdir(parents=True, exist_ok=True)
    with EVENTS.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(row, ensure_ascii=False), flush=True)


def base_url(pod_id: str) -> str:
    return f"https://{pod_id}-9000.proxy.runpod.net"


def heartbeat_url(pod_id: str) -> str:
    return f"https://{pod_id}-9001.proxy.runpod.net/heartbeat"


def request(url: str, *, method: str = "GET", token: str = "", body: bytes | None = None, timeout: float = 30):
    headers = {"User-Agent": "canalla-llm/1.2.10 (live session)"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read(2000)
    except Exception as error:  # noqa: BLE001
        return 0, f"{error.__class__.__name__}: {error}".encode()


def classify(status: int, body: bytes) -> str:
    """Name the reason, not just the code.

    A 403 from the provider edge (a blocked user agent) and a 403 from a parked runtime look
    identical in a log that prints only the number. One of them cost nineteen minutes of paid time.
    """
    text = (body or b"").decode("utf-8", "replace").lower()
    if status == 0:
        return "unreachable"
    if status == 401:
        return "auth_rejected"
    if status == 403 and "lease_expired" in text:
        return "lease_expired"
    if status == 403:
        return "edge_or_policy_refused"
    if status == 200:
        return "ready"
    return f"http_{status}"


def models_ready(pod_id: str, key: str) -> tuple[bool, int, str]:
    status, body = request(base_url(pod_id) + "/v1/models", token=key, timeout=20)
    if status != 200:
        return False, status, classify(status, body)
    try:
        rows = json.loads(body).get("data", [])
    except ValueError:
        return False, status, "malformed_response"
    return bool(rows), status, "ready"


def load_session() -> dict:
    if not SESSION.is_file():
        raise SystemExit("no live session; run `start` first")
    return json.loads(SESSION.read_text(encoding="utf-8"))


def save_session(data: dict) -> None:
    PRIVATE.mkdir(parents=True, exist_ok=True)
    SESSION.write_text(json.dumps(data, indent=1), encoding="utf-8")
    try:
        os.chmod(SESSION, 0o600)
    except OSError:
        pass


def save_identity(data: dict) -> None:
    """The exact Pod this session may terminate, written before the Pod exists.

    A watchdog that matched `alex-llm-*` could stop another session's work. This file is the
    binding: name, volume, the moment the request was made, and the id once the provider answers.
    """
    PRIVATE.mkdir(parents=True, exist_ok=True)
    IDENTITY.write_text(json.dumps(data, indent=1), encoding="utf-8")


async def start(args) -> int:
    global STAMP, NAME, LEASE_SESSION, LEASE_INTENT
    if not getattr(args, "reuse_stamp", False):
        STAMP = rotate_stamp()
        NAME = f"alex-llm-live-{STAMP}"
        LEASE_SESSION = f"live-acceptance-{STAMP}"
        LEASE_INTENT = LEASE_SESSION
    os.environ.setdefault("JWT_SECRET", "live-session-0123456789abcdef0123456789")
    os.environ.setdefault("LLM_PROVIDER", "llamacpp")
    os.environ["RUNPOD_API_KEY"] = key_or_exit()
    remote_guard_env()
    lease_seconds = lease_seconds_from(args)
    os.environ["RUNPOD_LEASE_TIMEOUT"] = str(lease_seconds)
    key = os.environ.get("LLM_API_KEY") or secrets.token_hex(24)
    os.environ["LLM_API_KEY"] = key

    from app.compute import lease, lease_remote
    from app.compute.runpod_api import RunPodAPI
    from app.compute.schemas import ComputePreferences
    from app.config import get_settings

    settings = get_settings()
    settings.runpod_lease_timeout = lease_seconds
    # Fail closed: no Pod is created unless the controller reports a live tick, a provider it can
    # reach and an intact registry. This is the same precondition the product's own compute path
    # uses, applied to the harness that stands in for it.
    guard_ok, guard_detail = lease_remote.ready(settings)
    event("lease_guard_preflight", ready=guard_ok, detail=guard_detail)
    if not guard_ok:
        event("lease_guard_refused_create")
        return 4
    api = RunPodAPI(settings)
    prefs = ComputePreferences(
        max_hourly_price=Decimal("2.19"),
        session_budget=Decimal("20.00"),
        min_vram_gb=48,
        selection="automatic",
        strategy="cheapest",
        allow_community=False,
    )
    chosen = None
    gpu = None
    candidates: list[dict] = []
    # Compare every placement, not just the first one that has an offer. Breaking early meant a
    # card in US-TX-3 beat a cheaper card in US-MO-1 purely because that datacenter was read first.
    for datacenter, volume in PLACEMENTS:
        settings.runpod_datacenter = datacenter
        settings.runpod_network_volume_id = volume
        for offer in await api.gpu_options(prefs):
            if offer.selectable:
                candidates.append(
                    {
                        "gpu": offer.id,
                        "rate": Decimal(str(offer.hourly_rate)),
                        "datacenter": datacenter,
                        "volume": volume,
                        "offer": offer,
                    }
                )
    if candidates:
        cheapest = min(candidates, key=lambda item: (item["rate"], item["gpu"]))
        gpu = cheapest["offer"]
        chosen = (cheapest["datacenter"], cheapest["volume"])
    else:
        chosen = None
    event(
        "allocation",
        candidates=[
            {"gpu": item["gpu"], "rate": str(item["rate"]), "datacenter": item["datacenter"], "volume": item["volume"]}
            for item in sorted(candidates, key=lambda item: (item["rate"], item["gpu"]))
        ],
        chosen=None
        if gpu is None
        else {"gpu": gpu.id, "rate": str(gpu.hourly_rate), "datacenter": chosen[0], "volume": chosen[1]},
        rule="cheapest compatible offer across every placement",
    )
    if gpu is None:
        event("capacity_unavailable", placements=[list(p) for p in PLACEMENTS])
        return 2
    settings.runpod_datacenter, settings.runpod_network_volume_id = chosen

    # The guard enforces money from the provider's real balance, not from a harness constant.
    # The old values (budget 20.0, balance 0.0) made the server-side ledger blind to the account.
    status, myself = call(
        "https://api.runpod.io/graphql",
        os.environ["RUNPOD_API_KEY"],
        method="POST",
        payload={"query": "{ myself { clientBalance currentSpendPerHr } }"},
    )
    try:
        balance = float((myself or {}).get("data", {}).get("myself", {}).get("clientBalance") or 0)
    except (TypeError, ValueError):
        balance = 0.0
    event("provider_balance", status=status, balance_usd=round(balance, 6))
    # The owner's financial directive: at most $4.00 of NEW GPU money across every paid window,
    # at least $5.00 left on the account, and the first stage capped at $1.00. The cumulative part
    # is read from the provider's billing for every Pod this directive owns — not from this
    # process's own `--max-spend`, which made a later window look affordable after earlier ones had
    # already spent most of the budget.
    protected_balance = float(getattr(args, "balance_floor", PROTECTED_BALANCE_USD))
    max_session_spend = float(getattr(args, "max_spend", SESSION_GPU_CAP_USD))
    already_spent, spend_rows = spend_ledger.directive_spend(os.environ["RUNPOD_API_KEY"])
    verdict = finance_policy.assess_directive(
        Decimal(str(balance)),
        Decimal(str(gpu.hourly_rate)),
        int(args.lease_seconds or LEASE_SECONDS),
        already_spent,
        cap=Decimal(str(max_session_spend)),
        floor=Decimal(str(protected_balance)),
    )
    event("budget_state", **verdict.as_dict(), windows=spend_rows)
    if not verdict.ok:
        event("budget_refused", reasons=list(verdict.reasons), **verdict.as_dict())
        return 3
    remaining_budget = float(verdict.remaining_usd)
    session_budget = float(verdict.session_budget_usd)
    estimated = float(verdict.estimated_usd)

    # The guard must know the exact Pod name that may start billing *before* the create call. A
    # refusal here means no Pod at all: this is the window the A26 directive closes.
    intent_ok, intent_detail = lease_remote.intent(
        settings,
        NAME,
        intent_id=LEASE_INTENT,
        session_id=LEASE_SESSION,
        gpu=gpu.id,
        max_hourly=float(gpu.hourly_rate),
        session_budget=session_budget,
        balance_usd=balance,
        created_at=now(),
    )
    event("lease_intent_registered", ok=intent_ok, detail=intent_detail)
    if not intent_ok:
        event("lease_intent_refused_create")
        return 4

    # Written before the create request: if the keeper dies between the provider call and its
    # answer, the watchdog can still recognise the Pod by name, volume and request time.
    identity = {
        "name": NAME,
        "volume_id": chosen[1],
        "datacenter": chosen[0],
        "created_after": datetime.fromtimestamp(time.time() - 120, timezone.utc).isoformat(),
        "pod_id": "",
        "gpu": gpu.id,
    }
    save_identity(identity)
    pod = await api.create_pod(NAME, gpu, datacenter=chosen[0], volume_id=chosen[1])
    identity["pod_id"] = pod.id
    save_identity(identity)
    event(
        "pod_created",
        pod_id=pod.id,
        gpu=gpu.id,
        rate=str(gpu.hourly_rate),
        datacenter=chosen[0],
        volume=chosen[1],
        lease_seconds=lease_seconds,
    )
    data = {
        "pod_id": pod.id,
        "created_at": now(),
        "gpu": gpu.id,
        "rate": str(gpu.hourly_rate),
        "datacenter": chosen[0],
        "volume": chosen[1],
        "lease_seconds": lease_seconds,
        "intent_id": LEASE_INTENT,
        "session_id": LEASE_SESSION,
        "base_url": base_url(pod.id),
        "llm_api_key": key,
        "lease_token": lease.session_token(key, NAME),
        "provider_key_present": True,
        "budget": {
            "cap_usd": round(max_session_spend, 6),
            "spent_before_usd": round(float(already_spent), 6),
            "remaining_usd": round(remaining_budget, 6),
            "session_budget_usd": round(session_budget, 6),
            "protected_balance_usd": protected_balance,
        },
        "allocation": {
            "rule": "cheapest compatible offer across every placement",
            "candidates": [
                {"gpu": item["gpu"], "rate": str(item["rate"]), "datacenter": item["datacenter"], "volume": item["volume"]}
                for item in sorted(candidates, key=lambda item: (item["rate"], item["gpu"]))
            ],
            "chosen": {"gpu": gpu.id, "rate": str(gpu.hourly_rate), "datacenter": chosen[0], "volume": chosen[1]},
        },
    }
    save_session(data)
    spend_ledger.register(
        pod.id,
        created_at=data["created_at"],
        rate=str(gpu.hourly_rate),
        gpu=gpu.id,
        window="live",
    )
    # Register the exact Pod before it starts loading a model. An unregistered Pod is terminated,
    # never left to bill in the hope that a later heartbeat fixes it.
    registered = lease_remote.announce(
        settings,
        pod.id,
        session_id=LEASE_SESSION,
        intent_id=LEASE_INTENT,
        gpu=gpu.id,
        max_hourly=float(gpu.hourly_rate),
        created_at=data["created_at"],
        force=True,
    )
    event("lease_registered", confirmed=registered.get("confirmed"), status=registered.get("status"))
    if not registered.get("confirmed"):
        await api.terminate_pod(pod.id)
        event("terminated_after_failed_registration", pod_id=pod.id)
        return 5
    # The in-Pod lease keeps the model honest; this keeper keeps the *billing* guard alive when
    # this process is gone. It exits by itself when the session file or the lease disappears.
    keeper = subprocess.Popen(
        [
            sys.executable,
            "lease_keepalive.py",
            "--minutes",
            # The keeper must not outlive the window it serves: the old `+30` kept an aborted
            # window's Pod alive (and billing) for half an hour after the client was gone.
            str(max(5, int(args.lease_seconds or LEASE_SECONDS) // 60 + 2)),
            "--cap-usd",
            str(max_session_spend),
            "--previous-spend-usd",
            str(float(already_spent)),
            "--idle-minutes",
            "10",
        ],
        cwd=str(HERE),
        stdout=open(HERE / "lease-keepalive.log", "ab"),
        stderr=subprocess.STDOUT,
        creationflags=0x00000008 | 0x00000200,
        close_fds=True,
    )
    event("lease_keeper_armed", pid=keeper.pid)
    token = data["lease_token"]
    deadline = time.time() + 3600
    ready = False
    beats = 0
    last_state = None
    code = 0
    pod_gone = False
    try:
        while time.time() < deadline:
            status, _body, reason = models_ready(pod.id, key)
            last_state = reason
            if status:
                ready = True
                break
            # A real client heartbeats during startup, which is what makes the startup window a
            # legitimate lease rather than a missing heartbeat.
            if request(heartbeat_url(pod.id), method="POST", token=token, timeout=10)[0] == 200:
                beats += 1
            if beats % 10 == 1:
                event("startup_heartbeat", beats=beats, models_status=reason)
            await asyncio.sleep(15)
        if not ready:
            event("never_ready", last_models_status=last_state)
            code = 3
        else:
            event("ready", startup_heartbeats=beats, models_status=200)
            while True:
                status_code, _ = request(heartbeat_url(pod.id), method="POST", token=token, timeout=10)
                beats += 1
                if status_code == 404:
                    # The provider no longer knows this Pod: it was terminated. Stop heartbeating
                    # instead of writing 404s until the process is killed by hand.
                    pod_gone = True
                    event("pod_gone_from_provider", pod_id=pod.id, beats=beats)
                    break
                if beats % 20 == 0:
                    event("heartbeat", beats=beats, status=status_code)
                await asyncio.sleep(15)
    except KeyboardInterrupt:
        event("keeper_interrupted")
    finally:
        if args.leave_on_exit:
            event("keeper_exit_leaving_pod", pod_id=pod.id)
        elif pod_gone:
            # The Pod is already absent (terminated by the operator or gone from the provider).
            # Continuing to heartbeat it produced a 404 every 15 s forever and made the log look
            # like a live session after the money had already stopped.
            event("keeper_exit_pod_already_gone", pod_id=pod.id)
        else:
            try:
                await api.terminate_pod(pod.id)
                event("terminated_by_keeper", pod_id=pod.id)
            except Exception as error:  # noqa: BLE001
                event("terminate_failed", pod_id=pod.id, error=type(error).__name__)
    return code


def chat(args) -> int:
    session = load_session()
    payload = {
        "model": "orcarouter-qwen38-27b-q5km",
        "messages": [{"role": "user", "content": args.prompt}],
        "temperature": args.temperature,
        "max_tokens": args.max_tokens,
        "stream": False,
    }
    if args.tools:
        payload["tools"] = json.loads(Path(args.tools).read_text(encoding="utf-8"))
        payload["tool_choice"] = "auto"
    started = time.time()
    status, body = request(
        session["base_url"] + "/v1/chat/completions",
        method="POST",
        token=session["llm_api_key"],
        body=json.dumps(payload).encode(),
        timeout=args.timeout,
    )
    elapsed = round(time.time() - started, 2)
    text = body.decode("utf-8", "replace")
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    out = {"at": now(), "status": status, "elapsed_seconds": elapsed, "request": {"prompt": args.prompt}}
    if parsed:
        out["model"] = parsed.get("model")
        out["usage"] = parsed.get("usage")
        message = (parsed.get("choices") or [{}])[0].get("message") or {}
        out["content"] = message.get("content")
        out["tool_calls"] = message.get("tool_calls")
    else:
        out["body"] = text[:2000]
    target = Path(args.save) if args.save else None
    if target:
        target.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1)[:6000])
    return 0 if status == 200 else 3


def status(args) -> int:
    session = load_session()
    ready, status, reason = models_ready(session["pod_id"], session["llm_api_key"])
    beat = request(heartbeat_url(session["pod_id"]), method="POST", token=session["lease_token"], timeout=10)[0]
    print(json.dumps({"pod_id": session["pod_id"], "models_status": status, "reason": reason, "heartbeat_status": beat}))
    return 0 if ready else 3


def terminate(args) -> int:
    session = load_session()
    os.environ["RUNPOD_API_KEY"] = key_or_exit()

    from runpod_api_tools import running_pods, terminate as provider_terminate

    key = os.environ["RUNPOD_API_KEY"]
    before = [row["id"] for row in running_pods(key)]
    if session["pod_id"] in before:
        provider_terminate(key, session["pod_id"])
    after = [row["id"] for row in running_pods(key)]
    event("terminated_by_operator", pod_id=session["pod_id"], before=before, after=after)
    if not after:
        # The next `start` is a new paid window and needs a new intent identity.
        STAMP_FILE.unlink(missing_ok=True)
    return 0 if not after else 4


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p_start = sub.add_parser("start")
    p_start.add_argument("--leave-on-exit", action="store_true")
    p_start.add_argument("--lease-seconds", type=int, default=0)
    p_start.add_argument("--max-spend", type=float, default=SESSION_GPU_CAP_USD)
    p_start.add_argument("--balance-floor", type=float, default=PROTECTED_BALANCE_USD)
    p_start.add_argument(
        "--reuse-stamp",
        action="store_true",
        help="resume the same paid window (default: start a new intent identity)",
    )
    sub.add_parser("status")
    sub.add_parser("terminate")
    p_chat = sub.add_parser("chat")
    p_chat.add_argument("--prompt", required=True)
    p_chat.add_argument("--tools")
    p_chat.add_argument("--temperature", type=float, default=0.2)
    p_chat.add_argument("--max-tokens", type=int, default=512)
    p_chat.add_argument("--timeout", type=float, default=300)
    p_chat.add_argument("--save")
    args = parser.parse_args()
    if args.command == "start":
        return asyncio.run(start(args))
    if args.command == "chat":
        return chat(args)
    if args.command == "status":
        return status(args)
    return terminate(args)


if __name__ == "__main__":
    raise SystemExit(main())
