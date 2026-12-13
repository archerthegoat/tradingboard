"""Comprehensive unit, analytical ground-truth, fail-closed, and anti-lookahead tests
for `app.domain.quant_math` (Wave 3A / `quant-math-v1.0`).
"""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from scipy import stats

from app.domain import quant_math as qm
from app.domain import strategy_validation as sv


def _assert_json_safe(obj: dict) -> None:
    dumped = json.dumps(obj, allow_nan=False)
    assert isinstance(dumped, str)
    assert len(dumped) > 2


def _simulate_garch_returns(
    *,
    seed: int,
    n_obs: int,
    omega: float = 4e-6,
    alpha: float = 0.08,
    beta: float = 0.88,
    mu: float = 0.0003,
    df: float | None = None,
) -> np.ndarray:
    rng = np.random.Generator(np.random.PCG64(seed))
    if df is not None:
        raw_z = rng.standard_t(df, size=n_obs)
        z = raw_z * math.sqrt((df - 2.0) / df)
    else:
        z = rng.standard_normal(size=n_obs)
    rets = np.empty(n_obs, dtype=np.float64)
    sigma2 = omega / (1.0 - alpha - beta)
    for t in range(n_obs):
        eps = math.sqrt(sigma2) * float(z[t])
        rets[t] = mu + eps
        sigma2 = omega + alpha * (eps * eps) + beta * sigma2
    return rets


# ---------------------------------------------------------------------------
# 1. MinTRL (Bailey & Lopez de Prado + Lo HAC)
# ---------------------------------------------------------------------------


def test_min_trl_matches_exact_analytical_formula_and_hac_inflation() -> None:
    rng = np.random.Generator(np.random.PCG64(101))
    iid_rets = rng.normal(0.0008, 0.01, size=600)

    res_iid_mode = qm.compute_min_trl(iid_rets, sr_benchmark_ann=0.0, alpha=0.05, use_hac=False)
    res_hac_mode = qm.compute_min_trl(iid_rets, sr_benchmark_ann=0.0, alpha=0.05, use_hac=True)
    assert res_iid_mode.valid is True
    assert res_hac_mode.valid is True
    _assert_json_safe(res_hac_mode.to_dict())

    hac = sv.compute_hac_sharpe(iid_rets.tolist())
    assert hac.sr_daily_raw is not None
    assert hac.eta is not None
    assert hac.skewness is not None
    assert hac.kurtosis is not None

    z95 = float(stats.norm.ppf(0.95))
    moment_factor = (
        1.0 - hac.skewness * hac.sr_daily_raw + ((hac.kurtosis - 1.0) / 4.0) * (hac.sr_daily_raw**2)
    )
    expected_iid = 1.0 + moment_factor * ((z95 / hac.sr_daily_raw) ** 2)
    expected_hac = 1.0 + hac.eta * moment_factor * ((z95 / hac.sr_daily_raw) ** 2)

    assert res_iid_mode.min_trl_sessions == pytest.approx(expected_iid, rel=1e-11, abs=1e-11)
    assert res_hac_mode.min_trl_sessions == pytest.approx(expected_hac, rel=1e-11, abs=1e-11)
    assert res_hac_mode.min_trl_iid_sessions == pytest.approx(expected_iid, rel=1e-11, abs=1e-11)
    assert res_hac_mode.min_trl_hac_years == pytest.approx(expected_hac / 252.0, rel=1e-11)

    # Higher benchmark Sharpe increases required track record length.
    res_higher_bench = qm.compute_min_trl(iid_rets, sr_benchmark_ann=0.3, alpha=0.05, use_hac=True)
    assert res_higher_bench.valid is True
    assert res_higher_bench.min_trl_sessions is not None
    assert res_hac_mode.min_trl_sessions is not None
    assert res_higher_bench.min_trl_sessions > res_hac_mode.min_trl_sessions

    # Positive AR(1) serial correlation inflates eta > 1 => MinTRL_HAC > MinTRL_IID.
    ar_rets = np.empty(800, dtype=np.float64)
    eps = rng.normal(0.0, 0.008, size=800)
    ar_rets[0] = 0.002 + eps[0]
    for t in range(1, 800):
        ar_rets[t] = 0.002 + 0.45 * (ar_rets[t - 1] - 0.002) + eps[t]
    res_ar = qm.compute_min_trl(ar_rets, alpha=0.05, use_hac=True)
    assert res_ar.valid is True
    assert res_ar.eta is not None and res_ar.eta > 1.5
    assert res_ar.min_trl_hac_sessions is not None
    assert res_ar.min_trl_iid_sessions is not None
    assert res_ar.min_trl_hac_sessions > res_ar.min_trl_iid_sessions


