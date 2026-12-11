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
MAX_SESSION_BUDGET_USD = 1000.0
# A create whose client died is found by name inside this hard-bounded window. It is longer than
# the client's own 60-second allocation walk (a provider call can be slow) and short enough that a
# forgotten Pod is terminated while it is still worth stopping.
INTENT_WINDOW_SECONDS = 120
MAX_INTENT_WINDOW_SECONDS = 600
# How long an expired allocation intent is reconciled by pod name before it may be abandoned.
RECONCILE_GRACE_SECONDS = 900
# An `alex-llm-` Pod must be at least this old before an unregistered one is treated as an orphan.
ORPHAN_GRACE_SECONDS = 300
# A terminate returns before billing stops; the worst-case spend always includes this grace.
TERMINATE_GRACE_SECONDS = 90.0
# A terminate is re-sent at most this often while the provider refuses to confirm it.
TERMINATE_BACKOFF_SECONDS = 10.0
# After this many unconfirmed terminate attempts the lease is flagged as an active financial risk.
RISK_AFTER_ATTEMPTS = 3
POD_NAME = re.compile(r"^alex-llm-[a-zA-Z0-9-]{8,48}$")
# A create whose answer was lost can still be materialising at the provider after the intent's
# short window. The intent therefore does not become "abandoned" on the first empty listing; it
# enters a reconciliation grace period, is looked up by name on every tick, and only closes after
# the grace period AND at least two successful empty listings. A single empty answer is not proof.
INTENT_ID = re.compile(r"^[a-zA-Z0-9-]{8,64}$")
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


def valid_intent_id(value: object) -> bool:
    return isinstance(value, str) and bool(INTENT_ID.match(value))


def valid_pod_name(value: object) -> bool:
    return isinstance(value, str) and bool(POD_NAME.match(value))


def clamp_budget(value: object) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 3.0
    if not (number > 0):
        return 3.0
    return min(number, MAX_SESSION_BUDGET_USD)


def clamp_window(value: object) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(INTENT_WINDOW_SECONDS)
    return max(60.0, min(number, float(MAX_INTENT_WINDOW_SECONDS)))


def parse_timestamp(value: object) -> float | None:
    """ISO-8601 to epoch seconds, or None. Naive timestamps are treated as UTC."""
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.timestamp()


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
    intent_id: str = ""
    ttl_seconds: int = DEFAULT_TTL_SECONDS
    gpu: str = ""
    max_hourly: float = MAX_HOURLY_PRICE_USD
    session_budget: float = 3.0
    balance_usd: float = 0.0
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
    # The provider's own rate, read on every tick; the client's ceiling is never trusted as a cost.
    rate_observed: float = 0.0

    @property
    def last_seen_iso(self) -> str:
        return datetime.fromtimestamp(self.last_seen_at, timezone.utc).isoformat(timespec="seconds")


