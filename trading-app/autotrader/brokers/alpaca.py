"""Alpaca REST broker (US stocks). Paper endpoint by default; free account.

Keys come only from the environment (ALPACA_API_KEY / ALPACA_SECRET_KEY),
never from config files. The live endpoint is used only when the config and
environment both allow live trading (see config.assert_live_allowed).
"""

from __future__ import annotations

import os
import sys
import time

from autotrader.brokers.base import Account, Broker, BrokerPosition, OrderResult

PAPER_URL = "https://paper-api.alpaca.markets"
LIVE_URL = "https://api.alpaca.markets"
TIMEOUT = 20


class AlpacaError(RuntimeError):
    pass


class AlpacaBroker(Broker):
    name = "alpaca"

    def __init__(self, live: bool = False, session=None):
        key = os.environ.get("ALPACA_API_KEY")
        secret = os.environ.get("ALPACA_SECRET_KEY")
        if not key or not secret:
            raise AlpacaError("set ALPACA_API_KEY and ALPACA_SECRET_KEY in the environment")
        if session is None:
            try:
                import requests
            except ImportError:
                print(
                    "error: requests is not installed; pip install -r requirements.txt",
                    file=sys.stderr,
                )
                raise
            session = requests.Session()
        self.session = session
        self.session.headers.update({"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
        self.base = LIVE_URL if live else PAPER_URL
        self.live = live

    def _req(self, method: str, path: str, **kwargs):
        for attempt in range(4):
            resp = self.session.request(method, self.base + path, timeout=TIMEOUT, **kwargs)
            if resp.status_code == 429 and attempt < 3:
                time.sleep(2**attempt)
                continue
            if resp.status_code >= 400:
                raise AlpacaError(f"{method} {path} -> HTTP {resp.status_code}: {resp.text[:300]}")
            return resp.json() if resp.content else None
        raise AlpacaError(f"{method} {path}: rate limited")

    def get_account(self) -> Account:
        a = self._req("GET", "/v2/account")
        return Account(float(a["equity"]), float(a["cash"]), float(a["buying_power"]))

    def get_positions(self) -> list[BrokerPosition]:
        return [
            BrokerPosition(
                p["symbol"], float(p["qty"]), float(p["avg_entry_price"]), float(p["current_price"])
            )
            for p in self._req("GET", "/v2/positions")
            if p.get("side", "long") == "long"
        ]

    def buy(self, symbol, qty, ref_price, stop_loss=None, take_profit=None, client_order_id=""):
        body = {
            "symbol": symbol,
            "qty": str(int(qty)),
            "side": "buy",
            "type": "market",
            "time_in_force": "day",
        }
        if client_order_id:
            body["client_order_id"] = client_order_id
        if stop_loss and take_profit:
            # Server-side protection survives an app crash.
            body["order_class"] = "bracket"
            body["time_in_force"] = "gtc"
            body["stop_loss"] = {"stop_price": f"{stop_loss:.2f}"}
            body["take_profit"] = {"limit_price": f"{take_profit:.2f}"}
        try:
            o = self._req("POST", "/v2/orders", json=body)
        except AlpacaError as exc:
            return OrderResult(ok=False, symbol=symbol, side="buy", qty=qty, message=str(exc))
        return OrderResult(True, o["id"], symbol, "buy", qty, None, o.get("status", ""))

    def close_position(self, symbol, ref_price, reason=""):
        try:
            for o in self._req("GET", "/v2/orders", params={"status": "open", "symbols": symbol}):
                self._req("DELETE", f"/v2/orders/{o['id']}")
            o = self._req("DELETE", f"/v2/positions/{symbol}")
        except AlpacaError as exc:
            return OrderResult(ok=False, symbol=symbol, side="sell", message=str(exc))
        return OrderResult(
            True,
            (o or {}).get("id", ""),
            symbol,
            "sell",
            float((o or {}).get("qty") or 0),
            None,
            (o or {}).get("status", ""),
            reason,
        )
