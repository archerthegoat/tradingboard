"""CFTC official free Legacy Futures Only COT Open Data API (no API key required)."""

import math
from dataclasses import dataclass
from datetime import date

import httpx

BASE_URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
ROW_LIMIT = 2000

# Internal COT symbol -> (CFTC contract market code, Chinese display label).
CONTRACTS: dict[str, tuple[str, str]] = {
    "ES": ("13874A", "标普 500 期货"),
    "NQ": ("209742", "纳斯达克 100 期货"),
    "GC": ("088691", "黄金期货"),
    "ZN": ("043602", "10年美债期货"),
    "DX": ("098662", "美元指数期货"),
}


@dataclass(frozen=True)
class CotReport:
    date: str
    long: float
    short: float


def client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": "TradingBoard/2.0"},
        follow_redirects=True,
        timeout=20,
    )


def _parse_iso_date(raw: str) -> str | None:
    text = raw.strip()[:10]
    if len(text) != 10:
        return None
    else:
        pass
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _parse_non_negative(raw: object) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    else:
        pass
    text = str(raw).strip()
    if not text:
        return None
    else:
        pass
    try:
        val = float(text)
    except ValueError:
        return None
    if math.isfinite(val) and val >= 0:
        return val
    else:
        return None


def parse_rows(rows: object) -> list[CotReport]:
    """Parse CFTC Socrata rows into ascending deduplicated `(date, long, short)` reports.

    Invalid, non-finite, or negative observations are dropped (never zero-filled or carried).
    """
    if not isinstance(rows, list):
        raise ValueError("CFTC returned an unexpected response")
    else:
        pass
    by_date: dict[str, CotReport] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        else:
            pass
        day = _parse_iso_date(str(row.get("report_date_as_yyyy_mm_dd") or ""))
        long_qty = _parse_non_negative(row.get("noncomm_positions_long_all"))
        short_qty = _parse_non_negative(row.get("noncomm_positions_short_all"))
        if day is not None and long_qty is not None and short_qty is not None:
            by_date[day] = CotReport(day, long_qty, short_qty)
        else:
            pass
    return [by_date[d] for d in sorted(by_date)]


def fetch_cot(http: httpx.Client, symbol: str, start: str, end: str) -> list[CotReport]:
    """Fetch weekly non-commercial futures positions for one supported contract from CFTC."""
    if symbol not in CONTRACTS:
        raise ValueError(f"unknown CFTC COT symbol: {symbol}")
    else:
        pass
    start_iso = date.fromisoformat(start).isoformat()
    end_iso = date.fromisoformat(end).isoformat()
    code, _ = CONTRACTS[symbol]
    params = {
        "$select": (
            "report_date_as_yyyy_mm_dd,noncomm_positions_long_all,noncomm_positions_short_all"
        ),
        "$where": (
            f"cftc_contract_market_code='{code}' "
            f"AND report_date_as_yyyy_mm_dd >= '{start_iso}T00:00:00.000' "
            f"AND report_date_as_yyyy_mm_dd <= '{end_iso}T23:59:59.999'"
        ),
        "$order": "report_date_as_yyyy_mm_dd ASC",
        "$limit": str(ROW_LIMIT),
    }
    response = http.get(BASE_URL, params=params)
    response.raise_for_status()
    return parse_rows(response.json())


# CFTC Traders in Financial Futures (TFF) Futures Only API (no API key required).
TFF_BASE_URL = "https://publicreporting.cftc.gov/resource/gpe5-46if.json"

TFF_CONTRACTS: dict[str, tuple[str, str]] = {
    "ES": ("13874A", "标普 500 期货"),
    "NQ": ("209742", "纳斯达克 100 期货"),
    "ZN": ("043602", "10年美债期货"),
}

TFF_SERIES_FIELDS: tuple[str, ...] = (
    "am_long",
    "am_short",
    "am_pct_oi_long",
    "am_pct_oi_short",
    "lev_long",
    "lev_short",
    "lev_pct_oi_long",
    "lev_pct_oi_short",
)


@dataclass(frozen=True)
class TffReport:
    date: str
    am_long: float
    am_short: float
    am_pct_oi_long: float | None
    am_pct_oi_short: float | None
    lev_long: float
    lev_short: float
    lev_pct_oi_long: float | None
    lev_pct_oi_short: float | None


