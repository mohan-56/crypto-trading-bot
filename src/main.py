"""Bot entry point: ``python -m src`` from the repository root."""
from __future__ import annotations

import logging
import time

from config import config as C
from src import log as logsetup
from src import safety, telegram_bot
from src.exchange import create_exchange
from src.sentiment import SentimentAnalyzer
from src.state import load_state
from src.strategy import TradingStrategy

VERSION = "1.2"
ERROR_PAUSE_SECONDS = 60


def run_bot() -> None:
    safety.require_live_ack()          # refuses real-money mode without I_ACCEPT_RISK=true
    logsetup.setup()
    log = logging.getLogger("bot")
    log.info("Starting Crypto Trading Bot v%s | %s", VERSION, "PAPER" if C.DRY_RUN else "LIVE (real money)")
    state = load_state()
    strategy = TradingStrategy(create_exchange(state), SentimentAnalyzer(), state, notify=telegram_bot.notify)
    telegram_bot.start(strategy)
    last_result = None
    while True:
        try:
            result = strategy.step()
            if result != last_result:          # log changes only, not the same status every 30 s
                log.info(result)
                last_result = result
            time.sleep(C.POSITION_CHECK_INTERVAL if strategy.has_position() else C.CHECK_INTERVAL)
        except KeyboardInterrupt:
            strategy.save()
            log.info("Stopped by user.")
            break
        except Exception as e:
            log.exception("Error in main loop: %s", e)
            time.sleep(ERROR_PAUSE_SECONDS)


if __name__ == "__main__":
    run_bot()
