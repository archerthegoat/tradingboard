"""Bring stored data up to the latest completed session: FMP daily bars and ETF holdings, FRED
series, Longbridge capital distribution."""

import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from collections.abc import Set as AbstractSet
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.actions import massive_refresh
from app.actions.watchlist import SYMBOL as WATCHLIST_SYMBOL_RE
from app.actions.watchlist import tracked_symbols
from app.data import (
    cboe,
    cftc,
    cnbc,
    edgar,
    fmp,
    fred,
    freshness,
    holdings_free,
    longbridge,
    massive,
    nasdaq,
    shiller,
    store,
    yahoo,
)
from app.deps import (
    Cboe,
    Cftc,
    Cnbc,
    Conn,
    EdgarOptional,
    FmpOptional,
    Fred,
    MassiveOptional,
    Nasdaq,
    Now,
    Shiller,
    Yahoo,
    require_write_token,
)
from app.domain import edgar_facts
from app.domain.bars import NEW_YORK, Bar, is_session_complete
from app.domain.calendar import expected_obs_date
from app.domain.momentum import build_universe
from app.screens import memo
from app.universe import (
    BASKET_MEMBERS,
    CORE_INDEX_FLOW_ETFS,
    INDUSTRY_PROXY_MEMBERS,
    NON_STOCK_UNIVERSE,
    SECTOR_ETFS,
    TRACKED,
)

RETRY_DELAY = 2.0
logger = logging.getLogger(__name__)
HISTORY_START = "2010-01-01"
# Stored history starting later than this is treated as short and backfilled from HISTORY_START.
SHORT_HISTORY_AFTER = "2010-01-31"
# Indices/rates/FX/commodities have no stock splits; preserve pre-2010 bars via replace_bars_from.
_NON_SPLIT_BAR_SYMBOLS = frozenset(
    {
        "SPX",
        "NDX",
        "DJI",
        "RUT",
        "VIX",
        *yahoo.MACRO_BAR_SYMBOLS,
    }
)
OVERLAP_DAYS = 7
REVISION_TOLERANCE = 0.001
PRICE_SPLICE_TOLERANCE = 0.003
RATE_SPLICE_TOLERANCE = 0.02
SPLIT_RATIO_TOLERANCE = 0.01
SCALE_BREAK_THRESHOLD = 0.08
RATE_SCALE_BREAK_THRESHOLD = 0.15
HOLDINGS_MAX_AGE = timedelta(days=7)
# Weekly Saturday timer has systemd coalescing jitter (up to ~1 min) plus manual weekend runs;
# a 5-day cooldown avoids skipping every other week while still guarding same-weekend retries.
WEEKLY_HOLDINGS_MAX_AGE = timedelta(days=5)
FLOW_WORKERS = 2
FLOW_RETRY_DELAY = 3.0
FLOW_MAX_RETRIES = 2
DAILY_FLOW_MAX = 250
SSGA_FLOW_TOP_N = 10
DAILY_WORKERS = 1
SPX_MIN_STORED_BARS = 260
SPX_BACKFILL_CALENDAR_DAYS = 450
SPX_COMMIT_EVERY = 10
SPX_DEFAULT_BACKFILL_LIMIT = 25
SPX_LB_REQUEST_DELAY = 0.25
SPX_LB_MAX_CONSECUTIVE_FAILURES = 5
SPX_BULK_MAX_DAYS = 5
SPX_BULK_SPLIT_JUMP = 0.40
SPX_DEFERRED_MESSAGE = "延后至下一批续传"
SPX_LB_BREAKER_MESSAGE = "长桥连续失败已熔断（保留已落盘进度，可稍后断点续传）"
YAHOO_BREAKER_MESSAGE = "Yahoo 连续限流已熔断（保留已落盘进度，将由补拉任务续传）"
QUARANTINE_MESSAGE = "未解释的价格尺度断点，已隔离并保留旧数据"
LB_BUDGET_EXHAUSTED_MESSAGE = "长桥 30 日去重额度已达上限（120），跳过回退并保留旧数据"
SPX_MEMBERS = Path(__file__).resolve().parents[1] / "data" / "spx_members.json"
LONGBRIDGE_FALLBACK_STATUSES = frozenset({402, 404, 429})
FMP_QUOTA_STATUSES = frozenset({402, 429})
FMP_BULK_UNAVAILABLE_STATUSES = frozenset({402, 403, 404, 429})
LONGBRIDGE_AUTH_HINT = (
    f"longbridge_auth_required: 长桥登录已过期，请执行 {longbridge.AUTH_LOGIN_COMMAND}"
)
API_KEY_PARAM = re.compile(r"(apikey=)[^&\s'\"]+", re.IGNORECASE)
BEARER_TOKEN_PARAM = re.compile(r"(Bearer\s+)\S+", re.IGNORECASE)


