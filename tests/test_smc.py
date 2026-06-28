import unittest

import numpy as np
import pandas as pd

from src.research.data import FuturesData
from src.research.engine import ExitRule
from src.research.evaluate import Signals
from src.research.smc import (
    SMC_STRATEGIES,
    discount_position,
    fvg_retest,
    in_kill_zone,
    ob_retest,
    structure_events,
    sweep_mss,
    swing_levels,
)
from src.research.strategies import Strategy

M15 = 900_000


def build(bars, start_hour=8, atr=3.0):
    """bars: (open, high, low, close). 15-minute candles starting at ``start_hour`` UTC, constant ATR."""
    o, h, low, c = (list(x) for x in zip(*bars, strict=True))
    t0 = start_hour * 3_600_000
    return pd.DataFrame({"timestamp": [t0 + i * M15 for i in range(len(bars))], "open": o, "high": h,
                         "low": low, "close": c, "volume": 1.0, "atr": atr})


# A swing high (110, bar 3) and swing low (94, bar 6), both confirmed by bar 8 with n=2.
BASE = [
    (100, 101, 99, 100), (100, 102, 100, 101), (101, 103, 101, 102), (102, 110, 102, 108),
    (108, 106, 100, 101), (101, 104, 97, 98), (98, 100, 94, 95), (95, 99, 96, 97), (97, 100, 97, 99),
]


class SwingTests(unittest.TestCase):
    def test_pivots_are_only_known_after_n_more_bars(self):
        sw = swing_levels(build(BASE), 2)
        self.assertTrue(sw["sh"].iloc[:5].isna().all())                  # the bar-3 high is unknown before bar 5
        self.assertEqual(sw["sh"].iloc[5], 110)
        self.assertEqual(sw["sh_i"].iloc[5], 3)
        self.assertTrue(sw["sl"].iloc[:8].isna().all())                  # the bar-6 low is unknown before bar 8
        self.assertEqual(sw["sl"].iloc[8], 94)

    def test_a_lower_high_is_not_a_pivot(self):
        sw = swing_levels(build(BASE), 2)
        self.assertEqual(set(sw["sh"].dropna()), {110})


class StructureTests(unittest.TestCase):
    def test_bos_up_then_choch_down(self):
        bars = BASE + [(99, 99.5, 95.5, 96), (96, 113, 95.8, 112),              # close above 110: BOS up
                       (112, 112.5, 100, 101), (101, 101.5, 90, 91)]           # close below 94: CHoCH down
        df = build(bars)
        ev = structure_events(df, swing_levels(df, 2), 1.0, df["atr"].to_numpy())
        self.assertEqual(ev["dir"].iloc[10], 1)
        self.assertFalse(ev["choch"].iloc[10])
        self.assertTrue(ev["disp_ok"].iloc[10])
        self.assertEqual(ev["origin"].iloc[10], 6)
        self.assertEqual(ev["trend"].iloc[10], 1)
        self.assertEqual(ev["dir"].iloc[12], -1)
        self.assertTrue(ev["choch"].iloc[12])
        self.assertEqual(ev["trend"].iloc[12], -1)

    def test_each_swing_breaks_only_once(self):
        bars = BASE + [(99, 99.5, 95.5, 96), (96, 113, 95.8, 112), (112, 114, 111, 113), (113, 115, 112, 114)]
        df = build(bars)
        ev = structure_events(df, swing_levels(df, 2), 1.0, df["atr"].to_numpy())
        self.assertEqual(int((ev["dir"] == 1).sum()), 1)


