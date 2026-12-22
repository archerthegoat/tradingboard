"""Pure-domain causal sector rotation & pullback scanner (`tb.rotation_pullbacks/1`).

Implements TradingBoard v3.5 strictly as pure, deterministic, zero-I/O Python (stdlib only; zero
`pandas`/`numpy`/RNG/network/DB):

1. **Layer 1 (`evaluate_layer1_sectors`)**:
   - Causal weekly JdK-shape RRG (`causal_weekly_rrg`): truncates daily bars to `<= as_of` and
     aggregates ALL Monday-start weeks via `to_weekly(bars_le, causal_now)` WITHOUT filtering
     `w.complete`, so a mid-week `as_of` forms a causal partial week without peeking to Friday.
   - Anti-fake-strength gates: coverage (`>= 0.70`, status != `"unavailable"`), anti-single-stock
     hijack (`is_local_hype == False` and `hype_share_1w < 0.35`; `None` allowed only for official
     ETFs flagged `"hype_unverified"`, baskets excluded `"hype_unverified_basket"`), and internal
     EMA20 breadth (`>= 40%` improving, `>= 50%` persistent leader).
   - Mutually exclusive buckets (`persistent_leader` priority over `improving_rotation` with
     `improving_to_leading` / `lagging_to_improving` subtypes) and transparent tuple sorting.
2. **Layer 2 (`scan_layer2_pullbacks`)**:
   - Complements `resilience-v1` (SPX pullback window) by measuring each constituent's pullback
     from its own 20-day high `H20` in `Wilder ATR(20)` units and proximity to `EMA20` / `SMA50`.
   - Deduplicates across target sectors (`themes` preferred over `xl`, then weight desc), preserving
     `matched_sectors[]` and `primary_sector`.
   - Routes strictly into five disjoint channels: `candidates[]` (`leader`/`core_mid` only),
     `overextended_leaders[]`, `speculative_watchlist[]` (`tier == "speculative"` physically
     isolated), and `excluded_candidates[]` (`trend_broken`, `deep_breakdown`, `event_gap`,
     `heavy_distribution`, `pullback_outside_window`, `no_anchor_touch`, `tier_unknown`, etc.).
   - Transparent 6-tuple deterministic sort (zero black-box scoring weights).

Zero personal positions, weights, cash, watchlists, or budgets are accepted or emitted.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from app.domain.bars import DAILY_BAR_FINAL, NEW_YORK, Bar, ema, to_weekly
from app.domain.resilience import ConstituentResilience, wilder_atr20
from app.domain.rrg import Quadrant, RrgPoint, quadrant, rrg

SCANNER_VERSION = "rotation-pullbacks-v1"
ALLOWED_GROUPS: tuple[str, ...] = ("themes", "xl")

# Layer 1 thresholds (Spec §2).
MIN_BAR_COVERAGE_RATIO = 0.70
MAX_HYPE_SHARE_1W = 0.35
MIN_BREADTH_IMPROVING = 40.0
MIN_BREADTH_LEADER = 50.0
MIN_LEADER_STREAK_WEEKS = 2
LAGGING_LOOKBACK_WEEKS = 4
IMPROVING_TO_LEADING_MIN_RATIO = 98.5
IMPROVING_MIN_MOMENTUM = 100.5
STRETCH_EXT50_WARN_RANK = 85.0
STRETCH_EXT200_WARN_RANK = 85.0
STRETCH_SIGMA200_WARN_RANK = 90.0
FLOW_CONFIRMED_REGIMES: frozenset[str] = frozenset({"sustained_inflow", "short_bounce"})

# Layer 2 thresholds (Spec §3).
MIN_ADV20_USD = 50_000_000.0
MIN_STOCK_BARS = 60
MAX_BAR_LAG_CALENDAR_DAYS = 7
ADV20_BARS = 20
H20_BARS = 20
EMA20_BARS = 20
EMA20_WARMUP_BARS = 200
SMA50_BARS = 50
SMA50_SLOPE_SHIFT = 10
SMA200_BARS = 200
TREND_SMA50_FLOOR = 0.98
PULLBACK_PCT_MIN = -12.0
PULLBACK_PCT_MAX = -2.5
PULLBACK_ATR_MIN = -2.5
PULLBACK_ATR_MAX = -0.6
DEEP_BREAKDOWN_PCT = -15.0
DEEP_BREAKDOWN_ATR = -2.5
EMA20_DIST_PCT_MIN = -3.0
EMA20_DIST_PCT_MAX = 4.5
EMA20_DIST_ATR_MIN = -1.0
EMA20_DIST_ATR_MAX = 1.2
SMA50_DIST_PCT_MIN = -1.5
SMA50_DIST_PCT_MAX = 3.5
EVENT_GAP_LOOKBACK = 10
EVENT_GAP_THRESHOLD = 0.15
PULLBACK_VOL_RECENT = 3
PULLBACK_VOL_BASE = 20
DRY_UP_RVOL_MAX = 1.05
HEAVY_DISTRIBUTION_PCT_DV = -1.5
OUTFLOW_WARNING_PCT_DV = -0.5
INFLOW_PCT_DV = 0.5
HIGHER_LOW_TOUCH_TOL = 1.015

RotationBucket = Literal["persistent_leader", "improving_rotation"]
RotationSubtype = Literal["persistent_leader", "lagging_to_improving", "improving_to_leading"]
SectorExcludeReason = Literal[
    "group_excluded",
    "coverage_unavailable",
    "coverage_insufficient",
    "local_hype",
    "hype_share_high",
    "hype_unverified_basket",
    "rrg_insufficient_history",
    "not_in_rotation_bucket",
    "breadth_weak",
]
PullbackAnchor = Literal["ema20", "sma50", "both"]
VolumeContraction = Literal["dry_up", "elevated", "unavailable"]
FlowStatus = Literal["inflow", "neutral", "outflow_warning"]
StabilizationHint = Literal[
    "reclaimed_ema20",
    "inside_day_tight",
    "higher_low_touch",
    "still_pulling_back",
]
CandidateExcludeReason = Literal[
    "non_us_listed",
    "insufficient_bars",
    "stale_bars",
    "invalid_ohlc_or_atr",
    "low_liquidity",
    "tier_unknown",
    "event_gap",
    "trend_broken",
    "deep_breakdown",
    "heavy_distribution",
    "pullback_outside_window",
    "no_anchor_touch",
]


@dataclass(frozen=True, slots=True)
class SectorInput:
    symbol: str
    label: str
    group: str
    bars: Sequence[Bar]
    is_custom_basket: bool
    coverage_status: str = "complete"
    bar_coverage_ratio: float | None = None
    is_local_hype: bool | None = None
    hype_share_1w: float | None = None
    breadth_ema20_pct: float | None = None
    large_net_5d: float | None = None
    large_net_pct_dv: float | None = None
    flow_regime: str = "unavailable"
    ext50_pct_rank: float | None = None
    ext200_pct_rank: float | None = None
    sigma_200d_pct_rank: float | None = None


@dataclass(frozen=True, slots=True)
class TargetSectorResult:
    symbol: str
    label: str
    group: str
    rotation_bucket: RotationBucket
    rotation_subtype: RotationSubtype
    leader_streak_weeks: int
    ratio: float
    momentum: float
    quadrant: Quadrant
    breadth_ema20_pct: float
    hype_share_1w: float | None
    flow_confirmed: bool
    large_net_pct_dv: float | None
    stretch_warning: bool
    flags: tuple[str, ...]
    as_of_week: str


@dataclass(frozen=True, slots=True)
class ExcludedSectorResult:
    symbol: str
    label: str
    group: str
    exclude_reason: SectorExcludeReason
    quadrant: Quadrant | None
    leader_streak_weeks: int
    ratio: float | None
    momentum: float | None
    breadth_ema20_pct: float | None
    hype_share_1w: float | None
    bar_coverage_ratio: float | None
    is_local_hype: bool | None


@dataclass(frozen=True, slots=True)
class Layer1Result:
    target_sectors: tuple[TargetSectorResult, ...]
    excluded_sectors: tuple[ExcludedSectorResult, ...]


@dataclass(frozen=True, slots=True)
class SectorMembership:
    sector_symbol: str
    group: str
    weight: float | None
    flow_confirmed: bool
    sector_bars: Sequence[Bar]


@dataclass(frozen=True, slots=True)
class ConstituentInput:
    symbol: str
    name: str | None
    us_listed: bool
    bars: Sequence[Bar]
    memberships: Sequence[SectorMembership]
    tier: str = "unknown"
    scale: str | None = None
    adv20: float | None = None
    large_net_pct_dv: float | None = None
    event_gap_flag_10d: bool = False
    resilience: ConstituentResilience | None = None


@dataclass(frozen=True, slots=True)
class PullbackCandidate:
    symbol: str
    name: str | None
    primary_sector: str
    matched_sectors: tuple[str, ...]
    tier: str
    scale: str | None
    close: float
    ema20_price: float
    sma50_price: float
    sma200_price: float | None
    pullback_pct_from_20d_high: float
    pullback_atr: float
    dist_ema20_pct: float
    dist_ema20_atr: float
    dist_sma50_pct: float
    pullback_anchor: PullbackAnchor | None
    pullback_rvol: float | None
    volume_contraction: VolumeContraction
    flow_status: FlowStatus
    large_net_pct_dv: float | None
    stabilization_hint: StabilizationHint
    rel_1m: float | None
    rel_vs_sector_1m: float | None
    d_atr: float | None
    rr: float | None
    resilience_status: str
    sma200_unavailable: bool
    sector_flow_confirmed: bool


@dataclass(frozen=True, slots=True)
class ExcludedCandidate:
    symbol: str
    name: str | None
    primary_sector: str
    matched_sectors: tuple[str, ...]
    tier: str
    exclude_reason: CandidateExcludeReason
    close: float | None
    pullback_pct_from_20d_high: float | None
    pullback_atr: float | None
    dist_ema20_pct: float | None
    large_net_pct_dv: float | None


@dataclass(frozen=True, slots=True)
class Layer2Result:
    candidates: tuple[PullbackCandidate, ...]
    overextended_leaders: tuple[PullbackCandidate, ...]
    speculative_watchlist: tuple[PullbackCandidate, ...]
    excluded_candidates: tuple[ExcludedCandidate, ...]


def _finite(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    else:
        pass
    val = float(raw)
    if math.isfinite(val):
        return val
    else:
        return None


def _finite_pos(raw: object) -> float | None:
    val = _finite(raw)
    if val is not None and val > 0.0:
        return val
    else:
        return None


def _norm_round(raw: float | None, digits: int = 2) -> float | None:
    if raw is None or not math.isfinite(raw):
        return None
    else:
        pass
    val = round(raw, digits)
    if val == 0.0:
        return 0.0
    else:
        return val


def _slice_bars_le(bars: Sequence[Bar], as_of: str | None) -> list[Bar]:
    """Chronologically sort, deduplicate by ISO day (keeping last), and truncate `<= as_of`."""
    if not bars:
        return []
    else:
        pass
    by_day: dict[str, Bar] = {}
    for bar in sorted(bars, key=lambda b: b.date):
        by_day[bar.date[:10]] = bar
    ordered = [by_day[d] for d in sorted(by_day)]
    if as_of is None:
        return ordered
    else:
        pass
    cutoff = as_of[:10]
    dates = [b.date[:10] for b in ordered]
    pos = bisect_right(dates, cutoff)
    return ordered[:pos]


def causal_weekly_rrg(
    symbol_bars: Sequence[Bar],
    spy_bars: Sequence[Bar],
    as_of: str,
) -> list[RrgPoint]:
    """Compute weekly JdK-shape RRG strictly from bars `<= as_of`, including partial weeks.

    Never filters `WeekBar.complete` so Wednesday `as_of` aggregates Mon..Wed causally instead of
    dropping the active week or peeking forward to Friday close.
    """
    cutoff = as_of[:10]
    sym_le = [b for b in _slice_bars_le(symbol_bars, cutoff) if _finite_pos(b.close) is not None]
    spy_le = [b for b in _slice_bars_le(spy_bars, cutoff) if _finite_pos(b.close) is not None]
    if not sym_le or not spy_le:
        return []
    else:
        pass
    causal_now = datetime.combine(date.fromisoformat(cutoff), DAILY_BAR_FINAL, tzinfo=NEW_YORK)
    sym_weeks = to_weekly(sym_le, causal_now)
    spy_weeks = to_weekly(spy_le, causal_now)
    sym_series = [(w.week_start, w.close) for w in sym_weeks]
    spy_series = [(w.week_start, w.close) for w in spy_weeks]
    return rrg(sym_series, spy_series)


def _trailing_leader_streak(points: Sequence[RrgPoint]) -> int:
    streak = 0
    for pt in reversed(points):
        if quadrant(pt) == "领先":
            streak += 1
        else:
            break
    return streak


def _stretch_warning(inp: SectorInput) -> bool:
    ext50 = _finite(inp.ext50_pct_rank)
    ext200 = _finite(inp.ext200_pct_rank)
    sig200 = _finite(inp.sigma_200d_pct_rank)
    return (
        (ext50 is not None and ext50 >= STRETCH_EXT50_WARN_RANK)
        or (ext200 is not None and ext200 >= STRETCH_EXT200_WARN_RANK)
        or (sig200 is not None and sig200 >= STRETCH_SIGMA200_WARN_RANK)
    )


def _is_flow_confirmed(inp: SectorInput) -> bool:
    net_5d = _finite(inp.large_net_5d)
    return (net_5d is not None and net_5d > 0.0) or (inp.flow_regime in FLOW_CONFIRMED_REGIMES)


def _classify_rotation_bucket(
    points: Sequence[RrgPoint],
    streak: int,
) -> tuple[RotationBucket, RotationSubtype] | None:
    if not points:
        return None
    else:
        pass
    latest = points[-1]
    latest_q = quadrant(latest)
    prev = points[-2] if len(points) >= 2 else None
    prev_q = quadrant(prev) if prev is not None else None

    if latest_q == "领先" and streak >= MIN_LEADER_STREAK_WEEKS:
        return "persistent_leader", "persistent_leader"
    elif latest_q == "领先" and streak == 1 and prev_q == "改善":
        return "improving_rotation", "improving_to_leading"
    elif latest_q == "改善":
        if latest.ratio >= IMPROVING_TO_LEADING_MIN_RATIO and (
            latest.momentum >= IMPROVING_MIN_MOMENTUM
        ):
            return "improving_rotation", "improving_to_leading"
        else:
            pass
        prior_window = points[-(LAGGING_LOOKBACK_WEEKS + 1) : -1]
        was_lagging = any(quadrant(p) == "落后" for p in prior_window)
        ratio_rising = prev is not None and latest.ratio > prev.ratio
        mom_strong = latest.momentum >= IMPROVING_MIN_MOMENTUM
        if was_lagging and (ratio_rising or mom_strong):
            return "improving_rotation", "lagging_to_improving"
        else:
            return None
    else:
        return None


def _excluded_sector(
    inp: SectorInput,
    reason: SectorExcludeReason,
    *,
    quad: Quadrant | None = None,
    streak: int = 0,
    latest: RrgPoint | None = None,
) -> ExcludedSectorResult:
    return ExcludedSectorResult(
        symbol=inp.symbol,
        label=inp.label,
        group=inp.group,
        exclude_reason=reason,
        quadrant=quad,
        leader_streak_weeks=streak,
        ratio=_norm_round(latest.ratio, 2) if latest is not None else None,
        momentum=_norm_round(latest.momentum, 2) if latest is not None else None,
        breadth_ema20_pct=_norm_round(_finite(inp.breadth_ema20_pct), 2),
        hype_share_1w=_norm_round(_finite(inp.hype_share_1w), 4),
        bar_coverage_ratio=_norm_round(_finite(inp.bar_coverage_ratio), 4),
        is_local_hype=inp.is_local_hype,
    )


def evaluate_layer1_sectors(
    sector_inputs: Sequence[SectorInput],
    spy_bars: Sequence[Bar],
    as_of: str,
    *,
    allowed_groups: Sequence[str] = ALLOWED_GROUPS,
) -> Layer1Result:
    """Filter public `themes` / `xl` sectors with causal weekly RRG and anti-fake-strength gates."""
    allowed = frozenset(g for g in allowed_groups if g in ALLOWED_GROUPS)
    targets: list[TargetSectorResult] = []
    excluded: list[ExcludedSectorResult] = []

    for inp in sector_inputs:
        if inp.group not in allowed:
            excluded.append(_excluded_sector(inp, "group_excluded"))
            continue
        else:
            pass

        points = causal_weekly_rrg(inp.bars, spy_bars, as_of)
        latest = points[-1] if points else None
        quad = quadrant(latest) if latest is not None else None
        streak = _trailing_leader_streak(points) if points else 0

        cov = _finite(inp.bar_coverage_ratio)
        if inp.coverage_status == "unavailable":
            excluded.append(
                _excluded_sector(
                    inp, "coverage_unavailable", quad=quad, streak=streak, latest=latest
                )
            )
            continue
        elif cov is None or cov < MIN_BAR_COVERAGE_RATIO:
            excluded.append(
                _excluded_sector(
                    inp, "coverage_insufficient", quad=quad, streak=streak, latest=latest
                )
            )
            continue
        else:
            pass

        flags: list[str] = []
        hype = _finite(inp.hype_share_1w)
        if inp.is_local_hype is True:
            excluded.append(
                _excluded_sector(inp, "local_hype", quad=quad, streak=streak, latest=latest)
            )
            continue
        elif hype is None:
            if inp.is_custom_basket:
                excluded.append(
                    _excluded_sector(
                        inp, "hype_unverified_basket", quad=quad, streak=streak, latest=latest
                    )
                )
                continue
            else:
                flags.append("hype_unverified")
        elif hype >= MAX_HYPE_SHARE_1W:
            excluded.append(
                _excluded_sector(inp, "hype_share_high", quad=quad, streak=streak, latest=latest)
            )
            continue
        else:
            pass

        if latest is None or quad is None:
            excluded.append(
                _excluded_sector(inp, "rrg_insufficient_history", quad=None, streak=0, latest=None)
            )
            continue
        else:
            pass

        bucket_pair = _classify_rotation_bucket(points, streak)
        if bucket_pair is None:
            excluded.append(
                _excluded_sector(
                    inp, "not_in_rotation_bucket", quad=quad, streak=streak, latest=latest
                )
            )
            continue
        else:
            bucket, subtype = bucket_pair

        breadth = _finite(inp.breadth_ema20_pct)
        min_breadth = MIN_BREADTH_LEADER if bucket == "persistent_leader" else MIN_BREADTH_IMPROVING
        if breadth is None or breadth < min_breadth:
            excluded.append(
                _excluded_sector(inp, "breadth_weak", quad=quad, streak=streak, latest=latest)
            )
            continue
        else:
            pass

        stretch_warn = _stretch_warning(inp) if bucket == "persistent_leader" else False
        if stretch_warn:
            flags.append("stretch_warning")
        else:
            pass

        flow_ok = _is_flow_confirmed(inp)
        targets.append(
            TargetSectorResult(
                symbol=inp.symbol,
                label=inp.label,
                group=inp.group,
                rotation_bucket=bucket,
                rotation_subtype=subtype,
                leader_streak_weeks=streak,
                ratio=_norm_round(latest.ratio, 2) or 0.0,
                momentum=_norm_round(latest.momentum, 2) or 0.0,
                quadrant=quad,
                breadth_ema20_pct=_norm_round(breadth, 2) or 0.0,
                hype_share_1w=_norm_round(hype, 4),
                flow_confirmed=flow_ok,
                large_net_pct_dv=_norm_round(_finite(inp.large_net_pct_dv), 4),
                stretch_warning=stretch_warn,
                flags=tuple(flags),
                as_of_week=latest.date,
            )
        )

    targets.sort(
        key=lambda t: (
            0 if t.flow_confirmed else 1,
            0 if t.rotation_bucket == "persistent_leader" else 1,
            -t.momentum,
            -t.breadth_ema20_pct,
            -(t.large_net_pct_dv if t.large_net_pct_dv is not None else -math.inf),
            t.symbol,
        )
    )
    excluded.sort(key=lambda e: (e.group, e.symbol))
    return Layer1Result(target_sectors=tuple(targets), excluded_sectors=tuple(excluded))


def _relative_pct_points(
    series_bars: Sequence[Bar],
    bench_bars: Sequence[Bar],
    observations: int,
) -> float | None:
    """Return `pct_change(series, obs) - pct_change(bench, obs)` in percentage points."""
    if len(series_bars) <= observations or len(bench_bars) <= observations:
        return None
    else:
        pass
    s_now = _finite_pos(series_bars[-1].close)
    s_prev = _finite_pos(series_bars[-1 - observations].close)
    b_now = _finite_pos(bench_bars[-1].close)
    b_prev = _finite_pos(bench_bars[-1 - observations].close)
    if s_now is None or s_prev is None or b_now is None or b_prev is None:
        return None
    else:
        pass
    return ((s_now / s_prev) - (b_now / b_prev)) * 100.0


def _compute_adv20(bars: Sequence[Bar]) -> float | None:
    if len(bars) < ADV20_BARS:
        return None
    else:
        pass
    dvs: list[float] = []
    for bar in bars[-ADV20_BARS:]:
        c = _finite_pos(bar.close)
        v = _finite(bar.volume)
        if c is None or v is None or v < 0.0:
            return None
        else:
            dvs.append(c * v)
    return math.fsum(dvs) / ADV20_BARS


def _compute_pullback_rvol(bars: Sequence[Bar]) -> tuple[float | None, VolumeContraction]:
    if len(bars) < PULLBACK_VOL_BASE:
        return None, "unavailable"
    else:
        pass
    recent_vols = [_finite(b.volume) for b in bars[-PULLBACK_VOL_RECENT:]]
    base_vols = [_finite(b.volume) for b in bars[-PULLBACK_VOL_BASE:]]
    if any(v is None or v < 0.0 for v in recent_vols) or any(
        v is None or v < 0.0 for v in base_vols
    ):
        return None, "unavailable"
    else:
        pass
    base_mean = math.fsum(v for v in base_vols if v is not None) / PULLBACK_VOL_BASE
    if base_mean <= 0.0:
        return None, "unavailable"
    else:
        pass
    recent_mean = math.fsum(v for v in recent_vols if v is not None) / PULLBACK_VOL_RECENT
    ratio = recent_mean / base_mean
    if not math.isfinite(ratio):
        return None, "unavailable"
    elif ratio <= DRY_UP_RVOL_MAX:
        return ratio, "dry_up"
    else:
        return ratio, "elevated"


def _detect_event_gap_10d(bars: Sequence[Bar], external_flag: bool) -> bool:
    if external_flag:
        return True
    else:
        pass
    n = len(bars)
    start = max(1, n - EVENT_GAP_LOOKBACK)
    for idx in range(start, n):
        prev_c = _finite_pos(bars[idx - 1].close)
        cur_c = _finite_pos(bars[idx].close)
        if prev_c is None or cur_c is None:
            continue
        else:
            pass
        close_move = abs(cur_c / prev_c - 1.0)
        cur_o = _finite_pos(bars[idx].open)
        day_move = close_move if cur_o is None else max(abs(cur_o / prev_c - 1.0), close_move)
        if math.isfinite(day_move) and day_move >= EVENT_GAP_THRESHOLD:
            return True
        else:
            pass
    return False


def _flow_status_from_pct_dv(pct_dv: float | None) -> FlowStatus:
    if pct_dv is None:
        return "neutral"
    elif pct_dv >= INFLOW_PCT_DV:
        return "inflow"
    elif pct_dv < OUTFLOW_WARNING_PCT_DV:
        return "outflow_warning"
    else:
        return "neutral"


def _stabilization_hint(
    bars: Sequence[Bar],
    ema20_now: float,
    ema20_prev: float,
    sma50_now: float,
    atr20_abs: float,
) -> StabilizationHint:
    cur = bars[-1]
    prev = bars[-2]
    if prev.close < ema20_prev and cur.close >= ema20_now:
        return "reclaimed_ema20"
    elif cur.high <= prev.high and cur.low >= prev.low and (cur.high - cur.low) <= atr20_abs:
        return "inside_day_tight"
    elif (
        cur.low > prev.low
        and cur.close > cur.low
        and (
            cur.low <= ema20_now * HIGHER_LOW_TOUCH_TOL
            or cur.low <= sma50_now * HIGHER_LOW_TOUCH_TOL
        )
    ):
        return "higher_low_touch"
    else:
        return "still_pulling_back"


def _order_memberships(memberships: Sequence[SectorMembership]) -> list[SectorMembership]:
    """Order target sector memberships so `themes` beats `xl`, then weight descending."""
    ordered = sorted(
        memberships,
        key=lambda m: (
            0 if m.group == "themes" else 1,
            -(_finite(m.weight) if _finite(m.weight) is not None else -1.0),
            m.sector_symbol,
        ),
    )
    seen: set[str] = set()
    unique: list[SectorMembership] = []
    for item in ordered:
        if item.sector_symbol in seen:
            continue
        else:
            seen.add(item.sector_symbol)
            unique.append(item)
    return unique


def _has_valid_ohlc(bar: Bar) -> bool:
    h = _finite_pos(bar.high)
    lo = _finite_pos(bar.low)
    c = _finite_pos(bar.close)
    return h is not None and lo is not None and c is not None and h >= lo


def _excluded_candidate(
    inp: ConstituentInput,
    primary_sector: str,
    matched_sectors: tuple[str, ...],
    reason: CandidateExcludeReason,
    *,
    close: float | None = None,
    pullback_pct: float | None = None,
    pullback_atr: float | None = None,
    dist_ema20_pct: float | None = None,
    large_net_pct_dv: float | None = None,
) -> ExcludedCandidate:
    return ExcludedCandidate(
        symbol=inp.symbol,
        name=inp.name,
        primary_sector=primary_sector,
        matched_sectors=matched_sectors,
        tier=inp.tier,
        exclude_reason=reason,
        close=_norm_round(close, 2),
        pullback_pct_from_20d_high=_norm_round(pullback_pct, 2),
        pullback_atr=_norm_round(pullback_atr, 2),
        dist_ema20_pct=_norm_round(dist_ema20_pct, 2),
        large_net_pct_dv=_norm_round(large_net_pct_dv, 4),
    )


def scan_layer2_pullbacks(
    constituents: Sequence[ConstituentInput],
    spy_bars: Sequence[Bar],
    as_of: str,
    *,
    include_overextended: bool = True,
    limit: int = 25,
) -> Layer2Result:
    """Scan deduplicated constituents from target sectors for healthy independent pullbacks."""
    cutoff = as_of[:10]
    spy_le = [b for b in _slice_bars_le(spy_bars, cutoff) if _finite_pos(b.close) is not None]
    candidates: list[PullbackCandidate] = []
    overextended: list[PullbackCandidate] = []
    speculative: list[PullbackCandidate] = []
    excluded: list[ExcludedCandidate] = []

    seen_symbols: set[str] = set()
    for inp in constituents:
        if inp.symbol in seen_symbols:
            continue
        else:
            seen_symbols.add(inp.symbol)

        ordered_mems = _order_memberships(inp.memberships)
        if not ordered_mems:
            continue
        else:
            pass
        primary = ordered_mems[0]
        primary_sector = primary.sector_symbol
        matched_sectors = tuple(m.sector_symbol for m in ordered_mems)
        sector_flow_confirmed = any(m.flow_confirmed for m in ordered_mems)

        if not inp.us_listed:
            excluded.append(
                _excluded_candidate(inp, primary_sector, matched_sectors, "non_us_listed")
            )
            continue
        else:
            pass

        bars_le = [b for b in _slice_bars_le(inp.bars, cutoff) if _has_valid_ohlc(b)]
        if len(bars_le) < MIN_STOCK_BARS:
            excluded.append(
                _excluded_candidate(inp, primary_sector, matched_sectors, "insufficient_bars")
            )
            continue
        else:
            pass

        last_bar_lag = (date.fromisoformat(cutoff) - date.fromisoformat(bars_le[-1].date[:10])).days
        if last_bar_lag > MAX_BAR_LAG_CALENDAR_DAYS:
            excluded.append(
                _excluded_candidate(
                    inp,
                    primary_sector,
                    matched_sectors,
                    "stale_bars",
                    close=bars_le[-1].close,
                )
            )
            continue
        else:
            pass

        adv20 = _finite(inp.adv20)
        if adv20 is None:
            adv20 = _compute_adv20(bars_le)
        else:
            pass
        if adv20 is None or adv20 < MIN_ADV20_USD:
            excluded.append(
                _excluded_candidate(
                    inp,
                    primary_sector,
                    matched_sectors,
                    "low_liquidity",
                    close=bars_le[-1].close,
                )
            )
            continue
        else:
            pass

        atr_pair = wilder_atr20(bars_le)
        if atr_pair is None:
            excluded.append(
                _excluded_candidate(
                    inp,
                    primary_sector,
                    matched_sectors,
                    "invalid_ohlc_or_atr",
                    close=bars_le[-1].close,
                )
            )
            continue
        else:
            atr20_abs, _ = atr_pair

        closes = [b.close for b in bars_le]
        ema_seed_start = max(0, len(closes) - (EMA20_WARMUP_BARS + EMA20_BARS + 2))
        ema_vals = ema(closes[ema_seed_start:], EMA20_BARS)
        ema20_now = ema_vals[-1]
        ema20_prev = ema_vals[-2]
        sma50_now = math.fsum(closes[-SMA50_BARS:]) / SMA50_BARS
        sma50_prev10 = (
            math.fsum(closes[-(SMA50_BARS + SMA50_SLOPE_SHIFT) : -SMA50_SLOPE_SHIFT]) / SMA50_BARS
        )
        sma50_slope_10d = (sma50_now / sma50_prev10 - 1.0) * 100.0 if sma50_prev10 > 0.0 else 0.0
        if len(closes) >= SMA200_BARS:
            sma200_now: float | None = math.fsum(closes[-SMA200_BARS:]) / SMA200_BARS
            sma200_unavail = False
        else:
            sma200_now = None
            sma200_unavail = True

        close = closes[-1]
        h20 = max(b.high for b in bars_le[-H20_BARS:])
        pullback_pct = (close / h20 - 1.0) * 100.0
        pullback_atr = (close - h20) / atr20_abs
        dist_ema20_pct = (close / ema20_now - 1.0) * 100.0
        dist_ema20_atr = (close - ema20_now) / atr20_abs
        dist_sma50_pct = (close / sma50_now - 1.0) * 100.0

        sector_bars_le = [
            b
            for b in _slice_bars_le(primary.sector_bars, cutoff)
            if _finite_pos(b.close) is not None
        ]
        rel_1m = _relative_pct_points(bars_le, spy_le, 21)
        rel_vs_sector_1m = _relative_pct_points(bars_le, sector_bars_le, 21)

        pullback_rvol, vol_contraction = _compute_pullback_rvol(bars_le)
        pct_dv = _finite(inp.large_net_pct_dv)
        flow_status = _flow_status_from_pct_dv(pct_dv)
        hint = _stabilization_hint(bars_le, ema20_now, ema20_prev, sma50_now, atr20_abs)

        near_ema20 = (
            EMA20_DIST_PCT_MIN <= dist_ema20_pct <= EMA20_DIST_PCT_MAX
            or EMA20_DIST_ATR_MIN <= dist_ema20_atr <= EMA20_DIST_ATR_MAX
        )
        near_sma50 = SMA50_DIST_PCT_MIN <= dist_sma50_pct <= SMA50_DIST_PCT_MAX
        if near_ema20 and near_sma50:
            anchor: PullbackAnchor | None = "both"
        elif near_ema20:
            anchor = "ema20"
        elif near_sma50:
            anchor = "sma50"
        else:
            anchor = None

        res = inp.resilience
        record = PullbackCandidate(
            symbol=inp.symbol,
            name=inp.name,
            primary_sector=primary_sector,
            matched_sectors=matched_sectors,
            tier=inp.tier,
            scale=inp.scale,
            close=_norm_round(close, 2) or 0.0,
            ema20_price=_norm_round(ema20_now, 2) or 0.0,
            sma50_price=_norm_round(sma50_now, 2) or 0.0,
            sma200_price=_norm_round(sma200_now, 2),
            pullback_pct_from_20d_high=_norm_round(pullback_pct, 2) or 0.0,
            pullback_atr=_norm_round(pullback_atr, 2) or 0.0,
            dist_ema20_pct=_norm_round(dist_ema20_pct, 2) or 0.0,
            dist_ema20_atr=_norm_round(dist_ema20_atr, 2) or 0.0,
            dist_sma50_pct=_norm_round(dist_sma50_pct, 2) or 0.0,
            pullback_anchor=anchor,
            pullback_rvol=_norm_round(pullback_rvol, 2),
            volume_contraction=vol_contraction,
            flow_status=flow_status,
            large_net_pct_dv=_norm_round(pct_dv, 4),
            stabilization_hint=hint,
            rel_1m=_norm_round(rel_1m, 2),
            rel_vs_sector_1m=_norm_round(rel_vs_sector_1m, 2),
            d_atr=_norm_round(res.d_atr, 4) if res is not None else None,
            rr=_norm_round(res.rr, 4) if res is not None else None,
            resilience_status=res.resilience_status if res is not None else "inactive",
            sma200_unavailable=sma200_unavail,
            sector_flow_confirmed=sector_flow_confirmed,
        )

        # Physical isolation: speculative names never enter `candidates` or `overextended_leaders`.
        if inp.tier == "speculative":
            speculative.append(record)
            continue
        elif inp.tier not in ("leader", "core_mid"):
            excluded.append(
                _excluded_candidate(
                    inp,
                    primary_sector,
                    matched_sectors,
                    "tier_unknown",
                    close=close,
                    pullback_pct=pullback_pct,
                    pullback_atr=pullback_atr,
                    dist_ema20_pct=dist_ema20_pct,
                    large_net_pct_dv=pct_dv,
                )
            )
            continue
        else:
            pass

        if _detect_event_gap_10d(bars_le, inp.event_gap_flag_10d) or (
            inp.resilience is not None and inp.resilience.event_gap_flag
        ):
            excluded.append(
                _excluded_candidate(
                    inp,
                    primary_sector,
                    matched_sectors,
                    "event_gap",
                    close=close,
                    pullback_pct=pullback_pct,
                    pullback_atr=pullback_atr,
                    dist_ema20_pct=dist_ema20_pct,
                    large_net_pct_dv=pct_dv,
                )
            )
            continue
        else:
            pass

        trend_price_ok = close >= sma50_now or (
            close >= TREND_SMA50_FLOOR * sma50_now and sma50_slope_10d >= 0.0
        )
        trend_rel_ok = (rel_1m is not None and rel_1m > 0.0) or (
            rel_vs_sector_1m is not None and rel_vs_sector_1m >= 0.0
        )
        if not (trend_price_ok and trend_rel_ok):
            excluded.append(
                _excluded_candidate(
                    inp,
                    primary_sector,
                    matched_sectors,
                    "trend_broken",
                    close=close,
                    pullback_pct=pullback_pct,
                    pullback_atr=pullback_atr,
                    dist_ema20_pct=dist_ema20_pct,
                    large_net_pct_dv=pct_dv,
                )
            )
            continue
        else:
            pass

        if pullback_atr < DEEP_BREAKDOWN_ATR or pullback_pct < DEEP_BREAKDOWN_PCT:
            excluded.append(
                _excluded_candidate(
                    inp,
                    primary_sector,
                    matched_sectors,
                    "deep_breakdown",
                    close=close,
                    pullback_pct=pullback_pct,
                    pullback_atr=pullback_atr,
                    dist_ema20_pct=dist_ema20_pct,
                    large_net_pct_dv=pct_dv,
                )
            )
            continue
        else:
            pass

        if pullback_pct > PULLBACK_PCT_MAX or dist_ema20_pct > EMA20_DIST_PCT_MAX:
            if include_overextended:
                overextended.append(record)
            else:
                pass
            continue
        else:
            pass

        if pct_dv is not None and pct_dv < HEAVY_DISTRIBUTION_PCT_DV:
            excluded.append(
                _excluded_candidate(
                    inp,
                    primary_sector,
                    matched_sectors,
                    "heavy_distribution",
                    close=close,
                    pullback_pct=pullback_pct,
                    pullback_atr=pullback_atr,
                    dist_ema20_pct=dist_ema20_pct,
                    large_net_pct_dv=pct_dv,
                )
            )
            continue
        else:
            pass

        in_pullback = (
            PULLBACK_PCT_MIN <= pullback_pct <= PULLBACK_PCT_MAX
            and PULLBACK_ATR_MIN <= pullback_atr <= PULLBACK_ATR_MAX
        )
        if not in_pullback:
            excluded.append(
                _excluded_candidate(
                    inp,
                    primary_sector,
                    matched_sectors,
                    "pullback_outside_window",
                    close=close,
                    pullback_pct=pullback_pct,
                    pullback_atr=pullback_atr,
                    dist_ema20_pct=dist_ema20_pct,
                    large_net_pct_dv=pct_dv,
                )
            )
            continue
        else:
            pass

        if anchor is None:
            excluded.append(
                _excluded_candidate(
                    inp,
                    primary_sector,
                    matched_sectors,
                    "no_anchor_touch",
                    close=close,
                    pullback_pct=pullback_pct,
                    pullback_atr=pullback_atr,
                    dist_ema20_pct=dist_ema20_pct,
                    large_net_pct_dv=pct_dv,
                )
            )
            continue
        else:
            pass

        candidates.append(record)

    candidates.sort(
        key=lambda c: (
            0 if c.sector_flow_confirmed else 1,
            0 if c.tier == "leader" else 1,
            0 if c.flow_status != "outflow_warning" else 1,
            0 if c.volume_contraction == "dry_up" else 1,
            abs(c.dist_ema20_atr),
            -(c.rel_vs_sector_1m if c.rel_vs_sector_1m is not None else -math.inf),
            c.symbol,
        )
    )
    overextended.sort(key=lambda c: (-c.dist_ema20_pct, c.symbol))
    speculative.sort(key=lambda c: (-c.pullback_pct_from_20d_high, c.symbol))
    excluded.sort(key=lambda e: (e.exclude_reason, e.primary_sector, e.symbol))

    eff_limit = max(1, limit)
    return Layer2Result(
        candidates=tuple(candidates[:eff_limit]),
        overextended_leaders=tuple(overextended[:eff_limit]),
        speculative_watchlist=tuple(speculative[:eff_limit]),
        excluded_candidates=tuple(excluded),
    )
