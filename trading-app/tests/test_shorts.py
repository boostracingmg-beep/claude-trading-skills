"""Short trades: fundamentals + news only, mirrored stops, paper broker accounting."""

from datetime import date

import pandas as pd
import pytest
from autotrader.brokers.paper import PaperBroker
from autotrader.config import AppConfig, ConfigError, ExitConfig, RiskConfig, ShortConfig
from autotrader.livepnl import position_pnl
from autotrader.news import NewsScore, headline_score, score_headlines
from autotrader.positions import ManagedPosition, evaluate_bar, ratchet_stop
from autotrader.risk import size_position
from autotrader.shorts import evaluate_short, short_multiplier
from synthetic import make_ohlcv


def test_headline_sentiment():
    assert headline_score("Apple shares plunge after earnings miss and downgrade") == -1.0
    assert headline_score("Record profit, analysts upgrade") == 1.0
    assert headline_score("Company holds annual meeting") is None
    items = [
        {"title": t} for t in ["stock falls on probe", "losses widen", "weak outlook", "event"]
    ]
    ns = score_headlines(items, min_headlines=3)
    assert ns.score == 0.0 and ns.scored == 3 and ns.total == 4
    assert score_headlines(items[:2], min_headlines=3).score is None


def test_parse_new_yfinance_format():
    from autotrader.news import _parse_item

    it = _parse_item(
        {"content": {"title": "XOM slumps", "summary": "weak", "pubDate": "2026-12-14T10:00:00Z"}}
    )
    assert it["title"] == "XOM slumps" and it["time"].year == 2026


def test_short_needs_fundamentals_and_news():
    df = make_ohlcv(n=300, seed=3)
    cfg = ShortConfig()
    ok = evaluate_short("XOM", df, 30, 30, 5, cfg)
    assert ok.is_signal and ok.confluences == 3
    assert ok.stop > ok.entry > ok.target
    assert abs((ok.entry - ok.target) - 2 * (ok.stop - ok.entry)) < 1e-9
    strong = evaluate_short("XOM", df, 15, 20, 5, cfg)
    assert strong.confluences == 5 and short_multiplier(cfg, 5) == 1.0
    assert not evaluate_short("XOM", df, 30, 55, 5, cfg).is_signal  # news not negative
    assert not evaluate_short("XOM", df, 45, 20, 5, cfg).is_signal  # fundamentals not negative
    assert not evaluate_short("XOM", df, 30, None, 1, cfg).is_signal  # not enough news


def test_short_exits_mirror_longs():
    cfg = ExitConfig()
    pos = ManagedPosition("X", 10, 100.0, "2026-01-01", 105.0, 90.0, 105.0, 100.0, side="short")
    assert evaluate_bar(pos, 101, 106, 100, 104, cfg).reason == "stop_loss"
    assert evaluate_bar(pos, 99, 100, 89, 95, cfg).reason == "take_profit"
    assert evaluate_bar(pos, 106, 107, 105, 106, cfg).reason == "stop_gap"
    assert pos.pnl(90) == 100 and pos.r_multiple(90) == 2.0
    ratchet_stop(pos, 94.0, 1.0, cfg)  # 1.2R in profit: stop to break-even or better
    assert pos.stop <= 100.0 and pos.highest_close == 94.0


def test_short_sizing_and_paper_accounting():
    r = RiskConfig(max_position_pct=100, max_order_notional=1e9)
    assert size_position(100_000, 100, 110, r, side="short") == 100
    assert size_position(100_000, 100, 90, r, side="short") == 0  # stop must be above
    b = PaperBroker(10_000, slippage_bps=0)
    assert b.sell_short("XOM", 10, 100.0).ok
    b.mark({"XOM": 90.0})
    acct = b.get_account()
    assert acct.equity == pytest.approx(10_100.0)
    assert acct.buying_power == pytest.approx(10_000 + 1000 - 2 * 900)  # proceeds not spendable
    res = b.close_position("XOM", 90.0)
    assert res.side == "buy_to_cover" and b.get_account().equity == pytest.approx(10_100.0)


def test_live_pnl_short():
    p = {"symbol": "EURUSD=X", "qty": 10_000, "entry_price": 1.10, "stop": 1.11,
         "initial_stop": 1.11, "side": "short"}  # fmt: skip
    r = position_pnl(p, 1.09)
    assert r["side"] == "Vendido" and r["pnl"] == pytest.approx(100.0)
    assert r["points"] == pytest.approx(100.0) and r["r"] == pytest.approx(1.0)


def test_config_rejects_crypto_shorts():
    cfg = AppConfig()
    cfg.shorts.markets = ["crypto"]
    with pytest.raises(ConfigError):
        cfg.validate()


class FakeNews:
    def __init__(self, score):
        self.s = score

    def score(self, symbol, min_headlines=3):
        return NewsScore(self.s, 5, 5)


def test_engine_opens_short_on_negative_fundamentals_and_news(tmp_path):
    from autotrader.config import StrategyConfig
    from autotrader.server import App

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    df = make_ohlcv(n=600, seed=9)
    df.index = pd.date_range(end=pd.Timestamp(date.today()), periods=len(df), freq="B")
    df.rename_axis("date").to_csv(data_dir / "XOM.csv")
    cfg = AppConfig(
        universe=["XOM"],
        data_dir="data",
        strategy=StrategyConfig(use_fundamentals=True),
        risk=RiskConfig(kill_switch_file="state/KILL"),
    )
    app = App(cfg, tmp_path, "csv")
    eng = app.engine
    eng.fundamentals_fn = lambda s, d=None: 15.0  # very negative
    eng.news = FakeNews(20.0)  # very negative
    rep = eng.run_once(as_of=df.index[-1].date())
    shorts = [e for e in rep.entries if e.get("side") == "short"]
    assert shorts and shorts[0]["confluences"] == 5, (rep.entries, rep.skipped)
    pos = eng.journal.load_positions()["XOM"]
    assert pos.side == "short" and pos.stop > pos.entry_price > pos.target
    # neutral news -> no new short on the next symbol/day
    eng.news = FakeNews(60.0)
    assert "VENDIDO" in app.page()
