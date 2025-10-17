import unittest

from src.research.engine import ExitRule, FuturesConfig, simulate_futures

# Zero costs so the arithmetic is exact: risk 1% of equity, 3x max leverage.
CLEAN = FuturesConfig(fee=0.0, slippage=0.0, funding_per_8h=0.0, risk_per_trade=0.01, max_leverage=3.0)


def run(bars, side=1, rule=None, cfg=CLEAN, atr=1.0, signals=(0,), sides=None, hi=None):
    """bars: (open, high, low, close). The signal fires on bar 0's close; entry is bar 1's open."""
    o, h, low, c = (list(x) for x in zip(*bars, strict=True))
    a = [atr] * len(bars)
    idx = list(signals)
    return simulate_futures(o, h, low, c, a, idx, sides or [side] * len(idx),
                            rule or ExitRule(sl_atr=2.0, rr=2.0), cfg, hi=hi)


FLAT = (100, 100.2, 99.8, 100)


class LongShortTests(unittest.TestCase):
    def test_long_hits_target_for_two_r(self):
        _, trades = run([FLAT, (100, 105, 99, 104)])
        t, = trades
        self.assertEqual(t.reason, "target")
        self.assertAlmostEqual(t.ret, 0.02)                    # 2R x 1% risk

    def test_long_stop_loses_one_percent(self):
        _, trades = run([FLAT, (100, 101, 97, 98)])
        self.assertEqual(trades[0].reason, "stop")
        self.assertAlmostEqual(trades[0].ret, -0.01)

    def test_short_hits_target(self):
        _, trades = run([FLAT, (100, 101, 95, 96)], side=-1)
        self.assertEqual((trades[0].side, trades[0].reason), (-1, "target"))
        self.assertAlmostEqual(trades[0].ret, 0.02)

    def test_short_stop(self):
        _, trades = run([FLAT, (100, 103, 99, 102)], side=-1)
        self.assertEqual(trades[0].reason, "stop")
        self.assertAlmostEqual(trades[0].ret, -0.01)

    def test_stop_wins_when_both_levels_touch_in_one_bar(self):
        _, trades = run([FLAT, (100, 110, 90, 100)])
        self.assertEqual(trades[0].reason, "stop")

    def test_gap_through_stop_fills_at_the_open_not_the_stop(self):
        _, trades = run([FLAT, (100, 100.5, 99.5, 100), (90, 91, 89, 90)])
        self.assertAlmostEqual(trades[0].ret, -0.05)           # -10 on a 0.005-equity-per-dollar position


class StructureStopTests(unittest.TestCase):
    def run_stop(self, bars, stop, side=1, rr=2.0):
        o, h, low, c = (list(x) for x in zip(*bars, strict=True))
        return simulate_futures(o, h, low, c, [1.0] * len(bars), [0], [side], ExitRule(2.0, rr), CLEAN,
                                entry_stop=[stop])[1]

    def test_long_uses_the_supplied_stop_distance(self):
        t, = self.run_stop([FLAT, (100, 101, 96.5, 97)], stop=97.0)       # 3% stop, not the 2 ATR default
        self.assertEqual(t.reason, "stop")
        self.assertAlmostEqual(t.ret, -0.01)                              # still 1% risk, sized for the 3% stop

    def test_target_is_a_multiple_of_the_structure_stop(self):
        t, = self.run_stop([FLAT, (100, 107, 99, 106.5)], stop=97.0, rr=2.0)   # target at +6
        self.assertEqual(t.reason, "target")
        self.assertAlmostEqual(t.ret, 0.02)

    def test_short_with_a_structure_stop(self):
        t, = self.run_stop([FLAT, (100, 103.5, 99, 103)], stop=103.0, side=-1)
        self.assertEqual(t.reason, "stop")

    def test_stop_on_the_wrong_side_is_skipped(self):
        self.assertEqual(self.run_stop([FLAT, (100, 105, 99, 104)], stop=101.0), [])

    def test_nan_stop_falls_back_to_atr(self):
        t, = self.run_stop([FLAT, (100, 105, 99, 104)], stop=float("nan"))
        self.assertAlmostEqual(t.ret, 0.02)


