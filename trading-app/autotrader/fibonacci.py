"""Fibonacci retracements and extensions on the most recent price swing."""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

RETRACEMENTS = (0.236, 0.382, 0.5, 0.618, 0.786)
EXTENSIONS = (1.272, 1.618, 2.0, 2.618)


@dataclass
class Swing:
    low: float
    high: float
    low_date: pd.Timestamp
    high_date: pd.Timestamp

    @property
    def is_up(self) -> bool:
        """Upswing: the low came before the high."""
        return self.low_date < self.high_date

    @property
    def range(self) -> float:
        return self.high - self.low


@dataclass
class FibLevels:
    swing: Swing
    retracements: dict[float, float] = field(default_factory=dict)
    extensions: dict[float, float] = field(default_factory=dict)

    def zone(self, upper_ratio: float = 0.382, lower_ratio: float = 0.618) -> tuple[float, float]:
        """Price band between two retracement ratios as (low, high)."""
        a = self.retracements[upper_ratio]
        b = self.retracements[lower_ratio]
        return (min(a, b), max(a, b))

    def to_dict(self) -> dict:
        return {
            "swing_low": round(self.swing.low, 4),
            "swing_high": round(self.swing.high, 4),
            "swing_low_date": str(self.swing.low_date.date()),
            "swing_high_date": str(self.swing.high_date.date()),
            "direction": "up" if self.swing.is_up else "down",
            "retracements": {str(k): round(v, 4) for k, v in self.retracements.items()},
            "extensions": {str(k): round(v, 4) for k, v in self.extensions.items()},
        }


def find_last_swing(df: pd.DataFrame, lookback: int = 60) -> Swing | None:
    """Highest high and lowest low of the last ``lookback`` bars."""
    if len(df) < max(lookback // 2, 5):
        return None
    window = df.iloc[-lookback:]
    high_date = window["high"].idxmax()
    low_date = window["low"].idxmin()
    swing = Swing(
        low=float(window["low"].loc[low_date]),
        high=float(window["high"].loc[high_date]),
        low_date=low_date,
        high_date=high_date,
    )
    if swing.range <= 0:
        return None
    return swing


def fib_levels(swing: Swing) -> FibLevels:
    """Levels for an upswing (pullback buys). For a downswing, ratios mirror."""
    rng = swing.range
    if swing.is_up:
        retr = {r: swing.high - r * rng for r in RETRACEMENTS}
        ext = {e: swing.low + e * rng for e in EXTENSIONS}
    else:
        retr = {r: swing.low + r * rng for r in RETRACEMENTS}
        ext = {e: swing.high - e * rng for e in EXTENSIONS}
    return FibLevels(swing=swing, retracements=retr, extensions=ext)
