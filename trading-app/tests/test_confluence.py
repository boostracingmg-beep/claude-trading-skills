"""Confluence count decides the trade and scales the position size within hard caps."""

import pytest
from autotrader.config import AppConfig, ConfigError, RiskConfig, StrategyConfig
from autotrader.risk import confluence_multiplier, size_position
from autotrader.strategy import ConfluenceStrategy
from test_strategy import _pullback_series

LOOSE = dict(rsi_min=20, rsi_max=80, min_reward_risk=1.0, min_score=50)


def _analyze(fscore, **kw):
    cfg = StrategyConfig(**{**LOOSE, **kw})
    return ConfluenceStrategy(cfg).analyze("TEST", _pullback_series(), fundamental_score=fscore)


def test_confluences_listed_and_fundamentals_count_double():
    weak = _analyze(55, weak_indicators=False)
    strong = _analyze(75, weak_indicators=False)
    assert weak.is_signal and strong.is_signal
    # positive fundamentals = 2 confluences, strong fundamentals = +1 more
    assert "fundamentals_positive" in weak.confluence_list
    assert "fundamentals_strong" not in weak.confluence_list
    assert strong.confluences == weak.confluences + 1
    assert weak.confluences == len(weak.confluence_list) + 1  # positive fundamentals count 2
    assert weak.max_confluences == 9
    d = strong.to_dict()
    assert d["confluences"] == strong.confluences and d["max_confluences"] == 9


def test_min_confluences_blocks_trade():
    a = _analyze(55, min_confluences=9)
    assert not a.is_signal
    assert any("confluences" in r for r in a.reasons)


def test_multiplier_table_and_floor():
    r = RiskConfig()
    assert confluence_multiplier(r, 4) == 0.0
    assert confluence_multiplier(r, 5) == 0.5
    assert confluence_multiplier(r, 7) == 1.0
    assert confluence_multiplier(r, 9) == 1.5
    assert confluence_multiplier(r, 12) == 1.5  # above the table: highest row


def test_sizing_scales_but_respects_hard_ceiling():
    r = RiskConfig(max_position_pct=100, max_order_notional=1e9)
    base = size_position(100_000, 100, 90, r)
    more = size_position(100_000, 100, 90, r, risk_multiplier=1.5)
    less = size_position(100_000, 100, 90, r, risk_multiplier=0.5)
    assert (less, base, more) == (50, 100, 150)
    # ceiling: 1% x 3 would be 3%, but max_risk_per_trade_pct caps it at 2%
    capped = size_position(100_000, 100, 90, r, risk_multiplier=3.0)
    assert capped == 200
    # position and notional caps still win over the multiplier
    tight = RiskConfig(max_position_pct=15)
    assert size_position(100_000, 100, 90, tight, risk_multiplier=1.5) * 100 <= 5_000


def test_config_validates_table():
    cfg = AppConfig()
    cfg.risk.confluence_risk_multipliers = {5: 0.5, 9: 2.5}
    with pytest.raises(ConfigError):
        cfg.validate()
    cfg = AppConfig()
    cfg.risk.max_risk_per_trade_pct = 0.5  # below the base risk
    with pytest.raises(ConfigError):
        cfg.validate()


def test_no_fundamentals_mode_uses_base_risk():
    a = _analyze(None, use_fundamentals=False)
    assert a.is_signal
    assert confluence_multiplier(RiskConfig(), a.confluences, a.fundamentals_counted) == 1.0


def test_cross_entry_mode_and_exit():
    import numpy as np
    from autotrader.backtest import Backtester
    from autotrader.strategy import FeatureCache
    from synthetic import make_ohlcv

    df = make_ohlcv(n=900, seed=11, drift=0.001)
    cfg = AppConfig(
        universe=["AAA"], strategy=StrategyConfig(use_fundamentals=False, entry_mode="sma_cross")
    )
    f = FeatureCache(df, cfg.strategy)
    assert f.cross_up.any() and f.cross_down.any()
    assert not (f.cross_up & f.cross_down).any()
    strategy = ConfluenceStrategy(cfg.strategy)
    i = int(np.flatnonzero(f.candidate)[0])
    a = strategy.analyze("AAA", df, None, f, i)
    assert a.fib_ok and a.stop < a.entry < a.target
    res = Backtester(cfg).run({"AAA": df})
    assert any(t.reason == "cross_exit" for t in res.trades)


def test_ema_confluence_adds_a_point():
    a = _analyze(55, ema_confluence=True, weak_indicators=False)
    b = _analyze(55, weak_indicators=False)
    assert a.max_confluences == 10 and a.confluences >= b.confluences


def test_weak_indicators_are_optional_confluences():
    from autotrader.config import StrategyConfig
    from autotrader.strategy import FeatureCache
    from synthetic import make_ohlcv

    a = _analyze(75, weak_indicators=True)
    assert a.max_confluences == 9.5
    assert "candle_rsi" not in a.confluence_list and "macd_rising" not in a.confluence_list
    assert not any("candle/RSI" in r for r in a.reasons) or "candle" not in a.confluence_list
    df = make_ohlcv(n=700, seed=11, drift=0.001)
    fn = FeatureCache(df, StrategyConfig())
    fw = FeatureCache(df, StrategyConfig(weak_indicators=True))
    assert fw.candidate.sum() >= fn.candidate.sum()  # RSI no longer filters candidates
