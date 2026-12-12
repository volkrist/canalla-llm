"""Free browser capability check against a real Chromium DOM (no GPU, no TinyFish).

It exercises the same BrowserController the product uses: snapshot interactive elements, get stable
selectors, type, select and click, then read the resulting DOM. Network URL validation is bypassed
only because the page is local.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps" / "backend"))
os.environ.setdefault("JWT_SECRET", "browser-free-check-0123456789abcdef012345")
import app.tools.tinyfish.browser as browser_module  # noqa: E402

HTML = """
<h1>Inventory</h1>
<form>
  <input name="query" placeholder="Search">
  <select name="color">
    <option value="red">Red</option>
    <option value="blue">Blue</option>
  </select>
  <button id="go" type="button" onclick="document.getElementById('out').textContent =
    document.querySelector('[name=query]').value + '/' + document.querySelector('[name=color]').value">
    Apply
  </button>
</form>
<div id="out"></div>
"""


class Session:
    active = True


async def main() -> int:
    async def allow(_value, _resolver=None):
        return _value

    browser_module.validate_url = allow
    from playwright.async_api import async_playwright

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.set_content(HTML)
        session = Session()
        session.page = page
        controller = browser_module.BrowserController()

        snap = json.loads(
            await controller.execute(
                session, browser_module.BrowserReadArgs(session_id="s", action="snapshot")
            )
        )
        by_name = {item["name"]: item for item in snap["elements"] if item.get("name")}
        assert "query" in by_name and "color" in by_name, snap
        button = next(item for item in snap["elements"] if item["tag"] == "button")
        await controller.execute(
            session,
            browser_module.BrowserWriteArgs(
                session_id="s", action="type", selector=by_name["query"]["selector"], text="widget"
            ),
        )
        await controller.execute(
            session,
            browser_module.BrowserWriteArgs(
                session_id="s", action="select", selector=by_name["color"]["selector"], text="blue"
            ),
        )
        await controller.execute(
            session,
            browser_module.BrowserWriteArgs(
                session_id="s", action="click", selector=button["selector"]
            ),
        )
        result = await page.inner_text("#out")
        scroll = await controller.execute(
            session, browser_module.BrowserReadArgs(session_id="s", action="scroll", amount=250)
        )
        await browser.close()
    report = {
        "elements": len(snap["elements"]),
        "query_selector": by_name["query"]["selector"],
        "button_selector": button["selector"],
        "result": result,
        "scroll": scroll,
        "ok": result == "widget/blue" and "Scrolled" in scroll,
    }
    print(json.dumps(report, indent=1))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
