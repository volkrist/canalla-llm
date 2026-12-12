"""Domain objects for stock control.

A lot is one receipt of one SKU: how many units arrived, what they cost, and when. The ledger
never merges lots, because FIFO valuation and per-lot reporting both need the original receipt.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass
class Lot:
    sku: str
    quantity: int
    unit_cost: float
    received_at: date
    lot_id: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.received_at, str):
            self.received_at = date.fromisoformat(self.received_at)
        self.quantity = int(self.quantity)
        self.unit_cost = float(self.unit_cost)

    def value(self) -> float:
        return round(self.quantity * self.unit_cost, 2)

    def as_dict(self) -> dict:
        return {
            "sku": self.sku,
            "quantity": self.quantity,
            "unit_cost": self.unit_cost,
            "received_at": self.received_at.isoformat(),
            "lot_id": self.lot_id,
        }
