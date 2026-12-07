"""Exhaustive pure-domain tests for Events Quant Validation Protocol v2 (`v2.0`).

Covers every mathematical invariant and anti-leakage guarantee required by `v2.7-p2a`:
1. OOS 10x mutation, garbage/NaN corruption, and truncation byte-identical invariance.
2. Cluster onset separation (`idx - last_triggered_idx >= h`, causal prefix invariance).
3. Stars-and-Bars calibration (200-seed Monte Carlo random walk + AR(1), sporadic & persistent),
   identical construction mask invariant, exact DP sparse-calendar fallback, adaptive 5k->20k.
4. Regime-cell incremental baseline & anti-rediscovery (`CHANNEL_TREND == "high"` blocked).
5. Leave-one-episode-out & 40% contribution cap.
6. Leave-one-crisis-out (fixed crisis windows, uncovered = `'na'`, overlap drop, `K' >= 6`).
7. Merged 3-fold purged walk-forward / sub-periods (cross-fold purging, fold-local baselines).
8. ±20% parameter plateau (knife-edge fails, smooth passes, pure state = `'not_applicable'`).
9. Two-level Simes + BH-FDR (`q <= 0.10`, hand-verified, duplicate hash dedup, family lock).
10. Sealed Final OOS (`promote_check` Dev-only baselines, `0..1` = `insufficient_oos`, peek cap).
"""

from __future__ import annotations

import json
import math
import random
from collections import Counter
from datetime import date, timedelta

import pytest

from app.domain import events as ev
from app.domain import events_validation as ev_val
from app.domain import risk


def _trading_days(n: int, start: date = date(2010, 1, 4)) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _make_spec(
    *,
    key: str = "sig_test",
    conditions: tuple[ev.EventCondition, ...] | None = None,
    metric: ev.GateMetric = "return",
    direction: ev.GateDirection = "better",
    primary_horizon: int = 63,
    min_spread_pp: float = 1.5,
    control_mode: ev.ControlMode = "non_triggered",
    control_condition_index: int | None = None,
    name: str = "测试宏观信号",
    rationale: str = "验证 Protocol v2 量化检验流程",
) -> ev.EventSpec:
    conds = conditions or (ev.EventCondition(kind="value", reading="SIG", op="ge", threshold=50.0),)
    return ev.EventSpec(
        key=key,
        name=name,
        rationale=rationale,
        conditions=conds,
        gate=ev.GateConfig(
            metric=metric,
            direction=direction,
            primary_horizon=primary_horizon,
            min_samples=100,
            min_spread_pp=min_spread_pp,
            min_independent_episodes=4,
        ),
        prompt_active="客观信号当前处于触发状态",
        prompt_inactive="客观信号当前未触发",
        control_mode=control_mode,
        control_condition_index=control_condition_index,
        invalidation_conditions=("样本外失效",),
    )


