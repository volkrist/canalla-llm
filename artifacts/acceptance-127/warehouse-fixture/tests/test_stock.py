from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path

from stock.ledger import Ledger
from stock.report import build_report
from stock.store import load, save


class LedgerTests(unittest.TestCase):
    def test_receive_and_issue_single_lot(self):
        ledger = Ledger()
        ledger.receive("SKU-1", 10, 3.5, date(2024, 1, 10))
        self.assertEqual(ledger.on_hand("SKU-1"), 10)
        self.assertEqual(ledger.issue("SKU-1", 4), 14.0)
        self.assertEqual(ledger.on_hand("SKU-1"), 6)

    def test_fifo_issue_across_lots(self):
        ledger = Ledger()
        ledger.receive("SKU-1", 5, 10.0, date(2024, 1, 10))
        ledger.receive("SKU-1", 10, 12.0, date(2024, 2, 10))

        cost = ledger.issue("SKU-1", 8)

        self.assertEqual(cost, 86.0)  # 5 * 10 + 3 * 12
        self.assertEqual(ledger.on_hand("SKU-1"), 7)
        self.assertEqual(ledger.value("SKU-1"), 84.0)  # 7 * 12


class StoreTests(unittest.TestCase):
    def test_store_round_trip(self):
        ledger = Ledger()
        ledger.receive("SKU-1", 5, 10.0, date(2024, 1, 10))
        ledger.receive("SKU-2", 2, 7.5, date(2024, 1, 11))

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "stock.json"
            save(ledger, path)
            restored = load(path)

        self.assertEqual(restored.on_hand("SKU-1"), 5)
        self.assertEqual(restored.on_hand("SKU-2"), 2)
        self.assertEqual(restored.value("SKU-1"), 50.0)
        self.assertEqual(len(restored.lots), 2)


class AsOfTests(unittest.TestCase):
    def test_receipt_on_as_of_date_is_included(self):
        ledger = Ledger()
        ledger.receive("SKU-1", 5, 10.0, date(2024, 1, 10))
        ledger.receive("SKU-1", 7, 10.0, date(2024, 2, 10))

        self.assertEqual(ledger.on_hand("SKU-1", "2024-01-10"), 5)
        self.assertEqual(ledger.value("SKU-1", "2024-01-10"), 50.0)
        self.assertEqual(ledger.on_hand("SKU-1", "2024-02-09"), 5)
        self.assertEqual(ledger.on_hand("SKU-1", "2024-02-10"), 12)


class ReportTests(unittest.TestCase):
    def test_reorder_includes_sku_at_minimum(self):
        ledger = Ledger()
        ledger.receive("SKU-1", 5, 1.0, date(2024, 1, 10))
        ledger.receive("SKU-2", 6, 1.0, date(2024, 1, 10))

        report = build_report(ledger, {"SKU-1": 5, "SKU-2": 5})

        self.assertEqual([row["sku"] for row in report["reorder"]], ["SKU-1"])

    def test_report_total_value(self):
        ledger = Ledger()
        ledger.receive("SKU-1", 5, 10.0, date(2024, 1, 10))
        ledger.receive("SKU-1", 10, 12.0, date(2024, 2, 10))

        self.assertEqual(build_report(ledger)["total_value"], 170.0)


if __name__ == "__main__":
    unittest.main()
