"""Point the live acceptance backend at one workspace, and prove the preference landed.

The prompt is the product's own; only the root is chosen here. The device host writes into this
directory, so an acceptance that forgets to set it is measuring the wrong folder.

    python artifacts/acceptance-127/live/set_workspace.py --workspace artifacts/private/prepared/workspace-long
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from product_task import login


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--computer", default="trusted", choices=["off", "ask", "trusted"])
    parser.add_argument("--autonomy", default="remember", choices=["ask", "auto", "remember"])
    args = parser.parse_args()

    root = Path(args.workspace).resolve()
    if not root.is_dir():
        print(json.dumps({"ok": False, "error": "workspace_missing", "path": str(root)}))
        return 2
    http = login()
    prefs = http.get("/tools/preferences").json()
    prefs.update(
        {
            "computer_mode": args.computer,
            "autonomy_mode": args.autonomy,
            "workspace_roots": [str(root)],
            # The 1.2.12 candidate has no product cap; say so instead of inheriting a staging value.
            "task_max_tools": None,
            "task_max_files": None,
            "task_max_seconds": None,
            "task_max_plan_revisions": None,
        }
    )
    response = http.put("/tools/preferences", json=prefs)
    response.raise_for_status()
    applied = http.get("/tools/preferences").json()
    print(
        json.dumps(
            {
                "ok": applied.get("workspace_roots") == [str(root)]
                and applied.get("computer_mode") == args.computer,
                "workspace_roots": applied.get("workspace_roots"),
                "computer_mode": applied.get("computer_mode"),
                "autonomy_mode": applied.get("autonomy_mode"),
                "task_max_tools": applied.get("task_max_tools"),
            },
            ensure_ascii=False,
        )
    )
    return 0 if applied.get("workspace_roots") == [str(root)] else 3


if __name__ == "__main__":
    raise SystemExit(main())