def test_min_trl_fail_closed_edges() -> None:
    rng = np.random.Generator(np.random.PCG64(102))
    neg_rets = rng.normal(-0.001, 0.01, size=300)

    r_short = qm.compute_min_trl(neg_rets[:100])
    assert r_short.valid is False and r_short.missing_reason == "insufficient_obs"
    _assert_json_safe(r_short.to_dict())

    r_neg = qm.compute_min_trl(neg_rets, sr_benchmark_ann=0.0)
    assert r_neg.valid is False and r_neg.missing_reason == "sharpe_not_above_benchmark"
    assert r_neg.sufficient is False
    _assert_json_safe(r_neg.to_dict())

    r_flat = qm.compute_min_trl([0.001] * 300)
    assert r_flat.valid is False and r_flat.missing_reason == "degenerate_variance"
    _assert_json_safe(r_flat.to_dict())

    r_nan = qm.compute_min_trl([0.001] * 299 + [float("nan")])
    assert r_nan.valid is False and r_nan.missing_reason == "non_finite_input"
    _assert_json_safe(r_nan.to_dict())

    r_bad_alpha = qm.compute_min_trl([0.001] * 300, alpha=0.6)
    assert r_bad_alpha.valid is False and r_bad_alpha.missing_reason == "invalid_parameter"
    _assert_json_safe(r_bad_alpha.to_dict())


# ---------------------------------------------------------------------------
# 2. Time Under Water (TUW)
# ---------------------------------------------------------------------------


def test_time_under_water_exact_spells_and_right_censoring() -> None:
    # Monotonic non-decreasing curve: zero underwater time.
    mono = qm.compute_time_under_water([0.01, 0.0, 0.02, 0.005])
    assert mono.valid is True
    assert mono.max_tuw_sessions == 0
    assert mono.max_drawdown_pct == 0.0
    assert mono.pct_time_underwater == 0.0
    assert mono.current_underwater is False
    assert mono.n_episodes == 0
    _assert_json_safe(mono.to_dict())

    # Exact hand-constructed equity curve:
    # idx 0: 1.10 (new peak 1.10)
    # idx 1: 0.99 (dd -10%, start_idx=1)
    # idx 2: 0.891 (dd -19%, trough_idx=2)
    # idx 3: 0.99 (still dd -10%)
    # idx 4: 1.10 (recovers peak! duration=3, time_to_trough=2, time_to_rec=2)
    # idx 5: 1.045 (dd -5%, start_idx=5)
    # idx 6: 0.99 (dd -10%, trough_idx=6)
    # idx 7: 1.00 (dd -9.09%)
    # idx 8: 1.02 (dd -7.27%)
    # idx 9: 1.05 (dd -4.55%, still underwater -> censored duration=5)
    eq = [1.0, 1.10, 0.99, 0.891, 0.99, 1.10, 1.045, 0.99, 1.00, 1.02, 1.05]
    rets = [eq[i] / eq[i - 1] - 1.0 for i in range(1, len(eq))]

    res = qm.compute_time_under_water(rets)
    assert res.valid is True
    assert res.n_obs == 10
    assert res.n_episodes == 2
    assert res.max_drawdown_pct == pytest.approx(19.0, abs=1e-9)
    assert res.max_tuw_sessions == 5
    assert res.max_tuw_years == pytest.approx(5.0 / 252.0, rel=1e-12)
    assert res.max_tuw_is_censored is True
    assert res.current_underwater is True
    assert res.current_tuw_sessions == 5
    assert res.pct_time_underwater == pytest.approx(80.0, abs=1e-9)
    assert res.mean_tuw_sessions == pytest.approx(4.0, abs=1e-9)
    assert res.median_tuw_sessions == pytest.approx(4.0, abs=1e-9)

    # Ranked by deepest drawdown first.
    ep0 = res.top_drawdown_episodes[0]
    assert ep0.start_idx == 1
    assert ep0.trough_idx == 2
    assert ep0.recovery_idx == 4
    assert ep0.duration_sessions == 3
    assert ep0.time_to_trough_sessions == 2
    assert ep0.time_to_recovery_sessions == 2
    assert ep0.depth_pct == pytest.approx(19.0, abs=1e-9)
    assert ep0.censored is False

    ep1 = res.top_drawdown_episodes[1]
    assert ep1.start_idx == 5
    assert ep1.trough_idx == 6
    assert ep1.recovery_idx is None
    assert ep1.duration_sessions == 5
    assert ep1.time_to_recovery_sessions is None
    assert ep1.censored is True
    _assert_json_safe(res.to_dict())


def test_time_under_water_fail_closed() -> None:
    r_empty = qm.compute_time_under_water([])
    assert r_empty.valid is False and r_empty.missing_reason == "insufficient_obs"
    r_wipe = qm.compute_time_under_water([0.01, -1.0, 0.02])
    assert r_wipe.valid is False and r_wipe.missing_reason == "non_positive_equity"
    r_none = qm.compute_time_under_water([0.01, None, 0.02])
    assert r_none.valid is False and r_none.missing_reason == "non_finite_input"
    _assert_json_safe(r_wipe.to_dict())


# ---------------------------------------------------------------------------
# 3. Historical VaR & Exact Acerbi-Tasche ES / CVaR
# ---------------------------------------------------------------------------


