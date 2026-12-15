import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

from autotrader.config import AppConfig, RiskConfig, StrategyConfig
from autotrader.server import App, make_handler
from synthetic import make_ohlcv


def _post(url, data):
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    try:
        return urllib.request.urlopen(req, timeout=10).status
    except urllib.error.HTTPError as exc:
        return exc.code


def test_dashboard_buttons_token_and_jobs(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    for i, s in enumerate(["AAA", "BBB", "SPY"]):
        make_ohlcv(n=1400, seed=i + 5).rename_axis("date").to_csv(data_dir / f"{s}.csv")
    cfg = AppConfig(
        universe=["AAA", "BBB"],
        data_dir="data",
        strategy=StrategyConfig(use_fundamentals=False),
        risk=RiskConfig(kill_switch_file="state/KILL"),
    )
    app = App(cfg, tmp_path, "csv")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    url = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        page = urllib.request.urlopen(url, timeout=10).read().decode()
        assert "Analisar mercado agora" in page and "Backtest de 15 anos" in page
        assert "Carteira Momentum" in page and "Cripto rompimento 24 dias" in page
        assert "Capital único" in page and "Parar tudo agora" in page and "welcome" in page
        assert _post(url + "/action/scan", {"token": "wrong"}) == 403
        assert _post(url + "/action/backtest", {"token": app.token}) == 200  # redirect followed
        for _ in range(100):
            if app.job["state"] != "running":
                break
            time.sleep(0.1)
        assert app.job["state"] == "done", app.job
        assert app.last_backtest and app.last_backtest.exists()
        report = urllib.request.urlopen(f"{url}/reports/{app.last_backtest.name}", timeout=10)
        assert report.status == 200
        try:
            urllib.request.urlopen(url + "/reports/..%2F..%2Fsecret.txt", timeout=10)
            raise AssertionError("traversal not blocked")
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
        assert _post(url + "/kill", {"token": app.token}) == 200
        assert app.engine.guard.kill_switch_engaged()
    finally:
        server.shutdown()


def test_auto_run_schedule(tmp_path):
    from datetime import datetime

    cfg = AppConfig(universe=["AAA"], auto_run_time="19:00", risk=RiskConfig(kill_switch_file="K"))
    app = App(cfg, tmp_path, "csv")
    app.start_job = lambda name: True  # don't run a real cycle
    assert not app.auto_run_due(datetime(2026, 12, 14, 18, 59))  # Monday, too early
    assert not app.auto_run_due(datetime(2026, 12, 19, 20, 0))  # Saturday
    assert app.auto_tick(datetime(2026, 12, 14, 19, 5))
    assert not app.auto_tick(datetime(2026, 12, 14, 21, 0))  # once per day
    assert app.auto_tick(datetime(2026, 12, 15, 19, 0))
    assert "19:00" in app.schedule_text()


def test_live_chart_endpoints(tmp_path):
    import json

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    for i, s in enumerate(["AAA", "EURUSD=X"]):
        make_ohlcv(n=700, seed=i + 2).rename_axis("date").to_csv(data_dir / f"{s}.csv")
    cfg = AppConfig(
        universe=["AAA", "EURUSD=X"],
        data_dir="data",
        strategy=StrategyConfig(use_fundamentals=False),
        risk=RiskConfig(kill_switch_file="state/KILL"),
    )
    app = App(cfg, tmp_path, "csv")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    url = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        page = urllib.request.urlopen(url + "/chart?symbol=AAA", timeout=10).read().decode()
        assert "Gráficos ao vivo" in page and "lightweight-charts" in page
        js = urllib.request.urlopen(
            url + "/static/lightweight-charts.standalone.production.js", timeout=10
        )
        assert js.status == 200
        d = json.loads(
            urllib.request.urlopen(url + "/api/chart?symbol=AAA&interval=1d", timeout=10).read()
        )
        assert len(d["candles"]) == 600 and d["sma_slow"] and d["rsi"] and d["macd_hist"]
        assert d["analysis"]["technical"] is not None and d["ichimoku"] is None
        fx = json.loads(
            urllib.request.urlopen(url + "/api/chart?symbol=EURUSD%3DX", timeout=10).read()
        )
        assert fx["ichimoku"]["cloud_top"] and fx["kind"] == "Forex"
        q = json.loads(urllib.request.urlopen(url + "/api/quote?symbol=AAA", timeout=10).read())
        assert q["price"] > 0
        try:
            urllib.request.urlopen(url + "/api/chart?symbol=EVIL", timeout=10)
            raise AssertionError("unknown symbol accepted")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
    finally:
        server.shutdown()


def test_live_positions_pnl(tmp_path):
    import json

    from autotrader.positions import ManagedPosition

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    df = make_ohlcv(n=700, seed=3)
    df.rename_axis("date").to_csv(data_dir / "AAA.csv")
    cfg = AppConfig(
        universe=["AAA"],
        data_dir="data",
        risk=RiskConfig(kill_switch_file="state/KILL"),
    )
    app = App(cfg, tmp_path, "csv")
    last = float(df["close"].iloc[-1])
    entry = last - 2.0
    app.engine.journal.save_position(
        ManagedPosition(
            "AAA", 10, entry, "2024-01-02", entry - 4, entry + 8, entry - 4, entry, confluences=7
        )
    )
    page = app.page()
    assert "livepos" in page and "P/L aberto" in page and "/api/positions" in page
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    url = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        d = json.loads(urllib.request.urlopen(url + "/api/positions", timeout=10).read())
        row = d["rows"][0]
        assert row["confluences"] == 7 and row["unit"] == "pts"
        assert abs(row["pnl"] - 20.0) < 1e-6 and abs(row["points"] - 2.0) < 1e-6
        assert abs(row["r"] - 0.5) < 1e-6 and abs(d["total_pnl"] - 20.0) < 1e-6
    finally:
        server.shutdown()


def test_daily_job_runs_cycle_and_backtest(tmp_path):
    from datetime import datetime

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    make_ohlcv(n=900, seed=5).rename_axis("date").to_csv(data_dir / "AAA.csv")
    cfg = AppConfig(
        universe=["AAA"],
        benchmark="",
        data_dir="data",
        auto_run_time="19:00",
        continuous=False,
        strategy=StrategyConfig(use_fundamentals=False),
        risk=RiskConfig(kill_switch_file="state/KILL"),
    )
    app = App(cfg, tmp_path, "csv")
    started = []
    real_start = app.start_job
    app.start_job = lambda name: started.append(name) or True
    assert app.auto_tick(datetime(2026, 12, 14, 19, 5))
    assert started == ["daily"]  # cycle + backtest
    app.start_job = real_start
    app._run_job("daily")
    assert app.job["state"] == "done", app.job
    assert "Backtest" in app.job["message"]
    hist = json.loads((tmp_path / "state" / "backtest_history.json").read_text())
    assert len(hist) == 1 and "cagr_pct" in hist[0] and hist[0]["report"].endswith(".html")
    app._run_job("backtest")  # same day: replaces, does not duplicate
    hist = json.loads((tmp_path / "state" / "backtest_history.json").read_text())
    assert len(hist) == 1
    assert "Backtest diário" in app.page()


def test_daily_backtest_can_be_disabled(tmp_path):
    from datetime import datetime

    cfg = AppConfig(
        universe=["AAA"],
        auto_run_time="19:00",
        daily_backtest=False,
        continuous=False,
        risk=RiskConfig(kill_switch_file="K"),
    )
    app = App(cfg, tmp_path, "csv")
    started = []
    app.start_job = lambda name: started.append(name) or True
    assert app.auto_tick(datetime(2026, 12, 14, 19, 5)) and started == ["run"]


def test_market_summary_explains_crypto():
    from autotrader.server import market_summary, watchlist_text

    rows = [
        {"symbol": "AAPL", "is_signal": True, "fundamental_score": 70},
        {"symbol": "BTC-USD", "is_signal": False, "fundamental_score": 38},
        {"symbol": "ETH-USD", "is_signal": False, "fundamental_score": 38},
    ]
    s = market_summary(rows)
    assert "Cripto</b>: 2 analisado(s), 0 compra(s)" in s and "38 abaixo de 50" in s
    assert "Cripto (2: BTC-USD, ETH-USD)" in watchlist_text(["AAPL", "BTC-USD", "ETH-USD"])
