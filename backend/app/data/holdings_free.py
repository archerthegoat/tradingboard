"""Free issuer ETF holdings adapter (SSGA daily .xlsx; zero third-party deps).

Uses Python stdlib `zipfile` + `xml.etree.ElementTree` for SSGA daily `.xlsx` spreadsheets and
retains `parse_ishares_csv` as an offline stdlib helper. Issuers without a free unauthenticated
direct holdings file (BlackRock iShares, VanEck, First Trust, Global X, Invesco) are explicitly
classified under `UNSUPPORTED_HOLDINGS_ISSUERS` with zero paid-API fallback and zero anti-bot
bypass.
"""

from __future__ import annotations

import csv
import io
import math
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from datetime import datetime

import httpx

from app.data.fmp import Holding

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

SSGA_URL_TEMPLATE = (
    "https://www.ssga.com/us/en/intermediary/etfs/library-content/products/fund-data/"
    "etfs/us/holdings-daily-us-en-{ticker}.xlsx"
)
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
    "SPY",
)

# BlackRock iShares `.ajax?fileType=csv` currently serves a JS/SourceDefense HTML page rather than
# direct CSV; keep `ISHARES_URLS` empty so weekly jobs never attempt scraping or fail falsely,
# while retaining `parse_ishares_csv` for offline CSV parsing.
ISHARES_URLS: dict[str, str] = {}

UNSUPPORTED_HOLDINGS_ISSUERS: dict[str, str] = {
    "SOXX": "iShares",
    "IGV": "iShares",
    "ITA": "iShares",
    "IWM": "iShares",
    "MTUM": "iShares",
    "USMV": "iShares",
    "HYG": "iShares",
    "IEF": "iShares",
    "TLT": "iShares",
    "SMH": "VanEck",
    "SKYY": "First Trust",
    "CIBR": "First Trust",
    "GRID": "First Trust",
    "DTCR": "Global X",
    "QQQ": "Invesco",
    "RSP": "Invesco",
}

SUPPORTED_ETFS: tuple[str, ...] = tuple(dict.fromkeys([*SSGA_ETFS, *ISHARES_URLS]))
UNSUPPORTED_HOLDINGS_LABEL = "暂无免费持仓源"

_SKIP_TICKERS = frozenset({"", "-", "--", "CASH", "USD", "US DOLLAR", "XTSLA", "SSI_USD", "N/A"})
_US_SHARE_CLASS_RE = re.compile(r"^([A-Z]{1,4})[./]([A-Z])$")
_COL_RE = re.compile(r"^([A-Z]+)")
_DATE_PATTERNS = (
    ("%Y-%m-%d", re.compile(r"(\d{4}-\d{2}-\d{2})")),
    ("%d-%b-%Y", re.compile(r"(\d{1,2}-[A-Za-z]{3}-\d{4})")),
    ("%b %d, %Y", re.compile(r"([A-Za-z]{3}\s+\d{1,2},\s+\d{4})")),
    ("%B %d, %Y", re.compile(r"([A-Za-z]{4,9}\s+\d{1,2},\s+\d{4})")),
    ("%m/%d/%Y", re.compile(r"(\d{1,2}/\d{1,2}/\d{4})")),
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
        return "ssga"
    elif upper in ISHARES_URLS:
        return "ishares"
    else:
        return None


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
    if not cleaned or cleaned in {"-", "--"}:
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
    """Normalize US share classes (`BRK.B`/`BRK/B` -> `BRK-B`), keeping foreign suffixes."""
    sym = raw.strip().upper()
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
    top_n: int,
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

    ranked = sorted(merged.items(), key=lambda item: item[1][1], reverse=True)[:top_n]
    return [
        Holding(asset=asset, name=name, weight=round(weight, 4), as_of=as_of)
        for asset, (name, weight) in ranked
    ]


def parse_ssga_xlsx(
    raw_bytes: bytes, *, fallback_as_of: str = "", top_n: int = 15
) -> list[Holding]:
    """Parse an SSGA daily holdings `.xlsx` file into top-N `Holding` entries."""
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


def parse_ishares_csv(text: str, *, fallback_as_of: str = "", top_n: int = 15) -> list[Holding]:
    """Parse an iShares holdings `.csv` (with preamble lines) into top-N `Holding` entries."""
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


def fetch_holdings(
    http: httpx.Client,
    etf: str,
    *,
    fallback_as_of: str = "",
    top_n: int = 15,
) -> tuple[str | None, list[Holding]]:
    """Fetch top holdings from a free issuer source; return `(source, holdings)` or `(None, [])`."""
    upper = etf.strip().upper()
    if upper in SSGA_ETFS:
        url = SSGA_URL_TEMPLATE.format(ticker=upper.lower())
        response = http.get(url)
        response.raise_for_status()
        return "ssga", parse_ssga_xlsx(response.content, fallback_as_of=fallback_as_of, top_n=top_n)
    elif upper in ISHARES_URLS:
        response = http.get(ISHARES_URLS[upper])
        response.raise_for_status()
        return "ishares", parse_ishares_csv(
            response.text, fallback_as_of=fallback_as_of, top_n=top_n
        )
    else:
        return None, []
