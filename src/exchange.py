"""Bitget spot access through ccxt.

``Exchange`` is the interface the strategy depends on. ``PaperExchange`` simulates fills against a
wallet persisted in the bot state; ``LiveExchange`` places real orders. Use ``create_exchange`` to
get the right one for the current ``DRY_RUN`` setting.
"""
from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, NamedTuple, TypeVar

import ccxt

from config import config as C

log = logging.getLogger(__name__)
T = TypeVar("T")


class Fill(NamedTuple):
    """An executed order: base-asset quantity received or sold, and the average price."""

    qty: float
    price: float


class Exchange(ABC):
    """What the strategy needs from a market. Implementations: ``PaperExchange``, ``LiveExchange``."""

    base: str
    quote: str

    @abstractmethod
    def price(self) -> float:
        """Last traded price of the configured symbol."""

    @abstractmethod
    def candles(self) -> list[list[float]]:
        """Recent OHLCV rows ``[timestamp_ms, open, high, low, close, volume]``; the last is still forming."""

    @abstractmethod
    def balances(self) -> tuple[float, float]:
        """``(free quote, free base)``."""

    @abstractmethod
    def buy(self, usdt: float, price: float) -> Fill | None:
        """Market buy spending ``usdt``. Returns what was actually received, or ``None``."""

    @abstractmethod
    def sell(self, qty: float, price: float) -> Fill | None:
        """Market sell up to ``qty`` (never more than the free balance). Returns the fill or ``None``."""


class _CcxtMarket(Exchange):
    """Shared ccxt plumbing: market data, symbol checks and network retries."""

    def __init__(self, extra_credentials: bool = False):
        params: dict[str, Any] = {
            "enableRateLimit": True,
            "timeout": 30_000,
            "options": {"defaultType": "spot", "createMarketBuyOrderRequiresPrice": False},
        }
        if extra_credentials:
            params.update(apiKey=C.API_KEY, secret=C.SECRET_KEY, password=C.API_PASSWORD)
        self.ex = ccxt.bitget(params)
        self._retry(self.ex.load_markets)
        if C.SYMBOL not in self.ex.markets:
            raise ValueError(f"{C.SYMBOL} not available on Bitget spot")
        self.base, self.quote = C.SYMBOL.split("/")

    @staticmethod
    def _retry(fn: Callable[..., T], *args: Any, tries: int = 4, **kwargs: Any) -> T:
        """Call ``fn``, retrying network errors with a growing pause."""
        for attempt in range(1, tries + 1):
            try:
                return fn(*args, **kwargs)
            except (ccxt.NetworkError, ccxt.RequestTimeout) as e:
                log.warning("network error (%d/%d): %s", attempt, tries, e)
                time.sleep(3 * attempt)
        raise RuntimeError(f"{getattr(fn, '__name__', fn)} failed after {tries} tries")

    def price(self) -> float:
        return self._retry(self.ex.fetch_ticker, C.SYMBOL)["last"]

    def candles(self) -> list[list[float]]:
        return self._retry(self.ex.fetch_ohlcv, C.SYMBOL, timeframe=C.TIMEFRAME, limit=C.CANDLES)


class PaperExchange(_CcxtMarket):
    """Real market data, simulated orders. The wallet lives in ``state["paper"]`` so it survives restarts."""

    def __init__(self, state: dict):
        super().__init__()
        self.wallet = state.setdefault("paper", {"usdt": C.PAPER_START_USDT, "base": 0.0})
        log.info("EXCHANGE: %s | symbol %s | mode PAPER", self.ex.id, C.SYMBOL)

    def balances(self) -> tuple[float, float]:
        return self.wallet["usdt"], self.wallet["base"]

    def buy(self, usdt: float, price: float) -> Fill | None:
        fill = price * (1 + C.SLIPPAGE)
        qty = usdt / fill * (1 - C.FEE)
        self.wallet["usdt"] -= usdt
        self.wallet["base"] += qty
        return Fill(qty, fill)

    def sell(self, qty: float, price: float) -> Fill | None:
        qty = min(qty, self.wallet["base"])
        if qty <= 0:
            return None
        fill = price * (1 - C.SLIPPAGE)
        self.wallet["base"] -= qty
        self.wallet["usdt"] += qty * fill * (1 - C.FEE)
        return Fill(qty, fill)


class LiveExchange(_CcxtMarket):
    """Real orders on Bitget. Requires API credentials (Read + Trade permission, never Withdraw)."""

    def __init__(self):
        if not (C.API_KEY and C.SECRET_KEY and C.API_PASSWORD):
            raise RuntimeError("Live mode needs BITGET_API_KEY, BITGET_SECRET_KEY, BITGET_API_PASSWORD.")
        super().__init__(extra_credentials=True)
        self._balance_cache: tuple[float, tuple[float, float]] | None = None   # (monotonic time, balances)
        log.info("EXCHANGE: %s | symbol %s | mode LIVE", self.ex.id, C.SYMBOL)

    def balances(self) -> tuple[float, float]:
        """Free balances, reused for ``BALANCE_CACHE_SECONDS`` and dropped after every order."""
        now = time.monotonic()
        if self._balance_cache and now - self._balance_cache[0] < C.BALANCE_CACHE_SECONDS:
            return self._balance_cache[1]
        b = self._retry(self.ex.fetch_balance)
        result = (b.get(self.quote, {}).get("free", 0) or 0, b.get(self.base, {}).get("free", 0) or 0)
        self._balance_cache = (now, result)
        return result

    def buy(self, usdt: float, price: float) -> Fill | None:
        self._balance_cache = None
        try:
            placed = order = self.ex.create_market_buy_order(C.SYMBOL, usdt)
            time.sleep(1)
            try:
                order = self.ex.fetch_order(placed["id"], C.SYMBOL)
            except Exception as e:                      # the order exists even if we cannot read it back
                log.warning("fetch_order failed after buy, using the create response: %s", e)
            if order.get("status") == "open":           # partially filled: stop the remainder filling later
                try:
                    self.ex.cancel_order(placed["id"], C.SYMBOL)
                except Exception as e:
                    log.warning("could not cancel remainder of order %s: %s", placed["id"], e)
            qty, avg = order.get("filled") or 0, order.get("average") or price
            fee = order.get("fee") or {}
            if fee.get("currency") == self.base:        # spot fee is taken from the coin bought
                qty -= fee.get("cost") or 0
            return Fill(qty, avg) if qty > 0 else None
        except Exception as e:
            log.error("BUY failed: %s", e)
            return None

    def sell(self, qty: float, price: float) -> Fill | None:
        self._balance_cache = None
        _, free = self.balances()
        qty = min(qty, free)
        self._balance_cache = None
        try:
            qty = float(self.ex.amount_to_precision(C.SYMBOL, qty))
            if qty <= 0:
                return None
            placed = self.ex.create_market_sell_order(C.SYMBOL, qty)
            time.sleep(1)
            order = self.ex.fetch_order(placed["id"], C.SYMBOL)
            return Fill(order.get("filled") or qty, order.get("average") or price)
        except Exception as e:
            log.error("SELL failed: %s", e)
            return None


def create_exchange(state: dict) -> Exchange:
    """Paper exchange when ``DRY_RUN`` is on (the default), otherwise the live one."""
    return PaperExchange(state) if C.DRY_RUN else LiveExchange()
