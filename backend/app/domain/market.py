"""Dashboard readings, 4-pillar descriptive telemetry & causal macro charts. Pure functions."""

from __future__ import annotations

import bisect
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from app.domain.calendar import AvailRule, available_on

Series = list[tuple[str, float]]
ChangeMode = Literal["pct", "diff"]
PillarKey = Literal["trend_breadth", "vol_tail", "credit_funding", "rates_carry"]
PillarState = Literal["normal", "alert", "high", "unknown"]
MacroChartRange = Literal["3M", "6M", "1Y", "3Y", "5Y", "MAX"]
CrossAssetClass = Literal[
    "us_broad",
    "us_sector",
    "rates",
    "credit",
    "precious_metals",
    "commodities_fx",
    "international",
]

SPARKLINE_POINTS = 63
YEAR = 252
CREDIT_PERCENTILE_MIN_OBS = 60
CAPE_PERCENTILE_MIN_OBS = 60
MILLIONS_PER_TRILLION = 1_000_000.0
BILLIONS_PER_TRILLION = 1_000.0

PILLAR_STATE_LABELS: dict[PillarState, str] = {
    "normal": "平稳",
    "alert": "警戒",
    "high": "承压",
    "unknown": "数据不足",
}

REGIME_ZONE_LABELS: dict[PillarState, str] = {
    "normal": "常态平稳",
    "alert": "警戒观察",
    "high": "高压避险",
    "unknown": "数据不足",
}

SLOW_CYCLE_DISCLAIMER = (
    "慢周期估值背景（月频滞后发布，Shiller CAPE / SPX ERP），"
    "仅作长期估值水位参照，绝非择时或仓位指令。"
)

RANGE_CALENDAR_DAYS: dict[MacroChartRange, int | None] = {
    "3M": 92,
    "6M": 184,
    "1Y": 366,
    "3Y": 1096,
    "5Y": 1827,
    "MAX": None,
}

# Canonical 36-ETF cross-asset universe across 7 asset classes (all in app.universe.TRACKED).
CROSS_ASSET_36_SPEC: tuple[tuple[str, CrossAssetClass], ...] = (
    # us_broad (6)
    ("SPY", "us_broad"),
    ("QQQ", "us_broad"),
    ("IWM", "us_broad"),
    ("RSP", "us_broad"),
    ("MTUM", "us_broad"),
    ("USMV", "us_broad"),
    # us_sector (16: 11 GICS XL + 5 core industry ETFs)
    ("XLK", "us_sector"),
    ("XLC", "us_sector"),
    ("XLY", "us_sector"),
    ("XLP", "us_sector"),
    ("XLE", "us_sector"),
    ("XLF", "us_sector"),
    ("XLV", "us_sector"),
    ("XLI", "us_sector"),
    ("XLB", "us_sector"),
    ("XLU", "us_sector"),
    ("XLRE", "us_sector"),
    ("SMH", "us_sector"),
    ("IGV", "us_sector"),
    ("ITA", "us_sector"),
    ("XBI", "us_sector"),
    ("KRE", "us_sector"),
    # rates (3)
    ("SHY", "rates"),
    ("IEF", "rates"),
    ("TLT", "rates"),
    # credit (2)
    ("HYG", "credit"),
    ("LQD", "credit"),
    # precious_metals (2)
    ("GLD", "precious_metals"),
    ("SLV", "precious_metals"),
    # commodities_fx (3)
    ("USO", "commodities_fx"),
    ("DBC", "commodities_fx"),
    ("UUP", "commodities_fx"),
    # international (4)
    ("EFA", "international"),
    ("EEM", "international"),
    ("EWJ", "international"),
    ("VGK", "international"),
)

CROSS_ASSET_36_CLASS_BY_SYMBOL: dict[str, CrossAssetClass] = dict(CROSS_ASSET_36_SPEC)


def change(series: Series, observations: int, mode: ChangeMode) -> float | None:
    """Change of the last value against the one `observations` earlier: percent, or difference
    (for yields and spreads, in percentage points)."""
    if len(series) <= observations:
        return None
    else:
        pass
    before, last = series[-1 - observations][1], series[-1][1]
    if mode == "diff":
        return last - before
    else:
        pass
    return (last / before - 1) * 100 if before else None


def _aligned(a: Series, b: Series) -> list[tuple[str, float, float]]:
    other = dict(b)
    return [(d, x, other[d]) for d, x in a if d in other]


def ratio(a: Series, b: Series) -> Series:
    return [(d, x / y) for d, x, y in _aligned(a, b) if y]


def spread(a: Series, b: Series) -> Series:
    return [(d, x - y) for d, x, y in _aligned(a, b)]


def rolling_excess(a: Series, b: Series, observations: int) -> Series:
    """`a`'s percent change minus `b`'s, once both series can look back `observations` bars."""
    aligned = _aligned(a, b)
    out = []
    for i in range(observations, len(aligned)):
        prev_a, prev_b = aligned[i - observations][1], aligned[i - observations][2]
        if not prev_a or not prev_b:
            continue
        else:
            pass
        now_a, now_b = aligned[i][1], aligned[i][2]
        out.append((aligned[i][0], (now_a / prev_a - now_b / prev_b) * 100))
    return out


def share_up(changes: list[float | None]) -> float | None:
    """Share of known changes that are positive. Missing ones are left out."""
    known = [c for c in changes if c is not None]
    if not known:
        return None
    else:
        pass
    return 100 * sum(c > 0 for c in known) / len(known)


def above_mean(closes_newest_first: list[float], window: int) -> bool | None:
    """Whether the latest close is above the mean of the last `window` closes."""
    if window <= 0 or len(closes_newest_first) < window:
        return None
    else:
        pass
    sample = closes_newest_first[:window]
    return sample[0] > sum(sample) / window


def share_above_mean(groups: list[list[float]], window: int) -> tuple[float | None, int]:
    """Percent of series whose latest close is above their own mean, and how many qualified."""
    known = [flag for flag in (above_mean(g, window) for g in groups) if flag is not None]
    if not known:
        return None, 0
    else:
        pass
    return 100 * sum(known) / len(known), len(known)


def basket(members: list[Series]) -> Series:
    """Equal-weight basket on dates every member has: the mean of each member rebased to 100 at
    the first common date."""
    if not members or any(not m for m in members):
        return []
    else:
        pass
    lookups = [dict(m) for m in members]
    common = [d for d, _ in members[0] if all(d in lk for lk in lookups)]
    if not common:
        return []
    else:
        pass
    bases = [lk[common[0]] for lk in lookups]
    return [
        (d, sum(lk[d] / b for lk, b in zip(lookups, bases, strict=True)) / len(lookups) * 100)
        for d in common
    ]


def linked_basket(members: list[Series]) -> Series:
    """Chain each day's equal-weight member return from 100. A listing joins the next session,
    so one short history does not drop the dates the other names already have."""
    lookups = [dict(member) for member in members if member]
    if len(lookups) < 2:
        return []
    else:
        pass
    dates = sorted(set().union(*(table.keys() for table in lookups)))
    if len(dates) < 2:
        return []
    else:
        pass
    level = 100.0
    out = [(dates[0], level)]
    for i in range(1, len(dates)):
        prev, day = dates[i - 1], dates[i]
        returns = [
            table[day] / table[prev] - 1
            for table in lookups
            if prev in table and day in table and table[prev]
        ]
        if not returns:
            continue
        else:
            pass
        level *= 1 + sum(returns) / len(returns)
        out.append((day, level))
    return out