def _build_17y_predictive_fixture(
    *,
    oos_positive: bool = True,
    oos_episodes: int = 4,
    dev_onset_offsets: tuple[int, ...] | None = None,
    signal_peak_value: float = 100.0,
) -> tuple[
    list[str],
    list[tuple[str, float]],
    dict[str, list[tuple[str, float]]],
    dict[str, risk.History],
]:
    """Construct a deterministic ~17-year (2010..2026) dataset crossing FINAL_OOS_START=2022-12-01
    with balanced `(CHANNEL_TREND, CHANNEL_CREDIT)` regime cells and well-separated episodes."""
    days = _trading_days(4300, start=date(2010, 1, 4))
    oos_idx = next(i for i, d in enumerate(days) if d >= ev_val.FINAL_OOS_START)
    assert oos_idx > 3200
    assert len(days) - oos_idx > 850

    # Place 12 well-separated Dev clusters spread cleanly across all 3 chronological folds
    # (and outside crisis windows for >= 10 of them) + configurable OOS clusters.
    if dev_onset_offsets is None:
        dev_starts = (
            180,
            400,
            620,
            840,
            1220,
            1440,
            1660,
            1880,
            2240,
            2460,
            2680,
            2900,
        )
    else:
        dev_starts = dev_onset_offsets

    oos_starts = tuple(oos_idx + 40 + 180 * j for j in range(oos_episodes))

    # Each cluster lasts 12 sessions with smooth ramp so ±20% thresholds around 50 (40..60) keep
    # the exact same cluster count and excess (plateau-friendly!).
    dev_rally_days: set[int] = set()
    for s in dev_starts:
        for k in range(s + 1, s + 64):
            dev_rally_days.add(k)

    oos_move_days: set[int] = set()
    for s in oos_starts:
        for k in range(s + 1, s + 64):
            oos_move_days.add(k)

    sig_vals: list[float] = [10.0] * len(days)
    for s in (*dev_starts, *oos_starts):
        for k in range(s, min(s + 12, len(days))):
            sig_vals[k] = signal_peak_value

    # Build prices with small deterministic background noise + clear positive lift on Dev onsets.
    rng = random.Random(20260101)
    prices: list[tuple[str, float]] = []
    p = 1000.0
    for i, d in enumerate(days):
        if i > 0:
            daily_ret = rng.gauss(0.00025, 0.004)
            if i in dev_rally_days:
                daily_ret += 0.0014
            elif i in oos_move_days:
                daily_ret += 0.0014 if oos_positive else -0.0014
            else:
                pass
            p *= 1.0 + daily_ret
        else:
            pass
        prices.append((d, p))

    # Balanced regime states: alternate blocks so ("normal", "normal") & ("alert", "normal") each
    # hold > 1000 Dev control days and > 15 non-overlapping 63d windows.
    trend_hist: risk.History = []
    credit_hist: risk.History = []
    for i, d in enumerate(days):
        block = (i // 180) % 2
        trend_hist.append((d, "normal" if block == 0 else "alert"))
        credit_hist.append((d, "normal"))

    series = {
        "SIG": list(zip(days, sig_vals, strict=True)),
        "SPX": prices,
    }
    states = {
        "CHANNEL_TREND": trend_hist,
        "CHANNEL_CREDIT": credit_hist,
    }
    return days, prices, series, states


def test_oos_mutation_garbage_and_truncation_byte_identical_invariance():
    """OOS 10x scaling, crash/NaN garbage, and hard truncation at oos_start MUST produce
    byte-identical Protocol v2 explore and descriptive reports."""
    days, prices, series, states = _build_17y_predictive_fixture()
    oos_idx = next(i for i, d in enumerate(days) if d >= ev_val.FINAL_OOS_START)

    # Multi-primitive composite: percentile, change, drawdown, channel_state, T+1 BAA10Y, event_ref
    baa_series = [(d, 2.5 if (i % 150 < 20) else 1.2) for i, d in enumerate(days)]
    series_full = {**series, "BAA10Y": baa_series}
    ref_spec = _make_spec(
        key="sub_baa",
        conditions=(ev.EventCondition(kind="value", reading="BAA10Y", op="ge", threshold=2.0),),
    )
    main_spec = _make_spec(
        key="composite_invariance",
        conditions=(
            ev.EventCondition(kind="percentile", reading="SIG", op="ge", threshold=70.0, window=60),
            ev.EventCondition(
                kind="change", reading="SPX", op="gt", threshold=-50.0, window=10, change_mode="pct"
            ),
            ev.EventCondition(
                kind="drawdown_from_high", reading="SPX", op="le", threshold=0.0, window=20
            ),
            ev.EventCondition(
                kind="channel_state", reading="CHANNEL_CREDIT", op="is", target_state="normal"
            ),
            ev.EventCondition(kind="event_ref", reading="sub_baa", op="is_false"),
        ),
    )
    avail = {"BAA10Y": "t1"}

    # Build 3 mutated/truncated copies of OOS (>= oos_start):
    # (1) 10x price & indicator spike; (2) crash + NaN garbage; (3) hard truncation at oos_start.
    prices_10x = prices[:oos_idx] + [(d, v * 10.0) for d, v in prices[oos_idx:]]
    prices_garbage = prices[:oos_idx] + [
        (d, float("nan") if idx % 2 == 0 else 0.001) for idx, (d, _) in enumerate(prices[oos_idx:])
    ]
    prices_trunc = prices[:oos_idx]

    series_10x = {
        "SIG": series_full["SIG"][:oos_idx]
        + [(d, 9999.0) for d, _ in series_full["SIG"][oos_idx:]],
        "SPX": prices_10x,
        "BAA10Y": baa_series[:oos_idx] + [(d, 99.0) for d, _ in baa_series[oos_idx:]],
    }
    series_garbage = {
        "SIG": series_full["SIG"][:oos_idx]
        + [(d, float("nan")) for d, _ in series_full["SIG"][oos_idx:]],
        "SPX": prices_garbage,
        "BAA10Y": baa_series[:oos_idx] + [(d, float("inf")) for d, _ in baa_series[oos_idx:]],
    }
    series_trunc = {k: v[:oos_idx] for k, v in series_full.items()}

    states_mut = {
        "CHANNEL_TREND": states["CHANNEL_TREND"][:oos_idx]
        + [(d, "high") for d, _ in states["CHANNEL_TREND"][oos_idx:]],
        "CHANNEL_CREDIT": states["CHANNEL_CREDIT"][:oos_idx]
        + [(d, "high") for d, _ in states["CHANNEL_CREDIT"][oos_idx:]],
    }
    states_trunc = {k: v[:oos_idx] for k, v in states.items()}

    for mode in ("explore", "descriptive"):
        base_rep = ev.validate_event_v2(
            main_spec,
            benchmark_prices=prices,
            series=series_full,
            states=states,
            avail_rules=avail,
            referenced_events={"sub_baa": ref_spec},
            mode=mode,
            n_perm_base=500,
            n_perm_adaptive=500,
        )
        assert base_rep.oos is None
        base_json = json.dumps(ev.validation_v2_to_dict(base_rep), sort_keys=True)

        for label, b_px, s_map, st_map in (
            ("10x", prices_10x, series_10x, states_mut),
            ("garbage", prices_garbage, series_garbage, states_mut),
            ("truncated", prices_trunc, series_trunc, states_trunc),
        ):
            mut_rep = ev.validate_event_v2(
                main_spec,
                benchmark_prices=b_px,
                series=s_map,
                states=st_map,
                avail_rules=avail,
                referenced_events={"sub_baa": ref_spec},
                mode=mode,
                n_perm_base=500,
                n_perm_adaptive=500,
            )
            mut_json = json.dumps(ev.validation_v2_to_dict(mut_rep), sort_keys=True)
            assert mut_json == base_json, f"OOS {label} mutated {mode} report!"


def test_cluster_onset_separation_and_causal_prefix_invariance():
    """Cluster episodes require `idx - last_triggered_idx >= h`; 300 straight days == 1 cluster."""
    assert ev_val.extract_cluster_onsets(list(range(300)), 63) == [0]
    # Gap 62 (91 - 29 == 62 < 63) merges into 1 cluster; gap 63 (92 - 29 == 63) splits into 2.
    assert ev_val.extract_cluster_onsets(list(range(0, 30)) + list(range(91, 121)), 63) == [0]
    assert ev_val.extract_cluster_onsets(list(range(0, 30)) + list(range(92, 122)), 63) == [0, 92]

    # Causal prefix invariance: adding any triggered indices >= T never alters onsets < T.
    prefix = list(range(10, 40)) + list(range(120, 150)) + list(range(260, 270))
    extended = prefix + list(range(270, 500)) + list(range(600, 620))
    onsets_prefix = ev_val.extract_cluster_onsets(prefix, 63)
    onsets_ext = [t for t in ev_val.extract_cluster_onsets(extended, 63) if t < 270]
    assert onsets_ext == onsets_prefix == [10, 120, 260]


def test_stars_and_bars_calibration_200_seeds_and_identical_construction():
    """200-seed Monte Carlo null calibration on random walk + AR(1) (100 sporadic + 100 persistent)
    MUST keep alpha=0.05 rejection rate <= 0.07 with identical eligibility/cluster mask."""
    n_days = 2400
    h = 63
    n_seeds = 200
    rejections = 0

    for seed in range(n_seeds):
        rng = random.Random(10_000 + seed)
        # Random walk prices with mild AR(1) return autocorrelation (phi = 0.08).
        prices = [100.0]
        prev_r = 0.0
        for _ in range(1, n_days):
            r = 0.08 * prev_r + rng.gauss(0.0003, 0.01)
            prev_r = r
            prices.append(prices[-1] * math.exp(r))

        metrics = ev_val.compute_forward_metrics(prices, h, "return")
        evaluable = [i for i in range(n_days - h) if metrics[i] is not None]
        # Independent random trigger process: half sporadic, half persistent (Markov bursts).
        triggered_mask = [False] * n_days
        if seed < n_seeds // 2:
            # Sporadic triggers
            for i in evaluable:
                if rng.random() < 0.006:
                    triggered_mask[i] = True
                else:
                    pass
        else:
            # Persistent clustered bursts (stay on for 10..35 days)
            i = 0
            while i < n_days - h:
                if rng.random() < 0.005:
                    dur = rng.randint(10, 35)
                    for k in range(i, min(i + dur, n_days - h)):
                        triggered_mask[k] = True
                    i += dur + rng.randint(63, 120)
                else:
                    i += 1

        onsets = [
            t
            for t in ev_val.extract_cluster_onsets(
                [i for i, flag in enumerate(triggered_mask) if flag], h
            )
            if t < n_days - h
        ]
        # Ensure at least 4 onsets in the null realization (standard conditional test)
        if len(onsets) < 4:
            onsets = sorted(rng.sample(range(n_days - h - 3 * (h - 1)), 4))
            onsets = [s + j * (h - 1) for j, s in enumerate(onsets)]
            triggered_mask = [i in set(onsets) for i in range(n_days)]
        else:
            pass

        # Verify identical construction: all observed onsets lie inside evaluable with gap >= h.
        eval_set = set(evaluable)
        assert all(t in eval_set for t in onsets)
        assert all(onsets[j + 1] - onsets[j] >= h for j in range(len(onsets) - 1))

        regime_cells: list[ev_val.RegimeCell] = [("normal", "normal")] * n_days
        baselines = ev_val.compute_regime_baselines(
            evaluable, metrics, triggered_mask, onsets, regime_cells, horizon=h
        )
        mu, level = baselines.resolve(("normal", "normal"))
        assert mu is not None and level == "joint"
        excess = {i: float(metrics[i]) - mu for i in evaluable}  # type: ignore[arg-type]

        spec_h = f"{seed:064x}"
        data_fp = f"{(seed + 1):064x}"
        res = ev_val.run_stars_and_bars_placebo(
            evaluable,
            excess,
            onsets,
            horizon=h,
            spec_hash=spec_h,
            data_fingerprint=data_fp,
            n_perm_base=199,
            n_perm_adaptive=199,
        )
        assert res.eligible_days == len(evaluable)
        assert res.k_onsets == len(onsets)
        if res.p_value <= 0.05:
            rejections += 1
        else:
            pass

    rejection_rate = rejections / n_seeds
    assert rejection_rate <= 0.07, f"Type-I error inflated: {rejection_rate:.3f} ({rejections}/200)"
    assert rejection_rate >= 0.01, f"Test collapsed to zero rejections: {rejection_rate:.3f}"


def test_placebo_adaptive_extension_determinism_and_exact_dp_sparse_fallback():
    """Verify deterministic adaptive 5,000 -> 20,000 extension AND exact uniform DP fallback on
    a sparse calendar with heavy holes."""
    # 1. Adaptive extension: strong synthetic signal triggers p < 0.01 -> extends to 20,000
    evaluable = list(range(2000))
    onsets = [100, 300, 500, 700, 900, 1100, 1300, 1500]
    onset_set = set(onsets)
    excess = {i: (8.0 if i in onset_set else 0.0) for i in evaluable}
    res1 = ev_val.run_stars_and_bars_placebo(
        evaluable,
        excess,
        onsets,
        horizon=63,
        spec_hash="a" * 64,
        data_fingerprint="b" * 64,
        n_perm_base=500,
        n_perm_adaptive=2000,
    )
    res2 = ev_val.run_stars_and_bars_placebo(
        evaluable,
        excess,
        onsets,
        horizon=63,
        spec_hash="a" * 64,
        data_fingerprint="b" * 64,
        n_perm_base=500,
        n_perm_adaptive=2000,
    )
    assert res1 == res2
    assert res1.extended_adaptive is True
    assert res1.n_perm == 2000
    assert res1.p_value == pytest.approx(1.0 / 2001.0)
    assert res1.sampler == "stars_and_bars"

    # 2. Sparse calendar: DP unranking exact uniformity check on small combinatorially exact set
    # Eligible indices = [0, 3, 6, 10, 13], h = 4, K = 2
    # Valid pairs (gap >= 4): (0,6),(0,10),(0,13),(3,10),(3,13),(6,10),(6,13) -> 7 exact pairs!
    sparse_elig = [0, 3, 6, 10, 13]
    next_idx, dp = ev_val._build_dp_unranker(sparse_elig, 2, 4)
    assert dp[2][0] == 7
    rng = random.Random(42)
    counts: Counter[tuple[int, int]] = Counter()
    draws = 7000
    for _ in range(draws):
        pair = tuple(ev_val._sample_dp_onsets(rng, sparse_elig, next_idx, dp, 2))
        assert pair[1] - pair[0] >= 4
        counts[pair] += 1  # type: ignore[index]
    assert len(counts) == 7
    for c in counts.values():
        assert 850 <= c <= 1150  # Expected 1000 ± ~150

    # Heavy holes force run_stars_and_bars_placebo to engage dp_exact seamlessly
    very_sparse = [i * 50 for i in range(25)]  # 25 points over span 1201 (~2% density)
    sparse_onsets = [very_sparse[2], very_sparse[8], very_sparse[14], very_sparse[20]]
    sparse_excess = {idx: (5.0 if idx in sparse_onsets else 0.0) for idx in very_sparse}
    sparse_res = ev_val.run_stars_and_bars_placebo(
        very_sparse,
        sparse_excess,
        sparse_onsets,
        horizon=63,
        spec_hash="c" * 64,
        data_fingerprint="d" * 64,
        n_perm_base=300,
        n_perm_adaptive=300,
    )
    assert sparse_res.sampler == "dp_exact"
    assert 0.0 < sparse_res.p_value <= 1.0


def test_regime_cell_anti_rediscovery_and_fallback_density_floors():
    """Restating CHANNEL_TREND MUST fail (100% fallback -> insufficient, or ~0 excess with noise);
    control cells must satisfy >= 252 days AND >= 4 non-overlapping h-day windows."""
    days, prices, series, states = _build_17y_predictive_fixture()

    # 1. Exact restatement of CHANNEL_TREND == "alert" -> 0 non-triggered alert controls ->
    # 100% fallback to unconditional -> incremental status == "insufficient" -> fail_dev!
    restate_spec = _make_spec(
        key="restate_trend",
        conditions=(
            ev.EventCondition(
                kind="channel_state", reading="CHANNEL_TREND", op="is", target_state="alert"
            ),
        ),
    )
    rep_restate = ev.validate_event_v2(
        restate_spec,
        benchmark_prices=prices,
        series=series,
        states=states,
        mode="explore",
        n_perm_base=300,
        n_perm_adaptive=300,
    )
    assert rep_restate.incremental.status == "insufficient"
    assert rep_restate.incremental.passed is False
    assert rep_restate.incremental.fallback_onset_share == 1.0
    assert rep_restate.dev_pass is False
    assert rep_restate.verdict == "fail_dev"

    # 2. Restating CHANNEL_TREND == "alert" + pure noise -> joint controls exist, excess ~ 0 -> fail
    rng = random.Random(77)
    noise_series = [(d, 1.0 if rng.random() < 0.05 else 0.0) for d in days]
    noisy_restate = _make_spec(
        key="restate_trend_noise",
        conditions=(
            ev.EventCondition(
                kind="channel_state", reading="CHANNEL_TREND", op="is", target_state="alert"
            ),
            ev.EventCondition(kind="value", reading="NOISE", op="ge", threshold=0.5),
        ),
    )
    rep_noisy = ev.validate_event_v2(
        noisy_restate,
        benchmark_prices=prices,
        series={**series, "NOISE": noise_series},
        states=states,
        mode="explore",
        n_perm_base=300,
        n_perm_adaptive=300,
    )
    assert rep_noisy.dev_pass is False
    assert rep_noisy.verdict == "fail_dev"

    # 3. Direct cell density floor check: 252 days with horizon=126 only packs 2 windows (< 4)!
    # Give ("normal", "normal") 548 days (= 5 non-overlapping 126d windows >= 4).
    evaluable = list(range(800))
    metrics = [1.0] * 800
    triggered = [False] * 800
    cells: list[ev_val.RegimeCell] = [
        ("high", "high") if i < 252 else ("normal", "normal") for i in range(800)
    ]
    tbl_h63 = ev_val.compute_regime_baselines(evaluable, metrics, triggered, [], cells, horizon=63)
    tbl_h126 = ev_val.compute_regime_baselines(
        evaluable, metrics, triggered, [], cells, horizon=126
    )
    assert ("high", "high") in tbl_h63.joint_means  # 252 days AND 4 windows (0,63,126,189)
    assert ("high", "high") not in tbl_h126.joint_means  # 252 days but only 2 windows (< 4)!

    # 4. Fallback share threshold: 2/8 = 25.0% passes; 3/8 = 37.5% fails (`insufficient`).
    # 2 in ("high","high"), 6 in ("normal","normal") -> 25% fallback
    onsets_ok = [300, 310, 320, 330, 340, 350, 10, 20]
    # 3 in ("high","high"), 5 in ("normal","normal") -> 37.5% fallback
    onsets_bad = [300, 310, 320, 330, 340, 10, 20, 30]
    inc_ok = ev_val.evaluate_incremental_coverage(onsets_ok, cells, tbl_h126)
    inc_bad = ev_val.evaluate_incremental_coverage(onsets_bad, cells, tbl_h126)
    assert inc_ok.status == "ok" and inc_ok.passed is True and inc_ok.fallback_onset_share == 0.25
    assert (
        inc_bad.status == "insufficient"
        and inc_bad.passed is False
        and inc_bad.fallback_onset_share == 0.375
    )


def test_leave_one_episode_out_and_40_percent_cap():
    """Verify exact LOO and 40% contribution cap across balanced, dominant, and mixed-sign cases."""
    ok = ev_val.evaluate_leave_one_episode_out([2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0])
    assert ok.passed is True
    assert ok.max_episode_share == pytest.approx(0.125)
    assert ok.mean_without_best_pp == pytest.approx(2.0)

    exact_40 = ev_val.evaluate_leave_one_episode_out([4.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    assert exact_40.passed is True
    assert exact_40.max_episode_share == pytest.approx(0.40)

    over_40 = ev_val.evaluate_leave_one_episode_out([4.5, 1.0, 1.0, 1.0, 1.0, 1.0, 0.5])
    assert over_40.passed is False
    assert over_40.max_episode_share == pytest.approx(0.45)

    mixed_fail = ev_val.evaluate_leave_one_episode_out([10.0, 2.0, -4.0, -3.0])
    assert mixed_fail.passed is False
    assert mixed_fail.max_episode_share == pytest.approx(2.0)
    assert mixed_fail.mean_without_best_pp is not None and mixed_fail.mean_without_best_pp < 0.0

    neg_total = ev_val.evaluate_leave_one_episode_out([3.0, -2.0, -2.0, -1.0])
    assert neg_total.passed is False
    assert neg_total.max_episode_share is None


def test_leave_one_crisis_out_uncovered_na_and_overlap_dropping():
    """GFC_2008 is N/A on 2010+ Dev; overlapping [t, t+h] windows drop cleanly; K' < 6 fails."""
    days = _trading_days(3300, start=date(2010, 1, 4))
    dev_days = [d for d in days if d < ev_val.FINAL_OOS_START]
    # Find an index whose [t, t+63] starts BEFORE COVID (2020-02-19) and overlaps into it!
    covid_idx = next(i for i, d in enumerate(dev_days) if d >= "2020-02-19")
    pre_covid_overlap = covid_idx - 20  # starts ~Jan 2020, ends Apr 2020 -> overlaps COVID!
    rate22_idx = next(i for i, d in enumerate(dev_days) if d >= "2022-03-01")

    onsets = [100, 300, 500, 700, 900, 1100, pre_covid_overlap, rate22_idx]
    excess_map = {t: 3.0 for t in onsets}
    res_ok = ev_val.evaluate_leave_one_crisis_out(dev_days, onsets, excess_map, horizon=63)
    by_key = {c.crisis_key: c for c in res_ok.crises}
    assert by_key["GFC_2008"].covered is False and by_key["GFC_2008"].status == "na"
    assert by_key["COVID_2020"].covered is True and by_key["COVID_2020"].dropped_episodes == 1
    assert by_key["COVID_2020"].remaining_episodes == 7 and by_key["COVID_2020"].status == "pass"
    assert by_key["RATE_SHOCK_2022"].covered is True
    assert by_key["RATE_SHOCK_2022"].dropped_episodes == 1
    assert res_ok.covered_crises == 2 and res_ok.passed is True

    # Dropping 3 onsets in COVID from 8 total leaves K' = 5 < 6 -> MUST FAIL!
    onsets_thin = [100, 300, 500, 700, 900, pre_covid_overlap, covid_idx, covid_idx + 10]
    res_thin = ev_val.evaluate_leave_one_crisis_out(
        dev_days, onsets_thin, {t: 3.0 for t in onsets_thin}, horizon=63
    )
    assert res_thin.passed is False
    assert next(c for c in res_thin.crises if c.crisis_key == "COVID_2020").remaining_episodes == 5

    # Uncovered dataset (2012..2018) has 0 covered crises -> fail-closed (never fake pass)!
    quiet_days = _trading_days(1500, start=date(2012, 1, 2))
    quiet_onsets = [100, 300, 500, 700, 900, 1100, 1250, 1400]
    res_quiet = ev_val.evaluate_leave_one_crisis_out(
        quiet_days, quiet_onsets, {t: 3.0 for t in quiet_onsets}, horizon=63
    )
    assert res_quiet.covered_crises == 0
    assert res_quiet.passed is False


def test_purged_3fold_walk_forward_purging_na_and_pass_rules():
    """3-fold purged WF purges cross-fold forward windows, marks <2 episodes N/A, requires >=2/3."""
    n = 1800
    h = 63
    dev_dates = _trading_days(n, start=date(2014, 1, 2))
    evaluable = list(range(n - h))
    cells: list[ev_val.RegimeCell] = [("normal", "normal")] * n

    # Fold boundaries: [0..600), [600..1200), [1200..1800).
    # Place 2 positive onsets in fold 0, 2 positive in fold 1, 2 negative in fold 2,
    # PLUS an onset at index 570 (570 + 63 = 633 >= 600 -> MUST be purged from fold 0!).
    onsets = [50, 250, 570, 680, 900, 1280, 1500]
    trig_mask = [i in set(onsets) for i in range(n)]
    metrics: list[float | None] = [0.0] * n
    for t in (50, 250, 680, 900):
        metrics[t] = 5.0
    for t in (1280, 1500):
        metrics[t] = -4.0
    metrics[570] = -100.0  # Huge negative value that WOULD ruin fold 0 if not purged!

    wf = ev_val.evaluate_purged_walk_forward(
        dev_dates,
        evaluable,
        onsets,
        metrics,
        trig_mask,
        cells,
        horizon=h,
        dir_sign=1,
        dev_price_limit_excl=n,
    )
    assert wf.folds[0].n_episodes == 2  # index 570 was purged!
    assert wf.folds[0].status == "pass"
    assert wf.folds[1].status == "pass"
    assert wf.folds[2].status == "fail"
    assert wf.evaluable_folds == 3 and wf.passing_folds == 2 and wf.passed is True

    # Only 1 evaluable fold (< 2) -> fails even if that 1 fold is positive.
    onsets_one_fold = [50, 250, 680]  # fold 0 has 2, fold 1 has 1 (N/A), fold 2 has 0 (N/A)
    wf_sparse = ev_val.evaluate_purged_walk_forward(
        dev_dates,
        evaluable,
        onsets_one_fold,
        metrics,
        [i in set(onsets_one_fold) for i in range(n)],
        cells,
        horizon=h,
        dir_sign=1,
        dev_price_limit_excl=n,
    )
    assert wf_sparse.folds[1].status == "na"
    assert wf_sparse.folds[2].status == "na"
    assert wf_sparse.evaluable_folds == 1
    assert wf_sparse.passed is False


def test_parameter_plateau_knife_edge_vs_smooth_and_pure_state_not_applicable():
    """Knife-edge fails ±20% plateau; smooth passes; pure state -> N/A; descriptive withholds."""
    # 1. Smooth signal (peak=100, threshold=50 -> -20%=40, +20%=60 both trigger cleanly) -> PASS
    days, prices, series, states = _build_17y_predictive_fixture(signal_peak_value=100.0)
    smooth_spec = _make_spec(
        key="smooth_sig",
        conditions=(ev.EventCondition(kind="value", reading="SIG", op="ge", threshold=50.0),),
    )
    rep_smooth = ev.validate_event_v2(
        smooth_spec,
        benchmark_prices=prices,
        series=series,
        states=states,
        mode="explore",
        n_perm_base=300,
        n_perm_adaptive=300,
    )
    assert rep_smooth.parameter_plateau is not None
    assert rep_smooth.parameter_plateau.status == "pass"
    assert rep_smooth.parameter_plateau.passed is True
    assert len(rep_smooth.parameter_plateau.variants) == 2

    # Descriptive mode deliberately withholds robustness gate verdicts and per-onset vectors.
    rep_desc = ev.validate_event_v2(
        smooth_spec,
        benchmark_prices=prices,
        series=series,
        states=states,
        mode="descriptive",
    )
    assert rep_desc.walk_forward is None
    assert rep_desc.leave_one_episode_out is None
    assert rep_desc.leave_one_crisis_out is None
    assert rep_desc.parameter_plateau is None
    assert rep_desc.placebo is None
    assert rep_desc.dev_onset_dates == ()
    assert rep_desc.dev_onset_excess_pp == ()
    assert rep_desc.failure_reasons == ()

    # 2. Knife-edge signal (peak=55, threshold=50 -> +20%=60 gets 0 episodes!) -> FAIL
    _, prices_ke, series_ke, states_ke = _build_17y_predictive_fixture(signal_peak_value=55.0)
    rep_ke = ev.validate_event_v2(
        smooth_spec,
        benchmark_prices=prices_ke,
        series=series_ke,
        states=states_ke,
        mode="explore",
        n_perm_base=300,
        n_perm_adaptive=300,
    )
    assert rep_ke.parameter_plateau is not None
    assert rep_ke.parameter_plateau.status == "fail"
    assert rep_ke.parameter_plateau.passed is False

    # 3. Pure state rule (zero numeric parameters) -> status == "not_applicable", passed is True
    pure_state_spec = _make_spec(
        key="pure_state",
        conditions=(
            ev.EventCondition(
                kind="channel_state", reading="CHANNEL_TREND", op="is", target_state="alert"
            ),
        ),
    )
    rep_state = ev.validate_event_v2(
        pure_state_spec,
        benchmark_prices=prices,
        series=series,
        states=states,
        mode="explore",
        n_perm_base=300,
        n_perm_adaptive=300,
    )
    assert rep_state.parameter_plateau is not None
    assert rep_state.parameter_plateau.status == "not_applicable"
    assert rep_state.parameter_plateau.passed is True
    assert rep_state.parameter_plateau.variants == ()


def test_two_level_simes_bh_fdr_hand_verified_dedup_and_spec_hash_invariants():
    """Verify exact hand-computed Simes + BH-FDR, duplicate hash dedup, family lock, and hash."""
    trials = [
        # Family A: 2 specs (p=0.005, 0.04) -> Simes = min(2*0.005/1=0.01, 2*0.04/2=0.04) = 0.010
        ev_val.FdrTrialInput("1" * 64, "fam_a", 0.005, True),
        ev_val.FdrTrialInput("1" * 64, "fam_a", 0.0001, False),  # Duplicate re-run ignored!
        ev_val.FdrTrialInput("2" * 64, "fam_a", 0.040, True),
        # Family B: 1 spec (p=0.055) -> Simes=0.055 (fails rank 2 direct 0.050, rescued by rank 3)
        ev_val.FdrTrialInput("3" * 64, "fam_b", 0.055, True),
        # Family C: 1 spec (p=0.070) -> Simes = 0.070 <= (3/4)*0.10 = 0.075 -> PASSES!
        ev_val.FdrTrialInput("4" * 64, "fam_c", 0.070, True),
        # Family D: 1 spec (p=0.200) -> Simes = 0.200 > 0.10 -> FAILS!
        ev_val.FdrTrialInput("5" * 64, "fam_d", 0.200, True),
    ]
    res = ev_val.evaluate_simes_bh_fdr(trials, alpha=0.10)
    assert res.m_families == 4
    assert res.passing_families == 3
    assert res.families["fam_a"].n_specs == 2
    assert res.families["fam_a"].simes_p == pytest.approx(0.010)
    assert res.families["fam_a"].q_value == pytest.approx(0.040)
    assert res.families["fam_a"].passed is True
    # BH step-up rescue: fam_b has p=0.055 > 0.050, yet passes because fam_c at rank 3 passes!
    assert res.families["fam_b"].passed is True
    assert res.families["fam_b"].q_value == pytest.approx(4 / 3 * 0.070)
    assert res.families["fam_c"].passed is True
    assert res.families["fam_d"].passed is False

    # Reassigning an existing spec_hash to a different hypothesis_family MUST raise ValueError.
    with pytest.raises(ValueError, match="hypothesis_family"):
        ev_val.evaluate_simes_bh_fdr(
            [
                ev_val.FdrTrialInput("a" * 64, "fam_1", 0.02, True),
                ev_val.FdrTrialInput("a" * 64, "fam_2", 0.02, False),
            ]
        )

    # Semantic spec_hash invariants: ignores key/name/rationale/prompts/gate floors; tracks math.
    s1 = _make_spec(key="k1", name="名称1", rationale="原理1", min_spread_pp=1.5)
    s2 = _make_spec(key="k2", name="名称2", rationale="原理2", min_spread_pp=3.0)
    s3 = _make_spec(key="k1", direction="worse")
    assert ev.compute_spec_hash(s1) == ev.compute_spec_hash(s2)
    assert len(ev.compute_spec_hash(s1)) == 64
    assert ev.compute_spec_hash(s1) != ev.compute_spec_hash(s3)

    # Transitive event_ref changes alter parent spec_hash.
    child_v1 = _make_spec(
        key="child",
        conditions=(ev.EventCondition(kind="value", reading="DXY", op="ge", threshold=100.0),),
    )
    child_v2 = _make_spec(
        key="child",
        conditions=(ev.EventCondition(kind="value", reading="DXY", op="ge", threshold=105.0),),
    )
    parent = _make_spec(
        key="parent",
        conditions=(ev.EventCondition(kind="event_ref", reading="child", op="is_true"),),
    )
    h1 = ev.compute_spec_hash(parent, referenced_events={"child": child_v1})
    h2 = ev.compute_spec_hash(parent, referenced_events={"child": child_v2})
    assert h1 != h2


def test_end_to_end_sealed_oos_promote_check_and_peek_contamination():
    """Full 17y promote_check pipeline: pass->promotable, 1 OOS->insufficient_oos, neg->fail_oos,
    peek > 3->contaminated fail_oos, Dev-fitted baselines only, failed FDR skips OOS."""
    days, prices, series, states = _build_17y_predictive_fixture(oos_positive=True, oos_episodes=4)
    spec = _make_spec(key="macro_v2_winner")

    # 1. Explore mode passes Dev and NEVER touches OOS.
    rep_explore = ev.validate_event_v2(
        spec,
        benchmark_prices=prices,
        series=series,
        states=states,
        mode="explore",
        hypothesis_family="fam_macro",
        n_perm_base=500,
        n_perm_adaptive=1000,
    )
    assert rep_explore.dev_pass is True
    assert rep_explore.verdict == "pass_dev"
    assert rep_explore.oos is None
    assert rep_explore.placebo is not None and rep_explore.placebo.p_value < 0.01

    # 2. Promote check passes Dev + FDR + Sealed OOS -> promotable!
    rep_prom = ev.validate_event_v2(
        spec,
        benchmark_prices=prices,
        series=series,
        states=states,
        mode="promote_check",
        hypothesis_family="fam_macro",
        oos_peek_count=1,
        n_perm_base=500,
        n_perm_adaptive=1000,
    )
    assert rep_prom.verdict == "promotable"
    assert rep_prom.dev_pass is True
    assert rep_prom.fdr_pass is True
    assert rep_prom.oos_pass is True
    assert rep_prom.oos is not None
    assert rep_prom.oos.status == "pass"
    assert rep_prom.oos.n_episodes == 4
    assert rep_prom.oos.oos_contaminated is False

    # 3. OOS peek count > 3 -> contaminated -> blocks promotion (`fail_oos`)!
    rep_contam = ev.validate_event_v2(
        spec,
        benchmark_prices=prices,
        series=series,
        states=states,
        mode="promote_check",
        hypothesis_family="fam_macro",
        oos_peek_count=4,
        n_perm_base=500,
        n_perm_adaptive=1000,
    )
    assert rep_contam.oos is not None and rep_contam.oos.oos_contaminated is True
    assert rep_contam.oos_pass is False
    assert rep_contam.verdict == "fail_oos"

    # 4. 0 or 1 OOS episode -> `insufficient_oos` (blocks promotion, not statistical failure).
    _, prices_1, series_1, states_1 = _build_17y_predictive_fixture(
        oos_positive=True, oos_episodes=1
    )
    rep_insuff = ev.validate_event_v2(
        spec,
        benchmark_prices=prices_1,
        series=series_1,
        states=states_1,
        mode="promote_check",
        hypothesis_family="fam_macro",
        n_perm_base=500,
        n_perm_adaptive=1000,
    )
    assert rep_insuff.verdict == "insufficient_oos"
    assert rep_insuff.oos is not None and rep_insuff.oos.n_episodes == 1
    assert rep_insuff.oos_pass is False

    # 5. Negative OOS direction -> `fail_oos`.
    _, prices_neg, series_neg, states_neg = _build_17y_predictive_fixture(
        oos_positive=False, oos_episodes=4
    )
    rep_neg = ev.validate_event_v2(
        spec,
        benchmark_prices=prices_neg,
        series=series_neg,
        states=states_neg,
        mode="promote_check",
        hypothesis_family="fam_macro",
        n_perm_base=500,
        n_perm_adaptive=1000,
    )
    assert rep_neg.verdict == "fail_oos"
    assert rep_neg.oos is not None and rep_neg.oos.status == "fail"

    # 6. Failed FDR (many junk families push BH below p) short-circuits WITHOUT peeking OOS!
    junk_trials = [
        ev_val.FdrTrialInput(f"{i:064x}", f"junk_fam_{i}", 0.50, True) for i in range(500)
    ]
    rep_fdr_fail = ev.validate_event_v2(
        spec,
        benchmark_prices=prices,
        series=series,
        states=states,
        mode="promote_check",
        hypothesis_family="fam_macro",
        prior_fdr_trials=junk_trials,
        n_perm_base=500,
        n_perm_adaptive=1000,
    )
    assert rep_fdr_fail.dev_pass is True
    assert rep_fdr_fail.fdr_pass is False
    assert rep_fdr_fail.verdict == "fail_fdr"
    assert rep_fdr_fail.oos is None  # Never peeks Sealed OOS after FDR failure!

    # 7. Sealed OOS uses Dev-fitted baselines ONLY (does not refit on OOS non-triggered days).
    # Verify directly via evaluate_sealed_oos: identical OOS onset returns give identical excess
    # regardless of OOS non-onset days!
    dev_tbl = ev_val.RegimeBaselineTable(
        joint_means={("normal", "normal"): 2.0},
        trend_means={"normal": 2.0},
        unconditional_mean=2.0,
        joint_counts={("normal", "normal"): (500, 8)},
        trend_counts={"normal": (500, 8)},
        unconditional_counts=(500, 8),
    )
    oos_dates = _trading_days(200, start=date(2023, 1, 2))
    oos_metrics_a: list[float | None] = [0.0] * 200
    oos_metrics_b: list[float | None] = [50.0] * 200  # Wildly different OOS background days!
    for idx in (10, 100):
        oos_metrics_a[idx] = 6.0
        oos_metrics_b[idx] = 6.0
    cells_oos: list[ev_val.RegimeCell] = [("normal", "normal")] * 200
    oos_a = ev_val.evaluate_sealed_oos(
        oos_dates, list(range(137)), [10, 100], oos_metrics_a, cells_oos, dev_tbl, dir_sign=1
    )
    oos_b = ev_val.evaluate_sealed_oos(
        oos_dates, list(range(137)), [10, 100], oos_metrics_b, cells_oos, dev_tbl, dir_sign=1
    )
    assert oos_a.mean_excess_pp == oos_b.mean_excess_pp == pytest.approx(4.0)
    assert oos_a.passed is True and oos_b.passed is True


def test_straddling_dev_cluster_does_not_create_fake_oos_onset():
    """An ongoing Dev cluster straddling FINAL_OOS_START MUST NOT create a fake OOS onset."""
    days, prices, series, states = _build_17y_predictive_fixture(oos_positive=True, oos_episodes=2)
    oos_idx = next(i for i, d in enumerate(days) if d >= ev_val.FINAL_OOS_START)
    # Add a long burst starting 15 sessions BEFORE oos_start and lasting 25 sessions INTO OOS.
    sig_mut = list(series["SIG"])
    for k in range(oos_idx - 15, oos_idx + 25):
        sig_mut[k] = (sig_mut[k][0], 100.0)
    spec = _make_spec(key="straddle_check")
    rep = ev.validate_event_v2(
        spec,
        benchmark_prices=prices,
        series={**series, "SIG": sig_mut},
        states=states,
        mode="promote_check",
        hypothesis_family="fam_straddle",
        n_perm_base=500,
        n_perm_adaptive=1000,
    )
    assert rep.oos is not None
    # The straddling cluster started at oos_idx - 15 (before OOS); the burst at oos_idx + 40 is
    # only 16 sessions after oos_idx + 24 (< 63), so it merges into that same pre-OOS cluster.
    # Only the separate OOS burst at oos_idx + 220 yields 1 fresh OOS onset -> insufficient_oos.
    assert rep.oos.n_episodes == 1
    assert rep.verdict == "insufficient_oos"


def test_forward_drawdown_monotonic_deque_matches_naive_and_worse_direction():
    """O(N) sliding-min drawdown matches naive min() bit-for-bit, and `direction='worse'` signs
    deeper drawdowns as positive excess."""
    rng = random.Random(12345)
    prices = [100.0]
    for _ in range(499):
        prices.append(prices[-1] * math.exp(rng.gauss(0.0, 0.015)))

    h = 63
    fast_dd = ev_val.compute_forward_metrics(prices, h, "drawdown")
    for i in range(len(prices)):
        if i + h < len(prices):
            expected = (min(prices[i : i + h + 1]) / prices[i] - 1.0) * 100.0
            assert fast_dd[i] == pytest.approx(expected, abs=1e-12)
        else:
            assert fast_dd[i] is None

    # Verify direction='worse' on drawdown: triggered -15% vs baseline -4% -> dir_sign=-1 -> +11 pp!
    dev_tbl = ev_val.RegimeBaselineTable(
        joint_means={("normal", "normal"): -4.0},
        trend_means={"normal": -4.0},
        unconditional_mean=-4.0,
        joint_counts={("normal", "normal"): (400, 6)},
        trend_counts={"normal": (400, 6)},
        unconditional_counts=(400, 6),
    )
    oos_dates = _trading_days(200, start=date(2023, 1, 2))
    metrics_dd: list[float | None] = [-4.0] * 200
    metrics_dd[10] = -15.0
    metrics_dd[100] = -12.0
    oos_dd = ev_val.evaluate_sealed_oos(
        oos_dates,
        list(range(137)),
        [10, 100],
        metrics_dd,
        [("normal", "normal")] * 200,
        dev_tbl,
        dir_sign=-1,
    )
    assert oos_dd.mean_excess_pp == pytest.approx(9.5)
    assert oos_dd.win_rate == pytest.approx(1.0)
    assert oos_dd.passed is True


def test_crisis_loo_uses_evaluable_span_not_benchmark_span_for_short_indicators():
    """Hydrogen ACT-ON-1 regression: short-history indicator (2012..2018 or 2018..2022) on a
    2007..2022 SPX benchmark MUST mark uncovered crises 'na' and never fake-pass."""
    days_2007 = _trading_days(4150, start=date(2007, 1, 2))
    dev_days = [d for d in days_2007 if d < ev_val.FINAL_OOS_START]
    p = 1000.0
    prices: list[tuple[str, float]] = []
    for i, d in enumerate(dev_days):
        if i > 0:
            p *= 1.0003
        else:
            pass
        prices.append((d, p))
    states: dict[str, risk.History] = {
        "CHANNEL_TREND": [(d, "normal") for d in dev_days],
        "CHANNEL_CREDIT": [(d, "normal") for d in dev_days],
    }

    # Case 1: indicator exists strictly in 2012..2018 -> ZERO crises covered -> fail-closed!
    sub_2012_2018 = [d for d in dev_days if "2012-01-02" <= d <= "2018-12-31"]
    sig_2012 = [(d, 100.0 if (idx % 120 < 10) else 10.0) for idx, d in enumerate(sub_2012_2018)]
    spec = _make_spec(key="short_2012")
    rep_quiet = ev.validate_event_v2(
        spec,
        benchmark_prices=prices,
        series={"SIG": sig_2012},
        states=states,
        mode="explore",
        n_perm_base=200,
        n_perm_adaptive=200,
    )
    assert rep_quiet.leave_one_crisis_out is not None
    assert rep_quiet.leave_one_crisis_out.covered_crises == 0
    assert rep_quiet.leave_one_crisis_out.passed is False
    assert all(c.status == "na" for c in rep_quiet.leave_one_crisis_out.crises)

    # Case 2: indicator starts in 2018-06..2022-11 -> GFC_2008 is 'na', COVID & 2022 covered!
    sub_2018 = [d for d in dev_days if d >= "2018-06-01"]
    sig_2018 = [(d, 100.0 if (idx % 100 < 10) else 10.0) for idx, d in enumerate(sub_2018)]
    rep_2018 = ev.validate_event_v2(
        spec,
        benchmark_prices=prices,
        series={"SIG": sig_2018},
        states=states,
        mode="explore",
        n_perm_base=200,
        n_perm_adaptive=200,
    )
    assert rep_2018.leave_one_crisis_out is not None
    by_key = {c.crisis_key: c for c in rep_2018.leave_one_crisis_out.crises}
    assert by_key["GFC_2008"].covered is False and by_key["GFC_2008"].status == "na"
    assert by_key["COVID_2020"].covered is True
    assert by_key["RATE_SHOCK_2022"].covered is True


def test_condition_subset_placebo_calibration_no_drift_bias():
    """Opus ACT-ON-1 regression: in `condition_subset`, if base condition A has strong positive
    drift and B is pure noise, placebo MUST draw only from A-true days (well-calibrated <= 10%)."""
    days = _trading_days(2200, start=date(2013, 1, 2))
    a_days = {i for block in range(0, 2200, 200) for i in range(block, min(block + 90, 2200))}
    a_series = [(d, 1.0 if i in a_days else 0.0) for i, d in enumerate(days)]
    states: dict[str, risk.History] = {
        "CHANNEL_TREND": [(d, "normal") for d in days],
        "CHANNEL_CREDIT": [(d, "normal") for d in days],
    }
    spec = _make_spec(
        key="subset_noise_check",
        conditions=(
            ev.EventCondition(kind="value", reading="COND_A", op="ge", threshold=0.5),
            ev.EventCondition(kind="value", reading="NOISE_B", op="ge", threshold=0.5),
        ),
        control_mode="condition_subset",
        control_condition_index=0,
    )

    rejections = 0
    seeds = 40
    for seed in range(seeds):
        rng = random.Random(50_000 + seed)
        # Base condition A carries huge +0.25%/day extra drift; non-A days drift flat.
        p = 1000.0
        prices: list[tuple[str, float]] = []
        for i, d in enumerate(days):
            if i > 0:
                drift = 0.0025 if i in a_days else 0.0
                p *= math.exp(drift + rng.gauss(0.0, 0.01))
            else:
                pass
            prices.append((d, p))
        # B is completely independent random noise inside A.
        b_series = [(d, 1.0 if rng.random() < 0.012 else 0.0) for d in days]
        rep = ev.validate_event_v2(
            spec,
            benchmark_prices=prices,
            series={"COND_A": a_series, "NOISE_B": b_series},
            states=states,
            mode="explore",
            n_perm_base=199,
            n_perm_adaptive=199,
        )
        if rep.placebo is not None and rep.placebo.p_value <= 0.10:
            rejections += 1
        else:
            pass
    # Under nominal 10% level on 40 seeds, expected rejections ~4 (previously 39/40 when biased!).
    assert rejections <= 10, f"condition_subset placebo biased: {rejections}/40 rejections"


def test_benjamini_bogomolov_blocks_weak_sibling_in_passing_family():
    """Opus ACT-ON-2 regression: a weak candidate (p=0.09) cannot ride coattails of a strong
    sibling (p=0.001) in a passing family when selective level alpha*(R/M) is stricter."""
    trials = [
        ev_val.FdrTrialInput("1" * 64, "fam_star", 0.001, True),
        ev_val.FdrTrialInput("2" * 64, "fam_star", 0.090, True),
        ev_val.FdrTrialInput("3" * 64, "fam_null_1", 0.50, True),
        ev_val.FdrTrialInput("4" * 64, "fam_null_2", 0.60, True),
        ev_val.FdrTrialInput("5" * 64, "fam_null_3", 0.70, True),
        ev_val.FdrTrialInput("6" * 64, "fam_null_4", 0.80, True),
    ]
    res = ev_val.evaluate_simes_bh_fdr(trials, alpha=0.10)
    # Stage 1: M=5, fam_star Simes = 2*0.001/1 = 0.002 <= (1/5)*0.10 = 0.02 -> R=1 family passes!
    assert res.m_families == 5
    assert res.passing_families == 1
    assert res.families["fam_star"].passed is True
    # Stage 2: alpha_within = 0.10 * (1/5) = 0.02.
    # Sibling 1 (p=0.001 <= 0.01) PASSES; weak candidate 2 (p=0.09 > 0.02) FAILS!
    assert res.specs["1" * 64].passed is True
    assert res.specs["2" * 64].family_passed is True
    assert res.specs["2" * 64].passed is False
    assert res.specs["2" * 64].within_family_alpha == pytest.approx(0.02)


def test_canonical_spec_hash_invariant_to_condition_order_and_ref_renaming():
    """Opus ACT-ON-3 regression: condition order, case, and referenced event key renames MUST
    yield the identical canonical `spec_hash`."""
    c_a = ev.EventCondition(kind="value", reading="dxy", op="ge", threshold=105.0)
    c_b = ev.EventCondition(kind="value", reading="VIX", op="ge", threshold=20.0)
    s_ab = _make_spec(
        key="order_ab",
        conditions=(c_a, c_b),
        control_mode="condition_subset",
        control_condition_index=0,
    )
    s_ba = _make_spec(
        key="order_ba",
        conditions=(c_b, ev.EventCondition(kind="value", reading="DXY", op="ge", threshold=105.0)),
        control_mode="condition_subset",
        control_condition_index=1,
    )
    assert ev.compute_spec_hash(s_ab) == ev.compute_spec_hash(s_ba)

    # Renaming referenced sub-event MUST NOT alter parent spec_hash.
    child_a = _make_spec(
        key="child_old_name",
        conditions=(ev.EventCondition(kind="value", reading="DXY", op="ge", threshold=100.0),),
    )
    child_b = _make_spec(
        key="child_brand_new_name",
        conditions=(ev.EventCondition(kind="value", reading="DXY", op="ge", threshold=100.0),),
    )
    p1 = _make_spec(
        key="p_old",
        conditions=(ev.EventCondition(kind="event_ref", reading="child_old_name", op="is_true"),),
    )
    p2 = _make_spec(
        key="p_new",
        conditions=(
            ev.EventCondition(kind="event_ref", reading="child_brand_new_name", op="is_true"),
        ),
    )
    assert ev.compute_spec_hash(p1, referenced_events={"child_old_name": child_a}) == (
        ev.compute_spec_hash(p2, referenced_events={"child_brand_new_name": child_b})
    )


def test_walk_forward_excludes_prior_fold_boundary_onset_post_event_window():
    """Opus ACT-ON-4 regression: an onset purged near the end of fold 0 MUST still have its
    `[t, t + h)` post-event window excluded from fold 1's control baseline."""
    n = 1800
    h = 63
    dev_dates = _trading_days(n, start=date(2014, 1, 2))
    evaluable = list(range(n - h))
    cells: list[ev_val.RegimeCell] = [("normal", "normal")] * n

    # Fold 0: [0..600), Fold 1: [600..1200), Fold 2: [1200..1800).
    # Boundary onset at t=580 (purged from fold 0 since 580+63 >= 600) has post-event days
    # 600..642 inside fold 1! Put a huge +500% spike on days 600..642; if excluded properly,
    # fold 1 baseline stays 0.0 and fold 1 onsets (+5.0) pass cleanly; if leaked into controls,
    # fold 1 baseline explodes above +30% and fold 1 fails!
    onsets = [50, 250, 580, 720, 950, 1280, 1500]
    trig_mask = [i in set(onsets) for i in range(n)]
    metrics: list[float | None] = [0.0] * n
    for j in range(600, 580 + h):
        metrics[j] = 500.0
    for t in (50, 250, 720, 950, 1280, 1500):
        metrics[t] = 5.0

    wf = ev_val.evaluate_purged_walk_forward(
        dev_dates,
        evaluable,
        onsets,
        metrics,
        trig_mask,
        cells,
        horizon=h,
        dir_sign=1,
        dev_price_limit_excl=n,
        all_dev_onsets=onsets,
    )
    assert wf.folds[1].status == "pass"
    assert wf.folds[1].mean_excess_pp == pytest.approx(5.0, abs=1e-6)


def test_plateau_percentile_tail_symmetry_and_zero_threshold_additive_perturbation():
    """Opus ACT-ON-5 & ACT-ON-6 regression: `gt 95` perturbs symmetrically to `lt 5`, and
    `threshold == 0.0` gets additive ±0.20*dev_std perturbation instead of silent N/A skip."""
    days = _trading_days(200, start=date(2018, 1, 2))
    dev_series = {"X": [(d, float((i % 21) - 10)) for i, d in enumerate(days)]}

    # 1. Tail symmetry: gt 95 -> 94 and 96; lt 5 -> 4 and 6 (identical 1-pt tail distance!).
    s_hi = _make_spec(
        conditions=(
            ev.EventCondition(kind="percentile", reading="X", op="gt", threshold=95.0, window=50),
        )
    )
    s_lo = _make_spec(
        conditions=(
            ev.EventCondition(kind="percentile", reading="X", op="lt", threshold=5.0, window=50),
        )
    )
    hi_thrs = sorted(
        entry[5] for entry in ev._build_plateau_specs(s_hi, dev_series) if entry[2] == "threshold"
    )
    lo_thrs = sorted(
        entry[5] for entry in ev._build_plateau_specs(s_lo, dev_series) if entry[2] == "threshold"
    )
    assert hi_thrs == pytest.approx([94.0, 96.0])
    assert lo_thrs == pytest.approx([4.0, 6.0])

    # 2. Zero threshold (`value > 0.0` with no window) gets real additive ±0.20*dev_std variants!
    s_zero = _make_spec(
        conditions=(ev.EventCondition(kind="value", reading="X", op="gt", threshold=0.0),)
    )
    zero_vars = ev._build_plateau_specs(s_zero, dev_series)
    assert len(zero_vars) == 2
    assert zero_vars[0][5] < 0.0 < zero_vars[1][5]
    assert abs(zero_vars[0][5]) == pytest.approx(abs(zero_vars[1][5]))


def test_contaminated_oos_short_circuits_without_touching_or_leaking_oos_data():
    """Opus ACT-ON-7 regression: when `oos_peek_count > 3`, promote_check MUST short-circuit
    BEFORE reading OOS data (zero leaked OOS stats, even on 1-episode or corrupted OOS)."""
    days, prices, series, states = _build_17y_predictive_fixture(oos_positive=True, oos_episodes=1)
    oos_idx = next(i for i, d in enumerate(days) if d >= ev_val.FINAL_OOS_START)
    # Corrupt OOS with NaNs to prove OOS is never read when contaminated!
    corrupt_prices = prices[:oos_idx] + [(d, float("nan")) for d, _ in prices[oos_idx:]]
    spec = _make_spec(key="contam_short_circuit")
    rep = ev.validate_event_v2(
        spec,
        benchmark_prices=corrupt_prices,
        series=series,
        states=states,
        mode="promote_check",
        hypothesis_family="fam_contam",
        oos_peek_count=4,
        n_perm_base=500,
        n_perm_adaptive=1000,
    )
    assert rep.verdict == "fail_oos"
    assert rep.oos is not None
    assert rep.oos.oos_contaminated is True
    assert rep.oos.status == "fail"  # Not hidden behind insufficient_oos!
    assert rep.oos.evaluable_days == 0
    assert rep.oos.n_episodes == 0
    assert rep.oos.mean_excess_pp is None
    assert rep.oos.win_rate is None
    assert rep.oos.onset_dates == ()
    assert rep.oos.onset_excess_pp == ()
