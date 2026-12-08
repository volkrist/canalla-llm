"""Client side of the in-Pod lease: keep a managed Pod alive only while this session is alive.

The timeout is enforced *inside* the Pod (`remote_runtime.py`). This module only refreshes it. When
the backend process is suspended (Windows sleep), killed, or loses its network, the refreshes stop
and the Pod exits on its own — no local process is needed to terminate it.
"""

from __future__ import annotations

import threading
import time
import urllib.error
import urllib.request

HEARTBEAT_INTERVAL_SECONDS = 30.0
MAX_CONSECUTIVE_FAILURES = 10
LIVE_STATUSES = frozenset({"RUNNING", "STARTING", "PROVISIONING"})

_lock = threading.Lock()
_workers: dict[str, tuple[threading.Event, threading.Thread]] = {}


def heartbeat_url(pod_id: str, port: int) -> str:
    return f"https://{pod_id}-{port}.proxy.runpod.net/heartbeat"


def _beat(url: str, stop: threading.Event) -> None:
    failures = 0
    while not stop.is_set() and failures < MAX_CONSECUTIVE_FAILURES:
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "canalla-llm-lease/1"})
            with urllib.request.urlopen(request, timeout=10) as response:
                if response.status == 200:
                    failures = 0
                else:
                    failures += 1
        except (urllib.error.URLError, OSError, TimeoutError):
            failures += 1
        stop.wait(HEARTBEAT_INTERVAL_SECONDS)
    with _lock:
        _workers.pop(url, None)


def ensure_heartbeat(pod_id: str, port: int) -> bool:
    """Start one refresher per Pod. Returns True when this call started it."""
    if not pod_id:
        return False
    url = heartbeat_url(pod_id, port)
    with _lock:
        existing = _workers.get(url)
        if existing and existing[1].is_alive():
            return False
        stop = threading.Event()
        worker = threading.Thread(target=_beat, args=(url, stop), daemon=True, name="alex-lease")
        _workers[url] = (stop, worker)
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
        return sorted(url for url, (_stop, thread) in _workers.items() if thread.is_alive())


def remaining_seconds(last_seen: float, now: float, timeout: float) -> float:
    """Pure lease arithmetic, shared with the in-Pod check and its tests."""
    return timeout - (now - last_seen)


def expired(last_seen: float, now: float, timeout: float) -> bool:
    return remaining_seconds(last_seen, now, timeout) < 0
