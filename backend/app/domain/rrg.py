"""Relative Rotation Graph on weekly closes against a benchmark. Pure functions.

The original JdK formulas are unpublished. This approximation keeps their shape: RS = ETF ÷
benchmark, smoothed with an EMA; RS-Ratio = smoothed RS as a percentage of its own rolling mean
(above 100 = relative uptrend); RS-Momentum = RS-Ratio's weekly change, centred on 100. Rolling
standard scores were tried first and rejected: a steady outperformer's score levels off, so it
rotated to "转弱" while still accelerating. Change parameters only together with RRG_VERSION.
"""

from dataclasses import dataclass
from typing import Literal

from app.domain.bars import ema
from app.domain.market import Series

RRG_VERSION = "v1"
WINDOW = 14
MIN_WEEKS = 30

Quadrant = Literal["领先", "转弱", "落后", "改善"]


@dataclass(frozen=True)
class RrgPoint:
    date: str
    ratio: float
    momentum: float


def rrg(weekly: Series, benchmark: Series, window: int = WINDOW) -> list[RrgPoint]:
    """Points from the `window`-th aligned week on; nothing below MIN_WEEKS of history, while the
    EMA is still warming up."""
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
    for i in range(window, len(aligned)):
        now, before = ratio[i], ratio[i - 1]
        if now is not None and before:
            points.append(RrgPoint(aligned[i][0], now, now / before * 100))
        else:
            pass
    return points


def quadrant(point: RrgPoint) -> Quadrant:
    if point.ratio >= 100:
        return "领先" if point.momentum >= 100 else "转弱"
    else:
        pass
    return "改善" if point.momentum >= 100 else "落后"
