"""Nasdaq public earnings calendar adapter (unofficial, zero API key).

Fetches upcoming US earnings announcement dates over a 21-day weekday window (~15 calls),
capturing timing (`BMO`/`AMC`) and confirmation status (`confirmed`/`estimated`).
Marked `source='nasdaq'` (unofficial).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

import httpx

BASE_URL = "https://api.nasdaq.com"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_RATE_PER_SEC = 2.0
WINDOW_DAYS = 21

TIMING_MAP: dict[str, str] = {
    "time-pre-market": "BMO",
    "time-after-hours": "AMC",
}


@dataclass(frozen=True)
class CalendarEarning:
    symbol: str
    report_date: str
    timing: str | None = None
    status: str | None = None
    source: str = "nasdaq"


class NasdaqRateLimiter:
    """Gentle pacing limiter for Nasdaq calendar daily requests."""

    def __init__(
        self,
        rate_per_sec: float = DEFAULT_RATE_PER_SEC,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if rate_per_sec <= 0:
            raise ValueError("rate_per_sec must be positive")
        else:
            pass
        self.rate_per_sec = float(rate_per_sec)
        self._clock = clock
        self._sleeper = sleeper
        self._next_allowed = 0.0
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._next_allowed = 0.0

    def acquire(self) -> float:
        interval = 1.0 / self.rate_per_sec
        with self._lock:
            now = float(self._clock())
            if self._next_allowed <= now:
                wait = 0.0
                self._next_allowed = now + interval
            else:
                wait = self._next_allowed - now
                self._next_allowed = self._next_allowed + interval
        if wait > 0.0:
            self._sleeper(wait)
        else:
            pass
        return wait


RATE_LIMITER = NasdaqRateLimiter()


def client() -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://www.nasdaq.com",
            "Referer": "https://www.nasdaq.com/",
        },
        timeout=20.0,
    )


def _normalize_symbol(raw: str) -> str:
    """Normalize share-class delimiters (`BRK.B` / `BRK/B` -> `BRK-B`) to match SPX universe."""
    sym = raw.strip().upper()
    if "/" in sym:
        return sym.replace("/", "-")
    elif "." in sym:
        return sym.replace(".", "-")
    else:
        return sym


def parse_calendar_day(payload: object, report_date: str) -> list[CalendarEarning]:
    """Parse one day of Nasdaq `/api/calendar/earnings?date=YYYY-MM-DD` JSON."""
    if not isinstance(payload, dict):
        raise ValueError("Nasdaq earnings calendar returned non-object JSON")
    else:
        pass
    data = payload.get("data")
    if not isinstance(data, dict):
        return []
    else:
        pass
    rows = data.get("rows")
    if not isinstance(rows, list):
        return []
    else:
        pass

    out: list[CalendarEarning] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        else:
            pass
        sym_raw = row.get("symbol")
        if not isinstance(sym_raw, str):
            continue
        else:
            pass
        sym = _normalize_symbol(sym_raw)
        if not sym or sym in seen:
            continue
        else:
            seen.add(sym)
        raw_time = str(row.get("time") or "").strip().lower()
        timing = TIMING_MAP.get(raw_time)
        explicit_status = str(row.get("status") or "").strip().lower()
        if explicit_status in {"confirmed", "estimated"}:
            status = explicit_status
        elif timing is not None or raw_time == "time-during-market":
            status = "confirmed"
        else:
            status = "estimated"
        out.append(
            CalendarEarning(
                symbol=sym,
                report_date=report_date,
                timing=timing,
                status=status,
                source="nasdaq",
            )
        )
    return out


def fetch_earnings_day(
    http: httpx.Client,
    report_date: str,
    *,
    limiter: NasdaqRateLimiter | None = None,
) -> list[CalendarEarning]:
    bucket = RATE_LIMITER if limiter is None else limiter
    bucket.acquire()
    response = http.get("/api/calendar/earnings", params={"date": report_date})
    response.raise_for_status()
    return parse_calendar_day(response.json(), report_date)


def fetch_earnings_window(
    http: httpx.Client,
    start_day: date,
    *,
    days: int = WINDOW_DAYS,
    limiter: NasdaqRateLimiter | None = None,
) -> list[CalendarEarning]:
    """Fetch upcoming weekday earnings over `[start_day, start_day + days]`."""
    dedup: dict[tuple[str, str], CalendarEarning] = {}
    for offset in range(max(0, days) + 1):
        day = start_day + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        else:
            pass
        iso = day.isoformat()
        for item in fetch_earnings_day(http, iso, limiter=limiter):
            dedup[(item.symbol, item.report_date)] = item
    return sorted(dedup.values(), key=lambda item: (item.report_date, item.symbol))
