"""Unified daily bar ingestion, routing, Massive grouped/bootstrap, Yahoo, SPX, and gap healing."""

from __future__ import annotations

import logging
import sqlite3
import time
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from datetime import date, datetime, timedelta

import httpx

from app.actions.pipeline.common import (
    _NON_SPLIT_BAR_SYMBOLS,
    CROSS_ASSET_36_SYMBOLS,
    DAILY_WORKERS,
    EQUITY_RESTATEMENT_MAX_DIFF,
    FMP_BULK_UNAVAILABLE_STATUSES,
    FMP_QUOTA_STATUSES,
    HISTORY_START,
    LB_BUDGET_EXHAUSTED_MESSAGE,
    LONGBRIDGE_AUTH_HINT,
    LONGBRIDGE_FALLBACK_STATUSES,
    MASSIVE_GROUPED_MAX_DAYS,
    MASSIVE_NON_BLOCKING_KEYS,
    MASSIVE_PENDING_MIDNIGHT_MSG,
    OVERLAP_DAYS,
    PRICE_SPLICE_TOLERANCE,
    QUARANTINE_MESSAGE,
    RATE_SCALE_BREAK_THRESHOLD,
    RETRY_DELAY,
    REVISION_TOLERANCE,
    SCALE_BREAK_THRESHOLD,
    SHORT_HISTORY_AFTER,
    SPX_BACKFILL_CALENDAR_DAYS,
    SPX_BULK_MAX_DAYS,
    SPX_BULK_SPLIT_JUMP,
    SPX_COMMIT_EVERY,
    SPX_DEFAULT_BACKFILL_LIMIT,
    SPX_DEFERRED_MESSAGE,
    SPX_LB_BREAKER_MESSAGE,
    SPX_LB_MAX_CONSECUTIVE_FAILURES,
    SPX_LB_REQUEST_DELAY,
    SPX_MIN_STORED_BARS,
    YAHOO_BREAKER_MESSAGE,
    DailySource,
    Status,
    SymbolResult,
    _complete,
    _fx_overlap_mismatch,
    _lb_fallback_allowed,
    _nyse_sessions_between,
    _overlap_mismatch,
    _revised,
    _safe_error,
    _scale_break,
    _sessions_strictly_after,
    _split_explains_ratio,
    is_auto_reconcilable_equity,
    is_full_history_eligible,
    refresh_override,
    spx_universe_symbols,
    unlock_false_capped_history,
)
from app.actions.pipeline.datasets import (
    _sync_yahoo_dividends_in_tx,
    dividend_eligible_symbols,
    refresh_dividends,
)
from app.actions.pipeline.seam import (
    _refresh_cnbc_macro_bar,
    _refresh_fred_macro_bar,
    _refresh_seam_daily_bars,
    commit_ok_state,
    format_quarantine_reason,
    quarantine_and_fail,
)
from app.data import cboe, cnbc, fmp, fred, freshness, longbridge, massive, store, yahoo
from app.domain import macro as macro_domain
from app.domain.bars import NEW_YORK, Bar, is_session_complete

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Split-adjustment & post-split dividend re-sync helpers
# ---------------------------------------------------------------------------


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
    """Non-blocking dividend re-sync right after clearing stale pre-split dividends."""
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


# ---------------------------------------------------------------------------
# Budgeted Longbridge fallback + Yahoo v8 per-symbol refresh
# ---------------------------------------------------------------------------


def _fallback_daily(symbol: str, start: str, today: str, now: datetime) -> list[Bar]:
    if longbridge.daily_symbol(symbol) is None:
        return []
    else:
        try:
            fetched = longbridge.fetch_daily(symbol, start, today)
        except longbridge.AuthError:
            raise
        except RuntimeError as exc:
            if longbridge.is_auth_error(str(exc)):
                raise longbridge.AuthError(str(exc)) from exc
            else:
                return []
        else:
            return _complete(fetched, now)


def _try_budgeted_longbridge(
    conn: sqlite3.Connection,
    symbol: str,
    start: str,
    today: str,
    now: datetime,
    stored: dict[str, Bar],
    fetched_at: str,
    *,
    lb_budget_cap: int,
) -> SymbolResult | None:
    """Attempt Longbridge unadjusted fallback only when within the rolling 120-symbol budget."""
    if longbridge.daily_symbol(symbol) is None:
        return None
    else:
        pass
    if not store.can_use_longbridge_budget(conn, symbol, today, cap=lb_budget_cap):
        return SymbolResult(symbol, "failed", 0, LB_BUDGET_EXHAUSTED_MESSAGE)
    else:
        pass
    try:
        lb_bars = _fallback_daily(symbol, start, today, now)
    except longbridge.AuthError:
        return SymbolResult(symbol, "failed", 0, LONGBRIDGE_AUTH_HINT)
    if not lb_bars:
        return None
    else:
        pass
    store.record_longbridge_budget_use(conn, symbol, today)
    if stored and (_scale_break(stored, lb_bars) or _overlap_mismatch(symbol, stored, lb_bars)):
        conn.commit()
        return SymbolResult(symbol, "failed", 0, "长桥和已存收盘超出拼接容差或不是同一尺度")
    else:
        pass
    store.upsert_bars(conn, symbol, lb_bars, "longbridge", fetched_at)
    latest_day = max(max(stored) if stored else "", lb_bars[-1].date)
    commit_ok_state(conn, symbol, "longbridge", latest_day, now)
    new_bars = sum(1 for b in lb_bars if b.date not in stored)
    return SymbolResult(symbol, "updated" if new_bars > 0 else "unchanged", new_bars)


