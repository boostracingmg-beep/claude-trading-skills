"""Mobile-first HTML pages (Portuguese UI): backtest report and live dashboard.

Style direction (adapted from the design-mobile-apps workflow, built without
the paid Sleek API): calm, precise, trustworthy. Deep navy surfaces, one
accent (teal) for actions, green/red reserved strictly for profit/loss, amber
for warnings. System font stack with tabular numerals for prices. Single
column cards with 16px radius, no heavy shadows, bottom tab bar on phones.
The kill switch is always one tap away and visually distinct.
"""

from __future__ import annotations

import html
import json
from datetime import datetime

import pandas as pd

from autotrader.assets import LABELS_PT, asset_class

CSS = """
:root{--bg:#0b1220;--card:#121b2e;--line:#1f2a40;--text:#e6ecf5;--muted:#8a97ad;
--accent:#2dd4bf;--up:#22c55e;--down:#ef4444;--warn:#f59e0b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;padding-bottom:72px}
header{padding:20px 16px 8px}h1{font-size:20px;margin:0}h2{font-size:16px;margin:0 0 10px}
.sub{color:var(--muted);font-size:13px}.wrap{max-width:960px;margin:0 auto;padding:0 12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px;margin:12px 0}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:10px}
@media(min-width:720px){.grid{grid-template-columns:repeat(4,1fr)}}
.kpi .v{font-size:22px;font-weight:600;font-variant-numeric:tabular-nums}.kpi .l{color:var(--muted);font-size:12px}
.up{color:var(--up)}.down{color:var(--down)}.warn{color:var(--warn)}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:13px}
th,td{text-align:left;white-space:nowrap;padding:8px 6px;border-bottom:1px solid var(--line)}th{color:var(--muted);font-weight:500}
.scroll{overflow-x:auto}.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;
background:#1b2a44;color:var(--muted)}.pill.ok{background:#0f3b2e;color:var(--up)}.pill.bad{background:#3b1616;color:var(--down)}
.banner{border-color:#5a3d0a;background:#20180a;color:#fcd38d}
button.kill{width:100%;padding:14px;border:0;border-radius:12px;background:var(--down);color:#fff;font-size:16px;font-weight:600}
button.release{width:100%;padding:12px;border:1px solid var(--line);border-radius:12px;background:transparent;color:var(--text)}
nav{position:fixed;bottom:0;left:0;right:0;background:#0e1626;border-top:1px solid var(--line);display:flex}
nav a{flex:1;text-align:center;padding:12px 4px;color:var(--muted);text-decoration:none;font-size:12px}
nav a:hover{color:var(--accent)}svg{width:100%;height:auto;display:block}
.actions{display:grid;gap:10px}@media(min-width:720px){.actions{grid-template-columns:repeat(3,1fr)}}
button.action{width:100%;padding:14px;border:0;border-radius:12px;background:var(--accent);color:#04201c;
font-size:15px;font-weight:600;cursor:pointer}button.action:disabled{opacity:.45;cursor:wait}
a.link{color:var(--accent)}form{margin:0}
td.wrap{white-space:normal;min-width:200px}ul.warns{margin:0;padding-left:18px;color:#fcd38d}
"""


def _esc(v) -> str:
    return html.escape("" if v is None else str(v))


def _fmt(v, suffix="", signed=False) -> str:
    if v is None:
        return "—"
    if isinstance(v, (int, float)):
        s = f"{v:+,.2f}" if signed else f"{v:,.2f}"
        return s + suffix
    return _esc(v)


def _cls(v) -> str:
    if not isinstance(v, (int, float)):
        return ""
    return "up" if v > 0 else "down" if v < 0 else ""


