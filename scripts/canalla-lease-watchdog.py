"""A26 — the independent lease controller that stops a Pod when its client is gone.

Why this exists
---------------
Every other protection is owned by the machine that can die. The in-Pod lease parks the runtime — it
refuses inference and releases the GPU — but a parked container is still a **billing** container, and
a provider restart brings it back. A detached local watchdog dies with Windows. RunPod's
CreatePodRequest has no terminate-after, TTL or max-runtime field (``a26-provider-api.json``), so the
provider will never stop a forgotten Pod on its own.

So the lease lives on infrastructure that outlives the desktop: a small service on the owner's
existing gateway host. A direct-mode backend *announces* the one Pod it created and then refreshes
that lease; when the refreshes stop — crash, sleep, dead network, unplugged laptop, a driver that
never returns — the controller terminates exactly that Pod through the provider API and verifies
that the provider agrees.

The money rule
--------------
An unreadable provider is **never** evidence that billing stopped. The first version of this file
collapsed "no answer" and "no Pod" into one value, so a 401, a 429 or a timeout could close a lease
while the Pod kept billing and nothing retried. Every read now returns a typed state:

``PRESENT``       the provider described the Pod
``NON_BILLING``   the provider says it is EXITED / TERMINATED / GONE
``ABSENT``        the provider answered 404 for this id (documented unknown-id behaviour)
``AUTH_ERROR``    401/403 — the guard cannot act, which is a *louder* failure, not a quieter one
``TRANSIENT``     429/5xx/timeout/network — retry, never conclude
``INVALID``       a 200 whose body is not a Pod — never conclude

A lease is closed only on ``NON_BILLING``/``ABSENT`` after the guard's own terminate attempt, and
an inconclusive attempt keeps the lease live with an escalating, audited risk flag.

Contract
--------
* Only Pod ids explicitly registered by an authenticated client are ever touched. No prefix match,
  no Pod creation, no volume handling.
* ``POST /lease``        register or renew one Pod (bound to its session id)
* ``DELETE /lease/<id>`` the client says it stopped the Pod; the guard **verifies** before closing
* ``GET /lease``         read-only diagnosis
* ``GET /lease/ready``   the readiness the product must check *before* it creates a Pod
* ``GET /health``        liveness for the operator

    python scripts/canalla-lease-watchdog.py --self-test
    python scripts/canalla-lease-watchdog.py --serve --port 8077

Deployment (owner host, systemd + nginx in front): ``deploy/canalla-lease/``.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROVIDER_API = "https://api.runpod.io/v2"
USER_AGENT = "canalla-lease-watchdog/1.1"
POD_ID = re.compile(r"^[a-z0-9]{8,24}$")

MIN_TTL_SECONDS = 60
MAX_TTL_SECONDS = 3600
DEFAULT_TTL_SECONDS = 300
# The owner's authorisation, enforced here and not by the client.
MAX_HOURLY_PRICE_USD = 2.19
# A terminate is re-sent at most this often while the provider refuses to confirm it.
TERMINATE_BACKOFF_SECONDS = 10.0
# After this many unconfirmed terminate attempts the lease is flagged as an active financial risk.
RISK_AFTER_ATTEMPTS = 3
def _state_dir() -> Path:
    """``CANALLA_LEASE_STATE`` may name a directory or the JSON file itself.

    Reading it as a directory unconditionally produced ``…/leases.json/leases.json``: the service
    started, answered, and wrote its registry to a path nobody would look at.
    """
    raw = os.environ.get("CANALLA_LEASE_STATE", "").strip()
    if not raw:
        return Path("/var/lib/canalla-lease")
    path = Path(raw)
    return path.parent if path.suffix == ".json" else path


STATE_DIR = _state_dir()

# --------------------------------------------------------------------------- typed provider state

PRESENT = "PRESENT"
NON_BILLING = "NON_BILLING"
ABSENT = "ABSENT"
AUTH_ERROR = "AUTH_ERROR"
TRANSIENT = "TRANSIENT"
INVALID = "INVALID"

NON_BILLING_STATUSES = frozenset({"EXITED", "TERMINATED", "GONE"})


@dataclass(frozen=True)
class PodState:
    """What the provider actually told us, not what we hoped it said."""

    kind: str
    pod: dict | None = None
    http_status: int = 0
    detail: str = ""

    @property
    def gone(self) -> bool:
        """Only these two states mean the Pod is no longer billing."""
        return self.kind in {NON_BILLING, ABSENT}

    @property
    def present(self) -> bool:
        return self.kind == PRESENT

    @property
    def inconclusive(self) -> bool:
        return self.kind in {AUTH_ERROR, TRANSIENT, INVALID}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime | None = None) -> str:
    return (value or utc_now()).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- pure rules


def clamp_ttl(value: object) -> int:
    """A client cannot buy an unbounded guard rail. Bad input gets the default, not infinity."""
    try:
        seconds = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_TTL_SECONDS
    return max(MIN_TTL_SECONDS, min(seconds, MAX_TTL_SECONDS))


def clamp_price(value: object) -> float:
    """The announced ceiling may only narrow the authorisation, never widen it."""
    try:
        price = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return MAX_HOURLY_PRICE_USD
    if price <= 0:
        return MAX_HOURLY_PRICE_USD
    return min(price, MAX_HOURLY_PRICE_USD)


def valid_pod_id(value: object) -> bool:
    return isinstance(value, str) and bool(POD_ID.match(value))


def expired(lease: "Lease", now: float) -> bool:
    return now - lease.last_seen_at >= lease.ttl_seconds


def price_violation(lease: "Lease", pod: dict) -> str | None:
    """Reason the provider's own numbers contradict the announcement, or None."""
    ceiling = lease.max_hourly or MAX_HOURLY_PRICE_USD
    if ceiling > MAX_HOURLY_PRICE_USD:
        ceiling = MAX_HOURLY_PRICE_USD
    try:
        rate = float(pod.get("cost") or 0)
    except (TypeError, ValueError):
        return None
    if rate > ceiling + 0.0001:
        return f"price_violation rate={rate} max={ceiling}"
    return None


