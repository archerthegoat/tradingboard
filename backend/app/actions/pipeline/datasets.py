"""Unified auxiliary dataset, dividend, macro series, holdings, EDGAR, and flow hydrators."""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections.abc import Callable
from collections.abc import Set as AbstractSet
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import httpx

from app.actions.pipeline.common import (
    _NON_SPLIT_BAR_SYMBOLS,
    DAILY_FLOW_MAX,
    FLOW_MAX_RETRIES,
    FLOW_RETRY_DELAY,
    FLOW_WORKERS,
    FMP_QUOTA_STATUSES,
    HOLDINGS_MAX_AGE,
    LONGBRIDGE_AUTH_HINT,
    OVERLAP_DAYS,
    SSGA_FLOW_TOP_N,
    WEEKLY_HOLDINGS_MAX_AGE,
    Status,
    SymbolResult,
    _complete,
    _overlap_mismatch,
    _record_freshness_state,
    _safe_error,
    refresh_override,
)
from app.actions.pipeline.seam import _refresh_cnbc_us2y_series
from app.data import (
    cboe,
    cftc,
    cnbc,
    edgar,
    fed_futures,
    fmp,
    fred,
    freshness,
    holdings_free,
    longbridge,
    massive,
    nasdaq,
    news_feeds,
    news_translate,
    shiller,
    squeezemetrics,
    store,
    yahoo,
)
from app.domain import edgar_facts
from app.domain.bars import MARKET_CLOSE, NEW_YORK, Bar, is_session_complete
from app.domain.calendar import expected_obs_date, is_nyse_trading_day, previous_trading_day
from app.universe import (
    BASKET_MEMBERS,
    CORE_INDEX_FLOW_ETFS,
    INDUSTRY_PROXY_MEMBERS,
    RETIRED_HOLDINGS_ETFS,
    SECTOR_ETFS,
    TRACKED,
)

logger = logging.getLogger(__name__)

FUTURES = tuple(cftc.CONTRACTS)
COT_LOOKBACK_DAYS = 365 * 4
COT_OVERLAP_DAYS = 35
WEEKLY_HOLDINGS_ETFS: tuple[str, ...] = tuple(
    dict.fromkeys([*SECTOR_ETFS, *holdings_free.SUPPORTED_ETFS])
)

# Per-connection TEMP-table record of FRED series already pulled from `history_start`
# (prevents redundant full-history re-fetches when upstream starts after `inception_date`
# or in synthetic tests returning recent-only CSVs; scoped strictly to `conn`'s lifetime).
_FRED_HEAD_TEMP_DDL = (
    "CREATE TEMP TABLE IF NOT EXISTS _tb_fred_head_checked "
    "(series_key TEXT PRIMARY KEY, min_date TEXT NOT NULL)"
)


def _mark_fred_head_checked(conn: sqlite3.Connection, key: str, min_date: str) -> None:
    try:
        conn.execute(_FRED_HEAD_TEMP_DDL)
        conn.execute(
            "INSERT OR REPLACE INTO temp._tb_fred_head_checked "
            "(series_key, min_date) VALUES (?, ?)",
            (key, min_date),
        )
    except sqlite3.Error:
        return


def _is_fred_head_checked(conn: sqlite3.Connection, key: str, min_date: str) -> bool:
    try:
        row = conn.execute(
            "SELECT min_date FROM temp._tb_fred_head_checked WHERE series_key = ?", (key,)
        ).fetchone()
    except sqlite3.Error:
        return False
    return row is not None and str(row[0]) == min_date


# ---------------------------------------------------------------------------
# Dividends (Yahoo v8 primary + Massive `/v3/reference/dividends` fallback)
# ---------------------------------------------------------------------------


