"""Local web app: dashboard plus one-click buttons (analyze, daily cycle, backtest, kill switch).

Binds to 127.0.0.1 only. Every POST carries a per-start random token so other
websites cannot trigger actions. Long jobs run in a background thread; the
page refreshes itself while a job is running.
"""

from __future__ import annotations

import html
import json
import secrets
import threading
import time
import traceback
import webbrowser
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from autotrader.assets import CRYPTO, LABELS_PT, asset_class
from autotrader.config import AppConfig

JOB_LABELS = {
    "scan": "Analisar mercado agora",
    "run": "Executar ciclo do dia",
    "backtest": "Backtest de 15 anos",
    "daily": "Ciclo do dia + backtest",
    "compare": "Comparar estratégias",
    "quant": "Análise quantitativa",
}


def watchlist_text(universe) -> str:
    """'Monitorando: Ação (8), Cripto (3: BTC-USD, ...), Forex (3)'."""
    groups: dict[str, list[str]] = {}
    for s in universe:
        groups.setdefault(LABELS_PT[asset_class(s)], []).append(s)
    parts = [
        f"{k} ({len(v)}: {', '.join(v)})" if len(v) <= 4 else f"{k} ({len(v)})"
        for k, v in groups.items()
    ]
    return "Monitorando: " + "; ".join(parts) + "."


def market_summary(rows) -> str:
    """One line per market: analyzed, buy/sell signals and the main blocker."""
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(LABELS_PT[asset_class(r["symbol"])], []).append(r)
    items = []
    for k, rs in groups.items():
        buys = sum(1 for r in rs if r.get("is_signal"))
        sells = sum(1 for r in rs if r.get("short_signal"))
        txt = f"<b>{k}</b>: {len(rs)} analisado(s), {buys} compra(s), {sells} venda(s)"
        if not buys and not sells:
            low = [r for r in rs if (r.get("fundamental_score") or 0) < 50]
            if len(low) == len(rs):
                f = max(r.get("fundamental_score") or 0 for r in rs)
                txt += f" (fundamentos {f:.0f} abaixo de 50 bloqueiam a compra)"
            else:
                txt += " (gráfico sem confluências suficientes)"
        items.append(txt)
    return "<p class='sub'>" + " · ".join(items) + "</p>"


def _br(v: float, dec: int = 2) -> str:
    """Brazilian number format: 120.000,00."""
    return f"{v:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _px(v) -> str:
    return "—" if v is None else f"{v:,.2f}"