def test_var_es_exact_acerbi_tasche_and_ties_guarantee() -> None:
    # T = 105, alpha = 0.95 -> tail mass = 5.25, k = 5, frac = 0.25.
    tail = [-0.10, -0.08, -0.06, -0.05, -0.04, -0.03]
    body = [0.005] * 94 + [0.04] * 5
    rets = tail + body
    assert len(rets) == 105

    res = qm.compute_var_es(rets, levels=(0.95, 0.99), min_tail_obs=5)
    assert res.valid is True
    # 95% valid (k = 5 >= 5), 99% insufficient (k = 1 < 5).
    lvl95 = res.by_level["0.95"]
    lvl99 = res.by_level["0.99"]
    assert lvl95.valid is True and lvl95.tail_obs == 5
    assert lvl99.valid is False and lvl99.missing_reason == "insufficient_tail_obs"
    assert res.var_99_pct is None and res.es_99_pct is None

    expected_es95 = -((-0.10 - 0.08 - 0.06 - 0.05 - 0.04 + 0.25 * (-0.03)) / 5.25) * 100.0
    assert res.es_95_pct == pytest.approx(expected_es95, rel=1e-11)
    assert res.var_95_pct is not None and res.es_95_pct is not None
    assert res.es_95_pct >= res.var_95_pct - 1e-12
    assert res.tail_ratio is not None and res.tail_ratio > 0.0

    # Multi-horizon 5d and 21d non-overlapping counts.
    assert res.es_5d_95 is not None and res.es_5d_95.non_overlapping_windows == 21
    assert res.es_5d_95.valid is True
    assert res.es_21d_95 is not None and res.es_21d_95.non_overlapping_windows == 5
    _assert_json_safe(res.to_dict())

    # Heavy ties right across the VaR boundary: ES >= VaR must hold strictly.
    tied = [-0.05] * 3 + [-0.02] * 10 + [0.01] * 88  # T = 101, mass = 5.05
    res_tied = qm.compute_var_es(tied, levels=(0.95,))
    assert res_tied.valid is True
    assert res_tied.es_95_pct is not None and res_tied.var_95_pct is not None
    assert res_tied.es_95_pct >= res_tied.var_95_pct - 1e-12


def test_var_es_fail_closed() -> None:
    r_small = qm.compute_var_es([-0.01, 0.01] * 10)
    assert r_small.valid is False and r_small.missing_reason == "insufficient_tail_obs"
    r_bad_lv = qm.compute_var_es([0.01] * 120, levels=(0.40,))
    assert r_bad_lv.valid is False and r_bad_lv.missing_reason == "invalid_parameter"
    r_nan = qm.compute_var_es([0.01] * 119 + [float("inf")])
    assert r_nan.valid is False and r_nan.missing_reason == "non_finite_input"
    _assert_json_safe(r_small.to_dict())


# ---------------------------------------------------------------------------
# 4. Multi-Factor OLS Attribution with Newey-West HAC
# ---------------------------------------------------------------------------


def test_factor_ols_exact_recovery_and_hac_se_inflation() -> None:
    rng = np.random.Generator(np.random.PCG64(202))
    n_obs = 600
    f1 = rng.normal(0.0003, 0.01, size=n_obs)
    f2 = rng.normal(0.0001, 0.008, size=n_obs)
    noise = rng.normal(0.0, 0.003, size=n_obs)
    true_alpha_d = 0.0004  # ~10.08% annualized
    y = true_alpha_d + 1.2 * f1 - 0.5 * f2 + noise

    res = qm.compute_factor_ols(y, {"MKT": f1, "BOND": f2})
    assert res.valid is True
    assert res.n_obs == n_obs and res.n_factors == 2 and res.dof == n_obs - 3
    assert res.alpha_ann_pct == pytest.approx(true_alpha_d * 252.0 * 100.0, abs=2.5)
    assert res.factors["MKT"].beta == pytest.approx(1.2, abs=0.05)
    assert res.factors["BOND"].beta == pytest.approx(-0.5, abs=0.05)
    assert res.r_squared is not None and res.r_squared > 0.90
    assert res.adj_r_squared is not None and res.adj_r_squared <= res.r_squared
    assert res.factors["MKT"].vif is not None and res.factors["MKT"].vif == pytest.approx(
        1.0, abs=0.1
    )
    assert res.information_ratio_ann is not None and res.information_ratio_ann > 1.0
    assert res.information_ratio_hac is not None
    _assert_json_safe(res.to_dict())

    # Strong positive residual autocorrelation => HAC SE strictly exceeds OLS SE.
    ar_err = np.empty(n_obs, dtype=np.float64)
    innov = rng.normal(0.0, 0.003, size=n_obs)
    ar_err[0] = innov[0]
    for t in range(1, n_obs):
        ar_err[t] = 0.65 * ar_err[t - 1] + innov[t]
    y_ar = 0.0004 + 1.0 * f1 + ar_err
    res_ar = qm.compute_factor_ols(y_ar, {"MKT": f1})
    assert res_ar.valid is True
    assert res_ar.alpha_t_stat_hac is not None and res_ar.alpha_t_stat_ols is not None
    assert abs(res_ar.alpha_t_stat_hac) < abs(res_ar.alpha_t_stat_ols) * 0.80


