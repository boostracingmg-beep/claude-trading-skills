"""Compare strategies on every asset of the universe (15 years, real free data).

Contenders, all long-only, one asset at a time, same costs:
  * app_safe        the app's confluence strategy with its real sizing (0.5-1.5% risk)
  * app_allin       the same signals and exits, but ~all capital per trade
                    (comparable with the classic strategies below)
  * app_chart_only  app_allin without fundamentals (chart rules only)
  * the 8 strategies of skills/backtesting-trading-strategies with its default
    parameters (sma_crossover, ema_crossover, rsi_reversal, macd,
    bollinger_bands, breakout, mean_reversion, momentum). Re-implemented here
    vectorized with the same rules; short signals only close a long (the app is
    long-only). Like that skill, they fill at the signal bar's close.
  * buy_hold        buy on the first bar, hold to the end.

Costs: 0.10% commission + 0.05% slippage per side for everyone (the skill's
defaults). Parameters are the published defaults, NOT optimized on this data.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from autotrader.backtest import Backtester
from autotrader.config import AppConfig

COMMISSION = 0.001
SLIPPAGE = 0.0005
CAPITAL = 10_000.0

LABELS = {
    "app_safe": "App: confluências (lote seguro)",
    "app_allin": "App: confluências (capital todo)",
    "app_chart_only": "App: só gráfico (sem fundamentos)",
    "sma_crossover": "Cruzamento SMA 20/50",
    "ema_crossover": "Cruzamento EMA 12/26",
    "rsi_reversal": "Reversão RSI 30/70",
    "macd": "MACD x sinal",
    "bollinger_bands": "Bandas de Bollinger",
    "breakout": "Rompimento 20 dias",
    "mean_reversion": "Reversão à média (z 2)",
    "momentum": "Momentum ROC 14 > 5%",
    "buy_hold": "Comprar e segurar",
    "momentum_12_1": "Momentum 12-1 (nova, 2º modo)",
}
CLASSIC = [
    "sma_crossover",
    "ema_crossover",
    "rsi_reversal",
    "macd",
    "bollinger_bands",
    "breakout",
    "mean_reversion",
    "momentum",
]


# --------------------------------------------------------------- signals
def _cross_up(a: pd.Series, b) -> pd.Series:
    b_prev = b.shift(1) if isinstance(b, pd.Series) else b
    return (a.shift(1) <= b_prev) & (a > b)


def _cross_down(a: pd.Series, b) -> pd.Series:
    b_prev = b.shift(1) if isinstance(b, pd.Series) else b
    return (a.shift(1) >= b_prev) & (a < b)


def _rsi_sma(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.where(delta > 0, 0).rolling(period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(period).mean()
    return 100 - 100 / (1 + gain / loss)


def classic_signals(name: str, df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, int]:
    """(entry, exit, lookback) boolean arrays with the skill's default parameters."""
    c, h, lo = df["close"], df["high"], df["low"]
    if name == "sma_crossover":
        f, s = c.rolling(20).mean(), c.rolling(50).mean()
        entry, exit_, lb = _cross_up(f, s), _cross_down(f, s), 200
    elif name == "ema_crossover":
        f, s = c.ewm(span=12, adjust=False).mean(), c.ewm(span=26, adjust=False).mean()
        entry, exit_, lb = _cross_up(f, s), _cross_down(f, s), 200
    elif name == "rsi_reversal":
        r = _rsi_sma(c)
        up, down = _cross_up(r, 30), _cross_down(r, 70)
        entry, exit_, lb = up, up | down, 14  # long entry also carries exit=True
    elif name == "macd":
        m = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
        sig = m.ewm(span=9, adjust=False).mean()
        up, down = _cross_up(m, sig), _cross_down(m, sig)
        entry, exit_, lb = up, up | down, 35
    elif name == "bollinger_bands":
        mid, sd = c.rolling(20).mean(), c.rolling(20).std()
        lower, upper = mid - 2 * sd, mid + 2 * sd
        long_in = (c.shift(1) >= lower.shift(1)) & (c < lower)
        short_in = (c.shift(1) <= upper.shift(1)) & (c > upper)
        mid_x = ((c.shift(1) < mid.shift(1)) & (c >= mid)) | (
            (c.shift(1) > mid.shift(1)) & (c <= mid)
        )
        entry = long_in
        exit_ = long_in | short_in | (~long_in & ~short_in & mid_x)
        lb = 20
    elif name == "breakout":
        res = h.shift(1).rolling(20).max()
        sup = lo.shift(1).rolling(20).min()
        entry = c > res
        exit_ = ~entry & (c < sup)
        lb = 20
    elif name == "mean_reversion":
        mid, sd = c.rolling(20).mean(), c.rolling(20).std()
        z = (c - mid) / sd
        zp = z.shift(1)
        long_in = (z < -2) & (zp >= -2)
        short_in = (z > 2) & (zp <= 2)
        cross0 = ((zp < 0) & (z >= 0)) | ((zp > 0) & (z <= 0))
        entry = long_in
        exit_ = long_in | short_in | (~long_in & ~short_in & cross0)
        lb = 20
    elif name == "momentum":
        roc = (c - c.shift(13)) / c.shift(13) * 100
        rp = roc.shift(1)
        entry = (rp <= 5) & (roc > 5)
        exit_ = ~entry & (rp >= 0) & (roc < 0)
        lb = 14
    else:
        raise ValueError(name)
    return entry.fillna(False).to_numpy(), exit_.fillna(False).to_numpy(), lb


