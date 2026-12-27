"""Strategy tearsheet, multi-strategy comparator, and stateless Dev backtest builders."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

import numpy as np
from fastapi import HTTPException

from app.data import store
from app.domain import portfolio_combiner as pc
from app.domain import quant_math as qm
from app.domain import strategy_engine as eng
from app.domain import strategy_fast as sf
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import verify_core
from app.domain.bars import Bar
from app.screens._strategies_bundle import (
    _check_upstream_events_not_drifted,
    _compute_dev_cutoff_from_bars,
    _load_dev_vix_series,
    _StrategyReadContext,
    load_strategy_market_bundle,
)
from app.screens._strategies_models import (
    CombineCorrelationMatrixModel,
    CombineDiversificationModel,
    CombinePortfolioMetricsModel,
    CombineStrategyIdentityModel,
    EnumItemModel,
    StrategyBacktestResponse,
    StrategyCombineResponse,
    StrategyCompareCorrelationModel,
    StrategyCompareItemModel,
    StrategyCompareResponse,
    StrategyTearsheetResponse,
    TearsheetBlotterEventModel,
    TearsheetBlotterLegModel,
    TearsheetCalendarYearModel,
    TearsheetCrisisWindowModel,
    TearsheetDrawdownEpisodeModel,
    TearsheetFreq,
    TearsheetLegAttributionModel,
    TearsheetSeriesModel,
    TearsheetSplit,
    validate_optional_iso_day,
)

_CRISIS_WINDOW_LABELS: Mapping[str, str] = {
    "DOTCOM_2000": "2000–02 科网泡沫",
    "GFC_2008": "2008 全球金融危机",
    "EURO_DEBT_2011": "2011 欧债与降级冲击",
    "QT_2018Q4": "2018Q4 紧缩急跌",
    "COVID_2020": "2020 疫情流动性危机",
    "RATE_SHOCK_2022": "2022 加息熊市",
}


_STOP_TRIGGER_CODES = frozenset({"atr_trail_stopped", "fixed_dd_stopped"})


_BLOTTER_MAX_EVENTS = 500


def _finite_float_or_none(val: float | int | np.floating[Any] | None) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    else:
        fval = float(val)
        return fval if math.isfinite(fval) else None


def _strategy_is_promoted_verified(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    *,
    chain_ok: bool | None = None,
) -> bool:
    if str(row["status"]) != "promoted":
        return False
    else:
        pass
    eff_chain_ok = chain_ok
    if eff_chain_ok is None:
        eff_chain_ok, _ = store.verify_strategy_trial_chain(conn)
    else:
        pass
    if not eff_chain_ok:
        return False
    else:
        pass
    return store.find_promotable_strategy_trial(conn, spec_hash=str(row["spec_hash"])) is not None


def _normalized_equity_and_dd(daily_returns: Sequence[float]) -> tuple[list[float], list[float]]:
    """Compound daily returns normalized to `1.0` at index 0 and compute underwater DD (`<= 0`)."""
    n = len(daily_returns)
    if n == 0:
        return [], []
    else:
        pass
    eq = [1.0]
    dd = [0.0]
    cur = 1.0
    peak = 1.0
    for idx in range(1, n):
        r = float(daily_returns[idx])
        cur = max(0.0, cur * (1.0 + r))
        if cur > peak:
            peak = cur
        else:
            pass
        eq.append(cur)
        dd.append(min(0.0, (cur / peak) - 1.0) if peak > 0.0 else -1.0)
    return eq, dd


def _rolling_active_sharpe(
    r_b: np.ndarray,
    r_bench_b: np.ndarray,
    window: int = 252,
) -> list[float | None]:
    n = int(r_b.size)
    out: list[float | None] = [None] * n
    if n < window:
        return out
    else:
        pass
    active = r_b - r_bench_b
    wins = np.lib.stride_tricks.sliding_window_view(active, window)
    means = np.mean(wins, axis=1)
    stds = np.std(wins, axis=1, ddof=1)
    sqrt_252 = math.sqrt(252.0)
    for k in range(means.size):
        sd = float(stds[k])
        if math.isfinite(sd) and sd > 1e-12:
            out[k + window - 1] = _finite_float_or_none((float(means[k]) / sd) * sqrt_252)
        else:
            out[k + window - 1] = None
    return out


def _rolling_ann_vol(returns: np.ndarray, window: int = 63) -> list[float | None]:
    n = int(returns.size)
    out: list[float | None] = [None] * n
    if n < window:
        return out
    else:
        pass
    wins = np.lib.stride_tricks.sliding_window_view(returns, window)
    stds = np.std(wins, axis=1, ddof=1) * math.sqrt(252.0)
    for k in range(stds.size):
        out[k + window - 1] = _finite_float_or_none(stds[k])
    return out


def _rolling_active_cagr_pp(
    r_b: np.ndarray,
    r_bench_b: np.ndarray,
    window: int = 252,
) -> list[float | None]:
    n = int(r_b.size)
    out: list[float | None] = [None] * n
    if n < window:
        return out
    else:
        pass
    safe_b = np.where(r_b > -1.0 + 1e-12, np.log1p(np.maximum(r_b, -1.0 + 1e-12)), np.nan)
    safe_bb = np.where(
        r_bench_b > -1.0 + 1e-12, np.log1p(np.maximum(r_bench_b, -1.0 + 1e-12)), np.nan
    )
    wins_b = np.lib.stride_tricks.sliding_window_view(safe_b, window)
    wins_bb = np.lib.stride_tricks.sliding_window_view(safe_bb, window)
    sum_b = np.sum(wins_b, axis=1)
    sum_bb = np.sum(wins_bb, axis=1)
    for k in range(sum_b.size):
        sb = float(sum_b[k])
        sbb = float(sum_bb[k])
        if math.isfinite(sb) and math.isfinite(sbb):
            diff_pp = (math.expm1(sb) - math.expm1(sbb)) * 100.0
            out[k + window - 1] = _finite_float_or_none(diff_pp)
        else:
            out[k + window - 1] = None
    return out


def _load_market_beta_returns(
    conn: sqlite3.Connection,
    bundle: eng.MarketDataBundle,
    bt: eng.StrategyBacktestResult,
    *,
    split: TearsheetSplit,
    ctx: _StrategyReadContext | None = None,
) -> np.ndarray:
    """Return daily returns of SPY (if bars cover the span) else primary asset `bt.symbols[0]`."""
    scored_len = len(bt.days) - 2
    end_date = bt.days[-1].date

    def _bars_to_aligned_rets(bars: Sequence[Bar]) -> tuple[np.ndarray, int]:
        by_date = {
            b.date: float(b.close)
            for b in bars
            if b.date <= end_date
            and (split != "dev_only" or b.date < verify_core.FINAL_OOS_START)
            and math.isfinite(b.close)
            and b.close > 0.0
        }
        arr = np.full(scored_len, np.nan, dtype=np.float64)
        valid_cnt = 0
        for idx in range(scored_len):
            prev_d = bt.days[idx + 1].date
            cur_d = bt.days[idx + 2].date
            c_prev = by_date.get(prev_d)
            c_cur = by_date.get(cur_d)
            if c_prev is not None and c_cur is not None and c_prev > 0.0:
                arr[idx] = c_cur / c_prev - 1.0
                valid_cnt += 1
            else:
                pass
        return arr, valid_cnt

    spy_bars: Sequence[Bar] = bundle.bars_by_symbol.get("SPY", ())
    if not spy_bars:
        spy_bars = ctx.get_bars(conn, "SPY") if ctx is not None else store.get_bars(conn, "SPY")
    else:
        pass
    if spy_bars:
        spy_arr, spy_valid = _bars_to_aligned_rets(spy_bars)
        if spy_valid == scored_len and scored_len > 0:
            return spy_arr
        else:
            pass
    else:
        pass

    primary_sym = bt.symbols[0]
    prim_bars = bundle.bars_by_symbol.get(primary_sym, ())
    prim_arr, _ = _bars_to_aligned_rets(prim_bars)
    return prim_arr


def _rolling_ols_beta(
    r_strat: np.ndarray,
    r_mkt: np.ndarray,
    window: int = 252,
) -> list[float | None]:
    n = int(r_strat.size)
    out: list[float | None] = [None] * n
    if n < window or int(r_mkt.size) != n:
        return out
    else:
        pass
    y_wins = np.lib.stride_tricks.sliding_window_view(r_strat, window)
    x_wins = np.lib.stride_tricks.sliding_window_view(r_mkt, window)
    y_mean = np.mean(y_wins, axis=1, keepdims=True)
    x_mean = np.mean(x_wins, axis=1, keepdims=True)
    xc = x_wins - x_mean
    yc = y_wins - y_mean
    var_x = np.sum(xc * xc, axis=1)
    cov_xy = np.sum(xc * yc, axis=1)
    finite_mask = np.all(np.isfinite(x_wins), axis=1) & np.all(np.isfinite(y_wins), axis=1)
    for k in range(var_x.size):
        vx = float(var_x[k])
        if bool(finite_mask[k]) and math.isfinite(vx) and vx > 1e-18:
            out[k + window - 1] = _finite_float_or_none(float(cov_xy[k]) / vx)
        else:
            out[k + window - 1] = None
    return out


def _weekly_sample_indices(dates: Sequence[str]) -> list[int]:
    """Select scored start (0), week-end trading rows, and final session without duplicates."""
    n = len(dates)
    if n == 0:
        return []
    elif n == 1:
        return [0]
    else:
        pass
    iso_weeks = [date.fromisoformat(d).isocalendar()[:2] for d in dates]
    keep: list[int] = [0]
    for i in range(n - 1):
        if iso_weeks[i] != iso_weeks[i + 1]:
            if i != 0:
                keep.append(i)
            else:
                pass
        else:
            pass
    if keep[-1] != n - 1:
        keep.append(n - 1)
    else:
        pass
    return keep


def _build_calendar_returns(
    dates: Sequence[str],
    r_b: Sequence[float],
    r_bench_b: Sequence[float],
) -> list[TearsheetCalendarYearModel]:
    """Aggregate daily Stage B & Benchmark B returns into Jan..Dec monthly & YTD grids."""
    by_year_month: dict[tuple[int, int], list[tuple[float, float]]] = {}
    years_seen: set[int] = set()
    for d_str, rb, rbb in zip(dates, r_b, r_bench_b, strict=True):
        yr = int(d_str[:4])
        mo = int(d_str[5:7])
        years_seen.add(yr)
        by_year_month.setdefault((yr, mo), []).append((float(rb), float(rbb)))

    def _compound_pct(vals: Sequence[float]) -> float | None:
        if not vals:
            return None
        else:
            pass
        prod = 1.0
        for v in vals:
            prod *= 1.0 + v
        return _finite_float_or_none((prod - 1.0) * 100.0)

    out: list[TearsheetCalendarYearModel] = []
    for yr in sorted(years_seen):
        months_pct: list[float | None] = []
        active_months_pp: list[float | None] = []
        yr_b: list[float] = []
        yr_bb: list[float] = []
        for mo in range(1, 13):
            pairs = by_year_month.get((yr, mo))
            if not pairs:
                months_pct.append(None)
                active_months_pp.append(None)
            else:
                mb = [p[0] for p in pairs]
                mbb = [p[1] for p in pairs]
                yr_b.extend(mb)
                yr_bb.extend(mbb)
                mb_pct = _compound_pct(mb)
                mbb_pct = _compound_pct(mbb)
                months_pct.append(mb_pct)
                if mb_pct is not None and mbb_pct is not None:
                    active_months_pp.append(_finite_float_or_none(mb_pct - mbb_pct))
                else:
                    active_months_pp.append(None)
        ytd_pct = _compound_pct(yr_b)
        bench_ytd_pct = _compound_pct(yr_bb)
        active_ytd_pp = (
            _finite_float_or_none(ytd_pct - bench_ytd_pct)
            if (ytd_pct is not None and bench_ytd_pct is not None)
            else None
        )
        out.append(
            TearsheetCalendarYearModel(
                year=yr,
                months=months_pct,
                active_months=active_months_pp,
                ytd_pct=ytd_pct,
                bench_b_ytd_pct=bench_ytd_pct,
                active_ytd_pp=active_ytd_pp,
            )
        )
    return out


def _build_top_drawdowns(
    dates: Sequence[str],
    r_b: Sequence[float],
    *,
    top_n: int = 5,
) -> list[TearsheetDrawdownEpisodeModel]:
    """Extract Top-N Stage B underwater episodes matching normalized `equity_b`."""
    if len(dates) < 2:
        return []
    else:
        pass
    curve_rets = [0.0] + [float(r) for r in r_b[1:]]
    tuw = qm.compute_time_under_water(curve_rets, top_n=top_n)
    if not tuw.valid:
        return []
    else:
        pass
    out: list[TearsheetDrawdownEpisodeModel] = []
    for rank, ep in enumerate(tuw.top_drawdown_episodes, start=1):
        out.append(
            TearsheetDrawdownEpisodeModel(
                rank=rank,
                start_date=dates[ep.start_idx],
                trough_date=dates[ep.trough_idx],
                recovery_date=(dates[ep.recovery_idx] if ep.recovery_idx is not None else None),
                depth_pct=float(ep.depth_pct),
                duration_sessions=int(ep.duration_sessions),
                recovery_sessions=(
                    int(ep.time_to_recovery_sessions)
                    if ep.time_to_recovery_sessions is not None
                    else None
                ),
                censored=bool(ep.censored),
            )
        )
    return out


def _build_blotter_and_leg_attribution(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    bt: eng.StrategyBacktestResult,
    weights_by_symbol: Mapping[str, Sequence[float]],
) -> tuple[list[TearsheetBlotterEventModel], int, list[TearsheetLegAttributionModel]]:
    """Build capped execution blotter + exact Stage B leg attribution (including `"CASH"`)."""
    risky_syms = list(bt.symbols)
    def_sym = spec.execution.defensive_asset
    syms = [*risky_syms, def_sym] if def_sym is not None else list(risky_syms)
    n_scored = len(bt.days) - 2
    one_way_rate = (
        float(spec.execution.commission_bps)
        + 0.5 * float(spec.execution.spread_bps)
        + float(spec.execution.slippage_bps)
    ) / 10_000.0

    def _acct_targets_for_decision(dec: eng.SessionDecisionRecord) -> dict[str, float]:
        out = {s: float(dec.target_weights.get(s, 0.0)) for s in risky_syms}
        if def_sym is not None:
            if dec.defensive_allocation is not None:
                out[def_sym] = float(dec.defensive_allocation.weight)
            else:
                out[def_sym] = max(0.0, 1.0 - sum(out.values()))
        else:
            pass
        return out

    bars_by_sym_date: dict[str, dict[str, Bar]] = {
        s: {b.date: b for b in bundle.bars_by_symbol.get(s, ())} for s in syms
    }
    divs_by_sym = bundle.dividends_by_symbol

    all_events: list[TearsheetBlotterEventModel] = []
    pnl_cum: dict[str, float] = {s: 0.0 for s in syms}
    pnl_cum["CASH"] = 0.0
    turn_sum: dict[str, float] = {s: 0.0 for s in syms}
    cost_sum: dict[str, float] = {s: 0.0 for s in syms}
    stop_counts: dict[str, int] = {s: 0 for s in syms}

    eq_prev = 1.0
    for k in range(2, len(bt.days)):
        day = bt.days[k]
        prev_day = bt.days[k - 1]
        prev_d = prev_day.date
        cur_d = day.date

        # Count exact stop triggers on day `k` per leg (counted once on trigger date).
        day_stop_codes: list[str] = []
        for leg in day.decision.legs:
            leg_codes = [rc.code for rc in leg.reason_codes]
            if any(c in _STOP_TRIGGER_CODES for c in leg_codes):
                stop_counts[leg.symbol] = stop_counts.get(leg.symbol, 0) + 1
                for c in leg_codes:
                    if c in _STOP_TRIGGER_CODES and c not in day_stop_codes:
                        day_stop_codes.append(c)
                    else:
                        pass
            else:
                pass
        stop_today = len(day_stop_codes) > 0
        stop_prev = any(
            rc.code in _STOP_TRIGGER_CODES
            for leg in prev_day.decision.legs
            for rc in leg.reason_codes
        )

        # Executed leg turnover & post-trade weights matching `total_return.advance_session`.
        traded_any = day.turnover > 0.0
        w_drift = {s: float(day.drifted_rebalance_weights.get(s, 0.0)) for s in syms}
        w_target_prev = _acct_targets_for_decision(prev_day.decision)
        if traded_any:
            w_eff = w_target_prev
            leg_turn = {s: abs(w_eff[s] - w_drift[s]) for s in syms}
        else:
            w_eff = w_drift
            leg_turn = {s: 0.0 for s in syms}

        for s in syms:
            lt = leg_turn[s]
            turn_sum[s] += lt
            cost_sum[s] += lt * one_way_rate

        # Exact Stage A leg contribution decomposition matching `total_return.advance_session`.
        w_prev_close = {s: float(prev_day.close_weights.get(s, 0.0)) for s in syms}
        cash_prev = max(0.0, 1.0 - sum(w_prev_close.values()))
        c_on = float(day.cash_accrual)
        cash_contrib = cash_prev * c_on

        leg_contrib_a: dict[str, float] = {s: 0.0 for s in syms}
        if spec.execution.fill_convention == "next_open":
            risky_on = 0.0
            r_on_map: dict[str, float] = {}
            for s in syms:
                b_prev = bars_by_sym_date[s].get(prev_d)
                b_cur = bars_by_sym_date[s].get(cur_d)
                if b_prev is not None and b_cur is not None and b_prev.close > 0.0:
                    div_t = (
                        float(divs_by_sym.get(s, {}).get(cur_d, 0.0))
                        if spec.return_basis == "total_return"
                        else 0.0
                    )
                    r_on = (b_cur.open + div_t) / b_prev.close - 1.0
                else:
                    r_on = 0.0
                r_on_map[s] = r_on
                risky_on += w_prev_close[s] * r_on
            g_on = 1.0 + risky_on + cash_contrib
            for s in syms:
                b_cur = bars_by_sym_date[s].get(cur_d)
                if b_cur is not None and b_cur.open > 0.0:
                    r_id = b_cur.close / b_cur.open - 1.0
                else:
                    r_id = 0.0
                leg_contrib_a[s] = w_prev_close[s] * r_on_map[s] + g_on * w_eff[s] * r_id
        else:
            for s in syms:
                b_prev = bars_by_sym_date[s].get(prev_d)
                b_cur = bars_by_sym_date[s].get(cur_d)
                if b_prev is not None and b_cur is not None and b_prev.close > 0.0:
                    div_t = (
                        float(divs_by_sym.get(s, {}).get(cur_d, 0.0))
                        if spec.return_basis == "total_return"
                        else 0.0
                    )
                    r_cc = (b_cur.close + div_t) / b_prev.close - 1.0
                else:
                    r_cc = 0.0
                leg_contrib_a[s] = w_prev_close[s] * r_cc

        for s in syms:
            net_leg_r = leg_contrib_a[s] - leg_turn[s] * one_way_rate
            pnl_cum[s] += eq_prev * net_leg_r * 100.0
        pnl_cum["CASH"] += eq_prev * cash_contrib * 100.0
        eq_prev = max(0.0, eq_prev * (1.0 + float(day.r_stage_b)))

        # Emit blotter event whenever turnover > 1e-6 or a stop triggered.
        if day.turnover > 1e-6 or stop_today:
            if day.turnover > 1e-6:
                ev_before = w_drift
                ev_after = w_target_prev
                ev_codes = list(
                    dict.fromkeys(
                        rc.code for leg in prev_day.decision.legs for rc in leg.reason_codes
                    )
                )
                for sc in day_stop_codes:
                    if sc not in ev_codes:
                        ev_codes.append(sc)
                    else:
                        pass
                stop_flag = bool(stop_today or stop_prev)
            else:
                ev_before = {s: float(day.close_weights.get(s, 0.0)) for s in syms}
                ev_after = _acct_targets_for_decision(day.decision)
                ev_codes = list(
                    dict.fromkeys(rc.code for leg in day.decision.legs for rc in leg.reason_codes)
                )
                stop_flag = True

            all_events.append(
                TearsheetBlotterEventModel(
                    date=cur_d,
                    turnover=float(day.turnover),
                    cost_bps=float(day.unit_cost) * 10_000.0,
                    exposure_before=min(1.0, max(0.0, sum(ev_before[s] for s in risky_syms))),
                    exposure_after=min(1.0, max(0.0, sum(ev_after[s] for s in risky_syms))),
                    stop_triggered=stop_flag,
                    reason_codes=ev_codes,
                    legs=[
                        TearsheetBlotterLegModel(
                            symbol=s,
                            prev_w=ev_before[s],
                            new_w=ev_after[s],
                            delta_w=ev_after[s] - ev_before[s],
                        )
                        for s in syms
                    ],
                )
            )
        else:
            pass

    ann_scale = 252.0 / float(n_scored) if n_scored > 0 else 0.0
    attributions: list[TearsheetLegAttributionModel] = []
    for s in syms:
        w_seq = weights_by_symbol.get(s, ())
        avg_w = float(sum(w_seq) / len(w_seq)) if w_seq else 0.0
        attributions.append(
            TearsheetLegAttributionModel(
                symbol=s,
                avg_weight=avg_w,
                pnl_contribution_pct=float(pnl_cum[s]),
                annualized_turnover=float(turn_sum[s] * ann_scale),
                cost_drag_bps=float(cost_sum[s] * ann_scale * 10_000.0),
                stop_count=int(stop_counts.get(s, 0)),
            )
        )
    cash_seq = weights_by_symbol.get("CASH", ())
    avg_cash = float(sum(cash_seq) / len(cash_seq)) if cash_seq else 0.0
    attributions.append(
        TearsheetLegAttributionModel(
            symbol="CASH",
            avg_weight=avg_cash,
            pnl_contribution_pct=float(pnl_cum["CASH"]),
            annualized_turnover=0.0,
            cost_drag_bps=0.0,
            stop_count=0,
        )
    )
    total_events = len(all_events)
    capped_blotter = all_events[-_BLOTTER_MAX_EVENTS:]
    return capped_blotter, total_events, attributions


def _pairwise_pearson_matrix(series_list: Sequence[Sequence[float]]) -> list[list[float | None]]:
    """Compute M x M pairwise Pearson correlation matrix (JSON-safe finite floats or None)."""
    m = len(series_list)
    if m == 0:
        return []
    else:
        pass
    arrays = [np.asarray(seq, dtype=np.float64) for seq in series_list]
    centered: list[np.ndarray | None] = []
    norms: list[float] = []
    for arr in arrays:
        if arr.size < 2 or not bool(np.all(np.isfinite(arr))):
            centered.append(None)
            norms.append(0.0)
        else:
            c = arr - float(np.mean(arr))
            nrm = float(np.sqrt(np.sum(c * c)))
            if not math.isfinite(nrm) or nrm <= 1e-15:
                centered.append(None)
                norms.append(0.0)
            else:
                centered.append(c)
                norms.append(nrm)
    mat: list[list[float | None]] = []
    for i in range(m):
        row_vals: list[float | None] = []
        ci = centered[i]
        ni = norms[i]
        for j in range(m):
            cj = centered[j]
            nj = norms[j]
            if ci is None or cj is None:
                row_vals.append(None)
            elif i == j:
                row_vals.append(1.0)
            else:
                corr = float(np.dot(ci, cj) / (ni * nj))
                if math.isfinite(corr):
                    row_vals.append(max(-1.0, min(1.0, corr)))
                else:
                    row_vals.append(None)
        mat.append(row_vals)
    return mat


def build_stateless_strategy_backtest(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    as_of: str | None = None,
) -> StrategyBacktestResponse:
    """Execute pure Dev-only descriptive backtest without touching strategies or trials tables."""
    as_of_cutoff = validate_optional_iso_day(as_of, param_name="as_of")
    dev_scored_end, _ = _compute_dev_cutoff_from_bars(
        conn,
        spec,
        as_of=as_of_cutoff,
        oos_start=verify_core.FINAL_OOS_START,
    )
    eff_ev_cut = dev_scored_end if as_of_cutoff is None else min(as_of_cutoff, dev_scored_end)
    dev_bundle, _, surv = load_strategy_market_bundle(
        conn,
        spec,
        as_of=as_of_cutoff,
        max_bar_date_exclusive=verify_core.FINAL_OOS_START,
        event_cutoff=eff_ev_cut,
        require_event_ledger=False,
    )
    dev_vix = _load_dev_vix_series(conn, max_date_inclusive=eff_ev_cut)
    rep = sv.validate_strategy(
        spec,
        dev_bundle,
        mode="descriptive",
        oos_start=verify_core.FINAL_OOS_START,
        run_nulls=False,
        run_plateau=False,
        survivorship_unverified=surv,
        vix_series=dev_vix,
    )
    rb_enum = eng.RETURN_BASIS_ENUMS[spec.return_basis]
    return StrategyBacktestResponse(
        engine_version=rep.engine_version,
        protocol_version=rep.protocol_version,
        spec_hash=sp.format_sha256_prefixed(rep.spec_hash),
        hypothesis_family=rep.hypothesis_family,
        objective_enum=rep.objective_enum,
        return_basis=spec.return_basis,
        return_basis_enum=EnumItemModel(code=rb_enum.code, label=rb_enum.label),
        data_tier=rep.data_tier,
        survivorship_unverified=rep.survivorship_unverified,
        oos_start=rep.oos_start,
        dev_start=rep.dev_start,
        dev_end=rep.dev_end,
        n_sessions_dev=rep.n_sessions_dev,
        embargo_sessions=rep.embargo_sessions,
        verdict=rep.verdict,
        report=rep.to_dict(),
    )


def _parse_compare_ids(raw_ids: str) -> list[int]:
    tokens = [tok.strip() for tok in raw_ids.split(",") if tok.strip()]
    parsed: list[int] = []
    seen: set[int] = set()
    for tok in tokens:
        if not tok.isdigit():
            raise HTTPException(
                status_code=422, detail=f"ids 包含非法策略编号：{tok!r}（仅允许逗号分隔正整数）"
            )
        else:
            pass
        val = int(tok)
        if val < 1:
            raise HTTPException(status_code=422, detail=f"策略编号必须为正整数，收到 {val}")
        else:
            pass
        if val not in seen:
            seen.add(val)
            parsed.append(val)
        else:
            pass
    if len(parsed) < 2 or len(parsed) > 6:
        raise HTTPException(
            status_code=422,
            detail=f"对比策略数量必须在 2..6 个互异 ID 之间，收到 {len(parsed)} 个",
        )
    else:
        return parsed


def _build_compare_strategies(
    conn: sqlite3.Connection,
    *,
    ids_raw: str,
    split: TearsheetSplit,
) -> StrategyCompareResponse:
    strategy_ids = _parse_compare_ids(ids_raw)
    rows: list[sqlite3.Row] = []
    specs: list[sp.StrategySpec] = []
    for sid in strategy_ids:
        row = store.get_strategy(conn, sid)
        if row is None:
            raise HTTPException(status_code=404, detail=f"策略 #{sid} 不存在")
        else:
            pass
        try:
            spec = sp.parse_strategy_spec_json(str(row["definition_json"]))
        except (ValueError, sp.StrategySpecError) as exc:
            raise HTTPException(status_code=422, detail=f"策略 #{sid} 定义解析失败：{exc}") from exc
        rows.append(row)
        specs.append(spec)

    if split == "full_unsealed":
        chain_ok, _ = store.verify_strategy_trial_chain(conn)
        for row in rows:
            if not _strategy_is_promoted_verified(conn, row, chain_ok=chain_ok):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"策略 #{row['id']}（{row['key']} v{row['version']}）尚未通过 OOS 晋升，"
                        "禁止请求 split=full_unsealed；仅允许 split=dev_only"
                    ),
                )
            else:
                pass
    else:
        pass

    ctx = _StrategyReadContext()
    all_syms: list[str] = []
    need_divs = False
    need_us3m = False
    for spec in specs:
        all_syms.extend(sp.referenced_symbols(spec))
        if spec.return_basis == "total_return":
            need_divs = True
        else:
            pass
        if spec.execution.cash_yield == "US3M":
            need_us3m = True
        else:
            pass
    ctx.preload_symbols(conn, all_syms, need_dividends=need_divs, need_us3m=need_us3m)

    per_strat_maps: list[tuple[dict[str, float], dict[str, float], dict[str, float], set[str]]] = []
    for row, spec in zip(rows, specs, strict=True):
        try:
            if split == "dev_only":
                dev_end_date, _ = _compute_dev_cutoff_from_bars(
                    conn, spec, oos_start=verify_core.FINAL_OOS_START, ctx=ctx
                )
                bundle, _, _ = load_strategy_market_bundle(
                    conn,
                    spec,
                    as_of=dev_end_date,
                    max_bar_date_exclusive=verify_core.FINAL_OOS_START,
                    event_cutoff=dev_end_date,
                    require_event_ledger=False,
                    ctx=ctx,
                )
                bt = eng.run_strategy_backtest(spec, bundle, as_of=dev_end_date)
            else:
                bundle, _, _ = load_strategy_market_bundle(
                    conn,
                    spec,
                    as_of=None,
                    require_event_ledger=False,
                    ctx=ctx,
                )
                bt = eng.run_strategy_backtest(spec, bundle, as_of=None)
            if len(bt.days) < 3:
                raise ValueError("scored sessions < 1")
            else:
                pass
            mats = sv._build_market_matrices(spec, bundle, bt)
            wb = sv.compute_window_benchmarks(
                spec,
                bundle,
                mats,
                start_idx=2,
                end_idx=len(bt.days) - 1,
                include_uniform_tilt=False,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail=f"策略 #{row['id']} 回测执行失败：{exc}"
            ) from exc

        scored = bt.days[2:]
        r_b_map = {d.date: float(d.r_stage_b) for d in scored}
        r_bb_map = {scored[i].date: float(wb.r_b_bench_b[i]) for i in range(len(scored))}
        turn_map = {d.date: float(d.turnover) for d in scored}
        per_strat_maps.append((r_b_map, r_bb_map, turn_map, set(r_b_map.keys())))

    common_date_set = set.intersection(*(m[3] for m in per_strat_maps))
    common_dates = sorted(common_date_set)
    if len(common_dates) < 2:
        raise HTTPException(
            status_code=422,
            detail=f"所选策略重叠交易日不足（仅 {len(common_dates)} 日），无法对比",
        )
    else:
        pass

    n_common = len(common_dates)
    items: list[StrategyCompareItemModel] = []
    total_ret_series: list[list[float]] = []
    active_ret_series: list[list[float]] = []
    labels: list[str] = []

    for row, spec, (r_b_map, r_bb_map, turn_map, _) in zip(
        rows, specs, per_strat_maps, strict=True
    ):
        r_b_common = [r_b_map[d] for d in common_dates]
        r_bb_common = [r_bb_map[d] for d in common_dates]
        active_common = [r_b_common[i] - r_bb_common[i] for i in range(n_common)]
        turn_common = [turn_map[d] for d in common_dates]

        norm_eq_b, uw_dd_b = _normalized_equity_and_dd(r_b_common)
        cagr_b, ulcer_b, mdd_b_frac, _ = sv._curve_drawdown_ulcer_cagr(r_b_common)
        bench_b_cagr, _, _, _ = sv._curve_drawdown_ulcer_cagr(r_bb_common)
        active_cagr_pp = (
            _finite_float_or_none(cagr_b - bench_b_cagr)
            if (cagr_b is not None and bench_b_cagr is not None)
            else None
        )
        hac_res = sv.compute_hac_sharpe(active_common)
        ann_turn = float((sum(turn_common) / n_common) * 252.0)

        items.append(
            StrategyCompareItemModel(
                strategy_id=int(row["id"]),
                strategy_key=str(row["key"]),
                version=int(row["version"]),
                objective_enum=spec.objective_enum,
                normalized_equity_b=norm_eq_b,
                underwater_dd_b=uw_dd_b,
                cagr_b_pct=_finite_float_or_none(cagr_b),
                bench_b_cagr_pct=_finite_float_or_none(bench_b_cagr),
                active_cagr_pp=active_cagr_pp,
                hac_sharpe_b=_finite_float_or_none(hac_res.sr_ann),
                mdd_b_pct=float(mdd_b_frac * 100.0),
                ulcer_b_pct=_finite_float_or_none(ulcer_b),
                annualized_turnover=ann_turn,
            )
        )
        total_ret_series.append(r_b_common)
        active_ret_series.append(active_common)
        labels.append(f"{row['key']} v{row['version']}")

    return StrategyCompareResponse(
        split=split,
        common_start=common_dates[0],
        common_end=common_dates[-1],
        n_common_sessions=n_common,
        dates=common_dates,
        items=items,
        correlation_matrix=StrategyCompareCorrelationModel(
            labels=labels,
            strategy_ids=strategy_ids,
            total_return_corr=_pairwise_pearson_matrix(total_ret_series),
            active_return_corr=_pairwise_pearson_matrix(active_ret_series),
        ),
    )


def _parse_combine_ids(ids_raw: str) -> list[int]:
    parts = [p.strip() for p in ids_raw.split(",") if p.strip()]
    if len(parts) < pc.MIN_STRATEGIES or len(parts) > pc.MAX_STRATEGIES:
        raise HTTPException(
            status_code=422,
            detail=(
                f"组合合成需要 {pc.MIN_STRATEGIES}..{pc.MAX_STRATEGIES} 个策略 ID，"
                f"当前收到 {len(parts)} 个"
            ),
        )
    else:
        pass
    out: list[int] = []
    seen: set[int] = set()
    for p in parts:
        if not p.isdigit():
            raise HTTPException(status_code=422, detail=f"非法策略 ID：{p!r}")
        else:
            pass
        val = int(p)
        if val <= 0:
            raise HTTPException(status_code=422, detail=f"策略 ID 必须为正整数：{val}")
        else:
            pass
        if val in seen:
            raise HTTPException(status_code=422, detail=f"重复策略 ID：{val}")
        else:
            seen.add(val)
            out.append(val)
    return out


def _build_combine_strategies(
    conn: sqlite3.Connection,
    *,
    ids_raw: str,
    weighting: pc.WeightingMethod = "equal_weight",
    rebalance: pc.RebalanceFreq = "monthly",
    cov_window: int = pc.DEFAULT_COV_WINDOW,
    force_dev_only: bool = False,
) -> StrategyCombineResponse:
    """Combine 2..5 strategies on common overlap dates with strict 0-peek OOS enforcement.

    Forces `dev_only` (`< FINAL_OOS_START`) whenever ANY requested strategy is not
    `promoted_verified` (or if the ledger hash chain / upstream events fail verification),
    or when `force_dev_only=True` (e.g., `TB_AGENT_TOKEN` caller).
    """
    strategy_ids = _parse_combine_ids(ids_raw)
    rows: list[sqlite3.Row] = []
    specs: list[sp.StrategySpec] = []
    for sid in strategy_ids:
        row = store.get_strategy(conn, sid)
        if row is None:
            raise HTTPException(status_code=404, detail=f"策略 #{sid} 不存在")
        else:
            pass
        try:
            spec = sp.parse_strategy_spec_json(str(row["definition_json"]))
        except (ValueError, sp.StrategySpecError) as exc:
            raise HTTPException(status_code=422, detail=f"策略 #{sid} 定义解析失败：{exc}") from exc
        rows.append(row)
        specs.append(spec)

    chain_ok, _ = store.verify_strategy_trial_chain(conn)
    all_promoted_verified = True
    for row, spec in zip(rows, specs, strict=True):
        if not _strategy_is_promoted_verified(conn, row, chain_ok=chain_ok):
            all_promoted_verified = False
            break
        else:
            pass
        refs_ok, _ = _check_upstream_events_not_drifted(conn, spec)
        if not refs_ok:
            all_promoted_verified = False
            break
        else:
            pass

    eff_split: TearsheetSplit = (
        "full_unsealed" if (all_promoted_verified and not force_dev_only) else "dev_only"
    )

    ctx = _StrategyReadContext()
    all_syms: list[str] = []
    need_divs = False
    need_us3m = False
    for spec in specs:
        all_syms.extend(sp.referenced_symbols(spec))
        if spec.return_basis == "total_return":
            need_divs = True
        else:
            pass
        if spec.execution.cash_yield == "US3M":
            need_us3m = True
        else:
            pass
    ctx.preload_symbols(conn, all_syms, need_dividends=need_divs, need_us3m=need_us3m)

    key_counts: dict[str, int] = {}
    for row in rows:
        k = str(row["key"])
        key_counts[k] = key_counts.get(k, 0) + 1

    series_inputs: list[pc.StrategySeriesInput] = []
    defensive_syms: set[str] = set()
    for row, spec in zip(rows, specs, strict=True):
        try:
            if eff_split == "dev_only":
                dev_end_date, _ = _compute_dev_cutoff_from_bars(
                    conn, spec, oos_start=verify_core.FINAL_OOS_START, ctx=ctx
                )
                bundle, _, _ = load_strategy_market_bundle(
                    conn,
                    spec,
                    as_of=dev_end_date,
                    max_bar_date_exclusive=verify_core.FINAL_OOS_START,
                    event_cutoff=dev_end_date,
                    require_event_ledger=False,
                    ctx=ctx,
                )
                bt = sf.fast_run_strategy_backtest(spec, bundle, as_of=dev_end_date)
            else:
                bundle, _, _ = load_strategy_market_bundle(
                    conn,
                    spec,
                    as_of=None,
                    require_event_ledger=False,
                    ctx=ctx,
                )
                bt = sf.fast_run_strategy_backtest(spec, bundle, as_of=None)
            if len(bt.days) < 3:
                raise ValueError("scored sessions < 1")
            else:
                pass
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail=f"策略 #{row['id']} 回测执行失败：{exc}"
            ) from exc

        scored = bt.days[2:]
        dates_s = [d.date for d in scored]
        rets_s = [float(d.r_stage_b) for d in scored]
        exps_s = [
            min(
                1.0,
                max(
                    0.0, math.fsum(max(0.0, float(d.close_weights.get(s, 0.0))) for s in bt.symbols)
                ),
            )
            for d in scored
        ]
        last_dec = bt.days[-1].decision
        tw_map: dict[str, float] = {
            s: float(w) for s, w in last_dec.target_weights.items() if float(w) > 1e-12
        }
        if (
            last_dec.defensive_allocation is not None
            and float(last_dec.defensive_allocation.weight) > 1e-12
        ):
            dsym = last_dec.defensive_allocation.symbol
            defensive_syms.add(dsym)
            tw_map[dsym] = tw_map.get(dsym, 0.0) + float(last_dec.defensive_allocation.weight)
        else:
            pass
        te_val = max(0.0, float(last_dec.sleeve_exposure))
        raw_key = str(row["key"])
        eff_key = f"{raw_key}_v{row['version']}" if key_counts.get(raw_key, 0) > 1 else raw_key
        eff_name = spec.name.strip() if spec.name and spec.name.strip() else eff_key
        series_inputs.append(
            pc.StrategySeriesInput(
                strategy_id=int(row["id"]),
                key=eff_key,
                name=eff_name,
                dates=dates_s,
                daily_returns=rets_s,
                daily_exposures=exps_s,
                target_weights=tw_map,
                target_exposure=te_val,
            )
        )

    try:
        res = pc.combine_strategies(
            series_inputs,
            weighting=weighting,
            rebalance=rebalance,
            cov_window=cov_window,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"组合合成失败：{exc}") from exc

    raw = res.to_dict()
    comb_sym_w = raw["combined_symbol_weights"]
    def_bond_w = round(
        math.fsum(float(w) for sym, w in comb_sym_w.items() if sym in defensive_syms),
        6,
    )
    risky_exp = round(
        math.fsum(float(w) for sym, w in comb_sym_w.items() if sym not in defensive_syms),
        6,
    )
    return StrategyCombineResponse(
        version=raw["version"],
        split=eff_split,
        oos_start=verify_core.FINAL_OOS_START,
        all_promoted_verified=all_promoted_verified,
        weighting=res.weighting,
        rebalance=res.rebalance,
        cov_window=res.cov_window,
        n_common_sessions=res.n_common_sessions,
        common_start=res.common_start,
        common_end=res.common_end,
        strategies=[CombineStrategyIdentityModel(**s) for s in raw["strategies"]],
        dates=raw["dates"],
        combined_returns=raw["combined_returns"],
        combined_exposures=raw["combined_exposures"],
        weights_history=raw["weights_history"],
        combined_equity=raw["combined_equity"],
        combined_drawdown_pct=raw["combined_drawdown_pct"],
        individual_equities=raw["individual_equities"],
        individual_drawdowns_pct=raw["individual_drawdowns_pct"],
        combined_metrics=CombinePortfolioMetricsModel(**raw["combined_metrics"]),
        individual_metrics={
            k: CombinePortfolioMetricsModel(**v) for k, v in raw["individual_metrics"].items()
        },
        delta_vs_best_single_dd_pp=raw["delta_vs_best_single_dd_pp"],
        delta_vs_avg_sharpe=raw["delta_vs_avg_sharpe"],
        latest_weights=raw["latest_weights"],
        risk_contributions_pct=raw["risk_contributions_pct"],
        correlation_matrix=CombineCorrelationMatrixModel(**raw["correlation_matrix"]),
        diversification=CombineDiversificationModel(**raw["diversification"]),
        combined_target_exposure=raw["combined_target_exposure"],
        combined_symbol_weights=comb_sym_w,
        cash_weight=raw["cash_weight"],
        risky_exposure=risky_exp,
        defensive_bond_weight=def_bond_w,
    )


def _build_strategy_tearsheet(
    conn: sqlite3.Connection,
    strategy_id: int,
    *,
    split: TearsheetSplit,
    freq: TearsheetFreq,
) -> StrategyTearsheetResponse:
    row = store.get_strategy(conn, strategy_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
    else:
        pass
    try:
        spec = sp.parse_strategy_spec_json(str(row["definition_json"]))
    except (ValueError, sp.StrategySpecError) as exc:
        raise HTTPException(status_code=422, detail=f"策略定义解析失败：{exc}") from exc

    if split == "full_unsealed":
        if not _strategy_is_promoted_verified(conn, row):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"策略 #{strategy_id} 尚未通过 OOS 晋升并持有有效 promotable 账本记录，"
                    "禁止请求 split=full_unsealed；仅允许 split=dev_only"
                ),
            )
        else:
            pass
    else:
        pass

    ctx = _StrategyReadContext()
    preload_syms = list(sp.referenced_symbols(spec))
    if "SPY" not in preload_syms:
        preload_syms.append("SPY")
    else:
        pass
    ctx.preload_symbols(
        conn,
        preload_syms,
        need_dividends=(spec.return_basis == "total_return"),
        need_us3m=(spec.execution.cash_yield == "US3M"),
    )

    try:
        dev_end_date, _ = _compute_dev_cutoff_from_bars(
            conn, spec, oos_start=verify_core.FINAL_OOS_START, ctx=ctx
        )
    except ValueError as exc:
        if split == "dev_only":
            raise HTTPException(status_code=422, detail=f"Dev 区间数据不足：{exc}") from exc
        else:
            dev_end_date = ""

    try:
        if split == "dev_only":
            bundle, _, _ = load_strategy_market_bundle(
                conn,
                spec,
                as_of=dev_end_date,
                max_bar_date_exclusive=verify_core.FINAL_OOS_START,
                event_cutoff=dev_end_date,
                require_event_ledger=False,
                ctx=ctx,
            )
            bt = eng.run_strategy_backtest(spec, bundle, as_of=dev_end_date)
        else:
            bundle, _, _ = load_strategy_market_bundle(
                conn,
                spec,
                as_of=None,
                require_event_ledger=False,
                ctx=ctx,
            )
            bt = eng.run_strategy_backtest(spec, bundle, as_of=None)
        if len(bt.days) < 3:
            raise ValueError("insufficient_scored_sessions: fewer than 1 scored session")
        else:
            pass
        mats = sv._build_market_matrices(spec, bundle, bt)
        wb = sv.compute_window_benchmarks(
            spec,
            bundle,
            mats,
            start_idx=2,
            end_idx=len(bt.days) - 1,
            include_uniform_tilt=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"策略回测执行失败：{exc}") from exc

    scored_days = bt.days[2:]
    syms = list(bt.symbols)
    def_sym = spec.execution.defensive_asset
    acct_syms = [*syms, def_sym] if def_sym is not None else list(syms)
    dates_daily = [d.date for d in scored_days]
    r_a_list = [float(d.r_stage_a) for d in scored_days]
    r_b_list = [float(d.r_stage_b) for d in scored_days]
    r_bench_a_list = [float(v) for v in wb.r_b_bench_a]
    r_bench_b_list = [float(v) for v in wb.r_b_bench_b]

    eq_a_daily, _ = _normalized_equity_and_dd(r_a_list)
    eq_b_daily, dd_b_daily = _normalized_equity_and_dd(r_b_list)
    eq_ba_daily, _ = _normalized_equity_and_dd(r_bench_a_list)
    eq_bb_daily, dd_bb_daily = _normalized_equity_and_dd(r_bench_b_list)

    weights_daily: dict[str, list[float]] = {s: [] for s in acct_syms}
    weights_daily["CASH"] = []
    exposure_daily: list[float] = []
    for d in scored_days:
        risky_sum = 0.0
        acct_sum = 0.0
        for s in acct_syms:
            w_val = max(0.0, float(d.close_weights.get(s, 0.0)))
            weights_daily[s].append(w_val)
            acct_sum += w_val
            if s != def_sym:
                risky_sum += w_val
            else:
                pass
        exposure_daily.append(min(1.0, max(0.0, risky_sum)))
        weights_daily["CASH"].append(max(0.0, 1.0 - min(1.0, max(0.0, acct_sum))))

    r_b_arr = np.asarray(r_b_list, dtype=np.float64)
    r_bb_arr = np.asarray(r_bench_b_list, dtype=np.float64)
    r_mkt_arr = _load_market_beta_returns(conn, bundle, bt, split=split, ctx=ctx)

    roll_sharpe_daily = _rolling_active_sharpe(r_b_arr, r_bb_arr, window=252)
    roll_vol_daily = _rolling_ann_vol(r_b_arr, window=63)
    roll_vol_bb_daily = _rolling_ann_vol(r_bb_arr, window=63)
    roll_beta_daily = _rolling_ols_beta(r_b_arr, r_mkt_arr, window=252)
    roll_active_cagr_daily = _rolling_active_cagr_pp(r_b_arr, r_bb_arr, window=252)

    # Compute full-resolution analytical tables BEFORE any weekly series downsampling.
    span_start = dates_daily[0]
    span_end = dates_daily[-1]
    crisis_windows: list[TearsheetCrisisWindowModel] = []
    for c_key, c_start, c_end in sv.STRATEGY_CRISIS_ANATOMY_WINDOWS:
        if c_end >= span_start and c_start <= span_end:
            crisis_windows.append(
                TearsheetCrisisWindowModel(
                    key=c_key,
                    label=_CRISIS_WINDOW_LABELS.get(c_key, c_key),
                    start=max(c_start, span_start),
                    end=min(c_end, span_end),
                )
            )
        else:
            pass

    calendar_returns = _build_calendar_returns(dates_daily, r_b_list, r_bench_b_list)
    top_drawdowns = _build_top_drawdowns(dates_daily, r_b_list, top_n=5)
    blotter, blotter_total, leg_attribution = _build_blotter_and_leg_attribution(
        spec, bundle, bt, weights_daily
    )

    if freq == "weekly":
        idx_keep = _weekly_sample_indices(dates_daily)
        dates_out = [dates_daily[i] for i in idx_keep]
        eq_a_out = [eq_a_daily[i] for i in idx_keep]
        eq_b_out = [eq_b_daily[i] for i in idx_keep]
        eq_ba_out = [eq_ba_daily[i] for i in idx_keep]
        eq_bb_out = [eq_bb_daily[i] for i in idx_keep]
        dd_b_out = [dd_b_daily[i] for i in idx_keep]
        dd_bb_out = [dd_bb_daily[i] for i in idx_keep]
        exp_out = [exposure_daily[i] for i in idx_keep]
        weights_out = {k: [vals[i] for i in idx_keep] for k, vals in weights_daily.items()}
        roll_sharpe_out = [roll_sharpe_daily[i] for i in idx_keep]
        roll_vol_out = [roll_vol_daily[i] for i in idx_keep]
        roll_vol_bb_out = [roll_vol_bb_daily[i] for i in idx_keep]
        roll_beta_out = [roll_beta_daily[i] for i in idx_keep]
        roll_active_cagr_out = [roll_active_cagr_daily[i] for i in idx_keep]
    else:
        dates_out = dates_daily
        eq_a_out = eq_a_daily
        eq_b_out = eq_b_daily
        eq_ba_out = eq_ba_daily
        eq_bb_out = eq_bb_daily
        dd_b_out = dd_b_daily
        dd_bb_out = dd_bb_daily
        exp_out = exposure_daily
        weights_out = weights_daily
        roll_sharpe_out = roll_sharpe_daily
        roll_vol_out = roll_vol_daily
        roll_vol_bb_out = roll_vol_bb_daily
        roll_beta_out = roll_beta_daily
        roll_active_cagr_out = roll_active_cagr_daily

    return StrategyTearsheetResponse(
        strategy_id=int(row["id"]),
        strategy_key=str(row["key"]),
        version=int(row["version"]),
        engine_version=bt.engine_version,
        protocol_version=bt.protocol_version,
        split=split,
        freq=freq,
        oos_start=verify_core.FINAL_OOS_START,
        dev_end_date=dev_end_date,
        symbols=syms,
        series=TearsheetSeriesModel(
            dates=dates_out,
            equity_a=eq_a_out,
            equity_b=eq_b_out,
            equity_bench_a=eq_ba_out,
            equity_bench_b=eq_bb_out,
            underwater_dd_b=dd_b_out,
            underwater_dd_bench_b=dd_bb_out,
            exposure=exp_out,
            weights_by_symbol=weights_out,
            rolling_252d_sharpe=roll_sharpe_out,
            rolling_63d_vol=roll_vol_out,
            rolling_63d_vol_bench_b=roll_vol_bb_out,
            rolling_252d_beta_spy=roll_beta_out,
            rolling_252d_active_cagr=roll_active_cagr_out,
        ),
        crisis_windows=crisis_windows,
        calendar_returns=calendar_returns,
        top_drawdowns=top_drawdowns,
        blotter=blotter,
        blotter_total_events=blotter_total,
        leg_attribution=leg_attribution,
    )
