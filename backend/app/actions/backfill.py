"""Zero-splice pre-2010 historical backfill for macro indices, yields, and optional local CSVs.

Strictly prepends rows strictly older than the earliest stored observation (`date < existing_min`)
after verifying >= 5 overlapping boundary observations against existing post-2010 data within
tight scale tolerances (0.3% relative for indices/ETFs, 0.15pp absolute for Treasury yields).
Existing post-2010 rows (including CNBC T+0 `US2Y` tails) are NEVER overwritten.
"""

from __future__ import annotations

import csv
import io
import math
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

from app.actions.refresh import (
    PRICE_SPLICE_TOLERANCE,
    RATE_SCALE_BREAK_THRESHOLD,
    SymbolResult,
    _safe_error,
)
from app.data import fmp, fred, store
from app.domain.bars import Bar, is_session_complete

LONG_HISTORY_START = "1990-01-01"
SPDR_HISTORY_START = "1999-01-01"
FMP_CHUNK_YEARS = 12
MIN_OVERLAP_POINTS = 5

# Verified zero-overlap FMP pre-2010 symbols (`0.000000` diff on 2010-01-04..2010-01-08).
FMP_LONG_BAR_SYMBOLS: tuple[str, ...] = ("SPX", "SPY", "DJI", "RUT", "VIX")

# 11 Select Sector SPDR ETFs (`1999+`, XLRE launched 2015-10, XLC launched 2018-06).
SPDR_LONG_BAR_SYMBOLS: tuple[str, ...] = (
    "XLK",
    "XLF",
    "XLV",
    "XLI",
    "XLY",
    "XLP",
    "XLE",
    "XLU",
    "XLB",
    "XLRE",
    "XLC",
)

# Free official FRED close-only daily indices & yields (`volume=None`, never `0`).
# `NDX` is kept intentionally OUT of `fred.MACRO_BAR_SERIES` so daily freshness SLAs stay intact.
FRED_LONG_BAR_MAP: dict[str, tuple[str, bool]] = {
    "NDX": ("NASDAQ100", False),
    "US10Y": ("DGS10", True),
    "US3M": ("DGS3MO", True),
    "US30Y": ("DGS30", True),
}

# Official FRED series in `series_points` whose `history_start` extends before 2010.
FRED_LONG_SERIES_KEYS: tuple[str, ...] = ("US2Y", "REAL10Y")

_RATE_BAR_SYMBOLS: frozenset[str] = frozenset({"US3M", "US10Y", "US30Y"})


@dataclass(frozen=True)
class BackfillReport:
    results: tuple[SymbolResult, ...]


def _parse_iso_date(raw: str) -> str | None:
    cleaned = raw.strip()
    if len(cleaned) < 10:
        return None
    else:
        pass
    cand = cleaned[:10]
    try:
        date.fromisoformat(cand)
    except ValueError:
        return None
    return cand


def _finite_float(raw: object) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    else:
        pass
    text = str(raw).strip()
    if not text or text in {".", "null", "None", "NaN", "nan"}:
        return None
    else:
        pass
    try:
        val = float(text)
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    else:
        return val


def _chunk_date_ranges(
    start_iso: str, end_iso: str, *, years: int = FMP_CHUNK_YEARS
) -> list[tuple[str, str]]:
    """Split `[start_iso, end_iso]` into <= `years`-year chunks under FMP's 5,000-row cap."""
    s_dt = date.fromisoformat(start_iso)
    e_dt = date.fromisoformat(end_iso)
    if s_dt > e_dt:
        return []
    else:
        pass
    chunks: list[tuple[str, str]] = []
    cur = s_dt
    while cur <= e_dt:
        try:
            nxt_end = date(cur.year + years, cur.month, cur.day) - timedelta(days=1)
        except ValueError:
            nxt_end = date(cur.year + years, cur.month, 28)
        chunk_end = min(e_dt, nxt_end)
        chunks.append((cur.isoformat(), chunk_end.isoformat()))
        cur = chunk_end + timedelta(days=1)
    return chunks


