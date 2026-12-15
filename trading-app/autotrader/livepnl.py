"""Real-time P/L of open positions: money, %, points (pips for forex) and R."""

from __future__ import annotations

from autotrader.assets import FOREX, LABELS_PT, asset_class

PIP = 0.0001  # USD-quoted pairs only (no JPY pairs in this app)


def position_pnl(pos: dict, price: float | None) -> dict:
    sym = pos["symbol"]
    kind = asset_class(sym)
    entry = float(pos["entry_price"])
    qty = float(pos["qty"])
    short = pos.get("side") == "short"
    sign = -1 if short else 1
    row = {
        "symbol": sym,
        "kind": LABELS_PT[kind],
        "side": "Vendido" if short else "Comprado",
        "qty": qty,
        "entry": entry,
        "stop": pos.get("stop"),
        "target": pos.get("target"),
        "confluences": pos.get("confluences", 0),
        "price": price,
        "pnl": None,
        "pnl_pct": None,
        "points": None,
        "unit": "pips" if kind == FOREX else "pts",
        "r": None,
    }
    if price is None or entry <= 0:
        return row
    diff = sign * (price - entry)  # profit direction: up for longs, down for shorts
    row["pnl"] = round(diff * qty, 2)
    row["pnl_pct"] = round(100 * diff / entry, 2)
    row["points"] = round(diff / PIP, 1) if kind == FOREX else round(diff, 4)
    risk = sign * (entry - float(pos.get("initial_stop") or pos.get("stop") or 0))
    row["r"] = round(diff / risk, 2) if risk > 0 else None
    return row


def live_positions(positions: list[dict], prices: dict[str, float | None], equity=None) -> dict:
    rows = [position_pnl(p, prices.get(p["symbol"])) for p in positions]
    known = [r for r in rows if r["pnl"] is not None]
    total = round(sum(r["pnl"] for r in known), 2)
    cost = sum(r["entry"] * r["qty"] for r in known)
    return {
        "rows": rows,
        "total_pnl": total,
        "total_pct": round(100 * total / cost, 2) if cost else None,
        "equity_pct": round(100 * total / equity, 2) if equity else None,
        "missing": [r["symbol"] for r in rows if r["pnl"] is None],
    }
