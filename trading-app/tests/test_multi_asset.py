from datetime import datetime
from types import SimpleNamespace

import pandas as pd
import pytest
from autotrader.assets import (
    CRYPTO,
    FOREX,
    STOCK,
    alpaca_symbol,
    asset_class,
    from_alpaca_symbol,
    oanda_instrument,
    validate_symbol,
)
from autotrader.brokers.mt5 import MT5Broker, filling_from_mask, floor_to_step
from autotrader.brokers.oanda import PRACTICE_URL, OandaBroker
from autotrader.brokers.paper import PaperBroker
from autotrader.brokers.router import RoutingBroker
from autotrader.config import AppConfig, ConfigError, RiskConfig, StrategyConfig
from autotrader.engine import TradingEngine
from autotrader.indicators import ichimoku
from autotrader.journal import Journal
from autotrader.risk import RiskGuard, size_position
from synthetic import make_ohlcv


def test_asset_classes_and_symbols():
    assert asset_class("AAPL") == STOCK
    assert asset_class("BTC-USD") == CRYPTO
    assert asset_class("EURUSD=X") == FOREX
    assert alpaca_symbol("BTC-USD") == "BTC/USD" and alpaca_symbol("AAPL") == "AAPL"
    assert from_alpaca_symbol("BTCUSD", "crypto") == "BTC-USD"
    assert oanda_instrument("EURUSD=X") == "EUR_USD"
    assert validate_symbol("EURUSD=X") is None
    assert validate_symbol("USDJPY=X")  # not USD-quoted
    with pytest.raises(ConfigError):
        AppConfig(universe=["USDJPY=X"]).validate()


def test_fractional_crypto_sizing():
    cfg = RiskConfig(risk_per_trade_pct=1, max_position_pct=15, max_order_notional=5000)
    qty = size_position(100_000, 60_000, 57_000, cfg, step=0.000001)
    assert 0 < qty < 1 and abs(qty * 60_000 - 5000) < 1
    assert size_position(100_000, 60_000, 57_000, cfg) == 0  # whole units impossible


def test_ichimoku_cloud_uses_only_past_data(ohlcv):
    full = ichimoku(ohlcv)
    cut = ichimoku(ohlcv.iloc[:300])
    pd.testing.assert_series_equal(full["cloud_top"].iloc[:300], cut["cloud_top"])


def test_router_sends_each_class_to_its_broker(tmp_path):
    stocks = PaperBroker(10_000, slippage_bps=0)
    fx = PaperBroker(5_000, slippage_bps=0)
    r = RoutingBroker({STOCK: stocks, CRYPTO: stocks, FOREX: fx})
    assert r.buy("EURUSD=X", 1000, 1.1).ok
    assert r.buy("BTC-USD", 0.01, 50_000).ok
    assert [p.symbol for p in fx.get_positions()] == ["EURUSD=X"]
    assert r.get_account().equity == pytest.approx(15_000)
    assert r.close_position("EURUSD=X", 1.2).ok and fx.get_positions() == []


class Resp:
    def __init__(self, data, code=200):
        self._d, self.status_code, self.content, self.text = data, code, b"x", str(data)

    def json(self):
        return self._d


class OandaSession:
    def __init__(self):
        self.headers, self.calls = {}, []

    def request(self, method, url, timeout=None, **kw):
        assert timeout and url.startswith(PRACTICE_URL)
        self.calls.append((method, url, kw))
        if url.endswith("/orders"):
            return Resp({"orderFillTransaction": {"id": "9", "price": "1.10010"}})
        if url.endswith("/close"):
            return Resp(
                {"longOrderFillTransaction": {"id": "10", "price": "1.1200", "units": "-1000"}}
            )
        return Resp({})


def test_oanda_practice_order_with_stops(monkeypatch):
    monkeypatch.setenv("OANDA_API_TOKEN", "t")
    monkeypatch.setenv("OANDA_ACCOUNT_ID", "001")
    s = OandaSession()
    b = OandaBroker(session=s)
    r = b.buy("EURUSD=X", 1000, 1.1, stop_loss=1.09, take_profit=1.13)
    assert r.ok and r.fill_price == pytest.approx(1.1001)
    order = s.calls[0][2]["json"]["order"]
    assert order["instrument"] == "EUR_USD" and order["stopLossOnFill"]["price"] == "1.09000"
    c = b.close_position("EURUSD=X", 1.12)
    assert c.ok and c.qty == 1000


