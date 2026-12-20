"""CBOE official free daily index CSVs (no API key):
VIX9D, VIX, VIX3M, VIX6M, VXN, SKEW, VIX1D, VVIX, RUT.
"""

import csv
import io
import math
from datetime import datetime

import httpx

from app.domain.bars import Bar

BASE_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices"

# Internal series_points key -> (CSV filename, column name, display label).
SERIES: dict[str, tuple[str, str, str]] = {
    "CBOE_VIX9D": ("VIX9D_History.csv", "CLOSE", "VIX9D（9日隐含波动）"),
    "CBOE_VIX": ("VIX_History.csv", "CLOSE", "VIX（30日隐含波动）"),
    "CBOE_VIX3M": ("VIX3M_History.csv", "CLOSE", "VIX3M（3个月隐含波动）"),
    "CBOE_VIX6M": ("VIX6M_History.csv", "CLOSE", "VIX6M（6个月隐含波动）"),
    "CBOE_VXN": ("VXN_History.csv", "CLOSE", "VXN（纳斯达克100波动）"),
    "CBOE_SKEW": ("SKEW_History.csv", "SKEW", "SKEW（尾部偏度指数）"),
    "CBOE_VIX1D": ("VIX1D_History.csv", "CLOSE", "VIX1D（1日事件隐含波动）"),
    "CBOE_VVIX": ("VVIX_History.csv", "VVIX", "VVIX（波动率的波动率）"),
}

# TradingBoard `daily_bars` symbol -> (CSV filename, column name, display label).
BAR_SERIES: dict[str, tuple[str, str, str]] = {
    "RUT": ("RUT_History.csv", "RUT", "罗素2000指数"),
}


def client() -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL,
        headers={"User-Agent": "TradingBoard/2.0"},
        follow_redirects=True,
        timeout=20,
    )


def _parse_date(raw: str) -> str | None:
    text = raw.strip()
    if not text:
        return None
    else:
        pass
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _parse_positive(raw: str) -> float | None:
    text = raw.strip()
    if not text:
        return None
    else:
        pass
    try:
        val = float(text)
    except ValueError:
        return None
    if math.isfinite(val) and val > 0:
        return val
    else:
        return None


def parse_csv(text: str, value_col: str) -> list[tuple[str, float]]:
    """Parse one CBOE daily history CSV into ascending `(YYYY-MM-DD, float)` observations.

    Empty, non-finite, or non-positive observations are dropped (never zero-filled or carried).
    """
    stripped = text.lstrip("\ufeff").strip()
    if not stripped:
        return []
    else:
        pass
    reader = csv.DictReader(io.StringIO(stripped))
    if not reader.fieldnames:
        raise ValueError("CBOE CSV returned no header row")
    else:
        pass
    header_map = {name.strip().upper(): name for name in reader.fieldnames if name}
    date_header = header_map.get("DATE")
    value_header = header_map.get(value_col.upper())
    if date_header is None or value_header is None:
        raise ValueError(f"CBOE CSV missing required columns DATE / {value_col}")
    else:
        pass

    by_date: dict[str, float] = {}
    for row in reader:
        day = _parse_date(str(row.get(date_header) or ""))
        val = _parse_positive(str(row.get(value_header) or ""))
        if day is not None and val is not None:
            by_date[day] = val
        else:
            pass
    return sorted(by_date.items())


def fetch_series(http: httpx.Client, key: str) -> list[tuple[str, float]]:
    """Fetch and parse one CBOE daily CSV by internal key (e.g. `CBOE_VIX9D`)."""
    if key not in SERIES:
        raise ValueError(f"unknown CBOE series key: {key}")
    else:
        pass
    filename, value_col, _ = SERIES[key]
    response = http.get(f"/{filename}")
    response.raise_for_status()
    return parse_csv(response.text, value_col)


def fetch_daily_bars(http: httpx.Client, symbol: str) -> list[Bar]:
    """Fetch and parse one CBOE daily index CSV into close-only `Bar` rows (e.g. `RUT`)."""
    upper = symbol.strip().upper()
    if upper not in BAR_SERIES:
        raise ValueError(f"unknown CBOE bar symbol: {symbol}")
    else:
        pass
    filename, value_col, _ = BAR_SERIES[upper]
    response = http.get(f"/{filename}")
    response.raise_for_status()
    points = parse_csv(response.text, value_col)
    return [
        Bar(date=day, open=val, high=val, low=val, close=val, volume=None) for day, val in points
    ]
