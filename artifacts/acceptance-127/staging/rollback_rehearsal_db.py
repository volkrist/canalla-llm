"""Create/verify a small marker inside a *real-schema* SQLite database (never production).

    python rollback_rehearsal_db.py snapshot <source.db> <destination.db>
    python rollback_rehearsal_db.py mark     <db> <value>
    python rollback_rehearsal_db.py read     <db>

`snapshot` uses SQLite's online backup API, so the copy is WAL-consistent. `mark` adds its own
table to the copy; the application's schema and alembic head stay intact, which is what lets the
restored sidecar actually start.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path


def snapshot(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()
    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(destination, timeout=30)
    try:
        src.backup(dst)
        dst.execute("pragma journal_mode=delete")
        dst.commit()
    finally:
        dst.close()
        src.close()


def main() -> int:
    action = sys.argv[1]
    path = Path(sys.argv[2])
    value = sys.argv[3] if len(sys.argv) > 3 else ""
    if action == "snapshot":
        snapshot(path, Path(value))
        return 0
    with sqlite3.connect(path) as db:
        if action == "mark":
            db.execute(
                "create table if not exists rehearsal_marker (id integer primary key, value text)"
            )
            db.execute("delete from rehearsal_marker")
            db.execute("insert into rehearsal_marker (value) values (?)", (value or "original",))
            db.commit()
        elif action == "read":
            print(db.execute("select value from rehearsal_marker order by id limit 1").fetchone()[0])
        else:
            raise SystemExit(f"unknown action {action}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
