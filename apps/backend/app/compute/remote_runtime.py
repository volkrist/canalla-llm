"""Standalone Pod entrypoint: existing model/scripts + authenticated streaming gateway.

Only the gateway port is published through RunPod HTTPS. The llama.cpp port is
not published. This file uses the container's Python standard library only.
"""

import hmac
import http.client
import json
import os
import select
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# The mount the model source resolves to, and the GGUF on it. Both are relative to the mount on
# purpose: a global volume mounted at `/workspace-global` must not be read through a hardcoded
# `/workspace` path. The default is byte-for-byte the historic production layout.
DEFAULT_ROOT = "/workspace"
MODEL_RELATIVE_PATH = "models/orcarouter-qwen38/orcarouter_Qwen3.8-27B-Uncensored-Q5_K_M.gguf"
DEFAULT_MODEL_PATH = "/workspace/models/orcarouter-qwen38/orcarouter_Qwen3.8-27B-Uncensored-Q5_K_M.gguf"


def model_root():
    root = (os.environ.get("ALEX_LLM_ROOT") or DEFAULT_ROOT).rstrip("/")
    return root or DEFAULT_ROOT


def model_path(root):
    """The GGUF the Pod must load: the configured path, or the provider's default layout."""
    configured = os.environ.get("ALEX_LLM_MODEL_PATH")
    if configured:
        return configured
    if root == DEFAULT_ROOT:
        return DEFAULT_MODEL_PATH
    return root + "/" + MODEL_RELATIVE_PATH


def _lease_path() -> str:
    return os.environ.get("ALEX_LEASE_FILE", "/tmp/alex-lease")


def lease_remaining(now: float | None = None, timeout: float | None = None) -> float:
    """Seconds left on the lease, from the persisted heartbeat. Negative means expired.

    This runs inside the Pod, so it does not depend on the client computer being awake. A short
    client restart refreshes the lease long before it expires; a sleeping or dead client does not.
    """
    limit = float(timeout if timeout is not None else os.environ.get("ALEX_LEASE_TIMEOUT", "900"))
    try:
        last = float(Path(_lease_path()).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        last = time.time()
    return limit - ((now if now is not None else time.time()) - last)


def touch_lease(now: float | None = None) -> None:
    Path(_lease_path()).write_text(str(now if now is not None else time.time()), encoding="utf-8")


def lease_server(port: int):
    """An unauthenticated, write-only heartbeat endpoint on its own published port.

    It records only a timestamp and returns nothing else. The Pod id is the only secret in the URL
    and it is not guessable; a forged heartbeat can extend a Pod but cannot read or change data.
    """

    class Lease(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _beat(self) -> None:
            touch_lease()
            body = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = _beat
        do_POST = _beat
        do_HEAD = _beat

    return ThreadingHTTPServer(("0.0.0.0", port), Lease)


def gateway_server(key, llm_port, port):
    if len(key) < 32:
        raise ValueError("Gateway key is required")

    class Gateway(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, format: str, *args: Any) -> None:
            pass  # Never log Authorization, prompts, paths or upstream bodies.

        def forward(self):
            supplied = self.headers.get("Authorization", "")
            if not hmac.compare_digest(supplied.encode(), ("Bearer " + key).encode()):
                self.send_error(401, "Unauthorized")
                return
            allowed = {("GET", "/v1/models"), ("POST", "/v1/chat/completions")}
            if (self.command, self.path) not in allowed:
                self.send_error(404)
                return
            if self.headers.get("Transfer-Encoding"):
                self.send_error(400)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self.send_error(400)
                return
            if not 0 <= length <= 1_048_576:
                self.send_error(413)
                return
            self.connection.settimeout(120)
            body = self.rfile.read(length)
            upstream = http.client.HTTPConnection("127.0.0.1", llm_port, timeout=120)
            finished = threading.Event()
            sent = False
            upstream_socket = None
            response = None

            def disconnected():
                while not finished.wait(0.2):
                    try:
                        readable, _, _ = select.select([self.connection], [], [], 0)
                        if readable and self.connection.recv(1, socket.MSG_PEEK) == b"":
                            if upstream_socket:
                                upstream_socket.shutdown(socket.SHUT_RDWR)
                            upstream.close()
                            return
                    except OSError:
                        upstream.close()
                        return

            try:
                upstream.request(
                    self.command, self.path, body=body or None, headers={"Content-Type": "application/json"}
                )
                upstream_socket = upstream.sock
                threading.Thread(target=disconnected, daemon=True).start()
                response = upstream.getresponse()
                self.send_response(response.status)
                self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("Connection", "close")
                self.end_headers()
                sent = True
                while chunk := response.read1(4096):
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (OSError, http.client.HTTPException):
                if not sent:
                    self.send_error(503, "Model unavailable")
            finally:
                finished.set()
                if response:
                    response.close()
                upstream.close()
                self.close_connection = True

        do_GET = forward
        do_POST = forward

    return ThreadingHTTPServer(("0.0.0.0", port), Gateway)


def _tail(path, limit=60):
    """Last lines of a diagnostic file. Never a secret: these are bootstrap and llama.cpp logs."""
    try:
        with open(path, "rb") as handle:
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-limit:])


