"""Pure-domain custom theme basket synthesis and anti-distortion diagnostics (`basket-v2`).

Replaces raw equal-weight averages (which let a single micro-cap speculative name hijack a 10-stock
theme curve) with two complementary views plus zero-parameter anti-distortion diagnostics:

1. **Line A — `Capped-CW` (截尾市值加权)**:
   - Daily weights strictly from prior-session point-in-time market cap `w_i(t) ∝ MCap_i(t-1)`
     (never `MCap_i(t)`, zero look-ahead).
   - Hard single-name cap `c = min(1.0, max(0.20, 2.0 / n_valid(t)))` solved via exact iterative
     water-filling redistribution until `sum(w_i) == 1` and `max(w_i) <= c`.
   - Enforces a `>= 70%` member-count coverage gate (`n_valid / n_listed >= 0.70` and
     `n_valid >= 2`, where `n_listed` counts all configured members with any bar on or before
     `t-1` so bar gaps/halts lower coverage instead of shrinking the denominator); coverage gaps
     break the chained segment cleanly (new `segment_id` restarting at `100.0`) rather than
     silently imputing or falling back to equal-weight mid-series.
2. **Line B — `Median` (典型个股中位数)**:
   - Cross-sectional median of cumulative member returns over each window (`1D/1W/1M/3M/6M`) on
     aligned sessions. Daily medians are NEVER chained.
3. **Zero-parameter anti-distortion diagnostics**:
   - `skew_gap_1w` / `skew_gap_1m`: `ew_mean - ew_median` (percentage points).
   - `hype_share_1w`: bounded positive-gain share `sum_{spec} max(r_i, 0) / sum_{all} max(r_i, 0)`
     in `[0, 1]` (eliminates near-zero denominator blow-ups), paired with a basket-volatility
     materiality gate (`ew_mean_1w >= 1.0 * sigma_w` over trailing 52 strictly prior weekly EW
     returns excluding the current week, >=40 obs) before setting `is_local_hype = True`. Raw
     signed `sum_{spec} r_i / sum_{all} r_i` (when `sum_{all} r_i > 0`) is exposed separately as
     `hype_share_signed_1w`.
   - `spec_spread_1w`: `mean(r_spec) - mean(r_non_spec)` with explicit `spec_count` &
     `non_spec_count`.
   - `breadth_ema20_pct` / `breadth_sma50_pct`: fraction of aligned constituents closing above
     their bounded-warmup `EMA20` / `SMA50`.

Strictly pure numerical domain: zero I/O, zero `adjclose`, zero look-ahead.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np

from app.domain import edgar_facts as ef
from app.domain import share_basis as sb
from app.domain.bars import Bar, ema

BASKET_VERSION = "basket-v2"

MIN_CAP = 0.20
CAP_NUMERATOR = 2.0
DEFAULT_MIN_MCAP_COVERAGE_RATIO = 0.70
DEFAULT_MIN_WEIGHTED_MEMBERS = 2
DEFAULT_MAX_SHARE_STALE_DAYS = 210
PIT_MCAP_SHARE_CONCEPTS: frozenset[str] = frozenset(
    {
        ef.COVER_PAGE_SHARES_CONCEPT,
        *ef.DILUTED_SHARES_CONCEPTS,
        *ef.DILUTED_EPS_CONCEPTS,
    }
)
_DILUTED_CONCEPT_RANK: dict[str, int] = {
    name: idx for idx, name in enumerate(ef.DILUTED_SHARES_CONCEPTS)
}
HYPE_SPEC_COUNT_SHARE_MAX = 0.30
HYPE_GAIN_SHARE_MIN = 0.65
HYPE_MIN_MEMBERS = 5
HYPE_VOL_SIGMA_MULT = 1.5
HYPE_SKEW_GAP_MIN = 2.0
HIGH_BETA_THEME_SPEC_SHARE_MIN = 0.50
HIGH_BETA_THEME_MIN_MEMBERS = 3
HYPE_VOL_LOOKBACK_WEEKS = 52
HYPE_VOL_MIN_WEEKS = 40
EMA20_WINDOW = 20
EMA20_WARMUP_BARS = 200
SMA50_WINDOW = 50

WINDOW_PERIODS: dict[str, int] = {
    "1d": 1,
    "1w": 5,
    "1m": 21,
    "3m": 63,
    "6m": 126,
}


@dataclass(frozen=True, slots=True)
class CappedCwPoint:
    date: str
    level: float
    daily_return: float | None
    segment_id: int
    weighted_count: int
    active_count: int
    coverage_ratio: float
    partial: bool
    weights: tuple[tuple[str, float], ...]
    excluded_symbols: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CappedCwSeries:
    version: str
    points: tuple[CappedCwPoint, ...]
    latest_segment_id: int | None
    has_segment_breaks: bool
    used_total_mcap_fallback: bool


@dataclass(frozen=True, slots=True)
class WindowReturnSummary:
    window_key: str
    sessions: int
    start_date: str | None
    end_date: str | None
    ew_mean_pct: float | None
    median_pct: float | None
    ew_mean_rel_pct: float | None
    median_rel_pct: float | None
    skew_gap_pp: float | None
    valid_count: int
    configured_count: int
    excluded_symbols: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BasketBreadth:
    as_of: str | None
    ema20_above: int
    ema20_total: int
    ema20_pct: float | None
    sma50_above: int
    sma50_total: int
    sma50_pct: float | None


@dataclass(frozen=True, slots=True)
class BasketDiagnostics:
    version: str
    as_of: str | None
    windows: dict[str, WindowReturnSummary]
    skew_gap_1w: float | None
    skew_gap_1m: float | None
    hype_share_1w: float | None
    hype_share_signed_1w: float | None
    hype_vol_sigma_1w: float | None
    hype_vol_obs: int
    hype_materiality_passed: bool | None
    is_local_hype: bool
    spec_spread_1w: float | None
    spec_count: int
    non_spec_count: int
    breadth: BasketBreadth
    is_high_beta_theme: bool = False


def _finite_pos(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    else:
        pass
    val = float(raw)
    if math.isfinite(val) and val > 0.0:
        return val
    else:
        return None


def _slice_bars_le(bars: Sequence[Bar], as_of: str | None) -> list[Bar]:
    """Chronologically sort, deduplicate by date (keeping last entry), and truncate `<= as_of`."""
    if not bars:
        return []
    else:
        pass
    cutoff = as_of[:10] if as_of is not None else None
    # Fast O(T) path when input bars are already strictly ascending with 10-char ISO dates.
    n = len(bars)
    prev_d = ""
    strictly_asc = True
    out_fast: list[Bar] = []
    for i in range(n):
        bar = bars[i]
        d = bar.date if len(bar.date) == 10 else bar.date[:10]
        if d <= prev_d:
            strictly_asc = False
            break
        else:
            prev_d = d
            if cutoff is None or d <= cutoff:
                out_fast.append(bar)
            else:
                pass
    if strictly_asc:
        return out_fast
    else:
        pass

    by_day: dict[str, Bar] = {}
    for bar in sorted(bars, key=lambda b: b.date):
        by_day[bar.date[:10]] = bar
    ordered = [by_day[d] for d in sorted(by_day)]
    if cutoff is None:
        return ordered
    else:
        pass
    dates = [b.date[:10] for b in ordered]
    pos = bisect_right(dates, cutoff)
    return ordered[:pos]


def _close_map(bars: Sequence[Bar], as_of: str | None) -> dict[str, float]:
    out: dict[str, float] = {}
    isfinite = math.isfinite
    for bar in _slice_bars_le(bars, as_of):
        c = bar.close
        if not isinstance(c, bool) and isinstance(c, (int, float)):
            fc = float(c)
            if isfinite(fc) and fc > 0.0:
                d = bar.date
                out[d if len(d) == 10 else d[:10]] = fc
            else:
                pass
        else:
            pass
    return out


def _median_exact(values: Sequence[float]) -> float | None:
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


def _parse_iso_day(raw: str) -> date | None:
    if not raw or len(raw) < 10:
        return None
    else:
        pass
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _unexplained_step_cutoff(
    dil_checkpoints: Sequence[tuple[str, date, int, int, str, float]],
    split_events: Sequence[sb.SplitBasisEvent],
) -> tuple[date | None, str | None]:
    """Detect unexplained consecutive-quarter classic split jumps on split-aligned diluted shares.

    Returns `(cutoff_end_dt, cutoff_filed_iso)` matching `domain/screener.py` +
    `share_basis.find_unexplained_step_jump_cutoff` so un-restated step jumps cut off older
    diluted quarters and pre-jump cover-page rows filed on/before `cutoff_filed_iso`.
    """
    best_q_by_end: dict[date, tuple[int, str, str, float]] = {}
    for filed_iso, end_dt, is_q, neg_rank, accn, val in dil_checkpoints:
        if is_q != 1:
            continue
        else:
            pass
        cand = (neg_rank, filed_iso, accn, val)
        prev = best_q_by_end.get(end_dt)
        if prev is None or cand[:3] >= prev[:3]:
            best_q_by_end[end_dt] = cand
        else:
            pass
    if len(best_q_by_end) < 2:
        return None, None
    else:
        pass
    rows: list[dict[str, object]] = []
    for end_dt in sorted(best_q_by_end):
        _, filed_iso, _, val = best_q_by_end[end_dt]
        rows.append(
            {
                "date": end_dt.isoformat(),
                "weightedAverageShsOutDil": val,
                "sharesBasisFactor": sb.factor_for_filing(filed_iso, split_events),
            }
        )
    cutoff_str, _ = sb.find_unexplained_step_jump_cutoff(rows)
    if cutoff_str is None:
        return None, None
    else:
        cutoff_dt = _parse_iso_day(cutoff_str)
        cutoff_entry = best_q_by_end.get(cutoff_dt) if cutoff_dt is not None else None
        cutoff_filed = cutoff_entry[1] if cutoff_entry is not None else None
        return cutoff_dt, cutoff_filed


def daily_pit_mcap_series(
    bars: Sequence[Bar],
    facts: Sequence[ef.FinancialFact],
    basis: sb.ShareBasisReport | None = None,
    *,
    as_of: str | None = None,
    max_stale_days: int = DEFAULT_MAX_SHARE_STALE_DAYS,
) -> dict[str, float]:
    """Compute O(N + F) daily point-in-time market caps (`close * split_aligned_shares`).

    Invariants:
    - Strictly pure Python (zero I/O, zero pandas/numpy).
    - Zero lookahead: on bar date `d`, only SEC `10-K/10-Q` share facts with `filed <= d` and
      `end_date <= filed` are visible. Point-in-time conflict gating uses strictly `filed <= as_of`
      facts so post-`as_of` restatement conflicts never mutate historical `as_of` slices, while
      retroactive split-ratio events (`split_events`) align historical shares to split-adjusted
      daily closes (`P_adj * (S_old * k) == P_raw * S_old`).
    - Prefers single-class cover-page `EntityCommonStockSharesOutstanding` ONLY when it is at
      least as fresh as consolidated diluted shares (`cover_end >= diluted_end`, matching
      `screener.py`, `constituent_tier.py`, and `sector_fundamentals.py`); drops multi-class
      `(end_date, accn)` buckets fail-closed and falls back to consolidated diluted shares.
    - Blocks conflict-covered filings, returns empty when point-in-time `status == "conflict"`,
      and applies `share_basis.find_unexplained_step_jump_cutoff` to reject pre-jump observations.
    - Enforces `(d - end_date).days <= max_stale_days` (default 210 calendar days).
    """
    if max_stale_days < 1:
        raise ValueError("max_stale_days must be >= 1")
    else:
        pass
    if not bars or not facts:
        return {}
    else:
        pass

    ordered_bars = _slice_bars_le(bars, as_of)
    if not ordered_bars:
        return {}
    else:
        pass

    latest_bar_day = ordered_bars[-1].date[:10]
    cutoff_day = as_of[:10] if as_of is not None else latest_bar_day

    if basis is None:
        pit_facts = [
            f for f in facts if f.filed and len(f.filed) >= 10 and f.filed[:10] <= cutoff_day
        ]
        pit_basis = sb.infer_share_basis(pit_facts, latest_bar_date=latest_bar_day)
        if as_of is not None:
            full_basis = sb.infer_share_basis(facts, latest_bar_date=latest_bar_day)
            split_events = full_basis.events
        else:
            split_events = pit_basis.events
    else:
        pit_basis = basis
        split_events = basis.events

    if pit_basis.status == "conflict":
        return {}
    else:
        pass

    # Stream A: cover-page instant share counts grouped by `(end_date, accn)` so multi-class
    # filings with >1 distinct value on one cover page fail closed (`val = None`).
    cover_raw_buckets: dict[tuple[date, str], list[tuple[str, float]]] = {}
    # Stream B: consolidated quarterly/annual diluted weighted-average share checkpoints.
    # Tuple: `(filed_iso, end_dt, is_quarterly, neg_rank, accn, value)`
    dil_checkpoints: list[tuple[str, date, int, int, str, float]] = []

    for fact in facts:
        if fact.form not in ef.SEC_FORMS or fact.unit != "shares":
            continue
        else:
            pass
        if not fact.filed or len(fact.filed) < 10 or not fact.accn:
            continue
        else:
            pass
        filed_iso = fact.filed[:10]
        if filed_iso > cutoff_day:
            continue
        else:
            pass
        filed_dt = _parse_iso_day(filed_iso)
        end_dt = _parse_iso_day(fact.end_date)
        if filed_dt is None or end_dt is None or end_dt > filed_dt:
            continue
        else:
            pass
        if sb.is_filing_blocked_by_conflict(filed_iso, pit_basis):
            continue
        else:
            pass

        if fact.concept == ef.COVER_PAGE_SHARES_CONCEPT:
            if not math.isfinite(fact.value):
                continue
            else:
                pass
            cover_raw_buckets.setdefault((end_dt, fact.accn), []).append((filed_iso, fact.value))
        elif fact.concept in _DILUTED_CONCEPT_RANK:
            pos_val = _finite_pos(fact.value)
            start_dt = _parse_iso_day(fact.start_date)
            if pos_val is None or start_dt is None or start_dt > end_dt:
                continue
            else:
                pass
            dur_days = (end_dt - start_dt).days + 1
            if 70 <= dur_days <= 110:
                is_q = 1
            elif 340 <= dur_days <= 385:
                is_q = 0
            else:
                continue
            dil_checkpoints.append(
                (
                    filed_iso,
                    end_dt,
                    is_q,
                    -_DILUTED_CONCEPT_RANK[fact.concept],
                    fact.accn,
                    pos_val,
                )
            )
        else:
            pass

    jump_cutoff_dt, jump_cutoff_filed = _unexplained_step_cutoff(dil_checkpoints, split_events)

    # Build sorted cover-page checkpoints: `(filed_iso, end_dt, accn, unique_pos_val_or_None)`.
    cover_checkpoints: list[tuple[str, date, str, float | None]] = []
    for (end_dt, accn), entries in cover_raw_buckets.items():
        filed_iso = max(f for f, _ in entries)
        if (jump_cutoff_dt is not None and end_dt <= jump_cutoff_dt) or (
            jump_cutoff_filed is not None and filed_iso <= jump_cutoff_filed
        ):
            continue
        else:
            pass
        distinct_vals = {v for _, v in entries}
        if len(distinct_vals) == 1:
            only_val = next(iter(distinct_vals))
            if only_val > 0.0:
                cover_checkpoints.append((filed_iso, end_dt, accn, only_val))
            else:
                cover_checkpoints.append((filed_iso, end_dt, accn, None))
        else:
            cover_checkpoints.append((filed_iso, end_dt, accn, None))

    if jump_cutoff_dt is not None:
        dil_checkpoints = [cp for cp in dil_checkpoints if cp[1] > jump_cutoff_dt]
    else:
        pass

    cover_checkpoints.sort(key=lambda item: (item[0], item[1], item[2]))
    dil_checkpoints.sort(key=lambda item: (item[0], item[1], item[2], item[3], item[4]))

    cover_idx = 0
    cover_len = len(cover_checkpoints)
    best_cover_key: tuple[date, str, str] | None = None
    best_cover_val: float | None = None

    dil_idx = 0
    dil_len = len(dil_checkpoints)
    best_dil_key: tuple[date, int, int, str, str] | None = None
    best_dil_val: float | None = None
    best_dil_filed: str | None = None
    best_dil_end: date | None = None

    factor_cache: dict[str, float] = {}
    out: dict[str, float] = {}

    for bar in ordered_bars:
        day_iso = bar.date[:10]
        day_dt = _parse_iso_day(day_iso)
        close = _finite_pos(bar.close)
        if day_dt is None or close is None:
            continue
        else:
            pass

        while cover_idx < cover_len and cover_checkpoints[cover_idx][0] <= day_iso:
            c_filed, c_end, c_accn, c_val = cover_checkpoints[cover_idx]
            cand_key = (c_end, c_filed, c_accn)
            if best_cover_key is None or cand_key >= best_cover_key:
                best_cover_key = cand_key
                best_cover_val = c_val
            else:
                pass
            cover_idx += 1

        while dil_idx < dil_len and dil_checkpoints[dil_idx][0] <= day_iso:
            d_filed, d_end, d_is_q, d_neg_rank, d_accn, d_val = dil_checkpoints[dil_idx]
            cand_dil_key = (d_end, d_is_q, d_neg_rank, d_filed, d_accn)
            if best_dil_key is None or cand_dil_key >= best_dil_key:
                best_dil_key = cand_dil_key
                best_dil_val = d_val
                best_dil_filed = d_filed
                best_dil_end = d_end
            else:
                pass
            dil_idx += 1

        cover_fresh = (
            best_cover_key is not None
            and best_cover_val is not None
            and (day_dt - best_cover_key[0]).days <= max_stale_days
        )
        dil_fresh = (
            best_dil_end is not None
            and best_dil_val is not None
            and best_dil_filed is not None
            and (day_dt - best_dil_end).days <= max_stale_days
        )

        chosen_val: float | None = None
        chosen_filed: str | None = None
        if cover_fresh and (
            not dil_fresh
            or (
                best_cover_key is not None
                and best_dil_end is not None
                and best_cover_key[0] >= best_dil_end
            )
        ):
            chosen_val = best_cover_val
            chosen_filed = best_cover_key[1] if best_cover_key is not None else None
        elif dil_fresh:
            chosen_val = best_dil_val
            chosen_filed = best_dil_filed
        else:
            pass

        if chosen_val is not None and chosen_filed is not None:
            if chosen_filed in factor_cache:
                factor = factor_cache[chosen_filed]
            else:
                factor = sb.factor_for_filing(chosen_filed, split_events)
                factor_cache[chosen_filed] = factor
            mcap = close * chosen_val * factor
            if math.isfinite(mcap) and mcap > 0.0:
                out[day_iso] = mcap
            else:
                pass
        else:
            pass

    return out


def capped_weights(
    mcaps: Mapping[str, float],
    *,
    min_cap: float = MIN_CAP,
    cap_numerator: float = CAP_NUMERATOR,
) -> dict[str, float]:
    """Solve `w_i ∝ mcap_i` subject to `0 < w_i <= c` and `sum(w_i) == 1` via water-filling.

    Uses `c = min(1.0, max(min_cap, cap_numerator / N))` over the `N = len(mcaps)` valid names,
    guaranteeing feasibility `N * c >= 1.0` whenever `cap_numerator >= 1.0`.
    """
    if not math.isfinite(min_cap) or not (0.0 < min_cap <= 1.0):
        raise ValueError("min_cap must lie in (0, 1]")
    else:
        pass
    if not math.isfinite(cap_numerator) or cap_numerator < 1.0:
        raise ValueError("cap_numerator must be >= 1.0")
    else:
        pass
    if not mcaps:
        return {}
    else:
        pass

    clean: dict[str, float] = {}
    for sym, raw in mcaps.items():
        val = _finite_pos(raw)
        if val is None:
            raise ValueError(f"non-positive or non-finite market cap for {sym!r}")
        else:
            clean[sym] = val

    n = len(clean)
    cap = min(1.0, max(min_cap, cap_numerator / n))
    if n * cap < 1.0 - 1e-12:
        raise ValueError(f"infeasible cap {cap} for n={n}")
    else:
        pass

    fixed: dict[str, float] = {}
    free: dict[str, float] = dict(clean)
    remaining = 1.0

    for _ in range(n + 1):
        if not free:
            break
        else:
            pass
        total_free = math.fsum(free.values())
        over = [sym for sym, val in free.items() if remaining * (val / total_free) > cap + 1e-15]
        if not over:
            for sym, val in free.items():
                fixed[sym] = remaining * (val / total_free)
            free.clear()
            break
        else:
            for sym in over:
                fixed[sym] = cap
                remaining -= cap
                del free[sym]

    # Renormalize microscopic float residue while preserving the cap invariant.
    total_w = math.fsum(fixed.values())
    if total_w > 0.0 and abs(total_w - 1.0) > 1e-15:
        fixed = {sym: w / total_w for sym, w in fixed.items()}
    else:
        pass
    return {sym: fixed[sym] for sym in sorted(fixed)}


def capped_cw_series(
    member_bars: Mapping[str, Sequence[Bar]],
    member_mcaps_by_date: Mapping[str, Mapping[str, float]],
    *,
    as_of: str | None = None,
    sessions: Sequence[str] | None = None,
    min_coverage_ratio: float = DEFAULT_MIN_MCAP_COVERAGE_RATIO,
    min_weighted_members: int = DEFAULT_MIN_WEIGHTED_MEMBERS,
    min_cap: float = MIN_CAP,
    cap_numerator: float = CAP_NUMERATOR,
    used_total_mcap_fallback: bool = False,
) -> CappedCwSeries:
    """Build chained `Capped-CW` basket series using strictly prior-session `MCap_i(t-1)`.

    - Truncates member bars and market caps strictly `<= as_of` BEFORE any computation.
    - Denominator `active_count` on session `t` counts every configured member that has already
      started trading on or before `t-1` (so missing bars/halts lower coverage instead of silently
      bypassing the 70% gate, while pre-IPO names do not break earlier history).
    - A weighted member must have valid closes on both `t-1` and `t` AND a valid positive
      `MCap_i(t-1)` (never `t`).
    - When `n_valid < min_weighted_members` or `n_valid / active_count < min_coverage_ratio`, day
      `t` is omitted and the next passing day begins a fresh `segment_id` rebased to `100.0` (never
      chaining across coverage breaks and never falling back to equal-weight).
    """
    if not math.isfinite(min_coverage_ratio) or not (0.0 < min_coverage_ratio <= 1.0):
        raise ValueError("min_coverage_ratio must lie in (0, 1]")
    else:
        pass
    if min_weighted_members < 1:
        raise ValueError("min_weighted_members must be >= 1")
    else:
        pass

    cutoff = as_of[:10] if as_of is not None else None
    configured = sorted(member_bars.keys())
    n_syms = len(configured)
    close_maps = {sym: _close_map(member_bars[sym], cutoff) for sym in configured}
    isfinite = math.isfinite
    mcap_maps: dict[str, dict[str, float]] = {}
    for sym in configured:
        raw_map = member_mcaps_by_date.get(sym) or {}
        filtered: dict[str, float] = {}
        for d_raw, val_raw in raw_map.items():
            d_iso = d_raw if len(d_raw) == 10 else d_raw[:10]
            if cutoff is not None and d_iso > cutoff:
                continue
            else:
                pass
            if not isinstance(val_raw, bool) and isinstance(val_raw, (int, float)):
                pos = float(val_raw)
                if isfinite(pos) and pos > 0.0:
                    filtered[d_iso] = pos
                else:
                    pass
            else:
                pass
        mcap_maps[sym] = filtered

    if sessions is not None:
        cal = sorted(
            dict.fromkeys(
                d[:10] for d in sessions if len(d) >= 10 and (cutoff is None or d[:10] <= cutoff)
            )
        )
    else:
        all_dates: set[str] = set()
        for cmap in close_maps.values():
            all_dates.update(cmap.keys())
        cal = sorted(all_dates)

    n_cal = len(cal)
    if n_cal < 2 or n_syms == 0:
        return CappedCwSeries(
            version=BASKET_VERSION,
            points=(),
            latest_segment_id=None,
            has_segment_breaks=False,
            used_total_mcap_fallback=used_total_mcap_fallback,
        )
    else:
        pass

    # Vectorized (T, N) close & prior-session market-cap matrices + batched water-filling.
    day_to_idx = {d: i for i, d in enumerate(cal)}
    close_mat = np.full((n_cal, n_syms), np.nan, dtype=np.float64)
    mcap_mat = np.full((n_cal, n_syms), np.nan, dtype=np.float64)
    first_idx = np.full(n_syms, n_cal, dtype=np.int64)

    for j, sym in enumerate(configured):
        cmap = close_maps[sym]
        if cmap:
            first_d = min(cmap.keys())
            first_idx[j] = bisect_right(cal, first_d) - 1
            if first_idx[j] < 0 or (first_idx[j] < n_cal and cal[first_idx[j]] < first_d):
                # `first_d` may precede `cal[0]` (always listed from idx 0) or sit between sessions.
                first_idx[j] = 0 if first_d <= cal[0] else bisect_right(cal, first_d)
            else:
                pass
            for d, cv in cmap.items():
                ti = day_to_idx.get(d)
                if ti is not None:
                    close_mat[ti, j] = cv
                else:
                    pass
        else:
            pass
        mmap = mcap_maps[sym]
        if mmap:
            for d, mv in mmap.items():
                ti = day_to_idx.get(d)
                if ti is not None:
                    mcap_mat[ti, j] = mv
                else:
                    pass
        else:
            pass

    # Strictly prior-session masks for transition idx = 1 .. n_cal - 1 (prev_day = idx - 1).
    prev_indices = np.arange(n_cal - 1, dtype=np.int64)[:, np.newaxis]
    listed_mask = first_idx[np.newaxis, :] <= prev_indices
    has_prev_close = np.isfinite(close_mat[:-1, :])
    has_cur_close = np.isfinite(close_mat[1:, :])
    has_prev_mcap = np.isfinite(mcap_mat[:-1, :])
    valid_mask = listed_mask & has_prev_close & has_cur_close & has_prev_mcap

    n_active_arr = listed_mask.sum(axis=1)
    n_valid_arr = valid_mask.sum(axis=1)
    safe_active = np.where(n_active_arr > 0, n_active_arr, 1)
    cov_arr = n_valid_arr / safe_active
    pass_mask = (
        (n_active_arr > 0) & (n_valid_arr >= min_weighted_members) & (cov_arr >= min_coverage_ratio)
    )

    pass_rows = np.flatnonzero(pass_mask)
    if pass_rows.size == 0:
        return CappedCwSeries(
            version=BASKET_VERSION,
            points=(),
            latest_segment_id=None,
            has_segment_breaks=False,
            used_total_mcap_fallback=used_total_mcap_fallback,
        )
    else:
        pass

    # Vectorized iterative water-filling over all passing days simultaneously `(M, N)`.
    vm_p = valid_mask[pass_rows]
    mc_p = np.where(vm_p, mcap_mat[pass_rows], 0.0)
    nv_p = n_valid_arr[pass_rows].astype(np.float64)
    caps = np.minimum(1.0, np.maximum(min_cap, cap_numerator / nv_p))[:, np.newaxis]
    w_mat = np.zeros_like(mc_p)
    free_mask = vm_p.copy()
    rem = np.ones((pass_rows.size, 1), dtype=np.float64)

    for _ in range(n_syms + 1):
        free_mc = np.where(free_mask, mc_p, 0.0)
        tot_free = free_mc.sum(axis=1, keepdims=True)
        has_free = tot_free > 0.0
        if not bool(np.any(has_free)):
            break
        else:
            pass
        safe_tot = np.where(has_free, tot_free, 1.0)
        cand = np.where(free_mask, rem * (free_mc / safe_tot), 0.0)
        over = free_mask & (cand > caps + 1e-15)
        any_over_row = over.any(axis=1, keepdims=True)
        done_rows = has_free & (~any_over_row)
        w_mat = np.where(done_rows & free_mask, cand, w_mat)
        free_mask = np.where(done_rows, False, free_mask)
        if not bool(np.any(any_over_row)):
            break
        else:
            w_mat = np.where(over, caps, w_mat)
            rem = rem - over.sum(axis=1, keepdims=True) * caps
            free_mask = free_mask & (~over)

    row_sums = w_mat.sum(axis=1, keepdims=True)
    need_renorm = (row_sums > 0.0) & (np.abs(row_sums - 1.0) > 1e-15)
    safe_sums = np.where(need_renorm, row_sums, 1.0)
    w_mat = np.where(need_renorm, w_mat / safe_sums, w_mat)

    c_prev_p = np.where(vm_p, close_mat[pass_rows], 1.0)
    c_cur_p = np.where(vm_p, close_mat[pass_rows + 1], 1.0)
    daily_rets_p = np.sum(w_mat * (c_cur_p / c_prev_p - 1.0), axis=1)

    pass_pos_by_t = {int(t_idx): pos for pos, t_idx in enumerate(pass_rows.tolist())}
    points: list[CappedCwPoint] = []
    segment_id = 0
    in_segment = False
    level = 100.0

    for t_idx in range(n_cal - 1):
        p_pos = pass_pos_by_t.get(t_idx)
        if p_pos is None:
            in_segment = False
            continue
        else:
            pass
        daily_ret = float(daily_rets_p[p_pos])
        if not isfinite(daily_ret):
            in_segment = False
            continue
        else:
            pass

        prev_day = cal[t_idx]
        day = cal[t_idx + 1]
        n_active = int(n_active_arr[t_idx])
        n_valid = int(n_valid_arr[t_idx])
        cov = float(cov_arr[t_idx])
        partial = n_valid < n_active
        w_row = w_mat[p_pos]
        v_row = vm_p[p_pos]
        l_row = listed_mask[t_idx]
        weights_tuple = tuple((configured[j], float(w_row[j])) for j in range(n_syms) if v_row[j])
        excluded_tuple = tuple(configured[j] for j in range(n_syms) if l_row[j] and not v_row[j])

        if not in_segment:
            segment_id += 1
            level = 100.0
            in_segment = True
            if not points or points[-1].date != prev_day:
                points.append(
                    CappedCwPoint(
                        date=prev_day,
                        level=level,
                        daily_return=None,
                        segment_id=segment_id,
                        weighted_count=n_valid,
                        active_count=n_active,
                        coverage_ratio=round(cov, 4),
                        partial=partial,
                        weights=weights_tuple,
                        excluded_symbols=excluded_tuple,
                    )
                )
            else:
                pass
        else:
            pass

        level = level * (1.0 + daily_ret)
        points.append(
            CappedCwPoint(
                date=day,
                level=level,
                daily_return=daily_ret,
                segment_id=segment_id,
                weighted_count=n_valid,
                active_count=n_active,
                coverage_ratio=round(cov, 4),
                partial=partial,
                weights=weights_tuple,
                excluded_symbols=excluded_tuple,
            )
        )

    latest_seg = points[-1].segment_id if points else None
    has_breaks = segment_id > 1
    return CappedCwSeries(
        version=BASKET_VERSION,
        points=tuple(points),
        latest_segment_id=latest_seg,
        has_segment_breaks=has_breaks,
        used_total_mcap_fallback=used_total_mcap_fallback,
    )


def _window_member_returns(
    close_maps: Mapping[str, Mapping[str, float]],
    configured: Sequence[str],
    start_date: str,
    end_date: str,
) -> tuple[dict[str, float], tuple[str, ...]]:
    rets: dict[str, float] = {}
    excluded: list[str] = []
    for sym in configured:
        cmap = close_maps[sym]
        c0 = cmap.get(start_date)
        c1 = cmap.get(end_date)
        if c0 is not None and c1 is not None and c0 > 0.0:
            pct = (c1 / c0 - 1.0) * 100.0
            if math.isfinite(pct):
                rets[sym] = pct
            else:
                excluded.append(sym)
        else:
            excluded.append(sym)
    return rets, tuple(excluded)


def cross_sectional_median_returns(
    member_bars: Mapping[str, Sequence[Bar]],
    *,
    spy_bars: Sequence[Bar] | None = None,
    sessions: Sequence[str] | None = None,
    as_of: str | None = None,
    periods: Mapping[str, int] = WINDOW_PERIODS,
) -> dict[str, WindowReturnSummary]:
    """Compute cross-sectional median & equal-weight mean cumulative returns (never chained)."""
    cutoff = as_of[:10] if as_of is not None else None
    configured = sorted(member_bars.keys())
    close_maps = {sym: _close_map(member_bars[sym], cutoff) for sym in configured}
    spy_map = _close_map(spy_bars, cutoff) if spy_bars is not None else {}

    if sessions is not None:
        cal = sorted(
            dict.fromkeys(
                d[:10] for d in sessions if len(d) >= 10 and (cutoff is None or d[:10] <= cutoff)
            )
        )
    elif spy_map:
        cal = sorted(spy_map.keys())
    else:
        all_dates: set[str] = set()
        for cmap in close_maps.values():
            all_dates.update(cmap.keys())
        cal = sorted(all_dates)

    summaries: dict[str, WindowReturnSummary] = {}
    for key, lookback in periods.items():
        if lookback < 1:
            raise ValueError(f"window lookback for {key!r} must be >= 1")
        else:
            pass
        if len(cal) <= lookback:
            summaries[key] = WindowReturnSummary(
                window_key=key,
                sessions=lookback,
                start_date=None,
                end_date=cal[-1] if cal else None,
                ew_mean_pct=None,
                median_pct=None,
                ew_mean_rel_pct=None,
                median_rel_pct=None,
                skew_gap_pp=None,
                valid_count=0,
                configured_count=len(configured),
                excluded_symbols=tuple(configured),
            )
            continue
        else:
            pass

        start_date = cal[-1 - lookback]
        end_date = cal[-1]
        rets_map, excluded = _window_member_returns(close_maps, configured, start_date, end_date)
        vals = list(rets_map.values())
        if not vals:
            summaries[key] = WindowReturnSummary(
                window_key=key,
                sessions=lookback,
                start_date=start_date,
                end_date=end_date,
                ew_mean_pct=None,
                median_pct=None,
                ew_mean_rel_pct=None,
                median_rel_pct=None,
                skew_gap_pp=None,
                valid_count=0,
                configured_count=len(configured),
                excluded_symbols=excluded,
            )
            continue
        else:
            pass

        ew_mean = math.fsum(vals) / len(vals)
        med = _median_exact(vals)
        assert med is not None
        skew_gap = ew_mean - med

        spy_ret: float | None = None
        if start_date in spy_map and end_date in spy_map and spy_map[start_date] > 0.0:
            spy_ret = (spy_map[end_date] / spy_map[start_date] - 1.0) * 100.0
        else:
            pass

        ew_rel = (ew_mean - spy_ret) if spy_ret is not None else None
        med_rel = (med - spy_ret) if spy_ret is not None else None

        summaries[key] = WindowReturnSummary(
            window_key=key,
            sessions=lookback,
            start_date=start_date,
            end_date=end_date,
            ew_mean_pct=round(ew_mean, 4),
            median_pct=round(med, 4),
            ew_mean_rel_pct=round(ew_rel, 4) if ew_rel is not None else None,
            median_rel_pct=round(med_rel, 4) if med_rel is not None else None,
            skew_gap_pp=round(skew_gap, 4),
            valid_count=len(vals),
            configured_count=len(configured),
            excluded_symbols=excluded,
        )
    return summaries


def compute_basket_breadth(
    member_bars: Mapping[str, Sequence[Bar]],
    *,
    as_of: str | None = None,
    target_day: str | None = None,
) -> BasketBreadth:
    """Count aligned basket members closing above bounded-warmup `EMA20` and `SMA50`."""
    cutoff = (
        target_day[:10] if target_day is not None else (as_of[:10] if as_of is not None else None)
    )
    configured = sorted(member_bars.keys())
    sliced = {sym: _slice_bars_le(member_bars[sym], cutoff) for sym in configured}

    if target_day is not None:
        resolved_day: str | None = target_day[:10]
    else:
        latest_dates = [bars[-1].date[:10] for bars in sliced.values() if bars]
        resolved_day = max(latest_dates) if latest_dates else None

    ema20_above = 0
    ema20_total = 0
    sma50_above = 0
    sma50_total = 0

    for sym in configured:
        bars = sliced[sym]
        if not bars or resolved_day is None or bars[-1].date[:10] != resolved_day:
            continue
        else:
            pass
        closes: list[float] = []
        valid_tail = True
        for bar in bars[-EMA20_WARMUP_BARS:]:
            c = _finite_pos(bar.close)
            if c is None:
                valid_tail = False
                break
            else:
                closes.append(c)
        if not valid_tail or not closes:
            continue
        else:
            pass
        last_close = closes[-1]
        if len(closes) >= EMA20_WINDOW:
            ema20_val = ema(closes, EMA20_WINDOW)[-1]
            ema20_total += 1
            if last_close > ema20_val:
                ema20_above += 1
            else:
                pass
        else:
            pass
        if len(closes) >= SMA50_WINDOW:
            sma50_val = math.fsum(closes[-SMA50_WINDOW:]) / SMA50_WINDOW
            sma50_total += 1
            if last_close > sma50_val:
                sma50_above += 1
            else:
                pass
        else:
            pass

    ema20_pct = round(100.0 * ema20_above / ema20_total, 2) if ema20_total > 0 else None
    sma50_pct = round(100.0 * sma50_above / sma50_total, 2) if sma50_total > 0 else None
    return BasketBreadth(
        as_of=resolved_day,
        ema20_above=ema20_above,
        ema20_total=ema20_total,
        ema20_pct=ema20_pct,
        sma50_above=sma50_above,
        sma50_total=sma50_total,
        sma50_pct=sma50_pct,
    )


def _trailing_weekly_ew_sigma(
    close_maps: Mapping[str, Mapping[str, float]],
    configured: Sequence[str],
    cal: Sequence[str],
    *,
    step: int = 5,
    lookback_weeks: int = HYPE_VOL_LOOKBACK_WEEKS,
    min_weeks: int = HYPE_VOL_MIN_WEEKS,
) -> tuple[float | None, int]:
    """Sample stdev (`ddof=1`, in %) of strictly prior non-overlapping 5-session EW returns.

    Excludes the current evaluation week (`cal[-1 - step] -> cal[-1]`) so an extreme current-week
    speculative spike cannot inflate its own volatility gate `sigma_w`.
    """
    weekly_rets: list[float] = []
    end_idx = len(cal) - 1 - step
    for _ in range(lookback_weeks):
        start_idx = end_idx - step
        if start_idx < 0:
            break
        else:
            pass
        rets_map, _ = _window_member_returns(close_maps, configured, cal[start_idx], cal[end_idx])
        if rets_map:
            weekly_rets.append(math.fsum(rets_map.values()) / len(rets_map))
        else:
            pass
        end_idx = start_idx

    obs = len(weekly_rets)
    if obs < min_weeks or obs < 2:
        return None, obs
    else:
        pass
    mean_r = math.fsum(weekly_rets) / obs
    var_r = math.fsum((r - mean_r) ** 2 for r in weekly_rets) / (obs - 1)
    sigma = math.sqrt(max(0.0, var_r))
    if math.isfinite(sigma) and sigma > 0.0:
        return sigma, obs
    else:
        return None, obs


def evaluate_hype_warning(
    *,
    classified_count: int,
    spec_count: int,
    hype_share_1w: float | None,
    skew_gap_1w: float | None,
    hype_materiality_passed: bool | None,
    w1_median: float | None = None,
    w1_ew: float | None = None,
) -> tuple[bool, bool]:
    """Return `(is_local_hype, is_high_beta_theme)` with tightened anti-noise thresholds."""
    is_high_beta_theme = (
        classified_count >= HIGH_BETA_THEME_MIN_MEMBERS
        and (spec_count / classified_count) >= HIGH_BETA_THEME_SPEC_SHARE_MIN
    )
    narrow_breadth_distortion = (
        w1_median is not None and w1_ew is not None and w1_ew > 0.0 and w1_median < 0.5 * w1_ew
    )
    is_local_hype = (
        classified_count >= HYPE_MIN_MEMBERS
        and spec_count >= 1
        and (spec_count / classified_count) < HYPE_SPEC_COUNT_SHARE_MAX
        and hype_share_1w is not None
        and hype_share_1w >= HYPE_GAIN_SHARE_MIN
        and skew_gap_1w is not None
        and skew_gap_1w >= HYPE_SKEW_GAP_MIN
        and (hype_materiality_passed is True or narrow_breadth_distortion)
    )
    return is_local_hype, is_high_beta_theme


def compute_basket_diagnostics(
    member_bars: Mapping[str, Sequence[Bar]],
    tiers_by_symbol: Mapping[str, str],
    *,
    spy_bars: Sequence[Bar] | None = None,
    sessions: Sequence[str] | None = None,
    as_of: str | None = None,
    periods: Mapping[str, int] = WINDOW_PERIODS,
    hype_vol_min_weeks: int = HYPE_VOL_MIN_WEEKS,
) -> BasketDiagnostics:
    """Compute cross-sectional returns, skew gap, bounded hype share, spec spread, and breadth."""
    cutoff = as_of[:10] if as_of is not None else None
    configured = sorted(member_bars.keys())
    close_maps = {sym: _close_map(member_bars[sym], cutoff) for sym in configured}
    spy_map = _close_map(spy_bars, cutoff) if spy_bars is not None else {}

    if sessions is not None:
        cal = sorted(
            dict.fromkeys(
                d[:10] for d in sessions if len(d) >= 10 and (cutoff is None or d[:10] <= cutoff)
            )
        )
    elif spy_map:
        cal = sorted(spy_map.keys())
    else:
        all_dates: set[str] = set()
        for cmap in close_maps.values():
            all_dates.update(cmap.keys())
        cal = sorted(all_dates)

    resolved_as_of = cal[-1] if cal else None
    windows = cross_sectional_median_returns(
        member_bars,
        spy_bars=spy_bars,
        sessions=cal,
        as_of=cutoff,
        periods=periods,
    )
    w1 = windows.get("1w")
    w1m = windows.get("1m")
    skew_gap_1w = w1.skew_gap_pp if w1 is not None else None
    skew_gap_1m = w1m.skew_gap_pp if w1m is not None else None

    hype_share_1w: float | None = None
    hype_share_signed_1w: float | None = None
    spec_spread_1w: float | None = None
    spec_count = 0
    non_spec_count = 0
    classified_count = 0

    if w1 is not None and w1.start_date is not None and w1.end_date is not None:
        rets_1w, _ = _window_member_returns(close_maps, configured, w1.start_date, w1.end_date)
        spec_rets: list[float] = []
        non_spec_rets: list[float] = []
        all_classified_rets: list[float] = []
        for sym, ret in rets_1w.items():
            tier = tiers_by_symbol.get(sym, "unknown")
            if tier == "speculative":
                spec_rets.append(ret)
                all_classified_rets.append(ret)
            elif tier in {"leader", "core_mid"}:
                non_spec_rets.append(ret)
                all_classified_rets.append(ret)
            else:
                pass
        spec_count = len(spec_rets)
        non_spec_count = len(non_spec_rets)
        classified_count = len(all_classified_rets)

        if classified_count > 0:
            pos_all = math.fsum(max(r, 0.0) for r in all_classified_rets)
            pos_spec = math.fsum(max(r, 0.0) for r in spec_rets)
            if pos_all > 0.0:
                hype_share_1w = round(pos_spec / pos_all, 4)
            else:
                pass

            sum_all = math.fsum(all_classified_rets)
            sum_spec = math.fsum(spec_rets)
            if sum_all > 0.0:
                hype_share_signed_1w = round(sum_spec / sum_all, 4)
            else:
                pass
        else:
            pass

        if spec_count > 0 and non_spec_count > 0:
            spec_mean = math.fsum(spec_rets) / spec_count
            non_spec_mean = math.fsum(non_spec_rets) / non_spec_count
            spec_spread_1w = round(spec_mean - non_spec_mean, 4)
        else:
            pass
    else:
        pass

    sigma_w, vol_obs = _trailing_weekly_ew_sigma(
        close_maps,
        configured,
        cal,
        min_weeks=hype_vol_min_weeks,
    )
    hype_materiality_passed: bool | None = None
    if sigma_w is not None and w1 is not None and w1.ew_mean_pct is not None:
        hype_materiality_passed = w1.ew_mean_pct >= HYPE_VOL_SIGMA_MULT * sigma_w
    else:
        pass

    is_local_hype, is_high_beta_theme = evaluate_hype_warning(
        classified_count=classified_count,
        spec_count=spec_count,
        hype_share_1w=hype_share_1w,
        skew_gap_1w=skew_gap_1w,
        hype_materiality_passed=hype_materiality_passed,
        w1_median=w1.median_pct if w1 is not None else None,
        w1_ew=w1.ew_mean_pct if w1 is not None else None,
    )

    breadth = compute_basket_breadth(
        member_bars,
        as_of=cutoff,
        target_day=resolved_as_of,
    )

    return BasketDiagnostics(
        version=BASKET_VERSION,
        as_of=resolved_as_of,
        windows=windows,
        skew_gap_1w=skew_gap_1w,
        skew_gap_1m=skew_gap_1m,
        hype_share_1w=hype_share_1w,
        hype_share_signed_1w=hype_share_signed_1w,
        hype_vol_sigma_1w=round(sigma_w, 4) if sigma_w is not None else None,
        hype_vol_obs=vol_obs,
        hype_materiality_passed=hype_materiality_passed,
        is_local_hype=is_local_hype,
        spec_spread_1w=spec_spread_1w,
        spec_count=spec_count,
        non_spec_count=non_spec_count,
        breadth=breadth,
        is_high_beta_theme=is_high_beta_theme,
    )