@dataclass(frozen=True)
class Trend:
    label: Literal["上升", "下降", "震荡", "历史不足"]
    vs_ma50: float | None
    vs_ma200: float | None
    drawdown: float | None


def _mean_last(values: list[float], n: int) -> float | None:
    return sum(values[-n:]) / n if len(values) >= n else None


def _distance(last: float, reference: float | None, mode: ChangeMode) -> float | None:
    if reference is None:
        return None
    else:
        pass
    if mode == "diff":
        return last - reference
    else:
        pass
    return (last / reference - 1) * 100 if reference else None


def trend(series: Series, mode: ChangeMode = "pct") -> Trend:
    """Position against the 50/200-day averages and the one-year high, in percent or, for yields,
    spreads and ratios near one (mode "diff"), as a plain difference."""
    values = [v for _, v in series]
    if not values:
        return Trend("历史不足", None, None, None)
    else:
        pass
    last = values[-1]
    ma50, ma200 = _mean_last(values, 50), _mean_last(values, 200)
    high = max(values[-YEAR:])
    if ma50 is None or ma200 is None:
        label = "历史不足"
    elif last > ma50 and last > ma200 and ma50 > ma200:
        label = "上升"
    elif last < ma50 and last < ma200:
        label = "下降"
    else:
        label = "震荡"
    return Trend(
        label=label,
        vs_ma50=_distance(last, ma50, mode),
        vs_ma200=_distance(last, ma200, mode),
        drawdown=_distance(last, high, mode),
    )


def moving_average(series: Series, n: int) -> Series:
    out, total = [], 0.0
    for i, (d, v) in enumerate(series):
        total += v
        if i >= n:
            total -= series[i - n][1]
        else:
            pass
        if i >= n - 1:
            out.append((d, total / n))
        else:
            pass
    return out


def rebase(series: Series) -> Series:
    """Scale so the first value is 100, to compare instruments with different units."""
    if not series or not series[0][1]:
        return []
    else:
        pass
    base = series[0][1]
    return [(d, v / base * 100) for d, v in series]


def sparkline(series: Series, points: int = SPARKLINE_POINTS) -> list[float]:
    return [v for _, v in series[-points:]]


# ---------------------------------------------------------------------------
# Causal helpers, 4-Pillar Descriptive Telemetry & Multi-Year Macro Charts
# ---------------------------------------------------------------------------


def _finite_round(value: float | None, digits: int) -> float | None:
    if value is None or isinstance(value, bool) or not math.isfinite(value):
        return None
    else:
        return round(float(value), digits)


def clean_series(points: Sequence[tuple[str, float]]) -> Series:
    """Chronologically sorted deduplicated `(YYYY-MM-DD, float)` series omitting non-finite rows."""
    by_day: dict[str, float] = {}
    for d, v in points:
        if isinstance(v, bool) or not math.isfinite(v):
            continue
        else:
            by_day[d[:10]] = float(v)
    return [(d, by_day[d]) for d in sorted(by_day)]


def filter_causal(
    points: Sequence[tuple[str, float]],
    avail_rule: AvailRule,
    as_of: str | None,
) -> Series:
    """Return finite observations whose causal availability `available_on(d, rule) <= as_of`."""
    cleaned = clean_series(points)
    if as_of is None:
        return cleaned
    else:
        cutoff = as_of[:10]
        if avail_rule == "t0":
            return [(d, v) for d, v in cleaned if d <= cutoff]
        else:
            return [(d, v) for d, v in cleaned if available_on(d, avail_rule) <= cutoff]


def range_start_date(as_of: str | None, chart_range: MacroChartRange) -> str | None:
    """Compute inclusive ISO start date for a macro chart range relative to `as_of`."""
    days = RANGE_CALENDAR_DAYS[chart_range]
    if as_of is None or days is None:
        return None
    else:
        return (date.fromisoformat(as_of[:10]) - timedelta(days=days)).isoformat()


def _sorted_quantile(sorted_vals: Sequence[float], q: float) -> float:
    n = len(sorted_vals)
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    else:
        frac = pos - lo
        return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def expanding_quantiles(
    series: Series,
    *,
    min_obs: int = CREDIT_PERCENTILE_MIN_OBS,
) -> list[tuple[str, float | None, float | None, float | None]]:
    """Strictly causal expanding-window `(date, p20, p50, p80)` in O(N log N)."""
    if min_obs < 1:
        raise ValueError("min_obs must be >= 1")
    else:
        pass
    seen: list[float] = []
    out: list[tuple[str, float | None, float | None, float | None]] = []
    for d, v in series:
        bisect.insort(seen, v)
        if len(seen) < min_obs:
            out.append((d, None, None, None))
        else:
            out.append(
                (
                    d,
                    round(_sorted_quantile(seen, 0.20), 4),
                    round(_sorted_quantile(seen, 0.50), 4),
                    round(_sorted_quantile(seen, 0.80), 4),
                )
            )
    return out


def expanding_percentile_latest(series: Series, min_obs: int) -> float | None:
    """Mid-rank percentile `[0, 100]` of the latest observation over all visible observations."""
    if len(series) < min_obs:
        return None
    else:
        pass
    vals = [v for _, v in series]
    cur = vals[-1]
    below = sum(1 for v in vals if v < cur)
    ties = sum(1 for v in vals if v == cur)
    return round(100.0 * (below + 0.5 * ties) / len(vals), 2)


def trailing_drawdown_pct(series: Series, window: int = 63) -> float | None:
    """Trailing `window`-observation drawdown from rolling peak close, in percent (`<= 0`)."""
    if not series or window <= 0:
        return None
    else:
        pass
    tail = [v for _, v in series[-window:] if v > 0.0 and math.isfinite(v)]
    if not tail:
        return None
    else:
        pass
    peak = max(tail)
    if peak <= 0.0:
        return None
    else:
        return round((tail[-1] / peak - 1.0) * 100.0, 2)


def max_drawdown_pct(closes: Sequence[float]) -> float | None:
    """Maximum peak-to-trough close drawdown over `closes`, in percent (`<= 0`)."""
    valid = [float(c) for c in closes if not isinstance(c, bool) and math.isfinite(c) and c > 0.0]
    if len(valid) < 2:
        return None
    else:
        pass
    peak = valid[0]
    worst = 0.0
    for c in valid[1:]:
        if c > peak:
            peak = c
        else:
            dd = (c / peak - 1.0) * 100.0
            if dd < worst:
                worst = dd
            else:
                pass
    return round(worst, 2)


def rolling_realized_vol_21d(returns: Sequence[float], window: int = 21) -> list[float | None]:
    """Strictly causal rolling `window`-session annualized realized volatility in percent."""
    n = len(returns)
    if window < 2:
        raise ValueError("window must be >= 2")
    else:
        pass
    sqrt_ann = math.sqrt(float(YEAR))
    out: list[float | None] = [None] * n
    for idx in range(window - 1, n):
        chunk = returns[idx - window + 1 : idx + 1]
        mean = math.fsum(chunk) / float(window)
        var = math.fsum((r - mean) * (r - mean) for r in chunk) / float(window - 1)
        if math.isfinite(var) and var >= 0.0:
            out[idx] = round(math.sqrt(var) * sqrt_ann * 100.0, 2)
        else:
            out[idx] = None
    return out


def _classify_vix(v: float | None) -> PillarState:
    if v is None:
        return "unknown"
    elif v > 25.0:
        return "high"
    elif v >= 16.0:
        return "alert"
    else:
        return "normal"


