"""Resume one task and hold the stream until it is terminal.

Closing the resume stream early interrupts the task (observed: 6 tool calls, then INTERRUPTED). This
process keeps the connection open and records every SSE event, so a detached run can be followed from
the task row instead of being cut off by a shell timeout.

    python artifacts/acceptance-127/live/resume_and_watch.py <task_id> <out.json> [budget]
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

API = "http://127.0.0.1:8010"
EMAIL = "live-owner-127@example.com"
PASSWORD = "live-owner-password-127"
TERMINAL = {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main() -> int:
    task_id, out_path = sys.argv[1], Path(sys.argv[2])
    budget = float(sys.argv[3]) if len(sys.argv) > 3 else 3600.0
    http = httpx.Client(base_url=API, timeout=60)
    token = http.post(
        "/auth/login", json={"email": EMAIL, "password": PASSWORD}
    )
    token.raise_for_status()
    headers = {"Authorization": "Bearer " + token.json()["access_token"]}
    started = time.time()
    events: list[dict] = []
    error = ""
    try:
        with http.stream(
            "POST",
            f"/tasks/{task_id}/resume",
            json={},
            headers=headers,
            timeout=httpx.Timeout(budget, connect=30),
        ) as response:
            for line in response.iter_lines():
                if line.startswith("data:"):
                    payload = line[5:].strip()
                    if payload in {"", "[DONE]"}:
                        continue
                    try:
                        events.append(json.loads(payload))
                    except ValueError:
                        events.append({"raw": payload[:400]})
                if time.time() - started > budget:
                    error = "budget"
                    break
    except httpx.HTTPError as exc:
        error = f"{type(exc).__name__}: {exc}"
    status = ""
    for _ in range(30):
        try:
            row = httpx.get(f"{API}/tasks/{task_id}", headers=headers, timeout=30).json()
            status = str(row.get("status") or "")
        except (httpx.HTTPError, ValueError):
            status = ""
        if status in TERMINAL:
            break
        time.sleep(2)
    out_path.write_text(
        json.dumps(
            {
                "task_id": task_id,
                "finished_at": now(),
                "elapsed_seconds": round(time.time() - started, 1),
                "stream_error": error,
                "status": status,
                "events": events[-400:],
                "event_count": len(events),
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(json.dumps({"task_id": task_id, "status": status, "event_count": len(events),
                      "stream_error": error}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
