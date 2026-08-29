import unittest

import numpy as np
import pandas as pd

from src.research.data import FuturesData
from src.research.engine import ExitRule, FuturesConfig, Trade
from src.research.evaluate import (
    Signals,
    compound,
    max_drawdown,
    performance,
    portfolio_curve,
    run_strategy,
    sleeve_curve,
    summarize,
    walk_forward,
)
from src.research.strategies import STRATEGIES, _events, donchian, ema_cross, tsmom, vol_breakout


def frame(close, spread=0.2):
    close = pd.Series(close, dtype=float)
    return pd.DataFrame({
        "timestamp": np.arange(len(close)) * 14_400_000,
        "open": close.shift(1).fillna(close.iloc[0]), "high": close + spread, "low": close - spread,
        "close": close, "volume": 1.0,
    })


def random_market(seed, n=1800):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, n)))
    return FuturesData(frame(close, spread=0.4))


class EventTests(unittest.TestCase):
    def test_events_fire_only_on_the_rising_edge(self):
        cond = pd.Series([False, True, True, True, False, True])
        ev = _events(cond, pd.Series([False] * 6))
        self.assertEqual(ev.tolist(), [0, 1, 0, 0, 0, 1])

    def test_long_and_short_have_opposite_signs(self):
        ev = _events(pd.Series([True, False]), pd.Series([False, True]))
        self.assertEqual(ev.tolist(), [1, -1])


class StrategySignalTests(unittest.TestCase):
    def test_donchian_breaks_up_and_down(self):
        up = frame([100] * 30 + [106])
        self.assertEqual(donchian(up, 20, 3).iloc[-1], 1)
        self.assertEqual(donchian(up, 20, 3).iloc[:-1].abs().sum(), 0)
        down = frame([100] * 30 + [94])
        self.assertEqual(donchian(down, 20, 3).iloc[-1], -1)

    def test_donchian_does_not_use_the_current_bar_in_its_own_channel(self):
        df = frame([100] * 30 + [100.1])                       # only 0.1 above the flat range (+0.2 highs)
        self.assertEqual(donchian(df, 20, 3).iloc[-1], 0)

    def test_ema_cross_long_on_upturn_short_on_downturn(self):
        price = list(np.linspace(120, 80, 120)) + list(np.linspace(80, 130, 120))
        ev = ema_cross(frame(price), 20, 50, 3)
        self.assertTrue((ev.iloc[:120] == -1).any())            # the downtrend produces a short entry
        self.assertTrue((ev.iloc[120:] == 1).any())             # the recovery produces a long entry

    def test_tsmom_flips_with_the_trend(self):
        price = list(np.linspace(100, 150, 80)) + list(np.linspace(150, 90, 80))
        ev = tsmom(frame(price), 42, 3)
        self.assertEqual(ev[ev != 0].tolist()[:1], [1])
        self.assertIn(-1, ev.tolist())

    def test_vol_breakout_needs_a_squeeze_first(self):
        rng = np.random.default_rng(0)
        wild = 100 + np.cumsum(rng.normal(0, 3, 150))
        quiet = np.full(30, wild[-1]) + rng.normal(0, 0.01, 30)
        df = frame(list(wild) + list(quiet) + [wild[-1] + 8])
        self.assertEqual(vol_breakout(df, 0.3, 3).iloc[-1], 1)

    def test_every_strategy_returns_clean_events_for_every_grid_point(self):
        df = random_market(5).df
        for strat in STRATEGIES.values():
            for params in strat.grid:
                ev = strat.entries(df, **params)
                self.assertEqual(len(ev), len(df), strat.name)
                self.assertTrue(set(ev.unique()) <= {-1, 0, 1}, strat.name)
                self.assertIsInstance(strat.rule(params), ExitRule)

    def test_strategies_are_not_peeking_at_the_future(self):
        """Signals on the first 1200 bars must not change when 600 more bars are appended."""
        full = random_market(8).df
        short = full.iloc[:1200].reset_index(drop=True)
        for strat in STRATEGIES.values():
            params = strat.grid[0]
            a = strat.entries(short, **params).to_numpy()
            b = strat.entries(full, **params).to_numpy()[:1200]
            np.testing.assert_array_equal(a, b, err_msg=strat.name)


