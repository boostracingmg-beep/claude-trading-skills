from datetime import date

import pandas as pd
from autotrader.backtest import Backtester
from autotrader.brokers.paper import PaperBroker
from autotrader.config import AppConfig, RiskConfig, StrategyConfig
from autotrader.engine import TradingEngine
from autotrader.journal import Journal
from autotrader.report import backtest_html, collect_status, dashboard_html
from autotrader.risk import RiskGuard
from synthetic import make_ohlcv


def _cfg(tmp_path=None):
    return AppConfig(
        universe=["A", "B", "C"],
        strategy=StrategyConfig(
            min_score=50, min_reward_risk=1.0, rsi_min=25, rsi_max=80, use_fundamentals=False
        ),
        risk=RiskConfig(
            kill_switch_file=str((tmp_path or "") and tmp_path / "KILL") or "state/KILL"
        ),
    )


def _data(n=1500):
    return {s: make_ohlcv(n=n, seed=i + 3, drift=0.0007) for i, s in enumerate(["A", "B", "C"])}


def test_backtest_runs_and_reports():
    res = Backtester(_cfg()).run(_data(), benchmark=make_ohlcv(1500, seed=99))
    assert res.metrics["trades"] > 0
    assert "benchmark_cagr_pct" in res.metrics
    assert res.equity.index.is_monotonic_increasing
    html = backtest_html(res, ["A", "B", "C"], "x")
    assert "<svg" in html and "Backtest" in html


def test_backtest_has_no_lookahead():
    data = _data()
    base = Backtester(_cfg()).run(data)
    cut = data["A"].index[1000]
    changed = {s: df.copy() for s, df in data.items()}
    for df in changed.values():
        df.loc[df.index > cut, ["open", "high", "low", "close"]] *= 3  # wild future
    alt = Backtester(_cfg()).run(changed)
    before = [t.to_dict() for t in base.trades if pd.Timestamp(t.exit_date) <= cut]
    after = [t.to_dict() for t in alt.trades if pd.Timestamp(t.exit_date) <= cut]
    assert before == after
    assert base.equity[:cut].equals(alt.equity[:cut])


class DictProvider:
    def __init__(self, data):
        self.data = data

    def history(self, symbol, start=None, end=None):
        df = self.data[symbol]
        return df[df.index <= pd.Timestamp(end)] if end else df


def test_engine_cycle_paper_and_kill_switch(tmp_path):
    cfg = _cfg(tmp_path)
    data = _data(1200)
    broker = PaperBroker(100_000, state_path=tmp_path / "paper.json")
    journal = Journal(tmp_path / "j.sqlite")
    guard = RiskGuard(cfg.risk, tmp_path / "risk.json", base_dir=tmp_path)
    eng = TradingEngine(
        cfg, broker, DictProvider(data), journal, guard, fundamentals_fn=lambda s, d=None: None
    )
    days = data["A"].index[700:900]
    entries = 0
    for d in days:
        rep = eng.run_once(d.date())
        entries += len(rep.entries)
        for e in rep.entries:
            assert e["qty"] * e["entry"] <= cfg.risk.max_order_notional * 1.01
        assert len(broker.get_positions()) <= cfg.risk.max_open_positions
    assert entries > 0
    assert set(journal.load_positions()) == {p.symbol for p in broker.get_positions()}

    guard.engage_kill_switch("test")
    rep = eng.run_once(days[-1].date())
    assert rep.halted == "kill switch engaged"
    assert broker.get_positions() == []
    assert journal.load_positions() == {}

    status = collect_status(journal, guard, broker, "SIMULAÇÃO")
    page = dashboard_html(status)
    assert "Botão de emergência" in page and "Operações encerradas" in page
    assert date.fromisoformat(rep.as_of)
