"""Adversarial single-engine, Stage-A-only, FSM, Reality Gap, and signal tests (v3.3-p2a)."""

from __future__ import annotations

import ast
import math
import random
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.domain import calendar as cal
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import total_return as tr
from app.domain.bars import Bar


def _make_nyse_dates(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cal.is_nyse_trading_day(cur):
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _make_series(
    dates: list[str],
    *,
    seed: int = 1,
    start_px: float = 100.0,
    drift: float = 0.0006,
    vol: float = 0.012,
) -> list[Bar]:
    rng = random.Random(seed)
    px = start_px
    bars: list[Bar] = []
    for d in dates:
        o = px * (1.0 + rng.gauss(0.0, vol * 0.25))
        c = max(1.0, px * math.exp(drift + rng.gauss(0.0, vol)))
        hi = max(o, c) * (1.0 + abs(rng.gauss(0.0, 0.004)) + 0.002)
        lo = max(0.5, min(o, c) * (1.0 - abs(rng.gauss(0.0, 0.004)) - 0.002))
        bars.append(Bar(d, o, hi, lo, c, 1_000_000.0))
        px = c
    return bars


def _us3m_for(dates: list[str], rate: float = 4.5) -> list[tuple[str, float]]:
    return [(d, rate) for d in dates]


def test_domain_modules_are_pure_stdlib_and_decisions_never_read_stage_b():
    """Static AST boundary proof (I-5b):
    1) `strategy_primitives.py` & `strategy_engine.py` import zero Pydantic/pandas/numpy/I/O.
    2) No decision/FSM/stop/sizing function in `strategy_engine.py` ever reads `equity_b`,
       `r_stage_b`, or cost attributes.
    """
    domain_dir = Path(__file__).resolve().parents[1] / "app" / "domain"
    forbidden_mods = {"pydantic", "pandas", "numpy", "sqlite3", "httpx", "fastapi", "os", "pathlib"}

    for fname in ("strategy_spec.py", "strategy_primitives.py", "strategy_engine.py"):
        tree = ast.parse((domain_dir / fname).read_text(encoding="utf-8"))
        found: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in forbidden_mods:
                        found.add(top)
                    else:
                        pass
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in forbidden_mods:
                    found.add(top)
                else:
                    pass
            else:
                pass
        assert found == set(), f"Forbidden import(s) {found} in {fname}"

    eng_tree = ast.parse((domain_dir / "strategy_engine.py").read_text(encoding="utf-8"))
    decision_fns = {
        "_update_stops_before_signals",
        "_compute_sized_weights",
        "_apply_stop_mask_and_emit_episode",
        "_select_active_legs",
        "_run_core_engine",
        "HysteresisFSM",
    }
    stage_b_attrs = {
        "equity_b",
        "r_stage_b",
        "cost_commission",
        "cost_spread",
        "cost_slippage",
        "total_cost_commission",
        "total_cost_spread",
        "total_cost_slippage",
    }
    for node in ast.walk(eng_tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in decision_fns:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Attribute) and sub.attr in stage_b_attrs:
                    pytest.fail(f"Stage-B attribute `{sub.attr}` referenced inside `{node.name}`")
                elif isinstance(sub, ast.Name) and sub.id in stage_b_attrs:
                    pytest.fail(
                        f"Stage-B name `{sub.id}` referenced inside decision unit `{node.name}`"
                    )
                else:
                    pass
        else:
            pass


def test_single_engine_parity_i5a_and_cost_invariance_i5b_and_replay_i3a():
    """Locks I-5a (simulate_portfolio_returns parity), I-5b (0 vs 500 bps identical targets),
    and I-3a (evaluate_strategy_signal(as_of) == full replay truncated at as_of)."""
    dates = _make_nyse_dates(date(2025, 1, 2), 90)
    bars_a = _make_series(dates, seed=10, start_px=100.0)
    bars_b = _make_series(dates, seed=20, start_px=50.0)
    divs = {"ETF_A": {dates[40]: 1.25}, "ETF_B": {dates[55]: 0.60}}
    cov = {
        "ETF_A": tr.DividendCoverageWindow(dates[0], dates[-1]),
        "ETF_B": tr.DividendCoverageWindow(dates[0], dates[-1]),
    }
    bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars_a, "ETF_B": bars_b},
        dividends_by_symbol=divs,
        coverage_by_symbol=cov,
        us3m_fixings=_us3m_for(dates, 4.25),
    )

    def _spec_with_bps(bps: float) -> sp.StrategySpec:
        return sp.parse_strategy_spec(
            {
                "schema_version": "strategy/1",
                "name": "合成双标的测试策略",
                "objective_enum": "risk_adjusted",
                "return_basis": "total_return",
                "universe": {"symbols": ["ETF_A", "ETF_B"]},
                "regime": {
                    "mode": "signal",
                    "signal": {
                        "type": "primitive",
                        "kind": "close_above_sma",
                        "symbol": "ETF_A",
                        "window": 10,
                    },
                    "exposure_ladder": [0.20, 1.00],
                },
                "hysteresis": {"persist_days": 2, "min_hold_days": 3, "cooldown_days": 2},
                "sizing": {"mode": "equal_weight", "max_single_weight": 0.45},
                "stops": {"mode": "atr_trail", "atr_window": 10, "k_atr": 2.5},
                "execution": {
                    "fill_convention": "next_open",
                    "cash_yield": "US3M",
                    "commission_bps": bps,
                    "spread_bps": bps,
                    "slippage_bps": bps,
                },
            }
        )

    spec_0 = _spec_with_bps(0.0)
    spec_500 = _spec_with_bps(500.0)
    res_0 = eng.run_strategy_backtest(spec_0, bundle)
    res_500 = eng.run_strategy_backtest(spec_500, bundle)

    # I-5b: 0 bps vs 500 bps produce byte-identical decisions, targets, and Stage A equity!
    assert [d.decision for d in res_0.days] == [d.decision for d in res_500.days]
    assert [repr(d.equity_a) for d in res_0.days] == [repr(d.equity_a) for d in res_500.days]
    assert res_500.days[-1].equity_b < res_0.days[-1].equity_b

    # I-5a: standalone simulate_portfolio_returns(engine.targets) == engine accounting byte-for-byte
    eval_dates = [d.date for d in res_500.days]
    targets = [d.decision.target_weights for d in res_500.days]
    bars_map = {
        "ETF_A": {b.date: b for b in bars_a},
        "ETF_B": {b.date: b for b in bars_b},
    }
    standalone = tr.simulate_portfolio_returns(
        eval_dates,
        bars_map,
        divs,
        targets,
        fill_convention="next_open",
        cash_yield="US3M",
        costs=tr.CostAssumptions(commission_bps=500.0, spread_bps=500.0, slippage_bps=500.0),
        us3m_fixings=bundle.us3m_fixings,
        coverage_by_symbol=cov,
        symbols=spec_500.universe.symbols,
        required_return_basis="total_return",
    )
    for eng_d, st_d in zip(res_500.days, standalone.days, strict=True):
        assert repr(eng_d.r_stage_a) == repr(st_d.r_stage_a)
        assert repr(eng_d.r_stage_b) == repr(st_d.r_stage_b)
        assert repr(eng_d.equity_a) == repr(st_d.equity_a)
        assert repr(eng_d.equity_b) == repr(st_d.equity_b)
        assert repr(eng_d.turnover) == repr(st_d.turnover)
        assert eng_d.close_weights == st_d.close_weights

    # I-3a: evaluate_strategy_signal(as_of=d_mid) == full replay decision at d_mid byte-for-byte
    mid_idx = len(res_0.days) // 2
    mid_date = res_0.days[mid_idx].date
    sig_mid = eng.evaluate_strategy_signal(spec_0, bundle, as_of=mid_date)
    full_dec_mid = res_0.days[mid_idx].decision
    assert sig_mid.complete is True
    assert sig_mid.data_as_of == full_dec_mid.data_as_of
    assert sig_mid.signal_for_session == full_dec_mid.signal_for_session
    assert sig_mid.sleeve_exposure == full_dec_mid.sleeve_exposure
    assert sig_mid.prev_sleeve_exposure == full_dec_mid.prev_sleeve_exposure
    assert sig_mid.legs == full_dec_mid.legs


