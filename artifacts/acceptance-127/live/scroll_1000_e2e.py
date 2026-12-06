"""1000-event task history in the real window: wheel, keyboard, jump button, composer clearance.

Runs against the static staging window on the final binary. The task's history was seeded with
1000 deterministic events, so this measures the shipped `.task-timeline` rather than a mock.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9243"
OUT = Path(__file__).with_name("scroll-1000.json")


def timeline_state(page) -> dict:
    return page.evaluate(
        """() => {
          const el = document.querySelector('.task-timeline');
          if (!el) return null;
          const box = el.getBoundingClientRect();
          const composer = document.querySelector('.composer');
          const cbox = composer ? composer.getBoundingClientRect() : null;
          return {
            items: el.querySelectorAll('li').length,
            clientHeight: el.clientHeight,
            scrollHeight: el.scrollHeight,
            scrollTop: el.scrollTop,
            maxScroll: el.scrollHeight - el.clientHeight,
            panelBottom: box.bottom,
            composerTop: cbox ? cbox.top : null,
            composerVisible: !!composer && cbox.width > 0 && cbox.height > 0,
            jump: !!document.querySelector('.task-timeline-jump'),
          };
        }"""
    )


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
        page.reload()
        page.wait_for_timeout(3000)
        box = page.get_by_role("textbox", name="Сообщение", exact=True)
        for _ in range(10):
            if box.count():
                break
            page.reload()
            page.wait_for_timeout(2500)

        items = page.locator(".chat-item .chat-select")
        target = page.locator(".chat-item .chat-select", has_text="SCROLL1000")
        candidates = ([target.nth(i) for i in range(target.count())] if target.count() else []) + [
            items.nth(i) for i in range(min(items.count(), 12))
        ]
        state = None
        for item in candidates:
            try:
                item.click()
            except Exception:  # noqa: BLE001
                continue
            page.wait_for_timeout(1200)
            toggle = page.get_by_role("button", name="Подробности")
            if page.locator(".task-timeline").count() == 0 and toggle.count():
                try:
                    toggle.first.click()
                except Exception:  # noqa: BLE001
                    pass
                page.wait_for_timeout(600)
            state = timeline_state(page)
            if state and state["items"] >= 1000:
                break
        if not state or state["items"] < 1000:
            report["state"] = state
            report["verdict"] = "NO_1000_EVENT_TIMELINE"
            OUT.write_text(json.dumps(report, indent=1), encoding="utf-8")
            browser.close()
            return 1

        report["initial"] = state
        # 1. Manual position is not reset while the user reads old events.
        page.evaluate("() => { document.querySelector('.task-timeline').scrollTop = 0; }")
        page.wait_for_timeout(1500)
        manual = timeline_state(page)
        report["manual_top_after_wait"] = manual
        report["manual_stays"] = manual["scrollTop"] == 0
        report["jump_visible"] = manual["jump"]

        # 2. Wheel over the timeline moves it.
        rect = page.locator(".task-timeline").bounding_box()
        page.mouse.move(rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2)
        page.mouse.wheel(0, 600)
        page.wait_for_timeout(600)
        wheeled = timeline_state(page)
        report["wheel"] = wheeled
        report["wheel_moves"] = wheeled["scrollTop"] > 0

        # 3. Keyboard: focus, End, Home, PageDown.
        page.locator(".task-timeline").click()
        page.keyboard.press("End")
        page.wait_for_timeout(400)
        end = timeline_state(page)
        page.keyboard.press("Home")
        page.wait_for_timeout(400)
        home = timeline_state(page)
        page.keyboard.press("PageDown")
        page.wait_for_timeout(400)
        pgdn = timeline_state(page)
        report["keyboard"] = {"end": end["scrollTop"], "home": home["scrollTop"], "pagedown": pgdn["scrollTop"]}
        report["keyboard_works"] = end["scrollTop"] > 0 and home["scrollTop"] == 0 and pgdn["scrollTop"] > 0

        # 4. Jump back to the newest event.
        page.evaluate("() => { document.querySelector('.task-timeline').scrollTop = 0; }")
        page.wait_for_timeout(700)
        jump = page.locator(".task-timeline-jump")
        report["jump_visible_at_top"] = jump.count()
        if jump.count():
            jump.first.click()
            page.wait_for_timeout(600)
        jumped = timeline_state(page)
        report["jumped"] = jumped
        report["jump_works"] = jumped["scrollTop"] > 0 and not jumped["jump"]

        # 5. The composer remains clear of the panel.
        report["composer_clear"] = bool(
            jumped["composerVisible"]
            and jumped["composerTop"] is not None
            and jumped["panelBottom"] <= jumped["composerTop"] + 1
        )
        report["composer_textbox"] = box.count()

        page.screenshot(path=str(Path(__file__).with_name("shots") / "scroll-1000.png"))
        checks = {
            "renders_1000_events": state["items"] >= 1000,
            "own_scroll_area": state["clientHeight"] <= 300 and state["scrollHeight"] > state["clientHeight"],
            "manual_position_kept": report["manual_stays"],
            "wheel": report["wheel_moves"],
            "keyboard": report["keyboard_works"],
            "jump_button": report["jump_works"],
            "composer_clear": report["composer_clear"],
        }
        report["checks"] = checks
        report["verdict"] = "PASS" if all(checks.values()) else "FAIL"
        browser.close()
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"verdict": report["verdict"], "checks": report["checks"]}, indent=1))
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
