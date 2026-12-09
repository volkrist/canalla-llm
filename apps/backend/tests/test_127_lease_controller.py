"""A26 — the independent lease controller and its client, both without network or money.

The controller is the only mechanism that still stops a billing Pod when this computer is gone, so
its rules are tested as rules: a live lease inside its TTL is never touched, an expired one is
terminated exactly once and verified, a released lease is closed without a terminate, the TTL is
clamped server-side, and a Pod is never adopted by name.
"""

from __future__ import annotations

import importlib.util
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load():
    import sys

    spec = importlib.util.spec_from_file_location(
        "canalla_lease_watchdog", ROOT / "scripts" / "canalla-lease-watchdog.py"
    )
    module = importlib.util.module_from_spec(spec)
    # A dataclass resolves its own annotations through sys.modules; register before executing.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


lease = _load()


# --------------------------------------------------------------------------- rules


def test_ttl_is_bounded_on_the_server_not_by_the_client():
    assert lease.clamp_ttl(300) == 300
    assert lease.clamp_ttl(1) == lease.MIN_TTL_SECONDS
    assert lease.clamp_ttl(10**9) == lease.MAX_TTL_SECONDS
    assert lease.clamp_ttl("nonsense") == lease.DEFAULT_TTL_SECONDS
    assert lease.clamp_ttl(None) == lease.DEFAULT_TTL_SECONDS


def test_only_well_formed_pod_ids_are_accepted():
    assert lease.valid_pod_id("cgkzyzs37qf979")
    assert not lease.valid_pod_id("cgkzyzs-37qf")
    assert not lease.valid_pod_id("*")
    assert not lease.valid_pod_id("")


def test_expiry_is_a_boundary_not_a_guess():
    row = lease.Lease(pod_id="abc123def456", ttl_seconds=60, announced_at=0.0, last_seen_at=0.0)
    assert not lease.expired(row, 59.9)
    assert lease.expired(row, 60.0)


def test_a_pricier_pod_than_announced_is_a_violation():
    row = lease.Lease(pod_id="abc123def456", max_hourly=1.09)
    assert lease.price_violation(row, {"cost": 1.09}) is None
    assert lease.price_violation(row, {"cost": 2.19}) is not None
    assert lease.price_violation(row, {"cost": "unreadable"}) is None
    unguarded = lease.Lease(pod_id="abc123def456", max_hourly=0.0)
    assert lease.price_violation(unguarded, {"cost": 9.99}) is None


# --------------------------------------------------------------------------- controller


@pytest.fixture
def fake_provider(monkeypatch):
    """A provider stand-in: pods by id, a terminate that removes one, and a call log."""
    pods: dict[str, dict] = {}
    calls: list[tuple] = []

    def read_pod(key, pod_id):
        pod = pods.get(pod_id)
        return (pod, "HTTP 200") if pod else (None, "HTTP 404")

    def terminate_pod(key, pod_id):
        calls.append(("terminate", pod_id))
        pods.pop(pod_id, None)
        return "terminate HTTP 200"

    monkeypatch.setattr(lease, "read_pod", read_pod)
    monkeypatch.setattr(lease, "terminate_pod", terminate_pod)
    return pods, calls


def _controller(tmp_path, pods, clock):
    registry = lease.Registry(tmp_path / "leases.json")
    return lease.Controller(registry, "provider-key", clock=clock), registry


def test_a_healthy_lease_is_never_terminated(tmp_path, fake_provider):
    pods, calls = fake_provider
    clock = [1000.0]
    controller, registry = _controller(tmp_path, pods, lambda: clock[0])
    pods["livepod1234"] = {"id": "livepod1234", "status": "RUNNING", "cost": 1.09}
    registry.upsert("livepod1234", now=clock[0], ttl_seconds=300, max_hourly=1.19, gpu="L40S")

    result = controller.tick()
    assert result.terminated == [] and calls == []
    clock[0] += 299
    assert controller.tick().terminated == []
    assert calls == []


def test_an_expired_lease_is_terminated_once_and_verified(tmp_path, fake_provider):
    pods, calls = fake_provider
    clock = [1000.0]
    controller, registry = _controller(tmp_path, pods, lambda: clock[0])
    pods["deadpod12345"] = {"id": "deadpod12345", "status": "RUNNING", "cost": 1.09}
    registry.upsert("deadpod12345", now=clock[0], ttl_seconds=60, max_hourly=1.19)
    clock[0] += 61

    first = controller.tick()
    assert first.terminated == ["deadpod12345"]
    assert calls == [("terminate", "deadpod12345")]
    assert registry.get("deadpod12345").status == "terminated"

    clock[0] += 600
    assert controller.tick().terminated == []
    assert calls == [("terminate", "deadpod12345")]


def test_a_released_lease_is_closed_without_a_terminate(tmp_path, fake_provider):
    pods, calls = fake_provider
    controller, registry = _controller(tmp_path, pods, lambda: 1000.0)
    pods["gone12345678"] = {"id": "gone12345678", "status": "RUNNING", "cost": 1.09}
    registry.upsert("gone12345678", ttl_seconds=60)
    assert registry.release("gone12345678")
    assert controller.tick().terminated == []
    assert calls == []


def test_a_pod_that_is_already_gone_is_closed_not_terminated(tmp_path, fake_provider):
    pods, calls = fake_provider
    clock = [1000.0]
    controller, registry = _controller(tmp_path, pods, lambda: clock[0])
    pods["deaddeadd1234"] = {"id": "deaddeadd1234", "status": "TERMINATED", "cost": 1.09}
    registry.upsert("deaddeadd1234", ttl_seconds=60)
    clock[0] += 3600
    result = controller.tick()
    assert result.terminated == []
    assert result.released == ["deaddeadd1234"]
    assert calls == []


