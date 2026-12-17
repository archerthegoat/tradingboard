"""FRED public CSV (`fredgraph.csv`, no API key) registry, metadata, and parser.

Missing observations (`""` or `"."`) are omitted — never zero-filled or forward-filled.
All writes to `series_points` MUST use `store.upsert_series` (append/update-only, never delete)
so historical observations such as >3-year `HY_OAS` rows are permanently preserved.
"""

from __future__ import annotations

import csv
import io
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import httpx

from app.domain.bars import Bar
from app.domain.calendar import AvailRule

BASE_URL = "https://fred.stlouisfed.org"

FredUnit = Literal["%", "index", "z_score", "bn_usd", "mn_usd"]
FredCadence = Literal["daily", "weekly"]
RevisionPolicy = Literal["none", "full_history"]


@dataclass(frozen=True)
class SeriesSpec:
    """Declarative metadata for one official FRED series."""

    key: str
    fred_id: str
    label: str
    unit: FredUnit
    cadence: FredCadence
    avail_rule: AvailRule
    history_start: str
    inception_date: str | None = None
    discontinued_after: str | None = None
    complete_min_date: str | None = None
    events_eligible: bool = False
    revision_policy: RevisionPolicy = "none"
    overlap_days: int = 7

    @property
    def effective_inception_date(self) -> str:
        """Earliest expected stored observation date (with holiday buffer) before head-backfill."""
        if self.inception_date is not None:
            return self.inception_date
        else:
            return self.history_start


