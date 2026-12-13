"""Comprehensive determinism, anti-OOS-oracle, causality, stress-monotonicity, and perf tests
for `app.domain.monte_carlo` (Wave 3C / `mc-v1.0`).
"""

from __future__ import annotations

import json
import math
import time
import tracemalloc
from datetime import date, timedelta

import numpy as np
import pytest

from app.domain import monte_carlo as mc
from app.domain import quant_math as qm


def _trading_dates(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _assert_json_safe(payload: dict) -> str:
    dumped = json.dumps(payload, allow_nan=False)
    assert isinstance(dumped, str)
    return dumped


def _simulate_four_regime_series(
    *,
    seed: int,
    n_obs: int,
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Generate paired (strategy, benchmark) returns and causal 4-state regime labels."""
    rng = np.random.Generator(np.random.PCG64(seed))
    regimes: list[str] = []
    strat = np.empty(n_obs, dtype=np.float64)
    bench = np.empty(n_obs, dtype=np.float64)

    # Deterministic realistic regime spells across the sample.
    pattern = [
        ("low_vol", 120),
        ("normal_vol", 150),
        ("high_vol", 55),
        ("crisis", 35),
        ("normal_vol", 140),
        ("low_vol", 110),
        ("high_vol", 45),
        ("crisis", 30),
    ]
    params = {
        "low_vol": (0.0006, 0.006, 0.0005, 0.007),
        "normal_vol": (0.0004, 0.010, 0.0003, 0.011),
        "high_vol": (-0.0003, 0.018, -0.0004, 0.020),
        "crisis": (-0.0022, 0.032, -0.0028, 0.035),
    }

    idx = 0
    pat_i = 0
    while idx < n_obs:
        reg_name, length = pattern[pat_i % len(pattern)]
        pat_i += 1
        take = min(length, n_obs - idx)
        mu_s, sd_s, mu_b, sd_b = params[reg_name]
        common = rng.standard_normal(size=take)
        idio = rng.standard_normal(size=take)
        bench[idx : idx + take] = np.clip(mu_b + sd_b * common, -0.25, 0.25)
        strat[idx : idx + take] = np.clip(
            mu_s + sd_s * (0.85 * common + math.sqrt(1.0 - 0.85**2) * idio),
            -0.25,
            0.25,
        )
        regimes.extend([reg_name] * take)
        idx += take
    return strat, bench, regimes


# ---------------------------------------------------------------------------
# 1. Determinism, Seed Locking & Exact Chunk-Size Invariance
# ---------------------------------------------------------------------------


def test_seed_derivation_and_exact_chunk_invariance_across_all_engines() -> None:
    s1, h1 = mc.derive_mc_seed("abc123", "fp999", {"b": 2, "a": 1.0}, "stationary_block_bootstrap")
    s2, h2 = mc.derive_mc_seed("abc123", "fp999", {"a": 1.0, "b": 2}, "stationary_block_bootstrap")
    s3, h3 = mc.derive_mc_seed("abc123", "fp999", {"a": 1.0, "b": 2}, "circular_block_bootstrap")
    assert (s1, h1) == (s2, h2)
    assert len(h1) == 16
    assert (s1, h1) != (s3, h3)

    strat, bench, regimes = _simulate_four_regime_series(seed=101, n_obs=450)

    # Engine 1 (Stationary & CBB): chunk_size=250 vs chunk_size=1000 => BYTE-IDENTICAL!
    for method in ("stationary", "cbb"):
        rep_250 = mc.run_block_bootstrap_mc(
            strat,
            benchmark_returns=bench,
            method=method,
            mean_block_length=21,
            n_paths=600,
            horizon_sessions=252,
            chunk_size=250,
            spec_hash="spec_chunk_test",
        )
        rep_1000 = mc.run_block_bootstrap_mc(
            strat,
            benchmark_returns=bench,
            method=method,
            mean_block_length=21,
            n_paths=600,
            horizon_sessions=252,
            chunk_size=1000,
            spec_hash="spec_chunk_test",
        )
        assert rep_250.valid is True
        assert rep_250.mc_seed == rep_1000.mc_seed
        assert _assert_json_safe(rep_250.to_dict()) == _assert_json_safe(rep_1000.to_dict())

    # Engine 2a (Timing-Jitter): chunk_size=137 vs chunk_size=500 => BYTE-IDENTICAL!
    w_2d = np.zeros((200, 2), dtype=np.float64)
    for t in range(200):
        w_2d[t, 0] = 0.6 if (t // 20) % 2 == 0 else 0.0
        w_2d[t, 1] = 0.4 if (t // 20) % 2 == 0 else 0.2
    asset_r = np.column_stack([strat[:200], bench[:200]])
    rep_j1 = mc.run_execution_fragility_mc(
        w_2d, asset_r, benchmark_returns=bench[:200], n_paths=300, chunk_size=137
    )
    rep_j2 = mc.run_execution_fragility_mc(
        w_2d, asset_r, benchmark_returns=bench[:200], n_paths=300, chunk_size=500
    )
    assert rep_j1.valid is True
    assert _assert_json_safe(rep_j1.to_dict()) == _assert_json_safe(rep_j2.to_dict())

    # Engine 3a (Regime-Markov Stress): chunk_size=120 vs chunk_size=400 => BYTE-IDENTICAL!
    rep_m1 = mc.run_vol_stress_mc(
        strat,
        regimes,
        benchmark_returns=bench,
        scenario="crisis_2x_overweight",
        n_paths=400,
        horizon_sessions=252,
        chunk_size=120,
    )
    rep_m2 = mc.run_vol_stress_mc(
        strat,
        regimes,
        benchmark_returns=bench,
        scenario="crisis_2x_overweight",
        n_paths=400,
        horizon_sessions=252,
        chunk_size=400,
    )
    assert rep_m1.valid is True
    assert _assert_json_safe(rep_m1.to_dict()) == _assert_json_safe(rep_m2.to_dict())

    # Engine 3b (GARCH-FHS & Student-t): chunk_size=150 vs chunk_size=500 => BYTE-IDENTICAL!
    for innov in ("empirical_fhs", "student_t"):
        rep_g1 = mc.run_garch_fhs_stress_mc(
            strat,
            benchmark_returns=bench,
            innovations=innov,
            vol_scale=1.25,
            n_paths=350,
            horizon_sessions=252,
            chunk_size=150,
        )
        rep_g2 = mc.run_garch_fhs_stress_mc(
            strat,
            benchmark_returns=bench,
            innovations=innov,
            vol_scale=1.25,
            n_paths=350,
            horizon_sessions=252,
            chunk_size=500,
        )
        assert rep_g1.valid is True
        assert _assert_json_safe(rep_g1.to_dict()) == _assert_json_safe(rep_g2.to_dict())


# ---------------------------------------------------------------------------
# 2. Vectorized Chunk Metric Parity vs `quant_math` Ground Truth
# ---------------------------------------------------------------------------


def test_vectorized_chunk_metrics_match_quant_math_exact() -> None:
    rng = np.random.Generator(np.random.PCG64(202))
    paths = rng.normal(0.0002, 0.015, size=(25, 180))
    # Include special edge paths: monotonic up, strictly down, and exact zero.
    paths[0, :] = 0.002
    paths[1, :] = -0.005
    paths[2, :] = 0.0
    fan_steps = mc._build_fan_steps(180, 21)
    chunk_m = mc._evaluate_chunk_metrics(paths, None, fan_steps)

    for i in range(25):
        tuw_ref = qm.compute_time_under_water(paths[i])
        drag_ref = qm.compute_volatility_drag(paths[i])
        assert tuw_ref.valid is True and drag_ref.valid is True
        assert chunk_m["max_tuw"][i] == float(tuw_ref.max_tuw_sessions or 0)
        assert chunk_m["max_dd_pct"][i] == pytest.approx(tuw_ref.max_drawdown_pct, abs=1e-9)
        assert chunk_m["cagr_pct"][i] == pytest.approx(drag_ref.geom_cagr_pct, abs=1e-9)


# ---------------------------------------------------------------------------
# 3. Mandatory Anti-OOS-Oracle Truncation Tests Across ALL 3 Engines
# ---------------------------------------------------------------------------


def test_anti_oos_oracle_truncation_byte_identical_across_all_engines() -> None:
    """Mutating or appending data >= '2022-12-01' produces BYTE-IDENTICAL reports in dev_only."""
    # Start 2020-01-02 for 1,000 trading days -> crosses 2022-12-01 cleanly (~760 Dev + ~240 OOS).
    dates_full = _trading_dates(date(2020, 1, 2), 1000)
    oos_start_idx = next(i for i, d in enumerate(dates_full) if d >= "2022-12-01")
    assert oos_start_idx > 500 and oos_start_idx < 900

    strat, bench, regimes = _simulate_four_regime_series(seed=303, n_obs=1000)

    # Variant B: violently mutate OOS slice (>= 2022-12-01) with 10x shocks + NaNs + regime flips.
    strat_mut: list[float | None] = strat.tolist()
    bench_mut: list[float | None] = bench.tolist()
    regimes_mut = list(regimes)
    for k in range(oos_start_idx, len(dates_full)):
        strat_mut[k] = float(strat[k]) * 10.0 if k % 5 != 0 else float("nan")
        bench_mut[k] = -0.15 if k % 3 == 0 else None
        regimes_mut[k] = "crisis"

    # Variant C: append 120 brand-new future OOS sessions beyond dates_full!
    dates_ext = _trading_dates(date(2020, 1, 2), 1120)
    strat_ext = strat.tolist() + [0.05] * 120
    bench_ext = bench.tolist() + [-0.04] * 120
    regimes_ext = list(regimes) + ["crisis"] * 120

    # --- Engine 1: Block Bootstrap (with auto block length!) ---
    e1_base = mc.run_block_bootstrap_mc(
        strat,
        benchmark_returns=bench,
        dates=dates_full,
        n_paths=400,
        horizon_sessions=252,
        split="dev_only",
    )
    e1_mut = mc.run_block_bootstrap_mc(
        strat_mut,
        benchmark_returns=bench_mut,
        dates=dates_full,
        n_paths=400,
        horizon_sessions=252,
        split="dev_only",
    )
    e1_ext = mc.run_block_bootstrap_mc(
        strat_ext,
        benchmark_returns=bench_ext,
        dates=dates_ext,
        n_paths=400,
        horizon_sessions=252,
        split="dev_only",
    )
    assert e1_base.valid is True and e1_base.n_obs_input == oos_start_idx
    assert _assert_json_safe(e1_base.to_dict()) == _assert_json_safe(e1_mut.to_dict())
    assert _assert_json_safe(e1_base.to_dict()) == _assert_json_safe(e1_ext.to_dict())

    # Positive control: full_unsealed DOES change when OOS is extended.
    e1_full_base = mc.run_block_bootstrap_mc(
        strat,
        benchmark_returns=bench,
        dates=dates_full,
        n_paths=400,
        horizon_sessions=252,
        split="full_unsealed",
    )
    e1_full_ext = mc.run_block_bootstrap_mc(
        strat_ext,
        benchmark_returns=bench_ext,
        dates=dates_ext,
        n_paths=400,
        horizon_sessions=252,
        split="full_unsealed",
    )
    assert e1_full_base.to_dict() != e1_full_ext.to_dict()

    # --- Engine 2a: Timing-Jitter & Friction-Shock ---
    w_full = np.where((np.arange(1000) // 15) % 2 == 0, 0.8, 0.2)[:, np.newaxis]
    r_full = strat[:, np.newaxis]
    w_mut: list[list[float | None]] = w_full.tolist()
    r_mut: list[list[float | None]] = r_full.tolist()
    for k in range(oos_start_idx, 1000):
        w_mut[k] = [None]
        r_mut[k] = [float("nan")]

    e2_base = mc.run_execution_fragility_mc(
        w_full, r_full, benchmark_returns=bench, dates=dates_full, n_paths=200, split="dev_only"
    )
    e2_mut = mc.run_execution_fragility_mc(
        w_mut, r_mut, benchmark_returns=bench_mut, dates=dates_full, n_paths=200, split="dev_only"
    )
    assert e2_base.valid is True and e2_base.n_obs_input == oos_start_idx
    assert _assert_json_safe(e2_base.to_dict()) == _assert_json_safe(e2_mut.to_dict())

    # --- Engine 3a: Regime-Markov Stress ---
    e3a_base = mc.run_vol_stress_mc(
        strat,
        regimes,
        benchmark_returns=bench,
        dates=dates_full,
        scenario="crisis_2x_overweight",
        n_paths=300,
        horizon_sessions=252,
        split="dev_only",
    )
    e3a_mut = mc.run_vol_stress_mc(
        strat_mut,
        regimes_mut,
        benchmark_returns=bench_mut,
        dates=dates_full,
        scenario="crisis_2x_overweight",
        n_paths=300,
        horizon_sessions=252,
        split="dev_only",
    )
    e3a_ext = mc.run_vol_stress_mc(
        strat_ext,
        regimes_ext,
        benchmark_returns=bench_ext,
        dates=dates_ext,
        scenario="crisis_2x_overweight",
        n_paths=300,
        horizon_sessions=252,
        split="dev_only",
    )
    assert e3a_base.valid is True and e3a_base.n_obs_input == oos_start_idx
    assert _assert_json_safe(e3a_base.to_dict()) == _assert_json_safe(e3a_mut.to_dict())
    assert _assert_json_safe(e3a_base.to_dict()) == _assert_json_safe(e3a_ext.to_dict())

    # --- Engine 3b: GARCH(1,1) FHS & Student-t Stress ---
    for innov in ("empirical_fhs", "student_t"):
        e3b_base = mc.run_garch_fhs_stress_mc(
            strat,
            benchmark_returns=bench,
            dates=dates_full,
            innovations=innov,
            n_paths=300,
            horizon_sessions=252,
            split="dev_only",
        )
        e3b_mut = mc.run_garch_fhs_stress_mc(
            strat_mut,
            benchmark_returns=bench_mut,
            dates=dates_full,
            innovations=innov,
            n_paths=300,
            horizon_sessions=252,
            split="dev_only",
        )
        e3b_ext = mc.run_garch_fhs_stress_mc(
            strat_ext,
            benchmark_returns=bench_ext,
            dates=dates_ext,
            innovations=innov,
            n_paths=300,
            horizon_sessions=252,
            split="dev_only",
        )
        assert e3b_base.valid is True and e3b_base.n_obs_input == oos_start_idx
        assert _assert_json_safe(e3b_base.to_dict()) == _assert_json_safe(e3b_mut.to_dict())
        assert _assert_json_safe(e3b_base.to_dict()) == _assert_json_safe(e3b_ext.to_dict())


# ---------------------------------------------------------------------------
# 4. Engine 1: Paired Block Bootstrap Alpha Preservation & Quantile Ordering
# ---------------------------------------------------------------------------


def test_paired_block_bootstrap_preserves_alpha_and_monotonic_tail_probs() -> None:
    rng = np.random.Generator(np.random.PCG64(404))
    bench = rng.normal(0.0003, 0.011, size=600)
    # Strategy has exact +4 bps/day (+10.1% ann) alpha over paired Benchmark B.
    strat = bench + 0.0004

    rep = mc.run_block_bootstrap_mc(
        strat,
        benchmark_returns=bench,
        method="stationary",
        mean_block_length=None,  # test auto Politis-White block length
        n_paths=1_000,
        horizon_sessions=252,
    )
    assert rep.valid is True
    assert rep.mean_block_length is not None
    assert mc.MIN_AUTO_BLOCK <= rep.mean_block_length <= mc.MAX_AUTO_BLOCK
    assert rep.active_cagr_pp is not None and rep.active_cagr_pp.p50 > 8.0
    assert rep.prob_underperform_bench_b is not None and rep.prob_underperform_bench_b < 0.01

    # Quantile monotonicity check.
    assert rep.terminal_return_pct is not None
    tq = rep.terminal_return_pct
    assert tq.p01 <= tq.p05 <= tq.p25 <= tq.p50 <= tq.p75 <= tq.p95 <= tq.p99

    # Drawdown exceedance probabilities must be monotonically non-increasing in threshold.
    dd_probs = [rep.prob_dd_exceeds[str(k)] for k in (10, 15, 20, 30, 40, 50)]
    for i in range(len(dd_probs) - 1):
        assert dd_probs[i] >= dd_probs[i + 1]

    # Fan chart endpoints & paired benchmark curve.
    assert rep.equity_fan[0].step_session == 0
    assert rep.equity_fan[0].p50 == 1.0
    assert rep.equity_fan[-1].step_session == 252
    assert rep.equity_fan[-1].bench_b_p50 is not None
    assert rep.equity_fan[-1].p50 > rep.equity_fan[-1].bench_b_p50


# ---------------------------------------------------------------------------
# 5. Engine 2: Causal Non-Negative Timing-Jitter & Joint Parameter Perturbation
# ---------------------------------------------------------------------------


def test_timing_jitter_strict_non_negative_causality_and_monotonic_freshness() -> None:
    """Prove `w_eff[t]` never leaks `t+1` weights and stale delays never overwrite newer ones."""
    n_obs = 60
    cutoff = 30
    w_base = np.zeros((n_obs, 1), dtype=np.float64)
    w_base[10:25, 0] = 1.0
    w_base[cutoff + 1 :, 0] = 0.0

    # Tamper strictly AFTER cutoff (t = 31..59): flip weight to 1.0!
    w_future_tampered = w_base.copy()
    w_future_tampered[cutoff + 1 :, 0] = 1.0

    rebal_base = np.zeros(n_obs, dtype=bool)
    rebal_base[0] = float(np.sum(np.abs(w_base[0]))) > 1e-12
    rebal_base[1:] = np.sum(np.abs(w_base[1:] - w_base[:-1]), axis=1) > 1e-12

    rebal_tamp = np.zeros(n_obs, dtype=bool)
    rebal_tamp[0] = float(np.sum(np.abs(w_future_tampered[0]))) > 1e-12
    rebal_tamp[1:] = np.sum(np.abs(w_future_tampered[1:] - w_future_tampered[:-1]), axis=1) > 1e-12

    rng = np.random.Generator(np.random.PCG64(505))
    delays = rng.integers(0, 3, size=n_obs)

    eff_base = mc._apply_causal_timing_jitter_weights(w_base, rebal_base, delays)
    eff_tamp = mc._apply_causal_timing_jitter_weights(w_future_tampered, rebal_tamp, delays)
    assert np.array_equal(eff_base[: cutoff + 1], eff_tamp[: cutoff + 1])

    # Monotonic freshness test: t=5 sets w=1.0 with delay +2 (arrives t=7),
    # while t=6 sets w=0.25 with delay 0 (arrives t=6). At t=7, stale t=5 must NOT overwrite t=6!
    w_mono = np.zeros((10, 1), dtype=np.float64)
    w_mono[5, 0] = 1.0
    w_mono[6:, 0] = 0.25
    rb = np.zeros(10, dtype=bool)
    rb[5] = True
    rb[6] = True
    del_vec = np.zeros(10, dtype=np.int64)
    del_vec[5] = 2
    del_vec[6] = 0
    eff_mono = mc._apply_causal_timing_jitter_weights(w_mono, rb, del_vec)
    assert eff_mono[5, 0] == 0.0  # delayed from t=5 -> t=7
    assert eff_mono[6, 0] == 0.25  # applied immediately at t=6
    assert eff_mono[7, 0] == 0.25  # stale t=5 did NOT overwrite newer t=6!

    # Zero-jitter / zero-shock exact baseline parity.
    r_assets = np.full((n_obs, 1), 0.002, dtype=np.float64)
    rep_zero = mc.run_execution_fragility_mc(
        w_base,
        r_assets,
        base_friction_bps=10.0,
        delay_probs=(1.0, 0.0, 0.0),
        friction_log_sigma=0.0,
        n_paths=50,
    )
    assert rep_zero.valid is True
    assert rep_zero.terminal_return_pct is not None
    assert rep_zero.terminal_return_pct.std == pytest.approx(0.0, abs=1e-12)


def test_joint_param_perturbation_catches_diagonal_interaction_cliff() -> None:
    specs = [
        mc.PerturbationSpec(
            path="regime.window", base_value=50, min_value=10, max_value=200, step=1, is_int=True
        ),
        mc.PerturbationSpec(
            path="stops.k_atr",
            base_value=2.5,
            min_value=1.5,
            max_value=4.0,
            step=0.25,
            is_int=False,
        ),
    ]

    # Smooth plateau: high retention everywhere.
    def smooth_eval(p: dict[str, int | float]) -> float:
        dx = (float(p["regime.window"]) - 50.0) / 50.0
        dy = (float(p["stops.k_atr"]) - 2.5) / 2.5
        return 1.2 - 0.5 * (dx * dx + dy * dy)

    res_smooth = mc.run_joint_param_perturbation_mc(specs, smooth_eval, n_draws=64)
    res_smooth_2 = mc.run_joint_param_perturbation_mc(specs, smooth_eval, n_draws=64)
    assert res_smooth == res_smooth_2
    assert res_smooth.valid is True
    assert res_smooth.prob_positive_under_joint_perturbation == 1.0
    assert res_smooth.param_retention_p50 is not None and res_smooth.param_retention_p50 > 0.90
    _assert_json_safe(res_smooth.to_dict())

    # Interaction cliff: passes 1D axis shifts, collapses when BOTH params move up simultaneously!
    def cliff_eval(p: dict[str, int | float]) -> float:
        w = int(p["regime.window"])
        k = float(p["stops.k_atr"])
        if w > 53 and k > 2.6:
            return -0.8
        else:
            return 1.0

    res_cliff = mc.run_joint_param_perturbation_mc(specs, cliff_eval, n_draws=128)
    assert res_cliff.valid is True
    assert res_cliff.worst_neighbor_stat == pytest.approx(-0.8, abs=1e-12)
    assert res_cliff.param_retention_p10 is not None and res_cliff.param_retention_p10 < 0.0
    assert res_cliff.prob_positive_under_joint_perturbation is not None
    assert res_cliff.prob_positive_under_joint_perturbation < 0.90
    assert int(res_cliff.worst_neighbor_diff["regime.window"]["perturbed"]) > 53
    assert float(res_cliff.worst_neighbor_diff["stops.k_atr"]["perturbed"]) > 2.6
    _assert_json_safe(res_cliff.to_dict())


# ---------------------------------------------------------------------------
# 6. Engine 3: Stress Monotonicity (Regime-Markov & GARCH-FHS / Student-t)
# ---------------------------------------------------------------------------


def test_vol_stress_monotonicity_markov_and_garch_fhs() -> None:
    strat, bench, regimes = _simulate_four_regime_series(seed=606, n_obs=750)

    rep_emp = mc.run_vol_stress_mc(
        strat,
        regimes,
        benchmark_returns=bench,
        scenario="empirical_markov",
        n_paths=1_500,
        horizon_sessions=252,
    )
    rep_2x = mc.run_vol_stress_mc(
        strat,
        regimes,
        benchmark_returns=bench,
        scenario="crisis_2x_overweight",
        n_paths=1_500,
        horizon_sessions=252,
    )
    rep_onset = mc.run_vol_stress_mc(
        strat,
        regimes,
        benchmark_returns=bench,
        scenario="vol_shock_onset",
        onset_crisis_sessions=63,
        n_paths=1_500,
        horizon_sessions=252,
    )
    assert rep_emp.valid and rep_2x.valid and rep_onset.valid
    assert rep_emp.max_drawdown_pct is not None
    assert rep_2x.max_drawdown_pct is not None
    assert rep_onset.max_drawdown_pct is not None
    assert rep_emp.es_95_max_drawdown_pct is not None
    assert rep_2x.es_95_max_drawdown_pct is not None
    assert rep_onset.es_95_max_drawdown_pct is not None

    # Both stress scenarios must produce strictly worse tail MaxDD & ES95 than empirical baseline.
    assert rep_2x.max_drawdown_pct.p95 > rep_emp.max_drawdown_pct.p95
    assert rep_2x.es_95_max_drawdown_pct > rep_emp.es_95_max_drawdown_pct
    assert rep_onset.max_drawdown_pct.p95 > rep_emp.max_drawdown_pct.p95
    assert rep_onset.es_95_max_drawdown_pct > rep_emp.es_95_max_drawdown_pct

    # Fallback when `crisis` is absent in Dev: vol_shock_onset falls back cleanly to `high_vol`.
    no_crisis_regimes = ["high_vol" if r == "crisis" else r for r in regimes]
    rep_fb = mc.run_vol_stress_mc(
        strat, no_crisis_regimes, scenario="vol_shock_onset", n_paths=200, horizon_sessions=126
    )
    assert rep_fb.valid is True
    assert "high_vol" in rep_fb.assumptions_note

    # GARCH(1,1) FHS & Student-t: vol_scale=1.5 strictly worsens tail MaxDD vs vol_scale=1.0.
    for innov in ("empirical_fhs", "student_t"):
        g_base = mc.run_garch_fhs_stress_mc(
            strat,
            benchmark_returns=bench,
            innovations=innov,
            vol_scale=1.0,
            n_paths=1_200,
            horizon_sessions=252,
        )
        g_stress = mc.run_garch_fhs_stress_mc(
            strat,
            benchmark_returns=bench,
            innovations=innov,
            vol_scale=1.5,
            n_paths=1_200,
            horizon_sessions=252,
        )
        assert g_base.valid is True and g_stress.valid is True
        assert g_base.max_drawdown_pct is not None and g_stress.max_drawdown_pct is not None
        assert g_base.es_95_max_drawdown_pct is not None
        assert g_stress.es_95_max_drawdown_pct is not None
        assert g_stress.max_drawdown_pct.p95 > g_base.max_drawdown_pct.p95
        assert g_stress.es_95_max_drawdown_pct > g_base.es_95_max_drawdown_pct
        assert "Linearity caveat" in g_stress.assumptions_note


# ---------------------------------------------------------------------------
# 7. Performance Gate (< 2.0s) & Compact Fan-Chart Payload Gate (< 15 KB)
# ---------------------------------------------------------------------------


def test_perf_gate_5000_paths_5y_under_2s_and_compact_fan_json() -> None:
    strat, bench, _ = _simulate_four_regime_series(seed=707, n_obs=1500)
    tracemalloc.start()
    t0 = time.perf_counter()
    rep = mc.run_block_bootstrap_mc(
        strat,
        benchmark_returns=bench,
        method="stationary",
        mean_block_length=21,
        n_paths=5_000,
        horizon_sessions=1_260,
        chunk_size=1_000,
    )
    elapsed = time.perf_counter() - t0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert rep.valid is True
    assert elapsed < 2.0, f"5,000 x 1,260 block bootstrap took {elapsed:.3f}s >= 2.0s"
    assert peak_bytes < 25 * 1024 * 1024, f"peak RAM {peak_bytes / 1048576:.2f} MB >= 25 MB"

    full_json = _assert_json_safe(rep.to_dict())
    fan_json = json.dumps(
        {
            "equity_fan": [p.to_dict() for p in rep.equity_fan],
            "drawdown_fan": [p.to_dict() for p in rep.drawdown_fan],
        },
        allow_nan=False,
    )
    assert len(fan_json.encode("utf-8")) < 15 * 1024
    assert len(full_json.encode("utf-8")) < 20 * 1024


# ---------------------------------------------------------------------------
# 8. Fail-Closed Edge Cases & Zero NaN/Inf JSON Safety
# ---------------------------------------------------------------------------


def test_monte_carlo_fail_closed_edges() -> None:
    r_short = mc.run_block_bootstrap_mc([0.01] * 10, n_paths=100)
    assert r_short.valid is False and r_short.missing_reason == "insufficient_obs"
    _assert_json_safe(r_short.to_dict())

    r_nan = mc.run_block_bootstrap_mc([0.01] * 25 + [float("nan")], n_paths=100)
    assert r_nan.valid is False and r_nan.missing_reason == "non_finite_input"
    _assert_json_safe(r_nan.to_dict())

    r_bad_dates = mc.run_block_bootstrap_mc([0.01] * 25, dates=["2022-01-02"] * 25, n_paths=100)
    assert r_bad_dates.valid is False and r_bad_dates.missing_reason == "invalid_dates"

    r_unk = mc.run_vol_stress_mc([0.01] * 30, ["unknown"] * 30, n_paths=100)
    assert r_unk.valid is False and r_unk.missing_reason == "insufficient_regime_labels"
    _assert_json_safe(r_unk.to_dict())

    r_flat_garch = mc.run_garch_fhs_stress_mc([0.001] * 100, n_paths=100)
    assert r_flat_garch.valid is False and r_flat_garch.missing_reason == "garch_fit_failed"
    _assert_json_safe(r_flat_garch.to_dict())

    r_bad_probs = mc.run_execution_fragility_mc(
        np.ones((20, 1)), np.zeros((20, 1)), delay_probs=(0.5, 0.5, 0.5), n_paths=50
    )
    assert r_bad_probs.valid is False and r_bad_probs.missing_reason == "invalid_parameter"
    _assert_json_safe(r_bad_probs.to_dict())

    # Historical non-positive equity (r <= -1.0) fails closed across all engines.
    bad_r = [0.005] * 25 + [-1.0]
    r_npe_bb = mc.run_block_bootstrap_mc(bad_r, n_paths=50)
    assert r_npe_bb.valid is False and r_npe_bb.missing_reason == "non_positive_equity"
    r_npe_vs = mc.run_vol_stress_mc(bad_r, ["normal_vol"] * 26, n_paths=50)
    assert r_npe_vs.valid is False and r_npe_vs.missing_reason == "non_positive_equity"
    r_npe_ex = mc.run_execution_fragility_mc(
        np.ones((26, 1)), np.asarray(bad_r, dtype=np.float64)[:, np.newaxis], n_paths=50
    )
    assert r_npe_ex.valid is False and r_npe_ex.missing_reason == "non_positive_equity"
    r_npe_ga = mc.run_garch_fhs_stress_mc([0.005] * 60 + [-1.2], n_paths=50)
    assert r_npe_ga.valid is False and r_npe_ga.missing_reason == "non_positive_equity"

    # Extreme fat-tail Student-t (df=2.3, vol_scale=2.0) must never emit RuntimeWarning/NaN/Inf.
    strat, _, _ = _simulate_four_regime_series(seed=808, n_obs=300)
    r_ext = mc.run_garch_fhs_stress_mc(
        strat,
        innovations="student_t",
        student_t_df=2.3,
        vol_scale=2.0,
        n_paths=500,
        horizon_sessions=252,
    )
    assert r_ext.valid is True
    _assert_json_safe(r_ext.to_dict())

    # Absorbing boundary state (Dev ending mid-crisis with zero observed exits) must not trap
    # Markov transitions permanently in crisis.
    tail_crisis_labels = ["normal_vol"] * 220 + ["crisis"] * 30
    tail_strat = np.concatenate([np.full(220, 0.0008), np.full(30, -0.008)])
    r_escape = mc.run_vol_stress_mc(
        tail_strat,
        tail_crisis_labels,
        scenario="vol_shock_onset",
        onset_crisis_sessions=21,
        mean_block_length=21,
        n_paths=200,
        horizon_sessions=252,
    )
    assert r_escape.valid is True
    assert r_escape.terminal_return_pct is not None
    # If trapped in -0.8%/day crisis for 252 days, every path's terminal return would be ~-87%.
    assert r_escape.terminal_return_pct.p95 > -50.0
    _assert_json_safe(r_escape.to_dict())

    # Non-finite scalar parameters must sanitize cleanly in fail-closed reports (allow_nan=False).
    for bad_val in (float("nan"), float("inf"), float("-inf")):
        r_bad_ruin = mc.run_block_bootstrap_mc(strat, ruin_threshold_pct=bad_val, n_paths=50)
        assert r_bad_ruin.valid is False and r_bad_ruin.missing_reason == "invalid_parameter"
        assert r_bad_ruin.ruin_threshold_pct is None
        _assert_json_safe(r_bad_ruin.to_dict())

        r_bad_frac = mc.run_joint_param_perturbation_mc(
            [mc.PerturbationSpec(path="a", base_value=10.0, min_value=1.0, max_value=20.0)],
            lambda _: 1.0,
            perturbation_fraction=bad_val,
            n_draws=16,
        )
        assert r_bad_frac.valid is False and r_bad_frac.missing_reason == "invalid_parameter"
        assert r_bad_frac.perturbation_fraction is None
        _assert_json_safe(r_bad_frac.to_dict())

    # Duplicate parameter paths fail closed instead of silently overwriting.
    r_dup = mc.run_joint_param_perturbation_mc(
        [
            mc.PerturbationSpec(path="dup", base_value=10.0, min_value=1.0, max_value=20.0),
            mc.PerturbationSpec(path="dup", base_value=15.0, min_value=1.0, max_value=20.0),
        ],
        lambda _: 1.0,
        n_draws=16,
    )
    assert r_dup.valid is False and r_dup.missing_reason == "invalid_parameter"
    _assert_json_safe(r_dup.to_dict())


def test_fat_tail_chunk_invariance_mixed_ruin_overflow_and_bench_caveat() -> None:
    """Verify exact chunk invariance under Student-t ruin, mixed extreme paths, and bench notes."""
    strat, _, _ = _simulate_four_regime_series(seed=808, n_obs=300)

    # Repro A: fat-tail Student-t (with ruin hits) MUST be byte-identical across chunk_size.
    g_137 = mc.run_garch_fhs_stress_mc(
        strat,
        innovations="student_t",
        student_t_df=2.3,
        vol_scale=2.0,
        n_paths=500,
        horizon_sessions=252,
        chunk_size=137,
    )
    g_500 = mc.run_garch_fhs_stress_mc(
        strat,
        innovations="student_t",
        student_t_df=2.3,
        vol_scale=2.0,
        n_paths=500,
        horizon_sessions=252,
        chunk_size=500,
    )
    assert g_137.valid is True and g_500.valid is True
    assert _assert_json_safe(g_137.to_dict()) == _assert_json_safe(g_500.to_dict())

    # Repro B & C: mixed ruin row + extreme positive growth row in one chunk must NEVER overflow
    # cumprod/power/std, emit warnings, or alter non-ruined row values.
    fan_steps = (0, 21, 63, 252)
    r_extreme = np.full((1, 252), 5.0, dtype=np.float64)
    r_ruin = np.full((1, 252), 0.01, dtype=np.float64)
    r_ruin[0, 10] = -1.0
    r_mixed = np.vstack([r_ruin, r_extreme])
    m_mixed = mc._evaluate_chunk_metrics(r_mixed, r_mixed, fan_steps)
    m_solo = mc._evaluate_chunk_metrics(r_extreme, r_extreme, fan_steps)

    # Row 0 (ruin on step 10): exact wipeout semantics.
    assert m_mixed["term_ret_pct"][0] == -100.0
    assert m_mixed["cagr_pct"][0] == -100.0
    assert m_mixed["max_dd_pct"][0] == 100.0
    assert m_mixed["eq_fan"][0, 1] == 0.0
    assert m_mixed["dd_fan"][0, 1] == 100.0
    assert m_mixed["bench_fan"][0, 1] == 0.0
    # Row 1 (extreme +500%/day): bitwise identical whether mixed with ruin row or solo,
    # and finite QuantileSummary (std does NOT overflow float64).
    assert m_mixed["term_ret_pct"][1] == m_solo["term_ret_pct"][0]
    assert m_mixed["cagr_pct"][1] == m_solo["cagr_pct"][0]
    assert bool(np.all(np.isfinite(m_mixed["eq_fan"])))
    assert bool(np.all(np.isfinite(m_mixed["dd_fan"])))
    assert bool(np.all(np.isfinite(m_mixed["bench_fan"])))
    qs_term = mc._summarize_quantiles(m_mixed["term_ret_pct"])
    qs_cagr = mc._summarize_quantiles(m_mixed["cagr_pct"])
    assert qs_term is not None and math.isfinite(qs_term.std)
    assert qs_cagr is not None and math.isfinite(qs_cagr.std)

    # Material #3: empirical_fhs with flat benchmark (failed GARCH fit) gets accurate caveat note.
    flat_bench = np.full_like(strat, 0.0005)
    g_flat_b = mc.run_garch_fhs_stress_mc(
        strat,
        benchmark_returns=flat_bench,
        innovations="empirical_fhs",
        n_paths=50,
        horizon_sessions=63,
    )
    assert g_flat_b.valid is True
    assert g_flat_b.active_cagr_pp is None
    assert "benchmark GARCH(1,1) fit failed" in g_flat_b.assumptions_note
    assert "Student-t" not in g_flat_b.assumptions_note

    # Student-t with benchmark still emits the Student-t pairing caveat accurately.
    g_t_b = mc.run_garch_fhs_stress_mc(
        strat,
        benchmark_returns=strat,
        innovations="student_t",
        n_paths=50,
        horizon_sessions=63,
    )
    assert g_t_b.valid is True
    assert "univariate Student-t innovations" in g_t_b.assumptions_note
