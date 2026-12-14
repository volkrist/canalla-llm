"""One paid session that re-tests the three P0 fixes with the real model.

Scenario 1 — compaction (A13/A14, §8, §9): the exact eight-file task that previously ended FAILED
after 69 tool calls. It must now finish with eight correct sentinels, and every compaction must be
recorded.

Scenario 2 — host loss (§7): a task uses the host agent, the agent is killed, the task must enter
WAITING_DEVICE and stop calling tools, and a restarted agent must revive the SAME task.

Every stage is written to disk immediately, so an interrupted driver keeps what it proved.

    python artifacts/acceptance-127/live/live_p0_acceptance.py --compaction --host-loss
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import threading
import time
from datetime import datetime, timezone

import httpx
from evidence_scope import select_task
from proc import pid_alive

API = "http://127.0.0.1:8010"
HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
PRIVATE = REPO / "artifacts" / "private"
HOST_BIN = pathlib.Path(
    os.environ.get("ALEX_HOST_BIN")
    or (REPO / "apps" / "desktop" / "src-tauri" / "target" / "release" / "alex-host-loop.exe")
)
TERMINAL = {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}
EMAIL = "live-owner-127@example.com"
PASSWORD = "live-owner-password-127"
DETACHED = 0x00000008 | 0x00000200

COMPACTION_PROMPT = (
    "Read every file report_01.txt through report_08.txt in your workspace, one file at a time. "
    "The last line of each file is a sentinel token. Report all eight sentinels exactly, then write "
    "all_eight.txt containing those eight tokens, one per line, in file order, and verify the "
    "written file."
)
HOST_PROMPT = (
    "In your workspace read note_a.txt, note_b.txt and note_c.txt one at a time. Then write "
    "collected.txt containing the three lines they hold, in order, and verify it."
)

SENTINELS = {f"report_{i:02d}.txt": None for i in range(1, 9)}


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
    payload = safe_json(
        http, f"/tasks/{task_id}", {"include_events": "true"}, default={}
    ) or {}
    return payload.get("events", [])


def count(rows: list[dict], kind: str) -> int:
    return sum(1 for row in rows if row.get("kind") == kind)


def task_status(http: httpx.Client, task_id: str) -> str:
    payload = safe_json(http, f"/tasks/{task_id}", default={}) or {}
    return str(payload.get("status") or "")


def set_workspace(http: httpx.Client, root: pathlib.Path) -> None:
    prefs = http.get("/tools/preferences").json()
    prefs["workspace_roots"] = [str(root)]
    prefs["access_mode"] = "workspace"
    prefs["computer_mode"] = "trusted"
    prefs["autonomy_mode"] = "trusted"
    response = http.put("/tools/preferences", json=prefs)
    response.raise_for_status()


def start_host() -> subprocess.Popen:
    token = login().headers["Authorization"].split(" ", 1)[1]
    # A unique device directory and credential target per driver process. A previous run's stored
    # credential made the host re-pair as a *new* device id, so a task bound to the old id could not
    # revive; the safety rule then correctly refused to move it. A unique target pairs once, cleanly.
    device_dir = PRIVATE / f"device-{os.getpid()}"
    device_dir.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "ALEX_BACKEND_URL": API,
        "ALEX_TOKEN": token,
        "ALEX_DEVICE_NAME": HOST_NAME,
        "ALEX_DEVICE_DIR": str(device_dir),
        "ALEX_DEVICE_CREDENTIAL_TARGET": f"CanallaLLM/Acceptance/device-credential-{os.getpid()}",
    }
    process = subprocess.Popen(
        [str(HOST_BIN)],
        env=env,
        stdout=(HERE / "host-loop.log").open("a", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        creationflags=DETACHED,
        close_fds=True,
    )
    (PRIVATE / "host-loop.pid").write_text(str(process.pid), encoding="utf-8")
    return process


ONLINE = "online"
OFFLINE = "offline"
UNKNOWN = "unknown"
HOST_NAME = "live-host-127"


def host_state(http: httpx.Client) -> str:
    """Three states, because a failed read is not proof that the host is gone.

    Treating an exception as `False` let the harness "confirm" an offline host while the backend
    was simply unreachable, and then it sent a paid prompt into an unproven precondition.
    """
    try:
        rows = http.get("/tools/devices").json()
    except Exception:  # noqa: BLE001
        return UNKNOWN
    if not isinstance(rows, list):
        return UNKNOWN
    mine = [
        row
        for row in rows
        if isinstance(row, dict) and row.get("display_name") == HOST_NAME and not row.get("revoked_at")
    ]
    if not mine:
        return OFFLINE
    return ONLINE if any(row.get("online") for row in mine) else OFFLINE


def host_processes() -> list[int]:
    """Every running copy of this repository's host binary.

    `alex-host-loop.exe` starts a worker of the same image and the initial process exits, so
    `Popen.kill()` killed a wrapper while the worker kept serving tools. A host-loss run then looked
    like a healthy host and the task completed instead of parking. The executable path is the stable
    identifier; the installed product's host lives under Program Files and is never touched.
    """
    query = (
        "Get-CimInstance Win32_Process -Filter \"Name = 'alex-host-loop.exe'\" | "
        "Select-Object ProcessId,ExecutablePath | ConvertTo-Json -Compress"
    )
    out = subprocess.run(["powershell", "-NoProfile", "-Command", query], capture_output=True, text=True).stdout.strip()
    if not out:
        return []
    try:
        rows = json.loads(out)
    except ValueError:
        return []
    if isinstance(rows, dict):
        rows = [rows]
    target = str(HOST_BIN).lower()
    return [int(row["ProcessId"]) for row in rows if str(row.get("ExecutablePath") or "").lower() == target]


def stop_host(process: subprocess.Popen, seconds: float = 30) -> bool:
    """Kill this repository's host and prove both the launcher and every worker are gone."""
    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
    deadline = time.time() + seconds
    while time.time() < deadline:
        pids = host_processes()
        if not pids and not pid_alive(process.pid):
            return True
        for pid in pids:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
        time.sleep(1)
    return not host_processes() and not pid_alive(process.pid)


