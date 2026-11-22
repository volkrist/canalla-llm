"""Read-only probe of the running Canalla window over WebView2 CDP."""

from __future__ import annotations

import json
from pathlib import Path

from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9243"


def main() -> int:
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        pages = [page for context in browser.contexts for page in context.pages]
        report = []
        for page in pages:
            page.wait_for_load_state("domcontentloaded")
            report.append(
                {
                    "url": page.url,
                    "title": page.title(),
                    "text": page.inner_text("body")[:4000],
                    "buttons": page.locator("button").all_inner_texts()[:40],
                    "inputs": page.locator("input, textarea").count(),
                }
            )
        out = Path(__file__).with_name("ui_probe.json")
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"wrote {out} ({len(pages)} page(s))")
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
