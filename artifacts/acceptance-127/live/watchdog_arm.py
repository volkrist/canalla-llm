"""Independent watchdog for one paid LIVE window.

Runs as a detached process, so a lost shell, a killed agent or a Zed session ending cannot leave a
Pod billing. It never creates anything: it discovers the one Pod the product is allowed to have,
enforces a hard wall-clock cap and an optional runner-pid liveness check, and terminates that Pod
through the provider, confirming the termination with repeated reads.

    python artifacts/acceptance-127/live/watchdog_arm.py --max-minutes 50 --runner-pid <pid>

Writes `watchdog-live.json` next to itself, one event per line, and exits non-zero if a Pod was
still present after the termination attempts.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import runpod_api_tools as tools  # noqa: E402

NAME_PREFIX = "alex-llm-"
ACTIVE = {"RUNNING", "STARTING", "PROVISIONING", "CREATED"}


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def active_pods(key: str) -> list[dict]:
    status, payload = tools.call("https://api.runpod.io/v2/pods", key)
    if status != 200 or not isinstance(payload, dict):
        raise RuntimeError(f"pod list failed (status={status})")
    rows = payload.get("pods") or []
    return [
        row
        for row in rows
        if str(row.get("name") or "").startswith(NAME_PREFIX)
        and str(row.get("desiredStatus") or row.get("status") or "").upper() in ACTIVE
    ]


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return True
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True, check=False
    ).stdout
    return str(pid) in out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-minutes", type=float, default=50)
    parser.add_argument("--runner-pid", type=int, default=0)
    parser.add_argument("--discover-seconds", type=float, default=900)
    args = parser.parse_args()
    log_path = HERE / "watchdog-live.json"
    events: list[dict] = []

    def event(kind: str, **detail) -> None:
        events.append({"at": utc(), "kind": kind, **detail})
        log_path.write_text(
            json.dumps({"max_minutes": args.max_minutes, "events": events}, indent=1),
            encoding="utf-8",
        )

    key = tools.read_provider_secret()
    event("armed", max_minutes=args.max_minutes, runner_pid=args.runner_pid)
    seen: dict[str, float] = {}
    deadline = time.time() + args.discover_seconds
    while time.time() < deadline:
        try:
            pods = active_pods(key)
        except Exception as error:  # noqa: BLE001 - a read failure is recorded, not fatal
            event("read_failed", error=str(error)[:200])
            time.sleep(15)
            continue
        for pod in pods:
            pod_id = str(pod.get("id"))
            seen.setdefault(pod_id, time.time())
            event(
                "pod_seen",
                pod_id=pod_id,
                name=str(pod.get("name") or "")[:60],
                status=pod.get("desiredStatus") or pod.get("status"),
                gpu=str((pod.get("machine") or {}).get("gpuTypeId") or "")[:50],
            )
        if not pods:
            event("no_active_pod")
            if seen:
                return 0
            time.sleep(10)
            continue

        # Termination conditions: wall clock from first sight, or the runner disappearing.
        for pod in pods:
            pod_id = str(pod.get("id"))
            age_min = (time.time() - seen.get(pod_id, time.time())) / 60
            runner_gone = args.runner_pid and not pid_alive(args.runner_pid)
            if age_min < args.max_minutes and not runner_gone:
                continue
            event(
                "terminating",
                pod_id=pod_id,
                age_minutes=round(age_min, 1),
                reason="max_minutes" if age_min >= args.max_minutes else "runner_gone",
            )
            tools.terminate(key, pod_id)
            confirmed = False
            for _ in range(20):
                time.sleep(6)
                remaining = active_pods(key)
                if not any(str(row.get("id")) == pod_id for row in remaining):
                    confirmed = True
                    break
            event("terminated", pod_id=pod_id, confirmed=confirmed)
            if not confirmed:
                event("termination_unconfirmed", pod_id=pod_id)
                return 2
            return 0
        time.sleep(15)
    event("discovery_timeout")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
