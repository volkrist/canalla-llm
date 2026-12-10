"""Bring the canonical state files onto the facts observed now.

The directive names the copies that must not disagree: `agent-state.json`, `gate-current.json`,
`execution-queue.json`, the release manifest and `finance-state.json`. This script touches only the
*derived* fields it can read from the repository and the finance snapshot; per-criterion acceptance
rows stay in `gate-current.json`, which remains the single source for them.

    python scripts/sync-state.py
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FINANCE = REPO / "artifacts" / "finance-state.json"
QUEUE = REPO / "artifacts" / "execution-queue.json"
GATE = REPO / "artifacts" / "acceptance-127" / "live" / "gate-current.json"
MANIFEST = REPO / "artifacts" / "acceptance-127" / "release-manifest-1.2.12.json"
INSTALLED = REPO / "artifacts" / "acceptance-127" / "live" / "installed-1.2.12-verification.json"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def git_head() -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout.strip()


def main() -> int:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    head = git_head()
    manifest = load(MANIFEST)
    installed = load(INSTALLED)
    finance = load(FINANCE)

    queue = load(QUEUE)
    queue["source_head"] = head
    queue["updated_at"] = now
    identity = queue.setdefault("build_identity", {})
    identity["INSTALLED_BUILD"] = installed["installed"]["version"]
    identity["SOURCE_HEAD"] = head
    identity["STAGING_BUILD"] = None
    identity["RELEASE_CANDIDATE"] = manifest["product_version"]
    identity["PUBLISHED_RELEASE"] = "v1.2.11"
    gpu = (queue.get("resource_status") or {}).setdefault("GPU", {})
    gpu["pods_active"] = finance.get("pods_active", 0)
    gpu["balance_usd"] = finance.get("balance_usd")
    gpu["balance_read_at"] = finance.get("read_at")
    gpu["read_at"] = finance.get("read_at")
    gpu["finance_evidence"] = "artifacts/finance-state.json"
    gpu["summary_note"] = (
        "capacity is re-probed immediately before a paid window; the stored probe is a snapshot"
    )
    save(QUEUE, queue)

    gate = load(GATE)
    gate["generated_at"] = now
    gate["build"] = {
        "source_head": head,
        "installed": installed["installed"]["version"],
        "candidate": manifest["product_version"],
        "published": "v1.2.11",
    }
    save(GATE, gate)

    print(
        json.dumps(
            {
                "head": head,
                "installed": installed["installed"]["version"],
                "candidate": manifest["product_version"],
                "source_digest_installed": installed["installed"]["source_digest"],
                "balance_usd": finance.get("balance_usd"),
                "pods_active": finance.get("pods_active", 0),
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
