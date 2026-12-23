"""FastAPI refresh router, Pydantic schemas, and backward-compatible pipeline facade.

Core ingestion, seam validation, dividend hydration, and catchup logic live in
`app.actions.pipeline.{common,seam,bars,datasets,orchestrator}` (v6.1 consolidation).
"""

from __future__ import annotations

from collections.abc import Set as AbstractSet
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.actions import massive_refresh
from app.actions.pipeline import (
    bars as _bars,
)
from app.actions.pipeline import (
    common as _common,
)
from app.actions.pipeline import (
    datasets as _datasets,
)
from app.actions.pipeline import (
    orchestrator as _orchestrator,
)
from app.actions.pipeline import (
    seam as _seam,
)
from app.actions.pipeline.bars import (
    compute_spx_latest_breadth_ratio,
    detect_internal_bar_gaps,
    heal_internal_bar_gaps,
    refresh_spx_bars,
    refresh_symbols,
)
from app.actions.pipeline.common import (
    DAILY_WORKERS,
    FLOW_WORKERS,
    LONGBRIDGE_AUTH_HINT,
    SPX_BREADTH_MIN_RATIO,
    SPX_DEFAULT_BACKFILL_LIMIT,
    SPX_DEFERRED_MESSAGE,
    SPX_LB_BREAKER_MESSAGE,
    YAHOO_BREAKER_MESSAGE,
    DailySource,
    Status,
    SymbolResult,
    _lb_fallback_allowed,
    daily_bar_symbols,
    has_blocking_failure,
)
from app.actions.pipeline.datasets import (
    _log_fred_rate_crosscheck,
    capture_flows,
    daily_flow_plan,
    dividend_eligible_symbols,
    pending_dividend_symbols,
    reconcile_edgar_symbols,
    refresh_cboe,
    refresh_cftc,
    refresh_cftc_tff,
    refresh_dividends,
    refresh_earnings,
    refresh_earnings_nasdaq,
    refresh_fed_rate_path,
    refresh_fundamentals,
    refresh_fundamentals_edgar,
    refresh_holdings,
    refresh_news_feeds,
    refresh_options_volume,
    refresh_series,
    refresh_shiller,
    refresh_squeezemetrics,
)
from app.actions.pipeline.orchestrator import (
    PipelineContext,
    SymbolRefreshRequest,
    SymbolRefreshResponse,
    finalize_freshness,
    refresh_catchup,
    refresh_single_symbols,
    refresh_weekly,
    unquarantine_symbols,
)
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
    squeezemetrics,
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
from app.screens import memo

router = APIRouter()

_DELEGATE_MODULES = (_bars, _common, _datasets, _orchestrator, _seam)


def __getattr__(name: str) -> object:
    """Backward-compatible PEP 562 facade delegating legacy helpers/constants to `pipeline/*`."""
    for mod in _DELEGATE_MODULES:
        if hasattr(mod, name):
            return getattr(mod, name)
        else:
            pass
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class RefreshItem(BaseModel):
    symbol: str
    status: Status
    new_bars: int
    message: str | None


