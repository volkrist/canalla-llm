"""Start the staging inference server detached from this shell.

A shell that launches a long-lived server keeps its console handle, and a timed-out command kills
the whole process tree — which removed the server mid-run twice. DETACHED_PROCESS plus a new process
group makes the server outlive the launcher.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

STAGE = Path(os.environ["TEMP"]) / "canalla-127-stage"
PYTHON = Path(__file__).parents[3] / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
SCRIPT = Path(__file__).with_name("fake_model.py")
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


def listening(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def main() -> int:
    (STAGE / "fake").mkdir(parents=True, exist_ok=True)
    (STAGE / "logs").mkdir(parents=True, exist_ok=True)
    if listening(18081):
        print("fake=already-running")
        return 0
    log = open(STAGE / "logs" / "fake.out.log", "ab", buffering=0)
    process = subprocess.Popen(
        [str(PYTHON), str(SCRIPT), "18081", str(STAGE / "fake"), str(STAGE / "workspace")],
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
        cwd=str(Path(__file__).parents[3]),
    )
    for _ in range(40):
        if listening(18081):
            print(f"fake=ready pid={process.pid}")
            return 0
        time.sleep(0.25)
    print("fake=failed")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
