from __future__ import annotations

import logging
import logging.handlers
import sys

from config import config as C


def setup() -> None:
    """Console + rotating file logging. Safe to call more than once."""
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    root.addHandler(console)
    try:
        fh = logging.handlers.RotatingFileHandler(C.LOG_FILE, maxBytes=1_000_000, backupCount=3)
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except OSError as e:
        root.warning("file logging disabled: %s", e)
