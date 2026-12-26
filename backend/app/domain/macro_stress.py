"""Unified 4-pillar causal Macro Stress Model (`macro-stress-v1`).

Strictly pure zero-I/O domain module (`BARE_IF_LIMIT = 0`):
- 4 pillars (no OR-of-20 sprawling checklists):
  1. `trend_breadth`: `spx_vs_200dma` (inverted) + `sp500_above_50ma_pct` (inverted)
  2. `vol_tail`: `vix_level` + `vix_vix3m_ratio`
  3. `credit_funding`: `credit_spread` (strictly long-history `BAA10Y`, 1986+) +
     `hy_oas` (`display_only=True`, raw display row excluded from pillar average) +
     `sofr_iorb_5d_bp` (gated benign below post-2021 corridor ceiling `+10.0bp`)
  4. `rates_carry`: `real10y_63d_chg` + `curve_2s10s` (inverted)
- Causal expanding mid-rank percentile (0..100, strictly `<= as_of`, `None` when < 60 obs
  or lag > `MAX_INPUT_LAG_CALENDAR_DAYS = 10` calendar days).
- Pillar score = mean of available non-display-only metric percentiles (`stressed` when >= 70.0,
  `unknown` when all scorable metrics missing/stale/gated).
- Aggregate strictly as `stressed_pillar_count` (0..4) with 2-day exit hysteresis:
  - >= 3 stressed -> `high`
  - == 2 stressed -> `caution`
  - <= 1 stressed for 2 consecutive sessions -> `normal`
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

MACRO_STRESS_VERSION = "v1"
MAX_INPUT_LAG_CALENDAR_DAYS = 10
MIN_PERCENTILE_OBS = 60
STRESSED_THRESHOLD = 70.0
EXIT_HYSTERESIS_DAYS = 2
# Post-2021 Federal Reserve corridor ceiling: IORB sits 10bp below upper target / SRF min bid.
SOFR_IORB_CORRIDOR_CEILING_BP = 10.0

MacroPillarKey = Literal["trend_breadth", "vol_tail", "credit_funding", "rates_carry"]
MacroStressState = Literal["normal", "caution", "high", "unknown"]
MacroPillarState = Literal["normal", "stressed", "unknown"]

PILLAR_ORDER: tuple[MacroPillarKey, ...] = (
    "trend_breadth",
    "vol_tail",
    "credit_funding",
    "rates_carry",
)

PILLAR_TITLES: dict[MacroPillarKey, str] = {
    "trend_breadth": "趋势与广度",
    "vol_tail": "波动与尾险",
    "credit_funding": "信用与融资",
    "rates_carry": "利率与曲线",
}

STATE_LABELS: dict[MacroStressState, str] = {
    "normal": "常态均衡",
    "caution": "谨慎观察",
    "high": "高压防御",
    "unknown": "数据不足",
}

PILLAR_STATE_LABELS: dict[MacroPillarState, str] = {
    "normal": "平稳",
    "stressed": "承压",
    "unknown": "数据不足",
}


@dataclass(frozen=True, slots=True)
class MacroStressMetric:
    key: str
    label: str
    raw_value: float | None
    unit: str
    percentile: float | None
    inverted: bool
    source_key: str
    obs_date: str | None
    n_obs: int
    stale: bool
    display_only: bool = False
    gated_benign: bool = False


@dataclass(frozen=True, slots=True)
class MacroStressPillar:
    key: MacroPillarKey
    title: str
    score: float | None
    stressed: bool
    state: MacroPillarState
    state_label: str
    available_metrics: int
    metrics: tuple[MacroStressMetric, ...]


@dataclass(frozen=True, slots=True)
class DailyMacroStress:
    date: str
    spx_close: float
    state: MacroStressState
    raw_state: MacroStressState
    stressed_pillar_count: int
    available_pillar_count: int
    calm_streak: int
    hysteresis_active: bool
    pillars: tuple[MacroStressPillar, ...]


@dataclass(frozen=True, slots=True)
class MacroStressTransition:
    date: str
    from_state: MacroStressState
    to_state: MacroStressState
    stressed_pillar_count: int


@dataclass(frozen=True, slots=True)
class MacroStressSnapshot:
    version: str
    as_of: str | None
    state: MacroStressState
    raw_state: MacroStressState
    state_label: str
    stressed_pillar_count: int
    available_pillar_count: int
    calm_streak: int
    exit_required_days: int
    hysteresis_active: bool
    summary_zh: str
    pillars: tuple[MacroStressPillar, ...]
    transitions: tuple[MacroStressTransition, ...]


def _iso_day_to_ordinal(day_str: str) -> int | None:
    """Exact Gregorian day count from `YYYY-MM-DD` without datetime I/O."""
    if len(day_str) < 10 or day_str[4] != "-" or day_str[7] != "-":
        return None
    else:
        pass
    try:
        year = int(day_str[0:4])
        month = int(day_str[5:7])
        day = int(day_str[8:10])
    except ValueError:
        return None
    if month < 1 or month > 12 or day < 1 or day > 31:
        return None
    else:
        pass
    is_leap = (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0)
    max_days = (31, 29 if is_leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    if day > max_days[month - 1]:
        return None
    else:
        pass
    y = year - 1 if month <= 2 else year
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (month + (-3 if month > 2 else 9)) + 2) // 5 + day - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def _clean_series(
    series: Sequence[tuple[str, float]] | None,
    *,
    as_of: str | None = None,
    positive_only: bool = False,
) -> list[tuple[str, float]]:
    if not series:
        return []
    else:
        pass
    cutoff = as_of[:10] if as_of is not None else None
    dedup: dict[str, float] = {}
    for raw_day, raw_val in series:
        day = raw_day[:10]
        if cutoff is not None and day > cutoff:
            continue
        else:
            pass
        if isinstance(raw_val, bool) or not math.isfinite(float(raw_val)):
            continue
        else:
            pass
        val = float(raw_val)
        if positive_only and val <= 0.0:
            continue
        else:
            pass
        dedup[day] = val
    return sorted(dedup.items(), key=lambda item: item[0])


def _is_stale(obs_date: str | None, ref_date: str, max_lag_days: int) -> bool:
    if obs_date is None:
        return True
    else:
        pass
    obs_ord = _iso_day_to_ordinal(obs_date)
    ref_ord = _iso_day_to_ordinal(ref_date)
    if obs_ord is None or ref_ord is None:
        return True
    else:
        return (ref_ord - obs_ord) > max_lag_days


def _mid_rank_pct(sorted_vals: list[float], val: float, *, invert: bool) -> float:
    n = len(sorted_vals)
    lo = bisect.bisect_left(sorted_vals, val)
    hi = bisect.bisect_right(sorted_vals, val)
    pct = ((float(lo) + 0.5 * float(hi - lo)) / float(n)) * 100.0
    if invert:
        pct = 100.0 - pct
    else:
        pass
    return max(0.0, min(100.0, pct))


def causal_expanding_percentile(
    series: Sequence[tuple[str, float]] | None,
    as_of: str,
    *,
    invert: bool = False,
    min_obs: int = MIN_PERCENTILE_OBS,
    max_lag_days: int = MAX_INPUT_LAG_CALENDAR_DAYS,
) -> tuple[float | None, str | None, float | None, int, bool]:
    """Return `(raw_value, obs_date, percentile, n_obs, stale)` strictly using `date <= as_of`."""
    clean = _clean_series(series, as_of=as_of)
    if not clean:
        return None, None, None, 0, True
    else:
        pass
    obs_date, latest_val = clean[-1]
    stale = _is_stale(obs_date, as_of[:10], max_lag_days)
    n_obs = len(clean)
    if stale:
        return round(latest_val, 4), obs_date, None, n_obs, True
    elif n_obs < min_obs:
        return round(latest_val, 4), obs_date, None, n_obs, False
    else:
        sorted_vals = sorted(v for _, v in clean)
        pct = _mid_rank_pct(sorted_vals, latest_val, invert=invert)
        return round(latest_val, 4), obs_date, round(pct, 1), n_obs, False


class _CausalMetricTracker:
    """O(N log N) streaming causal expanding-percentile evaluator."""

    __slots__ = ("_series", "_invert", "_min_obs", "_max_lag", "_ptr", "_sorted", "_last")

    def __init__(
        self,
        series: Sequence[tuple[str, float]],
        *,
        invert: bool,
        min_obs: int = MIN_PERCENTILE_OBS,
        max_lag_days: int = MAX_INPUT_LAG_CALENDAR_DAYS,
    ) -> None:
        self._series = list(series)
        self._invert = invert
        self._min_obs = min_obs
        self._max_lag = max_lag_days
        self._ptr = 0
        self._sorted: list[float] = []
        self._last: tuple[str, float] | None = None

    def advance(self, day: str) -> tuple[float | None, str | None, float | None, int, bool]:
        while self._ptr < len(self._series) and self._series[self._ptr][0] <= day:
            d, v = self._series[self._ptr]
            bisect.insort(self._sorted, v)
            self._last = (d, v)
            self._ptr += 1
        if self._last is None:
            return None, None, None, 0, True
        else:
            pass
        obs_date, latest_val = self._last
        n_obs = len(self._sorted)
        stale = _is_stale(obs_date, day, self._max_lag)
        if stale:
            return latest_val, obs_date, None, n_obs, True
        elif n_obs < self._min_obs:
            return latest_val, obs_date, None, n_obs, False
        else:
            pct = _mid_rank_pct(self._sorted, latest_val, invert=self._invert)
            return latest_val, obs_date, pct, n_obs, False


def _derive_spx_vs_200dma(spx: Sequence[tuple[str, float]]) -> list[tuple[str, float]]:
    if len(spx) < 200:
        return []
    else:
        pass
    out: list[tuple[str, float]] = []
    running = 0.0
    for idx, (day, close) in enumerate(spx):
        running += close
        if idx >= 200:
            running -= spx[idx - 200][1]
        else:
            pass
        if idx >= 199:
            sma200 = running / 200.0
            if sma200 > 0.0:
                out.append((day, (close / sma200 - 1.0) * 100.0))
            else:
                pass
        else:
            pass
    return out


def _derive_ratio(
    num: Sequence[tuple[str, float]],
    den: Sequence[tuple[str, float]],
) -> list[tuple[str, float]]:
    den_map = {d: v for d, v in den if v > 0.0}
    out: list[tuple[str, float]] = []
    for d, v in num:
        dv = den_map.get(d)
        if dv is not None and dv > 0.0:
            out.append((d, v / dv))
        else:
            pass
    return out


def _derive_chg_63d(series: Sequence[tuple[str, float]]) -> list[tuple[str, float]]:
    if len(series) < 64:
        return []
    else:
        pass
    out: list[tuple[str, float]] = []
    for idx in range(63, len(series)):
        out.append((series[idx][0], series[idx][1] - series[idx - 63][1]))
    return out


def _derive_curve_2s10s_bp(
    us10y: Sequence[tuple[str, float]],
    us2y: Sequence[tuple[str, float]],
) -> list[tuple[str, float]]:
    """Causal `(US10Y - US2Y) * 100` in bp, aligning `US2Y` via last observation `<= day`."""
    if not us10y or not us2y:
        return []
    else:
        pass
    out: list[tuple[str, float]] = []
    ptr = 0
    cur_2y: tuple[str, float] | None = None
    for day, v10 in us10y:
        while ptr < len(us2y) and us2y[ptr][0] <= day:
            cur_2y = us2y[ptr]
            ptr += 1
        if cur_2y is not None and not _is_stale(cur_2y[0], day, MAX_INPUT_LAG_CALENDAR_DAYS):
            out.append((day, (v10 - cur_2y[1]) * 100.0))
        else:
            pass
    return out


def _build_metric(
    key: str,
    label: str,
    unit: str,
    inverted: bool,
    source_key: str,
    reading: tuple[float | None, str | None, float | None, int, bool],
    *,
    display_only: bool = False,
    gated_benign: bool = False,
) -> MacroStressMetric:
    raw_val, obs_date, pct, n_obs, stale = reading
    if display_only or gated_benign:
        eff_pct: float | None = None
    else:
        eff_pct = round(pct, 1) if pct is not None else None
    return MacroStressMetric(
        key=key,
        label=label,
        raw_value=round(raw_val, 4) if raw_val is not None else None,
        unit=unit,
        percentile=eff_pct,
        inverted=inverted,
        source_key=source_key,
        obs_date=obs_date,
        n_obs=n_obs,
        stale=stale,
        display_only=display_only,
        gated_benign=gated_benign,
    )


def _build_sofr_metric(
    reading: tuple[float | None, str | None, float | None, int, bool],
) -> MacroStressMetric:
    raw_val, _obs_date, _pct, _n_obs, stale = reading
    gated_benign = raw_val is not None and not stale and raw_val < SOFR_IORB_CORRIDOR_CEILING_BP
    return _build_metric(
        "sofr_iorb_5d_bp",
        "SOFR-IORB 5日中位",
        "bp",
        False,
        "SOFR_IORB_5D",
        reading,
        display_only=False,
        gated_benign=gated_benign,
    )


def _build_pillar(
    key: MacroPillarKey,
    metrics: tuple[MacroStressMetric, ...],
) -> MacroStressPillar:
    valid_pcts = [
        m.percentile
        for m in metrics
        if m.percentile is not None and not m.display_only and not m.gated_benign
    ]
    if not valid_pcts:
        score: float | None = None
        state: MacroPillarState = "unknown"
        stressed = False
    else:
        score = round(math.fsum(valid_pcts) / float(len(valid_pcts)), 1)
        stressed = score >= STRESSED_THRESHOLD
        state = "stressed" if stressed else "normal"
    return MacroStressPillar(
        key=key,
        title=PILLAR_TITLES[key],
        score=score,
        stressed=stressed,
        state=state,
        state_label=PILLAR_STATE_LABELS[state],
        available_metrics=len(valid_pcts),
        metrics=metrics,
    )


def _raw_state_from_count(stressed_count: int, available_pillars: int) -> MacroStressState:
    if available_pillars == 0:
        return "unknown"
    elif stressed_count >= 3:
        return "high"
    elif stressed_count == 2:
        return "caution"
    else:
        return "normal"


def _step_hysteresis(
    prev_state: MacroStressState,
    prev_calm_streak: int,
    stressed_count: int,
    available_pillars: int,
) -> tuple[MacroStressState, int, bool]:
    """2-day exit hysteresis: >=2 enters caution/high; <=1 for 2 consecutive days returns normal."""
    if available_pillars == 0:
        return "unknown", 0, False
    elif stressed_count >= 3:
        return "high", 0, False
    elif stressed_count == 2:
        return "caution", 0, False
    else:
        if prev_state in ("high", "caution"):
            nxt_streak = prev_calm_streak + 1
            if nxt_streak >= EXIT_HYSTERESIS_DAYS:
                return "normal", nxt_streak, False
            else:
                return prev_state, nxt_streak, True
        else:
            return "normal", prev_calm_streak + 1, False


def _format_summary(
    state: MacroStressState,
    stressed_count: int,
    available_pillars: int,
    hysteresis_active: bool,
    calm_streak: int,
) -> str:
    if state == "unknown":
        return "有效历史样本不足或输入滞后，宏观压力暂无法判定。"
    elif hysteresis_active:
        return (
            f"{available_pillars} 项宏观支柱中 {stressed_count} 项处于高位（≥70 分位），"
            f"压力回落观察第 {calm_streak}/{EXIT_HYSTERESIS_DAYS} 日，暂维持{STATE_LABELS[state]}。"
        )
    else:
        return (
            f"{available_pillars} 项宏观支柱中 {stressed_count} 项处于高位（≥70 分位），"
            f"宏观压力处于{STATE_LABELS[state]}。"
        )


def _empty_pillars() -> tuple[MacroStressPillar, ...]:
    empty = (None, None, None, 0, True)
    return (
        _build_pillar(
            "trend_breadth",
            (
                _build_metric("spx_vs_200dma", "SPX 相对 200 日线", "%", True, "SPX", empty),
                _build_metric(
                    "sp500_above_50ma_pct",
                    "SP500 站上 50MA 占比",
                    "%",
                    True,
                    "SP500_BREADTH",
                    empty,
                ),
            ),
        ),
        _build_pillar(
            "vol_tail",
            (
                _build_metric("vix_level", "VIX 水平", "", False, "VIX", empty),
                _build_metric("vix_vix3m_ratio", "VIX ÷ VIX3M", "×", False, "VIX_VIX3M", empty),
            ),
        ),
        _build_pillar(
            "credit_funding",
            (
                _build_metric("credit_spread", "信用利差 (BAA10Y)", "%", False, "BAA10Y", empty),
                _build_metric(
                    "hy_oas",
                    "高收益债利差 (HY OAS)",
                    "%",
                    False,
                    "HY_OAS",
                    empty,
                    display_only=True,
                ),
                _build_sofr_metric(empty),
            ),
        ),
        _build_pillar(
            "rates_carry",
            (
                _build_metric(
                    "real10y_63d_chg", "10Y 实际利率 63日变动", "pp", False, "REAL10Y", empty
                ),
                _build_metric("curve_2s10s", "美债曲线 10Y-2Y", "bp", True, "CURVE_2S10S", empty),
            ),
        ),
    )


def evaluate_macro_stress_series(
    *,
    spx: Sequence[tuple[str, float]] | None,
    breadth_above_50ma_pct: Sequence[tuple[str, float]] | None = None,
    vix: Sequence[tuple[str, float]] | None = None,
    vix3m: Sequence[tuple[str, float]] | None = None,
    hy_oas: Sequence[tuple[str, float]] | None = None,
    baa10y: Sequence[tuple[str, float]] | None = None,
    sofr_iorb_5d_bp: Sequence[tuple[str, float]] | None = None,
    real10y: Sequence[tuple[str, float]] | None = None,
    us10y: Sequence[tuple[str, float]] | None = None,
    us2y: Sequence[tuple[str, float]] | None = None,
    as_of: str | None = None,
    min_obs: int = MIN_PERCENTILE_OBS,
    max_lag_days: int = MAX_INPUT_LAG_CALENDAR_DAYS,
) -> tuple[DailyMacroStress, ...]:
    """Evaluate causal daily 4-pillar Macro Stress series (single source for market & P1)."""
    spx_clean = _clean_series(spx, as_of=as_of, positive_only=True)
    if not spx_clean:
        return ()
    else:
        pass

    eff_as_of = as_of[:10] if as_of is not None else spx_clean[-1][0]
    vix_clean = _clean_series(vix, as_of=eff_as_of, positive_only=True)
    vix3m_clean = _clean_series(vix3m, as_of=eff_as_of, positive_only=True)
    hy_clean = _clean_series(hy_oas, as_of=eff_as_of)
    baa_clean = _clean_series(baa10y, as_of=eff_as_of)
    sofr_clean = _clean_series(sofr_iorb_5d_bp, as_of=eff_as_of)
    real_clean = _clean_series(real10y, as_of=eff_as_of)
    us10y_clean = _clean_series(us10y, as_of=eff_as_of)
    us2y_clean = _clean_series(us2y, as_of=eff_as_of)
    breadth_clean = _clean_series(breadth_above_50ma_pct, as_of=eff_as_of)

    t_spx200 = _CausalMetricTracker(
        _derive_spx_vs_200dma(spx_clean), invert=True, min_obs=min_obs, max_lag_days=max_lag_days
    )
    t_breadth = _CausalMetricTracker(
        breadth_clean, invert=True, min_obs=min_obs, max_lag_days=max_lag_days
    )
    t_vix = _CausalMetricTracker(
        vix_clean, invert=False, min_obs=min_obs, max_lag_days=max_lag_days
    )
    t_vix_ratio = _CausalMetricTracker(
        _derive_ratio(vix_clean, vix3m_clean),
        invert=False,
        min_obs=min_obs,
        max_lag_days=max_lag_days,
    )
    t_hy = _CausalMetricTracker(hy_clean, invert=False, min_obs=min_obs, max_lag_days=max_lag_days)
    t_baa = _CausalMetricTracker(
        baa_clean, invert=False, min_obs=min_obs, max_lag_days=max_lag_days
    )
    t_sofr = _CausalMetricTracker(
        sofr_clean, invert=False, min_obs=min_obs, max_lag_days=max_lag_days
    )
    t_real63 = _CausalMetricTracker(
        _derive_chg_63d(real_clean), invert=False, min_obs=min_obs, max_lag_days=max_lag_days
    )
    t_curve = _CausalMetricTracker(
        _derive_curve_2s10s_bp(us10y_clean, us2y_clean),
        invert=True,
        min_obs=min_obs,
        max_lag_days=max_lag_days,
    )

    state: MacroStressState = "unknown"
    calm_streak = 0
    out: list[DailyMacroStress] = []

    for day, spx_close in spx_clean:
        r_spx200 = t_spx200.advance(day)
        r_breadth = t_breadth.advance(day)
        r_vix = t_vix.advance(day)
        r_vix_ratio = t_vix_ratio.advance(day)
        r_hy = t_hy.advance(day)
        r_baa = t_baa.advance(day)
        r_sofr = t_sofr.advance(day)
        r_real63 = t_real63.advance(day)
        r_curve = t_curve.advance(day)

        p_trend = _build_pillar(
            "trend_breadth",
            (
                _build_metric("spx_vs_200dma", "SPX 相对 200 日线", "%", True, "SPX", r_spx200),
                _build_metric(
                    "sp500_above_50ma_pct",
                    "SP500 站上 50MA 占比",
                    "%",
                    True,
                    "SP500_BREADTH",
                    r_breadth,
                ),
            ),
        )
        p_vol = _build_pillar(
            "vol_tail",
            (
                _build_metric("vix_level", "VIX 水平", "", False, "VIX", r_vix),
                _build_metric(
                    "vix_vix3m_ratio", "VIX ÷ VIX3M", "×", False, "VIX_VIX3M", r_vix_ratio
                ),
            ),
        )
        # Always rank causal credit percentile on long-history BAA10Y (1986+).
        # Short-history HY_OAS stays strictly display-only (percentile=None).
        # SOFR-IORB counts only when >= +10.0bp (post-2021 SRF corridor ceiling).
        p_credit = _build_pillar(
            "credit_funding",
            (
                _build_metric("credit_spread", "信用利差 (BAA10Y)", "%", False, "BAA10Y", r_baa),
                _build_metric(
                    "hy_oas",
                    "高收益债利差 (HY OAS)",
                    "%",
                    False,
                    "HY_OAS",
                    r_hy,
                    display_only=True,
                ),
                _build_sofr_metric(r_sofr),
            ),
        )
        p_rates = _build_pillar(
            "rates_carry",
            (
                _build_metric(
                    "real10y_63d_chg", "10Y 实际利率 63日变动", "pp", False, "REAL10Y", r_real63
                ),
                _build_metric("curve_2s10s", "美债曲线 10Y-2Y", "bp", True, "CURVE_2S10S", r_curve),
            ),
        )

        pillars = (p_trend, p_vol, p_credit, p_rates)
        available_pillars = sum(1 for p in pillars if p.state != "unknown")
        stressed_count = sum(1 for p in pillars if p.stressed)
        raw_state = _raw_state_from_count(stressed_count, available_pillars)
        nxt_state, nxt_streak, nxt_hyst = _step_hysteresis(
            state, calm_streak, stressed_count, available_pillars
        )
        out.append(
            DailyMacroStress(
                date=day,
                spx_close=spx_close,
                state=nxt_state,
                raw_state=raw_state,
                stressed_pillar_count=stressed_count,
                available_pillar_count=available_pillars,
                calm_streak=nxt_streak,
                hysteresis_active=nxt_hyst,
                pillars=pillars,
            )
        )
        state = nxt_state
        calm_streak = nxt_streak

    return tuple(out)


def snapshot_from_series(
    series: Sequence[DailyMacroStress],
    *,
    as_of: str | None = None,
    transition_start_date: str | None = None,
) -> MacroStressSnapshot:
    """Build latest `MacroStressSnapshot` + transition log from a precomputed daily series."""
    if not series:
        return MacroStressSnapshot(
            version=MACRO_STRESS_VERSION,
            as_of=as_of[:10] if as_of is not None else None,
            state="unknown",
            raw_state="unknown",
            state_label=STATE_LABELS["unknown"],
            stressed_pillar_count=0,
            available_pillar_count=0,
            calm_streak=0,
            exit_required_days=EXIT_HYSTERESIS_DAYS,
            hysteresis_active=False,
            summary_zh=_format_summary("unknown", 0, 0, False, 0),
            pillars=_empty_pillars(),
            transitions=(),
        )
    else:
        pass

    eff_as_of = as_of[:10] if as_of is not None else series[-1].date
    transitions: list[MacroStressTransition] = []
    prev_state: MacroStressState = "unknown"
    for item in series:
        if (
            prev_state != "unknown"
            and item.state != "unknown"
            and item.state != prev_state
            and (transition_start_date is None or item.date >= transition_start_date)
        ):
            transitions.append(
                MacroStressTransition(
                    date=item.date,
                    from_state=prev_state,
                    to_state=item.state,
                    stressed_pillar_count=item.stressed_pillar_count,
                )
            )
        else:
            pass
        prev_state = item.state

    latest = series[-1]
    return MacroStressSnapshot(
        version=MACRO_STRESS_VERSION,
        as_of=eff_as_of,
        state=latest.state,
        raw_state=latest.raw_state,
        state_label=STATE_LABELS[latest.state],
        stressed_pillar_count=latest.stressed_pillar_count,
        available_pillar_count=latest.available_pillar_count,
        calm_streak=latest.calm_streak,
        exit_required_days=EXIT_HYSTERESIS_DAYS,
        hysteresis_active=latest.hysteresis_active,
        summary_zh=_format_summary(
            latest.state,
            latest.stressed_pillar_count,
            latest.available_pillar_count,
            latest.hysteresis_active,
            latest.calm_streak,
        ),
        pillars=latest.pillars,
        transitions=tuple(transitions),
    )


def evaluate_macro_stress(
    *,
    spx: Sequence[tuple[str, float]] | None,
    breadth_above_50ma_pct: Sequence[tuple[str, float]] | None = None,
    vix: Sequence[tuple[str, float]] | None = None,
    vix3m: Sequence[tuple[str, float]] | None = None,
    hy_oas: Sequence[tuple[str, float]] | None = None,
    baa10y: Sequence[tuple[str, float]] | None = None,
    sofr_iorb_5d_bp: Sequence[tuple[str, float]] | None = None,
    real10y: Sequence[tuple[str, float]] | None = None,
    us10y: Sequence[tuple[str, float]] | None = None,
    us2y: Sequence[tuple[str, float]] | None = None,
    as_of: str | None = None,
    min_obs: int = MIN_PERCENTILE_OBS,
    max_lag_days: int = MAX_INPUT_LAG_CALENDAR_DAYS,
    transition_start_date: str | None = None,
) -> MacroStressSnapshot:
    """Evaluate causal 4-pillar Macro Stress Model with 2-day exit hysteresis."""
    series = evaluate_macro_stress_series(
        spx=spx,
        breadth_above_50ma_pct=breadth_above_50ma_pct,
        vix=vix,
        vix3m=vix3m,
        hy_oas=hy_oas,
        baa10y=baa10y,
        sofr_iorb_5d_bp=sofr_iorb_5d_bp,
        real10y=real10y,
        us10y=us10y,
        us2y=us2y,
        as_of=as_of,
        min_obs=min_obs,
        max_lag_days=max_lag_days,
    )
    return snapshot_from_series(
        series,
        as_of=as_of,
        transition_start_date=transition_start_date,
    )
