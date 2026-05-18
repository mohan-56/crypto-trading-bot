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
- `src/research/engine.py`: long/short perpetual simulator (isolated margin, leverage cap, liquidation, funding, fees, slippage, gap-through-stop fills, trailing stops, time stops).
- `src/research/strategies.py`: 5 strategies (Donchian trend, EMA trend, time-series momentum, range mean reversion, volatility-squeeze breakout).
- `src/research/evaluate.py`: rolling walk-forward per strategy, equal-weight portfolio combiner, drawdown / Sharpe / correlation.
- `research.py`: the CLI. `python research.py --tf 4h --days 1500`.
- 145 unit tests, including a check that no strategy peeks at future bars.

## 6. Results so far (Phase A, out of sample, after costs)
Setup: 8 Bitget perpetuals (BTC, ETH, SOL, XRP, BNB, DOGE, ADA, LINK), rolling walk-forward (tune on 50% of history, test on the next 10%, roll), taker fee 0.06%/side, slippage 0.03%/side, funding 0.01% per 8h charged to both sides, risk 0.75% per trade, max 3x leverage.

**4h candles, ~4 years of data (out-of-sample from Nov 2024):**

| Strategy | OOS return (avg per coin) | Profit factor | Trades | Positive windows | Worst drawdown |
|---|---|---|---|---|---|
| donchian | -0.7% | 0.99 | 1050 | 2/5 | 15.0% |
| ema_cross | -0.2% | 1.00 | 529 | 3/5 | 9.2% |
| tsmom | -1.9% | 0.93 | 799 | 2/5 | 13.1% |
| mean_reversion | +0.5% | 1.15 | 81 | 2/5 | 3.8% |
| vol_breakout | +0.1% | 1.01 | 838 | 3/5 | 12.8% |
| **All five combined** | **-0.3%** | - | - | - | **3.4%** (Sharpe -0.06) |

**Daily candles, ~5 years:** every strategy was zero or negative (combined -1.3%).

**What this tells us**
1. **No strategy has a usable edge at taker costs.** All are near break-even; the combined portfolio is -0.3% over about two years of unseen data.
2. **There is a small *gross* edge that costs consume.** With zero costs the same strategies show profit factors of 1.12-1.21 (returns +2% to +6%). Trading costs (fees, slippage, funding) are the whole difference.
3. **Cost sensitivity (4h, OOS avg return):**

| Strategy | Taker (base) | Maker 0.02% fee, 0.01% slippage | Maker, no funding |
|---|---|---|---|
| donchian | -0.7% | +1.3% | +3.0% |
| ema_cross | -0.2% | +0.8% | +1.7% |
| tsmom | -1.9% | +2.9% | +4.4% |
| mean_reversion | +0.5% | +0.7% | +0.8% |
| vol_breakout | +0.1% | +3.0% | +4.3% |

   Cheaper execution turns most strategies slightly positive, but these gains are small (about +1% to +3% over two years), well inside noise, and assume limit orders fill at those prices. Real limit orders miss fills, and the misses tend to be the winning trades. **Do not treat this as proven.**
4. **Diversification works as designed.** Mean reversion has about zero correlation with the trend strategies, and the combined drawdown (3.4%) is below most single strategies. The three trend strategies are highly correlated with each other (0.66-0.86), so they add little diversification to one another.
5. **Mean reversion looks best but has only 81 trades**, far below the 100-trade gate in TRADING_CHECKLIST.md, so it cannot be trusted yet.

**Verdict:** Phase B gate **not passed**. No strategy is ready for a paper or live futures bot. The infrastructure is ready to test new ideas quickly.

## 7. Next research steps (in order of expected value)
1. **Reduce costs per unit of edge:** fewer, higher-quality trades; a maker-order execution model with realistic fill rates; check Bitget VIP fee tiers.
2. **Real funding data** instead of the flat 0.01%/8h assumption (history only covers about a month via the API, so collect it going forward).
3. **Add genuinely different strategies:** cross-sectional momentum (rank coins and long the strongest, short the weakest), funding-rate carry, and basis or open-interest signals.
4. **More mean-reversion data:** more coins and a wider history to reach 100+ trades.
5. **Regime filter** so trend strategies stand aside in chop.
6. Only then, Phase C (futures paper bot) for whatever clears the gate.

