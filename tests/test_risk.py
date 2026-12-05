import time
import unittest
from unittest import mock

from config import config as C
from src.risk import RiskGuard, utc_day, utc_week


def guard(**state):
    msgs = []
    return RiskGuard(dict(state), notify=msgs.append), msgs


class KillSwitchTests(unittest.TestCase):
    def test_triggers_once_at_the_floor(self):
        g, msgs = guard()
        self.assertFalse(g.kill_switch_due(C.MAX_TOTAL_LOSS_USDT_FLOOR + 1))
        self.assertTrue(g.kill_switch_due(C.MAX_TOTAL_LOSS_USDT_FLOOR))
        g.halt(C.MAX_TOTAL_LOSS_USDT_FLOOR)
        self.assertTrue(g.halted)
        self.assertFalse(g.kill_switch_due(0.0))          # already halted: do not fire again
        self.assertIn("KILL SWITCH", msgs[0])


class EntryBlockTests(unittest.TestCase):
    def test_open_when_nothing_is_wrong(self):
        g, _ = guard()
        self.assertIsNone(g.entry_block(100.0))

    def test_halted_blocks_first(self):
        g, _ = guard(halted=True)
        self.assertEqual(g.entry_block(100.0), "halted")

    def test_daily_limit(self):
        g, _ = guard(day=utc_day(), day_start_equity=100.0)
        self.assertEqual(g.entry_block(100.0 * (1 - C.DAILY_LOSS_PCT) - 0.01), "daily loss limit")

    def test_weekly_limit(self):
        g, _ = guard(day=utc_day(), day_start_equity=1.0, week=utc_week(), week_start_equity=100.0)
        self.assertEqual(g.entry_block(100.0 * (1 - C.WEEKLY_LOSS_PCT) - 0.01), "weekly loss limit")

    def test_new_day_resets_the_baseline(self):
        g, _ = guard(day="1999-01-01", day_start_equity=1000.0)
        self.assertIsNone(g.entry_block(100.0))             # yesterday's 1000 baseline no longer applies
        self.assertEqual(g.state["day"], utc_day())
        self.assertEqual(g.state["day_start_equity"], 100.0)

    def test_pause_blocks_until_it_expires(self):
        g, _ = guard(pause_until=time.time() + 3600)
        self.assertEqual(g.entry_block(100.0), "paused after losses")
        g.state["pause_until"] = time.time() - 1
        self.assertIsNone(g.entry_block(100.0))


class LossStreakTests(unittest.TestCase):
    def test_pause_after_max_losses_then_counter_resets(self):
        g, msgs = guard()
        with mock.patch.object(C, "MAX_CONSEC_LOSSES", 3), mock.patch.object(C, "PAUSE_HOURS", 2):
            for _ in range(3):
                g.record_outcome(-1.0)
        self.assertAlmostEqual(g.state["pause_until"], time.time() + 2 * 3600, delta=5)
        self.assertEqual(g.state["loss_streak"], 0)
        self.assertIn("3 losses in a row", msgs[-1])

    def test_win_resets_streak(self):
        g, _ = guard()
        with mock.patch.object(C, "MAX_CONSEC_LOSSES", 3):
            g.record_outcome(-1.0)
            g.record_outcome(-1.0)
            g.record_outcome(0.5)
            g.record_outcome(-1.0)
        self.assertEqual(g.state["loss_streak"], 1)
        self.assertEqual(g.state["pause_until"], 0)

    def test_feature_can_be_disabled(self):
        g, _ = guard()
        with mock.patch.object(C, "MAX_CONSEC_LOSSES", 0):
            for _ in range(10):
                g.record_outcome(-1.0)
        self.assertEqual(g.state["pause_until"], 0)


if __name__ == "__main__":
    unittest.main()
