"""Short (sell) setups decided ONLY by fundamentals and news.

Confluences (max 5): negative fundamentals 2 points, very negative +1,
negative news 1 point, very negative news +1. A short needs at least
``min_confluences`` (default 3 = negative fundamentals AND negative news).
The chart is not used to decide; ATR only sets the stop distance.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from autotrader import indicators as ind
from autotrader.config import ShortConfig

MAX_SHORT_CONFLUENCES = 5
SHORT_LABELS_PT = {
    "fundamentals_negative": "Fundamentos negativos (x2)",
    "fundamentals_very_negative": "Fundamentos muito negativos",
    "news_negative": "Notícias negativas",
    "news_very_negative": "Notícias muito negativas",
}
WEIGHTS = {
    "fundamentals_negative": 2,
    "fundamentals_very_negative": 1,
    "news_negative": 1,
    "news_very_negative": 1,
}


@dataclass
class ShortSetup:
    symbol: str
    date: pd.Timestamp
    close: float
    fundamental_score: float | None
    news_score: float | None
    headlines: int = 0
    confluences: int = 0
    confluence_list: list[str] = field(default_factory=list)
    entry: float | None = None
    stop: float | None = None
    target: float | None = None
    is_signal: bool = False
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        r4 = lambda v: None if v is None else round(v, 4)  # noqa: E731
        return {
            "symbol": self.symbol,
            "side": "short",
            "date": str(self.date.date()),
            "close": r4(self.close),
            "score": self.fundamental_score,
            "fundamental_score": self.fundamental_score,
            "news_score": self.news_score,
            "headlines": self.headlines,
            "confluences": self.confluences,
            "max_confluences": MAX_SHORT_CONFLUENCES,
            "confluence_list": self.confluence_list,
            "entry": r4(self.entry),
            "stop": r4(self.stop),
            "target": r4(self.target),
            "is_signal": self.is_signal,
            "reasons": self.reasons,
        }


def evaluate_short(
    symbol: str,
    df: pd.DataFrame,
    fundamental_score: float | None,
    news_score: float | None,
    headlines: int,
    cfg: ShortConfig,
    atr_period: int = 14,
) -> ShortSetup:
    close = float(df["close"].iloc[-1])
    s = ShortSetup(symbol, df.index[-1], close, fundamental_score, news_score, headlines)
    checks = {}
    if fundamental_score is None:
        s.reasons.append("no fundamental data")
    else:
        checks["fundamentals_negative"] = fundamental_score <= cfg.max_fundamental
        checks["fundamentals_very_negative"] = fundamental_score <= cfg.strong_fundamental
        if not checks["fundamentals_negative"]:
            s.reasons.append(
                f"fundamentals {fundamental_score:.0f} not negative (> {cfg.max_fundamental:.0f})"
            )
    if news_score is None:
        s.reasons.append(
            f"not enough news ({headlines} scored headlines, need {cfg.min_headlines})"
        )
    else:
        checks["news_negative"] = news_score <= cfg.max_news
        checks["news_very_negative"] = news_score <= cfg.strong_news
        if not checks["news_negative"]:
            s.reasons.append(f"news {news_score:.0f} not negative (> {cfg.max_news:.0f})")
    s.confluence_list = [k for k in WEIGHTS if checks.get(k)]
    s.confluences = sum(WEIGHTS[k] for k in s.confluence_list)
    atr = float(ind.atr(df, atr_period).iloc[-1]) if len(df) > atr_period else float("nan")
    if not atr > 0:
        s.reasons.append("no ATR for the stop")
        return s
    s.entry = close
    s.stop = close + cfg.stop_atr_mult * atr
    s.target = close - cfg.reward_risk * (s.stop - close)
    if s.target <= 0:
        s.reasons.append("target below zero")
        return s
    both = checks.get("fundamentals_negative") and checks.get("news_negative")
    s.is_signal = bool(both and s.confluences >= cfg.min_confluences)
    if s.is_signal:
        s.reasons = [f"SELL: {s.confluences}/{MAX_SHORT_CONFLUENCES} (fundamentals + news)"]
    elif both:
        s.reasons.append(f"{s.confluences} confluences below {cfg.min_confluences}")
    return s


def short_multiplier(cfg: ShortConfig, confluences: int) -> float:
    mult = 0.0
    for count, value in sorted((int(k), float(v)) for k, v in cfg.risk_multipliers.items()):
        if confluences >= count:
            mult = value
    return mult