## 8. ICT / SMC strategies (implemented and tested)
`src/research/smc.py` turns the main ICT/SMC concepts into exact, **causal** rules (a swing point is only known after `n` more bars close, so nothing looks ahead; a test appends future bars and checks no signal changes):

| Concept | Exact definition used |
|---|---|
| Swing high/low | fractal pivot, extreme of `n` bars each side, confirmed `n` bars later |
| BOS / CHoCH | close beyond the latest swing; continuation = BOS, against the trend = CHoCH; each swing breaks once |
| Displacement | breaking candle body >= `disp` x ATR |
| Order block | last opposite-coloured candle before the displacement leg; zone = its high-low |
| Fair value gap | `low[i] > high[i-2]` (bullish) with a displacement middle candle |
| Liquidity sweep + MSS | wick beyond a swing high/low that closes back inside, then a close beyond the opposite swing within `m` bars |
| Premium / discount | position inside the latest swing-low to swing-high range |
| Kill zones | London 07-10 and New York 12-15 UTC |

Strategies: `ob_retest`, `fvg_retest`, `sweep_mss` (turtle soup + MSS) and `ob_fvg_pd` (order block + FVG confluence from premium/discount). Stops go just beyond the structure level (order block edge or sweep extreme); targets are 2R or 3R; trades are capped at 24 h on 15m. The same strict walk-forward is used.

Run: `python research.py --tf 15m --days 730 --smc [--costs maker]` and `python research.py --tf 1h --days 1500 --smc`.

### Results (8 perpetuals, walk-forward, out-of-sample only)
| Timeframe | Costs | ob_retest | fvg_retest | sweep_mss | ob_fvg_pd | All combined |
|---|---|---|---|---|---|---|
| 15m (~2 yr, OOS ~11 months) | taker 0.06% + 0.03% slip | -17.3% | -30.2% | -6.8% | -7.5% | **-15.9%** |
| 15m | maker 0.02% + 0.01% slip | -8.7% | -10.6% | -5.8% | -6.3% | **-8.1%** |
| 1h (~4 yr, OOS ~2 yr) | taker | -5.5% | -6.3% | -8.7% | -3.7% | **-6.0%** |
| 1h | maker | -5.9% | -8.9% | -2.2% | -1.1% | **-4.7%** |

(Per-strategy figures are the average return per coin; the combined column is the equal-weight portfolio.)

**What this shows**
1. **No ICT/SMC strategy was profitable out of sample on 15m or 1h**, in any cost scenario, across 8 coins. Win rates were 26-36% against 2-3R targets, i.e. right around break-even before costs.
2. **Gross edge (zero costs, BTC/ETH/SOL, 15m):** order blocks profit factor 1.00, FVG 1.03, order block + FVG 1.10, sweep + MSS 1.17. Only sweep + MSS shows anything, and it disappeared once more coins were added and realistic costs applied.
3. **Costs dominate on 15m.** A structure stop is often 0.3-0.8% away, so a 0.18% taker round trip costs 0.25-0.6R per trade before any funding. Moving to 1h halves the damage but does not create an edge.
4. **Parameter stability (sweep + MSS, maker costs, 6 coins):** bigger swings (n=5) were close to break-even in both halves of the history, while small swings (n=3) lost in both. This points to noise: the small-structure version is mostly random.
5. **Diversification across ICT strategies is weak:** order block and order block + FVG are 0.76 correlated; the others are nearly uncorrelated but all lose.

**Honest conclusion:** these particular objective definitions of ICT/SMC concepts do not produce profits on Bitget perpetuals over these periods. Real discretionary traders use judgement the rules do not capture (context, higher-timeframe bias, selectivity, news), so this does **not** prove ICT/SMC cannot work for a skilled human. It does mean the rules, run mechanically with realistic costs, have no demonstrated edge and must not be run with real money.

## 9. Updated next steps
1. **Stop adding pattern variants.** Evidence so far: trend, momentum, mean reversion, volatility breakout and four ICT/SMC strategies all fail the Phase B gate after costs.
2. **Attack costs and turnover:** fewer, selective trades; a measured maker-fill model; fee tier.
3. **Different information, not different patterns:** cross-sectional momentum (rank coins), funding-rate carry, basis and open-interest signals, a volatility-risk-premium strategy.
4. **A discretionary-assist route:** use the detectors (sweeps, order blocks, FVG) as **alerts** for a human to judge, with the bot managing risk and logging outcomes, rather than as an autonomous trader.
5. Phase C (paper futures bot) only after something passes the gate.
