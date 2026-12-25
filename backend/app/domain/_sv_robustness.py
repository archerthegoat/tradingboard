"""Purged Walk-Forward, LOCO, parameter plateau, and 6-window Crisis Anatomy evaluators.

Strictly pure Python (stdlib + sibling `app.domain.*` only, zero I/O, zero Pydantic,
zero `pandas`/`numpy`, zero `adjclose`, `BARE_IF_LIMIT = 0`).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Literal

from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain._sv_benchmarks import (
    _applied_risky_exposures,
    _applied_window_weights,
    _build_market_matrices,
    _eval_constant_row_stage_a_for_indices,
    _normalize_weights_for_benchmark_a,
    _PrecomputedMarketMatrices,
    _simulate_constant_benchmark_warm_started,
    compute_window_benchmarks,
)
from app.domain._sv_stats import (
    _curve_drawdown_ulcer_cagr,
    _primary_stat_from_returns,
    _segmented_ulcer_cagr,
    _split_contiguous_runs,
    _zigzag_bear_troughs,
    compute_hac_sharpe_segmented,
    compute_schmitt_switches,
)
from app.domain._sv_types import (
    CRISIS_CONSISTENCY_MIN_COVERED,
    CRISIS_CONSISTENCY_MIN_FRAC,
    LOCO_DRAWDOWN_MAX_CAGR_GIVEUP_PP,
    LOCO_DRAWDOWN_MIN_CRISES_REDUCED,
    LOCO_DRAWDOWN_ULCER_RATIO_CAP,
    MAX_CAGR_GIVEUP_PP,
    MIN_HAC_SESSIONS,
    PLATEAU_MEDIAN_RETENTION_MIN,
    PLATEAU_PASS_FRACTION_MIN,
    PLATEAU_SMALL_N_MIN_RETENTION,
    PLATEAU_VARIANT_RETENTION_FLOOR,
    PLATEAU_WORST_RETENTION_FLOOR,
    STRATEGY_CRISIS_ANATOMY_WINDOWS,
    WHIPSAW_MAX_ROUND_TRIP_SESSIONS,
    ZIGZAG_BEAR_THRESHOLD,
    CrisisAnatomyRow,
    CrisisConsistencyWindowResult,
    LocoCrisisResult,
    PlateauVariantResult,
    StrategyCrisisConsistencyResult,
    StrategyLocoResult,
    StrategyPlateauResult,
    StrategyWalkForwardResult,
    WalkForwardFoldResult,
)

# ---------------------------------------------------------------------------
# 6. 3-fold Purged WF, 4-window LOCO, ±20% Parameter Plateau, 6-window Anatomy
# ---------------------------------------------------------------------------


def evaluate_purged_walk_forward(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    *,
    dev_start_idx: int,
    dev_end_idx: int,
    oos_start_idx: int | None,
) -> StrategyWalkForwardResult:
    """3-fold chronological purged sub-period stability split (`>= 2/3` pass; `na` != pass)."""
    t_dev = dev_end_idx - dev_start_idx + 1
    emb = sp.effective_embargo_sessions(spec)
    folds: list[WalkForwardFoldResult] = []
    passed_count = 0

    for fold_idx in range(3):
        raw_s = (fold_idx * t_dev) // 3
        raw_e = ((fold_idx + 1) * t_dev) // 3
        eff_s = raw_s + emb if fold_idx > 0 else raw_s
        n_sess = raw_e - eff_s
        if n_sess < MIN_HAC_SESSIONS:
            g_s = dev_start_idx + eff_s
            g_e = dev_start_idx + raw_e - 1
            s_date = mats.dates[g_s] if 0 <= g_s < len(mats.dates) and n_sess > 0 else None
            e_date = mats.dates[g_e] if 0 <= g_e < len(mats.dates) and n_sess > 0 else None
            folds.append(
                WalkForwardFoldResult(
                    fold_index=fold_idx + 1,
                    start_date=s_date,
                    end_date=e_date,
                    n_sessions=max(0, n_sess),
                    e_bar=None,
                    stat_stage_a=None,
                    delta_ulcer_stage_b_pct=None,
                    status="na",
                )
            )
            continue
        else:
            pass

        g_s = dev_start_idx + eff_s
        g_e = dev_start_idx + raw_e - 1
        bench = compute_window_benchmarks(
            spec,
            bundle,
            mats,
            start_idx=g_s,
            end_idx=g_e,
            include_uniform_tilt=False,
        )
        r_a_strat = [backtest.days[k].r_stage_a for k in range(g_s, g_e + 1)]
        r_b_strat = [backtest.days[k].r_stage_b for k in range(g_s, g_e + 1)]
        stat_a = _primary_stat_from_returns(
            spec.objective_enum,
            r_a_strat,
            bench.r_a_bench_b,
        )
        cagr_s_a, ulcer_s_a, _, _ = _curve_drawdown_ulcer_cagr(r_a_strat)
        cagr_s_b, ulcer_s_b, _, _ = _curve_drawdown_ulcer_cagr(r_b_strat)
        delta_ulcer: float | None = None
        if bench.ulcer_b_stage_b_pct is not None and ulcer_s_b is not None:
            delta_ulcer = bench.ulcer_b_stage_b_pct - ulcer_s_b
        else:
            pass

        fold_note: str | None = None
        if (
            spec.objective_enum == "drawdown"
            and stat_a is None
            and bench.cagr_b_stage_a_pct is not None
            and bench.cagr_b_stage_a_pct <= 0.0
        ):
            # G2: Bear-fold Pareto dominance when Benchmark B CAGR <= 0, aligned with Full Dev
            # `MAX_CAGR_GIVEUP_PP = 1.0 pp` tolerance while strictly requiring lower Ulcer.
            fold_note = "bear_pareto_dominance"
            if (
                cagr_s_a is not None
                and ulcer_s_a is not None
                and bench.ulcer_b_stage_a_pct is not None
                and cagr_s_b is not None
                and ulcer_s_b is not None
                and bench.ulcer_b_stage_b_pct is not None
                and bench.cagr_b_stage_b_pct is not None
                and cagr_s_a >= bench.cagr_b_stage_a_pct - MAX_CAGR_GIVEUP_PP
                and ulcer_s_a < bench.ulcer_b_stage_a_pct
                and cagr_s_b >= bench.cagr_b_stage_b_pct - MAX_CAGR_GIVEUP_PP
                and ulcer_s_b < bench.ulcer_b_stage_b_pct
            ):
                f_status: verify_core.FoldStatus = "pass"
                passed_count += 1
            else:
                f_status = "fail"
        elif stat_a is None:
            f_status = "na"
        elif spec.objective_enum == "drawdown":
            if stat_a > 0.0 and delta_ulcer is not None and delta_ulcer > 0.0:
                f_status = "pass"
                passed_count += 1
            else:
                f_status = "fail"
        else:
            if stat_a > 0.0:
                f_status = "pass"
                passed_count += 1
            else:
                f_status = "fail"

        folds.append(
            WalkForwardFoldResult(
                fold_index=fold_idx + 1,
                start_date=mats.dates[g_s],
                end_date=mats.dates[g_e],
                n_sessions=n_sess,
                e_bar=bench.e_bar,
                stat_stage_a=stat_a,
                delta_ulcer_stage_b_pct=delta_ulcer,
                status=f_status,
                fold_note=fold_note,
            )
        )

    cross_boundary: bool | None = None
    if oos_start_idx is not None and oos_start_idx > dev_end_idx:
        cross_boundary = False
        for sym in spec.universe.symbols:
            if all(
                backtest.days[k].decision.target_weights.get(sym, 0.0) > 0.0
                for k in range(dev_end_idx, oos_start_idx)
            ):
                cross_boundary = True
                break
            else:
                pass
    else:
        pass

    return StrategyWalkForwardResult(
        folds=tuple(folds),
        passed_folds=passed_count,
        embargo_sessions=emb,
        cross_boundary_holding=cross_boundary,
        passed=(passed_count >= 2),
        note="固定声明式参数单遍切片分期稳定性（非参数重拟合样本外）",
    )


def _count_crises_with_mdd_reduction(
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    all_dev_indices: Sequence[int],
    w_all: Sequence[tuple[float, ...]],
    n_syms: int,
    crisis_anatomy: Sequence[CrisisAnatomyRow] | None,
) -> int:
    """Count distinct historical crises where strategy reduced MaxDD (`delta_mdd > 0`, G4)."""
    if crisis_anatomy is not None:
        count = 0
        for row in crisis_anatomy:
            if (
                not row.covered
                or row.less_dd_pp is None
                or row.less_dd_pp <= 0.0
                or (row.less_dd_vs_dev_b_pp is not None and row.less_dd_vs_dev_b_pp <= 0.0)
            ):
                continue
            else:
                count += 1
        return count
    else:
        n_dev = len(w_all)
        if n_dev == 0:
            return 0
        else:
            pass
        w_bar_dev = tuple(
            math.fsum(w_all[p][i] for p in range(n_dev)) / n_dev for i in range(n_syms)
        )
        count = 0
        for _, c_start, c_end in STRATEGY_CRISIS_ANATOMY_WINDOWS:
            c_idx = [g for g in all_dev_indices if c_start <= mats.dates[g] <= c_end]
            if len(c_idx) < 2:
                continue
            else:
                pass
            r_a_s_c = [backtest.days[g].r_stage_a for g in c_idx]
            r_a_b_c = _eval_constant_row_stage_a_for_indices(w_bar_dev, c_idx, mats)
            if r_a_b_c is None:
                continue
            else:
                pass
            _, _, mdd_s, _ = _curve_drawdown_ulcer_cagr(r_a_s_c)
            _, _, mdd_b, _ = _curve_drawdown_ulcer_cagr(r_a_b_c)
            if mdd_b - mdd_s > 0.0:
                count += 1
            else:
                pass
        return count


def evaluate_strategy_loco(
    spec: sp.StrategySpec,
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    *,
    dev_start_idx: int,
    dev_end_idx: int,
    crisis_anatomy: Sequence[CrisisAnatomyRow] | None = None,
) -> StrategyLocoResult:
    """4-window gap-safe Leave-One-Crisis-Out over `verify_core.CRISIS_WINDOWS` (G4).

    - Splits remaining sessions into contiguous segments `[seg_before, seg_after]` so Bartlett
      HAC lag-`k` autocovariances and Ulcer high-water marks NEVER cross excised crisis gaps.
    - For `drawdown`: verifies crisis-insurance non-degradation outside each deleted crisis
      (`cagr_giveup_rem_pp <= 1.50` AND `ulcer_strat_rem <= ulcer_b_rem * 1.05`) PLUS MaxDD
      reduction (`delta_mdd > 0`) in `>= 2` distinct historical crises.
    - For `risk_adjusted` / `dip_buy`: requires strictly positive gap-safe remaining primary stat.
    """
    all_dev_indices = list(range(dev_start_idx, dev_end_idx + 1))
    w_all, _, _, _, _ = _applied_window_weights(mats, dev_start_idx, dev_end_idx)
    n_syms = len(mats.symbols)

    crises: list[LocoCrisisResult] = []
    covered_count = 0
    failed_keys: list[str] = []

    for c_key, c_start, c_end in verify_core.CRISIS_WINDOWS:
        rem_pos: list[int] = []
        rem_global: list[int] = []
        removed = 0
        for pos, g_idx in enumerate(all_dev_indices):
            d_str = mats.dates[g_idx]
            if c_start <= d_str <= c_end:
                removed += 1
            else:
                rem_pos.append(pos)
                rem_global.append(g_idx)

        if removed == 0:
            crises.append(
                LocoCrisisResult(
                    crisis_key=c_key,
                    start_date=c_start,
                    end_date=c_end,
                    covered=False,
                    removed_sessions=0,
                    remaining_sessions=len(all_dev_indices),
                    stat_remaining=None,
                    status="na",
                )
            )
            continue
        else:
            pass

        covered_count += 1
        n_rem = len(rem_global)
        if n_rem < MIN_HAC_SESSIONS:
            failed_keys.append(c_key)
            crises.append(
                LocoCrisisResult(
                    crisis_key=c_key,
                    start_date=c_start,
                    end_date=c_end,
                    covered=True,
                    removed_sessions=removed,
                    remaining_sessions=n_rem,
                    stat_remaining=None,
                    status="fail",
                )
            )
            continue
        else:
            pass

        w_bar_rem = tuple(
            math.fsum(w_all[pos][i] for pos in rem_pos) / n_rem for i in range(n_syms)
        )
        r_a_b_rem = _eval_constant_row_stage_a_for_indices(w_bar_rem, rem_global, mats)
        r_a_s_rem = [backtest.days[g_idx].r_stage_a for g_idx in rem_global]
        seg_spans = _split_contiguous_runs(rem_global)

        cagr_giveup_rem_pp: float | None = None
        ulcer_ratio_rem: float | None = None
        if r_a_b_rem is None:
            s_rem: float | None = None
            c_passed = False
        elif spec.objective_enum == "risk_adjusted":
            d_segs = [
                [r_a_s_rem[p] - r_a_b_rem[p] for p in range(s_p, e_p)] for s_p, e_p in seg_spans
            ]
            s_rem = compute_hac_sharpe_segmented(d_segs)
            c_passed = s_rem is not None and s_rem > 0.0
        elif spec.objective_enum == "dip_buy":
            s_rem = 252.0 * (math.fsum(r_a_s_rem[i] - r_a_b_rem[i] for i in range(n_rem)) / n_rem)
            c_passed = s_rem is not None and s_rem > 0.0
        else:
            s_segs = [r_a_s_rem[s_p:e_p] for s_p, e_p in seg_spans]
            b_segs = [r_a_b_rem[s_p:e_p] for s_p, e_p in seg_spans]
            cagr_s_rem, ulcer_s_rem, mr_s_rem = _segmented_ulcer_cagr(s_segs)
            cagr_b_rem, ulcer_b_rem, mr_b_rem = _segmented_ulcer_cagr(b_segs)
            if (
                cagr_b_rem is not None
                and cagr_b_rem > 0.0
                and mr_s_rem is not None
                and mr_b_rem is not None
            ):
                s_rem = mr_s_rem - mr_b_rem
            else:
                s_rem = None
            if cagr_b_rem is not None and cagr_s_rem is not None:
                cagr_giveup_rem_pp = cagr_b_rem - cagr_s_rem
            else:
                pass
            if ulcer_s_rem is not None and ulcer_b_rem is not None:
                if ulcer_b_rem > 1e-12:
                    ulcer_ratio_rem = ulcer_s_rem / ulcer_b_rem
                elif ulcer_s_rem <= 1e-12:
                    ulcer_ratio_rem = 1.0
                else:
                    ulcer_ratio_rem = None
            else:
                pass
            c_passed = (
                cagr_giveup_rem_pp is not None
                and cagr_giveup_rem_pp <= LOCO_DRAWDOWN_MAX_CAGR_GIVEUP_PP + 1e-12
                and ulcer_s_rem is not None
                and ulcer_b_rem is not None
                and ulcer_s_rem <= ulcer_b_rem * LOCO_DRAWDOWN_ULCER_RATIO_CAP + 1e-12
            )

        if c_passed:
            c_status: verify_core.CrisisStatus = "pass"
        else:
            c_status = "fail"
            failed_keys.append(c_key)

        crises.append(
            LocoCrisisResult(
                crisis_key=c_key,
                start_date=c_start,
                end_date=c_end,
                covered=True,
                removed_sessions=removed,
                remaining_sessions=n_rem,
                stat_remaining=s_rem,
                status=c_status,
                cagr_giveup_rem_pp=cagr_giveup_rem_pp,
                ulcer_ratio_rem=ulcer_ratio_rem,
            )
        )

    crises_mdd_reduced: int | None = None
    if spec.objective_enum == "drawdown":
        crises_mdd_reduced = _count_crises_with_mdd_reduction(
            backtest, mats, all_dev_indices, w_all, n_syms, crisis_anatomy
        )
    else:
        pass

    if covered_count == 0:
        return StrategyLocoResult(
            crises=tuple(crises),
            covered_crises=0,
            passed=False,
            reason="Dev 区间未覆盖任何固定危机窗口，无法验证危机剔除稳健性",
            crises_with_mdd_reduction=crises_mdd_reduced,
        )
    elif failed_keys:
        if spec.objective_enum == "drawdown":
            fail_msg = (
                f"剔除危机窗口（{'、'.join(failed_keys)}）后非危机段退化超限"
                f"（需 CAGR 放弃 <= {LOCO_DRAWDOWN_MAX_CAGR_GIVEUP_PP:.2f}pp 且 "
                f"Ulcer <= {LOCO_DRAWDOWN_ULCER_RATIO_CAP:.2f}x）"
            )
        else:
            fail_msg = f"剔除危机窗口（{'、'.join(failed_keys)}）后主指标非正或退化"
        return StrategyLocoResult(
            crises=tuple(crises),
            covered_crises=covered_count,
            passed=False,
            reason=fail_msg,
            crises_with_mdd_reduction=crises_mdd_reduced,
        )
    elif (
        spec.objective_enum == "drawdown"
        and crises_mdd_reduced is not None
        and crises_mdd_reduced < LOCO_DRAWDOWN_MIN_CRISES_REDUCED
    ):
        return StrategyLocoResult(
            crises=tuple(crises),
            covered_crises=covered_count,
            passed=False,
            reason=(
                f"drawdown 策略仅在 {crises_mdd_reduced} 轮历史危机中降低最大回撤"
                f"（需 >= {LOCO_DRAWDOWN_MIN_CRISES_REDUCED} 轮，防止单次危机巧合）"
            ),
            crises_with_mdd_reduction=crises_mdd_reduced,
        )
    else:
        return StrategyLocoResult(
            crises=tuple(crises),
            covered_crises=covered_count,
            passed=True,
            reason=None,
            crises_with_mdd_reduction=crises_mdd_reduced,
        )


def evaluate_crisis_consistency(
    spec: sp.StrategySpec,
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    *,
    dev_start_idx: int,
    dev_end_idx: int,
) -> StrategyCrisisConsistencyResult:
    """`strategy-proto-v1.4` `drawdown` robustness gate replacing LOCO.

    Requires:
    1. Strictly lower Stage A Ulcer Index than Benchmark B in >= 60% of covered crisis windows.
    2. Calm-window (outside all 6 fixed crisis windows) gap-safe CAGR give-up <=
       `MAX_CAGR_GIVEUP_PP`.
    """
    _ = spec
    all_dev_indices = list(range(dev_start_idx, dev_end_idx + 1))
    w_all, _, _, _, _ = _applied_window_weights(mats, dev_start_idx, dev_end_idx)
    n_syms = len(mats.symbols)
    n_dev = len(w_all)
    if n_dev == 0:
        return StrategyCrisisConsistencyResult(
            windows=(),
            covered_crises=0,
            crises_lower_ulcer=0,
            win_fraction=None,
            calm_sessions=0,
            calm_cagr_giveup_pp=None,
            passed=False,
            reason="Dev 区间无有效交易日",
        )
    else:
        pass

    w_bar_dev = tuple(math.fsum(w_all[p][i] for p in range(n_dev)) / n_dev for i in range(n_syms))
    windows: list[CrisisConsistencyWindowResult] = []
    covered_count = 0
    lower_count = 0

    for c_key, c_start, c_end in STRATEGY_CRISIS_ANATOMY_WINDOWS:
        c_idx = [g for g in all_dev_indices if c_start <= mats.dates[g] <= c_end]
        if len(c_idx) < 2:
            windows.append(
                CrisisConsistencyWindowResult(
                    crisis_key=c_key,
                    start_date=c_start,
                    end_date=c_end,
                    covered=False,
                    n_sessions=len(c_idx),
                    ulcer_strat_pct=None,
                    ulcer_b_pct=None,
                    ulcer_lower=None,
                    status="na",
                )
            )
            continue
        else:
            pass
        covered_count += 1
        r_a_s_c = [backtest.days[g].r_stage_a for g in c_idx]
        r_a_b_c = _eval_constant_row_stage_a_for_indices(w_bar_dev, c_idx, mats)
        _, ulcer_s_c, _, _ = _curve_drawdown_ulcer_cagr(r_a_s_c)
        if r_a_b_c is not None:
            _, ulcer_b_c, _, _ = _curve_drawdown_ulcer_cagr(r_a_b_c)
        else:
            ulcer_b_c = None
        if ulcer_s_c is not None and ulcer_b_c is not None:
            is_lower = ulcer_s_c < ulcer_b_c - 1e-12
            if is_lower:
                lower_count += 1
                w_status: verify_core.CrisisStatus = "pass"
            else:
                w_status = "fail"
        else:
            is_lower = None
            w_status = "fail"
        windows.append(
            CrisisConsistencyWindowResult(
                crisis_key=c_key,
                start_date=c_start,
                end_date=c_end,
                covered=True,
                n_sessions=len(c_idx),
                ulcer_strat_pct=ulcer_s_c,
                ulcer_b_pct=ulcer_b_c,
                ulcer_lower=is_lower,
                status=w_status,
            )
        )

    calm_pos: list[int] = []
    calm_global: list[int] = []
    for pos, g_idx in enumerate(all_dev_indices):
        d_str = mats.dates[g_idx]
        in_crisis = any(
            c_start <= d_str <= c_end for _, c_start, c_end in STRATEGY_CRISIS_ANATOMY_WINDOWS
        )
        if not in_crisis:
            calm_pos.append(pos)
            calm_global.append(g_idx)
        else:
            pass

    calm_sessions = len(calm_global)
    calm_cagr_giveup_pp: float | None = None
    if calm_sessions >= 2:
        w_bar_calm = tuple(
            math.fsum(w_all[pos][i] for pos in calm_pos) / calm_sessions for i in range(n_syms)
        )
        r_a_b_calm = _eval_constant_row_stage_a_for_indices(w_bar_calm, calm_global, mats)
        r_a_s_calm = [backtest.days[g_idx].r_stage_a for g_idx in calm_global]
        seg_spans = _split_contiguous_runs(calm_global)
        s_segs = [r_a_s_calm[s_p:e_p] for s_p, e_p in seg_spans]
        cagr_s_calm, _, _ = _segmented_ulcer_cagr(s_segs)
        if r_a_b_calm is not None:
            b_segs = [r_a_b_calm[s_p:e_p] for s_p, e_p in seg_spans]
            cagr_b_calm, _, _ = _segmented_ulcer_cagr(b_segs)
        else:
            cagr_b_calm = None
        if cagr_b_calm is not None and cagr_s_calm is not None:
            calm_cagr_giveup_pp = cagr_b_calm - cagr_s_calm
        else:
            pass
    else:
        pass

    win_frac: float | None = (
        float(lower_count) / float(covered_count) if covered_count > 0 else None
    )
    reasons: list[str] = []
    if covered_count < CRISIS_CONSISTENCY_MIN_COVERED:
        reasons.append("Dev 区间未覆盖任何固定危机窗口，无法评估危机一致性")
    elif win_frac is None or win_frac < CRISIS_CONSISTENCY_MIN_FRAC - 1e-12:
        pct_txt = f"{(win_frac or 0.0) * 100.0:.1f}%"
        reasons.append(
            f"仅 {lower_count}/{covered_count}（{pct_txt}）个危机窗口 Ulcer 低于 Benchmark B"
            f"（需 >= {CRISIS_CONSISTENCY_MIN_FRAC * 100.0:.0f}%）"
        )
    else:
        pass

    if calm_sessions < 2 or calm_cagr_giveup_pp is None:
        reasons.append("非危机窗口交易日不足，无法评估常态收益放弃")
    elif calm_cagr_giveup_pp > MAX_CAGR_GIVEUP_PP + 1e-12:
        reasons.append(
            f"非危机窗口 CAGR 放弃 {calm_cagr_giveup_pp:.2f}pp > {MAX_CAGR_GIVEUP_PP:.2f}pp"
        )
    else:
        pass

    return StrategyCrisisConsistencyResult(
        windows=tuple(windows),
        covered_crises=covered_count,
        crises_lower_ulcer=lower_count,
        win_fraction=win_frac,
        calm_sessions=calm_sessions,
        calm_cagr_giveup_pp=calm_cagr_giveup_pp,
        passed=(len(reasons) == 0),
        reason="；".join(reasons) if reasons else None,
    )


def _update_signal_node_by_tokens(
    node: sp.SignalNode,
    tokens: Sequence[str],
    new_value: int | float,
) -> sp.SignalNode:
    if len(tokens) == 1:
        field_name = tokens[0]
        if not isinstance(node, sp.PrimitiveNode):
            raise ValueError(f"expected PrimitiveNode for leaf field {field_name!r}")
        elif field_name == "threshold":
            rounded = round(float(new_value), sp.MAX_SERIES_THRESHOLD_DECIMALS)
            if rounded == 0.0:
                rounded = 0.0
            else:
                pass
            return replace(node, threshold=rounded)
        else:
            return replace(node, **{field_name: new_value})
    else:
        head = tokens[0]
        if not (head.startswith("children[") and head.endswith("]")):
            raise ValueError(f"unexpected signal path segment: {head!r}")
        else:
            pass
        if not isinstance(node, sp.CombineNode):
            raise ValueError(f"expected CombineNode for segment {head!r}")
        else:
            pass
        idx = int(head[len("children[") : -1])
        updated_child = _update_signal_node_by_tokens(node.children[idx], tokens[1:], new_value)
        new_children = tuple(
            updated_child if i == idx else ch for i, ch in enumerate(node.children)
        )
        return replace(node, children=new_children)


def apply_perturbed_param(
    spec: sp.StrategySpec,
    param_path: str,
    new_value: int | float,
) -> sp.StrategySpec:
    """Return a copy of `spec` with one `sp.perturbable_params` numeric leaf updated."""
    parts = param_path.split(".")
    section = parts[0]
    if section == "regime":
        sub = parts[1]
        if sub == "signal":
            if spec.regime.signal is None:
                raise ValueError("regime.signal is None")
            else:
                new_sig = _update_signal_node_by_tokens(spec.regime.signal, parts[2:], new_value)
                return replace(spec, regime=replace(spec.regime, signal=new_sig))
        elif sub.startswith("votes[") and sub.endswith("]"):
            v_idx = int(sub[len("votes[") : -1])
            new_vote = _update_signal_node_by_tokens(spec.regime.votes[v_idx], parts[2:], new_value)
            new_votes = tuple(
                new_vote if i == v_idx else v for i, v in enumerate(spec.regime.votes)
            )
            return replace(spec, regime=replace(spec.regime, votes=new_votes))
        else:
            raise ValueError(f"unsupported regime path: {param_path!r}")
    elif section == "selection":
        if parts[1] == "filter_signal":
            if spec.selection.filter_signal is None:
                raise ValueError("selection.filter_signal is None")
            else:
                new_flt = _update_signal_node_by_tokens(
                    spec.selection.filter_signal, parts[2:], new_value
                )
                return replace(spec, selection=replace(spec.selection, filter_signal=new_flt))
        else:
            return replace(spec, selection=replace(spec.selection, **{parts[1]: new_value}))
    elif section == "sizing":
        return replace(spec, sizing=replace(spec.sizing, **{parts[1]: new_value}))
    elif section == "stops":
        return replace(spec, stops=replace(spec.stops, **{parts[1]: new_value}))
    elif section == "execution":
        return replace(spec, execution=replace(spec.execution, **{parts[1]: new_value}))
    else:
        raise ValueError(f"unsupported perturbable path: {param_path!r}")


def _score_stage_a_from_common_start(
    spec: sp.StrategySpec,
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    common_start_date: str,
) -> float | None:
    """Compute Stage A primary stat strictly over `[common_start_date .. end]` (G3)."""
    n_days = len(mats.dates)
    if n_days < 3:
        return None
    else:
        pass
    start_idx: int | None = None
    for idx in range(2, n_days):
        if mats.dates[idx] >= common_start_date:
            start_idx = idx
            break
        else:
            pass
    if start_idx is None:
        return None
    else:
        pass
    end_idx = n_days - 1
    w_rows, _, _, _, _ = _applied_window_weights(mats, start_idx, end_idx)
    n_p = len(w_rows)
    w_bar = tuple(math.fsum(row[i] for row in w_rows) / n_p for i in range(len(mats.symbols)))
    idx_range = list(range(start_idx, end_idx + 1))
    r_a_b = _eval_constant_row_stage_a_for_indices(w_bar, idx_range, mats)
    if r_a_b is None:
        return None
    else:
        r_a_s = [backtest.days[k].r_stage_a for k in idx_range]
        return _primary_stat_from_returns(spec.objective_enum, r_a_s, r_a_b)


def evaluate_plateau_distribution(
    ratios: Sequence[float | None],
) -> tuple[bool, float | None, float | None, float | None, str | None]:
    """Evaluate G3 distribution-level plateau robustness over variant retention ratios.

    Criteria:
    - Zero degenerate (`None` / non-finite) variants
    - `median_retention >= 0.60`
    - `pass_fraction_40 >= 0.75`
    - `worst_retention >= -0.10` (tightened to `>= 0.50` when `len(ratios) <= 2` so 1-param
      strategies cannot slip through trivially)
    """
    m = len(ratios)
    if m == 0:
        return False, None, None, None, "无有效扰动变体"
    else:
        pass
    finite = sorted(r for r in ratios if r is not None and math.isfinite(r))
    any_degenerate = len(finite) < m
    pass_frac_40 = sum(1 for r in finite if r >= PLATEAU_VARIANT_RETENTION_FLOOR - 1e-12) / m
    if finite:
        mid = len(finite) // 2
        median_ret: float | None = (
            finite[mid] if len(finite) % 2 == 1 else 0.5 * (finite[mid - 1] + finite[mid])
        )
        worst_ret: float | None = finite[0]
    else:
        median_ret = None
        worst_ret = None

    if any_degenerate or median_ret is None or worst_ret is None:
        return (
            False,
            median_ret,
            pass_frac_40,
            worst_ret,
            "存在退化或无法计算的 ±20% 参数扰动变体",
        )
    else:
        pass

    worst_floor = PLATEAU_SMALL_N_MIN_RETENTION if m <= 2 else PLATEAU_WORST_RETENTION_FLOOR
    med_ok = median_ret >= PLATEAU_MEDIAN_RETENTION_MIN - 1e-12
    frac_ok = pass_frac_40 >= PLATEAU_PASS_FRACTION_MIN - 1e-12
    worst_ok = worst_ret >= worst_floor - 1e-12
    passed = med_ok and frac_ok and worst_ok
    if passed:
        return True, median_ret, pass_frac_40, worst_ret, None
    else:
        reasons: list[str] = []
        if not med_ok:
            reasons.append(f"中位保留率 {median_ret:.2f} < {PLATEAU_MEDIAN_RETENTION_MIN:.2f}")
        else:
            pass
        if not frac_ok:
            reasons.append(f"40% 保留通过比例 {pass_frac_40:.2f} < {PLATEAU_PASS_FRACTION_MIN:.2f}")
        else:
            pass
        if not worst_ok:
            reasons.append(f"最差变体保留率 {worst_ret:.2f} < {worst_floor:.2f}")
        else:
            pass
        return False, median_ret, pass_frac_40, worst_ret, "；".join(reasons)


def evaluate_strategy_plateau(
    spec: sp.StrategySpec,
    dev_bundle: eng.MarketDataBundle,
    *,
    dev_end_date: str,
    base_stat: float | None,
    base_backtest: eng.StrategyBacktestResult | None = None,
    base_mats: _PrecomputedMarketMatrices | None = None,
    prep_cache: eng.BundlePrepCache | None = None,
) -> StrategyPlateauResult:
    """Common-window distribution-level `±20%` numeric parameter plateau check (G3)."""
    params = sp.perturbable_params(spec)
    if not params:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="无数值可扰动参数",
        )
    else:
        pass
    if base_stat is None or not math.isfinite(base_stat) or base_stat <= 0.0:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="基准主指标非正或退化，跳过参数高原检验",
        )
    else:
        pass

    local_cache = (
        prep_cache
        if (prep_cache is not None and prep_cache.bundle is dev_bundle)
        else eng.BundlePrepCache(dev_bundle)
    )
    # Reuse `dev_bundle` directly ONLY when every series in `dev_bundle` is already <= dev_end_date.
    already_bounded = (
        all(
            not bars or bars[-1].date <= dev_end_date for bars in dev_bundle.bars_by_symbol.values()
        )
        and all(
            all(d <= dev_end_date for d in dmap) for dmap in dev_bundle.dividends_by_symbol.values()
        )
        and all(
            cov is None or cov.synced_to <= dev_end_date
            for cov in dev_bundle.coverage_by_symbol.values()
        )
        and all(d <= dev_end_date for d, _ in dev_bundle.us3m_fixings)
        and all(
            all(d <= dev_end_date for d in tmap) for tmap in dev_bundle.event_timelines.values()
        )
        and all(
            all(obs_d <= dev_end_date for obs_d, _ in pts)
            for pts in dev_bundle.macro_series.values()
        )
    )
    eff_as_of: str | None = None if already_bounded else dev_end_date
    eff_base_bt = (
        base_backtest
        if base_backtest is not None
        else eng.run_strategy_backtest(spec, dev_bundle, as_of=eff_as_of, prep_cache=local_cache)
    )
    eff_base_mats = (
        base_mats
        if base_mats is not None
        else _build_market_matrices(spec, dev_bundle, eff_base_bt)
    )
    shared_fixings = (eff_base_mats.us3m_fix_dates, eff_base_mats.us3m_fix_rates)
    if len(eff_base_mats.dates) < 3:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="基准公共窗口交易日不足",
        )
    else:
        pass

    # Phase 1: run all unique ±20% variants to determine exact common scored start `t0_common`.
    pending: list[
        tuple[
            sp.PerturbableParam,
            Literal["minus_20", "plus_20"],
            int | float,
            sp.StrategySpec | None,
            eng.StrategyBacktestResult | None,
            _PrecomputedMarketMatrices | None,
        ]
    ] = []
    seen_hashes: set[str] = {spec.spec_hash()}
    common_start_date = eff_base_mats.dates[2]

    for param in params:
        candidates: tuple[tuple[Literal["minus_20", "plus_20"], int | float], ...] = (
            ("minus_20", param.minus_20_value),
            ("plus_20", param.plus_20_value),
        )
        for direction, new_val in candidates:
            if new_val == param.base_value:
                continue
            else:
                pass
            try:
                raw_pert = apply_perturbed_param(spec, param.path, new_val)
                pert_payload = {
                    **sp.semantic_spec_dict(raw_pert),
                    "name": spec.name,
                    "description": spec.description,
                    "category": spec.category,
                }
                pert_spec = sp.parse_strategy_spec(pert_payload)
                pert_hash = pert_spec.spec_hash()
                if pert_hash in seen_hashes:
                    continue
                else:
                    seen_hashes.add(pert_hash)
                pert_bt = eng.run_strategy_backtest(
                    pert_spec, dev_bundle, as_of=eff_as_of, prep_cache=local_cache
                )
                pert_mats = _build_market_matrices(
                    pert_spec,
                    dev_bundle,
                    pert_bt,
                    shared_bars_map=eff_base_mats.bars_map,
                    shared_fixings=shared_fixings,
                )
                if len(pert_mats.dates) >= 3 and pert_mats.dates[2] > common_start_date:
                    common_start_date = pert_mats.dates[2]
                else:
                    pass
                pending.append((param, direction, new_val, pert_spec, pert_bt, pert_mats))
            except (ValueError, sp.StrategySpecError):
                pending.append((param, direction, new_val, None, None, None))

    if not pending:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="所有 ±20% 扰动在边界截断后与原参数重合",
            common_start_date=common_start_date,
        )
    else:
        pass

    # Phase 2: score base AND every variant over the exact same `[common_start_date .. dev_end]`.
    base_stat_common = _score_stage_a_from_common_start(
        spec, eff_base_bt, eff_base_mats, common_start_date
    )
    if base_stat_common is None or not math.isfinite(base_stat_common) or base_stat_common <= 0.0:
        fail_variants = tuple(
            PlateauVariantResult(
                param_path=param.path,
                direction=direction,
                base_value=param.base_value,
                perturbed_value=new_val,
                stat_stage_a=None,
                retention_ratio=None,
                passed=False,
            )
            for param, direction, new_val, _, _, _ in pending
        )
        return StrategyPlateauResult(
            status="fail",
            base_stat=base_stat_common,
            min_retention_ratio=None,
            variants=fail_variants,
            reason="公共计分窗口基准主指标非正或退化",
            median_retention=None,
            pass_fraction_40=0.0,
            worst_retention=None,
            common_start_date=common_start_date,
        )
    else:
        pass

    per_var_floor = (
        PLATEAU_SMALL_N_MIN_RETENTION if len(pending) <= 2 else PLATEAU_VARIANT_RETENTION_FLOOR
    )
    variants: list[PlateauVariantResult] = []
    ratios: list[float | None] = []
    for param, direction, new_val, pert_spec, pert_bt, pert_mats in pending:
        if pert_spec is None or pert_bt is None or pert_mats is None:
            s_var: float | None = None
        else:
            s_var = _score_stage_a_from_common_start(
                pert_spec, pert_bt, pert_mats, common_start_date
            )
        if s_var is None or not math.isfinite(s_var):
            ratio: float | None = None
            v_pass = False
        else:
            ratio = s_var / base_stat_common
            v_pass = ratio >= per_var_floor - 1e-12
        ratios.append(ratio)
        variants.append(
            PlateauVariantResult(
                param_path=param.path,
                direction=direction,
                base_value=param.base_value,
                perturbed_value=new_val,
                stat_stage_a=s_var,
                retention_ratio=ratio,
                passed=v_pass,
            )
        )

    dist_pass, median_ret, pass_frac_40, worst_ret, fail_reason = evaluate_plateau_distribution(
        ratios
    )
    return StrategyPlateauResult(
        status="pass" if dist_pass else "fail",
        base_stat=base_stat_common,
        min_retention_ratio=worst_ret,
        variants=tuple(variants),
        reason=fail_reason,
        median_retention=median_ret,
        pass_fraction_40=pass_frac_40,
        worst_retention=worst_ret,
        common_start_date=common_start_date,
    )


def evaluate_crisis_anatomy(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    *,
    dev_w_bar: Mapping[str, float],
    dev_e_bar: float,
    data_tier: tr.DataTier,
) -> tuple[CrisisAnatomyRow, ...]:
    """Build Stage B 6-window Crisis Anatomy table with ZigZag 10% `n_bear_episodes`."""
    days = backtest.days
    m_len = len(days)
    synthetic_flag = data_tier == "synthetic_tr"

    # Compute full-timeline Benchmark A & Dev-w_bar Benchmark B Stage B returns (from index 2..M-1).
    zigzag_troughs_global: set[int] = set()
    r_b_dev_b_full: tuple[float, ...] | None = None
    if m_len >= 4:
        w_a_full = _normalize_weights_for_benchmark_a(spec.universe.symbols, dev_w_bar)
        _, r_b_a_full, _ = _simulate_constant_benchmark_warm_started(
            spec,
            bundle,
            mats,
            start_idx=2,
            end_idx=m_len - 1,
            weights=w_a_full,
            bench_symbols=spec.universe.symbols,
        )
        _, r_b_dev_b_full, _ = _simulate_constant_benchmark_warm_started(
            spec,
            bundle,
            mats,
            start_idx=2,
            end_idx=m_len - 1,
            weights=dev_w_bar,
            bench_symbols=mats.symbols,
        )
        eq_a = [1.0]
        cur = 1.0
        for r in r_b_a_full:
            cur *= 1.0 + r
            eq_a.append(cur)
        for tr_pos in _zigzag_bear_troughs(eq_a, ZIGZAG_BEAR_THRESHOLD):
            if tr_pos >= 1:
                zigzag_troughs_global.add(2 + tr_pos - 1)
            else:
                pass
    else:
        pass

    rows: list[CrisisAnatomyRow] = []
    for c_key, c_start, c_end in STRATEGY_CRISIS_ANATOMY_WINDOWS:
        win_indices = [k for k in range(2, m_len) if c_start <= mats.dates[k] <= c_end]
        if len(win_indices) < 2:
            rows.append(
                CrisisAnatomyRow(
                    crisis_key=c_key,
                    start_date=c_start,
                    end_date=c_end,
                    covered=False,
                    n_sessions=len(win_indices),
                    mdd_a_pct=None,
                    mdd_b_pct=None,
                    mdd_strat_pct=None,
                    less_dd_pp=None,
                    triggered=None,
                    lead_lag_sessions=None,
                    recovery_sessions=None,
                    recovery_censored=False,
                    false_signal_count=0,
                    whipsaw_drag_pp=None,
                    n_bear_episodes=0,
                    synthetic_tr=synthetic_flag,
                )
            )
            continue
        else:
            pass

        w_s = win_indices[0]
        w_e = win_indices[-1]
        bench = compute_window_benchmarks(
            spec,
            bundle,
            mats,
            start_idx=w_s,
            end_idx=w_e,
            fallback_bench_a_weights=dev_w_bar,
            include_uniform_tilt=False,
        )
        r_b_strat = [days[k].r_stage_b for k in range(w_s, w_e + 1)]
        _, _, mdd_s_frac, _ = _curve_drawdown_ulcer_cagr(r_b_strat)
        mdd_a_pct = bench.mdd_a_stage_b_frac * 100.0
        mdd_b_pct = bench.mdd_b_stage_b_frac * 100.0
        mdd_s_pct = mdd_s_frac * 100.0
        less_dd_pp = mdd_a_pct - mdd_s_pct
        if r_b_dev_b_full is not None:
            _, _, mdd_dev_b_frac, _ = _curve_drawdown_ulcer_cagr(r_b_dev_b_full[w_s - 2 : w_e - 1])
            less_dd_vs_dev_b_pp: float | None = mdd_dev_b_frac * 100.0 - mdd_s_pct
        else:
            less_dd_vs_dev_b_pp = None

        # Benchmark A peak & trough indices inside `[w_s .. w_e]` realizing `mdd_a_pct`.
        eq_a_w = 1.0
        peak_a_val = 1.0
        peak_a_rel = 0
        best_dd_a = -1.0
        a_peak_rel = 0
        a_trough_rel = 0
        for rel, r in enumerate(bench.r_b_bench_a):
            eq_a_w *= 1.0 + r
            if eq_a_w > peak_a_val:
                peak_a_val = eq_a_w
                peak_a_rel = rel
            else:
                pass
            dd = 1.0 - eq_a_w / peak_a_val
            if dd > best_dd_a:
                best_dd_a = dd
                a_peak_rel = peak_a_rel
                a_trough_rel = rel
            else:
                pass

        # Strategy peak & trough inside `[w_s .. w_e]` + recovery sessions on Stage B equity.
        strat_peak_eq = days[w_s - 1].equity_b
        best_dd_s = 0.0
        s_peak_target = strat_peak_eq
        s_trough_global = w_s
        for k in range(w_s, w_e + 1):
            eq_k = days[k].equity_b
            if eq_k > strat_peak_eq:
                strat_peak_eq = eq_k
            else:
                pass
            dd_k = 1.0 - eq_k / strat_peak_eq if strat_peak_eq > 0.0 else 0.0
            if dd_k > best_dd_s:
                best_dd_s = dd_k
                s_peak_target = strat_peak_eq
                s_trough_global = k
            else:
                pass

        if best_dd_s <= 1e-12:
            recovery_sessions: int | None = 0
            recovery_censored = False
        else:
            rec_found: int | None = None
            for k in range(s_trough_global + 1, m_len):
                if days[k].equity_b >= s_peak_target - 1e-12:
                    rec_found = k - s_trough_global
                    break
                else:
                    pass
            recovery_sessions = rec_found
            recovery_censored = rec_found is None

        # Schmitt states (using Dev `e_bar` on risky exposure) for trigger, lead/lag & whipsaw.
        e_win = _applied_risky_exposures(mats, w_s, w_e)
        _, _, sw_rel, states_win = compute_schmitt_switches(e_win, center=dev_e_bar)
        first_l_rel: int | None = None
        for rel in range(0, a_trough_rel + 1):
            if states_win[rel] == "L":
                first_l_rel = rel
                break
            else:
                pass
        triggered = first_l_rel is not None
        lead_lag = (first_l_rel - a_peak_rel) if first_l_rel is not None else None

        # Short defensive round-trips (`H -> L -> H` <= 21 sessions) & whipsaw drag (100 * sum d^B).
        d_b_win = [r_b_strat[i] - bench.r_b_bench_b[i] for i in range(len(r_b_strat))]
        false_cnt = 0
        whipsaw_sum = 0.0
        sw_pos = 0
        while sw_pos < len(sw_rel):
            s0 = sw_rel[sw_pos]
            if states_win[s0] == "L" and sw_pos + 1 < len(sw_rel):
                s1 = sw_rel[sw_pos + 1]
                if s1 - s0 <= WHIPSAW_MAX_ROUND_TRIP_SESSIONS:
                    false_cnt += 1
                    whipsaw_sum += math.fsum(d_b_win[s0 : s1 + 1])
                else:
                    pass
                sw_pos += 2
            else:
                sw_pos += 1
        whipsaw_drag_pp = whipsaw_sum * 100.0

        n_bear = sum(1 for g_t in zigzag_troughs_global if w_s <= g_t <= w_e)

        rows.append(
            CrisisAnatomyRow(
                crisis_key=c_key,
                start_date=c_start,
                end_date=c_end,
                covered=True,
                n_sessions=len(win_indices),
                mdd_a_pct=mdd_a_pct,
                mdd_b_pct=mdd_b_pct,
                mdd_strat_pct=mdd_s_pct,
                less_dd_pp=less_dd_pp,
                triggered=triggered,
                lead_lag_sessions=lead_lag,
                recovery_sessions=recovery_sessions,
                recovery_censored=recovery_censored,
                false_signal_count=false_cnt,
                whipsaw_drag_pp=whipsaw_drag_pp,
                n_bear_episodes=n_bear,
                synthetic_tr=synthetic_flag,
                less_dd_vs_dev_b_pp=less_dd_vs_dev_b_pp,
            )
        )

    return tuple(rows)
