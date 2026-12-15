from datetime import date, datetime, timezone

import pandas as pd
from autotrader.assets import B3, QTY_STEP, asset_class, validate_symbol
from autotrader.data import YahooProvider
from autotrader.markets import is_open, last_closed_bar


def test_b3_symbols_and_hours():
    assert asset_class("BOVA11.SA") == B3 and asset_class("^BVSP") == B3
    assert QTY_STEP[B3] == 1.0 and validate_symbol("BRL=X") is None
    # 15:00 UTC on a Tuesday = 12:00 in Sao Paulo: open
    assert is_open(B3, datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc))
    assert not is_open(B3, datetime(2026, 12, 15, 22, 0, tzinfo=timezone.utc))
    # before 18:00 local the last closed bar is the previous weekday
    assert last_closed_bar(B3, datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)) == date(
        2026, 12, 14
    )
    assert last_closed_bar(B3, datetime(2026, 12, 15, 22, 0, tzinfo=timezone.utc)) == date(
        2026, 12, 15
    )


def test_b3_prices_converted_to_usd(tmp_path):
    idx = pd.bdate_range("2024-01-01", periods=5)
    brl = pd.DataFrame({"open": 5.0, "high": 5.0, "low": 5.0, "close": 5.0, "volume": 0}, index=idx)
    p = YahooProvider(tmp_path)
    p.history = lambda sym, start=None, end=None, fresh_after=None: brl  # noqa: E731
    df = pd.DataFrame(
        {"open": 100.0, "high": 110.0, "low": 90.0, "close": 105.0, "volume": 1}, index=idx
    )
    out = p._to_usd(df, date(2024, 1, 1), date(2024, 1, 10))
    assert out["close"].iloc[0] == 21.0 and out["high"].iloc[-1] == 22.0


def test_b3_macro_score_uses_brazil_series():
    from autotrader.macro import MacroModel

    class Prov:
        def series(self, sid):
            idx = pd.date_range("2015-01-01", periods=120, freq="MS")
            if sid == "IRSTCI01BRM156N":  # Selic falling -> easing -> positive for stocks
                return pd.Series([14 - i * 0.05 for i in range(120)], index=idx)
            return None

    m = MacroModel(Prov())
    s = m.score_for("BOVA11.SA", date(2024, 6, 1))
    assert s.score is not None and s.score > 50
