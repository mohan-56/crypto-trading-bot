# Futures Multi-Strategy Plan

Goal: turn the spot, long-only bot into a **multi-strategy perpetual-futures system** that can go long and short, so it has a chance to earn in rising, falling and volatile markets, with professional risk management.

## 0. Honest framing
- **No system profits in every market.** "Profit in volatility" is not a promise; it is a design target. Shorting lets a strategy earn when prices fall, and several uncorrelated strategies smooth the equity curve. That improves odds. It does not guarantee profit.
- **Futures add risk that spot does not have:** leverage, liquidation, funding payments, and exchange or API failures. Losses can exceed what a spot trade could lose.
- **Our spot strategies had no edge** (walk-forward: all negative). So the first job is **research**: find which strategies, if any, survive honest out-of-sample tests with costs. We only build live trading for those.
- Wall Street desks do exactly this: many small, simple, uncorrelated strategies; strict risk budgets; heavy validation; small leverage; automatic loss limits.

## 1. How a professional multi-strategy desk works
1. **Several independent strategies** (trend, momentum, mean reversion, volatility breakout, carry...) on several markets. Each must have a reason to exist and pass out-of-sample tests.
2. **Risk budgeting.** Each strategy gets a slice of risk (for example equal risk, or inverse volatility), not equal capital.
3. **Portfolio-level risk.** Total open risk ("portfolio heat"), correlation limits, a maximum drawdown that cuts size or halts trading.
4. **Volatility-aware sizing.** Position size shrinks when markets are wild.
5. **Costs modelled honestly:** fees, slippage, funding.
6. **Validation before capital:** walk-forward tests, then paper trading, then tiny live size, then scale only on evidence.
7. **Monitoring and kill switches.**

## 2. Phases and gates

| Phase | What | Gate to move on |
|---|---|---|
| **A. Research framework** (this branch) | Long/short futures backtester with leverage, fees, slippage, funding and liquidation; a strategy catalog; portfolio combiner; walk-forward per strategy | Built, tested, results documented |
| **B. Select strategies** | Keep only strategies with positive out-of-sample results across several coins and years, stable across nearby parameters. Drop the rest (do not tune them into shape). | At least one strategy passes; combined portfolio drawdown acceptable |
| **C. Futures paper bot** | Multi-strategy runner: signals, portfolio risk manager, simulated perpetual fills, journal, alerts. No real orders. | 4+ weeks paper results close to backtest |
| **D. Live, tiny size** | Real perpetual orders, isolated margin, low leverage, **exchange-side stop orders verified with tiny real orders first**, position reconciliation, live kill switch | Weeks of live results close to paper; no operational incidents |
| **E. Scale** | Increase size slowly, add markets and strategies | Continuous evidence |

We are at **Phase A**. Phases C-E are intentionally not started until B produces something worth running.

## 3. Strategy catalog (Phase A candidates)
Chosen to be simple (few parameters, less overfitting) and different from each other:

| # | Strategy | Idea | Works in | Weak in |
|---|---|---|---|---|
| 1 | **Donchian trend** | Go long on a break above the N-bar high, short on a break below the N-bar low; ATR stop | Strong trends | Choppy ranges |
| 2 | **EMA trend** | Long when fast EMA > slow EMA, short when below | Trends | Whipsaws |
| 3 | **Time-series momentum** | Long if the past N-bar return is positive, short if negative | Persistent moves | Sharp reversals |
| 4 | **Mean reversion (range only)** | Fade RSI extremes, only when ADX shows no trend | Ranges | Breakouts |
| 5 | **Volatility breakout** | After a volatility squeeze (tight Bollinger bands), trade the breakout direction | Expansion after quiet | False breakouts |

Later candidates: cross-sectional momentum (rank coins), funding-rate carry (needs funding history), liquidity-sweep reversals both ways, open-interest or basis signals.

## 4. Futures risk framework (applies to the engine now and to live later)
- **Margin mode:** isolated, so one position can never drain the whole account.
- **Leverage cap:** default 3x maximum, and position size comes from risk, not from leverage. Leverage is only the tool that lets a risk-sized position fit.
- **Risk per trade:** 0.5-1% of equity, from the stop distance.
- **Liquidation buffer:** the stop must be far inside the liquidation price. The engine simulates liquidation, and a trade whose stop would sit beyond a safe fraction of the liquidation distance is skipped.
- **Portfolio heat cap:** total risk across open positions at most about 3-4% of equity.
- **Loss limits:** daily, weekly and peak-to-trough drawdown limits that stop new trades; a hard kill switch.
- **Costs:** taker fees, slippage on both sides, and funding while holding (charged conservatively).
- **Live-only requirements (Phase D):** exchange-side stop orders confirmed to work, reconciliation of positions on restart, alerts if the bot is down, no unattended running until proven.

## 5. What is built on this branch (Phase A)
See the results section at the bottom of this file, which is updated with real numbers.
