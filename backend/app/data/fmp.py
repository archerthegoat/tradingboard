"""Financial Modeling Prep: split-adjusted daily bars (`historical-price-eod/full` and
`eod-bulk`), ETF holdings and names, with global token-bucket pacing."""

import csv
import io
import json
import math
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from app.domain.bars import Bar

BASE_URL = "https://financialmodelingprep.com/stable"
DEFAULT_RATE_PER_SEC = 4.0
DEFAULT_RATE_CAPACITY = 4.0
PROVIDER_SYMBOL = {
    "SPX": "^GSPC",
    "NDX": "^NDX",
    "DJI": "^DJI",
    "RUT": "^RUT",
    "VIX": "^VIX",
    "MOVE": "^MOVE",
    "DXY": "DX-Y.NYB",
    "US3M": "^IRX",
    "US10Y": "^TNX",
    "US30Y": "^TYX",
    "GOLD": "GCUSD",
    "SILVER": "SIUSD",
    "COPPER": "HGUSD",
    "WTI": "CLUSD",
}


def client() -> httpx.Client:
    return httpx.Client(base_url=BASE_URL, params={"apikey": os.environ["FMP_API_KEY"]}, timeout=20)


class TokenBucket:
    """Thread-safe reservation token bucket for pacing outbound FMP HTTP requests."""

    def __init__(
        self,
        rate_per_sec: float = DEFAULT_RATE_PER_SEC,
        capacity: float = DEFAULT_RATE_CAPACITY,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if rate_per_sec <= 0 or capacity <= 0:
            raise ValueError("rate_per_sec and capacity must be positive")
        else:
            pass
        self.rate_per_sec = float(rate_per_sec)
        self.capacity = float(capacity)
        self._clock = clock
        self._sleeper = sleeper
        self._tokens = float(capacity)
        self._last = float(clock())
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._tokens = self.capacity
            self._last = float(self._clock())

    def acquire(self, tokens: float = 1.0) -> float:
        """Consume `tokens`, sleeping if needed; returns total seconds waited."""
        if tokens <= 0:
            raise ValueError("tokens must be positive")
        else:
            pass
        if tokens > self.capacity:
            raise ValueError("tokens cannot exceed bucket capacity")
        else:
            pass
        with self._lock:
            now = float(self._clock())
            elapsed = max(0.0, now - self._last)
            self._tokens = min(self.capacity, self._tokens + elapsed * self.rate_per_sec)
            if self._tokens >= tokens and now >= self._last:
                self._tokens -= tokens
                self._last = now
                wait = 0.0
            else:
                base = max(now, self._last)
                deficit = tokens - self._tokens
                new_last = base + deficit / self.rate_per_sec
                wait = max(0.0, new_last - now)
                self._tokens = 0.0
                self._last = new_last
        if wait > 0.0:
            self._sleeper(wait)
        else:
            pass
        return wait


RATE_LIMITER = TokenBucket()


@dataclass(frozen=True)
class Earning:
    symbol: str
    date: str


@dataclass(frozen=True)
class Headline:
    date: str
    title: str


def parse_stock_news(rows: object) -> list[Headline]:
    """Titles from /news/stock. Anything that is not a title with a date is dropped."""
    if not isinstance(rows, list):
        return []
    else:
        pass
    found = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        else:
            pass
        title = row.get("title")
        day = str(row.get("publishedDate") or "")[:10]
        if isinstance(title, str) and title.strip() and len(day) == 10:
            found.append(Headline(day, title.strip()))
        else:
            pass
    return found[:5]


def parse_general_news(rows: object) -> list[Headline]:
    return parse_stock_news(rows)


def parse_calendar(rows: object, start: str, end: str) -> list[Headline]:
    """US high-impact releases from /economic-calendar, inside the window."""
    if not isinstance(rows, list):
        return []
    else:
        pass
    found = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        else:
            pass
        if row.get("country") not in {"US", "USA"} or row.get("impact") != "High":
            continue
        else:
            pass
        day = str(row.get("date") or "")[:10]
        name = row.get("event")
        if not isinstance(name, str) or len(day) != 10 or not start <= day <= end:
            continue
        else:
            pass
        found.append(Headline(day, name.strip()))
    return sorted(found, key=lambda item: item.date)[:6]


def fetch_stock_news(http: httpx.Client, symbol: str) -> list[Headline]:
    response = http.get("/news/stock", params={"symbols": symbol, "limit": 5})
    response.raise_for_status()
    return parse_stock_news(response.json())


def fetch_general_news(http: httpx.Client) -> list[Headline]:
    response = http.get("/news/general-latest", params={"page": 0, "limit": 5})
    response.raise_for_status()
    return parse_general_news(response.json())


def fetch_calendar(http: httpx.Client, start: str, end: str) -> list[Headline]:
    response = http.get("/economic-calendar", params={"from": start, "to": end})
    response.raise_for_status()
    return parse_calendar(response.json(), start, end)


def fetch_earnings(http: httpx.Client, start: str, end: str) -> list[Earning]:
    """Announcement dates from /earnings-calendar."""
    response = http.get("/earnings-calendar", params={"from": start, "to": end})
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list):
        raise ValueError("FMP returned an unexpected response")
    else:
        pass
    found = []
    for row in rows:
        symbol, day = row.get("symbol"), (row.get("date") or "")[:10]
        if symbol and day:
            found.append(Earning(symbol, day))
        else:
            pass
    return sorted(found, key=lambda item: (item.date, item.symbol))


