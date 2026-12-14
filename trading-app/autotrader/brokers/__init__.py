"""Broker factory. Paper is the default; live requires explicit opt-in."""

from __future__ import annotations

from pathlib import Path

from autotrader.brokers.base import Broker
from autotrader.config import AppConfig, assert_live_allowed


def make_broker(cfg: AppConfig, base_dir: Path) -> Broker:
    assert_live_allowed(cfg)
    b = cfg.broker
    if b.name == "paper":
        from autotrader.brokers.paper import PaperBroker

        return PaperBroker(
            starting_cash=b.paper_starting_cash,
            slippage_bps=b.slippage_bps,
            commission_per_share=b.commission_per_share,
            state_path=base_dir / cfg.state_dir / "paper_broker.json",
        )
    from autotrader.brokers.alpaca import AlpacaBroker

    return AlpacaBroker(live=(b.mode == "live"))
