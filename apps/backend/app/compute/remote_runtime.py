"""Standalone Pod entrypoint: existing model/scripts + authenticated streaming gateway.

Only the gateway port is published through RunPod HTTPS. The llama.cpp port is
not published. This file uses the container's Python standard library only.
"""

import hashlib
import hmac
import http.client
import json
import math
import os
import re
import select
import shutil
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


CONTROL_PATH = "/heartbeat"
MAX_CLOCK_SKEW_SECONDS = 300.0
DEFAULT_GRACE_SECONDS = 120.0
MIN_TOKEN_BYTES = 32

# The main loop and the HTTP heartbeat handler live in the same process. Serializing their access
# avoids Windows' share-mode conflict (a reader holding the file makes os.replace fail with
# WinError 5) while the atomic replace still protects against a crash mid-write.
_lease_lock = threading.Lock()


def _lease_path() -> str:
    return os.environ.get("ALEX_LEASE_FILE", "/tmp/alex-lease")


def _read_last_seen() -> float | None:
    """The persisted heartbeat, or None when it is absent, unreadable or corrupt.

    ``None`` is deliberately indistinguishable from "expired": a damaged lease file must never
    keep a billable Pod alive. There is no ``last = time.time()`` fallback here.
    """
    with _lease_lock:
        try:
            text = Path(_lease_path()).read_text(encoding="utf-8").strip()
            last = float(text)
        except (OSError, ValueError):
            return None
    return last if math.isfinite(last) else None


def lease_remaining(now: float | None = None, timeout: float | None = None) -> float:
    """Seconds left on the lease, from the persisted heartbeat. Negative means expired.

    This runs inside the Pod, so it does not depend on the client computer being awake. A short
    client restart refreshes the lease long before it expires; a sleeping or dead client does not.
    A missing, unreadable or corrupt file is treated as expired, never as "now".
    """
    limit = float(timeout if timeout is not None else os.environ.get("ALEX_LEASE_TIMEOUT", "900"))
    last = _read_last_seen()
    if last is None:
        return float("-inf")
    current = now if now is not None else time.time()
    # A clock that jumps backwards would otherwise mint an unbounded lease. Clamp to now: the
    # worst case is one extra timeout, never an endless one.
    if last > current + MAX_CLOCK_SKEW_SECONDS:
        last = current
    return limit - (current - last)


