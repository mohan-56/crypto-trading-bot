import os
import tempfile
import time
import unittest
from unittest import mock

from config import config as C
from src import strategy as strategy_mod
from src.exchange import Fill
from src.risk import utc_week
from src.strategy import TradingStrategy


class FakeExchange:
    base, quote = "BTC", "USDT"

    def __init__(self, usdt=100.0, base_qty=0.0, price=100.0):
        self.usdt, self.base_qty, self._price = usdt, base_qty, price
        self.buys, self.sells = [], []
        self.candle_calls = 0

    def price(self):
        return self._price

    def balances(self):
        return self.usdt, self.base_qty

    def candles(self):
        self.candle_calls += 1
        return [[i * 3600000, 100, 101, 99, 100.5, 1] for i in range(300)]

    def buy(self, usdt, price):
        qty = usdt / price
        self.usdt -= usdt
        self.base_qty += qty
        self.buys.append(usdt)
        return Fill(qty, price)

    def sell(self, qty, price):
        qty = min(qty, self.base_qty)
        self.base_qty -= qty
        self.usdt += qty * price
        self.sells.append(qty)
        return Fill(qty, price)


class StrategyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        p = mock.patch.object(C, "STATE_FILE", os.path.join(tmp, "state.json"))
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(C, "TRADES_FILE", os.path.join(tmp, "trades.csv"))
        p2.start()
        self.addCleanup(p2.stop)
        self.msgs = []

    def make(self, ex, state=None):
        return TradingStrategy(ex, mock.Mock(fear_greed=lambda: 50), state or {}, notify=self.msgs.append)

    def open_position(self, ex, qty=1.0, sl=95.0, tp=110.0):
        ex.base_qty = qty
        return {"position": {"qty": qty, "entry": 100.0, "sl": sl, "tp": tp, "ts": time.time()}}

    def test_stop_loss_closes_position(self):
        ex = FakeExchange(usdt=0, price=94.0)
        s = self.make(ex, self.open_position(ex))
        s.step()
        self.assertIsNone(s.state["position"])
        self.assertEqual(len(ex.sells), 1)

    def test_take_profit_closes_position(self):
        ex = FakeExchange(usdt=0, price=111.0)
        s = self.make(ex, self.open_position(ex))
        s.step()
        self.assertIsNone(s.state["position"])

    def test_trailing_stop_locks_in_profit_when_enabled(self):
        ex = FakeExchange(usdt=0, price=108.0)
        s = self.make(ex, self.open_position(ex, sl=95.0, tp=200.0))
        with mock.patch.object(C, "TRAILING_STOP", True):
            s.step()
            self.assertAlmostEqual(s.state["position"]["sl"], 103.0)
            ex._price = 102.0                          # pulls back through the raised stop
            s.step()
        self.assertIsNone(s.state["position"])

    def test_trailing_stop_off_by_default(self):
        ex = FakeExchange(usdt=0, price=108.0)
        s = self.make(ex, self.open_position(ex, sl=95.0, tp=200.0))
        s.step()
        self.assertEqual(s.state["position"]["sl"], 95.0)

    def test_has_position_drives_the_faster_poll(self):
        ex = FakeExchange(usdt=0, price=100.0)
        self.assertFalse(self.make(FakeExchange()).has_position())
        self.assertTrue(self.make(ex, self.open_position(ex)).has_position())

    def test_position_held_between_levels(self):
        ex = FakeExchange(usdt=0, price=100.0)
        s = self.make(ex, self.open_position(ex))
        self.assertEqual(s.step(), "in position")
        self.assertIsNotNone(s.state["position"])

    def test_kill_switch_closes_and_halts(self):
        ex = FakeExchange(usdt=0, price=C.MAX_TOTAL_LOSS_USDT_FLOOR - 1)
        s = self.make(ex, self.open_position(ex, qty=1.0, sl=0.0, tp=1e9))
        self.assertEqual(s.step(), "halted")
        self.assertTrue(s.state["halted"])
        self.assertIsNone(s.state["position"])

    def test_daily_loss_limit_blocks_entries(self):
        ex = FakeExchange(usdt=50.0)
        s = self.make(ex, {"day": time.strftime("%Y-%m-%d", time.gmtime()), "day_start_equity": 100.0})
        self.assertEqual(s.step(), "daily loss limit")
        self.assertEqual(ex.buys, [])

    def test_weekly_loss_limit_blocks_entries(self):
        ex = FakeExchange(usdt=70.0)
        s = self.make(ex)
        s.state["week"], s.state["week_start_equity"] = utc_week(), 100.0     # week started at 100 equity
        s.state["day"] = time.strftime("%Y-%m-%d", time.gmtime())
        s.state["day_start_equity"] = 70.0            # today's own limit is fine
        self.assertEqual(s.step(), "weekly loss limit")
        self.assertEqual(ex.buys, [])

    def test_loss_streak_triggers_pause(self):
        ex = FakeExchange(usdt=100.0)
        s = self.make(ex)
        with mock.patch.object(C, "MAX_CONSEC_LOSSES", 3):
            for _ in range(3):
                s.risk.record_outcome(-1.0)
        self.assertGreater(s.state["pause_until"], time.time())
        self.assertEqual(s.state["loss_streak"], 0)
        s.state["day"] = time.strftime("%Y-%m-%d", time.gmtime())
        s.state["day_start_equity"] = 100.0
        self.assertEqual(s.step(), "paused after losses")

    def test_win_resets_loss_streak(self):
        s = self.make(FakeExchange())
        with mock.patch.object(C, "MAX_CONSEC_LOSSES", 3):
            s.risk.record_outcome(-1.0)
            s.risk.record_outcome(-1.0)
            s.risk.record_outcome(2.0)
            s.risk.record_outcome(-1.0)
        self.assertEqual(s.state["pause_until"], 0)
        self.assertEqual(s.state["loss_streak"], 1)

    def test_closing_a_losing_trade_updates_streak(self):
        ex = FakeExchange(usdt=0, price=94.0)
        s = self.make(ex, self.open_position(ex))
        s.step()
        self.assertEqual(s.state["loss_streak"], 1)

    def test_halted_bot_does_not_enter(self):
        ex = FakeExchange()
        s = self.make(ex, {"halted": True})
        self.assertEqual(s.step(), "halted")
        self.assertEqual(ex.buys, [])

    def test_signal_opens_position_with_sane_levels(self):
        ex = FakeExchange(usdt=100.0)
        s = self.make(ex)
        with mock.patch.object(strategy_mod, "entry_signal",
                               lambda df, *a, **k: df["close"].notna()):
            self.assertEqual(s.step(), "bought")
        pos = s.state["position"]
        self.assertLess(pos["sl"], pos["entry"])
        self.assertGreater(pos["tp"], pos["entry"])
        self.assertLessEqual(ex.buys[0], 100.0 * C.ORDER_FRACTION)
        loss_at_stop = ex.buys[0] * (pos["entry"] - pos["sl"]) / pos["entry"]
        self.assertAlmostEqual(loss_at_stop, 100.0 * C.RISK_PER_TRADE, delta=0.2)   # ~1% of equity at risk

    def test_risk_sizing_can_be_disabled(self):
        ex = FakeExchange(usdt=100.0)
        s = self.make(ex)
        with mock.patch.object(C, "RISK_PER_TRADE", 0), mock.patch.object(
                strategy_mod, "entry_signal", lambda df, *a, **k: df["close"].notna()):
            s.step()
        self.assertAlmostEqual(ex.buys[0], 100.0 * C.ORDER_FRACTION)

    def test_extreme_greed_vetoes_entry(self):
        ex = FakeExchange(usdt=100.0)
        s = TradingStrategy(ex, mock.Mock(fear_greed=lambda: 99), {}, notify=self.msgs.append)
        with mock.patch.object(strategy_mod, "entry_signal",
                               lambda df, *a, **k: df["close"].notna()):
            self.assertEqual(s.step(), "skipped (greed)")
        self.assertEqual(ex.buys, [])

    def test_volatility_filter_blocks_entry(self):
        ex = FakeExchange(usdt=100.0)
        s = self.make(ex)
        with mock.patch.object(C, "MAX_ATR_PCT", 0.001), mock.patch.object(
                strategy_mod, "entry_signal", lambda df, *a, **k: df["close"].notna()):
            self.assertEqual(s.step(), "skipped (volatility)")
        self.assertEqual(ex.buys, [])

    def test_cost_filter_blocks_entry(self):
        ex = FakeExchange(usdt=100.0)
        s = self.make(ex)
        with mock.patch.object(C, "MIN_EDGE_COST_MULT", 1000), mock.patch.object(
                strategy_mod, "entry_signal", lambda df, *a, **k: df["close"].notna()):
            self.assertEqual(s.step(), "skipped (costs)")
        self.assertEqual(ex.buys, [])

    def test_same_candle_is_evaluated_once(self):
        ex = FakeExchange(usdt=100.0)
        s = self.make(ex)
        with mock.patch.object(strategy_mod, "entry_signal",
                               lambda df, *a, **k: df["close"] < 0):
            self.assertEqual(s.step(), "no signal")
            self.assertEqual(s.step(), "waiting for next candle")
        self.assertEqual(ex.candle_calls, 1)          # no re-download within the same hour


if __name__ == "__main__":
    unittest.main()
