from autotrader.livepnl import live_positions, position_pnl


def _pos(symbol, qty, entry, stop):
    return {
        "symbol": symbol,
        "qty": qty,
        "entry_price": entry,
        "stop": stop,
        "initial_stop": stop,
        "target": entry * 1.1,
    }


def test_stock_pnl_points_and_r():
    r = position_pnl(_pos("AAPL", 10, 100.0, 95.0), 110.0)
    assert r["pnl"] == 100.0 and r["pnl_pct"] == 10.0
    assert r["points"] == 10.0 and r["unit"] == "pts" and r["r"] == 2.0


def test_forex_pips():
    r = position_pnl(_pos("EURUSD=X", 10_000, 1.1000, 1.0950), 1.1025)
    assert r["unit"] == "pips" and r["points"] == 25.0
    assert r["pnl"] == 25.0


def test_totals_and_missing_quote():
    out = live_positions(
        [_pos("AAPL", 10, 100.0, 95.0), _pos("BTC-USD", 0.01, 50_000.0, 48_000.0)],
        {"AAPL": 90.0, "BTC-USD": None},
        equity=10_000,
    )
    assert out["total_pnl"] == -100.0 and out["missing"] == ["BTC-USD"]
    assert out["total_pct"] == -10.0 and out["equity_pct"] == -1.0
