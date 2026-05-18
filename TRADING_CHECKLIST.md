# Trading Checklist and Risk Disclosure

Read this before changing strategy settings and **before ever setting `DRY_RUN=false`**.
Tick the boxes honestly. If a box is unchecked, you are not ready for real money.

## 1. Disclosure (plain language)
- This software is an experiment, not financial advice. It comes with no warranty.
- **Most retail trading loses money.** Real edges are rare and tend to fade once others find them.
- Crypto is volatile, trades 24/7, and exchanges can fail, halt withdrawals or be hacked. Never keep more on an exchange than you can afford to lose.
- Bugs, API outages, bad data and slippage can cause losses that a backtest never shows.
- **Current evidence in this repo is negative:** in rolling walk-forward tests on about 4 years of 4h data and 5 years of daily data across 6 coins, every entry mode lost money out of sample (for example pullback -18% on 4h; see the README table). Treat the bot as a research and paper-trading tool until that changes.
- Only risk money you can lose entirely. Do not borrow. Do not use leverage with this bot.

## 2. Gates before going live (all must be true)
- [ ] Backtest covers **at least 2-3 years** and several market regimes (bull, bear, range, a crash), not one season.
- [ ] Tested on **several coins**, not just the one that looked good.
- [ ] **Out-of-sample** result (last 30% of data, or walk-forward) is positive **after fees and slippage**.
- [ ] At least **100 out-of-sample trades**. Fewer than that is mostly noise.
- [ ] Results are **stable across neighbouring parameters** (not one lucky setting). You tried N variants, so discount the best one.
- [ ] Max backtest drawdown is one you could stomach, then add a margin, because live drawdown will exceed the backtest.
- [ ] **Paper traded for at least 4 weeks** with `DRY_RUN=true`, and the paper results roughly match the backtest.
- [ ] API key has **Read + Trade only. No Withdraw permission.** IP-restricted if the exchange allows.
- [ ] You have set `I_ACCEPT_RISK=true` on purpose (the bot refuses live mode otherwise).
- [ ] Start with an amount you can lose entirely, then scale only after months, not days.

## 3. Risk rules (what the bot enforces, and the setting)
| Rule | Setting | Default |
|---|---|---|
| Risk per trade as % of equity, sized from the stop distance | `RISK_PER_TRADE` | 1% |
| Hard cap on capital in one trade | `ORDER_FRACTION` | 95% |
| ATR-based stop-loss and take-profit on every trade | `SL_ATR`, `RR` | 1.5, 2.0 |
| Daily loss limit (no new entries) | `DAILY_LOSS_PCT` | 15% |
| Weekly loss limit (no new entries) | `WEEKLY_LOSS_PCT` | 25% |
| Pause after N losing trades in a row | `MAX_CONSEC_LOSSES`, `PAUSE_HOURS` | 4, 24h |
| Equity-floor kill switch (closes and halts) | `EQUITY_FLOOR` | 8 USDT |
| No averaging down | built in | on |
| Optional trailing stop | `TRAILING_STOP`, `TRAIL_TRIGGER_R` | off, 1.0R |

Principles behind these:
- A 50% loss needs a 100% gain to recover, so control drawdown before chasing return.
- Define the stop before entry and never widen it.
- Correlated coins (BTC, ETH, SOL) behave like one position. The bot trades one symbol at a time on purpose.
- No leverage until a verified, stable edge exists. Liquidation is how accounts die.

## 4. Math to check on every strategy
- **Expectancy per trade** = win% x average win - loss% x average loss. Must be positive **after costs**.
- **Break-even win rate** = 1 / (1 + RR). At RR 2 you need more than 33% before costs.
- **Costs:** round trip is about `2 x (fee + slippage)`. The bot skips trades whose target is under `MIN_EDGE_COST_MULT` (3) times that cost.
- Look at profit factor, max drawdown, win rate and trade count together, never return alone.
- **Overfitting:** the more parameter sets you try, the more the best one is luck. Prefer simple rules and wide, stable parameter zones.
- **No look-ahead:** signals use only closed candles (the forming candle is dropped).

