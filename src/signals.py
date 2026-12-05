"""Pure indicator / signal logic shared by the live bot and the backtester."""
from __future__ import annotations

from collections.abc import Sequence

import pandas as pd
from ta.momentum import RSIIndicator
from ta.trend import EMAIndicator
from ta.volatility import AverageTrueRange, BollingerBands


def to_frame(ohlcv: Sequence[Sequence[float]], drop_unfinished: bool = True) -> pd.DataFrame:
    """OHLCV list -> DataFrame. The last candle is still forming, so drop it."""
    df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
    if drop_unfinished and len(df) > 1:
        df = df.iloc[:-1]
    return df.reset_index(drop=True)


def add_indicators(df: pd.DataFrame, ema_len: int = 200, rsi_len: int = 14, bb_len: int = 20,
                   bb_dev: float = 2.0, atr_len: int = 14) -> pd.DataFrame:
    df = df.copy()
    df["ema"] = EMAIndicator(df["close"], window=ema_len).ema_indicator()
    df["rsi"] = RSIIndicator(df["close"], window=rsi_len).rsi()
    bb = BollingerBands(df["close"], window=bb_len, window_dev=bb_dev)
    df["bb_upper"], df["bb_lower"], df["bb_middle"] = bb.bollinger_hband(), bb.bollinger_lband(), bb.bollinger_mavg()
    df["atr"] = AverageTrueRange(df["high"], df["low"], df["close"], window=atr_len).average_true_range()
    return df


def entry_series(df: pd.DataFrame, rsi_buy: float = 40, trend_filter: bool = True) -> pd.Series:
    """Boolean Series: long entry on candle close.

    Trend-pullback: price above the long EMA (uptrend), RSI has dipped below
    `rsi_buy`, and the candle closed green (bounce confirmation) instead of
    catching a falling knife.
    """
    green = df["close"] > df["open"]
    cond = (df["rsi"] < rsi_buy) & green & df["atr"].notna() & df["ema"].notna()
    if trend_filter:
        cond &= df["close"] > df["ema"]
    return cond


def exit_levels(entry: float, atr: float, sl_atr: float = 1.5, rr: float = 2.0,
                min_sl_pct: float = 0.004, max_sl_pct: float = 0.05) -> tuple[float, float]:
    """Stop distance = ATR multiple, clamped to a sane % range. TP = rr * risk."""
    dist = min(max(sl_atr * atr, entry * min_sl_pct), entry * max_sl_pct)
    return entry - dist, entry + dist * rr


def trail_stop(entry: float, sl: float, high: float, risk: float, trigger_r: float = 1.0) -> float:
    """Raise the stop once price has run `trigger_r` x risk above entry: new stop = high - risk.

    Never lowers the stop. `risk` is the original entry-to-stop distance.
    """
    if risk > 0 and high >= entry + trigger_r * risk:
        return max(sl, high - risk)
    return sl


def position_size_usdt(equity: float, entry: float, sl: float, risk_pct: float,
                       max_fraction: float) -> float:
    """USDT to spend so that being stopped out loses about `risk_pct` of equity (fees ignored).

    Capped at `max_fraction` of equity. Returns 0 for an invalid stop.
    """
    dist = entry - sl
    if dist <= 0 or entry <= 0 or equity <= 0:
        return 0.0
    return min(equity * risk_pct * entry / dist, equity * max_fraction)


def passes_cost_filter(entry: float, tp: float, fee: float, slip: float, mult: float) -> bool:
    """True if the target move is at least `mult` x the round-trip cost (fees + slippage, both sides).

    Skips trades whose best case is mostly eaten by costs. mult <= 0 disables the check.
    """
    if mult <= 0:
        return True
    return (tp - entry) / entry >= mult * 2 * (fee + slip)


def volatility_ok(atr: float, price: float, min_pct: float, max_pct: float) -> bool:
    """True if ATR as a fraction of price is inside [min_pct, max_pct] (skips dead and chaotic markets)."""
    if price <= 0 or atr != atr:      # atr != atr catches NaN
        return False
    return min_pct <= atr / price <= max_pct


def sweep_reclaim_series(df: pd.DataFrame, lookback: int = 20, trend_filter: bool = True) -> pd.Series:
    """Boolean Series: objective version of an SMC/ICT "liquidity sweep and reclaim" long.

    The candle's low breaks below the lowest low of the previous `lookback` candles (stops resting
    under that level get triggered), but the candle closes back above that level and is green.
    This is only one rigid reading of the idea; it has no edge until a backtest says so.
    """
    prior_low = df["low"].shift(1).rolling(lookback).min()
    cond = (df["low"] < prior_low) & (df["close"] > prior_low) & (df["close"] > df["open"])
    cond &= df["atr"].notna() & df["ema"].notna()
    if trend_filter:
        cond &= df["close"] > df["ema"]
    return cond


ENTRY_MODES = ("pullback", "sweep", "either", "both")


def entry_signal(df: pd.DataFrame, mode: str = "pullback", rsi_buy: float = 40,
                 trend_filter: bool = True, lookback: int = 20) -> pd.Series:
    """Dispatch between entry rules: pullback (RSI dip), sweep (liquidity sweep), either, or both."""
    if mode not in ENTRY_MODES:
        raise ValueError(f"Unknown entry mode {mode!r}; choose from {ENTRY_MODES}")
    if mode == "pullback":
        return entry_series(df, rsi_buy, trend_filter)
    sweep = sweep_reclaim_series(df, lookback, trend_filter)
    if mode == "sweep":
        return sweep
    pullback = entry_series(df, rsi_buy, trend_filter)
    return (pullback | sweep) if mode == "either" else (pullback & sweep)
