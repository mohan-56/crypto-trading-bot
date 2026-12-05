# src/exchange.py
import os, sys, time
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import logging
import ccxt
from config import config as C

log = logging.getLogger(__name__)


class Exchange:
    """Bitget spot via ccxt. In DRY_RUN mode orders are simulated against a persisted paper wallet."""

    def __init__(self, state):
        self.state = state
        self.dry = C.DRY_RUN
        self.ex = ccxt.bitget({
            'apiKey': C.API_KEY, 'secret': C.SECRET_KEY, 'password': C.API_PASSWORD,
            'enableRateLimit': True, 'timeout': 30000,
            'options': {'defaultType': 'spot', 'createMarketBuyOrderRequiresPrice': False},
        })
        if not self.dry and not (C.API_KEY and C.SECRET_KEY and C.API_PASSWORD):
            raise RuntimeError("Live mode needs BITGET_API_KEY, BITGET_SECRET_KEY, BITGET_API_PASSWORD.")
        self._retry(self.ex.load_markets)
        if C.SYMBOL not in self.ex.markets:
            raise ValueError(f"{C.SYMBOL} not available on Bitget spot")
        self.base = C.SYMBOL.split('/')[0]
        self.quote = C.SYMBOL.split('/')[1]
        self.state.setdefault("paper", {"usdt": C.PAPER_START_USDT, "base": 0.0})
        log.info("EXCHANGE: %s | symbol %s | mode %s", self.ex.id, C.SYMBOL, "PAPER" if self.dry else "LIVE")

    @staticmethod
    def _retry(fn, *a, tries=4, **kw):
        for i in range(tries):
            try:
                return fn(*a, **kw)
            except (ccxt.NetworkError, ccxt.RequestTimeout) as e:
                log.warning("network error (%d/%d): %s", i + 1, tries, e)
                time.sleep(3 * (i + 1))
        raise RuntimeError(f"{getattr(fn, '__name__', fn)} failed after {tries} tries")

    def price(self):
        return self._retry(self.ex.fetch_ticker, C.SYMBOL)['last']

    def candles(self):
        return self._retry(self.ex.fetch_ohlcv, C.SYMBOL, timeframe=C.TIMEFRAME, limit=C.CANDLES)

    def balances(self):
        """(free quote, free base)"""
        if self.dry:
            p = self.state["paper"]
            return p["usdt"], p["base"]
        b = self._retry(self.ex.fetch_balance)
        return b.get(self.quote, {}).get('free', 0) or 0, b.get(self.base, {}).get('free', 0) or 0

    def buy(self, usdt, price):
        """Market buy spending `usdt`. Returns (qty, avg_price) actually received, or None."""
        if self.dry:
            p = self.state["paper"]
            fill = price * 1.0003
            qty = usdt / fill * (1 - C.FEE)
            p["usdt"] -= usdt; p["base"] += qty
            return qty, fill
        try:
            placed = o = self.ex.create_market_buy_order(C.SYMBOL, usdt)
            time.sleep(1)
            try:
                o = self.ex.fetch_order(placed['id'], C.SYMBOL)
            except Exception as e:                      # order exists even if we cannot read it back
                log.warning("fetch_order failed after buy, using the create response: %s", e)
            if o.get('status') == 'open':               # partially filled: stop the remainder from filling later
                try:
                    self.ex.cancel_order(placed['id'], C.SYMBOL)
                except Exception as e:
                    log.warning("could not cancel remainder of order %s: %s", placed['id'], e)
            qty, avg = o.get('filled') or 0, o.get('average') or price
            fee = o.get('fee') or {}
            if fee.get('currency') == self.base:        # spot fee is taken from the coin bought
                qty -= fee.get('cost') or 0
            return (qty, avg) if qty > 0 else None
        except Exception as e:
            log.error("BUY failed: %s", e)
            return None

    def sell(self, qty, price):
        """Market sell up to `qty` (never more than free balance). Returns (qty_sold, avg_price) or None."""
        _, free = self.balances()
        qty = min(qty, free)
        if self.dry:
            if qty <= 0: return None
            p = self.state["paper"]
            fill = price * 0.9997
            p["base"] -= qty; p["usdt"] += qty * fill * (1 - C.FEE)
            return qty, fill
        try:
            qty = float(self.ex.amount_to_precision(C.SYMBOL, qty))
            if qty <= 0: return None
            o = self.ex.create_market_sell_order(C.SYMBOL, qty)
            time.sleep(1)
            o = self.ex.fetch_order(o['id'], C.SYMBOL)
            return (o.get('filled') or qty), (o.get('average') or price)
        except Exception as e:
            log.error("SELL failed: %s", e)
            return None
