"""Staging state: tool preferences, task chat, and the workspace the task was given."""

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
    task = http.get(f"/tasks/{task_id}").json()
    print("TASK", json.dumps({k: task.get(k) for k in ("id", "chat_id", "workspace", "project_id")}, indent=1))
    print("PREFS", json.dumps(http.get("/tools/preferences").json(), ensure_ascii=False, indent=1)[:2500])
    chats = http.get("/chats").json()
    chat = next((row for row in chats if row["id"] == task.get("chat_id")), None)
    print("CHAT", json.dumps(chat, ensure_ascii=False, indent=1)[:1000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
