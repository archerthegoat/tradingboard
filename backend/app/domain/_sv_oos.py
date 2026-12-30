"""Fresh-Tail OOS non-contradiction evaluator and top-level `validate_strategy` orchestrator.

Strictly pure Python (stdlib + sibling `app.domain.*` only, zero I/O, zero Pydantic,
zero `pandas`/`numpy`, zero `adjclose`, `BARE_IF_LIMIT = 0`).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain._sv_benchmarks import (
    _applied_risky_exposures,
    _applied_window_weights,
    _build_market_matrices,
    _PrecomputedMarketMatrices,
    _simulate_constant_benchmark_warm_started,
    compute_exposure_matched_benchmark_metrics,
    compute_window_benchmarks,
)
from app.domain._sv_nulls import run_matched_nulls
from app.domain._sv_risk import compute_dev_min_trl, evaluate_dev_vol_regime_summary
from app.domain._sv_robustness import (
    evaluate_crisis_anatomy,
    evaluate_crisis_consistency,
    evaluate_purged_walk_forward,
    evaluate_strategy_loco,
    evaluate_strategy_plateau,
)
from app.domain._sv_stats import (
    _curve_drawdown_ulcer_cagr,
    _primary_stat_from_returns,
    _validate_domain_iso_date,
    compute_hac_sharpe,
    compute_mertens_hac_se,
    compute_politis_romano_ci,
    compute_schmitt_switches,
    compute_strategy_data_fingerprint,
    compute_strategy_dsr,
    compute_weight_vector_activity,
    derive_strategy_hypothesis_family,
    evaluate_dev_activity_gate,
    evaluate_v16_dev_activity_gate,
    is_long_history_dev_tier_allowed,
    resolve_dev_scored_cutoff,
    resolve_strategy_data_tier,
)
from app.domain._sv_types import (
    BOOTSTRAP_RESAMPLES,
    BREAKEVEN_MIN_MULTIPLIER,
    DEV_MIN_TRL_ALPHA,
    DEV_MIN_TRL_SR_BENCHMARK_ANN,
    DEV_P_VALUE_THRESHOLD,
    EVIDENCE_GRADE_CONSISTENT,
    MAX_CAGR_GIVEUP_PP,
    MIN_MULTI_ASSET_L1_DISPERSION,
    MIN_OOS_MATERIAL_REBALANCES,
    MIN_OOS_SESSIONS,
    MIN_OOS_SWITCHES,
    NULL_MAX_DRAWS,
    OOS_DRAWDOWN_BENCH_A_MIN_DD,
    OOS_MDD_RATIO_CAP,
    OOS_NET_ACTIVE_FLOOR,
    OOS_SHARPE_Z_FLOOR,
    OOS_TURNOVER_RATIO_CAP,
    V16_BREAKEVEN_MIN_MULTIPLIER,
    V16_CALMAR_BENCH_MULT,
    V16_CALMAR_FLOOR,
    V16_DEV_EXPOSURE_MIN,
    V16_DSR_MIN,
    V16_MATCHED_ACTIVE_HAC_T_MIN,
    V16_MATCHED_EX_IR_MIN,
    V16_MAX_DEV_MDD_FRAC,
    V16_MIN_DEV_MATERIAL_REBALANCES,
    V16_MIN_DEV_MATERIAL_REBALANCES_PER_YEAR,
    V16_MIN_DEV_ROUND_TRIPS,
    V16_MIN_DEV_ROUND_TRIPS_PER_YEAR,
    V16_UPI_BENCH_MULT,
    ExposureMatchedBenchmarkResult,
    StrategyCrisisConsistencyResult,
    StrategyLocoResult,
    StrategyOosResult,
    StrategyPlateauResult,
    StrategyValidationReport,
)

# ---------------------------------------------------------------------------
# 7. Fresh-Tail OOS Non-Contradiction Test
# ---------------------------------------------------------------------------


def _resolve_fresh_tail_oos_start_idx(
    dates: Sequence[str],
    *,
    oos_start: str,
    embargo_sessions: int,
    upstream_last_peek_oos_end: str | None,
) -> int | None:
    """Resolve trading-session index `start = max(idx(first >= oos_start), j + 1 + emb)`."""
    _validate_domain_iso_date(oos_start, "oos_start")
    if upstream_last_peek_oos_end is not None:
        _validate_domain_iso_date(upstream_last_peek_oos_end, "upstream_last_peek_oos_end")
    else:
        pass
    base_idx: int | None = None
    for idx, d_str in enumerate(dates):
        if d_str >= oos_start:
            base_idx = idx
            break
        else:
            pass
    if base_idx is None:
        return None
    else:
        pass

    start_idx = max(2, base_idx)
    if upstream_last_peek_oos_end is not None:
        j_idx = -1
        for idx, d_str in enumerate(dates):
            if d_str <= upstream_last_peek_oos_end:
                j_idx = idx
            else:
                break
        start_idx = max(start_idx, j_idx + 1 + embargo_sessions)
    else:
        pass
    return start_idx if start_idx < len(dates) else None


def evaluate_fresh_tail_oos(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    *,
    oos_start: str,
    dev_sr_stage_a: float | None,
    dev_turn_ann: float,
    dev_w_bar: Mapping[str, float],
    oos_peek_count: int,
    upstream_last_peek_oos_end: str | None = None,
    upstream_peek_end_unknown: bool = False,
) -> StrategyOosResult:
    """Evaluate Fresh-Tail sealed OOS non-contradiction checks (4 checks + 3 insufficient gates)."""
    if upstream_peek_end_unknown:
        return StrategyOosResult(
            oos_start=oos_start,
            oos_scored_start=None,
            oos_end=None,
            n_sessions=0,
            oos_peek_count=oos_peek_count,
            oos_contaminated=False,
            status="fail",
            passed=False,
            evidence_grade=None,
            switches=0,
            e_bar_oos=None,
            sr_oos_stage_a=None,
            se_ann_oos=None,
            sharpe_z_score=None,
            ann_net_active_b=None,
            mdd_b_strat_frac=None,
            mdd_b_bench_b_frac=None,
            mdd_b_bench_a_frac=None,
            turn_ann_oos=None,
            turn_ann_dev=dev_turn_ann,
            check1_sharpe_pass=None,
            check2_net_active_pass=None,
            check3_mdd_pass=None,
            check4_turnover_pass=None,
            dev_wbar_ann_net_active_b=None,
            benchb_dev_wbar_sign_flip=False,
            reason="lineage_peek_end_unknown",
        )
    else:
        pass

    if oos_peek_count > verify_core.MAX_OOS_PEEKS_UNCONTAMINATED:
        return StrategyOosResult(
            oos_start=oos_start,
            oos_scored_start=None,
            oos_end=None,
            n_sessions=0,
            oos_peek_count=oos_peek_count,
            oos_contaminated=True,
            status="fail",
            passed=False,
            evidence_grade=None,
            switches=0,
            e_bar_oos=None,
            sr_oos_stage_a=None,
            se_ann_oos=None,
            sharpe_z_score=None,
            ann_net_active_b=None,
            mdd_b_strat_frac=None,
            mdd_b_bench_b_frac=None,
            mdd_b_bench_a_frac=None,
            turn_ann_oos=None,
            turn_ann_dev=dev_turn_ann,
            check1_sharpe_pass=None,
            check2_net_active_pass=None,
            check3_mdd_pass=None,
            check4_turnover_pass=None,
            dev_wbar_ann_net_active_b=None,
            benchb_dev_wbar_sign_flip=False,
            reason=(
                f"血缘 OOS 查看次数已达 {oos_peek_count} 次"
                f"（> {verify_core.MAX_OOS_PEEKS_UNCONTAMINATED}），阻断读取"
            ),
        )
    else:
        pass

    emb = sp.effective_embargo_sessions(spec)
    oos_idx = _resolve_fresh_tail_oos_start_idx(
        mats.dates,
        oos_start=oos_start,
        embargo_sessions=emb,
        upstream_last_peek_oos_end=upstream_last_peek_oos_end,
    )
    all_oos_dates = [d for d in mats.dates if d >= oos_start]
    oos_end_date = all_oos_dates[-1] if all_oos_dates else None

    if oos_idx is None:
        return StrategyOosResult(
            oos_start=oos_start,
            oos_scored_start=None,
            oos_end=oos_end_date,
            n_sessions=0,
            oos_peek_count=oos_peek_count,
            oos_contaminated=False,
            status="insufficient_oos",
            passed=False,
            evidence_grade=None,
            switches=0,
            e_bar_oos=None,
            sr_oos_stage_a=None,
            se_ann_oos=None,
            sharpe_z_score=None,
            ann_net_active_b=None,
            mdd_b_strat_frac=None,
            mdd_b_bench_b_frac=None,
            mdd_b_bench_a_frac=None,
            turn_ann_oos=None,
            turn_ann_dev=dev_turn_ann,
            check1_sharpe_pass=None,
            check2_net_active_pass=None,
            check3_mdd_pass=None,
            check4_turnover_pass=None,
            dev_wbar_ann_net_active_b=None,
            benchb_dev_wbar_sign_flip=False,
            reason=f"OOS 新鲜尾有效交易日 0 < {MIN_OOS_SESSIONS}",
        )
    else:
        pass

    oos_end_idx = len(mats.dates) - 1
    n_oos = oos_end_idx - oos_idx + 1
    scored_start_date = mats.dates[oos_idx]
    scored_end_date = mats.dates[oos_end_idx]

    w_oos, _, _, _, _ = _applied_window_weights(mats, oos_idx, oos_end_idx)
    n_risky_oos = len(spec.universe.symbols)
    w_oos_risky = [row[:n_risky_oos] for row in w_oos]
    e_oos = _applied_risky_exposures(mats, oos_idx, oos_end_idx)
    e_bar_oos, switches_oos, _, _ = compute_schmitt_switches(e_oos)
    is_multi_asset_oos = n_risky_oos >= 2
    oos_l1_disp, oos_mat_rebal = compute_weight_vector_activity(w_oos_risky)
    bench_oos = compute_window_benchmarks(
        spec,
        bundle,
        mats,
        start_idx=oos_idx,
        end_idx=oos_end_idx,
        fallback_bench_a_weights=dev_w_bar,
        include_uniform_tilt=False,
    )
    # B3: Dev-`w_bar` sensitivity diagnostic over OOS.
    _, r_b_dev_wbar_oos, _ = _simulate_constant_benchmark_warm_started(
        spec,
        bundle,
        mats,
        start_idx=oos_idx,
        end_idx=oos_end_idx,
        weights=dev_w_bar,
        bench_symbols=mats.symbols,
    )
    r_a_strat_oos = [backtest.days[k].r_stage_a for k in range(oos_idx, oos_end_idx + 1)]
    r_b_strat_oos = [backtest.days[k].r_stage_b for k in range(oos_idx, oos_end_idx + 1)]
    turn_ann_oos = (
        math.fsum(backtest.days[k].turnover for k in range(oos_idx, oos_end_idx + 1))
        * 252.0
        / n_oos
    )
    _, _, mdd_s_oos_frac, _ = _curve_drawdown_ulcer_cagr(r_b_strat_oos)

    d_a_oos = [r_a_strat_oos[i] - bench_oos.r_a_bench_b[i] for i in range(n_oos)]
    d_b_oos = [r_b_strat_oos[i] - bench_oos.r_b_bench_b[i] for i in range(n_oos)]
    ann_net_active_b = (math.fsum(d_b_oos) / n_oos) * 252.0
    dev_wbar_ann_active_b = (
        math.fsum(r_b_strat_oos[i] - r_b_dev_wbar_oos[i] for i in range(n_oos)) / n_oos
    ) * 252.0
    sign_flip = (
        (ann_net_active_b >= OOS_NET_ACTIVE_FLOOR)
        != (dev_wbar_ann_active_b >= OOS_NET_ACTIVE_FLOOR)
    ) or ((ann_net_active_b >= 0.0) != (dev_wbar_ann_active_b >= 0.0))

    # Check the 3 `insufficient_oos` triggers.
    insuff_reasons: list[str] = []
    if n_oos < MIN_OOS_SESSIONS:
        insuff_reasons.append(f"OOS 新鲜尾有效交易日 {n_oos} < {MIN_OOS_SESSIONS}")
    else:
        pass
    oos_scalar_active = switches_oos >= MIN_OOS_SWITCHES
    oos_rotation_active = (
        is_multi_asset_oos
        and oos_l1_disp >= MIN_MULTI_ASSET_L1_DISPERSION - 1e-12
        and oos_mat_rebal >= MIN_OOS_MATERIAL_REBALANCES
    )
    if not oos_scalar_active and not oos_rotation_active:
        if is_multi_asset_oos:
            insuff_reasons.append(
                f"OOS 活跃度不足（Schmitt 切换 {switches_oos} < {MIN_OOS_SWITCHES}，"
                f"L1 权重分散 {oos_l1_disp:.3f} < {MIN_MULTI_ASSET_L1_DISPERSION:.2f} 或 "
                f"实质调仓 {oos_mat_rebal} < {MIN_OOS_MATERIAL_REBALANCES}）"
            )
        else:
            insuff_reasons.append(f"OOS Schmitt 切换 {switches_oos} < {MIN_OOS_SWITCHES}")
    else:
        pass
    if (
        spec.objective_enum == "drawdown"
        and bench_oos.mdd_a_stage_b_frac < OOS_DRAWDOWN_BENCH_A_MIN_DD
    ):
        insuff_reasons.append(
            f"drawdown 目标 OOS Benchmark A 最大回撤 "
            f"{bench_oos.mdd_a_stage_b_frac * 100:.2f}% < 10.0%"
        )
    else:
        pass

    hac_oos = compute_hac_sharpe(d_a_oos)
    se_ann_oos = compute_mertens_hac_se(hac_oos)

    if insuff_reasons:
        return StrategyOosResult(
            oos_start=oos_start,
            oos_scored_start=scored_start_date,
            oos_end=scored_end_date,
            n_sessions=n_oos,
            oos_peek_count=oos_peek_count,
            oos_contaminated=False,
            status="insufficient_oos",
            passed=False,
            evidence_grade=None,
            switches=switches_oos,
            e_bar_oos=e_bar_oos,
            sr_oos_stage_a=hac_oos.sr_ann,
            se_ann_oos=se_ann_oos,
            sharpe_z_score=None,
            ann_net_active_b=ann_net_active_b,
            mdd_b_strat_frac=mdd_s_oos_frac,
            mdd_b_bench_b_frac=bench_oos.mdd_b_stage_b_frac,
            mdd_b_bench_a_frac=bench_oos.mdd_a_stage_b_frac,
            turn_ann_oos=turn_ann_oos,
            turn_ann_dev=dev_turn_ann,
            check1_sharpe_pass=None,
            check2_net_active_pass=None,
            check3_mdd_pass=None,
            check4_turnover_pass=None,
            dev_wbar_ann_net_active_b=dev_wbar_ann_active_b,
            benchb_dev_wbar_sign_flip=sign_flip,
            reason="；".join(insuff_reasons),
            mean_l1_dispersion_oos=oos_l1_disp,
            material_rebalances_oos=oos_mat_rebal,
        )
    else:
        pass

    # Evaluate the 4 non-contradiction checks.
    fail_list: list[str] = []
    z_score: float | None = None
    if hac_oos.sr_ann is None or dev_sr_stage_a is None or se_ann_oos is None:
        c1_pass = False
        fail_list.append("se_degenerate" if se_ann_oos is None else "lo_variance_degenerate")
    else:
        z_score = (hac_oos.sr_ann - dev_sr_stage_a) / se_ann_oos
        c1_pass = z_score >= OOS_SHARPE_Z_FLOOR
        if not c1_pass:
            fail_list.append(f"OOS 主动 HAC 夏普退化 z={z_score:.3f} < {OOS_SHARPE_Z_FLOOR}")
        else:
            pass

    c2_pass = ann_net_active_b >= OOS_NET_ACTIVE_FLOOR
    if not c2_pass:
        fail_list.append(f"OOS Stage B 年化净主动收益 {ann_net_active_b * 100:.2f}% < -0.50%")
    else:
        pass

    c3_pass = mdd_s_oos_frac <= OOS_MDD_RATIO_CAP * bench_oos.mdd_b_stage_b_frac + 1e-12
    if not c3_pass:
        fail_list.append(
            f"OOS Stage B MDD {mdd_s_oos_frac * 100:.2f}% > 1.25 × Benchmark B "
            f"({bench_oos.mdd_b_stage_b_frac * 100:.2f}%)"
        )
    else:
        pass

    c4_pass = turn_ann_oos <= OOS_TURNOVER_RATIO_CAP * dev_turn_ann + 1e-12
    if not c4_pass:
        fail_list.append(f"OOS 年化换手 {turn_ann_oos:.3f} > 1.50 × Dev ({dev_turn_ann:.3f})")
    else:
        pass

    all_passed = c1_pass and c2_pass and c3_pass and c4_pass
    return StrategyOosResult(
        oos_start=oos_start,
        oos_scored_start=scored_start_date,
        oos_end=scored_end_date,
        n_sessions=n_oos,
        oos_peek_count=oos_peek_count,
        oos_contaminated=False,
        status="pass" if all_passed else "fail",
        passed=all_passed,
        evidence_grade=EVIDENCE_GRADE_CONSISTENT if all_passed else None,
        switches=switches_oos,
        e_bar_oos=e_bar_oos,
        sr_oos_stage_a=hac_oos.sr_ann,
        se_ann_oos=se_ann_oos,
        sharpe_z_score=z_score,
        ann_net_active_b=ann_net_active_b,
        mdd_b_strat_frac=mdd_s_oos_frac,
        mdd_b_bench_b_frac=bench_oos.mdd_b_stage_b_frac,
        mdd_b_bench_a_frac=bench_oos.mdd_a_stage_b_frac,
        turn_ann_oos=turn_ann_oos,
        turn_ann_dev=dev_turn_ann,
        check1_sharpe_pass=c1_pass,
        check2_net_active_pass=c2_pass,
        check3_mdd_pass=c3_pass,
        check4_turnover_pass=c4_pass,
        dev_wbar_ann_net_active_b=dev_wbar_ann_active_b,
        benchb_dev_wbar_sign_flip=sign_flip,
        reason=None if all_passed else "；".join(fail_list),
        mean_l1_dispersion_oos=oos_l1_disp,
        material_rebalances_oos=oos_mat_rebal,
    )


# ---------------------------------------------------------------------------
# 8. Top-Level Strategy Validation Entrypoint
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ValidationAccelerationHooks:
    """Optional pure-stdlib callback hooks used by `strategy_fast` (`strategy-proto-v1.3`)."""

    protocol_version: str
    run_backtest: Callable[..., eng.StrategyBacktestResult]
    run_matched_nulls: Callable[..., Any]
    politis_romano_ci: Callable[..., Any]
    evaluate_plateau: Callable[..., StrategyPlateauResult]


def validate_strategy(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    *,
    mode: verify_core.ValidationMode = "explore",
    oos_start: str = verify_core.FINAL_OOS_START,
    oos_peek_count: int = 0,
    fdr_pass: bool | None = None,
    n_trials_lineage: int = 1,
    empirical_sr_var: float | None = None,
    same_family_strategy_rows: int = 0,
    upstream_last_peek_oos_end: str | None = None,
    upstream_peek_end_unknown: bool = False,
    survivorship_unverified: bool = False,
    run_nulls: bool | None = None,
    run_plateau: bool | None = None,
    null_max_draws: int = NULL_MAX_DRAWS,
    bootstrap_resamples: int = BOOTSTRAP_RESAMPLES,
    vix_series: Sequence[tuple[str, float]] | None = None,
    protocol_version: str | None = None,
    factor_screen_trials: int = 0,
    _hooks: _ValidationAccelerationHooks | None = None,
) -> StrategyValidationReport:
    """Execute Strategy Verification Protocol v1 in `descriptive`, `explore`, or `promote_check`.

    Physical OOS isolation:
    - In `descriptive` and `explore` modes, `bundle` is IMMEDIATELY truncated to `<= dev_scored_end`
      (strictly before `oos_start` minus `effective_embargo_sessions`) before running the engine,
      computing fingerprints, nulls, plateau, or crisis anatomy — OOS bars are never read.
    - In `promote_check` mode, Dev fingerprint and Dev validation strictly use `[2 .. dev_end_idx]`
      yielding bit-identical Dev metrics, fingerprint, and `perm_seed` as `explore`.
    """
    _validate_domain_iso_date(oos_start, "oos_start")
    if upstream_last_peek_oos_end is not None:
        _validate_domain_iso_date(upstream_last_peek_oos_end, "upstream_last_peek_oos_end")
    else:
        pass
    if protocol_version is not None:
        eff_protocol_version = protocol_version
    elif _hooks is not None:
        eff_protocol_version = _hooks.protocol_version
    else:
        eff_protocol_version = sp.STRATEGY_PROTOCOL_VERSION
    if eff_protocol_version not in sp.SUPPORTED_STRATEGY_PROTOCOL_VERSIONS:
        raise ValueError(f"unsupported protocol_version: {eff_protocol_version!r}")
    else:
        pass
    is_v1_4_only = eff_protocol_version == sp.STRATEGY_PROTOCOL_VERSION_V1_4
    is_v1_6 = eff_protocol_version == sp.STRATEGY_PROTOCOL_VERSION_V1_6
    is_v1_4_plus = eff_protocol_version in sp.POOLED_V14_PLUS_PROTOCOL_VERSIONS
    if mode != "descriptive":
        if run_nulls is False or run_plateau is False:
            raise ValueError(
                "run_nulls and run_plateau cannot be disabled outside descriptive mode"
            )
        else:
            pass
        if null_max_draws != NULL_MAX_DRAWS or bootstrap_resamples != BOOTSTRAP_RESAMPLES:
            raise ValueError(
                "null_max_draws and bootstrap_resamples are pinned to protocol constants "
                "outside descriptive mode"
            )
        else:
            pass
    else:
        pass

    hypothesis_family = derive_strategy_hypothesis_family(
        spec, bundle.event_metadata, protocol_version=eff_protocol_version
    )
    spec_hash = spec.spec_hash()
    dev_scored_end, _ = resolve_dev_scored_cutoff(spec, bundle, oos_start=oos_start)
    emb = sp.effective_embargo_sessions(spec)

    # Physical Dev truncation: `descriptive`, `explore`, and the entire Dev phase of
    # `promote_check` run strictly on `dev_bundle` (zero OOS bars ever read prior to unsealing).
    dev_bundle = bundle.truncate_as_of(dev_scored_end)
    data_fp = compute_strategy_data_fingerprint(
        spec,
        dev_bundle,
        oos_start=oos_start,
        dev_end_date=dev_scored_end,
    )
    _, perm_seed = verify_core.derive_perm_seed(spec_hash, data_fp)

    dev_prep_cache = eng.BundlePrepCache(dev_bundle)
    bt_fn = _hooks.run_backtest if _hooks is not None else eng.run_strategy_backtest
    dev_backtest = bt_fn(spec, dev_bundle, prep_cache=dev_prep_cache)
    data_tier = resolve_strategy_data_tier(dev_backtest.symbol_data_tiers)
    dev_long_history_index = is_long_history_dev_tier_allowed(
        eff_protocol_version,
        data_tier,
        mode=mode,
    )
    if mode == "promote_check" and data_tier == "synthetic_tr":
        raise ValueError("synthetic_tr_forbidden_for_oos_and_promotion")
    else:
        pass

    dev_mats = _build_market_matrices(spec, dev_bundle, dev_backtest)
    dev_end_idx = len(dev_mats.dates) - 1
    if dev_end_idx < 2:
        raise ValueError("insufficient_dev_scored_sessions: fewer than 1 post-warmup Dev session")
    else:
        pass
    dev_start_idx = 2
    n_dev = dev_end_idx - dev_start_idx + 1

    # Dev activity gate (strictly risky sleeve exposure & risky columns), benchmarks, HAC Sharpe.
    w_dev, _, _, _, _ = _applied_window_weights(dev_mats, dev_start_idx, dev_end_idx)
    n_risky_dev = len(spec.universe.symbols)
    w_dev_risky = [row[:n_risky_dev] for row in w_dev]
    e_dev_risky = _applied_risky_exposures(dev_mats, dev_start_idx, dev_end_idx)
    v16_activity_details: dict[str, Any] | None = None
    if is_v1_6:
        dev_activity, v16_activity_details = evaluate_v16_dev_activity_gate(
            e_dev_risky,
            objective=spec.objective_enum,
            weight_rows=w_dev_risky,
        )
    else:
        dev_activity = evaluate_dev_activity_gate(
            e_dev_risky,
            objective=spec.objective_enum,
            weight_rows=w_dev_risky,
        )
    dev_bench = compute_window_benchmarks(
        spec,
        dev_bundle,
        dev_mats,
        start_idx=dev_start_idx,
        end_idx=dev_end_idx,
        include_uniform_tilt=True,
    )

    r_a_dev = [dev_backtest.days[k].r_stage_a for k in range(dev_start_idx, dev_end_idx + 1)]
    r_b_dev = [dev_backtest.days[k].r_stage_b for k in range(dev_start_idx, dev_end_idx + 1)]
    uc_dev = [dev_backtest.days[k].unit_cost for k in range(dev_start_idx, dev_end_idx + 1)]
    d_a_dev = [r_a_dev[i] - dev_bench.r_a_bench_b[i] for i in range(n_dev)]
    d_b_dev = [r_b_dev[i] - dev_bench.r_b_bench_b[i] for i in range(n_dev)]

    dev_hac_a = compute_hac_sharpe(d_a_dev)
    dev_hac_b = compute_hac_sharpe(d_b_dev)
    dev_dates_scored = dev_mats.dates[dev_start_idx : dev_end_idx + 1]
    if spec.objective_enum == "drawdown" and not is_v1_4_only:
        min_trl_series = [r_b_dev[i] - dev_mats.c_on[dev_start_idx + i] for i in range(n_dev)]
    else:
        min_trl_series = d_b_dev
    dev_min_trl = compute_dev_min_trl(
        min_trl_series,
        sr_benchmark_ann=DEV_MIN_TRL_SR_BENCHMARK_ANN,
        alpha=DEV_MIN_TRL_ALPHA,
        use_hac=True,
    )
    dev_vix_by_date: dict[str, float] | None = None
    if vix_series is not None:
        filtered_vix: dict[str, float] = {}
        for v_date, v_val in vix_series:
            if (
                isinstance(v_date, str)
                and v_date <= dev_scored_end
                and not isinstance(v_val, bool)
                and isinstance(v_val, (int, float))
                and math.isfinite(float(v_val))
                and float(v_val) > 0.0
            ):
                filtered_vix[v_date] = float(v_val)
            else:
                pass
        dev_vix_by_date = filtered_vix if filtered_vix else None
    elif "VIX" in dev_bundle.bars_by_symbol:
        filtered_vix = {
            b.date: float(b.close)
            for b in dev_bundle.bars_by_symbol["VIX"]
            if b.date <= dev_scored_end and math.isfinite(b.close) and b.close > 0.0
        }
        dev_vix_by_date = filtered_vix if filtered_vix else None
    else:
        pass
    dev_vol_regime = evaluate_dev_vol_regime_summary(
        dev_dates_scored,
        r_b_dev,
        dev_bench.r_b_bench_b,
        dev_bench.r_b_bench_a,
        vix_by_date=dev_vix_by_date,
    )
    resolved_max_dd_frac = sp.resolve_max_tolerable_dd_frac(spec)
    stat_obs_a = _primary_stat_from_returns(
        spec.objective_enum,
        r_a_dev,
        dev_bench.r_a_bench_b,
    )
    stat_obs_b = _primary_stat_from_returns(
        spec.objective_enum,
        r_b_dev,
        dev_bench.r_b_bench_b,
    )

    cagr_s_b, ulcer_s_b, mdd_s_b, _ = _curve_drawdown_ulcer_cagr(r_b_dev)
    delta_ulcer_dev: float | None = None
    cagr_giveup_dev: float | None = None
    if dev_bench.ulcer_b_stage_b_pct is not None and ulcer_s_b is not None:
        delta_ulcer_dev = dev_bench.ulcer_b_stage_b_pct - ulcer_s_b
    else:
        pass
    if dev_bench.cagr_b_stage_b_pct is not None and cagr_s_b is not None:
        cagr_giveup_dev = dev_bench.cagr_b_stage_b_pct - cagr_s_b
    else:
        pass

    if spec.objective_enum == "drawdown":
        dd_constraints_pass = (
            delta_ulcer_dev is not None
            and delta_ulcer_dev > 0.0
            and cagr_giveup_dev is not None
            and cagr_giveup_dev <= MAX_CAGR_GIVEUP_PP + 1e-12
        )
    else:
        dd_constraints_pass = True

    # Break-even friction multiplier gate (>= 2.0x; >= 3.0x under strategy-proto-v1.6).
    eff_be_min = V16_BREAKEVEN_MIN_MULTIPLIER if is_v1_6 else BREAKEVEN_MIN_MULTIPLIER
    if spec.objective_enum == "drawdown":
        be_lin: eng.BreakEvenFrictionResult | None = None
        be_dd: eng.DrawdownBreakEvenGridResult | None = eng.scan_drawdown_breakeven_grid(
            r_a_dev, uc_dev, dev_bench.r_a_bench_b, dev_bench.unit_cost_bench_b
        )
        be_pass = be_dd.lower_bound_multiplier >= eff_be_min - 1e-12
    else:
        be_dd = None
        be_lin = eng.compute_breakeven_friction_multiplier(
            r_a_dev, uc_dev, dev_bench.r_a_bench_b, dev_bench.unit_cost_bench_b
        )
        if be_lin.status == "unbounded_non_positive_net_cost":
            be_pass = True
        elif be_lin.status == "finite" and be_lin.multiplier is not None:
            be_pass = be_lin.multiplier >= eff_be_min - 1e-12
        else:
            be_pass = False

    # Dev Reality Gap strictly over `[dev_start_idx - 1 .. dev_end_idx]`, rebasing Day-1 equity
    # to 1.0 so `compounded` matches `r_a_dev` / `r_b_dev` without unscored Day-1 build-up bleed.
    costs = tr.CostAssumptions(
        commission_bps=spec.execution.commission_bps,
        spread_bps=spec.execution.spread_bps,
        slippage_bps=spec.execution.slippage_bps,
    )
    base_eq_a = dev_backtest.days[dev_start_idx - 1].equity_a
    base_eq_b = dev_backtest.days[dev_start_idx - 1].equity_b
    dev_acct_slice = [
        tr.DailyLegAccounting(
            date=d.date,
            r_stage_a=d.r_stage_a,
            r_stage_b=d.r_stage_b,
            turnover=d.turnover,
            cost_commission=d.cost_commission,
            cost_spread=d.cost_spread,
            cost_slippage=d.cost_slippage,
            cash_accrual=d.cash_accrual,
            equity_a=d.equity_a / base_eq_a,
            equity_b=d.equity_b / base_eq_b,
            close_weights=d.close_weights,
            drifted_rebalance_weights=d.drifted_rebalance_weights,
        )
        for d in dev_backtest.days[dev_start_idx - 1 : dev_end_idx + 1]
    ]
    rg_dev = eng.build_reality_gap_report(dev_acct_slice, costs)
    dev_turn_ann = (
        math.fsum(dev_backtest.days[k].turnover for k in range(dev_start_idx, dev_end_idx + 1))
        * 252.0
        / n_dev
    )

    # Matched nulls, Politis–Romano CI, Strategy DSR.
    do_nulls = (mode != "descriptive") if run_nulls is None else bool(run_nulls)
    if do_nulls:
        nulls_fn = _hooks.run_matched_nulls if _hooks is not None else run_matched_nulls
        null_results, p_family = nulls_fn(
            spec,
            dev_mats,
            start_idx=dev_start_idx,
            end_idx=dev_end_idx,
            r_a_bench_b=dev_bench.r_a_bench_b,
            stat_obs=stat_obs_a,
            perm_seed=perm_seed,
            window_id="dev",
            max_draws=null_max_draws,
        )
    else:
        null_results = ()
        p_family = None
    n_perm_total = sum(r.n_draws for r in null_results)

    boot_fn = _hooks.politis_romano_ci if _hooks is not None else compute_politis_romano_ci
    boot_ci = boot_fn(
        d_b_dev,
        perm_seed=perm_seed,
        window_id="dev",
        n_boot=bootstrap_resamples,
    )
    eff_n_trials_lineage = (
        max(1, int(n_trials_lineage) + max(0, int(factor_screen_trials)))
        if is_v1_4_plus
        else n_trials_lineage
    )
    v16_matched: ExposureMatchedBenchmarkResult | None = None
    if is_v1_6:
        dev_cash_dev = [dev_mats.c_on[dev_start_idx + i] for i in range(n_dev)]
        v16_matched = compute_exposure_matched_benchmark_metrics(
            r_b_dev,
            dev_bench.r_b_bench_a,
            dev_cash_dev,
            e_bar=dev_activity.e_bar,
        )
        dsr_res = compute_strategy_dsr(
            v16_matched.active_hac,
            n_trials_lineage=eff_n_trials_lineage,
            empirical_sr_var=empirical_sr_var,
            same_family_strategy_rows=same_family_strategy_rows,
        )
    else:
        dsr_res = compute_strategy_dsr(
            dev_hac_a,
            n_trials_lineage=eff_n_trials_lineage,
            empirical_sr_var=empirical_sr_var,
            same_family_strategy_rows=same_family_strategy_rows,
        )

    # 3-fold Purged WF, 6-window Crisis Anatomy, LOCO (or v1.4+ crisis_consistency), ±20% Plateau.
    wf_res = evaluate_purged_walk_forward(
        spec,
        dev_bundle,
        dev_backtest,
        dev_mats,
        dev_start_idx=dev_start_idx,
        dev_end_idx=dev_end_idx,
        oos_start_idx=None,
    )
    crisis_rows = evaluate_crisis_anatomy(
        spec,
        dev_bundle,
        dev_backtest,
        dev_mats,
        dev_w_bar=dev_bench.w_bar,
        dev_e_bar=dev_bench.e_bar,
        data_tier=data_tier,
    )
    crisis_consistency_res: StrategyCrisisConsistencyResult | None = None
    if is_v1_4_plus and spec.objective_enum == "drawdown":
        crisis_consistency_res = evaluate_crisis_consistency(
            spec,
            dev_backtest,
            dev_mats,
            dev_start_idx=dev_start_idx,
            dev_end_idx=dev_end_idx,
        )
        loco_res = StrategyLocoResult(
            crises=(),
            covered_crises=crisis_consistency_res.covered_crises,
            passed=crisis_consistency_res.passed,
            reason=crisis_consistency_res.reason,
            crises_with_mdd_reduction=crisis_consistency_res.crises_lower_ulcer,
        )
    else:
        loco_res = evaluate_strategy_loco(
            spec,
            dev_backtest,
            dev_mats,
            dev_start_idx=dev_start_idx,
            dev_end_idx=dev_end_idx,
            crisis_anatomy=crisis_rows,
        )
    do_plateau = (mode != "descriptive") if run_plateau is None else bool(run_plateau)
    if do_plateau:
        plateau_fn = _hooks.evaluate_plateau if _hooks is not None else evaluate_strategy_plateau
        plateau_res = plateau_fn(
            spec,
            dev_bundle,
            dev_end_date=dev_scored_end,
            base_stat=stat_obs_a,
            base_backtest=dev_backtest,
            base_mats=dev_mats,
            prep_cache=dev_prep_cache,
        )
    else:
        plateau_res = StrategyPlateauResult(
            status="not_applicable",
            base_stat=stat_obs_a,
            min_retention_ratio=None,
            variants=(),
            reason="descriptive 模式跳过参数高原",
        )

    # Explicit `dev_pass` conjunction (docs/modules/strategies.md §3.4 item 0 + v1.6 hard gates).
    fail_reasons: list[str] = []
    v16_gate_details: dict[str, Any] | None = None
    if is_v1_6 and v16_activity_details is not None and v16_matched is not None:
        v16_dsr_ok = bool(dsr_res.valid and dsr_res.dsr is not None and dsr_res.dsr >= V16_DSR_MIN)
        for act_code in v16_activity_details["fail_codes"]:
            fail_reasons.append(str(act_code))
        for m_code in v16_matched.fail_codes:
            fail_reasons.append(str(m_code))
        if not be_pass:
            fail_reasons.append("v16_breakeven_below_3x")
        else:
            pass
        if not dsr_res.valid or dsr_res.dsr is None:
            fail_reasons.append("v16_dsr_missing_or_degenerate")
        elif dsr_res.dsr < V16_DSR_MIN - 1e-12:
            fail_reasons.append("v16_dsr_below_095")
        else:
            pass
        if p_family is None or p_family > DEV_P_VALUE_THRESHOLD + 1e-12:
            fail_reasons.append("p_family_above_threshold")
        else:
            pass
        if not wf_res.passed:
            fail_reasons.append("walk_forward_failed")
        else:
            pass
        if not loco_res.passed:
            fail_reasons.append(
                "crisis_consistency_failed" if crisis_consistency_res is not None else "loco_failed"
            )
        else:
            pass
        if plateau_res.status not in {"pass", "not_applicable"}:
            fail_reasons.append("plateau_failed")
        else:
            pass
        if stat_obs_b is None or stat_obs_b <= 0.0:
            fail_reasons.append("stage_b_net_active_non_positive")
        else:
            pass
        if not dd_constraints_pass:
            fail_reasons.append("drawdown_constraints_failed")
        else:
            pass
        v16_be_mult: float | None = (
            be_dd.lower_bound_multiplier
            if be_dd is not None
            else (be_lin.multiplier if be_lin is not None else None)
        )
        v16_be_status = (
            "drawdown_grid"
            if be_dd is not None
            else (be_lin.status if be_lin is not None else "missing")
        )
        v16_gate_details = {
            "protocol_version": eff_protocol_version,
            "thresholds": {
                "single_asset_min_round_trips": V16_MIN_DEV_ROUND_TRIPS,
                "single_asset_min_round_trips_per_year": V16_MIN_DEV_ROUND_TRIPS_PER_YEAR,
                "multi_asset_min_material_rebalances": V16_MIN_DEV_MATERIAL_REBALANCES,
                "multi_asset_min_material_rebalances_per_year": (
                    V16_MIN_DEV_MATERIAL_REBALANCES_PER_YEAR
                ),
                "exposure_min": V16_DEV_EXPOSURE_MIN,
                "matched_active_hac_t_min": V16_MATCHED_ACTIVE_HAC_T_MIN,
                "matched_ex_ir_min": V16_MATCHED_EX_IR_MIN,
                "calmar_floor": V16_CALMAR_FLOOR,
                "calmar_bench_mult": V16_CALMAR_BENCH_MULT,
                "max_mdd_frac": V16_MAX_DEV_MDD_FRAC,
                "upi_bench_mult": V16_UPI_BENCH_MULT,
                "breakeven_min_multiplier": V16_BREAKEVEN_MIN_MULTIPLIER,
                "dsr_min": V16_DSR_MIN,
            },
            "activity": v16_activity_details,
            "exposure_matched": v16_matched.to_dict(),
            "costs": {
                "status": v16_be_status,
                "multiplier": v16_be_mult,
                "required_multiplier": V16_BREAKEVEN_MIN_MULTIPLIER,
                "passed": be_pass,
            },
            "dsr": {
                "dsr": dsr_res.dsr,
                "dsr_min": V16_DSR_MIN,
                "n_trials_lineage": dsr_res.n_trials_lineage,
                "valid": dsr_res.valid,
                "passed": v16_dsr_ok,
                "reason": dsr_res.reason,
            },
            "gate_results": {
                "exposure": bool(v16_activity_details["exposure_pass"]),
                "activity": bool(v16_activity_details["activity_pass"]),
                "matched_active": v16_matched.matched_active_pass,
                "calmar": v16_matched.calmar_pass,
                "mdd": v16_matched.mdd_pass,
                "upi": v16_matched.upi_pass,
                "breakeven_3x": be_pass,
                "dsr_095": v16_dsr_ok,
                "p_family": p_family is not None and p_family <= DEV_P_VALUE_THRESHOLD + 1e-12,
                "walk_forward": wf_res.passed,
                "crisis_or_loco": loco_res.passed,
                "plateau": plateau_res.status in {"pass", "not_applicable"},
                "stage_b_net_active": stat_obs_b is not None and stat_obs_b > 0.0,
                "drawdown_constraints": dd_constraints_pass,
            },
            "fail_codes": list(fail_reasons),
        }
    else:
        if not dev_activity.passed:
            fail_reasons.append(dev_activity.block_code or "dev_activity_failed")
        else:
            pass
        if p_family is None or p_family > DEV_P_VALUE_THRESHOLD + 1e-12:
            fail_reasons.append("p_family_above_threshold")
        else:
            pass
        if not wf_res.passed:
            fail_reasons.append("walk_forward_failed")
        else:
            pass
        if not loco_res.passed:
            fail_reasons.append(
                "crisis_consistency_failed" if crisis_consistency_res is not None else "loco_failed"
            )
        else:
            pass
        if plateau_res.status not in {"pass", "not_applicable"}:
            fail_reasons.append("plateau_failed")
        else:
            pass
        if stat_obs_b is None or stat_obs_b <= 0.0:
            fail_reasons.append("stage_b_net_active_non_positive")
        else:
            pass
        if not be_pass:
            fail_reasons.append("breakeven_below_2x")
        else:
            pass
        if not dd_constraints_pass:
            fail_reasons.append("drawdown_constraints_failed")
        else:
            pass

    dev_passed_bool = len(fail_reasons) == 0

    # Resolve verdict across modes; only unseal full bundle when Dev + FDR + peek guards pass.
    oos_res: StrategyOosResult | None = None
    fdr_pass_out: bool | None = None
    oos_pass_out: bool | None = None
    ev_grade: Literal["dev_significant_oos_consistent"] | None = None
    prom_blocked: str | None = None

    v14_underpowered = (
        (not is_v1_6)
        and is_v1_4_plus
        and mode != "descriptive"
        and dev_min_trl.reason == "track_record_shorter_than_min_trl"
        and dev_min_trl.min_trl_sessions is not None
        and dev_min_trl.min_trl_sessions > float(n_dev)
        and all(r in {"p_family_above_threshold", "walk_forward_failed"} for r in fail_reasons)
    )

    if mode == "descriptive":
        dev_pass_out: bool | None = None
        verdict: verify_core.ValidationVerdict = "descriptive"
    elif v14_underpowered:
        dev_pass_out = None
        verdict = "inconclusive_underpowered"
        prom_blocked = "min_trl_exceeds_dev_sample"
    elif mode == "explore":
        dev_pass_out = dev_passed_bool
        verdict = "pass_dev" if dev_passed_bool else "fail_dev"
    else:
        dev_pass_out = dev_passed_bool
        if not dev_passed_bool:
            verdict = "fail_dev"
        elif data_tier != "tradeable_etf":
            # Static non-promotable guard: block BEFORE touching sealed OOS or consuming a peek.
            verdict = "pass_dev"
            prom_blocked = f"data_tier_{data_tier}_cannot_promote"
        elif survivorship_unverified:
            # Static non-promotable guard: block BEFORE touching sealed OOS or consuming a peek.
            verdict = "pass_dev"
            prom_blocked = "survivorship_unverified_cannot_promote"
        elif fdr_pass is False:
            fdr_pass_out = False
            verdict = "fail_fdr"
            fail_reasons.append("fdr_failed")
        elif fdr_pass is None:
            raise ValueError("promote_check requires explicit fdr_pass (True/False)")
        elif oos_peek_count < 1:
            raise ValueError("promote_check with fdr_pass=True requires oos_peek_count >= 1")
        else:
            fdr_pass_out = True
            if (
                upstream_peek_end_unknown
                or oos_peek_count > verify_core.MAX_OOS_PEEKS_UNCONTAMINATED
            ):
                # Do NOT touch the full bundle when contaminated or Fresh-Tail start is unknown.
                oos_res = evaluate_fresh_tail_oos(
                    spec,
                    dev_bundle,
                    dev_backtest,
                    dev_mats,
                    oos_start=oos_start,
                    dev_sr_stage_a=dev_hac_a.sr_ann,
                    dev_turn_ann=dev_turn_ann,
                    dev_w_bar=dev_bench.w_bar,
                    oos_peek_count=oos_peek_count,
                    upstream_last_peek_oos_end=upstream_last_peek_oos_end,
                    upstream_peek_end_unknown=upstream_peek_end_unknown,
                )
            else:
                full_backtest = bt_fn(spec, bundle)
                full_mats = _build_market_matrices(spec, bundle, full_backtest)
                oos_idx = _resolve_fresh_tail_oos_start_idx(
                    full_mats.dates,
                    oos_start=oos_start,
                    embargo_sessions=emb,
                    upstream_last_peek_oos_end=upstream_last_peek_oos_end,
                )
                full_dev_end_idx = full_mats.dates.index(dev_mats.dates[dev_end_idx])
                if oos_idx is not None and oos_idx > full_dev_end_idx:
                    cb_hold = False
                    for sym in spec.universe.symbols:
                        if all(
                            full_backtest.days[k].decision.target_weights.get(sym, 0.0) > 0.0
                            for k in range(full_dev_end_idx, oos_idx)
                        ):
                            cb_hold = True
                            break
                        else:
                            pass
                    wf_res = replace(wf_res, cross_boundary_holding=cb_hold)
                else:
                    pass
                oos_res = evaluate_fresh_tail_oos(
                    spec,
                    bundle,
                    full_backtest,
                    full_mats,
                    oos_start=oos_start,
                    dev_sr_stage_a=dev_hac_a.sr_ann,
                    dev_turn_ann=dev_turn_ann,
                    dev_w_bar=dev_bench.w_bar,
                    oos_peek_count=oos_peek_count,
                    upstream_last_peek_oos_end=upstream_last_peek_oos_end,
                    upstream_peek_end_unknown=False,
                )

            if oos_res.status == "insufficient_oos":
                oos_pass_out = False
                verdict = "insufficient_oos"
                if oos_res.reason:
                    fail_reasons.append(oos_res.reason)
                else:
                    pass
            elif oos_res.status == "fail":
                oos_pass_out = False
                verdict = "fail_oos"
                if oos_res.reason:
                    fail_reasons.append(oos_res.reason)
                else:
                    pass
            else:
                oos_pass_out = True
                ev_grade = EVIDENCE_GRADE_CONSISTENT
                if not (1 <= oos_peek_count <= verify_core.MAX_OOS_PEEKS_UNCONTAMINATED):
                    raise ValueError(f"invalid_oos_peek_count_for_promotion: {oos_peek_count}")
                else:
                    verdict = "promotable"

    return StrategyValidationReport(
        engine_version=sp.engine_version_for_spec(spec),
        protocol_version=eff_protocol_version,
        spec_hash=spec_hash,
        hypothesis_family=hypothesis_family,
        objective_enum=spec.objective_enum,
        mode=mode,
        data_fingerprint=data_fp,
        perm_seed=perm_seed,
        data_tier=data_tier,
        survivorship_unverified=survivorship_unverified,
        dev_start=dev_mats.dates[dev_start_idx],
        dev_end=dev_mats.dates[dev_end_idx],
        oos_start=oos_start,
        oos_end=oos_res.oos_end if oos_res is not None else None,
        n_sessions_dev=n_dev,
        n_sessions_oos=oos_res.n_sessions if oos_res is not None else 0,
        embargo_sessions=emb,
        dev_activity=dev_activity,
        dev_benchmark=dev_bench,
        dev_hac_stage_a=dev_hac_a,
        dev_hac_stage_b=dev_hac_b,
        stat_obs_stage_a=stat_obs_a,
        stat_obs_stage_b=stat_obs_b,
        delta_ulcer_dev_stage_b_pct=delta_ulcer_dev,
        cagr_giveup_dev_stage_b_pp=cagr_giveup_dev,
        drawdown_constraints_pass=dd_constraints_pass,
        breakeven_linear=be_lin,
        breakeven_drawdown=be_dd,
        breakeven_pass=be_pass,
        null_tests=null_results,
        p_family=p_family,
        n_perm_total=n_perm_total,
        bootstrap_ci=boot_ci,
        dsr=dsr_res,
        walk_forward=wf_res,
        loco=loco_res,
        plateau=plateau_res,
        crisis_anatomy=crisis_rows,
        reality_gap_dev=rg_dev,
        dev_turn_ann=dev_turn_ann,
        dev_pass=dev_pass_out,
        fdr_pass=fdr_pass_out,
        oos_pass=oos_pass_out,
        oos=oos_res,
        verdict=verdict,
        evidence_grade=ev_grade,
        fail_reasons=tuple(fail_reasons),
        promotion_blocked_reason=prom_blocked,
        mdd_strat_dev_stage_b_frac=mdd_s_b,
        cagr_a_stage_b_pct=dev_bench.cagr_a_stage_b_pct,
        ulcer_a_stage_b_pct=dev_bench.ulcer_a_stage_b_pct,
        min_trl_sessions=dev_min_trl.min_trl_sessions,
        min_trl_passed=dev_min_trl.passed,
        min_trl_reason=dev_min_trl.reason,
        regime_collapse_detected=dev_vol_regime.regime_collapse_detected,
        worst_vol_regime_key=dev_vol_regime.worst_vol_regime_key,
        worst_vol_regime_active_cagr_pp=dev_vol_regime.worst_vol_regime_active_cagr_pp,
        dev_vol_regime_summary=dev_vol_regime.to_dict(),
        max_tolerable_dd_pct=resolved_max_dd_frac,
        crisis_consistency=crisis_consistency_res,
        dev_long_history_index_tier=dev_long_history_index,
        dev_gate_details=v16_gate_details,
    )
