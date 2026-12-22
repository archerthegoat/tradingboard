"""Volatility IV term structure, historical percentiles, and ETF intraday flow proxy.

Strictly pure Python with zero I/O. Every metric accepts an optional `as_of` cutoff for
point-in-time evaluation and preserves missing values as `None` (never zero-filled or carried).
"""

import math
from collections.abc import Sequence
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
GexRegime = Literal["positive_dampening", "negative_amplifying", "neutral", "unavailable"]
RangeBandSource = Literal["gex_band_68", "raw_1sigma"]
PriorCheckStatus = Literal["in_band", "upper_exceed", "lower_exceed"]
IntradayBreach = Literal["none", "upper", "lower", "both", "unknown"]

EXPECTED_RANGE_BASIS = "gex_calibrated_statistical_dispersion_not_sr_wall"
EXPECTED_RANGE_MIN_REGIME_OBS = 60
EXPECTED_RANGE_HORIZONS: tuple[tuple[int, str, float], ...] = (
    (1, "1D（次日）", math.sqrt(252.0)),
    (5, "5D（周度）", math.sqrt(52.0)),
)


def classify_gex_regime(value_bn: float | None) -> GexRegime:
    """Classify unrounded SPX dealer net GEX ($B/1% move) into a discrete volatility regime."""
    if value_bn is None or not math.isfinite(value_bn):
        return "unavailable"
    elif value_bn < 0.0:
        return "negative_amplifying"
    elif value_bn >= 1.0:
        return "positive_dampening"
    else:
        return "neutral"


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


@dataclass(frozen=True)
class OhlcPoint:
    date: str
    close: float
    open: float | None = None
    high: float | None = None
    low: float | None = None


@dataclass(frozen=True)
class RangeBand:
    low: float
    high: float
    width_pct: float


@dataclass(frozen=True)
class StructureAnchors:
    ema20: float | None
    ma50: float | None
    ma200: float | None
    atr14_pct: float | None


@dataclass(frozen=True)
class ExpectedRangeHorizon:
    horizon_days: int
    label: str
    raw_sigma_pct: float
    raw_1sigma: RangeBand
    calibrated: bool
    regime_obs_count: int
    z_p68: float | None
    z_p80: float | None
    z_p90: float | None
    q16_z: float | None
    q84_z: float | None
    hist_in_1sigma_pct: float | None
    hist_in_1_5sigma_pct: float | None
    gex_band_68: RangeBand | None
    gex_tail_90: RangeBand | None
    calibration_note: str | None
    event_1d_iv_key: str | None = None
    event_1d_sigma_pct: float | None = None


@dataclass(frozen=True)
class Prior1dCheck:
    prior_as_of: str
    band_source: RangeBandSource
    band_low: float
    band_high: float
    actual_close: float
    actual_high: float | None
    actual_low: float | None
    realized_return_pct: float
    realized_z: float | None
    status: PriorCheckStatus
    intraday_breach: IntradayBreach


@dataclass(frozen=True)
class SymbolExpectedRange:
    symbol: str
    label: str
    as_of: str
    close: float
    iv_key: str
    iv_value: float
    iv_as_of: str
    gex_proxy: str | None
    gex_value_bn: float | None
    gex_as_of: str | None
    gex_regime: GexRegime
    basis: str
    anchors: StructureAnchors
    horizons: tuple[ExpectedRangeHorizon, ...]
    prior_1d_check: Prior1dCheck | None = None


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


def _round_clean(value: float, ndigits: int) -> float:
    rounded = round(value, ndigits)
    return 0.0 if rounded == 0.0 else rounded


def _quantile(sorted_vals: Sequence[float], q: float) -> float:
    """Linear-interpolated empirical quantile (Type 7) on a pre-sorted non-empty sequence."""
    n = len(sorted_vals)
    if n == 0:
        raise ValueError("sorted_vals must be non-empty")
    elif n == 1:
        return float(sorted_vals[0])
    else:
        pos = q * (n - 1)
        lo = int(math.floor(pos))
        hi = int(math.ceil(pos))
        if lo == hi:
            return float(sorted_vals[lo])
        else:
            frac = pos - lo
            return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac)


