"""Read-only reconstruction of the last staging tasks from their own database.

Prints one bounded sequence per task: terminal state, last error, plan, tool runs with real
arguments/digests, verification, and the tail of events. No writes, no network, no GPU.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

DB = Path(os.environ["ALEX_STAGE_DB"]) if os.environ.get("ALEX_STAGE_DB") else (
    Path(os.environ["TEMP"]) / "canalla-127-stage" / "root" / "data" / "alex.db"
)


def rows(db, sql, params=()):
    db.row_factory = sqlite3.Row
    return [dict(row) for row in db.execute(sql, params)]


def main() -> int:
    db = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    tasks = rows(
        db,
        "select id, chat_id, title, status, current_step, last_error, tool_calls_used,"
        " files_changed, started_at, finished_at, verification, facts, checkpoint"
        " from local_tasks order by started_at desc limit 12",
    )
    out = []
    for task in tasks:
        tid = task["id"]
        events = rows(
            db,
            "select kind, payload, created_at from task_events where task_id=? order by created_at",
            (tid,),
        )
        runs = rows(
            db,
            "select tool_name, status, error_code, input_digest, result_digest, started_at,"
            " finished_at, result_metadata from tool_runs where task_id=? order by started_at",
            (tid,),
        )
        steps = rows(
            db,
            "select title, status, tool_category, attempts, result_summary from task_steps"
            " where task_id=? order by position",
            (tid,),
        )
        verification = json.loads(task["verification"] or "{}")
        facts = json.loads(task["facts"] or "{}")
        out.append(
            {
                "task": {
                    key: task[key]
                    for key in (
                        "id",
                        "chat_id",
                        "title",
                        "status",
                        "current_step",
                        "last_error",
                        "tool_calls_used",
                        "files_changed",
                        "started_at",
                        "finished_at",
                    )
                },
                "steps": steps,
                "verification": {
                    "tests": verification.get("tests"),
                    "evidence_ok": verification.get("evidence_ok"),
                    "evidence_summary": verification.get("evidence_summary"),
                    "agent": verification.get("agent"),
                    "failed": [
                        item
                        for item in verification.get("evidence") or []
                        if not item.get("ok")
                    ][-6:],
                },
                "facts": {
                    key: facts.get(key)
                    for key in (
                        "verification_stale",
                        "verification_recorded",
                        "tests_passed",
                        "baseline_tests",
                        "source_count",
                        "last_failures",
                        "metrics",
                    )
                },
                "runs": [
                    {
                        "tool": run["tool_name"],
                        "status": run["status"],
                        "error": run["error_code"],
                        "input": (run["input_digest"] or "")[:16],
                        "result": (run["result_digest"] or "")[:16],
                    }
                    for run in runs[-30:]
                ],
                "events_tail": [
                    {
                        "kind": event["kind"],
                        "payload": event["payload"],
                        "at": event["created_at"],
                    }
                    for event in events[-20:]
                ],
                "event_counts": {
                    kind: sum(1 for event in events if event["kind"] == kind)
                    for kind in sorted({event["kind"] for event in events})
                },
            }
        )
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str)[:60000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
