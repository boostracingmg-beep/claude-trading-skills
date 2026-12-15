"""Broker factory. Paper is the default for every asset class; live needs explicit opt-in."""

from __future__ import annotations

from pathlib import Path

from autotrader.assets import B3, CRYPTO, FOREX, STOCK
from autotrader.brokers.base import Broker
from autotrader.config import AppConfig, assert_live_allowed


def make_broker(cfg: AppConfig, base_dir: Path) -> Broker:
    assert_live_allowed(cfg)
    b = cfg.broker
    live = b.mode == "live"
    cache: dict[str, Broker] = {}

    def get(name: str) -> Broker:
        if name not in cache:
            if name == "paper":
                from autotrader.brokers.paper import PaperBroker

                cache[name] = PaperBroker(
                    starting_cash=b.paper_starting_cash,
                    slippage_bps=b.slippage_bps,
                    commission_per_share=b.commission_per_share,
                    state_path=base_dir / cfg.state_dir / "paper_broker.json",
                )
            elif name == "alpaca":
                from autotrader.brokers.alpaca import AlpacaBroker

                cache[name] = AlpacaBroker(live=live)
            elif name == "mt5":
                from autotrader.brokers.mt5 import MT5Broker

                cache[name] = MT5Broker(live=live, suffix=b.mt5_symbol_suffix)
            elif name == "oanda":
                from autotrader.brokers.oanda import OandaBroker

                cache[name] = OandaBroker(live=live)
            else:
                raise ValueError(name)
        return cache[name]

    crypto = b.name if b.crypto == "same" else b.crypto
    # B3 always simulated locally (no free broker API for B3)
    routes = {STOCK: get(b.name), CRYPTO: get(crypto), FOREX: get(b.forex), B3: get("paper")}
    if len({id(x) for x in routes.values()}) == 1:
        return routes[STOCK]
    from autotrader.brokers.router import RoutingBroker

    return RoutingBroker(routes)
