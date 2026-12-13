"""Comprehensive boundary, anti-lookahead, stability, PCA breadth, and JSON-safety tests
for `app.domain.regime_stability` (Wave 3B / `regime-stability-v1.0`).
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import numpy as np
import pytest

from app.domain import regime_stability as rs


def _assert_json_safe(payload: dict) -> None:
    raw = json.dumps(payload, allow_nan=False)
    assert isinstance(raw, str) and len(raw) > 2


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


# ---------------------------------------------------------------------------
# Part 1: Exact Classification Boundaries for All 3 `regime_basis` Modes
# ---------------------------------------------------------------------------


def test_vix_hybrid_exact_boundaries_warmup_and_missing_values() -> None:
    # Build 20-day baseline VIX linearly spaced 10..29 (min_obs=20, rolling_window=50),
    # then probe every exact boundary with 1-session lag (`regime[t]` uses `t - 1`).
    base_vix = [10.0 + float(i) for i in range(20)]  # indices 0..19
    probes_vix: list[float | None] = [
        11.0,  # idx 20 -> p < 0.25 AND v < 15.0 => low_vol at t=21
        14.0,  # idx 21 -> v < 15, 5 vals < 14 -> p = 5.5/22 = 0.25 => normal_vol at t=22
        18.0,  # idx 22 -> middle => normal_vol at t=23
        23.0,  # idx 23 -> v >= 22.0 (and < 30, p < 0.90) => high_vol at t=24
        30.0,  # idx 24 -> v >= 30.0 => crisis at t=25
        17.0,  # idx 25 -> vix=17, vix3m=16 -> ratio=1.0625 >= 1.05 => crisis at t=26
        None,  # idx 26 -> missing lagged VIX => unknown at t=27
        10.5,  # idx 27 -> valid low_vol again at t=28 (must not be stuck unknown)
        20.0,  # idx 28 -> final point (unused for t=28)
    ]
    vix = base_vix + probes_vix
    vix3m: list[float | None] = [22.0] * len(vix)
    vix3m[25] = 16.0  # triggers ratio = 17/16 = 1.0625 >= 1.05 at lag_idx=25 -> t=26

    res = rs.classify_causal_vol_regimes(
        regime_basis="vix_hybrid",
        vix=vix,
        vix3m=vix3m,
        rolling_window=50,
        min_obs=20,
    )
    assert res.valid is True
    assert res.n_obs == len(vix)
    # Warmup: 0..19 MUST be unknown (lag_idx 0..18 < 20 obs; lag_idx=19 classifies t=20).
    assert all(r == "unknown" for r in res.regimes[:20])
    # lag_idx=19 has v=29.0, max of 10..29 -> p = 19.5/20 = 0.975 >= 0.90 -> crisis at t=20!
    assert res.regimes[20] == "crisis"
    assert res.regimes[21] == "low_vol"
    assert res.regimes[22] == "normal_vol"
    assert res.regimes[23] == "normal_vol"
    assert res.regimes[24] == "high_vol"
    assert res.regimes[25] == "crisis"
    assert res.regimes[26] == "crisis"  # VIX/VIX3M backwardation >= 1.05 override
    assert res.regimes[27] == "unknown"  # missing lagged VIX -> fail-closed unknown
    assert res.regimes[28] == "low_vol"
    assert sum(res.counts.values()) == len(vix)
    _assert_json_safe(res.to_dict())

    # Absolute low_vol guard prevents low-vol drift when VIX=16 is bottom quartile of high-VIX era.
    high_era_vix = [20.0 + float(i) * 0.5 for i in range(25)] + [16.0, 16.0]
    res_high_era = rs.classify_causal_vol_regimes(
        regime_basis="vix_hybrid",
        vix=high_era_vix,
        rolling_window=50,
        min_obs=20,
    )
    assert res_high_era.valid is True
    # At lag_idx=25, vix=16.0 has lowest percentile (<0.25) BUT vix >= 15.0 => normal_vol!
    assert res_high_era.regimes[26] == "normal_vol"


def test_asset_rv_percentile_and_asset_ewma_ratio_boundaries() -> None:
    # Construct returns with clear quiet -> medium -> elevated -> crisis vol blocks.
    rng = np.random.Generator(np.random.PCG64(901))
    quiet = rng.normal(0.0, 0.003, size=80)
    medium = rng.normal(0.0, 0.010, size=80)
    elevated = rng.normal(0.0, 0.022, size=60)
    crisis = rng.normal(0.0, 0.055, size=50)
    rets = np.concatenate([quiet, medium, elevated, crisis])

    res_rv = rs.classify_causal_vol_regimes(
        regime_basis="asset_rv_percentile",
        returns=rets,
        rolling_window=200,
        min_obs=40,
        rv_window=10,
    )
    assert res_rv.valid is True
    # Warmup: ewma needs 10 obs (first defined at idx 9), then 40 valid vol obs (idx 9..48),
    # classifying lag_idx=48 -> t=49 first!
    assert all(r == "unknown" for r in res_rv.regimes[:49])
    assert res_rv.regimes[49] != "unknown"
    assert res_rv.counts["crisis"] > 20
    assert res_rv.counts["low_vol"] > 0
    _assert_json_safe(res_rv.to_dict())

    res_ratio = rs.classify_causal_vol_regimes(
        regime_basis="asset_ewma_ratio",
        returns=rets,
        ewma_fast_span=10,
        ewma_slow_span=60,
    )
    assert res_ratio.valid is True
    # Slow EWMA first defined at idx 59 -> first classified session is t=60!
    assert all(r == "unknown" for r in res_ratio.regimes[:60])
    assert res_ratio.regimes[60] != "unknown"
    # Crisis shock at end drives fast/slow >> 1.60 -> crisis regime.
    assert "crisis" in res_ratio.regimes[-30:]
    _assert_json_safe(res_ratio.to_dict())

    # Calm-after-storm drives fast/slow < 0.80 -> low_vol regime.
    calm_after = np.concatenate([rng.normal(0.0, 0.03, size=80), rng.normal(0.0, 0.004, size=60)])
    res_calm = rs.classify_causal_vol_regimes(
        regime_basis="asset_ewma_ratio",
        returns=calm_after,
        ewma_fast_span=10,
        ewma_slow_span=50,
    )
    assert res_calm.valid is True
    assert "low_vol" in res_calm.regimes[-20:]

    # Missing/invalid parameter fail-closed checks.
    assert (
        rs.classify_causal_vol_regimes(regime_basis="vix_hybrid", vix=None).missing_reason
        == "missing_basis_series"
    )
    assert (
        rs.classify_causal_vol_regimes(
            regime_basis="asset_ewma_ratio", returns=rets, ewma_fast_span=30, ewma_slow_span=20
        ).missing_reason
        == "invalid_parameter"
    )


# ---------------------------------------------------------------------------
# Mandatory Anti-Lookahead Tests (Lag <= t*-1 AND Dev-Only Truncation)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("basis", ["vix_hybrid", "asset_rv_percentile", "asset_ewma_ratio"])
def test_classifier_strict_lag_and_future_shock_anti_lookahead(basis: rs.RegimeBasis) -> None:
    """10x shock ON day `t*` MUST leave `regime[t*]` bitwise unchanged (strict `<= t* - 1` lag).
    Positive control: shocking day `t*` DOES change `regime[t* + 1]` (non-vacuous).
    """
    rng = np.random.Generator(np.random.PCG64(902))
    n_obs = 180
    vix = 15.0 + np.abs(rng.normal(2.0, 3.0, size=n_obs))
    vix3m = vix + 2.5
    rets = rng.normal(0.0003, 0.01, size=n_obs)
    cutoff = 120

    vix_shock_at_t = vix.copy()
    vix_shock_at_t[cutoff:] *= 10.0
    vix3m_shock_at_t = vix3m.copy()
    vix3m_shock_at_t[cutoff:] *= 0.5
    rets_shock_at_t = rets.copy()
    rets_shock_at_t[cutoff:] *= 10.0

    vix_nan_after: list[float | None] = vix.tolist()
    vix_nan_after[cutoff] = None
    rets_nan_after: list[float | None] = rets.tolist()
    rets_nan_after[cutoff] = float("nan")

    kwargs_common: dict = {
        "regime_basis": basis,
        "rolling_window": 100,
        "min_obs": 30,
        "rv_window": 10,
        "ewma_fast_span": 10,
        "ewma_slow_span": 40,
    }

    base_res = rs.classify_causal_vol_regimes(vix=vix, vix3m=vix3m, returns=rets, **kwargs_common)
    shock_res = rs.classify_causal_vol_regimes(
        vix=vix_shock_at_t, vix3m=vix3m_shock_at_t, returns=rets_shock_at_t, **kwargs_common
    )
    nan_res = rs.classify_causal_vol_regimes(
        vix=vix_nan_after, vix3m=vix3m, returns=rets_nan_after, **kwargs_common
    )
    trunc_res = rs.classify_causal_vol_regimes(
        vix=vix[: cutoff + 1],
        vix3m=vix3m[: cutoff + 1],
        returns=rets[: cutoff + 1],
        **kwargs_common,
    )

    assert base_res.valid is True
    assert base_res.regimes[cutoff] != "unknown"
    # BITWISE EQUALITY up to AND INCLUDING cutoff `t*` even when `t*` itself is shocked 10x or NaN!
    assert shock_res.regimes[: cutoff + 1] == base_res.regimes[: cutoff + 1]
    assert nan_res.regimes[: cutoff + 1] == base_res.regimes[: cutoff + 1]
    assert trunc_res.regimes == base_res.regimes[: cutoff + 1]

    # Positive control: shocking `t*` DOES propagate into `t* + 1` (crisis) and NaN -> unknown.
    assert shock_res.regimes[cutoff + 1] == "crisis"
    assert nan_res.regimes[cutoff + 1] == "unknown"


# ---------------------------------------------------------------------------
# Part 2: Volatility-Regime Stratified Scorecard & Stability Diagnostics
# ---------------------------------------------------------------------------


def test_vol_regime_stability_scorecard_concentration_and_dev_only_anti_lookahead() -> None:
    rng = np.random.Generator(np.random.PCG64(903))
    # Dates span 2019..2024 so dev_end_date="2022-12-01" splits Dev vs OOS cleanly.
    dates = _trading_dates(date(2019, 1, 2), 1300)
    dev_cutoff = "2022-12-01"

    # Build deterministic 4-regime schedule inside Dev (250+ sessions per regime + 100 crisis).
    regs: list[rs.VolRegime] = []
    for i in range(len(dates)):
        if i < 40:
            regs.append("unknown")
        elif i < 340:
            regs.append("low_vol")
        elif i < 640:
            regs.append("normal_vol")
        elif i < 840:
            regs.append("high_vol")
        elif i < 960:
            regs.append("crisis")
        else:
            regs.append("normal_vol")

    bench = rng.normal(0.0003, 0.009, size=len(dates))
    # Strategy has positive edge across all 4 regimes, strongest in crisis (tail alpha!).
    active_edge_by_reg = {
        "unknown": 0.0,
        "low_vol": 0.00015,
        "normal_vol": 0.00020,
        "high_vol": 0.00035,
        "crisis": 0.00120,
    }
    strat = np.array(
        [bench[i] + active_edge_by_reg[regs[i]] for i in range(len(dates))],
        dtype=np.float64,
    )
    exposures = np.array([0.4 if regs[i] == "crisis" else 0.9 for i in range(len(dates))])
    turnovers = np.full(len(dates), 0.02, dtype=np.float64)

    res_dev = rs.evaluate_vol_regime_stability(
        dates=dates,
        strategy_returns=strat,
        benchmark_returns=bench,
        regime_labels=regs,
        exposures=exposures,
        turnovers=turnovers,
        split="dev_only",
        dev_end_date=dev_cutoff,
        min_regime_covered_sessions=63,
    )
    assert res_dev.valid is True
    assert res_dev.end_date is not None and res_dev.end_date < dev_cutoff
    assert res_dev.covered_regimes == 4
    assert res_dev.positive_regimes_count == 4
    assert res_dev.unclassified_sessions == 40
    assert res_dev.crisis_tail_alpha_pp is not None and res_dev.crisis_tail_alpha_pp > 10.0
    assert res_dev.regime_concentration_flag is False
    assert res_dev.by_regime["low_vol"].low_sample is False  # 300 >= 252
    assert res_dev.by_regime["crisis"].low_sample is True  # 120 < 252
    assert res_dev.by_regime["crisis"].n_spells == 1
    assert res_dev.by_regime["crisis"].avg_exposure == pytest.approx(0.4, abs=1e-12)
    assert res_dev.by_regime["crisis"].hist_var_95_pct is not None  # 120 >= 100
    assert res_dev.by_regime["crisis"].hist_es_95_pct is not None
    assert res_dev.by_regime["crisis"].hist_es_95_pct >= res_dev.by_regime["crisis"].hist_var_95_pct

    # Exact additive CAGR contribution check across all 5 buckets.
    contrib_sum = sum(
        float(row.cagr_contrib_pp)
        for row in res_dev.by_regime.values()
        if row.cagr_contrib_pp is not None
    )
    assert res_dev.overall_cagr_pct is not None
    assert contrib_sum == pytest.approx(res_dev.overall_cagr_pct, abs=1e-9)
    _assert_json_safe(res_dev.to_dict())

    # Anti-lookahead Dev truncation: 10x shock & NaN injection on OOS dates >= dev_cutoff
    # MUST yield BITWISE IDENTICAL `VolRegimeStabilityResult`!
    strat_oos_tampered: list[float | None] = strat.tolist()
    bench_oos_tampered: list[float | None] = bench.tolist()
    for i, d_str in enumerate(dates):
        if d_str >= dev_cutoff:
            strat_oos_tampered[i] = float("nan") if i % 2 == 0 else -0.50
            bench_oos_tampered[i] = 0.40
        else:
            pass
    res_tampered = rs.evaluate_vol_regime_stability(
        dates=dates,
        strategy_returns=strat_oos_tampered,
        benchmark_returns=bench_oos_tampered,
        regime_labels=regs,
        exposures=exposures,
        turnovers=turnovers,
        split="dev_only",
        dev_end_date=dev_cutoff,
        min_regime_covered_sessions=63,
    )
    assert res_tampered == res_dev

    # Concentration flag triggers when >75% of positive total active return comes from 1 regime.
    strat_conc = np.array(
        [bench[i] + (0.0020 if regs[i] == "crisis" else 0.00001) for i in range(len(dates))],
        dtype=np.float64,
    )
    res_conc = rs.evaluate_vol_regime_stability(
        dates=dates,
        strategy_returns=strat_conc,
        benchmark_returns=bench,
        regime_labels=regs,
        split="dev_only",
        dev_end_date=dev_cutoff,
    )
    assert res_conc.valid is True
    assert res_conc.regime_concentration_flag is True
    assert res_conc.max_regime_active_share is not None and res_conc.max_regime_active_share > 0.75
    _assert_json_safe(res_conc.to_dict())


# ---------------------------------------------------------------------------
# Part 3: 7-Asset-Class Cross-Asset Stability Matrix & Effective Independent Assets
# ---------------------------------------------------------------------------


def test_cross_asset_effective_independent_assets_collinear_vs_orthogonal() -> None:
    rng = np.random.Generator(np.random.PCG64(904))
    n_obs = 320
    dates = _trading_dates(date(2020, 1, 2), n_obs)
    regs: list[rs.VolRegime] = (
        ["low_vol"] * 80 + ["normal_vol"] * 80 + ["high_vol"] * 80 + ["crisis"] * 80
    )
    bench = rng.normal(0.0002, 0.008, size=n_obs)

    # Case 1: 4 perfectly correlated active return streams => effective_independent_assets ~= 1.0!
    common_active = rng.normal(0.0004, 0.005, size=n_obs)
    collinear_inputs = {
        sym: rs.AssetStabilityInput(
            symbol=sym,
            asset_class="us_equities",
            dates=dates,
            strategy_returns=bench + scale * common_active,
            benchmark_returns=bench,
            regime_labels=regs,
        )
        for sym, scale in [("ETF_A", 1.0), ("ETF_B", 1.2), ("ETF_C", 0.8), ("ETF_D", 1.5)]
    }
    res_col = rs.evaluate_cross_asset_stability(
        collinear_inputs, split="dev_only", dev_end_date="2022-12-01"
    )
    assert res_col.valid is True
    assert res_col.effective_independent_assets == pytest.approx(1.0, abs=1e-5)
    assert res_col.effective_independent_assets_pr == pytest.approx(1.0, abs=1e-5)
    assert res_col.active_pc1_explained_pct == pytest.approx(100.0, abs=1e-5)
    _assert_json_safe(res_col.to_dict())

    # Case 2: 4 exact orthogonal active return streams => effective_independent_assets ~= 4.0!
    raw = rng.normal(0.0, 1.0, size=(n_obs, 4))
    raw -= np.mean(raw, axis=0, keepdims=True)
    u_orth, _, _ = np.linalg.svd(raw, full_matrices=False)
    orth_active = u_orth * 0.08 + 0.0004  # identical variance, zero off-diag correlation, +alpha

    classes: tuple[rs.AssetClass, ...] = (
        "us_equities",
        "treasuries",
        "gold_metals",
        "intl_equities",
    )
    orth_inputs = {
        f"AST_{i}": rs.AssetStabilityInput(
            symbol=f"AST_{i}",
            asset_class=classes[i],
            dates=dates,
            strategy_returns=bench + orth_active[:, i],
            benchmark_returns=bench,
            regime_labels=regs,
        )
        for i in range(4)
    }
    res_orth = rs.evaluate_cross_asset_stability(
        orth_inputs, split="dev_only", dev_end_date="2022-12-01"
    )
    assert res_orth.valid is True
    assert res_orth.n_assets_valid == 4
    assert res_orth.n_classes_covered == 4
    assert res_orth.breadth_positive_assets == pytest.approx(1.0, abs=1e-12)
    assert res_orth.breadth_positive_classes == pytest.approx(1.0, abs=1e-12)
    assert res_orth.effective_independent_assets == pytest.approx(4.0, abs=1e-5)
    assert res_orth.effective_independent_assets_pr == pytest.approx(4.0, abs=1e-5)
    assert res_orth.overfit_to_single_asset_flag is False
    # 7 asset classes x 4 known regimes = 28 heatmap cells.
    assert len(res_orth.heatmap_cells) == 28
    covered_cells = [c for c in res_orth.heatmap_cells if c.covered]
    assert len(covered_cells) == 16  # 4 covered classes x 4 covered regimes
    _assert_json_safe(res_orth.to_dict())


def test_cross_asset_overfit_to_single_asset_flag_and_end_to_end_pipeline() -> None:
    rng = np.random.Generator(np.random.PCG64(905))
    n_obs = 500
    dates = _trading_dates(date(2020, 1, 2), n_obs)
    vix = 14.0 + np.abs(rng.normal(5.0, 6.0, size=n_obs))
    clf = rs.classify_causal_vol_regimes(
        regime_basis="vix_hybrid", vix=vix, rolling_window=252, min_obs=60
    )
    assert clf.valid is True

    bench = rng.normal(0.0002, 0.01, size=n_obs)
    # Primary hero crushes benchmark; 3 peers all underperform => overfit_to_single_asset_flag=True!
    inputs = {
        "HERO": rs.AssetStabilityInput(
            symbol="HERO",
            asset_class="us_equities",
            dates=dates,
            strategy_returns=bench + rng.normal(0.0015, 0.002, size=n_obs),
            benchmark_returns=bench,
            regime_labels=clf.regimes,
        ),
        "PEER_BOND": rs.AssetStabilityInput(
            symbol="PEER_BOND",
            asset_class="treasuries",
            dates=dates,
            strategy_returns=bench + rng.normal(-0.0004, 0.003, size=n_obs),
            benchmark_returns=bench,
            regime_labels=clf.regimes,
        ),
        "PEER_GOLD": rs.AssetStabilityInput(
            symbol="PEER_GOLD",
            asset_class="gold_metals",
            dates=dates,
            strategy_returns=bench + rng.normal(-0.0003, 0.003, size=n_obs),
            benchmark_returns=bench,
            regime_labels=clf.regimes,
        ),
        "PEER_INTL": rs.AssetStabilityInput(
            symbol="PEER_INTL",
            asset_class="intl_equities",
            dates=dates,
            strategy_returns=bench + rng.normal(-0.0005, 0.003, size=n_obs),
            benchmark_returns=bench,
            regime_labels=clf.regimes,
        ),
    }

    res = rs.evaluate_cross_asset_stability(
        inputs,
        primary_symbol="HERO",
        split="dev_only",
        dev_end_date="2022-12-01",
        min_regime_covered_sessions=30,
    )
    assert res.valid is True
    assert res.n_positive_assets == 1
    assert res.breadth_positive_assets == pytest.approx(0.25, abs=1e-12)
    assert res.overfit_to_single_asset_flag is True
    _assert_json_safe(res.to_dict())

    # Unknown primary_symbol fails closed cleanly.
    bad_prim = rs.evaluate_cross_asset_stability(inputs, primary_symbol="UNKNOWN_SYM")
    assert bad_prim.valid is False and bad_prim.missing_reason == "invalid_parameter"
    _assert_json_safe(bad_prim.to_dict())

    # End-to-end pipeline anti-lookahead across classify -> evaluate_cross_asset_stability:
    # shocking VIX and returns >= dev_cutoff yields BITWISE IDENTICAL Dev cross-asset output!
    long_dates = _trading_dates(date(2019, 1, 2), 1300)
    dev_cutoff = "2022-12-01"
    vix_long = 15.0 + np.abs(rng.normal(4.0, 5.0, size=len(long_dates)))
    bench_long = rng.normal(0.0002, 0.01, size=len(long_dates))
    strat_long = bench_long + rng.normal(0.0004, 0.004, size=len(long_dates))

    clf_base = rs.classify_causal_vol_regimes(
        regime_basis="vix_hybrid", vix=vix_long, rolling_window=252, min_obs=60
    )
    res_e2e_base = rs.evaluate_cross_asset_stability(
        {
            "SPY_SYNTH": rs.AssetStabilityInput(
                symbol="SPY_SYNTH",
                asset_class="us_equities",
                dates=long_dates,
                strategy_returns=strat_long,
                benchmark_returns=bench_long,
                regime_labels=clf_base.regimes,
            ),
            "TLT_SYNTH": rs.AssetStabilityInput(
                symbol="TLT_SYNTH",
                asset_class="treasuries",
                dates=long_dates,
                strategy_returns=bench_long * 0.5 + 0.0002,
                benchmark_returns=bench_long * 0.5,
                regime_labels=clf_base.regimes,
            ),
        },
        split="dev_only",
        dev_end_date=dev_cutoff,
        min_regime_covered_sessions=30,
    )

    vix_tampered = vix_long.copy()
    strat_tampered: list[float | None] = strat_long.tolist()
    bench_tampered: list[float | None] = bench_long.tolist()
    for i, d_str in enumerate(long_dates):
        if d_str >= dev_cutoff:
            vix_tampered[i] = 95.0
            strat_tampered[i] = float("nan") if i % 3 == 0 else -0.45
            bench_tampered[i] = 0.35
        else:
            pass

    clf_tamp = rs.classify_causal_vol_regimes(
        regime_basis="vix_hybrid", vix=vix_tampered, rolling_window=252, min_obs=60
    )
    res_e2e_tamp = rs.evaluate_cross_asset_stability(
        {
            "SPY_SYNTH": rs.AssetStabilityInput(
                symbol="SPY_SYNTH",
                asset_class="us_equities",
                dates=long_dates,
                strategy_returns=strat_tampered,
                benchmark_returns=bench_tampered,
                regime_labels=clf_tamp.regimes,
            ),
            "TLT_SYNTH": rs.AssetStabilityInput(
                symbol="TLT_SYNTH",
                asset_class="treasuries",
                dates=long_dates,
                strategy_returns=bench_long * 0.5 + 0.0002,
                benchmark_returns=bench_long * 0.5,
                regime_labels=clf_tamp.regimes,
            ),
        },
        split="dev_only",
        dev_end_date=dev_cutoff,
        min_regime_covered_sessions=30,
    )
    assert res_e2e_base.valid is True
    assert res_e2e_tamp == res_e2e_base
    _assert_json_safe(res_e2e_base.to_dict())


def test_rolling_window_expiration_and_fail_closed_edges() -> None:
    # Verify strictly rolling (NOT expanding) window: old VIX=45 spikes expire once past window!
    vix = [45.0] * 5 + [15.0 + 0.1 * i for i in range(25)] + [18.5, 18.5]
    # rolling_window=20, min_obs=15:
    # At lag_idx=30 (vix=18.5), window is [11..30] (all 15.6..17.4 + 18.5; old 45.0 expired!).
    # So 18.5 is strictly the maximum in [11..30] => p = 19.5/20 = 0.975 >= 0.90 => crisis at t=31!
    # (If it were expanding, 5 values of 45.0 would keep p = 25.5/31 = 0.82 < 0.90 => high_vol!)
    res_roll = rs.classify_causal_vol_regimes(
        regime_basis="vix_hybrid", vix=vix, rolling_window=20, min_obs=15
    )
    assert res_roll.valid is True
    assert res_roll.regimes[31] == "crisis"

    # Fail-closed checks for evaluate_vol_regime_stability & evaluate_cross_asset_stability.
    dates_oos_only = _trading_dates(date(2023, 1, 3), 10)
    r_oos_empty = rs.evaluate_vol_regime_stability(
        dates=dates_oos_only,
        strategy_returns=[0.001] * 10,
        benchmark_returns=[0.001] * 10,
        regime_labels=["normal_vol"] * 10,
        split="dev_only",
        dev_end_date="2022-12-01",
    )
    assert r_oos_empty.valid is False and r_oos_empty.missing_reason == "insufficient_obs"
    _assert_json_safe(r_oos_empty.to_dict())

    dates_10 = _trading_dates(date(2020, 1, 2), 10)
    r_len = rs.evaluate_vol_regime_stability(
        dates=dates_10,
        strategy_returns=[0.001] * 9,
        benchmark_returns=[0.001] * 10,
        regime_labels=["normal_vol"] * 10,
    )
    assert r_len.valid is False and r_len.missing_reason == "length_mismatch"

    r_unsorted = rs.evaluate_vol_regime_stability(
        dates=[dates_10[1], dates_10[0]],
        strategy_returns=[0.001, 0.001],
        benchmark_returns=[0.001, 0.001],
        regime_labels=["normal_vol", "normal_vol"],
    )
    assert r_unsorted.valid is False and r_unsorted.missing_reason == "invalid_parameter"

    r_wipe = rs.evaluate_vol_regime_stability(
        dates=dates_10[:3],
        strategy_returns=[0.01, -1.0, 0.01],
        benchmark_returns=[0.01, 0.01, 0.01],
        regime_labels=["normal_vol"] * 3,
    )
    assert r_wipe.valid is False and r_wipe.missing_reason == "non_positive_equity"

    # Partial-valid cross-asset panel preserves valid asset while recording invalid asset's reason.
    partial_panel = {
        "GOOD": rs.AssetStabilityInput(
            symbol="GOOD",
            asset_class="us_equities",
            dates=dates_10,
            strategy_returns=[0.002] * 10,
            benchmark_returns=[0.001] * 10,
            regime_labels=["normal_vol"] * 10,
        ),
        "BAD": rs.AssetStabilityInput(
            symbol="BAD",
            asset_class="credit",
            dates=dates_10,
            strategy_returns=[0.002, None] + [0.002] * 8,
            benchmark_returns=[0.001] * 10,
            regime_labels=["normal_vol"] * 10,
        ),
    }
    res_part = rs.evaluate_cross_asset_stability(
        partial_panel, split="dev_only", dev_end_date="2022-12-01", min_regime_covered_sessions=5
    )
    assert res_part.valid is True
    assert res_part.n_assets_total == 2 and res_part.n_assets_valid == 1
    by_sym = {row.symbol: row for row in res_part.assets}
    assert by_sym["GOOD"].valid is True
    assert by_sym["BAD"].valid is False and by_sym["BAD"].missing_reason == "non_finite_input"
    _assert_json_safe(res_part.to_dict())

    # All-invalid cross-asset panel fails closed with no_valid_assets.
    res_all_bad = rs.evaluate_cross_asset_stability({"BAD": partial_panel["BAD"]})
    assert res_all_bad.valid is False and res_all_bad.missing_reason == "no_valid_assets"
    _assert_json_safe(res_all_bad.to_dict())
