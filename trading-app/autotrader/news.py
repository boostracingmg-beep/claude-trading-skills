"""Free news sentiment (Yahoo Finance headlines via yfinance) for short decisions.

A small finance word list scores each headline (+ positive, - negative). The
news score is 0-100 with 50 = neutral. It is a blunt tool: it reads words, not
meaning, and only sees the last ~10-20 Yahoo headlines. There is no free
historical news archive here, so news cannot be backtested.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

POSITIVE = {
    "beat", "beats", "surge", "surges", "soar", "soars", "record", "upgrade",
    "upgraded", "outperform", "raise", "raises", "raised", "growth", "profit",
    "profits", "gain", "gains", "rally", "rallies", "strong", "stronger",
    "bullish", "boost", "boosts", "jump", "jumps", "rebound", "expands",
    "approval", "approved", "wins", "win", "hawkish", "hike", "hikes", "optimism",
    "exceeds", "tops", "higher", "rises", "rise", "buyback", "dividend",
}  # fmt: skip
NEGATIVE = {
    "miss", "misses", "missed", "plunge", "plunges", "slump", "slumps", "fall",
    "falls", "drop", "drops", "downgrade", "downgraded", "underperform", "cut",
    "cuts", "lawsuit", "probe", "investigation", "fraud", "loss", "losses",
    "weak", "weaker", "bearish", "warning", "warns", "recall", "layoffs",
    "layoff", "bankruptcy", "default", "decline", "declines", "slowdown",
    "recession", "crash", "tumble", "tumbles", "sinks", "sink", "lower", "fine",
    "fined", "dovish", "sell-off", "selloff", "fears", "concern", "concerns",
    "delay", "delayed", "halt", "halts", "scandal", "sanctions", "tariff", "tariffs",
}  # fmt: skip
WORD = re.compile(r"[a-z][a-z\-']*")


def headline_score(text: str) -> float | None:
    """+1 all positive words, -1 all negative, None when no scored word."""
    words = WORD.findall(text.lower())
    pos = sum(w in POSITIVE for w in words)
    neg = sum(w in NEGATIVE for w in words)
    if pos + neg == 0:
        return None
    return (pos - neg) / (pos + neg)


@dataclass
class NewsScore:
    score: float | None  # 0-100, 50 neutral, None = not enough news
    scored: int = 0
    total: int = 0
    headlines: list[dict] = field(default_factory=list)


def score_headlines(items: list[dict], min_headlines: int = 3) -> NewsScore:
    """items: [{"title", "summary", "time"(datetime, optional)}]."""
    scores, shown = [], []
    for it in items:
        s = headline_score(f"{it.get('title', '')}. {it.get('summary', '')}")
        shown.append({"title": it.get("title", ""), "score": s})
        if s is not None:
            scores.append(s)
    if len(scores) < min_headlines:
        return NewsScore(None, len(scores), len(items), shown)
    return NewsScore(round(50 + 50 * sum(scores) / len(scores), 1), len(scores), len(items), shown)


def _parse_item(raw: dict) -> dict | None:
    c = raw.get("content") if isinstance(raw.get("content"), dict) else raw
    title = c.get("title") or ""
    if not title:
        return None
    when = None
    if c.get("pubDate"):
        try:
            when = datetime.fromisoformat(str(c["pubDate"]).replace("Z", "+00:00"))
        except ValueError:
            when = None
    elif raw.get("providerPublishTime"):
        when = datetime.fromtimestamp(int(raw["providerPublishTime"]), tz=timezone.utc)
    return {"title": title, "summary": c.get("summary") or "", "time": when}


class YahooNews:
    """Latest headlines per symbol, cached in memory (default 30 minutes)."""

    def __init__(self, ttl_minutes: int = 30, max_age_days: int = 7):
        self.ttl = ttl_minutes * 60
        self.max_age = timedelta(days=max_age_days)
        self._cache: dict[str, tuple[float, list[dict]]] = {}

    def headlines(self, symbol: str) -> list[dict]:
        hit = self._cache.get(symbol)
        if hit and time.time() - hit[0] < self.ttl:
            return hit[1]
        try:
            import yfinance as yf
        except ImportError:
            print(
                "error: yfinance is not installed; pip install -r requirements.txt", file=sys.stderr
            )
            raise
        raw = yf.Ticker(symbol).news or []
        now = datetime.now(timezone.utc)
        items = []
        for r in raw:
            it = _parse_item(r)
            if it and (it["time"] is None or now - it["time"] <= self.max_age):
                items.append(it)
        self._cache[symbol] = (time.time(), items)
        return items

    def score(self, symbol: str, min_headlines: int = 3) -> NewsScore:
        return score_headlines(self.headlines(symbol), min_headlines)
