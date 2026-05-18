# Crypto Trading Bot (v1.1)

Spot trading bot for Bitget (CCXT). **Paper trading is the default.** Real orders are placed only if you set `DRY_RUN=false`.

## Risk disclosure
This is an experiment, not financial advice. Most retail trading loses money, and **the backtests in this repo are currently negative out of sample**. Live mode refuses to start unless `I_ACCEPT_RISK=true` is set. Read **[TRADING_CHECKLIST.md](TRADING_CHECKLIST.md)** (gates before going live, risk rules, math, regime and fundamentals checks, ICT/SMC notes, known limitations) before changing settings or trading real money.

## What changed in v1.1
- **Fixed:** the bot could never sell (DCA overwrote every signal, and the sell check compared BTC to USDT).
- **Fixed:** position and balances are now read from the exchange and persisted in `state.json`, so restarts are safe.
- **Fixed:** real fill price and fees are used; unfinished candles are no longer used for indicators.
- **Security:** Telegram commands are accepted only from `TELEGRAM_CHAT_ID`; the old `/trade` command that placed orders on request is gone.
- **Risk:** ATR-based stop-loss and take-profit on every trade, no averaging down, daily loss limit, equity-floor kill switch (default 8 USDT).
- **Strategy:** trend-pullback (price above 200 EMA, RSI dip, green confirmation candle). The Fear & Greed index replaces NewsAPI/TextBlob sentiment and acts only as a veto.
- **`backtest.py`** runs the exact signal code on Bitget history.

## Latest updates
- **Tests:** `python -m unittest discover -s tests -t .` (98 tests: signals, risk, strategy flow, exchange, journal, state, backtester equivalence).
- **Fast backtester:** list-based engine with cached signals, about 4000x faster than the first version and verified to give identical trades. A full 3-mode train/test run takes seconds.
- **Walk-forward testing:** `python backtest.py --tf 4h --days 1500 --walk-forward` (rolling train/test windows on years of data).
- **Faster stop checks:** polls every `POSITION_CHECK_INTERVAL` (5 s) while a trade is open, and live balance reads are cached for `BALANCE_CACHE_SECONDS`.
- **Type checking:** `mypy` is clean and runs in CI next to `ruff`.
- **Backtester:** exits are checked on the entry candle, and it reports drawdown and win rate. Parameters are tuned on the first 70% of history and judged on the unseen last 30%.
- **Efficiency:** candles are downloaded once per hour, not every 30 s.
- **Journal and logs:** closed trades go to `trades.csv` (net of fees), logs go to a rotating `bot.log`, and Telegram has `/pnl`.
- **Hardening:** Fear & Greed API back-off, non-owner Telegram chats are ignored silently, partial live fills are handled, and `.env.example` lists the variables.
- **Risk-based sizing:** each trade risks `RISK_PER_TRADE` (1%) of equity, sized from the stop distance.
- **Filters:** skip entries when the target is not at least 3x the round-trip cost, or when ATR is outside a sane band.
- **Loss limits:** weekly limit, and a 24 h pause after 4 losing trades in a row.
- **Liquidity-sweep entry (experimental):** `ENTRY_MODE=sweep|either|both` (default `pullback`). It did not beat the default in testing.
- **Live-mode gate:** `DRY_RUN=false` also needs `I_ACCEPT_RISK=true`.
- **Trailing stop (optional, off by default):** `TRAILING_STOP=true`, `TRAIL_TRIGGER_R=1.0`.

## Honest status
Walk-forward results (parameters tuned only on earlier data, then applied to the next unseen slice; 6 coins, 0.1% fees + slippage, risk sizing and filters on):

| Data | Mode | Out-of-sample compounded | Positive windows | Trades |
|---|---|---|---|---|
| 4h, ~4 years (2022-10 to 2026-12) | pullback | -18.0% | 2/5 | 371 |
| 4h, ~4 years | sweep | -7.0% | 2/5 | 406 |
| 4h, ~4 years | either | -10.2% | 2/5 | 477 |
| 1d, ~5 years | pullback | -2.7% | 1/4 | 114 |
| 1d, ~5 years | sweep | -2.3% | 0/4 | 21 |
| 1d, ~5 years | either | -2.9% | 1/4 | 157 |

Reproduce: `python backtest.py --tf 4h --days 1500 --walk-forward` and `python backtest.py --tf 1d --days 2000 --walk-forward --train 0.5 --test 0.125`.
In every window the tuning step picked settings that looked profitable in training and then lost or barely broke even on unseen data, which is the signature of overfitting, not of an edge.

Earlier single-split test: backtest on ~283 days of 1h data (BTC, ETH, SOL, XRP, BNB, DOGE; 0.1% fees + slippage) **lost money for every parameter set tested**. The trend filter reduces losses mostly by trading rarely. Do not use real money until a backtest and weeks of paper trading show a profit.

## Futures research (long and short perpetuals)
See **[FUTURES_PLAN.md](FUTURES_PLAN.md)** for the phased plan, the futures risk framework and the results so far. `python research.py --tf 4h --days 1500` runs five strategies through a walk-forward test with leverage, liquidation, funding and costs, then combines them into a portfolio. It includes ICT/SMC strategies (order blocks, FVG, liquidity sweep + MSS, kill zones; `--smc`, 15m and 1h). **No strategy has passed the gate yet, including all four ICT/SMC strategies**; there is no futures trading bot, only the research framework.

## Project layout
```
config/config.py     all tunables, read from environment variables
src/main.py          entry point and main loop        (python -m src)
src/strategy.py      one trading cycle: manage position or look for an entry
src/signals.py       pure indicator and signal functions (shared with the backtester)
src/exchange.py      Exchange interface, PaperExchange, LiveExchange
src/risk.py          RiskGuard: loss limits, loss-streak pause, kill switch
src/position.py      Position dataclass (stop, target, trailing high)
src/state.py         atomic JSON state, written only when it changed
src/journal.py       trades.csv and the /pnl summary
src/safety.py        refuses live mode without I_ACCEPT_RISK=true
src/backtester.py    fast simulation engine, parameter grid, stats
backtest.py          backtest CLI (data download, train/test report)
tests/               unit tests (python -m unittest discover -s tests -t .)
```
Development: `pip install -r requirements-dev.txt`, then `ruff check .` and the test command above (CI runs both).

## Setup
```bash
pip install -r requirements.txt
```
Set environment variables (never commit keys; use a key with Read + Trade permission only, no Withdraw):
`BITGET_API_KEY`, `BITGET_SECRET_KEY`, `BITGET_API_PASSWORD`, optional `BOT_KEY` + `TELEGRAM_CHAT_ID`.
Tunables (all optional): `SYMBOL`, `RSI_BUY`, `SL_ATR`, `RR`, `EQUITY_FLOOR`, `DAILY_LOSS_PCT`, `WEEKLY_LOSS_PCT`, `RISK_PER_TRADE`, `ENTRY_MODE`, `DRY_RUN`. See `config/config.py` and the table in TRADING_CHECKLIST.md.

## Run
```bash
python backtest.py            # evaluate the strategy
python -m src                 # paper trading (default)
I_ACCEPT_RISK=true DRY_RUN=false python -m src   # LIVE - only after TRADING_CHECKLIST.md is satisfied
```
Telegram commands (owner only): `/status`, `/balance`, `/pnl`, `/halt`, `/resume`.
