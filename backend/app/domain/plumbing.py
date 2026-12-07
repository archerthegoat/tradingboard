"""Macro funding, credit & leverage descriptive plumbing calculations (Wave 2C-1).

Strictly pure Python with zero I/O, zero pandas/numpy, zero lookahead, and zero retail
"net liquidity" (`WALCL - TGA - RRP`) arithmetic or equity return regressions.

Every observation is filtered by its causal availability date `available_on(obs_date) <= as_of`
(never raw `obs_date <= as_of` for lagged FRED releases), percentiles are strictly expanding-window
over visible history, and missing/stale observations remain `None` / `"unknown"` (no zero-fill).
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from app.domain import market
from app.domain.calendar import (
    AvailRule,
    available_on,
    count_trading_days_between,
    expected_obs_date,
    first_trading_day_on_or_after,
    shift_trading_days,
    trading_days_in_month,
)
from app.domain.market import Series

PLUMBING_VERSION = "plumbing-v1"
EVIDENCE_STATUS: Literal["descriptive_only"] = "descriptive_only"
PREDICTIVE_VALIDITY: Literal["NO-GO"] = "NO-GO"

ADMIN_RATE_CUTOVER = "2021-07-29"
IOER_LAST_DATE = "2021-07-28"

SOFR_IORB_MEDIAN_WINDOW = 5
SOFR_IORB_MEDIAN_MAX_SPAN_SESSIONS = 7
SOFR_IORB_TIGHTENING_MAX_BP = 5.0
SRF_STRESSED_BN = 0.5
RRP_LOW_BUFFER_BN = 50.0
RESERVES_DECLINE_WEEKS = 13
RESERVES_SHORT_WEEKS = 4
SRF_ACTIVITY_WINDOW = 252

MIN_EXPANDING_OBS_DAILY = 252
MIN_EXPANDING_OBS_WEEKLY = 52

MILLIONS_PER_TRILLION = 1_000_000.0

FundingState = Literal["ample", "tightening", "stressed", "unknown"]
AdminRateSource = Literal["IORB", "IOER"]
LeverageSignState = Literal["tight_stress", "loose_expansion", "neutral", "unknown"]
PercentileStatus = Literal["ok", "insufficient_history", "not_applicable"]
FreshnessStatus = Literal["ok", "stale", "missing"]
PlumbingCadence = Literal["daily", "weekly"]

NFCILEVERAGE_POSITIVE_MEANING = (
    "正值（> 0）：杠杆紧绷 / 去杠杆压力态（如 2008-11 +3.00、2020-03 +0.76）"
)
NFCILEVERAGE_NEGATIVE_MEANING = (
    "负值（< 0）：杠杆宽松 / 债务扩张态（如 2006-06 -0.53、2021-11 -0.45）"
)
NFCILEVERAGE_ZERO_MEANING = "0 轴：1971 年以来历史均值"
NFCILEVERAGE_METHODOLOGY_CAVEAT = (
    "芝加哥联储杠杆子指数（NFCILEVERAGE）偏重季频金融账户 Z.1 数据且每周重估全历史，"
    "仅作现状描述，严禁用于无 vintage 历史回测或择时预测。"
)


@dataclass(frozen=True)
class PlumbingSummary:
    """Deterministic summary shared identically by Page 1 API and `tb snapshot market`."""

    as_of: str | None
    funding_state: FundingState
    sofr_iorb_bp: float | None
    sofr_iorb_5d_median_bp: float | None
    is_period_end_window: bool | None
    srf_takeup_bn: float | None
    rrp_buffer_bn: float | None
    reserves_tn: float | None
    baa10y_pct: float | None
    anfci: float | None
    nfci_leverage: float | None
    evidence_status: Literal["descriptive_only"] = EVIDENCE_STATUS
    predictive_validity: Literal["NO-GO"] = PREDICTIVE_VALIDITY
    methodology_version: str = PLUMBING_VERSION
    admin_rate_source: AdminRateSource | None = None
    period_end_ref_date: str | None = None
    period_end_reason: str | None = None
    obs_dates: Mapping[str, str | None] = field(default_factory=dict)
    reasons: tuple[str, ...] = ()
    missing_inputs: tuple[str, ...] = ()
    stale_inputs: tuple[str, ...] = ()


@dataclass(frozen=True)
class PlumbingSeriesView:
    """One series with causal latest point, expanding percentile, freshness, and history."""

    key: str
    label: str
    unit: str
    cadence: PlumbingCadence
    source_ids: tuple[str, ...]
    avail_rule: AvailRule
    events_eligible: bool
    obs_date: str | None
    available_date: str | None
    value: float | None
    change_1w: float | None
    change_1m: float | None
    expanding_percentile: float | None
    n_obs: int
    history_start_observed: str | None
    percentile_status: PercentileStatus
    freshness_status: FreshnessStatus
    expected_obs: str | None
    caveats: tuple[str, ...]
    history: tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class BalanceSheetComponent:
    """One standalone Fed balance sheet component (never subtracted into retail net liquidity)."""

    key: str
    label: str
    basis: Literal["wednesday_level", "week_average"]
    unit: Literal["tn_usd"]
    obs_date: str | None
    value: float | None
    history: tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class LeverageLegend:
    """Explicit sign and vintage contract for NFCILEVERAGE."""

    series: Literal["NFCILEVERAGE"]
    sign_state: LeverageSignState
    positive_meaning: str
    negative_meaning: str
    zero_meaning: str
    methodology_caveat: str


@dataclass(frozen=True)
class PlumbingPanel:
    """Rich panel for Page 3 (`/api/screens/volatility`) and `tb snapshot volatility`."""

    as_of: str | None
    methodology_version: str
    evidence_status: Literal["descriptive_only"]
    predictive_validity: Literal["NO-GO"]
    summary: PlumbingSummary
    reserves_4w_change_tn: float | None
    reserves_13w_change_tn: float | None
    srf_takeup_days_252: int | None
    sofr_iorb_5d_median_history: tuple[tuple[str, float], ...]
    series: tuple[PlumbingSeriesView, ...]
    balance_sheet_obs_date: str | None
    balance_sheet_note: str
    balance_sheet_components: tuple[BalanceSheetComponent, ...]
    leverage_legend: LeverageLegend
    caveats: tuple[str, ...]


def _clean_series(points: Sequence[tuple[str, float]]) -> Series:
    by_day: dict[str, float] = {}
    for d, v in points:
        if isinstance(v, bool) or not math.isfinite(v):
            continue
        else:
            by_day[d[:10]] = float(v)
    return [(d, by_day[d]) for d in sorted(by_day)]


def filter_visible(series: Series, avail_rule: AvailRule, as_of: str | None) -> Series:
    """Return chronologically sorted finite observations with `available_on(d) <= as_of`."""
    cleaned = _clean_series(series)
    if as_of is None:
        return cleaned
    else:
        cutoff = as_of[:10]
        return [(d, v) for d, v in cleaned if available_on(d, avail_rule) <= cutoff]


def splice_admin_rate(ioer: Series, iorb: Series) -> tuple[Series, dict[str, AdminRateSource]]:
    """Zero-gap splice of `IOER` (`<= 2021-07-28`) and `IORB` (`>= 2021-07-29`)."""
    merged: dict[str, tuple[float, AdminRateSource]] = {}
    for d, v in _clean_series(ioer):
        if d <= IOER_LAST_DATE:
            merged[d] = (v, "IOER")
        else:
            pass
    for d, v in _clean_series(iorb):
        if d >= ADMIN_RATE_CUTOVER:
            merged[d] = (v, "IORB")
        else:
            pass
    ordered = sorted(merged)
    return [(d, merged[d][0]) for d in ordered], {d: merged[d][1] for d in ordered}


def compute_sofr_iorb_spread(
    sofr: Series,
    ioer: Series,
    iorb: Series,
    *,
    as_of: str | None = None,
) -> list[tuple[str, float, AdminRateSource]]:
    """Compute same-observation-date `(SOFR(d) - admin_rate(d)) * 100` in bp, causally filtered.

    Never pairs `SOFR(d-1)` with `IORB(d)` (which creates artificial ±25bp spikes on FOMC days).
    Causal availability of the spread for date `d` is `available_on(d, "t1")` because `SOFR(d)` is
    published the following business morning.
    """
    admin_series, admin_sources = splice_admin_rate(ioer, iorb)
    admin_by_day = dict(admin_series)
    sofr_visible = filter_visible(sofr, "t1", as_of)
    out: list[tuple[str, float, AdminRateSource]] = []
    for d, sofr_val in sofr_visible:
        admin_val = admin_by_day.get(d)
        if admin_val is None:
            continue
        else:
            pass
        # Whole-bp-safe arithmetic: avoids float artifacts like (4.45 - 4.40) * 100 == 4.9999999...
        bp = round((sofr_val - admin_val) * 100.0, 2)
        out.append((d, bp, admin_sources[d]))
    return out


def compute_rolling_median(
    points: Sequence[tuple[str, float]],
    *,
    window: int = SOFR_IORB_MEDIAN_WINDOW,
    max_span_sessions: int = SOFR_IORB_MEDIAN_MAX_SPAN_SESSIONS,
) -> list[tuple[str, float]]:
    """Rolling median over `window` obs requiring all `window` obs within `max_span_sessions`."""
    if window < 1:
        raise ValueError("window must be >= 1")
    else:
        pass
    out: list[tuple[str, float]] = []
    for idx in range(window - 1, len(points)):
        chunk = points[idx - window + 1 : idx + 1]
        span = count_trading_days_between(chunk[0][0], chunk[-1][0])
        if span > max_span_sessions:
            continue
        else:
            pass
        vals = sorted(v for _, v in chunk)
        mid = len(vals) // 2
        med = vals[mid] if len(vals) % 2 == 1 else (vals[mid - 1] + vals[mid]) / 2.0
        out.append((chunk[-1][0], round(med, 1)))
    return out


def is_period_end_window(day: str) -> tuple[bool, str | None]:
    """True when `day` falls in a settlement/window-dressing/tax-date funding distortion window.

    Pure stdlib over NYSE trading days:
    - Year-end: last 3 trading days of Dec OR first 2 trading days of Jan.
    - Quarter-end (Mar/Jun/Sep/Dec): last 2 trading days of month or 1st trading day of next month.
    - Month-end: last trading day of month OR first trading day of next month.
    - US Tax & coupon-settlement dates (Apr/Jun/Sep/Dec): `{s-1, s, s+1}` in trading days where
      `s` is the first NYSE trading day on or after the 15th (covers Sep 16, 2019 & Apr 15 tax day).
    """
    d = date.fromisoformat(day[:10])
    month_days = trading_days_in_month(d.year, d.month)
    if not month_days:
        return False, None
    else:
        pass

    if d.month == 12 and d in month_days[-3:] or d.month == 1 and d in month_days[:2]:
        return True, "year_end"
    else:
        pass

    if (
        d.month in (3, 6, 9, 12)
        and d in month_days[-2:]
        or d.month in (1, 4, 7, 10)
        and d == month_days[0]
    ):
        return True, "quarter_end"
    else:
        pass

    if d == month_days[-1] or d == month_days[0]:
        return True, "month_end"
    else:
        pass

    if d.month in (4, 6, 9, 12):
        anchor = first_trading_day_on_or_after(date(d.year, d.month, 15))
        tax_window = {
            shift_trading_days(anchor, -1),
            anchor,
            shift_trading_days(anchor, 1),
        }
        if d in tax_window:
            return True, "tax_date"
        else:
            pass
    else:
        pass

    return False, None


def expanding_percentile_series(
    series: Series,
    min_obs: int,
) -> list[tuple[str, float | None]]:
    """Strict expanding-window mid-rank percentile `[0, 100]` in O(n log n) via `bisect.insort`.

    Caller must pass an already causally filtered visible series (`available_on(d) <= as_of`).
    Never looks ahead beyond index `i`. Returns `None` while `i + 1 < min_obs`.
    """
    if min_obs < 1:
        raise ValueError("min_obs must be >= 1")
    else:
        pass
    seen: list[float] = []
    out: list[tuple[str, float | None]] = []
    for d, v in series:
        bisect.insort(seen, v)
        n = len(seen)
        if n < min_obs:
            out.append((d, None))
        else:
            below = bisect.bisect_left(seen, v)
            upper = bisect.bisect_right(seen, v)
            ties = upper - below
            pct = 100.0 * (below + 0.5 * ties) / n
            out.append((d, round(pct, 2)))
    return out


def latest_expanding_percentile(
    series: Series,
    min_obs: int,
) -> tuple[float | None, PercentileStatus]:
    """Latest expanding-window mid-rank percentile over all visible observations."""
    if len(series) < min_obs:
        return None, "insufficient_history"
    else:
        pass
    vals = [v for _, v in series]
    x = vals[-1]
    below = sum(1 for v in vals if v < x)
    ties = sum(1 for v in vals if v == x)
    pct = 100.0 * (below + 0.5 * ties) / len(vals)
    return round(pct, 2), "ok"


def classify_nfci_leverage_sign(value: float | None) -> LeverageSignState:
    """Explicit FRED sign contract for NFCILEVERAGE: >0 tight/deleveraging, <0 loose/expansion."""
    if value is None or isinstance(value, bool) or not math.isfinite(value):
        return "unknown"
    elif value > 0.0:
        return "tight_stress"
    elif value < 0.0:
        return "loose_expansion"
    else:
        return "neutral"


def _check_freshness(
    latest_obs: str | None,
    as_of: str | None,
    avail_rule: AvailRule,
) -> tuple[FreshnessStatus, str | None]:
    if as_of is None:
        return ("missing" if latest_obs is None else "ok"), None
    else:
        pass
    exp = expected_obs_date(as_of, avail_rule)
    if latest_obs is None:
        return "missing", exp
    else:
        pass
    if avail_rule in ("t0", "t1"):
        # Allow 1 NYSE trading day grace for bond-market / FRED release hiccups.
        grace_floor = shift_trading_days(date.fromisoformat(exp), -1).isoformat()
        if latest_obs >= grace_floor:
            return "ok", exp
        else:
            return "stale", exp
    else:
        if latest_obs >= exp:
            return "ok", exp
        else:
            return "stale", exp


def _weekly_change(series: Series, weeks: int) -> float | None:
    """Change between latest observation and observation `weeks` weeks earlier (exact ±7d tol)."""
    if len(series) < 2:
        return None
    else:
        pass
    latest_day, latest_val = series[-1]
    target = date.fromisoformat(latest_day) - timedelta(days=weeks * 7)
    lo = (target - timedelta(days=7)).isoformat()
    hi = (target + timedelta(days=7)).isoformat()
    best: tuple[int, float] | None = None
    for d, v in series[:-1]:
        if lo <= d <= hi:
            dist = abs((date.fromisoformat(d) - target).days)
            if best is None or dist < best[0]:
                best = (dist, v)
            else:
                pass
        else:
            pass
    if best is None:
        return None
    else:
        return latest_val - best[1]


def classify_funding_state(
    *,
    sofr_iorb_5d_median_bp: float | None,
    srf_takeup_bn: float | None,
    is_period_end: bool | None,
    rrp_buffer_bn: float | None,
    reserves_tn: float | None,
    reserves_declining: bool | None,
) -> tuple[FundingState, tuple[str, ...]]:
    """Transparent, non-fitted three-valued mechanical classifier for funding plumbing.

    Precedence:
    1. `stressed` if `5d median > 5bp` OR (non-period-end `srf_takeup_bn > 0.5`).
    2. `unknown` if either stressed clause is unknown (missing or stale spread median / SRF).
    3. `tightening` if `0 < 5d median <= 5bp` OR (non-period-end `0 < srf_takeup_bn <= 0.5`)
       OR (`rrp_buffer_bn < 50` AND `reserves_declining`).
    4. `unknown` if buffer/reserves pillar is unknown (never certify `ample` on incomplete inputs).
    5. `ample` (`5d median <= 0bp` AND non-period-end `srf_takeup_bn == 0`, with intact buffer).
    """
    reasons: list[str] = []

    if sofr_iorb_5d_median_bp is None:
        stressed_spread: bool | None = None
    else:
        stressed_spread = sofr_iorb_5d_median_bp > SOFR_IORB_TIGHTENING_MAX_BP

    if srf_takeup_bn is None or is_period_end is None:
        stressed_srf: bool | None = None
    elif is_period_end:
        stressed_srf = False
    else:
        stressed_srf = srf_takeup_bn > SRF_STRESSED_BN

    if stressed_spread is True:
        reasons.append("sofr_iorb_5d_median_gt_5bp")
    else:
        pass
    if stressed_srf is True:
        reasons.append("non_period_end_srf_gt_0.5bn")
    else:
        pass
    if reasons:
        return "stressed", tuple(reasons)
    else:
        pass

    if stressed_spread is None or stressed_srf is None:
        return "unknown", ("missing_or_stale_core_funding_inputs",)
    else:
        pass

    assert sofr_iorb_5d_median_bp is not None
    assert srf_takeup_bn is not None
    assert is_period_end is not None

    tight_spread = 0.0 < sofr_iorb_5d_median_bp <= SOFR_IORB_TIGHTENING_MAX_BP
    tight_srf = False if is_period_end else (0.0 < srf_takeup_bn <= SRF_STRESSED_BN)

    if rrp_buffer_bn is None or reserves_tn is None:
        tight_buffer: bool | None = None
    elif rrp_buffer_bn < RRP_LOW_BUFFER_BN:
        tight_buffer = reserves_declining
    else:
        tight_buffer = False

    if tight_spread:
        reasons.append("sofr_iorb_5d_median_0_to_5bp")
    else:
        pass
    if tight_srf:
        reasons.append("non_period_end_srf_nonzero")
    else:
        pass
    if tight_buffer is True:
        reasons.append("rrp_lt_50bn_and_reserves_declining_13w")
    else:
        pass
    if reasons:
        return "tightening", tuple(reasons)
    else:
        pass

    if tight_buffer is None:
        return "unknown", ("missing_or_stale_buffer_or_reserves_inputs",)
    else:
        pass

    if is_period_end and srf_takeup_bn > 0.0:
        return "ample", ("sofr_iorb_5d_median_le_0bp", "period_end_srf_excluded")
    else:
        return "ample", ("sofr_iorb_5d_median_le_0bp", "srf_zero", "buffers_intact")


def _round_opt(val: float | None, digits: int) -> float | None:
    if val is None or isinstance(val, bool) or not math.isfinite(val):
        return None
    else:
        return round(val, digits)


def _scale_mn_to_tn(series: Series) -> Series:
    return [(d, round(v / MILLIONS_PER_TRILLION, 4)) for d, v in series]


def build_plumbing_panel(
    raw_series: Mapping[str, Series],
    *,
    as_of: str | None,
    history_limit_daily: int = 504,
    history_limit_weekly: int = 260,
) -> PlumbingPanel:
    """Build complete deterministic descriptive plumbing summary + Page 3 panel as of `as_of`."""
    sofr_raw = raw_series.get("SOFR", [])
    ioer_raw = raw_series.get("IOER", [])
    iorb_raw = raw_series.get("IORB", [])
    srf_raw = raw_series.get("RPONTSYD", [])
    rrp_raw = raw_series.get("RRPONTSYD", [])
    wresbal_raw = raw_series.get("WRESBAL", [])
    walcl_raw = raw_series.get("WALCL", [])
    wdtgal_raw = raw_series.get("WDTGAL", [])
    baa10y_raw = raw_series.get("BAA10Y", [])
    anfci_raw = raw_series.get("ANFCI", [])
    lev_raw = raw_series.get("NFCILEVERAGE", [])

    # 1. Causally visible series (strictly `available_on(obs_date) <= as_of`)
    spread_rows = compute_sofr_iorb_spread(sofr_raw, ioer_raw, iorb_raw, as_of=as_of)
    spread_series: Series = [(d, v) for d, v, _ in spread_rows]
    spread_5d_series = compute_rolling_median(spread_series)

    srf_vis = filter_visible(srf_raw, "t1", as_of)
    rrp_vis = filter_visible(rrp_raw, "t1", as_of)
    wresbal_tn_vis = _scale_mn_to_tn(filter_visible(wresbal_raw, "h41_wed_to_fri", as_of))
    walcl_tn_vis = _scale_mn_to_tn(filter_visible(walcl_raw, "h41_wed_to_fri", as_of))
    wdtgal_tn_vis = _scale_mn_to_tn(filter_visible(wdtgal_raw, "h41_wed_to_fri", as_of))
    baa10y_vis = filter_visible(baa10y_raw, "t1", as_of)
    anfci_vis = filter_visible(anfci_raw, "nfci_fri_to_wed", as_of)
    lev_vis = filter_visible(lev_raw, "nfci_fri_to_wed", as_of)

    # 2. Freshness checks per series against causal expected observation date
    spread_obs = spread_rows[-1][0] if spread_rows else None
    spread_fresh, spread_exp = _check_freshness(spread_obs, as_of, "t1")
    srf_obs = srf_vis[-1][0] if srf_vis else None
    srf_fresh, srf_exp = _check_freshness(srf_obs, as_of, "t1")
    rrp_obs = rrp_vis[-1][0] if rrp_vis else None
    rrp_fresh, rrp_exp = _check_freshness(rrp_obs, as_of, "t1")
    res_obs = wresbal_tn_vis[-1][0] if wresbal_tn_vis else None
    res_fresh, res_exp = _check_freshness(res_obs, as_of, "h41_wed_to_fri")
    walcl_obs = walcl_tn_vis[-1][0] if walcl_tn_vis else None
    walcl_fresh, walcl_exp = _check_freshness(walcl_obs, as_of, "h41_wed_to_fri")
    wdtgal_obs = wdtgal_tn_vis[-1][0] if wdtgal_tn_vis else None
    wdtgal_fresh, wdtgal_exp = _check_freshness(wdtgal_obs, as_of, "h41_wed_to_fri")
    baa_obs = baa10y_vis[-1][0] if baa10y_vis else None
    baa_fresh, baa_exp = _check_freshness(baa_obs, as_of, "t1")
    anfci_obs = anfci_vis[-1][0] if anfci_vis else None
    anfci_fresh, anfci_exp = _check_freshness(anfci_obs, as_of, "nfci_fri_to_wed")
    lev_obs = lev_vis[-1][0] if lev_vis else None
    lev_fresh, lev_exp = _check_freshness(lev_obs, as_of, "nfci_fri_to_wed")

    missing_inputs: list[str] = []
    stale_inputs: list[str] = []
    for tag, st in (
        ("SOFR_IORB_BP", spread_fresh),
        ("RPONTSYD", srf_fresh),
        ("RRPONTSYD", rrp_fresh),
        ("WRESBAL", res_fresh),
        ("BAA10Y", baa_fresh),
        ("ANFCI", anfci_fresh),
        ("NFCILEVERAGE", lev_fresh),
    ):
        if st == "missing":
            missing_inputs.append(tag)
        elif st == "stale":
            stale_inputs.append(tag)
        else:
            pass

    # 3. Latest scalar values (fixed deterministic rounding)
    sofr_iorb_bp = _round_opt(spread_rows[-1][1], 1) if spread_rows else None
    admin_source: AdminRateSource | None = spread_rows[-1][2] if spread_rows else None
    latest_5d_valid = (
        bool(spread_5d_series) and spread_obs is not None and spread_5d_series[-1][0] == spread_obs
    )
    sofr_iorb_5d_median_bp = _round_opt(spread_5d_series[-1][1], 1) if latest_5d_valid else None

    srf_takeup_bn = _round_opt(srf_vis[-1][1], 3) if srf_vis else None
    rrp_buffer_bn = _round_opt(rrp_vis[-1][1], 3) if rrp_vis else None
    reserves_tn = _round_opt(wresbal_tn_vis[-1][1], 3) if wresbal_tn_vis else None
    baa10y_pct = _round_opt(baa10y_vis[-1][1], 2) if baa10y_vis else None
    anfci_val = _round_opt(anfci_vis[-1][1], 3) if anfci_vis else None
    lev_val = _round_opt(lev_vis[-1][1], 3) if lev_vis else None

    reserves_4w_change_tn = _round_opt(_weekly_change(wresbal_tn_vis, RESERVES_SHORT_WEEKS), 3)
    reserves_13w_change_tn = _round_opt(_weekly_change(wresbal_tn_vis, RESERVES_DECLINE_WEEKS), 3)
    reserves_declining = None if reserves_13w_change_tn is None else (reserves_13w_change_tn < 0.0)

    period_end_ref = srf_obs or spread_obs or as_of
    if period_end_ref is not None:
        is_period_end, period_end_reason = is_period_end_window(period_end_ref)
    else:
        is_period_end, period_end_reason = None, None

    # 4. Mechanical `funding_state` (stale inputs treated as None so stale never certifies `ample`)
    fresh_median = sofr_iorb_5d_median_bp if spread_fresh == "ok" else None
    fresh_srf = srf_takeup_bn if srf_fresh == "ok" else None
    fresh_rrp = rrp_buffer_bn if rrp_fresh == "ok" else None
    fresh_res = reserves_tn if res_fresh == "ok" else None
    fresh_res_decl = reserves_declining if res_fresh == "ok" else None

    funding_state, state_reasons = classify_funding_state(
        sofr_iorb_5d_median_bp=fresh_median,
        srf_takeup_bn=fresh_srf,
        is_period_end=is_period_end if srf_fresh == "ok" else None,
        rrp_buffer_bn=fresh_rrp,
        reserves_tn=fresh_res,
        reserves_declining=fresh_res_decl,
    )

    obs_dates: dict[str, str | None] = {
        "SOFR_IORB_BP": spread_obs,
        "RPONTSYD": srf_obs,
        "RRPONTSYD": rrp_obs,
        "WRESBAL": res_obs,
        "WALCL": walcl_obs,
        "WDTGAL": wdtgal_obs,
        "BAA10Y": baa_obs,
        "ANFCI": anfci_obs,
        "NFCILEVERAGE": lev_obs,
    }

    summary = PlumbingSummary(
        as_of=as_of,
        funding_state=funding_state,
        sofr_iorb_bp=sofr_iorb_bp,
        sofr_iorb_5d_median_bp=sofr_iorb_5d_median_bp,
        is_period_end_window=is_period_end,
        srf_takeup_bn=srf_takeup_bn,
        rrp_buffer_bn=rrp_buffer_bn,
        reserves_tn=reserves_tn,
        baa10y_pct=baa10y_pct,
        anfci=anfci_val,
        nfci_leverage=lev_val,
        evidence_status=EVIDENCE_STATUS,
        predictive_validity=PREDICTIVE_VALIDITY,
        methodology_version=PLUMBING_VERSION,
        admin_rate_source=admin_source,
        period_end_ref_date=period_end_ref,
        period_end_reason=period_end_reason,
        obs_dates=obs_dates,
        reasons=state_reasons,
        missing_inputs=tuple(missing_inputs),
        stale_inputs=tuple(stale_inputs),
    )

    # 5. Build rich Page 3 series views with strict expanding-window percentiles
    def _make_view(
        *,
        key: str,
        label: str,
        unit: str,
        cadence: PlumbingCadence,
        source_ids: tuple[str, ...],
        avail_rule: AvailRule,
        events_eligible: bool,
        vis: Series,
        fresh: FreshnessStatus,
        exp_obs: str | None,
        digits: int,
        compute_pct: bool,
        caveats: tuple[str, ...],
    ) -> PlumbingSeriesView:
        obs = vis[-1][0] if vis else None
        avail = available_on(obs, avail_rule) if obs is not None else None
        val = _round_opt(vis[-1][1], digits) if vis else None
        step_1w, step_1m = (1, 4) if cadence == "weekly" else (5, 21)
        c1w = _round_opt(market.change(vis, step_1w, "diff"), digits) if vis else None
        c1m = _round_opt(market.change(vis, step_1m, "diff"), digits) if vis else None
        if not compute_pct:
            pct, pct_status = None, "not_applicable"
        else:
            min_obs = MIN_EXPANDING_OBS_WEEKLY if cadence == "weekly" else MIN_EXPANDING_OBS_DAILY
            pct, pct_status = latest_expanding_percentile(vis, min_obs)
        limit = history_limit_weekly if cadence == "weekly" else history_limit_daily
        hist = tuple((d, round(v, digits)) for d, v in vis[-limit:])
        return PlumbingSeriesView(
            key=key,
            label=label,
            unit=unit,
            cadence=cadence,
            source_ids=source_ids,
            avail_rule=avail_rule,
            events_eligible=events_eligible,
            obs_date=obs,
            available_date=avail,
            value=val,
            change_1w=c1w,
            change_1m=c1m,
            expanding_percentile=pct,
            n_obs=len(vis),
            history_start_observed=vis[0][0] if vis else None,
            percentile_status=pct_status,
            freshness_status=fresh,
            expected_obs=exp_obs,
            caveats=caveats,
            history=hist,
        )

    srf_takeup_days_252: int | None = (
        sum(1 for _, v in srf_vis[-SRF_ACTIVITY_WINDOW:] if v > 0.0) if srf_vis else None
    )

    series_views: tuple[PlumbingSeriesView, ...] = (
        _make_view(
            key="SOFR_IORB_BP",
            label="SOFR − IORB 隔夜融资利差",
            unit="bp",
            cadence="daily",
            source_ids=("SOFR", "IORB", "IOER"),
            avail_rule="t1",
            events_eligible=False,
            vis=spread_series,
            fresh=spread_fresh,
            exp_obs=spread_exp,
            digits=1,
            compute_pct=True,
            caveats=(
                "2021-07-28 及以前使用 IOER、2021-07-29 起使用 IORB 零缺口拼接；"
                "同观测日对齐，T+1 因果可用。",
                "2018–2019 年 IOER 技术性微调期与 2021-07 后常备回购机制存在制度差异，"
                "跨期比较仅供参考。",
            ),
        ),
        _make_view(
            key="RPONTSYD",
            label="SRF 隔夜回购动用（RPONTSYD）",
            unit="bn_usd",
            cadence="daily",
            source_ids=("RPONTSYD",),
            avail_rule="t1",
            events_eligible=False,
            vis=srf_vis,
            fresh=srf_fresh,
            exp_obs=srf_exp,
            digits=3,
            compute_pct=False,
            caveats=(
                "仅反映美债抵押品隔夜回购动用（2021-07 前为临时公开市场操作）；"
                "常态多为 0，不计分位。",
                "月末/季末/年末及美税日窗口内 SRF 动用按规则排除，防结算日单日毛刺误报。",
            ),
        ),
        _make_view(
            key="RRPONTSYD",
            label="隔夜逆回购缓冲（ON RRP）",
            unit="bn_usd",
            cadence="daily",
            source_ids=("RRPONTSYD",),
            avail_rule="t1",
            events_eligible=False,
            vis=rrp_vis,
            fresh=rrp_fresh,
            exp_obs=rrp_exp,
            digits=3,
            compute_pct=True,
            caveats=("日频 T+1 可用；低于 $50B 且准备金 13 周下行时触发边际收紧标记。",),
        ),
        _make_view(
            key="WRESBAL",
            label="银行准备金余额（WRESBAL）",
            unit="tn_usd",
            cadence="weekly",
            source_ids=("WRESBAL",),
            avail_rule="h41_wed_to_fri",
            events_eligible=False,
            vis=wresbal_tn_vis,
            fresh=res_fresh,
            exp_obs=res_exp,
            digits=3,
            compute_pct=True,
            caveats=(
                "FRED 原始单位 Millions USD（展示换算为 Trillions USD）；"
                "H.4.1 周均口径、周四 16:30 ET 发布 → 周五可用。",
            ),
        ),
        _make_view(
            key="WALCL",
            label="美联储总资产（WALCL）",
            unit="tn_usd",
            cadence="weekly",
            source_ids=("WALCL",),
            avail_rule="h41_wed_to_fri",
            events_eligible=False,
            vis=walcl_tn_vis,
            fresh=walcl_fresh,
            exp_obs=walcl_exp,
            digits=3,
            compute_pct=True,
            caveats=(
                "H.4.1 周三水平、周五可用；仅作资产负债表分项拆解展示，绝不拼装净流动性指数。",
            ),
        ),
        _make_view(
            key="WDTGAL",
            label="财政部一般账户 TGA（WDTGAL）",
            unit="tn_usd",
            cadence="weekly",
            source_ids=("WDTGAL",),
            avail_rule="h41_wed_to_fri",
            events_eligible=False,
            vis=wdtgal_tn_vis,
            fresh=wdtgal_fresh,
            exp_obs=wdtgal_exp,
            digits=3,
            compute_pct=True,
            caveats=("H.4.1 周三水平（严禁用周均 WTREGEN）、周五可用；仅作拆解展示。",),
        ),
        _make_view(
            key="BAA10Y",
            label="穆迪 Baa 投资级信用利差（BAA10Y）",
            unit="%",
            cadence="daily",
            source_ids=("BAA10Y",),
            avail_rule="t1",
            events_eligible=True,
            vis=baa10y_vis,
            fresh=baa_fresh,
            exp_obs=baa_exp,
            digits=2,
            compute_pct=True,
            caveats=("1986 年起无截断长历史，日频 T+1 因果可用；纳入 /events 合格白名单。",),
        ),
        _make_view(
            key="ANFCI",
            label="调整后金融条件指数（ANFCI）",
            unit="z_score",
            cadence="weekly",
            source_ids=("ANFCI",),
            avail_rule="nfci_fri_to_wed",
            events_eligible=False,
            vis=anfci_vis,
            fresh=anfci_fresh,
            exp_obs=anfci_exp,
            digits=3,
            compute_pct=True,
            caveats=(
                "周五截止、次周三发布（+5d）；每周重估全历史，纯描述，严禁用于无 vintage 回测。",
            ),
        ),
        _make_view(
            key="NFCILEVERAGE",
            label="金融杠杆子指数（NFCILEVERAGE）",
            unit="z_score",
            cadence="weekly",
            source_ids=("NFCILEVERAGE",),
            avail_rule="nfci_fri_to_wed",
            events_eligible=False,
            vis=lev_vis,
            fresh=lev_fresh,
            exp_obs=lev_exp,
            digits=3,
            compute_pct=True,
            caveats=(
                NFCILEVERAGE_POSITIVE_MEANING,
                NFCILEVERAGE_NEGATIVE_MEANING,
                NFCILEVERAGE_METHODOLOGY_CAVEAT,
            ),
        ),
    )

    bs_dates = [d for d in (walcl_obs, wdtgal_obs, res_obs) if d is not None]
    balance_sheet_components = (
        BalanceSheetComponent(
            key="WALCL",
            label="美联储总资产（WALCL，周三水平）",
            basis="wednesday_level",
            unit="tn_usd",
            obs_date=walcl_obs,
            value=_round_opt(walcl_tn_vis[-1][1], 3) if walcl_tn_vis else None,
            history=tuple((d, round(v, 3)) for d, v in walcl_tn_vis[-history_limit_weekly:]),
        ),
        BalanceSheetComponent(
            key="WDTGAL",
            label="财政部账户 TGA（WDTGAL，周三水平）",
            basis="wednesday_level",
            unit="tn_usd",
            obs_date=wdtgal_obs,
            value=_round_opt(wdtgal_tn_vis[-1][1], 3) if wdtgal_tn_vis else None,
            history=tuple((d, round(v, 3)) for d, v in wdtgal_tn_vis[-history_limit_weekly:]),
        ),
        BalanceSheetComponent(
            key="WRESBAL",
            label="银行准备金（WRESBAL，H.4.1 周均）",
            basis="week_average",
            unit="tn_usd",
            obs_date=res_obs,
            value=reserves_tn,
            history=tuple((d, round(v, 3)) for d, v in wresbal_tn_vis[-history_limit_weekly:]),
        ),
    )

    leverage_legend = LeverageLegend(
        series="NFCILEVERAGE",
        sign_state=classify_nfci_leverage_sign(lev_val),
        positive_meaning=NFCILEVERAGE_POSITIVE_MEANING,
        negative_meaning=NFCILEVERAGE_NEGATIVE_MEANING,
        zero_meaning=NFCILEVERAGE_ZERO_MEANING,
        methodology_caveat=NFCILEVERAGE_METHODOLOGY_CAVEAT,
    )

    caveats = (
        "纯描述性宏观资金管道与信用/杠杆水位（evidence_status=descriptive_only,"
        " predictive_validity=NO-GO），非卖出/逃顶或择时信号。",
        "资产负债表拆解图分别展示 WALCL（周三水平）、WDTGAL（周三水平）与 WRESBAL"
        "（H.4.1 周均），严禁做加减拼装散户净流动性指标。",
        "全部序列按因果发布滞后（T+0 / T+1 / H.4.1 周五 / NFCI 次周三）点时对齐，"
        "分位严格采用扩展窗口（expanding-window），无全样本前瞻。",
        NFCILEVERAGE_METHODOLOGY_CAVEAT,
    )

    return PlumbingPanel(
        as_of=as_of,
        methodology_version=PLUMBING_VERSION,
        evidence_status=EVIDENCE_STATUS,
        predictive_validity=PREDICTIVE_VALIDITY,
        summary=summary,
        reserves_4w_change_tn=reserves_4w_change_tn,
        reserves_13w_change_tn=reserves_13w_change_tn,
        srf_takeup_days_252=srf_takeup_days_252,
        sofr_iorb_5d_median_history=tuple(
            (d, round(v, 1)) for d, v in spread_5d_series[-history_limit_daily:]
        ),
        series=series_views,
        balance_sheet_obs_date=max(bs_dates) if bs_dates else None,
        balance_sheet_note=(
            "分项展示美联储总资产（WALCL 周三水平）、TGA（WDTGAL 周三水平）与"
            "银行准备金（WRESBAL H.4.1 周均），不做加减合成净流动性。"
        ),
        balance_sheet_components=balance_sheet_components,
        leverage_legend=leverage_legend,
        caveats=caveats,
    )
