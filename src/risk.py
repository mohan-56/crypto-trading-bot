"""Account-level risk controls: loss limits, loss-streak pause and the equity kill switch.

``RiskGuard`` works on the shared state dict so its counters survive restarts.
"""
from __future__ import annotations

import datetime
import time
from collections.abc import Callable

from config import config as C


def utc_day() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def utc_week() -> str:
    iso = datetime.datetime.now(datetime.timezone.utc).isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


class RiskGuard:
    """Decides whether new entries are allowed and when to halt everything."""

    def __init__(self, state: dict, notify: Callable[[str], None] = print):
        self.state = state
        self.notify = notify
        for key, default in (("halted", False), ("day", None), ("day_start_equity", None),
                             ("week", None), ("week_start_equity", None),
                             ("loss_streak", 0), ("pause_until", 0)):
            state.setdefault(key, default)

    # ---- kill switch -------------------------------------------------------------------------
    @property
    def halted(self) -> bool:
        return self.state["halted"]

    def kill_switch_due(self, equity: float) -> bool:
        """True the first time equity falls to the floor."""
        return equity <= C.MAX_TOTAL_LOSS_USDT_FLOOR and not self.halted

    def halt(self, equity: float) -> None:
        self.state["halted"] = True
        self.notify(f"KILL SWITCH: equity {equity:.2f} <= {C.MAX_TOTAL_LOSS_USDT_FLOOR}. Trading halted.")

    # ---- entry gating ------------------------------------------------------------------------
    def entry_block(self, equity: float) -> str | None:
        """Why a new entry must not be opened right now, or ``None`` if it may."""
        if self.halted:
            return "halted"
        if not self._within_limit("day", utc_day(), equity, C.DAILY_LOSS_PCT):
            return "daily loss limit"
        if not self._within_limit("week", utc_week(), equity, C.WEEKLY_LOSS_PCT):
            return "weekly loss limit"
        if time.time() < self.state["pause_until"]:
            return "paused after losses"
        return None

    def _within_limit(self, period: str, key: str, equity: float, max_loss_pct: float) -> bool:
        """Start a new baseline when the period rolls over; compare equity with the baseline."""
        if self.state[period] != key:
            self.state[period], self.state[f"{period}_start_equity"] = key, equity
        return equity >= self.state[f"{period}_start_equity"] * (1 - max_loss_pct)

    # ---- loss streak -------------------------------------------------------------------------
    def record_outcome(self, net_pnl: float) -> None:
        """Count consecutive losing trades; pause entries for a while after too many in a row."""
        self.state["loss_streak"] = self.state["loss_streak"] + 1 if net_pnl < 0 else 0
        if C.MAX_CONSEC_LOSSES and self.state["loss_streak"] >= C.MAX_CONSEC_LOSSES:
            self.state["pause_until"] = time.time() + C.PAUSE_HOURS * 3600
            self.state["loss_streak"] = 0
            self.notify(f"{C.MAX_CONSEC_LOSSES} losses in a row: no new entries for {C.PAUSE_HOURS:g}h. "
                        "Review the journal before resuming.")
