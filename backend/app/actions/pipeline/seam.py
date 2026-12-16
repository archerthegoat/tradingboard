"""Unified seam overlap, cutover parity, and quarantine commit engine for bars and series."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta

import httpx

from app.actions.pipeline.common import (
    CNBC_CUTOVER_RECENT_DAYS,
    CNBC_CUTOVER_WTI_TOLERANCE,
    FRED_INCREMENTAL_OVERLAP_DAYS,
    HISTORY_START,
    OVERLAP_DAYS,
    QUARANTINE_MESSAGE,
    RATE_SCALE_BREAK_THRESHOLD,
    RATE_SPLICE_TOLERANCE,
    SymbolResult,
    _overlap_mismatch,
    _record_freshness_state,
    _safe_error,
    is_full_history_eligible,
)
from app.data import cnbc, fred, freshness, store
from app.domain.bars import Bar, is_session_complete


def format_quarantine_reason(
    day: str, old_val: float, new_val: float, diff: float, *, is_rate: bool
) -> str:
    diff_txt = f"{diff * 100:.1f}bp" if is_rate else f"{diff:.2%}"
    return f"{QUARANTINE_MESSAGE}（{day} 旧={old_val:.4f} 新={new_val:.4f} 差异={diff_txt}）"


def quarantine_and_fail(
    conn: sqlite3.Connection,
    key: str,
    source: str,
    as_of: str | None,
    reason: str,
    now: datetime,
) -> SymbolResult:
    """Persist fail-closed quarantine state without overwriting existing bars/series."""
    _record_freshness_state(conn, key, source, as_of, "quarantined", reason, now)
    store.bump_generation(conn)
    conn.commit()
    return SymbolResult(key, "failed", 0, reason)


def commit_ok_state(
    conn: sqlite3.Connection,
    key: str,
    source: str,
    as_of: str,
    now: datetime,
) -> None:
    _record_freshness_state(conn, key, source, as_of, "ok", None, now)
    store.bump_generation(conn)
    conn.commit()


def _seam_mismatch_points(
    stored: dict[str, float],
    points: list[tuple[str, float]],
    *,
    is_rate: bool,
    tolerance: float,
) -> tuple[str, float, float, float] | None:
    worst: tuple[str, float, float, float] | None = None
    for day, val in points:
        if day not in stored:
            continue
        else:
            pass
        old = stored[day]
        if not is_rate and not old:
            continue
        else:
            pass
        diff = abs(old - val) if is_rate else abs(old - val) / abs(old)
        if diff > tolerance and (worst is None or diff > worst[3]):
            worst = (day, old, val, diff)
        else:
            pass
    return worst


def _cnbc_cutover_mismatch(
    symbol: str, stored: dict[str, Bar], bars: list[Bar]
) -> tuple[str, float, float, float, bool] | None:
    """Validate recent overlap before cutting over FRED/legacy yields or WTI onto CNBC."""
    is_rate = symbol in cnbc.YIELD_SYMBOLS
    tol = RATE_SCALE_BREAK_THRESHOLD if is_rate else CNBC_CUTOVER_WTI_TOLERANCE
    stored_max = max(stored)
    recent_floor = (
        date.fromisoformat(stored_max) - timedelta(days=CNBC_CUTOVER_RECENT_DAYS)
    ).isoformat()
    shared = [b for b in bars if b.date in stored]
    recent = [b for b in shared if b.date >= recent_floor]
    sample = recent if recent else shared[-5:]
    mismatch = _seam_mismatch_points(
        {d: b.close for d, b in stored.items()},
        [(b.date, b.close) for b in sample],
        is_rate=is_rate,
        tolerance=tol,
    )
    if mismatch is None:
        return None
    else:
        return mismatch[0], mismatch[1], mismatch[2], mismatch[3], is_rate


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
        if not candidate or not any(b.date in stored for b in candidate):
            return None
        else:
            pass
        mismatch = _overlap_mismatch(symbol, stored, candidate)
        if mismatch is not None:
            day, old_c, new_c, diff = mismatch
            reason = format_quarantine_reason(day, old_c, new_c, diff, is_rate=False)
            return quarantine_and_fail(conn, symbol, source_name, stored_max, reason, now)
        else:
            pass
        new_only = [b for b in candidate if b.date not in stored]
        if not new_only:
            if stored_max < expected_session:
                return None
            else:
                if force:
                    commit_ok_state(conn, symbol, source_name, stored_max, now)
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
        if is_full_history_eligible(source_name, bars[0].date):
            store.mark_full_history(conn, symbol, fetched_at)
        else:
            pass
        latest_day = bars[-1].date
        new_bars = len(bars)

    commit_ok_state(conn, symbol, source_name, latest_day, now)
    return SymbolResult(symbol, "updated" if new_bars > 0 else "unchanged", new_bars)


def _refresh_fred_macro_bar(
    conn: sqlite3.Connection,
    fred_http: httpx.Client,
    symbol: str,
    now: datetime,
    fetched_at: str,
    *,
    force: bool,
) -> SymbolResult:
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

    commit_ok_state(conn, symbol, "fred", latest_day, now)
    new_bars = sum(1 for b in bars if b.date not in stored)
    if full_cutover and stored:
        return SymbolResult(symbol, "revised", new_bars, "FRED 官方口径整段切换")
    else:
        return SymbolResult(symbol, "updated" if new_bars > 0 else "unchanged", new_bars)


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
    """Refresh CNBC T+0 yields (`US3M`/`US10Y`/`US30Y`) or futures (`WTI`)."""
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
            reason = format_quarantine_reason(
                day, old_c, new_c, diff, is_rate=symbol in cnbc.YIELD_SYMBOLS
            )
            return quarantine_and_fail(conn, symbol, "cnbc", stored_max, reason, now)
        else:
            pass
        new_only = [b for b in candidate if b.date not in stored]
        if not new_only:
            if force:
                commit_ok_state(conn, symbol, "cnbc", stored_max, now)
            else:
                pass
            return SymbolResult(symbol, "unchanged", 0)
        else:
            pass
        store.upsert_bars(conn, symbol, new_only, "cnbc", fetched_at)
        commit_ok_state(conn, symbol, "cnbc", max(stored_max, new_only[-1].date), now)
        return SymbolResult(symbol, "updated", len(new_only))
    else:
        pass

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
            reason = format_quarantine_reason(day, old_c, new_c, diff, is_rate=is_rate)
            return quarantine_and_fail(conn, symbol, "cnbc", stored_max, reason, now)
        else:
            pass
        store.replace_bars_from(conn, symbol, bars[0].date, bars, "cnbc", fetched_at)
        new_bars = sum(1 for b in bars if b.date not in stored)
        commit_ok_state(conn, symbol, "cnbc", bars[-1].date, now)
        return SymbolResult(symbol, "revised", new_bars, "CNBC 日线口径切换")
    else:
        store.upsert_bars(conn, symbol, bars, "cnbc", fetched_at)
        if is_full_history_eligible("cnbc", bars[0].date):
            store.mark_full_history(conn, symbol, fetched_at)
        else:
            pass
        commit_ok_state(conn, symbol, "cnbc", bars[-1].date, now)
        return SymbolResult(symbol, "updated", len(bars))


def _refresh_cnbc_us2y_series(
    conn: sqlite3.Connection,
    fred_http: httpx.Client | None,
    cnbc_http: httpx.Client,
    now: datetime,
    *,
    force: bool = False,
) -> SymbolResult | None:
    """Refresh `US2Y` in `series_points` via CNBC T+0 with cutover parity & steady-state seam."""
    key = "US2Y"
    fetched_at = now.isoformat(timespec="seconds")
    expected_session = freshness.latest_us_session(now)
    stored = dict(store.get_series(conn, key))
    stored_source = store.series_as_of_map(conn, [key]).get(key, (None, None))[1]

    if not force and stored and stored_source == "cnbc" and max(stored) >= expected_session:
        return SymbolResult(key, "unchanged", 0)
    else:
        pass

    try:
        raw_bars = cnbc.fetch_daily_bars(cnbc_http, key)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        if stored_source == "cnbc":
            return SymbolResult(key, "failed", 0, f"CNBC 拉取失败，保留旧数据：{_safe_error(exc)}")
        else:
            return None

    points = [(b.date, b.close) for b in raw_bars if is_session_complete(b.date, now)]
    if not points:
        if stored_source == "cnbc":
            return SymbolResult(key, "failed", 0, "CNBC 未返回有效收盘数据，保留旧数据")
        else:
            return None
    else:
        pass

    if stored and stored_source == "cnbc":
        stored_max = max(stored)
        seam_start = (date.fromisoformat(stored_max) - timedelta(days=OVERLAP_DAYS)).isoformat()
        candidate = [(d, v) for d, v in points if d >= seam_start]
        if not candidate or not any(d in stored for d, _ in candidate):
            return SymbolResult(key, "failed", 0, "CNBC 收益率与本地无重叠或滞后，保留旧数据")
        else:
            pass
        worst = _seam_mismatch_points(
            stored, candidate, is_rate=True, tolerance=RATE_SPLICE_TOLERANCE
        )
        if worst is not None:
            reason = format_quarantine_reason(*worst, is_rate=True)
            return quarantine_and_fail(conn, key, "cnbc", stored_max, reason, now)
        else:
            pass
        new_only = [(d, v) for d, v in candidate if d not in stored]
        if not new_only:
            if force:
                commit_ok_state(conn, key, "cnbc", stored_max, now)
            else:
                pass
            return SymbolResult(key, "unchanged", 0)
        else:
            pass
        store.upsert_series(conn, key, new_only, "cnbc", fetched_at)
        commit_ok_state(conn, key, "cnbc", max(stored_max, new_only[-1][0]), now)
        return SymbolResult(key, "updated", len(new_only))
    else:
        pass

    preseeded_fred_new = 0
    if not stored and fred_http is not None:
        try:
            fred_pts = fred.fetch_series(fred_http, fred.SERIES[key], fred.SPECS[key].history_start)
        except (httpx.HTTPError, ValueError, KeyError):
            fred_pts = []
        if fred_pts:
            store.upsert_series(conn, key, fred_pts, "fred", fetched_at)
            store.bump_generation(conn)
            conn.commit()
            preseeded_fred_new = len(fred_pts)
            stored = dict(store.get_series(conn, key))
        else:
            pass
    else:
        pass

    if stored:
        stored_max = max(stored)
        shared = [(d, v) for d, v in points if d in stored]
        if not shared or points[-1][0] < stored_max:
            if preseeded_fred_new > 0:
                return SymbolResult(key, "updated", preseeded_fred_new)
            else:
                return None
        else:
            pass
        recent_floor = (
            date.fromisoformat(stored_max) - timedelta(days=CNBC_CUTOVER_RECENT_DAYS)
        ).isoformat()
        recent = [(d, v) for d, v in shared if d >= recent_floor]
        sample = recent if recent else shared[-5:]
        worst_cut = _seam_mismatch_points(
            stored, sample, is_rate=True, tolerance=RATE_SCALE_BREAK_THRESHOLD
        )
        if worst_cut is not None:
            reason = format_quarantine_reason(*worst_cut, is_rate=True)
            return quarantine_and_fail(conn, key, "cnbc", stored_max, reason, now)
        else:
            pass
        store.replace_series_from(conn, key, points[0][0], points, "cnbc", fetched_at)
        new_cnt = sum(1 for d, _ in points if d not in stored)
        commit_ok_state(conn, key, "cnbc", points[-1][0], now)
        return SymbolResult(key, "revised", new_cnt, "CNBC 日线口径切换")
    else:
        store.upsert_series(conn, key, points, "cnbc", fetched_at)
        commit_ok_state(conn, key, "cnbc", points[-1][0], now)
        return SymbolResult(key, "updated", len(points))
