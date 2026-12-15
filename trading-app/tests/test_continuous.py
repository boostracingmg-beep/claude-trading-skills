"""Continuous cycle: market hours, closed bars only, live stop/target checks."""

from datetime import date, datetime, timezone

import pandas as pd
from autotrader.assets import CRYPTO, FOREX, STOCK
from autotrader.config import AppConfig, RiskConfig, StrategyConfig
from autotrader.markets import is_open, last_closed_bar
from autotrader.positions import ManagedPosition
from autotrader.server import App
from synthetic import make_ohlcv


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


def test_market_hours():
    mon_open = utc(2026, 12, 14, 15, 0)  # 10:00 New York
    assert is_open(STOCK, mon_open) and is_open(FOREX, mon_open) and is_open(CRYPTO, mon_open)
    assert not is_open(STOCK, utc(2026, 12, 14, 22, 0))  # after the close
    sat = utc(2026, 12, 19, 12, 0)
    assert not is_open(STOCK, sat) and not is_open(FOREX, sat) and is_open(CRYPTO, sat)
    assert is_open(FOREX, utc(2026, 12, 20, 22, 30))  # Sunday evening open
    assert not is_open(FOREX, utc(2026, 12, 18, 22, 30))  # Friday after 22:00 UTC


def test_last_closed_bar():
    assert last_closed_bar(STOCK, utc(2026, 12, 14, 15, 0)) == date(2026, 12, 11)  # Mon a.m.
    assert last_closed_bar(STOCK, utc(2026, 12, 14, 21, 30)) == date(2026, 12, 14)
    assert last_closed_bar(STOCK, utc(2026, 12, 19, 12, 0)) == date(2026, 12, 18)  # Saturday
    assert last_closed_bar(CRYPTO, utc(2026, 12, 14, 15, 0)) == date(2026, 12, 13)
    assert last_closed_bar(FOREX, utc(2026, 12, 14, 23, 30)) == date(2026, 12, 14)
    assert last_closed_bar(FOREX, utc(2026, 12, 14, 12, 0)) == date(2026, 12, 11)


def _app(tmp_path, symbols, **kw):
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    for i, s in enumerate(symbols):
        df = make_ohlcv(n=900, seed=i + 7)
        # shift the series so its last bar is "today"
        df.index = pd.date_range(end=pd.Timestamp(date.today()), periods=len(df), freq="D")
        df.rename_axis("date").to_csv(data_dir / f"{s}.csv")
    cfg = AppConfig(
        universe=symbols,
        data_dir="data",
        benchmark="",
        strategy=StrategyConfig(use_fundamentals=False),
        risk=RiskConfig(kill_switch_file="state/KILL"),
        **kw,
    )
    return App(cfg, tmp_path, "csv")


def test_live_cycle_ignores_the_forming_bar(tmp_path):
    app = _app(tmp_path, ["BTC-USD"])
    app.engine.run_once()
    processed = app.engine._load_processed()
    assert processed["BTC-USD"] < date.today().isoformat()  # today's crypto bar is not closed


def test_monitor_closes_on_live_stop(tmp_path):
    app = _app(tmp_path, ["BTC-USD"])
    eng = app.engine
    px = eng.provider.quote("BTC-USD")["price"]
    res = eng.broker.buy("BTC-USD", 0.01, px)
    assert res.ok
    eng.journal.save_position(
        ManagedPosition("BTC-USD", 0.01, px, "2026-01-01", px * 1.01, px * 1.2, px * 0.9, px)
    )
    exits = eng.monitor_exits()
    assert exits and exits[0]["reason"] == "stop_live" and exits[0]["ok"]
    assert "BTC-USD" not in eng.journal.load_positions()
    assert eng.journal.rows("trades", 5)[0]["reason"] == "stop_live"


def test_continuous_tick_interval_and_status(tmp_path):
    app = _app(tmp_path, ["BTC-USD"], monitor_interval_min=5)
    assert app.continuous_tick()
    assert app.tick_info["cycle"]  # first tick: a new closed bar -> full cycle
    assert not app.continuous_tick()  # within 5 minutes: skipped
    assert app.continuous_tick(force=True)
    assert not app.tick_info["cycle"]  # same closed bar: only the live stop/target check
    assert "Ciclo contínuo ligado" in app.schedule_text()
