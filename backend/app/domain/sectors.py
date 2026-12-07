"""Sector ETF strength against SPY, relative volume, and descriptive Stretch & Volatility Scorecard.

Strictly pure Python with zero I/O, zero pandas/numpy, and zero look-ahead.
Every metric in the Sector Stretch & Volatility Scorecard is strictly descriptive
(`evidence_status == "descriptive_only"`): zero fitted weights, zero composite crash scores,
and zero predictive red-light alarms.

Statistical definitions (matching the 17-year pre-registered empirical study):
- `ext50_pct`: `(close / ma50 - 1) * 100` where `ma50` is the trailing 50-bar simple average.
- `ext200_pct`: `(close / ma200 - 1) * 100` where `ma200` is the trailing 200-bar simple average.
- `sigma_200d`: `(close - ma200) / std200`, where `std200` is population stdev (`ddof=0`) over
  the trailing 200 closes; returns `None` when `std200 == 0`.
- `rv20_pct`: 20-trading-day annualized realized volatility (`%`), computed as sample stdev
  (`ddof=1`) of 20 consecutive daily log returns `ln(c[t] / c[t-1])` multiplied by
  `sqrt(252) * 100`. Computed independently once 21 valid positive closes exist.
- `rv20_rv60_ratio`: raw ratio `rv20 / rv60` (NOT percentage), requiring 61 consecutive valid
  positive closes and `rv60 > 0`.
- `rel63_pct`: 63-trading-day excess return vs SPY in percentage points, aligned strictly on
  common trading dates via `(close / close[-63] - spy / spy[-63]) * 100` (matching
  `domain.market.rolling_excess`).
- Expanding percentiles: mid-rank `100 * (below + 0.5 * ties) / n` strictly over valid
  observations `<= as_of` (and `>= full_membership_since` for custom baskets) requiring at least
  `STRETCH_MIN_PCT_OBS` (252) valid observations; otherwise `None` (never zero-filled).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.domain.market import Series, change, rolling_excess

# Trading-day windows for 1 day, 1 week, 1 month, 3 months and 6 months.
PERIODS = {"1d": 1, "1w": 5, "1m": 21, "3m": 63, "6m": 126}

STRETCH_VERSION = "stretch-v1"
EVIDENCE_STATUS: Literal["descriptive_only"] = "descriptive_only"
STRETCH_MA50_WINDOW = 50
STRETCH_MA200_WINDOW = 200
STRETCH_RV20_WINDOW = 20
STRETCH_RV60_WINDOW = 60
STRETCH_REL63_WINDOW = 63
STRETCH_MIN_PCT_OBS = 252
STRETCH_RECOMPUTE_STRIDE = 200
ANNUALIZATION_FACTOR = math.sqrt(252.0)

STD200_METHOD = "population_ddof_0"
RV_METHOD = "log_return_sample_ddof_1_annualized_252"
CUSTOM_BASKET_CAVEAT = "2026 篮子 · 仅描述现状（含选股幸存者偏差，不作历史预测）"

NullReason = Literal[
    "insufficient_obs",
    "stale",
    "invalid_price",
    "incomplete_basket_membership",
]


@dataclass(frozen=True)
class StretchScorecard:
    """Purely descriptive stretch & volatility readings with point-in-time historical ranks."""

    as_of: str | None
    stale: bool
    obs_days: int
    history_start: str | None
    rank_basis_start: str | None
    ext50_pct: float | None
    ext50_pct_rank: float | None
    ext50_obs: int
    ext200_pct: float | None
    ext200_pct_rank: float | None
    ext200_obs: int
    sigma_200d: float | None
    sigma_200d_pct_rank: float | None
    sigma_200d_obs: int
    rv20_pct: float | None
    rv20_pct_rank: float | None
    rv20_obs: int
    rv20_rv60_ratio: float | None
    rel63_pct: float | None
    rel63_as_of: str | None
    rank_null_reason: NullReason | None
    is_custom_basket: bool
    basket_caveat: str | None
    evidence_status: Literal["descriptive_only"] = EVIDENCE_STATUS


def relative(series: Series, benchmark: Series, observations: int) -> float | None:
    """Return over the window minus the benchmark's, in percentage points."""
    a, b = change(series, observations, "pct"), change(benchmark, observations, "pct")
    return None if a is None or b is None else a - b


