"""Small controls for the staging window: stop a run, trust the workspace, start a new chat."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9243"


def main(argv: list[str]) -> int:
    action = argv[1] if len(argv) > 1 else "status"
    report: dict = {"action": action}
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = [page for context in browser.contexts for page in context.pages][0]
        page.wait_for_load_state("domcontentloaded")
        computer = page.get_by_label("Computer mode")
        if action in {"trusted", "prepare"}:
            computer.select_option("trusted")
            report["computer_mode"] = computer.input_value()
        if action in {"stop", "prepare"}:
            stop = page.get_by_role("button", name="Stop", exact=True)
            report["stop_present"] = stop.count()
            if stop.count():
                stop.first.click()
            time.sleep(2)
            report["stop_after"] = stop.count()
        if action in {"newchat", "prepare"}:
            page.get_by_role("button", name="New Chat").click()
            time.sleep(2)
            report["composer"] = page.get_by_role(
                "textbox", name="Сообщение", exact=True
            ).count()
        report["body_head"] = page.inner_text("body")[:600]
        browser.close()
    out = Path(__file__).with_name("stage-control.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
