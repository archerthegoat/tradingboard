"""Native Daily SPX Scenario Projector (`spx-path-v1`).

Pure zero-I/O deterministic domain engine (`BARE_IF_LIMIT = 0`):
- ZERO personal thresholds (no `SPX_7600_REF`, no positions, no cash rules).
- ZERO global RNG; ZERO sinusoidal fake wiggles; ZERO unscored manual logits.
- Reuses `app.domain.macro_calendar` (`FOMC/CPI/PCE/NFP` 2025-2027) + 3rd-Friday `OpEx`/`QuadOpEx`
  + deterministic NYSE holiday & `early_1300` schedule (including `12-24` Christmas Eve `0.65x`
  quiet decay and `>=1.0x` when a Tier-1 event falls on an early-close session, skipping `12-25`).
- Short-term IV: `0.75 * VIX9D + 0.25 * VIX` (fallback `VIX`, then RV), scaled `/ 100 / sqrt(252)`.
- Range-aware RV: `0.5 * EWMA(10D half-life) + 0.5 * Yang-Zhang(20D)`.
- Variance blend:
  - `contango`: `0.60 * (0.90 * iv)^2 + 0.40 * rv^2`
  - `flat` / `backwardation` / `unknown`: ZERO VRP shrinkage -> `0.78 * iv^2 + 0.22 * rv^2`
- Event-day variance multiplier clamped to `[1.10, 1.85]`: empirical ratio when `>=12` event days
  and `>=40` quiet days strictly `s <= t - H`, else priors (`FOMC +0.65`, `CPI +0.45`, `NFP +0.45`,
  `PCE +0.30`, `QuadOpEx +0.25`, `OpEx +0.12`).
- Filtered Historical Simulation (FHS) standardized residual empirical quantiles for `band_68`
  and `band_90` (normal fallback when `<20` residuals, explicitly flagged).
- Causal `(above_daily_ema20, above_daily_ma50)` 3-branch conditional base rates (`bear/range/bull`,
  sum == `1.0`, Dirichlet prior `2.0`, strictly `s <= t - H`).
- Trailing `scorecard_days` (default `252`) strictly causal OOS scorecard: multiclass Brier
  in `[0, 2]`, `brier_skill_vs_uniform`, `cov_68_pct`, `cov_90_pct`, `by_vol_term`, `by_gex_regime`.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from app.domain import macro_calendar as mcal
from app.domain.bars import Bar

SPX_PATH_MODEL_VERSION = "spx-path-v1"
SPX_SCENARIO_METHOD: Literal["fhs_conditional_median"] = "fhs_conditional_median"
HISTORY_BARS_LIMIT = 15
MAX_INPUT_LAG_DAYS = 10
EWMA_HALF_LIFE = 10.0
EWMA_LAMBDA = 0.5 ** (1.0 / EWMA_HALF_LIFE)
YZ_WINDOW = 20
DIRICHLET_PRIOR = 2.0
MIN_FHS_SAMPLES = 20
MIN_EVENT_EMP_DAYS = 12
MIN_QUIET_EMP_DAYS = 40
MIN_MULT = 1.10
MAX_MULT = 1.85
EARLY_QUIET_MULT = 0.65
CONTANGO_VRP_SHRINK = 0.90
UNIFORM_BRIER = 2.0 / 3.0
Z_68 = 1.0
Z_90 = 1.6448536269514722

SessionType = Literal["regular", "early_1300"]
VolTermState = Literal["contango", "flat", "backwardation", "unknown"]
GexRegimeKey = Literal["positive_dampening", "negative_amplifying", "neutral", "unavailable"]
BranchKey = Literal["bear", "range", "bull"]
MilestoneSide = Literal["above", "below"]
ScenarioMethod = Literal["fhs_conditional_median"]

EVENT_PRIOR_BOOST: dict[str, float] = {
    "FOMC": 0.65,
    "CPI": 0.45,
    "NFP": 0.45,
    "PCE": 0.30,
    "QUAD_OPEX": 0.25,
    "OPEX": 0.12,
}

_MACRO_EVENTS_BY_DATE: dict[date, list[str]] = {}
for _rel_utc, _ev_date, _code in mcal.US_MACRO_SCHEDULE:
    _MACRO_EVENTS_BY_DATE.setdefault(_ev_date, []).append(_code)
for _ev_key in list(_MACRO_EVENTS_BY_DATE):
    _MACRO_EVENTS_BY_DATE[_ev_key] = sorted(dict.fromkeys(_MACRO_EVENTS_BY_DATE[_ev_key]))


@dataclass(frozen=True, slots=True)
class PriceBand:
    low: float
    high: float


@dataclass(frozen=True, slots=True)
class BranchProbs:
    bear: float
    range: float
    bull: float
    sample_count: int
    dirichlet_prior: float


@dataclass(frozen=True, slots=True)
class RegimeState:
    above_ema20: bool | None
    above_ma50: bool | None


@dataclass(frozen=True, slots=True)
class ForecastDay:
    step: int
    date: str
    session_type: SessionType
    events: tuple[str, ...]
    variance_mult: float
    mult_source: str
    cum_sigma_pct: float
    median: float
    band_68: PriceBand
    band_90: PriceBand


@dataclass(frozen=True, slots=True)
class BucketScore:
    n_origins: int
    brier_score: float | None
    brier_skill_vs_uniform: float | None
    cov_68_pct: float | None
    cov_90_pct: float | None


@dataclass(frozen=True, slots=True)
class PathScorecard:
    n_origins: int
    brier_score: float | None
    brier_uniform: float
    brier_skill_vs_uniform: float | None
    cov_68_pct: float | None
    cov_90_pct: float | None
    by_vol_term: dict[str, BucketScore]
    by_gex_regime: dict[str, BucketScore]


@dataclass(frozen=True, slots=True)
class HistoryBar:
    date: str
    o: float
    h: float
    l: float  # noqa: E741
    c: float
    ema20: float | None


@dataclass(frozen=True, slots=True)
class TechnicalAnchors:
    daily_ema20: float | None = None
    daily_ma50: float | None = None
    daily_ma200: float | None = None
    swing_high_20d: float | None = None
    swing_low_20d: float | None = None


@dataclass(frozen=True, slots=True)
class ScenarioPaths:
    bear: tuple[float, ...]
    range: tuple[float, ...]
    bull: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class MilestoneBranchProbs:
    bear: float
    range: float
    bull: float


@dataclass(frozen=True, slots=True)
class PathMilestone:
    key: str
    label: str
    level: float
    side: MilestoneSide
    p_by_branch: MilestoneBranchProbs


@dataclass(frozen=True, slots=True)
class SpxPathForecast:
    model_version: str
    as_of: str | None
    spot: float | None
    horizon_days: int
    scorecard_days: int
    contains_personal_positions: bool
    is_sr_wall: bool
    vol_term_state: VolTermState
    iv_source: str
    iv_annual_pct: float | None
    rv_annual_pct: float | None
    vrp_shrinkage_factor: float
    base_sigma_daily_pct: float | None
    gex_regime: GexRegimeKey
    regime_state: RegimeState
    branch_probs: BranchProbs
    days: tuple[ForecastDay, ...]
    fhs_sample_count: int
    fhs_fallback_normal: bool
    scorecard: PathScorecard
    warnings: tuple[str, ...]
    history: tuple[HistoryBar, ...] = ()
    anchors: TechnicalAnchors = TechnicalAnchors()
    scenario_paths: ScenarioPaths | None = None
    milestones: tuple[PathMilestone, ...] = ()
    scenario_method: ScenarioMethod = SPX_SCENARIO_METHOD


# ---------------------------------------------------------------------------
# NYSE Trading Calendar, Holidays & Early-Close (`early_1300`)
# ---------------------------------------------------------------------------


def _gregorian_easter(year: int) -> date:
    """Anonymous Gregorian Easter algorithm (Meeus/Jones/Butcher)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month = (h + ell - 7 * m + 114) // 31
    day = ((h + ell - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (n - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last = nxt - timedelta(days=1)
    offset = (last.weekday() - weekday) % 7
    return last - timedelta(days=offset)


def _observed_nyse(d: date) -> date:
    if d.weekday() == 5:
        return d - timedelta(days=1)
    elif d.weekday() == 6:
        return d + timedelta(days=1)
    else:
        return d


def nyse_holidays(year: int) -> frozenset[date]:
    """Deterministic NYSE full-close holiday set for `year`."""
    holidays: set[date] = set()
    nyd = date(year, 1, 1)
    if nyd.weekday() == 6:
        holidays.add(date(year, 1, 2))
    elif nyd.weekday() != 5:
        holidays.add(nyd)
    else:
        pass
    if year >= 1998:
        holidays.add(_nth_weekday(year, 1, 0, 3))  # MLK Day
    else:
        pass
    holidays.add(_nth_weekday(year, 2, 0, 3))  # Presidents' Day
    holidays.add(_gregorian_easter(year) - timedelta(days=2))  # Good Friday
    holidays.add(_last_weekday(year, 5, 0))  # Memorial Day
    if year >= 2022:
        holidays.add(_observed_nyse(date(year, 6, 19)))  # Juneteenth
    else:
        pass
    holidays.add(_observed_nyse(date(year, 7, 4)))  # Independence Day
    holidays.add(_nth_weekday(year, 9, 0, 1))  # Labor Day
    holidays.add(_nth_weekday(year, 11, 3, 4))  # Thanksgiving
    holidays.add(_observed_nyse(date(year, 12, 25)))  # Christmas Day
    return frozenset(holidays)


def nyse_early_closes(year: int) -> frozenset[date]:
    """Deterministic NYSE 13:00 ET early-close sessions (`early_1300`) for `year`."""
    holidays = nyse_holidays(year)
    early: set[date] = set()
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    black_friday = thanksgiving + timedelta(days=1)
    if black_friday not in holidays and black_friday.weekday() < 5:
        early.add(black_friday)
    else:
        pass
    july3 = date(year, 7, 3)
    if july3.weekday() < 5 and july3 not in holidays and date(year, 7, 4).weekday() < 5:
        early.add(july3)
    else:
        pass
    xmas_eve = date(year, 12, 24)
    if xmas_eve.weekday() < 5 and xmas_eve not in holidays and date(year, 12, 25).weekday() < 5:
        early.add(xmas_eve)
    else:
        pass
    return frozenset(early)


def session_type_for_date(day: date) -> SessionType | None:
    """Return `'regular'`, `'early_1300'`, or `None` for weekends / NYSE holidays."""
    if day.weekday() >= 5:
        return None
    else:
        pass
    if day in nyse_holidays(day.year):
        return None
    elif day in nyse_early_closes(day.year):
        return "early_1300"
    else:
        return "regular"


def events_for_date(day: date) -> tuple[str, ...]:
    """Return Tier-1 macro codes (`FOMC/CPI/PCE/NFP`) plus 3rd-Friday `OPEX`/`QUAD_OPEX`."""
    codes = list(_MACRO_EVENTS_BY_DATE.get(day, ()))
    if day == mcal.third_friday_of_month(day.year, day.month):
        codes.append("QUAD_OPEX" if day.month in (3, 6, 9, 12) else "OPEX")
    else:
        pass
    return tuple(sorted(dict.fromkeys(codes)))


def upcoming_trading_days(as_of: date, horizon_days: int) -> list[tuple[date, SessionType]]:
    """Next `horizon_days` NYSE trading sessions strictly after `as_of`."""
    out: list[tuple[date, SessionType]] = []
    cur = as_of
    while len(out) < horizon_days:
        cur = cur + timedelta(days=1)
        st = session_type_for_date(cur)
        if st is not None:
            out.append((cur, st))
        else:
            pass
    return out


# ---------------------------------------------------------------------------
# Pure Math & Causal Feature Precomputation
# ---------------------------------------------------------------------------


def _clean_bars(bars: Sequence[Bar], as_of: str | None) -> list[Bar]:
    cutoff = as_of[:10] if as_of is not None else None
    dedup: dict[str, Bar] = {}
    for b in bars:
        day = b.date[:10]
        if cutoff is not None and day > cutoff:
            continue
        else:
            pass
        if not math.isfinite(b.close) or b.close <= 0.0:
            continue
        else:
            pass
        dedup[day] = b
    return [dedup[d] for d in sorted(dedup)]


def _clean_series(
    series: Sequence[tuple[str, float]] | None,
    as_of: str | None,
    *,
    positive_only: bool = True,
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


def _align_causal_with_lag(
    target_dates: Sequence[str],
    series: Sequence[tuple[str, float]],
    *,
    max_lag_days: int = MAX_INPUT_LAG_DAYS,
) -> list[float | None]:
    out: list[float | None] = []
    ptr = 0
    last_dt: date | None = None
    last_val: float | None = None
    for d_str in target_dates:
        while ptr < len(series) and series[ptr][0] <= d_str:
            last_dt = date.fromisoformat(series[ptr][0])
            last_val = series[ptr][1]
            ptr += 1
        if (
            last_dt is None
            or last_val is None
            or (date.fromisoformat(d_str) - last_dt).days > max_lag_days
        ):
            out.append(None)
        else:
            out.append(last_val)
    return out


def _ema_series(values: Sequence[float], period: int) -> list[float]:
    alpha = 2.0 / float(period + 1)
    out: list[float] = []
    for v in values:
        if not out:
            out.append(v)
        else:
            out.append(alpha * v + (1.0 - alpha) * out[-1])
    return out


def _sma_series(values: Sequence[float], window: int) -> list[float | None]:
    out: list[float | None] = []
    running = 0.0
    for idx, v in enumerate(values):
        running += v
        if idx >= window:
            running -= values[idx - window]
        else:
            pass
        if idx >= window - 1:
            out.append(running / float(window))
        else:
            out.append(None)
    return out


def _ewma_daily_vol(log_rets: Sequence[float | None]) -> list[float | None]:
    """Causal EWMA daily volatility with 10-day half-life (`lambda = 0.5^(1/10)`)."""
    out: list[float | None] = []
    var: float | None = None
    for r in log_rets:
        if r is None:
            out.append(math.sqrt(var) if var is not None and var > 0.0 else None)
        elif var is None:
            var = max(r * r, 1e-8)
            out.append(math.sqrt(var))
        else:
            var = EWMA_LAMBDA * var + (1.0 - EWMA_LAMBDA) * (r * r)
            out.append(math.sqrt(max(var, 1e-12)))
    return out


def _yang_zhang_daily_vol(bars: Sequence[Bar], window: int = YZ_WINDOW) -> list[float | None]:
    """Strictly causal 20-day Yang-Zhang range-aware daily volatility."""
    n = len(bars)
    out: list[float | None] = [None] * n
    o_vals: list[float | None] = [None] * n
    c_vals: list[float | None] = [None] * n
    rs_vals: list[float | None] = [None] * n
    for i in range(1, n):
        b = bars[i]
        prev_c = bars[i - 1].close
        if (
            prev_c > 0.0
            and math.isfinite(b.open)
            and math.isfinite(b.high)
            and math.isfinite(b.low)
            and b.open > 0.0
            and b.high > 0.0
            and b.low > 0.0
            and b.high > b.low
        ):
            o_r = math.log(b.open / prev_c)
            u_r = math.log(b.high / b.open)
            d_r = math.log(b.low / b.open)
            c_r = math.log(b.close / b.open)
            o_vals[i] = o_r
            c_vals[i] = c_r
            rs_vals[i] = u_r * (u_r - c_r) + d_r * (d_r - c_r)
        else:
            pass
    k = 0.34 / (1.34 + float(window + 1) / float(window - 1))
    for i in range(window, n):
        o_win = [v for v in o_vals[i - window + 1 : i + 1] if v is not None]
        c_win = [v for v in c_vals[i - window + 1 : i + 1] if v is not None]
        rs_win = [v for v in rs_vals[i - window + 1 : i + 1] if v is not None]
        if len(o_win) == window and len(c_win) == window and len(rs_win) == window:
            o_mean = math.fsum(o_win) / float(window)
            c_mean = math.fsum(c_win) / float(window)
            var_o = math.fsum((x - o_mean) ** 2 for x in o_win) / float(window - 1)
            var_c = math.fsum((x - c_mean) ** 2 for x in c_win) / float(window - 1)
            var_rs = math.fsum(rs_win) / float(window)
            var_yz = var_o + k * var_c + (1.0 - k) * var_rs
            if math.isfinite(var_yz) and var_yz > 0.0:
                out[i] = math.sqrt(var_yz)
            else:
                pass
        else:
            pass
    return out


def _linear_quantile(sorted_vals: Sequence[float], q: float) -> float:
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0]
    else:
        pass
    pos = max(0.0, min(1.0, q)) * float(n - 1)
    lo = int(math.floor(pos))
    hi = min(n - 1, lo + 1)
    frac = pos - float(lo)
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _classify_vol_term(vix: float | None, vix3m: float | None) -> VolTermState:
    if vix is None or vix3m is None or vix3m <= 0.0:
        return "unknown"
    else:
        ratio = vix / vix3m
        if ratio < 0.95:
            return "contango"
        elif ratio <= 1.0:
            return "flat"
        else:
            return "backwardation"


def _classify_gex(val: float | None) -> GexRegimeKey:
    if val is None or not math.isfinite(val):
        return "unavailable"
    elif val > 0.25:
        return "positive_dampening"
    elif val < -0.25:
        return "negative_amplifying"
    else:
        return "neutral"


def _blend_daily_sigma(
    iv_daily: float | None,
    rv_daily: float | None,
    vol_term: VolTermState,
) -> tuple[float, float]:
    """Return `(base_sigma_daily, vrp_shrinkage_factor)`."""
    if iv_daily is None and rv_daily is None:
        return 0.01, 1.0
    elif iv_daily is None:
        return max(float(rv_daily or 0.01), 1e-6), 1.0
    elif rv_daily is None:
        if vol_term == "contango":
            return max(CONTANGO_VRP_SHRINK * iv_daily, 1e-6), CONTANGO_VRP_SHRINK
        else:
            return max(iv_daily, 1e-6), 1.0
    elif vol_term == "contango" and iv_daily > rv_daily:
        var_b = 0.60 * ((CONTANGO_VRP_SHRINK * iv_daily) ** 2) + 0.40 * (rv_daily**2)
        return math.sqrt(max(var_b, 1e-12)), CONTANGO_VRP_SHRINK
    elif vol_term == "contango":
        # Non-positive VRP (IV <= RV): never apply 0.90x VRP shrinkage.
        var_b = 0.60 * (iv_daily**2) + 0.40 * (rv_daily**2)
        return math.sqrt(max(var_b, 1e-12)), 1.0
    else:
        # flat / backwardation / unknown -> ZERO VRP shrinkage.
        var_b = 0.78 * (iv_daily**2) + 0.22 * (rv_daily**2)
        return math.sqrt(max(var_b, 1e-12)), 1.0


def _clamp_event_mult(val: float) -> float:
    return max(MIN_MULT, min(MAX_MULT, val))


def _day_multiplier(
    ev_codes: Sequence[str],
    sess_type: SessionType,
    emp_mult_by_code: dict[str, float],
) -> tuple[float, str]:
    """Compute day variance multiplier respecting `[1.10, 1.85]` event cap and `0.65x` quiet."""
    if not ev_codes:
        if sess_type == "early_1300":
            return EARLY_QUIET_MULT, "early_1300_quiet"
        else:
            return 1.0, "quiet"
    else:
        has_emp = any(c in emp_mult_by_code for c in ev_codes)
        if has_emp:
            mults = [emp_mult_by_code[c] for c in ev_codes if c in emp_mult_by_code]
            prior_boosts = sum(
                EVENT_PRIOR_BOOST.get(c, 0.0) for c in ev_codes if c not in emp_mult_by_code
            )
            raw = max(mults) + prior_boosts
            src = "empirical"
        else:
            raw = 1.0 + sum(EVENT_PRIOR_BOOST.get(c, 0.0) for c in ev_codes)
            src = "prior"
        eff = _clamp_event_mult(raw)
        if sess_type == "early_1300":
            eff = max(1.0, eff)
            src = f"{src}_early_close_protected"
        else:
            pass
        return round(eff, 4), src


def _empirical_event_multipliers(
    dates_events: Sequence[tuple[str, ...]],
    dates_sess: Sequence[SessionType],
    log_rets: Sequence[float | None],
    max_idx_inclusive: int,
) -> dict[str, float]:
    """Estimate causal empirical variance ratios strictly over indices `<= max_idx_inclusive`."""
    if max_idx_inclusive < 0:
        return {}
    else:
        pass
    quiet_sq: list[float] = []
    by_code_sq: dict[str, list[float]] = {}
    for i in range(1, min(max_idx_inclusive + 1, len(log_rets))):
        r = log_rets[i]
        if r is None:
            continue
        else:
            pass
        r2 = r * r
        evs = dates_events[i]
        if not evs:
            if dates_sess[i] == "regular":
                quiet_sq.append(r2)
            else:
                pass
        else:
            for c in evs:
                by_code_sq.setdefault(c, []).append(r2)
    if len(quiet_sq) < MIN_QUIET_EMP_DAYS:
        return {}
    else:
        pass
    quiet_mean = math.fsum(quiet_sq) / float(len(quiet_sq))
    if quiet_mean <= 0.0:
        return {}
    else:
        pass
    out: dict[str, float] = {}
    for code, vals in by_code_sq.items():
        if len(vals) >= MIN_EVENT_EMP_DAYS:
            ev_mean = math.fsum(vals) / float(len(vals))
            out[code] = round(_clamp_event_mult(ev_mean / quiet_mean), 4)
        else:
            pass
    return out


def _normalize_branch_probs(
    counts: dict[BranchKey, int],
    *,
    prior: float = DIRICHLET_PRIOR,
) -> BranchProbs:
    total = counts["bear"] + counts["range"] + counts["bull"]
    denom = float(total) + 3.0 * prior
    p_bear = round((float(counts["bear"]) + prior) / denom, 6)
    p_range = round((float(counts["range"]) + prior) / denom, 6)
    p_bull = round(1.0 - p_bear - p_range, 6)
    return BranchProbs(
        bear=p_bear,
        range=p_range,
        bull=p_bull,
        sample_count=total,
        dirichlet_prior=prior,
    )


def _outcome_branch(log_ret_h: float, cum_sigma_h: float) -> BranchKey:
    thresh = 0.5 * cum_sigma_h
    if log_ret_h < -thresh:
        return "bear"
    elif log_ret_h > thresh:
        return "bull"
    else:
        return "range"


def _summarize_bucket(
    briers: list[float],
    in68: list[bool],
    in90: list[bool],
) -> BucketScore:
    n = len(briers)
    if n == 0:
        return BucketScore(0, None, None, None, None)
    else:
        mean_brier = math.fsum(briers) / float(n)
        skill = 1.0 - (mean_brier / UNIFORM_BRIER)
        cov68 = (float(sum(1 for x in in68 if x)) / float(n)) * 100.0
        cov90 = (float(sum(1 for x in in90 if x)) / float(n)) * 100.0
        return BucketScore(
            n_origins=n,
            brier_score=round(mean_brier, 4),
            brier_skill_vs_uniform=round(skill, 4),
            cov_68_pct=round(cov68, 1),
            cov_90_pct=round(cov90, 1),
        )


def _safe_ohlc(bar: Bar) -> tuple[float, float, float, float]:
    raw_c = bar.close
    raw_o = bar.open if math.isfinite(bar.open) and bar.open > 0.0 else raw_c
    raw_h = (
        max(bar.high, raw_o, raw_c)
        if math.isfinite(bar.high) and bar.high > 0.0
        else max(raw_o, raw_c)
    )
    raw_l = (
        min(bar.low, raw_o, raw_c)
        if math.isfinite(bar.low) and bar.low > 0.0
        else min(raw_o, raw_c)
    )
    return round(raw_o, 2), round(raw_h, 2), round(raw_l, 2), round(raw_c, 2)


def _empty_forecast(
    horizon_days: int,
    scorecard_days: int,
    as_of: str | None,
    warning: str,
) -> SpxPathForecast:
    return SpxPathForecast(
        model_version=SPX_PATH_MODEL_VERSION,
        as_of=as_of[:10] if as_of is not None else None,
        spot=None,
        horizon_days=horizon_days,
        scorecard_days=scorecard_days,
        contains_personal_positions=False,
        is_sr_wall=False,
        vol_term_state="unknown",
        iv_source="unavailable",
        iv_annual_pct=None,
        rv_annual_pct=None,
        vrp_shrinkage_factor=1.0,
        base_sigma_daily_pct=None,
        gex_regime="unavailable",
        regime_state=RegimeState(above_ema20=None, above_ma50=None),
        branch_probs=BranchProbs(
            bear=0.333333,
            range=0.333334,
            bull=0.333333,
            sample_count=0,
            dirichlet_prior=DIRICHLET_PRIOR,
        ),
        days=(),
        fhs_sample_count=0,
        fhs_fallback_normal=True,
        scorecard=PathScorecard(
            n_origins=0,
            brier_score=None,
            brier_uniform=round(UNIFORM_BRIER, 4),
            brier_skill_vs_uniform=None,
            cov_68_pct=None,
            cov_90_pct=None,
            by_vol_term={},
            by_gex_regime={},
        ),
        warnings=(warning,),
        history=(),
        anchors=TechnicalAnchors(),
        scenario_paths=None,
        milestones=(),
        scenario_method=SPX_SCENARIO_METHOD,
    )


def project_spx_path(
    spx_bars: Sequence[Bar],
    *,
    vix_series: Sequence[tuple[str, float]] | None = None,
    vix9d_series: Sequence[tuple[str, float]] | None = None,
    vix3m_series: Sequence[tuple[str, float]] | None = None,
    gex_series: Sequence[tuple[str, float]] | None = None,
    horizon_days: int = 5,
    scorecard_days: int = 252,
    as_of: str | None = None,
) -> SpxPathForecast:
    """Project causal H-day SPX cone & trailing OOS scorecard (zero lookahead, zero RNG)."""
    h_days = int(horizon_days)
    sc_days = int(scorecard_days)
    if h_days < 3 or h_days > 10:
        raise ValueError("horizon_days must be between 3 and 10")
    else:
        pass
    if sc_days < 20 or sc_days > 504:
        raise ValueError("scorecard_days must be between 20 and 504")
    else:
        pass

    bars = _clean_bars(spx_bars, as_of)
    if len(bars) < 30:
        return _empty_forecast(
            h_days, sc_days, as_of, "SPX 有效历史不足 30 个交易日，暂无法生成路径。"
        )
    else:
        pass

    dates = [b.date[:10] for b in bars]
    closes = [b.close for b in bars]
    n = len(bars)
    eff_as_of_str = dates[-1]
    eff_as_of_dt = date.fromisoformat(eff_as_of_str)
    spot = closes[-1]

    vix_clean = _clean_series(vix_series, eff_as_of_str, positive_only=True)
    vix9d_clean = _clean_series(vix9d_series, eff_as_of_str, positive_only=True)
    vix3m_clean = _clean_series(vix3m_series, eff_as_of_str, positive_only=True)
    gex_clean = _clean_series(gex_series, eff_as_of_str, positive_only=False)

    vix_al = _align_causal_with_lag(dates, vix_clean)
    vix9d_al = _align_causal_with_lag(dates, vix9d_clean)
    vix3m_al = _align_causal_with_lag(dates, vix3m_clean)
    gex_al = _align_causal_with_lag(dates, gex_clean)

    log_rets: list[float | None] = [None]
    for i in range(1, n):
        log_rets.append(math.log(closes[i] / closes[i - 1]))
    ewma_vol = _ewma_daily_vol(log_rets)
    yz_vol = _yang_zhang_daily_vol(bars, YZ_WINDOW)
    ema20 = _ema_series(closes, 20)
    ma50 = _sma_series(closes, 50)
    ma200 = _sma_series(closes, 200)

    dates_dt = [date.fromisoformat(d) for d in dates]
    dates_events = [events_for_date(d) for d in dates_dt]
    dates_sess: list[SessionType] = [
        "early_1300" if session_type_for_date(d) == "early_1300" else "regular" for d in dates_dt
    ]

    sqrt_252 = math.sqrt(252.0)
    base_sigmas: list[float] = []
    vol_terms: list[VolTermState] = []
    gex_regimes: list[GexRegimeKey] = []
    iv_sources: list[str] = []
    iv_annuals: list[float | None] = []
    rv_annuals: list[float | None] = []
    shrink_factors: list[float] = []
    states: list[tuple[bool | None, bool | None]] = []

    for i in range(n):
        v_val = vix_al[i]
        v9_val = vix9d_al[i]
        v3_val = vix3m_al[i]
        if v9_val is not None and v_val is not None:
            iv_pct: float | None = 0.75 * v9_val + 0.25 * v_val
            iv_src = "0.75*VIX9D+0.25*VIX"
        elif v_val is not None:
            iv_pct = v_val
            iv_src = "VIX"
        elif v9_val is not None:
            iv_pct = v9_val
            iv_src = "VIX9D"
        else:
            iv_pct = None
            iv_src = "RV_FALLBACK"
        iv_daily = (iv_pct / 100.0 / sqrt_252) if iv_pct is not None else None

        e_v = ewma_vol[i]
        y_v = yz_vol[i]
        if e_v is not None and y_v is not None:
            rv_daily: float | None = 0.5 * e_v + 0.5 * y_v
        elif e_v is not None:
            rv_daily = e_v
        elif y_v is not None:
            rv_daily = y_v
        else:
            rv_daily = None

        vterm = _classify_vol_term(v_val, v3_val)
        b_sig, shrink = _blend_daily_sigma(iv_daily, rv_daily, vterm)
        base_sigmas.append(b_sig)
        vol_terms.append(vterm)
        gex_regimes.append(_classify_gex(gex_al[i]))
        iv_sources.append(iv_src)
        iv_annuals.append(round(iv_pct, 2) if iv_pct is not None else None)
        rv_annuals.append(round(rv_daily * sqrt_252 * 100.0, 2) if rv_daily is not None else None)
        shrink_factors.append(shrink)
        above_20: bool | None = closes[i] > ema20[i] if i >= 19 else None
        above_50: bool | None = closes[i] > ma50[i] if ma50[i] is not None else None
        states.append((above_20, above_50))

    # Precompute causal standardized residuals using prior-based day multipliers for historical
    # origin `s -> s + step` (strictly causal: uses only known calendar + base_sigma[s]).
    empty_emp: dict[str, float] = {}
    prior_mults = [_day_multiplier(dates_events[i], dates_sess[i], empty_emp)[0] for i in range(n)]

    # Prefix sum of prior multipliers so cumulative variance from origin s for step h is O(1).
    mult_prefix = [0.0] * (n + 1)
    for i in range(n):
        mult_prefix[i + 1] = mult_prefix[i] + prior_mults[i]

    def _hist_cum_sigma(origin: int, step: int) -> float:
        sum_m = mult_prefix[origin + step + 1] - mult_prefix[origin + 1]
        var = (base_sigmas[origin] ** 2) * max(sum_m, 1e-6)
        return math.sqrt(max(var, 1e-12))

    # Precompute z-residuals and branch outcomes per historical origin for O(1) lookup.
    z_by_step: list[list[float | None]] = []
    for step in range(1, h_days + 1):
        arr: list[float | None] = [None] * n
        for s in range(0, n - step):
            sig_s = _hist_cum_sigma(s, step)
            arr[s] = math.log(closes[s + step] / closes[s]) / sig_s
        z_by_step.append(arr)

    outcome_h: list[BranchKey | None] = [None] * n
    for s in range(0, n - h_days):
        sig_h = _hist_cum_sigma(s, h_days)
        lr_h = math.log(closes[s + h_days] / closes[s])
        outcome_h[s] = _outcome_branch(lr_h, sig_h)

    def _branch_probs_at(origin: int) -> BranchProbs:
        st = states[origin]
        counts: dict[BranchKey, int] = {"bear": 0, "range": 0, "bull": 0}
        max_s = origin - h_days
        if max_s >= 0:
            for s in range(0, max_s + 1):
                out_c = outcome_h[s]
                if out_c is not None and states[s] == st:
                    counts[out_c] += 1
                else:
                    pass
        else:
            pass
        return _normalize_branch_probs(counts)

    def _fhs_quantiles_at(
        origin: int, step: int
    ) -> tuple[float, float, float, float, float, int, bool]:
        arr = z_by_step[step - 1]
        max_s = origin - step
        vals = [arr[s] for s in range(0, max_s + 1) if arr[s] is not None] if max_s >= 0 else []
        sample_n = len(vals)
        if sample_n < MIN_FHS_SAMPLES:
            return -Z_90, -Z_68, 0.0, Z_68, Z_90, sample_n, True
        else:
            sv = sorted(float(v) for v in vals if v is not None)
            return (
                _linear_quantile(sv, 0.05),
                _linear_quantile(sv, 0.16),
                _linear_quantile(sv, 0.50),
                _linear_quantile(sv, 0.84),
                _linear_quantile(sv, 0.95),
                sample_n,
                False,
            )

    # Trailing OOS causal scorecard (every origin `o` strictly uses `s <= o - h_days`).
    sc_end = n - 1 - h_days
    sc_start = max(20, sc_end - sc_days + 1)
    all_briers: list[float] = []
    all_in68: list[bool] = []
    all_in90: list[bool] = []
    vt_buckets: dict[str, tuple[list[float], list[bool], list[bool]]] = {}
    gx_buckets: dict[str, tuple[list[float], list[bool], list[bool]]] = {}

    if sc_end >= sc_start:
        for o in range(sc_start, sc_end + 1):
            probs = _branch_probs_at(o)
            actual = outcome_h[o]
            if actual is None:
                continue
            else:
                pass
            y_b = 1.0 if actual == "bear" else 0.0
            y_r = 1.0 if actual == "range" else 0.0
            y_u = 1.0 if actual == "bull" else 0.0
            brier = (probs.bear - y_b) ** 2 + (probs.range - y_r) ** 2 + (probs.bull - y_u) ** 2
            q05, q16, _q50, q84, q95, _sn, _fb = _fhs_quantiles_at(o, h_days)
            sig_o = _hist_cum_sigma(o, h_days)
            spot_o = closes[o]
            realized = closes[o + h_days]
            hit68 = (spot_o * math.exp(sig_o * q16)) <= realized <= (spot_o * math.exp(sig_o * q84))
            hit90 = (spot_o * math.exp(sig_o * q05)) <= realized <= (spot_o * math.exp(sig_o * q95))
            all_briers.append(brier)
            all_in68.append(hit68)
            all_in90.append(hit90)

            vk = vol_terms[o]
            vb = vt_buckets.setdefault(vk, ([], [], []))
            vb[0].append(brier)
            vb[1].append(hit68)
            vb[2].append(hit90)

            gk = gex_regimes[o]
            gb = gx_buckets.setdefault(gk, ([], [], []))
            gb[0].append(brier)
            gb[1].append(hit68)
            gb[2].append(hit90)
    else:
        pass

    overall_sc = _summarize_bucket(all_briers, all_in68, all_in90)
    scorecard = PathScorecard(
        n_origins=overall_sc.n_origins,
        brier_score=overall_sc.brier_score,
        brier_uniform=round(UNIFORM_BRIER, 4),
        brier_skill_vs_uniform=overall_sc.brier_skill_vs_uniform,
        cov_68_pct=overall_sc.cov_68_pct,
        cov_90_pct=overall_sc.cov_90_pct,
        by_vol_term={k: _summarize_bucket(*v) for k, v in sorted(vt_buckets.items())},
        by_gex_regime={k: _summarize_bucket(*v) for k, v in sorted(gx_buckets.items())},
    )

    # Current origin forecast (`t = n - 1`).
    cur_idx = n - 1
    emp_mults = _empirical_event_multipliers(dates_events, dates_sess, log_rets, cur_idx - h_days)
    future_sessions = upcoming_trading_days(eff_as_of_dt, h_days)
    base_var = base_sigmas[cur_idx] ** 2
    cum_var = 0.0
    cum_sigmas: list[float] = []
    forecast_days: list[ForecastDay] = []
    fhs_n = 0
    fhs_fallback = False

    for step_idx, (f_dt, f_sess) in enumerate(future_sessions, start=1):
        evs = events_for_date(f_dt)
        mult, mult_src = _day_multiplier(evs, f_sess, emp_mults)
        cum_var += base_var * mult
        cum_sigma = math.sqrt(max(cum_var, 1e-12))
        cum_sigmas.append(cum_sigma)
        q05, q16, q50, q84, q95, sn, fb = _fhs_quantiles_at(cur_idx, step_idx)
        if step_idx == h_days:
            fhs_n = sn
            fhs_fallback = fb
        else:
            pass
        forecast_days.append(
            ForecastDay(
                step=step_idx,
                date=f_dt.isoformat(),
                session_type=f_sess,
                events=evs,
                variance_mult=mult,
                mult_source=mult_src,
                cum_sigma_pct=round(cum_sigma * 100.0, 2),
                median=round(spot * math.exp(cum_sigma * q50), 2),
                band_68=PriceBand(
                    low=round(spot * math.exp(cum_sigma * q16), 2),
                    high=round(spot * math.exp(cum_sigma * q84), 2),
                ),
                band_90=PriceBand(
                    low=round(spot * math.exp(cum_sigma * q05), 2),
                    high=round(spot * math.exp(cum_sigma * q95), 2),
                ),
            )
        )

    # Last 15 SPX daily bars strictly <= as_of with causal EMA20 (None before 20-bar warmup).
    hist_start = max(0, n - HISTORY_BARS_LIMIT)
    history_bars: list[HistoryBar] = []
    for idx in range(hist_start, n):
        o_v, h_v, l_v, c_v = _safe_ohlc(bars[idx])
        ema_v: float | None = round(ema20[idx], 2) if idx >= 19 else None
        history_bars.append(
            HistoryBar(
                date=dates[idx],
                o=o_v,
                h=h_v,
                l=l_v,
                c=c_v,
                ema20=ema_v,
            )
        )

    # 100% public technical anchors strictly <= as_of (zero personal levels, zero GEX).
    daily_ema20_val: float | None = round(ema20[cur_idx], 2) if cur_idx >= 19 else None
    daily_ma50_val: float | None = round(ma50[cur_idx], 2) if ma50[cur_idx] is not None else None
    daily_ma200_val: float | None = round(ma200[cur_idx], 2) if ma200[cur_idx] is not None else None
    if n >= 20:
        win20 = bars[n - 20 : n]
        swing_hi_20d: float | None = round(max(_safe_ohlc(b)[1] for b in win20), 2)
        swing_lo_20d: float | None = round(min(_safe_ohlc(b)[2] for b in win20), 2)
    else:
        swing_hi_20d = None
        swing_lo_20d = None
    anchors = TechnicalAnchors(
        daily_ema20=daily_ema20_val,
        daily_ma50=daily_ma50_val,
        daily_ma200=daily_ma200_val,
        swing_high_20d=swing_hi_20d,
        swing_low_20d=swing_lo_20d,
    )

    # Closed-form causal conditional median scenario paths + branch-conditional milestones.
    # Partitions causal origins `s <= cur_idx - h_days` by `_outcome_branch` (±0.5σ), matching
    # current `regime_state` first when each branch has >= 20 origins (else unconditional).
    max_origin = cur_idx - h_days
    cur_state = states[cur_idx]
    branch_origins: dict[BranchKey, list[int]] = {"bear": [], "range": [], "bull": []}
    if not fhs_fallback and max_origin >= 0:
        cond_origins: dict[BranchKey, list[int]] = {"bear": [], "range": [], "bull": []}
        uncond_origins: dict[BranchKey, list[int]] = {"bear": [], "range": [], "bull": []}
        for s in range(0, max_origin + 1):
            b_key = outcome_h[s]
            if b_key is not None and all(
                z_by_step[st - 1][s] is not None for st in range(1, h_days + 1)
            ):
                uncond_origins[b_key].append(s)
                if states[s] == cur_state:
                    cond_origins[b_key].append(s)
                else:
                    pass
            else:
                pass
        if all(len(cond_origins[k]) >= 20 for k in ("bear", "range", "bull")):
            branch_origins = cond_origins
        else:
            branch_origins = uncond_origins
    else:
        pass

    has_all_branches = (
        not fhs_fallback
        and len(cum_sigmas) == h_days
        and len(branch_origins["bear"]) > 0
        and len(branch_origins["range"]) > 0
        and len(branch_origins["bull"]) > 0
    )

    if has_all_branches:
        paths_by_branch: dict[BranchKey, tuple[float, ...]] = {}
        for b_key in ("bear", "range", "bull"):
            origins_k = branch_origins[b_key]
            pts: list[float] = []
            for step_idx in range(1, h_days + 1):
                z_step_arr = z_by_step[step_idx - 1]
                z_vals = sorted(
                    float(z_step_arr[s]) for s in origins_k if z_step_arr[s] is not None
                )
                med_z = _linear_quantile(z_vals, 0.50)
                pts.append(round(spot * math.exp(cum_sigmas[step_idx - 1] * med_z), 2))
            paths_by_branch[b_key] = tuple(pts)
        scenario_paths: ScenarioPaths | None = ScenarioPaths(
            bear=paths_by_branch["bear"],
            range=paths_by_branch["range"],
            bull=paths_by_branch["bull"],
        )

        cum_sigma_end = cum_sigmas[-1]
        terminal_prices_by_branch: dict[BranchKey, list[float]] = {
            b_key: [
                spot * math.exp(cum_sigma_end * float(z_by_step[h_days - 1][s]))
                for s in branch_origins[b_key]
                if z_by_step[h_days - 1][s] is not None
            ]
            for b_key in ("bear", "range", "bull")
        }

        milestone_specs: tuple[tuple[str, str, float | None, MilestoneSide], ...] = (
            (
                "close_above_daily_ema20",
                f"{h_days}日收盘于日EMA20之上",
                anchors.daily_ema20,
                "above",
            ),
            (
                "close_above_daily_ma50",
                f"{h_days}日收盘于50MA之上",
                anchors.daily_ma50,
                "above",
            ),
            (
                "close_above_swing_high_20d",
                f"{h_days}日收盘于20D高点之上",
                anchors.swing_high_20d,
                "above",
            ),
            (
                "close_below_swing_low_20d",
                f"{h_days}日收盘于20D低点之下",
                anchors.swing_low_20d,
                "below",
            ),
        )
        milestones_list: list[PathMilestone] = []
        for m_key, m_label, m_level, m_side in milestone_specs:
            if m_level is None or not math.isfinite(m_level) or m_level <= 0.0:
                continue
            else:
                pass
            p_map: dict[BranchKey, float] = {}
            for b_key in ("bear", "range", "bull"):
                t_prices = terminal_prices_by_branch[b_key]
                if m_side == "above":
                    hits = sum(1 for p in t_prices if p > m_level)
                else:
                    hits = sum(1 for p in t_prices if p < m_level)
                p_map[b_key] = round(float(hits) / float(len(t_prices)), 4)
            milestones_list.append(
                PathMilestone(
                    key=m_key,
                    label=m_label,
                    level=round(m_level, 2),
                    side=m_side,
                    p_by_branch=MilestoneBranchProbs(
                        bear=p_map["bear"],
                        range=p_map["range"],
                        bull=p_map["bull"],
                    ),
                )
            )
        milestones: tuple[PathMilestone, ...] = tuple(milestones_list)
    else:
        scenario_paths = None
        milestones = ()

    warnings: list[str] = []
    if fhs_fallback:
        warnings.append(f"FHS 样本不足 {MIN_FHS_SAMPLES} 日，已回退标准正态分位。")
    else:
        pass
    if iv_sources[cur_idx] == "RV_FALLBACK":
        warnings.append("VIX/VIX9D 缺失或滞后，波动率已回退至区间实现波动率。")
    else:
        pass
    if vol_terms[cur_idx] == "unknown":
        warnings.append("VIX/VIX3M 期限结构缺失或滞后，未施加 VRP 折减。")
    else:
        pass

    return SpxPathForecast(
        model_version=SPX_PATH_MODEL_VERSION,
        as_of=eff_as_of_str,
        spot=round(spot, 2),
        horizon_days=h_days,
        scorecard_days=sc_days,
        contains_personal_positions=False,
        is_sr_wall=False,
        vol_term_state=vol_terms[cur_idx],
        iv_source=iv_sources[cur_idx],
        iv_annual_pct=iv_annuals[cur_idx],
        rv_annual_pct=rv_annuals[cur_idx],
        vrp_shrinkage_factor=shrink_factors[cur_idx],
        base_sigma_daily_pct=round(base_sigmas[cur_idx] * 100.0, 3),
        gex_regime=gex_regimes[cur_idx],
        regime_state=RegimeState(above_ema20=cur_state[0], above_ma50=cur_state[1]),
        branch_probs=_branch_probs_at(cur_idx),
        days=tuple(forecast_days),
        fhs_sample_count=fhs_n,
        fhs_fallback_normal=fhs_fallback,
        scorecard=scorecard,
        warnings=tuple(warnings),
        history=tuple(history_bars),
        anchors=anchors,
        scenario_paths=scenario_paths,
        milestones=milestones,
        scenario_method=SPX_SCENARIO_METHOD,
    )
