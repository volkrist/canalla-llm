"""Command line entry point.

    python -m stock.cli --db data/stock.json receive SKU-1 10 3.50 2024-01-10
    python -m stock.cli --db data/stock.json issue SKU-1 4
    python -m stock.cli --db data/stock.json report --json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .ledger import Ledger
from .report import build_report
from .store import load, save


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stock")
    parser.add_argument("--db", default="data/stock.json")
    commands = parser.add_subparsers(dest="command", required=True)

    receive = commands.add_parser("receive")
    receive.add_argument("sku")
    receive.add_argument("quantity", type=int)
    receive.add_argument("unit_cost", type=float)
    receive.add_argument("received_at")

    issue = commands.add_parser("issue")
    issue.add_argument("sku")
    issue.add_argument("quantity", type=int)

    report = commands.add_parser("report")
    report.add_argument("--json", action="store_true")
    report.add_argument("--minimums", default="")

    args = parser.parse_args(argv)
    ledger = load(args.db)

    if args.command == "receive":
        ledger.receive(args.sku, args.quantity, args.unit_cost, args.received_at)
        save(ledger, args.db)
        print(f"received {args.quantity} {args.sku}")
        return 0
    if args.command == "issue":
        cost = ledger.issue(args.sku, args.quantity)
        save(ledger, args.db)
        print(f"issued {args.quantity} {args.sku} cost={cost:.2f}")
        return 0

    minimums = {}
    if args.minimums:
        minimums = json.loads(Path(args.minimums).read_text(encoding="utf-8"))
    payload = build_report(ledger, minimums)
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        for row in payload["skus"]:
            print(f"{row['sku']}: on_hand={row['on_hand']} value={row['value']:.2f}")
        for row in payload["reorder"]:
            print(f"REORDER {row['sku']}: {row['on_hand']}/{row['minimum']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
