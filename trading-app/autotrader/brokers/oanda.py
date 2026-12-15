"""OANDA v20 REST broker for forex. Practice (demo) account by default: free.

Keys come only from the environment: OANDA_API_TOKEN and OANDA_ACCOUNT_ID.
Only long positions in USD-quoted pairs are opened; stop-loss and
take-profit are attached on fill so they live on OANDA's servers.
"""

from __future__ import annotations

import os
import sys
import time

from autotrader.assets import from_oanda_instrument, oanda_instrument
from autotrader.brokers.base import Account, Broker, BrokerPosition, OrderResult

PRACTICE_URL = "https://api-fxpractice.oanda.com"
LIVE_URL = "https://api-fxtrade.oanda.com"
TIMEOUT = 20


class OandaError(RuntimeError):
    pass


class OandaBroker(Broker):
    name = "oanda"

    def __init__(self, live: bool = False, session=None):
        token = os.environ.get("OANDA_API_TOKEN")
        self.account_id = os.environ.get("OANDA_ACCOUNT_ID")
        if not token or not self.account_id:
            raise OandaError("set OANDA_API_TOKEN and OANDA_ACCOUNT_ID in the environment")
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
        self.session.headers.update(
            {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        )
        self.base = LIVE_URL if live else PRACTICE_URL
        self.live = live

    def _req(self, method: str, path: str, **kwargs):
        url = f"{self.base}/v3/accounts/{self.account_id}{path}"
        for attempt in range(4):
            resp = self.session.request(method, url, timeout=TIMEOUT, **kwargs)
            if resp.status_code == 429 and attempt < 3:
                time.sleep(2**attempt)
                continue
            if resp.status_code >= 400:
                raise OandaError(f"{method} {path} -> HTTP {resp.status_code}: {resp.text[:300]}")
            return resp.json() if resp.content else {}
        raise OandaError(f"{method} {path}: rate limited")

    def get_account(self) -> Account:
        a = self._req("GET", "/summary")["account"]
        return Account(float(a["NAV"]), float(a["balance"]), float(a["marginAvailable"]))

    def get_positions(self) -> list[BrokerPosition]:
        out = []
        for p in self._req("GET", "/openPositions").get("positions", []):
            sym = from_oanda_instrument(p["instrument"])
            units = float(p["long"]["units"])
            if units > 0:
                avg = float(p["long"]["averagePrice"])
                out.append(BrokerPosition(sym, units, avg, avg))
            short = float(p.get("short", {}).get("units") or 0)  # negative in OANDA
            if short < 0:
                avg = float(p["short"]["averagePrice"])
                out.append(BrokerPosition(sym, short, avg, avg))
        return out

    def supports_short(self, symbol: str) -> bool:
        return True  # forex: selling a pair is as natural as buying it

    def sell_short(
        self, symbol, qty, ref_price, stop_loss=None, take_profit=None, client_order_id=""
    ):
        r = self.buy(symbol, -abs(qty), ref_price, stop_loss, take_profit, client_order_id)
        r.side, r.qty = "sell_short", abs(qty)
        return r

    def buy(self, symbol, qty, ref_price, stop_loss=None, take_profit=None, client_order_id=""):
        order = {
            "type": "MARKET",
            "instrument": oanda_instrument(symbol),
            "units": str(int(qty)),
            "timeInForce": "FOK",
            "positionFill": "DEFAULT",
        }
        if stop_loss:
            order["stopLossOnFill"] = {"price": f"{stop_loss:.5f}"}
        if take_profit:
            order["takeProfitOnFill"] = {"price": f"{take_profit:.5f}"}
        if client_order_id:
            order["clientExtensions"] = {"id": client_order_id[:100]}
        try:
            r = self._req("POST", "/orders", json={"order": order})
        except OandaError as exc:
            return OrderResult(ok=False, symbol=symbol, side="buy", qty=qty, message=str(exc))
        fill = r.get("orderFillTransaction")
        if not fill:
            reason = (r.get("orderCancelTransaction") or {}).get("reason", "not filled")
            return OrderResult(ok=False, symbol=symbol, side="buy", qty=qty, message=reason)
        return OrderResult(
            True, fill.get("id", ""), symbol, "buy", qty, float(fill["price"]), "filled"
        )

    def close_position(self, symbol, ref_price, reason=""):
        held = {p.symbol: p.qty for p in self.get_positions()}
        short = held.get(symbol, 0) < 0
        side = "short" if short else "long"
        try:
            r = self._req(
                "PUT",
                f"/positions/{oanda_instrument(symbol)}/close",
                json={f"{side}Units": "ALL"},
            )
        except OandaError as exc:
            return OrderResult(ok=False, symbol=symbol, side="sell", message=str(exc))
        fill = r.get(f"{side}OrderFillTransaction") or {}
        price = float(fill["price"]) if fill.get("price") else None
        units = abs(float(fill.get("units") or 0))
        return OrderResult(
            True,
            fill.get("id", ""),
            symbol,
            "buy_to_cover" if short else "sell",
            units,
            price,
            "filled",
            reason,
        )
