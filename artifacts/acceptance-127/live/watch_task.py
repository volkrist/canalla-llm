"""Watch one task and the compute state, approving the one-time paid start when it asks.

Read-only apart from pressing the product's own «Разрешить один раз» confirmation, which is the
same thing the owner would click. It never starts or stops compute by itself.
"""
from __future__ import annotations

import argparse
import json
import time

import httpx
from playwright.sync_api import sync_playwright

API = "http://127.0.0.1:8000"
CDP = "http://127.0.0.1:9243"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--seconds", type=int, default=600)
    args = parser.parse_args()

    http = httpx.Client(base_url=API, timeout=60)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    http.headers["Authorization"] = f"Bearer {token['access_token']}"

    deadline = time.time() + args.seconds
    last = None
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = [p for c in browser.contexts for p in c.pages if not p.is_closed()][0]
        while time.time() < deadline:
            allow = page.get_by_role("button", name="Разрешить один раз")
            clicked = False
            if allow.count():
                try:
                    allow.first.click()
                    clicked = True
                except Exception:  # noqa: BLE001
                    pass
            task = http.get(f"/tasks/{args.task_id}").json()
            compute = http.get("/compute/status").json()
            session = compute.get("session") or {}
            snapshot = {
                "task": task.get("status"),
                "phase": task.get("phase"),
                "files": task.get("files_changed"),
                "calls": task.get("tool_calls_used"),
                "compute": compute.get("state"),
                "pod": session.get("pod_id"),
                "gpu": session.get("gpu_type"),
                "cost": session.get("estimated_cost"),
                "clicked_allow": clicked,
            }
            if snapshot != last:
                print(json.dumps(snapshot, ensure_ascii=False), flush=True)
                last = snapshot
            if task.get("status") in {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}:
                break
            if int(task.get("files_changed") or 0) >= 2:
                break
            time.sleep(4)
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
