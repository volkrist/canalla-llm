"""Probe a *running* Pod's published ports without its credential.

The gateway must refuse an unauthenticated request, so a 401 is evidence the port is bound and
the proxy path works. It cannot replace an authenticated inference proof, which needs the key that
created the Pod; this is only the diagnostic that separates "port not reachable" from "auth works".

    python scripts/probe_unsigned.py <pod_id>
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request


def probe(url: str, method: str = "GET") -> dict:
    request = urllib.request.Request(
        url, headers={"User-Agent": "canalla-llm/1.2.10 (unsigned probe)"}, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            return {"url": url, "method": method, "status": response.status, "body": response.read(300).decode("utf-8", "replace")}
    except urllib.error.HTTPError as error:
        return {"url": url, "method": method, "status": error.code, "body": error.read(300).decode("utf-8", "replace")}
    except Exception as error:  # noqa: BLE001
        return {"url": url, "method": method, "error": f"{error.__class__.__name__}: {error}"}


def main() -> int:
    pod = sys.argv[1]
    base = f"https://{pod}-9000.proxy.runpod.net"
    heartbeat = f"https://{pod}-9001.proxy.runpod.net"
    rows = [
        probe(base + "/v1/models"),
        probe(base + "/health"),
        probe(heartbeat + "/heartbeat"),
        probe(heartbeat + "/heartbeat", "POST"),
    ]
    print(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