class App:
    def __init__(self, cfg: AppConfig, base: Path, source: str):
        from autotrader.cli import make_engine

        self.cfg = cfg
        self.base = base
        self.source = source
        self.engine = make_engine(cfg, base, source)
        self.token = secrets.token_urlsafe(16)
        self.lock = threading.Lock()  # guards engine/broker/journal
        self.job: dict = {"name": "", "state": "idle", "started": "", "message": ""}
        self.scan_rows: list[dict] = []
        self.last_run: dict | None = None
        self.last_backtest: Path | None = self._latest_report()
        self._fund_cache: dict = {}
        self._last_status: dict | None = None
        self.flash: dict = {}  # one-shot messages for the settings/licence pages
        self.momentum = None
        if cfg.momentum.enabled:
            from autotrader.momentum_live import MomentumEngine

            self.momentum = MomentumEngine(
                cfg, base, self.engine.provider, self.engine.fundamentals_fn
            )
        self.crypto = None
        if cfg.crypto_breakout.enabled:
            from autotrader.cryptobreak import CryptoBreakoutEngine

            self.crypto = CryptoBreakoutEngine(cfg, base, self.engine.provider)
        self._last_tick = float("-inf")
        comps = (
            sorted(self.reports_dir.glob("autotrader_comparacao_*.html"))
            if self.reports_dir.exists()
            else []
        )
        self.last_compare: Path | None = comps[-1] if comps else None
        qs = (
            sorted(self.reports_dir.glob("autotrader_quant_*.html"))
            if self.reports_dir.exists()
            else []
        )
        self.last_quant: Path | None = qs[-1] if qs else None
        self.tick_info: dict | None = None
        self._last_live: tuple[list, float | None] = ([], None)

    @property
    def reports_dir(self) -> Path:
        return self.base / "reports"

    def _latest_report(self) -> Path | None:
        files = (
            sorted(self.reports_dir.glob("autotrader_backtest_*.html"))
            if self.reports_dir.exists()
            else []
        )
        return files[-1] if files else None

    # ------------------------------------------------------------------ jobs
    def start_job(self, name: str) -> bool:
        if self.job["state"] == "running":
            return False
        self.job = {
            "name": name,
            "state": "running",
            "started": datetime.now().strftime("%H:%M:%S"),
            "message": "",
        }
        threading.Thread(target=self._run_job, args=(name,), daemon=True).start()
        return True

    def _run_job(self, name: str) -> None:
        from autotrader.cli import run_scan, write_dashboard

        try:
            if name == "scan":
                self.scan_rows = run_scan(self.cfg, self.base, self.source)
                n = sum(1 for r in self.scan_rows if r["is_signal"])
                msg = f"{len(self.scan_rows)} ações analisadas, {n} com sinal de compra."
            elif name in ("run", "daily"):
                with self.lock:
                    rep = self.engine.run_once()
                    write_dashboard(self.cfg, self.base, self.engine)
                    self._run_side_modes()
                self.last_run = {
                    "entries": rep.entries,
                    "exits": rep.exits,
                    "skipped": rep.skipped,
                    "halted": rep.halted,
                }
                msg = (
                    f"Ciclo concluído: {len(rep.entries)} compra(s), {len(rep.exits)} venda(s)."
                    + (f" Parado: {rep.halted}" if rep.halted else "")
                )
                if name == "daily":
                    self.job["message"] = msg + " Rodando o backtest diário…"
                    try:
                        msg += " " + self._backtest_job()
                    except Exception as exc:  # the cycle already ran; report, don't hide it
                        traceback.print_exc()
                        msg += f" Backtest diário falhou: {exc}"
            elif name == "backtest":
                msg = self._backtest_job()
            elif name == "compare":
                from autotrader.cli import run_compare

                path, out = run_compare(self.cfg, self.base, self.source)
                self.last_compare = path
                top = out["ranking"][0]["label"] if out["ranking"] else "—"
                msg = f"Comparação pronta: 1º lugar {top}. Abra o relatório abaixo."
            elif name == "quant":
                from autotrader.cli import run_quant

                path, res = run_quant(self.cfg, self.base, self.source)
                self.last_quant = path
                m = res["metrics"].get("Carteira (1/3 cada)", {})
                msg = (
                    f"Análise pronta: carteira {m.get('cagr', 0):.1f}% ao ano, Sharpe "
                    f"{m.get('sharpe', 0):.2f}, queda máx. {m.get('max_dd', 0):.1f}%. Abra abaixo."
                )
            else:
                raise ValueError(name)
            self.job.update(state="done", message=msg)
        except Exception as exc:  # show the error on the page instead of crashing
            traceback.print_exc()
            self.job.update(state="error", message=f"Erro: {exc}")

    def _backtest_job(self) -> str:
        from autotrader.cli import run_backtest

        path, result = run_backtest(self.cfg, self.base, self.source)
        self.last_backtest = path
        m = result.metrics
        return (
            f"Backtest pronto: CAGR {m.get('cagr_pct')}% (benchmark "
            f"{m.get('benchmark_cagr_pct')}%), drawdown {m.get('max_drawdown_pct')}%, "
            f"{m.get('trades')} operações."
        )

    def _run_side_modes(self) -> None:
        """Momentum and crypto breakout run on their own paper accounts."""
        for name, eng in (("momentum", self.momentum), ("crypto breakout", self.crypto)):
            if eng is None:
                continue
            try:
                eng.run_once()
            except Exception as exc:  # the main strategy must keep running
                traceback.print_exc()
                self.engine.journal.event(f"{name} error: {exc}", "warning")

    def _series(self, eng):
        from autotrader.report import equity_series

        try:
            return equity_series(eng.journal) if eng is not None else None
        except Exception:
            return None

    def hero_html(self, status: dict) -> str:
        """Top card: one capital, three strategy tiles in plain language."""
        from autotrader.report import sparkline

        al = self.cfg.allocation
        app_eq = (status.get("account") or {}).get("equity")
        mom = getattr(self, "_last_momentum", None)
        cry = getattr(self, "_last_crypto", None)
        tiles = [
            (
                "App principal",
                "Ações, ETFs e B3 escolhidos por fundamentos + gráfico",
                al.app if al.enabled else 1.0,
                app_eq,
                status.get("equity_series"),
                "#est-app",
                "var(--accent)",
            )
        ]
        if self.momentum is not None:
            tiles.append(
                (
                    "Carteira Momentum",
                    "As ações mais fortes do ano, trocadas uma vez por mês",
                    al.momentum,
                    mom["equity"] if mom else None,
                    self._series(self.momentum),
                    "#est-momentum",
                    "var(--accent2)",
                )
            )
        if self.crypto is not None:
            tiles.append(
                (
                    "Rompimento BTC",
                    "Bitcoin: compra ou vende quando rompe a faixa de 24 dias",
                    al.crypto_breakout,
                    cry["equity"] if cry else None,
                    self._series(self.crypto),
                    "#est-cripto",
                    "var(--gold)",
                )
            )
        known = [t[3] for t in tiles if t[3] is not None]
        total = sum(known)
        base = al.total_capital if al.enabled else (self.cfg.paper_starting_cash or total)
        ret = 100 * (total / base - 1) if known and len(known) == len(tiles) and base else None
        chip = ""
        if ret is not None:
            c = "up" if ret > 0 else ("down" if ret < 0 else "")
            arrow = "▲" if ret > 0 else ("▼" if ret < 0 else "•")
            sign = "+" if ret > 0 else ""
            chip = f"<span class='chip {c}'>{arrow} {sign}{_br(ret)}%</span>"
        out = (
            "<section class='card hero'><div class='sub'>Seu capital"
            + (" · Capital único dividido em 3 estratégias" if al.enabled else "")
            + f"</div><div class='big'>{_br(total)}</div><div class='row'>{chip}"
            f"<span class='sub'>começou com {_br(base, 0)}</span>"
            f"<span class='sub'>{status.get('open_count', 0)} posição(ões) no app principal</span>"
            "</div><div class='tiles'>"
        )
        for name, desc, w, eq, ser, href, color in tiles:
            start = base * w
            pct = ""
            if eq is not None and start:
                r = 100 * (eq / start - 1)
                c = "up" if r > 0 else ("down" if r < 0 else "")
                pct = f" <span class='{c}' style='font-size:14px'>{'+' if r > 0 else ''}{_br(r)}%</span>"
            val = "—" if eq is None else _br(eq)
            out += (
                f"<a class='tile' href='{href}' style='--c:{color}'><div class='name'>{name}"
                f" <span class='sub'>· {w:.0%}</span></div><div class='val'>{val}{pct}</div>"
                f"<div class='desc'>{desc}</div>{sparkline(ser, color)}</a>"
            )
        return out + "</div></section>"

    def crypto_card(self) -> str:
        if self.crypto is None:
            return ""
        if self.lock.acquire(timeout=0.3):
            try:
                st = self.crypto.status()
                self._last_crypto = st
            finally:
                self.lock.release()
        else:
            st = getattr(self, "_last_crypto", None)
            if st is None:
                return ""
        cc = self.cfg.crypto_breakout
        cls = "up" if st["return_pct"] > 0 else ("down" if st["return_pct"] < 0 else "")
        out = "<details class='more' id='est-cripto'><summary>₿ Cripto rompimento 24 dias (compra e venda)</summary><div class='in'>"
        out += (
            f"<p>Patrimônio <b>{st['equity']:,.2f}</b> de {st['capital']:,.0f} · "
            f"<span class='{cls}'>{st['return_pct']:+.2f}%</span> · "
            f"{st['closed_trades']} operação(ões) fechada(s)</p>"
        )
        if st["breaker"]:
            out += f"<p class='warn'>Trava de perdas: {html.escape(st['breaker'])} (só fecha)</p>"
        if st["positions"]:
            out += "<div class='scroll'><table><thead><tr><th>Ativo</th><th>Lado</th>"
            out += "<th>Entrada</th><th>Preço</th><th>Stop</th><th>Alvo</th><th>Dias</th>"
            out += "<th>Resultado $</th><th>%</th></tr></thead><tbody>"
            for p in st["positions"]:
                c = "up" if p["pnl"] > 0 else ("down" if p["pnl"] < 0 else "")
                pill = (
                    "<span class='pill bad'>VENDA</span>"
                    if p["side"] == "short"
                    else "<span class='pill ok'>COMPRA</span>"
                )
                out += (
                    f"<tr><td>{html.escape(p['symbol'])}</td><td>{pill}</td>"
                    f"<td>{_px(p['entry'])}</td><td>{_px(p['price'])}</td>"
                    f"<td>{_px(p['stop'])}</td><td>{_px(p['target'])}</td><td>{p['days']}</td>"
                    f"<td class='{c}'>{p['pnl']:+,.2f}</td>"
                    f"<td class='{c}'>{(p['pnl_pct'] or 0):+.2f}%</td></tr>"
                )
            out += "</tbody></table></div>"
        else:
            out += "<p class='sub'>Sem posições agora.</p>"
        out += (
            f"<p class='sub'>{', '.join(html.escape(s) for s in cc.symbols)}. Compra quando o fechamento "
            f"diário passa a máxima dos últimos {cc.lookback} dias com a tendência de "
            f"{cc.trend_sma} dias em alta; vende quando perde a mínima com a tendência em baixa. "
            f"Stop {cc.stop_atr:g} ATR, alvo {cc.target_r:g}× o risco, sai em até "
            f"{cc.max_hold_days} dias. Risco {cc.risk_pct:g}% por operação, sem alavancagem. "
            "Vendas pelo gráfico só neste modo (sua escolha).</p></div></details>"
        )
        return out

    def momentum_card(self) -> str:
        if self.momentum is None:
            return ""
        if self.lock.acquire(timeout=0.3):
            try:
                st = self.momentum.status()
                self._last_momentum = st
            finally:
                self.lock.release()
        else:
            st = getattr(self, "_last_momentum", None)
            if st is None:
                return ""
        cls = "up" if st["return_pct"] > 0 else ("down" if st["return_pct"] < 0 else "")
        out = "<details class='more' id='est-momentum'><summary>🚀 Carteira Momentum</summary><div class='in'>"
        out += (
            f"<p>Patrimônio <b>{st['equity']:,.2f}</b> de {st['capital']:,.0f} · "
            f"<span class='{cls}'>{st['return_pct']:+.2f}%</span> · caixa {st['cash']:,.2f}</p>"
        )
        if st["breaker"]:
            out += f"<p class='warn'>Trava de perdas: {html.escape(st['breaker'])} (só vende)</p>"
        rows = sorted(st["positions"], key=lambda p: -p["weight"])
        if rows:
            out += "<div class='scroll'><table><thead><tr><th>Ativo</th><th>Peso</th>"
            out += (
                "<th>Entrada</th><th>Preço</th><th>Resultado $</th><th>%</th></tr></thead><tbody>"
            )
            for p in rows:
                c = "up" if p["pnl"] > 0 else ("down" if p["pnl"] < 0 else "")
                out += (
                    f"<tr><td>{html.escape(p['symbol'])}</td><td>{p['weight']:.0%}</td>"
                    f"<td>{_px(p['entry'])}</td><td>{_px(p['price'])}</td>"
                    f"<td class='{c}'>{p['pnl']:+,.2f}</td>"
                    f"<td class='{c}'>{(p['pnl_pct'] or 0):+.2f}%</td></tr>"
                )
            out += "</tbody></table></div>"
        else:
            out += "<p class='sub'>Sem posições: 100% em caixa.</p>"
        last = st["last_rebalance"] or "ainda não"
        mc = self.cfg.momentum
        out += (
            f"<p class='sub'>Rebalanceia uma vez por mês, depois do último pregão do mês. "
            f"Último rebalanceio: {html.escape(str(last))}. Regras: alta de 12 meses "
            "(sem o último mês) + preço acima da média de 200 dias; "
            f"os {mc.top_n} melhores, cada um com o mesmo risco, até {mc.max_weight:.0%} por ativo, "
            f"mirando {mc.target_vol:.0%} de volatilidade ao ano. "
            + (
                "Exige fundamentos ≥ 50."
                if mc.use_fundamentals
                else "Sem filtro de fundamentos (sua escolha)."
            )
            + "</p></div></details>"
        )
        return out

    def backtest_card(self) -> str:
        """Daily backtest summary: today vs the previous run, so drift is visible."""
        from autotrader.cli import load_backtest_history

        hist = load_backtest_history(self.base, self.cfg)
        out = "<section class='card'><h2>Backtest diário</h2>"
        if not hist:
            when = "depois do ciclo automático" if self.cfg.daily_backtest else "quando você pedir"
            return out + f"<p class='sub'>Ainda não rodou. Roda {when}.</p></section>"
        last, prev = hist[-1], (hist[-2] if len(hist) > 1 else None)
        rows = [
            ("CAGR", "cagr_pct", "%"),
            ("CAGR benchmark", "benchmark_cagr_pct", "%"),
            ("Drawdown máx.", "max_drawdown_pct", "%"),
            ("Acerto", "win_rate_pct", "%"),
            ("Profit factor", "profit_factor", ""),
            ("Operações", "trades", ""),
        ]
        out += "<div class='scroll'><table><thead><tr><th></th><th>Hoje</th><th>Anterior</th>"
        out += "<th>Variação</th></tr></thead><tbody>"
        for label, key, suf in rows:
            v, p = last.get(key), (prev or {}).get(key)
            delta = ""
            if isinstance(v, (int, float)) and isinstance(p, (int, float)):
                d = v - p
                if key == "trades":
                    cls, delta = "", f"{d:+d}"
                else:
                    cls = "up" if d > 0 else ("down" if d < 0 else "")
                    delta = f"<span class='{cls}'>{d:+.2f}</span>"
            fv = "—" if v is None else f"{v}{suf}"
            fp = "—" if p is None else f"{p}{suf}"
            out += f"<tr><td>{label}</td><td>{fv}</td><td>{fp}</td><td>{delta}</td></tr>"
        out += "</tbody></table></div>"
        out += (
            f"<p class='sub'>Último: {html.escape(str(last.get('date')))} às "
            f"{html.escape(str(last.get('time')))} · período {html.escape(str(last.get('start')))}"
            f" → {html.escape(str(last.get('end')))}. "
            f"<a class='link' href='/reports/{html.escape(last.get('report', ''))}' "
            "target='_blank'>Abrir relatório →</a></p>"
        )
        return out + "</section>"

    # ------------------------------------------------------------- scheduler
    @property
    def _auto_state(self) -> Path:
        return self.base / self.cfg.state_dir / "last_auto_run.txt"

    def auto_run_due(self, now: datetime) -> bool:
        """Weekday, past auto_run_time, and not yet run today (survives restarts)."""
        if not self.cfg.auto_run_time:
            return False
        has_crypto = any(asset_class(s) == CRYPTO for s in self.cfg.universe)
        if now.weekday() >= 5 and not has_crypto:
            return False  # stocks and forex are closed on weekends
        hh, mm = (int(x) for x in self.cfg.auto_run_time.split(":"))
        if (now.hour, now.minute) < (hh, mm):
            return False
        last = self._auto_state.read_text().strip() if self._auto_state.exists() else ""
        return last != now.date().isoformat()

    def auto_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        if self.cfg.continuous:
            if not self.cfg.daily_backtest:
                return False  # trading already runs continuously
            job = "backtest"
        else:
            job = "daily" if self.cfg.daily_backtest else "run"
        if self.auto_run_due(now) and self.start_job(job):
            self._auto_state.parent.mkdir(parents=True, exist_ok=True)
            self._auto_state.write_text(now.date().isoformat())
            return True
        return False

    def continuous_tick(self, now: datetime | None = None, force: bool = False) -> bool:
        """Live stop/target check, then a full cycle only when a market closed a new bar.

        Skips (returns False) when the interval has not passed or another job holds
        the engine, so it never stacks up or slows the dashboard.
        """
        try:
            self.enforce_license()
        except Exception:
            traceback.print_exc()
        if not self.cfg.continuous:
            return False
        mono = time.monotonic()
        if not force and mono - self._last_tick < self.cfg.monitor_interval_min * 60:
            return False
        if not self.lock.acquire(blocking=False):
            return False
        try:
            self._last_tick = mono
            exits = self.engine.monitor_exits()
            processed = self.engine._load_processed()
            due = self.engine.closed_bar_dates(self.cfg.universe)
            new_bar = any(processed.get(s, "") < str(d) for s, d in due.items())
            rep = None
            if new_bar or exits:
                from autotrader.cli import write_dashboard

                rep = self.engine.run_once()
                write_dashboard(self.cfg, self.base, self.engine)
            self._run_side_modes()
            self.tick_info = {
                "time": datetime.now().strftime("%H:%M"),
                "exits": len(exits) + (len(rep.exits) if rep else 0),
                "entries": len(rep.entries) if rep else 0,
                "cycle": rep is not None,
            }
            return True
        finally:
            self.lock.release()

    def scheduler_loop(self, stop: threading.Event) -> None:
        while not stop.wait(30):
            try:
                self.auto_tick()
            except Exception:  # never let the scheduler die silently
                traceback.print_exc()
            try:
                self.continuous_tick()
            except Exception:
                traceback.print_exc()

    def schedule_text(self) -> str:
        from autotrader.markets import open_markets

        parts = [watchlist_text(self.cfg.universe)]
        if self.cfg.continuous:
            kinds = {asset_class(s) for s in self.cfg.universe}
            opened = [LABELS_PT[k] for k in open_markets(kinds)]
            t = self.tick_info
            last = (
                f"última verificação {t['time']} ({t['exits']} saída(s), {t['entries']} compra(s))"
                if t
                else "primeira verificação em instantes"
            )
            parts.append(
                f"Ciclo contínuo ligado: a cada {self.cfg.monitor_interval_min} min confere "
                "stop/alvo com o preço ao vivo e compra só no candle diário fechado de cada "
                f"mercado. Abertos agora: {', '.join(opened) or 'nenhum'}; {last}."
            )
        elif self.cfg.auto_run_time:
            parts.append(
                f"Ciclo automático diário às {self.cfg.auto_run_time}, enquanto o app estiver aberto."
            )
        else:
            parts.append("Ciclo automático desligado.")
        if self.cfg.daily_backtest and self.cfg.auto_run_time:
            last = self._auto_state.read_text().strip() if self._auto_state.exists() else "nunca"
            parts.append(f"Backtest diário às {self.cfg.auto_run_time} (último: {last}).")
        return " ".join(parts)

    # ---------------------------------------------------------------- charts
    STATIC_DIR = Path(__file__).resolve().parent / "static"

    def chart_symbols(self) -> list[str]:
        held = list(self.engine.journal.load_positions())
        return list(dict.fromkeys([*self.cfg.universe, *held]))

    def _fund_cached(self, symbol: str):
        key = (symbol, date.today().isoformat())
        if key not in self._fund_cache:
            try:
                self._fund_cache[key] = (
                    self.engine.fundamentals_fn(symbol, date.today())
                    if self.cfg.strategy.use_fundamentals
                    else None
                )
            except Exception as exc:  # never break the chart for a data hiccup
                print(f"warning: fundamentals for {symbol}: {exc}")
                self._fund_cache[key] = None
        return self._fund_cache[key]

    def chart_payload(self, symbol: str, interval: str) -> dict:
        from autotrader.chartdata import INTERVALS, build_chart_payload

        if symbol not in self.chart_symbols():
            raise ValueError("ativo fora da lista do config.yaml")
        if interval not in INTERVALS:
            raise ValueError("período inválido")
        provider = self.engine.provider
        if interval == "1d":
            df = provider.daily_live(symbol)
        else:
            yf_interval, period = INTERVALS[interval]
            df = provider.intraday(symbol, yf_interval, period)
        pos, trades = None, []
        if self.lock.acquire(timeout=0.3):  # skip markers rather than wait for a cycle
            try:
                pos = self.engine.journal.load_positions().get(symbol)
                trades = self.engine.journal.rows("trades", 500)
            finally:
                self.lock.release()
        return build_chart_payload(
            symbol,
            df,
            self.cfg,
            interval,
            position=pos.to_dict() if pos else None,
            trades=trades,
            fundamental_score=self._fund_cached(symbol) if interval == "1d" else None,
        )

    def live_pnl(self) -> dict:
        """Open positions marked to the latest quotes (15 s cache per symbol)."""
        from autotrader.data import parallel_map
        from autotrader.livepnl import live_positions

        if self.lock.acquire(timeout=0.3):  # never wait for a running cycle
            try:
                pos = [p.to_dict() for p in self.engine.journal.load_positions().values()]
                equity = self.engine.broker.get_account().equity
                self._last_live = (pos, equity)
            finally:
                self.lock.release()
        else:
            pos, equity = self._last_live
        quotes, _errors = parallel_map(
            lambda s: self.engine.provider.quote(s)["price"], [p["symbol"] for p in pos]
        )
        return live_positions(pos, quotes, equity)

    def quote(self, symbol: str) -> dict:
        if symbol not in self.chart_symbols():
            raise ValueError("ativo fora da lista do config.yaml")
        return self.engine.provider.quote(symbol)

    # ------------------------------------------------------------------ html
    def _form(
        self, action: str, label: str, cls: str = "action", confirm: str = "", desc: str = ""
    ) -> str:
        onsubmit = f" onsubmit=\"return confirm('{confirm}')\"" if confirm else ""
        disabled = " disabled" if self.job["state"] == "running" else ""
        small = f"<small>{html.escape(desc)}</small>" if desc else ""
        return (
            f"<form method='post' action='{action}'{onsubmit}>"
            f"<input type='hidden' name='token' value='{self.token}'>"
            f"<button class='{cls}'{disabled}>{html.escape(label)}{small}</button></form>"
        )

    def job_html(self) -> str:
        job = self.job
        if job["state"] == "running":
            return (
                f"<div class='toast warn'>⏳ {html.escape(JOB_LABELS.get(job['name'], job['name']))}"
                f" em andamento (desde {job['started']}). A página atualiza sozinha.</div>"
            )
        if job["message"]:
            cls = "down" if job["state"] == "error" else "up"
            return f"<div class='toast {cls}'>{html.escape(job['message'])}</div>"
        return ""

    def actions_html(self) -> str:
        out = "<section class='card'><h2>O que você quer fazer?</h2>"
        out += f"<p class='sub' style='margin:0 0 12px'>{html.escape(self.schedule_text())}</p>"
        out += "<div class='actions'>"
        out += self._form(
            "/action/scan",
            "🔍 " + JOB_LABELS["scan"],
            desc="Só olha o mercado e mostra oportunidades. Não compra nem vende.",
        )
        out += self._form(
            "/action/run",
            "▶ " + JOB_LABELS["run"],
            cls="ghost",
            confirm="Executar o ciclo: vender o que bateu stop/alvo e comprar novos sinais?",
            desc="Faz agora o que o app faz sozinho: fecha o que bateu stop/alvo e abre novos sinais.",
        )
        out += "</div>"
        out += (
            "<p style='margin:12px 0 0'><a class='link' href='/chart'>📊 Ver gráficos ao vivo com "
            "os indicadores →</a></p>"
        )
        out += self.job_html() + "</section>"
        return out

    def reports_html(self) -> str:
        out = "<div class='section-title'><h2>Relatórios</h2><span class='sub'>como as estratégias "
        out += "se saíram no passado</span></div><section class='card'><div class='actions three'>"
        out += self._form(
            "/action/backtest",
            "📈 " + JOB_LABELS["backtest"],
            cls="ghost",
            desc="Simula o app principal nos últimos 15 anos.",
        )
        out += self._form(
            "/action/compare",
            "🏆 " + JOB_LABELS["compare"],
            cls="ghost",
            desc="Coloca o app contra outras estratégias conhecidas.",
        )
        out += self._form(
            "/action/quant",
            "📐 " + JOB_LABELS["quant"],
            cls="ghost",
            desc="Risco, quedas e cenários das 3 estratégias juntas.",
        )
        out += "</div>"
        links = [
            (self.last_backtest, "Último backtest"),
            (getattr(self, "last_compare", None), "Última comparação"),
            (getattr(self, "last_quant", None), "Última análise quantitativa"),
        ]
        shown = [
            f"<a class='link' href='/reports/{p.name}' target='_blank'>{t} →</a>"
            for p, t in links
            if p
        ]
        if shown:
            out += "<p style='margin:12px 0 0'>" + " · ".join(shown) + "</p>"
        return out + "</section>" + self.backtest_card()

    def scan_html(self) -> str:
        out = ""
        if self.scan_rows:
            out += "<section class='card'><h2>🔍 Análise de agora</h2>" + market_summary(
                self.scan_rows
            )
            out += "<div class='scroll'><table>"
            out += (
                "<thead><tr><th>Ativo</th><th>Tipo</th><th>Score</th><th>Confl.</th><th>Fund. (60%)</th>"
                "<th>Gráfico (40%)</th><th>Sinal</th><th>Preço</th>"
                "<th>Stop</th><th>Alvo</th><th>Motivo</th></tr></thead><tbody>"
            )
            for r in self.scan_rows:
                if r.get("short_signal"):
                    sig = "<span class='pill bad'>VENDA</span>"
                else:
                    sig = "<span class='pill ok'>COMPRA</span>" if r["is_signal"] else "—"
                why = html.escape("; ".join(r.get("reasons", [])[:2]))
                out += (
                    f"<tr><td><a class='link' href='/chart?symbol={html.escape(r['symbol'])}'>"
                    f"{html.escape(r['symbol'])}</a></td>"
                    f"<td>{LABELS_PT[asset_class(r['symbol'])]}</td><td>{r['score']}</td>"
                    f"<td title='{html.escape(', '.join(r.get('confluence_list', [])))}'>"
                    f"{r.get('confluences', '—')}/{r.get('max_confluences', 9)}</td>"
                    f"<td>{_px(r.get('fundamental_score'))}</td><td>{r['technical_score']}</td>"
                    f"<td>{sig}</td>"
                    f"<td>{_px(r['close'])}</td><td>{_px(r.get('stop'))}</td>"
                    f"<td>{_px(r.get('target'))}</td><td class='wrap'>{why}</td></tr>"
                )
            out += "</tbody></table></div><p class='sub'>Analisar não envia ordens. Score = 60% fundamentalista + 40% gráfico; compra só com fundamentos ≥ 50, todos os filtros gráficos e ≥ 5 confluências (de 9,5; fundamentos valem 2+1; MACD, RSI e Bollinger são fracas, 0,5 cada e opcionais). Mais confluências = lote maior. VENDA só com fundamentos ≤ 35 e notícias negativas (o gráfico não decide a venda).</p></section>"
        return out

    def page(self) -> str:
        from autotrader.cli import mode_label
        from autotrader.report import collect_status, dashboard_html
        from autotrader.settings import terms_accepted

        if not terms_accepted(self.base, self.cfg):
            from autotrader.client_pages import terms_page

            return terms_page(self.token)
        lic_st = self.license_status()

        # Never make the page wait for a running cycle: reuse the last snapshot instead.
        if self.lock.acquire(timeout=0.3):
            try:
                status = collect_status(
                    self.engine.journal, self.engine.guard, self.engine.broker, mode_label(self.cfg)
                )
                self._last_status = status
            finally:
                self.lock.release()
        elif self._last_status is not None:
            status = dict(self._last_status)
        else:
            status = {"mode_label": mode_label(self.cfg), "account": {}, "halted": ""}
        status["interactive"] = True
        mom, cry = self.momentum_card(), self.crypto_card()  # fill the cached statuses first
        lic_banner = ""
        if lic_st.enabled and not lic_st.ok:
            lic_banner = (
                f"<div class='card banner'><b>🔑 {html.escape(lic_st.reason.capitalize())}.</b> "
                "Posições abertas seguem protegidas, mas nenhuma operação nova é aberta. "
                "<a class='link' href='/licenca'>Ativar licença →</a></div>"
            )
        elif lic_st.enabled and lic_st.days_left is not None and lic_st.days_left <= 5:
            lic_banner = (
                f"<div class='card banner'>🔑 Sua licença vence em {lic_st.days_left} dia(s). "
                "<a class='link' href='/licenca'>Renovar →</a></div>"
            )
        page = dashboard_html(
            status,
            alert=lic_banner,
            hero=self.hero_html(status),
            actions=self.actions_html() + self.scan_html(),
            strategies=mom + cry,
            reports=self.reports_html(),
        )
        page = page.replace(
            "</form>", f"<input type='hidden' name='token' value='{self.token}'></form>"
        )
        if self.job["state"] == "running":
            page = page.replace("<head>", "<head><meta http-equiv='refresh' content='3'>", 1)
        return page

    # ------------------------------------------------------- client install
    def license_status(self):
        from autotrader import license as lic

        return lic.current(self.base, self.cfg.state_dir)

    def _guards(self):
        out = [self.engine.guard]
        out += [e.guard for e in (self.momentum, self.crypto) if e is not None]
        return out

    def enforce_license(self):
        """No valid licence: stop NEW trades in all three strategies (exits keep running)."""
        from autotrader.license import HALT_PREFIX

        st = self.license_status()
        for g in self._guards():
            mine = g.state.breaker_tripped and g.state.breaker_reason.startswith(HALT_PREFIX)
            if not st.ok and not g.state.breaker_tripped:
                g._trip(f"{HALT_PREFIX}: {st.reason}; renove para abrir novas operações")
                g.save()
            elif st.ok and mine:
                g.reset_breaker()
        return st

    def activate_license(self, text: str):
        from autotrader import license as lic

        st = lic.activate(self.base, text, self.cfg.state_dir)
        with self.lock:
            self.enforce_license()
        return st

    def save_settings(self, form: dict) -> tuple[str, bool]:
        """Settings form -> state files, after a live connection test with the new keys.
        Nothing is written unless every check passes."""
        import os

        from autotrader import settings as S

        choice = form.get("broker", "sim")
        if choice not in S.BROKERS:
            return "Opção de corretora inválida.", False
        if choice == "alpaca_live" and form.get("live_phrase", "").strip() != S.LIVE_PHRASE:
            return f"Para o modo real, digite exatamente {S.LIVE_PHRASE}. Nada foi alterado.", False
        data = S.load(self.base, self.cfg)
        cap = form.get("capital", "").strip().replace(".", "").replace(",", ".")
        if cap:
            try:
                val = float(cap)
            except ValueError:
                return "Capital inválido: use só números, por exemplo 30000.", False
            if val < 100:
                return "O capital mínimo é 100.", False
            data["total_capital"] = val
        new_keys = {
            "ALPACA_API_KEY": form.get("key", "").strip(),
            "ALPACA_SECRET_KEY": form.get("secret", "").strip(),
        }
        saved = S.read_secrets(self.base, self.cfg)
        merged = {k: v or os.environ.get(k) or saved.get(k, "") for k, v in new_keys.items()}
        test = ""
        if choice != "sim":
            if not all(merged.values()):
                return "Cole a Key ID e a Secret Key da Alpaca para usar a corretora.", False
            from autotrader.brokers.alpaca import AlpacaBroker

            old = {k: os.environ.get(k) for k in merged}
            os.environ.update(merged)
            try:
                acct = AlpacaBroker(live=choice == "alpaca_live").get_account()
                test = f" Conexão ok: patrimônio na corretora {acct.equity:,.2f}."
            except Exception as exc:
                for k, v in old.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
                return (
                    f"Não consegui conectar na Alpaca com essas chaves ({exc}). Nada foi alterado.",
                    False,
                )
        if any(new_keys.values()):
            S.write_secrets(self.base, self.cfg, new_keys)
        if choice == "alpaca_live":
            data["live_confirmed"] = S.LIVE_PHRASE
            data["live_confirmed_at"] = datetime.now().isoformat(timespec="seconds")
        else:
            data.pop("live_confirmed", None)
        data["broker"] = choice
        S.save(self.base, self.cfg, data)
        return (
            "Ajustes salvos." + test + " Feche a janela preta do Autotrader e abra de novo "
            "para aplicar.",
            True,
        )

    # --------------------------------------------------------------- safety
    def kill(self) -> None:
        with self.lock:
            self.engine.guard.engage_kill_switch("dashboard")
            for res in self.engine.broker.close_all({}, "kill_switch"):
                self.engine.journal.order(res, None)
            self.engine.journal.event("kill switch engaged from dashboard", "critical")

    def release(self) -> None:
        with self.lock:
            self.engine.guard.release_kill_switch()
            self.engine.journal.event("kill switch released from dashboard", "warning")


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: str | bytes, ctype: str = "text/html; charset=utf-8"):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj), "application/json; charset=utf-8")

        def do_GET(self):  # noqa: N802
            url = urlsplit(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path in ("/", "/index.html"):
                return self._send(200, app.page())
            if url.path == "/termos":
                from autotrader.client_pages import terms_page

                return self._send(200, terms_page(app.token))
            if url.path == "/licenca":
                from autotrader.client_pages import license_page

                m = app.flash.pop("licenca", ("", None))
                return self._send(200, license_page(app.license_status(), app.token, *m))
            if url.path == "/ajustes":
                from autotrader import settings as S
                from autotrader.client_pages import settings_page

                m = app.flash.pop("ajustes", ("", None))
                cur = S.load(app.base, app.cfg)
                hint = S.mask(S.read_secrets(app.base, app.cfg).get("ALPACA_API_KEY"))
                return self._send(200, settings_page(cur, hint, app.token, *m))
            if url.path == "/chart":
                from autotrader.chart_page import chart_html

                syms = app.chart_symbols()
                sym = q.get("symbol", syms[0] if syms else "")
                return self._send(200, chart_html(syms, sym, q.get("interval", "1d")))
            if url.path == "/api/chart":
                try:
                    return self._json(
                        200, app.chart_payload(q.get("symbol", ""), q.get("interval", "1d"))
                    )
                except Exception as exc:
                    return self._json(400, {"error": f"Não foi possível carregar: {exc}"})
            if url.path == "/api/positions":
                try:
                    return self._json(200, app.live_pnl())
                except Exception as exc:
                    return self._json(400, {"error": str(exc)})
            if url.path == "/api/quote":
                try:
                    return self._json(200, app.quote(q.get("symbol", "")))
                except Exception as exc:
                    return self._json(400, {"error": str(exc)})
            if url.path.startswith("/static/"):
                name = Path(unquote(url.path[len("/static/") :])).name
                target = App.STATIC_DIR / name
                if target.suffix == ".js" and target.is_file():
                    return self._send(200, target.read_bytes(), "text/javascript; charset=utf-8")
                return self._send(404, "não encontrado")
            if self.path.startswith("/reports/"):
                name = Path(unquote(self.path[len("/reports/") :])).name  # no path traversal
                target = app.reports_dir / name
                if target.suffix in (".html", ".json") and target.is_file():
                    ctype = (
                        "text/html; charset=utf-8"
                        if target.suffix == ".html"
                        else "application/json"
                    )
                    return self._send(200, target.read_bytes(), ctype)
            return self._send(404, "não encontrado")

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            form = parse_qs(self.rfile.read(length).decode("utf-8"), keep_blank_values=True)
            if form.get("token", [""])[0] != app.token:
                return self._send(403, "token inválido: recarregue a página")
            where = "/"
            if self.path == "/termos":
                if form.get("ok", [""])[0] == "1":
                    from autotrader.settings import accept_terms

                    accept_terms(app.base, app.cfg)
            elif self.path == "/licenca":
                st = app.activate_license(form.get("license", [""])[0])
                app.flash["licenca"] = (
                    (f"Licença ativada até {st.expires}.", True) if st.ok else (st.reason, False)
                )
                where = "/licenca"
            elif self.path == "/ajustes":
                app.flash["ajustes"] = app.save_settings({k: v[0] for k, v in form.items()})
                where = "/ajustes"
            elif self.path == "/kill":
                app.kill()
            elif self.path == "/release":
                app.release()
            elif self.path.startswith("/action/") and self.path[len("/action/") :] in JOB_LABELS:
                app.start_job(self.path[len("/action/") :])
            else:
                return self._send(404, "não encontrado")
            self.send_response(303)
            self.send_header("Location", where)
            self.end_headers()

        def log_message(self, *a):  # keep the console quiet
            return

    return Handler


def serve(cfg: AppConfig, base: Path, source: str, port: int, open_browser: bool = False) -> int:
    app = App(cfg, base, source)
    server = None
    for p in range(port, port + 10):  # pick a free port if the default is taken
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), make_handler(app))
            port = p
            break
        except OSError:
            continue
    if server is None:
        print(f"error: no free port between {port} and {port + 9}")
        return 1
    stop = threading.Event()
    threading.Thread(target=app.scheduler_loop, args=(stop,), daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    print(f"Autotrader aberto em {url}  (feche esta janela para encerrar)")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
    return 0
