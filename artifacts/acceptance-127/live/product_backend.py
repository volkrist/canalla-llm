"""Run the product backend against the live Pod in static direct mode.

This is the product's own backend, tools and orchestrator; only the transport target is pinned to
the Pod the session keeper created, so one paid GPU serves the whole acceptance instead of the
backend creating a second Pod. The model key is read from the private session file and passed in
the environment, never printed.

    python artifacts/acceptance-127/live/product_backend.py start|stop|status
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
PY = REPO / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
SESSION = REPO / "artifacts" / "private" / "session.json"
DATA = REPO / "artifacts" / "private" / "backend-data"
PIDFILE = REPO / "artifacts" / "private" / "backend.pid"
LEASE_ENV = REPO / "artifacts" / "private" / "lease-controller.env"
LOG = HERE / "product-backend.log"
PORT = 8010
DETACHED = 0x00000008 | 0x00000200
INSTALLED = (
    pathlib.Path(os.environ.get("LOCALAPPDATA", ""))
    / "Programs"
    / "Canalla LLM"
    / "sidecar"
    / "alex-backend"
    / "alex-backend.exe"
)


def installed_mode() -> bool:
    """Run the acceptance against the *installed* sidecar, not the source checkout.

    The directive requires at least one real task to be executed by the packaged build that ships
    to a user. The packaged entry (`app.runtime_entry`) performs its own migration, including the
    verified pre-upgrade backup, so the source-side migration step is skipped in that mode.
    """
    return os.environ.get("ALEX_LIVE_BACKEND", "").strip().lower() == "installed"


def lease_guard() -> dict:
    """A26: announce the Pod to the controller that outlives this computer.

    The token is read from the private file, never from the repository, and never printed. Without
    it the session still runs, but only the in-Pod lease protects the money; the LIVE run is not
    allowed to be that alone.
    """
    if not LEASE_ENV.is_file():
        return {}
    token = ""
    for line in LEASE_ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith("CANALLA_LEASE_TOKEN="):
            token = line.split("=", 1)[1].strip()
    if len(token) < 32:
        return {}
    return {
        "LEASE_CONTROLLER_URL": "https://gateway.12testers.store/lease",
        "LEASE_CONTROLLER_TOKEN": token,
        "LEASE_CONTROLLER_TTL_SECONDS": "300",
        "LEASE_GUARD_REQUIRED": "true",
    }


def session() -> dict:
    return json.loads(SESSION.read_text(encoding="utf-8"))


def alive() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1.5) as response:
            return response.status == 200
    except Exception:  # noqa: BLE001
        return False


def start() -> int:
    data = session()
    # Preflight the model endpoint before the backend is told to use it. A task started against an
    # unreachable or unauthorised Pod burns planner turns to discover what one request answers.
    import live_session

    ready, status, reason = live_session.models_ready(data["pod_id"], data["llm_api_key"])
    if not ready:
        print(json.dumps({"started": False, "preflight": reason, "status": status}))
        return 5
    for part in ("data", "documents", "models/embeddings", "logs", "runtime"):
        (DATA / part).mkdir(parents=True, exist_ok=True)
    environment = {
        **os.environ,
        "PYTHONPATH": str(REPO / "apps" / "backend"),
        "ALEX_LLM_DATA_DIR": str(DATA),
        "ALEX_AI_MODE": "direct",
        "LLM_PROVIDER": "llamacpp",
        "LLM_CONNECTION_MODE": "static",
        "LLM_BASE_URL": data["base_url"],
        "LLM_API_KEY": data["llm_api_key"],
        "LLM_MODEL": "orcarouter-qwen38-27b-q5km",
        "LLM_CONTEXT_WINDOW": "32768",
        "JWT_SECRET": "product-backend-live-0123456789abcdef0123456789abcdef",
        "ALEX_BACKEND_HOST": "127.0.0.1",
        "ALEX_BACKEND_OWNED": "0",
        "ALEX_BROWSER_LOCAL": "1",
        "APP_ENV": "development",
        **lease_guard(),
    }
    # A fresh data root has no schema yet. Migrating here (not inside the server) keeps a failed
    # migration out of the acceptance: the backend either starts on a real schema or does not start.
    if installed_mode():
        if not INSTALLED.is_file():
            print(json.dumps({"started": False, "error": "installed_sidecar_missing", "path": str(INSTALLED)}))
            return 7
        environment.pop("PYTHONPATH", None)
        environment["ALEX_RUNTIME_MODE"] = "packaged"
        environment["ALEX_BACKEND_PORT"] = str(PORT)
        command = [str(INSTALLED)]
        working = str(INSTALLED.parent)
    else:
        migrated = subprocess.run(
            [str(PY), "-c", "from app.runtime_entry import migrate; migrate()"],
            cwd=str(REPO / "apps" / "backend"),
            env=environment,
            capture_output=True,
            text=True,
        )
        if migrated.returncode != 0:
            print(json.dumps({
                "started": False,
                "migrate_exit": migrated.returncode,
                "stderr": (migrated.stderr or "")[-600:],
                "stdout": (migrated.stdout or "")[-300:],
            }))
            return 6
        environment["ALEX_BACKEND_PORT"] = str(PORT)
        command = [
            str(PY),
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
            "--log-level",
            "info",
        ]
        working = str(REPO / "apps" / "backend")
    log = LOG.open("a", encoding="utf-8")
    process = subprocess.Popen(
        command,
        cwd=working,
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=DETACHED,
        close_fds=True,
    )
    PIDFILE.write_text(str(process.pid), encoding="utf-8")
    for _ in range(45):
        if alive():
            print(json.dumps({"started": True, "pid": process.pid, "port": PORT, "at": datetime.now(timezone.utc).isoformat()}))
            return 0
        time.sleep(2)
    print(json.dumps({"started": False, "pid": process.pid, "log": str(LOG)}))
    return 3


def stop() -> int:
    pid = int(PIDFILE.read_text(encoding="utf-8")) if PIDFILE.is_file() else 0
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
    print(json.dumps({"stopped": pid}))
    return 0


def status() -> int:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=8) as response:
            print(response.read(2000).decode("utf-8", "replace"))
        return 0
    except Exception as error:  # noqa: BLE001
        print(json.dumps({"alive": False, "error": type(error).__name__}))
        return 3


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    sys.exit({"start": start, "stop": stop, "status": status}[command]())
