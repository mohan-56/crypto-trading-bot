import unittest

import pandas as pd

from src.signals import (
    add_indicators,
    entry_series,
    entry_signal,
    exit_levels,
    passes_cost_filter,
    position_size_usdt,
    sweep_reclaim_series,
    to_frame,
    trail_stop,
    volatility_ok,
)


def _row(**kw):
    return {"open": 100.0, "close": 101.0, "rsi": 30.0, "atr": 1.0, "ema": 95.0, **kw}


class EntrySeriesTests(unittest.TestCase):
    def test_entry_when_all_conditions_met(self):
        df = pd.DataFrame([_row()])
        self.assertTrue(entry_series(df, rsi_buy=40).iloc[0])

    def test_no_entry_on_red_candle(self):
        df = pd.DataFrame([_row(open=102.0, close=101.0)])
        self.assertFalse(entry_series(df, rsi_buy=40).iloc[0])

    def test_no_entry_when_rsi_not_oversold(self):
        df = pd.DataFrame([_row(rsi=55.0)])
        self.assertFalse(entry_series(df, rsi_buy=40).iloc[0])

    def test_trend_filter_blocks_below_ema(self):
        df = pd.DataFrame([_row(ema=120.0)])
        self.assertFalse(entry_series(df, rsi_buy=40, trend_filter=True).iloc[0])
        self.assertTrue(entry_series(df, rsi_buy=40, trend_filter=False).iloc[0])

    def test_nan_indicators_never_signal(self):
        df = pd.DataFrame([_row(ema=float("nan")), _row(atr=float("nan"))])
        self.assertFalse(entry_series(df, trend_filter=False).any())


class ExitLevelsTests(unittest.TestCase):
    def test_atr_distance_and_reward_ratio(self):
        sl, tp = exit_levels(100.0, atr=1.0, sl_atr=1.5, rr=2.0)
        self.assertAlmostEqual(sl, 98.5)
        self.assertAlmostEqual(tp, 103.0)

    def test_stop_is_clamped_to_min_and_max_pct(self):
        sl_min, _ = exit_levels(100.0, atr=0.0001)
        self.assertAlmostEqual(sl_min, 100 * (1 - 0.004))
        sl_max, tp_max = exit_levels(100.0, atr=50.0)
        self.assertAlmostEqual(sl_max, 95.0)
        self.assertAlmostEqual(tp_max, 110.0)


class TrailStopTests(unittest.TestCase):
    def test_no_change_before_trigger(self):
        self.assertEqual(trail_stop(100.0, 95.0, high=104.0, risk=5.0), 95.0)

    def test_stop_follows_high_after_trigger(self):
        self.assertEqual(trail_stop(100.0, 95.0, high=108.0, risk=5.0), 103.0)

    def test_never_lowers_stop(self):
        self.assertEqual(trail_stop(100.0, 103.0, high=105.5, risk=5.0), 103.0)

    def test_zero_risk_is_ignored(self):
        self.assertEqual(trail_stop(100.0, 100.0, high=200.0, risk=0.0), 100.0)


class PositionSizeTests(unittest.TestCase):
    def test_loss_at_stop_equals_risk_budget(self):
        spend = position_size_usdt(1000.0, 100.0, 98.0, risk_pct=0.01, max_fraction=0.95)
        self.assertAlmostEqual(spend * 0.02, 10.0)           # 2% stop, 1% of 1000 at risk

    def test_wide_stop_means_smaller_position(self):
        tight = position_size_usdt(1000.0, 100.0, 99.0, 0.01, 0.95)
        wide = position_size_usdt(1000.0, 100.0, 95.0, 0.01, 0.95)
        self.assertGreater(tight, wide)

    def test_capped_by_max_fraction(self):
        self.assertAlmostEqual(position_size_usdt(1000.0, 100.0, 99.9, 0.01, 0.5), 500.0)

    def test_invalid_inputs_give_zero(self):
        self.assertEqual(position_size_usdt(1000.0, 100.0, 101.0, 0.01, 0.95), 0.0)
        self.assertEqual(position_size_usdt(0.0, 100.0, 98.0, 0.01, 0.95), 0.0)


