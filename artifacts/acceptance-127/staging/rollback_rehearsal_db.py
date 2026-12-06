"""Create/verify a tiny SQLite database for the rollback rehearsal (never production)."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path


def main() -> int:
    action, path, value = (
        sys.argv[1],
        Path(sys.argv[2]),
        (sys.argv[3] if len(sys.argv) > 3 else ""),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        if action == "create":
            db.execute(
                "create table if not exists marker (id integer primary key, value text)"
            )
            db.execute("delete from marker")
            db.execute("insert into marker (value) values (?)", (value or "original",))
            db.commit()
        elif action == "read":
            print(
                db.execute("select value from marker order by id limit 1").fetchone()[0]
            )
        else:
            raise SystemExit(f"unknown action {action}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
