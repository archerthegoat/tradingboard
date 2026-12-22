"""Comprehensive tests for v2.4.2a: Yahoo v8 adapter, split self-healing, quarantine,
Longbridge rolling 120-symbol budget, commodity cutover, freshness SLA, and catch-up job."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.actions import refresh
from app.actions.watchlist import ensure_fixed
from app.data import cboe, cftc, fred, freshness, longbridge, store, yahoo
from app.db import connect
from app.domain.bars import Bar
from app.universe import TRACKED

# Thursday 2026-11-05 22:00 UTC = 2026-11-05 17:00 EST (2026-11-05 regular session complete).
NOW = datetime(2026, 11, 5, 22, 0, tzinfo=UTC)


def _fast_limiter() -> yahoo.YahooRateLimiter:
    return yahoo.YahooRateLimiter(
        rate_per_sec=100_000.0, jitter_fraction=0.0, sleeper=lambda _: None
    )


def _epoch(day: str, hour_utc: int = 21) -> int:
    return int(datetime.fromisoformat(f"{day}T{hour_utc:02d}:00:00+00:00").timestamp())


def _yahoo_payload(
    rows: list[tuple[int, float | None, float | None, float | None, float | None, int | None]],
    *,
    tz: str = "America/New_York",
    adjclose: list[float | None] | None = None,
    splits: dict[str, dict[str, object]] | None = None,
) -> dict[str, object]:
    indicators: dict[str, object] = {
        "quote": [
            {
                "open": [r[1] for r in rows],
                "high": [r[2] for r in rows],
                "low": [r[3] for r in rows],
                "close": [r[4] for r in rows],
                "volume": [r[5] for r in rows],
            }
        ]
    }
    if adjclose is not None:
        indicators["adjclose"] = [{"adjclose": adjclose}]
    item: dict[str, object] = {
        "meta": {"exchangeTimezoneName": tz},
        "timestamp": [r[0] for r in rows],
        "indicators": indicators,
    }
    if splits is not None:
        item["events"] = {"splits": splits}
    return {"chart": {"result": [item], "error": None}}


def _bar_rows(days_closes: list[tuple[str, float]], *, hour_utc: int = 21) -> list[tuple]:
    return [(_epoch(d, hour_utc), c, c + 1.0, c - 1.0, c, 1000) for d, c in days_closes]


def _seed(conn, symbol: str, kind: str, closes: list[tuple[str, float]], source: str = "fmp"):
    store.upsert_instrument(conn, symbol, kind, symbol)
    store.upsert_bars(
        conn,
        symbol,
        [Bar(d, c, c + 1.0, c - 1.0, c, 1000.0) for d, c in closes],
        source,
        "2026-11-04T00:00:00+00:00",
    )
    store.mark_full_history(conn, symbol, "2026-11-04T00:00:00+00:00")
    conn.commit()


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "v242a.sqlite")
    try:
        yield c
    finally:
        c.close()


def test_yahoo_provider_symbol_pinning_and_share_classes():
    assert yahoo.provider_symbol("SPX") == "^GSPC"
    assert yahoo.provider_symbol("NDX") == "^NDX"
    assert yahoo.provider_symbol("DJI") == "^DJI"
    assert yahoo.provider_symbol("RUT") == "^RUT"
    assert yahoo.provider_symbol("VIX") == "^VIX"
    assert yahoo.provider_symbol("MOVE") == "^MOVE"
    assert yahoo.provider_symbol("DXY") == "DX-Y.NYB"
    assert yahoo.provider_symbol("US3M") == "^IRX"
    assert yahoo.provider_symbol("US10Y") == "^TNX"
    assert yahoo.provider_symbol("US30Y") == "^TYX"
    assert yahoo.provider_symbol("GOLD") == "GC=F"
    assert yahoo.provider_symbol("SILVER") == "SI=F"
    assert yahoo.provider_symbol("COPPER") == "HG=F"
    assert yahoo.provider_symbol("WTI") == "CL=F"
    assert yahoo.provider_symbol("USDJPY") == "JPY=X"
    assert yahoo.provider_symbol("USDTWD") == "TWD=X"
    assert yahoo.provider_symbol("BRK.B") == "BRK-B"
    assert yahoo.provider_symbol("BF.B") == "BF-B"
    assert yahoo.provider_symbol("aapl") == "AAPL"


def test_yahoo_parse_chart_timezone_null_drop_split_basis_and_partial_session():
    # Uses close (split-adjusted, NOT dividend-adjusted adjclose), drops null/NaN OHLC rows,
    # converts zero volume to None, and maps timestamps using meta.exchangeTimezoneName.
    ny_payload = _yahoo_payload(
        [
            (_epoch("2026-11-03", 14), 100.0, 102.0, 99.0, 101.0, 5000),
            (_epoch("2026-11-04", 14), None, 103.0, 100.0, 102.0, 4000),  # null open -> drop
            (_epoch("2026-11-05", 14), 102.0, 104.0, 101.0, 103.0, 0),  # zero vol -> None
        ],
        tz="America/New_York",
        adjclose=[95.0, 96.0, 97.0],
        splits={
            "1793889000": {
                "date": _epoch("2026-11-05", 14),
                "numerator": 2,
                "denominator": 1,
            }
        },
    )
    bars, splits = yahoo.parse_chart(ny_payload)
    assert bars == [
        Bar("2026-11-03", 100.0, 102.0, 99.0, 101.0, 5000.0),
        Bar("2026-11-05", 102.0, 104.0, 101.0, 103.0, None),
    ]
    assert len(splits) == 1
    assert (splits[0].date, splits[0].ratio) == ("2026-11-05", 2.0)

    # 2026-11-04 23:30 UTC is 2026-11-05 08:30 in Asia/Tokyo -> must map to 2026-11-05.
    tokyo_ts = int(datetime(2026, 11, 4, 23, 30, tzinfo=UTC).timestamp())
    tokyo_bars, _ = yahoo.parse_chart(
        _yahoo_payload([(tokyo_ts, 152.0, 153.0, 151.0, 152.5, 0)], tz="Asia/Tokyo")
    )
    assert [b.date for b in tokyo_bars] == ["2026-11-05"]

    # Partial session (2026-11-06 10:00 ET is still open) is excluded by _complete.
    midday_now = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)
    partial_bars = [
        Bar("2026-11-05", 10.0, 11.0, 9.0, 10.5, 100.0),
        Bar("2026-11-06", 10.5, 12.0, 10.0, 11.5, 100.0),
    ]
    assert [b.date for b in refresh._complete(partial_bars, midday_now)] == ["2026-11-05"]


def test_yahoo_rate_limiter_pacing_and_429_circuit_breaker():
    clock_now = [100.0]
    waits: list[float] = []
    limiter = yahoo.YahooRateLimiter(
        rate_per_sec=2.0,
        jitter_fraction=0.30,
        clock=lambda: clock_now[0],
        sleeper=waits.append,
        jitter_fn=lambda lo, hi: hi,  # deterministic 1.3x jitter -> 0.65s interval
    )
    assert limiter.acquire() == 0.0
    assert limiter.acquire() == pytest.approx(0.65)
    assert limiter.acquire() == pytest.approx(1.30)
    assert waits == [pytest.approx(0.65), pytest.approx(1.30)]

    # 429/999 backoff (5, 15, 30), query1/query2 failover, and breaker counting once per symbol.
    calls = 0
    seen_hosts: list[str] = []
    backoff_sleeps: list[float] = []

    def handler_429(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        seen_hosts.append(request.url.host)
        return httpx.Response(429 if calls % 2 else 999, request=request)

    http = httpx.Client(base_url="https://yahoo.test", transport=httpx.MockTransport(handler_429))
    breaker = yahoo.YahooCircuitBreaker(max_consecutive=5)

    # First symbol burns 4 attempts (3 backoffs: 5, 15, 30), incrementing breaker ONLY ONCE.
    with pytest.raises(yahoo.YahooRateLimitError):
        yahoo.fetch_daily_with_events(
            http,
            "AAPL",
            "2026-11-01",
            "2026-11-05",
            limiter=_fast_limiter(),
            breaker=breaker,
            sleeper=backoff_sleeps.append,
            jitter_fn=lambda lo, hi: 1.0,
        )
    assert calls == 4
    assert seen_hosts == [
        "yahoo.test",
        "query2.finance.yahoo.com",
        "query1.finance.yahoo.com",
        "query2.finance.yahoo.com",
    ]
    assert backoff_sleeps == [5.0, 15.0, 30.0]
    assert breaker.consecutive_rate_limits == 1
    assert breaker.is_open is False

    # Symbols 2..4 increment breaker to 4 (still closed).
    for sym in ("MSFT", "AMZN", "META"):
        with pytest.raises(yahoo.YahooRateLimitError):
            yahoo.fetch_daily_with_events(
                http,
                sym,
                "2026-11-01",
                "2026-11-05",
                limiter=_fast_limiter(),
                breaker=breaker,
                sleeper=backoff_sleeps.append,
                jitter_fn=lambda lo, hi: 1.0,
            )
    assert breaker.consecutive_rate_limits == 4
    assert breaker.is_open is False

    # 5th consecutive exhausted symbol trips the breaker.
    with pytest.raises(yahoo.YahooRateLimitError):
        yahoo.fetch_daily_with_events(
            http,
            "GOOGL",
            "2026-11-01",
            "2026-11-05",
            limiter=_fast_limiter(),
            breaker=breaker,
            sleeper=backoff_sleeps.append,
            jitter_fn=lambda lo, hi: 1.0,
        )
    assert calls == 20
    assert breaker.consecutive_rate_limits == 5
    assert breaker.is_open is True

    # 6th symbol is short-circuited before any HTTP request hits the transport.
    with pytest.raises(yahoo.YahooRateLimitError):
        yahoo.fetch_daily_with_splits(
            http,
            "NVDA",
            "2026-11-01",
            "2026-11-05",
            limiter=_fast_limiter(),
            breaker=breaker,
            sleeper=backoff_sleeps.append,
        )
    assert calls == 20


def test_yahoo_retry_after_parsing_jitter_and_endpoint_failover():
    from email.utils import format_datetime

    # Numeric Retry-After clamped to [1.0, 60.0] with ±25% jitter.
    r_num = httpx.Response(429, headers={"Retry-After": "10"})
    assert yahoo._compute_retry_delay(r_num, 5.0, lambda lo, hi: 1.0) == pytest.approx(10.0)
    assert yahoo._compute_retry_delay(r_num, 5.0, lambda lo, hi: lo) == pytest.approx(7.5)
    assert yahoo._compute_retry_delay(r_num, 5.0, lambda lo, hi: hi) == pytest.approx(12.5)
    assert yahoo._compute_retry_delay(
        httpx.Response(429, headers={"Retry-After": "0"}), 5.0, lambda lo, hi: 1.0
    ) == pytest.approx(1.0)
    assert yahoo._compute_retry_delay(
        httpx.Response(429, headers={"Retry-After": "300"}), 5.0, lambda lo, hi: 1.0
    ) == pytest.approx(60.0)

    # HTTP-date Retry-After parses cleanly and clamps within [1.0, 60.0].
    future_hdr = format_datetime(datetime.now(UTC) + timedelta(seconds=120), usegmt=True)
    assert yahoo._compute_retry_delay(
        httpx.Response(429, headers={"Retry-After": future_hdr}), 5.0, lambda lo, hi: 1.0
    ) == pytest.approx(60.0)

    # Missing/garbage Retry-After falls back to base_sec.
    assert yahoo._compute_retry_delay(
        httpx.Response(429, headers={"Retry-After": "not-a-delay"}), 5.0, lambda lo, hi: 1.0
    ) == pytest.approx(5.0)

    # fetch_instrument_meta & fetch_earnings_trend failover to query2 and count once per symbol.
    meta_hosts: list[str] = []

    def meta_handler(req: httpx.Request) -> httpx.Response:
        meta_hosts.append(req.url.host)
        if req.url.host == "query2.finance.yahoo.com":
            return httpx.Response(
                200,
                json={
                    "chart": {"result": [{"meta": {"instrumentType": "EQUITY", "shortName": "X"}}]}
                },
            )
        return httpx.Response(429, headers={"Retry-After": "2"}, request=req)

    meta_sleeps: list[float] = []
    meta_http = httpx.Client(base_url=yahoo.BASE_URL, transport=httpx.MockTransport(meta_handler))
    meta_breaker = yahoo.YahooCircuitBreaker(max_consecutive=2)
    meta = yahoo.fetch_instrument_meta(
        meta_http,
        "AAPL",
        limiter=_fast_limiter(),
        breaker=meta_breaker,
        sleeper=meta_sleeps.append,
        backoff_seconds=(1.0, 2.0),
        jitter_fn=lambda lo, hi: 1.0,
    )
    assert meta is not None and meta.instrument_type == "EQUITY"
    assert meta_hosts == ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]
    assert meta_sleeps == [2.0]
    assert meta_breaker.consecutive_rate_limits == 0

    trend_hosts: list[str] = []

    def trend_handler(req: httpx.Request) -> httpx.Response:
        trend_hosts.append(req.url.host)
        return httpx.Response(429, request=req)

    trend_http = httpx.Client(base_url=yahoo.BASE_URL, transport=httpx.MockTransport(trend_handler))
    with pytest.raises(yahoo.YahooRateLimitError):
        yahoo.fetch_earnings_trend(
            trend_http,
            "AAPL",
            NOW.date(),
            limiter=_fast_limiter(),
            breaker=meta_breaker,
            sleeper=lambda _: None,
            backoff_seconds=(0.0, 0.0),
            jitter_fn=lambda lo, hi: 1.0,
            crumb="test",
        )
    assert trend_hosts == [
        "query1.finance.yahoo.com",
        "query2.finance.yahoo.com",
        "query1.finance.yahoo.com",
    ]
    assert meta_breaker.consecutive_rate_limits == 1


def test_yahoo_split_self_healing_rewrites_atomically_and_heals_quarantine(conn):
    _seed(
        conn,
        "SNDK",
        "stock",
        [("2010-01-04", 20.0), ("2026-11-03", 100.0), ("2026-11-04", 102.0)],
        source="yahoo",
    )
    # Mark previously quarantined to prove split self-healing clears quarantine.
    store.upsert_freshness(
        conn,
        dataset_key="SNDK",
        dataset_group="bars",
        source="yahoo",
        as_of="2026-11-04",
        sla_sessions=1,
        state="quarantined",
        last_error="prior unexplained jump",
        updated_at="2026-11-04T22:00:00+00:00",
    )
    conn.commit()
    gen_before = store.read_generation(conn)

    requests_seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request.url.params["period1"])
        # Full vs incremental: Yahoo returns 2:1 split-adjusted history + split event on 2026-11-05.
        is_full = int(request.url.params["period1"]) <= _epoch("2010-01-05", 0)
        rows = (
            _bar_rows(
                [
                    ("2010-01-04", 10.0),
                    ("2026-11-03", 50.0),
                    ("2026-11-04", 51.0),
                    ("2026-11-05", 52.0),
                ]
            )
            if is_full
            else _bar_rows([("2026-11-03", 50.0), ("2026-11-04", 51.0), ("2026-11-05", 52.0)])
        )
        return httpx.Response(
            200,
            json=_yahoo_payload(
                rows,
                splits={
                    "split1": {
                        "date": _epoch("2026-11-05", 14),
                        "numerator": 2,
                        "denominator": 1,
                    }
                },
            ),
        )

    http = httpx.Client(base_url="https://yahoo.test", transport=httpx.MockTransport(handler))
    (res,) = refresh.refresh_symbols(
        conn, None, ["SNDK"], NOW, source="yahoo", yahoo_http=http, yahoo_limiter=_fast_limiter()
    )

    assert len(requests_seen) == 2
    assert res.status == "revised"
    assert "拆股自愈" in (res.message or "")
    assert store.read_generation(conn) > gen_before
    assert [(b.date, b.close) for b in store.get_bars(conn, "SNDK")] == [
        ("2010-01-04", 10.0),
        ("2026-11-03", 50.0),
        ("2026-11-04", 51.0),
        ("2026-11-05", 52.0),
    ]
    assert store.list_freshness(conn)["SNDK"]["state"] == "ok"


def test_yahoo_unexplained_scale_break_quarantines_and_preserves_old_bars(conn):
    _seed(
        conn,
        "STKB",
        "stock",
        [("2010-01-04", 20.0), ("2026-11-03", 100.0), ("2026-11-04", 102.0)],
        source="yahoo",
    )
    store.insert_watchlist(conn, "STKB", "watch", False, NOW.isoformat())
    conn.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        rows = _bar_rows(
            [
                ("2010-01-04", 10.0),
                ("2026-11-03", 50.0),
                ("2026-11-04", 51.0),
                ("2026-11-05", 52.0),
            ]
        )
        # No split event explaining the 50% scale jump -> MUST quarantine!
        return httpx.Response(200, json=_yahoo_payload(rows, splits={}))

    http = httpx.Client(base_url="https://yahoo.test", transport=httpx.MockTransport(handler))
    (res,) = refresh.refresh_symbols(
        conn, None, ["STKB"], NOW, source="yahoo", yahoo_http=http, yahoo_limiter=_fast_limiter()
    )

    assert res.status == "failed"
    assert refresh.QUARANTINE_MESSAGE in (res.message or "")
    # Old bars are strictly preserved intact.
    assert [(b.date, b.close) for b in store.get_bars(conn, "STKB")] == [
        ("2010-01-04", 20.0),
        ("2026-11-03", 100.0),
        ("2026-11-04", 102.0),
    ]
    rec = store.list_freshness(conn)["STKB"]
    assert rec["state"] == "quarantined"
    assert refresh.QUARANTINE_MESSAGE in str(rec["last_error"])

    snap = freshness.evaluate_freshness(conn, NOW, include_spx=True)
    quarantined_items = [it for it in snap.stale if it.key == "STKB"]
    assert len(quarantined_items) == 1
    assert quarantined_items[0].state == "quarantined"
    assert freshness.has_sla_breach(snap, check_groups=("bars",)) is True


def test_yahoo_commodity_cutover_replaces_fmp_spot_without_splicing(conn):
    _seed(
        conn,
        "GOLD",
        "future",
        [("2010-01-04", 1120.0), ("2026-11-04", 2680.0)],
        source="fmp",
    )
    seen_tickers: list[str] = []
    seen_starts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_tickers.append(request.url.path.rsplit("/", 1)[-1])
        seen_starts.append(int(request.url.params["period1"]))
        return httpx.Response(
            200,
            json=_yahoo_payload(
                _bar_rows(
                    [
                        ("2010-01-04", 1125.0),
                        ("2026-11-04", 2710.0),  # >1% futures vs spot basis
                        ("2026-11-05", 2720.0),
                    ]
                )
            ),
        )

    http = httpx.Client(base_url="https://yahoo.test", transport=httpx.MockTransport(handler))
    res, disc = refresh._yahoo_refresh_one(
        conn, http, "GOLD", NOW, limiter=_fast_limiter(), breaker=yahoo.YahooCircuitBreaker()
    )
    assert seen_tickers == ["GC=F"]
    assert seen_starts[0] <= _epoch("2010-01-05", 0)  # full re-backfill, NEVER incremental splice
    assert res.status == "revised"
    assert disc is not None and disc["old_source"] == "fmp"
    assert store.last_source(conn, "GOLD") == "yahoo"
    assert [(b.date, b.close) for b in store.get_bars(conn, "GOLD")] == [
        ("2010-01-04", 1125.0),
        ("2026-11-04", 2710.0),
        ("2026-11-05", 2720.0),
    ]


def test_yahoo_splice_tolerance_prices_and_rates_plus_fred_crosscheck(conn):
    # Price within 0.3% tolerance splices cleanly across legacy FMP -> Yahoo.
    _seed(conn, "XLK", "etf", [("2010-01-04", 20.0), ("2026-11-04", 200.0)], source="fmp")
    # Rate within 2 bp (0.02) splices cleanly; > 2 bp triggers quarantine formatted in bp.
    _seed(conn, "US10Y", "rate", [("2010-01-04", 3.80), ("2026-11-04", 4.30)], source="fmp")
    _seed(conn, "US30Y", "rate", [("2010-01-04", 4.50), ("2026-11-04", 4.60)], source="fmp")

    def handler(request: httpx.Request) -> httpx.Response:
        ticker = request.url.path.rsplit("/", 1)[-1]
        if ticker == "XLK":
            # 0.2% overlap diff <= 0.3% -> splice allowed.
            return httpx.Response(
                200,
                json=_yahoo_payload(_bar_rows([("2026-11-04", 200.4), ("2026-11-05", 202.0)])),
            )
        if ticker == "^TNX":
            # 1 bp diff (0.01 <= 0.02) -> splice allowed.
            return httpx.Response(
                200,
                json=_yahoo_payload(_bar_rows([("2026-11-04", 4.31), ("2026-11-05", 4.33)])),
            )
        # ^TYX: 5 bp diff (0.05 > 0.02) across FMP -> Yahoo -> quarantine!
        return httpx.Response(
            200,
            json=_yahoo_payload(_bar_rows([("2026-11-04", 4.65), ("2026-11-05", 4.68)])),
        )

    http = httpx.Client(base_url="https://yahoo.test", transport=httpx.MockTransport(handler))
    r_xlk, r_10y, r_30y = refresh.refresh_symbols(
        conn,
        None,
        ["XLK", "US10Y", "US30Y"],
        NOW,
        source="yahoo",
        yahoo_http=http,
        yahoo_limiter=_fast_limiter(),
    )
    assert r_xlk.status == "updated"
    assert r_10y.status == "updated"
    assert r_30y.status == "failed"
    assert "5.0bp" in (r_30y.message or "")
    assert store.list_freshness(conn)["US30Y"]["state"] == "quarantined"

    # FRED DGS cross-check: alerts > 15 bp, quiet <= 15 bp.
    assert freshness.check_rate_basis_divergence(4.33, 4.30) is None
    assert freshness.check_rate_basis_divergence(4.33, 4.10) == pytest.approx(23.0)

    def fred_handler(request: httpx.Request) -> httpx.Response:
        sid = request.url.params["id"]
        val = "4.10" if sid == "DGS10" else "4.58"
        return httpx.Response(200, text=f"DATE,VALUE\n2026-11-05,{val}\n2026-11-04,{val}\n")

    fred_http = httpx.Client(
        base_url="https://fred.test", transport=httpx.MockTransport(fred_handler)
    )
    alerts = freshness.cross_check_fred_rates(conn, fred_http)
    assert [a["symbol"] for a in alerts] == ["US10Y"]
    assert alerts[0]["divergence_bp"] == pytest.approx(23.0)


def test_longbridge_rolling_30d_budget_cap_unadjusted_and_core_reservation(conn, monkeypatch):
    # Verify Longbridge CLI defaults to `--adjust none` (unadjusted, zero dividend drift).
    seen_cmds: list[list[str]] = []

    def fake_run_cli(args: list[str]) -> str:
        seen_cmds.append(args)
        return (
            '[{"time":"2026-11-05T21:00:00Z","open":"100","high":"102",'
            '"low":"99","close":"101","volume":"1000"}]'
        )

    lb_bars = longbridge.fetch_daily("XLK", "2026-11-01", "2026-11-05", run=fake_run_cli)
    assert len(lb_bars) == 1
    assert "--adjust" in seen_cmds[0]
    assert seen_cmds[0][seen_cmds[0].index("--adjust") + 1] == "none"
    assert "no" not in seen_cmds[0]

    # Rolling 30-day distinct symbol budget: cap=2 allows A & B (+ repeat A), blocks C.
    for sym in ("STKA", "STKB", "STKC"):
        store.upsert_instrument(conn, sym, "stock", sym)
    conn.commit()

    lb_called: list[str] = []

    def fake_lb_daily(symbol: str, start: str, end: str) -> list[Bar]:
        lb_called.append(symbol)
        return [Bar("2026-11-05", 100.0, 102.0, 99.0, 101.0, 1000.0)]

    monkeypatch.setattr(refresh.longbridge, "fetch_daily", fake_lb_daily)
    failing_yahoo = httpx.Client(
        base_url="https://yahoo.test",
        transport=httpx.MockTransport(lambda r: httpx.Response(500, request=r)),
    )

    r1, r2, r3 = refresh.refresh_symbols(
        conn,
        None,
        ["STKA", "STKB", "STKC"],
        NOW,
        source="yahoo",
        yahoo_http=failing_yahoo,
        yahoo_limiter=_fast_limiter(),
        lb_budget_cap=2,
    )
    assert (r1.status, r2.status, r3.status) == ("updated", "updated", "failed")
    assert r3.message == refresh.LB_BUDGET_EXHAUSTED_MESSAGE
    assert lb_called == ["STKA", "STKB"]
    assert store.count_longbridge_budget(conn, "2026-11-05") == 2

    # Re-using STKA (already inside rolling 30d window) is still permitted at cap=2.
    (r1_again,) = refresh.refresh_symbols(
        conn,
        None,
        ["STKA"],
        NOW,
        source="yahoo",
        yahoo_http=failing_yahoo,
        yahoo_limiter=_fast_limiter(),
        lb_budget_cap=2,
    )
    assert r1_again.status == "unchanged"
    assert store.count_longbridge_budget(conn, "2026-11-05") == 2

    # Rolling 30-day window expiry: 31 days later old entries expire & prune on write.
    assert store.count_longbridge_budget(conn, "2026-12-06") == 0
    assert store.can_use_longbridge_budget(conn, "STKC", "2026-12-06", cap=2) is True
    store.record_longbridge_budget_use(conn, "STKC", "2026-12-06")
    conn.commit()
    assert store.count_longbridge_budget(conn, "2026-12-06") == 1
    assert conn.execute("SELECT COUNT(*) FROM longbridge_symbol_budget").fetchone()[0] == 1

    # In refresh_spx_bars, Longbridge fallback is reserved for core/watchlist/basket members:
    # ordinary SPX stock ("ZZZ") does NOT call LB, while basket member ("MU") DOES!
    lb_called.clear()
    _seed(conn, "SPY", "etf", [("2026-11-05", 500.0)], source="yahoo")
    spx_res = refresh.refresh_spx_bars(
        conn,
        None,
        NOW,
        symbols=["ZZZ", "MU"],
        source="yahoo",
        yahoo_http=failing_yahoo,
        yahoo_limiter=_fast_limiter(),
        lb_budget_cap=10,
    )
    by_sym = {r.symbol: r for r in spx_res}
    assert by_sym["ZZZ"].status == "failed"
    assert by_sym["MU"].status == "updated"
    assert lb_called == ["MU"]


def test_rebackfill_yahoo_replaces_legacy_spx_and_emits_discrepancies(conn):
    _seed(conn, "SPY", "etf", [("2026-11-05", 500.0)], source="yahoo")
    # 260+ bars for STKA (legacy FMP) and STKY (already Yahoo).
    base_days = [(f"2025-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}", 100.0) for i in range(260)]
    base_days[-1] = ("2026-11-05", 100.0)
    _seed(conn, "STKA", "stock", base_days, source="fmp")
    _seed(conn, "STKY", "stock", base_days, source="yahoo")
    # Mixed-source (older FMP + latest incremental Yahoo) MUST still be re-backfilled.
    _seed(conn, "STKMIX", "stock", base_days[:-1], source="fmp")
    store.upsert_bars(
        conn,
        "STKMIX",
        [Bar("2026-11-05", 100.0, 101.0, 99.0, 100.0, 1000.0)],
        "yahoo",
        "2026-11-05T21:00:00+00:00",
    )
    conn.commit()
    assert store.last_source(conn, "STKMIX") == "yahoo"
    assert store.has_non_yahoo_bars(conn, "STKMIX") is True

    fetched_tickers: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        ticker = request.url.path.rsplit("/", 1)[-1]
        fetched_tickers.append(ticker)
        return httpx.Response(
            200,
            json=_yahoo_payload(_bar_rows([("2010-01-04", 20.0), ("2026-11-05", 101.5)])),
        )

    http = httpx.Client(base_url="https://yahoo.test", transport=httpx.MockTransport(handler))
    discrepancies: list[dict[str, object]] = []
    results = refresh.refresh_spx_bars(
        conn,
        None,
        NOW,
        symbols=["STKA", "STKY", "STKMIX"],
        source="yahoo",
        yahoo_http=http,
        yahoo_limiter=_fast_limiter(),
        rebackfill_yahoo=True,
        discrepancies=discrepancies,
    )
    by_sym = {r.symbol: r for r in results}
    assert fetched_tickers == ["STKA", "STKMIX"]
    assert by_sym["STKY"].status == "unchanged"
    assert by_sym["STKA"].status == "revised"
    assert by_sym["STKMIX"].status == "revised"
    assert store.last_source(conn, "STKA") == "yahoo"
    assert store.has_non_yahoo_bars(conn, "STKMIX") is False
    assert len(discrepancies) == 2
    assert {d["symbol"] for d in discrepancies} == {"STKA", "STKMIX"}


def test_zero_fmp_calls_with_default_env_and_sla_exit_codes(tmp_path, monkeypatch):
    from scripts import refresh as refresh_script

    db_file = tmp_path / "zero_fmp.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    # Even when FMP_API_KEY IS present, default refresh must make ZERO FMP calls!
    monkeypatch.setenv("FMP_API_KEY", "must-never-be-called")
    monkeypatch.setattr(refresh_script, "_now", lambda: NOW)
    monkeypatch.setattr(yahoo, "RATE_LIMITER", _fast_limiter())
    monkeypatch.setattr(
        refresh_script.fmp,
        "client",
        lambda: (_ for _ in ()).throw(AssertionError("FMP must never be invoked in default mode")),
    )
    monkeypatch.setattr(
        refresh_script.yahoo,
        "client",
        lambda: httpx.Client(
            base_url="https://yahoo.test",
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    json=_yahoo_payload(_bar_rows([("2010-01-04", 50.0), ("2026-11-05", 100.0)])),
                )
            ),
        ),
    )

    fred_date = ["2026-11-05"]
    monkeypatch.setattr(
        refresh_script.fred,
        "client",
        lambda: httpx.Client(
            base_url="https://fred.test",
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, text=f"DATE,VALUE\n{fred_date[0]},4.2\n")
            ),
        ),
    )
    monkeypatch.setattr(
        refresh_script.cboe,
        "client",
        lambda: httpx.Client(
            base_url="https://cboe.test",
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    text=(
                        "DATE,SKEW\n11/05/2026,142.0\n"
                        if r.url.path.endswith("SKEW_History.csv")
                        else "DATE,VVIX\n11/05/2026,102.0\n"
                        if r.url.path.endswith("VVIX_History.csv")
                        else "DATE,OPEN,HIGH,LOW,CLOSE\n11/05/2026,18,19,17,18.2\n"
                    ),
                )
            ),
        ),
    )
    monkeypatch.setattr(
        refresh_script.cftc,
        "client",
        lambda: httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    json=[
                        {
                            "report_date_as_yyyy_mm_dd": "2026-11-03T00:00:00.000",
                            "noncomm_positions_long_all": "100000",
                            "noncomm_positions_short_all": "80000",
                        }
                    ],
                )
            )
        ),
    )
    monkeypatch.setattr(
        refresh_script.nasdaq,
        "RATE_LIMITER",
        refresh_script.nasdaq.NasdaqRateLimiter(rate_per_sec=1000.0, sleeper=lambda _: None),
    )
    monkeypatch.setattr(
        refresh_script.nasdaq,
        "client",
        lambda: httpx.Client(
            base_url="https://nasdaq.test",
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    json={
                        "data": {
                            "rows": [
                                {"symbol": "NVDA", "time": "time-after-hours"}
                                if r.url.params.get("date") == "2026-11-18"
                                else {"symbol": "AAPL", "time": "time-not-supplied"}
                            ]
                        }
                    },
                )
            ),
        ),
    )
    monkeypatch.setattr(
        refresh_script.shiller,
        "client",
        lambda: httpx.Client(
            base_url="https://shiller.test",
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    text="Date,PE10\n2026-10-01,36.5\n",
                )
            ),
        ),
    )
    monkeypatch.setattr(
        refresh_script.squeezemetrics,
        "client",
        lambda: httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    text="date,price,dix,gex\n2026-11-05,5800.0,0.43,5070000000\n",
                )
            )
        ),
    )
    monkeypatch.setattr(
        refresh_script,
        "capture_flows",
        lambda conn, symbols, now, **kw: [refresh.SymbolResult(s, "updated", 1) for s in symbols],
    )
    monkeypatch.setattr(refresh, "spx_universe_symbols", lambda: ("STKA",))

    assert refresh_script.main([]) == 0
    c_earn = connect(db_file)
    try:
        details = store.earnings_details(c_earn)
        nvda_e = [d for d in details if d["symbol"] == "NVDA"]
        assert nvda_e and nvda_e[0]["timing"] == "AMC" and nvda_e[0]["source"] == "nasdaq"
    finally:
        c_earn.close()
    assert refresh_script.main(["--spx"]) == 0
    assert refresh_script.main(["--catchup"]) == 0

    # SLA breach check: age HY_OAS by 10 trading sessions -> exit code MUST be 1 despite HTTP 200!
    c = connect(db_file)
    try:
        c.execute("DELETE FROM series_points WHERE series = 'HY_OAS'")
        store.upsert_series(c, "HY_OAS", [("2026-10-15", 3.5)], "fred", NOW.isoformat())
        c.commit()
    finally:
        c.close()

    fred_date[0] = "2026-10-15"
    assert refresh_script.main([]) == 1

    # US Holiday exemption: Thanksgiving Thursday 2026-11-26 18:00 ET -> expected_session = 11-25!
    thanksgiving = datetime(2026, 11, 26, 23, 0, tzinfo=UTC)
    assert freshness.latest_us_session(thanksgiving) == "2026-11-25"
    # NYSE Rule 7.2: Friday 2027-12-31 remains a trading day even though 2028-01-01 is Saturday,
    # and _nyse_holidays(2028) does not contain prior-year Dec 31.
    dec31_2027 = datetime(2027, 12, 31, tzinfo=UTC).date()
    assert freshness.is_nyse_trading_day(dec31_2027) is True
    assert dec31_2027 not in freshness._nyse_holidays(2028)
    # Multi-day total outage: SPY stuck at 2026-11-05 while now is 2026-11-12 -> lag=5 -> SLA fail!
    outage_now = datetime(2026, 11, 12, 23, 0, tzinfo=UTC)
    c2 = connect(db_file)
    try:
        snap_outage = freshness.evaluate_freshness(c2, outage_now, include_spx=False)
        assert snap_outage.expected_session == "2026-11-12"
        assert freshness.has_sla_breach(snap_outage, check_groups=("bars",)) is True
    finally:
        c2.close()


def test_catchup_idempotency_and_systemd_catchup_job_and_timer(conn, tmp_path, monkeypatch):
    ensure_fixed(conn, NOW)
    # Seed all core bars, macro bars, cross-asset dividends, FRED, CBOE, and CFTC at fresh dates.
    for sym in [*freshness.CORE_BAR_SYMBOLS, *freshness.MACRO_BAR_LIST]:
        _seed(conn, sym, "etf", [("2010-01-04", 50.0), ("2026-11-05", 100.0)], source="yahoo")
    for sym in freshness.CROSS_ASSET_DIVIDEND_SYMBOLS:
        store.replace_dividends(conn, sym, "2010-01-04", "2026-11-05", [], "yahoo", NOW.isoformat())
    for k in fred.SERIES:
        store.upsert_series(conn, k, [("2026-11-05", 4.2)], "fred", NOW.isoformat())
    for k in cboe.SERIES:
        store.upsert_series(conn, k, [("2026-11-05", 18.0)], "cboe", NOW.isoformat())
    for sym in cftc.CONTRACTS:
        store.upsert_cot(
            conn, sym, [cftc.CotReport("2026-11-03", 100000.0, 80000.0)], NOW.isoformat()
        )
    conn.commit()

    called_tickers: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        ticker = request.url.path.rsplit("/", 1)[-1]
        called_tickers.append(ticker)
        return httpx.Response(
            200,
            json=_yahoo_payload(_bar_rows([("2026-11-04", 100.0), ("2026-11-05", 101.0)])),
        )

    y_http = httpx.Client(base_url="https://yahoo.test", transport=httpx.MockTransport(handler))
    # Idempotent when everything is fresh: 0 HTTP requests!
    empty_res = refresh.refresh_catchup(
        conn, y_http, None, None, None, NOW, yahoo_limiter=_fast_limiter()
    )
    assert empty_res == []
    assert called_tickers == []

    # Roll XLK and DXY back by 1 session -> catch-up fetches ONLY those two symbols!
    conn.execute("DELETE FROM daily_bars WHERE symbol IN ('XLK', 'DXY') AND date = '2026-11-05'")
    _seed(conn, "XLK", "etf", [("2010-01-04", 50.0), ("2026-11-04", 100.0)], source="yahoo")
    _seed(conn, "DXY", "index", [("2010-01-04", 80.0), ("2026-11-04", 100.0)], source="yahoo")

    # Fetch error at lag=1 (still within SLA=1) MUST preserve last_error across persist_freshness,
    # and clear when a subsequent HTTP 200 refresh returns unchanged or updated.
    freshness.record_fetch_errors(
        conn, [refresh.SymbolResult("XLK", "failed", 0, "transient timeout")], NOW
    )
    snap_with_err = freshness.evaluate_freshness(conn, NOW, include_spx=False)
    freshness.persist_freshness(conn, snap_with_err, NOW)
    conn.commit()
    assert store.list_freshness(conn)["XLK"]["last_error"] == "transient timeout"

    freshness.record_fetch_errors(conn, [refresh.SymbolResult("XLK", "unchanged", 0)], NOW)
    conn.commit()
    assert store.list_freshness(conn)["XLK"]["last_error"] is None

    fixed_res = refresh.refresh_catchup(
        conn, y_http, None, None, None, NOW, yahoo_limiter=_fast_limiter()
    )
    assert [r.symbol for r in fixed_res] == ["XLK", "DXY"]
    assert all(r.status == "updated" for r in fixed_res)
    assert called_tickers == ["XLK", "DX-Y.NYB"]
    assert store.list_freshness(conn)["XLK"]["last_error"] is None

    # Catch-up MUST reserve Longbridge fallback for core/watchlist/basket symbols only:
    # active lagging SPX stock ("JNJ") must NOT call Longbridge, basket stock ("MU") MAY,
    # and retired zombie symbol ("OLDZOMBIE") is ignored by freshness & pruned from the ledger
    # while keeping its historical `daily_bars` intact.
    _seed(conn, "JNJ", "stock", [("2010-01-04", 50.0), ("2026-11-04", 100.0)], source="yahoo")
    _seed(conn, "MU", "stock", [("2010-01-04", 50.0), ("2026-11-04", 100.0)], source="yahoo")
    _seed(conn, "OLDZOMBIE", "stock", [("2010-01-04", 50.0), ("2026-11-01", 80.0)], source="legacy")
    store.upsert_freshness(
        conn,
        dataset_key="OLDZOMBIE",
        dataset_group="bars",
        source="legacy",
        as_of="2026-11-01",
        sla_sessions=1,
        state="stale",
        last_error="retired ticker",
        updated_at=NOW.isoformat(),
    )
    conn.commit()
    lb_catchup_called: list[str] = []

    def fake_lb_catchup(symbol: str, start: str, end: str) -> list[Bar]:
        lb_catchup_called.append(symbol)
        return [
            Bar("2026-11-04", 100.0, 101.0, 99.0, 100.0, 1000.0),
            Bar("2026-11-05", 100.0, 102.0, 99.0, 101.0, 1000.0),
        ]

    monkeypatch.setattr(refresh.longbridge, "fetch_daily", fake_lb_catchup)
    failing_yahoo = httpx.Client(
        base_url="https://yahoo.test",
        transport=httpx.MockTransport(lambda r: httpx.Response(500, request=r)),
    )
    catchup_fb = refresh.refresh_catchup(
        conn, failing_yahoo, None, None, None, NOW, yahoo_limiter=_fast_limiter()
    )
    fb_by_sym = {r.symbol: r for r in catchup_fb}
    assert fb_by_sym["JNJ"].status == "failed"
    assert fb_by_sym["MU"].status == "updated"
    assert "OLDZOMBIE" not in fb_by_sym
    assert "OLDZOMBIE" not in store.list_freshness(conn)
    assert len(store.get_bars(conn, "OLDZOMBIE")) == 2
    assert lb_catchup_called == ["MU"]

    # Verify systemd catch-up timer/service files, placeholder rendering, and catchup mode.
    repo_root = Path(__file__).resolve().parents[2]
    timer_text = (repo_root / "ops/systemd/tradingboard-refresh-catchup.timer").read_text()
    svc_text = (repo_root / "ops/systemd/tradingboard-refresh-catchup.service.tmpl").read_text()
    assert "OnCalendar=Tue..Sat 08:15:00 Asia/Shanghai" in timer_text
    assert "Environment=TB_REFRESH_MODE=catchup" in svc_text
    rendered = (
        svc_text.replace("__USER__", "tbuser")
        .replace("__REPO__", "/srv/tb")
        .replace("__PATH__", "/usr/local/bin:/usr/bin:/bin")
    )
    assert "__USER__" not in rendered and "__REPO__" not in rendered and "__PATH__" not in rendered
    assert "Environment=PATH=/usr/local/bin:/usr/bin:/bin" in rendered

    # Run refresh-job.sh in TB_REFRESH_MODE=catchup with stub uv & make.
    repo = tmp_path / "repo"
    (repo / "backend").mkdir(parents=True)
    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls_log = tmp_path / "catchup_calls.log"
    uv_stub = stubs / "uv"
    uv_stub.write_text(f'#!/usr/bin/env bash\necho "uv $*" >> "{calls_log}"\nexit 0\n')
    os.chmod(uv_stub, 0o755)
    make_stub = stubs / "make"
    make_stub.write_text(f'#!/usr/bin/env bash\necho "make $*" >> "{calls_log}"\nexit 99\n')
    os.chmod(make_stub, 0o755)

    res = subprocess.run(
        ["/bin/bash", str(repo_root / "ops/systemd/refresh-job.sh")],
        env={
            "PATH": f"{stubs}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "TB_REPO_ROOT": str(repo),
            "TB_REFRESH_LOG": str(repo / "data/logs/refresh.log"),
            "TB_MAKE_BIN": str(make_stub),
            "TB_UV_BIN": str(uv_stub),
            "TB_REFRESH_MODE": "catchup",
        },
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    logged = calls_log.read_text().splitlines()
    assert any("python -m scripts.refresh --catchup" in line for line in logged)
    assert any("tb warm" in line for line in logged)
    assert not any(line.startswith("make ") for line in logged)
    assert len(TRACKED) > 0


def test_catchup_refreshes_lagging_cboe_iv_and_daily_fred_not_weekly_nfci(conn):
    """Lagging daily CBOE IV and daily FRED series (`lag=1`, state=`ok`) trigger catchup, while
    weekly `NFCI` within its 7-session SLA does NOT cause redundant FRED requests."""
    ensure_fixed(conn, NOW)
    for sym in [*freshness.CORE_BAR_SYMBOLS, *freshness.MACRO_BAR_LIST]:
        _seed(conn, sym, "etf", [("2010-01-04", 50.0), ("2026-11-05", 100.0)], source="yahoo")
    for sym in freshness.CROSS_ASSET_DIVIDEND_SYMBOLS:
        store.replace_dividends(conn, sym, "2010-01-04", "2026-11-05", [], "yahoo", NOW.isoformat())
    for k in fred.SERIES:
        day = "2026-10-30" if k in freshness.FRED_WEEKLY_KEYS else "2026-11-04"
        store.upsert_series(conn, k, [(day, 4.2)], "fred", NOW.isoformat())
    for k in cboe.SERIES:
        store.upsert_series(conn, k, [("2026-11-04", 18.0)], "cboe", NOW.isoformat())
    for sym in cftc.CONTRACTS:
        store.upsert_cot(
            conn, sym, [cftc.CotReport("2026-11-03", 100000.0, 80000.0)], NOW.isoformat()
        )
    conn.commit()

    fred_calls: list[str] = []
    cboe_calls: list[str] = []

    def fred_handler(req: httpx.Request) -> httpx.Response:
        sid = req.url.params.get("id", "")
        fred_calls.append(sid)
        val = "0.1" if sid == "NFCI" else "4.3"
        day = "2026-10-30" if sid == "NFCI" else "2026-11-05"
        return httpx.Response(200, text=f"observation_date,{sid}\n{day},{val}\n")

    def cboe_handler(req: httpx.Request) -> httpx.Response:
        cboe_calls.append(req.url.path)
        if req.url.path.endswith("SKEW_History.csv"):
            return httpx.Response(200, text="DATE,SKEW\n11/05/2026,155.0\n")
        if req.url.path.endswith("VVIX_History.csv"):
            return httpx.Response(200, text="DATE,VVIX\n11/05/2026,104.0\n")
        return httpx.Response(200, text="DATE,OPEN,HIGH,LOW,CLOSE\n11/05/2026,18,19,17,18.5\n")

    fr_http = httpx.Client(
        base_url="https://fred.test", transport=httpx.MockTransport(fred_handler)
    )
    cb_http = httpx.Client(
        base_url="https://cboe.test", transport=httpx.MockTransport(cboe_handler)
    )
    y_http = httpx.Client(
        base_url="https://yahoo.test", transport=httpx.MockTransport(lambda r: httpx.Response(500))
    )
    try:
        res1 = refresh.refresh_catchup(
            conn, y_http, fr_http, cb_http, None, NOW, yahoo_limiter=_fast_limiter()
        )
        assert len(fred_calls) == len(fred.SERIES)
        assert len(cboe_calls) == len(cboe.SERIES)
        assert any(r.symbol == "CBOE_VIX" and r.status == "updated" for r in res1)
        assert any(r.symbol == "VIX3M" and r.status == "updated" for r in res1)

        # Second pass: all daily FRED + CBOE IV are now at 2026-11-05; ONLY weekly NFCI stays at
        # 2026-10-30 (lag 4 <= SLA 7) and weekly FRED WTI stays at 2026-10-30 (lag 4 <= SLA 7) ->
        # MUST make 0 requests!
        conn.execute("DELETE FROM daily_bars WHERE symbol = 'WTI'")
        _seed(conn, "WTI", "future", [("2010-01-04", 70.0), ("2026-10-30", 80.0)], source="fred")
        fred_calls.clear()
        cboe_calls.clear()
        res2 = refresh.refresh_catchup(
            conn, y_http, fr_http, cb_http, None, NOW, yahoo_limiter=_fast_limiter()
        )
        assert res2 == []
        assert fred_calls == []
        assert cboe_calls == []

        # Third pass: a symbol quarantined at lag=0 (as_of == expected) MUST still be retried when
        # `force=True` is passed, while skipped when `force=False`.
        store.upsert_freshness(
            conn,
            dataset_key="XLK",
            dataset_group="bars",
            source="yahoo",
            as_of="2026-11-05",
            sla_sessions=1,
            state="quarantined",
            last_error="manual quarantine",
            updated_at=NOW.isoformat(),
        )
        conn.commit()
        res_skip_q = refresh.refresh_catchup(
            conn, y_http, fr_http, cb_http, None, NOW, force=False, yahoo_limiter=_fast_limiter()
        )
        assert res_skip_q == []
        res_force_q = refresh.refresh_catchup(
            conn, y_http, fr_http, cb_http, None, NOW, force=True, yahoo_limiter=_fast_limiter()
        )
        assert [r.symbol for r in res_force_q] == ["XLK"]
    finally:
        fr_http.close()
        cb_http.close()
        y_http.close()