def _fetch_fmp_chunked(
    http: httpx.Client,
    symbol: str,
    start_iso: str,
    end_iso: str,
    *,
    limiter: fmp.TokenBucket | None = None,
) -> list[Bar]:
    by_day: dict[str, Bar] = {}
    for c_start, c_end in _chunk_date_ranges(start_iso, end_iso):
        bars = fmp.fetch_daily(http, symbol, c_start, c_end, limiter=limiter)
        for bar in bars:
            by_day[bar.date] = bar
    return [by_day[d] for d in sorted(by_day)]


def _fred_points_to_flat_bars(points: Sequence[tuple[str, float]], *, is_rate: bool) -> list[Bar]:
    """Convert FRED `(date, value)` series into close-only flat `Bar`s with `volume=None`."""
    out: list[Bar] = []
    for day, val in sorted(points, key=lambda item: item[0]):
        if not math.isfinite(val):
            continue
        else:
            pass
        if not is_rate and val <= 0.0:
            continue
        else:
            pass
        out.append(Bar(day, val, val, val, val, None))
    return out


def parse_csv_bars(csv_text: str, *, is_rate: bool = False) -> list[Bar]:
    """Parse standard OHLCV CSV (`Date,Open,High,Low,Close[,Volume]`) into sorted `Bar`s.

    Never emits `volume=0` for missing/blank volume cells (`volume=None` instead).
    """
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames:
        raise ValueError("CSV 缺少表头")
    else:
        pass
    col_map = {name.strip().lower(): name for name in reader.fieldnames if name}
    date_col = col_map.get("date")
    close_col = col_map.get("close")
    if date_col is None or close_col is None:
        raise ValueError("CSV 必须包含 Date 与 Close 列")
    else:
        pass
    open_col = col_map.get("open")
    high_col = col_map.get("high")
    low_col = col_map.get("low")
    vol_col = col_map.get("volume")

    by_day: dict[str, Bar] = {}
    for row in reader:
        day = _parse_iso_date(str(row.get(date_col) or ""))
        close_v = _finite_float(row.get(close_col))
        if day is None or close_v is None:
            continue
        else:
            pass
        if not is_rate and close_v <= 0.0:
            continue
        else:
            pass
        open_v = _finite_float(row.get(open_col)) if open_col else None
        high_v = _finite_float(row.get(high_col)) if high_col else None
        low_v = _finite_float(row.get(low_col)) if low_col else None
        o_val = open_v if open_v is not None and (is_rate or open_v > 0.0) else close_v
        h_val = high_v if high_v is not None and (is_rate or high_v > 0.0) else close_v
        l_val = low_v if low_v is not None and (is_rate or low_v > 0.0) else close_v
        h_val = max(h_val, o_val, close_v)
        l_val = min(l_val, o_val, close_v)

        vol_raw = _finite_float(row.get(vol_col)) if vol_col else None
        vol_val: float | None = vol_raw if vol_raw is not None and vol_raw > 0.0 else None
        by_day[day] = Bar(day, o_val, h_val, l_val, close_v, vol_val)

    return [by_day[d] for d in sorted(by_day)]


