"""Position management rules shared by the live engine and the backtester.

Order of checks on each daily bar (conservative when ambiguous):
  1. Gap below stop at the open -> exit at the open
  2. Stop hit intrabar -> exit at stop (assumed before target if both hit)
  3. Target hit intrabar -> exit at target
  4. Time stop -> exit at close
Then, for surviving positions, the stop ratchets up: break-even after
``breakeven_at_r`` R of profit, and an ATR chandelier trail from the highest close.

Short positions (``side == "short"``, qty stays positive) use the mirror image:
stop above, target below, and the trail follows the LOWEST close.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from autotrader.config import ExitConfig


@dataclass
class ManagedPosition:
    symbol: str
    qty: float
    entry_price: float
    entry_date: str
    stop: float
    target: float
    initial_stop: float
    highest_close: float
    bars_held: int = 0
    last_bar: str = ""  # date of the last bar already processed
    confluences: int = 0  # confluence count at entry (decides the size)
    side: str = "long"  # "long" or "short"; for shorts highest_close holds the LOWEST close

    @property
    def sign(self) -> int:
        return -1 if self.side == "short" else 1

    @property
    def initial_risk(self) -> float:
        return max(self.sign * (self.entry_price - self.initial_stop), 1e-9)

    def pnl(self, price: float) -> float:
        return self.sign * (price - self.entry_price) * self.qty

    def r_multiple(self, price: float) -> float:
        return self.sign * (price - self.entry_price) / self.initial_risk

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ExitDecision:
    exit: bool
    price: float | None = None
    reason: str = ""


def evaluate_bar(
    pos: ManagedPosition, o: float, h: float, low: float, c: float, cfg: ExitConfig
) -> ExitDecision:
    if pos.side == "short":
        return _evaluate_short(pos, o, h, low, c, cfg)
    if o <= pos.stop:
        return ExitDecision(True, o, "stop_gap")
    if low <= pos.stop:
        return ExitDecision(
            True, pos.stop, "stop_loss" if pos.stop < pos.entry_price else "trailing_stop"
        )
    if o >= pos.target:
        return ExitDecision(True, o, "take_profit_gap")
    if h >= pos.target:
        return ExitDecision(True, pos.target, "take_profit")
    if cfg.max_holding_days > 0 and pos.bars_held + 1 >= cfg.max_holding_days:
        return ExitDecision(True, c, "time_stop")
    return ExitDecision(False)


def _evaluate_short(
    pos: ManagedPosition, o: float, h: float, low: float, c: float, cfg: ExitConfig
) -> ExitDecision:
    if o >= pos.stop:
        return ExitDecision(True, o, "stop_gap")
    if h >= pos.stop:
        return ExitDecision(
            True, pos.stop, "stop_loss" if pos.stop > pos.entry_price else "trailing_stop"
        )
    if o <= pos.target:
        return ExitDecision(True, o, "take_profit_gap")
    if low <= pos.target:
        return ExitDecision(True, pos.target, "take_profit")
    if cfg.max_holding_days > 0 and pos.bars_held + 1 >= cfg.max_holding_days:
        return ExitDecision(True, c, "time_stop")
    return ExitDecision(False)


def _ratchet_short(pos: ManagedPosition, close: float, atr: float | None, cfg: ExitConfig) -> None:
    pos.highest_close = min(pos.highest_close, close)  # best (lowest) close
    new_stop = pos.stop
    if cfg.breakeven_at_r > 0 and pos.entry_price - close >= cfg.breakeven_at_r * pos.initial_risk:
        new_stop = min(new_stop, pos.entry_price)
    if atr and atr > 0 and cfg.trail_atr_mult > 0:
        new_stop = min(new_stop, pos.highest_close + cfg.trail_atr_mult * atr)
    pos.stop = min(pos.stop, max(new_stop, close * 1.001))


def ratchet_stop(pos: ManagedPosition, close: float, atr: float | None, cfg: ExitConfig) -> None:
    """Move the stop toward profit only (up for longs, down for shorts)."""
    if pos.side == "short":
        pos.bars_held += 1
        _ratchet_short(pos, close, atr, cfg)
        return
    pos.bars_held += 1
    pos.highest_close = max(pos.highest_close, close)
    new_stop = pos.stop
    if cfg.breakeven_at_r > 0 and close - pos.entry_price >= cfg.breakeven_at_r * pos.initial_risk:
        new_stop = max(new_stop, pos.entry_price)
    if atr and atr > 0 and cfg.trail_atr_mult > 0:
        new_stop = max(new_stop, pos.highest_close - cfg.trail_atr_mult * atr)
    pos.stop = max(pos.stop, min(new_stop, close * 0.999))
