"""Read-only production baseline (no writes, no VM)."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

# An explicit path lets the rollout verify a rollback snapshot without touching production.
DB = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
    os.path.expandvars(r"%LOCALAPPDATA%\Alex LLM\data\alex.db")
)
URI = "file:" + DB.as_posix() + "?mode=ro"
# Columns the application legitimately updates while it runs. Everything else is user content and
# must survive an upgrade unchanged.
VOLATILE = {
    "updated_at",
    "last_active_at",
    "last_used_at",
    "last_seen_at",
    "accessed_at",
    "expires_at",
}
DIGESTED = (
    "users",
    "chats",
    "messages",
    "memories",
    "projects",
    "local_tasks",
    "documents",
    "tool_permissions",
    "compute_preferences",
    "rag_preferences",
)


def one(conn: sqlite3.Connection, sql: str) -> object:
    row = conn.execute(sql).fetchone()
    return row[0] if row else None


def content_digest(conn: sqlite3.Connection, name: str) -> dict:
    """A digest of the actual records, not just their number."""
    columns = [row[1] for row in conn.execute(f"pragma table_info({name})")]
    keep = [column for column in columns if column not in VOLATILE]
    if not keep:
        return {"rows": 0, "sha256": "", "columns": []}
    quoted = ", ".join('"' + column + '"' for column in keep)
    rows = conn.execute(f"select {quoted} from {name}").fetchall()
    serialized = sorted(
        json.dumps(list(row), default=str, ensure_ascii=False) for row in rows
    )
    digest = hashlib.sha256()
    for line in serialized:
        digest.update(line.encode("utf-8"))
        digest.update(b"\n")
    return {"rows": len(rows), "sha256": digest.hexdigest(), "columns": keep}


def main() -> int:
    conn = sqlite3.connect(URI, uri=True)
    counts = {}
    for name in (
        "users",
        "chats",
        "messages",
        "tasks",
        "projects",
        "memories",
        "messages_summary",
    ):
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
        "foreign_key_violations": len(
            conn.execute("pragma foreign_key_check").fetchall()
        ),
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
        "content": {
            name: content_digest(conn, name)
            for name in DIGESTED
            if one(
                conn,
                "select count(*) from sqlite_master where type='table' and name='"
                + name
                + "'",
            )
        },
    }
    conn.close()
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
