"""List the visible confirmation controls in the staging window (read-only)."""

from __future__ import annotations

import json

from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9243"


def main() -> int:
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = [p for c in browser.contexts for p in c.pages][0]
        page.screenshot(path="../../artifacts/acceptance-127/live/confirmation.png")
        data = page.evaluate(
            """() => {
              const dialogs = [...document.querySelectorAll('[role=dialog], dialog, .confirm-box')]
                .filter(e => e.offsetParent !== null)
                .map(e => ({tag: e.tagName, cls: e.className, text: (e.innerText || '').slice(0, 600)}));
              const buttons = [...document.querySelectorAll('button')]
                .filter(e => e.offsetParent !== null)
                .map(e => e.getAttribute('aria-label') || (e.innerText || '').trim())
                .filter(Boolean);
              return {dialogs, buttons};
            }"""
        )
        print(json.dumps(data, ensure_ascii=False, indent=1)[:6000])
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
