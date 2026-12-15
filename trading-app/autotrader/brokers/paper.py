"""Local paper broker: simulated fills with slippage and commission, JSON persisted."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from autotrader.brokers.base import Account, Broker, BrokerPosition, OrderResult


class PaperBroker(Broker):
    name = "paper"

    def __init__(
        self,
        starting_cash: float = 100_000.0,
        slippage_bps: float = 5.0,
        commission_per_share: float = 0.0,
        state_path: str | Path | None = None,
    ):
        self.slippage = slippage_bps / 10_000
        self.commission = commission_per_share
        self.state_path = Path(state_path) if state_path else None
        self.cash = starting_cash
        self.positions: dict[str, dict] = {}
        self.marks: dict[str, float] = {}
        if self.state_path and self.state_path.exists():
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.cash = data["cash"]
            self.positions = data["positions"]
            self.marks = data.get("marks", {})

    def _save(self) -> None:
        if self.state_path:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps(
                    {"cash": self.cash, "positions": self.positions, "marks": self.marks}, indent=2
                ),
                encoding="utf-8",
            )

    def mark(self, prices: dict[str, float]) -> None:
        self.marks.update(prices)
        self._save()

    def get_account(self) -> Account:
        value = sum(p["qty"] * self.marks.get(s, p["avg"]) for s, p in self.positions.items())
        equity = self.cash + value
        # Short sale proceeds sit in cash but are owed back: never spend them (no leverage).
        owed = sum(
            -p["qty"] * self.marks.get(s, p["avg"])
            for s, p in self.positions.items()
            if p["qty"] < 0
        )
        return Account(equity=equity, cash=self.cash, buying_power=max(self.cash - 2 * owed, 0.0))

    def supports_short(self, symbol: str) -> bool:
        return True  # simulated; which markets may short is decided by the config

    def sell_short(
        self, symbol, qty, ref_price, stop_loss=None, take_profit=None, client_order_id=""
    ):
        if qty <= 0:
            return OrderResult(
                ok=False, symbol=symbol, side="sell_short", message="qty must be > 0"
            )
        if symbol in self.positions:
            return OrderResult(ok=False, symbol=symbol, side="sell_short", message="already held")
        fill = ref_price * (1 - self.slippage)
        if qty * fill > self.get_account().buying_power + 1e-9:
            return OrderResult(
                ok=False, symbol=symbol, side="sell_short", message="insufficient buying power"
            )
        self.cash += qty * fill - qty * self.commission
        self.positions[symbol] = {"qty": -qty, "avg": fill}
        self.marks[symbol] = ref_price
        self._save()
        return OrderResult(
            True,
            client_order_id or uuid.uuid4().hex[:12],
            symbol,
            "sell_short",
            qty,
            fill,
            "filled",
        )

    def get_positions(self) -> list[BrokerPosition]:
        return [
            BrokerPosition(s, p["qty"], p["avg"], self.marks.get(s, p["avg"]))
            for s, p in self.positions.items()
        ]

    def buy(self, symbol, qty, ref_price, stop_loss=None, take_profit=None, client_order_id=""):
        if qty <= 0:
            return OrderResult(ok=False, symbol=symbol, side="buy", message="qty must be > 0")
        if self.positions.get(symbol, {}).get("qty", 0) < 0:
            return OrderResult(
                ok=False, symbol=symbol, side="buy", message="short open; close it first"
            )
        fill = ref_price * (1 + self.slippage)
        cost = qty * fill + qty * self.commission
        if cost > self.get_account().buying_power + 1e-9:
            return OrderResult(ok=False, symbol=symbol, side="buy", message="insufficient cash")
        self.cash -= cost
        pos = self.positions.get(symbol)
        if pos:
            total = pos["qty"] + qty
            pos["avg"] = (pos["avg"] * pos["qty"] + fill * qty) / total
            pos["qty"] = total
        else:
            self.positions[symbol] = {"qty": qty, "avg": fill}
        self.marks[symbol] = ref_price
        self._save()
        return OrderResult(
            True, client_order_id or uuid.uuid4().hex[:12], symbol, "buy", qty, fill, "filled"
        )

    def close_position(self, symbol, ref_price, reason=""):
        pos = self.positions.pop(symbol, None)
        if not pos:
            return OrderResult(ok=False, symbol=symbol, side="sell", message="no position")
        short = pos["qty"] < 0
        fill = ref_price * (1 + self.slippage) if short else ref_price * (1 - self.slippage)
        self.cash += pos["qty"] * fill - abs(pos["qty"]) * self.commission
        self.marks[symbol] = ref_price
        self._save()
        return OrderResult(
            True,
            uuid.uuid4().hex[:12],
            symbol,
            "buy_to_cover" if short else "sell",
            abs(pos["qty"]),
            fill,
            "filled",
            reason,
        )

    def reduce(self, symbol, qty, ref_price, reason=""):
        """Sell part of a long position (used by the monthly momentum rebalance)."""
        pos = self.positions.get(symbol)
        if not pos or pos["qty"] <= 0:
            return OrderResult(ok=False, symbol=symbol, side="sell", message="no long position")
        if qty >= pos["qty"] - 1e-9:
            return self.close_position(symbol, ref_price, reason)
        fill = ref_price * (1 - self.slippage)
        pos["qty"] -= qty
        self.cash += qty * fill - qty * self.commission
        self.marks[symbol] = ref_price
        self._save()
        return OrderResult(True, uuid.uuid4().hex[:12], symbol, "sell", qty, fill, "filled", reason)
