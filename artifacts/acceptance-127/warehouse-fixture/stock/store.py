"""JSON persistence for the ledger.

The on-disk schema is versioned; the current version stores one entry per lot so FIFO order and
per-lot reporting survive a round trip.
"""

from __future__ import annotations

import json
from pathlib import Path

from .ledger import Ledger
from .models import Lot

SCHEMA = 2


def save(ledger: Ledger, path: str | Path) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema": SCHEMA, "lots": [lot.as_dict() for lot in ledger.lots]}
    target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def load(path: str | Path) -> Ledger:
    source = Path(path)
    if not source.is_file():
        return Ledger()
    payload = json.loads(source.read_text(encoding="utf-8"))
    lots = [Lot(**item) for item in payload.get("items", [])]
    return Ledger(lots)
