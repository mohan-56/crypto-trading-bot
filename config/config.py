# config/config.py  -- secrets come from environment variables only
import os


def _f(name, default):
    return float(os.getenv(name, default))


# --- credentials (never hard-code these) ---
API_KEY = os.getenv("BITGET_API_KEY")
SECRET_KEY = os.getenv("BITGET_SECRET_KEY")
API_PASSWORD = os.getenv("BITGET_API_PASSWORD")
BOT_KEY = os.getenv("BOT_KEY")                              # Telegram bot token
ALLOWED_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")             # only this chat may command the bot

# --- mode: paper trading unless you explicitly set DRY_RUN=false ---
DRY_RUN = os.getenv("DRY_RUN", "true").lower() != "false"
PAPER_START_USDT = _f("PAPER_START_USDT", 15)

# --- market ---
SYMBOL = os.getenv("SYMBOL", "BTC/USDT")
TIMEFRAME = "1h"
CANDLES = 300                       # enough history for the 200 EMA
CHECK_INTERVAL = int(_f("CHECK_INTERVAL", 30))   # seconds between cycles while flat
POSITION_CHECK_INTERVAL = int(_f("POSITION_CHECK_INTERVAL", 5))   # faster stop/target checks while a trade is open
BALANCE_CACHE_SECONDS = _f("BALANCE_CACHE_SECONDS", 10)           # live balance reads are reused for this long

# --- entry (see src/signals.py; backtest with `python backtest.py`) ---
RSI_BUY = _f("RSI_BUY", 40)
TREND_FILTER = os.getenv("TREND_FILTER", "true").lower() != "false"
FEAR_GREED_MAX = _f("FEAR_GREED_MAX", 85)   # skip entries in extreme greed

# --- risk ---
ORDER_FRACTION = _f("ORDER_FRACTION", 0.95)     # share of free USDT per trade
SL_ATR, RR = _f("SL_ATR", 1.5), _f("RR", 2.0)
MAX_TOTAL_LOSS_USDT_FLOOR = _f("EQUITY_FLOOR", 8)   # kill switch: close & halt below this equity
DAILY_LOSS_PCT = _f("DAILY_LOSS_PCT", 0.15)         # stop opening trades after this daily drawdown
MIN_ORDER_USDT = _f("MIN_ORDER_USDT", 1)
FEE = 0.001                                         # used for paper fills
STATE_FILE = os.getenv("STATE_FILE", "state.json")
TRADES_FILE = os.getenv("TRADES_FILE", "trades.csv")
LOG_FILE = os.getenv("LOG_FILE", "bot.log")
TRAILING_STOP = os.getenv("TRAILING_STOP", "false").lower() == "true"   # off unless enabled
TRAIL_TRIGGER_R = _f("TRAIL_TRIGGER_R", 1.0)                           # start trailing after +N x risk
RISK_PER_TRADE = _f("RISK_PER_TRADE", 0.01)   # fraction of equity lost if the stop is hit; 0 = use ORDER_FRACTION
MIN_EDGE_COST_MULT = _f("MIN_EDGE_COST_MULT", 3)   # target move must be >= this x round-trip cost; 0 = off
SLIPPAGE = _f("SLIPPAGE", 0.0003)                  # assumed per side, used by the cost filter
MIN_ATR_PCT = _f("MIN_ATR_PCT", 0.002)             # skip entries when hourly ATR is below 0.2% of price (dead market)
MAX_ATR_PCT = _f("MAX_ATR_PCT", 0.05)              # ... or above 5% (chaotic / news spike)
WEEKLY_LOSS_PCT = _f("WEEKLY_LOSS_PCT", 0.25)      # stop opening trades after this drawdown within a UTC week
MAX_CONSEC_LOSSES = int(_f("MAX_CONSEC_LOSSES", 4)) # pause after this many losing trades in a row (0 = off)
PAUSE_HOURS = _f("PAUSE_HOURS", 24)                 # length of that pause
ENTRY_MODE = os.getenv("ENTRY_MODE", "pullback")   # pullback | sweep | either | both (see src/signals.py)
SWEEP_LOOKBACK = int(_f("SWEEP_LOOKBACK", 20))
