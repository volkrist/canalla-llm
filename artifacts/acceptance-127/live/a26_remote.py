"""A26 — the client disappears and the remote controller stops the paid Pod by itself.

This is deliberately *not* a graceful shutdown and not a local terminate: the only renewer of the
remote lease is stopped, nothing else is done, and the Pod must disappear because the controller on
the gateway host decided so. The provider API is read afterwards to confirm that no billing
continues, and the Network Volumes must still exist.

    python artifacts/acceptance-127/live/a26_remote.py --ttl 120

Exit codes: 0 = the controller terminated the Pod and the provider confirms it;
2 = the deadline passed (an operator may terminate the Pod by hand, and that run is **not** a PASS);
3 = the guard was not ready before the test.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SESSION = REPO / "artifacts" / "private" / "session.json"
LEASE_ENV = REPO / "artifacts" / "private" / "lease-controller.env"
OUT = HERE / "a26-remote-controller.json"
URL = "https://gateway.12testers.store/lease"
SESSION_ID = "live-acceptance-1.2.12"
VOLUMES = ("uwgeaie5b0", "y92bt25ru8")

sys.path.insert(0, str(REPO / "scripts"))


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def token() -> str:
    for line in LEASE_ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith("CANALLA_LEASE_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no controller token")


def call(path: str, *, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {
        "Authorization": "Bearer " + token(),
        "User-Agent": "canalla-llm/a26-remote",
        "Content-Type": "application/json",
    }
    request = urllib.request.Request(URL + path, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw or b"{}")
        except ValueError:
            return error.code, {"raw": raw[:200].decode("utf-8", "replace")}


def provider_pod(pod_id: str) -> dict | None:
    from runpod_api_tools import call as provider_call, key_or_exit

    status, body = provider_call(f"https://rest.runpod.io/v1/pods/{pod_id}", key_or_exit())
    if status == 404:
        return None
    if not isinstance(body, dict):
        return {"status": status, "body": str(body)[:200]}
    return body


def volumes() -> list[str]:
    from runpod_api_tools import call as provider_call, key_or_exit

    status, body = provider_call("https://rest.runpod.io/v1/networkvolumes", key_or_exit())
    if isinstance(body, list):
        rows = body
    elif isinstance(body, dict):
        rows = body.get("data") or body.get("networkVolumes") or []
    else:
        return []
    return sorted(str(row.get("id")) for row in rows if isinstance(row, dict))


def stop_local_renewers() -> list[int]:
    """Kill every lease keepalive process. This is the *client vanishing*, not a clean release."""
    killed: list[int] = []
    listing = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
            "Where-Object { $_.CommandLine -like '*lease_keepalive.py*' } | "
            "ForEach-Object { $_.ProcessId }",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    for line in (listing.stdout or "").splitlines():
        line = line.strip()
        if not line.isdigit():
            continue
        pid = int(line)
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        killed.append(pid)
    return killed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ttl", type=int, default=120)
    parser.add_argument("--deadline", type=int, default=420, help="seconds to wait for the controller")
    args = parser.parse_args()

    session = json.loads(SESSION.read_text(encoding="utf-8"))
    pod_id = session["pod_id"]
    evidence: dict = {
        "criterion": "A26 independent GPU lifecycle",
        "started_at": now(),
        "pod_id": pod_id,
        "ttl_seconds": args.ttl,
        "controller": URL,
        "steps": [],
    }

    status, ready = call("/ready")
    evidence["ready"] = {"http": status, "body": ready}
    if status != 200 or ready.get("ready") is not True:
        OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
        return 3

    status, registered = call(
        "",
        method="POST",
        payload={
            "pod_id": pod_id,
            "session_id": SESSION_ID,
            "intent_id": session.get("intent_id") or "live-acceptance-1-2-12",
            "ttl_seconds": args.ttl,
            "gpu": session.get("gpu") or "",
            "max_hourly": float(session.get("rate") or 2.19),
            "created_at": session.get("created_at") or "",
        },
    )
    evidence["registered"] = {"http": status, "body": registered}
    if status != 200:
        OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
        return 3

    before = provider_pod(pod_id)
    evidence["provider_before"] = (
        None
        if before is None
        else {"id": before.get("id"), "status": before.get("desiredStatus"), "cost": before.get("costPerHr")}
    )
    evidence["local_renewers_killed"] = stop_local_renewers()
    evidence["client_gone_at"] = now()
    started = time.monotonic()

    terminated_at = None
    provider_gone_at = None
    record = None
    while time.monotonic() - started < args.deadline:
        status, listing = call("/")
        record = next(
            (row for row in (listing or {}).get("leases") or [] if row.get("pod_id") == pod_id),
            None,
        )
        state = str((record or {}).get("status") or "")
        evidence["steps"].append({"at": now(), "http": status, "state": state,
                                  "detail": (record or {}).get("detail"),
                                  "risk": (record or {}).get("risk")})
        if state in {"terminated", "released", "failed"} and terminated_at is None:
            terminated_at = now()
        if provider_pod(pod_id) is None:
            provider_gone_at = now()
            break
        time.sleep(10)

    evidence["terminated_by_controller_at"] = terminated_at
    evidence["provider_absent_at"] = provider_gone_at
    evidence["record"] = record
    evidence["volumes_after"] = volumes()
    evidence["volumes_intact"] = all(item in evidence["volumes_after"] for item in VOLUMES)
    evidence["finished_at"] = now()
    evidence["verdict"] = (
        "PASS"
        if terminated_at and provider_gone_at and evidence["volumes_intact"]
        else "NOT_CONFIRMED"
    )
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        json.dumps(
            {
                "verdict": evidence["verdict"],
                "terminated_by_controller_at": terminated_at,
                "provider_absent_at": provider_gone_at,
                "volumes_intact": evidence["volumes_intact"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if evidence["verdict"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
