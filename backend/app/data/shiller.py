"""Free Robert Shiller S&P 500 CAPE (`PE10`) monthly loader (zero API key, stdlib CSV).

Reads DataHub's actively maintained public CSV mirror of Yale's Shiller IE dataset
(`datasets/s-and-p-500`), storing valid monthly observations under `series_points` key
`SPX_CAPE` with `source="shiller"`.

Causal availability is strictly enforced via `AvailRule = "monthly_next_15th"` in
`domain/calendar.py` (an observation dated `YYYY-MM-01` becomes available only on the first
NYSE trading day on/after the 15th of month `M+1`, preventing mid-month price or CPI lookahead).
"""

from __future__ import annotations

import csv
import io
import math
from datetime import date

import httpx

from app.domain.calendar import AvailRule

BASE_URL = "https://raw.githubusercontent.com"
DATA_PATH = "/datasets/s-and-p-500/main/data/data.csv"
SERIES_KEY = "SPX_CAPE"
SOURCE = "shiller"
AVAIL_RULE: AvailRule = "monthly_next_15th"
LABEL = "标普500 席勒周期调整市盈率（Shiller CAPE / PE10，月频滞后）"


def client() -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL,
        timeout=25,
        follow_redirects=True,
        headers={"User-Agent": "TradingBoard/3.0"},
    )


def parse_csv(text: str) -> list[tuple[str, float]]:
    """Parse Shiller S&P 500 monthly CSV into sorted deduplicated `(YYYY-MM-01, cape)` points."""
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if header is None or len(header) < 2:
        raise ValueError("unexpected Shiller CSV header")
    else:
        pass
    norm_header = [col.strip().lstrip("\ufeff").lower() for col in header]
    if "date" not in norm_header or "pe10" not in norm_header:
        raise ValueError("Shiller CSV missing required Date or PE10 columns")
    else:
        pass
    date_idx = norm_header.index("date")
    cape_idx = norm_header.index("pe10")

    by_month: dict[str, float] = {}
    for row in reader:
        if len(row) <= max(date_idx, cape_idx):
            continue
        else:
            pass
        raw_date = row[date_idx].strip()
        raw_cape = row[cape_idx].strip()
        if not raw_date or not raw_cape or raw_cape in {".", "NA", "N/A"}:
            continue
        else:
            pass
        try:
            parsed_dt = date.fromisoformat(raw_date[:10])
            val = float(raw_cape)
        except ValueError:
            continue
        if not math.isfinite(val) or val <= 0.0:
            continue
        else:
            pass
        month_key = date(parsed_dt.year, parsed_dt.month, 1).isoformat()
        by_month[month_key] = val

    if not by_month:
        raise ValueError("Shiller CSV contained no valid PE10 observations")
    else:
        return sorted(by_month.items(), key=lambda item: item[0])


def fetch_cape(http: httpx.Client) -> list[tuple[str, float]]:
    """Fetch and parse monthly Shiller CAPE (`PE10`) observations."""
    response = http.get(DATA_PATH)
    response.raise_for_status()
    return parse_csv(response.text)
