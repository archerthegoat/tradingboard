"""All database access. SQL stays within the SQLite dialect that D1 also accepts."""

from __future__ import annotations

import bisect
import hashlib
import importlib
import json
import math
import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import starmap
from typing import TYPE_CHECKING, Any

from app.domain.bars import Bar
from app.domain.edgar_facts import FinancialFact

if TYPE_CHECKING:
    from app.domain import series_core as ev
    from app.domain import strategy_spec as sp
    from app.domain import strategy_validation as sv
    from app.domain import verify_core
else:

    class _LazyModule:
        """Defer heavy domain module imports until first store call that needs them."""

        __slots__ = ("_mod_name", "_mod")

        def __init__(self, mod_name: str) -> None:
            self._mod_name = mod_name
            self._mod: Any = None

        def __getattr__(self, attr: str) -> Any:
            mod = self._mod
            if mod is None:
                mod = importlib.import_module(self._mod_name)
                self._mod = mod
            else:
                pass
            return getattr(mod, attr)

    ev: Any = _LazyModule("app.domain.series_core")
    sp: Any = _LazyModule("app.domain.strategy_spec")
    sv: Any = _LazyModule("app.domain.strategy_validation")
    verify_core: Any = _LazyModule("app.domain.verify_core")

_DEFAULT_STRATEGY_PROTOCOL_VERSION = "strategy-proto-v1.2"
_DEFAULT_FINAL_OOS_START = "2022-12-01"


def upsert_instrument(conn: sqlite3.Connection, symbol: str, kind: str, name: str | None) -> None:
    conn.execute(
        "INSERT INTO instruments (symbol, name, kind) VALUES (?, ?, ?) "
        "ON CONFLICT (symbol) DO UPDATE SET "
        "name = COALESCE(excluded.name, name), kind = excluded.kind",
        (symbol, name, kind),
    )


def upsert_bars(
    conn: sqlite3.Connection, symbol: str, bars: Iterable[Bar], source: str, fetched_at: str
) -> int:
    rows = [
        (symbol, b.date, b.open, b.high, b.low, b.close, b.volume, source, fetched_at) for b in bars
    ]
    conn.executemany(
        "INSERT INTO daily_bars (symbol, date, open, high, low, close, volume, source, fetched_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (symbol, date) DO UPDATE SET open = excluded.open, high = excluded.high, "
        "low = excluded.low, close = excluded.close, volume = excluded.volume, "
        "source = excluded.source, fetched_at = excluded.fetched_at",
        rows,
    )
    return len(rows)


def replace_bars(
    conn: sqlite3.Connection, symbol: str, bars: Iterable[Bar], source: str, fetched_at: str
) -> int:
    conn.execute("DELETE FROM daily_bars WHERE symbol = ?", (symbol,))
    return upsert_bars(conn, symbol, bars, source, fetched_at)


def replace_bars_from(
    conn: sqlite3.Connection,
    symbol: str,
    start_date: str,
    bars: Iterable[Bar],
    source: str,
    fetched_at: str,
) -> int:
    """Atomically replace `daily_bars` for `symbol` on/after `start_date`, preserving older rows."""
    conn.execute("DELETE FROM daily_bars WHERE symbol = ? AND date >= ?", (symbol, start_date))
    return upsert_bars(conn, symbol, bars, source, fetched_at)


def full_history_at(conn: sqlite3.Connection, symbol: str) -> str | None:
    row = conn.execute(
        "SELECT full_history_at FROM instruments WHERE symbol = ?", (symbol,)
    ).fetchone()
    return row[0] if row else None


def mark_full_history(conn: sqlite3.Connection, symbol: str, at: str) -> None:
    conn.execute("UPDATE instruments SET full_history_at = ? WHERE symbol = ?", (at, symbol))


def instrument_exists(conn: sqlite3.Connection, symbol: str) -> bool:
    row = conn.execute("SELECT 1 FROM instruments WHERE symbol = ?", (symbol,)).fetchone()
    return row is not None


def instrument_name(conn: sqlite3.Connection, symbol: str) -> str | None:
    row = conn.execute("SELECT name FROM instruments WHERE symbol = ?", (symbol,)).fetchone()
    return row[0] if row else None


