"""Backtest CLI.

    python backtest.py [SYMBOL ...]                          # 1h, tune on first 70%, test on last 30%
    python backtest.py --tf 4h --days 1500 BTC/USDT          # longer history on a higher timeframe
    python backtest.py --tf 4h --days 1500 --walk-forward    # rolling walk-forward (stricter)

History is downloaded from Bitget and cached in ``data_<symbol>_<tf>.csv``. The simulation itself
lives in ``src/backtester.py``.
"""
from __future__ import annotations

import argparse
import os
import time

import ccxt
import pandas as pd

from src.backtester import PreparedData, grid_for, run_grid, walk_forward
from src.signals import add_indicators, to_frame

SPLIT = 0.7
DEFAULT_SYMBOLS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "BNB/USDT", "DOGE/USDT"]
MODES = ("pullback", "sweep", "either")


def fetch(symbol: str, timeframe: str = "1h", days: int = 365) -> list[list[float]]:
    """OHLCV history for ``symbol``, cached in ``data_<symbol>_<tf>.csv``."""
    cache = f"data_{symbol.replace('/', '')}_{timeframe}.csv"
    if os.path.exists(cache):
        return pd.read_csv(cache).values.tolist()
    ex = ccxt.bitget({"timeout": 30000})
    step_ms = ex.parse_timeframe(timeframe) * 1000
    since, rows = ex.milliseconds() - days * 86_400_000, []
    while since < ex.milliseconds():
        for attempt in range(5):
            try:
                batch = ex.fetch_ohlcv(symbol, timeframe, since=since, limit=200)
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


def load(symbols: list[str], timeframe: str, days: int) -> dict[str, PreparedData]:
    data = {s: PreparedData(add_indicators(to_frame(fetch(s, timeframe, days), drop_unfinished=False)))
            for s in symbols}
    for s, d in data.items():
        print(s, len(d), "candles", d.df.timestamp.iloc[0].date(), "->", d.df.timestamp.iloc[-1].date())
    return data


def run_split(data: dict[str, PreparedData]) -> None:
    """Single train/test split for each entry mode."""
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


def run_walk_forward(data: dict[str, PreparedData], train_frac: float, test_frac: float) -> None:
    """Rolling walk-forward for each entry mode: every test window uses parameters tuned only on earlier data."""
    print(f"\nWALK-FORWARD: train {train_frac:.0%} of history, test the next {test_frac:.0%}, roll forward")
    for mode in MODES:
        results = walk_forward(data, mode, train_frac, test_frac)
        print(f"\n[{mode}]  window       params(rsi,slATR,rr,trend)   train%   TEST%  trades  worst_dd%")
        growth, total_trades, positive = 1.0, 0.0, 0
        for r in results:
            t = r.test_stats
            growth *= 1 + t["return_pct"] / 100
            total_trades += t["trades"]
            positive += t["return_pct"] > 0
            print(f"  {r.test[0]:4.0%}-{r.test[1]:4.0%}  {r.params!s:28} {r.train_return_pct:8.1f} {t['return_pct']:7.1f} "
                  f"{t['trades']:6} {t['max_dd_pct']:9.1f}")
        if results:
            print(f"  => out-of-sample compounded {100 * (growth - 1):+.1f}% | positive windows {positive}/{len(results)} "
                  f"| {total_trades:.0f} trades")
        else:
            print("  => no window had enough trades to tune on")
    print("\nOnly the TEST columns are out-of-sample. Judge a mode by compounded return, positive windows,"
          " trade count and drawdown together.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("symbols", nargs="*", default=DEFAULT_SYMBOLS)
    ap.add_argument("--tf", default="1h", help="candle timeframe (default 1h)")
    ap.add_argument("--days", type=int, default=365, help="days of history to download (default 365)")
    ap.add_argument("--walk-forward", action="store_true", help="rolling walk-forward instead of one split")
    ap.add_argument("--train", type=float, default=0.5, help="walk-forward train share of history")
    ap.add_argument("--test", type=float, default=0.1, help="walk-forward test share of history")
    args = ap.parse_args()
    data = load(args.symbols, args.tf, args.days)
    if args.walk_forward:
        run_walk_forward(data, args.train, args.test)
    else:
        run_split(data)


if __name__ == "__main__":
    main()
