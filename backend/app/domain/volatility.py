"""Volatility IV term structure, historical percentiles, and ETF intraday flow proxy.

Strictly pure Python with zero I/O. Every metric accepts an optional `as_of` cutoff for
point-in-time evaluation and preserves missing values as `None` (never zero-filled or carried).
"""

from dataclasses import dataclass
from typing import Literal

from app.domain import market
from app.domain.market import ChangeMode, Series

VERSION = "volatility-v1"
WINDOW_1Y = 252
MIN_OBS_1Y = 200
WINDOW_5Y = 1260
MIN_OBS_5Y = 1000
FLOW_SUM_WINDOW = 5

CurveRegime = Literal["contango", "flat", "backwardation", "unknown"]
FlowKind = Literal["block_active_flow_proxy"]
FLOW_KIND: FlowKind = "block_active_flow_proxy"


@dataclass(frozen=True)
class IvPoint:
    key: str
    label: str
    source: str
    as_of: str | None
    value: float | None
    change_1d: float | None
    change_1w: float | None
    change_1m: float | None
    pct_1y: float | None
    pct_5y: float | None
    obs_count: int


@dataclass(frozen=True)
class TermRatio:
    key: str
    label: str
    as_of: str | None
    ratio: float | None
    spread: float | None
    inverted: bool | None
    pct_1y: float | None
    pct_5y: float | None
    obs_count: int


@dataclass(frozen=True)
class FlowSnapshot:
    date: str
    large_in: float
    large_out: float
    medium_in: float
    medium_out: float
    small_in: float
    small_out: float


@dataclass(frozen=True)
class EtfFlowSummary:
    symbol: str
    label: str
    flow_kind: FlowKind
    as_of: str | None
    large_in: float | None
    large_out: float | None
    large_net: float | None
    large_net_5d: float | None
    total_net: float | None
    large_share_pct: float | None
    sessions: int


def truncate(series: Series, as_of: str | None) -> Series:
    """Return observations on or before `as_of` (strict point-in-time cutoff)."""
    if as_of is None:
        return list(series)
    else:
        return [(d, v) for d, v in series if d <= as_of]


def percentile_rank(
    series: Series,
    window: int,
    min_obs: int,
    *,
    as_of: str | None = None,
) -> float | None:
    """Empirical percentile rank in [0, 100] of the latest point over the trailing `window`."""
    if window <= 0 or min_obs <= 0:
        raise ValueError("window and min_obs must be positive")
    else:
        pass
    pts = truncate(series, as_of)
    tail = [v for _, v in pts[-window:]]
    if len(tail) < min_obs:
        return None
    else:
        pass
    latest = tail[-1]
    rank = 100.0 * sum(1 for v in tail if v <= latest) / len(tail)
    return round(rank, 2)


def iv_point(
    key: str,
    label: str,
    source: str,
    series: Series,
    *,
    as_of: str | None = None,
    change_mode: ChangeMode = "diff",
) -> IvPoint:
    """Compute latest IV reading, 1D/1W/1M changes, and 1Y/5Y historical percentiles."""
    pts = truncate(series, as_of)
    if not pts:
        return IvPoint(key, label, source, None, None, None, None, None, None, None, 0)
    else:
        pass
    latest_day, latest_val = pts[-1]
    c1d = market.change(pts, 1, change_mode)
    c1w = market.change(pts, 5, change_mode)
    c1m = market.change(pts, 21, change_mode)
    return IvPoint(
        key=key,
        label=label,
        source=source,
        as_of=latest_day,
        value=round(latest_val, 4),
        change_1d=round(c1d, 4) if c1d is not None else None,
        change_1w=round(c1w, 4) if c1w is not None else None,
        change_1m=round(c1m, 4) if c1m is not None else None,
        pct_1y=percentile_rank(pts, WINDOW_1Y, MIN_OBS_1Y),
        pct_5y=percentile_rank(pts, WINDOW_5Y, MIN_OBS_5Y),
        obs_count=len(pts),
    )


