"""Command line: backtest, scan, run (one daily cycle), dashboard, serve, kill/release."""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from autotrader.config import AppConfig, ConfigError, load_config


def _base_dir(args) -> Path:
    return Path(args.config).resolve().parent if args.config else Path.cwd()


def _guard(cfg: AppConfig, base: Path):
    from autotrader.risk import RiskGuard

    return RiskGuard(cfg.risk, base / cfg.state_dir / "risk_state.json", base_dir=base)


def _mode_label(cfg: AppConfig) -> str:
    if cfg.broker.name == "paper":
        return "SIMULAÇÃO LOCAL (paper)"
    return "ALPACA AO VIVO (dinheiro real)" if cfg.broker.mode == "live" else "ALPACA PAPER"


def cmd_backtest(cfg: AppConfig, args, base: Path) -> int:
    from autotrader.backtest import Backtester
    from autotrader.data import make_provider
    from autotrader.report import backtest_html

    provider = make_provider(base / (args.data_dir or cfg.data_dir), args.source)
    end = date.fromisoformat(args.end) if args.end else date.today()
    # Extra year of history for the SMA200 warm-up.
    start = end - timedelta(days=int(365.25 * (args.years + 1)))
    symbols = [s.upper() for s in (args.symbols or cfg.universe)]
    data = {}
    for s in symbols:
        try:
            data[s] = provider.history(s, start, end)
        except Exception as exc:
            print(f"warning: skipping {s}: {exc}", file=sys.stderr)
    if not data:
        print("error: no data loaded", file=sys.stderr)
        return 1
    bench = None
    if cfg.benchmark:
        try:
            bench = provider.history(cfg.benchmark, start, end)
        except Exception as exc:
            print(f"warning: benchmark unavailable: {exc}", file=sys.stderr)
    bt = Backtester(cfg)
    result = bt.run(data, bench)
    out = base / (args.output_dir or "reports")
    out.mkdir(parents=True, exist_ok=True)
    stem = f"autotrader_backtest_{end.isoformat()}"
    (out / f"{stem}.html").write_text(
        backtest_html(result, list(data), bt.strategy.name), encoding="utf-8"
    )
    (out / f"{stem}.json").write_text(
        json.dumps(
            {
                "metrics": result.metrics,
                "yearly": result.yearly,
                "periods": result.periods,
                "warnings": result.warnings,
                "trades": [t.to_dict() for t in result.trades],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(json.dumps(result.metrics, indent=2))
    for w in result.warnings:
        print(f"note: {w}")
    print(f"report: {out / (stem + '.html')}")
    return 0


def cmd_scan(cfg: AppConfig, args, base: Path) -> int:
    from autotrader.data import make_provider
    from autotrader.fundamentals import fetch_fundamentals, score_fundamentals
    from autotrader.strategy import ConfluenceStrategy

    provider = make_provider(base / cfg.data_dir, args.source)
    strategy = ConfluenceStrategy(cfg.strategy)
    rows = []
    for s in [x.upper() for x in (args.symbols or cfg.universe)]:
        try:
            df = provider.history(s, end=date.today())
        except Exception as exc:
            print(f"warning: {s}: {exc}", file=sys.stderr)
            continue
        fscore = None
        if cfg.strategy.use_fundamentals and not args.no_fundamentals:
            fscore = score_fundamentals(fetch_fundamentals(s))[0]
        rows.append(strategy.analyze(s, df, fscore).to_dict())
    rows.sort(key=lambda r: r["score"], reverse=True)
    print(json.dumps(rows, indent=2))
    return 0


def _engine(cfg: AppConfig, base: Path, source: str):
    from autotrader.brokers import make_broker
    from autotrader.data import make_provider
    from autotrader.engine import TradingEngine
    from autotrader.journal import Journal

    broker = make_broker(cfg, base)
    journal = Journal(base / cfg.journal_path)
    guard = _guard(cfg, base)
    return TradingEngine(cfg, broker, make_provider(base / cfg.data_dir, source), journal, guard)


def cmd_run(cfg: AppConfig, args, base: Path) -> int:
    engine = _engine(cfg, base, args.source)
    as_of = date.fromisoformat(args.as_of) if args.as_of else None
    print(f"mode: {_mode_label(cfg)}")
    rep = engine.run_once(as_of)
    print(
        json.dumps(
            {
                "as_of": rep.as_of,
                "halted": rep.halted,
                "equity": round(rep.equity, 2),
                "exits": rep.exits,
                "entries": rep.entries,
                "skipped": rep.skipped,
                "signals": [a["symbol"] for a in rep.analyses if a["is_signal"]],
            },
            indent=2,
        )
    )
    _write_dashboard(cfg, base, engine)
    return 0


def _write_dashboard(cfg, base, engine) -> Path:
    from autotrader.report import collect_status, dashboard_html

    status = collect_status(engine.journal, engine.guard, engine.broker, _mode_label(cfg))
    path = base / cfg.state_dir / "dashboard.html"
    path.write_text(dashboard_html(status), encoding="utf-8")
    return path


def cmd_dashboard(cfg: AppConfig, args, base: Path) -> int:
    engine = _engine(cfg, base, args.source)
    print(f"dashboard: {_write_dashboard(cfg, base, engine)}")
    return 0


def cmd_kill(cfg: AppConfig, args, base: Path) -> int:
    guard = _guard(cfg, base)
    guard.engage_kill_switch(args.reason)
    print(
        f"kill switch engaged ({guard.kill_switch_path}). Next `run` flattens positions"
        + (" now." if args.flatten else ".")
    )
    if args.flatten:
        engine = _engine(cfg, base, args.source)
        for res in engine.broker.close_all({}, "kill_switch"):
            engine.journal.order(res, None)
            print(f"close {res.symbol}: {'ok' if res.ok else res.message}")
    return 0


def cmd_release(cfg: AppConfig, args, base: Path) -> int:
    guard = _guard(cfg, base)
    guard.release_kill_switch()
    if args.reset_breaker:
        guard.reset_breaker()
    print("kill switch released" + (" and circuit breaker reset" if args.reset_breaker else ""))
    return 0


def cmd_serve(cfg: AppConfig, args, base: Path) -> int:
    from autotrader.report import collect_status, dashboard_html

    engine = _engine(cfg, base, args.source)
    token = secrets.token_urlsafe(16)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: str) -> None:
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            if self.path not in ("/", "/index.html"):
                return self._send(404, "not found")
            status = collect_status(engine.journal, engine.guard, engine.broker, _mode_label(cfg))
            status["interactive"] = True
            page = dashboard_html(status).replace(
                "</form>", f"<input type='hidden' name='token' value='{token}'></form>"
            )
            self._send(200, page)

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            form = parse_qs(self.rfile.read(length).decode("utf-8"))
            if form.get("token", [""])[0] != token:
                return self._send(403, "invalid token")
            if self.path == "/kill":
                engine.guard.engage_kill_switch("dashboard")
                for res in engine.broker.close_all({}, "kill_switch"):
                    engine.journal.order(res, None)
                engine.journal.event("kill switch engaged from dashboard", "critical")
            elif self.path == "/release":
                engine.guard.release_kill_switch()
                engine.journal.event("kill switch released from dashboard", "warning")
            else:
                return self._send(404, "not found")
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()

        def log_message(self, *a):  # quiet
            return

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"dashboard on http://127.0.0.1:{args.port} (local only, Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="autotrader", description="Paper-first automated trading app")
    p.add_argument("--config", help="YAML config (default: built-in paper settings)")
    p.add_argument("--source", choices=["yahoo", "csv"], default="yahoo", help="data source")
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("backtest", help="portfolio backtest (default 15 years)")
    b.add_argument("--symbols", nargs="+")
    b.add_argument("--years", type=int, default=15)
    b.add_argument("--end")
    b.add_argument("--data-dir")
    b.add_argument("--output-dir")

    s = sub.add_parser("scan", help="analyze symbols now (no orders)")
    s.add_argument("--symbols", nargs="+")
    s.add_argument("--no-fundamentals", action="store_true")

    r = sub.add_parser("run", help="one daily cycle: manage exits, then enter new trades")
    r.add_argument("--as-of", help="YYYY-MM-DD (default today)")

    sub.add_parser("dashboard", help="write state/dashboard.html")

    v = sub.add_parser("serve", help="local dashboard with kill switch button")
    v.add_argument("--port", type=int, default=8765)

    k = sub.add_parser("kill", help="engage kill switch (blocks all new trades)")
    k.add_argument("--reason", default="manual")
    k.add_argument("--flatten", action="store_true", help="also close all positions now")

    rl = sub.add_parser("release", help="release kill switch")
    rl.add_argument("--reset-breaker", action="store_true")
    return p


COMMANDS = {
    "backtest": cmd_backtest,
    "scan": cmd_scan,
    "run": cmd_run,
    "dashboard": cmd_dashboard,
    "serve": cmd_serve,
    "kill": cmd_kill,
    "release": cmd_release,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)
        return COMMANDS[args.cmd](cfg, args, _base_dir(args))
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    except ImportError as exc:
        print(
            f"error: missing dependency ({exc}); pip install -r requirements.txt", file=sys.stderr
        )
        return 2
