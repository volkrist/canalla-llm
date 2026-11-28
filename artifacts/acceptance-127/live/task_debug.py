"""What happened to the task chain? Tasks, runs and their errors."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

DB = Path(os.path.expandvars(r"%TEMP%\canalla-127-stage\root\data\alex.db"))
conn = sqlite3.connect("file:" + DB.as_posix() + "?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
tasks = [
    dict(r)
    for r in conn.execute(
        "select id, chat_id, status, title, current_step, last_error, tool_calls_used,"
        " files_changed, completion_summary, started_at, finished_at"
        " from local_tasks order by rowid desc limit 5"
    )
]
print("tasks", json.dumps(tasks, ensure_ascii=False, indent=1, default=str))
runs = [
    dict(r)
    for r in conn.execute(
        "select chat_id, tool_name, status, error_code from tool_runs order by rowid desc limit 14"
    )
]
print("runs", json.dumps(runs, ensure_ascii=False, indent=1, default=str))