def touch_lease(now: float | None = None) -> None:
    """Persist the heartbeat atomically, so a concurrent reader never sees a half-written value.

    Raises OSError when the lease cannot be written. The caller must treat that as fatal for the
    refresh: an unwritable lease can only ever expire, and that is the safe direction.
    """
    path = Path(_lease_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    # A unique temp name per writer: a fixed one collides when two threads refresh at once.
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with _lease_lock:
        try:
            temporary.write_text(str(now if now is not None else time.time()), encoding="utf-8")
            for attempt in range(20):
                try:
                    os.replace(temporary, path)
                    return
                except PermissionError:
                    if attempt == 19:
                        raise
                    time.sleep(0.01)
        finally:
            try:
                temporary.unlink()
            except OSError:
                pass


def must_exit_for_lease(remaining: float, ready: bool, elapsed: float, grace: float) -> bool:
    """The decision to stop billing, shared with the tests.

    During the initial connection window a missing heartbeat is expected, so the predicate stays
    quiet until the bounded grace has elapsed. Once the model is ready it is immediate.
    """
    return remaining < 0 and (ready or elapsed >= grace)


LOCAL_MODEL_PATH = "/tmp/canalla-model.gguf"
COPY_CHUNK = 8 * 1024 * 1024
# The sample window used to prove a local copy is still the file we copied.
SAMPLE_CHUNK = 1024 * 1024
MIN_FREE_MARGIN = 256 * 1024 * 1024


class LeaseExpired(Exception):
    """The copy or launch must stop because the session no longer owns the Pod."""


def patch_model_script(text: str, local_path: str) -> str:
    """Point the volume's launch script at a local copy without touching the volume.

    The script is known to contain one `MODEL="..."` assignment. If that line cannot be found,
    the caller must use the original script rather than guess.
    """
    # A callable replacement, not a template string: `re.subn` expands backslashes in a template,
    # so any path containing `\` (a Windows path in a test, an escaped path in a wrapper) raised
    # `bad escape` instead of producing the script.
    replacement = f'MODEL="{local_path}"'
    patched, count = re.subn(
        r"(?m)^MODEL=.*$", lambda _match: replacement, text, count=1
    )
    return patched if count else ""


def _sample_offsets(size: int, chunk: int = SAMPLE_CHUNK) -> list[int]:
    if size <= chunk:
        return [0]
    return sorted({0, max(0, size // 2 - chunk // 2), size - chunk})


def sample_digest(path: str, size: int) -> dict:
    """A cheap identity for a huge file: full size plus head, middle and tail.

    Re-copying 20 GB from the Network Volume on every Pod start would defeat the reason the copy
    exists. Reusing a file because its *size* matches is not proof: a truncated or half-written
    copy has the wrong content and llama.cpp would fail minutes later. Three megabytes of reads
    catches truncation, a partial write and an unrelated file of the same length.
    """
    result = {"bytes": size, "samples": {}}
    with open(path, "rb") as handle:
        for offset in _sample_offsets(size):
            handle.seek(offset)
            blob = handle.read(SAMPLE_CHUNK)
            result["samples"][str(offset)] = hashlib.sha256(blob).hexdigest()
    return result


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(COPY_CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _manifest_matches(destination: str, source: str, source_size: int) -> bool:
    """Whether the local copy is provably the model the current source holds.

    Three independent facts are required: the manifest names this size, the local copy's *full*
    sha256 equals the digest computed while copying it, and the source still has the size, mtime
    and head/middle/tail samples recorded at copy time. Size alone was never proof, and a stale
    manifest produced from an arbitrary file was not either.
    """
    try:
        manifest = json.loads(Path(destination + ".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if int(manifest.get("bytes") or -1) != source_size:
        return False
    if int(manifest.get("source_size") or -1) != source_size:
        return False
    expected = str(manifest.get("sha256") or "")
    if len(expected) != 64:
        return False
    try:
        if _sha256_file(destination) != expected:
            return False
    except OSError:
        return False
    recorded_mtime = manifest.get("source_mtime_ns")
    try:
        if recorded_mtime is not None and int(recorded_mtime) != int(os.stat(source).st_mtime_ns):
            return False
        if sample_digest(source, source_size).get("samples") != manifest.get("source_samples"):
            return False
    except OSError:
        return False
    return True


def copy_model(source: str, destination: str, lease_check=None) -> tuple[str, float]:
    """Copy the GGUF sequentially to local disk, or reuse a copy that is provably the same file.

    llama.cpp's mmap over a Network Volume does random 4K reads and was measured at 18-61 minutes
    for this 20 GB file; a sequential copy runs at 142-165 MB/s and the local load then takes
    seconds. The copy checks the lease between chunks, so a dead client cannot keep it billing.
    The full sha256 is computed during the one sequential pass and stored next to the copy.
    """
    source_size = os.path.getsize(source)
    if (
        os.path.isfile(destination)
        and os.path.getsize(destination) == source_size
        and _manifest_matches(destination, source, source_size)
    ):
        return "reuse", 0.0
    free = shutil.disk_usage(str(Path(destination).parent)).free
    if free < source_size + MIN_FREE_MARGIN:
        return "insufficient_space", 0.0
    partial = destination + ".part"
    started = time.time()
    digest = hashlib.sha256()
    try:
        with open(source, "rb") as source_handle, open(partial, "wb") as destination_handle:
            while True:
                if lease_check is not None and lease_check():
                    raise LeaseExpired()
                chunk = source_handle.read(COPY_CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
                destination_handle.write(chunk)
        os.replace(partial, destination)
        manifest = {
            **sample_digest(destination, source_size),
            "sha256": digest.hexdigest(),
            "source": os.path.basename(source),
            "source_size": source_size,
            "source_sha256": digest.hexdigest(),
            "source_mtime_ns": os.stat(source).st_mtime_ns,
            "source_samples": sample_digest(source, source_size).get("samples"),
            "copied_at": int(started),
        }
        Path(destination + ".json").write_text(json.dumps(manifest), encoding="utf-8")
    finally:
        try:
            os.unlink(partial)
        except OSError:
            pass
    return "copied", time.time() - started


def prepare_start_script(
    root: str,
    gguf: str,
    *,
    lease_check=None,
    wrapper_dir: str = "/tmp",
    local_path: str = LOCAL_MODEL_PATH,
) -> tuple[Path, str]:
    """The script to run, patched to a local model copy when that is possible and useful."""
    script = Path(root) / "start-llm.sh"
    try:
        text = script.read_text(encoding="utf-8")
    except OSError:
        return script, "unreadable"
    patched = patch_model_script(text, local_path)
    if not patched:
        print("ALEX_LLM_MODEL_COPY=pattern_missing", flush=True)
        print("ALEX_LLM_FALLBACK=mmap_over_volume reason=pattern_missing", flush=True)
        return script, "pattern_missing"
    try:
        outcome, seconds = copy_model(gguf, local_path, lease_check)
    except LeaseExpired:
        raise
    except OSError as error:
        print("ALEX_LLM_MODEL_COPY=error " + str(error), flush=True)
        print("ALEX_LLM_FALLBACK=mmap_over_volume reason=copy_error", flush=True)
        return script, "copy_error"
    if outcome == "insufficient_space":
        print("ALEX_LLM_MODEL_COPY=insufficient_space", flush=True)
        print("ALEX_LLM_FALLBACK=mmap_over_volume reason=insufficient_space", flush=True)
        return script, outcome
    wrapper = Path(wrapper_dir) / "alex-start-llm-local.sh"
    wrapper.write_text(patched, encoding="utf-8")
    os.chmod(wrapper, 0o755)
    print(f"ALEX_LLM_MODEL_COPY={outcome} seconds={seconds:.1f}", flush=True)
    return wrapper, outcome


def lease_server(port: int, token: str):
    """A write-only heartbeat endpoint authenticated for one compute session.

    ``token`` is derived on the client from a deployment secret and the session's Pod name, so a
    Pod id alone is not an authorization. Only ``POST /heartbeat`` touches the lease: a plain GET
    (a health check, a browser prefetch, a crawler) is refused and cannot extend billing.
    """
    if not token or len(token.encode("utf-8")) < MIN_TOKEN_BYTES:
        raise ValueError("A lease token of at least 32 bytes is required")

    class Lease(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _reply(self, status: int, body: bytes = b"") -> None:
            self.send_response(status)
            if body:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _reject_auth(self) -> None:
            self._reply(401)

        def do_POST(self) -> None:
            supplied = self.headers.get("Authorization", "")
            expected = "Bearer " + token
            if not hmac.compare_digest(supplied.encode(), expected.encode()):
                self._reject_auth()
                return
            if self.path != CONTROL_PATH:
                self._reply(404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._reply(400)
                return
            if length < 0 or length > 1024:
                self._reply(413)
                return
            try:
                if length:
                    self.rfile.read(length)
                touch_lease()
            except OSError:
                # The lease could not be persisted. Do not acknowledge a refresh that did not
                # happen; the Pod will expire instead of billing forever.
                self._reply(503)
                return
            self._reply(200, b'{"ok":true}')

        def do_GET(self) -> None:
            self._reply(405)

        def do_HEAD(self) -> None:
            self._reply(405)

    return ThreadingHTTPServer(("0.0.0.0", port), Lease)


def gateway_server(key, llm_port, port, state=None):
    if len(key) < 32:
        raise ValueError("Gateway key is required")
    state = state if state is not None else {}
    # The closure below captures this name; a declared-but-optional parameter is not narrowed for
    # the type checker across the function boundary, and `.get` on a possible `None` is exactly the
    # kind of failure this guard exists to make impossible.
    lease_state: dict = state

    class Gateway(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, format: str, *args: Any) -> None:
            pass  # Never log Authorization, prompts, paths or upstream bodies.

        def forward(self):
            supplied = self.headers.get("Authorization", "")
            if not hmac.compare_digest(supplied.encode(), ("Bearer " + key).encode()):
                self.send_error(401, "Unauthorized")
                return
            if lease_state.get("expired"):
                # Fail-closed: a Pod whose session stopped proving ownership must not answer, even
                # for an otherwise valid key. 403 (not 503) so this is never read as "loading".
                body = b'{"error":"lease_expired"}'
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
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


LEASED_MARKER = "/tmp/alex-lease-expired"


def mark_lease_lost() -> bool:
    """Remember that this Pod lost its session, so a provider restart does not reload the model.

    The container filesystem survives a restart inside the same Pod: after the runtime exited, a
    real Pod restarted ~4 s later and reused `/tmp/canalla-model.gguf`. A marker in the same place
    therefore stops the restart loop from doing any work. It is written through a temporary file
    and renamed, so a crash mid-write cannot leave a marker that is present but unreadable, and a
    failed write is announced instead of being swallowed.
    """
    temporary = LEASED_MARKER + ".tmp"
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write(str(time.time()))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, LEASED_MARKER)
        return True
    except OSError as error:
        print("ALEX_LLM_LEASE_MARKER_FAILED=" + str(error), flush=True)
        return False


def lease_lost_recently(window: float | None = None) -> bool:
    """Whether this container already lost its session.

    No time window: a *new* session creates a *new* Pod with a fresh `/tmp`, so the only way to
    meet this marker is the same container restarting. The old one-hour window meant a restart
    after a long outage would happily reload a 20 GB model for a session that no longer exists.
    """
    try:
        lost_at = float(Path(LEASED_MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if window is None:
        return True
    return time.time() - lost_at <= window


def _stop_model(model_process, *, grace: float = 15.0, sleep=time.sleep) -> str:
    """Stop exactly the process group this runtime started, and confirm it is gone.

    A bare SIGTERM is a request, not a result: llama.cpp can be inside a long CUDA operation and
    keep holding 21 GB of VRAM while a session that no longer exists is parked. The wait is
    bounded and the last resort is SIGKILL of that same group. Never a kill-by-name.
    """
    if model_process is None:
        return "none"
    try:
        os.killpg(os.getpgid(model_process.pid), 15)
    except (OSError, ProcessLookupError, AttributeError):
        try:
            model_process.terminate()
        except OSError:
            pass
    poll = getattr(model_process, "poll", None)
    if not callable(poll):
        return "signalled"
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        if poll() is not None:
            return "terminated"
        sleep(0.5)
    try:
        os.killpg(os.getpgid(model_process.pid), 9)
    except (OSError, ProcessLookupError, AttributeError):
        try:
            model_process.kill()
        except OSError:
            pass
    return "killed"


def park_for_lease(state: dict, *, model_process=None, sleep=time.sleep, phase=None, max_seconds=6 * 3600):
    """The lease is gone: refuse inference, release the GPU, and stay truthfully visible.

    Exiting here was a defect, not a stop. A real paid Pod was observed restarting about four
    seconds after the runtime returned, reloading the model and reaching `ready` again inside six
    seconds, so the provider kept billing and the Pod looked healthy. Parking keeps one stable,
    observable phase for the backend and the independent watchdog to act on, and stops the model
    process so the GPU is not held by an unauthorized session.
    """
    state["expired"] = True
    mark_lease_lost()
    outcome = _stop_model(model_process, sleep=sleep)
    print("ALEX_LLM_MODEL_STOPPED=" + outcome, flush=True)
    if phase:
        phase("lease_expired")
    deadline = time.monotonic() + max_seconds
    while time.monotonic() < deadline:
        if phase:
            phase("lease_expired")
        sleep(15)


def main():
    import fcntl  # Linux container only; local gateway tests do not execute main.

    def phase(value):
        print("ALEX_LLM_PHASE=" + value, flush=True)

    key = os.environ["ALEX_GATEWAY_KEY"]
    lease_token = os.environ["ALEX_LEASE_TOKEN"]
    port = int(os.environ.get("ALEX_LLM_PORT", "8080"))
    gateway_port = int(os.environ.get("ALEX_GATEWAY_PORT", "9000"))
    heartbeat_port = int(os.environ.get("ALEX_HEARTBEAT_PORT", "9001"))
    lease_timeout = float(os.environ.get("ALEX_LEASE_TIMEOUT", "900"))
    lease_grace = float(os.environ.get("ALEX_LEASE_GRACE", str(DEFAULT_GRACE_SECONDS)))
    model = os.environ["ALEX_LLM_MODEL"]
    timeout = int(os.environ.get("ALEX_STARTUP_TIMEOUT", "900"))
    started_monotonic = time.monotonic()
    root = model_root()
    gguf = model_path(root)
    # Shared with the gateway handler: one flag turns every inference request into a 403, so a
    # session that cannot prove ownership never gets an answer even with the right key.
    lease_state: dict = {}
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
        server = gateway_server(key, port, gateway_port, lease_state)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        lease = lease_server(heartbeat_port, lease_token)
        threading.Thread(target=lease.serve_forever, daemon=True).start()
        # Establish the initial timestamp. If this write fails the lease stays unreadable, which
        # lease_remaining() treats as expired; the grace window below is the only reprieve.
        try:
            touch_lease()
        except OSError as error:
            print("ALEX_LLM_LEASE_UNWRITABLE=" + str(error), flush=True)
        if lease_lost_recently():
            # This container already lost its session and the provider restarted it. Do not load
            # a model for a session that is gone: park immediately and stay observable.
            print("ALEX_LLM_LEASE_EXPIRED_RESTART", flush=True)
            park_for_lease(lease_state, model_process=None, phase=phase)
            return
        model_process = None
        if model_state(port, model) == "absent":
            phase("starting_llm")
            environment = {name: value for name, value in os.environ.items() if name != "ALEX_GATEWAY_KEY"}

            def copy_lease_expired() -> bool:
                # A copy is startup work, not a ready Pod: the same bounded grace applies, so a
                # client that vanishes mid-copy cannot keep 20 GB of reads billing forever.
                return must_exit_for_lease(
                    lease_remaining(timeout=lease_timeout),
                    False,
                    time.monotonic() - started_monotonic,
                    lease_grace,
                )

            try:
                script, copy_outcome = prepare_start_script(root, gguf, lease_check=copy_lease_expired)
            except LeaseExpired:
                print("ALEX_LLM_LEASE_EXPIRED", flush=True)
                park_for_lease(lease_state, model_process=None, phase=phase)
                return
            # `insufficient_space` / `copy_error` / `pattern_missing` still launch the original
            # script: the volume path works, it is only slow, and refusing to start would waste
            # the Pod entirely. The phase says so, so a slow start is never mistaken for a normal
            # one, and `ALEX_LLM_FALLBACK` names the reason in the log.
            phase("copying_model" if copy_outcome in {"copied", "reuse"} else "starting_llm_slow")
            with open("/tmp/alex-llm-start.log", "ab") as log:
                model_process = subprocess.Popen(
                    ["bash", str(script)], stdout=log, stderr=log, env=environment
                )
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
                # The lease is enforced in *every* phase, not only after `ready`. During the
                # initial connection window a missing heartbeat is expected, so enforcement
                # starts after a bounded grace period; after readiness it is immediate.
                if must_exit_for_lease(
                    lease_remaining(timeout=lease_timeout),
                    ready,
                    time.monotonic() - started_monotonic,
                    lease_grace,
                ):
                    print("ALEX_LLM_LEASE_EXPIRED", flush=True)
                    park_for_lease(lease_state, model_process=model_process, phase=phase)
                    return
                if state == "ready":
                    if not ready:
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