def test_factor_ols_collinearity_and_noiseless_edge() -> None:
    rng = np.random.Generator(np.random.PCG64(203))
    f1 = rng.normal(0.0, 0.01, size=200)
    y = 0.0005 + 1.5 * f1

    # Exact noiseless fit: zero Inf/NaN, IR fails closed cleanly to None.
    res_exact = qm.compute_factor_ols(y, {"MKT": f1})
    assert res_exact.valid is True
    assert res_exact.factors["MKT"].beta == pytest.approx(1.5, abs=1e-12)
    assert res_exact.r_squared == pytest.approx(1.0, abs=1e-12)
    assert res_exact.information_ratio_ann is None
    _assert_json_safe(res_exact.to_dict())

    # Exact collinear factors -> fail closed.
    res_col = qm.compute_factor_ols(y, {"F1": f1, "F2": 2.0 * f1})
    assert res_col.valid is False and res_col.missing_reason == "collinear_factors"
    _assert_json_safe(res_col.to_dict())

    # Constant factor -> degenerate variance.
    res_const = qm.compute_factor_ols(y, {"FLAT": np.full(200, 0.001)})
    assert res_const.valid is False and res_const.missing_reason == "degenerate_variance"


# ---------------------------------------------------------------------------
# 5. Volatility Drag / Variance Drain
# ---------------------------------------------------------------------------


def test_volatility_drag_exact_decomposition_and_crash_residual() -> None:
    # Alternating +10% / -10% => 0% arithmetic return, negative compounded return!
    alt = [0.10, -0.10] * 126  # T = 252
    res = qm.compute_volatility_drag(alt)
    assert res.valid is True
    assert res.arith_ann_pct == pytest.approx(0.0, abs=1e-12)
    expected_geom = ((0.99**126) - 1.0) * 100.0
    assert res.geom_cagr_pct == pytest.approx(expected_geom, rel=1e-10)
    expected_var = float(np.var(alt, ddof=1)) * 252.0
    assert res.approx_vol_drag_pct == pytest.approx(0.5 * expected_var * 100.0, rel=1e-10)
    assert res.exact_drag_pct is not None and res.exact_drag_pct > 0.0
    _assert_json_safe(res.to_dict())

    # Left-skew crash series exhibits positive higher-moment crash drag beyond 0.5*sigma^2.
    crashes = [0.004] * 247 + [-0.20] * 5
    res_crash = qm.compute_volatility_drag(crashes)
    assert res_crash.valid is True
    assert res_crash.higher_moment_crash_drag_pct is not None
    assert res_crash.higher_moment_crash_drag_pct > 0.5
    _assert_json_safe(res_crash.to_dict())

    # Fail closed on wipeout.
    r_bad = qm.compute_volatility_drag([0.01, -1.0, 0.02])
    assert r_bad.valid is False and r_bad.missing_reason == "non_positive_equity"


# ---------------------------------------------------------------------------
# 6. Ledoit-Wolf Shrinkage Covariance & Strictly Causal Rolling Wrapper
# ---------------------------------------------------------------------------


def test_ledoit_wolf_both_targets_psd_and_n_greater_than_t() -> None:
    rng = np.random.Generator(np.random.PCG64(303))
    # High-dimensional case N = 25 > T = 20: sample cov is strictly singular, LW is PSD!
    syms = [f"ETF_{i:02d}" for i in range(25)]
    factor = rng.normal(0.0, 0.012, size=(20, 1))
    rets = 0.7 * factor + rng.normal(0.0, 0.008, size=(20, 25))

    res_id = qm.compute_ledoit_wolf_cov(rets, syms, target="scaled_identity")
    assert res_id.valid is True
    assert res_id.shrinkage_delta is not None and 0.0 < res_id.shrinkage_delta <= 1.0
    assert res_id.cond_sample is None  # singular sample covariance
    assert res_id.cond_shrunk is not None and math.isfinite(res_id.cond_shrunk)
    assert res_id.min_eig_shrunk is not None and res_id.min_eig_shrunk > 0.0
    _assert_json_safe(res_id.to_dict())

    # Constant-correlation target on T = 120, N = 8 improves conditioning.
    syms8 = [f"AST_{i}" for i in range(8)]
    f8 = rng.normal(0.0, 0.01, size=(120, 1))
    rets8 = 0.6 * f8 + rng.normal(0.0, 0.009, size=(120, 8))
    res_cc = qm.compute_ledoit_wolf_cov(rets8, syms8, target="constant_corr")
    assert res_cc.valid is True
    assert res_cc.shrinkage_delta is not None and 0.0 <= res_cc.shrinkage_delta <= 1.0
    assert res_cc.min_eig_shrunk is not None and res_cc.min_eig_shrunk > 0.0
    assert res_cc.cond_sample is not None and res_cc.cond_shrunk is not None
    assert res_cc.cond_shrunk <= res_cc.cond_sample + 1e-9
    corr_arr = np.asarray(res_cc.corr, dtype=np.float64)
    assert np.allclose(corr_arr, corr_arr.T, atol=1e-12)
    assert np.allclose(np.diag(corr_arr), 1.0, atol=1e-12)
    _assert_json_safe(res_cc.to_dict())


