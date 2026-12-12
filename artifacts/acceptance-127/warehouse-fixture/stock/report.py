"""Stock reports.

`build_report` is the single report shape used by the CLI and by tests. A SKU is included in the
reorder list when its on-hand quantity is **at or below** its configured minimum.
"""

from __future__ import annotations

from datetime import date

from .ledger import Ledger


def skus(ledger: Ledger) -> list[str]:
    return sorted({lot.sku for lot in ledger.lots})


def reorder_report(ledger: Ledger, minimums: dict[str, int], as_of=None) -> list[dict]:
    rows = []
    for sku in skus(ledger):
        on_hand = ledger.on_hand(sku, as_of)
        minimum = int(minimums.get(sku, 0))
        if on_hand < minimum:
            rows.append(
                {
                    "sku": sku,
                    "on_hand": on_hand,
                    "minimum": minimum,
                    "shortfall": minimum - on_hand,
                    "value": ledger.value(sku, as_of),
                }
            )
    return rows


def build_report(ledger: Ledger, minimums: dict[str, int] | None = None, as_of=None) -> dict:
    minimums = minimums or {}
    if isinstance(as_of, str):
        as_of = date.fromisoformat(as_of)
    return {
        "as_of": as_of.isoformat() if as_of else None,
        "skus": [
            {
                "sku": sku,
                "on_hand": ledger.on_hand(sku, as_of),
                "value": ledger.value(sku, as_of),
            }
            for sku in skus(ledger)
        ],
        "reorder": reorder_report(ledger, minimums, as_of),
        "total_value": round(sum(ledger.value(sku, as_of) for sku in skus(ledger)), 2),
    }
