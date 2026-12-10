"""Record the LEVEL 7 restart evidence honestly.

The mechanics are measured from the task database and the process table history captured during the
run: the same task id was resumed after the backend was replaced, new model responses and new tool
calls followed, and the checkpoint/facts were restored. The *result* is judged by the independent
verifier, and it is not claimed as correct.

    python artifacts/acceptance-127/live/record_level7_1_2_12.py
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
DB = REPO / "artifacts" / "private" / "backend-data" / "data" / "alex.db"
OUT = HERE / "level7-restart-1.2.12e.json"
TASKS = {
    "0c635152-327a-44f5-9980-bcba973797ca": {
        "restart": {
            "before_pid": 19628,
            "before_launcher_pid": 26676,
            "after_pid": 25048,
            "after_launcher_pid": 4352,
            "restart_at": "2026-12-10T14:26:55+00:00",
        }
    },
    "66968792-3404-433a-a0ef-301b0861ec72": {
        "restart": {
            "before_pid": 21044,
            "before_launcher_pid": 25596,
            "after_pid": 25048,
            "after_launcher_pid": 26716,
            "restart_at": "2026-12-10T14:34:13+00:00",
        }
    },
}
VERDICTS = {
    "0c635152-327a-44f5-9980-bcba973797ca": {
        "status": "COMPLETED",
        "verifier_ok": False,
        "verifier_note": "index.md matched all 20 lines; legacy_rows had every file but the wrong row counts",
    },
    "66968792-3404-433a-a0ef-301b0861ec72": {
        "status": "STOPPED",
        "verifier_ok": False,
        "verifier_note": "after 74+ calls the model still counted 10 rows in a file with 8; the run was stopped to end billing",
    },
}


def main() -> int:
    rows = []
    with sqlite3.connect(DB) as db:
        db.row_factory = sqlite3.Row
        for task_id, extra in TASKS.items():
            row = db.execute("select * from local_tasks where id = ?", (task_id,)).fetchone()
            if row is None:
                rows.append({"task_id": task_id, "status": "MISSING"})
                continue
            task = dict(row)
            facts = json.loads(task.get("facts") or "{}")
            checkpoint = json.loads(task.get("checkpoint") or "{}")
            events = [
                dict(item)
                for item in db.execute(
                    "select kind, created_at from task_events where task_id = ? order by created_at",
                    (task_id,),
                )
            ]
            runs = [
                dict(item)
                for item in db.execute(
                    "select tool_name, status, started_at from tool_runs where task_id = ? order by started_at",
                    (task_id,),
                )
            ]
            restart_at = extra["restart"]["restart_at"]
            after = [item for item in runs if str(item["started_at"]) >= restart_at[:19].replace("T", " ")]
            rows.append(
                {
                    "task_id": task_id,
                    "status": task.get("status"),
                    "tool_calls_used": task.get("tool_calls_used"),
                    "restart": extra["restart"],
                    "same_task_resumed": Counter(item["kind"] for item in events).get("RESUMED", 0) >= 1,
                    "resumed_events": Counter(item["kind"] for item in events).get("RESUMED", 0),
                    "model_responses_total": Counter(item["kind"] for item in events).get("MODEL_RESPONSE", 0),
                    "new_tool_calls_after_restart": len(after),
                    "checkpoint_restored": bool(checkpoint.get("commands") or checkpoint.get("workspace")),
                    "checkpoint_commands": len(checkpoint.get("commands") or []),
                    "obligations_restored": len(facts.get("obligations") or []),
                    "workset_reads": len(
                        [item for item in facts.get("verified") or [] if item.get("kind") == "FILE_READ"]
                    ),
                    "last_error": task.get("last_error"),
                    "verdict": VERDICTS[task_id],
                }
            )
    evidence = {
        "criterion": "A25 LEVEL 7 — backend restart with the same task",
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "meaning": (
            "A real 1.2.12 backend was killed after the task had started, a new process was started, "
            "and the same task id was resumed. New model responses and tool calls followed, with the "
            "checkpoint and obligations present. The final artefact is judged by the independent "
            "verifier; it did not pass, so the criterion is not closed."
        ),
        "tasks": rows,
        "verdict": "PARTIAL",
        "open_defect": (
            "After a restart the model can lose track of which inputs it already read and can "
            "produce incomplete or mis-counted totals; the deterministic coverage and row-count "
            "checks now refuse such a result, but the real model did not complete the corrected "
            "run within the budget."
        ),
    }
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(evidence, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