def safe_json(http: httpx.Client, path: str, params: dict | None = None, default=None):
    """A read that survives a transient reset from the backend it is watching.

    A single `WinError 10054` on a localhost socket aborted a healthy task at 33 tool calls and the
    `finally` then stopped its host. A poll is not a verdict; it is retried.
    """
    for _ in range(6):
        try:
            response = http.get(path, params=params) if params else http.get(path)
            return response.json()
        except (httpx.HTTPError, ValueError):
            time.sleep(2)
    return default


def run_turn(http: httpx.Client, prompt: str, *, budget: float) -> dict:
    """Send one prompt, wait for its own task, and record every stage as it happens."""
    run_started = now()
    chat = http.post("/chats", json={"title": prompt[:60]}).json()["id"]
    result: dict = {"prompt": prompt, "chat_id": chat, "started_at": run_started}
    done = threading.Event()
    capture: dict = {}

    threading.Thread(
        target=lambda: _stream(http, chat, prompt, budget, capture, done), daemon=True
    ).start()
    task_id = None
    started_monotonic = time.time()
    deadline = time.time() + budget
    while time.time() < deadline:
        # `meta` is the first event; give it a moment so the task is chosen by the exact request
        # id rather than by "newest in this chat". A stream that never produced meta falls back
        # to the time window after 30 s, and the evidence records request_id=null.
        if not capture.get("assistant_id") and time.time() - started_monotonic < 30:
            time.sleep(1)
            continue
        mine = safe_json(http, "/tasks", {"chat_id": chat, "limit": 20}, default=[]) or []
        found = select_task(
            mine, chat_id=chat, started_at=run_started, generation_id=capture.get("assistant_id")
        )
        if found:
            task_id = found["id"]
            if str(found.get("status") or "").upper() in TERMINAL:
                break
        time.sleep(5)
    result["task_id"] = task_id
    result["status"] = task_status(http, task_id) if task_id else None
    messages = safe_json(http, f"/chats/{chat}/messages", default=[]) or []
    assistant = [row for row in messages if row.get("role") == "assistant"]
    result["assistant_content"] = assistant[-1]["content"] if assistant else ""
    result["request_id"] = capture.get("assistant_id") or (assistant[-1]["id"] if assistant else None)
    if task_id:
        rows = events(http, task_id)
        result["event_counts"] = {kind: count(rows, kind) for kind in sorted({r.get("kind") for r in rows})}
        result["events"] = rows[:400]
    done.wait(timeout=5)
    return result


