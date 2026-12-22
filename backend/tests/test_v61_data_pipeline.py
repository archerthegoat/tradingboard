"""Comprehensive offline tests for v6.1 Track E data pipeline overhaul.

Covers all 6 deliverables from #83/#89 with zero live network calls:
1. Dividend blind spot fixed everywhere (Yahoo incremental hydration, Massive fallback,
   freshness SLA tracking across CROSS_ASSET_36_SPEC, catchup/API/CLI wiring).
2. 11 missing Cross-Asset ETFs + TLT 4Y Longbridge lock unlock + Yahoo 2010 bootstrap +
   truncated FRED head auto-heal & all 17 FRED specs.
3. SP500 >=95% breadth resilience (MASSIVE_GROUPED_MAX_DAYS=25, internal 38-day gap
   detection & healing, removing deferred==0 escape hatch below 95%, Yahoo 5/15/30s
   fast-fail + shared circuit breaker, weekly holdings_free.client(), catchup edgar_http,
   series_points unquarantine healing).
4. EDGAR 20-F/40-F US-GAAP & ifrs-full USD ingestion + CommonStockSharesOutstanding
   fallback for multi-class SPX issuers (V/KKR/STZ).
5. macOS launchd plist parity with ops/systemd/refresh-job.sh (zero personal paths).
"""

from __future__ import annotations

import plistlib
import sqlite3
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

import scripts.refresh as refresh_script
from app.actions import massive_refresh, refresh
from app.actions.pipeline.bars import (
    _yahoo_refresh_one,
    compute_spx_latest_breadth_ratio,
    detect_internal_bar_gaps,
    refresh_symbols_massive,
)
from app.actions.pipeline.common import (
    MASSIVE_GROUPED_MAX_DAYS,
    SPX_DEFERRED_MESSAGE,
    SymbolResult,
    is_full_history_eligible,
)
from app.actions.pipeline.orchestrator import PipelineContext, unquarantine_symbols
from app.actions.watchlist import ensure_fixed
from app.data import cboe, cftc, edgar, fred, freshness, holdings_free, massive, store, yahoo
from app.db import connect
from app.domain import constituent_tier, screener, share_basis
from app.domain.bars import Bar

NOW = datetime(2026, 11, 5, 22, 30, tzinfo=UTC)
NOW_DEC = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)  # 01:00 ET Dec 2 -> massive_latest=2026-12-01


def _fast_y_limiter() -> yahoo.YahooRateLimiter:
    return yahoo.YahooRateLimiter(rate_per_sec=1000.0, jitter_fraction=0.0, sleeper=lambda _: None)


def _fast_m_limiter() -> massive.MassiveRateLimiter:
    return massive.MassiveRateLimiter(
        calls_per_minute=600_000.0, buffer_seconds=0.0, sleeper=lambda _: None
    )


def _fast_edgar_limiter() -> edgar.EdgarRateLimiter:
    return edgar.EdgarRateLimiter(rate_per_sec=10.0, sleeper=lambda _: None)


def _seed_bars(
    conn: sqlite3.Connection,
    symbol: str,
    rows: list[tuple[str, float]],
    *,
    kind: str = "etf",
    source: str = "yahoo",
    full_history_at: str | None = None,
) -> None:
    store.ensure_instrument(conn, symbol, kind, symbol)
    bars = [Bar(d, c, c * 1.01, c * 0.99, c, 1_000_000.0) for d, c in rows]
    store.upsert_bars(conn, symbol, bars, source, NOW.isoformat())
    if full_history_at is not None:
        store.mark_full_history(conn, symbol, full_history_at)
    conn.commit()


def _yahoo_chart_payload(
    rows: list[tuple[str, float]],
    *,
    dividends: list[tuple[str, float]] | None = None,
) -> dict:
    timestamps: list[int] = []
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    volumes: list[int] = []
    for d, c in rows:
        dt = datetime.fromisoformat(f"{d}T14:30:00+00:00")
        timestamps.append(int(dt.timestamp()))
        opens.append(c)
        highs.append(c * 1.01)
        lows.append(c * 0.99)
        closes.append(c)
        volumes.append(1_000_000)
    events: dict[str, dict[str, dict[str, float | int]]] = {}
    if dividends:
        div_map: dict[str, dict[str, float | int]] = {}
        for d, amt in dividends:
            ts = int(datetime.fromisoformat(f"{d}T14:30:00+00:00").timestamp())
            div_map[str(ts)] = {"amount": amt, "date": ts}
        events["dividends"] = div_map
    result: dict = {
        "meta": {"symbol": "TEST", "currency": "USD"},
        "timestamp": timestamps,
        "indicators": {
            "quote": [
                {
                    "open": opens,
                    "high": highs,
                    "low": lows,
                    "close": closes,
                    "volume": volumes,
                }
            ],
            "adjclose": [{"adjclose": closes}],
        },
    }
    if events:
        result["events"] = events
    return {"chart": {"result": [result], "error": None}}


def _nyse_sessions(start_iso: str, count: int) -> list[str]:
    out: list[str] = []
    cur = datetime.fromisoformat(f"{start_iso}T12:00:00+00:00").date()
    while len(out) < count:
        if freshness.is_nyse_trading_day(cur):
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


# ---------------------------------------------------------------------------
# Deliverable 1: Dividend Blind Spot Fixed Everywhere
# ---------------------------------------------------------------------------


