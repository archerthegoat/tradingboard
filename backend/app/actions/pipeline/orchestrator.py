"""Unified refresh orchestrators: PipelineContext, catchup, weekly, unquarantine, single-symbol."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.actions.pipeline.bars import (
    _cumulative_split_adjust,
    _resync_dividends_after_clear,
    _yahoo_refresh_one,
    detect_internal_bar_gaps,
    heal_internal_bar_gaps,
    refresh_symbols,
)
from app.actions.pipeline.common import (
    CROSS_ASSET_36_SYMBOLS,
    NON_SEC_BASKET_SYMBOLS,
    SHORT_HISTORY_AFTER,
    DailySource,
    SymbolResult,
    _lb_fallback_allowed,
    _safe_error,
    has_false_capped_full_history_lock,
    refresh_override,
    spx_universe_symbols,
)
from app.actions.pipeline.datasets import (
    WEEKLY_HOLDINGS_ETFS,
    pending_dividend_symbols,
    refresh_cboe,
    refresh_cftc,
    refresh_dividends,
    refresh_earnings_nasdaq,
    refresh_fundamentals_edgar,
    refresh_holdings_free,
    refresh_series,
    refresh_shiller,
    refresh_squeezemetrics,
)
from app.actions.pipeline.seam import commit_ok_state
from app.actions.watchlist import SYMBOL as WATCHLIST_SYMBOL_RE
from app.data import (
    cboe,
    cnbc,
    edgar,
    fred,
    freshness,
    massive,
    nasdaq,
    shiller,
    squeezemetrics,
    store,
    yahoo,
)
from app.domain.bars import is_session_complete
from app.domain.calendar import expected_obs_date
from app.screens import memo
from app.universe import NON_STOCK_UNIVERSE

MAX_SINGLE_REFRESH_SYMBOLS = 5
TICKER_NEWS_TTL_SECONDS = 4 * 3600
SymbolRefreshScope = Literal["bars", "edgar", "calendar", "news"]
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
            raise ValueError("至少需要选择一个补拉范围（bars / edgar / calendar / news）")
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
    news_status: ScopeStatus = "skipped"
    news_count: int = 0
    message: str | None = None


class SymbolRefreshResponse(BaseModel):
    results: list[SymbolRefreshItem]
    calendar_status: ScopeStatus = "skipped"
    calendar_count: int = 0
    calendar_message: str | None = None


class PipelineContext:
    """Shared client lifecycle (`ExitStack`) and run-scoped `YahooCircuitBreaker`."""

    def __init__(self, *, max_yahoo_429: int = yahoo.MAX_CONSECUTIVE_429) -> None:
        self._stack = ExitStack()
        self.yahoo_breaker = yahoo.YahooCircuitBreaker(max_consecutive=max_yahoo_429)
        self.clients: dict[str, httpx.Client | None] = {}

    def __enter__(self) -> PipelineContext:
        self._stack.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return bool(self._stack.__exit__(exc_type, exc, tb))

    def open(
        self, name: str, factory: Callable[[], httpx.Client], *, enabled: bool = True
    ) -> httpx.Client | None:
        if not enabled:
            self.clients[name] = None
            return None
        else:
            if name not in self.clients or self.clients[name] is None:
                self.clients[name] = self._stack.enter_context(factory())
            else:
                pass
            return self.clients[name]


def finalize_freshness(
    conn: sqlite3.Connection,
    results: list[SymbolResult],
    now: datetime,
    *,
    include_spx: bool = False,
    prune_stale_keys: bool = False,
    bump_generation: bool = True,
) -> freshness.FreshnessSnapshot:
    """Record fetch errors, evaluate & persist freshness snapshot, bump generation, and commit."""
    if results:
        freshness.record_fetch_errors(conn, results, now)
    else:
        pass
    snap = freshness.evaluate_freshness(conn, now, include_spx=include_spx)
    freshness.persist_freshness(conn, snap, now, prune_stale_keys=prune_stale_keys)
    if bump_generation:
        store.bump_generation(conn)
    else:
        pass
    conn.commit()
    return snap


def _keep(pull: Callable[[], None]) -> None:
    try:
        pull()
    except (httpx.HTTPError, ValueError, KeyError):
        return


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
    yahoo_breaker: yahoo.YahooCircuitBreaker | None = None,
    edgar_symbols: list[str] | tuple[str, ...] | None = None,
    holdings_etfs: list[str] | tuple[str, ...] | None = None,
    enable_yahoo_estimates: bool | None = None,
    shiller_http: httpx.Client | None = None,
    dividend_symbols: list[str] | tuple[str, ...] | None = None,
    massive_http: httpx.Client | None = None,
    massive_stock_limiter: massive.MassiveRateLimiter | None = None,
) -> list[SymbolResult]:
    """Saturday weekly job: CFTC COT + Shiller CAPE + dividends + ETF holdings + SEC EDGAR."""
    active_y_breaker = yahoo.YahooCircuitBreaker() if yahoo_breaker is None else yahoo_breaker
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
            breaker=active_y_breaker,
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
            spx_fn = refresh_override("spx_universe_symbols", spx_universe_symbols)
            sweep = [
                sym
                for sym in dict.fromkeys([*watch, *spx_fn()])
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
            yahoo_breaker=active_y_breaker,
            enable_yahoo_estimates=enable_yahoo_estimates,
            skip_missing_cik=allow_skip_cik,
            strict_cik_symbols=set(watch),
        )
    else:
        pass
    finalize_freshness(conn, results, now, include_spx=False)
    return results + div_results


def _cross_asset_truncated_heads(conn: sqlite3.Connection) -> list[str]:
    """Cross-asset ETFs whose bars exist but start after `2010-01-31` without valid full history."""
    truncated: list[str] = []
    cur = conn.cursor()
    cur.row_factory = None
    try:
        for sym in sorted(CROSS_ASSET_36_SYMBOLS):
            row = cur.execute(
                "SELECT date FROM daily_bars WHERE symbol = ? ORDER BY date ASC LIMIT 1", (sym,)
            ).fetchone()
            if row is None:
                continue
            else:
                pass
            min_day = str(row[0])
            if min_day > SHORT_HISTORY_AFTER and (
                store.full_history_at(conn, sym) is None
                or has_false_capped_full_history_lock(conn, sym, min_day)
            ):
                truncated.append(sym)
            else:
                pass
    finally:
        cur.close()
    return truncated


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
    squeezemetrics_http: httpx.Client | None = None,
    edgar_http: httpx.Client | None = None,
    edgar_limiter: edgar.EdgarRateLimiter | None = None,
) -> list[SymbolResult]:
    """Idempotently refresh lagging/missing/gapped bars, dividends, macro, IV, CFTC, and EDGAR."""
    from app.data.baskets import materialize_baskets

    snap = freshness.evaluate_freshness(conn, now)
    expected = snap.expected_session
    effective_catchup_source: DailySource = "massive" if source == "massive" else "yahoo"
    active_cnbc = cnbc_http if effective_catchup_source == "massive" else None
    active_y_breaker = yahoo.YahooCircuitBreaker() if yahoo_breaker is None else yahoo_breaker

    lagging_bars: list[str] = []
    lagging_dividends: list[str] = []
    lagging_fundamentals: list[str] = []
    need_fred = False
    need_shiller = False
    need_sm_keys: list[str] = []
    need_cboe = False
    need_cftc = False

    for item in snap.all_items:
        if item.state == "not_applicable" or (item.state == "quarantined" and not force):
            continue
        else:
            pass
        if item.key.startswith("DIV_"):
            if item.state in {"stale", "missing"}:
                div_sym = item.key.removeprefix("DIV_")
                if div_sym and div_sym not in lagging_dividends:
                    lagging_dividends.append(div_sym)
                else:
                    pass
            else:
                pass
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
        is_daily_sm = item.group == "macro" and item.key in squeezemetrics.SERIES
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
            or (behind_expected and (is_daily_bar or is_daily_fred or is_daily_sm or is_daily_iv))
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
        elif item.group == "macro" and item.key in squeezemetrics.SERIES:
            if item.key not in need_sm_keys:
                need_sm_keys.append(item.key)
            else:
                pass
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

    for trunc_sym in _cross_asset_truncated_heads(conn):
        if store.instrument_exists(conn, trunc_sym) and trunc_sym not in lagging_bars:
            lagging_bars.append(trunc_sym)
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
            yahoo_breaker=active_y_breaker,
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

    # Detect and heal multi-day internal holes in SPX/basket bars (e.g. 38-day breadth holes).
    if yahoo_http is not None or massive_http is not None:
        internal_gaps = detect_internal_bar_gaps(conn)
        if internal_gaps:
            results += heal_internal_bar_gaps(
                conn,
                internal_gaps,
                now,
                source=effective_catchup_source,
                massive_http=massive_http,
                yahoo_http=yahoo_http,
                massive_stock_limiter=massive_stock_limiter,
                yahoo_limiter=yahoo_limiter,
                yahoo_breaker=active_y_breaker,
            )
        else:
            pass
    else:
        pass

    # Hydrate missing/stale Cross-Asset ETF dividends (only when symbol has stored bars,
    # always passing `massive_http` fallback so cloud Yahoo 429 falls back cleanly).
    if lagging_dividends and (yahoo_http is not None or massive_http is not None):
        div_targets = pending_dividend_symbols(conn, lagging_dividends, force=force)
        if div_targets:
            results += refresh_dividends(
                conn,
                yahoo_http,
                div_targets,
                now,
                force=force,
                limiter=yahoo_limiter,
                breaker=active_y_breaker,
                massive_http=massive_http,
                massive_stock_limiter=massive_stock_limiter,
            )
        else:
            pass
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
    if need_sm_keys and squeezemetrics_http is not None:
        results += refresh_squeezemetrics(conn, squeezemetrics_http, now, keys=need_sm_keys)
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
            yahoo_breaker=active_y_breaker,
        )
    else:
        pass

    if results:
        materialize_baskets(conn, now.isoformat(timespec="seconds"))
    else:
        pass
    finalize_freshness(conn, results, now, include_spx=True, prune_stale_keys=True)
    return results


# ---------------------------------------------------------------------------
# Quarantine clearing & unified healer (supports BOTH `daily_bars` AND `series_points`)
# ---------------------------------------------------------------------------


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
            adjusted_pre = _cumulative_split_adjust(pre_window, pending_splits, window_bars[0].date)
        else:
            adjusted_pre = [pre_window[d] for d in sorted(pre_window)]
        store.replace_bars(conn, symbol, [*adjusted_pre, *window_bars], "massive", fetched_at)
    else:
        store.replace_bars(conn, symbol, window_bars, "massive", fetched_at)

    store.clear_dividends(conn, symbol)
    commit_ok_state(conn, symbol, "massive", window_bars[-1].date, now)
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
    new_bars = sum(1 for b in window_bars if b.date not in stored)
    return SymbolResult(symbol, "revised", new_bars, "解除隔离并由 Massive 权威窗口重写校准")


def _heal_series_quarantined(
    conn: sqlite3.Connection,
    key: str,
    now: datetime,
    *,
    eff_source: DailySource,
    fred_http: httpx.Client | None,
    cboe_http: httpx.Client | None,
    cnbc_http: httpx.Client | None,
    shiller_http: httpx.Client | None,
    squeezemetrics_http: httpx.Client | None = None,
) -> SymbolResult:
    """Heal a quarantined `series_points` key (FRED/CNBC `US2Y`, CBOE IV, Shiller, SM GEX/DIX)."""
    if key in fred.SERIES:
        if fred_http is None and not (key in cnbc.SERIES_SYMBOLS and cnbc_http is not None):
            return SymbolResult(key, "failed", 0, "未配置 FRED/CNBC 序列客户端，跳过序列修复")
        else:
            pass
        active_cnbc = cnbc_http if eff_source == "massive" else None
        if fred_http is not None:
            batch = refresh_series(
                conn, fred_http, now, cnbc_http=active_cnbc, force=True, keys=[key]
            )
            return batch[0] if batch else SymbolResult(key, "failed", 0, "未返回序列修复结果")
        else:
            assert cnbc_http is not None
            from app.actions.pipeline.seam import _refresh_cnbc_us2y_series

            res = _refresh_cnbc_us2y_series(conn, None, cnbc_http, now, force=True)
            return (
                res
                if res is not None
                else SymbolResult(key, "failed", 0, "CNBC 序列修复未返回有效数据")
            )
    elif key in cboe.SERIES:
        if cboe_http is None:
            return SymbolResult(key, "failed", 0, "未配置 CBOE 客户端，跳过序列修复")
        else:
            batch = refresh_cboe(conn, cboe_http, now, keys=[key])
            return batch[0] if batch else SymbolResult(key, "failed", 0, "未返回 CBOE 修复结果")
    elif key == shiller.SERIES_KEY:
        if shiller_http is None:
            return SymbolResult(key, "failed", 0, "未配置 Shiller 客户端，跳过序列修复")
        else:
            batch = refresh_shiller(conn, shiller_http, now, force=True)
            return batch[0] if batch else SymbolResult(key, "failed", 0, "未返回 Shiller 修复结果")
    elif key in squeezemetrics.SERIES:
        if squeezemetrics_http is None:
            return SymbolResult(
                key,
                "failed",
                0,
                "未配置 SqueezeMetrics 客户端，跳过序列修复",
                non_blocking=True,
            )
        else:
            batch = refresh_squeezemetrics(conn, squeezemetrics_http, now, keys=[key], force=True)
            return (
                batch[0]
                if batch
                else SymbolResult(key, "failed", 0, "未返回 SqueezeMetrics 修复结果")
            )
    else:
        return SymbolResult(key, "failed", 0, "未登记的标的，仅清除隔离状态，跳过行情重拉")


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
    shiller_http: httpx.Client | None = None,
    squeezemetrics_http: httpx.Client | None = None,
    massive_stock_limiter: massive.MassiveRateLimiter | None = None,
    massive_fx_limiter: massive.MassiveRateLimiter | None = None,
    yahoo_limiter: yahoo.YahooRateLimiter | None = None,
    yahoo_breaker: yahoo.YahooCircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, object]:
    """Clear sticky `quarantined` state in `dataset_freshness` and optionally heal bars/series."""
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
            if (
                upper in freshness_map
                or store.instrument_exists(conn, upper)
                or upper in fred.SERIES
            ):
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
                res = _heal_series_quarantined(
                    conn,
                    key,
                    ts_now,
                    eff_source=eff_source,
                    fred_http=fred_http,
                    cboe_http=cboe_http,
                    cnbc_http=cnbc_http,
                    shiller_http=shiller_http,
                    squeezemetrics_http=squeezemetrics_http,
                )
            elif (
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


# ---------------------------------------------------------------------------
# On-demand 1..5 stock symbol validation & refresh
# ---------------------------------------------------------------------------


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
    news_status: ScopeStatus = "skipped",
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
    elif (
        bars_status == "updated"
        or edgar_status == "updated"
        or calendar_status == "updated"
        or news_status == "updated"
    ):
        return "updated"
    else:
        return "unchanged"


def _refresh_symbol_lb_news(
    conn: sqlite3.Connection,
    sym: str,
    now: datetime,
    *,
    force: bool,
    lb_news_runner: Callable[[list[str]], str] | None = None,
) -> tuple[ScopeStatus, int, str | None, bool]:
    """Fetch & upsert Longbridge ticker news with 4h TTL dedup and non-fatal offline fallback."""
    from app.data import news_feeds
    from app.screens.news import MAX_TTL_DAYS

    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    if not force:
        row = conn.execute(
            "SELECT MAX(ingested_at) FROM news_briefs "
            "WHERE scope = 'ticker' AND symbol = ? AND source_name = 'Longbridge News'",
            (sym,),
        ).fetchone()
        latest_ing = str(row[0]).strip() if row is not None and row[0] else ""
        if latest_ing:
            iso_cand = latest_ing[:-1] + "+00:00" if latest_ing.endswith(("Z", "z")) else latest_ing
            try:
                ing_dt = datetime.fromisoformat(iso_cand)
                ing_utc = (
                    ing_dt.replace(tzinfo=UTC) if ing_dt.tzinfo is None else ing_dt.astimezone(UTC)
                )
                age_sec = (now_utc - ing_utc).total_seconds()
                if 0.0 <= age_sec < TICKER_NEWS_TTL_SECONDS:
                    return "unchanged", 0, "4h 内已缓存 Longbridge 个股快讯", False
                else:
                    pass
            except ValueError:
                pass
        else:
            pass
    else:
        pass

    try:
        prepared = news_feeds.fetch_longbridge_ticker_news_prepared(
            sym, now_utc, run=lb_news_runner
        )
    except Exception as exc:
        return (
            "skipped",
            0,
            f"Longbridge 个股快讯暂不可用（已优雅跳过）：{_safe_error(exc)}",
            False,
        )

    if not prepared:
        return "unchanged", 0, None, False
    else:
        pass

    ingested_iso = now_utc.isoformat(timespec="seconds").replace("+00:00", "Z")
    expires_iso = (
        (now_utc + timedelta(days=MAX_TTL_DAYS))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    db_rows = [
        {
            "dedup_hash": entry.dedup_hash,
            "scope": entry.brief.scope,
            "symbol": entry.brief.symbol,
            "pillar": entry.brief.pillar,
            "catalyst_type": entry.brief.catalyst_type,
            "sentiment": int(entry.brief.sentiment),
            "importance": int(entry.brief.importance),
            "title": entry.brief.title,
            "summary": entry.brief.summary,
            "tags_json": json.dumps(entry.brief.tags, ensure_ascii=False, separators=(",", ":")),
            "source_name": entry.brief.source_name,
            "source_url": entry.brief.source_url,
            "published_at": entry.brief.published_at,
            "ingested_at": ingested_iso,
            "expires_at": expires_iso,
            "title_en": entry.title_en,
            "summary_en": entry.summary_en,
            "lang": entry.lang,
            "translated_at": entry.translated_at,
        }
        for entry in prepared
    ]
    inserted, _updated, _ = store.upsert_news_briefs(conn, db_rows)
    conn.commit()
    status_out: ScopeStatus = "updated" if inserted > 0 else "unchanged"
    return status_out, len(db_rows), f"个股快讯 {len(db_rows)} 条", True


def _rejected_item(
    conn: sqlite3.Connection,
    sym: str,
    *,
    mapped_kind: str | None,
    name: str | None,
    instrument_type: str | None,
    detail: str,
) -> tuple[SymbolRefreshItem, bool]:
    rolled_back, mutated = _rollback_non_stock_symbol(conn, sym, mapped_kind=mapped_kind, name=name)
    suffix = "，已自动移出观察池" if rolled_back else ""
    return (
        SymbolRefreshItem(
            symbol=sym,
            status="rejected",
            validated_stock=False,
            rolled_back=rolled_back,
            instrument_type=instrument_type,
            name=name,
            message=f"{detail}{suffix}",
        ),
        mutated,
    )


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
    lb_news_runner: Callable[[list[str]], str] | None = None,
) -> SymbolRefreshResponse:
    """Validate and refresh 1..5 individual stock symbols on demand."""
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
    want_news = "news" in scope_set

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
            kind_label = existing_kind or "指数/ETF/宏观"
            items[sym], mut = _rejected_item(
                conn,
                sym,
                mapped_kind=None,
                name=existing_name,
                instrument_type=existing_kind or "NON_STOCK",
                detail=f"{sym} 非个股（类型={kind_label}），观察池仅支持个股",
            )
            mutated_any = mutated_any or mut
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
                items[sym], mut = _rejected_item(
                    conn,
                    sym,
                    mapped_kind=None,
                    name=None,
                    instrument_type=None,
                    detail=f"{sym} 未在 Massive 找到（HTTP 404），非有效美股个股",
                )
                mutated_any = mutated_any or mut
                continue
            elif not massive.is_equity_reference(ref):
                kind_desc = ref.ticker_type or ref.market or "unknown"
                items[sym], mut = _rejected_item(
                    conn,
                    sym,
                    mapped_kind=_massive_non_stock_kind(ref),
                    name=ref.name,
                    instrument_type=kind_desc,
                    detail=(
                        f"{sym} 非个股（Massive 类型={kind_desc}，active={ref.active}），"
                        "观察池仅支持个股"
                    ),
                )
                mutated_any = mutated_any or mut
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
                items[sym], mut = _rejected_item(
                    conn,
                    sym,
                    mapped_kind=None,
                    name=None,
                    instrument_type=None,
                    detail=f"{sym} 未在 Yahoo 找到，非有效美股个股",
                )
                mutated_any = mutated_any or mut
                continue
            elif not yahoo.is_equity_meta(meta):
                kind_desc = meta.instrument_type or "unknown"
                items[sym], mut = _rejected_item(
                    conn,
                    sym,
                    mapped_kind=_yahoo_non_stock_kind(meta),
                    name=meta.name,
                    instrument_type=kind_desc,
                    detail=f"{sym} 非个股（Yahoo 类型={kind_desc}），观察池仅支持个股",
                )
                mutated_any = mutated_any or mut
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
    news_by_sym: dict[str, tuple[ScopeStatus, int, str | None]] = {}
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
        if want_edgar and edgar_http is not None:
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
        if want_news:
            for sym in valid_symbols:
                n_st, n_cnt, n_msg, n_mut = _refresh_symbol_lb_news(
                    conn, sym, now, force=force, lb_news_runner=lb_news_runner
                )
                news_by_sym[sym] = (n_st, n_cnt, n_msg)
                mutated_any = mutated_any or n_mut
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
        edgar_status: ScopeStatus = edgar_res.status if edgar_res is not None else "skipped"
        edgar_facts_count = edgar_res.new_bars if edgar_res is not None else 0
        news_st, news_cnt, news_msg = news_by_sym.get(sym, ("skipped", 0, None))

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
        if news_msg:
            msg_parts.append(news_msg)
        else:
            pass

        overall = _combine_symbol_status(
            want_bars=want_bars,
            want_edgar=want_edgar,
            want_calendar=want_calendar,
            bars_status=bars_status,
            edgar_status=edgar_status,
            calendar_status=calendar_status,
            news_status=news_st,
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
            news_status=news_st,
            news_count=news_cnt,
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
        memo.invalidate(conn, "news")
        memo.invalidate(conn, "quick-fact")
    else:
        pass

    return SymbolRefreshResponse(
        results=[items[sym] for sym in ordered],
        calendar_status=calendar_status,
        calendar_count=calendar_count,
        calendar_message=calendar_message,
    )
