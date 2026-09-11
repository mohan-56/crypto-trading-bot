"""Telegram alerts and owner-only remote control (/status /balance /pnl /halt /resume)."""
from __future__ import annotations

import logging
import threading
import time

import requests

from config import config as C
from src import journal

log = logging.getLogger(__name__)

API = f"https://api.telegram.org/bot{C.BOT_KEY}"


def send(chat_id: str | int, text: str) -> None:
    try:
        requests.post(f"{API}/sendMessage", json={"chat_id": chat_id, "text": text}, timeout=15).raise_for_status()
    except requests.RequestException as e:
        log.warning("telegram send error: %s", e)


def notify(text: str) -> None:
    """Log to console and, if configured, to the owner's chat."""
    logging.getLogger("bot").info(text)
    if C.BOT_KEY and C.ALLOWED_CHAT_ID:
        send(C.ALLOWED_CHAT_ID, text)


def _handle(update: dict, strategy) -> None:
    msg = update.get("message") or {}
    words = (msg.get("text") or "").split()
    if not words:
        return
    chat_id, cmd = str(msg["chat"]["id"]), words[0]
    if chat_id != str(C.ALLOWED_CHAT_ID):          # SECURITY: silently ignore everyone but the owner
        log.warning("ignored message from unauthorized chat %s", chat_id)
        return
    if cmd in ("/start", "/help"):
        send(chat_id, "Commands: /status /balance /pnl /halt /resume")
    elif cmd in ("/status", "/balance"):
        send(chat_id, strategy.status())
    elif cmd == "/pnl":
        send(chat_id, journal.summary())
    elif cmd == "/halt":
        strategy.state["halted"] = True
        strategy.save()
        send(chat_id, "Trading halted (an open position keeps its SL/TP).")
    elif cmd == "/resume":
        strategy.state["halted"] = False
        strategy.save()
        send(chat_id, "Trading resumed.")


def poll(strategy) -> None:
    offset = None
    while True:
        try:
            r = requests.get(f"{API}/getUpdates", params={"timeout": 30, "offset": offset}, timeout=40)
            r.raise_for_status()
            for u in r.json().get("result", []):
                offset = u["update_id"] + 1
                _handle(u, strategy)
        except Exception as e:
            log.warning("telegram poll error: %s", e)
            time.sleep(5)


def start(strategy) -> None:
    if C.BOT_KEY and C.ALLOWED_CHAT_ID:
        threading.Thread(target=poll, args=(strategy,), daemon=True).start()
        log.info("Telegram control enabled")
    else:
        log.info("Telegram control disabled (set BOT_KEY and TELEGRAM_CHAT_ID to enable)")
