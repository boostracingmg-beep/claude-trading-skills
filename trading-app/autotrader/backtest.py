"""Portfolio backtester that reuses the live strategy, sizing and exit rules.

No look-ahead: a signal is computed on bar t's close and filled at bar t+1's
open (plus slippage). Stops/targets are evaluated on daily OHLC; when a bar
touches both, the stop is assumed to fill first (pessimistic).

Known limits (read before trusting results):
  * Survivorship bias: today's symbols survived; delisted losers are absent.
  * Fundamentals are not point-in-time for free, so they are ignored here.
  * Daily bars cannot see the intraday order of high/low.
  * Past performance does not guarantee future results.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

from autotrader.assets import QTY_STEP, asset_class
from autotrader.config import AppConfig
from autotrader.positions import ManagedPosition, evaluate_bar, ratchet_stop
from autotrader.risk import confluence_multiplier, size_position
from autotrader.strategy import ConfluenceStrategy, FeatureCache


@dataclass
class ClosedTrade:
    symbol: str
    qty: float
    entry_date: str
    entry_price: float
    exit_date: str
    exit_price: float
    reason: str
    initial_risk: float
    confluences: int = 0

    @property
    def pnl(self) -> float:
        return (self.exit_price - self.entry_price) * self.qty

    @property
    def r_multiple(self) -> float:
        return (self.exit_price - self.entry_price) / self.initial_risk

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "qty": self.qty,
            "entry_date": self.entry_date,
            "entry_price": round(self.entry_price, 4),
            "exit_date": self.exit_date,
            "exit_price": round(self.exit_price, 4),
            "reason": self.reason,
            "pnl": round(self.pnl, 2),
            "r_multiple": round(self.r_multiple, 2),
            "confluences": self.confluences,
        }


@dataclass
class BacktestResult:
    equity: pd.Series
    trades: list[ClosedTrade]
    metrics: dict
    benchmark: pd.Series | None = None
    yearly: dict = field(default_factory=dict)
    periods: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    by_confluence: list[dict] = field(default_factory=list)


def compute_metrics(equity: pd.Series, trades: list[ClosedTrade], exposure: float) -> dict:
    eq = equity.dropna()
    if len(eq) < 2:
        return {"trades": len(trades)}
    years = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
    total = eq.iloc[-1] / eq.iloc[0] - 1
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1 if eq.iloc[-1] > 0 else -1.0
    rets = eq.pct_change().dropna()
    vol = rets.std() * math.sqrt(252)
    sharpe = (rets.mean() * 252) / vol if vol > 0 else 0.0
    downside = rets[rets < 0].std() * math.sqrt(252)
    sortino = (rets.mean() * 252) / downside if downside and downside > 0 else 0.0
    dd = eq / eq.cummax() - 1
    max_dd = dd.min()
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    gross_win = sum(t.pnl for t in wins)
    gross_loss = -sum(t.pnl for t in losses)
    return {
        "start": str(eq.index[0].date()),
        "end": str(eq.index[-1].date()),
        "years": round(years, 2),
        "start_equity": round(float(eq.iloc[0]), 2),
        "end_equity": round(float(eq.iloc[-1]), 2),
        "total_return_pct": round(100 * total, 2),
        "cagr_pct": round(100 * cagr, 2),
        "volatility_pct": round(100 * vol, 2),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "max_drawdown_pct": round(100 * max_dd, 2),
        "calmar": round(cagr / abs(max_dd), 2) if max_dd < 0 else None,
        "trades": len(trades),
        "win_rate_pct": round(100 * len(wins) / len(trades), 1) if trades else 0.0,
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
        "avg_r": round(sum(t.r_multiple for t in trades) / len(trades), 2) if trades else 0.0,
        "expectancy": round(sum(t.pnl for t in trades) / len(trades), 2) if trades else 0.0,
        "exposure_pct": round(100 * exposure, 1),
    }


class Backtester:
    def __init__(self, cfg: AppConfig, starting_cash: float | None = None):
        self.cfg = cfg
        self.strategy = ConfluenceStrategy(cfg.strategy)
        self.cash0 = starting_cash or cfg.broker.paper_starting_cash
        self.slip = cfg.broker.slippage_bps / 10_000
        self.comm = cfg.broker.commission_per_share

    def _fundamental_series(self, data, macro) -> tuple[dict[str, pd.Series], list[str]]:
        """Point-in-time macro score per symbol (company data is not point-in-time)."""
        out: dict[str, pd.Series] = {}
        missing: list[str] = []
        if not self.cfg.strategy.use_fundamentals:
            return out, missing
        for sym, df in data.items():
            s = (
                macro.monthly_series(sym, df.index[0].date(), df.index[-1].date())
                if macro is not None
                else pd.Series(dtype="float64")
            )
            if len(s):
                out[sym] = s
            else:
                missing.append(sym)
        return out, missing

    @staticmethod
    def _asof(series: pd.Series | None, day) -> float | None:
        if series is None:
            return None
        pos = series.index.searchsorted(day, side="right") - 1
        return float(series.iloc[pos]) if pos >= 0 else None

    def run(
        self,
        data: dict[str, pd.DataFrame],
        benchmark: pd.DataFrame | None = None,
        macro=None,
    ) -> BacktestResult:
        data = {s: df for s, df in data.items() if len(df) > self.strategy.warmup}
        if not data:
            raise ValueError("no symbol has enough history for the strategy warm-up")
        feats = {s: FeatureCache(df, self.cfg.strategy) for s, df in data.items()}
        fund, fund_missing = self._fundamental_series(data, macro)
        pos_index = {s: {d: i for i, d in enumerate(df.index)} for s, df in data.items()}
        calendar = sorted(set().union(*[df.index for df in data.values()]))

        cash = self.cash0
        open_pos: dict[str, ManagedPosition] = {}
        pending: list = []  # analyses waiting for next open
        trades: list[ClosedTrade] = []
        curve = []
        invested_days = 0
        last_close: dict[str, float] = {}

        for day in calendar:
            # 1) Fill pending entries at today's open.
            for a in pending:
                i = pos_index[a.symbol].get(day)
                if i is None or a.symbol in open_pos:
                    continue
                if len(open_pos) >= self.cfg.risk.max_open_positions:
                    break
                o = float(feats[a.symbol].o[i])
                if o <= a.stop or o >= a.target:
                    continue  # gapped through the plan; skip
                fill = o * (1 + self.slip)
                equity = cash + sum(
                    p.qty * last_close.get(s, p.entry_price) for s, p in open_pos.items()
                )
                mult = confluence_multiplier(self.cfg.risk, a.confluences, a.fundamentals_counted)
                qty = size_position(
                    equity,
                    fill,
                    a.stop,
                    self.cfg.risk,
                    buying_power=cash,
                    step=QTY_STEP[asset_class(a.symbol)],
                    risk_multiplier=mult,
                )
                if qty <= 0:
                    continue
                cash -= qty * fill + qty * self.comm
                open_pos[a.symbol] = ManagedPosition(
                    symbol=a.symbol,
                    qty=qty,
                    entry_price=fill,
                    entry_date=str(day.date()),
                    stop=a.stop,
                    target=a.target,
                    initial_stop=a.stop,
                    highest_close=fill,
                    confluences=a.confluences,
                )
            pending = []

            # 2) Manage open positions on today's bar.
            for sym in list(open_pos):
                i = pos_index[sym].get(day)
                if i is None:
                    continue
                pos = open_pos[sym]
                f = feats[sym]
                o, h, lo, c = float(f.o[i]), float(f.h[i]), float(f.lo[i]), float(f.c[i])
                dec = evaluate_bar(pos, o, h, lo, c, self.cfg.exits)
                if dec.exit:
                    px = dec.price * (1 - self.slip)
                    cash += pos.qty * px - pos.qty * self.comm
                    trades.append(
                        ClosedTrade(
                            sym,
                            pos.qty,
                            pos.entry_date,
                            pos.entry_price,
                            str(day.date()),
                            px,
                            dec.reason,
                            pos.initial_risk,
                            pos.confluences,
                        )
                    )
                    del open_pos[sym]
                elif self.strategy.exit_signal(f, i):
                    px = c * (1 - self.slip)
                    cash += pos.qty * px - pos.qty * self.comm
                    trades.append(
                        ClosedTrade(
                            sym,
                            pos.qty,
                            pos.entry_date,
                            pos.entry_price,
                            str(day.date()),
                            px,
                            "cross_exit",
                            pos.initial_risk,
                            pos.confluences,
                        )
                    )
                    del open_pos[sym]
                else:
                    ratchet_stop(pos, c, float(feats[sym].atr_a[i]), self.cfg.exits)

            # 3) Mark to market.
            for sym in data:
                i = pos_index[sym].get(day)
                if i is not None:
                    last_close[sym] = float(feats[sym].c[i])
            equity = cash + sum(
                p.qty * last_close.get(s, p.entry_price) for s, p in open_pos.items()
            )
            curve.append((day, equity))
            if open_pos:
                invested_days += 1

            # 4) Signals on today's close, to fill tomorrow.
            slots = self.cfg.risk.max_open_positions - len(open_pos)
            if slots > 0:
                cands = []
                for sym, df in data.items():
                    if sym in open_pos:
                        continue
                    i = pos_index[sym].get(day)
                    if i is None or i + 1 < self.strategy.warmup or not feats[sym].candidate[i]:
                        continue  # cheap vectorized pre-filter: no trend/candle/RSI, no signal
                    a = self.strategy.analyze(
                        sym, df, self._asof(fund.get(sym), day), feats[sym], i
                    )
                    if a.is_signal:
                        cands.append(a)
                cands.sort(key=lambda a: (a.confluences, a.score), reverse=True)
                pending = cands[:slots]

        # Close anything still open at the last close (for reporting).
        end_day = calendar[-1]
        for sym, pos in open_pos.items():
            px = last_close[sym]
            trades.append(
                ClosedTrade(
                    sym,
                    pos.qty,
                    pos.entry_date,
                    pos.entry_price,
                    str(end_day.date()),
                    px,
                    "end_of_test",
                    pos.initial_risk,
                    pos.confluences,
                )
            )

        equity = pd.Series(dict(curve)).sort_index()
        metrics = compute_metrics(equity, trades, invested_days / max(len(calendar), 1))
        bench = None
        if benchmark is not None and len(benchmark):
            b = benchmark["close"].reindex(equity.index).ffill().dropna()
            if len(b):
                bench = self.cash0 * b / b.iloc[0]
                bm = compute_metrics(bench, [], 1.0)
                metrics["benchmark_cagr_pct"] = bm.get("cagr_pct")
                metrics["benchmark_max_drawdown_pct"] = bm.get("max_drawdown_pct")
        yearly = {
            str(y): round(100 * (g.iloc[-1] / g.iloc[0] - 1), 2)
            for y, g in equity.groupby(equity.index.year)
            if len(g) > 1
        }
        periods = []
        n = len(equity)
        for label, sl in (("first_half", slice(0, n // 2)), ("second_half", slice(n // 2, n))):
            part = equity.iloc[sl]
            sub_trades = [
                t for t in trades if part.index[0] <= pd.Timestamp(t.exit_date) <= part.index[-1]
            ]
            m = compute_metrics(part, sub_trades, 0)
            periods.append(
                {
                    "period": label,
                    **{
                        k: m.get(k)
                        for k in (
                            "start",
                            "end",
                            "cagr_pct",
                            "max_drawdown_pct",
                            "trades",
                            "win_rate_pct",
                        )
                    },
                }
            )
        warnings = [
            "Survivorship bias: the universe is today's symbols.",
            "Fundamentals in the backtest = macro only (FRED, with publication lag; today's "
            "revised values). Company fundamentals are not point-in-time and are left out.",
            "Daily bars: intrabar order unknown; stop assumed to fill before target.",
            "Short (sell) trades are NOT in this backtest: they need news, and there is no "
            "free historical news archive. Only the long side is tested here.",
            "Past results do not guarantee future profits.",
        ]
        if fund_missing:
            req = self.cfg.strategy.require_fundamentals
            warnings.append(
                "No fundamental data for: "
                + ", ".join(fund_missing)
                + (" (these could not trade)." if req else " (chart-only for these).")
            )
        if metrics.get("years", 0) < 14.5:
            warnings.append(
                f"Only {metrics.get('years')} years of data were available (target: 15)."
            )
        if len(trades) < 30:
            warnings.append(f"Only {len(trades)} trades: too few for statistical confidence.")
        by_conf = []
        for n in sorted({t.confluences for t in trades}):
            group = [t for t in trades if t.confluences == n]
            wins = [t for t in group if t.pnl > 0]
            by_conf.append(
                {
                    "confluences": n,
                    "trades": len(group),
                    "win_rate_pct": round(100 * len(wins) / len(group), 1),
                    "avg_r": round(sum(t.r_multiple for t in group) / len(group), 2),
                    "pnl": round(sum(t.pnl for t in group), 2),
                }
            )
        return BacktestResult(
            equity, trades, metrics, bench, yearly, periods, warnings, by_confluence=by_conf
        )
