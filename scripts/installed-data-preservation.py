"""Installed Canalla acceptance: a non-secret data inventory, a product backup, and a comparison.

The 1.2.0 release replaces an already-installed 1.2.0, so the question this answers is narrow and
factual: *what exactly was in the operator's data root before the install, and is every bit of it
still there afterwards?* "The app opened" proves nothing about preservation, and a table-by-table
count is the cheapest honest answer.

It never prints a secret. Counts, ids, table and setting *names*, file names and sizes only — no
values from a settings row, no credential, no token, no API key. Settings are reported as the set of
keys, because a key appearing or disappearing is the signal; its value is the operator's business.

Subcommands:

    inventory --data-root <dir>            # non-secret facts, as JSON on stdout
    backup --data-root <dir> --label <s>   # the product's own BackupService, created then verified
    compare --before <a.json> --after <b.json>

The backup runs the *product's* code path (`app.backup.archive.BackupService`), not a copy of it, so
"there is a verified backup" means the same thing here as it does in Settings.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# Tables whose rows are secrets or identity material: their existence is reported, their contents
# never are. Counting them is still meaningful — a restore that lost every credential would show it.
SENSITIVE_HINTS = ("secret", "token", "credential", "password", "key")

COUNTED_TABLES = (
    "users",
    "chats",
    "messages",
    "projects",
    "memories",
    "documents",
    "paired_devices",
    "compute_preferences",
    "tool_runs",
    "backup_events",
    "tasks",
)

# Rows the product keeps for a fixed lifetime, not for the user. A launch mints and expires pairing
# tickets, and a logout removes an auth session; a smaller count after an upgrade is expected and
# is not the loss of a document, a chat or a memory.
EPHEMERAL_TABLES = {"presence_tickets", "presence_sessions", "auth_sessions"}

# The product's own bounded retention (`app/backup/archive.py`). The comparison re-derives which
# backup a correct prune may remove, so a real loss still fails while a documented prune does not.
KEEP_AUTOMATIC = 3
KEEP_MANUAL = 10
AUTOMATIC_KINDS = ("pre_upgrade", "pre_restore")


def backup_kind(backup_id: str) -> str:
    """The kind is the id suffix the product writes (`<stamp>-<kind>`)."""
    return backup_id.rsplit("-", 1)[-1] if "-" in backup_id else backup_id


def retention_explains(before_ids: set[str], after_ids: set[str], removed: set[str]) -> set[str]:
    """The removed ids a correct prune is allowed to delete, and nothing else.

    Mirrors the product rule: each kind keeps its bound, the oldest excess goes, and the newest
    backup overall is never deleted. The union of before and after is the set the prune saw when a
    new backup was created, so the re-derivation is exact even though `before` was already at the
    bound. Returns the subset of ``removed`` that this explains.
    """
    if not removed:
        return set()
    union = set(before_ids) | set(after_ids)
    newest = max(union) if union else ""
    explained: set[str] = set()
    kinds = {backup_kind(item) for item in union}
    for kind in kinds:
        keep = KEEP_AUTOMATIC if kind in AUTOMATIC_KINDS else KEEP_MANUAL
        items = sorted(item for item in union if backup_kind(item) == kind)
        excess = len(items) - keep
        if excess <= 0:
            continue
        for item in items[:excess]:
            if item == newest:
                continue
            explained.add(item)
    return removed & explained


def open_db(data_root: Path) -> sqlite3.Connection:
    """The product database, read-only. Never creates a file, never takes a write lock."""
    db = data_root / "data" / "alex.db"
    if not db.is_file():
        raise SystemExit(f"no product database at {db}")
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def tables(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [row[0] for row in rows]


def count(connection: sqlite3.Connection, table: str) -> int | None:
    try:
        return int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
    except sqlite3.Error:
        return None


# Timestamps the product refreshes on ordinary use. Including them would make every canonical
# digest differ after a launch, which hides the content change the digest exists to detect.
VOLATILE_COLUMNS = {"updated_at", "last_seen"}

# Columns that are deliberately excluded even though they are content, because they are volatile
# counters or identity material. The rest of each row is hashed.
CONTENT_COLUMN_OVERRIDES = {
    "users": ["id", "email"],
    "paired_devices": ["id", "display_name", "platform", "created_at"],
    "local_tasks": [
        "id",
        "original_user_request",
        "title",
        "facts",
        "checkpoint",
        "success_criteria",
        "verification",
        "artifacts",
        "permissions",
        "scope",
        "normalized_goal",
    ],
}


def _content_columns(connection: sqlite3.Connection, table: str) -> list[str]:
    info = connection.execute(f'PRAGMA table_info("{table}")').fetchall()
    columns = [row[1] for row in info]
    if table in CONTENT_COLUMN_OVERRIDES:
        return [name for name in CONTENT_COLUMN_OVERRIDES[table] if name in columns]
    return [
        name
        for name in columns
        if name not in VOLATILE_COLUMNS
        and not any(hint in name.lower() for hint in SENSITIVE_HINTS)
    ]


def content_digests(connection: sqlite3.Connection) -> dict[str, dict[str, str]]:
    """A canonical digest for every non-secret user row, keyed by primary key.

    Row counts alone cannot see a database whose messages were all replaced with the same number
    of different rows. The digest covers the content of each row, and the comparison requires every
    row that existed before to still exist with the same content.
    """
    out: dict[str, dict[str, str]] = {}
    for table in tables(connection):
        if table in EPHEMERAL_TABLES:
            continue
        columns = _content_columns(connection, table)
        if not columns:
            continue
        info = connection.execute(f'PRAGMA table_info("{table}")').fetchall()
        primary = [row[1] for row in info if row[5]]
        key = primary[0] if len(primary) == 1 else None
        selected = list(columns)
        if key and key not in selected:
            selected.insert(0, key)
        try:
            rows = connection.execute(
                f'SELECT {", ".join(chr(34) + name + chr(34) for name in selected)} FROM "{table}" ORDER BY 1'
            ).fetchall()
        except sqlite3.Error:
            continue
        digests: dict[str, str] = {}
        for index, row in enumerate(rows):
            payload = json.dumps(dict(zip(selected, row)), sort_keys=True, ensure_ascii=False, default=str)
            digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            if key:
                identifier = str(row[selected.index(key)])
            else:
                identifier = f"row:{index}"
            digests[identifier] = digest
        out[table] = digests
    return out


def sqlite_health(connection: sqlite3.Connection) -> dict:
    try:
        integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
    except sqlite3.Error:
        integrity = "unavailable"
    try:
        violations = len(connection.execute("PRAGMA foreign_key_check").fetchall())
    except sqlite3.Error:
        violations = -1
    try:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        alembic = str(version[0]) if version else None
    except sqlite3.Error:
        alembic = None
    return {
        "sqlite_integrity": integrity,
        "foreign_key_violations": violations,
        "alembic_version": alembic,
    }


def settings_digest(data_root: Path) -> str | None:
    path = data_root / "data" / "settings.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "unreadable"
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def inventory(data_root: Path) -> dict:
    connection = open_db(data_root)
    try:
        names = tables(connection)
        counts = {name: count(connection, name) for name in names}
        facts: dict = {
            "data_root": str(data_root),
            "tables": len(names),
            "counts": counts,
            "content_digests": content_digests(connection),
            **sqlite_health(connection),
            "settings_digest": settings_digest(data_root),
        }

        # The identity the device keeps. Not a secret: it is the id the operator's own device shows,
        # and it is exactly what must *not* change across an install. The Desktop writes it at the
        # root of its data dir (`host.rs`: `data_dir().join("device.json")`), not under `runtime/`.
        device = data_root / "device.json"
        facts["device_json"] = device.is_file()
        if device.is_file():
            try:
                payload = json.loads(device.read_text(encoding="utf-8"))
                facts["device_id"] = payload.get("device_id") or payload.get("id")
                facts["device_name"] = payload.get("display_name")
            except (OSError, ValueError):
                facts["device_id"] = "unreadable"

        # Enrollment and installation identity: presence only.
        for name in ("install.id", "session.id", "jwt.secret"):
            facts[f"runtime_{name}"] = (data_root / "runtime" / name).is_file()

        settings = data_root / "data" / "settings.json"
        if settings.is_file():
            try:
                payload = json.loads(settings.read_text(encoding="utf-8"))
                facts["settings_keys"] = (
                    sorted(payload) if isinstance(payload, dict) else []
                )
            except (OSError, ValueError):
                facts["settings_keys"] = "unreadable"

        baseline = data_root / "runtime" / "tor.json"
        facts["tor_proof"] = baseline.is_file()

        backups = data_root / "backups"
        if backups.is_dir():
            ids = sorted(entry.name for entry in backups.iterdir() if entry.is_dir())
            facts["backup_ids"] = ids
            facts["backup_count"] = len(ids)

        for hint in SENSITIVE_HINTS:
            hits = [name for name in names if hint in name.lower()]
            if hits:
                facts.setdefault("sensitive_tables", []).extend(
                    f"{name}={counts.get(name)}" for name in hits
                )
        return facts
    finally:
        connection.close()


def create_backup(data_root: Path, label: str) -> dict:
    """Create and verify a backup through the product's own service."""
    os.environ["ALEX_LLM_DATA_DIR"] = str(data_root)
    sys.path.insert(0, str(REPO / "apps" / "backend"))
    from app.backup.archive import BackupService, verify_backup

    service = BackupService(data_root)
    # The synchronous entry point is the one a caller who owns the process uses (CLI, startup,
    # restore). Calling it here means this script exercises the shipped path, not a parallel copy.
    created = service.create_now(label=label)
    verified = verify_backup(service.resolve(created["id"]))
    return {"created": created, "verified": verified}


