"""Crypto breakout mode: daily 24-day breakout, long AND short, on its own paper account.

Rules (chosen 2014-2021, checked out of sample 2022-2026, see the project report
teste_daytrade_cripto.md):

* Long when the daily close breaks above the highest high of the prior 24 days
  and yesterday's close was above its 50-day average.
* Short when the close breaks below the lowest low of the prior 24 days and
  yesterday's close was below its 50-day average.
* Stop 3 x ATR(24); target 6 x the stop distance; exit after 20 days; an
  opposite signal closes the trade and opens the other side.
* Risk 1% of this account per trade, at most ~1/3 of it in one coin, no leverage.

Hourly day-trading versions lost after real costs, so this mode uses closed daily
bars only; stops and targets are checked against the live price on every tick.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from autotrader.assets import CRYPTO, QTY_STEP
from autotrader.brokers.paper import PaperBroker
from autotrader.config import AppConfig, CryptoBreakoutConfig
from autotrader.data import parallel_map
from autotrader.journal import Journal
from autotrader.markets import last_closed_bar
from autotrader.positions import ManagedPosition
from autotrader.risk import RiskGuard


def features(df: pd.DataFrame, cfg: CryptoBreakoutConfig) -> pd.DataFrame:
    c, h, lo = df["close"], df["high"], df["low"]
    tr = pd.concat([h - lo, (h - c.shift()).abs(), (lo - c.shift()).abs()], axis=1).max(axis=1)
    f = pd.DataFrame(index=df.index)
    f["atr"] = tr.rolling(cfg.atr_period).mean()
    f["hi"] = h.shift(1).rolling(cfg.lookback).max()
    f["lo"] = lo.shift(1).rolling(cfg.lookback).min()
    f["trend"] = np.sign(c.shift(1) - c.rolling(cfg.trend_sma).mean().shift(1))
    return f


def signals(df: pd.DataFrame, cfg: CryptoBreakoutConfig) -> pd.Series:
    """+1 long, -1 short, 0 nothing, per closed daily bar (no lookahead)."""
    f = features(df, cfg)
    c = df["close"]
    long_ = (c > f["hi"]) & (f["trend"] > 0)
    short = (c < f["lo"]) & (f["trend"] < 0)
    if not cfg.shorts:
        short &= False
    return pd.Series(np.where(long_, 1, np.where(short, -1, 0)), index=df.index)


def levels(entry: float, side: int, atr: float, cfg: CryptoBreakoutConfig) -> tuple[float, float]:
    dist = cfg.stop_atr * atr
    return entry - side * dist, entry + side * cfg.target_r * dist


def size(equity: float, entry: float, stop: float, cfg: CryptoBreakoutConfig) -> float:
    dist = abs(entry - stop)
    if dist <= 0 or entry <= 0:
        return 0.0
    qty = min(equity * cfg.risk_pct / 100 / dist, equity * cfg.max_position_frac / entry)
    step = QTY_STEP[CRYPTO]
    return round(int(qty / step) * step, 6)


@dataclass
class TickReport:
    exits: list[dict] = field(default_factory=list)
    entries: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    halted: str = ""


class CryptoBreakoutEngine:
    def __init__(self, cfg: AppConfig, base: Path, provider):
        self.cfg = cfg
        self.ccfg = cfg.crypto_breakout
        self.dir = base / cfg.state_dir / "crypto_breakout"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.provider = provider
        b = cfg.broker
        self.broker = PaperBroker(
            starting_cash=self.ccfg.capital,
            slippage_bps=max(b.slippage_bps, 15.0),  # 0.10% fee + 0.05% slippage per side
            commission_per_share=0.0,
            state_path=self.dir / "paper_broker.json",
        )
        self.journal = Journal(self.dir / "journal.sqlite")
        risk = copy.deepcopy(cfg.risk)
        risk.max_position_pct = 100 * self.ccfg.max_position_frac + 1.0
        risk.max_open_positions = len(self.ccfg.symbols)
        risk.max_order_notional = self.ccfg.capital * 10  # sized by risk_pct + position cap
        self.guard = RiskGuard(risk, self.dir / "risk_state.json", base_dir=base)
        if self.broker.rebased:
            self.guard.reset_baseline("capital set by the shared-capital split")
        self.state_path = self.dir / "state.json"

    def state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_state(self, st: dict) -> None:
        self.state_path.write_text(json.dumps(st, indent=1), encoding="utf-8")

    # ------------------------------------------------------------------ run
    def run_once(self, now: datetime | None = None) -> TickReport:
        rep = TickReport()
        syms = sorted(set(self.ccfg.symbols) | set(self.journal.load_positions()))
        cut = last_closed_bar(CRYPTO, now)
        got, errors = parallel_map(lambda s: self.provider.history(s, fresh_after=cut), syms)
        for s, exc in errors.items():
            self.journal.event(f"crypto breakout data error {s}: {exc}", "warning")
        prices = {s: float(df["close"].iloc[-1]) for s, df in got.items() if len(df)}
        self.broker.mark(prices)
        acct = self.broker.get_account()
        today = (now or datetime.now()).date()
        self.guard.update_equity(acct.equity, today)
        self.journal.equity(acct.equity, acct.cash, today.isoformat())
        managed = self.journal.load_positions()

        if self.guard.kill_switch_engaged():
            for s, pos in managed.items():
                self._close(pos, prices.get(s, pos.entry_price), "kill_switch", today, rep)
            rep.halted = "kill switch"
            return rep

        # 0) coins removed from the config (e.g. ETH/SOL): close what is left
        for s, pos in list(managed.items()):
            if s not in self.ccfg.symbols and s in prices:
                self._close(pos, prices[s], "removed_from_config", today, rep)
                managed.pop(s)

        # 1) live stop / target on every tick
        for s, pos in list(managed.items()):
            px = prices.get(s)
            if px is None:
                continue
            hit_stop = px <= pos.stop if pos.side == "long" else px >= pos.stop
            hit_tgt = px >= pos.target if pos.side == "long" else px <= pos.target
            if hit_stop or hit_tgt:
                self._close(pos, px, "stop" if hit_stop else "target", today, rep)
                managed.pop(s)

        # 2) new closed daily bar: time stop, opposite signal, entries
        st = self.state()
        last = st.setdefault("last_bar", {})
        for s, df in got.items():
            if s not in self.ccfg.symbols:
                continue
            closed = df[df.index <= pd.Timestamp(cut)]
            if len(closed) < max(self.ccfg.trend_sma, self.ccfg.lookback) + 2:
                continue
            bar = str(closed.index[-1].date())
            if last.get(s) == bar:
                continue
            last[s] = bar
            sig = int(signals(closed, self.ccfg).iloc[-1])
            atr = float(features(closed, self.ccfg)["atr"].iloc[-1])
            px = prices[s]
            pos = managed.get(s)
            if pos is not None:
                pos.bars_held += 1
                pos.last_bar = bar
                side = 1 if pos.side == "long" else -1
                if pos.bars_held >= self.ccfg.max_hold_days:
                    self._close(pos, px, "time_stop", today, rep)
                    pos = None
                elif sig == -side:
                    self._close(pos, px, "opposite_signal", today, rep)
                    pos = None
                else:
                    self.journal.save_position(pos)
            if pos is None and sig != 0 and atr > 0:
                self._open(s, sig, px, atr, bar, today, rep)
        self._save_state(st)
        return rep

    def _open(self, s, side, px, atr, bar, today, rep) -> None:
        acct = self.broker.get_account()
        stop, target = levels(px, side, atr, self.ccfg)
        qty = size(acct.equity, px, stop, self.ccfg)
        if qty <= 0:
            return
        open_syms = {p.symbol for p in self.broker.get_positions()}
        ok, why = self.guard.can_open(s, qty, px, acct.equity, open_syms)
        if not ok:
            rep.skipped.append({"symbol": s, "reason": why})
            self.journal.event(f"crypto breakout skip {s}: {why}")
            return
        res = self.broker.buy(s, qty, px) if side > 0 else self.broker.sell_short(s, qty, px)
        self.guard.record_order()
        self.journal.order(res, px)
        if not res.ok:
            rep.skipped.append({"symbol": s, "reason": res.message})
            return
        fill = res.fill_price or px
        stop, target = levels(fill, side, atr, self.ccfg)
        pos = ManagedPosition(
            s, qty, fill, str(today), stop, target, stop, fill, 0, bar, 0,
            "long" if side > 0 else "short",
        )  # fmt: skip
        self.journal.save_position(pos)
        rep.entries.append({"symbol": s, "side": pos.side, "qty": qty, "price": fill})
        self.journal.event(
            f"crypto breakout {'COMPRA' if side > 0 else 'VENDA'} {s} {qty} @ {fill:.2f} "
            f"stop {stop:.2f} alvo {target:.2f}"
        )

    def _close(self, pos: ManagedPosition, px: float, reason: str, today, rep) -> None:
        res = self.broker.close_position(pos.symbol, px, reason)
        self.journal.order(res, px)
        if res.ok:
            self.journal.close_trade(pos, str(today), res.fill_price or px, reason)
            rep.exits.append({"symbol": pos.symbol, "reason": reason, "price": res.fill_price})
        else:
            self.journal.drop_position(pos.symbol)

    # --------------------------------------------------------------- status
    def status(self) -> dict:
        acct = self.broker.get_account()
        managed = self.journal.load_positions()
        positions = []
        for p in self.broker.get_positions():
            m = managed.get(p.symbol)
            side = "short" if p.qty < 0 else "long"
            qty = abs(p.qty)
            sign = -1 if side == "short" else 1
            pnl = sign * (p.current_price - p.avg_entry_price) * qty
            positions.append(
                {
                    "symbol": p.symbol,
                    "side": side,
                    "qty": qty,
                    "entry": p.avg_entry_price,
                    "price": p.current_price,
                    "stop": m.stop if m else None,
                    "target": m.target if m else None,
                    "days": m.bars_held if m else 0,
                    "pnl": pnl,
                    "pnl_pct": 100 * sign * (p.current_price / p.avg_entry_price - 1)
                    if p.avg_entry_price
                    else None,
                }
            )
        trades = self.journal.rows("trades", 200) if hasattr(self.journal, "rows") else []
        return {
            "equity": acct.equity,
            "cash": acct.cash,
            "capital": self.ccfg.capital,
            "return_pct": 100 * (acct.equity / self.ccfg.capital - 1),
            "positions": positions,
            "closed_trades": len(trades),
            "breaker": self.guard.state.breaker_reason if self.guard.state.breaker_tripped else "",
        }


# ------------------------------------------------------------------ backtest
COST = 0.0015  # 0.10% fee + 0.05% slippage per side
FUNDING_PER_DAY = 0.0003  # shorts: 0.01% every 8 h


def backtest(df: pd.DataFrame, cfg: CryptoBreakoutConfig, capital: float = 10_000.0) -> pd.Series:
    """Daily equity of the rules on one coin: enter at the next open, stop/target
    checked on each bar's high/low (stop first), time stop, flip on the opposite
    signal. Same rules as the live engine."""
    f = features(df, cfg)
    sig = signals(df, cfg).to_numpy()
    o, h, lo, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    atr = f["atr"].to_numpy()
    eq, pos, curve = 1.0, 0, []
    entry = stop = tgt = frac = 0.0
    ei = 0
    start = max(cfg.trend_sma, cfg.lookback, cfg.atr_period) + 1
    for i in range(len(c)):
        if i < start:
            curve.append(eq)
            continue
        if pos:
            ex = None
            if pos == 1:
                if lo[i] <= stop:
                    ex = min(o[i], stop)
                elif h[i] >= tgt:
                    ex = max(o[i], tgt)
            else:
                if h[i] >= stop:
                    ex = max(o[i], stop)
                elif lo[i] <= tgt:
                    ex = min(o[i], tgt)
            held = i - ei
            if ex is None and (held >= cfg.max_hold_days or sig[i] == -pos):
                ex = c[i]
            if ex is not None:
                fund = FUNDING_PER_DAY * held if pos == -1 else 0.0
                eq *= 1 + frac * (pos * (ex / entry - 1) - 2 * COST - fund)
                pos = 0
        mark = eq
        if pos:
            mark = eq * (1 + frac * pos * (c[i] / entry - 1))
        curve.append(mark)
        if not pos and i + 1 < len(c) and sig[i] != 0 and atr[i] > 0:
            pos, ei, entry = int(sig[i]), i + 1, o[i + 1]
            dist = cfg.stop_atr * atr[i]
            stop, tgt = entry - pos * dist, entry + pos * cfg.target_r * dist
            frac = min(cfg.max_position_frac, cfg.risk_pct / 100 / (dist / entry))
    return pd.Series(curve, index=df.index) * capital