def scenario_compaction(http: httpx.Client, budget: float, out: pathlib.Path) -> dict:
    root = PRIVATE / "workspace-compact"
    # `sentinels.json` held the answers and lived inside the workspace the model can read, so it is
    # removed before the run; the expected values are kept outside it. Deleting it and then reading
    # it from the workspace was also a crash waiting to happen.
    for stale in ("all_eight.txt", "sentinels.json"):
        (root / stale).unlink(missing_ok=True)
    expected_map = json.loads((PRIVATE / "compaction-expected.json").read_text(encoding="utf-8"))
    set_workspace(http, root)
    # The file tools are served by the paired host. Starting one here keeps the compaction scenario
    # independent of whether another scenario left a device online.
    host = start_host()
    try:
        state = UNKNOWN
        deadline = time.time() + 90
        while time.time() < deadline:
            state = host_state(http)
            if state == ONLINE:
                break
            time.sleep(2)
        if state != ONLINE:
            return {
                "criterion": "A13/A14 compaction",
                "ok": False,
                "precondition": f"host did not reach ONLINE (got {state})",
            }
        data = run_turn(http, COMPACTION_PROMPT, budget=budget)
    finally:
        stop_host(host)
    data["criterion"] = "A13/A14 compaction completes the task through the real model"
    data["expected_sentinels"] = expected_map
    written = root / "all_eight.txt"
    data["artifact"] = written.read_text(encoding="utf-8") if written.is_file() else None
    expected = list(data["expected_sentinels"].values())
    actual = [line.strip() for line in (data["artifact"] or "").splitlines() if line.strip()]
    data["artifact_correct"] = actual == expected
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return data