def _classify_vix_ratio(v: float | None) -> PillarState:
    if v is None:
        return "unknown"
    elif v > 1.0:
        return "high"
    elif v >= 0.9:
        return "alert"
    else:
        return "normal"


def _classify_skew(v: float | None) -> PillarState:
    if v is None:
        return "unknown"
    elif v >= 150.0:
        return "high"
    elif v >= 140.0:
        return "alert"
    else:
        return "normal"


def _classify_hy_oas_series(series: Series) -> PillarState:
    if not series:
        return "unknown"
    else:
        pass
    last = series[-1][1]
    if last > 5.0:
        return "high"
    elif last >= 3.5 or (len(series) > 20 and last - series[-21][1] > 0.5):
        return "alert"
    else:
        return "normal"


def _classify_baa10y_fallback(v: float | None) -> PillarState:
    if v is None:
        return "unknown"
    elif v > 3.5:
        return "high"
    elif v >= 2.5:
        return "alert"
    else:
        return "normal"


def _classify_hyg_ief_series(series: Series) -> PillarState:
    if len(series) < 100:
        return "unknown"
    else:
        pass
    window = [v for _, v in series[-100:]]
    mean = sum(window) / 100.0
    sd = (sum((v - mean) ** 2 for v in window) / 100.0) ** 0.5
    z = (window[-1] - mean) / sd if sd > 0.0 else 0.0
    if z < -2.0:
        return "high"
    elif z <= -1.0:
        return "alert"
    else:
        return "normal"


def _classify_move(v: float | None) -> PillarState:
    if v is None:
        return "unknown"
    elif v > 130.0:
        return "high"
    elif v >= 100.0:
        return "alert"
    else:
        return "normal"


def _classify_usdjpy_series(series: Series) -> PillarState:
    if len(series) <= 5 or not series[-6][1]:
        return "unknown"
    else:
        pass
    week = (series[-1][1] / series[-6][1] - 1.0) * 100.0
    if week < -3.0:
        return "high"
    elif week <= -2.0:
        return "alert"
    else:
        return "normal"


def _classify_dxy_series(series: Series) -> PillarState:
    if not series:
        return "unknown"
    else:
        pass
    lvl = _finite_round(series[-1][1], 2)
    if lvl is None:
        return "unknown"
    else:
        pass
    chg_21d = _finite_round(change(series, 21, "pct"), 2)
    if lvl >= 108.0 or (chg_21d is not None and chg_21d >= 4.0):
        return "alert"
    else:
        return "normal"


def _classify_spx_trend_series(series: Series) -> PillarState:
    if len(series) < 200:
        return "unknown"
    else:
        pass
    vals = [v for _, v in series[-200:]]
    last = vals[-1]
    ma50 = sum(vals[-50:]) / 50.0
    ma200 = sum(vals) / 200.0
    if last < ma200:
        return "high"
    elif last < ma50:
        return "alert"
    else:
        return "normal"


def _classify_delta_real10y(delta_63d: float | None) -> PillarState:
    if delta_63d is None:
        return "unknown"
    elif delta_63d >= 0.50:
        return "high"
    elif delta_63d >= 0.30:
        return "alert"
    else:
        return "normal"


def _worst_state(states: Sequence[PillarState]) -> PillarState:
    known = [s for s in states if s != "unknown"]
    if not known:
        return "unknown"
    elif "high" in known:
        return "high"
    elif "alert" in known:
        return "alert"
    else:
        return "normal"


def _tail_risk_state_label(
    vix_st: PillarState,
    ratio_st: PillarState,
    skew_st: PillarState,
) -> tuple[str, str]:
    if ratio_st == "high":
        return "inverted_tail", "期限倒挂 · 尾部波动放大"
    elif vix_st == "high":
        return "high_vol", "高波动状态"
    elif skew_st == "high":
        return "elevated_skew", "尾部左偏偏高"
    elif vix_st == "alert" or ratio_st == "alert" or skew_st == "alert":
        return "elevated", "波动/偏度警戒"
    elif "normal" in (vix_st, ratio_st, skew_st):
        return "calm", "尾部波动平稳"
    else:
        return "unknown", "数据不足"


_FUNDING_TO_PILLAR: Mapping[str, PillarState] = {
    "stressed": "high",
    "tightening": "alert",
    "ample": "normal",
}


def _funding_state_to_pillar(funding_state: str | None) -> PillarState:
    return _FUNDING_TO_PILLAR.get(funding_state or "", "unknown")


@dataclass(frozen=True)
class PillarMetric:
    key: str
    label: str
    value: float | None
    unit: str
    as_of: str | None
    state: PillarState | None = None
    detail: str | None = None


@dataclass(frozen=True)
class PillarReading:
    key: PillarKey
    title: str
    state: PillarState
    state_label: str
    summary: str
    metrics: tuple[PillarMetric, ...]


@dataclass(frozen=True)
class FourPillarsSnapshot:
    as_of: str | None
    overall_state: PillarState
    regime_label: str
    trend_breadth: PillarReading
    vol_tail: PillarReading
    credit_funding: PillarReading
    rates_carry: PillarReading
    provenance: Literal["descriptive_telemetry"] = "descriptive_telemetry"

    @property
    def pillars(self) -> tuple[PillarReading, ...]:
        return (
            self.trend_breadth,
            self.vol_tail,
            self.credit_funding,
            self.rates_carry,
        )


@dataclass(frozen=True)
class SlowCycleSnapshot:
    cape: float | None
    cape_as_of: str | None
    cape_percentile: float | None
    spx_erp_pct: float | None
    spx_erp_as_of: str | None
    provenance: Literal["slow_cycle_context"] = "slow_cycle_context"
    timing_eligible: Literal[False] = False
    disclaimer: str = SLOW_CYCLE_DISCLAIMER


def _vs_ma200_pct(series: Series) -> tuple[float | None, str | None]:
    if not series:
        return None, None
    else:
        pass
    as_of = series[-1][0]
    if len(series) < 200:
        return None, as_of
    else:
        pass
    ma200 = sum(v for _, v in series[-200:]) / 200.0
    if ma200 <= 0.0:
        return None, as_of
    else:
        return round((series[-1][1] / ma200 - 1.0) * 100.0, 2), as_of


def _compose_regime_label(
    trend: PillarReading,
    vol: PillarReading,
    credit: PillarReading,
    rates: PillarReading,
    overall: PillarState,
) -> str:
    if overall == "unknown":
        return "数据不足"
    else:
        pass
    ordered = (trend, vol, credit, rates)
    non_normal = [p for p in ordered if p.state in ("alert", "high")]
    high_pillars = [p for p in ordered if p.state == "high"]
    if len(non_normal) >= 3:
        return "多支柱同步承压"
    elif credit.state == "high":
        return "信用与融资高压"
    elif vol.state == "high" and trend.state in ("alert", "high"):
        return "趋势转弱与尾部波动放大"
    elif vol.state == "high":
        return "尾部波动抬升"
    elif rates.state == "high":
        return "利率与套息冲击"
    elif trend.state == "high":
        return "价格与广度下行"
    elif high_pillars:
        return f"{high_pillars[0].title}承压"
    elif non_normal:
        names = " / ".join(p.title for p in non_normal)
        return f"局部警戒（{names}）"
    else:
        return "四支柱平稳"


