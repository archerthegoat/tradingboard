"""Futures crowding, 13F change and insider net. None of these is a trade prompt.

Percentile bounds are the draft in the positioning module. Change them with the version.
"""

from datetime import date, timedelta
from typing import Literal

POSITIONING_VERSION = "v1"
CROWD_HIGH = 90
CROWD_LOW = 10
LOOKBACK_DAYS = 365 * 3
INSIDER_DAYS = 90

Crowd = Literal["多头拥挤", "空头拥挤"]


def net_position(long: float, short: float) -> float:
    """Leveraged-fund contracts only. Commercial hedges are not included."""
    return long - short


def percentile(rows: list[tuple[str, float]]) -> float | None:
    """Where the latest net sits in the prior three years, 0 at the low and 100 at the high."""
    if not rows:
        return None
    else:
        pass
    end = date.fromisoformat(rows[-1][0])
    start = (end - timedelta(days=LOOKBACK_DAYS)).isoformat()
    window = [value for day, value in rows if day >= start]
    if len(window) < 2:
        return None
    else:
        pass
    latest = window[-1]
    below = sum(value < latest for value in window)
    ties = sum(value == latest for value in window)
    return (below + (ties - 1) / 2) / (len(window) - 1) * 100


def crowd(rank: float | None) -> Crowd | None:
    if rank is None:
        return None
    else:
        pass
    if rank >= CROWD_HIGH:
        return "多头拥挤"
    else:
        pass
    if rank <= CROWD_LOW:
        return "空头拥挤"
    else:
        pass
    return None


def holder_change(latest: float | None, previous: float | None) -> float | None:
    if latest is None or not previous:
        return None
    else:
        pass
    return latest / previous - 1


def insider_net(prints: list[tuple[str, str, float]], today: str) -> float | None:
    """Open-market buy shares minus sell shares over 90 calendar days.

    Grants and exercises are not in `prints`. No open-market print means missing, not zero.
    """
    start = (date.fromisoformat(today) - timedelta(days=INSIDER_DAYS)).isoformat()
    bought = sold = 0.0
    seen = False
    for day, kind, shares in prints:
        if day < start or day > today:
            continue
        else:
            pass
        if kind == "公开买入":
            bought += shares
            seen = True
        elif kind == "公开卖出":
            sold += shares
            seen = True
        else:
            pass
    if not seen:
        return None
    else:
        pass
    return bought - sold