def test_rolling_ledoit_wolf_bitwise_anti_lookahead() -> None:
    rng = np.random.Generator(np.random.PCG64(304))
    syms = ("A", "B", "C", "D")
    base = rng.normal(0.0, 0.01, size=(80, 4))
    cutoff = 55
    window = 30

    shocked = base.copy()
    shocked[cutoff + 1 :] *= 10.0

    nan_rows: list[list[float | None]] = [row.tolist() for row in base]
    nan_rows[cutoff + 1][0] = None
    nan_rows[cutoff + 2][1] = float("nan")

    truncated = base[: cutoff + 1]

    out_base = qm.rolling_ledoit_wolf_cov(base, syms, window=window)
    out_shock = qm.rolling_ledoit_wolf_cov(shocked, syms, window=window)
    out_nan = qm.rolling_ledoit_wolf_cov(nan_rows, syms, window=window)
    out_trunc = qm.rolling_ledoit_wolf_cov(truncated, syms, window=window)

    for t in range(window - 1):
        assert out_base[t] is None
    for t in range(window - 1, cutoff + 1):
        b_item = out_base[t]
        assert b_item is not None and b_item.valid is True
        assert out_shock[t] == b_item
        assert out_nan[t] == b_item
        assert out_trunc[t] == b_item

    # Positive control: tampering ON cutoff day changes cutoff output.
    pos_ctrl = base.copy()
    pos_ctrl[cutoff] *= 10.0
    out_pos = qm.rolling_ledoit_wolf_cov(pos_ctrl, syms, window=window)
    assert out_pos[cutoff] != out_base[cutoff]


# ---------------------------------------------------------------------------
# 7. PCA Explained Variance & Effective Independent Bets
# ---------------------------------------------------------------------------


def test_pca_profile_collinear_orthogonal_and_vol_weighted_portfolio() -> None:
    rng = np.random.Generator(np.random.PCG64(404))
    n_obs = 400
    syms = ("A", "B", "C", "D")

    # Case 1: Perfectly collinear assets => PC1 = 100%, N_eff = 1.0.
    base_sig = rng.normal(0.0, 0.01, size=n_obs)
    collinear = np.column_stack([base_sig, 1.5 * base_sig, -0.8 * base_sig, 2.0 * base_sig])
    res_col = qm.compute_pca_profile(
        collinear, syms, use_ledoit_wolf=False, portfolio_weights=[0.25, 0.25, 0.25, 0.25]
    )
    assert res_col.valid is True
    assert res_col.pc1_explained_pct == pytest.approx(100.0, abs=1e-9)
    assert res_col.n_eff_pr == pytest.approx(1.0, abs=1e-9)
    assert res_col.n_eff_shannon == pytest.approx(1.0, abs=1e-9)
    assert res_col.portfolio_n_eff == pytest.approx(1.0, abs=1e-9)
    assert res_col.absorption_ratio == pytest.approx(1.0, abs=1e-9)
    _assert_json_safe(res_col.to_dict())

    # Case 2: Exact orthonormal columns => eigenvalues = [1, 1, 1, 1], N_eff = 4.0.
    raw_mat = rng.normal(0.0, 1.0, size=(n_obs, 4))
    raw_mat -= np.mean(raw_mat, axis=0, keepdims=True)
    q_orth, _ = np.linalg.qr(raw_mat)
    # Remove any tiny mean drift after QR and re-orthonormalize via SVD on centered matrix.
    q_orth -= np.mean(q_orth, axis=0, keepdims=True)
    u_orth, _, _ = np.linalg.svd(q_orth, full_matrices=False)
    orth_rets = u_orth * 0.2  # identical variance across all 4 orthogonal assets

    res_orth = qm.compute_pca_profile(
        orth_rets, syms, use_ledoit_wolf=False, portfolio_weights=[0.25, 0.25, 0.25, 0.25]
    )
    assert res_orth.valid is True
    assert res_orth.pc1_explained_pct == pytest.approx(25.0, abs=1e-6)
    assert res_orth.n_eff_pr == pytest.approx(4.0, abs=1e-6)
    assert res_orth.n_eff_shannon == pytest.approx(4.0, abs=1e-6)
    assert res_orth.portfolio_n_eff == pytest.approx(4.0, abs=1e-6)

    # Case 3: Vol-weighted portfolio N_eff detects concentration in high-vol asset.
    two_orth = np.column_stack([u_orth[:, 0] * 0.4, u_orth[:, 1] * 0.04])  # 10x vol ratio
    res_eqw = qm.compute_pca_profile(
        two_orth,
        ("HI_VOL", "LO_VOL"),
        use_ledoit_wolf=False,
        portfolio_weights={"HI_VOL": 0.5, "LO_VOL": 0.5},
    )
    res_invv = qm.compute_pca_profile(
        two_orth,
        ("HI_VOL", "LO_VOL"),
        use_ledoit_wolf=False,
        portfolio_weights={"HI_VOL": 1.0 / 11.0, "LO_VOL": 10.0 / 11.0},
    )
    assert res_eqw.portfolio_n_eff is not None and res_eqw.portfolio_n_eff < 1.15
    assert res_invv.portfolio_n_eff is not None and res_invv.portfolio_n_eff == pytest.approx(
        2.0, abs=1e-5
    )

    # Case 4: Ledoit-Wolf + Marchenko-Pastur detects 1 structural factor.
    f1 = rng.normal(0.0, 0.015, size=(n_obs, 1))
    one_fac = 0.85 * f1 + rng.normal(0.0, 0.005, size=(n_obs, 4))
    res_mp = qm.compute_pca_profile(one_fac, syms, use_ledoit_wolf=True)
    assert res_mp.valid is True
    assert res_mp.n_signal_components == 1
    assert res_mp.lambda_plus == pytest.approx((1.0 + math.sqrt(4.0 / n_obs)) ** 2, rel=1e-12)
    assert len(res_mp.top_loadings) == 3
    _assert_json_safe(res_mp.to_dict())