def evaluate_four_pillars(
    *,
    as_of: str | None,
    spx: Series,
    spy: Series,
    qqq: Series,
    rsp: Series,
    vix: Series,
    vix3m: Series,
    skew: Series,
    hy_oas: Series,
    hyg_ief: Series,
    us10y: Series,
    real10y: Series,
    move: Series,
    usdjpy: Series,
    dxy: Series = (),
    baa10y: Series = (),
    above_ma50_pct: float | None = None,
    above_ma200_pct: float | None = None,
    breadth_as_of: str | None = None,
    sofr_iorb_5d_median_bp: float | None = None,
    sofr_as_of: str | None = None,
    funding_state: str | None = None,
) -> FourPillarsSnapshot:
    """Evaluate the 4 orthogonal descriptive macro pillars strictly point-in-time (`<= as_of`)."""
    spx_vis = filter_causal(spx, "t0", as_of)
    spy_vis = filter_causal(spy, "t0", as_of)
    qqq_vis = filter_causal(qqq, "t0", as_of)
    rsp_vis = filter_causal(rsp, "t0", as_of)
    vix_vis = filter_causal(vix, "t0", as_of)
    vix3m_vis = filter_causal(vix3m, "t0", as_of)
    skew_vis = filter_causal(skew, "t0", as_of)
    hy_oas_vis = filter_causal(hy_oas, "t1", as_of)
    baa10y_vis = filter_causal(baa10y, "t1", as_of)
    hyg_ief_vis = filter_causal(hyg_ief, "t0", as_of)
    us10y_vis = filter_causal(us10y, "t0", as_of)
    real10y_vis = filter_causal(real10y, "t1", as_of)
    move_vis = filter_causal(move, "t0", as_of)
    usdjpy_vis = filter_causal(usdjpy, "t0", as_of)
    dxy_vis = filter_causal(dxy, "t0", as_of)

    # --- Pillar 1: trend_breadth (价格与广度) ---
    spy_vs_200, spy_as_of = _vs_ma200_pct(spy_vis)
    qqq_vs_200, qqq_as_of = _vs_ma200_pct(qqq_vis)
    rsp_spy_series = ratio(rsp_vis, spy_vis)
    rsp_spy_1m = _finite_round(change(rsp_spy_series, 21, "pct"), 2)
    rsp_spy_as_of = rsp_spy_series[-1][0] if rsp_spy_series else None

    spx_st = _classify_spx_trend_series(spx_vis)
    spy_st: PillarState = (
        "unknown" if spy_vs_200 is None else ("normal" if spy_vs_200 >= 0.0 else "alert")
    )
    qqq_st: PillarState = (
        "unknown" if qqq_vs_200 is None else ("normal" if qqq_vs_200 >= 0.0 else "alert")
    )
    b50_st: PillarState = (
        "unknown"
        if above_ma50_pct is None
        else ("high" if above_ma50_pct < 25.0 else "alert" if above_ma50_pct < 40.0 else "normal")
    )
    b200_st: PillarState = (
        "unknown"
        if above_ma200_pct is None
        else ("high" if above_ma200_pct < 35.0 else "alert" if above_ma200_pct < 50.0 else "normal")
    )
    rsp_st: PillarState = (
        "unknown" if rsp_spy_1m is None else ("alert" if rsp_spy_1m <= -3.0 else "normal")
    )
    both_below_200 = (
        spy_vs_200 is not None and qqq_vs_200 is not None and spy_vs_200 < 0.0 and qqq_vs_200 < 0.0
    )
    trend_sub = [spx_st, spy_st, qqq_st, b50_st, b200_st, rsp_st]
    if both_below_200:
        trend_state: PillarState = "high"
    else:
        trend_state = _worst_state(trend_sub)

    trend_summary = (
        "数据不足"
        if trend_state == "unknown"
        else f"SPY 相对 200DMA {'—' if spy_vs_200 is None else f'{spy_vs_200:+.1f}%'} · "
        f"QQQ {'—' if qqq_vs_200 is None else f'{qqq_vs_200:+.1f}%'} · "
        f"50DMA广度 {'—' if above_ma50_pct is None else f'{above_ma50_pct:.0f}%'}"
    )
    trend_pillar = PillarReading(
        key="trend_breadth",
        title="价格与广度",
        state=trend_state,
        state_label=PILLAR_STATE_LABELS[trend_state],
        summary=trend_summary,
        metrics=(
            PillarMetric("SPY_VS_MA200", "SPY 相对 200DMA", spy_vs_200, "%", spy_as_of, spy_st),
            PillarMetric("QQQ_VS_MA200", "QQQ 相对 200DMA", qqq_vs_200, "%", qqq_as_of, qqq_st),
            PillarMetric(
                "SPX_ABOVE_50DMA",
                "SP500 > 50DMA",
                _finite_round(above_ma50_pct, 2),
                "%",
                breadth_as_of,
                b50_st,
            ),
            PillarMetric(
                "SPX_ABOVE_200DMA",
                "SP500 > 200DMA",
                _finite_round(above_ma200_pct, 2),
                "%",
                breadth_as_of,
                b200_st,
            ),
            PillarMetric(
                "RSP_SPY_1M",
                "RSP ÷ SPY 近 1 月",
                rsp_spy_1m,
                "%",
                rsp_spy_as_of,
                rsp_st,
            ),
        ),
    )

    # --- Pillar 2: vol_tail (波动与尾部) ---
    vix_val = _finite_round(vix_vis[-1][1], 2) if vix_vis else None
    vix_as_of = vix_vis[-1][0] if vix_vis else None
    vix_ratio_series = ratio(vix_vis, vix3m_vis)
    vix_ratio_val = _finite_round(vix_ratio_series[-1][1], 4) if vix_ratio_series else None
    vix_ratio_as_of = vix_ratio_series[-1][0] if vix_ratio_series else None
    skew_val = _finite_round(skew_vis[-1][1], 2) if skew_vis else None
    skew_as_of = skew_vis[-1][0] if skew_vis else None

    vix_st = _classify_vix(vix_val)
    ratio_st = _classify_vix_ratio(vix_ratio_val)
    skew_st = _classify_skew(skew_val)
    tail_code, tail_label = _tail_risk_state_label(vix_st, ratio_st, skew_st)
    if vix_st == "high" or ratio_st == "high":
        vol_state: PillarState = "high"
    elif vix_st == "alert" or ratio_st == "alert" or skew_st in ("alert", "high"):
        vol_state = "alert"
    elif "normal" in (vix_st, ratio_st, skew_st):
        vol_state = "normal"
    else:
        vol_state = "unknown"

    vol_summary = (
        "数据不足"
        if vol_state == "unknown"
        else f"VIX {'—' if vix_val is None else f'{vix_val:.1f}'} · "
        f"VIX/VIX3M {'—' if vix_ratio_val is None else f'{vix_ratio_val:.2f}'} · {tail_label}"
    )
    vol_pillar = PillarReading(
        key="vol_tail",
        title="波动与尾部",
        state=vol_state,
        state_label=PILLAR_STATE_LABELS[vol_state],
        summary=vol_summary,
        metrics=(
            PillarMetric("VIX", "VIX", vix_val, "", vix_as_of, vix_st),
            PillarMetric("VIX_RATIO", "VIX ÷ VIX3M", vix_ratio_val, "", vix_ratio_as_of, ratio_st),
            PillarMetric("SKEW", "CBOE SKEW", skew_val, "", skew_as_of, skew_st),
            PillarMetric(
                "TAIL_RISK_STATE",
                "尾部状态",
                None,
                "",
                vix_ratio_as_of or vix_as_of or skew_as_of,
                vol_state,
                detail=f"{tail_code}:{tail_label}",
            ),
        ),
    )

    # --- Pillar 3: credit_funding (信用与融资) ---
    hy_val = _finite_round(hy_oas_vis[-1][1], 2) if hy_oas_vis else None
    hy_as_of = hy_oas_vis[-1][0] if hy_oas_vis else None
    hy_st = _classify_hy_oas_series(hy_oas_vis)
    if hy_st == "unknown" and baa10y_vis:
        hy_st = _classify_baa10y_fallback(baa10y_vis[-1][1])
    else:
        pass
    hyg_ief_val = _finite_round(hyg_ief_vis[-1][1], 4) if hyg_ief_vis else None
    hyg_ief_as_of = hyg_ief_vis[-1][0] if hyg_ief_vis else None
    hyg_st = _classify_hyg_ief_series(hyg_ief_vis)
    fund_st = _funding_state_to_pillar(funding_state)
    sofr_med = _finite_round(sofr_iorb_5d_median_bp, 1)
    sofr_st: PillarState = (
        "unknown"
        if sofr_med is None
        else ("high" if sofr_med > 5.0 else "alert" if sofr_med > 0.0 else "normal")
    )
    credit_state = _worst_state((hy_st, hyg_st, fund_st, sofr_st))
    fund_label_map = {
        "ample": "融资充裕",
        "tightening": "融资边际收紧",
        "stressed": "融资承压",
        "unknown": "融资状态未知",
    }
    fund_text = fund_label_map.get(funding_state or "unknown", "融资状态未知")
    credit_summary = (
        "数据不足"
        if credit_state == "unknown"
        else f"HY OAS {'—' if hy_val is None else f'{hy_val:.2f}%'} · "
        f"SOFR−IORB 5d {'—' if sofr_med is None else f'{sofr_med:+.1f}bp'} · {fund_text}"
    )
    credit_pillar = PillarReading(
        key="credit_funding",
        title="信用与融资",
        state=credit_state,
        state_label=PILLAR_STATE_LABELS[credit_state],
        summary=credit_summary,
        metrics=(
            PillarMetric("HY_OAS", "高收益债利差 HY OAS", hy_val, "%", hy_as_of, hy_st),
            PillarMetric("HYG_IEF", "HYG ÷ IEF", hyg_ief_val, "", hyg_ief_as_of, hyg_st),
            PillarMetric(
                "SOFR_IORB_5D_MEDIAN",
                "SOFR − IORB 5日均值/中位",
                sofr_med,
                "bp",
                sofr_as_of,
                sofr_st,
            ),
            PillarMetric(
                "FUNDING_STATE",
                "隔夜融资状态",
                None,
                "",
                sofr_as_of,
                fund_st,
                detail=funding_state or "unknown",
            ),
        ),
    )

    # --- Pillar 4: rates_carry (利率与套息) ---
    us10y_val = _finite_round(us10y_vis[-1][1], 2) if us10y_vis else None
    us10y_as_of = us10y_vis[-1][0] if us10y_vis else None
    real10y_val = _finite_round(real10y_vis[-1][1], 2) if real10y_vis else None
    real10y_as_of = real10y_vis[-1][0] if real10y_vis else None
    delta_real10y_63d = _finite_round(change(real10y_vis, 63, "diff"), 2)
    move_val = _finite_round(move_vis[-1][1], 2) if move_vis else None
    move_as_of = move_vis[-1][0] if move_vis else None
    usdjpy_val = _finite_round(usdjpy_vis[-1][1], 2) if usdjpy_vis else None
    usdjpy_as_of = usdjpy_vis[-1][0] if usdjpy_vis else None
    dxy_val = _finite_round(dxy_vis[-1][1], 2) if dxy_vis else None
    dxy_as_of = dxy_vis[-1][0] if dxy_vis else None

    real_lvl_st: PillarState = (
        "unknown" if real10y_val is None else ("alert" if real10y_val >= 2.25 else "normal")
    )
    delta_real_st = _classify_delta_real10y(delta_real10y_63d)
    move_st = _classify_move(move_val)
    usdjpy_st = _classify_usdjpy_series(usdjpy_vis)
    dxy_st = _classify_dxy_series(dxy_vis)
    us10y_st: PillarState = "normal" if us10y_val is not None else "unknown"
    rates_state = _worst_state((us10y_st, real_lvl_st, delta_real_st, move_st, usdjpy_st, dxy_st))
    rates_summary = (
        "数据不足"
        if rates_state == "unknown"
        else f"10Y实利 {'—' if real10y_val is None else f'{real10y_val:.2f}%'} "
        f"(63d {'—' if delta_real10y_63d is None else f'{delta_real10y_63d:+.2f}pp'}) · "
        f"MOVE {'—' if move_val is None else f'{move_val:.1f}'} · "
        f"USDJPY {'—' if usdjpy_val is None else f'{usdjpy_val:.1f}'}"
    )
    rates_pillar = PillarReading(
        key="rates_carry",
        title="利率与套息",
        state=rates_state,
        state_label=PILLAR_STATE_LABELS[rates_state],
        summary=rates_summary,
        metrics=(
            PillarMetric("US10Y", "10年美债收益率", us10y_val, "%", us10y_as_of, us10y_st),
            PillarMetric(
                "REAL10Y", "10年实际利率 REAL10Y", real10y_val, "%", real10y_as_of, real_lvl_st
            ),
            PillarMetric(
                "DELTA_REAL10Y_63D",
                "ΔREAL10Y (63日)",
                delta_real10y_63d,
                "pp",
                real10y_as_of,
                delta_real_st,
            ),
            PillarMetric("MOVE", "MOVE 美债波动率", move_val, "", move_as_of, move_st),
            PillarMetric("USDJPY", "美元兑日元 USDJPY", usdjpy_val, "", usdjpy_as_of, usdjpy_st),
            PillarMetric("DXY", "美元指数 DXY", dxy_val, "", dxy_as_of, dxy_st),
        ),
    )

    overall_state = _worst_state(
        (trend_pillar.state, vol_pillar.state, credit_pillar.state, rates_pillar.state)
    )
    regime_label = _compose_regime_label(
        trend_pillar, vol_pillar, credit_pillar, rates_pillar, overall_state
    )
    return FourPillarsSnapshot(
        as_of=as_of,
        overall_state=overall_state,
        regime_label=regime_label,
        trend_breadth=trend_pillar,
        vol_tail=vol_pillar,
        credit_funding=credit_pillar,
        rates_carry=rates_pillar,
    )