class FilterTests(unittest.TestCase):
    def test_cost_filter_rejects_tiny_targets(self):
        # round trip = 2 * (0.001 + 0.0003) = 0.26%; need >= 3x = 0.78%
        self.assertFalse(passes_cost_filter(100.0, 100.5, 0.001, 0.0003, 3))
        self.assertTrue(passes_cost_filter(100.0, 101.0, 0.001, 0.0003, 3))

    def test_cost_filter_can_be_disabled(self):
        self.assertTrue(passes_cost_filter(100.0, 100.01, 0.001, 0.0003, 0))

    def test_volatility_band(self):
        self.assertFalse(volatility_ok(0.05, 100.0, 0.002, 0.05))      # 0.05% - dead
        self.assertTrue(volatility_ok(1.0, 100.0, 0.002, 0.05))        # 1%
        self.assertFalse(volatility_ok(8.0, 100.0, 0.002, 0.05))       # 8% - chaotic
        self.assertFalse(volatility_ok(float("nan"), 100.0, 0.002, 0.05))


def _sweep_frame(low, close, open_=100.0):
    """25 flat candles with lows at 99, then one test candle."""
    flat = {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "atr": 1.0, "ema": 90.0, "rsi": 50.0}
    rows = [flat] * 25
    rows.append({**flat, "open": open_, "high": 102.0, "low": low, "close": close})
    return pd.DataFrame(rows)


class SweepTests(unittest.TestCase):
    def test_sweep_and_reclaim_signals(self):
        df = _sweep_frame(low=97.0, close=100.5)          # wick under 99, closes back above, green
        self.assertTrue(sweep_reclaim_series(df, 20).iloc[-1])

    def test_no_signal_if_it_closes_below_the_level(self):
        df = _sweep_frame(low=97.0, close=98.0, open_=97.5)
        self.assertFalse(sweep_reclaim_series(df, 20).iloc[-1])

    def test_no_signal_without_a_sweep(self):
        df = _sweep_frame(low=99.5, close=100.5)
        self.assertFalse(sweep_reclaim_series(df, 20).iloc[-1])

    def test_trend_filter(self):
        df = _sweep_frame(low=97.0, close=100.5)
        df["ema"] = 150.0
        self.assertFalse(sweep_reclaim_series(df, 20, trend_filter=True).iloc[-1])
        self.assertTrue(sweep_reclaim_series(df, 20, trend_filter=False).iloc[-1])

    def test_signal_uses_only_past_lows(self):
        df = _sweep_frame(low=97.0, close=100.5)
        self.assertFalse(sweep_reclaim_series(df, 20).iloc[:25].any())

    def test_modes(self):
        df = _sweep_frame(low=97.0, close=100.5)          # sweep fires, rsi=50 so pullback (rsi<40) does not
        self.assertTrue(entry_signal(df, "sweep").iloc[-1])
        self.assertFalse(entry_signal(df, "pullback").iloc[-1])
        self.assertTrue(entry_signal(df, "either").iloc[-1])
        self.assertFalse(entry_signal(df, "both").iloc[-1])

    def test_unknown_mode_raises(self):
        with self.assertRaises(ValueError):
            entry_signal(_sweep_frame(97.0, 100.5), "nonsense")


class FrameTests(unittest.TestCase):
    OHLCV = [[i * 3600000, 1, 2, 0.5, 1.5, 10] for i in range(5)]

    def test_to_frame_drops_forming_candle(self):
        self.assertEqual(len(to_frame(self.OHLCV)), 4)
        self.assertEqual(len(to_frame(self.OHLCV, drop_unfinished=False)), 5)

    def test_indicators_have_expected_columns(self):
        rows = [[i * 3600000, 100 + i, 101 + i, 99 + i, 100.5 + i, 1] for i in range(260)]
        df = add_indicators(to_frame(rows))
        for col in ("ema", "rsi", "bb_upper", "bb_lower", "atr"):
            self.assertIn(col, df.columns)
        self.assertTrue(df["ema"].iloc[-1] > 0)


if __name__ == "__main__":
    unittest.main()