def scenario_host_loss(http: httpx.Client, budget: float, out: pathlib.Path) -> dict:
    root = PRIVATE / "workspace-host"
    root.mkdir(parents=True, exist_ok=True)
    for name, text in (("note_a.txt", "alpha-line"), ("note_b.txt", "beta-line"), ("note_c.txt", "gamma-line")):
        (root / name).write_text(text + "\n", encoding="utf-8")
    (root / "collected.txt").unlink(missing_ok=True)
    set_workspace(http, root)

    data: dict = {"criterion": "§7 host loss parks the task and a reconnect revives it", "stages": []}

    def stage(name: str, **detail) -> None:
        data["stages"].append({"stage": name, "at": now(), **detail})
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(json.dumps({"stage": name, **detail}, ensure_ascii=False), flush=True)

    host = start_host()
    state = UNKNOWN
    deadline = time.time() + 90
    while time.time() < deadline:
        state = host_state(http)
        if state == ONLINE:
            break
        time.sleep(2)
    stage("host_online", state=state, pid=host.pid)
    if state != ONLINE:
        data["ok"] = False
        data["precondition"] = f"host did not reach a confirmed ONLINE state (got {state})"
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        return data

    # Kill the host before the task starts, so the very first host-dependent call must park the
    # task. Letting a short task run proved nothing: it read three local files and finished before
    # the poll saw a result, which is why the previous attempt ended COMPLETED with no wait.
    killed = stop_host(host)
    killed_at = time.time()
    stage("host_killed", pid=host.pid, phase="before_prompt", host_processes_gone=killed)
    # The device row keeps a fresh heartbeat for a grace period. Sending the prompt inside that
    # window lets the backend hand the call to a host that is already dead, which is a race, not a
    # proof. Wait until the product itself reports OFFLINE; UNKNOWN never counts as proof.
    state = UNKNOWN
    offline_after = None
    deadline = time.time() + 90
    while time.time() < deadline:
        state = host_state(http)
        if state == OFFLINE:
            offline_after = round(time.time() - killed_at, 1)
            break
        time.sleep(2)
    stage("host_offline", seconds_after_kill=offline_after, state=state, processes_gone=killed)
    if not killed or state != OFFLINE:
        data["ok"] = False
        data["precondition"] = (
            f"host loss was not proved (processes_gone={killed}, state={state}); refusing to spend a "
            "model turn on an invalid scenario"
        )
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        return data

    run_started = now()
    chat = http.post("/chats", json={"title": HOST_PROMPT[:60]}).json()["id"]
    data["chat_id"] = chat
    capture: dict = {}
    threading.Thread(
        target=lambda: _stream(http, chat, HOST_PROMPT, budget, capture),
        daemon=True,
    ).start()

    task_id = None
    worked = 0
    started_monotonic = time.time()
    deadline = time.time() + budget
    while time.time() < deadline:
        if not capture.get("assistant_id") and time.time() - started_monotonic < 30:
            time.sleep(1)
            continue
        mine = safe_json(http, "/tasks", {"chat_id": chat, "limit": 20}, default=[]) or []
        found = select_task(
            mine, chat_id=chat, started_at=run_started, generation_id=capture.get("assistant_id")
        )
        if found:
            task_id = found["id"]
            worked = count(events(http, task_id), "TOOL_RESULT")
            if count(events(http, task_id), "WAITING_DEVICE") > 0:
                break
            if str(found.get("status") or "").upper() in TERMINAL:
                break
        time.sleep(2)
    data["task_id"] = task_id
    data["request_id"] = capture.get("assistant_id")
    stage("running", task_id=task_id, tool_results=worked, status=task_status(http, task_id) if task_id else None)
    if not task_id:
        data["ok"] = False
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        return data

    parked = False
    for _ in range(30):
        time.sleep(3)
        rows = events(http, task_id)
        if count(rows, "WAITING_DEVICE") > 0:
            parked = True
            break
    after_kill = events(http, task_id)
    stage(
        "parked",
        waiting_device_events=count(after_kill, "WAITING_DEVICE"),
        status=task_status(http, task_id),
        tool_results=count(after_kill, "TOOL_RESULT"),
    )
    # Nothing may run while the host is gone: watch a real window rather than assume.
    time.sleep(45)
    quiet = events(http, task_id)
    quiet_ok = count(quiet, "TOOL_RESULT") == count(after_kill, "TOOL_RESULT") and count(
        quiet, "MODEL_RESPONSE"
    ) == count(after_kill, "MODEL_RESPONSE")
    stage(
        "quiet_window",
        seconds=45,
        tool_results_before=count(after_kill, "TOOL_RESULT"),
        tool_results_after=count(quiet, "TOOL_RESULT"),
        model_responses_before=count(after_kill, "MODEL_RESPONSE"),
        model_responses_after=count(quiet, "MODEL_RESPONSE"),
        quiet=quiet_ok,
        status=task_status(http, task_id),
    )

    restarted = start_host()
    state = UNKNOWN
    for _ in range(40):
        state = host_state(http)
        if state == ONLINE:
            break
        if state == OFFLINE:
            break
        time.sleep(2)
    stage("host_restarted", state=state, pid=restarted.pid, seconds_offline=round(time.time() - killed_at, 1))
    if state != ONLINE:
        data["ok"] = False
        data["precondition"] = f"restarted host never reached a confirmed ONLINE state (got {state})"
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        return data

    revived = False
    progressed = False
    deadline = time.time() + budget
    while time.time() < deadline:
        time.sleep(5)
        rows = events(http, task_id)
        if count(rows, "RESUMED") > 0:
            revived = True
        if count(rows, "TOOL_RESULT") > count(quiet, "TOOL_RESULT"):
            progressed = True
        if task_status(http, task_id) in TERMINAL:
            break
    final_rows = events(http, task_id)
    stage(
        "after_reconnect",
        revived=revived,
        new_tool_results=progressed,
        tool_results=count(final_rows, "TOOL_RESULT"),
        status=task_status(http, task_id),
        same_task_id=task_id,
    )
    collected = root / "collected.txt"
    data["artifact"] = collected.read_text(encoding="utf-8") if collected.is_file() else None
    data["artifact_correct"] = data["artifact"] == "alpha-line\nbeta-line\ngamma-line\n"
    data["ok"] = bool(
        parked
        and quiet_ok
        and revived
        and progressed
        and task_status(http, task_id) == "COMPLETED"
        and data["artifact_correct"]
    )
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return data


