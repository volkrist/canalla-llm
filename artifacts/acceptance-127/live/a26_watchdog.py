"""A26: the client disappears, and the paid compute still stops.

Two independent mechanisms are checked in one short Pod:

* the in-Pod lease parks the runtime (refuses inference, releases the model) once heartbeats stop;
* a detached watchdog that never talks to the runtime terminates the Pod through the provider on
  its own wall clock, and the provider is read again afterwards to confirm nothing is billing.

The keeper is killed, not asked to stop, so this is the "client vanished" case rather than a
graceful shutdown. The watchdog is deliberately armed without a runner-liveness check here so the
lease has time to park first; with a runner check it terminates within one poll instead.

    python artifacts/acceptance-127/live/a26_watchdog.py
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
PY = REPO / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
SESSION = REPO / "artifacts" / "private" / "session.json"
PIDFILE = REPO / "artifacts" / "private" / "keeper.pid"
OUT = HERE / "a26-watchdog.json"
DETACHED = 0x00000008 | 0x00000200
LEASE = 120
WATCHDOG_MINUTES = 5.0


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def probe(base: str, key: str) -> tuple[int, str]:
    # The provider edge rejects the default Python-urllib user agent with a 403, which once
    # looked like a parked runtime for fifteen minutes. Identify the client honestly.
    request = urllib.request.Request(
        base + "/v1/models",
        headers={"Authorization": f"Bearer {key}", "User-Agent": "canalla-llm/1.2.10 (a26 probe)"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.read(200).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read(200).decode("utf-8", "replace")
    except Exception as error:  # noqa: BLE001
        return 0, type(error).__name__


def pods() -> list[dict]:
    sys.path.insert(0, str(REPO / "scripts"))
    from runpod_api_tools import key_or_exit, running_pods

    key = key_or_exit()
    return [
        {"id": row["id"], "status": row.get("status"), "name": row.get("name")}
        for row in running_pods(key)
    ]


def main() -> int:
    result: dict = {"started_at": now(), "lease_seconds": LEASE, "timeline": []}

    def note(kind: str, **detail) -> None:
        row = {"at": now(), "kind": kind, **detail}
        result["timeline"].append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)

    if SESSION.is_file():
        SESSION.unlink()
    keeper = subprocess.Popen(
        [str(PY), str(HERE / "live_session.py"), "start", "--lease-seconds", str(LEASE), "--leave-on-exit"],
        cwd=str(HERE),
        stdout=(HERE / "keeper-a26.log").open("a", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        creationflags=DETACHED,
        close_fds=True,
    )
    PIDFILE.write_text(str(keeper.pid), encoding="utf-8")
    note("keeper_started", pid=keeper.pid)
    for _ in range(120):
        if SESSION.is_file():
            break
        time.sleep(2)
    if not SESSION.is_file():
        note("no_session")
        return 3
    session = json.loads(SESSION.read_text(encoding="utf-8"))
    note("pod_created", pod_id=session["pod_id"], gpu=session.get("gpu"), rate=session.get("rate"))
    watchdog = subprocess.Popen(
        [
            str(PY),
            str(HERE / "watchdog_arm.py"),
            "--max-minutes",
            str(WATCHDOG_MINUTES),
            "--runner-pid",
            "0",
            "--identity",
            str(REPO / "artifacts" / "private" / "pod-identity.json"),
            "--discover-seconds",
            "1200",
        ],
        cwd=str(HERE),
        stdout=(HERE / "watchdog-a26.log").open("a", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        creationflags=DETACHED,
        close_fds=True,
    )
    note("watchdog_armed", pid=watchdog.pid, max_minutes=WATCHDOG_MINUTES, runner_check=False)

    ready = False
    for _ in range(180):
        status, _ = probe(session["base_url"], session["llm_api_key"])
        if status == 200:
            ready = True
            break
        time.sleep(5)
    note("ready", ready=ready, models_status=status)
    if not ready:
        subprocess.run(["taskkill", "/PID", str(keeper.pid), "/T", "/F"], capture_output=True, check=False)
        return 3


    time.sleep(10)
    subprocess.run(["taskkill", "/PID", str(keeper.pid), "/T", "/F"], capture_output=True, check=False)
    note("heartbeat_stopped", keeper_pid=keeper.pid)

    parked = False
    parked_status = 0
    for _ in range(60):
        time.sleep(10)
        status, body = probe(session["base_url"], session["llm_api_key"])
        if status == 403 and "lease_expired" in body:
            parked = True
            parked_status = status
            break
        if status == 0:
            parked_status = 0
    note("parked", parked=parked, models_status=parked_status)

    gone = False
    for _ in range(90):
        time.sleep(10)
        active = [row for row in pods() if row["id"] == session["pod_id"]]
        if not active:
            gone = True
            break
    note("terminated", confirmed_by_provider=gone, pods_after=pods())
    result["ok"] = bool(ready and parked and gone)
    result["finished_at"] = now()
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"ok": result["ok"], "parked": parked, "gone": gone}, ensure_ascii=False))
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
