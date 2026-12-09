"""Client side of the independent lease controller (A26).

The in-Pod lease stops the *model*; it cannot stop the *billing*. This module announces the one Pod
a direct-mode session created to a controller that runs on infrastructure which outlives this
computer, and refreshes that announcement while the session is alive. When the refreshes stop the
controller terminates the Pod and verifies it through the provider.

Design rules:

* Best effort, never a blocker. A compute operation must not fail because the guard rail is down —
  the call is bounded, and every failure is recorded for diagnosis rather than raised.
* The token is a guard-rail credential, not an account credential: it can register a lease and
  read leases, nothing else. It is never sent to the provider and never logged.
* Nothing happens when the controller is not configured; the feature is opt-in per deployment.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

TIMEOUT_SECONDS = 5.0
TOKEN_REJECTED = frozenset({401, 403})

_lock = threading.Lock()
# pod_id -> last announcement (monotonic seconds) so a 15 s tick does not spend a POST per tick
_last_announce: dict[str, float] = {}
_MIN_INTERVAL_SECONDS = 10.0


def configured(settings) -> bool:
    return bool(
        getattr(settings, "lease_controller_url", "") and getattr(settings, "lease_controller_token", "")
    )


def _call(url: str, token: str, *, method: str, payload: dict | None = None) -> tuple[int, str]:
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": "canalla-llm/lease-client",
    }
    if body:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, response.read(2000).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, (error.read(500) or b"").decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        return 0, f"{type(error).__name__}: {error}"


def announce(
    settings,
    pod_id: str,
    *,
    session_id: str = "",
    gpu: str = "",
    max_hourly: float = 0.0,
    created_at: str = "",
    force: bool = False,
    now: float | None = None,
) -> bool:
    """Register or refresh the lease. Returns True when the controller acknowledged it.

    Rate limited to one POST per ``_MIN_INTERVAL_SECONDS`` per Pod, because this is called from the
    compute tick.
    """
    if not configured(settings) or not pod_id:
        return False
    import time

    moment = time.monotonic() if now is None else now
    with _lock:
        previous = _last_announce.get(pod_id)
        if not force and previous is not None and moment - previous < _MIN_INTERVAL_SECONDS:
            return True
        _last_announce[pod_id] = moment
    base = str(settings.lease_controller_url).rstrip("/")
    status, _body = _call(
        base + "/lease",
        str(settings.lease_controller_token),
        method="POST",
        payload={
            "pod_id": pod_id,
            "session_id": session_id,
            "ttl_seconds": int(getattr(settings, "lease_controller_ttl_seconds", 300) or 300),
            "gpu": gpu,
            "max_hourly": float(max_hourly or 0),
            "created_at": created_at,
        },
    )
    if status in TOKEN_REJECTED:
        # A rejected token never becomes valid by retrying, and hammering a guard rail is worse
        # than running without it. Forget the Pod so the next legitimate tick does not spin.
        with _lock:
            _last_announce.pop(pod_id, None)
        return False
    return status == 200


def release(settings, pod_id: str) -> bool:
    """The session stopped the Pod itself; close the lease without a terminate."""
    if not configured(settings) or not pod_id:
        return False
    with _lock:
        _last_announce.pop(pod_id, None)
    base = str(settings.lease_controller_url).rstrip("/")
    status, _body = _call(f"{base}/lease/{pod_id}", str(settings.lease_controller_token), method="DELETE")
    return status == 200


def forget(pod_id: str) -> None:
    """Drop local rate-limit state (tests and a session that changed Pod id)."""
    with _lock:
        _last_announce.pop(pod_id, None)
