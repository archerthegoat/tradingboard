"""Refresh stored data: `make refresh` (EOD bars + dividends + FRED + CBOE + CFTC + flows),
`make refresh-spx`, `--catchup`, `--weekly`, `--dividends`, `--fundamentals`, `--flows-only`.

Uses unified `PipelineContext` + shared `YahooCircuitBreaker` with Massive dividend fallback,
`edgar_http` catchup wiring, and SP500 >=95% breadth SLA gating.
"""

import argparse
import os
import sys
from contextlib import nullcontext
from datetime import UTC, datetime

from app.actions.massive_refresh import MASSIVE_NON_BLOCKING_KEYS
from app.actions.refresh import (
    DAILY_FLOW_MAX,
    DAILY_WORKERS,
    FLOW_WORKERS,
    LONGBRIDGE_AUTH_HINT,
    SPX_BREADTH_MIN_RATIO,
    SPX_DEFAULT_BACKFILL_LIMIT,
    SPX_DEFERRED_MESSAGE,
    SPX_LB_BREAKER_MESSAGE,
    YAHOO_BREAKER_MESSAGE,
    PipelineContext,
    _lb_fallback_allowed,
    capture_flows,
    compute_spx_latest_breadth_ratio,
    daily_bar_symbols,
    daily_flow_plan,
    dividend_eligible_symbols,
    finalize_freshness,
    has_blocking_failure,
    pending_dividend_symbols,
    reconcile_edgar_symbols,
    refresh_catchup,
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
    refresh_spx_bars,
    refresh_squeezemetrics,
    refresh_symbols,
    refresh_weekly,
)
from app.actions.watchlist import ensure_fixed
from app.data import (
    cboe,
    cftc,
    cnbc,
    edgar,
    fmp,
    fred,
    freshness,
    holdings_free,
    massive,
    nasdaq,
    shiller,
    squeezemetrics,
    store,
    yahoo,
)
from app.data.baskets import materialize_baskets
from app.db import connect
from app.universe import SECTOR_ETFS


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbols", nargs="*")
    parser.add_argument(
        "--spx",
        action="store_true",
        help="Incrementally refresh all SPX constituents and custom tech baskets",
    )
    parser.add_argument(
        "--catchup",
        action="store_true",
        help="Idempotently refresh only lagging or out-of-SLA datasets",
    )
    parser.add_argument(
        "--rebackfill-yahoo",
        action="store_true",
        help="One-time full Yahoo cutover for non-Yahoo series with overlap discrepancy report",
    )
    parser.add_argument(
        "--flows-only",
        action="store_true",
        help="Only capture latest-session Longbridge capital distribution",
    )
    parser.add_argument(
        "--fundamentals",
        action="store_true",
        help="Refresh valuation fundamentals via SEC EDGAR (default) or legacy FMP (--source fmp)",
    )
    parser.add_argument(
        "--weekly",
        action="store_true",
        help="Weekly refresh: CFTC COT, free issuer ETF holdings (SSGA), dividends, and EDGAR",
    )
    parser.add_argument(
        "--macro-intel",
        action="store_true",
        help="Wave 3 supplemental refresh: Fed rate path, CFTC TFF, news feeds, and options PCR",
    )
    parser.add_argument(
        "--macro-fallback",
        action="store_true",
        help="Refresh Yahoo-only macro/index symbols (RUT/MOVE/COPPER/GOLD/SILVER/YCA.L)",
    )
    parser.add_argument(
        "--reconcile-edgar",
        action="store_true",
        help="Print shadow reconciliation report comparing SEC EDGAR vs legacy FMP TTM (±1%%)",
    )
    parser.add_argument(
        "--source",
        choices=("massive", "yahoo", "auto", "longbridge", "fmp"),
        default=None,
        help=(
            "Daily bar source: auto-selects massive when MASSIVE_API_KEY is set, else yahoo "
            "(zero-FMP); explicit choices: massive, yahoo, longbridge, fmp, auto"
        ),
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Parallel worker count (defaults: 1 serial for --spx, 2 for --flows-only)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Refresh symbols even when already aligned with SPY's latest stored bar",
    )
    parser.add_argument(
        "--backfill-limit",
        type=int,
        default=SPX_DEFAULT_BACKFILL_LIMIT,
        help=(
            "Max short-history symbols (<260 bars) to backfill per --spx run "
            f"(default: {SPX_DEFAULT_BACKFILL_LIMIT})"
        ),
    )
    parser.add_argument(
        "--dividends",
        action="store_true",
        help="Sync split-adjusted cash dividends & coverage via Yahoo v8 with Massive fallback",
    )
    parser.add_argument(
        "--max-symbols",
        type=int,
        default=None,
        help="Optional max pending symbols to process in one --spx run (for batched resume)",
    )
    return parser


