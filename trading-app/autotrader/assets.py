"""Asset classes. Symbols use Yahoo Finance tickers (free data for all three).

* Stocks: AAPL, MSFT ...
* Crypto: BTC-USD, ETH-USD ... (USD-quoted, traded 24/7, fractional sizes)
* Forex:  EURUSD=X, GBPUSD=X ... (only pairs quoted in USD, so profit and
  loss are always in dollars; no leverage is used)
* B3 (Brazil): index ETFs such as BOVA11.SA (Ibovespa), SMAL11.SA (small caps),
  DIVO11.SA (dividends). Prices are converted from BRL to USD with BRL=X so the
  whole account stays in dollars. Local paper only (Alpaca has no B3 access).
"""

from __future__ import annotations

STOCK = "stock"
CRYPTO = "crypto"
FOREX = "forex"
B3 = "b3"

LABELS_PT = {STOCK: "Ação", CRYPTO: "Cripto", FOREX: "Forex", B3: "B3"}
QTY_STEP = {STOCK: 1.0, CRYPTO: 0.000001, FOREX: 1.0, B3: 1.0}
BRL_PAIR = "BRL=X"  # Yahoo: BRL per 1 USD


def asset_class(symbol: str) -> str:
    s = symbol.upper()
    if s.endswith("=X"):
        return FOREX
    if s.endswith("-USD"):
        return CRYPTO
    if s.endswith(".SA") or s == "^BVSP":
        return B3
    return STOCK


def validate_symbol(symbol: str) -> str | None:
    """Return an error message for unsupported symbols, else None."""
    s = symbol.upper()
    if s == BRL_PAIR:
        return None  # used only to convert B3 prices to dollars
    if asset_class(s) == FOREX:
        pair = s[:-2]
        if len(pair) != 6 or not pair.isalpha():
            return f"{symbol}: forex must look like EURUSD=X"
        if not pair.endswith("USD"):
            return f"{symbol}: only pairs quoted in USD are supported (e.g. EURUSD=X, GBPUSD=X)"
    return None


def alpaca_symbol(symbol: str) -> str:
    """BTC-USD -> BTC/USD for Alpaca crypto orders; stocks unchanged."""
    return symbol.replace("-", "/") if asset_class(symbol) == CRYPTO else symbol


def from_alpaca_symbol(symbol: str, alpaca_class: str = "") -> str:
    """Alpaca reports crypto positions as BTCUSD or BTC/USD."""
    if alpaca_class == "crypto" or "/" in symbol:
        base = symbol.replace("/", "")
        if base.endswith("USD"):
            return base[:-3] + "-USD"
    return symbol


def oanda_instrument(symbol: str) -> str:
    """EURUSD=X -> EUR_USD."""
    pair = symbol.upper()[:-2]
    return f"{pair[:3]}_{pair[3:]}"


def from_oanda_instrument(instrument: str) -> str:
    return instrument.replace("_", "") + "=X"
