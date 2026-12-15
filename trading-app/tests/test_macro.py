from datetime import date

import pandas as pd
from autotrader.backtest import Backtester
from autotrader.config import AppConfig, StrategyConfig
from autotrader.fundamentals import combine_fundamentals, make_fundamentals_fn
from autotrader.macro import SERIES, MacroModel, parse_fred_csv, publication_lag
from synthetic import make_ohlcv


def monthly(values, start="2005-01-01"):
    return pd.Series(
        values, index=pd.date_range(start, periods=len(values), freq="MS"), dtype=float
    )


class FakeFred:
    """USD: hiking rates, hot CPI, strong jobs. EUR: cutting rates, weak economy."""

    def __init__(self):
        n = 240
        up = [1 + 0.02 * i for i in range(n)]
        self.data = {
            "FEDFUNDS": monthly([1 + 0.05 * i for i in range(n)]),
            "CPIAUCSL": monthly([100 * 1.05 ** (i / 12) for i in range(n)]),
            "INDPRO": monthly([100 * 1.03 ** (i / 12) for i in range(n)]),
            "UNRATE": monthly([8 - 0.01 * i for i in range(n)]),
            "PAYEMS": monthly([130000 + 250 * i for i in range(n)]),
            "ECBDFR": monthly([5 - 0.02 * i for i in range(n)]),
            "CP0000EZ19M086NEST": monthly([100 * 1.005 ** (i / 12) for i in range(n)]),
            "LRHUTTTTEZM156S": monthly([7 + 0.01 * i for i in range(n)]),
            "GBRCPIALLMINMEI": monthly(up),
        }

    def series(self, sid):
        return self.data.get(sid)


def test_parse_fred_csv_and_lag():
    s = parse_fred_csv(
        "observation_date,CPIAUCSL\n2024-01-01,300.1\n2024-02-01,.\n2024-03-01,301\n"
    )
    assert list(s.values) == [300.1, 301.0]
    assert publication_lag(monthly(range(12))).days == 45


def test_currency_and_pair_scores_follow_the_macro():
    m = MacroModel(FakeFred())
    usd = m.currency_score("USD", date(2020, 6, 1))
    eur = m.currency_score("EUR", date(2020, 6, 1))
    assert usd.score > 60 > 40 > eur.score
    assert set(usd.parts) == {"rate", "cpi", "growth", "labor"}
    assert m.pair_score("EURUSD=X", date(2020, 6, 1)).score < 50  # weak EUR vs strong USD
    assert m.currency_score("JPY", date(2020, 6, 1)).score is None  # no series configured
    # Hiking Fed + hot CPI is bad for crypto liquidity; growth/jobs help stocks.
    assert m.crypto_score(date(2020, 6, 1)).score < 50
    assert m.us_equity_score(date(2020, 6, 1)).score is not None


def test_macro_has_no_lookahead():
    fake = FakeFred()
    m = MacroModel(fake)
    before = m.currency_score("USD", date(2012, 1, 1)).score
    for sid in ("FEDFUNDS", "CPIAUCSL", "INDPRO", "UNRATE", "PAYEMS"):
        s = fake.data[sid]
        s[s.index > pd.Timestamp("2011-11-20")] *= 5  # change data not yet published
    assert MacroModel(fake).currency_score("USD", date(2012, 1, 1)).score == before


def test_combination_rules():
    assert combine_fundamentals("AAPL", 80, 40) == 0.6 * 80 + 0.4 * 40
    assert combine_fundamentals("AAPL", None, 40) == 40
    assert combine_fundamentals("BTC-USD", 99, 40) == 40
    fn = make_fundamentals_fn(MacroModel(FakeFred()), company_fn=lambda s: 90)
    assert fn("EURUSD=X", date(2020, 6, 1)) < 50
    assert fn("AAPL", date(2020, 6, 1)) > 50


def test_every_currency_has_core_series():
    for ccy, ids in SERIES.items():
        if ccy == "BRL":  # B3 equities only (no BRL forex pair): rate + cpi + growth
            assert {"rate", "cpi", "growth"} <= set(ids)
            continue
        assert {"rate", "cpi", "unemployment"} <= set(ids), ccy


def test_backtest_uses_macro_and_reports_missing():
    data = {
        "AAA": make_ohlcv(1500, seed=3, start="2008-01-01"),
        "EURUSD=X": make_ohlcv(1500, seed=4, start="2008-01-01") / 100,
    }
    cfg = AppConfig(universe=list(data), strategy=StrategyConfig(min_score=40))
    res = Backtester(cfg).run(data, macro=MacroModel(FakeFred()))
    assert not any("No fundamental data" in w for w in res.warnings)
    res2 = Backtester(cfg).run(data, macro=None)
    assert any("No fundamental data" in w for w in res2.warnings)
    assert res2.metrics["trades"] == 0  # fundamentals required, none available
