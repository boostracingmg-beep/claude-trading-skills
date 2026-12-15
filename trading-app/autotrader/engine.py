"""Trading engine: a cycle of manage-exits -> scan -> size -> guard -> order.

The dashboard runs it continuously: ``monitor_exits`` checks live prices
against stops/targets every few minutes, and ``run_once`` acts on each
market's CLOSED daily bar (see markets.py), matching the backtest. Every new entry passes the
RiskGuard; exits are always allowed so risk can be reduced even when trading
is halted.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from autotrader.assets import QTY_STEP, asset_class
from autotrader.brokers.base import Broker
from autotrader.config import AppConfig
from autotrader.data import parallel_map
from autotrader.fundamentals import make_fundamentals_fn
from autotrader.journal import Journal
from autotrader.markets import is_open, last_closed_bar
from autotrader.positions import ManagedPosition, evaluate_bar, ratchet_stop
from autotrader.risk import RiskGuard, confluence_multiplier, size_position
from autotrader.shorts import evaluate_short, short_multiplier
from autotrader.strategy import Analysis, ConfluenceStrategy, FeatureCache


@dataclass
class CycleReport:
    as_of: str
    halted: str = ""
    exits: list[dict] = field(default_factory=list)
    entries: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    analyses: list[dict] = field(default_factory=list)
    equity: float = 0.0


class TradingEngine:
    def __init__(
        self,
        cfg: AppConfig,
        broker: Broker,
        provider,
        journal: Journal,
        guard: RiskGuard,
        fundamentals_fn=None,
        news=None,
    ):
        self.cfg = cfg
        self.broker = broker
        self.provider = provider
        self.journal = journal
        self.guard = guard
        self.strategy = ConfluenceStrategy(cfg.strategy)
        self.fundamentals_fn = fundamentals_fn or make_fundamentals_fn(None)
        self.news = news  # news source with .score(symbol, min_headlines); None -> no shorts

    @property
    def _processed_path(self) -> Path:
        return Path(self.journal.path).parent / "processed_bars.json"

    def _load_processed(self) -> dict:
        p = self._processed_path
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def _save_processed(self, data: dict) -> None:
        self._processed_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _history(self, symbol: str, as_of: date) -> pd.DataFrame | None:
        try:
            df = self.provider.history(symbol, end=as_of)
        except Exception as exc:  # one bad symbol must not stop the cycle
            self.journal.event(f"data error {symbol}: {exc}", "warning")
            return None
        return df if len(df) else None

    def _flatten(self, report: CycleReport, prices: dict[str, float], reason: str) -> None:
        managed = self.journal.load_positions()
        for res in self.broker.close_all(prices, reason):
            self.journal.order(res, prices.get(res.symbol))
            if res.ok and res.symbol in managed:
                px = res.fill_price or prices.get(res.symbol, managed[res.symbol].entry_price)
                self.journal.close_trade(managed[res.symbol], report.as_of, px, reason)
            report.exits.append({"symbol": res.symbol, "ok": res.ok, "reason": reason})

    def closed_bar_dates(self, symbols, now: datetime | None = None) -> dict[str, date]:
        return {s: last_closed_bar(asset_class(s), now) for s in symbols}

    def run_once(self, as_of: date | None = None, now: datetime | None = None) -> CycleReport:
        """One cycle. Live (no ``as_of``): decisions use only CLOSED daily bars of
        each market, prices for marking use the latest quote in the data."""
        live = as_of is None
        as_of = as_of or date.today()
        report = CycleReport(as_of=as_of.isoformat())
        held = {p.symbol for p in self.broker.get_positions()}
        symbols = sorted(set(self.cfg.universe) | held)
        cutoff = self.closed_bar_dates(symbols, now) if live else dict.fromkeys(symbols, as_of)

        def fetch(s):
            if live:
                return self.provider.history(s, fresh_after=cutoff[s])
            return self.provider.history(s, end=as_of)

        # Download all symbols in parallel (network bound).
        got, errors = parallel_map(fetch, symbols)
        for sym, exc in errors.items():
            self.journal.event(f"data error {sym}: {exc}", "warning")
        raw = {s: df for s, df in got.items() if df is not None and len(df)}
        prices = {s: float(df["close"].iloc[-1]) for s, df in raw.items()}
        # Never decide on a half-formed candle.
        histories = {}
        for s, df in raw.items():
            df = df[df.index <= pd.Timestamp(cutoff[s])]
            if len(df):
                histories[s] = df
        if hasattr(self.broker, "mark"):
            self.broker.mark(prices)

        account = self.broker.get_account()
        self.guard.update_equity(account.equity, as_of)
        self.journal.equity(account.equity, account.cash, report.as_of)

        # Kill switch: halt everything and optionally flatten.
        if self.guard.kill_switch_engaged():
            report.halted = "kill switch engaged"
            self.journal.event("kill switch engaged: no new trades", "critical")
            if self.cfg.risk.flatten_on_kill:
                self._flatten(report, prices, "kill_switch")
            report.equity = self.broker.get_account().equity
            return report

        self._manage_exits(report, histories)
        if self.guard.state.breaker_tripped:
            report.halted = f"circuit breaker: {self.guard.state.breaker_reason}"
            self.journal.event(report.halted, "critical")
        else:
            self._scan_and_enter(report, histories)
        report.equity = self.broker.get_account().equity
        return report

    def monitor_exits(self, now: datetime | None = None) -> list[dict]:
        """Between daily bars: close a position at once if the live price crosses
        its stop or target. Only for markets that are open right now."""
        out: list[dict] = []
        managed = self.journal.load_positions()
        live = [s for s in managed if is_open(asset_class(s), now)]
        if not live:
            return out
        quotes, errors = parallel_map(lambda s: self.provider.quote(s)["price"], live)
        for sym, exc in errors.items():
            self.journal.event(f"quote error {sym}: {exc}", "warning")
        held = {p.symbol for p in self.broker.get_positions()}
        day = (now or datetime.now()).date().isoformat()
        for sym, px in quotes.items():
            pos = managed[sym]
            if sym not in held:
                continue  # closed at the broker; the next cycle reconciles it
            d = pos.sign  # mirror the checks for shorts
            if d * (px - pos.stop) <= 0:
                reason = "stop_live"
            elif d * (px - pos.target) >= 0:
                reason = "target_live"
            else:
                continue
            res = self.broker.close_position(sym, px, reason)
            self.journal.order(res, px)
            if res.ok:
                self.journal.close_trade(pos, day, res.fill_price or px, reason)
            out.append({"symbol": sym, "ok": res.ok, "reason": reason, "price": px})
        return out

    def _manage_exits(self, report: CycleReport, histories: dict[str, pd.DataFrame]) -> None:
        managed = self.journal.load_positions()
        broker_syms = {p.symbol for p in self.broker.get_positions()}
        for sym, pos in list(managed.items()):
            if sym not in broker_syms:
                # Closed at the broker (e.g. server-side bracket stop/target fired).
                self.journal.event(f"{sym} no longer held at broker; closing in journal")
                df = histories.get(sym)
                px = float(df["close"].iloc[-1]) if df is not None else pos.entry_price
                self.journal.close_trade(pos, report.as_of, px, "closed_at_broker")
                continue
            df = histories.get(sym)
            if df is None:
                continue
            bar = df.iloc[-1]
            bar_date = str(df.index[-1].date())
            if bar_date <= max(pos.entry_date, pos.last_bar):
                continue  # bar already processed (or the entry bar); e.g. stocks on weekends
            pos.last_bar = bar_date
            dec = evaluate_bar(
                pos,
                float(bar["open"]),
                float(bar["high"]),
                float(bar["low"]),
                float(bar["close"]),
                self.cfg.exits,
            )
            if dec.exit:
                res = self.broker.close_position(sym, float(bar["close"]), dec.reason)
                self.journal.order(res, float(bar["close"]))
                if res.ok:
                    px = res.fill_price or float(bar["close"])
                    self.journal.close_trade(pos, report.as_of, px, dec.reason)
                report.exits.append(
                    {"symbol": sym, "ok": res.ok, "reason": dec.reason, "msg": res.message}
                )
            else:
                feats = FeatureCache(df, self.cfg.strategy)
                if pos.side == "long" and self.strategy.exit_signal(feats, len(df) - 1):
                    px = float(bar["close"])
                    res = self.broker.close_position(sym, px, "cross_exit")
                    self.journal.order(res, px)
                    if res.ok:
                        self.journal.close_trade(
                            pos, report.as_of, res.fill_price or px, "cross_exit"
                        )
                    report.exits.append(
                        {"symbol": sym, "ok": res.ok, "reason": "cross_exit", "msg": res.message}
                    )
                    continue
                ratchet_stop(pos, float(bar["close"]), float(feats.atr.iloc[-1]), self.cfg.exits)
                self.journal.save_position(pos)

    def _scan_and_enter(self, report: CycleReport, histories: dict[str, pd.DataFrame]) -> None:
        candidates: list[Analysis] = []
        short_pre: list = []
        held_now = {p.symbol for p in self.broker.get_positions()}
        processed = self._load_processed()
        today = date.fromisoformat(report.as_of)
        fscores: dict = {}
        if self.cfg.strategy.use_fundamentals:
            fresh = [
                s
                for s in self.cfg.universe
                if s in histories and processed.get(s) != str(histories[s].index[-1].date())
            ]
            fscores, ferr = parallel_map(lambda s: self.fundamentals_fn(s, today), fresh)
            for sym, exc in ferr.items():
                self.journal.event(f"fundamentals error {sym}: {exc}", "warning")
        for sym in self.cfg.universe:
            df = histories.get(sym)
            if df is None:
                continue
            bar_date = str(df.index[-1].date())
            if processed.get(sym) == bar_date:
                continue  # no new bar since the last cycle (market closed)
            processed[sym] = bar_date
            if (today - df.index[-1].date()).days > 5:
                self.journal.event(f"{sym}: last bar {bar_date} is stale; skipped", "warning")
                continue
            fscore = fscores.get(sym)
            a = self.strategy.analyze(sym, df, fundamental_score=fscore)
            report.analyses.append(a.to_dict())
            self.journal.signal(a.to_dict())
            if a.is_signal and sym not in held_now:
                candidates.append(a)
            elif self._short_eligible(sym, fscore, held_now):
                short_pre.append((sym, df, fscore))
        self._save_processed(processed)
        shorts = self._short_setups(report, short_pre)
        # More confluences first (fundamentals count double), then the score.
        candidates.sort(key=lambda a: (a.confluences, a.score), reverse=True)

        for a in candidates:
            account = self.broker.get_account()
            held = {p.symbol for p in self.broker.get_positions()}
            bp = (
                self.broker.buying_power_for(a.symbol)
                if hasattr(self.broker, "buying_power_for")
                else account.buying_power
            )
            mult = confluence_multiplier(self.cfg.risk, a.confluences, a.fundamentals_counted)
            if mult <= 0:
                report.skipped.append({"symbol": a.symbol, "reason": "too few confluences"})
                continue
            qty = size_position(
                account.equity,
                a.entry,
                a.stop,
                self.cfg.risk,
                bp,
                step=QTY_STEP[asset_class(a.symbol)],
                risk_multiplier=mult,
            )
            ok, why = self.guard.can_open(a.symbol, qty, a.entry, account.equity, held)
            if not ok:
                report.skipped.append({"symbol": a.symbol, "reason": why})
                self.journal.event(f"skip {a.symbol}: {why}")
                continue
            res = self.broker.buy(
                a.symbol,
                qty,
                a.entry,
                stop_loss=a.stop,
                take_profit=a.target,
                client_order_id=f"at-{a.symbol}-{report.as_of}",
            )
            self.guard.record_order()
            self.journal.order(res, a.entry)
            if not res.ok:
                report.skipped.append({"symbol": a.symbol, "reason": res.message})
                continue
            fill = res.fill_price or a.entry
            pos = ManagedPosition(
                symbol=a.symbol,
                qty=qty,
                entry_price=fill,
                entry_date=str(a.date.date()),
                stop=a.stop,
                target=a.target,
                initial_stop=a.stop,
                highest_close=a.close,
                confluences=a.confluences,
            )
            self.journal.save_position(pos)
            report.entries.append(
                {
                    "symbol": a.symbol,
                    "qty": qty,
                    "entry": round(fill, 2),
                    "stop": round(a.stop, 2),
                    "target": round(a.target, 2),
                    "score": round(a.score, 1),
                    "confluences": a.confluences,
                    "risk_multiplier": mult,
                }
            )
        self._enter_shorts(report, shorts)

    # ------------------------------------------------------------- shorts
    def _short_eligible(self, sym: str, fscore, held: set) -> bool:
        sc = self.cfg.shorts
        return bool(
            sc.enabled
            and self.news is not None
            and sym not in held
            and asset_class(sym) in sc.markets
            and fscore is not None
            and fscore <= sc.max_fundamental
            and getattr(self.broker, "supports_short", lambda s: False)(sym)
        )

    def _short_setups(self, report: CycleReport, pre: list) -> list:
        """News only for symbols whose fundamentals are already negative (keeps it light)."""
        if not pre:
            return []
        sc = self.cfg.shorts
        news, errors = parallel_map(
            lambda s: self.news.score(s, sc.min_headlines), [p[0] for p in pre]
        )
        for sym, exc in errors.items():
            self.journal.event(f"news error {sym}: {exc}", "warning")
        out = []
        for sym, df, fscore in pre:
            n = news.get(sym)
            setup = evaluate_short(
                sym,
                df,
                fscore,
                None if n is None else n.score,
                0 if n is None else n.scored,
                sc,
                self.cfg.strategy.atr_period,
            )
            d = setup.to_dict()
            report.analyses.append(d)
            self.journal.signal(d)
            if setup.is_signal:
                out.append(setup)
        out.sort(key=lambda s: (s.confluences, -(s.fundamental_score or 0)), reverse=True)
        return out

    def _enter_shorts(self, report: CycleReport, shorts: list) -> None:
        for s in shorts:
            if self.guard.state.breaker_tripped or self.guard.kill_switch_engaged():
                return
            account = self.broker.get_account()
            held = {p.symbol for p in self.broker.get_positions()}
            if s.symbol in held:
                continue
            mult = short_multiplier(self.cfg.shorts, s.confluences)
            bp = (
                self.broker.buying_power_for(s.symbol)
                if hasattr(self.broker, "buying_power_for")
                else account.buying_power
            )
            qty = size_position(
                account.equity,
                s.entry,
                s.stop,
                self.cfg.risk,
                bp,
                step=QTY_STEP[asset_class(s.symbol)],
                risk_multiplier=mult,
                side="short",
            )
            ok, why = self.guard.can_open(s.symbol, qty, s.entry, account.equity, held)
            if not ok or mult <= 0:
                why = why if not ok else "too few confluences"
                report.skipped.append({"symbol": s.symbol, "reason": why})
                self.journal.event(f"skip short {s.symbol}: {why}")
                continue
            res = self.broker.sell_short(
                s.symbol,
                qty,
                s.entry,
                stop_loss=s.stop,
                take_profit=s.target,
                client_order_id=f"at-s-{s.symbol}-{report.as_of}",
            )
            self.guard.record_order()
            self.journal.order(res, s.entry)
            if not res.ok:
                report.skipped.append({"symbol": s.symbol, "reason": res.message})
                continue
            fill = res.fill_price or s.entry
            pos = ManagedPosition(
                symbol=s.symbol,
                qty=qty,
                entry_price=fill,
                entry_date=str(s.date.date()),
                stop=s.stop,
                target=s.target,
                initial_stop=s.stop,
                highest_close=s.close,
                confluences=s.confluences,
                side="short",
            )
            self.journal.save_position(pos)
            report.entries.append(
                {
                    "symbol": s.symbol,
                    "side": "short",
                    "qty": qty,
                    "entry": round(fill, 4),
                    "stop": round(s.stop, 4),
                    "target": round(s.target, 4),
                    "confluences": s.confluences,
                    "risk_multiplier": mult,
                }
            )