class SizingAndLeverageTests(unittest.TestCase):
    def test_leverage_cap_limits_the_loss(self):
        cfg = FuturesConfig(fee=0, slippage=0, funding_per_8h=0, risk_per_trade=0.05, max_leverage=3.0)
        _, trades = run([FLAT, (100, 100.2, 99.0, 99.3)], rule=ExitRule(sl_atr=0.1, rr=None), cfg=cfg)
        self.assertAlmostEqual(trades[0].ret, -0.015)          # 3x notional x 0.5% minimum stop

    def test_skips_trades_whose_stop_is_too_close_to_liquidation(self):
        cfg = FuturesConfig(fee=0, slippage=0, funding_per_8h=0, max_leverage=10.0)
        _, trades = run([FLAT, (100, 105, 90, 95)], atr=2.5, rule=ExitRule(sl_atr=2.0, rr=2.0), cfg=cfg)
        self.assertEqual(trades, [])                           # 5% stop vs ~4.75% allowed at 10x

    def test_liquidation_loses_the_margin(self):
        cfg = FuturesConfig(fee=0, slippage=0, funding_per_8h=0, risk_per_trade=0.01, max_leverage=10.0)
        _, trades = run([FLAT, (100, 100.5, 99.5, 100), (85, 86, 84, 85)],
                        rule=ExitRule(sl_atr=1.0, rr=None), atr=4.0, cfg=cfg)
        self.assertEqual(trades[0].reason, "liquidated")
        self.assertAlmostEqual(trades[0].ret, -0.025)          # notional 0.25 x equity, margin = notional / 10

    def test_nan_atr_is_skipped(self):
        _, trades = run([FLAT, (100, 105, 99, 104)], atr=float("nan"))
        self.assertEqual(trades, [])


class CostTests(unittest.TestCase):
    def test_fees_and_funding_reduce_the_result(self):
        cfg = FuturesConfig(fee=0.001, slippage=0.0, funding_per_8h=0.0008, risk_per_trade=0.01,
                            max_leverage=3.0, bar_hours=8.0)
        _, trades = run([FLAT, (100, 105, 99, 104)], cfg=cfg)
        expected = 0.02 - 0.001 * 0.005 * (100 + 104) - 0.5 * 0.0008
        self.assertAlmostEqual(trades[0].ret, expected)

    def test_slippage_is_paid_on_both_sides(self):
        cfg = FuturesConfig(fee=0, slippage=0.001, funding_per_8h=0, risk_per_trade=0.01, max_leverage=3.0)
        _, trades = run([FLAT, (100, 105, 99, 104)], cfg=cfg)
        self.assertGreater(trades[0].entry, 100)               # buys above the open
        self.assertLess(trades[0].exit, 104)                   # sells below the target
        self.assertLess(trades[0].ret, 0.02)


class ExitRuleTests(unittest.TestCase):
    def test_trailing_stop_ratchets_up(self):
        bars = [FLAT, (100, 106, 99.5, 105), (105, 106, 103.5, 104)]
        _, trades = run(bars, rule=ExitRule(sl_atr=2.0, trail=True))
        self.assertEqual(trades[0].reason, "trail")
        self.assertAlmostEqual(trades[0].ret, 0.02)            # exits at 104: +4 on a 0.005 position

    def test_time_stop(self):
        bars = [FLAT, (100, 100.5, 99.5, 100.4), (100.4, 100.6, 99.9, 100.2), (100.2, 100.3, 100, 100.1)]
        _, trades = run(bars, rule=ExitRule(sl_atr=2.0, rr=None, max_hold=2))
        self.assertEqual((trades[0].reason, trades[0].exit_i), ("time", 2))

    def test_one_position_at_a_time(self):
        bars = [FLAT, (100, 100.5, 99.5, 100), (100, 100.5, 99.5, 100), (100, 105, 99, 104)]
        _, trades = run(bars, signals=(0, 1), sides=[1, 1])
        self.assertEqual(len(trades), 1)                       # the second signal arrives while in a trade

    def test_trade_open_at_window_end_is_not_counted(self):
        eq, trades = run([FLAT, (100, 100.5, 99.5, 100), (100, 100.5, 99.5, 100)])
        self.assertEqual(trades, [])
        self.assertEqual(eq, CLEAN.start_equity)

    def test_equity_compounds_across_trades(self):
        bars = [FLAT, (100, 105, 99, 104), FLAT, (100, 105, 99, 104)]
        eq, trades = run(bars, signals=(0, 2), sides=[1, 1])
        self.assertEqual(len(trades), 2)
        self.assertAlmostEqual(eq, CLEAN.start_equity * 1.02 * 1.02)

    def test_window_start_is_respected(self):
        o, h, low, c = (list(x) for x in zip(*[FLAT, (100, 105, 99, 104)], strict=True))
        eq, trades = simulate_futures(o, h, low, c, [1.0, 1.0], [0], [1], ExitRule(2.0, 2.0), CLEAN, lo=2)
        self.assertEqual(trades, [])


if __name__ == "__main__":
    unittest.main()
