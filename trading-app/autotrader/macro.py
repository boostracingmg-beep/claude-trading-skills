"""Macro fundamentals from free FRED data (no API key: fredgraph.csv download).

Which releases matter per currency follows the forex-fundamentals-reference
skill (algotradingspace-dev/trader-skills): policy rate, inflation (CPI),
growth (GDP / industrial production / retail sales) and labor (payrolls,
unemployment). Each currency gets a 0-100 score where 50 is neutral and
higher means a stronger (more hawkish / faster growing) economy.

Derived scores:
  * Forex pair XXXUSD (long base): 50 + (score(XXX) - score(USD)) / 2
  * US stocks: growth + labor strength, cooling inflation, easing rates
  * Crypto: USD liquidity (easing rates, cooling inflation) and a weaker dollar

No look-ahead: each observation is only "known" after a publication lag
(monthly ~45 days, quarterly ~100 days). FRED data are revised, so the
backtest uses today's vintage of each number: a small remaining bias.
"""

from __future__ import annotations

import io
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from autotrader.assets import B3, CRYPTO, FOREX, asset_class

FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}"
TIMEOUT = 30

# Series per currency, chosen from the "high-value" releases of the skill.
# kind: rate | cpi | growth | unemployment | payrolls
SERIES: dict[str, dict[str, str]] = {
    "USD": {
        "rate": "FEDFUNDS",  # Fed funds rate
        "cpi": "CPIAUCSL",  # CPI
        "growth": "INDPRO",  # industrial production (ISM proxy)
        "retail": "RSAFS",  # retail sales
        "unemployment": "UNRATE",
        "payrolls": "PAYEMS",  # nonfarm payrolls
    },
    "EUR": {
        "rate": "ECBDFR",  # ECB deposit facility rate
        "cpi": "CP0000EZ19M086NEST",  # HICP
        "growth": "CLVMNACSCAB1GQEA19",  # real GDP
        "unemployment": "LRHUTTTTEZM156S",
    },
    "GBP": {
        "rate": "BOERUKM",  # Bank of England rate
        "cpi": "GBRCPIALLMINMEI",
        "growth": "NGDPRSAXDCGBQ",
        "unemployment": "LRHUTTTTGBM156S",
    },
    "AUD": {
        "rate": "IR3TIB01AUM156N",  # 3m interbank (tracks RBA)
        "cpi": "AUSCPIALLQINMEI",
        "growth": "NGDPRSAXDCAUQ",
        "unemployment": "LRHUTTTTAUM156S",
    },
    "NZD": {
        "rate": "IR3TIB01NZM156N",  # tracks RBNZ
        "cpi": "NZLCPIALLQINMEI",
        "growth": "NGDPRSAXDCNZQ",
        "unemployment": "LRHUTTTTNZQ156S",
    },
}

# Brazil (B3 index ETFs). Free FRED series: the policy-rate proxy is current; the
# OECD CPI and industrial production series stop updating in 2024-2025, so the
# score leans on rates and the real/dollar exchange rate (BRL=X, from prices).
SERIES["BRL"] = {
    "rate": "IRSTCI01BRM156N",  # overnight interbank rate (tracks the Selic)
    "cpi": "BRACPIALLMINMEI",
    "growth": "BRAPROINDMISMEI",  # industrial production
}

CURRENCY_WEIGHTS = {"rate": 0.35, "cpi": 0.25, "growth": 0.20, "labor": 0.20}


def _clamp(x: float) -> float:
    return max(0.0, min(100.0, x))


def publication_lag(series: pd.Series) -> timedelta:
    """Daily ~1 day, monthly ~45 days, quarterly ~100 days after the period start."""
    if len(series) < 3:
        return timedelta(days=100)
    step = pd.Series(series.index).diff().dt.days.median()
    if step <= 7:
        return timedelta(days=1)
    if step <= 40:
        return timedelta(days=45)
    return timedelta(days=100)


