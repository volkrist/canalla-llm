"""Bounded, read-only capacity watch for the LIVE run.

Asks the product's own GPU options (the same DC-scoped view the Settings picker uses) once every
30 seconds and records the bookable compatible cards. It never starts or stops anything.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

API = "http://127.0.0.1:8000"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"
HERE = Path(__file__).resolve().parent


def main() -> int:
    http = httpx.Client(base_url=API, timeout=90)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    http.headers["Authorization"] = f"Bearer {token['access_token']}"
    passes = []
    for step in range(16):  # 16 × 30 s = 8 minutes, then stop and report honestly
        try:
            options = http.get("/compute/options").json()["options"]
        except Exception as error:  # noqa: BLE001 - a read failure is recorded, not fatal
            passes.append({"at": datetime.now(timezone.utc).isoformat(), "error": str(error)[:200]})
            time.sleep(30)
            continue
        good = [
            {"name": row["name"], "rate": row["hourly_rate"], "reason": row.get("reason")}
            for row in options
            if row["vram_gb"] >= 48 and row.get("selectable")
        ]
        entry = {
            "at": datetime.now(timezone.utc).isoformat(),
            "step": step,
            "bookable": good,
            "cheapest_reason": next(
                (r.get("reason") for r in options if r["vram_gb"] >= 48 and r["hourly_rate"] == "1.09"),
                None,
            ),
        }
        passes.append(entry)
        (HERE / "capacity-watch.json").write_text(
            json.dumps({"passes": passes}, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        if good:
            return 0
        time.sleep(30)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
