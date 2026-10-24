import os
import unittest
from unittest import mock

from config import config as C
from src import safety


class LiveGateTests(unittest.TestCase):
    def test_paper_mode_needs_no_ack(self):
        with mock.patch.object(C, "DRY_RUN", True), mock.patch.dict(os.environ, {}, clear=True):
            safety.require_live_ack()

    def test_live_mode_without_ack_exits(self):
        with (mock.patch.object(C, "DRY_RUN", False), mock.patch.dict(os.environ, {}, clear=True),
              self.assertRaises(SystemExit) as cm):
            safety.require_live_ack()
        self.assertIn("TRADING_CHECKLIST.md", str(cm.exception))

    def test_wrong_ack_value_exits(self):
        with (mock.patch.object(C, "DRY_RUN", False),
              mock.patch.dict(os.environ, {"I_ACCEPT_RISK": "yes"}),
              self.assertRaises(SystemExit)):
            safety.require_live_ack()

    def test_live_mode_with_ack_passes(self):
        with mock.patch.object(C, "DRY_RUN", False), mock.patch.dict(os.environ, {"I_ACCEPT_RISK": "true"}):
            safety.require_live_ack()


if __name__ == "__main__":
    unittest.main()
