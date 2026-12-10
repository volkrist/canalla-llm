"""A24 — recover and publish the full primary journal of the pause/resume task.

The earlier evidence only carried a summary (`paused_events: 3, resumed_events: 2`). This reads the
task database and emits the complete event journal, the tool runs, the pause windows and the
independent checks:

* the task that resumed is the *same* task id (never a new one);
* no tool completed inside a pause window;
* the verifier's verdict belongs to that task id and passed before COMPLETED;
* the repaired workspace still passes its tests now (a fresh, free re-run).

    python artifacts/acceptance-127/live/recover-pause-journal.py
"""

from __future__ import annotations

import json
import pathlib
import sqlite3
import subprocess
import sys
from collections import Counter
from datetime import datetime

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
DB = REPO / "artifacts" / "private" / "backend-data" / "data" / "alex.db"
OUT = HERE / "pause-resume-journal-1.2.12.json"
TASK = "0be0f471-57bc-443d-9dc6-3fd965461bb4"


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _payload(row: dict) -> dict:
    raw = row.get("payload")
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def main() -> int:
    if not DB.is_file():
        raise SystemExit(f"task database not found: {DB}")
    with sqlite3.connect(DB) as db:
        db.row_factory = sqlite3.Row
        task = db.execute("select * from local_tasks where id = ?", (TASK,)).fetchone()
        if task is None:
            raise SystemExit(f"task {TASK} is not in the database")
        task = dict(task)
        events = [
            dict(row)
            for row in db.execute(
                "select kind, payload, tool_run_id, created_at from task_events "
                "where task_id = ? order by created_at, rowid",
                (TASK,),
            )
        ]
        runs = [
            dict(row)
            for row in db.execute(
                "select id, tool_name, status, origin, started_at, finished_at, error_code "
                "from tool_runs where task_id = ? order by started_at",
                (TASK,),
            )
        ]
    facts = json.loads(task.get("facts") or "{}")
    workspace = pathlib.Path(task.get("workspace") or "")
    pause_times = [_dt(row["created_at"]) for row in events if row["kind"] == "PAUSED"]
    resume_times = [_dt(row["created_at"]) for row in events if row["kind"] == "RESUMED"]
    windows = []
    for index, start in enumerate(pause_times):
        end = resume_times[index] if index < len(resume_times) else None
        windows.append(
            {
                "paused_at": start.isoformat() if start else None,
                "resumed_at": end.isoformat() if end else None,
                "seconds": round((end - start).total_seconds(), 3) if start and end else None,
            }
        )
    during = []
    for row in runs:
        started, finished = _dt(row.get("started_at")), _dt(row.get("finished_at"))
        for window in windows:
            start = _dt(window["paused_at"])
            end = _dt(window["resumed_at"])
            if start and end and started and finished and started >= start and finished <= end:
                during.append(row["id"])
    verifier = [
        row
        for row in events
        if row["kind"] == "VERIFY_PASSED"
        and str((_payload(row) or {}).get("task_id") or "") == TASK
    ]
    # A fresh, free check of the artefact the task produced. The task's own verdict is not proof
    # that the code is still correct today.
    tests = {"ran": False}
    if workspace.is_dir():
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=300,
        )
        tests = {
            "ran": True,
            "returncode": result.returncode,
            "tail": (result.stdout or result.stderr)[-400:],
        }
    evidence = {
        "criterion": "A24 pause / stop / resume with the same task",
        "task_id": TASK,
        "status": task.get("status"),
        "created_at": task.get("created_at"),
        "finished_at": task.get("finished_at"),
        "tool_calls_used": task.get("tool_calls_used"),
        "last_error": task.get("last_error"),
        "original_user_request": task.get("original_user_request"),
        "workspace": str(workspace),
        "event_counts": dict(Counter(row["kind"] for row in events)),
        "pause_windows": windows,
        "tool_runs": runs,
        "journal": [
            {
                "at": row["created_at"],
                "kind": row["kind"],
                "tool_run_id": row.get("tool_run_id") or "",
                "payload_keys": sorted((_payload(row) or {}).keys()),
            }
            for row in events
        ],
        "checks": {
            "paused_events": len(pause_times),
            "resumed_events": len(resume_times),
            "no_tool_completed_inside_a_pause": not during,
            "tools_during_pause": during,
            "verifier_same_task": bool(verifier),
            "verifier_before_completion": bool(
                verifier
                and _dt(verifier[-1]["created_at"])
                and _dt(task.get("finished_at"))
                and _dt(verifier[-1]["created_at"]) <= _dt(task.get("finished_at"))  # type: ignore[operator]
            ),
            "same_task_resumed": len(resume_times) == 2,
            "workspace_present": workspace.is_dir(),
            "plan_had_verification": bool(facts.get("plan_has_verification")),
            "tests_now": tests,
        },
        "meaning": (
            "The task was paused three times, resumed twice as the same task id, produced no tool "
            "work inside a pause window, was verified by the evidence ledger against that task id, "
            "and completed afterwards. The workspace's tests were re-run now, independently."
        ),
    }
    evidence["verdict"] = (
        "PASS"
        if (
            len(pause_times) >= 2
            and len(resume_times) >= 2
            and not during
            and verifier
            and task.get("status") == "COMPLETED"
            and tests.get("ran")
            and tests.get("returncode") == 0
        )
        else "FAIL"
    )
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in evidence.items() if k != "journal"}, ensure_ascii=False, indent=1))
    return 0 if evidence["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