def test_fixed_dd_stop_ignores_stage_b_and_resets_episode_peak_on_reentry():
    """Proves two critical `fixed_dd_stop` invariants:
    1) Stage B equity breaching -10% due to high friction while Stage A stays above -10%
       MUST NOT trigger any stop.
    2) When Stage A DOES breach -10%, stop triggers, cooldown holds 0.0 while US3M accrues,
       and re-entry resets episode peak to current `equity_a` (never permanently locked out).
    """
    dates = _make_nyse_dates(date(2025, 1, 2), 35)
    # Part 1: Oscillating prices with small drawdowns (< 5%) and huge 400 bps friction
    # so Stage B loses > 15% while Stage A stays within -5%.
    bars_osc: list[Bar] = []
    px = 100.0
    for i, d in enumerate(dates):
        # Alternate slightly above/below 3-day SMA to generate heavy turnover
        mult = 1.02 if i % 2 == 0 else 0.985
        c = px * mult
        o = (px + c) / 2.0
        bars_osc.append(Bar(d, o, max(o, c) + 0.5, min(o, c) - 0.5, c, 1e6))
        px = c

    cov = {"ETF_A": tr.DividendCoverageWindow(dates[0], dates[-1])}
    bundle_osc = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars_osc},
        dividends_by_symbol={"ETF_A": {}},
        coverage_by_symbol=cov,
        us3m_fixings=_us3m_for(dates, 4.0),
    )
    spec_hi_cost = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "高费率不触发回撤止损校验",
            "objective_enum": "drawdown",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_A"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "ETF_A",
                    "window": 3,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 2},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "fixed_dd_stop", "dd_threshold_pct": 10},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "US3M",
                "commission_bps": 400.0,
                "spread_bps": 0.0,
                "slippage_bps": 0.0,
            },
        }
    )
    res_osc = eng.run_strategy_backtest(spec_hi_cost, bundle_osc)
    assert min(d.equity_b for d in res_osc.days) < 0.80  # Stage B crashed >20%
    assert min(d.equity_a for d in res_osc.days) > 0.92  # Stage A stayed well above -10%
    for d in res_osc.days:
        assert d.decision.legs[0].state.code != "flat_stopped_dd"
        assert d.decision.legs[0].reference_stop is None  # fixed_dd_stop never in leg ref_stop!

    # Part 2: Real Stage A crash (-12%) triggers fixed_dd_stop -> 2-day cooldown -> re-entry
    # resets episode peak so stable flat prices afterwards do NOT immediately re-stop!
    closes_crash = (
        [100.0] * 5  # warmup & initial signal ON (close > sma via rising tail)
        + [102.0, 104.0, 106.0]  # enter & peak at 106
        + [90.0]  # -15% Stage A crash -> stop triggers!
        + [90.5, 91.0, 91.5, 92.0, 92.5, 93.0, 93.5, 94.0]  # steady recovery below old peak 106
    )
    dates_c = _make_nyse_dates(date(2025, 3, 3), len(closes_crash))
    bars_crash = [
        Bar(d, c, c + 1.0, c - 1.0, c, 1e6) for d, c in zip(dates_c, closes_crash, strict=True)
    ]
    bundle_c = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars_crash},
        dividends_by_symbol={"ETF_A": {}},
        coverage_by_symbol={"ETF_A": tr.DividendCoverageWindow(dates_c[0], dates_c[-1])},
        us3m_fixings=_us3m_for(dates_c, 5.0),
    )
    spec_crash = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "单轮峰值重置校验",
            "objective_enum": "drawdown",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_A"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "ETF_A",
                    "window": 3,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 2},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "fixed_dd_stop", "dd_threshold_pct": 10},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "US3M",
                "commission_bps": 0.0,
                "spread_bps": 0.0,
                "slippage_bps": 0.0,
            },
        }
    )
    res_c = eng.run_strategy_backtest(spec_crash, bundle_c)
    stop_indices = [
        i
        for i, d in enumerate(res_c.days)
        if any(rc.code == "fixed_dd_stopped" for rc in d.decision.legs[0].reason_codes)
    ]
    assert len(stop_indices) == 1
    s_idx = stop_indices[0]
    # Cooldown forces 0.0 for s_idx, s_idx+1, s_idx+2 (cooldown_days=2)
    assert res_c.days[s_idx].decision.sleeve_exposure == 0.0
    assert res_c.days[s_idx + 1].decision.sleeve_exposure == 0.0
    assert res_c.days[s_idx + 2].decision.sleeve_exposure == 0.0
    # Re-enters on s_idx + 3 and stays active through end (even though equity < all-time peak!)
    assert res_c.days[s_idx + 3].decision.sleeve_exposure == 1.0
    assert res_c.days[-1].decision.sleeve_exposure == 1.0
    assert res_c.days[-1].equity_a < max(d.equity_a for d in res_c.days)