def _stream(
    http: httpx.Client,
    chat: str,
    prompt: str,
    budget: float,
    capture: dict | None = None,
    done: threading.Event | None = None,
) -> None:
    """Send the prompt and keep the exact assistant message id the request produced.

    `meta` is the first SSE event and carries `assistant.id`, which is the request that owns the
    task (`LocalTask.generation_id`). Evidence is bound to that id, not to "the newest task in
    this chat".
    """
    try:
        with http.stream(
            "POST",
            f"/chats/{chat}/stream",
            json={"content": prompt, "computer_mode": "trusted"},
            timeout=httpx.Timeout(budget + 300, connect=30),
        ) as response:
            for line in response.iter_lines():
                if capture is None or not line.startswith("data:"):
                    continue
                try:
                    payload = json.loads(line[5:].strip())
                except ValueError:
                    continue
                assistant = payload.get("assistant") if isinstance(payload, dict) else None
                if isinstance(assistant, dict) and assistant.get("id"):
                    capture["assistant_id"] = assistant["id"]
    except Exception:  # noqa: BLE001
        pass
    finally:
        if done is not None:
            done.set()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--compaction", action="store_true")
    parser.add_argument("--host-loss", action="store_true")
    parser.add_argument("--budget", type=float, default=1800)
    args = parser.parse_args()
    if not (args.compaction or args.host_loss):
        parser.error("choose at least one scenario")

    http = login()
    for row in http.get("/tasks", params={"limit": 20}).json():
        if row["status"] not in TERMINAL:
            http.post(f"/tasks/{row['id']}/stop")
    time.sleep(3)

    summary: dict = {"started_at": now()}
    if args.compaction:
        data = scenario_compaction(http, args.budget, HERE / "live-compaction.json")
        summary["compaction"] = {
            "task_id": data.get("task_id"),
            "status": data.get("status"),
            "artifact_correct": data.get("artifact_correct"),
            "context_compacted": (data.get("event_counts") or {}).get("CONTEXT_COMPACTED", 0),
            "tool_results": (data.get("event_counts") or {}).get("TOOL_RESULT", 0),
            "verify_failed": (data.get("event_counts") or {}).get("VERIFY_FAILED", 0),
        }
        print(json.dumps({"compaction": summary["compaction"]}, ensure_ascii=False))
    if args.host_loss:
        data = scenario_host_loss(http, args.budget, HERE / "live-host-offline.json")
        summary["host_loss"] = {"ok": data.get("ok"), "artifact_correct": data.get("artifact_correct")}
        print(json.dumps({"host_loss": summary["host_loss"]}, ensure_ascii=False))
    summary["finished_at"] = now()
    (HERE / "live-p0-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
