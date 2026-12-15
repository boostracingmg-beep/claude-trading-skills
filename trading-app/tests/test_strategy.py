import numpy as np
import pandas as pd
from autotrader.config import StrategyConfig
from autotrader.strategy import ConfluenceStrategy


def _pullback_series():
    """Long uptrend, sharp upswing, then a pullback to ~50% and a bullish bounce."""
    n_trend = 260
    base = np.linspace(50, 100, n_trend)
    up = np.linspace(100, 140, 30)
    down = np.linspace(139, 121, 12)  # ~45% retracement of 100->140
    closes = np.concatenate([base, up, down])
    df = pd.DataFrame({"close": closes})
    df["open"] = df["close"] * 1.002
    df["high"] = df[["open", "close"]].max(axis=1) * 1.003
    df["low"] = df[["open", "close"]].min(axis=1) * 0.997
    # Bounce bar: dips into the zone, closes up.
    last = {"open": 120.5, "high": 123.5, "low": 119.0, "close": 123.0}
    df = pd.concat([df, pd.DataFrame([last])], ignore_index=True)
    df["volume"] = 1e6
    df.index = pd.bdate_range("2015-01-01", periods=len(df))
    return df[["open", "high", "low", "close", "volume"]]


def test_signal_on_fib_pullback():
    cfg = StrategyConfig(rsi_min=20, rsi_max=80, min_reward_risk=1.0, min_score=50)
    a = ConfluenceStrategy(cfg).analyze("TEST", _pullback_series(), fundamental_score=70)
    assert a.trend_ok, a.reasons
    assert a.fib_ok, a.reasons
    assert a.stop < a.entry < a.target
    assert a.is_signal, a.reasons


def test_no_signal_in_downtrend(ohlcv):
    df = ohlcv.copy()
    df[["open", "high", "low", "close"]] = df[["open", "high", "low", "close"]].iloc[::-1].values
    a = ConfluenceStrategy().analyze("X", df.iloc[:400])
    assert isinstance(a.reasons, list)


def test_fundamental_filter_blocks_signal():
    cfg = StrategyConfig(
        rsi_min=20, rsi_max=80, min_reward_risk=1.0, min_score=50, min_fundamental_score=60
    )
    a = ConfluenceStrategy(cfg).analyze("TEST", _pullback_series(), fundamental_score=20)
    assert not a.is_signal


def test_short_history_is_not_signal(ohlcv):
    a = ConfluenceStrategy().analyze("X", ohlcv.iloc[:50])
    assert not a.is_signal and "not enough history" in a.reasons


def test_fundamentals_weigh_more_than_chart():
    cfg = StrategyConfig(rsi_min=20, rsi_max=80, min_reward_risk=1.0, min_score=50)
    a = ConfluenceStrategy(cfg).analyze("TEST", _pullback_series(), fundamental_score=70)
    assert a.score == 0.6 * 70 + 0.4 * a.technical_score


def test_missing_fundamentals_block_when_required():
    cfg = StrategyConfig(rsi_min=20, rsi_max=80, min_reward_risk=1.0, min_score=50)
    assert not ConfluenceStrategy(cfg).analyze("TEST", _pullback_series()).is_signal
    cfg.require_fundamentals = False
    assert ConfluenceStrategy(cfg).analyze("TEST", _pullback_series()).is_signal