class FredProvider:
    """Downloads FRED series as CSV (free, no key) with a 1-day disk cache."""

    def __init__(self, cache_dir: str | Path, session=None):
        self.cache_dir = Path(cache_dir)
        self.session = session
        self._mem: dict[str, pd.Series | None] = {}
        import threading

        self._lock = threading.Lock()

    def _download(self, sid: str) -> str:
        if self.session is None:
            try:
                import requests
            except ImportError:
                print(
                    "error: requests is missing; pip install -r requirements.txt", file=sys.stderr
                )
                raise
            self.session = requests.Session()
        resp = self.session.get(FRED_CSV.format(sid=sid), timeout=TIMEOUT)
        resp.raise_for_status()
        return resp.text

    def series(self, sid: str) -> pd.Series | None:
        with self._lock:  # one download per series even when symbols run in parallel
            return self._series(sid)

    def _series(self, sid: str) -> pd.Series | None:
        if sid in self._mem:
            return self._mem[sid]
        cache = self.cache_dir / f"{sid}.csv"
        text = None
        if cache.exists() and (date.today() - date.fromtimestamp(cache.stat().st_mtime)).days < 1:
            text = cache.read_text(encoding="utf-8")
        if text is None:
            try:
                text = self._download(sid)
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                cache.write_text(text, encoding="utf-8")
            except Exception as exc:
                print(f"warning: FRED {sid} unavailable: {exc}", file=sys.stderr)
                text = cache.read_text(encoding="utf-8") if cache.exists() else None
        s = parse_fred_csv(text) if text else None
        self._mem[sid] = s
        return s


def parse_fred_csv(text: str) -> pd.Series | None:
    df = pd.read_csv(io.StringIO(text))
    if df.shape[1] < 2:
        return None
    s = pd.to_numeric(df.iloc[:, 1], errors="coerce")
    s.index = pd.to_datetime(df.iloc[:, 0])
    s = s.dropna().sort_index()
    return s if len(s) else None


@dataclass
class MacroScore:
    score: float | None
    parts: dict[str, float] = field(default_factory=dict)

    def describe(self) -> str:
        return ", ".join(f"{k} {v:.0f}" for k, v in self.parts.items())