def test_a_substituted_gpu_above_the_ceiling_is_stopped_immediately(tmp_path, fake_provider):
    pods, calls = fake_provider
    controller, registry = _controller(tmp_path, pods, lambda: 1000.0)
    pods["dearpod12345"] = {"id": "dearpod12345", "status": "RUNNING", "cost": 2.19}
    registry.upsert("dearpod12345", ttl_seconds=300, max_hourly=1.19)
    result = controller.tick()
    assert result.terminated == ["dearpod12345"]
    assert calls == [("terminate", "dearpod12345")]


def test_an_unreadable_provider_never_terminates_on_a_guess(tmp_path, monkeypatch):
    calls: list[tuple] = []

    def unreadable(key, pod_id):
        return None, "HTTP 503"

    monkeypatch.setattr(lease, "read_pod", unreadable)
    monkeypatch.setattr(lease, "terminate_pod", lambda key, pod_id: calls.append(pod_id) or "")
    controller, registry = _controller(tmp_path, {}, lambda: 1000.0)
    registry.upsert("unreadable12", ttl_seconds=300)
    result = controller.tick()
    assert result.terminated == [] and calls == []
    assert registry.get("unreadable12").status == "live"
    assert "unreadable" in registry.get("unreadable12").detail


def test_a_rejected_token_never_terminates(tmp_path, monkeypatch):
    hits: list[str] = []
    monkeypatch.setattr(lease, "read_pod", lambda key, pod_id: ({"status": "RUNNING"}, "HTTP 200"))
    monkeypatch.setattr(lease, "terminate_pod", lambda key, pod_id: hits.append(pod_id) or "")
    controller, registry = _controller(tmp_path, {}, lambda: 1000.0)
    controller.api_key = ""
    registry.upsert("notoken12345", ttl_seconds=60)
    registry.upsert  # noqa: B018 - the lease is real; only the credential is missing
    registry._leases["notoken12345"].last_seen_at = 0.0
    controller.tick()
    assert hits == []


def test_the_registry_survives_a_controller_restart(tmp_path, fake_provider):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, fake_provider[0], lambda: clock[0])
    registry.upsert("persisted123", now=clock[0], ttl_seconds=60, max_hourly=1.19)
    registry.save()

    born_again = lease.Registry(tmp_path / "leases.json")
    assert born_again.get("persisted123") is not None
    clock[0] += 61
    restarted = lease.Controller(born_again, "provider-key", clock=lambda: clock[0])
    assert restarted.tick().terminated == ["persisted123"]


# --------------------------------------------------------------------------- HTTP surface


class _Recorder(BaseHTTPRequestHandler):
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
        self._reply(200, {"ok": True})

    def do_DELETE(self):  # noqa: N802
        self.server.received.append({"method": "DELETE", "path": self.path})
        self._reply(200, {"ok": True})


@pytest.fixture
def recorder():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    server.received = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()


def _settings(url: str):
    from app.config import Settings

    return Settings(
        lease_controller_url=url, lease_controller_token="t" * 40, lease_controller_ttl_seconds=180
    )


def test_the_client_announces_one_pod_and_releases_it(recorder):
    from app.compute import lease_remote

    settings = _settings(f"http://127.0.0.1:{recorder.server_address[1]}")
    lease_remote.forget("announce1234")
    assert lease_remote.announce(
        settings,
        "announce1234",
        session_id="s1",
        gpu="L40S",
        max_hourly=1.19,
        created_at="2026-01-01",
        force=True,
    )
    row = recorder.received[-1]
    assert row["method"] == "POST" and row["path"] == "/lease"
    assert row["body"]["pod_id"] == "announce1234"
    assert row["body"]["ttl_seconds"] == 180
    assert row["body"]["max_hourly"] == 1.19
    assert row["auth"] == "Bearer " + "t" * 40

    # The refresh is rate limited in the client, so a 15 s compute tick is not a POST per tick.
    assert lease_remote.announce(settings, "announce1234", now=time.monotonic())
    assert len([r for r in recorder.received if r["method"] == "POST"]) == 1

    assert lease_remote.release(settings, "announce1234")
    assert recorder.received[-1]["method"] == "DELETE"
    assert recorder.received[-1]["path"] == "/lease/announce1234"


def test_an_unconfigured_client_does_nothing(recorder):
    from app.compute import lease_remote
    from app.config import Settings

    plain = Settings(lease_controller_url="", lease_controller_token="")
    assert not lease_remote.configured(plain)
    assert not lease_remote.announce(plain, "announce1234", force=True)
    assert recorder.received == []


def test_a_dead_controller_never_breaks_compute():
    from app.compute import lease_remote

    # Port 1 on loopback refuses immediately; a guard rail that is down must not raise.
    settings = _settings("http://127.0.0.1:1")
    assert lease_remote.announce(settings, "offline12345", force=True) is False
    assert lease_remote.release(settings, "offline12345") is False


def test_the_http_surface_refuses_an_unauthenticated_lease(tmp_path):
    registry = lease.Registry(tmp_path / "leases.json")
    controller = lease.Controller(registry, "provider-key", audit=lambda row: None)
    handler = lease.build_handler(registry, controller, "s" * 40)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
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

        good = urllib.request.Request(
            base + "/lease",
            data=json.dumps({"pod_id": "abc123def456", "ttl_seconds": 60}).encode(),
            method="POST",
            headers={"Authorization": "Bearer " + "s" * 40},
        )
        with urllib.request.urlopen(good, timeout=5) as response:
            assert response.status == 200
        assert registry.get("abc123def456") is not None
        assert registry.get("abc123def456").ttl_seconds == 60
    finally:
        server.shutdown()
