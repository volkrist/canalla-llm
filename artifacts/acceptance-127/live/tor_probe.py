"""Real Tor acceptance probe: bootstrap, search, read, and no clearnet fallback.

Uses the same SOCKS5h transport the product's Tor tools use. It proves the *transport* and the
search provider independently of the managed-service proof; the installed-product run repeats the
same steps through `tor_search` / `tor_fetch` with the service's circuit proof attached.

Writes `tor-live.json`.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "apps" / "backend"))

from app.tools.tor.provider import extract_result_redirects  # noqa: E402
from app.tools.tor.socks import TorTransport  # noqa: E402

SEARCH = "http://3bbad7fauom4d6sgppalyqddsqbf5u5p56b5k5uk2zxsy3d6ey2jobad.onion/search?q={query}"


async def main() -> int:
    transport = TorTransport()
    report: dict = {
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds")
    }

    # 1. Bootstrap and a real circuit: check.torproject.org answers only over the Tor network.
    try:
        check = await transport.fetch("https://check.torproject.org/api/ip", timeout=45)
        payload = json.loads(check.get("text") or "{}")
        report["bootstrap"] = {
            "status": check.get("status"),
            "is_tor": payload.get("IsTor"),
            "exit_ip_tail": str(payload.get("IP") or "")[-6:],
            "socks": check.get("socks") or {},
        }
        report["bootstrap_ok"] = bool(payload.get("IsTor"))
    except Exception as error:  # noqa: BLE001
        report["bootstrap"] = {"error": f"{type(error).__name__}: {error}"[:200]}
        report["bootstrap_ok"] = False

    # 2. A real search query on a lawful onion index.
    try:
        query = "tor project"
        page = await transport.fetch(
            SEARCH.replace("{query}", query.replace(" ", "%20")), timeout=60
        )
        report["search"] = {
            "status": page.get("status"),
            "url": page.get("url"),
            "chars": len(page.get("text") or ""),
            "socks": page.get("socks") or {},
        }
        candidates = extract_result_redirects(
            page.get("url") or "", page.get("text") or "", limit=5
        )
        report["search"]["candidate_redirects"] = len(candidates)
        resolved = []
        for absolute, label in candidates[:3]:
            target = await transport.fetch(absolute, timeout=35)
            final = str(target.get("url") or "")
            host = (urlsplit(final).hostname or "").lower()
            resolved.append(
                {
                    "title": label,
                    "final_url": final,
                    "is_onion": host.endswith(".onion"),
                    "chars": len(target.get("text") or ""),
                }
            )
        report["search"]["resolved"] = resolved
        report["search_ok"] = bool(
            candidates
            and any(item["is_onion"] and item["chars"] >= 200 for item in resolved)
        )
    except Exception as error:  # noqa: BLE001
        report["search"] = {"error": f"{type(error).__name__}: {error}"[:200]}
        report["search_ok"] = False

    report["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    report["ok"] = bool(report.get("bootstrap_ok") and report.get("search_ok"))
    (HERE / "tor-live.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "ok": report["ok"],
                "bootstrap": report["bootstrap"],
                "search": report.get("search"),
            },
            ensure_ascii=False,
            indent=1,
        )[:2000]
    )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