def provider_created_at(pod: dict) -> str | None:
    return pod.get("createdAt") or pod.get("lastStartedAt") or None


# --------------------------------------------------------------------------- state


@dataclass
class Lease:
    pod_id: str
    session_id: str = ""
    ttl_seconds: int = DEFAULT_TTL_SECONDS
    gpu: str = ""
    max_hourly: float = MAX_HOURLY_PRICE_USD
    announced_at: float = field(default_factory=time.time)
    last_seen_at: float = field(default_factory=time.time)
    created_at: str = ""
    # live | terminated | releasing | released | failed
    status: str = "live"
    detail: str = ""
    terminated_at: str = ""
    terminate_attempts: int = 0
    last_attempt_at: float = 0.0
    # Set when the client asked to close the lease; the guard verifies before closing.
    release_requested_at: float = 0.0
    last_state: str = ""
    risk: str = ""

    @property
    def last_seen_iso(self) -> str:
        return datetime.fromtimestamp(self.last_seen_at, timezone.utc).isoformat(timespec="seconds")


class Registry:
    """Leases as a small JSON document, written atomically, readable by an operator.

    Persisting matters: a controller restart must not forget a Pod that is still billing. A damaged
    or unreadable document is *not* treated as "no leases": the controller refuses to act blindly and
    says so, because silently dropping the record is how a protected Pod becomes unguarded.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (STATE_DIR / "leases.json")
        self._lock = threading.Lock()
        self._leases: dict[str, Lease] = {}
        self.corrupt = False
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            rows = raw.get("leases") or []
            if not isinstance(rows, list):
                raise ValueError("leases is not a list")
        except (OSError, ValueError):
            # Keep the file for forensics; start empty but never pretend it was clean.
            self.corrupt = True
            return
        for row in rows:
            try:
                lease = Lease(**{k: v for k, v in row.items() if k in Lease.__dataclass_fields__})
            except (TypeError, ValueError):
                self.corrupt = True
                continue
            self._leases[lease.pod_id] = lease

    def save(self) -> None:
        with self._lock:
            payload = {
                "written_at": iso(),
                "corrupt_on_load": self.corrupt,
                "leases": [asdict(lease) for lease in self._leases.values()],
            }
            text = json.dumps(payload, ensure_ascii=False, indent=1)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, self.path)

    def upsert(self, pod_id: str, *, now: float | None = None, **fields) -> Lease:
        moment = time.time() if now is None else now
        with self._lock:
            lease = self._leases.get(pod_id)
            if lease is None:
                lease = Lease(pod_id=pod_id, announced_at=moment)
                self._leases[pod_id] = lease
            elif lease.status in {"terminated", "released", "failed"}:
                # A new announcement for a closed lease is only a new session if the provider still
                # has the Pod; re-open so a slow client retry is not silently dropped, and let the
                # next tick judge it.
                lease.status, lease.detail = "live", ""
                lease.terminate_attempts = 0
                lease.risk = ""
            lease.ttl_seconds = clamp_ttl(fields.get("ttl_seconds", lease.ttl_seconds))
            lease.last_seen_at = moment
            if fields.get("session_id"):
                lease.session_id = str(fields["session_id"])[:64]
            if fields.get("gpu"):
                lease.gpu = str(fields["gpu"])[:80]
            if fields.get("max_hourly"):
                lease.max_hourly = clamp_price(fields["max_hourly"])
            if fields.get("created_at"):
                lease.created_at = str(fields["created_at"])[:40]
            # A renewal cancels a pending release request: the client is demonstrably still alive.
            lease.release_requested_at = 0.0
        return lease

    def request_release(self, pod_id: str, why: str = "released by client") -> bool:
        """Mark the client's *intent*. The guard still verifies the Pod before closing."""
        with self._lock:
            lease = self._leases.get(pod_id)
            if lease is None:
                return False
            lease.release_requested_at = time.time()
            lease.detail = f"release requested: {why}"
            lease.status = "releasing" if lease.status == "live" else lease.status
            return True

    def close(self, pod_id: str, status: str, detail: str) -> None:
        with self._lock:
            lease = self._leases.get(pod_id)
            if lease is None:
                return
            lease.status = status
            lease.detail = detail
            lease.terminated_at = iso()
            lease.risk = ""

    def get(self, pod_id: str) -> Lease | None:
        with self._lock:
            return self._leases.get(pod_id)

    def all(self) -> list[Lease]:
        with self._lock:
            return list(self._leases.values())

    def prune(self, older_than_seconds: float = 3600) -> None:
        cutoff = time.time() - older_than_seconds
        with self._lock:
            for pod_id, lease in list(self._leases.items()):
                if lease.status not in {"live", "releasing"} and lease.last_seen_at < cutoff:
                    self._leases.pop(pod_id, None)


