"""Relative Rotation Graph on weekly closes against a benchmark. Pure functions.

The original JdK formulas are unpublished. This approximation keeps their shape: RS = ETF ÷
benchmark, smoothed with an EMA; RS-Ratio = smoothed RS as a percentage of its own rolling mean
(above 100 = relative uptrend); RS-Momentum = v2 4-week smoothed change (`ratio[i] /
mean(ratio[i-4:i]) * 100`), centred on 100. Rolling standard scores were tried first and rejected:
a steady outperformer's score levels off, so it rotated to "转弱" while still accelerating.
Change parameters only together with RRG_VERSION.
"""

from dataclasses import dataclass
from typing import Literal

from app.domain.bars import ema
from app.domain.market import Series

RRG_VERSION = "v2"
WINDOW = 14
MOMENTUM_LOOKBACK = 4
MIN_WEEKS = 30

Quadrant = Literal["领先", "转弱", "落后", "改善"]


@dataclass(frozen=True)
class RrgPoint:
    date: str
    ratio: float
    momentum: float


def rrg(weekly: Series, benchmark: Series, window: int = WINDOW) -> list[RrgPoint]:
    """Points from the `(window + 3)`-th aligned week on using 4-week smoothed RS-Momentum;
    nothing below MIN_WEEKS of history, while the EMA is still warming up."""
    bench = dict(benchmark)
    aligned = [(d, v / bench[d] * 100) for d, v in weekly if bench.get(d)]
    if len(aligned) < MIN_WEEKS:
        return []
    else:
        pass
    smoothed = ema([v for _, v in aligned], window)
    ratio: list[float | None] = [None] * len(aligned)
    for i in range(window - 1, len(aligned)):
        mean = sum(smoothed[i - window + 1 : i + 1]) / window
        ratio[i] = smoothed[i] / mean * 100 if mean else None
    points = []
    start_idx = window + MOMENTUM_LOOKBACK - 1
    for i in range(start_idx, len(aligned)):
        now = ratio[i]
        prev_win = ratio[i - MOMENTUM_LOOKBACK : i]
        if now is not None and all(v is not None and v > 0.0 for v in prev_win):
            prev_mean = sum(v for v in prev_win if v is not None) / float(MOMENTUM_LOOKBACK)
            if prev_mean > 0.0:
                points.append(RrgPoint(aligned[i][0], now, now / prev_mean * 100.0))
            else:
                pass
        else:
            pass
    return points


def quadrant(point: RrgPoint) -> Quadrant:
    if point.ratio >= 100:
        return "领先" if point.momentum >= 100 else "转弱"
    else:
        pass
    return "改善" if point.momentum >= 100 else "落后"
