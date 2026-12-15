import numpy as np
import pandas as pd
from autotrader import quant as Q
from autotrader.config import CryptoBreakoutConfig
from autotrader.cryptobreak import backtest as cb_backtest


def _curve(seed, drift, start="2015-01-01", n=2000):
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=n, freq="D")
    return pd.Series(10_000 * np.exp(np.cumsum(rng.normal(drift, 0.01, n))), index=idx)


def test_metrics_combination_and_report():
    curves = {
        "A": _curve(1, 0.0005),
        "B": _curve(2, 0.0003),
        "C": _curve(3, -0.0001, start="2016-01-01"),
    }
    res = Q.analyze(curves, {"A": 1, "B": 1, "C": 1})
    m = res["metrics"]["A"]
    assert m["sharpe"] > 0 and m["max_dd"] < 0 and m["cvar95"] >= m["var95"] > 0
    assert abs(sum(res["risk_contrib"].values()) - 100) < 1e-6
    mc = res["mc"]["Carteira (1/3 cada)"]
    assert mc["ret_p5"] <= mc["ret_p50"] <= mc["ret_p95"] and 0 <= mc["prob_perda"] <= 100
    assert len(res["yearly"]) >= 5 and not res["rolling"].empty
    html = Q.report_html(res, "teste")
    assert "Monte Carlo" in html and "Walk-forward" in html and "Correlação" in html


def test_combined_portfolio_rebalances_monthly():
    idx = pd.date_range("2020-01-01", periods=400, freq="D")
    up = pd.Series(np.linspace(100, 200, 400), index=idx)
    flat = pd.Series(100.0, index=idx)
    combo = Q.combine(Q.to_daily({"u": up, "f": flat}), {"u": 1, "f": 1})
    assert combo.iloc[-1] > 10_000 and combo.iloc[-1] < 20_000


def test_crypto_backtest_runs_without_lookahead():
    rng = np.random.default_rng(0)
    idx = pd.date_range("2018-01-01", periods=800, freq="D")
    c = 100 * np.exp(np.cumsum(rng.normal(0.001, 0.03, 800)))
    o = np.r_[c[0], c[:-1]]
    df = pd.DataFrame(
        {"open": o, "high": np.maximum(o, c) * 1.01, "low": np.minimum(o, c) * 0.99, "close": c},
        index=idx,
    )
    eq = cb_backtest(df, CryptoBreakoutConfig())
    assert len(eq) == 800 and (eq > 0).all()
    eq_short = cb_backtest(df.iloc[:500], CryptoBreakoutConfig())
    assert np.allclose(eq.iloc[:499].to_numpy(), eq_short.iloc[:499].to_numpy())
