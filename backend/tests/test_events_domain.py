"""Pure-domain tests for `app.domain.events`: exact checks, hard gates, and anti-lookahead."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from app.domain import events as ev
from app.domain import risk


def _trading_days(n: int, start: date = date(2020, 1, 2)) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _base_spec(**overrides) -> ev.EventSpec:
    defaults = dict(
        key="liq_tight",
        name="流动性收紧",
        rationale="美元走强且利率上行时，金融条件趋紧",
        conditions=(ev.EventCondition(kind="value", reading="DXY", op="ge", threshold=105.0),),
        gate=ev.GateConfig(
            metric="return",
            direction="worse",
            primary_horizon=63,
            min_samples=100,
            min_spread_pp=1.5,
        ),
        prompt_active="金融条件偏紧，保持审慎评估指数风险",
        prompt_inactive="金融条件未处于显著收紧状态",
        invalidation_conditions=("美元指数回落至 105 以下",),
    )
    defaults.update(overrides)
    return ev.EventSpec(**defaults)


def test_validate_spec_enforces_hard_gate_floors_and_prompt_boundaries():
    # Valid spec passes cleanly
    valid = ev.validate_spec(_base_spec())
    assert valid.key == "liq_tight"

    # Cannot loosen min_samples below 100
    with pytest.raises(ValueError, match="100"):
        ev.validate_spec(_base_spec(gate=ev.GateConfig(min_samples=99)))

    # Cannot loosen min_spread_pp below 1.5
    with pytest.raises(ValueError, match="1.5"):
        ev.validate_spec(_base_spec(gate=ev.GateConfig(min_spread_pp=1.49)))

    # Cannot loosen primary_horizon below 63
    with pytest.raises(ValueError, match="63"):
        ev.validate_spec(_base_spec(gate=ev.GateConfig(primary_horizon=21)))

    # Cannot loosen min_independent_episodes below 4
    with pytest.raises(ValueError, match="4"):
        ev.validate_spec(_base_spec(gate=ev.GateConfig(min_independent_episodes=3)))

    # Ineligible descriptive/revising/COT series MUST be rejected at validation time
    for bad_reading in (
        "SOFR",
        "IORB",
        "IOER",
        "RPONTSYD",
        "RRPONTSYD",
        "WRESBAL",
        "WALCL",
        "WDTGAL",
        "NFCI",
        "ANFCI",
        "NFCILEVERAGE",
        "cot_snapshots",
        "COT_ES",
    ):
        with pytest.raises(ValueError, match="events_eligible=False"):
            ev.validate_spec(
                _base_spec(
                    conditions=(
                        ev.EventCondition(
                            kind="value", reading=bad_reading, op="ge", threshold=0.0
                        ),
                    )
                )
            )

    # Explicit eligible_series whitelist rejects unlisted series fail-closed
    with pytest.raises(ValueError, match="events_eligible"):
        ev.validate_spec(_base_spec(), eligible_series=frozenset({"SPX", "BAA10Y"}))
    ok_baa = ev.validate_spec(
        _base_spec(
            conditions=(ev.EventCondition(kind="value", reading="BAA10Y", op="ge", threshold=2.0),)
        ),
        eligible_series=frozenset({"SPX", "BAA10Y"}),
    )
    assert ok_baa.conditions[0].reading == "BAA10Y"

    # Empty rationale rejected
    with pytest.raises(ValueError, match="rationale"):
        ev.validate_spec(_base_spec(rationale="   "))

    # Buy/sell imperative order words forbidden in objective status prompts
    with pytest.raises(ValueError, match="买入"):
        ev.validate_spec(_base_spec(prompt_active="建议立即买入指数"))
    with pytest.raises(ValueError, match="卖出"):
        ev.validate_spec(_base_spec(prompt_inactive="保持空仓或卖出"))

    # Self-reference forbidden
    with pytest.raises(ValueError, match="自引用"):
        ev.validate_spec(
            _base_spec(
                conditions=(ev.EventCondition(kind="event_ref", reading="liq_tight", op="is_true"),)
            )
        )


def test_event_ref_cycle_detection_raises():
    days = _trading_days(20)
    spx = [(d, 100.0 + i) for i, d in enumerate(days)]
    a = _base_spec(
        key="ev_a",
        conditions=(ev.EventCondition(kind="event_ref", reading="ev_b", op="is_true"),),
    )
    b = _base_spec(
        key="ev_b",
        conditions=(ev.EventCondition(kind="event_ref", reading="ev_a", op="is_false"),),
    )
    with pytest.raises(ValueError, match="循环依赖"):
        ev.evaluate_event_series(
            a,
            calendar=days,
            series={"SPX": spx},
            referenced_events={"ev_b": b},
        )


def test_all_six_condition_primitives_exact_hand_computed():
    days = _trading_days(10)
    # Deterministic series for exact hand checks:
    # vals: [100, 102, 104, 108, 110, 105, 99, 95, 100, 112]
    vals = [100.0, 102.0, 104.0, 108.0, 110.0, 105.0, 99.0, 95.0, 100.0, 112.0]
    series = {"DXY": list(zip(days, vals, strict=True))}
    states = {
        "CHANNEL_CREDIT": [
            (d, "unknown" if i < 2 else ("high" if i == 6 else "normal"))
            for i, d in enumerate(days)
        ]
    }

    # 1. percentile (window=4, ge 100): needs >=4 obs; day 3 has [100,102,104,108] -> 108 is 100%
    spec_pct = _base_spec(
        conditions=(
            ev.EventCondition(kind="percentile", reading="DXY", op="ge", threshold=100.0, window=4),
        )
    )
    st_pct, _ = ev.evaluate_event_series(spec_pct, calendar=days, series=series)
    assert [s for _, s in st_pct[:5]] == [
        "insufficient_data",
        "insufficient_data",
        "insufficient_data",
        "triggered",  # 108 is max of [100,102,104,108] -> 100.0
        "triggered",  # 110 is max of [102,104,108,110] -> 100.0
    ]
    assert st_pct[5][1] == "not_triggered"  # 105 in [104,108,110,105] -> rank = 1/3 * 100 = 33.33

    # 2. change (window=2, pct, > 5%): day 2 = +4.0% (false), day 3 = +5.88% (true)
    spec_chg = _base_spec(
        conditions=(
            ev.EventCondition(
                kind="change", reading="DXY", op="gt", threshold=5.0, window=2, change_mode="pct"
            ),
        )
    )
    st_chg, _ = ev.evaluate_event_series(spec_chg, calendar=days, series=series)
    assert [s for _, s in st_chg[:4]] == [
        "insufficient_data",
        "insufficient_data",
        "not_triggered",
        "triggered",
    ]

    # 3. drawdown_from_high (window=4, le -10.0):
    # day 6: window [108,110,105,99], peak 110 -> 99/110-1 = -10.0% -> triggered!
    # day 5: window [104,108,110,105], peak 110 -> 105/110-1 = -4.55% -> not_triggered
    spec_dd = _base_spec(
        conditions=(
            ev.EventCondition(
                kind="drawdown_from_high", reading="DXY", op="le", threshold=-10.0, window=4
            ),
        )
    )
    st_dd, _ = ev.evaluate_event_series(spec_dd, calendar=days, series=series)
    assert st_dd[5][1] == "not_triggered"
    assert st_dd[6][1] == "triggered"
    assert st_dd[7][1] == "triggered"  # 95/110 - 1 = -13.64%

    # 4. channel_state + 5. event_ref + AND combination:
    # ref event = spec_dd; composite = ref is_true AND CHANNEL_CREDIT is_not high
    spec_comp = _base_spec(
        key="comp_event",
        conditions=(
            ev.EventCondition(kind="event_ref", reading="liq_tight", op="is_true"),
            ev.EventCondition(
                kind="channel_state", reading="CHANNEL_CREDIT", op="is_not", target_state="high"
            ),
        ),
    )
    st_comp, _ = ev.evaluate_event_series(
        spec_comp,
        calendar=days,
        series=series,
        states=states,
        referenced_events={"liq_tight": spec_dd},
    )
    assert st_comp[0][1] == "insufficient_data"
    assert st_comp[6][1] == "not_triggered"  # dd triggered on day 6, BUT credit is high!
    assert st_comp[7][1] == "triggered"  # dd triggered on day 7 AND credit is normal!


def test_strict_anti_lookahead_truncation_and_future_corruption_negative_test():
    """Negative test: truncating or corrupting future bars MUST NOT alter day k."""
    days = _trading_days(220)
    # Smooth oscillating synthetic macro + sector series
    dxy = [(d, 100.0 + 6.0 * math.sin(i / 15.0)) for i, d in enumerate(days)]
    spy = [(d, 400.0 + 0.3 * i + 10.0 * math.cos(i / 11.0)) for i, d in enumerate(days)]
    xlk = [(d, 150.0 + 0.2 * i + 8.0 * math.sin(i / 9.0)) for i, d in enumerate(days)]
    xlk_vols = [(d, 1_000_000.0 + 250_000.0 * ((i % 7) / 6.0)) for i, d in enumerate(days)]
    real10y = [(d, 1.5 + 0.5 * math.sin(i / 20.0)) for i, d in enumerate(days)]

    # Compute point-in-time sector features on full history
    full_rel_1m = ev.compute_point_in_time_sector_rel(xlk, spy, 21)
    full_rvol = ev.compute_point_in_time_rvol(xlk_vols, 5, 20)
    full_spx_state = risk.history(risk.spx_trend, spy)

    ref_spec = _base_spec(
        key="sub_liq",
        conditions=(
            ev.EventCondition(kind="percentile", reading="DXY", op="ge", threshold=60.0, window=40),
            ev.EventCondition(
                kind="change",
                reading="REAL10Y",
                op="gt",
                threshold=0.0,
                window=10,
                change_mode="diff",
            ),
        ),
    )
    main_spec = _base_spec(
        key="macro_composite",
        conditions=(
            ev.EventCondition(
                kind="drawdown_from_high", reading="SPY", op="le", threshold=-1.5, window=30
            ),
            ev.EventCondition(kind="value", reading="SECTOR_REL_1M:XLK", op="lt", threshold=2.0),
            ev.EventCondition(kind="value", reading="SECTOR_RVOL_5D:XLK", op="ge", threshold=0.9),
            ev.EventCondition(
                kind="channel_state", reading="STATE_SPX", op="is_not", target_state="high"
            ),
            ev.EventCondition(kind="event_ref", reading="sub_liq", op="is_false"),
        ),
    )

    full_series = {
        "DXY": dxy,
        "SPY": spy,
        "REAL10Y": real10y,
        "SECTOR_REL_1M:XLK": full_rel_1m,
        "SECTOR_RVOL_5D:XLK": full_rvol,
    }
    full_states = {"STATE_SPX": full_spx_state}
    full_res, full_conds = ev.evaluate_event_series(
        main_spec,
        calendar=days,
        series=full_series,
        states=full_states,
        referenced_events={"sub_liq": ref_spec},
    )
    full_by_day = dict(full_res)

    for cutoff_idx in (45, 90, 150, 205):
        cutoff_day = days[cutoff_idx]
        # 1. Pure truncation at cutoff_day
        t_spy = spy[: cutoff_idx + 1]
        t_xlk = xlk[: cutoff_idx + 1]
        t_vols = xlk_vols[: cutoff_idx + 1]
        trunc_series = {
            "DXY": dxy[: cutoff_idx + 1],
            "SPY": t_spy,
            "REAL10Y": real10y[: cutoff_idx + 1],
            "SECTOR_REL_1M:XLK": ev.compute_point_in_time_sector_rel(t_xlk, t_spy, 21),
            "SECTOR_RVOL_5D:XLK": ev.compute_point_in_time_rvol(t_vols, 5, 20),
        }
        trunc_states = {"STATE_SPX": risk.history(risk.spx_trend, t_spy)}
        trunc_res, trunc_conds = ev.evaluate_event_series(
            main_spec,
            calendar=days[: cutoff_idx + 1],
            series=trunc_series,
            states=trunc_states,
            referenced_events={"sub_liq": ref_spec},
        )
        assert trunc_res[-1] == (cutoff_day, full_by_day[cutoff_day])
        for ci in full_conds:
            assert trunc_conds[ci][cutoff_idx] == full_conds[ci][cutoff_idx]

        # 2. Extreme future corruption after cutoff_day (10x spikes / 99% crashes)
        corrupt_dxy = dxy[: cutoff_idx + 1] + [(d, 9999.0) for d in days[cutoff_idx + 1 :]]
        corrupt_spy = spy[: cutoff_idx + 1] + [(d, 1.0) for d in days[cutoff_idx + 1 :]]
        corrupt_xlk = xlk[: cutoff_idx + 1] + [(d, 50000.0) for d in days[cutoff_idx + 1 :]]
        corrupt_vols = xlk_vols[: cutoff_idx + 1] + [(d, 1e12) for d in days[cutoff_idx + 1 :]]
        corrupt_real = real10y[: cutoff_idx + 1] + [(d, -50.0) for d in days[cutoff_idx + 1 :]]
        corrupt_series = {
            "DXY": corrupt_dxy,
            "SPY": corrupt_spy,
            "REAL10Y": corrupt_real,
            "SECTOR_REL_1M:XLK": ev.compute_point_in_time_sector_rel(corrupt_xlk, corrupt_spy, 21),
            "SECTOR_RVOL_5D:XLK": ev.compute_point_in_time_rvol(corrupt_vols, 5, 20),
        }
        corrupt_states = {"STATE_SPX": risk.history(risk.spx_trend, corrupt_spy)}
        corrupt_res, _ = ev.evaluate_event_series(
            main_spec,
            calendar=days,
            series=corrupt_series,
            states=corrupt_states,
            referenced_events={"sub_liq": ref_spec},
        )
        assert corrupt_res[cutoff_idx] == (cutoff_day, full_by_day[cutoff_day])


def test_backtest_hand_computed_pass_fail_and_21d_cannot_bypass_63d():
    """Verify exact forward return/drawdown medians, win rate, control spread, and hard gates."""
    # Construct 620 trading days with 4 separated clusters (each 30d, starts 0/110/220/330 ->
    # consecutive cluster gap = 110 - 29 = 81 >= 63) so triggered_days = 120 (>=100) AND
    # independent_episodes = 4 (>=4)!
    # Price rises +0.2%/day during/after trigger windows (in trigger + 63d) and drifts down.
    days = _trading_days(620)
    trigger_starts = (0, 110, 220, 330)
    trigger_set = {i for s in trigger_starts for i in range(s, s + 30)}
    rally_set = {i for s in trigger_starts for i in range(s + 1, s + 93)}
    prices: list[tuple[str, float]] = []
    p = 100.0
    for i, d in enumerate(days):
        if i > 0:
            p = p * (1.002 if i in rally_set else 0.9995)
        prices.append((d, p))
    signal = [(d, 1.0 if i in trigger_set else 0.0) for i, d in enumerate(days)]

    spec_pass = _base_spec(
        key="dip_ok",
        conditions=(ev.EventCondition(kind="value", reading="SIG", op="ge", threshold=0.5),),
        gate=ev.GateConfig(
            metric="return",
            direction="better",
            primary_horizon=63,
            min_samples=100,
            min_spread_pp=1.5,
            min_independent_episodes=4,
        ),
    )
    report = ev.backtest_event(
        spec_pass, benchmark_prices=prices, series={"SIG": signal}, as_of=days[-1]
    )
    assert report.events_version == ev.EVENTS_VERSION
    assert report.date_start == days[0]
    assert report.date_end == days[-1]
    assert report.triggered_days == 120
    assert report.independent_episodes == 4
    assert report.gate.observed_episodes == 4
    assert report.gate.min_independent_episodes == 4
    assert report.gate.passed is True
    assert report.gate.reasons == ()
    assert report.gate.observed_samples == 120
    assert report.gate.observed_spread_pp is not None and report.gate.observed_spread_pp > 1.5

    # Check exact 63d horizon stats match manual calculation
    h63 = next(h for h in report.horizons if h.horizon_days == 63)
    assert h63.triggered.sample_count == 120
    assert h63.triggered.win_rate_pct == 100.0
    expected_ret_0 = (prices[63][1] / prices[0][1] - 1.0) * 100.0
    assert h63.triggered.median_return_pct == pytest.approx(expected_ret_0, abs=0.05)
    assert h63.triggered.median_drawdown_pct == 0.0
    assert h63.triggered.max_drawdown_pct == 0.0
    # 4 independent episodes (< 5) still emits cautionary warning while passing >= 4 floor.
    assert any("独立事件轮次" in w for w in report.overfitting_warnings)

    # 130 consecutive days gives 130 samples (>=100) but only 1 contiguous cluster -> FAIL.
    clustered_sig = [(d, 1.0 if i < 130 else 0.0) for i, d in enumerate(days)]
    rep_cluster = ev.backtest_event(
        spec_pass, benchmark_prices=prices, series={"SIG": clustered_sig}, as_of=days[-1]
    )
    assert rep_cluster.independent_episodes == 1
    assert rep_cluster.gate.observed_episodes == 1
    assert rep_cluster.gate.observed_samples == 130
    assert rep_cluster.gate.passed is False
    assert any("低于硬门槛 4 轮" in r for r in rep_cluster.gate.reasons)

    # Gap boundary check: 30d cluster [0..29] + cluster at 91 (gap 62 < 63) -> 1 episode;
    # cluster at 92 (gap 63 >= 63) -> 2 episodes.
    gap62_sig = [(d, 1.0 if (0 <= i < 30 or 91 <= i < 121) else 0.0) for i, d in enumerate(days)]
    gap63_sig = [(d, 1.0 if (0 <= i < 30 or 92 <= i < 122) else 0.0) for i, d in enumerate(days)]
    rep_gap62 = ev.backtest_event(
        spec_pass, benchmark_prices=prices, series={"SIG": gap62_sig}, as_of=days[-1]
    )
    rep_gap63 = ev.backtest_event(
        spec_pass, benchmark_prices=prices, series={"SIG": gap63_sig}, as_of=days[-1]
    )
    assert rep_gap62.independent_episodes == 1
    assert rep_gap63.independent_episodes == 2

    # Same data with opposite predicted direction ("worse") MUST FAIL
    spec_wrong_dir = _base_spec(
        key="dip_wrong_dir",
        conditions=(ev.EventCondition(kind="value", reading="SIG", op="ge", threshold=0.5),),
        gate=ev.GateConfig(
            metric="return",
            direction="worse",
            primary_horizon=63,
            min_samples=100,
            min_spread_pp=1.5,
        ),
    )
    rep_wrong = ev.backtest_event(
        spec_wrong_dir, benchmark_prices=prices, series={"SIG": signal}, as_of=days[-1]
    )
    assert rep_wrong.gate.passed is False
    assert any("相反" in r for r in rep_wrong.gate.reasons)

    # Insufficient sample (<100 complete 63d windows) MUST FAIL even with huge spread
    short_sig = [(d, 1.0 if i < 60 else 0.0) for i, d in enumerate(days)]
    rep_short = ev.backtest_event(
        spec_pass, benchmark_prices=prices, series={"SIG": short_sig}, as_of=days[-1]
    )
    assert rep_short.gate.passed is False
    assert rep_short.gate.observed_samples == 60
    assert any("低于硬门槛 100" in r for r in rep_short.gate.reasons)


def test_21d_pass_cannot_override_63d_fail_and_condition_subset_control():
    """21d pass while 63d fails MUST fail; condition_subset compares vs base condition."""
    days = _trading_days(350)
    # Make days 0..109 trigger (110 days): price rises for 21d then gives it all back by day 63!
    # Simple oscillating wave with period 63 so 21d is up (+5%) while 63d is 0%
    prices = [(d, 100.0 + 5.0 * math.sin(2.0 * math.pi * i / 63.0)) for i, d in enumerate(days)]
    # Condition 0 holds on days 0..220; Condition 1 holds only when sin(phase) near trough
    c0 = [(d, 1.0 if i < 220 else 0.0) for i, d in enumerate(days)]
    c1 = [
        (d, 1.0 if (i < 160 and math.sin(2.0 * math.pi * i / 63.0) <= 0.0) else 0.0)
        for i, d in enumerate(days)
    ]

    spec = _base_spec(
        key="short_bounce_trap",
        conditions=(
            ev.EventCondition(kind="value", reading="C0", op="ge", threshold=0.5),
            ev.EventCondition(kind="value", reading="C1", op="ge", threshold=0.5),
        ),
        control_mode="condition_subset",
        control_condition_index=0,
        gate=ev.GateConfig(
            metric="return",
            direction="better",
            primary_horizon=63,
            min_samples=100,
            min_spread_pp=1.5,
        ),
    )
    report = ev.backtest_event(
        spec, benchmark_prices=prices, series={"C0": c0, "C1": c1}, as_of=days[-1]
    )
    assert report.gate.passed is False
    assert report.control_mode == "condition_subset"
    assert report.control_days < 220  # excludes days >= 220 where C0 is false


def test_evaluate_live_prompt_strict_freshness_marks_lagging_data_incomplete():
    days = _trading_days(15)
    as_of = days[-1]
    dxy_fresh = [(d, 106.0) for d in days]
    dxy_lagging = [(d, 106.0) for d in days[:-1]]  # 1 session behind SPX!
    weekly_fresh = [(days[-5], 0.5)]  # <= 14 calendar days

    spec = _base_spec(
        conditions=(
            ev.EventCondition(kind="value", reading="DXY", op="ge", threshold=105.0),
            ev.EventCondition(kind="value", reading="SYN_WEEKLY", op="gt", threshold=0.0),
        )
    )
    # 1. All daily readings caught up to SPX as_of -> triggered!
    live_ok = ev.evaluate_live_prompt(
        spec,
        as_of=as_of,
        series={"DXY": dxy_fresh, "SYN_WEEKLY": weekly_fresh},
        cadences={"DXY": "daily", "SYN_WEEKLY": "weekly"},
    )
    assert live_ok.status == "triggered"
    assert live_ok.triggered is True
    assert live_ok.prompt == spec.prompt_active
    assert live_ok.data_as_of == days[-5]
    assert live_ok.lagging_readings == ()

    # 2. DXY trails SPX by 1 session -> MUST report data_incomplete ("数据未齐"), triggered=False
    live_lag = ev.evaluate_live_prompt(
        spec,
        as_of=as_of,
        series={"DXY": dxy_lagging, "SYN_WEEKLY": weekly_fresh},
        cadences={"DXY": "daily", "SYN_WEEKLY": "weekly"},
    )
    assert live_lag.status == "data_incomplete"
    assert live_lag.triggered is False
    assert "数据未齐" in live_lag.prompt
    assert any(item.startswith("DXY(") for item in live_lag.lagging_readings)

    # 3. Missing SPX as_of -> data_incomplete
    live_no_spx = ev.evaluate_live_prompt(spec, as_of=None, series={"DXY": dxy_fresh})
    assert live_no_spx.status == "data_incomplete"
    assert live_no_spx.triggered is False

    # 4. BAA10Y causal T+1: T-1 obs is fresh on as_of=T; T-2 obs is lagging; T obs not leaked on T
    baa_spec = _base_spec(
        key="baa_wide",
        conditions=(ev.EventCondition(kind="value", reading="BAA10Y", op="ge", threshold=2.5),),
    )
    # Clean non-holiday week: Tue 2026-12-01 .. Fri 2026-12-04
    baa_days = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
    baa_t1 = [("2026-12-01", 1.5), ("2026-12-02", 1.5), ("2026-12-03", 2.8), ("2026-12-04", 0.5)]
    live_baa_fresh = ev.evaluate_live_prompt(
        baa_spec,
        as_of="2026-12-04",
        series={"BAA10Y": baa_t1},
        avail_rules={"BAA10Y": "t1"},
    )
    # On 2026-12-04, 12-04 value (0.5) is not visible yet; 12-03 (2.8 >= 2.5) is visible & fresh.
    assert live_baa_fresh.status == "triggered"
    assert live_baa_fresh.data_as_of == "2026-12-03"

    # Historical causal join on 2026-12-03 sees 2026-12-02 (1.5 -> not_triggered), not 12-03.
    st_baa, _ = ev.evaluate_event_series(
        baa_spec,
        calendar=baa_days,
        series={"BAA10Y": baa_t1},
        avail_rules={"BAA10Y": "t1"},
    )
    assert dict(st_baa)["2026-12-03"] == "not_triggered"
    assert dict(st_baa)["2026-12-04"] == "triggered"

    # BAA10Y stuck at 2026-12-02 on as_of=2026-12-04 -> data_incomplete
    live_baa_lag = ev.evaluate_live_prompt(
        baa_spec,
        as_of="2026-12-04",
        series={"BAA10Y": baa_t1[:2]},
        avail_rules={"BAA10Y": "t1"},
    )
    assert live_baa_lag.status == "data_incomplete"
    assert live_baa_lag.triggered is False


def test_spec_from_dict_rejects_null_bool_and_non_object_gate_with_value_error():
    base = ev.spec_to_dict(_base_spec())
    for mutated in (
        {**base, "gate": {"min_samples": None}},
        {**base, "gate": "invalid"},
        {**base, "gate": {"min_samples": True}},
        {
            **base,
            "conditions": [{"kind": "value", "reading": "DXY", "op": "ge", "threshold": True}],
        },
    ):
        with pytest.raises(ValueError):
            ev.spec_from_dict(mutated)


def test_standalone_sector_rvol_20_bar_parity_and_unsorted_dedup():
    days = _trading_days(20)
    vols = [(d, 100.0 if i < 15 else 200.0) for i, d in enumerate(days)]
    # Reverse order to verify internal chronological sort & dedup
    rvol = ev.compute_point_in_time_rvol(list(reversed(vols)), days=5, base=20)
    assert len(rvol) == 1
    assert rvol[0][0] == days[-1]
    # base_mean = (15*100 + 5*200)/20 = 125.0; recent_5_mean = 200.0 -> 1.6
    assert rvol[0][1] == pytest.approx(1.6, abs=1e-9)
