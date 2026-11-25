"""Count real file changes a *process* tool made inside the task workspace.

`write_file` reports the digest of the file it wrote, so the task ledger counts it directly. A
process tool (`run_python`, `run_process`, `run_powershell`) can create, modify or delete anything
inside the workspace and used to leave `files_changed` at zero — the work was real, the number was
not. This module answers the same question the ledger asks, but by observing the workspace instead
of trusting the model's own report.

Rules kept deliberately narrow:

* only the root the caller passes in (the task workspace), never a user directory;
* symlinks are never followed, so a link inside the workspace cannot widen the scan;
* caches and build outputs are not user results (`__pycache__`, `.pytest_cache`, `node_modules`, …);
* reading a file is not a change, and an unchanged file is not counted twice — a file rewritten
  with identical bytes is not a change either, which is why small files carry a digest;
* a scan that hits its bound returns ``None`` — "unknown", never a made-up number.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass

# Directories whose contents are never a user's result. `.git` is excluded for cost, and because a
# commit is its own reported operation.
SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".nox",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "dist",
        "build",
        ".next",
        ".turbo",
        ".cache",
    }
)
MAX_FILES = 4000
# Source-sized files carry a digest so "same size, new timestamp" can be judged by content. Larger
# files fall back to size + timestamp: hashing a whole tree on every tool call would cost more than
# the number is worth.
DIGEST_LIMIT = 65_536


@dataclass(frozen=True)
class Entry:
    size: int
    mtime_ns: int
    digest: str | None = None


def _digest(path: str) -> str | None:
    try:
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return None


def snapshot(root: str | None) -> dict[str, Entry] | None:
    """One bounded walk of ``root``; ``None`` means the tree cannot be judged cheaply."""
    if not root:
        return None
    base = os.path.abspath(root)
    if not os.path.isdir(base):
        return None
    found: dict[str, Entry] = {}
    stack = [base]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for item in entries:
                    try:
                        if item.is_dir(follow_symlinks=False):
                            if item.name in SKIP_DIRS:
                                continue
                            stack.append(item.path)
                            continue
                        if not item.is_file(follow_symlinks=False):
                            continue  # a symlink or a device: never followed, never counted
                        stat = item.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    digest = _digest(item.path) if stat.st_size <= DIGEST_LIMIT else None
                    found[os.path.relpath(item.path, base)] = Entry(stat.st_size, stat.st_mtime_ns, digest)
                    if len(found) > MAX_FILES:
                        return None
        except OSError:
            continue
    return found


def changed_paths(before: dict[str, Entry] | None, after: dict[str, Entry] | None) -> list[str]:
    """Created + deleted + modified paths. A rename therefore reads as two paths."""
    if before is None or after is None:
        return []
    created = after.keys() - before.keys()
    deleted = before.keys() - after.keys()
    modified: list[str] = []
    for path in before.keys() & after.keys():
        old, new = before[path], after[path]
        if old.size != new.size:
            modified.append(path)
            continue
        if old.digest is not None and new.digest is not None:
            if old.digest != new.digest:
                modified.append(path)
            continue
        if old.mtime_ns != new.mtime_ns:
            modified.append(path)
    return sorted(set(created) | set(deleted) | set(modified))


def changed_count(before: dict[str, Entry] | None, after: dict[str, Entry] | None) -> int:
    return len(changed_paths(before, after))
