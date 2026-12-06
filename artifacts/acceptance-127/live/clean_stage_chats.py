"""Clear staging chats and report the paired device (staging data root only)."""

from __future__ import annotations

import json

import httpx

API = "http://127.0.0.1:8000"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"


def main() -> int:
    http = httpx.Client(base_url=API, timeout=60)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()[
        "access_token"
    ]
    http.headers["Authorization"] = f"Bearer {token}"
    chats = http.get("/chats").json()
    removed = 0
    for chat in chats:
        response = http.delete(f"/chats/{chat['id']}")
        if response.status_code < 400:
            removed += 1
    devices = http.get("/tools/devices").json()
    print(json.dumps({"chats_before": len(chats), "removed": removed, "devices": devices}, ensure_ascii=False, indent=1)[:2000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