def test_atr_trail_ex_dividend_hwm_and_bypasses_min_hold_days():
    """Ex-dividend drop adjusts HWM & L_{t-1} (no false stop); real crash breaches L_{t-1}
    and bypasses min_hold_days, emitting full ReferenceStop contract fields."""
    dates = _make_nyse_dates(date(2025, 4, 1), 14)
    # First 5 sessions steady at ~100 with TR = 2.0 (ATR(3) = 2.0, k_atr = 1.5 -> stop = hwm - 3.0)
    # Day 6: ex-dividend $4.0 drops close from 104 to 100 -> WITHOUT div adj (100 < 101) it would
    # falsely stop; WITH div adj eff_stop = 101 - 4 = 97, so 100 >= 97 stays IN!
    # Day 8: real crash to 90 (< eff_stop) -> MUST trigger even though min_hold_days=10!
    specs_bars = [
        (100.0, 101.0, 99.0, 100.0),
        (100.5, 101.5, 99.5, 100.5),
        (101.0, 102.0, 100.0, 101.0),
        (102.0, 103.0, 101.0, 102.0),  # t0=3: signal ON (close > sma3), ATR(3)=2.0, L=99
        (103.0, 104.0, 102.0, 103.0),
        (104.0, 105.0, 103.0, 104.0),  # hwm=104, L=101
        (100.0, 101.0, 99.0, 100.0),  # Day 6: ex-div $4.0! adj_hwm=100, eff_stop=97 -> NO STOP
        (100.5, 101.5, 99.5, 100.5),  # Still held!
        (99.0, 99.5, 89.5, 90.0),  # Day 8: real crash to 90 -> ATR_TRAIL STOP!
        (91.0, 92.0, 90.0, 91.0),  # Day 9: cooldown=1 forces 0.0
        (92.0, 93.0, 91.0, 92.0),  # Day 10: re-entry eligible
        (93.0, 94.0, 92.0, 93.0),
        (94.0, 95.0, 93.0, 94.0),
        (95.0, 96.0, 94.0, 95.0),
    ]
    bars = [Bar(d, o, h, lo, c, 1e6) for d, (o, h, lo, c) in zip(dates, specs_bars, strict=True)]
    divs = {"ETF_A": {dates[6]: 4.0}}
    bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars},
        dividends_by_symbol=divs,
        coverage_by_symbol={"ETF_A": tr.DividendCoverageWindow(dates[0], dates[-1])},
        us3m_fixings=_us3m_for(dates, 4.0),
    )
    spec = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "除息高水位与止损绕过最短持有期校验",
            "objective_enum": "drawdown",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_A"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "ETF_A",
                    "window": 3,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "hysteresis": {"persist_days": 1, "min_hold_days": 10, "cooldown_days": 1},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "atr_trail", "atr_window": 3, "k_atr": 1.5},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )
    res = eng.run_strategy_backtest(spec, bundle)
    by_date = {d.date: d for d in res.days}

    # Ex-div day (dates[6]) MUST NOT trigger stop and publishes adjusted ReferenceStop
    ex_leg = by_date[dates[6]].decision.legs[0]
    assert ex_leg.weight == 1.0
    assert ex_leg.reference_stop is not None
    assert ex_leg.reference_stop.type == "atr_trail"
    assert ex_leg.reference_stop.trigger_basis == "close"
    assert ex_leg.reference_stop.atr_window == 3
    assert ex_leg.reference_stop.k_atr == 1.5
    assert ex_leg.reference_stop.hwm_raw == 100.0
    assert ex_leg.reference_stop.valid_for_session == by_date[dates[6]].decision.signal_for_session

    # Crash day (dates[8]) MUST trigger stop despite min_hold_days=10
    crash_leg = by_date[dates[8]].decision.legs[0]
    assert crash_leg.weight == 0.0
    assert crash_leg.state.code == "flat_stopped_atr"
    assert any(r.code == "atr_trail_stopped" for r in crash_leg.reason_codes)
    assert crash_leg.reference_stop is None
    # Cooldown day (dates[9]) stays flat
    assert by_date[dates[9]].decision.legs[0].weight == 0.0
    assert any(
        r.code == "atr_trail_cooldown" for r in by_date[dates[9]].decision.legs[0].reason_codes
    )