def build_slow_cycle_footnote(
    spx_cape: Series,
    real10y: Series,
    *,
    as_of: str | None,
) -> SlowCycleSnapshot:
    """Build strictly causal non-timing slow-cycle valuation footnote (CAPE & SPX ERP)."""
    cape_vis = filter_causal(spx_cape, "monthly_next_15th", as_of)
    real_vis = filter_causal(real10y, "t1", as_of)
    cape_val = _finite_round(cape_vis[-1][1], 2) if cape_vis and cape_vis[-1][1] > 0.0 else None
    cape_as_of = cape_vis[-1][0] if cape_val is not None else None
    cape_pct = (
        expanding_percentile_latest(cape_vis, CAPE_PERCENTILE_MIN_OBS)
        if cape_val is not None
        else None
    )
    if cape_val is not None and cape_val > 0.0 and real_vis:
        real_val = real_vis[-1][1]
        erp_val = _finite_round(100.0 / cape_val - real_val, 2)
        erp_as_of = real_vis[-1][0]
    else:
        erp_val = None
        erp_as_of = None
    return SlowCycleSnapshot(
        cape=cape_val,
        cape_as_of=cape_as_of,
        cape_percentile=cape_pct,
        spx_erp_pct=erp_val,
        spx_erp_as_of=erp_as_of,
    )