@dataclass
class Run:
    equity: pd.Series
    trade_returns: list[float]  # fractional return per trade, after costs


def run_classic(name: str, df: pd.DataFrame) -> Run:
    entry, exit_, lb = classic_signals(name, df)
    close = df["close"].to_numpy(dtype=float)
    cash, qty, entry_cost = CAPITAL, 0.0, 0.0
    eq = np.full(len(close), np.nan)
    rets: list[float] = []
    for i in range(lb, len(close)):
        px = close[i]
        if qty > 0 and exit_[i]:
            proceeds = qty * px * (1 - SLIPPAGE) * (1 - COMMISSION)
            rets.append(proceeds / entry_cost - 1)
            cash += proceeds
            qty = 0.0
        if qty == 0 and entry[i]:
            value = cash * 0.95
            qty = value / (px * (1 + SLIPPAGE))
            entry_cost = value * (1 + COMMISSION)
            cash -= entry_cost
        eq[i] = cash + qty * px
    if qty > 0:
        proceeds = qty * close[-1] * (1 - SLIPPAGE) * (1 - COMMISSION)
        rets.append(proceeds / entry_cost - 1)
        eq[-1] = cash + proceeds
    return Run(pd.Series(eq, index=df.index).dropna(), rets)


def run_buy_hold(df: pd.DataFrame, start: int) -> Run:
    close = df["close"].iloc[start:]
    qty = CAPITAL / (close.iloc[0] * (1 + SLIPPAGE) * (1 + COMMISSION))
    eq = close * qty
    final = qty * close.iloc[-1] * (1 - SLIPPAGE) * (1 - COMMISSION)
    eq.iloc[-1] = final
    return Run(eq, [final / CAPITAL - 1])


def app_configs(cfg: AppConfig) -> dict[str, AppConfig]:
    base = copy.deepcopy(cfg)
    base.broker.slippage_bps = (COMMISSION + SLIPPAGE) * 10_000  # same costs per side
    base.broker.commission_per_share = 0.0
    base.broker.paper_starting_cash = CAPITAL
    allin = copy.deepcopy(base)
    allin.risk.risk_per_trade_pct = 5.0
    allin.risk.max_risk_per_trade_pct = 5.0
    allin.risk.confluence_risk_multipliers = {1: 1.0}
    allin.risk.max_position_pct = 95.0
    allin.risk.max_order_notional = 1e15
    allin.risk.max_open_positions = 1
    chart = copy.deepcopy(allin)
    chart.strategy.use_fundamentals = False
    return {"app_safe": base, "app_allin": allin, "app_chart_only": chart}


def run_app(cfg: AppConfig, symbol: str, df: pd.DataFrame, macro) -> Run:
    res = Backtester(cfg, starting_cash=CAPITAL).run({symbol: df}, None, macro=macro)
    rets = [(t.exit_price - t.entry_price) / t.entry_price for t in res.trades]
    return Run(res.equity, rets)