def _parse_float(value: object) -> float | None:
    if value is None or value == "":
        return None
    else:
        pass
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if math.isfinite(parsed):
        return parsed
    else:
        return None


def _bar_from_row(row: dict[str, object]) -> tuple[str, Bar] | None:
    symbol = str(row.get("symbol") or "").strip()
    day = str(row.get("date") or "").strip()[:10]
    open_p = _parse_float(row.get("open"))
    high_p = _parse_float(row.get("high"))
    low_p = _parse_float(row.get("low"))
    close_p = _parse_float(row.get("close"))
    if (
        not symbol
        or len(day) != 10
        or open_p is None
        or high_p is None
        or low_p is None
        or close_p is None
        or open_p <= 0
        or high_p <= 0
        or low_p <= 0
        or close_p <= 0
        or high_p < low_p
    ):
        return None
    else:
        pass
    vol_raw = _parse_float(row.get("volume"))
    vol = vol_raw if vol_raw is not None and vol_raw > 0 else None
    return symbol, Bar(day, open_p, high_p, low_p, close_p, vol)


def parse_eod_bulk(text: str, content_type: str = "") -> dict[str, Bar]:
    """Parse FMP `/stable/eod-bulk` CSV or JSON payload into `{symbol: Bar}` (split-adjusted OHLC).

    Uses `open`/`high`/`low`/`close` (excluding dividend-adjusted `adjClose`) to match
    `historical-price-eod/full`.
    """
    stripped = text.lstrip()
    if not stripped:
        return {}
    else:
        pass
    is_json = "json" in content_type.lower() or stripped.startswith(("[", "{"))
    rows: list[dict[str, object]]
    if is_json:
        try:
            decoded = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"FMP eod-bulk returned invalid JSON: {exc}") from exc
        if not isinstance(decoded, list):
            raise ValueError("FMP eod-bulk returned an unexpected JSON response")
        else:
            pass
        rows = [r for r in decoded if isinstance(r, dict)]
    else:
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames or "symbol" not in reader.fieldnames:
            raise ValueError("FMP eod-bulk returned an unexpected CSV response")
        else:
            pass
        rows = list(reader)

    bars: dict[str, Bar] = {}
    for row in rows:
        parsed = _bar_from_row(row)
        if parsed is not None:
            sym, bar = parsed
            bars[sym] = bar
        else:
            pass
    return bars


def fetch_eod_bulk(
    http: httpx.Client,
    day: str,
    *,
    limiter: TokenBucket | None = None,
) -> dict[str, Bar]:
    """Fetch one session's bulk split-adjusted daily bars from `/eod-bulk`."""
    bucket = RATE_LIMITER if limiter is None else limiter
    bucket.acquire()
    response = http.get("/eod-bulk", params={"date": day})
    response.raise_for_status()
    parsed = parse_eod_bulk(response.text, response.headers.get("content-type", ""))
    return {sym: bar for sym, bar in parsed.items() if bar.date == day}


def fetch_daily(
    http: httpx.Client,
    symbol: str,
    start: str,
    end: str,
    *,
    limiter: TokenBucket | None = None,
) -> list[Bar]:
    """Ascending bars; zero volume (indices report 0) is stored as missing."""
    bucket = RATE_LIMITER if limiter is None else limiter
    bucket.acquire()
    response = http.get(
        "/historical-price-eod/full",
        params={"symbol": PROVIDER_SYMBOL.get(symbol, symbol), "from": start, "to": end},
    )
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list):
        raise ValueError("FMP returned an unexpected response")
    else:
        pass
    return [
        Bar(r["date"], r["open"], r["high"], r["low"], r["close"], r["volume"] or None)
        for r in sorted(rows, key=lambda r: r["date"])
    ]


@dataclass(frozen=True)
class Holding:
    asset: str
    name: str | None
    weight: float
    as_of: str


