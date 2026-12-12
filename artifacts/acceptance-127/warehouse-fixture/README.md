# Warehouse ledger

A small stock-control package. Receipts create lots; issues consume them FIFO; a report shows
on-hand quantity, value and what to reorder.

## Rules

* **FIFO**: an issue always consumes the oldest receipt first, and the cost returned is the cost
  of the units actually issued.
* **As-of is inclusive**: a receipt dated on the as-of day is part of the stock at the end of that
  day. `on_hand(sku, "2024-01-10")` includes a receipt dated `2024-01-10`.
* **Reorder at or below the minimum**: a SKU whose on-hand quantity equals its minimum must appear
  in the reorder list (a shortfall of zero is still a reorder point).
* **Zero-quantity lots** stay in the ledger as history but do not affect on-hand quantity.
* The JSON store keeps one entry per lot and must survive a save/load round trip unchanged.

## Commands

```bash
python -m stock.cli --db data/stock.json receive SKU-1 10 3.50 2024-01-10
python -m stock.cli --db data/stock.json issue SKU-1 4
python -m stock.cli --db data/stock.json report --json
python -m unittest discover -v
```

## Reporting requirements

`report` must support an `--as-of YYYY-MM-DD` option and pass that date through to the report.
The JSON report must include, for every SKU, a `lots` list with the remaining quantity, unit cost,
value and receipt date of each non-empty lot at that date. Totals and the reorder list must be
computed for the same date. Text output stays a human summary.