# --------------------------------------------------------------- metrics
def metrics(run: Run, bars_per_year: float) -> dict:
    eq = run.equity.dropna()
    eq = eq[eq > 0]
    if len(eq) < 2:
        return {"trades": len(run.trade_returns)}
    years = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
    total = eq.iloc[-1] / eq.iloc[0] - 1
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1
    r = eq.pct_change().dropna()
    vol = r.std() * math.sqrt(bars_per_year)
    sharpe = (r.mean() * bars_per_year) / vol if vol > 0 else 0.0
    dd = (eq / eq.cummax() - 1).min()
    tr = run.trade_returns
    wins = [x for x in tr if x > 0]
    gl = -sum(x for x in tr if x <= 0)
    return {
        "total_return_pct": round(100 * total, 1),
        "cagr_pct": round(100 * cagr, 2),
        "sharpe": round(float(sharpe), 2),
        "max_drawdown_pct": round(100 * float(dd), 1),
        "trades": len(tr),
        "win_rate_pct": round(100 * len(wins) / len(tr), 1) if tr else None,
        "profit_factor": round(sum(wins) / gl, 2) if gl > 0 else None,
        "years": round(years, 1),
    }


def compare(data: dict[str, pd.DataFrame], cfg: AppConfig, macro=None) -> dict:
    """Run every contender on every symbol. Returns per-asset rows and a ranking."""
    rows = []
    cfgs = app_configs(cfg)
    bt = Backtester(cfg)
    warmup = bt.strategy.warmup
    fund_series = {}
    if cfg.momentum.use_fundamentals:
        fund_series, _missing = bt._fundamental_series(data, macro)
    for sym, df in data.items():
        if len(df) <= warmup + 50:
            continue
        span_years = max((df.index[-1] - df.index[0]).days / 365.25, 1e-9)
        bpy = len(df) / span_years
        runs: dict[str, Run] = {}
        for key, c in cfgs.items():
            runs[key] = run_app(c, sym, df, macro)
        for name in CLASSIC:
            runs[name] = run_classic(name, df)
        runs["buy_hold"] = run_buy_hold(df, warmup)
        from autotrader.momentum import single_asset

        f_one = {sym: fund_series[sym]} if sym in fund_series else {}
        mo = single_asset({sym: df}, f_one, cfg.momentum.use_fundamentals)
        runs["momentum_12_1"] = Run(
            mo.equity[mo.equity.index >= df.index[warmup]], mo.trade_returns
        )
        for key, run in runs.items():
            rows.append({"symbol": sym, "strategy": key, **metrics(run, bpy)})
    return {"rows": rows, "ranking": rank(rows)}


def rank(rows: list[dict]) -> list[dict]:
    out = []
    df = pd.DataFrame(rows)
    if df.empty:
        return out
    bh = df[df.strategy == "buy_hold"].set_index("symbol")["sharpe"]
    for key, g in df.groupby("strategy"):
        g = g.dropna(subset=["sharpe"])
        if g.empty:
            continue
        best = 0
        for _sym, sub in df.groupby("symbol"):
            traded = sub[sub.trades > 0]  # doing nothing is not "winning"
            if traded.empty:
                continue
            top = traded.sort_values("sharpe", ascending=False).iloc[0]["strategy"]
            best += int(top == key)
        beat = sum(1 for _, r in g.iterrows() if r.symbol in bh and r.sharpe > bh[r.symbol])
        out.append(
            {
                "strategy": key,
                "label": LABELS.get(key, key),
                "assets": len(g),
                "median_sharpe": round(float(g.sharpe.median()), 2),
                "median_cagr_pct": round(float(g.cagr_pct.median()), 2),
                "median_max_dd_pct": round(float(g.max_drawdown_pct.median()), 1),
                "median_win_rate_pct": (
                    round(float(g.win_rate_pct.dropna().median()), 1)
                    if g.win_rate_pct.notna().any()
                    else None
                ),
                "median_profit_factor": (
                    round(float(g.profit_factor.dropna().median()), 2)
                    if g.profit_factor.notna().any()
                    else None
                ),
                "trades": int(g.trades.sum()),
                "positive_assets": int((g.cagr_pct > 0).sum()),
                "beats_buy_hold": beat if key != "buy_hold" else None,
                "best_on_assets": best,
            }
        )
    out.sort(key=lambda r: r["median_sharpe"], reverse=True)
    for i, r in enumerate(out, 1):
        r["rank"] = i
    return out