def _dump_logs(root=DEFAULT_ROOT):
    """Mirror the container-side logs to stdout, so the VPS collector can keep them."""
    for path in ("/tmp/alex-llm-start.log", "/tmp/alex-llm-check.log", root + "/llama-server.log"):
        text = _tail(path)
        if text:
            print("ALEX_LLM_LOG=" + path, flush=True)
            print(text, flush=True)


def model_state(port, model):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", "/v1/models")
        response = connection.getresponse()
        if response.status == 503:
            return "loading"
        if response.status != 200:
            return "unavailable"
        data = json.loads(response.read(262144))
        return "ready" if any(row.get("id") == model for row in data.get("data", [])) else "wrong_model"
    except ConnectionRefusedError:
        return "absent"
    except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException):
        return "unavailable"
    finally:
        connection.close()


def main():
    import fcntl  # Linux container only; local gateway tests do not execute main.

    def phase(value):
        print("ALEX_LLM_PHASE=" + value, flush=True)

    key = os.environ["ALEX_GATEWAY_KEY"]
    port = int(os.environ.get("ALEX_LLM_PORT", "8080"))
    gateway_port = int(os.environ.get("ALEX_GATEWAY_PORT", "9000"))
    heartbeat_port = int(os.environ.get("ALEX_HEARTBEAT_PORT", "9001"))
    lease_timeout = float(os.environ.get("ALEX_LEASE_TIMEOUT", "900"))
    model = os.environ["ALEX_LLM_MODEL"]
    timeout = int(os.environ.get("ALEX_STARTUP_TIMEOUT", "900"))
    root = model_root()
    gguf = model_path(root)
    with open("/tmp/alex-llm-runtime.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return  # Another wrapper owns startup; never start a second model process.
        phase("mounting_storage")
        for path in (
            root + "/start-llm.sh",
            root + "/check-llm.sh",
            gguf,
        ):
            if not Path(path).is_file():
                print("ALEX_LLM_MISSING=" + path, flush=True)
                phase("error")
                return
        server = gateway_server(key, port, gateway_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        lease = lease_server(heartbeat_port)
        threading.Thread(target=lease.serve_forever, daemon=True).start()
        touch_lease()
        if model_state(port, model) == "absent":
            phase("starting_llm")
            environment = {name: value for name, value in os.environ.items() if name != "ALEX_GATEWAY_KEY"}
            with open("/tmp/alex-llm-start.log", "ab") as log:
                subprocess.Popen(["bash", root + "/start-llm.sh"], stdout=log, stderr=log, env=environment)
        phase("loading_model")
        _dump_logs(root)
        deadline = time.monotonic() + timeout
        next_dump = time.monotonic() + 30
        ready = False
        try:
            while True:
                state = model_state(port, model)
                if time.monotonic() >= next_dump and not ready:
                    _dump_logs(root)
                    next_dump = time.monotonic() + 30
                if state == "ready":
                    if not ready:
                        touch_lease()
                        try:
                            with open("/tmp/alex-llm-check.log", "ab") as log:
                                checked = subprocess.run(
                                    ["bash", root + "/check-llm.sh"],
                                    stdout=log,
                                    stderr=log,
                                    timeout=20,
                                    env={
                                        name: value
                                        for name, value in os.environ.items()
                                        if name != "ALEX_GATEWAY_KEY"
                                    },
                                )
                            if checked.returncode != 0:
                                print("ALEX_LLM_CHECK_FAILED=" + str(checked.returncode), flush=True)
                                _dump_logs(root)
                                phase("error")
                                return
                        except subprocess.TimeoutExpired:
                            print("ALEX_LLM_CHECK_TIMEOUT", flush=True)
                            _dump_logs(root)
                            phase("error")
                            return
                    ready = True
                    phase("ready")
                    # The lease is enforced inside the Pod. If the controlling session disappears
                    # (Windows sleep, crash, no internet), no heartbeat arrives and the container
                    # exits, which ends provider billing. A short reconnect refreshes it in time.
                    if lease_remaining(timeout=lease_timeout) < 0:
                        print("ALEX_LLM_LEASE_EXPIRED", flush=True)
                        phase("lease_expired")
                        return
                elif ready or state == "wrong_model" or time.monotonic() >= deadline:
                    print("ALEX_LLM_STATE=" + state, flush=True)
                    _dump_logs(root)
                    phase("error")
                    return
                time.sleep(3)
        finally:
            server.shutdown()
            lease.shutdown()


if __name__ == "__main__":
    main()
