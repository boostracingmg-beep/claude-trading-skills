"""Configuration: YAML file + safe defaults. Paper trading is the default."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from autotrader.assets import CRYPTO, asset_class

LIVE_ACK_ENV = "AUTOTRADER_ALLOW_LIVE"
LIVE_ACK_VALUE = "yes-i-accept-the-risk"


class ConfigError(ValueError):
    pass


@dataclass
class StrategyConfig:
    swing_lookback: int = 60
    trend_fast: int = 50
    trend_slow: int = 200
    rsi_period: int = 14
    rsi_min: float = 35.0
    rsi_max: float = 70.0
    atr_period: int = 14
    stop_atr_buffer: float = 0.5
    # 2.618 chosen in an in/out-of-sample test (2026-12-15); was 1.272.
    target_extension: float = 2.618
    min_reward_risk: float = 1.5
    min_score: float = 60.0
    use_fundamentals: bool = True
    # Fundamentals weigh more than the chart: score = w * fundamental + (1 - w) * technical.
    fundamental_weight: float = 0.6
    min_fundamental_score: float = 50.0  # 50 = neutral; below it no buy
    require_fundamentals: bool = True  # no fundamental data -> no trade
    # Forex (guidance from the forex-trading-expert skill): R:R >= 2 and the
    # Ichimoku filter (price above the cloud, Tenkan >= Kijun).
    forex_min_reward_risk: float = 2.0
    forex_ichimoku_filter: bool = True
    # Decision by confluences (max 9; positive fundamentals count double, see strategy.py).
    min_confluences: int = 5
    # Entry trigger: "fib" (pullback, default), "ema_cross" (EMA 12/26) or
    # "sma_cross" (SMA 20/50). Cross modes exit on the opposite cross.
    entry_mode: str = "fib"
    # Count "EMA 12 above EMA 26" as one more confluence (max 10).
    ema_confluence: bool = False
    cross_stop_atr: float = 3.0  # protective stop for cross entries
    # MACD, RSI and Bollinger as WEAK, optional confluences (0.5 each, never a
    # requirement): the confirmation needs only a bullish candle.
    weak_indicators: bool = True  # user choice 2026-12-15 (slightly better out of sample)


@dataclass
class RiskConfig:
    risk_per_trade_pct: float = 1.0
    # Risk per trade = risk_per_trade_pct x multiplier for the number of confluences
    # (highest row <= count). Never above max_risk_per_trade_pct; position, notional
    # and daily limits still apply on top.
    confluence_risk_multipliers: dict = field(
        default_factory=lambda: {5: 0.5, 6: 0.75, 7: 1.0, 8: 1.25, 9: 1.5}
    )
    max_risk_per_trade_pct: float = 2.0
    max_position_pct: float = 15.0
    max_open_positions: int = 6
    max_order_notional: float = 5_000.0
    max_orders_per_day: int = 10
    daily_loss_limit_pct: float = 3.0
    max_drawdown_pct: float = 15.0
    kill_switch_file: str = "state/KILL_SWITCH"
    flatten_on_kill: bool = True


@dataclass
class ExitConfig:
    # Let winners run (in/out-of-sample test 2026-12-15; was 1.0 / 3.0 / 40).
    breakeven_at_r: float = 2.0
    trail_atr_mult: float = 5.0
    max_holding_days: int = 0  # 0 = no time stop


@dataclass
class BrokerConfig:
    name: str = "paper"  # stocks: "paper" or "alpaca"
    crypto: str = "same"  # "same" (use `name`), "paper" or "alpaca"
    forex: str = "paper"  # "paper", "mt5" (free MT5 demo, Windows) or "oanda" (free practice)
    mt5_symbol_suffix: str = ""  # some MT5 brokers name symbols like EURUSD.m or EURUSDm
    mode: str = "paper"  # "paper" or "live"
    live_enabled: bool = False
    paper_starting_cash: float = 100_000.0
    commission_per_share: float = 0.0
    slippage_bps: float = 5.0


@dataclass
class ShortConfig:
    """Short (sell) trades: decided ONLY by fundamentals + news, never by the chart.

    The chart is used only for risk management (ATR stop distance).
    """

    enabled: bool = True
    markets: list = field(default_factory=lambda: ["stock", "forex"])  # no crypto shorts
    max_fundamental: float = 35.0  # fundamental score at or below -> negative (2 points)
    strong_fundamental: float = 20.0  # at or below -> very negative (+1)
    max_news: float = 40.0  # news score at or below -> negative news (1 point)
    strong_news: float = 25.0  # at or below -> very negative news (+1)
    min_headlines: int = 3  # fewer scored headlines -> no news verdict -> no short
    min_confluences: int = 3  # of 5: needs negative fundamentals AND negative news
    stop_atr_mult: float = 2.0  # stop above entry
    reward_risk: float = 2.0  # target below entry
    risk_multipliers: dict = field(default_factory=lambda: {3: 0.5, 4: 0.75, 5: 1.0})


@dataclass
class MomentumModeConfig:
    """Second strategy: monthly momentum portfolio on its own PAPER account.

    Rules in momentum.py. The user chose to run it WITHOUT the fundamentals
    filter (it did better out of sample that way, 2026-12-15).
    """

    enabled: bool = True
    use_fundamentals: bool = False
    capital: float = 10_000.0  # separate simulated account
    top_n: int = 5
    target_vol: float = 0.15
    max_weight: float = 0.25


@dataclass
class AllocationConfig:
    """One capital shared by the 3 strategies (user choice 2026-12-15: 1/3 each).

    Each strategy trades its own slice (sub-account) with its own risk limits, so
    together they never use more than ``total_capital`` (no leverage anywhere).
    The kill switch is shared. Slices are not rebalanced automatically.
    """

    enabled: bool = True
    total_capital: float = 30_000.0
    app: float = 1 / 3
    momentum: float = 1 / 3
    crypto_breakout: float = 1 / 3


@dataclass
class CryptoBreakoutConfig:
    """Third mode: daily 24-day breakout on crypto, LONG AND SHORT, on its own PAPER account.

    The user allowed chart-decided sells for this crypto mode only (2026-12-15);
    other shorts stay fundamentals + news. Rules and tests: cryptobreak.py.
    """

    enabled: bool = True
    symbols: list = field(default_factory=lambda: ["BTC-USD"])  # user: BTC only (2026-12-15)
    capital: float = 10_000.0  # separate simulated account
    lookback: int = 24  # breakout of the prior 24 daily highs / lows
    trend_sma: int = 50  # longs only above the 50-day average, shorts only below
    atr_period: int = 24
    stop_atr: float = 3.0
    target_r: float = 6.0  # target = 6 x the stop distance
    max_hold_days: int = 20
    risk_pct: float = 1.0  # % of this account risked per trade
    max_position_frac: float = 1.0  # no leverage: at most the whole slice in the coin
    shorts: bool = True


@dataclass
class AppConfig:
    universe: list[str] = field(
        default_factory=lambda: [
            "AAPL",
            "MSFT",
            "NVDA",
            "BTC-USD",
            "ETH-USD",
            "EURUSD=X",
            "GBPUSD=X",
        ]
    )
    benchmark: str = "SPY"
    data_dir: str = "state/data"
    state_dir: str = "state"
    journal_path: str = "state/journal.sqlite"
    # Local time (HH:MM) for the automatic daily cycle while the app is open; "" disables.
    auto_run_time: str = ""
    # Continuous cycle while the dashboard is open: live stop/target checks every
    # monitor_interval_min minutes, entries on each market's closed daily bar.
    continuous: bool = True
    monitor_interval_min: int = 5
    # Re-run the backtest after each daily cycle (uses the data just downloaded).
    daily_backtest: bool = True
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    exits: ExitConfig = field(default_factory=ExitConfig)
    broker: BrokerConfig = field(default_factory=BrokerConfig)
    shorts: ShortConfig = field(default_factory=ShortConfig)
    momentum: MomentumModeConfig = field(default_factory=MomentumModeConfig)
    crypto_breakout: CryptoBreakoutConfig = field(default_factory=CryptoBreakoutConfig)
    allocation: AllocationConfig = field(default_factory=AllocationConfig)

    def to_dict(self) -> dict:
        return asdict(self)

    def validate(self) -> None:
        r = self.risk
        if not 0 < r.risk_per_trade_pct <= 5:
            raise ConfigError("risk.risk_per_trade_pct must be in (0, 5]")
        if not r.risk_per_trade_pct <= r.max_risk_per_trade_pct <= 5:
            raise ConfigError(
                "risk.max_risk_per_trade_pct must be between risk_per_trade_pct and 5"
            )
        table = r.confluence_risk_multipliers
        if not isinstance(table, dict) or not table:
            raise ConfigError("risk.confluence_risk_multipliers must map count -> multiplier")
        try:
            r.confluence_risk_multipliers = {int(k): float(v) for k, v in table.items()}
        except (TypeError, ValueError) as exc:
            raise ConfigError("risk.confluence_risk_multipliers: numbers only") from exc
        if any(not 0 < v <= 2 for v in r.confluence_risk_multipliers.values()):
            raise ConfigError("risk.confluence_risk_multipliers values must be in (0, 2]")
        if not 1 <= self.strategy.min_confluences <= 10:
            raise ConfigError("strategy.min_confluences must be between 1 and 10")
        if self.strategy.entry_mode not in ("fib", "ema_cross", "sma_cross"):
            raise ConfigError("strategy.entry_mode must be 'fib', 'ema_cross' or 'sma_cross'")
        if not 0 < r.max_position_pct <= 100:
            raise ConfigError("risk.max_position_pct must be in (0, 100]")
        if r.max_open_positions < 1:
            raise ConfigError("risk.max_open_positions must be >= 1")
        if r.max_order_notional <= 0:
            raise ConfigError("risk.max_order_notional must be > 0")
        if self.broker.name not in ("paper", "alpaca"):
            raise ConfigError("broker.name must be 'paper' or 'alpaca'")
        if self.broker.crypto not in ("same", "paper", "alpaca"):
            raise ConfigError("broker.crypto must be 'same', 'paper' or 'alpaca'")
        if self.broker.forex not in ("paper", "mt5", "oanda"):
            raise ConfigError("broker.forex must be 'paper', 'mt5' or 'oanda'")
        from autotrader.assets import validate_symbol

        for sym in self.universe:
            err = validate_symbol(sym)
            if err:
                raise ConfigError(err)
        if self.broker.mode not in ("paper", "live"):
            raise ConfigError("broker.mode must be 'paper' or 'live'")
        if not 0 <= self.strategy.fundamental_weight <= 1:
            raise ConfigError("strategy.fundamental_weight must be between 0 and 1")
        if self.auto_run_time:
            try:
                hh, mm = (int(x) for x in self.auto_run_time.split(":"))
                assert 0 <= hh < 24 and 0 <= mm < 60
            except (ValueError, AssertionError) as exc:
                raise ConfigError("auto_run_time must be HH:MM, e.g. '19:00'") from exc
        mo = self.momentum
        if not 0 < mo.max_weight <= 0.5 or not 1 <= mo.top_n <= 20:
            raise ConfigError("momentum.max_weight must be in (0, 0.5] and top_n in 1..20")
        if not 0 < mo.target_vol <= 0.5 or mo.capital < 0:
            raise ConfigError("momentum.target_vol must be in (0, 0.5] and capital > 0")
        al = self.allocation
        if al.enabled:
            w = (al.app, al.momentum, al.crypto_breakout)
            if min(w) < 0 or not 0.99 <= sum(w) <= 1.01 or al.total_capital <= 0:
                raise ConfigError("allocation: app + momentum + crypto_breakout must add to 1")
            tot = sum(w)  # normalise so 0.3333 x 3 gives exact thirds
            al.app, al.momentum, al.crypto_breakout = (x / tot for x in w)
            self.broker.paper_starting_cash = al.total_capital * al.app
            self.momentum.capital = al.total_capital * al.momentum
            self.crypto_breakout.capital = al.total_capital * al.crypto_breakout
            self.momentum.enabled = self.momentum.enabled and al.momentum > 0
            self.crypto_breakout.enabled = self.crypto_breakout.enabled and al.crypto_breakout > 0
        cb = self.crypto_breakout
        if not 0 < cb.risk_pct <= 2 or not 0 < cb.max_position_frac <= 1 or cb.capital < 0:
            raise ConfigError("crypto_breakout: risk_pct in (0, 2], max_position_frac in (0, 1]")
        if cb.lookback < 5 or cb.stop_atr <= 0 or cb.target_r <= 0 or cb.max_hold_days < 1:
            raise ConfigError("crypto_breakout: invalid lookback/stop_atr/target_r/max_hold_days")
        if any(asset_class(s) != CRYPTO for s in cb.symbols):
            raise ConfigError("crypto_breakout.symbols must be crypto tickers like BTC-USD")
        sh = self.shorts
        if not set(sh.markets) <= {"stock", "forex"}:
            raise ConfigError("shorts.markets may list only 'stock' and 'forex' (no crypto shorts)")
        try:
            sh.risk_multipliers = {int(k): float(v) for k, v in sh.risk_multipliers.items()}
        except (AttributeError, TypeError, ValueError) as exc:
            raise ConfigError("shorts.risk_multipliers must map count -> multiplier") from exc
        if any(not 0 < v <= 2 for v in sh.risk_multipliers.values()):
            raise ConfigError("shorts.risk_multipliers values must be in (0, 2]")
        if not 3 <= sh.min_confluences <= 5:
            raise ConfigError("shorts.min_confluences must be 3..5 (fundamentals AND news)")
        if sh.stop_atr_mult <= 0 or sh.reward_risk <= 0:
            raise ConfigError("shorts.stop_atr_mult and shorts.reward_risk must be > 0")
        if not 1 <= self.monitor_interval_min <= 60:
            raise ConfigError("monitor_interval_min must be between 1 and 60")
        if not self.universe:
            raise ConfigError("universe must list at least one symbol")


def assert_live_allowed(cfg: AppConfig) -> None:
    """Live trading needs BOTH the config flag and an explicit env acknowledgement."""
    if cfg.broker.mode != "live":
        return
    if not cfg.broker.live_enabled:
        raise ConfigError("broker.mode is 'live' but broker.live_enabled is false")
    if os.environ.get(LIVE_ACK_ENV) != LIVE_ACK_VALUE:
        raise ConfigError(
            f"live trading refused: set {LIVE_ACK_ENV}={LIVE_ACK_VALUE} to confirm you accept "
            "the risk of real-money losses"
        )


def _merge(dc_type, data: dict | None):
    data = data or {}
    known = {f for f in dc_type.__dataclass_fields__}
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"unknown keys for {dc_type.__name__}: {sorted(unknown)}")
    return dc_type(**data)


def load_config(path: str | Path | None) -> AppConfig:
    if path is None:
        cfg = AppConfig()
    else:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        nested = {
            "strategy": StrategyConfig,
            "risk": RiskConfig,
            "exits": ExitConfig,
            "broker": BrokerConfig,
            "shorts": ShortConfig,
            "momentum": MomentumModeConfig,
            "crypto_breakout": CryptoBreakoutConfig,
            "allocation": AllocationConfig,
        }
        kwargs = {}
        for key, value in raw.items():
            if key in nested:
                kwargs[key] = _merge(nested[key], value)
            elif key in AppConfig.__dataclass_fields__:
                kwargs[key] = value
            else:
                raise ConfigError(f"unknown config key: {key}")
        if "universe" in kwargs:
            kwargs["universe"] = [str(s).upper() for s in kwargs["universe"]]
        cfg = AppConfig(**kwargs)
    cfg.validate()
    return cfg
