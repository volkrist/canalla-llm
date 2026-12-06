"""Inspect one staging task (read-only, no host action)."""

from __future__ import annotations

import json
import sys

import httpx

API = "http://127.0.0.1:8000"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"


def main() -> int:
    task_id = sys.argv[1]
    http = httpx.Client(base_url=API, timeout=30)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()[
        "access_token"
    ]
    http.headers["Authorization"] = f"Bearer {token}"
    task = http.get(f"/tasks/{task_id}", params={"include_events": "true"}).json()
    print(
        json.dumps(
            {
                key: task.get(key)
                for key in (
                    "status",
                    "current_phase",
                    "current_step",
                    "last_error",
                    "tool_calls_used",
                    "verification",
                    "pause_requested",
                    "stop_requested",
                )
            },
            ensure_ascii=False,
            indent=1,
            default=str,
        )[:4000]
    )
    events = task.get("events") or []
    print(
        json.dumps(
            [
                {"kind": e.get("kind"), "payload": e.get("payload")}
                for e in events[-12:]
            ],
            ensure_ascii=False,
            indent=1,
            default=str,
        )[:6000]
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
