# backtest.py  --  python backtest.py [SYMBOL ...]
"""Walk-forward style backtest of the exact signal code the bot uses (spot, long-only)."""
import sys, os, time, itertools
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ccxt, pandas as pd
from src.signals import to_frame, add_indicators, entry_series, exit_levels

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


def simulate(df, rsi_buy, sl_atr, rr, trend=True, start=15.0):
    df = add_indicators(df)
    sig = entry_series(df, rsi_buy=rsi_buy, trend_filter=trend)
    eq, pos, trades = start, None, []
    for i in range(1, len(df)):
        r = df.iloc[i]
        if pos:                                            # manage open trade (SL first if both)
            hit_sl, hit_tp = r.low <= pos["sl"], r.high >= pos["tp"]
            if hit_sl or hit_tp:
                px = (pos["sl"] if hit_sl else pos["tp"]) * (1 - SLIP)
                eq += pos["qty"] * px * (1 - FEE) - pos["cost"]
                trades.append(eq)
                pos = None
        if pos is None and sig.iloc[i - 1]:                # signal on prior close -> enter at this open
            entry = r.open * (1 + SLIP)
            sl, tp = exit_levels(entry, df.atr.iloc[i - 1], sl_atr, rr)
            cost = eq * 0.95
            pos = {"qty": cost * (1 - FEE) / entry, "cost": cost, "sl": sl, "tp": tp}
    return eq, trades


if __name__ == "__main__":
    syms = sys.argv[1:] or DEFAULT
    data = {s: to_frame(fetch(s), drop_unfinished=False) for s in syms}
    for s, d in data.items():
        print(s, len(d), "candles", d.timestamp.iloc[0].date(), "->", d.timestamp.iloc[-1].date())
    print("\nrsi  slATR rr trend |  avg_return%  profitable_symbols  trades  win%")
    for rsi, sl, rr, tr in itertools.product([30, 40, 50], [1.5, 2.5], [1.5, 2.0, 3.0], [True, False]):
        rets, wins, n, prof = [], 0, 0, 0
        for s, d in data.items():
            eq, t = simulate(d, rsi, sl, rr, tr)
            rets.append((eq / 15 - 1) * 100); n += len(t)
            prof += eq > 15
            prev = 15.0
            for e in t:
                wins += e > prev; prev = e
        print(f"{rsi:3} {sl:5} {rr:3} {str(tr):5} | {sum(rets)/len(rets):9.1f} {prof:10}/{len(data)} {n:8} {100*wins/max(n,1):6.1f}")
