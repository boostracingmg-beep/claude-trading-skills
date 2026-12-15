"""Builds the JSON the live chart page draws: candles + every indicator the strategy uses."""

from __future__ import annotations

import math

import pandas as pd

from autotrader import indicators as ind
from autotrader.assets import FOREX, LABELS_PT, asset_class
from autotrader.config import AppConfig
from autotrader.fibonacci import fib_levels, find_last_swing
from autotrader.strategy import CONFLUENCE_LABELS_PT, ConfluenceStrategy

INTERVALS = {
    # label: (yfinance interval, yfinance period)
    "1d": ("1d", None),
    "1h": ("1h", "730d"),
    "15m": ("15m", "60d"),
}


def _t(ts: pd.Timestamp, intraday: bool):
    """Lightweight Charts time: 'YYYY-MM-DD' for daily bars, UTC seconds for intraday."""
    if intraday:
        return int(pd.Timestamp(ts).timestamp())
    return pd.Timestamp(ts).strftime("%Y-%m-%d")


def _line(series: pd.Series, intraday: bool) -> list[dict]:
    out = []
    for ts, v in series.items():
        if v is not None and not (isinstance(v, float) and math.isnan(v)):
            out.append({"time": _t(ts, intraday), "value": round(float(v), 6)})
    return out


def build_chart_payload(
    symbol: str,
    df: pd.DataFrame,
    cfg: AppConfig,
    interval: str = "1d",
    position: dict | None = None,
    trades: list[dict] | None = None,
    fundamental_score: float | None = None,
    max_bars: int = 600,
) -> dict:
    intraday = interval != "1d"
    scfg = cfg.strategy
    close = df["close"]
    sma_f = ind.sma(close, scfg.trend_fast)
    sma_s = ind.sma(close, scfg.trend_slow)
    rsi = ind.rsi(close, scfg.rsi_period)
    macd = ind.macd(close)
    atr = ind.atr(df, scfg.atr_period)
    view = df.iloc[-max_bars:]
    idx = view.index

    payload: dict = {
        "symbol": symbol,
        "kind": LABELS_PT[asset_class(symbol)],
        "interval": interval,
        "candles": [
            {
                "time": _t(ts, intraday),
                "open": round(float(r.open), 6),
                "high": round(float(r.high), 6),
                "low": round(float(r.low), 6),
                "close": round(float(r.close), 6),
            }
            for ts, r in view.iterrows()
        ],
        "sma_fast": _line(sma_f.reindex(idx), intraday),
        "sma_slow": _line(sma_s.reindex(idx), intraday),
        "rsi": _line(rsi.reindex(idx), intraday),
        "macd": _line(macd["macd"].reindex(idx), intraday),
        "macd_signal": _line(macd["signal"].reindex(idx), intraday),
        "macd_hist": _line(macd["hist"].reindex(idx), intraday),
        "atr": round(float(atr.iloc[-1]), 6) if len(atr.dropna()) else None,
        "labels": {"sma_fast": f"SMA{scfg.trend_fast}", "sma_slow": f"SMA{scfg.trend_slow}"},
        "fib": None,
        "ichimoku": None,
        "position": position,
        "markers": [],
        "analysis": None,
    }

    swing = find_last_swing(df.iloc[:-1], scfg.swing_lookback)
    if swing is not None:
        lv = fib_levels(swing)
        payload["fib"] = {
            "direction": "up" if swing.is_up else "down",
            "levels": [{"ratio": r, "price": round(p, 6)} for r, p in lv.retracements.items()],
            "extensions": [{"ratio": e, "price": round(p, 6)} for e, p in lv.extensions.items()],
            "swing_low": swing.low,
            "swing_high": swing.high,
        }

    if asset_class(symbol) == FOREX:
        ic = ind.ichimoku(df).reindex(idx)
        payload["ichimoku"] = {
            "tenkan": _line(ic["tenkan"], intraday),
            "kijun": _line(ic["kijun"], intraday),
            "cloud_top": _line(ic["cloud_top"], intraday),
            "cloud_bottom": _line(ic["cloud_bottom"], intraday),
        }

    # Entry/exit markers from the journal (daily dates; shown on the daily chart).
    if trades and not intraday:
        first = idx[0].strftime("%Y-%m-%d")
        for t in trades:
            if t.get("symbol") != symbol:
                continue
            if t.get("entry_date", "") >= first:
                payload["markers"].append(
                    {
                        "time": t["entry_date"],
                        "position": "belowBar",
                        "color": "#2dd4bf",
                        "shape": "arrowUp",
                        "text": f"Compra {t['entry_price']:.4g}",
                    }
                )
            if t.get("exit_date") and t["exit_date"] >= first:
                payload["markers"].append(
                    {
                        "time": t["exit_date"],
                        "position": "aboveBar",
                        "color": "#22c55e" if (t.get("pnl") or 0) > 0 else "#ef4444",
                        "shape": "arrowDown",
                        "text": f"Venda ({t.get('reason', '')})",
                    }
                )
        if position and position.get("entry_date", "") >= first:
            payload["markers"].append(
                {
                    "time": position["entry_date"],
                    "position": "belowBar",
                    "color": "#2dd4bf",
                    "shape": "arrowUp",
                    "text": "Compra (aberta)",
                }
            )
        payload["markers"].sort(key=lambda m: m["time"])

    # The strategy's verdict is defined on daily bars only.
    if not intraday:
        a = ConfluenceStrategy(scfg).analyze(symbol, df, fundamental_score=fundamental_score)
        payload["analysis"] = {
            "score": round(a.score, 1),
            "fundamental": fundamental_score,
            "technical": round(a.technical_score, 1),
            "is_signal": a.is_signal,
            "confluences": a.confluences,
            "max_confluences": a.max_confluences,
            "confluence_list": [CONFLUENCE_LABELS_PT[k] for k in a.confluence_list],
            "entry": a.entry,
            "stop": a.stop,
            "target": a.target,
            "reasons": a.reasons,
        }
    return payload
