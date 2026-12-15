"""Alpaca REST broker (US stocks). Paper endpoint by default; free account.

Keys come only from the environment (ALPACA_API_KEY / ALPACA_SECRET_KEY),
never from config files. The live endpoint is used only when the config and
environment both allow live trading (see config.assert_live_allowed).
"""

from __future__ import annotations

import os
import sys
import time

from autotrader.assets import CRYPTO, STOCK, alpaca_symbol, asset_class, from_alpaca_symbol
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
                from_alpaca_symbol(p["symbol"], p.get("asset_class", "")),
                abs(float(p["qty"])) * (-1 if p.get("side") == "short" else 1),
                float(p["avg_entry_price"]),
                float(p["current_price"]),
            )
            for p in self._req("GET", "/v2/positions")
        ]  # short positions come with a negative qty

    def buy(self, symbol, qty, ref_price, stop_loss=None, take_profit=None, client_order_id=""):
        crypto = asset_class(symbol) == CRYPTO
        body = {
            "symbol": alpaca_symbol(symbol),
            "qty": f"{qty:.6f}".rstrip("0").rstrip(".") if crypto else str(int(qty)),
            "side": "buy",
            "type": "market",
            # Crypto trades 24/7 and Alpaca accepts gtc/ioc for it, not day.
            "time_in_force": "gtc" if crypto else "day",
        }
        if client_order_id:
            body["client_order_id"] = client_order_id
        # Alpaca has no bracket orders for crypto: exits are managed by the app.
        if stop_loss and take_profit and not crypto:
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

    def supports_short(self, symbol: str) -> bool:
        return asset_class(symbol) == STOCK  # Alpaca does not short crypto

    def sell_short(
        self, symbol, qty, ref_price, stop_loss=None, take_profit=None, client_order_id=""
    ):
        if not self.supports_short(symbol):
            return OrderResult(
                ok=False,
                symbol=symbol,
                side="sell_short",
                qty=qty,
                message="Alpaca: no crypto shorts",
            )
        try:
            asset = self._req("GET", f"/v2/assets/{alpaca_symbol(symbol)}")
        except AlpacaError as exc:
            return OrderResult(
                ok=False, symbol=symbol, side="sell_short", qty=qty, message=str(exc)
            )
        if not (asset.get("shortable") and asset.get("easy_to_borrow")):
            return OrderResult(
                ok=False,
                symbol=symbol,
                side="sell_short",
                qty=qty,
                message="not shortable/easy to borrow",
            )
        body = {
            "symbol": alpaca_symbol(symbol),
            "qty": str(int(qty)),  # no fractional shorts
            "side": "sell",
            "type": "market",
            "time_in_force": "day",
        }
        if client_order_id:
            body["client_order_id"] = client_order_id
        if stop_loss and take_profit:
            body["order_class"] = "bracket"
            body["time_in_force"] = "gtc"
            body["stop_loss"] = {"stop_price": f"{stop_loss:.2f}"}  # above entry
            body["take_profit"] = {"limit_price": f"{take_profit:.2f}"}  # below entry
        try:
            o = self._req("POST", "/v2/orders", json=body)
        except AlpacaError as exc:
            return OrderResult(
                ok=False, symbol=symbol, side="sell_short", qty=qty, message=str(exc)
            )
        return OrderResult(True, o["id"], symbol, "sell_short", qty, None, o.get("status", ""))

    def close_position(self, symbol, ref_price, reason=""):
        try:
            orders = self._req(
                "GET", "/v2/orders", params={"status": "open", "symbols": alpaca_symbol(symbol)}
            )
            for o in orders:
                self._req("DELETE", f"/v2/orders/{o['id']}")
            o = self._req("DELETE", f"/v2/positions/{alpaca_symbol(symbol).replace('/', '')}")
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
