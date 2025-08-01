import unittest
from unittest import mock

from config import config as C
from src import sentiment, telegram_bot
from src.exchange import Exchange
from src.sentiment import SentimentAnalyzer


class SentimentTests(unittest.TestCase):
    def test_backs_off_after_failure(self):
        s = SentimentAnalyzer()
        with mock.patch.object(sentiment.requests, "get", side_effect=OSError("down")) as get:
            self.assertIsNone(s.fear_greed())
            self.assertIsNone(s.fear_greed())
            self.assertEqual(get.call_count, 1)

    def test_caches_success(self):
        s = SentimentAnalyzer()
        resp = mock.Mock(json=lambda: {"data": [{"value": "42"}]})
        with mock.patch.object(sentiment.requests, "get", return_value=resp) as get:
            self.assertEqual(s.fear_greed(), 42.0)
            self.assertEqual(s.fear_greed(), 42.0)
            self.assertEqual(get.call_count, 1)

    def test_very_stale_value_is_dropped(self):
        s = SentimentAnalyzer()
        s._cache, s._ts, s._retry_at = 50.0, 1.0, 1e18      # fetched ages ago, API currently in back-off
        self.assertIsNone(s.fear_greed())


class TelegramTests(unittest.TestCase):
    def update(self, chat_id, text):
        return {"message": {"chat": {"id": chat_id}, "text": text}}

    def test_stranger_gets_no_reply(self):
        with mock.patch.object(C, "ALLOWED_CHAT_ID", "111"), mock.patch.object(telegram_bot, "send") as send:
            telegram_bot._handle(self.update(999, "/status"), mock.Mock())
            send.assert_not_called()

    def test_owner_commands_work(self):
        strategy = mock.Mock(state={})
        with mock.patch.object(C, "ALLOWED_CHAT_ID", "111"), mock.patch.object(telegram_bot, "send") as send:
            telegram_bot._handle(self.update(111, "/halt"), strategy)
            self.assertTrue(strategy.state["halted"])
            send.assert_called_once()

    def test_blank_text_does_not_crash(self):
        with mock.patch.object(C, "ALLOWED_CHAT_ID", "111"):
            telegram_bot._handle(self.update(111, "   "), mock.Mock())


class LiveBuyTests(unittest.TestCase):
    def make(self, ccxt_ex):
        ex = object.__new__(Exchange)
        ex.dry, ex.ex, ex.base, ex.quote, ex.state = False, ccxt_ex, "BTC", "USDT", {}
        return ex

    def test_partial_fill_cancels_remainder_and_nets_fee(self):
        c = mock.Mock()
        c.create_market_buy_order.return_value = {"id": "1"}
        c.fetch_order.return_value = {"status": "open", "filled": 0.5, "average": 101.0,
                                      "fee": {"currency": "BTC", "cost": 0.001}}
        with mock.patch("src.exchange.time.sleep"):
            qty, avg = self.make(c).buy(100.0, 100.0)
        c.cancel_order.assert_called_once()
        self.assertAlmostEqual(qty, 0.499)
        self.assertEqual(avg, 101.0)

    def test_fetch_failure_falls_back_to_create_response(self):
        c = mock.Mock()
        c.create_market_buy_order.return_value = {"id": "1", "filled": 1.0, "average": 100.0}
        c.fetch_order.side_effect = RuntimeError("boom")
        with mock.patch("src.exchange.time.sleep"):
            self.assertEqual(self.make(c).buy(100.0, 100.0), (1.0, 100.0))

    def test_unfilled_buy_returns_none(self):
        c = mock.Mock()
        c.create_market_buy_order.return_value = {"id": "1"}
        c.fetch_order.return_value = {"status": "canceled", "filled": 0}
        with mock.patch("src.exchange.time.sleep"):
            self.assertIsNone(self.make(c).buy(100.0, 100.0))


if __name__ == "__main__":
    unittest.main()