def backfill_bars_prepend(
    conn: sqlite3.Connection,
    symbol: str,
    fetched_bars: Sequence[Bar],
    source: str,
    fetched_at: str,
    *,
    is_rate: bool = False,
    min_overlap: int = MIN_OVERLAP_POINTS,
) -> SymbolResult:
    """Verify boundary overlap and strictly prepend bars older than `min(stored)`."""
    sym = symbol.strip().upper()
    dedup: dict[str, Bar] = {}
    for bar in fetched_bars:
        if not math.isfinite(bar.close):
            continue
        else:
            pass
        if not is_rate and bar.close <= 0.0:
            continue
        else:
            pass
        dedup[bar.date] = bar
    clean = [dedup[d] for d in sorted(dedup)]
    if not clean:
        return SymbolResult(sym, "failed", 0, "回补源未返回有效日线数据")
    else:
        pass

    stored_list = store.get_bars(conn, sym)
    stored = {b.date: b for b in stored_list}
    if not stored:
        if not store.instrument_exists(conn, sym):
            return SymbolResult(sym, "failed", 0, f"库内不存在标的 {sym}（拒绝写入未知标的）")
        else:
            pass
        store.upsert_bars(conn, sym, clean, source, fetched_at)
        store.bump_generation(conn)
        conn.commit()
        return SymbolResult(sym, "updated", len(clean), f"{clean[0].date}..{clean[-1].date}")
    else:
        pass

    existing_min = min(stored)
    if clean[0].date >= existing_min:
        return SymbolResult(sym, "unchanged", 0, f"已覆盖至 {existing_min}")
    else:
        pass

    overlaps = [(stored[b.date].close, b.close) for b in clean if b.date in stored]
    if len(overlaps) < min_overlap:
        return SymbolResult(
            sym,
            "failed",
            0,
            f"重叠校验样本不足（仅 {len(overlaps)} 天，要求 ≥ {min_overlap} 天），已拒绝写入",
        )
    else:
        pass

    if is_rate:
        worst_abs = max(abs(old - new) for old, new in overlaps)
        if worst_abs > RATE_SCALE_BREAK_THRESHOLD:
            return SymbolResult(
                sym,
                "failed",
                0,
                f"利率重叠偏差 {worst_abs:.4f} 超过容差 "
                f"{RATE_SCALE_BREAK_THRESHOLD:.2f}，已拒绝拼接",
            )
        else:
            pass
    else:
        rel_diffs = [abs(old - new) / abs(old) for old, new in overlaps if abs(old) > 0.0]
        if len(rel_diffs) < min_overlap:
            return SymbolResult(sym, "failed", 0, "有效正收盘价重叠天数不足，已拒绝拼接")
        else:
            pass
        worst_rel = max(rel_diffs)
        if worst_rel > PRICE_SPLICE_TOLERANCE:
            return SymbolResult(
                sym,
                "failed",
                0,
                f"价格重叠偏差 {worst_rel:.2%} 超过容差 {PRICE_SPLICE_TOLERANCE:.2%}，已拒绝拼接",
            )
        else:
            pass

    to_insert = [b for b in clean if b.date < existing_min]
    if not to_insert:
        return SymbolResult(sym, "unchanged", 0, f"已覆盖至 {existing_min}")
    else:
        pass

    store.upsert_bars(conn, sym, to_insert, source, fetched_at)
    store.bump_generation(conn)
    conn.commit()
    return SymbolResult(
        sym,
        "updated",
        len(to_insert),
        f"前置补齐 {to_insert[0].date}..{to_insert[-1].date}（原起点 {existing_min}）",
    )


def backfill_series_prepend(
    conn: sqlite3.Connection,
    key: str,
    fetched_points: Sequence[tuple[str, float]],
    source: str,
    fetched_at: str,
    *,
    min_overlap: int = MIN_OVERLAP_POINTS,
) -> SymbolResult:
    """Verify boundary overlap and strictly prepend `series_points` older than `min(stored)`."""
    dedup = {d: v for d, v in fetched_points if math.isfinite(v)}
    clean = [(d, dedup[d]) for d in sorted(dedup)]
    if not clean:
        return SymbolResult(key, "failed", 0, "回补源未返回有效序列点")
    else:
        pass

    stored_list = store.get_series(conn, key)
    stored = dict(stored_list)
    if not stored:
        store.upsert_series(conn, key, clean, source, fetched_at)
        store.bump_generation(conn)
        conn.commit()
        return SymbolResult(key, "updated", len(clean), f"{clean[0][0]}..{clean[-1][0]}")
    else:
        pass

    existing_min = min(stored)
    if clean[0][0] >= existing_min:
        return SymbolResult(key, "unchanged", 0, f"已覆盖至 {existing_min}")
    else:
        pass

    overlaps = [(stored[d], v) for d, v in clean if d in stored]
    if len(overlaps) < min_overlap:
        return SymbolResult(
            key,
            "failed",
            0,
            f"序列重叠样本不足（仅 {len(overlaps)} 天，要求 ≥ {min_overlap} 天），已拒绝写入",
        )
    else:
        pass

    worst_abs = max(abs(old - new) for old, new in overlaps)
    if worst_abs > RATE_SCALE_BREAK_THRESHOLD:
        return SymbolResult(
            key,
            "failed",
            0,
            f"序列重叠偏差 {worst_abs:.4f} 超过容差 {RATE_SCALE_BREAK_THRESHOLD:.2f}，已拒绝拼接",
        )
    else:
        pass

    to_insert = [(d, v) for d, v in clean if d < existing_min]
    if not to_insert:
        return SymbolResult(key, "unchanged", 0, f"已覆盖至 {existing_min}")
    else:
        pass

    store.upsert_series(conn, key, to_insert, source, fetched_at)
    store.bump_generation(conn)
    conn.commit()
    return SymbolResult(
        key,
        "updated",
        len(to_insert),
        f"前置补齐 {to_insert[0][0]}..{to_insert[-1][0]}（原起点 {existing_min}）",
    )


