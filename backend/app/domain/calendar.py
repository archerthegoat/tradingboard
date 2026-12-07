"""Pure-stdlib NYSE equity & US bond/federal holiday calendar and causal availability rules.

Strictly zero I/O, zero external calendar dependencies. Shared by `domain/plumbing.py`,
`domain/events.py`, and `data/freshness.py` so point-in-time availability and SLA freshness
follow one consistent calendar.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache
from typing import Literal

AvailRule = Literal["t0", "t1", "h41_wed_to_fri", "nfci_fri_to_wed", "monthly_next_15th"]


def _easter_sunday(year: int) -> date:
    """Anonymous Gregorian (Meeus/Jones/Butcher) Easter Sunday date."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month, day = divmod(h + ell - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _observed_holiday(d: date) -> date:
    if d.weekday() == 5:
        return d - timedelta(days=1)
    elif d.weekday() == 6:
        return d + timedelta(days=1)
    else:
        return d


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last = nxt - timedelta(days=1)
    offset = (last.weekday() - weekday) % 7
    return last - timedelta(days=offset)


@lru_cache(maxsize=128)
def nyse_holidays(year: int) -> frozenset[date]:
    """Standard full-day NYSE market closures for `year` (stdlib only)."""
    holidays: set[date] = {
        _nth_weekday(year, 1, 0, 3),  # MLK Day
        _nth_weekday(year, 2, 0, 3),  # Washington's Birthday
        _easter_sunday(year) - timedelta(days=2),  # Good Friday
        _last_weekday(year, 5, 0),  # Memorial Day
        _observed_holiday(date(year, 7, 4)),  # Independence Day
        _nth_weekday(year, 9, 0, 1),  # Labor Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving Day
        _observed_holiday(date(year, 12, 25)),  # Christmas Day
    }
    # Per NYSE Rule 7.2, Saturday Jan 1 is NOT observed on prior Dec 31; Sunday Jan 1 -> Mon Jan 2.
    jan1 = date(year, 1, 1)
    if jan1.weekday() != 5:
        holidays.add(_observed_holiday(jan1))
    else:
        pass
    if year >= 2022:
        holidays.add(_observed_holiday(date(year, 6, 19)))  # Juneteenth
    else:
        pass
    return frozenset(holidays)


@lru_cache(maxsize=128)
def us_federal_holidays(year: int) -> frozenset[date]:
    """Federal Reserve bank holidays for `year` (affects H.4.1, SOFR, SIFMA bond market)."""
    holidays: set[date] = {
        _observed_holiday(date(year, 1, 1)),  # New Year's Day
        _nth_weekday(year, 1, 0, 3),  # MLK Day
        _nth_weekday(year, 2, 0, 3),  # Washington's Birthday
        _last_weekday(year, 5, 0),  # Memorial Day
        _observed_holiday(date(year, 7, 4)),  # Independence Day
        _nth_weekday(year, 9, 0, 1),  # Labor Day
        _nth_weekday(year, 10, 0, 2),  # Columbus Day (bond market closed, NYSE open)
        _observed_holiday(date(year, 11, 11)),  # Veterans Day (bond market closed, NYSE open)
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving Day
        _observed_holiday(date(year, 12, 25)),  # Christmas Day
    }
    if year >= 2021:
        holidays.add(_observed_holiday(date(year, 6, 19)))  # Juneteenth
    else:
        pass
    # If next year's Jan 1 falls on Saturday, federal observance is Dec 31 of `year`.
    if date(year + 1, 1, 1).weekday() == 5:
        holidays.add(date(year, 12, 31))
    else:
        pass
    return frozenset(holidays)


def is_nyse_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in nyse_holidays(d.year)


def is_us_federal_holiday(d: date) -> bool:
    return d in us_federal_holidays(d.year)


def is_us_bond_only_holiday(d: date) -> bool:
    """True on days NYSE is open but US bond/Fed wire markets are closed (Columbus/Veterans Day)."""
    return is_nyse_trading_day(d) and is_us_federal_holiday(d)


def previous_trading_day(d: date) -> date:
    cur = d
    while not is_nyse_trading_day(cur):
        cur -= timedelta(days=1)
    return cur


def next_trading_day(d: date) -> date:
    """First NYSE trading day strictly after `d`."""
    cur = d + timedelta(days=1)
    while not is_nyse_trading_day(cur):
        cur += timedelta(days=1)
    return cur


def first_trading_day_on_or_after(d: date) -> date:
    cur = d
    while not is_nyse_trading_day(cur):
        cur += timedelta(days=1)
    return cur


def shift_trading_days(d: date, delta: int) -> date:
    """Move `delta` NYSE trading sessions from `d` (positive forward, negative backward)."""
    cur = d
    if delta > 0:
        remaining = delta
        while remaining > 0:
            cur += timedelta(days=1)
            if is_nyse_trading_day(cur):
                remaining -= 1
            else:
                pass
        return cur
    elif delta < 0:
        remaining = -delta
        while remaining > 0:
            cur -= timedelta(days=1)
            if is_nyse_trading_day(cur):
                remaining -= 1
            else:
                pass
        return cur
    else:
        return cur


