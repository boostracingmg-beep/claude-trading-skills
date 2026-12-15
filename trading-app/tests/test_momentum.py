import pandas as pd
from autotrader import momentum as M
from synthetic import make_ohlcv


def test_momentum_portfolio_runs_and_respects_caps():
    data = {
        "UP": make_ohlcv(n=900, seed=1, drift=0.0015),
        "DOWN": make_ohlcv(n=900, seed=2, drift=-0.0015),
    }
    fund = {s: pd.Series(60.0, index=[df.index[0]]) for s, df in data.items()}
    r = M.run(data, fund)
    assert r.equity.iloc[-1] > 0 and r.weights
    for w in r.weights.values():
        assert "DOWN" not in w  # negative momentum is never held
        assert all(0 < v <= 0.25 for v in w.values()) and sum(w.values()) <= 1 + 1e-9
    # fundamentals below 50 block every position
    weak = {s: pd.Series(40.0, index=[df.index[0]]) for s, df in data.items()}
    assert all(not w for w in M.run(data, weak).weights.values())


def test_no_lookahead_in_signals():
    df = make_ohlcv(n=600, seed=3, drift=0.001)
    day = df.index[400]
    a = M.signals_at({"X": df["close"]}, day, {}, M.MomentumConfig(), use_fundamentals=False)
    b = M.signals_at({"X": df["close"].iloc[:401]}, day, {}, M.MomentumConfig(), False)
    assert a == b
