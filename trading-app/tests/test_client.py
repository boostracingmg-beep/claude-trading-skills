"""Client install: offline licence keys, first-use terms, settings page."""

import json
from datetime import date

import autotrader.license as lic
import autotrader.settings as S
import pytest
from autotrader.config import LIVE_ACK_ENV, AppConfig, RiskConfig
from autotrader.server import App


@pytest.fixture
def keys(tmp_path, monkeypatch):
    priv, pub = lic.keygen(tmp_path / "seller")
    pubfile = tmp_path / "pub.txt"
    pubfile.write_text(pub)
    monkeypatch.setattr(lic, "PUBKEY_FILE", pubfile)
    return priv, pub


def test_licence_issue_verify_expire_and_tamper(keys):
    priv, pub = keys
    text = lic.issue(priv, "Cliente Teste", days=30, start=date(2026, 12, 1))
    ok = lic.verify(text, pub, today=date(2026, 12, 15))
    assert ok.ok and ok.client == "Cliente Teste" and ok.expires == "2026-12-31"
    assert ok.days_left == 16
    late = lic.verify(text, pub, today=date(2027, 1, 2))
    assert not late.ok and "venceu" in late.reason
    tag, body, sig = text.split(".")
    forged = json.loads(lic._b64d(body))
    forged["exp"] = "2099-01-01"
    fake = ".".join([tag, lic._b64e(json.dumps(forged).encode()), sig])
    assert not lic.verify(fake, pub).ok
    other_priv, _ = lic.keygen(priv.parent / "other")
    assert not lic.verify(lic.issue(other_priv, "x"), pub).ok
    assert not lic.verify("lixo", pub).ok and not lic.verify("", pub).ok


def test_no_pubkey_means_licence_not_required(tmp_path, monkeypatch):
    monkeypatch.setattr(lic, "PUBKEY_FILE", tmp_path / "missing.txt")
    st = lic.current(tmp_path)
    assert st.ok and not st.enabled


def test_keygen_refuses_to_overwrite(tmp_path):
    lic.keygen(tmp_path)
    with pytest.raises(FileExistsError):
        lic.keygen(tmp_path)


def _app(tmp_path):
    cfg = AppConfig(universe=["AAA"], risk=RiskConfig(kill_switch_file="state/KILL"))
    return App(cfg, tmp_path, "csv")


def test_expired_licence_blocks_new_trades_then_renewal_releases(tmp_path, keys):
    priv, _ = keys
    app = _app(tmp_path)
    app.enforce_license()
    g = app.engine.guard
    assert g.state.breaker_tripped and g.state.breaker_reason.startswith("licença")
    assert "Ativar licença" in app.page()
    st = app.activate_license(lic.issue(priv, "Cliente", days=31))
    assert st.ok and not g.state.breaker_tripped
    assert all(not x.state.breaker_tripped for x in app._guards())


def test_licence_does_not_release_a_loss_breaker(tmp_path, keys):
    priv, _ = keys
    app = _app(tmp_path)
    app.engine.guard._trip("daily loss limit")
    app.activate_license(lic.issue(priv, "Cliente"))
    assert app.engine.guard.state.breaker_reason == "daily loss limit"


@pytest.mark.real_terms
def test_terms_page_first_then_dashboard(tmp_path):
    app = _app(tmp_path)
    assert "Termos de uso" in app.page() and "Aceitar e continuar" in app.page()
    S.accept_terms(tmp_path, app.cfg)
    assert "Analisar mercado agora" in app.page()


def test_settings_apply_and_live_needs_phrase(tmp_path, monkeypatch):
    for k in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY", LIVE_ACK_ENV):
        monkeypatch.delenv(k, raising=False)
    cfg = AppConfig(universe=["AAA"])
    S.save(tmp_path, cfg, {"broker": "alpaca_paper", "total_capital": 9000})
    notes = S.apply(cfg, tmp_path)
    assert cfg.broker.name == "paper" and notes  # no keys -> stays simulated
    assert abs(cfg.allocation.total_capital - 9000) < 1e-9
    assert abs(cfg.broker.paper_starting_cash - 3000) < 1
    fake = {"ALPACA_API_KEY": "PKTEST1234", "ALPACA_SECRET_KEY": "s3c"}  # pragma: allowlist secret
    S.write_secrets(tmp_path, cfg, fake)
    S.save(tmp_path, cfg, {"broker": "alpaca_live"})
    cfg2 = AppConfig(universe=["AAA"])
    S.apply(cfg2, tmp_path)
    assert cfg2.broker.mode == "paper"  # live not confirmed
    S.save(tmp_path, cfg, {"broker": "alpaca_live", "live_confirmed": S.LIVE_PHRASE})
    cfg3 = AppConfig(universe=["AAA"])
    S.apply(cfg3, tmp_path)
    assert cfg3.broker.mode == "live" and cfg3.broker.live_enabled
    assert S.mask("PKTEST1234").endswith("1234")


def test_settings_form_rejects_live_without_phrase(tmp_path, monkeypatch):
    for k in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY"):
        monkeypatch.delenv(k, raising=False)
    app = _app(tmp_path)
    msg, ok = app.save_settings({"broker": "alpaca_live", "key": "K", "secret": "S"})
    assert not ok and S.LIVE_PHRASE in msg
    assert S.load(tmp_path, app.cfg).get("broker") is None
    msg, ok = app.save_settings({"broker": "sim", "capital": "12.000"})
    assert ok and S.load(tmp_path, app.cfg)["total_capital"] == 12000


def test_failed_connection_writes_nothing(tmp_path, monkeypatch):
    for k in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY"):
        monkeypatch.delenv(k, raising=False)
    import autotrader.brokers.alpaca as A

    def boom(self):
        raise A.AlpacaError("HTTP 401")

    monkeypatch.setattr(A.AlpacaBroker, "get_account", boom)
    app = _app(tmp_path)
    msg, ok = app.save_settings({"broker": "alpaca_paper", "key": "K", "secret": "S"})
    assert not ok and "401" in msg
    assert not S.secrets_path(tmp_path, app.cfg).exists()
    import os

    assert "ALPACA_API_KEY" not in os.environ
