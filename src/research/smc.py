"""ICT / Smart-Money-Concepts building blocks and strategies, as objective, *causal* rules.

Every concept is given one exact definition so it can be backtested. Nothing here looks ahead: a swing
point is only known ``n`` bars after it forms, and every signal is produced on a bar's close (the
simulator enters on the next open).

Definitions
-----------
* **Swing high / low (fractal):** a bar whose high (low) is the extreme of the ``n`` bars on each side.
  Known only once ``n`` more bars have closed.
* **Break of structure (BOS) / change of character (CHoCH):** a close beyond the latest confirmed swing
  high/low. In the prevailing trend it is a BOS (continuation); against it, a CHoCH (reversal). Each
  swing can be broken once.
* **Displacement:** the breaking candle's body is at least ``disp`` x ATR.
* **Order block (OB):** the last opposite-coloured candle before the displacement leg. Bullish OB = last
  down candle before a bullish break. Its high-low range is the zone.
* **Fair value gap (FVG):** three-candle imbalance. Bullish when ``low[i] > high[i-2]``; the zone is that gap.
* **Liquidity sweep:** a bar trades beyond the latest swing high/low but closes back inside.
* **Market-structure shift (MSS):** after a sweep, a close beyond the opposite recent swing.
* **Premium / discount:** position inside the current dealing range (latest swing low to swing high);
  below 50% is discount (buy zone), above is premium (sell zone).
* **Kill zones:** London 07-10 and New York 12-15 UTC.

Each strategy returns a DataFrame with columns ``side`` (+1/-1/0) and ``stop`` (price, NaN if none).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from ta.volatility import AverageTrueRange

from src.research.engine import ExitRule
from src.research.strategies import Params, Strategy, _grid

KILL_ZONE_HOURS = {7, 8, 9, 12, 13, 14}      # UTC: London and New York opens
STOP_BUFFER_ATR = 0.1                         # stop sits this many ATRs beyond the structure level
MAX_ZONE_AGE = 96                             # bars an order block / FVG stays tradable


# ---- primitives -------------------------------------------------------------------------------------
def _atr(df: pd.DataFrame) -> np.ndarray:
    if "atr" in df.columns:
        return df["atr"].to_numpy(dtype=float)
    return AverageTrueRange(df["high"], df["low"], df["close"], window=14).average_true_range().to_numpy()


def swing_levels(df: pd.DataFrame, n: int) -> pd.DataFrame:
    """Latest *confirmed* swing high/low at each bar: columns sh, sh_i, sl, sl_i (NaN before the first).

    A pivot at bar ``p`` needs bars ``p+1..p+n`` to be confirmed, so it only appears from bar ``p+n``.
    """
    n = int(n)
    high, low = df["high"], df["low"]
    win = 2 * n + 1
    is_high = (high == high.rolling(win).max().shift(-n)) & (high > high.rolling(n).max().shift(1))
    is_low = (low == low.rolling(win).min().shift(-n)) & (low < low.rolling(n).min().shift(1))
    idx = pd.Series(np.arange(len(df), dtype=float), index=df.index)
    out = pd.DataFrame(index=df.index)
    out["sh"] = high.where(is_high).shift(n).ffill()
    out["sh_i"] = idx.where(is_high).shift(n).ffill()
    out["sl"] = low.where(is_low).shift(n).ffill()
    out["sl_i"] = idx.where(is_low).shift(n).ffill()
    return out


def structure_events(df: pd.DataFrame, sw: pd.DataFrame, disp: float, atr: np.ndarray) -> pd.DataFrame:
    """BOS/CHoCH events with displacement. Columns: dir (+1/-1/0), choch (bool), origin (leg start bar),
    trend (state after the bar), disp_ok (the breaking candle was a displacement)."""
    c, o = df["close"].to_numpy(), df["open"].to_numpy()
    sh, sh_i = sw["sh"].to_numpy(), sw["sh_i"].to_numpy()
    sl, sl_i = sw["sl"].to_numpy(), sw["sl_i"].to_numpy()
    n_bars = len(df)
    direction = np.zeros(n_bars, dtype=int)
    choch = np.zeros(n_bars, dtype=bool)
    origin = np.full(n_bars, -1, dtype=int)
    trend = np.zeros(n_bars, dtype=int)
    disp_ok = np.zeros(n_bars, dtype=bool)
    state, broken_h, broken_l = 0, -1.0, -1.0
    for i in range(n_bars):
        if sh[i] == sh[i] and sh_i[i] != broken_h and c[i] > sh[i]:
            direction[i], choch[i] = 1, state < 0
            origin[i] = int(sl_i[i]) if sl_i[i] == sl_i[i] else -1
            disp_ok[i] = atr[i - 1] == atr[i - 1] and (c[i] - o[i]) >= disp * atr[i - 1] if i else False
            state, broken_h = 1, sh_i[i]
        elif sl[i] == sl[i] and sl_i[i] != broken_l and c[i] < sl[i]:
            direction[i], choch[i] = -1, state > 0
            origin[i] = int(sh_i[i]) if sh_i[i] == sh_i[i] else -1
            disp_ok[i] = atr[i - 1] == atr[i - 1] and (o[i] - c[i]) >= disp * atr[i - 1] if i else False
            state, broken_l = -1, sl_i[i]
        trend[i] = state
    return pd.DataFrame({"dir": direction, "choch": choch, "origin": origin, "trend": trend,
                         "disp_ok": disp_ok}, index=df.index)


def in_kill_zone(df: pd.DataFrame) -> np.ndarray:
    hours = (df["timestamp"].to_numpy(dtype="int64") // 3_600_000) % 24
    return np.isin(hours, list(KILL_ZONE_HOURS))


def discount_position(close: np.ndarray, sw: pd.DataFrame) -> np.ndarray:
    """Where price sits in the dealing range: 0 = at the swing low, 1 = at the swing high (NaN if unknown)."""
    lo, hi = sw["sl"].to_numpy(), sw["sh"].to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        pos = (close - lo) / (hi - lo)
    return np.where(hi > lo, pos, np.nan)


def _empty(n: int) -> tuple[np.ndarray, np.ndarray]:
    return np.zeros(n, dtype=int), np.full(n, np.nan)


def _frame(df: pd.DataFrame, side: np.ndarray, stop: np.ndarray) -> pd.DataFrame:
    return pd.DataFrame({"side": side, "stop": stop}, index=df.index)


# ---- strategy 1: order-block retest -------------------------------------------------------------------
def ob_retest(df: pd.DataFrame, n: int, disp: float, kz: int, rr: float, pd_filter: int = 0) -> pd.DataFrame:
    """After a displacement BOS/CHoCH, trade the first retest of the order block in the break's direction.

    Entry on the close of a bar that taps the OB and closes back out of it in the trade direction.
    Stop just beyond the OB. ``kz=1`` only trades inside kill zones; ``pd_filter=1`` also requires
    discount for longs / premium for shorts.
    """
    atr = _atr(df)
    o, h, low, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    sw = swing_levels(df, n)
    ev = structure_events(df, sw, disp, atr)
    ev_dir, ev_ok, ev_origin = ev["dir"].to_numpy(), ev["disp_ok"].to_numpy(), ev["origin"].to_numpy()
    kzone = in_kill_zone(df) if kz else np.ones(len(df), dtype=bool)
    posn = discount_position(c, sw)
    side, stop = _empty(len(df))
    zones: list[list[float]] = []                 # [dir, zone_low, zone_high, created_bar]
    for i in range(len(df)):
        zones = [z for z in zones if i - z[3] <= MAX_ZONE_AGE
                 and not (z[0] > 0 and c[i] < z[1]) and not (z[0] < 0 and c[i] > z[2])]
        d = ev_dir[i]
        if d and ev_ok[i] and ev_origin[i] >= 0:
            start = int(ev_origin[i])
            for k in range(i - 1, start - 1, -1):         # last opposite candle before the leg
                if (d > 0 and c[k] < o[k]) or (d < 0 and c[k] > o[k]):
                    zones.append([d, low[k], h[k], i])
                    break
        for z in list(zones):
            if z[3] == i or not kzone[i] or atr[i] != atr[i]:
                continue
            if z[0] > 0 and low[i] <= z[2] and c[i] > z[2] and c[i] > o[i]:
                if pd_filter and not posn[i] < 0.5:
                    continue
                side[i], stop[i] = 1, z[1] - STOP_BUFFER_ATR * atr[i]
                zones.remove(z)
                break
            if z[0] < 0 and h[i] >= z[1] and c[i] < z[1] and c[i] < o[i]:
                if pd_filter and not posn[i] > 0.5:
                    continue
                side[i], stop[i] = -1, z[2] + STOP_BUFFER_ATR * atr[i]
                zones.remove(z)
                break
    return _frame(df, side, stop)


# ---- strategy 2: fair-value-gap retest ----------------------------------------------------------------
def fvg_retest(df: pd.DataFrame, n: int, disp: float, kz: int, rr: float) -> pd.DataFrame:
    """Trade the first retest of a displacement FVG, in the direction of the prevailing structure trend."""
    atr = _atr(df)
    o, h, low, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    sw = swing_levels(df, n)
    trend = structure_events(df, sw, disp, atr)["trend"].to_numpy()
    kzone = in_kill_zone(df) if kz else np.ones(len(df), dtype=bool)
    side, stop = _empty(len(df))
    zones: list[list[float]] = []                 # [dir, bottom, top, created_bar]
    for i in range(2, len(df)):
        zones = [z for z in zones if i - z[3] <= MAX_ZONE_AGE
                 and not (z[0] > 0 and c[i] < z[1]) and not (z[0] < 0 and c[i] > z[2])]
        a = atr[i - 1]
        if a == a:
            body = abs(c[i - 1] - o[i - 1])
            if low[i] > h[i - 2] and body >= disp * a and c[i - 1] > o[i - 1]:
                zones.append([1, h[i - 2], low[i], i])
            elif h[i] < low[i - 2] and body >= disp * a and c[i - 1] < o[i - 1]:
                zones.append([-1, h[i], low[i - 2], i])
        if not kzone[i] or atr[i] != atr[i]:
            continue
        for z in list(zones):
            if z[3] == i:
                continue
            if z[0] > 0 and trend[i] > 0 and low[i] <= z[2] and c[i] > z[2] and c[i] > o[i]:
                side[i], stop[i] = 1, z[1] - STOP_BUFFER_ATR * atr[i]
                zones.remove(z)
                break
            if z[0] < 0 and trend[i] < 0 and h[i] >= z[1] and c[i] < z[1] and c[i] < o[i]:
                side[i], stop[i] = -1, z[2] + STOP_BUFFER_ATR * atr[i]
                zones.remove(z)
                break
    return _frame(df, side, stop)


# ---- strategy 3: liquidity sweep + market-structure shift ---------------------------------------------
def sweep_mss(df: pd.DataFrame, n: int, m: int, kz: int, rr: float) -> pd.DataFrame:
    """Sweep of a swing high/low, then a close beyond the opposite swing within ``m`` bars (MSS).

    Sell after a sweep of highs, buy after a sweep of lows. Stop just beyond the sweep extreme.
    """
    atr = _atr(df)
    h, low, c = (df[k].to_numpy(dtype=float) for k in ("high", "low", "close"))
    sw = swing_levels(df, n)
    sh, sh_i = sw["sh"].to_numpy(), sw["sh_i"].to_numpy()
    sl, sl_i = sw["sl"].to_numpy(), sw["sl_i"].to_numpy()
    kzone = in_kill_zone(df) if kz else np.ones(len(df), dtype=bool)
    side, stop = _empty(len(df))
    swept_h = swept_l = -1.0
    pend: dict[str, float] | None = None          # {dir, bar, extreme, trigger}
    for i in range(len(df)):
        if sh[i] == sh[i] and sh_i[i] != swept_h and h[i] > sh[i] and c[i] < sh[i] and sl[i] == sl[i]:
            pend = {"dir": -1, "bar": i, "extreme": h[i], "trigger": sl[i]}
            swept_h = sh_i[i]
        elif sl[i] == sl[i] and sl_i[i] != swept_l and low[i] < sl[i] and c[i] > sl[i] and sh[i] == sh[i]:
            pend = {"dir": 1, "bar": i, "extreme": low[i], "trigger": sh[i]}
            swept_l = sl_i[i]
        elif pend and i > pend["bar"]:
            if i - pend["bar"] > m:
                pend = None
            elif kzone[i] and atr[i] == atr[i]:
                if pend["dir"] < 0 and c[i] < pend["trigger"]:
                    side[i], stop[i] = -1, pend["extreme"] + STOP_BUFFER_ATR * atr[i]
                    pend = None
                elif pend["dir"] > 0 and c[i] > pend["trigger"]:
                    side[i], stop[i] = 1, pend["extreme"] - STOP_BUFFER_ATR * atr[i]
                    pend = None
    return _frame(df, side, stop)


# ---- strategy 4: order block + FVG confluence in premium/discount ---------------------------------------
def ob_fvg_pd(df: pd.DataFrame, n: int, disp: float, kz: int, rr: float) -> pd.DataFrame:
    """Highest-conviction ICT setup: an order-block retest that also overlaps a displacement FVG created by
    the same leg, taken only from discount (longs) or premium (shorts)."""
    ob = ob_retest(df, n, disp, kz, rr, pd_filter=1)
    atr = _atr(df)
    o, h, low, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    gap_up = np.zeros(len(df), dtype=bool)
    gap_dn = np.zeros(len(df), dtype=bool)
    for i in range(2, len(df)):
        a = atr[i - 1]
        if a == a and abs(c[i - 1] - o[i - 1]) >= disp * a:
            gap_up[i] = low[i] > h[i - 2] and c[i - 1] > o[i - 1]
            gap_dn[i] = h[i] < low[i - 2] and c[i - 1] < o[i - 1]
    recent_up = pd.Series(gap_up).rolling(MAX_ZONE_AGE, min_periods=1).max().to_numpy() > 0
    recent_dn = pd.Series(gap_dn).rolling(MAX_ZONE_AGE, min_periods=1).max().to_numpy() > 0
    side = ob["side"].to_numpy()
    keep = ((side > 0) & recent_up) | ((side < 0) & recent_dn)
    return _frame(df, np.where(keep, side, 0), np.where(keep, ob["stop"].to_numpy(), np.nan))


# ---- catalog ---------------------------------------------------------------------------------------------
def _smc_rule(p: Params) -> ExitRule:
    return ExitRule(sl_atr=1.0, rr=p["rr"], max_hold=96)           # structure stop, fixed R target, 24h cap on 15m


SMC_STRATEGIES: dict[str, Strategy] = {s.name: s for s in [
    Strategy("ob_retest", "Order-block retest after a displacement BOS/CHoCH (ICT/SMC)",
             _grid(n=[3, 5], disp=[1.0, 1.5], kz=[0, 1], rr=[2.0, 3.0]), ob_retest, _smc_rule, ("rr",)),
    Strategy("fvg_retest", "Fair-value-gap retest in the direction of structure (ICT)",
             _grid(n=[3, 5], disp=[1.0, 1.5], kz=[0, 1], rr=[2.0, 3.0]), fvg_retest, _smc_rule, ("rr",)),
    Strategy("sweep_mss", "Liquidity sweep then market-structure shift (ICT turtle soup)",
             _grid(n=[3, 5], m=[5, 10], kz=[0, 1], rr=[2.0, 3.0]), sweep_mss, _smc_rule, ("rr",)),
    Strategy("ob_fvg_pd", "Order block + FVG confluence from premium/discount (ICT A+ setup)",
             _grid(n=[3, 5], disp=[1.0, 1.5], kz=[0, 1], rr=[2.0, 3.0]), ob_fvg_pd, _smc_rule, ("rr",)),
]}
