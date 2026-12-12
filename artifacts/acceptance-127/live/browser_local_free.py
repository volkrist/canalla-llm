"""Free end-to-end check of the local Chromium browser provider.

No TinyFish key is required: the provider launches local Chromium, the product controller returns
the interactive snapshot, and stop closes it. The page is a public example page.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps" / "backend"))
os.environ.setdefault("JWT_SECRET", "browser-local-check-0123456789abcdef0123")
os.environ["ALEX_BROWSER_LOCAL"] = "1"


class Context:
    user_id = "browser-free-user"
    run_id = "browser-free-run"
    task_id = None
    secrets: tuple = ()
    resolver = None

    class Settings:
        agent_max_runtime = 60
        agent_run_budget = 1.0
        tinyfish_browser_minute_price = 0.0

    settings = Settings()

    async def progress(self, **_kwargs):
        return None


async def main() -> int:
    from app.tools.tinyfish.browser import (
        BrowserReadArgs,
        BrowserStartArgs,
        TinyFishBrowserProvider,
    )

    provider = TinyFishBrowserProvider()
    started = await provider.start(BrowserStartArgs(url="https://example.com/"), Context())
    session_id = started.metadata["session_id"]
    snapshot = await provider.action(
        BrowserReadArgs(session_id=session_id, action="snapshot"), Context()
    )
    payload = json.loads(snapshot.text)
    stopped = await provider.stop(session_id, Context.user_id)
    report = {
        "supplier": started.metadata.get("supplier_state"),
        "title": payload.get("title"),
        "url": payload.get("url"),
        "elements": len(payload.get("elements") or []),
        "stopped": stopped.get("supplier_stop_confirmed"),
        "ok": payload.get("title") == "Example Domain" and stopped.get("supplier_stop_confirmed") is True,
    }
    print(json.dumps(report, indent=1))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
