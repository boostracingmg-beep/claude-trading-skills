"""Fundamental momentum: 12-month trend + fundamentals (60%) + volatility target.

A new strategy, different from the app's Fibonacci pullback and from the
classic single-signal strategies. Built on two of the best documented effects
in markets (time-series momentum, Moskowitz-Ooi-Pedersen 2012; absolute/dual
momentum, Antonacci) plus the project's rule that fundamentals weigh more.

Once a month (last trading day), for every asset:
  1. Momentum 12-1: return from 12 months ago to 1 month ago (skips the
     last month, which tends to reverse).
  2. Trend: close above its 200-day average.
  3. Fundamentals: score >= 50 (macro, point-in-time in the backtest).
Assets passing all three are ranked by 0.6 x fundamental + 0.4 x momentum rank;
the best ``top_n`` are held. Each weight is inverse to its volatility so every
position carries about the same risk, the portfolio targets ``target_vol``
annual volatility, no asset above ``max_weight``, never leverage (sum <= 1).
Everything else stays in cash. Trades fill at the next day's open, with costs.

All parameters are fixed in advance (12-1 months, 200 days, 15% vol, top 5,
25% cap). Nothing here was tuned on the test data.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

COST = 0.0015  # 0.10% commission + 0.05% slippage per side (same as compare.py)


@dataclass
class MomentumConfig:
    lookback: int = 252  # ~12 months
    skip: int = 21  # skip the last ~month
    trend_days: int = 200
    vol_days: int = 63
    min_fundamental: float = 50.0
    fundamental_weight: float = 0.6
    top_n: int = 5
    target_vol: float = 0.15  # annual
    max_weight: float = 0.25
    min_trade: float = 0.02  # ignore weight changes smaller than 2% of equity


@dataclass
class Result:
    equity: pd.Series
    trade_returns: list[float] = field(default_factory=list)
    weights: dict = field(default_factory=dict)  # rebalance date -> {symbol: weight}
    turnover: float = 0.0


def month_ends(index: pd.DatetimeIndex) -> list[pd.Timestamp]:
    s = pd.Series(index, index=index)
    return list(s.groupby([index.year, index.month]).max())


def _asof(series: pd.Series | None, day) -> float | None:
    if series is None or not len(series):
        return None
    pos = series.index.searchsorted(day, side="right") - 1
    return float(series.iloc[pos]) if pos >= 0 else None


def signals_at(
    closes: dict[str, pd.Series],
    day: pd.Timestamp,
    fund: dict[str, pd.Series],
    cfg: MomentumConfig,
    use_fundamentals: bool = True,
) -> list[dict]:
    """Eligible assets on ``day`` with momentum, volatility and fundamental score."""
    out = []
    for sym, c in closes.items():
        c = c[c.index <= day]
        if len(c) < max(cfg.lookback, cfg.trend_days) + 1:
            continue
        mom = c.iloc[-1 - cfg.skip] / c.iloc[-1 - cfg.lookback] - 1
        trend = c.iloc[-1] > c.iloc[-cfg.trend_days :].mean()
        rets = c.pct_change().iloc[-cfg.vol_days :]
        per_year = 365 if sym.endswith("-USD") else 252
        vol = float(rets.std() * math.sqrt(per_year))
        f = _asof(fund.get(sym), day) if use_fundamentals else 50.0
        if not (mom > 0 and trend and vol > 0):
            continue
        if use_fundamentals and (f is None or f < cfg.min_fundamental):
            continue
        out.append({"symbol": sym, "mom": float(mom), "vol": vol, "fund": f})
    if not out:
        return out
    moms = pd.Series({o["symbol"]: o["mom"] for o in out}).rank(pct=True)
    w = cfg.fundamental_weight if use_fundamentals else 0.0
    for o in out:
        o["score"] = w * o["fund"] + (1 - w) * 100 * float(moms[o["symbol"]])
    out.sort(key=lambda o: o["score"], reverse=True)
    return out


def target_weights(picks: list[dict], cfg: MomentumConfig) -> dict[str, float]:
    picks = picks[: cfg.top_n]
    if not picks:
        return {}
    # Equal risk per position, sized so the portfolio targets ~target_vol.
    w = {p["symbol"]: min(cfg.max_weight, cfg.target_vol / p["vol"] / len(picks)) for p in picks}
    total = sum(w.values())
    if total > 1:
        w = {s: v / total for s, v in w.items()}
    return w


def run(
    data: dict[str, pd.DataFrame],
    fund: dict[str, pd.Series] | None = None,
    cfg: MomentumConfig | None = None,
    use_fundamentals: bool = True,
    start: pd.Timestamp | None = None,
    capital: float = 10_000.0,
    max_weight: float | None = None,
    top_n: int | None = None,
) -> Result:
    """Daily simulation of the monthly rebalanced portfolio (or one asset)."""
    cfg = cfg or MomentumConfig()
    if max_weight is not None or top_n is not None:
        cfg = MomentumConfig(**{**cfg.__dict__, "max_weight": max_weight or cfg.max_weight,
                                "top_n": top_n or cfg.top_n})  # fmt: skip
    fund = fund or {}
    cal = sorted(set().union(*[df.index for df in data.values()]))
    cal = pd.DatetimeIndex(cal)
    closes = {s: df["close"].reindex(cal).ffill() for s, df in data.items()}
    opens = {s: df["open"].reindex(cal).ffill() for s, df in data.items()}
    raw_closes = {s: df["close"] for s, df in data.items()}
    rebal = set(month_ends(cal))
    units: dict[str, float] = {}
    entry_val: dict[str, float] = {}
    cash = capital
    pending: dict[str, float] | None = None
    eq, trades, weights, turnover = [], [], {}, 0.0
    for t, day in enumerate(cal):
        if pending is not None:
            # Fill at today's open.
            px = {s: float(opens[s].iloc[t]) for s in data}
            value = cash + sum(u * px[s] for s, u in units.items() if not math.isnan(px[s]))
            for s in data:
                if math.isnan(px[s]):
                    continue
                cur = units.get(s, 0.0) * px[s]
                tgt = pending.get(s, 0.0) * value
                if abs(tgt - cur) < cfg.min_trade * value and not (tgt == 0 and cur > 0):
                    continue
                delta = tgt - cur
                cash -= delta + abs(delta) * COST
                turnover += abs(delta) / value
                new_units = tgt / px[s]
                if cur == 0 and tgt > 0:
                    entry_val[s] = px[s] * (1 + COST)
                if cur > 0 and tgt == 0 and s in entry_val:
                    trades.append(px[s] * (1 - COST) / entry_val.pop(s) - 1)
                units[s] = new_units
                if new_units == 0:
                    units.pop(s, None)
            pending = None
        px_c = {s: float(closes[s].iloc[t]) for s in data}
        eq.append(cash + sum(u * px_c[s] for s, u in units.items()))
        if day in rebal and (start is None or day >= start - pd.Timedelta(days=1)):
            picks = signals_at(raw_closes, day, fund, cfg, use_fundamentals)
            pending = target_weights(picks, cfg)
            weights[day] = pending
    for s, ev in entry_val.items():  # still open at the end
        trades.append(float(closes[s].iloc[-1]) * (1 - COST) / ev - 1)
    curve = pd.Series(eq, index=cal)
    if start is not None:
        curve = curve[curve.index >= start]
    return Result(curve, trades, weights, turnover)


def single_asset(data_one: dict[str, pd.DataFrame], fund, use_fundamentals=True, start=None):
    """The same rules on one asset alone (weight up to 95%), for the per-asset ranking."""
    return run(data_one, fund, use_fundamentals=use_fundamentals, start=start, max_weight=0.95,
               top_n=1)  # fmt: skip


def equal_weight_hold(data: dict[str, pd.DataFrame], start=None, capital=10_000.0) -> Result:
    """Benchmark: all assets in equal parts, rebalanced monthly, same costs."""
    cal = pd.DatetimeIndex(sorted(set().union(*[df.index for df in data.values()])))
    closes = pd.DataFrame({s: df["close"].reindex(cal).ffill() for s, df in data.items()})
    rets = closes.pct_change().fillna(0.0)
    avail = closes.notna()
    eq, value = [], capital
    w = None
    me = set(month_ends(cal))
    for day in cal:
        if w is not None:
            value *= 1 + float((rets.loc[day] * w).sum())
        eq.append(value)
        if w is None or day in me:
            n = int(avail.loc[day].sum())
            new = (avail.loc[day] / n).astype(float) if n else avail.loc[day] * 0.0
            if w is not None:
                value *= 1 - COST * float(np.abs(new - w).sum())
            w = new
    curve = pd.Series(eq, index=cal)
    if start is not None:
        curve = curve[curve.index >= start]
    return Result(curve, [])