class RefreshResponse(BaseModel):
    results: list[RefreshItem]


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
    shared_y_breaker = yahoo.YahooCircuitBreaker()
    results = refresh_symbols(
        conn,
        None,
        tracked_symbols(conn),
        now,
        source=bar_source,
        yahoo_http=yahoo_http,
        yahoo_breaker=shared_y_breaker,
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
    with squeezemetrics.client() as sm_http:
        results += refresh_squeezemetrics(conn, sm_http, now)
    div_targets = pending_dividend_symbols(conn)
    if div_targets:
        results += refresh_dividends(
            conn,
            yahoo_http,
            div_targets,
            now,
            breaker=shared_y_breaker,
            massive_http=massive_http,
        )
    else:
        pass
    materialize_baskets(conn, now.isoformat(timespec="seconds"))
    finalize_freshness(conn, results, now, include_spx=True, prune_stale_keys=True)
    memo.invalidate(conn, None)
    return _to_refresh_response(results)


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
    finalize_freshness(conn, results, now, include_spx=True)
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
    with squeezemetrics.client() as sm_http:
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
            squeezemetrics_http=sm_http,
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
    with holdings_free.client() as holdings_http:
        results = refresh_weekly(
            conn,
            holdings_http,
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
    finalize_freshness(conn, results, now, include_spx=False)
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


@router.post(
    "/api/data/refresh/macro-intel",
    operation_id="refreshMacroIntel",
    dependencies=[Depends(require_write_token)],
)
def refresh_macro_intel_endpoint(
    conn: Conn,
    yahoo_http: Yahoo,
    fred_http: Fred,
    cftc_http: Cftc,
    now: Now,
) -> RefreshResponse:
    """Refresh Wave 3 supplemental feeds: Fed rate path, CFTC TFF, news, and options PCR."""
    results = refresh_fed_rate_path(conn, fred_http, yahoo_http, now)
    results += refresh_cftc_tff(conn, cftc_http, now)
    results += refresh_news_feeds(conn, now)
    results += refresh_options_volume(conn, now)
    memo.invalidate(conn, "market")
    memo.invalidate(conn, "volatility")
    memo.invalidate(conn, "options")
    memo.invalidate(conn, "screen_radar")
    memo.invalidate(conn, "news")
    memo.invalidate(conn, "status")
    return _to_refresh_response(results)


__all__ = [
    "DAILY_WORKERS",
    "FLOW_WORKERS",
    "LONGBRIDGE_AUTH_HINT",
    "PipelineContext",
    "RefreshCatchupRequest",
    "RefreshDividendsRequest",
    "RefreshFlowsRequest",
    "RefreshFundamentalsRequest",
    "RefreshItem",
    "RefreshResponse",
    "RefreshSpxRequest",
    "RefreshWeeklyRequest",
    "SPX_BREADTH_MIN_RATIO",
    "SPX_DEFAULT_BACKFILL_LIMIT",
    "SPX_DEFERRED_MESSAGE",
    "SPX_LB_BREAKER_MESSAGE",
    "SymbolRefreshRequest",
    "SymbolRefreshResponse",
    "SymbolResult",
    "YAHOO_BREAKER_MESSAGE",
    "capture_flows",
    "cboe",
    "cftc",
    "cnbc",
    "compute_spx_latest_breadth_ratio",
    "daily_bar_symbols",
    "daily_flow_plan",
    "detect_internal_bar_gaps",
    "dividend_eligible_symbols",
    "edgar",
    "finalize_freshness",
    "fmp",
    "fred",
    "freshness",
    "has_blocking_failure",
    "heal_internal_bar_gaps",
    "holdings_free",
    "longbridge",
    "massive",
    "massive_refresh",
    "nasdaq",
    "pending_dividend_symbols",
    "reconcile_edgar_symbols",
    "refresh",
    "refresh_catchup",
    "refresh_catchup_endpoint",
    "refresh_cboe",
    "refresh_cftc",
    "refresh_cftc_tff",
    "refresh_dividends",
    "refresh_dividends_endpoint",
    "refresh_earnings",
    "refresh_earnings_nasdaq",
    "refresh_fed_rate_path",
    "refresh_flows_endpoint",
    "refresh_fundamentals",
    "refresh_fundamentals_edgar",
    "refresh_fundamentals_endpoint",
    "refresh_holdings",
    "refresh_macro_intel_endpoint",
    "refresh_news_feeds",
    "refresh_options_volume",
    "refresh_series",
    "refresh_shiller",
    "refresh_single_symbols",
    "refresh_spx_bars",
    "refresh_spx_endpoint",
    "refresh_squeezemetrics",
    "refresh_symbols",
    "refresh_symbols_endpoint",
    "refresh_weekly",
    "refresh_weekly_endpoint",
    "router",
    "shiller",
    "squeezemetrics",
    "store",
    "tracked_symbols",
    "unquarantine_symbols",
    "yahoo",
]