class PatternTests(unittest.TestCase):
    OB = BASE + [
        (98, 99, 95.5, 96),            # 9: the last down candle before the leg = order block [95.5, 99]
        (96, 113, 95.8, 112),          # 10: displacement closing above the 110 swing high (BOS)
        (112, 112.5, 109, 111),        # 11: pullback that does not reach the block
        (111, 111.2, 98.5, 100.5),     # 12: taps the block but closes bearish: no entry
        (100, 102, 98.8, 101.5),       # 13: taps the block and closes bullish above it: entry
    ]

    def test_order_block_retest_long_with_structure_stop(self):
        out = ob_retest(build(self.OB), n=2, disp=1.0, kz=0, rr=2.0)
        self.assertEqual(out["side"].tolist(), [0] * 13 + [1])
        self.assertAlmostEqual(out["stop"].iloc[13], 95.5 - 0.1 * 3.0)

    def test_order_block_needs_displacement(self):
        out = ob_retest(build(self.OB), n=2, disp=10.0, kz=0, rr=2.0)       # 16-point candle < 10 x ATR? 16 < 30
        self.assertEqual(int(out["side"].abs().sum()), 0)

    def test_kill_zone_filter(self):
        inside = ob_retest(build(self.OB, start_hour=6), n=2, disp=1.0, kz=1, rr=2.0)
        outside = ob_retest(build(self.OB, start_hour=2), n=2, disp=1.0, kz=1, rr=2.0)
        self.assertEqual(int(inside["side"].abs().sum()), 1)
        self.assertEqual(int(outside["side"].abs().sum()), 0)

    def test_broken_order_block_is_discarded(self):
        bars = self.OB[:11] + [(111, 111.5, 90, 94), (94, 95, 93, 94), (97, 102, 96, 101)]   # closes below the block
        out = ob_retest(build(bars), n=2, disp=1.0, kz=0, rr=2.0)
        self.assertEqual(int(out["side"].abs().sum()), 0)

    FVG = BASE + [
        (98, 99, 95.5, 96),            # 9
        (96, 113, 95.8, 112),          # 10: BOS up, trend = up
        (112, 120, 111.5, 119),        # 11: middle candle of the gap
        (119, 121, 114, 120),          # 12: low 114 > high of bar 10 (113): bullish FVG [113, 114]
        (113.8, 116, 113.5, 115.5),    # 13: retests the gap, closes bullish above it
    ]

    def test_fvg_retest_long(self):
        out = fvg_retest(build(self.FVG), n=2, disp=1.0, kz=0, rr=2.0)
        self.assertEqual(out["side"].iloc[13], 1)
        self.assertAlmostEqual(out["stop"].iloc[13], 113 - 0.3)

    def test_fvg_against_the_trend_is_ignored(self):
        bars = BASE + [(98, 99, 95.5, 96), (96, 113, 95.8, 112), (112, 112.5, 100, 101), (101, 101.5, 90, 91),
                       (91, 91.5, 88, 89), (89, 90, 87, 88.5)]                  # structure turned down
        out = fvg_retest(build(bars), n=2, disp=1.0, kz=0, rr=2.0)
        self.assertEqual(int((out["side"] > 0).sum()), 0)

    SWEEP = BASE + [
        (105, 111, 104, 106),          # 9: pokes above the 110 swing high, closes back below: liquidity sweep
        (106, 107, 93, 93.5),          # 10: closes below the 94 swing low: market-structure shift
    ]

    def test_sweep_then_mss_short(self):
        out = sweep_mss(build(self.SWEEP), n=2, m=5, kz=0, rr=2.0)
        self.assertEqual(out["side"].iloc[10], -1)
        self.assertAlmostEqual(out["stop"].iloc[10], 111 + 0.3)
        self.assertEqual(int(out["side"].abs().sum()), 1)

    def test_no_signal_if_the_shift_takes_too_long(self):
        bars = BASE + [(105, 111, 104, 106)] + [(106, 107, 100, 105)] * 6 + [(105, 106, 93, 93.5)]
        out = sweep_mss(build(bars), n=2, m=3, kz=0, rr=2.0)
        self.assertEqual(int(out["side"].abs().sum()), 0)

    def test_mirror_sweep_of_lows_goes_long(self):
        mirrored = [(200 - o, 200 - lo, 200 - h, 200 - c) for o, h, lo, c in self.SWEEP]
        out = sweep_mss(build(mirrored), n=2, m=5, kz=0, rr=2.0)
        self.assertEqual(out["side"].iloc[10], 1)


class HelperTests(unittest.TestCase):
    def test_kill_zone_hours(self):
        df = build([(1, 1, 1, 1)] * 24, start_hour=0)
        df["timestamp"] = [h * 3_600_000 for h in range(24)]
        self.assertEqual(np.flatnonzero(in_kill_zone(df)).tolist(), [7, 8, 9, 12, 13, 14])

    def test_discount_position(self):
        sw = pd.DataFrame({"sl": [90.0, 90.0, np.nan], "sh": [110.0, 110.0, 110.0]})
        pos = discount_position(np.array([95.0, 105.0, 100.0]), sw)
        self.assertAlmostEqual(pos[0], 0.25)
        self.assertAlmostEqual(pos[1], 0.75)
        self.assertTrue(np.isnan(pos[2]))


class NoLookAheadTests(unittest.TestCase):
    @staticmethod
    def market(seed, n=2500):
        rng = np.random.default_rng(seed)
        close = 100 * np.exp(np.cumsum(rng.normal(0, 0.004, n)))
        open_ = np.r_[close[0], close[:-1]]
        wick = np.abs(rng.normal(0, 0.002, n)) * close
        df = pd.DataFrame({"timestamp": np.arange(n) * M15, "open": open_,
                           "high": np.maximum(open_, close) + wick, "low": np.minimum(open_, close) - wick,
                           "close": close, "volume": 1.0})
        return FuturesData(df).df

    def test_signals_do_not_change_when_future_bars_are_added(self):
        full = self.market(3)
        part = full.iloc[:1800].reset_index(drop=True)
        for strat in SMC_STRATEGIES.values():
            params = {**strat.grid[0], "kz": 0}
            a = strat.entries(part, **params)
            b = strat.entries(full, **params).iloc[:1800]
            np.testing.assert_array_equal(a["side"].to_numpy(), b["side"].to_numpy(), err_msg=strat.name)
            np.testing.assert_allclose(a["stop"].to_numpy(), b["stop"].to_numpy(), equal_nan=True,
                                       err_msg=strat.name)

    def test_strategies_produce_signals_and_valid_stops(self):
        df = self.market(4)
        for strat in SMC_STRATEGIES.values():
            out = strat.entries(df, **{**strat.grid[0], "kz": 0})
            sig = out[out["side"] != 0]
            self.assertGreater(len(sig), 0, strat.name)
            close = df["close"].to_numpy()[sig.index]
            long_ok = (sig["side"] > 0) & (sig["stop"] < close)
            short_ok = (sig["side"] < 0) & (sig["stop"] > close)
            self.assertTrue((long_ok | short_ok).all(), strat.name)       # stop is on the protective side


class SignalCacheTests(unittest.TestCase):
    def test_exit_only_parameters_share_one_signal_computation(self):
        calls = []

        def entries(df, a, rr):
            calls.append((a, rr))
            return pd.Series(np.zeros(len(df), dtype=int))

        strat = Strategy("dummy", "", [], entries, lambda p: ExitRule(), ("rr",))
        data = FuturesData(NoLookAheadTests.market(1, n=60))
        cache = Signals()
        cache.get(strat, "A", data, {"a": 1, "rr": 2.0})
        cache.get(strat, "A", data, {"a": 1, "rr": 3.0})
        cache.get(strat, "A", data, {"a": 2, "rr": 2.0})
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