def _use_fmp(source: str) -> bool:
    return source in {"auto", "fmp"} and bool(os.environ.get("FMP_API_KEY", "").strip())


def report(title: str, results) -> None:
    print(f"-- {title}: {len(results)}")
    for r in results:
        print(f"{r.symbol:8} {r.status:9} new={r.new_bars:<5} {r.message or ''}")


def _report_discrepancies(discrepancies: list[dict[str, object]]) -> None:
    if not discrepancies:
        return
    else:
        pass
    print(f"-- yahoo overlap discrepancies: {len(discrepancies)}")
    for item in discrepancies:
        print(
            f"{str(item['symbol']):8} date={item['date']} "
            f"old({item['old_source']})={item['old_close']} new={item['new_close']} "
            f"diff={item['diff']} split={item['split_ratio']}"
        )


def _report_freshness(snap: freshness.FreshnessSnapshot) -> None:
    summary = " · ".join(f"{g.label} {g.fresh}/{g.total}({g.state})" for g in snap.groups)
    print(f"-- freshness expected={snap.expected_session}: {summary}")
    for item in snap.stale[:20]:
        print(
            f"   stale {item.group}:{item.key} state={item.state} "
            f"as_of={item.as_of} lag={item.lag_sessions}/{item.sla_sessions} "
            f"src={item.source} {item.last_error or ''}"
        )


def _report_flows(flows, total_planned: int) -> None:
    report("capital distribution", [r for r in flows if r.status == "failed"])
    updated_n = sum(r.status == "updated" for r in flows)
    unchanged_n = sum(r.status == "unchanged" for r in flows)
    non_blocking_failed = sum(r.status == "failed" and r.non_blocking for r in flows)
    cap_note = f" capped_at={DAILY_FLOW_MAX}" if total_planned >= DAILY_FLOW_MAX else ""
    print(
        f"capital distribution: updated={updated_n} unchanged={unchanged_n} "
        f"non_blocking_failed={non_blocking_failed} total={len(flows)}{cap_note}"
    )


def _now() -> datetime:
    return datetime.now(UTC)


def _resolve_source(raw: str | None) -> str:
    if raw is not None:
        return raw
    elif massive.is_configured():
        return "massive"
    else:
        return "yahoo"


def _open_massive_or_error(source: str) -> tuple[object, bool]:
    """Return `(context_manager, ok)` for Massive client when `source == 'massive'`."""
    if source != "massive":
        return nullcontext(None), True
    else:
        try:
            return massive.client(), True
        except massive.MassiveConfigError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return nullcontext(None), False


def _optional_massive_ctx(source: str) -> tuple[object, bool]:
    """Require Massive when `source == 'massive'`; else open opportunistically if configured."""
    if source == "massive":
        return _open_massive_or_error(source)
    elif massive.is_configured():
        return massive.client(), True
    else:
        return nullcontext(None), True


def _run_macro_intel_block(conn, now: datetime) -> list:
    """Run all Wave 3 supplemental feeds strictly non-blocking."""
    with PipelineContext() as ctx:
        fr_http = ctx.open("fred", fred.client)
        y_http = ctx.open("yahoo", yahoo.client)
        cf_http = ctx.open("cftc", cftc.client)
        results = refresh_fed_rate_path(conn, fr_http, y_http, now)
        results += refresh_cftc_tff(conn, cf_http, now)
    results += refresh_news_feeds(conn, now)
    results += refresh_options_volume(conn, now)
    report("macro-intel (Fed path / CFTC TFF / News / Options PCR)", results)
    return results


