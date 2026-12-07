"""Daily bars, weekly aggregation and EMA. Pure functions; dates are ISO trading dates."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from itertools import groupby
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
MARKET_CLOSE = time(16, 0)
# Providers publish the final daily bar some time after the close.
DAILY_BAR_FINAL = time(17, 0)


@dataclass(frozen=True, slots=True)
class Bar:
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float | None


@dataclass(frozen=True, slots=True)
class WeekBar:
    week_start: str
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float | None
    complete: bool


def is_session_complete(day: str, now: datetime) -> bool:
    """True once the session's daily bar is final: any earlier day, or today after 17:00 NY."""
    local = now.astimezone(NEW_YORK)
    session = date.fromisoformat(day)
    return session < local.date() or (session == local.date() and local.time() >= DAILY_BAR_FINAL)


def _monday(day: str) -> date:
    d = date.fromisoformat(day)
    return d - timedelta(days=d.weekday())


def _friday_close(monday: date) -> datetime:
    return datetime.combine(monday + timedelta(days=4), MARKET_CLOSE, tzinfo=NEW_YORK)


def to_weekly(bars: list[Bar], now: datetime) -> list[WeekBar]:
    """Aggregate ascending daily bars into Monday-start weeks.

    A week is complete once a later bar exists or New York time has passed that week's Friday
    16:00, so a holiday-shortened week still completes without an exchange calendar.
    """
    weeks: list[WeekBar] = []
    groups = [(monday, list(days)) for monday, days in groupby(bars, key=lambda b: _monday(b.date))]
    for i, (monday, days) in enumerate(groups):
        volumes = [d.volume for d in days]
        weeks.append(
            WeekBar(
                week_start=monday.isoformat(),
                date=days[-1].date,
                open=days[0].open,
                high=max(d.high for d in days),
                low=min(d.low for d in days),
                close=days[-1].close,
                volume=None if None in volumes else sum(v for v in volumes if v is not None),
                complete=i < len(groups) - 1 or now >= _friday_close(monday),
            )
        )
    return weeks


def ema(values: list[float], period: int) -> list[float]:
    """Recursive EMA with smoothing 2 / (period + 1), seeded with the first value."""
    alpha = 2 / (period + 1)
    out: list[float] = []
    for value in values:
        out.append(value if not out else alpha * value + (1 - alpha) * out[-1])
    return out
