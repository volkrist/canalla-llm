"""D1-D6 in the real staging window: chat, streaming, and the failed-turn bubble.

Deterministic (fake inference, no Pod, no money). The script runs one phase per invocation so the
inference server's state is controlled by the caller, never by a subprocess the script tries to
restart from inside itself.

    python gui_d_check.py chat   a new chat, a streamed answer, the stored answer
    python gui_d_check.py down   the model is gone: the bubble must explain itself
    python gui_d_check.py back   the model is back: the same chat answers again
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

API = "http://127.0.0.1:8000"
CDP = "http://127.0.0.1:9243"
HERE = Path(__file__).resolve().parent
SHOTS = HERE / "shots"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"


def api() -> httpx.Client:
    http = httpx.Client(base_url=API, timeout=40)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    http.headers["Authorization"] = f"Bearer {token['access_token']}"
    return http


def send(page, text: str) -> None:
    box = page.get_by_role("textbox", name="Сообщение", exact=True)
    box.fill(text)
    page.wait_for_timeout(700)
    button = page.get_by_role("button", name="Send", exact=True)
    if button.count() and button.first.is_enabled():
        button.first.click()
    else:
        box.press("Enter")


def assistant_count(page) -> int:
    return page.evaluate("() => document.querySelectorAll('article.message.assistant').length")


def last_assistant_text(page) -> str:
    return page.evaluate(
        """() => {
            const rows = [...document.querySelectorAll('article.message.assistant')];
            const last = rows[rows.length - 1];
            return last ? (last.innerText || '') : '';
        }"""
    )


def wait_stored_assistant(http: httpx.Client, *, timeout=90):
    """The newest assistant row once the turn is really persisted (never a racing read)."""
    deadline, last = time.time() + timeout, None
    while time.time() < deadline:
        try:
            chats = http.get("/chats", params={"limit": 1}).json()
            chat_id = chats[0]["id"] if isinstance(chats, list) and chats else None
            if chat_id:
                rows = [m for m in http.get(f"/chats/{chat_id}/messages").json() if m["role"] == "assistant"]
                if rows:
                    last = rows[-1]
                    if last.get("status") and last["status"] != "generating":
                        return chat_id, last
        except httpx.HTTPError:
            pass
        time.sleep(1)
    return None, last


def main() -> int:
    phase = sys.argv[1] if len(sys.argv) > 1 else "chat"
    path = HERE / "gui-d-check.json"
    report: dict = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    report.setdefault("started_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    http = api()

    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = [p for c in browser.contexts for p in c.pages if not p.is_closed()][0]

        if phase == "chat":
            page.get_by_role("button", name="New Chat").click()
            page.wait_for_timeout(1200)
            send(page, "Покажи пример Python")
            text = ""
            for _ in range(40):
                page.wait_for_timeout(750)
                text = last_assistant_text(page)
                if len(text.strip()) > 40:
                    break
            report["streamed_answer_length"] = len(text.strip())
            report["streamed_answer_head"] = text.strip()[:120]
            page.screenshot(path=str(SHOTS / "d1-streamed.png"))
            chat_id, stored = wait_stored_assistant(http)
            report["chat_id"] = chat_id
            report["stored_answer"] = {
                "status": (stored or {}).get("status"),
                "length": len(((stored or {}).get("content") or "")),
            }
            ok = report["streamed_answer_length"] > 40 and (stored or {}).get("status") == "complete"

        elif phase == "down":
            before = assistant_count(page)
            send(page, "Покажи пример Python ещё раз")
            failed = ""
            for _ in range(60):
                page.wait_for_timeout(750)
                # Only the *new* bubble counts: the previous answer must not satisfy this check.
                if assistant_count(page) > before:
                    failed = last_assistant_text(page)
                    if len(failed.strip()) > 20:
                        break
            report["failed_turn_text"] = failed.strip()[:300]
            report["failed_turn_length"] = len(failed.strip())
            page.screenshot(path=str(SHOTS / "d2-model-down.png"))
            _, stored = wait_stored_assistant(http)
            report["stored_failure"] = {
                "status": (stored or {}).get("status"),
                "length": len(((stored or {}).get("content") or "")),
                "head": ((stored or {}).get("content") or "")[:160],
            }
            ok = report["failed_turn_length"] > 20 and bool(((stored or {}).get("content") or "").strip())

        else:  # back
            before = assistant_count(page)
            send(page, "Покажи пример Python после восстановления")
            text = ""
            for _ in range(40):
                page.wait_for_timeout(750)
                if assistant_count(page) > before:
                    text = last_assistant_text(page)
                    if len(text.strip()) > 40:
                        break
            report["recovered_answer_length"] = len(text.strip())
            page.screenshot(path=str(SHOTS / "d3-recovered.png"))
            ok = report["recovered_answer_length"] > 40

        browser.close()

    report[f"{phase}_ok"] = bool(ok)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: report[k] for k in report if k.endswith(("_ok", "_length", "_head", "_text", "_answer", "phase"))}, ensure_ascii=False, indent=1)[:1200])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
