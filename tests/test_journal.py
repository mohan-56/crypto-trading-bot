import csv
import os
import tempfile
import unittest

from src import journal


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "trades.csv")

    def test_empty_summary(self):
        self.assertEqual(journal.summary(self.path), "No closed trades yet.")

    def test_record_and_summary(self):
        journal.record_trade("BTC/USDT", 1.0, 100.0, 110.0, "take-profit", self.path)
        journal.record_trade("BTC/USDT", 1.0, 100.0, 95.0, "stop-loss", self.path)
        with open(self.path, newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["reason"] for r in rows], ["take-profit", "stop-loss"])
        self.assertGreater(float(rows[0]["pnl"]), 0)
        self.assertLess(float(rows[1]["pnl"]), 0)
        out = journal.summary(self.path)
        self.assertIn("Closed trades: 2", out)
        self.assertIn("wins 1 (50%)", out)

    def test_pnl_is_net_of_fees(self):
        row = journal.record_trade("BTC/USDT", 2.0, 100.0, 100.0, "x", self.path)
        self.assertLess(float(row["pnl"]), 0)
        self.assertGreater(float(row["fees"]), 0)


if __name__ == "__main__":
    unittest.main()
