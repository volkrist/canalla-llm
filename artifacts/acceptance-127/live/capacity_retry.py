"""Bounded capacity retry for one Pod: never creates a second one, never waits on hardware.

`live_session.py start` returns 2 only when no compatible offer is bookable, before any provider
create request. That is the only exit this wrapper retries; every other exit means a Pod may exist
and the caller must look at it instead of trying again.

    python artifacts/acceptance-127/live/capacity_retry.py --minutes 12
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable if Path(sys.executable).is_file() else sys.executable
OUT = HERE / "capacity-retry.json"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=12)
    parser.add_argument("--interval", type=float, default=25)
    args = parser.parse_args()
    deadline = time.monotonic() + args.minutes * 60
    attempts = []
    while time.monotonic() < deadline:
        started = time.time()
        completed = subprocess.run(
            [PY, "live_session.py", "start"], cwd=str(HERE), capture_output=True, text=True, timeout=1800
        )
        row = {
            "at": now(),
            "exit": completed.returncode,
            "seconds": round(time.time() - started, 1),
            "tail": (completed.stdout or "").strip().splitlines()[-2:],
        }
        attempts.append(row)
        OUT.write_text(json.dumps({"attempts": attempts}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(row, ensure_ascii=False), flush=True)
        if completed.returncode == 0:
            # `live_session.start` registers the Pod with the independent controller immediately
            # after the create and arms its own keeper, so a second keeper here would only be a
            # duplicate heartbeat. The event log records the one it armed.
            print(json.dumps({"armed": True, "owner": "live_session.start"}), flush=True)
            return 0
        if completed.returncode != 2:
            # A Pod may exist now. Never retry into a second one.
            print(json.dumps({"armed": False, "stop": "non_capacity_exit"}), flush=True)
            return completed.returncode
        time.sleep(args.interval)
    print(json.dumps({"armed": False, "stop": "window_closed", "attempts": len(attempts)}), flush=True)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
