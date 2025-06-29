import json
import os
import tempfile
import unittest

from src.position import Position
from src.state import StateStore, load_state


class PositionTests(unittest.TestCase):
    def test_round_trip(self):
        pos = Position(qty=1.5, entry=100.0, sl=95.0, tp=110.0, ts=123.0, high=104.0)
        self.assertEqual(Position.from_dict(pos.to_dict()), pos)

    def test_risk_defaults_to_stop_distance(self):
        self.assertEqual(Position(qty=1, entry=100.0, sl=95.0, tp=110.0).risk, 5.0)

    def test_old_state_files_still_load(self):
        old = {"qty": 1.0, "entry": 100.0, "sl": 95.0, "tp": 110.0, "ts": 1.0, "legacy_field": "x"}
        pos = Position.from_dict(old)
        self.assertEqual((pos.risk, pos.high), (5.0, None))

    def test_high_is_omitted_until_set(self):
        self.assertNotIn("high", Position(qty=1, entry=100.0, sl=95.0, tp=110.0).to_dict())

    def test_levels(self):
        pos = Position(qty=1, entry=100.0, sl=95.0, tp=110.0)
        self.assertTrue(pos.stop_hit(95.0))
        self.assertFalse(pos.stop_hit(95.01))
        self.assertTrue(pos.target_hit(110.0))
        self.assertFalse(pos.target_hit(109.99))


class StateStoreTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "state.json")

    def test_missing_file_gives_empty_state(self):
        self.assertEqual(load_state(self.path), {})

    def test_save_and_load(self):
        StateStore(self.path).save({"halted": True, "position": None})
        self.assertEqual(load_state(self.path), {"halted": True, "position": None})

    def test_unchanged_state_is_not_rewritten(self):
        store, state = StateStore(self.path), {"a": 1}
        self.assertTrue(store.save(state))
        mtime = os.path.getmtime(self.path)
        self.assertFalse(store.save(state))
        self.assertEqual(os.path.getmtime(self.path), mtime)
        state["a"] = 2
        self.assertTrue(store.save(state))
        with open(self.path) as f:
            self.assertEqual(json.load(f), {"a": 2})

    def test_no_temp_file_left_behind(self):
        StateStore(self.path).save({"a": 1})
        self.assertFalse(os.path.exists(self.path + ".tmp"))


if __name__ == "__main__":
    unittest.main()
