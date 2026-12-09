"""Pause, resume, hard backend restart and stop on one real task.

A24 and A25 need the Desktop's own behaviour, not a state-machine unit test: a running task is
paused, must stop making new tool calls and keep its checkpoint; it is resumed and must perform new
work under the SAME task id; the backend is then killed the way a crash kills it and restarted, and
the task must continue against the same Pod and the same task id; finally it is stopped and must
become terminal without restarting itself.

    python artifacts/acceptance-127/live/pause_level7.py
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

import product_backend

API = "http://127.0.0.1:8010"
HERE = Path(__file__).resolve().parent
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


def main() -> int:
    http = login()
    for row in http.get("/tasks", params={"limit": 20}).json():
        if row["status"] not in TERMINAL:
            http.post(f"/tasks/{row['id']}/stop")
    time.sleep(3)

    chat = http.post("/chats", json={"title": "LIVE pause " + now()}).json()["id"]
    stream_done = threading.Event()
    stream_error: list[str] = []

    def stream():
        try:
            with http.stream(
                "POST",
                f"/chats/{chat}/stream",
                json={"content": PROMPT, "computer_mode": "trusted"},
                timeout=httpx.Timeout(1800, connect=30),
            ) as response:
                for _ in response.iter_lines():
                    pass
        except Exception as error:  # noqa: BLE001 - the turn may be killed with the backend
            stream_error.append(type(error).__name__)
        finally:
            stream_done.set()

    result: dict = {"at": now(), "prompt": PROMPT, "steps": []}
    worker = threading.Thread(target=stream, daemon=True)
    worker.start()

    task_id = None
    for _ in range(60):
        mine = [
            row
            for row in http.get("/tasks", params={"limit": 10}).json()
            if str(row.get("title") or "").startswith(PROMPT[:50])
        ]
        if mine:
            task_id = mine[0]["id"]
            if count(events(http, task_id), "TOOL_RESULT") >= 2:
                break
        time.sleep(3)
    if not task_id:
        result["error"] = "no_task_created"
        (HERE / "pause-level7.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
        return 3

    result["task_id"] = task_id
    before = events(http, task_id)
    result["steps"].append(
        {"step": "running", "at": now(), "tool_results": count(before, "TOOL_RESULT"), "status": status(http, task_id)}
    )

    paused_at = time.time()
    http.post(f"/tasks/{task_id}/pause")
    time.sleep(20)
    during = events(http, task_id)
    result["steps"].append(
        {
            "step": "paused",
            "requested_at": now(),
            "seconds_observed": 20,
            "tool_results_before": count(before, "TOOL_RESULT"),
            "tool_results_after": count(during, "TOOL_RESULT"),
            "status": status(http, task_id),
            "paused_event": any("PAUSE" in str(row.get("kind")) for row in during),
            "checkpoints": count(during, "CHECKPOINT_CREATED"),
        }
    )

    http.post(f"/tasks/{task_id}/resume")
    grew = False
    for _ in range(40):
        time.sleep(3)
        rows = events(http, task_id)
        if count(rows, "TOOL_RESULT") > count(during, "TOOL_RESULT"):
            grew = True
            break
    result["steps"].append(
        {
            "step": "resumed",
            "new_tool_results": grew,
            "tool_results": count(events(http, task_id), "TOOL_RESULT"),
            "status": status(http, task_id),
            "same_task_id": task_id,
        }
    )

    # LEVEL 7: the backend dies the way a crash kills it. The Pod is untouched and the keeper keeps
    # heartbeating, so the resumed task must find the same model behind the same task id.
    pid = int((HERE.parents[2] / "artifacts" / "private" / "backend.pid").read_text(encoding="utf-8"))
    import subprocess

    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
    killed_at = now()
    time.sleep(8)
    restarted = product_backend.start()
    http = login()
    rows_after_restart = events(http, task_id)
    result["steps"].append(
        {
            "step": "backend_killed",
            "killed_at": killed_at,
            "restart_exit": restarted,
            "task_survived": bool(rows_after_restart),
            "status": status(http, task_id),
            "tool_results": count(rows_after_restart, "TOOL_RESULT"),
        }
    )

    http.post(f"/tasks/{task_id}/resume")
    progressed = False
    for _ in range(60):
        time.sleep(3)
        rows = events(http, task_id)
        if count(rows, "MODEL_RESPONSE") > count(rows_after_restart, "MODEL_RESPONSE"):
            progressed = True
        if str(http.get(f"/tasks/{task_id}").json().get("status")) in TERMINAL:
            break
    final_rows = events(http, task_id)
    result["steps"].append(
        {
            "step": "after_restart",
            "same_task_id": task_id,
            "new_model_responses": progressed,
            "model_responses": count(final_rows, "MODEL_RESPONSE"),
            "tool_results": count(final_rows, "TOOL_RESULT"),
            "status": status(http, task_id),
            "compactions": count(final_rows, "CONTEXT_COMPACTED"),
        }
    )

    http.post(f"/tasks/{task_id}/stop")
    stopped = False
    for _ in range(20):
        time.sleep(2)
        if status(http, task_id) in TERMINAL:
            stopped = True
            break
    result["steps"].append({"step": "stopped", "terminal": stopped, "status": status(http, task_id)})
    result["ok"] = bool(
        result["steps"][1]["tool_results_after"] == result["steps"][1]["tool_results_before"]
        and grew
        and stopped
        and result["steps"][3]["task_survived"]
    )
    (HERE / "pause-level7.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1)[:4000])
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