def backfill_csv_dir(
    conn: sqlite3.Connection,
    csv_dir: Path,
    now: datetime,
    *,
    symbols: Iterable[str] | None = None,
) -> list[SymbolResult]:
    """Read-only CSV directory prepend import (`<SYMBOL>.csv`) with strict overlap guard."""
    if not csv_dir.is_dir():
        return [SymbolResult("CSV_DIR", "failed", 0, f"目录不存在：{csv_dir}")]
    else:
        pass
    allow = {s.strip().upper() for s in symbols if s.strip()} if symbols is not None else None
    fetched_at = now.isoformat(timespec="seconds")
    results: list[SymbolResult] = []
    for path in sorted(csv_dir.glob("*.csv")):
        sym = path.stem.strip().upper()
        if allow is not None and sym not in allow:
            continue
        else:
            pass
        try:
            text = path.read_text(encoding="utf-8")
            bars = parse_csv_bars(text, is_rate=sym in _RATE_BAR_SYMBOLS)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            results.append(SymbolResult(sym, "failed", 0, f"CSV 解析失败：{_safe_error(exc)}"))
            continue
        results.append(
            backfill_bars_prepend(
                conn,
                sym,
                bars,
                "csv_backfill",
                fetched_at,
                is_rate=sym in _RATE_BAR_SYMBOLS,
            )
        )
    return results


def backfill_spdr_long_history(
    conn: sqlite3.Connection,
    now: datetime,
    fmp_http: httpx.Client,
    *,
    start: str = SPDR_HISTORY_START,
    symbols: Iterable[str] | None = None,
    fmp_limiter: fmp.TokenBucket | None = None,
) -> list[SymbolResult]:
    """Idempotently prepend 1999+ history for the 11 SPDR sector ETFs with strict overlap guard."""
    fetched_at = now.isoformat(timespec="seconds")
    allow = {s.strip().upper() for s in symbols if s.strip()} if symbols is not None else None
    results: list[SymbolResult] = []
    for sym in SPDR_LONG_BAR_SYMBOLS:
        if allow is not None and sym not in allow:
            continue
        else:
            pass
        stored = store.get_bars(conn, sym)
        if stored and stored[0].date <= start:
            results.append(SymbolResult(sym, "unchanged", 0, f"已覆盖至 {stored[0].date}"))
            continue
        else:
            pass
        end_window = (
            (date.fromisoformat(stored[0].date) + timedelta(days=30)).isoformat()
            if stored
            else now.date().isoformat()
        )
        try:
            bars = _fetch_fmp_chunked(fmp_http, sym, start, end_window, limiter=fmp_limiter)
        except (httpx.HTTPError, ValueError) as exc:
            results.append(SymbolResult(sym, "failed", 0, f"FMP SPDR 回补失败：{_safe_error(exc)}"))
            continue
        if not stored:
            bars = [b for b in bars if is_session_complete(b.date, now)]
        else:
            pass
        results.append(backfill_bars_prepend(conn, sym, bars, "fmp", fetched_at, is_rate=False))
    return results


