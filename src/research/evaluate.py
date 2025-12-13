"""Evaluation tools: strategy runs, statistics, rolling walk-forward and a multi-strategy portfolio."""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import pandas as pd

from src.research.data import FuturesData
from src.research.engine import FuturesConfig, Trade, simulate_futures
from src.research.strategies import Params, Strategy

Trades = dict[str, list[Trade]]            # symbol -> trades


class Signals:
    """Per-market cache of a strategy's entry events, so a grid does not recompute shared work."""

    def __init__(self) -> None:
        self._cache: dict[tuple, tuple[list[int], list[int], list[float] | None]] = {}

    def get(self, strategy: Strategy, symbol: str, data: FuturesData, params: Params
            ) -> tuple[list[int], list[int], list[float] | None]:
        """``(signal bars, sides, stop prices or None)``. A strategy may return a Series of +1/-1/0 or a
        DataFrame with ``side`` and ``stop`` columns."""
        key_params = {k: v for k, v in params.items() if k not in strategy.rule_only}
        key = (strategy.name, symbol, tuple(sorted(key_params.items())))
        if key not in self._cache:
            ev = strategy.entries(data.df, **params)
            if isinstance(ev, pd.DataFrame):
                side, stops = ev["side"].to_numpy(), ev["stop"].to_numpy()
            else:
                side, stops = ev.to_numpy(), None
            idx = [int(i) for i in side.nonzero()[0]]
            self._cache[key] = (idx, [int(side[i]) for i in idx],
                                [float(stops[i]) for i in idx] if stops is not None else None)
        return self._cache[key]


def run_strategy(strategy: Strategy, params: Params, markets: dict[str, FuturesData], lo_frac: float,
                 hi_frac: float, cfg: FuturesConfig, signals: Signals | None = None) -> Trades:
    """Trades of one strategy/parameter set on each market, over a slice of each market's history."""
    signals = signals or Signals()
    rule = strategy.rule(params)
    out: Trades = {}
    for sym, d in markets.items():
        idx, side, stops = signals.get(strategy, sym, d, params)
        lo, hi = int(len(d) * lo_frac), int(len(d) * hi_frac)
        _, out[sym] = simulate_futures(d.open, d.high, d.low, d.close, d.atr, idx, side, rule, cfg, lo, hi,
                                       entry_stop=stops)
    return out


def compound(trades: Sequence[Trade]) -> float:
    """Total return of a trade list when each trade's result compounds on the previous equity."""
    g = 1.0
    for t in trades:
        g *= 1 + t.ret
    return g - 1


def max_drawdown(trades: Sequence[Trade]) -> float:
    peak = eq = 1.0
    dd = 0.0
    for t in trades:
        eq *= 1 + t.ret
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak)
    return dd


def summarize(trades_by_symbol: Trades) -> dict[str, float]:
    """Equal-weight view across markets: average compounded return, worst drawdown, trade statistics."""
    per = [list(t) for t in trades_by_symbol.values()]
    flat = [t for ts in per for t in ts]
    wins = [t.ret for t in flat if t.ret > 0]
    losses = [-t.ret for t in flat if t.ret < 0]
    return {
        "return_pct": 100 * sum(compound(ts) for ts in per) / max(len(per), 1),
        "trades": float(len(flat)),
        "win_pct": 100 * len(wins) / len(flat) if flat else 0.0,
        "profit_factor": sum(wins) / sum(losses) if losses else (math.inf if wins else 0.0),
        "max_dd_pct": 100 * max((max_drawdown(ts) for ts in per), default=0.0),
        "profitable": float(sum(compound(ts) > 0 for ts in per)),
    }


@dataclass
class WalkForward:
    """All out-of-sample windows of one strategy and the trades they produced."""

    strategy: str
    windows: list[dict]
    oos_trades: Trades

    def summary(self) -> dict[str, float]:
        return summarize(self.oos_trades)


def walk_forward(strategy: Strategy, markets: dict[str, FuturesData], cfg: FuturesConfig,
                 train_frac: float = 0.5, test_frac: float = 0.1, min_trades: int = 15) -> WalkForward:
    """Rolling walk-forward. For every window pick the parameter set with the best average train return
    (among sets with at least ``min_trades`` trades) and apply it, unchanged, to the next ``test_frac``."""
    signals = Signals()
    windows: list[dict] = []
    oos: Trades = {s: [] for s in markets}
    start, eps = 0.0, 1e-9
    while start + train_frac + test_frac <= 1.0 + eps:
        tr_end = start + train_frac
        te_end = min(1.0, tr_end + test_frac)
        scored = []
        for params in strategy.grid:
            s = summarize(run_strategy(strategy, params, markets, start, tr_end, cfg, signals))
            if s["trades"] >= min_trades:
                scored.append((s["return_pct"], params))
        if scored:
            train_ret, best = max(scored, key=lambda x: x[0])
            test_trades = run_strategy(strategy, best, markets, tr_end, te_end, cfg, signals)
            t = summarize(test_trades)
            windows.append({"test": (tr_end, te_end), "params": best, "train_pct": train_ret,
                            "test_pct": t["return_pct"], "trades": t["trades"], "dd_pct": t["max_dd_pct"]})
            for sym, ts in test_trades.items():
                oos[sym].extend(ts)
        start += test_frac
    return WalkForward(strategy.name, windows, oos)


# ---- portfolio -----------------------------------------------------------------------------------
def sleeve_curve(trades: Sequence[Trade], ts: Sequence[int], index: pd.DatetimeIndex) -> pd.Series:
    """Daily equity index (start 1.0) of one strategy/market sleeve, using the trades' exit times."""
    eq, points = 1.0, {}
    for t in sorted(trades, key=lambda t: t.exit_i):
        eq *= 1 + t.ret
        points[pd.Timestamp(ts[t.exit_i], unit="ms").normalize()] = eq
    s = pd.Series(points, dtype=float)
    s = s[~s.index.duplicated(keep="last")] if len(s) else s
    return s.reindex(index.union(s.index)).ffill().fillna(1.0).reindex(index)


def portfolio_curve(sleeves: dict[str, pd.Series]) -> pd.Series:
    """Equal-weight, daily-rebalanced portfolio of sleeve curves (start 1.0)."""
    df = pd.DataFrame(sleeves)
    return (1 + df.pct_change().fillna(0).mean(axis=1)).cumprod()


def performance(curve: pd.Series) -> dict[str, float]:
    daily = curve.pct_change().dropna()
    dd = (curve / curve.cummax() - 1).min()
    sharpe = daily.mean() / daily.std() * math.sqrt(365) if len(daily) > 2 and daily.std() > 0 else 0.0
    return {"total_return_pct": 100 * (curve.iloc[-1] - 1), "max_dd_pct": 100 * -dd, "sharpe": float(sharpe)}
