"""Perpetual-futures candle data: download, cache and prepare for the simulator."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

import ccxt
import pandas as pd
from ta.volatility import AverageTrueRange

DEFAULT_SYMBOLS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "LINK"]


def swap_symbol(base: str) -> str:
    """``BTC`` -> ``BTC/USDT:USDT`` (Bitget USDT-margined perpetual)."""
    return base if "/" in base else f"{base}/USDT:USDT"


def fetch_swap(base: str, timeframe: str = "4h", days: int = 1500, cache_dir: str = ".") -> pd.DataFrame:
    """OHLCV for a perpetual, cached in ``data_swap_<base>_<tf>.csv``. Columns: timestamp, open, high, low, close, volume."""
    symbol = swap_symbol(base)
    cache = os.path.join(cache_dir, f"data_swap_{base.split('/')[0]}_{timeframe}.csv")
    if os.path.exists(cache):
        return pd.read_csv(cache)
    ex = ccxt.bitget({"timeout": 30000, "options": {"defaultType": "swap"}})
    step = ex.parse_timeframe(timeframe) * 1000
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
        since = batch[-1][0] + step
        time.sleep(0.1)
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df = df.drop_duplicates("timestamp").sort_values("timestamp").reset_index(drop=True)
    df.to_csv(cache, index=False)
    return df


@dataclass
class FuturesData:
    """One market's candles plus the plain-list views the simulator iterates over."""

    df: pd.DataFrame
    atr: list[float] = field(init=False)
    open: list[float] = field(init=False)
    high: list[float] = field(init=False)
    low: list[float] = field(init=False)
    close: list[float] = field(init=False)
    ts: list[int] = field(init=False)

    def __post_init__(self) -> None:
        df = self.df
        if "atr" not in df.columns:
            df = df.copy()
            df["atr"] = AverageTrueRange(df["high"], df["low"], df["close"], window=14).average_true_range()
            self.df = df
        self.atr = df["atr"].tolist()
        self.open, self.high = df["open"].tolist(), df["high"].tolist()
        self.low, self.close = df["low"].tolist(), df["close"].tolist()
        self.ts = df["timestamp"].astype("int64").tolist()

    def __len__(self) -> int:
        return len(self.df)
