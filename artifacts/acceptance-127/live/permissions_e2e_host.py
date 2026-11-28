"""Real-window permission chain on the native Windows host (no VM).

The shipped frontend bundle inside the real Tauri shell, a real tool execution through the device
host, and a run created **by the backend**, not by the window's own stream:

1. a `write_file` call parks on a confirmation and the panel learns about it by itself;
2. "Разрешить один раз" closes the dialog, the tool completes and the file exists;
3. asking to remember on a run that has no workspace answers honestly: the decision holds for this
   exact payload, the product says the rule was **not** stored, and no rule exists;
4. the next call asks again — an unscoped run cannot silently acquire a standing permission;
5. "Отмена" writes nothing.

Remember, workspace binding, autonomy and revocation for a *task-scoped* run are covered by
`permissions_task_e2e.py`, because a rule is by design bound to a task's workspace.
"""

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
OUT = Path(__file__).resolve().parent / "permissions-e2e-host.json"
TITLE = f"Perm E2E Host {int(time.time())}"
DIALOG = "Подтвердить внешнее действие"


def login() -> httpx.Client:
    http = httpx.Client(base_url=API, timeout=60)
    response = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    response.raise_for_status()
    http.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return http


def ensure_ui_session(page) -> None:
    # After a reload the window restores its session asynchronously; checking the login form too
    # early made the harness try to fill fields that were about to disappear.
    try:
        page.get_by_test_id("ai-connection").wait_for(state="visible", timeout=20000)
        return
    except Exception:  # noqa: BLE001 - the login form is the fallback
        pass
    if page.get_by_role("button", name="Регистрация", exact=True).count():
        page.get_by_role("button", name="Уже есть аккаунт? Войти как обычно").click()
    page.get_by_label("Email", exact=True).fill(EMAIL)
    page.get_by_label("Пароль", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Войти", exact=True).click()
    page.get_by_test_id("ai-connection").wait_for(state="visible", timeout=30000)


def execute(http: httpx.Client, chat_id: str, name: str, arguments: dict, events: list) -> None:
    """Run the tool and keep the SSE open until the executor finishes."""

    def worker() -> None:
        try:
            with http.stream(
                "POST",
                "/tools/execute",
                json={"chat_id": chat_id, "name": name, "arguments": arguments},
                timeout=300,
            ) as response:
                event_name = ""
                for line in response.iter_lines():
                    if line.startswith("event:"):
                        event_name = line.split(":", 1)[1].strip()
                    elif line.startswith("data:"):
                        payload = line.split(":", 1)[1].strip()
                        try:
                            body = json.loads(payload)
                        except ValueError:
                            continue
                        events.append({"event": event_name, "data": body})
        except Exception as error:  # noqa: BLE001 - recorded, not fatal
            events.append({"event": "client_error", "data": {"error": str(error)[:200]}})

    threading.Thread(target=worker, daemon=True).start()


def wait_run(http: httpx.Client, chat_id: str, seconds: int = 20) -> str:
    deadline = time.time() + seconds
    while time.time() < deadline:
        rows = http.get("/tools/runs", params={"chat_id": chat_id}).json()
        pending = [row for row in rows if row["status"] == "waiting_confirmation"]
        if pending:
            return pending[0]["id"]
        time.sleep(0.3)
    raise SystemExit("no waiting_confirmation run appeared")


def wait_events(events: list, seconds: int = 60) -> dict:
    deadline = time.time() + seconds
    while time.time() < deadline:
        for item in events:
            body = item.get("data") or {}
            if item["event"] == "tool" and body.get("status") in {"completed", "failed", "stopped"}:
                return item
            if item["event"] in {"tool_error", "error", "client_error"}:
                return item
        time.sleep(0.3)
    return events[-1] if events else {}


def wait_dialog(page, http: httpx.Client, chat_id: str, seconds: int = 45):
    """Wait for the confirmation panel and say exactly what the window did if it never comes."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        role = page.get_by_role("alertdialog", name=DIALOG)
        if role.count():
            return role.first
        css = page.locator('[role="alertdialog"]')
        if css.count():
            return css.first
        page.wait_for_timeout(500)
    rows = http.get("/tools/runs", params={"chat_id": chat_id}).json()
    dump = page.evaluate(
        """() => ({
             visibility: document.visibilityState,
             alertdialogs: document.querySelectorAll('[role="alertdialog"]').length,
             allow: Array.from(document.querySelectorAll('button')).filter((b) => (b.innerText || '').includes('Разрешить')).length,
             text: document.body.innerText.slice(-400),
           })"""
    )
    page.screenshot(path=str(OUT.with_suffix(".png")))
    raise SystemExit(
        "no dialog: runs="
        + json.dumps([{k: row[k] for k in ("id", "status")} for row in rows], ensure_ascii=False)
        + " page="
        + json.dumps(dump, ensure_ascii=False)
    )


def main() -> int:
    http = login()
    chat = http.post("/chats", json={"title": TITLE}).json()
    chat_id = chat["id"]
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
    WORKSPACE.mkdir(parents=True, exist_ok=True)

    deadline = time.time() + 90
    online = False
    while time.time() < deadline:
        devices = http.get("/tools/devices").json()
        online = any(row.get("online") for row in devices)
        if online:
            break
        time.sleep(2)
    if not online:
        raise SystemExit("the device host never came online")

    steps: list[str] = [f"chat {chat_id}", "device online"]
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(CDP)
        context = browser.contexts[0]
        page = context.pages[0] if context.pages else context.new_page()
        page.set_default_timeout(40000)
        page.bring_to_front()
        page.reload()
        ensure_ui_session(page)
        page.get_by_role("button", name=TITLE, exact=True).click()
        # A human reads the chat before acting; the panel also re-reads the runs on its own timer.
        page.wait_for_timeout(1500)
        steps.append("chat selected in the window")

        # --- 1. Allow once -----------------------------------------------------------------
        first = WORKSPACE / "permission-e2e-one.txt"
        first.unlink(missing_ok=True)
        events: list = []
        execute(http, chat_id, "write_file", {"path": str(first), "content": "allow-once\n"}, events)
        wait_run(http, chat_id)
        dialog = wait_dialog(page, http, chat_id)
        assert "Разрешить один раз" in dialog.inner_text()
        page.screenshot(path=str(OUT.with_suffix(".png")))
        dialog.get_by_role("button", name="Разрешить один раз", exact=True).click()
        dialog.wait_for(state="hidden", timeout=15000)
        result = wait_events(events, 60)
        assert result.get("data", {}).get("status") == "completed", result
        assert first.is_file() and first.read_text(encoding="utf-8") == "allow-once\n"
        steps.append("allow once: dialog closed, tool completed, file written")

        # --- 2. Remember on an unscoped run is answered honestly ---------------------------
        second = WORKSPACE / "permission-e2e-two.txt"
        second.unlink(missing_ok=True)
        events = []
        execute(http, chat_id, "write_file", {"path": str(second), "content": "remembered\n"}, events)
        wait_run(http, chat_id)
        dialog = wait_dialog(page, http, chat_id)
        dialog.get_by_label("Запомнить мой выбор для этого рабочего пространства").check()
        dialog.get_by_role("button", name="Разрешить и запомнить здесь", exact=True).click()
        dialog.wait_for(state="hidden", timeout=15000)
        result = wait_events(events, 60)
        assert result.get("data", {}).get("status") == "completed", result
        assert second.is_file() and second.read_text(encoding="utf-8") == "remembered\n"
        notice = page.get_by_role("status").filter(has_text="Правило не сохранено")
        notice.wait_for(state="visible", timeout=10000)
        rules = [row for row in http.get("/tools/permissions").json() if not row["revoked"]]
        assert rules == [], rules
        steps.append("remember without a workspace: tool ran, no rule, honest notice")

        # --- 3. The next call asks again ---------------------------------------------------
        third = WORKSPACE / "permission-e2e-three.txt"
        third.unlink(missing_ok=True)
        events = []
        execute(http, chat_id, "write_file", {"path": str(third), "content": "asks-again\n"}, events)
        wait_run(http, chat_id)
        dialog = wait_dialog(page, http, chat_id)
        dialog.get_by_role("button", name="Отмена", exact=True).click()
        dialog.wait_for(state="hidden", timeout=15000)
        wait_events(events, 30)
        time.sleep(1.5)
        assert not third.exists(), "a denied write must not create the file"
        steps.append("third call: asked again (no unscoped rule), cancel wrote nothing")

        page.screenshot(path=str(OUT.with_suffix(".png")))
        browser.close()

    report = {
        "kind": "native-host permission chain in the real Tauri window",
        "window": "shipped frontend bundle, staging data root, real device host",
        "chat": chat_id,
        "steps": steps,
        "verdict": "PASS",
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
