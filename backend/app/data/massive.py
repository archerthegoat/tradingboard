"""Massive (formerly Polygon.io) REST adapter for free EOD US stocks/ETFs and FX daily bars.

Canonical price basis: `adjusted=true` is split-adjusted ONLY (never adjusted for cash dividends),
matching TradingBoard's canonical price basis across `daily_bars`.

Free-tier guardrails (Stocks Basic / Currencies Basic, $0/mo):
- 5 API calls per minute per asset class (enforced via `MassiveRateLimiter`).
- Grouped daily endpoints return all ~12,000 US stocks/ETFs or global FX pairs in 1 call/day.
- 2-year rolling historical lookback window (`FREE_HISTORY_CALENDAR_DAYS = 720`).
- API key is sent via `Authorization: Bearer` header so secrets never appear in URLs or logs.
"""

from __future__ import annotations

import math
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx

from app.data import freshness, yahoo
from app.domain.bars import NEW_YORK, Bar

BASE_URL = "https://api.massive.com"
DEFAULT_CALLS_PER_MINUTE = 5.0
RATE_SAFETY_BUFFER_SECONDS = 0.2
FREE_HISTORY_CALENDAR_DAYS = 720
RATE_LIMIT_BACKOFF_SECONDS: tuple[float, ...] = (15.0, 30.0)

_US_EQUITY_RE = re.compile(r"^[A-Z]{1,5}(?:[.-][A-Z])?$")
_SHARE_CLASS_HYPHEN_RE = re.compile(r"^([A-Z]{1,4})-([A-Z])$")
_SHARE_CLASS_DOT_RE = re.compile(r"^([A-Z]{1,4})\.([A-C])$")

# Cash indices and non-US equities that Massive Stocks Basic does not serve.
INDEX_SYMBOLS: frozenset[str] = frozenset({"SPX", "NDX", "DJI", "VIX", "RUT"})
NON_US_EXPLICIT_SYMBOLS: frozenset[str] = frozenset({"YCA.L", "SKHY"})
NON_STOCK_SYMBOLS: frozenset[str] = (
    INDEX_SYMBOLS | NON_US_EXPLICIT_SYMBOLS | yahoo.MACRO_BAR_SYMBOLS
)

# Mapping from TradingBoard symbol to Massive FX pair (without the `C:` prefix).
FX_PAIR_MAP: dict[str, str] = {
    "USDJPY": "USDJPY",
    "USDTWD": "USDTWD",
    "GOLD": "XAUUSD",
    "SILVER": "XAGUSD",
}
FX_DERIVED_SYMBOLS: frozenset[str] = frozenset({"DXY"})
FX_ALL_SYMBOLS: frozenset[str] = frozenset(FX_PAIR_MAP) | FX_DERIVED_SYMBOLS

# Symbols not covered by Massive Stocks/FX Basic, Longbridge, or FRED (refreshed via CBOE/CNBC
# when available, with Yahoo best-effort non-blocking fallback).
YAHOO_ONLY_PROPRIETARY_SYMBOLS: frozenset[str] = frozenset(
    {"RUT", "MOVE", "COPPER", "YCA.L", "SKHY"}
)


class MassiveConfigError(RuntimeError):
    """Raised when `MASSIVE_API_KEY` (or legacy `POLYGON_API_KEY`) is missing."""


class MassiveAuthError(RuntimeError):
    """Raised when Massive rejects the API key (HTTP 401)."""


class MassiveNotAuthorizedError(RuntimeError):
    """Raised when the current Massive plan does not entitle a requested asset class/range (403)."""


class MassiveRateLimitError(RuntimeError):
    """Raised when Massive returns HTTP 429 after bounded retries."""


def api_key() -> str:
    """Return configured Massive API key (`MASSIVE_API_KEY` or legacy `POLYGON_API_KEY`)."""
    primary = os.environ.get("MASSIVE_API_KEY", "").strip()
    if primary:
        return primary
    else:
        return os.environ.get("POLYGON_API_KEY", "").strip()


def is_configured() -> bool:
    return bool(api_key())


