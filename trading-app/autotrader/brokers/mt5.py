"""MetaTrader 5 broker for forex (Windows). Use a FREE demo account from any MT5 broker.

Design follows the pitfalls documented in the mt5-python-bridge-for-forex-bots
skill (himanshuj16/algo-trading-skills, Apache-2.0); this is an independent
implementation, not a copy:

* read volume_min/max/step and stops level from ``symbol_info`` (never assume 0.01);
* map the SYMBOL_FILLING_MODE bitmask (FOK=1, IOC=2) to the ORDER_FILLING enum (FOK=0, IOC=1);
* validate SL below and TP above the entry for a buy, with a sub-point tolerance;
* send each deal exactly once with the current Ask/Bid; never resend after an
  ambiguous result (None, exception, 10012/10031...) because MT5 has no client
  order id; mark it for reconciliation by magic number instead;
* treat 10010 (partial fill) as executed with the broker-confirmed volume.

Requires the official ``MetaTrader5`` package (Windows x86-64) and a running,
logged-in MT5 terminal with Algorithmic Trading enabled. Quantities from the
engine are in base-currency units and are converted to lots here.
"""

from __future__ import annotations

import math
import os
import sys

from autotrader.brokers.base import Account, Broker, BrokerPosition, OrderResult

DONE, DONE_PARTIAL, PLACED = 10009, 10010, 10008
RETRYABLE = {10004, 10020, 10021, 10024}
AMBIGUOUS = {10011, 10012, 10028, 10031}
RETCODE_HINTS = {
    10027: "Algorithmic Trading is disabled in the MT5 terminal (button 'Algo Trading')",
    10030: "filling mode not supported by the symbol",
    10014: "invalid volume",
    10016: "stops too close to the price",
    10019: "not enough money",
    10018: "market closed",
}
FILLING_FOK_BIT, FILLING_IOC_BIT = 1, 2
ORDER_FILLING_FOK, ORDER_FILLING_IOC = 0, 1


class MT5Error(RuntimeError):
    pass


def _load_mt5():
    try:
        import MetaTrader5 as mt5  # noqa: N813
    except ImportError as exc:
        print(
            "error: the MetaTrader5 package is missing (Windows only): pip install MetaTrader5",
            file=sys.stderr,
        )
        raise MT5Error("MetaTrader5 package not installed") from exc
    return mt5


def floor_to_step(value: float, step: float) -> float:
    if step <= 0:
        raise MT5Error("invalid volume_step from broker")
    n = math.floor(value / step + 1e-9)
    decimals = max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0
    return round(n * step, decimals + 2)


def filling_from_mask(mask: int) -> int | None:
    if mask & FILLING_FOK_BIT:
        return ORDER_FILLING_FOK
    if mask & FILLING_IOC_BIT:
        return ORDER_FILLING_IOC
    return None


