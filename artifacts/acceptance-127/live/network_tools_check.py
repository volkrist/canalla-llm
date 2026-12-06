"""Real network tools without a GPU: search, fetch, Tor (1.2.7).

Free acceptance. It calls the running staging backend the way the model does, through
POST /tools/execute, and records the typed result or the typed failure. No fake inference, no Pod.
"""

from __future__ import annotations

import json
import time

import httpx

API = "http://127.0.0.1:8000"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"
OUT = "artifacts/acceptance-127/live/network-tools-check.json"


def login() -> httpx.Client:
    http = httpx.Client(base_url=API, timeout=120)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()[
        "access_token"
    ]
    http.headers["Authorization"] = f"Bearer {token}"
    return http


def run(http: httpx.Client, chat_id: str, name: str, arguments: dict, seconds: int = 120) -> dict:
    events: list[dict] = []
    with http.stream(
        "POST",
        "/tools/execute",
        json={"chat_id": chat_id, "name": name, "arguments": arguments},
        timeout=seconds + 30,
    ) as response:
        event_name = ""
        for line in response.iter_lines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                try:
                    events.append({"event": event_name, "data": json.loads(line.split(":", 1)[1])})
                except ValueError:
                    continue
    final = [item for item in events if item["event"] in {"tool", "tool_result", "tool_error", "error"}]
    return final[-1] if final else {"event": "none", "data": {}}


def main() -> int:
    http = login()
    chat = http.post("/chats", json={"title": f"Network {int(time.time())}"}).json()
    chat_id = chat["id"]
    prefs = http.get("/tools/preferences").json()
    prefs["tor_mode"] = "auto"
    prefs["tor_enabled"] = True
    http.put("/tools/preferences", json=prefs)
    report: dict = {"chat": chat_id, "checks": []}

    search = run(
        http,
        chat_id,
        "web_search",
        {"query": "Python 3.13 release notes site:python.org", "purpose": "official release notes"},
    )
    report["checks"].append({"tool": "web_search", "result": search})

    fetch = run(
        http,
        chat_id,
        "web_fetch",
        {"urls": ["https://docs.python.org/3/whatsnew/3.13.html"], "fresh": True},
    )
    report["checks"].append({"tool": "web_fetch", "result": fetch})

    tor = run(http, chat_id, "tor_search", {"query": "python programming language", "purpose": "tor"})
    report["checks"].append({"tool": "tor_search", "result": tor})

    tor_fetch = run(
        http,
        chat_id,
        "tor_fetch",
        {
            "urls": [
                "http://juhanurmihxlp77nkq76byazcldy2hlmovfu2epvl5ankdibsot4csyd.onion/"
                "search/?q=python"
            ],
            "fresh": True,
        },
    )
    report["checks"].append({"tool": "tor_fetch", "result": tor_fetch})

    status = http.get("/tools/status").json()
    report["tor"] = {
        "connection": status.get("tor"),
        "search_configured": status.get("tor_search_configured"),
        "browser": status.get("tor_browser"),
    }
    tools_ok = all(
        item["result"].get("event") == "tool_result"
        and not (item["result"].get("data") or {}).get("error")
        for item in report["checks"]
    )
    tor_ok = (status.get("tor") or {}).get("verified_chain") is True
    report["verdict"] = "PASS" if tools_ok and tor_ok else "FAIL"
    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=1)
    print(json.dumps(report, ensure_ascii=False, indent=1)[:4000])
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
