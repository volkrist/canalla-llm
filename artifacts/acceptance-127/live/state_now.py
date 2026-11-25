"""Authenticated read of the staging compute + task state (read-only, no Pod actions)."""
import json
import sys

import httpx

API = "http://127.0.0.1:8000"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"

http = httpx.Client(base_url=API, timeout=40)
token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
http.headers["Authorization"] = f"Bearer {token.get('access_token', '')}"

out = {}
for path in ("/compute/status", "/health"):
    try:
        out[path] = http.get(path).json()
    except Exception as exc:  # noqa: BLE001
        out[path] = f"{type(exc).__name__}: {exc}"

status = out["/compute/status"]
if isinstance(status, dict):
    out["/compute/status"] = {
        k: status.get(k)
        for k in ("state", "reason", "session", "policy", "allocation", "operation_id")
    }

rows = http.get("/tasks", params={"limit": 10}).json()
out["tasks"] = [
    {
        k: r.get(k)
        for k in ("id", "title", "status", "phase", "files_changed", "tool_calls_used", "created_at")
    }
    for r in rows
]
print(json.dumps(out, indent=1, ensure_ascii=False, default=str)[:6000])
