from datetime import date

from autotrader.config import ExitConfig, RiskConfig
from autotrader.positions import ManagedPosition, evaluate_bar, ratchet_stop
from autotrader.risk import RiskGuard, size_position


def test_size_position_risk_and_caps():
    cfg = RiskConfig(risk_per_trade_pct=1, max_position_pct=50, max_order_notional=1e9)
    assert size_position(100_000, 100, 95, cfg) == 200  # $1000 risk / $5
    cfg.max_order_notional = 5_000
    assert size_position(100_000, 100, 95, cfg) == 50
    assert size_position(100_000, 100, 101, cfg) == 0
    assert size_position(100_000, 100, 95, cfg, buying_power=1_000) == 10


def test_guard_limits(tmp_path):
    cfg = RiskConfig(max_open_positions=1, kill_switch_file=str(tmp_path / "KILL"))
    g = RiskGuard(cfg, tmp_path / "s.json", base_dir=tmp_path)
    g.update_equity(100_000, date(2024, 1, 2))
    assert g.can_open("A", 10, 100, 100_000, set())[0]
    assert not g.can_open("A", 10, 100, 100_000, {"A"})[0]
    assert not g.can_open("B", 10, 100, 100_000, {"A"})[0]
    assert not g.can_open("B", 100, 100, 100_000, set())[0]  # $10k > $5k cap
    g.engage_kill_switch()
    ok, why = g.can_open("B", 10, 100, 100_000, set())
    assert not ok and "kill" in why
    g.release_kill_switch()
    assert g.can_open("B", 10, 100, 100_000, set())[0]


def test_circuit_breaker_trips_and_persists(tmp_path):
    cfg = RiskConfig(daily_loss_limit_pct=3, kill_switch_file=str(tmp_path / "KILL"))
    g = RiskGuard(cfg, tmp_path / "s.json", base_dir=tmp_path)
    g.update_equity(100_000, date(2024, 1, 2))
    g.update_equity(96_000, date(2024, 1, 2))
    assert g.state.breaker_tripped
    g2 = RiskGuard(cfg, tmp_path / "s.json", base_dir=tmp_path)
    assert not g2.can_open("A", 1, 10, 96_000, set())[0]
    g2.reset_breaker()
    assert g2.can_open("A", 1, 10, 96_000, set())[0]


def _pos():
    return ManagedPosition("A", 10, 100.0, "2024-01-02", 95.0, 110.0, 95.0, 100.0)


def test_exit_rules():
    cfg = ExitConfig(max_holding_days=40)
    assert evaluate_bar(_pos(), 94, 96, 93, 95, cfg).reason == "stop_gap"
    d = evaluate_bar(_pos(), 100, 111, 94, 105, cfg)
    assert d.reason == "stop_loss" and d.price == 95.0  # pessimistic: stop first
    d = evaluate_bar(_pos(), 100, 111, 99, 105, cfg)
    assert d.reason == "take_profit" and d.price == 110.0
    p = _pos()
    p.bars_held = 39
    assert evaluate_bar(p, 100, 101, 99, 100, cfg).reason == "time_stop"
    assert not evaluate_bar(_pos(), 100, 101, 99, 100, cfg).exit


def test_stop_only_moves_up():
    cfg = ExitConfig(breakeven_at_r=1.0, trail_atr_mult=3.0)
    p = _pos()
    ratchet_stop(p, 106, atr=1.0, cfg=cfg)
    assert p.stop == 103.0  # trail 106 - 3 beats breakeven 100
    ratchet_stop(p, 101, atr=5.0, cfg=cfg)
    assert p.stop == 103.0


def test_zero_max_holding_days_disables_time_stop():
    from autotrader.config import ExitConfig
    from autotrader.positions import ManagedPosition, evaluate_bar

    pos = ManagedPosition("X", 1, 100.0, "2026-01-01", 90.0, 200.0, 90.0, 100.0, bars_held=500)
    assert not evaluate_bar(pos, 100, 101, 99, 100, ExitConfig(max_holding_days=0)).exit
    assert (
        evaluate_bar(pos, 100, 101, 99, 100, ExitConfig(max_holding_days=40)).reason == "time_stop"
    )