# Canonical FRED series registry (order preserves VIX3M first for legacy tests).
SPECS: dict[str, SeriesSpec] = {
    "VIX3M": SeriesSpec(
        key="VIX3M",
        fred_id="VXVCLS",
        label="CBOE 3个月波动率（FRED VXVCLS）",
        unit="index",
        cadence="daily",
        avail_rule="t1",
        history_start="2010-01-01",
        inception_date="2010-01-15",
        events_eligible=True,
    ),
    "HY_OAS": SeriesSpec(
        key="HY_OAS",
        fred_id="BAMLH0A0HYM2",
        label="美国高收益债期权调整利差（HY OAS）",
        unit="%",
        cadence="daily",
        avail_rule="t1",
        history_start="2010-01-01",
        inception_date="2010-01-15",
        events_eligible=True,
    ),
    "US2Y": SeriesSpec(
        key="US2Y",
        fred_id="DGS2",
        label="2年期美债收益率（DGS2）",
        unit="%",
        cadence="daily",
        avail_rule="t1",
        history_start="1986-01-01",
        inception_date="1986-01-15",
        events_eligible=True,
    ),
    "REAL10Y": SeriesSpec(
        key="REAL10Y",
        fred_id="DFII10",
        label="10年期通胀保值实际收益率（DFII10）",
        unit="%",
        cadence="daily",
        avail_rule="t1",
        history_start="2003-01-02",
        inception_date="2003-01-15",
        events_eligible=True,
    ),
    "NFCI": SeriesSpec(
        key="NFCI",
        fred_id="NFCI",
        label="芝加哥联储全国金融条件指数（NFCI）",
        unit="z_score",
        cadence="weekly",
        avail_rule="nfci_fri_to_wed",
        history_start="2010-01-01",
        inception_date="2010-01-15",
        events_eligible=False,
        revision_policy="full_history",
        overlap_days=35,
    ),
    "SOFR": SeriesSpec(
        key="SOFR",
        fred_id="SOFR",
        label="担保隔夜融资利率（SOFR）",
        unit="%",
        cadence="daily",
        avail_rule="t1",
        history_start="2010-01-01",
        inception_date="2018-04-15",
        events_eligible=False,
    ),
    "IORB": SeriesSpec(
        key="IORB",
        fred_id="IORB",
        label="准备金余额利率（IORB，2021-07-29+）",
        unit="%",
        cadence="daily",
        avail_rule="t0",
        history_start="2021-07-29",
        inception_date="2021-08-05",
        events_eligible=False,
    ),
    "IOER": SeriesSpec(
        key="IOER",
        fred_id="IOER",
        label="超额准备金利率（IOER，2008-10-09..2021-07-28 已停更）",
        unit="%",
        cadence="daily",
        avail_rule="t0",
        history_start="2008-10-09",
        inception_date="2008-10-16",
        discontinued_after="2021-07-28",
        complete_min_date="2008-10-16",
        events_eligible=False,
    ),
    "RPONTSYD": SeriesSpec(
        key="RPONTSYD",
        fred_id="RPONTSYD",
        label="美联储隔夜回购 / 常备回购便利动用（RPONTSYD，Billions USD）",
        unit="bn_usd",
        cadence="daily",
        avail_rule="t1",
        history_start="2000-01-01",
        inception_date="2000-07-31",
        events_eligible=False,
    ),
    "RRPONTSYD": SeriesSpec(
        key="RRPONTSYD",
        fred_id="RRPONTSYD",
        label="美联储隔夜逆回购缓冲（RRPONTSYD，Billions USD）",
        unit="bn_usd",
        cadence="daily",
        avail_rule="t1",
        history_start="2003-01-01",
        inception_date="2003-02-28",
        events_eligible=False,
    ),
    "WRESBAL": SeriesSpec(
        key="WRESBAL",
        fred_id="WRESBAL",
        label="存款机构准备金余额（H.4.1 周均，Millions USD）",
        unit="mn_usd",
        cadence="weekly",
        avail_rule="h41_wed_to_fri",
        history_start="2002-01-01",
        inception_date="2002-01-31",
        events_eligible=False,
        overlap_days=35,
    ),
    "WALCL": SeriesSpec(
        key="WALCL",
        fred_id="WALCL",
        label="美联储总资产（H.4.1 周三水平，Millions USD）",
        unit="mn_usd",
        cadence="weekly",
        avail_rule="h41_wed_to_fri",
        history_start="2002-01-01",
        inception_date="2002-12-31",
        events_eligible=False,
        overlap_days=35,
    ),
    "WDTGAL": SeriesSpec(
        key="WDTGAL",
        fred_id="WDTGAL",
        label="财政部一般账户 TGA（H.4.1 周三水平，Millions USD）",
        unit="mn_usd",
        cadence="weekly",
        avail_rule="h41_wed_to_fri",
        history_start="2002-01-01",
        inception_date="2002-12-31",
        events_eligible=False,
        overlap_days=35,
    ),
    "BAA10Y": SeriesSpec(
        key="BAA10Y",
        fred_id="BAA10Y",
        label="穆迪 Baa 投资级企业债相对 10 年美债利差（BAA10Y，1986+）",
        unit="%",
        cadence="daily",
        avail_rule="t1",
        history_start="1986-01-01",
        inception_date="1986-01-15",
        events_eligible=True,
    ),
    "AAA10Y": SeriesSpec(
        key="AAA10Y",
        fred_id="AAA10Y",
        label="穆迪 Aaa 投资级企业债相对 10 年美债利差（AAA10Y，1986+）",
        unit="%",
        cadence="daily",
        avail_rule="t1",
        history_start="1986-01-01",
        inception_date="1986-01-15",
        events_eligible=True,
    ),
    "ANFCI": SeriesSpec(
        key="ANFCI",
        fred_id="ANFCI",
        label="芝加哥联储调整后金融条件指数（ANFCI，周度重估）",
        unit="z_score",
        cadence="weekly",
        avail_rule="nfci_fri_to_wed",
        history_start="1971-01-01",
        inception_date="1971-01-31",
        events_eligible=False,
        revision_policy="full_history",
        overlap_days=35,
    ),
    "NFCILEVERAGE": SeriesSpec(
        key="NFCILEVERAGE",
        fred_id="NFCILEVERAGE",
        label="芝加哥联储杠杆子指数（NFCILEVERAGE，正=紧绷去杠杆 / 负=宽松扩张）",
        unit="z_score",
        cadence="weekly",
        avail_rule="nfci_fri_to_wed",
        history_start="1971-01-01",
        inception_date="1971-01-31",
        events_eligible=False,
        revision_policy="full_history",
        overlap_days=35,
    ),
}

