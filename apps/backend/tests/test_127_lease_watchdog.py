"""The in-Pod lease: arithmetic, authorization, fail-closed persistence, client refresher."""

from __future__ import annotations

import contextlib
import http.client
import math
import threading

import pytest

from app.compute import lease, remote_runtime

TOKEN = "a" * 64
OTHER_SESSION_TOKEN = "b" * 64


def _call(port: int, method: str, path: str, token: str | None = None, body: bytes = b"") -> int:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    connection.request(method, path, body=body or None, headers=headers)
    response = connection.getresponse()
    status = response.status
    response.read()
    connection.close()
    return status


@contextlib.contextmanager
def _lease_server(monkeypatch, tmp_path, token: str = TOKEN):
    path = tmp_path / "lease"
    monkeypatch.setenv("ALEX_LEASE_FILE", str(path))
    server = remote_runtime.lease_server(0, token)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield path, port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_lease_arithmetic_is_exact():
    assert lease.remaining_seconds(last_seen=100, now=110, timeout=30) == 20
    assert lease.expired(last_seen=100, now=129, timeout=30) is False
    assert lease.expired(last_seen=100, now=131, timeout=30) is True


def test_the_heartbeat_endpoint_refreshes_the_persisted_lease(monkeypatch, tmp_path):
    with _lease_server(monkeypatch, tmp_path) as (path, port):
        remote_runtime.touch_lease(now=1000)
        assert path.read_text(encoding="utf-8") == "1000"
        assert _call(port, "POST", "/heartbeat", TOKEN) == 200
        refreshed = float(path.read_text(encoding="utf-8"))
        assert refreshed > 1000


def test_an_unauthenticated_heartbeat_cannot_extend_the_lease(monkeypatch, tmp_path):
    with _lease_server(monkeypatch, tmp_path) as (path, port):
        remote_runtime.touch_lease(now=1000)
        assert _call(port, "POST", "/heartbeat") == 401
        assert path.read_text(encoding="utf-8") == "1000"


def test_another_sessions_token_is_refused(monkeypatch, tmp_path):
    with _lease_server(monkeypatch, tmp_path) as (path, port):
        remote_runtime.touch_lease(now=1000)
        assert _call(port, "POST", "/heartbeat", OTHER_SESSION_TOKEN) == 401
        assert path.read_text(encoding="utf-8") == "1000"


def test_a_plain_get_cannot_extend_the_lease(monkeypatch, tmp_path):
    """A health check, a browser prefetch or a crawler must not be able to renew billing."""
    with _lease_server(monkeypatch, tmp_path) as (path, port):
        remote_runtime.touch_lease(now=1000)
        assert _call(port, "GET", "/heartbeat", TOKEN) == 405
        assert _call(port, "HEAD", "/heartbeat", TOKEN) == 405
        assert path.read_text(encoding="utf-8") == "1000"


def test_only_the_control_path_is_accepted(monkeypatch, tmp_path):
    with _lease_server(monkeypatch, tmp_path) as (path, port):
        remote_runtime.touch_lease(now=1000)
        assert _call(port, "POST", "/anything-else", TOKEN) == 404
        assert path.read_text(encoding="utf-8") == "1000"


def test_a_missing_lease_file_is_expired_not_now(monkeypatch, tmp_path):
    """The historic fallback (`last = time.time()`) could postpone expiry forever."""
    monkeypatch.setenv("ALEX_LEASE_FILE", str(tmp_path / "absent"))
    assert math.isinf(remote_runtime.lease_remaining(now=10_000, timeout=900))
    assert remote_runtime.lease_remaining(now=10_000, timeout=900) < 0


@pytest.mark.parametrize("payload", ["", "not-a-number", "nan", "inf", "-inf", "1.0\n2.0"])
def test_a_corrupt_lease_file_is_expired(monkeypatch, tmp_path, payload):
    path = tmp_path / "lease"
    path.write_text(payload, encoding="utf-8")
    monkeypatch.setenv("ALEX_LEASE_FILE", str(path))
    assert remote_runtime.lease_remaining(now=10_000, timeout=900) < 0


