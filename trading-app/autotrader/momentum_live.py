"""Runs the monthly momentum portfolio (momentum.py) on its own paper account.

Kept apart from the main strategy (own simulated cash, journal and risk state
under ``<state_dir>/momentum``) so the two never fight over a position.
Once per month, after the month's last daily bar has closed, it computes the
target weights and trades toward them at the current price. The shared kill
switch flattens it; its circuit breaker blocks buys but never sells.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from autotrader.assets import QTY_STEP, asset_class
from autotrader.brokers.paper import PaperBroker
from autotrader.config import AppConfig
from autotrader.data import parallel_map
from autotrader.journal import Journal
from autotrader.markets import last_closed_bar
from autotrader.momentum import MomentumConfig, signals_at, target_weights
from autotrader.positions import ManagedPosition
from autotrader.risk import RiskGuard


@dataclass
class RebalanceReport:
    signal_day: str = ""
    weights: dict = field(default_factory=dict)
    orders: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    halted: str = ""


class MomentumEngine:
    def __init__(self, cfg: AppConfig, base: Path, provider, fundamentals_fn=None):
        self.cfg = cfg
        self.mcfg = cfg.momentum
        self.dir = base / cfg.state_dir / "momentum"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.provider = provider
        self.fundamentals_fn = fundamentals_fn
        b = cfg.broker
        self.broker = PaperBroker(
            starting_cash=self.mcfg.capital,
            slippage_bps=b.slippage_bps,
            commission_per_share=b.commission_per_share,
            state_path=self.dir / "paper_broker.json",
        )
        self.journal = Journal(self.dir / "journal.sqlite")
        risk = copy.deepcopy(cfg.risk)
        risk.max_position_pct = 100 * self.mcfg.max_weight + 0.5  # small slack for drift
        risk.max_open_positions = self.mcfg.top_n
        risk.kill_switch_file = str(Path(cfg.risk.kill_switch_file))  # shared kill switch
        self.guard = RiskGuard(risk, self.dir / "risk_state.json", base_dir=base)
        if self.broker.rebased:
            self.guard.reset_baseline("capital set by the shared-capital split")
        self.state_path = self.dir / "state.json"

    # ---------------------------------------------------------------- state
    def state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_state(self, st: dict) -> None:
        self.state_path.write_text(json.dumps(st, indent=1), encoding="utf-8")

    def mcfg_strategy(self) -> MomentumConfig:
        return MomentumConfig(
            top_n=self.mcfg.top_n,
            target_vol=self.mcfg.target_vol,
            max_weight=self.mcfg.max_weight,
        )

    # ------------------------------------------------------------------ run
    def run_once(self, now: datetime | None = None, force: bool = False) -> RebalanceReport | None:
        """Mark to market; rebalance once per completed month (or when forced)."""
        rep = RebalanceReport()
        syms = list(self.cfg.universe)
        cut = {s: last_closed_bar(asset_class(s), now) for s in syms}
        got, errors = parallel_map(lambda s: self.provider.history(s, fresh_after=cut[s]), syms)
        for s, exc in errors.items():
            self.journal.event(f"data error {s}: {exc}", "warning")
        closed = {
            s: df[df.index <= pd.Timestamp(cut[s])]["close"] for s, df in got.items() if len(df)
        }
        prices = {s: float(df["close"].iloc[-1]) for s, df in got.items() if len(df)}
        self.broker.mark(prices)
        acct = self.broker.get_account()
        today = (now or datetime.now()).date()
        self.guard.update_equity(acct.equity, today)
        self.journal.equity(acct.equity, acct.cash, today.isoformat())

        if self.guard.kill_switch_engaged():
            managed = self.journal.load_positions()
            for res in self.broker.close_all(prices, "kill_switch"):
                self.journal.order(res, prices.get(res.symbol))
                if res.ok and res.symbol in managed:
                    px = res.fill_price or prices.get(res.symbol, 0.0)
                    self.journal.close_trade(managed[res.symbol], str(today), px, "kill_switch")
            rep.halted = "kill switch"
            return rep

        # Signal day: last trading day of the most recent COMPLETE month.
        latest = max((c.index[-1] for c in closed.values() if len(c)), default=None)
        if latest is None:
            return None
        month_start = pd.Timestamp(latest.year, latest.month, 1)
        days = sorted({d for c in closed.values() for d in c.index if d < month_start})
        if not days:
            return None
        signal_day = days[-1]
        st = self.state()
        key = signal_day.strftime("%Y-%m")
        if st.get("last_month") == key and not force:
            return None
        fund = {}
        if self.mcfg.use_fundamentals and self.fundamentals_fn:
            for s in closed:
                try:
                    v = self.fundamentals_fn(s, signal_day.date())
                    fund[s] = pd.Series([v], index=[signal_day]) if v is not None else None
                except Exception as exc:  # one symbol must not stop the rebalance
                    self.journal.event(f"fundamentals error {s}: {exc}", "warning")
        picks = signals_at(
            closed, signal_day, fund, self.mcfg_strategy(), self.mcfg.use_fundamentals
        )
        weights = target_weights(picks, self.mcfg_strategy())
        rep.signal_day, rep.weights = str(signal_day.date()), weights
        self._rebalance(weights, prices, rep)
        st.update(
            last_month=key,
            last_rebalance=str(today),
            weights={s: round(w, 4) for s, w in weights.items()},
            picks=[
                {k: (round(v, 4) if isinstance(v, float) else v) for k, v in p.items()}
                for p in picks[: self.mcfg.top_n]
            ],
        )
        self._save_state(st)
        self.journal.event(
            f"momentum rebalance ({key}): "
            + (", ".join(f"{s} {w:.0%}" for s, w in weights.items()) or "all cash")
        )
        return rep

    def _rebalance(self, weights: dict, prices: dict, rep: RebalanceReport) -> None:
        acct = self.broker.get_account()
        equity = acct.equity
        held = {p.symbol: p.qty for p in self.broker.get_positions()}
        managed = self.journal.load_positions()
        min_trade = 0.02 * equity
        # 1) Sells first (always allowed, even with the breaker tripped).
        for s, qty in held.items():
            px = prices.get(s)
            if px is None:
                continue
            target = weights.get(s, 0.0) * equity / px
            if target <= 0:
                res = self.broker.close_position(s, px, "momentum_exit")
                self.journal.order(res, px)
                if res.ok and s in managed:
                    self.journal.close_trade(
                        managed[s], str(date.today()), res.fill_price or px, "momentum_exit"
                    )
                rep.orders.append({"symbol": s, "side": "sell", "qty": qty, "ok": res.ok})
            elif (qty - target) * px > min_trade:
                res = self.broker.reduce(s, qty - target, px, "momentum_trim")
                self.journal.order(res, px)
                rep.orders.append({"symbol": s, "side": "sell", "qty": qty - target, "ok": res.ok})
        # 2) Buys, through the same hard limits as the main strategy.
        for s, w in weights.items():
            px = prices.get(s)
            if px is None:
                continue
            step = QTY_STEP[asset_class(s)]
            have = {p.symbol: p.qty for p in self.broker.get_positions()}.get(s, 0.0)
            add = w * equity / px - have
            add = round(int(add / step + 1e-9) * step, 6)
            if add * px < min_trade:
                continue
            open_syms = {p.symbol for p in self.broker.get_positions()} - {s}
            ok, why = self.guard.can_open(s, add, px, equity, open_syms)
            if ok and (have + add) * px > equity * self.guard.cfg.max_position_pct / 100:
                ok, why = False, "position above max weight"
            if not ok:
                rep.skipped.append({"symbol": s, "reason": why})
                self.journal.event(f"momentum skip {s}: {why}")
                continue
            res = self.broker.buy(s, add, px)
            self.guard.record_order()
            self.journal.order(res, px)
            rep.orders.append({"symbol": s, "side": "buy", "qty": add, "ok": res.ok})
            if res.ok and s not in self.journal.load_positions():
                fill = res.fill_price or px
                self.journal.save_position(
                    ManagedPosition(s, have + add, fill, str(date.today()), 0.0, 0.0, 0.0, fill)
                )
        # keep journal quantities in sync with the account
        accts = {p.symbol: p for p in self.broker.get_positions()}
        for s, pos in self.journal.load_positions().items():
            if s in accts:
                pos.qty = accts[s].qty
                pos.entry_price = accts[s].avg_entry_price
                self.journal.save_position(pos)

    # --------------------------------------------------------------- status
    def status(self) -> dict:
        acct = self.broker.get_account()
        st = self.state()
        positions = [
            {
                "symbol": p.symbol,
                "qty": p.qty,
                "entry": p.avg_entry_price,
                "price": p.current_price,
                "value": p.qty * p.current_price,
                "weight": p.qty * p.current_price / acct.equity if acct.equity else 0.0,
                "pnl": (p.current_price - p.avg_entry_price) * p.qty,
                "pnl_pct": 100 * (p.current_price / p.avg_entry_price - 1)
                if p.avg_entry_price
                else None,
            }
            for p in self.broker.get_positions()
        ]
        return {
            "equity": acct.equity,
            "cash": acct.cash,
            "capital": self.mcfg.capital,
            "return_pct": 100 * (acct.equity / self.mcfg.capital - 1),
            "positions": positions,
            "last_rebalance": st.get("last_rebalance"),
            "last_month": st.get("last_month"),
            "breaker": self.guard.state.breaker_reason if self.guard.state.breaker_tripped else "",
        }
