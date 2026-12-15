"""Live chart page (Portuguese UI) drawn with TradingView Lightweight Charts (Apache-2.0).

Panes: price (candles, SMA fast/slow, Fibonacci retracements + target
extension, Ichimoku for forex, open-position entry/stop/target lines, buy/sell
markers), RSI and MACD. The last candle updates from /api/quote every 15 s and
the full chart reloads every 5 minutes.
"""

from __future__ import annotations

import html
import json

from autotrader.report import CSS

CHART_CSS = """
.toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
select{background:var(--card);color:var(--text);border:1px solid var(--line);border-radius:10px;
padding:10px 12px;font-size:15px}
#chart{height:620px;border-radius:12px;overflow:hidden}@media(max-width:600px){#chart{height:520px}}
.legend{display:flex;flex-wrap:wrap;gap:10px;font-size:12px;color:var(--muted)}
.legend b{font-weight:600}.live{font-variant-numeric:tabular-nums;font-size:22px;font-weight:600}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--up);margin-right:6px;
animation:blink 1.5s infinite}@keyframes blink{50%{opacity:.25}}
"""

JS = r"""
const LC = LightweightCharts;
const sym = document.getElementById('sym'), itv = document.getElementById('itv');
const el = document.getElementById('chart');
let chart, candles, lastBar = null, priceLines = [];
const fmt = v => v == null ? '—' : Number(v).toLocaleString('pt-BR', {maximumFractionDigits: 5});

function build(intraday) {
  if (chart) chart.remove();
  chart = LC.createChart(el, {
    autoSize: true,
    layout: {background: {type: 'solid', color: '#121b2e'}, textColor: '#8a97ad',
             panes: {separatorColor: '#1f2a40'}, attributionLogo: true},
    grid: {vertLines: {color: '#182238'}, horzLines: {color: '#182238'}},
    timeScale: {timeVisible: intraday, borderColor: '#1f2a40'},
    rightPriceScale: {borderColor: '#1f2a40'},
    crosshair: {mode: 0},
  });
  candles = chart.addSeries(LC.CandlestickSeries, {
    upColor: '#22c55e', downColor: '#ef4444', borderVisible: false,
    wickUpColor: '#22c55e', wickDownColor: '#ef4444'});
}

function line(data, color, title, pane = 0, width = 1, style = 0) {
  const s = chart.addSeries(LC.LineSeries, {color, lineWidth: width, lineStyle: style, title,
    priceLineVisible: false, lastValueVisible: !!title, crosshairMarkerVisible: false}, pane);
  s.setData(data);
  return s;
}

function pl(price, color, title, style = 2) {
  if (price == null) return;
  priceLines.push(candles.createPriceLine({price, color, lineWidth: 1, lineStyle: style,
    axisLabelVisible: true, title}));
}

async function load() {
  const s = sym.value, i = itv.value;
  history.replaceState(null, '', `/chart?symbol=${encodeURIComponent(s)}&interval=${i}`);
  document.getElementById('status').textContent = 'Carregando…';
  const r = await fetch(`/api/chart?symbol=${encodeURIComponent(s)}&interval=${i}`);
  const d = await r.json();
  if (!r.ok) { document.getElementById('status').textContent = d.error || 'Erro'; return; }
  build(i !== '1d'); priceLines = [];
  candles.setData(d.candles);
  lastBar = d.candles[d.candles.length - 1];
  line(d.sma_fast, '#f59e0b', d.labels.sma_fast);
  line(d.sma_slow, '#a78bfa', d.labels.sma_slow, 0, 2);
  if (d.ichimoku) {
    line(d.ichimoku.tenkan, '#38bdf8', 'Tenkan');
    line(d.ichimoku.kijun, '#f472b6', 'Kijun');
    line(d.ichimoku.cloud_top, 'rgba(34,197,94,.55)', '', 0, 1, 2);
    line(d.ichimoku.cloud_bottom, 'rgba(239,68,68,.55)', '', 0, 1, 2);
  }
  if (d.fib && d.fib.direction === 'up') {
    for (const l of d.fib.levels) {
      const golden = l.ratio === 0.382 || l.ratio === 0.618;
      pl(l.price, golden ? '#2dd4bf' : '#475569', `Fib ${(l.ratio * 100).toFixed(1)}%`);
    }
    const ext = d.fib.extensions.find(e => e.ratio === 1.272);
    if (ext) pl(ext.price, '#22c55e', 'Alvo Fib 127,2%');
  }
  if (d.position) {
    pl(d.position.entry_price, '#e6ecf5', 'Entrada', 0);
    pl(d.position.stop, '#ef4444', 'Stop', 0);
    pl(d.position.target, '#22c55e', 'Alvo', 0);
  }
  if (d.markers.length) LC.createSeriesMarkers(candles, d.markers);
  // RSI pane
  const rsi = line(d.rsi, '#2dd4bf', 'RSI', 1, 1);
  rsi.createPriceLine({price: 70, color: '#475569', lineWidth: 1, lineStyle: 2, title: '70'});
  rsi.createPriceLine({price: 30, color: '#475569', lineWidth: 1, lineStyle: 2, title: '30'});
  // MACD pane
  const hist = chart.addSeries(LC.HistogramSeries, {priceLineVisible: false, title: 'MACD'}, 2);
  hist.setData(d.macd_hist.map(p => ({...p, color: p.value >= 0 ? 'rgba(34,197,94,.6)' : 'rgba(239,68,68,.6)'})));
  line(d.macd, '#38bdf8', '', 2); line(d.macd_signal, '#f59e0b', '', 2);
  const panes = chart.panes();  // price 60%, RSI 20%, MACD 20%
  if (panes.length === 3) { panes[0].setStretchFactor(3); panes[1].setStretchFactor(1); panes[2].setStretchFactor(1); }
  chart.timeScale().fitContent();
  renderInfo(d);
  document.getElementById('status').textContent = '';
}

function renderInfo(d) {
  const a = d.analysis;
  let h = `<span class='pill'>${d.kind}</span> `;
  if (a) {
    h += a.is_signal ? "<span class='pill ok'>SINAL DE COMPRA</span>" : "<span class='pill'>sem sinal</span>";
    h += ` &nbsp;Score <b>${fmt(a.score)}</b> · Fund. (60%) <b>${fmt(a.fundamental)}</b>` +
         ` · Gráfico (40%) <b>${fmt(a.technical)}</b>` +
         ` · Confluências <b>${a.confluences}/${a.max_confluences}</b>`;
    if (a.confluence_list && a.confluence_list.length)
      h += `<br><span class='sub'>${a.confluence_list.join(' · ')}</span>`;
    if (a.is_signal) h += `<br>Entrada ${fmt(a.entry)} · Stop ${fmt(a.stop)} · Alvo ${fmt(a.target)}`;
    else if (a.reasons.length) h += `<br><span class='sub'>${a.reasons.slice(0, 3).join(' · ')}</span>`;
  } else {
    h += "<span class='sub'>O sinal da estratégia usa o gráfico diário; este período é só para acompanhar.</span>";
  }
  if (d.atr) h += `<br><span class='sub'>ATR ${fmt(d.atr)}</span>`;
  document.getElementById('info').innerHTML = h;
}

async function tick() {
  if (!lastBar || document.hidden) return;  // no network/CPU while the tab is hidden
  try {
    const r = await fetch(`/api/quote?symbol=${encodeURIComponent(sym.value)}`);
    if (!r.ok) return;
    const q = await r.json();
    document.getElementById('price').textContent = fmt(q.price);
    document.getElementById('ptime').textContent = new Date(q.time * 1000).toLocaleTimeString('pt-BR');
    const intraday = itv.value !== '1d';
    let t = intraday ? q.time - (q.time % ({'1h': 3600, '15m': 900}[itv.value])) :
      new Date(q.time * 1000).toISOString().slice(0, 10);
    if (intraday && t < lastBar.time) return;
    if (t === lastBar.time) {
      lastBar = {...lastBar, high: Math.max(lastBar.high, q.price), low: Math.min(lastBar.low, q.price), close: q.price};
    } else if (t > lastBar.time) {
      lastBar = {time: t, open: q.price, high: q.price, low: q.price, close: q.price};
    } else return;
    candles.update(lastBar);
  } catch (e) { /* offline: keep the last chart */ }
}

sym.onchange = itv.onchange = load;
let lastLoad = Date.now();
const reload = () => { lastLoad = Date.now(); load(); };
sym.onchange = itv.onchange = reload;
reload(); setInterval(tick, 15000); setTimeout(tick, 1500);
// Full redraw only every 5 min and only while visible; otherwise just the last candle moves.
setInterval(() => { if (!document.hidden && Date.now() - lastLoad > 300000) reload(); }, 30000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });
"""


