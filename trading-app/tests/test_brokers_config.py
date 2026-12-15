import pytest
from autotrader.brokers.alpaca import PAPER_URL, AlpacaBroker, AlpacaError
from autotrader.brokers.paper import PaperBroker
from autotrader.config import AppConfig, BrokerConfig, ConfigError, assert_live_allowed, load_config


def test_paper_broker_roundtrip(tmp_path):
    b = PaperBroker(10_000, slippage_bps=0, state_path=tmp_path / "p.json")
    assert b.buy("A", 10, 100).ok
    assert not b.buy("B", 1000, 100).ok  # insufficient cash
    b.mark({"A": 110})
    assert b.get_account().equity == pytest.approx(10_100)
    b2 = PaperBroker(slippage_bps=0, state_path=tmp_path / "p.json")  # persisted
    assert b2.get_positions()[0].symbol == "A"
    r = b2.close_position("A", 110)
    assert r.ok and b2.get_account().cash == pytest.approx(10_100)


def test_live_requires_flag_and_env(monkeypatch):
    cfg = AppConfig(broker=BrokerConfig(name="alpaca", mode="live"))
    with pytest.raises(ConfigError):
        assert_live_allowed(cfg)
    cfg.broker.live_enabled = True
    monkeypatch.delenv("AUTOTRADER_ALLOW_LIVE", raising=False)
    with pytest.raises(ConfigError):
        assert_live_allowed(cfg)
    monkeypatch.setenv("AUTOTRADER_ALLOW_LIVE", "yes-i-accept-the-risk")
    assert_live_allowed(cfg)


def test_config_rejects_unknown_keys(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("risk:\n  risk_per_trade: 1\n")
    with pytest.raises(ConfigError):
        load_config(p)
    p.write_text("risk:\n  risk_per_trade_pct: 50\n")
    with pytest.raises(ConfigError):
        load_config(p)


class FakeResp:
    def __init__(self, data, code=200):
        self._d, self.status_code = data, code
        self.content = b"x" if data is not None else b""
        self.text = str(data)

    def json(self):
        return self._d


class FakeSession:
    def __init__(self):
        self.headers, self.calls = {}, []

    def request(self, method, url, timeout=None, **kw):
        assert timeout
        self.calls.append((method, url, kw))
        if method == "POST":
            return FakeResp({"id": "o1", "status": "accepted"})
        if method == "GET" and url.endswith("/v2/orders"):
            return FakeResp([{"id": "leg1"}])
        if method == "DELETE" and "/v2/positions/" in url:
            return FakeResp({"id": "o2", "qty": "5", "status": "accepted"})
        return FakeResp(None)


def test_alpaca_paper_bracket_and_close(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "k")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "s")
    s = FakeSession()
    b = AlpacaBroker(session=s)
    assert b.base == PAPER_URL
    r = b.buy("AAPL", 5, 100.0, stop_loss=95.0, take_profit=110.0)
    assert r.ok
    body = s.calls[0][2]["json"]
    assert body["order_class"] == "bracket" and body["stop_loss"]["stop_price"] == "95.00"
    assert b.close_position("AAPL", 100.0).ok
    methods = [c[0] for c in s.calls[1:]]
    assert methods == ["GET", "DELETE", "DELETE"]  # list, cancel leg, close


def test_alpaca_requires_env(monkeypatch):
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    with pytest.raises(AlpacaError):
        AlpacaBroker(session=FakeSession())


def test_paper_broker_rebases_when_capital_changes(tmp_path):
    b = PaperBroker(100_000, slippage_bps=0, state_path=tmp_path / "p.json")
    b.buy("A", 10, 100)
    b2 = PaperBroker(10_000, slippage_bps=0, state_path=tmp_path / "p.json")
    assert b2.rebased and b2.get_positions()[0].qty == 10
    assert b2.get_account().equity == pytest.approx(10_000)
    b3 = PaperBroker(10_000, slippage_bps=0, state_path=tmp_path / "p.json")
    assert not b3.rebased


def test_allocation_splits_one_capital(tmp_path):
    from autotrader.config import load_config

    p = tmp_path / "c.yaml"
    p.write_text("allocation: {total_capital: 30000}\nbroker: {paper_starting_cash: 100000}\n")
    cfg = load_config(p)
    assert cfg.broker.paper_starting_cash == pytest.approx(10_000)
    assert cfg.momentum.capital == pytest.approx(10_000)
    assert cfg.crypto_breakout.capital == pytest.approx(10_000)
    assert cfg.crypto_breakout.symbols == ["BTC-USD"]
