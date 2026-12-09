"""The install comparison must fail on a real loss and not on documented housekeeping.

An upgrade once reported `PRESERVATION FAIL` for two things that are not data loss: two pairing
tickets that had reached their TTL, and the oldest manual backup, which the product's own bounded
retention removed when the pre-upgrade backup became the eleventh manual one. Silencing the check
would hide a real loss, so the rules are pinned here: only the oldest excess of a kind may disappear,
never the newest backup, and user rows never disappear at all.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts" / "installed-data-preservation.py"

_spec = importlib.util.spec_from_file_location("installed_data_preservation", SCRIPT)
preservation = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = preservation
_spec.loader.exec_module(preservation)


def _snapshot(counts: dict | None = None, backups: list[str] | None = None) -> dict:
    return {
        "counts": counts or {},
        "device_id": "device-1",
        "settings_keys": ["a"],
        "backup_ids": backups or [],
    }


def _ids(kind: str, count: int, prefix: int = 0) -> list[str]:
    return [f"2026120{index + prefix}T000000Z-{kind}" for index in range(count)]


def test_user_rows_never_disappear():
    ok, lines = preservation.compare(
        _snapshot({"chats": 56, "messages": 135}), _snapshot({"chats": 55, "messages": 135})
    )
    assert ok is False
    assert any("FAIL chats" in line for line in lines)


def test_expired_pairing_rows_are_not_data_loss():
    ok, lines = preservation.compare(
        _snapshot({"presence_tickets": 5}), _snapshot({"presence_tickets": 3})
    )
    assert ok is True
    assert any(line.startswith("EPHEMERAL presence_tickets") for line in lines)


def test_a_manual_backup_pruned_to_its_bound_is_explained():
    before = _ids("manual", 10, prefix=0)
    after = before[1:] + ["20261210T000000Z-manual"]
    ok, lines = preservation.compare(
        _snapshot({"chats": 1}, before), _snapshot({"chats": 1}, after)
    )
    assert ok is True, lines
    assert any("PRUNED-BY-RETENTION 20261200T000000Z-manual" in line for line in lines)


def test_an_unrelated_backup_disappearing_is_a_failure():
    before = _ids("manual", 3)
    after = [before[0], before[2]]
    ok, lines = preservation.compare(
        _snapshot({"chats": 1}, before), _snapshot({"chats": 1}, after)
    )
    assert ok is False
    assert any("FAIL backups lost unexpectedly" in line for line in lines)


def test_the_newest_backup_is_never_explained_away():
    before = _ids("manual", 12)
    after = before[:-1]  # the newest vanished, an older one survived
    ok, lines = preservation.compare(
        _snapshot({"chats": 1}, before), _snapshot({"chats": 1}, after)
    )
    assert ok is False
    assert any("unexpectedly" in line for line in lines)


def test_device_identity_is_part_of_preservation():
    right = _snapshot({"chats": 1})
    changed = _snapshot({"chats": 1})
    changed["device_id"] = "device-2"
    ok, lines = preservation.compare(right, changed)
    assert ok is False
    assert any("FAIL device_id" in line for line in lines)