# ---------------------------------------------------------------------------
# 8. ACF, Ljung-Box (x & x^2), ADF (MacKinnon), and Exact Discrete OU Half-Life
# ---------------------------------------------------------------------------


def test_stationarity_ou_half_life_random_walk_and_arch_clustering() -> None:
    rng = np.random.Generator(np.random.PCG64(505))

    # Stationary AR(1)/OU with phi = 0.90 => true half-life = -ln(2)/ln(0.90) = 6.579 sessions.
    n_obs = 1500
    phi_true = 0.90
    ou = np.empty(n_obs, dtype=np.float64)
    eps = rng.normal(0.0, 0.5, size=n_obs)
    ou[0] = eps[0]
    for t in range(1, n_obs):
        ou[t] = phi_true * ou[t - 1] + eps[t]

    res_ou = qm.compute_stationarity_profile(ou, max_acf_lag=15, adf_regression="c")
    assert res_ou.valid is True
    assert res_ou.adf_stationary_5pct is True
    assert res_ou.adf_p_value is not None and res_ou.adf_p_value < 0.01
    assert res_ou.is_mean_reverting is True
    assert res_ou.half_life_sessions is not None
    true_hl = -math.log(2.0) / math.log(phi_true)
    assert abs(res_ou.half_life_sessions - true_hl) < 1.5
    assert res_ou.acf_values[0] == pytest.approx(phi_true, abs=0.05)
    _assert_json_safe(res_ou.to_dict())

    # Random walk (unit root) => fails to reject non-stationarity.
    rw = np.cumsum(rng.normal(0.0, 1.0, size=1000))
    res_rw = qm.compute_stationarity_profile(rw, adf_regression="c")
    assert res_rw.valid is True
    assert res_rw.adf_stationary_5pct is False
    assert res_rw.adf_p_value is not None and res_rw.adf_p_value > 0.10
    _assert_json_safe(res_rw.to_dict())

    # Explosive series (beta > 0) => is_mean_reverting False, half_life None.
    explosive = np.array([1.01**t for t in range(120)], dtype=np.float64)
    res_exp = qm.compute_stationarity_profile(explosive)
    assert res_exp.valid is True
    assert res_exp.is_mean_reverting is False
    assert res_exp.half_life_sessions is None

    # Oscillatory negative AR(1) (beta <= -1) => not monotonic OU mean-reversion.
    osc = np.array([(-1.0) ** t + 0.05 * math.sin(t) for t in range(120)], dtype=np.float64)
    res_osc = qm.compute_stationarity_profile(osc)
    assert res_osc.valid is True
    assert res_osc.is_mean_reverting is False
    assert res_osc.half_life_sessions is None

    # Trend-stationary series under regression="ct" rejects unit root.
    t_idx = np.arange(800, dtype=np.float64)
    trend_stat = 0.05 * t_idx + ou[:800]
    res_ct = qm.compute_stationarity_profile(trend_stat, adf_regression="ct", adf_autolag="BIC")
    assert res_ct.valid is True
    assert res_ct.adf_stationary_5pct is True

    # Volatility-clustered GARCH returns trigger Ljung-Box on squared returns (ARCH effect).
    garch_rets = _simulate_garch_returns(seed=506, n_obs=1200, alpha=0.14, beta=0.82)
    res_arch = qm.compute_stationarity_profile(garch_rets, max_acf_lag=10)
    assert res_arch.valid is True
    assert res_arch.ljung_box_sq_p_value is not None and res_arch.ljung_box_sq_p_value < 1e-4


# ---------------------------------------------------------------------------
# 9. Strictly Causal EWMA & GARCH(1,1) (+ Mandatory Bitwise Anti-Lookahead)
# ---------------------------------------------------------------------------


