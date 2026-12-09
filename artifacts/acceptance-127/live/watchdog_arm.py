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


def identity_of(path: Path) -> dict:
    if not path.is_file():
        raise SystemExit(
            f"identity file {path} is missing: a name prefix is not proof of ownership, so the "
            "watchdog refuses to terminate anything it cannot bind to this session"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def owned(rows: list[dict], identity: dict) -> list[dict]:
    """The Pod this session created — by id when known, otherwise by name, start time and volume.

    `name.startswith("alex-llm-")` was the only check before. Any other session, or a stale Pod
    from an earlier run, matched it, so the watchdog could terminate work it did not own. The
    keeper writes this identity before the Pod exists, which is what makes the binding exact.
    """
    wanted_name = str(identity.get("name") or "")
    wanted_id = str(identity.get("pod_id") or "")
    wanted_volume = str(identity.get("volume_id") or "")
    created_after = str(identity.get("created_after") or "")
    out = []
    for row in rows:
        if str(row.get("desiredStatus") or row.get("status") or "").upper() not in ACTIVE:
            continue
        if wanted_id and str(row.get("id")) != wanted_id:
            continue
        if wanted_name and str(row.get("name") or "") != wanted_name:
            continue
        if wanted_volume:
            mounted = {
                str(item.get("volumeId"))
                for item in ((row.get("mounts") or {}).get("network") or [])
            }
            if wanted_volume not in mounted:
                continue
        if created_after and str(row.get("createdAt") or "") < created_after:
            continue
        out.append(row)
    return out


def active_pods(key: str, identity: dict) -> list[dict]:
    status, payload = tools.call("https://api.runpod.io/v2/pods", key)
    if status != 200 or not isinstance(payload, dict):
        raise RuntimeError(f"pod list failed (status={status})")
    return owned(payload.get("pods") or [], identity)


def pid_alive(pid: int) -> bool:
    """Whether a process exists, without parsing localised `tasklist` output.

    `tasklist /FI "PID eq N"` returns text in the console code page, and under this shell its output
    arrived mangled, so a *running* keeper looked gone. The watchdog then terminated a healthy Pod
    18 seconds after it started. OpenProcess + GetExitCodeProcess is locale-free and is the same
    check the product's own verifier uses.
    """
    if pid <= 0:
        return True
    if sys.platform == "win32":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-minutes", type=float, default=50)
    parser.add_argument("--runner-pid", type=int, default=0)
    parser.add_argument("--discover-seconds", type=float, default=900)
    parser.add_argument("--identity", default="", help="path to the pod identity written by the keeper")
    args = parser.parse_args()
    log_path = HERE / "watchdog-live.json"
    events: list[dict] = []

    def event(kind: str, **detail) -> None:
        events.append({"at": utc(), "kind": kind, **detail})
        log_path.write_text(
            json.dumps({"max_minutes": args.max_minutes, "events": events}, indent=1),
            encoding="utf-8",
        )

    identity = identity_of(Path(args.identity)) if args.identity else {}
    if not identity:
        event("refused", reason="no_identity")
        print("refusing to run without an identity: a name prefix does not prove ownership")
        return 4
    key = tools.read_provider_secret()
    event("armed", max_minutes=args.max_minutes, runner_pid=args.runner_pid, identity=identity)
    seen: dict[str, float] = {}
    deadline = time.time() + args.discover_seconds
    while time.time() < deadline:
        try:
            pods = active_pods(key, identity)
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
                remaining = active_pods(key, identity)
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
