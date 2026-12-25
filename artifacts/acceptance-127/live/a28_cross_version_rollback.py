"""A28 — a real cross-version rollback with the packaged Windows binaries.

The earlier A28 proved that the *same* sidecar can restore a backup. It never switched application
versions, which is what a rollback actually is. This test:

1. extracts the real 1.2.11 and 1.2.12 payloads from their installers (no installer is executed, so
   the owner's installation and its registry entries are untouched);
2. creates real user state through the 1.2.11 sidecar's HTTP API and a document in the data root;
3. creates and verifies a backup through the product's own API;
4. starts the **1.2.12 sidecar** on the same data root (the upgrade), verifies its identity and data;
5. mutates the state, then runs the **1.2.11 sidecar's** one-shot restore (the rollback);
6. starts 1.2.11 again and checks the content, `PRAGMA integrity_check` and `foreign_key_check`;
7. re-upgrades to 1.2.12 and checks the same content once more.

Not a VM, not a source-tree simulation: the executables come from the shipped installers.

    python artifacts/acceptance-127/live/a28_cross_version_rollback.py
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
OUT = HERE / os.environ.get("A28_OUT", "a28-cross-version-rollback.json")
OLDER = os.environ.get("A28_OLDER", "1.2.11")
NEWER = os.environ.get("A28_NEWER", "1.2.12")
SEVEN = REPO / "artifacts" / "private" / "tools" / "7zip" / "7z.exe"
BUNDLE = REPO / "apps" / "desktop" / "src-tauri" / "target" / "release" / "bundle" / "nsis"
INSTALLERS = {
    "1.2.11": REPO / "artifacts" / "private" / "download-1.2.11" / "Canalla.LLM_1.2.11_x64-setup.exe",
    "1.2.12": BUNDLE / "Canalla LLM_1.2.12_x64-setup.exe",
    "1.2.13": BUNDLE / "Canalla LLM_1.2.13_x64-setup.exe",
    "1.2.14": BUNDLE / "Canalla LLM_1.2.14_x64-setup.exe",
    "1.2.15": BUNDLE / "Canalla LLM_1.2.15_x64-setup.exe",
    "1.2.16": BUNDLE / "Canalla LLM_1.2.16_x64-setup.exe",
    "1.2.17": BUNDLE / "Canalla LLM_1.2.17_x64-setup.exe",
}
MARKER = "CANALLA-A28-CROSS-VERSION-MARKER"
EMAIL_BEFORE = "a28-before@example.com"
EMAIL_AFTER = "a28-after@example.com"
PASSWORD = "a28-password-123"
JWT = "a28-" + "x" * 60


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def call(port: int, path: str, *, method: str = "GET", payload: dict | None = None, token: str = ""):
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json", "User-Agent": "canalla-llm/a28"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=body, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw or b"{}")
        except ValueError:
            return error.code, {"raw": raw[:200].decode("utf-8", "replace")}


def extract(version: str, target: Path) -> dict:
    installer = INSTALLERS[version]
    if not installer.is_file():
        raise SystemExit(f"installer missing: {installer}")
    target.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(
        [str(SEVEN), "x", "-y", f"-o{target}", str(installer)],
        capture_output=True,
        text=True,
        timeout=600,
    )
    sidecar = target / "sidecar" / "alex-backend" / "alex-backend.exe"
    desktop = target / "alex-llm.exe"
    return {
        "installer": str(installer),
        "installer_bytes": installer.stat().st_size,
        "extracted": str(target),
        "returncode": completed.returncode,
        "sidecar": str(sidecar),
        "sidecar_bytes": sidecar.stat().st_size if sidecar.is_file() else 0,
        "desktop": str(desktop),
        "desktop_bytes": desktop.stat().st_size if desktop.is_file() else 0,
    }


class Server:
    def __init__(self, exe: Path, data: Path, version: str):
        self.exe = exe
        self.data = data
        self.version = version
        self.port = free_port()
        self.process: subprocess.Popen | None = None
        self.log = data.parent / f"sidecar-{version}-{self.port}.log"

    def start(self, timeout: float = 120.0) -> dict:
        environment = {
            **os.environ,
            "ALEX_LLM_DATA_DIR": str(self.data),
            "ALEX_BACKEND_PORT": str(self.port),
            "ALEX_BACKEND_HOST": "127.0.0.1",
            "ALEX_AI_MODE": "direct",
            "LLM_PROVIDER": "mock",
            "JWT_SECRET": JWT,
            "APP_ENV": "production",
        }
        handle = self.log.open("ab")
        self.process = subprocess.Popen(
            [str(self.exe)],
            cwd=str(self.exe.parent),
            env=environment,
            stdout=handle,
            stderr=subprocess.STDOUT,
            creationflags=0x00000208,
        )
        deadline = time.monotonic() + timeout
        last: dict = {}
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            try:
                status, body = call(self.port, "/health")
            except OSError:
                status, body = 0, {}
            if status == 200 and body.get("status") == "ok":
                return {"started": True, "health": body, "seconds": round(timeout - (deadline - time.monotonic()), 1)}
            last = body
            time.sleep(0.5)
        return {
            "started": False,
            "returncode": self.process.poll(),
            "log_tail": self.log.read_text(encoding="utf-8", errors="replace")[-1500:]
            if self.log.is_file()
            else "",
            "last": last,
        }

    def stop(self) -> int | None:
        if self.process is None:
            return None
        self.process.terminate()
        try:
            self.process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=10)
        return self.process.returncode


def rows(data: Path) -> dict:
    path = data / "data" / "alex.db"
    if not path.is_file():
        return {}
    db = sqlite3.connect(path)
    try:
        counts = {}
        for table in ("users", "chats", "projects", "messages", "memories", "local_tasks"):
            try:
                counts[table] = db.execute(f"select count(*) from {table}").fetchone()[0]
            except sqlite3.Error:
                counts[table] = None
        emails = sorted(row[0] for row in db.execute("select email from users"))
        integrity = db.execute("pragma integrity_check").fetchone()[0]
        foreign = [row for row in db.execute("pragma foreign_key_check")]
        revision = None
        try:
            revision = db.execute("select version_num from alembic_version").fetchone()[0]
        except sqlite3.Error:
            pass
    finally:
        # An open SQLite handle on Windows keeps the file locked and made the one-shot restore fail
        # with PermissionError during the swap. Every reader must close before the binary switches.
        db.close()
    return {
        "counts": counts,
        "emails": emails,
        "integrity": integrity,
        "foreign_key_violations": len(foreign),
        "alembic": revision,
    }


def baseline(content: str) -> str:
    return json.dumps(content, ensure_ascii=False, sort_keys=True)


def main() -> int:
    if not SEVEN.is_file():
        raise SystemExit(f"7z is required to extract the installers: {SEVEN}")
    base = Path(tempfile.mkdtemp(prefix="canalla-a28-cross-"))
    data = base / "data-root"
    evidence: dict = {
        "at": now(),
        "method": (
            "packaged payload extraction + the shipped sidecar executables; no installer is run, so "
            "the owner's installation and registry entries are untouched"
        ),
        "base": str(base),
        "steps": [],
        "versions": {},
    }
    ok = True
    try:
        for version, folder in ((OLDER, base / f"app-{OLDER}"), (NEWER, base / f"app-{NEWER}")):
            evidence["versions"][version] = extract(version, folder)
        exe11 = Path(evidence["versions"][OLDER]["sidecar"])
        exe12 = Path(evidence["versions"][NEWER]["sidecar"])
        data.mkdir(parents=True)

        # 1. The previous version creates the real data layout and user state.
        first = Server(exe11, data, OLDER)
        start = first.start()
        evidence["steps"].append({"step": "start_1.2.11", **{k: start.get(k) for k in ("started", "seconds")},
                                  "health_version": (start.get("health") or {}).get("version")})
        if not start.get("started"):
            raise SystemExit(f"1.2.11 did not start: {start}")
        status, registered = call(
            first.port, "/auth/register", method="POST",
            payload={"email": EMAIL_BEFORE, "password": PASSWORD},
        )
        token = str(registered.get("access_token") or "")
        status_project, project = call(
            first.port, "/projects", method="POST", token=token,
            payload={"name": "A28 Project", "description": "cross-version state"},
        )
        status_chat, chat = call(first.port, "/chats", method="POST", token=token, payload={})
        documents = data / "documents"
        documents.mkdir(exist_ok=True)
        marker = documents / "a28-marker.txt"
        marker.write_text(MARKER, encoding="utf-8")
        before = rows(data)
        evidence["steps"].append(
            {
                "step": "state_before",
                "register": status,
                "project": status_project,
                "chat": status_chat,
                "rows": before,
                "marker": marker.read_text(encoding="utf-8"),
            }
        )

        # 2. A verified backup through the product's own API.
        status_backup, backup = call(
            first.port, "/backup", method="POST", token=token, payload={"label": "a28-pre-upgrade"}
        )
        backup_id = str(backup.get("id") or "")
        status_verify, verified = call(
            first.port, "/backup/verify", method="POST", token=token, payload={"backup_id": backup_id}
        )
        evidence["steps"].append(
            {"step": "backup", "create": status_backup, "id": backup_id, "verify": status_verify,
             "verified": verified}
        )
        if not backup_id or status_verify != 200:
            raise SystemExit("a verified backup is required before the upgrade")
        stop_code = first.stop()
        evidence["steps"].append({"step": "stop_1.2.11", "returncode": stop_code})

        # 3. Upgrade: the 1.2.12 sidecar opens the same data root.
        upgraded = Server(exe12, data, NEWER)
        start = upgraded.start()
        health = start.get("health") or {}
        upgrade_version = health.get("version")
        after_upgrade = rows(data)
        evidence["steps"].append(
            {
                "step": "upgrade_1.2.12",
                "started": start.get("started"),
                "health_version": health.get("version"),
                "build": health.get("build"),
                "rows": after_upgrade,
            }
        )
        if not start.get("started") or upgrade_version != NEWER:
            raise SystemExit(f"the upgrade did not serve 1.2.12: {start}")
        status, login = call(
            upgraded.port, "/auth/login", method="POST",
            payload={"email": EMAIL_BEFORE, "password": PASSWORD},
        )
        token12 = str(login.get("access_token") or "")
        _, projects12 = call(upgraded.port, "/projects", token=token12)
        _, chats12 = call(upgraded.port, "/chats", token=token12)
        # 4. Mutate after the upgrade, so the rollback has something real to undo.
        call(upgraded.port, "/auth/register", method="POST",
             payload={"email": EMAIL_AFTER, "password": PASSWORD})
        marker.unlink()
        (documents / "after-upgrade.txt").write_text("MUTATION", encoding="utf-8")
        mutated = rows(data)
        upgraded.stop()
        # Windows releases the sidecar's SQLite handles asynchronously after exit.
        time.sleep(1.5)
        evidence["steps"].append(
            {
                "step": "mutated_after_upgrade",
                "login": status,
                "project_visible": len(projects12) if isinstance(projects12, list) else projects12,
                "chat_visible": len(chats12) if isinstance(chats12, list) else chats12,
                "rows": mutated,
                "marker_exists": marker.is_file(),
            }
        )

        # 5. Rollback: the 1.2.11 sidecar restores the verified backup, then serves again.
        environment = {
            **os.environ,
            "ALEX_LLM_DATA_DIR": str(data),
            "JWT_SECRET": JWT,
            "ALEX_AI_MODE": "direct",
            "LLM_PROVIDER": "mock",
        }
        restore = subprocess.run(
            [str(exe11), "--restore-backup", str(backup.get("path") or backup_id)],
            cwd=str(exe11.parent),
            env=environment,
            capture_output=True,
            text=True,
            timeout=300,
            creationflags=0x00000208,
        )
        result_file = data / "runtime" / "backup-restore.json"
        restore_result = (
            json.loads(result_file.read_text(encoding="utf-8")) if result_file.is_file() else {}
        )
        evidence["steps"].append(
            {
                "step": "restore_with_1.2.11",
                "returncode": restore.returncode,
                "stdout": (restore.stdout or "")[-600:],
                "stderr": (restore.stderr or "")[-600:],
                "result": restore_result,
            }
        )
        rolled = Server(exe11, data, OLDER)
        start = rolled.start()
        restored_rows = rows(data)
        restored = {
            "started": start.get("started"),
            "health_version": (start.get("health") or {}).get("version"),
            "marker_restored": marker.is_file() and marker.read_text(encoding="utf-8") == MARKER,
            "mutation_gone": not (documents / "after-upgrade.txt").is_file(),
            "rows": restored_rows,
        }
        status, login_old = call(
            rolled.port, "/auth/login", method="POST",
            payload={"email": EMAIL_BEFORE, "password": PASSWORD},
        )
        token_old = str(login_old.get("access_token") or "")
        _, projects_old = call(rolled.port, "/projects", token=token_old)
        _, chats_old = call(rolled.port, "/chats", token=token_old)
        restored["login"] = status
        restored["project_visible"] = len(projects_old) if isinstance(projects_old, list) else projects_old
        restored["chat_visible"] = len(chats_old) if isinstance(chats_old, list) else chats_old
        rolled.stop()
        evidence["steps"].append({"step": "rolled_back_1.2.11", **restored})

        # 6. Re-upgrade and check the same content.
        again = Server(exe12, data, NEWER)
        start = again.start()
        again_rows = rows(data)
        again.stop()
        evidence["steps"].append(
            {
                "step": "re_upgrade_1.2.12",
                "started": start.get("started"),
                "health_version": (start.get("health") or {}).get("version"),
                "rows": again_rows,
            }
        )

        before_key = {k: before.get(k) for k in ("emails", "alembic")}
        restored_key = {k: restored_rows.get(k) for k in ("emails", "alembic")}
        again_key = {k: again_rows.get(k) for k in ("emails", "alembic")}
        checks = {
            "upgrade_served_newer": upgrade_version == NEWER,
            "state_survived_upgrade": after_upgrade.get("emails") == before.get("emails"),
            "rollback_served_older": restored.get("health_version") == OLDER,
            "restore_returncode_zero": restore.returncode == 0,
            "marker_restored": restored.get("marker_restored") is True,
            "mutation_gone": restored.get("mutation_gone") is True,
            "rollback_state_equals_before": restored_key == before_key,
            "rollback_integrity_ok": restored_rows.get("integrity") == "ok",
            "rollback_foreign_keys_clean": restored_rows.get("foreign_key_violations") == 0,
            "reupgrade_served_newer": evidence["steps"][-1].get("health_version") == NEWER,
            "state_after_reupgrade_equals_before": again_key == before_key,
            "project_and_chat_visible_after_rollback": bool(
                restored.get("project_visible") and restored.get("chat_visible")
            ),
        }
        evidence["checks"] = checks
        ok = all(checks.values())
    except SystemExit as error:
        evidence["error"] = str(error)
        ok = False
    finally:
        evidence["finished_at"] = now()
        evidence["verdict"] = "PASS" if ok else "FAIL"
        OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: v for k, v in evidence.items() if k != "steps"}, ensure_ascii=False, indent=1))
        shutil.rmtree(base, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
