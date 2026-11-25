"""Bring the staging backend back through the window's own retry affordance (one press)."""
import json
import time

import httpx
from playwright.sync_api import sync_playwright

API = "http://127.0.0.1:8000"
CDP = "http://127.0.0.1:9243"


def healthy() -> bool:
    try:
        return httpx.get(f"{API}/health", timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


def main() -> int:
    out = {"healthy_at_start": healthy()}
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = [p for c in browser.contexts for p in c.pages if not p.is_closed()][0]
        out["url"] = page.url
        if not out["healthy_at_start"]:
            retry = page.get_by_role("button", name="Повторить запуск")
            out["retry_buttons"] = retry.count()
            if retry.count():
                retry.first.click()
            else:
                page.reload()
            for _ in range(90):
                if healthy():
                    break
                time.sleep(2)
            if not healthy():
                page.reload()
                page.wait_for_timeout(3000)
                again = page.get_by_role("button", name="Повторить запуск")
                if again.count():
                    again.first.click()
                for _ in range(90):
                    if healthy():
                        break
                    time.sleep(2)
        out["healthy_after"] = healthy()
        page.screenshot(path="artifacts/acceptance-127/live/shots/revive.png")
        browser.close()
    print(json.dumps(out, indent=1))
    return 0 if out["healthy_after"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
