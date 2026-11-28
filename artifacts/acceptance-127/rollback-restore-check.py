"""Prove the fresh rollback snapshot restores: copy it elsewhere and open the copy."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path

STAMP = "20261128T153124Z"
SRC = Path(os.path.expandvars(r"%LOCALAPPDATA%\Alex LLM\rollback-1.2.6")) / STAMP / "data" / "alex.db"
TARGET = Path(os.path.expandvars(r"%TEMP%\canalla-rollback-restore")) / "alex.db"


def main() -> int:
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.unlink(missing_ok=True)
    shutil.copy2(SRC, TARGET)
    with sqlite3.connect(f"file:{TARGET.as_posix()}?mode=ro", uri=True) as db:
        one = lambda sql: db.execute(sql).fetchone()[0]  # noqa: E731
        report = {
            "restored_from": str(SRC),
            "restored_to": str(TARGET),
            "bytes": TARGET.stat().st_size,
            "users": one("select count(*) from users"),
            "chats": one("select count(*) from chats"),
            "messages": one("select count(*) from messages"),
            "tasks": one("select count(*) from local_tasks"),
            "integrity": one("pragma integrity_check"),
            "foreign_key_violations": len(db.execute("pragma foreign_key_check").fetchall()),
            "alembic": one("select version_num from alembic_version"),
        }
    ok = (
        report["users"] == 2
        and report["chats"] == 54
        and report["messages"] == 120
        and report["tasks"] == 30
        and report["integrity"] == "ok"
        and report["foreign_key_violations"] == 0
        and report["alembic"] == "0016"
    )
    report["verdict"] = "PASS" if ok else "FAIL"
    out = Path(__file__).resolve().parent / "rollback-restore-check.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