class MT5Broker(Broker):
    name = "mt5"

    def __init__(self, live: bool = False, suffix: str = "", magic: int = 20261215, mt5=None):
        if magic <= 0:
            raise MT5Error("magic number must be positive")
        self.mt5 = mt5 or _load_mt5()
        self.suffix = suffix
        self.magic = magic
        login = os.environ.get("MT5_LOGIN")
        kwargs = {}
        if login:
            kwargs = {
                "login": int(login),
                "password": os.environ.get("MT5_PASSWORD", ""),
                "server": os.environ.get("MT5_SERVER", ""),
            }
        if not self.mt5.initialize(**kwargs):
            raise MT5Error(f"could not connect to the MT5 terminal: {self.mt5.last_error()}")
        info = self.mt5.account_info()
        if info is None:
            raise MT5Error("MT5 terminal is not logged in")
        # Safety: refuse a real-money account unless live trading was explicitly allowed.
        is_demo = getattr(info, "trade_mode", 0) == getattr(self.mt5, "ACCOUNT_TRADE_MODE_DEMO", 0)
        if not live and not is_demo:
            raise MT5Error("the MT5 terminal is logged into a REAL account; use a demo account")
        if getattr(info, "currency", "USD") != "USD":
            print(
                "warning: MT5 account currency is not USD; P&L shown in USD may be off",
                file=sys.stderr,
            )

    # ------------------------------------------------------------ helpers
    def _sym(self, symbol: str) -> str:
        return symbol.upper()[:-2] + self.suffix  # EURUSD=X -> EURUSD<suffix>

    def _unsym(self, mt5_symbol: str) -> str:
        base = mt5_symbol[: -len(self.suffix)] if self.suffix else mt5_symbol
        return base[:6] + "=X"

    def _spec(self, sym: str):
        info = self.mt5.symbol_info(sym)
        if info is None:
            self.mt5.symbol_select(sym, True)
            info = self.mt5.symbol_info(sym)
        if info is None:
            raise MT5Error(f"{sym}: symbol unavailable in this terminal (check broker suffix)")
        return info

    def _send(self, request: dict, symbol: str, side: str, qty: float) -> OrderResult:
        try:
            res = self.mt5.order_send(request)
        except Exception as exc:  # outcome unknown: do NOT resend
            return OrderResult(
                False,
                "",
                symbol,
                side,
                qty,
                None,
                "ambiguous",
                f"order_send raised {exc}; reconcile by magic before retrying",
            )
        if res is None:
            return OrderResult(
                False,
                "",
                symbol,
                side,
                qty,
                None,
                "ambiguous",
                f"order_send returned None ({self.mt5.last_error()}); reconcile first",
            )
        code = getattr(res, "retcode", None)
        if code in (DONE, DONE_PARTIAL):
            vol = getattr(res, "volume", None)
            if not vol:
                return OrderResult(
                    False,
                    str(getattr(res, "order", "")),
                    symbol,
                    side,
                    qty,
                    None,
                    "ambiguous",
                    "fill without confirmed volume; reconcile first",
                )
            status = "filled" if code == DONE else "partially_filled"
            return OrderResult(
                True,
                str(getattr(res, "order", "")),
                symbol,
                side,
                float(vol),
                float(getattr(res, "price", 0)) or None,
                status,
            )
        if code == PLACED:
            return OrderResult(
                False,
                str(getattr(res, "order", "")),
                symbol,
                side,
                qty,
                None,
                "placed",
                "accepted but not filled yet",
            )
        if code in AMBIGUOUS:
            return OrderResult(
                False,
                "",
                symbol,
                side,
                qty,
                None,
                "ambiguous",
                f"retcode {code}: outcome unknown; reconcile by magic before retrying",
            )
        kind = "retryable" if code in RETRYABLE else "rejected"
        hint = RETCODE_HINTS.get(code, getattr(res, "comment", ""))
        return OrderResult(False, "", symbol, side, qty, None, kind, f"retcode {code}: {hint}")

    # -------------------------------------------------------------- broker
    def get_account(self) -> Account:
        a = self.mt5.account_info()
        if a is None:
            raise MT5Error("MT5 account_info unavailable")
        return Account(float(a.equity), float(a.balance), float(a.margin_free))

    def get_positions(self) -> list[BrokerPosition]:
        out: dict[str, BrokerPosition] = {}
        for p in self.mt5.positions_get() or []:
            if p.magic != self.magic:
                continue
            spec = self._spec(p.symbol)
            units = p.volume * spec.trade_contract_size
            if p.type != self.mt5.POSITION_TYPE_BUY:
                units = -units  # sell (short) position
            sym = self._unsym(p.symbol)
            if sym in out:
                prev = out[sym]
                total = prev.qty + units
                prev.avg_entry_price = (
                    prev.avg_entry_price * prev.qty + p.price_open * units
                ) / total
                prev.qty = total
            else:
                out[sym] = BrokerPosition(sym, units, p.price_open, p.price_current)
        return list(out.values())

    def buy(self, symbol, qty, ref_price, stop_loss=None, take_profit=None, client_order_id=""):
        return self._open(symbol, qty, stop_loss, take_profit, short=False)

    def supports_short(self, symbol: str) -> bool:
        return True  # forex: selling a pair is as natural as buying it

    def sell_short(
        self, symbol, qty, ref_price, stop_loss=None, take_profit=None, client_order_id=""
    ):
        return self._open(symbol, qty, stop_loss, take_profit, short=True)

    def _open(self, symbol, qty, stop_loss, take_profit, short: bool):
        side = "sell_short" if short else "buy"
        sym = self._sym(symbol)
        try:
            spec = self._spec(sym)
        except MT5Error as exc:
            return OrderResult(False, "", symbol, side, qty, None, "rejected", str(exc))
        lots = floor_to_step(qty / spec.trade_contract_size, spec.volume_step)
        if lots < spec.volume_min:
            return OrderResult(
                False,
                "",
                symbol,
                side,
                qty,
                None,
                "rejected",
                f"size {lots} lots below broker minimum {spec.volume_min}",
            )
        lots = min(lots, spec.volume_max)
        filling = filling_from_mask(int(spec.filling_mode))
        if filling is None:
            return OrderResult(
                False,
                "",
                symbol,
                side,
                qty,
                None,
                "rejected",
                "symbol allows neither FOK nor IOC for market orders",
            )
        tick = self.mt5.symbol_info_tick(sym)
        if tick is None or not (tick.bid if short else tick.ask):
            return OrderResult(False, "", symbol, side, qty, None, "rejected", "no current quote")
        price = float(tick.bid if short else tick.ask)
        # Shorts mirror longs: stop above the price, target below.
        d = -1 if short else 1
        tol = spec.point * 1e-3
        min_dist = spec.trade_stops_level * spec.point
        sl = round(stop_loss, spec.digits) if stop_loss else 0.0
        tp = round(take_profit, spec.digits) if take_profit else 0.0
        if sl and (d * (price - sl) <= 0 or d * (price - sl) + tol < min_dist):
            return OrderResult(
                False,
                "",
                symbol,
                side,
                qty,
                None,
                "rejected",
                f"stop {sl} invalid for price {price}",
            )
        if tp and (d * (tp - price) <= 0 or d * (tp - price) + tol < min_dist):
            return OrderResult(
                False,
                "",
                symbol,
                side,
                qty,
                None,
                "rejected",
                f"target {tp} invalid for price {price}",
            )
        request = {
            "action": self.mt5.TRADE_ACTION_DEAL,
            "symbol": sym,
            "volume": lots,
            "type": self.mt5.ORDER_TYPE_SELL if short else self.mt5.ORDER_TYPE_BUY,
            "price": price,
            "sl": sl,
            "tp": tp,
            "deviation": 20,
            "magic": self.magic,
            "comment": "autotrader",
            "type_time": self.mt5.ORDER_TIME_GTC,
            "type_filling": filling,
        }
        res = self._send(request, symbol, side, qty)
        if res.ok:
            res.qty = res.qty * spec.trade_contract_size  # back to units
        return res

    def close_position(self, symbol, ref_price, reason=""):
        sym = self._sym(symbol)
        mine = [p for p in (self.mt5.positions_get(symbol=sym) or []) if p.magic == self.magic]
        if not mine:
            return OrderResult(False, "", symbol, "sell", 0, None, "rejected", "no position")
        spec = self._spec(sym)
        filling = filling_from_mask(int(spec.filling_mode))
        last = None
        total_units = 0.0
        for p in mine:
            tick = self.mt5.symbol_info_tick(sym)
            is_long = p.type == self.mt5.POSITION_TYPE_BUY
            px = (tick.bid if is_long else tick.ask) if tick else ref_price
            request = {
                "action": self.mt5.TRADE_ACTION_DEAL,
                "symbol": sym,
                "volume": p.volume,
                # close a buy with a sell, a sell (short) with a buy
                "type": self.mt5.ORDER_TYPE_SELL if is_long else self.mt5.ORDER_TYPE_BUY,
                "position": p.ticket,
                "price": float(px),
                "deviation": 20,
                "magic": self.magic,
                "comment": f"autotrader {reason}"[:31],
                "type_time": self.mt5.ORDER_TIME_GTC,
                "type_filling": ORDER_FILLING_IOC if filling is None else filling,
            }
            last = self._send(request, symbol, "sell", p.volume)
            if not last.ok:
                return last
            total_units += last.qty * spec.trade_contract_size
        last.qty = total_units
        last.message = reason
        return last
