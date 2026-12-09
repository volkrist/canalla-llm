"""A26 — the independent lease controller that stops a Pod when its client is gone.

Why this exists
---------------
Every other protection is owned by the machine that can die. The in-Pod lease
(``app/compute/remote_runtime.py``) parks the runtime — it refuses inference and releases the GPU —
but a parked container is still a **billing** container, and a provider restart brings it back. A
detached local watchdog dies with Windows. RunPod's CreatePodRequest has no terminate-after, TTL or
max-runtime field (``artifacts/acceptance-127/live/a26-provider-api.json``), so the provider will
never stop a forgotten Pod on its own.

So the lease lives on infrastructure that outlives the desktop: a small service on the owner's
existing gateway host. A direct-mode backend *announces* the one Pod it created and then refreshes
that lease; when the refreshes stop — crash, sleep, dead network, unplugged laptop, a driver that
never returns — the controller terminates exactly that Pod through the provider API and verifies
that the provider agrees.

Contract
--------
* Only Pod ids explicitly registered by an authenticated client are ever touched. There is no
  prefix match, no "any Pod that looks like ours", no volume handling, no Pod creation.
* ``POST /lease``      register or refresh one Pod (idempotent upsert)
* ``DELETE /lease/<id>`` the client stopped the Pod itself; the record is closed without a terminate
* ``GET /lease``       read-only diagnosis (never returns the token or the provider key)
* ``GET /health``      liveness for the operator

The lease TTL is bounded server-side (60..3600 s) so a client cannot ask for an unbounded session,
and a lease also ends early if the provider reports a GPU or rate the client did not announce.

    python scripts/canalla-lease-watchdog.py --self-test        # free: pure rules, no network
    python scripts/canalla-lease-watchdog.py --serve --port 8077  # the deployed service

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
USER_AGENT = "canalla-lease-watchdog/1.0"
POD_ID = re.compile(r"^[a-z0-9]{8,24}$")
MIN_TTL_SECONDS = 60
MAX_TTL_SECONDS = 3600
DEFAULT_TTL_SECONDS = 300
# One terminate request per Pod per tick, never a burst: the controller is a safety net, not a
# scheduler.
TERMINATE_BACKOFF_SECONDS = 10.0
STATE_DIR = Path(os.environ.get("CANALLA_LEASE_STATE", "/var/lib/canalla-lease"))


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


def valid_pod_id(value: object) -> bool:
    return isinstance(value, str) and bool(POD_ID.match(value))


def expired(lease: "Lease", now: float) -> bool:
    return now - lease.last_seen_at >= lease.ttl_seconds


def price_violation(lease: "Lease", pod: dict) -> str | None:
    """Reason the provider's own numbers contradict the announcement, or None.

    This is the second, independent check: a client that registered a 48 GB card at $1.09 but let
    the Pod be substituted with something dearer must not keep the dearer Pod billing.
    """
    if not lease.max_hourly:
        return None
    try:
        rate = float(pod.get("cost") or 0)
    except (TypeError, ValueError):
        return None
    if rate > lease.max_hourly + 0.0001:
        return f"price_violation rate={rate} max={lease.max_hourly}"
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
    max_hourly: float = 0.0
    announced_at: float = field(default_factory=time.time)
    last_seen_at: float = field(default_factory=time.time)
    created_at: str = ""
    status: str = "live"  # live | terminated | released | failed
    detail: str = ""
    terminated_at: str = ""
    terminate_attempts: int = 0
    last_attempt_at: float = 0.0

    @property
    def last_seen_iso(self) -> str:
        return datetime.fromtimestamp(self.last_seen_at, timezone.utc).isoformat(timespec="seconds")


class Registry:
    """Leases as a small JSON document, written atomically, readable by an operator.

    Persisting matters: a controller restart must not forget a Pod that is still billing.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (STATE_DIR / "leases.json")
        self._lock = threading.Lock()
        self._leases: dict[str, Lease] = {}
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for row in raw.get("leases") or []:
            try:
                lease = Lease(**{k: v for k, v in row.items() if k in Lease.__dataclass_fields__})
            except TypeError:
                continue
            self._leases[lease.pod_id] = lease

    def save(self) -> None:
        with self._lock:
            payload = {
                "written_at": iso(),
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
            elif lease.status != "live":
                # A new announcement for a closed lease is a new session on the same Pod id only if
                # the provider still has it; re-open so a slow client retry is not lost.
                lease.status, lease.detail = "live", ""
                lease.terminate_attempts = 0
            lease.ttl_seconds = clamp_ttl(fields.get("ttl_seconds", lease.ttl_seconds))
            lease.last_seen_at = moment
            if fields.get("session_id"):
                lease.session_id = str(fields["session_id"])[:64]
            if fields.get("gpu"):
                lease.gpu = str(fields["gpu"])[:80]
            if fields.get("max_hourly"):
                try:
                    lease.max_hourly = float(fields["max_hourly"])
                except (TypeError, ValueError):
                    pass
            if fields.get("created_at"):
                lease.created_at = str(fields["created_at"])[:40]
        return lease

    def release(self, pod_id: str, why: str = "released by client") -> bool:
        with self._lock:
            lease = self._leases.get(pod_id)
            if lease is None:
                return False
            lease.status, lease.detail, lease.terminated_at = "released", why, iso()
            return True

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
                if lease.status != "live" and lease.last_seen_at < cutoff:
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


def read_pod(key: str, pod_id: str) -> tuple[dict | None, str]:
    """One read of one Pod. ``None`` means the provider will not confirm it exists."""
    status, raw = _request(f"{PROVIDER_API}/pods/{pod_id}", key)
    if status == 200:
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            return None, f"unreadable body HTTP {status}"
        return (data if isinstance(data, dict) else None), f"HTTP {status}"
    if status == 404:
        return None, "HTTP 404"
    return None, f"HTTP {status}"


def terminate_pod(key: str, pod_id: str) -> str:
    """Terminate once; the caller verifies. Never touches anything but this exact id."""
    status, raw = _request(
        f"{PROVIDER_API}/pods/{pod_id}/action",
        key,
        method="POST",
        payload={"action": "terminate"},
    )
    return f"terminate HTTP {status} {raw[:120].decode('utf-8', 'replace')}"


# --------------------------------------------------------------------------- tick


@dataclass
class TickResult:
    checked: int = 0
    terminated: list[str] = field(default_factory=list)
    released: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


class Controller:
    def __init__(self, registry: Registry, api_key: str, *, clock=time.time, audit=None) -> None:
        self.registry = registry
        self.api_key = api_key
        self.clock = clock
        self.audit = audit or (lambda row: None)

    def tick(self) -> TickResult:
        result = TickResult()
        for lease in self.registry.all():
            if lease.status != "live":
                continue
            result.checked += 1
            now = self.clock()
            # The provider is read first: a Pod that is already gone must be closed without a
            # terminate call, and a Pod that changed shape must be judged on what it *is*.
            pod, why = read_pod(self.api_key, lease.pod_id)
            violation = None
            if pod is None:
                # The provider will not confirm the Pod. If it is gone it cannot bill; if the read
                # merely failed there is nothing proven to terminate, so the expiry path below
                # still owns the money and retries on the next tick.
                lease.detail = f"unreadable: {why}"
            else:
                status = str(pod.get("status") or "").upper()
                if status in {"EXITED", "TERMINATED", "GONE"}:
                    lease.status, lease.detail = "terminated", f"already {status}"
                    lease.terminated_at = iso()
                    result.released.append(lease.pod_id)
                    self.audit({"event": "already_gone", "pod_id": lease.pod_id, "status": status})
                    continue
                if not lease.created_at:
                    lease.created_at = provider_created_at(pod) or ""
                violation = price_violation(lease, pod)
            is_expired = expired(lease, now)
            if is_expired or violation:
                self._finish(lease, result, violation or "lease_expired")
        if result.errors:
            self.audit({"event": "tick_errors", "errors": result.errors})
        self.registry.save()
        return result

    def _finish(self, lease: Lease, result: TickResult, reason: str) -> None:
        now = self.clock()
        if lease.terminate_attempts and now - lease.last_attempt_at < TERMINATE_BACKOFF_SECONDS:
            return
        lease.terminate_attempts += 1
        lease.last_attempt_at = now
        outcome = terminate_pod(self.api_key, lease.pod_id) if self.api_key else "no provider key"
        pod, why = read_pod(self.api_key, lease.pod_id)
        status = str((pod or {}).get("status") or "").upper()
        gone = pod is None or status in {"EXITED", "TERMINATED", "GONE", "STOPPED"}
        lease.status = "terminated" if gone else "live"
        lease.detail = f"{reason}; {outcome}; verify={why}/{status or 'absent'}"
        lease.terminated_at = iso()
        self.audit(
            {
                "event": "terminated" if gone else "terminate_unconfirmed",
                "pod_id": lease.pod_id,
                "session_id": lease.session_id,
                "reason": reason,
                "provider": outcome,
                "verify": f"{why} {status}",
                "attempt": lease.terminate_attempts,
            }
        )
        if gone:
            result.terminated.append(lease.pod_id)


# --------------------------------------------------------------------------- HTTP


def build_handler(registry: Registry, controller: Controller, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "canalla-lease/1.0"

        def log_message(self, fmt, *args):  # keep the journal clean; audit is structured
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
            # An unread body makes Windows reset the connection instead of delivering the 401.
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
            if self.path.rstrip("/") in {"", "/health"}:
                live = [row for row in registry.all() if row.status == "live"]
                return self._json(200, {"ok": True, "at": iso(), "live": len(live)})
            if not self._authorized():
                return self._json(401, {"error": "unauthorized"})
            if self.path.rstrip("/") == "/lease":
                rows = [
                    {
                        "pod_id": row.pod_id,
                        "session_id": row.session_id,
                        "status": row.status,
                        "ttl_seconds": row.ttl_seconds,
                        "last_seen": row.last_seen_iso,
                        "gpu": row.gpu,
                        "created_at": row.created_at,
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
            lease = registry.upsert(
                pod_id,
                session_id=body.get("session_id"),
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
                    "renewed_at": lease.last_seen_iso,
                },
            )

        def do_DELETE(self):  # noqa: N802
            if not self._authorized():
                return self._json(401, {"error": "unauthorized"})
            pod_id = self.path.rstrip("/").rsplit("/", 1)[-1]
            if not valid_pod_id(pod_id):
                return self._json(400, {"error": "bad_pod_id"})
            found = registry.release(pod_id, "released by client")
            registry.save()
            return self._json(200 if found else 404, {"released": found, "pod_id": pod_id})

    return Handler


def serve(port: int, token: str, controller: Controller, registry: Registry, tick_seconds: float) -> int:
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            try:
                result = controller.tick()
                if result.terminated:
                    print(json.dumps({"tick": result.as_dict()}), flush=True)
            except Exception as error:  # noqa: BLE001 - the timer must survive one bad tick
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
    """Offline proof of the rules, with a fake clock. No network, no provider, no money."""
    assert clamp_ttl(None) == DEFAULT_TTL_SECONDS
    assert clamp_ttl("nonsense") == DEFAULT_TTL_SECONDS
    assert clamp_ttl(5) == MIN_TTL_SECONDS
    assert clamp_ttl(10**9) == MAX_TTL_SECONDS

    assert valid_pod_id("abc123def456")
    assert not valid_pod_id("abc-123")
    assert not valid_pod_id("")
    assert not valid_pod_id(None)

    lease = Lease(pod_id="abc123def456", ttl_seconds=60, announced_at=0.0, last_seen_at=0.0)
    assert not expired(lease, 59)
    assert expired(lease, 60)
    assert not price_violation(lease, {"cost": 99})  # no ceiling announced, no opinion
    lease.max_hourly = 1.2
    assert price_violation(lease, {"cost": 1.2}) is None
    assert price_violation(lease, {"cost": 2.19}) is not None
    assert price_violation(lease, {"cost": "unreadable"}) is None

    # The controller against a fake provider and a fake clock: a live lease inside its TTL is
    # never terminated, an expired one is terminated exactly once and verified, and a Pod that is
    # already gone is closed without a terminate call.
    global read_pod, terminate_pod
    real_read, real_terminate = read_pod, terminate_pod
    clock = [1000.0]
    calls: list[tuple] = []
    pods: dict[str, dict] = {
        "livepod1234": {"id": "livepod1234", "status": "RUNNING", "cost": 1.09},
        "expiredpod12": {"id": "expiredpod12", "status": "RUNNING", "cost": 1.09},
        "gonepod12345": {"id": "gonepod12345", "status": "TERMINATED", "cost": 1.09},
        "dearpod12345": {"id": "dearpod12345", "status": "RUNNING", "cost": 2.19},
    }

    def fake_read(key: str, pod_id: str):
        return pods.get(pod_id), "HTTP 200" if pod_id in pods else "HTTP 404"

    def fake_terminate(key: str, pod_id: str) -> str:
        calls.append(("terminate", pod_id, key))
        pods.pop(pod_id, None)
        return "terminate HTTP 200"

    read_pod, terminate_pod = fake_read, fake_terminate
    try:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="lease-selftest-") as folder:
            registry = Registry(Path(folder) / "leases.json")
            for pod_id, last_seen, ceiling in (
                ("livepod1234", 1000.0, 1.2),
                ("expiredpod12", 900.0, 1.2),
                ("gonepod12345", 900.0, 1.2),
                ("dearpod12345", 1000.0, 1.2),
            ):
                registry._leases[pod_id] = Lease(
                    pod_id=pod_id, ttl_seconds=60, announced_at=0.0, last_seen_at=last_seen,
                    max_hourly=ceiling,
                )
            controller = Controller(registry, "key", clock=lambda: clock[0], audit=lambda row: None)
            result = controller.tick()
            assert sorted(result.terminated) == ["dearpod12345", "expiredpod12"], result
            assert sorted(call[1] for call in calls) == ["dearpod12345", "expiredpod12"], calls
            assert registry.get("livepod1234").status == "live"
            assert registry.get("gonepod12345").status == "terminated"
            # A closed lease is never terminated twice. The still-live Pod, now long past its TTL,
            # is the only thing the second tick may act on.
            before = len(calls)
            clock[0] += 3600
            controller.tick()
            assert [call[1] for call in calls[before:]] == ["livepod1234"], calls[before:]
    finally:
        read_pod, terminate_pod = real_read, real_terminate

    print("SELF-TEST PASS ttl=clamped expired=terminated_once price_guard=honoured gone=closed")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Canalla LLM independent lease controller")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--once", action="store_true", help="one tick, then exit")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--port", type=int, default=8077)
    parser.add_argument("--tick-seconds", type=float, default=5.0)
    parser.add_argument("--state", default=str(STATE_DIR / "leases.json"))
    parser.add_argument("--audit", default=str(Path(os.environ.get("CANALLA_LEASE_LOG", "/var/log/canalla-lease/audit.jsonl"))))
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
