"""A consistent SQLite snapshot (WAL included) without touching the live database.

    python snapshot_db.py <source.db> <destination.db>

Uses sqlite3's online backup API, then verifies the copy with integrity_check and reports its
SHA-256. The source is opened read-only; nothing is written to production.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: snapshot_db.py <source.db> <destination.db>")
    source = Path(sys.argv[1])
    destination = Path(sys.argv[2])
    if not source.is_file():
        raise SystemExit(f"source database missing: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()

    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(destination, timeout=30)
    try:
        src.backup(dst)
        dst.execute("pragma journal_mode=delete")
        dst.commit()
        integrity = dst.execute("pragma integrity_check").fetchone()[0]
        if integrity != "ok":
            raise SystemExit(f"snapshot_integrity_failed: {integrity}")
        counts = {
            name: dst.execute(f"select count(*) from {name}").fetchone()[0]
            for name in ("users", "chats", "messages", "memories", "local_tasks")
            if dst.execute(
                "select count(*) from sqlite_master where type='table' and name=?", (name,)
            ).fetchone()[0]
        }
        alembic = dst.execute("select version_num from alembic_version").fetchone()
    finally:
        dst.close()
        src.close()

    print(
        json.dumps(
            {
                "source": str(source),
                "destination": str(destination),
                "bytes": destination.stat().st_size,
                "sha256": sha256(destination),
                "integrity": integrity,
                "counts": counts,
                "alembic": alembic[0] if alembic else None,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
