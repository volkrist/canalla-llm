"""A task past the old 40-call / 20-file / 30-minute wall (real window, no VM).

The staging model is deterministic here on purpose: this is a regression for the *executor*, not a
claim of model-driven autonomy. It asked to write 45 files, which the old build refused after 40
tool calls and 20 files and then reported as a budget failure. With no fixed limit the task must
finish, and one category permission must cover every write instead of a dialog per file.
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
OUT = Path(__file__).resolve().parent / "long-task-e2e.json"
PROMPT = (
    "LONG_TASK: создай каталог longtask и 45 небольших модулей unit_00.py … unit_44.py, "
    "затем проверь результат."
)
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


def task_of(http: httpx.Client, chat_id: str) -> dict | None:
    rows = http.get("/tasks", params={"chat_id": chat_id}).json()
    return rows[0] if rows else None


def main() -> int:
    http = login()
    prefs = http.get("/tools/preferences").json()
    prefs.update(
        {
            "computer_mode": "ask",
            "autonomy_mode": "remember",
            "workspace_roots": [str(WORKSPACE)],
            # Explicitly unlimited: the point of the run.
            "task_max_tools": None,
            "task_max_files": None,
            "task_max_seconds": None,
            "task_max_plan_revisions": None,
        }
    )
    http.put("/tools/preferences", json=prefs)
    http.delete("/tools/permissions")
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

    dialogs: list[dict] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(CDP)
        context = browser.contexts[0]
        page = context.pages[0] if context.pages else context.new_page()
        page.set_default_timeout(40000)
        page.bring_to_front()
        page.reload()
        ensure_ui_session(page)
        page.get_by_role("button", name="New Chat", exact=False).first.click()
        page.wait_for_timeout(1200)

        before = {row["id"] for row in http.get("/chats").json()}
        page.get_by_role("textbox", name="Сообщение", exact=True).fill(PROMPT)
        page.get_by_role("button", name="Send", exact=True).click()
        chat_id = ""
        started = time.time()
        while time.time() < started + 30:
            for row in http.get("/chats").json():
                if row["id"] not in before and any(
                    item.get("role") == "user"
                    for item in http.get(f"/chats/{row['id']}/messages").json()
                ):
                    chat_id = row["id"]
                    break
            if chat_id:
                break
            page.wait_for_timeout(400)
        if not chat_id:
            raise SystemExit("the window created no chat for the message")

        remembered_category = False
        deadline = time.time() + 1800
        task: dict | None = None
        while time.time() < deadline:
            dialog = page.locator('[role="alertdialog"]')
            if dialog.count():
                run = (
                    http.get("/tools/runs", params={"chat_id": chat_id}).json()
                    or [{"tool_name": "?"}]
                )
                waiting = [row for row in run if row["status"] == "waiting_confirmation"]
                tool = str(waiting[0]["tool_name"]) if waiting else "?"
                category = str(waiting[0].get("category") or "") if waiting else ""
                if not remembered_category and category:
                    label = dialog.get_by_text(
                        "Разрешить все действия категории", exact=False
                    )
                    if label.count():
                        # A label click toggles the input; the button text is the proof that the
                        # React state really changed.
                        label.first.click()
                        button = dialog.get_by_role(
                            "button", name="Разрешить категорию здесь", exact=True
                        )
                        button.wait_for(state="visible", timeout=10000)
                        button.click()
                        remembered_category = True
                        dialogs.append({"tool": tool, "category": category, "action": "category"})
                    else:  # pragma: no cover - defensive, the category is known
                        dialog.get_by_role(
                            "button", name="Разрешить один раз", exact=True
                        ).click()
                        dialogs.append({"tool": tool, "category": category, "action": "once"})
                else:
                    dialog.get_by_role("button", name="Разрешить один раз", exact=True).click()
                    dialogs.append({"tool": tool, "category": category, "action": "once"})
                for _ in range(40):
                    if dialog.count() == 0:
                        break
                    page.wait_for_timeout(250)
                page.wait_for_timeout(300)
                continue
            task = task_of(http, chat_id)
            if task and task.get("status") in TERMINAL:
                break
            page.wait_for_timeout(500)

        page.screenshot(path=str(OUT.with_suffix(".png")))
        browser.close()

    if not task:
        raise SystemExit("no task reached a terminal state")
    detail = http.get(f"/tasks/{task['id']}").json() if task.get("id") else {}
    events = detail.get("events") or []
    compacted = [item for item in events if item.get("kind") == "CONTEXT_COMPACTED"]
    expect_compaction = os.environ.get("EXPECT_COMPACTION") == "1"
    report = {
        "kind": "long task past the old fixed budgets, real window",
        "chat": chat_id,
        "status": task["status"],
        "tool_calls_used": task.get("tool_calls_used"),
        "files_changed": task.get("files_changed"),
        "budgets": task.get("budgets"),
        "error_code": task.get("error_code"),
        "stop_reason": task.get("stop_reason"),
        "context_compactions": len(compacted),
        "compaction_examples": compacted[:2],
        "dialogs": dialogs,
        "category_remembered": remembered_category,
        "verdict": "PASS"
        if (
            task["status"] == "COMPLETED"
            and (task.get("tool_calls_used") or 0) >= 45
            and (task.get("files_changed") or 0) >= 40
            and (task.get("budgets") or {}).get("tools_max") is None
            and remembered_category
            and (not expect_compaction or compacted)
        )
        else "FAIL",
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
