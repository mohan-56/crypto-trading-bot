import unittest

import pandas as pd

import backtest
from backtest import simulate, stats


def frame(candles):
    """candles: (open, high, low, close); indicators are preset so signals are explicit."""
    df = pd.DataFrame(candles, columns=["open", "high", "low", "close"])
    df["atr"], df["ema"], df["rsi"] = 1.0, 50.0, 20.0     # rsi<40 and close>ema -> signal when green
    return df


GREEN = (100, 101, 99.5, 100.5)


class SimulateTests(unittest.TestCase):
    def test_stop_hit_on_entry_candle(self):
        # signal on candle 0; candle 1 opens ~100 then crashes through the stop
        eq, trades = simulate(frame([GREEN, (100, 100.2, 90, 91)]), 40, 1.5, 2.0)
        self.assertEqual(len(trades), 1)
        self.assertLess(eq, 15.0)

    def test_take_profit_on_entry_candle(self):
        eq, trades = simulate(frame([GREEN, (100, 110, 99.9, 109)]), 40, 1.5, 2.0)
        self.assertEqual(len(trades), 1)
        self.assertGreater(eq, 15.0)

    def test_sl_wins_when_both_levels_hit(self):
        eq, _ = simulate(frame([GREEN, (100, 120, 80, 100)]), 40, 1.5, 2.0)
        self.assertLess(eq, 15.0)

    def test_no_signal_no_trades(self):
        df = frame([GREEN, GREEN, GREEN])
        df["rsi"] = 80.0
        self.assertEqual(simulate(df, 40, 1.5, 2.0), (15.0, []))

    def test_window_limits_trades(self):
        df = frame([GREEN, (100, 110, 99.9, 109)])
        self.assertEqual(simulate(df, 40, 1.5, 2.0, lo=2)[1], [])


class FilterIntegrationTests(unittest.TestCase):
    def test_filters_can_skip_trades(self):
        df = frame([GREEN, (100, 115, 99.9, 114)])
        df["atr"] = 20.0                                  # 20% of price: far outside the volatility band
        self.assertEqual(simulate(df, 40, 1.5, 2.0, filters=True)[1], [])
        self.assertEqual(len(simulate(df, 40, 1.5, 2.0, filters=False)[1]), 1)


class StatsTests(unittest.TestCase):
    def test_stats(self):
        s = stats([20.0, 10.0, 15.0], start=10.0)       # +10, -10, +5
        self.assertAlmostEqual(s["return_pct"], 50.0)
        self.assertEqual(s["trades"], 3)
        self.assertAlmostEqual(s["win_pct"], 200 / 3)
        self.assertAlmostEqual(s["profit_factor"], 1.5)
        self.assertAlmostEqual(s["max_dd_pct"], 50.0)

    def test_no_trades(self):
        s = stats([], start=15.0)
        self.assertEqual((s["trades"], s["return_pct"], s["max_dd_pct"]), (0, 0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
