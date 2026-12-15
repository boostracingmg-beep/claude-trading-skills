"""Market data providers. Free sources only: Yahoo Finance (yfinance) and CSV files."""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from autotrader.assets import B3, BRL_PAIR, asset_class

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


def parallel_map(fn, items, workers: int = 8) -> tuple[dict, dict]:
    """Run ``fn(item)`` for many symbols at once (network bound). Returns (results, errors)."""
    from concurrent.futures import ThreadPoolExecutor

    items = list(dict.fromkeys(items))
    results, errors = {}, {}
    if not items:
        return results, errors
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as pool:
        futures = {item: pool.submit(fn, item) for item in items}
        for item, fut in futures.items():
            try:
                results[item] = fut.result()
            except Exception as exc:  # one bad symbol must not stop the others
                errors[item] = exc
    return results, errors


def _last_quote(df: pd.DataFrame) -> dict:
    ts = df.index[-1]
    return {"price": float(df["close"].iloc[-1]), "time": int(pd.Timestamp(ts).timestamp())}


class CSVProvider:
    """Reads <data_dir>/<SYMBOL>.csv with a date column + OHLCV."""

    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)

    def history(
        self,
        symbol: str,
        start: date | None = None,
        end: date | None = None,
        fresh_after: date | None = None,
    ):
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

    CACHE_HOURS = 6  # re-download a symbol at most every 6 hours

    def __init__(self, cache_dir: str | Path, max_cache_age_days: int = 1):
        self.cache_dir = Path(cache_dir)
        self.max_cache_age_days = max_cache_age_days
        self._frames: dict[str, tuple[float, pd.DataFrame]] = {}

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
        # Ticker.history is safe to call from several threads (yf.download is not).
        raw = yf.Ticker(symbol).history(
            start=start.isoformat(),
            end=(end + timedelta(days=1)).isoformat(),
            interval="1d",
            auto_adjust=True,
            timeout=30,
        )
        if raw is None or raw.empty:
            raise ValueError(f"Yahoo returned no data for {symbol}")
        df = normalize_ohlcv(raw)
        if asset_class(symbol) == B3:
            df = self._to_usd(df, start, end)
        return df

    def _brl(self, start: date | None = None, end: date | None = None) -> pd.Series:
        """BRL per USD (daily close), for converting B3 prices to dollars."""
        fx = self.history(BRL_PAIR, start, end or date.today())["close"]
        return fx[fx > 0]

    def _to_usd(self, df: pd.DataFrame, start=None, end=None) -> pd.DataFrame:
        fx = self._brl(start - timedelta(days=10) if start else None, end)
        rate = fx.reindex(df.index.union(fx.index)).ffill().reindex(df.index).bfill()
        out = df.copy()
        for col in ("open", "high", "low", "close"):
            out[col] = df[col] / rate
        return out

    def _usd_now(self, symbol: str, price: float) -> float:
        if asset_class(symbol) != B3:
            return price
        return price / self.quote(BRL_PAIR)["price"]

    FRESH_RETRY_MIN = 10  # when a new bar is due, re-check Yahoo at most every 10 min

    def history(
        self,
        symbol: str,
        start: date | None = None,
        end: date | None = None,
        fresh_after: date | None = None,
    ):
        """Daily bars. ``fresh_after``: a closed bar for that date is due, so an
        older cache is refreshed (at most every FRESH_RETRY_MIN minutes)."""
        end = end or date.today()
        # 16 years: covers the daily 15-year backtest plus its SMA200 warm-up.
        start = start or end - timedelta(days=int(365.25 * 16) + 30)
        import time

        cache = self.cache_dir / f"{symbol.upper()}.csv"

        def window(df):
            return df[(df.index >= pd.Timestamp(start)) & (df.index <= pd.Timestamp(end))]

        if cache.exists():
            age_h = (time.time() - cache.stat().st_mtime) / 3600
            mem = self._frames.get(symbol)
            if mem and mem[0] == cache.stat().st_mtime:
                cached = mem[1]  # parsed already: skip re-reading the CSV
            else:
                cached = normalize_ohlcv(pd.read_csv(cache))
                self._frames[symbol] = (cache.stat().st_mtime, cached)
            # Recent download: use it even if the asset has less history than asked
            # (e.g. SOL-USD); this used to trigger a full re-download every call.
            covers = cached.index[0].date() <= start + timedelta(days=7)
            missing_bar = fresh_after is not None and cached.index[-1].date() < fresh_after
            if missing_bar:
                if age_h * 60 < self.FRESH_RETRY_MIN:
                    return window(cached)
            elif age_h < self.CACHE_HOURS or (
                covers and (date.today() - cached.index[-1].date()).days <= self.max_cache_age_days
            ):
                return window(cached)
        df = self._download(symbol, start, end)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        df.rename_axis("date").to_csv(cache)
        self._frames[symbol] = (cache.stat().st_mtime, df)
        return window(df)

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
            df = normalize_ohlcv(df)
            if asset_class(symbol) == B3:  # convert at the current BRL rate
                k = self._usd_now(symbol, 1.0)
                for col in ("open", "high", "low", "close"):
                    df[col] = df[col] * k
            return df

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
            price = float(raw["Close"].iloc[-1])
            if asset_class(symbol) == B3:
                price = self._usd_now(symbol, price)
            return {"price": price, "time": int(ts.timestamp())}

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
                if asset_class(symbol) == B3:
                    r = self._to_usd(r)
                df = pd.concat([df[df.index < r.index[0]], r])
            return df

        return self._cached(("daily_live", symbol), 300, load)


def make_provider(data_dir: str | Path, source: str = "yahoo"):
    if source == "csv":
        return CSVProvider(data_dir)
    return YahooProvider(data_dir)
