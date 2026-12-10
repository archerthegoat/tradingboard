"""Refresh stored data: `make refresh` for zero-FMP daily refresh (Yahoo v8 + FRED + CBOE + CFTC
+ Longbridge flows), `make refresh SYMBOLS="MU SPX"` for specific bars, `make refresh-spx` for
the full SPX + custom basket momentum universe, or `--catchup` for idempotent SLA gap fill.

Default `--source yahoo` makes zero FMP API calls even when `FMP_API_KEY` is present in `.env`.
Exit codes reflect both fetch failures and per-dataset freshness SLAs (`dataset_freshness`).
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
    SPX_DEFAULT_BACKFILL_LIMIT,
    SPX_DEFERRED_MESSAGE,
    SPX_LB_BREAKER_MESSAGE,
    YAHOO_BREAKER_MESSAGE,
    _lb_fallback_allowed,
    capture_flows,
    daily_bar_symbols,
    daily_flow_plan,
    dividend_eligible_symbols,
    has_blocking_failure,
    reconcile_edgar_symbols,
    refresh_catchup,
    refresh_cboe,
    refresh_cftc,
    refresh_dividends,
    refresh_earnings,
    refresh_earnings_nasdaq,
    refresh_fundamentals,
    refresh_fundamentals_edgar,
    refresh_holdings,
    refresh_series,
    refresh_shiller,
    refresh_spx_bars,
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
        help="Weekly refresh: CFTC COT, free issuer ETF holdings (SSGA), and EDGAR sweep",
    )
    parser.add_argument(
        "--macro-fallback",
        action="store_true",
        help=(
            "Refresh Yahoo-only proprietary macro/index symbols (RUT/MOVE/COPPER/GOLD/SILVER/YCA.L)"
        ),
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
        help="Sync split-adjusted cash dividends & coverage via Yahoo v8 (non-blocking on 429)",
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
            report("capital distribution", [r for r in flows if r.status == "failed"])
            updated_n = sum(r.status == "updated" for r in flows)
            unchanged_n = sum(r.status == "unchanged" for r in flows)
            non_blocking_failed = sum(r.status == "failed" and r.non_blocking for r in flows)
            cap_note = f" capped_at={DAILY_FLOW_MAX}" if len(flow_targets) >= DAILY_FLOW_MAX else ""
            print(
                f"capital distribution: updated={updated_n} "
                f"unchanged={unchanged_n} non_blocking_failed={non_blocking_failed} "
                f"total={len(flows)}{cap_note}"
            )
            flow_failed = has_blocking_failure(flows)
            return 1 if flow_failed else 0
        else:
            pass

        if args.macro_fallback:
            macro_targets = [
                sym
                for sym in ("RUT", "MOVE", "COPPER", "GOLD", "SILVER", "YCA.L")
                if store.instrument_exists(conn, sym)
            ]
            with yahoo.client() as y_http:
                macro_results = refresh_symbols(
                    conn,
                    None,
                    macro_targets,
                    now=now,
                    source="yahoo",
                    yahoo_http=y_http,
                    rebackfill_yahoo=args.rebackfill_yahoo,
                    lb_allowed_symbols=set(),
                )
            freshness.record_fetch_errors(conn, macro_results, now)
            snap = freshness.evaluate_freshness(conn, now, include_spx=False)
            freshness.persist_freshness(conn, snap, now)
            store.bump_generation(conn)
            conn.commit()
            report("macro fallback (Yahoo proprietary tail)", macro_results)
            _report_freshness(snap)
            return 1 if any(r.status == "failed" for r in macro_results) else 0
        else:
            pass

        if args.catchup:
            m_ctx, ok = _open_massive_or_error(source)
            if not ok:
                return 1
            else:
                pass
            cnbc_ctx = cnbc.client() if source == "massive" else nullcontext(None)
            with (
                m_ctx as m_http,
                yahoo.client() as y_http,
                fred.client() as fr_http,
                cboe.client() as cb_http,
                cftc.client() as cf_http,
                cnbc_ctx as cn_http,
                shiller.client() as sh_http,
            ):
                catchup_results = refresh_catchup(
                    conn,
                    y_http,
                    fr_http,
                    cb_http,
                    cf_http,
                    now,
                    force=args.force,
                    source=source,  # type: ignore[arg-type]
                    massive_http=m_http,
                    cnbc_http=cn_http,
                    shiller_http=sh_http,
                )
            report("catchup", catchup_results)
            snap = freshness.evaluate_freshness(conn, now, include_spx=True)
            _report_freshness(snap)
            has_err = has_blocking_failure(catchup_results)
            exclude = (
                MASSIVE_NON_BLOCKING_KEYS | freshness.NON_BLOCKING_SUPPLEMENTAL_KEYS
                if source == "massive"
                else freshness.NON_BLOCKING_SUPPLEMENTAL_KEYS
            )
            sla_breach = freshness.has_sla_breach(snap, exclude_keys=exclude)
            return 1 if has_err or sla_breach else 0
        else:
            pass

        use_fmp = _use_fmp(source)
        if args.reconcile_edgar:
            targets = [s.strip().upper() for s in args.symbols if s.strip()]
            if not targets:
                targets = store.watchlist_stocks(conn)
            else:
                pass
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
            with yahoo.client() as y_http:
                div_results = refresh_dividends(conn, y_http, targets, now, force=args.force)
            report("dividends (Yahoo events=div,split)", div_results)
            return 1 if has_blocking_failure(div_results) else 0
        else:
            pass

        if args.weekly:
            edgar_ctx = edgar.client() if edgar.is_configured() else nullcontext(None)
            if not edgar.is_configured():
                print("INFO: SEC_USER_AGENT unset; skipping weekly EDGAR submissions sweep")
            else:
                pass
            with (
                holdings_free.client() as h_http,
                cftc.client() as cf_http,
                edgar_ctx as e_http,
                yahoo.client() as y_http,
                shiller.client() as sh_http,
            ):
                explicit_syms = [s.strip().upper() for s in args.symbols if s.strip()]
                eligible_etfs = set(dividend_eligible_symbols())
                div_targets = (
                    [s for s in explicit_syms if s in eligible_etfs] if explicit_syms else None
                )
                weekly_results = refresh_weekly(
                    conn,
                    h_http,
                    cf_http,
                    e_http,
                    now,
                    force=args.force,
                    yahoo_http=y_http,
                    edgar_symbols=explicit_syms or None,
                    enable_yahoo_estimates=yahoo.estimates_enabled(),
                    shiller_http=sh_http,
                    dividend_symbols=div_targets,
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
            targets = [s.strip().upper() for s in args.symbols if s.strip()]
            if not targets:
                targets = store.watchlist_stocks(conn)
            else:
                pass
            if source in {"fmp", "auto"}:
                fund_fmp = bool(os.environ.get("FMP_API_KEY", "").strip())
                ctx = fmp.client() if fund_fmp else nullcontext(None)
                with ctx as http:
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
                yahoo_ctx = yahoo.client() if yahoo.estimates_enabled() else nullcontext(None)
                with edgar_ctx as e_http, yahoo_ctx as y_http:
                    fund_results = refresh_fundamentals_edgar(
                        conn,
                        e_http,
                        targets,
                        now,
                        force=args.force,
                        yahoo_http=y_http,
                    )
                freshness.record_fetch_errors(conn, fund_results, now)
                snap = freshness.evaluate_freshness(conn, now, include_spx=False)
                freshness.persist_freshness(conn, snap, now)
                conn.commit()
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
            fmp_ctx = fmp.client() if use_fmp else nullcontext(None)
            yahoo_ctx = yahoo.client() if source in {"yahoo", "massive"} else nullcontext(None)
            with m_ctx as m_http, fmp_ctx as http, yahoo_ctx as y_http:
                spx_results = refresh_spx_bars(
                    conn,
                    http,
                    now,
                    source=source,  # type: ignore[arg-type]
                    workers=args.workers if args.workers is not None else DAILY_WORKERS,
                    force=args.force,
                    backfill_limit=args.backfill_limit,
                    max_symbols=args.max_symbols,
                    yahoo_http=y_http,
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
            freshness.record_fetch_errors(conn, spx_results, now)
            snap = freshness.evaluate_freshness(conn, now, include_spx=True)
            freshness.persist_freshness(conn, snap, now, prune_stale_keys=True)
            store.bump_generation(conn)
            conn.commit()
            _report_freshness(snap)
            fatal_spx = any(
                (r.message or "")
                in {LONGBRIDGE_AUTH_HINT, SPX_LB_BREAKER_MESSAGE, YAHOO_BREAKER_MESSAGE}
                for r in blocking_failed
            )
            exclude = MASSIVE_NON_BLOCKING_KEYS if source == "massive" else frozenset()
            spx_sla_breach = (
                source in {"yahoo", "massive"}
                and args.max_symbols is None
                and deferred == 0
                and freshness.has_sla_breach(snap, check_groups=("bars",), exclude_keys=exclude)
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
            fmp_ctx = fmp.client() if use_fmp else nullcontext(None)
            yahoo_ctx = yahoo.client() if source in {"yahoo", "massive"} else nullcontext(None)
            fred_ctx = fred.client() if source == "massive" else nullcontext(None)
            cboe_ctx = cboe.client() if source == "massive" else nullcontext(None)
            cnbc_ctx = cnbc.client() if source == "massive" else nullcontext(None)
            with (
                m_ctx as m_http,
                fmp_ctx as http,
                yahoo_ctx as y_http,
                fred_ctx as fr_http,
                cboe_ctx as cb_http,
                cnbc_ctx as cn_http,
            ):
                results = refresh_symbols(
                    conn,
                    http,
                    args.symbols,
                    now=now,
                    source=source,  # type: ignore[arg-type]
                    yahoo_http=y_http,
                    rebackfill_yahoo=args.rebackfill_yahoo,
                    massive_http=m_http,
                    fred_http=fr_http,
                    cboe_http=cb_http,
                    cnbc_http=cn_http,
                    lb_allowed_symbols=_lb_fallback_allowed(conn),
                    force=args.force,
                )
            materialize_baskets(conn, now.isoformat(timespec="seconds"))
            report("bars", results)
            return 1 if has_blocking_failure(results) else 0
        else:
            pass

        symbols = daily_bar_symbols(conn)
        holdings = []
        core = []
        earnings_note: list = []
        if source == "massive":
            m_ctx, ok = _open_massive_or_error(source)
            if not ok:
                return 1
            else:
                pass
            with (
                m_ctx as m_http,
                fred.client() as fr_http,
                cboe.client() as cb_http,
                cnbc.client() as cn_http,
                yahoo.client() as y_http,
            ):
                core = refresh_symbols(
                    conn,
                    None,
                    symbols,
                    now=now,
                    source="massive",
                    yahoo_http=y_http,
                    massive_http=m_http,
                    fred_http=fr_http,
                    cboe_http=cb_http,
                    cnbc_http=cn_http,
                    lb_allowed_symbols=_lb_fallback_allowed(conn),
                    force=args.force,
                )
            with nasdaq.client() as n_http:
                earnings_note.append(refresh_earnings_nasdaq(conn, n_http, now))
        elif source == "yahoo":
            with yahoo.client() as y_http:
                core = refresh_symbols(
                    conn,
                    None,
                    symbols,
                    now=now,
                    source="yahoo",
                    yahoo_http=y_http,
                    rebackfill_yahoo=args.rebackfill_yahoo,
                )
            with nasdaq.client() as n_http:
                earnings_note.append(refresh_earnings_nasdaq(conn, n_http, now))
        else:
            ctx = fmp.client() if use_fmp else nullcontext(None)
            with ctx as http:
                holdings = refresh_holdings(conn, http, SECTOR_ETFS, now)
                holdings_429 = any(
                    r.fmp_quota_limited and "429" in (r.message or "") for r in holdings
                )
                effective_source = "longbridge" if (not use_fmp or holdings_429) else source
                core = refresh_symbols(
                    conn,
                    http,
                    symbols,
                    now=now,
                    source=effective_source,  # type: ignore[arg-type]
                )
                core_429 = any(r.fmp_quota_limited and "429" in (r.message or "") for r in core)
                if http is not None and not holdings_429 and not core_429:
                    refresh_earnings(conn, http, now)
                else:
                    pass

        cnbc_series_ctx = cnbc.client() if source == "massive" else nullcontext(None)
        with fred.client() as http, cnbc_series_ctx as cn_http:
            core += refresh_series(conn, http, now, cnbc_http=cn_http, force=args.force)
        with shiller.client() as http:
            core += refresh_shiller(conn, http, now, force=args.force)
        with cboe.client() as http:
            core += refresh_cboe(conn, http, now)
        with cftc.client() as http:
            core += refresh_cftc(conn, http, now)
        flow_targets, tail_flow_symbols = daily_flow_plan(conn)
        flows = capture_flows(conn, flow_targets, now, non_blocking_symbols=tail_flow_symbols)
        materialize_baskets(conn, now.isoformat(timespec="seconds"))

        freshness.record_fetch_errors(conn, holdings + core, now)
        snap = freshness.evaluate_freshness(conn, now, include_spx=False)
        freshness.persist_freshness(conn, snap, now)
        store.bump_generation(conn)
        conn.commit()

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
        report("capital distribution", [r for r in flows if r.status == "failed"])
        updated_n = sum(r.status == "updated" for r in flows)
        unchanged_n = sum(r.status == "unchanged" for r in flows)
        non_blocking_failed = sum(r.status == "failed" and r.non_blocking for r in flows)
        cap_note = f" capped_at={DAILY_FLOW_MAX}" if len(flow_targets) >= DAILY_FLOW_MAX else ""
        print(
            f"capital distribution: updated={updated_n} unchanged={unchanged_n} "
            f"non_blocking_failed={non_blocking_failed} total={len(flows)}{cap_note}"
        )
        _report_freshness(snap)

        failed = has_blocking_failure(holdings + core)
        flow_failed = has_blocking_failure(flows)
        exclude = (
            MASSIVE_NON_BLOCKING_KEYS | freshness.NON_BLOCKING_SUPPLEMENTAL_KEYS
            if source == "massive"
            else freshness.NON_BLOCKING_SUPPLEMENTAL_KEYS
        )
        sla_breach = source in {"yahoo", "massive"} and freshness.has_sla_breach(
            snap, exclude_keys=exclude
        )
        return 1 if failed or flow_failed or sla_breach else 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
