# src/sentiment.py
"""Fear & Greed index (free, no key) used only as a veto against buying euphoria.
Replaces the NewsAPI+TextBlob score, which was delayed, noisy and silently returned 0 on errors."""
import logging
import time
import requests

log = logging.getLogger(__name__)


class SentimentAnalyzer:
    def __init__(self):
        self._cache, self._ts = None, 0

    def fear_greed(self):
        """0 (extreme fear) .. 100 (extreme greed); None if unavailable (callers must not treat that as neutral)."""
        if time.time() - self._ts < 3600 and self._cache is not None:
            return self._cache
        try:
            r = requests.get("https://api.alternative.me/fng/", timeout=10)
            r.raise_for_status()
            self._cache, self._ts = float(r.json()["data"][0]["value"]), time.time()
        except Exception as e:
            log.warning("fear&greed unavailable: %s", e)
        return self._cache