# --------------------------------------------------------------------------- provider


def _request(url: str, key: str, *, method: str = "GET", payload: dict | None = None):
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Authorization": f"Bearer {key}", "User-Agent": USER_AGENT}
    if body:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        return 0, str(error).encode()


def classify_read(status: int, raw: bytes) -> PodState:
    """Pure mapping from an HTTP answer to a typed state. Never guesses in the cheap direction."""
    if status == 200:
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            return PodState(INVALID, http_status=status, detail="body is not JSON")
        if not isinstance(data, dict) or not data.get("id"):
            return PodState(INVALID, http_status=status, detail="body is not a Pod")
        pod_status = str(data.get("status") or "").upper()
        if pod_status in NON_BILLING_STATUSES:
            return PodState(NON_BILLING, pod=data, http_status=status, detail=pod_status)
        return PodState(PRESENT, pod=data, http_status=status, detail=pod_status or "unknown status")
    if status == 404:
        # RunPod documents 404 for an id it does not know. That is the only conclusion this
        # endpoint lets us draw, and it is a conclusion about *existence*, not about billing.
        return PodState(ABSENT, http_status=status, detail="HTTP 404")
    if status in (401, 403):
        return PodState(AUTH_ERROR, http_status=status, detail=f"HTTP {status}")
    if status == 429 or status >= 500 or status == 0:
        return PodState(TRANSIENT, http_status=status, detail=f"HTTP {status}")
    return PodState(INVALID, http_status=status, detail=f"unexpected HTTP {status}")


