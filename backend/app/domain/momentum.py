"""Momentum scanner v4: mid-term swing quality momentum (63/126/252 log-OLS slope * R^2 /
sqrt(downside_vol)), winsorized & re-standardized cross-sectional Z-score, Stage-2 trend state,
Top-20 persistence, and Top-10 featured pullback picks. Pure functions, zero I/O, point-in-time."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Literal

import numpy as np

from app.domain.bars import Bar, ema
from app.domain.market import Series, rolling_excess
from app.domain.momentum_tags import (
    STRONG_QUADRANTS,
    SectorStrength,
    SymbolTags,
    assign_tags,
    build_universe,
    classify_strong_group,
)
from app.domain.sectors import relative_volume

__all__ = [
    "ADR_WINDOW",
    "ALIGNMENT_LOOKBACK_DAYS",
    "ANN_VOL_WINDOW",
    "ATR_PERIOD",
    "ATR_WARMUP_BARS",
    "DEFAULT_PARAMS",
    "GAP_LOOKBACK_WINDOW",
    "MAX_ANN_VOL_UPPER",
    "MAX_ATR_PCT_UPPER",
    "MAX_DELTA_LOOKBACK_SESSIONS",
    "MAX_GAP_PCT_UPPER",
    "MAX_GROSS_MARGIN_UPPER",
    "MAX_MIN_ADR20_PCT",
    "MAX_REVENUE_YOY_UPPER",
    "MAX_TTM_PE_UPPER",
    "MIN_ALIGNMENT_COVERAGE",
    "MIN_ANN_VOL_LOWER",
    "MIN_GROSS_MARGIN_LOWER",
    "MIN_MARKET_CAP_FLOOR",
    "MIN_REVENUE_YOY_LOWER",
    "MOMENTUM_VERSION",
    "SCREENER_VERSION",
    "STRONG_QUADRANTS",
    "VALID_SECTOR_SCOPES",
    "VOL_FLOOR",
    "WINSOR_PCT",
    "AlignmentResolution",
    "Candidate",
    "EarningsStatus",
    "ScanCoverage",
    "ScanParams",
    "ScanResult",
    "SectorScope",
    "SectorStrength",
    "SymbolTags",
    "TrendState",
    "V4CoreResult",
    "WeeklyStatus",
    "adr20_pct",
    "ann_vol_63d",
    "assign_tags",
    "atr14_pct",
    "build_universe",
    "classify_strong_group",
    "downside_volatility",
    "log_slope_r2",
    "max_single_day_gap_pct",
    "resolve_aligned_as_of",
    "scan",
    "scan_v4_core",
    "swing_quality_factor",
    "validate_params",
]

MOMENTUM_VERSION = "v4"
SCREENER_VERSION = "v5"
EarningsStatus = Literal["clear", "blackout", "unknown"]
SectorScope = Literal["all", "strong_xl", "strong_themes", "strong_any"]
TrendState = Literal["多头", "震荡", "破位"]
WeeklyStatus = Literal["new_entrant", "sustained_leader"]
VALID_SECTOR_SCOPES = frozenset({"all", "strong_xl", "strong_themes", "strong_any"})
TRADING_DAYS_PER_YEAR = 252.0
SQRT_252 = math.sqrt(TRADING_DAYS_PER_YEAR)
Z_CLIP = 3.0
VOL_FLOOR = 0.12
WINSOR_PCT = 0.01
MIN_REQUIRED_BARS = 253
MIN_ALIGNMENT_COVERAGE = 0.80
ALIGNMENT_LOOKBACK_DAYS = 10
EMA50_SLOPE_LOOKBACK = 20
MA200_WINDOW = 200
HORIZONS = (63, 126, 252)
ADR_WINDOW = 20
ATR_PERIOD = 14
# 10x Wilder period + 1 initial close -> 140 TRs; seed weight decays to (13/14)^126 ~= 9e-5.
ATR_WARMUP_BARS = 141
MAX_MIN_ADR20_PCT = 50.0
ANN_VOL_WINDOW = 63
GAP_LOOKBACK_WINDOW = 126
MIN_ANN_VOL_LOWER = 1.0
MAX_ANN_VOL_UPPER = 500.0
MAX_GAP_PCT_UPPER = 200.0
MAX_ATR_PCT_UPPER = 50.0
MIN_MARKET_CAP_FLOOR = 1_000_000.0
MAX_MARKET_CAP_UPPER = 1e14
MAX_TTM_REVENUE_UPPER = 1e13
MIN_REVENUE_YOY_LOWER = -100.0
MAX_REVENUE_YOY_UPPER = 1000.0
MIN_GROSS_MARGIN_LOWER = -100.0
MAX_GROSS_MARGIN_UPPER = 100.0
MAX_TTM_PE_UPPER = 1000.0
MAX_DELTA_LOOKBACK_SESSIONS = 60


@dataclass(frozen=True, slots=True)
class ScanParams:
    min_bars: int = MIN_REQUIRED_BARS
    strong_xl_top_k: int = 3
    strong_theme_top_k: int = 3
    strong_sector_min_rel_1m: float = 0.0
    w_63: float = 0.30
    w_126: float = 0.40
    w_252: float = 0.30
    sector_scope: SectorScope = "all"
    only_pullback: bool = False
    top_n: int = 20
    streak_top_n: int = 20
    streak_window: int = 20
    pick_top_pool: int = 10
    pick_count: int = 2
    min_rel_1m: float = 0.0
    high_window: int = 20
    min_pullback_pct: float = 2.0
    max_pullback_pct: float = 10.0
    max_ema_gap_pct: float = 3.5
    max_pullback_rvol: float = 1.05
    require_volume_contraction: bool = True
    min_price: float = 10.0
    min_avg_dollar_volume: float = 20_000_000.0
    earnings_blackout_days: int = 14
    min_adr20_pct: float = 0.0
    min_market_cap: float | None = None
    max_ann_vol: float | None = None
    max_single_day_gap_pct: float | None = None
    max_atr_pct: float | None = None
    min_ttm_revenue: float | None = None
    require_positive_ocf: bool = False
    require_positive_net_income: bool = False
    min_revenue_yoy_pct: float | None = None
    min_gross_margin_pct: float | None = None
    max_ttm_pe: float | None = None
    exclude_sectors: tuple[str, ...] = ()
    exclude_subindustries: tuple[str, ...] = ()
    per_sector_cap: int | None = None
    delta_lookback_sessions: int = 5
    with_valuation_brief: bool = False


DEFAULT_PARAMS = ScanParams()


@dataclass(frozen=True, slots=True)
class Candidate:
    symbol: str
    as_of: str
    rank: int
    close: float
    primary_sector: str | None
    sector_rank: int | None
    sector_total: int | None
    theme_tags: tuple[str, ...]
    strong_xl: str | None
    strong_themes: tuple[str, ...]
    strong_sectors: tuple[str, ...]
    in_strong_xl: bool
    in_strong_theme: bool
    in_strong_sector: bool
    trend_state: TrendState
    ema10: float
    ema20: float
    ema50: float
    ma200: float
    rel_1m: float | None
    rel_3m: float | None
    pullback_pct: float
    ema_gap_pct: float
    rvol_5d: float | None
    avg_dollar_volume_20d: float | None
    next_earnings: str | None
    days_to_earnings: int | None
    earnings_status: EarningsStatus
    z_63d: float | None
    z_126d: float | None
    z_252d: float | None
    r2_126d: float | None
    downside_vol: float | None
    z_composite: float
    momentum_rank_pct: float
    score: float
    rank_change_1d: int | None
    rank_change_5d: int | None
    streak_days: int
    days_in_top_20d: int
    is_new_entry: bool
    pullback_ready: bool
    pullback_reasons: tuple[str, ...]
    is_featured: bool
    featured_rank: int | None
    featured_reason: str | None
    adr20_pct: float | None = None
    atr14_pct: float | None = None
    ann_vol_63d: float | None = None
    max_single_day_gap_126d: float | None = None
    market_cap: float | None = None
    mcap_source: str | None = None
    ttm_revenue: float | None = None
    ttm_net_income: float | None = None
    ttm_ocf: float | None = None
    revenue_yoy_pct: float | None = None
    gross_margin_pct: float | None = None
    net_margin_pct: float | None = None
    ttm_pe: float | None = None
    ttm_ps: float | None = None
    ttm_fcf_yield_pct: float | None = None
    subindustry: str | None = None
    final_rank: int | None = None
    weekly_status: WeeklyStatus | None = None
    prior_rank: int | None = None


@dataclass(frozen=True, slots=True)
class ScanCoverage:
    universe_count: int
    evaluated_count: int
    insufficient_history_count: int
    tagged_count: int
    untagged_count: int
    pullback_ready_count: int
    strong_xl_count: int
    strong_theme_count: int
    uptrend_count: int
    broken_count: int
    new_entry_count: int
    featured_pick_count: int
    excluded_by_market_cap: int = 0
    excluded_by_vol_or_gap: int = 0
    excluded_by_fundamental: int = 0
    excluded_by_missing_data: int = 0
    excluded_by_sector_or_subindustry: int = 0
    excluded_by_sector_cap: int = 0
    survivorship_bias_disclosed: bool = True


@dataclass(frozen=True, slots=True)
class AlignmentResolution:
    as_of: str | None
    spy_latest: str | None
    aligned_count: int
    universe_count: int
    fell_back: bool
    warning: str | None


@dataclass(frozen=True, slots=True)
class ScanResult:
    version: str
    as_of: str | None
    strong_xl: tuple[str, ...]
    strong_themes: tuple[str, ...]
    featured_picks: tuple[Candidate, ...]
    streak_window_days: int
    candidates: tuple[Candidate, ...]
    coverage: ScanCoverage
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Prepared:
    symbol: str
    tags: SymbolTags
    close: float
    trend_state: TrendState
    ema10: float
    ema20: float
    ema50: float
    ma200: float
    rel_1m: float | None
    rel_3m: float | None
    pullback_pct: float
    ema_gap_pct: float
    rvol_5d: float | None
    avg_dv: float
    next_earnings: str | None
    days_to_earnings: int | None
    earnings_status: EarningsStatus
    pullback_ready: bool
    pullback_reasons: tuple[str, ...]
    q_63d: float | None
    q_126d: float | None
    q_252d: float | None
    r2_126d: float | None
    downside_vol: float
    adr20_pct: float | None
    atr14_pct: float | None
    ann_vol_63d: float | None
    max_single_day_gap_126d: float | None


@dataclass(frozen=True, slots=True)
class V4CoreResult:
    """Full unscoped v4 scoring snapshot reused by `scan()` and `domain.screener`."""

    alignment: AlignmentResolution
    effective_as_of: str | None
    bench_filtered: tuple[Bar, ...]
    all_ranked: tuple[Candidate, ...]
    featured_picks: tuple[Candidate, ...]
    ranks_by_date: dict[str, dict[str, int]]
    fast_by_symbol: dict[str, "_FastSeries"]
    checked_bars_by_symbol: dict[str, list[Bar]]
    trail_dates: tuple[str, ...]
    evaluated_count: int
    insufficient_history_count: int
    tagged_count: int
    untagged_count: int
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _FastSeries:
    """NumPy prefix-sum representation of checked bars <= as_of for O(1) historical v4 scoring."""

    date_to_idx: dict[str, int]
    closes: np.ndarray
    highs: np.ndarray
    pref_y: np.ndarray
    pref_y2: np.ndarray
    pref_iy: np.ndarray
    pref_neg_r2: np.ndarray
    pref_bad_close: np.ndarray
    pref_bad_high: np.ndarray
    pref_novol: np.ndarray
    pref_dv: np.ndarray


def _is_finite_real(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _is_strict_int(val: object) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def validate_params(params: ScanParams) -> None:
    floats = (
        params.strong_sector_min_rel_1m,
        params.w_63,
        params.w_126,
        params.w_252,
        params.min_rel_1m,
        params.min_pullback_pct,
        params.max_pullback_pct,
        params.max_ema_gap_pct,
        params.max_pullback_rvol,
        params.min_price,
        params.min_avg_dollar_volume,
        params.min_adr20_pct,
    )
    if not all(_is_finite_real(val) for val in floats):
        raise ValueError("numeric scan parameters must be finite")
    else:
        pass
    if params.w_63 < 0 or params.w_126 < 0 or params.w_252 < 0:
        raise ValueError("horizon weights must be non-negative")
    else:
        pass
    if params.w_63 + params.w_126 + params.w_252 <= 0:
        raise ValueError("sum of horizon weights must be positive")
    else:
        pass
    if params.sector_scope not in VALID_SECTOR_SCOPES:
        raise ValueError(f"invalid sector_scope: {params.sector_scope!r}")
    else:
        pass
    if params.strong_xl_top_k <= 0 or params.strong_theme_top_k <= 0:
        raise ValueError("strong_xl_top_k and strong_theme_top_k must be positive")
    else:
        pass
    if params.top_n < 0:
        raise ValueError("top_n must be non-negative")
    else:
        pass
    if params.streak_top_n <= 0 or params.streak_window <= 0:
        raise ValueError("streak_top_n and streak_window must be positive")
    else:
        pass
    if params.pick_top_pool <= 0 or params.pick_count < 0:
        raise ValueError("pick_top_pool must be positive and pick_count non-negative")
    else:
        pass
    if params.min_bars <= 0 or params.high_window <= 0:
        raise ValueError("min_bars and high_window must be positive")
    else:
        pass
    if params.min_pullback_pct < 0 or params.max_pullback_pct < params.min_pullback_pct:
        raise ValueError("pullback bounds are invalid")
    else:
        pass
    if params.max_ema_gap_pct < 0 or params.earnings_blackout_days < 0:
        raise ValueError("ema gap and earnings blackout must be non-negative")
    else:
        pass
    if params.min_price < 0 or params.min_avg_dollar_volume < 0 or params.max_pullback_rvol <= 0:
        raise ValueError("price, liquidity, and rvol bounds are invalid")
    else:
        pass
    if params.min_adr20_pct < 0.0 or params.min_adr20_pct > MAX_MIN_ADR20_PCT:
        raise ValueError(f"min_adr20_pct must be between 0 and {MAX_MIN_ADR20_PCT:g}")
    else:
        pass
    if params.min_market_cap is not None:
        if (
            not _is_finite_real(params.min_market_cap)
            or params.min_market_cap < MIN_MARKET_CAP_FLOOR
            or params.min_market_cap > MAX_MARKET_CAP_UPPER
        ):
            raise ValueError(
                "min_market_cap 单位为美元（例如 10000000000 表示 $10B），"
                f"须位于 [{MIN_MARKET_CAP_FLOOR:g}, {MAX_MARKET_CAP_UPPER:g}]"
            )
        else:
            pass
    else:
        pass
    if params.max_ann_vol is not None:
        if (
            not _is_finite_real(params.max_ann_vol)
            or params.max_ann_vol <= MIN_ANN_VOL_LOWER
            or params.max_ann_vol > MAX_ANN_VOL_UPPER
        ):
            raise ValueError(
                "max_ann_vol 使用百分比口径（例如 55 表示 55%），"
                f"须位于 ({MIN_ANN_VOL_LOWER:g}, {MAX_ANN_VOL_UPPER:g}]"
            )
        else:
            pass
    else:
        pass
    if params.max_single_day_gap_pct is not None:
        if (
            not _is_finite_real(params.max_single_day_gap_pct)
            or params.max_single_day_gap_pct <= 0.0
            or params.max_single_day_gap_pct > MAX_GAP_PCT_UPPER
        ):
            raise ValueError(
                f"max_single_day_gap_pct 须位于 (0, {MAX_GAP_PCT_UPPER:g}]（百分比口径）"
            )
        else:
            pass
    else:
        pass
    if params.max_atr_pct is not None:
        if (
            not _is_finite_real(params.max_atr_pct)
            or params.max_atr_pct <= 0.0
            or params.max_atr_pct > MAX_ATR_PCT_UPPER
        ):
            raise ValueError(f"max_atr_pct 须位于 (0, {MAX_ATR_PCT_UPPER:g}]（百分比口径）")
        else:
            pass
    else:
        pass
    if params.min_ttm_revenue is not None:
        if (
            not _is_finite_real(params.min_ttm_revenue)
            or params.min_ttm_revenue < 0.0
            or params.min_ttm_revenue > MAX_TTM_REVENUE_UPPER
        ):
            raise ValueError(f"min_ttm_revenue 单位为美元，须位于 [0, {MAX_TTM_REVENUE_UPPER:g}]")
        else:
            pass
    else:
        pass
    if not isinstance(params.require_positive_ocf, bool):
        raise ValueError("require_positive_ocf must be a boolean")
    else:
        pass
    if not isinstance(params.require_positive_net_income, bool):
        raise ValueError("require_positive_net_income must be a boolean")
    else:
        pass
    if params.min_revenue_yoy_pct is not None:
        if (
            not _is_finite_real(params.min_revenue_yoy_pct)
            or params.min_revenue_yoy_pct < MIN_REVENUE_YOY_LOWER
            or params.min_revenue_yoy_pct > MAX_REVENUE_YOY_UPPER
        ):
            raise ValueError(
                f"min_revenue_yoy_pct 须位于 [{MIN_REVENUE_YOY_LOWER:g}, {MAX_REVENUE_YOY_UPPER:g}]"
                "（百分比口径）"
            )
        else:
            pass
    else:
        pass
    if params.min_gross_margin_pct is not None:
        if (
            not _is_finite_real(params.min_gross_margin_pct)
            or params.min_gross_margin_pct < MIN_GROSS_MARGIN_LOWER
            or params.min_gross_margin_pct > MAX_GROSS_MARGIN_UPPER
        ):
            raise ValueError(
                f"min_gross_margin_pct 须位于 "
                f"[{MIN_GROSS_MARGIN_LOWER:g}, {MAX_GROSS_MARGIN_UPPER:g}]（百分比口径）"
            )
        else:
            pass
    else:
        pass
    if params.max_ttm_pe is not None:
        if (
            not _is_finite_real(params.max_ttm_pe)
            or params.max_ttm_pe <= 0.0
            or params.max_ttm_pe > MAX_TTM_PE_UPPER
        ):
            raise ValueError(f"max_ttm_pe 须位于 (0, {MAX_TTM_PE_UPPER:g}]")
        else:
            pass
    else:
        pass
    if not isinstance(params.with_valuation_brief, bool):
        raise ValueError("with_valuation_brief must be a boolean")
    else:
        pass
    if not isinstance(params.exclude_sectors, tuple) or any(
        not isinstance(item, str) or not item.strip() for item in params.exclude_sectors
    ):
        raise ValueError("exclude_sectors must be a tuple of non-empty strings")
    else:
        pass
    if not isinstance(params.exclude_subindustries, tuple) or any(
        not isinstance(item, str) or not item.strip() for item in params.exclude_subindustries
    ):
        raise ValueError("exclude_subindustries must be a tuple of non-empty strings")
    else:
        pass
    if params.per_sector_cap is not None:
        if not _is_strict_int(params.per_sector_cap) or params.per_sector_cap < 1:
            raise ValueError("per_sector_cap must be a positive integer")
        else:
            pass
    else:
        pass
    if (
        not _is_strict_int(params.delta_lookback_sessions)
        or params.delta_lookback_sessions < 1
        or params.delta_lookback_sessions > MAX_DELTA_LOOKBACK_SESSIONS
    ):
        raise ValueError(
            f"delta_lookback_sessions must be an integer in [1, {MAX_DELTA_LOOKBACK_SESSIONS}]"
        )
    else:
        pass


def log_slope_r2(closes: Sequence[float], window: int) -> tuple[float, float] | None:
    """Return `(annualized_log_slope, r2)` from OLS on `ln(close)` over trailing `window` bars.

    Returns `None` when history is insufficient, prices are non-positive/non-finite, or the
    window has effectively zero price variance (flat dead series).
    """
    if window < 3:
        raise ValueError("window must be at least 3")
    else:
        pass
    if len(closes) < window:
        return None
    else:
        pass
    seg = closes[-window:]
    if any(c <= 0.0 or not math.isfinite(c) for c in seg):
        return None
    else:
        pass
    anchor = math.log(seg[0])
    ys = [math.log(c) - anchor for c in seg]
    n = len(ys)
    xm = (n - 1) / 2.0
    ym = sum(ys) / n
    sxx = n * (n * n - 1) / 12.0
    sxy = sum((i - xm) * (y - ym) for i, y in enumerate(ys))
    syy = sum((y - ym) ** 2 for y in ys)
    if syy <= 1e-10:
        return None
    else:
        pass
    slope = sxy / sxx
    r2 = max(0.0, min(1.0, (sxy * sxy) / (sxx * syy)))
    return slope * TRADING_DAYS_PER_YEAR, r2


def downside_volatility(closes: Sequence[float], window: int) -> float | None:
    """Annualized downside semi-deviation of daily log returns over trailing `window` returns."""
    if window < 2:
        raise ValueError("window must be at least 2")
    else:
        pass
    if len(closes) < window + 1:
        return None
    else:
        pass
    seg = closes[-(window + 1) :]
    if any(c <= 0.0 or not math.isfinite(c) for c in seg):
        return None
    else:
        pass
    neg_sq = 0.0
    for i in range(1, len(seg)):
        lr = math.log(seg[i] / seg[i - 1])
        if lr < 0.0:
            neg_sq += lr * lr
        else:
            pass
    return math.sqrt(neg_sq / window) * SQRT_252


def swing_quality_factor(ann_log_slope: float, r2: float, unified_downside_vol: float) -> float:
    """Return `(ann_log_slope * r2) / sqrt(max(unified_downside_vol, VOL_FLOOR))`."""
    denom = math.sqrt(max(unified_downside_vol, VOL_FLOOR))
    return (ann_log_slope * r2) / denom


def adr20_pct(bars: Sequence[Bar], window: int = ADR_WINDOW) -> float | None:
    """Trailing average daily range `%`: `100 * (mean(high / low) - 1)` over last `window` bars.

    Split-invariant and strictly point-in-time on the provided truncated bars. Returns `None`
    when fewer than `window` bars exist or any bar in the trailing window has non-finite H/L,
    `low <= 0`, or inverted `high < low`.
    """
    if window < 1:
        raise ValueError("window must be at least 1")
    else:
        pass
    if len(bars) < window:
        return None
    else:
        pass
    recent = bars[-window:]
    ratios: list[float] = []
    for bar in recent:
        if (
            not math.isfinite(bar.high)
            or not math.isfinite(bar.low)
            or bar.low <= 0.0
            or bar.high < bar.low
        ):
            return None
        else:
            ratio = bar.high / bar.low
            if not math.isfinite(ratio):
                return None
            else:
                ratios.append(ratio)
    try:
        pct = (math.fsum(ratios) / window - 1.0) * 100.0
    except OverflowError:
        return None
    if not math.isfinite(pct):
        return None
    elif pct < 0.0:
        return 0.0
    else:
        return pct


def atr14_pct(
    bars: Sequence[Bar], period: int = ATR_PERIOD, warmup_bars: int = ATR_WARMUP_BARS
) -> float | None:
    """Wilder ATR divided by latest close (`%`) over a bounded trailing warmup window.

    Requires at least `period + 1` bars (15 for ATR14) to seed with the `period`-bar TR SMA.
    Uses at most `warmup_bars` trailing bars so results are bit-for-bit identical for any
    history >= `warmup_bars` and unaffected by stale bars older than the warmup window.
    Split-invariant and returns `None` if any bar in the used window has invalid H/L/C.
    """
    if period < 1:
        raise ValueError("period must be at least 1")
    else:
        pass
    if warmup_bars < period + 1:
        raise ValueError("warmup_bars must be at least period + 1")
    else:
        pass
    if len(bars) < period + 1:
        return None
    else:
        pass
    seg = bars[-warmup_bars:]
    for bar in seg:
        if (
            not math.isfinite(bar.high)
            or not math.isfinite(bar.low)
            or not math.isfinite(bar.close)
            or bar.low <= 0.0
            or bar.close <= 0.0
            or bar.high < bar.low
        ):
            return None
        else:
            pass
    trs: list[float] = []
    for i in range(1, len(seg)):
        prev_c = seg[i - 1].close
        cur = seg[i]
        tr = max(cur.high - cur.low, abs(cur.high - prev_c), abs(cur.low - prev_c))
        if not math.isfinite(tr):
            return None
        else:
            trs.append(tr)
    try:
        atr = math.fsum(trs[:period]) / period
        for tr in trs[period:]:
            atr = (atr * (period - 1) + tr) / period
        pct = (atr / seg[-1].close) * 100.0
    except OverflowError:
        return None
    if not math.isfinite(pct):
        return None
    elif pct < 0.0:
        return 0.0
    else:
        return pct


def ann_vol_63d(bars: Sequence[Bar], window: int = ANN_VOL_WINDOW) -> float | None:
    """Annualized realized volatility (`%`) from `window` trailing daily log returns (`ddof=1`).

    Split-invariant and strictly point-in-time on truncated `bars`. Requires `window + 1`
    valid positive finite closes; returns `None` otherwise (never zero-filled).
    """
    if window < 2:
        raise ValueError("window must be at least 2")
    else:
        pass
    if len(bars) < window + 1:
        return None
    else:
        pass
    seg = bars[-(window + 1) :]
    closes: list[float] = []
    for bar in seg:
        if not math.isfinite(bar.close) or bar.close <= 0.0:
            return None
        else:
            closes.append(bar.close)
    rets: list[float] = []
    for i in range(1, len(closes)):
        lr = math.log(closes[i] / closes[i - 1])
        if not math.isfinite(lr):
            return None
        else:
            rets.append(lr)
    mean = math.fsum(rets) / window
    sq_diff = math.fsum((r - mean) ** 2 for r in rets)
    if not math.isfinite(sq_diff):
        return None
    else:
        pass
    vol = math.sqrt(max(0.0, sq_diff) / (window - 1)) * SQRT_252 * 100.0
    if not math.isfinite(vol):
        return None
    else:
        return vol


def max_single_day_gap_pct(bars: Sequence[Bar], window: int = GAP_LOOKBACK_WINDOW) -> float | None:
    """Max overnight absolute gap `|open_t / close_{t-1} - 1| * 100` over trailing `window` days.

    Split-invariant when `open` and `close` share the same split-adjustment basis and strictly
    point-in-time on truncated `bars`. Requires at least `window + 1` valid bars; returns `None`
    if any bar in the trailing segment has non-finite OHLC, non-positive open/low/close, or
    inverted `high < low` (fail-closed).
    """
    if window < 1:
        raise ValueError("window must be at least 1")
    else:
        pass
    if len(bars) < window + 1:
        return None
    else:
        pass
    seg = bars[-(window + 1) :]
    for bar in seg:
        if (
            not math.isfinite(bar.open)
            or not math.isfinite(bar.high)
            or not math.isfinite(bar.low)
            or not math.isfinite(bar.close)
            or bar.open <= 0.0
            or bar.low <= 0.0
            or bar.close <= 0.0
            or bar.high < bar.low
        ):
            return None
        else:
            pass
    max_gap = 0.0
    for i in range(1, len(seg)):
        gap = abs(seg[i].open / seg[i - 1].close - 1.0) * 100.0
        if not math.isfinite(gap):
            return None
        else:
            pass
        if gap > max_gap:
            max_gap = gap
        else:
            pass
    return max_gap


def _build_fast_series(bars: Sequence[Bar]) -> _FastSeries:
    n = len(bars)
    date_to_idx = {bar.date: i for i, bar in enumerate(bars)}
    closes = np.fromiter((bar.close for bar in bars), dtype=np.float64, count=n)
    highs = np.fromiter((bar.high for bar in bars), dtype=np.float64, count=n)
    vols = np.fromiter(
        (math.nan if bar.volume is None else bar.volume for bar in bars),
        dtype=np.float64,
        count=n,
    )

    good_c = np.isfinite(closes) & (closes > 0.0)
    bad_c = (~good_c).astype(np.int64)
    bad_h = (~(np.isfinite(highs) & (highs > 0.0))).astype(np.int64)

    pref_bad_close = np.empty(n + 1, dtype=np.int64)
    pref_bad_close[0] = 0
    np.cumsum(bad_c, out=pref_bad_close[1:])

    pref_bad_high = np.empty(n + 1, dtype=np.int64)
    pref_bad_high[0] = 0
    np.cumsum(bad_h, out=pref_bad_high[1:])

    safe_c = np.where(good_c, closes, 1.0)
    log_c = np.where(good_c, np.log(safe_c), 0.0)
    anchor_val = float(log_c[int(np.argmax(good_c))]) if bool(np.any(good_c)) else 0.0
    y = np.where(good_c, log_c - anchor_val, 0.0)
    idx_f = np.arange(n, dtype=np.float64)

    pref_y = np.empty(n + 1, dtype=np.float64)
    pref_y[0] = 0.0
    np.cumsum(y, out=pref_y[1:])

    pref_y2 = np.empty(n + 1, dtype=np.float64)
    pref_y2[0] = 0.0
    np.cumsum(y * y, out=pref_y2[1:])

    pref_iy = np.empty(n + 1, dtype=np.float64)
    pref_iy[0] = 0.0
    np.cumsum(idx_f * y, out=pref_iy[1:])

    pref_neg_r2 = np.zeros(n + 1, dtype=np.float64)
    if n > 1:
        pair_ok = good_c[1:] & good_c[:-1]
        lr = np.where(pair_ok, np.log(safe_c[1:] / safe_c[:-1]), 0.0)
        neg = np.where(lr < 0.0, lr * lr, 0.0)
        np.cumsum(neg, out=pref_neg_r2[2:])
    else:
        pass

    good_vol = good_c & np.isfinite(vols) & (vols >= 0.0)
    pref_novol = np.empty(n + 1, dtype=np.int64)
    pref_novol[0] = 0
    np.cumsum((~good_vol).astype(np.int64), out=pref_novol[1:])

    dv = np.where(good_vol, safe_c * np.where(good_vol, vols, 0.0), 0.0)
    pref_dv = np.empty(n + 1, dtype=np.float64)
    pref_dv[0] = 0.0
    np.cumsum(dv, out=pref_dv[1:])

    return _FastSeries(
        date_to_idx=date_to_idx,
        closes=closes,
        highs=highs,
        pref_y=pref_y,
        pref_y2=pref_y2,
        pref_iy=pref_iy,
        pref_neg_r2=pref_neg_r2,
        pref_bad_close=pref_bad_close,
        pref_bad_high=pref_bad_high,
        pref_novol=pref_novol,
        pref_dv=pref_dv,
    )


def _fast_log_slope_r2(fs: _FastSeries, end_idx: int, window: int) -> tuple[float, float] | None:
    """O(1) equivalent of `log_slope_r2(closes[:end_idx + 1], window)`."""
    if end_idx + 1 < window:
        return None
    else:
        pass
    start_idx = end_idx - window + 1
    if int(fs.pref_bad_close[end_idx + 1]) - int(fs.pref_bad_close[start_idx]) > 0:
        return None
    else:
        pass
    sum_y = float(fs.pref_y[end_idx + 1] - fs.pref_y[start_idx])
    sum_y2 = float(fs.pref_y2[end_idx + 1] - fs.pref_y2[start_idx])
    sum_ky = float(fs.pref_iy[end_idx + 1] - fs.pref_iy[start_idx]) - start_idx * sum_y
    xm = (window - 1) / 2.0
    sxx = window * (window * window - 1) / 12.0
    sxy = sum_ky - xm * sum_y
    syy = sum_y2 - (sum_y * sum_y) / window
    if syy <= 1e-10:
        return None
    else:
        pass
    slope = sxy / sxx
    r2 = max(0.0, min(1.0, (sxy * sxy) / (sxx * syy)))
    return slope * TRADING_DAYS_PER_YEAR, r2


def _fast_downside_vol(fs: _FastSeries, end_idx: int, window: int) -> float | None:
    """O(1) equivalent of `downside_volatility(closes[:end_idx + 1], window)`."""
    if end_idx < window:
        return None
    else:
        pass
    start_idx = end_idx - window
    if int(fs.pref_bad_close[end_idx + 1]) - int(fs.pref_bad_close[start_idx]) > 0:
        return None
    else:
        pass
    neg_sq = float(fs.pref_neg_r2[end_idx + 1] - fs.pref_neg_r2[start_idx + 1])
    return math.sqrt(max(0.0, neg_sq) / window) * SQRT_252


def _cross_sectional_z(
    values: Mapping[str, float | None], *, winsor_pct: float = WINSOR_PCT
) -> dict[str, float | None]:
    """Symmetric tail winsorization followed by sample Z-score clipped to `[-Z_CLIP, +Z_CLIP]`."""
    valid = [(sym, val) for sym, val in values.items() if val is not None]
    out: dict[str, float | None] = {sym: None for sym in values}
    if not valid:
        return out
    else:
        pass
    if len(valid) == 1:
        out[valid[0][0]] = 0.0
        return out
    else:
        pass

    n = len(valid)
    k = int(n * winsor_pct) if winsor_pct > 0.0 else 0
    if k > 0 and 2 * k < n - 1:
        ordered = sorted(val for _, val in valid)
        lo = ordered[k]
        hi = ordered[n - 1 - k]
        clamped = [(sym, max(lo, min(hi, val))) for sym, val in valid]
    else:
        clamped = valid

    mean = sum(val for _, val in clamped) / n
    variance = sum((val - mean) ** 2 for _, val in clamped) / (n - 1)
    if variance <= 1e-24:
        for sym, _ in clamped:
            out[sym] = 0.0
        return out
    else:
        pass
    std = math.sqrt(variance)
    for sym, val in clamped:
        raw = (val - mean) / std
        out[sym] = max(-Z_CLIP, min(Z_CLIP, raw))
    return out


def _checked_bars(bars: Sequence[Bar], as_of: str | None, label: str) -> list[Bar]:
    # Fast single-pass verification for already strictly ascending bars (SQLite ORDER BY date).
    prev_d = ""
    strictly_asc = True
    out_fast: list[Bar] = []
    for bar in bars:
        d = bar.date
        if d <= prev_d:
            strictly_asc = False
            break
        else:
            prev_d = d
            if as_of is None or d <= as_of:
                out_fast.append(bar)
            else:
                pass
    if strictly_asc:
        return out_fast
    else:
        pass
    ordered = sorted(
        (bar for bar in bars if as_of is None or bar.date <= as_of), key=lambda b: b.date
    )
    seen: set[str] = set()
    for bar in ordered:
        if bar.date in seen:
            raise ValueError(f"duplicate bar date {bar.date} for {label}")
        else:
            seen.add(bar.date)
    return ordered


def _aligned_excess(
    series: Series,
    benchmark: Series,
    window: int,
    as_of: str,
    *,
    bench_map: Mapping[str, float] | None = None,
) -> float | None:
    if bench_map is not None:
        if not series or series[-1][0] != as_of:
            return None
        else:
            pass
        b_now = bench_map.get(as_of)
        if b_now is None or b_now == 0.0:
            return None
        else:
            pass
        # Walk backwards from `as_of` to find the `(window)`-th prior aligned bar in O(window).
        aligned_seen = 0
        a_now = series[-1][1]
        for idx in range(len(series) - 2, -1, -1):
            d_i, a_i = series[idx]
            b_i = bench_map.get(d_i)
            if b_i is not None:
                aligned_seen += 1
                if aligned_seen == window:
                    if a_i == 0.0 or b_i == 0.0:
                        return None
                    else:
                        return ((a_now / a_i - 1.0) - (b_now / b_i - 1.0)) * 100.0
                else:
                    pass
            else:
                pass
        return None
    else:
        points = rolling_excess(series, benchmark, window)
        if not points or points[-1][0] != as_of:
            return None
        else:
            return points[-1][1]


def _avg_dollar_volume(bars: Sequence[Bar], window: int = 20) -> float | None:
    if len(bars) < window:
        return None
    else:
        pass
    recent = bars[-window:]
    total = 0.0
    for bar in recent:
        if (
            bar.volume is None
            or not math.isfinite(bar.volume)
            or bar.volume < 0.0
            or not math.isfinite(bar.close)
            or bar.close <= 0.0
        ):
            return None
        else:
            total += bar.close * bar.volume
    return total / window


def _parse_iso_day(value: str, label: str) -> date:
    if len(value) != 10:
        raise ValueError(f"invalid ISO date {value!r} for {label}; expected YYYY-MM-DD")
    else:
        pass
    return date.fromisoformat(value)


def _evaluate_earnings(
    as_of: str,
    earnings_dates: Sequence[str],
    earnings_coverage: tuple[str, str] | None,
    blackout_days: int,
) -> tuple[str | None, int | None, EarningsStatus]:
    """Return (next_earnings, days_to_earnings, status) without fabricating clear coverage."""
    as_of_dt = _parse_iso_day(as_of, "as_of")
    blackout_end_dt = as_of_dt + timedelta(days=blackout_days)
    parsed = sorted(_parse_iso_day(day, "earnings_date") for day in earnings_dates)
    upcoming = [dt for dt in parsed if dt >= as_of_dt]
    next_dt = upcoming[0] if upcoming else None
    next_earn = next_dt.isoformat() if next_dt is not None else None
    days_to = (next_dt - as_of_dt).days if next_dt is not None else None
    if next_dt is not None and next_dt <= blackout_end_dt:
        return next_earn, days_to, "blackout"
    else:
        pass
    if earnings_coverage is None:
        return next_earn, days_to, "unknown"
    else:
        pass
    cov_start = _parse_iso_day(earnings_coverage[0], "earnings_coverage_start")
    cov_end = _parse_iso_day(earnings_coverage[1], "earnings_coverage_end")
    if cov_start > as_of_dt or cov_end < blackout_end_dt:
        return next_earn, days_to, "unknown"
    else:
        return next_earn, days_to, "clear"


def _trend_state(
    close: float, ema20: float, ema50: float, ema50_20d_ago: float, ma200: float
) -> TrendState:
    """Mid-term swing Stage-2 trend state: 多头 requires EMA alignment + MA200 + rising EMA50."""
    if (
        close > ema20
        and close > ema50
        and ema20 > ema50
        and close > ma200
        and ema50 >= ema50_20d_ago
    ):
        return "多头"
    elif close > ema50:
        return "震荡"
    else:
        return "破位"


def _prepare_symbol(
    symbol: str,
    usable: Sequence[Bar],
    benchmark: Series,
    tags: SymbolTags,
    as_of: str,
    earnings_dates: Sequence[str],
    earnings_coverage: tuple[str, str] | None,
    params: ScanParams,
    *,
    fs: _FastSeries | None = None,
    bench_map: Mapping[str, float] | None = None,
) -> tuple[_Prepared | None, str | None]:
    min_needed = max(params.min_bars, MIN_REQUIRED_BARS, params.high_window)
    n_u = len(usable)
    if n_u < min_needed:
        return None, "insufficient_history"
    else:
        pass
    if usable[-1].date != as_of:
        return None, "stale_bars"
    else:
        pass

    close = usable[-1].close
    if not math.isfinite(close) or close <= 0.0 or close < params.min_price:
        return None, "low_price"
    else:
        pass

    if fs is not None:
        if int(fs.pref_novol[n_u]) - int(fs.pref_novol[n_u - 20]) > 0:
            avg_dv: float | None = None
        else:
            avg_dv = float(fs.pref_dv[n_u] - fs.pref_dv[n_u - 20]) / 20.0
    else:
        avg_dv = _avg_dollar_volume(usable, 20)
    if avg_dv is None or not math.isfinite(avg_dv):
        return None, "missing_volume"
    else:
        pass
    if avg_dv < params.min_avg_dollar_volume:
        return None, "low_liquidity"
    else:
        pass

    closes_list = fs.closes.tolist() if fs is not None else [bar.close for bar in usable]
    ema10 = ema(closes_list, 10)[-1]
    ema20 = ema(closes_list, 20)[-1]
    ema50_series = ema(closes_list, 50)
    ema50 = ema50_series[-1]
    ema50_prev = ema50_series[-(EMA50_SLOPE_LOOKBACK + 1)]
    ma200 = (
        float(np.mean(fs.closes[-MA200_WINDOW:]))
        if fs is not None
        else sum(closes_list[-MA200_WINDOW:]) / MA200_WINDOW
    )
    if fs is not None:
        if int(fs.pref_bad_high[n_u]) - int(fs.pref_bad_high[n_u - params.high_window]) > 0:
            return None, "invalid_price"
        else:
            pass
        peak_high = float(np.max(fs.highs[-params.high_window :]))
    else:
        recent_highs = [bar.high for bar in usable[-params.high_window :]]
        if any(not math.isfinite(h) or h <= 0.0 for h in recent_highs):
            return None, "invalid_price"
        else:
            pass
        peak_high = max(recent_highs)
    if not all(
        math.isfinite(val) and val > 0.0
        for val in (ema10, ema20, ema50, ema50_prev, ma200, peak_high)
    ):
        return None, "invalid_price"
    else:
        pass

    if fs is not None:
        end_i = n_u - 1
        dv126 = _fast_downside_vol(fs, end_i, 126)
        dv252 = _fast_downside_vol(fs, end_i, 252)
    else:
        dv126 = downside_volatility(closes_list, 126)
        dv252 = downside_volatility(closes_list, 252)
    if dv126 is None or dv252 is None:
        return None, "invalid_price"
    else:
        pass
    dvol = max(dv126, dv252, VOL_FLOOR)

    if fs is not None:
        end_i = n_u - 1
        sr63 = _fast_log_slope_r2(fs, end_i, 63)
        sr126 = _fast_log_slope_r2(fs, end_i, 126)
        sr252 = _fast_log_slope_r2(fs, end_i, 252)
    else:
        sr63 = log_slope_r2(closes_list, 63)
        sr126 = log_slope_r2(closes_list, 126)
        sr252 = log_slope_r2(closes_list, 252)
    if sr63 is None or sr126 is None or sr252 is None:
        return None, "zero_volatility"
    else:
        pass

    q_63d = swing_quality_factor(sr63[0], sr63[1], dvol)
    q_126d = swing_quality_factor(sr126[0], sr126[1], dvol)
    q_252d = swing_quality_factor(sr252[0], sr252[1], dvol)

    series = [(bar.date, bar.close) for bar in usable]
    rel_1m = _aligned_excess(series, benchmark, 21, as_of, bench_map=bench_map)
    rel_3m = _aligned_excess(series, benchmark, 63, as_of, bench_map=bench_map)
    pullback_pct = (close / peak_high - 1.0) * 100.0
    ema_gap_pct = min(abs(close / ema10 - 1.0), abs(close / ema20 - 1.0)) * 100.0
    rvol_5d = relative_volume([bar.volume for bar in usable], days=5, base=20)
    sym_adr20_pct = adr20_pct(usable)
    sym_atr14_pct = atr14_pct(usable)
    sym_ann_vol_63d = ann_vol_63d(usable)
    sym_max_gap_126d = max_single_day_gap_pct(usable)
    next_earn, days_to_earn, earnings_status = _evaluate_earnings(
        as_of, earnings_dates, earnings_coverage, params.earnings_blackout_days
    )
    trend = _trend_state(close, ema20, ema50, ema50_prev, ma200)

    reasons: list[str] = []
    if trend != "多头":
        reasons.append("trend_failed")
    else:
        pass
    if rel_1m is None or rel_1m < params.min_rel_1m:
        reasons.append("weak_rs")
    else:
        pass
    if not (-params.max_pullback_pct <= pullback_pct <= -params.min_pullback_pct):
        reasons.append("pullback_out_of_range")
    else:
        pass
    if ema_gap_pct > params.max_ema_gap_pct:
        reasons.append("extended_from_ema")
    else:
        pass
    if params.require_volume_contraction:
        if rvol_5d is None:
            reasons.append("missing_volume")
        elif rvol_5d > params.max_pullback_rvol:
            reasons.append("volume_not_contracting")
        else:
            pass
    else:
        pass
    if earnings_status == "blackout":
        reasons.append("earnings_blackout")
    else:
        pass

    return (
        _Prepared(
            symbol=symbol,
            tags=tags,
            close=close,
            trend_state=trend,
            ema10=ema10,
            ema20=ema20,
            ema50=ema50,
            ma200=ma200,
            rel_1m=rel_1m,
            rel_3m=rel_3m,
            pullback_pct=pullback_pct,
            ema_gap_pct=ema_gap_pct,
            rvol_5d=rvol_5d,
            avg_dv=avg_dv,
            next_earnings=next_earn,
            days_to_earnings=days_to_earn,
            earnings_status=earnings_status,
            pullback_ready=len(reasons) == 0,
            pullback_reasons=tuple(reasons),
            q_63d=q_63d,
            q_126d=q_126d,
            q_252d=q_252d,
            r2_126d=sr126[1],
            downside_vol=max(dv126, dv252),
            adr20_pct=sym_adr20_pct,
            atr14_pct=sym_atr14_pct,
            ann_vol_63d=sym_ann_vol_63d,
            max_single_day_gap_126d=sym_max_gap_126d,
        ),
        None,
    )


def _matches_adr(c: Candidate, min_adr20_pct: float) -> bool:
    if min_adr20_pct <= 0.0:
        return True
    else:
        return c.adr20_pct is not None and c.adr20_pct >= min_adr20_pct


def _matches_scope(c: Candidate, scope: SectorScope) -> bool:
    checks = {
        "all": True,
        "strong_xl": c.in_strong_xl,
        "strong_themes": c.in_strong_theme,
        "strong_any": c.in_strong_sector,
    }
    return checks[scope]


def _positive_score(z: float) -> float:
    if z >= 0.0:
        return 1.0 + z
    else:
        return 1.0 / (1.0 - z)


def _combine_z(
    symbols: Sequence[str],
    q63_map: Mapping[str, float | None],
    q126_map: Mapping[str, float | None],
    q252_map: Mapping[str, float | None],
    params: ScanParams,
) -> tuple[
    dict[str, float | None],
    dict[str, float | None],
    dict[str, float | None],
    dict[str, float | None],
]:
    """Winsorized per-horizon Z-scores -> weighted composite -> re-standardized Z-score."""
    z63_map = _cross_sectional_z(q63_map, winsor_pct=WINSOR_PCT)
    z126_map = _cross_sectional_z(q126_map, winsor_pct=WINSOR_PCT)
    z252_map = _cross_sectional_z(q252_map, winsor_pct=WINSOR_PCT)

    raw_comp: dict[str, float | None] = {}
    for sym in symbols:
        w_sum = 0.0
        w_tot = 0.0
        for z_val, weight in (
            (z63_map.get(sym), params.w_63),
            (z126_map.get(sym), params.w_126),
            (z252_map.get(sym), params.w_252),
        ):
            if z_val is not None and weight > 0.0:
                w_sum += weight * z_val
                w_tot += weight
            else:
                pass
        raw_comp[sym] = (w_sum / w_tot) if w_tot > 0.0 else None

    # Re-standardize the weighted composite across the full pool (mean=0, std=1, clipped +-3).
    z_comp_map = _cross_sectional_z(raw_comp, winsor_pct=0.0)
    return z63_map, z126_map, z252_map, z_comp_map


def _ranks_on_historical_day(
    day: str,
    symbols: Sequence[str],
    fast_by_symbol: Mapping[str, _FastSeries],
    params: ScanParams,
) -> dict[str, int]:
    """Compute exact global v4 ranks strictly on bars <= day using O(1) prefix sums."""
    min_needed = max(params.min_bars, MIN_REQUIRED_BARS, params.high_window)
    q63: dict[str, float | None] = {}
    q126: dict[str, float | None] = {}
    q252: dict[str, float | None] = {}
    eligible: list[str] = []

    for sym in symbols:
        fs = fast_by_symbol.get(sym)
        if fs is None:
            continue
        else:
            pass
        idx = fs.date_to_idx.get(day)
        if idx is None or idx + 1 < min_needed:
            continue
        else:
            pass
        close = float(fs.closes[idx])
        if not math.isfinite(close) or close <= 0.0 or close < params.min_price:
            continue
        else:
            pass
        if int(fs.pref_novol[idx + 1]) - int(fs.pref_novol[idx + 1 - 20]) > 0:
            continue
        else:
            pass
        avg_dv = float(fs.pref_dv[idx + 1] - fs.pref_dv[idx + 1 - 20]) / 20.0
        if not math.isfinite(avg_dv) or avg_dv < params.min_avg_dollar_volume:
            continue
        else:
            pass
        if int(fs.pref_bad_close[idx + 1]) > 0:
            slice_closes = fs.closes[: idx + 1].tolist()
            e10 = ema(slice_closes, 10)[-1]
            e20 = ema(slice_closes, 20)[-1]
            e50_seq = ema(slice_closes, 50)
            e50 = e50_seq[-1]
            e50_prev = e50_seq[-(EMA50_SLOPE_LOOKBACK + 1)]
            m200 = sum(slice_closes[-MA200_WINDOW:]) / MA200_WINDOW
            if not all(math.isfinite(val) and val > 0.0 for val in (e10, e20, e50, e50_prev, m200)):
                continue
            else:
                pass
        else:
            pass
        if int(fs.pref_bad_high[idx + 1]) - int(fs.pref_bad_high[idx + 1 - params.high_window]) > 0:
            continue
        else:
            pass
        peak_high = float(np.max(fs.highs[idx + 1 - params.high_window : idx + 1]))
        if not math.isfinite(peak_high) or peak_high <= 0.0:
            continue
        else:
            pass

        dv126 = _fast_downside_vol(fs, idx, 126)
        dv252 = _fast_downside_vol(fs, idx, 252)
        if dv126 is None or dv252 is None:
            continue
        else:
            pass
        dvol = max(dv126, dv252, VOL_FLOOR)

        sr63 = _fast_log_slope_r2(fs, idx, 63)
        sr126 = _fast_log_slope_r2(fs, idx, 126)
        sr252 = _fast_log_slope_r2(fs, idx, 252)
        if sr63 is None or sr126 is None or sr252 is None:
            continue
        else:
            pass

        eligible.append(sym)
        q63[sym] = swing_quality_factor(sr63[0], sr63[1], dvol)
        q126[sym] = swing_quality_factor(sr126[0], sr126[1], dvol)
        q252[sym] = swing_quality_factor(sr252[0], sr252[1], dvol)

    if not eligible:
        return {}
    else:
        pass

    _, _, _, z_comp_map = _combine_z(eligible, q63, q126, q252, params)
    scored: list[tuple[float, float, str]] = []
    for sym in eligible:
        z_comp = z_comp_map[sym]
        if z_comp is None:
            continue
        else:
            pass
        scored.append((round(_positive_score(z_comp), 3), z_comp, sym))

    scored.sort(key=lambda row: (-row[0], -row[1], row[2]))
    return {sym: pos for pos, (_, _, sym) in enumerate(scored, start=1)}


def _featured_reason(c: Candidate) -> str:
    parts = [f"总榜 #{c.rank}"]
    if c.in_strong_xl and c.primary_sector:
        parts.append(f"强行业({c.primary_sector})")
    else:
        pass
    if c.r2_126d is not None:
        parts.append(f"平滑 R²={c.r2_126d:.2f}")
    else:
        pass
    parts.append(f"缩量回调 {c.pullback_pct:.1f}%")
    parts.append(f"均线偏离 {c.ema_gap_pct:.1f}%")
    return " · ".join(parts)


def resolve_aligned_as_of(
    symbols: Sequence[str],
    bars_by_symbol: Mapping[str, Sequence[Bar]],
    benchmark_bars: Sequence[Bar],
    as_of: str | None = None,
    min_coverage: float = MIN_ALIGNMENT_COVERAGE,
    lookback_days: int = ALIGNMENT_LOOKBACK_DAYS,
) -> AlignmentResolution:
    """Resolve the effective scan date, falling back when default latest coverage < min_coverage.

    When ``as_of`` is omitted and fewer than ``min_coverage`` of ``symbols`` have valid bars on
    SPY's latest session, walk back up to ``lookback_days`` SPY sessions to find the most recent
    day reaching ``min_coverage``. Explicit ``as_of`` dates never silently fall back; they stay
    point-in-time and emit a low-coverage warning when below threshold.
    """
    if not math.isfinite(min_coverage) or min_coverage <= 0.0 or min_coverage > 1.0:
        raise ValueError("min_coverage must be in (0, 1]")
    else:
        pass
    if lookback_days < 1:
        raise ValueError("lookback_days must be >= 1")
    else:
        pass
    if as_of is not None:
        _parse_iso_day(as_of, "as_of")
    else:
        pass

    bench_filtered = _checked_bars(benchmark_bars, as_of, "SPY")
    if not bench_filtered:
        return AlignmentResolution(None, None, 0, len(symbols), False, None)
    else:
        pass

    spy_latest = bench_filtered[-1].date
    total = len(symbols)
    if total == 0:
        return AlignmentResolution(spy_latest, spy_latest, 0, 0, False, None)
    else:
        pass

    window = (
        [bar.date for bar in bench_filtered[-lookback_days:]] if as_of is None else [spy_latest]
    )
    window_set = set(window)
    min_day = window[0]
    counts: dict[str, int] = {day: 0 for day in window}

    for symbol in symbols:
        checked = _checked_bars(bars_by_symbol.get(symbol, ()), spy_latest, symbol)
        for bar in reversed(checked):
            if bar.date < min_day:
                break
            else:
                pass
            if bar.date in window_set and math.isfinite(bar.close) and bar.close > 0.0:
                counts[bar.date] += 1
            else:
                pass

    latest_aligned = counts[spy_latest]
    latest_ratio = latest_aligned / total
    if latest_ratio >= min_coverage:
        return AlignmentResolution(spy_latest, spy_latest, latest_aligned, total, False, None)
    else:
        pass

    if as_of is None:
        for cand_day in reversed(window[:-1]):
            fb_aligned = counts[cand_day]
            fb_ratio = fb_aligned / total
            if fb_ratio >= min_coverage:
                warning = (
                    f"最新交易日 {spy_latest} 底池行情仅 {latest_aligned}/{total}"
                    f"（{latest_ratio * 100.0:.1f}%）对齐（低于 {min_coverage * 100.0:.0f}%），"
                    f"已自动回退至最近完整对齐日 {cand_day}（{fb_aligned}/{total}，"
                    f"{fb_ratio * 100.0:.1f}%）；"
                    "运行 make refresh-spx SOURCE=longbridge 可补齐最新行情"
                )
                return AlignmentResolution(cand_day, spy_latest, fb_aligned, total, True, warning)
            else:
                pass
    else:
        pass

    warning = (
        f"截至 {spy_latest} 底池行情仅 {latest_aligned}/{total}"
        f"（{latest_ratio * 100.0:.1f}%）对齐（低于 {min_coverage * 100.0:.0f}% 完整门槛），"
        "当前排名仅覆盖已对齐标的；请运行 make refresh-spx SOURCE=longbridge 补齐行情"
    )
    return AlignmentResolution(spy_latest, spy_latest, latest_aligned, total, False, warning)


def scan_v4_core(
    symbols: Sequence[str],
    bars_by_symbol: Mapping[str, Sequence[Bar]],
    benchmark_bars: Sequence[Bar],
    tags_by_symbol: Mapping[str, SymbolTags],
    strong_xl: Sequence[str],
    strong_themes: Sequence[str],
    earnings_by_symbol: Mapping[str, Sequence[str]],
    earnings_coverage: tuple[str, str] | None,
    as_of: str | None = None,
    params: ScanParams = DEFAULT_PARAMS,
) -> V4CoreResult:
    """Compute unscoped v4 cross-sectional scoring, streaks, and O(1) rank history."""
    validate_params(params)
    warnings: list[str] = []
    alignment = resolve_aligned_as_of(symbols, bars_by_symbol, benchmark_bars, as_of=as_of)
    if alignment.as_of is None:
        warnings.append("缺少基准 SPY 日线数据，无法计算动量榜")
        return V4CoreResult(
            alignment=alignment,
            effective_as_of=None,
            bench_filtered=(),
            all_ranked=(),
            featured_picks=(),
            ranks_by_date={},
            fast_by_symbol={},
            checked_bars_by_symbol={},
            trail_dates=(),
            evaluated_count=0,
            insufficient_history_count=len(symbols),
            tagged_count=0,
            untagged_count=len(symbols),
            warnings=tuple(warnings),
        )
    else:
        pass

    effective_as_of = alignment.as_of
    bench_filtered = _checked_bars(benchmark_bars, effective_as_of, "SPY")
    if alignment.warning is not None:
        warnings.append(alignment.warning)
    else:
        pass
    blackout_end = (
        date.fromisoformat(effective_as_of) + timedelta(days=params.earnings_blackout_days)
    ).isoformat()
    benchmark_series = [(bar.date, bar.close) for bar in bench_filtered]
    bench_map = {bar.date: bar.close for bar in bench_filtered}
    default_tag = SymbolTags(None, (), None, (), False, False, False, ())

    evaluated = 0
    insufficient = 0
    tagged = 0
    untagged = 0
    prepared: list[_Prepared] = []
    fast_by_symbol: dict[str, _FastSeries] = {}
    checked_bars_by_symbol: dict[str, list[Bar]] = {}

    for symbol in symbols:
        tags = tags_by_symbol.get(symbol, default_tag)
        if tags.primary_sector is not None:
            tagged += 1
        else:
            untagged += 1
        usable = _checked_bars(bars_by_symbol.get(symbol, ()), effective_as_of, symbol)
        checked_bars_by_symbol[symbol] = usable
        fs_sym: _FastSeries | None = None
        if usable:
            fs_sym = _build_fast_series(usable)
            fast_by_symbol[symbol] = fs_sym
        else:
            pass
        item, reason = _prepare_symbol(
            symbol=symbol,
            usable=usable,
            benchmark=benchmark_series,
            tags=tags,
            as_of=effective_as_of,
            earnings_dates=earnings_by_symbol.get(symbol, ()),
            earnings_coverage=earnings_coverage,
            params=params,
            fs=fs_sym,
            bench_map=bench_map,
        )
        if reason in {"insufficient_history", "stale_bars"}:
            insufficient += 1
        else:
            evaluated += 1
        if item is not None:
            prepared.append(item)
        else:
            pass

    prep_symbols = [p.symbol for p in prepared]
    z63_map, z126_map, z252_map, z_comp_map = _combine_z(
        prep_symbols,
        {p.symbol: p.q_63d for p in prepared},
        {p.symbol: p.q_126d for p in prepared},
        {p.symbol: p.q_252d for p in prepared},
        params,
    )

    scored_rows: list[tuple[float, float, _Prepared, float | None, float | None, float | None]] = []
    for item in prepared:
        z_comp = z_comp_map[item.symbol]
        if z_comp is None:
            continue
        else:
            pass
        raw_score = _positive_score(z_comp)
        scored_rows.append(
            (
                round(raw_score, 3),
                z_comp,
                item,
                z63_map[item.symbol],
                z126_map[item.symbol],
                z252_map[item.symbol],
            )
        )

    scored_rows.sort(key=lambda row: (-row[0], -row[1], row[2].symbol))
    total_scored = len(scored_rows)

    sector_totals: dict[str, int] = {}
    for _, _, item, _, _, _ in scored_rows:
        sec = item.tags.primary_sector
        if sec is not None:
            sector_totals[sec] = sector_totals.get(sec, 0) + 1
        else:
            pass
    sector_seen: dict[str, int] = {}

    trail_dates = [bar.date for bar in bench_filtered[-params.streak_window :]]
    ranks_by_date: dict[str, dict[str, int]] = {
        effective_as_of: {
            item.symbol: idx + 1 for idx, (_, _, item, _, _, _) in enumerate(scored_rows)
        }
    }
    for hist_day in trail_dates[:-1]:
        ranks_by_date[hist_day] = _ranks_on_historical_day(
            hist_day, symbols, fast_by_symbol, params
        )

    prev_1d_ranks = ranks_by_date[trail_dates[-2]] if len(trail_dates) >= 2 else None
    prev_5d_ranks = ranks_by_date[trail_dates[-6]] if len(trail_dates) >= 6 else None
    has_prev_day = prev_1d_ranks is not None and bool(prev_1d_ranks)

    base_ranked: list[Candidate] = []
    for idx, (score_val, z_comp, item, z63, z126, z252) in enumerate(scored_rows):
        global_rank = idx + 1
        if total_scored <= 1:
            rank_pct = 100.0
        else:
            rank_pct = round((total_scored - 1 - idx) / (total_scored - 1) * 100.0, 1)
        sec = item.tags.primary_sector
        if sec is not None:
            sector_seen[sec] = sector_seen.get(sec, 0) + 1
            sec_rank: int | None = sector_seen[sec]
            sec_total: int | None = sector_totals[sec]
        else:
            sec_rank = None
            sec_total = None

        r1d = prev_1d_ranks.get(item.symbol) if prev_1d_ranks is not None else None
        r5d = prev_5d_ranks.get(item.symbol) if prev_5d_ranks is not None else None
        chg_1d = (r1d - global_rank) if r1d is not None else None
        chg_5d = (r5d - global_rank) if r5d is not None else None

        streak = 0
        for day in reversed(trail_dates):
            day_rank = ranks_by_date[day].get(item.symbol)
            if day_rank is not None and day_rank <= params.streak_top_n:
                streak += 1
            else:
                break
        days_in_top = sum(
            1
            for day in trail_dates
            if (ranks_by_date[day].get(item.symbol) or (params.streak_top_n + 1))
            <= params.streak_top_n
        )
        new_entry = global_rank <= params.streak_top_n and streak == 1 and has_prev_day

        base_ranked.append(
            Candidate(
                symbol=item.symbol,
                as_of=effective_as_of,
                rank=global_rank,
                close=item.close,
                primary_sector=sec,
                sector_rank=sec_rank,
                sector_total=sec_total,
                theme_tags=item.tags.theme_tags,
                strong_xl=item.tags.strong_xl,
                strong_themes=item.tags.strong_themes,
                strong_sectors=item.tags.strong_sectors,
                in_strong_xl=item.tags.in_strong_xl,
                in_strong_theme=item.tags.in_strong_theme,
                in_strong_sector=item.tags.in_strong_sector,
                trend_state=item.trend_state,
                ema10=item.ema10,
                ema20=item.ema20,
                ema50=item.ema50,
                ma200=item.ma200,
                rel_1m=item.rel_1m,
                rel_3m=item.rel_3m,
                pullback_pct=item.pullback_pct,
                ema_gap_pct=item.ema_gap_pct,
                rvol_5d=item.rvol_5d,
                avg_dollar_volume_20d=item.avg_dv,
                next_earnings=item.next_earnings,
                days_to_earnings=item.days_to_earnings,
                earnings_status=item.earnings_status,
                z_63d=round(z63, 3) if z63 is not None else None,
                z_126d=round(z126, 3) if z126 is not None else None,
                z_252d=round(z252, 3) if z252 is not None else None,
                r2_126d=round(item.r2_126d, 3) if item.r2_126d is not None else None,
                downside_vol=round(item.downside_vol * 100.0, 2),
                z_composite=round(z_comp, 3),
                momentum_rank_pct=rank_pct,
                score=score_val,
                rank_change_1d=chg_1d,
                rank_change_5d=chg_5d,
                streak_days=streak,
                days_in_top_20d=days_in_top,
                is_new_entry=new_entry,
                pullback_ready=item.pullback_ready,
                pullback_reasons=item.pullback_reasons,
                is_featured=False,
                featured_rank=None,
                featured_reason=None,
                adr20_pct=item.adr20_pct,
                atr14_pct=item.atr14_pct,
                ann_vol_63d=item.ann_vol_63d,
                max_single_day_gap_126d=item.max_single_day_gap_126d,
            )
        )

    pick_pool = [c for c in base_ranked if c.rank <= params.pick_top_pool and c.pullback_ready]
    pick_pool.sort(key=lambda c: (not c.in_strong_xl, -c.score, c.symbol))
    picked_map: dict[str, tuple[int, str]] = {
        c.symbol: (pos, _featured_reason(c))
        for pos, c in enumerate(pick_pool[: params.pick_count], start=1)
    }
    ranked = [
        replace(
            c,
            is_featured=True,
            featured_rank=picked_map[c.symbol][0],
            featured_reason=picked_map[c.symbol][1],
        )
        if c.symbol in picked_map
        else c
        for c in base_ranked
    ]
    featured_picks = sorted(
        (c for c in ranked if c.is_featured), key=lambda c: c.featured_rank or 0
    )

    if earnings_coverage is None:
        warnings.append("财报日历数据为空，当前未验证财报窗口（请运行 make refresh 更新）")
    else:
        cov_start_dt = _parse_iso_day(earnings_coverage[0], "earnings_coverage_start")
        cov_end_dt = _parse_iso_day(earnings_coverage[1], "earnings_coverage_end")
        eff_dt = _parse_iso_day(effective_as_of, "as_of")
        blk_dt = _parse_iso_day(blackout_end, "blackout_end")
        if cov_start_dt > eff_dt or cov_end_dt < blk_dt:
            warnings.append(
                f"财报日历覆盖区间 {earnings_coverage[0]}..{earnings_coverage[1]} "
                f"未完整覆盖回避窗口 {effective_as_of}..{blackout_end}，"
                "未命中黑窗的标的财报状态标为未知"
            )
        else:
            pass
    if untagged > 0:
        warnings.append(
            f"{untagged}/{len(symbols)} 只标的缺少标准 11 行业归类，按强行业筛选时将被排除"
        )
    else:
        pass
    if not strong_xl:
        warnings.append("当前无满足条件的标准 11 强板块，全市场中期波段质量动量总榜仍正常排名")
    else:
        pass
    if params.sector_scope in {"strong_themes", "strong_any"} and not strong_themes:
        warnings.append("当前无满足条件的科技/AI 强主题")
    else:
        pass

    return V4CoreResult(
        alignment=alignment,
        effective_as_of=effective_as_of,
        bench_filtered=tuple(bench_filtered),
        all_ranked=tuple(ranked),
        featured_picks=tuple(featured_picks),
        ranks_by_date=ranks_by_date,
        fast_by_symbol=fast_by_symbol,
        checked_bars_by_symbol=checked_bars_by_symbol,
        trail_dates=tuple(trail_dates),
        evaluated_count=evaluated,
        insufficient_history_count=insufficient,
        tagged_count=tagged,
        untagged_count=untagged,
        warnings=tuple(warnings),
    )


def scan(
    symbols: Sequence[str],
    bars_by_symbol: Mapping[str, Sequence[Bar]],
    benchmark_bars: Sequence[Bar],
    tags_by_symbol: Mapping[str, SymbolTags],
    strong_xl: Sequence[str],
    strong_themes: Sequence[str],
    earnings_by_symbol: Mapping[str, Sequence[str]],
    earnings_coverage: tuple[str, str] | None,
    as_of: str | None = None,
    params: ScanParams = DEFAULT_PARAMS,
) -> ScanResult:
    """Scan on completed bars <= as_of: v4 swing quality momentum, Stage-2 trend, streaks, picks."""
    core = scan_v4_core(
        symbols=symbols,
        bars_by_symbol=bars_by_symbol,
        benchmark_bars=benchmark_bars,
        tags_by_symbol=tags_by_symbol,
        strong_xl=strong_xl,
        strong_themes=strong_themes,
        earnings_by_symbol=earnings_by_symbol,
        earnings_coverage=earnings_coverage,
        as_of=as_of,
        params=params,
    )
    if core.effective_as_of is None:
        empty_cov = ScanCoverage(
            len(symbols), 0, len(symbols), 0, len(symbols), 0, 0, 0, 0, 0, 0, 0
        )
        return ScanResult(
            MOMENTUM_VERSION,
            None,
            tuple(strong_xl),
            tuple(strong_themes),
            (),
            0,
            (),
            empty_cov,
            core.warnings,
        )
    else:
        pass

    ranked = core.all_ranked
    pullback_ready_count = sum(1 for c in ranked if c.pullback_ready)
    strong_xl_count = sum(1 for c in ranked if c.in_strong_xl)
    strong_theme_count = sum(1 for c in ranked if c.in_strong_theme)
    uptrend_count = sum(1 for c in ranked if c.trend_state == "多头")
    broken_count = sum(1 for c in ranked if c.trend_state == "破位")
    new_entry_count = sum(1 for c in ranked if c.is_new_entry)

    chosen = [
        c
        for c in ranked
        if _matches_scope(c, params.sector_scope)
        and (not params.only_pullback or c.pullback_ready)
        and _matches_adr(c, params.min_adr20_pct)
    ]
    if params.top_n > 0:
        chosen = chosen[: params.top_n]
    else:
        pass

    coverage = ScanCoverage(
        universe_count=len(symbols),
        evaluated_count=core.evaluated_count,
        insufficient_history_count=core.insufficient_history_count,
        tagged_count=core.tagged_count,
        untagged_count=core.untagged_count,
        pullback_ready_count=pullback_ready_count,
        strong_xl_count=strong_xl_count,
        strong_theme_count=strong_theme_count,
        uptrend_count=uptrend_count,
        broken_count=broken_count,
        new_entry_count=new_entry_count,
        featured_pick_count=len(core.featured_picks),
    )
    return ScanResult(
        version=MOMENTUM_VERSION,
        as_of=core.effective_as_of,
        strong_xl=tuple(strong_xl),
        strong_themes=tuple(strong_themes),
        featured_picks=core.featured_picks,
        streak_window_days=len(core.trail_dates),
        candidates=tuple(chosen),
        coverage=coverage,
        warnings=core.warnings,
    )
