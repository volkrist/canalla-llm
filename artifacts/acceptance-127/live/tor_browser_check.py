"""Real Tor Browser lifecycle through the product's controller (A07).

Starts the bundled Tor on an isolated port, launches the installed Tor Browser with an isolated
profile, navigates, reads the rendered page, takes a real screenshot through the UIA bridge, closes
the browser, then reopens it. No GPU and no model.

    apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/tor_browser_check.py
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "apps" / "backend"))
OUT = Path(__file__).resolve().parent / "tor-browser.json"
SHOT = Path(__file__).resolve().parent / "tor-browser.png"
RUNTIME = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Canalla LLM" / "runtime" / "tor"
PORT = 19051
UIA = REPO / "apps" / "desktop" / "src-tauri" / "src" / "uia.ps1"


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def uia(action: str, allow_input: bool = False, **params) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as handle:
        json.dump(params, handle, ensure_ascii=False)
        args_file = handle.name
    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(UIA),
            "-ArgsFile",
            args_file,
            "-Action",
            action,
            "-AllowInput",
            "1" if allow_input else "0",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    Path(args_file).unlink(missing_ok=True)
    text = (completed.stdout or "").strip()
    try:
        return json.loads(text.splitlines()[-1]) if text else {"ok": False, "error": "no output"}
    except (ValueError, IndexError):
        return {"ok": False, "error": (text or completed.stderr or "unparseable")[-400:]}


async def main() -> int:
    data = Path(tempfile.mkdtemp(prefix="canalla-tor-browser-"))
    os.environ["ALEX_LLM_DATA_DIR"] = str(data)
    os.environ.setdefault("JWT_SECRET", "tor-browser-check-0123456789abcdef0123")
    os.environ.setdefault("LLM_API_KEY", "tor-browser-key-0123456789abcdef012345")
    from app.config import Settings
    from app.tools.tor.browser import TorBrowserController, existing_tor_browser
    from app.tools.tor.service import TorService

    settings = Settings(
        alex_tor_runtime_dir=str(RUNTIME),
        tor_socks_port=PORT,
        tor_managed_enabled=True,
        tor_startup_timeout_seconds=180,
        tor_check_url="https://check.torproject.org/api/ip",
    )
    result: dict = {
        "started_at": now(),
        "tor_browser": str(existing_tor_browser() or ""),
        "port": PORT,
        "checks": {},
    }
    service = TorService(settings, proof_path=data / "runtime" / "tor.json")
    service.candidate_ports = lambda: [PORT]  # type: ignore[method-assign]
    controller = None
    try:
        snapshot = await service.ensure(reason="tor-browser-check")
        result["checks"]["managed_tor_ready"] = snapshot.get("verified_chain") is True
        controller = TorBrowserController(
            exe=existing_tor_browser(), socks_host="127.0.0.1", socks_port=PORT
        )
        await controller.start_session(tool_run_id="tor-browser-check")
        result["checks"]["browser_launched"] = True
        page = await controller.open("https://example.com/", wait_ms=4000)
        result["first_page"] = {
            "url": await controller.current_url(),
            "title": await controller.page_title(),
            "text": (await controller.rendered_text())[:400],
            "links": page.links[:10],
        }
        result["checks"]["navigated"] = "example.com" in result["first_page"]["url"]
        result["checks"]["title_read"] = "Example Domain" in result["first_page"]["title"]
        result["checks"]["content_read"] = "documentation examples" in result["first_page"]["text"].lower()

        # A real screenshot of the real Tor Browser window, through the product's UIA bridge.
        shot = uia("screenshot", window="Example Domain", path=str(SHOT))
        result["screenshot"] = shot
        result["checks"]["screenshot_saved"] = bool(shot.get("ok")) and SHOT.is_file()

        # Navigate to a second page inside the same browser, then close.
        second = await controller.open("https://example.org/", wait_ms=4000)
        result["second_page"] = {
            "url": await controller.current_url(),
            "title": await controller.page_title(),
            "text": (await controller.rendered_text())[:400],
        }
        result["checks"]["second_navigation"] = "example.org" in result["second_page"]["url"]
        closed = await controller.close()
        result["closed"] = closed
        result["checks"]["browser_closed"] = bool(closed.get("closed"))
        await asyncio.sleep(2)
        remaining = uia("list_windows").get("windows") or []
        result["checks"]["window_gone"] = not any(
            "example.org" in str(row.get("title") or "").lower() for row in remaining
        )

        # Reopen from the same controller: a new isolated profile and a fresh session.
        controller = TorBrowserController(
            exe=existing_tor_browser(), socks_host="127.0.0.1", socks_port=PORT
        )
        reopened = await controller.open("https://example.net/", wait_ms=4000)
        result["reopened"] = {
            "url": await controller.current_url(),
            "title": await controller.page_title(),
            "text": (await controller.rendered_text())[:400],
        }
        result["checks"]["reopened"] = "example.net" in result["reopened"]["url"]
        result["checks"]["reopened_content"] = (
            "documentation examples" in result["reopened"]["text"].lower()
        )
        await controller.close()
        controller = None
    except Exception as error:  # noqa: BLE001 - the evidence is the failure
        result["error"] = f"{error.__class__.__name__}: {error}"
    finally:
        if controller is not None:
            try:
                await controller.close()
            except Exception:
                pass
        await service.stop()
        result["finished_at"] = now()
        result["ok"] = all(result["checks"].values()) and "error" not in result
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=True, indent=1))
    return 0 if result.get("ok") else 4


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
