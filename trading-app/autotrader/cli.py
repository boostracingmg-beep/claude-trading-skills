"""Command line: backtest, scan, run (one daily cycle), dashboard, serve, kill/release."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from autotrader.config import AppConfig, ConfigError, load_config


def _base_dir(args) -> Path:
    return Path(args.config).resolve().parent if args.config else Path.cwd()


def _guard(cfg: AppConfig, base: Path):
    from autotrader.risk import RiskGuard

    return RiskGuard(cfg.risk, base / cfg.state_dir / "risk_state.json", base_dir=base)


def mode_label(cfg: AppConfig) -> str:
    if cfg.broker.name == "paper":
        return "SIMULAÇÃO LOCAL (paper)"
    return "ALPACA AO VIVO (dinheiro real)" if cfg.broker.mode == "live" else "ALPACA PAPER"


BACKTEST_HISTORY_DAYS = 90


def record_backtest(base: Path, cfg: AppConfig, html_path: Path, result) -> dict:
    """Append today's backtest summary to state/backtest_history.json (one per day)."""
    m = result.metrics
    keys = (
        "cagr_pct",
        "benchmark_cagr_pct",
        "max_drawdown_pct",
        "sharpe",
        "trades",
        "win_rate_pct",
        "profit_factor",
        "start",
        "end",
    )
    entry = {
        "date": date.today().isoformat(),
        "time": datetime.now().strftime("%H:%M"),
        **{k: m.get(k) for k in keys},
        "by_confluence": getattr(result, "by_confluence", []),
        "report": html_path.name,
    }
    path = base / cfg.state_dir / "backtest_history.json"
    try:
        hist = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    except (ValueError, OSError):
        hist = []
    hist = [h for h in hist if h.get("date") != entry["date"]] + [entry]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(hist[-BACKTEST_HISTORY_DAYS:], indent=1, default=float), encoding="utf-8"
    )
    return entry


def load_backtest_history(base: Path, cfg: AppConfig) -> list[dict]:
    path = base / cfg.state_dir / "backtest_history.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    except (ValueError, OSError):
        return []


