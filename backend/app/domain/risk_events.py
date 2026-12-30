"""Pure causal Risk & Inflection Event Engine (`tb.risk_signals/1`).

Strictly pure Python (zero I/O, zero `adjclose`, zero global RNG, `BARE_IF_LIMIT = 0`):
- Reuses `app.domain.macro_stress` 4-pillar daily state machine (`trend_breadth`, `vol_tail`,
  `credit_funding`, `rates_carry`) and maps it to `GREEN / YELLOW / RED / UNKNOWN`.
- Computes strictly causal forward SPX `20D` & `60D` objective statistics grouped by regime.
- Detects 6 high-signal low-frequency structural & inflection events with strict 20-trading-day
  cooldown deduplication per event so panic clusters never double-count:
  1. `panic_washout` (`恐慌抛售出清`, `inflection`)
  2. `breadth_washout_50ma` (`50MA 广度冰点`, `inflection`)
  3. `vix_inversion_exit` (`VIX 倒挂解除`, `inflection`)
  4. `credit_stress_spike` (`信用利差警报`, `risk`)
  5. `spx_200dma_break` (`SPX 跌破 200DMA`, `risk`)
  6. `top_breadth_divergence` (`高位广度背离`, `risk`)
- Preserves missing data strictly as `None` + `missing_reason` (never `NaN`/`Inf` or zero-fill).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.domain import macro_stress as ms

RISK_SIGNALS_VERSION = "tb.risk_signals/1"
COOLDOWN_TRADING_DAYS = 20
SHORT_SAMPLE_BREADTH_DAYS = 180
MAX_SPX_CHART_POINTS = 2520
CREDIT_MIN_HISTORY_OBS = 253
MAX_LAG_CALENDAR_DAYS = ms.MAX_INPUT_LAG_CALENDAR_DAYS

RiskRegimeCode = Literal["GREEN", "YELLOW", "RED", "UNKNOWN"]
EventCategory = Literal["risk", "inflection"]
EventStatus = Literal["triggered", "approaching", "inactive"]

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
    short_sample: bool,
    cooldown_days: int,
) -> RiskEventReport:
    dedup_idx = _dedupe_trigger_indices(raw_flags, cooldown_days)
    trigger_dates = tuple(spx_dates[i] for i in dedup_idx)
    if raw_flags and raw_flags[-1]:
        status: EventStatus = "triggered"
    elif approaching_now:
        status = "approaching"
    else:
        status = "inactive"

    _, wr10, med10, _ = _aggregate_forward_stats(spx_closes, dedup_idx, 10)
    _, wr20, med20, wdd20 = _aggregate_forward_stats(spx_closes, dedup_idx, 20)
    _, wr60, med60, wdd60 = _aggregate_forward_stats(spx_closes, dedup_idx, 60)

    return RiskEventReport(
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
) -> tuple[str | None, Sequence[tuple[str, float]], str | None]:
    """Select one consistent credit series (`HY_OAS`, fallback `BAA10Y`), never splicing."""
    hy_fresh = bool(hy_clean) and not ms._is_stale(
        hy_clean[-1][0], eff_as_of, MAX_LAG_CALENDAR_DAYS
    )
    if hy_fresh and len(hy_clean) >= CREDIT_MIN_HISTORY_OBS:
        return "HY_OAS", hy_clean, None
    else:
        pass
    baa_fresh = bool(baa_clean) and not ms._is_stale(
        baa_clean[-1][0], eff_as_of, MAX_LAG_CALENDAR_DAYS
    )
    if baa_fresh and len(baa_clean) >= CREDIT_MIN_HISTORY_OBS:
        note = "HY_OAS 不可用或样本不足，已回退至 BAA10Y"
        return "BAA10Y", baa_clean, note
    elif hy_clean and len(hy_clean) >= CREDIT_MIN_HISTORY_OBS:
        return "HY_OAS", hy_clean, "HY_OAS 数据略滞后，仅展示历史触发"
    elif baa_clean and len(baa_clean) >= CREDIT_MIN_HISTORY_OBS:
        return "BAA10Y", baa_clean, "HY_OAS 不可用且 BAA10Y 数据滞后"
    else:
        return None, (), "HY_OAS 与 BAA10Y 均缺乏 ≥253 日有效历史样本"


def _evaluate_credit_metrics(
    credit_series: Sequence[tuple[str, float]],
) -> list[tuple[str, float, float | None, float | None, float | None]]:
    """Return `(date, val, chg_20d_bp, mean_252, std_252)` using prior 252 obs for baseline."""
    vals = [v for _, v in credit_series]
    out: list[tuple[str, float, float | None, float | None, float | None]] = []
    for idx, (day, val) in enumerate(credit_series):
        chg_bp: float | None = (val - vals[idx - 20]) * 100.0 if idx >= 20 else None
        if idx >= 252:
            win = vals[idx - 252 : idx]
            mean_val = math.fsum(win) / 252.0
            var_val = math.fsum((x - mean_val) ** 2 for x in win) / 251.0
            std_val = math.sqrt(max(0.0, var_val))
            out.append((day, val, chg_bp, mean_val, std_val))
        else:
            out.append((day, val, chg_bp, None, None))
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
) -> RiskSignalsResult:
    """Evaluate systemic risk regime & 6 causal structural/inflection events (`<= as_of`)."""
    spx_clean = ms._clean_series(spx, as_of=as_of, positive_only=True)
    if not spx_clean:
        return _empty_result(as_of, cooldown_days)
    else:
        pass

    eff_as_of = as_of[:10] if as_of is not None else spx_clean[-1][0]
    eff_cd = max(1, int(cooldown_days))
    spx_dates = [d for d, _ in spx_clean]
    spx_closes = [v for _, v in spx_clean]
    n = len(spx_clean)
    warnings: list[str] = []

    vix_clean = ms._clean_series(vix, as_of=eff_as_of, positive_only=True)
    vix3m_clean = ms._clean_series(vix3m, as_of=eff_as_of, positive_only=True)
    rsp_clean = ms._clean_series(rsp, as_of=eff_as_of, positive_only=True)
    spy_clean = ms._clean_series(spy, as_of=eff_as_of, positive_only=True)
    breadth_clean = ms._clean_series(breadth_above_50ma_pct, as_of=eff_as_of)
    hy_clean = ms._clean_series(hy_oas, as_of=eff_as_of)
    baa_clean = ms._clean_series(baa10y, as_of=eff_as_of)

    # SPX derived causal indicators.
    spx_sma200 = _compute_sma(spx_closes, 200)
    spx_high20 = _compute_rolling_max(spx_closes, 20)
    spx_high252 = _compute_rolling_max(spx_closes, 252)
    spx_1d = _compute_pct_changes(spx_closes, 1)
    spx_5d = _compute_pct_changes(spx_closes, 5)

    # Auxiliary series aligned causally to SPX sessions.
    vix_aligned = _align_as_of_series(spx_dates, vix_clean)
    vix3m_aligned = _align_as_of_series(spx_dates, vix3m_clean)
    breadth_aligned = _align_as_of_series(spx_dates, breadth_clean)

    # VIX derived changes directly on VIX trading days (mapped causally by date).
    vix_vals = [v for _, v in vix_clean]
    vix_1d_raw = _compute_pct_changes(vix_vals, 1)
    vix_5d_raw = _compute_pct_changes(vix_vals, 5)
    vix_meta_by_date: dict[str, tuple[float, float | None, float | None]] = {
        vix_clean[i][0]: (vix_vals[i], vix_1d_raw[i], vix_5d_raw[i]) for i in range(len(vix_clean))
    }

    # Exact-date RSP / SPY ratio series + 20D change & 63D causal percentile rank.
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

    # VIX / VIX3M ratio series on SPX sessions.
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

    # 1. panic_washout
    e1_flags: list[bool] = [False] * n
    e1_obs_dates: list[str] = []
    for i in range(n):
        s5 = spx_5d[i]
        s1 = spx_1d[i]
        va = vix_aligned[i]
        if s5 is None or s1 is None or va is None:
            continue
        else:
            pass
        v_level, v1, v5 = vix_meta_by_date[va[0]]
        if v1 is None or v5 is None:
            continue
        else:
            pass
        e1_obs_dates.append(spx_dates[i])
        e1_flags[i] = s5 <= -4.5 and (v_level >= 25.0 or v5 >= 30.0) and (s1 > 0.0 or v1 < 0.0)
    last_s5 = spx_5d[-1]
    last_s1 = spx_1d[-1]
    last_va = vix_aligned[-1]
    last_v_info = vix_meta_by_date[last_va[0]] if last_va is not None else None
    if (
        last_s5 is None
        or last_s1 is None
        or last_v_info is None
        or last_v_info[1] is None
        or last_v_info[2] is None
    ):
        e1_approaching = False
        e1_live = "数据不足（缺少 SPX 5D 或 VIX 5D）"
        e1_dist = "无法评估距离"
        e1_miss: str | None = "missing_spx_or_vix_5d"
    else:
        vl, v1l, v5l = last_v_info
        assert v1l is not None and v5l is not None
        e1_approaching = (not e1_flags[-1]) and last_s5 <= -3.0 and (vl >= 22.0 or v5l >= 20.0)
        e1_live = (
            f"SPX 5D {_fmt_num(last_s5, '%', 2, True)} / 1D {_fmt_num(last_s1, '%', 2, True)} · "
            f"VIX {_fmt_num(vl, '', 2)} (5D {_fmt_num(v5l, '%', 1, True)}, "
            f"1D {_fmt_num(v1l, '%', 1, True)})"
        )
        if e1_flags[-1]:
            e1_dist = "已满足恐慌出清企稳条件"
        else:
            spx_gap = last_s5 - (-4.5)
            vix_gap = 25.0 - vl
            e1_dist = (
                f"SPX 5D 距 -4.5% 差 {spx_gap:+.2f}pp；"
                f"VIX 距 25 差 {vix_gap:+.2f}（或 5D 距 +30% 差 {30.0 - v5l:+.1f}pp）"
            )
        e1_miss = None
    e1 = _build_event_report(
        event_id="panic_washout",
        name_zh="恐慌抛售出清",
        category="inflection",
        raw_flags=e1_flags,
        approaching_now=e1_approaching,
        rule_zh=(
            "SPX 5D ≤ -4.5% 且 (VIX ≥ 25 或 VIX 5D ≥ +30%)，且出现企稳 (SPX 1D > 0 或 VIX 1D < 0)"
        ),
        live_reading_zh=e1_live,
        distance_zh=e1_dist,
        missing_reason=e1_miss,
        source_used="SPX+VIX",
        spx_dates=spx_dates,
        spx_closes=spx_closes,
        sample_start=e1_obs_dates[0] if e1_obs_dates else None,
        sample_end=e1_obs_dates[-1] if e1_obs_dates else None,
        sample_obs=len(e1_obs_dates),
        short_sample=len(e1_obs_dates) < SHORT_SAMPLE_BREADTH_DAYS,
        cooldown_days=eff_cd,
    )

    # 2. breadth_washout_50ma
    e2_flags: list[bool] = [False] * n
    e2_obs_dates: list[str] = []
    for i in range(n):
        ba = breadth_aligned[i]
        if ba is None:
            continue
        else:
            pass
        e2_obs_dates.append(spx_dates[i])
        e2_flags[i] = ba[1] < 20.0
    e2_short = len(e2_obs_dates) < SHORT_SAMPLE_BREADTH_DAYS
    last_ba = breadth_aligned[-1]
    if last_ba is None:
        e2_approaching = False
        e2_live = "数据不足（SP500 > 50MA 广度覆盖未达门禁或缺失）"
        e2_dist = "无法评估距离"
        e2_miss: str | None = "missing_breadth_50ma"
    else:
        bval = last_ba[1]
        e2_approaching = (not e2_flags[-1]) and bval < 30.0
        e2_live = f"SP500 > 50MA 占比 {bval:.1f}%（样本 {len(e2_obs_dates)} 日）"
        e2_dist = "已跌破 20% 冰点阈值" if e2_flags[-1] else f"距 <20% 冰点差 {bval - 20.0:+.1f}pp"
        e2_miss = None
    if e2_short and e2_obs_dates:
        warnings.append(
            f"50MA 广度冰点样本仅 {len(e2_obs_dates)} 日"
            f"（<{SHORT_SAMPLE_BREADTH_DAYS} 日），已标记 short_sample"
        )
    else:
        pass
    e2 = _build_event_report(
        event_id="breadth_washout_50ma",
        name_zh="50MA 广度冰点",
        category="inflection",
        raw_flags=e2_flags,
        approaching_now=e2_approaching,
        rule_zh="SP500 站上 50MA 成分股占比 < 20%（仅采用因果有效广度历史，20D 冷却去重）",
        live_reading_zh=e2_live,
        distance_zh=e2_dist,
        missing_reason=e2_miss,
        source_used="SP500_BREADTH_50MA",
        spx_dates=spx_dates,
        spx_closes=spx_closes,
        sample_start=e2_obs_dates[0] if e2_obs_dates else None,
        sample_end=e2_obs_dates[-1] if e2_obs_dates else None,
        sample_obs=len(e2_obs_dates),
        short_sample=e2_short,
        cooldown_days=eff_cd,
    )

    # 3. vix_inversion_exit
    e3_flags: list[bool] = [False] * n
    for i in range(2, n):
        cur_r = vix_ratio_spx[i]
        prev_r = vix_ratio_spx[i - 1]
        if cur_r is None or prev_r is None:
            continue
        else:
            pass
        start_k = max(0, i - 20)
        had_inv = any(
            vix_ratio_spx[k] is not None and float(vix_ratio_spx[k]) >= 1.0  # type: ignore[arg-type]
            for k in range(start_k, i)
        )
        e3_flags[i] = had_inv and cur_r < 0.95 and prev_r < 0.95
    last_vr = vix_ratio_spx[-1]
    prev_vr = vix_ratio_spx[-2] if n >= 2 else None
    recent_inv_20 = any(
        vix_ratio_spx[k] is not None and float(vix_ratio_spx[k]) >= 1.0  # type: ignore[arg-type]
        for k in range(max(0, n - 21), max(0, n - 1))
    )
    if last_vr is None:
        e3_approaching = False
        e3_live = "数据不足（缺少 VIX 或 VIX3M）"
        e3_dist = "无法评估距离"
        e3_miss: str | None = "missing_vix_or_vix3m"
    else:
        e3_approaching = (not e3_flags[-1]) and recent_inv_20 and last_vr < 0.98
        inv_tag = "近 20 日曾倒挂 (≥1.00)" if recent_inv_20 else "近 20 日未倒挂"
        prev_txt = _fmt_num(prev_vr, "", 3) if prev_vr is not None else "缺失"
        e3_live = f"VIX/VIX3M = {last_vr:.3f}（前日 {prev_txt}，{inv_tag}）"
        if e3_flags[-1]:
            e3_dist = "已满足连续 2 日 <0.95 倒挂解除条件"
        elif recent_inv_20:
            e3_dist = f"距 <0.95 差 {last_vr - 0.95:+.3f}（需连续 2 日收盘 <0.95）"
        else:
            e3_dist = f"近 20 日未发生倒挂（当前距 1.00 差 {last_vr - 1.0:+.3f}）"
        e3_miss = None
    e3 = _build_event_report(
        event_id="vix_inversion_exit",
        name_zh="VIX 倒挂解除",
        category="inflection",
        raw_flags=e3_flags,
        approaching_now=e3_approaching,
        rule_zh="前 20 个交易日内 VIX/VIX3M 曾 ≥ 1.00，且当前连续 2 日收盘 < 0.95",
        live_reading_zh=e3_live,
        distance_zh=e3_dist,
        missing_reason=e3_miss,
        source_used="VIX+VIX3M",
        spx_dates=spx_dates,
        spx_closes=spx_closes,
        sample_start=vix_ratio_obs_dates[0] if vix_ratio_obs_dates else None,
        sample_end=vix_ratio_obs_dates[-1] if vix_ratio_obs_dates else None,
        sample_obs=len(vix_ratio_obs_dates),
        short_sample=len(vix_ratio_obs_dates) < SHORT_SAMPLE_BREADTH_DAYS,
        cooldown_days=eff_cd,
    )

    # 4. credit_stress_spike (HY_OAS primary, fallback BAA10Y; never spliced)
    credit_src, credit_clean, credit_note = _select_credit_series(hy_clean, baa_clean, eff_as_of)
    if credit_note:
        warnings.append(credit_note)
    else:
        pass
    e4_flags: list[bool] = [False] * n
    e4_obs_dates: list[str] = []
    credit_meta: dict[str, tuple[float, float | None, float | None, float | None]] = {}
    credit_pairs: list[tuple[str, float]] = []
    if credit_src is not None:
        eval_rows = _evaluate_credit_metrics(credit_clean)
        for day, val, chg_bp, mean252, std252 in eval_rows:
            credit_meta[day] = (val, chg_bp, mean252, std252)
            credit_pairs.append((day, val))
        credit_aligned = _align_as_of_series(spx_dates, credit_pairs)
        for i in range(n):
            ca = credit_aligned[i]
            if ca is None:
                continue
            else:
                pass
            val, chg_bp, mean252, std252 = credit_meta[ca[0]]
            if chg_bp is None or mean252 is None or std252 is None or std252 <= 1e-9:
                continue
            else:
                pass
            e4_obs_dates.append(spx_dates[i])
            e4_flags[i] = chg_bp >= 60.0 and val > (mean252 + 1.5 * std252)
        last_ca = credit_aligned[-1]
    else:
        last_ca = None

    if credit_src is None or last_ca is None:
        e4_approaching = False
        e4_live = "数据不足（HY_OAS / BAA10Y 样本不足 253 日或滞后）"
        e4_dist = "无法评估距离"
        e4_miss: str | None = "missing_credit_spread_252d"
    else:
        cv, c_bp, c_mean, c_std = credit_meta[last_ca[0]]
        if c_bp is None or c_mean is None or c_std is None or c_std <= 1e-9:
            e4_approaching = False
            e4_live = f"{credit_src} = {cv:.2f}%（基准窗口不足或方差为零）"
            e4_dist = "无法评估距离"
            e4_miss = "insufficient_credit_baseline"
        else:
            thresh_15 = c_mean + 1.5 * c_std
            z_val = (cv - c_mean) / c_std
            e4_approaching = (not e4_flags[-1]) and c_bp >= 40.0 and cv > (c_mean + c_std)
            e4_live = (
                f"{credit_src} {cv:.2f}%（20D {c_bp:+.0f}bp · "
                f"252D 均值 {c_mean:.2f}% · {z_val:+.2f}σ）"
            )
            if e4_flags[-1]:
                e4_dist = "已触发信用利差走阔警报"
            else:
                e4_dist = (
                    f"20D 距 +60bp 差 {60.0 - c_bp:+.0f}bp；"
                    f"利差距均值+1.5σ ({thresh_15:.2f}%) 差 {(thresh_15 - cv) * 100.0:+.0f}bp"
                )
            e4_miss = None
    e4 = _build_event_report(
        event_id="credit_stress_spike",
        name_zh="信用利差警报",
        category="risk",
        raw_flags=e4_flags,
        approaching_now=e4_approaching,
        rule_zh=(f"{credit_src or 'HY_OAS/BAA10Y'} 20D 走阔 ≥ +60bp 且高于前 252D 均值 + 1.5σ"),
        live_reading_zh=e4_live,
        distance_zh=e4_dist,
        missing_reason=e4_miss,
        source_used=credit_src,
        spx_dates=spx_dates,
        spx_closes=spx_closes,
        sample_start=e4_obs_dates[0] if e4_obs_dates else None,
        sample_end=e4_obs_dates[-1] if e4_obs_dates else None,
        sample_obs=len(e4_obs_dates),
        short_sample=len(e4_obs_dates) < SHORT_SAMPLE_BREADTH_DAYS,
        cooldown_days=eff_cd,
    )

    # 5. spx_200dma_break
    e5_flags: list[bool] = [False] * n
    e5_obs_dates: list[str] = []
    for i in range(n):
        sma_i = spx_sma200[i]
        hi20 = spx_high20[i]
        if sma_i is None or hi20 is None or hi20 <= 0.0:
            continue
        else:
            pass
        e5_obs_dates.append(spx_dates[i])
        if i >= 2 and spx_sma200[i - 1] is not None and spx_sma200[i - 2] is not None:
            below_3 = (
                spx_closes[i] < float(sma_i)
                and spx_closes[i - 1] < float(spx_sma200[i - 1])  # type: ignore[arg-type]
                and spx_closes[i - 2] < float(spx_sma200[i - 2])  # type: ignore[arg-type]
            )
            dd20 = (spx_closes[i] / hi20 - 1.0) * 100.0
            e5_flags[i] = below_3 and dd20 <= -5.0
        else:
            pass
    last_sma = spx_sma200[-1]
    last_hi20 = spx_high20[-1]
    if last_sma is None or last_hi20 is None or last_hi20 <= 0.0 or last_sma <= 0.0:
        e5_approaching = False
        e5_live = "数据不足（SPX 历史不足 200 交易日）"
        e5_dist = "无法评估距离"
        e5_miss: str | None = "insufficient_spx_200d"
        last_vs_200: float | None = None
    else:
        last_vs_200 = (spx_closes[-1] / last_sma - 1.0) * 100.0
        last_dd20 = (spx_closes[-1] / last_hi20 - 1.0) * 100.0
        e5_approaching = (not e5_flags[-1]) and last_vs_200 <= 1.5 and last_dd20 <= -3.5
        e5_live = (
            f"SPX {spx_closes[-1]:.2f} vs 200DMA {last_sma:.2f} ({last_vs_200:+.2f}%) · "
            f"20D 回撤 {last_dd20:+.2f}%"
        )
        if e5_flags[-1]:
            e5_dist = "已连续 3 日收盘低于 200DMA 且 20D 回撤 ≥5%"
        else:
            e5_dist = f"距 200DMA {last_vs_200:+.2f}%；20D 回撤距 -5.0% 差 {last_dd20 + 5.0:+.2f}pp"
        e5_miss = None
    e5 = _build_event_report(
        event_id="spx_200dma_break",
        name_zh="SPX 跌破 200DMA",
        category="risk",
        raw_flags=e5_flags,
        approaching_now=e5_approaching,
        rule_zh="SPX 连续 3 日收盘 < 200DMA 且自 20D 高点回撤 ≥ 5%",
        live_reading_zh=e5_live,
        distance_zh=e5_dist,
        missing_reason=e5_miss,
        source_used="SPX",
        spx_dates=spx_dates,
        spx_closes=spx_closes,
        sample_start=e5_obs_dates[0] if e5_obs_dates else None,
        sample_end=e5_obs_dates[-1] if e5_obs_dates else None,
        sample_obs=len(e5_obs_dates),
        short_sample=len(e5_obs_dates) < SHORT_SAMPLE_BREADTH_DAYS,
        cooldown_days=eff_cd,
    )

    # 6. top_breadth_divergence
    e6_flags: list[bool] = [False] * n
    e6_obs_dates: list[str] = []
    for i in range(n):
        hi252 = spx_high252[i]
        ra = ratio_aligned[i]
        if hi252 is None or hi252 <= 0.0 or ra is None:
            continue
        else:
            pass
        _rv, r20, rpct63 = ratio_meta_by_date[ra[0]]
        if r20 is None or rpct63 is None:
            continue
        else:
            pass
        e6_obs_dates.append(spx_dates[i])
        dist_52w = (spx_closes[i] / hi252 - 1.0) * 100.0
        e6_flags[i] = dist_52w >= -2.0 and r20 <= -2.5 and rpct63 <= 10.0

    last_hi252 = spx_high252[-1]
    last_ra = ratio_aligned[-1]
    last_r_meta = ratio_meta_by_date[last_ra[0]] if last_ra is not None else None
    if (
        last_hi252 is None
        or last_hi252 <= 0.0
        or last_r_meta is None
        or last_r_meta[1] is None
        or last_r_meta[2] is None
    ):
        e6_approaching = False
        e6_live = "数据不足（SPX 52W 或 RSP/SPY 63D 历史不足）"
        e6_dist = "无法评估距离"
        e6_miss: str | None = "missing_spx_or_rsp_spy"
        last_rsp_20d: float | None = last_r_meta[1] if last_r_meta is not None else None
        last_rsp_pct63: float | None = last_r_meta[2] if last_r_meta is not None else None
    else:
        _rvl, r20l, rpct63l = last_r_meta
        assert r20l is not None and rpct63l is not None
        last_rsp_20d = r20l
        last_rsp_pct63 = rpct63l
        dist_52w_l = (spx_closes[-1] / last_hi252 - 1.0) * 100.0
        e6_approaching = (
            (not e6_flags[-1]) and dist_52w_l >= -3.5 and r20l <= -1.5 and rpct63l <= 20.0
        )
        e6_live = (
            f"SPX 距 52W 高点 {dist_52w_l:+.2f}% · "
            f"RSP/SPY 20D {r20l:+.2f}% · 63D 分位 {rpct63l:.1f}%"
        )
        if e6_flags[-1]:
            e6_dist = "已满足高位广度背离警报条件"
        else:
            e6_dist = (
                f"距 52W 高点需 ≥-2.0%；RSP/SPY 20D 距 -2.5% 差 {r20l + 2.5:+.2f}pp；"
                f"63D 分位距 ≤10% 差 {rpct63l - 10.0:+.1f}pp"
            )
        e6_miss = None
    e6 = _build_event_report(
        event_id="top_breadth_divergence",
        name_zh="高位广度背离",
        category="risk",
        raw_flags=e6_flags,
        approaching_now=e6_approaching,
        rule_zh="SPX 距 52W 高点 ≤ 2%，同时 RSP/SPY 20D ≤ -2.5% 且处于 63D 低位 (≤10 分位)",
        live_reading_zh=e6_live,
        distance_zh=e6_dist,
        missing_reason=e6_miss,
        source_used="SPX+RSP+SPY",
        spx_dates=spx_dates,
        spx_closes=spx_closes,
        sample_start=e6_obs_dates[0] if e6_obs_dates else None,
        sample_end=e6_obs_dates[-1] if e6_obs_dates else None,
        sample_obs=len(e6_obs_dates),
        short_sample=len(e6_obs_dates) < SHORT_SAMPLE_BREADTH_DAYS,
        cooldown_days=eff_cd,
    )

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

    reg_start = aligned_regime_dates[0] if aligned_regime_dates else None
    reg_end = aligned_regime_dates[-1] if aligned_regime_dates else None
    last_vix_val = last_va[1] if last_va is not None else None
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
        dates=tuple(spx_dates[chart_slice:]),
        closes=tuple(round(v, 2) for v in spx_closes[chart_slice:]),
        sma200=tuple(_round_opt(v, 2) for v in spx_sma200[chart_slice:]),
    )

    return RiskSignalsResult(
        version=RISK_SIGNALS_VERSION,
        as_of=eff_as_of,
        cooldown_days=eff_cd,
        sample_start=spx_dates[0],
        sample_end=spx_dates[-1],
        summary=summary,
        events=(e1, e2, e3, e4, e5, e6),
        spx_series=spx_series,
        warnings=tuple(warnings),
    )


__all__ = [
    "COOLDOWN_TRADING_DAYS",
    "EVENT_ORDER",
    "MAX_SPX_CHART_POINTS",
    "REGIME_LABELS_ZH",
    "RISK_SIGNALS_VERSION",
    "SHORT_SAMPLE_BREADTH_DAYS",
    "EventCategory",
    "EventStatus",
    "RegimeForwardStats",
    "RiskEventReport",
    "RiskRegimeCode",
    "RiskRegimeSummary",
    "RiskSignalsResult",
    "SpxChartSeries",
    "evaluate_risk_events",
]