def test_hysteresis_fsm_persist_keeps_counting_during_min_hold():
    fsm = eng.HysteresisFSM(persist_days=2, min_hold_days=4)
    assert fsm.step(0, 1.0) == (1.0, ())
    # Day 1 & 2: candidate=0.0, persist reaches 2 on Day 2 but blocked by min_hold (2 < 4)
    assert fsm.step(1, 0.0) == (1.0, ("hysteresis_persist_hold",))
    assert fsm.step(2, 0.0) == (1.0, ("hysteresis_min_hold",))
    assert fsm.step(3, 0.0) == (1.0, ("hysteresis_min_hold",))
    # Day 4: min_hold expires (4 - 0 >= 4) and persist_count is already >= 2 -> fires immediately!
    assert fsm.step(4, 0.0) == (0.0, ())


def test_sizing_modes_clip_cap_and_top_k_tie_break_and_mask_commutativity():
    dates = _make_nyse_dates(date(2025, 1, 2), 40)
    # ETF_A and ETF_B have identical prices -> exact RS tie, tie-break MUST pick ETF_A ascending!
    bars_same = _make_series(dates, seed=77, start_px=100.0, drift=0.002, vol=0.01)
    bars_slow = _make_series(dates, seed=88, start_px=100.0, drift=-0.001, vol=0.025)
    bench = _make_series(dates, seed=99, start_px=100.0, drift=0.0, vol=0.008)
    cov = {
        s: tr.DividendCoverageWindow(dates[0], dates[-1])
        for s in ("ETF_A", "ETF_B", "ETF_C", "BENCH")
    }
    bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars_same, "ETF_B": bars_same, "ETF_C": bars_slow, "BENCH": bench},
        dividends_by_symbol={s: {} for s in ("ETF_A", "ETF_B", "ETF_C", "BENCH")},
        coverage_by_symbol=cov,
        us3m_fixings=_us3m_for(dates, 4.0),
    )

    # 1) top_k=1 tie-break ascending symbol + clip at max_single_weight=0.60 (excess stays cash)
    spec_topk = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "Top-K 平局升序与截断上限校验",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_A", "ETF_B", "ETF_C"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "ETF_A",
                    "window": 5,
                },
                "exposure_ladder": [0.50, 1.00],
            },
            "selection": {
                "rank_by_rel_strength_benchmark": "BENCH",
                "rank_window": 10,
                "top_k": 1,
            },
            "sizing": {"mode": "equal_weight", "max_single_weight": 0.60},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )
    res_topk = eng.run_strategy_backtest(spec_topk, bundle)
    assert res_topk.exposure_is_discrete_ladder is False
    for d in res_topk.days:
        tw = d.decision.target_weights
        assert tw["ETF_B"] == 0.0  # Lost ascending tie-break to ETF_A
        assert tw["ETF_A"] <= 0.60 + 1e-12  # Clipped at max_single_weight, never water-filled
        assert d.decision.sleeve_exposure <= 0.60 + 1e-12

    # 2) inv_vol, vol_target, atr_risk all enforce sum(w) <= exposure <= 1.0 and w_i <= cap
    for sizing_cfg in (
        {"mode": "inv_vol", "max_single_weight": 0.40, "vol_window": 10},
        {"mode": "vol_target", "max_single_weight": 0.45, "vol_window": 10, "target_vol_pct": 8},
        {
            "mode": "atr_risk",
            "max_single_weight": 0.40,
            "atr_window": 10,
            "k_atr": 2.0,
            "risk_budget_pct": 1.0,
        },
    ):
        spec_sz = sp.parse_strategy_spec(
            {
                "schema_version": "strategy/1",
                "name": f"定容测试 {sizing_cfg['mode']}",
                "objective_enum": "risk_adjusted",
                "return_basis": "total_return",
                "universe": {"symbols": ["ETF_A", "ETF_B", "ETF_C"]},
                "regime": {
                    "mode": "signal",
                    "signal": {
                        "type": "primitive",
                        "kind": "close_above_sma",
                        "symbol": "ETF_A",
                        "window": 5,
                    },
                    "exposure_ladder": [0.0, 1.0],
                },
                "sizing": sizing_cfg,
                "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
            }
        )
        res_sz = eng.run_strategy_backtest(spec_sz, bundle)
        cap = sizing_cfg["max_single_weight"]
        for d in res_sz.days:
            assert all(0.0 <= w <= cap for w in d.decision.target_weights.values())
            assert 0.0 <= d.decision.sleeve_exposure <= 1.0
            assert d.decision.sleeve_exposure == math.fsum(leg.weight for leg in d.decision.legs)


