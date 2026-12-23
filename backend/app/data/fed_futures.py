"""Official Fed policy FRED series & CME 30-day Fed Funds futures (ZQ) strip adapter."""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import httpx

from app.data import fred, yahoo

logger = logging.getLogger(__name__)

# Kept outside `fred.SPECS` so existing 17-series plumbing registry contracts stay unchanged.
FED_POLICY_FRED_SERIES: dict[str, str] = {
    "FED_TARGET_UPPER": "DFEDTARU",
    "FED_TARGET_LOWER": "DFEDTARL",
    "FED_EFFR": "EFFR",
    "UST_6M": "DGS6MO",
    "UST_1Y": "DGS1",
}

CME_MONTH_CODES = "FGHJKMNQUVXZ"
MIN_ZQ_PRICE = 75.0
MAX_ZQ_PRICE = 105.0
ZQ_RATE_PER_SEC = 1.0
ZQ_BACKOFF_SECONDS: tuple[float, ...] = (2.0, 6.0)
ZQ_MAX_CONSECUTIVE_429 = 3


@dataclass(frozen=True)
class ZqContractQuote:
    contract_month: str
    series_key: str
    ticker: str
    obs_date: str
    price: float
    implied_rate: float


def build_zq_contract_specs(as_of: date, months: int = 12) -> list[tuple[str, str, str]]:
    """Return `(series_key, ticker, contract_month)` specs starting at `as_of`'s month."""
    if months <= 0:
        return []
    else:
        pass
    specs: list[tuple[str, str, str]] = []
    base_index = as_of.year * 12 + (as_of.month - 1)
    for offset in range(months):
        year, month_idx = divmod(base_index + offset, 12)
        month = month_idx + 1
        contract_month = f"{year:04d}-{month:02d}"
        series_key = f"FF_FUT_{year:04d}{month:02d}"
        code = CME_MONTH_CODES[month_idx]
        ticker = f"ZQ{code}{year % 100:02d}.CBT"
        specs.append((series_key, ticker, contract_month))
    return specs


def fetch_zq_strip(
    yahoo_http: httpx.Client,
    as_of: date,
    *,
    months: int = 12,
    limiter: yahoo.YahooRateLimiter | None = None,
    breaker: yahoo.YahooCircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    backoff_seconds: tuple[float, ...] | None = None,
) -> list[ZqContractQuote]:
    """Fetch latest valid daily close for the forward CME ZQ Fed Funds futures strip.

    Supports rate limiting, alternating `query2`/`query1` retries on HTTP 429/999, and
    circuit-breaking without fabricating missing or rate-limited quotes.
    """
    schedule = ZQ_BACKOFF_SECONDS if backoff_seconds is None else backoff_seconds
    quotes: list[ZqContractQuote] = []
    for series_key, ticker, contract_month in build_zq_contract_specs(as_of, months):
        if breaker is not None and breaker.is_open:
            logger.debug("Yahoo ZQ circuit breaker open; stopping strip at %s", ticker)
            break
        else:
            pass
        path = f"/v8/finance/chart/{ticker}"
        payload: object | None = None
        attempt = 0
        while True:
            if limiter is not None:
                limiter.acquire()
            else:
                pass
            try:
                response = yahoo_http.get(
                    yahoo._request_url(attempt, path),
                    params={"range": "1mo", "interval": "1d"},
                )
            except httpx.HTTPError as exc:
                logger.debug("Skipping ZQ contract %s (%s): %s", ticker, contract_month, exc)
                break
            if response.status_code in yahoo.RATE_LIMIT_STATUSES:
                if attempt < len(schedule):
                    sleeper(yahoo._compute_retry_delay(response, schedule[attempt]))
                    attempt += 1
                    continue
                else:
                    if breaker is not None:
                        breaker.record_rate_limit()
                    else:
                        pass
                    logger.debug(
                        "Skipping ZQ contract %s (%s): HTTP %s after %d retries",
                        ticker,
                        contract_month,
                        response.status_code,
                        len(schedule),
                    )
                    break
            elif response.status_code == 404:
                if breaker is not None:
                    breaker.record_success()
                else:
                    pass
                logger.debug("Skipping ZQ contract %s (%s): HTTP 404", ticker, contract_month)
                break
            else:
                try:
                    response.raise_for_status()
                    payload = response.json()
                except (httpx.HTTPError, ValueError) as exc:
                    logger.debug("Skipping ZQ contract %s (%s): %s", ticker, contract_month, exc)
                    payload = None
                else:
                    if breaker is not None:
                        breaker.record_success()
                    else:
                        pass
                break
        if payload is None:
            if breaker is not None and breaker.is_open:
                logger.debug("Yahoo ZQ circuit breaker tripped at %s", ticker)
                break
            else:
                continue
        else:
            pass
        try:
            bars, _, _, valid_result = yahoo.parse_chart_with_events(payload)
        except ValueError as exc:
            logger.debug("Skipping ZQ contract %s (%s): %s", ticker, contract_month, exc)
            continue
        if not valid_result or not bars:
            continue
        else:
            pass
        latest = bars[-1]
        if not (math.isfinite(latest.close) and MIN_ZQ_PRICE <= latest.close <= MAX_ZQ_PRICE):
            continue
        else:
            pass
        implied = round(100.0 - latest.close, 4)
        if implied == 0.0:
            implied = 0.0
        else:
            pass
        quotes.append(
            ZqContractQuote(
                contract_month=contract_month,
                series_key=series_key,
                ticker=ticker,
                obs_date=latest.date,
                price=latest.close,
                implied_rate=implied,
            )
        )
    return quotes


def fetch_fed_policy_fred(
    fred_http: httpx.Client,
    start: str,
) -> dict[str, list[tuple[str, float]]]:
    """Fetch official Fed policy rate and front-end Treasury series via FRED."""
    out: dict[str, list[tuple[str, float]]] = {}
    for key, fred_id in FED_POLICY_FRED_SERIES.items():
        out[key] = fred.fetch_series(fred_http, fred_id, start)
    return out