SERIES: dict[str, str] = {key: spec.fred_id for key, spec in SPECS.items()}
WEEKLY_KEYS: frozenset[str] = frozenset(
    key for key, spec in SPECS.items() if spec.cadence == "weekly"
)
DISCONTINUED_KEYS: frozenset[str] = frozenset(
    key for key, spec in SPECS.items() if spec.discontinued_after is not None
)
EVENTS_ELIGIBLE_KEYS: frozenset[str] = frozenset(
    key for key, spec in SPECS.items() if spec.events_eligible
)
EVENTS_INELIGIBLE_KEYS: frozenset[str] = frozenset(
    key for key, spec in SPECS.items() if not spec.events_eligible
)

# Official FRED daily series that can populate `daily_bars` directly in zero-Yahoo cloud mode.
# US3M/US10Y/US30Y use Fed H.15 Constant Maturity Treasury yields (consistent with DGS2);
# WTI uses EIA Cushing spot oil (published weekly with ~4-5 session lag).
MACRO_BAR_SERIES: dict[str, str] = {
    "US3M": "DGS3MO",
    "US10Y": "DGS10",
    "US30Y": "DGS30",
    "WTI": "DCOILWTICO",
}
MACRO_BAR_WEEKLY_SYMBOLS: frozenset[str] = frozenset({"WTI"})
MACRO_BAR_POSITIVE_ONLY: frozenset[str] = frozenset({"WTI"})


def is_discontinued_complete(spec: SeriesSpec, stored: Sequence[tuple[str, float]]) -> bool:
    """True when a discontinued historical series (e.g. IOER) is completely stored."""
    if spec.discontinued_after is None or not stored:
        return False
    else:
        pass
    min_ok = spec.complete_min_date is None or stored[0][0] <= spec.complete_min_date
    max_ok = stored[-1][0] >= spec.discontinued_after
    return min_ok and max_ok


def client() -> httpx.Client:
    return httpx.Client(base_url=BASE_URL, timeout=20)


def parse_csv(text: str) -> list[tuple[str, float]]:
    """Parse FRED `fredgraph.csv` text; omit empty/`.`/non-finite observations, reject non-CSV."""
    rows = csv.reader(io.StringIO(text))
    header = next(rows, None)
    if (
        header is None
        or len(header) < 2
        or header[0].strip().lstrip("\ufeff").lower() not in {"observation_date", "date"}
    ):
        raise ValueError("unexpected FRED CSV header")
    else:
        pass
    out: list[tuple[str, float]] = []
    for row in rows:
        if len(row) != 2:
            continue
        else:
            pass
        raw_day = row[0].strip()
        raw_val = row[1].strip()
        if not raw_day or not raw_val or raw_val == ".":
            continue
        else:
            pass
        try:
            val = float(raw_val)
        except ValueError:
            continue
        if math.isfinite(val):
            out.append((raw_day, val))
        else:
            pass
    return out


def fetch_series(
    http: httpx.Client,
    series_id: str,
    start: str,
    *,
    end: str | None = None,
) -> list[tuple[str, float]]:
    params: dict[str, str] = {"id": series_id, "cosd": start}
    if end is not None:
        params["coed"] = end
    else:
        pass
    response = http.get("/graph/fredgraph.csv", params=params)
    response.raise_for_status()
    return parse_csv(response.text)


def fetch_daily_bars(http: httpx.Client, symbol: str, start: str) -> list[Bar]:
    """Fetch official FRED daily observations for a macro bar symbol as flat OHLC Bars."""
    upper = symbol.strip().upper()
    series_id = MACRO_BAR_SERIES.get(upper)
    if series_id is None:
        raise KeyError(f"unsupported FRED macro bar symbol: {symbol}")
    else:
        pass
    points = fetch_series(http, series_id, start)
    require_positive = upper in MACRO_BAR_POSITIVE_ONLY
    bars: list[Bar] = []
    for day, val in points:
        if not math.isfinite(val) or (require_positive and val <= 0.0):
            continue
        else:
            bars.append(Bar(date=day, open=val, high=val, low=val, close=val, volume=None))
    return bars
