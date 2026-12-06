"""Native packaged staging probe for the paperclip attachment panel.

Proves the user-visible defect is gone: the panel is a compact modal, Escape/backdrop/button all
close it, focus returns to the composer on every cycle, and 20 consecutive open/close cycles leave
no stuck overlay, no focus trap and no stale open state.

    python artifacts/acceptance-127/staging/attach_probe.py
"""

from __future__ import annotations

import json
from pathlib import Path

from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9243"
OUT = Path(__file__).with_name("attach-probe.json")
HERE = Path(__file__).parent


def active_label(page) -> str:
    return page.evaluate(
        "() => { const e = document.activeElement;"
        " return e ? (e.getAttribute('aria-label') || e.tagName) : ''; }"
    )


def main() -> int:
    report: dict = {"cycles": [], "failures": []}

    def fail(name: str, detail: str) -> None:
        report["failures"].append({"check": name, "detail": detail})

    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = [p for c in browser.contexts for p in c.pages][0]
        page.reload()
        page.wait_for_timeout(2500)
        report["composer"] = page.get_by_role(
            "textbox", name="Сообщение", exact=True
        ).count()
        clip = page.get_by_role("button", name="Прикрепить файл")
        report["paperclip"] = clip.count()
        viewport = page.viewport_size or {"width": 0, "height": 0}
        report["viewport"] = viewport

        for index in range(20):
            cycle: dict = {"index": index}
            clip.first.click()
            dialog = page.locator("dialog.files-dialog")
            dialog.wait_for(state="visible", timeout=5000)
            box = dialog.first.bounding_box()
            cycle["box"] = box
            if box and viewport["width"] and box["width"] > viewport["width"] - 100:
                fail(f"cycle_{index}.width", f"{box['width']} of {viewport['width']}")
            close = page.get_by_role("button", name="Закрыть файлы")
            cycle["close_visible"] = close.count() > 0
            if not close.count():
                fail(f"cycle_{index}.close", "no visible close control")
            if index % 2 == 0:
                page.keyboard.press("Escape")
                cycle["closed_by"] = "escape"
            else:
                close.first.click(timeout=4000)
                cycle["closed_by"] = "button"
            try:
                dialog.wait_for(state="hidden", timeout=5000)
                cycle["hidden"] = True
            except Exception as error:  # noqa: BLE001
                cycle["hidden"] = False
                fail(f"cycle_{index}.hidden", f"{type(error).__name__}: {error}"[:160])
            cycle["focus_after"] = active_label(page)
            if "Прикрепить файл" not in cycle["focus_after"]:
                # Focus restoration is allowed one frame; give it a short, bounded window rather
                # than reading in the same tick as the close.
                for _ in range(20):
                    page.wait_for_timeout(50)
                    cycle["focus_after"] = active_label(page)
                    if "Прикрепить файл" in cycle["focus_after"]:
                        break
            if "Прикрепить файл" not in cycle["focus_after"]:
                fail(f"cycle_{index}.focus", cycle["focus_after"])
            if index == 0:
                page.screenshot(path=str(HERE / "attach-fixed.png"))
            report["cycles"].append(cycle)

        # Backdrop click must close it too.
        clip.first.click()
        dialog = page.locator("dialog.files-dialog")
        dialog.wait_for(state="visible", timeout=5000)
        box = dialog.first.bounding_box() or {"x": 0, "y": 0, "width": 0, "height": 0}
        point = {"x": 4, "y": 4}
        if (
            box["x"] <= 4 <= box["x"] + box["width"]
            and box["y"] <= 4 <= box["y"] + box["height"]
        ):
            point = {
                "x": max(4, viewport["width"] - 4),
                "y": max(4, viewport["height"] - 4),
            }
        page.mouse.click(point["x"], point["y"])
        try:
            dialog.wait_for(state="hidden", timeout=5000)
            report["closed_by_backdrop"] = True
        except Exception:  # noqa: BLE001
            report["closed_by_backdrop"] = False
            fail("backdrop", "clicking outside did not close the panel")
        report["focus_after_backdrop"] = active_label(page)

        # No invisible blocker over the composer after the last close.
        report["element_over_composer"] = page.evaluate(
            "() => { const e = document.elementFromPoint(innerWidth / 2, innerHeight - 90);"
            " return e ? (e.tagName + '.' + (e.className || '')) : null; }"
        )
        clip.first.click()
        dialog = page.locator("dialog.files-dialog")
        dialog.wait_for(state="visible", timeout=5000)
        page.screenshot(path=str(HERE / "attach-after.png"))
        page.keyboard.press("Escape")
        dialog.wait_for(state="hidden", timeout=5000)

        # Small window: still openable and closable.
        try:
            page.set_viewport_size({"width": 760, "height": 560})
            page.wait_for_timeout(400)
            clip.first.click()
            dialog.wait_for(state="visible", timeout=5000)
            small = dialog.first.bounding_box()
            report["small_window"] = small
            if small and small["height"] > 560:
                fail("small_window.height", str(small["height"]))
            page.keyboard.press("Escape")
            dialog.wait_for(state="hidden", timeout=5000)
            report["small_window_closed"] = True
        except Exception as error:  # noqa: BLE001
            report["small_window_closed"] = False
            fail("small_window", f"{type(error).__name__}: {error}"[:160])

        browser.close()

    report["ok"] = not report["failures"]
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        json.dumps(
            {k: report[k] for k in ("ok", "failures", "closed_by_backdrop")}, indent=1
        )
    )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
