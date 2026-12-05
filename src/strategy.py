"""Trading loop logic: manage the open position, or look for a new entry.

``TradingStrategy.step()`` is called every ``CHECK_INTERVAL`` seconds and returns a short status
string. Money-handling is delegated: ``Exchange`` places orders, ``RiskGuard`` gates entries,
``journal`` records trades and ``StateStore`` persists the state.
"""
from __future__ import annotations

import time
from collections.abc import Callable

import pandas as pd

from config import config as C
from src import journal
from src.exchange import Exchange
from src.position import Position
from src.risk import RiskGuard
from src.signals import (
    add_indicators,
    entry_signal,
    exit_levels,
    passes_cost_filter,
    position_size_usdt,
    to_frame,
    trail_stop,
    volatility_ok,
)
from src.state import StateStore

SAVED_POSITION_MIN_FRACTION = 0.5      # below this share of the saved size, the position is considered gone
DUST_ORDER_MULTIPLE = 2                # holdings worth more than this x MIN_ORDER_USDT are not dust


class TradingStrategy:
    def __init__(self, exchange: Exchange, sentiment, state: dict,
                 notify: Callable[[str], None] = print, store: StateStore | None = None):
        self.ex, self.sent, self.state, self.notify = exchange, sentiment, state, notify
        self.store = store or StateStore()
        self.risk = RiskGuard(state, notify)
        state.setdefault("position", None)
        state.setdefault("last_candle", None)
        self.sync_position()

    # ---- state -------------------------------------------------------------------------------
    def save(self) -> None:
        self.store.save(self.state)

    def _position(self) -> Position | None:
        saved = self.state["position"]
        return Position.from_dict(saved) if saved else None

    def _set_position(self, pos: Position | None) -> None:
        self.state["position"] = pos.to_dict() if pos else None

    def sync_position(self) -> None:
        """Do not trust memory: reconcile the saved position with the real balance."""
        _, base = self.ex.balances()
        pos = self._position()
        if pos and base < pos.qty * SAVED_POSITION_MIN_FRACTION:
            self.notify("Saved position not found on exchange; clearing it.")
            self._set_position(None)
        elif not pos and base * self.ex.price() > DUST_ORDER_MULTIPLE * C.MIN_ORDER_USDT:
            self.notify(f"WARNING: holding {base:.8f} {self.ex.base} that the bot did not open. "
                        "Not managing it; sell manually if unwanted.")

    def has_position(self) -> bool:
        return bool(self.state["position"])

    def equity(self, price: float) -> float:
        usdt, base = self.ex.balances()
        return usdt + base * price

    # ---- one cycle ---------------------------------------------------------------------------
    def step(self) -> str:
        price = self.ex.price()
        equity = self.equity(price)
        result = self._cycle(price, equity)
        self.save()                          # no-op unless the state changed
        return result

    def _cycle(self, price: float, equity: float) -> str:
        pos = self._position()
        if self.risk.kill_switch_due(equity):
            if pos:
                self._close(pos, price, "equity floor")
            self.risk.halt(equity)
            return "halted"
        if pos:
            return self._manage_position(pos, price)
        blocked = self.risk.entry_block(equity)
        if blocked:
            return blocked
        return self._look_for_entry(price, equity)

    # ---- open position -----------------------------------------------------------------------
    def _manage_position(self, pos: Position, price: float) -> str:
        """Raise the trailing stop if enabled, then exit on stop-loss or take-profit."""
        if C.TRAILING_STOP:
            pos.high = max(pos.high if pos.high is not None else pos.entry, price)
            new_sl = trail_stop(pos.entry, pos.sl, pos.high, pos.risk, C.TRAIL_TRIGGER_R)
            if new_sl > pos.sl:
                self.notify(f"Trailing stop raised {pos.sl:.2f} -> {new_sl:.2f}")
                pos.sl = new_sl
        self._set_position(pos)
        if pos.stop_hit(price):
            self._close(pos, price, "stop-loss")
        elif pos.target_hit(price):
            self._close(pos, price, "take-profit")
        return "in position"

    def _close(self, pos: Position, price: float, reason: str) -> None:
        fill = self.ex.sell(pos.qty, price)
        if not fill:
            self.notify(f"SELL FAILED ({reason}); will retry next cycle")
            return
        row = journal.record_trade(C.SYMBOL, fill.qty, pos.entry, fill.price, reason)
        self._set_position(None)
        self.risk.record_outcome(float(row["pnl"]))
        self.notify(f"SELL {fill.qty:.8f} {self.ex.base} @ {fill.price:.2f} ({reason}) "
                    f"net pnl {float(row['pnl']):+.3f} USDT")

    # ---- entries -----------------------------------------------------------------------------
    def _new_candles(self) -> pd.DataFrame | None:
        """Indicator frame if a newly closed candle is available, else ``None``.

        Candles are hourly, so they are not downloaded again until the clock enters a new hour
        after a successful evaluation.
        """
        hour = int(time.time() // 3600)
        if self.state.get("eval_hour") == hour:
            return None
        df = add_indicators(to_frame(self.ex.candles()))
        last_ts = str(df["timestamp"].iloc[-1])
        if last_ts == self.state["last_candle"]:
            return None                       # the exchange has not published the new candle yet; retry
        self.state["last_candle"] = last_ts
        self.state["eval_hour"] = hour
        return df

    def _look_for_entry(self, price: float, equity: float) -> str:
        df = self._new_candles()
        if df is None:
            return "waiting for next candle"
        if not entry_signal(df, C.ENTRY_MODE, C.RSI_BUY, C.TREND_FILTER, C.SWEEP_LOOKBACK).iloc[-1]:
            return "no signal"

        fear_greed = self.sent.fear_greed()
        if fear_greed is not None and fear_greed > C.FEAR_GREED_MAX:
            self.notify(f"Signal skipped: extreme greed ({fear_greed:.0f})")
            return "skipped (greed)"

        atr = df["atr"].iloc[-1]
        if not volatility_ok(atr, price, C.MIN_ATR_PCT, C.MAX_ATR_PCT):
            self.notify(f"Signal skipped: ATR {atr / price:.2%} of price outside "
                        f"[{C.MIN_ATR_PCT:.2%}, {C.MAX_ATR_PCT:.2%}]")
            return "skipped (volatility)"
        sl_est, tp_est = exit_levels(price, atr, C.SL_ATR, C.RR)
        if not passes_cost_filter(price, tp_est, C.FEE, C.SLIPPAGE, C.MIN_EDGE_COST_MULT):
            self.notify("Signal skipped: target move too small versus fees and slippage")
            return "skipped (costs)"

        usdt, _ = self.ex.balances()
        spend = self._order_size(usdt, equity, price, sl_est)
        if spend < C.MIN_ORDER_USDT:
            self.notify(f"Signal but only {usdt:.2f} USDT free (below min order)")
            return "insufficient funds"

        fill = self.ex.buy(spend, price)
        if not fill:
            return "buy failed"
        sl, tp = exit_levels(fill.price, atr, C.SL_ATR, C.RR)
        self._set_position(Position(qty=fill.qty, entry=fill.price, sl=sl, tp=tp, ts=time.time()))
        self.notify(f"BUY {fill.qty:.8f} {self.ex.base} @ {fill.price:.2f} | SL {sl:.2f} TP {tp:.2f} "
                    f"| F&G {fear_greed}")
        return "bought"

    @staticmethod
    def _order_size(free_usdt: float, equity: float, price: float, stop: float) -> float:
        """USDT to spend: a fixed share of free cash, capped so a stop-out risks ``RISK_PER_TRADE``."""
        spend = free_usdt * C.ORDER_FRACTION
        if C.RISK_PER_TRADE > 0:
            spend = min(spend, position_size_usdt(equity, price, stop, C.RISK_PER_TRADE, C.ORDER_FRACTION))
        return spend

    # ---- reporting ---------------------------------------------------------------------------
    def status(self) -> str:
        price = self.ex.price()
        usdt, base = self.ex.balances()
        return (f"Mode: {'PAPER' if C.DRY_RUN else 'LIVE'} | halted: {self.risk.halted}\n"
                f"Price {price:.2f} | USDT {usdt:.2f} | {self.ex.base} {base:.8f}\n"
                f"Equity {usdt + base * price:.2f} (floor {C.MAX_TOTAL_LOSS_USDT_FLOOR})\n"
                f"Position: {self.state['position']}")