@dataclass(frozen=True)
class CoOccurrenceMetrics:
    vix: float | None
    hy_oas: float | None
    real10y: float | None
    move: float | None
    spx_dd_63d: float | None


@dataclass(frozen=True)
class PointInTimeMacroState:
    date: str | None
    trend_breadth: PillarState
    vol_tail: PillarState
    credit_funding: PillarState
    rates_carry: PillarState
    metrics: CoOccurrenceMetrics


def evaluate_point_in_time_pillars(
    target_date: str | None,
    *,
    spx: Series,
    spy: Series,
    qqq: Series,
    rsp: Series,
    vix: Series,
    vix3m: Series,
    skew: Series,
    hy_oas: Series,
    baa10y: Series,
    hyg_ief: Series,
    us10y: Series,
    real10y: Series,
    move: Series,
    usdjpy: Series,
    sofr_iorb_5d_series: Series = (),
) -> PointInTimeMacroState:
    """Evaluate strictly point-in-time 4-pillar states & key metrics on `target_date`."""
    spx_vis = filter_causal(spx, "t0", target_date)
    vix_vis = filter_causal(vix, "t0", target_date)
    hy_vis = filter_causal(hy_oas, "t1", target_date)
    real_vis = filter_causal(real10y, "t1", target_date)
    move_vis = filter_causal(move, "t0", target_date)
    sofr_vis = filter_causal(sofr_iorb_5d_series, "t1", target_date)
    sofr_val = sofr_vis[-1][1] if sofr_vis else None
    sofr_day = sofr_vis[-1][0] if sofr_vis else None
    snap = evaluate_four_pillars(
        as_of=target_date,
        spx=spx_vis,
        spy=spy,
        qqq=qqq,
        rsp=rsp,
        vix=vix_vis,
        vix3m=vix3m,
        skew=skew,
        hy_oas=hy_vis,
        baa10y=baa10y,
        hyg_ief=hyg_ief,
        us10y=us10y,
        real10y=real_vis,
        move=move_vis,
        usdjpy=usdjpy,
        sofr_iorb_5d_median_bp=sofr_val,
        sofr_as_of=sofr_day,
    )
    metrics = CoOccurrenceMetrics(
        vix=_finite_round(vix_vis[-1][1], 2) if vix_vis else None,
        hy_oas=_finite_round(hy_vis[-1][1], 2) if hy_vis else None,
        real10y=_finite_round(real_vis[-1][1], 2) if real_vis else None,
        move=_finite_round(move_vis[-1][1], 2) if move_vis else None,
        spx_dd_63d=trailing_drawdown_pct(spx_vis, 63),
    )
    return PointInTimeMacroState(
        date=target_date,
        trend_breadth=snap.trend_breadth.state,
        vol_tail=snap.vol_tail.state,
        credit_funding=snap.credit_funding.state,
        rates_carry=snap.rates_carry.state,
        metrics=metrics,
    )


class _CausalIndexedSeries:
    """Pre-indexed causal series supporting O(log N) trailing slices with zero lookahead."""

    __slots__ = ("_avail", "_series")

    def __init__(self, points: Sequence[tuple[str, float]], avail_rule: AvailRule) -> None:
        cleaned = clean_series(points)
        self._series: Series = cleaned
        if avail_rule == "t0":
            self._avail: list[str] = [d for d, _ in cleaned]
        else:
            self._avail = [available_on(d, avail_rule) for d, _ in cleaned]

    def tail_as_of(self, target_date: str | None, max_points: int = 300) -> Series:
        if not self._series:
            return []
        else:
            pass
        if target_date is None:
            end = len(self._series)
        else:
            end = bisect.bisect_right(self._avail, target_date[:10])
        if end <= 0:
            return []
        else:
            start = max(0, end - max_points)
            return self._series[start:end]


class PointInTimeMacroIndex:
    """Pre-indexed macro bundle for fast O(log N) causal 4-pillar lookups across many dates."""

    def __init__(
        self,
        *,
        spx: Series,
        spy: Series,
        qqq: Series,
        rsp: Series,
        vix: Series,
        vix3m: Series,
        skew: Series,
        hy_oas: Series,
        baa10y: Series,
        hyg_ief: Series,
        us10y: Series,
        real10y: Series,
        move: Series,
        usdjpy: Series,
        sofr_iorb_5d_series: Series = (),
    ) -> None:
        self._spx = _CausalIndexedSeries(spx, "t0")
        self._spy = _CausalIndexedSeries(spy, "t0")
        self._qqq = _CausalIndexedSeries(qqq, "t0")
        self._rsp = _CausalIndexedSeries(rsp, "t0")
        self._vix = _CausalIndexedSeries(vix, "t0")
        self._vix3m = _CausalIndexedSeries(vix3m, "t0")
        self._skew = _CausalIndexedSeries(skew, "t0")
        self._hy_oas = _CausalIndexedSeries(hy_oas, "t1")
        self._baa10y = _CausalIndexedSeries(baa10y, "t1")
        self._hyg_ief = _CausalIndexedSeries(hyg_ief, "t0")
        self._us10y = _CausalIndexedSeries(us10y, "t0")
        self._real10y = _CausalIndexedSeries(real10y, "t1")
        self._move = _CausalIndexedSeries(move, "t0")
        self._usdjpy = _CausalIndexedSeries(usdjpy, "t0")
        self._sofr = _CausalIndexedSeries(sofr_iorb_5d_series, "t1")

    def evaluate(self, target_date: str | None) -> PointInTimeMacroState:
        return evaluate_point_in_time_pillars(
            target_date,
            spx=self._spx.tail_as_of(target_date),
            spy=self._spy.tail_as_of(target_date),
            qqq=self._qqq.tail_as_of(target_date),
            rsp=self._rsp.tail_as_of(target_date),
            vix=self._vix.tail_as_of(target_date),
            vix3m=self._vix3m.tail_as_of(target_date),
            skew=self._skew.tail_as_of(target_date),
            hy_oas=self._hy_oas.tail_as_of(target_date),
            baa10y=self._baa10y.tail_as_of(target_date),
            hyg_ief=self._hyg_ief.tail_as_of(target_date),
            us10y=self._us10y.tail_as_of(target_date),
            real10y=self._real10y.tail_as_of(target_date),
            move=self._move.tail_as_of(target_date),
            usdjpy=self._usdjpy.tail_as_of(target_date),
            sofr_iorb_5d_series=self._sofr.tail_as_of(target_date),
        )


_PILLAR_SEVERITY: Mapping[PillarState, int] = {"normal": 0, "alert": 1, "high": 2}
_METRIC_SIMILARITY_SCALES: tuple[tuple[str, float], ...] = (
    ("vix", 8.0),
    ("hy_oas", 1.5),
    ("real10y", 1.0),
    ("move", 30.0),
    ("spx_dd_63d", 6.0),
)


