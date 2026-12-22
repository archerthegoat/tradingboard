"""Free official ETF holdings adapters (SSGA daily `.xlsx` + SEC EDGAR `N-PORT-P` XML).

- SSGA SPDR ETFs (`XL*`, `XBI`, `KRE`, `SPY`): direct unauthenticated daily `.xlsx` spreadsheets
  parsed via Python stdlib `zipfile` + `xml.etree.ElementTree` (ALL equity holdings, zero top-15
  truncation).
- VanEck (`SMH`), iShares (`IGV`, `ITA`, `IWM`, `MTUM`, `USMV`), and Invesco (`QQQ`, `RSP`):
  official free SEC EDGAR Form `N-PORT-P` XML filings fetched via `edgar.client()` /
  `SEC_USER_AGENT` and paced by `edgar.RATE_LIMITER` (<= 8 req/s, zero anti-bot bypass, zero paid
  API).
- Issuers without an active free adapter remain explicitly classified under
  `UNSUPPORTED_HOLDINGS_ISSUERS`, while `parse_ishares_csv` is retained as an offline stdlib helper.
"""

from __future__ import annotations

import csv
import io
import math
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

import httpx

from app.data import edgar
from app.data.fmp import Holding

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

SSGA_URL_TEMPLATE = (
    "https://www.ssga.com/us/en/intermediary/etfs/library-content/products/fund-data/"
    "etfs/us/holdings-daily-us-en-{ticker}.xlsx"
)
SEC_MF_TICKERS_URL = "https://www.sec.gov/files/company_tickers_mf.json"
SEC_EFTS_SEARCH_URL = "https://efts.sec.gov/LATEST/search-index"
SEC_SUBMISSIONS_URL_TEMPLATE = "https://data.sec.gov/submissions/CIK{cik10}.json"
SEC_SUBMISSIONS_FILE_URL_TEMPLATE = "https://data.sec.gov/submissions/{name}"
SEC_ARCHIVES_URL_TEMPLATE = "https://www.sec.gov/Archives/edgar/data/{cik_int}/{accn_nodash}/{doc}"

SSGA_ETFS: tuple[str, ...] = (
    "XLK",
    "XLC",
    "XLY",
    "XLP",
    "XLE",
    "XLF",
    "XLV",
    "XLI",
    "XLB",
    "XLU",
    "XLRE",
    "XBI",
    "KRE",
    "XRT",
    "XME",
    "SPY",
)


@dataclass(frozen=True, slots=True)
class SecNportSpec:
    """Official SEC EDGAR registrant trust & series matching metadata for an ETF."""

    etf: str
    issuer: str
    cik: str
    series_name_hint: str
    series_id: str | None = None
    single_series_trust: bool = False


SEC_NPORT_SPECS: dict[str, SecNportSpec] = {
    "SMH": SecNportSpec("SMH", "VanEck", "0001137360", "semiconductor", series_id="S000034411"),
    "IGV": SecNportSpec(
        "IGV", "iShares", "0001100663", "expanded tech-software", series_id="S000004355"
    ),
    "ITA": SecNportSpec(
        "ITA", "iShares", "0001100663", "aerospace & defense", series_id="S000009423"
    ),
    "IWM": SecNportSpec("IWM", "iShares", "0001100663", "russell 2000", series_id="S000004344"),
    "MTUM": SecNportSpec(
        "MTUM", "iShares", "0001100663", "msci usa momentum", series_id="S000040316"
    ),
    "USMV": SecNportSpec(
        "USMV", "iShares", "0001100663", "msci usa min vol", series_id="S000031838"
    ),
    "QQQ": SecNportSpec(
        "QQQ",
        "Invesco",
        "0001067839",
        "invesco qqq",
        series_id="S000101292",
        single_series_trust=True,
    ),
    "RSP": SecNportSpec(
        "RSP", "Invesco", "0001209466", "s&p 500 equal weight", series_id="S000060812"
    ),
    "CIBR": SecNportSpec(
        "CIBR",
        "First Trust",
        "0001364608",
        "cybersecurity",
        series_id="S000050385",
    ),
}
SEC_NPORT_ETFS: tuple[str, ...] = tuple(SEC_NPORT_SPECS.keys())

# BlackRock iShares `.ajax?fileType=csv` currently serves a JS/SourceDefense HTML page rather than
# direct CSV; keep `ISHARES_URLS` empty so weekly jobs never attempt scraping or fail falsely,
# while retaining `parse_ishares_csv` for offline CSV parsing.
ISHARES_URLS: dict[str, str] = {}

UNSUPPORTED_HOLDINGS_ISSUERS: dict[str, str] = {
    "SOXX": "iShares",
    "HYG": "iShares",
    "IEF": "iShares",
    "TLT": "iShares",
    "SKYY": "First Trust",
    "GRID": "First Trust",
    "DTCR": "Global X",
    "URA": "Global X",
}

SUPPORTED_ETFS: tuple[str, ...] = tuple(dict.fromkeys([*SSGA_ETFS, *SEC_NPORT_ETFS, *ISHARES_URLS]))
UNSUPPORTED_HOLDINGS_LABEL = "暂无免费持仓源"

_SKIP_TICKERS = frozenset({"", "-", "--", "CASH", "USD", "US DOLLAR", "XTSLA", "SSI_USD", "N/A"})
_US_SHARE_CLASS_RE = re.compile(r"^([A-Z]{1,4})[./]([A-Z])$")
_BLOOMBERG_US_SUFFIX_RE = re.compile(r"^([A-Z0-9./-]{1,8})\s+(?:US|UN|UQ|UA|UP|UW)$")
_COL_RE = re.compile(r"^([A-Z]+)")
_DATE_PATTERNS = (
    ("%Y-%m-%d", re.compile(r"(\d{4}-\d{2}-\d{2})")),
    ("%d-%b-%Y", re.compile(r"(\d{1,2}-[A-Za-z]{3}-\d{4})")),
    ("%b %d, %Y", re.compile(r"([A-Za-z]{3}\s+\d{1,2},\s+\d{4})")),
    ("%B %d, %Y", re.compile(r"([A-Za-z]{4,9}\s+\d{1,2},\s+\d{4})")),
    ("%m/%d/%Y", re.compile(r"(\d{1,2}/\d{1,2}/\d{4})")),
)

# Non-equity SEC N-PORT-P `assetCat` codes (cash, debt, derivatives, repos, commodities).
_NPORT_SKIP_ASSET_CATS = frozenset(
    {
        "STIV",
        "DBT",
        "ABS-MBS",
        "ABS-APCP",
        "ABS-CBDO",
        "ABS-O",
        "COMM",
        "RE",
        "RA",
        "DE",
        "LON",
        "CASH",
        "MONEY MARKET",
        "DERIVATIVE",
        "REPURCHASE",
        "SHORT-TERM INVESTMENT VEHICLE",
        "DEBT",
        "DEBT-SECURITY",
    }
)
_NPORT_EQUITY_ASSET_CATS = frozenset(
    {
        "EC",
        "EP",
        "EQUITY",
        "EQUITY-COMMON",
        "EQUITY-PREFERRED",
        "COMMON STOCK",
        "PREFERRED STOCK",
    }
)

