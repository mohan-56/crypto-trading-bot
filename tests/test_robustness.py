import unittest
from unittest import mock

from config import config as C
from src import sentiment, telegram_bot
from src.exchange import Fill, LiveExchange, PaperExchange, create_exchange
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
        ex = object.__new__(LiveExchange)           # skip __init__: no network in tests
        ex.ex, ex.base, ex.quote = ccxt_ex, "BTC", "USDT"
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


class BalanceCacheTests(unittest.TestCase):
    def make(self):
        c = mock.Mock()
        c.fetch_balance.return_value = {"USDT": {"free": 50.0}, "BTC": {"free": 0.5}}
        c.create_market_buy_order.return_value = {"id": "1", "filled": 1.0, "average": 100.0}
        c.fetch_order.return_value = {"status": "closed", "filled": 1.0, "average": 100.0}
        ex = object.__new__(LiveExchange)
        ex.ex, ex.base, ex.quote, ex._balance_cache = c, "BTC", "USDT", None
        return ex, c

    def test_reads_within_ttl_hit_the_exchange_once(self):
        ex, c = self.make()
        with mock.patch.object(C, "BALANCE_CACHE_SECONDS", 10):
            self.assertEqual(ex.balances(), (50.0, 0.5))
            ex.balances()
            ex.balances()
        self.assertEqual(c.fetch_balance.call_count, 1)

    def test_cache_expires(self):
        ex, c = self.make()
        with mock.patch.object(C, "BALANCE_CACHE_SECONDS", 0):
            ex.balances()
            ex.balances()
        self.assertEqual(c.fetch_balance.call_count, 2)

    def test_orders_invalidate_the_cache(self):
        ex, c = self.make()
        with mock.patch.object(C, "BALANCE_CACHE_SECONDS", 1000), mock.patch("src.exchange.time.sleep"):
            ex.balances()
            ex.buy(10.0, 100.0)
            ex.balances()
        self.assertEqual(c.fetch_balance.call_count, 2)       # re-read after the buy


class PaperExchangeTests(unittest.TestCase):
    def make(self, usdt=100.0, base=0.0):
        ex = object.__new__(PaperExchange)
        ex.wallet = {"usdt": usdt, "base": base}
        return ex

    def test_buy_moves_money_into_the_coin_with_fees_and_slippage(self):
        ex = self.make()
        fill = ex.buy(50.0, 100.0)
        self.assertIsInstance(fill, Fill)
        self.assertGreater(fill.price, 100.0)                       # paid slightly more than the quote
        self.assertAlmostEqual(ex.wallet["usdt"], 50.0)
        self.assertAlmostEqual(ex.wallet["base"], fill.qty)
        self.assertAlmostEqual(fill.qty, 50.0 / fill.price * (1 - C.FEE))

    def test_round_trip_loses_only_costs(self):
        ex = self.make()
        buy = ex.buy(100.0, 100.0)
        ex.sell(buy.qty, 100.0)
        self.assertLess(ex.wallet["usdt"], 100.0)
        self.assertGreater(ex.wallet["usdt"], 99.0)

    def test_cannot_sell_more_than_held(self):
        ex = self.make(usdt=0.0, base=1.0)
        self.assertEqual(ex.sell(5.0, 100.0).qty, 1.0)
        self.assertIsNone(ex.sell(1.0, 100.0))                      # nothing left

    def test_balances(self):
        self.assertEqual(self.make(12.0, 3.0).balances(), (12.0, 3.0))


class FactoryTests(unittest.TestCase):
    def test_live_requires_credentials(self):
        with (mock.patch.object(C, "API_KEY", None), self.assertRaises(RuntimeError)):
            LiveExchange()

    def test_factory_picks_paper_when_dry_run(self):
        with (mock.patch.object(C, "DRY_RUN", True),
              mock.patch("src.exchange.PaperExchange") as paper,
              mock.patch("src.exchange.LiveExchange") as live):
            create_exchange({})
        paper.assert_called_once()
        live.assert_not_called()

    def test_factory_picks_live_when_not_dry_run(self):
        with (mock.patch.object(C, "DRY_RUN", False),
              mock.patch("src.exchange.PaperExchange") as paper,
              mock.patch("src.exchange.LiveExchange") as live):
            create_exchange({})
        live.assert_called_once()
        paper.assert_not_called()


if __name__ == "__main__":
    unittest.main()
