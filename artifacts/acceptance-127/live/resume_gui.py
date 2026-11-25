"""Resume the interrupted LIVE task from the real window, approving the paid start once.

The task row survived the backend restart and the policy stop of its Pod. Selecting the chat that
owns it re-reads the truth; Resume then drives the product's own demand path, which asks for the
paid-start confirmation exactly as it would for a user.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9243"
API = "http://127.0.0.1:8000"
HERE = Path(__file__).resolve().parent
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"


def api() -> httpx.Client:
    http = httpx.Client(base_url=API, timeout=30)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    http.headers["Authorization"] = f"Bearer {token['access_token']}"
    return http


def main() -> int:
    http = api()
    report: dict = {}
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = [p for c in browser.contexts for p in c.pages][0]
        page.wait_for_load_state("domcontentloaded")
        for _ in range(30):
            if page.get_by_role("textbox", name="Сообщение", exact=True).count():
                break
            page.wait_for_timeout(1000)
        chats = page.locator(".chat-item .chat-select")
        chosen = None
        for index in range(min(chats.count(), 6)):
            chats.nth(index).click()
            page.wait_for_timeout(2500)
            panel = page.locator("[aria-label='Статус задачи']")
            text = panel.inner_text() if panel.count() else ""
            if "Прервано" in text or "Прервано" in text or "Resume" in text:
                chosen = index
                report["panel_before"] = text[:300]
                break
        report["chat_index"] = chosen
        resume = page.get_by_role("button", name="Resume")
        report["resume_visible"] = resume.count()
        if resume.count():
            resume.first.click()
            report["resume_pressed"] = True
        approved = 0
        deadline = time.time() + 420
        composer_busy = False
        while time.time() < deadline:
            allow = page.get_by_role("button", name="Разрешить один раз")
            if allow.count():
                allow.first.click()
                approved += 1
                page.wait_for_timeout(2500)
            status = http.get("/tasks", params={"limit": 5}).json()
            task = next((row for row in status if row["status"] == "INTERRUPTED"), None)
            compute = http.get("/compute/status").json()
            if compute.get("state") in {"gpu_found", "creating", "starting_pod", "loading_model", "ready"}:
                composer_busy = True
            if compute.get("state") in {"ready", "generating"}:
                break
            page.wait_for_timeout(3000)
        report["approvals"] = approved
        report["compute"] = http.get("/compute/status").json()
        report["llm"] = http.get("/llm/status").json()
        page.screenshot(path=str(HERE / "shots" / "live-06-resume-waiting.png"))
        browser.close()
    (HERE / "live-resume-gui.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8"
    )
    print(json.dumps({"resume": report.get("resume_pressed"), "compute": (report.get("compute") or {}).get("state")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
