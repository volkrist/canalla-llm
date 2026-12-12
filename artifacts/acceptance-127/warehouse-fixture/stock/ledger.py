"""FIFO lot ledger.

Rules (also stated in README.md):
* an issue always consumes the oldest receipt first;
* `as_of` is inclusive: a receipt dated on that day is part of the stock at the end of the day;
* zero-quantity lots stay in the ledger as history but never affect on-hand or FIFO order.
"""

from __future__ import annotations

from datetime import date

from .models import Lot


class Ledger:
    def __init__(self, lots: list[Lot] | None = None) -> None:
        self.lots: list[Lot] = list(lots or [])

    def receive(
        self,
        sku: str,
        quantity: int,
        unit_cost: float,
        received_at: date | str,
        lot_id: str = "",
    ) -> Lot:
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        lot = Lot(
            sku=sku,
            quantity=quantity,
            unit_cost=unit_cost,
            received_at=received_at,
            lot_id=lot_id or f"{sku}-{len([item for item in self.lots if item.sku == sku]) + 1}",
        )
        self.lots.append(lot)
        return lot

    def lots_for(self, sku: str) -> list[Lot]:
        return sorted(
            (lot for lot in self.lots if lot.sku == sku),
            key=lambda lot: (lot.received_at, lot.lot_id),
        )

    def issue(self, sku: str, quantity: int) -> float:
        """Consume `quantity` units FIFO and return the cost of the units actually issued."""
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        remaining = quantity
        cost = 0.0
        for lot in self.lots_for(sku):
            if remaining <= 0:
                break
            if lot.quantity <= 0:
                continue
            take = min(lot.quantity, quantity)
            lot.quantity -= take
            cost += take * lot.unit_cost
            remaining -= take
        return round(cost, 2)

    def on_hand(self, sku: str, as_of: date | str | None = None) -> int:
        if isinstance(as_of, str):
            as_of = date.fromisoformat(as_of)
        total = 0
        for lot in self.lots_for(sku):
            if as_of is not None and lot.received_at >= as_of:
                continue
            total += max(0, lot.quantity)
        return total

    def value(self, sku: str, as_of: date | str | None = None) -> float:
        if isinstance(as_of, str):
            as_of = date.fromisoformat(as_of)
        total = 0.0
        for lot in self.lots_for(sku):
            if as_of is not None and lot.received_at >= as_of:
                continue
            total += max(0, lot.quantity) * lot.unit_cost
        return round(total, 2)
