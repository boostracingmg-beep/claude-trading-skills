"""Quantitative analysis of the three strategies and the shared-capital portfolio.

Pure functions on daily equity curves (no network): performance and risk metrics
(Sharpe, Sortino, Calmar, VaR/CVaR, drawdown and its duration), correlation and
risk contribution, stress periods, year-by-year consistency, rolling walk-forward
windows and a block-bootstrap Monte Carlo of the next 12 months.
"""

from __future__ import annotations

import html
import math

import numpy as np
import pandas as pd

DAYS = 365  # calendar-day curves (crypto trades every day; stocks are forward-filled)
STRESS = {
    "Crise 2008 (set/08–mar/09)": ("2008-09-01", "2009-03-31"),
    "Covid (fev–mar/20)": ("2020-02-15", "2020-03-31"),
    "Bear 2022": ("2022-01-01", "2022-12-31"),
    "2025": ("2025-01-01", "2025-12-31"),
    "2026 até hoje": ("2026-01-01", "2026-12-31"),
}


def to_daily(curves: dict[str, pd.Series]) -> pd.DataFrame:
    idx = pd.date_range(
        min(c.dropna().index[0] for c in curves.values()),
        max(c.dropna().index[-1] for c in curves.values()),
        freq="D",
    )
    out = {}
    for k, c in curves.items():
        c = c.dropna()
        c.index = pd.to_datetime(c.index).tz_localize(None).normalize()
        c = c[~c.index.duplicated(keep="last")]
        out[k] = c.reindex(idx).ffill()
    return pd.DataFrame(out)


def combine(eq: pd.DataFrame, weights: dict[str, float], capital: float = 10_000.0) -> pd.Series:
    """Slices rebalanced to ``weights`` at each month end; a strategy with no data yet
    keeps its slice in cash."""
    r = eq.pct_change().fillna(0.0)
    w = np.array([weights[k] for k in eq.columns], float)
    w = w / w.sum()
    sleeves, vals = capital * w, []
    for d, row in zip(r.index, r.to_numpy()):
        sleeves = sleeves * (1 + row)
        vals.append(sleeves.sum())
        if d.is_month_end:
            sleeves = sleeves.sum() * w
    return pd.Series(vals, index=r.index)


def drawdown(eq: pd.Series) -> pd.Series:
    return eq / eq.cummax() - 1


def metrics(eq: pd.Series) -> dict:
    eq = eq.dropna()
    r = eq.pct_change().dropna()
    r = r[r.index >= r.ne(0).idxmax()] if r.ne(0).any() else r  # skip the idle warm-up
    if len(r) < 30:
        return {}
    years = len(r) / DAYS
    growth = float(eq.iloc[-1] / eq.loc[r.index[0] :].iloc[0])
    cagr = growth ** (1 / years) - 1
    vol = r.std() * math.sqrt(DAYS)
    down = r[r < 0].std() * math.sqrt(DAYS)
    dd = drawdown(eq.loc[r.index[0] :])
    under = (dd < 0).astype(int)
    runs = under.groupby((under == 0).cumsum()).sum()
    var95 = -np.percentile(r, 5)
    cvar95 = -r[r <= -var95].mean() if (r <= -var95).any() else var95
    monthly = (1 + r).resample("ME").prod() - 1
    return {
        "inicio": str(r.index[0].date()),
        "anos": round(years, 1),
        "cagr": 100 * cagr,
        "vol": 100 * vol,
        "sharpe": (r.mean() * DAYS) / vol if vol > 0 else 0.0,
        "sortino": (r.mean() * DAYS) / down if down > 0 else 0.0,
        "max_dd": 100 * float(dd.min()),
        "calmar": cagr / abs(float(dd.min())) if dd.min() < 0 else 0.0,
        "dd_dias": int(runs.max()) if len(runs) else 0,
        "var95": 100 * var95,
        "cvar95": 100 * cvar95,
        "assimetria": float(r.skew()),
        "curtose": float(r.kurt()),
        "meses_pos": 100 * float((monthly > 0).mean()),
        "pior_mes": 100 * float(monthly.min()),
        "melhor_mes": 100 * float(monthly.max()),
    }