def chart_html(symbols: list[str], symbol: str, interval: str) -> str:
    opts = "".join(
        f"<option{' selected' if s == symbol else ''}>{html.escape(s)}</option>" for s in symbols
    )
    ivs = {"1d": "Diário", "1h": "1 hora", "15m": "15 min"}
    iopts = "".join(
        f"<option value='{k}'{' selected' if k == interval else ''}>{v}</option>"
        for k, v in ivs.items()
    )
    return (
        "<!DOCTYPE html><html lang='pt-BR'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Gráficos · Autotrader</title><style>{CSS}{CHART_CSS}</style>"
        "<script src='/static/lightweight-charts.standalone.production.js'></script></head><body>"
        "<header class='wrap'><h1>Gráficos ao vivo</h1>"
        "<div class='sub'>Indicadores da estratégia: SMA, Fibonacci, RSI, MACD, Ichimoku (forex), "
        "stop/alvo e operações</div></header><main class='wrap'>"
        f"<section class='card'><div class='toolbar'><select id='sym'>{opts}</select>"
        f"<select id='itv'>{iopts}</select><span id='status' class='sub'></span></div>"
        "<p style='margin:12px 0 0'><span class='dot'></span><span id='price' class='live'>—</span> "
        "<span class='sub'>às <span id='ptime'>—</span> · atualiza a cada 15 s</span></p>"
        "<p id='info' style='margin:8px 0 0'></p></section>"
        "<section class='card' style='padding:8px'><div id='chart'></div></section>"
        "<section class='card legend'><span><b style='color:#f59e0b'>—</b> SMA rápida</span>"
        "<span><b style='color:#a78bfa'>—</b> SMA lenta</span>"
        "<span><b style='color:#2dd4bf'>- -</b> zona Fibonacci 38,2–61,8%</span>"
        "<span><b style='color:#22c55e'>- -</b> alvo / nuvem Ichimoku</span>"
        "<span><b style='color:#ef4444'>- -</b> stop</span>"
        "<span>▲ compra · ▼ venda</span></section>"
        "<p class='sub wrap'>Gráficos: <a class='link' href='https://www.tradingview.com/' "
        "target='_blank' rel='noopener'>TradingView Lightweight Charts™</a> "
        "© TradingView, Inc. (Apache 2.0). Dados: Yahoo Finance, podem ter atraso.</p>"
        "</main><nav><a href='/'>Painel</a><a href='/chart'>Gráficos</a></nav>"
        f"<script>const SYMBOLS={json.dumps(symbols)};{JS}</script></body></html>"
    )