def backfill_macro_long_history(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    fmp_http: httpx.Client | None = None,
    fred_http: httpx.Client | None = None,
    start: str = LONG_HISTORY_START,
    symbols: Iterable[str] | None = None,
    csv_dir: Path | None = None,
    fmp_limiter: fmp.TokenBucket | None = None,
    include_spdr: bool = False,
    spdr_start: str = SPDR_HISTORY_START,
) -> BackfillReport:
    """Idempotently prepend verified pre-2010 macro/index history from FMP, FRED, and CSV."""
    fetched_at = now.isoformat(timespec="seconds")
    allow = {s.strip().upper() for s in symbols if s.strip()} if symbols is not None else None
    results: list[SymbolResult] = []

    if fmp_http is not None:
        for sym in FMP_LONG_BAR_SYMBOLS:
            if allow is not None and sym not in allow:
                continue
            else:
                pass
            stored = store.get_bars(conn, sym)
            if stored and stored[0].date <= start:
                results.append(SymbolResult(sym, "unchanged", 0, f"已覆盖至 {stored[0].date}"))
                continue
            else:
                pass
            end_window = (
                (date.fromisoformat(stored[0].date) + timedelta(days=30)).isoformat()
                if stored
                else now.date().isoformat()
            )
            try:
                bars = _fetch_fmp_chunked(fmp_http, sym, start, end_window, limiter=fmp_limiter)
            except (httpx.HTTPError, ValueError) as exc:
                results.append(SymbolResult(sym, "failed", 0, f"FMP 回补失败：{_safe_error(exc)}"))
                continue
            if not stored:
                bars = [b for b in bars if is_session_complete(b.date, now)]
            else:
                pass
            results.append(backfill_bars_prepend(conn, sym, bars, "fmp", fetched_at, is_rate=False))
    else:
        pass

    if fred_http is not None:
        for sym, (fred_id, is_rate) in FRED_LONG_BAR_MAP.items():
            if allow is not None and sym not in allow:
                continue
            else:
                pass
            stored = store.get_bars(conn, sym)
            if stored and stored[0].date <= start:
                results.append(SymbolResult(sym, "unchanged", 0, f"已覆盖至 {stored[0].date}"))
                continue
            else:
                pass
            end_window = (
                (date.fromisoformat(stored[0].date) + timedelta(days=30)).isoformat()
                if stored
                else now.date().isoformat()
            )
            try:
                pts = fred.fetch_series(fred_http, fred_id, start, end=end_window)
            except (httpx.HTTPError, ValueError) as exc:
                results.append(SymbolResult(sym, "failed", 0, f"FRED 回补失败：{_safe_error(exc)}"))
                continue
            bars = _fred_points_to_flat_bars(pts, is_rate=is_rate)
            if not stored:
                bars = [b for b in bars if is_session_complete(b.date, now)]
            else:
                pass
            results.append(
                backfill_bars_prepend(conn, sym, bars, "fred", fetched_at, is_rate=is_rate)
            )

        for key in FRED_LONG_SERIES_KEYS:
            if allow is not None and key not in allow:
                continue
            else:
                pass
            spec = fred.SPECS[key]
            stored_pts = store.get_series(conn, key)
            target_start = spec.history_start
            if stored_pts and stored_pts[0][0] <= target_start:
                results.append(SymbolResult(key, "unchanged", 0, f"已覆盖至 {stored_pts[0][0]}"))
                continue
            else:
                pass
            end_window = (
                (date.fromisoformat(stored_pts[0][0]) + timedelta(days=30)).isoformat()
                if stored_pts
                else now.date().isoformat()
            )
            try:
                pts = fred.fetch_series(fred_http, spec.fred_id, target_start, end=end_window)
            except (httpx.HTTPError, ValueError) as exc:
                results.append(
                    SymbolResult(key, "failed", 0, f"FRED 序列回补失败：{_safe_error(exc)}")
                )
                continue
            results.append(backfill_series_prepend(conn, key, pts, "fred", fetched_at))
    else:
        pass

    if fmp_http is not None and include_spdr:
        results.extend(
            backfill_spdr_long_history(
                conn,
                now,
                fmp_http,
                start=spdr_start,
                symbols=allow,
                fmp_limiter=fmp_limiter,
            )
        )
    else:
        pass

    if csv_dir is not None:
        results.extend(backfill_csv_dir(conn, csv_dir, now, symbols=allow))
    else:
        pass

    return BackfillReport(results=tuple(results))