def fetch_holdings(http: httpx.Client, etf: str, top: int = 15) -> list[Holding]:
    """Largest holdings by weight; rows without a code (cash, swaps) are dropped."""
    response = http.get("/etf/holdings", params={"symbol": etf})
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list):
        raise ValueError("FMP returned an unexpected response")
    else:
        pass
    rows = sorted(
        (r for r in rows if r.get("asset") and r.get("weightPercentage")),
        key=lambda r: -r["weightPercentage"],
    )
    return [
        Holding(r["asset"], r.get("name"), r["weightPercentage"], r["updatedAt"][:10])
        for r in rows[:top]
    ]


# Fundamentals for valuation: kind -> (endpoint, extra params).
FUNDAMENTALS = {
    "income_quarter": ("/income-statement", {"period": "quarter", "limit": 44}),
    "cashflow_quarter": ("/cash-flow-statement", {"period": "quarter", "limit": 8}),
    "balance_quarter": ("/balance-sheet-statement", {"period": "quarter", "limit": 44}),
    "profile": ("/profile", {}),
    "estimates": ("/analyst-estimates", {"period": "annual", "limit": 10}),
    "price_target": ("/price-target-consensus", {}),
}


def fetch_fundamental(http: httpx.Client, symbol: str, kind: str) -> list[dict]:
    """Rows as FMP returns them (newest first for statements)."""
    path, params = FUNDAMENTALS[kind]
    response = http.get(path, params={"symbol": symbol, **params})
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list):
        raise ValueError("FMP returned an unexpected response")
    else:
        pass
    return rows


@dataclass(frozen=True)
class CotReport:
    date: str
    long: float
    short: float


def cot_legs(row: dict) -> tuple[str, float, float] | None:
    """Non-commercial long and short. FMP's ES and NQ report has no leveraged-fund split;
    commercial hedges (`commPositions*`) are left out."""
    day = (row.get("date") or "")[:10]
    long = row.get("noncommPositionsLongAll")
    short = row.get("noncommPositionsShortAll")
    if not day or long is None or short is None:
        return None
    else:
        pass
    return day, float(long), float(short)


def fetch_cot(http: httpx.Client, symbol: str, start: str, end: str) -> list[CotReport]:
    """Non-commercial positions from /commitment-of-traders-report."""
    response = http.get(
        "/commitment-of-traders-report", params={"symbol": symbol, "from": start, "to": end}
    )
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list):
        raise ValueError("FMP returned an unexpected response")
    else:
        pass
    reports = []
    for row in rows:
        legs = cot_legs(row)
        if legs is not None:
            reports.append(CotReport(*legs))
        else:
            pass
    return sorted(reports, key=lambda report: report.date)


@dataclass(frozen=True)
class HolderSummary:
    quarter: str
    shares: float
    holders: int


def fetch_holder_summary(
    http: httpx.Client, symbol: str, year: int, quarter: int
) -> HolderSummary | None:
    """One quarter from /institutional-ownership/symbol-positions-summary."""
    response = http.get(
        "/institutional-ownership/symbol-positions-summary",
        params={"symbol": symbol, "year": year, "quarter": quarter},
    )
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list) or not rows:
        return None
    else:
        pass
    row = rows[0]
    shares = row.get("numberOf13Fshares")
    holders = row.get("investorsHolding")
    if row.get("date") is None or shares is None or holders is None:
        return None
    else:
        pass
    return HolderSummary(row["date"][:10], float(shares), int(holders))


@dataclass(frozen=True)
class InsiderPrint:
    date: str
    name: str
    kind: str
    shares: float
    price: float | None


def fetch_insiders(http: httpx.Client, symbol: str) -> list[InsiderPrint]:
    """Form 4 rows from /insider-trading/search. The page shows 90 days; older rows stay stored."""
    response = http.get(
        "/insider-trading/search", params={"symbol": symbol, "page": 0, "limit": 100}
    )
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list):
        raise ValueError("FMP returned an unexpected response")
    else:
        pass
    prints = []
    for row in rows:
        filed = (row.get("filingDate") or row.get("transactionDate") or "")[:10]
        name = row.get("reportingName")
        shares = row.get("securitiesTransacted")
        if not filed or not name or shares is None:
            continue
        else:
            pass
        price = row.get("price")
        prints.append(
            InsiderPrint(
                filed,
                name,
                _insider_kind(row.get("transactionType") or ""),
                float(shares),
                None if price is None else float(price),
            )
        )
    return prints


def _insider_kind(code: str) -> str:
    prefix = code.split("-", 1)[0]
    return {"P": "公开买入", "S": "公开卖出", "A": "授予", "M": "行权"}.get(prefix, "其他")


def fetch_name(http: httpx.Client, symbol: str) -> str | None:
    response = http.get("/profile", params={"symbol": PROVIDER_SYMBOL.get(symbol, symbol)})
    response.raise_for_status()
    rows = response.json()
    return rows[0].get("companyName") if isinstance(rows, list) and rows else None
