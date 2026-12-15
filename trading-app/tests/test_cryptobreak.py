from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
from autotrader import cryptobreak as CB
from autotrader.config import AppConfig, CryptoBreakoutConfig, RiskConfig


def _series(n, drift, seed=0, start="2024-01-01"):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(drift, 0.01, n)))
    idx = pd.date_range(start, periods=n, freq="D")
    o = np.r_[c[0], c[:-1]]
    return pd.DataFrame(
        {"open": o, "high": np.maximum(o, c) * 1.002, "low": np.minimum(o, c) * 0.998,
         "close": c, "volume": 1.0}, index=idx,
    )  # fmt: skip


class Prov:
    def __init__(self, data):
        self.data = data
        self.upto = None

    def history(self, sym, fresh_after=None):
        df = self.data[sym]
        return df if self.upto is None else df[df.index <= self.upto]


def _now(ts):
    return datetime(ts.year, ts.month, ts.day, 12, 0, tzinfo=timezone.utc) + timedelta(days=1)


def test_signals_long_in_uptrend_short_in_downtrend_no_lookahead():
    cfg = CryptoBreakoutConfig()
    up, down = _series(300, 0.004), _series(300, -0.004, seed=1)
    assert (CB.signals(up, cfg) > 0).sum() > 0 and (CB.signals(up, cfg) < 0).sum() == 0
    assert (CB.signals(down, cfg) < 0).sum() > 0 and (CB.signals(down, cfg) > 0).sum() == 0
    a = CB.signals(up, cfg).iloc[:200]
    b = CB.signals(up.iloc[:200], cfg)
    assert (a == b).all()
    no_short = CryptoBreakoutConfig(shorts=False)
    assert (CB.signals(down, no_short) < 0).sum() == 0


def test_size_respects_risk_and_position_cap():
    cfg = CryptoBreakoutConfig()
    q = CB.size(10_000, 100.0, 90.0, cfg)  # 1% risk -> 10 units = 1000 notional
    assert abs(q - 10) < 1e-6
    q = CB.size(10_000, 100.0, 99.9, cfg)  # tiny stop: capped at the whole slice
    assert q * 100 <= 10_000 + 1e-6
    q = CB.size(10_000, 100.0, 99.9, CryptoBreakoutConfig(max_position_frac=0.34))
    assert q * 100 <= 3_400 + 1e-6


def test_engine_opens_short_and_long_and_kill_switch_flattens(tmp_path):
    data = {"BTC-USD": _series(300, 0.004), "ETH-USD": _series(300, -0.004, seed=1)}
    cfg = AppConfig(
        universe=["AAPL"],
        risk=RiskConfig(kill_switch_file="state/KILL"),
        crypto_breakout=CryptoBreakoutConfig(symbols=["BTC-USD", "ETH-USD"]),
    )
    prov = Prov(data)
    eng = CB.CryptoBreakoutEngine(cfg, tmp_path, prov)
    sides = set()
    for day in data["BTC-USD"].index[100:200]:
        prov.upto = day + pd.Timedelta(days=1)
        eng.run_once(now=_now(day))
        sides |= {p["side"] for p in eng.status()["positions"]}
    assert sides == {"long", "short"}
    st = eng.status()
    assert all(p["qty"] * p["entry"] <= st["equity"] + 1 for p in st["positions"])
    eng.guard.engage_kill_switch("test")
    rep = eng.run_once(now=_now(data["BTC-USD"].index[200]))
    assert rep.halted and not eng.broker.get_positions()


def test_removed_coin_is_closed(tmp_path):
    data = {"BTC-USD": _series(300, 0.004), "ETH-USD": _series(300, -0.004, seed=1)}
    risk = RiskConfig(kill_switch_file="state/KILL")
    two = AppConfig(risk=risk, crypto_breakout=CryptoBreakoutConfig(symbols=["BTC-USD", "ETH-USD"]))
    prov = Prov(data)
    eng = CB.CryptoBreakoutEngine(two, tmp_path, prov)
    for day in data["BTC-USD"].index[100:200]:
        prov.upto = day + pd.Timedelta(days=1)
        eng.run_once(now=_now(day))
        if any(p["symbol"] == "ETH-USD" for p in eng.status()["positions"]):
            break
    assert any(p["symbol"] == "ETH-USD" for p in eng.status()["positions"])
    one = AppConfig(risk=risk, crypto_breakout=CryptoBreakoutConfig(symbols=["BTC-USD"]))
    eng2 = CB.CryptoBreakoutEngine(one, tmp_path, prov)
    eng2.run_once(now=_now(day))
    assert not any(p["symbol"] == "ETH-USD" for p in eng2.status()["positions"])
