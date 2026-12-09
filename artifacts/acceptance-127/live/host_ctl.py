"""Start, inspect and stop the acceptance host-agent before any GUI task.

The product's Computer Use tools run in the host, not in the backend: without a paired host the
model can only see an empty capability list, and a paid GUI scenario would spend minutes learning
that. This is the free preflight for those stages.

    python artifacts/acceptance-127/live/host_ctl.py start|status|stop
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def main() -> int:
    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    import live_p0_acceptance as base

    if command == "start":
        process = base.start_host()
        http = base.login()
        online = False
        for _ in range(40):
            state = base.host_state(http)
            if state == base.ONLINE:
                online = True
                break
            import time

            time.sleep(2)
        print(
            json.dumps(
                {
                    "started": process.pid,
                    "state": base.host_state(http),
                    "online": online,
                    "processes": base.host_processes(),
                }
            )
        )
        return 0 if online else 4

    http = base.login()
    if command == "status":
        devices = base.safe_json(http, "/devices", default=[])
        print(
            json.dumps(
                {
                    "state": base.host_state(http),
                    "processes": base.host_processes(),
                    "devices": devices,
                }
            )[:2000]
        )
        return 0

    if command == "stop":
        import os

        from proc import pid_alive

        path = base.PRIVATE / "host-loop.pid"
        pid = int(path.read_text(encoding="utf-8")) if path.is_file() else 0
        killed = []
        for candidate in base.host_processes():
            subprocess.run(["taskkill", "/PID", str(candidate), "/T", "/F"], capture_output=True)
            killed.append(candidate)
        print(json.dumps({"pid": pid, "alive_before": bool(pid and pid_alive(pid)), "killed": killed}))
        return 0

    print("usage: host_ctl.py start|status|stop")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
