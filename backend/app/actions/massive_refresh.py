"""Massive (Polygon.io) + Longbridge + FRED + CBOE + CNBC cloud-friendly daily bar orchestrator.

Partitions requested symbols into clean buckets with zero FMP dependency and zero scraping:
1. US stocks & ETFs -> Massive Stocks Basic `grouped/stocks` (1 call/day for all ~12k US listings,
   split-adjusted only, zero dividend drift) + split self-healing preserving pre-2Y history.
2. Core US cash indices (`SPX`, `NDX`, `DJI`, `VIX`) -> Longbridge `--adjust none`.
3. Official CBOE daily index CSVs (`RUT`) -> CBOE CDN with seam overlap validation.
4. CNBC Harmony public daily charts (`MOVE`, `COPPER`, `WTI`, `US3M`, `US10Y`, `US30Y`) ->
   cutover parity & seam overlap validation, with FRED fallback pre-cutover for `WTI/US3M/10Y/30Y`
   and Yahoo fallback for `MOVE/COPPER`.
5. Official FRED daily macro bars (`US3M`, `US10Y`, `US30Y`, `WTI`) -> FRED public CSV when
   `cnbc_http` is not provided or as pre-cutover fallback / pre-2Y history seed.
6. Global FX + synthetic ICE DXY (+ `GOLD`/`SILVER` if returned) -> Massive Currencies Basic
   `grouped/fx` (1 call/day), computing DXY via the deterministic official ICE 6-pair formula.
7. Non-US / fallback tail (`YCA.L`, plus any CBOE/CNBC/FX fallback) -> Yahoo best-effort that
   records honest staleness without blocking cloud SLA.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

import httpx

from app.data import cboe, cnbc, fred, freshness, longbridge, massive, store, yahoo
from app.domain import macro as macro_domain
from app.domain.bars import NEW_YORK, Bar, is_session_complete

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from app.actions.refresh import SymbolResult
else:
    pass

MASSIVE_GROUPED_MAX_DAYS = 7
FX_SPLICE_TOLERANCE = 0.03
CNBC_CUTOVER_WTI_TOLERANCE = 0.10
CNBC_CUTOVER_RECENT_DAYS = 14
FRED_INCREMENTAL_OVERLAP_DAYS = 14
MASSIVE_PENDING_MIDNIGHT_MSG = "等待美东午夜 Massive EOD 释放（将在 13:15 补拉自动更新）"
MASSIVE_NON_BLOCKING_KEYS: frozenset[str] = massive.YAHOO_ONLY_PROPRIETARY_SYMBOLS | frozenset(
    {"GOLD", "SILVER"}
)


def _nyse_sessions_between(start_iso: str, end_iso: str) -> list[str]:
    """Completed NYSE trading sessions in `[start_iso, end_iso]` (inclusive)."""
    if start_iso > end_iso:
        return []
    else:
        pass
    out: list[str] = []
    cur = date.fromisoformat(start_iso)
    end = date.fromisoformat(end_iso)
    while cur <= end:
        if freshness.is_nyse_trading_day(cur):
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _sessions_strictly_after(older_iso: str, newer_iso: str) -> int:
    if older_iso >= newer_iso:
        return 0
    else:
        nxt = (date.fromisoformat(older_iso) + timedelta(days=1)).isoformat()
        return len(_nyse_sessions_between(nxt, newer_iso))


def _fx_overlap_mismatch(
    stored: dict[str, Bar], bars: list[Bar]
) -> tuple[str, float, float, float] | None:
    """Detect FX / precious-metal scale breaks (>3%) while tolerating session-cutoff drift."""
    worst: tuple[str, float, float, float] | None = None
    for bar in bars:
        if bar.date not in stored:
            continue
        else:
            pass
        old = stored[bar.date].close
        if not old:
            continue
        else:
            pass
        diff = abs(old - bar.close) / abs(old)
        if diff > FX_SPLICE_TOLERANCE and (worst is None or diff > worst[3]):
            worst = (bar.date, old, bar.close, diff)
        else:
            pass
    return worst


def _cumulative_split_adjust(
    stored: dict[str, Bar],
    splits: list[yahoo.SplitEvent],
    window_start: str,
) -> list[Bar]:
    """Adjust stored bars older than `window_start` for all splits occurring after each bar."""
    adjusted: list[Bar] = []
    for day in sorted(stored):
        if day >= window_start:
            continue
        else:
            pass
        factor = 1.0
        for ev in splits:
            if ev.date > day:
                factor *= ev.ratio
            else:
                pass
        bar = stored[day]
        if factor == 1.0:
            adjusted.append(bar)
        else:
            adj_vol = round(bar.volume * factor, 6) if bar.volume is not None else None
            adjusted.append(
                Bar(
                    date=bar.date,
                    open=round(bar.open / factor, 6),
                    high=round(bar.high / factor, 6),
                    low=round(bar.low / factor, 6),
                    close=round(bar.close / factor, 6),
                    volume=adj_vol,
                )
            )
    return adjusted


def _resync_dividends_after_clear(
    conn: sqlite3.Connection,
    symbol: str,
    now: datetime,
    *,
    had_div_cov: bool,
    yahoo_http: httpx.Client | None,
    yahoo_limiter: yahoo.YahooRateLimiter | None,
    massive_http: httpx.Client | None,
    stock_limiter: massive.MassiveRateLimiter | None,
    sleeper: Callable[[float], None],
) -> None:
    """Immediately trigger a non-blocking dividend re-sync after clearing stale dividends.

    Never raises or rolls back the committed bar heal; logs a warning on network/parse error so
    `total_return` ETFs recover immediately without waiting for the weekly Saturday timer.
    """
    from app.actions.refresh import _safe_error, dividend_eligible_symbols, refresh_dividends

    eligible = set(dividend_eligible_symbols(conn))
    if not had_div_cov and symbol not in eligible:
        return
    else:
        pass
    if yahoo_http is None and massive_http is None:
        return
    else:
        pass
    try:
        div_res = refresh_dividends(
            conn,
            yahoo_http,
            [symbol],
            now,
            force=True,
            limiter=yahoo_limiter,
            massive_http=massive_http,
            massive_stock_limiter=stock_limiter,
            massive_sleeper=sleeper,
        )
    except (
        massive.MassiveAuthError,
        massive.MassiveNotAuthorizedError,
        massive.MassiveRateLimitError,
        yahoo.YahooRateLimitError,
        httpx.HTTPError,
        ValueError,
        sqlite3.Error,
    ) as exc:
        logger.warning("Post-split dividend re-sync failed for %s: %s", symbol, _safe_error(exc))
        return
    for item in div_res:
        if item.status == "failed":
            logger.warning(
                "Post-split dividend re-sync warning for %s: %s",
                symbol,
                item.message or "unknown error",
            )
        else:
            pass


def _apply_massive_stock_bars(
    conn: sqlite3.Connection,
    massive_http: httpx.Client,
    symbol: str,
    bars: list[Bar],
    stored: dict[str, Bar],
    massive_latest: str,
    now: datetime,
    fetched_at: str,
    *,
    stock_limiter: massive.MassiveRateLimiter | None,
    sleeper: Callable[[float], None],
    yahoo_http: httpx.Client | None = None,
    yahoo_limiter: yahoo.YahooRateLimiter | None = None,
    resync_dividends: bool = True,
) -> SymbolResult:
    from app.actions.refresh import (
        QUARANTINE_MESSAGE,
        SymbolResult,
        _overlap_mismatch,
        _record_freshness_state,
        _safe_error,
        _split_explains_ratio,
    )

    if not stored:
        had_div_cov = store.get_dividend_coverage(conn, symbol) is not None
        store.replace_bars(conn, symbol, bars, "massive", fetched_at)
        store.clear_dividends(conn, symbol)
        _record_freshness_state(conn, symbol, "massive", bars[-1].date, "ok", None, now)
        store.bump_generation(conn)
        conn.commit()
        if resync_dividends:
            _resync_dividends_after_clear(
                conn,
                symbol,
                now,
                had_div_cov=had_div_cov,
                yahoo_http=yahoo_http,
                yahoo_limiter=yahoo_limiter,
                massive_http=massive_http,
                stock_limiter=stock_limiter,
                sleeper=sleeper,
            )
        else:
            pass
        return SymbolResult(symbol, "updated", len(bars))
    else:
        pass

    stored_max = max(stored)
    if stored_max < bars[0].date:
        # Zero overlap between pre-window stored history and Massive's rolling lookback window:
        # explicitly check official splits before mixing scales (fail closed on fetch error).
        try:
            gap_splits = massive.fetch_splits(
                massive_http,
                symbol,
                execution_date_gte=stored_max,
                limiter=stock_limiter,
                sleeper=sleeper,
            )
        except (
            massive.MassiveAuthError,
            massive.MassiveNotAuthorizedError,
            massive.MassiveRateLimitError,
            httpx.HTTPError,
            ValueError,
        ) as exc:
            err_msg = f"Massive 跨窗拆股校验失败，保留旧数据：{_safe_error(exc)}"
            return SymbolResult(symbol, "failed", 0, err_msg)
        pending_splits = [s for s in gap_splits if s.date > stored_max]
        if pending_splits:
            had_div_cov = store.get_dividend_coverage(conn, symbol) is not None
            adjusted_old = _cumulative_split_adjust(stored, pending_splits, bars[0].date)
            merged_gap = [*adjusted_old, *bars]
            store.replace_bars(conn, symbol, merged_gap, "massive", fetched_at)
            store.clear_dividends(conn, symbol)
            _record_freshness_state(conn, symbol, "massive", bars[-1].date, "ok", None, now)
            store.bump_generation(conn)
            conn.commit()
            if resync_dividends:
                _resync_dividends_after_clear(
                    conn,
                    symbol,
                    now,
                    had_div_cov=had_div_cov,
                    yahoo_http=yahoo_http,
                    yahoo_limiter=yahoo_limiter,
                    massive_http=massive_http,
                    stock_limiter=stock_limiter,
                    sleeper=sleeper,
                )
            else:
                pass
            return SymbolResult(symbol, "revised", len(bars), "跨窗拆股校准")
        else:
            store.upsert_bars(conn, symbol, bars, "massive", fetched_at)
            _record_freshness_state(conn, symbol, "massive", bars[-1].date, "ok", None, now)
            store.bump_generation(conn)
            conn.commit()
            return SymbolResult(symbol, "updated", len(bars))
    else:
        pass

    mismatch = _overlap_mismatch(symbol, stored, bars)
    if mismatch is None:
        store.upsert_bars(conn, symbol, bars, "massive", fetched_at)
        latest_day = max(stored_max, bars[-1].date)
        _record_freshness_state(conn, symbol, "massive", latest_day, "ok", None, now)
        store.bump_generation(conn)
        conn.commit()
        new_bars = sum(1 for b in bars if b.date not in stored)
        return SymbolResult(symbol, "updated" if new_bars > 0 else "unchanged", new_bars)
    else:
        pass

    day, old_c, new_c, diff = mismatch
    try:
        splits = massive.fetch_splits(
            massive_http,
            symbol,
            execution_date_gte=day,
            limiter=stock_limiter,
            sleeper=sleeper,
        )
    except (
        massive.MassiveAuthError,
        massive.MassiveNotAuthorizedError,
        massive.MassiveRateLimitError,
        httpx.HTTPError,
        ValueError,
    ) as exc:
        err_msg = f"Massive 拆股校验失败，保留旧数据：{_safe_error(exc)}"
        return SymbolResult(symbol, "failed", 0, err_msg)

    split_ev = _split_explains_ratio(old_c, new_c, splits, day)
    if split_ev is None:
        reason = f"{QUARANTINE_MESSAGE}（{day} 旧={old_c:.4f} 新={new_c:.4f} 差异={diff:.2%}）"
        _record_freshness_state(conn, symbol, "massive", max(stored), "quarantined", reason, now)
        store.bump_generation(conn)
        conn.commit()
        return SymbolResult(symbol, "failed", 0, reason)
    else:
        pass

    window_start = massive.free_window_start(massive_latest)
    try:
        window_raw = massive.fetch_ticker_daily(
            massive_http,
            symbol,
            window_start,
            massive_latest,
            limiter=stock_limiter,
            sleeper=sleeper,
        )
    except (
        massive.MassiveAuthError,
        massive.MassiveNotAuthorizedError,
        massive.MassiveRateLimitError,
        httpx.HTTPError,
        ValueError,
    ) as exc:
        err_msg = f"Massive 拆股自愈重拉失败，保留旧数据：{_safe_error(exc)}"
        return SymbolResult(symbol, "failed", 0, err_msg)

    window_bars = [b for b in window_raw if is_session_complete(b.date, now)]
    if not window_bars:
        reason = f"{QUARANTINE_MESSAGE}（{day} 拆股重拉未返回有效收盘）"
        _record_freshness_state(conn, symbol, "massive", max(stored), "quarantined", reason, now)
        store.bump_generation(conn)
        conn.commit()
        return SymbolResult(symbol, "failed", 0, reason)
    else:
        pass

    # Only apply splits missing from `stored` (avoid double-adjusting an earlier split already
    # baked into `stored` when the mismatch day sits earlier than a previously healed split).
    splits_after_stored = [s for s in splits if s.date > stored_max]
    if splits_after_stored and _split_explains_ratio(old_c, new_c, splits_after_stored, day):
        applicable_splits = splits_after_stored
    else:
        applicable_splits = [split_ev]

    earliest_split_day = min(s.date for s in applicable_splits)
    # Verify adjusted pre-split history reconciles with Massive's window before writing.
    pre_split_stored = {d: b for d, b in stored.items() if d < earliest_split_day}
    calibrated_pre_split = {
        b.date: b
        for b in _cumulative_split_adjust(pre_split_stored, applicable_splits, earliest_split_day)
    }
    pre_split_window = [b for b in window_bars if b.date in calibrated_pre_split]
    if pre_split_window and _overlap_mismatch(symbol, calibrated_pre_split, pre_split_window):
        reason = f"{QUARANTINE_MESSAGE}（{day} 拆股自愈校准仍超出容差）"
        _record_freshness_state(conn, symbol, "massive", stored_max, "quarantined", reason, now)
        store.bump_generation(conn)
        conn.commit()
        return SymbolResult(symbol, "failed", 0, reason)
    else:
        pass

    older_adjusted = _cumulative_split_adjust(stored, applicable_splits, window_bars[0].date)
    merged = [*older_adjusted, *window_bars]
    had_div_cov = store.get_dividend_coverage(conn, symbol) is not None
    store.replace_bars(conn, symbol, merged, "massive", fetched_at)
    # Invalidate any pre-split cached dividends/coverage atomically so stale pre-split
    # dividend amounts can never be mixed with newly split-adjusted Massive bars.
    store.clear_dividends(conn, symbol)
    _record_freshness_state(conn, symbol, "massive", window_bars[-1].date, "ok", None, now)
    store.bump_generation(conn)
    conn.commit()
    if resync_dividends:
        _resync_dividends_after_clear(
            conn,
            symbol,
            now,
            had_div_cov=had_div_cov,
            yahoo_http=yahoo_http,
            yahoo_limiter=yahoo_limiter,
            massive_http=massive_http,
            stock_limiter=stock_limiter,
            sleeper=sleeper,
        )
    else:
        pass
    new_bars = sum(1 for b in window_bars if b.date not in stored)
    return SymbolResult(symbol, "revised", new_bars, f"拆股自愈（ratio={split_ev.ratio:g}）")


def _refresh_seam_daily_bars(
    conn: sqlite3.Connection,
    symbol: str,
    source_name: str,
    fetch_fn: Callable[[], list[Bar]],
    now: datetime,
    expected_session: str,
    fetched_at: str,
    *,
    force: bool,
) -> SymbolResult | None:
    """Refresh one index/macro symbol from CBOE or CNBC with seam overlap validation.

    Returns `None` on network/parse/empty errors so the caller can hand off to Yahoo fallback.
    On an unexplained seam scale break (>0.3%), quarantines fail-closed and preserves stored bars.
    """
    from app.actions.refresh import (
        OVERLAP_DAYS,
        QUARANTINE_MESSAGE,
        SymbolResult,
        _overlap_mismatch,
        _record_freshness_state,
    )

    stored = {b.date: b for b in store.get_bars(conn, symbol)}
    if not force and stored and max(stored) >= expected_session:
        return SymbolResult(symbol, "unchanged", 0)
    else:
        pass

    try:
        raw_bars = fetch_fn()
    except (httpx.HTTPError, ValueError, KeyError):
        return None

    bars = [b for b in raw_bars if is_session_complete(b.date, now)]
    if not bars:
        return None
    else:
        pass

    if stored:
        stored_max = max(stored)
        seam_start = (date.fromisoformat(stored_max) - timedelta(days=OVERLAP_DAYS)).isoformat()
        candidate = [b for b in bars if b.date >= seam_start]
        if not candidate:
            return None
        else:
            pass
        if not any(b.date in stored for b in candidate):
            return None
        else:
            pass
        mismatch = _overlap_mismatch(symbol, stored, candidate)
        if mismatch is not None:
            day, old_c, new_c, diff = mismatch
            reason = f"{QUARANTINE_MESSAGE}（{day} 旧={old_c:.4f} 新={new_c:.4f} 差异={diff:.2%}）"
            _record_freshness_state(
                conn, symbol, source_name, stored_max, "quarantined", reason, now
            )
            store.bump_generation(conn)
            conn.commit()
            return SymbolResult(symbol, "failed", 0, reason)
        else:
            pass
        new_only = [b for b in candidate if b.date not in stored]
        if not new_only:
            if stored_max < expected_session:
                return None
            else:
                if force:
                    _record_freshness_state(conn, symbol, source_name, stored_max, "ok", None, now)
                    store.bump_generation(conn)
                    conn.commit()
                else:
                    pass
                return SymbolResult(symbol, "unchanged", 0)
        else:
            pass
        store.upsert_bars(conn, symbol, new_only, source_name, fetched_at)
        latest_day = max(stored_max, new_only[-1].date)
        new_bars = len(new_only)
    else:
        store.upsert_bars(conn, symbol, bars, source_name, fetched_at)
        store.mark_full_history(conn, symbol, fetched_at)
        latest_day = bars[-1].date
        new_bars = len(bars)

    _record_freshness_state(conn, symbol, source_name, latest_day, "ok", None, now)
    store.bump_generation(conn)
    conn.commit()
    return SymbolResult(symbol, "updated" if new_bars > 0 else "unchanged", new_bars)


def _cnbc_cutover_mismatch(
    symbol: str, stored: dict[str, Bar], bars: list[Bar]
) -> tuple[str, float, float, float, bool] | None:
    """Validate recent overlap before cutting over FRED/legacy yields or WTI onto CNBC.

    Returns `(day, old_close, new_close, diff, is_rate)` when the sanity bound is exceeded.
    """
    from app.actions.refresh import RATE_SCALE_BREAK_THRESHOLD

    is_rate = symbol in cnbc.YIELD_SYMBOLS
    tol = RATE_SCALE_BREAK_THRESHOLD if is_rate else CNBC_CUTOVER_WTI_TOLERANCE
    stored_max = max(stored)
    recent_floor = (
        date.fromisoformat(stored_max) - timedelta(days=CNBC_CUTOVER_RECENT_DAYS)
    ).isoformat()
    shared = [b for b in bars if b.date in stored]
    recent = [b for b in shared if b.date >= recent_floor]
    sample = recent if recent else shared[-5:]
    worst: tuple[str, float, float, float, bool] | None = None
    for bar in sample:
        old = stored[bar.date].close
        if not is_rate and not old:
            continue
        else:
            pass
        diff = abs(old - bar.close) if is_rate else abs(old - bar.close) / abs(old)
        if diff > tol and (worst is None or diff > worst[3]):
            worst = (bar.date, old, bar.close, diff, is_rate)
        else:
            pass
    return worst


def _refresh_cnbc_macro_bar(
    conn: sqlite3.Connection,
    cnbc_http: httpx.Client,
    fred_http: httpx.Client | None,
    symbol: str,
    now: datetime,
    expected_session: str,
    fetched_at: str,
    *,
    force: bool,
) -> SymbolResult | None:
    """Refresh CNBC T+0 yields (`US3M`/`US10Y`/`US30Y`) or futures (`WTI`).

    - When already on `source='cnbc'`: enforces strict 7-day seam checks (`2bp` yields / `0.3%`
      WTI), preserves stored bars on transient CNBC outages (never flipping back to FRED), and
      quarantines fail-closed on unexplained scale breaks.
    - When migrating off FRED/legacy (or seeding an empty symbol): optionally seeds pre-2Y history
      via FRED first, verifies recent overlap parity (`<=15bp` yields / `<=10%` WTI spot-vs-fut),
      and atomically replaces only the CNBC 2-year window (`replace_bars_from`).
    Returns `None` only when pre-cutover CNBC is unreachable/empty/zero-overlap/stale so the caller
    can fall back cleanly to FRED.
    """
    from app.actions.refresh import (
        OVERLAP_DAYS,
        QUARANTINE_MESSAGE,
        SHORT_HISTORY_AFTER,
        SymbolResult,
        _overlap_mismatch,
        _record_freshness_state,
        _safe_error,
    )

    stored = {b.date: b for b in store.get_bars(conn, symbol)}
    stored_source = store.last_source(conn, symbol)
    if not force and stored and stored_source == "cnbc" and max(stored) >= expected_session:
        return SymbolResult(symbol, "unchanged", 0)
    else:
        pass

    try:
        raw_bars = cnbc.fetch_daily_bars(cnbc_http, symbol)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        if stored_source == "cnbc":
            return SymbolResult(
                symbol, "failed", 0, f"CNBC 拉取失败，保留旧数据：{_safe_error(exc)}"
            )
        else:
            return None

    bars = [b for b in raw_bars if is_session_complete(b.date, now)]
    if not bars:
        if stored_source == "cnbc":
            return SymbolResult(symbol, "failed", 0, "CNBC 未返回有效收盘数据，保留旧数据")
        else:
            return None
    else:
        pass

    if stored and stored_source == "cnbc":
        stored_max = max(stored)
        seam_start = (date.fromisoformat(stored_max) - timedelta(days=OVERLAP_DAYS)).isoformat()
        candidate = [b for b in bars if b.date >= seam_start]
        if not candidate or not any(b.date in stored for b in candidate):
            return SymbolResult(symbol, "failed", 0, "CNBC 日线与本地无重叠或滞后，保留旧数据")
        else:
            pass
        mismatch = _overlap_mismatch(symbol, stored, candidate)
        if mismatch is not None:
            day, old_c, new_c, diff = mismatch
            diff_txt = f"{diff * 100:.1f}bp" if symbol in cnbc.YIELD_SYMBOLS else f"{diff:.2%}"
            reason = f"{QUARANTINE_MESSAGE}（{day} 旧={old_c:.4f} 新={new_c:.4f} 差异={diff_txt}）"
            _record_freshness_state(conn, symbol, "cnbc", stored_max, "quarantined", reason, now)
            store.bump_generation(conn)
            conn.commit()
            return SymbolResult(symbol, "failed", 0, reason)
        else:
            pass
        new_only = [b for b in candidate if b.date not in stored]
        if not new_only:
            if force:
                _record_freshness_state(conn, symbol, "cnbc", stored_max, "ok", None, now)
                store.bump_generation(conn)
                conn.commit()
            else:
                pass
            return SymbolResult(symbol, "unchanged", 0)
        else:
            pass
        store.upsert_bars(conn, symbol, new_only, "cnbc", fetched_at)
        latest_day = max(stored_max, new_only[-1].date)
        _record_freshness_state(conn, symbol, "cnbc", latest_day, "ok", None, now)
        store.bump_generation(conn)
        conn.commit()
        return SymbolResult(symbol, "updated", len(new_only))
    else:
        pass

    # Cutover or initial seed: backfill pre-2Y history via FRED first when DB has no bars yet.
    preseeded_fred_res: SymbolResult | None = None
    if not stored and fred_http is not None:
        preseeded_fred_res = _refresh_fred_macro_bar(
            conn, fred_http, symbol, now, fetched_at, force=False
        )
        stored = {b.date: b for b in store.get_bars(conn, symbol)}
    else:
        pass

    if stored:
        stored_max = max(stored)
        if not any(b.date in stored for b in bars) or bars[-1].date < stored_max:
            if preseeded_fred_res is not None and preseeded_fred_res.status != "failed":
                return preseeded_fred_res
            else:
                return None
        else:
            pass
        cut_err = _cnbc_cutover_mismatch(symbol, stored, bars)
        if cut_err is not None:
            day, old_c, new_c, diff, is_rate = cut_err
            diff_txt = f"{diff * 100:.1f}bp" if is_rate else f"{diff:.2%}"
            reason = f"{QUARANTINE_MESSAGE}（{day} 旧={old_c:.4f} 新={new_c:.4f} 差异={diff_txt}）"
            _record_freshness_state(conn, symbol, "cnbc", stored_max, "quarantined", reason, now)
            store.bump_generation(conn)
            conn.commit()
            return SymbolResult(symbol, "failed", 0, reason)
        else:
            pass
        store.replace_bars_from(conn, symbol, bars[0].date, bars, "cnbc", fetched_at)
        new_bars = sum(1 for b in bars if b.date not in stored)
        _record_freshness_state(conn, symbol, "cnbc", bars[-1].date, "ok", None, now)
        store.bump_generation(conn)
        conn.commit()
        return SymbolResult(symbol, "revised", new_bars, "CNBC 日线口径切换")
    else:
        store.upsert_bars(conn, symbol, bars, "cnbc", fetched_at)
        if bars[0].date <= SHORT_HISTORY_AFTER:
            store.mark_full_history(conn, symbol, fetched_at)
        else:
            pass
        _record_freshness_state(conn, symbol, "cnbc", bars[-1].date, "ok", None, now)
        store.bump_generation(conn)
        conn.commit()
        return SymbolResult(symbol, "updated", len(bars))


def _refresh_fred_macro_bar(
    conn: sqlite3.Connection,
    fred_http: httpx.Client,
    symbol: str,
    now: datetime,
    fetched_at: str,
    *,
    force: bool,
) -> SymbolResult:
    from app.actions.refresh import (
        HISTORY_START,
        SymbolResult,
        _record_freshness_state,
        _safe_error,
    )

    stored = {b.date: b for b in store.get_bars(conn, symbol)}
    stored_source = store.last_source(conn, symbol)
    full_cutover = force or not stored or stored_source != "fred"
    start = (
        HISTORY_START
        if full_cutover
        else (
            date.fromisoformat(max(stored)) - timedelta(days=FRED_INCREMENTAL_OVERLAP_DAYS)
        ).isoformat()
    )
    try:
        raw_bars = fred.fetch_daily_bars(fred_http, symbol, start)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        return SymbolResult(symbol, "failed", 0, f"无法从 FRED 取得宏观日线：{_safe_error(exc)}")

    bars = [b for b in raw_bars if is_session_complete(b.date, now)]
    if not bars:
        return SymbolResult(symbol, "failed", 0, "FRED 未返回有效宏观日线观测")
    else:
        pass

    if full_cutover:
        store.replace_bars_from(conn, symbol, bars[0].date, bars, "fred", fetched_at)
        store.mark_full_history(conn, symbol, fetched_at)
        latest_day = bars[-1].date
    else:
        store.upsert_bars(conn, symbol, bars, "fred", fetched_at)
        latest_day = max(max(stored), bars[-1].date)

    _record_freshness_state(conn, symbol, "fred", latest_day, "ok", None, now)
    store.bump_generation(conn)
    conn.commit()
    new_bars = sum(1 for b in bars if b.date not in stored)
    if full_cutover and stored:
        return SymbolResult(symbol, "revised", new_bars, "FRED 官方口径整段切换")
    else:
        return SymbolResult(symbol, "updated" if new_bars > 0 else "unchanged", new_bars)


def _refresh_longbridge_index(
    conn: sqlite3.Connection,
    symbol: str,
    now: datetime,
    expected_session: str,
    today_iso: str,
    fetched_at: str,
    *,
    force: bool,
    lb_budget_cap: int,
) -> SymbolResult:
    from app.actions.refresh import (
        HISTORY_START,
        OVERLAP_DAYS,
        SymbolResult,
        _try_budgeted_longbridge,
    )

    stored = {b.date: b for b in store.get_bars(conn, symbol)}
    if not force and stored and max(stored) >= expected_session:
        return SymbolResult(symbol, "unchanged", 0)
    else:
        pass
    start = (
        (date.fromisoformat(max(stored)) - timedelta(days=OVERLAP_DAYS)).isoformat()
        if stored
        else HISTORY_START
    )
    res = _try_budgeted_longbridge(
        conn,
        symbol,
        start,
        today_iso,
        now,
        stored,
        fetched_at,
        lb_budget_cap=lb_budget_cap,
    )
    if res is not None:
        return res
    else:
        return SymbolResult(symbol, "failed", 0, "长桥未返回指数日线数据（保留旧数据）")


def _refresh_massive_fx_group(
    conn: sqlite3.Connection,
    massive_http: httpx.Client,
    symbols: list[str],
    massive_latest: str,
    now: datetime,
    fetched_at: str,
    *,
    force: bool,
    fx_limiter: massive.MassiveRateLimiter | None,
    sleeper: Callable[[float], None],
) -> tuple[dict[str, SymbolResult], list[str]]:
    """Refresh Massive FX pairs + synthetic ICE DXY; return `(outcomes, fallback_to_yahoo)`."""
    from app.actions.refresh import (
        QUARANTINE_MESSAGE,
        SymbolResult,
        _record_freshness_state,
        _safe_error,
    )

    outcomes: dict[str, SymbolResult] = {}
    fallback_yahoo: list[str] = []
    stored_map: dict[str, dict[str, Bar]] = {}
    pending: list[str] = []

    for sym in symbols:
        stored = {b.date: b for b in store.get_bars(conn, sym)}
        stored_map[sym] = stored
        if not force and stored and max(stored) >= massive_latest:
            outcomes[sym] = SymbolResult(sym, "unchanged", 0)
        else:
            pending.append(sym)

    if not pending:
        return outcomes, fallback_yahoo
    else:
        pass

    # Avoid burning up to 8 FX calls (~98s) per run when ONLY optional metals (GOLD/SILVER) lag:
    # probe `massive_latest` first and hand off immediately if XAUUSD/XAGUSD are absent.
    only_optional_metals = set(pending) <= {"GOLD", "SILVER"}
    if only_optional_metals:
        try:
            probe_map = massive.fetch_grouped_fx(
                massive_http, massive_latest, limiter=fx_limiter, sleeper=sleeper
            )
        except massive.MassiveNotAuthorizedError:
            return outcomes, pending
        except (
            massive.MassiveAuthError,
            massive.MassiveRateLimitError,
            httpx.HTTPError,
            ValueError,
        ) as exc:
            err = _safe_error(exc)
            for sym in pending:
                outcomes[sym] = SymbolResult(sym, "failed", 0, f"Massive 外汇拉取失败：{err}")
            return outcomes, fallback_yahoo
        has_any_metal = any(massive.FX_PAIR_MAP.get(s, s) in probe_map for s in pending)
        if not has_any_metal:
            return outcomes, pending
        else:
            pass
    else:
        probe_map = None

    lag_starts: list[str] = []
    for sym in pending:
        stored = stored_map[sym]
        if stored:
            lag_starts.append(max(stored))
        else:
            pass
    if lag_starts:
        earliest = min(lag_starts)
        all_days = _nyse_sessions_between(earliest, massive_latest)
        days_to_fetch = all_days[-(MASSIVE_GROUPED_MAX_DAYS + 1) :]
    else:
        days_to_fetch = [massive_latest]

    if not days_to_fetch:
        days_to_fetch = [massive_latest]
    else:
        pass

    fx_by_day: dict[str, dict[str, Bar]] = {}
    fetch_error: str | None = None
    not_authorized = False
    for day in days_to_fetch:
        if probe_map is not None and day == massive_latest:
            fx_by_day[day] = probe_map
            continue
        else:
            pass
        try:
            fx_by_day[day] = massive.fetch_grouped_fx(
                massive_http, day, limiter=fx_limiter, sleeper=sleeper
            )
        except massive.MassiveNotAuthorizedError:
            not_authorized = True
            break
        except (
            massive.MassiveAuthError,
            massive.MassiveRateLimitError,
            httpx.HTTPError,
            ValueError,
        ) as exc:
            fetch_error = _safe_error(exc)
            break

    if not_authorized:
        return outcomes, pending
    else:
        pass

    if fetch_error is not None and not fx_by_day:
        for sym in pending:
            outcomes[sym] = SymbolResult(sym, "failed", 0, f"Massive 外汇拉取失败：{fetch_error}")
        return outcomes, fallback_yahoo
    else:
        pass

    for sym in pending:
        stored = stored_map[sym]
        bars: list[Bar] = []
        for day in sorted(fx_by_day):
            day_map = fx_by_day[day]
            if sym == "DXY":
                bar = macro_domain.compute_dxy_bar(day, day_map)
            else:
                pair = massive.FX_PAIR_MAP.get(sym, sym)
                bar = day_map.get(pair)
            if bar is not None and is_session_complete(bar.date, now):
                bars.append(bar)
            else:
                pass

        if not bars:
            # Precious metals (GOLD/SILVER) may be absent on some FX feeds -> hand off cleanly.
            if sym in {"GOLD", "SILVER"}:
                fallback_yahoo.append(sym)
            else:
                outcomes[sym] = SymbolResult(sym, "failed", 0, "Massive 外汇未返回有效收盘数据")
            continue
        else:
            pass

        mismatch = _fx_overlap_mismatch(stored, bars)
        if mismatch is not None:
            day, old_c, new_c, diff = mismatch
            reason = f"{QUARANTINE_MESSAGE}（{day} 旧={old_c:.4f} 新={new_c:.4f} 差异={diff:.2%}）"
            _record_freshness_state(conn, sym, "massive", max(stored), "quarantined", reason, now)
            store.bump_generation(conn)
            conn.commit()
            outcomes[sym] = SymbolResult(sym, "failed", 0, reason)
            continue
        else:
            pass

        store.upsert_bars(conn, sym, bars, "massive", fetched_at)
        latest_day = max(max(stored) if stored else "", bars[-1].date)
        _record_freshness_state(conn, sym, "massive", latest_day, "ok", None, now)
        store.bump_generation(conn)
        conn.commit()
        new_bars = sum(1 for b in bars if b.date not in stored)
        if fetch_error is not None and days_to_fetch[-1] not in fx_by_day:
            outcomes[sym] = SymbolResult(
                sym, "failed", new_bars, f"Massive 外汇增量拉取中断：{fetch_error}"
            )
        else:
            outcomes[sym] = SymbolResult(sym, "updated" if new_bars > 0 else "unchanged", new_bars)

    return outcomes, fallback_yahoo


def refresh_symbols_massive(
    conn: sqlite3.Connection,
    massive_http: httpx.Client,
    symbols: list[str],
    now: datetime,
    *,
    fred_http: httpx.Client | None = None,
    cboe_http: httpx.Client | None = None,
    cnbc_http: httpx.Client | None = None,
    yahoo_http: httpx.Client | None = None,
    stock_limiter: massive.MassiveRateLimiter | None = None,
    fx_limiter: massive.MassiveRateLimiter | None = None,
    yahoo_limiter: yahoo.YahooRateLimiter | None = None,
    yahoo_breaker: yahoo.YahooCircuitBreaker | None = None,
    lb_budget_cap: int = store.LB_BUDGET_CAP,
    lb_allowed_symbols: set[str] | None = None,
    force: bool = False,
    min_stored_bars: int = 1,
    backfill_limit: int | None = None,
    max_symbols: int | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> list[SymbolResult]:
    """Refresh arbitrary symbol batches via Massive + Longbridge + CBOE + FRED + CNBC + Yahoo."""
    from app.actions.refresh import (
        OVERLAP_DAYS,
        SPX_DEFERRED_MESSAGE,
        YAHOO_BREAKER_MESSAGE,
        SymbolResult,
        _safe_error,
        _try_budgeted_longbridge,
        _yahoo_refresh_one,
    )

    ordered = list(dict.fromkeys(symbols))
    outcomes: dict[str, SymbolResult] = {}
    expected_session = freshness.latest_us_session(now)
    massive_latest = massive.latest_available_session(now)
    today_iso = now.astimezone(NEW_YORK).date().isoformat()
    fetched_at = now.isoformat(timespec="seconds")

    stock_syms: list[str] = []
    lb_index_syms: list[str] = []
    cboe_bar_syms: list[str] = []
    fred_bar_syms: list[str] = []
    cnbc_bar_syms: list[str] = []
    fx_syms: list[str] = []
    yahoo_tail_syms: list[str] = []

    for sym in ordered:
        if not store.instrument_exists(conn, sym):
            outcomes[sym] = SymbolResult(sym, "failed", 0, "未登记的标的，请先加入名单")
        elif massive.is_stock_symbol(sym):
            stock_syms.append(sym)
        elif sym in longbridge.INDEX_SYMBOL:
            lb_index_syms.append(sym)
        elif sym in cboe.BAR_SERIES and cboe_http is not None:
            cboe_bar_syms.append(sym)
        elif sym in cnbc.DAILY_BAR_SYMBOLS and cnbc_http is not None:
            cnbc_bar_syms.append(sym)
        elif sym in fred.MACRO_BAR_SERIES and fred_http is not None:
            fred_bar_syms.append(sym)
        elif sym in massive.FX_ALL_SYMBOLS:
            fx_syms.append(sym)
        else:
            yahoo_tail_syms.append(sym)

    # 1. US Stocks & ETFs via Massive grouped daily + per-symbol backfill + optional same-day LB.
    stored_stocks: dict[str, dict[str, Bar]] = {}
    inc_queue: list[str] = []
    bf_queue: list[str] = []
    same_day_lb_queue: list[str] = []

    for sym in stock_syms:
        stored = {b.date: b for b in store.get_bars(conn, sym)}
        stored_stocks[sym] = stored
        stored_max = max(stored) if stored else None
        is_allowed_lb = lb_allowed_symbols is None or sym in lb_allowed_symbols
        if (
            not force
            and len(stored) >= min_stored_bars
            and stored_max is not None
            and stored_max >= expected_session
        ):
            outcomes[sym] = SymbolResult(sym, "unchanged", 0)
        elif (
            not stored
            or len(stored) < min_stored_bars
            or (
                stored_max is not None
                and _sessions_strictly_after(stored_max, massive_latest) > MASSIVE_GROUPED_MAX_DAYS
            )
        ):
            bf_queue.append(sym)
        elif stored_max is not None and (stored_max < massive_latest or force):
            inc_queue.append(sym)
        elif stored_max is not None and stored_max < expected_session:
            if is_allowed_lb:
                same_day_lb_queue.append(sym)
            else:
                outcomes[sym] = SymbolResult(sym, "unchanged", 0, MASSIVE_PENDING_MIDNIGHT_MSG)
        else:
            outcomes[sym] = SymbolResult(sym, "unchanged", 0)

    if backfill_limit is not None:
        for sym in bf_queue[backfill_limit:]:
            outcomes[sym] = SymbolResult(sym, "unchanged", 0, SPX_DEFERRED_MESSAGE)
        active_bf = bf_queue[:backfill_limit]
    else:
        active_bf = bf_queue

    combined_work = [*inc_queue, *active_bf]
    if max_symbols is not None:
        for sym in combined_work[max_symbols:]:
            outcomes[sym] = SymbolResult(sym, "unchanged", 0, SPX_DEFERRED_MESSAGE)
        allowed_work = set(combined_work[:max_symbols])
        inc_queue = [s for s in inc_queue if s in allowed_work]
        active_bf = [s for s in active_bf if s in allowed_work]
    else:
        pass

    # 1a. Incremental stocks: per-symbol when <= 2 symbols, grouped daily when >= 3 symbols.
    if len(inc_queue) in {1, 2}:
        for sym in inc_queue:
            stored = stored_stocks[sym]
            start = (date.fromisoformat(max(stored)) - timedelta(days=OVERLAP_DAYS)).isoformat()
            try:
                raw = massive.fetch_ticker_daily(
                    massive_http,
                    sym,
                    start,
                    massive_latest,
                    limiter=stock_limiter,
                    sleeper=sleeper,
                )
            except (
                massive.MassiveAuthError,
                massive.MassiveNotAuthorizedError,
                massive.MassiveRateLimitError,
                httpx.HTTPError,
                ValueError,
            ) as exc:
                outcomes[sym] = SymbolResult(
                    sym, "failed", 0, f"Massive 拉取失败：{_safe_error(exc)}"
                )
                continue
            bars = [b for b in raw if is_session_complete(b.date, now)]
            if not bars:
                outcomes[sym] = SymbolResult(sym, "failed", 0, "Massive 未返回有效收盘数据")
                continue
            else:
                pass
            outcomes[sym] = _apply_massive_stock_bars(
                conn,
                massive_http,
                sym,
                bars,
                stored,
                massive_latest,
                now,
                fetched_at,
                stock_limiter=stock_limiter,
                sleeper=sleeper,
                yahoo_http=yahoo_http,
                yahoo_limiter=yahoo_limiter,
            )
            is_allowed_lb = lb_allowed_symbols is None or sym in lb_allowed_symbols
            if (
                is_allowed_lb
                and massive_latest < expected_session
                and outcomes[sym].status != "failed"
            ):
                same_day_lb_queue.append(sym)
            else:
                pass
    elif len(inc_queue) >= 3:
        lag_starts = [max(stored_stocks[s]) for s in inc_queue if stored_stocks[s]]
        earliest = min(lag_starts) if lag_starts else massive_latest
        sessions = _nyse_sessions_between(earliest, massive_latest)
        days_to_fetch = (
            sessions[-(MASSIVE_GROUPED_MAX_DAYS + 1) :] if sessions else [massive_latest]
        )

        grouped_by_day: dict[str, dict[str, Bar]] = {}
        grouped_err: str | None = None
        for day in days_to_fetch:
            try:
                grouped_by_day[day] = massive.fetch_grouped_stocks(
                    massive_http, day, limiter=stock_limiter, sleeper=sleeper
                )
            except (
                massive.MassiveAuthError,
                massive.MassiveNotAuthorizedError,
                massive.MassiveRateLimitError,
                httpx.HTTPError,
                ValueError,
            ) as exc:
                grouped_err = _safe_error(exc)
                break

        if grouped_err is not None and not grouped_by_day:
            for sym in inc_queue:
                outcomes[sym] = SymbolResult(
                    sym, "failed", 0, f"Massive 全市场拉取失败：{grouped_err}"
                )
        else:
            for sym in inc_queue:
                stored = stored_stocks[sym]
                stored_max = max(stored) if stored else None
                # Clamp slice floor to `min(stored_max, massive_latest)` so:
                # 1. A lagging peer never drags earlier historical bars across up-to-date peers;
                # 2. Pre-midnight `force=True` when `stored_max > massive_latest` (e.g. LB same-day
                #    top-up) still retains `massive_latest` for overlap parity instead of failing.
                slice_floor = min(stored_max, massive_latest) if stored_max is not None else None
                m_ticker = massive.to_stock_ticker(sym)
                bars = [
                    grouped_by_day[d][m_ticker]
                    for d in sorted(grouped_by_day)
                    if (slice_floor is None or d >= slice_floor)
                    and m_ticker in grouped_by_day[d]
                    and is_session_complete(grouped_by_day[d][m_ticker].date, now)
                ]
                if not bars:
                    if grouped_err is not None and days_to_fetch[-1] not in grouped_by_day:
                        outcomes[sym] = SymbolResult(
                            sym, "failed", 0, f"Massive 全市场增量拉取中断：{grouped_err}"
                        )
                        continue
                    else:
                        pass
                    is_allowed_lb = lb_allowed_symbols is None or sym in lb_allowed_symbols
                    if is_allowed_lb:
                        start = (
                            date.fromisoformat(max(stored)) - timedelta(days=OVERLAP_DAYS)
                        ).isoformat()
                        fb = _try_budgeted_longbridge(
                            conn,
                            sym,
                            start,
                            today_iso,
                            now,
                            stored,
                            fetched_at,
                            lb_budget_cap=lb_budget_cap,
                        )
                        if fb is not None:
                            outcomes[sym] = fb
                            continue
                        else:
                            pass
                    else:
                        pass
                    outcomes[sym] = SymbolResult(sym, "failed", 0, "Massive 全市场响应中未含该标的")
                    continue
                else:
                    pass

                applied = _apply_massive_stock_bars(
                    conn,
                    massive_http,
                    sym,
                    bars,
                    stored,
                    massive_latest,
                    now,
                    fetched_at,
                    stock_limiter=stock_limiter,
                    sleeper=sleeper,
                    yahoo_http=yahoo_http,
                    yahoo_limiter=yahoo_limiter,
                )
                if (
                    grouped_err is not None
                    and days_to_fetch[-1] not in grouped_by_day
                    and applied.status != "failed"
                ):
                    outcomes[sym] = SymbolResult(
                        sym,
                        "failed",
                        applied.new_bars,
                        f"Massive 全市场增量拉取中断：{grouped_err}",
                    )
                else:
                    outcomes[sym] = applied
                is_allowed_lb = lb_allowed_symbols is None or sym in lb_allowed_symbols
                if (
                    is_allowed_lb
                    and massive_latest < expected_session
                    and outcomes[sym].status != "failed"
                ):
                    same_day_lb_queue.append(sym)
                else:
                    pass
    else:
        pass

    # 1b. Per-symbol backfill queue (bounded inside Massive free lookback window).
    bf_start = massive.free_window_start(massive_latest)
    for sym in active_bf:
        stored = stored_stocks[sym]
        try:
            raw = massive.fetch_ticker_daily(
                massive_http,
                sym,
                bf_start,
                massive_latest,
                limiter=stock_limiter,
                sleeper=sleeper,
            )
        except (
            massive.MassiveAuthError,
            massive.MassiveNotAuthorizedError,
            massive.MassiveRateLimitError,
            httpx.HTTPError,
            ValueError,
        ) as exc:
            outcomes[sym] = SymbolResult(sym, "failed", 0, f"Massive 回补失败：{_safe_error(exc)}")
            continue
        bars = [b for b in raw if is_session_complete(b.date, now)]
        if not bars:
            outcomes[sym] = SymbolResult(sym, "failed", 0, "Massive 回补未返回有效收盘数据")
            continue
        else:
            pass
        outcomes[sym] = _apply_massive_stock_bars(
            conn,
            massive_http,
            sym,
            bars,
            stored,
            massive_latest,
            now,
            fetched_at,
            stock_limiter=stock_limiter,
            sleeper=sleeper,
            yahoo_http=yahoo_http,
            yahoo_limiter=yahoo_limiter,
        )

    # 2. Core US Cash Indices via Longbridge `--adjust none` (prioritized ahead of equity top-ups
    #    so SPX/NDX/DJI/VIX always claim the 120-symbol 30-day rolling Longbridge budget first).
    for sym in lb_index_syms:
        outcomes[sym] = _refresh_longbridge_index(
            conn,
            sym,
            now,
            expected_session,
            today_iso,
            fetched_at,
            force=force,
            lb_budget_cap=lb_budget_cap,
        )

    # 1c. Same-day Longbridge top-up for core ETFs/watchlist before midnight ET Massive unlock.
    for sym in dict.fromkeys(same_day_lb_queue):
        stored = {b.date: b for b in store.get_bars(conn, sym)}
        if not stored or max(stored) >= expected_session:
            continue
        else:
            pass
        start = (date.fromisoformat(max(stored)) - timedelta(days=OVERLAP_DAYS)).isoformat()
        fb = _try_budgeted_longbridge(
            conn,
            sym,
            start,
            today_iso,
            now,
            stored,
            fetched_at,
            lb_budget_cap=lb_budget_cap,
        )
        if fb is not None and fb.status != "failed":
            outcomes[sym] = fb
        elif sym not in outcomes:
            outcomes[sym] = SymbolResult(sym, "unchanged", 0, MASSIVE_PENDING_MIDNIGHT_MSG)
        else:
            pass

    # 3. Official CBOE daily index CSVs (`RUT`) with clean Yahoo fallback.
    if cboe_http is not None:
        for sym in cboe_bar_syms:
            cboe_res = _refresh_seam_daily_bars(
                conn,
                sym,
                "cboe",
                lambda s=sym, h=cboe_http: cboe.fetch_daily_bars(h, s),
                now,
                expected_session,
                fetched_at,
                force=force,
            )
            if cboe_res is not None:
                outcomes[sym] = cboe_res
            else:
                yahoo_tail_syms.append(sym)
    else:
        pass

    # 4. Official FRED daily macro bars (`US3M`, `US10Y`, `US30Y`, `WTI`).
    if fred_http is not None:
        for sym in fred_bar_syms:
            outcomes[sym] = _refresh_fred_macro_bar(
                conn, fred_http, sym, now, fetched_at, force=force
            )
    else:
        pass

    # 5. CNBC Harmony public daily charts (`MOVE`, `COPPER`, `WTI`, `US3M`, `US10Y`, `US30Y`).
    if cnbc_http is not None:
        for sym in cnbc_bar_syms:
            if sym in fred.MACRO_BAR_SERIES:
                cnbc_res = _refresh_cnbc_macro_bar(
                    conn,
                    cnbc_http,
                    fred_http,
                    sym,
                    now,
                    expected_session,
                    fetched_at,
                    force=force,
                )
                if cnbc_res is not None:
                    outcomes[sym] = cnbc_res
                elif fred_http is not None:
                    outcomes[sym] = _refresh_fred_macro_bar(
                        conn, fred_http, sym, now, fetched_at, force=force
                    )
                else:
                    yahoo_tail_syms.append(sym)
            else:
                cnbc_res = _refresh_seam_daily_bars(
                    conn,
                    sym,
                    "cnbc",
                    lambda s=sym, h=cnbc_http: cnbc.fetch_daily_bars(h, s),
                    now,
                    expected_session,
                    fetched_at,
                    force=force,
                )
                if cnbc_res is not None:
                    outcomes[sym] = cnbc_res
                else:
                    yahoo_tail_syms.append(sym)
    else:
        pass

    # 4. Massive FX + synthetic ICE DXY (+ GOLD/SILVER when included in Massive FX).
    if fx_syms:
        fx_outcomes, fx_fallback = _refresh_massive_fx_group(
            conn,
            massive_http,
            fx_syms,
            massive_latest,
            now,
            fetched_at,
            force=force,
            fx_limiter=fx_limiter,
            sleeper=sleeper,
        )
        outcomes.update(fx_outcomes)
        yahoo_tail_syms.extend(fx_fallback)
    else:
        pass

    # 5. Proprietary / non-US Yahoo-only tail (honest staleness, fast-fail 429 on cloud hosts).
    if yahoo_tail_syms:
        active_breaker = (
            yahoo.YahooCircuitBreaker(max_consecutive=2) if yahoo_breaker is None else yahoo_breaker
        )
        owned_y = yahoo.client() if yahoo_http is None else None
        active_y = owned_y if owned_y is not None else yahoo_http
        assert active_y is not None
        tail_budget = (
            max(0, max_symbols - len(inc_queue) - len(active_bf))
            if max_symbols is not None
            else None
        )
        tail_processed = 0
        try:
            for sym in yahoo_tail_syms:
                is_prop = sym in MASSIVE_NON_BLOCKING_KEYS
                stored_tail = {b.date: b for b in store.get_bars(conn, sym)}
                if not force and stored_tail and max(stored_tail) >= expected_session:
                    outcomes[sym] = SymbolResult(sym, "unchanged", 0)
                    continue
                else:
                    pass
                if tail_budget is not None and tail_processed >= tail_budget:
                    outcomes[sym] = SymbolResult(sym, "unchanged", 0, SPX_DEFERRED_MESSAGE)
                    continue
                else:
                    pass
                tail_processed += 1
                if active_breaker.is_open:
                    outcomes[sym] = SymbolResult(
                        sym, "failed", 0, YAHOO_BREAKER_MESSAGE, non_blocking=is_prop
                    )
                    continue
                else:
                    pass
                item, _ = _yahoo_refresh_one(
                    conn,
                    active_y,
                    sym,
                    now,
                    limiter=yahoo_limiter,
                    breaker=active_breaker,
                    force_rebackfill=False,
                    lb_budget_cap=lb_budget_cap,
                    allow_longbridge_fallback=False,
                    backoff_seconds=(1.0,),
                )
                if item.status == "failed" and is_prop:
                    outcomes[sym] = SymbolResult(
                        item.symbol,
                        item.status,
                        item.new_bars,
                        item.message,
                        fmp_quota_limited=item.fmp_quota_limited,
                        non_blocking=True,
                    )
                else:
                    outcomes[sym] = item
        finally:
            if owned_y is not None:
                owned_y.close()
            else:
                pass
    else:
        pass

    return [outcomes[sym] for sym in ordered]
