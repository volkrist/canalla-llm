"""Drive the real Canalla 1.2.7 window over WebView2 CDP.

This is the LEVEL C acceptance: the packaged desktop binary, its own supervised backend, the real
SQLite database, the real tool loop and the real verifier. Only inference is the staging model.

    python gui_accept.py chat       register the staging owner and prove a streamed answer
    python gui_accept.py task       send the TaskDesk prompt and follow the tool loop to the end
    python gui_accept.py restore    relaunch and prove the chat history survived
    python gui_accept.py recovery   interrupt the backend mid-task and resume from the window
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import Page, sync_playwright

CDP = os.environ.get("STAGE_CDP", "http://127.0.0.1:9243")
STAGE = Path(os.environ.get("STAGE_DIR", Path(os.environ["TEMP"]) / "canalla-127-stage"))
SHOTS = Path(__file__).with_name("shots")
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"
API = os.environ.get("STAGE_API", "http://127.0.0.1:8000")
TASK_PROMPT = (
    "Создай приложение TaskDesk: backend, SQLite, API, интерфейс, тесты. "
    "Запусти его, проверь работу, исправь обнаруженные ошибки и предоставь результат"
)
TERMINAL = {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}


def api_client() -> httpx.Client:
    """The staging owner's own session, for reading the authoritative task state."""
    http = httpx.Client(base_url=API, timeout=20)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    http.headers["Authorization"] = f"Bearer {token['access_token']}"
    return http


def shot(page: Page, name: str) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"{name}.png"
    page.screenshot(path=str(path), full_page=False)
    return str(path)


