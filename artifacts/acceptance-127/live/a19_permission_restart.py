"""A19 — the saved-permission store, exercised through the packaged sidecar across restarts.

What a unit test cannot show is that the *installed* backend reads and revokes the same rules after
it is restarted. This starts the packaged 1.2.12 sidecar on an isolated data root, seeds one saved
rule (the row a confirmed dialog creates), reads it through the product API, restarts the sidecar,
reads it again, revokes it through the API, and confirms the revocation survives another restart.

The dialog that *creates* the rule in a real task is covered by the Tauri-window evidence
(`permissions-task-e2e.json`); this closes the restart and revocation half at the packaged level.

    python artifacts/acceptance-127/live/a19_permission_restart.py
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
import uuid
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
OUT = HERE / "a19-permission-restart.json"
SEVEN = REPO / "artifacts" / "private" / "tools" / "7zip" / "7z.exe"
INSTALLER = (
    REPO
    / "apps"
    / "desktop"
    / "src-tauri"
    / "target"
    / "release"
    / "bundle"
    / "nsis"
    / "Canalla LLM_1.2.12_x64-setup.exe"
)
PASSWORD = "a19-password-123"
EMAIL = "a19@example.com"
JWT = "a19-" + "y" * 60


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def call(port: int, path: str, *, method: str = "GET", payload: dict | None = None, token: str = ""):
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json", "User-Agent": "canalla-llm/a19"}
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


class Sidecar:
    def __init__(self, exe: Path, data: Path):
        self.exe = exe
        self.data = data
        self.port = free_port()
        self.process: subprocess.Popen | None = None
        self.log = data.parent / f"sidecar-{self.port}.log"

    def start(self, timeout: float = 120.0) -> dict:
        handle = self.log.open("ab")
        self.process = subprocess.Popen(
            [str(self.exe)],
            cwd=str(self.exe.parent),
            env={
                **os.environ,
                "ALEX_LLM_DATA_DIR": str(self.data),
                "ALEX_BACKEND_PORT": str(self.port),
                "ALEX_BACKEND_HOST": "127.0.0.1",
                "ALEX_AI_MODE": "direct",
                "LLM_PROVIDER": "mock",
                "JWT_SECRET": JWT,
                "APP_ENV": "production",
            },
            stdout=handle,
            stderr=subprocess.STDOUT,
            creationflags=0x00000208,
        )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            try:
                status, body = call(self.port, "/health")
            except OSError:
                status, body = 0, {}
            if status == 200 and body.get("status") == "ok":
                return {"started": True, "health": body}
            time.sleep(0.5)
        return {
            "started": False,
            "returncode": self.process.poll(),
            "log_tail": self.log.read_text(encoding="utf-8", errors="replace")[-1200:]
            if self.log.is_file()
            else "",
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


def rule_in(listed, rule_id: str) -> dict | None:
    rows = listed if isinstance(listed, list) else []
    return next((row for row in rows if isinstance(row, dict) and row.get("id") == rule_id), None)


def main() -> int:
    base = Path(tempfile.mkdtemp(prefix="canalla-a19-"))
    data = base / "data-root"
    evidence: dict = {"at": now(), "method": "packaged 1.2.12 sidecar over an isolated data root",
                      "steps": []}
    ok = False
    try:
        payload = base / "app"
        payload.mkdir(parents=True)
        extracted = subprocess.run(
            [str(SEVEN), "x", "-y", f"-o{payload}", str(INSTALLER)],
            capture_output=True,
            text=True,
            timeout=600,
        )
        exe = payload / "sidecar" / "alex-backend" / "alex-backend.exe"
        evidence["payload"] = {
            "installer": str(INSTALLER),
            "returncode": extracted.returncode,
            "sidecar": str(exe),
            "sidecar_bytes": exe.stat().st_size if exe.is_file() else 0,
        }
        if not exe.is_file():
            raise SystemExit("the packaged sidecar was not extracted")

        first = Sidecar(exe, data)
        start = first.start()
        evidence["steps"].append(
            {"step": "start", "started": start.get("started"),
             "version": (start.get("health") or {}).get("version")}
        )
        if not start.get("started"):
            raise SystemExit(f"sidecar did not start: {start}")
        status, registered = call(
            first.port, "/auth/register", method="POST",
            payload={"email": EMAIL, "password": PASSWORD},
        )
        token = str(registered.get("access_token") or "")
        user_id = str((registered.get("user") or {}).get("id") or "")
        chat_status, chat = call(first.port, "/chats", method="POST", token=token, payload={})
        evidence["steps"].append(
            {"step": "account", "register": status, "chat": chat_status, "user_id": user_id,
             "chat_id": chat.get("id")}
        )
        if not token or not user_id:
            raise SystemExit("the packaged sidecar did not issue a session")

        # The rule a confirmed dialog writes. It is seeded here because creating it needs a live
        # task dialog; the restart/revocation behaviour is what this test measures.
        created_at = now()
        rule_id = str(uuid.uuid4())
        workspace = str(base / "workspace")
        (base / "workspace").mkdir()
        db = sqlite3.connect(data / "data" / "alex.db")
        try:
            db.execute(
                "insert into tool_permissions (id, user_id, workspace, tool_name, capability, "
                "constraints, created_at, uses, kind) values (?, ?, ?, 'write_file', 'local_fs', "
                "'{}', ?, 0, 'tool')",
                (rule_id, user_id, workspace, created_at),
            )
            db.commit()
        finally:
            db.close()
        status, listed = call(first.port, "/tools/permissions", token=token)
        before = rule_in(listed, rule_id)
        evidence["steps"].append(
            {"step": "after_seed", "status": status, "rule_visible": bool(before),
             "rule": before}
        )
        first.stop()
        time.sleep(1.0)

        second = Sidecar(exe, data)
        start = second.start()
        status, listed = call(second.port, "/tools/permissions", token=token)
        after_restart = rule_in(listed, rule_id)
        status_delete, deleted = call(
            second.port, f"/tools/permissions/{rule_id}", method="DELETE", token=token
        )
        status, listed = call(second.port, "/tools/permissions", token=token)
        after_revoke = rule_in(listed, rule_id)
        evidence["steps"].append(
            {
                "step": "restart_and_revoke",
                "restarted": start.get("started"),
                "version": (start.get("health") or {}).get("version"),
                "rule_visible_after_restart": bool(after_restart) and not bool(
                    (after_restart or {}).get("revoked")
                ),
                "delete_status": status_delete,
                "delete_body": deleted,
                "rule_revoked": bool((after_revoke or {}).get("revoked")),
            }
        )
        second.stop()
        time.sleep(1.0)

        third = Sidecar(exe, data)
        start = third.start()
        status, listed = call(third.port, "/tools/permissions", token=token)
        after_second_restart = rule_in(listed, rule_id)
        third.stop()
        checks = {
            "sidecar_is_1_2_12": evidence["steps"][0].get("version") == "1.2.12",
            "rule_created_and_visible": bool(before) and not bool((before or {}).get("revoked")),
            "rule_survives_restart": bool(after_restart)
            and not bool((after_restart or {}).get("revoked")),
            "revoke_accepted": status_delete in {200, 202, 204},
            "revoked_rule_stays_revoked": bool((after_revoke or {}).get("revoked")),
            "revocation_survives_restart": bool((after_second_restart or {}).get("revoked")),
        }
        evidence["checks"] = checks
        evidence["steps"].append(
            {"step": "second_restart", "started": start.get("started"),
             "rule_revoked_after_second_restart": bool(
                 (after_second_restart or {}).get("revoked")
             )}
        )
        ok = all(checks.values())
    except SystemExit as error:
        evidence["error"] = str(error)
    except Exception as error:  # noqa: BLE001 - the evidence must record the failure
        evidence["error"] = f"{type(error).__name__}: {error}"
    finally:
        evidence["finished_at"] = now()
        evidence["verdict"] = "PASS" if ok else "FAIL"
        OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(evidence, ensure_ascii=False, indent=1))
        shutil.rmtree(base, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
