"""Bot state persistence: a JSON file written atomically, and only when something changed."""
from __future__ import annotations

import json
import os

from config import config as C


def load_state(path: str | None = None) -> dict:
    """Read the saved state, or an empty dict on first run."""
    path = path or C.STATE_FILE
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


class StateStore:
    """Writes the state dict to disk. Skips the write when nothing changed since the last save."""

    def __init__(self, path: str | None = None):
        self._path = path
        self._last: str | None = None

    @property
    def path(self) -> str:
        return self._path or C.STATE_FILE

    def save(self, state: dict) -> bool:
        """Persist ``state``. Returns True if the file was written."""
        text = json.dumps(state, indent=2, sort_keys=True)
        if text == self._last:
            return False
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, self.path)           # atomic: a crash never leaves a half-written file
        self._last = text
        return True
