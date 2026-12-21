"""Pure zero-I/O Single-Source-of-Truth parser for TradingView TXT/CSV watchlist exports.

Handles:
- UTF-8 BOM (`\\ufeff`), blank lines, `###` / `#` section headers
- TradingView comma-separated TXT lists (including inline `###SECTION,NASDAQ:NVDA,...`)
- TradingView multi-column or single-column CSV exports with header rows (`Symbol,Description,...`)
- `EXCHANGE:TICKER` prefix stripping while dropping non-US / crypto / FX / futures / index prefixes
- Ticker validation (`^[A-Z][A-Z0-9._\\-]{0,23}$`) and order-preserving deduplication
"""

from __future__ import annotations

import csv
import io
import re

_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9._\-]{0,23}$")
_INLINE_SPLIT_RE = re.compile(r"[;\s]+")
_HEADER_NAMES: frozenset[str] = frozenset({"symbol", "ticker", "code"})

_NON_US_EXCHANGE_PREFIXES: frozenset[str] = frozenset(
    {
        "TSE",
        "HKEX",
        "SSE",
        "SZSE",
        "LSE",
        "XETR",
        "EPA",
        "BIT",
        "TSX",
        "ASX",
        "KRX",
        "TWSE",
        "NSE",
        "BSE",
        "BINANCE",
        "COINBASE",
        "KRAKEN",
        "CRYPTO",
        "FX",
        "OANDA",
        "FOREXCOM",
        "INDEX",
        "TVC",
        "ECONOMICS",
        "FRED",
        "CBOE",
        "CME",
        "CBOT",
        "COMEX",
        "NYMEX",
    }
)


def _find_csv_header(rows: list[list[str]]) -> tuple[int, int] | None:
    """Return `(header_row_idx, symbol_col_idx)` when the first substantive row is a CSV header."""
    for row_idx, row in enumerate(rows):
        if not any(cell.strip() for cell in row):
            continue
        else:
            pass
        if len(row) == 1 and row[0].strip().startswith("#"):
            continue
        else:
            pass
        for col_idx, cell in enumerate(row):
            if cell.strip().strip('"').strip("'").lower() in _HEADER_NAMES:
                return row_idx, col_idx
            else:
                pass
        return None
    return None


def parse_tradingview_symbols(raw_text: str) -> list[str]:
    """Parse a TradingView TXT/CSV export into deduplicated US equity/ETF ticker symbols."""
    cleaned_text = raw_text.lstrip("\ufeff")
    if not cleaned_text.strip():
        return []
    else:
        pass

    rows = list(csv.reader(io.StringIO(cleaned_text)))
    header_info = _find_csv_header(rows)

    raw_tokens: list[str] = []
    if header_info is not None:
        header_idx, sym_col = header_info
        for row in rows[header_idx + 1 :]:
            if sym_col >= len(row):
                continue
            else:
                pass
            cell = row[sym_col].strip()
            if not cell or cell.startswith("#"):
                continue
            else:
                raw_tokens.append(cell)
    else:
        for row in rows:
            if not any(cell.strip() for cell in row):
                continue
            else:
                pass
            if len(row) == 1:
                cell = row[0].strip()
                if not cell or cell.startswith("#"):
                    continue
                else:
                    pass
                for piece in _INLINE_SPLIT_RE.split(cell):
                    tok = piece.strip()
                    if tok and not tok.startswith("#"):
                        raw_tokens.append(tok)
                    else:
                        pass
            else:
                for cell in row:
                    tok = cell.strip()
                    if tok and not tok.startswith("#"):
                        raw_tokens.append(tok)
                    else:
                        pass

    out: list[str] = []
    seen: set[str] = set()
    for tok in raw_tokens:
        cleaned = tok.strip().strip('"').strip("'").upper()
        if not cleaned or cleaned.startswith("#"):
            continue
        else:
            pass
        if ":" in cleaned:
            exchange, sym = cleaned.split(":", 1)
            exchange = exchange.strip()
            sym = sym.strip()
            if exchange in _NON_US_EXCHANGE_PREFIXES:
                continue
            else:
                pass
        else:
            sym = cleaned
        if not _TICKER_RE.match(sym):
            continue
        else:
            pass
        if sym not in seen:
            seen.add(sym)
            out.append(sym)
        else:
            pass
    return out