def test_reality_gap_two_tables_and_closed_form_breakeven_and_drawdown_grid():
    dates = _make_nyse_dates(date(2025, 1, 2), 60)
    bars_a = _make_series(dates, seed=31, start_px=100.0, drift=0.001, vol=0.015)
    bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars_a},
        dividends_by_symbol={"ETF_A": {}},
        coverage_by_symbol={"ETF_A": tr.DividendCoverageWindow(dates[0], dates[-1])},
        us3m_fixings=_us3m_for(dates, 4.0),
    )
    spec = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "现实落差双表校验",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_A"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "ETF_A",
                    "window": 5,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "US3M",
                "commission_bps": 1.0,
                "spread_bps": 2.0,
                "slippage_bps": 3.0,
            },
        }
    )
    res = eng.run_strategy_backtest(spec, bundle)
    rg = res.reality_gap

    # Table A: exact arithmetic identity within <= 1e-12
    assert abs(rg.arithmetic.arithmetic_residual) <= eng.REALITY_GAP_RESIDUAL_TOLERANCE
    assert (
        abs(
            (rg.arithmetic.sum_r_a - rg.arithmetic.sum_r_b)
            - (
                rg.arithmetic.sum_cost_commission
                + rg.arithmetic.sum_cost_spread
                + rg.arithmetic.sum_cost_slippage
            )
        )
        <= 1e-12
    )

    # Table B: fixed rate shares sum to 1.0 and split log_gap & return_gap exactly
    assert rg.compounded.attribution_convention == "fixed_cost_rate_shares"
    assert (
        abs(
            rg.compounded.share_commission
            + rg.compounded.share_spread
            + rg.compounded.share_slippage
            - 1.0
        )
        < 1e-12
    )
    assert (
        abs(
            rg.compounded.log_gap_commission
            + rg.compounded.log_gap_spread
            + rg.compounded.log_gap_slippage
            - rg.compounded.log_gap
        )
        < 1e-12
    )

    # Closed-form break-even multiplier m* = a / b
    r_a_s = [0.003, 0.002, 0.004, 0.001]
    c_s = [0.0005, 0.0005, 0.0005, 0.0005]
    r_a_b = [0.001, 0.001, 0.002, 0.001]
    c_b = [0.0001, 0.0001, 0.0001, 0.0001]
    be = eng.compute_breakeven_friction_multiplier(r_a_s, c_s, r_a_b, c_b)
    assert be.status == "finite" and be.multiplier is not None
    # Verify exact zero net active mean at m = m*
    m_star = be.multiplier
    net_at_m = sum((r_a_s[i] - m_star * c_s[i]) - (r_a_b[i] - m_star * c_b[i]) for i in range(4))
    assert abs(net_at_m) < 1e-12

    # Unbounded when b <= 0 and a > 0
    be_unb = eng.compute_breakeven_friction_multiplier(r_a_s, c_b, r_a_b, c_s)
    assert be_unb.status == "unbounded_non_positive_net_cost" and be_unb.multiplier is None

    # Non-positive Stage A edge
    be_neg = eng.compute_breakeven_friction_multiplier(r_a_b, c_s, r_a_s, c_b)
    assert be_neg.status == "non_positive_stage_a_edge" and be_neg.multiplier == 0.0

    # Fixed-grid drawdown break-even scan (0.0..4.0 step 0.25)
    dd_s = [0.004, -0.001, 0.003, -0.001, 0.004, -0.001, 0.003, -0.001]
    dd_b = [0.002, -0.003, 0.002, -0.003, 0.002, -0.003, 0.002, -0.003]
    dd_cs = [0.001] * 8
    dd_cb = [0.0001] * 8
    grid_res = eng.scan_drawdown_breakeven_grid(dd_s, dd_cs, dd_b, dd_cb)
    assert len(grid_res.grid_multipliers) == 17
    assert grid_res.passing_flags[0] is True
    assert grid_res.lower_bound_multiplier >= 0.0


