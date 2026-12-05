"""Fast long-only spot backtester built on the same signal code the live bot uses.

Design notes
------------
* Indicators and signals are computed once with pandas, then the trade simulation runs on plain
  Python lists. The loop jumps from signal to signal and from entry to exit, so its cost scales with
  the number of trades, not the number of candles.
* ``PreparedData`` caches the arrays and the signals per parameter combination, so a parameter grid
  does not recompute anything that does not change between grid points.
* ``tests/reference_backtest.py`` keeps the original slow loop; the tests assert both give identical
  results.
"""
from __future__ import annotations

import itertools
from bisect import bisect_left
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import pandas as pd

from config import config as C
from src.signals import (
    add_indicators,
    entry_signal,
    exit_levels,
    passes_cost_filter,
    position_size_usdt,
    volatility_ok,
)

START_EQUITY = 15.0


@dataclass(frozen=True)
class BacktestConfig:
    """Market-model and risk settings used by the simulation."""

    fee: float = 0.001                  # Bitget spot taker fee per side
    slippage: float = 0.0003            # assumed per side
    risk_per_trade: float = 0.01        # 0 = spend max_fraction of equity every time
    max_fraction: float = 0.95
    min_atr_pct: float = 0.002
    max_atr_pct: float = 0.05
    min_edge_cost_mult: float = 3.0
    filters: bool = True

    @classmethod
    def from_config(cls, **overrides) -> BacktestConfig:
        """Take the risk and filter settings from config.config (so backtests match live settings)."""
        base = {"risk_per_trade": C.RISK_PER_TRADE, "min_atr_pct": C.MIN_ATR_PCT,
                "max_atr_pct": C.MAX_ATR_PCT, "min_edge_cost_mult": C.MIN_EDGE_COST_MULT}
        return cls(**{**base, **overrides})


class PreparedData:
    """One symbol's candles with indicators, ready for repeated simulation."""

    def __init__(self, df: pd.DataFrame):
        if "ema" not in df.columns:
            df = add_indicators(df)
        self.df = df
        self.open = df["open"].tolist()
        self.high = df["high"].tolist()
        self.low = df["low"].tolist()
        self.atr = df["atr"].tolist()
        self._signals: dict[tuple, list[int]] = {}

    def __len__(self) -> int:
        return len(self.df)

    def signal_indices(self, mode: str, rsi_buy: float, trend: bool, lookback: int) -> list[int]:
        """Sorted candle indices whose close fires an entry signal (cached per parameter set)."""
        key = (mode, rsi_buy, trend, lookback)
        if key not in self._signals:
            sig = entry_signal(self.df, mode, rsi_buy, trend, lookback)
            self._signals[key] = [int(i) for i in sig.to_numpy().nonzero()[0]]
        return self._signals[key]


def simulate(data: PreparedData | pd.DataFrame, rsi_buy: float, sl_atr: float, rr: float,
             trend: bool = True, start: float = START_EQUITY, lo: int = 1, hi: int | None = None,
             filters: bool = True, mode: str = "pullback", lookback: int = 20,
             cfg: BacktestConfig | None = None) -> tuple[float, list[float]]:
    """Simulate candles ``[lo, hi)``. Returns ``(final equity, equity after each closed trade)``.

    A signal on candle ``i-1``'s close enters at candle ``i``'s open. Candle ``i``'s own range is
    checked against the stop and target immediately; the stop wins if both are touched.
    """
    if not isinstance(data, PreparedData):
        data = PreparedData(data)
    cfg = cfg or BacktestConfig.from_config()
    use_filters = filters and cfg.filters
    n = len(data)
    hi = n if hi is None else min(hi, n)
    lo = max(lo, 1)
    open_, high, low, atr = data.open, data.high, data.low, data.atr
    sigs = data.signal_indices(mode, rsi_buy, trend, lookback)
    one_way = (1 - cfg.fee)

    eq, trades = start, []
    i = lo
    while i < hi:
        k = bisect_left(sigs, i - 1)                 # next signal whose entry candle is >= i
        if k >= len(sigs):
            break
        i = sigs[k] + 1
        if i >= hi:
            break
        entry = open_[i] * (1 + cfg.slippage)
        sl, tp = exit_levels(entry, atr[i - 1], sl_atr, rr)
        if use_filters and not (
                volatility_ok(atr[i - 1], entry, cfg.min_atr_pct, cfg.max_atr_pct)
                and passes_cost_filter(entry, tp, cfg.fee, cfg.slippage, cfg.min_edge_cost_mult)):
            i += 1
            continue
        cost = eq * cfg.max_fraction
        if cfg.risk_per_trade > 0:
            cost = min(cost, position_size_usdt(eq, entry, sl, cfg.risk_per_trade, cfg.max_fraction))
        qty = cost * one_way / entry

        exit_at = None
        for j in range(i, hi):                        # entry candle included
            hit_sl, hit_tp = low[j] <= sl, high[j] >= tp
            if hit_sl or hit_tp:
                px = (sl if hit_sl else tp) * (1 - cfg.slippage)
                eq += qty * px * one_way - cost
                trades.append(eq)
                exit_at = j
                break
        if exit_at is None:                           # still open when the window ends
            break
        i = exit_at + 1
    return eq, trades