def _yahoo_refresh_one(
    conn: sqlite3.Connection,
    yahoo_http: httpx.Client,
    symbol: str,
    now: datetime,
    *,
    limiter: yahoo.YahooRateLimiter | None = None,
    breaker: yahoo.YahooCircuitBreaker | None = None,
    force_rebackfill: bool = False,
    force_full_replace: bool = False,
    force: bool = False,
    lb_budget_cap: int = store.LB_BUDGET_CAP,
    allow_longbridge_fallback: bool = True,
    backoff_seconds: tuple[float, ...] | None = None,
) -> tuple[SymbolResult, dict[str, object] | None]:
    """Refresh one symbol via Yahoo v8 (split self-heal, commodity cutover, quarantine, divs)."""
    stored = {b.date: b for b in store.get_bars(conn, symbol)}
    stored_source = store.last_source(conn, symbol)
    today = now.astimezone(NEW_YORK).date().isoformat()
    fetched_at = now.isoformat(timespec="seconds")

    stored_min = min(stored) if stored else None
    if stored_min is not None:
        unlock_false_capped_history(conn, symbol, stored_min)
    else:
        pass

    is_commodity_cutover = (
        symbol in yahoo.COMMODITY_FUTURES and bool(stored) and stored_source != "yahoo"
    )
    is_explicit_cutover = (
        force_rebackfill and bool(stored) and store.has_non_yahoo_bars(conn, symbol)
    )
    full = (
        not stored
        or is_commodity_cutover
        or is_explicit_cutover
        or force_full_replace
        or (
            stored_min is not None
            and stored_min > SHORT_HISTORY_AFTER
            and store.full_history_at(conn, symbol) is None
        )
    )
    full_start = (
        min(stored_min, HISTORY_START)
        if stored_min is not None and symbol not in _NON_SPLIT_BAR_SYMBOLS
        else HISTORY_START
    )
    start = (
        full_start
        if full
        else (date.fromisoformat(max(stored)) - timedelta(days=OVERLAP_DAYS)).isoformat()
    )

    def _lb_or_fail(err_msg: str) -> tuple[SymbolResult, dict[str, object] | None]:
        if allow_longbridge_fallback:
            fb = _try_budgeted_longbridge(
                conn, symbol, start, today, now, stored, fetched_at, lb_budget_cap=lb_budget_cap
            )
            if fb is not None:
                return fb, None
            else:
                pass
        else:
            pass
        return SymbolResult(symbol, "failed", 0, err_msg), None

    try:
        raw_bars, splits, raw_dividends, valid_result = yahoo.fetch_daily_with_events(
            yahoo_http,
            symbol,
            start,
            today,
            limiter=limiter,
            breaker=breaker,
            backoff_seconds=backoff_seconds,
        )
    except yahoo.YahooRateLimitError as exc:
        if symbol.strip().upper() in massive.NON_US_EXPLICIT_SYMBOLS:
            return SymbolResult(symbol, "failed", 0, str(exc), non_blocking=True), None
        else:
            return _lb_or_fail(str(exc))
    except (httpx.HTTPError, ValueError) as exc:
        return _lb_or_fail(f"Yahoo 拉取失败：{_safe_error(exc)}")

    bars = _complete(raw_bars, now)
    if not bars:
        return _lb_or_fail("Yahoo 没有返回有效收盘数据")
    else:
        pass

    if full:
        discrepancy: dict[str, object] | None = None
        if stored:
            overlap = _overlap_mismatch(symbol, stored, bars)
            if overlap is not None:
                day, old_c, new_c, diff = overlap
                split_ev = _split_explains_ratio(old_c, new_c, splits, day)
                discrepancy = {
                    "symbol": symbol,
                    "date": day,
                    "old_source": stored_source,
                    "old_close": round(old_c, 6),
                    "new_close": round(new_c, 6),
                    "diff": round(diff, 6),
                    "split_ratio": split_ev.ratio if split_ev is not None else None,
                }
            else:
                pass
        else:
            pass
        if symbol in _NON_SPLIT_BAR_SYMBOLS:
            store.replace_bars_from(conn, symbol, bars[0].date, bars, "yahoo", fetched_at)
        else:
            store.replace_bars(conn, symbol, bars, "yahoo", fetched_at)
            _sync_yahoo_dividends_in_tx(
                conn,
                symbol,
                bars,
                raw_dividends,
                valid_result,
                full_replace=True,
                fetched_at=fetched_at,
                stored_bar_dates={b.date for b in bars},
            )
        store.mark_full_history(conn, symbol, fetched_at)
        commit_ok_state(conn, symbol, "yahoo", bars[-1].date, now)
        new_bars = sum(1 for b in bars if b.date not in stored)
        status: Status = "revised" if stored else "updated"
        return SymbolResult(symbol, status, new_bars), discrepancy
    else:
        pass

    mismatch = _overlap_mismatch(symbol, stored, bars)
    same_source_rev = (
        stored_source == "yahoo" and symbol not in yahoo.RATE_SYMBOLS and _revised(stored, bars)
    )
    if mismatch is not None or same_source_rev:
        if mismatch is not None:
            day, old_c, new_c, diff = mismatch
        else:
            rev_days = [
                (b.date, stored[b.date].close, b.close)
                for b in bars
                if b.date in stored
                and abs(stored[b.date].close - b.close)
                > REVISION_TOLERANCE * abs(stored[b.date].close)
            ]
            day, old_c, new_c = rev_days[-1]
            diff = abs(old_c - new_c) / abs(old_c) if old_c else 0.0

        try:
            full_raw, full_splits, full_dividends, full_valid = yahoo.fetch_daily_with_events(
                yahoo_http,
                symbol,
                full_start,
                today,
                limiter=limiter,
                breaker=breaker,
                backoff_seconds=backoff_seconds,
            )
        except (yahoo.YahooRateLimitError, httpx.HTTPError, ValueError) as exc:
            err_msg = f"Yahoo 全量校验失败，保留旧数据：{_safe_error(exc)}"
            return SymbolResult(symbol, "failed", 0, err_msg), None
        full_bars = _complete(full_raw, now)
        split_ev = _split_explains_ratio(old_c, new_c, full_splits, day)
        minor_threshold = (
            RATE_SCALE_BREAK_THRESHOLD if symbol in yahoo.RATE_SYMBOLS else SCALE_BREAK_THRESHOLD
        )
        minor_same_source = stored_source == "yahoo" and diff <= minor_threshold
        if full_bars and (split_ev is not None or minor_same_source):
            if symbol in _NON_SPLIT_BAR_SYMBOLS:
                store.replace_bars_from(
                    conn, symbol, full_bars[0].date, full_bars, "yahoo", fetched_at
                )
            else:
                store.replace_bars(conn, symbol, full_bars, "yahoo", fetched_at)
                _sync_yahoo_dividends_in_tx(
                    conn,
                    symbol,
                    full_bars,
                    full_dividends,
                    full_valid,
                    full_replace=True,
                    fetched_at=fetched_at,
                    stored_bar_dates={b.date for b in full_bars},
                )
            store.mark_full_history(conn, symbol, fetched_at)
            commit_ok_state(conn, symbol, "yahoo", full_bars[-1].date, now)
            new_bars = sum(1 for b in full_bars if b.date not in stored)
            msg = f"拆股自愈（ratio={split_ev.ratio:g}）" if split_ev is not None else None
            return SymbolResult(symbol, "revised", new_bars, msg), None
        else:
            reason = format_quarantine_reason(
                day, old_c, new_c, diff, is_rate=symbol in yahoo.RATE_SYMBOLS
            )
            return quarantine_and_fail(conn, symbol, "yahoo", max(stored), reason, now), None
    else:
        pass

    store.upsert_bars(conn, symbol, bars, "yahoo", fetched_at)
    needs_div_hydrate = _sync_yahoo_dividends_in_tx(
        conn,
        symbol,
        bars,
        raw_dividends,
        valid_result,
        full_replace=False,
        fetched_at=fetched_at,
        stored_bar_dates=set(stored.keys()),
    )
    latest_day = max(max(stored), bars[-1].date)
    commit_ok_state(conn, symbol, "yahoo", latest_day, now)
    if needs_div_hydrate and symbol in set(dividend_eligible_symbols(conn)):
        try:
            refresh_dividends(
                conn,
                yahoo_http,
                [symbol],
                now,
                force=force,
                limiter=limiter,
                breaker=breaker,
                backoff_seconds=backoff_seconds,
            )
        except (yahoo.YahooRateLimitError, httpx.HTTPError, ValueError, sqlite3.Error) as exc:
            logger.warning("Full dividend hydration skipped for %s: %s", symbol, _safe_error(exc))
    else:
        pass
    new_bars = sum(1 for b in bars if b.date not in stored)
    return SymbolResult(symbol, "updated" if new_bars > 0 else "unchanged", new_bars), None


