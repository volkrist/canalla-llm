"""Start one LIVE harness and its watchdog as detached processes, then return.

`start-live.ps1` is correct but a capturing parent waits on the handles the hidden runner
inherits, which froze the previous orchestration for the whole run (and let the host sleep).
Here both processes are created with DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP, their PIDs
are written to `live-run.json`, and this launcher exits immediately so the caller can poll.

    python artifacts/acceptance-127/live/start_live_once.py --script level7_gui.py --minutes 35
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PY = REPO / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
DETACHED = 0x00000008 | 0x00000200


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", default="level7_gui.py")
    parser.add_argument("--minutes", type=float, default=35)
    parser.add_argument("--awake", type=float, default=45)
    parser.add_argument("--extra", action="append", default=[])
    args = parser.parse_args()

    base = Path(args.script).stem
    out = (HERE / f"{base}-run.log").open("w", encoding="utf-8")
    err = (HERE / f"{base}-run.err.log").open("w", encoding="utf-8")
    runner = subprocess.Popen(
        [str(PY), "-u", str(HERE / args.script), *args.extra],
        cwd=str(HERE),
        stdout=out,
        stderr=err,
        creationflags=DETACHED,
        close_fds=True,
    )

    watchdog = subprocess.Popen(
        [
            str(PY),
            "-u",
            str(HERE / "watchdog_arm.py"),
            "--max-minutes",
            str(args.minutes),
            "--runner-pid",
            str(runner.pid),
            "--discover-seconds",
            "3600",
        ],
        cwd=str(HERE),
        stdout=(HERE / "watchdog-run.log").open("w", encoding="utf-8"),
        stderr=(HERE / "watchdog-run.err.log").open("w", encoding="utf-8"),
        creationflags=DETACHED,
        close_fds=True,
    )

    awake = subprocess.Popen(
        [str(PY), "-u", str(HERE / "keep_awake.py"), "--minutes", str(args.awake)],
        cwd=str(HERE),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=DETACHED,
        close_fds=True,
    )

    record = {
        "script": args.script,
        "runner_pid": runner.pid,
        "watchdog_pid": watchdog.pid,
        "keep_awake_pid": awake.pid,
        "max_minutes": args.minutes,
        "started_at": subprocess.run(
            ["powershell", "-NoProfile", "-Command", "(Get-Date).ToString('o')"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip(),
        "python": str(PY),
        "pid": os.getpid(),
    }
    (HERE / "live-run.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    print(json.dumps(record, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