def run_backtest(
    cfg: AppConfig,
    base: Path,
    source: str,
    symbols=None,
    years: int = 15,
    end_date: str | None = None,
    data_dir: str | None = None,
    output_dir: str | None = None,
):
    """Run the portfolio backtest and write HTML+JSON reports. Returns (html_path, result)."""
    from autotrader.backtest import Backtester
    from autotrader.data import make_provider
    from autotrader.report import backtest_html

    provider = make_provider(base / (data_dir or cfg.data_dir), source)
    end = date.fromisoformat(end_date) if end_date else date.today()
    # Extra year of history for the SMA200 warm-up.
    start = end - timedelta(days=int(365.25 * (years + 1)))
    symbols = [s.upper() for s in (symbols or cfg.universe)]
    from autotrader.data import parallel_map

    data, errors = parallel_map(lambda s: provider.history(s, start, end), symbols)
    for s, exc in errors.items():
        print(f"warning: skipping {s}: {exc}", file=sys.stderr)
    if not data:
        raise RuntimeError("no data loaded (check the internet connection and symbols)")
    bench = None
    if cfg.benchmark:
        try:
            bench = provider.history(cfg.benchmark, start, end)
        except Exception as exc:
            print(f"warning: benchmark unavailable: {exc}", file=sys.stderr)
    bt = Backtester(cfg)
    result = bt.run(data, bench, macro=make_macro(cfg, base))
    out = base / (output_dir or "reports")
    out.mkdir(parents=True, exist_ok=True)
    stem = f"autotrader_backtest_{end.isoformat()}"
    html_path = out / f"{stem}.html"
    html_path.write_text(backtest_html(result, list(data), bt.strategy.name), encoding="utf-8")
    (out / f"{stem}.json").write_text(
        json.dumps(
            {
                "metrics": result.metrics,
                "yearly": result.yearly,
                "periods": result.periods,
                "warnings": result.warnings,
                "by_confluence": result.by_confluence,
                "trades": [t.to_dict() for t in result.trades],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    record_backtest(base, cfg, html_path, result)
    return html_path, result


def cmd_backtest(cfg: AppConfig, args, base: Path) -> int:
    try:
        path, result = run_backtest(
            cfg,
            base,
            args.source,
            args.symbols,
            args.years,
            args.end,
            args.data_dir,
            args.output_dir,
        )
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.metrics, indent=2))
    for w in result.warnings:
        print(f"note: {w}")
    print(f"report: {path}")
    return 0


def run_compare(cfg: AppConfig, base: Path, source: str, symbols=None, years: int = 15):
    """Backtest every contender on every asset; writes HTML + JSON. Returns (path, out)."""
    from autotrader.compare import compare, compare_html
    from autotrader.data import make_provider, parallel_map

    provider = make_provider(base / cfg.data_dir, source)
    end = date.today()
    start = end - timedelta(days=int(365.25 * (years + 1)))
    symbols = [s.upper() for s in (symbols or cfg.universe)]
    data, errors = parallel_map(lambda s: provider.history(s, start, end), symbols)
    for s, exc in errors.items():
        print(f"warning: skipping {s}: {exc}", file=sys.stderr)
    if not data:
        raise RuntimeError("no data loaded (check the internet connection and symbols)")
    out = compare(data, cfg, macro=make_macro(cfg, base))
    first = min(df.index[0] for df in data.values()).date()
    period = f"{len(data)} ativos · {first} → {end} · custos 0,15% por lado"
    folder = base / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"autotrader_comparacao_{end.isoformat()}.html"
    path.write_text(compare_html(out, period), encoding="utf-8")
    path.with_suffix(".json").write_text(json.dumps(out, indent=1, default=float), encoding="utf-8")
    return path, out


def strategy_curves(cfg: AppConfig, data: dict, macro=None) -> dict:
    """Backtested daily equity of the 3 strategies, each on its slice of the capital."""
    import pandas as pd

    from autotrader import cryptobreak, momentum
    from autotrader.backtest import Backtester

    curves = {}
    stock_like = {s: df for s, df in data.items() if s in cfg.universe}
    curves["App principal"] = (
        Backtester(cfg, starting_cash=10_000).run(stock_like, None, macro=macro).equity
    )
    if cfg.momentum.enabled:
        mo = momentum.run(
            stock_like,
            None,
            momentum.MomentumConfig(
                top_n=cfg.momentum.top_n,
                target_vol=cfg.momentum.target_vol,
                max_weight=cfg.momentum.max_weight,
            ),
            use_fundamentals=cfg.momentum.use_fundamentals,
        )
        curves["Carteira Momentum"] = mo.equity
    if cfg.crypto_breakout.enabled:
        parts = [
            cryptobreak.backtest(
                data[s], cfg.crypto_breakout, 10_000 / len(cfg.crypto_breakout.symbols)
            )
            for s in cfg.crypto_breakout.symbols
            if s in data
        ]
        if parts:
            curves["Rompimento BTC"] = pd.concat(parts, axis=1).ffill().sum(axis=1)
    return curves


def run_quant(cfg: AppConfig, base: Path, source: str, years: int = 25):
    """Quant report (metrics, VaR, correlation, Monte Carlo, walk-forward). Returns (path, res)."""
    from autotrader import quant
    from autotrader.data import make_provider, parallel_map

    provider = make_provider(base / cfg.data_dir, source)
    end = date.today()
    start = end - timedelta(days=int(365.25 * (years + 1)))
    symbols = sorted(set(cfg.universe) | set(cfg.crypto_breakout.symbols))
    data, errors = parallel_map(lambda s: provider.history(s, start, end), symbols)
    for s, exc in errors.items():
        print(f"warning: skipping {s}: {exc}", file=sys.stderr)
    if not data:
        raise RuntimeError("no data loaded (check the internet connection and symbols)")
    curves = strategy_curves(cfg, data, make_macro(cfg, base))
    al = cfg.allocation
    w = {
        "App principal": al.app,
        "Carteira Momentum": al.momentum,
        "Rompimento BTC": al.crypto_breakout,
    }
    res = quant.analyze(curves, {k: w[k] for k in curves})
    first = min(df.index[0] for df in data.values()).date()
    period = f"{len(data)} ativos · {first} → {end} · fatias de 1/3 rebalanceadas por mês"
    folder = base / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"autotrader_quant_{end.isoformat()}.html"
    path.write_text(quant.report_html(res, period), encoding="utf-8")
    return path, res


def cmd_quant(cfg: AppConfig, args, base: Path) -> int:
    try:
        path, res = run_quant(cfg, base, args.source, args.years)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for name, m in res["metrics"].items():
        print(
            f"{name:<22} cagr {m.get('cagr', 0):6.2f}%  sharpe {m.get('sharpe', 0):5.2f}  "
            f"maxdd {m.get('max_dd', 0):6.1f}%  cvar95 {m.get('cvar95', 0):5.2f}%"
        )
    print(f"report: {path}")
    return 0


def cmd_compare(cfg: AppConfig, args, base: Path) -> int:
    try:
        path, out = run_compare(cfg, base, args.source, args.symbols, args.years)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for r in out["ranking"]:
        print(
            f"{r['rank']:>2}. {r['label']:<36} sharpe {r['median_sharpe']:>5}  "
            f"cagr {r['median_cagr_pct']:>6}%  trades {r['trades']}"
        )
    print(f"report: {path}")
    return 0


def run_scan(cfg: AppConfig, base: Path, source: str, symbols=None, fundamentals: bool = True):
    from autotrader.data import make_provider
    from autotrader.fundamentals import make_fundamentals_fn
    from autotrader.strategy import ConfluenceStrategy

    provider = make_provider(base / cfg.data_dir, source)
    strategy = ConfluenceStrategy(cfg.strategy)
    fund_fn = (
        make_fundamentals_fn(make_macro(cfg, base), cache_dir=base / cfg.state_dir / "fundamentals")
        if fundamentals
        else None
    )
    from autotrader.data import parallel_map

    news = _news(cfg, source)
    from autotrader.assets import asset_class
    from autotrader.shorts import evaluate_short

    def one(s):
        df = provider.history(s, end=date.today())
        fscore = fund_fn(s) if (cfg.strategy.use_fundamentals and fund_fn) else None
        row = strategy.analyze(s, df, fscore).to_dict()
        sc = cfg.shorts
        if (
            news is not None
            and fscore is not None
            and fscore <= sc.max_fundamental
            and asset_class(s) in sc.markets
        ):
            n = news.score(s, sc.min_headlines)
            short = evaluate_short(s, df, fscore, n.score, n.scored, sc, cfg.strategy.atr_period)
            row["news_score"] = n.score
            row["short_signal"] = short.is_signal
            if short.is_signal:
                row.update(stop=short.stop, target=short.target)
            row["reasons"] = short.reasons + row["reasons"]
        return row

    # All symbols at once: data and fundamentals are network bound.
    results, errors = parallel_map(one, [x.upper() for x in (symbols or cfg.universe)])
    for s, exc in errors.items():
        print(f"warning: {s}: {exc}", file=sys.stderr)
    rows = list(results.values())
    rows.sort(key=lambda r: r["score"], reverse=True)
    return rows


def cmd_scan(cfg: AppConfig, args, base: Path) -> int:
    rows = run_scan(cfg, base, args.source, args.symbols, not args.no_fundamentals)
    print(json.dumps(rows, indent=2))
    return 0


def make_macro(cfg: AppConfig, base: Path):
    """Macro model on free FRED data, cached under <state_dir>/macro."""
    if not cfg.strategy.use_fundamentals:
        return None
    from autotrader.macro import FredProvider, MacroModel

    return MacroModel(FredProvider(base / cfg.state_dir / "macro"))


def make_engine(cfg: AppConfig, base: Path, source: str):
    from autotrader.brokers import make_broker
    from autotrader.data import make_provider
    from autotrader.engine import TradingEngine
    from autotrader.journal import Journal

    broker = make_broker(cfg, base)
    journal = Journal(base / cfg.journal_path)
    guard = _guard(cfg, base)
    if getattr(broker, "rebased", False):
        guard.reset_baseline("paper capital set by the shared-capital split")
        journal.event(f"paper account rebased to {cfg.broker.paper_starting_cash:,.0f}")
    from autotrader.fundamentals import make_fundamentals_fn

    return TradingEngine(
        cfg,
        broker,
        make_provider(base / cfg.data_dir, source),
        journal,
        guard,
        fundamentals_fn=make_fundamentals_fn(
            make_macro(cfg, base), cache_dir=base / cfg.state_dir / "fundamentals"
        ),
        news=_news(cfg, source),
    )


def _news(cfg: AppConfig, source: str):
    """Yahoo headlines for short decisions (live data only; none for CSV tests)."""
    if not cfg.shorts.enabled or source != "yahoo":
        return None
    from autotrader.news import YahooNews

    return YahooNews()


def cmd_run(cfg: AppConfig, args, base: Path) -> int:
    engine = make_engine(cfg, base, args.source)
    as_of = date.fromisoformat(args.as_of) if args.as_of else None
    print(f"mode: {mode_label(cfg)}")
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
    write_dashboard(cfg, base, engine)
    if cfg.daily_backtest and not getattr(args, "no_backtest", False):
        path, _result = run_backtest(cfg, base, args.source)
        print(f"daily backtest: {path}")
    return 0


def write_dashboard(cfg, base, engine) -> Path:
    from autotrader.report import collect_status, dashboard_html

    status = collect_status(engine.journal, engine.guard, engine.broker, mode_label(cfg))
    path = base / cfg.state_dir / "dashboard.html"
    path.write_text(dashboard_html(status), encoding="utf-8")
    return path


def cmd_dashboard(cfg: AppConfig, args, base: Path) -> int:
    engine = make_engine(cfg, base, args.source)
    print(f"dashboard: {write_dashboard(cfg, base, engine)}")
    return 0


def cmd_kill(cfg: AppConfig, args, base: Path) -> int:
    guard = _guard(cfg, base)
    guard.engage_kill_switch(args.reason)
    print(
        f"kill switch engaged ({guard.kill_switch_path}). Next `run` flattens positions"
        + (" now." if args.flatten else ".")
    )
    if args.flatten:
        engine = make_engine(cfg, base, args.source)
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
    from autotrader.server import serve

    return serve(cfg, base, args.source, args.port, open_browser=args.open)


def cmd_license_keygen(cfg: AppConfig, args, base: Path) -> int:
    """Seller only: create the signing key pair and install the public key in this copy."""
    from autotrader import license as lic

    priv, pub = lic.keygen(Path(args.out))
    lic.PUBKEY_FILE.write_text(pub + "\n", encoding="utf-8")
    print(f"Chave PRIVADA salva em {priv}: guarde em local seguro e NUNCA distribua.")
    print(f"Chave pública instalada em {lic.PUBKEY_FILE} (vai junto com o app).")
    return 0


def cmd_license_issue(cfg: AppConfig, args, base: Path) -> int:
    """Seller only: print a licence key for one client."""
    from autotrader import license as lic

    text = lic.issue(Path(args.key), args.client, args.days)
    st = lic.verify(text, pubkey=args.pubkey) if args.pubkey else None
    print(text)
    if st is not None and not st.ok:
        print(f"warning: the key does not verify with --pubkey: {st.reason}", file=sys.stderr)
        return 1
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

    cp = sub.add_parser("compare", help="rank strategies on every asset (15y backtest)")
    cp.add_argument("--symbols", nargs="+")
    cp.add_argument("--years", type=int, default=15)

    q = sub.add_parser("quant", help="quant analysis of the 3 strategies and the portfolio")
    q.add_argument("--years", type=int, default=25)

    s = sub.add_parser("scan", help="analyze symbols now (no orders)")
    s.add_argument("--symbols", nargs="+")
    s.add_argument("--no-fundamentals", action="store_true")

    r = sub.add_parser("run", help="one daily cycle: manage exits, then enter new trades")
    r.add_argument("--as-of", help="YYYY-MM-DD (default today)")
    r.add_argument("--no-backtest", action="store_true", help="skip the daily backtest")

    sub.add_parser("dashboard", help="write state/dashboard.html")

    v = sub.add_parser("serve", help="local dashboard with kill switch button")
    v.add_argument("--port", type=int, default=8765)
    v.add_argument("--open", action="store_true", help="open the browser automatically")

    k = sub.add_parser("kill", help="engage kill switch (blocks all new trades)")
    k.add_argument("--reason", default="manual")
    k.add_argument("--flatten", action="store_true", help="also close all positions now")

    rl = sub.add_parser("release", help="release kill switch")
    rl.add_argument("--reset-breaker", action="store_true")

    lk = sub.add_parser("license-keygen", help="seller: create the licence signing keys")
    lk.add_argument("--out", required=True, help="folder for the PRIVATE key (keep it secret)")
    li = sub.add_parser("license-issue", help="seller: issue a monthly licence key")
    li.add_argument("--key", required=True, help="private key .pem from license-keygen")
    li.add_argument("--client", required=True)
    li.add_argument("--days", type=int, default=31)
    li.add_argument("--pubkey", help="optional public key text to double-check the result")
    return p


COMMANDS = {
    "backtest": cmd_backtest,
    "scan": cmd_scan,
    "run": cmd_run,
    "compare": cmd_compare,
    "quant": cmd_quant,
    "dashboard": cmd_dashboard,
    "serve": cmd_serve,
    "kill": cmd_kill,
    "release": cmd_release,
    "license-keygen": cmd_license_keygen,
    "license-issue": cmd_license_issue,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)
        base = _base_dir(args)
        if not args.cmd.startswith("license-"):
            from autotrader.settings import apply

            for note in apply(cfg, base):
                print(f"aviso: {note}", file=sys.stderr)
        return COMMANDS[args.cmd](cfg, args, base)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    except ImportError as exc:
        print(
            f"error: missing dependency ({exc}); pip install -r requirements.txt", file=sys.stderr
        )
        return 2
