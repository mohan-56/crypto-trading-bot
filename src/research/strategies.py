"""Strategy catalog. Each strategy turns a candle frame into long/short *entry events*.

A strategy returns a Series of ``+1`` (enter long), ``-1`` (enter short) or ``0`` on each bar's close.
The simulator enters on the next bar's open, and exits via the strategy's ``ExitRule``. Strategies are
deliberately simple (few parameters, tiny grids) to limit overfitting, and differ in *what they bet on*:
trend, momentum, mean reversion or volatility expansion.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd
from ta.momentum import RSIIndicator
from ta.trend import ADXIndicator, EMAIndicator
from ta.volatility import BollingerBands

from src.research.engine import ExitRule

Params = dict[str, float]


@dataclass(frozen=True)
class Strategy:
    name: str
    description: str
    grid: list[Params]
    entries: Callable[..., pd.Series | pd.DataFrame]   # (df, **params) -> +1/-1/0 Series, or a side+stop frame
    rule: Callable[[Params], ExitRule]
    rule_only: tuple[str, ...] = ()              # parameters that only affect exits, not the entry signals


def _events(long_cond: pd.Series, short_cond: pd.Series) -> pd.Series:
    """Combine conditions into +1/-1/0, firing only on the bar a condition *becomes* true."""
    long_ev = long_cond & ~long_cond.shift(1, fill_value=False)
    short_ev = short_cond & ~short_cond.shift(1, fill_value=False)
    return long_ev.astype(int) - short_ev.astype(int)


def _grid(**axes: list[float]) -> list[Params]:
    """Cartesian product of parameter axes."""
    out: list[Params] = [{}]
    for name, values in axes.items():
        out = [{**p, name: v} for p in out for v in values]
    return out


# ---- 1. Donchian breakout (trend following) -------------------------------------------------------
def donchian(df: pd.DataFrame, n: int, k: float) -> pd.Series:
    prev_high = df["high"].rolling(int(n)).max().shift(1)
    prev_low = df["low"].rolling(int(n)).min().shift(1)
    return _events(df["close"] > prev_high, df["close"] < prev_low)


# ---- 2. EMA crossover (trend following) -----------------------------------------------------------
def ema_cross(df: pd.DataFrame, fast: int, slow: int, k: float) -> pd.Series:
    f = EMAIndicator(df["close"], window=int(fast)).ema_indicator()
    s = EMAIndicator(df["close"], window=int(slow)).ema_indicator()
    return _events((f > s) & s.notna(), (f < s) & s.notna())


# ---- 3. Time-series momentum ----------------------------------------------------------------------
def tsmom(df: pd.DataFrame, n: int, k: float) -> pd.Series:
    ret = df["close"].pct_change(int(n))
    return _events(ret > 0, ret < 0)


# ---- 4. Mean reversion, only when there is no trend (low ADX) -------------------------------------
def mean_reversion(df: pd.DataFrame, lo: float, hi: float, rr: float) -> pd.Series:
    rsi = RSIIndicator(df["close"], window=14).rsi()
    adx = ADXIndicator(df["high"], df["low"], df["close"], window=14).adx()
    ranging = adx < 25
    return _events((rsi < lo) & ranging, (rsi > hi) & ranging)


# ---- 5. Volatility-squeeze breakout ---------------------------------------------------------------
def vol_breakout(df: pd.DataFrame, q: float, k: float) -> pd.Series:
    bb = BollingerBands(df["close"], window=20, window_dev=2.0)
    width = (bb.bollinger_hband() - bb.bollinger_lband()) / bb.bollinger_mavg()
    squeezed = (width <= width.rolling(100).quantile(q)).shift(1, fill_value=False)
    return _events(squeezed & (df["close"] > bb.bollinger_hband()),
                   squeezed & (df["close"] < bb.bollinger_lband()))


def _trail(p: Params) -> ExitRule:
    return ExitRule(sl_atr=p["k"], trail=True)


STRATEGIES: dict[str, Strategy] = {s.name: s for s in [
    Strategy("donchian", "Break of the N-bar high/low, trailing ATR stop (trend)",
             _grid(n=[20, 55], k=[3.0, 4.0]), donchian, _trail),
    Strategy("ema_cross", "Fast/slow EMA crossover, trailing ATR stop (trend)",
             [{"fast": f, "slow": s, "k": k} for f, s in ((20, 50), (50, 200)) for k in (3.0, 4.0)],
             ema_cross, _trail),
    Strategy("tsmom", "Sign of the past-N-bar return, trailing ATR stop (momentum)",
             _grid(n=[42, 126], k=[3.0, 4.0]), tsmom, _trail),
    Strategy("mean_reversion", "Fade RSI extremes when ADX < 25, fixed target and time stop (ranges)",
             [{"lo": lo, "hi": hi, "rr": rr} for lo, hi in ((25, 75), (30, 70)) for rr in (1.0, 1.5)],
             mean_reversion, lambda p: ExitRule(sl_atr=2.0, rr=p["rr"], max_hold=12)),
    Strategy("vol_breakout", "Trade the break out of a Bollinger squeeze, trailing ATR stop (volatility)",
             _grid(q=[0.2, 0.3], k=[2.5, 3.5]), vol_breakout, _trail),
]}
