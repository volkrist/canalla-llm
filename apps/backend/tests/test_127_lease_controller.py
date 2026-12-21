"""A26 — the guard must fail closed, and an unreadable provider is never a stopped Pod.

The first version of the controller collapsed "the provider did not answer" into "the Pod is gone":
a 401, a 429 or a timeout closed the lease, the Pod kept billing, and nothing retried. These are the
rules that make that impossible, plus the registration, heartbeat, release and ownership cases the
directive lists.

Nothing here needs a network, a Pod or money: the provider is a typed fake.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load():
    spec = importlib.util.spec_from_file_location(
        "canalla_lease_watchdog", ROOT / "scripts" / "canalla-lease-watchdog.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


lease = _load()

RUNNING = {"id": "pod123456789", "status": "RUNNING", "cost": 1.09}


# --------------------------------------------------------------------------- typed provider state


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (200, json.dumps(RUNNING).encode(), lease.PRESENT),
        (200, json.dumps({"id": "p", "status": "TERMINATED"}).encode(), lease.NON_BILLING),
        (200, json.dumps({"id": "p", "status": "EXITED"}).encode(), lease.NON_BILLING),
        (404, b"", lease.ABSENT),
        (401, b"", lease.AUTH_ERROR),
        (403, b"", lease.AUTH_ERROR),
        (429, b"", lease.TRANSIENT),
        (500, b"", lease.TRANSIENT),
        (502, b"", lease.TRANSIENT),
        (503, b"", lease.TRANSIENT),
        (0, b"timeout", lease.TRANSIENT),
        (200, b"<html>not json", lease.INVALID),
        (200, b'{"status": "RUNNING"}', lease.INVALID),
        (418, b"", lease.INVALID),
    ],
)
def test_every_answer_maps_to_a_typed_state(status, body, expected):
    assert lease.classify_read(status, body).kind == expected


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503, 0, 418])
def test_no_error_answer_is_ever_treated_as_a_stopped_pod(status):
    assert lease.classify_read(status, b"").gone is False


def test_a_bad_body_is_not_a_stopped_pod():
    assert lease.classify_read(200, b"<html>").gone is False


def test_a_confirmed_404_is_absent_and_a_stopped_pod():
    assert lease.classify_read(404, b"").gone is True


# --------------------------------------------------------------------------- the money rule


class FakeProvider:
    def __init__(self) -> None:
        self.pods = {"pod123456789": dict(RUNNING)}
        self.read_kind = None  # force a typed answer regardless of the pod map
        self.terminate_kind = "ACCEPTED"
        self.reads = 0
        self.terminates: list[str] = []

    def read(self, key, pod_id):
        self.reads += 1
        if self.read_kind:
            return lease.PodState(self.read_kind, http_status=500, detail="forced")
        pod = self.pods.get(pod_id)
        if pod is None:
            return lease.PodState(lease.ABSENT, http_status=404, detail="HTTP 404")
        return lease.classify_read(200, json.dumps(pod).encode())

    def terminate(self, key, pod_id):
        self.terminates.append(pod_id)
        if self.terminate_kind == "ACCEPTED":
            self.pods.pop(pod_id, None)
        return lease.TerminateAttempt(self.terminate_kind, 200, "{}")


@pytest.fixture
def provider(monkeypatch):
    fake = FakeProvider()
    monkeypatch.setattr(lease, "read_pod", fake.read)
    monkeypatch.setattr(lease, "terminate_pod", fake.terminate)
    return fake


def _controller(tmp_path, clock):
    registry = lease.Registry(tmp_path / "leases.json")
    return lease.Controller(registry, "provider-key", clock=lambda: clock[0]), registry


def test_an_expired_lease_is_terminated_once_and_verified(tmp_path, provider):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.upsert("pod123456789", now=clock[0], ttl_seconds=60)
    clock[0] += 61
    result = controller.tick()
    assert result.terminated == ["pod123456789"]
    assert provider.terminates == ["pod123456789"]
    assert registry.get("pod123456789").status == "terminated"
    clock[0] += 600
    assert controller.tick().terminated == []
    assert provider.terminates == ["pod123456789"]


@pytest.mark.parametrize(
    "kind,ticks",
    [("AUTH_ERROR", 1), ("TRANSIENT", 3), ("INVALID", 3)],
)
def test_an_unreadable_provider_never_closes_the_lease(tmp_path, provider, kind, ticks):
    """A rejected credential is a risk on the first observation; a transient one has to persist."""
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.upsert("pod123456789", now=clock[0], ttl_seconds=60)
    provider.read_kind = kind
    clock[0] += 600
    for _ in range(ticks):
        result = controller.tick()
        assert result.terminated == []
        assert provider.terminates == []
        clock[0] += 1
    row = registry.get("pod123456789")
    assert row.status == "live"
    assert row.risk == "billing_possible_unverified"


def test_a_refused_terminate_keeps_the_lease_and_the_risk(tmp_path, provider):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.upsert("pod123456789", now=clock[0], ttl_seconds=60)
    provider.terminate_kind = "REFUSED"
    clock[0] += 61
    for _ in range(3):
        clock[0] += 11
        controller.tick()
    row = registry.get("pod123456789")
    assert row.status == "live", row
    assert row.risk == "billing_possible_unverified"
    assert len(provider.terminates) >= 2


def test_a_transient_terminate_is_retried_with_backoff(tmp_path, provider):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.upsert("pod123456789", now=clock[0], ttl_seconds=60)
    provider.terminate_kind = "TRANSIENT"
    clock[0] += 61
    controller.tick()
    first = len(provider.terminates)
    clock[0] += 1
    controller.tick()  # inside the backoff window: no second call
    assert len(provider.terminates) == first
    provider.terminate_kind = "ACCEPTED"
    clock[0] += 20
    controller.tick()
    assert registry.get("pod123456789").status == "terminated"


def test_a_healthy_lease_inside_its_ttl_is_untouched(tmp_path, provider):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.upsert("pod123456789", now=clock[0], ttl_seconds=300)
    clock[0] += 299
    assert controller.tick().terminated == []
    assert provider.terminates == []


def test_a_pod_the_provider_already_stopped_is_closed_without_a_terminate(tmp_path, provider):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.upsert("pod123456789", now=clock[0], ttl_seconds=60)
    provider.pods["pod123456789"]["status"] = "TERMINATED"
    clock[0] += 61
    result = controller.tick()
    assert result.terminated == []
    assert result.released == ["pod123456789"]
    assert provider.terminates == []


# --------------------------------------------------------------------------- release


def test_release_is_an_intent_the_guard_verifies(tmp_path, provider):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.upsert("pod123456789", now=clock[0], ttl_seconds=300)
    assert registry.request_release("pod123456789")
    row = registry.get("pod123456789")
    assert row.status == "releasing", "release must not close the record by itself"
    # The Pod is still running, so the guard must terminate it, not trust the client.
    clock[0] += 1
    result = controller.tick()
    assert result.terminated == ["pod123456789"]
    assert provider.terminates == ["pod123456789"]


def test_release_of_a_pod_that_is_already_gone_closes_the_record(tmp_path, provider):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.upsert("pod123456789", now=clock[0], ttl_seconds=300)
    registry.request_release("pod123456789")
    provider.pods.clear()
    controller.tick()
    assert registry.get("pod123456789").status == "released"


def test_error_status_is_not_billing_proof():
    """`ERROR` is a provider *state*, not a billing verdict; only a read may conclude."""
    assert lease.classify_read(200, json.dumps({"id": "p", "status": "ERROR"}).encode()).gone is False


# --------------------------------------------------------------------------- registry durability


def test_the_registry_survives_a_restart(tmp_path, provider):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.upsert("pod123456789", now=clock[0], ttl_seconds=60)
    registry.save()
    born_again = lease.Registry(tmp_path / "leases.json")
    clock[0] += 61
    restarted = lease.Controller(born_again, "provider-key", clock=lambda: clock[0])
    assert restarted.tick().terminated == ["pod123456789"]


def test_a_corrupt_registry_is_reported_not_silently_ignored(tmp_path):
    path = tmp_path / "leases.json"
    path.write_text("{not json", encoding="utf-8")
    registry = lease.Registry(path)
    assert registry.corrupt is True


def test_readiness_is_false_without_a_provider_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(lease, "provider_reachable", lambda key: (False, "401"))
    registry = lease.Registry(tmp_path / "leases.json")
    controller = lease.Controller(registry, "key")
    controller.last_tick_at = time.time()
    assert controller.ready()["ready"] is False


# --------------------------------------------------------------------------- ownership and price


def test_the_announced_ceiling_cannot_be_raised_above_the_authorisation():
    assert lease.clamp_price(99) == lease.MAX_HOURLY_PRICE_USD
    assert lease.clamp_price(0) == lease.MAX_HOURLY_PRICE_USD
    assert lease.clamp_price(1.09) == 1.09


def test_a_dearer_pod_than_announced_is_stopped(tmp_path, provider):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.upsert("pod123456789", now=clock[0], ttl_seconds=300, max_hourly=1.19)
    provider.pods["pod123456789"]["cost"] = 2.19
    assert controller.tick().terminated == ["pod123456789"]


# --------------------------------------------------------------------------- HTTP surface


class _Recorder(BaseHTTPRequestHandler):
    received: list = []

    def log_message(self, *args):
        return

    def _reply(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        self._reply(200, {"ok": True, "path": self.path})

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self.server.received.append(
            {
                "method": "POST",
                "path": self.path,
                "body": json.loads(self.rfile.read(length) or b"{}"),
                "auth": self.headers.get("Authorization"),
            }
        )
        self._reply(200, {"pod_id": "pod123456789"})

    def do_DELETE(self):  # noqa: N802
        self.server.received.append({"method": "DELETE", "path": self.path})
        self._reply(202, {"released": False, "verifying": True})


@pytest.fixture
def recorder():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    server.received = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


def _settings(url: str, token: str = "t" * 40):
    from app.config import Settings

    return Settings(
        lease_controller_url=url,
        lease_controller_token=token,
        lease_controller_ttl_seconds=180,
        lease_guard_required=True,
    )


def test_the_client_announces_releases_and_reports_confirmation(recorder):
    from app.compute import lease_remote

    lease_remote.reset()
    settings = _settings(f"http://127.0.0.1:{recorder.server_address[1]}")
    result = lease_remote.announce(
        settings,
        "pod123456789",
        session_id="s1",
        intent_id="intent-1",
        gpu="L40S",
        max_hourly=1.19,
        created_at="2026-01-01",
        force=True,
    )
    assert result["confirmed"] is True and result["suppressed"] is False
    body = recorder.received[-1]["body"]
    assert body["session_id"] == "s1" and body["ttl_seconds"] == 180
    assert body["intent_id"] == "intent-1"
    assert recorder.received[-1]["auth"] == "Bearer " + "t" * 40

    # A suppressed call inherits the *confirmed* state, and says that it was suppressed.
    again = lease_remote.announce(settings, "pod123456789", session_id="s1")
    assert again["suppressed"] is True
    assert again["confirmed"] is True
    assert len([r for r in recorder.received if r["method"] == "POST"]) == 1

    assert lease_remote.release(settings, "pod123456789", session_id="s1")
    assert recorder.received[-1]["method"] == "DELETE"


def test_a_failed_refresh_never_becomes_a_confirmed_heartbeat(monkeypatch):
    from app.compute import lease_remote

    lease_remote.reset()

    calls = {"n": 0}

    def failing(url, token, *, method, payload=None, extra_headers=None):
        calls["n"] += 1
        return 0, "connection refused"

    monkeypatch.setattr(lease_remote, "_call", failing)
    settings = _settings("http://127.0.0.1:1")
    first = lease_remote.announce(
        settings, "pod123456789", session_id="s1", intent_id="intent-1", force=True
    )
    assert first["confirmed"] is False
    # Inside the suppression window a subsequent call must still report "not confirmed".
    second = lease_remote.announce(settings, "pod123456789", session_id="s1", intent_id="intent-1")
    assert second["suppressed"] is True
    assert second["confirmed"] is False
    assert calls["n"] == 1


def test_the_client_refuses_to_treat_a_missing_guard_as_ready():
    from app.compute import lease_remote
    from app.config import Settings

    plain = Settings(lease_controller_url="", lease_controller_token="")
    ok, detail = lease_remote.ready(plain)
    assert ok is False and detail["reason"] == "lease_controller_not_configured"


def test_a_guard_that_has_not_confirmed_for_most_of_its_ttl_is_compromised(monkeypatch):
    from app.compute import lease_remote

    lease_remote.reset()
    settings = _settings("http://127.0.0.1:1")
    # Nothing was ever confirmed: that is already a compromised state.
    assert lease_remote.compromised(settings, "pod123456789", now=100.0) is True


def test_the_ready_endpoint_must_actually_say_ready():
    class _Ready(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_GET(self):  # noqa: N802
            body = json.dumps({"ready": False, "provider": {"ok": False}}).encode()
            self.send_response(503)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Ready)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        from app.compute import lease_remote

        ok, detail = lease_remote.ready(_settings(f"http://127.0.0.1:{server.server_address[1]}"))
        assert ok is False
        assert detail["provider"]["ok"] is False
    finally:
        server.shutdown()


def test_the_http_surface_refuses_an_unauthenticated_lease(tmp_path):
    registry = lease.Registry(tmp_path / "leases.json")
    controller = lease.Controller(registry, "provider-key", audit=lambda row: None)
    server = ThreadingHTTPServer(("127.0.0.1", 0), lease.build_handler(registry, controller, "s" * 40))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        request = urllib.request.Request(
            base + "/lease", data=json.dumps({"pod_id": "abc123def456"}).encode(), method="POST"
        )
        with pytest.raises(urllib.error.HTTPError) as refusal:
            urllib.request.urlopen(request, timeout=5)
        assert refusal.value.code == 401
        assert registry.all() == []
    finally:
        server.shutdown()


def test_one_session_cannot_take_over_anothers_lease(tmp_path, monkeypatch):
    registry = lease.Registry(tmp_path / "leases.json")
    registry.add_intent(
        lease.Intent(
            intent_id="intent-owner-1",
            pod_name="alex-llm-owner-0001",
            session_id="owner",
        )
    )
    monkeypatch.setattr(
        lease,
        "read_pod",
        lambda key, pod_id: lease.PodState(
            lease.PRESENT,
            pod={"id": pod_id, "name": "alex-llm-owner-0001", "status": "RUNNING"},
            http_status=200,
        ),
    )
    controller = lease.Controller(registry, "provider-key", audit=lambda row: None)
    server = ThreadingHTTPServer(("127.0.0.1", 0), lease.build_handler(registry, controller, "s" * 40))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        headers = {"Authorization": "Bearer " + "s" * 40, "Content-Type": "application/json"}

        def post(body):
            request = urllib.request.Request(
                base + "/lease", data=json.dumps(body).encode(), method="POST", headers=headers
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status

        assert (
            post(
                {
                    "pod_id": "abc123def456",
                    "session_id": "owner",
                    "intent_id": "intent-owner-1",
                }
            )
            == 200
        )
        with pytest.raises(urllib.error.HTTPError) as conflict:
            post({"pod_id": "abc123def456", "session_id": "intruder", "intent_id": "intent-owner-1"})
        assert conflict.value.code == 409
        assert registry.get("abc123def456").session_id == "owner"
        # A renewal without an identity is never accepted: the shared token is not a session.
        with pytest.raises(urllib.error.HTTPError) as no_session:
            post({"pod_id": "abc123def456", "intent_id": "intent-owner-1"})
        assert no_session.value.code == 422
        # And a release from a foreign session cannot free this Pod.
        delete = urllib.request.Request(
            base + "/lease/abc123def456",
            method="DELETE",
            headers={**headers, "X-Lease-Session": "intruder"},
        )
        with pytest.raises(urllib.error.HTTPError) as foreign_release:
            urllib.request.urlopen(delete, timeout=5)
        assert foreign_release.value.code == 409
    finally:
        server.shutdown()


def test_a_lease_needs_a_registered_intent_and_the_intended_pod_name(tmp_path, monkeypatch):
    """Registration is where ownership is proved: no intent, no lease; wrong name, no lease."""
    registry = lease.Registry(tmp_path / "leases.json")
    registry.add_intent(
        lease.Intent(
            intent_id="intent-name-1",
            pod_name="alex-llm-expected-0001",
            session_id="session-name",
            max_hourly=1.09,
        )
    )
    monkeypatch.setattr(
        lease,
        "read_pod",
        lambda key, pod_id: lease.PodState(
            lease.PRESENT,
            pod={"id": pod_id, "name": "alex-llm-some-other-pod", "status": "RUNNING"},
            http_status=200,
        ),
    )
    controller = lease.Controller(registry, "provider-key", audit=lambda row: None)
    server = ThreadingHTTPServer(("127.0.0.1", 0), lease.build_handler(registry, controller, "s" * 40))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        headers = {"Authorization": "Bearer " + "s" * 40, "Content-Type": "application/json"}

        def post(path, body):
            request = urllib.request.Request(
                base + path, data=json.dumps(body).encode(), method="POST", headers=headers
            )
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    return response.status, json.loads(response.read() or b"{}")
            except urllib.error.HTTPError as error:
                return error.code, json.loads(error.read() or b"{}")

        status, body = post("/lease", {"pod_id": "abc123def456", "session_id": "s1"})
        assert (status, body.get("error")) == (422, "intent_required")
        status, body = post(
            "/lease",
            {"pod_id": "abc123def456", "session_id": "s1", "intent_id": "intent-unknown"},
        )
        assert (status, body.get("error")) == (409, "unknown_intent")
        status, body = post(
            "/lease",
            {"pod_id": "abc123def456", "session_id": "session-name", "intent_id": "intent-name-1"},
        )
        assert (status, body.get("error")) == (409, "intent_mismatch")
        # The intent is registered before the create, and only for the declared name.
        status, body = post(
            "/lease/intent",
            {
                "intent_id": "intent-new-1",
                "pod_name": "not-a-canalla-name",
                "session_id": "session-name",
            },
        )
        assert (status, body.get("error")) == (400, "bad_pod_name")
    finally:
        server.shutdown()


def test_concurrent_renew_and_close_keep_one_valid_record(tmp_path):
    """A renewal and a termination arrive from two threads; the registry must stay consistent.

    Nothing may be lost or duplicated: the file is rewritten atomically, every write is serialized
    by the registry lock, and a record that a terminate closed is never turned into a *new* lease
    with an unbounded TTL by a racing heartbeat.
    """
    registry = lease.Registry(tmp_path / "leases.json")
    registry.upsert("pod123456789", session_id="s", ttl_seconds=60)
    errors: list[BaseException] = []

    def renew():
        try:
            for _ in range(200):
                try:
                    registry.upsert("pod123456789", session_id="s", ttl_seconds=60)
                except ValueError as error:
                    # A closed lease is terminal by design: the racing heartbeat may no longer
                    # reopen it, and that is the rule this test now pins.
                    assert str(error) == "lease_closed"
        except BaseException as error:  # noqa: BLE001 - the assertion reports it
            errors.append(error)

    def close():
        try:
            for _ in range(200):
                registry.close("pod123456789", "terminated", "terminate accepted")
        except BaseException as error:  # noqa: BLE001
            errors.append(error)

    threads = [threading.Thread(target=renew), threading.Thread(target=close)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    record = registry.get("pod123456789")
    assert record is not None
    assert record.ttl_seconds == 60
    assert record.status in {"live", "terminated"}
    registry.save()
    saved = json.loads((tmp_path / "leases.json").read_text(encoding="utf-8"))
    assert [row["pod_id"] for row in saved["leases"]] == ["pod123456789"]


def test_a_keeper_ends_with_the_pod_it_could_not_reach(monkeypatch):
    """The session-events log showed heartbeats answering 404 long after the Pod was stopped.

    A 404/410 from the Pod proxy means there is nothing left to keep alive. The keeper must end on
    the first such answer instead of spending its whole failure budget on pointless requests.
    """
    from app.compute import lease as in_pod

    calls: list[str] = []

    def gone(url, *args, **kwargs):
        calls.append(url)
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)

    monkeypatch.setattr(in_pod.urllib.request, "urlopen", gone)
    monkeypatch.setattr(in_pod, "HEARTBEAT_INTERVAL_SECONDS", 0.01)
    in_pod._beat("https://pod123456789-9001.proxy.runpod.net/heartbeat", "token", threading.Event())
    assert len(calls) == 1, calls


def test_stop_all_ends_every_keeper():
    from app.compute import lease as in_pod

    stops = []
    with in_pod._lock:
        in_pod._workers.clear()
        for name in ("one", "two"):
            event = threading.Event()
            thread = threading.Thread(target=lambda: None)
            thread.start()
            thread.join()
            in_pod._workers[name] = (event, thread, "token")
            stops.append(event)
    try:
        ended = in_pod.stop_all()
        assert sorted(ended) == ["one", "two"]
        assert all(event.is_set() for event in stops)
        assert in_pod.active_heartbeats() == []
    finally:
        with in_pod._lock:
            in_pod._workers.clear()


def test_the_configured_route_is_never_doubled(recorder):
    """The public endpoint is `.../lease`; the client appends its own path exactly once.

    Real failure: readiness (which appends `/ready`) worked while registration (which appended
    `/lease`) answered 404, and a Pod created for a live window was terminated 40 seconds later.
    """
    from app.compute import lease_remote

    port = recorder.server_address[1]
    for configured in (f"http://127.0.0.1:{port}", f"http://127.0.0.1:{port}/lease"):
        lease_remote.reset()
        settings = _settings(configured)
        assert lease_remote._url(settings) == f"http://127.0.0.1:{port}"
        result = lease_remote.announce(
            settings, "pod123456789", session_id="s1", intent_id="intent-1", force=True
        )
        assert result["confirmed"] is True
        assert recorder.received[-1]["path"] == "/lease"
        assert lease_remote.release(settings, "pod123456789", session_id="s1") is True
        assert recorder.received[-1]["path"] == "/lease/pod123456789"