def test_signal_mode_fail_closed_never_impersonates_zero_exposure():
    """Missing bars/coverage/US3M or flat bars MUST return `complete=False`,
    `sleeve_exposure=None` (NEVER 0.0), `legs=()`, and closed `missing_reasons`."""
    dates = _make_nyse_dates(date(2025, 1, 2), 20)
    bars_a = _make_series(dates, seed=55)
    spec = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "信号缺失失败闭环校验",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_A"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "ETF_A",
                    "window": 10,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )

    # 1) Missing dividend coverage
    snap_cov = eng.evaluate_strategy_signal(
        spec,
        eng.MarketDataBundle(
            bars_by_symbol={"ETF_A": bars_a},
            us3m_fixings=_us3m_for(dates),
        ),
    )
    assert snap_cov.complete is False
    assert snap_cov.sleeve_exposure is None
    assert snap_cov.legs == ()
    assert [r.code for r in snap_cov.missing_reasons] == ["missing_dividend_coverage"]

    # 2) Missing US3M fixings
    snap_us3m = eng.evaluate_strategy_signal(
        spec,
        eng.MarketDataBundle(
            bars_by_symbol={"ETF_A": bars_a},
            coverage_by_symbol={"ETF_A": tr.DividendCoverageWindow(dates[0], dates[-1])},
            us3m_fixings=(),
        ),
    )
    assert snap_us3m.complete is False
    assert snap_us3m.sleeve_exposure is None
    assert [r.code for r in snap_us3m.missing_reasons] == ["missing_us3m_fixing"]

    # 3) Flat bar under next_open -> missing_real_open
    flat_bars = list(bars_a)
    fb = flat_bars[-1]
    flat_bars[-1] = Bar(fb.date, fb.close, fb.close, fb.close, fb.close, fb.volume)
    snap_flat = eng.evaluate_strategy_signal(
        spec,
        eng.MarketDataBundle(
            bars_by_symbol={"ETF_A": flat_bars},
            coverage_by_symbol={"ETF_A": tr.DividendCoverageWindow(dates[0], dates[-1])},
            us3m_fixings=_us3m_for(dates),
        ),
    )
    assert snap_flat.complete is False
    assert snap_flat.sleeve_exposure is None
    assert [r.code for r in snap_flat.missing_reasons] == ["missing_real_open"]

    # 4) Backtest mode raises ValueError on same incomplete bundle
    with pytest.raises(ValueError, match="missing_real_open"):
        eng.run_strategy_backtest(
            spec,
            eng.MarketDataBundle(
                bars_by_symbol={"ETF_A": flat_bars},
                coverage_by_symbol={"ETF_A": tr.DividendCoverageWindow(dates[0], dates[-1])},
                us3m_fixings=_us3m_for(dates),
            ),
        )


