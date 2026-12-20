"""Yahoo Finance v8 chart API adapter (native httpx, zero yfinance/pandas dependency).

Canonical price basis: split-adjusted, dividend-unadjusted (`indicators.quote[0]` OHLC,
never `adjclose`), matching TradingBoard's legacy history so moving averages, drawdowns,
and relative strength stay on one consistent scale.
"""

from __future__ import annotations

import logging
import math
import os
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from app.domain.bars import NEW_YORK, Bar

logger = logging.getLogger(__name__)

BASE_URL = "https://query1.finance.yahoo.com"
FALLBACK_BASE_URL = "https://query2.finance.yahoo.com"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_RATE_PER_SEC = 1.5
DEFAULT_JITTER_FRACTION = 0.30
RATE_LIMIT_STATUSES = frozenset({429, 999})
BACKOFF_SECONDS = (5.0, 15.0, 30.0)
MAX_CONSECUTIVE_429 = 5

# Pinned Yahoo ticker mapping for indices, rates, front-month commodity futures, and FX.
PROVIDER_SYMBOL: dict[str, str] = {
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
    "GOLD": "GC=F",
    "SILVER": "SI=F",
    "COPPER": "HG=F",
    "WTI": "CL=F",
    "USDJPY": "JPY=X",
    "USDTWD": "TWD=X",
}

# Commodities switch from legacy FMP spot (*USD) to Yahoo front-month futures (*=F): never splice.
COMMODITY_FUTURES = frozenset({"GOLD", "SILVER", "COPPER", "WTI"})
RATE_SYMBOLS = frozenset({"US3M", "US10Y", "US30Y"})
MACRO_BAR_SYMBOLS = frozenset(
    {
        "MOVE",
        "DXY",
        "US3M",
        "US10Y",
        "US30Y",
        "GOLD",
        "SILVER",
        "COPPER",
        "WTI",
        "USDJPY",
        "USDTWD",
    }
)
SHARE_CLASS_MAP: dict[str, str] = {
    "BRK.B": "BRK-B",
    "BRK.A": "BRK-A",
    "BF.B": "BF-B",
    "BF.A": "BF-A",
}


class YahooRateLimitError(RuntimeError):
    """Raised when Yahoo returns HTTP 429/999 after backoff or the circuit breaker trips."""


@dataclass(frozen=True)
class SplitEvent:
    date: str
    numerator: float
    denominator: float
    ratio: float


@dataclass(frozen=True)
class DividendEvent:
    """Split-adjusted cash dividend fact on local exchange `ex_date` (summed per ex-date)."""

    ex_date: str
    cash_amount: float
    raw_count: int = 1


def provider_symbol(symbol: str) -> str:
    """Resolve internal TradingBoard symbol to the pinned Yahoo v8 chart ticker."""
    upper = symbol.strip().upper()
    if upper in PROVIDER_SYMBOL:
        return PROVIDER_SYMBOL[upper]
    elif upper in SHARE_CLASS_MAP:
        return SHARE_CLASS_MAP[upper]
    else:
        return upper


def client() -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=20.0,
    )


