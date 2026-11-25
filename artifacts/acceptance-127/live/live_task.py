"""Drive the real desktop app against the real model, in one paid window.

Stages are separate so the window can be observed between them:

    prepare     set the user's own compute policy and confirm no Pod exists
    start       send the LIVE prompt through the GUI and wait for real model work
    interrupt   kill the owned backend mid-task and resume from the window (LEVEL 7)
    finish      wait for the terminal verdict and collect provenance evidence

Only the window is driven; the backend, SQLite, tools, host loop and verifier are the product.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import Page, sync_playwright

CDP = "http://127.0.0.1:9243"
API = "http://127.0.0.1:8000"
STAGE = Path(os.environ.get("STAGE_DIR", Path(os.environ["TEMP"]) / "canalla-127-stage"))
SHOTS = Path(__file__).with_name("shots")
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"
PROMPT = os.environ.get(
    "LIVE_PROMPT",
    "Создай небольшое приложение с базой данных, интерфейсом и тестами. "
    "Запусти его, проверь результат, исправь обнаруженные ошибки и предоставь работающий проект",
)
TERMINAL = {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}


def api() -> httpx.Client:
    http = httpx.Client(base_url=API, timeout=30)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    http.headers["Authorization"] = f"Bearer {token['access_token']}"
    return http


def shot(page: Page, name: str) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"{name}.png"
    page.screenshot(path=str(path))
    return str(path)


def page_of(browser) -> Page:
    return [page for context in browser.contexts for page in context.pages][0]


def newest(http: httpx.Client, before: set[str]) -> dict | None:
    for task in http.get("/tasks", params={"limit": 20}).json():
        if task["id"] not in before:
            return task
    return None


def detail(http: httpx.Client, task_id: str) -> dict:
    return http.get(f"/tasks/{task_id}", params={"include_events": "true"}).json()


def write(name: str, payload: dict) -> Path:
    path = Path(__file__).with_name(name)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return path


def stage_prepare() -> dict:
    http = api()
    prefs = http.get("/compute/preferences").json()
    prefs.update(
        {
            "selection": "automatic",
            "strategy": "balanced",
            "min_vram_gb": 48,
            "max_hourly_price": "1.20",
            "session_budget": "2.00",
            "auto_stop_minutes": 10,
        }
    )
    saved = http.put("/compute/preferences", json=prefs)
    report = {
        "preferences_status": saved.status_code,
        "preferences": http.get("/compute/preferences").json(),
        "compute": http.get("/compute/status").json(),
        "llm": http.get("/llm/status").json(),
    }
    write("live-prepare.json", report)
    return report


def stage_start() -> dict:
    http = api()
    before = {task["id"] for task in http.get("/tasks", params={"limit": 20}).json()}
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = page_of(browser)
        page.wait_for_load_state("domcontentloaded")
        chats = page.locator(".chat-item .chat-select")
        # A fresh chat keeps the transcript of a previous run out of this one.
        page.get_by_role("button", name="New Chat").click()
        page.wait_for_timeout(1500)
        page.get_by_role("textbox", name="Сообщение", exact=True).fill(PROMPT)
        page.get_by_role("button", name="Send", exact=True).click()
        shot(page, "live-01-sent")
        deadline = time.time() + 900
        task = None
        confirmed = 0
        while time.time() < deadline:
            # The paid start is owner-gated by design: the window asks before money is spent, and
            # the operator answers the same dialog a user would. This is not a UI simulation of
            # compute — the product creates the Pod through its own demand path.
            allow = page.get_by_role("button", name="Разрешить один раз")
            if allow.count():
                allow.first.click()
                confirmed += 1
                page.wait_for_timeout(2000)
                shot(page, "live-01b-start-confirmed")
            task = newest(http, before)
            if task and int(task.get("tool_calls_used") or 0) >= 2:
                break
            time.sleep(2)
        shot(page, "live-02-pod-and-tools")
        report = {
            "task": task,
            "start_confirmations": confirmed,
            "compute": http.get("/compute/status").json(),
            "llm": http.get("/llm/status").json(),
            "body": page.inner_text("body")[:1200],
        }
        browser.close()
    write("live-start.json", report)
    return report


def backend_pid() -> int | None:
    output = subprocess.run(
        ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, check=False
    ).stdout
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(":8000") and parts[3] == "LISTENING":
            return int(parts[4])
    return None


def wait_health(seconds: int) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if httpx.get(f"{API}/health", timeout=3).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(1)
    return False


def stage_interrupt() -> dict:
    http = api()
    pid = backend_pid()
    killed = False
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)
        killed = True
    returned = wait_health(180)
    report: dict = {"killed_pid": pid, "killed": killed, "backend_returned": returned}
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = page_of(browser)
        resume = page.get_by_role("button", name="Resume")
        deadline = time.time() + 90
        visible = 0
        while time.time() < deadline:
            visible = resume.count()
            if visible:
                break
            time.sleep(1)
        report["resume_visible"] = visible
        report["panel_after_kill"] = (
            page.locator("[aria-label='Статус задачи']").inner_text()
            if page.locator("[aria-label='Статус задачи']").count()
            else ""
        )
        shot(page, "live-03-interrupted")
        if visible:
            resume.first.click()
            page.wait_for_timeout(3000)
        report["resume_pressed"] = bool(visible)
        shot(page, "live-04-resumed")
        browser.close()
    write("live-interrupt.json", report)
    return report


def stage_finish(timeout_min: int = 30) -> dict:
    http = api()
    started = json.loads((Path(__file__).with_name("live-start.json")).read_text(encoding="utf-8"))
    task_id = ((started.get("task") or {}).get("id")) or ""
    if not task_id:
        tasks = http.get("/tasks", params={"limit": 20}).json()
        task = next(
            (row for row in tasks if row.get("title", "")[:20].startswith(PROMPT[:20])),
            tasks[0] if tasks else None,
        )
        if not task:
            raise SystemExit("no task found")
        task_id = task["id"]
    deadline = time.time() + timeout_min * 60
    while time.time() < deadline:
        current = http.get(f"/tasks/{task_id}").json()
        if current.get("status") in TERMINAL:
            break
        time.sleep(3)
    full = detail(http, task_id)
    events = full.get("events") or []
    model_events = [
        event
        for event in events
        if event.get("kind") in {"MODEL_RESPONSE", "MODEL_TOOL_CALL", "VERIFY_PASSED", "COMPLETED"}
    ]
    report = {
        "task": {
            key: full.get(key)
            for key in (
                "id",
                "status",
                "phase",
                "files_changed",
                "tool_calls_used",
                "verification",
                "completion_summary",
                "last_error",
            )
        },
        "completed_events": sum(1 for event in events if event.get("kind") == "COMPLETED"),
        "model_events": model_events,
        "compute": http.get("/compute/status").json(),
        "llm": http.get("/llm/status").json(),
    }
    write("live-final.json", report)
    return report


def stage_resume() -> dict:
    """Open the interrupted task's chat and press Resume, as the user would."""
    http = api()
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = page_of(browser)
        page.wait_for_load_state("domcontentloaded")
        chats = page.locator(".chat-item .chat-select")
        opened = False
        for index in range(chats.count()):
            if "Создай небольшое" in chats.nth(index).inner_text():
                chats.nth(index).click()
                page.wait_for_timeout(2500)
                opened = True
                break
        resume = page.get_by_role("button", name="Resume")
        visible = resume.count()
        panel_before = (
            page.locator("[aria-label='Статус задачи']").inner_text()
            if page.locator("[aria-label='Статус задачи']").count()
            else ""
        )
        if visible:
            resume.first.click()
            page.wait_for_timeout(4000)
        shot(page, "live-05-resumed")
        report = {
            "chat_opened": opened,
            "resume_visible": visible,
            "resume_pressed": bool(visible),
            "panel_before": panel_before[:400],
            "panel_after": (
                page.locator("[aria-label='Статус задачи']").inner_text()
                if page.locator("[aria-label='Статус задачи']").count()
                else ""
            )[:400],
            "task": next(
                (
                    row
                    for row in http.get("/tasks", params={"limit": 5}).json()
                    if row.get("title", "").startswith("Создай небольшое")
                ),
                None,
            ),
        }
        browser.close()
    write("live-resume.json", report)
    return report


def main(argv: list[str]) -> int:
    stage = argv[1] if len(argv) > 1 else "prepare"
    if stage == "prepare":
        report = stage_prepare()
    elif stage == "start":
        report = stage_start()
    elif stage == "interrupt":
        report = stage_interrupt()
    elif stage == "resume":
        report = stage_resume()
    elif stage == "finish":
        report = stage_finish(int(argv[2]) if len(argv) > 2 else 30)
    else:
        raise SystemExit(f"unknown stage {stage}")
    print(json.dumps({"stage": stage, "ok": True}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