def count_trading_days_between(earlier_iso: str, later_iso: str) -> int:
    """Count NYSE trading sessions strictly after `earlier_iso` up to and including `later_iso`."""
    earlier = date.fromisoformat(earlier_iso[:10])
    later = date.fromisoformat(later_iso[:10])
    if earlier >= later:
        return 0
    else:
        pass
    count = 0
    cur = earlier + timedelta(days=1)
    while cur <= later:
        if is_nyse_trading_day(cur):
            count += 1
        else:
            pass
        cur += timedelta(days=1)
    return count


def available_on(obs_date: str, avail_rule: AvailRule) -> str:
    """First NYSE session close (`YYYY-MM-DD`, 16:00 ET) at which `obs_date` is causally known.

    - `t0`: announced in advance (IORB/IOER), visible on `obs_date` itself.
    - `t1`: published next business morning (SOFR, RPONTSYD, RRPONTSYD, BAA10Y), visible on the
      first NYSE trading day strictly after `obs_date`.
    - `h41_wed_to_fri`: Fed H.4.1 week ending Wednesday, released Thursday 16:30 ET (after NYSE
      close), or Friday 16:30 ET when Thursday is a US federal holiday -> visible on the first
      NYSE trading day strictly after release (normally Friday `+2d`, Monday in Thanksgiving week).
    - `nfci_fri_to_wed`: Chicago Fed NFCI/ANFCI/NFCILEVERAGE week ending Friday, released
      Wednesday 08:30 CT (before NYSE close) -> visible on the first NYSE trading day on/after
      `obs_date + 5d` that is not a US federal holiday.
    - `monthly_next_15th`: monthly macroeconomic/valuation series (e.g. Shiller `SPX_CAPE`) keyed
      at `YYYY-MM-01` whose monthly average price completes at month-end and CPI releases around
      the 12th-15th of the following month -> visible on the first NYSE trading day on/after the
      15th of month `M+1` (zero mid-month or CPI lookahead).
    """
    d = date.fromisoformat(obs_date[:10])
    if avail_rule == "t0":
        return d.isoformat()
    elif avail_rule == "t1":
        cur = next_trading_day(d)
        while is_us_bond_only_holiday(cur):
            cur = next_trading_day(cur)
        return cur.isoformat()
    elif avail_rule == "h41_wed_to_fri":
        release_day = d + timedelta(days=1)  # Thursday
        if is_us_federal_holiday(release_day) or release_day.weekday() >= 5:
            release_day += timedelta(days=1)  # slips to Friday 16:30 ET
        else:
            pass
        return next_trading_day(release_day).isoformat()
    elif avail_rule == "nfci_fri_to_wed":
        release_day = d + timedelta(days=5)  # Wednesday
        while not is_nyse_trading_day(release_day) or is_us_federal_holiday(release_day):
            release_day += timedelta(days=1)
        return release_day.isoformat()
    elif avail_rule == "monthly_next_15th":
        release_day = date(d.year + 1, 1, 15) if d.month == 12 else date(d.year, d.month + 1, 15)
        return first_trading_day_on_or_after(release_day).isoformat()
    else:
        raise ValueError(f"unsupported avail_rule: {avail_rule}")


def expected_obs_date(as_of: str, avail_rule: AvailRule) -> str:
    """Latest observation date `d` whose causal `available_on(d, avail_rule) <= as_of`."""
    target = date.fromisoformat(as_of[:10])
    if avail_rule == "t0":
        return previous_trading_day(target).isoformat()
    elif avail_rule == "t1":
        # Latest bond-open NYSE trading day strictly before `target` with available_on <= target.
        cur = previous_trading_day(target - timedelta(days=1))
        while (
            is_us_bond_only_holiday(cur) or available_on(cur.isoformat(), "t1") > target.isoformat()
        ):
            cur = previous_trading_day(cur - timedelta(days=1))
        return cur.isoformat()
    elif avail_rule == "h41_wed_to_fri":
        # Walk back to the latest Wednesday (weekday == 2) whose release is available <= as_of.
        days_since_wed = (target.weekday() - 2) % 7
        wed = target - timedelta(days=days_since_wed)
        while available_on(wed.isoformat(), "h41_wed_to_fri") > target.isoformat():
            wed -= timedelta(days=7)
        return wed.isoformat()
    elif avail_rule == "nfci_fri_to_wed":
        # Walk back to the latest Friday (weekday == 4) whose release is available <= as_of.
        days_since_fri = (target.weekday() - 4) % 7
        fri = target - timedelta(days=days_since_fri)
        while available_on(fri.isoformat(), "nfci_fri_to_wed") > target.isoformat():
            fri -= timedelta(days=7)
        return fri.isoformat()
    elif avail_rule == "monthly_next_15th":
        # Walk back month-by-month from `YYYY-MM-01` until `available_on <= as_of`.
        year, month = target.year, target.month
        cur = date(year, month, 1)
        while available_on(cur.isoformat(), "monthly_next_15th") > target.isoformat():
            if month == 1:
                year -= 1
                month = 12
            else:
                month -= 1
            cur = date(year, month, 1)
        return cur.isoformat()
    else:
        raise ValueError(f"unsupported avail_rule: {avail_rule}")


def trading_days_in_month(year: int, month: int) -> tuple[date, ...]:
    """All NYSE trading days in `(year, month)` in chronological order."""
    cur = date(year, month, 1)
    nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    days: list[date] = []
    while cur < nxt:
        if is_nyse_trading_day(cur):
            days.append(cur)
        else:
            pass
        cur += timedelta(days=1)
    return tuple(days)
