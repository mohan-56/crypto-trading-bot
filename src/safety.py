"""Guards that stop the bot from trading real money by accident."""
from __future__ import annotations

import os

from config import config as C

LIVE_MESSAGE = (
    "Refusing to trade with real money. DRY_RUN is false, but I_ACCEPT_RISK is not 'true'.\n"
    "Read TRADING_CHECKLIST.md first. If every gate there is met and you accept that you can lose "
    "all of the money you put in, set I_ACCEPT_RISK=true to continue."
)


def require_live_ack() -> None:
    """Raise SystemExit unless paper trading, or the user explicitly acknowledged the risk."""
    if C.DRY_RUN:
        return
    if os.getenv("I_ACCEPT_RISK", "").strip().lower() != "true":
        raise SystemExit(LIVE_MESSAGE)
