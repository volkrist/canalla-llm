"""Free reproduction of the backend restart loop seen with a live Pod.

No Pod and no money: inference is the staging fake model, and a compute session is *seeded* so the
backend and the window behave as they do while a Pod is adopted. The window is patched over CDP to
record every `restart_backend` command with its stack, and the supervisor writes its own structured
trace, so the actor of a restart is named rather than guessed.

    python artifacts/acceptance-127/live/repro_loop.py [--observe 240] [--kill-once]

Writes artifacts/acceptance-127/live/repro-loop.json.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone

import httpx

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
STAGE = pathlib.Path(os.environ["TEMP"]) / "canalla-127-stage"
DB = STAGE / "root" / "data" / "alex.db"
TRACE = STAGE / "root" / "logs" / "supervisor.jsonl"
PY = REPO / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
EXE_SRC = REPO / "apps" / "desktop" / "src-tauri" / "target" / "release" / "alex-llm.exe"
API = "http://127.0.0.1:8000"
CDP = "http://127.0.0.1:9243"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"
OUT = HERE / "repro-loop.json"

PATCH = """
(() => {
  const core = window.__TAURI_INTERNALS__;
  if (!core || core.__reproPatched) return;
  const original = core.invoke;
  core.invoke = function (cmd, args, options) {
    try {
      if (cmd === 'restart_backend' || cmd === 'stop_backend' || cmd === 'ensure_backend') {
        console.error('REPRO_CMD ' + cmd + ' :: ' + new Error().stack);
      }
    } catch (e) {}
    return original.call(this, cmd, args, options);
  };
  core.__reproPatched = true;
})();
"""


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def seed(db: pathlib.Path) -> dict:
    session_id = "11111111-2222-3333-4444-555555555555"
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    con = sqlite3.connect(db)
    try:
        con.execute("delete from compute_sessions where id = ?", (session_id,))
        con.execute(
            """
            insert into compute_sessions
              (id, started_by_user_id, idempotency_key, pod_id, pod_name, managed,
               network_volume_id, datacenter, gpu_type, gpu_vram_mb, hourly_rate,
               max_hourly_price, session_budget, status, started_at, ready_at, last_activity_at,
               auto_stop_minutes, pending_stop, billable_seconds, estimated_cost,
               created_at, updated_at, created_by_alex, adopted_by_alex)
            select ?, id, 'repro-seed', 'repro-pod', 'alex-llm-repro', 1,
                   'y92bt25ru8', 'US-MO-1', 'NVIDIA A100 80GB PCIe', 81920, 2.09,
                   2.19, 2.00, 'ready', ?, ?, ?,
                   10, 0, 0, 0, ?, ?, 1, 0
            from users limit 1
            """,
            (session_id, now, now, now, now, now),
        )
        con.execute("update compute_control set active_session_id = ? where id = 1", (session_id,))
        prefs = json.loads(
            con.execute('select "values" from compute_preferences limit 1').fetchone()[0]
        )
        prefs["max_hourly_price"] = "2.19"
        prefs["session_budget"] = "2.00"
        con.execute('update compute_preferences set "values" = ?', (json.dumps(prefs),))
        con.commit()
    finally:
        con.close()
    return {"session_id": session_id, "seeded_at": now}


def listener_pid() -> int | None:
    out = subprocess.run(
        ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, check=False
    ).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(":8000") and parts[3] == "LISTENING":
            return int(parts[4])
    return None


def startups() -> int:
    log = STAGE / "root" / "logs" / "backend.log"
    if not log.is_file():
        return 0
    return sum(1 for line in log.read_text(encoding="utf-8", errors="replace").splitlines()
               if "alex.runtime startup" in line)


def trace_events(after_seq: int = 0) -> list[dict]:
    if not TRACE.is_file():
        return []
    rows = []
    for line in TRACE.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("seq", 0) >= after_seq:
            rows.append(row)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--observe", type=float, default=240)
    parser.add_argument("--kill-once", action="store_true")
    args = parser.parse_args()

    report: dict = {"started_at": utc(), "observe_s": args.observe}
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(HERE.parent / "staging" / "launch-repro.ps1"), "-Stop"],
        capture_output=True, check=False,
    )
    time.sleep(3)
    TRACE.unlink(missing_ok=True)
    shutil.copy2(EXE_SRC, STAGE / "alex-llm.exe")
    report["exe"] = {
        "sha256": __import__("hashlib").sha256(EXE_SRC.read_bytes()).hexdigest(),
        "bytes": EXE_SRC.stat().st_size,
    }
    report["seed"] = seed(DB)

    subprocess.run(
        [str(PY), str(HERE.parent / "staging" / "start_fake_detached.py")],
        capture_output=True, check=False,
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(HERE.parent / "staging" / "launch-repro.ps1")],
        capture_output=True, check=False,
    )

    http = None
    for _ in range(60):
        time.sleep(2)
        try:
            http = httpx.Client(base_url=API, timeout=20)
            token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
            if token.status_code == 200:
                http.headers["Authorization"] = f"Bearer {token.json()['access_token']}"
                break
            http = None
        except httpx.HTTPError:
            http = None
    report["backend_up"] = http is not None
    report["backend_pid"] = listener_pid()
    if http is None:
        report["verdict"] = "NO_BACKEND"
        OUT.write_text(json.dumps(report, indent=1), encoding="utf-8")
        print(json.dumps({"verdict": report["verdict"]}, indent=1))
        return 1

    assert http is not None
    before = startups()
    report["startups_before"] = before
    console: list[str] = []
    report["console"] = console

    from playwright.sync_api import sync_playwright

    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = [p for c in browser.contexts for p in c.pages if not p.is_closed()][0]
        page.on("console", lambda msg: console.append(f"{msg.type}: {msg.text}"[:400]))
        page.evaluate(PATCH)

        killed = None
        if args.kill_once:
            pid = listener_pid()
            killed = pid
            report["killed_pid"] = pid
            if pid:
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)
        report["kill_at"] = utc() if killed else None

        deadline = time.time() + args.observe
        samples = []
        while time.time() < deadline:
            time.sleep(10)
            try:
                page.evaluate(PATCH)
            except Exception:  # noqa: BLE001 - a reload loses the patch; re-apply best effort
                pass
            samples.append({"at": utc(), "pid": listener_pid(), "startups": startups()})
        report["samples"] = samples
        try:
            report["tabs"] = len(page.context.pages)
        except Exception:  # noqa: BLE001
            pass
        browser.close()

    report["startups_after"] = startups()
    report["startups_delta"] = report["startups_after"] - before
    report["backend_pid_after"] = listener_pid()
    report["trace"] = trace_events()
    report["verdict"] = (
        "LOOP_REPRODUCED" if report["startups_delta"] > 1 else "NO_LOOP"
    )
    report["finished_at"] = utc()
    OUT.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    print(json.dumps({
        "verdict": report["verdict"],
        "killed_pid": report.get("killed_pid"),
        "startups_delta": report["startups_delta"],
        "backend_pid_after": report["backend_pid_after"],
        "trace_events": len(report["trace"]),
        "repro_cmds": [line for line in console if "REPRO_CMD" in line][:6],
    }, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
