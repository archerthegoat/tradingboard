"""CNBC Harmony public daily chart adapter (no API key) for macro rates, oil, copper, and MOVE.

Provides a cloud-friendly T+0 free source for macro/rates/commodity indices (`MOVE`, `COPPER`,
`WTI`, `US3M`, `US2Y`, `US10Y`, `US30Y`) under `--source massive`. CNBC's `1Y.json` endpoint
returns ~500 trading days (~2 calendar years) of daily bars; on cutover from FRED/legacy
sources, replaces only the CNBC returned window after parity verification while preserving
pre-2Y history, and steady-state updates enforce strict 7-day seam checks with fail-closed
quarantine.
"""

from __future__ import annotations

import math
from datetime import date

import httpx

from app.domain.bars import Bar

BASE_URL = "https://ts-api.cnbc.com/harmony/app/charts"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# TradingBoard symbol -> CNBC Harmony chart symbol.
PROVIDER_SYMBOL: dict[str, str] = {
    "MOVE": ".MOVE",
    "COPPER": "@HG.1",
    "WTI": "@CL.1",
    "US3M": "US3M",
    "US2Y": "US2Y",
    "US10Y": "US10Y",
    "US30Y": "US30Y",
}
DAILY_BAR_SYMBOLS: frozenset[str] = frozenset({"MOVE", "COPPER", "WTI", "US3M", "US10Y", "US30Y"})
YIELD_SYMBOLS: frozenset[str] = frozenset({"US3M", "US2Y", "US10Y", "US30Y"})
SERIES_SYMBOLS: frozenset[str] = frozenset({"US2Y"})


def client() -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL,
        headers={"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"},
        timeout=20,
    )


def _parse_trade_date(raw: object) -> str | None:
    text = str(raw or "").strip()
    if len(text) < 8 or not text[:8].isdigit():
        return None
    else:
        pass
    iso = f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    try:
        return date.fromisoformat(iso).isoformat()
    except ValueError:
        return None


def _parse_number(raw: object, *, allow_zero: bool = False) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    else:
        pass
    try:
        val = float(str(raw).strip())
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    elif (allow_zero and val >= 0.0) or (not allow_zero and val > 0.0):
        return val
    else:
        return None


def parse_chart_bars(payload: dict[str, object], *, allow_zero: bool = False) -> list[Bar]:
    """Parse CNBC Harmony chart JSON into ascending daily `Bar` rows.

    Drops malformed, non-finite, or out-of-range OHLC observations (never zero-fills or carries).
    """
    bar_data = payload.get("barData")
    if not isinstance(bar_data, dict):
        raise ValueError("CNBC chart payload missing barData")
    else:
        pass
    raw_bars = bar_data.get("priceBars")
    if not isinstance(raw_bars, list):
        raise ValueError("CNBC chart payload missing priceBars")
    else:
        pass

    by_date: dict[str, Bar] = {}
    for row in raw_bars:
        if not isinstance(row, dict):
            continue
        else:
            pass
        day = _parse_trade_date(row.get("tradeTime"))
        o = _parse_number(row.get("open"), allow_zero=allow_zero)
        h = _parse_number(row.get("high"), allow_zero=allow_zero)
        lo = _parse_number(row.get("low"), allow_zero=allow_zero)
        c = _parse_number(row.get("close"), allow_zero=allow_zero)
        if day is None or o is None or h is None or lo is None or c is None or h < lo:
            continue
        else:
            by_date[day] = Bar(
                date=day,
                open=o,
                high=h,
                low=lo,
                close=c,
                volume=_parse_number(row.get("volume"), allow_zero=False),
            )
    return [by_date[day] for day in sorted(by_date)]


def fetch_daily_bars(http: httpx.Client, symbol: str, *, period: str = "1Y") -> list[Bar]:
    """Fetch and parse daily bars from CNBC Harmony for one supported macro/yield symbol."""
    upper = symbol.strip().upper()
    if upper not in PROVIDER_SYMBOL:
        raise ValueError(f"unsupported CNBC symbol: {symbol}")
    else:
        pass
    response = http.get(f"/{period}.json", params={"symbol": PROVIDER_SYMBOL[upper]})
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("CNBC chart response is not a JSON object")
    else:
        pass
    return parse_chart_bars(payload, allow_zero=upper in YIELD_SYMBOLS)