def test_v61_yahoo_incremental_bar_update_hydrates_missing_dividend_coverage():
    conn = connect(":memory:")
    try:
        _seed_bars(
            conn,
            "SPY",
            [("2010-01-04", 100.0), ("2026-11-03", 500.0), ("2026-11-04", 501.0)],
            source="yahoo",
            full_history_at=NOW.isoformat(),
        )
        assert store.get_dividend_coverage(conn, "SPY") is None

        requested_period1: list[int] = []

        def handler(req: httpx.Request) -> httpx.Response:
            p1 = int(req.url.params.get("period1", "0"))
            requested_period1.append(p1)
            # First request is incremental overlap; second request is full-range dividend hydration.
            if len(requested_period1) == 1:
                payload = _yahoo_chart_payload(
                    [("2026-11-03", 500.0), ("2026-11-04", 501.0), ("2026-11-05", 502.0)],
                    dividends=[("2026-11-05", 1.75)],
                )
            else:
                payload = _yahoo_chart_payload(
                    [
                        ("2010-01-04", 100.0),
                        ("2026-11-03", 500.0),
                        ("2026-11-04", 501.0),
                        ("2026-11-05", 502.0),
                    ],
                    dividends=[("2010-01-04", 0.50), ("2026-11-05", 1.75)],
                )
            return httpx.Response(200, json=payload)

        y_http = httpx.Client(base_url="https://yahoo.test", transport=httpx.MockTransport(handler))
        res, _ = _yahoo_refresh_one(
            conn,
            y_http,
            "SPY",
            NOW,
            limiter=_fast_y_limiter(),
            backoff_seconds=(),
        )
        assert res.status == "updated"
        assert len(requested_period1) == 2
        cov = store.get_dividend_coverage(conn, "SPY")
        assert cov is not None
        assert cov[0] == "2010-01-04"
        assert cov[1] == "2026-11-05"
        divs = store.get_dividends(conn, "SPY")
        assert divs == [
            ("2010-01-04", 0.50),
            ("2026-11-05", 1.75),
        ]
    finally:
        conn.close()


def test_v61_freshness_flags_missing_and_head_gapped_cross_asset_dividends():
    conn = connect(":memory:")
    try:
        ensure_fixed(conn, NOW)
        for sym in [*freshness.CORE_BAR_SYMBOLS, *freshness.MACRO_BAR_LIST]:
            _seed_bars(conn, sym, [("2010-01-04", 50.0), ("2026-11-05", 100.0)], source="yahoo")
        # 0 dividend_coverage rows -> MUST NEVER report healthy/ok!
        snap_missing = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        div_items = {it.key: it for it in snap_missing.all_items if it.key.startswith("DIV_")}
        assert len(div_items) == len(freshness.CROSS_ASSET_DIVIDEND_SYMBOLS)
        assert all(it.state == "missing" for it in div_items.values())
        assert freshness.has_sla_breach(snap_missing, check_groups=("bars",)) is True

        # Seed 35 full + 1 head-gapped SPY (`2024-01-02..2026-11-05` vs bars `2010-01-04..`).
        for sym in freshness.CROSS_ASSET_DIVIDEND_SYMBOLS:
            start_d = "2024-01-02" if sym == "SPY" else "2010-01-04"
            store.replace_dividends(conn, sym, start_d, "2026-11-05", [], "yahoo", NOW.isoformat())
        conn.commit()
        snap_gap = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        div_gap = {it.key: it for it in snap_gap.all_items if it.key.startswith("DIV_")}
        assert div_gap["DIV_SPY"].state == "stale"
        assert "覆盖起点" in (div_gap["DIV_SPY"].last_error or "")
        assert freshness.has_sla_breach(snap_gap, check_groups=("bars",)) is True

        # Heal SPY full coverage -> all 36 DIV_* ok & bars group passes SLA!
        store.replace_dividends(
            conn, "SPY", "2010-01-04", "2026-11-05", [], "yahoo", NOW.isoformat()
        )
        conn.commit()
        snap_ok = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        div_ok = {it.key: it for it in snap_ok.all_items if it.key.startswith("DIV_")}
        assert all(it.state == "ok" for it in div_ok.values())
        assert freshness.has_sla_breach(snap_ok, check_groups=("bars",)) is False
    finally:
        conn.close()


