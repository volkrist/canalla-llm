"""What did the preferences round-trip actually store, and what does the policy see?"""

from __future__ import annotations

import json

import httpx

API = "http://127.0.0.1:8000"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"

with httpx.Client(timeout=30) as http:
    token = http.post(f"{API}/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    before = http.get(f"{API}/tools/preferences", headers=headers).json()
    print("before", json.dumps(before, ensure_ascii=False, indent=1))
    probe = dict(before)
    probe.update({"computer_mode": "trusted", "autonomy_mode": "trusted"})
    http.put(f"{API}/tools/preferences", headers=headers, json=probe)
    after = http.get(f"{API}/tools/preferences", headers=headers).json()
    print("after", json.dumps({k: after[k] for k in ("computer_mode", "autonomy_mode", "workspace_roots")}, ensure_ascii=False, indent=1))
