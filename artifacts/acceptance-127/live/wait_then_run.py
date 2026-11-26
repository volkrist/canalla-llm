"""Wait (read-only) for a bookable card or a live Pod, then run the LEVEL 7 harness in-process.

Provider stock in US-MO-1 appears in short windows, and a harness that burns its bounded attempts
on empty moments spends nothing but also proves nothing. This launcher waits for the product to see
either a selectable compatible card or a real compute session, then starts `level7_gui.py` as its
child so the watchdog can be bound to one PID for the whole wait.

    python artifacts/acceptance-127/live/wait_then_run.py --minutes 90 [--script level7_gui.py]

It creates nothing itself; the product books the Pod exactly as a user message would.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
OUT = HERE / "wait-then-run.json"
STAGE_STATES = {"gpu_found", "creating", "starting_pod", "mounting_storage", "loading_model", "ready", "generating"}


def login() -> httpx.Client:
    http = httpx.Client(base_url="http://127.0.0.1:8000", timeout=60)
    token = http.post(
        "/auth/login",
        json={"email": "staging-owner-127@example.com", "password": "stage-password-127"},
    ).json()
    http.headers["Authorization"] = f"Bearer {token['access_token']}"
    return http


def poll(http: httpx.Client) -> dict:
    status = http.get("/compute/status").json()
    if "state" not in status:
        # An expired session token answers with {"detail": ...} and no state. Treating that as
        # "nothing to see" made a long wait blind for its second half (26 Nov 2026).
        raise PermissionError("session_expired")
    session = status.get("session") or {}
    options = http.get("/compute/options").json().get("options") or []
    selectable = [
        {"name": row["name"], "rate": row["hourly_rate"]}
        for row in options
        if int(row.get("vram_gb") or 0) >= 48 and row.get("selectable")
    ]
    return {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "state": status.get("state"),
        "pod_id": session.get("pod_id"),
        "selectable": selectable,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=120)
    parser.add_argument("--every", type=float, default=10)
    parser.add_argument("--script", default="level7_gui.py")
    args = parser.parse_args()

    http = login()
    passes: list[dict] = []
    deadline = time.time() + args.minutes * 60
    trigger: dict | None = None
    while time.time() < deadline:
        try:
            entry = poll(http)
        except PermissionError:
            http = login()
            entry = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "error": "session_refreshed"}
        except Exception as error:  # noqa: BLE001 - a read failure is retried, never fatal
            entry = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "error": f"{type(error).__name__}: {error}"[:200]}
        passes.append(entry)
        OUT.write_text(
            json.dumps({"passes": passes[-40:], "trigger": trigger}, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        print(json.dumps(entry, ensure_ascii=False), flush=True)
        if entry.get("pod_id") or entry.get("selectable") or entry.get("state") in STAGE_STATES:
            trigger = entry
            break
        time.sleep(args.every)

    if trigger is None:
        print(json.dumps({"verdict": "NO_CAPACITY", "passes": len(passes)}), flush=True)
        return 3

    OUT.write_text(
        json.dumps({"passes": passes[-40:], "trigger": trigger, "started": True}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(json.dumps({"trigger": trigger, "starting": args.script}), flush=True)
    log = HERE / "level7-run.log"
    err = HERE / "level7-run.err.log"
    with log.open("w", encoding="utf-8") as out, err.open("w", encoding="utf-8") as errs:
        code = subprocess.call(
            [sys.executable, "-u", str(HERE / args.script)],
            cwd=str(HERE),
            stdout=out,
            stderr=errs,
        )
    print(json.dumps({"harness_exit": code}), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
