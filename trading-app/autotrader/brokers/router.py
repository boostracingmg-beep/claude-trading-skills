"""Routes each symbol to the broker for its asset class and sums the accounts."""

from __future__ import annotations

from autotrader.assets import asset_class
from autotrader.brokers.base import Account, Broker, BrokerPosition, OrderResult


class RoutingBroker(Broker):
    name = "router"

    def __init__(self, routes: dict[str, Broker]):
        self.routes = routes  # asset class -> broker (same object may serve several)

    def _unique(self) -> list[Broker]:
        seen, out = set(), []
        for b in self.routes.values():
            if id(b) not in seen:
                seen.add(id(b))
                out.append(b)
        return out

    def for_symbol(self, symbol: str) -> Broker:
        return self.routes[asset_class(symbol)]

    def mark(self, prices: dict[str, float]) -> None:
        for b in self._unique():
            if hasattr(b, "mark"):
                b.mark(prices)

    def get_account(self) -> Account:
        accts = [b.get_account() for b in self._unique()]
        return Account(
            equity=sum(a.equity for a in accts),
            cash=sum(a.cash for a in accts),
            buying_power=sum(a.buying_power for a in accts),
        )

    def buying_power_for(self, symbol: str) -> float:
        return self.for_symbol(symbol).get_account().buying_power

    def get_positions(self) -> list[BrokerPosition]:
        out: list[BrokerPosition] = []
        for b in self._unique():
            out.extend(b.get_positions())
        return out

    def buy(self, symbol, qty, ref_price, stop_loss=None, take_profit=None, client_order_id=""):
        return self.for_symbol(symbol).buy(
            symbol, qty, ref_price, stop_loss, take_profit, client_order_id
        )

    def supports_short(self, symbol: str) -> bool:
        return self.for_symbol(symbol).supports_short(symbol)

    def sell_short(
        self, symbol, qty, ref_price, stop_loss=None, take_profit=None, client_order_id=""
    ):
        return self.for_symbol(symbol).sell_short(
            symbol, qty, ref_price, stop_loss, take_profit, client_order_id
        )

    def close_position(self, symbol, ref_price, reason="") -> OrderResult:
        return self.for_symbol(symbol).close_position(symbol, ref_price, reason)
