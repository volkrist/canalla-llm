"""Task-scoped permissions in the real window: remember, autonomy, revocation (no VM).

A rule is by design bound to a task's workspace, so this harness drives a real autonomous task with
the deterministic staging model (real window, real backend, real SQLite, real tools, real pytest):

1. task A builds a project; the first `write_file` and `create_directory` are allowed **and
   remembered**, every later call of those tools runs with no dialog;
2. the rule exists with the right user, workspace and tool;
3. task B in a new chat of the same workspace also runs those tools with no dialog;
4. revoking the rules makes the next task ask again.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

API = "http://127.0.0.1:8000"
CDP = "http://127.0.0.1:9243"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"
WORKSPACE = Path.home() / "AppData" / "Local" / "Temp" / "canalla-127-stage" / "workspace"
OUT = Path(__file__).resolve().parent / "permissions-task-e2e.json"
PROMPT = "Создай приложение TaskDesk в workspace: база и тесты, прогони pytest."
REMEMBER_TOOLS = {"write_file", "create_directory"}
TERMINAL = {"COMPLETED", "FAILED", "STOPPED"}


def login() -> httpx.Client:
    http = httpx.Client(base_url=API, timeout=60)
    response = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    response.raise_for_status()
    http.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return http


def ensure_ui_session(page) -> None:
    try:
        page.get_by_test_id("ai-connection").wait_for(state="visible", timeout=20000)
        return
    except Exception:  # noqa: BLE001
        pass
    if page.get_by_role("button", name="Регистрация", exact=True).count():
        page.get_by_role("button", name="Уже есть аккаунт? Войти как обычно").click()
    page.get_by_label("Email", exact=True).fill(EMAIL)
    page.get_by_label("Пароль", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Войти", exact=True).click()
    page.get_by_test_id("ai-connection").wait_for(state="visible", timeout=30000)


def pending(http: httpx.Client, chat_id: str) -> dict | None:
    rows = http.get("/tools/runs", params={"chat_id": chat_id}).json()
    waiting = [row for row in rows if row["status"] == "waiting_confirmation"]
    return waiting[0] if waiting else None


def task_of(http: httpx.Client, chat_id: str) -> dict | None:
    rows = http.get("/tasks", params={"chat_id": chat_id}).json()
    return rows[0] if rows else None


def open_chat(page) -> None:
    """Start a fresh chat through the window itself and let its state settle."""
    page.get_by_role("button", name="New Chat", exact=False).first.click()
    page.wait_for_timeout(1200)


def send(page, http: httpx.Client, text: str) -> str:
    """Send through the composer and return the chat the window created for it."""
    before = {row["id"] for row in http.get("/chats").json()}
    box = page.get_by_role("textbox", name="Сообщение", exact=True)
    box.fill(text)
    page.get_by_role("button", name="Send", exact=True).click()
    deadline = time.time() + 30
    while time.time() < deadline:
        for row in http.get("/chats").json():
            if row["id"] in before:
                continue
            messages = http.get(f"/chats/{row['id']}/messages").json()
            if any(item.get("role") == "user" for item in messages):
                return row["id"]
        page.wait_for_timeout(400)
    raise SystemExit("the window created no chat for the message")


def drive(
    page,
    http: httpx.Client,
    chat_id: str,
    remembered: set[str],
    deadline_seconds: int = 420,
) -> dict:
    """Answer dialogs while the task runs. Returns what was asked and what was answered."""
    seen: list[dict] = []
    deadline = time.time() + deadline_seconds
    while time.time() < deadline:
        dialog = page.locator('[role="alertdialog"]')
        if dialog.count():
            run = pending(http, chat_id) or {}
            tool = str(run.get("tool_name") or "?")
            remember = tool in REMEMBER_TOOLS and tool not in remembered
            if remember:
                page.get_by_label("Запомнить мой выбор для этого рабочего пространства").check()
                page.get_by_role("button", name="Разрешить и запомнить здесь", exact=True).click()
                remembered.add(tool)
                action = "allow+remember"
            else:
                page.get_by_role("button", name="Разрешить один раз", exact=True).click()
                action = "allow-once"
            seen.append({"tool": tool, "action": action})
            for _ in range(40):
                if dialog.count() == 0:
                    break
                page.wait_for_timeout(250)
            page.wait_for_timeout(400)
            continue
        task = task_of(http, chat_id)
        if task and task.get("status") in TERMINAL:
            return {"status": task["status"], "dialogs": seen}
        page.wait_for_timeout(500)
    task = task_of(http, chat_id)
    return {"status": (task or {}).get("status", "TIMEOUT"), "dialogs": seen, "timeout": True}


def main() -> int:
    http = login()
    prefs = http.get("/tools/preferences").json()
    prefs.update(
        {
            "computer_mode": "ask",
            "autonomy_mode": "remember",
            "workspace_roots": [str(WORKSPACE)],
        }
    )
    http.put("/tools/preferences", json=prefs)
    http.delete("/tools/permissions")
    # A task left waiting by an earlier probe keeps its workspace reservation by design. Stop those
    # before the run, so this harness measures the rules and not a stale queue.
    for row in http.get("/tasks").json():
        if row.get("status") not in TERMINAL:
            http.post(f"/tasks/{row['id']}/stop")
    time.sleep(2)
    WORKSPACE.mkdir(parents=True, exist_ok=True)

    deadline = time.time() + 90
    while time.time() < deadline:
        if any(row.get("online") for row in http.get("/tools/devices").json()):
            break
        time.sleep(2)
    else:
        raise SystemExit("the device host never came online")

    run_at = int(time.time())
    remembered: set[str] = set()
    report: dict = {"kind": "task-scoped permissions in the real Tauri window", "tasks": []}

    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(CDP)
        context = browser.contexts[0]
        page = context.pages[0] if context.pages else context.new_page()
        page.set_default_timeout(40000)
        page.bring_to_front()
        page.reload()
        ensure_ui_session(page)

        # --- task A: remember each tool once ------------------------------------------------
        open_chat(page)
        chat_a = send(page, http, PROMPT)
        first = drive(page, http, chat_a, remembered)
        if first["status"] == "INTERRUPTED" and not first["dialogs"]:
            # The window aborted the stream in its first moments (the restore after a reload can
            # still be settling). Record it, then start a clean chat: the product keeps the
            # interrupted task resumable, this harness needs a task that actually ran.
            report["aborted_first_send"] = True
            open_chat(page)
            chat_a = send(page, http, PROMPT)
            first = drive(page, http, chat_a, remembered)
        rules = [row for row in http.get("/tools/permissions").json() if not row["revoked"]]
        report["tasks"].append(
            {"name": "A", "chat": chat_a, **first, "rules": [row["tool_name"] for row in rules]}
        )
        assert first["status"] == "COMPLETED", first
        asked = [item["tool"] for item in first["dialogs"]]
        assert asked.count("write_file") == 1, asked
        assert asked.count("create_directory") == 1, asked
        workspace_rules = {row["tool_name"]: row["workspace"] for row in rules}
        expected = os.path.normcase(os.path.normpath(str(WORKSPACE)))
        for tool in REMEMBER_TOOLS:
            assert workspace_rules.get(tool) == expected, (tool, workspace_rules)

        # --- task B: the same rules cover the next task in the same workspace ---------------
        open_chat(page)
        chat_b = send(page, http, PROMPT)
        second = drive(page, http, chat_b, remembered)
        report["tasks"].append({"name": "B", "chat": chat_b, **second})
        assert second["status"] == "COMPLETED", second
        tools_b = [item["tool"] for item in second["dialogs"]]
        assert "write_file" not in tools_b, tools_b
        assert "create_directory" not in tools_b, tools_b

        # --- revocation asks again ----------------------------------------------------------
        http.delete("/tools/permissions")
        open_chat(page)
        chat_c = send(page, http, PROMPT)
        third = drive(page, http, chat_c, remembered, deadline_seconds=180)
        report["tasks"].append({"name": "C", "chat": chat_c, **third})
        tools_c = [item["tool"] for item in third["dialogs"]]
        assert "write_file" in tools_c or "create_directory" in tools_c, tools_c

        # --- trusted workspace: ordinary in-root actions need no click ------------------------
        prefs = http.get("/tools/preferences").json()
        prefs.update({"computer_mode": "trusted", "autonomy_mode": "trusted"})
        http.put("/tools/preferences", json=prefs)
        # The composer carries a per-turn override; the user picks it right next to the box.
        open_chat(page)
        page.get_by_label("Computer mode", exact=True).select_option("trusted")
        chat_d = send(page, http, PROMPT)
        fourth = drive(page, http, chat_d, remembered)
        report["tasks"].append({"name": "D", "chat": chat_d, **fourth})
        assert fourth["status"] == "COMPLETED", fourth
        assert fourth["dialogs"] == [], fourth

        page.screenshot(path=str(OUT.with_suffix(".png")))
        browser.close()

    report["verdict"] = "PASS"
    report["remembered"] = sorted(remembered)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
