"""Confluence strategy: fundamentals (60%) + chart analysis (40%).

Fundamentals: company quality + US macro for stocks, US liquidity for crypto,
and the currency macro differential for forex (see macro.py). The chart part
is trend + Fibonacci pullback + momentum. A trade needs every chart gate below
AND a fundamental score at or above ``min_fundamental_score``.

Long-only. A setup needs all of:
  * Trend: close > SMA(slow) and SMA(fast) > SMA(slow)
  * Fibonacci: last swing is up, and the bar dipped into the 38.2%-61.8%
    retracement zone and closed back above the 61.8% level
  * Confirmation: bullish bar (close > open and close > previous close),
    RSI inside [rsi_min, rsi_max]
  * Confluences >= ``min_confluences`` (of 9; positive fundamentals count 2,
    strong fundamentals +1, trend, SMA200 rising, Fibonacci bounce,
    candle+RSI, MACD rising and Ichimoku 1 each). The count also scales the
    position size (risk.confluence_multiplier).
Stop: below the 78.6% retracement (minus an ATR buffer).
Target: Fibonacci extension of the swing (default 1.272).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from autotrader import indicators as ind
from autotrader.assets import FOREX, asset_class
from autotrader.config import StrategyConfig
from autotrader.fibonacci import FibLevels, Swing, fib_levels

# Independent bullish confluences. Fundamentals weigh more: positive fundamentals
# count as 2, strong fundamentals add 1 more. Total possible = 9.
CONFLUENCE_WEIGHTS = {
    "fundamentals_positive": 2,
    "fundamentals_strong": 1,
    "trend": 1,
    "sma200_rising": 1,
    "fibonacci_bounce": 1,
    "candle_rsi": 1,
    "macd_rising": 1,
    "ichimoku": 1,
    "ema_trend": 1,  # only when strategy.ema_confluence is on
    # weak, optional (only when strategy.weak_indicators is on; replace candle_rsi/macd_rising)
    "candle": 1,
    "rsi_ok": 0.5,
    "macd_weak": 0.5,
    "bollinger_low": 0.5,
}
WEAK_KEYS = ("candle", "rsi_ok", "macd_weak", "bollinger_low")
MAX_CONFLUENCES = 9  # without the optional EMA and the weak-indicator mode
MAX_WEAK_CONFLUENCES = 9.5  # weak mode: candle 1 + RSI/MACD/Bollinger 0.5 each, no candle_rsi/macd
STRONG_FUNDAMENTAL = 70.0
CONFLUENCE_LABELS_PT = {
    "fundamentals_positive": "Fundamentos positivos (x2)",
    "fundamentals_strong": "Fundamentos fortes",
    "trend": "Tendência de alta",
    "sma200_rising": "SMA200 subindo",
    "fibonacci_bounce": "Repique no Fibonacci",
    "candle_rsi": "Candle + RSI",
    "macd_rising": "MACD subindo",
    "ichimoku": "Acima da nuvem Ichimoku",
    "ema_trend": "EMA 12 acima da EMA 26",
    "candle": "Candle de alta",
    "rsi_ok": "RSI na faixa (fraca)",
    "macd_weak": "MACD subindo (fraca)",
    "bollinger_low": "Metade de baixo da Bollinger (fraca)",
}


@dataclass
class Analysis:
    symbol: str
    date: pd.Timestamp
    close: float
    score: float = 0.0
    technical_score: float = 0.0
    fundamental_score: float | None = None
    trend_ok: bool = False
    fib_ok: bool = False
    confirm_ok: bool = False
    rsi: float | None = None
    atr: float | None = None
    fib: FibLevels | None = None
    entry: float | None = None
    stop: float | None = None
    target: float | None = None
    reward_risk: float | None = None
    is_signal: bool = False
    reasons: list[str] = field(default_factory=list)
    confluences: int = 0
    max_confluences: int = MAX_CONFLUENCES
    confluence_list: list[str] = field(default_factory=list)
    fundamentals_counted: bool = True

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "date": str(self.date.date()),
            "close": round(self.close, 4),
            "score": round(self.score, 1),
            "technical_score": round(self.technical_score, 1),
            "fundamental_score": self.fundamental_score,
            "trend_ok": self.trend_ok,
            "fib_ok": self.fib_ok,
            "confirm_ok": self.confirm_ok,
            "rsi": None if self.rsi is None else round(self.rsi, 1),
            "atr": None if self.atr is None else round(self.atr, 4),
            "entry": None if self.entry is None else round(self.entry, 4),
            "stop": None if self.stop is None else round(self.stop, 4),
            "target": None if self.target is None else round(self.target, 4),
            "reward_risk": None if self.reward_risk is None else round(self.reward_risk, 2),
            "is_signal": self.is_signal,
            "fib": None if self.fib is None else self.fib.to_dict(),
            "reasons": self.reasons,
            "confluences": self.confluences,
            "max_confluences": self.max_confluences,
            "confluence_list": self.confluence_list,
        }


class FeatureCache:
    """Precomputes indicator series once per symbol (backtests reuse it)."""

    def __init__(self, df: pd.DataFrame, cfg: StrategyConfig):
        close = df["close"]
        self.df = df
        self.sma_fast = ind.sma(close, cfg.trend_fast)
        self.sma_slow = ind.sma(close, cfg.trend_slow)
        self.rsi = ind.rsi(close, cfg.rsi_period)
        self.atr = ind.atr(df, cfg.atr_period)
        self.macd_hist = ind.macd(close)["hist"]
        self.ichimoku = ind.ichimoku(df)
        self.bb_mid = ind.bollinger(close)["mid"].to_numpy(dtype=float)
        # numpy views: scalar access in the hot loop is ~50x faster than pandas .iloc
        self.index = df.index
        self.o = df["open"].to_numpy(dtype=float)
        self.h = df["high"].to_numpy(dtype=float)
        self.lo = df["low"].to_numpy(dtype=float)
        self.c = close.to_numpy(dtype=float)
        self.sf = self.sma_fast.to_numpy(dtype=float)
        self.ss = self.sma_slow.to_numpy(dtype=float)
        self.rsi_a = self.rsi.to_numpy(dtype=float)
        self.atr_a = self.atr.to_numpy(dtype=float)
        self.hist_a = self.macd_hist.to_numpy(dtype=float)
        self.cloud_top = self.ichimoku["cloud_top"].to_numpy(dtype=float)
        self.tenkan = self.ichimoku["tenkan"].to_numpy(dtype=float)
        self.kijun = self.ichimoku["kijun"].to_numpy(dtype=float)
        ema_f = close.ewm(span=12, adjust=False).mean().to_numpy(dtype=float)
        ema_s = close.ewm(span=26, adjust=False).mean().to_numpy(dtype=float)
        self.ema_up = ema_f > ema_s
        if cfg.entry_mode == "sma_cross":
            fast = close.rolling(20).mean().to_numpy(dtype=float)
            slow = close.rolling(50).mean().to_numpy(dtype=float)
        else:
            fast, slow = ema_f, ema_s
        above = fast > slow
        was = np.roll(above, 1)
        was[0] = True
        below_prev = np.roll(fast <= slow, 1)
        below_prev[0] = False
        self.cross_up = above & below_prev  # crossed above on this bar
        self.cross_down = (~above) & was & ~np.isnan(slow)
        prev = np.roll(self.c, 1)
        prev[0] = np.nan
        with np.errstate(invalid="ignore"):
            if cfg.entry_mode != "fib":
                self.candidate = self.cross_up & (self.c > self.ss)
                return
            if cfg.weak_indicators:  # RSI is optional: trend + bullish candle only
                self.candidate = (
                    (self.c > self.ss) & (self.sf > self.ss) & (self.c > self.o) & (self.c > prev)
                )
                return
            # Bars that can possibly signal: trend + bullish candle + RSI in range.
            self.candidate = (
                (self.c > self.ss)
                & (self.sf > self.ss)
                & (self.c > self.o)
                & (self.c > prev)
                & (self.rsi_a >= cfg.rsi_min)
                & (self.rsi_a <= cfg.rsi_max)
            )

    def swing_before(self, i: int, lookback: int) -> Swing | None:
        """Same as find_last_swing(df.iloc[:i], lookback), on numpy arrays."""
        if i < max(lookback // 2, 5):
            return None
        start = max(0, i - lookback)
        hi = self.h[start:i]
        lo = self.lo[start:i]
        jh = int(np.argmax(hi))
        jl = int(np.argmin(lo))
        swing = Swing(
            low=float(lo[jl]),
            high=float(hi[jh]),
            low_date=self.index[start + jl],
            high_date=self.index[start + jh],
        )
        return swing if swing.range > 0 else None


class ConfluenceStrategy:
    name = "fib_trend_confluence"

    def __init__(self, cfg: StrategyConfig | None = None):
        self.cfg = cfg or StrategyConfig()

    def exit_signal(self, f: FeatureCache, i: int) -> bool:
        """Cross modes leave on the opposite cross (checked on the closed bar)."""
        return self.cfg.entry_mode != "fib" and bool(f.cross_down[i])

    @property
    def warmup(self) -> int:
        return max(self.cfg.trend_slow, self.cfg.swing_lookback) + 5

    def analyze(
        self,
        symbol: str,
        df: pd.DataFrame,
        fundamental_score: float | None = None,
        features: FeatureCache | None = None,
        i: int | None = None,
    ) -> Analysis:
        """Analyze bar ``i`` (default: last bar) using only data up to that bar."""
        cfg = self.cfg
        i = len(df) - 1 if i is None else i
        features = features or FeatureCache(df, cfg)
        f = features
        a = Analysis(symbol=symbol, date=f.index[i], close=float(f.c[i]))
        a.fundamental_score = fundamental_score
        if i + 1 < self.warmup:
            a.reasons.append("not enough history")
            return a

        sma_f = f.sf[i]
        sma_s = f.ss[i]
        a.rsi = float(f.rsi_a[i])
        a.atr = float(f.atr_a[i])
        hist_now = f.hist_a[i]
        hist_prev = f.hist_a[i - 1]
        prev_close = float(f.c[i - 1])
        bar_open, bar_low = float(f.o[i]), float(f.lo[i])

        # --- Trend (0-35)
        trend_pts = 0.0
        if a.close > sma_s:
            trend_pts += 15
        if sma_f > sma_s:
            trend_pts += 10
        if a.close > sma_f:
            trend_pts += 5
        if f.ss[i] > f.ss[i - 20]:
            trend_pts += 5
        a.trend_ok = bool(a.close > sma_s and sma_f > sma_s)
        if not a.trend_ok:
            a.reasons.append("trend filter failed (price/SMA50 not above SMA200)")

        # --- Fibonacci (0-35). The swing excludes the current bar.
        fib_pts = 0.0
        swing = f.swing_before(i, cfg.swing_lookback)
        if swing is not None and swing.is_up:
            levels = fib_levels(swing)
            a.fib = levels
            zone_low, zone_high = levels.zone(0.382, 0.618)
            touched = bar_low <= zone_high
            held = a.close >= levels.retracements[0.618]
            not_broken = bar_low >= levels.retracements[0.786]
            if touched:
                fib_pts += 15
            if held:
                fib_pts += 10
            if not_broken:
                fib_pts += 10
            a.fib_ok = bool(touched and held and a.close <= swing.high)
            if not a.fib_ok:
                a.reasons.append("price not bouncing in the 38.2%-61.8% Fibonacci zone")
        else:
            a.reasons.append("no recent Fibonacci upswing")

        if cfg.entry_mode != "fib":
            # Cross entry replaces the Fibonacci pullback; the swing still feeds the report.
            a.fib_ok = bool(f.cross_up[i])
            fib_pts = 35.0 if a.fib_ok else 0.0
            a.reasons = [r for r in a.reasons if "Fibonacci" not in r]
            if not a.fib_ok:
                a.reasons.append(f"no {cfg.entry_mode.replace('_', ' ')} on this bar")

        # --- Momentum / confirmation (0-30)
        mom_pts = 0.0
        bullish = a.close > bar_open and a.close > prev_close
        rsi_ok = cfg.rsi_min <= a.rsi <= cfg.rsi_max
        if bullish:
            mom_pts += 12
        if rsi_ok:
            mom_pts += 10
        if not np.isnan(hist_now) and not np.isnan(hist_prev) and hist_now > hist_prev:
            mom_pts += 8
        macd_rise = bool(
            not np.isnan(hist_now) and not np.isnan(hist_prev) and hist_now > hist_prev
        )
        bb_low = bool(not np.isnan(f.bb_mid[i]) and a.close <= f.bb_mid[i])
        if cfg.weak_indicators:  # candle confirms; RSI/MACD/Bollinger only add a little
            mom_pts = (22.0 if bullish else 0.0) + 8.0 * (rsi_ok + macd_rise + bb_low) / 3
            a.confirm_ok = bool(bullish) or cfg.entry_mode != "fib"
        else:
            a.confirm_ok = bool(bullish and rsi_ok) or cfg.entry_mode != "fib"
        if not a.confirm_ok:
            a.reasons.append("no bullish confirmation (candle/RSI)")

        a.technical_score = trend_pts + fib_pts + mom_pts
        # Fundamentals weigh MORE than the chart (default 60% x 40%).
        if cfg.use_fundamentals and fundamental_score is not None:
            w = cfg.fundamental_weight
            a.score = w * fundamental_score + (1 - w) * a.technical_score
            if fundamental_score < cfg.min_fundamental_score:
                a.reasons.append(
                    f"fundamental score {fundamental_score:.0f} below {cfg.min_fundamental_score:.0f}"
                )
        else:
            a.score = a.technical_score
            if cfg.use_fundamentals and cfg.require_fundamentals:
                a.reasons.append("no fundamental data (required)")

        if cfg.entry_mode != "fib" and a.atr and a.atr > 0:
            a.entry = a.close
            a.stop = a.close - cfg.cross_stop_atr * a.atr
            a.target = a.close * 100  # no fixed target: the opposite cross or the trail exits
            a.reward_risk = 99.0
        elif a.fib is not None and a.atr and a.atr > 0:
            a.entry = a.close
            a.stop = a.fib.retracements[0.786] - cfg.stop_atr_buffer * a.atr
            a.target = a.fib.extensions.get(cfg.target_extension) or a.fib.extensions[1.272]
            risk = a.entry - a.stop
            if risk > 0:
                a.reward_risk = (a.target - a.entry) / risk
            else:
                a.reasons.append("invalid stop above entry")

        # --- Confluences (decision criterion and size scaling, see risk.py)
        macd_up = bool(not np.isnan(hist_now) and not np.isnan(hist_prev) and hist_now > hist_prev)
        top = f.cloud_top[i]
        above_cloud = bool(not np.isnan(top) and a.close > top and f.tenkan[i] >= f.kijun[i])
        checks = {
            "trend": a.trend_ok,
            "sma200_rising": bool(f.ss[i] > f.ss[i - 20]),
            "fibonacci_bounce": a.fib_ok,
            "ichimoku": above_cloud,
        }
        if cfg.weak_indicators:
            checks.update(candle=bool(bullish), rsi_ok=bool(rsi_ok), macd_weak=macd_up,
                          bollinger_low=bb_low)  # fmt: skip
            a.max_confluences = MAX_WEAK_CONFLUENCES
        else:
            checks.update(candle_rsi=a.confirm_ok, macd_rising=macd_up)
        if cfg.ema_confluence:
            checks["ema_trend"] = bool(f.ema_up[i])
            a.max_confluences += 1
        a.fundamentals_counted = bool(cfg.use_fundamentals)
        if cfg.use_fundamentals and fundamental_score is not None:
            checks["fundamentals_positive"] = fundamental_score >= cfg.min_fundamental_score
            checks["fundamentals_strong"] = fundamental_score >= max(
                STRONG_FUNDAMENTAL, cfg.min_fundamental_score
            )
        a.confluence_list = [k for k in CONFLUENCE_WEIGHTS if checks.get(k)]
        a.confluences = sum(CONFLUENCE_WEIGHTS[k] for k in a.confluence_list)
        conf_ok = (not a.fundamentals_counted) or a.confluences >= cfg.min_confluences
        if not conf_ok:
            a.reasons.append(f"{a.confluences} confluences below the minimum {cfg.min_confluences}")

        min_rr = cfg.min_reward_risk
        ichi_ok = True
        if asset_class(symbol) == FOREX:
            min_rr = max(min_rr, cfg.forex_min_reward_risk)
            if cfg.forex_ichimoku_filter:
                ichi_ok = above_cloud
                if not ichi_ok:
                    a.reasons.append("Ichimoku: price not above the cloud / Tenkan below Kijun")
        if not cfg.use_fundamentals:
            fund_ok = True
        elif fundamental_score is None:
            fund_ok = not cfg.require_fundamentals
        else:
            fund_ok = fundamental_score >= cfg.min_fundamental_score
        rr_ok = a.reward_risk is not None and a.reward_risk >= min_rr
        if a.reward_risk is not None and not rr_ok:
            a.reasons.append(f"reward/risk {a.reward_risk:.2f} below {min_rr}")
        if a.score < cfg.min_score:
            a.reasons.append(f"score {a.score:.0f} below {cfg.min_score:.0f}")
        a.is_signal = bool(
            a.trend_ok
            and ichi_ok
            and a.fib_ok
            and a.confirm_ok
            and rr_ok
            and fund_ok
            and conf_ok
            and a.score >= cfg.min_score
        )
        if a.is_signal:
            a.reasons = [
                f"BUY: {a.confluences}/{a.max_confluences} confluences "
                "(trend + Fibonacci pullback + confirmation)"
            ]
        return a
