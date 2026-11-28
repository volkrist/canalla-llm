"""Read-only production baseline (no writes, no VM)."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

DB = Path(os.path.expandvars(r"%LOCALAPPDATA%\Alex LLM\data\alex.db"))
URI = "file:" + DB.as_posix() + "?mode=ro"


def one(conn: sqlite3.Connection, sql: str) -> object:
    row = conn.execute(sql).fetchone()
    return row[0] if row else None


def main() -> int:
    conn = sqlite3.connect(URI, uri=True)
    counts = {}
    for name in ("users", "chats", "messages", "tasks", "projects", "memories", "messages_summary"):
        try:
            counts[name] = one(conn, f"select count(*) from {name}")
        except sqlite3.Error:
            counts.pop(name, None)
    report = {
        "db": str(DB),
        "exists": DB.is_file(),
        "bytes": DB.stat().st_size if DB.is_file() else 0,
        "counts": counts,
        "integrity": one(conn, "pragma integrity_check"),
        "foreign_key_violations": len(conn.execute("pragma foreign_key_check").fetchall()),
        "alembic": one(conn, "select version_num from alembic_version"),
        "tables": one(
            conn,
            "select count(*) from sqlite_master where type='table' and name not like 'sqlite_%'",
        ),
        "task_tables": [
            row[0]
            for row in conn.execute(
                "select name from sqlite_master where type='table' and name like '%task%' order by name"
            )
        ],
    }
    conn.close()
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
