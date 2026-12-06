"""Which context window did the running staging backend actually load?"""

from __future__ import annotations

import json

import httpx

API = "http://127.0.0.1:8000"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"

with httpx.Client(timeout=30) as http:
    token = http.post(f"{API}/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()[
        "access_token"
    ]
    headers = {"Authorization": f"Bearer {token}"}
    chats = http.get(f"{API}/chats", headers=headers).json()
    chat_id = chats[0]["id"]
    usage = http.post(f"{API}/chats/{chat_id}/context-usage", headers=headers).json()
    print(json.dumps({k: usage.get(k) for k in ("limit_tokens", "used_tokens", "percent")}, indent=1))