def yearly(eq: pd.Series) -> pd.Series:
    eq = _active(eq)
    y = eq.resample("YE").last()
    first = eq.iloc[:1]
    y = pd.concat([first, y])
    return (y.pct_change().dropna() * 100).rename(lambda d: d.year)


def rolling_sharpe(eq: pd.Series, years: int = 3) -> pd.Series:
    """Walk-forward view: Sharpe of each 3-year window, stepped every 6 months."""
    r = _active(eq).pct_change().dropna()
    out = {}
    end = r.index[0] + pd.DateOffset(years=years)
    while end <= r.index[-1]:
        w = r[(r.index > end - pd.DateOffset(years=years)) & (r.index <= end)]
        if w.std() > 0:
            out[end.date()] = w.mean() / w.std() * math.sqrt(DAYS)
        end += pd.DateOffset(months=6)
    return pd.Series(out)


def risk_contribution(eq: pd.DataFrame, weights: dict[str, float]) -> dict[str, float]:
    """Share of the portfolio variance that each slice adds (sums to 100%)."""
    r = eq.pct_change().dropna()
    r = r[(r != 0).all(axis=1)] if (r != 0).all(axis=1).any() else r
    cov = r.cov().to_numpy()
    w = np.array([weights[k] for k in eq.columns], float)
    w = w / w.sum()
    port = float(w @ cov @ w)
    if port <= 0:
        return {k: 0.0 for k in eq.columns}
    return {k: 100 * float(w[i] * (cov @ w)[i] / port) for i, k in enumerate(eq.columns)}


def monte_carlo(eq: pd.Series, days: int = 365, n: int = 2000, block: int = 20, seed: int = 7):
    """Block bootstrap of daily returns (keeps short-term clustering)."""
    r = eq.dropna().pct_change().dropna().to_numpy()
    r = r[np.flatnonzero(r)[0] :] if np.any(r) else r
    rng = np.random.default_rng(seed)
    nb = math.ceil(days / block)
    finals, dds = np.empty(n), np.empty(n)
    for k in range(n):
        starts = rng.integers(0, len(r) - block, nb)
        path = np.concatenate([r[s : s + block] for s in starts])[:days]
        curve = np.cumprod(1 + path)
        finals[k] = curve[-1] - 1
        dds[k] = (curve / np.maximum.accumulate(curve) - 1).min()
    pct = lambda a, q: 100 * float(np.percentile(a, q))  # noqa: E731
    return {
        "ret_p5": pct(finals, 5),
        "ret_p50": pct(finals, 50),
        "ret_p95": pct(finals, 95),
        "prob_perda": 100 * float((finals < 0).mean()),
        "dd_p50": pct(dds, 50),
        "dd_p95": pct(dds, 5),  # 95% of paths had a smaller drawdown than this
    }


def _active(eq: pd.Series) -> pd.Series:
    """The curve from its first change on (drops the idle warm-up)."""
    eq = eq.dropna()
    ch = eq.pct_change().fillna(0).ne(0)
    return eq.loc[ch.idxmax() - pd.Timedelta(days=1) :] if ch.any() else eq


def _started(eq: pd.Series, day: str) -> bool:
    a = _active(eq)
    return len(a) > 0 and a.index[0] <= pd.Timestamp(day)


def stress(eq: pd.Series) -> dict[str, float | None]:
    out = {}
    for name, (a, b) in STRESS.items():
        w = eq.dropna()[(eq.dropna().index >= a) & (eq.dropna().index <= b)]
        out[name] = (
            100 * float(w.iloc[-1] / w.iloc[0] - 1) if len(w) > 5 and _started(eq, a) else None
        )
    return out


def analyze(curves: dict[str, pd.Series], weights: dict[str, float]) -> dict:
    eq = to_daily(curves)
    combo = combine(eq, weights)
    allc = {**{k: eq[k] for k in eq.columns}, "Carteira (1/3 cada)": combo}
    r = eq.pct_change()
    active = r[(r != 0).all(axis=1)]
    return {
        "metrics": {k: metrics(v) for k, v in allc.items()},
        "corr": (active if len(active) > 60 else r.dropna()).corr(),
        "risk_contrib": risk_contribution(
            eq[eq.index >= eq.apply(lambda s: s.pct_change().ne(0).idxmax()).max()], weights
        ),
        "yearly": pd.DataFrame({k: yearly(v) for k, v in allc.items()}),
        "rolling": pd.DataFrame({k: rolling_sharpe(v) for k, v in allc.items()}),
        "mc": {k: monte_carlo(v) for k, v in allc.items()},
        "stress": {k: stress(v) for k, v in allc.items()},
    }