# Static CUSIP/ISIN/name fallbacks for prominent ADRs and foreign semiconductor/tech listings
# that occasionally omit `<ticker>` in Form N-PORT-P XML filings (e.g. VanEck SMH).
_NPORT_CUSIP_TO_TICKER: dict[str, str] = {
    "874039100": "TSM",
    "N07059210": "ASML",
    "042068205": "ARM",
    "N6596X109": "NXPI",
    "861012102": "STM",
    "910873405": "UMC",
    "00215W100": "ASX",
    "67066G104": "NVDA",
    "11135F101": "AVGO",
    "007903107": "AMD",
    "595112103": "MU",
    "882508104": "TXN",
    "747525103": "QCOM",
    "038222105": "AMAT",
    "512807306": "LRCX",
    "482480100": "KLAC",
    "458140100": "INTC",
    "032654105": "ADI",
    "595017104": "MCHP",
    "609839105": "MPWR",
    "682189105": "ON",
    "83088M102": "SWKS",
    "880770102": "TER",
    "871607107": "SNPS",
    "127387108": "CDNS",
    "573874104": "MRVL",
    # Dual-class US share classes (disambiguate before issuer-name matching).
    "02079K305": "GOOGL",
    "02079K107": "GOOG",
    "084670702": "BRK-B",
    "084670108": "BRK-A",
    "35137L105": "FOXA",
    "35137L204": "FOX",
    "65249B109": "NWSA",
    "65249B208": "NWS",
}
_NPORT_ISIN_TO_TICKER: dict[str, str] = {
    "US8740391003": "TSM",
    "TW0002330008": "TSM",
    "USN070592100": "ASML",
    "NL0010273215": "ASML",
    "KR7000660001": "SKHY",
    "US0420682058": "ARM",
    "NL0009538784": "NXPI",
    "NL0000226223": "STM",
    "US8610121027": "STM",
    "US9108734057": "UMC",
    "US00215W1009": "ASX",
    "NL0013056914": "ESTC",
    "CA8849038812": "TRI",
}
_NPORT_NAME_HINTS: tuple[tuple[str, str], ...] = (
    ("TAIWAN SEMICONDUCTOR", "TSM"),
    ("ASML HOLDING", "ASML"),
    ("SK HYNIX", "SKHY"),
    ("ARM HOLDINGS", "ARM"),
    ("NXP SEMICONDUCTORS", "NXPI"),
    ("STMICROELECTRONICS", "STM"),
)

_APOSTROPHE_RE = re.compile(r"['’`]")
_SEC_STATE_SLASH_RE = re.compile(r"\s*/\s*[A-Z]{2,6}/?\s*$")
_NON_ALNUM_KEEP_DASH_RE = re.compile(r"[^A-Z0-9\s-]+")
_SPACED_INITIALS_RE = re.compile(r"\b([A-Z])\s+(?=[A-Z]\b)")
_COLLAPSE_SEP_RE = re.compile(r"[\s-]+")
_DERIVATIVE_TICKER_SUFFIX_RE = re.compile(r"[.-](?:WT|WS|W|UN|U|RT|R|P[A-Z0-9]*)$")
_NORMALIZED_SHARE_CLASS_RE = re.compile(r"^[A-Z]{1,4}-[A-Z]$")
_PLAIN_US_COMMON_RE = re.compile(r"^[A-Z]{1,5}$")
_CORP_SUFFIXES: frozenset[str] = frozenset(
    {
        "INCORPORATED",
        "CORPORATION",
        "COMPANY",
        "LIMITED",
        "HOLDINGS",
        "HOLDING",
        "CORP",
        "INC",
        "CO",
        "LTD",
        "LLC",
        "PLC",
        "LP",
        "NV",
        "SA",
        "SE",
        "AG",
        "AB",
        "SPA",
        "BV",
        "ASA",
        "ADR",
        "ADS",
        "NEW",
        "DEL",
    }
)


def client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
        follow_redirects=True,
        timeout=30.0,
    )


def issuer_source(etf: str) -> str | None:
    upper = etf.strip().upper()
    if upper in SSGA_ETFS:
        return "ssga_xlsx"
    elif upper in SEC_NPORT_SPECS:
        return "sec_nport"
    elif upper in ISHARES_URLS:
        return "ishares_csv"
    else:
        return None


def is_sec_nport_etf(etf: str) -> bool:
    return etf.strip().upper() in SEC_NPORT_SPECS


def unsupported_holdings_note(etf: str) -> str | None:
    upper = etf.strip().upper()
    issuer = UNSUPPORTED_HOLDINGS_ISSUERS.get(upper)
    if issuer is None:
        return None
    else:
        return f"{UNSUPPORTED_HOLDINGS_LABEL}（{issuer} 未提供免密公开持仓文件）"


