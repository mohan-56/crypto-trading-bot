"""Long/short perpetual-futures trade simulator (isolated margin) for research.

Models what makes futures different from spot: shorting, leverage, liquidation and funding. Costs are
charged conservatively: taker fees and slippage on both sides, plus funding on every bar a position is
held (charged to longs and shorts alike, because we only have a flat average funding assumption).

Execution rules
---------------
* A signal on bar ``i``'s close enters at bar ``i+1``'s open (no look-ahead).
* Position size comes from risk: ``notional = equity * risk_per_trade / stop_distance``, capped at
  ``max_leverage`` times equity. Margin is ``notional / max_leverage`` (isolated).
* The bar's own range is checked against the stop immediately, stop first, then target. A gap through
  the stop fills at the open (worse), not at the stop price.
* A trade is skipped when its stop would sit too close to the liquidation price (``liq_buffer``).
* A strategy may supply its own structure-based stop price per entry (``entry_stop``); otherwise the
  stop is ``sl_atr`` ATRs away. Either way the distance is clamped to ``[min_sl_pct, max_sl_pct]``.
* Only one position per sleeve (strategy x symbol) at a time.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from typing import Literal

Reason = Literal["stop", "target", "trail", "liquidated", "time"]


@dataclass(frozen=True)
class FuturesConfig:
    fee: float = 0.0006              # taker fee per side (Bitget USDT-M)
    slippage: float = 0.0003         # per side
    funding_per_8h: float = 0.0001   # charged on notional per 8h held, both sides (conservative)
    risk_per_trade: float = 0.0075   # fraction of equity lost if the stop is hit
    max_leverage: float = 3.0
    maint_margin: float = 0.005      # maintenance margin rate used for the liquidation price
    liq_buffer: float = 0.5          # skip if stop distance > this share of the liquidation distance
    min_sl_pct: float = 0.005
    max_sl_pct: float = 0.15
    bar_hours: float = 4.0
    start_equity: float = 1000.0


@dataclass(frozen=True)
class ExitRule:
    """How a strategy's trades are protected and closed."""

    sl_atr: float = 2.0              # stop distance in ATRs (also the trailing distance)
    rr: float | None = None          # take-profit as a multiple of the stop distance; None = no target
    trail: bool = False              # chandelier-style trailing stop
    max_hold: int | None = None      # close at the bar's close after this many bars


@dataclass(frozen=True)
class Trade:
    entry_i: int
    exit_i: int
    side: int                        # +1 long, -1 short
    entry: float
    exit: float
    ret: float                       # net result as a fraction of equity before the trade
    reason: Reason


def simulate_futures(open_: list[float], high: list[float], low: list[float], close: list[float],
                     atr: list[float], entry_idx: list[int], entry_side: list[int], rule: ExitRule,
                     cfg: FuturesConfig, lo: int = 1, hi: int | None = None,
                     entry_stop: list[float] | None = None) -> tuple[float, list[Trade]]:
    """Run the simulation over bars ``[lo, hi)``. ``entry_idx[k]`` is the bar whose close signalled
    ``entry_side[k]`` (+1/-1). Returns ``(final equity, closed trades)``; a trade still open at ``hi``
    is not counted."""
    n = len(open_)
    hi = n if hi is None else min(hi, n)
    eq = cfg.start_equity
    trades: list[Trade] = []
    liq_dist = 1 / cfg.max_leverage - cfg.maint_margin
    funding_per_bar = cfg.funding_per_8h * cfg.bar_hours / 8
    i = max(lo, 1)
    while i < hi and eq > 0:
        k = bisect_left(entry_idx, i - 1)
        if k >= len(entry_idx):
            break
        j0 = entry_idx[k] + 1
        if j0 >= hi:
            break
        s = entry_side[k]
        a = atr[j0 - 1]
        entry = open_[j0] * (1 + s * cfg.slippage)
        raw = rule.sl_atr * a
        if entry_stop is not None and entry_stop[k] == entry_stop[k]:    # a structure stop (not NaN)
            raw = s * (entry - entry_stop[k])
            if raw <= 0:                                                 # price already beyond the level
                i = j0 + 1
                continue
        dist = min(max(raw, entry * cfg.min_sl_pct), entry * cfg.max_sl_pct)
        dist_pct = dist / entry
        if a != a or dist_pct > cfg.liq_buffer * liq_dist:      # NaN ATR, or stop too near liquidation
            i = j0 + 1
            continue
        stop = entry - s * dist
        target = entry + s * dist * rule.rr if rule.rr else None
        liq = entry * (1 - s * liq_dist)
        notional = min(eq * cfg.risk_per_trade / dist_pct, eq * cfg.max_leverage)
        qty = notional / entry
        margin = notional / cfg.max_leverage
        extreme = entry                                         # best price seen, for the trailing stop

        exit_px = exit_j = None
        reason: Reason = "stop"
        for j in range(j0, hi):
            o, h, l_ = open_[j], high[j], low[j]
            stop_hit = l_ <= stop if s > 0 else h >= stop
            if stop_hit:
                gap = j > j0 and ((o <= stop) if s > 0 else (o >= stop))
                px = o if gap else stop
                exit_px, exit_j = px * (1 - s * cfg.slippage), j
                reason = "trail" if rule.trail and ((stop > entry - dist) if s > 0 else (stop < entry + dist)) else "stop"
                break
            if target is not None and ((h >= target) if s > 0 else (l_ <= target)):
                gap = j > j0 and ((o >= target) if s > 0 else (o <= target))
                px = o if gap else target
                exit_px, exit_j, reason = px * (1 - s * cfg.slippage), j, "target"
                break
            if rule.max_hold and j - j0 + 1 >= rule.max_hold:
                exit_px, exit_j, reason = close[j] * (1 - s * cfg.slippage), j, "time"
                break
            if rule.trail:                                      # tighten for the next bar only
                if s > 0:
                    extreme = max(extreme, h)
                    stop = max(stop, extreme - rule.sl_atr * atr[j])
                else:
                    extreme = min(extreme, l_)
                    stop = min(stop, extreme + rule.sl_atr * atr[j])
        if exit_px is None:                                     # still open when the window ends
            break
        assert exit_j is not None
        held = exit_j - j0 + 1
        gross = s * (exit_px - entry) * qty
        liquidated = (exit_px <= liq) if s > 0 else (exit_px >= liq)
        if liquidated:
            net, reason = -margin, "liquidated"
        else:
            net = gross - cfg.fee * qty * (entry + exit_px) - notional * funding_per_bar * held
        before = eq
        eq = max(eq + net, 0.0)
        trades.append(Trade(j0, exit_j, s, entry, exit_px, net / before, reason))
        i = exit_j + 1
    return eq, trades
