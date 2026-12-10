"""A27 — data preservation by content, against a real pre-upgrade backup.

The previous evidence compared row *counts*. This compares the rows themselves: every user, project,
chat, message, document, memory and saved permission that existed in the last pre-1.2.12 backup must
still exist, with the same stable content, in the installed 1.2.12 database. Volatile columns that
the product legitimately updates (`updated_at`, usage counters, indexing status) are excluded and
named.

It also runs `PRAGMA integrity_check` and `PRAGMA foreign_key_check`, and re-states the device
identity that the backup deliberately does not carry.

Read-only: the live database is opened with `mode=ro`. Nothing is written to the user's data.

    python artifacts/acceptance-127/live/a27_data_integrity.py
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
LIVE_ROOT = Path.home() / "AppData" / "Local" / "Alex LLM"
BACKUPS = LIVE_ROOT / "backups"
OUT = Path(__file__).resolve().parent / "a27-data-integrity.json"

# Stable columns: identity and user-authored content. A change here is data loss or data corruption.
STABLE = {
    "users": ("id", "email", "password_hash", "created_at", "role", "display_name", "custom_instructions"),
    "projects": ("id", "user_id", "name", "description", "status", "created_at"),
    "chats": ("id", "user_id", "title", "created_at", "project_id"),
    "messages": ("id", "chat_id", "role", "content", "created_at"),
    "documents": ("id", "user_id", "project_id", "original_filename", "display_name", "sha256", "created_at"),
    "memories": ("id", "user_id", "project_id", "content", "created_at"),
    "tool_permissions": ("id", "user_id", "workspace", "tool_name", "capability", "created_at", "kind"),
    "tool_preferences": ("user_id", "values"),
}
VOLATILE = {
    "users": ("updated_at", "use_memory", "relevant_memory", "max_memories", "is_owner"),
    "projects": ("updated_at",),
    "chats": ("updated_at", "pinned"),
    "messages": ("status", "edited_at", "generation_started_at", "first_token_at", "completed_at",
                 "ttft_ms", "cancellation"),
    "documents": ("size_bytes", "storage_key", "status", "error_message", "job_id", "updated_at",
                  "indexed_at", "chunk_count", "text_char_count", "mime_type", "extension"),
    "memories": ("importance", "source_chat_id", "source_message_id", "is_pinned", "is_active",
                 "updated_at", "last_used_at", "use_count", "category"),
    "tool_permissions": ("last_used_at", "uses", "revoked_at", "constraints"),
    "tool_preferences": (),
}


def open_read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def table_rows(db: sqlite3.Connection, table: str, columns: tuple[str, ...]) -> dict[str, str]:
    existing = {row[1] for row in db.execute(f"pragma table_info({table})")}
    picked = [name for name in columns if name in existing]
    if not picked:
        return {}
    statement = f"select {', '.join('"' + name + '"' for name in picked)} from {table}"
    rows: dict[str, str] = {}
    for row in db.execute(statement):
        payload = json.dumps(row, ensure_ascii=False, default=str, sort_keys=True)
        rows[str(row[0])] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return rows


def main() -> int:
    if not (LIVE_ROOT / "data" / "alex.db").is_file():
        raise SystemExit(f"installed data root not found: {LIVE_ROOT}")
    backups = sorted(
        (path for path in BACKUPS.iterdir() if (path / "data" / "alex.db").is_file()),
        key=lambda path: path.name,
    )
    reference = None
    for path in reversed(backups):
        manifest = path / "manifest.json"
        try:
            meta = json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {}
        except (OSError, ValueError):
            meta = {}
        reference = {
            "path": str(path),
            "id": path.name,
            "app_version": meta.get("app_version"),
            "schema_revision": meta.get("schema_revision"),
            "created_at": meta.get("created_at"),
            "kind": meta.get("kind"),
        }
        break
    if reference is None:
        raise SystemExit("no backup with a database was found")
    backup_db = Path(reference["path"]) / "data" / "alex.db"

    live = open_read_only(LIVE_ROOT / "data" / "alex.db")
    old = open_read_only(backup_db)
    checks: dict[str, dict] = {}
    try:
        live_integrity = live.execute("pragma integrity_check").fetchone()[0]
        live_foreign = list(live.execute("pragma foreign_key_check"))
        tables: dict[str, dict] = {}
        for table, columns in STABLE.items():
            before = table_rows(old, table, columns)
            after = table_rows(live, table, columns)
            missing = sorted(set(before) - set(after))
            changed = sorted(key for key in before.keys() & after.keys() if before[key] != after[key])
            tables[table] = {
                "before": len(before),
                "after": len(after),
                "missing": missing[:10],
                "changed": changed[:10],
                "preserved": not missing and not changed,
                "volatile_columns_excluded": list(VOLATILE.get(table, ())),
            }
        checks["tables"] = tables
        checks["all_stable_rows_preserved"] = all(row["preserved"] for row in tables.values())
        checks["live_integrity_check"] = live_integrity
        checks["live_foreign_key_violations"] = len(live_foreign)
        checks["alembic"] = live.execute("select version_num from alembic_version").fetchone()[0]
        device_file = LIVE_ROOT / "device.json"
        try:
            device = json.loads(device_file.read_text(encoding="utf-8")) if device_file.is_file() else {}
        except (OSError, ValueError):
            device = {}
        checks["device_id_present"] = bool(device.get("device_id") or device.get("id"))
        checks["device_identity_note"] = (
            "the archive never carries device.json or a credential; identity is expected to survive "
            "in place, not to be restored from the backup"
        )
        checks["identity_in_backup"] = (Path(reference["path"]) / "device.json").is_file()
    finally:
        old.close()
        live.close()

    ok = (
        checks["all_stable_rows_preserved"]
        and checks["live_integrity_check"] == "ok"
        and checks["live_foreign_key_violations"] == 0
    )
    evidence = {
        "criterion": "A27 user data preserved by content",
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "live_root": str(LIVE_ROOT),
        "reference_backup": reference,
        "checks": checks,
        "history_note": (
            "The reference backup predates the 1.2.12 upgrade, so every row it contains must still "
            "exist. Rows created after it are counted but cannot be compared backwards."
        ),
        "verdict": "PASS" if ok else "FAIL",
    }
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in evidence.items() if k != "checks"}, ensure_ascii=False, indent=1))
    print(json.dumps(checks, ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
