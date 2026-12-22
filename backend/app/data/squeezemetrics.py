"""SqueezeMetrics official free daily SPX GEX and DIX CSV loader (no API key).

Reads the public CSV published at `https://squeezemetrics.com/monitor/static/DIX.csv`
(`date,price,dix,gex`) into ascending `(YYYY-MM-DD, float)` series for `series_points`.

Note: `gex` is dealer net gamma in USD per +1% SPX move under static EOD open-interest
direction assumptions, and CAN be negative or zero. Never drop `<= 0` for `gex`.
"""

from __future__ import annotations

import csv
import io
import math
from datetime import date

import httpx

URL = "https://squeezemetrics.com/monitor/static/DIX.csv"
SOURCE = "squeezemetrics"
GEX_KEY = "SM_SPX_GEX"
DIX_KEY = "SM_SPX_DIX"

# Internal series_points key -> (CSV column name, display label).
SERIES: dict[str, tuple[str, str]] = {
    GEX_KEY: ("gex", "SPX 做市商净 Gamma（美元/1%变动）"),
    DIX_KEY: ("dix", "SPX 暗池买压指数（DIX）"),
}


def client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": "TradingBoard/2.0"},
        follow_redirects=True,
        timeout=20,
    )


def _parse_iso_date(raw: str) -> str | None:
    text = raw.strip()
    if len(text) != 10:
        return None
    else:
        pass
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _parse_finite(raw: str) -> float | None:
    text = raw.strip()
    if not text:
        return None
    else:
        pass
    try:
        val = float(text)
    except ValueError:
        return None
    if math.isfinite(val):
        return val
    else:
        return None


def parse_dix_csv(text: str) -> dict[str, list[tuple[str, float]]]:
    """Parse SqueezeMetrics `DIX.csv` (`date,price,dix,gex`) into ascending series points.

    - `gex` accepts negative, zero, and positive finite numbers (never drop `<= 0`).
    - `dix` requires finite values strictly in `(0.0, 1.0]`.
    - Empty, malformed, or non-finite cells are dropped (never zero-filled or forward-filled).
    """
    stripped = text.lstrip("\ufeff").strip()
    if not stripped:
        return {key: [] for key in SERIES}
    else:
        pass
    reader = csv.DictReader(io.StringIO(stripped))
    if not reader.fieldnames:
        raise ValueError("SqueezeMetrics CSV returned no header row")
    else:
        pass
    header_map = {name.strip().lower(): name for name in reader.fieldnames if name}
    date_header = header_map.get("date")
    dix_header = header_map.get("dix")
    gex_header = header_map.get("gex")
    if date_header is None or dix_header is None or gex_header is None:
        raise ValueError("SqueezeMetrics CSV missing required columns date / dix / gex")
    else:
        pass

    gex_by_date: dict[str, float] = {}
    dix_by_date: dict[str, float] = {}
    for row in reader:
        day = _parse_iso_date(str(row.get(date_header) or ""))
        if day is None:
            continue
        else:
            pass
        gex_val = _parse_finite(str(row.get(gex_header) or ""))
        if gex_val is not None:
            gex_by_date[day] = gex_val
        else:
            pass
        dix_val = _parse_finite(str(row.get(dix_header) or ""))
        if dix_val is not None and 0.0 < dix_val <= 1.0:
            dix_by_date[day] = dix_val
        else:
            pass
    return {
        GEX_KEY: sorted(gex_by_date.items()),
        DIX_KEY: sorted(dix_by_date.items()),
    }


def fetch_all(http: httpx.Client) -> dict[str, list[tuple[str, float]]]:
    """Fetch `DIX.csv` once and return both `SM_SPX_GEX` and `SM_SPX_DIX` series."""
    response = http.get(URL)
    response.raise_for_status()
    return parse_dix_csv(response.text)