class StatsTests(unittest.TestCase):
    def trades(self, *rets):
        return [Trade(i, i + 1, 1, 100, 101, r, "target") for i, r in enumerate(rets)]

    def test_compound_and_drawdown(self):
        t = self.trades(0.10, -0.10, 0.05)
        self.assertAlmostEqual(compound(t), 1.1 * 0.9 * 1.05 - 1)
        self.assertAlmostEqual(max_drawdown(t), 0.10)

    def test_summarize_averages_markets(self):
        s = summarize({"A": self.trades(0.10), "B": self.trades(-0.10)})
        self.assertAlmostEqual(s["return_pct"], 0.0)
        self.assertEqual((s["trades"], s["profitable"]), (2.0, 1.0))
        self.assertAlmostEqual(s["win_pct"], 50.0)

    def test_empty_is_safe(self):
        s = summarize({"A": []})
        self.assertEqual((s["trades"], s["return_pct"], s["profit_factor"]), (0.0, 0.0, 0.0))


class WalkForwardTests(unittest.TestCase):
    markets = None

    @classmethod
    def setUpClass(cls):
        cls.markets = {"A": random_market(1), "B": random_market(2)}
        cls.cfg = FuturesConfig()

    def test_windows_layout_and_no_overlap(self):
        wf = walk_forward(STRATEGIES["donchian"], self.markets, self.cfg, 0.5, 0.1, min_trades=0)
        self.assertEqual(len(wf.windows), 5)
        for a, b in zip(wf.windows, wf.windows[1:], strict=False):
            self.assertAlmostEqual(a["test"][1], b["test"][0])
        for trades in wf.oos_trades.values():
            exits = [t.exit_i for t in trades]
            self.assertEqual(exits, sorted(exits))
            lo = int(1800 * 0.5)
            self.assertTrue(all(t.entry_i >= lo for t in trades))      # nothing from the training period

    def test_chosen_params_belong_to_the_grid(self):
        wf = walk_forward(STRATEGIES["tsmom"], self.markets, self.cfg, min_trades=0)
        self.assertTrue(all(w["params"] in STRATEGIES["tsmom"].grid for w in wf.windows))

    def test_oos_trades_match_a_direct_run_of_the_chosen_params(self):
        strat = STRATEGIES["donchian"]
        wf = walk_forward(strat, self.markets, self.cfg, 0.5, 0.1, min_trades=0)
        w = wf.windows[0]
        direct = run_strategy(strat, w["params"], self.markets, w["test"][0], w["test"][1], self.cfg, Signals())
        self.assertAlmostEqual(summarize(direct)["return_pct"], w["test_pct"])

    def test_min_trades_can_exclude_everything(self):
        wf = walk_forward(STRATEGIES["donchian"], self.markets, self.cfg, min_trades=10**6)
        self.assertEqual(wf.windows, [])


class PortfolioTests(unittest.TestCase):
    ts = [i * 86_400_000 for i in range(10)]
    index = pd.date_range("1970-01-01", periods=10, freq="D")

    def test_sleeve_curve_steps_at_exits_and_starts_at_one(self):
        c = sleeve_curve([Trade(0, 3, 1, 1, 1, 0.10, "target")], self.ts, self.index)
        self.assertEqual(c.iloc[0], 1.0)
        self.assertAlmostEqual(c.iloc[3], 1.10)
        self.assertAlmostEqual(c.iloc[-1], 1.10)

    def test_identical_sleeves_equal_one_sleeve(self):
        s = sleeve_curve([Trade(0, 3, 1, 1, 1, 0.10, "target")], self.ts, self.index)
        p = portfolio_curve({"a": s, "b": s})
        self.assertAlmostEqual(p.iloc[-1], s.iloc[-1])

    def test_diversification_reduces_drawdown(self):
        up_then_down = sleeve_curve([Trade(0, 2, 1, 1, 1, 0.2, "x"), Trade(3, 5, 1, 1, 1, -0.2, "x")],
                                    self.ts, self.index)
        down_then_up = sleeve_curve([Trade(0, 2, 1, 1, 1, -0.2, "x"), Trade(3, 5, 1, 1, 1, 0.2, "x")],
                                    self.ts, self.index)
        solo = performance(up_then_down)["max_dd_pct"]
        mixed = performance(portfolio_curve({"a": up_then_down, "b": down_then_up}))["max_dd_pct"]
        self.assertLess(mixed, solo)

    def test_performance_of_a_known_curve(self):
        curve = pd.Series([1.0, 1.2, 0.9, 1.1])
        p = performance(curve)
        self.assertAlmostEqual(p["total_return_pct"], 10.0)
        self.assertAlmostEqual(p["max_dd_pct"], 25.0)


if __name__ == "__main__":
    unittest.main()
