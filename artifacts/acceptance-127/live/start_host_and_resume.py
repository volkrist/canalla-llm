"""Start the packaged host loop against the acceptance backend and resume the waiting task.

The previous launch sent the task while no device was paired, so it waited. This pairs first and
only then resumes the same task id.

    python artifacts/acceptance-127/live/start_host_and_resume.py <task_id> <workspace>
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "http://127.0.0.1:8010"
EMAIL = "live-owner-127@example.com"
PASSWORD = "live-owner-password-127"
HOST = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Canalla LLM" / "alex-host-loop.exe"
REPO = Path(__file__).resolve().parents[3]
LOG = Path(__file__).resolve().parent / "host-loop-live.log"
CRED = "Alex LLM/device-credential-live-127"
PY = REPO / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"


def call(path: str, *, method: str = "GET", payload: dict | None = None, token: str = ""):
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json", "User-Agent": "canalla-llm/host-launch"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(API + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw or b"{}")
        except ValueError:
            return error.code, {"raw": raw[:300].decode("utf-8", "replace")}


def main() -> int:
    task_id, workspace = sys.argv[1], sys.argv[2]
    status, login = call("/auth/login", method="POST", payload={"email": EMAIL, "password": PASSWORD})
    token = str(login.get("access_token") or "")
    if not token:
        raise SystemExit(f"login failed: {status} {login}")
    environment = {
        **os.environ,
        "ALEX_BACKEND_URL": API,
        "ALEX_TOKEN": token,
        "ALEX_DEVICE_NAME": "Live acceptance host",
        "ALEX_WORKSPACE_ROOTS": workspace,
        "ALEX_DEVICE_DIR": str(Path(__file__).resolve().parent / "host-device-live"),
        "ALEX_DEVICE_CREDENTIAL_TARGET": CRED,
        "ALEX_PYTHON": str(PY),
    }
    handle = LOG.open("ab")
    process = subprocess.Popen(
        [str(HOST)],
        cwd=str(HOST.parent),
        env=environment,
        stdout=handle,
        stderr=subprocess.STDOUT,
        creationflags=0x00000008 | 0x00000200,
    )
    print(json.dumps({"host_pid": process.pid, "task_id": task_id}))
    deadline = time.monotonic() + 120
    online = []
    while time.monotonic() < deadline:
        status, devices = call("/tools/devices", token=token)
        online = [row for row in (devices if isinstance(devices, list) else []) if row.get("online")]
        if online:
            break
        time.sleep(2)
    print(json.dumps({"devices_online": len(online), "device": online[:1]}, default=str))
    if not online:
        print(LOG.read_text(encoding="utf-8", errors="replace")[-1500:])
        return 2
    status, resumed = call(f"/tasks/{task_id}/resume", method="POST", token=token)
    print(json.dumps({"resume": status, "body": resumed}, default=str))
    return 0 if status in {200, 202} else 3


if __name__ == "__main__":
    raise SystemExit(main())
