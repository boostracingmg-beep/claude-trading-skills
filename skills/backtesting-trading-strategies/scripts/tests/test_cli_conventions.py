"""Offline tests for the repo CLI conventions applied to this imported skill."""

import builtins
import sys
import types

import fetch_data
import pytest


def test_coingecko_request_has_bounded_timeout(monkeypatch):
    calls = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"prices": [[1704067200000, 100.0], [1704153600000, 101.0]]}

    def fake_get(url, params=None, timeout=None):
        calls["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setitem(sys.modules, "requests", types.SimpleNamespace(get=fake_get))
    df = fetch_data.fetch_coingecko("BTC-USD", 2)

    assert calls["timeout"] == fetch_data.REQUEST_TIMEOUT_SECONDS
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]


def test_missing_yfinance_exits_2_with_hint_on_stderr(monkeypatch, capsys):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "yfinance":
            raise ImportError("no yfinance")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "yfinance", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(SystemExit) as exc:
        fetch_data.fetch_yfinance("BTC-USD", None, None, "1d")

    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "requirements.txt" in err


def test_settings_fall_back_to_defaults_without_pyyaml(monkeypatch, tmp_path):
    """Absence test for the optional pyyaml dependency."""
    import backtest

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings.yaml").write_text("backtest:\n  commission: 0.5\n")
    monkeypatch.setattr(backtest, "yaml", None)

    assert backtest.load_settings(tmp_path) == {}


def test_save_results_without_matplotlib_still_writes_csv(monkeypatch, tmp_path):
    """Absence test for the optional matplotlib dependency."""
    import backtest
    import pandas as pd
    from metrics import BacktestResult, calculate_all_metrics

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("matplotlib"):
            raise ImportError("no matplotlib")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    idx = pd.date_range("2024-01-01", periods=3, freq="D")
    result = calculate_all_metrics(
        BacktestResult(
            strategy="sma_crossover",
            symbol="TEST",
            start_date=idx[0],
            end_date=idx[-1],
            initial_capital=10000,
            final_capital=10000,
            trades=[],
            equity_curve=pd.Series([10000.0, 10000.0, 10000.0], index=idx),
            parameters={},
        )
    )
    backtest.save_results(result, tmp_path)

    assert list(tmp_path.glob("*_equity.csv"))
    assert not list(tmp_path.glob("*_chart.png"))
