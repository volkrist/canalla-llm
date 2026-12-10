"""A26 — keep the independent lease alive for the one Pod of this LIVE session.

The product backend announces its Pod from the compute tick, but the acceptance backend runs in
`static` connection mode and never drives compute, so the harness owns the lease directly. This
process refreshes it every minute; if it stops - crash, machine off, network gone - the controller
on the gateway host terminates the Pod after `TTL` and verifies it through the provider.

    python artifacts/acceptance-127/live/lease_keepalive.py --minutes 240
"""

from __future__ import annotations

import argparse
import json
import pathlib
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
SESSION = REPO / "artifacts" / "private" / "session.json"
LEASE_ENV = REPO / "artifacts" / "private" / "lease-controller.env"
OUT = HERE / "a26-lease-keepalive.json"
CURRENT: dict = {"pod_id": ""}
URL = "https://gateway.12testers.store/lease"
TTL = 300
INTERVAL = 60.0


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def token() -> str:
    for line in LEASE_ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith("CANALLA_LEASE_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no controller token")


def pod() -> dict:
    data = json.loads(SESSION.read_text(encoding="utf-8"))
    return {
        "pod_id": data["pod_id"],
        "gpu": data.get("gpu") or "",
        "max_hourly": float(data.get("rate") or data.get("hourly_rate") or 0) or 2.19,
        "created_at": data.get("created_at") or "",
        "intent_id": data.get("intent_id") or "live-acceptance-1-2-12",
        "session_id": data.get("session_id") or "live-acceptance-1.2.12",
    }


def announce(session: dict, ttl: int = TTL) -> tuple[int, str]:
    body = json.dumps(
        {
            "pod_id": session["pod_id"],
            "session_id": session["session_id"],
            "intent_id": session["intent_id"],
            "ttl_seconds": int(ttl),
            "gpu": session["gpu"],
            "max_hourly": session["max_hourly"],
            "created_at": session["created_at"],
        }
    ).encode()
    request = urllib.request.Request(
        URL,
        data=body,
        method="POST",
        headers={
            "Authorization": "Bearer " + token(),
            "Content-Type": "application/json",
            "User-Agent": "canalla-llm/lease-keepalive",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, response.read(400).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, (error.read(300) or b"").decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        return 0, f"{type(error).__name__}: {error}"


def lease_status() -> str | None:
    """The controller's own view of this lease. None when it cannot be read."""
    request = urllib.request.Request(
        URL, headers={"Authorization": "Bearer " + token(), "User-Agent": "canalla-llm/lease-keepalive"}
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = json.loads(response.read())
    except Exception:  # noqa: BLE001 - an unreadable status is not an exit reason
        return None
    for row in payload.get("leases") or []:
        if row.get("pod_id") == CURRENT["pod_id"]:
            return str(row.get("status"))
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=240)
    parser.add_argument("--ttl", type=int, default=TTL, help="lease TTL in seconds")
    parser.add_argument("--once", action="store_true", help="announce once and exit (A26 test)")
    args = parser.parse_args()
    session = pod()
    CURRENT["pod_id"] = session["pod_id"]
    evidence = {"started_at": now(), "pod_id": session["pod_id"], "ttl_seconds": args.ttl,
                "interval_seconds": INTERVAL, "refreshes": []}
    deadline = time.monotonic() + args.minutes * 60
    while time.monotonic() < deadline:
        status, body = announce(session, args.ttl)
        evidence["refreshes"].append({"at": now(), "status": status, "body": body[:200]})
        evidence["refreshes"] = evidence["refreshes"][-480:]
        OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
        if status in {401, 403}:
            evidence["stopped"] = "token_rejected"
            break
        # The helper must not outlive the session it serves. The Pod gone, the lease closed, or a
        # changed session file all end it: a keepalive that renews a terminated Pod is exactly what
        # kept a dead resource "protected" for 59 minutes after it had stopped.
        state = lease_status()
        if state in {"terminated", "released", "failed"}:
            evidence["stopped"] = f"lease_{state}"
            break
        try:
            current = pod()
        except Exception:  # noqa: BLE001 - a vanished session file ends the helper
            evidence["stopped"] = "session_file_unreadable"
            break
        if current["pod_id"] != CURRENT["pod_id"]:
            evidence["stopped"] = "session_changed"
            break
        if args.once:
            evidence["stopped"] = "once"
            break
        time.sleep(INTERVAL)
    evidence["finished_at"] = now()
    evidence["total_refreshes"] = len(evidence["refreshes"])
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
