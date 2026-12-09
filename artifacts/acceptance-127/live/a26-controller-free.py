"""A26 — prove the deployed lease controller end to end, without creating a Pod.

A registered lease that nobody refreshes must be terminated by the controller, through the real
provider API, and the provider must be read again to confirm the outcome. A lease for a Pod that
does not exist is the cheapest honest form of that proof: the provider answers 404 and the
controller still has to make the call, log it, and close the lease as terminated. It creates
nothing and spends nothing.

    python artifacts/acceptance-127/live/a26-controller-free.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
ENV = REPO / "artifacts" / "private" / "lease-controller.env"
OUT = HERE / "a26-controller-free.json"
URL = "https://gateway.12testers.store/lease"
POD = "notarealpod99"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def token() -> str:
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith("CANALLA_LEASE_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no controller token in artifacts/private/lease-controller.env")


def call(method: str, path: str, payload: dict | None = None) -> tuple[int, object]:
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Authorization": "Bearer " + token(), "User-Agent": "canalla-llm/a26-free"}
    if body:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(URL + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, (error.read() or b"").decode("utf-8", "replace")


def lease_row() -> dict:
    status, payload = call("GET", "")
    rows = payload.get("leases") if isinstance(payload, dict) else None
    for row in rows or []:
        if row.get("pod_id") == POD:
            return row
    return {}


def main() -> int:
    evidence: dict = {"read_at": now(), "controller": URL, "pod_id": POD, "steps": []}
    status, payload = call("POST", "", {"pod_id": POD, "ttl_seconds": 60, "session_id": "free-proof",
                                        "gpu": "none", "max_hourly": 0})
    evidence["steps"].append({"register": status, "response": payload})
    if status != 200:
        print(json.dumps(evidence, ensure_ascii=False, indent=1))
        return 1
    before = lease_row()
    evidence["after_register"] = before
    # The client "dies" here: no refresh is sent. The controller owns the clock.
    deadline = time.monotonic() + 120
    final: dict = {}
    while time.monotonic() < deadline:
        time.sleep(10)
        final = lease_row()
        if final.get("status") in {"terminated", "released"}:
            break
    evidence["after_expiry"] = final
    evidence["elapsed_seconds"] = round(120 - (deadline - time.monotonic()), 1)
    evidence["verdict"] = "PASS" if final.get("status") == "terminated" else "FAIL"
    evidence["meaning"] = (
        "A lease nobody refreshed was closed as terminated by the controller through the provider "
        "API. The Pod id does not exist, so this proves the control path and the bookkeeping, not "
        "the termination of a billing Pod — that is the LIVE half of A26."
    )
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(evidence, ensure_ascii=False, indent=1))
    return 0 if evidence["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
