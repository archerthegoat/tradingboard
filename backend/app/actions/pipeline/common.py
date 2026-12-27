"""Shared constants, types, seam comparisons, and full-history guards for the refresh pipeline."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal

import httpx

from app.actions.watchlist import tracked_symbols
from app.data import fred, freshness, longbridge, massive, store, yahoo
from app.domain.bars import Bar, is_session_complete
from app.domain.market import CROSS_ASSET_36_SPEC
from app.domain.momentum import build_universe
from app.universe import BASKET_MEMBERS, INDEX

logger = logging.getLogger(__name__)

RETRY_DELAY = 2.0
HISTORY_START = "2010-01-01"
SHORT_HISTORY_AFTER = "2010-01-31"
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
CROSS_ASSET_36_SYMBOLS: frozenset[str] = frozenset(sym for sym, _ in CROSS_ASSET_36_SPEC)
# Providers with bounded historical lookback windows must never stamp `full_history_at`
# when their earliest returned bar starts after `SHORT_HISTORY_AFTER`.
CAPPED_HISTORY_SOURCES: frozenset[str] = frozenset({"longbridge", "massive", "cnbc"})

OVERLAP_DAYS = 7
REVISION_TOLERANCE = 0.001
PRICE_SPLICE_TOLERANCE = 0.003
EQUITY_RESTATEMENT_MAX_DIFF = 0.05
RATE_SPLICE_TOLERANCE = 0.02
SPLIT_RATIO_TOLERANCE = 0.01
SCALE_BREAK_THRESHOLD = 0.08
RATE_SCALE_BREAK_THRESHOLD = 0.15
FX_SPLICE_TOLERANCE = 0.03
CNBC_CUTOVER_WTI_TOLERANCE = 0.10
CNBC_CUTOVER_RECENT_DAYS = 14
FRED_INCREMENTAL_OVERLAP_DAYS = 14

HOLDINGS_MAX_AGE = timedelta(days=7)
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
SPX_BREADTH_MIN_RATIO = 0.95

# Raised from 7 -> 25 so multi-week catchups use grouped market calls instead of 500 per-symbol.
MASSIVE_GROUPED_MAX_DAYS = 25
MASSIVE_PENDING_MIDNIGHT_MSG = "等待美东午夜 Massive EOD 释放（将在 13:15 补拉自动更新）"
MASSIVE_NON_BLOCKING_KEYS: frozenset[str] = massive.YAHOO_ONLY_PROPRIETARY_SYMBOLS | frozenset(
    {"GOLD", "SILVER"}
)

SPX_DEFERRED_MESSAGE = "延后至下一批续传"
SPX_LB_BREAKER_MESSAGE = "长桥连续失败已熔断（保留已落盘进度，可稍后断点续传）"
YAHOO_BREAKER_MESSAGE = "Yahoo 连续限流已熔断（保留已落盘进度，将由补拉任务续传）"
QUARANTINE_MESSAGE = "未解释的价格尺度断点，已隔离并保留旧数据"
LB_BUDGET_EXHAUSTED_MESSAGE = "长桥 30 日去重额度已达上限（120），跳过回退并保留旧数据"
SPX_MEMBERS = Path(__file__).resolve().parents[2] / "data" / "spx_members.json"
LONGBRIDGE_FALLBACK_STATUSES = frozenset({402, 404, 429})
FMP_QUOTA_STATUSES = frozenset({402, 429})
FMP_BULK_UNAVAILABLE_STATUSES = frozenset({402, 403, 404, 429})
LONGBRIDGE_AUTH_HINT = (
    f"longbridge_auth_required: 长桥登录已过期，请执行 {longbridge.AUTH_LOGIN_COMMAND}"
)
NON_SEC_BASKET_SYMBOLS: frozenset[str] = frozenset({"SKHY"})
API_KEY_PARAM = re.compile(r"(apikey=)[^&\s'\"]+", re.IGNORECASE)
BEARER_TOKEN_PARAM = re.compile(r"(Bearer\s+)\S+", re.IGNORECASE)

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


def refresh_override[T](name: str, default: T) -> T:
    """Resolve `app.actions.refresh.<name>` when monkeypatched by callers/tests."""
    mod = sys.modules.get("app.actions.refresh")
    if mod is not None and name in mod.__dict__:
        return mod.__dict__[name]
    else:
        return default


def has_blocking_failure(results: list[SymbolResult]) -> bool:
    """True when any failure is not FMP quota degradation or non-blocking proprietary gap."""
    return any(
        r.status == "failed" and not r.fmp_quota_limited and not r.non_blocking for r in results
    )


def _safe_error(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    else:
        masked = API_KEY_PARAM.sub(r"\1***", str(exc))
        return BEARER_TOKEN_PARAM.sub(r"\1***", masked)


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
        return worst > SCALE_BREAK_THRESHOLD
    else:
        return False


def _revised(stored: dict[str, Bar], fetched: list[Bar]) -> bool:
    return any(
        abs(stored[b.date].close - b.close) > REVISION_TOLERANCE * abs(stored[b.date].close)
        for b in fetched
        if b.date in stored
    )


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


_NON_EQUITY_RECONCILE_SYMBOLS: frozenset[str] = frozenset(
    {sym for sym, _, _ in INDEX}
    | massive.INDEX_SYMBOLS
    | yahoo.RATE_SYMBOLS
    | yahoo.MACRO_BAR_SYMBOLS
    | yahoo.COMMODITY_FUTURES
    | massive.FX_ALL_SYMBOLS
    | massive.NON_US_EXPLICIT_SYMBOLS
    | _NON_SPLIT_BAR_SYMBOLS
)


def is_auto_reconcilable_equity(symbol: str) -> bool:
    """True for non-index, non-macro individual equities eligible for <=5% restatement sync."""
    return symbol.strip().upper() not in _NON_EQUITY_RECONCILE_SYMBOLS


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


def is_full_history_eligible(source: str, earliest_date: str | None) -> bool:
    """True iff `source` is allowed to stamp `instruments.full_history_at`.

    Capped-window providers (`longbridge` 4Y, `massive` free 2Y, `cnbc` 2Y) must NEVER stamp
    `full_history_at` when their earliest bar starts after `SHORT_HISTORY_AFTER` (`2010-01-31`).
    Full-history providers (`yahoo`, `fred`, `fmp`, `cboe`) may stamp even for post-2010 IPOs.
    """
    if source in CAPPED_HISTORY_SOURCES:
        return earliest_date is not None and earliest_date <= SHORT_HISTORY_AFTER
    else:
        return True


def has_false_capped_full_history_lock(
    conn: sqlite3.Connection, symbol: str, min_date: str | None
) -> bool:
    """True when `full_history_at` was falsely stamped by a capped-window provider (>2010-01-31)."""
    if min_date is None or min_date <= SHORT_HISTORY_AFTER:
        return False
    else:
        pass
    if store.full_history_at(conn, symbol) is None:
        return False
    else:
        pass
    row = conn.execute(
        "SELECT source FROM daily_bars WHERE symbol = ? ORDER BY date ASC LIMIT 1",
        (symbol,),
    ).fetchone()
    if row is None:
        return False
    else:
        return str(row[0]) in CAPPED_HISTORY_SOURCES


def unlock_false_capped_history(
    conn: sqlite3.Connection, symbol: str, min_date: str | None
) -> bool:
    """Clear a false `full_history_at` stamp originating from a capped provider (e.g. TLT 4Y LB)."""
    if not has_false_capped_full_history_lock(conn, symbol, min_date):
        return False
    else:
        conn.execute("UPDATE instruments SET full_history_at = NULL WHERE symbol = ?", (symbol,))
        return True


def _lb_fallback_allowed(conn: sqlite3.Connection) -> set[str]:
    """Core ETFs/tracked/watchlist and custom basket members eligible for budgeted LB fallback."""
    return set(tracked_symbols(conn)) | {
        member for members in BASKET_MEMBERS.values() for member in members
    }


def daily_bar_symbols(conn: sqlite3.Connection) -> list[str]:
    """Daily bar scope: fixed indices/sectors/macro plus active watchlist (excludes SPX bulk)."""
    return tracked_symbols(conn)


def spx_universe_symbols() -> tuple[str, ...]:
    """SPX constituents plus non-SPX tickers from custom tech baskets, in deterministic order."""
    loaded = json.loads(SPX_MEMBERS.read_text()) if SPX_MEMBERS.is_file() else []
    spx = [symbol for symbol in loaded if isinstance(symbol, str)]
    return build_universe(spx, BASKET_MEMBERS)