# ------------------------------------------------------------------ report
def _f(v, d=2, pct=False):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    s = f"{v:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s + ("%" if pct else "")


def _cls(v):
    return (
        ""
        if v is None or (isinstance(v, float) and math.isnan(v))
        else ("up" if v > 0 else "down" if v < 0 else "")
    )


def report_html(res: dict, period: str) -> str:
    names = list(res["metrics"])
    css = (
        "body{font-family:system-ui,sans-serif;margin:24px;background:#0f1115;color:#e6e6e6}"
        "table{border-collapse:collapse;margin:8px 0 22px;font-size:14px}td,th{border:1px solid #2a2f3a;"
        "padding:5px 9px;text-align:right}th{background:#1a1e27}td:first-child,th:first-child{text-align:left}"
        ".up{color:#3ccf7a}.down{color:#ff6b6b}.sub{color:#9aa3b2;font-size:13px;max-width:900px}"
        "h1{font-size:22px}h2{font-size:17px;margin-top:26px}"
    )
    o = [
        f"<!DOCTYPE html><html lang='pt-BR'><head><meta charset='utf-8'><title>Análise quantitativa</title><style>{css}</style></head><body>"
    ]
    o.append(
        f"<h1>Análise quantitativa: 3 estratégias e a carteira</h1><p class='sub'>{html.escape(period)}</p>"
    )
    rows = [
        ("Início", "inicio", None), ("Anos", "anos", 1), ("CAGR", "cagr", "%"), ("Volatilidade anual", "vol", "%"),
        ("Sharpe", "sharpe", 2), ("Sortino", "sortino", 2), ("Calmar (CAGR / queda máx.)", "calmar", 2),
        ("Queda máxima", "max_dd", "%"), ("Maior tempo abaixo do topo (dias)", "dd_dias", 0),
        ("VaR 95% (perda diária)", "var95", "%"), ("CVaR 95% (média dos piores 5% dias)", "cvar95", "%"),
        ("Meses positivos", "meses_pos", "%"), ("Pior mês", "pior_mes", "%"), ("Melhor mês", "melhor_mes", "%"),
        ("Assimetria", "assimetria", 2), ("Curtose", "curtose", 2),
    ]  # fmt: skip
    o.append(
        "<h2>Desempenho e risco</h2><table><tr><th></th>"
        + "".join(f"<th>{html.escape(n)}</th>" for n in names)
        + "</tr>"
    )
    for label, key, fmt in rows:
        o.append(f"<tr><td>{label}</td>")
        for n in names:
            v = res["metrics"][n].get(key)
            if fmt is None:
                txt, c = html.escape(str(v)), ""
            elif fmt == "%":
                txt, c = (
                    _f(v, 2, True),
                    _cls(v) if key in ("cagr", "pior_mes", "melhor_mes") else "",
                )
            else:
                txt, c = _f(v, fmt), ""
            o.append(f"<td class='{c}'>{txt}</td>")
        o.append("</tr>")
    o.append("</table>")
    corr = res["corr"]
    o.append(
        "<h2>Correlação dos retornos diários</h2><table><tr><th></th>"
        + "".join(f"<th>{html.escape(c)}</th>" for c in corr.columns)
        + "</tr>"
    )
    for i in corr.index:
        o.append(
            f"<tr><td>{html.escape(i)}</td>"
            + "".join(f"<td>{_f(corr.loc[i, c])}</td>" for c in corr.columns)
            + "</tr>"
        )
    o.append(
        "</table><p class='sub'>Perto de 0 = se movem de forma independente (diversifica). Perto de 1 = andam juntas.</p>"
    )
    o.append(
        "<h2>Contribuição de risco na carteira</h2><table><tr><th>Fatia</th><th>Peso</th><th>Parte do risco</th></tr>"
    )
    for k, v in res["risk_contrib"].items():
        o.append(f"<tr><td>{html.escape(k)}</td><td>33%</td><td>{_f(v, 1, True)}</td></tr>")
    o.append(
        "</table><p class='sub'>Com pesos iguais, a fatia mais volátil carrega a maior parte do risco.</p>"
    )
    o.append(
        "<h2>Monte Carlo: próximos 12 meses (2.000 simulações, blocos de 20 dias)</h2><table><tr><th></th><th>Ruim (5%)</th><th>Mediana</th><th>Bom (95%)</th><th>Chance de perder</th><th>Queda típica</th><th>Queda ruim (5%)</th></tr>"
    )
    for n, m in res["mc"].items():
        o.append(
            f"<tr><td>{html.escape(n)}</td><td class='{_cls(m['ret_p5'])}'>{_f(m['ret_p5'], 1, True)}</td>"
            f"<td class='{_cls(m['ret_p50'])}'>{_f(m['ret_p50'], 1, True)}</td><td class='{_cls(m['ret_p95'])}'>{_f(m['ret_p95'], 1, True)}</td>"
            f"<td>{_f(m['prob_perda'], 0, True)}</td><td>{_f(m['dd_p50'], 1, True)}</td><td>{_f(m['dd_p95'], 1, True)}</td></tr>"
        )
    o.append(
        "</table><p class='sub'>Sorteia pedaços do histórico para simular anos possíveis. Supõe que o futuro se parece com o passado, o que não é garantido.</p>"
    )
    o.append(
        "<h2>Cenários de estresse</h2><table><tr><th>Período</th>"
        + "".join(f"<th>{html.escape(n)}</th>" for n in names)
        + "</tr>"
    )
    for p in STRESS:
        o.append(
            f"<tr><td>{html.escape(p)}</td>"
            + "".join(
                f"<td class='{_cls(res['stress'][n][p])}'>{_f(res['stress'][n][p], 1, True)}</td>"
                for n in names
            )
            + "</tr>"
        )
    o.append("</table>")
    y = res["yearly"]
    o.append(
        "<h2>Ano a ano</h2><table><tr><th>Ano</th>"
        + "".join(f"<th>{html.escape(c)}</th>" for c in y.columns)
        + "</tr>"
    )
    for yr in y.index:
        o.append(
            f"<tr><td>{yr}</td>"
            + "".join(
                f"<td class='{_cls(y.loc[yr, c])}'>{_f(y.loc[yr, c], 1, True)}</td>"
                for c in y.columns
            )
            + "</tr>"
        )
    pos = {c: (y[c].dropna() > 0).mean() * 100 for c in y.columns}
    o.append(
        "<tr><td><b>Anos positivos</b></td>"
        + "".join(f"<td><b>{_f(pos[c], 0, True)}</b></td>" for c in y.columns)
        + "</tr></table>"
    )
    ro = res["rolling"]
    o.append(
        "<h2>Walk-forward: Sharpe em janelas de 3 anos (a cada 6 meses)</h2><table><tr><th>Fim da janela</th>"
        + "".join(f"<th>{html.escape(c)}</th>" for c in ro.columns)
        + "</tr>"
    )
    for d in ro.index:
        o.append(
            f"<tr><td>{d}</td>"
            + "".join(
                f"<td class='{_cls(ro.loc[d, c])}'>{_f(ro.loc[d, c])}</td>" for c in ro.columns
            )
            + "</tr>"
        )
    stab = {c: (ro[c].dropna() > 0).mean() * 100 for c in ro.columns}
    o.append(
        "<tr><td><b>Janelas com Sharpe &gt; 0</b></td>"
        + "".join(f"<td><b>{_f(stab[c], 0, True)}</b></td>" for c in ro.columns)
        + "</tr></table>"
    )
    o.append(
        "<p class='sub'>Backtest com custos de 0,15% por lado. App principal: fundamentos no histórico são só macro (FRED). "
        "Lista de ativos de hoje (viés de sobrevivência). Resultado passado não garante resultado futuro.</p></body></html>"
    )
    return "".join(o)
