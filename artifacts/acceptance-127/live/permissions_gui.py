"""Real-window check of «Настройки → Автономность и разрешения» (1.2.7).

The window is the shipped frontend bundle inside the real Tauri shell, started by
`artifacts/acceptance-127/staging/launch-stage.ps1` with an isolated data root and the dev backend.
Every assertion is read back from the product's own API, so the screenshot and the stored state
must agree.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

API = "http://127.0.0.1:8000"
CDP = "http://127.0.0.1:9243"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"
OUT = Path(__file__).resolve().parents[1] / "live" / "permissions-gui-result.json"


def api() -> httpx.Client:
    http = httpx.Client(base_url=API, timeout=30)
    response = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    if response.status_code == 401:
        http.post(
            "/auth/register",
            json={"email": EMAIL, "password": PASSWORD, "display_name": "Staging Owner"},
        )
        response = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    response.raise_for_status()
    http.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return http


def ensure_session(page) -> None:
    if page.get_by_test_id("ai-connection").count():
        return
    if page.get_by_role("button", name="Регистрация", exact=True).count():
        page.get_by_role("button", name="Уже есть аккаунт? Войти как обычно").click()
    page.get_by_label("Email", exact=True).fill(EMAIL)
    page.get_by_label("Пароль", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Войти", exact=True).click()
    page.get_by_test_id("ai-connection").wait_for(state="visible", timeout=30000)


def open_permissions(page) -> None:
    page.get_by_role("button", name="Settings", exact=True).click()
    page.get_by_role("button", name="Автономность и разрешения", exact=True).click()
    page.get_by_test_id("permissions-settings").wait_for(state="visible", timeout=15000)


def main() -> int:
    http = api()
    steps: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(CDP)
        context = browser.contexts[0]
        page = context.pages[0] if context.pages else context.new_page()
        page.set_default_timeout(30000)
        page.bring_to_front()
        ensure_session(page)
        steps.append("session ready")

        open_permissions(page)
        steps.append("settings section rendered")
        page.screenshot(path=str(OUT.with_suffix(".png")), full_page=False)

        remember = page.get_by_role("radio", name="Запоминать разрешения")
        if not remember.is_checked():
            remember.check()
        time.sleep(1)
        prefs = http.get("/tools/preferences").json()
        assert prefs["autonomy_mode"] == "remember", prefs[
            "autonomy_mode"
        ]
        steps.append(f"mode remember persisted ({prefs['autonomy_mode']})")

        page.get_by_role("radio", name="Спрашивать каждый раз").check()
        deadline = time.time() + 10
        while time.time() < deadline:
            if http.get("/tools/preferences").json()["autonomy_mode"] == "ask":
                break
            time.sleep(0.3)
        asked = http.get("/tools/preferences").json()["autonomy_mode"]
        assert asked == "ask", asked
        steps.append("mode ask persisted after the click")

        page.get_by_role("radio", name="Запоминать разрешения").check()
        deadline = time.time() + 10
        while time.time() < deadline:
            if http.get("/tools/preferences").json()["autonomy_mode"] == "remember":
                break
            time.sleep(0.3)
        assert http.get("/tools/preferences").json()["autonomy_mode"] == "remember"
        steps.append("mode remember restored")

        toggle = page.get_by_test_id("gpu-auto-start")
        before = bool(http.get("/compute/preferences").json()["auto_start"])
        if toggle.is_checked() == before:
            toggle.click()
        deadline = time.time() + 10
        while time.time() < deadline:
            if bool(http.get("/compute/preferences").json()["auto_start"]) != before:
                break
            time.sleep(0.3)
        after = bool(http.get("/compute/preferences").json()["auto_start"])
        assert after != before, (before, after)
        steps.append(f"gpu auto_start {before} -> {after}")

        note = page.get_by_test_id("gpu-volume-note").inner_text()
        steps.append(f"volume note: {note[:120]}")

        # Leave the staging policy as it was found.
        if after != before:
            toggle.click()
            time.sleep(1)
        page.screenshot(path=str(OUT.with_suffix(".png")), full_page=False)

        rules = http.get("/tools/permissions").json()
        steps.append(f"rules listed: {len(rules)}")
        result = {
            "kind": "real-window permissions settings acceptance",
            "window": "shipped frontend bundle in the Tauri shell (staging, isolated data root)",
            "backend": http.get("/health").json(),
            "steps": steps,
            "screenshot": str(OUT.with_suffix(".png")),
            "rules": rules,
            "verdict": "PASS",
        }
        browser.close()
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
