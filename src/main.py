# src/main.py  --  run from the repo root:  python src/main.py
import json
import logging
import os
import time

from config import config as C
from src import log as logsetup
from src import safety, telegram_bot
from src.exchange import create_exchange
from src.sentiment import SentimentAnalyzer
from src.strategy import TradingStrategy


def load_state():
    if os.path.exists(C.STATE_FILE):
        with open(C.STATE_FILE) as f:
            return json.load(f)
    return {}


def run_bot():
    safety.require_live_ack()          # refuses real-money mode without I_ACCEPT_RISK=true
    logsetup.setup()
    log = logging.getLogger("bot")
    log.info("Starting Crypto Trading Bot v1.1 | %s", "PAPER" if C.DRY_RUN else "LIVE (real money)")
    state = load_state()
    exchange = create_exchange(state)
    strategy = TradingStrategy(exchange, SentimentAnalyzer(), state, notify=telegram_bot.notify)
    telegram_bot.start(strategy)
    while True:
        try:
            result = strategy.step()
            log.info(result)
            time.sleep(C.CHECK_INTERVAL)
        except KeyboardInterrupt:
            strategy.save()
            log.info("Stopped by user.")
            break
        except Exception as e:
            log.exception("Error in main loop: %s", e)
            time.sleep(60)


if __name__ == "__main__":
    run_bot()