def _clean_positive_series(series: Series, cutoff: str) -> list[tuple[str, float]]:
    by_day: dict[str, float] = {}
    for d, v in series:
        day = d[:10]
        if day <= cutoff and math.isfinite(v) and float(v) > 0.0:
            by_day[day] = float(v)
        else:
            pass
    return sorted(by_day.items(), key=lambda item: item[0])


def _clean_finite_series(series: Series, cutoff: str) -> list[tuple[str, float]]:
    by_day: dict[str, float] = {}
    for d, v in series:
        day = d[:10]
        if day <= cutoff and math.isfinite(v):
            by_day[day] = float(v)
        else:
            pass
    return sorted(by_day.items(), key=lambda item: item[0])


def _make_band(low_raw: float, high_raw: float, close: float) -> RangeBand | None:
    if (
        not math.isfinite(low_raw)
        or not math.isfinite(high_raw)
        or not math.isfinite(close)
        or close <= 0.0
        or low_raw <= 0.0
        or low_raw >= high_raw
    ):
        return None
    else:
        low_r = _round_clean(low_raw, 2)
        high_r = _round_clean(high_raw, 2)
        if low_r <= 0.0 or low_r >= high_r:
            return None
        else:
            width_pct = _round_clean((high_raw - low_raw) / close * 100.0, 2)
            return RangeBand(low=low_r, high=high_r, width_pct=width_pct)


def _valid_ohlc(bar: OhlcPoint) -> bool:
    return (
        bar.high is not None
        and bar.low is not None
        and math.isfinite(bar.high)
        and math.isfinite(bar.low)
        and bar.high > 0.0
        and bar.low > 0.0
        and bar.high >= bar.low
    )


def _compute_structure_anchors(spot: Sequence[OhlcPoint]) -> StructureAnchors:
    closes = [b.close for b in spot]
    anchor_close = closes[-1]

    if len(closes) >= 20:
        ema = math.fsum(closes[:20]) / 20.0
        k = 2.0 / 21.0
        for close_val in closes[20:]:
            ema = close_val * k + ema * (1.0 - k)
        ema20: float | None = _round_clean(ema, 2)
    else:
        ema20 = None

    ma50: float | None = (
        _round_clean(math.fsum(closes[-50:]) / 50.0, 2) if len(closes) >= 50 else None
    )
    ma200: float | None = (
        _round_clean(math.fsum(closes[-200:]) / 200.0, 2) if len(closes) >= 200 else None
    )

    valid_tail: list[OhlcPoint] = []
    for bar in reversed(spot):
        if _valid_ohlc(bar):
            valid_tail.append(bar)
        else:
            break
    valid_tail.reverse()

    if len(valid_tail) >= 15 and anchor_close > 0.0:
        trs: list[float] = []
        for idx in range(1, len(valid_tail)):
            cur = valid_tail[idx]
            prev_c = valid_tail[idx - 1].close
            assert cur.high is not None and cur.low is not None
            tr = max(cur.high - cur.low, abs(cur.high - prev_c), abs(cur.low - prev_c))
            trs.append(tr)
        atr = math.fsum(trs[:14]) / 14.0
        for tr_val in trs[14:]:
            atr = (atr * 13.0 + tr_val) / 14.0
        atr14_pct: float | None = _round_clean(atr / anchor_close * 100.0, 2)
    else:
        atr14_pct = None

    return StructureAnchors(ema20=ema20, ma50=ma50, ma200=ma200, atr14_pct=atr14_pct)


