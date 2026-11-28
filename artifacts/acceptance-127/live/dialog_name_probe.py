"""What is the real dialog's accessible name?"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

API = "http://127.0.0.1:8000"
CDP = "http://127.0.0.1:9243"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"
WORKSPACE = Path.home() / "AppData" / "Local" / "Temp" / "canalla-127-stage" / "workspace"
TITLE = f"Name {int(time.time())}"


def login() -> httpx.Client:
    http = httpx.Client(base_url=API, timeout=60)
    response = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    response.raise_for_status()
    http.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return http


def main() -> int:
    http = login()
    chat = http.post("/chats", json={"title": TITLE}).json()
    chat_id = chat["id"]

    def worker() -> None:
        with http.stream(
            "POST",
            "/tools/execute",
            json={
                "chat_id": chat_id,
                "name": "write_file",
                "arguments": {"path": str(WORKSPACE / "name-one.txt"), "content": "name\n"},
            },
            timeout=300,
        ) as response:
            for _ in response.iter_lines():
                pass

    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(CDP)
        page = browser.contexts[0].pages[0]
        page.bring_to_front()
        page.reload()
        page.get_by_test_id("ai-connection").wait_for(state="visible", timeout=30000)
        page.get_by_role("button", name=TITLE, exact=True).click()
        page.wait_for_timeout(1200)
        threading.Thread(target=worker, daemon=True).start()

        node = page.locator('[role="alertdialog"]').first
        node.wait_for(state="visible", timeout=20000)
        info = page.evaluate(
            """() => {
                 const d = document.querySelector('[role="alertdialog"]');
                 if (!d) return null;
                 const label = d.getAttribute('aria-label');
                 const by = d.getAttribute('aria-labelledby');
                 const target = by ? document.getElementById(by) : null;
                 return {
                   tag: d.tagName,
                   ariaLabel: label,
                   labelledby: by,
                   labelledText: target ? target.innerText.slice(0, 80) : null,
                   heading: (d.querySelector('h2, h1, strong') || {}).innerText || null,
                   text: d.innerText.slice(0, 120),
                 };
               }"""
        )
        named = page.get_by_role("alertdialog", name="Подтвердить внешнее действие").count()
        print("dialog", json.dumps(info, ensure_ascii=False, indent=1))
        print("matches_named_selector", named)
        print("aria_snapshot", page.locator('[role="alertdialog"]').first.aria_snapshot())
        page.get_by_role("button", name="Отмена", exact=True).click()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
