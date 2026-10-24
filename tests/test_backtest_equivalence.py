"""The fast engine must give exactly the same trades as the original slow loop."""
import itertools
import os
import unittest

import numpy as np
import pandas as pd

from src.backtester import PreparedData, simulate
from src.signals import add_indicators, to_frame
from tests.reference_backtest import reference_simulate

DATA_FILE = "data_BTCUSDT_1h.csv"


def random_walk_frame(seed, n=1500):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.006, n)))
    open_ = np.r_[close[0], close[:-1]] * (1 + rng.normal(0, 0.001, n))
    spread = np.abs(rng.normal(0, 0.004, n)) * close
    rows = [[i * 3_600_000, o, max(o, c) + s, min(o, c) - s, c, 1.0]
            for i, (o, c, s) in enumerate(zip(open_, close, spread, strict=True))]
    return add_indicators(to_frame(rows, drop_unfinished=False))


class EquivalenceTests(unittest.TestCase):
    def assert_same(self, df, **kw):
        fast_eq, fast_trades = simulate(PreparedData(df), **kw)
        ref_eq, ref_trades = reference_simulate(df, **kw)
        self.assertEqual(len(fast_trades), len(ref_trades), kw)
        np.testing.assert_allclose(fast_trades, ref_trades, rtol=1e-12, atol=1e-12)
        self.assertAlmostEqual(fast_eq, ref_eq, places=9)

    def test_random_markets_across_parameters(self):
        for seed in (1, 2):
            df = random_walk_frame(seed)
            for mode, rsi, sl, rr, trend in itertools.product(
                    ("pullback", "sweep", "either"), (30, 50), (1.5, 2.5), (2.0,), (True, False)):
                self.assert_same(df, rsi_buy=rsi, sl_atr=sl, rr=rr, trend=trend, mode=mode)

    def test_windows_and_filter_toggle(self):
        df = random_walk_frame(7)
        for lo, hi in ((1, None), (400, 900), (900, None), (5, 50)):
            for filters in (True, False):
                self.assert_same(df, rsi_buy=50, sl_atr=1.5, rr=2.0, lo=lo, hi=hi, filters=filters)

    @unittest.skipUnless(os.path.exists(DATA_FILE), "cached BTC history not present")
    def test_real_btc_history_sample(self):
        """A representative slice of the grid on ~9 months of real data (the reference loop is slow)."""
        df = add_indicators(to_frame(pd.read_csv(DATA_FILE).values.tolist(), drop_unfinished=False))
        cases = [("pullback", 50, 2.5, 3.0, True), ("pullback", 30, 1.5, 2.0, False),
                 ("sweep", 40, 1.5, 1.5, True), ("either", 40, 2.5, 2.0, True)]
        for mode, rsi, sl, rr, trend in cases:
            self.assert_same(df, rsi_buy=rsi, sl_atr=sl, rr=rr, trend=trend, mode=mode)
        self.assert_same(df, rsi_buy=50, sl_atr=2.5, rr=3.0, lo=int(len(df) * 0.7), hi=len(df))


if __name__ == "__main__":
    unittest.main()