WARNINGS = [
    "Resultado passado não garante lucro futuro.",
    "Parâmetros padrão publicados, sem otimização nestes dados (menos risco de "
    "overfitting, mas o ranking ainda é dentro da amostra).",
    "Viés de sobrevivência: os ativos são os de hoje.",
    "Fundamentos no backtest = só macro (FRED, com atraso de publicação); a nota da "
    "empresa não é point-in-time e fica de fora.",
    "Cripto tem histórico curto (BTC desde 2014, SOL desde 2020): poucas operações.",
    "Forex sem custo de swap (rolagem) e sem alavancagem.",
    "As estratégias clássicas executam no fechamento do sinal; o app executa na "
    "abertura do dia seguinte (mais realista, um pouco pior).",
    "Bandas de Bollinger e reversão à média (z 2) dão o mesmo resultado com os "
    "parâmetros padrão: são a mesma regra escrita de dois jeitos.",
    "Poucas operações (menos de ~30) tornam taxa de acerto e profit factor pouco confiáveis.",
]


def compare_html(out: dict, period: str) -> str:
    from autotrader.report import _page, _table

    rank_rows = [
        {
            "rank": r["rank"],
            "label": r["label"],
            "median_sharpe": r["median_sharpe"],
            "median_cagr_pct": r["median_cagr_pct"],
            "median_max_dd_pct": r["median_max_dd_pct"],
            "median_win_rate_pct": r["median_win_rate_pct"],
            "median_profit_factor": r["median_profit_factor"],
            "trades": r["trades"],
            "pos": f"{r['positive_assets']}/{r['assets']}",
            "beat": "—" if r["beats_buy_hold"] is None else f"{r['beats_buy_hold']}/{r['assets']}",
            "best": r["best_on_assets"],
        }
        for r in out["ranking"]
    ]
    body = "<div class='card banner'><b>Leia antes:</b><ul class='warns'>"
    body += "".join(f"<li>{w}</li>" for w in WARNINGS) + "</ul></div>"
    body += "<section class='card'><h2>Ranking geral (mediana entre os ativos)</h2>"
    body += _table(
        rank_rows,
        [
            ("rank", "#"),
            ("label", "Estratégia"),
            ("median_sharpe", "Sharpe"),
            ("median_cagr_pct", "CAGR %"),
            ("median_max_dd_pct", "DD máx %"),
            ("median_win_rate_pct", "Acerto %"),
            ("median_profit_factor", "Profit factor"),
            ("trades", "Trades"),
            ("pos", "Ativos no lucro"),
            ("beat", "Bate comprar e segurar"),
            ("best", "Melhor em N ativos"),
        ],
        "Sem dados.",
    )
    body += "<p class='sub'>Ordenado pelo Sharpe mediano (retorno ajustado ao risco).</p></section>"
    df = pd.DataFrame(out["rows"])
    best_rows = []
    for sym, g in df.groupby("symbol"):
        g = g.sort_values("sharpe", ascending=False)
        traded = g[g.trades > 0]
        top = traded.iloc[0] if len(traded) else g.iloc[0]
        bh = g[g.strategy == "buy_hold"].iloc[0]
        app = g[g.strategy == "app_allin"].iloc[0]
        best_rows.append(
            {
                "symbol": sym,
                "best": LABELS.get(top.strategy, top.strategy),
                "sharpe": top.sharpe,
                "cagr": top.cagr_pct,
                "app": app.sharpe,
                "bh": bh.sharpe,
                "years": top.years,
            }
        )
    body += "<section class='card'><h2>Vencedora em cada ativo (por Sharpe)</h2>"
    body += _table(
        best_rows,
        [
            ("symbol", "Ativo"),
            ("best", "Melhor estratégia"),
            ("sharpe", "Sharpe"),
            ("cagr", "CAGR %"),
            ("app", "Sharpe do app"),
            ("bh", "Sharpe comprar e segurar"),
            ("years", "Anos"),
        ],
        "Sem dados.",
    )
    body += "</section>"
    for sym, g in df.groupby("symbol"):
        g = g.sort_values("sharpe", ascending=False).copy()
        g["label"] = g.strategy.map(lambda k: LABELS.get(k, k))
        body += f"<section class='card'><h2>{sym}</h2>"
        body += _table(
            g.to_dict("records"),
            [
                ("label", "Estratégia"),
                ("sharpe", "Sharpe"),
                ("cagr_pct", "CAGR %"),
                ("total_return_pct", "Retorno total %"),
                ("max_drawdown_pct", "DD máx %"),
                ("trades", "Trades"),
                ("win_rate_pct", "Acerto %"),
                ("profit_factor", "Profit factor"),
            ],
            "Sem dados.",
        )
        body += "</section>"
    return _page("Comparação de estratégias", period, body, nav=False)