class MacroModel:
    def __init__(self, provider):
        self.provider = provider
        self._avail: dict[str, tuple[pd.Series, pd.DatetimeIndex] | None] = {}
        self._memo: dict[tuple, MacroScore | dict] = {}
        self._day = date.today()

    def _roll(self) -> None:
        """Long-running app: drop caches once a day so new releases are picked up."""
        if date.today() != self._day:
            self._day = date.today()
            self._avail.clear()
            self._memo.clear()
            if hasattr(self.provider, "_mem"):
                self.provider._mem.clear()

    # ---------------------------------------------------------- data access
    def _availability(self, sid: str):
        """(series, date each value became public), computed once per series."""
        if sid not in self._avail:
            s = self.provider.series(sid)
            self._avail[sid] = (
                None if s is None or not len(s) else (s, s.index + publication_lag(s))
            )
        return self._avail[sid]

    def known(self, sid: str | None, as_of: date) -> pd.Series | None:
        """Observations already published at ``as_of`` (publication-lag aware)."""
        if not sid:
            return None
        av = self._availability(sid)
        if av is None:
            return None
        s, public = av
        n = int(public.searchsorted(pd.Timestamp(as_of), side="right"))
        return s.iloc[:n] if n >= 2 else None

    @staticmethod
    def _change(s: pd.Series, months: int) -> float | None:
        past = s[s.index <= s.index[-1] - pd.DateOffset(months=months)]
        return float(s.iloc[-1] - past.iloc[-1]) if len(past) else None

    @staticmethod
    def _yoy(s: pd.Series) -> float | None:
        past = s[s.index <= s.index[-1] - pd.DateOffset(months=12)]
        if not len(past) or past.iloc[-1] == 0:
            return None
        return 100 * (float(s.iloc[-1]) / float(past.iloc[-1]) - 1)

    # ------------------------------------------------------ component scores
    def components(self, ccy: str, as_of: date) -> dict[str, float]:
        key = ("components", ccy, as_of)
        if key not in self._memo:
            self._memo[key] = self._components(ccy, as_of)
        return self._memo[key]

    def _components(self, ccy: str, as_of: date) -> dict[str, float]:
        ids = SERIES.get(ccy, {})
        out: dict[str, float] = {}
        rate = self.known(ids.get("rate"), as_of)
        if rate is not None:
            chg = self._change(rate, 6)
            if chg is not None:
                out["rate"] = _clamp(50 + 50 * chg / 1.0)  # +1pp in 6m = fully hawkish
        cpi = self.known(ids.get("cpi"), as_of)
        if cpi is not None:
            yoy = self._yoy(cpi)
            if yoy is not None:
                out["cpi"] = _clamp(50 + 50 * (yoy - 2.0) / 3.0)  # above target = hawkish
        growth_parts = []
        for key in ("growth", "retail"):
            g = self.known(ids.get(key), as_of)
            if g is not None:
                yoy = self._yoy(g)
                if yoy is not None:
                    growth_parts.append(_clamp(50 + 50 * yoy / 4.0))
        if growth_parts:
            out["growth"] = sum(growth_parts) / len(growth_parts)
        labor_parts = []
        un = self.known(ids.get("unemployment"), as_of)
        if un is not None:
            chg = self._change(un, 6)
            if chg is not None:
                labor_parts.append(_clamp(50 - 50 * chg / 1.0))
        pay = self.known(ids.get("payrolls"), as_of)
        if pay is not None and len(pay) >= 4:
            avg = float(pay.diff().iloc[-3:].mean())  # thousands per month
            labor_parts.append(_clamp(50 + 50 * avg / 250.0))
        if labor_parts:
            out["labor"] = sum(labor_parts) / len(labor_parts)
        return out

    def currency_score(self, ccy: str, as_of: date) -> MacroScore:
        parts = self.components(ccy, as_of)
        if not parts:
            return MacroScore(None)
        w = {k: CURRENCY_WEIGHTS[k] for k in parts}
        score = sum(parts[k] * w[k] for k in parts) / sum(w.values())
        return MacroScore(round(score, 1), parts)

    def pair_score(self, symbol: str, as_of: date) -> MacroScore:
        base = symbol.upper()[:3]
        b, u = self.currency_score(base, as_of), self.currency_score("USD", as_of)
        if b.score is None or u.score is None:
            return MacroScore(None)
        return MacroScore(
            round(_clamp(50 + (b.score - u.score) / 2), 1), {base: b.score, "USD": u.score}
        )

    def us_equity_score(self, as_of: date) -> MacroScore:
        p = self.components("USD", as_of)
        parts, weights = {}, {}
        if "growth" in p:
            parts["growth"], weights["growth"] = p["growth"], 0.30
        if "labor" in p:
            parts["labor"], weights["labor"] = p["labor"], 0.25
        if "cpi" in p:
            parts["inflation_cooling"], weights["inflation_cooling"] = 100 - p["cpi"], 0.20
        if "rate" in p:
            parts["rates_easing"], weights["rates_easing"] = 100 - p["rate"], 0.25
        if not parts:
            return MacroScore(None)
        s = sum(parts[k] * weights[k] for k in parts) / sum(weights.values())
        return MacroScore(round(s, 1), parts)

    def crypto_score(self, as_of: date) -> MacroScore:
        p = self.components("USD", as_of)
        usd = self.currency_score("USD", as_of).score
        parts, weights = {}, {}
        if "rate" in p:
            parts["rates_easing"], weights["rates_easing"] = 100 - p["rate"], 0.45
        if "cpi" in p:
            parts["inflation_cooling"], weights["inflation_cooling"] = 100 - p["cpi"], 0.25
        if "growth" in p:
            parts["growth"], weights["growth"] = p["growth"], 0.15
        if usd is not None:
            parts["weak_dollar"], weights["weak_dollar"] = 100 - usd, 0.15
        if not parts:
            return MacroScore(None)
        s = sum(parts[k] * weights[k] for k in parts) / sum(weights.values())
        return MacroScore(round(s, 1), parts)

    def b3_equity_score(self, as_of: date) -> MacroScore:
        """Brazilian stocks like easing rates, cooling inflation and growth."""
        p = self.components("BRL", as_of)
        parts, weights = {}, {}
        if "rate" in p:
            parts["rates_easing"], weights["rates_easing"] = 100 - p["rate"], 0.50
        if "cpi" in p:
            parts["inflation_cooling"], weights["inflation_cooling"] = 100 - p["cpi"], 0.25
        if "growth" in p:
            parts["growth"], weights["growth"] = p["growth"], 0.25
        if not parts:
            return MacroScore(None)
        s = sum(parts[k] * weights[k] for k in parts) / sum(weights.values())
        return MacroScore(round(s, 1), parts)

    def score_for(self, symbol: str, as_of: date) -> MacroScore:
        self._roll()
        kind = asset_class(symbol)
        group = symbol.upper()[:3] if kind == FOREX else kind  # stocks/crypto share one score
        key = ("score", group, as_of)
        if key not in self._memo:
            if kind == FOREX:
                self._memo[key] = self.pair_score(symbol, as_of)
            elif kind == CRYPTO:
                self._memo[key] = self.crypto_score(as_of)
            elif kind == B3:
                self._memo[key] = self.b3_equity_score(as_of)
            else:
                self._memo[key] = self.us_equity_score(as_of)
        return self._memo[key]

    def monthly_series(self, symbol: str, start: date, end: date) -> pd.Series:
        """Score on the 1st and 15th of each month, for fast backtest lookups."""
        dates = pd.date_range(start, end, freq="SMS")
        vals = {d: self.score_for(symbol, d.date()).score for d in dates}
        return pd.Series(vals, dtype="float64").dropna()
