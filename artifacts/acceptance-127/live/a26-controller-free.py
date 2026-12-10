"""A26 — prove the deployed allocation-intent lifecycle end to end, without creating a Pod.

The two rules this exercises are the ones a client crash used to fall through:

1. A lease registration without a registered allocation intent is refused (422). The shared
   controller token is not an identity, and a Pod id alone is not proof of ownership.
2. An intent whose Pod never appeared is *reconciled*: after its bounded window the controller
   looks the declared name up at the provider, finds nothing, and closes the intent as abandoned.
   It creates nothing and terminates nothing.

The LIVE half of A26 — a real Pod terminated through the provider API — is `a26_remote.py`.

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
INTENT = "a26-free-proof-0001"
NAME = "alex-llm-a26-free-proof-0001"
SESSION = "a26-free-proof"
WINDOW = 60


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def token() -> str:
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith("CANALLA_LEASE_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no controller token in artifacts/private/lease-controller.env")


def call(method: str, path: str, payload: dict | None = None) -> tuple[int, object]:
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {
        "Authorization": "Bearer " + token(),
        "User-Agent": "canalla-llm/a26-free",
        "X-Lease-Session": SESSION,
    }
    if body:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(URL + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        raw = error.read() or b""
        try:
            return error.code, json.loads(raw or b"{}")
        except ValueError:
            return error.code, raw.decode("utf-8", "replace")


def listing() -> dict:
    status, payload = call("GET", "")
    return payload if isinstance(payload, dict) else {}


def intent_row() -> dict:
    for row in listing().get("intents") or []:
        if row.get("intent_id") == INTENT:
            return row
    return {}


def main() -> int:
    evidence: dict = {"read_at": now(), "controller": URL, "steps": []}
    # 1. The old shape: a Pod id and a session, no intent. It must be refused, not guarded.
    status, payload = call(
        "POST",
        "",
        {
            "pod_id": POD,
            "ttl_seconds": 60,
            "session_id": SESSION,
            "gpu": "none",
            "max_hourly": 0,
        },
    )
    evidence["steps"].append({"lease_without_intent": status, "response": payload})
    refusal_ok = status == 422 and isinstance(payload, dict) and payload.get("error") == "intent_required"

    # 2. A real intent for a name that will never exist. The reconciler must close it.
    status, payload = call(
        "POST",
        "/intent",
        {
            "intent_id": INTENT,
            "pod_name": NAME,
            "session_id": SESSION,
            "ttl_seconds": WINDOW,
            "gpu": "none",
            "max_hourly": 0,
            "session_budget": 1.0,
        },
    )
    evidence["steps"].append({"intent_registered": status, "response": payload})
    intent_ok = status == 200

    deadline = time.monotonic() + WINDOW + 180
    final: dict = {}
    started = time.monotonic()
    while time.monotonic() < deadline:
        time.sleep(10)
        final = intent_row()
        if final.get("status") in {"abandoned", "claimed"}:
            break
    evidence["intent_after_window"] = final
    evidence["elapsed_seconds"] = round(time.monotonic() - started, 1)
    evidence["leases_for_intent"] = [
        row for row in listing().get("leases") or [] if row.get("intent_id") == INTENT
    ]
    evidence["verdict"] = (
        "PASS"
        if refusal_ok and intent_ok and final.get("status") == "abandoned" and not evidence["leases_for_intent"]
        else "FAIL"
    )
    evidence["meaning"] = (
        "A lease without a registered allocation intent was refused, and an intent whose Pod never "
        "appeared was closed as abandoned by the controller after its bounded window. No lease was "
        "created and nothing was terminated; this proves the ownership and reconciliation rules, "
        "not the termination of a billing Pod."
    )
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(evidence, ensure_ascii=False, indent=1))
    return 0 if evidence["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
