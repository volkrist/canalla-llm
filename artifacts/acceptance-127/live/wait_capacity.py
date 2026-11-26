"""Bounded, read-only wait for a bookable compatible card in the product's own view.

The provider's stock comes and goes in short windows. This watcher asks the same DC-scoped options
the Settings picker uses, records every pass, and exits 0 as soon as one compatible card is
selectable. It never starts, stops or books anything.

    python artifacts/acceptance-127/live/wait_capacity.py [--minutes 45]
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

API = "http://127.0.0.1:8000"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"
HERE = Path(__file__).resolve().parent
OUT = HERE / "capacity-wait.json"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=45)
    parser.add_argument("--every", type=float, default=45)
    args = parser.parse_args()

    http = httpx.Client(base_url=API, timeout=90)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    http.headers["Authorization"] = f"Bearer {token['access_token']}"

    passes: list[dict] = []
    deadline = time.time() + args.minutes * 60
    while time.time() < deadline:
        try:
            options = http.get("/compute/options").json()["options"]
            good = [
                {"name": row["name"], "rate": row["hourly_rate"]}
                for row in options
                if row["vram_gb"] >= 48 and row.get("selectable")
            ]
            entry = {
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "bookable": good,
                "none": not good,
            }
        except Exception as error:  # noqa: BLE001 - a read failure is recorded, not fatal
            good = []
            entry = {
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "error": f"{type(error).__name__}: {error}"[:200],
            }
        passes.append(entry)
        OUT.write_text(
            json.dumps({"passes": passes, "found": bool(good)}, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        print(json.dumps(entry, ensure_ascii=False), flush=True)
        if good:
            return 0
        time.sleep(args.every)
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
