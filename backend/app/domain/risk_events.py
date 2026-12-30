"""Pure causal Risk & Inflection Event Engine (`tb.risk_signals/1` & `tb.risk_event_detail/1`).

Strictly pure Python (zero I/O, zero `adjclose`, zero global RNG, `BARE_IF_LIMIT = 0`):
- Reuses `app.domain.macro_stress` 4-pillar daily state machine (`trend_breadth`, `vol_tail`,
  `credit_funding`, `rates_carry`) and maps it to `GREEN / YELLOW / RED / UNKNOWN`.
- Computes strictly causal forward SPX `20D` & `60D` objective statistics grouped by regime.
- Single-source detectors with validated `EventParamOverrides` shared identically by
  `evaluate_risk_events`, `evaluate_event_detail`, and `evaluate_event_lab`:
  1. `panic_washout` (`恐慌抛售出清`, `inflection`)
  2. `breadth_washout_50ma` (`50MA 广度冰点`, `inflection`)
  3. `vix_inversion_exit` (`VIX 倒挂解除`, `inflection`)
  4. `credit_stress_spike` (`信用利差警报`, `risk`; long-sample `BAA10Y` default, live `HY_OAS` ref)
  5. `spx_200dma_break` (`SPX 跌破 200DMA`, `risk`)
  6. `top_breadth_divergence` (`高位广度背离`, `risk`)
- Strict `short_sample` gate: `(sample_obs < 756) or (n_triggers < 10) or (n_60d < 8)`.
- Complete-60D Cohort `event_study_path` (`day = 0..60`, constant `n_complete_60d`, zero
  right-censoring jumps) plus optional `active_episode_path` for `<60D` in-progress triggers.
- Preserves missing data strictly as `None` + `missing_reason` (never `NaN`/`Inf` or zero-fill).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from app.domain import macro_stress as ms

RISK_SIGNALS_VERSION = "tb.risk_signals/1"
RISK_EVENT_DETAIL_VERSION = "tb.risk_event_detail/1"
COOLDOWN_TRADING_DAYS = 20
SHORT_SAMPLE_MIN_OBS = 756
SHORT_SAMPLE_MIN_TRIGGERS = 10
SHORT_SAMPLE_MIN_COMPLETE_60D = 8
SHORT_SAMPLE_BREADTH_DAYS = SHORT_SAMPLE_MIN_OBS
MAX_SPX_CHART_POINTS = 2520
CREDIT_MIN_HISTORY_OBS = 253
MAX_LAG_CALENDAR_DAYS = ms.MAX_INPUT_LAG_CALENDAR_DAYS

RiskRegimeCode = Literal["GREEN", "YELLOW", "RED", "UNKNOWN"]
EventCategory = Literal["risk", "inflection"]
EventStatus = Literal["triggered", "approaching", "inactive"]
EventRangeKey = Literal["5Y", "10Y", "MAX"]
CreditSourceOption = Literal["baa10y", "hy_oas"]

EVENT_RANGE_SESSIONS: dict[EventRangeKey, int | None] = {
    "5Y": 1260,
    "10Y": 2520,
    "MAX": None,
}

REGIME_LABELS_ZH: dict[RiskRegimeCode, str] = {
    "GREEN": "常态均衡",
    "YELLOW": "谨慎观察",
    "RED": "高压防御",
    "UNKNOWN": "数据不足",
}

EVENT_ORDER: tuple[str, ...] = (
    "panic_washout",
    "breadth_washout_50ma",
    "vix_inversion_exit",
    "credit_stress_spike",
    "spx_200dma_break",
    "top_breadth_divergence",
)

DEFAULT_PANIC_SPX_5D_DROP_PCT = -6.0
DEFAULT_PANIC_VIX_MIN = 28.0
DEFAULT_BREADTH_MAX_PCT = 20.0
DEFAULT_VIX_RATIO_MAX = 0.95
DEFAULT_VIX_CONFIRM_DAYS = 2
DEFAULT_CREDIT_CHG_20D_BP = 50.0
DEFAULT_CREDIT_PCT_1Y_MIN = 85.0
DEFAULT_CREDIT_SOURCE: CreditSourceOption = "baa10y"
DEFAULT_SPX_BELOW_DAYS = 3
DEFAULT_TOP_DIST_52W_PCT = -2.0
DEFAULT_TOP_RSP_SPY_20D_PCT = -2.5
DEFAULT_TOP_RSP_PCT63_MAX = 10.0

DEFAULT_EVENT_PARAMS: dict[str, dict[str, Any]] = {
    "panic_washout": {
        "cooldown_days": COOLDOWN_TRADING_DAYS,
        "spx_5d_drop_pct": DEFAULT_PANIC_SPX_5D_DROP_PCT,
        "vix_min": DEFAULT_PANIC_VIX_MIN,
    },
    "breadth_washout_50ma": {
        "cooldown_days": COOLDOWN_TRADING_DAYS,
        "breadth_max_pct": DEFAULT_BREADTH_MAX_PCT,
    },
    "vix_inversion_exit": {
        "cooldown_days": COOLDOWN_TRADING_DAYS,
        "ratio_max": DEFAULT_VIX_RATIO_MAX,
        "confirm_days": DEFAULT_VIX_CONFIRM_DAYS,
    },
    "credit_stress_spike": {
        "cooldown_days": COOLDOWN_TRADING_DAYS,
        "chg_20d_bp": DEFAULT_CREDIT_CHG_20D_BP,
        "pct_1y_min": DEFAULT_CREDIT_PCT_1Y_MIN,
        "credit_source": DEFAULT_CREDIT_SOURCE,
    },
    "spx_200dma_break": {
        "cooldown_days": COOLDOWN_TRADING_DAYS,
        "below_days": DEFAULT_SPX_BELOW_DAYS,
    },
    "top_breadth_divergence": {
        "cooldown_days": COOLDOWN_TRADING_DAYS,
        "dist_52w_pct": DEFAULT_TOP_DIST_52W_PCT,
        "rsp_spy_20d_pct": DEFAULT_TOP_RSP_SPY_20D_PCT,
        "rsp_pct63_max": DEFAULT_TOP_RSP_PCT63_MAX,
    },
}


def _check_opt_float(name: str, val: float | None, lo: float, hi: float) -> None:
    if val is None:
        return
    else:
        pass
    if isinstance(val, bool) or not math.isfinite(float(val)) or val < lo or val > hi:
        raise ValueError(f"invalid {name}: expected [{lo}, {hi}], got {val!r}")
    else:
        pass


def _check_opt_int(name: str, val: int | None, lo: int, hi: int) -> None:
    if val is None:
        return
    else:
        pass
    if isinstance(val, bool) or not isinstance(val, int) or val < lo or val > hi:
        raise ValueError(f"invalid {name}: expected int [{lo}, {hi}], got {val!r}")
    else:
        pass


@dataclass(frozen=True, slots=True)
class EventParamOverrides:
    """Validated optional parameter overrides shared across all 6 event detectors."""

    cooldown_days: int = COOLDOWN_TRADING_DAYS
    spx_5d_drop_pct: float | None = None
    vix_min: float | None = None
    breadth_max_pct: float | None = None
    ratio_max: float | None = None
    confirm_days: int | None = None
    chg_20d_bp: float | None = None
    pct_1y_min: float | None = None
    credit_source: CreditSourceOption | None = None
    below_days: int | None = None
    dist_52w_pct: float | None = None
    rsp_spy_20d_pct: float | None = None
    rsp_pct63_max: float | None = None

    def __post_init__(self) -> None:
        _check_opt_int("cooldown_days", self.cooldown_days, 5, 60)
        _check_opt_float("spx_5d_drop_pct", self.spx_5d_drop_pct, -12.0, -3.0)
        _check_opt_float("vix_min", self.vix_min, 18.0, 45.0)
        _check_opt_float("breadth_max_pct", self.breadth_max_pct, 10.0, 35.0)
        _check_opt_float("ratio_max", self.ratio_max, 0.88, 1.00)
        _check_opt_int("confirm_days", self.confirm_days, 1, 5)
        _check_opt_float("chg_20d_bp", self.chg_20d_bp, 20.0, 120.0)
        _check_opt_float("pct_1y_min", self.pct_1y_min, 70.0, 95.0)
        if self.credit_source is not None and self.credit_source not in ("baa10y", "hy_oas"):
            raise ValueError(
                f"invalid credit_source: expected 'baa10y'|'hy_oas', got {self.credit_source!r}"
            )
        else:
            pass
        _check_opt_int("below_days", self.below_days, 1, 10)
        _check_opt_float("dist_52w_pct", self.dist_52w_pct, -5.0, 0.0)
        _check_opt_float("rsp_spy_20d_pct", self.rsp_spy_20d_pct, -6.0, -1.0)
        _check_opt_float("rsp_pct63_max", self.rsp_pct63_max, 5.0, 25.0)


@dataclass(frozen=True, slots=True)
class RegimeForwardStats:
    regime: RiskRegimeCode
    label_zh: str
    sample_count: int
    sample_count_20d: int
    sample_count_60d: int
    win_rate_20d: float | None
    win_rate_60d: float | None
    median_ret_20d: float | None
    median_ret_60d: float | None
    worst_dd_20d: float | None
    worst_dd_60d: float | None


@dataclass(frozen=True, slots=True)
class RiskRegimeSummary:
    regime: RiskRegimeCode
    label_zh: str
    macro_stress_state: ms.MacroStressState
    stressed_pillar_count: int
    available_pillar_count: int
    hysteresis_active: bool
    calm_streak: int
    exit_required_days: int
    summary_zh: str
    spx_close: float | None
    spx_vs_200dma_pct: float | None
    spx_above_200dma: bool | None
    rsp_spy_20d_pct: float | None
    rsp_spy_63d_pct_rank: float | None
    vix_level: float | None
    vix_vix3m_ratio: float | None
    vix_term_state: Literal["contango", "flat", "backwardation", "unknown"]
    breadth_above_50ma_pct: float | None
    sample_start: str | None
    sample_end: str | None
    forward_stats: tuple[RegimeForwardStats, ...]


@dataclass(frozen=True, slots=True)
class RiskEventReport:
    id: str
    name_zh: str
    category: EventCategory
    status: EventStatus
    rule_zh: str
    live_reading_zh: str
    distance_zh: str
    missing_reason: str | None
    source_used: str | None
    n_triggers: int
    sample_start: str | None
    sample_end: str | None
    sample_obs: int
    short_sample: bool
    cooldown_days: int
    last_triggered_date: str | None
    win_rate_10d: float | None
    win_rate_20d: float | None
    win_rate_60d: float | None
    median_ret_10d: float | None
    median_ret_20d: float | None
    median_ret_60d: float | None
    worst_dd_20d: float | None
    worst_dd_60d: float | None
    trigger_dates: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SpxChartSeries:
    dates: tuple[str, ...]
    closes: tuple[float, ...]
    sma200: tuple[float | None, ...]


@dataclass(frozen=True, slots=True)
class RiskSignalsResult:
    version: str
    as_of: str | None
    cooldown_days: int
    sample_start: str | None
    sample_end: str | None
    summary: RiskRegimeSummary
    events: tuple[RiskEventReport, ...]
    spx_series: SpxChartSeries
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EventTriggerEpisode:
    date: str
    spx_close: float
    indicator_value: float | None
    indicator_label_zh: str
    ret_5d: float | None
    ret_10d: float | None
    ret_20d: float | None
    ret_60d: float | None
    max_dd_20d: float | None
    max_dd_60d: float | None
    is_complete_60d: bool


@dataclass(frozen=True, slots=True)
class EventStudyPathPoint:
    day: int
    median_pct: float
    p25_pct: float
    p75_pct: float
    worst_pct: float


@dataclass(frozen=True, slots=True)
class ActiveEpisodePoint:
    day: int
    ret_pct: float


@dataclass(frozen=True, slots=True)
class ActiveEpisodePath:
    trigger_date: str
    points: tuple[ActiveEpisodePoint, ...]


@dataclass(frozen=True, slots=True)
class IndicatorSubSeries:
    name_zh: str
    unit: str
    threshold: float | None
    dates: tuple[str, ...]
    values: tuple[float | None, ...]


@dataclass(frozen=True, slots=True)
class EventDetailResult:
    version: str
    as_of: str | None
    range_key: EventRangeKey
    event: RiskEventReport
    n_10d: int
    n_20d: int
    n_60d: int
    n_complete_60d: int
    episodes: tuple[EventTriggerEpisode, ...]
    event_study_path: tuple[EventStudyPathPoint, ...]
    active_episode_path: ActiveEpisodePath | None
    spx_series: SpxChartSeries
    indicator_series: IndicatorSubSeries
    default_params: dict[str, Any]
    applied_params: dict[str, Any]
    exploratory_only: bool
    low_sample_warning: str | None
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _EventEvalContext:
    eff_as_of: str
    spx_dates: tuple[str, ...]
    spx_closes: tuple[float, ...]
    spx_sma200: tuple[float | None, ...]
    spx_high20: tuple[float | None, ...]
    spx_high252: tuple[float | None, ...]
    spx_1d: tuple[float | None, ...]
    spx_5d: tuple[float | None, ...]
    vix_aligned: tuple[tuple[str, float] | None, ...]
    vix_meta_by_date: dict[str, tuple[float, float | None, float | None]]
    vix_ratio_spx: tuple[float | None, ...]
    vix_ratio_obs_dates: tuple[str, ...]
    breadth_aligned: tuple[tuple[str, float] | None, ...]
    ratio_aligned: tuple[tuple[str, float] | None, ...]
    ratio_meta_by_date: dict[str, tuple[float, float | None, float | None]]
    hy_clean: tuple[tuple[str, float], ...]
    baa_clean: tuple[tuple[str, float], ...]


@dataclass(frozen=True, slots=True)
class _DetectedEvent:
    report: RiskEventReport
    dedup_idx: tuple[int, ...]
    n_10d: int
    n_20d: int
    n_60d: int
    indicator_name_zh: str
    indicator_unit: str
    indicator_threshold: float | None
    indicator_values: tuple[float | None, ...]
    episode_meta: dict[int, tuple[float | None, str]]
    default_params: dict[str, Any]
    applied_params: dict[str, Any]
    warnings: tuple[str, ...]


_STRESS_TO_REGIME: dict[ms.MacroStressState, RiskRegimeCode] = {
    "normal": "GREEN",
    "caution": "YELLOW",
    "high": "RED",
}


def _map_stress_state(state: ms.MacroStressState) -> RiskRegimeCode:
    return _STRESS_TO_REGIME.get(state, "UNKNOWN")


def _median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    else:
        pass
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return ordered[mid]
    else:
        return 0.5 * (ordered[mid - 1] + ordered[mid])


def _percentile(sorted_vals: Sequence[float], pct: float) -> float:
    n = len(sorted_vals)
    if n == 1:
        return float(sorted_vals[0])
    else:
        pass
    pos = (pct / 100.0) * float(n - 1)
    lo = int(math.floor(pos))
    hi = min(n - 1, lo + 1)
    frac = pos - float(lo)
    return float(sorted_vals[lo]) * (1.0 - frac) + float(sorted_vals[hi]) * frac


def _round_opt(value: float | None, digits: int = 2) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    else:
        return round(value, digits)


def _fmt_num(value: float | None, suffix: str = "", digits: int = 2, signed: bool = False) -> str:
    if value is None or not math.isfinite(value):
        return "缺失"
    else:
        fmt = f"{{:{'+' if signed else ''}.{digits}f}}{{}}"
        return fmt.format(value, suffix)


def _align_as_of_series(
    spx_dates: Sequence[str],
    series: Sequence[tuple[str, float]],
    *,
    max_lag_days: int = MAX_LAG_CALENDAR_DAYS,
) -> list[tuple[str, float] | None]:
    """Align auxiliary series causally onto SPX sessions (`obs_date <= day`, non-stale)."""
    out: list[tuple[str, float] | None] = []
    ptr = 0
    last: tuple[str, float] | None = None
    n_aux = len(series)
    for day in spx_dates:
        while ptr < n_aux and series[ptr][0] <= day:
            last = series[ptr]
            ptr += 1
        if last is not None and not ms._is_stale(last[0], day, max_lag_days):
            out.append(last)
        else:
            out.append(None)
    return out


def _compute_sma(values: Sequence[float], window: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if window <= 0 or n < window:
        return out
    else:
        pass
    running = 0.0
    for idx, val in enumerate(values):
        running += val
        if idx >= window:
            running -= values[idx - window]
        else:
            pass
        if idx >= window - 1:
            out[idx] = running / float(window)
        else:
            pass
    return out


def _compute_rolling_max(values: Sequence[float], window: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if window <= 0 or n < window:
        return out
    else:
        pass
    for idx in range(window - 1, n):
        out[idx] = max(values[idx - window + 1 : idx + 1])
    return out


def _causal_mid_rank_pct(window_vals: Sequence[float], target: float) -> float | None:
    n = len(window_vals)
    if n == 0 or not math.isfinite(target):
        return None
    else:
        pass
    less = 0
    equal = 0
    for val in window_vals:
        if val < target:
            less += 1
        elif val == target:
            equal += 1
        else:
            pass
    return (float(less) + 0.5 * float(equal)) / float(n) * 100.0


def _dedupe_trigger_indices(raw_flags: Sequence[bool], cooldown_days: int) -> list[int]:
    """Enforce strict `cooldown_days`-trading-day deduplication on boolean trigger series."""
    out: list[int] = []
    last_idx: int | None = None
    eff_cd = max(1, int(cooldown_days))
    for idx, fired in enumerate(raw_flags):
        if fired and (last_idx is None or (idx - last_idx) >= eff_cd):
            out.append(idx)
            last_idx = idx
        else:
            pass
    return out


def _forward_return_pct(closes: Sequence[float], idx: int, horizon: int) -> float | None:
    if horizon <= 0 or idx < 0 or idx + horizon >= len(closes):
        return None
    else:
        pass
    base = closes[idx]
    fwd = closes[idx + horizon]
    if base <= 0.0 or not math.isfinite(base) or not math.isfinite(fwd):
        return None
    else:
        return (fwd / base - 1.0) * 100.0


def _forward_worst_dd_pct(closes: Sequence[float], idx: int, horizon: int) -> float | None:
    if horizon <= 0 or idx < 0 or idx + horizon >= len(closes):
        return None
    else:
        pass
    base = closes[idx]
    if base <= 0.0 or not math.isfinite(base):
        return None
    else:
        pass
    trough = min(closes[idx + 1 : idx + horizon + 1])
    if not math.isfinite(trough):
        return None
    else:
        return (trough / base - 1.0) * 100.0


def _aggregate_forward_stats(
    closes: Sequence[float],
    indices: Sequence[int],
    horizon: int,
) -> tuple[int, float | None, float | None, float | None]:
    rets: list[float] = []
    dds: list[float] = []
    for idx in indices:
        ret = _forward_return_pct(closes, idx, horizon)
        dd = _forward_worst_dd_pct(closes, idx, horizon)
        if ret is not None and dd is not None:
            rets.append(ret)
            dds.append(dd)
        else:
            pass
    if not rets:
        return 0, None, None, None
    else:
        wins = sum(1 for r in rets if r > 0.0)
        win_rate = round(100.0 * float(wins) / float(len(rets)), 1)
        med_ret = _round_opt(_median(rets), 2)
        worst_dd = _round_opt(min(dds), 2)
        return len(rets), win_rate, med_ret, worst_dd


def _build_event_report(
    *,
    event_id: str,
    name_zh: str,
    category: EventCategory,
    raw_flags: Sequence[bool],
    approaching_now: bool,
    rule_zh: str,
    live_reading_zh: str,
    distance_zh: str,
    missing_reason: str | None,
    source_used: str | None,
    spx_dates: Sequence[str],
    spx_closes: Sequence[float],
    sample_start: str | None,
    sample_end: str | None,
    sample_obs: int,
    cooldown_days: int,
) -> tuple[RiskEventReport, tuple[int, ...], int, int, int]:
    dedup_idx = _dedupe_trigger_indices(raw_flags, cooldown_days)
    trigger_dates = tuple(spx_dates[i] for i in dedup_idx)
    if raw_flags and raw_flags[-1]:
        status: EventStatus = "triggered"
    elif approaching_now:
        status = "approaching"
    else:
        status = "inactive"

    n10, wr10, med10, _ = _aggregate_forward_stats(spx_closes, dedup_idx, 10)
    n20, wr20, med20, wdd20 = _aggregate_forward_stats(spx_closes, dedup_idx, 20)
    n60, wr60, med60, wdd60 = _aggregate_forward_stats(spx_closes, dedup_idx, 60)
    short_sample = (
        (sample_obs < SHORT_SAMPLE_MIN_OBS)
        or (len(dedup_idx) < SHORT_SAMPLE_MIN_TRIGGERS)
        or (n60 < SHORT_SAMPLE_MIN_COMPLETE_60D)
    )

    report = RiskEventReport(
        id=event_id,
        name_zh=name_zh,
        category=category,
        status=status,
        rule_zh=rule_zh,
        live_reading_zh=live_reading_zh,
        distance_zh=distance_zh,
        missing_reason=missing_reason,
        source_used=source_used,
        n_triggers=len(dedup_idx),
        sample_start=sample_start,
        sample_end=sample_end,
        sample_obs=sample_obs,
        short_sample=short_sample,
        cooldown_days=max(1, int(cooldown_days)),
        last_triggered_date=trigger_dates[-1] if trigger_dates else None,
        win_rate_10d=wr10,
        win_rate_20d=wr20,
        win_rate_60d=wr60,
        median_ret_10d=med10,
        median_ret_20d=med20,
        median_ret_60d=med60,
        worst_dd_20d=wdd20,
        worst_dd_60d=wdd60,
        trigger_dates=trigger_dates,
    )
    return report, tuple(dedup_idx), n10, n20, n60


def _compute_pct_changes(values: Sequence[float], lag: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if lag <= 0 or n <= lag:
        return out
    else:
        pass
    for idx in range(lag, n):
        prev = values[idx - lag]
        cur = values[idx]
        if prev > 0.0 and math.isfinite(prev) and math.isfinite(cur):
            out[idx] = (cur / prev - 1.0) * 100.0
        else:
            out[idx] = None
    return out


def _select_credit_series(
    hy_clean: Sequence[tuple[str, float]],
    baa_clean: Sequence[tuple[str, float]],
    eff_as_of: str,
    *,
    preferred_source: CreditSourceOption | None = None,
) -> tuple[str | None, Sequence[tuple[str, float]], str | None]:
    """Select one consistent credit series (long-sample `BAA10Y` default, fallback `HY_OAS`)."""
    baa_valid = len(baa_clean) >= CREDIT_MIN_HISTORY_OBS
    hy_valid = len(hy_clean) >= CREDIT_MIN_HISTORY_OBS
    baa_fresh = baa_valid and not ms._is_stale(baa_clean[-1][0], eff_as_of, MAX_LAG_CALENDAR_DAYS)
    hy_fresh = hy_valid and not ms._is_stale(hy_clean[-1][0], eff_as_of, MAX_LAG_CALENDAR_DAYS)

    if preferred_source == "hy_oas":
        if hy_fresh:
            return "HY_OAS", hy_clean, None
        elif hy_valid:
            return "HY_OAS", hy_clean, "高收益利差数据略滞后，仅展示历史触发"
        elif baa_fresh:
            return (
                "BAA10Y",
                baa_clean,
                "高收益利差样本不足，已回退至投资级信用利差 (BAA10Y)",
            )
        elif baa_valid:
            return (
                "BAA10Y",
                baa_clean,
                "高收益利差样本不足且投资级信用利差 (BAA10Y) 略滞后",
            )
        else:
            return None, (), "投资级信用利差 (BAA10Y) 与高收益利差均缺乏 ≥253 日有效历史样本"
    else:
        pass

    prefer_baa_default = (preferred_source == "baa10y") or (
        baa_valid and (not hy_valid or len(baa_clean) >= len(hy_clean))
    )
    if prefer_baa_default and baa_fresh:
        return "BAA10Y", baa_clean, None
    elif not prefer_baa_default and hy_fresh:
        return "HY_OAS", hy_clean, None
    elif baa_fresh:
        return "BAA10Y", baa_clean, None
    elif hy_fresh:
        note = (
            "投资级信用利差 (BAA10Y) 样本不足或滞后，已回退至高收益利差"
            if preferred_source == "baa10y" or not baa_valid
            else None
        )
        return "HY_OAS", hy_clean, note
    elif prefer_baa_default and baa_valid:
        return "BAA10Y", baa_clean, "投资级信用利差 (BAA10Y) 数据略滞后，仅展示历史触发"
    elif hy_valid:
        return "HY_OAS", hy_clean, "高收益利差数据略滞后，仅展示历史触发"
    elif baa_valid:
        return "BAA10Y", baa_clean, "投资级信用利差 (BAA10Y) 数据略滞后，仅展示历史触发"
    else:
        return None, (), "投资级信用利差 (BAA10Y) 与高收益利差均缺乏 ≥253 日有效历史样本"


def _evaluate_credit_metrics(
    credit_series: Sequence[tuple[str, float]],
) -> list[tuple[str, float, float | None, float | None]]:
    """Return `(date, val, chg_20d_bp, pct_1y)` using strictly causal trailing 252-obs window."""
    vals = [v for _, v in credit_series]
    out: list[tuple[str, float, float | None, float | None]] = []
    for idx, (day, val) in enumerate(credit_series):
        chg_bp: float | None = (val - vals[idx - 20]) * 100.0 if idx >= 20 else None
        if idx >= 252:
            pct_1y = _causal_mid_rank_pct(vals[idx - 252 : idx + 1], val)
            out.append((day, val, chg_bp, pct_1y))
        else:
            out.append((day, val, chg_bp, None))
    return out


def _empty_result(as_of: str | None, cooldown_days: int) -> RiskSignalsResult:
    empty_summary = RiskRegimeSummary(
        regime="UNKNOWN",
        label_zh=REGIME_LABELS_ZH["UNKNOWN"],
        macro_stress_state="unknown",
        stressed_pillar_count=0,
        available_pillar_count=0,
        hysteresis_active=False,
        calm_streak=0,
        exit_required_days=ms.EXIT_HYSTERESIS_DAYS,
        summary_zh="缺乏有效 SPX 日线数据，无法计算系统风险状态与拐点事件。",
        spx_close=None,
        spx_vs_200dma_pct=None,
        spx_above_200dma=None,
        rsp_spy_20d_pct=None,
        rsp_spy_63d_pct_rank=None,
        vix_level=None,
        vix_vix3m_ratio=None,
        vix_term_state="unknown",
        breadth_above_50ma_pct=None,
        sample_start=None,
        sample_end=None,
        forward_stats=tuple(
            RegimeForwardStats(
                regime=code,
                label_zh=REGIME_LABELS_ZH[code],
                sample_count=0,
                sample_count_20d=0,
                sample_count_60d=0,
                win_rate_20d=None,
                win_rate_60d=None,
                median_ret_20d=None,
                median_ret_60d=None,
                worst_dd_20d=None,
                worst_dd_60d=None,
            )
            for code in ("GREEN", "YELLOW", "RED")
        ),
    )
    return RiskSignalsResult(
        version=RISK_SIGNALS_VERSION,
        as_of=as_of[:10] if as_of is not None else None,
        cooldown_days=max(1, int(cooldown_days)),
        sample_start=None,
        sample_end=None,
        summary=empty_summary,
        events=(),
        spx_series=SpxChartSeries(dates=(), closes=(), sma200=()),
        warnings=("缺乏有效 SPX 日线数据",),
    )


def _vix_term_state(ratio: float | None) -> Literal["contango", "flat", "backwardation", "unknown"]:
    if ratio is None or not math.isfinite(ratio):
        return "unknown"
    elif ratio >= 1.0:
        return "backwardation"
    elif ratio >= 0.95:
        return "flat"
    else:
        return "contango"


def _prepare_eval_context(
    *,
    spx: Sequence[tuple[str, float]] | None,
    vix: Sequence[tuple[str, float]] | None,
    vix3m: Sequence[tuple[str, float]] | None,
    rsp: Sequence[tuple[str, float]] | None,
    spy: Sequence[tuple[str, float]] | None,
    breadth_above_50ma_pct: Sequence[tuple[str, float]] | None,
    hy_oas: Sequence[tuple[str, float]] | None,
    baa10y: Sequence[tuple[str, float]] | None,
    as_of: str | None,
) -> _EventEvalContext | None:
    spx_clean = ms._clean_series(spx, as_of=as_of, positive_only=True)
    if not spx_clean:
        return None
    else:
        pass
    eff_as_of = as_of[:10] if as_of is not None else spx_clean[-1][0]
    spx_dates = [d for d, _ in spx_clean]
    spx_closes = [v for _, v in spx_clean]
    n = len(spx_clean)

    vix_clean = ms._clean_series(vix, as_of=eff_as_of, positive_only=True)
    vix3m_clean = ms._clean_series(vix3m, as_of=eff_as_of, positive_only=True)
    rsp_clean = ms._clean_series(rsp, as_of=eff_as_of, positive_only=True)
    spy_clean = ms._clean_series(spy, as_of=eff_as_of, positive_only=True)
    breadth_clean = ms._clean_series(breadth_above_50ma_pct, as_of=eff_as_of)
    hy_clean = ms._clean_series(hy_oas, as_of=eff_as_of)
    baa_clean = ms._clean_series(baa10y, as_of=eff_as_of)

    spx_sma200 = _compute_sma(spx_closes, 200)
    spx_high20 = _compute_rolling_max(spx_closes, 20)
    spx_high252 = _compute_rolling_max(spx_closes, 252)
    spx_1d = _compute_pct_changes(spx_closes, 1)
    spx_5d = _compute_pct_changes(spx_closes, 5)

    vix_aligned = _align_as_of_series(spx_dates, vix_clean)
    vix3m_aligned = _align_as_of_series(spx_dates, vix3m_clean)
    breadth_aligned = _align_as_of_series(spx_dates, breadth_clean)

    vix_vals = [v for _, v in vix_clean]
    vix_1d_raw = _compute_pct_changes(vix_vals, 1)
    vix_5d_raw = _compute_pct_changes(vix_vals, 5)
    vix_meta_by_date: dict[str, tuple[float, float | None, float | None]] = {
        vix_clean[i][0]: (vix_vals[i], vix_1d_raw[i], vix_5d_raw[i]) for i in range(len(vix_clean))
    }

    ratio_clean = ms._derive_ratio(rsp_clean, spy_clean)
    ratio_vals = [v for _, v in ratio_clean]
    ratio_20d_raw = _compute_pct_changes(ratio_vals, 20)
    ratio_derived: list[tuple[str, float]] = []
    ratio_meta_by_date: dict[str, tuple[float, float | None, float | None]] = {}
    for i, (day, rv) in enumerate(ratio_clean):
        ratio_derived.append((day, rv))
        pct63 = _causal_mid_rank_pct(ratio_vals[i - 62 : i + 1], rv) if i >= 62 else None
        ratio_meta_by_date[day] = (rv, ratio_20d_raw[i], pct63)
    ratio_aligned = _align_as_of_series(spx_dates, ratio_derived)

    vix_ratio_spx: list[float | None] = []
    vix_ratio_obs_dates: list[str] = []
    for i in range(n):
        va = vix_aligned[i]
        v3 = vix3m_aligned[i]
        if va is not None and v3 is not None and v3[1] > 0.0:
            vix_ratio_spx.append(va[1] / v3[1])
            vix_ratio_obs_dates.append(spx_dates[i])
        else:
            vix_ratio_spx.append(None)

    return _EventEvalContext(
        eff_as_of=eff_as_of,
        spx_dates=tuple(spx_dates),
        spx_closes=tuple(spx_closes),
        spx_sma200=tuple(spx_sma200),
        spx_high20=tuple(spx_high20),
        spx_high252=tuple(spx_high252),
        spx_1d=tuple(spx_1d),
        spx_5d=tuple(spx_5d),
        vix_aligned=tuple(vix_aligned),
        vix_meta_by_date=vix_meta_by_date,
        vix_ratio_spx=tuple(vix_ratio_spx),
        vix_ratio_obs_dates=tuple(vix_ratio_obs_dates),
        breadth_aligned=tuple(breadth_aligned),
        ratio_aligned=tuple(ratio_aligned),
        ratio_meta_by_date=ratio_meta_by_date,
        hy_clean=tuple(hy_clean),
        baa_clean=tuple(baa_clean),
    )


def _detect_panic_washout(
    ctx: _EventEvalContext,
    overrides: EventParamOverrides,
) -> _DetectedEvent:
    n = len(ctx.spx_dates)
    eff_cd = overrides.cooldown_days
    spx_drop_thr = (
        overrides.spx_5d_drop_pct
        if overrides.spx_5d_drop_pct is not None
        else DEFAULT_PANIC_SPX_5D_DROP_PCT
    )
    vix_min_thr = overrides.vix_min if overrides.vix_min is not None else DEFAULT_PANIC_VIX_MIN

    flags: list[bool] = [False] * n
    obs_dates: list[str] = []
    ind_vals: list[float | None] = [None] * n
    ep_meta: dict[int, tuple[float | None, str]] = {}

    for i in range(n):
        s5 = ctx.spx_5d[i]
        s1 = ctx.spx_1d[i]
        va = ctx.vix_aligned[i]
        if va is not None:
            ind_vals[i] = va[1]
        else:
            pass
        if s5 is None or s1 is None or va is None:
            continue
        else:
            pass
        v_level, v1, _v5 = ctx.vix_meta_by_date[va[0]]
        if v1 is None:
            continue
        else:
            pass
        obs_dates.append(ctx.spx_dates[i])
        fired = s5 <= spx_drop_thr and v_level >= vix_min_thr and (s1 > 0.0 or v1 < 0.0)
        flags[i] = fired
        if fired:
            ep_meta[i] = (
                round(v_level, 2),
                f"VIX {v_level:.1f} · SPX 5日 {s5:+.1f}%",
            )
        else:
            pass

    last_s5 = ctx.spx_5d[-1]
    last_s1 = ctx.spx_1d[-1]
    last_va = ctx.vix_aligned[-1]
    last_v_info = ctx.vix_meta_by_date[last_va[0]] if last_va is not None else None
    if last_s5 is None or last_s1 is None or last_v_info is None or last_v_info[1] is None:
        approaching = False
        live = "数据不足（缺少 SPX 5日或 VIX 数据）"
        dist = "无法评估距离"
        miss: str | None = "missing_spx_or_vix_5d"
    else:
        vl, v1l, v5l = last_v_info
        assert v1l is not None
        approaching = (
            (not flags[-1]) and last_s5 <= (spx_drop_thr + 2.0) and vl >= (vix_min_thr - 4.0)
        )
        v5_txt = _fmt_num(v5l, "%", 1, True) if v5l is not None else "缺失"
        live = (
            f"SPX 5日 {_fmt_num(last_s5, '%', 2, True)} / 单日 {_fmt_num(last_s1, '%', 2, True)} · "
            f"VIX {_fmt_num(vl, '', 2)}（5日 {v5_txt}，单日 {_fmt_num(v1l, '%', 1, True)}）"
        )
        if flags[-1]:
            dist = "已满足恐慌出清企稳条件"
        else:
            spx_gap = last_s5 - spx_drop_thr
            vix_gap = vix_min_thr - vl
            dist = (
                f"SPX 5日距 {spx_drop_thr:.1f}% 差 {spx_gap:+.2f}pp；"
                f"VIX 距 {vix_min_thr:.0f} 差 {vix_gap:+.2f}"
            )
        miss = None

    report, dedup_idx, n10, n20, n60 = _build_event_report(
        event_id="panic_washout",
        name_zh="恐慌抛售出清",
        category="inflection",
        raw_flags=flags,
        approaching_now=approaching,
        rule_zh=(
            f"SPX 5日跌幅 ≤ {spx_drop_thr:.1f}% 且 VIX ≥ {vix_min_thr:.0f}，"
            "且出现企稳信号（SPX 单日转涨或 VIX 回落）"
        ),
        live_reading_zh=live,
        distance_zh=dist,
        missing_reason=miss,
        source_used="SPX+VIX",
        spx_dates=ctx.spx_dates,
        spx_closes=ctx.spx_closes,
        sample_start=obs_dates[0] if obs_dates else None,
        sample_end=obs_dates[-1] if obs_dates else None,
        sample_obs=len(obs_dates),
        cooldown_days=eff_cd,
    )
    return _DetectedEvent(
        report=report,
        dedup_idx=dedup_idx,
        n_10d=n10,
        n_20d=n20,
        n_60d=n60,
        indicator_name_zh="VIX 恐慌指数",
        indicator_unit="点",
        indicator_threshold=vix_min_thr,
        indicator_values=tuple(ind_vals),
        episode_meta=ep_meta,
        default_params=dict(DEFAULT_EVENT_PARAMS["panic_washout"]),
        applied_params={
            "cooldown_days": eff_cd,
            "spx_5d_drop_pct": spx_drop_thr,
            "vix_min": vix_min_thr,
        },
        warnings=(),
    )


def _detect_breadth_washout(
    ctx: _EventEvalContext,
    overrides: EventParamOverrides,
) -> _DetectedEvent:
    n = len(ctx.spx_dates)
    eff_cd = overrides.cooldown_days
    b_thr = (
        overrides.breadth_max_pct
        if overrides.breadth_max_pct is not None
        else DEFAULT_BREADTH_MAX_PCT
    )

    flags: list[bool] = [False] * n
    obs_dates: list[str] = []
    ind_vals: list[float | None] = [None] * n
    ep_meta: dict[int, tuple[float | None, str]] = {}

    for i in range(n):
        ba = ctx.breadth_aligned[i]
        if ba is None:
            continue
        else:
            pass
        bval = ba[1]
        ind_vals[i] = bval
        obs_dates.append(ctx.spx_dates[i])
        fired = bval < b_thr
        flags[i] = fired
        if fired:
            ep_meta[i] = (round(bval, 1), f"50日线广度 {bval:.1f}%")
        else:
            pass

    last_ba = ctx.breadth_aligned[-1]
    if last_ba is None:
        approaching = False
        live = "数据不足（标普500 站上 50 日线广度覆盖未达门禁或缺失）"
        dist = "无法评估距离"
        miss: str | None = "missing_breadth_50ma"
    else:
        bval_last = last_ba[1]
        approaching = (not flags[-1]) and bval_last < (b_thr + 10.0)
        live = f"标普500 > 50日线占比 {bval_last:.1f}%（样本 {len(obs_dates)} 日）"
        dist = (
            f"已跌破 {b_thr:.0f}% 冰点阈值"
            if flags[-1]
            else f"距 <{b_thr:.0f}% 冰点差 {bval_last - b_thr:+.1f}pp"
        )
        miss = None

    report, dedup_idx, n10, n20, n60 = _build_event_report(
        event_id="breadth_washout_50ma",
        name_zh="50MA 广度冰点",
        category="inflection",
        raw_flags=flags,
        approaching_now=approaching,
        rule_zh=(
            f"标普500 站上 50 日均线成分股占比 < {b_thr:.0f}%（仅采用因果有效广度历史，"
            f"{eff_cd} 日冷却去重）"
        ),
        live_reading_zh=live,
        distance_zh=dist,
        missing_reason=miss,
        source_used="SP500_BREADTH_50MA",
        spx_dates=ctx.spx_dates,
        spx_closes=ctx.spx_closes,
        sample_start=obs_dates[0] if obs_dates else None,
        sample_end=obs_dates[-1] if obs_dates else None,
        sample_obs=len(obs_dates),
        cooldown_days=eff_cd,
    )
    warns: list[str] = []
    if len(obs_dates) < SHORT_SAMPLE_MIN_OBS and obs_dates:
        warns.append(
            f"50MA 广度冰点有效样本仅 {len(obs_dates)} 日（<{SHORT_SAMPLE_MIN_OBS} 日），样本期偏短"
        )
    else:
        pass
    return _DetectedEvent(
        report=report,
        dedup_idx=dedup_idx,
        n_10d=n10,
        n_20d=n20,
        n_60d=n60,
        indicator_name_zh="标普500 站上 50 日线占比",
        indicator_unit="%",
        indicator_threshold=b_thr,
        indicator_values=tuple(ind_vals),
        episode_meta=ep_meta,
        default_params=dict(DEFAULT_EVENT_PARAMS["breadth_washout_50ma"]),
        applied_params={"cooldown_days": eff_cd, "breadth_max_pct": b_thr},
        warnings=tuple(warns),
    )


def _detect_vix_inversion_exit(
    ctx: _EventEvalContext,
    overrides: EventParamOverrides,
) -> _DetectedEvent:
    n = len(ctx.spx_dates)
    eff_cd = overrides.cooldown_days
    ratio_max = overrides.ratio_max if overrides.ratio_max is not None else DEFAULT_VIX_RATIO_MAX
    confirm_days = (
        overrides.confirm_days if overrides.confirm_days is not None else DEFAULT_VIX_CONFIRM_DAYS
    )

    flags: list[bool] = [False] * n
    ep_meta: dict[int, tuple[float | None, str]] = {}

    for i in range(confirm_days, n):
        streak_ok = True
        for k in range(i - confirm_days + 1, i + 1):
            rk = ctx.vix_ratio_spx[k]
            if rk is None or rk >= ratio_max:
                streak_ok = False
                break
            else:
                pass
        if not streak_ok:
            continue
        else:
            pass
        start_k = max(0, i - 20)
        had_inv = any(
            ctx.vix_ratio_spx[k] is not None and float(ctx.vix_ratio_spx[k]) >= 1.0  # type: ignore[arg-type]
            for k in range(start_k, i)
        )
        if had_inv:
            flags[i] = True
            cur_r = float(ctx.vix_ratio_spx[i])  # type: ignore[arg-type]
            ep_meta[i] = (round(cur_r, 3), f"VIX/VIX3M {cur_r:.3f}")
        else:
            pass

    last_vr = ctx.vix_ratio_spx[-1]
    prev_vr = ctx.vix_ratio_spx[-2] if n >= 2 else None
    recent_inv_20 = any(
        ctx.vix_ratio_spx[k] is not None and float(ctx.vix_ratio_spx[k]) >= 1.0  # type: ignore[arg-type]
        for k in range(max(0, n - 21), max(0, n - 1))
    )
    if last_vr is None:
        approaching = False
        live = "数据不足（缺少 VIX 或 VIX3M）"
        dist = "无法评估距离"
        miss: str | None = "missing_vix_or_vix3m"
    else:
        approaching = (not flags[-1]) and recent_inv_20 and last_vr < min(1.0, ratio_max + 0.03)
        inv_tag = "近 20 日曾倒挂 (≥1.00)" if recent_inv_20 else "近 20 日未倒挂"
        prev_txt = _fmt_num(prev_vr, "", 3) if prev_vr is not None else "缺失"
        live = f"VIX/VIX3M = {last_vr:.3f}（前日 {prev_txt}，{inv_tag}）"
        if flags[-1]:
            dist = f"已满足连续 {confirm_days} 日 <{ratio_max:.2f} 倒挂解除条件"
        elif recent_inv_20:
            dist = (
                f"距 <{ratio_max:.2f} 差 {last_vr - ratio_max:+.3f}"
                f"（需连续 {confirm_days} 日收盘 <{ratio_max:.2f}）"
            )
        else:
            dist = f"近 20 日未发生倒挂（当前距 1.00 差 {last_vr - 1.0:+.3f}）"
        miss = None

    report, dedup_idx, n10, n20, n60 = _build_event_report(
        event_id="vix_inversion_exit",
        name_zh="VIX 倒挂解除",
        category="inflection",
        raw_flags=flags,
        approaching_now=approaching,
        rule_zh=(
            f"前 20 个交易日内 VIX/VIX3M 曾 ≥ 1.00，且当前连续 {confirm_days} 日收盘 "
            f"< {ratio_max:.2f}"
        ),
        live_reading_zh=live,
        distance_zh=dist,
        missing_reason=miss,
        source_used="VIX+VIX3M",
        spx_dates=ctx.spx_dates,
        spx_closes=ctx.spx_closes,
        sample_start=ctx.vix_ratio_obs_dates[0] if ctx.vix_ratio_obs_dates else None,
        sample_end=ctx.vix_ratio_obs_dates[-1] if ctx.vix_ratio_obs_dates else None,
        sample_obs=len(ctx.vix_ratio_obs_dates),
        cooldown_days=eff_cd,
    )
    return _DetectedEvent(
        report=report,
        dedup_idx=dedup_idx,
        n_10d=n10,
        n_20d=n20,
        n_60d=n60,
        indicator_name_zh="VIX / VIX3M 期限比值",
        indicator_unit="×",
        indicator_threshold=ratio_max,
        indicator_values=ctx.vix_ratio_spx,
        episode_meta=ep_meta,
        default_params=dict(DEFAULT_EVENT_PARAMS["vix_inversion_exit"]),
        applied_params={
            "cooldown_days": eff_cd,
            "ratio_max": ratio_max,
            "confirm_days": confirm_days,
        },
        warnings=(),
    )


def _credit_label_zh(source_code: str | None) -> str:
    if source_code == "HY_OAS":
        return "高收益利差"
    else:
        return "投资级信用利差 (BAA10Y)"


def _secondary_credit_ref_zh(
    primary_src: str | None,
    hy_clean: Sequence[tuple[str, float]],
    baa_clean: Sequence[tuple[str, float]],
    eff_as_of: str,
) -> str:
    if primary_src == "BAA10Y" and hy_clean:
        hy_day, hy_val = hy_clean[-1]
        if not ms._is_stale(hy_day, eff_as_of, MAX_LAG_CALENDAR_DAYS):
            if len(hy_clean) >= 21:
                hy_bp = (hy_val - hy_clean[-21][1]) * 100.0
                return f"；高收益利差 {hy_val:.2f}%（20日 {hy_bp:+.0f}bp）"
            else:
                return f"；高收益利差 {hy_val:.2f}%"
        else:
            pass
    elif primary_src == "HY_OAS" and baa_clean:
        baa_day, baa_val = baa_clean[-1]
        if not ms._is_stale(baa_day, eff_as_of, MAX_LAG_CALENDAR_DAYS):
            return f"；投资级信用利差 (BAA10Y) {baa_val:.2f}%"
        else:
            pass
    else:
        pass
    return ""


def _detect_credit_stress_spike(
    ctx: _EventEvalContext,
    overrides: EventParamOverrides,
) -> _DetectedEvent:
    n = len(ctx.spx_dates)
    eff_cd = overrides.cooldown_days
    chg_thr = (
        overrides.chg_20d_bp if overrides.chg_20d_bp is not None else DEFAULT_CREDIT_CHG_20D_BP
    )
    pct_thr = (
        overrides.pct_1y_min if overrides.pct_1y_min is not None else DEFAULT_CREDIT_PCT_1Y_MIN
    )
    credit_src, credit_clean, credit_note = _select_credit_series(
        ctx.hy_clean,
        ctx.baa_clean,
        ctx.eff_as_of,
        preferred_source=overrides.credit_source,
    )
    warns: list[str] = [credit_note] if credit_note else []
    src_zh = _credit_label_zh(credit_src)

    flags: list[bool] = [False] * n
    obs_dates: list[str] = []
    ind_vals: list[float | None] = [None] * n
    ep_meta: dict[int, tuple[float | None, str]] = {}
    credit_meta: dict[str, tuple[float, float | None, float | None]] = {}
    credit_pairs: list[tuple[str, float]] = []

    if credit_src is not None:
        eval_rows = _evaluate_credit_metrics(credit_clean)
        for day, val, chg_bp, pct_1y in eval_rows:
            credit_meta[day] = (val, chg_bp, pct_1y)
            credit_pairs.append((day, val))
        credit_aligned = _align_as_of_series(ctx.spx_dates, credit_pairs)
        for i in range(n):
            ca = credit_aligned[i]
            if ca is None:
                continue
            else:
                pass
            val, chg_bp, pct_1y = credit_meta[ca[0]]
            if chg_bp is not None:
                ind_vals[i] = chg_bp
            else:
                pass
            if chg_bp is None or pct_1y is None:
                continue
            else:
                pass
            obs_dates.append(ctx.spx_dates[i])
            fired = chg_bp >= chg_thr and pct_1y >= pct_thr
            flags[i] = fired
            if fired:
                ep_meta[i] = (
                    round(chg_bp, 1),
                    f"{src_zh} {val:.2f}%（20日 {chg_bp:+.0f}bp · {pct_1y:.0f}分位）",
                )
            else:
                pass
        last_ca = credit_aligned[-1]
    else:
        last_ca = None

    sec_ref = _secondary_credit_ref_zh(credit_src, ctx.hy_clean, ctx.baa_clean, ctx.eff_as_of)
    if credit_src is None or last_ca is None:
        approaching = False
        live = "数据不足（投资级信用利差与高收益利差样本不足 253 日或滞后）"
        dist = "无法评估距离"
        miss: str | None = "missing_credit_spread_252d"
    else:
        cv, c_bp, c_pct = credit_meta[last_ca[0]]
        if c_bp is None or c_pct is None:
            approaching = False
            live = f"{src_zh} {cv:.2f}%（1年基准窗口不足）{sec_ref}"
            dist = "无法评估距离"
            miss = "insufficient_credit_baseline"
        else:
            approaching = (
                (not flags[-1]) and c_bp >= (chg_thr * 0.65) and c_pct >= max(50.0, pct_thr - 15.0)
            )
            live = f"{src_zh} {cv:.2f}%（20日 {c_bp:+.0f}bp · 近1年 {c_pct:.0f}分位）{sec_ref}"
            if flags[-1]:
                dist = "已触发信用利差走阔警报"
            else:
                dist = (
                    f"20日走阔距 +{chg_thr:.0f}bp 差 {chg_thr - c_bp:+.0f}bp；"
                    f"1年分位距 ≥{pct_thr:.0f} 分位差 {pct_thr - c_pct:+.0f}pp"
                )
            miss = None

    applied_src: CreditSourceOption = "hy_oas" if credit_src == "HY_OAS" else "baa10y"
    report, dedup_idx, n10, n20, n60 = _build_event_report(
        event_id="credit_stress_spike",
        name_zh="信用利差警报",
        category="risk",
        raw_flags=flags,
        approaching_now=approaching,
        rule_zh=(f"{src_zh} 20日走阔 ≥ +{chg_thr:.0f}bp 且处于近 1 年 ≥ {pct_thr:.0f} 分位"),
        live_reading_zh=live,
        distance_zh=dist,
        missing_reason=miss,
        source_used=credit_src,
        spx_dates=ctx.spx_dates,
        spx_closes=ctx.spx_closes,
        sample_start=obs_dates[0] if obs_dates else None,
        sample_end=obs_dates[-1] if obs_dates else None,
        sample_obs=len(obs_dates),
        cooldown_days=eff_cd,
    )
    return _DetectedEvent(
        report=report,
        dedup_idx=dedup_idx,
        n_10d=n10,
        n_20d=n20,
        n_60d=n60,
        indicator_name_zh=f"{src_zh} 20日变动",
        indicator_unit="bp",
        indicator_threshold=chg_thr,
        indicator_values=tuple(ind_vals),
        episode_meta=ep_meta,
        default_params=dict(DEFAULT_EVENT_PARAMS["credit_stress_spike"]),
        applied_params={
            "cooldown_days": eff_cd,
            "chg_20d_bp": chg_thr,
            "pct_1y_min": pct_thr,
            "credit_source": applied_src,
        },
        warnings=tuple(warns),
    )


def _detect_spx_200dma_break(
    ctx: _EventEvalContext,
    overrides: EventParamOverrides,
) -> _DetectedEvent:
    n = len(ctx.spx_dates)
    eff_cd = overrides.cooldown_days
    below_days = (
        overrides.below_days if overrides.below_days is not None else DEFAULT_SPX_BELOW_DAYS
    )

    flags: list[bool] = [False] * n
    obs_dates: list[str] = []
    ind_vals: list[float | None] = [None] * n
    ep_meta: dict[int, tuple[float | None, str]] = {}

    for i in range(n):
        sma_i = ctx.spx_sma200[i]
        hi20 = ctx.spx_high20[i]
        if sma_i is not None and sma_i > 0.0:
            ind_vals[i] = (ctx.spx_closes[i] / sma_i - 1.0) * 100.0
        else:
            pass
        if sma_i is None or hi20 is None or hi20 <= 0.0:
            continue
        else:
            pass
        obs_dates.append(ctx.spx_dates[i])
        if i >= below_days - 1:
            below_ok = True
            for k in range(i - below_days + 1, i + 1):
                sk = ctx.spx_sma200[k]
                if sk is None or ctx.spx_closes[k] >= sk:
                    below_ok = False
                    break
                else:
                    pass
            dd20 = (ctx.spx_closes[i] / hi20 - 1.0) * 100.0
            fired = below_ok and dd20 <= -5.0
            flags[i] = fired
            if fired:
                vs_val = ind_vals[i]
                vs_r = round(vs_val, 2) if vs_val is not None else None
                ep_meta[i] = (
                    vs_r,
                    f"相对200日线 {_fmt_num(vs_val, '%', 2, True)} · 20日回撤 {dd20:+.1f}%",
                )
            else:
                pass
        else:
            pass

    last_sma = ctx.spx_sma200[-1]
    last_hi20 = ctx.spx_high20[-1]
    if last_sma is None or last_hi20 is None or last_hi20 <= 0.0 or last_sma <= 0.0:
        approaching = False
        live = "数据不足（SPX 历史不足 200 交易日）"
        dist = "无法评估距离"
        miss: str | None = "insufficient_spx_200d"
    else:
        last_vs_200 = (ctx.spx_closes[-1] / last_sma - 1.0) * 100.0
        last_dd20 = (ctx.spx_closes[-1] / last_hi20 - 1.0) * 100.0
        approaching = (not flags[-1]) and last_vs_200 <= 1.5 and last_dd20 <= -3.5
        live = (
            f"SPX {ctx.spx_closes[-1]:.2f} vs 200日线 {last_sma:.2f} ({last_vs_200:+.2f}%) · "
            f"20日回撤 {last_dd20:+.2f}%"
        )
        if flags[-1]:
            dist = f"已连续 {below_days} 日收盘低于 200 日线且 20 日回撤 ≥5%"
        else:
            dist = f"距 200 日线 {last_vs_200:+.2f}%；20 日回撤距 -5.0% 差 {last_dd20 + 5.0:+.2f}pp"
        miss = None

    report, dedup_idx, n10, n20, n60 = _build_event_report(
        event_id="spx_200dma_break",
        name_zh="SPX 跌破 200DMA",
        category="risk",
        raw_flags=flags,
        approaching_now=approaching,
        rule_zh=f"SPX 连续 {below_days} 日收盘 < 200 日均线且自 20 日高点回撤 ≥ 5%",
        live_reading_zh=live,
        distance_zh=dist,
        missing_reason=miss,
        source_used="SPX",
        spx_dates=ctx.spx_dates,
        spx_closes=ctx.spx_closes,
        sample_start=obs_dates[0] if obs_dates else None,
        sample_end=obs_dates[-1] if obs_dates else None,
        sample_obs=len(obs_dates),
        cooldown_days=eff_cd,
    )
    return _DetectedEvent(
        report=report,
        dedup_idx=dedup_idx,
        n_10d=n10,
        n_20d=n20,
        n_60d=n60,
        indicator_name_zh="SPX 相对 200 日线偏离",
        indicator_unit="%",
        indicator_threshold=0.0,
        indicator_values=tuple(ind_vals),
        episode_meta=ep_meta,
        default_params=dict(DEFAULT_EVENT_PARAMS["spx_200dma_break"]),
        applied_params={"cooldown_days": eff_cd, "below_days": below_days},
        warnings=(),
    )


def _detect_top_breadth_divergence(
    ctx: _EventEvalContext,
    overrides: EventParamOverrides,
) -> _DetectedEvent:
    n = len(ctx.spx_dates)
    eff_cd = overrides.cooldown_days
    dist_52w_thr = (
        overrides.dist_52w_pct if overrides.dist_52w_pct is not None else DEFAULT_TOP_DIST_52W_PCT
    )
    rsp_20d_thr = (
        overrides.rsp_spy_20d_pct
        if overrides.rsp_spy_20d_pct is not None
        else DEFAULT_TOP_RSP_SPY_20D_PCT
    )
    rsp_pct63_thr = (
        overrides.rsp_pct63_max
        if overrides.rsp_pct63_max is not None
        else DEFAULT_TOP_RSP_PCT63_MAX
    )

    flags: list[bool] = [False] * n
    obs_dates: list[str] = []
    ind_vals: list[float | None] = [None] * n
    ep_meta: dict[int, tuple[float | None, str]] = {}

    for i in range(n):
        hi252 = ctx.spx_high252[i]
        ra = ctx.ratio_aligned[i]
        if ra is not None:
            _rv0, r20_0, _rp0 = ctx.ratio_meta_by_date[ra[0]]
            ind_vals[i] = r20_0
        else:
            pass
        if hi252 is None or hi252 <= 0.0 or ra is None:
            continue
        else:
            pass
        _rv, r20, rpct63 = ctx.ratio_meta_by_date[ra[0]]
        if r20 is None or rpct63 is None:
            continue
        else:
            pass
        obs_dates.append(ctx.spx_dates[i])
        dist_52w = (ctx.spx_closes[i] / hi252 - 1.0) * 100.0
        fired = dist_52w >= dist_52w_thr and r20 <= rsp_20d_thr and rpct63 <= rsp_pct63_thr
        flags[i] = fired
        if fired:
            ep_meta[i] = (
                round(r20, 2),
                f"等权相对 20日 {r20:+.2f}% · 63日分位 {rpct63:.0f}%",
            )
        else:
            pass

    last_hi252 = ctx.spx_high252[-1]
    last_ra = ctx.ratio_aligned[-1]
    last_r_meta = ctx.ratio_meta_by_date[last_ra[0]] if last_ra is not None else None
    if (
        last_hi252 is None
        or last_hi252 <= 0.0
        or last_r_meta is None
        or last_r_meta[1] is None
        or last_r_meta[2] is None
    ):
        approaching = False
        live = "数据不足（SPX 52周或 RSP/SPY 63日历史不足）"
        dist = "无法评估距离"
        miss: str | None = "missing_spx_or_rsp_spy"
    else:
        _rvl, r20l, rpct63l = last_r_meta
        assert r20l is not None and rpct63l is not None
        dist_52w_l = (ctx.spx_closes[-1] / last_hi252 - 1.0) * 100.0
        approaching = (
            (not flags[-1])
            and dist_52w_l >= (dist_52w_thr - 1.5)
            and r20l <= (rsp_20d_thr + 1.0)
            and rpct63l <= (rsp_pct63_thr + 10.0)
        )
        live = (
            f"SPX 距 52周高点 {dist_52w_l:+.2f}% · "
            f"等权相对 20日 {r20l:+.2f}% · 63日分位 {rpct63l:.1f}%"
        )
        if flags[-1]:
            dist = "已满足高位广度背离警报条件"
        else:
            dist = (
                f"距 52周高点需 ≥{dist_52w_thr:.1f}%；等权相对 20日距 {rsp_20d_thr:.1f}% 差 "
                f"{r20l - rsp_20d_thr:+.2f}pp；63日分位距 ≤{rsp_pct63_thr:.0f}% 差 "
                f"{rpct63l - rsp_pct63_thr:+.1f}pp"
            )
        miss = None

    report, dedup_idx, n10, n20, n60 = _build_event_report(
        event_id="top_breadth_divergence",
        name_zh="高位广度背离",
        category="risk",
        raw_flags=flags,
        approaching_now=approaching,
        rule_zh=(
            f"SPX 距 52 周高点 ≥ {dist_52w_thr:.1f}%，同时等权相对大盘 20 日 ≤ {rsp_20d_thr:.1f}% "
            f"且处于 63 日低位 (≤{rsp_pct63_thr:.0f} 分位)"
        ),
        live_reading_zh=live,
        distance_zh=dist,
        missing_reason=miss,
        source_used="SPX+RSP+SPY",
        spx_dates=ctx.spx_dates,
        spx_closes=ctx.spx_closes,
        sample_start=obs_dates[0] if obs_dates else None,
        sample_end=obs_dates[-1] if obs_dates else None,
        sample_obs=len(obs_dates),
        cooldown_days=eff_cd,
    )
    return _DetectedEvent(
        report=report,
        dedup_idx=dedup_idx,
        n_10d=n10,
        n_20d=n20,
        n_60d=n60,
        indicator_name_zh="等权相对大盘 20 日强弱 (RSP/SPY)",
        indicator_unit="%",
        indicator_threshold=rsp_20d_thr,
        indicator_values=tuple(ind_vals),
        episode_meta=ep_meta,
        default_params=dict(DEFAULT_EVENT_PARAMS["top_breadth_divergence"]),
        applied_params={
            "cooldown_days": eff_cd,
            "dist_52w_pct": dist_52w_thr,
            "rsp_spy_20d_pct": rsp_20d_thr,
            "rsp_pct63_max": rsp_pct63_thr,
        },
        warnings=(),
    )


def _detect_event_by_id(
    event_id: str,
    ctx: _EventEvalContext,
    overrides: EventParamOverrides,
) -> _DetectedEvent:
    if event_id == "panic_washout":
        return _detect_panic_washout(ctx, overrides)
    elif event_id == "breadth_washout_50ma":
        return _detect_breadth_washout(ctx, overrides)
    elif event_id == "vix_inversion_exit":
        return _detect_vix_inversion_exit(ctx, overrides)
    elif event_id == "credit_stress_spike":
        return _detect_credit_stress_spike(ctx, overrides)
    elif event_id == "spx_200dma_break":
        return _detect_spx_200dma_break(ctx, overrides)
    elif event_id == "top_breadth_divergence":
        return _detect_top_breadth_divergence(ctx, overrides)
    else:
        raise KeyError(f"unknown event_id: {event_id!r}")


def _build_low_sample_warning(report: RiskEventReport, n60: int) -> str | None:
    if not report.short_sample:
        return None
    elif report.n_triggers == 0:
        return "当前参数下历史未触发该事件，暂无法评估前瞻收益统计。"
    else:
        return (
            f"样本偏少（历史触发 {report.n_triggers} 次、完整 60 日样本 {n60} 次、"
            f"有效观察 {report.sample_obs} 日），统计置信度有限，请勿过度外推。"
        )


def _empty_event_detail(
    event_id: str,
    as_of: str | None,
    range_key: EventRangeKey,
    overrides: EventParamOverrides,
    exploratory_only: bool,
) -> EventDetailResult:
    if event_id not in DEFAULT_EVENT_PARAMS:
        raise KeyError(f"unknown event_id: {event_id!r}")
    else:
        pass
    name_map = {
        "panic_washout": ("恐慌抛售出清", "inflection"),
        "breadth_washout_50ma": ("50MA 广度冰点", "inflection"),
        "vix_inversion_exit": ("VIX 倒挂解除", "inflection"),
        "credit_stress_spike": ("信用利差警报", "risk"),
        "spx_200dma_break": ("SPX 跌破 200DMA", "risk"),
        "top_breadth_divergence": ("高位广度背离", "risk"),
    }
    name_zh, cat = name_map[event_id]
    empty_report = RiskEventReport(
        id=event_id,
        name_zh=name_zh,
        category=cat,  # type: ignore[arg-type]
        status="inactive",
        rule_zh="缺乏有效 SPX 历史数据",
        live_reading_zh="数据不足",
        distance_zh="无法评估距离",
        missing_reason="missing_spx",
        source_used=None,
        n_triggers=0,
        sample_start=None,
        sample_end=None,
        sample_obs=0,
        short_sample=True,
        cooldown_days=overrides.cooldown_days,
        last_triggered_date=None,
        win_rate_10d=None,
        win_rate_20d=None,
        win_rate_60d=None,
        median_ret_10d=None,
        median_ret_20d=None,
        median_ret_60d=None,
        worst_dd_20d=None,
        worst_dd_60d=None,
        trigger_dates=(),
    )
    defaults = dict(DEFAULT_EVENT_PARAMS[event_id])
    return EventDetailResult(
        version=RISK_EVENT_DETAIL_VERSION,
        as_of=as_of[:10] if as_of is not None else None,
        range_key=range_key,
        event=empty_report,
        n_10d=0,
        n_20d=0,
        n_60d=0,
        n_complete_60d=0,
        episodes=(),
        event_study_path=(),
        active_episode_path=None,
        spx_series=SpxChartSeries(dates=(), closes=(), sma200=()),
        indicator_series=IndicatorSubSeries(
            name_zh=name_zh, unit="", threshold=None, dates=(), values=()
        ),
        default_params=defaults,
        applied_params=dict(defaults),
        exploratory_only=exploratory_only,
        low_sample_warning="缺乏有效 SPX 日线数据，无法计算事件历史样本。",
        warnings=("缺乏有效 SPX 日线数据",),
    )


def evaluate_event_detail(
    *,
    event_id: str,
    spx: Sequence[tuple[str, float]] | None,
    vix: Sequence[tuple[str, float]] | None = None,
    vix3m: Sequence[tuple[str, float]] | None = None,
    rsp: Sequence[tuple[str, float]] | None = None,
    spy: Sequence[tuple[str, float]] | None = None,
    breadth_above_50ma_pct: Sequence[tuple[str, float]] | None = None,
    hy_oas: Sequence[tuple[str, float]] | None = None,
    baa10y: Sequence[tuple[str, float]] | None = None,
    as_of: str | None = None,
    overrides: EventParamOverrides | None = None,
    range_key: EventRangeKey = "MAX",
    exploratory_only: bool | None = None,
) -> EventDetailResult:
    """Evaluate single-event detail, Complete-60D study path & causal sub-series (`<= as_of`)."""
    if event_id not in DEFAULT_EVENT_PARAMS:
        raise KeyError(f"unknown event_id: {event_id!r}")
    else:
        pass
    if range_key not in EVENT_RANGE_SESSIONS:
        raise ValueError(f"invalid range_key: {range_key!r}")
    else:
        pass
    eff_overrides = overrides if overrides is not None else EventParamOverrides()
    ctx = _prepare_eval_context(
        spx=spx,
        vix=vix,
        vix3m=vix3m,
        rsp=rsp,
        spy=spy,
        breadth_above_50ma_pct=breadth_above_50ma_pct,
        hy_oas=hy_oas,
        baa10y=baa10y,
        as_of=as_of,
    )
    if ctx is None:
        return _empty_event_detail(
            event_id,
            as_of,
            range_key,
            eff_overrides,
            bool(exploratory_only),
        )
    else:
        pass

    det = _detect_event_by_id(event_id, ctx, eff_overrides)
    n = len(ctx.spx_dates)
    closes = ctx.spx_closes
    dates = ctx.spx_dates

    episodes_list: list[EventTriggerEpisode] = []
    for idx in reversed(det.dedup_idx):
        ind_val, ind_lbl = det.episode_meta.get(idx, (None, "—"))
        r5 = _round_opt(_forward_return_pct(closes, idx, 5), 2)
        r10 = _round_opt(_forward_return_pct(closes, idx, 10), 2)
        r20 = _round_opt(_forward_return_pct(closes, idx, 20), 2)
        r60 = _round_opt(_forward_return_pct(closes, idx, 60), 2)
        dd20 = _round_opt(_forward_worst_dd_pct(closes, idx, 20), 2)
        dd60 = _round_opt(_forward_worst_dd_pct(closes, idx, 60), 2)
        is_comp_60 = (idx + 60 < n) and (r60 is not None)
        episodes_list.append(
            EventTriggerEpisode(
                date=dates[idx],
                spx_close=round(closes[idx], 2),
                indicator_value=ind_val,
                indicator_label_zh=ind_lbl,
                ret_5d=r5,
                ret_10d=r10,
                ret_20d=r20,
                ret_60d=r60,
                max_dd_20d=dd20,
                max_dd_60d=dd60,
                is_complete_60d=is_comp_60,
            )
        )

    # Complete-60D Cohort path (constant cohort across day 0..60 -> zero right-censoring jump).
    complete_60d_idx = [i for i in det.dedup_idx if i + 60 < n and closes[i] > 0.0]
    study_path: list[EventStudyPathPoint] = []
    if complete_60d_idx:
        for d_off in range(0, 61):
            day_rets = sorted(
                (closes[i + d_off] / closes[i] - 1.0) * 100.0 for i in complete_60d_idx
            )
            study_path.append(
                EventStudyPathPoint(
                    day=d_off,
                    median_pct=round(_percentile(day_rets, 50.0), 2),
                    p25_pct=round(_percentile(day_rets, 25.0), 2),
                    p75_pct=round(_percentile(day_rets, 75.0), 2),
                    worst_pct=round(day_rets[0], 2),
                )
            )
    else:
        pass

    active_path: ActiveEpisodePath | None = None
    if det.dedup_idx and (det.dedup_idx[-1] + 60 >= n) and closes[det.dedup_idx[-1]] > 0.0:
        last_i = det.dedup_idx[-1]
        base_px = closes[last_i]
        active_pts = tuple(
            ActiveEpisodePoint(
                day=d_off,
                ret_pct=round((closes[last_i + d_off] / base_px - 1.0) * 100.0, 2),
            )
            for d_off in range(0, n - last_i)
        )
        active_path = ActiveEpisodePath(trigger_date=dates[last_i], points=active_pts)
    else:
        pass

    # Range slicing: 5Y = 1260, 10Y = 2520, MAX = full span (NO 2520 cap!).
    limit = EVENT_RANGE_SESSIONS[range_key]
    start_idx = 0 if limit is None else max(0, n - limit)
    spx_series = SpxChartSeries(
        dates=dates[start_idx:],
        closes=tuple(round(v, 2) for v in closes[start_idx:]),
        sma200=tuple(_round_opt(v, 2) for v in ctx.spx_sma200[start_idx:]),
    )
    ind_series = IndicatorSubSeries(
        name_zh=det.indicator_name_zh,
        unit=det.indicator_unit,
        threshold=det.indicator_threshold,
        dates=dates[start_idx:],
        values=tuple(_round_opt(v, 3) for v in det.indicator_values[start_idx:]),
    )

    params_modified = det.applied_params != det.default_params
    eff_exploratory = bool(exploratory_only) if exploratory_only is not None else params_modified
    return EventDetailResult(
        version=RISK_EVENT_DETAIL_VERSION,
        as_of=ctx.eff_as_of,
        range_key=range_key,
        event=det.report,
        n_10d=det.n_10d,
        n_20d=det.n_20d,
        n_60d=det.n_60d,
        n_complete_60d=len(complete_60d_idx),
        episodes=tuple(episodes_list),
        event_study_path=tuple(study_path),
        active_episode_path=active_path,
        spx_series=spx_series,
        indicator_series=ind_series,
        default_params=det.default_params,
        applied_params=det.applied_params,
        exploratory_only=eff_exploratory,
        low_sample_warning=_build_low_sample_warning(det.report, det.n_60d),
        warnings=det.warnings,
    )


def evaluate_event_lab(
    *,
    event_id: str,
    spx: Sequence[tuple[str, float]] | None,
    vix: Sequence[tuple[str, float]] | None = None,
    vix3m: Sequence[tuple[str, float]] | None = None,
    rsp: Sequence[tuple[str, float]] | None = None,
    spy: Sequence[tuple[str, float]] | None = None,
    breadth_above_50ma_pct: Sequence[tuple[str, float]] | None = None,
    hy_oas: Sequence[tuple[str, float]] | None = None,
    baa10y: Sequence[tuple[str, float]] | None = None,
    as_of: str | None = None,
    overrides: EventParamOverrides | None = None,
    range_key: EventRangeKey = "MAX",
) -> EventDetailResult:
    """Interactive exploratory Event Lab delegating to the identical single-source detector."""
    return evaluate_event_detail(
        event_id=event_id,
        spx=spx,
        vix=vix,
        vix3m=vix3m,
        rsp=rsp,
        spy=spy,
        breadth_above_50ma_pct=breadth_above_50ma_pct,
        hy_oas=hy_oas,
        baa10y=baa10y,
        as_of=as_of,
        overrides=overrides,
        range_key=range_key,
        exploratory_only=True,
    )


def evaluate_risk_events(
    *,
    spx: Sequence[tuple[str, float]] | None,
    vix: Sequence[tuple[str, float]] | None = None,
    vix3m: Sequence[tuple[str, float]] | None = None,
    rsp: Sequence[tuple[str, float]] | None = None,
    spy: Sequence[tuple[str, float]] | None = None,
    breadth_above_50ma_pct: Sequence[tuple[str, float]] | None = None,
    hy_oas: Sequence[tuple[str, float]] | None = None,
    baa10y: Sequence[tuple[str, float]] | None = None,
    macro_stress_series: Sequence[ms.DailyMacroStress] | None = None,
    as_of: str | None = None,
    cooldown_days: int = COOLDOWN_TRADING_DAYS,
    overrides: EventParamOverrides | None = None,
) -> RiskSignalsResult:
    """Evaluate systemic risk regime & 6 causal structural/inflection events (`<= as_of`)."""
    eff_overrides = (
        overrides
        if overrides is not None
        else EventParamOverrides(cooldown_days=max(5, min(60, int(cooldown_days))))
    )
    ctx = _prepare_eval_context(
        spx=spx,
        vix=vix,
        vix3m=vix3m,
        rsp=rsp,
        spy=spy,
        breadth_above_50ma_pct=breadth_above_50ma_pct,
        hy_oas=hy_oas,
        baa10y=baa10y,
        as_of=as_of,
    )
    if ctx is None:
        return _empty_result(as_of, eff_overrides.cooldown_days)
    else:
        pass

    eff_as_of = ctx.eff_as_of
    spx_dates = ctx.spx_dates
    spx_closes = ctx.spx_closes
    n = len(spx_dates)
    warnings: list[str] = []

    detected = [_detect_event_by_id(eid, ctx, eff_overrides) for eid in EVENT_ORDER]
    events_tuple = tuple(det.report for det in detected)
    for det in detected:
        warnings.extend(det.warnings)

    # Systemic risk state machine summary + causal regime forward stats.
    ms_by_date: dict[str, ms.DailyMacroStress] = {}
    if macro_stress_series:
        for entry in macro_stress_series:
            day_k = entry.date[:10]
            if day_k <= eff_as_of:
                ms_by_date[day_k] = entry
            else:
                pass
    else:
        pass

    idx_by_regime: dict[RiskRegimeCode, list[int]] = {"GREEN": [], "YELLOW": [], "RED": []}
    aligned_regime_dates: list[str] = []
    for i, day in enumerate(spx_dates):
        ms_row = ms_by_date.get(day)
        if ms_row is None:
            continue
        else:
            pass
        rcode = _map_stress_state(ms_row.state)
        if rcode in idx_by_regime:
            idx_by_regime[rcode].append(i)
            aligned_regime_dates.append(day)
        else:
            pass

    latest_ms = ms_by_date.get(spx_dates[-1])
    if latest_ms is None and ms_by_date:
        latest_key = max(ms_by_date)
        latest_ms = ms_by_date[latest_key]
    else:
        pass

    if latest_ms is not None:
        cur_regime = _map_stress_state(latest_ms.state)
        cur_ms_state = latest_ms.state
        cur_stressed = latest_ms.stressed_pillar_count
        cur_avail = latest_ms.available_pillar_count
        cur_hyst = latest_ms.hysteresis_active
        cur_streak = latest_ms.calm_streak
        cur_summary = ms._format_summary(
            cur_ms_state, cur_stressed, cur_avail, cur_hyst, cur_streak
        )
    else:
        cur_regime = "UNKNOWN"
        cur_ms_state = "unknown"
        cur_stressed = 0
        cur_avail = 0
        cur_hyst = False
        cur_streak = 0
        cur_summary = "宏观四柱历史数据不足，暂无法判定系统风险状态机。"

    fwd_stats_list: list[RegimeForwardStats] = []
    for code in ("GREEN", "YELLOW", "RED"):
        bucket = idx_by_regime[code]
        n20, wr20, med20, wdd20 = _aggregate_forward_stats(spx_closes, bucket, 20)
        n60, wr60, med60, wdd60 = _aggregate_forward_stats(spx_closes, bucket, 60)
        fwd_stats_list.append(
            RegimeForwardStats(
                regime=code,
                label_zh=REGIME_LABELS_ZH[code],
                sample_count=len(bucket),
                sample_count_20d=n20,
                sample_count_60d=n60,
                win_rate_20d=wr20,
                win_rate_60d=wr60,
                median_ret_20d=med20,
                median_ret_60d=med60,
                worst_dd_20d=wdd20,
                worst_dd_60d=wdd60,
            )
        )

    last_sma = ctx.spx_sma200[-1]
    last_vs_200 = (
        (spx_closes[-1] / last_sma - 1.0) * 100.0
        if last_sma is not None and last_sma > 0.0
        else None
    )
    last_ra = ctx.ratio_aligned[-1]
    last_r_meta = ctx.ratio_meta_by_date[last_ra[0]] if last_ra is not None else None
    last_rsp_20d = last_r_meta[1] if last_r_meta is not None else None
    last_rsp_pct63 = last_r_meta[2] if last_r_meta is not None else None
    last_va = ctx.vix_aligned[-1]
    last_vix_val = last_va[1] if last_va is not None else None
    last_vr = ctx.vix_ratio_spx[-1]
    last_ba = ctx.breadth_aligned[-1]

    reg_start = aligned_regime_dates[0] if aligned_regime_dates else None
    reg_end = aligned_regime_dates[-1] if aligned_regime_dates else None
    summary = RiskRegimeSummary(
        regime=cur_regime,
        label_zh=REGIME_LABELS_ZH[cur_regime],
        macro_stress_state=cur_ms_state,
        stressed_pillar_count=cur_stressed,
        available_pillar_count=cur_avail,
        hysteresis_active=cur_hyst,
        calm_streak=cur_streak,
        exit_required_days=ms.EXIT_HYSTERESIS_DAYS,
        summary_zh=cur_summary,
        spx_close=_round_opt(spx_closes[-1], 2),
        spx_vs_200dma_pct=_round_opt(last_vs_200, 2),
        spx_above_200dma=(spx_closes[-1] >= float(last_sma)) if last_sma is not None else None,
        rsp_spy_20d_pct=_round_opt(last_rsp_20d, 2),
        rsp_spy_63d_pct_rank=_round_opt(last_rsp_pct63, 1),
        vix_level=_round_opt(last_vix_val, 2),
        vix_vix3m_ratio=_round_opt(last_vr, 4),
        vix_term_state=_vix_term_state(last_vr),
        breadth_above_50ma_pct=_round_opt(last_ba[1], 1) if last_ba is not None else None,
        sample_start=reg_start,
        sample_end=reg_end,
        forward_stats=tuple(fwd_stats_list),
    )

    chart_slice = max(0, n - MAX_SPX_CHART_POINTS)
    spx_series = SpxChartSeries(
        dates=spx_dates[chart_slice:],
        closes=tuple(round(v, 2) for v in spx_closes[chart_slice:]),
        sma200=tuple(_round_opt(v, 2) for v in ctx.spx_sma200[chart_slice:]),
    )

    return RiskSignalsResult(
        version=RISK_SIGNALS_VERSION,
        as_of=eff_as_of,
        cooldown_days=eff_overrides.cooldown_days,
        sample_start=spx_dates[0],
        sample_end=spx_dates[-1],
        summary=summary,
        events=events_tuple,
        spx_series=spx_series,
        warnings=tuple(warnings),
    )


__all__ = [
    "COOLDOWN_TRADING_DAYS",
    "DEFAULT_EVENT_PARAMS",
    "EVENT_ORDER",
    "EVENT_RANGE_SESSIONS",
    "MAX_SPX_CHART_POINTS",
    "REGIME_LABELS_ZH",
    "RISK_EVENT_DETAIL_VERSION",
    "RISK_SIGNALS_VERSION",
    "SHORT_SAMPLE_BREADTH_DAYS",
    "SHORT_SAMPLE_MIN_COMPLETE_60D",
    "SHORT_SAMPLE_MIN_OBS",
    "SHORT_SAMPLE_MIN_TRIGGERS",
    "ActiveEpisodePath",
    "ActiveEpisodePoint",
    "CreditSourceOption",
    "EventCategory",
    "EventDetailResult",
    "EventParamOverrides",
    "EventRangeKey",
    "EventStatus",
    "EventStudyPathPoint",
    "EventTriggerEpisode",
    "IndicatorSubSeries",
    "RegimeForwardStats",
    "RiskEventReport",
    "RiskRegimeCode",
    "RiskRegimeSummary",
    "RiskSignalsResult",
    "SpxChartSeries",
    "evaluate_event_detail",
    "evaluate_event_lab",
    "evaluate_risk_events",
]
