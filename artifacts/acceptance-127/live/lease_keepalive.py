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
import os
import pathlib
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
SESSION = REPO / "artifacts" / "private" / "session.json"
LEASE_ENV = REPO / "artifacts" / "private" / "lease-controller.env"
BACKEND_DB = REPO / "artifacts" / "private" / "backend-data" / "data" / "alex.db"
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


def terminate_pod(pod_id: str) -> dict:
    """Stop the Pod from here, so a spent budget or a finished window never waits for the TTL.

    The keeper is the process that outlives the client. If it only stops renewing, the remote
    controller terminates after the TTL — and an aborted window kept billing for 49 minutes that
    way on 14 Dec 2026. The provider call is bounded and its answer is recorded.
    """
    import sys

    sys.path.insert(0, str(REPO / "scripts"))
    from runpod_api_tools import call, read_provider_secret, terminate

    key = os.environ.get("RUNPOD_API_KEY") or read_provider_secret()
    if not key:
        return {"ok": False, "reason": "no_provider_key"}
    result = terminate(key, pod_id)
    status, payload = call("/v2/pods", key)
    rows = (payload or {}).get("pods") if isinstance(payload, dict) else None
    alive = [
        row.get("id")
        for row in rows or []
        if str(row.get("status") or "").upper() in {"RUNNING", "CREATED", "STARTING"}
    ]
    return {"ok": status == 200 and not alive, "terminate": result, "alive": alive}


def active_task_stale(minutes: float, since: datetime | None = None) -> bool:
    """Is there a running task of THIS window whose journal has not moved for `minutes`?

    A heartbeat is not progress. The window is only worth its rate while a task is doing work;
    once the task has produced no event for ten minutes, the Pod is stopped instead of being kept
    alive by this process. A task that is genuinely working writes journal events, so a long
    prefill or a long test run is not mistaken for a hang.

    Only tasks touched since the Pod was created count: a leftover EXECUTING/WAITING row from an
    earlier session is not "this window's work". The first live run on 14 Dec 2026 stopped its
    brand-new Pod after 8 seconds because such a stale row existed in the shared acceptance
    database.
    """
    if minutes <= 0 or not BACKEND_DB.is_file():
        return False
    try:
        connection = sqlite3.connect(f"file:{BACKEND_DB}?mode=ro", uri=True, timeout=5)
        try:
            rows = connection.execute(
                "select status, updated_at from local_tasks "
                "where status not in ('COMPLETED','FAILED','STOPPED','CANCELLED') "
                "order by updated_at desc limit 20"
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return False
    if not rows:
        return False
    for row in rows:
        updated = str(row[1] or "")
        try:
            stamp = datetime.fromisoformat(updated.replace("Z", "+00:00"))
        except ValueError:
            continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        if since is not None and stamp < since:
            continue
        age = (datetime.now(timezone.utc) - stamp).total_seconds() / 60
        if age >= minutes:
            return True
    return False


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
    parser.add_argument("--cap-usd", type=float, default=0.0, help="directive GPU cap for all windows")
    parser.add_argument("--previous-spend-usd", type=float, default=0.0, help="GPU already spent before this window")
    parser.add_argument("--idle-minutes", type=float, default=10.0, help="stop when a live task has not moved for this long")
    args = parser.parse_args()
    session = pod()
    CURRENT["pod_id"] = session["pod_id"]
    try:
        created = datetime.fromisoformat(str(session.get("created_at") or "").replace("Z", "+00:00"))
    except ValueError:
        created = datetime.now(timezone.utc)
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    rate = Decimal(str(session.get("max_hourly") or 0))
    evidence = {"started_at": now(), "pod_id": session["pod_id"], "ttl_seconds": args.ttl,
                "cap_usd": args.cap_usd, "previous_spend_usd": args.previous_spend_usd,
                "interval_seconds": INTERVAL, "refreshes": []}
    deadline = time.monotonic() + args.minutes * 60
    while time.monotonic() < deadline:
        elapsed_minutes = (datetime.now(timezone.utc) - created).total_seconds() / 60
        projected = Decimal(str(args.previous_spend_usd)) + rate * Decimal(str(elapsed_minutes)) / Decimal(60)
        evidence["spend"] = {
            "elapsed_minutes": round(elapsed_minutes, 2),
            "projected_gpu_usd": str(round(projected, 6)),
            "cap_usd": args.cap_usd,
        }
        if args.cap_usd > 0 and projected > Decimal(str(args.cap_usd)):
            # The budget is enforced by the process that does not depend on the model, the backend
            # or the client. It stops the Pod itself instead of letting the TTL bill another five
            # minutes.
            evidence["stopped"] = "budget_exhausted"
            evidence["termination"] = terminate_pod(session["pod_id"])
            break
        if not args.once and active_task_stale(args.idle_minutes, since=created):
            evidence["stopped"] = "no_progress"
            evidence["termination"] = terminate_pod(session["pod_id"])
            break
        status, body = announce(session, args.ttl)
        evidence["refreshes"].append({"at": now(), "status": status, "body": body[:200]})
        evidence["refreshes"] = evidence["refreshes"][-480:]
        OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
        if status in {401, 403}:
            # The lease cannot be renewed any more, so the remote controller will expire it after
            # the TTL. Stop the Pod here instead of letting it bill for that grace period.
            evidence["stopped"] = "token_rejected"
            evidence["termination"] = terminate_pod(session["pod_id"])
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
    if "stopped" not in evidence:
        # The planned window is over. Stop the Pod here: leaving it to the lease TTL is how an
        # aborted window kept billing for 49 minutes on 14 Dec 2026.
        evidence["stopped"] = "window_closed"
        evidence["termination"] = terminate_pod(session["pod_id"])
    evidence["finished_at"] = now()
    evidence["total_refreshes"] = len(evidence["refreshes"])
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
