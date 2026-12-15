"""Fundamental scores: company quality (Yahoo) combined with macro (FRED).

Company fundamentals are only available as of today for free, so the
backtest uses the macro part alone (which is point-in-time via publication
lags); live/paper runs blend both for stocks.
"""

from __future__ import annotations

import sys
from dataclasses import asdict, dataclass


@dataclass
class Fundamentals:
    symbol: str
    trailing_pe: float | None = None
    forward_pe: float | None = None
    return_on_equity: float | None = None  # 0.25 == 25%
    debt_to_equity: float | None = None  # Yahoo reports percent, e.g. 150 == 1.5x
    revenue_growth: float | None = None  # yoy, 0.10 == 10%
    profit_margin: float | None = None
    free_cash_flow: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _band(value, good, bad) -> float | None:
    """Linear score in [0, 1]: 1 at ``good``, 0 at ``bad`` (either direction)."""
    if value is None:
        return None
    if good == bad:
        return 1.0
    frac = (value - bad) / (good - bad)
    return max(0.0, min(1.0, frac))


def score_fundamentals(f: Fundamentals) -> tuple[float | None, list[str]]:
    """0-100 quality score, or None when no field is available."""
    notes: list[str] = []
    parts: list[tuple[float, float]] = []  # (score, weight)

    pe = f.forward_pe if f.forward_pe and f.forward_pe > 0 else f.trailing_pe
    if pe is not None:
        if pe <= 0:
            parts.append((0.0, 1.0))
            notes.append("negative earnings")
        else:
            parts.append((_band(pe, 15, 45), 1.0))
    if f.return_on_equity is not None:
        parts.append((_band(f.return_on_equity, 0.20, 0.0), 1.5))
    if f.debt_to_equity is not None:
        parts.append((_band(f.debt_to_equity, 50, 250), 1.0))
    if f.revenue_growth is not None:
        parts.append((_band(f.revenue_growth, 0.15, -0.05), 1.5))
    if f.profit_margin is not None:
        parts.append((_band(f.profit_margin, 0.20, 0.0), 1.0))
    if f.free_cash_flow is not None:
        parts.append((1.0 if f.free_cash_flow > 0 else 0.0, 1.0))
        if f.free_cash_flow <= 0:
            notes.append("negative free cash flow")

    parts = [(s, w) for s, w in parts if s is not None]
    if not parts:
        return None, ["no fundamental data"]
    total_w = sum(w for _, w in parts)
    return round(100 * sum(s * w for s, w in parts) / total_w, 1), notes


def fetch_fundamentals(symbol: str) -> Fundamentals:
    """Current snapshot from Yahoo (free). Returns empty fields on failure."""
    try:
        import yfinance as yf
    except ImportError:
        print("warning: yfinance not installed; skipping fundamentals", file=sys.stderr)
        return Fundamentals(symbol=symbol)
    try:
        info = yf.Ticker(symbol).info or {}
    except Exception as exc:  # network/provider errors must not stop the engine
        print(f"warning: fundamentals for {symbol} unavailable: {exc}", file=sys.stderr)
        return Fundamentals(symbol=symbol)

    def num(key):
        v = info.get(key)
        return float(v) if isinstance(v, (int, float)) else None

    return Fundamentals(
        symbol=symbol,
        trailing_pe=num("trailingPE"),
        forward_pe=num("forwardPE"),
        return_on_equity=num("returnOnEquity"),
        debt_to_equity=num("debtToEquity"),
        revenue_growth=num("revenueGrowth"),
        profit_margin=num("profitMargins"),
        free_cash_flow=num("freeCashflow"),
    )


STOCK_COMPANY_WEIGHT = 0.6  # stocks: 60% company quality, 40% US macro


def combine_fundamentals(symbol: str, company: float | None, macro: float | None) -> float | None:
    """Stocks blend company and macro; crypto and forex use macro only."""
    from autotrader.assets import STOCK, asset_class

    if asset_class(symbol) != STOCK:
        return macro
    if company is not None and macro is not None:
        return round(STOCK_COMPANY_WEIGHT * company + (1 - STOCK_COMPANY_WEIGHT) * macro, 1)
    return company if company is not None else macro


def cached_company_score(cache_dir):
    """Company score with a once-a-day disk cache (Yahoo's .info call takes seconds)."""
    import json
    import threading
    from datetime import date as _date
    from pathlib import Path

    folder = Path(cache_dir)
    lock = threading.Lock()

    def fn(symbol: str):
        path = folder / f"{symbol.upper()}.json"
        today = _date.today().isoformat()
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("day") == today:
                return data.get("score")
        score = score_fundamentals(fetch_fundamentals(symbol))[0]
        with lock:
            folder.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"day": today, "score": score}), encoding="utf-8")
        return score

    return fn


def make_fundamentals_fn(macro_model, company_fn=None, cache_dir=None):
    """Callable(symbol, as_of) -> combined fundamental score (or None)."""
    from autotrader.assets import STOCK, asset_class

    if company_fn is None:
        company_fn = (
            cached_company_score(cache_dir)
            if cache_dir
            else (lambda s: score_fundamentals(fetch_fundamentals(s))[0])
        )

    def fn(symbol: str, as_of=None):
        from datetime import date as _date

        as_of = as_of or _date.today()
        macro = macro_model.score_for(symbol, as_of).score if macro_model else None
        company = company_fn(symbol) if asset_class(symbol) == STOCK else None
        return combine_fundamentals(symbol, company, macro)

    return fn
