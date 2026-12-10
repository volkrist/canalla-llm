"""A28 — a native staging rollback with the real binaries, in isolated directories.

Not a VM and not the owner's install. The product's own backup is created against a private data
root, the "upgrade" mutates that root, and the **packaged** `alex-backend.exe --restore-backup`
puts the verified state back. The result is proven by content and by the database rows, and a
safety backup must exist afterwards.

    apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/a28_staging_rollback.py
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "apps" / "backend"))
VENV = REPO / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
SIDECAR = REPO / "apps" / "backend" / "dist" / "alex-backend" / "alex-backend.exe"
OUT = Path(__file__).resolve().parent / "a28-staging-rollback.json"
MARKER = "CANALLA-A28-MARKER"
MUTATION = "CANALLA-A28-MUTATION"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def migrate(root: Path) -> None:
    environment = {**os.environ, "ALEX_LLM_DATA_DIR": str(root), "JWT_SECRET": "a28-" + "x" * 60}
    completed = subprocess.run(
        [str(VENV), "-c", "from app.runtime_entry import prepare, migrate; prepare(); migrate()"],
        cwd=str(REPO / "apps" / "backend"),
        env=environment,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if completed.returncode != 0:
        raise SystemExit(f"migrate failed: {completed.stderr[-800:]}")


def add_user(root: Path, email: str) -> None:
    connection = sqlite3.connect(root / "data" / "alex.db")
    try:
        connection.execute(
            "insert into users (id, email, password_hash, created_at, role) "
            "values (?, ?, ?, ?, 'user')",
            (email, email, "hash", now()),
        )
        connection.commit()
    finally:
        connection.close()


def users(root: Path) -> list[str]:
    connection = sqlite3.connect(root / "data" / "alex.db")
    try:
        return sorted(row[0] for row in connection.execute("select email from users"))
    finally:
        connection.close()


def main() -> int:
    base = Path(tempfile.mkdtemp(prefix="canalla-a28-"))
    root = base / "data-root"
    root.mkdir(parents=True)
    evidence: dict = {"at": now(), "root": str(root), "sidecar": str(SIDECAR), "steps": []}

    migrate(root)
    add_user(root, "before@example.com")
    (root / "documents").mkdir(exist_ok=True)
    marker = root / "documents" / "marker.txt"
    marker.write_text(MARKER, encoding="utf-8")
    evidence["steps"].append({"step": "state_before", "users": users(root), "marker": marker.read_text()})

    from app.backup.archive import BackupService

    created = BackupService(root).create_now(kind="manual", label="a28")
    backup_dir = Path(created["path"]) if created.get("path") else Path(str(created.get("directory")))
    evidence["steps"].append({"step": "backup", "result": created})
    evidence["backup_dir"] = str(backup_dir)

    # The "upgrade": a new user, the user's document deleted, a new document written.
    add_user(root, "after@example.com")
    marker.unlink()
    (root / "documents" / "new.txt").write_text(MUTATION, encoding="utf-8")
    evidence["steps"].append(
        {"step": "mutated", "users": users(root), "marker_exists": marker.is_file()}
    )

    environment = {**os.environ, "ALEX_LLM_DATA_DIR": str(root), "JWT_SECRET": "a28-" + "x" * 60}
    completed = subprocess.run(
        [str(SIDECAR), "--restore-backup", str(backup_dir)],
        cwd=str(REPO / "apps" / "backend"),
        env=environment,
        capture_output=True,
        text=True,
        timeout=300,
    )
    evidence["restore"] = {
        "returncode": completed.returncode,
        "stdout": (completed.stdout or "")[-1200:],
        "stderr": (completed.stderr or "")[-1200:],
    }
    result_file = root / "runtime" / "backup-restore.json"
    result = json.loads(result_file.read_text(encoding="utf-8")) if result_file.is_file() else {}
    evidence["result"] = result

    restored_marker = marker.is_file() and marker.read_text(encoding="utf-8") == MARKER
    restored_users = users(root)
    safety = result.get("safety_backup_id") or result.get("safety_backup")
    evidence["verification"] = {
        "marker_restored": restored_marker,
        "users_after": restored_users,
        "mutation_gone": not (root / "documents" / "new.txt").is_file(),
        "safety_backup": safety,
    }
    ok = (
        completed.returncode == 0
        and bool(result.get("restored"))
        and restored_marker
        and restored_users == ["before@example.com"]
        and not (root / "documents" / "new.txt").is_file()
        and bool(safety)
    )
    evidence["ok"] = ok
    evidence["finished_at"] = now()
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"ok": ok, **evidence["verification"], "restore_rc": completed.returncode}, ensure_ascii=False))
    shutil.rmtree(base, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
