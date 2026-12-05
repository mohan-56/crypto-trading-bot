"""Append-only CSV record of closed trades, plus a text summary for /pnl."""
from __future__ import annotations

import csv
import os
import time

from config import config as C

FIELDS = ["closed_at", "symbol", "mode", "qty", "entry", "exit", "reason", "fees", "pnl"]


def record_trade(symbol: str, qty: float, entry: float, exit_px: float, reason: str,
                 path: str | None = None) -> dict[str, str]:
    """Log one closed trade. `pnl` is net of estimated fees. Returns the row."""
    path = path or C.TRADES_FILE
    fees = (entry + exit_px) * qty * C.FEE
    row = {
        "closed_at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
        "symbol": symbol, "mode": "PAPER" if C.DRY_RUN else "LIVE",
        "qty": f"{qty:.8f}", "entry": f"{entry:.4f}", "exit": f"{exit_px:.4f}",
        "reason": reason, "fees": f"{fees:.4f}", "pnl": f"{(exit_px - entry) * qty - fees:.4f}",
    }
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
    return row


def summary(path: str | None = None) -> str:
    path = path or C.TRADES_FILE
    if not os.path.exists(path):
        return "No closed trades yet."
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return "No closed trades yet."
    pnls = [float(r["pnl"]) for r in rows]
    wins = sum(p > 0 for p in pnls)
    last = rows[-1]
    return (f"Closed trades: {len(rows)} | wins {wins} ({100 * wins / len(rows):.0f}%)\n"
            f"Net PnL: {sum(pnls):+.3f} USDT | best {max(pnls):+.3f} | worst {min(pnls):+.3f}\n"
            f"Last: {last['closed_at']} {last['reason']} {float(last['pnl']):+.3f}")
