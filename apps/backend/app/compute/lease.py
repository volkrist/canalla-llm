"""Client side of the in-Pod lease: keep a managed Pod alive only while this session is alive.

The timeout is enforced *inside* the Pod (`remote_runtime.py`). This module only refreshes it. When
the backend process is suspended (Windows sleep), killed, or loses its network, the refreshes stop
and the Pod exits on its own — no local process is needed to terminate it.

The heartbeat is authenticated with a per-session token derived from a deployment secret and the
session's Pod name. A Pod id is public routing information, not an authorization: knowing it must
never be enough to extend billing.
"""

from __future__ import annotations

import hashlib
import hmac
import threading
import urllib.error
import urllib.request

HEARTBEAT_INTERVAL_SECONDS = 30.0
MAX_CONSECUTIVE_FAILURES = 10
LIVE_STATUSES = frozenset({"RUNNING", "STARTING", "PROVISIONING"})
AUTH_REJECTED = frozenset({401, 403})
# The proxy answers 404 once the Pod is gone. Continuing to knock is a keeper outliving its
# session, which is exactly the loop the session-events log showed after a stop.
GONE = frozenset({404, 410})

_lock = threading.Lock()
# url -> (stop event, worker thread, token)
_workers: dict[str, tuple[threading.Event, threading.Thread, str]] = {}


def session_token(secret: str, pod_name: str) -> str:
    """The per-session lease token, recomputable after a backend restart.

    It is an HMAC, not the secret itself, so the value written into the Pod's environment cannot be
    replayed to derive the deployment secret. The Pod name is unique per compute session, so one
    session's token is useless for another session's Pod.
    """
    if not secret or not pod_name:
        return ""
    return hmac.new(
        secret.encode("utf-8"),
        ("canalla-lease-v1:" + pod_name).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def heartbeat_url(pod_id: str, port: int) -> str:
    return f"https://{pod_id}-{port}.proxy.runpod.net/heartbeat"


def _beat(url: str, token: str, stop: threading.Event) -> None:
    failures = 0
    while not stop.is_set() and failures < MAX_CONSECUTIVE_FAILURES:
        try:
            request = urllib.request.Request(
                url,
                data=b"",
                method="POST",
                headers={
                    "Authorization": f"Bearer {token}",
                    "User-Agent": "canalla-llm-lease/2",
                },
            )
            with urllib.request.urlopen(request, timeout=10) as response:
                if response.status == 200:
                    failures = 0
                else:
                    failures += 1
        except urllib.error.HTTPError as error:
            # A rejected token will never become valid by retrying. A 404/410 means the Pod is gone:
            # there is nothing left to keep alive, so the keeper ends with it instead of repeating a
            # pointless request until the failure ceiling.
            if error.code in AUTH_REJECTED or error.code in GONE:
                break
            failures += 1
        except (urllib.error.URLError, OSError, TimeoutError):
            failures += 1
        stop.wait(HEARTBEAT_INTERVAL_SECONDS)
    with _lock:
        current = _workers.get(url)
        if current and current[0] is stop:
            _workers.pop(url, None)


def ensure_heartbeat(pod_id: str, port: int, token: str) -> bool:
    """Start one refresher per Pod. Returns True when this call started it.

    An empty token is refused: the Pod endpoint is authenticated and an unauthenticated refresh
    must never be attempted.
    """
    if not pod_id or not token:
        return False
    url = heartbeat_url(pod_id, port)
    with _lock:
        existing = _workers.get(url)
        if existing and existing[1].is_alive() and hmac.compare_digest(existing[2], token):
            return False
        if existing:
            existing[0].set()
        stop = threading.Event()
        worker = threading.Thread(
            target=_beat, args=(url, token, stop), daemon=True, name="alex-lease"
        )
        _workers[url] = (stop, worker, token)
        worker.start()
        return True


def stop_heartbeat(pod_id: str, port: int) -> None:
    url = heartbeat_url(pod_id, port)
    with _lock:
        entry = _workers.pop(url, None)
    if entry:
        entry[0].set()


def active_heartbeats() -> list[str]:
    with _lock:
        return sorted(url for url, (_stop, thread, _token) in _workers.items() if thread.is_alive())


def stop_all() -> list[str]:
    """Stop every keeper. Used when no managed session is active any more."""
    with _lock:
        entries = list(_workers.items())
        _workers.clear()
    for _url, (stop, _thread, _token) in entries:
        stop.set()
    return [_url for _url, _entry in entries]


def remaining_seconds(last_seen: float, now: float, timeout: float) -> float:
    """Pure lease arithmetic, shared with the in-Pod check and its tests."""
    return timeout - (now - last_seen)


def expired(last_seen: float, now: float, timeout: float) -> bool:
    return remaining_seconds(last_seen, now, timeout) < 0
