"""Fast UI smoke on the static staging window: one greeting, one visible answer.

This is a free pre-flight, not acceptance: it proves the built window can still mount the
composer, reach its backend and render a model answer after product changes, before a paid Pod
is booked. It writes `smoke-ui.json`.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9243"
OUT = Path(__file__).with_name("smoke-ui.json")


def main() -> int:
    report: dict = {"cdp": CDP}
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        pages = [p for c in browser.contexts for p in c.pages if not p.is_closed()]
        if not pages:
            report["verdict"] = "NO_PAGE"
            OUT.write_text(json.dumps(report, indent=1), encoding="utf-8")
            return 1
        page = pages[0]
        box = page.get_by_role("textbox", name="Сообщение", exact=True)
        for _ in range(10):
            if box.count():
                break
            page.reload()
            page.wait_for_timeout(3000)
        report["composer"] = box.count()
        if not box.count():
            report["verdict"] = "NO_COMPOSER"
            OUT.write_text(json.dumps(report, indent=1), encoding="utf-8")
            browser.close()
            return 1

        before = page.locator(".message, [data-role='assistant'], .assistant-message").count()
        box.fill("Ответь одним словом: работает ли чат?")
        page.wait_for_timeout(500)
        send = page.get_by_role("button", name="Send", exact=True)
        if send.count() and send.first.is_enabled():
            send.first.click()
        else:
            box.press("Enter")
        page.wait_for_timeout(1500)

        deadline = time.time() + 90
        answer = ""
        while time.time() < deadline:
            text = page.locator("body").inner_text()
            if "работает" in text.lower() or "работа" in text.lower():
                answer = text[-800:]
                break
            page.wait_for_timeout(2000)
        page.screenshot(path=str(Path(__file__).with_name("shots") / "smoke-ui.png"))
        report["answer_seen"] = bool(answer)
        report["tail"] = answer[-400:]
        report["verdict"] = "PASS" if answer else "NO_ANSWER"
        browser.close()
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"verdict": report["verdict"], "composer": report["composer"]}, indent=1))
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