def test_a_future_timestamp_cannot_mint_an_unbounded_lease(monkeypatch, tmp_path):
    path = tmp_path / "lease"
    path.write_text(str(10_000 + 10_000_000), encoding="utf-8")
    monkeypatch.setenv("ALEX_LEASE_FILE", str(path))
    remaining = remote_runtime.lease_remaining(now=10_000, timeout=900)
    assert remaining == pytest.approx(900)


def test_touch_is_atomic_and_leaves_no_partial_file(monkeypatch, tmp_path):
    path = tmp_path / "lease"
    monkeypatch.setenv("ALEX_LEASE_FILE", str(path))
    remote_runtime.touch_lease(now=1234.5)
    assert path.read_text(encoding="utf-8") == "1234.5"
    assert not (tmp_path / "lease.tmp").exists()

    errors: list[BaseException] = []

    def writer(value: float):
        try:
            for _ in range(200):
                remote_runtime.touch_lease(now=value)
        except BaseException as error:  # noqa: BLE001 - collected for the assertion
            errors.append(error)

    def reader():
        try:
            for _ in range(200):
                remote_runtime.lease_remaining(now=2000, timeout=900)
        except BaseException as error:  # noqa: BLE001
            errors.append(error)

    threads = [threading.Thread(target=writer, args=(1000.0,)), threading.Thread(target=reader),
               threading.Thread(target=writer, args=(1001.0,)), threading.Thread(target=reader)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert errors == []
    assert float(path.read_text(encoding="utf-8")) in {1000.0, 1001.0}


def test_an_unwritable_lease_makes_the_heartbeat_fail_closed(monkeypatch, tmp_path):
    with _lease_server(monkeypatch, tmp_path) as (path, port):
        remote_runtime.touch_lease(now=1000)

        def broken(*_args, **_kwargs):
            raise OSError("read-only lease")

        monkeypatch.setattr(remote_runtime, "touch_lease", broken)
        assert _call(port, "POST", "/heartbeat", TOKEN) == 503
        assert path.read_text(encoding="utf-8") == "1000"


def test_the_lease_server_refuses_a_short_token():
    with pytest.raises(ValueError):
        remote_runtime.lease_server(0, "short")


def test_session_tokens_are_deterministic_and_per_session():
    first = lease.session_token("secret-value", "alex-llm-session-a")
    assert first == lease.session_token("secret-value", "alex-llm-session-a")
    assert first != lease.session_token("secret-value", "alex-llm-session-b")
    assert first != lease.session_token("another-secret", "alex-llm-session-a")
    assert lease.session_token("", "alex-llm-session-a") == ""
    assert len(first) == 64


def test_lifecycle_enforcement_covers_startup_and_ready():
    """The watchdog must not wait for `ready` before it can stop a billable Pod."""
    # Startup: a missing heartbeat is tolerated only inside the bounded grace window.
    assert remote_runtime.must_exit_for_lease(-1, ready=False, elapsed=30, grace=120) is False
    assert remote_runtime.must_exit_for_lease(-1, ready=False, elapsed=121, grace=120) is True
    # Ready: expiry is immediate, regardless of the grace window.
    assert remote_runtime.must_exit_for_lease(-1, ready=True, elapsed=5, grace=120) is True
    # A live lease never stops the Pod, in any phase.
    assert remote_runtime.must_exit_for_lease(600, ready=True, elapsed=5, grace=120) is False
    assert remote_runtime.must_exit_for_lease(600, ready=False, elapsed=500, grace=120) is False


def test_the_client_refresher_is_single_flight_and_token_bound(monkeypatch):
    started: list[str] = []

    def fake_beat(url, token, stop):
        started.append(token)
        stop.wait(5)

    monkeypatch.setattr(lease, "_beat", fake_beat)
    lease._workers.clear()
    try:
        assert lease.ensure_heartbeat("pod-1", 9001, TOKEN) is True
        assert lease.ensure_heartbeat("pod-1", 9001, TOKEN) is False
        assert lease.heartbeat_url("pod-1", 9001) == (
            "https://pod-1-9001.proxy.runpod.net/heartbeat"
        )
        # A changed token replaces the worker instead of silently keeping the stale credential.
        assert lease.ensure_heartbeat("pod-1", 9001, OTHER_SESSION_TOKEN) is True
        assert lease.ensure_heartbeat("pod-1", 9001, "") is False
        lease.stop_heartbeat("pod-1", 9001)
    finally:
        lease._workers.clear()
