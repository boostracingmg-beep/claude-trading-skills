from datetime import datetime, timezone

from autotrader.brokers.paper import PaperBroker
from autotrader.config import AppConfig, RiskConfig
from autotrader.momentum_live import MomentumEngine
from synthetic import make_ohlcv

DATA = {
    "UP1": make_ohlcv(n=900, seed=1, drift=0.0015),
    "UP2": make_ohlcv(n=900, seed=4, drift=0.0012),
    "DOWN": make_ohlcv(n=900, seed=2, drift=-0.0015),
}


class FakeProvider:
    def __init__(self, data):
        self.data = data

    def history(self, sym, fresh_after=None):
        return self.data[sym]


def _engine(tmp_path, **kw):
    cfg = AppConfig(universe=list(DATA), risk=RiskConfig(kill_switch_file="state/KILL"), **kw)
    return MomentumEngine(cfg, tmp_path, FakeProvider(DATA))


def _now(df, offset):
    d = df.index[offset]
    return datetime(d.year, d.month, d.day, 22, 0, tzinfo=timezone.utc)


def test_rebalances_once_per_month_and_respects_caps(tmp_path):
    eng = _engine(tmp_path)
    now = _now(DATA["UP1"], 800)
    rep = eng.run_once(now=now)
    assert rep is not None and rep.weights
    assert "DOWN" not in rep.weights
    assert all(0 < w <= 0.25 for w in rep.weights.values())
    st = eng.status()
    assert st["positions"] and all(p["weight"] <= 0.26 for p in st["positions"])
    assert st["last_month"]
    # same month again -> no new rebalance
    assert eng.run_once(now=now) is None
    # forced -> rebalances again
    assert eng.run_once(now=now, force=True) is not None


def test_kill_switch_flattens_momentum_account(tmp_path):
    eng = _engine(tmp_path)
    now = _now(DATA["UP1"], 800)
    eng.run_once(now=now)
    assert eng.broker.get_positions()
    eng.guard.engage_kill_switch("test")
    rep = eng.run_once(now=now)
    assert rep.halted == "kill switch"
    assert not eng.broker.get_positions()


def test_paper_reduce_sells_part(tmp_path):
    b = PaperBroker(starting_cash=10_000, state_path=tmp_path / "b.json")
    b.buy("X", 10, 100.0)
    res = b.reduce("X", 4, 110.0, "trim")
    assert res.ok and b.get_positions()[0].qty == 6
    assert b.reduce("X", 6, 110.0).ok and not b.get_positions()
    assert not b.reduce("X", 1, 110.0).ok