def read_pod(key: str, pod_id: str) -> PodState:
    status, raw = _request(f"{PROVIDER_API}/pods/{pod_id}", key)
    return classify_read(status, raw)


@dataclass(frozen=True)
class TerminateAttempt:
    kind: str  # ACCEPTED | ABSENT | AUTH_ERROR | TRANSIENT | REFUSED
    http_status: int = 0
    detail: str = ""


def classify_terminate(status: int, raw: bytes) -> TerminateAttempt:
    text = raw[:120].decode("utf-8", "replace")
    if status in (200, 202, 204):
        return TerminateAttempt("ACCEPTED", status, text)
    if status == 404:
        return TerminateAttempt("ABSENT", status, text)
    if status in (401, 403):
        return TerminateAttempt("AUTH_ERROR", status, text)
    if status == 429 or status >= 500 or status == 0:
        return TerminateAttempt("TRANSIENT", status, text)
    return TerminateAttempt("REFUSED", status, text)


def terminate_pod(key: str, pod_id: str) -> TerminateAttempt:
    """Terminate once; the caller verifies. Never touches anything but this exact id."""
    status, raw = _request(
        f"{PROVIDER_API}/pods/{pod_id}/action",
        key,
        method="POST",
        payload={"action": "terminate"},
    )
    return classify_terminate(status, raw)


def provider_reachable(key: str) -> tuple[bool, str]:
    """A real provider call, for the readiness the product checks before it rents anything."""
    status, raw = _request(f"{PROVIDER_API}/pods", key)
    if status == 200:
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            return False, "pods body is not JSON"
        if not isinstance(data, dict) or not isinstance(data.get("pods"), list):
            return False, "pods body has no list"
        return True, f"HTTP 200 {len(data['pods'])} pod(s)"
    if status in (401, 403):
        return False, f"provider rejected the key (HTTP {status})"
    return False, f"provider answered HTTP {status}"


# --------------------------------------------------------------------------- tick


@dataclass
class TickResult:
    checked: int = 0
    terminated: list[str] = field(default_factory=list)
    released: list[str] = field(default_factory=list)
    inconclusive: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


