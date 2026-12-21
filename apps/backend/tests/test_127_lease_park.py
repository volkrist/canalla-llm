"""The lease must end the session, not just the process.

A real paid Pod exposed the defect these tests pin: when the runtime returned on lease expiry, the
provider restarted the container about four seconds later, the model reloaded from the container
copy and the Pod returned to `ready` in six seconds. Billing continued and the Pod looked healthy,
so "the process exited" was never a stop. The runtime now parks: it refuses every inference request,
releases the model process and keeps one truthful phase visible until the owner of the provider key
(backend, Gateway or the detached watchdog) terminates the Pod.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

from app.compute import remote_runtime as runtime

KEY = "k" * 48


def _server(state: dict, llm_port: int = 1):
    server = runtime.gateway_server(KEY, llm_port, 0, state)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _get(port: int, path: str = "/v1/models", token: str = KEY):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", headers={"Authorization": f"Bearer {token}"}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def test_a_valid_key_is_refused_once_the_lease_is_gone():
    state: dict = {}
    server, thread = _server(state)
    try:
        port = server.server_address[1]
        # Without the flag the handler proceeds to the (absent) model and answers 503.
        status, _ = _get(port)
        assert status == 503
        state["expired"] = True
        status, body = _get(port)
        assert status == 403
        assert json.loads(body)["error"] == "lease_expired"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_an_unauthenticated_request_is_refused_before_the_lease_flag():
    state: dict = {}
    server, thread = _server(state)
    try:
        port = server.server_address[1]
        status, _ = _get(port, token="x" * 48)
        assert status == 401
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_parking_sets_the_flag_first_and_reports_the_phase():
    state: dict = {}
    phases: list[str] = []
    runtime.park_for_lease(state, phase=phases.append, sleep=lambda _seconds: None, max_seconds=0)
    assert state["expired"] is True
    assert phases == ["lease_expired"]


def test_parking_terminates_the_exact_process_it_started():
    class Model:
        pid = 1234

        def __init__(self):
            self.terminated = False

        def terminate(self):
            self.terminated = True

    model = Model()
    runtime.park_for_lease(
        {}, model_process=model, sleep=lambda _seconds: None, max_seconds=0
    )
    assert model.terminated is True


def test_the_lease_marker_blocks_a_restart_from_reloading_the_model(monkeypatch, tmp_path):
    marker = tmp_path / "lease-expired"
    monkeypatch.setattr(runtime, "LEASED_MARKER", str(marker))
    assert runtime.lease_lost_recently() is False
    runtime.mark_lease_lost()
    assert marker.is_file()
    assert runtime.lease_lost_recently() is True
    # An old marker no longer blocks a fresh, legitimately authorized session.
    assert runtime.lease_lost_recently(window=-1) is False
