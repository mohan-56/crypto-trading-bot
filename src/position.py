"""The single open position the bot manages."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields


@dataclass
class Position:
    """A long spot position with its protective levels."""

    qty: float
    entry: float
    sl: float
    tp: float
    risk: float = 0.0              # original entry-to-stop distance (basis for the trailing stop)
    ts: float = 0.0                # epoch seconds when opened
    high: float | None = None      # highest price seen while open (trailing stop only)

    def __post_init__(self) -> None:
        if not self.risk:
            self.risk = self.entry - self.sl

    @classmethod
    def from_dict(cls, data: dict) -> Position:
        """Build from saved state, ignoring unknown keys so older state files keep working."""
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def to_dict(self) -> dict:
        data = asdict(self)
        if data["high"] is None:
            del data["high"]
        return data

    def stop_hit(self, price: float) -> bool:
        return price <= self.sl

    def target_hit(self, price: float) -> bool:
        return price >= self.tp