## 5. Regime and fundamentals (manual, not automated)
The bot only sees price, volatility and the Fear and Greed index. Check these yourself before enabling or resuming:
- [ ] Macro: rates, dollar index, liquidity, upcoming CPI / FOMC. Stand aside or widen stops around major events.
- [ ] Crypto: funding rates and open interest (crowded longs?), ETF flows, stablecoin supply, Bitcoin dominance, token unlocks, regulation news.
- [ ] Regime: trending or ranging? A trend-pullback rule does poorly in chop. The 200 EMA filter and ATR band (`MIN_ATR_PCT`, `MAX_ATR_PCT`) are only crude guards.
- Use fundamentals for **direction and regime**, not for exact entries.

## 6. ICT / SMC concepts: how to treat them
- Liquidity sweeps, order blocks, fair value gaps, BOS/CHoCH, premium/discount and kill zones are mostly **discretionary** and defined differently by different teachers. Public evidence for them is thin and full of cherry-picked charts.
- The honest approach is to turn **one idea at a time** into exact rules, backtest it with costs on unseen data, and keep it only if it survives.
- Implemented (spot bot): **liquidity sweep and reclaim** (`ENTRY_MODE=sweep`). A wick breaks below the lowest low of the previous N candles, the candle closes back above that level and is green.
- Implemented (futures research, `src/research/smc.py`): swing structure, BOS/CHoCH, displacement, **order blocks, fair value gaps, liquidity sweep + MSS, OB+FVG confluence, premium/discount and kill zones**, all with exact causal definitions. See FUTURES_PLAN.md section 8.
- **Result: all four ICT/SMC strategies lost money out of sample on 15m and 1h across 8 coins, even with optimistic maker fees (combined -8.1% on 15m, -4.7% on 1h).** They are not approved for live use.
- Result so far: it **did not beat the pullback rule** in the BTC out-of-sample test. Default stays `ENTRY_MODE=pullback`. Re-test on more coins and years before trusting any mode.
- Not implemented: higher-timeframe bias, news/event context, discretionary selectivity.

## 7. Execution and operations
- [ ] Use limit orders where possible. The bot uses market orders, so slippage is real, especially on thin coins.
- [ ] Check order-book depth and spread before trading a new symbol.
- [ ] The bot reconciles the position with the exchange on restart, handles partial fills, and retries network errors with back-off.
- [ ] Monitor logs (`bot.log`), the journal (`trades.csv`) and Telegram alerts. Use `/pnl`, `/status`, `/halt`.
- [ ] Know how to stop it: `/halt` on Telegram or Ctrl+C. An open position keeps its stop and target stored in `state.json`.
- [ ] Keep the machine online and the clock correct. If the bot is down, it cannot honour stops.

## 8. Process and psychology
- [ ] Review `trades.csv` weekly. Look for patterns (overtrading, moved stops, trading after losses).
- [ ] Do not change parameters after a loss streak because of feelings. Change them only after fresh out-of-sample evidence.
- [ ] Judge the system over a large sample of trades, never one trade or one week.
- [ ] If the bot pauses after losses (`paused after losses`) or hits a loss limit, **review first**, then resume.

## 9. Known limitations of this bot
- **No exchange-side stop orders.** Stops and targets are checked by the bot every 5 s while a trade is open. If the bot or the machine is down, nothing protects the position. Bitget spot has no stop-loss order type in ccxt (only swap does); spot needs trigger (plan) orders, and their cancel/fill behaviour has not been verified against the real exchange, so it was deliberately not shipped. Do not run live unattended.
- No websocket price feed; prices are polled over REST.
- Single symbol, spot, long-only, hourly candles.
- Market orders only; no order-book awareness.
- Fundamentals, news and macro are not modelled.
- Backtest is a simplification: fixed slippage, one fill model, no funding, no exchange outages.
- Current out-of-sample results are negative. **Do not assume it will make money.**