def test_multileg_atr_trail_stop_never_redistributes_freed_weight():
    """When one leg triggers `atr_trail` in a multi-leg portfolio, freed weight goes to cash
    and NEVER increases the other leg's weight (clip and mask commute)."""
    dates = _make_nyse_dates(date(2025, 5, 1), 10)
    # ETF_A rallies then crashes on Day 6; ETF_B rises steadily.
    bars_a = [
        Bar(dates[0], 100.0, 101.0, 99.0, 100.0, 1e6),
        Bar(dates[1], 101.0, 102.0, 100.0, 101.0, 1e6),
        Bar(dates[2], 102.0, 103.0, 101.0, 102.0, 1e6),
        Bar(
            dates[3], 103.0, 104.0, 102.0, 103.0, 1e6
        ),  # t0=3, both enter at 0.45 (clipped from 0.5)
        Bar(dates[4], 104.0, 105.0, 103.0, 104.0, 1e6),
        Bar(dates[5], 105.0, 106.0, 104.0, 105.0, 1e6),
        Bar(dates[6], 104.0, 104.5, 89.5, 90.0, 1e6),  # ETF_A crashes -> atr_trail stop!
        Bar(dates[7], 91.0, 92.0, 90.0, 91.0, 1e6),  # Cooldown day 1
        Bar(dates[8], 92.0, 93.0, 91.0, 92.0, 1e6),
        Bar(dates[9], 93.0, 94.0, 92.0, 93.0, 1e6),
    ]
    bars_b = [Bar(d, 100.0 + i, 101.0 + i, 99.0 + i, 100.0 + i, 1e6) for i, d in enumerate(dates)]
    cov = {
        "ETF_A": tr.DividendCoverageWindow(dates[0], dates[-1]),
        "ETF_B": tr.DividendCoverageWindow(dates[0], dates[-1]),
    }
    bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars_a, "ETF_B": bars_b},
        dividends_by_symbol={"ETF_A": {}, "ETF_B": {}},
        coverage_by_symbol=cov,
        us3m_fixings=_us3m_for(dates, 4.0),
    )
    spec = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "多腿止损余量留现金校验",
            "objective_enum": "drawdown",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_A", "ETF_B"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "ETF_B",
                    "window": 3,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 1},
            "sizing": {"mode": "equal_weight", "max_single_weight": 0.45},
            "stops": {"mode": "atr_trail", "atr_window": 3, "k_atr": 1.5},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )
    res = eng.run_strategy_backtest(spec, bundle)
    by_date = {d.date: d for d in res.days}
    # Before crash (dates[5]): both clipped at 0.45, sleeve = 0.90
    assert by_date[dates[5]].decision.target_weights == {"ETF_A": 0.45, "ETF_B": 0.45}
    # Crash day (dates[6]): ETF_A stops to 0.0, ETF_B MUST stay 0.45 (freed 0.45 goes to cash!)
    assert by_date[dates[6]].decision.target_weights == {"ETF_A": 0.0, "ETF_B": 0.45}
    assert abs(by_date[dates[6]].decision.sleeve_exposure - 0.45) < 1e-12
    assert by_date[dates[7]].decision.target_weights == {"ETF_A": 0.0, "ETF_B": 0.45}


