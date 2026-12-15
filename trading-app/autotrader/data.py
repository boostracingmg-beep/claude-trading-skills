"""Market data providers. Free sources only: Yahoo Finance (yfinance) and CSV files."""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

REQUIRED = ["open", "high", "low", "close", "volume"]


def normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Lowercase columns, DatetimeIndex (tz-naive), sorted, no NaN closes."""
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = df.columns.get_level_values(0)
    out = df.rename(columns={c: str(c).lower().replace(" ", "_") for c in df.columns})
    if "date" in out.columns:
        out = out.set_index("date")
    out.index = pd.to_datetime(out.index)
    if getattr(out.index, "tz", None) is not None:
        out.index = out.index.tz_localize(None)
    missing = [c for c in REQUIRED if c not in out.columns]
    if missing:
        raise ValueError(f"OHLCV data missing columns: {missing}")
    out = out[REQUIRED].astype(float).sort_index()
    out = out[~out.index.duplicated(keep="last")]
    return out.dropna(subset=["close"])


def _last_quote(df: pd.DataFrame) -> dict:
    ts = df.index[-1]
    return {"price": float(df["close"].iloc[-1]), "time": int(pd.Timestamp(ts).timestamp())}


class CSVProvider:
    """Reads <data_dir>/<SYMBOL>.csv with a date column + OHLCV."""

    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)

    def history(self, symbol: str, start: date | None = None, end: date | None = None):
        path = self.data_dir / f"{symbol.upper()}.csv"
        if not path.exists():
            raise FileNotFoundError(f"no CSV for {symbol}: {path}")
        df = normalize_ohlcv(pd.read_csv(path))
        if start is not None:
            df = df[df.index >= pd.Timestamp(start)]
        if end is not None:
            df = df[df.index <= pd.Timestamp(end)]
        return df

    def intraday(self, symbol: str, interval: str, period: str) -> pd.DataFrame:
        return self.history(symbol)  # offline files only hold daily bars

    def quote(self, symbol: str) -> dict:
        return _last_quote(self.history(symbol))

    def daily_live(self, symbol: str) -> pd.DataFrame:
        return self.history(symbol)


class YahooProvider:
    """Daily bars via yfinance (free, split/dividend adjusted), cached to CSV."""

    def __init__(self, cache_dir: str | Path, max_cache_age_days: int = 1):
        self.cache_dir = Path(cache_dir)
        self.max_cache_age_days = max_cache_age_days

    def _download(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        try:
            import yfinance as yf
        except ImportError:
            print(
                "error: yfinance is not installed; run "
                "`pip install -r trading-app/requirements.txt`",
                file=sys.stderr,
            )
            raise
        raw = yf.download(
            symbol,
            start=start.isoformat(),
            end=(end + timedelta(days=1)).isoformat(),
            interval="1d",
            auto_adjust=True,
            progress=False,
            timeout=30,
        )
        if raw is None or raw.empty:
            raise ValueError(f"Yahoo returned no data for {symbol}")
        return normalize_ohlcv(raw)

    def history(self, symbol: str, start: date | None = None, end: date | None = None):
        end = end or date.today()
        start = start or end - timedelta(days=365 * 15 + 30)
        cache = self.cache_dir / f"{symbol.upper()}.csv"
        if cache.exists():
            cached = normalize_ohlcv(pd.read_csv(cache))
            fresh = (date.today() - cached.index[-1].date()).days <= self.max_cache_age_days + 3
            if cached.index[0].date() <= start + timedelta(days=7) and fresh:
                return cached[
                    (cached.index >= pd.Timestamp(start)) & (cached.index <= pd.Timestamp(end))
                ]
        df = self._download(symbol, start, end)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        df.rename_axis("date").to_csv(cache)
        return df

    # ---- live chart helpers (short in-memory cache; no disk) ----
    _live: dict = {}

    def _cached(self, key, ttl, fn):
        import time

        hit = self._live.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        val = fn()
        self._live[key] = (time.time(), val)
        return val

    def _yf(self):
        try:
            import yfinance as yf
        except ImportError:
            print(
                "error: yfinance is not installed; pip install -r requirements.txt", file=sys.stderr
            )
            raise
        return yf

    def intraday(self, symbol: str, interval: str, period: str) -> pd.DataFrame:
        def load():
            raw = (
                self._yf()
                .Ticker(symbol)
                .history(period=period, interval=interval, auto_adjust=True, timeout=30)
            )
            if raw is None or raw.empty:
                raise ValueError(f"Yahoo returned no {interval} data for {symbol}")
            df = raw.copy()
            df.index = pd.to_datetime(df.index, utc=True).tz_convert(None)
            return normalize_ohlcv(df)

        return self._cached(("intraday", symbol, interval), 60, load)

    def quote(self, symbol: str) -> dict:
        """Latest traded price (1-minute bars, ~15 s cache)."""

        def load():
            raw = self._yf().Ticker(symbol).history(period="1d", interval="1m", timeout=30)
            if raw is None or raw.empty:
                raw = self._yf().Ticker(symbol).history(period="5d", interval="1d", timeout=30)
            if raw is None or raw.empty:
                raise ValueError(f"no quote for {symbol}")
            ts = pd.Timestamp(raw.index[-1])
            ts = ts.tz_convert("UTC") if ts.tzinfo else ts
            return {"price": float(raw["Close"].iloc[-1]), "time": int(ts.timestamp())}

        return self._cached(("quote", symbol), 15, load)

    def daily_live(self, symbol: str) -> pd.DataFrame:
        """Daily history refreshed every few minutes (includes today's forming bar)."""

        def load():
            df = self.history(symbol, end=date.today())
            recent = self._yf().Ticker(symbol).history(period="5d", interval="1d", timeout=30)
            if recent is not None and not recent.empty:
                r = recent.copy()
                r.index = pd.to_datetime([pd.Timestamp(t).date() for t in r.index])
                r = normalize_ohlcv(r)
                df = pd.concat([df[df.index < r.index[0]], r])
            return df

        return self._cached(("daily_live", symbol), 300, load)


def make_provider(data_dir: str | Path, source: str = "yahoo"):
    if source == "csv":
        return CSVProvider(data_dir)
    return YahooProvider(data_dir)