def svg_lines(series: dict[str, pd.Series], height: int = 220, width: int = 900) -> str:
    """Tiny dependency-free line chart. First series uses the accent color."""
    series = {k: s.dropna() for k, s in series.items() if s is not None and len(s.dropna()) > 1}
    if not series:
        return "<p class='sub'>Sem dados para o gráfico.</p>"
    lo = min(s.min() for s in series.values())
    hi = max(s.max() for s in series.values())
    span = (hi - lo) or 1.0
    start = min(s.index[0] for s in series.values())
    end = max(s.index[-1] for s in series.values())
    tspan = max((end - start).total_seconds(), 1.0)
    pad = 8
    colors = ["#2dd4bf", "#8a97ad", "#f59e0b"]
    paths, legend = [], []
    for n, (name, s) in enumerate(series.items()):
        step = max(len(s) // 600, 1)
        pts = s.iloc[::step]
        coords = " ".join(
            f"{pad + (width - 2 * pad) * (t - start).total_seconds() / tspan:.1f},"
            f"{pad + (height - 2 * pad) * (1 - (v - lo) / span):.1f}"
            for t, v in pts.items()
        )
        color = colors[n % len(colors)]
        paths.append(f"<polyline fill='none' stroke='{color}' stroke-width='2' points='{coords}'/>")
        legend.append(f"<span style='color:{color}'>■</span> {_esc(name)}")
    return (
        f"<svg viewBox='0 0 {width} {height}' role='img' aria-label='Curva de capital'>"
        + "".join(paths)
        + f"</svg><div class='sub'>{' &nbsp; '.join(legend)} · {start.date()} → {end.date()} · "
        f"min {lo:,.0f} · max {hi:,.0f}</div>"
    )


def _page(title: str, subtitle: str, body: str, nav: bool = True) -> str:
    navbar = (
        "<nav><a href='#painel'>Painel</a><a href='/chart'>Gráficos</a><a href='#posicoes'>Posições</a>"
        "<a href='#sinais'>Sinais</a><a href='#historico'>Histórico</a></nav>"
        if nav
        else ""
    )
    return (
        "<!DOCTYPE html><html lang='pt-BR'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{_esc(title)}</title><style>{CSS}</style></head><body>"
        f"<header class='wrap'><h1>{_esc(title)}</h1><div class='sub'>{_esc(subtitle)}</div></header>"
        f"<main class='wrap'>{body}</main>{navbar}</body></html>"
    )


def _kpis(items: list[tuple[str, object, str, bool]]) -> str:
    cells = "".join(
        f"<div class='kpi'><div class='v {_cls(v) if color else ''}'>{_fmt(v, suf, signed=color)}</div>"
        f"<div class='l'>{_esc(label)}</div></div>"
        for label, v, suf, color in items
    )
    return f"<div class='grid'>{cells}</div>"


def _table(rows: list[dict], cols: list[tuple[str, str]], empty: str) -> str:
    if not rows:
        return f"<p class='sub'>{_esc(empty)}</p>"
    head = "".join(f"<th>{_esc(label)}</th>" for _, label in cols)
    body = ""
    for r in rows:
        tds = ""
        for key, _ in cols:
            v = r.get(key)
            c = _cls(v) if key in ("pnl", "r_multiple", "ret") else ""
            if key in ("why", "message", "reason"):
                c += " wrap"
            tds += f"<td class='{c}'>{_fmt(v) if isinstance(v, float) else _esc(v)}</td>"
        body += f"<tr>{tds}</tr>"
    return f"<div class='scroll'><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def backtest_html(result, symbols: list[str], strategy_name: str) -> str:
    m = result.metrics
    body = "<div class='card banner'><b>Aviso:</b> backtest não garante lucro futuro.<ul class='warns'>"
    body += "".join(f"<li>{_esc(w)}</li>" for w in result.warnings) + "</ul></div>"
    body += (
        "<section id='painel' class='card'><h2>Resultado</h2>"
        + _kpis(
            [
                ("Retorno total", m.get("total_return_pct"), "%", True),
                ("CAGR", m.get("cagr_pct"), "%", True),
                ("CAGR benchmark", m.get("benchmark_cagr_pct"), "%", True),
                ("Drawdown máx.", m.get("max_drawdown_pct"), "%", True),
                ("Sharpe", m.get("sharpe"), "", False),
                ("Operações", m.get("trades"), "", False),
                ("Acerto", m.get("win_rate_pct"), "%", False),
                ("Profit factor", m.get("profit_factor"), "", False),
            ]
        )
        + "</section>"
    )
    body += (
        "<section class='card'><h2>Curva de capital</h2>"
        + svg_lines({"Estratégia": result.equity, "Buy & hold benchmark": result.benchmark})
        + "</section>"
    )
    yr = [{"ano": y, "ret": v} for y, v in result.yearly.items()]
    body += (
        "<section class='card'><h2>Retorno por ano (%)</h2>"
        + _table(yr, [("ano", "Ano"), ("ret", "Retorno %")], "Sem dados.")
        + "</section>"
    )
    body += (
        "<section class='card'><h2>Estabilidade (1ª metade vs 2ª metade)</h2>"
        + _table(
            result.periods,
            [
                ("period", "Período"),
                ("start", "Início"),
                ("end", "Fim"),
                ("cagr_pct", "CAGR %"),
                ("max_drawdown_pct", "DD máx %"),
                ("trades", "Trades"),
                ("win_rate_pct", "Acerto %"),
            ],
            "Sem dados.",
        )
        + "</section>"
    )
    body += (
        "<section class='card'><h2>Resultado por número de confluências</h2>"
        + _table(
            getattr(result, "by_confluence", []),
            [
                ("confluences", "Confluências"),
                ("trades", "Trades"),
                ("win_rate_pct", "Acerto %"),
                ("avg_r", "R médio"),
                ("pnl", "P&L $"),
            ],
            "Sem dados.",
        )
        + "<p class='sub'>Mais confluências = lote maior (dentro dos tetos). "
        "Se as linhas com mais confluências não forem melhores, reduza a tabela no config.</p>"
        + "</section>"
    )
    trades = [t.to_dict() for t in result.trades][-300:][::-1]
    body += (
        "<section id='historico' class='card'><h2>Operações (últimas 300)</h2>"
        + _table(
            trades,
            [
                ("symbol", "Ativo"),
                ("entry_date", "Entrada"),
                ("entry_price", "Preço"),
                ("exit_date", "Saída"),
                ("exit_price", "Preço"),
                ("reason", "Motivo"),
                ("confluences", "Confl."),
                ("pnl", "P&L $"),
                ("r_multiple", "R"),
            ],
            "Nenhuma operação.",
        )
        + "</section>"
    )
    sub = f"{strategy_name} · {', '.join(symbols)} · {m.get('start')} → {m.get('end')}"
    return _page("Backtest", sub, body, nav=False)


LIVE_JS = """
(function(){const t=document.getElementById('livepos');if(!t)return;
const nf=(v,d)=>v==null?'\u2014':Number(v).toLocaleString('pt-BR',{minimumFractionDigits:d,maximumFractionDigits:d});
const sg=(v,d,suf)=>v==null?'\u2014':(v>0?'+':'')+nf(v,d)+(suf||'');
const cl=v=>v==null?'':(v>0?'up':(v<0?'down':''));
function put(el,txt,c){if(!el)return;el.textContent=txt;el.className=c||'';}
async function tick(){if(document.hidden)return;
 try{const r=await fetch('/api/positions',{cache:'no-store'});if(!r.ok)return;const j=await r.json();
 for(const p of j.rows){const tr=t.querySelector('tr[data-s="'+p.symbol+'"]');if(!tr)continue;
  const q=k=>tr.querySelector('[data-k="'+k+'"]');const d=p.unit==='pips'?5:2;
  put(q('price'),nf(p.price,d));put(q('pnl'),sg(p.pnl,2),cl(p.pnl));
  put(q('pnl_pct'),sg(p.pnl_pct,2,'%'),cl(p.pnl_pct));
  put(q('points'),p.points==null?'\u2014':sg(p.points,p.unit==='pips'?1:2)+' '+p.unit,cl(p.points));
  put(q('r'),sg(p.r,2,'R'),cl(p.r));}
 put(document.getElementById('livetotal'),sg(j.total_pnl,2),'v '+cl(j.total_pnl));
 put(document.getElementById('livetotalpct'),j.equity_pct==null?'':sg(j.equity_pct,2,'% do patrim\u00f4nio'),'sub');
 put(document.getElementById('liveupd'),'ao vivo \u00b7 '+new Date().toLocaleTimeString('pt-BR'),'sub');
 }catch(e){}}
tick();setInterval(tick,15000);document.addEventListener('visibilitychange',tick);})();
"""


def _positions_section(status: dict) -> str:
    rows = status.get("positions", [])
    out = "<section id='posicoes' class='card'><h2>Posições abertas</h2>"
    if not rows:
        return out + "<p class='sub'>Nenhuma posição aberta.</p></section>"
    live = bool(status.get("interactive"))
    if live:
        out += (
            "<div class='kpi'><div id='livetotal' class='v'>…</div>"
            "<div class='l'>P/L aberto (atualiza a cada 15 s)</div>"
            "<div id='livetotalpct' class='sub'></div></div>"
        )
    head = ["Ativo", "Tipo", "Lado", "Confl.", "Qtd", "Entrada", "Preço agora", "P/L $", "P/L %"]
    head += ["Pontos/pips", "R", "Stop", "Alvo", "Desde"]
    out += "<div class='scroll'><table id='livepos'><thead><tr>"
    out += "".join(f"<th>{h}</th>" for h in head) + "</tr></thead><tbody>"
    for p in rows:
        sym = _esc(p["symbol"])
        dec = 5 if p.get("kind") == "Forex" else 2

        def px(v, dec=dec):
            return "—" if v is None else f"{v:,.{dec}f}"

        conf = p.get("confluences") or "—"
        cells = [
            f"<td><a class='link' href='/chart?symbol={sym}'>{sym}</a></td>"
            if live
            else f"<td>{sym}</td>",
            f"<td>{_esc(p.get('kind'))}</td>",
            "<td><span class='pill bad'>VENDIDO</span></td>"
            if p.get("side") == "short"
            else "<td><span class='pill ok'>COMPRADO</span></td>",
            f"<td>{_esc(conf)}</td>",
            f"<td>{_esc(p.get('qty'))}</td>",
            f"<td>{px(p.get('entry_price'))}</td>",
        ]
        cells += [
            f"<td data-k='{k}'>{'…' if live else '—'}</td>"
            for k in ("price", "pnl", "pnl_pct", "points", "r")
        ]
        cells += [
            f"<td>{px(p.get('stop'))}</td>",
            f"<td>{px(p.get('target'))}</td>",
            f"<td>{_esc(p.get('entry_date'))}</td>",
        ]
        out += f"<tr data-s='{sym}'>" + "".join(cells) + "</tr>"
    out += "</tbody></table></div><p id='liveupd' class='sub'></p>"
    if live:
        out += f"<script>{LIVE_JS}</script>"
    return out + "</section>"


def dashboard_html(status: dict, extra_top: str = "") -> str:
    acct = status.get("account", {})
    halted = status.get("halted")
    body = ""
    if status.get("mode_label"):
        body += f"<div class='card'><span class='pill ok'>{_esc(status['mode_label'])}</span> "
        body += f"<span class='sub'>Atualizado {_esc(status.get('generated'))}</span></div>"
    body += extra_top
    if halted:
        body += f"<div class='card banner'><b>Operações paradas:</b> {_esc(halted)}</div>"
    body += (
        "<section id='painel' class='card'><h2>Conta</h2>"
        + _kpis(
            [
                ("Patrimônio", acct.get("equity"), "", False),
                ("Caixa", acct.get("cash"), "", False),
                ("P&L realizado", status.get("realized_pnl"), "", True),
                ("Posições abertas", status.get("open_count"), "", False),
            ]
        )
        + "</section>"
    )
    eq = status.get("equity_series")
    if eq is not None and len(eq) > 1:
        body += (
            "<section class='card'><h2>Curva de capital</h2>"
            + svg_lines({"Patrimônio": eq})
            + "</section>"
        )
    body += "<section class='card'><h2>Segurança</h2>"
    if status.get("interactive"):
        if status.get("kill_switch"):
            body += (
                "<p class='warn'>Kill switch LIGADO: nenhuma operação nova.</p>"
                "<form method='post' action='/release'><button class='release'>Desligar kill switch"
                "</button></form>"
            )
        else:
            body += (
                "<form method='post' action='/kill' onsubmit=\"return confirm('Parar tudo e zerar "
                "posições?')\"><button class='kill'>KILL SWITCH: parar e zerar</button></form>"
            )
    else:
        body += (
            f"<p>Kill switch: <b>{'LIGADO' if status.get('kill_switch') else 'desligado'}</b></p>"
        )
    breaker = status.get("breaker") or "ok"
    body += f"<p class='sub'>Circuit breaker: {_esc(breaker)}</p></section>"
    body += _positions_section(status)
    body += (
        "<section id='sinais' class='card'><h2>Últimos sinais</h2>"
        + _table(
            status.get("signals", []),
            [
                ("symbol", "Ativo"),
                ("date", "Data"),
                ("score", "Score"),
                ("conf", "Confl."),
                ("signal", "Sinal"),
                ("entry", "Entrada"),
                ("stop", "Stop"),
                ("target", "Alvo"),
                ("why", "Motivo"),
            ],
            "Sem sinais ainda. Rode `python -m autotrader run`.",
        )
        + "</section>"
    )
    body += (
        "<section id='historico' class='card'><h2>Operações encerradas</h2>"
        + _table(
            status.get("trades", []),
            [
                ("symbol", "Ativo"),
                ("entry_date", "Entrada"),
                ("exit_date", "Saída"),
                ("exit_price", "Preço"),
                ("reason", "Motivo"),
                ("pnl", "P&L $"),
                ("r_multiple", "R"),
            ],
            "Nenhuma operação encerrada.",
        )
        + "</section>"
    )
    body += (
        "<section class='card'><h2>Eventos</h2>"
        + _table(
            status.get("events", []),
            [("ts", "Quando"), ("level", "Nível"), ("message", "Mensagem")],
            "Sem eventos.",
        )
        + "</section>"
    )
    return _page("Autotrader", "Ações EUA, cripto e forex · ciclo automático de trade", body)


def collect_status(journal, guard, broker, mode_label: str) -> dict:
    acct = broker.get_account()
    positions = [
        {**p.to_dict(), "kind": LABELS_PT[asset_class(p.symbol)]}
        for p in journal.load_positions().values()
    ]
    trades = journal.rows("trades", 100)
    shown_trades = trades[:30]
    sigs, seen = [], set()
    for r in journal.rows("signals", 400):
        p = json.loads(r["payload"])
        if p["symbol"] in seen:
            continue  # latest analysis per symbol only
        seen.add(p["symbol"])
        sigs.append(
            {
                "symbol": p["symbol"],
                "date": p["date"],
                "score": p["score"],
                "conf": f"{p.get('confluences', '—')}/{p.get('max_confluences', 9)}",
                "signal": ("VENDA" if p.get("side") == "short" else "COMPRA")
                if p["is_signal"]
                else "—",
                "entry": p.get("entry"),
                "stop": p.get("stop"),
                "target": p.get("target"),
                "why": "; ".join(p.get("reasons", [])[:2]),
            }
        )
    eq_rows = journal.rows("equity", 2000)
    eq = None
    if eq_rows:
        eq = pd.Series({pd.Timestamp(r["ts"][:10]): r["equity"] for r in eq_rows}).sort_index()
    return {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "mode_label": mode_label,
        "account": {"equity": acct.equity, "cash": acct.cash},
        "realized_pnl": round(sum(t["pnl"] for t in trades), 2) if trades else 0.0,
        "open_count": len(positions),
        "positions": positions,
        "trades": shown_trades,
        "signals": sigs,
        "events": [{**e, "ts": e["ts"][:16].replace("T", " ")} for e in journal.rows("events", 15)],
        "kill_switch": guard.kill_switch_engaged(),
        "breaker": guard.state.breaker_reason if guard.state.breaker_tripped else "",
        "halted": "kill switch"
        if guard.kill_switch_engaged()
        else (guard.state.breaker_reason if guard.state.breaker_tripped else ""),
        "equity_series": eq,
    }