def compute_co_occurrence_similarity(
    today: PointInTimeMacroState,
    historical: PointInTimeMacroState,
) -> float:
    """Causal similarity `[0.0, 1.0]` combining 4-pillar agreement and macro metric distance."""
    pillar_scores: list[float] = []
    for a_st, b_st in (
        (today.trend_breadth, historical.trend_breadth),
        (today.vol_tail, historical.vol_tail),
        (today.credit_funding, historical.credit_funding),
        (today.rates_carry, historical.rates_carry),
    ):
        if a_st in _PILLAR_SEVERITY and b_st in _PILLAR_SEVERITY:
            dist = abs(_PILLAR_SEVERITY[a_st] - _PILLAR_SEVERITY[b_st])
            pillar_scores.append(1.0 if dist == 0 else 0.5 if dist == 1 else 0.0)
        else:
            pass

    metric_scores: list[float] = []
    for attr, scale in _METRIC_SIMILARITY_SCALES:
        a_val = getattr(today.metrics, attr)
        b_val = getattr(historical.metrics, attr)
        if a_val is not None and b_val is not None:
            metric_scores.append(math.exp(-abs(a_val - b_val) / scale))
        else:
            pass

    weighted_sum = 0.0
    total_weight = 0.0
    if pillar_scores:
        weighted_sum += 0.60 * (sum(pillar_scores) / len(pillar_scores))
        total_weight += 0.60
    else:
        pass
    if metric_scores:
        weighted_sum += 0.40 * (sum(metric_scores) / len(metric_scores))
        total_weight += 0.40
    else:
        pass

    if total_weight <= 0.0:
        return 0.0
    else:
        score = max(0.0, min(1.0, weighted_sum / total_weight))
        return round(score, 3)


@dataclass(frozen=True)
class RegimeZone:
    start: str
    end: str
    level: PillarState
    label: str


@dataclass(frozen=True)
class SpxRegimeSeries:
    dates: tuple[str, ...]
    spx_close: tuple[float, ...]
    sma200: tuple[float | None, ...]
    regime_zones: tuple[RegimeZone, ...]


def merge_regime_zones(
    dates: Sequence[str],
    levels: Sequence[str],
    labels: Mapping[str, str],
) -> list[tuple[str, str, str, str]]:
    """Merge contiguous equal-level dates into `(start, end, level, label)` spans."""
    if not dates or len(dates) != len(levels):
        return []
    else:
        pass
    zones: list[tuple[str, str, str, str]] = []
    cur_start = dates[0]
    cur_end = dates[0]
    cur_level = levels[0]
    for d, lvl in zip(dates[1:], levels[1:], strict=True):
        if lvl == cur_level:
            cur_end = d
        else:
            zones.append((cur_start, cur_end, cur_level, labels.get(cur_level, cur_level)))
            cur_start = d
            cur_end = d
            cur_level = lvl
    zones.append((cur_start, cur_end, cur_level, labels.get(cur_level, cur_level)))
    return zones


def build_spx_regime_series(
    spx: Series,
    *,
    vix: Series,
    hy_oas: Series,
    baa10y: Series = (),
    vix_ratio: Series = (),
    as_of: str | None = None,
    start_date: str | None = None,
) -> SpxRegimeSeries:
    """Compute causal SPX close, SMA200, and historical regime zones over `[start_date, as_of]`."""
    spx_vis = filter_causal(spx, "t0", as_of)
    if not spx_vis:
        return SpxRegimeSeries(dates=(), spx_close=(), sma200=(), regime_zones=())
    else:
        pass

    vix_vis = filter_causal(vix, "t0", as_of)
    ratio_vis = filter_causal(vix_ratio, "t0", as_of)
    hy_vis = filter_causal(hy_oas, "t1", as_of)
    baa_vis = filter_causal(baa10y, "t1", as_of)

    # Pre-tag FRED observations with their causal availability date so streaming lookup is O(N).
    hy_avail: list[tuple[str, float, PillarState]] = []
    for idx, (d, v) in enumerate(hy_vis):
        if v > 5.0:
            st: PillarState = "high"
        elif v >= 3.5 or (idx >= 20 and v - hy_vis[idx - 20][1] > 0.5):
            st = "alert"
        else:
            st = "normal"
        hy_avail.append((available_on(d, "t1"), v, st))

    baa_avail: list[tuple[str, PillarState]] = [
        (available_on(d, "t1"), _classify_baa10y_fallback(v)) for d, v in baa_vis
    ]

    vix_ptr = 0
    ratio_ptr = 0
    hy_ptr = 0
    baa_ptr = 0
    cur_vix: float | None = None
    cur_ratio: float | None = None
    cur_hy_st: PillarState = "unknown"
    cur_baa_st: PillarState = "unknown"

    rolling_sum = 0.0
    out_dates: list[str] = []
    out_closes: list[float] = []
    out_sma200: list[float | None] = []
    out_levels: list[PillarState] = []

    for i, (d, close) in enumerate(spx_vis):
        rolling_sum += close
        if i >= 200:
            rolling_sum -= spx_vis[i - 200][1]
        else:
            pass
        sma_val: float | None = round(rolling_sum / 200.0, 2) if i >= 199 else None

        peak_63 = max(v for _, v in spx_vis[max(0, i - 62) : i + 1])
        dd_63 = ((close / peak_63) - 1.0) * 100.0 if peak_63 > 0.0 else 0.0

        while vix_ptr < len(vix_vis) and vix_vis[vix_ptr][0] <= d:
            cur_vix = vix_vis[vix_ptr][1]
            vix_ptr += 1
        while ratio_ptr < len(ratio_vis) and ratio_vis[ratio_ptr][0] <= d:
            cur_ratio = ratio_vis[ratio_ptr][1]
            ratio_ptr += 1
        while hy_ptr < len(hy_avail) and hy_avail[hy_ptr][0] <= d:
            cur_hy_st = hy_avail[hy_ptr][2]
            hy_ptr += 1
        while baa_ptr < len(baa_avail) and baa_avail[baa_ptr][0] <= d:
            cur_baa_st = baa_avail[baa_ptr][1]
            baa_ptr += 1

        vix_st = _classify_vix(cur_vix)
        ratio_st = _classify_vix_ratio(cur_ratio)
        vol_flag = _worst_state((vix_st, ratio_st))
        credit_flag = cur_hy_st if cur_hy_st != "unknown" else cur_baa_st

        if (sma_val is not None and close < sma_val) or dd_63 <= -10.0:
            dd_flag: PillarState = "high"
        elif dd_63 <= -5.0:
            dd_flag = "alert"
        else:
            dd_flag = "normal"

        if (
            credit_flag == "high"
            or (dd_flag == "high" and vol_flag == "high")
            or (cur_vix is not None and cur_vix >= 30.0)
        ):
            day_lvl: PillarState = "high"
        elif dd_flag != "normal" or vol_flag in ("alert", "high") or credit_flag == "alert":
            day_lvl = "alert"
        else:
            day_lvl = "normal"

        if start_date is None or d >= start_date:
            out_dates.append(d)
            out_closes.append(round(close, 2))
            out_sma200.append(sma_val)
            out_levels.append(day_lvl)
        else:
            pass

    merged = merge_regime_zones(out_dates, out_levels, REGIME_ZONE_LABELS)
    zones = tuple(
        RegimeZone(start=st, end=en, level=lvl, label=lbl)  # type: ignore[arg-type]
        for st, en, lvl, lbl in merged
    )
    return SpxRegimeSeries(
        dates=tuple(out_dates),
        spx_close=tuple(out_closes),
        sma200=tuple(out_sma200),
        regime_zones=zones,
    )


@dataclass(frozen=True)
class YieldCurveSnapshot:
    tenors: tuple[str, ...]
    today: tuple[float | None, ...]
    ago_1m: tuple[float | None, ...]
    ago_1y: tuple[float | None, ...]
    spread_dates: tuple[str, ...]
    spread_2s10s: tuple[float | None, ...]
    spread_3m10s: tuple[float | None, ...]


