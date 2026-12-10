"""Rebuild the complete journal of one finished task from the product's own database.

`stage-s4-repair-3.json` was written by the acceptance driver, which polled the task while it was
still WAITING_DEVICE and then left: it holds the parked state, not the ending. The *product* has the
whole story — model responses, tool calls, tool results, the resume, the final COMPLETED — and that
is the authoritative record.

This does not touch the historical snapshot. It writes a separate document that says where it came
from, so an incomplete driver capture can never be mistaken for the task's real ending again.

    python artifacts/acceptance-127/live/recover_task_evidence.py <task-id>
"""

from __future__ import annotations

import collections
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
DB = REPO / "artifacts" / "private" / "backend-data" / "data" / "alex.db"
OUT = HERE / "stage-s4-repair-3-final.json"


def main() -> int:
    task_id = sys.argv[1] if len(sys.argv) > 1 else "e2900172-4ca3-4b24-9871-d2e9cb62ac9e"
    if not DB.is_file():
        print(json.dumps({"error": "acceptance database not found", "path": str(DB)}))
        return 2
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    row = con.execute(
        """select id,status,title,original_user_request,chat_id,generation_id,started_at,finished_at,
                  last_error,tool_calls_used,facts,verification,checkpoint,workspace,completion_summary
           from local_tasks where id = ?""",
        (task_id,),
    ).fetchone()
    if row is None:
        # The id in the report is a prefix in some places; accept that too.
        row = con.execute(
            """select id,status,title,original_user_request,chat_id,generation_id,started_at,finished_at,
                      last_error,tool_calls_used,facts,verification,checkpoint,workspace,completion_summary
               from local_tasks where id like ? order by started_at desc limit 1""",
            (task_id.split("-")[0] + "%",),
        ).fetchone()
    if row is None:
        print(json.dumps({"error": "task not found", "task_id": task_id}))
        return 3
    (
        tid, status, title, request, chat_id, generation_id, started, finished, last_error,
        tool_calls_used, facts, verification, checkpoint, workspace, summary,
    ) = row
    events = con.execute(
        "select kind,payload,created_at from task_events where task_id=? order by created_at",
        (tid,),
    ).fetchall()
    tools = collections.Counter()
    results = []
    model_responses = 0
    for kind, payload, created in events:
        try:
            data = json.loads(payload or "{}")
        except ValueError:
            data = {}
        if kind == "MODEL_TOOL_CALL":
            tools[data.get("tool")] += 1
        elif kind == "MODEL_RESPONSE":
            model_responses += 1
        elif kind == "TOOL_RESULT":
            results.append(
                {
                    "at": created,
                    "tool": data.get("tool"),
                    "executed": data.get("executed"),
                    "error": data.get("error") or "",
                    "tool_call_id": data.get("tool_call_id"),
                }
            )
    counts = collections.Counter(kind for kind, _p, _c in events)
    document = {
        "document": "final task journal, recovered from the product database",
        "origin": "sqlite local_tasks + task_events of the acceptance backend",
        "recovered_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "supersedes": "stage-s4-repair-3.json (driver capture, stopped at WAITING_DEVICE)",
        "task": {
            "id": tid,
            "status": status,
            "title": title,
            "chat_id": chat_id,
            "generation_id": generation_id,
            "started_at": started,
            "finished_at": finished,
            "last_error": last_error,
            "tool_calls_used": tool_calls_used,
            "completion_summary": summary,
            "workspace": workspace,
            "original_user_request": request,
        },
        "events": {"total": len(events), "by_kind": dict(counts)},
        "model_responses": model_responses,
        "tool_calls_by_name": dict(tools),
        "tool_results": results,
        "state_machine": {
            "waiting_device": counts.get("WAITING_DEVICE", 0),
            "resumed": counts.get("RESUMED", 0),
            "completed": counts.get("COMPLETED", 0),
        },
        "facts": json.loads(facts or "{}"),
        "verification": json.loads(verification or "{}"),
        "checkpoint_files_changed": (json.loads(checkpoint or "{}")).get("changed_files"),
        "independent_check": "artifacts/acceptance-127/live/verify-repair.json",
    }
    OUT.write_text(json.dumps(document, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    con.close()
    print(
        json.dumps(
            {
                "task": tid,
                "status": status,
                "events": len(events),
                "model_responses": model_responses,
                "tool_calls": dict(tools),
                "tool_results": len(results),
                "waiting_device": counts.get("WAITING_DEVICE", 0),
                "resumed": counts.get("RESUMED", 0),
                "completed": counts.get("COMPLETED", 0),
                "written": str(OUT),
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0 if status == "COMPLETED" else 4


if __name__ == "__main__":
    raise SystemExit(main())
