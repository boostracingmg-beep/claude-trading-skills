from autotrader.compare import CLASSIC, classic_signals, compare, compare_html, run_classic
from autotrader.config import AppConfig, StrategyConfig
from synthetic import make_ohlcv


def test_classic_signals_and_costs():
    df = make_ohlcv(n=900, seed=4)
    for name in CLASSIC:
        entry, exit_, lb = classic_signals(name, df)
        assert entry.dtype == bool and len(entry) == len(df) and lb > 0
        run = run_classic(name, df)
        assert run.equity.iloc[-1] > 0
    # a flat price: every round trip loses exactly the costs
    flat = df.copy()
    flat[["open", "high", "low", "close"]] = 100.0
    flat.iloc[300, flat.columns.get_loc("close")] = 80.0  # one dip to trigger reversion
    run = run_classic("mean_reversion", flat)
    assert all(r < 0.01 for r in run.trade_returns)


def test_compare_ranks_everything():
    data = {"AAA": make_ohlcv(n=1200, seed=1), "BBB": make_ohlcv(n=1200, seed=2)}
    cfg = AppConfig(universe=["AAA", "BBB"], strategy=StrategyConfig(use_fundamentals=False))
    out = compare(data, cfg)
    keys = {r["strategy"] for r in out["ranking"]}
    assert {"app_safe", "app_allin", "buy_hold", *CLASSIC} <= keys
    assert [r["rank"] for r in out["ranking"]] == list(range(1, len(keys) + 1))
    html = compare_html(out, "teste")
    assert "Ranking geral" in html and "AAA" in html
