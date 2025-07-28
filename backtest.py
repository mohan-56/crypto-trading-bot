"""Backtest CLI: ``python backtest.py [SYMBOL ...]``.

Downloads (and caches) hourly history from Bitget, then for each entry mode tunes parameters on the
first 70% of the data and reports results on the unseen last 30%. The simulation itself lives in
``src/backtester.py``.
"""
from __future__ import annotations

import os
import sys
import time

import ccxt
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.backtester import PreparedData, grid_for, run_grid  # noqa: E402
from src.signals import add_indicators, to_frame  # noqa: E402

TIMEFRAME, DAYS, SPLIT = "1h", 365, 0.7
DEFAULT_SYMBOLS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "BNB/USDT", "DOGE/USDT"]
MODES = ("pullback", "sweep", "either")


def fetch(symbol: str) -> list[list[float]]:
    """OHLCV history for ``symbol``, cached in ``data_<symbol>_<tf>.csv``."""
    cache = f"data_{symbol.replace('/', '')}_{TIMEFRAME}.csv"
    if os.path.exists(cache):
        return pd.read_csv(cache).values.tolist()
    ex = ccxt.bitget({"timeout": 30000})
    step_ms = ex.parse_timeframe(TIMEFRAME) * 1000
    since, rows = ex.milliseconds() - DAYS * 86_400_000, []
    while since < ex.milliseconds():
        for attempt in range(5):
            try:
                batch = ex.fetch_ohlcv(symbol, TIMEFRAME, since=since, limit=200)
                break
            except ccxt.NetworkError:
                time.sleep(2 * (attempt + 1))
        else:
            raise RuntimeError(f"giving up on {symbol}")
        if not batch:
            break
        rows += batch
        since = batch[-1][0] + step_ms
        time.sleep(0.12)
    rows = [list(r) for r in {r[0]: r for r in rows}.values()]
    pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v"]).to_csv(cache, index=False)
    return rows


def show(title: str, rows, n_symbols: int) -> None:
    print(f"\n{title}\nrsi  slATR rr trend |  avg_ret%  profitable  trades  win%  worst_dd%")
    for (rsi, sl, rr, trend), m in rows:
        print(f"{rsi:3} {sl:5} {rr:3} {str(trend):5} | {m['return_pct']:8.1f} {m['profitable']:7}/{n_symbols} "
              f"{m['trades']:7} {m['win_pct']:5.1f} {m['max_dd_pct']:9.1f}")


def main(symbols: list[str]) -> None:
    data = {s: PreparedData(add_indicators(to_frame(fetch(s), drop_unfinished=False))) for s in symbols}
    for s, d in data.items():
        print(s, len(d), "candles", d.df.timestamp.iloc[0].date(), "->", d.df.timestamp.iloc[-1].date())
    summary = []
    for mode in MODES:
        grid = grid_for(mode)
        train = sorted(run_grid(data, 0.0, SPLIT, grid, mode), key=lambda r: -r[1]["return_pct"])
        show(f"[{mode}] TRAIN (first 70%) - top 3 parameter sets", train[:3], len(data))
        test = run_grid(data, SPLIT, 1.0, [p for p, _ in train[:3]], mode)
        show(f"[{mode}] TEST (last 30%, unseen) - same 3 sets", test, len(data))
        summary.append((mode, sum(m["return_pct"] for _, m in test) / len(test),
                        sum(m["trades"] for _, m in test)))
    print("\nOut-of-sample average return of each entry mode (costs, filters and risk sizing included):")
    for mode, avg, n in summary:
        print(f"  {mode:9} {avg:7.1f}%   ({n} trades across the 3 sets)")
    print("A mode is only worth using if it is positive here, across several coins, over several years.")


if __name__ == "__main__":
    main(sys.argv[1:] or DEFAULT_SYMBOLS)