def compare(before: dict, after: dict) -> tuple[bool, list[str]]:
    lines: list[str] = []
    ok = True

    for key in sorted(set(before.get("counts", {})) | set(after.get("counts", {}))):
        was = before.get("counts", {}).get(key)
        now = after.get("counts", {}).get(key)
        if was != now:
            lost = now is None or (was is not None and now < was)
            if key in EPHEMERAL_TABLES and lost:
                lines.append(f"EPHEMERAL {key}: {was} -> {now} (time-limited rows, not user data)")
                continue
            # Growth is a real possibility (a launch records presence, a backup records an event);
            # loss is not. Report both, only fail on loss.
            lines.append(f"{'FAIL' if lost else 'GROW'} {key}: {was} -> {now}")
            ok = ok and not lost
        else:
            lines.append(f"PASS {key}: {now}")

    if before.get("device_id") != after.get("device_id"):
        ok = False
        lines.append(
            f"FAIL device_id: {before.get('device_id')} -> {after.get('device_id')}"
        )
    else:
        lines.append(f"PASS device_id: {after.get('device_id')}")

    was_keys = set(before.get("settings_keys") or [])
    now_keys = set(after.get("settings_keys") or [])
    if was_keys - now_keys:
        ok = False
        lines.append(f"FAIL settings keys lost: {sorted(was_keys - now_keys)}")
    else:
        added = sorted(now_keys - was_keys)
        lines.append(f"PASS settings keys kept{f' (+{added})' if added else ''}")

    if before.get("settings_digest") and after.get("settings_digest"):
        if before["settings_digest"] != after["settings_digest"]:
            ok = False
            lines.append("FAIL settings content changed")
        else:
            lines.append("PASS settings content unchanged")

    if after.get("sqlite_integrity") not in (None, "ok"):
        ok = False
        lines.append(f"FAIL sqlite integrity: {after.get('sqlite_integrity')}")
    elif after.get("sqlite_integrity") == "ok":
        lines.append("PASS sqlite integrity: ok")
    if after.get("foreign_key_violations") not in (None, 0):
        ok = False
        lines.append(f"FAIL foreign key violations: {after.get('foreign_key_violations')}")
    elif after.get("foreign_key_violations") == 0:
        lines.append("PASS foreign keys: 0 violations")
    if before.get("alembic_version") and after.get("alembic_version"):
        if before["alembic_version"] != after["alembic_version"]:
            ok = False
            lines.append(
                f"FAIL alembic version changed: {before['alembic_version']} -> {after['alembic_version']}"
            )
        else:
            lines.append(f"PASS alembic version: {after['alembic_version']}")

    for table, rows in (before.get("content_digests") or {}).items():
        if table in EPHEMERAL_TABLES:
            continue
        now_rows = (after.get("content_digests") or {}).get(table) or {}
        missing = sorted(set(rows) - set(now_rows))
        changed = sorted(key for key, digest in rows.items() if key in now_rows and now_rows[key] != digest)
        if missing:
            ok = False
            lines.append(f"FAIL {table} content lost: {missing[:5]}{'…' if len(missing) > 5 else ''}")
        if changed:
            ok = False
            lines.append(
                f"FAIL {table} content changed: {changed[:5]}{'…' if len(changed) > 5 else ''}"
            )
        if not missing and not changed:
            lines.append(f"PASS {table} content: {len(rows)} rows unchanged")

    was_backups = set(before.get("backup_ids") or [])
    now_backups = set(after.get("backup_ids") or [])
    removed = was_backups - now_backups
    if removed:
        pruned = retention_explains(was_backups, now_backups, removed)
        unexplained = removed - pruned
        for item in sorted(pruned):
            lines.append(f"PRUNED-BY-RETENTION {item} (kind={backup_kind(item)} bound kept)")
        if unexplained:
            ok = False
            lines.append(f"FAIL backups lost unexpectedly: {sorted(unexplained)}")
        else:
            lines.append(f"PASS backups: {len(now_backups)} present, removals explained by retention")
    else:
        lines.append(f"PASS backups kept ({len(now_backups)} present)")

    return ok, lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)

    inv = sub.add_parser("inventory")
    inv.add_argument("--data-root", required=True, type=Path)
    inv.add_argument("--out", type=Path, default=None)

    bak = sub.add_parser("backup")
    bak.add_argument("--data-root", required=True, type=Path)
    bak.add_argument("--label", required=True)

    cmp_ = sub.add_parser("compare")
    cmp_.add_argument("--before", required=True, type=Path)
    cmp_.add_argument("--after", required=True, type=Path)

    args = parser.parse_args(argv)

    if args.action == "inventory":
        facts = inventory(args.data_root)
        text = json.dumps(facts, indent=2, ensure_ascii=False, sort_keys=True)
        if args.out:
            args.out.write_text(text + "\n", encoding="utf-8")
            print(f"wrote {args.out}")
        print(text)
        return 0

    if args.action == "backup":
        result = create_backup(args.data_root, args.label)
        created = result["created"]
        # The size and the id are safe; a backup never carries a secret (see AGENTS.md).
        print(f"backup_id={created.get('id')}")
        print(f"backup_bytes={created.get('bytes')}")
        print(f"backup_files={created.get('files')}")
        print(f"backup_label={created.get('label')}")
        print(f"verified={result['verified'].get('verified')}")
        if not result["verified"].get("verified"):
            print(f"verify_detail={result['verified']}")
            return 4
        return 0

    before = json.loads(args.before.read_text(encoding="utf-8"))
    after = json.loads(args.after.read_text(encoding="utf-8"))
    ok, lines = compare(before, after)
    for line in lines:
        print(line)
    print("PRESERVATION", "PASS" if ok else "FAIL")
    return 0 if ok else 5


if __name__ == "__main__":
    raise SystemExit(main())