def test_v61_dividends_wired_into_catchup_api_and_cli_with_massive_fallback(monkeypatch, tmp_path):
    conn = connect(":memory:")
    try:
        ensure_fixed(conn, NOW)
        for sym in [*freshness.CORE_BAR_SYMBOLS, *freshness.MACRO_BAR_LIST]:
            _seed_bars(
                conn,
                sym,
                [("2010-01-04", 50.0), ("2026-11-05", 100.0)],
                source="yahoo",
                full_history_at=NOW.isoformat(),
            )
        # Seed 35/36 dividends, leaving SPY missing so catchup must hydrate SPY via Massive on 429!
        for sym in freshness.CROSS_ASSET_DIVIDEND_SYMBOLS:
            if sym != "SPY":
                store.replace_dividends(
                    conn, sym, "2010-01-04", "2026-11-05", [], "yahoo", NOW.isoformat()
                )
        for k in fred.SERIES:
            store.upsert_series(conn, k, [("2026-11-05", 4.0)], "fred", NOW.isoformat())
        for k in cboe.SERIES:
            store.upsert_series(conn, k, [("2026-11-05", 18.0)], "cboe", NOW.isoformat())
        for sym in cftc.CONTRACTS:
            store.upsert_cot(
                conn, sym, [cftc.CotReport("2026-11-03", 100000.0, 80000.0)], NOW.isoformat()
            )
        conn.commit()

        y_429 = httpx.Client(
            base_url="https://yahoo.test",
            transport=httpx.MockTransport(lambda req: httpx.Response(429, request=req)),
        )
        massive_div_calls: list[str] = []

        def massive_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/v3/reference/dividends":
                massive_div_calls.append(req.url.params.get("ticker", ""))
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "ex_dividend_date": "2026-11-05",
                                "cash_amount": 1.80,
                                "dividend_type": "CD",
                                "currency": "USD",
                            }
                        ]
                    },
                )
            return httpx.Response(404)

        m_http = httpx.Client(
            base_url="https://api.massive.test", transport=httpx.MockTransport(massive_handler)
        )
        monkeypatch.setattr(yahoo, "BACKOFF_SECONDS", ())
        monkeypatch.setattr(yahoo, "RATE_LIMITER", _fast_y_limiter())
        monkeypatch.setattr(massive, "STOCK_LIMITER", _fast_m_limiter())

        res = refresh.refresh_catchup(
            conn,
            y_429,
            None,
            None,
            None,
            NOW,
            source="yahoo",
            massive_http=m_http,
            massive_stock_limiter=_fast_m_limiter(),
            yahoo_limiter=_fast_y_limiter(),
        )
        by_sym = {r.symbol: r for r in res}
        assert by_sym["DIV_SPY"].status == "updated"
        assert massive_div_calls == ["SPY"]
        cov = store.get_dividend_coverage(conn, "SPY")
        assert cov == ("2010-01-04", "2026-11-05", "massive")

        # Now clear SPY dividends and verify POST /api/data/refresh (`refresh.refresh`) also wires
        # pending_dividend_symbols + massive_http fallback!
        store.clear_dividends(conn, "SPY")
        conn.commit()
        monkeypatch.setattr(refresh, "refresh_symbols", lambda *a, **kw: [])
        monkeypatch.setattr(refresh, "refresh_series", lambda *a, **kw: [])
        monkeypatch.setattr(refresh, "_log_fred_rate_crosscheck", lambda *a, **kw: [])
        monkeypatch.setattr(refresh, "refresh_shiller", lambda *a, **kw: [])
        monkeypatch.setattr(refresh, "refresh_cboe", lambda *a, **kw: [])
        monkeypatch.setattr(refresh, "refresh_cftc", lambda *a, **kw: [])
        monkeypatch.setattr(refresh, "refresh_squeezemetrics", lambda *a, **kw: [])

        resp = refresh.refresh(
            conn=conn,
            yahoo_http=y_429,
            fred_http=y_429,
            cboe_http=y_429,
            cftc_http=y_429,
            cnbc_http=y_429,
            shiller_http=y_429,
            now=NOW,
            massive_http=m_http,
        )
        assert any(r.symbol == "DIV_SPY" and r.status == "updated" for r in resp.results)
        assert store.get_dividend_coverage(conn, "SPY") == ("2010-01-04", "2026-11-05", "massive")
    finally:
        conn.close()

    # Verify CLI default EOD + `--dividends` both wire massive_http fallback into refresh_dividends.
    db_file = tmp_path / "cli_div.sqlite"
    c_seed = connect(db_file)
    try:
        ensure_fixed(c_seed, NOW)
        _seed_bars(
            c_seed,
            "SPY",
            [("2010-01-04", 100.0), ("2026-11-05", 500.0)],
            source="yahoo",
            full_history_at=NOW.isoformat(),
        )
    finally:
        c_seed.close()

    div_kwargs: list[dict] = []
    sentinel_massive = object()

    monkeypatch.setattr(refresh_script, "connect", lambda: connect(db_file))
    monkeypatch.setattr(refresh_script, "_now", lambda: NOW)
    monkeypatch.setattr(refresh_script.massive, "is_configured", lambda: True)
    monkeypatch.setattr(refresh_script.massive, "client", lambda: nullcontext(sentinel_massive))
    monkeypatch.setattr(refresh_script.yahoo, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(refresh_script.fred, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(refresh_script.cboe, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(refresh_script.cftc, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(refresh_script.cnbc, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(refresh_script.shiller, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(refresh_script.nasdaq, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(refresh_script, "refresh_symbols", lambda *a, **kw: [])
    monkeypatch.setattr(
        refresh_script,
        "refresh_earnings_nasdaq",
        lambda *a, **kw: SymbolResult("EARN", "unchanged", 0),
    )
    monkeypatch.setattr(refresh_script, "refresh_series", lambda *a, **kw: [])
    monkeypatch.setattr(refresh_script, "refresh_shiller", lambda *a, **kw: [])
    monkeypatch.setattr(refresh_script, "refresh_cboe", lambda *a, **kw: [])
    monkeypatch.setattr(refresh_script, "refresh_cftc", lambda *a, **kw: [])
    monkeypatch.setattr(refresh_script, "refresh_squeezemetrics", lambda *a, **kw: [])
    monkeypatch.setattr(refresh_script, "capture_flows", lambda *a, **kw: [])
    monkeypatch.setattr(
        refresh_script,
        "refresh_dividends",
        lambda conn, y_http, targets, now, **kw: (
            div_kwargs.append({"targets": targets, "massive_http": kw.get("massive_http")})
            or [SymbolResult("DIV_SPY", "updated", 1)]
        ),
    )

    rc_div = refresh_script.main(["--dividends", "--source", "yahoo", "SPY"])
    assert rc_div == 0
    assert div_kwargs[-1]["massive_http"] is sentinel_massive

    div_kwargs.clear()
    refresh_script.main(["--source", "massive"])
    assert len(div_kwargs) == 1
    assert "SPY" in (div_kwargs[0]["targets"] or [])
    assert div_kwargs[0]["massive_http"] is sentinel_massive


# ---------------------------------------------------------------------------
# Deliverable 2: 11 Missing Cross-Asset ETFs, TLT 4Y Lock & FRED Heads
# ---------------------------------------------------------------------------


def test_v61_capped_providers_never_stamp_full_history_and_unlock_tlt_4y_lock(monkeypatch):
    # Capped-window providers NEVER stamp full_history_at on post-2010-01-31 bars.
    assert is_full_history_eligible("longbridge", "2022-12-02") is False
    assert is_full_history_eligible("massive", "2024-12-02") is False
    assert is_full_history_eligible("cnbc", "2024-12-02") is False
    assert is_full_history_eligible("yahoo", "2010-01-04") is True
    assert is_full_history_eligible("yahoo", "2015-06-01") is True  # verified post-2010 IPO
    assert is_full_history_eligible("fred", "2010-01-04") is True

    conn = connect(":memory:")
    try:
        # 1) Direct Longbridge `_refresh_one` returning 4Y bars MUST NOT stamp `full_history_at`.
        store.ensure_instrument(conn, "TLT", "etf", "TLT")
        monkeypatch.setattr(
            refresh.longbridge,
            "fetch_daily",
            lambda sym, s, e: [
                Bar("2022-12-02", 100.0, 101.0, 99.0, 100.0, 1000.0),
                Bar("2026-12-01", 92.0, 93.0, 91.0, 92.0, 1000.0),
            ],
        )
        lb_res = refresh.refresh_symbols(conn, None, ["TLT"], NOW_DEC, source="longbridge")[0]
        assert lb_res.status == "updated"
        assert store.full_history_at(conn, "TLT") is None

        # 2) Simulate legacy false TLT 4Y lock + 2 empty CROSS_ASSET_36 ETFs (`GLD`, `SHY`).
        store.mark_full_history(conn, "TLT", "2026-12-01T00:00:00+00:00")
        store.ensure_instrument(conn, "GLD", "etf", "GLD")
        store.ensure_instrument(conn, "SHY", "etf", "SHY")
        conn.commit()

        yahoo_bootstrapped: list[str] = []
        massive_called: list[str] = []

        def y_handler(req: httpx.Request) -> httpx.Response:
            sym = req.url.path.rsplit("/", 1)[-1]
            yahoo_bootstrapped.append(sym)
            return httpx.Response(
                200,
                json=_yahoo_chart_payload(
                    [
                        ("2010-01-04", 90.0),
                        ("2022-12-02", 100.0),
                        ("2026-12-01", 92.0),
                    ],
                    dividends=[("2026-12-01", 0.30)],
                ),
            )

        def m_handler(req: httpx.Request) -> httpx.Response:
            massive_called.append(req.url.path)
            return httpx.Response(200, json={"results": []})

        y_http = httpx.Client(
            base_url="https://yahoo.test", transport=httpx.MockTransport(y_handler)
        )
        m_http = httpx.Client(
            base_url="https://api.massive.test", transport=httpx.MockTransport(m_handler)
        )

        res = refresh_symbols_massive(
            conn,
            m_http,
            ["TLT", "GLD", "SHY"],
            NOW_DEC,
            yahoo_http=y_http,
            yahoo_limiter=_fast_y_limiter(),
            stock_limiter=_fast_m_limiter(),
            sleeper=lambda _: None,
        )
        assert set(yahoo_bootstrapped) == {"TLT", "GLD", "SHY"}
        assert massive_called == []  # Bootstrapped cleanly through expected_session via Yahoo v8!
        assert all(r.status in {"updated", "revised"} for r in res)
        for sym in ("TLT", "GLD", "SHY"):
            bars = store.get_bars(conn, sym)
            assert bars[0].date == "2010-01-04"
            assert bars[-1].date == "2026-12-01"
            assert store.full_history_at(conn, sym) is not None
            assert store.get_dividend_coverage(conn, sym) == ("2010-01-04", "2026-12-01", "yahoo")
    finally:
        conn.close()


def test_v61_fred_auto_heals_truncated_heads_and_hydrates_all_17_specs():
    assert len(fred.SPECS) == 17
    for key, spec in fred.SPECS.items():
        assert spec.effective_inception_date >= spec.history_start, key

    conn = connect(":memory:")
    try:
        # Seed truncated heads (HY_OAS 2023.., US2Y 2010.., REAL10Y 2010..) + valid post-2010 SOFR.
        store.upsert_series(conn, "HY_OAS", [("2023-11-06", 4.1), ("2026-11-30", 3.2)], "fred", "t")
        store.upsert_series(conn, "US2Y", [("2010-01-04", 1.09), ("2026-11-30", 4.25)], "fred", "t")
        store.upsert_series(
            conn, "REAL10Y", [("2010-01-04", 1.45), ("2026-11-30", 1.95)], "fred", "t"
        )
        store.upsert_series(conn, "SOFR", [("2018-04-03", 1.80), ("2026-11-30", 4.55)], "fred", "t")
        conn.commit()

        requested_cosd: dict[str, str] = {}
        inception_samples: dict[str, str] = {
            "BAMLH0A0HYM2": "2010-01-04",
            "DGS2": "1986-01-02",
            "DFII10": "2003-01-02",
            "SOFR": "2018-04-03",
        }

        def fred_handler(req: httpx.Request) -> httpx.Response:
            sid = req.url.params["id"]
            cosd = req.url.params.get("cosd", "")
            requested_cosd[sid] = cosd
            rows = [f"observation_date,{sid}"]
            early = inception_samples.get(sid)
            if early and cosd <= early:
                rows.append(f"{early},2.50")
            rows.append("2026-12-01,3.10")
            return httpx.Response(200, text="\n".join(rows) + "\n")

        f_http = httpx.Client(
            base_url="https://fred.test", transport=httpx.MockTransport(fred_handler)
        )
        res = refresh.refresh_series(conn, f_http, NOW_DEC)
        assert len(res) == 17
        assert all(r.status in {"updated", "unchanged"} for r in res)

        # Truncated heads auto-pulled from full history_start & prepended!
        assert requested_cosd["BAMLH0A0HYM2"] == "2010-01-01"
        assert requested_cosd["DGS2"] == "1986-01-01"
        assert requested_cosd["DFII10"] == fred.SPECS["REAL10Y"].history_start
        assert store.get_series(conn, "HY_OAS")[0][0] == "2010-01-04"
        assert store.get_series(conn, "US2Y")[0][0] == "1986-01-02"
        assert store.get_series(conn, "REAL10Y")[0][0] == "2003-01-02"

        # Genuine post-2010 inception SOFR did NOT trigger full-history re-pull!
        assert requested_cosd["SOFR"] == "2026-11-23"

        # All 17 specs (incl. BAA10Y, AAA10Y, H.4.1, Fed plumbing) hydrated!
        for k in (
            "BAA10Y",
            "AAA10Y",
            "ANFCI",
            "NFCILEVERAGE",
            "WALCL",
            "WDTGAL",
            "IORB",
            "RRPONTSYD",
        ):
            assert len(store.get_series(conn, k)) >= 1
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Deliverable 3: SP500 >=95% Breadth Resilience & Fast-Fail & Wiring
# ---------------------------------------------------------------------------


def test_v61_massive_grouped_max_days_25_keeps_multi_week_catchup_in_grouped():
    assert MASSIVE_GROUPED_MAX_DAYS == 25
    assert massive_refresh.MASSIVE_GROUPED_MAX_DAYS == 25

    sessions = _nyse_sessions("2026-10-01", 30)
    # Seed AAPL and MSFT ending 15 trading sessions before the last session (was >7 before v6.1!).
    stale_end = sessions[-16]
    latest_session = sessions[-1]
    now_after_midnight = datetime.fromisoformat(f"{latest_session}T06:00:00+00:00") + timedelta(
        days=1
    )

    conn = connect(":memory:")
    try:
        for sym in ("AAPL", "MSFT", "NVDA"):
            _seed_bars(
                conn,
                sym,
                [(sessions[0], 100.0), (stale_end, 110.0)],
                kind="stock",
                source="massive",
            )

        grouped_calls: list[str] = []
        per_symbol_calls: list[str] = []

        def m_handler(req: httpx.Request) -> httpx.Response:
            path = req.url.path
            if "/v2/aggs/grouped/" in path:
                grouped_calls.append(path)
                day = path.rsplit("/", 1)[-1]
                ts_ms = int(datetime.fromisoformat(f"{day}T05:00:00+00:00").timestamp() * 1000)
                px = 110.0 if day == stale_end else 111.0
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "T": t,
                                "t": ts_ms,
                                "o": px,
                                "h": px + 1.0,
                                "l": px - 1.0,
                                "c": px,
                                "v": 1000,
                            }
                            for t in ("AAPL", "MSFT", "NVDA")
                        ]
                    },
                )
            per_symbol_calls.append(path)
            return httpx.Response(404)

        m_http = httpx.Client(
            base_url="https://api.massive.test", transport=httpx.MockTransport(m_handler)
        )
        res = refresh_symbols_massive(
            conn,
            m_http,
            ["AAPL", "MSFT", "NVDA"],
            now_after_midnight,
            stock_limiter=_fast_m_limiter(),
            sleeper=lambda _: None,
        )
        assert per_symbol_calls == []
        assert len(grouped_calls) >= 15
        assert all(r.status == "updated" for r in res)
        assert store.get_bars(conn, "AAPL")[-1].date == latest_session
    finally:
        conn.close()


def test_v61_internal_bar_gap_detector_and_catchup_healer():
    sessions = _nyse_sessions("2026-08-20", 60)
    hole_start, hole_end = sessions[12], sessions[49]  # 38-session internal hole!
    last_day = sessions[-1]
    now_ref = datetime.fromisoformat(f"{last_day}T22:30:00+00:00")

    conn = connect(":memory:")
    try:
        ensure_fixed(conn, now_ref)
        for sym in [*freshness.CORE_BAR_SYMBOLS, *freshness.MACRO_BAR_LIST]:
            _seed_bars(
                conn,
                sym,
                [(d, 100.0) for d in sessions],
                source="yahoo",
                full_history_at=now_ref.isoformat(),
            )
        for sym in freshness.CROSS_ASSET_DIVIDEND_SYMBOLS:
            store.replace_dividends(
                conn, sym, sessions[0], last_day, [], "yahoo", now_ref.isoformat()
            )
        for k in fred.SERIES:
            store.upsert_series(conn, k, [(last_day, 4.0)], "fred", now_ref.isoformat())
        for k in cboe.SERIES:
            store.upsert_series(conn, k, [(last_day, 18.0)], "cboe", now_ref.isoformat())
        for sym in cftc.CONTRACTS:
            store.upsert_cot(
                conn, sym, [cftc.CotReport(last_day, 100000.0, 80000.0)], now_ref.isoformat()
            )

        # Seed NVDA with endpoints intact (looks fresh!) but missing 38 sessions in the middle!
        nvda_holed = [d for d in sessions if d < hole_start or d > hole_end]
        _seed_bars(
            conn,
            "NVDA",
            [(d, 120.0) for d in nvda_holed],
            kind="stock",
            source="yahoo",
            full_history_at=now_ref.isoformat(),
        )

        gaps = detect_internal_bar_gaps(conn, symbols=["NVDA"])
        assert len(gaps) == 1
        gap_sym, gap_first, gap_last, gap_missing = gaps[0]
        assert gap_sym == "NVDA"
        assert gap_missing == 38
        assert gap_first == hole_start
        assert gap_last == hole_end

        def y_handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=_yahoo_chart_payload([(d, 120.0) for d in sessions]),
            )

        y_http = httpx.Client(
            base_url="https://yahoo.test", transport=httpx.MockTransport(y_handler)
        )
        res = refresh.refresh_catchup(
            conn,
            y_http,
            None,
            None,
            None,
            now_ref,
            source="yahoo",
            yahoo_limiter=_fast_y_limiter(),
        )
        assert any(r.symbol == "NVDA" and r.status in {"updated", "revised"} for r in res)
        assert detect_internal_bar_gaps(conn, symbols=["NVDA"]) == []
        assert len(store.get_bars(conn, "NVDA")) == 60
    finally:
        conn.close()


def test_v61_spx_cli_breaches_below_95_breadth_even_when_deferred_gt_0(monkeypatch, tmp_path):
    db_file = tmp_path / "spx_breadth.sqlite"
    universe = [f"STK{i:02d}" for i in range(20)]
    c = connect(db_file)
    try:
        ensure_fixed(c, NOW)
        for sym in [*freshness.CORE_BAR_SYMBOLS, *freshness.MACRO_BAR_LIST]:
            _seed_bars(c, sym, [("2010-01-04", 50.0), ("2026-11-05", 100.0)], source="yahoo")
        for sym in freshness.CROSS_ASSET_DIVIDEND_SYMBOLS:
            store.replace_dividends(
                c, sym, "2010-01-04", "2026-11-05", [], "yahoo", NOW.isoformat()
            )
        # 18/20 fresh (90% < 95%), 2 stale/deferred!
        for idx, sym in enumerate(universe):
            end_day = "2026-11-05" if idx < 18 else "2026-11-02"
            _seed_bars(
                c, sym, [("2024-01-02", 50.0), (end_day, 100.0)], kind="stock", source="yahoo"
            )
        assert compute_spx_latest_breadth_ratio(c, "2026-11-05", universe) == pytest.approx(0.90)
    finally:
        c.close()

    monkeypatch.setattr(refresh_script, "connect", lambda: connect(db_file))
    monkeypatch.setattr(refresh_script, "_now", lambda: NOW)
    monkeypatch.setattr(refresh_script.yahoo, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(
        refresh_script,
        "refresh_spx_bars",
        lambda *a, **kw: [
            SymbolResult(sym, "unchanged", 0, None if i < 18 else SPX_DEFERRED_MESSAGE)
            for i, sym in enumerate(universe)
        ],
    )

    # Even with deferred=2 (> 0), breadth=90% < 95% MUST fail with exit code 1!
    rc_90 = refresh_script.main(["--spx", "--source", "yahoo", "--backfill-limit", "0"])
    assert rc_90 == 1

    # Bring 19th stock fresh -> 19/20 = 95% >= 95% with 1 deferred -> exit code 0!
    c2 = connect(db_file)
    try:
        _seed_bars(
            c2,
            universe[18],
            [("2024-01-02", 50.0), ("2026-11-05", 100.0)],
            kind="stock",
            source="yahoo",
        )
    finally:
        c2.close()
    monkeypatch.setattr(
        refresh_script,
        "refresh_spx_bars",
        lambda *a, **kw: [
            SymbolResult(sym, "unchanged", 0, None if i < 19 else SPX_DEFERRED_MESSAGE)
            for i, sym in enumerate(universe)
        ],
    )
    rc_95 = refresh_script.main(["--spx", "--source", "yahoo", "--backfill-limit", "0"])
    assert rc_95 == 0


def test_v61_yahoo_fast_fail_backoff_and_shared_breaker():
    assert yahoo.BACKOFF_SECONDS == (5.0, 15.0, 30.0)
    assert sum(yahoo.BACKOFF_SECONDS) < 60.0

    with PipelineContext(max_yahoo_429=2) as ctx:
        calls = 0

        def h429(req: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(429, request=req)

        y_http = httpx.Client(base_url="https://yahoo.test", transport=httpx.MockTransport(h429))
        sleeps: list[float] = []
        with pytest.raises(yahoo.YahooRateLimitError):
            yahoo.fetch_daily_with_events(
                y_http,
                "SPY",
                "2026-11-01",
                "2026-11-05",
                limiter=_fast_y_limiter(),
                breaker=ctx.yahoo_breaker,
                sleeper=sleeps.append,
            )
        assert calls == 4
        assert len(sleeps) == 3
        for idx, base in enumerate(yahoo.BACKOFF_SECONDS):
            assert base * 0.75 <= sleeps[idx] <= base * 1.25
        assert ctx.yahoo_breaker.consecutive_rate_limits == 1
        assert ctx.yahoo_breaker.is_open is False

        # A second exhausted symbol trips the shared max_yahoo_429=2 breaker.
        with pytest.raises(yahoo.YahooRateLimitError):
            yahoo.fetch_daily_with_events(
                y_http,
                "IWM",
                "2026-11-01",
                "2026-11-05",
                limiter=_fast_y_limiter(),
                breaker=ctx.yahoo_breaker,
                sleeper=sleeps.append,
            )
        assert calls == 8
        assert ctx.yahoo_breaker.consecutive_rate_limits == 2
        assert ctx.yahoo_breaker.is_open is True

        # Downstream stage reusing ctx.yahoo_breaker short-circuits with 0 extra HTTP calls.
        with pytest.raises(yahoo.YahooRateLimitError):
            yahoo.fetch_dividends(
                y_http,
                "QQQ",
                "2026-11-01",
                "2026-11-05",
                limiter=_fast_y_limiter(),
                breaker=ctx.yahoo_breaker,
                sleeper=sleeps.append,
            )
        assert calls == 8


def test_v61_weekly_holdings_client_catchup_edgar_and_series_unquarantine(monkeypatch, tmp_path):
    # 1) POST /api/data/refresh/weekly uses holdings_free.client(), NOT yahoo_http!
    conn = connect(":memory:")
    try:
        sentinel_holdings = object()
        sentinel_yahoo = object()
        sentinel_massive = object()
        captured: dict[str, object] = {}

        monkeypatch.setattr(holdings_free, "client", lambda: nullcontext(sentinel_holdings))
        monkeypatch.setattr(
            refresh,
            "refresh_weekly",
            lambda c, h_http, cftc_http, edgar_http, now, **kw: (
                captured.update(
                    {
                        "holdings_http": h_http,
                        "yahoo_http": kw.get("yahoo_http"),
                        "massive_http": kw.get("massive_http"),
                    }
                )
                or []
            ),
        )
        refresh.refresh_weekly_endpoint(
            conn=conn,
            yahoo_http=sentinel_yahoo,  # type: ignore[arg-type]
            cftc_http=None,  # type: ignore[arg-type]
            shiller_http=None,  # type: ignore[arg-type]
            now=NOW,
            edgar_http=None,
            massive_http=sentinel_massive,  # type: ignore[arg-type]
        )
        assert captured["holdings_http"] is sentinel_holdings
        assert captured["holdings_http"] is not sentinel_yahoo
        assert captured["yahoo_http"] is sentinel_yahoo
        assert captured["massive_http"] is sentinel_massive

        # 2) unquarantine_symbols(..., heal=True) heals quarantined `series_points` (US2Y)!
        store.upsert_series(conn, "US2Y", [("1986-01-02", 7.5), ("2026-11-04", 4.2)], "fred", "t")
        store.upsert_freshness(
            conn,
            dataset_key="US2Y",
            dataset_group="macro",
            source="fred",
            as_of="2026-11-04",
            sla_sessions=1,
            state="quarantined",
            last_error="test parity mismatch",
            updated_at=NOW.isoformat(),
        )
        conn.commit()
        f_http = httpx.Client(
            base_url="https://fred.test",
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200, text="observation_date,DGS2\n2026-11-04,4.20\n2026-11-05,4.25\n"
                )
            ),
        )
        uq = unquarantine_symbols(conn, ["US2Y"], heal=True, now=NOW, fred_http=f_http)
        assert uq["cleared"] == ["US2Y"]
        assert uq["healed"][0]["symbol"] == "US2Y"
        assert uq["healed"][0]["status"] == "updated"
        assert store.list_freshness(conn)["US2Y"]["state"] == "ok"
    finally:
        conn.close()

    # 3) CLI `--catchup` forwards `edgar_http` when SEC_USER_AGENT is configured!
    db_file = tmp_path / "catchup_edgar.sqlite"
    c2 = connect(db_file)
    try:
        ensure_fixed(c2, NOW)
    finally:
        c2.close()
    sentinel_edgar = object()
    catchup_seen: dict[str, object] = {}

    monkeypatch.setattr(refresh_script, "connect", lambda: connect(db_file))
    monkeypatch.setattr(refresh_script, "_now", lambda: NOW)
    monkeypatch.setattr(refresh_script.edgar, "is_configured", lambda: True)
    monkeypatch.setattr(refresh_script.edgar, "client", lambda: nullcontext(sentinel_edgar))
    monkeypatch.setattr(refresh_script.massive, "is_configured", lambda: False)
    monkeypatch.setattr(refresh_script.yahoo, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(refresh_script.fred, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(refresh_script.cboe, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(refresh_script.cftc, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(refresh_script.shiller, "client", lambda: nullcontext(object()))
    monkeypatch.setattr(
        refresh_script,
        "refresh_catchup",
        lambda *a, **kw: catchup_seen.update(kw) or [],
    )
    monkeypatch.setattr(
        refresh_script.freshness,
        "evaluate_freshness",
        lambda *a, **kw: SimpleNamespace(
            expected_session="2026-11-05",
            overall="ok",
            groups=(),
            all_items=(),
            stale=(),
            quarantined_count=0,
            stale_count=0,
            missing_count=0,
            spx_coverage_pct=100.0,
        ),
    )
    monkeypatch.setattr(refresh_script.freshness, "has_sla_breach", lambda *a, **kw: False)

    rc = refresh_script.main(["--catchup", "--source", "yahoo"])
    assert rc == 0
    assert catchup_seen["edgar_http"] is sentinel_edgar


# ---------------------------------------------------------------------------
# Deliverable 4: EDGAR 20-F/40-F + Multi-Class Shares Fallback
# ---------------------------------------------------------------------------


def test_v61_edgar_20f_40f_ifrs_usd_and_multiclass_shares_fallback():
    # 1) parse_submissions retains latest_accn for 20-F and 40-F filers.
    sub_20f = edgar.parse_submissions(
        {
            "cik": "0001900001",
            "entityName": "Foreign Tech ADR",
            "filings": {
                "recent": {
                    "form": ["6-K", "20-F"],
                    "accessionNumber": ["0001-26-000002", "0001-26-000001"],
                    "filingDate": ["2026-06-01", "2026-03-15"],
                }
            },
        }
    )
    assert sub_20f.is_ifrs_20f is True
    assert sub_20f.latest_form == "20-F"
    assert sub_20f.latest_accn == "0001-26-000001"

    # 2) ifrs-full USD facts ingest into canonical concepts; EUR facts rejected fail-closed!
    ifrs_payload = {
        "cik": 1900001,
        "facts": {
            "ifrs-full": {
                "Revenue": {
                    "units": {
                        "USD": [
                            {
                                "start": "2025-01-01",
                                "end": "2025-12-31",
                                "val": 1_200_000_000,
                                "form": "20-F",
                                "filed": "2026-03-15",
                                "fy": 2025,
                                "fp": "FY",
                                "accn": "0001-26-000001",
                            }
                        ],
                        "EUR": [
                            {
                                "start": "2025-01-01",
                                "end": "2025-12-31",
                                "val": 1_100_000_000,
                                "form": "20-F",
                                "filed": "2026-03-15",
                                "fy": 2025,
                                "fp": "FY",
                                "accn": "0001-26-000001",
                            }
                        ],
                    }
                },
                "ProfitLoss": {
                    "units": {
                        "USD": [
                            {
                                "start": "2025-01-01",
                                "end": "2025-12-31",
                                "val": 240_000_000,
                                "form": "20-F",
                                "filed": "2026-03-15",
                                "fy": 2025,
                                "fp": "FY",
                                "accn": "0001-26-000001",
                            }
                        ]
                    }
                },
                "CashFlowsFromUsedInOperatingActivities": {
                    "units": {
                        "USD": [
                            {
                                "start": "2025-01-01",
                                "end": "2025-12-31",
                                "val": 310_000_000,
                                "form": "20-F",
                                "filed": "2026-03-15",
                                "fy": 2025,
                                "fp": "FY",
                                "accn": "0001-26-000001",
                            }
                        ]
                    }
                },
                "NumberOfSharesIssued": {
                    "units": {
                        "shares": [
                            {
                                "end": "2025-12-31",
                                "val": 100_000_000,
                                "form": "20-F",
                                "filed": "2026-03-15",
                                "fy": 2025,
                                "fp": "FY",
                                "accn": "0001-26-000001",
                            }
                        ]
                    }
                },
            }
        },
    }
    facts_ifrs = edgar.parse_company_facts("NBIS", "0001900001", ifrs_payload)
    assert all(f.unit in {"USD", "shares", "USD/shares"} for f in facts_ifrs)
    by_concept = {(f.taxonomy, f.concept): f for f in facts_ifrs}
    assert ("ifrs-full", "Revenues") in by_concept
    assert by_concept[("ifrs-full", "Revenues")].value == 1_200_000_000
    assert ("ifrs-full", "ProfitLoss") in by_concept
    assert ("ifrs-full", "EntityCommonStockSharesOutstanding") in by_concept

    # Verify domain constituent_tier consumer reads 20-F annual USD facts directly!
    rev_fy, ni_fy, _op_fy, _fcf_fy, has_20f = constituent_tier._extract_20f_fy_metrics(
        facts_ifrs,
        datetime(2026, 6, 1, tzinfo=UTC).date(),
        max_stale_days=548,
    )
    assert has_20f is True
    assert rev_fy == 1_200_000_000
    assert ni_fy == 240_000_000

    # 3) Multi-class SPX issuer (V/KKR/STZ): ambiguous DEI Class A + Class B dropped fail-closed,
    #    unambiguous `us-gaap:CommonStockSharesOutstanding` synthesizes fallback!
    multiclass_payload = {
        "cik": 1403161,
        "facts": {
            "dei": {
                "EntityCommonStockSharesOutstanding": {
                    "units": {
                        "shares": [
                            {
                                "end": "2026-06-30",
                                "val": 1_600_000_000,
                                "form": "10-Q",
                                "filed": "2026-07-30",
                                "fy": 2026,
                                "fp": "Q3",
                                "accn": "0001403161-26-000010",
                            },
                            {
                                "end": "2026-06-30",
                                "val": 245_000_000,
                                "form": "10-Q",
                                "filed": "2026-07-30",
                                "fy": 2026,
                                "fp": "Q3",
                                "accn": "0001403161-26-000010",
                            },
                        ]
                    }
                }
            },
            "us-gaap": {
                "CommonStockSharesOutstanding": {
                    "units": {
                        "shares": [
                            {
                                "end": "2026-06-30",
                                "val": 1_950_000_000,
                                "form": "10-Q",
                                "filed": "2026-07-30",
                                "fy": 2026,
                                "fp": "Q3",
                                "accn": "0001403161-26-000010",
                            }
                        ]
                    }
                }
            },
        },
    }
    mc_facts = edgar.parse_company_facts("V", "0001403161", multiclass_payload)
    assert not any(f.taxonomy == "dei" for f in mc_facts)
    fallback_shares = [
        f
        for f in mc_facts
        if f.taxonomy == "us-gaap" and f.concept == "EntityCommonStockSharesOutstanding"
    ]
    assert len(fallback_shares) == 1
    assert fallback_shares[0].value == 1_950_000_000
    # Verify screener._cover_page_shares_pit consumes the fallback seamlessly!
    basis = share_basis.infer_share_basis(mc_facts, latest_bar_date="2026-08-15")
    cover = screener._cover_page_shares_pit(
        mc_facts, datetime(2026, 8, 15, tzinfo=UTC).date(), basis
    )
    assert cover is not None
    assert cover[0] == pytest.approx(1_950_000_000)

    # 4) refresh_fundamentals_edgar persists 20-F USD facts and degrades cleanly on EUR-only.
    def sec_handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if "company_tickers.json" in path:
            return httpx.Response(
                200,
                json={
                    "0": {"cik_str": 1900001, "ticker": "NBIS", "title": "Nebius Group"},
                    "1": {"cik_str": 1900002, "ticker": "EUROADR", "title": "Euro Only ADR"},
                },
            )
        if "CIK0001900001.json" in path and "/submissions/" in path:
            return httpx.Response(
                200,
                json={
                    "cik": "0001900001",
                    "entityName": "Nebius Group",
                    "filings": {
                        "recent": {
                            "form": ["20-F"],
                            "accessionNumber": ["0001-26-000001"],
                            "filingDate": ["2026-03-15"],
                        }
                    },
                },
            )
        if "CIK0001900002.json" in path and "/submissions/" in path:
            return httpx.Response(
                200,
                json={
                    "cik": "0001900002",
                    "entityName": "Euro Only ADR",
                    "filings": {
                        "recent": {
                            "form": ["20-F"],
                            "accessionNumber": ["0002-26-000001"],
                            "filingDate": ["2026-03-15"],
                        }
                    },
                },
            )
        if "CIK0001900001.json" in path and "/companyfacts/" in path:
            return httpx.Response(200, json=ifrs_payload)
        if "CIK0001900002.json" in path and "/companyfacts/" in path:
            return httpx.Response(
                200,
                json={
                    "cik": 1900002,
                    "facts": {
                        "ifrs-full": {
                            "Revenue": {
                                "units": {
                                    "EUR": [
                                        {
                                            "start": "2025-01-01",
                                            "end": "2025-12-31",
                                            "val": 500_000_000,
                                            "form": "20-F",
                                            "filed": "2026-03-15",
                                            "accn": "0002-26-000001",
                                        }
                                    ]
                                }
                            }
                        }
                    },
                },
            )
        return httpx.Response(404)

    sec_http = httpx.Client(
        base_url="https://data.sec.gov",
        headers={"User-Agent": "TradingBoardTest/6.1 test@example.invalid"},
        transport=httpx.MockTransport(sec_handler),
    )
    conn = connect(":memory:")
    try:
        res_edgar = refresh.refresh_fundamentals_edgar(
            conn,
            sec_http,
            ["NBIS", "EUROADR"],
            NOW,
            edgar_limiter=_fast_edgar_limiter(),
            enable_yahoo_estimates=False,
        )
        by_sym = {r.symbol: r for r in res_edgar}
        assert by_sym["FUND_NBIS"].status == "updated"
        assert len(store.get_financial_facts(conn, "NBIS")) >= 4
        assert by_sym["FUND_EUROADR"].status == "unchanged"
        assert "20-F" in (by_sym["FUND_EUROADR"].message or "")
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Deliverable 5: macOS launchd Parity
# ---------------------------------------------------------------------------


def test_v61_launchd_plist_delegates_to_refresh_job_cleanly():
    plist_path = (
        Path(__file__).resolve().parents[2] / "ops" / "launchd" / "com.tradingboard.refresh.plist"
    )
    raw = plist_path.read_text(encoding="utf-8")
    assert "/" + "Users/" not in raw
    assert "/" + "home/" not in raw
    # Makefile `sed` replaces `__REPO__` once per line (no `/g`) -> max 1 occurrence per line!
    for line in raw.splitlines():
        assert line.count("__REPO__") <= 1

    with plist_path.open("rb") as fh:
        data = plistlib.load(fh)
    assert data["Label"] == "com.tradingboard.refresh"
    cmd = data["ProgramArguments"][-1]
    assert "__REPO__" in cmd
    assert 'TB_REPO_ROOT="$PWD"' in cmd
    assert "TB_REFRESH_MODE=eod" in cmd
    assert "ops/systemd/refresh-job.sh" in cmd
    assert data["EnvironmentVariables"]["PATH"] == "__PATH__"
    assert data["EnvironmentVariables"]["LONGBRIDGE_REGION"] == "global"
