"""The transition history of the interrupted task."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

DB = Path(os.path.expandvars(r"%TEMP%\canalla-127-stage\root\data\alex.db"))
conn = sqlite3.connect("file:" + DB.as_posix() + "?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
task = "25eb0b91-715a-45b4-8ba0-f448aea5610a"
print("columns", [r[1] for r in conn.execute("pragma table_info(task_events)")])
rows = [
    dict(r)
    for r in conn.execute(
        "select * from task_events where task_id=? order by rowid", (task,)
    )
]
print(json.dumps(rows, ensure_ascii=False, indent=1, default=str)[:4000])
print("checkpoints", [dict(r) for r in conn.execute("select * from task_checkpoints where task_id=? order by rowid desc limit 2", (task,))])