def relative_volume(volumes: list[float | None], days: int = 1, base: int = 20) -> float | None:
    """Mean volume of the last `days` sessions over the mean of the `base` sessions before them;
    `days=1` is today against the prior 20 days, `days=5` the 5-day mean against the 20-day mean."""
    if days == 1:
        recent, prior = volumes[-1:], volumes[-1 - base : -1]
    else:
        recent, prior = volumes[-days:], volumes[-base:]
    if len(prior) < base or len(recent) < days or any(v is None for v in recent + prior):
        return None
    else:
        pass
    base_mean = sum(prior) / base  # type: ignore[arg-type]
    return (sum(recent) / days) / base_mean if base_mean else None  # type: ignore[arg-type]


def net_sum(flows: Series, sessions: list[str]) -> float | None:
    """Sum over the given sessions, or missing when any of them was not saved (gaps are never
    filled in)."""
    by_date = dict(flows)
    if not sessions or any(d not in by_date for d in sessions):
        return None
    else:
        pass
    return sum(by_date[d] for d in sessions)


def _is_valid_price(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0.0
    )


def _prepare_series(
    series: Series,
    as_of: str | None,
) -> list[tuple[date, str, float | None]]:
    """Sort chronologically, deduplicate by date, truncate `<= as_of`, preserving invalid markers.

    Invalid prices (`<= 0`, `NaN`, `inf`, `bool`) stay as `None` slots rather than being dropped
    so rolling windows never stitch across corrupted bars.
    """
    cutoff = date.fromisoformat(as_of[:10]) if as_of is not None else None
    by_day: dict[date, tuple[str, float | None]] = {}
    for raw_d, raw_v in series:
        day_str = raw_d[:10]
        day_obj = date.fromisoformat(day_str)
        if cutoff is not None and day_obj > cutoff:
            continue
        else:
            pass
        val: float | None = float(raw_v) if _is_valid_price(raw_v) else None
        by_day[day_obj] = (day_str, val)
    return [(d, by_day[d][0], by_day[d][1]) for d in sorted(by_day)]


def _exact_shifted_mean_and_pstdev(
    shifted_values: list[float],
    anchor: float,
) -> tuple[float, float, float, float]:
    """Two-pass exact mean & population stdev over shifted values `x - anchor`."""
    n = len(shifted_values)
    sum_y = sum(shifted_values)
    sum_y2 = sum(v * v for v in shifted_values)
    mean_y = sum_y / n
    var_y = sum((v - mean_y) ** 2 for v in shifted_values) / n
    return anchor + mean_y, math.sqrt(max(0.0, var_y)), sum_y, sum_y2


def _exact_sample_stdev(values: list[float]) -> tuple[float, float, float]:
    """Two-pass exact sample stdev (`ddof=1`), returning `(sd, sum_v, sum_v2)`."""
    n = len(values)
    sum_v = sum(values)
    sum_v2 = sum(v * v for v in values)
    mean_v = sum_v / n
    var_v = sum((x - mean_v) ** 2 for x in values) / (n - 1)
    return math.sqrt(max(0.0, var_v)), sum_v, sum_v2


def _mid_rank_percentile(
    history: list[tuple[date, float]],
    latest_day: date,
    latest_value: float | None,
    *,
    rank_enabled: bool,
    rank_start: date | None,
    min_obs: int,
) -> tuple[float | None, int]:
    """Point-in-time mid-rank percentile `[0, 100]` over eligible observations `<= latest_day`."""
    if not rank_enabled:
        return None, 0
    else:
        pass
    if rank_start is not None:
        eligible = [round(v, 10) for d, v in history if d >= rank_start]
    else:
        eligible = [round(v, 10) for _, v in history]
    obs = len(eligible)
    if latest_value is None or obs < min_obs:
        return None, obs
    else:
        pass
    if rank_start is not None and latest_day < rank_start:
        return None, obs
    else:
        pass
    target = round(latest_value, 10)
    below = sum(1 for v in eligible if v < target)
    ties = sum(1 for v in eligible if v == target)
    rank = 100.0 * (below + 0.5 * ties) / obs
    return round(rank, 2), obs


def _round_opt(value: float | None, digits: int) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    else:
        return round(value, digits)


