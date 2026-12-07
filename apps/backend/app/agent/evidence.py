"""Structured evidence: exactly what a tool observed, never what a model claimed.

An evidence record is small, immutable and reproducible: `kind` names the check, `target` names
the object, `expected` and `observed` are the two strings that can be compared by a human, and
`source` names the tool or command that produced it. The ledger deduplicates identical
observations, so a resumed task never inflates its proof by re-running the same check.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

FILE_KINDS = frozenset({"file_exists", "file_sha256", "file_contains"})


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Evidence:
    kind: str
    target: str
    ok: bool
    expected: str = ""
    observed: str = ""
    source: str = ""
    at: str = field(default_factory=utcnow)
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "target": self.target,
            "ok": bool(self.ok),
            "expected": self.expected[:500],
            "observed": self.observed[:500],
            "source": self.source,
            "at": self.at,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Evidence":
        return cls(
            kind=str(payload.get("kind") or ""),
            target=str(payload.get("target") or ""),
            ok=bool(payload.get("ok")),
            expected=str(payload.get("expected") or ""),
            observed=str(payload.get("observed") or ""),
            source=str(payload.get("source") or ""),
            at=str(payload.get("at") or ""),
            detail=dict(payload.get("detail") or {}),
        )

    @property
    def digest(self) -> str:
        material = f"{self.kind}\x00{self.target}\x00{self.expected}\x00{self.observed}"
        return hashlib.sha256(material.encode("utf-8", "replace")).hexdigest()

    @property
    def subject(self) -> str:
        """What requirement this record is about, independent of the label the model chose.

        A repeated check must replace its own earlier failure even when the model spells the
        target differently: the same pytest invocation once had target `-m pytest -q` and later
        an empty label with the same argv, and the stale failure kept the task FAILED after the
        suite passed. Command identity is (cwd, argv); file identity is the normalized path.
        """
        detail = self.detail or {}
        if self.kind == "command":
            argv = list(detail.get("argv") or [])
            cwd = str(detail.get("cwd") or "")
            if argv:
                parts = [str(part) for part in argv]
                # The same test run may be declared with or without the interpreter in argv;
                # that is the same requirement, not two.
                if parts and os.path.basename(parts[0]).lower().startswith("python"):
                    parts = parts[1:]
                joined = " ".join(parts)
                location = os.path.normcase(os.path.abspath(cwd)) if cwd else ""
                return f"{location}|{joined}"
            return self.target
        if self.kind in FILE_KINDS and self.target:
            try:
                return os.path.normcase(os.path.abspath(self.target))
            except (OSError, ValueError):
                return self.target
        return self.target


# Rows that describe the *shape* of a verification attempt, not a requirement to satisfy.
# A malformed check or a check aimed outside the authorized scope is kept in the audit trail, but
# it must not become an immortal failed requirement after the real checks have been re-run.
DIAGNOSTIC_KINDS = frozenset({"CHECK_INVALID", "CHECK_REFUSED"})


class EvidenceLedger:
    """An ordered set of evidence records, deduplicated by (kind, target, observed)."""

    def __init__(self, items: Iterable[Evidence] | None = None):
        self._items: list[Evidence] = []
        # Deduplication is per requirement and only against the record that is *currently newest*.
        #
        # A content digest alone is the wrong key: PASS, then a repaired FAIL, then a PASS with
        # the same expected/observed strings as the first PASS produced a digest that was already
        # in the set, so the third record was dropped and the newest record for the requirement
        # stayed the stale FAIL. Two different commands sharing a label could also collide.
        # Skipping only an immediately repeated identical observation keeps a resumed task from
        # inflating its own proof while preserving the order that `latest()` depends on.
        self._last_digest: dict[tuple[str, str], str] = {}
        for item in items or ():
            self.add(item)

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self):
        return iter(self._items)

    def add(self, item: Evidence) -> Evidence:
        key = (item.kind, item.subject)
        if self._last_digest.get(key) == item.digest:
            # The same observation of the same requirement, immediately repeated: no new
            # information, and nothing that should outrank the record already stored.
            return item
        self._last_digest[key] = item.digest
        self._items.append(item)
        return item

    def record(
        self,
        kind: str,
        target: str,
        ok: bool,
        *,
        expected: str = "",
        observed: str = "",
        source: str = "",
        detail: dict[str, Any] | None = None,
    ) -> Evidence:
        return self.add(
            Evidence(
                kind=kind,
                target=str(target),
                ok=bool(ok),
                expected=str(expected),
                observed=str(observed),
                source=str(source),
                detail=dict(detail or {}),
            )
        )

    def extend(self, items: Iterable[Evidence]) -> None:
        for item in items:
            self.add(item)

    def latest(self) -> list[Evidence]:
        """The newest record per (kind, subject).

        The ledger is a history on purpose, but completion must not be poisoned by an attempt that
        was repaired: a file that was missing and exists now is present. A live build verified its
        app 8/8 after fixing it and was still refused because three earlier checks had failed.
        The subject (not the model's label) is what makes a re-check a replacement.
        """
        newest: dict[tuple[str, str], Evidence] = {}
        for item in self._items:
            newest[(item.kind, item.subject)] = item
        return list(newest.values())

    @property
    def ok(self) -> bool:
        """Every current *requirement* passed; history is not the verdict.

        `latest()` keeps the newest record per (kind, subject), so a repaired check replaces its
        own failure and no unrelated pass can retire another requirement. Diagnostic rows
        (malformed/refused checks, or a requirement with no subject at all) stay in the audit
        trail without becoming requirements.
        """
        latest = [item for item in self.latest() if item.kind not in DIAGNOSTIC_KINDS and item.subject]
        return bool(latest) and all(item.ok for item in latest)

    def by_kind(self, *kinds: str) -> list[Evidence]:
        wanted = set(kinds)
        return [item for item in self._items if item.kind in wanted]

    def failed(self) -> list[Evidence]:
        return [item for item in self._items if not item.ok]

    def summary(self) -> dict[str, Any]:
        kinds: dict[str, dict[str, int]] = {}
        for item in self._items:
            bucket = kinds.setdefault(item.kind, {"ok": 0, "failed": 0})
            bucket["ok" if item.ok else "failed"] += 1
        return {
            "total": len(self._items),
            "ok": sum(1 for item in self._items if item.ok),
            "failed": sum(1 for item in self._items if not item.ok),
            "kinds": kinds,
        }

    def to_list(self) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self._items]

    @classmethod
    def from_list(cls, payload: Iterable[dict[str, Any]] | None) -> "EvidenceLedger":
        return cls(Evidence.from_dict(item) for item in payload or ())

    def to_json(self) -> str:
        return json.dumps(self.to_list(), ensure_ascii=False)


def merge_into_task(row, ledger: EvidenceLedger) -> dict[str, Any]:
    """Persist the ledger on a `LocalTask` without dropping what is already there.

    The task row is the durable store (it already syncs to SQLite), so no new table is needed and
    a restored task keeps the evidence it had. The result is also returned for the caller.
    """
    verification = dict(getattr(row, "verification", None) or {})
    existing = EvidenceLedger.from_list(verification.get("evidence") or [])
    previous_ok = bool(verification.get("evidence_ok"))
    existing.extend(ledger)
    # The verdict is the merged newest record *per requirement*. A green check for one target
    # retires only that target's failure; another mandatory failure stays failed until its own
    # (kind, target) is checked green. Diagnostic rows never become requirements.
    current_ok = existing.ok if len(ledger) else previous_ok
    verification["evidence"] = existing.to_list()
    verification["evidence_summary"] = existing.summary()
    verification["evidence_ok"] = current_ok
    verification["requirements"] = [
        {
            "kind": item.kind,
            "target": item.target,
            "subject": item.subject,
            "ok": item.ok,
            "at": item.at,
        }
        for item in existing.latest()
        if item.kind not in DIAGNOSTIC_KINDS and item.subject
    ]
    row.verification = verification
    return verification