def _value_on_or_before(
    series: Series, target_day: str | None, *, max_lag_days: int = 14
) -> float | None:
    if not series or target_day is None:
        return None
    else:
        pass
    dates_only = [d for d, _ in series]
    pos = bisect.bisect_right(dates_only, target_day) - 1
    if pos < 0:
        return None
    else:
        pass
    obs_day, val = series[pos]
    lag = (date.fromisoformat(target_day) - date.fromisoformat(obs_day)).days
    if lag > max_lag_days:
        return None
    else:
        return round(val, 4)


def build_yield_curve_snapshot(
    *,
    us3m: Series,
    us2y: Series,
    us5y: Series,
    us10y: Series,
    us30y: Series,
    as_of: str | None = None,
    start_date: str | None = None,
) -> YieldCurveSnapshot:
    """Build causal Treasury yield curve snapshots (`today`, `1M ago`, `1Y ago`) and spreads."""
    s3m = filter_causal(us3m, "t0", as_of)
    s2y = filter_causal(us2y, "t1", as_of)
    s5y = filter_causal(us5y, "t0", as_of)
    s10y = filter_causal(us10y, "t0", as_of)
    s30y = filter_causal(us30y, "t0", as_of)

    ref_as_of = as_of
    if ref_as_of is None:
        cand_days = [s[-1][0] for s in (s3m, s2y, s5y, s10y, s30y) if s]
        ref_as_of = max(cand_days) if cand_days else None
    else:
        pass

    if ref_as_of is not None:
        ref_dt = date.fromisoformat(ref_as_of[:10])
        day_1m: str | None = (ref_dt - timedelta(days=30)).isoformat()
        day_1y: str | None = (ref_dt - timedelta(days=365)).isoformat()
    else:
        day_1m = None
        day_1y = None

    tenors = ("3M", "2Y", "5Y", "10Y", "30Y")
    ordered = (s3m, s2y, s5y, s10y, s30y)
    today_vals = tuple(_value_on_or_before(s, ref_as_of) for s in ordered)
    ago_1m_vals = tuple(_value_on_or_before(s, day_1m) for s in ordered)
    ago_1y_vals = tuple(_value_on_or_before(s, day_1y) for s in ordered)

    sp_2s10s = dict(spread(s10y, s2y))
    sp_3m10s = dict(spread(s10y, s3m))
    all_dates = sorted(
        d for d in (set(sp_2s10s) | set(sp_3m10s)) if start_date is None or d >= start_date
    )
    vals_2s10s = tuple(round(sp_2s10s[d], 4) if d in sp_2s10s else None for d in all_dates)
    vals_3m10s = tuple(round(sp_3m10s[d], 4) if d in sp_3m10s else None for d in all_dates)
    return YieldCurveSnapshot(
        tenors=tenors,
        today=today_vals,
        ago_1m=ago_1m_vals,
        ago_1y=ago_1y_vals,
        spread_dates=tuple(all_dates),
        spread_2s10s=vals_2s10s,
        spread_3m10s=vals_3m10s,
    )


@dataclass(frozen=True)
class CreditSpreadsSeries:
    dates: tuple[str, ...]
    hy_oas: tuple[float | None, ...]
    baa10y: tuple[float | None, ...]
    hy_oas_p20: tuple[float | None, ...]
    hy_oas_p50: tuple[float | None, ...]
    hy_oas_p80: tuple[float | None, ...]


def build_credit_spreads_series(
    *,
    hy_oas: Series,
    baa10y: Series,
    as_of: str | None = None,
    start_date: str | None = None,
    min_obs: int = CREDIT_PERCENTILE_MIN_OBS,
) -> CreditSpreadsSeries:
    """Build causal HY OAS, BAA10Y, and expanding causal HY OAS percentiles `(p20, p50, p80)`."""
    hy_vis = filter_causal(hy_oas, "t1", as_of)
    baa_vis = filter_causal(baa10y, "t1", as_of)
    hy_map = dict(hy_vis)
    baa_map = dict(baa_vis)
    pct_map = {
        d: (p20, p50, p80) for d, p20, p50, p80 in expanding_quantiles(hy_vis, min_obs=min_obs)
    }
    all_dates = sorted(
        d for d in (set(hy_map) | set(baa_map)) if start_date is None or d >= start_date
    )
    return CreditSpreadsSeries(
        dates=tuple(all_dates),
        hy_oas=tuple(round(hy_map[d], 4) if d in hy_map else None for d in all_dates),
        baa10y=tuple(round(baa_map[d], 4) if d in baa_map else None for d in all_dates),
        hy_oas_p20=tuple(pct_map[d][0] if d in pct_map else None for d in all_dates),
        hy_oas_p50=tuple(pct_map[d][1] if d in pct_map else None for d in all_dates),
        hy_oas_p80=tuple(pct_map[d][2] if d in pct_map else None for d in all_dates),
    )


@dataclass(frozen=True)
class FedBalanceSheetSeries:
    """Standalone honest H.4.1 components in `$T` alongside `spx_close` (zero synthetic index)."""

    dates: tuple[str, ...]
    walcl_t: tuple[float | None, ...]
    wresbal_t: tuple[float | None, ...]
    wdtgal_t: tuple[float | None, ...]
    rrpontsyd_t: tuple[float | None, ...]
    spx_close: tuple[float | None, ...]


def build_fed_balance_sheet_series(
    *,
    walcl: Series,
    wresbal: Series,
    wdtgal: Series,
    rrpontsyd: Series,
    spx: Series,
    as_of: str | None = None,
    start_date: str | None = None,
) -> FedBalanceSheetSeries:
    """Build causally aligned standalone Fed H.4.1 balance-sheet components in `$T` + `spx_close`.

    Honest balance-sheet invariant: NEVER subtracts TGA or ON RRP from WALCL into a synthetic
    liquidity scalar; emits each H.4.1 / NY Fed series on its own causal scale (`$T`).
    """
    walcl_vis = filter_causal(walcl, "h41_wed_to_fri", as_of)
    wresbal_vis = filter_causal(wresbal, "h41_wed_to_fri", as_of)
    wdtgal_vis = filter_causal(wdtgal, "h41_wed_to_fri", as_of)
    rrp_vis = filter_causal(rrpontsyd, "t1", as_of)
    spx_vis = filter_causal(spx, "t0", as_of)

    walcl_map = {d: round(v / MILLIONS_PER_TRILLION, 4) for d, v in walcl_vis}
    wresbal_map = {d: round(v / MILLIONS_PER_TRILLION, 4) for d, v in wresbal_vis}
    wdtgal_map = {d: round(v / MILLIONS_PER_TRILLION, 4) for d, v in wdtgal_vis}
    rrp_map = {d: round(v / BILLIONS_PER_TRILLION, 4) for d, v in rrp_vis}
    spx_map = {d: round(v, 2) for d, v in spx_vis}

    h41_dates = set(walcl_map) | set(wresbal_map) | set(wdtgal_map)
    base_dates = h41_dates if h41_dates else set(rrp_map)
    all_dates = sorted(d for d in base_dates if start_date is None or d >= start_date)

    return FedBalanceSheetSeries(
        dates=tuple(all_dates),
        walcl_t=tuple(walcl_map.get(d) for d in all_dates),
        wresbal_t=tuple(wresbal_map.get(d) for d in all_dates),
        wdtgal_t=tuple(wdtgal_map.get(d) for d in all_dates),
        rrpontsyd_t=tuple(rrp_map.get(d) for d in all_dates),
        spx_close=tuple(spx_map.get(d) for d in all_dates),
    )
