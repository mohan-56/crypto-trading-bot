# backtest.py  --  python backtest.py [SYMBOL ...]
"""Walk-forward style backtest of the exact signal code the bot uses (spot, long-only)."""
import sys, os, time, itertools
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ccxt, pandas as pd
from config import config as C
from src.signals import to_frame, add_indicators, entry_series, exit_levels, passes_cost_filter, position_size_usdt, volatility_ok

FEE, SLIP = 0.001, 0.0003          # Bitget spot taker 0.1% per side + slippage
TF, DAYS = "1h", 365
DEFAULT = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "BNB/USDT", "DOGE/USDT"]


def fetch(symbol):
    cache = f"data_{symbol.replace('/', '')}_{TF}.csv"
    if os.path.exists(cache):
        return pd.read_csv(cache).values.tolist()
    ex = ccxt.bitget({'timeout': 30000})
    ms = ex.parse_timeframe(TF) * 1000
    since, rows = ex.milliseconds() - DAYS * 86400000, []
    while since < ex.milliseconds():
        for attempt in range(5):
            try:
                b = ex.fetch_ohlcv(symbol, TF, since=since, limit=200); break
            except ccxt.NetworkError:
                time.sleep(2 * (attempt + 1))
        else:
            raise RuntimeError(f"giving up on {symbol}")
        if not b:
            break
        rows += b
        since = b[-1][0] + ms
        time.sleep(0.12)
    rows = [list(r) for r in {r[0]: r for r in rows}.values()]
    pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v"]).to_csv(cache, index=False)
    return rows


def simulate(df, rsi_buy, sl_atr, rr, trend=True, start=15.0, lo=1, hi=None, filters=True):
    """Long-only spot simulation over candles [lo, hi). Returns (final equity, equity after each trade).

    A signal on candle i-1's close enters at candle i's open, and candle i's own
    range is checked against SL/TP straight away (SL first when both are hit).
    Pass a frame that already has indicators to avoid recomputing them.
    """
    if "ema" not in df.columns:
        df = add_indicators(df)
    sig = entry_series(df, rsi_buy=rsi_buy, trend_filter=trend)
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


def stats(trades, start=15.0):
    """Summary of a list of post-trade equity values."""
    curve = [start] + list(trades)
    pnls = [b - a for a, b in zip(curve, curve[1:])]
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


def run_grid(data, lo_frac, hi_frac, grid):
    """Average stats per parameter set over all symbols for the slice [lo_frac, hi_frac) of each history."""
    rows = []
    for rsi, sl, rr, tr in grid:
        per = []
        for d in data.values():
            lo, hi = int(len(d) * lo_frac), int(len(d) * hi_frac)
            _, t = simulate(d, rsi, sl, rr, tr, lo=lo, hi=hi)
            per.append(stats(t))
        n = len(per)
        rows.append(((rsi, sl, rr, tr), {
            "return_pct": sum(p["return_pct"] for p in per) / n,
            "profitable": sum(p["return_pct"] > 0 for p in per),
            "trades": sum(p["trades"] for p in per),
            "win_pct": sum(p["win_pct"] for p in per) / n,
            "max_dd_pct": max(p["max_dd_pct"] for p in per),
        }))
    return rows


def show(title, rows, n_syms):
    print(f"\n{title}\nrsi  slATR rr trend |  avg_ret%  profitable  trades  win%  worst_dd%")
    for (rsi, sl, rr, tr), m in rows:
        print(f"{rsi:3} {sl:5} {rr:3} {str(tr):5} | {m['return_pct']:8.1f} {m['profitable']:7}/{n_syms} "
              f"{m['trades']:7} {m['win_pct']:5.1f} {m['max_dd_pct']:9.1f}")


if __name__ == "__main__":
    SPLIT = 0.7                     # tune on the first 70% of history, judge on the unseen last 30%
    syms = sys.argv[1:] or DEFAULT
    data = {s: add_indicators(to_frame(fetch(s), drop_unfinished=False)) for s in syms}
    for s, d in data.items():
        print(s, len(d), "candles", d.timestamp.iloc[0].date(), "->", d.timestamp.iloc[-1].date())
    grid = list(itertools.product([30, 40, 50], [1.5, 2.5], [1.5, 2.0, 3.0], [True, False]))
    train = sorted(run_grid(data, 0.0, SPLIT, grid), key=lambda r: -r[1]["return_pct"])
    show("TRAIN (first 70%) - top 5 parameter sets", train[:5], len(data))
    best = [p for p, _ in train[:5]]
    test = run_grid(data, SPLIT, 1.0, best)
    show("TEST (last 30%, unseen) - same 5 sets", test, len(data))
    avg = sum(m["return_pct"] for _, m in test) / len(test)
    print(f"\nAverage out-of-sample return of the top-5: {avg:.1f}%  "
          f"({'still unproven' if avg <= 0 else 'positive, but confirm with paper trading'})")
