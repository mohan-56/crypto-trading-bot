# src/strategy.py
import os, sys, json, time
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from config import config as C
from src import journal
from src.signals import to_frame, add_indicators, entry_series, exit_levels, passes_cost_filter, position_size_usdt, trail_stop, volatility_ok


class TradingStrategy:
    def __init__(self, exchange, sentiment, state, notify=print):
        self.ex, self.sent, self.state, self.notify = exchange, sentiment, state, notify
        self.state.setdefault("position", None)       # {qty, entry, sl, tp, ts}
        self.state.setdefault("halted", False)
        self.state.setdefault("last_candle", None)
        self.state.setdefault("day", None)
        self.state.setdefault("day_start_equity", None)
        self.sync_position()

    # ---------- persistence ----------
    def save(self):
        tmp = C.STATE_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.state, f, indent=2)
        os.replace(tmp, C.STATE_FILE)

    def sync_position(self):
        """Do not trust memory: reconcile the saved position with the real balance."""
        _, base = self.ex.balances()
        pos = self.state["position"]
        if pos and base < pos["qty"] * 0.5:
            self.notify("Saved position not found on exchange; clearing it.")
            self.state["position"] = None
        elif not pos and base * self.ex.price() > 2 * C.MIN_ORDER_USDT:
            self.notify(f"WARNING: holding {base:.8f} {self.ex.base} that the bot did not open. "
                        "Not managing it; sell manually if unwanted.")

    # ---------- helpers ----------
    def equity(self, price):
        usdt, base = self.ex.balances()
        return usdt + base * price

    def _day_check(self, equity):
        today = time.strftime("%Y-%m-%d", time.gmtime())
        if self.state["day"] != today:
            self.state["day"], self.state["day_start_equity"] = today, equity
        return equity >= self.state["day_start_equity"] * (1 - C.DAILY_LOSS_PCT)

    def close(self, price, reason):
        pos = self.state["position"]
        res = self.ex.sell(pos["qty"], price)
        if not res:
            self.notify(f"SELL FAILED ({reason}); will retry next cycle")
            return
        qty, px = res
        row = journal.record_trade(C.SYMBOL, qty, pos["entry"], px, reason)
        self.state["position"] = None
        self.notify(f"SELL {qty:.8f} {self.ex.base} @ {px:.2f} ({reason}) net pnl {float(row['pnl']):+.3f} USDT")

    # ---------- main step (called every CHECK_INTERVAL) ----------
    def step(self):
        price = self.ex.price()
        equity = self.equity(price)
        pos = self.state["position"]

        # kill switch
        if equity <= C.MAX_TOTAL_LOSS_USDT_FLOOR and not self.state["halted"]:
            if pos:
                self.close(price, "equity floor")
            self.state["halted"] = True
            self.notify(f"KILL SWITCH: equity {equity:.2f} <= {C.MAX_TOTAL_LOSS_USDT_FLOOR}. Trading halted.")
            self.save()
            return "halted"

        # exits (stop-loss / take-profit), polled every cycle
        if pos:
            if C.TRAILING_STOP:
                pos["high"] = max(pos.get("high", pos["entry"]), price)
                risk = pos.get("risk") or (pos["entry"] - pos["sl"])
                new_sl = trail_stop(pos["entry"], pos["sl"], pos["high"], risk, C.TRAIL_TRIGGER_R)
                if new_sl > pos["sl"]:
                    self.notify(f"Trailing stop raised {pos['sl']:.2f} -> {new_sl:.2f}")
                    pos["sl"] = new_sl
            if price <= pos["sl"]:
                self.close(price, "stop-loss")
            elif price >= pos["tp"]:
                self.close(price, "take-profit")
            self.save()
            return "in position"

        if self.state["halted"]:
            return "halted"
        if not self._day_check(equity):
            return "daily loss limit"

        # entries: evaluate once per newly closed candle. Candles are hourly, so do not
        # download them again until the clock moves into a new hour after a successful evaluation.
        hour = int(time.time() // 3600)
        if self.state.get("eval_hour") == hour:
            return "waiting for next candle"
        df = add_indicators(to_frame(self.ex.candles()))
        last_ts = str(df["timestamp"].iloc[-1])
        if last_ts == self.state["last_candle"]:
            return "waiting for next candle"      # exchange has not published the new candle yet; retry
        self.state["last_candle"] = last_ts
        self.state["eval_hour"] = hour
        if not entry_series(df, C.RSI_BUY, C.TREND_FILTER).iloc[-1]:
            self.save()
            return "no signal"

        fg = self.sent.fear_greed()
        if fg is not None and fg > C.FEAR_GREED_MAX:
            self.notify(f"Signal skipped: extreme greed ({fg:.0f})")
            self.save()
            return "skipped (greed)"

        atr = df["atr"].iloc[-1]
        if not volatility_ok(atr, price, C.MIN_ATR_PCT, C.MAX_ATR_PCT):
            self.notify(f"Signal skipped: ATR {atr / price:.2%} of price outside "
                        f"[{C.MIN_ATR_PCT:.2%}, {C.MAX_ATR_PCT:.2%}]")
            self.save()
            return "skipped (volatility)"
        sl_est, tp_est = exit_levels(price, atr, C.SL_ATR, C.RR)
        if not passes_cost_filter(price, tp_est, C.FEE, C.SLIPPAGE, C.MIN_EDGE_COST_MULT):
            self.notify("Signal skipped: target move too small versus fees and slippage")
            self.save()
            return "skipped (costs)"

        usdt, _ = self.ex.balances()
        spend = usdt * C.ORDER_FRACTION
        if C.RISK_PER_TRADE > 0:                      # size by stop distance, not by a fixed share of capital
            spend = min(spend, position_size_usdt(equity, price, sl_est, C.RISK_PER_TRADE, C.ORDER_FRACTION))
        if spend < C.MIN_ORDER_USDT:
            self.notify(f"Signal but only {usdt:.2f} USDT free (below min order)")
            self.save()
            return "insufficient funds"

        res = self.ex.buy(spend, price)
        if not res:
            return "buy failed"
        qty, entry = res
        sl, tp = exit_levels(entry, df["atr"].iloc[-1], C.SL_ATR, C.RR)
        self.state["position"] = {"qty": qty, "entry": entry, "sl": sl, "tp": tp,
                                 "risk": entry - sl, "ts": time.time()}
        self.notify(f"BUY {qty:.8f} {self.ex.base} @ {entry:.2f} | SL {sl:.2f} TP {tp:.2f} | F&G {fg}")
        self.save()
        return "bought"

    def status(self):
        price = self.ex.price()
        usdt, base = self.ex.balances()
        return (f"Mode: {'PAPER' if C.DRY_RUN else 'LIVE'} | halted: {self.state['halted']}\n"
                f"Price {price:.2f} | USDT {usdt:.2f} | {self.ex.base} {base:.8f}\n"
                f"Equity {usdt + base * price:.2f} (floor {C.MAX_TOTAL_LOSS_USDT_FLOOR})\n"
                f"Position: {self.state['position']}")
