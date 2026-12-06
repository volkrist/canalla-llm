"""Seed a deterministic 1000-event history into the staging task for the scroll E2E."""

from __future__ import annotations

import json
import sqlite3
import uuid

DB = r"C:\Users\Volkr\AppData\Local\Temp\canalla-127-stage\root\data\alex.db"
TASK = "22afc7fe-d9f7-4f0d-ad2a-32e8c0b4136e"

with sqlite3.connect(DB) as db:
    db.execute("delete from task_events where task_id=? and kind='SCROLL_PROBE'", (TASK,))
    for index in range(1000):
        db.execute(
            "insert into task_events(id,task_id,kind,payload,created_at) values(?,?,?,?,?)",
            (
                str(uuid.uuid4()),
                TASK,
                "SCROLL_PROBE",
                json.dumps({"tool": "probe", "summary": f"event {index}"}),
                f"2026-12-06 09:00:{index % 60:02d}.{index:06d}",
            ),
        )
    db.commit()
    print(db.execute("select count(*) from task_events where task_id=?", (TASK,)).fetchone()[0])
