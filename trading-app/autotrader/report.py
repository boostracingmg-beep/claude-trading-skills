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
:root{--bg:#070b14;--bg2:#0c1322;--card:#111a2c;--card2:#16223a;--line:#22304b;--text:#eef2f8;
--muted:#8f9bb3;--accent:#34d3b4;--accent2:#6aa8ff;--gold:#f6c25b;--up:#2ecc71;--down:#ff5d5d;
--warn:#f5a524;--shadow:0 10px 30px rgba(0,0,0,.35);--r:18px}
@media(prefers-color-scheme:light){:root{--bg:#f4f6fb;--bg2:#eef2f9;--card:#fff;--card2:#f7f9fd;
--line:#e3e8f2;--text:#131a2a;--muted:#64708a;--shadow:0 8px 24px rgba(20,35,70,.08)}}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:radial-gradient(1200px 600px at 10% -10%,rgba(52,211,180,.10),transparent),
radial-gradient(900px 500px at 110% 0,rgba(106,168,255,.10),transparent),var(--bg);color:var(--text);
font:15px/1.5 Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;padding-bottom:84px;min-height:100vh}
a{color:inherit}.wrap{max-width:1120px;margin:0 auto;padding:0 16px}
.topbar{position:sticky;top:0;z-index:20;backdrop-filter:blur(12px);background:color-mix(in srgb,var(--bg) 82%,transparent);
border-bottom:1px solid var(--line)}.topbar .wrap{display:flex;align-items:center;gap:12px;height:60px}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:17px;letter-spacing:.2px;text-decoration:none}
.logo{width:30px;height:30px;border-radius:9px;background:linear-gradient(135deg,var(--accent),var(--accent2));
display:grid;place-items:center;color:#06131a;font-weight:800;font-size:15px}
.topnav{display:none;gap:4px;margin-left:18px}.topnav a{padding:8px 12px;border-radius:10px;color:var(--muted);text-decoration:none;font-size:14px}
.topnav a:hover{background:var(--card);color:var(--text)}@media(min-width:900px){.topnav{display:flex}}
.spacer{flex:1}.badge{display:inline-flex;align-items:center;gap:6px;padding:5px 11px;border-radius:999px;font-size:12.5px;font-weight:600;
background:var(--card2);border:1px solid var(--line);color:var(--muted)}.badge.sim{color:var(--accent);border-color:rgba(52,211,180,.35)}
.badge.real{color:var(--down);border-color:rgba(255,93,93,.45)}.dot{width:8px;height:8px;border-radius:50%;background:var(--up);box-shadow:0 0 0 4px rgba(46,204,113,.18)}
.dot.off{background:var(--down);box-shadow:0 0 0 4px rgba(255,93,93,.18)}
header.page{padding:22px 0 6px}h1{font-size:24px;margin:0 0 2px;letter-spacing:-.3px}
h2{font-size:17px;margin:0 0 4px;letter-spacing:-.2px}h3{font-size:15px;margin:0}
.sub{color:var(--muted);font-size:13.5px}.lead{color:var(--muted);margin:0 0 14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:18px;margin:14px 0;box-shadow:var(--shadow)}
.section-title{display:flex;align-items:baseline;justify-content:space-between;gap:10px;margin:28px 0 8px}
.hero{background:linear-gradient(135deg,rgba(52,211,180,.16),rgba(106,168,255,.10) 60%,transparent),var(--card);padding:22px}
.hero .big{font-size:38px;font-weight:750;letter-spacing:-1px;font-variant-numeric:tabular-nums;line-height:1.1}
.hero .row{display:flex;flex-wrap:wrap;gap:8px 18px;align-items:baseline;margin-top:6px}
.chip{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;font-size:13px;font-weight:600;background:var(--card2)}
.chip.up{color:var(--up);background:rgba(46,204,113,.12)}.chip.down{color:var(--down);background:rgba(255,93,93,.12)}
.tiles{display:grid;gap:12px;margin-top:16px}@media(min-width:760px){.tiles{grid-template-columns:repeat(3,1fr)}}
.tile{position:relative;background:var(--card2);border:1px solid var(--line);border-radius:16px;padding:14px 14px 10px;text-decoration:none;
transition:transform .15s,border-color .15s;overflow:hidden}.tile:hover{transform:translateY(-2px);border-color:var(--accent)}
.tile:before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--c,var(--accent))}
.tile .name{font-weight:650}.tile .val{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums;margin-top:4px}
.tile .desc{color:var(--muted);font-size:12.5px;margin-top:2px;min-height:34px}.tile svg{margin-top:6px;height:42px}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:12px}@media(min-width:760px){.grid{grid-template-columns:repeat(4,1fr)}}
.kpi{background:var(--card2);border:1px solid var(--line);border-radius:14px;padding:12px}
.kpi .v{font-size:20px;font-weight:700;font-variant-numeric:tabular-nums}.kpi .l{color:var(--muted);font-size:12.5px}
.up{color:var(--up)}.down{color:var(--down)}.warn{color:var(--warn)}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:13.5px}
th,td{text-align:left;white-space:nowrap;padding:10px 8px;border-bottom:1px solid var(--line)}
th{color:var(--muted);font-weight:500;font-size:12.5px;text-transform:uppercase;letter-spacing:.4px}
tbody tr:hover{background:var(--card2)}.scroll{overflow-x:auto;-webkit-overflow-scrolling:touch}
.pill{display:inline-block;padding:3px 9px;border-radius:999px;font-size:12px;font-weight:600;background:var(--card2);color:var(--muted)}
.pill.ok{background:rgba(46,204,113,.14);color:var(--up)}.pill.bad{background:rgba(255,93,93,.14);color:var(--down)}
.banner{border-color:rgba(245,165,36,.45);background:linear-gradient(0deg,rgba(245,165,36,.10),rgba(245,165,36,.10)),var(--card);color:var(--text)}
.actions{display:grid;gap:12px}@media(min-width:760px){.actions{grid-template-columns:repeat(2,1fr)}}
.actions.three{grid-template-columns:1fr}@media(min-width:760px){.actions.three{grid-template-columns:repeat(3,1fr)}}
button{font:inherit;cursor:pointer}
button.action{width:100%;padding:15px 16px;border:0;border-radius:14px;background:linear-gradient(135deg,var(--accent),#2bb89c);
color:#05211b;font-size:15.5px;font-weight:700;box-shadow:0 6px 18px rgba(52,211,180,.25);text-align:left}
button.action small{display:block;font-weight:500;opacity:.8;font-size:12.5px;margin-top:2px}
button.ghost{width:100%;padding:14px 16px;border:1px solid var(--line);border-radius:14px;background:var(--card2);color:var(--text);
font-weight:650;text-align:left}button.ghost small{display:block;font-weight:400;color:var(--muted);font-size:12.5px;margin-top:2px}
button.ghost:hover{border-color:var(--accent)}button:disabled{opacity:.5;cursor:wait}
button.kill{width:100%;padding:16px;border:0;border-radius:14px;background:linear-gradient(135deg,#ff5d5d,#d93a3a);color:#fff;
font-size:16px;font-weight:700;box-shadow:0 6px 18px rgba(255,93,93,.25)}
button.release{width:100%;padding:14px;border:1px solid var(--line);border-radius:14px;background:transparent;color:var(--text);font-weight:600}
a.link{color:var(--accent);text-decoration:none;font-weight:600}a.link:hover{text-decoration:underline}form{margin:0}
details.more{background:var(--card);border:1px solid var(--line);border-radius:var(--r);margin:12px 0;box-shadow:var(--shadow)}
details.more>summary{list-style:none;cursor:pointer;padding:16px 18px;font-weight:650;display:flex;justify-content:space-between;align-items:center}
details.more>summary::-webkit-details-marker{display:none}details.more>summary:after{content:"+";color:var(--muted);font-size:20px}
details.more[open]>summary:after{content:"–"}details.more>.in{padding:0 18px 16px}details.more .card{box-shadow:none;margin:10px 0}
.welcome{border-color:rgba(106,168,255,.45);background:linear-gradient(135deg,rgba(106,168,255,.14),transparent),var(--card)}
.steps{display:grid;gap:10px;margin:12px 0}@media(min-width:760px){.steps{grid-template-columns:repeat(3,1fr)}}
.step{background:var(--card2);border:1px solid var(--line);border-radius:14px;padding:12px}.step b{display:block;margin-bottom:2px}
.step .n{display:inline-grid;place-items:center;width:24px;height:24px;border-radius:50%;background:var(--accent2);color:#06131a;font-weight:800;font-size:13px;margin-bottom:6px}
.status{display:flex;gap:10px;align-items:center;font-size:14px}
nav.bottom{position:fixed;bottom:0;left:0;right:0;z-index:20;background:color-mix(in srgb,var(--bg2) 92%,transparent);backdrop-filter:blur(12px);
border-top:1px solid var(--line);display:flex}@media(min-width:900px){nav.bottom{display:none}body{padding-bottom:30px}}
nav.bottom a{flex:1;text-align:center;padding:9px 2px 11px;color:var(--muted);text-decoration:none;font-size:11.5px}
nav.bottom a span{display:block;font-size:19px;line-height:1.2}nav.bottom a:hover{color:var(--accent)}
svg{width:100%;height:auto;display:block}td.wrap{white-space:normal;min-width:220px}
ul.warns{margin:0;padding-left:18px;color:var(--warn)}footer{color:var(--muted);font-size:12.5px;text-align:center;padding:24px 16px}
.toast{padding:12px 14px;border-radius:12px;background:var(--card2);border:1px solid var(--line);margin-top:12px}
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


NAV = [
    ("#inicio", "🏠", "Início"),
    ("#estrategias", "🧭", "Estratégias"),
    ("/chart", "📊", "Gráficos"),
    ("#relatorios", "📑", "Relatórios"),
    ("#seguranca", "🛡️", "Segurança"),
    ("/ajustes", "⚙️", "Ajustes"),
]
DISCLAIMER = (
    "Simulação educacional. Resultados passados não garantem resultados futuros. "
    "Não é recomendação de investimento."
)


def _page(title: str, subtitle: str, body: str, nav: bool = True, badge: str = "") -> str:
    links = [
        ("/" + h if h.startswith("#") and title != "Autotrader" else h, i, t) for h, i, t in NAV
    ]
    topnav = "".join(f"<a href='{h}'>{t}</a>" for h, _, t in links) if nav else ""
    bottom = (
        "<nav class='bottom'>"
        + "".join(f"<a href='{h}'><span>{i}</span>{t}</a>" for h, i, t in links)
        + "</nav>"
        if nav
        else ""
    )
    return (
        "<!DOCTYPE html><html lang='pt-BR'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<meta name='theme-color' content='#070b14'>"
        f"<title>{_esc(title)}</title><style>{CSS}</style></head><body>"
        "<div class='topbar'><div class='wrap'><a class='brand' href='/'><span class='logo'>A</span>"
        f"Autotrader</a><div class='topnav'>{topnav}</div><div class='spacer'></div>{badge}</div></div>"
        f"<main class='wrap'><header class='page'><h1>{_esc(title)}</h1>"
        f"<div class='sub'>{_esc(subtitle)}</div></header>{body}</main>"
        f"<footer>{DISCLAIMER}</footer>{bottom}</body></html>"
    )


def sparkline(s: pd.Series | None, color: str = "var(--accent)", height: int = 42) -> str:
    """Tiny line for the strategy tiles (no axes)."""
    if s is None:
        return ""
    s = s.dropna()
    if len(s) < 2:
        return ""
    s = s.iloc[:: max(len(s) // 120, 1)]
    lo, hi = float(s.min()), float(s.max())
    span = (hi - lo) or 1.0
    w = 300
    pts = " ".join(
        f"{w * k / (len(s) - 1):.1f},{2 + (height - 4) * (1 - (float(v) - lo) / span):.1f}"
        for k, v in enumerate(s.to_numpy())
    )
    return (
        f"<svg viewBox='0 0 {w} {height}' preserveAspectRatio='none' aria-hidden='true'>"
        f"<polyline fill='none' stroke='{color}' stroke-width='2' points='{pts}'/></svg>"
    )


def mode_badge(label: str) -> str:
    real = "REAL" in (label or "").upper() and "PAPER" not in (label or "").upper()
    cls, txt = ("real", "Conta real") if real else ("sim", "Simulação")
    return f"<span class='badge {cls}'><span class='dot'></span>{txt}</span>"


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


WELCOME_JS = (
    "(function(){var w=document.getElementById('welcome');if(!w)return;"
    "if(localStorage.getItem('at_welcome')==='1'){w.style.display='none';}"
    "var b=document.getElementById('welcome-ok');if(b)b.onclick=function(){"
    "localStorage.setItem('at_welcome','1');w.style.display='none';};})();"
)


def welcome_html() -> str:
    """First-use card; dismissed for good in this browser."""
    steps = [
        (
            "O app trabalha sozinho",
            "Todo dia ele analisa o mercado, abre e fecha operações nas três estratégias.",
        ),
        (
            "Você acompanha aqui",
            "O valor no topo é o seu capital somado. Toque numa estratégia para ver os detalhes.",
        ),
        (
            "Segurança em um toque",
            "O botão vermelho em Segurança zera tudo e bloqueia novas operações.",
        ),
    ]
    cells = "".join(
        f"<div class='step'><span class='n'>{k}</span><b>{_esc(t)}</b>"
        f"<span class='sub'>{_esc(d)}</span></div>"
        for k, (t, d) in enumerate(steps, 1)
    )
    return (
        "<section id='welcome' class='card welcome'><h2>Bem-vindo ao Autotrader 👋</h2>"
        "<p class='lead'>Começa em modo simulação, com dinheiro fictício. Nada é enviado para "
        f"uma corretora real sem você ligar isso em Ajustes.</p><div class='steps'>{cells}</div>"
        "<button id='welcome-ok' type='button' class='ghost' style='width:auto'>Entendi</button>"
        f"</section><script>{WELCOME_JS}</script>"
    )


def default_hero(status: dict) -> str:
    acct = status.get("account", {})
    eq = acct.get("equity")
    big = "—" if eq is None else f"{eq:,.2f}"
    return (
        "<section class='card hero'><div class='sub'>Seu capital</div>"
        f"<div class='big'>{big}</div><div class='row'><span class='sub'>Caixa "
        f"{_fmt(acct.get('cash'))}</span><span class='sub'>Resultado realizado "
        f"<b class='{_cls(status.get('realized_pnl'))}'>{_fmt(status.get('realized_pnl'), signed=True)}"
        f"</b></span><span class='sub'>{_esc(status.get('open_count', 0))} posição(ões) aberta(s)"
        f"</span></div>{sparkline(status.get('equity_series'))}</section>"
    )


def _more(title: str, inner: str, anchor: str = "", open_: bool = False) -> str:
    aid = f" id='{anchor}'" if anchor else ""
    op = " open" if open_ else ""
    return f"<details class='more'{aid}{op}><summary>{title}</summary><div class='in'>{inner}</div></details>"


def safety_html(status: dict) -> str:
    out = "<section id='seguranca' class='card'><h2>🛡️ Segurança</h2>"
    if status.get("interactive"):
        if status.get("kill_switch"):
            out += (
                "<p class='warn'><b>Botão de emergência LIGADO:</b> nenhuma operação nova até você "
                "liberar.</p><form method='post' action='/release'><button class='release'>"
                "Voltar a operar</button></form>"
            )
        else:
            out += (
                "<form method='post' action='/kill' onsubmit=\"return confirm('Parar tudo e "
                "zerar todas as posições agora?')\"><button class='kill'>⏻ Parar tudo agora"
                "<small style='display:block;font-weight:500;font-size:12.5px;opacity:.9'>"
                "Botão de emergência: zera as posições das 3 estratégias e bloqueia novas "
                "operações</small></button></form>"
            )
    else:
        out += (
            "<p>Botão de emergência: "
            f"<b>{'LIGADO' if status.get('kill_switch') else 'desligado'}</b></p>"
        )
    breaker = status.get("breaker")
    out += (
        "<div class='status' style='margin-top:12px'><span class='dot"
        + (" off" if breaker else "")
        + "'></span><span><b>Trava de perdas:</b> "
        + (_esc(breaker) if breaker else "ok, dentro dos limites")
        + "</span></div><p class='sub'>A trava para de abrir operações sozinha se as perdas "
        "do dia ou a queda desde o pico passarem dos limites do config.</p></section>"
    )
    return out


def dashboard_html(
    status: dict,
    extra_top: str = "",
    *,
    hero: str = "",
    strategies: str = "",
    actions: str = "",
    reports: str = "",
    more: str = "",
    alert: str = "",
) -> str:
    """Product dashboard: capital first, three strategies, simple actions, advanced folded."""
    halted = status.get("halted")
    interactive = bool(status.get("interactive"))
    body = alert + (welcome_html() if interactive else "")
    if halted:
        body += (
            "<div class='card banner'><b>⚠️ Operações paradas:</b> "
            f"{_esc(halted)}. Veja em Segurança.</div>"
        )
    body += f"<div id='inicio'>{hero or default_hero(status)}</div>"
    body += actions + extra_top
    body += (
        "<div id='estrategias' class='section-title'><h2>Estratégias</h2>"
        "<span class='sub'>toque para abrir</span></div>"
        + strategies
        + _more("📋 App principal: posições abertas", _positions_section(status), "est-app", True)
    )
    if reports:
        body += f"<div id='relatorios'>{reports}</div>"
    else:
        body += "<div id='relatorios'></div>"
    body += safety_html(status)
    eq = status.get("equity_series")
    if eq is not None and len(eq) > 1:
        more = _more("📈 Curva de capital do app principal", svg_lines({"Patrimônio": eq})) + more
    more += _more(
        "🔔 Últimos sinais do app principal",
        "<section id='sinais'>"
        + _table(
            status.get("signals", []),
            [
                ("symbol", "Ativo"),
                ("date", "Data"),
                ("score", "Nota"),
                ("conf", "Confl."),
                ("signal", "Sinal"),
                ("entry", "Entrada"),
                ("stop", "Stop"),
                ("target", "Alvo"),
                ("why", "Motivo"),
            ],
            "Sem sinais ainda. Toque em “Analisar mercado agora”.",
        )
        + "</section>",
    )
    more += _more(
        "✅ Operações encerradas",
        "<section id='historico'>"
        + _table(
            status.get("trades", []),
            [
                ("symbol", "Ativo"),
                ("entry_date", "Entrada"),
                ("exit_date", "Saída"),
                ("exit_price", "Preço"),
                ("reason", "Motivo"),
                ("pnl", "Resultado $"),
                ("r_multiple", "R"),
            ],
            "Nenhuma operação encerrada.",
        )
        + "</section>",
    )
    more += _more(
        "🧾 Registro de eventos",
        _table(
            status.get("events", []),
            [("ts", "Quando"), ("level", "Nível"), ("message", "Mensagem")],
            "Sem eventos.",
        ),
    )
    body += "<div class='section-title'><h2>Detalhes</h2><span class='sub'>para quem quer ver tudo</span></div>"
    body += more
    if status.get("generated"):
        body += (
            f"<p class='sub' style='text-align:center'>Atualizado {_esc(status['generated'])}</p>"
        )
    return _page(
        "Autotrader",
        "Seu robô de investimentos: ações, ETFs, B3 e cripto",
        body,
        badge=mode_badge(status.get("mode_label", "")),
    )


def equity_series(journal) -> pd.Series | None:
    rows = journal.rows("equity", 2000)
    if not rows:
        return None
    return pd.Series({pd.Timestamp(r["ts"][:10]): r["equity"] for r in rows}).sort_index()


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
    eq = equity_series(journal)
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
