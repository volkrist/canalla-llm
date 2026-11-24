"""Kill the owned backend while the window is still booting, then watch what the window does.

A slow backend used to leave «Локальный сервер не ответил вовремя» with nothing to press, and a
backend that came back during recovery left «Запуск Canalla…» forever with a healthy process behind
it. Both are the same dead end. This test forces the race: it kills the backend child as soon as the
desktop has spawned it, then polls the real window until it either reaches the composer or gives up.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

STAGE = Path(os.environ["TEMP"]) / "canalla-127-stage"


def run(command: str) -> str:
    return subprocess.run(
        ["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True
    ).stdout.strip()


def app_pid() -> int | None:
    out = run("(Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue | Select-Object -First 1).Id")
    return int(out) if out.isdigit() else None


def children(pid: int) -> list[int]:
    out = run(
        f"Get-CimInstance Win32_Process -Filter \"ParentProcessId={pid}\" | "
        "ForEach-Object { $_.ProcessId }"
    )
    return [int(item) for item in out.split() if item.isdigit()]


def main() -> int:
    pid = app_pid()
    if not pid:
        print(json.dumps({"ok": False, "reason": "app_not_running"}))
        return 1
    killed: list[int] = []
    deadline = time.time() + 25
    while time.time() < deadline and not killed:
        # The backend is a child of the desktop; the first python child is it.
        for child in children(pid):
            name = run(f"(Get-Process -Id {child} -ErrorAction SilentlyContinue).ProcessName")
            if "python" in name.lower() or "alex-backend" in name.lower():
                subprocess.run(["taskkill", "/PID", str(child), "/F"], capture_output=True)
                killed.append(child)
                break
        time.sleep(0.25)

    outcome: dict = {"killed": killed, "app_pid": pid}
    deadline = time.time() + 90
    seen: list[str] = []
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp("http://127.0.0.1:9243")
        page = [page for context in browser.contexts for page in context.pages][0]
        while time.time() < deadline:
            page.wait_for_timeout(1000)
            body = page.inner_text("body")
            marker = body.splitlines()[0] if body else ""
            if marker and (not seen or seen[-1] != marker):
                seen.append(marker)
            composer = page.get_by_role("textbox", name="Сообщение", exact=True).count()
            if composer:
                outcome["composer_ready"] = True
                outcome["seconds"] = round(90 - (deadline - time.time()), 1)
                outcome["body_head"] = body[:300]
                page.screenshot(path=str(STAGE / "shots" / "12-boot-race-recovered.png"))
                break
        else:
            outcome["composer_ready"] = False
            outcome["body"] = page.inner_text("body")[:500]
            page.screenshot(path=str(STAGE / "shots" / "12-boot-race.png"))
        browser.close()
    outcome["markers"] = seen[:12]
    out = Path(__file__).with_name("boot-race.json")
    out.write_text(json.dumps(outcome, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"wrote": str(out), "composer_ready": outcome.get("composer_ready")}))
    return 0 if outcome.get("composer_ready") else 2


if __name__ == "__main__":
    raise SystemExit(main())
