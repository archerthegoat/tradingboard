"""SP500 internal market breadth, size/equal-weight divergence, and offense/defense ratios.

Strictly pure Python with zero I/O. Enforces a >=95% constituent coverage gate before emitting
internal breadth readings, preserves missing data as `None`, and guarantees point-in-time
evaluation with zero future leakage.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from app.domain import market, volatility
from app.domain.bars import Bar, ema
from app.domain.market import Series

VERSION = "breadth-v1"
COVERAGE_GATE_PCT = 95.0
EMA20_WINDOW = 20
MA50_WINDOW = 50
MA200_WINDOW = 200
HIGH_LOW_WINDOW = 252
HISTORY_DAYS = 252
SPARKLINE_POINTS = 63

SURVIVOR_BIAS_WARNING = (
    "基于静态 SP500 成分股快照计算，存在历史幸存者偏差（未包含历史剔除成分股），"
    "解读历史趋势时须留意。"
)

RatioGroup = Literal["divergence", "offense_defense"]


@dataclass(frozen=True)
class BreadthCoverage:
    total: int
    aligned: int
    coverage_pct: float
    gate_pct: float
    gate_passed: bool
    gate_reason: str | None


@dataclass(frozen=True)
class InternalBreadth:
    as_of: str | None
    coverage: BreadthCoverage
    above_ema20_pct: float | None
    above_ma50_pct: float | None
    above_ma200_pct: float | None
    new_high_52w: int | None
    new_low_52w: int | None
    net_new_high_52w: int | None
    eligible_ema20: int
    eligible_ma50: int
    eligible_ma200: int
    eligible_52w: int
    survivor_bias_warning: str = SURVIVOR_BIAS_WARNING


@dataclass(frozen=True)
class BreadthHistoryPoint:
    date: str
    coverage_pct: float
    gate_passed: bool
    above_ema20_pct: float | None
    above_ma50_pct: float | None
    above_ma200_pct: float | None
    net_new_high_52w: int | None


@dataclass(frozen=True)
class IndexSnapshot:
    symbol: str
    label: str
    as_of: str | None
    close: float | None
    change_1d: float | None
    change_1w: float | None
    change_1m: float | None
    vs_ma50: float | None
    vs_ma200: float | None


@dataclass(frozen=True)
class StructureRatio:
    key: str
    label: str
    group: RatioGroup
    as_of: str | None
    value: float | None
    change_1d: float | None
    change_1w: float | None
    change_1m: float | None
    above_ma50: bool | None
    pct_1y: float | None
    sparkline: list[float]


def _coverage(total: int, aligned: int) -> BreadthCoverage:
    if total <= 0:
        return BreadthCoverage(
            total=0,
            aligned=0,
            coverage_pct=0.0,
            gate_pct=COVERAGE_GATE_PCT,
            gate_passed=False,
            gate_reason="成分列表为空，已阻断内部广度出数",
        )
    else:
        pass
    pct = round(100.0 * aligned / total, 2)
    passed = pct >= COVERAGE_GATE_PCT
    reason = (
        None
        if passed
        else (
            f"成分覆盖率 {pct:.2f}% 低于 {COVERAGE_GATE_PCT:.0f}% 门禁"
            f"（{aligned}/{total}），已阻断内部广度出数"
        )
    )
    return BreadthCoverage(
        total=total,
        aligned=aligned,
        coverage_pct=pct,
        gate_pct=COVERAGE_GATE_PCT,
        gate_passed=passed,
        gate_reason=reason,
    )


def _metric_gate_ok(eligible: int, total: int) -> bool:
    if total <= 0 or eligible <= 0:
        return False
    else:
        return round(100.0 * eligible / total, 2) >= COVERAGE_GATE_PCT


def compute_internal_breadth(
    constituents: Sequence[str],
    bars_by_symbol: Mapping[str, Sequence[Bar]],
    target_day: str | None,
) -> InternalBreadth:
    """Compute point-in-time SP500 internal breadth on `target_day` with >=95% coverage gate."""
    unique = list(dict.fromkeys(constituents))
    total = len(unique)
    if target_day is None or total == 0:
        return InternalBreadth(
            as_of=target_day,
            coverage=_coverage(total, 0),
            above_ema20_pct=None,
            above_ma50_pct=None,
            above_ma200_pct=None,
            new_high_52w=None,
            new_low_52w=None,
            net_new_high_52w=None,
            eligible_ema20=0,
            eligible_ma50=0,
            eligible_ma200=0,
            eligible_52w=0,
        )
    else:
        pass

    aligned_bars: list[list[Bar]] = []
    for sym in unique:
        raw = bars_by_symbol.get(sym, ())
        pts = [b for b in raw if b.date <= target_day]
        if pts and pts[-1].date == target_day:
            aligned_bars.append(pts)
        else:
            pass

    cov = _coverage(total, len(aligned_bars))
    if not cov.gate_passed:
        return InternalBreadth(
            as_of=target_day,
            coverage=cov,
            above_ema20_pct=None,
            above_ma50_pct=None,
            above_ma200_pct=None,
            new_high_52w=None,
            new_low_52w=None,
            net_new_high_52w=None,
            eligible_ema20=0,
            eligible_ma50=0,
            eligible_ma200=0,
            eligible_52w=0,
        )
    else:
        pass

    elig_20 = above_20 = 0
    elig_50 = above_50 = 0
    elig_200 = above_200 = 0
    elig_52w = highs_52w = lows_52w = 0

    for pts in aligned_bars:
        closes = [b.close for b in pts]
        n = len(closes)
        last_close = closes[-1]
        if n >= EMA20_WINDOW:
            elig_20 += 1
            if last_close > ema(closes, EMA20_WINDOW)[-1]:
                above_20 += 1
            else:
                pass
        else:
            pass
        if n >= MA50_WINDOW:
            elig_50 += 1
            if last_close > sum(closes[-MA50_WINDOW:]) / MA50_WINDOW:
                above_50 += 1
            else:
                pass
        else:
            pass
        if n >= MA200_WINDOW:
            elig_200 += 1
            if last_close > sum(closes[-MA200_WINDOW:]) / MA200_WINDOW:
                above_200 += 1
            else:
                pass
        else:
            pass
        if n >= HIGH_LOW_WINDOW:
            elig_52w += 1
            win = pts[-HIGH_LOW_WINDOW:]
            if pts[-1].high >= max(b.high for b in win):
                highs_52w += 1
            else:
                pass
            if pts[-1].low <= min(b.low for b in win):
                lows_52w += 1
            else:
                pass
        else:
            pass

    pct_20 = round(100.0 * above_20 / elig_20, 2) if _metric_gate_ok(elig_20, total) else None
    pct_50 = round(100.0 * above_50 / elig_50, 2) if _metric_gate_ok(elig_50, total) else None
    pct_200 = round(100.0 * above_200 / elig_200, 2) if _metric_gate_ok(elig_200, total) else None
    if _metric_gate_ok(elig_52w, total):
        nh: int | None = highs_52w
        nl: int | None = lows_52w
        net_hl: int | None = highs_52w - lows_52w
    else:
        nh = None
        nl = None
        net_hl = None

    return InternalBreadth(
        as_of=target_day,
        coverage=cov,
        above_ema20_pct=pct_20,
        above_ma50_pct=pct_50,
        above_ma200_pct=pct_200,
        new_high_52w=nh,
        new_low_52w=nl,
        net_new_high_52w=net_hl,
        eligible_ema20=elig_20,
        eligible_ma50=elig_50,
        eligible_ma200=elig_200,
        eligible_52w=elig_52w,
    )


def _numpy_ema20(
    closes: np.ndarray,
    w_mat: np.ndarray,
    b_pows: np.ndarray,
    b_blk: float,
) -> np.ndarray:
    """Bit-causal pure-NumPy EMA20 (`max_diff < 1e-12` vs `scipy.signal.lfilter`)."""
    n = int(closes.size)
    if n == 0:
        return np.empty(0, dtype=np.float64)
    else:
        pass
    blk = int(b_pows.size)
    pad = (-n) % blk
    xp = np.concatenate((closes, np.zeros(pad, dtype=np.float64))) if pad > 0 else closes
    nb = int(xp.size) // blk
    x_2d = xp.reshape(nb, blk)
    y_loc = np.sum(x_2d[:, None, :] * w_mat[None, :, :], axis=2)
    carries = np.empty(nb, dtype=np.float64)
    carry = float(closes[0])
    for bi in range(nb):
        carries[bi] = carry
        carry = b_blk * carry + float(y_loc[bi, -1])
    return (y_loc + carries[:, None] * b_pows[None, :]).ravel()[:n]


def _numpy_rolling_max(x: np.ndarray, size: int) -> np.ndarray:
    """O(T) Van Herk/Gil-Werman pure-NumPy trailing rolling max (`maximum_filter1d` parity)."""
    n = int(x.size)
    if n == 0 or size <= 1:
        return x.copy()
    elif size >= n:
        return np.maximum.accumulate(x)
    else:
        pass
    pad = (-n) % size
    padded = np.concatenate((x, np.full(pad, -np.inf, dtype=np.float64))) if pad > 0 else x
    blocks = padded.reshape(-1, size)
    pref = np.maximum.accumulate(blocks, axis=1).ravel()[:n]
    suff = np.maximum.accumulate(blocks[:, ::-1], axis=1)[:, ::-1].ravel()[:n]
    out = np.empty(n, dtype=np.float64)
    out[: size - 1] = pref[: size - 1]
    out[size - 1 :] = np.maximum(suff[: n - size + 1], pref[size - 1 :])
    return out


def _numpy_rolling_min(x: np.ndarray, size: int) -> np.ndarray:
    """O(T) Van Herk/Gil-Werman pure-NumPy trailing rolling min (`minimum_filter1d` parity)."""
    return -_numpy_rolling_max(-x, size)


def compute_breadth_history(
    constituents: Sequence[str],
    bars_by_symbol: Mapping[str, Sequence[Bar]],
    session_dates: Sequence[str],
    *,
    limit: int = HISTORY_DAYS,
) -> list[BreadthHistoryPoint]:
    """Compute trailing point-in-time breadth history in O(S * N) without future leakage."""
    unique = list(dict.fromkeys(constituents))
    total = len(unique)
    if total == 0 or not session_dates or limit <= 0:
        return []
    else:
        pass
    target_days = list(session_dates[-limit:])
    day_to_col = {d: idx for idx, d in enumerate(target_days)}
    num_days = len(target_days)
    last_day = target_days[-1]

    aligned_cnt = np.zeros(num_days, dtype=np.int64)
    elig_20 = np.zeros(num_days, dtype=np.int64)
    above_20 = np.zeros(num_days, dtype=np.int64)
    elig_50 = np.zeros(num_days, dtype=np.int64)
    above_50 = np.zeros(num_days, dtype=np.int64)
    elig_200 = np.zeros(num_days, dtype=np.int64)
    above_200 = np.zeros(num_days, dtype=np.int64)
    elig_52w = np.zeros(num_days, dtype=np.int64)
    highs_52w = np.zeros(num_days, dtype=np.int64)
    lows_52w = np.zeros(num_days, dtype=np.int64)

    alpha20 = 2.0 / (EMA20_WINDOW + 1)
    beta20 = 1.0 - alpha20
    ema_blk = 64
    ema_idx = np.arange(ema_blk, dtype=np.int64)
    ema_diff = ema_idx[:, None] - ema_idx[None, :]
    ema_w_mat = np.where(ema_diff >= 0, alpha20 * (beta20 ** np.maximum(ema_diff, 0)), 0.0)
    ema_b_pows = beta20 ** (ema_idx + 1)
    ema_b_blk = float(beta20**ema_blk)

    for sym in unique:
        raw = bars_by_symbol.get(sym, ())
        if not raw:
            continue
        else:
            pass
        pts = [b for b in raw if b.date <= last_day]
        m = len(pts)
        if m == 0:
            continue
        else:
            pass
        src_idx: list[int] = []
        dst_col: list[int] = []
        for i, bar in enumerate(pts):
            col = day_to_col.get(bar.date)
            if col is not None:
                src_idx.append(i)
                dst_col.append(col)
            else:
                pass
        if not src_idx:
            continue
        else:
            pass

        si = np.array(src_idx, dtype=np.intp)
        dc = np.array(dst_col, dtype=np.intp)
        aligned_cnt[dc] += 1

        closes = np.fromiter((b.close for b in pts), dtype=np.float64, count=m)
        m20 = si >= (EMA20_WINDOW - 1)
        if bool(np.any(m20)):
            ema_arr = _numpy_ema20(closes, ema_w_mat, ema_b_pows, ema_b_blk)
            s20, d20 = si[m20], dc[m20]
            elig_20[d20] += 1
            above_20[d20] += (closes[s20] > ema_arr[s20]).astype(np.int64)
        else:
            pass

        m50 = si >= (MA50_WINDOW - 1)
        m200 = si >= (MA200_WINDOW - 1)
        if bool(np.any(m50)) or bool(np.any(m200)):
            cs = np.empty(m + 1, dtype=np.float64)
            cs[0] = 0.0
            np.cumsum(closes, out=cs[1:])
            if bool(np.any(m50)):
                s50, d50 = si[m50], dc[m50]
                elig_50[d50] += 1
                ma50 = (cs[s50 + 1] - cs[s50 + 1 - MA50_WINDOW]) / float(MA50_WINDOW)
                above_50[d50] += (closes[s50] > ma50).astype(np.int64)
            else:
                pass
            if bool(np.any(m200)):
                s200, d200 = si[m200], dc[m200]
                elig_200[d200] += 1
                ma200 = (cs[s200 + 1] - cs[s200 + 1 - MA200_WINDOW]) / float(MA200_WINDOW)
                above_200[d200] += (closes[s200] > ma200).astype(np.int64)
            else:
                pass
        else:
            pass

        m52 = si >= (HIGH_LOW_WINDOW - 1)
        if bool(np.any(m52)):
            s52, d52 = si[m52], dc[m52]
            highs = np.fromiter((b.high for b in pts), dtype=np.float64, count=m)
            lows = np.fromiter((b.low for b in pts), dtype=np.float64, count=m)
            wmax = _numpy_rolling_max(highs, HIGH_LOW_WINDOW)
            wmin = _numpy_rolling_min(lows, HIGH_LOW_WINDOW)
            elig_52w[d52] += 1
            highs_52w[d52] += (highs[s52] >= wmax[s52]).astype(np.int64)
            lows_52w[d52] += (lows[s52] <= wmin[s52]).astype(np.int64)
        else:
            pass

    history: list[BreadthHistoryPoint] = []
    for col, day in enumerate(target_days):
        cov = _coverage(total, int(aligned_cnt[col]))
        if not cov.gate_passed:
            history.append(
                BreadthHistoryPoint(day, cov.coverage_pct, False, None, None, None, None)
            )
            continue
        else:
            pass
        e20_c = int(elig_20[col])
        e50_c = int(elig_50[col])
        e200_c = int(elig_200[col])
        e52_c = int(elig_52w[col])
        p20 = (
            round(100.0 * int(above_20[col]) / e20_c, 2) if _metric_gate_ok(e20_c, total) else None
        )
        p50 = (
            round(100.0 * int(above_50[col]) / e50_c, 2) if _metric_gate_ok(e50_c, total) else None
        )
        p200 = (
            round(100.0 * int(above_200[col]) / e200_c, 2)
            if _metric_gate_ok(e200_c, total)
            else None
        )
        net_hl = int(highs_52w[col]) - int(lows_52w[col]) if _metric_gate_ok(e52_c, total) else None
        history.append(BreadthHistoryPoint(day, cov.coverage_pct, True, p20, p50, p200, net_hl))
    return history


def index_snapshot(
    symbol: str,
    label: str,
    series: Series,
    *,
    as_of: str | None = None,
) -> IndexSnapshot:
    pts = volatility.truncate(series, as_of)
    if not pts:
        return IndexSnapshot(symbol, label, None, None, None, None, None, None, None)
    else:
        pass
    latest_day, latest_close = pts[-1]
    closes = [v for _, v in pts]
    c1d = market.change(pts, 1, "pct")
    c1w = market.change(pts, 5, "pct")
    c1m = market.change(pts, 21, "pct")
    ma50 = sum(closes[-MA50_WINDOW:]) / MA50_WINDOW if len(closes) >= MA50_WINDOW else None
    ma200 = sum(closes[-MA200_WINDOW:]) / MA200_WINDOW if len(closes) >= MA200_WINDOW else None
    vs_50 = round((latest_close / ma50 - 1.0) * 100.0, 2) if ma50 else None
    vs_200 = round((latest_close / ma200 - 1.0) * 100.0, 2) if ma200 else None
    return IndexSnapshot(
        symbol=symbol,
        label=label,
        as_of=latest_day,
        close=round(latest_close, 4),
        change_1d=round(c1d, 2) if c1d is not None else None,
        change_1w=round(c1w, 2) if c1w is not None else None,
        change_1m=round(c1m, 2) if c1m is not None else None,
        vs_ma50=vs_50,
        vs_ma200=vs_200,
    )


def structure_ratio(
    key: str,
    label: str,
    group: RatioGroup,
    numerator: Series,
    denominator: Series,
    *,
    as_of: str | None = None,
) -> StructureRatio:
    """Exact-date aligned relative ratio (`numerator / denominator`), strictly point-in-time."""
    num_pts = volatility.truncate(numerator, as_of)
    den_pts = volatility.truncate(denominator, as_of)
    ratios = market.ratio(num_pts, den_pts)
    if not ratios:
        return StructureRatio(key, label, group, None, None, None, None, None, None, None, [])
    else:
        pass
    latest_day, latest_val = ratios[-1]
    c1d = market.change(ratios, 1, "pct")
    c1w = market.change(ratios, 5, "pct")
    c1m = market.change(ratios, 21, "pct")
    vals = [v for _, v in ratios]
    above_50 = (
        latest_val > sum(vals[-MA50_WINDOW:]) / MA50_WINDOW if len(vals) >= MA50_WINDOW else None
    )
    pct_1y = volatility.percentile_rank(ratios, volatility.WINDOW_1Y, volatility.MIN_OBS_1Y)
    return StructureRatio(
        key=key,
        label=label,
        group=group,
        as_of=latest_day,
        value=round(latest_val, 4),
        change_1d=round(c1d, 2) if c1d is not None else None,
        change_1w=round(c1w, 2) if c1w is not None else None,
        change_1m=round(c1m, 2) if c1m is not None else None,
        above_ma50=above_50,
        pct_1y=pct_1y,
        sparkline=[round(v, 4) for v in vals[-SPARKLINE_POINTS:]],
    )
