"""Futures strategy research CLI (see FUTURES_PLAN.md).

    python research.py --tf 4h --days 1500                 # all strategies, walk-forward, portfolio
    python research.py --tf 1d --days 2000 BTC ETH SOL
    python research.py --strategies donchian tsmom
    python research.py --tf 15m --days 730 --smc           # ICT / SMC strategies on 15-minute candles
    python research.py --tf 15m --days 730 --smc --costs maker

For every strategy the parameters are tuned only on earlier data and then applied to the next unseen
slice (rolling walk-forward). Reported numbers are out-of-sample, after fees, slippage and funding.
"""
from __future__ import annotations

import argparse

import pandas as pd

from src.research.data import DEFAULT_SYMBOLS, FuturesData, fetch_swap
from src.research.engine import FuturesConfig
from src.research.evaluate import WalkForward, performance, portfolio_curve, sleeve_curve, walk_forward
from src.research.smc import SMC_STRATEGIES
from src.research.strategies import STRATEGIES

BAR_HOURS = {"15m": 0.25, "1h": 1.0, "4h": 4.0, "1d": 24.0}
CATALOG = {**STRATEGIES, **SMC_STRATEGIES}
COSTS = {                       # taker = market orders; maker = idealised limit-order fills (optimistic)
    "taker": {"fee": 0.0006, "slippage": 0.0003},
    "maker": {"fee": 0.0002, "slippage": 0.0001},
}


def load(symbols: list[str], timeframe: str, days: int) -> dict[str, FuturesData]:
    markets = {s: FuturesData(fetch_swap(s, timeframe, days)) for s in symbols}
    for s, d in markets.items():
        t0 = pd.Timestamp(d.ts[0], unit="ms").date()
        t1 = pd.Timestamp(d.ts[-1], unit="ms").date()
        print(f"{s:5} {len(d):5} candles {t0} -> {t1}")
    return markets


def report(wf: WalkForward) -> None:
    print(f"\n[{wf.strategy}]  window        chosen params                      train%   TEST%  trades  worst_dd%")
    for w in wf.windows:
        a, b = w["test"]
        print(f"  {a:4.0%}-{b:4.0%}   {w['params']!s:34} {w['train_pct']:7.1f} {w['test_pct']:7.1f} "
              f"{w['trades']:6.0f} {w['dd_pct']:9.1f}")
    s = wf.summary()
    pos = sum(w["test_pct"] > 0 for w in wf.windows)
    print(f"  => OOS avg return {s['return_pct']:+.1f}% | positive windows {pos}/{len(wf.windows)} | "
          f"{s['trades']:.0f} trades | win {s['win_pct']:.0f}% | profit factor {s['profit_factor']:.2f} | "
          f"worst dd {s['max_dd_pct']:.1f}% | profitable markets {s['profitable']:.0f}/{len(wf.oos_trades)}")


def portfolio_report(results: list[WalkForward], markets: dict[str, FuturesData], train_frac: float) -> None:
    first = min(markets.values(), key=lambda d: d.ts[int(len(d) * train_frac)])
    start = pd.Timestamp(first.ts[int(len(first) * train_frac)], unit="ms").normalize()
    end = max(pd.Timestamp(d.ts[-1], unit="ms").normalize() for d in markets.values())
    index = pd.date_range(start, end, freq="D")
    per_strategy: dict[str, pd.Series] = {}
    all_sleeves: dict[str, pd.Series] = {}
    for wf in results:
        sleeves = {f"{wf.strategy}:{sym}": sleeve_curve(tr, markets[sym].ts, index)
                   for sym, tr in wf.oos_trades.items()}
        all_sleeves.update(sleeves)
        per_strategy[wf.strategy] = portfolio_curve(sleeves)
    print(f"\nPORTFOLIO (out-of-sample {start.date()} -> {end.date()}, equal weight, daily rebalanced)")
    print("  strategy          total%   maxDD%  sharpe")
    for name, curve in per_strategy.items():
        p = performance(curve)
        print(f"  {name:16} {p['total_return_pct']:7.1f} {p['max_dd_pct']:8.1f} {p['sharpe']:7.2f}")
    combo = portfolio_curve(all_sleeves)
    p = performance(combo)
    print(f"  {'ALL COMBINED':16} {p['total_return_pct']:7.1f} {p['max_dd_pct']:8.1f} {p['sharpe']:7.2f}")
    if len(per_strategy) > 1:
        corr = pd.DataFrame(per_strategy).pct_change().corr().round(2)
        print("\nDaily-return correlation between strategies (low = good diversification):")
        print(corr.to_string())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("symbols", nargs="*", default=DEFAULT_SYMBOLS, help="base coins, e.g. BTC ETH")
    ap.add_argument("--tf", default="4h", choices=list(BAR_HOURS))
    ap.add_argument("--days", type=int, default=1500)
    ap.add_argument("--strategies", nargs="*", help=f"any of: {', '.join(CATALOG)}")
    ap.add_argument("--smc", action="store_true", help="run only the ICT/SMC strategies")
    ap.add_argument("--costs", choices=list(COSTS), default="taker", help="fee/slippage scenario")
    ap.add_argument("--min-sl", type=float, default=None, help="minimum stop distance as a fraction of price")
    ap.add_argument("--train", type=float, default=0.5)
    ap.add_argument("--test", type=float, default=0.1)
    ap.add_argument("--min-trades", type=int, default=15)
    ap.add_argument("--risk", type=float, default=0.0075, help="risk per trade as a fraction of equity")
    ap.add_argument("--max-leverage", type=float, default=3.0)
    args = ap.parse_args()

    names = args.strategies or list(SMC_STRATEGIES if args.smc else STRATEGIES)
    min_sl = args.min_sl if args.min_sl is not None else (0.002 if args.tf in ("15m", "1h") else 0.005)
    cfg = FuturesConfig(bar_hours=BAR_HOURS[args.tf], risk_per_trade=args.risk, max_leverage=args.max_leverage,
                        min_sl_pct=min_sl, **COSTS[args.costs])
    markets = load(args.symbols, args.tf, args.days)
    print(f"\nCosts: fee {cfg.fee:.2%}/side, slippage {cfg.slippage:.2%}/side, funding {cfg.funding_per_8h:.3%}/8h "
          f"(both sides). Risk {cfg.risk_per_trade:.2%}/trade, max leverage {cfg.max_leverage:g}x, isolated margin.")
    results = []
    for name in names:
        wf = walk_forward(CATALOG[name], markets, cfg, args.train, args.test, args.min_trades)
        report(wf)
        results.append(wf)
    portfolio_report(results, markets, args.train)
    print("\nOnly out-of-sample numbers are shown. A strategy is worth keeping only if it is positive across"
          " windows, markets and years, with an acceptable drawdown.")


if __name__ == "__main__":
    main()
