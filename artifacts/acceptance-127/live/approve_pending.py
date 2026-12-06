"""Select the ledger chat and answer its pending confirmation through the real UI."""

from __future__ import annotations

import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9243"
TITLE = "Создай в workspace проект ledger"
HERE = Path(__file__).resolve().parent


def main() -> int:
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = [p for c in browser.contexts for p in c.pages][0]
        # Prefer the sidebar button, not the "Удалить" row control.
        candidates = page.get_by_role("button", name=TITLE, exact=False)
        clicked = 0
        for index in range(candidates.count()):
            node = candidates.nth(index)
            text = (node.inner_text() or "").strip()
            if text.startswith("Удалить"):
                continue
            try:
                node.click(timeout=4000)
                clicked += 1
                break
            except Exception:  # noqa: BLE001
                continue
        page.wait_for_timeout(2500)
        visible = page.evaluate(
            """() => [...document.querySelectorAll('button')]
                 .filter(e => e.offsetParent !== null)
                 .map(e => ({label: e.getAttribute('aria-label') || (e.innerText || '').trim(),
                             text: (e.innerText || '').trim()}))
                 .filter(e => /разреш|allow|подтверд|deny|запрет/i.test(e.label + ' ' + e.text))"""
        )
        answered = []
        for item in visible:
            try:
                page.get_by_role("button", name=item["label"] or item["text"], exact=True).first.click(
                    timeout=3000
                )
                answered.append(item["label"] or item["text"])
                time.sleep(1)
            except Exception:  # noqa: BLE001
                continue
        page.screenshot(path=str(HERE / "after-approval.png"))
        print(json.dumps({"clicked_chat": clicked, "visible": visible, "answered": answered}, ensure_ascii=False, indent=1))
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
