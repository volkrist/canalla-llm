"""Resume the interrupted staging task from the window, after the backend kill.

One-off driver for the observation step: stop the queued task that is waiting for the workspace,
select the chat that owns the interrupted task, press Resume, and report what the window shows.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8000"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"


def api() -> httpx.Client:
    http = httpx.Client(base_url=BASE, timeout=20)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    http.headers["Authorization"] = f"Bearer {token['access_token']}"
    return http


def main() -> int:
    http = api()
    report: dict = {}
    tasks = http.get("/tasks", params={"limit": 5}).json()
    queued = next((task for task in tasks if task["status"] == "WAITING_WORKSPACE"), None)
    interrupted = next((task for task in tasks if task["status"] == "INTERRUPTED"), None)
    if queued:
        report["stop_queued"] = http.post(f"/tasks/{queued['id']}/stop").status_code
    report["interrupted"] = interrupted and interrupted["id"]
    report["chat_of_interrupted"] = interrupted and interrupted.get("chat_id")

    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp("http://127.0.0.1:9243")
        page = [page for context in browser.contexts for page in context.pages][0]
        chats = page.locator(".chat-item .chat-select")
        report["chats"] = chats.count()
        titles = [chats.nth(index).inner_text()[:40] for index in range(chats.count())]
        report["chat_titles"] = titles
        # The interrupted task's chat is the one that is not the newest (a new chat was made after).
        for index in range(min(chats.count(), 3)):
            chats.nth(index).click()
            page.wait_for_timeout(1200)
            status = page.locator("[aria-label='Статус задачи']")
            if status.count() and "Прервано" in status.inner_text():
                report["selected_index"] = index
                break
        resume = page.get_by_role("button", name="Resume")
        report["resume_visible"] = resume.count()
        if resume.count():
            resume.first.click()
            page.wait_for_timeout(2000)
            report["resume_pressed"] = True
        report["panel_after_click"] = (
            page.locator("[aria-label='Статус задачи']").inner_text()
            if page.locator("[aria-label='Статус задачи']").count()
            else ""
        )
        page.screenshot(path=str(Path(__file__).with_name("shots") / "11-resuming.png"))
        browser.close()

    deadline = time.time() + 300
    last = None
    while time.time() < deadline:
        rows = http.get("/tasks", params={"limit": 5}).json()
        last = next((row for row in rows if row["id"] == (interrupted or {}).get("id")), None)
        if last and last["status"] in {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}:
            break
        time.sleep(1)
    report["final"] = last and {
        key: last[key] for key in ("id", "status", "phase", "files_changed", "tool_calls_used")
    }
    report["verification"] = last and last.get("verification")
    out = Path(__file__).with_name("resume-once.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"wrote": str(out), "final": report["final"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