def _safe_error(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    else:
        masked = API_KEY_PARAM.sub(r"\1***", str(exc))
        return BEARER_TOKEN_PARAM.sub(r"\1***", masked)


Status = Literal["updated", "unchanged", "revised", "failed"]
DailySource = Literal["massive", "yahoo", "auto", "longbridge", "fmp"]


@dataclass(frozen=True)
class SymbolResult:
    symbol: str
    status: Status
    new_bars: int
    message: str | None = None
    fmp_quota_limited: bool = False
    non_blocking: bool = False


def has_blocking_failure(results: list[SymbolResult]) -> bool:
    """True when any failure is not FMP quota degradation or non-blocking proprietary gap."""
    return any(
        r.status == "failed" and not r.fmp_quota_limited and not r.non_blocking for r in results
    )


def _complete(bars: list[Bar], now: datetime) -> list[Bar]:
    return [bar for bar in bars if is_session_complete(bar.date, now)]


def _scale_break(stored: dict[str, Bar], bars: list[Bar]) -> bool:
    overlap = [
        (stored[bar.date].close, bar.close)
        for bar in bars
        if bar.date in stored and stored[bar.date].close
    ]
    if overlap:
        worst = max(abs(old - new) / abs(old) for old, new in overlap)
        return worst > 0.08
    else:
        return False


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
    """FMP first; fall back to Longbridge on quota/404 or empty bars for matching listings.

    Returns (bars, source, hit_rate_limit). When `skip_fmp` is True and Longbridge supports the
    symbol, bypasses FMP directly so a rate-limited batch avoids hundreds of wasted 429 requests.
    """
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


def _revised(stored: dict[str, Bar], fetched: list[Bar]) -> bool:
    return any(
        abs(stored[b.date].close - b.close) > REVISION_TOLERANCE * abs(stored[b.date].close)
        for b in fetched
        if b.date in stored
    )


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
    full = not stored or (
        min(stored) > SHORT_HISTORY_AFTER and store.full_history_at(conn, symbol) is None
    )
    full_start = (
        min(min(stored), HISTORY_START)
        if stored and symbol not in _NON_SPLIT_BAR_SYMBOLS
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
        if source == "fmp":
            return SymbolResult(symbol, "failed", 0, "FMP 没有返回该代码的数据"), hit_429
        else:
            return (
                SymbolResult(
                    symbol,
                    "failed",
                    0,
                    "长桥未返回日线数据（命令失败、连接受限或无可用行情）",
                ),
                hit_429,
            )
    else:
        pass
    status: Status = "updated"
    if source == "fmp" and not full and _revised(stored, bars):
        retry_start = (
            min(min(stored), HISTORY_START)
            if stored and symbol not in _NON_SPLIT_BAR_SYMBOLS
            else HISTORY_START
        )
        bars, source, hit_429_retry = _load_daily(
            http, symbol, retry_start, today, now, fmp_limiter=fmp_limiter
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
    if bars and (full or status == "revised"):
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
    """One retry after a dropped connection or timeout; HTTP error responses are not retried."""
    try:
        return _refresh_one(conn, http, symbol, now, skip_fmp=skip_fmp, fmp_limiter=fmp_limiter)
    except httpx.TransportError:
        conn.rollback()
        time.sleep(RETRY_DELAY)
        return _refresh_one(conn, http, symbol, now, skip_fmp=skip_fmp, fmp_limiter=fmp_limiter)


def _freshness_group_for_symbol(symbol: str) -> str:
    if symbol in yahoo.MACRO_BAR_SYMBOLS or symbol in fred.SERIES:
        return "macro"
    else:
        return "bars"


def _record_freshness_state(
    conn: sqlite3.Connection,
    symbol: str,
    source: str,
    as_of: str | None,
    state: str,
    last_error: str | None,
    now: datetime,
) -> None:
    if symbol in freshness.FRED_WEEKLY_KEYS:
        sla = freshness.SLA_FRED_WEEKLY
    elif symbol in fred.SERIES and source != "cnbc":
        sla = freshness.SLA_FRED_DAILY
    else:
        sla = freshness.sla_for_bar_symbol(symbol, source)
    store.upsert_freshness(
        conn,
        dataset_key=symbol,
        dataset_group=_freshness_group_for_symbol(symbol),
        source=source,
        as_of=as_of,
        sla_sessions=sla,
        state=state,
        last_error=last_error,
        updated_at=now.isoformat(timespec="seconds"),
    )


def _overlap_mismatch(
    symbol: str, stored: dict[str, Bar], bars: list[Bar]
) -> tuple[str, float, float, float] | None:
    """Return worst overlapping `(day, old_close, new_close, diff)` exceeding splice tolerance."""
    worst: tuple[str, float, float, float] | None = None
    is_rate = symbol in yahoo.RATE_SYMBOLS
    tol = RATE_SPLICE_TOLERANCE if is_rate else PRICE_SPLICE_TOLERANCE
    for bar in bars:
        if bar.date not in stored:
            continue
        else:
            pass
        old = stored[bar.date].close
        new = bar.close
        if not is_rate and not old:
            continue
        else:
            pass
        diff = abs(old - new) if is_rate else abs(old - new) / abs(old)
        if diff > tol and (worst is None or diff > worst[3]):
            worst = (bar.date, old, new, diff)
        else:
            pass
    return worst


def _split_explains_ratio(
    old_close: float,
    new_close: float,
    splits: list[yahoo.SplitEvent],
    after_day: str,
) -> yahoo.SplitEvent | None:
    """Check if any split event (or cumulative product after `after_day`) matches old/new close."""
    if old_close <= 0 or new_close <= 0 or not splits:
        return None
    else:
        pass
    observed = old_close / new_close
    candidates = [s for s in splits if s.date >= after_day]
    if not candidates:
        return None
    else:
        pass
    for ev in reversed(candidates):
        if abs(observed - ev.ratio) / ev.ratio <= SPLIT_RATIO_TOLERANCE:
            return ev
        else:
            pass
    product = 1.0
    for ev in candidates:
        product *= ev.ratio
    if product > 0 and abs(observed - product) / product <= SPLIT_RATIO_TOLERANCE:
        return candidates[-1]
    else:
        return None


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
    _record_freshness_state(conn, symbol, "longbridge", latest_day, "ok", None, now)
    store.bump_generation(conn)
    conn.commit()
    new_bars = sum(1 for b in lb_bars if b.date not in stored)
    return SymbolResult(symbol, "updated" if new_bars > 0 else "unchanged", new_bars)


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
) -> None:
    """Persist Yahoo cash dividends & coverage in the caller's open transaction.

    Fail-closed: never writes dividends or coverage on invalid/empty results, non-equity/index
    symbols, disjoint incremental windows, or when any ex_date inside `[synced_from, synced_to]`
    lacks a matching stored bar date.
    """
    if symbol in _NON_SPLIT_BAR_SYMBOLS:
        return
    else:
        pass
    if full_replace:
        # Caller already replaced full bar history (e.g. split-heal); always invalidate stale
        # pre-replace dividends first so fail-closed skips never leave mis-scaled dividends behind.
        store.clear_dividends(conn, symbol)
    else:
        pass
    if not valid_result or not completed_bars:
        return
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
        return
    else:
        pass
    div_rows = [(d.ex_date, d.cash_amount) for d in in_window]
    if full_replace:
        store.replace_dividends(conn, symbol, synced_from, synced_to, div_rows, "yahoo", fetched_at)
    else:
        existing = store.get_dividend_coverage(conn, symbol)
        if existing is None:
            return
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


def _validate_dividend_sync_payload(
    symbol: str,
    completed: list[Bar],
    raw_divs: list[yahoo.DividendEvent],
    stored_by_date: dict[str, Bar],
    bar_max: str,
) -> tuple[str, str, list[tuple[str, float]]] | str:
    """Validate Yahoo dividend sync payload against stored bars (fail-closed).

    Returns `(synced_from, synced_to, div_rows)` on success, or an error message string.
    """
    if not any(b.date in stored_by_date for b in completed):
        return "Yahoo 返回日线与本地日线无重叠交易日，拒绝混写分红"
    else:
        pass
    if _overlap_mismatch(symbol, stored_by_date, completed) is not None:
        return "Yahoo 复权基准与本地日线不一致，拒绝混写分红"
    else:
        pass
    synced_from = completed[0].date
    # Never advance synced_to past local bar_max (avoids Yahoo 17:00 ET outrunning Massive EOD).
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
        pass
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
    """Sync split-adjusted cash dividend facts from Yahoo v8 (with optional Massive fallback).

    Always emits `DIV_<SYM>` keys and `non_blocking=True` on failure so cloud `--source massive`
    SLA and `dataset_freshness` bars rows are never affected. Never writes `dividend_coverage`
    on 404/429/empty responses, quarantined symbols, price-scale mismatches, or orphan ex-dates.
    """
    targets = list(dividend_eligible_symbols(conn)) if symbols is None else list(symbols)
    today = now.astimezone(NEW_YORK).date().isoformat()
    fetched_at = now.isoformat(timespec="seconds")
    active_breaker = yahoo.YahooCircuitBreaker() if breaker is None else breaker
    freshness_map = store.list_freshness(conn)
    results: list[SymbolResult] = []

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
            if massive_http is not None and massive.is_stock_symbol(symbol):
                results.append(
                    _sync_dividends_from_massive(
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
                )
            else:
                results.append(
                    SymbolResult(
                        res_key,
                        "failed",
                        0,
                        "未提供 Yahoo/Massive 分红客户端，保留既有覆盖状态",
                        non_blocking=True,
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
            if massive_http is not None and massive.is_stock_symbol(symbol):
                results.append(
                    _sync_dividends_from_massive(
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
                )
            else:
                results.append(
                    SymbolResult(
                        res_key,
                        "failed",
                        0,
                        f"Yahoo 分红拉取失败：{_safe_error(exc)}",
                        non_blocking=True,
                    )
                )
            continue

        completed = _complete(raw_bars, now)
        if not valid_result or not completed:
            if massive_http is not None and massive.is_stock_symbol(symbol):
                results.append(
                    _sync_dividends_from_massive(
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
                )
            else:
                results.append(
                    SymbolResult(
                        res_key,
                        "failed",
                        0,
                        "Yahoo 分红响应为空或 404，保留既有覆盖状态",
                        non_blocking=True,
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
    lb_budget_cap: int = store.LB_BUDGET_CAP,
    allow_longbridge_fallback: bool = True,
    backoff_seconds: tuple[float, ...] | None = None,
) -> tuple[SymbolResult, dict[str, object] | None]:
    """Refresh one symbol via Yahoo v8 (split self-heal, commodity cutover, and quarantine)."""
    stored = {b.date: b for b in store.get_bars(conn, symbol)}
    stored_source = store.last_source(conn, symbol)
    today = now.astimezone(NEW_YORK).date().isoformat()
    fetched_at = now.isoformat(timespec="seconds")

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
        or (min(stored) > SHORT_HISTORY_AFTER and store.full_history_at(conn, symbol) is None)
    )
    full_start = (
        min(min(stored), HISTORY_START)
        if stored and symbol not in _NON_SPLIT_BAR_SYMBOLS
        else HISTORY_START
    )
    start = (
        full_start
        if full
        else (date.fromisoformat(max(stored)) - timedelta(days=OVERLAP_DAYS)).isoformat()
    )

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
        return SymbolResult(symbol, "failed", 0, str(exc)), None
    except (httpx.HTTPError, ValueError) as exc:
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
        return SymbolResult(symbol, "failed", 0, f"Yahoo 拉取失败：{_safe_error(exc)}"), None

    bars = _complete(raw_bars, now)
    if not bars:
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
        return SymbolResult(symbol, "failed", 0, "Yahoo 没有返回有效收盘数据"), None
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
        _record_freshness_state(conn, symbol, "yahoo", bars[-1].date, "ok", None, now)
        store.bump_generation(conn)
        conn.commit()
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
            _record_freshness_state(conn, symbol, "yahoo", full_bars[-1].date, "ok", None, now)
            store.bump_generation(conn)
            conn.commit()
            new_bars = sum(1 for b in full_bars if b.date not in stored)
            msg = f"拆股自愈（ratio={split_ev.ratio:g}）" if split_ev is not None else None
            return SymbolResult(symbol, "revised", new_bars, msg), None
        else:
            diff_text = f"{diff * 100:.1f}bp" if symbol in yahoo.RATE_SYMBOLS else f"{diff:.2%}"
            reason = f"{QUARANTINE_MESSAGE}（{day} 旧={old_c:.4f} 新={new_c:.4f} 差异={diff_text}）"
            _record_freshness_state(conn, symbol, "yahoo", max(stored), "quarantined", reason, now)
            store.bump_generation(conn)
            conn.commit()
            return SymbolResult(symbol, "failed", 0, reason), None
    else:
        pass

    store.upsert_bars(conn, symbol, bars, "yahoo", fetched_at)
    _sync_yahoo_dividends_in_tx(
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
    _record_freshness_state(conn, symbol, "yahoo", latest_day, "ok", None, now)
    store.bump_generation(conn)
    conn.commit()
    new_bars = sum(1 for b in bars if b.date not in stored)
    return SymbolResult(symbol, "updated" if new_bars > 0 else "unchanged", new_bars), None


def _lb_fallback_allowed(conn: sqlite3.Connection) -> set[str]:
    """Core ETFs/tracked/watchlist and custom basket members eligible for budgeted LB fallback."""
    return set(tracked_symbols(conn)) | {
        member for members in BASKET_MEMBERS.values() for member in members
    }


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
            return massive_refresh.refresh_symbols_massive(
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

    results = []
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
                    results.append(SymbolResult(symbol, "failed", 0, YAHOO_BREAKER_MESSAGE))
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
        except httpx.HTTPStatusError as e:
            conn.rollback()
            quota = e.response.status_code in FMP_QUOTA_STATUSES
            if quota:
                skip_fmp = True
            else:
                pass
            message = f"FMP 返回错误（HTTP {e.response.status_code}）"
            no_lb = longbridge.daily_symbol(symbol) is None
            results.append(
                SymbolResult(
                    symbol,
                    "failed",
                    0,
                    message,
                    fmp_quota_limited=quota and no_lb,
                )
            )
        except (httpx.HTTPError, ValueError) as e:
            conn.rollback()
            results.append(
                SymbolResult(symbol, "failed", 0, f"无法从 FMP 取得数据：{_safe_error(e)}")
            )
    return results


def spx_universe_symbols() -> tuple[str, ...]:
    """SPX constituents plus non-SPX tickers from custom tech baskets, in deterministic order."""
    loaded = json.loads(SPX_MEMBERS.read_text()) if SPX_MEMBERS.is_file() else []
    spx = [symbol for symbol in loaded if isinstance(symbol, str)]
    return build_universe(spx, BASKET_MEMBERS)


def _spx_start_day(stored: dict[str, Bar], today: date) -> str:
    if len(stored) >= SPX_MIN_STORED_BARS:
        return (date.fromisoformat(max(stored)) - timedelta(days=OVERLAP_DAYS)).isoformat()
    else:
        return (today - timedelta(days=SPX_BACKFILL_CALENDAR_DAYS)).isoformat()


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
    """Opportunistically batch-update incremental SPX symbols via `/eod-bulk` (1 call per day).

    Returns `(remaining_pending, bulk_outcomes, fmp_rate_limited)`.
    """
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
        latest = max(stored)
        missing = [d for d in spy_dates if d > latest]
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
        if not complete or not candidate_bars:
            remaining.append((sym, start))
            continue
        else:
            pass

        stored = stored_map[sym]
        prev_close = stored[max(stored)].close
        if (
            prev_close > 0
            and abs(candidate_bars[0].close - prev_close) / abs(prev_close) > SPX_BULK_SPLIT_JUMP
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
    """Run paced per-symbol FMP fetches; circuit-break to serial Longbridge on 402/429."""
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
    """Strictly serial 1-worker Longbridge fetch with checkpoint commits and failure breaker."""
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
    """Incrementally refresh the momentum scanner universe (SPX + custom tech baskets).

    Supports Yahoo v8 primary (single-worker paced with split self-healing, quarantine,
    and 429 breaker), legacy FMP `/eod-bulk` + per-symbol loop, and serial Longbridge fallback.
    """
    if backfill_limit is not None and backfill_limit < 0:
        raise ValueError("backfill_limit must be >= 0")
    else:
        pass
    if max_symbols is not None and max_symbols < 0:
        raise ValueError("max_symbols must be >= 0")
    else:
        pass
    _ = workers  # Signature retained for callers; SPX fetches run strictly serially (1 worker).
    step_commit = max(1, commit_every)
    breaker_limit = max(1, max_lb_failures)
    delay = SPX_LB_REQUEST_DELAY if lb_delay is None else max(0.0, lb_delay)

    universe = list(dict.fromkeys(symbols if symbols is not None else spx_universe_symbols()))
    for symbol in universe:
        store.ensure_instrument(conn, symbol, "stock", None)
    conn.commit()

    spy_dates = [b.date for b in store.get_bars(conn, "SPY") if is_session_complete(b.date, now)]
    target_day = spy_dates[-1] if spy_dates else None
    today_dt = now.astimezone(NEW_YORK).date()
    today_str = today_dt.isoformat()
    fetched_at = now.isoformat(timespec="seconds")

    if source == "massive":
        owned_massive = massive.client() if massive_http is None else None
        active_massive = owned_massive if owned_massive is not None else massive_http
        assert active_massive is not None
        try:
            spx_massive_results = massive_refresh.refresh_symbols_massive(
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
        from app.data.baskets import materialize_baskets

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

        from app.data.baskets import materialize_baskets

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

    from app.data.baskets import materialize_baskets

    materialize_baskets(conn, fetched_at)
    store.bump_generation(conn)
    conn.commit()
    return [outcomes[s] for s in universe]


def _apply_spx_bars(
    conn: sqlite3.Connection,
    symbol: str,
    stored: dict[str, Bar],
    bars: list[Bar],
    source: str,
    fetched_at: str,
) -> SymbolResult:
    if not bars:
        if source == "longbridge":
            return SymbolResult(
                symbol,
                "failed",
                0,
                "长桥未返回日线数据（命令失败、连接受限或无可用行情）",
            )
        else:
            return SymbolResult(symbol, "failed", 0, "FMP 没有返回该代码的数据")
    else:
        pass
    if source == "longbridge" and stored and _scale_break(stored, bars):
        return SymbolResult(symbol, "failed", 0, "长桥和已存收盘不是同一尺度")
    else:
        pass
    store.upsert_bars(conn, symbol, bars, source, fetched_at)
    new_bars = sum(1 for b in bars if b.date not in stored)
    return SymbolResult(symbol, "updated" if new_bars > 0 else "unchanged", new_bars)


def _refresh_cnbc_us2y_series(
    conn: sqlite3.Connection,
    fred_http: httpx.Client | None,
    cnbc_http: httpx.Client,
    now: datetime,
    *,
    force: bool = False,
) -> SymbolResult | None:
    """Refresh `US2Y` in `series_points` via CNBC T+0 with cutover parity & steady-state seam.

    Returns `None` only when pre-cutover CNBC fails/empty/zero-overlap/stale so `refresh_series`
    can fall back cleanly to FRED `DGS2`.
    """
    key = "US2Y"
    fetched_at = now.isoformat(timespec="seconds")
    expected_session = freshness.latest_us_session(now)
    stored_list = store.get_series(conn, key)
    stored = dict(stored_list)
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
        worst: tuple[str, float, float, float] | None = None
        for d, v in candidate:
            if d not in stored:
                continue
            else:
                pass
            diff = abs(stored[d] - v)
            if diff > RATE_SPLICE_TOLERANCE and (worst is None or diff > worst[3]):
                worst = (d, stored[d], v, diff)
            else:
                pass
        if worst is not None:
            day, old_v, new_v, diff = worst
            reason = (
                f"{QUARANTINE_MESSAGE}（{day} 旧={old_v:.4f} 新={new_v:.4f} "
                f"差异={diff * 100:.1f}bp）"
            )
            _record_freshness_state(conn, key, "cnbc", stored_max, "quarantined", reason, now)
            store.bump_generation(conn)
            conn.commit()
            return SymbolResult(key, "failed", 0, reason)
        else:
            pass
        new_only = [(d, v) for d, v in candidate if d not in stored]
        if not new_only:
            if force:
                _record_freshness_state(conn, key, "cnbc", stored_max, "ok", None, now)
                store.bump_generation(conn)
                conn.commit()
            else:
                pass
            return SymbolResult(key, "unchanged", 0)
        else:
            pass
        store.upsert_series(conn, key, new_only, "cnbc", fetched_at)
        _record_freshness_state(
            conn, key, "cnbc", max(stored_max, new_only[-1][0]), "ok", None, now
        )
        store.bump_generation(conn)
        conn.commit()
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
        recent_floor = (date.fromisoformat(stored_max) - timedelta(days=14)).isoformat()
        recent = [(d, v) for d, v in shared if d >= recent_floor]
        sample = recent if recent else shared[-5:]
        worst_cut: tuple[str, float, float, float] | None = None
        for d, v in sample:
            diff = abs(stored[d] - v)
            if diff > RATE_SCALE_BREAK_THRESHOLD and (worst_cut is None or diff > worst_cut[3]):
                worst_cut = (d, stored[d], v, diff)
            else:
                pass
        if worst_cut is not None:
            day, old_v, new_v, diff = worst_cut
            reason = (
                f"{QUARANTINE_MESSAGE}（{day} 旧={old_v:.4f} 新={new_v:.4f} "
                f"差异={diff * 100:.1f}bp）"
            )
            _record_freshness_state(conn, key, "cnbc", stored_max, "quarantined", reason, now)
            store.bump_generation(conn)
            conn.commit()
            return SymbolResult(key, "failed", 0, reason)
        else:
            pass
        store.replace_series_from(conn, key, points[0][0], points, "cnbc", fetched_at)
        new_cnt = sum(1 for d, _ in points if d not in stored)
        _record_freshness_state(conn, key, "cnbc", points[-1][0], "ok", None, now)
        store.bump_generation(conn)
        conn.commit()
        return SymbolResult(key, "revised", new_cnt, "CNBC 日线口径切换")
    else:
        store.upsert_series(conn, key, points, "cnbc", fetched_at)
        _record_freshness_state(conn, key, "cnbc", points[-1][0], "ok", None, now)
        store.bump_generation(conn)
        conn.commit()
        return SymbolResult(key, "updated", len(points))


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
) -> list[SymbolResult]:
    """FRED series (per-spec backfill/overlap/revision policy, append/update-only `upsert_series`)
    + optional CNBC T+0 overlay for US2Y. Never deletes existing `series_points` rows."""
    results = []
    for key, spec in fred.SPECS.items():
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
        if (
            not stored
            or spec.revision_policy == "full_history"
            or (
                spec.discontinued_after is not None
                and not fred.is_discontinued_complete(spec, stored)
            )
        ):
            start = spec.history_start
        else:
            start = (
                date.fromisoformat(stored[-1][0]) - timedelta(days=spec.overlap_days)
            ).isoformat()
        try:
            points = fred.fetch_series(http, spec.fred_id, start, end=spec.discontinued_after)
        except (httpx.HTTPError, ValueError) as e:
            results.append(SymbolResult(key, "failed", 0, f"无法从 FRED 取得数据：{e}"))
            continue
        known = {d for d, _ in stored}
        store.upsert_series(conn, key, points, "fred", now.isoformat(timespec="seconds"))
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
    store.bump_generation(conn)
    conn.commit()
    new_cnt = sum(1 for d, _ in points if d not in known)
    return [SymbolResult(key, "updated" if new_cnt else "unchanged", new_cnt)]


def refresh_cboe(conn: sqlite3.Connection, http: httpx.Client, now: datetime) -> list[SymbolResult]:
    """CBOE official free daily index CSVs (VIX9D/VIX/VIX3M/VIX6M/VXN/SKEW).

    Only completed New York sessions are stored; a failed fetch leaves prior rows untouched.
    """
    results = []
    fetched_at = now.isoformat(timespec="seconds")
    for key in cboe.SERIES:
        stored = store.get_series(conn, key)
        try:
            raw_points = cboe.fetch_series(http, key)
        except (httpx.HTTPError, ValueError) as e:
            results.append(SymbolResult(key, "failed", 0, f"无法从 CBOE 取得数据：{e}"))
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


def refresh_holdings(
    conn: sqlite3.Connection, http: httpx.Client | None, etfs: list[str], now: datetime
) -> list[SymbolResult]:
    """Top holdings, at most once a week per ETF; US-listed holdings are registered as stocks."""
    if http is None:
        return []
    else:
        pass
    results = []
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
        except httpx.HTTPStatusError as e:
            quota = e.response.status_code in FMP_QUOTA_STATUSES
            if quota:
                quota_blocked = True
            else:
                pass
            results.append(
                SymbolResult(
                    etf,
                    "failed",
                    0,
                    f"无法从 FMP 取得持仓：{_safe_error(e)}",
                    fmp_quota_limited=quota,
                )
            )
            continue
        except (httpx.HTTPError, ValueError) as e:
            results.append(SymbolResult(etf, "failed", 0, f"无法从 FMP 取得持仓：{_safe_error(e)}"))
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


def refresh_fundamentals(
    conn: sqlite3.Connection,
    http: httpx.Client | None,
    symbols: list[str],
    now: datetime,
    *,
    force: bool = False,
) -> list[SymbolResult]:
    """Statements, profile and consensus estimates for valuation, at most once a week per symbol;
    a symbol is saved only when every kind was fetched, and consensus rows are archived in
    `estimate_snapshots` for 30/90-day revision tracking. FMP 402/429 trips a circuit breaker."""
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
    results = []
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
        except httpx.HTTPStatusError as e:
            quota = e.response.status_code in FMP_QUOTA_STATUSES
            if quota:
                quota_blocked = True
            else:
                pass
            results.append(
                SymbolResult(
                    symbol,
                    "failed",
                    0,
                    f"无法从 FMP 取得财报：{_safe_error(e)}",
                    fmp_quota_limited=quota,
                )
            )
            continue
        except (httpx.HTTPError, ValueError) as e:
            results.append(
                SymbolResult(symbol, "failed", 0, f"无法从 FMP 取得财报：{_safe_error(e)}")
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


def daily_bar_symbols(conn: sqlite3.Connection) -> list[str]:
    """Daily bar scope: fixed indices/sectors/macro plus active watchlist (excludes SPX bulk)."""
    return tracked_symbols(conn)


def _eligible_flow_symbol(raw: str) -> str | None:
    """Normalize a US flow symbol (`BRK.B` -> `BRK-B`) or return None when non-US/excluded."""
    cleaned = raw.strip().upper()
    if (
        not cleaned
        or cleaned in holdings_free._SKIP_TICKERS
        or cleaned in BASKET_MEMBERS
        or cleaned in longbridge.INDEX_SYMBOL
        or cleaned in longbridge.NO_DAILY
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
    ):
        return None
    else:
        return canon


def daily_flow_plan(
    conn: sqlite3.Connection,
    *,
    max_symbols: int = DAILY_FLOW_MAX,
    ssga_top_n: int = SSGA_FLOW_TOP_N,
) -> tuple[list[str], frozenset[str]]:
    """Tiered daily Longbridge flow plan returning `(ordered_symbols, non_blocking_tail_set)`.

    Priority order:
    - Core tier (blocking, never truncated): `CORE_INDEX_FLOW_ETFS`, `SECTOR_ETFS`, active
      watchlist (`stock`/`etf`).
    - Tail tier (best-effort `non_blocking=True` on non-auth failures, capped at `max_symbols`):
      custom basket members (`BASKET_MEMBERS`), industry proxy members (`INDUSTRY_PROXY_MEMBERS`),
      and top-`ssga_top_n` US holdings per `holdings_free.SSGA_ETFS`.
    """
    ordered: list[str] = []
    seen: set[str] = set()
    active = [
        row["symbol"] for row in store.watchlist_rows(conn) if row["kind"] in {"stock", "etf"}
    ]
    for raw in [*CORE_INDEX_FLOW_ETFS, *SECTOR_ETFS, *active]:
        canon = _eligible_flow_symbol(raw)
        if canon is not None and canon not in seen:
            seen.add(canon)
            ordered.append(canon)
        else:
            pass

    tail_candidates: list[str] = []
    for members in BASKET_MEMBERS.values():
        tail_candidates.extend(members)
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
    """Daily Longbridge flow scope: core ETFs/watchlist + capped basket/proxy/SSGA top-10 tail."""
    ordered, _ = daily_flow_plan(conn, max_symbols=max_symbols, ssga_top_n=ssga_top_n)
    return ordered


def holding_stocks(conn: sqlite3.Connection, exclude: list[str]) -> list[str]:
    """US-listed holdings that are not already refreshed with the lists and tracked set."""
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
    """Latest-session capital distribution. Runs low-concurrency CLI workers with backoff on
    Longbridge WebSocket connection limits, skipping symbols already stored for SPY's latest day."""
    spy_latest = store.last_closes(conn, "SPY", 1)
    already_have = (
        store.flow_symbols_on_date(conn, spy_latest[0][0]) if skip_fresh and spy_latest else set()
    )
    # Canonicalize `.`/`-` and deduplicate preserving caller priority; skip baskets/indices/non-US.
    ordered: list[str] = []
    seen: set[str] = set()
    for sym in symbols:
        canon = _eligible_flow_symbol(sym)
        if canon is not None and canon not in seen:
            seen.add(canon)
            ordered.append(canon)
        else:
            pass
    non_blocking_canon: set[str] = set()
    for sym in non_blocking_symbols:
        canon = _eligible_flow_symbol(sym)
        if canon is not None:
            non_blocking_canon.add(canon)
        else:
            pass

    pending = [s for s in ordered if s not in already_have]
    outcomes: dict[str, SymbolResult] = {
        s: SymbolResult(s, "unchanged", 0) for s in ordered if s in already_have
    }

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
                    time.sleep(FLOW_RETRY_DELAY * attempt)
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


FUTURES = tuple(cftc.CONTRACTS)
COT_LOOKBACK_DAYS = 365 * 4
COT_OVERLAP_DAYS = 35


def refresh_cftc(conn: sqlite3.Connection, http: httpx.Client, now: datetime) -> list[SymbolResult]:
    """Official CFTC weekly non-commercial futures COT (ES/NQ/GC/ZN/DX, no API key).

    Initial pull fetches 4 years; subsequent runs pull a 35-day overlap from the latest stored
    report date. Failed fetches leave prior rows intact.
    """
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
        except (httpx.HTTPError, ValueError) as e:
            results.append(SymbolResult(f"COT_{symbol}", "failed", 0, f"无法从 CFTC 取得持仓：{e}"))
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


def refresh_positioning(
    conn: sqlite3.Connection,
    http: httpx.Client,
    now: datetime,
    cftc_http: httpx.Client | None = None,
) -> None:
    """Weekly futures reports (official CFTC) and stock filings. Failures leave previous rows."""
    fetched_at = now.isoformat(timespec="seconds")
    if cftc_http is not None:
        refresh_cftc(conn, cftc_http, now)
    else:
        with cftc.client() as owned_cftc:
            refresh_cftc(conn, owned_cftc, now)
    for symbol in store.watchlist_stocks(conn):
        _pull_holders(conn, http, symbol, now, fetched_at)
        _keep(lambda symbol=symbol: _insiders(conn, http, symbol, fetched_at))
    store.bump_generation(conn)
    conn.commit()


def _pull_holders(conn, http, symbol: str, now: datetime, fetched_at: str) -> None:
    quarters = _recent_quarters(now.date())
    if quarters and store.latest_holder_quarter(conn, symbol) == quarters[-1].isoformat():
        return
    else:
        pass

    def pull() -> None:
        for quarter in quarters:
            summary = fmp.fetch_holder_summary(http, symbol, quarter.year, (quarter.month + 2) // 3)
            if summary is not None:
                store.upsert_holder(
                    conn, symbol, summary.quarter, summary.shares, summary.holders, fetched_at
                )
            else:
                pass

    _keep(pull)


def _recent_quarters(today: date) -> list[date]:
    ends = [
        date(year, month, day)
        for year in range(today.year - 1, today.year + 1)
        for month, day in ((3, 31), (6, 30), (9, 30), (12, 31))
    ]
    return [day for day in ends if day <= today][-3:]


def _insiders(conn, http, symbol: str, fetched_at: str) -> None:
    store.upsert_insiders(conn, symbol, fmp.fetch_insiders(http, symbol), fetched_at)


def refresh_earnings(conn: sqlite3.Connection, http: httpx.Client, now: datetime) -> None:
    """The next three weeks of announcement dates via FMP. A failed fetch keeps previous rows."""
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
    """Unofficial Nasdaq public earnings calendar (21-day weekday window, zero API key).

    Non-blocking: a failed or empty fetch preserves prior `earnings_calendar` rows untouched.
    """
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


WEEKLY_HOLDINGS_ETFS: tuple[str, ...] = tuple(
    dict.fromkeys([*SECTOR_ETFS, *holdings_free.SUPPORTED_ETFS])
)


def refresh_holdings_free(
    conn: sqlite3.Connection,
    http: httpx.Client,
    etfs: list[str] | tuple[str, ...],
    now: datetime,
    *,
    force: bool = False,
) -> list[SymbolResult]:
    """Refresh top-15 ETF holdings directly from free issuer files (SSGA daily .xlsx).

    Unsupported issuers without a direct unauthenticated file (iShares, VanEck, First Trust,
    Global X, Invesco) are honestly labeled `暂无免费持仓源` with zero paid-API fallback.
    """
    results: list[SymbolResult] = []
    fetched_at = now.isoformat(timespec="seconds")
    today_iso = now.astimezone(NEW_YORK).date().isoformat()
    for raw_etf in etfs:
        etf = raw_etf.strip().upper()
        if holdings_free.issuer_source(etf) is None:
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
        try:
            src, holdings = holdings_free.fetch_holdings(http, etf, fallback_as_of=today_iso)
        except (httpx.HTTPError, ValueError, KeyError, OSError) as exc:
            results.append(
                SymbolResult(
                    f"HOLDINGS_{etf}",
                    "failed",
                    0,
                    f"无法从发行方取得持仓（保留旧持仓）：{_safe_error(exc)}",
                )
            )
            continue
        if not holdings:
            results.append(
                SymbolResult(f"HOLDINGS_{etf}", "failed", 0, "发行方持仓文件未解析出有效持仓")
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
    return results


NON_SEC_BASKET_SYMBOLS: frozenset[str] = frozenset({"SKHY"})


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
    """Refresh SEC EDGAR US-GAAP facts (submissions-gated) and optional Yahoo `earningsTrend`.

    Zero FMP calls. Downloads `companyfacts` ONLY when `submissions` reports a newer
    10-Q/10-K accession than `facts_synced_accn` (or when `force=True`). Opt-in Yahoo
    `earningsTrend` (`TB_ENABLE_YAHOO_ESTIMATES=1`, default OFF) writes strictly to
    `estimate_snapshots(source='yahoo')` and never touches `financial_facts`.
    """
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

            if sub.is_ifrs_20f:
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
                        f"SEC {form_tag}（IFRS/MJDS）暂不支持自动解析",
                    )
                )
                continue
            else:
                pass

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
                    is_ifrs_20f=False,
                    checked_at=fetched_at,
                )
                conn.commit()
            else:
                if cik in facts_payload_cache:
                    raw_facts = [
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
                        for f in facts_payload_cache[cik]
                    ]
                else:
                    try:
                        raw_facts = edgar.fetch_company_facts(
                            edgar_http, sym, cik, limiter=edgar_limiter
                        )
                    except (httpx.HTTPError, ValueError) as exc:
                        # Record submissions metadata so freshness ledger sees the unsynced filing!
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
                            is_ifrs_20f=False,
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
                    is_ifrs_20f=False,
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

            # Opt-in unofficial Yahoo `earningsTrend`: strictly isolated into `estimate_snapshots`.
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

            results.append(
                SymbolResult(f"FUND_{sym}", facts_status, facts_written, facts_msg + est_note)
            )
    finally:
        if owned_yahoo is not None:
            owned_yahoo.close()
        else:
            pass

    return results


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


def refresh_weekly(
    conn: sqlite3.Connection,
    holdings_http: httpx.Client | None,
    cftc_http: httpx.Client | None,
    edgar_http: httpx.Client | None,
    now: datetime,
    *,
    force: bool = False,
    edgar_limiter: edgar.EdgarRateLimiter | None = None,
    yahoo_http: httpx.Client | None = None,
    yahoo_limiter: yahoo.YahooRateLimiter | None = None,
    edgar_symbols: list[str] | tuple[str, ...] | None = None,
    holdings_etfs: list[str] | tuple[str, ...] | None = None,
    enable_yahoo_estimates: bool | None = None,
    shiller_http: httpx.Client | None = None,
    dividend_symbols: list[str] | tuple[str, ...] | None = None,
    massive_http: httpx.Client | None = None,
    massive_stock_limiter: massive.MassiveRateLimiter | None = None,
) -> list[SymbolResult]:
    """Saturday weekly job: CFTC COT + Shiller CAPE + dividends + ETF holdings + SEC EDGAR."""
    results: list[SymbolResult] = []
    if cftc_http is not None:
        results += refresh_cftc(conn, cftc_http, now)
    else:
        pass
    if shiller_http is not None:
        results += refresh_shiller(conn, shiller_http, now, force=force)
    else:
        pass
    div_results: list[SymbolResult] = []
    if yahoo_http is not None or massive_http is not None:
        div_results = refresh_dividends(
            conn,
            yahoo_http,
            dividend_symbols,
            now,
            force=force,
            limiter=yahoo_limiter,
            massive_http=massive_http,
            massive_stock_limiter=massive_stock_limiter,
        )
    else:
        pass
    if holdings_http is not None:
        etfs = WEEKLY_HOLDINGS_ETFS if holdings_etfs is None else holdings_etfs
        results += refresh_holdings_free(conn, holdings_http, etfs, now, force=force)
    else:
        pass
    if edgar_http is not None:
        watch = store.watchlist_stocks(conn)
        if edgar_symbols is None:
            sweep = [
                sym
                for sym in dict.fromkeys([*watch, *spx_universe_symbols()])
                if sym not in NON_SEC_BASKET_SYMBOLS
            ]
            allow_skip_cik = True
        else:
            sweep = list(edgar_symbols)
            allow_skip_cik = False
        results += refresh_fundamentals_edgar(
            conn,
            edgar_http,
            sweep,
            now,
            force=force,
            edgar_limiter=edgar_limiter,
            yahoo_http=yahoo_http,
            yahoo_limiter=yahoo_limiter,
            enable_yahoo_estimates=enable_yahoo_estimates,
            skip_missing_cik=allow_skip_cik,
            strict_cik_symbols=set(watch),
        )
    else:
        pass
    freshness.record_fetch_errors(conn, results, now)
    snap = freshness.evaluate_freshness(conn, now, include_spx=False)
    freshness.persist_freshness(conn, snap, now)
    store.bump_generation(conn)
    conn.commit()
    return results + div_results


def _keep(pull: Callable[[], None]) -> None:
    try:
        pull()
    except (httpx.HTTPError, ValueError, KeyError):
        return


def refresh_catchup(
    conn: sqlite3.Connection,
    yahoo_http: httpx.Client | None,
    fred_http: httpx.Client | None,
    cboe_http: httpx.Client | None,
    cftc_http: httpx.Client | None,
    now: datetime,
    *,
    force: bool = False,
    source: DailySource = "yahoo",
    massive_http: httpx.Client | None = None,
    cnbc_http: httpx.Client | None = None,
    massive_stock_limiter: massive.MassiveRateLimiter | None = None,
    massive_fx_limiter: massive.MassiveRateLimiter | None = None,
    yahoo_limiter: yahoo.YahooRateLimiter | None = None,
    yahoo_breaker: yahoo.YahooCircuitBreaker | None = None,
    lb_budget_cap: int = store.LB_BUDGET_CAP,
    shiller_http: httpx.Client | None = None,
    edgar_http: httpx.Client | None = None,
    edgar_limiter: edgar.EdgarRateLimiter | None = None,
) -> list[SymbolResult]:
    """Idempotently refresh ONLY lagging or out-of-SLA datasets (typically 0-20 requests)."""
    from app.data.baskets import materialize_baskets

    snap = freshness.evaluate_freshness(conn, now)
    expected = snap.expected_session
    effective_catchup_source: DailySource = (
        "massive" if source == "massive" or massive_http is not None else "yahoo"
    )
    active_cnbc = cnbc_http if effective_catchup_source == "massive" else None
    lagging_bars: list[str] = []
    lagging_fundamentals: list[str] = []
    need_fred = False
    need_shiller = False
    need_cboe = False
    need_cftc = False

    for item in snap.all_items:
        if item.state == "not_applicable" or (item.state == "quarantined" and not force):
            continue
        else:
            pass
        behind_expected = expected is not None and (item.as_of is None or item.as_of < expected)
        is_bar_item = item.group == "bars" or (
            item.group == "macro" and item.key in yahoo.MACRO_BAR_SYMBOLS
        )
        is_weekly_fred_bar = (
            active_cnbc is None
            and item.source == "fred"
            and item.key in fred.MACRO_BAR_WEEKLY_SYMBOLS
        )
        is_daily_bar = is_bar_item and not is_weekly_fred_bar
        is_daily_fred = (
            item.group == "macro"
            and item.key in fred.SERIES
            and item.key not in freshness.FRED_WEEKLY_KEYS
            and item.key not in freshness.FRED_DISCONTINUED_KEYS
        )
        is_daily_iv = item.group == "iv"
        is_shiller_behind = (
            item.group == "macro"
            and item.key == shiller.SERIES_KEY
            and expected is not None
            and (item.as_of is None or item.as_of < expected_obs_date(expected, shiller.AVAIL_RULE))
        )
        is_unsynced_fund = item.group == "fundamentals" and bool(item.last_error)
        needs_fix = (
            item.state in {"stale", "missing", "quarantined"}
            or (behind_expected and (is_daily_bar or is_daily_fred or is_daily_iv))
            or is_shiller_behind
            or is_unsynced_fund
        )
        if not needs_fix:
            continue
        else:
            pass
        if is_bar_item:
            if store.instrument_exists(conn, item.key) and item.key not in lagging_bars:
                lagging_bars.append(item.key)
            else:
                pass
        elif item.group == "macro" and item.key in fred.SERIES:
            need_fred = True
        elif item.group == "macro" and item.key == shiller.SERIES_KEY:
            need_shiller = True
        elif item.group == "iv":
            need_cboe = True
        elif item.group == "positioning" and item.key.startswith("COT_"):
            need_cftc = True
        elif item.group == "fundamentals" and item.key.startswith("FUND_"):
            fund_sym = item.key.removeprefix("FUND_")
            if fund_sym and fund_sym not in lagging_fundamentals:
                lagging_fundamentals.append(fund_sym)
            else:
                pass
        else:
            pass

    results: list[SymbolResult] = []
    if lagging_bars and (yahoo_http is not None or massive_http is not None):
        results += refresh_symbols(
            conn,
            None,
            lagging_bars,
            now,
            source=effective_catchup_source,
            yahoo_http=yahoo_http,
            yahoo_limiter=yahoo_limiter,
            yahoo_breaker=yahoo_breaker,
            lb_budget_cap=lb_budget_cap,
            lb_allowed_symbols=_lb_fallback_allowed(conn),
            massive_http=massive_http,
            fred_http=fred_http,
            cboe_http=cboe_http,
            cnbc_http=active_cnbc,
            massive_stock_limiter=massive_stock_limiter,
            massive_fx_limiter=massive_fx_limiter,
            force=force,
        )
    else:
        pass
    if need_fred and fred_http is not None:
        results += refresh_series(conn, fred_http, now, cnbc_http=active_cnbc, force=force)
    else:
        pass
    if need_shiller and shiller_http is not None:
        results += refresh_shiller(conn, shiller_http, now, force=force)
    else:
        pass
    if need_cboe and cboe_http is not None:
        results += refresh_cboe(conn, cboe_http, now)
    else:
        pass
    if need_cftc and cftc_http is not None:
        results += refresh_cftc(conn, cftc_http, now)
    else:
        pass
    if lagging_fundamentals and edgar_http is not None:
        results += refresh_fundamentals_edgar(
            conn,
            edgar_http,
            lagging_fundamentals,
            now,
            force=force,
            edgar_limiter=edgar_limiter,
            yahoo_http=yahoo_http,
            yahoo_limiter=yahoo_limiter,
            yahoo_breaker=yahoo_breaker,
        )
    else:
        pass

    if results:
        materialize_baskets(conn, now.isoformat(timespec="seconds"))
        freshness.record_fetch_errors(conn, results, now)
    else:
        pass
    updated_snap = freshness.evaluate_freshness(conn, now)
    freshness.persist_freshness(conn, updated_snap, now, prune_stale_keys=True)
    store.bump_generation(conn)
    conn.commit()
    return results


def _heal_one_massive_quarantined(
    conn: sqlite3.Connection,
    massive_http: httpx.Client,
    symbol: str,
    now: datetime,
    fetched_at: str,
    *,
    stock_limiter: massive.MassiveRateLimiter | None,
    yahoo_http: httpx.Client | None,
    yahoo_limiter: yahoo.YahooRateLimiter | None,
    sleeper: Callable[[float], None],
) -> SymbolResult:
    """Re-fetch Massive authoritative lookback window and cleanly overwrite the splice seam."""
    massive_latest = massive.latest_available_session(now)
    window_start = massive.free_window_start(massive_latest)
    try:
        raw_bars = massive.fetch_ticker_daily(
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
        return SymbolResult(symbol, "failed", 0, f"Massive 解除隔离重拉失败：{_safe_error(exc)}")
    window_bars = [b for b in raw_bars if is_session_complete(b.date, now)]
    if not window_bars:
        return SymbolResult(symbol, "failed", 0, "Massive 解除隔离重拉未返回有效收盘")
    else:
        pass

    stored = {b.date: b for b in store.get_bars(conn, symbol)}
    had_div_cov = store.get_dividend_coverage(conn, symbol) is not None
    pre_window = {d: b for d, b in stored.items() if d < window_bars[0].date}
    if pre_window:
        pre_max = max(pre_window)
        try:
            gap_splits = massive.fetch_splits(
                massive_http,
                symbol,
                execution_date_gte=pre_max,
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
            return SymbolResult(
                symbol,
                "failed",
                0,
                f"Massive 解除隔离跨窗拆股校验失败，保留旧数据：{_safe_error(exc)}",
            )
        pending_splits = [s for s in gap_splits if s.date > pre_max]
        if pending_splits:
            adjusted_pre = massive_refresh._cumulative_split_adjust(
                pre_window, pending_splits, window_bars[0].date
            )
        else:
            adjusted_pre = [pre_window[d] for d in sorted(pre_window)]
        merged = [*adjusted_pre, *window_bars]
        store.replace_bars(conn, symbol, merged, "massive", fetched_at)
    else:
        store.replace_bars(conn, symbol, window_bars, "massive", fetched_at)

    store.clear_dividends(conn, symbol)
    _record_freshness_state(conn, symbol, "massive", window_bars[-1].date, "ok", None, now)
    store.bump_generation(conn)
    conn.commit()
    massive_refresh._resync_dividends_after_clear(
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
    new_bars = sum(1 for b in window_bars if b.date not in stored)
    return SymbolResult(symbol, "revised", new_bars, "解除隔离并由 Massive 权威窗口重写校准")


def unquarantine_symbols(
    conn: sqlite3.Connection,
    symbols: list[str] | tuple[str, ...] | None = None,
    all_quarantined: bool = False,
    heal: bool = False,
    *,
    now: datetime | None = None,
    source: DailySource | None = None,
    massive_http: httpx.Client | None = None,
    yahoo_http: httpx.Client | None = None,
    fred_http: httpx.Client | None = None,
    cboe_http: httpx.Client | None = None,
    cnbc_http: httpx.Client | None = None,
    massive_stock_limiter: massive.MassiveRateLimiter | None = None,
    massive_fx_limiter: massive.MassiveRateLimiter | None = None,
    yahoo_limiter: yahoo.YahooRateLimiter | None = None,
    yahoo_breaker: yahoo.YahooCircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, object]:
    """Clear sticky `quarantined` state in `dataset_freshness` and optionally reconcile bars.

    When `heal=True`, re-fetches and cleanly overwrites the splice window from the authoritative
    vendor (Massive for US stocks/ETFs when configured; Yahoo full replace otherwise) without
    requiring manual SQL edits.
    """
    if not all_quarantined and not symbols:
        raise ValueError("必须指定至少一个标的代码（symbols）或设置 all_quarantined=True")
    else:
        pass

    ts_now = now if now is not None else datetime.now(UTC)
    updated_at = ts_now.isoformat(timespec="seconds")
    freshness_map = store.list_freshness(conn)

    targets: list[str] = []
    if all_quarantined:
        targets = sorted(
            key for key, row in freshness_map.items() if str(row.get("state")) == "quarantined"
        )
    else:
        assert symbols is not None
        seen_t: set[str] = set()
        for raw in symbols:
            upper = raw.strip().upper()
            if not upper:
                continue
            else:
                pass
            if upper in freshness_map or store.instrument_exists(conn, upper):
                resolved = upper
            else:
                resolved = massive.canonical_stock_symbol(upper)
            if resolved not in seen_t:
                seen_t.add(resolved)
                targets.append(resolved)
            else:
                pass

    cleared: list[str] = []
    skipped: list[str] = []
    for key in targets:
        rec = freshness_map.get(key)
        if rec is None or str(rec.get("state")) != "quarantined":
            skipped.append(key)
            continue
        else:
            pass
        as_of = str(rec["as_of"]) if rec.get("as_of") else None
        rec_group = str(rec["dataset_group"])
        rec_src = (
            str(rec["source"]) if rec.get("source") else freshness._default_source_for_key(key)
        )
        rec_sla = int(rec["sla_sessions"])
        next_state = "stale" if as_of is not None else "missing"
        store.upsert_freshness(
            conn,
            dataset_key=key,
            dataset_group=rec_group,
            source=rec_src,
            as_of=as_of,
            sla_sessions=rec_sla,
            state=next_state,
            last_error=None,
            updated_at=updated_at,
        )
        cleared.append(key)

    if cleared:
        store.bump_generation(conn)
        conn.commit()
    else:
        pass

    eff_source: DailySource = (
        source if source is not None else ("massive" if massive_http is not None else "yahoo")
    )
    heal_results: list[dict[str, object]] = []
    if heal:
        heal_targets = cleared if all_quarantined else targets
        active_breaker = (
            yahoo.YahooCircuitBreaker(max_consecutive=3) if yahoo_breaker is None else yahoo_breaker
        )
        for key in heal_targets:
            if not store.instrument_exists(conn, key):
                heal_results.append(
                    {
                        "symbol": key,
                        "status": "failed",
                        "new_bars": 0,
                        "message": "未登记的标的，仅清除隔离状态，跳过行情重拉",
                    }
                )
                continue
            else:
                pass

            if (
                eff_source == "massive"
                and massive_http is not None
                and massive.is_stock_symbol(key)
            ):
                res = _heal_one_massive_quarantined(
                    conn,
                    massive_http,
                    key,
                    ts_now,
                    updated_at,
                    stock_limiter=massive_stock_limiter,
                    yahoo_http=yahoo_http,
                    yahoo_limiter=yahoo_limiter,
                    sleeper=sleeper,
                )
            elif yahoo_http is not None:
                res, _ = _yahoo_refresh_one(
                    conn,
                    yahoo_http,
                    key,
                    ts_now,
                    limiter=yahoo_limiter,
                    breaker=active_breaker,
                    force_rebackfill=True,
                    force_full_replace=True,
                    allow_longbridge_fallback=False,
                )
            elif eff_source == "massive" and massive_http is not None:
                batch = refresh_symbols(
                    conn,
                    None,
                    [key],
                    ts_now,
                    source="massive",
                    yahoo_http=yahoo_http,
                    massive_http=massive_http,
                    fred_http=fred_http,
                    cboe_http=cboe_http,
                    cnbc_http=cnbc_http,
                    massive_stock_limiter=massive_stock_limiter,
                    massive_fx_limiter=massive_fx_limiter,
                    force=True,
                )
                res = batch[0] if batch else SymbolResult(key, "failed", 0, "未返回修复结果")
            else:
                res = SymbolResult(
                    key, "failed", 0, "未配置可用的权威数据源客户端（Massive/Yahoo）"
                )
            heal_results.append(
                {
                    "symbol": res.symbol,
                    "status": res.status,
                    "new_bars": res.new_bars,
                    "message": res.message,
                }
            )
    else:
        pass

    return {
        "cleared": cleared,
        "skipped": skipped,
        "healed": heal_results,
        "heal": heal,
        "source": eff_source,
    }


router = APIRouter()


class RefreshItem(BaseModel):
    symbol: str
    status: Status
    new_bars: int
    message: str | None


class RefreshResponse(BaseModel):
    results: list[RefreshItem]


MAX_SINGLE_REFRESH_SYMBOLS = 5
SymbolRefreshScope = Literal["bars", "edgar", "calendar"]
SymbolRefreshStatus = Literal["updated", "unchanged", "revised", "rejected", "failed"]
ScopeStatus = Literal["updated", "unchanged", "revised", "skipped", "failed"]


class SymbolRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbols: list[str] = Field(..., min_length=1, max_length=MAX_SINGLE_REFRESH_SYMBOLS)
    scopes: list[SymbolRefreshScope] = Field(default_factory=lambda: ["bars", "edgar"])
    validate_stock: bool = True
    force: bool = False

    @field_validator("symbols")
    @classmethod
    def normalize_symbols(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in value:
            sym = raw.strip().upper()
            if not sym or not WATCHLIST_SYMBOL_RE.match(sym):
                raise ValueError(f"代码格式不正确：{raw!r}")
            else:
                pass
            if sym not in seen:
                seen.add(sym)
                cleaned.append(sym)
            else:
                pass
        if not cleaned:
            raise ValueError("至少需要 1 个股票代码")
        elif len(cleaned) > MAX_SINGLE_REFRESH_SYMBOLS:
            raise ValueError(f"单次最多补拉 {MAX_SINGLE_REFRESH_SYMBOLS} 只标的")
        else:
            return cleaned

    @field_validator("scopes")
    @classmethod
    def normalize_scopes(cls, value: list[SymbolRefreshScope]) -> list[SymbolRefreshScope]:
        ordered = list(dict.fromkeys(value))
        if not ordered:
            raise ValueError("至少需要选择一个补拉范围（bars / edgar / calendar）")
        else:
            return ordered


class SymbolRefreshItem(BaseModel):
    symbol: str
    status: SymbolRefreshStatus
    validated_stock: bool
    rolled_back: bool
    instrument_type: str | None = None
    name: str | None = None
    new_bars: int = 0
    bars_status: ScopeStatus = "skipped"
    edgar_status: ScopeStatus = "skipped"
    edgar_facts: int = 0
    message: str | None = None


class SymbolRefreshResponse(BaseModel):
    results: list[SymbolRefreshItem]
    calendar_status: ScopeStatus = "skipped"
    calendar_count: int = 0
    calendar_message: str | None = None


def _massive_non_stock_kind(ref: massive.TickerReference) -> str | None:
    if ref.ticker_type in massive.MASSIVE_ETF_TYPES:
        return "etf"
    elif ref.market == "indices":
        return "index"
    elif ref.market == "fx":
        return "fx"
    else:
        return None


def _yahoo_non_stock_kind(meta: yahoo.InstrumentMeta) -> str | None:
    if meta.instrument_type == "ETF":
        return "etf"
    elif meta.instrument_type == "INDEX":
        return "index"
    elif meta.instrument_type == "FUTURE":
        return "future"
    elif meta.instrument_type == "CURRENCY":
        return "fx"
    else:
        return None


def _rollback_non_stock_symbol(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    mapped_kind: str | None,
    name: str | None,
) -> tuple[bool, bool]:
    """Roll back a newly-added 0-bar watch entry and clean or re-classify its `instruments` row.

    Returns `(rolled_back_watchlist, mutated_db)`. Never removes `list='index'` rows or any row
    that already has stored `daily_bars`, and never deletes instruments referenced by dossiers or
    financial facts.
    """
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    rolled_back = False
    mutated = False
    try:
        entry = store.watchlist_entry(conn, symbol)
        has_bars = store.has_bars(conn, symbol)
        if entry is not None and entry["list"] == "watch" and not has_bars:
            store.delete_watchlist(conn, symbol)
            rolled_back = True
            mutated = True
        else:
            pass

        existing_kind = store.instrument_kind(conn, symbol)
        if mapped_kind is not None:
            if existing_kind is None or (existing_kind == "stock" and not has_bars):
                store.upsert_instrument(conn, symbol, mapped_kind, name)
                mutated = True
            else:
                pass
        else:
            if existing_kind == "stock" and store.delete_orphan_instrument(conn, symbol):
                mutated = True
            else:
                pass

        if mutated:
            store.bump_generation(conn)
        else:
            pass
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return rolled_back, mutated


def _combine_symbol_status(
    *,
    want_bars: bool,
    want_edgar: bool,
    want_calendar: bool,
    bars_status: ScopeStatus,
    edgar_status: ScopeStatus,
    calendar_status: ScopeStatus,
) -> SymbolRefreshStatus:
    primary_failed = (
        (want_bars and bars_status == "failed")
        or (not want_bars and want_edgar and edgar_status == "failed")
        or (not want_bars and not want_edgar and want_calendar and calendar_status == "failed")
    )
    if primary_failed:
        return "failed"
    elif bars_status == "revised" or edgar_status == "revised":
        return "revised"
    elif bars_status == "updated" or edgar_status == "updated" or calendar_status == "updated":
        return "updated"
    else:
        return "unchanged"


def refresh_single_symbols(
    conn: sqlite3.Connection,
    symbols: list[str],
    now: datetime,
    *,
    scopes: list[SymbolRefreshScope] | tuple[SymbolRefreshScope, ...] = ("bars", "edgar"),
    validate_stock: bool = True,
    force: bool = False,
    massive_http: httpx.Client | None = None,
    yahoo_http: httpx.Client | None = None,
    fred_http: httpx.Client | None = None,
    edgar_http: httpx.Client | None = None,
    nasdaq_http: httpx.Client | None = None,
    massive_stock_limiter: massive.MassiveRateLimiter | None = None,
    yahoo_limiter: yahoo.YahooRateLimiter | None = None,
    yahoo_breaker: yahoo.YahooCircuitBreaker | None = None,
    yahoo_backoff_seconds: tuple[float, ...] | None = (1.0,),
    edgar_limiter: edgar.EdgarRateLimiter | None = None,
    nasdaq_limiter: nasdaq.NasdaqRateLimiter | None = None,
) -> SymbolRefreshResponse:
    """Validate and refresh 1..5 individual stock symbols on demand.

    Uses Massive `/v3/reference/tickers/{sym}` first when configured (avoiding cloud Yahoo 429),
    falling back to Yahoo chart `meta.instrumentType` only when Massive is unconfigured. Rolls back
    0-bar watchlist rows strictly on definitive non-stock / 404 responses (never on transient 429).
    """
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
    scope_set = set(scopes)
    want_bars = "bars" in scope_set
    want_edgar = "edgar" in scope_set
    want_calendar = "calendar" in scope_set

    active_yahoo_breaker = (
        yahoo.YahooCircuitBreaker(max_consecutive=2) if yahoo_breaker is None else yahoo_breaker
    )
    items: dict[str, SymbolRefreshItem] = {}
    valid_symbols: list[str] = []
    validated_meta: dict[str, tuple[str | None, str | None]] = {}
    mutated_any = False

    for sym in ordered:
        existing_kind = store.instrument_kind(conn, sym)
        existing_name = store.instrument_name(conn, sym)
        if sym in NON_STOCK_UNIVERSE or (existing_kind is not None and existing_kind != "stock"):
            rolled_back, mutated = _rollback_non_stock_symbol(
                conn, sym, mapped_kind=None, name=None
            )
            mutated_any = mutated_any or mutated
            kind_label = existing_kind or "指数/ETF/宏观"
            suffix = "，已自动移出观察池" if rolled_back else ""
            items[sym] = SymbolRefreshItem(
                symbol=sym,
                status="rejected",
                validated_stock=False,
                rolled_back=rolled_back,
                instrument_type=existing_kind or "NON_STOCK",
                name=existing_name,
                message=f"{sym} 非个股（类型={kind_label}），观察池仅支持个股{suffix}",
            )
            continue
        else:
            pass

        if not validate_stock:
            if existing_kind is None:
                items[sym] = SymbolRefreshItem(
                    symbol=sym,
                    status="failed",
                    validated_stock=False,
                    rolled_back=False,
                    message="未登记的标的，请先加入名单",
                )
            else:
                validated_meta[sym] = ("STOCK", existing_name)
                valid_symbols.append(sym)
            continue
        else:
            pass

        if existing_kind == "stock" and store.has_bars(conn, sym):
            validated_meta[sym] = ("STOCK", existing_name)
            valid_symbols.append(sym)
            continue
        else:
            pass

        if massive_http is not None:
            try:
                ref = massive.fetch_ticker_reference(
                    massive_http, sym, limiter=massive_stock_limiter
                )
            except (
                massive.MassiveAuthError,
                massive.MassiveNotAuthorizedError,
                massive.MassiveRateLimitError,
                httpx.HTTPError,
                ValueError,
            ) as exc:
                items[sym] = SymbolRefreshItem(
                    symbol=sym,
                    status="failed",
                    validated_stock=False,
                    rolled_back=False,
                    name=existing_name,
                    message=f"Massive 标的校验失败（已保留现状，请稍后重试）：{_safe_error(exc)}",
                )
                continue
            if ref is None:
                rolled_back, mutated = _rollback_non_stock_symbol(
                    conn, sym, mapped_kind=None, name=None
                )
                mutated_any = mutated_any or mutated
                suffix = "，已自动移出观察池" if rolled_back else ""
                items[sym] = SymbolRefreshItem(
                    symbol=sym,
                    status="rejected",
                    validated_stock=False,
                    rolled_back=rolled_back,
                    instrument_type=None,
                    message=f"{sym} 未在 Massive 找到（HTTP 404），非有效美股个股{suffix}",
                )
                continue
            elif not massive.is_equity_reference(ref):
                mapped = _massive_non_stock_kind(ref)
                rolled_back, mutated = _rollback_non_stock_symbol(
                    conn, sym, mapped_kind=mapped, name=ref.name
                )
                mutated_any = mutated_any or mutated
                kind_desc = ref.ticker_type or ref.market or "unknown"
                suffix = "，已自动移出观察池" if rolled_back else ""
                items[sym] = SymbolRefreshItem(
                    symbol=sym,
                    status="rejected",
                    validated_stock=False,
                    rolled_back=rolled_back,
                    instrument_type=kind_desc,
                    name=ref.name,
                    message=(
                        f"{sym} 非个股（Massive 类型={kind_desc}，active={ref.active}），"
                        f"观察池仅支持个股{suffix}"
                    ),
                )
                continue
            else:
                store.upsert_instrument(conn, sym, "stock", ref.name)
                store.bump_generation(conn)
                conn.commit()
                mutated_any = True
                validated_meta[sym] = (ref.ticker_type or "STOCK", ref.name or existing_name)
                valid_symbols.append(sym)
        else:
            if yahoo_http is None:
                items[sym] = SymbolRefreshItem(
                    symbol=sym,
                    status="failed",
                    validated_stock=False,
                    rolled_back=False,
                    name=existing_name,
                    message="未配置 Massive 且无可用 Yahoo 客户端，无法校验标的类型",
                )
                continue
            else:
                pass
            try:
                meta = yahoo.fetch_instrument_meta(
                    yahoo_http,
                    sym,
                    limiter=yahoo_limiter,
                    breaker=active_yahoo_breaker,
                    backoff_seconds=yahoo_backoff_seconds,
                )
            except (yahoo.YahooRateLimitError, httpx.HTTPError, ValueError) as exc:
                items[sym] = SymbolRefreshItem(
                    symbol=sym,
                    status="failed",
                    validated_stock=False,
                    rolled_back=False,
                    name=existing_name,
                    message=(
                        f"Yahoo 标的校验受限或失败（已保留现状，请稍后重试）：{_safe_error(exc)}"
                    ),
                )
                continue
            if meta is None:
                rolled_back, mutated = _rollback_non_stock_symbol(
                    conn, sym, mapped_kind=None, name=None
                )
                mutated_any = mutated_any or mutated
                suffix = "，已自动移出观察池" if rolled_back else ""
                items[sym] = SymbolRefreshItem(
                    symbol=sym,
                    status="rejected",
                    validated_stock=False,
                    rolled_back=rolled_back,
                    instrument_type=None,
                    message=f"{sym} 未在 Yahoo 找到，非有效美股个股{suffix}",
                )
                continue
            elif not yahoo.is_equity_meta(meta):
                mapped = _yahoo_non_stock_kind(meta)
                rolled_back, mutated = _rollback_non_stock_symbol(
                    conn, sym, mapped_kind=mapped, name=meta.name
                )
                mutated_any = mutated_any or mutated
                kind_desc = meta.instrument_type or "unknown"
                suffix = "，已自动移出观察池" if rolled_back else ""
                items[sym] = SymbolRefreshItem(
                    symbol=sym,
                    status="rejected",
                    validated_stock=False,
                    rolled_back=rolled_back,
                    instrument_type=kind_desc,
                    name=meta.name,
                    message=f"{sym} 非个股（Yahoo 类型={kind_desc}），观察池仅支持个股{suffix}",
                )
                continue
            else:
                store.upsert_instrument(conn, sym, "stock", meta.name)
                store.bump_generation(conn)
                conn.commit()
                mutated_any = True
                validated_meta[sym] = (meta.instrument_type or "EQUITY", meta.name or existing_name)
                valid_symbols.append(sym)

    bar_by_sym: dict[str, SymbolResult] = {}
    edgar_by_sym: dict[str, SymbolResult] = {}
    tracked_results: list[SymbolResult] = []
    calendar_status: ScopeStatus = "skipped"
    calendar_count = 0
    calendar_message: str | None = None

    if valid_symbols:
        if want_bars:
            bar_source: DailySource = "massive" if massive_http is not None else "yahoo"
            bar_results = refresh_symbols(
                conn,
                None,
                valid_symbols,
                now,
                source=bar_source,
                yahoo_http=yahoo_http,
                yahoo_limiter=yahoo_limiter,
                yahoo_breaker=active_yahoo_breaker,
                yahoo_backoff_seconds=yahoo_backoff_seconds,
                massive_http=massive_http,
                fred_http=fred_http,
                massive_stock_limiter=massive_stock_limiter,
                lb_allowed_symbols=_lb_fallback_allowed(conn) | set(valid_symbols),
                force=force,
            )
            for res in bar_results:
                bar_by_sym[res.symbol] = res
            tracked_results.extend(bar_results)
        else:
            pass

        if want_edgar:
            if edgar_http is not None:
                edgar_results = refresh_fundamentals_edgar(
                    conn,
                    edgar_http,
                    valid_symbols,
                    now,
                    force=force,
                    edgar_limiter=edgar_limiter,
                    yahoo_http=yahoo_http,
                    yahoo_limiter=yahoo_limiter,
                    yahoo_breaker=active_yahoo_breaker,
                )
                for res in edgar_results:
                    edgar_by_sym[res.symbol.removeprefix("FUND_")] = res
                tracked_results.extend(edgar_results)
            else:
                pass
        else:
            pass

        if want_calendar:
            if nasdaq_http is not None:
                cal_res = refresh_earnings_nasdaq(conn, nasdaq_http, now, limiter=nasdaq_limiter)
                calendar_status = cal_res.status
                calendar_count = cal_res.new_bars
                calendar_message = cal_res.message
                if cal_res.status == "updated":
                    mutated_any = True
                else:
                    pass
            else:
                calendar_status = "skipped"
                calendar_message = "未提供 Nasdaq 客户端，已跳过财报日历刷新"
        else:
            pass
    else:
        pass

    for sym in valid_symbols:
        inst_type, inst_name = validated_meta.get(sym, ("STOCK", store.instrument_name(conn, sym)))
        bar_res = bar_by_sym.get(sym)
        bars_status: ScopeStatus = bar_res.status if bar_res is not None else "skipped"
        new_bars = bar_res.new_bars if bar_res is not None else 0

        edgar_res = edgar_by_sym.get(sym)
        if edgar_res is not None:
            edgar_status: ScopeStatus = edgar_res.status
            edgar_facts_count = edgar_res.new_bars
        else:
            edgar_status = "skipped"
            edgar_facts_count = 0

        msg_parts: list[str] = []
        if bar_res is not None and bar_res.message:
            msg_parts.append(bar_res.message)
        else:
            pass
        if edgar_res is not None and edgar_res.message:
            prefix = "EDGAR：" if want_bars else ""
            msg_parts.append(f"{prefix}{edgar_res.message}")
        elif want_edgar and edgar_http is None:
            msg_parts.append("未配置 SEC_USER_AGENT，已跳过 EDGAR 财报拉取")
        else:
            pass

        overall = _combine_symbol_status(
            want_bars=want_bars,
            want_edgar=want_edgar,
            want_calendar=want_calendar,
            bars_status=bars_status,
            edgar_status=edgar_status,
            calendar_status=calendar_status,
        )
        items[sym] = SymbolRefreshItem(
            symbol=sym,
            status=overall,
            validated_stock=True,
            rolled_back=False,
            instrument_type=inst_type,
            name=store.instrument_name(conn, sym) or inst_name,
            new_bars=new_bars,
            bars_status=bars_status,
            edgar_status=edgar_status,
            edgar_facts=edgar_facts_count,
            message="；".join(msg_parts) if msg_parts else None,
        )

    if tracked_results:
        freshness.record_fetch_errors(conn, tracked_results, now)
        mutated_any = True
    else:
        pass
    if mutated_any:
        snap = freshness.evaluate_freshness(conn, now, include_spx=False)
        freshness.persist_freshness(conn, snap, now)
        store.bump_generation(conn)
        conn.commit()
        memo.invalidate(conn, "valuation")
        memo.invalidate(conn, "watchlist")
        memo.invalidate(conn, "status")
    else:
        pass

    return SymbolRefreshResponse(
        results=[items[sym] for sym in ordered],
        calendar_status=calendar_status,
        calendar_count=calendar_count,
        calendar_message=calendar_message,
    )


@router.post(
    "/api/data/refresh/symbols",
    operation_id="refreshSymbols",
    dependencies=[Depends(require_write_token)],
)
def refresh_symbols_endpoint(
    body: SymbolRefreshRequest,
    conn: Conn,
    yahoo_http: Yahoo,
    fred_http: Fred,
    nasdaq_http: Nasdaq,
    now: Now,
    massive_http: MassiveOptional,
    edgar_http: EdgarOptional,
) -> SymbolRefreshResponse:
    return refresh_single_symbols(
        conn,
        body.symbols,
        now,
        scopes=body.scopes,
        validate_stock=body.validate_stock,
        force=body.force,
        massive_http=massive_http,
        yahoo_http=yahoo_http,
        fred_http=fred_http,
        edgar_http=edgar_http,
        nasdaq_http=nasdaq_http,
    )


@router.post(
    "/api/data/refresh",
    operation_id="refreshData",
    dependencies=[Depends(require_write_token)],
)
def refresh(
    conn: Conn,
    yahoo_http: Yahoo,
    fred_http: Fred,
    cboe_http: Cboe,
    cftc_http: Cftc,
    cnbc_http: Cnbc,
    shiller_http: Shiller,
    now: Now,
    massive_http: MassiveOptional,
) -> RefreshResponse:
    from app.data.baskets import materialize_baskets

    bar_source: DailySource = "massive" if massive_http is not None else "yahoo"
    active_cnbc = cnbc_http if bar_source == "massive" else None
    results = refresh_symbols(
        conn,
        None,
        tracked_symbols(conn),
        now,
        source=bar_source,
        yahoo_http=yahoo_http,
        massive_http=massive_http,
        fred_http=fred_http,
        cboe_http=cboe_http,
        cnbc_http=active_cnbc,
        lb_allowed_symbols=_lb_fallback_allowed(conn),
    )
    results += refresh_series(conn, fred_http, now, cnbc_http=active_cnbc)
    _log_fred_rate_crosscheck(conn, fred_http)
    results += refresh_shiller(conn, shiller_http, now)
    results += refresh_cboe(conn, cboe_http, now)
    results += refresh_cftc(conn, cftc_http, now)
    materialize_baskets(conn, now.isoformat(timespec="seconds"))
    freshness.record_fetch_errors(conn, results, now)
    snap = freshness.evaluate_freshness(conn, now)
    freshness.persist_freshness(conn, snap, now, prune_stale_keys=True)
    store.bump_generation(conn)
    conn.commit()
    memo.invalidate(conn, None)
    return RefreshResponse(
        results=[
            RefreshItem(symbol=r.symbol, status=r.status, new_bars=r.new_bars, message=r.message)
            for r in results
        ]
    )


class RefreshSpxRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbols: list[str] | None = None
    source: DailySource | None = None
    force: bool = False
    backfill_limit: int | None = Field(default=SPX_DEFAULT_BACKFILL_LIMIT, ge=0, le=600)
    max_symbols: int | None = Field(default=None, ge=1, le=600)


class RefreshCatchupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: DailySource | None = None
    force: bool = False


class RefreshWeeklyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    force: bool = False
    edgar_symbols: list[str] | None = None
    dividend_symbols: list[str] | None = None


class RefreshFundamentalsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbols: list[str] | None = None
    source: Literal["edgar", "fmp"] = "edgar"
    force: bool = False


class RefreshDividendsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbols: list[str] | None = None
    force: bool = False


class RefreshFlowsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbols: list[str] | None = None
    force: bool = False
    workers: int = Field(default=FLOW_WORKERS, ge=1, le=8)


def _to_refresh_response(results: list[SymbolResult]) -> RefreshResponse:
    return RefreshResponse(
        results=[
            RefreshItem(symbol=r.symbol, status=r.status, new_bars=r.new_bars, message=r.message)
            for r in results
        ]
    )


@router.post(
    "/api/data/refresh/spx",
    operation_id="refreshSpx",
    dependencies=[Depends(require_write_token)],
)
def refresh_spx_endpoint(
    conn: Conn,
    yahoo_http: Yahoo,
    now: Now,
    massive_http: MassiveOptional,
    fmp_http: FmpOptional,
    body: RefreshSpxRequest | None = None,
) -> RefreshResponse:
    """Incrementally refresh S&P 500 constituents & custom tech baskets."""
    req = body if body is not None else RefreshSpxRequest()
    eff_source: DailySource = (
        req.source
        if req.source is not None
        else ("massive" if massive_http is not None else "yahoo")
    )
    results = refresh_spx_bars(
        conn,
        fmp_http if eff_source in ("auto", "fmp") else None,
        now,
        symbols=req.symbols,
        source=eff_source,
        force=req.force,
        backfill_limit=req.backfill_limit,
        max_symbols=req.max_symbols,
        yahoo_http=yahoo_http,
        massive_http=massive_http,
    )
    freshness.record_fetch_errors(conn, results, now)
    snap = freshness.evaluate_freshness(conn, now)
    freshness.persist_freshness(conn, snap, now)
    store.bump_generation(conn)
    conn.commit()
    memo.invalidate(conn, None)
    return _to_refresh_response(results)


@router.post(
    "/api/data/refresh/catchup",
    operation_id="refreshCatchup",
    dependencies=[Depends(require_write_token)],
)
def refresh_catchup_endpoint(
    conn: Conn,
    yahoo_http: Yahoo,
    fred_http: Fred,
    cboe_http: Cboe,
    cftc_http: Cftc,
    cnbc_http: Cnbc,
    shiller_http: Shiller,
    now: Now,
    massive_http: MassiveOptional,
    edgar_http: EdgarOptional,
    body: RefreshCatchupRequest | None = None,
) -> RefreshResponse:
    """Idempotently refresh only lagging or out-of-SLA datasets."""
    req = body if body is not None else RefreshCatchupRequest()
    eff_source: DailySource = (
        req.source
        if req.source is not None
        else ("massive" if massive_http is not None else "yahoo")
    )
    results = refresh_catchup(
        conn,
        yahoo_http,
        fred_http,
        cboe_http,
        cftc_http,
        now,
        force=req.force,
        source=eff_source,
        massive_http=massive_http,
        cnbc_http=cnbc_http if eff_source == "massive" else None,
        shiller_http=shiller_http,
        edgar_http=edgar_http,
    )
    memo.invalidate(conn, None)
    return _to_refresh_response(results)


@router.post(
    "/api/data/refresh/weekly",
    operation_id="refreshWeekly",
    dependencies=[Depends(require_write_token)],
)
def refresh_weekly_endpoint(
    conn: Conn,
    yahoo_http: Yahoo,
    cftc_http: Cftc,
    shiller_http: Shiller,
    now: Now,
    edgar_http: EdgarOptional,
    massive_http: MassiveOptional,
    body: RefreshWeeklyRequest | None = None,
) -> RefreshResponse:
    """Weekly sweep: CFTC COT, free issuer ETF holdings, SEC EDGAR, Shiller & dividends."""
    req = body if body is not None else RefreshWeeklyRequest()
    results = refresh_weekly(
        conn,
        yahoo_http,
        cftc_http,
        edgar_http,
        now,
        force=req.force,
        yahoo_http=yahoo_http,
        edgar_symbols=req.edgar_symbols,
        shiller_http=shiller_http,
        dividend_symbols=req.dividend_symbols,
        massive_http=massive_http,
    )
    memo.invalidate(conn, None)
    return _to_refresh_response(results)


@router.post(
    "/api/data/refresh/fundamentals",
    operation_id="refreshFundamentals",
    dependencies=[Depends(require_write_token)],
)
def refresh_fundamentals_endpoint(
    conn: Conn,
    yahoo_http: Yahoo,
    now: Now,
    edgar_http: EdgarOptional,
    fmp_http: FmpOptional,
    body: RefreshFundamentalsRequest | None = None,
) -> RefreshResponse:
    """Refresh point-in-time SEC EDGAR fundamentals (or legacy FMP if requested)."""
    req = body if body is not None else RefreshFundamentalsRequest()
    targets = (
        [s.strip().upper() for s in req.symbols if s.strip()]
        if req.symbols
        else store.watchlist_stocks(conn)
    )
    if req.source == "fmp":
        results = refresh_fundamentals(conn, fmp_http, targets, now, force=req.force)
    else:
        if edgar_http is None:
            results = [
                SymbolResult(
                    "FUND_EDGAR",
                    "failed",
                    0,
                    "未配置 SEC_USER_AGENT，跳过 SEC EDGAR 基本面刷新",
                    non_blocking=True,
                )
            ]
        else:
            results = refresh_fundamentals_edgar(
                conn,
                edgar_http,
                targets,
                now,
                force=req.force,
                yahoo_http=yahoo_http,
            )
    freshness.record_fetch_errors(conn, results, now)
    snap = freshness.evaluate_freshness(conn, now, include_spx=False)
    freshness.persist_freshness(conn, snap, now)
    store.bump_generation(conn)
    conn.commit()
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "status")
    return _to_refresh_response(results)


@router.post(
    "/api/data/refresh/dividends",
    operation_id="refreshDividends",
    dependencies=[Depends(require_write_token)],
)
def refresh_dividends_endpoint(
    conn: Conn,
    yahoo_http: Yahoo,
    now: Now,
    massive_http: MassiveOptional,
    body: RefreshDividendsRequest | None = None,
) -> RefreshResponse:
    """Sync split-adjusted cash dividend facts & contiguous coverage via Yahoo v8."""
    req = body if body is not None else RefreshDividendsRequest()
    results = refresh_dividends(
        conn, yahoo_http, req.symbols, now, force=req.force, massive_http=massive_http
    )
    memo.invalidate(conn, None)
    return _to_refresh_response(results)


@router.post(
    "/api/data/refresh/flows",
    operation_id="refreshFlows",
    dependencies=[Depends(require_write_token)],
)
def refresh_flows_endpoint(
    conn: Conn,
    now: Now,
    body: RefreshFlowsRequest | None = None,
) -> RefreshResponse:
    """Capture latest-session Longbridge intraday block/active capital flow distribution."""
    req = body if body is not None else RefreshFlowsRequest()
    if req.symbols:
        targets = [s.strip().upper() for s in req.symbols if s.strip()]
        non_blocking: AbstractSet[str] = frozenset()
    else:
        targets, non_blocking = daily_flow_plan(conn)
    results = capture_flows(
        conn,
        targets,
        now,
        workers=req.workers,
        skip_fresh=not req.force,
        non_blocking_symbols=non_blocking,
    )
    memo.invalidate(conn, "sectors")
    memo.invalidate(conn, "volatility")
    return _to_refresh_response(results)