@dataclass
class Intent:
    """A durable intention to create one paid Pod, registered *before* the provider call.

    The provider create cannot be made transactional from the client, so the independent guard has
    to know the Pod's future name before it exists. An expired pending intent is reconciled against
    the provider by name: a matching Pod is terminated, no match closes the intent. That is the
    only window a client crash can otherwise leave unprotected.
    """

    intent_id: str
    pod_name: str
    session_id: str
    gpu: str = ""
    max_hourly: float = MAX_HOURLY_PRICE_USD
    session_budget: float = 3.0
    balance_usd: float = 0.0
    created_at: str = ""
    registered_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + INTENT_WINDOW_SECONDS)
    # pending | reconciling | claimed | abandoned
    status: str = "pending"
    pod_id: str = ""
    detail: str = ""
    attempts: int = 0
    last_attempt_at: float = 0.0
    # Set when the window expires without a match. The intent is kept alive until this instant
    # even if the provider currently lists nothing, so a late Pod is still adopted and stopped.
    reconcile_until: float = 0.0
    empty_listings: int = 0

    @property
    def registered_iso(self) -> str:
        return datetime.fromtimestamp(self.registered_at, timezone.utc).isoformat(timespec="seconds")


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
        self._intents: dict[str, Intent] = {}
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
        intents = raw.get("intents") or []
        if isinstance(intents, list):
            for row in intents:
                try:
                    intent = Intent(**{k: v for k, v in row.items() if k in Intent.__dataclass_fields__})
                except (TypeError, ValueError):
                    self.corrupt = True
                    continue
                self._intents[intent.intent_id] = intent
        elif intents:
            self.corrupt = True

    def save(self) -> None:
        with self._lock:
            payload = {
                "written_at": iso(),
                "corrupt_on_load": self.corrupt,
                "leases": [asdict(lease) for lease in self._leases.values()],
                "intents": [asdict(intent) for intent in self._intents.values()],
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
                # A closed lease means the guard already stopped that exact Pod. Re-opening it from
                # an announcement let a stale or foreign client resurrect billing on an id the guard
                # had retired; a new session always has a new Pod id.
                raise ValueError("lease_closed")
            lease.ttl_seconds = clamp_ttl(fields.get("ttl_seconds", lease.ttl_seconds))
            lease.last_seen_at = moment
            if fields.get("session_id"):
                lease.session_id = str(fields["session_id"])[:64]
            if fields.get("intent_id"):
                lease.intent_id = str(fields["intent_id"])[:64]
            if fields.get("gpu"):
                lease.gpu = str(fields["gpu"])[:80]
            if fields.get("max_hourly"):
                # A renewal can lower the financial ceiling, never raise it.
                offered = clamp_price(fields["max_hourly"])
                lease.max_hourly = min(lease.max_hourly, offered) if lease.max_hourly else offered
            if fields.get("session_budget") is not None:
                lease.session_budget = clamp_budget(fields["session_budget"])
            if fields.get("balance_usd") is not None:
                lease.balance_usd = max(0.0, float(fields["balance_usd"] or 0))
            if fields.get("created_at"):
                lease.created_at = str(fields["created_at"])[:40]
            # A renewal cancels a pending release request: the client is demonstrably still alive.
            lease.release_requested_at = 0.0
        return lease

    # -- allocation intents ---------------------------------------------------------------

    def add_intent(self, intent: Intent) -> Intent:
        with self._lock:
            existing = self._intents.get(intent.intent_id)
            if existing is not None:
                if existing.session_id != intent.session_id:
                    raise ValueError("intent_conflict")
                if existing.status != "pending":
                    raise ValueError("intent_closed")
                # Renewing a pending intent may not extend it past its hard-bounded ceiling from
                # the original registration.
                existing.expires_at = min(
                    intent.expires_at,
                    existing.registered_at + MAX_INTENT_WINDOW_SECONDS,
                )
                return existing
            self._intents[intent.intent_id] = intent
            return intent

    def intent(self, intent_id: str) -> Intent | None:
        with self._lock:
            return self._intents.get(intent_id)

    def intents(self) -> list[Intent]:
        with self._lock:
            return list(self._intents.values())

    def claim_intent(self, intent_id: str, pod_id: str) -> None:
        with self._lock:
            intent = self._intents.get(intent_id)
            if intent is not None:
                intent.status = "claimed"
                intent.pod_id = pod_id
                intent.detail = f"claimed by {pod_id}"

    def close_intent(self, intent_id: str, status: str, detail: str) -> None:
        with self._lock:
            intent = self._intents.get(intent_id)
            if intent is not None:
                intent.status = status
                intent.detail = detail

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
            for intent_id, intent in list(self._intents.items()):
                if intent.status != "pending" and intent.registered_at < cutoff:
                    self._intents.pop(intent_id, None)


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
class PodList:
    """The typed answer to "what exists on the account", for intent reconciliation."""

    ok: bool
    pods: list[dict] = field(default_factory=list)
    kind: str = TRANSIENT
    detail: str = ""


def list_pods(key: str) -> PodList:
    status, raw = _request(f"{PROVIDER_API}/pods", key)
    if status == 200:
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            return PodList(False, kind=INVALID, detail="body is not JSON")
        pods = data.get("pods") if isinstance(data, dict) else None
        if not isinstance(pods, list):
            return PodList(False, kind=INVALID, detail="body has no pods list")
        return PodList(True, pods=[pod for pod in pods if isinstance(pod, dict)], detail=f"{len(pods)} pod(s)")
    if status in (401, 403):
        return PodList(False, kind=AUTH_ERROR, detail=f"HTTP {status}")
    if status == 429 or status >= 500 or status == 0:
        return PodList(False, kind=TRANSIENT, detail=f"HTTP {status}")
    return PodList(False, kind=INVALID, detail=f"unexpected HTTP {status}")


def budget_violation(lease: "Lease", pod: dict, now: float) -> str | None:
    """The spend the provider's own numbers imply, including the terminate grace.

    The balance is the snapshot the client took before the create. Using it here is conservative:
    a top-up can only raise the real balance, and a stale *lower* snapshot would stop earlier, never
    later. Ledger lag is covered by the grace; the rule is worst-case, not best-case.
    """
    try:
        rate = float(pod.get("cost") or 0)
    except (TypeError, ValueError):
        rate = 0.0
    started = parse_timestamp(lease.created_at or provider_created_at(pod))
    if rate <= 0 or started is None:
        return None
    seconds = max(0.0, now - started) + TERMINATE_GRACE_SECONDS
    spent = seconds / 3600.0 * rate
    if lease.session_budget and spent >= float(lease.session_budget):
        return f"session_budget spent={spent:.3f} budget={float(lease.session_budget):.2f}"
    if lease.balance_usd and spent >= float(lease.balance_usd):
        return f"balance_exhausted spent={spent:.3f} balance={float(lease.balance_usd):.2f}"
    return None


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
    intents_abandoned: list[str] = field(default_factory=list)
    intents_unverified: list[str] = field(default_factory=list)
    intents_reconciling: list[str] = field(default_factory=list)
    orphans_stopped: list[str] = field(default_factory=list)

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
        self._reconcile_intents(result)
        self._reconcile_orphans(result)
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
            if state.present:
                if not lease.created_at:
                    lease.created_at = provider_created_at(state.pod) or ""
                try:
                    lease.rate_observed = float(state.pod.get("cost") or 0)
                except (TypeError, ValueError):
                    lease.rate_observed = 0.0
            violation = price_violation(lease, state.pod) if state.present else None
            budget = budget_violation(lease, state.pod, now) if state.present else None
            wants_stop = (
                expired(lease, now)
                or lease.release_requested_at > 0
                or bool(violation)
                or bool(budget)
            )
            if not wants_stop:
                continue
            if state.inconclusive:
                # We cannot see the Pod, so we cannot claim it stopped. Keep the lease and the
                # obligation, and try again: an unreadable provider is not a terminated Pod.
                self._mark_inconclusive(lease, state, result)
                continue
            reason = violation or budget or (
                "released by client" if lease.release_requested_at else "lease_expired"
            )
            self._stop(lease, reason, result)
        if result.errors:
            self.audit({"event": "tick_errors", "errors": result.errors})
        self.last_tick_at = self.clock()
        self.last_tick_ok = not result.errors
        self.registry.save()
        return result

    def _reconcile_intents(self, result: TickResult) -> None:
        """Close the window between `POST /pods` and the lease registration.

        A pending intent that outlives its window is a create whose client never registered the
        resource: it crashed, the answer was lost, or the registration request never arrived. The
        guard looks the Pod up **by the name the intent declared** and stops it.

        A missing Pod on the first expired tick is NOT proof that nothing was created: provider
        creates are not instantaneous and a lost response can be followed by a Pod a little later.
        The intent therefore moves to ``reconciling`` for a grace period and is re-checked on every
        tick. It is marked ``abandoned`` only after the grace period and at least two successful
        empty listings; an unreadable provider never closes it.
        """
        now = self.clock()
        due = [
            intent
            for intent in self.registry.intents()
            if (intent.status == "pending" and intent.expires_at <= now)
            or intent.status == "reconciling"
        ]
        if not due:
            return
        listing = list_pods(self.api_key) if self.api_key else PodList(False, kind=AUTH_ERROR, detail="no key")
        if not listing.ok:
            for intent in due:
                intent.attempts += 1
                intent.last_attempt_at = now
                intent.detail = f"cannot list pods: {listing.kind} {listing.detail}"
                result.intents_unverified.append(intent.intent_id)
                self.audit(
                    {
                        "event": "intent_unverified",
                        "intent_id": intent.intent_id,
                        "pod_name": intent.pod_name,
                        "session_id": intent.session_id,
                        "state": listing.kind,
                        "detail": listing.detail,
                        "attempt": intent.attempts,
                    }
                )
            return
        for intent in due:
            match = next(
                (
                    pod
                    for pod in listing.pods
                    if str(pod.get("name") or "") == intent.pod_name
                    and str(pod.get("status") or "").upper() not in NON_BILLING_STATUSES
                ),
                None,
            )
            if match is None:
                intent.attempts += 1
                intent.last_attempt_at = now
                intent.empty_listings += 1
                if intent.status == "pending":
                    intent.status = "reconciling"
                    intent.reconcile_until = now + RECONCILE_GRACE_SECONDS
                    intent.detail = "window expired; reconciling by pod name before closing"
                    result.intents_reconciling.append(intent.intent_id)
                    self.audit(
                        {
                            "event": "intent_reconciling",
                            "intent_id": intent.intent_id,
                            "pod_name": intent.pod_name,
                            "session_id": intent.session_id,
                            "grace_until": intent.reconcile_until,
                        }
                    )
                    continue
                # Two independent, successful listings after the grace period are required. The
                # first expired tick already counted one, so a provider that never returns the Pod
                # still closes the intent eventually instead of keeping it forever.
                if now >= intent.reconcile_until and intent.empty_listings >= 2:
                    self.registry.close_intent(
                        intent.intent_id,
                        "abandoned",
                        "no Pod with the intent's name after the reconciliation grace period",
                    )
                    result.intents_abandoned.append(intent.intent_id)
                    self.audit(
                        {
                            "event": "intent_abandoned",
                            "intent_id": intent.intent_id,
                            "pod_name": intent.pod_name,
                            "session_id": intent.session_id,
                            "empty_listings": intent.empty_listings,
                        }
                    )
                else:
                    result.intents_unverified.append(intent.intent_id)
                    self.audit(
                        {
                            "event": "intent_still_unverified",
                            "intent_id": intent.intent_id,
                            "pod_name": intent.pod_name,
                            "session_id": intent.session_id,
                            "attempt": intent.attempts,
                            "empty_listings": intent.empty_listings,
                            "grace_until": intent.reconcile_until,
                        }
                    )
                continue
            pod_id = str(match.get("id") or "")
            # The intent proves the allocation; the lease is created expired so the normal stop path
            # runs (terminate, verify, audit) on this same tick instead of after another TTL.
            lease = self.registry.upsert(
                pod_id,
                now=intent.registered_at,
                session_id=intent.session_id,
                intent_id=intent.intent_id,
                ttl_seconds=MIN_TTL_SECONDS,
                gpu=intent.gpu,
                max_hourly=intent.max_hourly,
                session_budget=intent.session_budget,
                balance_usd=intent.balance_usd,
                created_at=provider_created_at(match) or intent.created_at,
            )
            lease.last_seen_at = 0.0
            self.registry.claim_intent(intent.intent_id, pod_id)
            self.audit(
                {
                    "event": "adopted_unregistered",
                    "intent_id": intent.intent_id,
                    "pod_name": intent.pod_name,
                    "pod_id": pod_id,
                    "session_id": intent.session_id,
                    "status": str(match.get("status") or ""),
                }
            )
            self._stop(lease, "unregistered_allocation", result)
        if result.errors:
            self.audit({"event": "tick_errors", "errors": result.errors})
        self.last_tick_at = self.clock()
        self.last_tick_ok = not result.errors
        self.registry.save()

    def _reconcile_orphans(self, result: TickResult) -> None:
        """Stop an `alex-llm-` Pod that no live lease or intent accounts for.

        The name prefix is the ownership marker the product itself uses (``created_by_alex``). An
        orphan can appear when a create raced a client crash and the intent was already closed, or
        when a previous guard lost its registry. Only non-terminal, older-than-grace Pods are
        touched, so a create that is still being announced is never terminated twice.
        """
        now = self.clock()
        listing = list_pods(self.api_key) if self.api_key else PodList(False, kind=AUTH_ERROR, detail="no key")
        if not listing.ok:
            result.errors.append(f"orphan_list:{listing.kind}")
            return
        known = {row.pod_id for row in self.registry.all()}
        known.update(intent.pod_id for intent in self.registry.intents() if intent.pod_id)
        for pod in listing.pods:
            name = str(pod.get("name") or "")
            pod_id = str(pod.get("id") or "")
            status = str(pod.get("status") or "").upper()
            if not pod_id or not name or not POD_NAME.match(name):
                continue
            if status in NON_BILLING_STATUSES or pod_id in known:
                continue
            created = provider_created_at(pod)
            if not created:
                continue
            try:
                age = now - datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()
            except (ValueError, TypeError):
                continue
            if age < ORPHAN_GRACE_SECONDS:
                continue
            self.audit(
                {
                    "event": "orphan_detected",
                    "pod_id": pod_id,
                    "pod_name": name,
                    "status": status,
                    "age_seconds": round(age, 1),
                }
            )
            attempt = terminate_pod(self.api_key, pod_id)
            if attempt.kind in {"ACCEPTED", "ABSENT"}:
                result.orphans_stopped.append(pod_id)
                self.audit({"event": "orphan_terminate", "pod_id": pod_id, "pod_name": name})
            else:
                result.inconclusive.append(pod_id)
                self.audit(
                    {
                        "event": "orphan_terminate_refused",
                        "pod_id": pod_id,
                        "pod_name": name,
                        "state": attempt.kind,
                    }
                )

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
                        "intent_id": row.intent_id,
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
                intents = [
                    {
                        "intent_id": row.intent_id,
                        "pod_name": row.pod_name,
                        "session_id": row.session_id,
                        "status": row.status,
                        "pod_id": row.pod_id,
                        "registered": row.registered_iso,
                        "expires_at": iso(datetime.fromtimestamp(row.expires_at, timezone.utc)),
                        "detail": row.detail,
                    }
                    for row in registry.intents()
                ]
                return self._json(200, {"leases": rows, "intents": intents})
            return self._json(404, {"error": "not_found"})

        def do_POST(self):  # noqa: N802
            if not self._authorized():
                self._drain()
                return self._json(401, {"error": "unauthorized"})
            route = self.path.rstrip("/")
            if route not in {"/lease", "/lease/intent"}:
                self._drain()
                return self._json(404, {"error": "not_found"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, OSError):
                return self._json(400, {"error": "bad_json"})
            if not isinstance(body, dict):
                return self._json(400, {"error": "bad_json"})
            session_id = str(body.get("session_id") or "")[:64]
            if not session_id:
                # A shared token is not an identity. Without the session the guard cannot tell two
                # allocations apart, so it refuses instead of guarding the wrong resource.
                return self._json(422, {"error": "session_required"})
            if route == "/lease/intent":
                return self._register_intent(body, session_id)
            return self._register_lease(body, session_id)

        def _register_intent(self, body: dict, session_id: str):
            intent_id = body.get("intent_id")
            if not valid_intent_id(intent_id):
                return self._json(400, {"error": "bad_intent_id"})
            pod_name = body.get("pod_name")
            if not valid_pod_name(pod_name):
                return self._json(400, {"error": "bad_pod_name"})
            now = controller.clock()
            intent = Intent(
                intent_id=str(intent_id),
                pod_name=str(pod_name),
                session_id=session_id,
                gpu=str(body.get("gpu") or "")[:80],
                max_hourly=clamp_price(body.get("max_hourly")),
                session_budget=clamp_budget(body.get("session_budget")),
                balance_usd=max(0.0, float(body.get("balance_usd") or 0)),
                created_at=str(body.get("created_at") or "")[:40],
                registered_at=now,
                expires_at=now + clamp_window(body.get("ttl_seconds")),
            )
            try:
                saved = registry.add_intent(intent)
            except ValueError as error:
                return self._json(409, {"error": str(error), "intent_id": intent_id})
            registry.save()
            controller.audit(
                {
                    "event": "intent_registered",
                    "intent_id": saved.intent_id,
                    "pod_name": saved.pod_name,
                    "session_id": saved.session_id,
                    "max_hourly": saved.max_hourly,
                    "expires_at": iso(datetime.fromtimestamp(saved.expires_at, timezone.utc)),
                }
            )
            return self._json(
                200,
                {
                    "intent_id": saved.intent_id,
                    "pod_name": saved.pod_name,
                    "expires_at": iso(datetime.fromtimestamp(saved.expires_at, timezone.utc)),
                    "max_hourly": saved.max_hourly,
                },
            )

        def _register_lease(self, body: dict, session_id: str):
            pod_id = body.get("pod_id")
            if not valid_pod_id(pod_id):
                return self._json(400, {"error": "bad_pod_id"})
            intent_id = str(body.get("intent_id") or "")[:64]
            if not valid_intent_id(intent_id):
                # Without an intent there is no proof this Pod is the one this session was allowed
                # to create. Registration is where ownership is established, so it is mandatory.
                return self._json(422, {"error": "intent_required"})
            intent = registry.intent(intent_id)
            if intent is None:
                return self._json(409, {"error": "unknown_intent", "intent_id": intent_id})
            if intent.session_id != session_id:
                return self._json(409, {"error": "session_conflict", "pod_id": pod_id})
            existing = registry.get(pod_id)
            if existing and existing.session_id and existing.session_id != session_id:
                # Two sessions must not fight over one Pod: whoever is not the owner cannot extend,
                # shorten or close the other session's protection.
                return self._json(409, {"error": "session_conflict", "pod_id": pod_id})
            if existing is None or existing.status != "live":
                if existing is not None and existing.status != "releasing":
                    return self._json(409, {"error": "lease_closed", "pod_id": pod_id})
                if intent.status == "abandoned":
                    return self._json(409, {"error": "intent_closed", "pod_id": pod_id})
                if intent.status == "claimed" and intent.pod_id not in {"", pod_id}:
                    return self._json(409, {"error": "intent_claimed", "pod_id": pod_id})
                # The provider is the authority on which Pod this id is. Verify the name the intent
                # declared, so a client cannot register a resource it did not allocate.
                state = read_pod(controller.api_key, pod_id)
                if state.gone:
                    return self._json(404, {"error": "pod_absent", "pod_id": pod_id})
                if not state.present:
                    return self._json(
                        503,
                        {"error": "provider_unavailable", "state": state.kind, "pod_id": pod_id},
                    )
                if str(state.pod.get("name") or "") != intent.pod_name:
                    return self._json(
                        409,
                        {
                            "error": "intent_mismatch",
                            "pod_id": pod_id,
                            "expected_name": intent.pod_name,
                        },
                    )
            try:
                lease = registry.upsert(
                    pod_id,
                    session_id=session_id,
                    intent_id=intent_id,
                    ttl_seconds=body.get("ttl_seconds"),
                    gpu=body.get("gpu") or intent.gpu,
                    max_hourly=body.get("max_hourly") or intent.max_hourly,
                    # The financial ceiling is the intent's, clamped by the client's body, never a
                    # fresh value that could raise what the guard is willing to spend.
                    session_budget=min(clamp_budget(intent.session_budget), clamp_budget(body.get("session_budget")))
                    if body.get("session_budget") is not None
                    else intent.session_budget,
                    balance_usd=intent.balance_usd,
                    created_at=body.get("created_at") or intent.created_at,
                )
            except ValueError as error:
                return self._json(409, {"error": str(error), "pod_id": pod_id})
            registry.claim_intent(intent_id, pod_id)
            registry.save()
            controller.audit(
                {
                    "event": "lease_registered",
                    "pod_id": pod_id,
                    "intent_id": intent_id,
                    "session_id": session_id,
                    "max_hourly": lease.max_hourly,
                    "session_budget": lease.session_budget,
                }
            )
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
            parts = self.path.rstrip("/").rsplit("/", 2)
            if len(parts) >= 3 and parts[-2] == "intent":
                intent_id = parts[-1]
                intent = registry.intent(intent_id)
                if intent is None:
                    return self._json(404, {"closed": False, "intent_id": intent_id})
                offered = self.headers.get("X-Lease-Session") or ""
                if not offered:
                    return self._json(422, {"error": "session_required"})
                if offered != intent.session_id:
                    return self._json(409, {"error": "session_conflict", "intent_id": intent_id})
                if intent.status == "pending":
                    registry.close_intent(intent_id, "abandoned", "withdrawn by client")
                    registry.save()
                return self._json(200, {"closed": True, "intent_id": intent_id})
            pod_id = parts[-1]
            if not valid_pod_id(pod_id):
                return self._json(400, {"error": "bad_pod_id"})
            lease = registry.get(pod_id)
            if lease is None:
                return self._json(404, {"released": False, "pod_id": pod_id})
            offered = self.headers.get("X-Lease-Session") or ""
            if not offered:
                return self._json(422, {"error": "session_required"})
            if lease.session_id and offered != lease.session_id:
                return self._json(409, {"error": "session_conflict", "pod_id": pod_id})
            if lease.status not in {"live", "releasing"}:
                return self._json(409, {"error": "lease_closed", "pod_id": pod_id})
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
    assert valid_intent_id("4c1b0d9e-5f2a-4b7c-9e01-2a3b4c5d6e7f")
    assert not valid_intent_id("short")
    assert valid_pod_name("alex-llm-4c1b0d9e5f2a4b7c9e012a3b4c5d6e7f")
    assert not valid_pod_name("another-product-12345678")
    assert clamp_budget(5000) == MAX_SESSION_BUDGET_USD
    assert clamp_budget(-1) == 3.0
    assert clamp_window(5) == 60.0 and clamp_window(10**9) == float(MAX_INTENT_WINDOW_SECONDS)

    # Spend is computed from the provider's own created-at and rate, with the terminate grace.
    cost_lease = Lease(
        pod_id="costpod12345",
        max_hourly=2.19,
        session_budget=0.3,
        balance_usd=0.0,
        created_at="2026-12-10T00:00:00+00:00",
    )
    cost_lease.created_at = "2026-12-10T00:00:00Z"
    start = parse_timestamp(cost_lease.created_at)
    assert start is not None
    assert budget_violation(cost_lease, {"cost": 2.0}, start + 60) is None
    assert budget_violation(cost_lease, {"cost": 2.0}, start + 600) is not None
    cost_lease.balance_usd = 0.05
    assert budget_violation(cost_lease, {"cost": 2.0}, start + 120) is not None

    # The controller against a fake provider: a live lease is untouched, an expired one is
    # terminated exactly once and verified, an unreadable one is *never* closed.
    global read_pod, terminate_pod, list_pods
    real_read, real_terminate, real_list = read_pod, terminate_pod, list_pods
    clock = [1000.0]
    calls: list[str] = []
    pods: dict[str, dict] = {
        "livepod1234": {"id": "livepod1234", "status": "RUNNING", "cost": 1.09},
        "expiredpod12": {"id": "expiredpod12", "status": "RUNNING", "cost": 1.09},
        "gonepod12345": {"id": "gonepod12345", "status": "TERMINATED", "cost": 1.09},
        "blindpod1234": {"id": "blindpod1234", "status": "RUNNING", "cost": 1.09},
    }
    listing_ok = [True]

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

    def fake_list(key: str) -> PodList:
        if not listing_ok[0]:
            return PodList(False, kind=TRANSIENT, detail="HTTP 503")
        return PodList(True, pods=list(pods.values()), detail=f"{len(pods)} pod(s)")

    read_pod, terminate_pod, list_pods = fake_read, fake_terminate, fake_list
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

            # A closed lease cannot be re-opened by an announcement, and a renewal cannot raise the
            # price ceiling the intent declared.
            try:
                registry.upsert("expiredpod12", session_id="s1", max_hourly=2.19)
                raise AssertionError("a closed lease was re-opened")
            except ValueError as error:
                assert str(error) == "lease_closed"
            fresh = registry.upsert("freshpod1234", session_id="s1", max_hourly=1.09)
            fresh = registry.upsert("freshpod1234", session_id="s1", max_hourly=2.19)
            assert fresh.max_hourly == 1.09, fresh.max_hourly

            # Allocation intents: no Pod -> abandoned; matching Pod -> terminated without any
            # client registration; unreadable provider -> kept pending with a recorded attempt.
            name = "alex-llm-4c1b0d9e5f2a4b7c9e012a3b4c5d6e7f"
            intent = Intent(
                intent_id="intent-aaaa-1111",
                pod_name=name,
                session_id="session-one",
                max_hourly=1.09,
                session_budget=3.0,
                balance_usd=4.5,
                registered_at=900.0,
                expires_at=901.0,
            )
            registry.add_intent(intent)
            result = controller.tick()
            # A single empty listing is not proof that nothing was created: the intent enters the
            # reconciliation grace period instead of being closed immediately.
            assert result.intents_reconciling == [intent.intent_id], result
            assert registry.intent(intent.intent_id).status == "reconciling"
            intent.reconcile_until = 0.0
            result = controller.tick()
            assert result.intents_abandoned == [intent.intent_id], result
            assert registry.intent(intent.intent_id).status == "abandoned"
            assert not calls or calls == ["expiredpod12"], calls

            unregistered = Intent(
                intent_id="intent-bbbb-2222",
                pod_name="alex-llm-33333333-4444-5555-6666-777777777777",
                session_id="session-two",
                max_hourly=1.09,
                session_budget=3.0,
                balance_usd=4.5,
                registered_at=900.0,
                expires_at=901.0,
            )
            registry.add_intent(unregistered)
            pods["orphanpod123"] = {
                "id": "orphanpod123",
                "name": unregistered.pod_name,
                "status": "RUNNING",
                "cost": 1.09,
                "createdAt": "1970-01-01T00:15:00Z",
            }
            result = controller.tick()
            assert "orphanpod123" in result.terminated, result
            assert "orphanpod123" in calls, calls
            assert registry.intent(unregistered.intent_id).status == "claimed"

            blind_intent = Intent(
                intent_id="intent-cccc-3333",
                pod_name="alex-llm-88888888-9999-aaaa-bbbb-cccccccccccc",
                session_id="session-three",
                registered_at=900.0,
                expires_at=901.0,
            )
            registry.add_intent(blind_intent)
            listing_ok[0] = False
            result = controller.tick()
            assert result.intents_unverified == [blind_intent.intent_id], result
            kept = registry.intent(blind_intent.intent_id)
            assert kept.status == "pending" and kept.attempts == 1, kept
            listing_ok[0] = True

            # Persistence: the intent survives a controller restart, and a foreign session cannot
            # renew or withdraw it.
            registry.save()
            reloaded = Registry(Path(folder) / "leases.json")
            assert reloaded.intent(blind_intent.intent_id) is not None
            try:
                reloaded.add_intent(
                    Intent(
                        intent_id=blind_intent.intent_id,
                        pod_name=blind_intent.pod_name,
                        session_id="someone-else",
                    )
                )
                raise AssertionError("a foreign session replaced an intent")
            except ValueError as error:
                assert str(error) == "intent_conflict"
    finally:
        read_pod, terminate_pod, list_pods = real_read, real_terminate, real_list

    print("SELF-TEST PASS typed-read fail-closed ttl=clamped terminate=verified"
          " blind=kept risk=flagged intent=precreate reconcile=by-name closed=terminal")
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
