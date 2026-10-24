"""Slow, obviously-correct reference simulator (the original row-by-row loop).

Kept only for tests: src.backtester must produce identical results, faster.
"""
from config import config as C
from src.signals import (
    add_indicators,
    entry_signal,
    exit_levels,
    passes_cost_filter,
    position_size_usdt,
    volatility_ok,
)

FEE, SLIP = 0.001, 0.0003


def reference_simulate(df, rsi_buy, sl_atr, rr, trend=True, start=15.0, lo=1, hi=None, filters=True,
             mode="pullback", lookback=20):
    """Long-only spot simulation over candles [lo, hi). Returns (final equity, equity after each trade).

    A signal on candle i-1's close enters at candle i's open, and candle i's own
    range is checked against SL/TP straight away (SL first when both are hit).
    Pass a frame that already has indicators to avoid recomputing them.
    """
    if "ema" not in df.columns:
        df = add_indicators(df)
    sig = entry_signal(df, mode, rsi_buy, trend, lookback)
    eq, pos, trades = start, None, []
    for i in range(max(lo, 1), len(df) if hi is None else hi):
        r = df.iloc[i]
        if pos is None and sig.iloc[i - 1]:
            entry = r.open * (1 + SLIP)
            sl, tp = exit_levels(entry, df.atr.iloc[i - 1], sl_atr, rr)
            if filters and not (volatility_ok(df.atr.iloc[i - 1], entry, C.MIN_ATR_PCT, C.MAX_ATR_PCT)
                                and passes_cost_filter(entry, tp, FEE, SLIP, C.MIN_EDGE_COST_MULT)):
                continue
            cost = eq * 0.95
            if C.RISK_PER_TRADE > 0:
                cost = min(cost, position_size_usdt(eq, entry, sl, C.RISK_PER_TRADE, 0.95))
            pos = {"qty": cost * (1 - FEE) / entry, "cost": cost, "sl": sl, "tp": tp}
        if pos:
            hit_sl, hit_tp = r.low <= pos["sl"], r.high >= pos["tp"]
            if hit_sl or hit_tp:
                px = (pos["sl"] if hit_sl else pos["tp"]) * (1 - SLIP)
                eq += pos["qty"] * px * (1 - FEE) - pos["cost"]
                trades.append(eq)
                pos = None
    return eq, trades