def stats(trades: Sequence[float], start: float = START_EQUITY) -> dict[str, float]:
    """Summary of a list of post-trade equity values."""
    curve = [start] + list(trades)
    pnls = [b - a for a, b in zip(curve, curve[1:], strict=False)]
    wins = [p for p in pnls if p > 0]
    losses = [-p for p in pnls if p < 0]
    peak, max_dd = curve[0], 0.0
    for v in curve:
        peak = max(peak, v)
        max_dd = max(max_dd, (peak - v) / peak)
    return {
        "return_pct": (curve[-1] / start - 1) * 100,
        "trades": len(pnls),
        "win_pct": 100 * len(wins) / len(pnls) if pnls else 0.0,
        "profit_factor": sum(wins) / sum(losses) if losses else (float("inf") if wins else 0.0),
        "max_dd_pct": max_dd * 100,
    }


Params = tuple  # (rsi_buy, sl_atr, rr, trend)


def grid_for(mode: str) -> list[Params]:
    """Parameter grid searched for an entry mode (RSI is unused by the pure sweep rule)."""
    rsis = [40] if mode == "sweep" else [30, 40, 50]
    return list(itertools.product(rsis, [1.5, 2.5], [1.5, 2.0, 3.0], [True, False]))


def run_grid(data: dict[str, PreparedData], lo_frac: float, hi_frac: float,
             grid: Iterable[Params], mode: str = "pullback", lookback: int = 20,
             cfg: BacktestConfig | None = None) -> list[tuple[Params, dict[str, float]]]:
    """Average stats per parameter set over all symbols, on the slice ``[lo_frac, hi_frac)`` of each."""
    cfg = cfg or BacktestConfig.from_config()
    rows = []
    for params in grid:
        rsi, sl, rr, trend = params
        per = []
        for d in data.values():
            lo, hi = int(len(d) * lo_frac), int(len(d) * hi_frac)
            _, t = simulate(d, rsi, sl, rr, trend, lo=lo, hi=hi, mode=mode, lookback=lookback, cfg=cfg)
            per.append(stats(t))
        n = len(per)
        rows.append((params, {
            "return_pct": sum(p["return_pct"] for p in per) / n,
            "profitable": sum(p["return_pct"] > 0 for p in per),
            "trades": sum(p["trades"] for p in per),
            "win_pct": sum(p["win_pct"] for p in per) / n,
            "max_dd_pct": max(p["max_dd_pct"] for p in per),
        }))
    return rows


@dataclass(frozen=True)
class WindowResult:
    """One walk-forward window: parameters tuned on the train slice, scored on the following test slice."""

    train: tuple[float, float]          # (start, end) as fractions of each symbol's history
    test: tuple[float, float]
    params: Params
    train_return_pct: float
    test_stats: dict[str, float]


def walk_forward(data: dict[str, PreparedData], mode: str = "pullback", train_frac: float = 0.5,
                 test_frac: float = 0.1, grid: Iterable[Params] | None = None, min_trades: int = 10,
                 lookback: int = 20, cfg: BacktestConfig | None = None) -> list[WindowResult]:
    """Rolling walk-forward test.

    For each window the best parameter set (by average train return, among sets with at least
    ``min_trades`` trades, so a lucky one-trade set cannot win) is applied, unchanged, to the next
    ``test_frac`` of history. The window then moves forward by ``test_frac``. Only the test slices are
    out-of-sample, and they never overlap, so concatenating them gives an honest equity story.
    """
    grid = list(grid) if grid is not None else grid_for(mode)
    results: list[WindowResult] = []
    eps = 1e-9
    start = 0.0
    while start + train_frac + test_frac <= 1.0 + eps:
        tr = (start, start + train_frac)
        te = (tr[1], min(1.0, tr[1] + test_frac))
        trained = [r for r in run_grid(data, tr[0], tr[1], grid, mode, lookback, cfg)
                   if r[1]["trades"] >= min_trades]
        if trained:
            params, train_stats = max(trained, key=lambda r: r[1]["return_pct"])
            (_, test_stats), = run_grid(data, te[0], te[1], [params], mode, lookback, cfg)
            results.append(WindowResult(tr, te, params, train_stats["return_pct"], test_stats))
        start += test_frac
    return results