def get_bars(
    conn: sqlite3.Connection,
    symbol: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[Bar]:
    """Return `daily_bars` for `symbol` ordered ascending, with optional SQL date pushdown."""
    cur = conn.cursor()
    cur.row_factory = None
    try:
        if start_date is not None and end_date is not None:
            rows = cur.execute(
                "SELECT date, open, high, low, close, volume FROM daily_bars "
                "WHERE symbol = ? AND date >= ? AND date <= ? ORDER BY date",
                (symbol, start_date, end_date),
            ).fetchall()
        elif start_date is not None:
            rows = cur.execute(
                "SELECT date, open, high, low, close, volume FROM daily_bars "
                "WHERE symbol = ? AND date >= ? ORDER BY date",
                (symbol, start_date),
            ).fetchall()
        elif end_date is not None:
            rows = cur.execute(
                "SELECT date, open, high, low, close, volume FROM daily_bars "
                "WHERE symbol = ? AND date <= ? ORDER BY date",
                (symbol, end_date),
            ).fetchall()
        else:
            rows = cur.execute(
                "SELECT date, open, high, low, close, volume FROM daily_bars "
                "WHERE symbol = ? ORDER BY date",
                (symbol,),
            ).fetchall()
    finally:
        cur.close()
    return [Bar(r[0], r[1], r[2], r[3], r[4], r[5]) for r in rows]


def get_closes(conn: sqlite3.Connection, symbol: str) -> list[tuple[str, float]]:
    """Return ascending `(date, close)` tuples for `symbol` without allocating `Bar` objects."""
    cur = conn.cursor()
    cur.row_factory = None
    try:
        rows = cur.execute(
            "SELECT date, close FROM daily_bars WHERE symbol = ? ORDER BY date",
            (symbol,),
        ).fetchall()
    finally:
        cur.close()
    return [(r[0], r[1]) for r in rows]


def batch_closes(
    conn: sqlite3.Connection, symbols: Sequence[str]
) -> dict[str, list[tuple[str, float]]]:
    """Batch-load ascending `(date, close)` tuples for `symbols` in chunked queries."""
    unique = list(dict.fromkeys(symbols))
    out: dict[str, list[tuple[str, float]]] = {s: [] for s in unique}
    if not unique:
        return out
    else:
        pass
    cur = conn.cursor()
    cur.row_factory = None
    try:
        chunk_size = 200
        for idx in range(0, len(unique), chunk_size):
            chunk = unique[idx : idx + chunk_size]
            ph = ",".join("?" for _ in chunk)
            rows = cur.execute(
                f"SELECT symbol, date, close FROM daily_bars "
                f"WHERE symbol IN ({ph}) ORDER BY symbol, date",
                chunk,
            ).fetchall()
            for r in rows:
                out[r[0]].append((r[1], r[2]))
    finally:
        cur.close()
    return out


_RECENT_BARS_IN_CHUNK = 450


def recent_bars(
    conn: sqlite3.Connection, symbols: list[str], limit: int = 260, as_of: str | None = None
) -> dict[str, list[Bar]]:
    """The last `limit` bars on or before `as_of` (all dates when None) for every symbol, oldest
    first. Uses indexed chunked batch range scans on `(symbol, date)` PK (cutting 501 per-symbol
    queries down to 1-2 queries) with exact per-symbol fallback only for short/gapped histories.
    Symbols without bars map to an empty list."""
    out: dict[str, list[Bar]] = {symbol: [] for symbol in symbols}
    if not symbols or limit <= 0:
        return out
    else:
        pass
    unique = list(dict.fromkeys(symbols))
    cur = conn.cursor()
    cur.row_factory = None
    try:
        if len(unique) == 1:
            sym = unique[0]
            if as_of is None:
                rows = cur.execute(
                    "SELECT date, open, high, low, close, volume FROM daily_bars "
                    "WHERE symbol = ? ORDER BY date DESC LIMIT ?",
                    (sym, limit),
                ).fetchall()
            else:
                rows = cur.execute(
                    "SELECT date, open, high, low, close, volume FROM daily_bars "
                    "WHERE symbol = ? AND date <= ? ORDER BY date DESC LIMIT ?",
                    (sym, as_of, limit),
                ).fetchall()
            if rows:
                out[sym] = list(starmap(Bar, reversed(rows)))
            else:
                pass
            return out
        else:
            pass

        # Resolve tight lower date bound via a single PK right-edge seek.
        # Always probe SPY first (even when SPY is not in `unique`) so a missing/short
        # `unique[0]` symbol NEVER triggers an unbounded full-history scan over all symbols.
        min_date: str | None = None
        probe_syms: list[str] = ["SPY"] if "SPY" not in out else ["SPY"]
        for cand in unique[:10]:
            if cand != "SPY":
                probe_syms.append(cand)
            else:
                pass
        for ref_sym in probe_syms:
            if as_of is None:
                ref_row = cur.execute(
                    "SELECT date FROM daily_bars WHERE symbol = ? "
                    "ORDER BY date DESC LIMIT 1 OFFSET ?",
                    (ref_sym, limit - 1),
                ).fetchone()
            else:
                ref_row = cur.execute(
                    "SELECT date FROM daily_bars WHERE symbol = ? AND date <= ? "
                    "ORDER BY date DESC LIMIT 1 OFFSET ?",
                    (ref_sym, as_of, limit - 1),
                ).fetchone()
            if ref_row is not None:
                min_date = str(ref_row[0])
                break
            else:
                pass

        # Chunked indexed range scan in exact `(symbol, date)` PK order (no temp B-tree).
        for chunk_start in range(0, len(unique), _RECENT_BARS_IN_CHUNK):
            chunk = unique[chunk_start : chunk_start + _RECENT_BARS_IN_CHUNK]
            placeholders = ",".join("?" * len(chunk))
            if min_date is not None and as_of is not None:
                batch_sql = (
                    "SELECT symbol, date, open, high, low, close, volume FROM daily_bars "
                    f"WHERE symbol IN ({placeholders}) AND date >= ? AND date <= ? "
                    "ORDER BY symbol ASC, date ASC"
                )
                params: list[Any] = [*chunk, min_date, as_of]
            elif min_date is not None:
                batch_sql = (
                    "SELECT symbol, date, open, high, low, close, volume FROM daily_bars "
                    f"WHERE symbol IN ({placeholders}) AND date >= ? "
                    "ORDER BY symbol ASC, date ASC"
                )
                params = [*chunk, min_date]
            elif as_of is not None:
                batch_sql = (
                    "SELECT symbol, date, open, high, low, close, volume FROM daily_bars "
                    f"WHERE symbol IN ({placeholders}) AND date <= ? "
                    "ORDER BY symbol ASC, date ASC"
                )
                params = [*chunk, as_of]
            else:
                batch_sql = (
                    "SELECT symbol, date, open, high, low, close, volume FROM daily_bars "
                    f"WHERE symbol IN ({placeholders}) "
                    "ORDER BY symbol ASC, date ASC"
                )
                params = list(chunk)

            rows_chunk = cur.execute(batch_sql, params).fetchall()
            n_rows = len(rows_chunk)
            idx = 0
            while idx < n_rows:
                sym = rows_chunk[idx][0]
                end = idx + 1
                while end < n_rows and rows_chunk[end][0] == sym:
                    end += 1
                slice_start = end - limit if (end - idx) > limit else idx
                out[sym] = [
                    Bar(r[1], r[2], r[3], r[4], r[5], r[6]) for r in rows_chunk[slice_start:end]
                ]
                idx = end

        # Only if a lower-bound `min_date` was used, backfill any symbol with `< limit` bars
        # that actually has rows prior to `min_date` (halted, delisted, or gapped symbols).
        if min_date is not None:
            short_syms = [s for s in unique if len(out[s]) < limit]
            if short_syms:
                need_backfill: list[str] = []
                for chunk_start in range(0, len(short_syms), _RECENT_BARS_IN_CHUNK):
                    s_chunk = short_syms[chunk_start : chunk_start + _RECENT_BARS_IN_CHUNK]
                    s_ph = ",".join("?" * len(s_chunk))
                    older_rows = cur.execute(
                        f"SELECT DISTINCT symbol FROM daily_bars "
                        f"WHERE symbol IN ({s_ph}) AND date < ?",
                        (*s_chunk, min_date),
                    ).fetchall()
                    need_backfill.extend(str(r[0]) for r in older_rows)
                if need_backfill:
                    if as_of is None:
                        fb_sql = (
                            "SELECT date, open, high, low, close, volume FROM daily_bars "
                            "WHERE symbol = ? ORDER BY date DESC LIMIT ?"
                        )
                        for sym in need_backfill:
                            fb_rows = cur.execute(fb_sql, (sym, limit)).fetchall()
                            if fb_rows:
                                out[sym] = list(starmap(Bar, reversed(fb_rows)))
                            else:
                                pass
                    else:
                        fb_sql = (
                            "SELECT date, open, high, low, close, volume FROM daily_bars "
                            "WHERE symbol = ? AND date <= ? ORDER BY date DESC LIMIT ?"
                        )
                        for sym in need_backfill:
                            fb_rows = cur.execute(fb_sql, (sym, as_of, limit)).fetchall()
                            if fb_rows:
                                out[sym] = list(starmap(Bar, reversed(fb_rows)))
                            else:
                                pass
                else:
                    pass
            else:
                pass
        else:
            pass
    finally:
        cur.close()
    return out


def has_bars(conn: sqlite3.Connection, symbol: str) -> bool:
    row = conn.execute("SELECT 1 FROM daily_bars WHERE symbol = ? LIMIT 1", (symbol,)).fetchone()
    return row is not None


def last_closes(conn: sqlite3.Connection, symbol: str, n: int = 2) -> list[tuple[str, float]]:
    cur = conn.cursor()
    cur.row_factory = None
    try:
        rows = cur.execute(
            "SELECT date, close FROM daily_bars WHERE symbol = ? ORDER BY date DESC LIMIT ?",
            (symbol, n),
        ).fetchall()
    finally:
        cur.close()
    return [(r[0], r[1]) for r in rows]


def recent_closes(conn: sqlite3.Connection, symbols: list[str], n: int) -> dict[str, list[float]]:
    """Newest-first closes, at most `n` each. Direct primary-key seeks on a tuple cursor."""
    if not symbols or n <= 0:
        return {}
    else:
        pass
    sql = "SELECT close FROM daily_bars WHERE symbol = ? ORDER BY date DESC LIMIT ?"
    out: dict[str, list[float]] = {}
    cur = conn.cursor()
    cur.row_factory = None
    try:
        for symbol in dict.fromkeys(symbols):
            rows = cur.execute(sql, (symbol, n)).fetchall()
            if rows:
                out[symbol] = [row[0] for row in rows]
            else:
                pass
    finally:
        cur.close()
    return out


def last_source(conn: sqlite3.Connection, symbol: str) -> str | None:
    row = conn.execute(
        "SELECT source FROM daily_bars WHERE symbol = ? ORDER BY date DESC LIMIT 1", (symbol,)
    ).fetchone()
    return row[0] if row else None


def has_non_yahoo_bars(conn: sqlite3.Connection, symbol: str) -> bool:
    """True when `symbol` still has any stored bar whose source is not `'yahoo'`."""
    row = conn.execute(
        "SELECT 1 FROM daily_bars WHERE symbol = ? AND source != 'yahoo' LIMIT 1",
        (symbol,),
    ).fetchone()
    return row is not None


def instrument(conn: sqlite3.Connection, symbol: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT symbol, name, kind FROM instruments WHERE symbol = ?", (symbol,)
    ).fetchone()


def upsert_series(
    conn: sqlite3.Connection,
    series: str,
    points: Iterable[tuple[str, float]],
    source: str,
    fetched_at: str,
) -> int:
    rows = [(series, d, v, source, fetched_at) for d, v in points]
    conn.executemany(
        "INSERT INTO series_points (series, date, value, source, fetched_at) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT (series, date) DO UPDATE SET value = excluded.value, "
        "source = excluded.source, fetched_at = excluded.fetched_at",
        rows,
    )
    return len(rows)


def replace_series_from(
    conn: sqlite3.Connection,
    series: str,
    start_date: str,
    points: Iterable[tuple[str, float]],
    source: str,
    fetched_at: str,
) -> int:
    """Atomically replace `series_points` on/after `start_date`, preserving older history."""
    conn.execute("DELETE FROM series_points WHERE series = ? AND date >= ?", (series, start_date))
    return upsert_series(conn, series, points, source, fetched_at)


def get_series(conn: sqlite3.Connection, series: str) -> list[tuple[str, float]]:
    rows = conn.execute(
        "SELECT date, value FROM series_points WHERE series = ? ORDER BY date", (series,)
    )
    return [(r[0], r[1]) for r in rows]


def ensure_instrument(conn: sqlite3.Connection, symbol: str, kind: str, name: str | None) -> None:
    """Register without touching an existing row (a holding may already be listed as an ETF)."""
    conn.execute(
        "INSERT INTO instruments (symbol, name, kind) VALUES (?, ?, ?) "
        "ON CONFLICT (symbol) DO NOTHING",
        (symbol, name, kind),
    )


def replace_holdings(
    conn: sqlite3.Connection, etf: str, holdings: Iterable, fetched_at: str
) -> None:
    conn.execute("DELETE FROM etf_holdings WHERE etf = ?", (etf,))
    conn.executemany(
        "INSERT INTO etf_holdings (etf, asset, name, weight, as_of, fetched_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [(etf, h.asset, h.name, h.weight, h.as_of, fetched_at) for h in holdings],
    )


def get_holdings(conn: sqlite3.Connection, etf: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT asset, name, weight, as_of FROM etf_holdings WHERE etf = ? ORDER BY weight DESC",
        (etf,),
    ).fetchall()


def holdings_fetched_at(conn: sqlite3.Connection, etf: str) -> str | None:
    row = conn.execute("SELECT MAX(fetched_at) FROM etf_holdings WHERE etf = ?", (etf,)).fetchone()
    return row[0]


def holding_assets(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT DISTINCT asset FROM etf_holdings ORDER BY asset")
    return [r[0] for r in rows]


def list_holding_etfs(conn: sqlite3.Connection) -> list[tuple[str, int, str | None, str | None]]:
    """Public ETFs with stored constituent snapshots: `(etf, count, as_of, fetched_at)`."""
    rows = conn.execute(
        "SELECT etf, COUNT(*), MAX(as_of), MAX(fetched_at) "
        "FROM etf_holdings GROUP BY etf ORDER BY etf"
    ).fetchall()
    return [(str(r[0]), int(r[1]), r[2], r[3]) for r in rows]


def upsert_flow(conn: sqlite3.Connection, symbol: str, flow, fetched_at: str) -> None:
    conn.execute(
        "INSERT INTO flow_snapshots (symbol, date, large_in, large_out, medium_in, medium_out, "
        "small_in, small_out, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (symbol, date) DO UPDATE SET large_in = excluded.large_in, "
        "large_out = excluded.large_out, medium_in = excluded.medium_in, "
        "medium_out = excluded.medium_out, small_in = excluded.small_in, "
        "small_out = excluded.small_out, fetched_at = excluded.fetched_at",
        (
            symbol,
            flow.date,
            flow.large_in,
            flow.large_out,
            flow.medium_in,
            flow.medium_out,
            flow.small_in,
            flow.small_out,
            fetched_at,
        ),
    )


def large_net_flows(conn: sqlite3.Connection, symbol: str) -> list[tuple[str, float]]:
    rows = conn.execute(
        "SELECT date, large_in - large_out FROM flow_snapshots WHERE symbol = ? ORDER BY date",
        (symbol,),
    )
    return [(r[0], r[1]) for r in rows]


def recent_flow_snapshots(
    conn: sqlite3.Connection, symbol: str, limit: int = 20
) -> list[tuple[str, float, float, float, float, float, float]]:
    """Last `limit` stored Longbridge flow snapshots for `symbol`, oldest first."""
    if limit <= 0:
        return []
    else:
        pass
    rows = conn.execute(
        "SELECT date, large_in, large_out, medium_in, medium_out, small_in, small_out "
        "FROM flow_snapshots WHERE symbol = ? ORDER BY date DESC LIMIT ?",
        (symbol, limit),
    ).fetchall()
    rows.reverse()
    return [
        (
            str(r[0]),
            float(r[1]),
            float(r[2]),
            float(r[3]),
            float(r[4]),
            float(r[5]),
            float(r[6]),
        )
        for r in rows
    ]


def flow_symbols_on_date(conn: sqlite3.Connection, day: str) -> set[str]:
    rows = conn.execute("SELECT symbol FROM flow_snapshots WHERE date = ?", (day,))
    return {r[0] for r in rows}


def put_fundamental(
    conn: sqlite3.Connection, symbol: str, kind: str, rows: list[dict], fetched_at: str
) -> None:
    conn.execute(
        "INSERT INTO fundamentals (symbol, kind, payload, fetched_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (symbol, kind) DO UPDATE SET payload = excluded.payload, "
        "fetched_at = excluded.fetched_at",
        (symbol, kind, json.dumps(rows), fetched_at),
    )


def replace_fundamentals(
    conn: sqlite3.Connection, symbol: str, fetched: dict[str, list[dict]], fetched_at: str
) -> None:
    conn.execute("DELETE FROM fundamentals WHERE symbol = ?", (symbol,))
    for kind, rows in fetched.items():
        put_fundamental(conn, symbol, kind, rows, fetched_at)


def get_fundamentals(conn: sqlite3.Connection, symbol: str) -> dict[str, list[dict]]:
    rows = conn.execute(
        "SELECT kind, payload FROM fundamentals WHERE symbol = ?", (symbol,)
    ).fetchall()
    return {r["kind"]: json.loads(r["payload"]) for r in rows}


def list_fundamentals_for_symbols(
    conn: sqlite3.Connection, symbols: list[str]
) -> dict[str, dict[str, list[dict]]]:
    """Batch read-only loader of `fundamentals` payloads for `symbols`."""
    if not symbols:
        return {}
    else:
        pass
    out: dict[str, dict[str, list[dict]]] = {}
    chunk_size = 90
    for idx in range(0, len(symbols), chunk_size):
        chunk = symbols[idx : idx + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        try:
            rows = conn.execute(
                f"SELECT symbol, kind, payload FROM fundamentals WHERE symbol IN ({placeholders})",
                chunk,
            ).fetchall()
        except sqlite3.OperationalError:
            return out
        for row in rows:
            try:
                parsed = json.loads(row["payload"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(parsed, list):
                out.setdefault(str(row["symbol"]), {})[str(row["kind"])] = parsed
            else:
                pass
    return out


def fundamentals_fetched_at(conn: sqlite3.Connection, symbol: str) -> str | None:
    row = conn.execute(
        "SELECT MIN(fetched_at) FROM fundamentals WHERE symbol = ?", (symbol,)
    ).fetchone()
    return row[0]


def upsert_estimate_snapshots(
    conn: sqlite3.Connection,
    symbol: str,
    snapshot_date: str,
    estimates: Iterable[dict],
    fetched_at: str,
    *,
    source: str = "fmp",
) -> int:
    """Append/update point-in-time consensus snapshots for 30/90-day EPS revision tracking."""
    rows: list[tuple[str, str, str, float | None, float | None, int | None, str, str]] = []
    for item in estimates:
        fy_raw = item.get("date")
        if not isinstance(fy_raw, str) or len(fy_raw) < 10:
            continue
        else:
            pass
        fy_end = fy_raw[:10]
        eps = item.get("epsAvg")
        rev = item.get("revenueAvg")
        analysts = item.get("numAnalystsEps")
        eps_val = (
            float(eps)
            if isinstance(eps, (int, float))
            and not isinstance(eps, bool)
            and math.isfinite(float(eps))
            else None
        )
        rev_val = (
            float(rev)
            if isinstance(rev, (int, float))
            and not isinstance(rev, bool)
            and math.isfinite(float(rev))
            else None
        )
        cnt_val = (
            int(analysts)
            if isinstance(analysts, (int, float)) and not isinstance(analysts, bool)
            else None
        )
        rows.append((symbol, fy_end, snapshot_date, eps_val, rev_val, cnt_val, source, fetched_at))
    if not rows:
        return 0
    else:
        pass
    conn.executemany(
        "INSERT INTO estimate_snapshots "
        "(symbol, fiscal_year_end, snapshot_date, eps_avg, revenue_avg, "
        "num_analysts_eps, source, fetched_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (symbol, fiscal_year_end, snapshot_date) DO UPDATE SET "
        "eps_avg = excluded.eps_avg, "
        "revenue_avg = COALESCE(excluded.revenue_avg, estimate_snapshots.revenue_avg), "
        "num_analysts_eps = COALESCE("
        "excluded.num_analysts_eps, estimate_snapshots.num_analysts_eps), "
        "source = excluded.source, fetched_at = excluded.fetched_at",
        rows,
    )
    return len(rows)


def upsert_estimate_snapshot_rows(
    conn: sqlite3.Connection,
    symbol: str,
    snapshots: Iterable,
    fetched_at: str,
    *,
    source: str = "yahoo",
) -> int:
    """Persist multi-date estimate snapshots (e.g. Yahoo `earningsTrend` 0/7/30/60/90d points)."""
    rows: list[tuple[str, str, str, float | None, float | None, int | None, str, str]] = []
    for snap in snapshots:
        rows.append(
            (
                symbol,
                str(snap.fiscal_year_end)[:10],
                str(snap.snapshot_date)[:10],
                snap.eps_avg,
                snap.revenue_avg,
                snap.num_analysts_eps,
                source,
                fetched_at,
            )
        )
    if not rows:
        return 0
    else:
        pass
    conn.executemany(
        "INSERT INTO estimate_snapshots "
        "(symbol, fiscal_year_end, snapshot_date, eps_avg, revenue_avg, "
        "num_analysts_eps, source, fetched_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (symbol, fiscal_year_end, snapshot_date) DO UPDATE SET "
        "eps_avg = excluded.eps_avg, "
        "revenue_avg = COALESCE(excluded.revenue_avg, estimate_snapshots.revenue_avg), "
        "num_analysts_eps = COALESCE("
        "excluded.num_analysts_eps, estimate_snapshots.num_analysts_eps), "
        "source = excluded.source, fetched_at = excluded.fetched_at",
        rows,
    )
    return len(rows)


def get_estimate_snapshots(
    conn: sqlite3.Connection, symbol: str, as_of: str | None = None
) -> list[dict]:
    """Stored consensus estimate snapshots on or before as_of, ascending by fiscal year and date."""
    if as_of is None:
        cur = conn.execute(
            "SELECT fiscal_year_end, snapshot_date, eps_avg, revenue_avg, num_analysts_eps, source "
            "FROM estimate_snapshots WHERE symbol = ? ORDER BY fiscal_year_end, snapshot_date",
            (symbol,),
        )
    else:
        cur = conn.execute(
            "SELECT fiscal_year_end, snapshot_date, eps_avg, revenue_avg, num_analysts_eps, source "
            "FROM estimate_snapshots WHERE symbol = ? AND snapshot_date <= ? "
            "ORDER BY fiscal_year_end, snapshot_date",
            (symbol, as_of),
        )
    return [
        {
            "fiscal_year_end": str(r[0]),
            "snapshot_date": str(r[1]),
            "eps_avg": float(r[2]) if r[2] is not None else None,
            "revenue_avg": float(r[3]) if r[3] is not None else None,
            "num_analysts_eps": int(r[4]) if r[4] is not None else None,
            "source": str(r[5]) if r[5] is not None else "fmp",
        }
        for r in cur.fetchall()
    ]


def list_estimate_snapshots_for_symbols(
    conn: sqlite3.Connection, symbols: list[str], as_of: str | None = None
) -> dict[str, list[dict]]:
    """Batch read-only loader of `estimate_snapshots` on or before `as_of`."""
    if not symbols:
        return {}
    else:
        pass
    out: dict[str, list[dict]] = {}
    chunk_size = 90
    for idx in range(0, len(symbols), chunk_size):
        chunk = symbols[idx : idx + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        try:
            if as_of is None:
                rows = conn.execute(
                    "SELECT symbol, fiscal_year_end, snapshot_date, eps_avg, revenue_avg, "
                    "num_analysts_eps, source FROM estimate_snapshots "
                    f"WHERE symbol IN ({placeholders}) "
                    "ORDER BY symbol, fiscal_year_end, snapshot_date",
                    chunk,
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT symbol, fiscal_year_end, snapshot_date, eps_avg, revenue_avg, "
                    "num_analysts_eps, source FROM estimate_snapshots "
                    f"WHERE symbol IN ({placeholders}) AND snapshot_date <= ? "
                    "ORDER BY symbol, fiscal_year_end, snapshot_date",
                    [*chunk, as_of],
                ).fetchall()
        except sqlite3.OperationalError:
            return out
        for r in rows:
            out.setdefault(str(r[0]), []).append(
                {
                    "fiscal_year_end": str(r[1]),
                    "snapshot_date": str(r[2]),
                    "eps_avg": float(r[3]) if r[3] is not None else None,
                    "revenue_avg": float(r[4]) if r[4] is not None else None,
                    "num_analysts_eps": int(r[5]) if r[5] is not None else None,
                    "source": str(r[6]) if r[6] is not None else "fmp",
                }
            )
    return out


def upsert_financial_facts(
    conn: sqlite3.Connection,
    facts: Iterable[FinancialFact],
) -> int:
    """Persist normalized point-in-time SEC EDGAR `financial_facts` rows (retaining all accns)."""
    fact_list = list(facts)
    if not fact_list:
        return 0
    else:
        pass
    unique_concepts = sorted({(f.taxonomy, f.concept) for f in fact_list})
    conn.executemany(
        "INSERT OR IGNORE INTO financial_concepts (taxonomy, concept) VALUES (?, ?)",
        unique_concepts,
    )
    cur = conn.cursor()
    cur.row_factory = None
    try:
        concept_ids: dict[tuple[str, str], int] = {
            (str(r[1]), str(r[2])): int(r[0])
            for r in cur.execute(
                "SELECT concept_id, taxonomy, concept FROM financial_concepts"
            ).fetchall()
        }
    finally:
        cur.close()
    rows = [
        (
            f.symbol,
            f.cik,
            concept_ids[(f.taxonomy, f.concept)],
            f.start_date,
            f.end_date,
            f.value,
            f.unit,
            f.form,
            f.accn,
            f.filed,
        )
        for f in fact_list
    ]
    conn.executemany(
        "INSERT INTO financial_facts "
        "(symbol, cik, concept_id, start_date, end_date, value, unit, form, accn, filed) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (symbol, concept_id, end_date, start_date, unit, accn) DO UPDATE SET "
        "cik = excluded.cik, value = excluded.value, form = excluded.form, filed = excluded.filed",
        rows,
    )
    return len(rows)


def get_financial_facts(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    as_of: str | None = None,
) -> list[FinancialFact]:
    """Read stored SEC EDGAR `financial_facts` for `symbol`, optionally filtered by `as_of`.

    Uses a single-statement JOIN against `financial_concepts` for WAL snapshot atomicity.
    """
    cur = conn.cursor()
    cur.row_factory = None
    try:
        if as_of is None:
            raw_rows = cur.execute(
                "SELECT f.symbol, f.cik, c.taxonomy, c.concept, f.start_date, f.end_date, "
                "f.value, f.unit, f.form, f.accn, f.filed "
                "FROM financial_facts AS f "
                "JOIN financial_concepts AS c ON c.concept_id = f.concept_id "
                "WHERE f.symbol = ? "
                "ORDER BY f.end_date, f.filed, f.accn",
                (symbol,),
            ).fetchall()
        else:
            raw_rows = cur.execute(
                "SELECT f.symbol, f.cik, c.taxonomy, c.concept, f.start_date, f.end_date, "
                "f.value, f.unit, f.form, f.accn, f.filed "
                "FROM financial_facts AS f "
                "JOIN financial_concepts AS c ON c.concept_id = f.concept_id "
                "WHERE f.symbol = ? AND f.filed <= ? "
                "ORDER BY f.end_date, f.filed, f.accn",
                (symbol, as_of),
            ).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        cur.close()
    return [
        FinancialFact(
            symbol=str(r[0]),
            cik=str(r[1]),
            taxonomy=str(r[2]),
            concept=str(r[3]),
            start_date=str(r[4]),
            end_date=str(r[5]),
            value=float(r[6]),
            unit=str(r[7]),
            form=str(r[8]),
            accn=str(r[9]),
            filed=str(r[10]),
        )
        for r in raw_rows
    ]


def list_financial_facts_for_symbols(
    conn: sqlite3.Connection,
    symbols: list[str],
    *,
    concepts: Iterable[str] | None = None,
    min_end_date: str | None = None,
) -> dict[str, list[FinancialFact]]:
    """Batch read-only loader of SEC EDGAR `financial_facts` for `symbols` (full split basis).

    Resolves `financial_concepts` into an in-memory `concept_id -> (taxonomy, concept)` map once
    upfront, then executes a single indexed `WITHOUT ROWID` primary-key range scan over
    `(symbol, concept_id, ...)` via `json_each` with zero per-row joins or chunk loops.
    When `min_end_date` (`YYYY-MM-DD`) is provided, restricts rows to `end_date >= min_end_date`.
    """
    unique_syms = list(dict.fromkeys(symbols))
    if not unique_syms:
        return {}
    else:
        pass
    concept_list: list[str] | None = None
    if concepts is not None:
        concept_list = sorted({str(c) for c in concepts if c})
        if not concept_list:
            return {}
        else:
            pass
    else:
        pass
    if isinstance(min_end_date, str) and min_end_date.strip():
        min_end: str | None = min_end_date.strip()[:10]
    else:
        min_end = None

    out: dict[str, list[FinancialFact]] = {}
    cur = conn.cursor()
    cur.row_factory = None
    try:
        try:
            if concept_list is not None:
                c_ph = ",".join("?" for _ in concept_list)
                concept_rows = cur.execute(
                    "SELECT concept_id, taxonomy, concept FROM financial_concepts "
                    f"WHERE concept IN ({c_ph})",
                    concept_list,
                ).fetchall()
            else:
                concept_rows = cur.execute(
                    "SELECT concept_id, taxonomy, concept FROM financial_concepts"
                ).fetchall()
        except sqlite3.OperationalError:
            return out

        concept_map: dict[int, tuple[str, str]] = {
            int(r[0]): (str(r[1]), str(r[2])) for r in concept_rows
        }
        if concept_list is not None and not concept_map:
            return out
        else:
            pass

        end_clause = " AND end_date >= ?" if min_end is not None else ""
        if len(unique_syms) <= 50:
            sym_ph = ",".join("?" for _ in unique_syms)
            if concept_list is not None:
                cids = sorted(concept_map)
                cid_ph = ",".join("?" for _ in cids)
                sql = (
                    "SELECT symbol, cik, concept_id, start_date, end_date, "
                    "value, unit, form, accn, filed "
                    "FROM financial_facts "
                    f"WHERE symbol IN ({sym_ph}) AND concept_id IN ({cid_ph}){end_clause}"
                )
                params: list[object] = [*unique_syms, *cids]
            else:
                sql = (
                    "SELECT symbol, cik, concept_id, start_date, end_date, "
                    "value, unit, form, accn, filed "
                    "FROM financial_facts "
                    f"WHERE symbol IN ({sym_ph}){end_clause}"
                )
                params = list(unique_syms)
        else:
            sym_json = json.dumps(unique_syms)
            if concept_list is not None:
                cids = sorted(concept_map)
                cid_ph = ",".join("?" for _ in cids)
                sql = (
                    "SELECT symbol, cik, concept_id, start_date, end_date, "
                    "value, unit, form, accn, filed "
                    "FROM financial_facts "
                    "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)) "
                    f"AND concept_id IN ({cid_ph}){end_clause}"
                )
                params = [sym_json, *cids]
            else:
                sql = (
                    "SELECT symbol, cik, concept_id, start_date, end_date, "
                    "value, unit, form, accn, filed "
                    "FROM financial_facts "
                    f"WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)){end_clause}"
                )
                params = [sym_json]
        if min_end is not None:
            params.append(min_end)
        else:
            pass

        try:
            rows = cur.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            return out

        for r in rows:
            meta = concept_map.get(r[2])
            if meta is None:
                continue
            else:
                pass
            sym = r[0]
            fact = FinancialFact(
                sym,
                r[1],
                meta[0],
                meta[1],
                r[3],
                r[4],
                float(r[5]),
                r[6],
                r[7],
                r[8],
                r[9],
            )
            bucket = out.get(sym)
            if bucket is None:
                out[sym] = [fact]
            else:
                bucket.append(fact)
    finally:
        cur.close()
    return out


def sector_fundamental_fingerprint(
    conn: sqlite3.Connection,
    symbols: list[str],
    *,
    include_bars: bool,
) -> tuple[object, ...]:
    """Read-only content fingerprint of SEC facts, submissions, and optional bars for `symbols`."""
    if not symbols:
        return (0,)
    else:
        pass
    facts_cnt = 0
    facts_max_filed = ""
    facts_max_accn = ""
    facts_sum = 0.0
    subs_cnt = 0
    subs_max_checked = ""
    subs_max_sic = ""
    bars_cnt = 0
    bars_max_date = ""
    bars_sum = 0.0
    chunk_size = 90
    cur = conn.cursor()
    cur.row_factory = None
    try:
        for idx in range(0, len(symbols), chunk_size):
            chunk = symbols[idx : idx + chunk_size]
            ph = ",".join("?" for _ in chunk)
            try:
                f_row = cur.execute(
                    f"SELECT count(*), coalesce(max(filed), ''), coalesce(max(accn), ''), "
                    f"total(value) FROM financial_facts WHERE symbol IN ({ph})",
                    chunk,
                ).fetchone()
            except sqlite3.OperationalError:
                f_row = None
            if f_row is not None:
                facts_cnt += int(f_row[0])
                if f_row[1] > facts_max_filed:
                    facts_max_filed = f_row[1]
                else:
                    pass
                if f_row[2] > facts_max_accn:
                    facts_max_accn = f_row[2]
                else:
                    pass
                facts_sum += float(f_row[3])
            else:
                pass
            try:
                s_row = cur.execute(
                    f"SELECT count(*), coalesce(max(checked_at), ''), coalesce(max(sic), '') "
                    f"FROM edgar_submissions WHERE symbol IN ({ph})",
                    chunk,
                ).fetchone()
            except sqlite3.OperationalError:
                s_row = None
            if s_row is not None:
                subs_cnt += int(s_row[0])
                if s_row[1] > subs_max_checked:
                    subs_max_checked = s_row[1]
                else:
                    pass
                if s_row[2] > subs_max_sic:
                    subs_max_sic = s_row[2]
                else:
                    pass
            else:
                pass
            if include_bars:
                try:
                    b_row = cur.execute(
                        f"SELECT count(*), coalesce(max(date), ''), total(close) "
                        f"FROM daily_bars WHERE symbol IN ({ph})",
                        chunk,
                    ).fetchone()
                except sqlite3.OperationalError:
                    b_row = None
                if b_row is not None:
                    bars_cnt += int(b_row[0])
                    if b_row[1] > bars_max_date:
                        bars_max_date = b_row[1]
                    else:
                        pass
                    bars_sum += float(b_row[2])
                else:
                    pass
            else:
                pass
    finally:
        cur.close()
    return (
        facts_cnt,
        facts_max_filed,
        facts_max_accn,
        round(facts_sum, 4),
        subs_cnt,
        subs_max_checked,
        subs_max_sic,
        bars_cnt,
        bars_max_date,
        round(bars_sum, 4),
    )


def upsert_edgar_submission(
    conn: sqlite3.Connection,
    *,
    symbol: str,
    cik: str,
    entity_name: str | None,
    sic: str | None,
    sic_description: str | None,
    latest_form: str | None,
    latest_accn: str | None,
    latest_filed: str | None,
    is_ifrs_20f: bool,
    checked_at: str,
    facts_synced_accn: str | None = None,
    facts_synced_at: str | None = None,
) -> None:
    """Upsert SEC submissions tracking metadata for `symbol`."""
    conn.execute(
        """
        INSERT INTO edgar_submissions (
            symbol, cik, entity_name, sic, sic_description, latest_form, latest_accn,
            latest_filed, is_ifrs_20f, checked_at, facts_synced_accn, facts_synced_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (symbol) DO UPDATE SET
            cik = excluded.cik,
            entity_name = COALESCE(excluded.entity_name, edgar_submissions.entity_name),
            sic = COALESCE(excluded.sic, edgar_submissions.sic),
            sic_description = COALESCE(excluded.sic_description, edgar_submissions.sic_description),
            latest_form = excluded.latest_form,
            latest_accn = excluded.latest_accn,
            latest_filed = excluded.latest_filed,
            is_ifrs_20f = excluded.is_ifrs_20f,
            checked_at = excluded.checked_at,
            facts_synced_accn = COALESCE(
                excluded.facts_synced_accn, edgar_submissions.facts_synced_accn
            ),
            facts_synced_at = COALESCE(
                excluded.facts_synced_at, edgar_submissions.facts_synced_at
            )
        """,
        (
            symbol,
            cik,
            entity_name,
            sic,
            sic_description,
            latest_form,
            latest_accn,
            latest_filed,
            int(is_ifrs_20f),
            checked_at,
            facts_synced_accn,
            facts_synced_at,
        ),
    )


def get_edgar_submission(conn: sqlite3.Connection, symbol: str) -> sqlite3.Row | None:
    try:
        return conn.execute(
            "SELECT symbol, cik, entity_name, sic, sic_description, latest_form, latest_accn, "
            "latest_filed, is_ifrs_20f, checked_at, facts_synced_accn, facts_synced_at "
            "FROM edgar_submissions WHERE symbol = ?",
            (symbol,),
        ).fetchone()
    except sqlite3.OperationalError:
        return None


def list_edgar_submissions(
    conn: sqlite3.Connection, symbols: list[str]
) -> dict[str, dict[str, object]]:
    if not symbols:
        return {}
    else:
        pass
    out: dict[str, dict[str, object]] = {}
    chunk_size = 90
    for idx in range(0, len(symbols), chunk_size):
        chunk = symbols[idx : idx + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        try:
            rows = conn.execute(
                f"SELECT symbol, cik, entity_name, sic, sic_description, latest_form, latest_accn, "
                f"latest_filed, is_ifrs_20f, checked_at, facts_synced_accn, facts_synced_at "
                f"FROM edgar_submissions WHERE symbol IN ({placeholders})",
                chunk,
            ).fetchall()
        except sqlite3.OperationalError:
            return out
        for r in rows:
            out[str(r["symbol"])] = dict(r)
    return out


def watchlist_stocks(
    conn: sqlite3.Connection,
    lists: Sequence[str] | None = ("plan", "portfolio"),
    *,
    allow_watch_fallback: bool = False,
) -> list[str]:
    """Return stock symbols from requested watchlist `lists`.

    Defaults to `('plan', 'portfolio')` with strict scoping (`allow_watch_fallback=False`)
    so `/radar` NEVER silently dumps legacy `'watch'` rows when `plan`/`portfolio` are empty.
    Pass `allow_watch_fallback=True` or explicit `lists=('watch',)` for legacy callers.
    """
    if lists is None:
        rows = conn.execute(
            "SELECT w.symbol FROM watchlist w JOIN instruments i ON i.symbol = w.symbol "
            "WHERE i.kind = 'stock' ORDER BY w.rowid"
        ).fetchall()
        return [str(r[0]) for r in rows]
    else:
        pass
    cleaned = tuple(dict.fromkeys(str(item).strip() for item in lists if str(item).strip()))
    if not cleaned:
        return []
    else:
        pass
    ph = ",".join("?" for _ in cleaned)
    rows = conn.execute(
        "SELECT w.symbol FROM watchlist w JOIN instruments i ON i.symbol = w.symbol "
        f"WHERE i.kind = 'stock' AND w.list IN ({ph}) "
        "ORDER BY CASE w.list WHEN 'portfolio' THEN 0 WHEN 'plan' THEN 1 ELSE 2 END, w.rowid",
        cleaned,
    ).fetchall()
    if rows:
        return [str(r[0]) for r in rows]
    elif allow_watch_fallback and set(cleaned) == {"plan", "portfolio"}:
        fallback = conn.execute(
            "SELECT w.symbol FROM watchlist w JOIN instruments i ON i.symbol = w.symbol "
            "WHERE i.kind = 'stock' AND w.list = 'watch' ORDER BY w.rowid"
        ).fetchall()
        return [str(r[0]) for r in fallback]
    else:
        return []


def watchlist_core_instruments(
    conn: sqlite3.Connection,
    lists: Sequence[str] = ("portfolio", "plan"),
    *,
    include_etfs: bool = True,
) -> list[sqlite3.Row]:
    """Strictly return `(symbol, list, name, kind)` rows from core `portfolio`/`plan` buckets.

    NEVER falls back to legacy `'watch'`. Includes both `'stock'` and `'etf'` when
    `include_etfs=True`, ordered by bucket (`portfolio` first, then `plan`) and insertion order.
    """
    cleaned = tuple(dict.fromkeys(str(item).strip() for item in lists if str(item).strip()))
    if not cleaned:
        return []
    else:
        pass
    ph = ",".join("?" for _ in cleaned)
    kind_clause = "i.kind IN ('stock', 'etf')" if include_etfs else "i.kind = 'stock'"
    return conn.execute(
        "SELECT w.symbol, w.list, i.name, i.kind "
        "FROM watchlist w JOIN instruments i ON i.symbol = w.symbol "
        f"WHERE {kind_clause} AND w.list IN ({ph}) "
        "ORDER BY CASE w.list WHEN 'portfolio' THEN 0 WHEN 'plan' THEN 1 ELSE 2 END, w.rowid",
        cleaned,
    ).fetchall()


def count_watchlist_bucket(conn: sqlite3.Connection, list_key: str) -> int:
    """Return row count for a single watchlist bucket (e.g. legacy `'watch'`)."""
    row = conn.execute(
        "SELECT COUNT(*) FROM watchlist WHERE list = ?",
        (list_key,),
    ).fetchone()
    return int(row[0]) if row is not None and row[0] is not None else 0


def watchlist_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Rows in display order: holdings first within each list, then insertion order."""
    return conn.execute(
        "SELECT w.symbol, w.list, w.holding, w.starred, i.name, i.kind "
        "FROM watchlist w JOIN instruments i ON i.symbol = w.symbol "
        "ORDER BY w.holding DESC, w.added_at, w.rowid"
    ).fetchall()


def watchlist_entry(conn: sqlite3.Connection, symbol: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT symbol, list, holding, starred FROM watchlist WHERE symbol = ?", (symbol,)
    ).fetchone()


def insert_watchlist(
    conn: sqlite3.Connection, symbol: str, list_key: str, holding: bool, added_at: str
) -> None:
    conn.execute(
        "INSERT INTO watchlist (symbol, list, holding, starred, added_at) VALUES (?, ?, ?, 0, ?) "
        "ON CONFLICT (symbol) DO NOTHING",
        (symbol, list_key, int(holding), added_at),
    )


def update_watchlist(
    conn: sqlite3.Connection, symbol: str, holding: bool | None, starred: bool | None
) -> None:
    conn.execute(
        "UPDATE watchlist SET holding = COALESCE(?, holding), starred = COALESCE(?, starred) "
        "WHERE symbol = ?",
        (
            None if holding is None else int(holding),
            None if starred is None else int(starred),
            symbol,
        ),
    )


def delete_watchlist(conn: sqlite3.Connection, symbol: str) -> None:
    conn.execute("DELETE FROM watchlist WHERE symbol = ?", (symbol,))


def upsert_cot(conn: sqlite3.Connection, symbol: str, rows: Iterable, fetched_at: str) -> None:
    conn.executemany(
        "INSERT INTO cot_snapshots (symbol, date, long_qty, short_qty, fetched_at) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT (symbol, date) DO UPDATE SET "
        "long_qty = excluded.long_qty, short_qty = excluded.short_qty, "
        "fetched_at = excluded.fetched_at",
        [(symbol, row.date, row.long, row.short, fetched_at) for row in rows],
    )


def cot_rows(conn: sqlite3.Connection, symbol: str) -> list[tuple[str, float, float]]:
    rows = conn.execute(
        "SELECT date, long_qty, short_qty FROM cot_snapshots WHERE symbol = ? ORDER BY date",
        (symbol,),
    )
    return [(row[0], row[1], row[2]) for row in rows]


def list_valuation_snapshots_for_symbols(
    conn: sqlite3.Connection, symbols: list[str]
) -> dict[str, list[dict[str, object]]]:
    """Batch read-only loader of `valuation_snapshots` with decoded JSON payloads."""
    if not symbols:
        return {}
    else:
        pass
    out: dict[str, list[dict[str, object]]] = {}
    chunk_size = 90
    for idx in range(0, len(symbols), chunk_size):
        chunk = symbols[idx : idx + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        try:
            rows = conn.execute(
                "SELECT symbol, version, reported_date, payload, created_at "
                f"FROM valuation_snapshots WHERE symbol IN ({placeholders}) "
                "ORDER BY symbol, id DESC",
                chunk,
            ).fetchall()
        except sqlite3.OperationalError:
            return out
        for r in rows:
            try:
                parsed = json.loads(r["payload"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(parsed, dict):
                out.setdefault(str(r["symbol"]), []).append(
                    {
                        "version": str(r["version"]),
                        "reported_date": str(r["reported_date"]) if r["reported_date"] else None,
                        "created_at": str(r["created_at"]),
                        "payload": parsed,
                    }
                )
            else:
                pass
    return out


def replace_earnings(
    conn: sqlite3.Connection,
    rows: Iterable,
    fetched_at: str,
    *,
    default_source: str = "fmp",
) -> None:
    """Replace the stored announcement dates. Call only after a successful fetch.

    Accepts 2-tuples `(symbol, report_date)`, 5-tuples `(symbol, report_date, timing, status,
    source)`, or objects with `.symbol` / `.report_date` attributes.
    """
    normalized: list[tuple[str, str, str | None, str | None, str, str]] = []
    for item in rows:
        if hasattr(item, "report_date") and hasattr(item, "symbol"):
            normalized.append(
                (
                    str(item.symbol),
                    str(item.report_date),
                    getattr(item, "timing", None),
                    getattr(item, "status", None),
                    str(getattr(item, "source", default_source) or default_source),
                    fetched_at,
                )
            )
        elif isinstance(item, tuple) and len(item) >= 5:
            normalized.append(
                (
                    str(item[0]),
                    str(item[1]),
                    item[2],
                    item[3],
                    str(item[4] or default_source),
                    fetched_at,
                )
            )
        else:
            sym, day = item
            normalized.append((str(sym), str(day), None, None, default_source, fetched_at))
    if not normalized:
        return
    else:
        pass
    conn.executemany(
        "INSERT INTO earnings_calendar (symbol, report_date, timing, status, source, fetched_at) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (symbol, report_date) DO UPDATE SET "
        "timing = COALESCE(excluded.timing, earnings_calendar.timing), "
        "status = COALESCE(excluded.status, earnings_calendar.status), "
        "source = excluded.source, "
        "fetched_at = excluded.fetched_at",
        normalized,
    )


def earnings_rows(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    rows = conn.execute(
        "SELECT symbol, report_date FROM earnings_calendar ORDER BY report_date, symbol"
    )
    return [(row[0], row[1]) for row in rows]


def earnings_details(conn: sqlite3.Connection) -> list[dict[str, str | None]]:
    """Stored announcement dates with timing (`BMO`/`AMC`), confirmation status, and source."""
    rows = conn.execute(
        "SELECT symbol, report_date, timing, status, source "
        "FROM earnings_calendar ORDER BY report_date, symbol"
    ).fetchall()
    return [
        {
            "symbol": str(r[0]),
            "report_date": str(r[1]),
            "timing": str(r[2]) if r[2] is not None else None,
            "status": str(r[3]) if r[3] is not None else None,
            "source": str(r[4]) if r[4] is not None else "fmp",
        }
        for r in rows
    ]


def earnings_with_fetched_at(conn: sqlite3.Connection) -> tuple[list[tuple[str, str]], str | None]:
    """Stored announcement dates and when that calendar was fetched (None when empty)."""
    row = conn.execute("SELECT MAX(fetched_at) FROM earnings_calendar").fetchone()
    return earnings_rows(conn), row[0]


def symbol_earnings_with_fetched_at(
    conn: sqlite3.Connection, symbol: str
) -> tuple[list[str], str | None, bool]:
    """Single-symbol earnings dates plus `(MAX(fetched_at), has_any_rows)` without full scan."""
    cur = conn.cursor()
    cur.row_factory = None
    try:
        dates = [
            str(r[0])
            for r in cur.execute(
                "SELECT report_date FROM earnings_calendar WHERE symbol = ? ORDER BY report_date",
                (symbol,),
            ).fetchall()
        ]
        meta = cur.execute(
            "SELECT MAX(fetched_at), EXISTS(SELECT 1 FROM earnings_calendar LIMIT 1) "
            "FROM earnings_calendar"
        ).fetchone()
    finally:
        cur.close()
    fetched_at = str(meta[0]) if meta is not None and meta[0] is not None else None
    has_any = bool(meta[1]) if meta is not None else False
    return dates, fetched_at, has_any


def insert_event_version(
    conn: sqlite3.Connection,
    *,
    key: str,
    definition_json: str,
    updated_at: str,
) -> sqlite3.Row:
    """Insert the next draft version for `key`, auto-unpublishing any prior published version."""
    row = conn.execute(
        "SELECT COALESCE(MAX(version), 0) FROM events WHERE key = ?",
        (key,),
    ).fetchone()
    next_version = int(row[0]) + 1 if row is not None else 1
    conn.execute(
        "UPDATE events SET status = 'unpublished', updated_at = ? "
        "WHERE key = ? AND status = 'published'",
        (updated_at, key),
    )
    cursor = conn.execute(
        "INSERT INTO events (key, version, status, definition, report, updated_at) "
        "VALUES (?, ?, 'draft', ?, NULL, ?)",
        (key, next_version, definition_json, updated_at),
    )
    event_id = int(cursor.lastrowid or 0)
    saved = get_event(conn, event_id)
    assert saved is not None
    return saved


def list_events(
    conn: sqlite3.Connection,
    *,
    include_archived: bool = False,
) -> list[sqlite3.Row]:
    """Return event versions ordered by key and newest version (archived hidden by default)."""
    if include_archived:
        return list(
            conn.execute(
                "SELECT id, key, version, status, definition, report, updated_at "
                "FROM events ORDER BY key ASC, version DESC"
            )
        )
    else:
        return list(
            conn.execute(
                "SELECT id, key, version, status, definition, report, updated_at "
                "FROM events WHERE status != 'archived' ORDER BY key ASC, version DESC"
            )
        )


def get_event(conn: sqlite3.Connection, event_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, key, version, status, definition, report, updated_at FROM events WHERE id = ?",
        (event_id,),
    ).fetchone()


def list_published_events(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return currently published event versions ordered by key."""
    return list(
        conn.execute(
            "SELECT id, key, version, status, definition, report, updated_at "
            "FROM events WHERE status = 'published' ORDER BY key ASC, version DESC"
        )
    )


def save_event_backtest(
    conn: sqlite3.Connection,
    *,
    event_id: int,
    report_json: str,
    updated_at: str,
) -> sqlite3.Row | None:
    """Persist a backtest report and set status to `backtested` (never auto-publishes)."""
    conn.execute(
        "UPDATE events SET status = 'backtested', report = ?, updated_at = ? WHERE id = ?",
        (report_json, updated_at, event_id),
    )
    return get_event(conn, event_id)


def set_event_status(
    conn: sqlite3.Connection,
    *,
    event_id: int,
    status: str,
    updated_at: str,
) -> sqlite3.Row | None:
    """Update status; publishing also ensures older versions of the same key are unpublished."""
    existing = get_event(conn, event_id)
    if existing is None:
        return None
    else:
        pass
    if status == "published":
        conn.execute(
            "UPDATE events SET status = 'unpublished', updated_at = ? "
            "WHERE key = ? AND id != ? AND status = 'published'",
            (updated_at, existing["key"], event_id),
        )
    else:
        pass
    conn.execute(
        "UPDATE events SET status = ?, updated_at = ? WHERE id = ?",
        (status, updated_at, event_id),
    )
    return get_event(conn, event_id)


def archive_event(
    conn: sqlite3.Connection,
    *,
    event_id: int,
    updated_at: str,
) -> sqlite3.Row | None:
    """Soft-archive an event row without deleting it (requires non-published status)."""
    existing = get_event(conn, event_id)
    if existing is None:
        return None
    else:
        pass
    if str(existing["status"]) == "published":
        raise ValueError("已挂出事件禁止直接归档，请先执行下线（unpublish）")
    else:
        pass
    if str(existing["status"]) == "archived":
        return existing
    else:
        pass
    conn.execute(
        "UPDATE events SET status = 'archived', updated_at = ? WHERE id = ?",
        (updated_at, event_id),
    )
    return get_event(conn, event_id)


EVENT_TRIAL_TRIGGER_SQL: dict[str, str] = {
    "trg_event_trials_no_update": (
        "CREATE TRIGGER trg_event_trials_no_update BEFORE UPDATE ON event_trials "
        "BEGIN SELECT RAISE(ABORT, 'event_trials is append-only'); END"
    ),
    "trg_event_trials_no_delete": (
        "CREATE TRIGGER trg_event_trials_no_delete BEFORE DELETE ON event_trials "
        "BEGIN SELECT RAISE(ABORT, 'event_trials is append-only'); END"
    ),
    "trg_event_trials_family_immutable": (
        "CREATE TRIGGER trg_event_trials_family_immutable BEFORE INSERT ON event_trials "
        "WHEN EXISTS (SELECT 1 FROM event_trials WHERE spec_hash = NEW.spec_hash "
        "AND hypothesis_family != NEW.hypothesis_family) "
        "BEGIN SELECT RAISE(ABORT, 'spec_hash hypothesis_family is immutable'); END"
    ),
    "trg_event_trials_append_only_insert": (
        "CREATE TRIGGER trg_event_trials_append_only_insert BEFORE INSERT ON event_trials "
        "BEGIN SELECT CASE "
        "WHEN EXISTS (SELECT 1 FROM event_trials WHERE id = NEW.id) "
        "THEN RAISE(ABORT, 'event_trials is append-only: REPLACE is forbidden') "
        "WHEN EXISTS (SELECT 1 FROM event_trials WHERE row_hash = NEW.row_hash) "
        "THEN RAISE(ABORT, 'event_trials is append-only: duplicate row_hash is forbidden') "
        "WHEN NEW.id != -1 "
        "THEN RAISE(ABORT, 'event_trials is append-only: explicit id is forbidden') "
        "WHEN NEW.prev_row_hash IS NOT "
        "(SELECT row_hash FROM event_trials ORDER BY id DESC LIMIT 1) "
        "THEN RAISE(ABORT, 'event_trials hash chain mismatch on insert') "
        "END; END"
    ),
}

EVENT_TRIAL_TRIGGERS: tuple[str, ...] = tuple(EVENT_TRIAL_TRIGGER_SQL.keys())


def _norm_trigger_sql(sql: str) -> str:
    collapsed = re.sub(r"\s+", " ", sql.strip())
    collapsed = re.sub(r"\(\s+", "(", collapsed)
    collapsed = re.sub(r"\s+\)", ")", collapsed)
    return collapsed


_TRIAL_HASH_COLUMNS: tuple[str, ...] = (
    "created_at",
    "events_version",
    "spec_hash",
    "spec_json",
    "hypothesis_family",
    "mode",
    "actor",
    "actor_id",
    "event_id",
    "data_fingerprint",
    "dev_start",
    "dev_end",
    "oos_start",
    "oos_end",
    "primary_horizon",
    "direction",
    "n_episodes_dev",
    "n_episodes_oos",
    "stat_obs",
    "p_value",
    "n_perm",
    "perm_seed",
    "is_first_for_hash",
    "fdr_m",
    "fdr_threshold",
    "fdr_pass",
    "dev_pass",
    "oos_pass",
    "oos_peek_count",
    "verdict",
    "report_json",
)


_TRIAL_REAL_COLUMNS: frozenset[str] = frozenset({"stat_obs", "p_value", "fdr_threshold"})
MAX_TRIAL_REPORT_JSON_DEPTH = 64


def exceeds_json_depth(obj: Any, max_depth: int = MAX_TRIAL_REPORT_JSON_DEPTH) -> bool:
    """Iteratively check whether a decoded JSON value exceeds `max_depth` nesting levels."""
    stack: list[tuple[Any, int]] = [(obj, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > max_depth:
            return True
        else:
            pass
        if isinstance(cur, dict):
            for val in cur.values():
                if isinstance(val, (dict, list)):
                    stack.append((val, depth + 1))
                else:
                    pass
        elif isinstance(cur, list):
            for item in cur:
                if isinstance(item, (dict, list)):
                    stack.append((item, depth + 1))
                else:
                    pass
        else:
            pass
    return False


def _norm_trial_field(col: str, value: Any, *, table_name: str = "event_trials") -> Any:
    if value is None:
        return None
    elif isinstance(value, (bytes, bytearray, memoryview)):
        raise ValueError(f"{table_name} 列 {col} 禁止写入 BLOB 值")
    elif isinstance(value, bool):
        return 1 if value else 0
    elif col in _TRIAL_REAL_COLUMNS or isinstance(value, float):
        if not isinstance(value, (int, float)):
            raise ValueError(f"{table_name} 浮点列 {col} 类型无效：{type(value).__name__}")
        else:
            pass
        fval = float(value)
        if not math.isfinite(fval):
            raise ValueError(f"{table_name} 禁止写入非有限浮点值")
        else:
            pass
        rounded = round(fval, 10)
        return 0.0 if rounded == 0.0 else rounded
    else:
        return value


def normalize_trial_p_value(p_value: float) -> float:
    """Normalize a trial p-value to the exact 10-dp float stored and replayed in FDR."""
    return float(_norm_trial_field("p_value", float(p_value), table_name="strategy_trials"))


def compute_trial_row_hash(
    prev_row_hash: str | None,
    fields: Mapping[str, Any],
) -> str:
    """Compute the deterministic 64-hex SHA-256 chain hash for one `event_trials` row."""
    payload: dict[str, Any] = {"prev_row_hash": prev_row_hash}
    for col in _TRIAL_HASH_COLUMNS:
        payload[col] = _norm_trial_field(col, fields[col])
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_spec_hash_family(conn: sqlite3.Connection, spec_hash: str) -> str | None:
    """Return the immutable `hypothesis_family` already bound to `spec_hash`, or None."""
    row = conn.execute(
        "SELECT hypothesis_family FROM event_trials WHERE spec_hash = ? ORDER BY id ASC LIMIT 1",
        (spec_hash,),
    ).fetchone()
    return str(row["hypothesis_family"]) if row is not None else None


def has_first_trial_for_hash(
    conn: sqlite3.Connection,
    spec_hash: str,
    *,
    events_version: str | None = None,
) -> bool:
    """Return True iff `spec_hash` already has a registered `is_first_for_hash = 1` row."""
    if events_version is not None:
        row = conn.execute(
            "SELECT 1 FROM event_trials "
            "WHERE spec_hash = ? AND events_version = ? AND is_first_for_hash = 1 LIMIT 1",
            (spec_hash, events_version),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT 1 FROM event_trials WHERE spec_hash = ? AND is_first_for_hash = 1 LIMIT 1",
            (spec_hash,),
        ).fetchone()
    return row is not None


def list_fdr_registered_trials(
    conn: sqlite3.Connection,
    *,
    events_version: str | None = None,
) -> list[sqlite3.Row]:
    """Return registered `is_first_for_hash = 1` rows ordered chronologically by id ASC."""
    if events_version is not None:
        return list(
            conn.execute(
                "SELECT id, spec_hash, hypothesis_family, p_value, is_first_for_hash "
                "FROM event_trials "
                "WHERE events_version = ? AND is_first_for_hash = 1 AND p_value IS NOT NULL "
                "ORDER BY id ASC",
                (events_version,),
            )
        )
    else:
        return list(
            conn.execute(
                "SELECT id, spec_hash, hypothesis_family, p_value, is_first_for_hash "
                "FROM event_trials WHERE is_first_for_hash = 1 AND p_value IS NOT NULL "
                "ORDER BY id ASC"
            )
        )


def get_family_oos_peek_count(conn: sqlite3.Connection, hypothesis_family: str) -> int:
    """Return highest recorded `oos_peek_count` for `hypothesis_family` (0 if never peeked)."""
    row = conn.execute(
        "SELECT COALESCE(MAX(oos_peek_count), 0) FROM event_trials WHERE hypothesis_family = ?",
        (hypothesis_family,),
    ).fetchone()
    return int(row[0]) if row is not None else 0


def get_promoted_spec_in_family(
    conn: sqlite3.Connection,
    hypothesis_family: str,
    *,
    events_version: str,
) -> str | None:
    """Return the `spec_hash` of any already-`promotable` spec in `hypothesis_family`, or None."""
    row = conn.execute(
        "SELECT spec_hash FROM event_trials "
        "WHERE hypothesis_family = ? AND events_version = ? AND verdict = 'promotable' "
        "ORDER BY id ASC LIMIT 1",
        (hypothesis_family, events_version),
    ).fetchone()
    return str(row["spec_hash"]) if row is not None else None


def find_promotable_trial(
    conn: sqlite3.Connection,
    *,
    spec_hash: str,
    events_version: str,
) -> sqlite3.Row | None:
    """Return the latest `promotable` ledger row matching `(spec_hash, events_version)`."""
    return conn.execute(
        "SELECT * FROM event_trials "
        "WHERE spec_hash = ? AND events_version = ? AND verdict = 'promotable' "
        "ORDER BY id DESC LIMIT 1",
        (spec_hash, events_version),
    ).fetchone()


def list_trials_for_hash(
    conn: sqlite3.Connection,
    spec_hash: str,
    *,
    events_version: str,
) -> list[sqlite3.Row]:
    """Return all ledger rows for `(spec_hash, events_version)` ordered by `id ASC`."""
    return list(
        conn.execute(
            "SELECT * FROM event_trials WHERE spec_hash = ? AND events_version = ? ORDER BY id ASC",
            (spec_hash, events_version),
        )
    )


def get_latest_bar_date(conn: sqlite3.Connection, symbol: str) -> str | None:
    """Return latest stored `daily_bars.date` for `symbol`, or None if absent."""
    row = conn.execute(
        "SELECT MAX(date) FROM daily_bars WHERE symbol = ?",
        (symbol.strip().upper(),),
    ).fetchone()
    if row is not None and row[0] is not None:
        return str(row[0])
    else:
        return None


def get_latest_legacy_trial_for_hash(
    conn: sqlite3.Connection,
    spec_hash: str,
    *,
    exclude_version: str,
) -> sqlite3.Row | None:
    """Return the most recent trial row from an earlier protocol version (`!= exclude_version`)."""
    return conn.execute(
        "SELECT * FROM event_trials "
        "WHERE spec_hash = ? AND events_version != ? ORDER BY id DESC LIMIT 1",
        (spec_hash, exclude_version),
    ).fetchone()


def list_event_trials(
    conn: sqlite3.Connection,
    *,
    spec_hash: str | None = None,
    hypothesis_family: str | None = None,
    events_version: str | None = None,
    limit: int = 200,
) -> list[sqlite3.Row]:
    """List `event_trials` rows newest-first with optional hash/family/version filter."""
    clauses: list[str] = []
    params: list[Any] = []
    if spec_hash is not None:
        clauses.append("spec_hash = ?")
        params.append(spec_hash)
    else:
        pass
    if hypothesis_family is not None:
        clauses.append("hypothesis_family = ?")
        params.append(hypothesis_family)
    else:
        pass
    if events_version is not None and events_version != "all":
        clauses.append("events_version = ?")
        params.append(events_version)
    else:
        pass
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    safe_limit = max(1, min(int(limit), 1000))
    params.append(safe_limit)
    return list(
        conn.execute(
            f"SELECT * FROM event_trials {where_sql} ORDER BY id DESC LIMIT ?",
            params,
        )
    )


def insert_event_trial(
    conn: sqlite3.Connection,
    *,
    fields: Mapping[str, Any],
) -> sqlite3.Row:
    """Append one hash-chained row into `event_trials` (caller holds `BEGIN IMMEDIATE`)."""
    prev = conn.execute("SELECT row_hash FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
    prev_hash = str(prev["row_hash"]) if prev is not None else None
    normalized = {col: _norm_trial_field(col, fields[col]) for col in _TRIAL_HASH_COLUMNS}
    row_hash = compute_trial_row_hash(prev_hash, normalized)

    cols = (*_TRIAL_HASH_COLUMNS, "prev_row_hash", "row_hash")
    placeholders = ", ".join("?" for _ in cols)
    values = [normalized[col] for col in _TRIAL_HASH_COLUMNS] + [prev_hash, row_hash]
    cursor = conn.execute(
        f"INSERT INTO event_trials ({', '.join(cols)}) VALUES ({placeholders})",
        values,
    )
    row_id = int(cursor.lastrowid or 0)
    saved = conn.execute("SELECT * FROM event_trials WHERE id = ?", (row_id,)).fetchone()
    assert saved is not None
    return saved


def verify_event_trial_chain(conn: sqlite3.Connection) -> tuple[bool, list[str]]:
    """Verify triggers (exact SQL), id/sequence contiguity, hash chain, and FDR/peek replay."""
    errors: list[str] = []
    triggers = {
        str(row[0]): _norm_trigger_sql(str(row[1] or ""))
        for row in conn.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type = 'trigger' AND tbl_name = 'event_trials'"
        )
    }
    for req, expected_sql in EVENT_TRIAL_TRIGGER_SQL.items():
        actual_sql = triggers.get(req)
        if actual_sql is None:
            errors.append(f"缺少防篡改触发器：{req}")
        elif actual_sql != _norm_trigger_sql(expected_sql):
            errors.append(f"防篡改触发器定义被修改：{req}")
        else:
            pass

    rows = list(conn.execute("SELECT * FROM event_trials ORDER BY id ASC"))
    try:
        seq_row = conn.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'event_trials'"
        ).fetchone()
    except sqlite3.OperationalError:
        seq_row = None
    seq_val = int(seq_row[0]) if seq_row is not None and isinstance(seq_row[0], int) else 0
    last_raw_id = rows[-1]["id"] if rows else 0
    max_id = last_raw_id if isinstance(last_raw_id, int) else -1
    if seq_val != max_id:
        errors.append(
            f"event_trials 尾部截断或序号异常（sqlite_sequence={seq_val}，max_id={max_id}）"
        )
    else:
        pass

    expected_prev: str | None = None
    seen_families: dict[str, str] = {}
    seen_first_hashes: set[tuple[str, str]] = set()
    registered_fdr_by_ver: dict[str, list[verify_core.FdrTrialInput]] = {}
    family_peeks: dict[str, int] = {}
    promoted_by_family_ver: dict[tuple[str, str], str] = {}

    for idx, row in enumerate(rows, start=1):
        raw_id = row["id"]
        row_label = str(raw_id) if isinstance(raw_id, int) else f"row#{idx}"
        try:
            if not isinstance(raw_id, int) or isinstance(raw_id, bool) or raw_id != idx:
                errors.append(f"trial #{row_label} 主键不连续或类型异常（期望 #{idx}）")
            else:
                pass
            row_id = raw_id if isinstance(raw_id, int) else idx

            actual_prev = row["prev_row_hash"]
            if actual_prev is not None and not isinstance(actual_prev, str):
                errors.append(f"trial #{row_id} prev_row_hash 类型异常")
            elif actual_prev != expected_prev:
                errors.append(
                    f"trial #{row_id} prev_row_hash 断裂"
                    f"（期望 {expected_prev}，实测 {actual_prev}）"
                )
            else:
                pass

            raw_row_hash = row["row_hash"]
            recomputed = compute_trial_row_hash(
                actual_prev if isinstance(actual_prev, str) or actual_prev is None else None,
                dict(row),
            )
            if not isinstance(raw_row_hash, str) or recomputed != raw_row_hash:
                errors.append(f"trial #{row_id} row_hash 校验失败（疑似被绕过触发器篡改）")
            else:
                pass

            sh = row["spec_hash"]
            fam = row["hypothesis_family"]
            ev_ver = row["events_version"]
            mode = row["mode"]
            verdict = row["verdict"]
            if not (
                isinstance(sh, str)
                and isinstance(fam, str)
                and isinstance(ev_ver, str)
                and isinstance(mode, str)
                and isinstance(verdict, str)
            ):
                errors.append(f"trial #{row_id} 关键文本列类型异常")
                expected_prev = raw_row_hash if isinstance(raw_row_hash, str) else None
                continue
            else:
                pass

            prev_fam = seen_families.get(sh)
            if prev_fam is not None and prev_fam != fam:
                errors.append(
                    f"trial #{row_id} spec_hash {sh[:12]} 跨假设族漂移：{prev_fam} -> {fam}"
                )
            else:
                seen_families[sh] = fam

            raw_p = row["p_value"]
            p_valid = False
            if raw_p is None:
                p_val: float | None = None
            elif isinstance(raw_p, (int, float)) and not isinstance(raw_p, bool):
                p_val = float(raw_p)
                if not math.isfinite(p_val) or p_val < 0.0 or p_val > 1.0:
                    errors.append(f"trial #{row_id} p_value 越界：{raw_p}")
                else:
                    p_valid = True
            else:
                p_val = None
                errors.append(f"trial #{row_id} p_value 类型异常：{type(raw_p).__name__}")

            raw_first = row["is_first_for_hash"]
            if (
                not isinstance(raw_first, int)
                or isinstance(raw_first, bool)
                or raw_first not in (0, 1)
            ):
                errors.append(f"trial #{row_id} is_first_for_hash 类型/取值异常：{raw_first}")
                actual_first = -1
            else:
                actual_first = raw_first
            first_key = (ev_ver, sh)
            expected_first = 1 if (first_key not in seen_first_hashes and p_val is not None) else 0
            if actual_first != expected_first:
                errors.append(
                    f"trial #{row_id} is_first_for_hash 异常"
                    f"（期望 {expected_first}，实测 {actual_first}）"
                )
            else:
                pass
            if actual_first == 1 and p_valid and p_val is not None:
                seen_first_hashes.add(first_key)
                registered_fdr_by_ver.setdefault(ev_ver, []).append(
                    verify_core.FdrTrialInput(
                        spec_hash=sh,
                        hypothesis_family=fam,
                        p_value=p_val,
                        is_first_for_hash=True,
                    )
                )
            else:
                pass

            dev_pass_raw = row["dev_pass"]
            fdr_pass_raw = row["fdr_pass"]
            oos_pass_raw = row["oos_pass"]
            raw_peeks = row["oos_peek_count"]
            if not isinstance(raw_peeks, int) or isinstance(raw_peeks, bool) or raw_peeks < 0:
                errors.append(f"trial #{row_id} oos_peek_count 类型/取值异常：{raw_peeks}")
                actual_peeks = -1
            else:
                actual_peeks = raw_peeks
            prev_peeks = family_peeks.get(fam, 0)

            if mode == "promote_check" and dev_pass_raw == 1 and p_valid:
                fdr_table = verify_core.evaluate_simes_bh_fdr(
                    registered_fdr_by_ver.get(ev_ver, []), alpha=verify_core.FDR_ALPHA
                )
                spec_fdr = fdr_table.specs.get(sh)
                if spec_fdr is None:
                    errors.append(f"trial #{row_id} FDR 重放缺少 spec_hash {sh[:12]}")
                else:
                    if row["fdr_m"] != fdr_table.m_families:
                        errors.append(
                            f"trial #{row_id} fdr_m 不一致"
                            f"（期望 {fdr_table.m_families}，实测 {row['fdr_m']}）"
                        )
                    else:
                        pass
                    exp_fdr_pass = 1 if spec_fdr.passed else 0
                    if fdr_pass_raw != exp_fdr_pass:
                        errors.append(
                            f"trial #{row_id} fdr_pass 与重放不一致"
                            f"（期望 {exp_fdr_pass}，实测 {fdr_pass_raw}）"
                        )
                    else:
                        pass
            else:
                pass

            if mode == "promote_check" and dev_pass_raw == 1 and fdr_pass_raw == 1:
                expected_peeks = prev_peeks + 1
            else:
                expected_peeks = prev_peeks
            if actual_peeks != expected_peeks:
                errors.append(
                    f"trial #{row_id} oos_peek_count 异常"
                    f"（期望 {expected_peeks}，实测 {actual_peeks}）"
                )
            else:
                pass
            if actual_peeks >= 0:
                family_peeks[fam] = max(prev_peeks, actual_peeks)
            else:
                pass

            if verdict == "promotable":
                if (
                    mode != "promote_check"
                    or dev_pass_raw != 1
                    or fdr_pass_raw != 1
                    or oos_pass_raw != 1
                    or not p_valid
                    or not (1 <= actual_peeks <= verify_core.MAX_OOS_PEEKS_UNCONTAMINATED)
                ):
                    errors.append(f"trial #{row_id} verdict=promotable 与前置状态/查看次数矛盾")
                else:
                    pass
                fam_key = (fam, ev_ver)
                prev_prom = promoted_by_family_ver.get(fam_key)
                if prev_prom is not None and prev_prom != sh:
                    errors.append(f"trial #{row_id} 假设族「{fam}」存在多个晋升规格")
                else:
                    promoted_by_family_ver[fam_key] = sh
            else:
                pass

            raw_rep_json = row["report_json"]
            if not isinstance(raw_rep_json, str):
                errors.append(f"trial #{row_id} report_json 类型异常")
                rep_obj = None
            else:
                rep_obj = json.loads(raw_rep_json)
            if rep_obj is not None and exceeds_json_depth(rep_obj):
                errors.append(
                    f"trial #{row_id} report_json 嵌套深度超过上限 {MAX_TRIAL_REPORT_JSON_DEPTH}"
                )
            else:
                pass
            if isinstance(rep_obj, dict):
                if (
                    rep_obj.get("verdict") != verdict
                    or rep_obj.get("spec_hash") != sh
                    or rep_obj.get("mode") != mode
                    or rep_obj.get("hypothesis_family") != fam
                ):
                    errors.append(f"trial #{row_id} report_json 元数据与行字段不一致")
                else:
                    pass
            elif rep_obj is not None:
                errors.append(f"trial #{row_id} report_json 根结构非对象")
            else:
                pass
        except (
            ValueError,
            TypeError,
            RecursionError,
            json.JSONDecodeError,
            KeyError,
            OverflowError,
        ) as exc:
            errors.append(f"trial #{row_label} 行校验异常：{type(exc).__name__}: {exc}")

        raw_tail_hash = row["row_hash"]
        expected_prev = raw_tail_hash if isinstance(raw_tail_hash, str) else None

    return len(errors) == 0, errors


def read_generation(conn: sqlite3.Connection) -> int:
    """Read the monotonic database generation counter (0 if the meta table is absent)."""
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'generation'").fetchone()
    except sqlite3.OperationalError:
        return 0
    if row is None:
        return 0
    else:
        pass
    try:
        return int(row[0])
    except (TypeError, ValueError):
        return 0


def bump_generation(conn: sqlite3.Connection) -> int:
    """Increment the monotonic database generation counter inside the current transaction."""
    row = conn.execute(
        "INSERT INTO meta (key, value) VALUES ('generation', '1') "
        "ON CONFLICT (key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) "
        "RETURNING CAST(value AS INTEGER)"
    ).fetchone()
    return int(row[0]) if row is not None else 1


def read_watchlist_generation(conn: sqlite3.Connection) -> int:
    """Read the monotonic watchlist generation counter (0 if the meta table/key is absent)."""
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'watchlist_generation'").fetchone()
    except sqlite3.OperationalError:
        return 0
    if row is None:
        return 0
    else:
        pass
    try:
        return int(row[0])
    except (TypeError, ValueError):
        return 0


def bump_watchlist_generation(conn: sqlite3.Connection) -> int:
    """Increment the monotonic watchlist generation counter inside the current transaction."""
    row = conn.execute(
        "INSERT INTO meta (key, value) VALUES ('watchlist_generation', '1') "
        "ON CONFLICT (key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) "
        "RETURNING CAST(value AS INTEGER)"
    ).fetchone()
    return int(row[0]) if row is not None else 1


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    """Read a string value from the `meta` key-value table (returns None if missing)."""
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None or row[0] is None:
        return None
    else:
        val = str(row[0]).strip()
        return val if val else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    """Upsert a string value into the `meta` key-value table (caller commits)."""
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


LB_BUDGET_CAP = 120
LB_BUDGET_WINDOW_DAYS = 30


def _budget_cutoff(today: str, window_days: int) -> str:
    from datetime import date, timedelta

    return (date.fromisoformat(today) - timedelta(days=max(1, window_days))).isoformat()


def count_longbridge_budget(
    conn: sqlite3.Connection, today: str, *, window_days: int = LB_BUDGET_WINDOW_DAYS
) -> int:
    """Count distinct Longbridge fallback symbols used within the rolling window."""
    cutoff = _budget_cutoff(today, window_days)
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM longbridge_symbol_budget WHERE last_used_date >= ?",
            (cutoff,),
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row[0]) if row is not None else 0


def can_use_longbridge_budget(
    conn: sqlite3.Connection,
    symbol: str,
    today: str,
    *,
    cap: int = LB_BUDGET_CAP,
    window_days: int = LB_BUDGET_WINDOW_DAYS,
) -> bool:
    """True when `symbol` is already within the rolling window or active count < `cap`."""
    if cap <= 0:
        return False
    else:
        pass
    cutoff = _budget_cutoff(today, window_days)
    try:
        existing = conn.execute(
            "SELECT 1 FROM longbridge_symbol_budget WHERE symbol = ? AND last_used_date >= ?",
            (symbol, cutoff),
        ).fetchone()
    except sqlite3.OperationalError:
        return False
    if existing is not None:
        return True
    else:
        return count_longbridge_budget(conn, today, window_days=window_days) < cap


def record_longbridge_budget_use(
    conn: sqlite3.Connection,
    symbol: str,
    today: str,
    *,
    window_days: int = LB_BUDGET_WINDOW_DAYS,
) -> None:
    """Record a symbol's Longbridge history candle use and prune expired budget entries."""
    cutoff = _budget_cutoff(today, window_days)
    conn.execute("DELETE FROM longbridge_symbol_budget WHERE last_used_date < ?", (cutoff,))
    conn.execute(
        "INSERT INTO longbridge_symbol_budget (symbol, last_used_date) VALUES (?, ?) "
        "ON CONFLICT (symbol) DO UPDATE SET last_used_date = excluded.last_used_date",
        (symbol, today),
    )


def upsert_freshness(
    conn: sqlite3.Connection,
    *,
    dataset_key: str,
    dataset_group: str,
    source: str,
    as_of: str | None,
    sla_sessions: int,
    state: str,
    last_error: str | None,
    updated_at: str,
) -> None:
    """Insert or update a per-dataset freshness ledger entry."""
    conn.execute(
        """
        INSERT INTO dataset_freshness (
            dataset_key, dataset_group, source, as_of, sla_sessions, state, last_error, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (dataset_key) DO UPDATE SET
            dataset_group = excluded.dataset_group,
            source = excluded.source,
            as_of = excluded.as_of,
            sla_sessions = excluded.sla_sessions,
            state = excluded.state,
            last_error = excluded.last_error,
            updated_at = excluded.updated_at
        """,
        (dataset_key, dataset_group, source, as_of, sla_sessions, state, last_error, updated_at),
    )


def list_freshness(conn: sqlite3.Connection) -> dict[str, dict[str, object]]:
    """Return recorded freshness entries keyed by `dataset_key`."""
    try:
        rows = conn.execute(
            "SELECT dataset_key, dataset_group, source, as_of, sla_sessions, "
            "state, last_error, updated_at FROM dataset_freshness"
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {str(row["dataset_key"]): dict(row) for row in rows}


def prune_freshness_except(conn: sqlite3.Connection, keep_keys: set[str]) -> int:
    """Delete `dataset_freshness` rows whose `dataset_key` is outside `keep_keys`."""
    try:
        existing = [
            str(row[0])
            for row in conn.execute("SELECT dataset_key FROM dataset_freshness").fetchall()
        ]
    except sqlite3.OperationalError:
        return 0
    obsolete = [key for key in existing if key not in keep_keys]
    if not obsolete:
        return 0
    else:
        pass
    chunk_size = 400
    for idx in range(0, len(obsolete), chunk_size):
        chunk = obsolete[idx : idx + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        conn.execute(
            f"DELETE FROM dataset_freshness WHERE dataset_key IN ({placeholders})",
            chunk,
        )
    return len(obsolete)


def bars_as_of_map(
    conn: sqlite3.Connection, symbols: list[str]
) -> dict[str, tuple[str | None, str | None]]:
    """Latest bar `(date, source)` for each requested symbol via indexed right-edge PK seeks."""
    if not symbols:
        return {}
    else:
        pass
    out: dict[str, tuple[str | None, str | None]] = {sym: (None, None) for sym in symbols}
    sql = "SELECT date, source FROM daily_bars WHERE symbol = ? ORDER BY date DESC LIMIT 1"
    cur = conn.cursor()
    cur.row_factory = None
    try:
        for sym in dict.fromkeys(symbols):
            row = cur.execute(sql, (sym,)).fetchone()
            if row is not None:
                out[sym] = (str(row[0]), str(row[1]))
            else:
                pass
    finally:
        cur.close()
    return out


def series_as_of_map(
    conn: sqlite3.Connection, keys: list[str]
) -> dict[str, tuple[str | None, str | None]]:
    """Latest series observation `(date, source)` for each requested series via PK seeks."""
    if not keys:
        return {}
    else:
        pass
    out: dict[str, tuple[str | None, str | None]] = {key: (None, None) for key in keys}
    sql = "SELECT date, source FROM series_points WHERE series = ? ORDER BY date DESC LIMIT 1"
    cur = conn.cursor()
    cur.row_factory = None
    try:
        for key in dict.fromkeys(keys):
            row = cur.execute(sql, (key,)).fetchone()
            if row is not None:
                out[key] = (str(row[0]), str(row[1]))
            else:
                pass
    finally:
        cur.close()
    return out


def cot_as_of_map(conn: sqlite3.Connection) -> dict[str, str | None]:
    """Latest COT report date per contract symbol."""
    rows = conn.execute("SELECT symbol, MAX(date) AS max_date FROM cot_snapshots GROUP BY symbol")
    return {str(row["symbol"]): str(row["max_date"]) for row in rows if row["max_date"]}


def etf_holdings_as_of_map(conn: sqlite3.Connection, etfs: list[str]) -> dict[str, str | None]:
    """Latest holdings snapshot date (`as_of` or `fetched_at[:10]`) per ETF."""
    if not etfs:
        return {}
    else:
        pass
    placeholders = ",".join("?" for _ in etfs)
    out: dict[str, str | None] = {}
    rows = conn.execute(
        f"SELECT etf, MAX(as_of) AS max_as_of, MAX(fetched_at) AS max_at FROM etf_holdings "
        f"WHERE etf IN ({placeholders}) GROUP BY etf",
        etfs,
    ).fetchall()
    for row in rows:
        raw_as_of = str(row["max_as_of"]).strip()[:10] if row["max_as_of"] else ""
        if len(raw_as_of) == 10:
            out[str(row["etf"])] = raw_as_of
        elif row["max_at"]:
            out[str(row["etf"])] = str(row["max_at"])[:10]
        else:
            pass
    return out


def fundamentals_as_of_map(conn: sqlite3.Connection, symbols: list[str]) -> dict[str, str | None]:
    """Latest fundamentals filing/fetch date (`YYYY-MM-DD`) per symbol (EDGAR or legacy FMP)."""
    if not symbols:
        return {}
    else:
        pass
    placeholders = ",".join("?" for _ in symbols)
    out: dict[str, str | None] = {sym: None for sym in symbols}
    rows = conn.execute(
        f"SELECT symbol, MAX(fetched_at) AS max_at FROM fundamentals "
        f"WHERE symbol IN ({placeholders}) GROUP BY symbol",
        symbols,
    ).fetchall()
    for row in rows:
        if row["max_at"]:
            out[str(row["symbol"])] = str(row["max_at"])[:10]
        else:
            pass
    try:
        edgar_rows = conn.execute(
            f"SELECT symbol, MAX(filed) AS max_filed FROM financial_facts "
            f"WHERE symbol IN ({placeholders}) GROUP BY symbol",
            symbols,
        ).fetchall()
    except sqlite3.OperationalError:
        edgar_rows = []
    for row in edgar_rows:
        if row["max_filed"]:
            out[str(row["symbol"])] = str(row["max_filed"])[:10]
        else:
            pass
    return out


def financial_facts_max_filed_map(
    conn: sqlite3.Connection, symbols: list[str]
) -> dict[str, str | None]:
    """Latest SEC `filed` date in `financial_facts` per symbol via indexed right-edge seeks."""
    if not symbols:
        return {}
    else:
        pass
    sql = "SELECT filed FROM financial_facts WHERE symbol = ? ORDER BY filed DESC LIMIT 1"
    out: dict[str, str | None] = {}
    cur = conn.cursor()
    cur.row_factory = None
    try:
        for sym in dict.fromkeys(symbols):
            try:
                row = cur.execute(sql, (sym,)).fetchone()
            except sqlite3.OperationalError:
                return out
            if row is not None and row[0]:
                out[sym] = str(row[0])[:10]
            else:
                pass
    finally:
        cur.close()
    return out


def instrument_kind(conn: sqlite3.Connection, symbol: str) -> str | None:
    row = conn.execute("SELECT kind FROM instruments WHERE symbol = ?", (symbol,)).fetchone()
    return str(row[0]) if row else None


def delete_orphan_instrument(conn: sqlite3.Connection, symbol: str) -> bool:
    """Delete an `instruments` row only when no runtime table holds any data for `symbol`."""
    ref_queries = (
        ("SELECT 1 FROM daily_bars WHERE symbol = ? LIMIT 1", (symbol,)),
        ("SELECT 1 FROM watchlist WHERE symbol = ? LIMIT 1", (symbol,)),
        ("SELECT 1 FROM valuation_dossiers WHERE symbol = ? LIMIT 1", (symbol,)),
        ("SELECT 1 FROM financial_facts WHERE symbol = ? LIMIT 1", (symbol,)),
        ("SELECT 1 FROM fundamentals WHERE symbol = ? LIMIT 1", (symbol,)),
        ("SELECT 1 FROM edgar_submissions WHERE symbol = ? LIMIT 1", (symbol,)),
        ("SELECT 1 FROM estimate_snapshots WHERE symbol = ? LIMIT 1", (symbol,)),
        ("SELECT 1 FROM earnings_calendar WHERE symbol = ? LIMIT 1", (symbol,)),
        ("SELECT 1 FROM flow_snapshots WHERE symbol = ? LIMIT 1", (symbol,)),
        ("SELECT 1 FROM holder_snapshots WHERE symbol = ? LIMIT 1", (symbol,)),
        ("SELECT 1 FROM insider_prints WHERE symbol = ? LIMIT 1", (symbol,)),
        ("SELECT 1 FROM valuation_snapshots WHERE symbol = ? LIMIT 1", (symbol,)),
        ("SELECT 1 FROM etf_holdings WHERE etf = ? OR asset = ? LIMIT 1", (symbol, symbol)),
    )
    for sql, params in ref_queries:
        if conn.execute(sql, params).fetchone() is not None:
            return False
        else:
            pass
    cur = conn.execute("DELETE FROM instruments WHERE symbol = ?", (symbol,))
    if cur.rowcount > 0:
        conn.execute("DELETE FROM dataset_freshness WHERE dataset_key = ?", (symbol,))
        return True
    else:
        return False


def has_earnings_between(
    conn: sqlite3.Connection,
    symbol: str,
    start_exclusive: str,
    end_inclusive: str,
) -> bool:
    """Return True if an earnings date falls in `(start_exclusive, end_inclusive]`."""
    row = conn.execute(
        "SELECT 1 FROM earnings_calendar "
        "WHERE symbol = ? AND report_date > ? AND report_date <= ? LIMIT 1",
        (symbol, start_exclusive, end_inclusive),
    ).fetchone()
    return row is not None


SEC_PERIODIC_FORMS: tuple[str, ...] = ("10-Q", "10-K", "10-Q/A", "10-K/A")


def has_sec_filing_between(
    conn: sqlite3.Connection,
    symbol: str,
    start_exclusive: str,
    end_inclusive: str,
) -> bool:
    """Return True if a 10-Q/10-K SEC filing has `filed` in `(start_exclusive, end_inclusive]`.

    Checks both `edgar_submissions` (newly detected filings before facts sync) and
    `financial_facts` (historical point-in-time filings under `?as_of=` replay).
    """
    placeholders = ",".join("?" for _ in SEC_PERIODIC_FORMS)
    try:
        sub_row = conn.execute(
            f"SELECT 1 FROM edgar_submissions "
            f"WHERE symbol = ? AND latest_form IN ({placeholders}) "
            f"AND latest_filed > ? AND latest_filed <= ? LIMIT 1",
            (symbol, *SEC_PERIODIC_FORMS, start_exclusive, end_inclusive),
        ).fetchone()
        if sub_row is not None:
            return True
        else:
            pass
    except sqlite3.OperationalError:
        pass
    try:
        fact_row = conn.execute(
            f"SELECT 1 FROM financial_facts "
            f"WHERE symbol = ? AND form IN ({placeholders}) "
            f"AND filed > ? AND filed <= ? LIMIT 1",
            (symbol, *SEC_PERIODIC_FORMS, start_exclusive, end_inclusive),
        ).fetchone()
        return fact_row is not None
    except sqlite3.OperationalError:
        return False


_DOSSIER_COLUMNS = (
    "id, symbol, version, status, schema_version, content_json, content_sha256, "
    "source_label, research_as_of, published_at, price_at_publish, price_as_of_at_publish, "
    "delta_summary_json, critic_json, trigger_reason, reviewed_at, review_note"
)
_DOSSIER_COLUMNS_D = (
    "d.id, d.symbol, d.version, d.status, d.schema_version, d.content_json, "
    "d.content_sha256, d.source_label, d.research_as_of, d.published_at, "
    "d.price_at_publish, d.price_as_of_at_publish, "
    "d.delta_summary_json, d.critic_json, d.trigger_reason, d.reviewed_at, d.review_note"
)


def get_active_dossier(conn: sqlite3.Connection, symbol: str) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT {_DOSSIER_COLUMNS} "
        "FROM valuation_dossiers WHERE symbol = ? AND status = 'active' "
        "ORDER BY version DESC LIMIT 1",
        (symbol,),
    ).fetchone()


def get_latest_dossier(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    statuses: Sequence[str] | None = None,
) -> sqlite3.Row | None:
    if statuses:
        ph = ",".join("?" for _ in statuses)
        return conn.execute(
            f"SELECT {_DOSSIER_COLUMNS} "
            f"FROM valuation_dossiers WHERE symbol = ? AND status IN ({ph}) "
            "ORDER BY version DESC LIMIT 1",
            (symbol, *statuses),
        ).fetchone()
    else:
        return conn.execute(
            f"SELECT {_DOSSIER_COLUMNS} "
            "FROM valuation_dossiers WHERE symbol = ? ORDER BY version DESC LIMIT 1",
            (symbol,),
        ).fetchone()


def get_dossier_version(conn: sqlite3.Connection, symbol: str, version: int) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT {_DOSSIER_COLUMNS} FROM valuation_dossiers WHERE symbol = ? AND version = ?",
        (symbol, version),
    ).fetchone()


def list_dossier_versions(conn: sqlite3.Connection, symbol: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            f"SELECT {_DOSSIER_COLUMNS} "
            "FROM valuation_dossiers WHERE symbol = ? ORDER BY version DESC",
            (symbol,),
        )
    )


def list_latest_dossiers(
    conn: sqlite3.Connection, *, include_archived: bool = False
) -> list[sqlite3.Row]:
    """Return latest active dossier per symbol; optionally include latest archived."""
    if not include_archived:
        return list(
            conn.execute(
                f"SELECT {_DOSSIER_COLUMNS} "
                "FROM valuation_dossiers WHERE status = 'active' ORDER BY symbol ASC, version DESC"
            )
        )
    else:
        return list(
            conn.execute(
                f"SELECT {_DOSSIER_COLUMNS_D} "
                "FROM valuation_dossiers AS d "
                "JOIN (SELECT symbol, MAX(version) AS max_ver FROM valuation_dossiers "
                "      WHERE status IN ('active', 'archived') GROUP BY symbol) AS latest "
                "  ON d.symbol = latest.symbol AND d.version = latest.max_ver "
                "WHERE d.status IN ('active', 'archived') "
                "ORDER BY d.symbol ASC"
            )
        )


def list_pending_dossiers(
    conn: sqlite3.Connection,
    *,
    symbol: str | None = None,
) -> list[sqlite3.Row]:
    """Return all `pending_review` dossiers ordered newest-first."""
    if symbol is not None and symbol.strip():
        return list(
            conn.execute(
                f"SELECT {_DOSSIER_COLUMNS} "
                "FROM valuation_dossiers WHERE status = 'pending_review' AND symbol = ? "
                "ORDER BY published_at DESC, version DESC",
                (symbol.strip().upper(),),
            )
        )
    else:
        return list(
            conn.execute(
                f"SELECT {_DOSSIER_COLUMNS} "
                "FROM valuation_dossiers WHERE status = 'pending_review' "
                "ORDER BY published_at DESC, symbol ASC, version DESC"
            )
        )


def insert_dossier_version(
    conn: sqlite3.Connection,
    *,
    symbol: str,
    schema_version: str,
    content_json: str,
    content_sha256: str,
    source_label: str,
    research_as_of: str,
    published_at: str,
    price_at_publish: float | None,
    price_as_of_at_publish: str | None,
    next_version: int | None = None,
    status: str = "active",
    delta_summary_json: str | None = None,
    critic_json: str | None = None,
    trigger_reason: str | None = None,
    reviewed_at: str | None = None,
    review_note: str | None = None,
) -> sqlite3.Row:
    """Append a new dossier version (`active` supersedes prior; `pending_review` preserves it)."""
    if status not in ("active", "pending_review"):
        raise ValueError(f"unsupported initial dossier status: {status!r}")
    else:
        pass
    if next_version is None:
        row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) FROM valuation_dossiers WHERE symbol = ?",
            (symbol,),
        ).fetchone()
        version_num = int(row[0]) + 1 if row is not None else 1
    else:
        version_num = next_version
    if status == "active":
        conn.execute(
            "UPDATE valuation_dossiers SET status = 'superseded' "
            "WHERE symbol = ? AND status = 'active'",
            (symbol,),
        )
    else:
        pass
    conn.execute(
        "INSERT INTO valuation_dossiers ("
        "symbol, version, status, schema_version, content_json, content_sha256, "
        "source_label, research_as_of, published_at, price_at_publish, price_as_of_at_publish, "
        "delta_summary_json, critic_json, trigger_reason, reviewed_at, review_note"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            symbol,
            version_num,
            status,
            schema_version,
            content_json,
            content_sha256,
            source_label,
            research_as_of,
            published_at,
            price_at_publish,
            price_as_of_at_publish,
            delta_summary_json,
            critic_json,
            trigger_reason,
            reviewed_at,
            review_note,
        ),
    )
    saved = get_dossier_version(conn, symbol, version_num)
    assert saved is not None
    return saved


def decide_dossier_version(
    conn: sqlite3.Connection,
    *,
    symbol: str,
    version: int,
    action: str,
    reviewed_at: str,
    review_note: str | None = None,
) -> tuple[sqlite3.Row | None, int | None]:
    """Atomically approve or reject/ignore a `pending_review` dossier version (caller commits).

    Returns `(updated_row, superseded_version)`. Returns `(None, None)` when `(symbol, version)`
    does not exist. Raises `ValueError` for invalid `action` or non-pending target status.
    """
    if action not in ("approve", "reject", "ignore"):
        raise ValueError(f"unsupported dossier decision action: {action!r}")
    else:
        pass
    sym = symbol.strip().upper()
    ver = int(version)
    target = get_dossier_version(conn, sym, ver)
    if target is None:
        return None, None
    else:
        pass
    cur_status = str(target["status"])
    if cur_status != "pending_review":
        raise ValueError(f"status_not_pending:{cur_status}")
    else:
        pass

    superseded_ver: int | None = None
    if action == "approve":
        prior = get_active_dossier(conn, sym)
        if prior is not None:
            superseded_ver = int(prior["version"])
        else:
            pass
        conn.execute(
            "UPDATE valuation_dossiers SET status = 'superseded' "
            "WHERE symbol = ? AND status = 'active'",
            (sym,),
        )
        conn.execute(
            "UPDATE valuation_dossiers "
            "SET status = 'active', reviewed_at = ?, review_note = ? "
            "WHERE symbol = ? AND version = ? AND status = 'pending_review'",
            (reviewed_at, review_note, sym, ver),
        )
    else:
        conn.execute(
            "UPDATE valuation_dossiers "
            "SET status = 'rejected', reviewed_at = ?, review_note = ? "
            "WHERE symbol = ? AND version = ? AND status = 'pending_review'",
            (reviewed_at, review_note, sym, ver),
        )
    updated = get_dossier_version(conn, sym, ver)
    assert updated is not None
    return updated, superseded_ver


def archive_dossier(conn: sqlite3.Connection, symbol: str) -> int:
    """Soft-archive the active dossier version for `symbol`, preserving version history."""
    cur = conn.execute(
        "UPDATE valuation_dossiers SET status = 'archived' WHERE symbol = ? AND status = 'active'",
        (symbol,),
    )
    return cur.rowcount


def purge_dossier(conn: sqlite3.Connection, symbol: str) -> int:
    """Hard-delete all dossier versions for `symbol`."""
    cur = conn.execute("DELETE FROM valuation_dossiers WHERE symbol = ?", (symbol,))
    return cur.rowcount


def _validate_dividend_rows(
    symbol: str,
    start_date: str,
    end_date: str,
    dividends: Iterable[tuple[str, float]],
    source: str,
    fetched_at: str,
) -> list[tuple[str, str, float, str, str]]:
    if len(start_date) != 10 or len(end_date) != 10 or start_date > end_date:
        raise ValueError(f"invalid dividend coverage window: {start_date!r}..{end_date!r}")
    else:
        pass
    rows: list[tuple[str, str, float, str, str]] = []
    for ex_date, raw_amount in dividends:
        amt = float(raw_amount)
        if not math.isfinite(amt) or amt <= 0.0:
            raise ValueError(
                f"invalid dividend cash_amount for {symbol} on {ex_date}: {raw_amount}"
            )
        else:
            pass
        if ex_date < start_date or ex_date > end_date:
            raise ValueError(
                f"dividend ex_date {ex_date} outside coverage [{start_date}, {end_date}]"
            )
        else:
            pass
        rows.append((symbol, ex_date, amt, source, fetched_at))
    return rows


def replace_dividends(
    conn: sqlite3.Connection,
    symbol: str,
    synced_from: str,
    synced_to: str,
    dividends: Iterable[tuple[str, float]],
    source: str,
    fetched_at: str,
) -> int:
    """Atomically replace all dividend facts and coverage for `symbol` (caller commits).

    Uses plain `INSERT` (never `OR REPLACE`) so duplicate `ex_date` collisions raise
    `sqlite3.IntegrityError` rather than silently dropping a cash distribution.
    """
    sym = symbol.strip().upper()
    rows = _validate_dividend_rows(sym, synced_from, synced_to, dividends, source, fetched_at)
    conn.execute("DELETE FROM dividends WHERE symbol = ?", (sym,))
    if rows:
        conn.executemany(
            "INSERT INTO dividends (symbol, ex_date, cash_amount, source, fetched_at) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )
    else:
        pass
    conn.execute(
        "INSERT INTO dividend_coverage (symbol, synced_from, synced_to, source, fetched_at) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT (symbol) DO UPDATE SET synced_from = excluded.synced_from, "
        "synced_to = excluded.synced_to, source = excluded.source, "
        "fetched_at = excluded.fetched_at",
        (sym, synced_from, synced_to, source, fetched_at),
    )
    return len(rows)


def replace_dividends_in_range(
    conn: sqlite3.Connection,
    symbol: str,
    start_date: str,
    end_date: str,
    dividends: Iterable[tuple[str, float]],
    source: str,
    fetched_at: str,
) -> int:
    """Replace dividend facts within `[start_date, end_date]` and extend contiguous coverage.

    Raises `ValueError("non_contiguous_dividend_coverage_gap")` if an existing coverage
    window does not overlap or touch `[start_date, end_date]` (never merges disjoint ranges).
    Caller owns transaction commit.
    """
    sym = symbol.strip().upper()
    rows = _validate_dividend_rows(sym, start_date, end_date, dividends, source, fetched_at)
    existing = get_dividend_coverage(conn, sym)
    if existing is not None:
        prev_from, prev_to, _ = existing
        s_dt = date.fromisoformat(start_date)
        e_dt = date.fromisoformat(end_date)
        pf_dt = date.fromisoformat(prev_from)
        pt_dt = date.fromisoformat(prev_to)
        if s_dt > pt_dt + timedelta(days=1) or e_dt < pf_dt - timedelta(days=1):
            raise ValueError(
                f"non_contiguous_dividend_coverage_gap: {sym} existing={prev_from}..{prev_to} "
                f"new={start_date}..{end_date}"
            )
        else:
            pass
        new_from = min(prev_from, start_date)
        new_to = max(prev_to, end_date)
    else:
        new_from = start_date
        new_to = end_date

    conn.execute(
        "DELETE FROM dividends WHERE symbol = ? AND ex_date >= ? AND ex_date <= ?",
        (sym, start_date, end_date),
    )
    if rows:
        conn.executemany(
            "INSERT INTO dividends (symbol, ex_date, cash_amount, source, fetched_at) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )
    else:
        pass
    conn.execute(
        "INSERT INTO dividend_coverage (symbol, synced_from, synced_to, source, fetched_at) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT (symbol) DO UPDATE SET synced_from = excluded.synced_from, "
        "synced_to = excluded.synced_to, source = excluded.source, "
        "fetched_at = excluded.fetched_at",
        (sym, new_from, new_to, source, fetched_at),
    )
    return len(rows)


def clear_dividends(conn: sqlite3.Connection, symbol: str) -> None:
    """Invalidate stored dividends & coverage for `symbol` (e.g. after Massive split-heal)."""
    sym = symbol.strip().upper()
    conn.execute("DELETE FROM dividends WHERE symbol = ?", (sym,))
    conn.execute("DELETE FROM dividend_coverage WHERE symbol = ?", (sym,))


def get_dividends(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[tuple[str, float]]:
    """Return sorted `(ex_date, cash_amount)` tuples for `symbol`."""
    sym = symbol.strip().upper()
    clauses = ["symbol = ?"]
    params: list[Any] = [sym]
    if start_date is not None:
        clauses.append("ex_date >= ?")
        params.append(start_date)
    else:
        pass
    if end_date is not None:
        clauses.append("ex_date <= ?")
        params.append(end_date)
    else:
        pass
    sql = (
        f"SELECT ex_date, cash_amount FROM dividends WHERE {' AND '.join(clauses)} ORDER BY ex_date"
    )
    return [(str(r[0]), float(r[1])) for r in conn.execute(sql, params)]


def get_dividend_coverage(conn: sqlite3.Connection, symbol: str) -> tuple[str, str, str] | None:
    """Return `(synced_from, synced_to, source)` for `symbol`, or None if never synced."""
    sym = symbol.strip().upper()
    row = conn.execute(
        "SELECT synced_from, synced_to, source FROM dividend_coverage WHERE symbol = ?",
        (sym,),
    ).fetchone()
    if row is None:
        return None
    else:
        return str(row[0]), str(row[1]), str(row[2])


# ---------------------------------------------------------------------------
# Declarative Strategies & Append-Only 4-Trigger `strategy_trials` Ledger (v3.3-p2b)
# ---------------------------------------------------------------------------

STRATEGIES_TRIGGER_SQL: dict[str, str] = {
    "trg_strategies_immutable_spec": (
        "CREATE TRIGGER trg_strategies_immutable_spec "
        "BEFORE UPDATE ON strategies "
        "WHEN NEW.id IS NOT OLD.id "
        "OR NEW.key IS NOT OLD.key "
        "OR NEW.version IS NOT OLD.version "
        "OR NEW.spec_hash IS NOT OLD.spec_hash "
        "OR NEW.definition_json IS NOT OLD.definition_json "
        "OR NEW.created_at IS NOT OLD.created_at "
        "BEGIN SELECT RAISE(ABORT, 'strategies identity and definition are immutable'); END"
    ),
    "trg_strategies_no_delete": (
        "CREATE TRIGGER trg_strategies_no_delete "
        "BEFORE DELETE ON strategies "
        "BEGIN SELECT RAISE(ABORT, "
        "'strategies rows are immutable; unpublish instead of delete'); END"
    ),
    "trg_strategies_no_replace": (
        "CREATE TRIGGER trg_strategies_no_replace "
        "BEFORE INSERT ON strategies "
        "WHEN EXISTS (SELECT 1 FROM strategies "
        "WHERE id = NEW.id OR (key = NEW.key AND version = NEW.version) "
        "OR (NEW.status = 'promoted' AND key = NEW.key AND status = 'promoted')) "
        "BEGIN SELECT RAISE(ABORT, 'strategies version is immutable: REPLACE is forbidden'); END"
    ),
    "trg_strategies_promote_requires_trial_insert": (
        "CREATE TRIGGER trg_strategies_promote_requires_trial_insert "
        "BEFORE INSERT ON strategies "
        "WHEN NEW.status = 'promoted' AND NOT EXISTS (SELECT 1 FROM strategy_trials "
        "WHERE spec_hash = NEW.spec_hash "
        "AND protocol_version IN ('strategy-proto-v1.0', 'strategy-proto-v1.1', "
        "'strategy-proto-v1.2', 'strategy-proto-v1.3', 'strategy-proto-v1.4', "
        "'strategy-proto-v1.5', 'strategy-proto-v1.6') "
        "AND oos_start = '2022-12-01' AND verdict = 'promotable' "
        "AND mode = 'promote_check' AND dev_pass = 1 AND fdr_pass = 1 AND oos_pass = 1 "
        "AND data_tier = 'tradeable_etf' AND survivorship_unverified = 0 "
        "AND evidence_grade = 'dev_significant_oos_consistent') "
        "BEGIN SELECT RAISE(ABORT, 'strategies promotion requires a verified promotable trial'); "
        "END"
    ),
    "trg_strategies_promote_requires_trial_update": (
        "CREATE TRIGGER trg_strategies_promote_requires_trial_update "
        "BEFORE UPDATE OF status ON strategies "
        "WHEN NEW.status = 'promoted' "
        "BEGIN SELECT CASE "
        "WHEN EXISTS (SELECT 1 FROM strategies "
        "WHERE key = NEW.key AND status = 'promoted' AND id != NEW.id) "
        "THEN RAISE(ABORT, 'strategies promotion conflict: another version is promoted') "
        "WHEN NOT EXISTS (SELECT 1 FROM strategy_trials "
        "WHERE spec_hash = NEW.spec_hash "
        "AND protocol_version IN ('strategy-proto-v1.0', 'strategy-proto-v1.1', "
        "'strategy-proto-v1.2', 'strategy-proto-v1.3', 'strategy-proto-v1.4', "
        "'strategy-proto-v1.5', 'strategy-proto-v1.6') "
        "AND oos_start = '2022-12-01' AND verdict = 'promotable' "
        "AND mode = 'promote_check' AND dev_pass = 1 AND fdr_pass = 1 AND oos_pass = 1 "
        "AND data_tier = 'tradeable_etf' AND survivorship_unverified = 0 "
        "AND evidence_grade = 'dev_significant_oos_consistent') "
        "THEN RAISE(ABORT, 'strategies promotion requires a verified promotable trial') "
        "END; END"
    ),
}

STRATEGY_TRIAL_TRIGGER_SQL: dict[str, str] = {
    "trg_strategy_trials_no_update": (
        "CREATE TRIGGER trg_strategy_trials_no_update BEFORE UPDATE ON strategy_trials "
        "BEGIN SELECT RAISE(ABORT, 'strategy_trials is append-only'); END"
    ),
    "trg_strategy_trials_no_delete": (
        "CREATE TRIGGER trg_strategy_trials_no_delete BEFORE DELETE ON strategy_trials "
        "BEGIN SELECT RAISE(ABORT, 'strategy_trials is append-only'); END"
    ),
    "trg_strategy_trials_family_immutable": (
        "CREATE TRIGGER trg_strategy_trials_family_immutable BEFORE INSERT ON strategy_trials "
        "WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE spec_hash = NEW.spec_hash "
        "AND protocol_version = NEW.protocol_version "
        "AND hypothesis_family != NEW.hypothesis_family) "
        "BEGIN SELECT RAISE(ABORT, 'strategy spec_hash hypothesis_family is immutable'); END"
    ),
    "trg_strategy_trials_append_only_insert": (
        "CREATE TRIGGER trg_strategy_trials_append_only_insert BEFORE INSERT ON strategy_trials "
        "BEGIN SELECT CASE "
        "WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE id = NEW.id) "
        "THEN RAISE(ABORT, 'strategy_trials is append-only: REPLACE is forbidden') "
        "WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE row_hash = NEW.row_hash) "
        "THEN RAISE(ABORT, 'strategy_trials is append-only: duplicate row_hash is forbidden') "
        "WHEN NEW.id != -1 "
        "THEN RAISE(ABORT, 'strategy_trials is append-only: explicit id is forbidden') "
        "WHEN NEW.protocol_version NOT IN ('strategy-proto-v1.0', 'strategy-proto-v1.1', "
        "'strategy-proto-v1.2', 'strategy-proto-v1.3', 'strategy-proto-v1.4', "
        "'strategy-proto-v1.5', 'strategy-proto-v1.6') "
        "THEN RAISE(ABORT, 'strategy_trials unsupported protocol_version') "
        "WHEN NEW.is_first_for_hash = 1 AND EXISTS (SELECT 1 FROM strategy_trials "
        "WHERE spec_hash = NEW.spec_hash AND protocol_version = NEW.protocol_version "
        "AND is_first_for_hash = 1) "
        "THEN RAISE(ABORT, 'strategy_trials duplicate is_first_for_hash for protocol_version') "
        "WHEN NEW.prev_row_hash IS NOT "
        "(SELECT row_hash FROM strategy_trials ORDER BY id DESC LIMIT 1) "
        "THEN RAISE(ABORT, 'strategy_trials hash chain mismatch on insert') "
        "END; END"
    ),
}

STRATEGY_TRIAL_TRIGGERS: tuple[str, ...] = tuple(STRATEGY_TRIAL_TRIGGER_SQL.keys())

_STRATEGY_TRIAL_HASH_COLUMNS: tuple[str, ...] = (
    "created_at",
    "engine_version",
    "protocol_version",
    "spec_hash",
    "spec_json",
    "hypothesis_family",
    "objective_enum",
    "mode",
    "actor",
    "actor_id",
    "strategy_id",
    "data_fingerprint",
    "data_tier",
    "survivorship_unverified",
    "dev_start",
    "dev_end",
    "oos_start",
    "oos_end",
    "n_sessions_dev",
    "n_sessions_oos",
    "stat_obs",
    "p_value",
    "n_perm",
    "perm_seed",
    "is_first_for_hash",
    "fdr_m",
    "fdr_threshold",
    "fdr_pass",
    "dev_pass",
    "oos_pass",
    "oos_peek_count",
    "verdict",
    "evidence_grade",
    "lineage_json",
    "python_version",
    "report_json",
)


def compute_strategy_trial_row_hash(
    prev_row_hash: str | None,
    fields: Mapping[str, Any],
) -> str:
    """Compute domain-separated SHA-256 chain digest for one `strategy_trials` row."""
    payload: dict[str, Any] = {
        "table": "strategy_trials",
        "prev_row_hash": prev_row_hash,
    }
    for col in _STRATEGY_TRIAL_HASH_COLUMNS:
        payload[col] = _norm_trial_field(col, fields.get(col), table_name="strategy_trials")
    return hashlib.sha256(verify_core.canonical_json(payload).encode("utf-8")).hexdigest()


def _verify_definition_matches_spec_hash(definition_json: str, spec_hash: str) -> None:
    """Bind `strategies.definition_json` cryptographically to `spec_hash`."""
    parsed = sp.parse_strategy_spec_json(definition_json)
    actual_hash = parsed.spec_hash()
    if actual_hash != spec_hash:
        raise ValueError(
            f"strategy_spec_hash_mismatch: expected {actual_hash[:12]}, got {spec_hash[:12]}"
        )
    else:
        pass


def _assert_strategy_can_be_promoted(
    conn: sqlite3.Connection,
    spec_hash: str,
    definition_json: str,
) -> None:
    """Enforce that `strategies.status = 'promoted'` is bound to definition + promotable trial."""
    _verify_definition_matches_spec_hash(definition_json, spec_hash)
    chain_ok, chain_errs = verify_strategy_trial_chain(conn)
    if not chain_ok:
        raise ValueError(f"strategy_trial_chain_invalid: {'; '.join(chain_errs[:3])}")
    else:
        pass
    active_protos = sorted(sp.ACTIVE_WRITE_PROTOCOL_VERSIONS)
    proto_ph = ",".join("?" * len(active_protos))
    prom_row = conn.execute(
        "SELECT id FROM strategy_trials "
        f"WHERE spec_hash = ? AND protocol_version IN ({proto_ph}) AND oos_start = ? "
        "AND verdict = 'promotable' AND mode = 'promote_check' "
        "AND dev_pass = 1 AND fdr_pass = 1 AND oos_pass = 1 "
        "AND data_tier = 'tradeable_etf' AND survivorship_unverified = 0 "
        "AND evidence_grade = 'dev_significant_oos_consistent' "
        "ORDER BY id DESC LIMIT 1",
        (spec_hash, *active_protos, verify_core.FINAL_OOS_START),
    ).fetchone()
    if prom_row is None:
        raise ValueError(
            f"strategy_promote_requires_promotable_trial: spec_hash {spec_hash[:12]} "
            "has no verified promotable strategy_trials record"
        )
    else:
        pass


def create_strategy_version(
    conn: sqlite3.Connection,
    *,
    key: str,
    spec_hash: str,
    definition_json: str,
    created_at: str,
    status: str = "draft",
    updated_at: str | None = None,
    latest_report_json: str | None = None,
) -> sqlite3.Row:
    """Create the next monotonically versioned row for `strategies.key` (caller commits)."""
    cleaned_key = key.strip()
    if not cleaned_key:
        raise ValueError("strategy key must be non-empty")
    else:
        pass
    _verify_definition_matches_spec_hash(definition_json, spec_hash)
    if status == "promoted":
        _assert_strategy_can_be_promoted(conn, spec_hash, definition_json)
    else:
        pass
    row = conn.execute(
        "SELECT COALESCE(MAX(version), 0) FROM strategies WHERE key = ?",
        (cleaned_key,),
    ).fetchone()
    next_version = int(row[0]) + 1 if row is not None else 1
    ts_upd = created_at if updated_at is None else updated_at
    cur = conn.execute(
        "INSERT INTO strategies "
        "(key, version, spec_hash, status, definition_json, latest_report_json, "
        "created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            cleaned_key,
            next_version,
            spec_hash,
            status,
            definition_json,
            latest_report_json,
            created_at,
            ts_upd,
        ),
    )
    saved = conn.execute("SELECT * FROM strategies WHERE id = ?", (cur.lastrowid,)).fetchone()
    assert saved is not None
    return saved


def get_strategy(conn: sqlite3.Connection, strategy_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM strategies WHERE id = ?", (strategy_id,)).fetchone()


def get_latest_strategy_by_key(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM strategies WHERE key = ? ORDER BY version DESC LIMIT 1",
        (key.strip(),),
    ).fetchone()


def list_strategies(
    conn: sqlite3.Connection,
    *,
    key: str | None = None,
    status: str | None = None,
    include_archived: bool = False,
    limit: int = 200,
) -> list[sqlite3.Row]:
    clauses: list[str] = []
    params: list[Any] = []
    if key is not None:
        clauses.append("key = ?")
        params.append(key.strip())
    else:
        pass
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    elif not include_archived:
        clauses.append("status NOT IN ('archived', 'archived_legacy_protocol')")
    else:
        pass
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    safe_limit = max(1, min(int(limit), 1000))
    params.append(safe_limit)
    return list(
        conn.execute(
            f"SELECT * FROM strategies {where_sql} ORDER BY key ASC, version DESC LIMIT ?",
            params,
        )
    )


def archive_strategy(
    conn: sqlite3.Connection,
    *,
    strategy_id: int,
    updated_at: str,
    target_status: str = "archived",
) -> sqlite3.Row | None:
    """Soft-archive a strategy row without deleting it (preserves `trg_strategies_no_delete`)."""
    if target_status not in ("archived", "archived_legacy_protocol"):
        raise ValueError(f"unsupported archive target_status: {target_status!r}")
    else:
        pass
    existing = get_strategy(conn, strategy_id)
    if existing is None:
        return None
    else:
        pass
    if str(existing["status"]) == "promoted":
        raise ValueError("已晋升策略禁止直接归档，请先执行下线（unpublish）")
    else:
        pass
    if str(existing["status"]) == target_status:
        return existing
    else:
        pass
    conn.execute(
        "UPDATE strategies SET status = ?, updated_at = ? WHERE id = ?",
        (target_status, updated_at, strategy_id),
    )
    return get_strategy(conn, strategy_id)


def count_registered_strategy_breakdown(
    conn: sqlite3.Connection,
    *,
    include_spec_hash: str | None = None,
) -> dict[str, int]:
    """Unconditionally count EVERY registered strategy/trial row for DSR `M` (no filters!).

    Never excludes `archived`, `archived_legacy_protocol`, `unpublished`, or any legacy
    `protocol_version` so retiring/archiving strategies can NEVER lower `M` or inflate DSR.
    """
    r_strat = conn.execute("SELECT COUNT(*) FROM strategies").fetchone()
    total_strategies = int(r_strat[0]) if r_strat is not None else 0
    r_trial = conn.execute("SELECT COUNT(DISTINCT spec_hash) FROM strategy_trials").fetchone()
    total_trial_hashes = int(r_trial[0]) if r_trial is not None else 0
    r_union = conn.execute(
        "SELECT COUNT(*) FROM ("
        "SELECT spec_hash FROM strategies UNION SELECT spec_hash FROM strategy_trials"
        ")"
    ).fetchone()
    union_hashes = int(r_union[0]) if r_union is not None else 0
    if include_spec_hash:
        exists_row = conn.execute(
            "SELECT 1 FROM strategies WHERE spec_hash = ? "
            "UNION ALL "
            "SELECT 1 FROM strategy_trials WHERE spec_hash = ? LIMIT 1",
            (include_spec_hash, include_spec_hash),
        ).fetchone()
        if exists_row is None:
            union_hashes += 1
        else:
            pass
    else:
        pass
    dsr_m = max(1, union_hashes, total_strategies)
    return {
        "total_registered_strategies": total_strategies,
        "total_registered_trial_hashes": total_trial_hashes,
        "total_registered_union_hashes": union_hashes,
        "dsr_m_total_registered": dsr_m,
    }


def count_total_registered_strategy_trials(
    conn: sqlite3.Connection,
    *,
    include_spec_hash: str | None = None,
) -> int:
    """Return unconditional DSR `M` counting every registered strategy/trial row ever."""
    return count_registered_strategy_breakdown(
        conn,
        include_spec_hash=include_spec_hash,
    )["dsr_m_total_registered"]


def update_strategy_status(
    conn: sqlite3.Connection,
    strategy_id: int,
    status: str,
    updated_at: str,
) -> sqlite3.Row | None:
    existing = get_strategy(conn, strategy_id)
    if existing is None:
        return None
    else:
        pass
    if status == "promoted":
        _assert_strategy_can_be_promoted(
            conn, str(existing["spec_hash"]), str(existing["definition_json"])
        )
    else:
        pass
    conn.execute(
        "UPDATE strategies SET status = ?, updated_at = ? WHERE id = ?",
        (status, updated_at, strategy_id),
    )
    return get_strategy(conn, strategy_id)


def update_strategy_report(
    conn: sqlite3.Connection,
    strategy_id: int,
    latest_report_json: str,
    updated_at: str,
    *,
    status: str | None = None,
) -> sqlite3.Row | None:
    existing = get_strategy(conn, strategy_id)
    if existing is None:
        return None
    else:
        pass
    if status == "promoted":
        _assert_strategy_can_be_promoted(
            conn, str(existing["spec_hash"]), str(existing["definition_json"])
        )
    else:
        pass
    if status is not None:
        conn.execute(
            "UPDATE strategies SET latest_report_json = ?, status = ?, updated_at = ? WHERE id = ?",
            (latest_report_json, status, updated_at, strategy_id),
        )
    else:
        conn.execute(
            "UPDATE strategies SET latest_report_json = ?, updated_at = ? WHERE id = ?",
            (latest_report_json, updated_at, strategy_id),
        )
    return get_strategy(conn, strategy_id)


def list_strategy_trials(
    conn: sqlite3.Connection,
    *,
    spec_hash: str | None = None,
    hypothesis_family: str | None = None,
    protocol_version: str | None = None,
    limit: int = 200,
) -> list[sqlite3.Row]:
    """List `strategy_trials` newest-first with optional hash/family/protocol filters."""
    clauses: list[str] = []
    params: list[Any] = []
    if spec_hash is not None:
        clauses.append("spec_hash = ?")
        params.append(spec_hash)
    else:
        pass
    if hypothesis_family is not None:
        clauses.append("hypothesis_family = ?")
        params.append(hypothesis_family)
    else:
        pass
    if protocol_version is not None and protocol_version != "all":
        clauses.append("protocol_version = ?")
        params.append(protocol_version)
    else:
        pass
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    safe_limit = max(1, min(int(limit), 1000))
    params.append(safe_limit)
    return list(
        conn.execute(
            f"SELECT * FROM strategy_trials {where_sql} ORDER BY id DESC LIMIT ?",
            params,
        )
    )


def _fdr_pool_protocols(protocol_version: str) -> tuple[str, ...]:
    """Pool `v1.4`, `v1.5`, and `v1.6` together so upgrades never reset FDR or lineage."""
    if protocol_version in sp.POOLED_V14_PLUS_PROTOCOL_VERSIONS:
        return (
            sp.STRATEGY_PROTOCOL_VERSION_V1_4,
            sp.STRATEGY_PROTOCOL_VERSION_V1_5,
            sp.STRATEGY_PROTOCOL_VERSION_V1_6,
        )
    else:
        return (protocol_version,)


def _fdr_pool_key(protocol_version: str) -> str:
    """Canonical FDR/lineage pool bucket key (`v1.4+v1.5+v1.6` share one pool)."""
    if protocol_version in sp.POOLED_V14_PLUS_PROTOCOL_VERSIONS:
        return "v1.4+v1.5"
    else:
        return protocol_version


def list_strategy_fdr_registered_trials(
    conn: sqlite3.Connection,
    *,
    protocol_version: str = _DEFAULT_STRATEGY_PROTOCOL_VERSION,
) -> list[sqlite3.Row]:
    """Return `is_first_for_hash = 1` strategy trials with finite `p_value` for live FDR."""
    pool_protos = _fdr_pool_protocols(protocol_version)
    ph = ",".join("?" for _ in pool_protos)
    return list(
        conn.execute(
            "SELECT id, spec_hash, hypothesis_family, p_value, is_first_for_hash "
            "FROM strategy_trials "
            f"WHERE protocol_version IN ({ph}) AND is_first_for_hash = 1 AND p_value IS NOT NULL "
            "ORDER BY id ASC",
            pool_protos,
        )
    )


def has_first_strategy_trial_for_hash(
    conn: sqlite3.Connection,
    spec_hash: str,
    *,
    protocol_version: str = _DEFAULT_STRATEGY_PROTOCOL_VERSION,
) -> bool:
    row = conn.execute(
        "SELECT 1 FROM strategy_trials "
        "WHERE protocol_version = ? AND spec_hash = ? AND is_first_for_hash = 1 LIMIT 1",
        (protocol_version, spec_hash),
    ).fetchone()
    return row is not None


def get_strategy_family_oos_peek_count(
    conn: sqlite3.Connection,
    hypothesis_family: str,
    *,
    peer_families: Iterable[str] | None = None,
    spec_hash: str | None = None,
) -> int:
    fams = sorted({hypothesis_family, *(peer_families or ())})
    placeholders = ",".join("?" for _ in fams)
    if spec_hash is not None:
        row = conn.execute(
            "SELECT COUNT(*) FROM strategy_trials "
            "WHERE mode = 'promote_check' AND dev_pass = 1 AND fdr_pass = 1 "
            f"AND (hypothesis_family IN ({placeholders}) OR spec_hash = ?)",
            (*fams, spec_hash),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) FROM strategy_trials "
            "WHERE mode = 'promote_check' AND dev_pass = 1 AND fdr_pass = 1 "
            f"AND hypothesis_family IN ({placeholders})",
            tuple(fams),
        ).fetchone()
    return int(row[0]) if row is not None else 0


def get_strategy_family_combined_oos_peek_count(
    conn: sqlite3.Connection,
    hypothesis_family: str,
    *,
    peer_families: Iterable[str] | None = None,
    spec_hash: str | None = None,
) -> int:
    """Count strategy family OOS peeks PLUS distinct referenced upstream `event_trials` peeks."""
    strat_peeks = get_strategy_family_oos_peek_count(
        conn,
        hypothesis_family,
        peer_families=peer_families,
        spec_hash=spec_hash,
    )
    fams = sorted({hypothesis_family, *(peer_families or ())})
    placeholders = ",".join("?" for _ in fams)
    if spec_hash is not None:
        rows = list(
            conn.execute(
                "SELECT lineage_json FROM strategy_trials "
                f"WHERE hypothesis_family IN ({placeholders}) OR spec_hash = ?",
                (*fams, spec_hash),
            )
        )
    else:
        rows = list(
            conn.execute(
                "SELECT lineage_json FROM strategy_trials "
                f"WHERE hypothesis_family IN ({placeholders})",
                tuple(fams),
            )
        )
    ev_fams: set[str] = set()
    for r in rows:
        raw = r["lineage_json"]
        if not isinstance(raw, str):
            continue
        else:
            pass
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        else:
            pass
        items = obj.get("event_families")
        if not isinstance(items, list):
            continue
        else:
            pass
        for item in items:
            if isinstance(item, dict):
                ef = str(item.get("hypothesis_family", "")).strip()
                if ef:
                    ev_fams.add(ef)
                else:
                    pass
            else:
                pass
    ev_peeks = sum(get_family_oos_peek_count(conn, ef) for ef in sorted(ev_fams))
    return strat_peeks + ev_peeks


def count_strategy_lineage_peeks_for_event_family(
    conn: sqlite3.Connection,
    event_hypothesis_family: str,
) -> int:
    """Count OOS peeks consumed by `strategy_trials` referencing `event_hypothesis_family`.

    Closes the cross-table bidirectional OOS budget (`<= 3` peeks shared between upstream event
    families and downstream strategies referencing them) without mutating `event_trials`.
    """
    fam = event_hypothesis_family.strip()
    if not fam:
        return 0
    else:
        pass
    try:
        rows = list(
            conn.execute(
                "SELECT lineage_json FROM strategy_trials "
                "WHERE mode = 'promote_check' AND dev_pass = 1 AND fdr_pass = 1"
            )
        )
    except sqlite3.OperationalError:
        return 0
    count = 0
    for r in rows:
        raw = r["lineage_json"]
        if not isinstance(raw, str):
            continue
        else:
            pass
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        else:
            pass
        ev_fams = obj.get("event_families")
        if not isinstance(ev_fams, list):
            continue
        else:
            pass
        if any(
            isinstance(item, dict) and str(item.get("hypothesis_family", "")) == fam
            for item in ev_fams
        ):
            count += 1
        else:
            pass
    return count


def get_promoted_strategy_spec_in_family(
    conn: sqlite3.Connection,
    hypothesis_family: str,
    *,
    protocol_version: str = _DEFAULT_STRATEGY_PROTOCOL_VERSION,
) -> str | None:
    pool_protos = _fdr_pool_protocols(protocol_version)
    ph = ",".join("?" for _ in pool_protos)
    row = conn.execute(
        "SELECT spec_hash FROM strategy_trials "
        f"WHERE hypothesis_family = ? AND protocol_version IN ({ph}) AND verdict = 'promotable' "
        "ORDER BY id DESC LIMIT 1",
        (hypothesis_family, *pool_protos),
    ).fetchone()
    return str(row["spec_hash"]) if row is not None else None


def find_promotable_strategy_trial(
    conn: sqlite3.Connection,
    *,
    spec_hash: str,
    protocol_version: str | None = None,
) -> sqlite3.Row | None:
    if protocol_version is None:
        active_protos = sorted(sp.ACTIVE_WRITE_PROTOCOL_VERSIONS)
        ph = ",".join("?" for _ in active_protos)
        return conn.execute(
            "SELECT * FROM strategy_trials "
            f"WHERE spec_hash = ? AND protocol_version IN ({ph}) AND oos_start = ? "
            "AND verdict = 'promotable' AND mode = 'promote_check' "
            "AND dev_pass = 1 AND fdr_pass = 1 AND oos_pass = 1 "
            "AND data_tier = 'tradeable_etf' AND survivorship_unverified = 0 "
            "AND evidence_grade = 'dev_significant_oos_consistent' "
            "ORDER BY id DESC LIMIT 1",
            (spec_hash, *active_protos, verify_core.FINAL_OOS_START),
        ).fetchone()
    else:
        return conn.execute(
            "SELECT * FROM strategy_trials "
            "WHERE spec_hash = ? AND protocol_version = ? AND oos_start = ? "
            "AND verdict = 'promotable' AND mode = 'promote_check' "
            "AND dev_pass = 1 AND fdr_pass = 1 AND oos_pass = 1 "
            "AND data_tier = 'tradeable_etf' AND survivorship_unverified = 0 "
            "AND evidence_grade = 'dev_significant_oos_consistent' "
            "ORDER BY id DESC LIMIT 1",
            (spec_hash, protocol_version, verify_core.FINAL_OOS_START),
        ).fetchone()


def get_latest_strategy_trial_for_hash(
    conn: sqlite3.Connection,
    spec_hash: str,
    *,
    protocol_version: str | None = _DEFAULT_STRATEGY_PROTOCOL_VERSION,
    fallback_any_protocol: bool = False,
) -> sqlite3.Row | None:
    if protocol_version is None or protocol_version == "all":
        return conn.execute(
            "SELECT * FROM strategy_trials WHERE spec_hash = ? ORDER BY id DESC LIMIT 1",
            (spec_hash,),
        ).fetchone()
    elif protocol_version == "active":
        active_protos = sorted(sp.ACTIVE_WRITE_PROTOCOL_VERSIONS)
        ph = ",".join("?" for _ in active_protos)
        row = conn.execute(
            "SELECT * FROM strategy_trials "
            f"WHERE spec_hash = ? AND protocol_version IN ({ph}) ORDER BY id DESC LIMIT 1",
            (spec_hash, *active_protos),
        ).fetchone()
        if row is not None or not fallback_any_protocol:
            return row
        else:
            return conn.execute(
                "SELECT * FROM strategy_trials WHERE spec_hash = ? ORDER BY id DESC LIMIT 1",
                (spec_hash,),
            ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM strategy_trials "
            "WHERE spec_hash = ? AND protocol_version = ? ORDER BY id DESC LIMIT 1",
            (spec_hash, protocol_version),
        ).fetchone()
        if row is not None or not fallback_any_protocol:
            return row
        else:
            return conn.execute(
                "SELECT * FROM strategy_trials WHERE spec_hash = ? ORDER BY id DESC LIMIT 1",
                (spec_hash,),
            ).fetchone()


def get_strategy_ledger_head_hash(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT row_hash FROM strategy_trials ORDER BY id DESC LIMIT 1").fetchone()
    return str(row["row_hash"]) if row is not None else None


def get_strategy_by_spec_hash(conn: sqlite3.Connection, spec_hash: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM strategies WHERE spec_hash = ? "
        "ORDER BY CASE WHEN status = 'promoted' THEN 0 ELSE 1 END, version DESC, id DESC LIMIT 1",
        (spec_hash,),
    ).fetchone()


def get_promoted_strategy_by_key(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM strategies WHERE key = ? AND status = 'promoted' "
        "ORDER BY version DESC, id DESC LIMIT 1",
        (key.strip(),),
    ).fetchone()


def unpublish_promoted_strategies_for_key(
    conn: sqlite3.Connection,
    key: str,
    updated_at: str,
    *,
    exclude_id: int | None = None,
) -> int:
    """Demote any currently promoted version of `key` to `unpublished` inside caller transaction."""
    cleaned_key = key.strip()
    if exclude_id is not None:
        cur = conn.execute(
            "UPDATE strategies SET status = 'unpublished', updated_at = ? "
            "WHERE key = ? AND status = 'promoted' AND id != ?",
            (updated_at, cleaned_key, exclude_id),
        )
    else:
        cur = conn.execute(
            "UPDATE strategies SET status = 'unpublished', updated_at = ? "
            "WHERE key = ? AND status = 'promoted'",
            (updated_at, cleaned_key),
        )
    return int(cur.rowcount or 0)


def get_strategy_family_empirical_sr_stats(
    conn: sqlite3.Connection,
    hypothesis_family: str,
    *,
    protocol_version: str = _DEFAULT_STRATEGY_PROTOCOL_VERSION,
) -> tuple[float | None, int]:
    """Compute `(empirical_sr_d_variance, same_family_first_rows)` for strategy-local DSR."""
    pool_protos = _fdr_pool_protocols(protocol_version)
    ph = ",".join("?" for _ in pool_protos)
    rows = list(
        conn.execute(
            "SELECT spec_hash, report_json FROM strategy_trials "
            f"WHERE hypothesis_family = ? AND protocol_version IN ({ph}) "
            "AND is_first_for_hash = 1 "
            "ORDER BY id ASC",
            (hypothesis_family, *pool_protos),
        )
    )
    seen_hashes: set[str] = set()
    sr_vals: list[float] = []
    for r in rows:
        sh = str(r["spec_hash"])
        if sh in seen_hashes:
            continue
        else:
            seen_hashes.add(sh)
        raw = r["report_json"]
        if not isinstance(raw, str):
            continue
        else:
            pass
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        else:
            pass
        cand = obj.get("sr_d")
        if cand is None and isinstance(obj.get("dev_hac_stage_a"), dict):
            cand = obj["dev_hac_stage_a"].get("sr_daily_raw")
        else:
            pass
        if isinstance(cand, (int, float)) and not isinstance(cand, bool) and math.isfinite(cand):
            sr_vals.append(float(cand))
        else:
            pass
    n_rows = len(sr_vals)
    if n_rows < 2:
        return None, n_rows
    else:
        mean_sr = math.fsum(sr_vals) / n_rows
        var_sr = math.fsum((x - mean_sr) ** 2 for x in sr_vals) / (n_rows - 1)
        return var_sr, n_rows


def get_max_trial_timestamp_utc(conn: sqlite3.Connection) -> float | None:
    """Return latest UTC epoch seconds across `event_trials` and `strategy_trials` tails."""
    candidates: list[float] = []
    for tbl in ("event_trials", "strategy_trials"):
        try:
            row = conn.execute(f"SELECT created_at FROM {tbl} ORDER BY id DESC LIMIT 1").fetchone()
        except sqlite3.OperationalError:
            continue
        if row is None:
            continue
        else:
            pass
        parsed = _parse_iso_ts_utc(row["created_at"], require_tz=False)
        if parsed is not None:
            candidates.append(parsed)
        else:
            pass
    return max(candidates) if candidates else None


def resolve_locked_trial_timestamp(
    conn: sqlite3.Connection,
    injected_now: datetime,
    *,
    clock_overridden: bool,
) -> str:
    """Stamp UTC ISO-8601 timestamp AFTER `BEGIN IMMEDIATE` to prevent cross-table races.

    Preserves fixed-clock `get_now` test overrides while guaranteeing production writes never
    invert timestamps across `event_trials` / `strategy_trials` under lock contention or NTP steps.
    """
    if clock_overridden:
        dt = injected_now if injected_now.tzinfo is not None else injected_now.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat(timespec="seconds")
    else:
        now_dt = datetime.now(UTC).replace(microsecond=0)
        max_prev = get_max_trial_timestamp_utc(conn)
        if max_prev is not None and now_dt.timestamp() < max_prev:
            bumped_sec = math.ceil(max_prev)
            now_dt = datetime.fromtimestamp(bumped_sec, tz=UTC)
        else:
            pass
        return now_dt.isoformat(timespec="seconds")


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _validate_iso_date(raw: str, label: str) -> date:
    if not isinstance(raw, str) or _ISO_DATE_RE.fullmatch(raw) is None:
        raise ValueError(f"{label} 必须为 YYYY-MM-DD 格式日期，实测 {raw!r}")
    else:
        pass
    try:
        parsed = date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{label} 非合法 ISO 日期：{raw!r}") from exc
    if parsed.isoformat() != raw:
        raise ValueError(f"{label} 非规范 YYYY-MM-DD 日期：{raw!r}")
    else:
        pass
    return parsed


def _is_canonical_iso_date(raw: Any) -> bool:
    if not isinstance(raw, str) or _ISO_DATE_RE.fullmatch(raw) is None:
        return False
    else:
        pass
    try:
        return date.fromisoformat(raw).isoformat() == raw
    except ValueError:
        return False


def _parse_iso_ts_utc(raw: Any, *, require_tz: bool = False) -> float | None:
    """Parse an ISO-8601 timestamp into UTC epoch seconds (`None` if malformed or naive)."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    else:
        pass
    if require_tz and (
        len(raw) < 11 or not _is_canonical_iso_date(raw[:10]) or raw[10] not in ("T", " ")
    ):
        return None
    else:
        pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        if require_tz:
            return None
        else:
            dt = dt.replace(tzinfo=UTC)
    else:
        pass
    return dt.timestamp()


def _add_weekdays(iso_date: str, n_weekdays: int) -> str:
    """Advance `iso_date` forward by `n_weekdays` Mon-Fri days (lower bound for trading days)."""
    cur = _validate_iso_date(iso_date, "date")
    rem = max(0, int(n_weekdays))
    while rem > 0:
        try:
            cur += timedelta(days=1)
        except OverflowError as exc:
            raise ValueError(f"日期溢出超出合法范围：{iso_date!r}") from exc
        if cur.weekday() < 5:
            rem -= 1
        else:
            pass
    return cur.isoformat()


def _collect_spec_primitives(spec: sp.StrategySpec) -> list[sp.PrimitiveNode]:
    out: list[sp.PrimitiveNode] = []

    def _walk(node: sp.SignalNode | None) -> None:
        if node is None:
            return
        elif isinstance(node, sp.PrimitiveNode):
            out.append(node)
        else:
            for ch in node.children:
                _walk(ch)

    _walk(spec.regime.signal)
    for vnode in spec.regime.votes:
        _walk(vnode)
    _walk(spec.selection.filter_signal)
    return out


def _canonical_ref_entries(ref_events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for ref in ref_events:
        normalized.append(
            {
                "event_key": str(ref["event_key"]),
                "event_version": str(ref["event_version"]),
                "event_spec_hash": str(ref["event_spec_hash"]),
                "events_version": str(ref["events_version"]),
                "event_id": int(ref["event_id"]) if ref.get("event_id") is not None else None,
                "hypothesis_family": str(ref["hypothesis_family"]),
            }
        )
    normalized.sort(
        key=lambda r: (
            r["event_key"],
            r["event_spec_hash"],
            r["events_version"],
            r["hypothesis_family"],
        )
    )
    return normalized


def extract_and_resolve_spec_event_refs(
    conn: sqlite3.Connection,
    spec_json: str,
    *,
    watermark_id: int | None = None,
    ev_rows_cache: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[sp.StrategySpec, list[dict[str, Any]], list[str]]:
    """Authoritatively parse `spec_json` and resolve every referenced event from `event_trials`.

    Eliminates caller-supplied `ref_events` spoofing: both entry and optional `exit_event_ref`
    nodes are extracted directly from the parsed `StrategySpec`, and each ref's
    `(hypothesis_family, event_id)` is resolved strictly from immutable `event_trials`
    (`id <= watermark_id` when supplied).
    """
    parsed = sp.parse_strategy_spec_json(spec_json)
    raw_refs: dict[tuple[str, str, str, str], None] = {}
    for node in _collect_spec_primitives(parsed):
        if node.kind == "event_ref" and node.event_key is not None:
            raw_refs[
                (
                    node.event_key,
                    str(node.event_version or ""),
                    str(node.event_spec_hash or ""),
                    str(node.events_version or ""),
                )
            ] = None
            if node.exit_event_ref is not None:
                ex = node.exit_event_ref
                raw_refs[
                    (ex.event_key, ex.event_version, ex.event_spec_hash, ex.events_version)
                ] = None
            else:
                pass
        else:
            pass

    if not raw_refs:
        return parsed, [], []
    else:
        pass

    if ev_rows_cache is not None:
        ev_source: Sequence[Mapping[str, Any]] = ev_rows_cache
    elif watermark_id is not None:
        ev_source = list(
            conn.execute(
                "SELECT id, events_version, spec_hash, hypothesis_family, event_id "
                "FROM event_trials WHERE id <= ? ORDER BY id ASC",
                (watermark_id,),
            )
        )
    else:
        ev_source = list(
            conn.execute(
                "SELECT id, events_version, spec_hash, hypothesis_family, event_id "
                "FROM event_trials ORDER BY id ASC"
            )
        )

    by_ver_hash: dict[tuple[str, str], tuple[str, int | None]] = {}
    for er in ev_source:
        er_id = int(er["id"])
        if watermark_id is not None and er_id > watermark_id:
            break
        else:
            pass
        vh = (str(er["events_version"]), str(er["spec_hash"]))
        cur_fam = str(er["hypothesis_family"])
        cur_eid = int(er["event_id"]) if er["event_id"] is not None else None
        if vh not in by_ver_hash:
            by_ver_hash[vh] = (cur_fam, cur_eid)
        elif by_ver_hash[vh][1] is None and cur_eid is not None:
            by_ver_hash[vh] = (by_ver_hash[vh][0], cur_eid)
        else:
            pass

    resolved: list[dict[str, Any]] = []
    missing_keys: list[str] = []
    for ek, ever_str, esh, evs_ver in sorted(raw_refs.keys()):
        hit = by_ver_hash.get((evs_ver, esh))
        if hit is None:
            missing_keys.append(ek)
        else:
            efam, eid = hit
            resolved.append(
                {
                    "event_key": ek,
                    "event_version": ever_str,
                    "event_spec_hash": esh,
                    "events_version": evs_ver,
                    "event_id": eid,
                    "hypothesis_family": efam,
                }
            )
    return parsed, _canonical_ref_entries(resolved), missing_keys


def _derive_expected_family_from_resolved_refs(
    parsed: sp.StrategySpec,
    resolved_refs: Sequence[Mapping[str, Any]],
    *,
    protocol_version: str = _DEFAULT_STRATEGY_PROTOCOL_VERSION,
) -> str:
    """Recompute canonical server-side `hypothesis_family` from parsed spec + resolved refs."""
    is_v1_4_plus = protocol_version in sp.POOLED_V14_PLUS_PROTOCOL_VERSIONS

    def _sym_tok(raw_sym: str) -> str:
        return sv.canonical_v14_asset_bucket(raw_sym) if is_v1_4_plus else ev.reading_root(raw_sym)

    tokens: set[str] = set()
    for sym in parsed.universe.symbols:
        tokens.add(_sym_tok(sym))
    if parsed.selection.rank_by_rel_strength_benchmark is not None:
        tokens.add(_sym_tok(parsed.selection.rank_by_rel_strength_benchmark))
    else:
        pass
    for node in _collect_spec_primitives(parsed):
        if node.kind in {"series_level", "series_percentile"}:
            if node.series_key is not None:
                tokens.add(f"macro:{node.series_key}")
            else:
                pass
        elif node.kind != "event_ref":
            if node.symbol and node.symbol != "$leg":
                tokens.add(_sym_tok(node.symbol))
            else:
                pass
            if node.benchmark is not None:
                tokens.add(_sym_tok(node.benchmark))
            else:
                pass
        else:
            pass
    for ref in resolved_refs:
        efam = str(ref["hypothesis_family"]).strip()
        if efam:
            tokens.add(efam)
        else:
            pass
    if is_v1_4_plus:
        return f"strategy:v14:{parsed.objective_enum}:{'+'.join(sorted(tokens))}"
    else:
        return f"strategy:{parsed.objective_enum}:{'+'.join(sorted(tokens))}"


def _equivalent_strategy_families(
    parsed_spec: sp.StrategySpec,
    resolved_refs: Sequence[Mapping[str, Any]],
) -> frozenset[str]:
    """Return canonical legacy (v1.0..v1.3) and v1.4/v1.5 hypothesis families for a spec."""
    return frozenset(
        {
            _derive_expected_family_from_resolved_refs(
                parsed_spec,
                resolved_refs,
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            ),
            _derive_expected_family_from_resolved_refs(
                parsed_spec,
                resolved_refs,
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
            ),
        }
    )


def compute_fresh_tail_anchor(lineage: Mapping[str, Any]) -> tuple[str | None, bool]:
    """Extract `(max_last_peek_oos_end, any_null_peek_oos_end)` from a lineage snapshot."""
    ev_fams = lineage.get("event_families")
    if not isinstance(ev_fams, list):
        return None, False
    else:
        pass
    max_end: str | None = None
    any_null = False
    for item in ev_fams:
        if not isinstance(item, Mapping):
            continue
        else:
            pass
        if bool(item.get("has_null_peek_oos_end")):
            any_null = True
        else:
            pass
        lpe = item.get("last_peek_oos_end")
        if lpe is None:
            pass
        elif _is_canonical_iso_date(lpe):
            if max_end is None or str(lpe) > max_end:
                max_end = str(lpe)
            else:
                pass
        else:
            any_null = True
    return max_end, any_null


def _recompute_event_lineage_at_watermark(
    conn: sqlite3.Connection,
    refs_sorted: Sequence[Mapping[str, Any]],
    watermark_id: int,
    *,
    ev_rows_cache: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], int, int, bool]:
    """Deterministically replay event-side family trials, peeks, and last_peek_oos_end at watermark.

    Reads ONLY immutable prefix `event_trials WHERE id <= watermark_id`.
    Each distinct event `hypothesis_family` is counted at most once across referenced events.
    """
    fam_versions: dict[str, set[str]] = {}
    for ref in refs_sorted:
        efam = str(ref["hypothesis_family"])
        ever = str(ref["events_version"])
        fam_versions.setdefault(efam, set()).add(ever)

    if not fam_versions:
        return [], 0, 0, False
    else:
        pass

    if ev_rows_cache is not None:
        ev_rows: Sequence[Mapping[str, Any]] = ev_rows_cache
    else:
        ev_rows = list(
            conn.execute(
                "SELECT id, events_version, spec_hash, hypothesis_family, mode, "
                "dev_pass, fdr_pass, is_first_for_hash, oos_end "
                "FROM event_trials WHERE id <= ? ORDER BY id ASC",
                (watermark_id,),
            )
        )

    fam_summaries: list[dict[str, Any]] = []
    total_ev_trials = 0
    total_ev_peeks = 0
    any_null_peek_end = False

    for efam in sorted(fam_versions):
        vers = fam_versions[efam]
        trial_hashes: set[tuple[str, str]] = set()
        peeks = 0
        last_peek_end: str | None = None
        has_null_end = False

        for r in ev_rows:
            if int(r["id"]) > watermark_id:
                break
            else:
                pass
            if str(r["hypothesis_family"]) != efam:
                continue
            else:
                pass
            r_ver = str(r["events_version"])
            if r["is_first_for_hash"] == 1 and r_ver in vers:
                trial_hashes.add((r_ver, str(r["spec_hash"])))
            else:
                pass
            if r["mode"] == "promote_check" and r["dev_pass"] == 1 and r["fdr_pass"] == 1:
                peeks += 1
                o_end = r["oos_end"]
                if not _is_canonical_iso_date(o_end):
                    has_null_end = True
                    any_null_peek_end = True
                elif last_peek_end is None or str(o_end) > last_peek_end:
                    last_peek_end = str(o_end)
                else:
                    pass
            else:
                pass

        n_t = len(trial_hashes)
        total_ev_trials += n_t
        total_ev_peeks += peeks
        fam_summaries.append(
            {
                "hypothesis_family": efam,
                "events_versions": sorted(vers),
                "trials": n_t,
                "peeks": peeks,
                "last_peek_oos_end": last_peek_end,
                "has_null_peek_oos_end": has_null_end,
            }
        )

    return fam_summaries, total_ev_trials, total_ev_peeks, any_null_peek_end


def compute_strategy_lineage_snapshot(
    conn: sqlite3.Connection,
    *,
    spec_json: str,
    hypothesis_family: str,
    spec_hash: str,
    is_new_first_for_hash: bool,
    protocol_version: str = _DEFAULT_STRATEGY_PROTOCOL_VERSION,
    oos_start: str = _DEFAULT_FINAL_OOS_START,
    oos_scored_start: str | None = None,
) -> dict[str, Any]:
    """Build canonical cross-table `lineage_json` payload inside `BEGIN IMMEDIATE`.

    Derives `refs`, `embargo_sessions`, and expected `hypothesis_family` authoritatively from
    `spec_json` + immutable `event_trials <= watermark` (never trusting caller-supplied refs).
    """
    _validate_iso_date(oos_start, "oos_start")
    if protocol_version not in sp.ACTIVE_WRITE_PROTOCOL_VERSIONS:
        raise ValueError(
            f"unsupported protocol_version: expected one of "
            f"{sorted(sp.ACTIVE_WRITE_PROTOCOL_VERSIONS)!r}, "
            f"got {protocol_version!r}"
        )
    else:
        pass
    if oos_start != verify_core.FINAL_OOS_START:
        raise ValueError(
            f"sealed oos_start mismatch for {protocol_version}: "
            f"expected {verify_core.FINAL_OOS_START}, got {oos_start}"
        )
    else:
        pass
    tail = conn.execute("SELECT id, row_hash FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
    watermark_id = int(tail["id"]) if tail is not None else 0
    head_hash = str(tail["row_hash"]) if tail is not None else None

    parsed_spec, refs_sorted, missing_keys = extract_and_resolve_spec_event_refs(
        conn, spec_json, watermark_id=watermark_id
    )
    if parsed_spec.spec_hash() != spec_hash:
        raise ValueError(
            f"spec_hash mismatch: expected {parsed_spec.spec_hash()[:12]}, got {spec_hash[:12]}"
        )
    else:
        pass
    if missing_keys:
        raise ValueError(
            f"upstream_event_missing_from_ledger: {', '.join(sorted(set(missing_keys)))}"
        )
    else:
        pass
    expected_family = _derive_expected_family_from_resolved_refs(
        parsed_spec, refs_sorted, protocol_version=protocol_version
    )
    if hypothesis_family != expected_family:
        raise ValueError(
            f"hypothesis_family mismatch: expected {expected_family!r}, got {hypothesis_family!r}"
        )
    else:
        pass

    embargo_sessions = sp.effective_embargo_sessions(parsed_spec)
    ev_fams, total_ev_trials, total_ev_peeks, any_null_peek_end = (
        _recompute_event_lineage_at_watermark(conn, refs_sorted, watermark_id)
    )

    max_peek_end, anchor_unknown = compute_fresh_tail_anchor({"event_families": ev_fams})
    has_unknown_peek_end = any_null_peek_end or anchor_unknown
    min_fresh_start = (
        max(oos_start, _add_weekdays(max_peek_end, embargo_sessions + 1))
        if max_peek_end is not None
        else oos_start
    )
    if oos_scored_start is None:
        eff_oos_scored_start: str | None = None if has_unknown_peek_end else min_fresh_start
    else:
        _validate_iso_date(oos_scored_start, "oos_scored_start")
        if has_unknown_peek_end:
            raise ValueError("upstream_peek_oos_end_unknown: 上游引用事件存在缺失或非规范 oos_end")
        elif oos_scored_start < min_fresh_start:
            raise ValueError(
                f"oos_scored_start {oos_scored_start} violates Fresh-Tail lower bound "
                f"{min_fresh_start}"
            )
        else:
            eff_oos_scored_start = oos_scored_start

    strat_rows = list(
        conn.execute(
            "SELECT protocol_version, spec_hash, hypothesis_family, mode, "
            "dev_pass, fdr_pass, is_first_for_hash "
            "FROM strategy_trials ORDER BY id ASC"
        )
    )
    peer_families = _equivalent_strategy_families(parsed_spec, refs_sorted)
    pool_protos = set(_fdr_pool_protocols(protocol_version))
    strat_fam_hashes: set[str] = set()
    strat_fam_peeks_before = 0
    for sr in strat_rows:
        sr_fam = str(sr["hypothesis_family"])
        sr_hash = str(sr["spec_hash"])
        if (
            sr_fam == hypothesis_family
            and sr["is_first_for_hash"] == 1
            and str(sr["protocol_version"]) in pool_protos
        ):
            strat_fam_hashes.add(sr_hash)
        else:
            pass
        if (
            sr["mode"] == "promote_check"
            and sr["dev_pass"] == 1
            and sr["fdr_pass"] == 1
            and (sr_fam in peer_families or sr_hash == spec_hash)
        ):
            strat_fam_peeks_before += 1
        else:
            pass

    strat_trials_incl = len(strat_fam_hashes) + (
        1 if is_new_first_for_hash and spec_hash not in strat_fam_hashes else 0
    )
    if protocol_version == sp.STRATEGY_PROTOCOL_VERSION_V1_6:
        factor_screen_trials = count_screening_audit(conn, kind="strategy", stage="factor_screen")
        stage1_rejected_trials = count_screening_audit(
            conn,
            kind="strategy",
            hypothesis_family=hypothesis_family,
            stage="stage1_perf_rejected",
        )
        reg_counts = count_registered_strategy_breakdown(conn, include_spec_hash=spec_hash)
        dsr_m_total = reg_counts["dsr_m_total_registered"]
        return {
            "refs": refs_sorted,
            "event_trials_watermark_id": watermark_id,
            "event_trials_head_hash": head_hash,
            "event_families": ev_fams,
            "strategy_family_trials_incl": strat_trials_incl,
            "strategy_family_peeks_before": strat_fam_peeks_before,
            "factor_screen_trials": factor_screen_trials,
            "stage1_rejected_trials": stage1_rejected_trials,
            "total_registered_strategies": reg_counts["total_registered_strategies"],
            "total_registered_trial_hashes": reg_counts["total_registered_trial_hashes"],
            "total_registered_union_hashes": reg_counts["total_registered_union_hashes"],
            "dsr_m_total_registered": dsr_m_total,
            "n_trials_lineage": (
                max(strat_trials_incl, dsr_m_total)
                + total_ev_trials
                + factor_screen_trials
                + stage1_rejected_trials
            ),
            "lineage_peeks_before": strat_fam_peeks_before + total_ev_peeks,
            "oos_scored_start": eff_oos_scored_start,
            "embargo_sessions": embargo_sessions,
        }
    elif protocol_version == sp.STRATEGY_PROTOCOL_VERSION_V1_5:
        factor_screen_trials = count_screening_audit(conn, kind="strategy", stage="factor_screen")
        stage1_rejected_trials = count_screening_audit(
            conn,
            kind="strategy",
            hypothesis_family=hypothesis_family,
            stage="stage1_perf_rejected",
        )
        return {
            "refs": refs_sorted,
            "event_trials_watermark_id": watermark_id,
            "event_trials_head_hash": head_hash,
            "event_families": ev_fams,
            "strategy_family_trials_incl": strat_trials_incl,
            "strategy_family_peeks_before": strat_fam_peeks_before,
            "factor_screen_trials": factor_screen_trials,
            "stage1_rejected_trials": stage1_rejected_trials,
            "n_trials_lineage": (
                strat_trials_incl + total_ev_trials + factor_screen_trials + stage1_rejected_trials
            ),
            "lineage_peeks_before": strat_fam_peeks_before + total_ev_peeks,
            "oos_scored_start": eff_oos_scored_start,
            "embargo_sessions": embargo_sessions,
        }
    elif protocol_version == sp.STRATEGY_PROTOCOL_VERSION_V1_4:
        factor_screen_trials = count_screening_audit(conn, kind="strategy", stage="factor_screen")
        return {
            "refs": refs_sorted,
            "event_trials_watermark_id": watermark_id,
            "event_trials_head_hash": head_hash,
            "event_families": ev_fams,
            "strategy_family_trials_incl": strat_trials_incl,
            "strategy_family_peeks_before": strat_fam_peeks_before,
            "factor_screen_trials": factor_screen_trials,
            "n_trials_lineage": strat_trials_incl + total_ev_trials + factor_screen_trials,
            "lineage_peeks_before": strat_fam_peeks_before + total_ev_peeks,
            "oos_scored_start": eff_oos_scored_start,
            "embargo_sessions": embargo_sessions,
        }
    else:
        return {
            "refs": refs_sorted,
            "event_trials_watermark_id": watermark_id,
            "event_trials_head_hash": head_hash,
            "event_families": ev_fams,
            "strategy_family_trials_incl": strat_trials_incl,
            "strategy_family_peeks_before": strat_fam_peeks_before,
            "n_trials_lineage": strat_trials_incl + total_ev_trials,
            "lineage_peeks_before": strat_fam_peeks_before + total_ev_peeks,
            "oos_scored_start": eff_oos_scored_start,
            "embargo_sessions": embargo_sessions,
        }


def insert_strategy_trial(
    conn: sqlite3.Connection,
    *,
    fields: Mapping[str, Any],
) -> sqlite3.Row:
    """Append one hash-chained row into `strategy_trials` (caller holds `BEGIN IMMEDIATE`).

    Pre-validates canonical dates, tz-aware monotonic `created_at`, and sealed `oos_start`
    before inserting so caller bugs cannot permanently poison the append-only ledger.
    """
    prev = conn.execute(
        "SELECT row_hash, created_at FROM strategy_trials ORDER BY id DESC LIMIT 1"
    ).fetchone()
    prev_hash = str(prev["row_hash"]) if prev is not None else None
    normalized = {
        col: _norm_trial_field(
            col,
            fields.get(col, sp.STRATEGY_PROTOCOL_VERSION)
            if col == "protocol_version"
            else fields[col],
            table_name="strategy_trials",
        )
        for col in _STRATEGY_TRIAL_HASH_COLUMNS
    }
    new_ts = _parse_iso_ts_utc(normalized["created_at"], require_tz=True)
    if new_ts is None:
        raise ValueError(
            f"created_at 必须为带时区的合法 ISO-8601 时间戳：{normalized['created_at']!r}"
        )
    else:
        pass
    if prev is not None:
        prev_ts = _parse_iso_ts_utc(prev["created_at"], require_tz=True)
        if prev_ts is not None and new_ts < prev_ts:
            raise ValueError(
                f"strategy_trials created_at 不得倒退："
                f"{normalized['created_at']!r} < {prev['created_at']!r}"
            )
        else:
            pass
    else:
        pass
    _validate_iso_date(str(normalized["oos_start"]), "oos_start")
    if normalized["oos_start"] != verify_core.FINAL_OOS_START:
        raise ValueError(
            f"sealed oos_start mismatch: expected {verify_core.FINAL_OOS_START}, "
            f"got {normalized['oos_start']!r}"
        )
    else:
        pass
    for opt_col in ("dev_start", "dev_end", "oos_end"):
        opt_v = normalized[opt_col]
        if opt_v is not None:
            _validate_iso_date(str(opt_v), opt_col)
        else:
            pass
    for obj_col in ("lineage_json", "report_json"):
        raw_obj = normalized[obj_col]
        if not isinstance(raw_obj, str):
            raise ValueError(f"{obj_col} 必须为 JSON 对象文本")
        else:
            pass
        parsed_obj = json.loads(raw_obj)
        if not isinstance(parsed_obj, dict):
            raise ValueError(f"{obj_col} 根结构必须为 JSON 对象（禁止 null/array/标量）")
        else:
            pass

    row_hash = compute_strategy_trial_row_hash(prev_hash, normalized)

    cols = (*_STRATEGY_TRIAL_HASH_COLUMNS, "prev_row_hash", "row_hash")
    placeholders = ", ".join("?" for _ in cols)
    values = [normalized[col] for col in _STRATEGY_TRIAL_HASH_COLUMNS] + [prev_hash, row_hash]
    cursor = conn.execute(
        f"INSERT INTO strategy_trials ({', '.join(cols)}) VALUES ({placeholders})",
        values,
    )
    row_id = int(cursor.lastrowid or 0)
    saved = conn.execute("SELECT * FROM strategy_trials WHERE id = ?", (row_id,)).fetchone()
    assert saved is not None
    return saved


@dataclass(frozen=True)
class StrategyPromoteEligibility:
    """Server-side 4-way HTTP 409 precondition evaluation result for `promote_check`."""

    eligible: bool
    block_code: str | None
    block_reason: str | None
    recheck_after: str | None
    lineage_peeks_before: int
    latest_explore_trial_id: int | None
    fresh_tail_last_peek_oos_end: str | None = None


def _upstream_event_has_verified_dev_fdr(
    conn: sqlite3.Connection,
    *,
    event_spec_hash: str,
    events_version: str,
    watermark_id: int | None = None,
    ev_rows_cache: Sequence[Mapping[str, Any]] | None = None,
) -> bool:
    """True iff latest non-null Dev verdict for this ref passed AND two-level FDR passes."""
    if ev_rows_cache is not None:
        rows: Sequence[Mapping[str, Any]] = ev_rows_cache
    elif watermark_id is not None:
        rows = list(
            conn.execute(
                "SELECT id, events_version, spec_hash, hypothesis_family, mode, p_value, "
                "is_first_for_hash, dev_pass, fdr_pass, verdict "
                "FROM event_trials WHERE events_version = ? AND id <= ? ORDER BY id ASC",
                (events_version, watermark_id),
            )
        )
    else:
        rows = list(
            conn.execute(
                "SELECT id, events_version, spec_hash, hypothesis_family, mode, p_value, "
                "is_first_for_hash, dev_pass, fdr_pass, verdict "
                "FROM event_trials WHERE events_version = ? ORDER BY id ASC",
                (events_version,),
            )
        )
    latest_dev_pass: int | None = None
    fdr_inputs: list[verify_core.FdrTrialInput] = []
    for r in rows:
        if watermark_id is not None and int(r["id"]) > watermark_id:
            break
        else:
            pass
        if str(r["events_version"]) != events_version:
            continue
        else:
            pass
        raw_p = r["p_value"]
        if (
            r["is_first_for_hash"] == 1
            and isinstance(raw_p, (int, float))
            and not isinstance(raw_p, bool)
        ):
            p_val = float(raw_p)
            if math.isfinite(p_val) and 0.0 <= p_val <= 1.0:
                fdr_inputs.append(
                    verify_core.FdrTrialInput(
                        spec_hash=str(r["spec_hash"]),
                        hypothesis_family=str(r["hypothesis_family"]),
                        p_value=p_val,
                        is_first_for_hash=True,
                    )
                )
            else:
                pass
        else:
            pass
        if str(r["spec_hash"]) == event_spec_hash and r["dev_pass"] is not None:
            latest_dev_pass = 1 if r["dev_pass"] == 1 else 0
        else:
            pass
    if latest_dev_pass != 1:
        return False
    else:
        pass
    fdr_res = verify_core.evaluate_simes_bh_fdr(fdr_inputs, alpha=verify_core.FDR_ALPHA)
    spec_fdr = fdr_res.specs.get(event_spec_hash)
    return spec_fdr is not None and spec_fdr.passed


def evaluate_strategy_promote_eligibility(
    conn: sqlite3.Connection,
    *,
    engine_version: str,
    spec_hash: str,
    spec_json: str,
    hypothesis_family: str,
    data_fingerprint: str,
    as_of: str,
    protocol_version: str = _DEFAULT_STRATEGY_PROTOCOL_VERSION,
    data_tier: str = "tradeable_etf",
    survivorship_unverified: bool = False,
    verified_chain: tuple[bool, list[str]] | None = None,
    strategy_id: int | None = None,
    accepted_sim_data_fingerprints: Sequence[str] | None = None,
) -> StrategyPromoteEligibility:
    """Evaluate pre-guards and 4-way 409 lock (G1–G4) for strategy `promote_check`.

    `as_of` MUST be the dataset's latest common market bar date (`YYYY-MM-DD`, matching
    `strategy_trials.oos_end` and `screens/events.py`) rather than wall-clock date so G3
    182-day recheck checks remain identical between eligibility and ledger replay.
    """
    _validate_iso_date(as_of, "as_of")

    if protocol_version not in sp.ACTIVE_WRITE_PROTOCOL_VERSIONS:
        return StrategyPromoteEligibility(
            eligible=False,
            block_code="unsupported_protocol_version",
            block_reason=(
                f"不支持的策略验证协议版本：{protocol_version}（仅限 "
                f"{', '.join(sorted(sp.ACTIVE_WRITE_PROTOCOL_VERSIONS))}）"
            ),
            recheck_after=None,
            lineage_peeks_before=0,
            latest_explore_trial_id=None,
        )
    else:
        pass

    if data_tier != "tradeable_etf":
        return StrategyPromoteEligibility(
            eligible=False,
            block_code="data_tier_not_tradeable_etf",
            block_reason=f"data_tier={data_tier} 不允许进入 OOS 晋升检查（仅限 tradeable_etf）",
            recheck_after=None,
            lineage_peeks_before=0,
            latest_explore_trial_id=None,
        )
    else:
        pass

    if survivorship_unverified:
        return StrategyPromoteEligibility(
            eligible=False,
            block_code="survivorship_unverified",
            block_reason="未核验幸存者偏差的标的池禁止进入 OOS 晋升检查",
            recheck_after=None,
            lineage_peeks_before=0,
            latest_explore_trial_id=None,
        )
    else:
        pass

    if verified_chain is not None:
        chain_ok, chain_errs = verified_chain
    else:
        chain_ok, chain_errs = verify_strategy_trial_chain(conn)
    if not chain_ok:
        return StrategyPromoteEligibility(
            eligible=False,
            block_code="ledger_chain_invalid",
            block_reason=f"账本防篡改校验失败：{'; '.join(chain_errs[:3])}",
            recheck_after=None,
            lineage_peeks_before=0,
            latest_explore_trial_id=None,
        )
    else:
        pass

    tail = conn.execute("SELECT id FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
    wm_id = int(tail["id"]) if tail is not None else 0
    try:
        parsed_spec, refs_sorted, missing_keys = extract_and_resolve_spec_event_refs(
            conn, spec_json, watermark_id=wm_id
        )
    except sp.StrategySpecError as exc:
        return StrategyPromoteEligibility(
            eligible=False,
            block_code="spec_invalid",
            block_reason=f"策略规格 JSON 解析失败：{exc}",
            recheck_after=None,
            lineage_peeks_before=0,
            latest_explore_trial_id=None,
        )
    if parsed_spec.spec_hash() != spec_hash:
        return StrategyPromoteEligibility(
            eligible=False,
            block_code="spec_hash_mismatch",
            block_reason="spec_json 规范哈希与声明 spec_hash 不一致",
            recheck_after=None,
            lineage_peeks_before=0,
            latest_explore_trial_id=None,
        )
    else:
        pass

    if missing_keys:
        return StrategyPromoteEligibility(
            eligible=False,
            block_code="upstream_event_unverified_or_drifted",
            block_reason=f"引用事件缺少账本记录：{', '.join(sorted(set(missing_keys)))}",
            recheck_after=None,
            lineage_peeks_before=0,
            latest_explore_trial_id=None,
        )
    else:
        pass

    expected_family = _derive_expected_family_from_resolved_refs(
        parsed_spec, refs_sorted, protocol_version=protocol_version
    )
    if hypothesis_family != expected_family:
        return StrategyPromoteEligibility(
            eligible=False,
            block_code="hypothesis_family_mismatch",
            block_reason=f"假设族不匹配：期望 {expected_family}，实测 {hypothesis_family}",
            recheck_after=None,
            lineage_peeks_before=0,
            latest_explore_trial_id=None,
        )
    else:
        pass

    for ref in refs_sorted:
        if not _upstream_event_has_verified_dev_fdr(
            conn,
            event_spec_hash=ref["event_spec_hash"],
            events_version=ref["events_version"],
            watermark_id=wm_id,
        ):
            return StrategyPromoteEligibility(
                eligible=False,
                block_code="upstream_event_unverified_or_drifted",
                block_reason=(
                    f"引用事件 {ref['event_key']}（{ref['event_spec_hash'][:12]}）"
                    f"缺少通过 Dev + FDR 的有效账本记录"
                ),
                recheck_after=None,
                lineage_peeks_before=0,
                latest_explore_trial_id=None,
            )
        else:
            pass

    ev_fams, _, ev_peeks, any_null_peek_end = _recompute_event_lineage_at_watermark(
        conn, refs_sorted, wm_id
    )
    fresh_anchor, anchor_unknown = compute_fresh_tail_anchor({"event_families": ev_fams})
    anchor_overflow = False
    if fresh_anchor is not None:
        try:
            _add_weekdays(fresh_anchor, sp.effective_embargo_sessions(parsed_spec) + 1)
        except ValueError:
            anchor_overflow = True
    else:
        pass
    if any_null_peek_end or anchor_unknown or anchor_overflow:
        return StrategyPromoteEligibility(
            eligible=False,
            block_code="lineage_peek_end_unknown",
            block_reason="上游引用事件存在缺失、非规范或溢出的 OOS 窥探日期，无法确定新鲜尾起点",
            recheck_after=None,
            lineage_peeks_before=ev_peeks,
            latest_explore_trial_id=None,
            fresh_tail_last_peek_oos_end=fresh_anchor,
        )
    else:
        pass

    # Pre-guard: at most one promoted spec per (hypothesis_family, pooled protocol bucket)
    pool_protos = _fdr_pool_protocols(protocol_version)
    pool_ph = ",".join("?" for _ in pool_protos)
    other_prom = conn.execute(
        "SELECT spec_hash FROM strategy_trials "
        f"WHERE hypothesis_family = ? AND protocol_version IN ({pool_ph}) "
        "AND verdict = 'promotable' AND spec_hash != ? LIMIT 1",
        (hypothesis_family, *pool_protos, spec_hash),
    ).fetchone()
    if other_prom is not None:
        return StrategyPromoteEligibility(
            eligible=False,
            block_code="family_already_promoted",
            block_reason=(
                f"假设族「{hypothesis_family}」已存在可晋升规格 {str(other_prom['spec_hash'])[:12]}"
            ),
            recheck_after=None,
            lineage_peeks_before=ev_peeks,
            latest_explore_trial_id=None,
            fresh_tail_last_peek_oos_end=fresh_anchor,
        )
    else:
        pass

    peer_families = _equivalent_strategy_families(parsed_spec, refs_sorted)
    strat_fam_peeks = get_strategy_family_oos_peek_count(
        conn,
        hypothesis_family,
        peer_families=peer_families,
        spec_hash=spec_hash,
    )
    lineage_peeks_before = strat_fam_peeks + ev_peeks

    # G1: Latest explore row for (engine_version, protocol_version, spec_hash) must be pass_dev
    # with dev_pass = 1, valid p_value, and matching data_fingerprint.
    latest_exp = conn.execute(
        "SELECT id, verdict, dev_pass, p_value, data_fingerprint, report_json, strategy_id "
        "FROM strategy_trials "
        "WHERE engine_version = ? AND protocol_version = ? AND spec_hash = ? "
        "AND mode = 'explore' ORDER BY id DESC LIMIT 1",
        (engine_version, protocol_version, spec_hash),
    ).fetchone()
    exp_p = latest_exp["p_value"] if latest_exp is not None else None
    exp_p_ok = (
        isinstance(exp_p, (int, float))
        and not isinstance(exp_p, bool)
        and math.isfinite(float(exp_p))
        and 0.0 <= float(exp_p) <= 1.0
    )
    if (
        latest_exp is None
        or str(latest_exp["verdict"]) != "pass_dev"
        or latest_exp["dev_pass"] != 1
        or not exp_p_ok
        or str(latest_exp["data_fingerprint"]) != data_fingerprint
    ):
        return StrategyPromoteEligibility(
            eligible=False,
            block_code="missing_matching_pass_dev",
            block_reason="缺少匹配当前引擎版本、协议版本与 Dev 数据指纹的 pass_dev 探索记录",
            recheck_after=None,
            lineage_peeks_before=lineage_peeks_before,
            latest_explore_trial_id=int(latest_exp["id"]) if latest_exp is not None else None,
            fresh_tail_last_peek_oos_end=fresh_anchor,
        )
    else:
        pass
    latest_exp_id = int(latest_exp["id"])

    # G2: No terminal verdict (`promotable`, uncontaminated `fail_oos`, or uncontaminated
    # `promote_check` with `oos_pass = 1`) for this 4-tuple key.
    key_rows = list(
        conn.execute(
            "SELECT id, created_at, mode, verdict, oos_pass, oos_end, oos_peek_count "
            "FROM strategy_trials "
            "WHERE engine_version = ? AND protocol_version = ? AND spec_hash = ? "
            "AND data_fingerprint = ? ORDER BY id ASC",
            (engine_version, protocol_version, spec_hash, data_fingerprint),
        )
    )
    for kr in key_rows:
        kv = str(kr["verdict"])
        km = str(kr["mode"])
        kp = int(kr["oos_peek_count"])
        ko = kr["oos_pass"]
        if (
            kv == "promotable"
            or (kv == "fail_oos" and kp <= verify_core.MAX_OOS_PEEKS_UNCONTAMINATED)
            or (
                km == "promote_check" and ko == 1 and kp <= verify_core.MAX_OOS_PEEKS_UNCONTAMINATED
            )
        ):
            return StrategyPromoteEligibility(
                eligible=False,
                block_code="terminal_verdict_exists",
                block_reason=f"当前规格与数据指纹已存在终局裁决：{kv}",
                recheck_after=None,
                lineage_peeks_before=lineage_peeks_before,
                latest_explore_trial_id=latest_exp_id,
                fresh_tail_last_peek_oos_end=fresh_anchor,
            )
        else:
            pass

    # G3: 182-day fixed recheck step anchored at the first insufficient_oos row's oos_end
    # (or `created_at[:10]` when zero OOS sessions were observed so `oos_end` is NULL).
    insuff_rows = [kr for kr in key_rows if str(kr["verdict"]) == "insufficient_oos"]
    recheck_after: str | None = None
    if insuff_rows:
        raw_anchor_end = insuff_rows[0]["oos_end"]
        anchor_end = (
            str(raw_anchor_end)
            if raw_anchor_end is not None
            else str(insuff_rows[0]["created_at"])[:10]
        )
        try:
            _validate_iso_date(anchor_end, "insufficient_oos_anchor")
        except ValueError:
            return StrategyPromoteEligibility(
                eligible=False,
                block_code="insufficient_oos_anchor_missing",
                block_reason="既有 insufficient_oos 记录缺少有效日期锚点",
                recheck_after=None,
                lineage_peeks_before=lineage_peeks_before,
                latest_explore_trial_id=latest_exp_id,
                fresh_tail_last_peek_oos_end=fresh_anchor,
            )
        recheck_after = verify_core.compute_insufficient_oos_recheck_after(
            anchor_end, len(insuff_rows)
        )
        if as_of < recheck_after:
            return StrategyPromoteEligibility(
                eligible=False,
                block_code="recheck_cadence_not_reached",
                block_reason=f"未达 182 日固定复检日期（需 >= {recheck_after}）",
                recheck_after=recheck_after,
                lineage_peeks_before=lineage_peeks_before,
                latest_explore_trial_id=latest_exp_id,
                fresh_tail_last_peek_oos_end=fresh_anchor,
            )
        else:
            pass
    else:
        pass

    # G4: Lineage cumulative peek count must be strictly < 3 before consuming a new peek.
    if lineage_peeks_before >= verify_core.MAX_OOS_PEEKS_UNCONTAMINATED:
        return StrategyPromoteEligibility(
            eligible=False,
            block_code="oos_peek_budget_exhausted",
            block_reason=(
                f"血缘累计 OOS 查看次数已达上限（{lineage_peeks_before} / "
                f"{verify_core.MAX_OOS_PEEKS_UNCONTAMINATED}）"
            ),
            recheck_after=recheck_after,
            lineage_peeks_before=lineage_peeks_before,
            latest_explore_trial_id=latest_exp_id,
            fresh_tail_last_peek_oos_end=fresh_anchor,
        )
    else:
        pass

    # G5 (Wave D2): Pre-OOS Dev risk hard gate (MinTRL, 4-state causal vol regime collapse,
    # required 3 Dev MC runs, and worst-case P95 MaxDD <= max_tolerable_dd_frac).
    # Runs strictly BEFORE OOS unsealing so failures spend ZERO OOS peeks.
    exp_report_obj: dict[str, Any] | None = None
    raw_exp_rep = latest_exp["report_json"]
    if isinstance(raw_exp_rep, str):
        try:
            decoded_exp = json.loads(raw_exp_rep)
        except json.JSONDecodeError:
            decoded_exp = None
        if isinstance(decoded_exp, dict):
            exp_report_obj = decoded_exp
        else:
            pass
    else:
        pass

    eff_sid = (
        strategy_id
        if strategy_id is not None
        else (int(latest_exp["strategy_id"]) if latest_exp["strategy_id"] is not None else None)
    )
    dev_sim_runs = list_dev_simulation_runs_for_spec(
        conn,
        spec_hash,
        strategy_id=eff_sid,
    )
    if accepted_sim_data_fingerprints is not None:
        fp_list = [str(fp) for fp in accepted_sim_data_fingerprints if isinstance(fp, str) and fp]
        if data_fingerprint not in fp_list:
            fp_list.insert(0, data_fingerprint)
        else:
            pass
        accepted_fps: tuple[str, ...] = tuple(fp_list)
    else:
        accepted_fps = (data_fingerprint,)

    max_dd_frac = sp.resolve_max_tolerable_dd_frac(parsed_spec)
    risk_ok, risk_code, risk_reason, _ = sv.evaluate_dev_risk_hard_gate(
        exp_report_obj,
        [dict(r) for r in dev_sim_runs],
        max_tolerable_dd_frac=max_dd_frac,
        expected_spec_hash=spec_hash,
        accepted_data_fingerprints=accepted_fps,
        # Monte Carlo stress stack retired in v23 PR 4; retain MinTRL, regime collapse & Dev MaxDD.
        require_mc=False,
    )
    if not risk_ok:
        return StrategyPromoteEligibility(
            eligible=False,
            block_code=risk_code,
            block_reason=risk_reason,
            recheck_after=recheck_after,
            lineage_peeks_before=lineage_peeks_before,
            latest_explore_trial_id=latest_exp_id,
            fresh_tail_last_peek_oos_end=fresh_anchor,
        )
    else:
        return StrategyPromoteEligibility(
            eligible=True,
            block_code=None,
            block_reason=None,
            recheck_after=recheck_after,
            lineage_peeks_before=lineage_peeks_before,
            latest_explore_trial_id=latest_exp_id,
            fresh_tail_last_peek_oos_end=fresh_anchor,
        )


def verify_strategy_trial_chain(conn: sqlite3.Connection) -> tuple[bool, list[str]]:
    """Verify triggers, tail, hash chain, spec-derived lineage, Fresh-Tail, FDR & event chain."""
    errors: list[str] = []

    # 1) Exact trigger SQL verification (`strategy_trials` 4 triggers + `strategies` immutable)
    triggers = {
        str(row[0]): _norm_trigger_sql(str(row[1] or ""))
        for row in conn.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type = 'trigger' AND tbl_name IN ('strategy_trials', 'strategies')"
        )
    }
    for req, expected_sql in (*STRATEGY_TRIAL_TRIGGER_SQL.items(), *STRATEGIES_TRIGGER_SQL.items()):
        actual_sql = triggers.get(req)
        if actual_sql is None:
            errors.append(f"缺少策略账本防篡改触发器：{req}")
        elif actual_sql != _norm_trigger_sql(expected_sql):
            errors.append(f"策略账本防篡改触发器定义被修改：{req}")
        else:
            pass
    prom_idx = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'index' AND tbl_name = 'strategies' "
        "AND name = 'idx_strategies_one_promoted_per_key'"
    ).fetchone()
    if prom_idx is None:
        errors.append("缺少 strategies 部分唯一索引：idx_strategies_one_promoted_per_key")
    else:
        pass

    # 2) sqlite_sequence tail check
    rows = list(conn.execute("SELECT * FROM strategy_trials ORDER BY id ASC"))
    try:
        seq_row = conn.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'strategy_trials'"
        ).fetchone()
    except sqlite3.OperationalError:
        seq_row = None
    seq_val = int(seq_row[0]) if seq_row is not None and isinstance(seq_row[0], int) else 0
    last_raw_id = rows[-1]["id"] if rows else 0
    max_id = last_raw_id if isinstance(last_raw_id, int) else -1
    if seq_val != max_id:
        errors.append(
            f"strategy_trials 尾部截断或序号异常（sqlite_sequence={seq_val}，max_id={max_id}）"
        )
    else:
        pass

    # Pre-load `event_trials` once for O(E + S) replay instead of per-row SQLite scans.
    ev_all_rows = list(
        conn.execute(
            "SELECT id, created_at, row_hash, events_version, spec_hash, hypothesis_family, "
            "event_id, mode, p_value, dev_pass, fdr_pass, is_first_for_hash, oos_end "
            "FROM event_trials ORDER BY id ASC"
        )
    )
    ev_hash_by_id: dict[int, str] = {int(r["id"]): str(r["row_hash"]) for r in ev_all_rows}
    ev_ids: list[int] = [int(r["id"]) for r in ev_all_rows]
    ev_utc_ts: list[float | None] = [
        _parse_iso_ts_utc(r["created_at"], require_tz=False) for r in ev_all_rows
    ]
    n_ev = len(ev_all_rows)
    ev_suffix_min: list[tuple[float, int] | None] = [None] * (n_ev + 1)
    for k in range(n_ev - 1, -1, -1):
        nxt = ev_suffix_min[k + 1]
        cur_ts = ev_utc_ts[k]
        if cur_ts is None:
            ev_suffix_min[k] = nxt
        elif nxt is None or cur_ts <= nxt[0]:
            ev_suffix_min[k] = (cur_ts, ev_ids[k])
        else:
            ev_suffix_min[k] = nxt
    strategy_rows = list(
        conn.execute(
            "SELECT id, key, version, spec_hash, status, definition_json "
            "FROM strategies ORDER BY id ASC"
        )
    )
    strategy_hash_by_id: dict[int, str] = {int(r["id"]): str(r["spec_hash"]) for r in strategy_rows}
    verified_promotable_hashes: set[str] = set()

    expected_prev: str | None = None
    seen_families: dict[tuple[str, str], str] = {}
    seen_first_hashes: set[tuple[str, str]] = set()
    strat_fam_first_by_proto: dict[tuple[str, str], set[str]] = {}
    all_strat_trial_hashes_so_far: set[str] = set()
    registered_fdr_by_proto: dict[str, list[verify_core.FdrTrialInput]] = {}
    strat_family_peeks: dict[str, int] = {}
    strat_spec_peeks: dict[str, int] = {}
    strat_fam_spec_peeks: dict[tuple[str, str], int] = {}
    promoted_by_family_proto: dict[tuple[str, str], str] = {}
    latest_explore_by_spec: dict[tuple[str, str, str], tuple[str, Any, bool, str]] = {}
    terminal_by_key: dict[tuple[str, str, str, str], str] = {}
    insuff_by_key: dict[tuple[str, str, str, str], tuple[str, int]] = {}
    prev_watermark = 0
    prev_row_ts: float | None = None
    ev_cursor = 0
    ev_by_ver_hash: dict[tuple[str, str], tuple[str, int | None]] = {}
    ev_fam_trial_hashes: dict[tuple[str, str], set[str]] = {}
    ev_fam_peeks: dict[str, int] = {}
    ev_fam_last_end: dict[str, str | None] = {}
    ev_fam_has_null_end: dict[str, bool] = {}
    ev_latest_dev_by_ver_hash: dict[tuple[str, str], int] = {}
    ev_fdr_inputs_by_ver: dict[str, list[verify_core.FdrTrialInput]] = {}
    ev_fdr_cache: dict[tuple[int, str], verify_core.SimesBHFdrResult] = {}

    for idx, row in enumerate(rows, start=1):
        raw_id = row["id"]
        row_label = str(raw_id) if isinstance(raw_id, int) else f"row#{idx}"
        try:
            if not isinstance(raw_id, int) or isinstance(raw_id, bool) or raw_id != idx:
                errors.append(f"strategy_trial #{row_label} 主键不连续或类型异常（期望 #{idx}）")
            else:
                pass
            row_id = raw_id if isinstance(raw_id, int) else idx

            actual_prev = row["prev_row_hash"]
            if actual_prev is not None and not isinstance(actual_prev, str):
                errors.append(f"strategy_trial #{row_id} prev_row_hash 类型异常")
            elif actual_prev != expected_prev:
                errors.append(
                    f"strategy_trial #{row_id} prev_row_hash 断裂"
                    f"（期望 {expected_prev}，实测 {actual_prev}）"
                )
            else:
                pass

            raw_row_hash = row["row_hash"]
            recomputed = compute_strategy_trial_row_hash(
                actual_prev if isinstance(actual_prev, str) or actual_prev is None else None,
                dict(row),
            )
            if not isinstance(raw_row_hash, str) or recomputed != raw_row_hash:
                errors.append(f"strategy_trial #{row_id} row_hash 校验失败（疑似被绕过触发器篡改）")
            else:
                pass

            sh = row["spec_hash"]
            fam = row["hypothesis_family"]
            proto_ver = row["protocol_version"]
            mode = row["mode"]
            verdict = row["verdict"]
            raw_spec_json = row["spec_json"]
            if not (
                isinstance(sh, str)
                and isinstance(fam, str)
                and isinstance(proto_ver, str)
                and isinstance(mode, str)
                and isinstance(verdict, str)
                and isinstance(raw_spec_json, str)
            ):
                errors.append(f"strategy_trial #{row_id} 关键文本列类型异常")
                expected_prev = raw_row_hash if isinstance(raw_row_hash, str) else None
                continue
            else:
                pass

            fam_proto_key = (proto_ver, sh)
            prev_fam = seen_families.get(fam_proto_key)
            if prev_fam is not None and prev_fam != fam:
                errors.append(
                    f"strategy_trial #{row_id} spec_hash {sh[:12]} 跨假设族漂移："
                    f"{prev_fam} -> {fam}"
                )
            else:
                seen_families[fam_proto_key] = fam

            raw_p = row["p_value"]
            p_valid = False
            if raw_p is None:
                p_val: float | None = None
            elif isinstance(raw_p, (int, float)) and not isinstance(raw_p, bool):
                p_val = float(raw_p)
                if not math.isfinite(p_val) or p_val < 0.0 or p_val > 1.0:
                    errors.append(f"strategy_trial #{row_id} p_value 越界：{raw_p}")
                else:
                    p_valid = True
            else:
                p_val = None
                errors.append(f"strategy_trial #{row_id} p_value 类型异常")

            raw_first = row["is_first_for_hash"]
            if (
                not isinstance(raw_first, int)
                or isinstance(raw_first, bool)
                or raw_first not in (0, 1)
            ):
                errors.append(f"strategy_trial #{row_id} is_first_for_hash 异常：{raw_first}")
                actual_first = -1
            else:
                actual_first = raw_first
            first_key = (proto_ver, sh)
            expected_first = 1 if (first_key not in seen_first_hashes and p_val is not None) else 0
            if actual_first != expected_first:
                errors.append(
                    f"strategy_trial #{row_id} is_first_for_hash 不一致"
                    f"（期望 {expected_first}，实测 {actual_first}）"
                )
            else:
                pass
            if actual_first == 1 and p_valid and p_val is not None:
                seen_first_hashes.add(first_key)
                pool_key = _fdr_pool_key(proto_ver)
                strat_fam_first_by_proto.setdefault((pool_key, fam), set()).add(sh)
                registered_fdr_by_proto.setdefault(pool_key, []).append(
                    verify_core.FdrTrialInput(
                        spec_hash=sh,
                        hypothesis_family=fam,
                        p_value=p_val,
                        is_first_for_hash=True,
                    )
                )
            else:
                pass
            all_strat_trial_hashes_so_far.add(sh)

            # Cross-table lineage & spec-derived refs replay
            raw_lin_json = row["lineage_json"]
            lin_obj = json.loads(raw_lin_json) if isinstance(raw_lin_json, str) else None
            if not isinstance(lin_obj, dict) or exceeds_json_depth(lin_obj):
                errors.append(f"strategy_trial #{row_id} lineage_json 非法或嵌套过深")
                expected_prev = raw_row_hash if isinstance(raw_row_hash, str) else None
                continue
            else:
                pass

            wm_id = lin_obj.get("event_trials_watermark_id")
            wm_hash = lin_obj.get("event_trials_head_hash")
            wm_int = wm_id if isinstance(wm_id, int) and not isinstance(wm_id, bool) else -1
            wm_monotone_ok = False
            if wm_int < 0:
                errors.append(f"strategy_trial #{row_id} event_trials_watermark_id 非法：{wm_id}")
            elif wm_int < prev_watermark:
                errors.append(
                    f"strategy_trial #{row_id} event_trials_watermark_id 倒退："
                    f"{wm_int} < {prev_watermark}"
                )
            else:
                wm_monotone_ok = True
                prev_watermark = wm_int
                while ev_cursor < n_ev and int(ev_all_rows[ev_cursor]["id"]) <= wm_int:
                    er = ev_all_rows[ev_cursor]
                    ev_cursor += 1
                    er_ver = str(er["events_version"])
                    er_sh = str(er["spec_hash"])
                    er_fam = str(er["hypothesis_family"])
                    er_eid = int(er["event_id"]) if er["event_id"] is not None else None
                    vh = (er_ver, er_sh)
                    if vh not in ev_by_ver_hash:
                        ev_by_ver_hash[vh] = (er_fam, er_eid)
                    elif ev_by_ver_hash[vh][1] is None and er_eid is not None:
                        ev_by_ver_hash[vh] = (ev_by_ver_hash[vh][0], er_eid)
                    else:
                        pass
                    if er["is_first_for_hash"] == 1:
                        ev_fam_trial_hashes.setdefault((er_fam, er_ver), set()).add(er_sh)
                        raw_ep = er["p_value"]
                        if isinstance(raw_ep, (int, float)) and not isinstance(raw_ep, bool):
                            ep_val = float(raw_ep)
                            if math.isfinite(ep_val) and 0.0 <= ep_val <= 1.0:
                                ev_fdr_inputs_by_ver.setdefault(er_ver, []).append(
                                    verify_core.FdrTrialInput(
                                        spec_hash=er_sh,
                                        hypothesis_family=er_fam,
                                        p_value=ep_val,
                                        is_first_for_hash=True,
                                    )
                                )
                            else:
                                pass
                        else:
                            pass
                    else:
                        pass
                    if er["dev_pass"] is not None:
                        ev_latest_dev_by_ver_hash[vh] = 1 if er["dev_pass"] == 1 else 0
                    else:
                        pass
                    if (
                        er["mode"] == "promote_check"
                        and er["dev_pass"] == 1
                        and er["fdr_pass"] == 1
                    ):
                        ev_fam_peeks[er_fam] = ev_fam_peeks.get(er_fam, 0) + 1
                        o_end = er["oos_end"]
                        if not _is_canonical_iso_date(o_end):
                            ev_fam_has_null_end[er_fam] = True
                        else:
                            prev_end = ev_fam_last_end.get(er_fam)
                            if prev_end is None or str(o_end) > prev_end:
                                ev_fam_last_end[er_fam] = str(o_end)
                            else:
                                pass
                    else:
                        pass
                exp_wm_hash = ev_hash_by_id.get(wm_int) if wm_int > 0 else None
                if wm_int > 0 and exp_wm_hash is None:
                    errors.append(
                        f"strategy_trial #{row_id} watermark #{wm_int} 在 event_trials 中不存在"
                    )
                elif wm_hash != exp_wm_hash:
                    errors.append(
                        f"strategy_trial #{row_id} event_trials_head_hash 与水印 #{wm_int} 不匹配"
                    )
                else:
                    pass
                row_ts = _parse_iso_ts_utc(row["created_at"], require_tz=True)
                if row_ts is None:
                    errors.append(
                        f"strategy_trial #{row_id} created_at 非带时区的合法 ISO-8601 时间戳："
                        f"{row['created_at']!r}"
                    )
                else:
                    if prev_row_ts is not None and row_ts < prev_row_ts:
                        errors.append(
                            f"strategy_trial #{row_id} created_at 倒退：{row['created_at']!r}"
                        )
                    else:
                        prev_row_ts = row_ts
                    ev_pos = bisect.bisect_right(ev_ids, wm_int)
                    smin = ev_suffix_min[ev_pos]
                    if smin is not None and smin[0] < row_ts:
                        errors.append(
                            f"strategy_trial #{row_id} event_trials_watermark_id={wm_int} "
                            f"滞后于已落库事件行 #{smin[1]}"
                        )
                    else:
                        pass

            # Authoritatively parse `spec_json` and verify `spec_hash`, `objective_enum`,
            # `refs`, `hypothesis_family`, and `embargo_sessions` in O(1) via incremental state.
            if wm_monotone_ok:
                parsed_spec = sp.parse_strategy_spec_json(raw_spec_json)
                raw_refs_map: dict[tuple[str, str, str, str], None] = {}
                for node in _collect_spec_primitives(parsed_spec):
                    if node.kind == "event_ref" and node.event_key is not None:
                        raw_refs_map[
                            (
                                node.event_key,
                                str(node.event_version or ""),
                                str(node.event_spec_hash or ""),
                                str(node.events_version or ""),
                            )
                        ] = None
                        if node.exit_event_ref is not None:
                            ex = node.exit_event_ref
                            raw_refs_map[
                                (
                                    ex.event_key,
                                    ex.event_version,
                                    ex.event_spec_hash,
                                    ex.events_version,
                                )
                            ] = None
                        else:
                            pass
                    else:
                        pass
                resolved_inc: list[dict[str, Any]] = []
                missing_keys: list[str] = []
                for ek, ever_str, esh, evs_ver in sorted(raw_refs_map.keys()):
                    hit = ev_by_ver_hash.get((evs_ver, esh))
                    if hit is None:
                        missing_keys.append(ek)
                    else:
                        efam_h, eid_h = hit
                        resolved_inc.append(
                            {
                                "event_key": ek,
                                "event_version": ever_str,
                                "event_spec_hash": esh,
                                "events_version": evs_ver,
                                "event_id": eid_h,
                                "hypothesis_family": efam_h,
                            }
                        )
                expected_refs = _canonical_ref_entries(resolved_inc)
            else:
                parsed_spec, expected_refs, missing_keys = extract_and_resolve_spec_event_refs(
                    conn,
                    raw_spec_json,
                    watermark_id=max(0, wm_int),
                    ev_rows_cache=ev_all_rows,
                )
            if parsed_spec.spec_hash() != sh:
                errors.append(f"strategy_trial #{row_id} spec_json 规范哈希与 spec_hash 不一致")
            else:
                pass
            if parsed_spec.objective_enum != row["objective_enum"]:
                errors.append(f"strategy_trial #{row_id} objective_enum 与 spec_json 不一致")
            else:
                pass
            if missing_keys:
                errors.append(
                    f"strategy_trial #{row_id} spec_json 引用事件在水印 #{wm_int} 前缺失："
                    f"{', '.join(sorted(set(missing_keys)))}"
                )
            else:
                pass
            exp_fam = _derive_expected_family_from_resolved_refs(
                parsed_spec, expected_refs, protocol_version=proto_ver
            )
            if fam != exp_fam:
                errors.append(
                    f"strategy_trial #{row_id} hypothesis_family 与 spec 派生不一致"
                    f"（期望 {exp_fam}，实测 {fam}）"
                )
            else:
                pass
            if proto_ver in sp.SUPPORTED_STRATEGY_PROTOCOL_VERSIONS:
                exp_emb = sp.effective_embargo_sessions_for_protocol(parsed_spec, proto_ver)
            else:
                exp_emb = sp.effective_embargo_sessions(parsed_spec)
            if lin_obj.get("embargo_sessions") != exp_emb:
                errors.append(
                    f"strategy_trial #{row_id} embargo_sessions 不一致"
                    f"（期望 {exp_emb}，实测 {lin_obj.get('embargo_sessions')}）"
                )
            else:
                pass

            refs_list = lin_obj.get("refs")
            if not isinstance(refs_list, list):
                errors.append(f"strategy_trial #{row_id} lineage_json.refs 必须为列表")
                ev_fams_recomputed: list[dict[str, Any]] = []
                tot_ev_t = 0
                tot_ev_p = 0
                any_null_peek_end = False
            else:
                if refs_list != expected_refs:
                    errors.append(
                        f"strategy_trial #{row_id} lineage_json.refs 与 spec_json 派生不一致"
                    )
                else:
                    pass
                if wm_monotone_ok:
                    fam_vers_inc: dict[str, set[str]] = {}
                    for ref in expected_refs:
                        fam_vers_inc.setdefault(str(ref["hypothesis_family"]), set()).add(
                            str(ref["events_version"])
                        )
                    ev_fams_recomputed = []
                    tot_ev_t = 0
                    tot_ev_p = 0
                    any_null_peek_end = False
                    for efam_k in sorted(fam_vers_inc):
                        vers_k = fam_vers_inc[efam_k]
                        n_t_k = sum(len(ev_fam_trial_hashes.get((efam_k, v), ())) for v in vers_k)
                        peeks_k = ev_fam_peeks.get(efam_k, 0)
                        has_null_k = ev_fam_has_null_end.get(efam_k, False)
                        if has_null_k:
                            any_null_peek_end = True
                        else:
                            pass
                        tot_ev_t += n_t_k
                        tot_ev_p += peeks_k
                        ev_fams_recomputed.append(
                            {
                                "hypothesis_family": efam_k,
                                "events_versions": sorted(vers_k),
                                "trials": n_t_k,
                                "peeks": peeks_k,
                                "last_peek_oos_end": ev_fam_last_end.get(efam_k),
                                "has_null_peek_oos_end": has_null_k,
                            }
                        )
                else:
                    ev_fams_recomputed, tot_ev_t, tot_ev_p, any_null_peek_end = (
                        _recompute_event_lineage_at_watermark(
                            conn,
                            expected_refs,
                            max(0, wm_int),
                            ev_rows_cache=ev_all_rows,
                        )
                    )
                if lin_obj.get("event_families") != ev_fams_recomputed:
                    errors.append(
                        f"strategy_trial #{row_id} lineage_json.event_families 复放不匹配"
                    )
                else:
                    pass

            peer_families = _equivalent_strategy_families(parsed_spec, expected_refs)
            pool_key = _fdr_pool_key(proto_ver)
            exp_strat_trials_incl = len(strat_fam_first_by_proto.get((pool_key, fam), set()))
            exp_strat_peeks_before = (
                sum(strat_family_peeks.get(pf, 0) for pf in peer_families)
                + strat_spec_peeks.get(sh, 0)
                - sum(strat_fam_spec_peeks.get((pf, sh), 0) for pf in peer_families)
            )
            if proto_ver == sp.STRATEGY_PROTOCOL_VERSION_V1_6:
                raw_fs_trials = lin_obj.get("factor_screen_trials", 0)
                fs_trials_int = (
                    raw_fs_trials
                    if isinstance(raw_fs_trials, int)
                    and not isinstance(raw_fs_trials, bool)
                    and raw_fs_trials >= 0
                    else 0
                )
                raw_s1_trials = lin_obj.get("stage1_rejected_trials", 0)
                s1_trials_int = (
                    raw_s1_trials
                    if isinstance(raw_s1_trials, int)
                    and not isinstance(raw_s1_trials, bool)
                    and raw_s1_trials >= 0
                    else 0
                )
                raw_tot_strats = lin_obj.get("total_registered_strategies")
                raw_tot_th = lin_obj.get("total_registered_trial_hashes")
                raw_tot_uh = lin_obj.get("total_registered_union_hashes")
                raw_dsr_m = lin_obj.get("dsr_m_total_registered")
                if not (
                    isinstance(raw_tot_strats, int)
                    and not isinstance(raw_tot_strats, bool)
                    and raw_tot_strats >= 0
                    and isinstance(raw_tot_th, int)
                    and not isinstance(raw_tot_th, bool)
                    and raw_tot_th >= 0
                    and isinstance(raw_tot_uh, int)
                    and not isinstance(raw_tot_uh, bool)
                    and raw_tot_uh >= 0
                    and isinstance(raw_dsr_m, int)
                    and not isinstance(raw_dsr_m, bool)
                    and raw_dsr_m >= 1
                ):
                    errors.append(
                        f"strategy_trial #{row_id} v1.6 缺少合法 total_registered_* / "
                        "dsr_m_total_registered 字段"
                    )
                    exp_n_trials_lineage = (
                        exp_strat_trials_incl + tot_ev_t + fs_trials_int + s1_trials_int
                    )
                else:
                    min_trial_hashes = len(all_strat_trial_hashes_so_far) - 1
                    if raw_tot_th < min_trial_hashes:
                        errors.append(
                            f"strategy_trial #{row_id} total_registered_trial_hashes 低估账本"
                            f"（实测 {raw_tot_th} < 历史至少 {min_trial_hashes}）"
                        )
                    else:
                        pass
                    if raw_tot_uh < len(all_strat_trial_hashes_so_far):
                        errors.append(
                            f"strategy_trial #{row_id} total_registered_union_hashes 低估并集"
                            f"（实测 {raw_tot_uh} < 至少 {len(all_strat_trial_hashes_so_far)}）"
                        )
                    else:
                        pass
                    exp_dsr_m = max(1, raw_tot_uh, raw_tot_strats)
                    if raw_dsr_m != exp_dsr_m:
                        errors.append(
                            f"strategy_trial #{row_id} dsr_m_total_registered 不匹配"
                            f"（期望 {exp_dsr_m}，实测 {raw_dsr_m}）"
                        )
                    else:
                        pass
                    exp_n_trials_lineage = (
                        max(exp_strat_trials_incl, exp_dsr_m)
                        + tot_ev_t
                        + fs_trials_int
                        + s1_trials_int
                    )
            elif proto_ver == sp.STRATEGY_PROTOCOL_VERSION_V1_5:
                raw_fs_trials = lin_obj.get("factor_screen_trials", 0)
                fs_trials_int = (
                    raw_fs_trials
                    if isinstance(raw_fs_trials, int)
                    and not isinstance(raw_fs_trials, bool)
                    and raw_fs_trials >= 0
                    else 0
                )
                raw_s1_trials = lin_obj.get("stage1_rejected_trials", 0)
                s1_trials_int = (
                    raw_s1_trials
                    if isinstance(raw_s1_trials, int)
                    and not isinstance(raw_s1_trials, bool)
                    and raw_s1_trials >= 0
                    else 0
                )
                exp_n_trials_lineage = (
                    exp_strat_trials_incl + tot_ev_t + fs_trials_int + s1_trials_int
                )
            elif proto_ver == sp.STRATEGY_PROTOCOL_VERSION_V1_4:
                raw_fs_trials = lin_obj.get("factor_screen_trials", 0)
                fs_trials_int = (
                    raw_fs_trials
                    if isinstance(raw_fs_trials, int)
                    and not isinstance(raw_fs_trials, bool)
                    and raw_fs_trials >= 0
                    else 0
                )
                exp_n_trials_lineage = exp_strat_trials_incl + tot_ev_t + fs_trials_int
            else:
                exp_n_trials_lineage = exp_strat_trials_incl + tot_ev_t
            exp_lineage_peeks_before = exp_strat_peeks_before + tot_ev_p
            if lin_obj.get("strategy_family_trials_incl") != exp_strat_trials_incl:
                errors.append(
                    f"strategy_trial #{row_id} strategy_family_trials_incl 不匹配"
                    f"（期望 {exp_strat_trials_incl}，实测 "
                    f"{lin_obj.get('strategy_family_trials_incl')}）"
                )
            else:
                pass
            if lin_obj.get("strategy_family_peeks_before") != exp_strat_peeks_before:
                errors.append(
                    f"strategy_trial #{row_id} strategy_family_peeks_before 不匹配"
                    f"（期望 {exp_strat_peeks_before}，实测 "
                    f"{lin_obj.get('strategy_family_peeks_before')}）"
                )
            else:
                pass
            if lin_obj.get("n_trials_lineage") != exp_n_trials_lineage:
                errors.append(
                    f"strategy_trial #{row_id} n_trials_lineage 不匹配"
                    f"（期望 {exp_n_trials_lineage}，实测 {lin_obj.get('n_trials_lineage')}）"
                )
            else:
                pass
            if lin_obj.get("lineage_peeks_before") != exp_lineage_peeks_before:
                errors.append(
                    f"strategy_trial #{row_id} lineage_peeks_before 不匹配"
                    f"（期望 {exp_lineage_peeks_before}，实测 "
                    f"{lin_obj.get('lineage_peeks_before')}）"
                )
            else:
                pass

            # Fresh-Tail lower-bound & sealed OOS boundary replay verification
            max_peek_end, _ = compute_fresh_tail_anchor({"event_families": ev_fams_recomputed})
            if proto_ver not in sp.SUPPORTED_STRATEGY_PROTOCOL_VERSIONS:
                errors.append(
                    f"strategy_trial #{row_id} protocol_version 不受支持"
                    f"（支持 {sorted(sp.SUPPORTED_STRATEGY_PROTOCOL_VERSIONS)}，实测 {proto_ver}）"
                )
            else:
                pass
            row_oos_start = str(row["oos_start"])
            _validate_iso_date(row_oos_start, "oos_start")
            if row_oos_start != verify_core.FINAL_OOS_START:
                errors.append(
                    f"strategy_trial #{row_id} oos_start 篡改"
                    f"（期望 {verify_core.FINAL_OOS_START}，实测 {row_oos_start}）"
                )
            else:
                pass
            for opt_date_col in ("dev_start", "dev_end", "oos_end"):
                opt_val = row[opt_date_col]
                if opt_val is not None:
                    if not _is_canonical_iso_date(opt_val):
                        errors.append(
                            f"strategy_trial #{row_id} {opt_date_col} 非合法 YYYY-MM-DD 日期："
                            f"{opt_val!r}"
                        )
                    else:
                        pass
                else:
                    pass
            min_fresh_start = (
                max(row_oos_start, _add_weekdays(max_peek_end, exp_emb + 1))
                if max_peek_end is not None
                else row_oos_start
            )
            dev_pass_raw = row["dev_pass"]
            fdr_pass_raw = row["fdr_pass"]
            oos_pass_raw = row["oos_pass"]
            lin_oos_scored = lin_obj.get("oos_scored_start")
            if lin_oos_scored is not None:
                if not isinstance(lin_oos_scored, str):
                    errors.append(
                        f"strategy_trial #{row_id} lineage_json.oos_scored_start 格式非法"
                    )
                else:
                    try:
                        _validate_iso_date(lin_oos_scored, "oos_scored_start")
                    except ValueError:
                        errors.append(
                            f"strategy_trial #{row_id} "
                            "lineage_json.oos_scored_start 非合法 ISO 日期"
                        )
                    else:
                        if lin_oos_scored < min_fresh_start:
                            errors.append(
                                f"strategy_trial #{row_id} Fresh-Tail 起点倒退："
                                f"{lin_oos_scored} < {min_fresh_start}"
                            )
                        else:
                            pass
            elif mode == "promote_check" and (
                (dev_pass_raw == 1 and fdr_pass_raw == 1) or oos_pass_raw == 1
            ):
                errors.append(
                    f"strategy_trial #{row_id} 消耗 OOS 窥探但缺少有效 "
                    "lineage_json.oos_scored_start"
                )
            else:
                pass

            # Verdict <-> flag consistency audit (mirrors DDL CHECKs in defense-in-depth)
            if verdict == "pass_dev" and (dev_pass_raw != 1 or not p_valid):
                errors.append(
                    f"strategy_trial #{row_id} verdict=pass_dev 要求 dev_pass=1 且存在有效 p_value"
                )
            elif (
                verdict == "pass_dev"
                and mode == "promote_check"
                and (
                    (row["data_tier"] == "tradeable_etf" and row["survivorship_unverified"] == 0)
                    or not (
                        (fdr_pass_raw is None and oos_pass_raw is None)
                        or (fdr_pass_raw == 1 and oos_pass_raw == 1)
                    )
                )
            ):
                errors.append(
                    f"strategy_trial #{row_id} promote_check 下 verdict=pass_dev 与阶段标记矛盾"
                )
            elif verdict == "fail_dev" and (
                dev_pass_raw != 0
                or fdr_pass_raw is not None
                or oos_pass_raw is not None
                or row["evidence_grade"] is not None
            ):
                errors.append(f"strategy_trial #{row_id} verdict=fail_dev 与阶段标记矛盾")
            elif verdict == "fail_fdr" and (
                mode != "promote_check"
                or dev_pass_raw != 1
                or fdr_pass_raw != 0
                or oos_pass_raw is not None
                or not p_valid
            ):
                errors.append(f"strategy_trial #{row_id} verdict=fail_fdr 与阶段标记矛盾")
            elif verdict in ("fail_oos", "insufficient_oos", "inconclusive_underpowered") and (
                mode != "promote_check"
                or dev_pass_raw != 1
                or fdr_pass_raw != 1
                or oos_pass_raw != 0
                or not p_valid
                or (
                    verdict == "inconclusive_underpowered"
                    and proto_ver not in sp.POOLED_V14_V15_PROTOCOL_VERSIONS
                )
            ):
                errors.append(f"strategy_trial #{row_id} verdict={verdict} 与阶段标记矛盾")
            elif verdict == "error" and (
                dev_pass_raw is not None
                or fdr_pass_raw is not None
                or row["fdr_m"] is not None
                or row["fdr_threshold"] is not None
                or oos_pass_raw is not None
                or row["evidence_grade"] is not None
            ):
                errors.append(f"strategy_trial #{row_id} verdict=error 不得携带 Dev/FDR/OOS 标记")
            else:
                pass
            allowed_oos_fail_verdicts = (
                ("fail_oos", "insufficient_oos", "inconclusive_underpowered")
                if proto_ver in sp.POOLED_V14_V15_PROTOCOL_VERSIONS
                else ("fail_oos", "insufficient_oos")
            )
            if (
                mode == "promote_check"
                and oos_pass_raw == 0
                and verdict not in allowed_oos_fail_verdicts
            ):
                errors.append(
                    f"strategy_trial #{row_id} promote_check 且 oos_pass=0 仅允许 "
                    f"{' / '.join(allowed_oos_fail_verdicts)}"
                )
            else:
                pass
            raw_peeks = row["oos_peek_count"]
            if not isinstance(raw_peeks, int) or isinstance(raw_peeks, bool) or raw_peeks < 0:
                errors.append(f"strategy_trial #{row_id} oos_peek_count 异常：{raw_peeks}")
                actual_peeks = -1
            else:
                actual_peeks = raw_peeks

            if any_null_peek_end and (
                oos_pass_raw == 1
                or (mode == "promote_check" and dev_pass_raw == 1 and fdr_pass_raw == 1)
            ):
                errors.append(
                    f"strategy_trial #{row_id} 上游存在缺失或非规范 oos_end 窥探记录时禁止进入 OOS"
                )
            else:
                pass

            # Cross-check strategy_id binding to `strategies.spec_hash` when set.
            raw_sid = row["strategy_id"]
            if raw_sid is not None:
                linked_sh = strategy_hash_by_id.get(int(raw_sid))
                if linked_sh is None or linked_sh != sh:
                    errors.append(
                        f"strategy_trial #{row_id} strategy_id={raw_sid} 与 spec_hash 不匹配"
                    )
                else:
                    pass
            else:
                pass

            # Tamper-evident G1 / G2 / G3 replay across `explore` -> `promote_check`
            eng_ver = str(row["engine_version"])
            data_fp = str(row["data_fingerprint"])
            spec_key = (eng_ver, proto_ver, sh)
            gate_key = (eng_ver, proto_ver, sh, data_fp)
            if mode == "explore":
                latest_explore_by_spec[spec_key] = (verdict, dev_pass_raw, p_valid, data_fp)
            elif mode == "promote_check":
                prev_exp = latest_explore_by_spec.get(spec_key)
                if prev_exp != ("pass_dev", 1, True, data_fp):
                    errors.append(
                        f"strategy_trial #{row_id} 违背 G1：缺少前置匹配的 explore pass_dev 行"
                    )
                else:
                    pass
                prev_term = terminal_by_key.get(gate_key)
                if prev_term is not None:
                    errors.append(
                        f"strategy_trial #{row_id} 违背 G2：同 4 元组已存在终局裁决 {prev_term}"
                    )
                else:
                    pass
                prev_insuff = insuff_by_key.get(gate_key)
                if prev_insuff is not None:
                    anchor_d, prior_cnt = prev_insuff
                    req_recheck = verify_core.compute_insufficient_oos_recheck_after(
                        anchor_d, prior_cnt
                    )
                    raw_cur_check = row["oos_end"]
                    cur_check_d = (
                        str(raw_cur_check)
                        if raw_cur_check is not None
                        else str(row["created_at"])[:10]
                    )
                    try:
                        _validate_iso_date(cur_check_d, "g3_check_date")
                    except ValueError:
                        errors.append(
                            f"strategy_trial #{row_id} 违背 G3：复检日期非合法 YYYY-MM-DD"
                            f"（{cur_check_d!r}）"
                        )
                    else:
                        if cur_check_d < req_recheck:
                            errors.append(
                                f"strategy_trial #{row_id} 违背 G3：未达 182 日复检期"
                                f"（{cur_check_d} < {req_recheck}）"
                            )
                        else:
                            pass
                else:
                    pass
            else:
                pass

            # Replay upstream referenced events' Dev + FDR verification at watermark `wm_int`.
            if mode == "promote_check" and expected_refs:
                for ref in expected_refs:
                    ref_sh = str(ref["event_spec_hash"])
                    ref_ver = str(ref["events_version"])
                    if wm_monotone_ok:
                        if ev_latest_dev_by_ver_hash.get((ref_ver, ref_sh)) != 1:
                            ref_ok = False
                        else:
                            cache_key = (wm_int, ref_ver)
                            cached_fdr = ev_fdr_cache.get(cache_key)
                            if cached_fdr is None:
                                cached_fdr = verify_core.evaluate_simes_bh_fdr(
                                    ev_fdr_inputs_by_ver.get(ref_ver, ()),
                                    alpha=verify_core.FDR_ALPHA,
                                )
                                ev_fdr_cache[cache_key] = cached_fdr
                            else:
                                pass
                            ev_spec_fdr = cached_fdr.specs.get(ref_sh)
                            ref_ok = ev_spec_fdr is not None and ev_spec_fdr.passed
                    else:
                        ref_ok = _upstream_event_has_verified_dev_fdr(
                            conn,
                            event_spec_hash=ref_sh,
                            events_version=ref_ver,
                            watermark_id=max(0, wm_int),
                            ev_rows_cache=ev_all_rows,
                        )
                    if not ref_ok:
                        errors.append(
                            f"strategy_trial #{row_id} 上游引用事件 "
                            f"{ref['event_key']}（{ref_sh[:12]}）"
                            f"在水印 #{wm_int} 未通过 Dev + FDR 校验"
                        )
                    else:
                        pass
            else:
                pass

            # Two-level FDR replay (static-blocked non-promotable rows skip FDR/OOS cleanly)
            static_blocked_row = (
                mode == "promote_check"
                and dev_pass_raw == 1
                and fdr_pass_raw is None
                and oos_pass_raw is None
                and verdict == "pass_dev"
                and (row["data_tier"] != "tradeable_etf" or row["survivorship_unverified"] == 1)
            )
            if (
                mode == "promote_check"
                and dev_pass_raw == 1
                and not static_blocked_row
                and verdict != "error"
            ):
                if not p_valid:
                    errors.append(
                        f"strategy_trial #{row_id} promote_check 且 dev_pass=1 缺少有效 p_value"
                    )
                else:
                    fdr_table = verify_core.evaluate_simes_bh_fdr(
                        registered_fdr_by_proto.get(_fdr_pool_key(proto_ver), []),
                        alpha=verify_core.FDR_ALPHA,
                    )
                    spec_fdr = fdr_table.specs.get(sh)
                    if spec_fdr is None:
                        errors.append(f"strategy_trial #{row_id} FDR 重放缺少 spec_hash {sh[:12]}")
                    else:
                        if row["fdr_m"] != fdr_table.m_families:
                            errors.append(
                                f"strategy_trial #{row_id} fdr_m 不一致"
                                f"（期望 {fdr_table.m_families}，实测 {row['fdr_m']}）"
                            )
                        else:
                            pass
                        raw_fdr_thr = row["fdr_threshold"]
                        if (
                            not isinstance(raw_fdr_thr, (int, float))
                            or isinstance(raw_fdr_thr, bool)
                            or not math.isfinite(float(raw_fdr_thr))
                            or abs(float(raw_fdr_thr) - spec_fdr.within_family_threshold) > 1e-10
                        ):
                            errors.append(
                                f"strategy_trial #{row_id} fdr_threshold 与重放不一致"
                                f"（期望 {spec_fdr.within_family_threshold:.6g}，"
                                f"实测 {raw_fdr_thr}）"
                            )
                        else:
                            pass
                        exp_fdr_pass = 1 if spec_fdr.passed else 0
                        if fdr_pass_raw != exp_fdr_pass:
                            errors.append(
                                f"strategy_trial #{row_id} fdr_pass 与重放不一致"
                                f"（期望 {exp_fdr_pass}，实测 {fdr_pass_raw}）"
                            )
                        else:
                            pass
            else:
                pass

            consumed_peek = mode == "promote_check" and dev_pass_raw == 1 and fdr_pass_raw == 1
            expected_peeks = exp_lineage_peeks_before + (1 if consumed_peek else 0)
            if actual_peeks != expected_peeks:
                errors.append(
                    f"strategy_trial #{row_id} oos_peek_count 异常"
                    f"（期望 {expected_peeks}，实测 {actual_peeks}）"
                )
            else:
                pass
            if consumed_peek:
                if actual_peeks > verify_core.MAX_OOS_PEEKS_UNCONTAMINATED:
                    errors.append(
                        f"strategy_trial #{row_id} 消耗血缘 OOS 窥探后超上限 "
                        f"({actual_peeks} > {verify_core.MAX_OOS_PEEKS_UNCONTAMINATED})"
                    )
                else:
                    pass
                strat_family_peeks[fam] = strat_family_peeks.get(fam, 0) + 1
                strat_spec_peeks[sh] = strat_spec_peeks.get(sh, 0) + 1
                strat_fam_spec_peeks[(fam, sh)] = strat_fam_spec_peeks.get((fam, sh), 0) + 1
            else:
                pass

            # Update G2/G3 replay state after validating the current row.
            if mode == "promote_check":
                if (
                    verdict == "promotable"
                    or (
                        verdict == "fail_oos"
                        and actual_peeks <= verify_core.MAX_OOS_PEEKS_UNCONTAMINATED
                    )
                    or (
                        oos_pass_raw == 1
                        and actual_peeks <= verify_core.MAX_OOS_PEEKS_UNCONTAMINATED
                    )
                ):
                    terminal_by_key.setdefault(gate_key, verdict)
                elif verdict == "insufficient_oos":
                    raw_cur_anchor = row["oos_end"]
                    cur_anchor = (
                        str(raw_cur_anchor)
                        if raw_cur_anchor is not None
                        else str(row["created_at"])[:10]
                    )
                    try:
                        _validate_iso_date(cur_anchor, "insufficient_oos_anchor")
                    except ValueError:
                        errors.append(f"strategy_trial #{row_id} insufficient_oos 缺少有效日期锚点")
                    else:
                        if gate_key not in insuff_by_key:
                            insuff_by_key[gate_key] = (cur_anchor, 1)
                        else:
                            a_d, cnt = insuff_by_key[gate_key]
                            insuff_by_key[gate_key] = (a_d, cnt + 1)
                else:
                    pass
            else:
                pass

            if verdict == "promotable":
                if (
                    mode != "promote_check"
                    or proto_ver not in sp.SUPPORTED_STRATEGY_PROTOCOL_VERSIONS
                    or row_oos_start != verify_core.FINAL_OOS_START
                    or dev_pass_raw != 1
                    or fdr_pass_raw != 1
                    or oos_pass_raw != 1
                    or not p_valid
                    or row["data_tier"] != "tradeable_etf"
                    or row["survivorship_unverified"] != 0
                    or row["evidence_grade"] != "dev_significant_oos_consistent"
                    or not (1 <= actual_peeks <= verify_core.MAX_OOS_PEEKS_UNCONTAMINATED)
                ):
                    errors.append(
                        f"strategy_trial #{row_id} verdict=promotable 与前置条件/数据层级矛盾"
                    )
                else:
                    verified_promotable_hashes.add(sh)
                fam_key = (fam, _fdr_pool_key(proto_ver))
                prev_prom = promoted_by_family_proto.get(fam_key)
                if prev_prom is not None and prev_prom != sh:
                    errors.append(f"strategy_trial #{row_id} 假设族「{fam}」存在多个晋升规格")
                else:
                    promoted_by_family_proto[fam_key] = sh
            else:
                pass

            raw_rep_json = row["report_json"]
            if not isinstance(raw_rep_json, str):
                errors.append(f"strategy_trial #{row_id} report_json 类型异常")
                rep_obj = None
            else:
                rep_obj = json.loads(raw_rep_json)
            if rep_obj is not None and exceeds_json_depth(rep_obj):
                errors.append(
                    f"strategy_trial #{row_id} report_json 嵌套深度超过上限 "
                    f"{MAX_TRIAL_REPORT_JSON_DEPTH}"
                )
            else:
                pass
            if isinstance(rep_obj, dict):
                if (
                    rep_obj.get("verdict") != verdict
                    or rep_obj.get("spec_hash") != sh
                    or rep_obj.get("mode") != mode
                    or rep_obj.get("hypothesis_family") != fam
                ):
                    errors.append(f"strategy_trial #{row_id} report_json 元数据与行字段不一致")
                else:
                    pass
                if "data_fingerprint" in rep_obj and rep_obj.get("data_fingerprint") != data_fp:
                    errors.append(
                        f"strategy_trial #{row_id} report_json.data_fingerprint 与行字段不一致"
                    )
                else:
                    pass
                if (
                    "evidence_grade" in rep_obj
                    and rep_obj.get("evidence_grade") != row["evidence_grade"]
                ):
                    errors.append(
                        f"strategy_trial #{row_id} report_json.evidence_grade 与行字段不一致"
                    )
                else:
                    pass
                if "oos_end" in rep_obj and rep_obj.get("oos_end") != row["oos_end"]:
                    errors.append(f"strategy_trial #{row_id} report_json.oos_end 与行字段不一致")
                else:
                    pass
                for flag_key, col_val in (
                    ("dev_pass", dev_pass_raw),
                    ("fdr_pass", fdr_pass_raw),
                    ("oos_pass", oos_pass_raw),
                ):
                    if flag_key in rep_obj:
                        rep_flag = rep_obj.get(flag_key)
                        norm_flag = (
                            (1 if rep_flag else 0) if isinstance(rep_flag, bool) else rep_flag
                        )
                        if norm_flag != col_val:
                            errors.append(
                                f"strategy_trial #{row_id} report_json.{flag_key} 与行字段不一致"
                            )
                        else:
                            pass
                    else:
                        pass
                if "p_family" in rep_obj:
                    rep_p_raw = rep_obj.get("p_family")
                    if rep_p_raw is None:
                        if p_val is not None:
                            errors.append(
                                f"strategy_trial #{row_id} report_json.p_family 为空但 p_value 非空"
                            )
                        else:
                            pass
                    elif isinstance(rep_p_raw, (int, float)) and not isinstance(rep_p_raw, bool):
                        rep_p = normalize_trial_p_value(float(rep_p_raw))
                        if p_val is None or abs(rep_p - p_val) > 1e-10:
                            errors.append(
                                f"strategy_trial #{row_id} report_json.p_family 与 p_value 不一致"
                            )
                        else:
                            pass
                    else:
                        errors.append(f"strategy_trial #{row_id} report_json.p_family 类型异常")
                else:
                    pass
                rep_oos = rep_obj.get("oos")
                if isinstance(rep_oos, dict):
                    rep_scored = rep_oos.get("oos_scored_start")
                    zero_oos_insuff = (
                        verdict == "insufficient_oos"
                        and oos_pass_raw == 0
                        and row["n_sessions_oos"] == 0
                        and rep_oos.get("status") == "insufficient_oos"
                        and rep_oos.get("n_sessions") == 0
                    )
                    if rep_scored is None:
                        if zero_oos_insuff:
                            pass
                        elif (
                            consumed_peek
                            or oos_pass_raw == 1
                            or (
                                "oos_scored_start" in rep_oos
                                and isinstance(lin_oos_scored, str)
                                and _is_canonical_iso_date(lin_oos_scored)
                            )
                        ):
                            errors.append(
                                f"strategy_trial #{row_id} "
                                "report_json.oos.oos_scored_start 缺失或为空"
                            )
                        else:
                            pass
                    elif not isinstance(rep_scored, str):
                        errors.append(
                            f"strategy_trial #{row_id} report_json.oos.oos_scored_start 格式非法"
                        )
                    else:
                        try:
                            _validate_iso_date(rep_scored, "oos_scored_start")
                        except ValueError:
                            errors.append(
                                f"strategy_trial #{row_id} "
                                "report_json.oos.oos_scored_start 非合法 ISO 日期"
                            )
                        else:
                            if rep_scored < min_fresh_start:
                                errors.append(
                                    f"strategy_trial #{row_id} "
                                    "report_json.oos.oos_scored_start "
                                    f"违背 Fresh-Tail 下界（{rep_scored} < {min_fresh_start}）"
                                )
                            elif (
                                isinstance(lin_oos_scored, str)
                                and _is_canonical_iso_date(lin_oos_scored)
                                and rep_scored < lin_oos_scored
                            ):
                                errors.append(
                                    f"strategy_trial #{row_id} "
                                    "report_json.oos.oos_scored_start 早于 "
                                    "lineage_json.oos_scored_start"
                                    f"（{rep_scored} < {lin_oos_scored}）"
                                )
                            else:
                                pass
                else:
                    pass
            elif isinstance(raw_rep_json, str):
                errors.append(f"strategy_trial #{row_id} report_json 根结构非对象")
            else:
                pass
        except (
            ValueError,
            TypeError,
            RecursionError,
            json.JSONDecodeError,
            KeyError,
            OverflowError,
            sp.StrategySpecError,
        ) as exc:
            errors.append(f"strategy_trial #{row_label} 行校验异常：{type(exc).__name__}: {exc}")

        expected_prev = raw_row_hash if isinstance(raw_row_hash, str) else None

    # 8) Audit `strategies` rows for cryptographic definition binding & promoted trial backing
    promoted_keys: set[str] = set()
    for srow in strategy_rows:
        sid = srow["id"]
        skey = str(srow["key"])
        ssh = str(srow["spec_hash"])
        sstatus = str(srow["status"])
        sdef = srow["definition_json"]
        if not isinstance(sdef, str):
            errors.append(f"strategies #{sid} definition_json 类型异常")
        else:
            try:
                parsed_sdef = sp.parse_strategy_spec_json(sdef)
            except (sp.StrategySpecError, ValueError, TypeError) as exc:
                errors.append(f"strategies #{sid} definition_json 解析失败：{exc}")
            else:
                if parsed_sdef.spec_hash() != ssh:
                    errors.append(f"strategies #{sid} definition_json 与 spec_hash 不一致")
                else:
                    pass
        if sstatus == "promoted":
            if ssh not in verified_promotable_hashes:
                errors.append(
                    f"strategies #{sid} status=promoted 缺少匹配的已核验 promotable 账本记录"
                )
            else:
                pass
            if skey in promoted_keys:
                errors.append(f"strategies #{sid} key={skey!r} 存在多条 promoted 记录")
            else:
                promoted_keys.add(skey)
        else:
            pass

    # 9) Also verify upstream event_trials chain integrity
    ev_ok, ev_errs = verify_event_trial_chain(conn)
    if not ev_ok:
        for e in ev_errs:
            errors.append(f"上游 event_trials 链异常：{e}")
    else:
        pass

    return len(errors) == 0, errors


# ---------------------------------------------------------------------------
# Persisted Monte Carlo Simulation Snapshots (`simulation_runs`, Migration #21)
# ---------------------------------------------------------------------------


def get_simulation_run(conn: sqlite3.Connection, run_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM simulation_runs WHERE id = ?",
        (int(run_id),),
    ).fetchone()


def find_simulation_run_by_dedup(
    conn: sqlite3.Connection,
    *,
    spec_hash: str,
    data_fingerprint: str,
    config_hash: str,
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM simulation_runs "
        "WHERE spec_hash = ? AND data_fingerprint = ? AND config_hash = ?",
        (spec_hash, data_fingerprint, config_hash),
    ).fetchone()


def save_simulation_run(
    conn: sqlite3.Connection,
    *,
    created_at: str,
    mc_version: str,
    engine: str,
    scenario_id: str,
    strategy_id: int | None,
    event_id: int | None,
    spec_hash: str,
    data_fingerprint: str,
    config_hash: str,
    mc_seed: str,
    split: str,
    n_paths: int,
    horizon_sessions: int,
    actor: str,
    actor_id: str | None,
    report_json: str,
    force_new: bool = False,
) -> tuple[sqlite3.Row, bool]:
    """Persist a Monte Carlo simulation run with deterministic dedup unless `force_new=True`.

    Returns `(row, replayed)` where `replayed=True` indicates an existing deduplicated snapshot
    was returned without inserting a duplicate row. Caller owns commit / generation bump.
    """
    existing = find_simulation_run_by_dedup(
        conn,
        spec_hash=spec_hash,
        data_fingerprint=data_fingerprint,
        config_hash=config_hash,
    )
    if existing is not None and not force_new:
        return existing, True
    else:
        pass

    effective_config_hash = config_hash
    if existing is not None and force_new:
        attempt = 1
        while True:
            cand = hashlib.sha256(f"{config_hash}|force_new={attempt}".encode()).hexdigest()
            if (
                find_simulation_run_by_dedup(
                    conn,
                    spec_hash=spec_hash,
                    data_fingerprint=data_fingerprint,
                    config_hash=cand,
                )
                is None
            ):
                effective_config_hash = cand
                break
            else:
                attempt += 1
    else:
        pass

    cur = conn.execute(
        "INSERT INTO simulation_runs ("
        "created_at, mc_version, engine, scenario_id, strategy_id, event_id, "
        "spec_hash, data_fingerprint, config_hash, mc_seed, split, n_paths, "
        "horizon_sessions, actor, actor_id, report_json"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            created_at,
            mc_version,
            engine,
            scenario_id,
            strategy_id,
            event_id,
            spec_hash,
            data_fingerprint,
            effective_config_hash,
            mc_seed,
            split,
            int(n_paths),
            int(horizon_sessions),
            actor,
            actor_id,
            report_json,
        ),
    )
    saved = get_simulation_run(conn, int(cur.lastrowid or 0))
    assert saved is not None
    return saved, False


def list_simulation_runs(
    conn: sqlite3.Connection,
    *,
    strategy_id: int | None = None,
    event_id: int | None = None,
    spec_hash: str | None = None,
    engine: str | None = None,
    limit: int = 20,
) -> list[sqlite3.Row]:
    clauses: list[str] = []
    params: list[Any] = []
    if strategy_id is not None:
        clauses.append("strategy_id = ?")
        params.append(int(strategy_id))
    else:
        pass
    if event_id is not None:
        clauses.append("event_id = ?")
        params.append(int(event_id))
    else:
        pass
    if spec_hash is not None and spec_hash.strip():
        clauses.append("spec_hash = ?")
        params.append(spec_hash.strip())
    else:
        pass
    if engine is not None and engine.strip():
        clauses.append("engine = ?")
        params.append(engine.strip())
    else:
        pass
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    safe_limit = max(1, min(int(limit), 500))
    params.append(safe_limit)
    return list(
        conn.execute(
            f"SELECT * FROM simulation_runs {where_sql} ORDER BY created_at DESC, id DESC LIMIT ?",
            params,
        )
    )


def list_dev_simulation_runs_for_spec(
    conn: sqlite3.Connection,
    spec_hash: str,
    *,
    strategy_id: int | None = None,
    limit: int = 200,
) -> list[sqlite3.Row]:
    """Return valid `dev_only` simulation runs for `spec_hash` ordered newest-first.

    Strictly filters out `full_unsealed` rows, malformed JSON, and invalid (`valid != True`) runs.
    When `strategy_id` is provided, matches runs bound to that `strategy_id` or unbound (`NULL`)
    runs with matching `spec_hash`.
    """
    cleaned_hash = spec_hash.strip()
    if not cleaned_hash:
        return []
    else:
        pass
    safe_limit = max(1, min(int(limit), 500))
    if strategy_id is not None:
        rows = list(
            conn.execute(
                "SELECT * FROM simulation_runs "
                "WHERE split = 'dev_only' AND spec_hash = ? "
                "AND (strategy_id = ? OR strategy_id IS NULL) "
                "ORDER BY created_at DESC, id DESC LIMIT ?",
                (cleaned_hash, int(strategy_id), safe_limit),
            )
        )
    else:
        rows = list(
            conn.execute(
                "SELECT * FROM simulation_runs "
                "WHERE split = 'dev_only' AND spec_hash = ? "
                "ORDER BY created_at DESC, id DESC LIMIT ?",
                (cleaned_hash, safe_limit),
            )
        )
    valid_rows: list[sqlite3.Row] = []
    for row in rows:
        raw_rep = row["report_json"]
        if not isinstance(raw_rep, str):
            continue
        else:
            pass
        try:
            parsed_rep = json.loads(raw_rep)
        except json.JSONDecodeError:
            continue
        if not isinstance(parsed_rep, dict):
            continue
        else:
            pass
        if parsed_rep.get("valid") is not True:
            continue
        else:
            pass
        rep_split = parsed_rep.get("split")
        if rep_split is not None and rep_split != "dev_only":
            continue
        else:
            valid_rows.append(row)
    return valid_rows


# ---------------------------------------------------------------------------
# Stage-1 Screening Audit (Censored p=1.0 FDR Accounting) & Split Facts (Migration #26)
# ---------------------------------------------------------------------------


def record_screening_audit(
    conn: sqlite3.Connection,
    *,
    created_at: str,
    kind: str,
    hypothesis_family: str,
    spec_hash: str,
    stage: str = "stage1_perf_rejected",
    reason: str | None = None,
) -> bool:
    """Append-only idempotent Stage-1 screening telemetry row (`UNIQUE(kind, family, spec_hash)`).

    Returns `True` when a new censored trial row was inserted, `False` when already recorded.
    """
    cleaned_kind = kind.strip().lower()
    if cleaned_kind not in ("strategy", "event"):
        raise ValueError(f"invalid screening_audit kind: {kind!r}")
    else:
        pass
    cleaned_family = hypothesis_family.strip()
    if not cleaned_family:
        raise ValueError("screening_audit hypothesis_family must be non-empty")
    else:
        pass
    cleaned_hash = spec_hash.strip().lower()
    if len(cleaned_hash) != 64:
        raise ValueError(f"screening_audit spec_hash must be 64 hex chars, got {len(cleaned_hash)}")
    else:
        pass
    cleaned_stage = stage.strip()
    if not cleaned_stage:
        raise ValueError("screening_audit stage must be non-empty")
    else:
        pass
    cur = conn.execute(
        "INSERT OR IGNORE INTO screening_audit "
        "(created_at, kind, hypothesis_family, spec_hash, stage, reason) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (created_at, cleaned_kind, cleaned_family, cleaned_hash, cleaned_stage, reason),
    )
    return int(cur.rowcount or 0) > 0


def count_screening_audit(
    conn: sqlite3.Connection,
    *,
    kind: str,
    hypothesis_family: str | None = None,
    stage: str | None = "stage1_perf_rejected",
) -> int:
    """Count distinct censored Stage-1 screening rows for conservative `p=1.0` FDR accounting."""
    cleaned_kind = kind.strip().lower()
    clauses = ["kind = ?"]
    params: list[Any] = [cleaned_kind]
    if hypothesis_family is not None:
        clauses.append("hypothesis_family = ?")
        params.append(hypothesis_family.strip())
    else:
        pass
    if stage is not None:
        clauses.append("stage = ?")
        params.append(stage.strip())
    else:
        pass
    sql = f"SELECT COUNT(*) AS cnt FROM screening_audit WHERE {' AND '.join(clauses)}"
    row = conn.execute(sql, params).fetchone()
    return int(row[0]) if row is not None else 0


def list_screening_audit_counts_by_family(
    conn: sqlite3.Connection,
    *,
    kind: str,
    stage: str | None = "stage1_perf_rejected",
) -> dict[str, int]:
    """Return `{hypothesis_family: count}` of censored Stage-1 screening audit rows."""
    cleaned_kind = kind.strip().lower()
    if stage is not None:
        rows = conn.execute(
            "SELECT hypothesis_family, COUNT(*) AS cnt FROM screening_audit "
            "WHERE kind = ? AND stage = ? GROUP BY hypothesis_family ORDER BY hypothesis_family",
            (cleaned_kind, stage.strip()),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT hypothesis_family, COUNT(*) AS cnt FROM screening_audit "
            "WHERE kind = ? GROUP BY hypothesis_family ORDER BY hypothesis_family",
            (cleaned_kind,),
        ).fetchall()
    return {str(r[0]): int(r[1]) for r in rows}


def upsert_splits(
    conn: sqlite3.Connection,
    symbol: str,
    splits: Iterable[tuple[str, float]],
    source: str,
    updated_at: str,
) -> int:
    """Persist point-in-time stock/ETF split ratios `(ex_date, ratio)` cleanly (caller commits)."""
    sym = symbol.strip().upper()
    rows = [(sym, ex_date, float(ratio), source, updated_at) for ex_date, ratio in splits]
    if not rows:
        return 0
    else:
        pass
    conn.executemany(
        "INSERT INTO splits (symbol, ex_date, ratio, source, updated_at) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT (symbol, ex_date) DO UPDATE SET "
        "ratio = excluded.ratio, source = excluded.source, updated_at = excluded.updated_at",
        rows,
    )
    return len(rows)


def get_splits(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    as_of: str | None = None,
) -> list[tuple[str, float]]:
    """Return `(ex_date, ratio)` split facts ordered ascending, optionally bounded by `as_of`."""
    sym = symbol.strip().upper()
    if as_of is None:
        rows = conn.execute(
            "SELECT ex_date, ratio FROM splits WHERE symbol = ? ORDER BY ex_date ASC",
            (sym,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT ex_date, ratio FROM splits WHERE symbol = ? AND ex_date <= ? "
            "ORDER BY ex_date ASC",
            (sym, as_of),
        ).fetchall()
    return [(str(r[0]), float(r[1])) for r in rows]


# ---------------------------------------------------------------------------
# v7.0 Persistent Screen Snapshots, Watchlist Sync/Triggers & News Briefs
# ---------------------------------------------------------------------------


def get_screen_snapshot(
    conn: sqlite3.Connection,
    key: str,
    *,
    generation: int,
    session_day: str,
) -> sqlite3.Row | None:
    """Load a persisted pre-gzipped HTTP screen snapshot if generation & session_day match."""
    try:
        return conn.execute(
            "SELECT key, generation, session_day, etag, content_type, gzip_blob, updated_at "
            "FROM screen_snapshots "
            "WHERE key = ? AND generation = ? AND session_day = ?",
            (key, int(generation), session_day),
        ).fetchone()
    except sqlite3.OperationalError:
        return None


def list_screen_snapshots(
    conn: sqlite3.Connection,
    *,
    generation: int,
) -> list[sqlite3.Row]:
    """Load all persisted pre-gzipped HTTP screen snapshots for `generation`."""
    try:
        return conn.execute(
            "SELECT key, generation, session_day, etag, content_type, gzip_blob, updated_at "
            "FROM screen_snapshots "
            "WHERE generation = ? "
            "ORDER BY updated_at DESC, key ASC",
            (int(generation),),
        ).fetchall()
    except sqlite3.OperationalError:
        return []


def upsert_screen_snapshot(
    conn: sqlite3.Connection,
    *,
    key: str,
    generation: int,
    session_day: str,
    etag: str,
    content_type: str,
    gzip_blob: bytes,
    updated_at: str,
) -> None:
    """Persist a pre-gzipped HTTP screen snapshot cleanly (caller commits)."""
    conn.execute(
        "INSERT INTO screen_snapshots "
        "(key, generation, session_day, etag, content_type, gzip_blob, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (key) DO UPDATE SET "
        "generation = excluded.generation, session_day = excluded.session_day, "
        "etag = excluded.etag, content_type = excluded.content_type, "
        "gzip_blob = excluded.gzip_blob, updated_at = excluded.updated_at",
        (
            key,
            int(generation),
            session_day,
            etag,
            content_type,
            sqlite3.Binary(gzip_blob),
            updated_at,
        ),
    )


def delete_stale_screen_snapshots(conn: sqlite3.Connection, *, keep_generation: int) -> int:
    """Remove persisted screen snapshots from superseded generations (caller commits)."""
    cur = conn.execute(
        "DELETE FROM screen_snapshots WHERE generation != ?",
        (int(keep_generation),),
    )
    return int(cur.rowcount or 0)


def sync_watchlist_lists(
    conn: sqlite3.Connection,
    *,
    plan_symbols: Sequence[str],
    portfolio_symbols: Sequence[str],
    prune: bool,
    added_at: str,
    watch_symbols: Sequence[str] = (),
    prune_watch: bool = False,
    prune_buckets: Sequence[str] | None = None,
    known_etf_symbols: Iterable[str] = (),
) -> tuple[list[str], list[str], list[str]]:
    """Sync `'portfolio'`, `'plan'`, and `'watch'` lists with `portfolio > plan > watch`.

    Returns `(added, moved, pruned)` (caller commits). Never deletes or modifies `'index'` rows.
    Supports both stocks and ETFs (`kind IN ('stock', 'etf')`); preserves existing instrument kind
    and classifies symbols in `known_etf_symbols` as `'etf'` on insert.
    When `prune_buckets` is provided, prunes ONLY unlisted rows whose current bucket is in
    `prune_buckets` (plus `'watch'` if `prune_watch=True`), so partial single-bucket syncs
    never wipe the omitted bucket.
    When `prune_buckets is None`:
    - `prune=True` removes all unlisted `('plan', 'portfolio', 'watch')` rows.
    - `prune=False` and `prune_watch=True` removes ONLY unlisted `'watch'` rows.
    """
    existing = {
        str(r["symbol"]): str(r["list"])
        for r in conn.execute("SELECT symbol, list FROM watchlist").fetchall()
    }
    etf_set = {str(s).strip().upper() for s in known_etf_symbols if str(s).strip()}
    desired: dict[str, str] = {}
    for sym in portfolio_symbols:
        desired[sym] = "portfolio"
    for sym in plan_symbols:
        if sym not in desired:
            desired[sym] = "plan"
        else:
            pass
    for sym in watch_symbols:
        if sym not in desired:
            desired[sym] = "watch"
        else:
            pass

    added: list[str] = []
    moved: list[str] = []
    pruned: list[str] = []

    for sym, target_list in desired.items():
        cur_list = existing.get(sym)
        if cur_list == "index":
            continue
        elif cur_list is None:
            if instrument(conn, sym) is None:
                default_kind = "etf" if sym in etf_set else "stock"
                upsert_instrument(conn, sym, default_kind, None)
            else:
                pass
            conn.execute(
                "INSERT INTO watchlist (symbol, list, holding, starred, added_at) "
                "VALUES (?, ?, 0, 0, ?)",
                (sym, target_list, added_at),
            )
            added.append(sym)
        elif cur_list != target_list:
            conn.execute(
                "UPDATE watchlist SET list = ?, holding = 0 WHERE symbol = ?",
                (target_list, sym),
            )
            moved.append(sym)
        else:
            pass

    if prune_buckets is not None:
        allowed_prune = {b for b in prune_buckets if b in ("plan", "portfolio", "watch")}
        if prune_watch:
            allowed_prune.add("watch")
        else:
            pass
        for sym, cur_list in existing.items():
            if cur_list in allowed_prune and sym not in desired:
                conn.execute("DELETE FROM watchlist WHERE symbol = ?", (sym,))
                pruned.append(sym)
            else:
                pass
    elif prune:
        for sym, cur_list in existing.items():
            if cur_list in ("plan", "portfolio", "watch") and sym not in desired:
                conn.execute("DELETE FROM watchlist WHERE symbol = ?", (sym,))
                pruned.append(sym)
            else:
                pass
    elif prune_watch:
        for sym, cur_list in existing.items():
            if cur_list == "watch" and sym not in desired:
                conn.execute("DELETE FROM watchlist WHERE symbol = ?", (sym,))
                pruned.append(sym)
            else:
                pass
    else:
        pass

    return added, moved, pruned


def list_watchlist_triggers(
    conn: sqlite3.Connection,
    *,
    symbol: str | None = None,
    active_only: bool = True,
) -> list[sqlite3.Row]:
    """List persisted watchlist alert triggers ordered by symbol and id."""
    clauses: list[str] = []
    params: list[Any] = []
    if symbol is not None and symbol.strip():
        clauses.append("symbol = ?")
        params.append(symbol.strip().upper())
    else:
        pass
    if active_only:
        clauses.append("active = 1")
    else:
        pass
    where_sql = f"WHERE {' AND '.join(clauses)} " if clauses else ""
    return conn.execute(
        "SELECT id, symbol, metric, op, value, note, active, created_at, updated_at "
        f"FROM watchlist_triggers {where_sql}"
        "ORDER BY symbol ASC, id ASC",
        params,
    ).fetchall()


def get_watchlist_trigger(conn: sqlite3.Connection, trigger_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, symbol, metric, op, value, note, active, created_at, updated_at "
        "FROM watchlist_triggers WHERE id = ?",
        (int(trigger_id),),
    ).fetchone()


def create_watchlist_trigger(
    conn: sqlite3.Connection,
    *,
    symbol: str,
    metric: str,
    op: str,
    value: float,
    note: str,
    created_at: str,
) -> sqlite3.Row:
    """Insert a watchlist alert trigger and return the newly created row (caller commits)."""
    cur = conn.execute(
        "INSERT INTO watchlist_triggers "
        "(symbol, metric, op, value, note, active, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
        (symbol.strip().upper(), metric, op, float(value), note, created_at, created_at),
    )
    row = get_watchlist_trigger(conn, int(cur.lastrowid))
    assert row is not None
    return row


def delete_watchlist_trigger(conn: sqlite3.Connection, trigger_id: int) -> bool:
    """Delete a watchlist alert trigger by ID; returns True if a row was deleted."""
    cur = conn.execute("DELETE FROM watchlist_triggers WHERE id = ?", (int(trigger_id),))
    return int(cur.rowcount or 0) > 0


def update_watchlist_trigger(
    conn: sqlite3.Connection,
    trigger_id: int,
    *,
    op: str | None = None,
    value: float | None = None,
    note: str | None = None,
    active: bool | None = None,
    updated_at: str,
) -> sqlite3.Row | None:
    """Update mutable fields of a watchlist alert trigger and return the row (caller commits)."""
    existing = get_watchlist_trigger(conn, trigger_id)
    if existing is None:
        return None
    else:
        pass
    sets: list[str] = []
    params: list[Any] = []
    if op is not None:
        sets.append("op = ?")
        params.append(op)
    else:
        pass
    if value is not None:
        sets.append("value = ?")
        params.append(float(value))
    else:
        pass
    if note is not None:
        sets.append("note = ?")
        params.append(note)
    else:
        pass
    if active is not None:
        sets.append("active = ?")
        params.append(1 if active else 0)
    else:
        pass
    sets.append("updated_at = ?")
    params.append(updated_at)
    params.append(int(trigger_id))
    conn.execute(
        f"UPDATE watchlist_triggers SET {', '.join(sets)} WHERE id = ?",
        params,
    )
    return get_watchlist_trigger(conn, trigger_id)


def create_watchlist_triggers_batch(
    conn: sqlite3.Connection,
    items: Sequence[Mapping[str, Any]],
    *,
    created_at: str,
) -> list[sqlite3.Row]:
    """Insert multiple watchlist alert triggers within caller's transaction and return rows."""
    out: list[sqlite3.Row] = []
    for item in items:
        row = create_watchlist_trigger(
            conn,
            symbol=str(item["symbol"]),
            metric=str(item["metric"]),
            op=str(item["op"]),
            value=float(item["value"]),
            note=str(item.get("note", "")),
            created_at=created_at,
        )
        out.append(row)
    return out


def get_pinned_portfolio_preset(
    conn: sqlite3.Connection,
    preset_key: str = "default",
) -> sqlite3.Row | None:
    """Return a persisted multi-strategy pinned portfolio preset by key, or None."""
    return conn.execute(
        "SELECT preset_key, strategy_ids_json, weighting, rebalance, cov_window, actor, updated_at "
        "FROM pinned_portfolio_presets WHERE preset_key = ?",
        (preset_key.strip(),),
    ).fetchone()


def list_pinned_portfolio_presets(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """List all persisted pinned portfolio presets ordered by preset_key."""
    return conn.execute(
        "SELECT preset_key, strategy_ids_json, weighting, rebalance, cov_window, actor, updated_at "
        "FROM pinned_portfolio_presets ORDER BY preset_key ASC"
    ).fetchall()


def upsert_pinned_portfolio_preset(
    conn: sqlite3.Connection,
    *,
    preset_key: str = "default",
    strategy_ids: Sequence[int] | None = None,
    strategy_ids_json: str | None = None,
    weighting: str,
    rebalance: str,
    cov_window: int = 126,
    actor: str = "agent",
    updated_at: str,
) -> sqlite3.Row:
    """Upsert a pinned multi-strategy combiner preset (caller commits)."""
    key = preset_key.strip()
    if not key:
        raise ValueError("preset_key must be non-empty")
    else:
        pass
    if strategy_ids is not None:
        ids_json = json.dumps([int(sid) for sid in strategy_ids], separators=(",", ":"))
    elif strategy_ids_json is not None:
        parsed_ids = json.loads(strategy_ids_json)
        if not isinstance(parsed_ids, list) or not all(
            isinstance(x, int) and not isinstance(x, bool) for x in parsed_ids
        ):
            raise ValueError("strategy_ids_json must be a JSON array of integers")
        else:
            ids_json = json.dumps(parsed_ids, separators=(",", ":"))
    else:
        raise ValueError("either strategy_ids or strategy_ids_json is required")

    conn.execute(
        "INSERT INTO pinned_portfolio_presets ("
        "preset_key, strategy_ids_json, weighting, rebalance, cov_window, actor, updated_at"
        ") VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (preset_key) DO UPDATE SET "
        "strategy_ids_json = excluded.strategy_ids_json, "
        "weighting = excluded.weighting, "
        "rebalance = excluded.rebalance, "
        "cov_window = excluded.cov_window, "
        "actor = excluded.actor, "
        "updated_at = excluded.updated_at",
        (key, ids_json, weighting, rebalance, int(cov_window), actor, updated_at),
    )
    saved = get_pinned_portfolio_preset(conn, key)
    assert saved is not None
    return saved


_PLAYBOOK_COLUMNS = (
    "sector_key, title, primary_multiple, secondary_drivers_json, peer_symbols_json, "
    "thesis_md, three_proofs_json, status, version, actor, updated_at"
)


def list_sector_playbooks(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    include_archived: bool = False,
) -> list[sqlite3.Row]:
    """List persisted buy-side sector playbooks."""
    if status is not None:
        return list(
            conn.execute(
                f"SELECT {_PLAYBOOK_COLUMNS} FROM sector_playbooks "
                "WHERE status = ? ORDER BY updated_at DESC, sector_key ASC",
                (status,),
            )
        )
    elif not include_archived:
        return list(
            conn.execute(
                f"SELECT {_PLAYBOOK_COLUMNS} FROM sector_playbooks "
                "WHERE status != 'archived' "
                "ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END, sector_key ASC"
            )
        )
    else:
        return list(
            conn.execute(
                f"SELECT {_PLAYBOOK_COLUMNS} FROM sector_playbooks "
                "ORDER BY CASE status "
                "WHEN 'active' THEN 0 WHEN 'pending_review' THEN 1 ELSE 2 END, "
                "sector_key ASC"
            )
        )


def get_sector_playbook(conn: sqlite3.Connection, sector_key: str) -> sqlite3.Row | None:
    """Return a single persisted sector playbook by `sector_key`, or None."""
    return conn.execute(
        f"SELECT {_PLAYBOOK_COLUMNS} FROM sector_playbooks WHERE sector_key = ?",
        (sector_key.strip(),),
    ).fetchone()


def upsert_sector_playbook(
    conn: sqlite3.Connection,
    *,
    sector_key: str,
    title: str,
    primary_multiple: str,
    secondary_drivers_json: str,
    peer_symbols_json: str,
    thesis_md: str,
    three_proofs_json: str,
    status: str = "pending_review",
    actor: str = "agent",
    updated_at: str,
) -> sqlite3.Row:
    """Create or update a sector playbook, incrementing `version` on conflict (caller commits)."""
    key = sector_key.strip()
    if not key:
        raise ValueError("sector_key must be non-empty")
    else:
        pass
    conn.execute(
        "INSERT INTO sector_playbooks ("
        "sector_key, title, primary_multiple, secondary_drivers_json, peer_symbols_json, "
        "thesis_md, three_proofs_json, status, version, actor, updated_at"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?) "
        "ON CONFLICT (sector_key) DO UPDATE SET "
        "title = excluded.title, "
        "primary_multiple = excluded.primary_multiple, "
        "secondary_drivers_json = excluded.secondary_drivers_json, "
        "peer_symbols_json = excluded.peer_symbols_json, "
        "thesis_md = excluded.thesis_md, "
        "three_proofs_json = excluded.three_proofs_json, "
        "status = excluded.status, "
        "version = sector_playbooks.version + 1, "
        "actor = excluded.actor, "
        "updated_at = excluded.updated_at",
        (
            key,
            title,
            primary_multiple,
            secondary_drivers_json,
            peer_symbols_json,
            thesis_md,
            three_proofs_json,
            status,
            actor,
            updated_at,
        ),
    )
    saved = get_sector_playbook(conn, key)
    assert saved is not None
    return saved


def decide_sector_playbook(
    conn: sqlite3.Connection,
    sector_key: str,
    *,
    action: str,
    actor: str = "human",
    updated_at: str,
) -> sqlite3.Row | None:
    """Approve (`active`) or reject/archive (`archived`) a sector playbook (caller commits)."""
    if action == "approve":
        new_status = "active"
    elif action in ("archive", "reject"):
        new_status = "archived"
    else:
        raise ValueError(f"unsupported playbook decision action: {action!r}")
    key = sector_key.strip()
    existing = get_sector_playbook(conn, key)
    if existing is None:
        return None
    else:
        pass
    conn.execute(
        "UPDATE sector_playbooks SET status = ?, actor = ?, updated_at = ? WHERE sector_key = ?",
        (new_status, actor, updated_at, key),
    )
    return get_sector_playbook(conn, key)


def upsert_news_briefs(
    conn: sqlite3.Connection,
    briefs: Sequence[Mapping[str, Any]],
) -> tuple[int, int, list[str]]:
    """Idempotently upsert GrokBot news briefs by `dedup_hash` (caller commits).

    Returns `(inserted_count, updated_count, dedup_hashes)`.
    """
    if not briefs:
        return 0, 0, []
    else:
        pass
    hashes = [str(b["dedup_hash"]) for b in briefs]
    unique_hashes = list(dict.fromkeys(hashes))
    ph = ",".join("?" for _ in unique_hashes)
    existing = {
        str(r[0])
        for r in conn.execute(
            f"SELECT dedup_hash FROM news_briefs WHERE dedup_hash IN ({ph})",
            unique_hashes,
        ).fetchall()
    }
    inserted = 0
    updated = 0
    seen_in_batch: set[str] = set()
    for item in briefs:
        dh = str(item["dedup_hash"])
        if dh in existing or dh in seen_in_batch:
            updated += 1
        else:
            inserted += 1
        seen_in_batch.add(dh)
        raw_lang = str(item.get("lang") or "en").strip().lower()
        lang_val = "zh" if raw_lang == "zh" else "en"
        conn.execute(
            "INSERT INTO news_briefs ("
            "dedup_hash, scope, symbol, pillar, catalyst_type, sentiment, importance, "
            "title, summary, tags_json, source_name, source_url, published_at, "
            "ingested_at, expires_at, title_en, summary_en, lang, translated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (dedup_hash) DO UPDATE SET "
            "scope = excluded.scope, symbol = excluded.symbol, pillar = excluded.pillar, "
            "catalyst_type = excluded.catalyst_type, sentiment = excluded.sentiment, "
            "importance = excluded.importance, "
            "title = CASE WHEN news_briefs.lang = 'zh' AND excluded.lang = 'en' "
            "THEN news_briefs.title ELSE excluded.title END, "
            "summary = CASE WHEN news_briefs.lang = 'zh' AND excluded.lang = 'en' "
            "THEN news_briefs.summary ELSE excluded.summary END, "
            "tags_json = excluded.tags_json, source_name = excluded.source_name, "
            "source_url = excluded.source_url, published_at = excluded.published_at, "
            "ingested_at = excluded.ingested_at, expires_at = excluded.expires_at, "
            "title_en = CASE WHEN news_briefs.lang = 'zh' AND excluded.lang = 'en' "
            "THEN news_briefs.title_en ELSE COALESCE(excluded.title_en, news_briefs.title_en) END, "
            "summary_en = CASE WHEN news_briefs.lang = 'zh' AND excluded.lang = 'en' "
            "THEN news_briefs.summary_en "
            "ELSE COALESCE(excluded.summary_en, news_briefs.summary_en) END, "
            "lang = CASE WHEN news_briefs.lang = 'zh' AND excluded.lang = 'en' "
            "THEN news_briefs.lang ELSE excluded.lang END, "
            "translated_at = CASE WHEN news_briefs.lang = 'zh' AND excluded.lang = 'en' "
            "THEN news_briefs.translated_at ELSE excluded.translated_at END",
            (
                dh,
                str(item["scope"]),
                item.get("symbol"),
                item.get("pillar"),
                str(item["catalyst_type"]),
                int(item["sentiment"]),
                int(item["importance"]),
                str(item["title"]),
                str(item["summary"]),
                str(item["tags_json"]),
                str(item["source_name"]),
                item.get("source_url"),
                str(item["published_at"]),
                str(item["ingested_at"]),
                str(item["expires_at"]),
                item.get("title_en"),
                item.get("summary_en"),
                lang_val,
                item.get("translated_at"),
            ),
        )
    return inserted, updated, unique_hashes


def existing_translated_hashes(
    conn: sqlite3.Connection,
    hashes: Sequence[str],
) -> set[str]:
    """Return the subset of `dedup_hash` values already persisted with `lang = 'zh'`."""
    unique_hashes = list(dict.fromkeys(str(h) for h in hashes if h))
    if not unique_hashes:
        return set()
    else:
        pass
    found: set[str] = set()
    chunk_size = 500
    for start in range(0, len(unique_hashes), chunk_size):
        chunk = unique_hashes[start : start + chunk_size]
        ph = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT dedup_hash FROM news_briefs WHERE lang = 'zh' AND dedup_hash IN ({ph})",
            chunk,
        ).fetchall()
        found.update(str(r[0]) for r in rows)
    return found


def prune_expired_news_briefs(
    conn: sqlite3.Connection,
    *,
    now_iso: str,
    max_age_cutoff_iso: str,
) -> int:
    """Delete expired or >90-day-old rows from `news_briefs` (caller commits)."""
    cur = conn.execute(
        "DELETE FROM news_briefs WHERE expires_at < ? OR ingested_at < ?",
        (now_iso, max_age_cutoff_iso),
    )
    return int(cur.rowcount or 0)


def list_news_briefs(
    conn: sqlite3.Connection,
    *,
    scope: str | None = None,
    symbol: str | None = None,
    pillar: str | None = None,
    min_importance: int = 1,
    since_iso: str | None = None,
    until_iso: str | None = None,
    limit: int = 50,
) -> list[sqlite3.Row]:
    """Query `news_briefs` ordered newest-first using Migration #27 indexes."""
    clauses: list[str] = ["importance >= ?"]
    params: list[Any] = [int(min_importance)]
    if scope is not None:
        clauses.append("scope = ?")
        params.append(scope)
    else:
        pass
    if symbol is not None and symbol.strip():
        clauses.append("symbol = ?")
        params.append(symbol.strip().upper())
    else:
        pass
    if pillar is not None:
        clauses.append("pillar = ?")
        params.append(pillar)
    else:
        pass
    if since_iso is not None:
        clauses.append("published_at >= ?")
        params.append(since_iso)
    else:
        pass
    if until_iso is not None:
        clauses.append("published_at <= ?")
        params.append(until_iso)
    else:
        pass
    where_sql = " AND ".join(clauses)
    params.append(int(limit))
    return conn.execute(
        "SELECT id, dedup_hash, scope, symbol, pillar, catalyst_type, sentiment, importance, "
        "title, summary, tags_json, source_name, source_url, published_at, ingested_at, "
        "expires_at, title_en, summary_en, lang, translated_at "
        f"FROM news_briefs WHERE {where_sql} "
        "ORDER BY published_at DESC, id DESC LIMIT ?",
        params,
    ).fetchall()


def list_series_by_prefix(
    conn: sqlite3.Connection,
    prefix: str,
) -> dict[str, list[tuple[str, float]]]:
    """Return ascending `(date, value)` series for all keys starting with `prefix`."""
    if not prefix:
        return {}
    else:
        pass
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = conn.execute(
        "SELECT series, date, value FROM series_points "
        r"WHERE series LIKE ? ESCAPE '\' ORDER BY series, date",
        (f"{escaped}%",),
    ).fetchall()
    out: dict[str, list[tuple[str, float]]] = {}
    for row in rows:
        out.setdefault(str(row[0]), []).append((str(row[1]), float(row[2])))
    return out


def upsert_options_chain_snapshot(
    conn: sqlite3.Connection,
    *,
    symbol: str,
    as_of: str,
    snapshot_kind: str,
    source: str,
    spot: float | None,
    expiries_json: str,
    contracts_json: str | None,
    analytics_json: str | None,
    fetched_at: str,
) -> None:
    """Insert or update an `options_chain_snapshots` row (caller commits)."""
    sym = symbol.strip().upper()
    conn.execute(
        "INSERT INTO options_chain_snapshots ("
        "symbol, as_of, snapshot_kind, source, spot, expiries_json, "
        "contracts_json, analytics_json, fetched_at"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (symbol, as_of, snapshot_kind) DO UPDATE SET "
        "source = excluded.source, "
        "spot = excluded.spot, "
        "expiries_json = excluded.expiries_json, "
        "contracts_json = excluded.contracts_json, "
        "analytics_json = excluded.analytics_json, "
        "fetched_at = excluded.fetched_at",
        (
            sym,
            as_of,
            snapshot_kind,
            source,
            spot,
            expiries_json,
            contracts_json,
            analytics_json,
            fetched_at,
        ),
    )


def get_latest_options_chain_snapshot(
    conn: sqlite3.Connection,
    symbol: str,
    snapshot_kind: str,
    *,
    as_of: str | None = None,
) -> dict[str, object] | None:
    """Return the latest stored snapshot for `(symbol, snapshot_kind)` (optionally `<= as_of`)."""
    if as_of is not None:
        row = conn.execute(
            "SELECT symbol, as_of, snapshot_kind, source, spot, expiries_json, "
            "contracts_json, analytics_json, fetched_at "
            "FROM options_chain_snapshots "
            "WHERE symbol = ? AND snapshot_kind = ? AND as_of <= ? "
            "ORDER BY as_of DESC LIMIT 1",
            (symbol.strip().upper(), snapshot_kind, as_of[:10]),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT symbol, as_of, snapshot_kind, source, spot, expiries_json, "
            "contracts_json, analytics_json, fetched_at "
            "FROM options_chain_snapshots "
            "WHERE symbol = ? AND snapshot_kind = ? "
            "ORDER BY as_of DESC LIMIT 1",
            (symbol.strip().upper(), snapshot_kind),
        ).fetchone()
    if row is None:
        return None
    else:
        return {
            "symbol": str(row[0]),
            "as_of": str(row[1]),
            "snapshot_kind": str(row[2]),
            "source": str(row[3]),
            "spot": float(row[4]) if row[4] is not None else None,
            "expiries_json": str(row[5]),
            "contracts_json": str(row[6]) if row[6] is not None else None,
            "analytics_json": str(row[7]) if row[7] is not None else None,
            "fetched_at": str(row[8]),
        }