def history_lookback_days() -> int:
    """Configured Massive lookback window in calendar days (defaults to 720 for free 2Y tier)."""
    raw = os.environ.get("MASSIVE_HISTORY_DAYS", "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    else:
        return FREE_HISTORY_CALENDAR_DAYS


def free_window_start(end_iso: str, *, lookback_days: int | None = None) -> str:
    """Earliest ISO date safely inside Massive's lookback window relative to `end_iso`."""
    days = history_lookback_days() if lookback_days is None else max(1, lookback_days)
    return (date.fromisoformat(end_iso) - timedelta(days=days)).isoformat()


def allow_same_day() -> bool:
    """True when opted into same-day EOD queries (paid Massive plans; free unlocks 00:00 ET)."""
    return os.environ.get("MASSIVE_ALLOW_SAME_DAY", "").strip().lower() in {"1", "true", "yes"}


def latest_available_session(now: datetime) -> str:
    """Latest NYSE trading session unlocked on Massive's current tier as of `now`.

    Massive's free Stocks/Currencies Basic tiers unlock a session's grouped EOD bar after
    `00:00 America/New_York` (strictly `< ny_today`). Paid plans can set
    `MASSIVE_ALLOW_SAME_DAY=1` to use `freshness.latest_us_session(now)`.
    """
    if allow_same_day():
        return freshness.latest_us_session(now)
    else:
        pass
    cur = now.astimezone(NEW_YORK).date() - timedelta(days=1)
    while not freshness.is_nyse_trading_day(cur):
        cur -= timedelta(days=1)
    return cur.isoformat()


def is_stock_symbol(symbol: str) -> bool:
    """True when `symbol` is a US equity/ETF eligible for Massive Stocks Basic."""
    upper = symbol.strip().upper()
    if not upper or upper in NON_STOCK_SYMBOLS:
        return False
    else:
        return bool(_US_EQUITY_RE.match(upper))


def canonical_stock_symbol(symbol: str) -> str:
    """Normalize US share-class dot tickers (`BRK.B`/`BF.B`) to canonical hyphen (`BRK-B`).

    Explicit non-US/index/macro symbols (e.g. `YCA.L`, `SKHY`) and non-share-class exchange
    suffixes (e.g. `CCO.TO`, `000660.KS`) are preserved unchanged.
    """
    upper = symbol.strip().upper()
    if not upper or upper in NON_STOCK_SYMBOLS:
        return upper
    else:
        pass
    match = _SHARE_CLASS_DOT_RE.match(upper)
    if match is not None:
        return f"{match.group(1)}-{match.group(2)}"
    else:
        return upper


def to_stock_ticker(symbol: str) -> str:
    """Normalize share-class tickers (`BRK-B` or `BRK.B`) to Massive dot notation (`BRK.B`)."""
    canon = canonical_stock_symbol(symbol)
    match = _SHARE_CLASS_HYPHEN_RE.match(canon)
    if match is not None:
        return f"{match.group(1)}.{match.group(2)}"
    else:
        return canon


class MassiveRateLimiter:
    """Thread-safe spacing limiter honoring Massive's 5 req/min free-tier quota."""

    def __init__(
        self,
        calls_per_minute: float = DEFAULT_CALLS_PER_MINUTE,
        *,
        buffer_seconds: float = RATE_SAFETY_BUFFER_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._min_interval = (
            (60.0 / calls_per_minute + max(0.0, buffer_seconds)) if calls_per_minute > 0 else 0.0
        )
        self._clock = clock
        self._sleeper = sleeper
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def acquire(self) -> None:
        if self._min_interval <= 0.0:
            return
        else:
            pass
        while True:
            with self._lock:
                now = self._clock()
                wait = self._next_allowed - now
                if wait <= 0.0:
                    self._next_allowed = now + self._min_interval
                    return
                else:
                    pass
            self._sleeper(wait)


STOCK_LIMITER = MassiveRateLimiter()
FX_LIMITER = MassiveRateLimiter()


def client(key: str | None = None) -> httpx.Client:
    """Create an httpx client authenticated via `Authorization: Bearer` header."""
    resolved = (key if key is not None else api_key()).strip()
    if not resolved:
        raise MassiveConfigError("未配置 MASSIVE_API_KEY（请在 .env 中填写后重试）")
    else:
        pass
    base = os.environ.get("MASSIVE_BASE_URL", BASE_URL).strip() or BASE_URL
    return httpx.Client(
        base_url=base,
        headers={
            "Authorization": f"Bearer {resolved}",
            "Accept": "application/json",
        },
        timeout=30.0,
    )


def _finite_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    else:
        pass
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    else:
        return num


def _bar_from_agg(
    entry: object,
    *,
    forced_date: str | None = None,
    include_volume: bool = True,
) -> Bar | None:
    if not isinstance(entry, dict):
        return None
    else:
        pass
    o = _finite_float(entry.get("o"))
    h = _finite_float(entry.get("h"))
    lo = _finite_float(entry.get("l"))
    c = _finite_float(entry.get("c"))
    if (
        o is None
        or h is None
        or lo is None
        or c is None
        or o <= 0.0
        or h <= 0.0
        or lo <= 0.0
        or c <= 0.0
    ):
        return None
    else:
        pass

    if forced_date is not None:
        day = forced_date
    else:
        ts_ms = _finite_float(entry.get("t"))
        if ts_ms is None:
            return None
        else:
            day = datetime.fromtimestamp(ts_ms / 1000.0, tz=UTC).astimezone(NEW_YORK).date()
            day = day.isoformat()

    vol: float | None = None
    if include_volume:
        raw_vol = _finite_float(entry.get("v"))
        vol = raw_vol if raw_vol is not None and raw_vol > 0.0 else None
    else:
        vol = None

    high_val = max(h, o, c)
    low_val = min(lo, o, c)
    return Bar(date=day, open=o, high=high_val, low=low_val, close=c, volume=vol)


def _get_json(
    http: httpx.Client,
    path: str,
    params: dict[str, str],
    *,
    limiter: MassiveRateLimiter,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, object]:
    attempt = 0
    while True:
        limiter.acquire()
        response = http.get(path, params=params)
        if response.status_code == 401:
            raise MassiveAuthError("Massive API Key 无效或未授权（HTTP 401）")
        elif response.status_code == 403:
            detail = _extract_error_detail(response)
            raise MassiveNotAuthorizedError(f"Massive 订阅权限受限（HTTP 403）：{detail}")
        elif response.status_code == 429:
            if attempt < len(RATE_LIMIT_BACKOFF_SECONDS):
                sleeper(RATE_LIMIT_BACKOFF_SECONDS[attempt])
                attempt += 1
                continue
            else:
                raise MassiveRateLimitError("Massive API 限流（HTTP 429，保留旧数据）")
        else:
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("Massive API 返回非对象 JSON")
            elif str(payload.get("status", "")).upper() == "ERROR":
                detail = str(payload.get("error") or payload.get("message") or "unknown error")
                raise ValueError(f"Massive API 返回错误：{detail[:160]}")
            else:
                return payload


def _extract_error_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return "not authorized"
    if isinstance(body, dict):
        msg = body.get("message") or body.get("error") or body.get("status")
        if msg:
            return str(msg)[:160]
        else:
            return "not authorized"
    else:
        return "not authorized"


def parse_grouped_stocks(payload: object, session_date: str) -> dict[str, Bar]:
    """Parse `/v2/aggs/grouped/locale/us/market/stocks/{date}` into `{massive_ticker: Bar}`."""
    if not isinstance(payload, dict):
        raise ValueError("Massive grouped stocks 返回非对象 JSON")
    else:
        pass
    results = payload.get("results")
    if not isinstance(results, list):
        return {}
    else:
        pass
    bars: dict[str, Bar] = {}
    for entry in results:
        if not isinstance(entry, dict):
            continue
        else:
            pass
        raw_ticker = entry.get("T")
        if not isinstance(raw_ticker, str) or not raw_ticker.strip():
            continue
        else:
            pass
        bar = _bar_from_agg(entry, forced_date=session_date, include_volume=True)
        if bar is not None:
            bars[raw_ticker.strip().upper()] = bar
        else:
            pass
    return bars


def parse_grouped_fx(payload: object, session_date: str) -> dict[str, Bar]:
    """Parse `/v2/aggs/grouped/locale/global/market/fx/{date}` into `{pair: Bar}` (volume=None)."""
    if not isinstance(payload, dict):
        raise ValueError("Massive grouped fx 返回非对象 JSON")
    else:
        pass
    results = payload.get("results")
    if not isinstance(results, list):
        return {}
    else:
        pass
    bars: dict[str, Bar] = {}
    for entry in results:
        if not isinstance(entry, dict):
            continue
        else:
            pass
        raw_ticker = entry.get("T")
        if not isinstance(raw_ticker, str) or not raw_ticker.strip():
            continue
        else:
            pass
        ticker = raw_ticker.strip().upper()
        pair = ticker[2:] if ticker.startswith("C:") else ticker
        bar = _bar_from_agg(entry, forced_date=session_date, include_volume=False)
        if bar is not None:
            bars[pair] = bar
        else:
            pass
    return bars


def parse_ticker_aggs(payload: object, *, include_volume: bool = True) -> list[Bar]:
    """Parse `/v2/aggs/ticker/{ticker}/range/1/day/{start}/{end}` into sorted `Bar` list."""
    if not isinstance(payload, dict):
        raise ValueError("Massive ticker aggs 返回非对象 JSON")
    else:
        pass
    results = payload.get("results")
    if not isinstance(results, list):
        return []
    else:
        pass
    by_date: dict[str, Bar] = {}
    for entry in results:
        bar = _bar_from_agg(entry, forced_date=None, include_volume=include_volume)
        if bar is not None:
            by_date[bar.date] = bar
        else:
            pass
    return [by_date[d] for d in sorted(by_date)]


def parse_splits(payload: object) -> list[yahoo.SplitEvent]:
    """Parse `/v3/reference/splits` JSON into `SplitEvent` list (`ratio = split_to/split_from`)."""
    if not isinstance(payload, dict):
        raise ValueError("Massive splits 返回非对象 JSON")
    else:
        pass
    results = payload.get("results")
    if not isinstance(results, list):
        return []
    else:
        pass
    splits: list[yahoo.SplitEvent] = []
    for entry in results:
        if not isinstance(entry, dict):
            continue
        else:
            pass
        exec_date = entry.get("execution_date")
        num = _finite_float(entry.get("split_to"))
        den = _finite_float(entry.get("split_from"))
        if (
            not isinstance(exec_date, str)
            or len(exec_date) < 10
            or num is None
            or den is None
            or num <= 0.0
            or den <= 0.0
        ):
            continue
        else:
            splits.append(yahoo.SplitEvent(exec_date[:10], num, den, num / den))
    splits.sort(key=lambda s: s.date)
    return splits


def fetch_grouped_stocks(
    http: httpx.Client,
    session_date: str,
    *,
    adjusted: bool = True,
    limiter: MassiveRateLimiter | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, Bar]:
    """Fetch split-adjusted (non-dividend-adjusted) daily bars for all US stocks/ETFs on one day."""
    bucket = STOCK_LIMITER if limiter is None else limiter
    payload = _get_json(
        http,
        f"/v2/aggs/grouped/locale/us/market/stocks/{session_date}",
        {"adjusted": "true" if adjusted else "false", "include_otc": "false"},
        limiter=bucket,
        sleeper=sleeper,
    )
    return parse_grouped_stocks(payload, session_date)


def fetch_grouped_fx(
    http: httpx.Client,
    session_date: str,
    *,
    adjusted: bool = True,
    limiter: MassiveRateLimiter | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, Bar]:
    """Fetch daily FX bars (and XAUUSD/XAGUSD when included) for all global pairs on one day."""
    bucket = FX_LIMITER if limiter is None else limiter
    payload = _get_json(
        http,
        f"/v2/aggs/grouped/locale/global/market/fx/{session_date}",
        {"adjusted": "true" if adjusted else "false"},
        limiter=bucket,
        sleeper=sleeper,
    )
    return parse_grouped_fx(payload, session_date)


def fetch_ticker_daily(
    http: httpx.Client,
    symbol: str,
    start: str,
    end: str,
    *,
    adjusted: bool = True,
    limiter: MassiveRateLimiter | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> list[Bar]:
    """Fetch split-adjusted daily bars for one US stock/ETF ticker."""
    bucket = STOCK_LIMITER if limiter is None else limiter
    ticker = to_stock_ticker(symbol)
    params = {
        "adjusted": "true" if adjusted else "false",
        "sort": "asc",
        "limit": "50000",
    }
    try:
        payload = _get_json(
            http,
            f"/v2/aggs/ticker/{ticker}/range/1/day/{start}/{end}",
            params,
            limiter=bucket,
            sleeper=sleeper,
        )
    except MassiveNotAuthorizedError:
        clamped = free_window_start(end)
        if start < clamped:
            payload = _get_json(
                http,
                f"/v2/aggs/ticker/{ticker}/range/1/day/{clamped}/{end}",
                params,
                limiter=bucket,
                sleeper=sleeper,
            )
        else:
            raise
    return parse_ticker_aggs(payload, include_volume=True)


def fetch_splits(
    http: httpx.Client,
    symbol: str,
    *,
    execution_date_gte: str | None = None,
    limiter: MassiveRateLimiter | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> list[yahoo.SplitEvent]:
    """Fetch official stock split events for split-healing calibration."""
    bucket = STOCK_LIMITER if limiter is None else limiter
    ticker = to_stock_ticker(symbol)
    params: dict[str, str] = {"ticker": ticker, "limit": "100"}
    if execution_date_gte is not None:
        params["execution_date.gte"] = execution_date_gte
    else:
        pass
    payload = _get_json(http, "/v3/reference/splits", params, limiter=bucket, sleeper=sleeper)
    return parse_splits(payload)


def parse_dividends(payload: object) -> list[yahoo.DividendEvent]:
    """Parse `/v3/reference/dividends` JSON into sorted, per-ex-date summed `DividendEvent` list."""
    if not isinstance(payload, dict):
        raise ValueError("Massive dividends 返回非对象 JSON")
    else:
        pass
    results = payload.get("results")
    if not isinstance(results, list):
        return []
    else:
        pass
    totals: dict[str, tuple[float, int]] = {}
    for entry in results:
        if not isinstance(entry, dict):
            continue
        else:
            pass
        ex_date = entry.get("ex_dividend_date")
        amount = _finite_float(entry.get("cash_amount"))
        if not isinstance(ex_date, str) or len(ex_date) < 10 or amount is None or amount <= 0.0:
            continue
        else:
            day = ex_date[:10]
            prev_amt, prev_cnt = totals.get(day, (0.0, 0))
            totals[day] = (round(prev_amt + amount, 10), prev_cnt + 1)
    return [
        yahoo.DividendEvent(ex_date=day, cash_amount=totals[day][0], raw_count=totals[day][1])
        for day in sorted(totals)
    ]


def fetch_dividends(
    http: httpx.Client,
    symbol: str,
    *,
    ex_dividend_date_gte: str | None = None,
    ex_dividend_date_lte: str | None = None,
    limiter: MassiveRateLimiter | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    max_pages: int = 5,
) -> list[yahoo.DividendEvent]:
    """Fetch split-adjusted cash dividend events from Massive `/v3/reference/dividends`."""
    bucket = STOCK_LIMITER if limiter is None else limiter
    ticker = to_stock_ticker(symbol)
    params: dict[str, str] = {
        "ticker": ticker,
        "limit": "1000",
        "sort": "ex_dividend_date",
        "order": "asc",
    }
    if ex_dividend_date_gte is not None:
        params["ex_dividend_date.gte"] = ex_dividend_date_gte
    else:
        pass
    if ex_dividend_date_lte is not None:
        params["ex_dividend_date.lte"] = ex_dividend_date_lte
    else:
        pass

    combined_results: list[object] = []
    next_path = "/v3/reference/dividends"
    next_params: dict[str, str] = params
    for _ in range(max(1, max_pages)):
        payload = _get_json(http, next_path, next_params, limiter=bucket, sleeper=sleeper)
        page_rows = payload.get("results")
        if isinstance(page_rows, list):
            combined_results.extend(page_rows)
        else:
            pass
        next_url = payload.get("next_url")
        if isinstance(next_url, str) and next_url.strip():
            parsed = urlsplit(next_url.strip())
            if not parsed.path:
                break
            else:
                next_path = parsed.path
                next_params = {k: vals[-1] for k, vals in parse_qs(parsed.query).items() if vals}
        else:
            break
    return parse_dividends({"results": combined_results})


# Massive `/v3/reference/tickers/{ticker}` type codes for individual equities vs ETFs/funds.
MASSIVE_EQUITY_TYPES: frozenset[str] = frozenset({"CS", "ADRC", "ADRP", "NYRS", "OS", "PFD"})
MASSIVE_ETF_TYPES: frozenset[str] = frozenset({"ETF", "ETV", "ETN", "ETS", "FUND"})


@dataclass(frozen=True)
class TickerReference:
    ticker: str
    name: str | None
    market: str | None
    ticker_type: str | None
    active: bool


def parse_ticker_reference(payload: object) -> TickerReference | None:
    """Parse Massive `/v3/reference/tickers/{ticker}` JSON into a `TickerReference`."""
    if not isinstance(payload, dict):
        raise ValueError("Massive ticker reference 返回非对象 JSON")
    elif str(payload.get("status", "")).upper() == "ERROR":
        detail = str(payload.get("error") or payload.get("message") or "unknown error")
        raise ValueError(f"Massive API 返回错误：{detail[:160]}")
    else:
        pass
    results = payload.get("results")
    if not isinstance(results, dict):
        return None
    else:
        pass
    raw_ticker = results.get("ticker")
    if not isinstance(raw_ticker, str) or not raw_ticker.strip():
        return None
    else:
        pass
    raw_name = results.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None
    raw_market = results.get("market")
    market = (
        raw_market.strip().lower() if isinstance(raw_market, str) and raw_market.strip() else None
    )
    raw_type = results.get("type")
    ttype = raw_type.strip().upper() if isinstance(raw_type, str) and raw_type.strip() else None
    active = bool(results.get("active", True))
    return TickerReference(
        ticker=raw_ticker.strip().upper(),
        name=name,
        market=market,
        ticker_type=ttype,
        active=active,
    )


def is_equity_reference(ref: TickerReference) -> bool:
    """True only for active US individual stocks / ADRs (excludes ETFs, ETNs, funds, indices)."""
    return ref.active and ref.market == "stocks" and ref.ticker_type in MASSIVE_EQUITY_TYPES


def fetch_ticker_reference(
    http: httpx.Client,
    symbol: str,
    *,
    limiter: MassiveRateLimiter | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> TickerReference | None:
    """Fetch `/v3/reference/tickers/{ticker}` metadata; returns `None` on HTTP 404."""
    bucket = STOCK_LIMITER if limiter is None else limiter
    ticker = to_stock_ticker(symbol)
    attempt = 0
    while True:
        bucket.acquire()
        response = http.get(f"/v3/reference/tickers/{ticker}")
        if response.status_code == 404:
            return None
        elif response.status_code == 401:
            raise MassiveAuthError("Massive API Key 无效或未授权（HTTP 401）")
        elif response.status_code == 403:
            detail = _extract_error_detail(response)
            raise MassiveNotAuthorizedError(f"Massive 订阅权限受限（HTTP 403）：{detail}")
        elif response.status_code == 429:
            if attempt < len(RATE_LIMIT_BACKOFF_SECONDS):
                sleeper(RATE_LIMIT_BACKOFF_SECONDS[attempt])
                attempt += 1
                continue
            else:
                raise MassiveRateLimitError("Massive API 限流（HTTP 429）")
        else:
            response.raise_for_status()
            return parse_ticker_reference(response.json())
