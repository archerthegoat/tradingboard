"""Matched permutation nulls (Circular-Shift, Spell-Shuffle, Dip-Buy Relocation).

Strictly pure Python (stdlib + sibling `app.domain.*` only, zero I/O, zero Pydantic,
zero `pandas`/`numpy`, zero `adjclose`, `BARE_IF_LIMIT = 0`).
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence

from app.domain import strategy_spec as sp
from app.domain._sv_benchmarks import (
    _applied_risky_exposures,
    _applied_window_weights,
    _PrecomputedMarketMatrices,
    eval_stage_a_kernel,
)
from app.domain._sv_stats import (
    _curve_drawdown_ulcer_cagr,
    _primary_stat_from_returns,
    derive_sub_seed,
    extract_dip_buy_episodes,
)
from app.domain._sv_types import (
    BESAG_CLIFFORD_STOP_K,
    MIN_CIRCULAR_SHIFT_GAP,
    MIN_DIP_BUY_EPISODES,
    NULL_MAX_DRAWS,
    NullTestResult,
)

# ---------------------------------------------------------------------------
# 5. Three Matched Nulls (N0: Stage A only, fixed Benchmark B, Besag–Clifford)
# ---------------------------------------------------------------------------


def _is_exceedance(stat_null: float | None, stat_obs: float) -> bool:
    if stat_null is None or not math.isfinite(stat_null):
        return True
    else:
        tol = 1e-12 * max(1.0, abs(stat_obs))
        return stat_null >= stat_obs - tol


def run_matched_nulls(
    spec: sp.StrategySpec,
    mats: _PrecomputedMarketMatrices,
    *,
    start_idx: int,
    end_idx: int,
    r_a_bench_b: Sequence[float],
    stat_obs: float | None,
    perm_seed: str,
    window_id: str = "dev",
    max_draws: int = NULL_MAX_DRAWS,
    stop_k: int = BESAG_CLIFFORD_STOP_K,
) -> tuple[tuple[NullTestResult, ...], float | None]:
    """Run applicable matched nulls on `[start_idx .. end_idx]` and return `(results, p_family)`."""
    w_rows, e_rows, w_pre, e_pre, g_id_pre = _applied_window_weights(mats, start_idx, end_idx)
    risky_e_rows = _applied_risky_exposures(mats, start_idx, end_idx)
    t_len = len(w_rows)
    rid_sl = mats.rid[start_idx : end_idx + 1]
    y_sl = mats.y_mat[start_idx : end_idx + 1]
    rcc_sl = mats.r_cc[start_idx : end_idx + 1]
    c_on_sl = mats.c_on[start_idx : end_idx + 1]

    bench_cagr_a: float | None = None
    bench_mr_a: float | None = None
    if spec.objective_enum == "drawdown":
        bench_cagr_a, _, _, bench_mr_a = _curve_drawdown_ulcer_cagr(r_a_bench_b)
    else:
        pass

    def _eval_perm(ws: Sequence[tuple[float, ...]], es: Sequence[float]) -> float | None:
        r_a_null = eval_stage_a_kernel(
            ws,
            es,
            fill_convention=mats.fill_convention,
            cash_yield=mats.cash_yield,
            rid_slice=rid_sl,
            y_slice=y_sl,
            rcc_slice=rcc_sl,
            c_on_slice=c_on_sl,
            w_pre=w_pre,
            e_pre=e_pre,
            g_id_pre=g_id_pre,
        )
        if r_a_null is None:
            return None
        else:
            return _primary_stat_from_returns(
                spec.objective_enum,
                r_a_null,
                r_a_bench_b,
                bench_mr=bench_mr_a,
                bench_cagr_pct=bench_cagr_a,
                bench_precomputed=True,
            )

    results: list[NullTestResult] = []

    # ---- Null 1: Circular Time-Shift (always applicable) ----
    valid_shifts = list(range(MIN_CIRCULAR_SHIFT_GAP, t_len - MIN_CIRCULAR_SHIFT_GAP + 1))
    if stat_obs is None or not math.isfinite(stat_obs):
        results.append(
            NullTestResult(
                null_id="circular_shift",
                applicable=True,
                status="degenerate_observed",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=min(len(valid_shifts), max_draws),
                early_stopped=False,
                sub_seed=None,
                note="valid and conservative (degenerate observed statistic)",
            )
        )
    elif not valid_shifts:
        results.append(
            NullTestResult(
                null_id="circular_shift",
                applicable=True,
                status="insufficient_dev",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=0,
                early_stopped=False,
                sub_seed=None,
                note="valid and conservative (T_W < 504, zero valid circular shifts)",
            )
        )
    else:
        seed_int, sub_hex = derive_sub_seed(perm_seed, "circular_shift", window_id)
        rng = random.Random(seed_int)
        b_max = min(len(valid_shifts), max_draws)
        chosen_shifts = rng.sample(valid_shifts, b_max)
        exc = 0
        draws = 0
        stopped = False
        for shift in chosen_shifts:
            draws += 1
            ws = w_rows[shift:] + w_rows[:shift]
            es = e_rows[shift:] + e_rows[:shift]
            s_null = _eval_perm(ws, es)
            if _is_exceedance(s_null, stat_obs):
                exc += 1
                if exc >= stop_k:
                    stopped = True
                    break
                else:
                    pass
            else:
                pass
        p_val = (exc + 1.0) / (draws + 1.0)
        results.append(
            NullTestResult(
                null_id="circular_shift",
                applicable=True,
                status="evaluated",
                p_value=p_val,
                stat_obs=stat_obs,
                exceedances=exc,
                n_draws=draws,
                b_max=b_max,
                early_stopped=stopped,
                sub_seed=sub_hex,
                note="valid and conservative (Besag-Clifford sequential stopping, |s| >= 252)",
            )
        )

    # ---- Null 2: Spell-Shuffle (iff `spec.exposure_is_discrete_ladder`) ----
    if not spec.exposure_is_discrete_ladder:
        results.append(
            NullTestResult(
                null_id="spell_shuffle",
                applicable=False,
                status="not_applicable",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=0,
                early_stopped=False,
                sub_seed=None,
                note="not_applicable (requires N == 1 and single_asset discrete ladder)",
            )
        )
    elif stat_obs is None or not math.isfinite(stat_obs):
        results.append(
            NullTestResult(
                null_id="spell_shuffle",
                applicable=True,
                status="degenerate_observed",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=max_draws,
                early_stopped=False,
                sub_seed=None,
                note="valid and conservative (degenerate observed statistic)",
            )
        )
    else:
        # Decompose into maximal constant (level_row, length) runs by risky exposure.
        spells: list[tuple[tuple[float, ...], float, int]] = []
        cur_row = w_rows[0]
        cur_exp = e_rows[0]
        cur_risky_exp = risky_e_rows[0]
        cur_len = 1
        for idx in range(1, t_len):
            if abs(risky_e_rows[idx] - cur_risky_exp) <= 1e-12:
                cur_len += 1
            else:
                spells.append((cur_row, cur_exp, cur_len))
                cur_row = w_rows[idx]
                cur_exp = e_rows[idx]
                cur_risky_exp = risky_e_rows[idx]
                cur_len = 1
        spells.append((cur_row, cur_exp, cur_len))

        seed_int, sub_hex = derive_sub_seed(perm_seed, "spell_shuffle", window_id)
        rng = random.Random(seed_int)
        exc = 0
        draws = 0
        stopped = False
        work_spells = list(spells)
        for _ in range(max_draws):
            draws += 1
            rng.shuffle(work_spells)
            ws_list: list[tuple[float, ...]] = []
            es_list: list[float] = []
            for s_row, s_exp, s_len in work_spells:
                ws_list.extend([s_row] * s_len)
                es_list.extend([s_exp] * s_len)
            s_null = _eval_perm(ws_list, es_list)
            if _is_exceedance(s_null, stat_obs):
                exc += 1
                if exc >= stop_k:
                    stopped = True
                    break
                else:
                    pass
            else:
                pass
        p_val = (exc + 1.0) / (draws + 1.0)
        results.append(
            NullTestResult(
                null_id="spell_shuffle",
                applicable=True,
                status="evaluated",
                p_value=p_val,
                stat_obs=stat_obs,
                exceedances=exc,
                n_draws=draws,
                b_max=max_draws,
                early_stopped=stopped,
                sub_seed=sub_hex,
                note="valid and conservative (maximal (level, length) spell Fisher-Yates shuffle)",
            )
        )

    # ---- Null 3: `dip_buy` Deployment Relocation (Stars-and-Bars) ----
    if spec.objective_enum != "dip_buy":
        results.append(
            NullTestResult(
                null_id="deployment_relocation",
                applicable=False,
                status="not_applicable",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=0,
                early_stopped=False,
                sub_seed=None,
                note="not_applicable (objective_enum != 'dip_buy')",
            )
        )
    elif stat_obs is None or not math.isfinite(stat_obs):
        results.append(
            NullTestResult(
                null_id="deployment_relocation",
                applicable=True,
                status="degenerate_observed",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=max_draws,
                early_stopped=False,
                sub_seed=None,
                note="valid and conservative (degenerate observed statistic)",
            )
        )
    else:
        _, ep_spans = extract_dip_buy_episodes(risky_e_rows)
        k_eps = len(ep_spans)
        if k_eps < MIN_DIP_BUY_EPISODES:
            results.append(
                NullTestResult(
                    null_id="deployment_relocation",
                    applicable=True,
                    status="insufficient_dev",
                    p_value=None,
                    stat_obs=stat_obs,
                    exceedances=0,
                    n_draws=0,
                    b_max=max_draws,
                    early_stopped=False,
                    sub_seed=None,
                    note=(
                        f"insufficient_dev (dip_buy episodes K={k_eps} < {MIN_DIP_BUY_EPISODES})"
                    ),
                )
            )
        else:
            ep_w_blocks = [w_rows[s:e] for s, e in ep_spans]
            ep_e_blocks = [e_rows[s:e] for s, e in ep_spans]
            in_ep_mask = [False] * t_len
            for s, e in ep_spans:
                for idx in range(s, e):
                    in_ep_mask[idx] = True
            base_w = [w_rows[idx] for idx in range(t_len) if not in_ep_mask[idx]]
            base_e = [e_rows[idx] for idx in range(t_len) if not in_ep_mask[idx]]
            m_base = len(base_w)
            free_slots = m_base - (k_eps - 1)  # Always >= 0 since episodes are maximal runs.

            seed_int, sub_hex = derive_sub_seed(perm_seed, "deployment_relocation", window_id)
            rng = random.Random(seed_int)
            ep_order = list(range(k_eps))
            exc = 0
            draws = 0
            stopped = False
            universe_size = free_slots + k_eps

            for _ in range(max_draws):
                draws += 1
                rng.shuffle(ep_order)
                bars = sorted(rng.sample(range(universe_size), k_eps))
                ws_list = []
                es_list = []
                b_cursor = 0
                prev_bar = -1
                for j in range(k_eps):
                    g_free = bars[j] - prev_bar - 1
                    gap = g_free if j == 0 else g_free + 1
                    if gap > 0:
                        ws_list.extend(base_w[b_cursor : b_cursor + gap])
                        es_list.extend(base_e[b_cursor : b_cursor + gap])
                        b_cursor += gap
                    else:
                        pass
                    ep_id = ep_order[j]
                    ws_list.extend(ep_w_blocks[ep_id])
                    es_list.extend(ep_e_blocks[ep_id])
                    prev_bar = bars[j]
                tail_gap = (universe_size - 1) - prev_bar
                if tail_gap > 0:
                    ws_list.extend(base_w[b_cursor : b_cursor + tail_gap])
                    es_list.extend(base_e[b_cursor : b_cursor + tail_gap])
                else:
                    pass

                s_null = _eval_perm(ws_list, es_list)
                if _is_exceedance(s_null, stat_obs):
                    exc += 1
                    if exc >= stop_k:
                        stopped = True
                        break
                    else:
                        pass
                else:
                    pass

            p_val = (exc + 1.0) / (draws + 1.0)
            results.append(
                NullTestResult(
                    null_id="deployment_relocation",
                    applicable=True,
                    status="evaluated",
                    p_value=p_val,
                    stat_obs=stat_obs,
                    exceedances=exc,
                    n_draws=draws,
                    b_max=max_draws,
                    early_stopped=stopped,
                    sub_seed=sub_hex,
                    note="valid and conservative (Stars-and-Bars non-overlapping relocation)",
                )
            )

    applicable = [r for r in results if r.applicable]
    if not applicable or any(r.p_value is None for r in applicable):
        p_family: float | None = None
    else:
        p_family = max(float(r.p_value) for r in applicable if r.p_value is not None)
    return tuple(results), p_family