def expected_range_envelope(
    symbol: str,
    label: str,
    bars: Sequence[OhlcPoint],
    iv_series: Series,
    iv_key: str,
    gex_series: Series,
    *,
    gex_proxy: str | None = None,
    vix1d_series: Series | None = None,
    as_of: str | None = None,
    include_prior_check: bool = True,
) -> SymbolExpectedRange | None:
    """Compute strictly causal GEX-regime-calibrated expected dispersion bands for one index/ETF.

    Zero I/O and zero future-bar leakage: every bar, IV reading, GEX reading, and calibration
    window is truncated to `<= as_of` (and `d_{i+h} <= anchor_day`). Returns `None` when spot
    bars or trailing 2-session IV are unavailable.
    """
    cutoff = as_of[:10] if as_of is not None else None
    spot_by_day: dict[str, OhlcPoint] = {}
    for bar in bars:
        day = bar.date[:10]
        if (cutoff is None or day <= cutoff) and math.isfinite(bar.close) and bar.close > 0.0:
            spot_by_day[day] = OhlcPoint(
                date=day,
                close=float(bar.close),
                open=float(bar.open) if bar.open is not None and math.isfinite(bar.open) else None,
                high=float(bar.high) if bar.high is not None and math.isfinite(bar.high) else None,
                low=float(bar.low) if bar.low is not None and math.isfinite(bar.low) else None,
            )
        else:
            pass
    if not spot_by_day:
        return None
    else:
        pass
    spot = [spot_by_day[d] for d in sorted(spot_by_day)]
    anchor_bar = spot[-1]
    anchor_day = anchor_bar.date
    anchor_close = anchor_bar.close
    min_session_day = spot[-2].date if len(spot) >= 2 else anchor_day

    iv_pts = _clean_positive_series(iv_series, anchor_day)
    if not iv_pts or iv_pts[-1][0] < min_session_day:
        return None
    else:
        pass
    iv_as_of, iv_val = iv_pts[-1]
    iv_by_day = dict(iv_pts)

    gex_pts = _clean_finite_series(gex_series, anchor_day)
    if gex_pts and gex_pts[-1][0] >= min_session_day:
        gex_as_of: str | None = gex_pts[-1][0]
        raw_gex_bn = gex_pts[-1][1] / 1e9
        gex_regime = classify_gex_regime(raw_gex_bn)
        gex_value_bn: float | None = _round_clean(raw_gex_bn, 2)
    else:
        gex_as_of = None
        gex_value_bn = None
        gex_regime = "unavailable"
    gex_by_day = dict(gex_pts)

    vix1d_val: float | None = None
    if vix1d_series is not None:
        vix1d_pts = _clean_positive_series(vix1d_series, anchor_day)
        vix1d_by_day = dict(vix1d_pts)
        vix1d_val = vix1d_by_day.get(anchor_day)
    else:
        pass

    anchors = _compute_structure_anchors(spot)
    horizons: list[ExpectedRangeHorizon] = []
    for horizon_days, horizon_label, divisor in EXPECTED_RANGE_HORIZONS:
        raw_sigma_unrounded = iv_val / divisor
        raw_sigma_pct = _round_clean(raw_sigma_unrounded, 2)
        raw_band = _make_band(
            anchor_close * (1.0 - raw_sigma_unrounded / 100.0),
            anchor_close * (1.0 + raw_sigma_unrounded / 100.0),
            anchor_close,
        )
        if raw_band is None:
            return None
        else:
            pass

        signed_obs: list[float] = []
        abs_obs: list[float] = []
        if gex_regime != "unavailable":
            for idx in range(len(spot) - horizon_days):
                obs_bar = spot[idx]
                fut_bar = spot[idx + horizon_days]
                if fut_bar.date > anchor_day:
                    continue
                else:
                    pass
                obs_iv = iv_by_day.get(obs_bar.date)
                obs_gex = gex_by_day.get(obs_bar.date)
                if obs_iv is None or obs_gex is None:
                    continue
                else:
                    pass
                if classify_gex_regime(obs_gex / 1e9) != gex_regime:
                    continue
                else:
                    pass
                r_pct = (fut_bar.close / obs_bar.close - 1.0) * 100.0
                sigma_i = obs_iv / divisor
                if not math.isfinite(r_pct) or not math.isfinite(sigma_i) or sigma_i <= 0.0:
                    continue
                else:
                    pass
                signed_z = r_pct / sigma_i
                if math.isfinite(signed_z):
                    signed_obs.append(signed_z)
                    abs_obs.append(abs(signed_z))
                else:
                    pass
        else:
            pass

        n_obs = len(abs_obs)
        if gex_regime == "unavailable":
            calibrated = False
            z_p68 = z_p80 = z_p90 = q16_z = q84_z = None
            hist_in_1sigma_pct = hist_in_1_5sigma_pct = None
            gex_band_68 = gex_tail_90 = None
            calibration_note: str | None = (
                "缺少近 2 个交易日内有效 GEX 体制数据，仅展示纯 IV ±1σ 波动标尺"
            )
        elif n_obs < EXPECTED_RANGE_MIN_REGIME_OBS:
            calibrated = False
            z_p68 = z_p80 = z_p90 = q16_z = q84_z = None
            hist_in_1sigma_pct = hist_in_1_5sigma_pct = None
            gex_band_68 = gex_tail_90 = None
            calibration_note = (
                f"当前 GEX 体制历史样本不足（{n_obs}/{EXPECTED_RANGE_MIN_REGIME_OBS}），"
                "仅展示纯 IV ±1σ 波动标尺"
            )
        else:
            signed_sorted = sorted(signed_obs)
            abs_sorted = sorted(abs_obs)
            z_p68_raw = _quantile(abs_sorted, 0.6827)
            z_p80_raw = _quantile(abs_sorted, 0.80)
            z_p90_raw = _quantile(abs_sorted, 0.90)
            q16_raw = _quantile(signed_sorted, 0.1587)
            q84_raw = _quantile(signed_sorted, 0.8413)
            z_p68 = _round_clean(z_p68_raw, 3)
            z_p80 = _round_clean(z_p80_raw, 3)
            z_p90 = _round_clean(z_p90_raw, 3)
            q16_z = _round_clean(q16_raw, 3)
            q84_z = _round_clean(q84_raw, 3)
            hist_in_1sigma_pct = _round_clean(
                100.0 * sum(1 for z in abs_sorted if z <= 1.0) / n_obs, 1
            )
            hist_in_1_5sigma_pct = _round_clean(
                100.0 * sum(1 for z in abs_sorted if z <= 1.5) / n_obs, 1
            )
            gex_band_68 = _make_band(
                anchor_close * (1.0 + q16_raw * raw_sigma_unrounded / 100.0),
                anchor_close * (1.0 + q84_raw * raw_sigma_unrounded / 100.0),
                anchor_close,
            )
            gex_tail_90 = _make_band(
                anchor_close * (1.0 - z_p90_raw * raw_sigma_unrounded / 100.0),
                anchor_close * (1.0 + z_p90_raw * raw_sigma_unrounded / 100.0),
                anchor_close,
            )
            if gex_band_68 is not None:
                calibrated = True
                calibration_note = None
            else:
                calibrated = False
                calibration_note = "历史校准分位未能形成有效正价格区间，仅展示纯 IV ±1σ 波动标尺"

        if horizon_days == 1 and vix1d_val is not None:
            event_1d_iv_key: str | None = "VIX1D"
            event_1d_sigma_pct: float | None = _round_clean(vix1d_val / math.sqrt(252.0), 2)
        else:
            event_1d_iv_key = None
            event_1d_sigma_pct = None

        horizons.append(
            ExpectedRangeHorizon(
                horizon_days=horizon_days,
                label=horizon_label,
                raw_sigma_pct=raw_sigma_pct,
                raw_1sigma=raw_band,
                calibrated=calibrated,
                regime_obs_count=n_obs,
                z_p68=z_p68,
                z_p80=z_p80,
                z_p90=z_p90,
                q16_z=q16_z,
                q84_z=q84_z,
                hist_in_1sigma_pct=hist_in_1sigma_pct,
                hist_in_1_5sigma_pct=hist_in_1_5sigma_pct,
                gex_band_68=gex_band_68,
                gex_tail_90=gex_tail_90,
                calibration_note=calibration_note,
                event_1d_iv_key=event_1d_iv_key,
                event_1d_sigma_pct=event_1d_sigma_pct,
            )
        )

    prior_check: Prior1dCheck | None = None
    if include_prior_check and len(spot) >= 2:
        prior = expected_range_envelope(
            symbol=symbol,
            label=label,
            bars=bars,
            iv_series=iv_series,
            iv_key=iv_key,
            gex_series=gex_series,
            gex_proxy=gex_proxy,
            vix1d_series=vix1d_series,
            as_of=spot[-2].date,
            include_prior_check=False,
        )
        prior_1d = (
            next((h for h in prior.horizons if h.horizon_days == 1), None)
            if prior is not None
            else None
        )
        if prior is not None and prior_1d is not None:
            if prior_1d.calibrated and prior_1d.gex_band_68 is not None:
                band_source: RangeBandSource = "gex_band_68"
                target_band = prior_1d.gex_band_68
            else:
                band_source = "raw_1sigma"
                target_band = prior_1d.raw_1sigma
            realized_ret_raw = (anchor_close / spot[-2].close - 1.0) * 100.0
            realized_return_pct = _round_clean(realized_ret_raw, 2)
            realized_z: float | None = (
                _round_clean(realized_ret_raw / prior_1d.raw_sigma_pct, 2)
                if prior_1d.raw_sigma_pct > 0.0
                else None
            )
            actual_close_r = _round_clean(anchor_close, 2)
            if actual_close_r > target_band.high:
                status: PriorCheckStatus = "upper_exceed"
            elif actual_close_r < target_band.low:
                status = "lower_exceed"
            else:
                status = "in_band"

            if _valid_ohlc(anchor_bar):
                assert anchor_bar.high is not None and anchor_bar.low is not None
                actual_high: float | None = _round_clean(anchor_bar.high, 2)
                actual_low: float | None = _round_clean(anchor_bar.low, 2)
                hit_up = actual_high > target_band.high
                hit_dn = actual_low < target_band.low
                if hit_up and hit_dn:
                    intraday_breach: IntradayBreach = "both"
                elif hit_up:
                    intraday_breach = "upper"
                elif hit_dn:
                    intraday_breach = "lower"
                else:
                    intraday_breach = "none"
            else:
                actual_high = None
                actual_low = None
                intraday_breach = "unknown"

            prior_check = Prior1dCheck(
                prior_as_of=prior.as_of,
                band_source=band_source,
                band_low=target_band.low,
                band_high=target_band.high,
                actual_close=actual_close_r,
                actual_high=actual_high,
                actual_low=actual_low,
                realized_return_pct=realized_return_pct,
                realized_z=realized_z,
                status=status,
                intraday_breach=intraday_breach,
            )
        else:
            pass
    else:
        pass

    return SymbolExpectedRange(
        symbol=symbol,
        label=label,
        as_of=anchor_day,
        close=_round_clean(anchor_close, 2),
        iv_key=iv_key,
        iv_value=_round_clean(iv_val, 2),
        iv_as_of=iv_as_of,
        gex_proxy=gex_proxy,
        gex_value_bn=gex_value_bn,
        gex_as_of=gex_as_of,
        gex_regime=gex_regime,
        basis=EXPECTED_RANGE_BASIS,
        anchors=anchors,
        horizons=tuple(horizons),
        prior_1d_check=prior_check,
    )
