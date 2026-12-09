"""Start one detached GPU session with an independent watchdog already armed.

Order matters: the watchdog is armed *after* the keeper exists but before the Pod does, so there is
no window in which a Pod can be billing while nothing outside it is watching. Both are detached, so
a killed terminal or an ended agent session cannot take the cleanup with it.

    python artifacts/acceptance-127/live/start_session.py [--max-minutes 150]
"""

from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
PY = REPO / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-minutes", type=float, default=150)
    args = parser.parse_args()

    log = (HERE / "keeper.log").open("a", encoding="utf-8")
    keeper = subprocess.Popen(
        [str(PY), str(HERE / "live_session.py"), "start"],
        cwd=str(HERE),
        stdout=log,
        stderr=log,
        creationflags=DETACHED,
        close_fds=True,
    )
    print(json.dumps({"keeper_pid": keeper.pid, "log": str(HERE / "keeper.log")}), flush=True)

    watchdog = subprocess.Popen(
        [
            str(PY),
            str(HERE / "watchdog_arm.py"),
            "--max-minutes",
            str(args.max_minutes),
            "--runner-pid",
            str(keeper.pid),
            "--identity",
            str(REPO / "artifacts" / "private" / "pod-identity.json"),
            "--discover-seconds",
            "5400",
        ],
        cwd=str(HERE),
        stdout=(HERE / "watchdog-run.log").open("a", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        creationflags=DETACHED,
        close_fds=True,
    )
    print(json.dumps({"watchdog_pid": watchdog.pid, "max_minutes": args.max_minutes}), flush=True)

    # Wait for the session file so the caller knows creation started, then tail the public events.
    session = HERE.parents[2] / "artifacts" / "private" / "session.json"
    for _ in range(120):
        if session.is_file():
            break
        time.sleep(2)
    print(json.dumps({"session_file": str(session), "exists": session.is_file()}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