def stretch_scorecard(
    closes: Series,
    spy_closes: Series,
    *,
    as_of: str | None = None,
    is_custom_basket: bool = False,
    full_membership_since: str | None = None,
    min_pct_obs: int = STRETCH_MIN_PCT_OBS,
) -> StretchScorecard:
    """Compute purely descriptive stretch & volatility readings and point-in-time historical ranks.

    Strictly O(n) amortized with fixed-anchor shifted sliding sums, periodic two-pass exact
    recomputations (every 200 bars), and exact two-pass evaluation on the final `as_of` bar.
    """
    if min_pct_obs < 1:
        raise ValueError("min_pct_obs must be >= 1")
    else:
        pass

    caveat = CUSTOM_BASKET_CAVEAT if is_custom_basket else None
    rows = _prepare_series(closes, as_of)
    spy_rows = _prepare_series(spy_closes, as_of)
    spy_last_day: date | None = spy_rows[-1][0] if spy_rows else None

    if not rows:
        stale = spy_last_day is not None
        null_reason: NullReason = (
            "incomplete_basket_membership" if is_custom_basket else "insufficient_obs"
        )
        return StretchScorecard(
            as_of=None,
            stale=stale,
            obs_days=0,
            history_start=None,
            rank_basis_start=None,
            ext50_pct=None,
            ext50_pct_rank=None,
            ext50_obs=0,
            ext200_pct=None,
            ext200_pct_rank=None,
            ext200_obs=0,
            sigma_200d=None,
            sigma_200d_pct_rank=None,
            sigma_200d_obs=0,
            rv20_pct=None,
            rv20_pct_rank=None,
            rv20_obs=0,
            rv20_rv60_ratio=None,
            rel63_pct=None,
            rel63_as_of=None,
            rank_null_reason=null_reason,
            is_custom_basket=is_custom_basket,
            basket_caveat=caveat,
            evidence_status=EVIDENCE_STATUS,
        )
    else:
        pass

    n = len(rows)
    dates_obj = [r[0] for r in rows]
    dates_str = [r[1] for r in rows]
    vals = [r[2] for r in rows]

    valid_indices = [i for i, v in enumerate(vals) if v is not None]
    obs_days = len(valid_indices)
    history_start = dates_str[valid_indices[0]] if valid_indices else None
    resolved_as_of = dates_str[-1]
    latest_day = dates_obj[-1]
    stale = spy_last_day is not None and latest_day < spy_last_day

    if is_custom_basket:
        if full_membership_since is not None:
            rank_start_obj: date | None = date.fromisoformat(full_membership_since[:10])
            rank_basis_start: str | None = full_membership_since[:10]
            rank_enabled = True
        else:
            rank_start_obj = None
            rank_basis_start = None
            rank_enabled = False
    else:
        rank_start_obj = date.fromisoformat(history_start) if history_start is not None else None
        rank_basis_start = history_start
        rank_enabled = history_start is not None

    # Fixed shift anchor for numerically stable sliding sums.
    anchor = vals[valid_indices[0]] if valid_indices else 0.0
    assert anchor is not None
    shifted: list[float | None] = [None if v is None else (v - anchor) for v in vals]

    # Daily log returns: valid only when both adjacent closes are positive & finite.
    log_rets: list[float | None] = [None] * n
    for i in range(1, n):
        cur, prev = vals[i], vals[i - 1]
        if cur is not None and prev is not None:
            log_rets[i] = math.log(cur / prev)
        else:
            pass

    ext50_hist: list[tuple[date, float]] = []
    ext200_hist: list[tuple[date, float]] = []
    sigma200_hist: list[tuple[date, float]] = []
    rv20_hist: list[tuple[date, float]] = []

    latest_ext50: float | None = None
    latest_ext200: float | None = None
    latest_sigma200: float | None = None
    latest_rv20: float | None = None
    latest_rv60: float | None = None
    latest_window_invalid = False

    # Sliding state for MA50
    s50 = 0.0
    bad50 = 0
    # Sliding state for MA200 / STD200 (shifted)
    s200 = 0.0
    sq200 = 0.0
    bad200 = 0
    # Sliding state for RV20 and RV60 (log returns)
    sr20 = 0.0
    sr20_sq = 0.0
    bad_r20 = 0
    sr60 = 0.0
    sr60_sq = 0.0
    bad_r60 = 0

    for i in range(n):
        d_obj = dates_obj[i]
        c = vals[i]
        y = shifted[i]
        is_last = i == n - 1

        # --- MA50 sliding update ---
        if y is None:
            bad50 += 1
        else:
            s50 += y
        if i >= STRETCH_MA50_WINDOW:
            old_y50 = shifted[i - STRETCH_MA50_WINDOW]
            if old_y50 is None:
                bad50 -= 1
            else:
                s50 -= old_y50
        else:
            pass

        if i >= STRETCH_MA50_WINDOW - 1:
            if bad50 == 0 and c is not None:
                if is_last or i % STRETCH_RECOMPUTE_STRIDE == 0:
                    s50 = sum(shifted[k] for k in range(i - STRETCH_MA50_WINDOW + 1, i + 1))  # type: ignore[misc]
                else:
                    pass
                ma50 = anchor + s50 / STRETCH_MA50_WINDOW
                if ma50 > 0.0:
                    e50 = (c / ma50 - 1.0) * 100.0
                    ext50_hist.append((d_obj, e50))
                    if is_last:
                        latest_ext50 = e50
                    else:
                        pass
                else:
                    pass
            elif is_last:
                latest_window_invalid = True
            else:
                pass
        else:
            pass

        # --- MA200 & STD200 (population ddof=0) sliding update ---
        if y is None:
            bad200 += 1
        else:
            s200 += y
            sq200 += y * y
        if i >= STRETCH_MA200_WINDOW:
            old_y200 = shifted[i - STRETCH_MA200_WINDOW]
            if old_y200 is None:
                bad200 -= 1
            else:
                s200 -= old_y200
                sq200 -= old_y200 * old_y200
        else:
            pass

        if i >= STRETCH_MA200_WINDOW - 1:
            if bad200 == 0 and c is not None:
                if is_last or i % STRETCH_RECOMPUTE_STRIDE == 0:
                    seg_y200 = [shifted[k] for k in range(i - STRETCH_MA200_WINDOW + 1, i + 1)]
                    ma200, sd200, s200, sq200 = _exact_shifted_mean_and_pstdev(
                        seg_y200,  # type: ignore[arg-type]
                        anchor,
                    )
                else:
                    mean_y = s200 / STRETCH_MA200_WINDOW
                    ma200 = anchor + mean_y
                    var_y = max(0.0, sq200 / STRETCH_MA200_WINDOW - mean_y * mean_y)
                    sd200 = math.sqrt(var_y)
                if ma200 > 0.0:
                    e200 = (c / ma200 - 1.0) * 100.0
                    ext200_hist.append((d_obj, e200))
                    if is_last:
                        latest_ext200 = e200
                    else:
                        pass
                else:
                    pass
                if sd200 > 0.0:
                    sig = (c - ma200) / sd200
                    sigma200_hist.append((d_obj, sig))
                    if is_last:
                        latest_sigma200 = sig
                    else:
                        pass
                else:
                    pass
            elif is_last:
                latest_window_invalid = True
            else:
                pass
        else:
            pass

        # --- RV20 (20 daily log returns -> needs i >= 20, i.e. 21 closes) ---
        r_i = log_rets[i]
        if i >= 1:
            if r_i is None:
                bad_r20 += 1
                bad_r60 += 1
            else:
                sr20 += r_i
                sr20_sq += r_i * r_i
                sr60 += r_i
                sr60_sq += r_i * r_i
        else:
            pass

        if i > STRETCH_RV20_WINDOW:
            old_r20 = log_rets[i - STRETCH_RV20_WINDOW]
            if old_r20 is None:
                bad_r20 -= 1
            else:
                sr20 -= old_r20
                sr20_sq -= old_r20 * old_r20
        else:
            pass

        if i >= STRETCH_RV20_WINDOW:
            if bad_r20 == 0:
                if is_last or i % STRETCH_RECOMPUTE_STRIDE == 0:
                    seg_r20 = [log_rets[k] for k in range(i - STRETCH_RV20_WINDOW + 1, i + 1)]
                    sd20, sr20, sr20_sq = _exact_sample_stdev(seg_r20)  # type: ignore[arg-type]
                else:
                    var20 = max(
                        0.0,
                        (sr20_sq - sr20 * sr20 / STRETCH_RV20_WINDOW) / (STRETCH_RV20_WINDOW - 1),
                    )
                    sd20 = math.sqrt(var20)
                rv20_val = sd20 * ANNUALIZATION_FACTOR * 100.0
                rv20_hist.append((d_obj, rv20_val))
                if is_last:
                    latest_rv20 = rv20_val
                else:
                    pass
            elif is_last:
                latest_window_invalid = True
            else:
                pass
        else:
            pass

        # --- RV60 (60 daily log returns -> needs i >= 60, i.e. 61 closes) ---
        if i > STRETCH_RV60_WINDOW:
            old_r60 = log_rets[i - STRETCH_RV60_WINDOW]
            if old_r60 is None:
                bad_r60 -= 1
            else:
                sr60 -= old_r60
                sr60_sq -= old_r60 * old_r60
        else:
            pass

        if is_last and i >= STRETCH_RV60_WINDOW:
            if bad_r60 == 0:
                seg_r60 = [log_rets[k] for k in range(i - STRETCH_RV60_WINDOW + 1, i + 1)]
                sd60, _, _ = _exact_sample_stdev(seg_r60)  # type: ignore[arg-type]
                latest_rv60 = sd60 * ANNUALIZATION_FACTOR * 100.0
            else:
                latest_window_invalid = True
        else:
            pass

    if latest_rv20 is not None and latest_rv60 is not None and latest_rv60 > 0.0:
        rv_ratio: float | None = latest_rv20 / latest_rv60
    else:
        rv_ratio = None

    # Date-aligned 63-trading-day excess return vs SPY (identical formula to rolling_excess).
    if vals[-1] is None:
        rel63_as_of: str | None = None
        rel63_pct: float | None = None
        latest_window_invalid = True
    else:
        valid_asset: Series = [(d_s, v) for _, d_s, v in rows if v is not None]
        valid_spy: Series = [(d_s, v) for _, d_s, v in spy_rows if v is not None]
        excess_series = rolling_excess(valid_asset, valid_spy, STRETCH_REL63_WINDOW)
        if excess_series:
            rel63_as_of = excess_series[-1][0]
            rel63_pct = excess_series[-1][1]
        else:
            rel63_as_of = None
            rel63_pct = None

    ext50_rank, ext50_obs = _mid_rank_percentile(
        ext50_hist,
        latest_day,
        latest_ext50,
        rank_enabled=rank_enabled,
        rank_start=rank_start_obj,
        min_obs=min_pct_obs,
    )
    ext200_rank, ext200_obs = _mid_rank_percentile(
        ext200_hist,
        latest_day,
        latest_ext200,
        rank_enabled=rank_enabled,
        rank_start=rank_start_obj,
        min_obs=min_pct_obs,
    )
    sigma200_rank, sigma200_obs = _mid_rank_percentile(
        sigma200_hist,
        latest_day,
        latest_sigma200,
        rank_enabled=rank_enabled,
        rank_start=rank_start_obj,
        min_obs=min_pct_obs,
    )
    rv20_rank, rv20_obs = _mid_rank_percentile(
        rv20_hist,
        latest_day,
        latest_rv20,
        rank_enabled=rank_enabled,
        rank_start=rank_start_obj,
        min_obs=min_pct_obs,
    )

    all_ranks_present = (
        ext50_rank is not None
        and ext200_rank is not None
        and sigma200_rank is not None
        and rv20_rank is not None
    )
    if all_ranks_present:
        rank_null_reason: NullReason | None = None
    elif vals[-1] is None or latest_window_invalid:
        rank_null_reason = "invalid_price"
    elif is_custom_basket and not rank_enabled:
        rank_null_reason = "incomplete_basket_membership"
    else:
        rank_null_reason = "insufficient_obs"

    return StretchScorecard(
        as_of=resolved_as_of,
        stale=stale,
        obs_days=obs_days,
        history_start=history_start,
        rank_basis_start=rank_basis_start,
        ext50_pct=_round_opt(latest_ext50, 2),
        ext50_pct_rank=ext50_rank,
        ext50_obs=ext50_obs,
        ext200_pct=_round_opt(latest_ext200, 2),
        ext200_pct_rank=ext200_rank,
        ext200_obs=ext200_obs,
        sigma_200d=_round_opt(latest_sigma200, 2),
        sigma_200d_pct_rank=sigma200_rank,
        sigma_200d_obs=sigma200_obs,
        rv20_pct=_round_opt(latest_rv20, 2),
        rv20_pct_rank=rv20_rank,
        rv20_obs=rv20_obs,
        rv20_rv60_ratio=_round_opt(rv_ratio, 3),
        rel63_pct=_round_opt(rel63_pct, 2),
        rel63_as_of=rel63_as_of,
        rank_null_reason=rank_null_reason,
        is_custom_basket=is_custom_basket,
        basket_caveat=caveat,
        evidence_status=EVIDENCE_STATUS,
    )