def _sla_exclude_keys(source: str) -> frozenset[str]:
    if source == "massive":
        return MASSIVE_NON_BLOCKING_KEYS | freshness.NON_BLOCKING_SUPPLEMENTAL_KEYS
    else:
        return freshness.NON_BLOCKING_SUPPLEMENTAL_KEYS


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    source = _resolve_source(args.source)
    now = _now()
    conn = connect()
    try:
        ensure_fixed(conn, now)
        print(f"refresh at {now.isoformat(timespec='seconds')} source={source}")

        if args.flows_only:
            flow_targets, tail_flow_symbols = daily_flow_plan(conn)
            flows = capture_flows(
                conn,
                flow_targets,
                now,
                workers=args.workers if args.workers is not None else FLOW_WORKERS,
                skip_fresh=not args.force,
                non_blocking_symbols=tail_flow_symbols,
            )
            _report_flows(flows, len(flow_targets))
            return 1 if has_blocking_failure(flows) else 0
        else:
            pass

        if args.macro_intel:
            _run_macro_intel_block(conn, now)
            return 0
        else:
            pass

        if args.macro_fallback:
            macro_targets = [
                sym
                for sym in ("RUT", "MOVE", "COPPER", "GOLD", "SILVER", "YCA.L")
                if store.instrument_exists(conn, sym)
            ]
            with PipelineContext() as ctx:
                y_http = ctx.open("yahoo", yahoo.client)
                macro_results = refresh_symbols(
                    conn,
                    None,
                    macro_targets,
                    now=now,
                    source="yahoo",
                    yahoo_http=y_http,
                    yahoo_breaker=ctx.yahoo_breaker,
                    rebackfill_yahoo=args.rebackfill_yahoo,
                    lb_allowed_symbols=set(),
                )
            snap = finalize_freshness(conn, macro_results, now, include_spx=False)
            report("macro fallback (Yahoo proprietary tail)", macro_results)
            _report_freshness(snap)
            return 1 if any(r.status == "failed" for r in macro_results) else 0
        else:
            pass

        if args.catchup:
            m_ctx, ok = _optional_massive_ctx(source)
            if not ok:
                return 1
            else:
                pass
            cnbc_ctx = cnbc.client() if source == "massive" else nullcontext(None)
            edgar_ctx = edgar.client() if edgar.is_configured() else nullcontext(None)
            with (
                PipelineContext() as ctx,
                m_ctx as m_http,
                cnbc_ctx as cn_http,
                edgar_ctx as e_http,
            ):
                catchup_results = refresh_catchup(
                    conn,
                    ctx.open("yahoo", yahoo.client),
                    ctx.open("fred", fred.client),
                    ctx.open("cboe", cboe.client),
                    ctx.open("cftc", cftc.client),
                    now,
                    force=args.force,
                    source=source,  # type: ignore[arg-type]
                    massive_http=m_http,
                    cnbc_http=cn_http,
                    yahoo_breaker=ctx.yahoo_breaker,
                    shiller_http=ctx.open("shiller", shiller.client),
                    squeezemetrics_http=ctx.open("squeezemetrics", squeezemetrics.client),
                    edgar_http=e_http,
                )
            report("catchup", catchup_results)
            snap = freshness.evaluate_freshness(conn, now, include_spx=True)
            _report_freshness(snap)
            has_err = has_blocking_failure(catchup_results)
            sla_breach = freshness.has_sla_breach(snap, exclude_keys=_sla_exclude_keys(source))
            return 1 if has_err or sla_breach else 0
        else:
            pass

        use_fmp = _use_fmp(source)
        if args.reconcile_edgar:
            explicit = [s.strip().upper() for s in args.symbols if s.strip()]
            targets = explicit or store.watchlist_stocks(conn)
            rows = reconcile_edgar_symbols(conn, targets)
            print(f"-- EDGAR vs legacy FMP TTM reconciliation: {len(rows)}")
            for row in rows:
                rev_txt = (
                    f"{row.revenue_diff_pct:+.2f}%" if row.revenue_diff_pct is not None else "n/a"
                )
                ni_txt = (
                    f"{row.net_income_diff_pct:+.2f}%"
                    if row.net_income_diff_pct is not None
                    else "n/a"
                )
                verdict = "PASS" if row.passed else "DIFF"
                print(
                    f"{row.symbol:8} {verdict:4} end={row.aligned_period_end or 'n/a':10} "
                    f"rev={rev_txt:>8} ni={ni_txt:>8} {row.note or ''}"
                )
            return 0 if all(r.passed for r in rows) else 1
        else:
            pass

        if args.dividends:
            targets = [s.strip().upper() for s in args.symbols if s.strip()] or None
            m_ctx, ok = _optional_massive_ctx(source)
            if not ok:
                return 1
            else:
                pass
            with PipelineContext() as ctx, m_ctx as m_http:
                div_results = refresh_dividends(
                    conn,
                    ctx.open("yahoo", yahoo.client),
                    targets,
                    now,
                    force=args.force,
                    breaker=ctx.yahoo_breaker,
                    massive_http=m_http,
                )
            report("dividends (Yahoo events=div,split + Massive fallback)", div_results)
            return 1 if has_blocking_failure(div_results) else 0
        else:
            pass

        if args.weekly:
            edgar_ctx = edgar.client() if edgar.is_configured() else nullcontext(None)
            if not edgar.is_configured():
                print("INFO: SEC_USER_AGENT unset; skipping weekly EDGAR submissions sweep")
            else:
                pass
            m_ctx, ok = _optional_massive_ctx(source)
            if not ok:
                return 1
            else:
                pass
            with PipelineContext() as ctx, edgar_ctx as e_http, m_ctx as m_http:
                explicit_syms = [s.strip().upper() for s in args.symbols if s.strip()]
                eligible_etfs = set(dividend_eligible_symbols())
                div_targets = (
                    [s for s in explicit_syms if s in eligible_etfs] if explicit_syms else None
                )
                weekly_results = refresh_weekly(
                    conn,
                    ctx.open("holdings", holdings_free.client),
                    ctx.open("cftc", cftc.client),
                    e_http,
                    now,
                    force=args.force,
                    yahoo_http=ctx.open("yahoo", yahoo.client),
                    yahoo_breaker=ctx.yahoo_breaker,
                    edgar_symbols=explicit_syms or None,
                    enable_yahoo_estimates=yahoo.estimates_enabled(),
                    shiller_http=ctx.open("shiller", shiller.client),
                    dividend_symbols=div_targets,
                    massive_http=m_http,
                )
            report("weekly (CFTC + issuer holdings + EDGAR)", weekly_results)
            snap = freshness.evaluate_freshness(conn, now, include_spx=False)
            _report_freshness(snap)
            has_err = has_blocking_failure(weekly_results)
            pos_breach = freshness.has_sla_breach(snap, check_groups=("positioning",))
            return 1 if has_err or pos_breach else 0
        else:
            pass

        if args.fundamentals:
            explicit = [s.strip().upper() for s in args.symbols if s.strip()]
            targets = explicit or store.watchlist_stocks(conn)
            if source in {"fmp", "auto"}:
                fund_fmp = bool(os.environ.get("FMP_API_KEY", "").strip())
                fmp_ctx = fmp.client() if fund_fmp else nullcontext(None)
                with fmp_ctx as http:
                    fund_results = refresh_fundamentals(conn, http, targets, now, force=args.force)
                quota_warns = [r for r in fund_results if r.fmp_quota_limited]
                report(
                    "fundamentals (FMP legacy)",
                    [r for r in fund_results if not r.fmp_quota_limited],
                )
                if quota_warns:
                    report(
                        "WARNING: FMP fundamentals quota/key limit (stale data preserved)",
                        quota_warns,
                    )
                else:
                    pass
                return 1 if has_blocking_failure(fund_results) else 0
            else:
                try:
                    edgar_ctx = edgar.client()
                except edgar.SecConfigError as exc:
                    print(f"error: {exc}", file=sys.stderr)
                    return 1
                with PipelineContext() as ctx, edgar_ctx as e_http:
                    y_http = ctx.open("yahoo", yahoo.client, enabled=yahoo.estimates_enabled())
                    fund_results = refresh_fundamentals_edgar(
                        conn,
                        e_http,
                        targets,
                        now,
                        force=args.force,
                        yahoo_http=y_http,
                        yahoo_breaker=ctx.yahoo_breaker,
                    )
                snap = finalize_freshness(
                    conn, fund_results, now, include_spx=False, bump_generation=False
                )
                report("fundamentals (SEC EDGAR)", fund_results)
                _report_freshness(snap)
                return 1 if has_blocking_failure(fund_results) else 0
        else:
            pass

        if args.spx:
            if args.backfill_limit < 0:
                print("error: --backfill-limit must be >= 0", file=sys.stderr)
                return 2
            else:
                pass
            if args.max_symbols is not None and args.max_symbols < 0:
                print("error: --max-symbols must be >= 0", file=sys.stderr)
                return 2
            else:
                pass
            m_ctx, ok = _open_massive_or_error(source)
            if not ok:
                return 1
            else:
                pass
            discrepancies: list[dict[str, object]] = []
            with PipelineContext() as ctx, m_ctx as m_http:
                fmp_http = ctx.open("fmp", fmp.client, enabled=use_fmp)
                y_http = ctx.open("yahoo", yahoo.client, enabled=source in {"yahoo", "massive"})
                spx_results = refresh_spx_bars(
                    conn,
                    fmp_http,
                    now,
                    source=source,  # type: ignore[arg-type]
                    workers=args.workers if args.workers is not None else DAILY_WORKERS,
                    force=args.force,
                    backfill_limit=args.backfill_limit,
                    max_symbols=args.max_symbols,
                    yahoo_http=y_http,
                    yahoo_breaker=ctx.yahoo_breaker,
                    rebackfill_yahoo=args.rebackfill_yahoo,
                    discrepancies=discrepancies,
                    massive_http=m_http,
                )
            updated = sum(r.status in {"updated", "revised"} for r in spx_results)
            deferred = sum(
                r.status == "unchanged" and r.message == SPX_DEFERRED_MESSAGE for r in spx_results
            )
            unchanged = sum(
                r.status == "unchanged" and r.message != SPX_DEFERRED_MESSAGE for r in spx_results
            )
            failed_items = [r for r in spx_results if r.status == "failed"]
            blocking_failed = [
                r for r in failed_items if not r.non_blocking and not r.fmp_quota_limited
            ]
            print(
                f"-- spx universe: total={len(spx_results)} updated={updated} "
                f"unchanged={unchanged} deferred={deferred} failed={len(failed_items)}"
            )
            report("spx failures", failed_items)
            _report_discrepancies(discrepancies)
            snap = finalize_freshness(
                conn, spx_results, now, include_spx=True, prune_stale_keys=True
            )
            _report_freshness(snap)
            fatal_spx = any(
                (r.message or "")
                in {LONGBRIDGE_AUTH_HINT, SPX_LB_BREAKER_MESSAGE, YAHOO_BREAKER_MESSAGE}
                for r in blocking_failed
            )
            exclude = MASSIVE_NON_BLOCKING_KEYS if source == "massive" else frozenset()
            breadth_ratio = compute_spx_latest_breadth_ratio(
                conn, snap.expected_session, [r.symbol for r in spx_results]
            )
            breadth_breach = breadth_ratio is not None and breadth_ratio < SPX_BREADTH_MIN_RATIO
            spx_sla_breach = (
                source in {"yahoo", "massive"}
                and args.max_symbols is None
                and (
                    breadth_breach
                    or (
                        deferred == 0
                        and freshness.has_sla_breach(
                            snap, check_groups=("bars",), exclude_keys=exclude
                        )
                    )
                )
            )
            return 1 if fatal_spx or (blocking_failed and updated == 0) or spx_sla_breach else 0
        else:
            pass

        if args.symbols:
            m_ctx, ok = _open_massive_or_error(source)
            if not ok:
                return 1
            else:
                pass
            with PipelineContext() as ctx, m_ctx as m_http:
                y_http = ctx.open("yahoo", yahoo.client, enabled=source in {"yahoo", "massive"})
                results = refresh_symbols(
                    conn,
                    ctx.open("fmp", fmp.client, enabled=use_fmp),
                    args.symbols,
                    now=now,
                    source=source,  # type: ignore[arg-type]
                    yahoo_http=y_http,
                    yahoo_breaker=ctx.yahoo_breaker,
                    rebackfill_yahoo=args.rebackfill_yahoo,
                    massive_http=m_http,
                    fred_http=ctx.open("fred", fred.client, enabled=source == "massive"),
                    cboe_http=ctx.open("cboe", cboe.client, enabled=source == "massive"),
                    cnbc_http=ctx.open("cnbc", cnbc.client, enabled=source == "massive"),
                    lb_allowed_symbols=_lb_fallback_allowed(conn),
                    force=args.force,
                )
            materialize_baskets(conn, now.isoformat(timespec="seconds"))
            report("bars", results)
            return 1 if has_blocking_failure(results) else 0
        else:
            pass

        # Default EOD run: core bars + Nasdaq earnings + FRED/CNBC + Shiller + CBOE + CFTC +
        # dividends (with Massive fallback) + Longbridge flows.
        symbols = daily_bar_symbols(conn)
        holdings = []
        core = []
        earnings_note: list = []
        m_ctx, ok = _optional_massive_ctx(source)
        if not ok:
            return 1
        else:
            pass

        with PipelineContext() as ctx, m_ctx as m_http:
            fr_http = ctx.open("fred", fred.client)
            cb_http = ctx.open("cboe", cboe.client)
            cf_http = ctx.open("cftc", cftc.client)
            sh_http = ctx.open("shiller", shiller.client)
            cn_http = ctx.open("cnbc", cnbc.client, enabled=source == "massive")
            y_http = ctx.open("yahoo", yahoo.client, enabled=source in {"massive", "yahoo"})

            if source == "massive":
                core = refresh_symbols(
                    conn,
                    None,
                    symbols,
                    now=now,
                    source="massive",
                    yahoo_http=y_http,
                    yahoo_breaker=ctx.yahoo_breaker,
                    massive_http=m_http,
                    fred_http=fr_http,
                    cboe_http=cb_http,
                    cnbc_http=cn_http,
                    lb_allowed_symbols=_lb_fallback_allowed(conn),
                    force=args.force,
                )
                earnings_note.append(
                    refresh_earnings_nasdaq(conn, ctx.open("nasdaq", nasdaq.client), now)
                )
            elif source == "yahoo":
                core = refresh_symbols(
                    conn,
                    None,
                    symbols,
                    now=now,
                    source="yahoo",
                    yahoo_http=y_http,
                    yahoo_breaker=ctx.yahoo_breaker,
                    rebackfill_yahoo=args.rebackfill_yahoo,
                    force=args.force,
                )
                earnings_note.append(
                    refresh_earnings_nasdaq(conn, ctx.open("nasdaq", nasdaq.client), now)
                )
            else:
                fmp_http = ctx.open("fmp", fmp.client, enabled=use_fmp)
                holdings = refresh_holdings(conn, fmp_http, SECTOR_ETFS, now)
                holdings_429 = any(
                    r.fmp_quota_limited and "429" in (r.message or "") for r in holdings
                )
                effective_source = "longbridge" if (not use_fmp or holdings_429) else source
                core = refresh_symbols(
                    conn,
                    fmp_http,
                    symbols,
                    now=now,
                    source=effective_source,  # type: ignore[arg-type]
                )
                core_429 = any(r.fmp_quota_limited and "429" in (r.message or "") for r in core)
                if fmp_http is not None and not holdings_429 and not core_429:
                    refresh_earnings(conn, fmp_http, now)
                else:
                    pass

            core += refresh_series(conn, fr_http, now, cnbc_http=cn_http, force=args.force)
            core += refresh_shiller(conn, sh_http, now, force=args.force)
            core += refresh_cboe(conn, cb_http, now)
            core += refresh_cftc(conn, cf_http, now)
            core += refresh_squeezemetrics(
                conn, ctx.open("squeezemetrics", squeezemetrics.client), now
            )

            if source in {"massive", "yahoo"}:
                div_targets = pending_dividend_symbols(conn, force=args.force)
                if div_targets:
                    core += refresh_dividends(
                        conn,
                        y_http,
                        div_targets,
                        now,
                        force=args.force,
                        breaker=ctx.yahoo_breaker,
                        massive_http=m_http,
                    )
                else:
                    pass
            else:
                pass

        flow_targets, tail_flow_symbols = daily_flow_plan(conn)
        flows = capture_flows(conn, flow_targets, now, non_blocking_symbols=tail_flow_symbols)
        materialize_baskets(conn, now.isoformat(timespec="seconds"))

        snap = finalize_freshness(conn, holdings + core, now, include_spx=False)

        quota_warnings = [r for r in holdings + core if r.fmp_quota_limited]
        if holdings:
            report("ETF holdings", [r for r in holdings if not r.fmp_quota_limited])
        else:
            pass
        if earnings_note:
            report("earnings calendar (unofficial Nasdaq)", earnings_note)
        else:
            pass
        report("lists, tracked and macro", [r for r in core if not r.fmp_quota_limited])
        if quota_warnings:
            warn_title = (
                "WARNING: FMP disabled or FMP_API_KEY unset (stale data preserved)"
                if not use_fmp
                else "WARNING: FMP 402/429 quota/plan limit (stale data preserved)"
            )
            report(warn_title, quota_warnings)
        else:
            pass
        _report_flows(flows, len(flow_targets))
        _report_freshness(snap)

        failed = has_blocking_failure(holdings + core)
        flow_failed = has_blocking_failure(flows)
        sla_breach = source in {"yahoo", "massive"} and freshness.has_sla_breach(
            snap, exclude_keys=_sla_exclude_keys(source)
        )
        return 1 if failed or flow_failed or sla_breach else 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
