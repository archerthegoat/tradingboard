"""Sector ETF strength against SPY, relative volume, and descriptive Stretch & Volatility Scorecard.

Strictly pure domain math (NumPy vectorized) with zero I/O, zero global RNG, and zero look-ahead.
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
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
from typing import Literal

import numpy as np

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


def _coerce_float_or_nan(value: object) -> float:
    if type(value) is float:
        return value
    elif type(value) is int:
        return float(value)
    else:
        return math.nan


def _prepare_series_arrays(
    series: Series,
    as_of: str | None,
) -> tuple[list[str], np.ndarray]:
    """Sort, deduplicate by ISO date, truncate `<= as_of`, returning `(dates, float64)`."""
    if not series:
        return [], np.empty(0, dtype=np.float64)
    else:
        pass
    cutoff_str: str | None = (
        date.fromisoformat(as_of[:10]).isoformat() if as_of is not None else None
    )

    # Fast single-pass path when input is already strictly ascending YYYY-MM-DD (SQLite ORDER BY).
    dates_out: list[str] = []
    vals_out: list[float] = []
    prev_day = ""
    strictly_sorted = True
    for raw_d, raw_v in series:
        day_str = raw_d if len(raw_d) == 10 else raw_d[:10]
        if cutoff_str is not None and day_str > cutoff_str:
            continue
        else:
            pass
        if day_str > prev_day:
            dates_out.append(day_str)
            vals_out.append(_coerce_float_or_nan(raw_v))
            prev_day = day_str
        else:
            strictly_sorted = False
            break

    if strictly_sorted:
        arr = np.array(vals_out, dtype=np.float64)
        arr[~(np.isfinite(arr) & (arr > 0.0))] = math.nan
        return dates_out, arr
    else:
        pass

    by_day: dict[str, float] = {}
    for raw_d, raw_v in series:
        day_str = raw_d if len(raw_d) == 10 else raw_d[:10]
        if cutoff_str is not None and day_str > cutoff_str:
            continue
        else:
            pass
        by_day[day_str] = _coerce_float_or_nan(raw_v)
    sorted_days = sorted(by_day)
    arr = np.fromiter((by_day[d] for d in sorted_days), dtype=np.float64, count=len(sorted_days))
    arr[~(np.isfinite(arr) & (arr > 0.0))] = math.nan
    return sorted_days, arr


def _latest_spy_day_and_rel63(
    dates_str: list[str],
    c: np.ndarray,
    valid: np.ndarray,
    spy_closes: Series,
    as_of: str | None,
) -> tuple[str | None, str | None, float | None]:
    """Compute `(spy_last_day, rel63_as_of, rel63_pct)` touching only the tail when sorted."""
    if not spy_closes:
        return None, None, None
    else:
        pass
    cutoff_str: str | None = (
        date.fromisoformat(as_of[:10]).isoformat() if as_of is not None else None
    )

    # Check if spy_closes tail is strictly sorted so we avoid scanning 6,000+ historical SPY bars.
    tail_span = STRETCH_REL63_WINDOW + 128
    spy_n = len(spy_closes)
    if cutoff_str is None:
        tail_end = spy_n
    else:
        # Walk back past cutoff (or fall back if unsorted).
        tail_end = spy_n
        while tail_end > 0:
            raw_d = spy_closes[tail_end - 1][0]
            day_s = raw_d if len(raw_d) == 10 else raw_d[:10]
            if day_s <= cutoff_str:
                break
            else:
                tail_end -= 1
    tail_start = max(0, tail_end - tail_span)

    # Verify full-prefix & tail strict monotonicity so unsorted SPY falls back cleanly.
    spy_fast_ok = tail_end > 0
    if spy_fast_ok:
        prev_prefix = ""
        for idx in range(tail_start):
            raw_d = spy_closes[idx][0]
            day_s = raw_d if len(raw_d) == 10 else raw_d[:10]
            if day_s <= prev_prefix or (cutoff_str is not None and day_s > cutoff_str):
                spy_fast_ok = False
                break
            else:
                prev_prefix = day_s
        if spy_fast_ok and tail_end < spy_n and cutoff_str is not None:
            for idx in range(tail_end, spy_n):
                raw_d = spy_closes[idx][0]
                day_s = raw_d if len(raw_d) == 10 else raw_d[:10]
                if day_s <= cutoff_str:
                    spy_fast_ok = False
                    break
                else:
                    pass
        else:
            pass
    else:
        pass

    spy_tail_map: dict[str, float] = {}
    spy_last_str: str | None = None
    if spy_fast_ok:
        prev_s = (spy_closes[tail_start - 1][0][:10]) if tail_start > 0 else ""
        for idx in range(tail_start, tail_end):
            raw_d, raw_v = spy_closes[idx]
            day_s = raw_d if len(raw_d) == 10 else raw_d[:10]
            if day_s <= prev_s or (cutoff_str is not None and day_s > cutoff_str):
                spy_fast_ok = False
                break
            else:
                prev_s = day_s
                fv = _coerce_float_or_nan(raw_v)
                if math.isfinite(fv) and fv > 0.0:
                    spy_tail_map[day_s] = fv
                else:
                    pass
        if spy_fast_ok:
            spy_last_str = prev_s
        else:
            pass
    else:
        pass

    if spy_fast_ok and spy_last_str is not None:
        if not bool(valid[-1]):
            return spy_last_str, None, None
        else:
            pass
        # Collect last (STRETCH_REL63_WINDOW + 1) aligned valid pairs walking backward from tail!
        need = STRETCH_REL63_WINDOW + 1
        aligned_tail: list[tuple[str, float, float]] = []
        for idx in range(len(dates_str) - 1, -1, -1):
            if not bool(valid[idx]):
                continue
            else:
                pass
            day_s = dates_str[idx]
            sv = spy_tail_map.get(day_s)
            if sv is not None:
                aligned_tail.append((day_s, float(c[idx]), sv))
                if len(aligned_tail) == need:
                    break
                else:
                    pass
            else:
                pass
        if len(aligned_tail) == need:
            last_d, a_now, b_now = aligned_tail[0]
            _, a_prev, b_prev = aligned_tail[-1]
            rel63 = ((a_now / a_prev - 1.0) - (b_now / b_prev - 1.0)) * 100.0
            return spy_last_str, last_d, rel63
        elif tail_start == 0:
            # Already scanned all of spy_closes and fewer than 64 aligned points exist.
            return spy_last_str, None, None
        else:
            pass
    else:
        pass

    # Full fallback (unsorted SPY, sparse alignment, or historical gap requiring > 191 SPY bars).
    spy_dates_str, spy_arr = _prepare_series_arrays(spy_closes, as_of)
    spy_last_full: str | None = spy_dates_str[-1] if spy_dates_str else None
    if not bool(valid[-1]) or spy_last_full is None:
        return spy_last_full, None, None
    else:
        pass
    valid_asset: Series = [
        (dates_str[i], float(c[i])) for i in range(len(dates_str)) if bool(valid[i])
    ]
    valid_spy: Series = [
        (spy_dates_str[i], float(spy_arr[i]))
        for i in range(len(spy_dates_str))
        if math.isfinite(float(spy_arr[i]))
    ]
    excess_series = rolling_excess(valid_asset, valid_spy, STRETCH_REL63_WINDOW)
    if excess_series:
        return spy_last_full, excess_series[-1][0], excess_series[-1][1]
    else:
        return spy_last_full, None, None


def _mid_rank_percentile_np(
    values: np.ndarray,
    valid_mask: np.ndarray,
    *,
    window_offset: int,
    rank_start_idx: int,
    latest_day_str: str,
    latest_value: float | None,
    rank_enabled: bool,
    rank_basis_start: str | None,
    min_obs: int,
) -> tuple[float | None, int]:
    """Point-in-time mid-rank percentile `[0, 100]` over eligible observations `<= latest_day`."""
    if not rank_enabled:
        return None, 0
    else:
        pass
    if values.size == 0:
        return None, 0
    else:
        pass
    slice_start = max(0, rank_start_idx - window_offset)
    if slice_start >= values.size:
        return None, 0
    else:
        pass
    sub_mask = valid_mask[slice_start:]
    elig_raw = values[slice_start:][sub_mask]
    obs = int(elig_raw.size)
    if latest_value is None or obs < min_obs:
        return None, obs
    else:
        pass
    if rank_basis_start is not None and latest_day_str < rank_basis_start:
        return None, obs
    else:
        pass
    elig = np.round(elig_raw, 10)
    target = round(latest_value, 10)
    below = int(np.count_nonzero(elig < target))
    ties = int(np.count_nonzero(elig == target))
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

    Vectorized O(n) NumPy implementation using shifted prefix sums, exact two-pass cancellation
    guards (for constant/near-constant windows and the final `as_of` bar), and C-level mid-rank.
    """
    if min_pct_obs < 1:
        raise ValueError("min_pct_obs must be >= 1")
    else:
        pass

    caveat = CUSTOM_BASKET_CAVEAT if is_custom_basket else None
    dates_str, c = _prepare_series_arrays(closes, as_of)

    if not dates_str:
        spy_dates_empty, _ = _prepare_series_arrays(spy_closes, as_of)
        stale = bool(spy_dates_empty)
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

    n = len(dates_str)
    valid = np.isfinite(c)
    spy_last_str, rel63_as_of, rel63_pct = _latest_spy_day_and_rel63(
        dates_str, c, valid, spy_closes, as_of
    )
    obs_days = int(np.count_nonzero(valid))
    first_valid_idx = int(np.argmax(valid)) if obs_days > 0 else -1
    history_start = dates_str[first_valid_idx] if first_valid_idx >= 0 else None
    resolved_as_of = dates_str[-1]
    stale = spy_last_str is not None and resolved_as_of < spy_last_str

    if is_custom_basket:
        if full_membership_since is not None:
            rank_basis_start: str | None = date.fromisoformat(
                full_membership_since[:10]
            ).isoformat()
            rank_enabled = True
        else:
            rank_basis_start = None
            rank_enabled = False
    else:
        rank_basis_start = history_start
        rank_enabled = history_start is not None

    rank_start_idx = bisect_left(dates_str, rank_basis_start) if rank_basis_start is not None else 0

    anchor = float(c[first_valid_idx]) if first_valid_idx >= 0 else 0.0
    bad_cs = np.empty(n + 1, dtype=np.int64)
    bad_cs[0] = 0
    np.cumsum((~valid).astype(np.int64), out=bad_cs[1:])

    y = np.where(valid, c - anchor, 0.0)
    y_cs = np.empty(n + 1, dtype=np.float64)
    y_cs[0] = 0.0
    np.cumsum(y, out=y_cs[1:])

    y2_cs = np.empty(n + 1, dtype=np.float64)
    y2_cs[0] = 0.0
    np.cumsum(y * y, out=y2_cs[1:])

    latest_ext50: float | None = None
    latest_ext200: float | None = None
    latest_sigma200: float | None = None
    latest_rv20: float | None = None
    latest_rv60: float | None = None
    latest_window_invalid = False

    empty_f64 = np.empty(0, dtype=np.float64)
    empty_bool = np.empty(0, dtype=np.bool_)

    # --- MA50 / ext50 ---
    w50 = STRETCH_MA50_WINDOW
    if n >= w50:
        ok50 = (bad_cs[w50:] - bad_cs[:-w50]) == 0
        ma50 = anchor + (y_cs[w50:] - y_cs[:-w50]) / float(w50)
        ext50_valid = ok50 & (ma50 > 0.0)
        safe_ma50 = np.where(ext50_valid, ma50, 1.0)
        ext50_arr = np.where(ext50_valid, (c[w50 - 1 :] / safe_ma50 - 1.0) * 100.0, 0.0)
        if bool(ok50[-1]):
            exact_ma50 = float(np.mean(c[-w50:]))
            if exact_ma50 > 0.0:
                latest_ext50 = (float(c[-1]) / exact_ma50 - 1.0) * 100.0
                ext50_arr[-1] = latest_ext50
                ext50_valid[-1] = True
            else:
                ext50_valid[-1] = False
        else:
            latest_window_invalid = True
    else:
        ext50_arr = empty_f64
        ext50_valid = empty_bool

    # --- MA200 / ext200 / sigma_200d (population ddof=0) ---
    w200 = STRETCH_MA200_WINDOW
    if n >= w200:
        ok200 = (bad_cs[w200:] - bad_cs[:-w200]) == 0
        mean_y200 = (y_cs[w200:] - y_cs[:-w200]) / float(w200)
        ma200 = anchor + mean_y200

        var_y200 = np.maximum(
            0.0, (y2_cs[w200:] - y2_cs[:-w200]) / float(w200) - mean_y200 * mean_y200
        )
        # Recompute exact two-pass population variance whenever cancellation could affect digits.
        cancel_mask = ok200 & (var_y200 <= 1e-6 * (mean_y200 * mean_y200 + 1e-30))
        if bool(np.any(cancel_mask)):
            for k in np.flatnonzero(cancel_mask):
                seg = c[int(k) : int(k) + w200]
                m_ex = float(np.mean(seg))
                ma200[int(k)] = m_ex
                diff = seg - m_ex
                var_y200[int(k)] = max(0.0, float(np.dot(diff, diff)) / float(w200))
        else:
            pass

        ext200_valid = ok200 & (ma200 > 0.0)
        safe_ma200 = np.where(ext200_valid, ma200, 1.0)
        ext200_arr = np.where(ext200_valid, (c[w200 - 1 :] / safe_ma200 - 1.0) * 100.0, 0.0)

        sd200 = np.sqrt(var_y200)
        sigma200_valid = ok200 & (sd200 > 0.0)
        safe_sd200 = np.where(sigma200_valid, sd200, 1.0)
        sigma200_arr = np.where(sigma200_valid, (c[w200 - 1 :] - ma200) / safe_sd200, 0.0)

        if bool(ok200[-1]):
            seg_last = c[-w200:]
            exact_ma200 = float(np.mean(seg_last))
            diff_last = seg_last - exact_ma200
            exact_sd200 = math.sqrt(max(0.0, float(np.dot(diff_last, diff_last)) / float(w200)))
            if exact_ma200 > 0.0:
                latest_ext200 = (float(c[-1]) / exact_ma200 - 1.0) * 100.0
                ext200_arr[-1] = latest_ext200
                ext200_valid[-1] = True
            else:
                ext200_valid[-1] = False
            if exact_sd200 > 0.0:
                latest_sigma200 = (float(c[-1]) - exact_ma200) / exact_sd200
                sigma200_arr[-1] = latest_sigma200
                sigma200_valid[-1] = True
            else:
                sigma200_valid[-1] = False
        else:
            latest_window_invalid = True
    else:
        ext200_arr = empty_f64
        ext200_valid = empty_bool
        sigma200_arr = empty_f64
        sigma200_valid = empty_bool

    # --- RV20 & RV60 (daily log return sample stdev ddof=1) ---
    w20 = STRETCH_RV20_WINDOW
    w60 = STRETCH_RV60_WINDOW
    if n > 1:
        r_valid = valid[1:] & valid[:-1]
        r = np.zeros(n - 1, dtype=np.float64)
        if bool(np.any(r_valid)):
            r[r_valid] = np.log(c[1:][r_valid] / c[:-1][r_valid])
        else:
            pass
        r_bad_cs = np.empty(n, dtype=np.int64)
        r_bad_cs[0] = 0
        np.cumsum((~r_valid).astype(np.int64), out=r_bad_cs[1:])
        r_cs = np.empty(n, dtype=np.float64)
        r_cs[0] = 0.0
        np.cumsum(r, out=r_cs[1:])
        r2_cs = np.empty(n, dtype=np.float64)
        r2_cs[0] = 0.0
        np.cumsum(r * r, out=r2_cs[1:])

        if n - 1 >= w20:
            ok_r20 = (r_bad_cs[w20:] - r_bad_cs[:-w20]) == 0
            sr20 = r_cs[w20:] - r_cs[:-w20]
            sr20_sq = r2_cs[w20:] - r2_cs[:-w20]
            var20 = np.maximum(0.0, (sr20_sq - sr20 * sr20 / float(w20)) / float(w20 - 1))
            r_cancel = ok_r20 & (var20 <= 1e-10 * (sr20 * sr20 / float(w20) + 1e-30))
            if bool(np.any(r_cancel)):
                for k in np.flatnonzero(r_cancel):
                    seg = r[int(k) : int(k) + w20]
                    m_r = float(np.mean(seg))
                    diff = seg - m_r
                    var20[int(k)] = max(0.0, float(np.dot(diff, diff)) / float(w20 - 1))
            else:
                pass
            rv20_valid = ok_r20
            rv20_arr = np.where(rv20_valid, np.sqrt(var20) * ANNUALIZATION_FACTOR * 100.0, 0.0)
            if bool(ok_r20[-1]):
                seg_r20 = r[-w20:]
                m_r20 = float(np.mean(seg_r20))
                diff_r20 = seg_r20 - m_r20
                sd20 = math.sqrt(max(0.0, float(np.dot(diff_r20, diff_r20)) / float(w20 - 1)))
                latest_rv20 = sd20 * ANNUALIZATION_FACTOR * 100.0
                rv20_arr[-1] = latest_rv20
            else:
                latest_window_invalid = True
        else:
            rv20_arr = empty_f64
            rv20_valid = empty_bool

        if n - 1 >= w60:
            if int(r_bad_cs[-1] - r_bad_cs[-1 - w60]) == 0:
                seg_r60 = r[-w60:]
                m_r60 = float(np.mean(seg_r60))
                diff_r60 = seg_r60 - m_r60
                sd60 = math.sqrt(max(0.0, float(np.dot(diff_r60, diff_r60)) / float(w60 - 1)))
                latest_rv60 = sd60 * ANNUALIZATION_FACTOR * 100.0
            else:
                latest_window_invalid = True
        else:
            pass
    else:
        rv20_arr = empty_f64
        rv20_valid = empty_bool

    if latest_rv20 is not None and latest_rv60 is not None and latest_rv60 > 0.0:
        rv_ratio: float | None = latest_rv20 / latest_rv60
    else:
        rv_ratio = None

    if not bool(valid[-1]):
        latest_window_invalid = True
    else:
        pass

    ext50_rank, ext50_obs = _mid_rank_percentile_np(
        ext50_arr,
        ext50_valid,
        window_offset=w50 - 1,
        rank_start_idx=rank_start_idx,
        latest_day_str=resolved_as_of,
        latest_value=latest_ext50,
        rank_enabled=rank_enabled,
        rank_basis_start=rank_basis_start,
        min_obs=min_pct_obs,
    )
    ext200_rank, ext200_obs = _mid_rank_percentile_np(
        ext200_arr,
        ext200_valid,
        window_offset=w200 - 1,
        rank_start_idx=rank_start_idx,
        latest_day_str=resolved_as_of,
        latest_value=latest_ext200,
        rank_enabled=rank_enabled,
        rank_basis_start=rank_basis_start,
        min_obs=min_pct_obs,
    )
    sigma200_rank, sigma200_obs = _mid_rank_percentile_np(
        sigma200_arr,
        sigma200_valid,
        window_offset=w200 - 1,
        rank_start_idx=rank_start_idx,
        latest_day_str=resolved_as_of,
        latest_value=latest_sigma200,
        rank_enabled=rank_enabled,
        rank_basis_start=rank_basis_start,
        min_obs=min_pct_obs,
    )
    rv20_rank, rv20_obs = _mid_rank_percentile_np(
        rv20_arr,
        rv20_valid,
        window_offset=w20,
        rank_start_idx=rank_start_idx,
        latest_day_str=resolved_as_of,
        latest_value=latest_rv20,
        rank_enabled=rank_enabled,
        rank_basis_start=rank_basis_start,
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
    elif not bool(valid[-1]) or latest_window_invalid:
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
