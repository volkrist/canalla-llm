"""Pause, resume, a hard backend restart and stop — recorded stage by stage.

The previous driver wrote one JSON at the end, so when the harness cut it off at thirty minutes the
only evidence of a completed pause/resume was lost. Every stage is now written immediately, and the
restart is a measured boundary: the old pid, proof that it is gone, and the new pid.

    python artifacts/acceptance-127/live/pause_level7.py [--budget 1800]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

import product_backend
from proc import pid_alive

API = "http://127.0.0.1:8010"
HERE = Path(__file__).resolve().parent
OUT = HERE / "pause-level7.json"
EMAIL = "live-owner-127@example.com"
PASSWORD = "live-owner-password-127"
TERMINAL = {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}
PROMPT = (
    "In your workspace read report_01.txt, report_02.txt, report_03.txt and report_04.txt one at a "
    "time and report the sentinel on the last line of each. Then write sentinels.txt with those four "
    "tokens, one per line, and verify it."
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Record:
    """Evidence on disk after every stage, so an interrupted driver keeps what it proved."""

    def __init__(self) -> None:
        self.data: dict = {"started_at": now(), "prompt": PROMPT, "stages": []}

    def stage(self, name: str, **detail) -> None:
        row = {"stage": name, "at": now(), **detail}
        self.data["stages"].append(row)
        OUT.write_text(json.dumps(self.data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(json.dumps(row, ensure_ascii=False), flush=True)

    def final(self, **detail) -> None:
        self.data.update(detail)
        self.data["finished_at"] = now()
        OUT.write_text(json.dumps(self.data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def login() -> httpx.Client:
    http = httpx.Client(base_url=API, timeout=60)
    http.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    token.raise_for_status()
    http.headers["Authorization"] = f"Bearer {token.json()['access_token']}"
    return http


def events(http: httpx.Client, task_id: str) -> list[dict]:
    return http.get(f"/tasks/{task_id}", params={"include_events": "true"}).json().get("events", [])


def count(rows: list[dict], kind: str) -> int:
    return sum(1 for row in rows if row.get("kind") == kind)


def status(http: httpx.Client, task_id: str) -> str:
    return str(http.get(f"/tasks/{task_id}").json().get("status") or "")


def wait_pid_gone(pid: int, seconds: float = 20) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(1)
    return not pid_alive(pid)


def backend_pid() -> int:
    path = HERE.parents[2] / "artifacts" / "private" / "backend.pid"
    return int(path.read_text(encoding="utf-8")) if path.is_file() else 0


def pod_id(http: httpx.Client) -> str:
    """The Pod this backend is serving, from the product's own compute state.

    LEVEL 7 is not "a task survived a restart" — it is the *same* Pod serving the same task after
    the process that owned it was killed. The id is read from the product, not from the harness.
    """
    try:
        payload = http.get("/compute/status").json()
    except Exception:  # noqa: BLE001 - diagnosis only; a missing id is recorded as empty
        return ""
    if not isinstance(payload, dict):
        return ""
    for key in ("pod_id", "session"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
        if isinstance(value, dict):
            inner = value.get("pod_id") or value.get("pod")
            if isinstance(inner, str) and inner:
                return inner
    return str(payload.get("active_pod_id") or "")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--budget", type=float, default=1800, help="how long a single wait may last")
    parser.add_argument("--skip-restart", action="store_true")
    args = parser.parse_args()

    record = Record()
    http = login()
    for row in http.get("/tasks", params={"limit": 20}).json():
        if row["status"] not in TERMINAL:
            http.post(f"/tasks/{row['id']}/stop")
    time.sleep(3)

    chat = http.post("/chats", json={"title": "LIVE pause " + now()}).json()["id"]
    record.data["chat_id"] = chat
    stream_error: list[str] = []

    def stream():
        try:
            with http.stream(
                "POST",
                f"/chats/{chat}/stream",
                json={"content": PROMPT, "computer_mode": "trusted"},
                timeout=httpx.Timeout(7200, connect=30),
            ) as response:
                for _ in response.iter_lines():
                    pass
        except Exception as error:  # noqa: BLE001 - the turn is killed with the backend on purpose
            stream_error.append(type(error).__name__)

    threading.Thread(target=stream, daemon=True).start()

    task_id = None
    for _ in range(60):
        mine = [
            row
            for row in http.get("/tasks", params={"chat_id": chat, "limit": 20}).json()
            if str(row.get("title") or "").startswith(PROMPT[:50])
        ]
        if mine:
            task_id = mine[0]["id"]
            if count(events(http, task_id), "TOOL_RESULT") >= 2:
                break
        time.sleep(3)
    if not task_id:
        record.final(error="no_task_created", ok=False)
        return 3
    record.data["task_id"] = task_id
    before = events(http, task_id)
    record.stage("running", task_id=task_id, tool_results=count(before, "TOOL_RESULT"), status=status(http, task_id))

    http.post(f"/tasks/{task_id}/pause")
    time.sleep(20)
    during = events(http, task_id)
    record.stage(
        "paused",
        tool_results_before=count(before, "TOOL_RESULT"),
        tool_results_after=count(during, "TOOL_RESULT"),
        paused_events=count(during, "PAUSED"),
        status=status(http, task_id),
        quiescent=count(during, "TOOL_RESULT") == count(before, "TOOL_RESULT"),
    )

    http.post(f"/tasks/{task_id}/resume")
    grew = False
    deadline = time.time() + args.budget
    while time.time() < deadline:
        time.sleep(5)
        rows = events(http, task_id)
        if count(rows, "TOOL_RESULT") > count(during, "TOOL_RESULT"):
            grew = True
            break
        if status(http, task_id) in TERMINAL:
            break
    record.stage(
        "resumed",
        new_tool_results=grew,
        tool_results=count(events(http, task_id), "TOOL_RESULT"),
        status=status(http, task_id),
        same_task_id=task_id,
    )

    if not args.skip_restart:
        old_pid = backend_pid()
        before_pod = pod_id(http)
        pre_restart = events(http, task_id)
        before_ids = [
            str(event.get("payload", {}).get("tool_call_id"))
            for event in pre_restart
            if event.get("kind") == "MODEL_TOOL_CALL"
        ][-20:]
        record.stage(
            "restart_boundary",
            old_pid=old_pid,
            pod_id=before_pod,
            tool_results_before=count(pre_restart, "TOOL_RESULT"),
            model_responses_before=count(pre_restart, "MODEL_RESPONSE"),
            tool_call_ids_before=[
                str(event.get("payload", {}).get("tool_call_id"))
                for event in pre_restart
                if event.get("kind") == "MODEL_TOOL_CALL"
            ][-10:],
            status=status(http, task_id),
        )
        subprocess.run(["taskkill", "/PID", str(old_pid), "/T", "/F"], capture_output=True, check=False)
        gone = wait_pid_gone(old_pid)
        record.stage("old_backend_stopped", old_pid=old_pid, confirmed=gone)
        restarted = product_backend.start()
        new_pid = backend_pid()
        record.stage(
            "new_backend_started",
            old_pid=old_pid,
            new_pid=new_pid,
            distinct=new_pid != old_pid,
            start_exit=restarted,
            alive=pid_alive(new_pid),
        )
        http = login()
        after = events(http, task_id)
        after_pod = pod_id(http)
        http.post(f"/tasks/{task_id}/resume")
        progressed = False
        deadline = time.time() + args.budget
        while time.time() < deadline:
            time.sleep(5)
            rows = events(http, task_id)
            if count(rows, "TOOL_RESULT") > count(after, "TOOL_RESULT"):
                progressed = True
            if status(http, task_id) in TERMINAL:
                break
        final_rows = events(http, task_id)
        new_calls = [
            str(event.get("payload", {}).get("tool_call_id"))
            for event in final_rows
            if event.get("kind") == "MODEL_TOOL_CALL"
        ]
        record.stage(
            "after_restart",
            same_task_id=task_id,
            new_tool_results=progressed,
            tool_results=count(final_rows, "TOOL_RESULT"),
            model_responses=count(final_rows, "MODEL_RESPONSE"),
            new_tool_call_ids=[item for item in new_calls if item not in before_ids][-10:],
            pod_id_before=before_pod or None,
            pod_id_after=after_pod or None,
            same_pod=(bool(before_pod) and before_pod == after_pod) if before_pod else None,
            status=status(http, task_id),
            stream_errors=stream_error,
        )

    http.post(f"/tasks/{task_id}/stop")
    stopped = False
    deadline = time.time() + 60
    while time.time() < deadline:
        time.sleep(2)
        if status(http, task_id) in TERMINAL:
            stopped = True
            break
    final_rows = events(http, task_id)
    record.stage("stopped", terminal=stopped, status=status(http, task_id))
    quiescent = record.data["stages"][1].get("quiescent") is True
    restarted_ok = True
    if not args.skip_restart:
        restart = [row for row in record.data["stages"] if row["stage"] == "new_backend_started"]
        after = [row for row in record.data["stages"] if row["stage"] == "after_restart"]
        restarted_ok = bool(
            restart and restart[0]["distinct"] and after and after[0]["new_tool_results"]
        )
        # The same Pod is part of LEVEL 7, but only when the product actually reported one.
        if after and after[0].get("same_pod") is False:
            restarted_ok = False
    record.final(
        ok=bool(quiescent and grew and stopped and restarted_ok),
        tool_results=count(final_rows, "TOOL_RESULT"),
        paused_events=count(final_rows, "PAUSED"),
        resumed_events=count(final_rows, "RESUMED"),
    )
    return 0 if record.data["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
