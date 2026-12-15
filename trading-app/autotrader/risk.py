"""Position sizing and hard safety limits (spend limits, circuit breaker, kill switch).

Patterns follow the llm-trading-agent-security guidance: limits are enforced in
code before any order reaches a broker, and they fail closed.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from autotrader.config import RiskConfig


def size_position(
    equity: float,
    entry: float,
    stop: float,
    cfg: RiskConfig,
    buying_power: float | None = None,
    step: float = 1.0,
    risk_multiplier: float = 1.0,
    side: str = "long",
) -> float:
    """Quantity (multiple of ``step``) so a stop-out loses ~risk_per_trade_pct of equity.

    ``step`` is 1 for shares and forex units, 0.000001 for crypto.
    """
    if equity <= 0 or entry <= 0 or stop <= 0:
        return 0
    distance = stop - entry if side == "short" else entry - stop
    if distance <= 0:
        return 0
    risk_pct = min(cfg.risk_per_trade_pct * max(risk_multiplier, 0.0), cfg.max_risk_per_trade_pct)
    risk_dollars = equity * risk_pct / 100
    qty = risk_dollars / distance
    caps = [
        equity * cfg.max_position_pct / 100,
        cfg.max_order_notional,
    ]
    if buying_power is not None:
        caps.append(max(buying_power, 0.0))
    max_notional = min(caps)
    qty = min(qty, max_notional / entry)
    units = math.floor(qty / step + 1e-9)
    out = round(units * step, 6)
    return int(out) if step >= 1 else out


def confluence_multiplier(cfg: RiskConfig, confluences: int, counted: bool = True) -> float:
    """Risk multiplier for a confluence count: the highest table row <= count.

    Below the lowest row -> 0 (no trade). Without fundamentals the count is not
    comparable, so the base risk (1.0) is used.
    """
    if not counted:
        return 1.0
    rows = sorted((int(k), float(v)) for k, v in cfg.confluence_risk_multipliers.items())
    mult = 0.0
    for count, value in rows:
        if confluences >= count:
            mult = value
    return mult


@dataclass
class GuardState:
    day: str = ""
    day_start_equity: float = 0.0
    peak_equity: float = 0.0
    orders_today: int = 0
    breaker_tripped: bool = False
    breaker_reason: str = ""
    events: list[str] = field(default_factory=list)


class RiskGuard:
    """Stateful pre-trade checks. State persists to JSON so restarts keep limits."""

    def __init__(
        self, cfg: RiskConfig, state_path: str | Path | None = None, base_dir: Path | None = None
    ):
        self.cfg = cfg
        self.base_dir = Path(base_dir) if base_dir else Path.cwd()
        self.state_path = Path(state_path) if state_path else None
        self.state = GuardState()
        if self.state_path and self.state_path.exists():
            self.state = GuardState(**json.loads(self.state_path.read_text(encoding="utf-8")))

    # ---------------------------------------------------------------- state
    def save(self) -> None:
        if self.state_path:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(asdict(self.state), indent=2), encoding="utf-8")

    @property
    def kill_switch_path(self) -> Path:
        p = Path(self.cfg.kill_switch_file)
        return p if p.is_absolute() else self.base_dir / p

    def kill_switch_engaged(self) -> bool:
        return self.kill_switch_path.exists()

    def engage_kill_switch(self, reason: str = "manual") -> None:
        self.kill_switch_path.parent.mkdir(parents=True, exist_ok=True)
        self.kill_switch_path.write_text(reason + "\n", encoding="utf-8")

    def release_kill_switch(self) -> None:
        if self.kill_switch_path.exists():
            self.kill_switch_path.unlink()

    def reset_breaker(self) -> None:
        self.state.breaker_tripped = False
        self.state.breaker_reason = ""
        self.save()

    def _trip(self, reason: str) -> None:
        if not self.state.breaker_tripped:
            self.state.breaker_tripped = True
            self.state.breaker_reason = reason
            self.state.events.append(reason)

    # ------------------------------------------------------------- updates
    def reset_baseline(self, reason: str = "capital changed") -> None:
        """New account size (e.g. the shared-capital split): restart peak/day equity.
        A tripped breaker is NOT released here; that stays a manual decision."""
        self.state.peak_equity = 0.0
        self.state.day = ""
        self.state.events.append(f"baseline reset: {reason}")
        self.save()

    def update_equity(self, equity: float, today: date) -> None:
        """Roll the trading day and trip the circuit breaker on loss limits."""
        key = today.isoformat()
        if self.state.day != key:
            self.state.day = key
            self.state.day_start_equity = equity
            self.state.orders_today = 0
        self.state.peak_equity = max(self.state.peak_equity, equity)
        if self.state.day_start_equity > 0:
            day_loss = 100 * (self.state.day_start_equity - equity) / self.state.day_start_equity
            if day_loss >= self.cfg.daily_loss_limit_pct:
                self._trip(f"{key}: daily loss {day_loss:.2f}% >= {self.cfg.daily_loss_limit_pct}%")
        if self.state.peak_equity > 0:
            dd = 100 * (self.state.peak_equity - equity) / self.state.peak_equity
            if dd >= self.cfg.max_drawdown_pct:
                self._trip(f"{key}: drawdown {dd:.2f}% >= {self.cfg.max_drawdown_pct}%")
        self.save()

    def record_order(self) -> None:
        self.state.orders_today += 1
        self.save()

    # -------------------------------------------------------------- checks
    def can_open(
        self, symbol: str, qty: float, price: float, equity: float, open_symbols: set[str]
    ) -> tuple[bool, str]:
        """Every new entry passes here. Exits are always allowed."""
        if self.kill_switch_engaged():
            return False, "kill switch engaged"
        if self.state.breaker_tripped:
            return False, f"circuit breaker tripped: {self.state.breaker_reason}"
        if qty <= 0:
            return False, "position size is zero"
        if symbol in open_symbols:
            return False, "already holding this symbol"
        if len(open_symbols) >= self.cfg.max_open_positions:
            return False, f"max open positions ({self.cfg.max_open_positions}) reached"
        if self.state.orders_today >= self.cfg.max_orders_per_day:
            return False, f"max orders per day ({self.cfg.max_orders_per_day}) reached"
        notional = qty * price
        if notional > self.cfg.max_order_notional + 1e-9:
            return (
                False,
                f"order notional {notional:.2f} above hard cap {self.cfg.max_order_notional}",
            )
        if equity > 0 and 100 * notional / equity > self.cfg.max_position_pct + 1e-9:
            return False, "position above max_position_pct of equity"
        return True, "ok"