def _extract_iso_date(text: str) -> str | None:
    for fmt, pattern in _DATE_PATTERNS:
        m = pattern.search(text)
        if m is None:
            continue
        else:
            pass
        try:
            return datetime.strptime(m.group(1), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _parse_weight(raw: str) -> float | None:
    cleaned = raw.strip().replace("%", "").replace(",", "")
    if not cleaned or cleaned in {"-", "--", "N/A"}:
        return None
    else:
        pass
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if not math.isfinite(val) or val <= 0.0:
        return None
    else:
        return val


def _col_index(cell_ref: str) -> int:
    m = _COL_RE.match(cell_ref.upper())
    if m is None:
        return 0
    else:
        pass
    idx = 0
    for ch in m.group(1):
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _normalize_holding_ticker(raw: str) -> str:
    """Normalize US share classes (`BRK.B`/`BRK/B` -> `BRK-B`) & strip Bloomberg US suffixes."""
    sym = raw.strip().upper()
    m_bb = _BLOOMBERG_US_SUFFIX_RE.match(sym)
    if m_bb is not None:
        sym = m_bb.group(1)
    else:
        pass
    m = _US_SHARE_CLASS_RE.match(sym)
    if m is not None:
        return f"{m.group(1)}-{m.group(2)}"
    else:
        return sym


def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    else:
        return tag


def _read_xlsx_rows(raw_bytes: bytes) -> list[list[str]]:
    """Read rows from sheet1 of an .xlsx workbook using Python stdlib only."""
    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(raw_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"SSGA 持仓文件不是有效 xlsx 压缩包：{exc}") from exc

    try:
        with zf_ctx as zf:
            names = set(zf.namelist())
            shared: list[str] = []
            if "xl/sharedStrings.xml" in names:
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root:
                    if _strip_ns(si.tag) != "si":
                        continue
                    else:
                        pass
                    parts = [
                        elem.text or ""
                        for elem in si.iter()
                        if _strip_ns(elem.tag) == "t" and elem.text
                    ]
                    shared.append("".join(parts))
            else:
                pass

            sheet_name = "xl/worksheets/sheet1.xml"
            if sheet_name not in names:
                sheet_candidates = sorted(
                    n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
                )
                if not sheet_candidates:
                    raise ValueError("SSGA xlsx 缺少工作表 XML")
                else:
                    sheet_name = sheet_candidates[0]
            else:
                pass

            sheet_root = ET.fromstring(zf.read(sheet_name))
            rows: list[list[str]] = []
            for row_el in sheet_root.iter():
                if _strip_ns(row_el.tag) != "row":
                    continue
                else:
                    pass
                cells: dict[int, str] = {}
                next_col = 0
                for c_el in row_el:
                    if _strip_ns(c_el.tag) != "c":
                        continue
                    else:
                        pass
                    ref = c_el.attrib.get("r", "")
                    col = _col_index(ref) if ref else next_col
                    next_col = col + 1
                    ctype = c_el.attrib.get("t", "")
                    val = ""
                    if ctype == "s":
                        v_el = next((el for el in c_el if _strip_ns(el.tag) == "v"), None)
                        if v_el is not None and v_el.text is not None:
                            try:
                                s_idx = int(v_el.text.strip())
                                val = shared[s_idx] if 0 <= s_idx < len(shared) else ""
                            except ValueError:
                                val = ""
                        else:
                            pass
                    elif ctype == "inlineStr":
                        val = "".join(
                            el.text or ""
                            for el in c_el.iter()
                            if _strip_ns(el.tag) == "t" and el.text
                        )
                    else:
                        v_el = next((el for el in c_el if _strip_ns(el.tag) == "v"), None)
                        if v_el is not None and v_el.text is not None:
                            val = v_el.text.strip()
                        else:
                            pass
                    cells[col] = val
                if cells:
                    width = max(cells) + 1
                    rows.append([cells.get(i, "") for i in range(width)])
                else:
                    pass
    except (
        zipfile.BadZipFile,
        ET.ParseError,
        KeyError,
        zlib.error,
        EOFError,
        RuntimeError,
        UnicodeDecodeError,
    ) as exc:
        raise ValueError(f"SSGA xlsx XML 解析失败：{exc}") from exc
    return rows


def _finalize_holdings(
    raw_items: list[tuple[str, str | None, float]],
    as_of: str,
    top_n: int | None = None,
) -> list[Holding]:
    if not raw_items:
        return []
    else:
        pass
    # Normalize fractional decimal weights (e.g. 0.145 -> 14.5%) when all weights are fractions.
    max_w = max(w for _, _, w in raw_items)
    total_w = sum(w for _, _, w in raw_items)
    scale = 100.0 if (max_w <= 1.0 and total_w <= 1.05) else 1.0

    # Aggregate duplicate tickers if any appear (e.g. separate lots of same equity).
    merged: dict[str, tuple[str | None, float]] = {}
    for asset, name, weight in raw_items:
        prev = merged.get(asset)
        scaled = weight * scale
        if prev is None:
            merged[asset] = (name, scaled)
        else:
            merged[asset] = (prev[0] or name, prev[1] + scaled)

    ranked = sorted(merged.items(), key=lambda item: (-item[1][1], item[0]))
    if top_n is not None and top_n > 0:
        ranked = ranked[:top_n]
    else:
        pass
    return [
        Holding(asset=asset, name=name, weight=round(weight, 4), as_of=as_of)
        for asset, (name, weight) in ranked
    ]


def parse_ssga_xlsx(
    raw_bytes: bytes, *, fallback_as_of: str = "", top_n: int | None = None
) -> list[Holding]:
    """Parse an SSGA daily holdings `.xlsx` file into full (or top-N) `Holding` entries."""
    rows = _read_xlsx_rows(raw_bytes)
    as_of: str | None = None
    header_idx: int | None = None
    ticker_col = -1
    name_col = -1
    weight_col = -1

    for idx, row in enumerate(rows):
        joined = " ".join(cell.strip() for cell in row if cell.strip())
        if as_of is None and "as of" in joined.lower():
            as_of = _extract_iso_date(joined)
        else:
            pass
        lower_cells = [cell.strip().lower() for cell in row]
        if "ticker" in lower_cells and any("weight" in c for c in lower_cells):
            header_idx = idx
            ticker_col = lower_cells.index("ticker")
            name_col = lower_cells.index("name") if "name" in lower_cells else -1
            weight_col = next(i for i, c in enumerate(lower_cells) if "weight" in c)
            break
        else:
            pass

    if header_idx is None:
        raise ValueError("SSGA xlsx 缺少 Ticker / Weight 表头")
    else:
        pass

    resolved_as_of = as_of or fallback_as_of
    items: list[tuple[str, str | None, float]] = []
    for row in rows[header_idx + 1 :]:
        if ticker_col >= len(row) or weight_col >= len(row):
            if items:
                break
            else:
                continue
        else:
            pass
        asset = _normalize_holding_ticker(row[ticker_col])
        if not asset:
            if items:
                break
            else:
                continue
        else:
            pass
        if asset in _SKIP_TICKERS or "CASH" in asset or " " in asset:
            continue
        else:
            pass
        weight = _parse_weight(row[weight_col])
        if weight is None:
            continue
        else:
            pass
        name = row[name_col].strip() if 0 <= name_col < len(row) and row[name_col].strip() else None
        items.append((asset, name, weight))

    return _finalize_holdings(items, resolved_as_of, top_n)


def parse_ishares_csv(
    text: str, *, fallback_as_of: str = "", top_n: int | None = None
) -> list[Holding]:
    """Parse an iShares holdings `.csv` (with preamble lines) into full (or top-N) `Holding`s."""
    cleaned = text.lstrip("\ufeff")
    try:
        rows = list(csv.reader(io.StringIO(cleaned)))
    except csv.Error as exc:
        raise ValueError(f"iShares csv 解析失败：{exc}") from exc

    as_of: str | None = None
    header_idx: int | None = None
    ticker_col = -1
    name_col = -1
    weight_col = -1
    asset_class_col = -1

    for idx, row in enumerate(rows):
        joined = " ".join(cell.strip() for cell in row if cell.strip())
        if as_of is None and "holdings as of" in joined.lower():
            as_of = _extract_iso_date(joined)
        else:
            pass
        lower_cells = [cell.strip().lower() for cell in row]
        if "ticker" in lower_cells and any("weight" in c for c in lower_cells):
            header_idx = idx
            ticker_col = lower_cells.index("ticker")
            name_col = lower_cells.index("name") if "name" in lower_cells else -1
            weight_col = next(i for i, c in enumerate(lower_cells) if "weight" in c)
            asset_class_col = (
                lower_cells.index("asset class") if "asset class" in lower_cells else -1
            )
            break
        else:
            pass

    if header_idx is None:
        raise ValueError("iShares csv 缺少 Ticker / Weight 表头")
    else:
        pass

    resolved_as_of = as_of or fallback_as_of
    items: list[tuple[str, str | None, float]] = []
    for row in rows[header_idx + 1 :]:
        if not row or all(not c.strip() for c in row):
            if items:
                break
            else:
                continue
        else:
            pass
        if ticker_col >= len(row) or weight_col >= len(row):
            continue
        else:
            pass
        if asset_class_col >= 0 and asset_class_col < len(row):
            ac = row[asset_class_col].strip().lower()
            if ac in {"cash", "cash and/or derivatives", "fx", "money market", "futures"}:
                continue
            else:
                pass
        else:
            pass
        asset = _normalize_holding_ticker(row[ticker_col])
        if not asset or asset in _SKIP_TICKERS or "CASH" in asset or " " in asset:
            continue
        else:
            pass
        weight = _parse_weight(row[weight_col])
        if weight is None:
            continue
        else:
            pass
        name = row[name_col].strip() if 0 <= name_col < len(row) and row[name_col].strip() else None
        items.append((asset, name, weight))

    return _finalize_holdings(items, resolved_as_of, top_n)


# ---------------------------------------------------------------------------
# SEC EDGAR Form N-PORT-P XML Adapter (official free full holdings)
# ---------------------------------------------------------------------------


def parse_company_tickers_mf(payload: object) -> dict[str, tuple[str, str | None]]:
    """Parse SEC `company_tickers_mf.json` into `{SYMBOL: (cik10, series_id)}`."""
    if not isinstance(payload, dict):
        raise ValueError("SEC company_tickers_mf returned non-object JSON")
    else:
        pass

    out: dict[str, tuple[str, str | None]] = {}
    fields = payload.get("fields")
    data = payload.get("data")
    if isinstance(fields, list) and isinstance(data, list):
        field_idx = {str(name): idx for idx, name in enumerate(fields)}
        cik_i = field_idx.get("cik", field_idx.get("cik_str", -1))
        sym_i = field_idx.get("symbol", field_idx.get("ticker", -1))
        ser_i = field_idx.get("seriesId", -1)
        if cik_i < 0 or sym_i < 0:
            raise ValueError("SEC company_tickers_mf 缺少 cik / symbol 字段")
        else:
            pass
        for row in data:
            if not isinstance(row, list) or len(row) <= max(cik_i, sym_i):
                continue
            else:
                pass
            raw_sym = row[sym_i]
            raw_cik = row[cik_i]
            if not isinstance(raw_sym, str) or raw_cik is None:
                continue
            else:
                pass
            sym = raw_sym.strip().upper()
            if not sym:
                continue
            else:
                pass
            try:
                cik10 = edgar.format_cik(raw_cik)
            except ValueError:
                continue
            series_id: str | None = None
            if ser_i >= 0 and ser_i < len(row) and isinstance(row[ser_i], str):
                s_clean = row[ser_i].strip().upper()
                if s_clean:
                    series_id = s_clean
                else:
                    pass
            else:
                pass
            out[sym] = (cik10, series_id)
        return out
    else:
        for entry in payload.values():
            if not isinstance(entry, dict):
                continue
            else:
                pass
            raw_sym = entry.get("symbol") or entry.get("ticker")
            raw_cik = entry.get("cik") if entry.get("cik") is not None else entry.get("cik_str")
            if not isinstance(raw_sym, str) or raw_cik is None:
                continue
            else:
                pass
            sym = raw_sym.strip().upper()
            if not sym:
                continue
            else:
                pass
            try:
                cik10 = edgar.format_cik(raw_cik)
            except ValueError:
                continue
            raw_ser = entry.get("seriesId")
            series_id = (
                str(raw_ser).strip().upper() if isinstance(raw_ser, str) and raw_ser else None
            )
            out[sym] = (cik10, series_id)
        return out


def fetch_company_tickers_mf(
    edgar_http: httpx.Client,
    *,
    limiter: edgar.EdgarRateLimiter | None = None,
) -> dict[str, tuple[str, str | None]]:
    bucket = edgar.RATE_LIMITER if limiter is None else limiter
    bucket.acquire()
    resp = edgar_http.get(SEC_MF_TICKERS_URL)
    resp.raise_for_status()
    return parse_company_tickers_mf(resp.json())


def _parse_xml_root(raw_xml: bytes | str) -> ET.Element:
    try:
        if isinstance(raw_xml, bytes):
            return ET.fromstring(raw_xml)
        else:
            return ET.fromstring(raw_xml.lstrip("\ufeff").encode("utf-8"))
    except ET.ParseError as exc:
        raise ValueError(f"SEC N-PORT-P XML 解析失败：{exc}") from exc


def _first_child_text(parent: ET.Element, tag_names: set[str]) -> str | None:
    for el in parent.iter():
        if _strip_ns(el.tag) in tag_names:
            val_attr = el.attrib.get("value", "").strip()
            if val_attr:
                return val_attr
            elif el.text and el.text.strip():
                return el.text.strip()
            else:
                pass
        else:
            pass
    return None


def _is_sane_as_of(iso_date: str | None, today: date | None = None) -> bool:
    """Reject missing, invalid, or future (> today + 7d) reporting dates."""
    if not iso_date:
        return False
    else:
        pass
    cleaned = iso_date.strip()[:10]
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError:
        return False
    ref = date.today() if today is None else today
    return parsed.isoformat() <= (ref + timedelta(days=7)).isoformat()


def normalize_issuer_name(raw: str) -> str:
    """Normalize SEC / N-PORT issuer names deterministically for zero-paid-API matching."""
    text = raw.strip().upper()
    text = _APOSTROPHE_RE.sub("", text)
    text = _SEC_STATE_SLASH_RE.sub("", text)
    text = text.replace("&", " AND ")
    text = _NON_ALNUM_KEEP_DASH_RE.sub(" ", text)
    text = " ".join(text.split())
    text = _SPACED_INITIALS_RE.sub(r"\1", text)
    return text.strip()


def _strip_corp_suffixes(normalized: str) -> str:
    tokens = normalized.split()
    if len(tokens) > 1 and tokens[0] == "THE":
        tokens = tokens[1:]
    else:
        pass
    while len(tokens) > 1 and tokens[-1] in _CORP_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def _collapse_name_key(normalized_or_stripped: str) -> str:
    return _COLLAPSE_SEP_RE.sub("", normalized_or_stripped)


def _ticker_preference_key(symbol: str, *, source_rank: int = 0) -> tuple[int, int, int, str]:
    """Deterministic tie-break preferring plain US common tickers over `-WT`/`-U`/`-P`."""
    norm = _normalize_holding_ticker(symbol)
    if _DERIVATIVE_TICKER_SUFFIX_RE.search(norm) is not None:
        tier = 3
    elif _PLAIN_US_COMMON_RE.match(norm) is not None:
        tier = 0
    elif _NORMALIZED_SHARE_CLASS_RE.match(norm) is not None:
        tier = 1
    else:
        tier = 2
    return (tier, source_rank, len(norm), norm)


def _store_best_candidate(
    buckets: dict[str, tuple[tuple[int, int, int, str], str]],
    key: str,
    symbol: str,
    *,
    source_rank: int,
) -> None:
    if not key:
        return
    else:
        pass
    score = _ticker_preference_key(symbol, source_rank=source_rank)
    prev = buckets.get(key)
    if prev is None or score < prev[0]:
        buckets[key] = (score, symbol)
    else:
        pass


def _build_name_lookup(
    name_map: Mapping[str, str],
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    exact_b: dict[str, tuple[tuple[int, int, int, str], str]] = {}
    stripped_b: dict[str, tuple[tuple[int, int, int, str], str]] = {}
    collapsed_b: dict[str, tuple[tuple[int, int, int, str], str]] = {}
    for raw_name, raw_sym in name_map.items():
        if not raw_name or not raw_sym:
            continue
        else:
            pass
        sym = _normalize_holding_ticker(raw_sym)
        if not sym or sym in _SKIP_TICKERS or "CASH" in sym or " " in sym:
            continue
        else:
            pass
        norm = normalize_issuer_name(raw_name)
        if not norm:
            continue
        else:
            pass
        stripped = _strip_corp_suffixes(norm)
        collapsed = _collapse_name_key(stripped)
        _store_best_candidate(exact_b, norm, sym, source_rank=0)
        _store_best_candidate(stripped_b, stripped, sym, source_rank=0)
        _store_best_candidate(collapsed_b, collapsed, sym, source_rank=0)
    return (
        {k: v[1] for k, v in exact_b.items()},
        {k: v[1] for k, v in stripped_b.items()},
        {k: v[1] for k, v in collapsed_b.items()},
    )


@dataclass(frozen=True, slots=True)
class NportTickerResolver:
    """Zero-paid-API ticker resolver backed by SEC `company_tickers` + local `instruments`."""

    exact_map: dict[str, str]
    stripped_map: dict[str, str]
    collapsed_map: dict[str, str]
    cusip_map: dict[str, str]
    isin_map: dict[str, str]

    @classmethod
    def build(
        cls,
        company_tickers: Mapping[str, tuple[str, str]] | None = None,
        local_instruments: Mapping[str, str | None] | None = None,
        *,
        cusip_map: Mapping[str, str] | None = None,
        isin_map: Mapping[str, str] | None = None,
    ) -> NportTickerResolver:
        exact_b: dict[str, tuple[tuple[int, int, int, str], str]] = {}
        stripped_b: dict[str, tuple[tuple[int, int, int, str], str]] = {}
        collapsed_b: dict[str, tuple[tuple[int, int, int, str], str]] = {}

        def _ingest(raw_sym: str, raw_name: str | None, source_rank: int) -> None:
            if not raw_name:
                return
            else:
                pass
            sym = _normalize_holding_ticker(raw_sym)
            if not sym or sym in _SKIP_TICKERS or "CASH" in sym or " " in sym:
                return
            else:
                pass
            norm = normalize_issuer_name(raw_name)
            if not norm:
                return
            else:
                pass
            stripped = _strip_corp_suffixes(norm)
            collapsed = _collapse_name_key(stripped)
            _store_best_candidate(exact_b, norm, sym, source_rank=source_rank)
            _store_best_candidate(stripped_b, stripped, sym, source_rank=source_rank)
            _store_best_candidate(collapsed_b, collapsed, sym, source_rank=source_rank)

        if local_instruments is not None:
            for sym, name in local_instruments.items():
                _ingest(sym, name, source_rank=0)
        else:
            pass
        if company_tickers is not None:
            for sym, entry in company_tickers.items():
                _ingest(sym, entry[1], source_rank=1)
        else:
            pass

        resolved_cusip = dict(_NPORT_CUSIP_TO_TICKER)
        if cusip_map is not None:
            for k, v in cusip_map.items():
                resolved_cusip[k.strip().upper()] = _normalize_holding_ticker(v)
        else:
            pass
        resolved_isin = dict(_NPORT_ISIN_TO_TICKER)
        if isin_map is not None:
            for k, v in isin_map.items():
                resolved_isin[k.strip().upper()] = _normalize_holding_ticker(v)
        else:
            pass

        return cls(
            exact_map={k: v[1] for k, v in exact_b.items()},
            stripped_map={k: v[1] for k, v in stripped_b.items()},
            collapsed_map={k: v[1] for k, v in collapsed_b.items()},
            cusip_map=resolved_cusip,
            isin_map=resolved_isin,
        )

    def resolve_name(self, issuer_name: str | None) -> str | None:
        if not issuer_name:
            return None
        else:
            pass
        norm = normalize_issuer_name(issuer_name)
        if not norm:
            return None
        else:
            pass
        if norm in self.exact_map:
            return self.exact_map[norm]
        else:
            pass
        stripped = _strip_corp_suffixes(norm)
        if stripped in self.stripped_map:
            return self.stripped_map[stripped]
        else:
            pass
        collapsed = _collapse_name_key(stripped)
        if collapsed in self.collapsed_map:
            return self.collapsed_map[collapsed]
        else:
            return None


def extract_nport_metadata(raw_xml: bytes | str) -> tuple[str | None, str | None, str | None]:
    """Return `(series_id, series_name, rep_pd_date)` from a Form `N-PORT-P` XML document."""
    root = _parse_xml_root(raw_xml)
    series_id: str | None = None
    series_name: str | None = None
    rep_pd_date: str | None = None
    rep_pd_end: str | None = None
    for el in root.iter():
        name = _strip_ns(el.tag)
        if name == "seriesId" and series_id is None and el.text and el.text.strip():
            series_id = el.text.strip().upper()
        elif name == "seriesName" and series_name is None and el.text and el.text.strip():
            series_name = el.text.strip()
        elif name == "repPdDate" and rep_pd_date is None and el.text:
            parsed = _extract_iso_date(el.text.strip())
            if parsed is not None:
                rep_pd_date = parsed
            else:
                pass
        elif name == "repPdEnd" and rep_pd_end is None and el.text:
            parsed = _extract_iso_date(el.text.strip())
            if parsed is not None:
                rep_pd_end = parsed
            else:
                pass
        else:
            pass
    resolved_date = rep_pd_date if rep_pd_date is not None else rep_pd_end
    return series_id, series_name, resolved_date


def _extract_nport_asset_cat(sec_el: ET.Element) -> str:
    for el in sec_el.iter():
        tag = _strip_ns(el.tag)
        if tag == "assetCat":
            if el.text and el.text.strip():
                return el.text.strip().upper()
            else:
                pass
            cond_val = el.attrib.get("assetCat", "").strip()
            if cond_val:
                return cond_val.upper()
            else:
                pass
        elif tag == "assetConditional":
            cond_cat = el.attrib.get("assetCat", "").strip()
            if cond_cat:
                return cond_cat.upper()
            else:
                pass
        else:
            pass
    return ""


def _resolve_nport_ticker(
    sec_el: ET.Element,
    issuer_name: str | None,
    cusip_lookup: Mapping[str, str],
    isin_lookup: Mapping[str, str],
    name_resolver: NportTickerResolver | None = None,
) -> str | None:
    # 1. Explicit `<ticker>` node (text or `value` attribute).
    for el in sec_el.iter():
        if _strip_ns(el.tag) == "ticker":
            cand = el.attrib.get("value", "").strip() or (el.text or "").strip()
            norm = _normalize_holding_ticker(cand)
            if norm and norm not in _SKIP_TICKERS and " " not in norm and "CASH" not in norm:
                return norm
            else:
                pass
        else:
            pass

    # 2. `<identifiers>/<other otherDesc="TICKER" value="..."/>`.
    for el in sec_el.iter():
        if _strip_ns(el.tag) == "other":
            desc = (el.attrib.get("otherDesc") or "").strip().upper()
            if any(tok in desc for tok in ("TICKER", "SYMBOL", "EXCHANGE")):
                cand = (el.attrib.get("value") or "").strip() or (el.text or "").strip()
                norm = _normalize_holding_ticker(cand)
                if norm and norm not in _SKIP_TICKERS and " " not in norm and "CASH" not in norm:
                    return norm
                else:
                    pass
            else:
                pass
        else:
            pass

    # 3. CUSIP lookup.
    raw_cusip = _first_child_text(sec_el, {"cusip"})
    if raw_cusip is not None:
        clean_cusip = raw_cusip.strip().upper()
        if clean_cusip in cusip_lookup:
            return cusip_lookup[clean_cusip]
        else:
            pass
    else:
        pass

    # 4. ISIN lookup.
    raw_isin = _first_child_text(sec_el, {"isin"})
    if raw_isin is not None:
        clean_isin = raw_isin.strip().upper()
        if clean_isin in isin_lookup:
            return isin_lookup[clean_isin]
        else:
            pass
    else:
        pass

    # 5. Normalized issuer-name lookup (`company_tickers` + local `instruments`).
    if name_resolver is not None:
        resolved = name_resolver.resolve_name(issuer_name)
        if resolved is not None:
            return resolved
        else:
            pass
    else:
        pass

    # 6. Prominent ADR/foreign issuer name fallback (e.g. TSM, ASML, SKHY).
    if issuer_name:
        upper_name = issuer_name.strip().upper()
        for prefix, ticker in _NPORT_NAME_HINTS:
            if prefix in upper_name:
                return ticker
            else:
                pass
    else:
        pass
    return None


def parse_sec_nport_xml(
    raw_xml: bytes | str,
    *,
    fallback_as_of: str = "",
    filing_date: str = "",
    today: date | None = None,
    top_n: int | None = None,
    name_map: Mapping[str, str] | NportTickerResolver | None = None,
    cusip_map: Mapping[str, str] | None = None,
    isin_map: Mapping[str, str] | None = None,
) -> list[Holding]:
    """Deterministically parse an official SEC Form `N-PORT-P` XML into full equity holdings."""
    root = _parse_xml_root(raw_xml)
    _, _, rep_pd_date = extract_nport_metadata(raw_xml)
    if _is_sane_as_of(rep_pd_date, today):
        resolved_as_of = rep_pd_date or ""
    elif _is_sane_as_of(filing_date, today):
        resolved_as_of = filing_date.strip()[:10]
    elif _is_sane_as_of(fallback_as_of, today):
        resolved_as_of = fallback_as_of.strip()[:10]
    else:
        resolved_as_of = ""

    if isinstance(name_map, NportTickerResolver):
        active_resolver: NportTickerResolver | None = name_map
        base_cusip = name_map.cusip_map
        base_isin = name_map.isin_map
    elif name_map is not None:
        exact_m, stripped_m, collapsed_m = _build_name_lookup(name_map)
        active_resolver = NportTickerResolver(
            exact_map=exact_m,
            stripped_map=stripped_m,
            collapsed_map=collapsed_m,
            cusip_map=dict(_NPORT_CUSIP_TO_TICKER),
            isin_map=dict(_NPORT_ISIN_TO_TICKER),
        )
        base_cusip = _NPORT_CUSIP_TO_TICKER
        base_isin = _NPORT_ISIN_TO_TICKER
    else:
        active_resolver = None
        base_cusip = _NPORT_CUSIP_TO_TICKER
        base_isin = _NPORT_ISIN_TO_TICKER

    cusip_lookup = dict(base_cusip)
    if cusip_map is not None:
        for k, v in cusip_map.items():
            cusip_lookup[k.strip().upper()] = _normalize_holding_ticker(v)
    else:
        pass
    isin_lookup = dict(base_isin)
    if isin_map is not None:
        for k, v in isin_map.items():
            isin_lookup[k.strip().upper()] = _normalize_holding_ticker(v)
    else:
        pass

    net_assets_raw = _first_child_text(root, {"netAssets", "totAssets"})
    net_assets = _parse_weight(net_assets_raw) if net_assets_raw is not None else None

    raw_pct_items: list[tuple[str, str | None, float]] = []
    raw_usd_items: list[tuple[str, str | None, float]] = []

    for el in root.iter():
        if _strip_ns(el.tag) != "invstOrSec":
            continue
        else:
            pass
        asset_cat = _extract_nport_asset_cat(el)
        if asset_cat in _NPORT_SKIP_ASSET_CATS:
            continue
        elif asset_cat and asset_cat not in _NPORT_EQUITY_ASSET_CATS:
            # Skip any explicitly non-equity category (e.g. corporate bonds, futures, swaps).
            if not asset_cat.startswith("EQ"):
                continue
            else:
                pass
        else:
            pass

        issuer_name = _first_child_text(el, {"name", "title"})
        if issuer_name and any(
            kw in issuer_name.upper()
            for kw in (
                "TREASURY BILL",
                "MONEY MARKET",
                "REPURCHASE",
                "U.S. DOLLAR",
                "CASH COLLATERAL",
            )
        ):
            continue
        else:
            pass

        ticker = _resolve_nport_ticker(el, issuer_name, cusip_lookup, isin_lookup, active_resolver)
        if not ticker or ticker in _SKIP_TICKERS or "CASH" in ticker or " " in ticker:
            continue
        else:
            pass

        pct_raw = _first_child_text(el, {"pctVal"})
        pct_val = _parse_weight(pct_raw) if pct_raw is not None else None
        if pct_val is not None:
            raw_pct_items.append((ticker, issuer_name, pct_val))
        else:
            usd_raw = _first_child_text(el, {"valUSD"})
            usd_val = _parse_weight(usd_raw) if usd_raw is not None else None
            if usd_val is not None:
                raw_usd_items.append((ticker, issuer_name, usd_val))
            else:
                pass

    if raw_pct_items:
        items = raw_pct_items
    elif raw_usd_items:
        denom = (
            net_assets
            if (net_assets is not None and net_assets > 0.0)
            else sum(v for _, _, v in raw_usd_items)
        )
        if denom > 0.0:
            items = [(sym, nm, (val / denom) * 100.0) for sym, nm, val in raw_usd_items]
        else:
            items = []
    else:
        items = []

    return _finalize_holdings(items, resolved_as_of, top_n)


def _strip_xsl_prefix(primary_doc: str) -> str:
    cleaned = primary_doc.strip().lstrip("/")
    if "/" in cleaned:
        first, rest = cleaned.split("/", 1)
        if first.lower().startswith("xsl"):
            return rest
        else:
            return cleaned
    else:
        return cleaned


def _iter_block_nport_candidates(
    block: Mapping[str, Any],
    *,
    max_candidates: int = 40,
) -> list[tuple[str, str, str]]:
    forms = block.get("form")
    accns = block.get("accessionNumber")
    docs = block.get("primaryDocument")
    dates = block.get("filingDate")
    if not isinstance(forms, list) or not isinstance(accns, list) or not isinstance(docs, list):
        return []
    else:
        pass

    out: list[tuple[str, str, str]] = []
    n = min(len(forms), len(accns), len(docs))
    for i in range(n):
        form = str(forms[i]).strip().upper()
        if form not in {"NPORT-P", "NPORT-P/A"}:
            continue
        else:
            pass
        accn = str(accns[i]).strip()
        doc = _strip_xsl_prefix(str(docs[i]))
        fdate = str(dates[i]).strip() if isinstance(dates, list) and i < len(dates) else ""
        if accn and doc:
            out.append((accn, doc, fdate))
            if len(out) >= max_candidates:
                break
            else:
                pass
        else:
            pass
    return out


def _iter_recent_nport_candidates(
    submissions_payload: Mapping[str, Any],
    *,
    max_candidates: int = 40,
) -> list[tuple[str, str, str]]:
    """Return newest-first `(accn, primary_doc, filing_date)` tuples for Form `NPORT-P` filings."""
    filings = submissions_payload.get("filings")
    if not isinstance(filings, dict):
        return []
    else:
        pass
    recent = filings.get("recent")
    if not isinstance(recent, dict):
        return []
    else:
        return _iter_block_nport_candidates(recent, max_candidates=max_candidates)


def _search_efts_nport_candidates(
    edgar_http: httpx.Client,
    cik10: str,
    series_id: str,
    *,
    limiter: edgar.EdgarRateLimiter | None = None,
    max_hits: int = 3,
) -> list[tuple[str, str, str]]:
    """Primary O(1) discovery via SEC EFTS full-text index for Form `NPORT-P` matching `series_id`."""  # noqa: E501
    bucket = edgar.RATE_LIMITER if limiter is None else limiter
    req_headers: dict[str, str] = {}
    existing_ua = edgar_http.headers.get("user-agent", "")
    if (not existing_ua or existing_ua.startswith("python-httpx")) and edgar.is_configured():
        req_headers["User-Agent"] = edgar.user_agent()
    else:
        pass
    bucket.acquire()
    try:
        resp = edgar_http.get(
            SEC_EFTS_SEARCH_URL,
            params={"q": f'"{series_id}"', "forms": "NPORT-P"},
            headers=req_headers if req_headers else None,
        )
        resp.raise_for_status()
        payload = resp.json()
    except (httpx.HTTPError, ValueError):
        return []
    if not isinstance(payload, dict):
        return []
    else:
        pass
    hits_wrap = payload.get("hits")
    raw_hits = hits_wrap.get("hits") if isinstance(hits_wrap, dict) else None
    if not isinstance(raw_hits, list) or not raw_hits:
        return []
    else:
        pass

    ranked: list[tuple[tuple[str, str, str], tuple[str, str, str]]] = []
    for hit in raw_hits:
        if not isinstance(hit, dict):
            continue
        else:
            pass
        source = hit.get("_source")
        src = source if isinstance(source, dict) else {}
        ciks = src.get("ciks")
        if isinstance(ciks, list) and ciks:
            norm_ciks: set[str] = set()
            for raw_cik in ciks:
                try:
                    norm_ciks.add(edgar.format_cik(raw_cik))
                except ValueError:
                    continue
            if cik10 not in norm_ciks:
                continue
            else:
                pass
        else:
            pass
        period_ending = str(src.get("period_ending") or "").strip()[:10]
        file_date = str(src.get("file_date") or "").strip()[:10]
        adsh_src = str(src.get("adsh") or "").strip()
        raw_id = str(hit.get("_id") or "").strip()
        if ":" in raw_id:
            id_adsh, id_doc = raw_id.split(":", 1)
            adsh = id_adsh.strip() or adsh_src
            primary_doc = _strip_xsl_prefix(id_doc) or "primary_doc.xml"
        else:
            adsh = adsh_src or raw_id
            primary_doc = "primary_doc.xml"
        if not adsh:
            continue
        else:
            pass
        ranked.append(((period_ending, file_date, adsh), (adsh, primary_doc, file_date)))

    ranked.sort(key=lambda item: item[0], reverse=True)
    out: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for _, cand in ranked:
        key = (cand[0], cand[1])
        if key in seen:
            continue
        else:
            seen.add(key)
            out.append(cand)
            if len(out) >= max_hits:
                break
            else:
                pass
    return out


def _iter_submissions_nport_candidates(
    submissions_payload: Mapping[str, Any],
    *,
    edgar_http: httpx.Client | None = None,
    limiter: edgar.EdgarRateLimiter | None = None,
    submissions_cache: dict[str, dict[str, Any]] | None = None,
    max_candidates: int = 40,
    max_extra_files: int = 3,
) -> Iterator[tuple[str, str, str]]:
    """Yield `(accn, primary_doc, filing_date)` from `filings.recent` then `filings.files`."""
    yield from _iter_recent_nport_candidates(submissions_payload, max_candidates=max_candidates)
    if edgar_http is None or max_extra_files <= 0:
        return
    else:
        pass
    filings = submissions_payload.get("filings")
    if not isinstance(filings, dict):
        return
    else:
        pass
    extra_files = filings.get("files")
    if not isinstance(extra_files, list) or not extra_files:
        return
    else:
        pass

    bucket = edgar.RATE_LIMITER if limiter is None else limiter
    cache = submissions_cache if submissions_cache is not None else {}
    for entry in extra_files[:max_extra_files]:
        if not isinstance(entry, dict):
            continue
        else:
            pass
        raw_name = entry.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        else:
            pass
        fname = raw_name.strip()
        cache_key = f"file:{fname}"
        if cache_key in cache:
            chunk = cache[cache_key]
        else:
            bucket.acquire()
            try:
                resp = edgar_http.get(SEC_SUBMISSIONS_FILE_URL_TEMPLATE.format(name=fname))
                resp.raise_for_status()
                parsed_chunk = resp.json()
            except (httpx.HTTPError, ValueError):
                continue
            if not isinstance(parsed_chunk, dict):
                continue
            else:
                pass
            chunk = parsed_chunk
            cache[cache_key] = chunk
        if isinstance(chunk.get("form"), list):
            yield from _iter_block_nport_candidates(chunk, max_candidates=max_candidates)
        else:
            yield from _iter_recent_nport_candidates(chunk, max_candidates=max_candidates)


def fetch_sec_nport_holdings(
    edgar_http: httpx.Client,
    etf: str,
    *,
    fallback_as_of: str = "",
    today: date | None = None,
    top_n: int | None = None,
    limiter: edgar.EdgarRateLimiter | None = None,
    mf_map: Mapping[str, tuple[str, str | None]] | None = None,
    submissions_cache: dict[str, dict[str, Any]] | None = None,
    ticker_resolver: NportTickerResolver | None = None,
    max_candidates: int = 40,
    max_extra_files: int = 3,
) -> list[Holding]:
    """Fetch full holdings for a supported ETF from its latest official SEC EDGAR `N-PORT-P` XML."""
    upper = etf.strip().upper()
    spec = SEC_NPORT_SPECS.get(upper)
    if spec is None:
        return []
    else:
        pass

    bucket = edgar.RATE_LIMITER if limiter is None else limiter
    cik10 = spec.cik
    target_series_id = spec.series_id
    if mf_map is not None:
        mapped = mf_map.get(upper)
        if mapped is not None:
            cik10, mapped_series = mapped
            if mapped_series is not None:
                target_series_id = mapped_series
            else:
                pass
        else:
            pass
    else:
        try:
            loaded_mf = fetch_company_tickers_mf(edgar_http, limiter=bucket)
        except (httpx.HTTPError, ValueError):
            loaded_mf = {}
        mapped = loaded_mf.get(upper)
        if mapped is not None:
            cik10, mapped_series = mapped
            if mapped_series is not None:
                target_series_id = mapped_series
            else:
                pass
        else:
            pass

    cik_int = int(cik10)
    hint = spec.series_name_hint.lower()
    tried: set[tuple[str, str]] = set()
    active_name_arg: NportTickerResolver | None = ticker_resolver
    active_cusip_arg = ticker_resolver.cusip_map if ticker_resolver is not None else None
    active_isin_arg = ticker_resolver.isin_map if ticker_resolver is not None else None

    # Tier 1: O(1) EFTS search by quoted series_id (verify series_id inside XML).
    if target_series_id is not None:
        efts_candidates = _search_efts_nport_candidates(
            edgar_http, cik10, target_series_id, limiter=bucket, max_hits=3
        )
        for accn, doc, filing_date in efts_candidates:
            tried.add((accn, doc))
            accn_nodash = accn.replace("-", "")
            xml_url = SEC_ARCHIVES_URL_TEMPLATE.format(
                cik_int=cik_int, accn_nodash=accn_nodash, doc=doc
            )
            bucket.acquire()
            try:
                xml_resp = edgar_http.get(xml_url)
                xml_resp.raise_for_status()
                raw_bytes = xml_resp.content
                xml_series_id, _, _ = extract_nport_metadata(raw_bytes)
            except (httpx.HTTPError, ValueError):
                continue
            if xml_series_id == target_series_id:
                return parse_sec_nport_xml(
                    raw_bytes,
                    fallback_as_of=fallback_as_of,
                    filing_date=filing_date,
                    today=today,
                    top_n=top_n,
                    name_map=active_name_arg,
                    cusip_map=active_cusip_arg,
                    isin_map=active_isin_arg,
                )
            else:
                continue
    else:
        pass

    # Tier 2: Fallback submissions scan (`filings.recent` + up to `max_extra_files` chunks).
    cache = submissions_cache if submissions_cache is not None else {}
    if cik10 in cache:
        sub_payload = cache[cik10]
    else:
        bucket.acquire()
        sub_resp = edgar_http.get(SEC_SUBMISSIONS_URL_TEMPLATE.format(cik10=cik10))
        sub_resp.raise_for_status()
        parsed_sub = sub_resp.json()
        if not isinstance(parsed_sub, dict):
            raise ValueError(f"SEC submissions for CIK {cik10} returned non-object JSON")
        else:
            pass
        sub_payload = parsed_sub
        cache[cik10] = sub_payload

    for accn, doc, filing_date in _iter_submissions_nport_candidates(
        sub_payload,
        edgar_http=edgar_http,
        limiter=bucket,
        submissions_cache=cache,
        max_candidates=max_candidates,
        max_extra_files=max_extra_files,
    ):
        if (accn, doc) in tried:
            continue
        else:
            tried.add((accn, doc))
        accn_nodash = accn.replace("-", "")
        xml_url = SEC_ARCHIVES_URL_TEMPLATE.format(
            cik_int=cik_int, accn_nodash=accn_nodash, doc=doc
        )
        bucket.acquire()
        try:
            xml_resp = edgar_http.get(xml_url)
            xml_resp.raise_for_status()
            raw_bytes = xml_resp.content
            xml_series_id, xml_series_name, _ = extract_nport_metadata(raw_bytes)
        except (httpx.HTTPError, ValueError):
            continue

        matched = False
        if target_series_id is not None and xml_series_id is not None:
            matched = xml_series_id == target_series_id
        elif (xml_series_name is not None and hint in xml_series_name.lower()) or (
            spec.single_series_trust and xml_series_id is None
        ):
            matched = True
        else:
            matched = False

        if not matched:
            continue
        else:
            pass
        return parse_sec_nport_xml(
            raw_bytes,
            fallback_as_of=fallback_as_of,
            filing_date=filing_date,
            today=today,
            top_n=top_n,
            name_map=active_name_arg,
            cusip_map=active_cusip_arg,
            isin_map=active_isin_arg,
        )

    return []


def fetch_holdings(
    http: httpx.Client,
    etf: str,
    *,
    fallback_as_of: str = "",
    today: date | None = None,
    top_n: int | None = None,
    edgar_http: httpx.Client | None = None,
    edgar_limiter: edgar.EdgarRateLimiter | None = None,
    mf_map: Mapping[str, tuple[str, str | None]] | None = None,
    submissions_cache: dict[str, dict[str, Any]] | None = None,
    ticker_resolver: NportTickerResolver | None = None,
) -> tuple[str | None, list[Holding]]:
    """Fetch full holdings from a free official source; return `(source, holdings)` or `(None, [])`."""  # noqa: E501
    upper = etf.strip().upper()
    if upper in SSGA_ETFS:
        url = SSGA_URL_TEMPLATE.format(ticker=upper.lower())
        response = http.get(url)
        response.raise_for_status()
        return (
            "ssga_xlsx",
            parse_ssga_xlsx(response.content, fallback_as_of=fallback_as_of, top_n=top_n),
        )
    elif upper in SEC_NPORT_SPECS:
        active_edgar = edgar_http
        owned_edgar: httpx.Client | None = None
        if active_edgar is None:
            if not edgar.is_configured():
                return None, []
            else:
                owned_edgar = edgar.client()
                active_edgar = owned_edgar
        else:
            pass
        try:
            holdings = fetch_sec_nport_holdings(
                active_edgar,
                upper,
                fallback_as_of=fallback_as_of,
                today=today,
                top_n=top_n,
                limiter=edgar_limiter,
                mf_map=mf_map,
                submissions_cache=submissions_cache,
                ticker_resolver=ticker_resolver,
            )
            return "sec_nport", holdings
        finally:
            if owned_edgar is not None:
                owned_edgar.close()
            else:
                pass
    elif upper in ISHARES_URLS:
        response = http.get(ISHARES_URLS[upper])
        response.raise_for_status()
        return (
            "ishares_csv",
            parse_ishares_csv(response.text, fallback_as_of=fallback_as_of, top_n=top_n),
        )
    else:
        return None, []
