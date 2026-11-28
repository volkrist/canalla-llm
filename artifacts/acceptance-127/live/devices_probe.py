"""Is the device still online through the window's own host service?"""

from __future__ import annotations

import json
import time

import httpx

API = "http://127.0.0.1:8000"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"

with httpx.Client(timeout=30) as http:
    token = http.post(f"{API}/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    for tick in range(6):
        rows = http.get(f"{API}/tools/devices", headers=headers).json()
        print(tick, json.dumps(rows, ensure_ascii=False))
        if any(row.get("online") for row in rows):
            break
        time.sleep(2)