class Controller:
    def __init__(self, registry: Registry, api_key: str, *, clock=time.time, audit=None) -> None:
        self.registry = registry
        self.api_key = api_key
        self.clock = clock
        self.audit = audit or (lambda row: None)
        self.last_tick_at = 0.0
        self.last_tick_ok = False

    # -- one pass over every live lease -----------------------------------------------------

    def tick(self) -> TickResult:
        result = TickResult()
        for lease in self.registry.all():
            if lease.status not in {"live", "releasing"}:
                continue
            result.checked += 1
            now = self.clock()
            state = read_pod(self.api_key, lease.pod_id)
            lease.last_state = f"{state.kind}:{state.detail}"
            if state.gone:
                # The provider positively says it is not billing. Close without a terminate call.
                status = "released" if lease.release_requested_at else "terminated"
                self.registry.close(lease.pod_id, status, f"provider: {state.detail}")
                result.released.append(lease.pod_id)
                self.audit(
                    {"event": "already_gone", "pod_id": lease.pod_id, "state": state.kind,
                     "detail": state.detail}
                )
                continue
            if state.present and not lease.created_at:
                lease.created_at = provider_created_at(state.pod) or ""
            violation = price_violation(lease, state.pod) if state.present else None
            wants_stop = expired(lease, now) or lease.release_requested_at > 0 or bool(violation)
            if not wants_stop:
                continue
            if state.inconclusive:
                # We cannot see the Pod, so we cannot claim it stopped. Keep the lease and the
                # obligation, and try again: an unreadable provider is not a terminated Pod.
                self._mark_inconclusive(lease, state, result)
                continue
            reason = violation or ("released by client" if lease.release_requested_at else "lease_expired")
            self._stop(lease, reason, result)
        if result.errors:
            self.audit({"event": "tick_errors", "errors": result.errors})
        self.last_tick_at = self.clock()
        self.last_tick_ok = not result.errors
        self.registry.save()
        return result

    def _mark_inconclusive(self, lease: Lease, state: PodState, result: TickResult) -> None:
        lease.terminate_attempts += 1
        # A rejected credential will not heal by retrying, so it is a risk on the first observation.
        # A transient error has to persist before it is escalated.
        if state.kind == AUTH_ERROR or lease.terminate_attempts >= RISK_AFTER_ATTEMPTS:
            lease.risk = "billing_possible_unverified"
        lease.detail = f"cannot confirm state: {state.kind} {state.detail}"
        result.inconclusive.append(lease.pod_id)
        self.audit(
            {
                "event": "state_unreadable",
                "pod_id": lease.pod_id,
                "session_id": lease.session_id,
                "state": state.kind,
                "detail": state.detail,
                "attempt": lease.terminate_attempts,
                "risk": lease.risk,
            }
        )

    def _stop(self, lease: Lease, reason: str, result: TickResult) -> None:
        now = self.clock()
        if lease.terminate_attempts and now - lease.last_attempt_at < TERMINATE_BACKOFF_SECONDS:
            return
        lease.terminate_attempts += 1
        lease.last_attempt_at = now
        attempt = terminate_pod(self.api_key, lease.pod_id) if self.api_key else TerminateAttempt(
            "AUTH_ERROR", 0, "no provider key"
        )
        state = read_pod(self.api_key, lease.pod_id)
        lease.last_state = f"{state.kind}:{state.detail}"
        if state.gone:
            lease.status = "released" if lease.release_requested_at else "terminated"
            lease.detail = f"{reason}; {attempt.kind} {attempt.detail}; verified {state.kind}"
            lease.terminated_at = iso()
            lease.risk = ""
            result.terminated.append(lease.pod_id)
            self.audit(
                {
                    "event": "terminated",
                    "pod_id": lease.pod_id,
                    "session_id": lease.session_id,
                    "reason": reason,
                    "provider": f"{attempt.kind} HTTP {attempt.http_status}",
                    "verify": f"{state.kind} {state.detail}",
                    "attempt": lease.terminate_attempts,
                }
            )
            return
        # The provider still describes a Pod, or will not say. The lease stays open and the guard
        # keeps trying: closing it here is exactly the bug this file exists to prevent.
        lease.detail = (
            f"{reason}; terminate {attempt.kind} HTTP {attempt.http_status}; "
            f"still {state.kind} {state.detail}"
        )
        if attempt.kind == "AUTH_ERROR" or lease.terminate_attempts >= RISK_AFTER_ATTEMPTS:
            lease.risk = "billing_possible_unverified"
        result.inconclusive.append(lease.pod_id)
        self.audit(
            {
                "event": "terminate_unconfirmed",
                "pod_id": lease.pod_id,
                "session_id": lease.session_id,
                "reason": reason,
                "provider": f"{attempt.kind} HTTP {attempt.http_status}",
                "verify": f"{state.kind} {state.detail}",
                "attempt": lease.terminate_attempts,
                "risk": lease.risk,
            }
        )

    def ready(self, max_tick_age: float = 30.0) -> dict:
        """The readiness the product must obtain *before* it creates a Pod.

        A plain ``/health`` is not enough: a process can answer while its provider key is rejected
        or its tick loop is dead. This asks the provider itself and reports when the last pass ran.
        """
        reachable, detail = provider_reachable(self.api_key) if self.api_key else (False, "no key")
        age = (self.clock() - self.last_tick_at) if self.last_tick_at else None
        tick_ok = age is not None and age <= max_tick_age
        return {
            "ready": bool(reachable and tick_ok and not self.registry.corrupt),
            "provider": {"ok": reachable, "detail": detail},
            "tick": {"ok": tick_ok, "seconds_ago": round(age, 1) if age is not None else None},
            "registry": {"ok": not self.registry.corrupt, "path": str(self.registry.path)},
        }


