"""Fear & Greed index (free, no key) used only as a veto against buying euphoria.
Replaces the NewsAPI+TextBlob score, which was delayed, noisy and silently returned 0 on errors."""
from __future__ import annotations

import logging
import time

import requests

log = logging.getLogger(__name__)


RETRY_AFTER = 300            # seconds to leave the API alone after a failure
MAX_STALE = 6 * 3600         # ignore a cached value older than this


class SentimentAnalyzer:
    def __init__(self) -> None:
        self._cache: float | None = None
        self._ts: float = 0.0
        self._retry_at: float = 0.0

    def fear_greed(self) -> float | None:
        """0 (extreme fear) .. 100 (extreme greed); None if unavailable (callers must not treat that as neutral)."""
        now = time.time()
        if now - self._ts < 3600 and self._cache is not None:
            return self._cache
        if now < self._retry_at:                      # recent failure: do not hammer the API
            return self._cache if now - self._ts < MAX_STALE else None
        try:
            r = requests.get("https://api.alternative.me/fng/", timeout=10)
            r.raise_for_status()
            self._cache, self._ts = float(r.json()["data"][0]["value"]), time.time()
        except Exception as e:
            self._retry_at = time.time() + RETRY_AFTER
            log.warning("fear&greed unavailable: %s", e)
        return self._cache if time.time() - self._ts < MAX_STALE else None