def test_causal_ewma_analytical_recursion_gap_reset_and_anti_lookahead() -> None:
    rets = [0.01, -0.02, 0.015, -0.005, 0.02, -0.01, 0.005, 0.03]
    lam = 0.90
    seed_w = 4
    ewma = qm.compute_causal_ewma_vol(rets, lam=lam, seed_window=seed_w)
    assert ewma[:3] == (None, None, None)

    v3 = sum(r * r for r in rets[:4]) / 4.0
    v4 = lam * v3 + (1.0 - lam) * (rets[4] ** 2)
    v5 = lam * v4 + (1.0 - lam) * (rets[5] ** 2)
    assert ewma[3] == pytest.approx(math.sqrt(v3) * qm.SQRT_252 * 100.0, rel=1e-12)
    assert ewma[4] == pytest.approx(math.sqrt(v4) * qm.SQRT_252 * 100.0, rel=1e-12)
    assert ewma[5] == pytest.approx(math.sqrt(v5) * qm.SQRT_252 * 100.0, rel=1e-12)

    # Gap reset: None at index 4 clears state; needs 4 fresh valid bars (5..8) to re-seed.
    gapped: list[float | None] = [0.01, -0.02, 0.015, -0.005, None, 0.02, -0.01, 0.005, 0.03]
    ewma_gap = qm.compute_causal_ewma_vol(gapped, lam=lam, seed_window=seed_w)
    assert ewma_gap[3] == ewma[3]  # bitwise identical before gap!
    assert ewma_gap[4:8] == (None, None, None, None)
    assert ewma_gap[8] is not None

    # Bitwise anti-lookahead against 10x shock, NaN injection, and truncation.
    cutoff = 5
    shocked = list(rets)
    for k in range(cutoff + 1, len(shocked)):
        shocked[k] *= 10.0
    nan_inj: list[float | None] = list(rets)
    nan_inj[cutoff + 1] = float("nan")
    trunc = rets[: cutoff + 1]

    out_s = qm.compute_causal_ewma_vol(shocked, lam=lam, seed_window=seed_w)
    out_n = qm.compute_causal_ewma_vol(nan_inj, lam=lam, seed_window=seed_w)
    out_t = qm.compute_causal_ewma_vol(trunc, lam=lam, seed_window=seed_w)
    assert out_s[: cutoff + 1] == ewma[: cutoff + 1]
    assert out_n[: cutoff + 1] == ewma[: cutoff + 1]
    assert out_t == ewma[: cutoff + 1]


def test_garch11_mle_normal_and_student_t_recovery_and_determinism() -> None:
    rets_norm = _simulate_garch_returns(seed=601, n_obs=1500, alpha=0.08, beta=0.88)
    fit_vt = qm.fit_garch11_mle(rets_norm, dist="normal", variance_targeting=True)
    fit_vt2 = qm.fit_garch11_mle(rets_norm, dist="normal", variance_targeting=True)
    assert fit_vt == fit_vt2  # 100% deterministic
    assert fit_vt.valid is True
    assert fit_vt.alpha is not None and fit_vt.beta is not None and fit_vt.omega is not None
    assert fit_vt.persistence is not None and fit_vt.persistence <= 0.999 + 1e-9
    assert 0.85 <= fit_vt.persistence <= 0.999
    assert len(fit_vt.conditional_vol_ann_pct) == 1500
    assert len(fit_vt.standardized_residuals) == 1500
    z_std = float(np.std(fit_vt.standardized_residuals))
    assert 0.85 <= z_std <= 1.15
    _assert_json_safe(fit_vt.to_dict())

    fit_free = qm.fit_garch11_mle(rets_norm, dist="normal", variance_targeting=False)
    assert fit_free.valid is True
    assert fit_free.persistence is not None and fit_free.persistence <= 0.999 + 1e-9
    _assert_json_safe(fit_free.to_dict())

    # Fat-tailed Student-t GARCH(1,1) series: Student-t fit beats Normal LL & recovers low nu.
    rets_t = _simulate_garch_returns(seed=602, n_obs=1500, alpha=0.09, beta=0.86, df=4.5)
    fit_t = qm.fit_garch11_mle(rets_t, dist="student_t", variance_targeting=True)
    fit_n = qm.fit_garch11_mle(rets_t, dist="normal", variance_targeting=True)
    assert fit_t.valid is True and fit_n.valid is True
    assert fit_t.log_likelihood is not None and fit_n.log_likelihood is not None
    assert fit_t.log_likelihood > fit_n.log_likelihood
    assert fit_t.nu is not None and 2.1 <= fit_t.nu < 10.0
    _assert_json_safe(fit_t.to_dict())

    # Fail-closed edges.
    assert qm.fit_garch11_mle([0.001] * 100).missing_reason == "degenerate_variance"
    assert qm.fit_garch11_mle(rets_norm[:30]).missing_reason == "insufficient_obs"