def tff_series_key(symbol: str, field: str) -> str:
    """Return canonical series key `CFTC_TFF_<SYMBOL>_<FIELD>` for one TFF field."""
    sym = symbol.strip().upper()
    fld = field.strip().lower()
    if sym not in TFF_CONTRACTS:
        raise ValueError(f"unknown CFTC TFF symbol: {symbol}")
    else:
        pass
    if fld not in TFF_SERIES_FIELDS:
        raise ValueError(f"unknown CFTC TFF field: {field}")
    else:
        pass
    return f"CFTC_TFF_{sym}_{fld.upper()}"


def _parse_optional_non_negative(raw: object) -> tuple[bool, float | None]:
    if raw is None:
        return True, None
    elif isinstance(raw, bool):
        return False, None
    else:
        pass
    text = str(raw).strip()
    if not text:
        return True, None
    else:
        pass
    parsed = _parse_non_negative(text)
    if parsed is None:
        return False, None
    else:
        return True, parsed


def parse_tff_rows(rows: object) -> list[TffReport]:
    """Parse CFTC TFF Socrata rows into ascending deduplicated `TffReport` records.

    Invalid, non-finite, or negative observations are dropped (never zero-filled or carried).
    Missing `% of OI` fields stay `None` so contract counts remain honestly reportable.
    """
    if not isinstance(rows, list):
        raise ValueError("CFTC TFF returned an unexpected response")
    else:
        pass
    by_date: dict[str, TffReport] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        else:
            pass
        day = _parse_iso_date(str(row.get("report_date_as_yyyy_mm_dd") or ""))
        am_long = _parse_non_negative(row.get("asset_mgr_positions_long"))
        am_short = _parse_non_negative(row.get("asset_mgr_positions_short"))
        lev_long = _parse_non_negative(row.get("lev_money_positions_long"))
        lev_short = _parse_non_negative(row.get("lev_money_positions_short"))
        am_pct_long_ok, am_pct_long = _parse_optional_non_negative(
            row.get("pct_of_oi_asset_mgr_long")
        )
        am_pct_short_ok, am_pct_short = _parse_optional_non_negative(
            row.get("pct_of_oi_asset_mgr_short")
        )
        lev_pct_long_ok, lev_pct_long = _parse_optional_non_negative(
            row.get("pct_of_oi_lev_money_long")
        )
        lev_pct_short_ok, lev_pct_short = _parse_optional_non_negative(
            row.get("pct_of_oi_lev_money_short")
        )
        if (
            day is not None
            and am_long is not None
            and am_short is not None
            and lev_long is not None
            and lev_short is not None
            and am_pct_long_ok
            and am_pct_short_ok
            and lev_pct_long_ok
            and lev_pct_short_ok
        ):
            by_date[day] = TffReport(
                date=day,
                am_long=am_long,
                am_short=am_short,
                am_pct_oi_long=am_pct_long,
                am_pct_oi_short=am_pct_short,
                lev_long=lev_long,
                lev_short=lev_short,
                lev_pct_oi_long=lev_pct_long,
                lev_pct_oi_short=lev_pct_short,
            )
        else:
            pass
    return [by_date[d] for d in sorted(by_date)]


def fetch_tff(http: httpx.Client, symbol: str, start: str, end: str) -> list[TffReport]:
    """Fetch weekly Asset Manager & Leveraged Money TFF positions for one supported contract."""
    if symbol not in TFF_CONTRACTS:
        raise ValueError(f"unknown CFTC TFF symbol: {symbol}")
    else:
        pass
    start_iso = date.fromisoformat(start).isoformat()
    end_iso = date.fromisoformat(end).isoformat()
    code, _ = TFF_CONTRACTS[symbol]
    params = {
        "$select": (
            "report_date_as_yyyy_mm_dd,"
            "asset_mgr_positions_long,asset_mgr_positions_short,"
            "pct_of_oi_asset_mgr_long,pct_of_oi_asset_mgr_short,"
            "lev_money_positions_long,lev_money_positions_short,"
            "pct_of_oi_lev_money_long,pct_of_oi_lev_money_short"
        ),
        "$where": (
            f"cftc_contract_market_code='{code}' "
            f"AND report_date_as_yyyy_mm_dd >= '{start_iso}T00:00:00.000' "
            f"AND report_date_as_yyyy_mm_dd <= '{end_iso}T23:59:59.999'"
        ),
        "$order": "report_date_as_yyyy_mm_dd ASC",
        "$limit": str(ROW_LIMIT),
    }
    response = http.get(TFF_BASE_URL, params=params)
    response.raise_for_status()
    return parse_tff_rows(response.json())
