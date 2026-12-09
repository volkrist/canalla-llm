"""Prove that a saved permission survives a real backend restart.

The previous evidence said `persisted_after_restart: false`. SQLite is durable, but the workspace
key and the category rules changed between releases, so the claim needs a process restart, not a
second DB session in the same process. This runs the real backend with the mock provider, saves a
rule through the product code, restarts the process and checks both the API listing and the rule
resolver.

    python artifacts/acceptance-127/live/preflight_permissions.py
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
PY = REPO / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
PORT = 8012
API = f"http://127.0.0.1:{PORT}"
DATA = REPO / "artifacts" / "private" / "preflight-permissions-data"
WORKSPACE = REPO / "artifacts" / "private" / "preflight-permissions-workspace"
LOG = HERE / "preflight-permissions-backend.log"
OUT = HERE / "preflight-permissions.json"
DETACHED = 0x00000008 | 0x00000200
EMAIL = "preflight-permissions@example.com"
PASSWORD = "preflight-password-0123456789"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def environment() -> dict:
    return {
        **os.environ,
        "PYTHONPATH": str(REPO / "apps" / "backend"),
        "ALEX_LLM_DATA_DIR": str(DATA),
        "ALEX_AI_MODE": "direct",
        "LLM_PROVIDER": "mock",
        "LLM_CONTEXT_WINDOW": "32768",
        "JWT_SECRET": "preflight-permissions-0123456789",
        "ALEX_BACKEND_HOST": "127.0.0.1",
        "ALEX_BACKEND_OWNED": "0",
        "APP_ENV": "development",
    }


def start_backend() -> subprocess.Popen:
    log = LOG.open("a", encoding="utf-8")
    process = subprocess.Popen(
        [str(PY), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT), "--log-level", "warning"],
        cwd=str(REPO / "apps" / "backend"),
        env=environment(),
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
    raise SystemExit("permissions backend did not become healthy")


def stop(process: subprocess.Popen) -> None:
    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)


def login() -> httpx.Client:
    http = httpx.Client(base_url=API, timeout=30)
    http.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    token.raise_for_status()
    http.headers["Authorization"] = f"Bearer {token.json()['access_token']}"
    return http


def remember_rule(workspace: str) -> str:
    """Insert the rule through the product's own `permissions.remember`."""
    script = (
        "import os, sqlite3\n"
        "from app.database import SessionLocal\n"
        "from app.models import User\n"
        "from app.tools import permissions\n"
        "db = SessionLocal()\n"
        "user = db.query(User).filter(User.email == %r).one()\n"
        "row = permissions.remember(db, user_id=user.id, workspace=%r, tool_name='write_file', kind='tool')\n"
        "print(row.id if row else '')\n" % (EMAIL, workspace)
    )
    completed = subprocess.run(
        [str(PY), "-c", script],
        cwd=str(REPO / "apps" / "backend"),
        env=environment(),
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise SystemExit(completed.stderr[-800:])
    return completed.stdout.strip()


def resolver_sees_rule(workspace: str) -> bool:
    script = (
        "from app.database import SessionLocal\n"
        "from app.models import User\n"
        "from app.tools import permissions\n"
        "from app.tools.contracts import ToolDefinition, RiskLevel\n"
        "db = SessionLocal()\n"
        "user = db.query(User).filter(User.email == %r).one()\n"
        "definition = ToolDefinition('write_file', 'write', {}, 'local_fs', RiskLevel.NORMAL_CHANGE, 'free', 60, 'local_device')\n"
        "rule = permissions.covering_rule(db, user_id=user.id, workspace=%r, definition=definition)\n"
        "print('yes' if rule else 'no')\n" % (EMAIL, workspace)
    )
    completed = subprocess.run(
        [str(PY), "-c", script],
        cwd=str(REPO / "apps" / "backend"),
        env=environment(),
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise SystemExit(completed.stderr[-800:])
    return completed.stdout.strip() == "yes"


def main() -> int:
    shutil.rmtree(DATA, ignore_errors=True)
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    (WORKSPACE / "seed.txt").write_text("seed\n", encoding="utf-8")
    report: dict = {"at": now(), "api": API, "provider": "mock", "steps": [], "ok": False}
    if not (DATA / "data" / "alex.db").is_file():
        (DATA / "data").mkdir(parents=True, exist_ok=True)
        migrated = subprocess.run(
            [str(PY), "-c", "from app.runtime_entry import migrate; migrate()"],
            cwd=str(REPO / "apps" / "backend"),
            env=environment(),
            capture_output=True,
            text=True,
        )
        if migrated.returncode != 0:
            raise SystemExit(migrated.stderr[-800:])

    first = start_backend()
    try:
        http = login()
        prefs = http.get("/tools/preferences").json()
        prefs["workspace_roots"] = [str(WORKSPACE)]
        prefs["access_mode"] = "workspace"
        prefs["autonomy_mode"] = "trusted"
        http.put("/tools/preferences", json=prefs).raise_for_status()
        rule_id = remember_rule(str(WORKSPACE))
        listed_before = any(row.get("id") == str(rule_id) for row in http.get("/tools/permissions").json())
        report["steps"].append({"step": "saved", "rule_id": rule_id, "listed": listed_before})
        if not rule_id or not listed_before:
            return 1
    finally:
        stop(first)
        time.sleep(3)

    second = start_backend()
    try:
        http = login()
        rows = http.get("/tools/permissions").json()
        listed_after = any(row.get("id") == str(rule_id) for row in rows)
        resolved = resolver_sees_rule(str(WORKSPACE))
        report["steps"].append(
            {"step": "after_restart", "listed": listed_after, "resolver": resolved, "rules": len(rows)}
        )
        report["ok"] = bool(listed_after and resolved)
        return 0 if report["ok"] else 1
    finally:
        stop(second)
        report["finished_at"] = now()
        OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"ok": report["ok"], "evidence": str(OUT)}, ensure_ascii=False))


if __name__ == "__main__":
    raise SystemExit(main())