def term_ratio(
    key: str,
    label: str,
    near: Series,
    far: Series,
    *,
    as_of: str | None = None,
) -> TermRatio:
    """Compute exact-date aligned `near / far` ratio, `near - far` spread, inversion, and pcts."""
    near_pts = truncate(near, as_of)
    far_pts = truncate(far, as_of)
    ratios = market.ratio(near_pts, far_pts)
    if not ratios:
        return TermRatio(key, label, None, None, None, None, None, None, 0)
    else:
        pass
    spread_by_day = dict(market.spread(near_pts, far_pts))
    latest_day, latest_ratio = ratios[-1]
    latest_spread = spread_by_day.get(latest_day)
    return TermRatio(
        key=key,
        label=label,
        as_of=latest_day,
        ratio=round(latest_ratio, 4),
        spread=round(latest_spread, 4) if latest_spread is not None else None,
        inverted=latest_ratio > 1.0,
        pct_1y=percentile_rank(ratios, WINDOW_1Y, MIN_OBS_1Y),
        pct_5y=percentile_rank(ratios, WINDOW_5Y, MIN_OBS_5Y),
        obs_count=len(ratios),
    )


def curve_regime(ratios: list[TermRatio]) -> tuple[CurveRegime, str]:
    """Classify IV term structure regime from VIX9D/VIX and VIX/VIX3M ratios."""
    by_key = {item.key: item for item in ratios}
    core = by_key.get("VIX_VIX3M")
    short = by_key.get("VIX9D_VIX")
    if core is None or core.ratio is None:
        return "unknown", "缺少 VIX / VIX3M 对齐数据，无法判定期限结构状态"
    else:
        pass
    short_spike = short is not None and short.ratio is not None and short.ratio > 1.05
    if core.ratio > 1.0 or (short_spike and core.ratio >= 0.98):
        return (
            "backwardation",
            "期限结构倒挂（Backwardation）：近端隐含波动高于远端，短期波动风险显著抬升",
        )
    elif core.ratio >= 0.95:
        return "flat", "期限结构趋平（Flat）：VIX ÷ VIX3M 处于 0.95–1.00 过渡警戒区"
    else:
        return "contango", "正常升水（Contango）：远端隐含波动高于近端，短期波动结构平稳"


def etf_flow_proxy(
    symbol: str,
    label: str,
    rows: list[FlowSnapshot],
    *,
    as_of: str | None = None,
    recent_sessions: list[str] | None = None,
) -> EtfFlowSummary:
    """Summarize Longbridge intraday block/active flow proxy for one ETF (strictly point-in-time).

    When `recent_sessions` (e.g. SPY's trading-day calendar) is provided, `large_net_5d` is
    computed ONLY when all 5 trailing sessions are present without gaps. Never substitutes for
    official primary-market ETF creation/redemption flows.
    """
    pts = [r for r in rows if as_of is None or r.date <= as_of]
    if not pts:
        return EtfFlowSummary(
            symbol=symbol,
            label=label,
            flow_kind=FLOW_KIND,
            as_of=None,
            large_in=None,
            large_out=None,
            large_net=None,
            large_net_5d=None,
            total_net=None,
            large_share_pct=None,
            sessions=0,
        )
    else:
        pass
    latest = pts[-1]
    large_net = latest.large_in - latest.large_out
    total_in = latest.large_in + latest.medium_in + latest.small_in
    total_out = latest.large_out + latest.medium_out + latest.small_out
    total_net = total_in - total_out
    turnover = total_in + total_out
    large_share = (
        round(100.0 * (latest.large_in + latest.large_out) / turnover, 2) if turnover > 0 else None
    )
    if recent_sessions is not None:
        window_days = [d for d in recent_sessions if as_of is None or d <= as_of][-FLOW_SUM_WINDOW:]
        by_day = {r.date: r.large_in - r.large_out for r in pts}
        if len(window_days) == FLOW_SUM_WINDOW and all(d in by_day for d in window_days):
            large_net_5d: float | None = round(sum(by_day[d] for d in window_days), 2)
        else:
            large_net_5d = None
    elif len(pts) >= FLOW_SUM_WINDOW:
        large_net_5d = round(sum(r.large_in - r.large_out for r in pts[-FLOW_SUM_WINDOW:]), 2)
    else:
        large_net_5d = None
    return EtfFlowSummary(
        symbol=symbol,
        label=label,
        flow_kind=FLOW_KIND,
        as_of=latest.date,
        large_in=round(latest.large_in, 2),
        large_out=round(latest.large_out, 2),
        large_net=round(large_net, 2),
        large_net_5d=large_net_5d,
        total_net=round(total_net, 2),
        large_share_pct=large_share,
        sessions=len(pts),
    )
