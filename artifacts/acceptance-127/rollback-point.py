"""Create and verify a local rollback point for the installed production 1.2.6.

Read-only with respect to the running product: the database is copied through SQLite's online
backup API and then verified by opening the copy. The installed program directory is copied so the
exact 1.2.6 binaries can be put back. Nothing is written into Git and no credential is exported.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

LOCAL = Path.home() / "AppData" / "Local"
PROD_DB = LOCAL / "Alex LLM" / "data" / "alex.db"
PROD_PROGRAM = LOCAL / "Programs" / "Canalla LLM"
STAGE = LOCAL / "Alex LLM" / "rollback-1.2.6"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def counts(path: Path) -> dict:
    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as db:
        one = lambda sql: db.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "users": one("select count(*) from users"),
            "chats": one("select count(*) from chats"),
            "messages": one("select count(*) from messages"),
            "tasks": one("select count(*) from local_tasks"),
            "integrity": one("pragma integrity_check"),
            "foreign_key_violations": len(db.execute("pragma foreign_key_check").fetchall()),
            "alembic": one("select version_num from alembic_version"),
        }


def main() -> int:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = STAGE / stamp
    (target / "data").mkdir(parents=True, exist_ok=True)

    snapshot = target / "data" / "alex.db"
    with sqlite3.connect(f"file:{PROD_DB.as_posix()}?mode=ro", uri=True) as source:
        with sqlite3.connect(snapshot) as copy:
            source.backup(copy)

    program_copy = target / "program"
    shutil.copytree(PROD_PROGRAM, program_copy, dirs_exist_ok=True)

    installed = PROD_PROGRAM / "alex-llm.exe"
    manifest = {
        "kind": "local rollback point",
        "created_at": stamp,
        "source_db": str(PROD_DB),
        "source_counts": counts(PROD_DB),
        "snapshot": {
            "path": str(snapshot),
            "bytes": snapshot.stat().st_size,
            "sha256": sha256(snapshot),
            "verified_counts": counts(snapshot),
        },
        "program": {
            "path": str(program_copy),
            "version": "1.2.6",
            "exe_sha256": sha256(installed) if installed.is_file() else "",
        },
        "contains_secrets": False,
        "note": (
            "Credentials live in Credential Manager and are deliberately not exported. No file from "
            "this directory may be committed to Git: the database is user data."
        ),
    }
    (target / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=1))
    assert manifest["source_counts"] == manifest["snapshot"]["verified_counts"], "backup differs"
    assert manifest["snapshot"]["verified_counts"]["integrity"] == "ok"
    assert os.path.getsize(snapshot) > 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