class FakeMT5:
    TRADE_ACTION_DEAL, ORDER_TYPE_BUY, ORDER_TYPE_SELL = 1, 0, 1
    POSITION_TYPE_BUY, ORDER_TIME_GTC, ACCOUNT_TRADE_MODE_DEMO = 0, 0, 0

    def __init__(self, retcode=10009, real=False, result="obj"):
        self.retcode, self.real, self.result, self.sent = retcode, real, result, []

    def initialize(self, **kw):
        return True

    def last_error(self):
        return (0, "")

    def account_info(self):
        return SimpleNamespace(
            equity=10_000,
            balance=10_000,
            margin_free=9_000,
            trade_mode=2 if self.real else 0,
            currency="USD",
        )

    def symbol_info(self, sym):
        return SimpleNamespace(
            trade_contract_size=100_000,
            volume_step=0.01,
            volume_min=0.01,
            volume_max=50,
            filling_mode=2,
            point=0.00001,
            digits=5,
            trade_stops_level=10,
        )

    def symbol_select(self, sym, flag):
        return True

    def symbol_info_tick(self, sym):
        return SimpleNamespace(ask=1.10000, bid=1.09990)

    def order_send(self, req):
        self.sent.append(req)
        if self.result is None:
            return None
        return SimpleNamespace(
            retcode=self.retcode, volume=req["volume"], price=req["price"], order=7
        )

    def positions_get(self, **kw):
        return []


def test_mt5_helpers():
    assert floor_to_step(0.0469, 0.01) == 0.04
    assert filling_from_mask(1) == 0 and filling_from_mask(2) == 1 and filling_from_mask(4) is None


def test_mt5_buy_converts_units_to_lots_and_validates():
    m = FakeMT5()
    b = MT5Broker(mt5=m)
    r = b.buy("EURUSD=X", 4_600, 1.1, stop_loss=1.09, take_profit=1.13)
    assert r.ok and r.qty == pytest.approx(4_000)
    req = m.sent[0]
    assert req["volume"] == 0.04 and req["type_filling"] == 1 and req["magic"] > 0
    assert not b.buy("EURUSD=X", 500, 1.1).ok  # below 0.01 lot
    assert not b.buy("EURUSD=X", 4_600, 1.1, stop_loss=1.2, take_profit=1.3).ok  # SL above ask
    assert len(m.sent) == 1  # rejected locally, nothing sent


def test_mt5_ambiguous_result_is_not_resent():
    m = FakeMT5(result=None)
    r = MT5Broker(mt5=m).buy("EURUSD=X", 4_600, 1.1, 1.09, 1.13)
    assert not r.ok and r.status == "ambiguous" and len(m.sent) == 1
    m2 = FakeMT5(retcode=10027)
    r2 = MT5Broker(mt5=m2).buy("EURUSD=X", 4_600, 1.1, 1.09, 1.13)
    assert not r2.ok and "Algo" in r2.message


def test_mt5_refuses_real_account_in_paper_mode():
    with pytest.raises(Exception, match="REAL"):
        MT5Broker(mt5=FakeMT5(real=True))


class DictProvider:
    def __init__(self, data):
        self.data = data

    def history(self, symbol, start=None, end=None):
        df = self.data[symbol]
        return df[df.index <= pd.Timestamp(end)] if end else df


def test_engine_does_not_reprocess_same_bar(tmp_path):
    data = {"AAA": make_ohlcv(900, seed=4)}
    cfg = AppConfig(
        universe=["AAA"],
        strategy=StrategyConfig(use_fundamentals=False),
        risk=RiskConfig(kill_switch_file=str(tmp_path / "K")),
    )
    j = Journal(tmp_path / "j.sqlite")
    eng = TradingEngine(
        cfg,
        PaperBroker(),
        DictProvider(data),
        j,
        RiskGuard(cfg.risk, tmp_path / "r.json", base_dir=tmp_path),
    )
    day = data["AAA"].index[800]
    first = eng.run_once(day.date())
    again = eng.run_once(day.date())  # e.g. weekend re-run: no new bar
    assert len(first.analyses) == 1 and again.analyses == []


def test_scheduler_runs_weekends_only_with_crypto(tmp_path):
    from autotrader.server import App

    sat = datetime(2026, 12, 19, 20, 0)
    stocks = App(
        AppConfig(universe=["AAPL"], auto_run_time="19:00", risk=RiskConfig(kill_switch_file="K")),
        tmp_path / "a",
        "csv",
    )
    crypto = App(
        AppConfig(
            universe=["AAPL", "BTC-USD"],
            auto_run_time="19:00",
            risk=RiskConfig(kill_switch_file="K"),
        ),
        tmp_path / "b",
        "csv",
    )
    assert not stocks.auto_run_due(sat)
    assert crypto.auto_run_due(sat)
