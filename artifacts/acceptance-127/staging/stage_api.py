"""Authenticated reads/writes against the staging backend, for verification only.

Logs in as the staging owner (an account that exists only in %TEMP%) and reports the real state the
window is working from.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

BASE = os.environ.get("STAGE_API", "http://127.0.0.1:8000")
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"
STAGE = Path(os.environ.get("STAGE_DIR", Path(os.environ["TEMP"]) / "canalla-127-stage"))


def client() -> httpx.Client:
    http = httpx.Client(base_url=BASE, timeout=20)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    http.headers["Authorization"] = f"Bearer {token['access_token']}"
    return http


def main(argv: list[str]) -> int:
    action = argv[1] if len(argv) > 1 else "status"
    report: dict = {"action": action, "base": BASE}
    http = client()
    if action in {"status", "trust", "status-only"}:
        report["llm"] = http.get("/llm/status").json()
        report["compute"] = http.get("/compute/status").json()
        report["tools"] = http.get("/tools/preferences").json()
        report["backends"] = http.get("/status").json()
    if action == "trust":
        prefs = http.get("/tools/preferences").json()
        prefs["workspace_roots"] = [str(STAGE / "workspace")]
        prefs["computer_mode"] = "trusted"
        prefs["tor_mode"] = "off"
        answer = http.put("/tools/preferences", json=prefs)
        report["put"] = answer.status_code
        report["put_body"] = answer.text[:500]
        report["saved"] = http.get("/tools/preferences").json()
    out = Path(__file__).with_name("stage-api.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