def dividend_eligible_symbols(conn: sqlite3.Connection | None = None) -> tuple[str, ...]:
    """Return tracked public ETFs unioned with DB `instruments.kind='etf'` (excluding baskets)."""
    syms: list[str] = [
        sym
        for sym, _, kind in TRACKED
        if kind == "etf" and sym not in BASKET_MEMBERS and sym not in _NON_SPLIT_BAR_SYMBOLS
    ]
    if conn is not None:
        try:
            rows = conn.execute(
                "SELECT symbol FROM instruments WHERE kind = 'etf' ORDER BY symbol"
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
        for row in rows:
            sym = str(row[0]).strip().upper()
            if sym and sym not in BASKET_MEMBERS and sym not in _NON_SPLIT_BAR_SYMBOLS:
                syms.append(sym)
            else:
                pass
    else:
        pass
    return tuple(dict.fromkeys(syms))


def pending_dividend_symbols(
    conn: sqlite3.Connection,
    symbols: list[str] | tuple[str, ...] | None = None,
    *,
    force: bool = False,
) -> list[str]:
    """Return dividend-eligible ETFs that have stored bars and missing/lagging coverage."""
    candidates = list(dividend_eligible_symbols(conn)) if symbols is None else list(symbols)
    pending: list[str] = []
    seen: set[str] = set()
    cur = conn.cursor()
    cur.row_factory = None
    try:
        for raw_sym in candidates:
            sym = raw_sym.strip().upper()
            if not sym or sym in seen or sym in _NON_SPLIT_BAR_SYMBOLS:
                continue
            else:
                pass
            seen.add(sym)
            first_row = cur.execute(
                "SELECT date FROM daily_bars WHERE symbol = ? ORDER BY date ASC LIMIT 1", (sym,)
            ).fetchone()
            if first_row is None:
                continue
            else:
                pass
            last_row = cur.execute(
                "SELECT date FROM daily_bars WHERE symbol = ? ORDER BY date DESC LIMIT 1", (sym,)
            ).fetchone()
            bar_min = str(first_row[0])
            bar_max = str(last_row[0]) if last_row is not None else bar_min
            cov = store.get_dividend_coverage(conn, sym)
            if force or cov is None or cov[0] > bar_min or cov[1] < bar_max:
                pending.append(sym)
            else:
                pass
    finally:
        cur.close()
    return pending


def _sync_yahoo_dividends_in_tx(
    conn: sqlite3.Connection,
    symbol: str,
    completed_bars: list[Bar],
    raw_dividends: list[yahoo.DividendEvent],
    valid_result: bool,
    *,
    full_replace: bool,
    fetched_at: str,
    stored_bar_dates: set[str],
) -> bool:
    """Persist Yahoo cash dividends & coverage in the caller's open transaction.

    Returns `True` when `dividend_coverage` is still absent and requires a full-range
    hydration (incremental bar payload did not reach `min(stored_bar_dates)`).
    """
    if symbol in _NON_SPLIT_BAR_SYMBOLS:
        return False
    else:
        pass
    if full_replace:
        store.clear_dividends(conn, symbol)
    else:
        pass
    if not valid_result or not completed_bars:
        return False
    else:
        pass
    synced_from = completed_bars[0].date
    synced_to = completed_bars[-1].date
    valid_dates = stored_bar_dates | {b.date for b in completed_bars}
    in_window = [d for d in raw_dividends if synced_from <= d.ex_date <= synced_to]
    orphan_dates = [d.ex_date for d in in_window if d.ex_date not in valid_dates]
    if orphan_dates:
        logger.warning(
            "Skipping dividend_coverage for %s: orphan ex_date(s) absent from bars: %s",
            symbol,
            ", ".join(orphan_dates[:5]),
        )
        return False
    else:
        pass
    div_rows = [(d.ex_date, d.cash_amount) for d in in_window]
    if full_replace:
        store.replace_dividends(conn, symbol, synced_from, synced_to, div_rows, "yahoo", fetched_at)
        return False
    else:
        existing = store.get_dividend_coverage(conn, symbol)
        if existing is None:
            earliest_bar = min(valid_dates) if valid_dates else synced_from
            if synced_from <= earliest_bar:
                store.replace_dividends(
                    conn, symbol, synced_from, synced_to, div_rows, "yahoo", fetched_at
                )
                return False
            else:
                # Signal caller to run full-range dividend hydration rather than silently dropping.
                return True
        else:
            pass
        prev_from, prev_to, _ = existing
        s_dt = date.fromisoformat(synced_from)
        e_dt = date.fromisoformat(synced_to)
        pf_dt = date.fromisoformat(prev_from)
        pt_dt = date.fromisoformat(prev_to)
        if s_dt <= pt_dt + timedelta(days=1) and e_dt >= pf_dt - timedelta(days=1):
            store.replace_dividends_in_range(
                conn, symbol, synced_from, synced_to, div_rows, "yahoo", fetched_at
            )
        else:
            pass
        return False


def _validate_dividend_sync_payload(
    symbol: str,
    completed: list[Bar],
    raw_divs: list[yahoo.DividendEvent],
    stored_by_date: dict[str, Bar],
    bar_max: str,
) -> tuple[str, str, list[tuple[str, float]]] | str:
    """Validate Yahoo dividend sync payload against stored bars (fail-closed)."""
    if not any(b.date in stored_by_date for b in completed):
        return "Yahoo 返回日线与本地日线无重叠交易日，拒绝混写分红"
    else:
        pass
    if _overlap_mismatch(symbol, stored_by_date, completed) is not None:
        return "Yahoo 复权基准与本地日线不一致，拒绝混写分红"
    else:
        pass
    synced_from = completed[0].date
    synced_to = min(completed[-1].date, bar_max)
    if synced_from > synced_to:
        return "Yahoo 返回窗口晚于本地最新日线，暂不写入分红覆盖"
    else:
        pass
    in_window = [d for d in raw_divs if synced_from <= d.ex_date <= synced_to]
    orphan_dates = [d.ex_date for d in in_window if d.ex_date not in stored_by_date]
    if orphan_dates:
        return f"存在缺少对应日线的除息日（{', '.join(orphan_dates[:3])}），拒绝写入覆盖"
    else:
        return synced_from, synced_to, [(d.ex_date, d.cash_amount) for d in in_window]


def _sync_dividends_from_massive(
    conn: sqlite3.Connection,
    massive_http: httpx.Client,
    symbol: str,
    res_key: str,
    bar_min: str,
    bar_max: str,
    stored_by_date: dict[str, Bar],
    fetched_at: str,
    *,
    need_full: bool,
    fetch_start: str,
    limiter: massive.MassiveRateLimiter | None,
    sleeper: Callable[[float], None],
) -> SymbolResult:
    """Fallback split-adjusted cash dividend sync via Massive `/v3/reference/dividends`."""
    try:
        raw_divs = massive.fetch_dividends(
            massive_http,
            symbol,
            ex_dividend_date_gte=fetch_start,
            ex_dividend_date_lte=bar_max,
            limiter=limiter,
            sleeper=sleeper,
        )
    except (
        massive.MassiveAuthError,
        massive.MassiveNotAuthorizedError,
        massive.MassiveRateLimitError,
        httpx.HTTPError,
        ValueError,
    ) as exc:
        return SymbolResult(
            res_key,
            "failed",
            0,
            f"Massive 分红回退失败：{_safe_error(exc)}",
            non_blocking=True,
        )

    synced_from = bar_min if need_full else max(bar_min, fetch_start)
    synced_to = bar_max
    in_window = [d for d in raw_divs if synced_from <= d.ex_date <= synced_to]
    orphan_dates = [d.ex_date for d in in_window if d.ex_date not in stored_by_date]
    if orphan_dates:
        return SymbolResult(
            res_key,
            "failed",
            0,
            f"Massive 分红存在缺少对应日线的除息日（{', '.join(orphan_dates[:3])}），拒绝写入覆盖",
            non_blocking=True,
        )
    else:
        pass
    div_rows = [(d.ex_date, d.cash_amount) for d in in_window]

    try:
        if need_full:
            n_written = store.replace_dividends(
                conn, symbol, synced_from, synced_to, div_rows, "massive", fetched_at
            )
        else:
            try:
                n_written = store.replace_dividends_in_range(
                    conn, symbol, synced_from, synced_to, div_rows, "massive", fetched_at
                )
            except ValueError:
                full_divs = massive.fetch_dividends(
                    massive_http,
                    symbol,
                    ex_dividend_date_gte=bar_min,
                    ex_dividend_date_lte=bar_max,
                    limiter=limiter,
                    sleeper=sleeper,
                )
                full_in = [d for d in full_divs if bar_min <= d.ex_date <= bar_max]
                full_orphans = [d.ex_date for d in full_in if d.ex_date not in stored_by_date]
                if full_orphans:
                    return SymbolResult(
                        res_key,
                        "failed",
                        0,
                        (
                            "Massive 分红全量存在缺少对应日线的除息日"
                            f"（{', '.join(full_orphans[:3])}）"
                        ),
                        non_blocking=True,
                    )
                else:
                    pass
                n_written = store.replace_dividends(
                    conn,
                    symbol,
                    bar_min,
                    bar_max,
                    [(d.ex_date, d.cash_amount) for d in full_in],
                    "massive",
                    fetched_at,
                )
        store.bump_generation(conn)
        conn.commit()
    except (
        massive.MassiveAuthError,
        massive.MassiveNotAuthorizedError,
        massive.MassiveRateLimitError,
        httpx.HTTPError,
        ValueError,
        sqlite3.Error,
    ) as exc:
        conn.rollback()
        return SymbolResult(
            res_key,
            "failed",
            0,
            f"Massive 分红入库失败：{_safe_error(exc)}",
            non_blocking=True,
        )
    return SymbolResult(res_key, "updated", n_written, "Massive 回退同步")


def refresh_dividends(
    conn: sqlite3.Connection,
    yahoo_http: httpx.Client | None,
    symbols: list[str] | tuple[str, ...] | None,
    now: datetime,
    *,
    force: bool = False,
    limiter: yahoo.YahooRateLimiter | None = None,
    breaker: yahoo.YahooCircuitBreaker | None = None,
    backoff_seconds: tuple[float, ...] | None = None,
    massive_http: httpx.Client | None = None,
    massive_stock_limiter: massive.MassiveRateLimiter | None = None,
    massive_sleeper: Callable[[float], None] = time.sleep,
) -> list[SymbolResult]:
    """Sync split-adjusted cash dividends from Yahoo v8 (with Massive fallback on 429/error)."""
    targets = list(dividend_eligible_symbols(conn)) if symbols is None else list(symbols)
    today = now.astimezone(NEW_YORK).date().isoformat()
    fetched_at = now.isoformat(timespec="seconds")
    active_breaker = yahoo.YahooCircuitBreaker() if breaker is None else breaker
    freshness_map = store.list_freshness(conn)
    results: list[SymbolResult] = []

    def _massive_or_fail(
        symbol: str,
        res_key: str,
        bar_min: str,
        bar_max: str,
        stored_by_date: dict[str, Bar],
        *,
        need_full: bool,
        fetch_start: str,
        fallback_msg: str,
    ) -> SymbolResult:
        if massive_http is not None and massive.is_stock_symbol(symbol):
            return _sync_dividends_from_massive(
                conn,
                massive_http,
                symbol,
                res_key,
                bar_min,
                bar_max,
                stored_by_date,
                fetched_at,
                need_full=need_full,
                fetch_start=fetch_start,
                limiter=massive_stock_limiter,
                sleeper=massive_sleeper,
            )
        else:
            return SymbolResult(res_key, "failed", 0, fallback_msg, non_blocking=True)

    for raw_sym in targets:
        symbol = raw_sym.strip().upper()
        if not symbol or symbol in _NON_SPLIT_BAR_SYMBOLS:
            continue
        else:
            pass
        res_key = f"DIV_{symbol}"
        f_row = freshness_map.get(symbol)
        if f_row is not None and f_row.get("state") == "quarantined":
            results.append(
                SymbolResult(
                    res_key,
                    "failed",
                    0,
                    "标的处于隔离态，跳过分红同步并保留既有覆盖",
                    non_blocking=True,
                )
            )
            continue
        else:
            pass

        stored_bars = store.get_bars(conn, symbol)
        if not stored_bars:
            results.append(SymbolResult(res_key, "unchanged", 0, "无本地日线，跳过分红同步"))
            continue
        else:
            pass

        bar_min = stored_bars[0].date
        bar_max = stored_bars[-1].date
        stored_by_date = {b.date: b for b in stored_bars}
        cov = store.get_dividend_coverage(conn, symbol)
        if not force and cov is not None and cov[0] <= bar_min and cov[1] >= bar_max:
            results.append(SymbolResult(res_key, "unchanged", 0))
            continue
        else:
            pass

        need_full = force or cov is None or cov[0] > bar_min
        if not need_full and cov is not None:
            fetch_start = (date.fromisoformat(cov[1]) - timedelta(days=OVERLAP_DAYS)).isoformat()
        else:
            fetch_start = bar_min

        if yahoo_http is None:
            results.append(
                _massive_or_fail(
                    symbol,
                    res_key,
                    bar_min,
                    bar_max,
                    stored_by_date,
                    need_full=need_full,
                    fetch_start=fetch_start,
                    fallback_msg="未提供 Yahoo/Massive 分红客户端，保留既有覆盖状态",
                )
            )
            continue
        else:
            pass

        try:
            raw_divs, raw_bars, valid_result = yahoo.fetch_dividends(
                yahoo_http,
                symbol,
                fetch_start,
                today,
                limiter=limiter,
                breaker=active_breaker,
                backoff_seconds=backoff_seconds,
            )
        except (yahoo.YahooRateLimitError, httpx.HTTPError, ValueError) as exc:
            results.append(
                _massive_or_fail(
                    symbol,
                    res_key,
                    bar_min,
                    bar_max,
                    stored_by_date,
                    need_full=need_full,
                    fetch_start=fetch_start,
                    fallback_msg=f"Yahoo 分红拉取失败：{_safe_error(exc)}",
                )
            )
            continue

        completed = _complete(raw_bars, now)
        if not valid_result or not completed:
            results.append(
                _massive_or_fail(
                    symbol,
                    res_key,
                    bar_min,
                    bar_max,
                    stored_by_date,
                    need_full=need_full,
                    fetch_start=fetch_start,
                    fallback_msg="Yahoo 分红响应为空或 404，保留既有覆盖状态",
                )
            )
            continue
        else:
            pass

        validated = _validate_dividend_sync_payload(
            symbol, completed, raw_divs, stored_by_date, bar_max
        )
        if isinstance(validated, str):
            results.append(SymbolResult(res_key, "failed", 0, validated, non_blocking=True))
            continue
        else:
            synced_from, synced_to, div_rows = validated

        try:
            if need_full:
                n_written = store.replace_dividends(
                    conn, symbol, synced_from, synced_to, div_rows, "yahoo", fetched_at
                )
            else:
                try:
                    n_written = store.replace_dividends_in_range(
                        conn, symbol, synced_from, synced_to, div_rows, "yahoo", fetched_at
                    )
                except ValueError:
                    full_divs, full_raw_bars, full_ok = yahoo.fetch_dividends(
                        yahoo_http,
                        symbol,
                        bar_min,
                        today,
                        limiter=limiter,
                        breaker=active_breaker,
                        backoff_seconds=backoff_seconds,
                    )
                    full_completed = _complete(full_raw_bars, now)
                    if not full_ok or not full_completed:
                        results.append(
                            SymbolResult(
                                res_key,
                                "failed",
                                0,
                                "Yahoo 分红全量补齐为空，保留既有覆盖状态",
                                non_blocking=True,
                            )
                        )
                        continue
                    else:
                        pass
                    full_val = _validate_dividend_sync_payload(
                        symbol, full_completed, full_divs, stored_by_date, bar_max
                    )
                    if isinstance(full_val, str):
                        results.append(
                            SymbolResult(res_key, "failed", 0, full_val, non_blocking=True)
                        )
                        continue
                    else:
                        f_from, f_to, full_rows = full_val
                    n_written = store.replace_dividends(
                        conn, symbol, f_from, f_to, full_rows, "yahoo", fetched_at
                    )
            store.bump_generation(conn)
            conn.commit()
        except (yahoo.YahooRateLimitError, httpx.HTTPError, ValueError, sqlite3.Error) as exc:
            conn.rollback()
            results.append(
                SymbolResult(
                    res_key,
                    "failed",
                    0,
                    f"Yahoo 分红入库失败：{_safe_error(exc)}",
                    non_blocking=True,
                )
            )
            continue

        results.append(SymbolResult(res_key, "updated", n_written))

    return results


# ---------------------------------------------------------------------------
# Macro series (FRED + CNBC US2Y + Shiller + CBOE IV + CFTC COT)
# ---------------------------------------------------------------------------


def _log_fred_rate_crosscheck(
    conn: sqlite3.Connection,
    fred_http: httpx.Client,
) -> list[dict[str, object]]:
    """Run non-fatal FRED DGS vs stored rate basis cross-check and emit warning logs."""
    try:
        alerts = freshness.cross_check_fred_rates(conn, fred_http)
    except (httpx.HTTPError, ValueError, sqlite3.Error) as exc:
        logger.warning("FRED rate cross-check skipped due to error: %s", _safe_error(exc))
        return []
    for alert in alerts:
        logger.warning(
            "FRED rate basis divergence: %s vs %s on %s (stored=%.4f fred=%.4f diff=%.2fbp)",
            alert.get("symbol"),
            alert.get("fred_series"),
            alert.get("date"),
            float(alert.get("yahoo_yield", 0.0)),
            float(alert.get("fred_yield", 0.0)),
            float(alert.get("divergence_bp", 0.0)),
        )
    return alerts


def refresh_series(
    conn: sqlite3.Connection,
    http: httpx.Client,
    now: datetime,
    *,
    cnbc_http: httpx.Client | None = None,
    force: bool = False,
    keys: list[str] | tuple[str, ...] | None = None,
) -> list[SymbolResult]:
    """FRED series (per-spec inception head auto-heal, overlap, append-only `upsert_series`)
    + optional CNBC T+0 overlay for US2Y. Never deletes existing `series_points` rows."""
    target_keys = list(fred.SPECS) if keys is None else [k for k in keys if k in fred.SPECS]
    results: list[SymbolResult] = []
    fetched_at = now.isoformat(timespec="seconds")

    for key in target_keys:
        spec = fred.SPECS[key]
        if key in cnbc.SERIES_SYMBOLS and cnbc_http is not None:
            cnbc_res = _refresh_cnbc_us2y_series(conn, http, cnbc_http, now, force=force)
            if cnbc_res is not None:
                results.append(cnbc_res)
                continue
            else:
                pass
        else:
            pass

        stored = store.get_series(conn, key)
        if not force and fred.is_discontinued_complete(spec, stored):
            results.append(SymbolResult(key, "unchanged", 0))
            continue
        else:
            pass

        head_truncated = (
            bool(stored)
            and stored[0][0] > spec.effective_inception_date
            and (force or not _is_fred_head_checked(conn, key, stored[0][0]))
        )
        need_full_start = (
            not stored
            or spec.revision_policy == "full_history"
            or head_truncated
            or (
                spec.discontinued_after is not None
                and not fred.is_discontinued_complete(spec, stored)
            )
        )
        if need_full_start:
            start = spec.history_start
        else:
            start = (
                date.fromisoformat(stored[-1][0]) - timedelta(days=spec.overlap_days)
            ).isoformat()

        try:
            points = fred.fetch_series(http, spec.fred_id, start, end=spec.discontinued_after)
        except (httpx.HTTPError, ValueError) as exc:
            results.append(SymbolResult(key, "failed", 0, f"无法从 FRED 取得数据：{exc}"))
            continue

        known = {d for d, _ in stored}
        store.upsert_series(conn, key, points, "fred", fetched_at)
        if need_full_start:
            earliest_dates = [d for d, _ in points]
            if stored:
                earliest_dates.append(stored[0][0])
            else:
                pass
            if earliest_dates:
                _mark_fred_head_checked(conn, key, min(earliest_dates))
            else:
                pass
        else:
            pass
        if force:
            latest_as_of, latest_src = store.series_as_of_map(conn, [key]).get(key, (None, None))
            if latest_as_of is not None:
                _record_freshness_state(
                    conn, key, latest_src or "fred", latest_as_of, "ok", None, now
                )
            else:
                pass
        else:
            pass
        store.bump_generation(conn)
        conn.commit()
        new = sum(1 for d, _ in points if d not in known)
        results.append(SymbolResult(key, "updated" if new else "unchanged", new))
    return results


def refresh_shiller(
    conn: sqlite3.Connection,
    http: httpx.Client,
    now: datetime,
    *,
    force: bool = False,
) -> list[SymbolResult]:
    """Refresh free monthly Shiller `SPX_CAPE` (`PE10`) into `series_points` (append-only)."""
    key = shiller.SERIES_KEY
    stored = store.get_series(conn, key)
    expected_session = freshness.latest_us_session(now)
    expected_month = expected_obs_date(expected_session, shiller.AVAIL_RULE)
    if not force and stored and stored[-1][0] >= expected_month:
        return [SymbolResult(key, "unchanged", 0)]
    else:
        pass
    try:
        points = shiller.fetch_cape(http)
    except (httpx.HTTPError, ValueError) as exc:
        return [
            SymbolResult(
                key,
                "failed",
                0,
                f"无法拉取 Shiller CAPE（已保留旧数据）：{_safe_error(exc)}",
                non_blocking=True,
            )
        ]
    known = {d for d, _ in stored}
    fetched_at = now.isoformat(timespec="seconds")
    store.upsert_series(conn, key, points, shiller.SOURCE, fetched_at)
    if force and points:
        _record_freshness_state(conn, key, shiller.SOURCE, points[-1][0], "ok", None, now)
    else:
        pass
    store.bump_generation(conn)
    conn.commit()
    new_cnt = sum(1 for d, _ in points if d not in known)
    return [SymbolResult(key, "updated" if new_cnt else "unchanged", new_cnt)]


def refresh_cboe(
    conn: sqlite3.Connection,
    http: httpx.Client,
    now: datetime,
    *,
    keys: list[str] | tuple[str, ...] | None = None,
) -> list[SymbolResult]:
    """CBOE official free daily index CSVs (VIX9D/VIX/VIX3M/VIX6M/VXN/SKEW/VIX1D/VVIX)."""
    target_keys = list(cboe.SERIES) if keys is None else [k for k in keys if k in cboe.SERIES]
    results: list[SymbolResult] = []
    fetched_at = now.isoformat(timespec="seconds")
    for key in target_keys:
        stored = store.get_series(conn, key)
        try:
            raw_points = cboe.fetch_series(http, key)
        except (httpx.HTTPError, ValueError) as exc:
            results.append(SymbolResult(key, "failed", 0, f"无法从 CBOE 取得数据：{exc}"))
            continue
        points = [(d, v) for d, v in raw_points if is_session_complete(d, now)]
        if not points:
            results.append(SymbolResult(key, "failed", 0, "CBOE 没有返回有效收盘观测"))
            continue
        else:
            pass
        known = {d for d, _ in stored}
        if stored:
            cutoff = (date.fromisoformat(stored[-1][0]) - timedelta(days=OVERLAP_DAYS)).isoformat()
            to_write = [(d, v) for d, v in points if d >= cutoff]
        else:
            to_write = points
        if to_write:
            store.upsert_series(conn, key, to_write, "cboe", fetched_at)
            store.bump_generation(conn)
            conn.commit()
        else:
            pass
        new = sum(1 for d, _ in to_write if d not in known)
        results.append(SymbolResult(key, "updated" if new else "unchanged", new))
    return results


def refresh_squeezemetrics(
    conn: sqlite3.Connection,
    http: httpx.Client,
    now: datetime,
    *,
    keys: list[str] | tuple[str, ...] | None = None,
    force: bool = False,
) -> list[SymbolResult]:
    """SqueezeMetrics official free daily SPX GEX + DIX CSV (single GET, non-blocking)."""
    target_keys = (
        list(squeezemetrics.SERIES)
        if keys is None
        else [k for k in keys if k in squeezemetrics.SERIES]
    )
    if not target_keys:
        return []
    else:
        pass
    try:
        payload = squeezemetrics.fetch_all(http)
    except (httpx.HTTPError, ValueError) as exc:
        msg = f"无法从 SqueezeMetrics 取得数据：{_safe_error(exc)}"
        return [SymbolResult(key, "failed", 0, msg, non_blocking=True) for key in target_keys]

    results: list[SymbolResult] = []
    fetched_at = now.isoformat(timespec="seconds")
    for key in target_keys:
        stored = store.get_series(conn, key)
        raw_points = payload.get(key, [])
        points = [(d, v) for d, v in raw_points if is_session_complete(d, now)]
        if not points:
            results.append(
                SymbolResult(
                    key,
                    "failed",
                    0,
                    "SqueezeMetrics 没有返回有效收盘观测",
                    non_blocking=True,
                )
            )
            continue
        else:
            pass
        known = {d for d, _ in stored}
        if force or not stored:
            to_write = points
        else:
            cutoff = (date.fromisoformat(stored[-1][0]) - timedelta(days=OVERLAP_DAYS)).isoformat()
            to_write = [(d, v) for d, v in points if d >= cutoff]
        if to_write:
            store.upsert_series(conn, key, to_write, squeezemetrics.SOURCE, fetched_at)
            if force:
                _record_freshness_state(
                    conn, key, squeezemetrics.SOURCE, points[-1][0], "ok", None, now
                )
            else:
                pass
            store.bump_generation(conn)
            conn.commit()
        else:
            pass
        new = sum(1 for d, _ in to_write if d not in known)
        results.append(SymbolResult(key, "updated" if new else "unchanged", new))
    return results


def refresh_cftc(conn: sqlite3.Connection, http: httpx.Client, now: datetime) -> list[SymbolResult]:
    """Official CFTC weekly non-commercial futures COT (ES/NQ/GC/ZN/DX, no API key)."""
    results: list[SymbolResult] = []
    fetched_at = now.isoformat(timespec="seconds")
    today = now.astimezone(NEW_YORK).date()
    end = today.isoformat()
    for symbol in FUTURES:
        stored = store.cot_rows(conn, symbol)
        if stored:
            overlap = date.fromisoformat(stored[-1][0]) - timedelta(days=COT_OVERLAP_DAYS)
            start = min(overlap, today).isoformat()
        else:
            start = (today - timedelta(days=COT_LOOKBACK_DAYS)).isoformat()
        try:
            reports = cftc.fetch_cot(http, symbol, start, end)
        except (httpx.HTTPError, ValueError) as exc:
            results.append(
                SymbolResult(f"COT_{symbol}", "failed", 0, f"无法从 CFTC 取得持仓：{exc}")
            )
            continue
        if not reports:
            if stored:
                results.append(SymbolResult(f"COT_{symbol}", "unchanged", 0))
            else:
                results.append(
                    SymbolResult(f"COT_{symbol}", "failed", 0, "CFTC 没有返回有效持仓观测")
                )
            continue
        else:
            pass
        known = {d for d, _, _ in stored}
        store.upsert_cot(conn, symbol, reports, fetched_at)
        store.bump_generation(conn)
        conn.commit()
        new = sum(1 for r in reports if r.date not in known)
        results.append(SymbolResult(f"COT_{symbol}", "updated" if new else "unchanged", new))
    return results


# ---------------------------------------------------------------------------
# Holdings & Earnings (Free SSGA + Nasdaq, plus legacy FMP compatibility)
# ---------------------------------------------------------------------------


def cleanup_retired_etf_holdings(conn: sqlite3.Connection) -> int:
    """Remove retired ETFs (`CIBR/DTCR/GRID/SKYY/URA`) and baskets from `etf_holdings`."""
    purge_syms = tuple(dict.fromkeys([*RETIRED_HOLDINGS_ETFS, *BASKET_MEMBERS]))
    if not purge_syms:
        return 0
    else:
        pass
    placeholders = ",".join("?" * len(purge_syms))
    cur = conn.execute(
        f"DELETE FROM etf_holdings WHERE etf IN ({placeholders})",
        purge_syms,
    )
    return int(cur.rowcount or 0)


def refresh_holdings_free(
    conn: sqlite3.Connection,
    http: httpx.Client,
    etfs: list[str] | tuple[str, ...],
    now: datetime,
    *,
    force: bool = False,
    edgar_http: httpx.Client | None = None,
    edgar_limiter: edgar.EdgarRateLimiter | None = None,
) -> list[SymbolResult]:
    """Refresh full ETF holdings from free official sources (SSGA `.xlsx` + SEC `N-PORT-P` XML)."""
    purged = cleanup_retired_etf_holdings(conn)
    if purged > 0:
        store.bump_generation(conn)
        conn.commit()
    else:
        pass

    results: list[SymbolResult] = []
    fetched_at = now.isoformat(timespec="seconds")
    today_date = now.astimezone(NEW_YORK).date()
    today_iso = today_date.isoformat()
    max_as_of = (today_date + timedelta(days=7)).isoformat()
    owned_edgar: httpx.Client | None = None
    active_edgar: httpx.Client | None = edgar_http
    nport_lookups_loaded = False
    mf_map: dict[str, tuple[str, str | None]] = {}
    ticker_resolver: holdings_free.NportTickerResolver | None = None
    submissions_cache: dict[str, dict[str, object]] = {}

    try:
        for raw_etf in etfs:
            etf = raw_etf.strip().upper()
            src_kind = holdings_free.issuer_source(etf)
            if src_kind is None:
                note = (
                    holdings_free.unsupported_holdings_note(etf)
                    or holdings_free.UNSUPPORTED_HOLDINGS_LABEL
                )
                results.append(SymbolResult(etf, "unchanged", 0, note))
                continue
            else:
                pass

            last = store.holdings_fetched_at(conn, etf)
            if not force and last and now - datetime.fromisoformat(last) < WEEKLY_HOLDINGS_MAX_AGE:
                results.append(SymbolResult(f"HOLDINGS_{etf}", "unchanged", 0))
                continue
            else:
                pass

            if src_kind == "sec_nport":
                if active_edgar is None:
                    if not edgar.is_configured():
                        results.append(
                            SymbolResult(
                                etf,
                                "unchanged",
                                0,
                                "未配置 SEC_USER_AGENT，跳过 SEC EDGAR N-PORT-P 持仓拉取",
                            )
                        )
                        continue
                    else:
                        owned_edgar = edgar.client()
                        active_edgar = owned_edgar
                else:
                    pass
                if not nport_lookups_loaded:
                    nport_lookups_loaded = True
                    try:
                        mf_map = holdings_free.fetch_company_tickers_mf(
                            active_edgar, limiter=edgar_limiter
                        )
                    except (httpx.HTTPError, ValueError):
                        mf_map = {}
                    try:
                        company_tickers = edgar.fetch_company_tickers(
                            active_edgar, limiter=edgar_limiter
                        )
                    except (httpx.HTTPError, ValueError):
                        company_tickers = {}
                    try:
                        inst_rows = conn.execute(
                            "SELECT symbol, name FROM instruments "
                            "WHERE kind = 'stock' AND name IS NOT NULL AND TRIM(name) != ''"
                        ).fetchall()
                        local_instruments = {str(r[0]): str(r[1]) for r in inst_rows}
                    except sqlite3.OperationalError:
                        local_instruments = {}
                    ticker_resolver = holdings_free.NportTickerResolver.build(
                        company_tickers=company_tickers,
                        local_instruments=local_instruments,
                    )
                else:
                    pass
            else:
                pass

            try:
                src, holdings = holdings_free.fetch_holdings(
                    http,
                    etf,
                    fallback_as_of=today_iso,
                    today=today_date,
                    top_n=None,
                    edgar_http=active_edgar,
                    edgar_limiter=edgar_limiter,
                    mf_map=mf_map if src_kind == "sec_nport" else None,
                    submissions_cache=submissions_cache if src_kind == "sec_nport" else None,
                    ticker_resolver=ticker_resolver if src_kind == "sec_nport" else None,
                )
            except (httpx.HTTPError, ValueError, KeyError, OSError) as exc:
                results.append(
                    SymbolResult(
                        f"HOLDINGS_{etf}",
                        "failed",
                        0,
                        f"无法从发行方取得持仓（保留旧持仓）：{_safe_error(exc)}",
                        non_blocking=(src_kind == "sec_nport"),
                    )
                )
                continue
            if not holdings:
                if src_kind == "sec_nport":
                    results.append(
                        SymbolResult(
                            f"HOLDINGS_{etf}",
                            "unchanged",
                            0,
                            "SEC EDGAR 近期申报未匹配到该 ETF 的 N-PORT-P 持仓（保留旧持仓）",
                        )
                    )
                else:
                    results.append(
                        SymbolResult(
                            f"HOLDINGS_{etf}", "failed", 0, "发行方持仓文件未解析出有效持仓"
                        )
                    )
                continue
            else:
                pass

            new_total_weight = sum(h.weight for h in holdings)
            new_count = len(holdings)
            prev_rows = store.get_holdings(conn, etf)
            prev_count = len(prev_rows)
            prev_weight = sum(float(r["weight"]) for r in prev_rows)
            reject_reason: str | None = None
            if new_total_weight < 50.0:
                reject_reason = (
                    f"持仓总权重仅 {new_total_weight:.2f}% (<50%)，拒绝覆盖旧快照并保留既有持仓"
                )
            elif (
                prev_count >= 10
                and prev_weight >= 50.0
                and new_count < max(5, int(prev_count * 0.5))
            ):
                reject_reason = (
                    f"持仓数量骤降（{prev_count} -> {new_count}），拒绝覆盖旧快照并保留既有持仓"
                )
            elif holdings[0].as_of > max_as_of:
                reject_reason = (
                    f"持仓基准日异常（{holdings[0].as_of} > {max_as_of}），"
                    "拒绝覆盖旧快照并保留既有持仓"
                )
            else:
                pass
            if reject_reason is not None:
                results.append(
                    SymbolResult(
                        f"HOLDINGS_{etf}",
                        "unchanged",
                        0,
                        reject_reason,
                        non_blocking=(src_kind == "sec_nport"),
                    )
                )
                continue
            else:
                pass

            store.replace_holdings(conn, etf, holdings, fetched_at)
            for h in holdings:
                if longbridge.US_SYMBOL.match(h.asset):
                    store.ensure_instrument(conn, h.asset, "stock", h.name)
                else:
                    pass
            store.bump_generation(conn)
            conn.commit()
            results.append(SymbolResult(f"HOLDINGS_{etf}", "updated", len(holdings), src))
    finally:
        if owned_edgar is not None:
            owned_edgar.close()
        else:
            pass

    return results


def refresh_holdings(
    conn: sqlite3.Connection, http: httpx.Client | None, etfs: list[str], now: datetime
) -> list[SymbolResult]:
    """Legacy FMP ETF top-holdings sync (retained for explicit `--source auto/fmp` tests)."""
    if http is None:
        return []
    else:
        pass
    results: list[SymbolResult] = []
    fetched_at = now.isoformat(timespec="seconds")
    quota_blocked = False
    for etf in etfs:
        last = store.holdings_fetched_at(conn, etf)
        if last and now - datetime.fromisoformat(last) < HOLDINGS_MAX_AGE:
            continue
        else:
            pass
        if quota_blocked:
            results.append(
                SymbolResult(
                    etf,
                    "failed",
                    0,
                    "FMP 持仓接口额度/订阅受限（已熔断，保留旧持仓）",
                    fmp_quota_limited=True,
                )
            )
            continue
        else:
            pass
        try:
            holdings = fmp.fetch_holdings(http, etf)
        except httpx.HTTPStatusError as exc:
            quota = exc.response.status_code in FMP_QUOTA_STATUSES
            if quota:
                quota_blocked = True
            else:
                pass
            results.append(
                SymbolResult(
                    etf,
                    "failed",
                    0,
                    f"无法从 FMP 取得持仓：{_safe_error(exc)}",
                    fmp_quota_limited=quota,
                )
            )
            continue
        except (httpx.HTTPError, ValueError) as exc:
            results.append(
                SymbolResult(etf, "failed", 0, f"无法从 FMP 取得持仓：{_safe_error(exc)}")
            )
            continue
        if not holdings:
            results.append(SymbolResult(etf, "failed", 0, "FMP 没有返回持仓"))
            continue
        else:
            pass
        store.replace_holdings(conn, etf, holdings, fetched_at)
        for h in holdings:
            if longbridge.US_SYMBOL.match(h.asset):
                store.ensure_instrument(conn, h.asset, "stock", h.name)
            else:
                pass
        store.bump_generation(conn)
        conn.commit()
        results.append(SymbolResult(etf, "updated", len(holdings)))
    return results


def refresh_earnings(conn: sqlite3.Connection, http: httpx.Client, now: datetime) -> None:
    """Legacy FMP 21-day earnings calendar."""
    today = now.astimezone(NEW_YORK).date()
    try:
        rows = fmp.fetch_earnings(http, today.isoformat(), (today + timedelta(days=21)).isoformat())
    except (httpx.HTTPError, ValueError, KeyError):
        return
    fetched_at = now.isoformat(timespec="seconds")
    store.replace_earnings(
        conn, [(row.symbol, row.date) for row in rows], fetched_at, default_source="fmp"
    )
    store.bump_generation(conn)
    conn.commit()


def refresh_earnings_nasdaq(
    conn: sqlite3.Connection,
    http: httpx.Client,
    now: datetime,
    *,
    days: int = nasdaq.WINDOW_DAYS,
    limiter: nasdaq.NasdaqRateLimiter | None = None,
) -> SymbolResult:
    """Unofficial Nasdaq public earnings calendar (21-day weekday window, zero API key)."""
    today = now.astimezone(NEW_YORK).date()
    try:
        rows = nasdaq.fetch_earnings_window(http, today, days=days, limiter=limiter)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        return SymbolResult(
            "EARNINGS", "failed", 0, f"无法从 Nasdaq 取得财报日历：{_safe_error(exc)}"
        )
    if not rows:
        return SymbolResult("EARNINGS", "unchanged", 0, "Nasdaq 未返回未来财报日历（保留旧记录）")
    else:
        pass
    fetched_at = now.isoformat(timespec="seconds")
    store.replace_earnings(conn, rows, fetched_at, default_source="nasdaq")
    store.bump_generation(conn)
    conn.commit()
    return SymbolResult("EARNINGS", "updated", len(rows), "非官方 · Nasdaq")


# ---------------------------------------------------------------------------
# SEC EDGAR (10-K/10-Q + 20-F/40-F + ifrs-full USD) & Legacy FMP Fundamentals
# ---------------------------------------------------------------------------


def refresh_fundamentals(
    conn: sqlite3.Connection,
    http: httpx.Client | None,
    symbols: list[str],
    now: datetime,
    *,
    force: bool = False,
) -> list[SymbolResult]:
    """Legacy FMP fundamentals & consensus snapshot refresh (explicit `--source fmp`)."""
    if http is None:
        return [
            SymbolResult(
                symbol,
                "failed",
                0,
                "未配置 FMP_API_KEY（已保留库内旧财报快照）",
                fmp_quota_limited=True,
            )
            for symbol in symbols
        ]
    else:
        pass
    results: list[SymbolResult] = []
    fetched_at = now.isoformat(timespec="seconds")
    snapshot_day = now.astimezone(NEW_YORK).date().isoformat()
    quota_blocked = False
    for symbol in symbols:
        last = store.fundamentals_fetched_at(conn, symbol)
        complete = set(store.get_fundamentals(conn, symbol)) == set(fmp.FUNDAMENTALS)
        if (
            not force
            and complete
            and last
            and now - datetime.fromisoformat(last) < HOLDINGS_MAX_AGE
        ):
            results.append(SymbolResult(symbol, "unchanged", 0, "7 日内已更新"))
            continue
        else:
            pass
        if quota_blocked:
            results.append(
                SymbolResult(
                    symbol,
                    "failed",
                    0,
                    "FMP 财报接口额度/订阅受限（已熔断，保留旧财报快照）",
                    fmp_quota_limited=True,
                )
            )
            continue
        else:
            pass
        try:
            fetched = {kind: fmp.fetch_fundamental(http, symbol, kind) for kind in fmp.FUNDAMENTALS}
        except httpx.HTTPStatusError as exc:
            quota = exc.response.status_code in FMP_QUOTA_STATUSES
            if quota:
                quota_blocked = True
            else:
                pass
            results.append(
                SymbolResult(
                    symbol,
                    "failed",
                    0,
                    f"无法从 FMP 取得财报：{_safe_error(exc)}",
                    fmp_quota_limited=quota,
                )
            )
            continue
        except (httpx.HTTPError, ValueError) as exc:
            results.append(
                SymbolResult(symbol, "failed", 0, f"无法从 FMP 取得财报：{_safe_error(exc)}")
            )
            continue
        store.replace_fundamentals(conn, symbol, fetched, fetched_at)
        store.upsert_estimate_snapshots(
            conn, symbol, snapshot_day, fetched.get("estimates") or [], fetched_at
        )
        store.bump_generation(conn)
        conn.commit()
        results.append(SymbolResult(symbol, "updated", len(fetched)))
    return results


def _retag_cached_facts(
    sym: str, cached: list[edgar_facts.FinancialFact]
) -> list[edgar_facts.FinancialFact]:
    return [
        edgar_facts.FinancialFact(
            symbol=sym,
            cik=f.cik,
            taxonomy=f.taxonomy,
            concept=f.concept,
            start_date=f.start_date,
            end_date=f.end_date,
            value=f.value,
            unit=f.unit,
            form=f.form,
            accn=f.accn,
            filed=f.filed,
        )
        for f in cached
    ]


def refresh_fundamentals_edgar(
    conn: sqlite3.Connection,
    edgar_http: httpx.Client,
    symbols: list[str] | tuple[str, ...],
    now: datetime,
    *,
    force: bool = False,
    edgar_limiter: edgar.EdgarRateLimiter | None = None,
    yahoo_http: httpx.Client | None = None,
    yahoo_limiter: yahoo.YahooRateLimiter | None = None,
    yahoo_breaker: yahoo.YahooCircuitBreaker | None = None,
    enable_yahoo_estimates: bool | None = None,
    skip_missing_cik: bool = False,
    strict_cik_symbols: set[str] | None = None,
) -> list[SymbolResult]:
    """Refresh SEC EDGAR facts (10-K/10-Q + 20-F/40-F + ifrs-full USD) and opt-in Yahoo trends."""
    ordered = list(
        dict.fromkeys(
            (
                s.strip().upper()
                if store.instrument_exists(conn, s.strip().upper())
                else massive.canonical_stock_symbol(s)
            )
            for s in symbols
            if s.strip()
        )
    )
    if not ordered:
        return []
    else:
        pass
    try:
        ticker_map = edgar.fetch_company_tickers(edgar_http, limiter=edgar_limiter)
    except (httpx.HTTPError, ValueError) as exc:
        return [
            SymbolResult(f"FUND_{sym}", "failed", 0, f"无法拉取 SEC 代码映射：{_safe_error(exc)}")
            for sym in ordered
        ]

    use_yahoo_est = (
        yahoo.estimates_enabled() if enable_yahoo_estimates is None else enable_yahoo_estimates
    )
    owned_yahoo = yahoo.client() if (use_yahoo_est and yahoo_http is None) else None
    active_y_http = owned_yahoo if owned_yahoo is not None else yahoo_http
    active_y_breaker = yahoo.YahooCircuitBreaker() if yahoo_breaker is None else yahoo_breaker
    yahoo_crumb_cache: dict[str, str | None] = {}
    strict_set = (
        {s.upper() for s in strict_cik_symbols} if strict_cik_symbols is not None else set()
    )

    fetched_at = now.isoformat(timespec="seconds")
    today = now.astimezone(NEW_YORK).date()
    sub_cache: dict[str, edgar.SubmissionSummary] = {}
    facts_payload_cache: dict[str, list[edgar_facts.FinancialFact]] = {}
    results: list[SymbolResult] = []

    try:
        for sym in ordered:
            existing = store.get_edgar_submission(conn, sym)
            mapped = ticker_map.get(sym)
            if mapped is not None:
                cik, _ = mapped
            elif existing is not None and str(existing["cik"]) != edgar.NON_SEC_CIK:
                cik = str(existing["cik"])
            elif skip_missing_cik and sym not in strict_set:
                results.append(
                    SymbolResult(
                        f"FUND_{sym}",
                        "unchanged",
                        0,
                        "非 SEC 申报标的或已更名/退市（未在 company_tickers 中找到 CIK，已跳过）",
                    )
                )
                continue
            else:
                store.upsert_edgar_submission(
                    conn,
                    symbol=sym,
                    cik=edgar.NON_SEC_CIK,
                    entity_name=None,
                    sic=None,
                    sic_description=None,
                    latest_form=edgar.NOT_APPLICABLE_FORM,
                    latest_accn=None,
                    latest_filed=None,
                    is_ifrs_20f=False,
                    checked_at=fetched_at,
                )
                store.bump_generation(conn)
                conn.commit()
                results.append(
                    SymbolResult(
                        f"FUND_{sym}",
                        "unchanged",
                        0,
                        "非 SEC 申报标的（not_applicable，未在 company_tickers 中找到 CIK）",
                    )
                )
                continue

            if cik in sub_cache:
                sub = sub_cache[cik]
            else:
                try:
                    sub = edgar.fetch_submissions(edgar_http, cik, limiter=edgar_limiter)
                except (httpx.HTTPError, ValueError) as exc:
                    results.append(
                        SymbolResult(
                            f"FUND_{sym}",
                            "failed",
                            0,
                            f"无法拉取 SEC submissions：{_safe_error(exc)}",
                        )
                    )
                    continue
                sub_cache[cik] = sub

            n_8k = _upsert_sec_8k_briefs_for_symbol(conn, sym, sub, now=now, today=today)

            already_synced = (
                not force
                and existing is not None
                and sub.latest_accn is not None
                and existing["facts_synced_accn"] == sub.latest_accn
                and bool(store.get_financial_facts(conn, sym))
            )

            facts_written = 0
            facts_status: Status = "unchanged"
            facts_msg = (
                f"已是最新 {sub.latest_form}（{sub.latest_filed}）"
                if sub.latest_form and sub.latest_filed
                else "无可用 10-K/10-Q"
            )
            if already_synced:
                store.upsert_edgar_submission(
                    conn,
                    symbol=sym,
                    cik=cik,
                    entity_name=sub.entity_name,
                    sic=sub.sic,
                    sic_description=sub.sic_description,
                    latest_form=sub.latest_form,
                    latest_accn=sub.latest_accn,
                    latest_filed=sub.latest_filed,
                    is_ifrs_20f=sub.is_ifrs_20f,
                    checked_at=fetched_at,
                )
                conn.commit()
            else:
                if cik in facts_payload_cache:
                    raw_facts = _retag_cached_facts(sym, facts_payload_cache[cik])
                else:
                    try:
                        raw_facts = edgar.fetch_company_facts(
                            edgar_http, sym, cik, limiter=edgar_limiter
                        )
                    except httpx.HTTPStatusError as exc:
                        if sub.is_ifrs_20f and exc.response.status_code == 404:
                            raw_facts = []
                        else:
                            store.upsert_edgar_submission(
                                conn,
                                symbol=sym,
                                cik=cik,
                                entity_name=sub.entity_name,
                                sic=sub.sic,
                                sic_description=sub.sic_description,
                                latest_form=sub.latest_form,
                                latest_accn=sub.latest_accn,
                                latest_filed=sub.latest_filed,
                                is_ifrs_20f=sub.is_ifrs_20f,
                                checked_at=fetched_at,
                            )
                            conn.commit()
                            results.append(
                                SymbolResult(
                                    f"FUND_{sym}",
                                    "failed",
                                    0,
                                    f"无法拉取 SEC companyfacts：{_safe_error(exc)}",
                                )
                            )
                            continue
                    except (httpx.HTTPError, ValueError) as exc:
                        store.upsert_edgar_submission(
                            conn,
                            symbol=sym,
                            cik=cik,
                            entity_name=sub.entity_name,
                            sic=sub.sic,
                            sic_description=sub.sic_description,
                            latest_form=sub.latest_form,
                            latest_accn=sub.latest_accn,
                            latest_filed=sub.latest_filed,
                            is_ifrs_20f=sub.is_ifrs_20f,
                            checked_at=fetched_at,
                        )
                        conn.commit()
                        results.append(
                            SymbolResult(
                                f"FUND_{sym}",
                                "failed",
                                0,
                                f"无法拉取 SEC companyfacts：{_safe_error(exc)}",
                            )
                        )
                        continue
                    facts_payload_cache[cik] = raw_facts

                if sub.is_ifrs_20f and not raw_facts:
                    store.upsert_edgar_submission(
                        conn,
                        symbol=sym,
                        cik=cik,
                        entity_name=sub.entity_name,
                        sic=sub.sic,
                        sic_description=sub.sic_description,
                        latest_form=sub.latest_form,
                        latest_accn=None,
                        latest_filed=sub.latest_filed,
                        is_ifrs_20f=True,
                        checked_at=fetched_at,
                    )
                    store.bump_generation(conn)
                    conn.commit()
                    form_tag = sub.latest_form or "20-F"
                    results.append(
                        SymbolResult(
                            f"FUND_{sym}",
                            "unchanged",
                            0,
                            f"SEC {form_tag}（IFRS/MJDS，无可用 USD XBRL 事实）",
                        )
                    )
                    continue
                else:
                    pass

                facts_written = store.upsert_financial_facts(conn, raw_facts)
                if sub.entity_name:
                    store.ensure_instrument(conn, sym, "stock", sub.entity_name)
                else:
                    pass
                store.upsert_edgar_submission(
                    conn,
                    symbol=sym,
                    cik=cik,
                    entity_name=sub.entity_name,
                    sic=sub.sic,
                    sic_description=sub.sic_description,
                    latest_form=sub.latest_form,
                    latest_accn=sub.latest_accn,
                    latest_filed=sub.latest_filed,
                    is_ifrs_20f=sub.is_ifrs_20f,
                    checked_at=fetched_at,
                    facts_synced_accn=sub.latest_accn,
                    facts_synced_at=fetched_at,
                )
                store.bump_generation(conn)
                conn.commit()
                facts_status = "updated"
                facts_msg = (
                    f"SEC {sub.latest_form}（filed {sub.latest_filed}，{facts_written} 条事实）"
                    if sub.latest_form and sub.latest_filed
                    else f"SEC EDGAR（{facts_written} 条事实）"
                )

            est_note = ""
            if use_yahoo_est and active_y_http is not None:
                try:
                    y_snaps = yahoo.fetch_earnings_trend(
                        active_y_http,
                        sym,
                        today,
                        limiter=yahoo_limiter,
                        breaker=active_y_breaker,
                        crumb_cache=yahoo_crumb_cache,
                    )
                except (httpx.HTTPError, ValueError, yahoo.YahooRateLimitError):
                    est_note = "（Yahoo 非官方预期拉取失败，已降级为纯财报事实）"
                else:
                    if y_snaps:
                        n_est = store.upsert_estimate_snapshot_rows(
                            conn, sym, y_snaps, fetched_at, source="yahoo"
                        )
                        store.bump_generation(conn)
                        conn.commit()
                        est_note = f" + Yahoo 非官方预期 {n_est} 条"
                    else:
                        pass
            else:
                pass

            eight_k_note = f" + 8-K {n_8k} 条" if n_8k > 0 else ""
            results.append(
                SymbolResult(
                    f"FUND_{sym}",
                    facts_status,
                    facts_written,
                    facts_msg + eight_k_note + est_note,
                )
            )
    finally:
        if owned_yahoo is not None:
            owned_yahoo.close()
        else:
            pass

    return results


def _upsert_sec_8k_briefs_for_symbol(
    conn: sqlite3.Connection,
    symbol: str,
    submission: edgar.SubmissionSummary,
    *,
    now: datetime,
    today: date,
) -> int:
    """Validate & upsert last-180d official SEC `8-K` catalysts into `news_briefs` (`fact`)."""
    import json

    from pydantic import ValidationError

    from app.screens import memo
    from app.screens.news import NewsBriefInput

    catalysts = edgar.extract_recent_8k_catalysts(
        symbol, submission, as_of_date=today, window_days=edgar.SEC_8K_WINDOW_DAYS
    )
    if not catalysts:
        return 0
    else:
        pass
    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    ingested_iso = now_utc.isoformat(timespec="seconds").replace("+00:00", "Z")
    expires_iso = (
        (now_utc + timedelta(days=edgar.SEC_8K_WINDOW_DAYS + 5))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    db_rows: list[dict[str, object]] = []
    for cat in catalysts:
        try:
            validated = NewsBriefInput(
                scope="ticker",
                symbol=cat.symbol,
                pillar=None,
                catalyst_type=cat.catalyst_type,  # type: ignore[arg-type]
                sentiment=0,
                importance=cat.importance,
                title=cat.title,
                summary=cat.summary,
                tags=list(cat.tags),
                source_name="SEC 8-K",
                source_url=cat.source_url,
                published_at=cat.published_at,
                dedup_hash=cat.dedup_hash,
                provenance="fact",
            )
        except ValidationError:
            continue
        db_rows.append(
            {
                "dedup_hash": validated.dedup_hash or cat.dedup_hash,
                "scope": "ticker",
                "symbol": validated.symbol,
                "pillar": None,
                "catalyst_type": validated.catalyst_type,
                "sentiment": 0,
                "importance": int(validated.importance),
                "title": validated.title,
                "summary": validated.summary,
                "tags_json": json.dumps(validated.tags, ensure_ascii=False, separators=(",", ":")),
                "source_name": "SEC 8-K",
                "source_url": validated.source_url,
                "published_at": validated.published_at,
                "ingested_at": ingested_iso,
                "expires_at": expires_iso,
                "title_en": None,
                "summary_en": None,
                "lang": "zh",
                "translated_at": ingested_iso,
            }
        )
    if not db_rows:
        return 0
    else:
        inserted, _updated, _ = store.upsert_news_briefs(conn, db_rows)
        if inserted > 0:
            store.bump_generation(conn)
        else:
            pass
        conn.commit()
        memo.invalidate(conn, "news")
        memo.invalidate(conn, "quick-fact")
        memo.invalidate(conn, "valuation")
        return len(db_rows)


def reconcile_edgar_symbols(
    conn: sqlite3.Connection,
    symbols: list[str] | tuple[str, ...],
    *,
    as_of: str | None = None,
    tolerance_pct: float = 1.0,
) -> list[edgar_facts.TtmReconciliationRow]:
    """Shadow-reconcile stored SEC EDGAR facts against legacy FMP fundamentals (±1% TTM)."""
    report_rows: list[edgar_facts.TtmReconciliationRow] = []
    for raw in symbols:
        sym = raw.strip().upper()
        if not sym:
            continue
        else:
            pass
        facts = store.get_financial_facts(conn, sym, as_of=as_of)
        legacy = store.get_fundamentals(conn, sym)
        sub = store.get_edgar_submission(conn, sym)
        bundle = edgar_facts.facts_to_valuation_fundamentals(
            facts,
            as_of=as_of,
            submission=dict(sub) if sub is not None else None,
        )
        report_rows.append(
            edgar_facts.reconcile_ttm_against_legacy(
                sym,
                bundle.fundamentals,
                legacy,
                as_of=as_of,
                tolerance_pct=tolerance_pct,
            )
        )
    return report_rows


# ---------------------------------------------------------------------------
# Capital Distribution Flows (Longbridge)
# ---------------------------------------------------------------------------


def _eligible_flow_symbol(raw: str) -> str | None:
    cleaned = raw.strip().upper()
    if (
        not cleaned
        or cleaned in holdings_free._SKIP_TICKERS
        or cleaned in BASKET_MEMBERS
        or cleaned in longbridge.INDEX_SYMBOL
        or cleaned in longbridge.NO_DAILY
        or cleaned in massive.NON_US_EXPLICIT_SYMBOLS
        or not longbridge.US_SYMBOL.match(cleaned)
    ):
        return None
    else:
        pass
    canon = cleaned.replace(".", "-")
    if (
        canon in holdings_free._SKIP_TICKERS
        or canon in BASKET_MEMBERS
        or canon in longbridge.INDEX_SYMBOL
        or canon in longbridge.NO_DAILY
        or canon in massive.NON_US_EXPLICIT_SYMBOLS
    ):
        return None
    else:
        return canon


def custom_basket_flow_symbols() -> tuple[str, ...]:
    """Return every US-listed eligible flow symbol across all 9 custom theme baskets."""
    ordered: list[str] = []
    seen: set[str] = set()
    for members in BASKET_MEMBERS.values():
        for raw in members:
            canon = _eligible_flow_symbol(raw)
            if canon is not None and canon not in seen:
                seen.add(canon)
                ordered.append(canon)
            else:
                pass
    return tuple(ordered)


def daily_flow_plan(
    conn: sqlite3.Connection,
    *,
    max_symbols: int = DAILY_FLOW_MAX,
    ssga_top_n: int = SSGA_FLOW_TOP_N,
) -> tuple[list[str], frozenset[str]]:
    """Tiered daily Longbridge flow plan returning `(ordered_symbols, non_blocking_tail_set)`.

    Core tier (never truncated by `max_symbols`) includes `CORE_INDEX_FLOW_ETFS`, `SECTOR_ETFS`,
    active watchlist instruments, and all custom sector basket members (`BASKET_MEMBERS`).
    """
    ordered: list[str] = []
    seen: set[str] = set()
    active = [
        row["symbol"] for row in store.watchlist_rows(conn) if row["kind"] in {"stock", "etf"}
    ]
    basket_member_symbols = list(custom_basket_flow_symbols())
    for raw in [*CORE_INDEX_FLOW_ETFS, *SECTOR_ETFS, *active, *basket_member_symbols]:
        canon = _eligible_flow_symbol(raw)
        if canon is not None and canon not in seen:
            seen.add(canon)
            ordered.append(canon)
        else:
            pass

    tail_candidates: list[str] = []
    for members in INDUSTRY_PROXY_MEMBERS.values():
        tail_candidates.extend(members)
    if ssga_top_n > 0:
        for etf in holdings_free.SSGA_ETFS:
            for row in store.get_holdings(conn, etf)[:ssga_top_n]:
                tail_candidates.append(str(row["asset"]))
    else:
        pass

    tail_set: set[str] = set()
    cap = max(len(ordered), max_symbols)
    for raw in tail_candidates:
        if len(ordered) >= cap:
            break
        else:
            pass
        canon = _eligible_flow_symbol(raw)
        if canon is not None and canon not in seen:
            seen.add(canon)
            ordered.append(canon)
            tail_set.add(canon)
        else:
            pass
    return ordered, frozenset(tail_set)


def daily_flow_symbols(
    conn: sqlite3.Connection,
    *,
    max_symbols: int = DAILY_FLOW_MAX,
    ssga_top_n: int = SSGA_FLOW_TOP_N,
) -> list[str]:
    ordered, _ = daily_flow_plan(conn, max_symbols=max_symbols, ssga_top_n=ssga_top_n)
    return ordered


def holding_stocks(conn: sqlite3.Connection, exclude: list[str]) -> list[str]:
    skip = set(exclude)
    return [
        s for s in store.holding_assets(conn) if longbridge.US_SYMBOL.match(s) and s not in skip
    ]


def capture_flows(
    conn: sqlite3.Connection,
    symbols: list[str],
    now: datetime,
    fetch: Callable[[str], longbridge.Flow] = longbridge.fetch_capital,
    *,
    workers: int = FLOW_WORKERS,
    skip_fresh: bool = True,
    non_blocking_symbols: AbstractSet[str] = frozenset(),
) -> list[SymbolResult]:
    """Latest-session capital distribution with retry backoff and non-blocking tail."""
    spy_latest = store.last_closes(conn, "SPY", 1)
    already_have = (
        store.flow_symbols_on_date(conn, spy_latest[0][0]) if skip_fresh and spy_latest else set()
    )
    ordered: list[str] = []
    seen: set[str] = set()
    for sym in symbols:
        canon = _eligible_flow_symbol(sym)
        if canon is not None and canon not in seen:
            seen.add(canon)
            ordered.append(canon)
        else:
            pass
    non_blocking_canon = {
        canon for sym in non_blocking_symbols if (canon := _eligible_flow_symbol(sym)) is not None
    }

    pending = [s for s in ordered if s not in already_have]
    outcomes: dict[str, SymbolResult] = {
        s: SymbolResult(s, "unchanged", 0) for s in ordered if s in already_have
    }
    retry_delay = refresh_override("FLOW_RETRY_DELAY", FLOW_RETRY_DELAY)

    def one(symbol: str) -> tuple[str, longbridge.Flow | Exception]:
        attempt = 0
        while True:
            try:
                return symbol, fetch(symbol)
            except Exception as exc:  # noqa: BLE001 - CLI, JSON and auth failures become a status
                auth_fail = isinstance(exc, longbridge.AuthError) or longbridge.is_auth_error(
                    str(exc)
                )
                if (
                    not auth_fail
                    and longbridge.is_transient_error(str(exc))
                    and attempt < FLOW_MAX_RETRIES
                ):
                    attempt += 1
                    time.sleep(retry_delay * attempt)
                else:
                    return symbol, exc

    fetched_at = now.isoformat(timespec="seconds")
    if pending:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for symbol, outcome in pool.map(one, pending):
                if isinstance(outcome, Exception):
                    auth_fail = isinstance(
                        outcome, longbridge.AuthError
                    ) or longbridge.is_auth_error(str(outcome))
                    if auth_fail:
                        message = f"{LONGBRIDGE_AUTH_HINT}（{outcome}）"
                    else:
                        message = f"无法从长桥取得资金分布：{outcome}"
                    outcomes[symbol] = SymbolResult(
                        symbol,
                        "failed",
                        0,
                        message,
                        non_blocking=(symbol in non_blocking_canon) and not auth_fail,
                    )
                else:
                    store.upsert_flow(conn, symbol, outcome, fetched_at)
                    outcomes[symbol] = SymbolResult(symbol, "updated", 1)
        store.bump_generation(conn)
        conn.commit()
    else:
        pass
    return [outcomes[s] for s in ordered]


# ---------------------------------------------------------------------------
# Wave 3 Supplemental Macro Intelligence (strictly non-blocking)
# ---------------------------------------------------------------------------

FED_POLICY_LOOKBACK_DAYS = 365 * 2
FED_POLICY_OVERLAP_DAYS = 35
WAVE3_OPTIONS_SYMBOLS: tuple[str, ...] = ("SPY", "QQQ", "IWM")


def refresh_fed_rate_path(
    conn: sqlite3.Connection,
    fred_http: httpx.Client | None,
    yahoo_http: httpx.Client | None,
    now: datetime,
    *,
    force: bool = False,
) -> list[SymbolResult]:
    """Fetch Fed policy FRED series + CME ZQ futures implied-rate strip (non-blocking)."""
    results: list[SymbolResult] = []
    today = now.astimezone(NEW_YORK).date()
    fetched_at = now.isoformat(timespec="seconds")
    wrote_any = False

    if fred_http is not None:
        for key, fred_id in fed_futures.FED_POLICY_FRED_SERIES.items():
            stored = store.get_series(conn, key)
            if stored and not force:
                overlap = date.fromisoformat(stored[-1][0]) - timedelta(
                    days=FED_POLICY_OVERLAP_DAYS
                )
                start = min(overlap, today).isoformat()
            else:
                start = (today - timedelta(days=FED_POLICY_LOOKBACK_DAYS)).isoformat()
            try:
                pts = fred.fetch_series(fred_http, fred_id, start)
            except (httpx.HTTPError, ValueError) as exc:
                results.append(
                    SymbolResult(
                        key,
                        "failed",
                        0,
                        f"无法从 FRED 取得 {fred_id}：{_safe_error(exc)}",
                        non_blocking=True,
                    )
                )
                continue
            if not pts:
                results.append(
                    SymbolResult(
                        key,
                        "unchanged" if stored else "failed",
                        0,
                        None if stored else f"FRED {fred_id} 无有效观测",
                        non_blocking=True,
                    )
                )
                continue
            else:
                pass
            known = {d for d, _ in stored}
            store.upsert_series(conn, key, pts, "fred", fetched_at)
            new_n = sum(1 for d, _ in pts if d not in known)
            wrote_any = True
            results.append(
                SymbolResult(key, "updated" if new_n else "unchanged", new_n, non_blocking=True)
            )
    else:
        pass

    if yahoo_http is not None:
        zq_limiter = yahoo.YahooRateLimiter(rate_per_sec=fed_futures.ZQ_RATE_PER_SEC)
        zq_breaker = yahoo.YahooCircuitBreaker(max_consecutive=fed_futures.ZQ_MAX_CONSECUTIVE_429)
        try:
            quotes = fed_futures.fetch_zq_strip(
                yahoo_http,
                today,
                months=13,
                limiter=zq_limiter,
                breaker=zq_breaker,
            )
        except Exception as exc:  # noqa: BLE001 - supplemental feed must never block EOD
            results.append(
                SymbolResult(
                    "FF_FUT_STRIP",
                    "failed",
                    0,
                    f"无法拉取 ZQ 期货曲线：{_safe_error(exc)}",
                    non_blocking=True,
                )
            )
            quotes = []
        if quotes:
            new_zq = 0
            for q in quotes:
                existing = {d for d, _ in store.get_series(conn, q.series_key)}
                store.upsert_series(
                    conn, q.series_key, [(q.obs_date, q.implied_rate)], "yahoo_zq", fetched_at
                )
                if q.obs_date not in existing:
                    new_zq += 1
                else:
                    pass
            wrote_any = True
            results.append(
                SymbolResult(
                    "FF_FUT_STRIP",
                    "updated" if new_zq else "unchanged",
                    new_zq,
                    f"有效合约 {len(quotes)} 个",
                    non_blocking=True,
                )
            )
        elif not any(r.symbol == "FF_FUT_STRIP" for r in results):
            if zq_breaker.is_open:
                zq_msg = "Yahoo ZQ 期货接口限流（HTTP 429），已触发熔断等待下轮重试"
            else:
                zq_msg = "未获取到有效 ZQ 联邦基金期货报价"
            results.append(
                SymbolResult(
                    "FF_FUT_STRIP",
                    "failed",
                    0,
                    zq_msg,
                    non_blocking=True,
                )
            )
        else:
            pass
    else:
        pass

    if wrote_any:
        store.bump_generation(conn)
        conn.commit()
    else:
        pass
    return results


def refresh_cftc_tff(
    conn: sqlite3.Connection,
    http: httpx.Client,
    now: datetime,
) -> list[SymbolResult]:
    """Fetch official CFTC TFF Asset Manager & Leveraged Money positioning (non-blocking)."""
    results: list[SymbolResult] = []
    fetched_at = now.isoformat(timespec="seconds")
    today = now.astimezone(NEW_YORK).date()
    end = today.isoformat()
    for symbol in cftc.TFF_CONTRACTS:
        am_key = cftc.tff_series_key(symbol, "am_long")
        stored = store.get_series(conn, am_key)
        if stored:
            overlap = date.fromisoformat(stored[-1][0]) - timedelta(days=COT_OVERLAP_DAYS)
            start = min(overlap, today).isoformat()
        else:
            start = (today - timedelta(days=COT_LOOKBACK_DAYS)).isoformat()
        try:
            reports = cftc.fetch_tff(http, symbol, start, end)
        except (httpx.HTTPError, ValueError) as exc:
            results.append(
                SymbolResult(
                    f"TFF_{symbol}",
                    "failed",
                    0,
                    f"无法从 CFTC TFF 取得持仓：{_safe_error(exc)}",
                    non_blocking=True,
                )
            )
            continue
        if not reports:
            results.append(
                SymbolResult(
                    f"TFF_{symbol}",
                    "unchanged" if stored else "failed",
                    0,
                    None if stored else "CFTC TFF 没有返回有效持仓观测",
                    non_blocking=True,
                )
            )
            continue
        else:
            pass
        known = {d for d, _ in stored}
        for field in cftc.TFF_SERIES_FIELDS:
            pts: list[tuple[str, float]] = []
            for rep in reports:
                raw_val = getattr(rep, field)
                if raw_val is not None:
                    pts.append((rep.date, float(raw_val)))
                else:
                    pass
            if pts:
                store.upsert_series(
                    conn, cftc.tff_series_key(symbol, field), pts, "cftc_tff", fetched_at
                )
            else:
                pass
        store.bump_generation(conn)
        conn.commit()
        new_n = sum(1 for r in reports if r.date not in known)
        results.append(
            SymbolResult(
                f"TFF_{symbol}", "updated" if new_n else "unchanged", new_n, non_blocking=True
            )
        )
    return results


def refresh_news_feeds(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    rss_http: httpx.Client | None = None,
    run_lb: Callable[[list[str]], str] | None = None,
    translate_http: httpx.Client | None = None,
) -> list[SymbolResult]:
    """Collect Longbridge calendar/news + safe RSS feeds into `news_briefs` (non-blocking)."""
    from app.screens import news as news_screen

    try:
        prepared, errors = news_feeds.collect_live_news_briefs_prepared(
            now, rss_http=rss_http, run_lb=run_lb
        )
    except Exception as exc:  # noqa: BLE001 - supplemental feed must never block EOD
        return [
            SymbolResult(
                "NEWS_FEEDS",
                "failed",
                0,
                f"新闻聚合异常：{_safe_error(exc)}",
                non_blocking=True,
            )
        ]
    err_note = f"部分源跳过({len(errors)}): {'; '.join(errors)[:220]}" if errors else None
    if not prepared:
        return [
            SymbolResult(
                "NEWS_FEEDS",
                "failed" if errors else "unchanged",
                0,
                err_note or "近 72h 无新增合规简讯",
                non_blocking=True,
            )
        ]
    else:
        pass
    cached_hashes = store.existing_translated_hashes(conn, [entry.dedup_hash for entry in prepared])
    localized, trans_warnings = news_translate.translate_prepared_briefs(
        prepared,
        existing_translated_hashes=cached_hashes,
        now=now,
        http_client=translate_http,
    )
    resp = news_screen.ingest_pretranslated_briefs(
        conn, localized, now, freshness_source="wave3_feeds"
    )
    status: Status = "updated" if (resp.inserted > 0 or resp.updated > 0) else "unchanged"
    detail = f"新增 {resp.inserted} / 更新 {resp.updated}"
    if err_note:
        detail = f"{detail} · {err_note}"
    else:
        pass
    if trans_warnings:
        detail = f"{detail} · {'; '.join(trans_warnings)[:220]}"
    else:
        pass
    return [SymbolResult("NEWS_FEEDS", status, resp.inserted, detail, non_blocking=True)]


def _resolve_options_session_date(conn: sqlite3.Connection, now: datetime) -> str:
    """Align options volume/expiries snapshots with the latest completed NYSE trading session."""
    local = now.astimezone(NEW_YORK)
    today_date = local.date()
    if is_nyse_trading_day(today_date) and local.time() >= MARKET_CLOSE:
        return today_date.isoformat()
    else:
        pass
    cutoff_date = previous_trading_day(today_date - timedelta(days=1))
    cutoff_iso = cutoff_date.isoformat()
    spy_bars = store.recent_bars(conn, ["SPY"], limit=1, as_of=cutoff_iso).get("SPY", ())
    if spy_bars:
        raw_date = str(spy_bars[-1].date).strip()[:10]
        try:
            spy_dt: date | None = date.fromisoformat(raw_date)
        except ValueError:
            spy_dt = None
        if (
            spy_dt is not None
            and is_nyse_trading_day(spy_dt)
            and 0 <= (cutoff_date - spy_dt).days <= 4
        ):
            return spy_dt.isoformat()
        else:
            pass
    else:
        pass
    return cutoff_iso


def refresh_options_volume(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    run_lb: Callable[[list[str]], str] | None = None,
) -> list[SymbolResult]:
    """Fetch independent ETF options volume PCR & expiry dates via Longbridge (non-blocking)."""
    runner = longbridge.run_cli if run_lb is None else run_lb
    today_ny = _resolve_options_session_date(conn, now)
    fetched_at = now.isoformat(timespec="seconds")
    results: list[SymbolResult] = []
    wrote_any = False

    for sym in WAVE3_OPTIONS_SYMBOLS:
        notes: list[str] = []
        vol_ok = False
        exp_ok = False
        new_count = 0

        try:
            snap = longbridge.fetch_option_volume(sym, run=runner)
        except Exception as exc:  # noqa: BLE001 - supplemental feed must never block EOD
            notes.append(f"volume: {_safe_error(exc)}")
            snap = None
        if snap is not None:
            call_key = f"OPT_VOL_CALL_{sym}"
            known = {d for d, _ in store.get_series(conn, call_key)}
            store.upsert_series(
                conn, call_key, [(today_ny, float(snap.call_volume))], "longbridge", fetched_at
            )
            store.upsert_series(
                conn,
                f"OPT_VOL_PUT_{sym}",
                [(today_ny, float(snap.put_volume))],
                "longbridge",
                fetched_at,
            )
            if snap.volume_pcr is not None:
                store.upsert_series(
                    conn,
                    f"OPT_VOL_PCR_{sym}",
                    [(today_ny, float(snap.volume_pcr))],
                    "longbridge",
                    fetched_at,
                )
            else:
                pass
            if today_ny not in known:
                new_count += 1
            else:
                pass
            vol_ok = True
            wrote_any = True
        else:
            pass

        try:
            expiries = longbridge.fetch_option_expiries(sym, run=runner)
        except Exception as exc:  # noqa: BLE001 - supplemental feed must never block EOD
            notes.append(f"expiries: {_safe_error(exc)}")
            expiries = []
        if expiries:
            store.upsert_options_chain_snapshot(
                conn,
                symbol=sym,
                as_of=today_ny,
                snapshot_kind="expiries_only",
                source="longbridge",
                spot=None,
                expiries_json=json.dumps(expiries, separators=(",", ":")),
                contracts_json=None,
                analytics_json=None,
                fetched_at=fetched_at,
            )
            exp_ok = True
            wrote_any = True
        else:
            pass

        if vol_ok or exp_ok:
            results.append(
                SymbolResult(
                    f"OPT_{sym}",
                    "updated" if (new_count or exp_ok) else "unchanged",
                    new_count,
                    "; ".join(notes) if notes else None,
                    non_blocking=True,
                )
            )
        else:
            results.append(
                SymbolResult(
                    f"OPT_{sym}",
                    "failed",
                    0,
                    "; ".join(notes) if notes else "未返回期权成交量或到期日",
                    non_blocking=True,
                )
            )

    if wrote_any:
        store.bump_generation(conn)
        conn.commit()
    else:
        pass
    return results