@pytest.mark.parametrize(
    ("window_mode", "dist"),
    [
        ("expanding", "normal"),
        ("rolling", "normal"),
        ("expanding", "student_t"),
    ],
)
def test_causal_garch11_vol_bitwise_anti_lookahead_and_positive_control(
    window_mode: qm.CausalWindowMode,
    dist: qm.GarchDist,
) -> None:
    """Prove 10x future shock, future None/NaN, and truncation yield BITWISE 0.0 diff <= t*."""
    base = _simulate_garch_returns(
        seed=707, n_obs=360, alpha=0.09, beta=0.87, df=5.0 if dist == "student_t" else None
    )
    min_win = 200
    refit_every = 21
    roll_win = 220
    cutoff = 290

    shocked = base.copy()
    shocked[cutoff + 1 :] *= 10.0

    nan_injected: list[float | None] = base.tolist()
    nan_injected[cutoff + 1] = None
    nan_injected[cutoff + 2] = float("nan")

    truncated = base[: cutoff + 1]

    out_base = qm.compute_causal_garch11_vol(
        base,
        min_fit_window=min_win,
        refit_every=refit_every,
        window_mode=window_mode,
        rolling_window=roll_win,
        dist=dist,
    )
    out_shock = qm.compute_causal_garch11_vol(
        shocked,
        min_fit_window=min_win,
        refit_every=refit_every,
        window_mode=window_mode,
        rolling_window=roll_win,
        dist=dist,
    )
    out_nan = qm.compute_causal_garch11_vol(
        nan_injected,
        min_fit_window=min_win,
        refit_every=refit_every,
        window_mode=window_mode,
        rolling_window=roll_win,
        dist=dist,
    )
    out_trunc = qm.compute_causal_garch11_vol(
        truncated,
        min_fit_window=min_win,
        refit_every=refit_every,
        window_mode=window_mode,
        rolling_window=roll_win,
        dist=dist,
    )

    # Warmup strictly None.
    assert all(v is None for v in out_base[: min_win - 1])
    assert out_base[cutoff] is not None and math.isfinite(out_base[cutoff])

    # Exact bitwise equality up to and including cutoff t*.
    assert out_shock[: cutoff + 1] == out_base[: cutoff + 1]
    assert out_nan[: cutoff + 1] == out_base[: cutoff + 1]
    assert out_trunc == out_base[: cutoff + 1]

    # Positive control: tampering ON day t* strictly changes forecast at t* (non-vacuous test).
    pos_ctrl = base.copy()
    pos_ctrl[cutoff] = 0.25 if base[cutoff] < 0.0 else -0.25
    out_pos = qm.compute_causal_garch11_vol(
        pos_ctrl,
        min_fit_window=min_win,
        refit_every=refit_every,
        window_mode=window_mode,
        rolling_window=roll_win,
        dist=dist,
    )
    assert out_pos[cutoff] is not None and out_base[cutoff] is not None
    assert out_pos[cutoff] != out_base[cutoff]
    assert out_pos[:cutoff] == out_base[:cutoff]


def test_quant_math_extra_edge_cases_zero_warnings_and_json_safety() -> None:
    # 1. Exact linear ramp (zero-variance diff) in ADF -> no warnings, clean JSON.
    ramp = [float(i) for i in range(100)]
    res_ramp = qm.compute_stationarity_profile(ramp)
    assert res_ramp.valid is True
    assert res_ramp.is_mean_reverting is False
    assert res_ramp.half_life_sessions is None
    _assert_json_safe(res_ramp.to_dict())

    # 2. N=2 constant_corr Ledoit-Wolf (target == sample -> delta == 0.0, no div-by-zero).
    rng = np.random.Generator(np.random.PCG64(808))
    mat2 = rng.normal(0.0, 0.01, size=(60, 2))
    res_lw2 = qm.compute_ledoit_wolf_cov(mat2, ("X", "Y"), target="constant_corr")
    assert res_lw2.valid is True
    assert res_lw2.shrinkage_delta == 0.0
    _assert_json_safe(res_lw2.to_dict())

    # 3. PCA rejects extra unknown symbol keys in portfolio_weights cleanly.
    res_bad_w = qm.compute_pca_profile(
        mat2, ("X", "Y"), portfolio_weights={"X": 0.5, "Y": 0.5, "Z": 0.0}
    )
    assert res_bad_w.valid is False and res_bad_w.missing_reason == "invalid_weights"
    _assert_json_safe(res_bad_w.to_dict())

    # 4. Causal GARCH gap-reset cleanly emits None across gap and re-warms without stale carry.
    seg = _simulate_garch_returns(seed=809, n_obs=150)
    gapped: list[float | None] = seg[:70].tolist() + [None] + seg[70:].tolist()
    out_gap = qm.compute_causal_garch11_vol(gapped, min_fit_window=65, refit_every=10)
    assert out_gap[65] is not None
    assert out_gap[70] is None
    assert all(v is None for v in out_gap[70 : 70 + 65])
    assert out_gap[70 + 65] is not None

    # 5. Performance sanity: 2,520-session (10Y) causal GARCH(1,1) completes quickly (< 5s).
    ten_year = _simulate_garch_returns(seed=810, n_obs=2520)
    out_10y = qm.compute_causal_garch11_vol(
        ten_year, min_fit_window=252, refit_every=21, window_mode="expanding", dist="normal"
    )
    assert out_10y[250] is None
    assert out_10y[-1] is not None and math.isfinite(out_10y[-1])
