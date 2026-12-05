"""Rehearse the 1.2.6 -> 1.2.7 migration on a COPY of the production database.

Nothing here writes to the production data root: the source is opened read-only through SQLite's
online backup API, the copy lives under %TEMP%, and the final packaged sidecar runs against the
copy. The rehearsal proves the migration, the data, the foreign keys and the new permission table,
and it proves that a second start does not migrate again or destroy anything.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
SIDECAR = REPO / "apps" / "desktop" / "src-tauri" / "sidecar" / "alex-backend" / "alex-backend.exe"
PROD_DB = Path.home() / "AppData" / "Local" / "Alex LLM" / "data" / "alex.db"
STAGE = Path(os.environ.get("TEMP", ".")) / "canalla-migration-rehearsal"
ROOT = STAGE / "root"
DB = ROOT / "data" / "alex.db"
PORT = 8143
OUT = Path(__file__).resolve().parent / "migration-rehearsal.json"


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
            "projects": one("select count(*) from projects"),
            "memories": one("select count(*) from memories"),
            "tasks": one("select count(*) from local_tasks"),
            "integrity": one("pragma integrity_check"),
            "foreign_key_violations": len(db.execute("pragma foreign_key_check").fetchall()),
            "alembic": one("select version_num from alembic_version"),
            "tables": one("select count(*) from sqlite_master where type='table'"),
        }


def start() -> subprocess.Popen:
    env = {
        **os.environ,
        "ALEX_LLM_DATA_DIR": str(ROOT),
        "ALEX_BACKEND_PORT": str(PORT),
        "ALEX_BACKEND_HOST": "127.0.0.1",
        "ALEX_RUNTIME_MODE": "packaged",
        "ALEX_AI_MODE": "direct",
        "APP_ENV": "development",
        "LLM_CONNECTION_MODE": "static",
        "LLM_BASE_URL": "http://127.0.0.1:18081",
        "LLM_MODEL": "fake-qwen",
        "COMPUTE_BACKGROUND_ENABLED": "false",
        "ALLOW_USER_COMPUTE_START": "false",
    }
    log = (STAGE / "sidecar.log").open("ab")
    return subprocess.Popen(
        [str(SIDECAR)],
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def wait_health(seconds: int) -> dict | None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            body = httpx.get(f"http://127.0.0.1:{PORT}/health", timeout=3).json()
            if body.get("status") == "ok":
                return body
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    return None


def stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def main() -> int:
    if STAGE.exists():
        shutil.rmtree(STAGE, ignore_errors=True)
    (ROOT / "data").mkdir(parents=True, exist_ok=True)

    baseline = counts(PROD_DB)
    snapshot = STAGE / "production-snapshot.db"
    with sqlite3.connect(f"file:{PROD_DB.as_posix()}?mode=ro", uri=True) as source:
        with sqlite3.connect(snapshot) as target:
            source.backup(target)
    shutil.copy2(snapshot, DB)
    before = counts(DB)

    steps: list[str] = []
    steps.append(f"baseline {baseline}")
    steps.append(f"snapshot sha256 {sha256(snapshot)} bytes {snapshot.stat().st_size}")
    assert before["alembic"] == "0016", before

    process = start()
    try:
        health = wait_health(180)
        steps.append(f"first start health {health}")
        assert health is not None, "the backend never became healthy"
        assert health["version"] == "1.2.7", health
    finally:
        stop(process)

    after = counts(DB)
    steps.append(f"after {after}")
    assert after["alembic"] == "0019", after
    assert after["integrity"] == "ok", after
    assert after["foreign_key_violations"] == 0, after
    for key in ("users", "chats", "messages", "projects", "memories", "tasks"):
        assert after[key] == before[key], (key, before[key], after[key])
    with sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True) as db:
        assert db.execute(
            "select count(*) from sqlite_master where type='table' and name='tool_permissions'"
        ).fetchone()[0] == 1
        assert db.execute("select count(*) from tool_permissions").fetchone()[0] == 0
        migrated_messages = db.execute(
            "select id, chat_id, role, content from messages order by id"
        ).fetchall()
        migrated_chats = db.execute("select id, title from chats order by id").fetchall()
    with sqlite3.connect(f"file:{snapshot.as_posix()}?mode=ro", uri=True) as db:
        original_messages = db.execute(
            "select id, chat_id, role, content from messages order by id"
        ).fetchall()
        original_chats = db.execute("select id, title from chats order by id").fetchall()
    assert migrated_messages == original_messages, "a message row changed"
    assert migrated_chats == original_chats, "a chat row changed"
    steps.append(
        f"messages compared row by row: {len(migrated_messages)} identical, "
        f"chats: {len(migrated_chats)} identical"
    )

    # A second start must not migrate again, and must not lose the data it just kept.
    process = start()
    try:
        health = wait_health(120)
        steps.append(f"second start health {health}")
        assert health is not None, "the second start never became healthy"
    finally:
        stop(process)
    again = counts(DB)
    steps.append(f"after second start {again}")
    assert again == after, (after, again)

    backups = sorted((ROOT / "backups").rglob("manifest.json")) if (ROOT / "backups").exists() else []
    backup_hashes = {str(item.relative_to(ROOT)): sha256(item) for item in backups}
    record = json.loads((ROOT / "runtime" / "migration.json").read_text(encoding="utf-8"))
    steps.append(f"migration record {record}")
    assert record["result"] == "ok" and record["from"] == "0016" and record["to"] == "0019", record
    assert record.get("backup"), "the migration must have produced a pre-upgrade backup"
    steps.append(f"pre-upgrade backups {backup_hashes}")

    result = {
        "kind": "1.2.6 -> 1.2.7 migration rehearsal on a copy of production",
        "source": str(PROD_DB),
        "source_counts": baseline,
        "copy": str(DB),
        "sidecar": {"path": str(SIDECAR), "sha256": sha256(SIDECAR)},
        "snapshot_sha256": sha256(snapshot),
        "steps": steps,
        "verdict": "PASS",
    }
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
