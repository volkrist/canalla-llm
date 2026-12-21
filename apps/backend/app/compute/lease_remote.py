"""Client side of the independent lease controller (A26).

The in-Pod lease stops the *model*; it cannot stop the *billing*. This module announces the one Pod
a direct-mode session created to a controller that runs on infrastructure which outlives this
computer, and refreshes that announcement while the session is alive.

The money rule, on this side too
--------------------------------
A guard that is not actually working must not be mistaken for a guard that is. Two things follow:

* **Registering is a precondition, not a courtesy.** Before a paid Pod is created the product asks
  the controller whether *it* is ready — a real provider call, a live tick and a writable registry —
  and refuses to rent when the answer is no (``ready()`` below, used by ``ComputeController``).
* **A suppressed request is not a heartbeat.** The rate limiter records the attempt separately from
  the last *confirmed* renewal, so a caller can always see when the guard last really answered, and
  a failed refresh inside the suppression window can never be reported as success.

Nothing here is allowed to lie in the safe direction.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

TIMEOUT_SECONDS = 5.0
TOKEN_REJECTED = frozenset({401, 403})
MIN_INTERVAL_SECONDS = 10.0

_lock = threading.Lock()


@dataclass
class _Track:
    last_attempt: float = 0.0
    last_confirmed: float = 0.0
    last_status: int = 0
    failures: int = 0


_tracks: dict[str, _Track] = {}


def configured(settings) -> bool:
    return bool(
        getattr(settings, "lease_controller_url", "") and getattr(settings, "lease_controller_token", "")
    )


def required(settings) -> bool:
    """Whether a paid Pod may not exist without a working guard.

    Default is ``True``: the owner's directive is fail-closed for paid compute. A developer who is
    deliberately running without the guard has to say so in configuration, so the choice is visible
    in the environment rather than implied by a missing URL.
    """
    return bool(getattr(settings, "lease_guard_required", True))


def _url(settings) -> str:
    """The controller origin, without the route.

    The configured value is the *route* the public endpoint uses
    (``https://gateway.12testers.store/lease``), and every call appends its own path. Appending
    ``/lease`` to that produced ``/lease/lease``: the readiness probe (``/ready``) worked while
    registration answered 404, and a real Pod was created and then terminated 40 seconds later by
    the fail-closed path. One normalisation, used by every call.
    """
    url = str(getattr(settings, "lease_controller_url", "") or "").rstrip("/")
    for suffix in ("/lease", "/leases"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
            break
    return url


def _call(
    url: str, token: str, *, method: str, payload: dict | None = None, extra_headers: dict | None = None
) -> tuple[int, str]:
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "canalla-llm/lease-client"}
    if body:
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, response.read(4000).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, (error.read(800) or b"").decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        return 0, f"{type(error).__name__}: {error}"


def ready(settings, *, timeout: float = TIMEOUT_SECONDS) -> tuple[bool, dict]:
    """Ask the controller whether the guard can actually act. Never a plain liveness check.

    Returns ``(ok, detail)``. ``ok`` is True only when the controller reports a live tick, a
    provider it can reach with its own credential, and an intact registry.
    """
    if not configured(settings):
        return False, {"reason": "lease_controller_not_configured"}
    base = _url(settings)
    status, body = _call(base + "/lease/ready", str(settings.lease_controller_token), method="GET")
    try:
        detail = json.loads(body) if body else {}
    except ValueError:
        detail = {"raw": body[:300]}
    if status == 200 and isinstance(detail, dict) and detail.get("ready") is True:
        return True, detail
    if status in TOKEN_REJECTED:
        return False, {"reason": "lease_controller_rejected_token", **detail}
    return False, {"reason": f"lease_controller_not_ready HTTP {status}", **detail}


def announce(
    settings,
    pod_id: str,
    *,
    session_id: str = "",
    intent_id: str = "",
    gpu: str = "",
    max_hourly: float = 0.0,
    created_at: str = "",
    force: bool = False,
) -> dict:
    """Register or refresh the lease.

    Returns ``{"confirmed": bool, "suppressed": bool, "status": int, "last_confirmed": float}``.
    ``confirmed`` means *this* call, or the attempt it was suppressed by, was acknowledged. A call
    suppressed by the rate limiter inherits the last **confirmed** state and never invents one.
    ``conflict`` marks a 409: the Pod belongs to another session, so this client must not stop it.
    """
    if not configured(settings) or not pod_id:
        return {"confirmed": False, "suppressed": False, "status": 0, "reason": "not_configured"}
    if not session_id:
        # The controller refuses a lease without a session identity, and so does this client: an
        # anonymous renewal is exactly the request that could extend someone else's allocation.
        return {"confirmed": False, "suppressed": False, "status": 0, "reason": "session_required"}
    moment = time.monotonic()
    with _lock:
        track = _tracks.get(pod_id) or _Track()
        _tracks[pod_id] = track
        since_attempt = moment - track.last_attempt if track.last_attempt else 1e9
        if not force and since_attempt < MIN_INTERVAL_SECONDS:
            confirmed = bool(track.last_confirmed) and track.last_status == 200
            return {
                "confirmed": confirmed,
                "suppressed": True,
                "status": track.last_status,
                "last_confirmed": track.last_confirmed,
                "conflict": track.last_status == 409,
            }
        track.last_attempt = moment
    base = _url(settings)
    status, _body = _call(
        base + "/lease",
        str(settings.lease_controller_token),
        method="POST",
        payload={
            "pod_id": pod_id,
            "session_id": session_id,
            "intent_id": intent_id,
            "ttl_seconds": int(getattr(settings, "lease_controller_ttl_seconds", 300) or 300),
            "gpu": gpu,
            "max_hourly": float(max_hourly or 0),
            "created_at": created_at,
        },
    )
    with _lock:
        track = _tracks.get(pod_id) or _Track()
        _tracks[pod_id] = track
        track.last_status = status
        if status == 200:
            track.last_confirmed = moment
            track.failures = 0
        else:
            track.failures += 1
        confirmed = status == 200
        last_confirmed = track.last_confirmed
    return {
        "confirmed": confirmed,
        "suppressed": False,
        "status": status,
        "last_confirmed": last_confirmed,
        "failures": track.failures,
        "conflict": status == 409,
    }


def intent(
    settings,
    pod_name: str,
    *,
    intent_id: str,
    session_id: str,
    gpu: str = "",
    max_hourly: float = 0.0,
    session_budget: float = 0.0,
    balance_usd: float = 0.0,
    created_at: str = "",
) -> tuple[bool, dict]:
    """Register the intention to create this exact Pod *before* the provider call.

    The guard watches the declared name for the whole (bounded) window: a create whose answer was
    lost, or whose client died before it could register the Pod, is still found and stopped. A
    refusal here means **do not create** — the caller must not fall through to the provider.
    """
    if not configured(settings):
        return False, {"reason": "lease_controller_not_configured"}
    if not pod_name or not intent_id or not session_id:
        return False, {"reason": "intent_identity_missing"}
    base = _url(settings)
    status, body = _call(
        base + "/lease/intent",
        str(settings.lease_controller_token),
        method="POST",
        payload={
            "intent_id": intent_id,
            "pod_name": pod_name,
            "session_id": session_id,
            "gpu": gpu,
            "max_hourly": float(max_hourly or 0),
            "session_budget": float(session_budget or 0),
            "balance_usd": float(balance_usd or 0),
            "created_at": created_at,
            "ttl_seconds": min(
                float(getattr(settings, "lease_controller_ttl_seconds", 300) or 300), 600.0
            ),
        },
    )
    try:
        detail = json.loads(body) if body else {}
    except ValueError:
        detail = {"raw": body[:300]}
    if status == 200 and isinstance(detail, dict):
        return True, detail
    if status in TOKEN_REJECTED:
        return False, {"reason": "lease_controller_rejected_token", **detail}
    return False, {"reason": f"lease_intent_refused HTTP {status}", **detail}


def withdraw_intent(settings, intent_id: str, *, session_id: str) -> bool:
    """Tell the guard that the walk ended without a Pod, so it need not wait out the window."""
    if not configured(settings) or not intent_id or not session_id:
        return False
    status, _body = _call(
        f"{_url(settings)}/lease/intent/{intent_id}",
        str(settings.lease_controller_token),
        method="DELETE",
        extra_headers={"X-Lease-Session": session_id},
    )
    return status == 200


def release(settings, pod_id: str, *, session_id: str = "") -> bool:
    """Tell the guard the session is over. The guard verifies before it closes the lease."""
    if not configured(settings) or not pod_id:
        return False
    base = _url(settings)
    status, _body = _call(
        f"{base}/lease/{pod_id}",
        str(settings.lease_controller_token),
        method="DELETE",
        extra_headers={"X-Lease-Session": session_id} if session_id else None,
    )
    with _lock:
        _tracks.pop(pod_id, None)
    # 202 means "release requested, verifying" — the honest answer is not "closed".
    return status in {200, 202}


def last_confirmed(pod_id: str) -> float:
    with _lock:
        track = _tracks.get(pod_id)
        return track.last_confirmed if track else 0.0


def compromised(settings, pod_id: str, *, now: float | None = None, fraction: float = 0.6) -> bool:
    """True when the guard has not confirmed this Pod for most of its TTL.

    A momentary failure is tolerated — the controller keeps a live record for the whole TTL. Running
    for most of a TTL with no confirmation is the state that must stop a paid Pod: from that point
    nothing would stop it if this process died.
    """
    if not required(settings):
        return False
    ttl = float(getattr(settings, "lease_controller_ttl_seconds", 300) or 300)
    moment = time.monotonic() if now is None else now
    confirmed = last_confirmed(pod_id)
    if not confirmed:
        return True
    return (moment - confirmed) > ttl * fraction


def forget(pod_id: str) -> None:
    with _lock:
        _tracks.pop(pod_id, None)


def reset() -> None:
    with _lock:
        _tracks.clear()
