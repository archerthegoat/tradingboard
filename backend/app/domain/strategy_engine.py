"""Single-engine pure-Python strategy FSM, stops, sizing, and Reality Gap (v3.3-p2a).

Strictly pure Python (standard library + sibling `app.domain.*` only, zero I/O, zero Pydantic,
zero `pandas`/`numpy`, zero `adjclose`, `BARE_IF_LIMIT = 0`).

Hard invariants (docs/modules/strategies.md §3.2, §3.3, §5.2):
- Single-engine identical `w_t`: Stage A (frictionless) and Stage B (arithmetic friction) run
  through `total_return.advance_session` on the exact same `target_weights` sequence.
- Stage-A-only stops: `fixed_dd_stop` tracks episode-scoped Stage A equity peak ONLY and never
  reads Stage B equity or returns; `atr_trail` operates per-leg on raw split-adjusted prices
  with ex-dividend HWM adjustment `hwm <- hwm - D_t` and close-based trigger against published
  `L_{t-1} - D_t`.
- Clip cap + post-sizing stop/cooldown mask: clipping at `max_single_weight` leaves excess in
  cash (no water-filling), so clipping and stop masking commute cleanly.
- Honest two-table Reality Gap: exact arithmetic drag table (open residual `<= 1e-12`) +
  compounded attribution table using fixed cost-rate shares `s_k = rate_k / one_way_rate`, plus
  closed-form break-even friction multiplier `m* = a / b` and fixed-grid drawdown scan.
- Two engine modes: `run_strategy_backtest` (fail-closed `ValueError` on missing data) and
  `evaluate_strategy_signal` (typed `complete=False` with closed `missing_reasons`, byte-identical
  to the final row of truncated replay when `complete=True`).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Literal

from app.domain import calendar as cal
from app.domain import strategy_primitives as prim
from app.domain import strategy_spec as sp
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain.bars import Bar

DRAWDOWN_BREAKEVEN_GRID: tuple[float, ...] = tuple(round(i * 0.25, 2) for i in range(17))
REALITY_GAP_RESIDUAL_TOLERANCE = 1e-12


@dataclass(frozen=True)
class EnumItem:
    """Closed `{code, label}` descriptor matching `target_exposure/1` JSON Schema."""

    code: str
    label: str


RETURN_BASIS_ENUMS: Mapping[tr.ReturnBasis, EnumItem] = {
    "total_return": EnumItem("total_return", "全收益（含分红）"),
    "price_return_only": EnumItem("price_return_only", "仅价格收益（不含分红）"),
}
PRICE_BASIS_SPLIT_ADJ_DIV_UNADJ = EnumItem("split_adj_div_unadj", "拆股复权原始交易价（不含分红）")

LEG_STATE_ENUMS: Mapping[str, EnumItem] = {
    "active_full": EnumItem("active_full", "满额持仓"),
    "active_reduced": EnumItem("active_reduced", "降档持仓"),
    "flat_signal_off": EnumItem("flat_signal_off", "信号空仓"),
    "flat_filtered_out": EnumItem("flat_filtered_out", "选股过滤空仓"),
    "flat_stopped_atr": EnumItem("flat_stopped_atr", "ATR 追踪止损空仓"),
    "flat_stopped_dd": EnumItem("flat_stopped_dd", "组合回撤止损空仓"),
}

REASON_CODE_ENUMS: Mapping[str, EnumItem] = {
    "regime_signal_on": EnumItem("regime_signal_on", "状态信号开启"),
    "regime_signal_off": EnumItem("regime_signal_off", "状态信号关闭"),
    "regime_ladder_step": EnumItem("regime_ladder_step", "状态阶梯降档"),
    "hysteresis_persist_hold": EnumItem("hysteresis_persist_hold", "确认期防抖保持"),
    "hysteresis_min_hold": EnumItem("hysteresis_min_hold", "最短持有期锁定"),
    "selection_passed": EnumItem("selection_passed", "单腿准入通过"),
    "selection_filtered": EnumItem("selection_filtered", "单腿过滤剔除"),
    "selection_top_k_excluded": EnumItem("selection_top_k_excluded", "相对强度排名未入选"),
    "selection_buffer_retained": EnumItem("selection_buffer_retained", "排名缓冲区保留持仓"),
    "sizing_clipped": EnumItem("sizing_clipped", "单标的权重上限截断"),
    "atr_trail_stopped": EnumItem("atr_trail_stopped", "触发单腿 ATR 追踪止损"),
    "atr_trail_cooldown": EnumItem("atr_trail_cooldown", "单腿 ATR 止损冷却中"),
    "fixed_dd_stopped": EnumItem("fixed_dd_stopped", "触发组合 Stage A 回撤止损"),
    "fixed_dd_cooldown": EnumItem("fixed_dd_cooldown", "组合回撤止损冷却中"),
    "event_ref_active": EnumItem("event_ref_active", "上游事件窗生效"),
    "rebalance_cadence_hold": EnumItem("rebalance_cadence_hold", "非再平衡日维持目标权重"),
    "rebalance_band_hold": EnumItem("rebalance_band_hold", "权重变动低于再平衡阈值维持"),
}

MISSING_REASON_ENUMS: Mapping[str, EnumItem] = {
    "missing_symbol_bars": EnumItem("missing_symbol_bars", "缺少标的日线行情"),
    "missing_benchmark_bars": EnumItem("missing_benchmark_bars", "缺少基准日线行情"),
    "non_aligned_symbol_dates": EnumItem("non_aligned_symbol_dates", "多标的交易日历不对齐"),
    "insufficient_warmup": EnumItem("insufficient_warmup", "历史交易日不足原语预热窗口"),
    "missing_dividend_coverage": EnumItem("missing_dividend_coverage", "缺少覆盖全区间的分红核验"),
    "unmatched_dividend_ex_date": EnumItem("unmatched_dividend_ex_date", "存在无对应日线的除息日"),
    "missing_real_open": EnumItem("missing_real_open", "缺少真实开盘价（平棒）"),
    "atr_requires_real_range": EnumItem("atr_requires_real_range", "ATR 需要真实日内振幅"),
    "missing_us3m_fixing": EnumItem("missing_us3m_fixing", "缺少或过期的 US3M 定盘利率"),
    "missing_event_timeline": EnumItem("missing_event_timeline", "缺少上游事件时间线"),
    "missing_event_metadata": EnumItem("missing_event_metadata", "缺少上游事件正交元数据"),
    "missing_macro_series": EnumItem("missing_macro_series", "缺少宏观序列数据"),
    "collinear_event_in_vote": EnumItem("collinear_event_in_vote", "投票组合中存在共线事件"),
    "missing_signal_value": EnumItem("missing_signal_value", "评估窗口内存在缺失信号值"),
    "no_overlapping_sessions": EnumItem("no_overlapping_sessions", "标的之间无重叠交易日"),
    "invalid_bar_data": EnumItem("invalid_bar_data", "行情或分红数据非法（非正/无序）"),
    "accounting_error": EnumItem("accounting_error", "收益核算或定容数值异常"),
}


@dataclass(frozen=True)
class MarketDataBundle:
    """Pure in-memory market, dividend, US3M, and event inputs for strategy evaluation."""

    bars_by_symbol: Mapping[str, Sequence[Bar]]
    dividends_by_symbol: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    coverage_by_symbol: Mapping[str, tr.DividendCoverageWindow | None] = field(default_factory=dict)
    us3m_fixings: Sequence[tuple[str, float]] = ()
    event_timelines: Mapping[str, Mapping[str, str | None]] = field(default_factory=dict)
    event_metadata: Mapping[str, sp.EventOrthogonalityMeta] = field(default_factory=dict)
    symbol_data_tiers: Mapping[str, tr.DataTier] = field(default_factory=dict)
    macro_series: Mapping[str, Sequence[tuple[str, float]]] = field(default_factory=dict)
    macro_avail_rules: Mapping[str, cal.AvailRule] = field(default_factory=dict)
    macro_cadences: Mapping[str, Literal["daily", "weekly", "monthly"]] = field(
        default_factory=dict
    )

    def truncate_as_of(self, as_of: str) -> MarketDataBundle:
        """Physically truncate every time series in this bundle strictly to `<= as_of`."""
        bars_cut = {
            sym: tuple(b for b in bars if b.date <= as_of)
            for sym, bars in self.bars_by_symbol.items()
        }
        divs_cut = {
            sym: {d: v for d, v in dmap.items() if d <= as_of}
            for sym, dmap in self.dividends_by_symbol.items()
        }
        cov_cut: dict[str, tr.DividendCoverageWindow | None] = {}
        for sym, cov in self.coverage_by_symbol.items():
            if cov is None or cov.synced_from > as_of:
                cov_cut[sym] = None
            else:
                cov_cut[sym] = tr.DividendCoverageWindow(
                    synced_from=cov.synced_from,
                    synced_to=min(cov.synced_to, as_of),
                )
        us3m_cut = tuple((d, r) for d, r in self.us3m_fixings if d <= as_of)
        ev_cut = {
            ek: {d: st for d, st in tmap.items() if d <= as_of}
            for ek, tmap in self.event_timelines.items()
        }
        macro_cut: dict[str, tuple[tuple[str, float], ...]] = {}
        for mk, pts in self.macro_series.items():
            rule = self.macro_avail_rules.get(mk, sp.MACRO_SERIES_DEFAULT_AVAIL_RULES.get(mk, "t1"))
            macro_cut[mk] = tuple(
                (obs_d, float(val))
                for obs_d, val in pts
                if obs_d <= as_of and cal.available_on(obs_d, rule) <= as_of
            )
        return MarketDataBundle(
            bars_by_symbol=bars_cut,
            dividends_by_symbol=divs_cut,
            coverage_by_symbol=cov_cut,
            us3m_fixings=us3m_cut,
            event_timelines=ev_cut,
            event_metadata=dict(self.event_metadata),
            symbol_data_tiers=dict(self.symbol_data_tiers),
            macro_series=macro_cut,
            macro_avail_rules=dict(self.macro_avail_rules),
            macro_cadences=dict(self.macro_cadences),
        )

    def fingerprint_payload(
        self,
        spec: sp.StrategySpec,
        *,
        anchor_date: str,
        end_date: str,
    ) -> dict[str, Any]:
        """Deterministic canonical payload covering every input consumed up to `end_date`."""
        req_syms = sp.referenced_symbols(spec)
        req_events = sp.referenced_event_keys(spec)
        bars_part: dict[str, list[list[Any]]] = {}
        divs_part: dict[str, list[list[Any]]] = {}
        cov_part: dict[str, list[str] | None] = {}

        for sym in req_syms:
            sym_bars = [
                [b.date, b.open, b.high, b.low, b.close]
                for b in self.bars_by_symbol.get(sym, ())
                if anchor_date <= b.date <= end_date
            ]
            bars_part[sym] = sym_bars
            if spec.return_basis == "total_return":
                dmap = self.dividends_by_symbol.get(sym, {})
                divs_part[sym] = [
                    [d, float(v)] for d, v in sorted(dmap.items()) if anchor_date <= d <= end_date
                ]
                cov = self.coverage_by_symbol.get(sym)
                if cov is not None:
                    cov_part[sym] = [cov.synced_from, min(cov.synced_to, end_date)]
                else:
                    cov_part[sym] = None
            else:
                divs_part[sym] = []
                cov_part[sym] = None

        us3m_part = (
            [[d, float(r)] for d, r in sorted(self.us3m_fixings) if d <= end_date]
            if spec.execution.cash_yield == "US3M"
            else []
        )
        ev_part = {
            ek: [
                [d, st]
                for d, st in sorted(self.event_timelines.get(ek, {}).items())
                if anchor_date <= d <= end_date
            ]
            for ek in req_events
        }
        ev_meta_part: dict[str, dict[str, Any] | None] = {}
        for ek in req_events:
            meta = self.event_metadata.get(ek)
            if meta is not None:
                ev_meta_part[ek] = {
                    "category": meta.category,
                    "hypothesis_family": meta.hypothesis_family,
                    "reading_roots": sorted(meta.reading_roots),
                }
            else:
                ev_meta_part[ek] = None
        tier_syms = (
            (*spec.universe.symbols, spec.execution.defensive_asset)
            if spec.execution.defensive_asset is not None
            else spec.universe.symbols
        )
        tiers_part = {sym: self.symbol_data_tiers.get(sym, "tradeable_etf") for sym in tier_syms}
        payload: dict[str, Any] = {
            "anchor_date": anchor_date,
            "end_date": end_date,
            "return_basis": spec.return_basis,
            "cash_yield": spec.execution.cash_yield,
            "bars": bars_part,
            "dividends": divs_part,
            "coverage": cov_part,
            "us3m_fixings": us3m_part,
            "event_timelines": ev_part,
            "event_metadata": ev_meta_part,
            "symbol_data_tiers": tiers_part,
        }
        req_macro = sp.referenced_macro_series(spec)
        if req_macro:
            macro_part: dict[str, list[list[Any]]] = {}
            macro_rules_part: dict[str, str] = {}
            for mk in req_macro:
                rule = self.macro_avail_rules.get(
                    mk, sp.MACRO_SERIES_DEFAULT_AVAIL_RULES.get(mk, "t1")
                )
                macro_rules_part[mk] = rule
                pts = self.macro_series.get(mk, ())
                macro_part[mk] = [
                    [obs_d, float(val)]
                    for obs_d, val in sorted(pts)
                    if obs_d <= end_date and cal.available_on(obs_d, rule) <= end_date
                ]
            payload["macro_series"] = macro_part
            payload["macro_avail_rules"] = macro_rules_part
        else:
            pass
        return payload

    def compute_data_hash(
        self,
        spec: sp.StrategySpec,
        *,
        anchor_date: str,
        end_date: str,
    ) -> str:
        """Bare 64-char SHA-256 hex digest covering all inputs through `end_date`."""
        return verify_core.canonical_spec_hash(
            self.fingerprint_payload(spec, anchor_date=anchor_date, end_date=end_date)
        )


@dataclass(frozen=True)
class ReferenceStop:
    """Per-leg raw-price `atr_trail` reference stop matching `target_exposure/1` §5.2."""

    type: Literal["atr_trail"]
    level_raw: float
    hwm_raw: float
    trigger_basis: Literal["close"]
    price_basis_enum: EnumItem
    valid_for_session: str
    atr_value: float
    atr_window: int
    k_atr: float


@dataclass(frozen=True)
class LegDecisionRecord:
    """Single-leg decision record carrying every `target_exposure/1` leg field."""

    symbol: str
    weight: float
    prev_weight: float | None
    state: EnumItem
    reason_codes: tuple[EnumItem, ...]
    reference_stop: ReferenceStop | None


@dataclass(frozen=True)
class DefensiveAllocationRecord:
    """Residual defensive-asset allocation (`1 - sleeve_exposure`) when `defensive_asset` is set."""

    symbol: str
    weight: float
    prev_weight: float | None


@dataclass(frozen=True)
class SessionDecisionRecord:
    """Complete per-session decision record emitted at close of `data_as_of` for next session."""

    data_as_of: str
    signal_for_session: str
    sleeve_exposure: float
    prev_sleeve_exposure: float | None
    target_weights: Mapping[str, float]
    legs: tuple[LegDecisionRecord, ...]
    defensive_allocation: DefensiveAllocationRecord | None = None


@dataclass(frozen=True)
class DailyStrategyRecord:
    """Combined per-session accounting + decision output (exposes `unit_cost` for p2b)."""

    date: str
    r_stage_a: float
    unit_cost: float
    r_stage_b: float
    turnover: float
    cost_commission: float
    cost_spread: float
    cost_slippage: float
    cash_accrual: float
    equity_a: float
    equity_b: float
    close_weights: Mapping[str, float]
    drifted_rebalance_weights: Mapping[str, float]
    decision: SessionDecisionRecord


@dataclass(frozen=True)
class RealityGapArithmeticTable:
    """Exact additive daily/annualized arithmetic drag table (residual reported openly)."""

    n_return_sessions: int
    sum_r_a: float
    sum_r_b: float
    sum_cost_commission: float
    sum_cost_spread: float
    sum_cost_slippage: float
    sum_cost_total: float
    mean_daily_a: float
    mean_daily_b: float
    ann_252_a: float
    ann_252_b: float
    ann_252_commission: float
    ann_252_spread: float
    ann_252_slippage: float
    arithmetic_residual: float


@dataclass(frozen=True)
class RealityGapCompoundedTable:
    """Compounded equity/CAGR gap attributed strictly by fixed cost-rate shares `s_k`."""

    attribution_convention: Literal["fixed_cost_rate_shares"]
    final_equity_a: float
    final_equity_b: float
    total_return_a: float
    total_return_b: float
    cagr_a: float | None
    cagr_b: float | None
    log_gap: float
    total_return_gap: float
    share_commission: float
    share_spread: float
    share_slippage: float
    log_gap_commission: float
    log_gap_spread: float
    log_gap_slippage: float
    return_gap_commission: float
    return_gap_spread: float
    return_gap_slippage: float


@dataclass(frozen=True)
class RealityGapReport:
    """Two-table honest Reality Gap report (arithmetic exactness + compounded attribution)."""

    arithmetic: RealityGapArithmeticTable
    compounded: RealityGapCompoundedTable
    annualized_turnover: float
    total_turnover: float


@dataclass(frozen=True)
class BreakEvenFrictionResult:
    """Closed-form break-even friction multiplier `m* = a / b` for linear Stage B drag."""

    status: Literal["finite", "unbounded_non_positive_net_cost", "non_positive_stage_a_edge"]
    multiplier: float | None
    stage_a_mean_active: float
    mean_net_unit_cost: float


@dataclass(frozen=True)
class DrawdownBreakEvenGridResult:
    """Fixed-grid (`0.0..4.0` step `0.25`) Martin-ratio break-even lower bound for `drawdown`."""

    grid_multipliers: tuple[float, ...]
    passing_flags: tuple[bool, ...]
    lower_bound_multiplier: float
    first_failing_multiplier: float | None


@dataclass(frozen=True)
class StrategyBacktestResult:
    """Full deterministic backtest output from the single Stage A/B engine."""

    engine_version: str
    protocol_version: str
    spec_hash: str
    data_hash: str
    anchor_date: str
    eval_start_date: str
    eval_end_date: str
    fill_convention: tr.FillConvention
    cash_yield: tr.CashYieldMode
    return_basis: tr.ReturnBasis
    return_basis_enum: EnumItem
    exposure_is_discrete_ladder: bool
    symbols: tuple[str, ...]
    symbol_data_tiers: Mapping[str, tr.DataTier]
    collinear_warnings: tuple[sp.CollinearEventWarning, ...]
    days: tuple[DailyStrategyRecord, ...]
    reality_gap: RealityGapReport


@dataclass(frozen=True)
class StrategySignalSnapshot:
    """Stateless point-in-time decision snapshot ready for `target_exposure/1` serialization."""

    engine_version: str
    protocol_version: str
    spec_hash: str
    data_hash: str | None
    return_basis: tr.ReturnBasis
    return_basis_enum: EnumItem
    data_as_of: str | None
    signal_for_session: str | None
    signal_basis: Literal["close"]
    fill_convention: tr.FillConvention
    complete: bool
    missing_reasons: tuple[EnumItem, ...]
    sleeve_exposure: float | None
    prev_sleeve_exposure: float | None
    legs: tuple[LegDecisionRecord, ...]
    collinear_warnings: tuple[sp.CollinearEventWarning, ...]
    defensive_allocation: DefensiveAllocationRecord | None = None


class HysteresisFSM:
    """Generic debounce (`persist_days`) + minimum hold (`min_hold_days`) exposure state machine.

    - Commits a level change only after `persist_days` consecutive sessions agree (counting `t`).
    - Blocks non-stop changes while `t - last_change_k < min_hold_days`, while keeping the
      persist counter counting so the change fires on the exact session `min_hold_days` expires.
    - Stops never mutate this state machine.
    """

    def __init__(self, persist_days: int, min_hold_days: int) -> None:
        self._persist_days = persist_days
        self._min_hold_days = min_hold_days
        self._committed: float | None = None
        self._last_change_k: int = 0
        self._pending: float | None = None
        self._pending_count: int = 0

    def step(self, k: int, candidate: float) -> tuple[float, tuple[str, ...]]:
        if self._committed is None:
            self._committed = candidate
            self._last_change_k = k
            return candidate, ()
        else:
            pass

        if candidate == self._committed:
            self._pending = None
            self._pending_count = 0
            return self._committed, ()
        else:
            if candidate == self._pending:
                self._pending_count += 1
            else:
                self._pending = candidate
                self._pending_count = 1

            if self._pending_count < self._persist_days:
                return self._committed, ("hysteresis_persist_hold",)
            elif k - self._last_change_k < self._min_hold_days:
                return self._committed, ("hysteresis_min_hold",)
            else:
                self._committed = candidate
                self._last_change_k = k
                self._pending = None
                self._pending_count = 0
                return self._committed, ()


@dataclass
class _StopTracker:
    """Mutable internal stop state — NEVER observes Stage B equity or returns."""

    mode: sp.StopMode
    cooldown_days: int
    k_atr: float | None
    dd_threshold_frac: float | None
    leg_hwm: dict[str, float | None]
    leg_stop_level: dict[str, float | None]
    leg_cooldown_until: dict[str, int | None]
    sleeve_episode_peak_a: float | None = None
    sleeve_cooldown_until: int | None = None


def _update_stops_before_signals(
    tracker: _StopTracker,
    *,
    k: int,
    cur_d: str,
    symbols: tuple[str, ...],
    prev_targets: Mapping[str, float],
    cur_equity_a: float,
    cur_bars: Mapping[str, Bar],
    cur_divs: Mapping[str, float],
    cur_atrs: Mapping[str, float | None],
) -> tuple[set[str], bool]:
    """Step 2: update armed stops using ONLY raw prices / ATR or Stage A equity.

    Returns `(stopped_today_legs, sleeve_stopped_today)`.
    """
    stopped_today_legs: set[str] = set()
    sleeve_stopped_today = False
    if k == 0 or tracker.mode == "none":
        return stopped_today_legs, sleeve_stopped_today
    else:
        pass

    if tracker.mode == "atr_trail":
        k_atr = float(tracker.k_atr or 0.0)
        for sym in symbols:
            if prev_targets.get(sym, 0.0) <= 0.0:
                continue
            else:
                pass
            hwm_prev = tracker.leg_hwm.get(sym)
            lvl_prev = tracker.leg_stop_level.get(sym)
            if hwm_prev is None:
                continue
            else:
                pass
            div_t = cur_divs.get(sym, 0.0)
            hwm_adj = tr.adjust_high_water_mark_for_dividend(hwm_prev, div_t)
            cur_close = cur_bars[sym].close
            if lvl_prev is not None and cur_close < lvl_prev - div_t:
                stopped_today_legs.add(sym)
                tracker.leg_hwm[sym] = None
                tracker.leg_stop_level[sym] = None
                tracker.leg_cooldown_until[sym] = k + tracker.cooldown_days
            else:
                new_hwm = max(hwm_adj, cur_close)
                atr_v = cur_atrs.get(sym)
                if atr_v is not None and math.isfinite(atr_v) and atr_v > 0.0:
                    new_lvl = new_hwm - k_atr * atr_v
                    tracker.leg_hwm[sym] = new_hwm
                    tracker.leg_stop_level[sym] = new_lvl if new_lvl > 0.0 else None
                else:
                    tracker.leg_hwm[sym] = new_hwm
                    tracker.leg_stop_level[sym] = None
        return stopped_today_legs, False
    else:
        prev_sleeve = math.fsum(prev_targets.values())
        if prev_sleeve <= 0.0 or tracker.sleeve_episode_peak_a is None:
            return stopped_today_legs, False
        else:
            pass
        peak = max(tracker.sleeve_episode_peak_a, cur_equity_a)
        tracker.sleeve_episode_peak_a = peak
        dd_frac = cur_equity_a / peak - 1.0
        thr_frac = float(tracker.dd_threshold_frac or 0.0)
        if dd_frac <= -thr_frac:
            sleeve_stopped_today = True
            tracker.sleeve_episode_peak_a = None
            tracker.sleeve_cooldown_until = k + tracker.cooldown_days
        else:
            pass
        return stopped_today_legs, sleeve_stopped_today


def is_scheduled_rebalance(
    k: int,
    dates: Sequence[str],
    cadence: sp.RebalanceCadence,
) -> bool:
    """Strictly causal rebalance schedule (reads ONLY `dates[k]` and `dates[k - 1]`)."""
    if cadence == "daily" or k == 0:
        return True
    elif cadence == "weekly":
        cur_iso = date.fromisoformat(dates[k]).isocalendar()[:2]
        prev_iso = date.fromisoformat(dates[k - 1]).isocalendar()[:2]
        return cur_iso != prev_iso
    elif cadence == "monthly":
        return dates[k][:7] != dates[k - 1][:7]
    else:
        raise ValueError(f"unsupported rebalance_cadence: {cadence!r}")


def _ledoit_wolf_const_corr_cov(
    log_return_series: Mapping[str, Sequence[float]],
) -> dict[tuple[str, str], float]:
    """Pure-stdlib Ledoit-Wolf (2004b) constant-correlation shrinkage daily covariance.

    Computes daily covariance matching `quant_math.compute_ledoit_wolf_cov(...,
    target="constant_corr")` (divided by 252) to `<= 1e-10`. Handles degenerate `N == 1`,
    zero variance, or `T < 2` cleanly without division-by-zero errors.
    """
    syms = tuple(log_return_series.keys())
    n_assets = len(syms)
    if n_assets == 0:
        return {}
    else:
        pass

    lengths = {len(log_return_series[s]) for s in syms}
    if len(lengths) != 1:
        raise ValueError("ledoit_wolf_length_mismatch: all return series must have equal length")
    else:
        pass
    n_obs = next(iter(lengths))
    if n_obs < 2:
        return {(si, sj): 0.0 for si in syms for sj in syms}
    else:
        pass

    centered: list[list[float]] = []
    for sym in syms:
        seq = log_return_series[sym]
        clean: list[float] = []
        for raw_v in seq:
            fv = float(raw_v)
            if not math.isfinite(fv):
                raise ValueError(f"ledoit_wolf_non_finite_return: {sym}={raw_v!r}")
            else:
                clean.append(fv)
        mean_v = math.fsum(clean) / float(n_obs)
        centered.append([v - mean_v for v in clean])

    inv_t = 1.0 / float(n_obs)
    sample_cov: list[list[float]] = [[0.0] * n_assets for _ in range(n_assets)]
    for i in range(n_assets):
        xi = centered[i]
        for j in range(i, n_assets):
            cov_ij = math.sumprod(xi, centered[j]) * inv_t
            sample_cov[i][j] = cov_ij
            sample_cov[j][i] = cov_ij

    if n_assets == 1:
        s0 = syms[0]
        return {(s0, s0): max(0.0, sample_cov[0][0])}
    else:
        pass

    active_idx = [i for i in range(n_assets) if sample_cov[i][i] > 1e-18]
    if not active_idx:
        return {(si, sj): 0.0 for si in syms for sj in syms}
    elif len(active_idx) == 1:
        out_single: dict[tuple[str, str], float] = {(si, sj): 0.0 for si in syms for sj in syms}
        only_i = active_idx[0]
        only_s = syms[only_i]
        out_single[(only_s, only_s)] = max(0.0, sample_cov[only_i][only_i])
        return out_single
    else:
        pass

    m = len(active_idx)
    act_x = [centered[i] for i in active_idx]
    act_s = [[sample_cov[i][j] for j in active_idx] for i in active_idx]
    diag_s = [act_s[i][i] for i in range(m)]
    stds = [math.sqrt(v) for v in diag_s]

    corr_off_terms: list[float] = []
    for i in range(m):
        for j in range(i + 1, m):
            corr_off_terms.append(act_s[i][j] / (stds[i] * stds[j]))
    r_bar = (2.0 * math.fsum(corr_off_terms)) / float(m * (m - 1))

    target_mat: list[list[float]] = [[0.0] * m for _ in range(m)]
    for i in range(m):
        target_mat[i][i] = diag_s[i]
        for j in range(i + 1, m):
            t_ij = r_bar * stds[i] * stds[j]
            target_mat[i][j] = t_ij
            target_mat[j][i] = t_ij

    y_sq = [[v * v for v in x_i] for x_i in act_x]
    x_cube = [
        [v * y for v, y in zip(x_i, y_i, strict=True)] for x_i, y_i in zip(act_x, y_sq, strict=True)
    ]

    pi_diag_terms: list[float] = []
    pi_off_terms: list[float] = []
    for i in range(m):
        yi = y_sq[i]
        sii = act_s[i][i]
        pi_diag_terms.append(math.sumprod(yi, yi) * inv_t - sii * sii)
        for j in range(i + 1, m):
            sij = act_s[i][j]
            pi_off_terms.append(math.sumprod(yi, y_sq[j]) * inv_t - sij * sij)
    pi_diag_sum = math.fsum(pi_diag_terms)
    pi_hat = pi_diag_sum + 2.0 * math.fsum(pi_off_terms)

    rho_off_terms: list[float] = []
    for i in range(m):
        for j in range(i + 1, m):
            theta_ij = math.sumprod(x_cube[i], act_x[j]) * inv_t - diag_s[i] * act_s[i][j]
            theta_ji = math.sumprod(x_cube[j], act_x[i]) * inv_t - diag_s[j] * act_s[j][i]
            rho_off_terms.append((stds[j] / stds[i]) * theta_ij + (stds[i] / stds[j]) * theta_ji)
    rho_hat = pi_diag_sum + r_bar * math.fsum(rho_off_terms)

    gamma_terms: list[float] = []
    for i in range(m):
        for j in range(i + 1, m):
            d_ij = target_mat[i][j] - act_s[i][j]
            gamma_terms.append(d_ij * d_ij)
    gamma_hat = 2.0 * math.fsum(gamma_terms)

    if gamma_hat <= 1e-24:
        delta = 0.0
    else:
        kappa = (pi_hat - rho_hat) / gamma_hat
        delta = max(0.0, min(1.0, kappa * inv_t))

    out_cov: dict[tuple[str, str], float] = {(si, sj): 0.0 for si in syms for sj in syms}
    one_minus_delta = 1.0 - delta
    for a_i, orig_i in enumerate(active_idx):
        si = syms[orig_i]
        out_cov[(si, si)] = diag_s[a_i]
        for a_j in range(a_i + 1, m):
            sj = syms[active_idx[a_j]]
            shrunk_ij = one_minus_delta * act_s[a_i][a_j] + delta * target_mat[a_i][a_j]
            out_cov[(si, sj)] = shrunk_ij
            out_cov[(sj, si)] = shrunk_ij
    return out_cov


def _compute_sized_weights(
    spec: sp.StrategySpec,
    *,
    sleeve_exposure: float,
    active_legs: tuple[str, ...],
    cur_bars: Mapping[str, Bar],
    cur_vols: Mapping[str, float | None],
    cur_sizing_atrs: Mapping[str, float | None],
    cur_log_return_windows: Mapping[str, Sequence[float]] | None = None,
    cov_cache: dict[tuple[object, ...], dict[tuple[str, str], float]] | None = None,
    cov_cache_key: tuple[object, ...] | None = None,
    cov_fn: Callable[[Mapping[str, Sequence[float]]], dict[tuple[str, str], float]] | None = None,
) -> tuple[dict[str, float], set[str]]:
    """Step 5: compute per-leg weights and clip each leg at `max_single_weight` (excess -> cash)."""
    weights: dict[str, float] = {sym: 0.0 for sym in spec.universe.symbols}
    clipped_legs: set[str] = set()
    if sleeve_exposure <= 0.0 or not active_legs:
        return weights, clipped_legs
    else:
        pass

    mode = spec.sizing.mode
    slot_denom = (
        spec.selection.top_k if spec.selection.top_k is not None else len(spec.universe.symbols)
    )

    if mode == "single_asset":
        weights[active_legs[0]] = sleeve_exposure
    elif mode == "equal_weight":
        per_slot = sleeve_exposure / slot_denom
        for sym in active_legs:
            weights[sym] = per_slot
    elif mode == "inv_vol":
        inv_scores: dict[str, float] = {}
        for sym in active_legs:
            v = cur_vols.get(sym)
            if v is None or not math.isfinite(v) or v <= 0.0:
                raise ValueError(f"invalid_sizing_vol: {sym} realized_vol={v!r}")
            else:
                inv_scores[sym] = 1.0 / v
        denom = math.fsum(inv_scores.values())
        for sym in active_legs:
            weights[sym] = sleeve_exposure * (inv_scores[sym] / denom)
    elif mode == "vol_target":
        base_w = (
            {active_legs[0]: sleeve_exposure}
            if len(spec.universe.symbols) == 1
            else {sym: sleeve_exposure / slot_denom for sym in active_legs}
        )
        port_vol = 0.0
        for sym, bw in base_w.items():
            v = cur_vols.get(sym)
            if v is None or not math.isfinite(v) or v <= 0.0:
                raise ValueError(f"invalid_sizing_vol: {sym} realized_vol={v!r}")
            else:
                port_vol += bw * v
        target_v = float(spec.sizing.target_vol_pct or 10)
        scale = min(1.0, target_v / port_vol) if port_vol > 0.0 else 0.0
        for sym, bw in base_w.items():
            weights[sym] = bw * scale
    elif mode == "cov_vol_target":
        inv_scores_cov: dict[str, float] = {}
        for sym in active_legs:
            v = cur_vols.get(sym)
            if v is None or not math.isfinite(v) or v <= 0.0:
                raise ValueError(f"invalid_sizing_vol: {sym} realized_vol={v!r}")
            else:
                inv_scores_cov[sym] = 1.0 / v
        denom_cov = math.fsum(inv_scores_cov.values())
        base_w_cov = {
            sym: sleeve_exposure * (inv_scores_cov[sym] / denom_cov) for sym in active_legs
        }
        if cur_log_return_windows is None:
            raise ValueError("missing_cov_vol_target_returns: log return windows required")
        else:
            pass
        if cov_cache is not None and cov_cache_key is not None and cov_cache_key in cov_cache:
            sigma_hat = cov_cache[cov_cache_key]
        else:
            active_lr = {sym: cur_log_return_windows[sym] for sym in active_legs}
            eff_cov_fn = cov_fn if cov_fn is not None else _ledoit_wolf_const_corr_cov
            sigma_hat = eff_cov_fn(active_lr)
            if cov_cache is not None and cov_cache_key is not None:
                cov_cache[cov_cache_key] = sigma_hat
            else:
                pass
        port_var_daily = math.fsum(
            base_w_cov[si] * base_w_cov[sj] * sigma_hat[(si, sj)]
            for si in active_legs
            for sj in active_legs
        )
        port_vol_ann_pct = math.sqrt(max(0.0, 252.0 * port_var_daily)) * 100.0
        target_v = float(spec.sizing.target_vol_pct or 10)
        scale = min(1.0, target_v / port_vol_ann_pct) if port_vol_ann_pct > 0.0 else 0.0
        for sym, bw in base_w_cov.items():
            weights[sym] = bw * scale
    else:
        budget = float(spec.sizing.risk_budget_pct or 1.0) / 100.0
        k_atr = float(spec.sizing.k_atr or 2.0)
        raw_w: dict[str, float] = {}
        for sym in active_legs:
            atr_v = cur_sizing_atrs.get(sym)
            if atr_v is None or not math.isfinite(atr_v) or atr_v <= 0.0:
                raise ValueError(f"invalid_sizing_atr: {sym} atr={atr_v!r}")
            else:
                raw_w[sym] = sleeve_exposure * (budget * cur_bars[sym].close) / (k_atr * atr_v)
        total_raw = math.fsum(raw_w.values())
        scale = min(1.0, sleeve_exposure / total_raw) if total_raw > 0.0 else 0.0
        for sym, rw in raw_w.items():
            weights[sym] = rw * scale

    cap = spec.sizing.max_single_weight
    for sym in spec.universe.symbols:
        if weights[sym] > cap:
            weights[sym] = cap
            clipped_legs.add(sym)
        else:
            pass
    # Strictly enforce both math.fsum and built-in sum <= min(1.0, sleeve_exposure).
    target_cap = min(1.0, sleeve_exposure)
    total_w = max(math.fsum(weights.values()), sum(weights.values()))
    if total_w > target_cap:
        shrink = target_cap / total_w
        for sym in spec.universe.symbols:
            weights[sym] *= shrink
        while math.fsum(weights.values()) > target_cap or sum(weights.values()) > target_cap:
            max_sym = max(spec.universe.symbols, key=lambda s: weights[s])
            cur_v = weights[max_sym]
            if cur_v <= 0.0:
                break
            else:
                pass
            excess = max(math.fsum(weights.values()), sum(weights.values())) - target_cap
            step = max(excess, math.ulp(cur_v))
            weights[max_sym] = max(0.0, cur_v - step)
    else:
        pass
    return weights, clipped_legs


def _apply_stop_mask(
    tracker: _StopTracker,
    spec: sp.StrategySpec,
    *,
    k: int,
    weights: Mapping[str, float],
) -> tuple[dict[str, float], set[str], bool]:
    """Step 6: force stopped/cooling weights to 0 without redistributing freed weight."""
    masked = dict(weights)
    leg_masked: set[str] = set()
    sleeve_masked = False

    if tracker.mode == "atr_trail":
        for sym in spec.universe.symbols:
            cd_until = tracker.leg_cooldown_until.get(sym)
            if cd_until is not None and k <= cd_until:
                masked[sym] = 0.0
                leg_masked.add(sym)
            else:
                pass
    elif tracker.mode == "fixed_dd_stop":
        if tracker.sleeve_cooldown_until is not None and k <= tracker.sleeve_cooldown_until:
            sleeve_masked = True
            for sym in spec.universe.symbols:
                masked[sym] = 0.0
        else:
            pass
    else:
        pass
    return masked, leg_masked, sleeve_masked


def _emit_episode_and_reference_stops(
    tracker: _StopTracker,
    spec: sp.StrategySpec,
    *,
    k: int,
    cur_d: str,
    final_weights: Mapping[str, float],
    prev_targets: Mapping[str, float],
    cur_equity_a: float,
    cur_bars: Mapping[str, Bar],
    cur_stop_atrs: Mapping[str, float | None],
) -> dict[str, ReferenceStop | None]:
    """Step 8: manage episode opens/closes and emit per-leg raw-price `ReferenceStop`."""
    next_sess = cal.next_trading_day(date.fromisoformat(cur_d)).isoformat()
    ref_stops: dict[str, ReferenceStop | None] = {sym: None for sym in spec.universe.symbols}

    if tracker.mode == "atr_trail":
        k_atr = float(tracker.k_atr or 0.0)
        atr_win = int(spec.stops.atr_window or 14)
        for sym in spec.universe.symbols:
            w_now = final_weights[sym]
            w_prev = prev_targets.get(sym, 0.0)
            if w_now > 0.0:
                atr_v = cur_stop_atrs.get(sym)
                if k == 0 or w_prev <= 0.0:
                    hwm_init = cur_bars[sym].close
                    tracker.leg_hwm[sym] = hwm_init
                    if atr_v is not None and math.isfinite(atr_v) and atr_v > 0.0:
                        lvl = hwm_init - k_atr * atr_v
                        tracker.leg_stop_level[sym] = lvl if lvl > 0.0 else None
                    else:
                        tracker.leg_stop_level[sym] = None
                else:
                    pass
                cur_hwm = tracker.leg_hwm.get(sym)
                cur_lvl = tracker.leg_stop_level.get(sym)
                if (
                    cur_hwm is not None
                    and cur_lvl is not None
                    and cur_lvl > 0.0
                    and atr_v is not None
                    and math.isfinite(atr_v)
                    and atr_v > 0.0
                ):
                    ref_stops[sym] = ReferenceStop(
                        type="atr_trail",
                        level_raw=cur_lvl,
                        hwm_raw=cur_hwm,
                        trigger_basis="close",
                        price_basis_enum=PRICE_BASIS_SPLIT_ADJ_DIV_UNADJ,
                        valid_for_session=next_sess,
                        atr_value=atr_v,
                        atr_window=atr_win,
                        k_atr=k_atr,
                    )
                else:
                    pass
            else:
                tracker.leg_hwm[sym] = None
                tracker.leg_stop_level[sym] = None
    elif tracker.mode == "fixed_dd_stop":
        cur_sleeve = math.fsum(final_weights.values())
        prev_sleeve = math.fsum(prev_targets.values())
        if cur_sleeve > 0.0 and (k == 0 or prev_sleeve <= 0.0):
            tracker.sleeve_episode_peak_a = cur_equity_a
        elif cur_sleeve <= 0.0:
            tracker.sleeve_episode_peak_a = None
        else:
            pass
    else:
        pass

    return ref_stops


def _apply_stop_mask_and_emit_episode(
    tracker: _StopTracker,
    spec: sp.StrategySpec,
    *,
    k: int,
    cur_d: str,
    weights: dict[str, float],
    prev_targets: Mapping[str, float],
    cur_equity_a: float,
    cur_bars: Mapping[str, Bar],
    cur_stop_atrs: Mapping[str, float | None],
) -> tuple[dict[str, float], set[str], bool, dict[str, ReferenceStop | None]]:
    """Steps 6 & 8: mask stopped/cooling weights to 0, manage episode opens, emit ReferenceStop."""
    masked, leg_masked, sleeve_masked = _apply_stop_mask(tracker, spec, k=k, weights=weights)
    ref_stops = _emit_episode_and_reference_stops(
        tracker,
        spec,
        k=k,
        cur_d=cur_d,
        final_weights=masked,
        prev_targets=prev_targets,
        cur_equity_a=cur_equity_a,
        cur_bars=cur_bars,
        cur_stop_atrs=cur_stop_atrs,
    )
    return masked, leg_masked, sleeve_masked, ref_stops


def build_reality_gap_report(
    day_records: Sequence[tr.DailyLegAccounting],
    costs: tr.CostAssumptions,
) -> RealityGapReport:
    """Build exact arithmetic drag table + fixed-rate-share compounded Reality Gap report."""
    ret_days = day_records[1:] if len(day_records) > 1 else ()
    n_ret = len(ret_days)

    sum_r_a = math.fsum(d.r_stage_a for d in ret_days)
    sum_r_b = math.fsum(d.r_stage_b for d in ret_days)
    sum_comm = math.fsum(d.cost_commission for d in ret_days)
    sum_spread = math.fsum(d.cost_spread for d in ret_days)
    sum_slip = math.fsum(d.cost_slippage for d in ret_days)
    sum_total = sum_comm + sum_spread + sum_slip
    residual = (sum_r_a - sum_r_b) - sum_total
    if abs(residual) > REALITY_GAP_RESIDUAL_TOLERANCE:
        raise ValueError(
            f"reality_gap_residual_exceeded: {residual!r} > {REALITY_GAP_RESIDUAL_TOLERANCE}"
        )
    else:
        pass

    mean_a = sum_r_a / n_ret if n_ret > 0 else 0.0
    mean_b = sum_r_b / n_ret if n_ret > 0 else 0.0
    ann_scale = 252.0 / n_ret if n_ret > 0 else 0.0

    arith = RealityGapArithmeticTable(
        n_return_sessions=n_ret,
        sum_r_a=sum_r_a,
        sum_r_b=sum_r_b,
        sum_cost_commission=sum_comm,
        sum_cost_spread=sum_spread,
        sum_cost_slippage=sum_slip,
        sum_cost_total=sum_total,
        mean_daily_a=mean_a,
        mean_daily_b=mean_b,
        ann_252_a=mean_a * 252.0,
        ann_252_b=mean_b * 252.0,
        ann_252_commission=sum_comm * ann_scale,
        ann_252_spread=sum_spread * ann_scale,
        ann_252_slippage=sum_slip * ann_scale,
        arithmetic_residual=residual,
    )

    final_eq_a = day_records[-1].equity_a if day_records else 1.0
    final_eq_b = day_records[-1].equity_b if day_records else 1.0
    tot_ret_a = final_eq_a - 1.0
    tot_ret_b = final_eq_b - 1.0
    if n_ret > 0 and final_eq_a > 0.0 and final_eq_b > 0.0:
        cagr_a: float | None = final_eq_a ** (252.0 / n_ret) - 1.0
        cagr_b: float | None = final_eq_b ** (252.0 / n_ret) - 1.0
        log_gap = math.log(final_eq_a) - math.log(final_eq_b)
    else:
        cagr_a = None
        cagr_b = None
        log_gap = 0.0

    total_ret_gap = tot_ret_a - tot_ret_b
    owr = costs.one_way_rate
    if owr > 0.0:
        s_comm = (costs.commission_bps / 10_000.0) / owr
        s_spread = (0.5 * costs.spread_bps / 10_000.0) / owr
        s_slip = (costs.slippage_bps / 10_000.0) / owr
    else:
        s_comm = 0.0
        s_spread = 0.0
        s_slip = 0.0

    comp = RealityGapCompoundedTable(
        attribution_convention="fixed_cost_rate_shares",
        final_equity_a=final_eq_a,
        final_equity_b=final_eq_b,
        total_return_a=tot_ret_a,
        total_return_b=tot_ret_b,
        cagr_a=cagr_a,
        cagr_b=cagr_b,
        log_gap=log_gap,
        total_return_gap=total_ret_gap,
        share_commission=s_comm,
        share_spread=s_spread,
        share_slippage=s_slip,
        log_gap_commission=log_gap * s_comm,
        log_gap_spread=log_gap * s_spread,
        log_gap_slippage=log_gap * s_slip,
        return_gap_commission=total_ret_gap * s_comm,
        return_gap_spread=total_ret_gap * s_spread,
        return_gap_slippage=total_ret_gap * s_slip,
    )

    total_turn = math.fsum(d.turnover for d in ret_days)
    ann_turn = total_turn * ann_scale
    return RealityGapReport(
        arithmetic=arith,
        compounded=comp,
        annualized_turnover=ann_turn,
        total_turnover=total_turn,
    )


def compute_breakeven_friction_multiplier(
    r_a_strat: Sequence[float],
    unit_cost_strat: Sequence[float],
    r_a_bench: Sequence[float],
    unit_cost_bench: Sequence[float],
) -> BreakEvenFrictionResult:
    """Closed-form break-even friction multiplier `m* = a / b` for linear Stage B active mean.

    Since `r_B(m)_t = r_A,t - m * unit_cost_t`, the net active mean vs fee-charged Benchmark B
    is strictly affine `a - m * b`, where `a = mean(r_A_strat - r_A_bench)` and
    `b = mean(unit_cost_strat - unit_cost_bench)`. Exact for `risk_adjusted` and `dip_buy`.
    """
    n = len(r_a_strat)
    if n == 0 or len(unit_cost_strat) != n or len(r_a_bench) != n or len(unit_cost_bench) != n:
        raise ValueError("breakeven inputs must be non-empty and equal length")
    else:
        pass
    a = math.fsum(r_a_strat[i] - r_a_bench[i] for i in range(n)) / n
    b = math.fsum(unit_cost_strat[i] - unit_cost_bench[i] for i in range(n)) / n
    if a <= 0.0:
        return BreakEvenFrictionResult(
            status="non_positive_stage_a_edge",
            multiplier=0.0,
            stage_a_mean_active=a,
            mean_net_unit_cost=b,
        )
    elif b <= 0.0:
        return BreakEvenFrictionResult(
            status="unbounded_non_positive_net_cost",
            multiplier=None,
            stage_a_mean_active=a,
            mean_net_unit_cost=b,
        )
    else:
        return BreakEvenFrictionResult(
            status="finite",
            multiplier=a / b,
            stage_a_mean_active=a,
            mean_net_unit_cost=b,
        )


def _martin_ratio(daily_returns: Sequence[float]) -> float | None:
    n = len(daily_returns)
    if n == 0:
        return None
    else:
        pass
    eq = 1.0
    peak = 1.0
    sq_dd_sum = 0.0
    for r in daily_returns:
        gross = 1.0 + r
        if not math.isfinite(gross) or gross <= 0.0:
            return None
        else:
            pass
        eq *= gross
        if eq > peak:
            peak = eq
        else:
            pass
        dd_pct = (eq / peak - 1.0) * 100.0
        sq_dd_sum += dd_pct * dd_pct
    ulcer = math.sqrt(sq_dd_sum / n)
    cagr_pct = (eq ** (252.0 / n) - 1.0) * 100.0
    if ulcer <= 1e-12:
        return None
    else:
        return cagr_pct / ulcer


def scan_drawdown_breakeven_grid(
    r_a_strat: Sequence[float],
    unit_cost_strat: Sequence[float],
    r_a_bench: Sequence[float],
    unit_cost_bench: Sequence[float],
    *,
    grid: Sequence[float] = DRAWDOWN_BREAKEVEN_GRID,
) -> DrawdownBreakEvenGridResult:
    """Scan fixed friction multiplier grid `m in {0, 0.25, ..., 4.0}` for Martin ratio > bench."""
    n = len(r_a_strat)
    if n == 0 or len(unit_cost_strat) != n or len(r_a_bench) != n or len(unit_cost_bench) != n:
        raise ValueError("drawdown breakeven grid inputs must be non-empty and equal length")
    else:
        pass
    ordered_grid = tuple(float(m) for m in grid)
    flags: list[bool] = []
    lower_bound = 0.0
    first_fail: float | None = None
    still_passing = True

    for m in ordered_grid:
        rs_s = [r_a_strat[i] - m * unit_cost_strat[i] for i in range(n)]
        rs_b = [r_a_bench[i] - m * unit_cost_bench[i] for i in range(n)]
        mr_s = _martin_ratio(rs_s)
        mr_b = _martin_ratio(rs_b)
        passed = mr_s is not None and mr_b is not None and mr_s > mr_b
        flags.append(passed)
        if still_passing:
            if passed:
                lower_bound = m
            else:
                still_passing = False
                first_fail = m
        else:
            pass

    return DrawdownBreakEvenGridResult(
        grid_multipliers=ordered_grid,
        passing_flags=tuple(flags),
        lower_bound_multiplier=lower_bound,
        first_failing_multiplier=first_fail,
    )


class BundlePrepCache:
    """Explicitly scoped, zero-global-state memoization over one immutable `MarketDataBundle`.

    Safe across `v1.0`/`v1.1`/`v1.2` and `v1.3`: caches ONLY exact deterministic pure derivations
    of this bundle (truncated sub-bundles, aligned bars, TR signal closes, aligned macro series,
    unperturbed primitive series, `bars_map`, canonical `data_hash`, and validated accounting
    contexts) so plateau / walk-forward / benchmark loops never recompute immutable bundle work.
    """

    def __init__(self, bundle: MarketDataBundle) -> None:
        self.bundle = bundle
        self.truncated: dict[str, tuple[MarketDataBundle, BundlePrepCache]] = {}
        self.aligned: dict[
            tuple[str, ...],
            tuple[str, str, tuple[str, ...], dict[str, tuple[Bar, ...]]] | str,
        ] = {}
        self.signal_closes: dict[
            tuple[str, str, str, tr.ReturnBasis],
            tuple[tuple[float, ...], dict[str, float]],
        ] = {}
        self.aligned_macro: dict[
            tuple[str, str, str, cal.AvailRule, str],
            tuple[float | None, ...],
        ] = {}
        self.prim_caches: dict[
            tuple[str, str, tr.ReturnBasis],
            dict[tuple[object, ...], object],
        ] = {}
        self.bars_maps: dict[tuple[str, str, str], dict[str, Bar]] = {}
        self.data_hashes: dict[tuple[Any, ...], str] = {}
        self.acct_contexts: dict[tuple[Any, ...], tr.SessionAccountingContext] = {}
        self.cov_caches: dict[
            tuple[str, str, tr.ReturnBasis],
            dict[tuple[object, ...], dict[tuple[str, str], float]],
        ] = {}
        self.next_sessions: dict[str, str] = {}

    def for_as_of(self, as_of: str | None) -> tuple[MarketDataBundle, BundlePrepCache]:
        if as_of is None:
            return self.bundle, self
        else:
            cached = self.truncated.get(as_of)
            if cached is not None:
                return cached
            else:
                trunc = self.bundle.truncate_as_of(as_of)
                sub = BundlePrepCache(trunc)
                self.truncated[as_of] = (trunc, sub)
                return trunc, sub


@dataclass(frozen=True)
class _EngineAccelerationHooks:
    """Optional pure-stdlib callback hooks used by `strategy_fast` (`strategy-proto-v1.3`)."""

    eval_signal_tree: Callable[..., tuple[bool | None, ...]]
    eval_primitive_node: Callable[..., tuple[bool | None, ...]]
    eval_rel_strength: Callable[..., tuple[float | None, ...]]
    eval_realized_vol: Callable[..., tuple[float | None, ...]]
    eval_atr: Callable[..., tuple[float | None, ...]]
    eval_cov: Callable[[Mapping[str, Sequence[float]]], dict[tuple[str, str], float]]
    build_log_returns: Callable[[Sequence[float]], Sequence[float]] | None = None
    protocol_version: str = sp.STRATEGY_PROTOCOL_VERSION


@dataclass(frozen=True)
class _PreparedEngineInputs:
    dates: tuple[str, ...]
    anchor_date: str
    end_date: str
    t0: int
    bars_aligned: dict[str, tuple[Bar, ...]]
    bars_map: dict[str, dict[str, Bar]]
    divs_effective: dict[str, dict[str, float]]
    regime_candidates: tuple[float, ...]
    regime_on_flags: tuple[bool, ...]
    regime_event_active: tuple[bool, ...]
    selection_filter_by_sym: dict[str, tuple[bool | None, ...]]
    selection_rs_by_sym: dict[str, tuple[float | None, ...]]
    sizing_vol_by_sym: dict[str, tuple[float | None, ...]]
    sizing_atr_by_sym: dict[str, tuple[float | None, ...]]
    stop_atr_by_sym: dict[str, tuple[float | None, ...]]
    log_returns_by_sym: dict[str, Sequence[float]]
    collinear_warnings: tuple[sp.CollinearEventWarning, ...]
    acct_ctx: tr.SessionAccountingContext
    data_hash: str
    cov_cache: dict[tuple[object, ...], dict[tuple[str, str], float]] | None = None
    next_sessions: dict[str, str] | None = None


def _prepare_engine_inputs(
    spec: sp.StrategySpec,
    bundle: MarketDataBundle,
    *,
    prep_cache: BundlePrepCache | None = None,
    _hooks: _EngineAccelerationHooks | None = None,
) -> tuple[_PreparedEngineInputs | None, list[str]]:
    """Validate and precompute all causal signals, vols, ATRs, and accounting context.

    Returns `(prepared, [])` on success, or `(None, missing_reason_codes)` on fail-closed issues.
    """
    cache = prep_cache if (prep_cache is not None and prep_cache.bundle is bundle) else None
    reasons: list[str] = []

    # 1. Orthogonality check for event_refs
    req_events = sp.referenced_event_keys(spec)
    collinear_warnings: tuple[sp.CollinearEventWarning, ...] = ()
    if req_events:
        missing_ev_meta = [ek for ek in req_events if ek not in bundle.event_metadata]
        missing_ev_tl = [ek for ek in req_events if ek not in bundle.event_timelines]
        if missing_ev_meta:
            reasons.append("missing_event_metadata")
        else:
            try:
                collinear_warnings = sp.check_strategy_orthogonality(spec, bundle.event_metadata)
            except sp.StrategySpecError:
                reasons.append("collinear_event_in_vote")
        if missing_ev_tl:
            reasons.append("missing_event_timeline")
        else:
            pass
    else:
        pass

    # 2. Required symbol & macro series presence & aligned trading calendar [anchor, end]
    req_macro = sp.referenced_macro_series(spec)
    for mk in req_macro:
        if not bundle.macro_series.get(mk):
            if "missing_macro_series" not in reasons:
                reasons.append("missing_macro_series")
            else:
                pass
        else:
            pass

    req_syms = sp.referenced_symbols(spec)
    def_sym = spec.execution.defensive_asset
    acct_symbols = (
        (*spec.universe.symbols, def_sym) if def_sym is not None else spec.universe.symbols
    )
    acct_set = frozenset(acct_symbols)
    for sym in req_syms:
        sym_bars = bundle.bars_by_symbol.get(sym)
        if not sym_bars:
            code = "missing_symbol_bars" if sym in acct_set else "missing_benchmark_bars"
            if code not in reasons:
                reasons.append(code)
            else:
                pass
        else:
            pass
    if reasons:
        return None, reasons
    else:
        pass

    req_syms_key = tuple(req_syms)
    cached_aligned = cache.aligned.get(req_syms_key) if cache is not None else None
    if isinstance(cached_aligned, str):
        return None, [cached_aligned]
    elif cached_aligned is not None:
        anchor_date, end_date, dates, bars_aligned = cached_aligned
    else:
        anchor_date = max(bundle.bars_by_symbol[sym][0].date for sym in req_syms)
        end_date = min(bundle.bars_by_symbol[sym][-1].date for sym in req_syms)
        if anchor_date > end_date:
            if cache is not None:
                cache.aligned[req_syms_key] = "no_overlapping_sessions"
            else:
                pass
            return None, ["no_overlapping_sessions"]
        else:
            pass

        bars_aligned = {}
        ref_dates: tuple[str, ...] | None = None
        for sym in req_syms:
            sliced = tuple(
                b for b in bundle.bars_by_symbol[sym] if anchor_date <= b.date <= end_date
            )
            d_tuple = tuple(b.date for b in sliced)
            if not sliced:
                if cache is not None:
                    cache.aligned[req_syms_key] = "no_overlapping_sessions"
                else:
                    pass
                return None, ["no_overlapping_sessions"]
            else:
                pass
            if ref_dates is None:
                ref_dates = d_tuple
            elif d_tuple != ref_dates:
                if cache is not None:
                    cache.aligned[req_syms_key] = "non_aligned_symbol_dates"
                else:
                    pass
                return None, ["non_aligned_symbol_dates"]
            else:
                pass
            bars_aligned[sym] = sliced

        assert ref_dates is not None
        dates = ref_dates
        if cache is not None:
            cache.aligned[req_syms_key] = (anchor_date, end_date, dates, bars_aligned)
        else:
            pass

    # 3. Build causal forward TR (or explicit price_return_only) close series across [anchor, end]
    signal_closes: dict[str, tuple[float, ...]] = {}
    divs_effective: dict[str, dict[str, float]] = {}
    for sym in req_syms:
        sc_key = (sym, anchor_date, end_date, spec.return_basis)
        cached_sc = cache.signal_closes.get(sc_key) if cache is not None else None
        if cached_sc is not None:
            signal_closes[sym], divs_effective[sym] = cached_sc
        else:
            raw_div_map = (
                dict(bundle.dividends_by_symbol.get(sym, {}))
                if spec.return_basis == "total_return"
                else {}
            )
            divs_effective[sym] = raw_div_map
            try:
                sc_vals = prim.build_signal_close_series(
                    bars_aligned[sym],
                    raw_div_map,
                    bundle.coverage_by_symbol.get(sym),
                    return_basis=spec.return_basis,
                    symbol=sym,
                )
            except ValueError as exc:
                msg = str(exc)
                if "total_return_coverage_missing" in msg:
                    reasons.append("missing_dividend_coverage")
                elif "unmatched_dividend_ex_date" in msg:
                    reasons.append("unmatched_dividend_ex_date")
                elif (
                    "invalid_close" in msg
                    or "bars_not_ascending" in msg
                    or "invalid_dividend" in msg
                ):
                    reasons.append("invalid_bar_data")
                else:
                    reasons.append("missing_symbol_bars")
                return None, reasons
            signal_closes[sym] = sc_vals
            if cache is not None:
                cache.signal_closes[sc_key] = (sc_vals, raw_div_map)
            else:
                pass

    # 4. Precompute causal aligned macro series, regime/selection signals, sizing vol/ATR, stop ATR
    aligned_macro_series: dict[str, tuple[float | None, ...]] = {}
    for mk in req_macro:
        m_rule = bundle.macro_avail_rules.get(mk, sp.MACRO_SERIES_DEFAULT_AVAIL_RULES.get(mk, "t1"))
        m_cad = bundle.macro_cadences.get(mk, sp.MACRO_SERIES_DEFAULT_CADENCES.get(mk, "daily"))
        m_key = (mk, anchor_date, end_date, m_rule, m_cad)
        cached_m = cache.aligned_macro.get(m_key) if cache is not None else None
        if cached_m is not None:
            aligned_macro_series[mk] = cached_m
        else:
            aligned_m = prim.align_causal_macro_series(
                dates,
                bundle.macro_series.get(mk, ()),
                avail_rule=m_rule,
                cadence=m_cad,
            )
            aligned_macro_series[mk] = aligned_m
            if cache is not None:
                cache.aligned_macro[m_key] = aligned_m
            else:
                pass

    prim_cache: dict[tuple[object, ...], object] | None = None
    if cache is not None:
        pc_key = (anchor_date, end_date, spec.return_basis)
        prim_cache = cache.prim_caches.get(pc_key)
        if prim_cache is None:
            prim_cache = {}
            cache.prim_caches[pc_key] = prim_cache
        else:
            pass
    else:
        pass

    eval_tree_fn = _hooks.eval_signal_tree if _hooks is not None else prim.evaluate_signal_tree
    eval_prim_fn = (
        _hooks.eval_primitive_node if _hooks is not None else prim.evaluate_primitive_node
    )
    eval_rs_fn = _hooks.eval_rel_strength if _hooks is not None else prim.eval_rel_strength
    eval_rv_fn = _hooks.eval_realized_vol if _hooks is not None else prim.eval_realized_vol
    eval_atr_fn = _hooks.eval_atr if _hooks is not None else prim.eval_atr

    if spec.regime.mode == "signal":
        assert spec.regime.signal is not None
        reg_bools = eval_tree_fn(
            spec.regime.signal,
            dates,
            signal_closes,
            bars_aligned,
            divs_effective,
            bundle.event_timelines,
            aligned_macro_series=aligned_macro_series,
            prim_cache=prim_cache,
        )
        reg_cand_opt: list[float | None] = [
            None
            if v is None
            else (spec.regime.exposure_ladder[1] if v else spec.regime.exposure_ladder[0])
            for v in reg_bools
        ]
        reg_on_opt: list[bool | None] = list(reg_bools)
    else:
        vote_series = [
            eval_tree_fn(
                vnode,
                dates,
                signal_closes,
                bars_aligned,
                divs_effective,
                bundle.event_timelines,
                aligned_macro_series=aligned_macro_series,
                prim_cache=prim_cache,
            )
            for vnode in spec.regime.votes
        ]
        reg_cand_opt = []
        reg_on_opt = []
        for idx in range(len(dates)):
            vals = [vs[idx] for vs in vote_series]
            if any(v is None for v in vals):
                reg_cand_opt.append(None)
                reg_on_opt.append(None)
            else:
                cnt = sum(1 for v in vals if bool(v))
                reg_cand_opt.append(spec.regime.exposure_ladder[cnt])
                reg_on_opt.append(cnt > 0)

    # Track whether any event_ref in regime is active on each day (for reason_codes)
    reg_prims = (
        sp._collect_primitives(spec.regime.signal)
        if spec.regime.signal is not None
        else [p for vn in spec.regime.votes for p in sp._collect_primitives(vn)]
    )
    ev_ref_series = [
        eval_prim_fn(
            p,
            dates,
            signal_closes,
            bars_aligned,
            divs_effective,
            bundle.event_timelines,
            aligned_macro_series=aligned_macro_series,
            prim_cache=prim_cache,
        )
        for p in reg_prims
        if p.kind == "event_ref"
    ]
    regime_event_active = tuple(
        any(series[idx] is True for series in ev_ref_series) for idx in range(len(dates))
    )

    selection_filter_by_sym: dict[str, tuple[bool | None, ...]] = {}
    if spec.selection.filter_signal is not None:
        for sym in spec.universe.symbols:
            selection_filter_by_sym[sym] = eval_tree_fn(
                spec.selection.filter_signal,
                dates,
                signal_closes,
                bars_aligned,
                divs_effective,
                bundle.event_timelines,
                leg_symbol=sym,
                aligned_macro_series=aligned_macro_series,
                prim_cache=prim_cache,
            )
    else:
        pass

    selection_rs_by_sym: dict[str, tuple[float | None, ...]] = {}
    if (
        spec.selection.top_k is not None
        and spec.selection.rank_by_rel_strength_benchmark is not None
        and spec.selection.rank_window is not None
    ):
        bench_sym = spec.selection.rank_by_rel_strength_benchmark
        bench_closes = signal_closes[bench_sym]
        rw = spec.selection.rank_window
        for sym in spec.universe.symbols:
            rs_ck: tuple[object, ...] = ("rel_strength_num", sym, bench_sym, rw)
            if prim_cache is not None and rs_ck in prim_cache:
                selection_rs_by_sym[sym] = prim_cache[rs_ck]  # type: ignore[assignment]
            else:
                rs_vals = eval_rs_fn(signal_closes[sym], bench_closes, rw)
                selection_rs_by_sym[sym] = rs_vals
                if prim_cache is not None:
                    prim_cache[rs_ck] = rs_vals
                else:
                    pass
    else:
        pass

    sizing_vol_by_sym: dict[str, tuple[float | None, ...]] = {}
    if spec.sizing.vol_window is not None:
        vw = spec.sizing.vol_window
        for sym in spec.universe.symbols:
            rv_ck: tuple[object, ...] = ("realized_vol_num", sym, vw)
            if prim_cache is not None and rv_ck in prim_cache:
                sizing_vol_by_sym[sym] = prim_cache[rv_ck]  # type: ignore[assignment]
            else:
                rv_vals = eval_rv_fn(signal_closes[sym], vw)
                sizing_vol_by_sym[sym] = rv_vals
                if prim_cache is not None:
                    prim_cache[rv_ck] = rv_vals
                else:
                    pass
    else:
        pass

    sizing_atr_by_sym: dict[str, tuple[float | None, ...]] = {}
    if spec.sizing.atr_window is not None:
        aw = spec.sizing.atr_window
        for sym in spec.universe.symbols:
            atr_ck: tuple[object, ...] = ("atr_num", sym, aw)
            if prim_cache is not None and atr_ck in prim_cache:
                sizing_atr_by_sym[sym] = prim_cache[atr_ck]  # type: ignore[assignment]
            else:
                atr_vals = eval_atr_fn(bars_aligned[sym], divs_effective[sym], aw)
                sizing_atr_by_sym[sym] = atr_vals
                if prim_cache is not None:
                    prim_cache[atr_ck] = atr_vals
                else:
                    pass
    else:
        pass

    stop_atr_by_sym: dict[str, tuple[float | None, ...]] = {}
    if spec.stops.mode == "atr_trail" and spec.stops.atr_window is not None:
        saw = spec.stops.atr_window
        for sym in spec.universe.symbols:
            satr_ck: tuple[object, ...] = ("atr_num", sym, saw)
            if prim_cache is not None and satr_ck in prim_cache:
                stop_atr_by_sym[sym] = prim_cache[satr_ck]  # type: ignore[assignment]
            else:
                satr_vals = eval_atr_fn(bars_aligned[sym], divs_effective[sym], saw)
                stop_atr_by_sym[sym] = satr_vals
                if prim_cache is not None:
                    prim_cache[satr_ck] = satr_vals
                else:
                    pass
    else:
        pass

    log_returns_by_sym: dict[str, Sequence[float]] = {}
    if spec.sizing.mode == "cov_vol_target":
        lr_builder = _hooks.build_log_returns if _hooks is not None else None
        lr_tag = "log_returns_fast" if lr_builder is not None else "log_returns"
        for sym in spec.universe.symbols:
            lr_ck: tuple[object, ...] = (lr_tag, sym)
            if prim_cache is not None and lr_ck in prim_cache:
                log_returns_by_sym[sym] = prim_cache[lr_ck]  # type: ignore[assignment]
            else:
                closes = signal_closes[sym]
                if lr_builder is not None:
                    lr_seq = lr_builder(closes)
                else:
                    lrs = [0.0]
                    log = math.log
                    for c_idx in range(1, len(closes)):
                        lrs.append(log(closes[c_idx] / closes[c_idx - 1]))
                    lr_seq = tuple(lrs)
                log_returns_by_sym[sym] = lr_seq
                if prim_cache is not None:
                    prim_cache[lr_ck] = lr_seq
                else:
                    pass
    else:
        pass

    # 5. Locate t0 = first index where ALL required signals/vols/ATRs are defined
    def _all_defined_at(i: int) -> bool:
        if reg_cand_opt[i] is None:
            return False
        else:
            pass
        for s_map in (selection_filter_by_sym, selection_rs_by_sym):
            for seq in s_map.values():
                if seq[i] is None:
                    return False
                else:
                    pass
        for pos_map in (sizing_vol_by_sym, sizing_atr_by_sym, stop_atr_by_sym):
            for seq in pos_map.values():
                val = seq[i]
                if val is None or not math.isfinite(val) or val <= 0.0:
                    return False
                else:
                    pass
        return True

    t0: int | None = None
    for idx in range(len(dates)):
        if _all_defined_at(idx):
            t0 = idx
            break
        else:
            pass

    if t0 is None:
        # Check if missing/stale macro or flat bars specifically caused failure
        if req_macro and any(
            all(v is None for v in aligned_macro_series[mk]) or aligned_macro_series[mk][-1] is None
            for mk in req_macro
        ):
            return None, ["missing_macro_series"]
        else:
            pass
        uses_atr = bool(sizing_atr_by_sym or stop_atr_by_sym)
        if uses_atr and any(
            not tr.has_real_open(b) for sym in spec.universe.symbols for b in bars_aligned[sym]
        ):
            return None, ["atr_requires_real_range"]
        else:
            return None, ["insufficient_warmup"]
    else:
        pass

    # Verify zero post-warmup gaps (`idx >= t0`)
    for idx in range(t0, len(dates)):
        if not _all_defined_at(idx):
            if req_macro and any(aligned_macro_series[mk][idx] is None for mk in req_macro):
                return None, ["missing_macro_series"]
            else:
                pass
            uses_atr = bool(sizing_atr_by_sym or stop_atr_by_sym)
            if uses_atr and any(
                not tr.has_real_open(bars_aligned[sym][idx]) for sym in spec.universe.symbols
            ):
                return None, ["atr_requires_real_range"]
            else:
                return None, ["missing_signal_value"]
        else:
            pass

    # 6. Prepare accounting context on eval_dates = dates[t0:]
    eval_dates = dates[t0:]
    bars_map: dict[str, dict[str, Bar]] = {}
    for sym in acct_symbols:
        bm_key = (sym, anchor_date, end_date)
        cached_bm = cache.bars_maps.get(bm_key) if cache is not None else None
        if cached_bm is not None:
            bars_map[sym] = cached_bm
        else:
            bm = {b.date: b for b in bars_aligned[sym]}
            bars_map[sym] = bm
            if cache is not None:
                cache.bars_maps[bm_key] = bm
            else:
                pass

    costs = tr.CostAssumptions(
        commission_bps=spec.execution.commission_bps,
        spread_bps=spec.execution.spread_bps,
        slippage_bps=spec.execution.slippage_bps,
    )
    acct_group_key = (
        acct_symbols,
        spec.execution.fill_convention,
        spec.execution.cash_yield,
        costs,
        spec.return_basis,
        end_date,
    )
    cached_ctx = cache.acct_contexts.get(acct_group_key) if cache is not None else None
    if (
        cached_ctx is not None
        and cached_ctx.dates
        and cached_ctx.dates[0] <= eval_dates[0]
        and cached_ctx.dates[-1] == eval_dates[-1]
    ):
        acct_ctx = (
            cached_ctx
            if cached_ctx.dates[0] == eval_dates[0] and len(cached_ctx.dates) == len(eval_dates)
            else replace(cached_ctx, dates=eval_dates)
        )
    else:
        try:
            acct_ctx = tr.prepare_accounting_context(
                eval_dates,
                bars_map,
                {sym: divs_effective[sym] for sym in acct_symbols},
                fill_convention=spec.execution.fill_convention,
                cash_yield=spec.execution.cash_yield,
                costs=costs,
                us3m_fixings=bundle.us3m_fixings if spec.execution.cash_yield == "US3M" else None,
                coverage_by_symbol=bundle.coverage_by_symbol,
                symbols=acct_symbols,
                required_return_basis=spec.return_basis,
            )
        except ValueError as exc:
            msg = str(exc)
            if "has_real_open_failed" in msg:
                return None, ["missing_real_open"]
            elif "us3m_fixing" in msg:
                return None, ["missing_us3m_fixing"]
            elif "total_return_required" in msg or "total_return_coverage_missing" in msg:
                return None, ["missing_dividend_coverage"]
            elif "unmatched_dividend_ex_date" in msg:
                return None, ["unmatched_dividend_ex_date"]
            elif "invalid close" in msg or "invalid dividend" in msg or "strictly ascending" in msg:
                return None, ["invalid_bar_data"]
            else:
                return None, ["missing_symbol_bars"]
        if cache is not None:
            if cached_ctx is None or eval_dates[0] < cached_ctx.dates[0]:
                cache.acct_contexts[acct_group_key] = acct_ctx
            else:
                pass
        else:
            pass

    dh_key = (
        req_syms_key,
        tuple(req_events),
        tuple(req_macro),
        spec.return_basis,
        spec.execution.cash_yield,
        acct_symbols,
        anchor_date,
        end_date,
    )
    cached_dh = cache.data_hashes.get(dh_key) if cache is not None else None
    if cached_dh is not None:
        data_hash = cached_dh
    else:
        data_hash = bundle.compute_data_hash(spec, anchor_date=anchor_date, end_date=end_date)
        if cache is not None:
            cache.data_hashes[dh_key] = data_hash
        else:
            pass
    cov_cache_map: dict[tuple[object, ...], dict[tuple[str, str], float]] | None = None
    if cache is not None and spec.sizing.mode == "cov_vol_target":
        cc_key = (anchor_date, end_date, spec.return_basis)
        cov_cache_map = cache.cov_caches.get(cc_key)
        if cov_cache_map is None:
            cov_cache_map = {}
            cache.cov_caches[cc_key] = cov_cache_map
        else:
            pass
    else:
        pass

    prepared = _PreparedEngineInputs(
        dates=dates,
        anchor_date=anchor_date,
        end_date=end_date,
        t0=t0,
        bars_aligned=bars_aligned,
        bars_map=bars_map,
        divs_effective=divs_effective,
        regime_candidates=tuple(float(v) for v in reg_cand_opt[t0:]),  # type: ignore[arg-type]
        regime_on_flags=tuple(bool(v) for v in reg_on_opt[t0:]),
        regime_event_active=regime_event_active[t0:],
        selection_filter_by_sym=selection_filter_by_sym,
        selection_rs_by_sym=selection_rs_by_sym,
        sizing_vol_by_sym=sizing_vol_by_sym,
        sizing_atr_by_sym=sizing_atr_by_sym,
        stop_atr_by_sym=stop_atr_by_sym,
        log_returns_by_sym=log_returns_by_sym,
        collinear_warnings=collinear_warnings,
        acct_ctx=acct_ctx,
        data_hash=data_hash,
        cov_cache=cov_cache_map,
        next_sessions=cache.next_sessions if cache is not None else None,
    )
    return prepared, []


def _select_active_legs(
    spec: sp.StrategySpec,
    prepared: _PreparedEngineInputs,
    global_idx: int,
    *,
    prev_active: frozenset[str] = frozenset(),
) -> tuple[tuple[str, ...], set[str], set[str], set[str]]:
    """Evaluate per-leg eligibility filter, `top_k` `rel_strength` ranking, and v3 rank buffer."""
    filtered_out: set[str] = set()
    rank_excluded: set[str] = set()
    buffer_retained: set[str] = set()
    eligible: list[str] = []

    for sym in spec.universe.symbols:
        f_seq = prepared.selection_filter_by_sym.get(sym)
        if f_seq is not None and not bool(f_seq[global_idx]):
            filtered_out.add(sym)
        else:
            eligible.append(sym)

    if spec.selection.top_k is not None and eligible:
        scored = [
            (-float(prepared.selection_rs_by_sym[sym][global_idx] or 0.0), sym) for sym in eligible
        ]
        scored.sort()
        top_k = spec.selection.top_k
        buf = spec.selection.exit_rank_buffer
        if buf is not None and buf > 0 and prev_active:
            rank_by_sym = {sym: idx + 1 for idx, (_, sym) in enumerate(scored)}
            keep_cutoff = top_k + buf
            retained_ordered = [
                sym for _, sym in scored if sym in prev_active and rank_by_sym[sym] <= keep_cutoff
            ][:top_k]
            retained_set = set(retained_ordered)
            buffer_retained = {sym for sym in retained_set if rank_by_sym[sym] > top_k}
            slots_left = top_k - len(retained_ordered)
            fillers = [sym for _, sym in scored if sym not in retained_set][:slots_left]
            chosen = retained_set | set(fillers)
        else:
            chosen = {sym for _, sym in scored[:top_k]}
        for sym in eligible:
            if sym not in chosen:
                rank_excluded.add(sym)
            else:
                pass
        active = tuple(sym for sym in spec.universe.symbols if sym in chosen)
        return active, filtered_out, rank_excluded, buffer_retained
    else:
        return tuple(eligible), filtered_out, rank_excluded, buffer_retained


def _run_core_engine(
    spec: sp.StrategySpec,
    prepared: _PreparedEngineInputs,
    *,
    _hooks: _EngineAccelerationHooks | None = None,
) -> tuple[list[tr.DailyLegAccounting], list[SessionDecisionRecord]]:
    """Run the deterministic single-pass FSM loop (decisions observe ONLY Stage A / raw prices)."""
    acct_ctx = prepared.acct_ctx
    eval_dates = acct_ctx.dates
    symbols = spec.universe.symbols
    def_sym = spec.execution.defensive_asset
    acct_symbols = (*symbols, def_sym) if def_sym is not None else symbols
    max_ladder = max(spec.regime.exposure_ladder)

    def _to_acct_weights(risky_w: Mapping[str, float]) -> dict[str, float]:
        out = {sym: float(risky_w[sym]) for sym in symbols}
        if def_sym is not None:
            risky_sum = math.fsum(out.values())
            w_def = max(0.0, 1.0 - risky_sum)
            out[def_sym] = w_def
            while math.fsum(out.values()) > 1.0 or sum(out.values()) > 1.0:
                if w_def <= 0.0:
                    break
                else:
                    pass
                step = max(max(math.fsum(out.values()), sum(out.values())) - 1.0, math.ulp(1.0))
                w_def = max(0.0, w_def - step)
                out[def_sym] = w_def
        else:
            pass
        return out

    hyst_fsm = HysteresisFSM(spec.hysteresis.persist_days, spec.hysteresis.min_hold_days)
    tracker = _StopTracker(
        mode=spec.stops.mode,
        cooldown_days=spec.hysteresis.cooldown_days,
        k_atr=spec.stops.k_atr,
        dd_threshold_frac=(
            spec.stops.dd_threshold_pct / 100.0 if spec.stops.dd_threshold_pct is not None else None
        ),
        leg_hwm={sym: None for sym in symbols},
        leg_stop_level={sym: None for sym in symbols},
        leg_cooldown_until={sym: None for sym in symbols},
    )

    port_state, day0 = tr.init_portfolio_state(acct_ctx)
    acct_records: list[tr.DailyLegAccounting] = []
    decisions: list[SessionDecisionRecord] = []
    prev_targets: dict[str, float] = {sym: 0.0 for sym in symbols}
    prev_acct_targets: dict[str, float] = {sym: 0.0 for sym in acct_symbols}
    prev_def_weight: float | None = None
    prev_hold_drifted = False
    prev_sleeve_exp: float | None = None
    is_v2_plus = spec.schema_version in {
        sp.STRATEGY_SCHEMA_VERSION_V2,
        sp.STRATEGY_SCHEMA_VERSION_V3,
    }

    for k, cur_d in enumerate(eval_dates):
        g_idx = prepared.t0 + k

        # Step 1: Accounting advance (only equity_a is forwarded to decision/stop logic)
        if k == 0:
            day_acc = day0
        else:
            port_state, day_acc = tr.advance_session(
                port_state,
                eval_dates[k - 1],
                cur_d,
                prev_acct_targets,
                acct_ctx,
                hold_drifted=prev_hold_drifted,
            )
        acct_records.append(day_acc)
        cur_equity_a = port_state.equity_a

        cur_bars = {sym: prepared.bars_aligned[sym][g_idx] for sym in symbols}
        cur_divs = {sym: prepared.divs_effective[sym].get(cur_d, 0.0) for sym in symbols}
        cur_stop_atrs = {
            sym: prepared.stop_atr_by_sym[sym][g_idx] if sym in prepared.stop_atr_by_sym else None
            for sym in symbols
        }
        cur_vols = {
            sym: prepared.sizing_vol_by_sym[sym][g_idx]
            if sym in prepared.sizing_vol_by_sym
            else None
            for sym in symbols
        }
        cur_sz_atrs = {
            sym: prepared.sizing_atr_by_sym[sym][g_idx]
            if sym in prepared.sizing_atr_by_sym
            else None
            for sym in symbols
        }

        # Step 2: Update armed stops
        stopped_today_legs, sleeve_stopped_today = _update_stops_before_signals(
            tracker,
            k=k,
            cur_d=cur_d,
            symbols=symbols,
            prev_targets=prev_targets,
            cur_equity_a=cur_equity_a,
            cur_bars=cur_bars,
            cur_divs=cur_divs,
            cur_atrs=cur_stop_atrs,
        )

        # Step 3 & 4: Signals -> candidate exposure -> HysteresisFSM
        cand_exp = prepared.regime_candidates[k]
        sleeve_exp_pre_mask, hyst_reasons = hyst_fsm.step(k, cand_exp)

        # Step 5, 6, 7 & 8: Scheduled rebalance vs cadence hold, stop mask, rebalance band, episodes
        scheduled = is_scheduled_rebalance(k, eval_dates, spec.execution.rebalance_cadence)
        cadence_held = False
        band_held = False
        filtered_out: set[str] = set()
        rank_excluded: set[str] = set()
        buffer_retained: set[str] = set()
        clipped_legs: set[str] = set()

        if scheduled:
            prev_active = frozenset(sym for sym in symbols if prev_targets.get(sym, 0.0) > 0.0)
            active_legs, filtered_out, rank_excluded, buffer_retained = _select_active_legs(
                spec,
                prepared,
                g_idx,
                prev_active=prev_active,
            )
            cur_lr_windows: dict[str, Sequence[float]] | None = None
            cov_key: tuple[object, ...] | None = None
            if spec.sizing.mode == "cov_vol_target" and spec.sizing.vol_window is not None:
                vw = spec.sizing.vol_window
                if prepared.cov_cache is not None:
                    cov_key = (active_legs, g_idx, vw)
                else:
                    pass
                if prepared.cov_cache is None or cov_key not in prepared.cov_cache:
                    cur_lr_windows = {
                        sym: prepared.log_returns_by_sym[sym][g_idx - vw + 1 : g_idx + 1]
                        for sym in active_legs
                    }
                else:
                    cur_lr_windows = {}
            else:
                pass
            sized_w, clipped_legs = _compute_sized_weights(
                spec,
                sleeve_exposure=sleeve_exp_pre_mask,
                active_legs=active_legs,
                cur_bars=cur_bars,
                cur_vols=cur_vols,
                cur_sizing_atrs=cur_sz_atrs,
                cur_log_return_windows=cur_lr_windows,
                cov_cache=prepared.cov_cache,
                cov_cache_key=cov_key,
                cov_fn=_hooks.eval_cov if _hooks is not None else None,
            )
            masked_w, leg_masked, sleeve_masked = _apply_stop_mask(
                tracker,
                spec,
                k=k,
                weights=sized_w,
            )
            if (
                k > 0
                and spec.execution.rebalance_band > 0.0
                and not stopped_today_legs
                and not sleeve_stopped_today
            ):
                cur_ref_w = day_acc.close_weights if is_v2_plus else prev_targets
                active_masked = {s for s, w in masked_w.items() if w > 0.0}
                active_ref = {s for s in symbols if cur_ref_w.get(s, 0.0) > 0.0}
                if active_masked == active_ref and active_masked:
                    l1_delta = math.fsum(abs(masked_w[s] - cur_ref_w.get(s, 0.0)) for s in symbols)
                    if l1_delta < spec.execution.rebalance_band:
                        final_w = dict(prev_targets)
                        clipped_legs = set()
                        band_held = True
                    else:
                        final_w = masked_w
                else:
                    final_w = masked_w
            else:
                final_w = masked_w
            cur_hold_drifted = is_v2_plus and band_held
            ref_stops = _emit_episode_and_reference_stops(
                tracker,
                spec,
                k=k,
                cur_d=cur_d,
                final_weights=final_w,
                prev_targets=prev_targets,
                cur_equity_a=cur_equity_a,
                cur_bars=cur_bars,
                cur_stop_atrs=cur_stop_atrs,
            )
        else:
            cadence_held = True
            final_w, leg_masked, sleeve_masked, ref_stops = _apply_stop_mask_and_emit_episode(
                tracker,
                spec,
                k=k,
                cur_d=cur_d,
                weights=dict(prev_targets),
                prev_targets=prev_targets,
                cur_equity_a=cur_equity_a,
                cur_bars=cur_bars,
                cur_stop_atrs=cur_stop_atrs,
            )
            any_held_stopped = (
                bool(stopped_today_legs)
                or sleeve_stopped_today
                or (sleeve_masked and any(day_acc.close_weights[s] > 0.0 for s in symbols))
                or any(day_acc.close_weights[s] > 0.0 for s in leg_masked)
            )
            cur_hold_drifted = is_v2_plus and not any_held_stopped
        cur_sleeve_exp = math.fsum(final_w.values())
        acct_w = _to_acct_weights(final_w)
        def_alloc: DefensiveAllocationRecord | None = (
            DefensiveAllocationRecord(
                symbol=def_sym,
                weight=acct_w[def_sym],
                prev_weight=prev_def_weight,
            )
            if def_sym is not None
            else None
        )
        ns_cache = prepared.next_sessions
        if ns_cache is not None:
            cached_ns = ns_cache.get(cur_d)
            if cached_ns is not None:
                next_sess = cached_ns
            else:
                next_sess = cal.next_trading_day(date.fromisoformat(cur_d)).isoformat()
                ns_cache[cur_d] = next_sess
        else:
            next_sess = cal.next_trading_day(date.fromisoformat(cur_d)).isoformat()

        # Build closed EnumItem leg records
        leg_records: list[LegDecisionRecord] = []
        for sym in symbols:
            w_sym = final_w[sym]
            reason_keys: list[str] = []
            if sleeve_exp_pre_mask <= 0.0:
                reason_keys.append("regime_signal_off")
            elif sleeve_exp_pre_mask < max_ladder:
                reason_keys.append("regime_ladder_step")
            else:
                reason_keys.append("regime_signal_on")

            for hr in hyst_reasons:
                reason_keys.append(hr)
            if prepared.regime_event_active[k]:
                reason_keys.append("event_ref_active")
            else:
                pass

            leg_stop_active = (
                sleeve_stopped_today
                or sleeve_masked
                or sym in stopped_today_legs
                or sym in leg_masked
            )

            if cadence_held:
                if not leg_stop_active:
                    reason_keys.append("rebalance_cadence_hold")
                else:
                    pass
            else:
                if sym in filtered_out:
                    reason_keys.append("selection_filtered")
                elif sym in rank_excluded:
                    reason_keys.append("selection_top_k_excluded")
                elif sym in buffer_retained:
                    reason_keys.append("selection_buffer_retained")
                elif spec.selection.filter_signal is not None or spec.selection.top_k is not None:
                    reason_keys.append("selection_passed")
                else:
                    pass
                if sym in clipped_legs:
                    reason_keys.append("sizing_clipped")
                else:
                    pass
                if band_held and w_sym > 0.0:
                    reason_keys.append("rebalance_band_hold")
                else:
                    pass

            if sleeve_stopped_today:
                reason_keys.append("fixed_dd_stopped")
            elif sleeve_masked:
                reason_keys.append("fixed_dd_cooldown")
            else:
                pass

            if sym in stopped_today_legs:
                reason_keys.append("atr_trail_stopped")
            elif sym in leg_masked:
                reason_keys.append("atr_trail_cooldown")
            else:
                pass

            if sleeve_masked or sleeve_stopped_today:
                state_code = "flat_stopped_dd"
            elif sym in leg_masked or sym in stopped_today_legs:
                state_code = "flat_stopped_atr"
            elif w_sym <= 0.0:
                if sym in filtered_out or sym in rank_excluded:
                    state_code = "flat_filtered_out"
                else:
                    state_code = "flat_signal_off"
            elif cadence_held or band_held:
                if cur_sleeve_exp < max_ladder - 1e-12:
                    state_code = "active_reduced"
                else:
                    state_code = "active_full"
            elif sleeve_exp_pre_mask < max_ladder or sym in clipped_legs:
                state_code = "active_reduced"
            else:
                state_code = "active_full"

            leg_records.append(
                LegDecisionRecord(
                    symbol=sym,
                    weight=w_sym,
                    prev_weight=prev_targets[sym] if k > 0 else None,
                    state=LEG_STATE_ENUMS[state_code],
                    reason_codes=tuple(REASON_CODE_ENUMS[rc] for rc in dict.fromkeys(reason_keys)),
                    reference_stop=ref_stops[sym],
                )
            )

        decisions.append(
            SessionDecisionRecord(
                data_as_of=cur_d,
                signal_for_session=next_sess,
                sleeve_exposure=cur_sleeve_exp,
                prev_sleeve_exposure=prev_sleeve_exp,
                target_weights=dict(final_w),
                legs=tuple(leg_records),
                defensive_allocation=def_alloc,
            )
        )
        prev_targets = dict(final_w)
        prev_acct_targets = acct_w
        prev_def_weight = acct_w[def_sym] if def_sym is not None else None
        prev_hold_drifted = cur_hold_drifted
        prev_sleeve_exp = cur_sleeve_exp

    return acct_records, decisions


def _zip_daily_records(
    acct_records: Sequence[tr.DailyLegAccounting],
    decisions: Sequence[SessionDecisionRecord],
) -> tuple[DailyStrategyRecord, ...]:
    out: list[DailyStrategyRecord] = []
    for acc, dec in zip(acct_records, decisions, strict=True):
        unit_cost = acc.cost_commission + acc.cost_spread + acc.cost_slippage
        out.append(
            DailyStrategyRecord(
                date=acc.date,
                r_stage_a=acc.r_stage_a,
                unit_cost=unit_cost,
                r_stage_b=acc.r_stage_b,
                turnover=acc.turnover,
                cost_commission=acc.cost_commission,
                cost_spread=acc.cost_spread,
                cost_slippage=acc.cost_slippage,
                cash_accrual=acc.cash_accrual,
                equity_a=acc.equity_a,
                equity_b=acc.equity_b,
                close_weights=acc.close_weights,
                drifted_rebalance_weights=acc.drifted_rebalance_weights,
                decision=dec,
            )
        )
    return tuple(out)


def run_strategy_backtest(
    spec: sp.StrategySpec,
    bundle: MarketDataBundle,
    *,
    as_of: str | None = None,
    prep_cache: BundlePrepCache | None = None,
    _hooks: _EngineAccelerationHooks | None = None,
) -> StrategyBacktestResult:
    """Execute fail-closed backtest mode: raises `ValueError` on any missing/invalid input."""
    if prep_cache is not None and prep_cache.bundle is bundle:
        active_bundle, active_cache = prep_cache.for_as_of(as_of)
    else:
        active_bundle = bundle.truncate_as_of(as_of) if as_of is not None else bundle
        active_cache = None
    prepared, missing_codes = _prepare_engine_inputs(
        spec, active_bundle, prep_cache=active_cache, _hooks=_hooks
    )
    if prepared is None:
        raise ValueError(f"strategy_backtest_failed: {', '.join(missing_codes)}")
    else:
        pass

    acct_records, decisions = _run_core_engine(spec, prepared, _hooks=_hooks)
    daily_records = _zip_daily_records(acct_records, decisions)
    rg = build_reality_gap_report(acct_records, prepared.acct_ctx.costs)
    tier_syms = (
        (*spec.universe.symbols, spec.execution.defensive_asset)
        if spec.execution.defensive_asset is not None
        else spec.universe.symbols
    )
    tiers: dict[str, tr.DataTier] = {
        sym: active_bundle.symbol_data_tiers.get(sym, "tradeable_etf") for sym in tier_syms
    }

    return StrategyBacktestResult(
        engine_version=sp.engine_version_for_spec(spec),
        protocol_version=(
            _hooks.protocol_version if _hooks is not None else sp.STRATEGY_PROTOCOL_VERSION
        ),
        spec_hash=spec.spec_hash(),
        data_hash=prepared.data_hash,
        anchor_date=prepared.anchor_date,
        eval_start_date=prepared.acct_ctx.dates[0],
        eval_end_date=prepared.acct_ctx.dates[-1],
        fill_convention=spec.execution.fill_convention,
        cash_yield=spec.execution.cash_yield,
        return_basis=spec.return_basis,
        return_basis_enum=RETURN_BASIS_ENUMS[spec.return_basis],
        exposure_is_discrete_ladder=spec.exposure_is_discrete_ladder,
        symbols=spec.universe.symbols,
        symbol_data_tiers=tiers,
        collinear_warnings=prepared.collinear_warnings,
        days=daily_records,
        reality_gap=rg,
    )


def evaluate_strategy_signal(
    spec: sp.StrategySpec,
    bundle: MarketDataBundle,
    *,
    as_of: str | None = None,
) -> StrategySignalSnapshot:
    """Execute fail-closed live/historical signal mode ready for `target_exposure/1`.

    - When any required bar, dividend coverage, US3M fixing, warmup window, or event timeline
      is missing, returns `complete=False`, `sleeve_exposure=None`, `legs=()`, and closed
      `missing_reasons` (never impersonates flat cash `0.0`).
    - When `complete=True`, guarantees `I-3a`: byte-identical to the final row of
      `run_strategy_backtest(spec, bundle, as_of=as_of)`.
    """
    eng_ver = sp.engine_version_for_spec(spec)
    active_bundle = bundle.truncate_as_of(as_of) if as_of is not None else bundle
    prepared, missing_codes = _prepare_engine_inputs(spec, active_bundle)
    if prepared is None:
        return StrategySignalSnapshot(
            engine_version=eng_ver,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=spec.spec_hash(),
            data_hash=None,
            return_basis=spec.return_basis,
            return_basis_enum=RETURN_BASIS_ENUMS[spec.return_basis],
            data_as_of=None,
            signal_for_session=None,
            signal_basis="close",
            fill_convention=spec.execution.fill_convention,
            complete=False,
            missing_reasons=tuple(MISSING_REASON_ENUMS[c] for c in dict.fromkeys(missing_codes)),
            sleeve_exposure=None,
            prev_sleeve_exposure=None,
            legs=(),
            collinear_warnings=(),
        )
    else:
        pass

    try:
        _, decisions = _run_core_engine(spec, prepared)
    except ValueError:
        return StrategySignalSnapshot(
            engine_version=eng_ver,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=spec.spec_hash(),
            data_hash=None,
            return_basis=spec.return_basis,
            return_basis_enum=RETURN_BASIS_ENUMS[spec.return_basis],
            data_as_of=None,
            signal_for_session=None,
            signal_basis="close",
            fill_convention=spec.execution.fill_convention,
            complete=False,
            missing_reasons=(MISSING_REASON_ENUMS["accounting_error"],),
            sleeve_exposure=None,
            prev_sleeve_exposure=None,
            legs=(),
            collinear_warnings=(),
        )
    last = decisions[-1]
    return StrategySignalSnapshot(
        engine_version=eng_ver,
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=spec.spec_hash(),
        data_hash=prepared.data_hash,
        return_basis=spec.return_basis,
        return_basis_enum=RETURN_BASIS_ENUMS[spec.return_basis],
        data_as_of=last.data_as_of,
        signal_for_session=last.signal_for_session,
        signal_basis="close",
        fill_convention=spec.execution.fill_convention,
        complete=True,
        missing_reasons=(),
        sleeve_exposure=last.sleeve_exposure,
        prev_sleeve_exposure=last.prev_sleeve_exposure,
        legs=last.legs,
        collinear_warnings=prepared.collinear_warnings,
        defensive_allocation=last.defensive_allocation,
    )


__all__ = [
    "DRAWDOWN_BREAKEVEN_GRID",
    "LEG_STATE_ENUMS",
    "MISSING_REASON_ENUMS",
    "PRICE_BASIS_SPLIT_ADJ_DIV_UNADJ",
    "REALITY_GAP_RESIDUAL_TOLERANCE",
    "REASON_CODE_ENUMS",
    "RETURN_BASIS_ENUMS",
    "BreakEvenFrictionResult",
    "BundlePrepCache",
    "DailyStrategyRecord",
    "DefensiveAllocationRecord",
    "DrawdownBreakEvenGridResult",
    "EnumItem",
    "HysteresisFSM",
    "LegDecisionRecord",
    "MarketDataBundle",
    "RealityGapArithmeticTable",
    "RealityGapCompoundedTable",
    "RealityGapReport",
    "ReferenceStop",
    "SessionDecisionRecord",
    "StrategyBacktestResult",
    "StrategySignalSnapshot",
    "build_reality_gap_report",
    "compute_breakeven_friction_multiplier",
    "evaluate_strategy_signal",
    "is_scheduled_rebalance",
    "run_strategy_backtest",
    "scan_drawdown_breakeven_grid",
]
