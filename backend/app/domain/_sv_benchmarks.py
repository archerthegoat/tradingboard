"""Precomputed market matrices, exact `math.sumprod` Stage A kernel, and Benchmark B / A.

Strictly pure Python (stdlib + sibling `app.domain.*` only, zero I/O, zero Pydantic,
zero `pandas`/`numpy`, zero `adjclose`, `BARE_IF_LIMIT = 0`).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import total_return as tr
from app.domain._sv_stats import _curve_drawdown_ulcer_cagr, compute_hac_sharpe
from app.domain._sv_types import (
    V16_CALMAR_BENCH_MULT,
    V16_CALMAR_FLOOR,
    V16_MATCHED_ACTIVE_HAC_T_MIN,
    V16_MATCHED_EX_IR_MIN,
    V16_MAX_DEV_MDD_FRAC,
    V16_UPI_BENCH_MULT,
    ExposureMatchedBenchmarkResult,
    HacSharpeResult,
    WindowBenchmarkMetrics,
)

# ---------------------------------------------------------------------------
# 4. Exact `math.sumprod` Stage A kernel + Warm-Started Benchmark B / A
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _PrecomputedMarketMatrices:
    """Row-major length-M market return tuples aligned to `backtest.days` indices `0 .. T-1`."""

    symbols: tuple[str, ...]
    risky_symbols: tuple[str, ...]
    fill_convention: tr.FillConvention
    cash_yield: tr.CashYieldMode
    dates: tuple[str, ...]
    bars_map: Mapping[str, Mapping[str, tr.Bar]]
    divs_effective: Mapping[str, Mapping[str, float]]
    rid: tuple[tuple[float, ...], ...]  # index k -> r_id on days[k]
    y_mat: tuple[tuple[float, ...], ...]  # index k >= 1 -> (1 + r_id(k-1)) * r_on(k)
    r_cc: tuple[tuple[float, ...], ...]  # index k >= 1 -> (C_k + D_k)/C_{k-1} - 1
    c_on: tuple[float, ...]  # index k -> cash_accrual on days[k]
    target_rows: tuple[tuple[float, ...], ...]  # index k -> acct target weights at days[k]
    target_exps: tuple[float, ...]  # index k -> sum(target_rows[k]) (1.0 with defensive_asset)
    risky_exps: tuple[float, ...]  # index k -> decision.sleeve_exposure (risky sleeve only)
    us3m_fix_dates: tuple[str, ...] = ()
    us3m_fix_rates: tuple[float, ...] = ()
    us3m_accruals: Mapping[tuple[str, str], float] = field(default_factory=dict)


def _build_market_matrices(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    backtest: eng.StrategyBacktestResult,
    *,
    shared_bars_map: Mapping[str, Mapping[str, tr.Bar]] | None = None,
    shared_fixings: tuple[tuple[str, ...], tuple[float, ...]] | None = None,
) -> _PrecomputedMarketMatrices:
    """Precompute exact row-major market tuples for fast `math.sumprod` Stage A replay."""
    risky_symbols = spec.universe.symbols
    def_sym = spec.execution.defensive_asset
    symbols = (*risky_symbols, def_sym) if def_sym is not None else risky_symbols
    days = backtest.days
    dates = tuple(d.date for d in days)

    bars_map: dict[str, Mapping[str, tr.Bar]] = {}
    for sym in symbols:
        if shared_bars_map is not None and sym in shared_bars_map:
            bars_map[sym] = shared_bars_map[sym]
        else:
            bars_map[sym] = {b.date: b for b in bundle.bars_by_symbol.get(sym, ())}

    divs_effective: dict[str, Mapping[str, float]] = {}
    for sym in symbols:
        if spec.return_basis == "total_return":
            divs_effective[sym] = bundle.dividends_by_symbol.get(sym, {})
        else:
            divs_effective[sym] = {}

    zero_row = tuple(0.0 for _ in symbols)
    rid_list: list[tuple[float, ...]] = []
    y_list: list[tuple[float, ...]] = [zero_row]
    rcc_list: list[tuple[float, ...]] = [zero_row]

    for k, d_str in enumerate(dates):
        if spec.execution.fill_convention == "next_open":
            r_id_k = tuple(
                bars_map[sym][d_str].close / bars_map[sym][d_str].open - 1.0 for sym in symbols
            )
        else:
            r_id_k = zero_row
        rid_list.append(r_id_k)

        if k >= 1:
            prev_d = dates[k - 1]
            if spec.execution.fill_convention == "next_open":
                prev_rid = rid_list[k - 1]
                y_row = tuple(
                    (1.0 + prev_rid[i])
                    * (
                        (bars_map[sym][d_str].open + float(divs_effective[sym].get(d_str, 0.0)))
                        / bars_map[sym][prev_d].close
                        - 1.0
                    )
                    for i, sym in enumerate(symbols)
                )
                y_list.append(y_row)
                rcc_list.append(zero_row)
            else:
                rcc_row = tuple(
                    (bars_map[sym][d_str].close + float(divs_effective[sym].get(d_str, 0.0)))
                    / bars_map[sym][prev_d].close
                    - 1.0
                    for sym in symbols
                )
                y_list.append(zero_row)
                rcc_list.append(rcc_row)
        else:
            pass

    c_on = tuple(d.cash_accrual if spec.execution.cash_yield == "US3M" else 0.0 for d in days)
    t_rows_list: list[tuple[float, ...]] = []
    for d in days:
        risky_row = tuple(float(d.decision.target_weights.get(sym, 0.0)) for sym in risky_symbols)
        if def_sym is not None:
            if d.decision.defensive_allocation is not None:
                w_def = float(d.decision.defensive_allocation.weight)
            else:
                w_def = max(0.0, 1.0 - math.fsum(risky_row))
            t_rows_list.append((*risky_row, w_def))
        else:
            t_rows_list.append(risky_row)
    target_rows = tuple(t_rows_list)
    target_exps = tuple(math.fsum(row) for row in target_rows)
    risky_exps = tuple(float(d.decision.sleeve_exposure) for d in days)

    if shared_fixings is not None:
        fix_dates, fix_rates = shared_fixings
    elif spec.execution.cash_yield == "US3M" and bundle.us3m_fixings:
        fd_list, fr_list = tr._prepare_fixings(bundle.us3m_fixings)
        fix_dates = tuple(fd_list)
        fix_rates = tuple(fr_list)
    else:
        fix_dates = ()
        fix_rates = ()

    us3m_accruals_map: dict[tuple[str, str], float] = {}
    if spec.execution.cash_yield == "US3M":
        for k in range(1, len(dates)):
            us3m_accruals_map[(dates[k - 1], dates[k])] = c_on[k]
    else:
        pass

    return _PrecomputedMarketMatrices(
        symbols=symbols,
        risky_symbols=risky_symbols,
        fill_convention=spec.execution.fill_convention,
        cash_yield=spec.execution.cash_yield,
        dates=dates,
        bars_map=bars_map,
        divs_effective=divs_effective,
        rid=tuple(rid_list),
        y_mat=tuple(y_list),
        r_cc=tuple(rcc_list),
        c_on=c_on,
        target_rows=target_rows,
        target_exps=target_exps,
        risky_exps=risky_exps,
        us3m_fix_dates=fix_dates,
        us3m_fix_rates=fix_rates,
        us3m_accruals=us3m_accruals_map,
    )


def _applied_risky_exposures(
    mats: _PrecomputedMarketMatrices,
    start_idx: int,
    end_idx: int,
) -> list[float]:
    """Extract applied risky sleeve exposure path for scored slice `[start_idx .. end_idx]`."""
    if start_idx < 2 or end_idx < start_idx:
        raise ValueError(f"invalid scored window [{start_idx}, {end_idx}] (requires start >= 2)")
    else:
        pass
    if mats.fill_convention == "next_open":
        return [mats.risky_exps[k - 1] for k in range(start_idx, end_idx + 1)]
    else:
        return [mats.risky_exps[k - 2] for k in range(start_idx, end_idx + 1)]


def _applied_window_weights(
    mats: _PrecomputedMarketMatrices,
    start_idx: int,
    end_idx: int,
) -> tuple[list[tuple[float, ...]], list[float], tuple[float, ...], float, float]:
    """Extract applied target rows for scored slice `[start_idx .. end_idx]` (`start_idx >= 2`).

    - `next_open`: session `k` applies `target_rows[k - 1]` intraday and carried
      `target_rows[k - 2]` from close of `k - 1`; pre-window state coming into `start_idx` is
      `target_rows[start_idx - 2]` with `G_id_pre = 1 + sumprod(W_pre, RID[start_idx - 1])`.
    - `next_close`: session `k` earns `r_cc(k)` strictly on `target_rows[k - 2]`.
    """
    if start_idx < 2 or end_idx < start_idx:
        raise ValueError(f"invalid scored window [{start_idx}, {end_idx}] (requires start >= 2)")
    else:
        pass

    if mats.fill_convention == "next_open":
        w_rows = [mats.target_rows[k - 1] for k in range(start_idx, end_idx + 1)]
        e_rows = [mats.target_exps[k - 1] for k in range(start_idx, end_idx + 1)]
        w_pre = mats.target_rows[start_idx - 2]
        e_pre = mats.target_exps[start_idx - 2]
        g_id_pre = 1.0 + math.sumprod(w_pre, mats.rid[start_idx - 1])
    else:
        w_rows = [mats.target_rows[k - 2] for k in range(start_idx, end_idx + 1)]
        e_rows = [mats.target_exps[k - 2] for k in range(start_idx, end_idx + 1)]
        w_pre = mats.target_rows[start_idx - 2]
        e_pre = mats.target_exps[start_idx - 2]
        g_id_pre = 1.0
    return w_rows, e_rows, w_pre, e_pre, g_id_pre


def eval_stage_a_kernel(
    ws: Sequence[tuple[float, ...]],
    es: Sequence[float],
    *,
    fill_convention: tr.FillConvention,
    cash_yield: tr.CashYieldMode,
    rid_slice: Sequence[tuple[float, ...]],
    y_slice: Sequence[tuple[float, ...]],
    rcc_slice: Sequence[tuple[float, ...]],
    c_on_slice: Sequence[float],
    w_pre: tuple[float, ...],
    e_pre: float,
    g_id_pre: float,
) -> list[float] | None:
    """Exact Stage A return kernel algebraically identical to `total_return.advance_session`.

    Uses `list(map(math.sumprod, ...))` so the inner `N`-asset dot products execute in C.
    Returns `None` if any session produces a non-positive or non-finite gross factor.
    """
    t_len = len(ws)
    sumprod = math.sumprod
    if fill_convention == "next_open":
        p_vals = list(map(sumprod, ws, rid_slice))
        g_ids = [1.0 + p for p in p_vals]
        wp = [w_pre, *ws[:-1]]
        ep = [e_pre, *es[:-1]]
        g_prev = [g_id_pre, *g_ids[:-1]]
        q_vals = list(map(sumprod, wp, y_slice))

        out = [0.0] * t_len
        if cash_yield == "US3M":
            for u in range(t_len):
                g_id_u = g_ids[u]
                g_pr_u = g_prev[u]
                if g_id_u <= 0.0 or g_pr_u <= 0.0:
                    return None
                else:
                    pass
                cash_w = 1.0 - ep[u]
                if cash_w < 0.0:
                    cash_w = 0.0
                else:
                    pass
                g_on_u = 1.0 + (q_vals[u] + cash_w * c_on_slice[u]) / g_pr_u
                if g_on_u <= 0.0:
                    return None
                else:
                    pass
                r_u = g_on_u * g_id_u - 1.0
                if not math.isfinite(r_u):
                    return None
                else:
                    out[u] = r_u
        else:
            for u in range(t_len):
                g_id_u = g_ids[u]
                g_pr_u = g_prev[u]
                if g_id_u <= 0.0 or g_pr_u <= 0.0:
                    return None
                else:
                    pass
                g_on_u = 1.0 + q_vals[u] / g_pr_u
                if g_on_u <= 0.0:
                    return None
                else:
                    pass
                r_u = g_on_u * g_id_u - 1.0
                if not math.isfinite(r_u):
                    return None
                else:
                    out[u] = r_u
        return out
    else:
        dots = list(map(sumprod, ws, rcc_slice))
        out = [0.0] * t_len
        if cash_yield == "US3M":
            for u in range(t_len):
                cash_w = 1.0 - es[u]
                if cash_w < 0.0:
                    cash_w = 0.0
                else:
                    pass
                r_u = dots[u] + cash_w * c_on_slice[u]
                if not math.isfinite(r_u) or 1.0 + r_u <= 0.0:
                    return None
                else:
                    out[u] = r_u
        else:
            for u in range(t_len):
                r_u = dots[u]
                if not math.isfinite(r_u) or 1.0 + r_u <= 0.0:
                    return None
                else:
                    out[u] = r_u
        return out


def _eval_constant_row_stage_a_for_indices(
    w_const: tuple[float, ...],
    indices: Sequence[int],
    mats: _PrecomputedMarketMatrices,
) -> list[float] | None:
    """Exact Stage A return of constant daily-rebalanced `w_const` on arbitrary indices `k >= 2`."""
    e_const = math.fsum(w_const)
    cash_w = max(0.0, 1.0 - e_const)
    sumprod = math.sumprod
    out: list[float] = []
    if mats.fill_convention == "next_open":
        for k in indices:
            g_id_prev = 1.0 + sumprod(w_const, mats.rid[k - 1])
            g_id_cur = 1.0 + sumprod(w_const, mats.rid[k])
            if g_id_prev <= 0.0 or g_id_cur <= 0.0:
                return None
            else:
                pass
            q_k = sumprod(w_const, mats.y_mat[k])
            c_k = mats.c_on[k] if mats.cash_yield == "US3M" else 0.0
            g_on_k = 1.0 + (q_k + cash_w * c_k) / g_id_prev
            if g_on_k <= 0.0:
                return None
            else:
                pass
            r_k = g_on_k * g_id_cur - 1.0
            if not math.isfinite(r_k):
                return None
            else:
                out.append(r_k)
        return out
    else:
        for k in indices:
            c_k = mats.c_on[k] if mats.cash_yield == "US3M" else 0.0
            r_k = sumprod(w_const, mats.r_cc[k]) + cash_w * c_k
            if not math.isfinite(r_k) or 1.0 + r_k <= 0.0:
                return None
            else:
                out.append(r_k)
        return out


def _simulate_constant_benchmark_warm_started(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    mats: _PrecomputedMarketMatrices,
    *,
    start_idx: int,
    end_idx: int,
    weights: Mapping[str, float],
    bench_symbols: tuple[str, ...] | None = None,
) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]]:
    """Simulate a constant-weight benchmark with B1 warm start `[start_idx - 2 .. end_idx]`.

    Returns `(r_stage_a, r_stage_b, unit_cost)` strictly over scored slice `[start_idx .. end_idx]`.
    """
    if start_idx < 2 or end_idx < start_idx:
        raise ValueError(f"warm start requires start_idx >= 2, got [{start_idx}, {end_idx}]")
    else:
        pass
    eff_syms = bench_symbols if bench_symbols is not None else spec.universe.symbols
    sim_dates = mats.dates[start_idx - 2 : end_idx + 1]
    def_sym = spec.execution.defensive_asset
    w_const = {sym: float(weights.get(sym, 0.0)) for sym in eff_syms}
    if def_sym is not None and def_sym in eff_syms and def_sym not in weights:
        risky_sum = math.fsum(w_const[sym] for sym in spec.universe.symbols if sym in w_const)
        w_const[def_sym] = max(0.0, 1.0 - risky_sum)
    else:
        pass
    # Clamp tiny floating sum excess > 1.0 safely.
    tot_w = max(math.fsum(w_const.values()), sum(w_const.values()))
    if tot_w > 1.0:
        scale = 1.0 / tot_w
        w_const = {sym: val * scale for sym, val in w_const.items()}
        while sum(w_const.values()) > 1.0 or math.fsum(w_const.values()) > 1.0:
            w_const = {sym: val * (1.0 - 1e-15) for sym, val in w_const.items()}
    else:
        pass
    costs = tr.CostAssumptions(
        commission_bps=spec.execution.commission_bps,
        spread_bps=spec.execution.spread_bps,
        slippage_bps=spec.execution.slippage_bps,
    )
    # `mats.dates`, `mats.bars_map`, `mats.divs_effective`, and `mats.us3m_fix_*` were already
    # validated by `backtest` over the superset `mats.dates` — run an exact bit-identical
    # single-pass constant-weight loop without per-day dataclass / dict allocations.
    if set(eff_syms).issubset(mats.bars_map.keys()) and (
        spec.execution.cash_yield != "US3M" or bool(mats.us3m_fix_dates)
    ):
        sym_set = frozenset(eff_syms)
        w_valid = tr._validate_target_weights(w_const, sym_set, eff_syms, sim_dates[0])
        m_syms = len(eff_syms)
        w_tgt = [w_valid[sym] for sym in eff_syms]
        w_close = [0.0] * m_syms
        bars_seq = [mats.bars_map[sym] for sym in eff_syms]
        is_tr = spec.return_basis == "total_return"
        divs_seq = [mats.divs_effective.get(sym, {}) if is_tr else {} for sym in eff_syms]
        is_next_open = spec.execution.fill_convention == "next_open"
        is_us3m = spec.execution.cash_yield == "US3M"
        us3m_acc = mats.us3m_accruals if is_us3m else {}
        fix_dates = mats.us3m_fix_dates
        fix_rates = mats.us3m_fix_rates
        max_stale = tr.MAX_US3M_FIXING_STALE_CALENDAR_DAYS
        comm_rate = costs.commission_bps / 10_000.0
        half_spread_rate = (0.5 * costs.spread_bps) / 10_000.0
        slip_rate = costs.slippage_bps / 10_000.0

        r_a_list: list[float] = []
        r_b_list: list[float] = []
        u_cost_list: list[float] = []
        for idx in range(1, len(sim_dates)):
            prev_d = sim_dates[idx - 1]
            cur_d = sim_dates[idx]
            if is_us3m:
                cached_c = us3m_acc.get((prev_d, cur_d))
                if cached_c is not None:
                    c_on = cached_c
                else:
                    c_on = tr._accrue_from_indexed_fixings(
                        prev_d, cur_d, fix_dates, fix_rates, max_stale
                    )
            else:
                c_on = 0.0
            cash_prev = max(0.0, 1.0 - sum(w_close))

            if is_next_open:
                r_on_vals = [0.0] * m_syms
                risky_on = 0.0
                for si in range(m_syms):
                    prev_bar = bars_seq[si][prev_d]
                    cur_bar = bars_seq[si][cur_d]
                    div_t = float(divs_seq[si].get(cur_d, 0.0)) if is_tr else 0.0
                    r_on = (cur_bar.open + div_t) / prev_bar.close - 1.0
                    r_on_vals[si] = r_on
                    risky_on += w_close[si] * r_on
                g_on = 1.0 + risky_on + cash_prev * c_on
                if not math.isfinite(g_on) or g_on <= 0.0:
                    raise ValueError(f"non-positive overnight gross factor on {cur_d}: {g_on!r}")
                else:
                    pass
                turnover = 0.0
                for si in range(m_syms):
                    w_d = (w_close[si] * (1.0 + r_on_vals[si])) / g_on
                    turnover += abs(w_tgt[si] - w_d)

                r_id_vals = [0.0] * m_syms
                risky_id = 0.0
                for si in range(m_syms):
                    cur_bar = bars_seq[si][cur_d]
                    r_id = cur_bar.close / cur_bar.open - 1.0
                    r_id_vals[si] = r_id
                    risky_id += w_tgt[si] * r_id
                g_id = 1.0 + risky_id
                if not math.isfinite(g_id) or g_id <= 0.0:
                    raise ValueError(f"non-positive intraday gross factor on {cur_d}: {g_id!r}")
                else:
                    pass
                w_close = [(w_tgt[si] * (1.0 + r_id_vals[si])) / g_id for si in range(m_syms)]
                r_a_val = g_on * g_id - 1.0
            else:
                r_cc_vals = [0.0] * m_syms
                risky_cc = 0.0
                for si in range(m_syms):
                    prev_bar = bars_seq[si][prev_d]
                    cur_bar = bars_seq[si][cur_d]
                    div_t = float(divs_seq[si].get(cur_d, 0.0)) if is_tr else 0.0
                    r_cc = (cur_bar.close + div_t) / prev_bar.close - 1.0
                    r_cc_vals[si] = r_cc
                    risky_cc += w_close[si] * r_cc
                g_cc = 1.0 + risky_cc + cash_prev * c_on
                if not math.isfinite(g_cc) or g_cc <= 0.0:
                    raise ValueError(
                        f"non-positive close-to-close gross factor on {cur_d}: {g_cc!r}"
                    )
                else:
                    pass
                turnover = 0.0
                for si in range(m_syms):
                    w_d = (w_close[si] * (1.0 + r_cc_vals[si])) / g_cc
                    turnover += abs(w_tgt[si] - w_d)
                w_close = list(w_tgt)
                r_a_val = g_cc - 1.0

            cost_comm = turnover * comm_rate
            cost_spread = turnover * half_spread_rate
            cost_slip = turnover * slip_rate
            cost_tot = cost_comm + cost_spread + cost_slip
            r_b_val = r_a_val - cost_tot
            if not math.isfinite(r_b_val) or 1.0 + r_b_val <= 0.0:
                raise ValueError(f"non-positive Stage B gross factor on {cur_d}: {1.0 + r_b_val!r}")
            else:
                pass
            if idx >= 2:
                r_a_list.append(r_a_val)
                r_b_list.append(r_b_val)
                u_cost_list.append(cost_tot)
            else:
                pass
        return tuple(r_a_list), tuple(r_b_list), tuple(u_cost_list)
    else:
        target_list = [w_const for _ in sim_dates]
        cov_arg = bundle.coverage_by_symbol if spec.return_basis == "total_return" else None
        sim = tr.simulate_portfolio_returns(
            sim_dates,
            mats.bars_map,
            mats.divs_effective,
            target_list,
            fill_convention=spec.execution.fill_convention,
            cash_yield=spec.execution.cash_yield,
            costs=costs,
            us3m_fixings=bundle.us3m_fixings if spec.execution.cash_yield == "US3M" else None,
            coverage_by_symbol=cov_arg,
            symbols=eff_syms,
            required_return_basis=spec.return_basis,
        )
        scored = sim.days[2:]
        r_a = tuple(d.r_stage_a for d in scored)
        r_b = tuple(d.r_stage_b for d in scored)
        u_cost = tuple(d.cost_commission + d.cost_spread + d.cost_slippage for d in scored)
        return r_a, r_b, u_cost


def _normalize_weights_for_benchmark_a(
    symbols: tuple[str, ...],
    w_bar: Mapping[str, float],
    fallback_w_bar: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """Compute fully invested static Benchmark A weights `w_bar_i / e_bar` (or uniform `1/N`)."""
    e_sum = math.fsum(w_bar.get(sym, 0.0) for sym in symbols)
    if e_sum > 1e-12:
        raw = [max(0.0, float(w_bar.get(sym, 0.0))) / e_sum for sym in symbols]
    elif fallback_w_bar is not None:
        fb_sum = math.fsum(fallback_w_bar.get(sym, 0.0) for sym in symbols)
        if fb_sum > 1e-12:
            raw = [max(0.0, float(fallback_w_bar.get(sym, 0.0))) / fb_sum for sym in symbols]
        else:
            raw = [1.0 / len(symbols) for _ in symbols]
    else:
        raw = [1.0 / len(symbols) for _ in symbols]

    # Ensure floating sum never exceeds 1.0 (avoid `_validate_target_weights` 1.0 + 1e-9 edge).
    tot = math.fsum(raw)
    if tot > 1.0:
        scale = 1.0 / tot
        raw = [v * scale for v in raw]
        while sum(raw) > 1.0:
            raw = [v * (1.0 - 1e-15) for v in raw]
    else:
        pass
    return {sym: raw[i] for i, sym in enumerate(symbols)}


def compute_window_benchmarks(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    mats: _PrecomputedMarketMatrices,
    *,
    start_idx: int,
    end_idx: int,
    override_w_bar: Mapping[str, float] | None = None,
    fallback_bench_a_weights: Mapping[str, float] | None = None,
    include_uniform_tilt: bool = True,
) -> WindowBenchmarkMetrics:
    """Compute warm-started Benchmark B (`w_bar_i` + optional `defensive_asset`), Bench A, tilt."""
    symbols = spec.universe.symbols
    def_sym = spec.execution.defensive_asset
    acct_symbols = mats.symbols
    w_rows, _, _, _, _ = _applied_window_weights(mats, start_idx, end_idx)
    n_sess = len(w_rows)
    if override_w_bar is not None:
        w_bar_risky = {sym: float(override_w_bar.get(sym, 0.0)) for sym in symbols}
    else:
        w_bar_risky = {
            sym: math.fsum(row[i] for row in w_rows) / n_sess for i, sym in enumerate(symbols)
        }
    e_bar = math.fsum(w_bar_risky.values())
    if e_bar > 1.0:
        scale = 1.0 / e_bar
        w_bar_risky = {sym: val * scale for sym, val in w_bar_risky.items()}
        e_bar = math.fsum(w_bar_risky.values())
    else:
        pass

    w_bar = dict(w_bar_risky)
    if def_sym is not None:
        w_bar[def_sym] = max(0.0, 1.0 - e_bar)
    else:
        pass

    r_a_b, r_b_b, uc_b = _simulate_constant_benchmark_warm_started(
        spec,
        bundle,
        mats,
        start_idx=start_idx,
        end_idx=end_idx,
        weights=w_bar,
        bench_symbols=acct_symbols,
    )
    w_a = _normalize_weights_for_benchmark_a(symbols, w_bar_risky, fallback_bench_a_weights)
    r_a_a, r_b_a, _ = _simulate_constant_benchmark_warm_started(
        spec,
        bundle,
        mats,
        start_idx=start_idx,
        end_idx=end_idx,
        weights=w_a,
        bench_symbols=symbols,
    )

    cagr_b_a, ulcer_b_a, _, _ = _curve_drawdown_ulcer_cagr(r_a_b)
    cagr_b_b, ulcer_b_b, mdd_b_b, _ = _curve_drawdown_ulcer_cagr(r_b_b)
    cagr_a_b, ulcer_a_b, mdd_a_b, _ = _curve_drawdown_ulcer_cagr(r_b_a)

    tilt_pp: float | None = None
    if include_uniform_tilt and len(symbols) > 1:
        w_uni = {sym: e_bar / len(symbols) for sym in symbols}
        if def_sym is not None:
            w_uni[def_sym] = max(0.0, 1.0 - e_bar)
        else:
            pass
        _, r_b_uni, _ = _simulate_constant_benchmark_warm_started(
            spec,
            bundle,
            mats,
            start_idx=start_idx,
            end_idx=end_idx,
            weights=w_uni,
            bench_symbols=acct_symbols,
        )
        tilt_pp = (math.fsum(r_b_b[i] - r_b_uni[i] for i in range(n_sess)) / n_sess) * 252.0 * 100.0
    else:
        pass

    return WindowBenchmarkMetrics(
        start_date=mats.dates[start_idx],
        end_date=mats.dates[end_idx],
        n_sessions=n_sess,
        w_bar=w_bar,
        e_bar=e_bar,
        r_a_bench_b=r_a_b,
        r_b_bench_b=r_b_b,
        unit_cost_bench_b=uc_b,
        r_a_bench_a=r_a_a,
        r_b_bench_a=r_b_a,
        cagr_b_stage_a_pct=cagr_b_a,
        cagr_b_stage_b_pct=cagr_b_b,
        ulcer_b_stage_a_pct=ulcer_b_a,
        ulcer_b_stage_b_pct=ulcer_b_b,
        mdd_b_stage_b_frac=mdd_b_b,
        mdd_a_stage_b_frac=mdd_a_b,
        selection_tilt_ann_stage_b_pp=tilt_pp,
        cagr_a_stage_b_pct=cagr_a_b,
        ulcer_a_stage_b_pct=ulcer_a_b,
    )


def compute_exposure_matched_benchmark_metrics(
    r_strat: Sequence[float],
    r_bench: Sequence[float],
    r_cash: Sequence[float],
    *,
    e_bar: float,
) -> ExposureMatchedBenchmarkResult:
    """Evaluate `strategy-proto-v1.6` gates against `e_bar * r_bench + (1 - e_bar) * r_cash`.

    Strictly pure, zero I/O, fail-closed (`None` + `missing_reason` on degenerate inputs).
    """
    n_obs = len(r_strat)
    empty_hac = HacSharpeResult(
        sr_ann=None,
        sr_daily_hac=None,
        sr_daily_raw=None,
        mean_daily=None,
        gamma_0=None,
        eta=None,
        lag_l=0,
        n_obs=n_obs,
        skewness=None,
        kurtosis=None,
        missing_reason="exposure_matched_invalid_input",
    )
    if (
        n_obs == 0
        or len(r_bench) != n_obs
        or len(r_cash) != n_obs
        or not math.isfinite(e_bar)
        or e_bar < 0.0
        or e_bar > 1.0
    ):
        return ExposureMatchedBenchmarkResult(
            e_bar=float(e_bar) if math.isfinite(e_bar) else 0.0,
            n_sessions=n_obs,
            active_hac=empty_hac,
            active_hac_t=None,
            ex_ir_raw=None,
            ex_ir_hac=None,
            cagr_strat_pct=None,
            mdd_strat_frac=None,
            calmar_strat=None,
            ulcer_strat_pct=None,
            ann_excess_cash_strat_pct=None,
            upi_strat=None,
            cagr_matched_pct=None,
            mdd_matched_frac=None,
            calmar_matched=None,
            ulcer_matched_pct=None,
            ann_excess_cash_matched_pct=None,
            upi_matched=None,
            cagr_cash_pct=None,
            calmar_required=None,
            upi_required=None,
            matched_active_pass=False,
            calmar_pass=False,
            mdd_pass=False,
            upi_pass=False,
            fail_codes=(
                "v16_matched_active_degenerate",
                "v16_calmar_missing_or_degenerate",
                "v16_mdd_missing_or_degenerate",
                "v16_upi_missing_or_degenerate",
            ),
            missing_reason="exposure_matched_invalid_input",
        )
    else:
        pass

    one_minus_e = 1.0 - e_bar
    r_matched: list[float] = [0.0] * n_obs
    active_rets: list[float] = [0.0] * n_obs
    for idx in range(n_obs):
        rs = float(r_strat[idx])
        rb = float(r_bench[idx])
        rc = float(r_cash[idx])
        if not (math.isfinite(rs) and math.isfinite(rb) and math.isfinite(rc)):
            return ExposureMatchedBenchmarkResult(
                e_bar=e_bar,
                n_sessions=n_obs,
                active_hac=empty_hac,
                active_hac_t=None,
                ex_ir_raw=None,
                ex_ir_hac=None,
                cagr_strat_pct=None,
                mdd_strat_frac=None,
                calmar_strat=None,
                ulcer_strat_pct=None,
                ann_excess_cash_strat_pct=None,
                upi_strat=None,
                cagr_matched_pct=None,
                mdd_matched_frac=None,
                calmar_matched=None,
                ulcer_matched_pct=None,
                ann_excess_cash_matched_pct=None,
                upi_matched=None,
                cagr_cash_pct=None,
                calmar_required=None,
                upi_required=None,
                matched_active_pass=False,
                calmar_pass=False,
                mdd_pass=False,
                upi_pass=False,
                fail_codes=(
                    "v16_matched_active_degenerate",
                    "v16_calmar_missing_or_degenerate",
                    "v16_mdd_missing_or_degenerate",
                    "v16_upi_missing_or_degenerate",
                ),
                missing_reason="non_finite_return_series",
            )
        else:
            rm = e_bar * rb + one_minus_e * rc
            r_matched[idx] = rm
            active_rets[idx] = rs - rm

    active_hac = compute_hac_sharpe(active_rets)
    if (
        active_hac.sr_daily_hac is not None
        and active_hac.sr_daily_raw is not None
        and active_hac.sr_ann is not None
        and active_hac.n_obs > 0
    ):
        hac_t_raw = active_hac.sr_daily_hac * math.sqrt(float(active_hac.n_obs))
        active_hac_t: float | None = hac_t_raw if math.isfinite(hac_t_raw) else None
        ex_ir_raw_val = active_hac.sr_daily_raw * math.sqrt(252.0)
        ex_ir_raw: float | None = ex_ir_raw_val if math.isfinite(ex_ir_raw_val) else None
        ex_ir_hac: float | None = active_hac.sr_ann if math.isfinite(active_hac.sr_ann) else None
    else:
        active_hac_t = None
        ex_ir_raw = None
        ex_ir_hac = None

    cagr_s, ulcer_s, mdd_s, _ = _curve_drawdown_ulcer_cagr(r_strat)
    cagr_m, ulcer_m, mdd_m, _ = _curve_drawdown_ulcer_cagr(r_matched)
    cagr_c, _, _, _ = _curve_drawdown_ulcer_cagr(r_cash)

    calmar_s: float | None = (
        (cagr_s / 100.0) / mdd_s if (cagr_s is not None and mdd_s > 1e-12) else None
    )
    calmar_m: float | None = (
        (cagr_m / 100.0) / mdd_m if (cagr_m is not None and mdd_m > 1e-12) else None
    )
    calmar_req: float | None = (
        max(V16_CALMAR_FLOOR, V16_CALMAR_BENCH_MULT * calmar_m) if calmar_m is not None else None
    )

    ann_ex_s: float | None = (
        (cagr_s - cagr_c) if (cagr_s is not None and cagr_c is not None) else None
    )
    ann_ex_m: float | None = (
        (cagr_m - cagr_c) if (cagr_m is not None and cagr_c is not None) else None
    )
    upi_s: float | None = (
        ann_ex_s / ulcer_s
        if (ann_ex_s is not None and ulcer_s is not None and ulcer_s > 1e-12)
        else None
    )
    upi_m: float | None = (
        ann_ex_m / ulcer_m
        if (ann_ex_m is not None and ulcer_m is not None and ulcer_m > 1e-12)
        else None
    )
    upi_req: float | None = (V16_UPI_BENCH_MULT * upi_m) if upi_m is not None else None

    fail_codes: list[str] = []
    if active_hac_t is None or ex_ir_raw is None:
        matched_active_pass = False
        fail_codes.append("v16_matched_active_degenerate")
    else:
        t_ok = active_hac_t >= V16_MATCHED_ACTIVE_HAC_T_MIN - 1e-12
        ir_ok = ex_ir_raw >= V16_MATCHED_EX_IR_MIN - 1e-12
        matched_active_pass = t_ok and ir_ok
        if not t_ok:
            fail_codes.append("v16_matched_hac_t_below_2")
        else:
            pass
        if not ir_ok:
            fail_codes.append("v16_matched_ex_ir_below_020")
        else:
            pass

    if calmar_s is None or calmar_req is None:
        calmar_pass = False
        fail_codes.append("v16_calmar_missing_or_degenerate")
    elif calmar_s < calmar_req - 1e-12:
        calmar_pass = False
        fail_codes.append("v16_calmar_below_threshold")
    else:
        calmar_pass = True

    if cagr_s is None or not math.isfinite(mdd_s):
        mdd_pass = False
        fail_codes.append("v16_mdd_missing_or_degenerate")
    elif mdd_s > V16_MAX_DEV_MDD_FRAC + 1e-12:
        mdd_pass = False
        fail_codes.append("v16_mdd_above_25pct")
    else:
        mdd_pass = True

    if upi_s is None or upi_m is None or upi_req is None:
        upi_pass = False
        fail_codes.append("v16_upi_missing_or_degenerate")
    elif (upi_m <= 0.0 and upi_s <= 0.0) or upi_s < upi_req - 1e-12:
        upi_pass = False
        fail_codes.append("v16_upi_below_threshold")
    else:
        upi_pass = True

    missing_reason: str | None = None
    if active_hac.missing_reason is not None:
        missing_reason = active_hac.missing_reason
    elif upi_s is None or upi_m is None:
        missing_reason = "upi_ulcer_zero_or_missing"
    elif calmar_s is None or calmar_req is None:
        missing_reason = "calmar_mdd_zero_or_missing"
    else:
        pass

    return ExposureMatchedBenchmarkResult(
        e_bar=e_bar,
        n_sessions=n_obs,
        active_hac=active_hac,
        active_hac_t=active_hac_t,
        ex_ir_raw=ex_ir_raw,
        ex_ir_hac=ex_ir_hac,
        cagr_strat_pct=cagr_s,
        mdd_strat_frac=mdd_s,
        calmar_strat=calmar_s,
        ulcer_strat_pct=ulcer_s,
        ann_excess_cash_strat_pct=ann_ex_s,
        upi_strat=upi_s,
        cagr_matched_pct=cagr_m,
        mdd_matched_frac=mdd_m,
        calmar_matched=calmar_m,
        ulcer_matched_pct=ulcer_m,
        ann_excess_cash_matched_pct=ann_ex_m,
        upi_matched=upi_m,
        cagr_cash_pct=cagr_c,
        calmar_required=calmar_req,
        upi_required=upi_req,
        matched_active_pass=matched_active_pass,
        calmar_pass=calmar_pass,
        mdd_pass=mdd_pass,
        upi_pass=upi_pass,
        fail_codes=tuple(fail_codes),
        missing_reason=missing_reason,
    )