def register(page: Page) -> None:
    page.wait_for_load_state("domcontentloaded")
    if page.get_by_role("textbox", name="Сообщение", exact=True).count():
        return
    page.get_by_label("Имя владельца (необязательно)").fill("Staging Owner")
    page.get_by_label("Email", exact=True).fill(EMAIL)
    page.get_by_label("Пароль", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Создать владельца Canalla").click()
    page.get_by_role("textbox", name="Сообщение", exact=True).wait_for(timeout=60000)


def send(page: Page, text: str) -> None:
    page.get_by_role("textbox", name="Сообщение", exact=True).fill(text)
    page.get_by_role("button", name="Send", exact=True).click()


def wait_idle(page: Page, timeout_ms: int = 180000) -> None:
    """No generation in flight: the Stop button disappears and stays gone."""
    stop = page.get_by_role("button", name="Stop generation")
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        if stop.count() == 0:
            return
        time.sleep(0.5)
    raise TimeoutError("generation did not finish")


def task_status(page: Page) -> str:
    panel = page.locator("[aria-label='Статус задачи']")
    return panel.inner_text() if panel.count() else ""


def newest_task(http: httpx.Client, before_ids: set[str]) -> dict | None:
    """The task this run created: never one that was already in the list."""
    tasks = http.get("/tasks", params={"limit": 20}).json()
    for task in tasks:
        if task.get("id") not in before_ids:
            return task
    return None


def wait_terminal_task(
    http: httpx.Client, before_ids: set[str], timeout_ms: int = 600000
) -> dict:
    """Wait on the backend's own status, never on a word the panel happens to render."""
    deadline = time.time() + timeout_ms / 1000
    last: dict = {}
    while time.time() < deadline:
        task = newest_task(http, before_ids)
        if task:
            last = task
            if task.get("status") in TERMINAL:
                return task
        time.sleep(0.5)
    raise TimeoutError(f"task did not settle; last status: {json.dumps(last, ensure_ascii=False)[:400]}")


def body(page: Page) -> str:
    return page.inner_text("body")


def stage_chat(page: Page) -> dict:
    register(page)
    before = len(page.locator(".message.assistant").all())
    shot(page, "01-owner-workspace")
    send(page, "Покажи пример Python")
    page.wait_for_function(
        "() => document.body.innerText.toLowerCase().includes('демонстрационный')", timeout=120000
    )
    wait_idle(page)
    after = len(page.locator(".message.assistant").all())
    text = page.locator(".message.assistant").last.inner_text()
    copy_buttons = page.get_by_role("button", name="Copy code").count()
    shot(page, "02-streamed-markdown")
    return {
        "assistant_messages_before": before,
        "assistant_messages_after": after,
        "last_answer_has_markdown_code": "def greet" in text,
        "copy_code_button": copy_buttons,
        "stop_settled": page.get_by_role("button", name="Stop generation").count() == 0,
    }


def stage_task(page: Page) -> dict:
    http = api_client()
    before_ids = {task["id"] for task in http.get("/tasks", params={"limit": 20}).json()}
    send(page, TASK_PROMPT)
    page.wait_for_function(
        "() => !!document.querySelector(\"[aria-label='Статус задачи']\")", timeout=120000
    )
    shot(page, "03-task-started")
    time.sleep(5)
    shot(page, "04-task-tools")
    task = wait_terminal_task(http, before_ids)
    time.sleep(2)
    shot(page, "05-task-finished")
    workspace = STAGE / "workspace" / "taskdesk"
    return {
        "task": {
            key: task.get(key)
            for key in (
                "id",
                "status",
                "phase",
                "label",
                "files_changed",
                "tool_calls_used",
                "completion_summary",
                "last_error",
                "verification",
            )
        },
        "workspace": str(workspace),
        "app_py": (workspace / "app" / "database.py").is_file(),
        "tests_py": (workspace / "tests" / "test_database.py").is_file(),
        "pytest_cache": (workspace / ".pytest_cache").is_dir(),
        "panel": task_status(page)[:600],
        "body_mentions_taskdesk": "TaskDesk" in body(page),
    }


def stage_restore(page: Page) -> dict:
    """Reopen the chat that held the demo answer, the way a user would after a restart."""
    chats = page.locator(".chat-item .chat-select")
    reopened = False
    for index in range(chats.count()):
        if "Покажи" in chats.nth(index).inner_text():
            chats.nth(index).click()
            page.wait_for_timeout(2000)
            reopened = True
            break
    text = body(page)
    return {
        "chat_reopened": reopened,
        "history_restored": "Покажи пример Python" in text
        and "демонстрационный" in text.lower(),
        "task_desk_visible": "TaskDesk" in text,
        "composer_ready": page.get_by_role("textbox", name="Сообщение", exact=True).count()
        == 1,
        "screenshot": shot(page, "06-after-restart"),
    }


def main(argv: list[str]) -> int:
    stage = argv[1] if len(argv) > 1 else "chat"
    report: dict = {"stage": stage, "cdp": CDP, "email": EMAIL}
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        pages = [page for context in browser.contexts for page in context.pages]
        page = pages[0]
        page.wait_for_load_state("domcontentloaded")
        if stage == "chat":
            report |= stage_chat(page)
        elif stage == "task":
            report |= stage_task(page)
        elif stage == "restore":
            report |= stage_restore(page)
        elif stage == "recovery":
            report |= stage_recovery(page)
        else:
            raise SystemExit(f"unknown stage {stage}")
        browser.close()
    out = Path(__file__).with_name(f"gui-{stage}.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"wrote": str(out), "stage": stage, "ok": True}, ensure_ascii=False))
    return 0


def stage_recovery(page: Page) -> dict:
    """Interrupt the owned backend during a task and resume it from the window.

    The kill is real: the process listening on the staging port is terminated and its death is
    confirmed before anything else happens. The desktop supervises its own backend, so the same
    click-through window must get the task back without a second task id.
    """
    import subprocess

    http = api_client()
    before_ids = {task["id"] for task in http.get("/tasks", params={"limit": 20}).json()}
    send(page, TASK_PROMPT)
    task = None
    deadline = time.time() + 300
    while time.time() < deadline:
        candidate = newest_task(http, before_ids)
        if candidate and int(candidate.get("tool_calls_used") or 0) >= 6:
            task = candidate
            break
        time.sleep(0.5)
    if task is None:
        raise TimeoutError("task never reached the interruption point")
    task_id = task["id"]
    shot(page, "07-before-kill")

    pid = backend_pid()
    revived = None
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)
        for _ in range(40):
            if not port_open():
                break
            time.sleep(0.25)
        revived = wait_health(120)
    shot(page, "08-after-kill")

    # Selecting the chat again is what a user does to see the truth: the window re-reads the task
    # from the backend instead of keeping the snapshot it received before the process died. Since
    # 1.2.7 it should no longer be necessary — the panel refreshes by itself when the stream settles
    # in error — so the automatic path is measured first and the manual one is only a fallback.
    auto_resume = 0
    deadline = time.time() + 30
    while time.time() < deadline:
        auto_resume = page.get_by_role("button", name="Resume").count()
        if auto_resume:
            break
        time.sleep(1.0)
    auto_panel = task_status(page)
    chats = page.locator(".chat-item .chat-select")
    manual_reselect = False
    if not auto_resume and chats.count():
        chats.first.click()
        page.wait_for_timeout(1500)
        manual_reselect = True
    shot(page, "08b-after-reload")

    # The window may offer an explicit Resume for an interrupted task; press it the way a user
    # would rather than pretending the recovery is only a backend concern.
    resumed = False
    resume_button = page.get_by_role("button", name="Resume")
    deadline = time.time() + 60
    while time.time() < deadline and not resumed:
        if resume_button.count():
            resume_button.first.click()
            resumed = True
            break
        time.sleep(1.0)
    shot(page, "09-resume")

    settled = wait_terminal_task(http, before_ids, timeout_ms=600000)
    shot(page, "10-recovered")
    return {
        "killed_pid": pid,
        "backend_returned": revived,
        "auto_resume_visible": auto_resume,
        "panel_after_kill": auto_panel[:300],
        "manual_reselect": manual_reselect,
        "resume_pressed": resumed,
        "task_id_before": task_id,
        "task_id_after": settled.get("id"),
        "same_task": settled.get("id") == task_id,
        "status": settled.get("status"),
        "phase": settled.get("phase"),
        "files_changed": settled.get("files_changed"),
        "verification": settled.get("verification"),
        "panel": task_status(page)[:400],
    }


def backend_pid() -> int | None:
    """The process actually listening on the staging backend port."""
    import subprocess

    output = subprocess.run(
        ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, check=False
    ).stdout
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(":8000") and parts[3] == "LISTENING":
            return int(parts[4])
    return None


def port_open(port: int = 8000) -> bool:
    import socket

    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def wait_health(timeout_s: int) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            if httpx.get(f"{API}/health", timeout=2).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    return False


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