class YahooRateLimiter:
    """Single-worker-friendly paced token bucket (~1.5 req/s with ±30% jitter)."""

    def __init__(
        self,
        rate_per_sec: float = DEFAULT_RATE_PER_SEC,
        *,
        jitter_fraction: float = DEFAULT_JITTER_FRACTION,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        jitter_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        if rate_per_sec <= 0:
            raise ValueError("rate_per_sec must be positive")
        else:
            pass
        self.rate_per_sec = float(rate_per_sec)
        self.jitter_fraction = max(0.0, float(jitter_fraction))
        self._clock = clock
        self._sleeper = sleeper
        self._jitter_fn = jitter_fn
        self._next_allowed = 0.0
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._next_allowed = 0.0

    def acquire(self) -> float:
        base_interval = 1.0 / self.rate_per_sec
        if self.jitter_fraction > 0.0:
            factor = self._jitter_fn(1.0 - self.jitter_fraction, 1.0 + self.jitter_fraction)
        else:
            factor = 1.0
        interval = max(0.0, base_interval * factor)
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


class YahooCircuitBreaker:
    """Stops Yahoo requests for the rest of a run after consecutive 429/999 responses."""

    def __init__(self, max_consecutive: int = MAX_CONSECUTIVE_429) -> None:
        self.max_consecutive = max(1, int(max_consecutive))
        self._consecutive = 0
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._consecutive >= self.max_consecutive

    @property
    def consecutive_rate_limits(self) -> int:
        with self._lock:
            return self._consecutive

    def record_success(self) -> None:
        with self._lock:
            self._consecutive = 0

    def reset(self) -> None:
        """Reset consecutive rate-limit counter back to zero."""
        self.record_success()

    def record_rate_limit(self) -> bool:
        """Increment consecutive 429/999 counter; return True once breaker is open."""
        with self._lock:
            self._consecutive += 1
            return self._consecutive >= self.max_consecutive


RATE_LIMITER = YahooRateLimiter()
SHARED_BREAKER = YahooCircuitBreaker()


def new_circuit_breaker(max_consecutive: int = MAX_CONSECUTIVE_429) -> YahooCircuitBreaker:
    """Create a clean run-scoped `YahooCircuitBreaker` shared across pipeline stages."""
    return YahooCircuitBreaker(max_consecutive=max_consecutive)


def _resolve_tz(name: object) -> ZoneInfo:
    if isinstance(name, str) and name.strip():
        try:
            return ZoneInfo(name.strip())
        except ZoneInfoNotFoundError:
            return NEW_YORK
    else:
        return NEW_YORK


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


def _to_epoch_range(start: str, end: str) -> tuple[int, int]:
    start_dt = datetime.combine(date.fromisoformat(start), datetime.min.time(), tzinfo=UTC)
    # Include the entire end day plus buffer across exchange timezones.
    end_dt = datetime.combine(
        date.fromisoformat(end) + timedelta(days=2), datetime.min.time(), tzinfo=UTC
    )
    return int(start_dt.timestamp()), int(end_dt.timestamp())


def parse_chart_with_events(
    payload: object,
) -> tuple[list[Bar], list[SplitEvent], list[DividendEvent], bool]:
    """Parse Yahoo v8 chart JSON into split-adjusted Bars, SplitEvents, DividendEvents, and ok.

    `valid_result` is True iff Yahoo returned a valid `chart.result[0]` object (used to
    distinguish verified zero-dividend ETFs from empty/404 responses). Multiple cash
    distributions sharing the same local exchange `ex_date` are summed into one `DividendEvent`.
    Drops any bar row with null/non-finite OHLC (never zero-fills) and never reads `adjclose`.
    """
    if not isinstance(payload, dict):
        raise ValueError("Yahoo chart returned non-object JSON")
    else:
        pass
    chart = payload.get("chart")
    if not isinstance(chart, dict):
        raise ValueError("Yahoo chart response missing 'chart' envelope")
    else:
        pass
    if chart.get("error"):
        err = chart["error"]
        desc = err.get("description") if isinstance(err, dict) else str(err)
        raise ValueError(f"Yahoo chart error: {desc}")
    else:
        pass
    results = chart.get("result")
    if not isinstance(results, list) or not results:
        return [], [], [], False
    else:
        pass
    item = results[0]
    if not isinstance(item, dict):
        return [], [], [], False
    else:
        pass

    meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
    tz = _resolve_tz(meta.get("exchangeTimezoneName"))
    timestamps = item.get("timestamp")
    indicators = item.get("indicators") if isinstance(item.get("indicators"), dict) else {}
    quotes = indicators.get("quote") if isinstance(indicators.get("quote"), list) else []
    quote = quotes[0] if quotes and isinstance(quotes[0], dict) else {}

    bars_by_date: dict[str, Bar] = {}
    if isinstance(timestamps, list) and quote:
        opens = quote.get("open") if isinstance(quote.get("open"), list) else []
        highs = quote.get("high") if isinstance(quote.get("high"), list) else []
        lows = quote.get("low") if isinstance(quote.get("low"), list) else []
        closes = quote.get("close") if isinstance(quote.get("close"), list) else []
        volumes = quote.get("volume") if isinstance(quote.get("volume"), list) else []
        count = min(len(timestamps), len(opens), len(highs), len(lows), len(closes))
        for idx in range(count):
            ts = timestamps[idx]
            if not isinstance(ts, (int, float)) or isinstance(ts, bool):
                continue
            else:
                pass
            o = _finite_float(opens[idx])
            h = _finite_float(highs[idx])
            lo = _finite_float(lows[idx])
            c = _finite_float(closes[idx])
            if o is None or h is None or lo is None or c is None:
                continue
            else:
                pass
            raw_vol = volumes[idx] if idx < len(volumes) else None
            vol_num = _finite_float(raw_vol)
            vol = vol_num if vol_num is not None and vol_num > 0 else None
            day = datetime.fromtimestamp(float(ts), tz=UTC).astimezone(tz).date().isoformat()
            bars_by_date[day] = Bar(day, o, h, lo, c, vol)
    else:
        pass

    splits: list[SplitEvent] = []
    events = item.get("events") if isinstance(item.get("events"), dict) else {}
    raw_splits = events.get("splits") if isinstance(events.get("splits"), dict) else {}
    for entry in raw_splits.values():
        if not isinstance(entry, dict):
            continue
        else:
            pass
        ts = entry.get("date")
        num = _finite_float(entry.get("numerator"))
        den = _finite_float(entry.get("denominator"))
        if (
            not isinstance(ts, (int, float))
            or isinstance(ts, bool)
            or num is None
            or den is None
            or num <= 0
            or den <= 0
        ):
            continue
        else:
            pass
        day = datetime.fromtimestamp(float(ts), tz=UTC).astimezone(tz).date().isoformat()
        splits.append(SplitEvent(day, num, den, num / den))
    splits.sort(key=lambda s: s.date)

    div_sums: dict[str, float] = {}
    div_counts: dict[str, int] = {}
    raw_divs = events.get("dividends") if isinstance(events.get("dividends"), dict) else {}
    for entry in raw_divs.values():
        if not isinstance(entry, dict):
            continue
        else:
            pass
        ts = entry.get("date")
        amt = _finite_float(entry.get("amount"))
        if not isinstance(ts, (int, float)) or isinstance(ts, bool) or amt is None or amt <= 0.0:
            continue
        else:
            pass
        ex_day = datetime.fromtimestamp(float(ts), tz=UTC).astimezone(tz).date().isoformat()
        div_sums[ex_day] = div_sums.get(ex_day, 0.0) + amt
        div_counts[ex_day] = div_counts.get(ex_day, 0) + 1

    sym_label = str(meta.get("symbol") or "").strip() or "unknown"
    dividends: list[DividendEvent] = []
    for ex_day in sorted(div_sums):
        cnt = div_counts[ex_day]
        total_amt = div_sums[ex_day]
        if cnt > 1:
            logger.info(
                "Yahoo returned %d dividend entries on %s for %s; summed cash_amount=%.8f",
                cnt,
                ex_day,
                sym_label,
                total_amt,
            )
        else:
            pass
        dividends.append(DividendEvent(ex_date=ex_day, cash_amount=total_amt, raw_count=cnt))

    ordered_bars = [bars_by_date[d] for d in sorted(bars_by_date)]
    return ordered_bars, splits, dividends, True


def parse_chart(payload: object) -> tuple[list[Bar], list[SplitEvent]]:
    """Parse Yahoo v8 `/v8/finance/chart/{symbol}` JSON into split-adjusted Bars and SplitEvents."""
    bars, splits, _, _ = parse_chart_with_events(payload)
    return bars, splits


def _request_url(attempt: int, path: str) -> str:
    """Use client base URL on attempt 0; alternate `query2`/`query1` on retries."""
    if attempt <= 0:
        return path
    elif attempt % 2 == 1:
        return f"{FALLBACK_BASE_URL}{path}"
    else:
        return f"{BASE_URL}{path}"


def _compute_retry_delay(
    response: httpx.Response,
    base_sec: float,
    jitter_fn: Callable[[float, float], float] = random.uniform,
) -> float:
    """Honor HTTP `Retry-After` (clamped to `[1.0, 60.0]`) with ±25% jitter."""
    delay: float | None = None
    raw_retry_after = response.headers.get("retry-after")
    if raw_retry_after is not None and raw_retry_after.strip():
        cleaned = raw_retry_after.strip()
        try:
            parsed_num = float(cleaned)
        except ValueError:
            try:
                retry_dt = parsedate_to_datetime(cleaned)
            except (TypeError, ValueError):
                retry_dt = None
            if retry_dt is not None:
                if retry_dt.tzinfo is None:
                    retry_dt = retry_dt.replace(tzinfo=UTC)
                else:
                    pass
                delta = (retry_dt - datetime.now(UTC)).total_seconds()
                delay = min(60.0, max(1.0, delta))
            else:
                delay = None
        else:
            delay = min(60.0, max(1.0, parsed_num)) if math.isfinite(parsed_num) else None
    else:
        pass
    base = delay if delay is not None else max(0.0, float(base_sec))
    factor = jitter_fn(0.75, 1.25)
    return max(0.0, base * factor)


def fetch_daily_with_events(
    http: httpx.Client,
    symbol: str,
    start: str,
    end: str,
    *,
    limiter: YahooRateLimiter | None = None,
    breaker: YahooCircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    backoff_seconds: tuple[float, ...] | None = None,
    jitter_fn: Callable[[float, float], float] = random.uniform,
) -> tuple[list[Bar], list[SplitEvent], list[DividendEvent], bool]:
    """Fetch split-adjusted daily bars, splits, and dividends from Yahoo v8 in one request."""
    if breaker is not None and breaker.is_open:
        raise YahooRateLimitError("Yahoo 429 熔断已开启，跳过本次剩余请求")
    else:
        pass

    ticker = provider_symbol(symbol)
    period1, period2 = _to_epoch_range(start, end)
    params = {
        "period1": str(period1),
        "period2": str(period2),
        "interval": "1d",
        "events": "div,split",
        "includePrePost": "false",
    }
    bucket = RATE_LIMITER if limiter is None else limiter
    schedule = BACKOFF_SECONDS if backoff_seconds is None else backoff_seconds
    path = f"/v8/finance/chart/{ticker}"

    attempt = 0
    while True:
        bucket.acquire()
        response = http.get(_request_url(attempt, path), params=params)
        if response.status_code in RATE_LIMIT_STATUSES:
            if attempt < len(schedule):
                sleeper(_compute_retry_delay(response, schedule[attempt], jitter_fn))
                attempt += 1
                continue
            else:
                tripped = breaker.record_rate_limit() if breaker is not None else False
                if tripped:
                    raise YahooRateLimitError(
                        f"Yahoo 连续限流（HTTP {response.status_code}），已触发熔断"
                    )
                else:
                    raise YahooRateLimitError(f"Yahoo 限流重试耗尽（HTTP {response.status_code}）")
        elif response.status_code == 404:
            if breaker is not None:
                breaker.record_success()
            else:
                pass
            return [], [], [], False
        else:
            response.raise_for_status()
            if breaker is not None:
                breaker.record_success()
            else:
                pass
            bars, splits, dividends, valid_result = parse_chart_with_events(response.json())
            filtered_bars = [b for b in bars if start <= b.date <= end]
            filtered_divs = [d for d in dividends if start <= d.ex_date <= end]
            return filtered_bars, splits, filtered_divs, valid_result


def fetch_daily_with_splits(
    http: httpx.Client,
    symbol: str,
    start: str,
    end: str,
    *,
    limiter: YahooRateLimiter | None = None,
    breaker: YahooCircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    backoff_seconds: tuple[float, ...] | None = None,
) -> tuple[list[Bar], list[SplitEvent]]:
    """Fetch split-adjusted daily bars and split events from Yahoo Finance v8 chart API."""
    bars, splits, _, _ = fetch_daily_with_events(
        http,
        symbol,
        start,
        end,
        limiter=limiter,
        breaker=breaker,
        sleeper=sleeper,
        backoff_seconds=backoff_seconds,
    )
    return bars, splits


def fetch_dividends(
    http: httpx.Client,
    symbol: str,
    start: str,
    end: str,
    *,
    limiter: YahooRateLimiter | None = None,
    breaker: YahooCircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    backoff_seconds: tuple[float, ...] | None = None,
) -> tuple[list[DividendEvent], list[Bar], bool]:
    """Fetch split-adjusted cash dividends (and corresponding bars) from Yahoo v8 chart API."""
    bars, _, dividends, valid_result = fetch_daily_with_events(
        http,
        symbol,
        start,
        end,
        limiter=limiter,
        breaker=breaker,
        sleeper=sleeper,
        backoff_seconds=backoff_seconds,
    )
    return dividends, bars, valid_result


def fetch_daily(
    http: httpx.Client,
    symbol: str,
    start: str,
    end: str,
    *,
    limiter: YahooRateLimiter | None = None,
    breaker: YahooCircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> list[Bar]:
    """Fetch split-adjusted daily bars from Yahoo Finance v8 chart API."""
    bars, _ = fetch_daily_with_splits(
        http, symbol, start, end, limiter=limiter, breaker=breaker, sleeper=sleeper
    )
    return bars


@dataclass(frozen=True)
class InstrumentMeta:
    symbol: str
    instrument_type: str | None
    name: str | None


def parse_instrument_meta(payload: object, symbol: str) -> InstrumentMeta | None:
    """Extract `meta.instrumentType` and display name from Yahoo v8 chart JSON."""
    if not isinstance(payload, dict):
        raise ValueError("Yahoo chart returned non-object JSON")
    else:
        pass
    chart = payload.get("chart")
    if not isinstance(chart, dict):
        raise ValueError("Yahoo chart response missing 'chart' envelope")
    else:
        pass
    if chart.get("error"):
        err = chart["error"]
        code = str(err.get("code") or "").strip().lower() if isinstance(err, dict) else ""
        if code in {"not found", "bad request"}:
            return None
        else:
            desc = err.get("description") if isinstance(err, dict) else str(err)
            raise ValueError(f"Yahoo chart error: {desc}")
    else:
        pass
    results = chart.get("result")
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        return None
    else:
        pass
    meta = results[0].get("meta")
    if not isinstance(meta, dict):
        return None
    else:
        pass
    raw_type = meta.get("instrumentType")
    inst_type = raw_type.strip().upper() if isinstance(raw_type, str) and raw_type.strip() else None
    raw_name = meta.get("shortName") or meta.get("longName")
    name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None
    return InstrumentMeta(symbol=symbol.strip().upper(), instrument_type=inst_type, name=name)


def is_equity_meta(meta: InstrumentMeta) -> bool:
    """True only when Yahoo reports `instrumentType == 'EQUITY'`."""
    return meta.instrument_type == "EQUITY"


def fetch_instrument_meta(
    http: httpx.Client,
    symbol: str,
    *,
    limiter: YahooRateLimiter | None = None,
    breaker: YahooCircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    backoff_seconds: tuple[float, ...] | None = None,
    jitter_fn: Callable[[float, float], float] = random.uniform,
) -> InstrumentMeta | None:
    """Fallback instrument-type lookup via Yahoo v8 chart metadata (returns `None` on 404)."""
    if breaker is not None and breaker.is_open:
        raise YahooRateLimitError("Yahoo 429 熔断已开启，跳过本次剩余请求")
    else:
        pass
    ticker = provider_symbol(symbol)
    bucket = RATE_LIMITER if limiter is None else limiter
    schedule = BACKOFF_SECONDS if backoff_seconds is None else backoff_seconds
    path = f"/v8/finance/chart/{ticker}"
    attempt = 0
    while True:
        bucket.acquire()
        response = http.get(
            _request_url(attempt, path),
            params={"range": "5d", "interval": "1d", "includePrePost": "false"},
        )
        if response.status_code in RATE_LIMIT_STATUSES:
            if attempt < len(schedule):
                sleeper(_compute_retry_delay(response, schedule[attempt], jitter_fn))
                attempt += 1
                continue
            else:
                tripped = breaker.record_rate_limit() if breaker is not None else False
                if tripped:
                    raise YahooRateLimitError(
                        f"Yahoo 连续限流（HTTP {response.status_code}），已触发熔断"
                    )
                else:
                    raise YahooRateLimitError(f"Yahoo 限流重试耗尽（HTTP {response.status_code}）")
        elif response.status_code == 404:
            if breaker is not None:
                breaker.record_success()
            else:
                pass
            return None
        else:
            response.raise_for_status()
            if breaker is not None:
                breaker.record_success()
            else:
                pass
            return parse_instrument_meta(response.json(), symbol)


@dataclass(frozen=True)
class YahooEstimateSnapshot:
    fiscal_year_end: str
    snapshot_date: str
    eps_avg: float | None
    revenue_avg: float | None
    num_analysts_eps: int | None


_TREND_OFFSETS: tuple[tuple[str, int], ...] = (
    ("current", 0),
    ("7daysAgo", 7),
    ("30daysAgo", 30),
    ("60daysAgo", 60),
    ("90daysAgo", 90),
)


def estimates_enabled() -> bool:
    """Opt-in switch for unofficial Yahoo `earningsTrend` consensus estimates (default OFF)."""
    raw = os.environ.get("TB_ENABLE_YAHOO_ESTIMATES", "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _raw_num(node: object) -> float | None:
    if isinstance(node, dict):
        return _finite_float(node.get("raw"))
    else:
        return _finite_float(node)


def parse_earnings_trend(payload: object, today: date) -> list[YahooEstimateSnapshot]:
    """Parse Yahoo v10 `quoteSummary?modules=earningsTrend` into revision snapshots.

    Targets open annual periods (`0y`, `+1y`), emitting `today` (with revenue & analyst count)
    plus `7/30/60/90` days-ago EPS revision points so `compute_eps_revisions` works immediately.
    """
    if not isinstance(payload, dict):
        raise ValueError("Yahoo quoteSummary returned non-object JSON")
    else:
        pass
    qs = payload.get("quoteSummary")
    if not isinstance(qs, dict):
        raise ValueError("Yahoo quoteSummary missing 'quoteSummary' envelope")
    else:
        pass
    if qs.get("error"):
        err = qs["error"]
        desc = err.get("description") if isinstance(err, dict) else str(err)
        raise ValueError(f"Yahoo quoteSummary error: {desc}")
    else:
        pass
    results = qs.get("result")
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        return []
    else:
        pass
    trend_wrap = results[0].get("earningsTrend")
    if not isinstance(trend_wrap, dict):
        return []
    else:
        pass
    trends = trend_wrap.get("trend")
    if not isinstance(trends, list):
        return []
    else:
        pass

    out: list[YahooEstimateSnapshot] = []
    for entry in trends:
        if not isinstance(entry, dict):
            continue
        else:
            pass
        period = str(entry.get("period") or "").strip().lower()
        if period not in {"0y", "+1y"}:
            continue
        else:
            pass
        end_raw = str(entry.get("endDate") or "").strip()[:10]
        if len(end_raw) != 10:
            continue
        else:
            pass
        earn_est = (
            entry.get("earningsEstimate") if isinstance(entry.get("earningsEstimate"), dict) else {}
        )
        rev_est = (
            entry.get("revenueEstimate") if isinstance(entry.get("revenueEstimate"), dict) else {}
        )
        eps_trend = entry.get("epsTrend") if isinstance(entry.get("epsTrend"), dict) else {}

        rev_avg = _raw_num(rev_est.get("avg"))
        analysts_f = _raw_num(earn_est.get("numberOfAnalysts"))
        analysts = int(analysts_f) if analysts_f is not None and analysts_f >= 0 else None
        fallback_cur_eps = _raw_num(earn_est.get("avg"))

        emitted_today = False
        for key, days_ago in _TREND_OFFSETS:
            eps_val = _raw_num(eps_trend.get(key))
            if days_ago == 0 and eps_val is None:
                eps_val = fallback_cur_eps
            else:
                pass
            if eps_val is None and not (days_ago == 0 and rev_avg is not None):
                continue
            else:
                pass
            snap_day = (today - timedelta(days=days_ago)).isoformat()
            if days_ago == 0:
                emitted_today = True
                out.append(
                    YahooEstimateSnapshot(
                        fiscal_year_end=end_raw,
                        snapshot_date=snap_day,
                        eps_avg=eps_val,
                        revenue_avg=rev_avg,
                        num_analysts_eps=analysts,
                    )
                )
            else:
                out.append(
                    YahooEstimateSnapshot(
                        fiscal_year_end=end_raw,
                        snapshot_date=snap_day,
                        eps_avg=eps_val,
                        revenue_avg=None,
                        num_analysts_eps=None,
                    )
                )
        if not emitted_today and (fallback_cur_eps is not None or rev_avg is not None):
            out.append(
                YahooEstimateSnapshot(
                    fiscal_year_end=end_raw,
                    snapshot_date=today.isoformat(),
                    eps_avg=fallback_cur_eps,
                    revenue_avg=rev_avg,
                    num_analysts_eps=analysts,
                )
            )
        else:
            pass
    return out


def _fetch_crumb(http: httpx.Client) -> str | None:
    try:
        http.get("https://fc.yahoo.com")
        resp = http.get("/v1/test/getcrumb")
        if resp.status_code == 200 and resp.text.strip():
            return resp.text.strip()
        else:
            return None
    except httpx.HTTPError:
        return None


def fetch_earnings_trend(
    http: httpx.Client,
    symbol: str,
    today: date,
    *,
    limiter: YahooRateLimiter | None = None,
    breaker: YahooCircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    backoff_seconds: tuple[float, ...] | None = None,
    jitter_fn: Callable[[float, float], float] = random.uniform,
    crumb: str | None = None,
    crumb_cache: dict[str, str | None] | None = None,
) -> list[YahooEstimateSnapshot]:
    """Fetch opt-in unofficial forward EPS/revenue & revision snapshots from Yahoo earningsTrend."""
    if breaker is not None and breaker.is_open:
        raise YahooRateLimitError("Yahoo 429 熔断已开启，跳过本次剩余请求")
    else:
        pass
    ticker = provider_symbol(symbol)
    bucket = RATE_LIMITER if limiter is None else limiter
    schedule = BACKOFF_SECONDS if backoff_seconds is None else backoff_seconds
    path = f"/v10/finance/quoteSummary/{ticker}"
    if crumb is not None:
        active_crumb: str | None = crumb
    elif crumb_cache is not None:
        active_crumb = crumb_cache.get("crumb")
    else:
        active_crumb = None
    crumb_tried = crumb is not None

    attempt = 0
    while True:
        params: dict[str, str] = {"modules": "earningsTrend"}
        if active_crumb:
            params["crumb"] = active_crumb
        else:
            pass
        bucket.acquire()
        response = http.get(_request_url(attempt, path), params=params)
        if response.status_code == 401 and not crumb_tried:
            crumb_tried = True
            active_crumb = _fetch_crumb(http)
            if crumb_cache is not None:
                crumb_cache["crumb"] = active_crumb
            else:
                pass
            if active_crumb:
                continue
            else:
                response.raise_for_status()
        elif response.status_code in RATE_LIMIT_STATUSES:
            if attempt < len(schedule):
                sleeper(_compute_retry_delay(response, schedule[attempt], jitter_fn))
                attempt += 1
                continue
            else:
                tripped = breaker.record_rate_limit() if breaker is not None else False
                if tripped:
                    raise YahooRateLimitError(
                        f"Yahoo 连续限流（HTTP {response.status_code}），已触发熔断"
                    )
                else:
                    raise YahooRateLimitError(f"Yahoo 限流重试耗尽（HTTP {response.status_code}）")
        elif response.status_code == 404:
            if breaker is not None:
                breaker.record_success()
            else:
                pass
            return []
        else:
            response.raise_for_status()
            if breaker is not None:
                breaker.record_success()
            else:
                pass
            return parse_earnings_trend(response.json(), today)