def test_seven_asset_inv_vol_and_atr_risk_strictly_bounded_by_one_and_single_day_us3m_gate():
    """Regression locks for Round-1 Material findings:
    1) 7-asset `inv_vol` & `atr_risk` with ladder=1.0, max_single_weight=1.0 NEVER exceed
       exact `1.0` (zero IEEE-754 1.0000000000000002 overshoot).
    2) Single-day `len(eval_dates) == 1` (`t0 == len(dates) - 1`) with empty/stale US3M
       returns `complete=False`, `sleeve_exposure=None`, `missing_us3m_fixing`.
    3) `data_hash` reflects `symbol_data_tiers` changes.
    """
    dates = _make_nyse_dates(date(2024, 1, 2), 200)
    syms = [f"ETF_{i}" for i in range(7)]
    bars_by_sym = {
        s: _make_series(dates, seed=300 + i, start_px=50.0 + 17.3 * i, vol=0.008 + 0.004 * i)
        for i, s in enumerate(syms)
    }
    cov = {s: tr.DividendCoverageWindow(dates[0], dates[-1]) for s in syms}
    bundle = eng.MarketDataBundle(
        bars_by_symbol=bars_by_sym,
        dividends_by_symbol={s: {} for s in syms},
        coverage_by_symbol=cov,
        us3m_fixings=_us3m_for(dates, 4.5),
    )

    for sz_cfg in (
        {"mode": "inv_vol", "max_single_weight": 1.0, "vol_window": 10},
        {
            "mode": "atr_risk",
            "max_single_weight": 1.0,
            "atr_window": 10,
            "k_atr": 2.0,
            "risk_budget_pct": 5.0,
        },
    ):
        spec = sp.parse_strategy_spec(
            {
                "schema_version": "strategy/1",
                "name": f"七标的浮点上界校验 {sz_cfg['mode']}",
                "objective_enum": "risk_adjusted",
                "return_basis": "total_return",
                "universe": {"symbols": syms},
                "regime": {
                    "mode": "signal",
                    "signal": {
                        "type": "primitive",
                        "kind": "close_above_sma",
                        "symbol": "ETF_0",
                        "window": 5,
                    },
                    "exposure_ladder": [0.0, 1.0],
                },
                "sizing": sz_cfg,
                "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
            }
        )
        res = eng.run_strategy_backtest(spec, bundle)
        for d in res.days:
            assert 0.0 <= d.decision.sleeve_exposure <= 1.0
            assert sum(d.decision.target_weights.values()) <= 1.0
            assert d.decision.sleeve_exposure == math.fsum(leg.weight for leg in d.decision.legs)

    # Single-day eval window: window=10 -> t0 = 9 = len(dates10) - 1 -> len(eval_dates) == 1
    dates10 = dates[:10]
    spec_1d = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "单日评估窗口 US3M 门禁",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_0"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "ETF_0",
                    "window": 10,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )
    snap_empty_us3m = eng.evaluate_strategy_signal(
        spec_1d,
        eng.MarketDataBundle(
            bars_by_symbol={"ETF_0": bars_by_sym["ETF_0"][:10]},
            coverage_by_symbol={"ETF_0": tr.DividendCoverageWindow(dates10[0], dates10[-1])},
            us3m_fixings=(),
        ),
    )
    assert snap_empty_us3m.complete is False
    assert snap_empty_us3m.sleeve_exposure is None
    assert [r.code for r in snap_empty_us3m.missing_reasons] == ["missing_us3m_fixing"]

    snap_stale_us3m = eng.evaluate_strategy_signal(
        spec_1d,
        eng.MarketDataBundle(
            bars_by_symbol={"ETF_0": bars_by_sym["ETF_0"][:10]},
            coverage_by_symbol={"ETF_0": tr.DividendCoverageWindow(dates10[0], dates10[-1])},
            us3m_fixings=[("2023-12-01", 4.5)],
        ),
    )
    assert snap_stale_us3m.complete is False
    assert [r.code for r in snap_stale_us3m.missing_reasons] == ["missing_us3m_fixing"]

    # data_hash reflects symbol_data_tiers changes
    b_etf = eng.MarketDataBundle(
        bars_by_symbol={"ETF_0": bars_by_sym["ETF_0"][:10]},
        coverage_by_symbol={"ETF_0": tr.DividendCoverageWindow(dates10[0], dates10[-1])},
        us3m_fixings=_us3m_for(dates10, 4.5),
        symbol_data_tiers={"ETF_0": "tradeable_etf"},
    )
    b_idx = eng.MarketDataBundle(
        bars_by_symbol={"ETF_0": bars_by_sym["ETF_0"][:10]},
        coverage_by_symbol={"ETF_0": tr.DividendCoverageWindow(dates10[0], dates10[-1])},
        us3m_fixings=_us3m_for(dates10, 4.5),
        symbol_data_tiers={"ETF_0": "untradeable_index"},
    )
    h1 = b_etf.compute_data_hash(spec_1d, anchor_date=dates10[0], end_date=dates10[-1])
    h2 = b_idx.compute_data_hash(spec_1d, anchor_date=dates10[0], end_date=dates10[-1])
    assert h1 != h2
