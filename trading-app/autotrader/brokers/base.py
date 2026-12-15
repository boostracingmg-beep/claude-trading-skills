"""Broker interface shared by the paper simulator and real brokers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class Account:
    equity: float
    cash: float
    buying_power: float


@dataclass
class BrokerPosition:
    symbol: str
    qty: float
    avg_entry_price: float
    current_price: float


@dataclass
class OrderResult:
    ok: bool
    order_id: str = ""
    symbol: str = ""
    side: str = ""
    qty: float = 0.0
    fill_price: float | None = None
    status: str = ""
    message: str = ""


class Broker(ABC):
    name = "base"

    @abstractmethod
    def get_account(self) -> Account: ...

    @abstractmethod
    def get_positions(self) -> list[BrokerPosition]: ...

    @abstractmethod
    def buy(
        self,
        symbol: str,
        qty: int,
        ref_price: float,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        client_order_id: str = "",
    ) -> OrderResult:
        """Market buy. Brokers that support it attach server-side stop/target."""

    @abstractmethod
    def close_position(self, symbol: str, ref_price: float, reason: str = "") -> OrderResult:
        """Cancel the symbol's open orders, then sell the whole position at market."""

    def supports_short(self, symbol: str) -> bool:
        """Whether this broker can open a short (sell) position on ``symbol``."""
        return False

    def sell_short(
        self,
        symbol: str,
        qty: float,
        ref_price: float,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        client_order_id: str = "",
    ) -> OrderResult:
        """Market sell to open a short. Brokers without short support refuse."""
        return OrderResult(
            ok=False, symbol=symbol, side="sell_short", qty=qty, message="short not supported"
        )

    def close_all(self, prices: dict[str, float], reason: str = "flatten") -> list[OrderResult]:
        return [
            self.close_position(p.symbol, prices.get(p.symbol, p.current_price), reason)
            for p in self.get_positions()
        ]