# --------------------------------------------------------------------------- HTTP


def build_handler(registry: Registry, controller: Controller, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "canalla-lease/1.1"

        def log_message(self, fmt, *args):
            return

        def _json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            header = self.headers.get("Authorization") or ""
            offered = header[7:] if header.lower().startswith("bearer ") else ""
            if not token or not offered:
                return False
            return hmac.compare_digest(offered, token)

        def _drain(self) -> None:
            try:
                remaining = int(self.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                remaining = 0
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 65536))
                if not chunk:
                    break
                remaining -= len(chunk)

        def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler contract
            path = self.path.rstrip("/")
            if path in {"", "/health"}:
                live = [row for row in registry.all() if row.status in {"live", "releasing"}]
                return self._json(200, {"ok": True, "at": iso(), "live": len(live)})
            if not self._authorized():
                return self._json(401, {"error": "unauthorized"})
            if path == "/lease/ready":
                readiness = controller.ready()
                return self._json(200 if readiness["ready"] else 503, readiness)
            if path == "/lease":
                rows = [
                    {
                        "pod_id": row.pod_id,
                        "session_id": row.session_id,
                        "status": row.status,
                        "ttl_seconds": row.ttl_seconds,
                        "last_seen": row.last_seen_iso,
                        "gpu": row.gpu,
                        "created_at": row.created_at,
                        "last_state": row.last_state,
                        "risk": row.risk,
                        "detail": row.detail,
                    }
                    for row in registry.all()
                ]
                return self._json(200, {"leases": rows})
            return self._json(404, {"error": "not_found"})

        def do_POST(self):  # noqa: N802
            if not self._authorized():
                self._drain()
                return self._json(401, {"error": "unauthorized"})
            if self.path.rstrip("/") != "/lease":
                self._drain()
                return self._json(404, {"error": "not_found"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, OSError):
                return self._json(400, {"error": "bad_json"})
            pod_id = body.get("pod_id")
            if not valid_pod_id(pod_id):
                return self._json(400, {"error": "bad_pod_id"})
            existing = registry.get(pod_id)
            session_id = str(body.get("session_id") or "")[:64]
            if existing and existing.status in {"live", "releasing"} and existing.session_id:
                if session_id and existing.session_id != session_id:
                    # Two sessions must not fight over one Pod: whoever is not the owner cannot
                    # extend, shorten or close the other session's protection.
                    return self._json(409, {"error": "session_conflict", "pod_id": pod_id})
            lease = registry.upsert(
                pod_id,
                session_id=session_id,
                ttl_seconds=body.get("ttl_seconds"),
                gpu=body.get("gpu"),
                max_hourly=body.get("max_hourly"),
                created_at=body.get("created_at"),
            )
            registry.save()
            return self._json(
                200,
                {
                    "pod_id": lease.pod_id,
                    "ttl_seconds": lease.ttl_seconds,
                    "max_hourly": lease.max_hourly,
                    "renewed_at": lease.last_seen_iso,
                },
            )

        def do_DELETE(self):  # noqa: N802
            if not self._authorized():
                return self._json(401, {"error": "unauthorized"})
            pod_id = self.path.rstrip("/").rsplit("/", 1)[-1]
            if not valid_pod_id(pod_id):
                return self._json(400, {"error": "bad_pod_id"})
            lease = registry.get(pod_id)
            if lease is None:
                return self._json(404, {"released": False, "pod_id": pod_id})
            offered = self.headers.get("X-Lease-Session") or ""
            if lease.session_id and offered and offered != lease.session_id:
                return self._json(409, {"error": "session_conflict", "pod_id": pod_id})
            # Intent only. The guard verifies the Pod before it closes anything.
            registry.request_release(pod_id, "released by client")
            registry.save()
            return self._json(
                202,
                {"released": False, "verifying": True, "pod_id": pod_id,
                 "meaning": "the guard will confirm the Pod stopped billing before closing"},
            )

    return Handler


def serve(port: int, token: str, controller: Controller, registry: Registry, tick_seconds: float) -> int:
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            try:
                result = controller.tick()
                if result.terminated or result.inconclusive:
                    print(json.dumps({"tick": result.as_dict()}), flush=True)
            except Exception as error:  # noqa: BLE001 - the timer must survive one bad tick
                controller.last_tick_ok = False
                print(json.dumps({"tick_error": f"{type(error).__name__}: {error}"}), flush=True)
            stop.wait(tick_seconds)

    threading.Thread(target=loop, daemon=True, name="lease-tick").start()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), build_handler(registry, controller, token))
    print(json.dumps({"serving": f"127.0.0.1:{port}", "tick_seconds": tick_seconds}), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        stop.set()
    return 0


# --------------------------------------------------------------------------- self test


def self_test() -> int:
    """Offline proof of the rules and the state machine. No network, no provider, no money."""
    assert clamp_ttl(None) == DEFAULT_TTL_SECONDS
    assert clamp_ttl("nonsense") == DEFAULT_TTL_SECONDS
    assert clamp_ttl(5) == MIN_TTL_SECONDS
    assert clamp_ttl(10**9) == MAX_TTL_SECONDS
    assert clamp_price(9.99) == MAX_HOURLY_PRICE_USD
    assert clamp_price(1.09) == 1.09
    assert valid_pod_id("abc123def456")
    assert not valid_pod_id("abc-123")

    # The typed mapping is the whole point: only two states may close a lease.
    assert classify_read(200, json.dumps({"id": "p", "status": "RUNNING"}).encode()).kind == PRESENT
    assert classify_read(200, json.dumps({"id": "p", "status": "TERMINATED"}).encode()).kind == NON_BILLING
    assert classify_read(404, b"").kind == ABSENT
    assert classify_read(401, b"").kind == AUTH_ERROR
    assert classify_read(403, b"").kind == AUTH_ERROR
    assert classify_read(429, b"").kind == TRANSIENT
    assert classify_read(500, b"").kind == TRANSIENT
    assert classify_read(503, b"").kind == TRANSIENT
    assert classify_read(0, b"timeout").kind == TRANSIENT
    assert classify_read(200, b"<html>").kind == INVALID
    assert classify_read(418, b"").kind == INVALID
    assert not classify_read(401, b"").gone
    assert not classify_read(500, b"").gone
    assert not classify_read(200, b"<html>").gone
    assert classify_read(404, b"").gone

    lease = Lease(pod_id="abc123def456", ttl_seconds=60, announced_at=0.0, last_seen_at=0.0)
    assert not expired(lease, 59) and expired(lease, 60)
    lease.max_hourly = 1.2
    assert price_violation(lease, {"cost": 2.19}) is not None
    assert price_violation(lease, {"cost": 1.2}) is None

    # The controller against a fake provider: a live lease is untouched, an expired one is
    # terminated exactly once and verified, an unreadable one is *never* closed.
    global read_pod, terminate_pod
    real_read, real_terminate = read_pod, terminate_pod
    clock = [1000.0]
    calls: list[str] = []
    pods: dict[str, dict] = {
        "livepod1234": {"id": "livepod1234", "status": "RUNNING", "cost": 1.09},
        "expiredpod12": {"id": "expiredpod12", "status": "RUNNING", "cost": 1.09},
        "gonepod12345": {"id": "gonepod12345", "status": "TERMINATED", "cost": 1.09},
        "blindpod1234": {"id": "blindpod1234", "status": "RUNNING", "cost": 1.09},
    }

    def fake_read(key: str, pod_id: str) -> PodState:
        if pod_id == "blindpod1234":
            return PodState(AUTH_ERROR, http_status=401, detail="HTTP 401")
        pod = pods.get(pod_id)
        if pod is None:
            return PodState(ABSENT, http_status=404, detail="HTTP 404")
        # The fake answers the way the real classifier would, statuses included.
        return classify_read(200, json.dumps(pod).encode())

    def fake_terminate(key: str, pod_id: str) -> TerminateAttempt:
        calls.append(pod_id)
        pods.pop(pod_id, None)
        return TerminateAttempt("ACCEPTED", 200, "{{}}")

    read_pod, terminate_pod = fake_read, fake_terminate
    try:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="lease-selftest-") as folder:
            registry = Registry(Path(folder) / "leases.json")
            for pod_id, last_seen in (
                ("livepod1234", 1000.0),
                ("expiredpod12", 900.0),
                ("gonepod12345", 900.0),
                ("blindpod1234", 900.0),
            ):
                registry._leases[pod_id] = Lease(
                    pod_id=pod_id, ttl_seconds=60, announced_at=0.0, last_seen_at=last_seen,
                    max_hourly=1.2,
                )
            controller = Controller(registry, "key", clock=lambda: clock[0], audit=lambda row: None)
            result = controller.tick()
            assert sorted(result.terminated) == ["expiredpod12"], result
            assert calls == ["expiredpod12"], calls
            assert registry.get("livepod1234").status == "live"
            assert registry.get("gonepod12345").status == "terminated"
            # An unreadable Pod is never closed and never terminated on a guess.
            blind = registry.get("blindpod1234")
            assert blind.status == "live", blind
            assert blind.risk == "billing_possible_unverified", blind
            assert "blindpod1234" not in calls
    finally:
        read_pod, terminate_pod = real_read, real_terminate

    print("SELF-TEST PASS typed-read fail-closed ttl=clamped terminate=verified"
          " blind=kept risk=flagged")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Canalla LLM independent lease controller")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--once", action="store_true", help="one tick, then exit")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--ready", action="store_true", help="print readiness and exit")
    parser.add_argument("--port", type=int, default=8077)
    parser.add_argument("--tick-seconds", type=float, default=5.0)
    parser.add_argument("--state", default=str(STATE_DIR / "leases.json"))
    parser.add_argument(
        "--audit",
        default=str(Path(os.environ.get("CANALLA_LEASE_LOG", "/var/log/canalla-lease/audit.jsonl"))),
    )
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    registry = Registry(Path(args.state))
    audit_path = Path(args.audit)

    def audit(row: dict) -> None:
        row = {"at": iso(), **row}
        try:
            audit_path.parent.mkdir(parents=True, exist_ok=True)
            with audit_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass
        print(json.dumps(row, ensure_ascii=False), flush=True)

    api_key = os.environ.get("RUNPOD_API_KEY", "")
    controller = Controller(registry, api_key, audit=audit)

    if args.ready:
        readiness = controller.ready()
        controller.last_tick_at = controller.clock()
        readiness["registry"] = {"ok": not registry.corrupt, "path": str(registry.path)}
        print(json.dumps(readiness, indent=1))
        return 0 if readiness["ready"] else 3
    if args.once:
        print(json.dumps(controller.tick().as_dict()))
        return 0
    if args.serve:
        token = os.environ.get("CANALLA_LEASE_TOKEN", "")
        if len(token) < 32:
            print("CANALLA_LEASE_TOKEN must be at least 32 characters", file=sys.stderr)
            return 2
        if not api_key:
            print("RUNPOD_API_KEY is required to terminate anything", file=sys.stderr)
            return 2
        return serve(args.port, token, controller, registry, args.tick_seconds)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