# ---------------------------------------------------------------------------
# Massive stock/FX + multi-bucket cloud bar orchestrator
# ---------------------------------------------------------------------------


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
    if not stored:
        had_div_cov = store.get_dividend_coverage(conn, symbol) is not None
        store.replace_bars(conn, symbol, bars, "massive", fetched_at)
        store.clear_dividends(conn, symbol)
        commit_ok_state(conn, symbol, "massive", bars[-1].date, now)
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
            store.replace_bars(conn, symbol, [*adjusted_old, *bars], "massive", fetched_at)
            store.clear_dividends(conn, symbol)
            commit_ok_state(conn, symbol, "massive", bars[-1].date, now)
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
            commit_ok_state(conn, symbol, "massive", bars[-1].date, now)
            return SymbolResult(symbol, "updated", len(bars))
    else:
        pass

    mismatch = _overlap_mismatch(symbol, stored, bars)
    if mismatch is None:
        store.upsert_bars(conn, symbol, bars, "massive", fetched_at)
        commit_ok_state(conn, symbol, "massive", max(stored_max, bars[-1].date), now)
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
        if (
            is_auto_reconcilable_equity(symbol)
            and PRICE_SPLICE_TOLERANCE < diff <= EQUITY_RESTATEMENT_MAX_DIFF
        ):
            logger.info(
                "Auto-reconciling equity restatement for %s on %s (old=%.4f new=%.4f diff=%.2f%%)",
                symbol,
                day,
                old_c,
                new_c,
                diff * 100.0,
            )
            store.upsert_bars(conn, symbol, bars, "massive", fetched_at)
            commit_ok_state(conn, symbol, "massive", max(stored_max, bars[-1].date), now)
            new_bars = sum(1 for b in bars if b.date not in stored)
            msg = f"个股重叠修订自动对齐（{day} 差异={diff:.2%}）"
            return SymbolResult(symbol, "revised", new_bars, msg)
        else:
            reason = format_quarantine_reason(day, old_c, new_c, diff, is_rate=False)
            return quarantine_and_fail(conn, symbol, "massive", stored_max, reason, now)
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
        return quarantine_and_fail(conn, symbol, "massive", stored_max, reason, now)
    else:
        pass

    splits_after_stored = [s for s in splits if s.date > stored_max]
    if splits_after_stored and _split_explains_ratio(old_c, new_c, splits_after_stored, day):
        applicable_splits = splits_after_stored
    else:
        applicable_splits = [split_ev]

    earliest_split_day = min(s.date for s in applicable_splits)
    pre_split_stored = {d: b for d, b in stored.items() if d < earliest_split_day}
    calibrated_pre_split = {
        b.date: b
        for b in _cumulative_split_adjust(pre_split_stored, applicable_splits, earliest_split_day)
    }
    pre_split_window = [b for b in window_bars if b.date in calibrated_pre_split]
    if pre_split_window and _overlap_mismatch(symbol, calibrated_pre_split, pre_split_window):
        reason = f"{QUARANTINE_MESSAGE}（{day} 拆股自愈校准仍超出容差）"
        return quarantine_and_fail(conn, symbol, "massive", stored_max, reason, now)
    else:
        pass

    older_adjusted = _cumulative_split_adjust(stored, applicable_splits, window_bars[0].date)
    had_div_cov = store.get_dividend_coverage(conn, symbol) is not None
    store.replace_bars(conn, symbol, [*older_adjusted, *window_bars], "massive", fetched_at)
    store.clear_dividends(conn, symbol)
    commit_ok_state(conn, symbol, "massive", window_bars[-1].date, now)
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
        conn, symbol, start, today_iso, now, stored, fetched_at, lb_budget_cap=lb_budget_cap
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
        if not any(massive.FX_PAIR_MAP.get(s, s) in probe_map for s in pending):
            return outcomes, pending
        else:
            pass
    else:
        probe_map = None

    lag_starts = [max(stored_map[s]) for s in pending if stored_map[s]]
    if lag_starts:
        all_days = _nyse_sessions_between(min(lag_starts), massive_latest)
        days_to_fetch = all_days[-(MASSIVE_GROUPED_MAX_DAYS + 1) :] or [massive_latest]
    else:
        days_to_fetch = [massive_latest]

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
            bar = (
                macro_domain.compute_dxy_bar(day, day_map)
                if sym == "DXY"
                else day_map.get(massive.FX_PAIR_MAP.get(sym, sym))
            )
            if bar is not None and is_session_complete(bar.date, now):
                bars.append(bar)
            else:
                pass
        if not bars:
            if sym in {"GOLD", "SILVER"}:
                fallback_yahoo.append(sym)
            else:
                outcomes[sym] = SymbolResult(sym, "failed", 0, "Massive 外汇未返回有效收盘数据")
            continue
        else:
            pass
        mismatch = _fx_overlap_mismatch(stored, bars)
        if mismatch is not None:
            reason = format_quarantine_reason(*mismatch, is_rate=False)
            outcomes[sym] = quarantine_and_fail(conn, sym, "massive", max(stored), reason, now)
            continue
        else:
            pass
        store.upsert_bars(conn, sym, bars, "massive", fetched_at)
        latest_day = max(max(stored) if stored else "", bars[-1].date)
        commit_ok_state(conn, sym, "massive", latest_day, now)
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
    """Refresh symbol batches via Massive, Yahoo full-history bootstrap, LB, CBOE, FRED, CNBC."""
    ordered = list(dict.fromkeys(symbols))
    outcomes: dict[str, SymbolResult] = {}
    expected_session = freshness.latest_us_session(now)
    massive_latest = massive.latest_available_session(now)
    today_iso = now.astimezone(NEW_YORK).date().isoformat()
    fetched_at = now.isoformat(timespec="seconds")
    shared_y_breaker = (
        yahoo.YahooCircuitBreaker(max_consecutive=2) if yahoo_breaker is None else yahoo_breaker
    )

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

    # 1. US Stocks & ETFs: bootstrap missing/truncated CROSS_ASSET_36 ETFs from 2010-01-01 via
    #    Yahoo v8 before handing ongoing EOD to Massive grouped (avoids Massive 2Y Dev trap).
    stored_stocks: dict[str, dict[str, Bar]] = {}
    inc_queue: list[str] = []
    bf_queue: list[str] = []
    same_day_lb_queue: list[str] = []

    for sym in stock_syms:
        stored = {b.date: b for b in store.get_bars(conn, sym)}
        stored_min = min(stored) if stored else None
        if sym in CROSS_ASSET_36_SYMBOLS:
            if stored_min is not None:
                unlock_false_capped_history(conn, sym, stored_min)
            else:
                pass
            needs_yahoo_bootstrap = not stored or (
                stored_min is not None
                and stored_min > SHORT_HISTORY_AFTER
                and store.full_history_at(conn, sym) is None
            )
            if needs_yahoo_bootstrap and yahoo_http is not None and not shared_y_breaker.is_open:
                boot_res, _ = _yahoo_refresh_one(
                    conn,
                    yahoo_http,
                    sym,
                    now,
                    limiter=yahoo_limiter,
                    breaker=shared_y_breaker,
                    force_full_replace=True,
                    allow_longbridge_fallback=False,
                )
                if boot_res.status in {"updated", "revised"}:
                    stored = {b.date: b for b in store.get_bars(conn, sym)}
                    stored_stocks[sym] = stored
                    if stored and max(stored) >= expected_session:
                        outcomes[sym] = boot_res
                        continue
                    else:
                        pass
                else:
                    pass
            else:
                pass
        else:
            pass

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

    # 1a. Incremental stocks: per-symbol when <= 2, grouped daily when >= 3.
    if len(inc_queue) in {1, 2}:
        for sym in inc_queue:
            stored = stored_stocks[sym]
            start = (date.fromisoformat(max(stored)) - timedelta(days=OVERLAP_DAYS)).isoformat()
            try:
                raw = massive.fetch_ticker_daily(
                    massive_http, sym, start, massive_latest, limiter=stock_limiter, sleeper=sleeper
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
            if (
                (lb_allowed_symbols is None or sym in lb_allowed_symbols)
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
                    if lb_allowed_symbols is None or sym in lb_allowed_symbols:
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
                if (
                    (lb_allowed_symbols is None or sym in lb_allowed_symbols)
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
                massive_http, sym, bf_start, massive_latest, limiter=stock_limiter, sleeper=sleeper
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

    # 2. Core US Cash Indices via Longbridge `--adjust none`.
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

    # 3. Official CBOE daily index CSVs (`RUT`) with Yahoo fallback.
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

    # 6. Massive FX + synthetic ICE DXY (+ GOLD/SILVER when present).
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

    # 7. Proprietary / non-US Yahoo-only tail (honest staleness, fast-fail 429 on cloud hosts).
    if yahoo_tail_syms:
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
                if shared_y_breaker.is_open:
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
                    breaker=shared_y_breaker,
                    force_rebackfill=False,
                    lb_budget_cap=lb_budget_cap,
                    allow_longbridge_fallback=False,
                    backoff_seconds=(2.0, 6.0, 15.0) if yahoo.BACKOFF_SECONDS else (),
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


# ---------------------------------------------------------------------------
# Internal-gap detector, gap healer & SP500 latest breadth ratio
# ---------------------------------------------------------------------------


def detect_internal_bar_gaps(
    conn: sqlite3.Connection,
    *,
    lookback_sessions: int = 252,
    max_allowed_missing: int = 2,
    symbols: list[str] | tuple[str, ...] | None = None,
) -> list[tuple[str, str, str, int]]:
    """Detect SPX/basket US symbols missing > `max_allowed_missing` SPY sessions inside
    `[min_date, max_date]` over the recent `lookback_sessions` SPY window.

    Returns `[(symbol, gap_start_iso, gap_end_iso, missing_count), ...]`.
    """
    cur = conn.cursor()
    cur.row_factory = None
    try:
        spy_rows = cur.execute(
            "SELECT date FROM daily_bars WHERE symbol = 'SPY' ORDER BY date DESC LIMIT ?",
            (lookback_sessions,),
        ).fetchall()
        spy_window = [str(r[0]) for r in reversed(spy_rows)]
        if len(spy_window) < max_allowed_missing + 3:
            return []
        else:
            pass
        win_start, win_end = spy_window[0], spy_window[-1]
        raw_candidates = (
            list(symbols)
            if symbols is not None
            else list(refresh_override("spx_universe_symbols", spx_universe_symbols)())
        )
        us_candidates = [
            s.strip().upper() for s in dict.fromkeys(raw_candidates) if massive.is_stock_symbol(s)
        ]
        if not us_candidates:
            return []
        else:
            pass

        flagged_spans: list[tuple[str, str, str]] = []
        chunk_size = 200
        for idx in range(0, len(us_candidates), chunk_size):
            chunk = us_candidates[idx : idx + chunk_size]
            ph = ",".join("?" for _ in chunk)
            rows = cur.execute(
                f"SELECT symbol, MIN(date), MAX(date), COUNT(*) FROM daily_bars "
                f"WHERE symbol IN ({ph}) AND date >= ? AND date <= ? "
                f"  AND source NOT IN ('basket', 'basket-v2:capped_cw') "
                f"GROUP BY symbol",
                [*chunk, win_start, win_end],
            ).fetchall()
            for r in rows:
                sym = str(r[0])
                s_min = str(r[1])
                s_max = str(r[2])
                cnt = int(r[3])
                if cnt < 2:
                    continue
                else:
                    pass
                expected_cnt = bisect_right(spy_window, s_max) - bisect_left(spy_window, s_min)
                if expected_cnt - cnt > max_allowed_missing:
                    flagged_spans.append((sym, s_min, s_max))
                else:
                    pass

        gaps: list[tuple[str, str, str, int]] = []
        for sym, s_min, s_max in flagged_spans:
            have_dates = {
                str(r[0])
                for r in cur.execute(
                    "SELECT date FROM daily_bars WHERE symbol = ? AND date >= ? AND date <= ? "
                    "AND source NOT IN ('basket', 'basket-v2:capped_cw')",
                    (sym, s_min, s_max),
                ).fetchall()
            }
            lo_idx = bisect_left(spy_window, s_min)
            hi_idx = bisect_right(spy_window, s_max)
            missing_days = [d for d in spy_window[lo_idx:hi_idx] if d not in have_dates]
            if len(missing_days) > max_allowed_missing:
                gaps.append((sym, missing_days[0], missing_days[-1], len(missing_days)))
            else:
                pass
        return gaps
    finally:
        cur.close()


def heal_internal_bar_gaps(
    conn: sqlite3.Connection,
    gaps: list[tuple[str, str, str, int]],
    now: datetime,
    *,
    source: DailySource,
    massive_http: httpx.Client | None = None,
    yahoo_http: httpx.Client | None = None,
    massive_stock_limiter: massive.MassiveRateLimiter | None = None,
    yahoo_limiter: yahoo.YahooRateLimiter | None = None,
    yahoo_breaker: yahoo.YahooCircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> list[SymbolResult]:
    """Fetch and seam-validate `[gap_start - 7d, gap_end + 7d]` to repair internal bar holes."""
    if not gaps:
        return []
    else:
        pass
    fetched_at = now.isoformat(timespec="seconds")
    today_iso = now.astimezone(NEW_YORK).date().isoformat()
    massive_latest = massive.latest_available_session(now)
    active_breaker = yahoo.YahooCircuitBreaker() if yahoo_breaker is None else yahoo_breaker
    results: list[SymbolResult] = []

    for sym, gap_start, gap_end, _ in gaps:
        stored = {b.date: b for b in store.get_bars(conn, sym)}
        if not stored:
            continue
        else:
            pass
        fetch_from = (date.fromisoformat(gap_start) - timedelta(days=OVERLAP_DAYS)).isoformat()
        fetch_to = min(
            today_iso, (date.fromisoformat(gap_end) + timedelta(days=OVERLAP_DAYS)).isoformat()
        )
        if source == "massive" and massive_http is not None:
            m_to = min(fetch_to, massive_latest)
            if fetch_from > m_to:
                continue
            else:
                pass
            try:
                raw = massive.fetch_ticker_daily(
                    massive_http,
                    sym,
                    fetch_from,
                    m_to,
                    limiter=massive_stock_limiter,
                    sleeper=sleeper,
                )
            except (
                massive.MassiveAuthError,
                massive.MassiveNotAuthorizedError,
                massive.MassiveRateLimitError,
                httpx.HTTPError,
                ValueError,
            ) as exc:
                results.append(
                    SymbolResult(sym, "failed", 0, f"Massive 内部缺口补齐失败：{_safe_error(exc)}")
                )
                continue
            bars = _complete(raw, now)
            if not bars:
                results.append(SymbolResult(sym, "failed", 0, "Massive 内部缺口补齐未返回收盘数据"))
                continue
            else:
                pass
            results.append(
                _apply_massive_stock_bars(
                    conn,
                    massive_http,
                    sym,
                    bars,
                    stored,
                    massive_latest,
                    now,
                    fetched_at,
                    stock_limiter=massive_stock_limiter,
                    sleeper=sleeper,
                    yahoo_http=yahoo_http,
                    yahoo_limiter=yahoo_limiter,
                )
            )
        elif yahoo_http is not None:
            if active_breaker.is_open:
                results.append(SymbolResult(sym, "failed", 0, YAHOO_BREAKER_MESSAGE))
                continue
            else:
                pass
            try:
                raw_bars, _, _, _ = yahoo.fetch_daily_with_events(
                    yahoo_http,
                    sym,
                    fetch_from,
                    fetch_to,
                    limiter=yahoo_limiter,
                    breaker=active_breaker,
                )
            except (yahoo.YahooRateLimitError, httpx.HTTPError, ValueError) as exc:
                results.append(
                    SymbolResult(sym, "failed", 0, f"Yahoo 内部缺口补齐失败：{_safe_error(exc)}")
                )
                continue
            bars = _complete(raw_bars, now)
            if not bars:
                results.append(SymbolResult(sym, "failed", 0, "Yahoo 内部缺口补齐未返回收盘数据"))
                continue
            else:
                pass
            mismatch = _overlap_mismatch(sym, stored, bars)
            if mismatch is not None:
                day, old_c, new_c, diff = mismatch
                if (
                    is_auto_reconcilable_equity(sym)
                    and PRICE_SPLICE_TOLERANCE < diff <= EQUITY_RESTATEMENT_MAX_DIFF
                ):
                    logger.info(
                        "Auto-reconciling Yahoo gap-heal restatement for %s on %s "
                        "(old=%.4f new=%.4f diff=%.2f%%)",
                        sym,
                        day,
                        old_c,
                        new_c,
                        diff * 100.0,
                    )
                    store.upsert_bars(conn, sym, bars, "yahoo", fetched_at)
                    commit_ok_state(conn, sym, "yahoo", max(max(stored), bars[-1].date), now)
                    new_cnt = sum(1 for b in bars if b.date not in stored)
                    results.append(
                        SymbolResult(
                            sym,
                            "revised",
                            new_cnt,
                            f"内部缺口补齐并自动对齐重叠修订（{day} 差异={diff:.2%}）",
                        )
                    )
                    continue
                else:
                    reason = format_quarantine_reason(*mismatch, is_rate=False)
                    results.append(
                        quarantine_and_fail(conn, sym, "yahoo", max(stored), reason, now)
                    )
                    continue
            else:
                pass
            new_only = [b for b in bars if b.date not in stored]
            if new_only:
                store.upsert_bars(conn, sym, new_only, "yahoo", fetched_at)
                commit_ok_state(conn, sym, "yahoo", max(max(stored), new_only[-1].date), now)
                results.append(SymbolResult(sym, "updated", len(new_only), "内部缺口补齐"))
            else:
                results.append(SymbolResult(sym, "unchanged", 0))
        else:
            pass
    return results


def compute_spx_latest_breadth_ratio(
    conn: sqlite3.Connection,
    expected_session: str | None,
    symbols: list[str] | tuple[str, ...] | None = None,
) -> float | None:
    """Fraction of active SPX symbols holding a bar on/after `expected_session`."""
    if not expected_session:
        return None
    else:
        pass
    universe = (
        list(dict.fromkeys(symbols))
        if symbols is not None
        else list(refresh_override("spx_universe_symbols", spx_universe_symbols)())
    )
    if not universe:
        return None
    else:
        pass
    as_of_map = store.bars_as_of_map(conn, universe)
    covered = sum(
        1
        for sym in universe
        if (as_of := as_of_map.get(sym, (None, None))[0]) is not None and as_of >= expected_session
    )
    return covered / len(universe)


# ---------------------------------------------------------------------------
# Legacy FMP / Longbridge daily & SPX helpers (preserved for backward compatibility)
# ---------------------------------------------------------------------------


def _load_daily(
    http: httpx.Client | None,
    symbol: str,
    start: str,
    today: str,
    now: datetime,
    *,
    skip_fmp: bool = False,
    fmp_limiter: fmp.TokenBucket | None = None,
) -> tuple[list[Bar], str, bool]:
    if skip_fmp and longbridge.daily_symbol(symbol) is not None:
        return _fallback_daily(symbol, start, today, now), "longbridge", True
    else:
        pass
    if http is None:
        return _fallback_daily(symbol, start, today, now), "longbridge", False
    else:
        pass
    try:
        fetched = fmp.fetch_daily(http, symbol, start, today, limiter=fmp_limiter)
    except httpx.HTTPStatusError as exc:
        hit_quota = exc.response.status_code in FMP_QUOTA_STATUSES
        if exc.response.status_code in LONGBRIDGE_FALLBACK_STATUSES:
            try:
                fallback = _fallback_daily(symbol, start, today, now)
            except longbridge.AuthError as auth_exc:
                raise longbridge.AuthError(str(auth_exc), fmp_quota=hit_quota) from auth_exc
            if fallback:
                return fallback, "longbridge", hit_quota
            else:
                raise
        else:
            raise
    else:
        bars = _complete(fetched, now)
        if bars:
            return bars, "fmp", False
        else:
            fallback = _fallback_daily(symbol, start, today, now)
            if fallback:
                return fallback, "longbridge", False
            else:
                return [], "fmp", False


def _refresh_one(
    conn: sqlite3.Connection,
    http: httpx.Client | None,
    symbol: str,
    now: datetime,
    *,
    skip_fmp: bool = False,
    fmp_limiter: fmp.TokenBucket | None = None,
) -> tuple[SymbolResult, bool]:
    stored = {b.date: b for b in store.get_bars(conn, symbol)}
    today = now.astimezone(NEW_YORK).date().isoformat()
    stored_min = min(stored) if stored else None
    if stored_min is not None:
        unlock_false_capped_history(conn, symbol, stored_min)
    else:
        pass
    full = not stored or (
        stored_min is not None
        and stored_min > SHORT_HISTORY_AFTER
        and store.full_history_at(conn, symbol) is None
    )
    full_start = (
        min(stored_min, HISTORY_START)
        if stored_min is not None and symbol not in _NON_SPLIT_BAR_SYMBOLS
        else HISTORY_START
    )
    start = (
        full_start
        if full
        else (date.fromisoformat(max(stored)) - timedelta(days=OVERLAP_DAYS)).isoformat()
    )
    fetched_at = now.isoformat(timespec="seconds")
    bars, source, hit_429 = _load_daily(
        http, symbol, start, today, now, skip_fmp=skip_fmp, fmp_limiter=fmp_limiter
    )
    if not bars:
        msg = (
            "FMP 没有返回该代码的数据"
            if source == "fmp"
            else "长桥未返回日线数据（命令失败、连接受限或无可用行情）"
        )
        return SymbolResult(symbol, "failed", 0, msg), hit_429
    else:
        pass
    status: Status = "updated"
    if source == "fmp" and not full and _revised(stored, bars):
        bars, source, hit_429_retry = _load_daily(
            http, symbol, full_start, today, now, fmp_limiter=fmp_limiter
        )
        hit_429 = hit_429 or hit_429_retry
        if not bars or source != "fmp":
            return (
                SymbolResult(symbol, "failed", 0, "FMP 修订重取返回空数据或已回退，保留已存历史"),
                hit_429,
            )
        else:
            store.replace_bars_from(conn, symbol, bars[0].date, bars, source, fetched_at)
            if symbol not in _NON_SPLIT_BAR_SYMBOLS:
                store.clear_dividends(conn, symbol)
            else:
                pass
            status = "revised"
    else:
        if source == "longbridge" and stored and _scale_break(stored, bars):
            return SymbolResult(symbol, "failed", 0, "长桥和已存收盘不是同一尺度"), hit_429
        else:
            store.upsert_bars(conn, symbol, bars, source, fetched_at)
    # Never stamp `full_history_at` from capped-window providers (Longbridge 4Y / Massive 2Y).
    if bars and (full or status == "revised") and is_full_history_eligible(source, bars[0].date):
        store.mark_full_history(conn, symbol, fetched_at)
    else:
        pass

    if source == "fmp" and http is not None and store.instrument_name(conn, symbol) is None:
        conn.execute(
            "UPDATE instruments SET name = ? WHERE symbol = ?",
            (fmp.fetch_name(http, symbol), symbol),
        )
    else:
        pass
    store.bump_generation(conn)
    conn.commit()
    new_bars = sum(1 for b in bars if b.date not in stored)
    if status == "updated" and new_bars == 0:
        status = "unchanged"
    else:
        pass
    return SymbolResult(symbol, status, new_bars), hit_429


def _refresh_with_retry(
    conn: sqlite3.Connection,
    http: httpx.Client | None,
    symbol: str,
    now: datetime,
    *,
    skip_fmp: bool = False,
    fmp_limiter: fmp.TokenBucket | None = None,
) -> tuple[SymbolResult, bool]:
    retry_delay = refresh_override("RETRY_DELAY", RETRY_DELAY)
    try:
        return _refresh_one(conn, http, symbol, now, skip_fmp=skip_fmp, fmp_limiter=fmp_limiter)
    except httpx.TransportError:
        conn.rollback()
        time.sleep(retry_delay)
        return _refresh_one(conn, http, symbol, now, skip_fmp=skip_fmp, fmp_limiter=fmp_limiter)


def refresh_symbols(
    conn: sqlite3.Connection,
    http: httpx.Client | None,
    symbols: list[str],
    now: datetime,
    *,
    source: DailySource = "auto",
    fmp_limiter: fmp.TokenBucket | None = None,
    yahoo_http: httpx.Client | None = None,
    yahoo_limiter: yahoo.YahooRateLimiter | None = None,
    yahoo_breaker: yahoo.YahooCircuitBreaker | None = None,
    yahoo_backoff_seconds: tuple[float, ...] | None = None,
    rebackfill_yahoo: bool = False,
    lb_budget_cap: int = store.LB_BUDGET_CAP,
    lb_allowed_symbols: set[str] | None = None,
    massive_http: httpx.Client | None = None,
    fred_http: httpx.Client | None = None,
    cboe_http: httpx.Client | None = None,
    cnbc_http: httpx.Client | None = None,
    massive_stock_limiter: massive.MassiveRateLimiter | None = None,
    massive_fx_limiter: massive.MassiveRateLimiter | None = None,
    force: bool = False,
) -> list[SymbolResult]:
    if source == "massive":
        owned_massive = massive.client() if massive_http is None else None
        active_massive = owned_massive if owned_massive is not None else massive_http
        assert active_massive is not None
        try:
            return refresh_symbols_massive(
                conn,
                active_massive,
                symbols,
                now,
                fred_http=fred_http,
                cboe_http=cboe_http,
                cnbc_http=cnbc_http,
                yahoo_http=yahoo_http,
                stock_limiter=massive_stock_limiter,
                fx_limiter=massive_fx_limiter,
                yahoo_limiter=yahoo_limiter,
                yahoo_breaker=yahoo_breaker,
                lb_budget_cap=lb_budget_cap,
                lb_allowed_symbols=lb_allowed_symbols,
                force=force,
            )
        finally:
            if owned_massive is not None:
                owned_massive.close()
            else:
                pass
    else:
        pass

    results: list[SymbolResult] = []
    use_yahoo = source == "yahoo" or (source == "auto" and http is None and yahoo_http is not None)
    if use_yahoo:
        active_breaker = yahoo.YahooCircuitBreaker() if yahoo_breaker is None else yahoo_breaker
        owned_client = yahoo.client() if yahoo_http is None else None
        active_http = owned_client if owned_client is not None else yahoo_http
        assert active_http is not None
        try:
            for symbol in symbols:
                if not store.instrument_exists(conn, symbol):
                    results.append(SymbolResult(symbol, "failed", 0, "未登记的标的，请先加入名单"))
                    continue
                else:
                    pass
                if active_breaker.is_open:
                    results.append(
                        SymbolResult(
                            symbol,
                            "failed",
                            0,
                            YAHOO_BREAKER_MESSAGE,
                            non_blocking=symbol.strip().upper() in massive.NON_US_EXPLICIT_SYMBOLS,
                        )
                    )
                    continue
                else:
                    pass
                allow_lb = lb_allowed_symbols is None or symbol in lb_allowed_symbols
                item, _ = _yahoo_refresh_one(
                    conn,
                    active_http,
                    symbol,
                    now,
                    limiter=yahoo_limiter,
                    breaker=active_breaker,
                    force_rebackfill=rebackfill_yahoo,
                    force=force,
                    lb_budget_cap=lb_budget_cap,
                    allow_longbridge_fallback=allow_lb,
                    backoff_seconds=yahoo_backoff_seconds,
                )
                results.append(item)
        finally:
            if owned_client is not None:
                owned_client.close()
            else:
                pass
        return results
    else:
        pass

    skip_fmp = source == "longbridge" or http is None
    for symbol in symbols:
        if not store.instrument_exists(conn, symbol):
            results.append(SymbolResult(symbol, "failed", 0, "未登记的标的，请先加入名单"))
            continue
        else:
            pass
        if skip_fmp and longbridge.daily_symbol(symbol) is None:
            results.append(
                SymbolResult(
                    symbol,
                    "failed",
                    0,
                    "FMP 额度/订阅受限或未启用（已熔断，保留旧数据）",
                    fmp_quota_limited=True,
                )
            )
            continue
        else:
            pass
        try:
            item, hit_quota = _refresh_with_retry(
                conn, http, symbol, now, skip_fmp=skip_fmp, fmp_limiter=fmp_limiter
            )
            results.append(item)
            if hit_quota:
                skip_fmp = True
            else:
                pass
        except longbridge.AuthError:
            conn.rollback()
            results.append(SymbolResult(symbol, "failed", 0, LONGBRIDGE_AUTH_HINT))
        except httpx.HTTPStatusError as exc:
            conn.rollback()
            quota = exc.response.status_code in FMP_QUOTA_STATUSES
            if quota:
                skip_fmp = True
            else:
                pass
            no_lb = longbridge.daily_symbol(symbol) is None
            results.append(
                SymbolResult(
                    symbol,
                    "failed",
                    0,
                    f"FMP 返回错误（HTTP {exc.response.status_code}）",
                    fmp_quota_limited=quota and no_lb,
                )
            )
        except (httpx.HTTPError, ValueError) as exc:
            conn.rollback()
            results.append(
                SymbolResult(symbol, "failed", 0, f"无法从 FMP 取得数据：{_safe_error(exc)}")
            )
    return results


def _spx_start_day(stored: dict[str, Bar], today: date) -> str:
    if len(stored) >= SPX_MIN_STORED_BARS:
        return (date.fromisoformat(max(stored)) - timedelta(days=OVERLAP_DAYS)).isoformat()
    else:
        return (today - timedelta(days=SPX_BACKFILL_CALENDAR_DAYS)).isoformat()


def _apply_spx_bars(
    conn: sqlite3.Connection,
    symbol: str,
    stored: dict[str, Bar],
    bars: list[Bar],
    source: str,
    fetched_at: str,
) -> SymbolResult:
    if not bars:
        msg = (
            "长桥未返回日线数据（命令失败、连接受限或无可用行情）"
            if source == "longbridge"
            else "FMP 没有返回该代码的数据"
        )
        return SymbolResult(symbol, "failed", 0, msg)
    else:
        pass
    if source == "longbridge" and stored and _scale_break(stored, bars):
        return SymbolResult(symbol, "failed", 0, "长桥和已存收盘不是同一尺度")
    else:
        pass
    store.upsert_bars(conn, symbol, bars, source, fetched_at)
    new_bars = sum(1 for b in bars if b.date not in stored)
    return SymbolResult(symbol, "updated" if new_bars > 0 else "unchanged", new_bars)


def _try_fmp_bulk_spx(
    conn: sqlite3.Connection,
    http: httpx.Client | None,
    pending: list[tuple[str, str]],
    stored_map: dict[str, dict[str, Bar]],
    spy_dates: list[str],
    now: datetime,
    fetched_at: str,
    *,
    source: DailySource,
    force: bool,
    fmp_limiter: fmp.TokenBucket | None,
) -> tuple[list[tuple[str, str]], dict[str, SymbolResult], bool]:
    if source != "auto" or http is None or force or not spy_dates:
        return pending, {}, False
    else:
        pass
    eligible_missing: dict[str, list[str]] = {}
    for sym, _ in pending:
        stored = stored_map[sym]
        if len(stored) < SPX_MIN_STORED_BARS:
            continue
        else:
            pass
        missing = [d for d in spy_dates if d > max(stored)]
        if 1 <= len(missing) <= SPX_BULK_MAX_DAYS:
            eligible_missing[sym] = missing
        else:
            pass
    needed_days = sorted({d for days in eligible_missing.values() for d in days})
    if not needed_days:
        return pending, {}, False
    else:
        pass
    bulk_by_day: dict[str, dict[str, Bar]] = {}
    for day in needed_days:
        try:
            day_map = fmp.fetch_eod_bulk(http, day, limiter=fmp_limiter)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429:
                return pending, {}, True
            elif exc.response.status_code in FMP_BULK_UNAVAILABLE_STATUSES:
                return pending, {}, False
            else:
                return pending, {}, False
        except (httpx.HTTPError, ValueError):
            return pending, {}, False
        if not day_map:
            return pending, {}, False
        else:
            bulk_by_day[day] = day_map

    bulk_outcomes: dict[str, SymbolResult] = {}
    remaining: list[tuple[str, str]] = []
    for sym, start in pending:
        if sym not in eligible_missing:
            remaining.append((sym, start))
            continue
        else:
            pass
        lookup = fmp.PROVIDER_SYMBOL.get(sym, sym)
        candidate_bars: list[Bar] = []
        complete = True
        for day in eligible_missing[sym]:
            bar = bulk_by_day[day].get(lookup)
            if bar is None or not is_session_complete(bar.date, now):
                complete = False
                break
            else:
                candidate_bars.append(bar)
        stored = stored_map[sym]
        prev_close = stored[max(stored)].close
        if (
            not complete
            or not candidate_bars
            or (
                prev_close > 0
                and abs(candidate_bars[0].close - prev_close) / abs(prev_close)
                > SPX_BULK_SPLIT_JUMP
            )
        ):
            remaining.append((sym, start))
            continue
        else:
            pass
        store.upsert_bars(conn, sym, candidate_bars, "fmp", fetched_at)
        new_bars = sum(1 for b in candidate_bars if b.date not in stored)
        bulk_outcomes[sym] = SymbolResult(sym, "updated" if new_bars > 0 else "unchanged", new_bars)
    if bulk_outcomes:
        store.bump_generation(conn)
        conn.commit()
    else:
        pass
    return remaining, bulk_outcomes, False


def _run_spx_fmp_loop(
    conn: sqlite3.Connection,
    http: httpx.Client | None,
    pending: list[tuple[str, str]],
    stored_map: dict[str, dict[str, Bar]],
    today_str: str,
    now: datetime,
    fetched_at: str,
    outcomes: dict[str, SymbolResult],
    *,
    fmp_limiter: fmp.TokenBucket | None,
    step_commit: int,
) -> tuple[bool, list[tuple[str, str]]]:
    since_commit = 0
    for idx, (sym, start) in enumerate(pending):
        try:
            bars, bar_src, hit_429 = _load_daily(
                http, sym, start, today_str, now, fmp_limiter=fmp_limiter
            )
        except longbridge.AuthError as exc:
            outcomes[sym] = SymbolResult(sym, "failed", 0, LONGBRIDGE_AUTH_HINT)
            if exc.fmp_quota:
                for rem_sym, _ in pending[idx + 1 :]:
                    outcomes[rem_sym] = SymbolResult(rem_sym, "failed", 0, LONGBRIDGE_AUTH_HINT)
                if since_commit > 0:
                    store.bump_generation(conn)
                else:
                    pass
                conn.commit()
                return False, []
            else:
                pass
        except httpx.HTTPStatusError as exc:
            quota = exc.response.status_code in FMP_QUOTA_STATUSES
            no_lb = longbridge.daily_symbol(sym) is None
            outcomes[sym] = SymbolResult(
                sym,
                "failed",
                0,
                f"FMP 返回错误（HTTP {exc.response.status_code}）",
                fmp_quota_limited=quota and no_lb,
            )
            if quota:
                if since_commit > 0:
                    store.bump_generation(conn)
                else:
                    pass
                conn.commit()
                return True, pending[idx + 1 :]
            else:
                pass
        except (httpx.HTTPError, ValueError) as exc:
            outcomes[sym] = SymbolResult(
                sym, "failed", 0, f"无法从 FMP 取得数据：{_safe_error(exc)}"
            )
        else:
            outcomes[sym] = _apply_spx_bars(conn, sym, stored_map[sym], bars, bar_src, fetched_at)
            since_commit += 1
            if since_commit >= step_commit:
                store.bump_generation(conn)
                conn.commit()
                since_commit = 0
            else:
                pass
            if hit_429:
                if since_commit > 0:
                    store.bump_generation(conn)
                else:
                    pass
                conn.commit()
                return True, pending[idx + 1 :]
            else:
                pass
    if since_commit > 0:
        store.bump_generation(conn)
    else:
        pass
    conn.commit()
    return False, []


def _run_spx_longbridge_serial(
    conn: sqlite3.Connection,
    pending: list[tuple[str, str]],
    stored_map: dict[str, dict[str, Bar]],
    today_str: str,
    now: datetime,
    fetched_at: str,
    outcomes: dict[str, SymbolResult],
    *,
    delay: float,
    step_commit: int,
    breaker_limit: int,
) -> None:
    consecutive_failures = 0
    since_commit = 0
    for idx, (sym, start) in enumerate(pending):
        if idx > 0 and delay > 0:
            time.sleep(delay)
        else:
            pass
        try:
            bars = _fallback_daily(sym, start, today_str, now)
        except longbridge.AuthError:
            outcomes[sym] = SymbolResult(sym, "failed", 0, LONGBRIDGE_AUTH_HINT)
            for rem_sym, _ in pending[idx + 1 :]:
                outcomes[rem_sym] = SymbolResult(rem_sym, "failed", 0, LONGBRIDGE_AUTH_HINT)
            if since_commit > 0:
                store.bump_generation(conn)
            else:
                pass
            conn.commit()
            return
        except Exception as exc:  # noqa: BLE001 - isolate worker failure per symbol
            outcomes[sym] = SymbolResult(sym, "failed", 0, f"长桥拉取失败：{exc}")
            consecutive_failures += 1
        else:
            res = _apply_spx_bars(conn, sym, stored_map[sym], bars, "longbridge", fetched_at)
            outcomes[sym] = res
            if res.status in {"updated", "unchanged"}:
                consecutive_failures = 0
                since_commit += 1
            elif "同一尺度" in (res.message or ""):
                pass
            else:
                consecutive_failures += 1
        if since_commit >= step_commit:
            store.bump_generation(conn)
            conn.commit()
            since_commit = 0
        else:
            pass
        if consecutive_failures >= breaker_limit:
            for rem_sym, _ in pending[idx + 1 :]:
                outcomes[rem_sym] = SymbolResult(rem_sym, "failed", 0, SPX_LB_BREAKER_MESSAGE)
            if since_commit > 0:
                store.bump_generation(conn)
            else:
                pass
            conn.commit()
            return
        else:
            pass
    if since_commit > 0:
        store.bump_generation(conn)
    else:
        pass
    conn.commit()


def refresh_spx_bars(
    conn: sqlite3.Connection,
    http: httpx.Client | None,
    now: datetime,
    *,
    symbols: list[str] | None = None,
    source: DailySource = "auto",
    workers: int = DAILY_WORKERS,
    force: bool = False,
    backfill_limit: int | None = SPX_DEFAULT_BACKFILL_LIMIT,
    max_symbols: int | None = None,
    fmp_limiter: fmp.TokenBucket | None = None,
    lb_delay: float | None = None,
    commit_every: int = SPX_COMMIT_EVERY,
    max_lb_failures: int = SPX_LB_MAX_CONSECUTIVE_FAILURES,
    yahoo_http: httpx.Client | None = None,
    yahoo_limiter: yahoo.YahooRateLimiter | None = None,
    yahoo_breaker: yahoo.YahooCircuitBreaker | None = None,
    rebackfill_yahoo: bool = False,
    lb_budget_cap: int = store.LB_BUDGET_CAP,
    discrepancies: list[dict[str, object]] | None = None,
    massive_http: httpx.Client | None = None,
    massive_stock_limiter: massive.MassiveRateLimiter | None = None,
) -> list[SymbolResult]:
    """Incrementally refresh the momentum scanner universe (SPX + custom tech baskets)."""
    if backfill_limit is not None and backfill_limit < 0:
        raise ValueError("backfill_limit must be >= 0")
    else:
        pass
    if max_symbols is not None and max_symbols < 0:
        raise ValueError("max_symbols must be >= 0")
    else:
        pass
    _ = workers
    step_commit = max(1, commit_every)
    breaker_limit = max(1, max_lb_failures)
    default_lb_delay = refresh_override("SPX_LB_REQUEST_DELAY", SPX_LB_REQUEST_DELAY)
    delay = default_lb_delay if lb_delay is None else max(0.0, lb_delay)

    spx_fn = refresh_override("spx_universe_symbols", spx_universe_symbols)
    universe = list(dict.fromkeys(symbols if symbols is not None else spx_fn()))
    for symbol in universe:
        store.ensure_instrument(conn, symbol, "stock", None)
    conn.commit()

    spy_dates = [b.date for b in store.get_bars(conn, "SPY") if is_session_complete(b.date, now)]
    target_day = spy_dates[-1] if spy_dates else None
    today_dt = now.astimezone(NEW_YORK).date()
    today_str = today_dt.isoformat()
    fetched_at = now.isoformat(timespec="seconds")

    from app.data.baskets import materialize_baskets

    if source == "massive":
        owned_massive = massive.client() if massive_http is None else None
        active_massive = owned_massive if owned_massive is not None else massive_http
        assert active_massive is not None
        try:
            spx_massive_results = refresh_symbols_massive(
                conn,
                active_massive,
                universe,
                now,
                yahoo_http=yahoo_http,
                stock_limiter=massive_stock_limiter,
                yahoo_limiter=yahoo_limiter,
                yahoo_breaker=yahoo_breaker,
                lb_budget_cap=lb_budget_cap,
                lb_allowed_symbols=_lb_fallback_allowed(conn),
                force=force,
                min_stored_bars=SPX_MIN_STORED_BARS,
                backfill_limit=backfill_limit,
                max_symbols=max_symbols,
            )
        finally:
            if owned_massive is not None:
                owned_massive.close()
            else:
                pass
        materialize_baskets(conn, fetched_at)
        store.bump_generation(conn)
        conn.commit()
        return spx_massive_results
    else:
        pass

    use_yahoo = source == "yahoo" or (source == "auto" and http is None and yahoo_http is not None)
    if use_yahoo:
        active_breaker = yahoo.YahooCircuitBreaker() if yahoo_breaker is None else yahoo_breaker
        owned_client = yahoo.client() if yahoo_http is None else None
        active_http = owned_client if owned_client is not None else yahoo_http
        assert active_http is not None

        outcomes_y: dict[str, SymbolResult] = {}
        inc_queue: list[str] = []
        bf_queue: list[str] = []
        for symbol in universe:
            stored = {b.date: b for b in store.get_bars(conn, symbol)}
            needs_cutover = rebackfill_yahoo and (
                not stored or store.has_non_yahoo_bars(conn, symbol)
            )
            up_to_date = (
                not force
                and not needs_cutover
                and target_day is not None
                and len(stored) >= SPX_MIN_STORED_BARS
                and max(stored) >= target_day
            )
            if up_to_date:
                outcomes_y[symbol] = SymbolResult(symbol, "unchanged", 0)
            elif len(stored) >= SPX_MIN_STORED_BARS and not needs_cutover:
                inc_queue.append(symbol)
            else:
                bf_queue.append(symbol)

        if backfill_limit is not None and not rebackfill_yahoo:
            for sym in bf_queue[backfill_limit:]:
                outcomes_y[sym] = SymbolResult(sym, "unchanged", 0, SPX_DEFERRED_MESSAGE)
            active_bf = bf_queue[:backfill_limit]
        else:
            active_bf = bf_queue

        queue = [*inc_queue, *active_bf]
        if max_symbols is not None:
            for sym in queue[max_symbols:]:
                outcomes_y[sym] = SymbolResult(sym, "unchanged", 0, SPX_DEFERRED_MESSAGE)
            queue = queue[:max_symbols]
        else:
            pass

        lb_allowed = _lb_fallback_allowed(conn)
        try:
            for symbol in queue:
                if active_breaker.is_open:
                    outcomes_y[symbol] = SymbolResult(symbol, "failed", 0, YAHOO_BREAKER_MESSAGE)
                    continue
                else:
                    pass
                res, disc = _yahoo_refresh_one(
                    conn,
                    active_http,
                    symbol,
                    now,
                    limiter=yahoo_limiter,
                    breaker=active_breaker,
                    force_rebackfill=rebackfill_yahoo,
                    force=force,
                    lb_budget_cap=lb_budget_cap,
                    allow_longbridge_fallback=(not rebackfill_yahoo) and (symbol in lb_allowed),
                )
                outcomes_y[symbol] = res
                if disc is not None and discrepancies is not None:
                    discrepancies.append(disc)
                else:
                    pass
        finally:
            if owned_client is not None:
                owned_client.close()
            else:
                pass
        materialize_baskets(conn, fetched_at)
        store.bump_generation(conn)
        conn.commit()
        return [outcomes_y[s] for s in universe]
    else:
        pass

    stored_map: dict[str, dict[str, Bar]] = {}
    incremental_pending: list[tuple[str, str]] = []
    backfill_pending: list[tuple[str, str]] = []
    outcomes: dict[str, SymbolResult] = {}

    for symbol in universe:
        stored = {b.date: b for b in store.get_bars(conn, symbol)}
        stored_map[symbol] = stored
        up_to_date = (
            not force
            and target_day is not None
            and len(stored) >= SPX_MIN_STORED_BARS
            and max(stored) >= target_day
        )
        if up_to_date:
            outcomes[symbol] = SymbolResult(symbol, "unchanged", 0)
        elif len(stored) >= SPX_MIN_STORED_BARS:
            incremental_pending.append((symbol, _spx_start_day(stored, today_dt)))
        else:
            backfill_pending.append((symbol, _spx_start_day(stored, today_dt)))

    if backfill_limit is not None:
        for sym, _ in backfill_pending[backfill_limit:]:
            outcomes[sym] = SymbolResult(sym, "unchanged", 0, SPX_DEFERRED_MESSAGE)
        active_backfill = backfill_pending[:backfill_limit]
    else:
        active_backfill = backfill_pending

    pending = [*incremental_pending, *active_backfill]
    if max_symbols is not None:
        for sym, _ in pending[max_symbols:]:
            outcomes[sym] = SymbolResult(sym, "unchanged", 0, SPX_DEFERRED_MESSAGE)
        pending = pending[:max_symbols]
    else:
        pass

    if not pending:
        return [outcomes[s] for s in universe]
    else:
        pass

    pending, bulk_outcomes, bulk_rate_limited = _try_fmp_bulk_spx(
        conn,
        http,
        pending,
        stored_map,
        spy_dates,
        now,
        fetched_at,
        source=source,
        force=force,
        fmp_limiter=fmp_limiter,
    )
    outcomes.update(bulk_outcomes)

    if pending:
        use_longbridge = source == "longbridge" or http is None or bulk_rate_limited
        if not use_longbridge:
            use_longbridge, pending = _run_spx_fmp_loop(
                conn,
                http,
                pending,
                stored_map,
                today_str,
                now,
                fetched_at,
                outcomes,
                fmp_limiter=fmp_limiter,
                step_commit=step_commit,
            )
        else:
            pass
        if use_longbridge and pending:
            _run_spx_longbridge_serial(
                conn,
                pending,
                stored_map,
                today_str,
                now,
                fetched_at,
                outcomes,
                delay=delay,
                step_commit=step_commit,
                breaker_limit=breaker_limit,
            )
        else:
            pass
    else:
        pass

    materialize_baskets(conn, fetched_at)
    store.bump_generation(conn)
    conn.commit()
    return [outcomes[s] for s in universe]
