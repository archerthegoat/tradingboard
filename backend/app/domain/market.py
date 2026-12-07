"""Dashboard readings over (date, value) series. Pure functions."""

from dataclasses import dataclass
from typing import Literal

Series = list[tuple[str, float]]
ChangeMode = Literal["pct", "diff"]

SPARKLINE_POINTS = 63
YEAR = 252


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
