"""Prove the host-loss harness itself, for free, before a paid Pod is created.

The paid failures were not caused by the model: the harness could not kill the host it thought it
killed, and it treated an unreadable backend as an offline host. This script starts the real product
backend with the deterministic mock provider (no GPU, no network), pairs the real host loop, kills
the process tree, waits for the product to report OFFLINE, restarts the host and waits for ONLINE.

A LIVE host-loss scenario is refused unless this passes.

    python artifacts/acceptance-127/live/preflight_host_loss.py
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

import httpx

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "apps" / "backend"))

import live_p0_acceptance as harness  # noqa: E402

PY = REPO / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
PORT = 8011
API = f"http://127.0.0.1:{PORT}"
DATA = REPO / "artifacts" / "private" / "preflight-data"
LOG = HERE / "preflight-backend.log"
OUT = HERE / "preflight-host-loss.json"
DETACHED = 0x00000008 | 0x00000200


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stop_backend(process: subprocess.Popen) -> None:
    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)


def start_backend() -> subprocess.Popen:
    shutil.rmtree(DATA, ignore_errors=True)
    for part in ("data", "documents", "models/embeddings", "logs", "runtime"):
        (DATA / part).mkdir(parents=True, exist_ok=True)
    environment = {
        **os.environ,
        "PYTHONPATH": str(REPO / "apps" / "backend"),
        "ALEX_LLM_DATA_DIR": str(DATA),
        "ALEX_AI_MODE": "direct",
        "LLM_PROVIDER": "mock",
        "LLM_CONTEXT_WINDOW": "32768",
        "JWT_SECRET": "preflight-host-loss-0123456789abcdef",
        "ALEX_BACKEND_HOST": "127.0.0.1",
        "ALEX_BACKEND_OWNED": "0",
        "APP_ENV": "development",
    }
    log = LOG.open("a", encoding="utf-8")
    migrated = subprocess.run(
        [str(PY), "-c", "from app.runtime_entry import migrate; migrate()"],
        cwd=str(REPO / "apps" / "backend"),
        env=environment,
        capture_output=True,
        text=True,
    )
    if migrated.returncode != 0:
        log.write(migrated.stdout + migrated.stderr)
        log.flush()
        raise SystemExit(f"preflight migration failed: {migrated.returncode}")
    process = subprocess.Popen(
        [
            str(PY),
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
            "--log-level",
            "warning",
        ],
        cwd=str(REPO / "apps" / "backend"),
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=DETACHED,
        close_fds=True,
    )
    deadline = time.time() + 90
    while time.time() < deadline:
        try:
            with httpx.Client(timeout=2) as client:
                if client.get(f"{API}/health").status_code == 200:
                    return process
        except Exception:  # noqa: BLE001
            pass
        time.sleep(2)
    raise SystemExit("preflight backend did not become healthy")


def wait_state(http: httpx.Client, wanted: str, seconds: float) -> tuple[str, float]:
    started = time.time()
    state = harness.UNKNOWN
    while time.time() - started < seconds:
        state = harness.host_state(http)
        if state == wanted:
            break
        time.sleep(1)
    return state, round(time.time() - started, 1)


def main() -> int:
    harness.API = API
    harness.PRIVATE = REPO / "artifacts" / "private" / "preflight"
    harness.PRIVATE.mkdir(parents=True, exist_ok=True)
    report: dict = {"started_at": now(), "api": API, "provider": "mock", "stages": [], "ok": False}

    def stage(name: str, **detail) -> None:
        report["stages"].append({"stage": name, "at": now(), **detail})
        OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"stage": name, **detail}, ensure_ascii=False), flush=True)

    backend = start_backend()
    host = None
    try:
        http = harness.login()
        root = REPO / "artifacts" / "private" / "preflight-workspace"
        root.mkdir(parents=True, exist_ok=True)
        harness.set_workspace(http, root)

        host = harness.start_host()
        state, seconds = wait_state(http, harness.ONLINE, 90)
        stage("online", state=state, seconds=seconds, pid=host.pid, host_processes=harness.host_processes())
        if state != harness.ONLINE:
            return 1

        killed = harness.stop_host(host)
        state, seconds = wait_state(http, harness.OFFLINE, 120)
        stage(
            "offline",
            state=state,
            seconds=seconds,
            processes_gone=killed,
            remaining_processes=harness.host_processes(),
            launcher_alive=harness.pid_alive(host.pid),
        )
        if not killed or state != harness.OFFLINE or harness.host_processes():
            return 1

        restarted = harness.start_host()
        state, seconds = wait_state(http, harness.ONLINE, 90)
        stage("reonline", state=state, seconds=seconds, pid=restarted.pid)
        if state != harness.ONLINE:
            return 1
        harness.stop_host(restarted)
        report["ok"] = True
        return 0
    finally:
        if host is not None:
            try:
                harness.stop_host(host)
            except Exception:  # noqa: BLE001
                pass
        # Any host left by a failed middle stage is still this repository's test host.
        for pid in harness.host_processes():
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
        stop_backend(backend)
        report["finished_at"] = now()
        OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"ok": report["ok"], "evidence": str(OUT)}, ensure_ascii=False))


if __name__ == "__main__":
    raise SystemExit(main())
