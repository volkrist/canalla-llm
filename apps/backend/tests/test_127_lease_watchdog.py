"""The in-Pod lease: arithmetic, the heartbeat endpoint, and the client refresher."""

from __future__ import annotations

import threading
import urllib.request

from app.compute import lease, remote_runtime


def test_lease_arithmetic_is_exact():
    assert lease.remaining_seconds(last_seen=100, now=110, timeout=30) == 20
    assert lease.expired(last_seen=100, now=129, timeout=30) is False
    assert lease.expired(last_seen=100, now=131, timeout=30) is True


def test_the_heartbeat_endpoint_refreshes_the_persisted_lease(tmp_path, monkeypatch):
    path = tmp_path / "lease"
    monkeypatch.setenv("ALEX_LEASE_FILE", str(path))
    remote_runtime.touch_lease(now=1000)
    assert path.read_text(encoding="utf-8") == "1000"
    server = remote_runtime.lease_server(0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/heartbeat", timeout=5) as response:
            assert response.status == 200
            assert response.read() == b'{"ok":true}'
    finally:
        server.shutdown()
    refreshed = float(path.read_text(encoding="utf-8"))
    assert refreshed > 1000


def test_the_lease_expires_without_a_heartbeat(tmp_path, monkeypatch):
    path = tmp_path / "lease"
    monkeypatch.setenv("ALEX_LEASE_FILE", str(path))
    remote_runtime.touch_lease(now=5000)
    assert remote_runtime.lease_remaining(now=5010, timeout=900) > 0
    assert remote_runtime.lease_remaining(now=5901, timeout=900) < 0


def test_the_client_refresher_is_single_flight(monkeypatch):
    started: list[str] = []

    class Stop(Exception):
        pass

    def fake_beat(url, stop):
        started.append(url)
        stop.wait(5)

    monkeypatch.setattr(lease, "_beat", fake_beat)
    lease._workers.clear()
    assert lease.ensure_heartbeat("pod-1", 9001) is True
    assert lease.ensure_heartbeat("pod-1", 9001) is False
    assert lease.heartbeat_url("pod-1", 9001) == "https://pod-1-9001.proxy.runpod.net/heartbeat"
    lease.stop_heartbeat("pod-1", 9001)
    lease._workers.clear()
