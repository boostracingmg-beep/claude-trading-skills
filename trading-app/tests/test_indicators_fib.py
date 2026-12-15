import pandas as pd
from autotrader import indicators as ind
from autotrader.fibonacci import fib_levels, find_last_swing


def test_sma_and_rsi_bounds(ohlcv):
    s = ind.sma(ohlcv["close"], 20)
    assert s.iloc[:19].isna().all()
    assert abs(s.iloc[19] - ohlcv["close"].iloc[:20].mean()) < 1e-9
    r = ind.rsi(ohlcv["close"]).dropna()
    assert ((r >= 0) & (r <= 100)).all()


def test_rsi_all_gains_is_100():
    s = pd.Series(range(1, 40), dtype=float)
    assert ind.rsi(s).iloc[-1] == 100.0


def test_atr_positive(ohlcv):
    assert (ind.atr(ohlcv).dropna() > 0).all()


def test_fib_levels_upswing():
    idx = pd.bdate_range("2020-01-01", periods=10)
    df = pd.DataFrame(
        {
            "open": 1.0,
            "close": 1.0,
            "volume": 1.0,
            "low": [100, 101, 102, 103, 104, 105, 106, 107, 108, 109],
            "high": [101, 105, 110, 120, 130, 140, 150, 160, 170, 200],
        },
        index=idx,
    )
    swing = find_last_swing(df, lookback=10)
    assert swing.is_up and swing.low == 100 and swing.high == 200
    lv = fib_levels(swing)
    assert lv.retracements[0.5] == 150
    assert abs(lv.retracements[0.618] - 138.2) < 1e-9
    assert abs(lv.extensions[1.618] - 261.8) < 1e-9
    lo, hi = lv.zone()
    assert lo < hi
