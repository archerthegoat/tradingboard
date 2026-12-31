"""Offline unit & integration tests for Massive (Polygon.io) + Longbridge + FRED cloud source."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.actions import massive_refresh, refresh
from app.data import cboe, cnbc, freshness, massive, store
from app.db import connect
from app.deps import (
    get_cboe,
    get_cftc,
    get_cnbc,
    get_conn,
    get_fred,
    get_now,
    get_optional_massive,
    get_shiller,
    get_yahoo,
)
from app.domain import macro as macro_domain
from app.domain.bars import Bar
from app.main import app
from scripts import refresh as refresh_cli

# Wednesday 2026-12-02 05:15 UTC = 00:15 EST = 13:15 Asia/Shanghai (post-midnight ET unlock).
NOW_POST_MIDNIGHT = datetime(2026, 12, 2, 5, 15, tzinfo=UTC)
# Tuesday 2026-12-01 23:00 UTC = 18:00 EST = Wed 07:00 Asia/Shanghai (pre-midnight ET).
NOW_PRE_MIDNIGHT = datetime(2026, 12, 1, 23, 0, tzinfo=UTC)

FAST_LIMITER = massive.MassiveRateLimiter(calls_per_minute=0.0)


def _zero_sleep(_sec: float) -> None:
    return None


def _seed_bars(
    conn,
    symbol: str,
    bars: list[Bar],
    *,
    kind: str = "stock",
    source: str = "web",
) -> None:
    store.upsert_instrument(conn, symbol, kind, symbol)
    store.replace_bars(conn, symbol, bars, source, "2026-11-30T22:00:00+00:00")
    conn.commit()


def test_domain_ice_dxy_formula_accuracy_and_missing_component_guard():
    rates = {
        "EURUSD": 1.08,
        "USDJPY": 155.0,
        "GBPUSD": 1.27,
        "USDCAD": 1.40,
        "USDSEK": 10.8,
        "USDCHF": 0.88,
    }
    expected = (
        50.14348112
        * (1.08**-0.576)
        * (155.0**0.136)
        * (1.27**-0.119)
        * (1.40**0.091)
        * (10.8**0.042)
        * (0.88**0.036)
    )
    computed = macro_domain.compute_ice_dxy(rates)
    assert computed is not None
    assert computed == pytest.approx(expected, rel=1e-6)

    # Missing, zero, negative, NaN, or bool inputs strictly return None.
    assert macro_domain.compute_ice_dxy({k: v for k, v in rates.items() if k != "USDCHF"}) is None
    assert macro_domain.compute_ice_dxy({**rates, "EURUSD": 0.0}) is None
    assert macro_domain.compute_ice_dxy({**rates, "USDJPY": -150.0}) is None
    assert macro_domain.compute_ice_dxy({**rates, "GBPUSD": float("nan")}) is None
    assert macro_domain.compute_ice_dxy({**rates, "USDCAD": True}) is None  # type: ignore[dict-item]

    fx_bars = {
        "EURUSD": Bar("2026-12-01", 1.082, 1.09, 1.07, 1.08, None),
        "USDJPY": Bar("2026-12-01", 154.5, 156.0, 154.0, 155.0, None),
        "GBPUSD": Bar("2026-12-01", 1.272, 1.28, 1.26, 1.27, None),
        "USDCAD": Bar("2026-12-01", 1.398, 1.41, 1.39, 1.40, None),
        "USDSEK": Bar("2026-12-01", 10.78, 10.9, 10.7, 10.8, None),
        "USDCHF": Bar("2026-12-01", 0.879, 0.89, 0.87, 0.88, None),
    }
    dxy_bar = macro_domain.compute_dxy_bar("2026-12-01", fx_bars)
    assert dxy_bar is not None
    assert dxy_bar.date == "2026-12-01"
    assert dxy_bar.close == pytest.approx(expected, rel=1e-6)
    assert dxy_bar.low <= dxy_bar.open <= dxy_bar.high
    assert dxy_bar.low <= dxy_bar.close <= dxy_bar.high
    assert dxy_bar.volume is None


def test_domain_adjust_pre_split_bars_preserves_history_and_validates_ratio():
    stored = {
        "2015-01-02": Bar("2015-01-02", 100.0, 110.0, 90.0, 105.0, 1000.0),
        "2026-11-30": Bar("2026-11-30", 200.0, 210.0, 190.0, 200.0, None),
        "2026-12-01": Bar("2026-12-01", 100.0, 105.0, 98.0, 102.0, 2000.0),
    }
    adjusted = macro_domain.adjust_pre_split_bars(stored, "2026-12-01", 2.0)
    assert [b.date for b in adjusted] == ["2015-01-02", "2026-11-30"]
    assert adjusted[0] == Bar("2015-01-02", 50.0, 55.0, 45.0, 52.5, 2000.0)
    assert adjusted[1] == Bar("2026-11-30", 100.0, 105.0, 95.0, 100.0, None)

    for bad in (0.0, -2.0, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            macro_domain.adjust_pre_split_bars(stored, "2026-12-01", bad)  # type: ignore[arg-type]


def test_massive_adapter_auth_header_rate_limiter_tickers_and_errors(monkeypatch):
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    monkeypatch.delenv("POLYGON_API_KEY", raising=False)
    assert massive.is_configured() is False
    with pytest.raises(massive.MassiveConfigError):
        massive.client()

    monkeypatch.setenv("POLYGON_API_KEY", "legacy-poly-secret")
    assert massive.is_configured() is True
    with massive.client() as c:
        assert c.headers["Authorization"] == "Bearer legacy-poly-secret"
    monkeypatch.setenv("MASSIVE_API_KEY", "massive-primary-secret")
    with massive.client() as c:
        assert c.headers["Authorization"] == "Bearer massive-primary-secret"

    # Bearer secrets must be masked in error strings.
    redacted = refresh._safe_error(
        RuntimeError("Header Authorization: Bearer supersecret123 failed")
    )
    assert "supersecret123" not in redacted
    assert "Bearer ***" in redacted

    # Ticker classification & share-class mapping.
    assert massive.is_stock_symbol("SPY") is True
    assert massive.is_stock_symbol("BRK-B") is True
    assert massive.is_stock_symbol("BRK.B") is True
    assert massive.is_stock_symbol("SKHY") is True
    assert massive.canonical_stock_symbol("BRK.B") == "BRK-B"
    assert massive.canonical_stock_symbol("BRK-B") == "BRK-B"
    assert massive.canonical_stock_symbol("YCA.L") == "YCA.L"
    assert massive.to_stock_ticker("BRK-B") == "BRK.B"
    assert massive.to_stock_ticker("BRK.B") == "BRK.B"
    assert massive.to_stock_ticker("BF-B") == "BF.B"
    assert massive.to_stock_ticker("NVDA") == "NVDA"
    for non_stock in (
        "SPX",
        "NDX",
        "DJI",
        "VIX",
        "RUT",
        "MOVE",
        "DXY",
        "US10Y",
        "WTI",
        "YCA.L",
        "CCO.TO",
        "000660.KS",
    ):
        assert massive.is_stock_symbol(non_stock) is False

    # Rate limiter enforces >= 12.2s spacing at 5 req/min without real sleep.
    now_t = [100.0]
    sleeps: list[float] = []

    def fake_clock() -> float:
        return now_t[0]

    def fake_sleep(sec: float) -> None:
        sleeps.append(sec)
        now_t[0] += sec

    limiter = massive.MassiveRateLimiter(
        5.0, buffer_seconds=0.2, clock=fake_clock, sleeper=fake_sleep
    )
    limiter.acquire()
    limiter.acquire()
    assert sleeps == [pytest.approx(12.2)]

    # Session unlock timing: pre-midnight ET vs post-midnight ET vs MASSIVE_ALLOW_SAME_DAY=1.
    monkeypatch.delenv("MASSIVE_ALLOW_SAME_DAY", raising=False)
    assert massive.latest_available_session(NOW_PRE_MIDNIGHT) == "2026-11-30"
    assert massive.latest_available_session(NOW_POST_MIDNIGHT) == "2026-12-01"
    monkeypatch.setenv("MASSIVE_ALLOW_SAME_DAY", "1")
    assert massive.latest_available_session(NOW_PRE_MIDNIGHT) == "2026-12-01"
    monkeypatch.delenv("MASSIVE_ALLOW_SAME_DAY", raising=False)

    # HTTP error handling & 403 lookback clamping.
    seen_paths: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_paths.append(req.url.path)
        assert "apiKey" not in req.url.params
        if "authfail" in req.url.path:
            return httpx.Response(401, json={"status": "ERROR", "error": "bad key"})
        if "ratelimit" in req.url.path:
            return httpx.Response(429, json={"status": "ERROR", "error": "slow down"})
        if "2010-01-01" in req.url.path:
            return httpx.Response(
                403, json={"status": "NOT_AUTHORIZED", "message": "plan 2y limit"}
            )
        if "/v2/aggs/ticker/CLAMP/range/1/day/" in req.url.path:
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"o": 10.0, "h": 11.0, "l": 9.5, "c": 10.5, "v": 1000, "t": 1796101200000}
                    ],
                },
            )
        if "/v2/aggs/grouped/locale/global/market/fx/" in req.url.path:
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {
                            "T": "C:USDJPY",
                            "o": 159.0,
                            "h": 160.0,
                            "l": 158.5,
                            "c": 159.5,
                            "v": 99999,
                        }
                    ],
                },
            )
        return httpx.Response(200, json={"status": "ERROR", "error": "bad payload"})

    http = httpx.Client(base_url="https://massive.test", transport=httpx.MockTransport(handler))
    with pytest.raises(massive.MassiveAuthError):
        massive.fetch_grouped_stocks(http, "authfail", limiter=FAST_LIMITER, sleeper=_zero_sleep)
    with pytest.raises(massive.MassiveRateLimitError):
        massive.fetch_grouped_stocks(http, "ratelimit", limiter=FAST_LIMITER, sleeper=_zero_sleep)
    with pytest.raises(ValueError, match="bad payload"):
        massive.fetch_grouped_stocks(http, "2026-12-01", limiter=FAST_LIMITER, sleeper=_zero_sleep)

    clamped_bars = massive.fetch_ticker_daily(
        http, "CLAMP", "2010-01-01", "2026-12-01", limiter=FAST_LIMITER, sleeper=_zero_sleep
    )
    assert len(clamped_bars) == 1
    assert any("2010-01-01" in p for p in seen_paths)
    assert any(massive.free_window_start("2026-12-01") in p for p in seen_paths)

    fx = massive.fetch_grouped_fx(http, "2026-12-01", limiter=FAST_LIMITER, sleeper=_zero_sleep)
    assert fx["USDJPY"].close == pytest.approx(159.5)
    assert fx["USDJPY"].volume is None


def test_massive_grouped_stocks_batch_share_class_idempotent_and_pre_midnight_lb(monkeypatch):
    conn = connect(":memory:")
    for sym, px in (("SPY", 730.0), ("XLK", 240.0), ("BRK-B", 480.0), ("NVDA", 140.0)):
        _seed_bars(
            conn,
            sym,
            [Bar("2026-11-30", px, px + 2, px - 2, px, 1000.0)],
            kind="etf" if sym in {"SPY", "XLK"} else "stock",
        )

    massive_calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        massive_calls.append(req.url.path)
        day = req.url.path.rsplit("/", 1)[-1]
        if day == "2026-11-30":
            rows = [
                {"T": "SPY", "o": 730.0, "h": 732.0, "l": 728.0, "c": 730.0, "v": 1000},
                {"T": "XLK", "o": 240.0, "h": 242.0, "l": 238.0, "c": 240.0, "v": 1000},
                {"T": "BRK.B", "o": 480.0, "h": 482.0, "l": 478.0, "c": 480.0, "v": 1000},
                {"T": "NVDA", "o": 140.0, "h": 142.0, "l": 138.0, "c": 140.0, "v": 1000},
            ]
        elif day == "2026-12-01":
            rows = [
                {"T": "SPY", "o": 731.0, "h": 740.0, "l": 730.0, "c": 739.0, "v": 1500},
                {"T": "XLK", "o": 241.0, "h": 245.0, "l": 240.0, "c": 244.0, "v": 1200},
                {"T": "BRK.B", "o": 481.0, "h": 485.0, "l": 479.0, "c": 484.0, "v": 1100},
                {"T": "NVDA", "o": 141.0, "h": 146.0, "l": 140.0, "c": 145.0, "v": 2500},
            ]
        else:
            rows = []
        return httpx.Response(200, json={"status": "OK", "results": rows})

    m_http = httpx.Client(base_url="https://massive.test", transport=httpx.MockTransport(handler))

    # Case A: Post-midnight ET (13:15 Asia/Shanghai) refreshes all 4 symbols in 2 grouped calls.
    res = refresh.refresh_symbols(
        conn,
        None,
        ["SPY", "XLK", "BRK-B", "NVDA"],
        NOW_POST_MIDNIGHT,
        source="massive",
        massive_http=m_http,
        massive_stock_limiter=FAST_LIMITER,
    )
    assert [(r.symbol, r.status, r.new_bars) for r in res] == [
        ("SPY", "updated", 1),
        ("XLK", "updated", 1),
        ("BRK-B", "updated", 1),
        ("NVDA", "updated", 1),
    ]
    assert massive_calls == [
        "/v2/aggs/grouped/locale/us/market/stocks/2026-11-30",
        "/v2/aggs/grouped/locale/us/market/stocks/2026-12-01",
    ]
    assert store.get_bars(conn, "BRK-B")[-1].close == pytest.approx(484.0)
    assert store.last_source(conn, "BRK-B") == "massive"

    # Case B: Re-running when fresh makes 0 Massive calls.
    massive_calls.clear()
    res2 = refresh.refresh_symbols(
        conn,
        None,
        ["SPY", "XLK", "BRK-B", "NVDA"],
        NOW_POST_MIDNIGHT,
        source="massive",
        massive_http=m_http,
        massive_stock_limiter=FAST_LIMITER,
    )
    assert massive_calls == []
    assert all(r.status == "unchanged" for r in res2)

    # Case C: Pre-midnight ET (07:00 Asia/Shanghai) uses Longbridge for core ETFs & skips SPX 403.
    conn2 = connect(":memory:")
    for sym, px in (("SPY", 730.0), ("XLK", 240.0), ("NVDA", 140.0)):
        _seed_bars(
            conn2,
            sym,
            [Bar("2026-11-30", px, px + 2, px - 2, px, 1000.0)],
            kind="etf" if sym in {"SPY", "XLK"} else "stock",
            source="massive",
        )
    lb_seen: list[str] = []

    def fake_lb(symbol: str, start: str, end: str) -> list[Bar]:
        lb_seen.append(symbol)
        base = {"SPY": 730.0, "XLK": 240.0}[symbol]
        return [
            Bar("2026-11-30", base, base + 1, base - 1, base, 1000.0),
            Bar("2026-12-01", base + 1, base + 5, base, base + 4, 1500.0),
        ]

    monkeypatch.setattr(refresh.longbridge, "fetch_daily", fake_lb)
    massive_calls.clear()
    pre_res = {
        r.symbol: r
        for r in refresh.refresh_symbols(
            conn2,
            None,
            ["SPY", "XLK", "NVDA"],
            NOW_PRE_MIDNIGHT,
            source="massive",
            massive_http=m_http,
            massive_stock_limiter=FAST_LIMITER,
            lb_allowed_symbols={"SPY", "XLK"},
        )
    }
    assert massive_calls == []
    assert lb_seen == ["SPY", "XLK"]
    assert pre_res["SPY"].status == "updated"
    assert pre_res["XLK"].status == "updated"
    assert pre_res["NVDA"].status == "unchanged"
    assert pre_res["NVDA"].message == massive_refresh.MASSIVE_PENDING_MIDNIGHT_MSG


def test_massive_split_self_healing_preserves_pre_2y_history_and_quarantines_unexplained():
    conn = connect(":memory:")
    _seed_bars(
        conn,
        "NVDA",
        [
            Bar("2015-01-02", 1000.0, 1020.0, 990.0, 1000.0, 100.0),
            Bar("2025-01-02", 900.0, 910.0, 890.0, 900.0, 150.0),
            Bar("2026-11-30", 1000.0, 1010.0, 990.0, 1000.0, 200.0),
        ],
    )
    _seed_bars(
        conn,
        "AAPL",
        [Bar("2026-11-30", 200.0, 202.0, 198.0, 200.0, 500.0)],
    )
    _seed_bars(
        conn,
        "MSFT",
        [Bar("2026-11-30", 400.0, 402.0, 398.0, 400.0, 500.0)],
    )

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/grouped/locale/us/market/stocks/2026-11-30"):
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"T": "NVDA", "o": 500.0, "h": 505.0, "l": 495.0, "c": 500.0, "v": 400},
                        {"T": "AAPL", "o": 250.0, "h": 252.0, "l": 248.0, "c": 250.0, "v": 500},
                        {"T": "MSFT", "o": 400.0, "h": 402.0, "l": 398.0, "c": 400.0, "v": 500},
                    ],
                },
            )
        if req.url.path.endswith("/grouped/locale/us/market/stocks/2026-12-01"):
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"T": "NVDA", "o": 501.0, "h": 510.0, "l": 499.0, "c": 505.0, "v": 450},
                        {"T": "AAPL", "o": 251.0, "h": 255.0, "l": 250.0, "c": 253.0, "v": 520},
                        {"T": "MSFT", "o": 401.0, "h": 406.0, "l": 399.0, "c": 404.0, "v": 510},
                    ],
                },
            )
        if req.url.path == "/v3/reference/splits":
            if req.url.params.get("ticker") == "NVDA":
                return httpx.Response(
                    200,
                    json={
                        "status": "OK",
                        "results": [
                            {"execution_date": "2026-12-01", "split_from": 1, "split_to": 2}
                        ],
                    },
                )
            return httpx.Response(200, json={"status": "OK", "results": []})
        if "/v2/aggs/ticker/NVDA/range/1/day/" in req.url.path:
            # 2-year Massive window starts at 2025-01-02 (post-2015); must preserve scaled 2015 bar!
            t_2025 = int(datetime(2025, 1, 2, 12, 0, tzinfo=UTC).timestamp() * 1000)
            t_nov30 = int(datetime(2026, 11, 30, 12, 0, tzinfo=UTC).timestamp() * 1000)
            t_dec01 = int(datetime(2026, 12, 1, 12, 0, tzinfo=UTC).timestamp() * 1000)
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"o": 450.0, "h": 455.0, "l": 445.0, "c": 450.0, "v": 300, "t": t_2025},
                        {"o": 500.0, "h": 505.0, "l": 495.0, "c": 500.0, "v": 400, "t": t_nov30},
                        {"o": 501.0, "h": 510.0, "l": 499.0, "c": 505.0, "v": 450, "t": t_dec01},
                    ],
                },
            )
        return httpx.Response(404)

    m_http = httpx.Client(base_url="https://massive.test", transport=httpx.MockTransport(handler))
    by_sym = {
        r.symbol: r
        for r in massive_refresh.refresh_symbols_massive(
            conn,
            m_http,
            ["NVDA", "AAPL", "MSFT"],
            NOW_POST_MIDNIGHT,
            stock_limiter=FAST_LIMITER,
            sleeper=_zero_sleep,
        )
    }

    assert by_sym["NVDA"].status == "revised"
    assert "拆股自愈" in (by_sym["NVDA"].message or "")
    nvda_bars = {b.date: b for b in store.get_bars(conn, "NVDA")}
    assert sorted(nvda_bars) == ["2015-01-02", "2025-01-02", "2026-11-30", "2026-12-01"]
    assert nvda_bars["2015-01-02"].close == pytest.approx(500.0)
    assert nvda_bars["2015-01-02"].volume == pytest.approx(200.0)
    assert nvda_bars["2026-12-01"].close == pytest.approx(505.0)

    # AAPL had an unexplained +25% jump -> quarantined and old close preserved untouched.
    assert by_sym["AAPL"].status == "failed"
    assert store.get_bars(conn, "AAPL")[-1].close == pytest.approx(200.0)
    assert store.list_freshness(conn)["AAPL"]["state"] == "quarantined"
    assert by_sym["MSFT"].status == "updated"


def test_massive_partial_grouped_failure_does_not_swallow_error():
    conn = connect(":memory:")
    for sym in ("SPY", "XLK", "QQQ"):
        _seed_bars(conn, sym, [Bar("2026-11-30", 100.0, 101.0, 99.0, 100.0, 500.0)], kind="etf")

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("2026-11-30"):
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"T": s, "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.0, "v": 500}
                        for s in ("SPY", "XLK", "QQQ")
                    ],
                },
            )
        return httpx.Response(429, json={"status": "ERROR", "error": "rate limited"})

    m_http = httpx.Client(base_url="https://massive.test", transport=httpx.MockTransport(handler))
    res = massive_refresh.refresh_symbols_massive(
        conn,
        m_http,
        ["SPY", "XLK", "QQQ"],
        NOW_POST_MIDNIGHT,
        stock_limiter=FAST_LIMITER,
        sleeper=_zero_sleep,
    )
    assert all(r.status == "failed" for r in res)
    assert all("中断" in (r.message or "") for r in res)


def test_massive_five_bucket_routing_fred_cutover_fx_dxy_and_non_blocking_tail(monkeypatch):
    conn = connect(":memory:")
    # Seed legacy bars across all 5 buckets (with realistic 20bp US3M & 4.1% WTI basis gap!).
    _seed_bars(conn, "SPY", [Bar("2026-11-30", 730.0, 732.0, 728.0, 730.0, 1000.0)], kind="etf")
    _seed_bars(conn, "XLK", [Bar("2026-11-30", 240.0, 242.0, 238.0, 240.0, 1000.0)], kind="etf")
    _seed_bars(conn, "QQQ", [Bar("2026-11-30", 510.0, 512.0, 508.0, 510.0, 1000.0)], kind="etf")
    _seed_bars(conn, "SPX", [Bar("2026-11-30", 7350.0, 7360.0, 7340.0, 7350.0, None)], kind="index")
    _seed_bars(conn, "US3M", [Bar("2026-11-17", 4.138, 4.138, 4.138, 4.138, None)], kind="rate")
    _seed_bars(conn, "US10Y", [Bar("2026-11-17", 5.10, 5.10, 5.10, 5.10, None)], kind="rate")
    _seed_bars(conn, "US30Y", [Bar("2026-11-17", 5.46, 5.46, 5.46, 5.46, None)], kind="rate")
    _seed_bars(conn, "WTI", [Bar("2026-11-17", 86.01, 86.01, 86.01, 86.01, None)], kind="future")
    _seed_bars(conn, "USDJPY", [Bar("2026-11-30", 155.0, 155.5, 154.5, 155.0, None)], kind="fx")
    _seed_bars(conn, "USDTWD", [Bar("2026-11-30", 32.80, 32.90, 32.70, 32.80, None)], kind="fx")
    _seed_bars(conn, "DXY", [Bar("2026-11-30", 104.9, 105.0, 104.8, 104.9, None)], kind="index")
    _seed_bars(
        conn, "GOLD", [Bar("2026-11-17", 3864.2, 3870.0, 3850.0, 3864.2, None)], kind="future"
    )
    _seed_bars(
        conn, "RUT", [Bar("2026-11-17", 2701.87, 2710.0, 2690.0, 2701.87, None)], kind="index"
    )
    _seed_bars(conn, "MOVE", [Bar("2026-11-17", 101.88, 102.0, 101.0, 101.88, None)], kind="index")

    def massive_handler(req: httpx.Request) -> httpx.Response:
        if "/grouped/locale/us/market/stocks/" in req.url.path:
            day = req.url.path.rsplit("/", 1)[-1]
            bump = 5.0 if day == "2026-12-01" else 0.0
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {
                            "T": "SPY",
                            "o": 730 + bump,
                            "h": 732 + bump,
                            "l": 728 + bump,
                            "c": 730 + bump,
                            "v": 1000,
                        },
                        {
                            "T": "XLK",
                            "o": 240 + bump,
                            "h": 242 + bump,
                            "l": 238 + bump,
                            "c": 240 + bump,
                            "v": 1000,
                        },
                        {
                            "T": "QQQ",
                            "o": 510 + bump,
                            "h": 512 + bump,
                            "l": 508 + bump,
                            "c": 510 + bump,
                            "v": 1000,
                        },
                    ],
                },
            )
        if "/grouped/locale/global/market/fx/" in req.url.path:
            # Note: intentionally omit C:XAUUSD so GOLD falls cleanly to non-blocking Yahoo tail!
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"T": "C:EURUSD", "o": 1.08, "h": 1.09, "l": 1.07, "c": 1.08, "v": 500},
                        {"T": "C:USDJPY", "o": 155.0, "h": 156.0, "l": 154.0, "c": 155.0, "v": 500},
                        {"T": "C:GBPUSD", "o": 1.27, "h": 1.28, "l": 1.26, "c": 1.27, "v": 500},
                        {"T": "C:USDCAD", "o": 1.40, "h": 1.41, "l": 1.39, "c": 1.40, "v": 500},
                        {"T": "C:USDSEK", "o": 10.8, "h": 10.9, "l": 10.7, "c": 10.8, "v": 500},
                        {"T": "C:USDCHF", "o": 0.88, "h": 0.89, "l": 0.87, "c": 0.88, "v": 500},
                        {"T": "C:USDTWD", "o": 32.85, "h": 32.9, "l": 32.8, "c": 32.85, "v": 500},
                    ],
                },
            )
        return httpx.Response(404)

    fred_csvs = {
        "DGS3MO": "observation_date,DGS3MO\n2026-11-17,4.33\n2026-12-01,4.35\n",
        "DGS10": "observation_date,DGS10\n2026-11-17,5.10\n2026-12-01,4.93\n",
        "DGS30": "observation_date,DGS30\n2026-11-17,5.46\n2026-12-01,5.31\n",
        # EIA WTI published weekly: lag 4 sessions from 2026-12-01 (still within SLA_FRED_WEEKLY=7).
        "DCOILWTICO": "observation_date,DCOILWTICO\n2026-11-17,89.53\n2026-11-24,82.24\n",
    }
    fred_starts: dict[str, str] = {}

    def fred_handler(req: httpx.Request) -> httpx.Response:
        sid = req.url.params["id"]
        fred_starts[sid] = req.url.params["cosd"]
        return httpx.Response(200, text=fred_csvs[sid])

    def fake_lb(symbol: str, start: str, end: str) -> list[Bar]:
        assert symbol == "SPX"
        return [
            Bar("2026-11-30", 7350.0, 7360.0, 7340.0, 7350.0, None),
            Bar("2026-12-01", 7360.0, 7410.0, 7350.0, 7404.2, None),
        ]

    monkeypatch.setattr(refresh.longbridge, "fetch_daily", fake_lb)

    m_http = httpx.Client(
        base_url="https://massive.test", transport=httpx.MockTransport(massive_handler)
    )
    fr_http = httpx.Client(
        base_url="https://fred.test", transport=httpx.MockTransport(fred_handler)
    )
    y_429 = httpx.Client(
        base_url="https://yahoo.test",
        transport=httpx.MockTransport(lambda req: httpx.Response(429, request=req)),
    )
    monkeypatch.setattr(refresh.yahoo, "BACKOFF_SECONDS", ())

    symbols = [
        "SPY",
        "XLK",
        "QQQ",
        "SPX",
        "US3M",
        "US10Y",
        "US30Y",
        "WTI",
        "USDJPY",
        "USDTWD",
        "DXY",
        "GOLD",
        "RUT",
        "MOVE",
    ]
    results = massive_refresh.refresh_symbols_massive(
        conn,
        m_http,
        symbols,
        NOW_POST_MIDNIGHT,
        fred_http=fr_http,
        yahoo_http=y_429,
        stock_limiter=FAST_LIMITER,
        fx_limiter=FAST_LIMITER,
        sleeper=_zero_sleep,
    )
    by_sym = {r.symbol: r for r in results}

    # 1. Stocks -> Massive; 2. SPX -> Longbridge.
    assert by_sym["SPY"].status == "updated"
    assert by_sym["SPX"].status == "updated"
    assert store.last_source(conn, "SPX") == "longbridge"

    # 3. FRED macro bars did full-history 2010-01-01 cutover (replacing legacy web basis cleanly!).
    for sid in ("DGS3MO", "DGS10", "DGS30", "DCOILWTICO"):
        assert fred_starts[sid] == "2010-01-01"
    for sym in ("US3M", "US10Y", "US30Y", "WTI"):
        assert by_sym[sym].status == "revised"
        assert store.last_source(conn, sym) == "fred"
    assert store.get_bars(conn, "US3M")[0].close == pytest.approx(4.33)
    assert store.get_bars(conn, "WTI")[-1].close == pytest.approx(82.24)

    # 4. Massive FX + synthetic ICE DXY updated cleanly.
    assert by_sym["USDJPY"].status == "updated"
    assert by_sym["USDTWD"].status == "updated"
    assert by_sym["DXY"].status == "updated"
    expected_dxy = macro_domain.compute_ice_dxy(
        {
            "EURUSD": 1.08,
            "USDJPY": 155.0,
            "GBPUSD": 1.27,
            "USDCAD": 1.40,
            "USDSEK": 10.8,
            "USDCHF": 0.88,
        }
    )
    assert expected_dxy == pytest.approx(105.002029, rel=1e-6)
    assert store.get_bars(conn, "DXY")[-1].close == pytest.approx(expected_dxy, rel=1e-6)

    # 5. Proprietary Yahoo-only tail (GOLD, RUT, MOVE) failed non-blocking & preserved old bars.
    for tail in ("GOLD", "RUT", "MOVE"):
        assert by_sym[tail].status == "failed"
        assert by_sym[tail].non_blocking is True
    assert refresh.has_blocking_failure(results) is False
    assert store.get_bars(conn, "RUT")[-1].close == pytest.approx(2701.87)

    # Freshness SLA: FRED WTI (lag 4 <= 7) and US3M/10Y/30Y (lag 0 <= 2) are OK; RUT/MOVE/GOLD stay
    # honestly reported as stale in `snap.stale`, while excluded from cloud non-zero SLA breach!
    freshness.record_fetch_errors(conn, results, NOW_POST_MIDNIGHT)
    snap = freshness.evaluate_freshness(conn, NOW_POST_MIDNIGHT, include_spx=False)
    by_item = {it.key: it for it in snap.all_items}
    assert by_item["US3M"].sla_sessions == freshness.SLA_FRED_DAILY
    assert by_item["US3M"].state == "ok"
    assert by_item["WTI"].sla_sessions == freshness.SLA_FRED_WEEKLY
    assert by_item["WTI"].state == "ok"
    assert by_item["DXY"].state == "ok"
    assert by_item["RUT"].state == "stale"
    assert by_item["MOVE"].state == "stale"
    assert (
        freshness.has_sla_breach(
            snap,
            check_groups=("bars", "macro"),
            exclude_keys=massive_refresh.MASSIVE_NON_BLOCKING_KEYS,
        )
        is True
    )  # Other unseeded core symbols are still missing in this minimal DB.

    # Prove exclude_keys ignores ONLY the non-blocking proprietary set, never SPY or US10Y!
    mini_snap = freshness.FreshnessSnapshot(
        expected_session="2026-12-01",
        groups=[],
        stale=[by_item["RUT"], by_item["MOVE"], by_item["GOLD"]],
        all_items=[],
    )
    assert freshness.has_sla_breach(mini_snap, check_groups=("bars", "macro")) is True
    assert (
        freshness.has_sla_breach(
            mini_snap,
            check_groups=("bars", "macro"),
            exclude_keys=massive_refresh.MASSIVE_NON_BLOCKING_KEYS,
        )
        is False
    )
    spy_stale = freshness.FreshnessItem("SPY", "bars", "2026-11-25", 3, 1, "stale", "massive", None)
    assert (
        freshness.has_sla_breach(
            freshness.FreshnessSnapshot("2026-12-01", [], [spy_stale], []),
            check_groups=("bars",),
            exclude_keys=massive_refresh.MASSIVE_NON_BLOCKING_KEYS,
        )
        is True
    )


def test_massive_r1_regressions_skhy_zero_overlap_multi_split_fx_probe_and_lb_order(monkeypatch):
    # 1. SKHY (US ADR) updates via Massive Stocks Basic, while non-US YCA.L stays non-blocking on
    #    Yahoo 429 & excluded from cloud SLA.
    conn = connect(":memory:")
    _seed_bars(conn, "SPY", [Bar("2026-12-01", 735.0, 740.0, 733.0, 739.0, 1000.0)], kind="etf")
    _seed_bars(conn, "NVDA", [Bar("2026-11-30", 140.0, 142.0, 138.0, 140.0, 1000.0)])
    _seed_bars(
        conn, "SKHY", [Bar("2026-11-30", 130.0, 133.0, 129.0, 131.0, 500.0)], source="legacy"
    )
    _seed_bars(
        conn, "YCA.L", [Bar("2026-11-25", 500.0, 505.0, 495.0, 500.0, 500.0)], source="legacy"
    )
    store.insert_watchlist(conn, "YCA.L", "watch", False, NOW_POST_MIDNIGHT.isoformat())
    conn.commit()
    y_429 = httpx.Client(
        base_url="https://yahoo.test",
        transport=httpx.MockTransport(lambda req: httpx.Response(429, request=req)),
    )

    def m_spx_handler(req: httpx.Request) -> httpx.Response:
        t1 = int(datetime(2026, 11, 30, 12, 0, tzinfo=UTC).timestamp() * 1000)
        t2 = int(datetime(2026, 12, 1, 12, 0, tzinfo=UTC).timestamp() * 1000)
        if "/v2/aggs/ticker/NVDA/range/1/day/" in req.url.path:
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"o": 140.0, "h": 142.0, "l": 138.0, "c": 140.0, "v": 1000, "t": t1},
                        {"o": 141.0, "h": 145.0, "l": 140.0, "c": 144.0, "v": 1200, "t": t2},
                    ],
                },
            )
        if "/v2/aggs/ticker/SKHY/range/1/day/" in req.url.path:
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"o": 130.0, "h": 133.0, "l": 129.0, "c": 131.0, "v": 500, "t": t1},
                        {"o": 132.0, "h": 139.0, "l": 131.0, "c": 138.0, "v": 800, "t": t2},
                    ],
                },
            )
        return httpx.Response(404)

    m_spx = httpx.Client(
        base_url="https://massive.test", transport=httpx.MockTransport(m_spx_handler)
    )
    spx_res = refresh.refresh_spx_bars(
        conn,
        None,
        NOW_POST_MIDNIGHT,
        symbols=["NVDA", "SKHY", "YCA.L"],
        source="massive",
        massive_http=m_spx,
        massive_stock_limiter=FAST_LIMITER,
        yahoo_http=y_429,
        yahoo_breaker=refresh.yahoo.YahooCircuitBreaker(max_consecutive=1),
    )
    by_spx = {r.symbol: r for r in spx_res}
    assert by_spx["NVDA"].status == "updated"
    # SKHY (Nasdaq ADR) updates via Massive Stocks Basic, while non-US YCA.L stays non-blocking.
    assert by_spx["SKHY"].status == "updated"
    assert by_spx["YCA.L"].status == "failed"
    assert by_spx["YCA.L"].non_blocking is True
    assert refresh.has_blocking_failure(spx_res) is False
    snap_spx = freshness.evaluate_freshness(conn, NOW_POST_MIDNIGHT, include_spx=True)
    yca_item = next(it for it in snap_spx.stale if it.key == "YCA.L")
    assert yca_item.state == "stale"
    assert (
        freshness.has_sla_breach(
            freshness.FreshnessSnapshot("2026-12-01", [], [yca_item], []),
            check_groups=("bars",),
            exclude_keys=massive_refresh.MASSIVE_NON_BLOCKING_KEYS,
        )
        is False
    )

    # 2. Act On #2: Zero-overlap pre-2Y stored history queries `/v3/reference/splits` and scales.
    conn_gap = connect(":memory:")
    _seed_bars(conn_gap, "GAPX", [Bar("2023-06-01", 400.0, 410.0, 390.0, 400.0, 100.0)])
    gap_splits_queried: list[str] = []

    def gap_handler(req: httpx.Request) -> httpx.Response:
        if "/v2/aggs/ticker/GAPX/range/1/day/" in req.url.path:
            t_new = int(datetime(2026, 12, 1, 12, 0, tzinfo=UTC).timestamp() * 1000)
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"o": 100.0, "h": 102.0, "l": 99.0, "c": 101.0, "v": 400, "t": t_new}
                    ],
                },
            )
        if req.url.path == "/v3/reference/splits":
            gap_splits_queried.append(req.url.params.get("execution_date.gte", ""))
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [{"execution_date": "2024-06-10", "split_from": 1, "split_to": 4}],
                },
            )
        return httpx.Response(404)

    m_gap = httpx.Client(
        base_url="https://massive.test", transport=httpx.MockTransport(gap_handler)
    )
    gap_res = massive_refresh.refresh_symbols_massive(
        conn_gap,
        m_gap,
        ["GAPX"],
        NOW_POST_MIDNIGHT,
        stock_limiter=FAST_LIMITER,
        sleeper=_zero_sleep,
    )
    assert gap_splits_queried == ["2023-06-01"]
    assert gap_res[0].status == "revised"
    gap_bars = {b.date: b for b in store.get_bars(conn_gap, "GAPX")}
    assert gap_bars["2023-06-01"].close == pytest.approx(100.0)
    assert gap_bars["2023-06-01"].volume == pytest.approx(400.0)
    assert gap_bars["2026-12-01"].close == pytest.approx(101.0)

    # 3. Consider #1: Multi-split symbol (Split 1 already in stored, Split 2 new) heals cleanly.
    conn_ms = connect(":memory:")
    _seed_bars(
        conn_ms,
        "MULT",
        [
            Bar("2024-12-11", 300.0, 305.0, 295.0, 300.0, 100.0),  # Already Split-1 (2:1) adjusted
            Bar("2025-08-01", 330.0, 335.0, 325.0, 330.0, 120.0),
        ],
    )

    def ms_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v3/reference/splits":
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"execution_date": "2025-06-01", "split_from": 1, "split_to": 2},
                        {"execution_date": "2026-12-01", "split_from": 1, "split_to": 3},
                    ],
                },
            )
        if "/v2/aggs/ticker/MULT/range/1/day/" in req.url.path:
            t1 = int(datetime(2024, 12, 11, 12, 0, tzinfo=UTC).timestamp() * 1000)
            t2 = int(datetime(2025, 8, 1, 12, 0, tzinfo=UTC).timestamp() * 1000)
            t3 = int(datetime(2026, 12, 1, 12, 0, tzinfo=UTC).timestamp() * 1000)
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"o": 100.0, "h": 101.0, "l": 99.0, "c": 100.0, "v": 300, "t": t1},
                        {"o": 110.0, "h": 111.0, "l": 109.0, "c": 110.0, "v": 360, "t": t2},
                        {"o": 112.0, "h": 114.0, "l": 111.0, "c": 113.0, "v": 400, "t": t3},
                    ],
                },
            )
        return httpx.Response(404)

    m_ms = httpx.Client(base_url="https://massive.test", transport=httpx.MockTransport(ms_handler))
    ms_res = massive_refresh.refresh_symbols_massive(
        conn_ms,
        m_ms,
        ["MULT"],
        NOW_POST_MIDNIGHT,
        stock_limiter=FAST_LIMITER,
        sleeper=_zero_sleep,
    )
    assert ms_res[0].status == "revised"
    assert store.list_freshness(conn_ms)["MULT"]["state"] == "ok"

    # 4. Consider #3: When ONLY optional metals (GOLD/SILVER) lag, FX probes only 1 day (not 8).
    conn_fx = connect(":memory:")
    _seed_bars(conn_fx, "USDJPY", [Bar("2026-12-01", 155.0, 156.0, 154.0, 155.0, None)], kind="fx")
    _seed_bars(
        conn_fx, "GOLD", [Bar("2026-11-17", 3864.2, 3870.0, 3850.0, 3864.2, None)], kind="future"
    )
    fx_probe_calls: list[str] = []

    def fx_only_handler(req: httpx.Request) -> httpx.Response:
        fx_probe_calls.append(req.url.path)
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "results": [{"T": "C:USDJPY", "o": 155, "h": 156, "l": 154, "c": 155}],
            },
        )

    m_fx = httpx.Client(
        base_url="https://massive.test", transport=httpx.MockTransport(fx_only_handler)
    )
    fx_res = massive_refresh.refresh_symbols_massive(
        conn_fx,
        m_fx,
        ["USDJPY", "GOLD"],
        NOW_POST_MIDNIGHT,
        yahoo_http=y_429,
        fx_limiter=FAST_LIMITER,
        yahoo_breaker=refresh.yahoo.YahooCircuitBreaker(max_consecutive=1),
        sleeper=_zero_sleep,
    )
    assert fx_probe_calls == ["/v2/aggs/grouped/locale/global/market/fx/2026-12-01"]
    assert {r.symbol: r.non_blocking for r in fx_res}["GOLD"] is True

    # 5. Consider #4: Indices (`SPX`) claim Longbridge budget ahead of equity same-day top-ups.
    conn_lb = connect(":memory:")
    _seed_bars(conn_lb, "SPY", [Bar("2026-11-30", 730.0, 732.0, 728.0, 730.0, 1000.0)], kind="etf")
    _seed_bars(
        conn_lb, "SPX", [Bar("2026-11-30", 7350.0, 7360.0, 7340.0, 7350.0, None)], kind="index"
    )
    lb_order: list[str] = []

    def fake_lb_order(symbol: str, start: str, end: str) -> list[Bar]:
        lb_order.append(symbol)
        base = 7350.0 if symbol == "SPX" else 730.0
        return [
            Bar("2026-11-30", base, base + 1, base - 1, base, 1000.0),
            Bar("2026-12-01", base + 1, base + 2, base, base + 1, 1000.0),
        ]

    monkeypatch.setattr(refresh.longbridge, "fetch_daily", fake_lb_order)
    lb_res = massive_refresh.refresh_symbols_massive(
        conn_lb,
        m_fx,
        ["SPY", "SPX"],
        NOW_PRE_MIDNIGHT,
        lb_budget_cap=1,
        lb_allowed_symbols={"SPY", "SPX"},
        stock_limiter=FAST_LIMITER,
        sleeper=_zero_sleep,
    )
    assert lb_order == ["SPX"]
    assert {r.symbol: r.status for r in lb_res}["SPX"] == "updated"


def test_cli_auto_source_resolution_missing_key_error_and_api_refresh_routing(
    monkeypatch, tmp_path: Path, capsys
):
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    monkeypatch.delenv("POLYGON_API_KEY", raising=False)
    assert refresh_cli._resolve_source(None) == "yahoo"
    assert refresh_cli._resolve_source("massive") == "massive"

    monkeypatch.setenv("MASSIVE_API_KEY", "test-key")
    assert refresh_cli._resolve_source(None) == "massive"
    assert refresh_cli._resolve_source("yahoo") == "yahoo"

    # Explicit `--source massive` without key fails fast with exit 1 and clear stderr message.
    db_file = tmp_path / "cli.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    rc = refresh_cli.main(["--source", "massive", "SPY"])
    assert rc == 1
    assert "MASSIVE_API_KEY" in capsys.readouterr().err

    # POST /api/data/refresh routes to Massive when get_optional_massive yields a client.
    conn = connect(":memory:")
    _seed_bars(conn, "SPY", [Bar("2026-11-30", 730.0, 732.0, 728.0, 730.0, 1000.0)], kind="etf")
    routed_sources: list[str] = []
    routed_sym_cnbc: list[bool] = []
    routed_series_cnbc: list[bool] = []

    def spy_refresh_symbols(*args, **kwargs):
        routed_sources.append(kwargs.get("source", ""))
        routed_sym_cnbc.append(kwargs.get("cnbc_http") is not None)
        return [refresh.SymbolResult("SPY", "unchanged", 0)]

    def spy_refresh_series(*args, **kwargs):
        routed_series_cnbc.append(kwargs.get("cnbc_http") is not None)
        return []

    monkeypatch.setattr(refresh, "refresh_symbols", spy_refresh_symbols)
    monkeypatch.setattr(refresh, "refresh_series", spy_refresh_series)
    monkeypatch.setattr(refresh, "refresh_shiller", lambda *a, **k: [])
    monkeypatch.setattr(refresh, "refresh_cboe", lambda *a, **k: [])
    monkeypatch.setattr(refresh, "refresh_cftc", lambda *a, **k: [])
    monkeypatch.setattr(refresh, "refresh_squeezemetrics", lambda *a, **k: [])

    dummy_http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[get_yahoo] = lambda: dummy_http
    app.dependency_overrides[get_fred] = lambda: dummy_http
    app.dependency_overrides[get_cboe] = lambda: dummy_http
    app.dependency_overrides[get_cftc] = lambda: dummy_http
    app.dependency_overrides[get_cnbc] = lambda: dummy_http
    app.dependency_overrides[get_shiller] = lambda: dummy_http
    app.dependency_overrides[get_now] = lambda: NOW_POST_MIDNIGHT
    app.dependency_overrides[get_optional_massive] = lambda: dummy_http
    try:
        with TestClient(app) as tc:
            resp = tc.post("/api/data/refresh")
            assert resp.status_code == 200
        assert routed_sources == ["massive"]
        assert routed_sym_cnbc == [True]
        assert routed_series_cnbc == [True]

        app.dependency_overrides[get_optional_massive] = lambda: None
        with TestClient(app) as tc:
            resp2 = tc.post("/api/data/refresh")
            assert resp2.status_code == 200
        assert routed_sources == ["massive", "yahoo"]
        assert routed_sym_cnbc == [True, False]
        assert routed_series_cnbc == [True, False]
    finally:
        app.dependency_overrides.clear()
        dummy_http.close()
        conn.close()


def test_massive_inc_queue_slices_to_stored_max_preventing_false_quarantine():
    """A lagging peer in `inc_queue` must not drag historical grouped bars across earlier
    pre-existing bars on up-to-date peers, while real splits on `stored_max` still trigger."""
    conn = connect(":memory:")
    # AAPL and COST have an older 2026-11-24 dividend-adjusted row (1.5% lower) plus clean
    # massive rows on 2026-11-30; LAGG lags back at 2026-11-24, forcing grouped fetch of 6 days.
    _seed_bars(
        conn,
        "AAPL",
        [
            Bar("2026-11-24", 98.5, 99.0, 98.0, 98.5, 1000.0),
            Bar("2026-11-30", 101.0, 102.0, 100.0, 101.0, 1000.0),
        ],
        source="massive",
    )
    _seed_bars(
        conn,
        "COST",
        [
            Bar("2026-11-24", 197.0, 198.0, 196.0, 197.0, 1000.0),
            Bar("2026-11-30", 202.0, 203.0, 201.0, 202.0, 1000.0),
        ],
        source="massive",
    )
    _seed_bars(
        conn,
        "LAGG",
        [Bar("2026-11-24", 50.0, 51.0, 49.0, 50.0, 1000.0)],
        source="massive",
    )
    # SPLT has a genuine 50% scale break on its own `stored_max` (2026-11-30) -> MUST quarantine.
    _seed_bars(
        conn,
        "SPLT",
        [
            Bar("2026-11-24", 80.0, 81.0, 79.0, 80.0, 1000.0),
            Bar("2026-11-30", 82.0, 83.0, 81.0, 82.0, 1000.0),
        ],
        source="massive",
    )

    splits_called: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if "/v3/reference/splits" in req.url.path:
            splits_called.append(req.url.params.get("ticker", ""))
            return httpx.Response(200, json={"status": "OK", "results": []})
        if "/v2/aggs/grouped/locale/us/market/stocks/" in req.url.path:
            day = req.url.path.rsplit("/", 1)[-1]
            t_ms = int(datetime.fromisoformat(f"{day}T12:00:00+00:00").timestamp() * 1000)
            prices = {
                "2026-11-24": {"AAPL": 100.0, "COST": 200.0, "LAGG": 50.0, "SPLT": 40.0},
                "2026-11-25": {"AAPL": 100.2, "COST": 200.5, "LAGG": 50.5, "SPLT": 40.5},
                "2026-11-27": {"AAPL": 100.5, "COST": 201.0, "LAGG": 51.0, "SPLT": 40.8},
                "2026-11-30": {"AAPL": 101.0, "COST": 202.0, "LAGG": 51.5, "SPLT": 41.0},
                "2026-12-01": {"AAPL": 102.0, "COST": 204.0, "LAGG": 52.0, "SPLT": 42.0},
            }
            row_map = prices.get(day, {})
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"T": sym, "o": c, "h": c + 1.0, "l": c - 1.0, "c": c, "v": 1500, "t": t_ms}
                        for sym, c in row_map.items()
                    ],
                },
            )
        return httpx.Response(404)

    http = httpx.Client(base_url="https://massive.test", transport=httpx.MockTransport(handler))
    try:
        res = massive_refresh.refresh_symbols_massive(
            conn,
            http,
            ["AAPL", "COST", "LAGG", "SPLT"],
            NOW_POST_MIDNIGHT,
            stock_limiter=FAST_LIMITER,
            sleeper=lambda _: None,
        )
        by_sym = {r.symbol: r for r in res}
        assert by_sym["AAPL"].status == "updated"
        assert by_sym["COST"].status == "updated"
        assert by_sym["LAGG"].status == "updated"
        assert by_sym["SPLT"].status == "failed"
        assert refresh.QUARANTINE_MESSAGE in (by_sym["SPLT"].message or "")
        assert splits_called == ["SPLT"]
        assert store.get_bars(conn, "AAPL")[-1] == Bar(
            "2026-12-01", 102.0, 103.0, 101.0, 102.0, 1500.0
        )
        assert store.get_bars(conn, "COST")[-1].close == pytest.approx(204.0)
        assert store.list_freshness(conn)["AAPL"]["state"] == "ok"
        assert store.list_freshness(conn)["SPLT"]["state"] == "quarantined"
    finally:
        http.close()
        conn.close()


def test_cboe_rut_and_cnbc_move_copper_routing_seam_validation_and_fallback():
    """RUT uses CBOE CSV and MOVE/COPPER use CNBC with 7-day seam checks and Yahoo fallback."""
    # 1. CNBC parser drops invalid/non-positive/high<low rows, converts zero vol -> None, and sorts.
    parsed = cnbc.parse_chart_bars(
        {
            "barData": {
                "priceBars": [
                    {
                        "open": "95.76",
                        "high": "95.76",
                        "low": "91.39",
                        "close": "92.72",
                        "volume": 0,
                        "tradeTime": "20261201000000",
                    },
                    {
                        "open": "90.52",
                        "high": "90.62",
                        "low": "90.44",
                        "close": "90.55",
                        "volume": 1200,
                        "tradeTime": "20261130000000",
                    },
                    {
                        "open": "10.0",
                        "high": "9.0",
                        "low": "11.0",
                        "close": "10.0",
                        "volume": 50,
                        "tradeTime": "20261129000000",
                    },
                    {
                        "open": "bad",
                        "high": "1",
                        "low": "1",
                        "close": "1",
                        "tradeTime": "20261128000000",
                    },
                ]
            }
        }
    )
    assert parsed == [
        Bar("2026-11-30", 90.52, 90.62, 90.44, 90.55, 1200.0),
        Bar("2026-12-01", 95.76, 95.76, 91.39, 92.72, None),
    ]
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as dummy:
        with pytest.raises(ValueError, match="unsupported CNBC symbol"):
            cnbc.fetch_daily_bars(dummy, "SPX")
        with pytest.raises(ValueError, match="unknown CBOE bar symbol"):
            cboe.fetch_daily_bars(dummy, "SPX")

    # 2. Live orchestrator routes RUT -> CBOE and MOVE/COPPER -> CNBC; older pre-seam diffs do
    #    NOT trigger false quarantines while a seam break quarantines fail-closed.
    conn = connect(":memory:")
    _seed_bars(
        conn,
        "RUT",
        [
            Bar("2024-02-16", 2045.14, 2045.14, 2045.14, 2045.14, None),
            Bar("2026-11-30", 2701.87, 2701.87, 2701.87, 2701.87, None),
        ],
        kind="index",
    )
    _seed_bars(
        conn,
        "MOVE",
        [Bar("2026-11-30", 90.52, 90.62, 90.44, 90.55, None)],
        kind="index",
    )
    _seed_bars(
        conn,
        "COPPER",
        [
            Bar("2026-09-08", 6.739, 6.75, 6.70, 6.739, 100.0),
            Bar("2026-11-30", 5.504, 5.556, 5.445, 5.504, 1793.0),
        ],
        kind="future",
    )

    cboe_http = httpx.Client(
        base_url="https://cboe.test",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                text=(
                    "DATE,RUT\n02/16/2024,2032.7442\n11/30/2026,2701.8707\n12/01/2026,2778.6965\n"
                ),
            )
        ),
    )

    def cnbc_handler(req: httpx.Request) -> httpx.Response:
        sym = req.url.params.get("symbol")
        if sym == ".MOVE":
            return httpx.Response(
                200,
                json={
                    "barData": {
                        "priceBars": [
                            {
                                "open": "90.52",
                                "high": "90.62",
                                "low": "90.44",
                                "close": "90.55",
                                "volume": 0,
                                "tradeTime": "20261130000000",
                            },
                            {
                                "open": "95.76",
                                "high": "95.76",
                                "low": "91.39",
                                "close": "92.72",
                                "volume": 0,
                                "tradeTime": "20261201000000",
                            },
                        ]
                    }
                },
            )
        if sym == "@HG.1":
            return httpx.Response(
                200,
                json={
                    "barData": {
                        "priceBars": [
                            {
                                "open": "6.82",
                                "high": "6.85",
                                "low": "6.80",
                                "close": "6.8235",
                                "volume": 900,
                                "tradeTime": "20260908000000",
                            },
                            {
                                "open": "5.4720",
                                "high": "5.5560",
                                "low": "5.4450",
                                "close": "5.5040",
                                "volume": 1793,
                                "tradeTime": "20261130000000",
                            },
                            {
                                "open": "5.6860",
                                "high": "5.7005",
                                "low": "5.5885",
                                "close": "5.6955",
                                "volume": 4338,
                                "tradeTime": "20261201000000",
                            },
                        ]
                    }
                },
            )
        return httpx.Response(404)

    cnbc_http = httpx.Client(
        base_url="https://cnbc.test", transport=httpx.MockTransport(cnbc_handler)
    )
    m_unused = httpx.Client(
        base_url="https://massive.test",
        transport=httpx.MockTransport(lambda r: httpx.Response(500)),
    )
    y_unused = httpx.Client(
        base_url="https://yahoo.test", transport=httpx.MockTransport(lambda r: httpx.Response(429))
    )
    try:
        res = massive_refresh.refresh_symbols_massive(
            conn,
            m_unused,
            ["RUT", "MOVE", "COPPER"],
            NOW_POST_MIDNIGHT,
            cboe_http=cboe_http,
            cnbc_http=cnbc_http,
            yahoo_http=y_unused,
            sleeper=lambda _: None,
        )
        by_sym = {r.symbol: r for r in res}
        assert by_sym["RUT"].status == "updated"
        assert by_sym["MOVE"].status == "updated"
        assert by_sym["COPPER"].status == "updated"
        assert store.get_bars(conn, "RUT")[-1].close == pytest.approx(2778.6965)
        assert store.last_source(conn, "RUT") == "cboe"
        assert store.get_bars(conn, "MOVE")[-1].close == pytest.approx(92.72)
        assert store.last_source(conn, "MOVE") == "cnbc"
        assert store.get_bars(conn, "COPPER")[-1].close == pytest.approx(5.6955)
        assert store.last_source(conn, "COPPER") == "cnbc"

        # 3. Seam scale break (>0.3%) quarantines fail-closed without falling back to Yahoo.
        cnbc_bad = httpx.Client(
            base_url="https://cnbc.test",
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    json={
                        "barData": {
                            "priceBars": [
                                {
                                    "open": "50.0",
                                    "high": "51.0",
                                    "low": "49.0",
                                    "close": "50.0",
                                    "volume": 0,
                                    "tradeTime": "20261201000000",
                                }
                            ]
                        }
                    },
                )
            ),
        )
        try:
            q_res = massive_refresh.refresh_symbols_massive(
                conn,
                m_unused,
                ["MOVE"],
                NOW_POST_MIDNIGHT,
                cnbc_http=cnbc_bad,
                yahoo_http=y_unused,
                force=True,
                sleeper=lambda _: None,
            )
            assert q_res[0].status == "failed"
            assert refresh.QUARANTINE_MESSAGE in (q_res[0].message or "")
            assert store.get_bars(conn, "MOVE")[-1].close == pytest.approx(92.72)
            assert store.list_freshness(conn)["MOVE"]["state"] == "quarantined"
        finally:
            cnbc_bad.close()

        # 4. Upstream 503 on CBOE/CNBC falls back to Yahoo tail cleanly (non-blocking on 429).
        cboe_503 = httpx.Client(
            base_url="https://cboe.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(503, request=r)),
        )
        cnbc_503 = httpx.Client(
            base_url="https://cnbc.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(503, request=r)),
        )
        try:
            fb_res = massive_refresh.refresh_symbols_massive(
                conn,
                m_unused,
                ["RUT", "COPPER"],
                NOW_POST_MIDNIGHT,
                cboe_http=cboe_503,
                cnbc_http=cnbc_503,
                yahoo_http=y_unused,
                yahoo_breaker=refresh.yahoo.YahooCircuitBreaker(max_consecutive=1),
                force=True,
                sleeper=lambda _: None,
            )
            assert all(r.status == "failed" and r.non_blocking for r in fb_res)
            assert refresh.has_blocking_failure(fb_res) is False
        finally:
            cboe_503.close()
            cnbc_503.close()
    finally:
        cboe_http.close()
        cnbc_http.close()
        m_unused.close()
        y_unused.close()
        conn.close()


def test_massive_audit_regressions_pre_midnight_force_and_seam_guards():
    """Verify both audit Act On regressions plus OHLC preservation on zero-new-bar seam checks."""
    # 1. Act On #1: Pre-midnight `force=True` when `stored_max > massive_latest` (LB same-day
    #    top-up already advanced symbols to 2026-12-01 while massive_latest is 2026-11-30) MUST
    #    retain `massive_latest` instead of slicing to `[]` and failing.
    conn = connect(":memory:")
    for sym, price in (("SPY", 735.0), ("XLK", 260.0), ("QQQ", 540.0)):
        _seed_bars(
            conn,
            sym,
            [
                Bar("2026-11-30", price, price + 1.0, price - 1.0, price, 1000.0),
                Bar("2026-12-01", price + 2.0, price + 3.0, price + 1.0, price + 2.0, 1100.0),
            ],
            kind="etf",
            source="massive",
        )

    def m_pre_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/v2/aggs/grouped/locale/us/market/stocks/2026-11-30"):
            t_ms = int(datetime(2026, 11, 30, 12, 0, tzinfo=UTC).timestamp() * 1000)
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {
                            "T": "SPY",
                            "o": 735.0,
                            "h": 736.0,
                            "l": 734.0,
                            "c": 735.0,
                            "v": 1000,
                            "t": t_ms,
                        },
                        {
                            "T": "XLK",
                            "o": 260.0,
                            "h": 261.0,
                            "l": 259.0,
                            "c": 260.0,
                            "v": 1000,
                            "t": t_ms,
                        },
                        {
                            "T": "QQQ",
                            "o": 540.0,
                            "h": 541.0,
                            "l": 539.0,
                            "c": 540.0,
                            "v": 1000,
                            "t": t_ms,
                        },
                    ],
                },
            )
        return httpx.Response(404)

    with httpx.Client(
        base_url="https://massive.test", transport=httpx.MockTransport(m_pre_handler)
    ) as m_pre:
        pre_res = massive_refresh.refresh_symbols_massive(
            conn,
            m_pre,
            ["SPY", "XLK", "QQQ"],
            NOW_PRE_MIDNIGHT,
            stock_limiter=FAST_LIMITER,
            lb_allowed_symbols=set(),
            force=True,
            sleeper=lambda _: None,
        )
    assert [(r.symbol, r.status) for r in pre_res] == [
        ("SPY", "unchanged"),
        ("XLK", "unchanged"),
        ("QQQ", "unchanged"),
    ]
    conn.close()

    # 2. Act On #2 + Consider #2: Zero-overlap seam, stale upstream (`not candidate` or
    #    `new_only == []` while behind `expected_session`) MUST hand off to Yahoo fallback
    #    without splicing unverified gaps or overwriting existing Yahoo OHLC bars.
    conn2 = connect(":memory:")
    _seed_bars(
        conn2,
        "COPPER",
        [Bar("2025-10-01", 4.0, 4.1, 3.9, 4.0, 500.0)],
        kind="future",
        source="yahoo",
    )
    _seed_bars(
        conn2,
        "MOVE",
        [Bar("2026-11-30", 90.0, 92.0, 89.0, 91.0, None)],
        kind="index",
        source="yahoo",
    )
    _seed_bars(
        conn2,
        "RUT",
        [Bar("2026-11-30", 2690.0, 2715.0, 2680.0, 2701.87, None)],
        kind="index",
        source="yahoo",
    )

    yahoo_called: list[str] = []

    def y_spy_429(req: httpx.Request) -> httpx.Response:
        yahoo_called.append(req.url.path.rsplit("/", 1)[-1])
        return httpx.Response(429, request=req)

    def cnbc_edge(req: httpx.Request) -> httpx.Response:
        sym = req.url.params.get("symbol")
        if sym == "@HG.1":
            # Zero overlap with stored 2025-10-01 + 150% scale jump -> MUST NOT splice!
            return httpx.Response(
                200,
                json={
                    "barData": {
                        "priceBars": [
                            {
                                "open": "10.0",
                                "high": "10.1",
                                "low": "9.9",
                                "close": "10.0",
                                "volume": 100,
                                "tradeTime": "20261201000000",
                            }
                        ]
                    }
                },
            )
        if sym == ".MOVE":
            # Stale upstream ending before seam_start (2026-11-10 < 2026-11-23) -> MUST fallback!
            return httpx.Response(
                200,
                json={
                    "barData": {
                        "priceBars": [
                            {
                                "open": "91.0",
                                "high": "92.0",
                                "low": "90.0",
                                "close": "91.0",
                                "volume": 0,
                                "tradeTime": "20261110000000",
                            }
                        ]
                    }
                },
            )
        return httpx.Response(404)

    # CBOE RUT only has stored_max (11/30) and lags expected_session (12/01) -> MUST preserve
    # existing Yahoo OHLC on 11/30 and hand off to Yahoo fallback!
    with (
        httpx.Client(
            base_url="https://cboe.test",
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, text="DATE,RUT\n11/30/2026,2701.87\n")
            ),
        ) as cb_stale,
        httpx.Client(
            base_url="https://cnbc.test", transport=httpx.MockTransport(cnbc_edge)
        ) as cn_edge,
        httpx.Client(
            base_url="https://massive.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        ) as m_unused,
        httpx.Client(
            base_url="https://yahoo.test", transport=httpx.MockTransport(y_spy_429)
        ) as y_429,
    ):
        edge_res = massive_refresh.refresh_symbols_massive(
            conn2,
            m_unused,
            ["COPPER", "MOVE", "RUT"],
            NOW_POST_MIDNIGHT,
            cboe_http=cb_stale,
            cnbc_http=cn_edge,
            yahoo_http=y_429,
            yahoo_breaker=refresh.yahoo.YahooCircuitBreaker(max_consecutive=5),
            sleeper=lambda _: None,
        )

    assert all(r.status == "failed" and r.non_blocking for r in edge_res)
    assert set(yahoo_called) == {"HG=F", "^MOVE", "^RUT"}
    # Zero-overlap COPPER was NOT spliced; old bar intact!
    assert [(b.date, b.close) for b in store.get_bars(conn2, "COPPER")] == [("2025-10-01", 4.0)]
    # RUT existing Yahoo OHLC (open=2690, high=2715) was NOT clobbered by CBOE close-only!
    rut_bar = store.get_bars(conn2, "RUT")[-1]
    assert (rut_bar.open, rut_bar.high, rut_bar.low, rut_bar.close) == (
        2690.0,
        2715.0,
        2680.0,
        2701.87,
    )
    assert store.last_source(conn2, "RUT") == "yahoo"
    conn2.close()


def test_cnbc_t0_yields_wti_cutover_steady_state_fallback_and_us2y_series():
    """CNBC T+0 cutover for WTI/US3M/US10Y/US30Y/US2Y preserves pre-2Y FRED history, enforces
    parity bounds on cutover & strict seam checks in steady state, and never flip-flops back to
    FRED on transient outages."""
    # 1. Zero-yield parsing is accepted for YIELD_SYMBOLS and rejected for non-yields.
    zero_payload = {
        "barData": {
            "priceBars": [
                {
                    "open": "0.0",
                    "high": "0.02",
                    "low": "0.0",
                    "close": "0.0",
                    "volume": 0,
                    "tradeTime": "20200325000000",
                }
            ]
        }
    }
    assert len(cnbc.parse_chart_bars(zero_payload, allow_zero=True)) == 1
    assert cnbc.parse_chart_bars(zero_payload, allow_zero=False) == []

    # 2. Cutover from FRED (`2010..2026-11-30`) to CNBC (`2026-11-27..2026-12-01`):
    #    - US3M has realistic 11bp basis gap (<= 15bp -> passes)
    #    - WTI has realistic 4.1% spot-vs-futures basis gap (<= 10% -> passes)
    #    - Pre-2Y 2010-01-04 FRED rows are strictly preserved!
    conn = connect(":memory:")
    _seed_bars(
        conn,
        "SPY",
        [Bar("2026-12-01", 735.0, 740.0, 733.0, 739.0, 1000.0)],
        kind="etf",
        source="massive",
    )
    _seed_bars(
        conn,
        "US3M",
        [
            Bar("2010-01-04", 0.08, 0.08, 0.08, 0.08, None),
            Bar("2026-11-27", 4.35, 4.35, 4.35, 4.35, None),
            Bar("2026-11-30", 4.32, 4.32, 4.32, 4.32, None),
        ],
        kind="rate",
        source="fred",
    )
    _seed_bars(
        conn,
        "US10Y",
        [
            Bar("2010-01-04", 3.85, 3.85, 3.85, 3.85, None),
            Bar("2026-11-30", 5.06, 5.06, 5.06, 5.06, None),
        ],
        kind="rate",
        source="fred",
    )
    _seed_bars(
        conn,
        "US30Y",
        [
            Bar("2010-01-04", 4.65, 4.65, 4.65, 4.65, None),
            Bar("2026-11-30", 5.41, 5.41, 5.41, 5.41, None),
        ],
        kind="rate",
        source="fred",
    )
    _seed_bars(
        conn,
        "WTI",
        [
            Bar("2010-01-04", 81.52, 81.52, 81.52, 81.52, None),
            Bar("2026-11-27", 86.00, 86.00, 86.00, 86.00, None),
            Bar("2026-11-30", 86.72, 86.72, 86.72, 86.72, None),
        ],
        kind="future",
        source="fred",
    )
    store.upsert_series(
        conn,
        "US2Y",
        [("2010-01-04", 1.09), ("2026-11-30", 4.86)],
        "fred",
        "2026-11-30T22:00:00+00:00",
    )
    conn.commit()

    def cnbc_cutover_handler(req: httpx.Request) -> httpx.Response:
        sym = req.url.params.get("symbol")
        data = {
            "US3M": [
                ("20261127000000", "4.240"),  # 11bp gap <= 15bp
                ("20261130000000", "4.325"),
                ("20261201000000", "4.327"),
            ],
            "US10Y": [("20261130000000", "5.066"), ("20261201000000", "5.076")],
            "US30Y": [("20261130000000", "5.415"), ("20261201000000", "5.418")],
            "@CL.1": [
                ("20261127000000", "82.47"),  # 4.1% basis <= 10%
                ("20261130000000", "86.41"),
                ("20261201000000", "84.36"),
            ],
            "US2Y": [("20261130000000", "4.866"), ("20261201000000", "4.862")],
        }
        rows = data.get(sym or "", [])
        return httpx.Response(
            200,
            json={
                "barData": {
                    "priceBars": [
                        {"open": v, "high": v, "low": v, "close": v, "volume": 0, "tradeTime": t}
                        for t, v in rows
                    ]
                }
            },
        )

    fred_called: list[str] = []

    def fred_handler(req: httpx.Request) -> httpx.Response:
        sid = req.url.params.get("id", "")
        fred_called.append(sid)
        return httpx.Response(200, text=f"observation_date,{sid}\n2026-11-30,3.50\n")

    with (
        httpx.Client(
            base_url="https://cnbc.test", transport=httpx.MockTransport(cnbc_cutover_handler)
        ) as cn_http,
        httpx.Client(
            base_url="https://fred.test", transport=httpx.MockTransport(fred_handler)
        ) as fr_http,
        httpx.Client(
            base_url="https://massive.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        ) as m_unused,
    ):
        res = massive_refresh.refresh_symbols_massive(
            conn,
            m_unused,
            ["US3M", "US10Y", "US30Y", "WTI"],
            NOW_POST_MIDNIGHT,
            fred_http=fr_http,
            cnbc_http=cn_http,
            sleeper=lambda _: None,
        )
        by_sym = {r.symbol: r for r in res}
        for sym in ("US3M", "US10Y", "US30Y", "WTI"):
            assert by_sym[sym].status == "revised"
            assert store.last_source(conn, sym) == "cnbc"
            bars = store.get_bars(conn, sym)
            assert bars[0].date == "2010-01-04"
            assert bars[-1].date == "2026-12-01"
        assert store.get_bars(conn, "WTI")[-1].close == pytest.approx(84.36)
        assert store.get_bars(conn, "US10Y")[-1].close == pytest.approx(5.076)

        # US2Y series cutover via refresh_series(..., cnbc_http=cn_http).
        s_res = {
            r.symbol: r
            for r in refresh.refresh_series(conn, fr_http, NOW_POST_MIDNIGHT, cnbc_http=cn_http)
        }
        assert s_res["US2Y"].status == "revised"
        us2y_pts = store.get_series(conn, "US2Y")
        assert us2y_pts[0] == ("2010-01-04", 1.09)
        assert us2y_pts[-1] == ("2026-12-01", 4.862)
        assert "DGS2" not in fred_called

        snap = freshness.evaluate_freshness(conn, NOW_POST_MIDNIGHT, include_spx=False)
        by_item = {it.key: it for it in snap.all_items}
        assert by_item["US2Y"].source == "cnbc"
        assert by_item["US2Y"].sla_sessions == freshness.SLA_BARS_DAILY
        assert by_item["US2Y"].state == "ok"
        assert by_item["WTI"].source == "cnbc"
        assert by_item["WTI"].sla_sessions == freshness.SLA_BARS_DAILY

        # 3. Steady-state transient CNBC 503 MUST preserve CNBC history & NOT flip back to FRED!
        next_day = datetime(2026, 12, 3, 5, 15, tzinfo=UTC)
        fred_called.clear()
        with httpx.Client(
            base_url="https://cnbc.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(503, request=r)),
        ) as cn_503:
            res_outage = massive_refresh.refresh_symbols_massive(
                conn,
                m_unused,
                ["US10Y", "WTI"],
                next_day,
                fred_http=fr_http,
                cnbc_http=cn_503,
                sleeper=lambda _: None,
            )
            assert all(r.status == "failed" for r in res_outage)
            assert store.last_source(conn, "US10Y") == "cnbc"
            assert store.last_source(conn, "WTI") == "cnbc"
            assert fred_called == []

            s_outage = {
                r.symbol: r
                for r in refresh.refresh_series(conn, fr_http, next_day, cnbc_http=cn_503)
            }
            assert s_outage["US2Y"].status == "failed"
            assert "DGS2" not in fred_called
            assert store.get_series(conn, "US2Y")[-1] == ("2026-12-01", 4.862)

        # 4. Steady-state unexplained scale break (>2bp yield / >0.3% WTI) quarantines fail-closed!
        def cnbc_bad_seam(req: httpx.Request) -> httpx.Response:
            sym = req.url.params.get("symbol")
            val = "6.500" if sym in {"US10Y", "US2Y"} else "120.00"
            return httpx.Response(
                200,
                json={
                    "barData": {
                        "priceBars": [
                            {
                                "open": val,
                                "high": val,
                                "low": val,
                                "close": val,
                                "volume": 0,
                                "tradeTime": "20261201000000",
                            },
                            {
                                "open": val,
                                "high": val,
                                "low": val,
                                "close": val,
                                "volume": 0,
                                "tradeTime": "20261202000000",
                            },
                        ]
                    }
                },
            )

        with httpx.Client(
            base_url="https://cnbc.test", transport=httpx.MockTransport(cnbc_bad_seam)
        ) as cn_bad:
            q_bars = massive_refresh.refresh_symbols_massive(
                conn,
                m_unused,
                ["US10Y", "WTI"],
                next_day,
                fred_http=fr_http,
                cnbc_http=cn_bad,
                sleeper=lambda _: None,
            )
            assert all(
                r.status == "failed" and refresh.QUARANTINE_MESSAGE in (r.message or "")
                for r in q_bars
            )
            assert store.get_bars(conn, "US10Y")[-1].close == pytest.approx(5.076)
            assert store.get_bars(conn, "WTI")[-1].close == pytest.approx(84.36)
            assert store.list_freshness(conn)["US10Y"]["state"] == "quarantined"
            assert store.list_freshness(conn)["WTI"]["state"] == "quarantined"

            q_us2y = {
                r.symbol: r
                for r in refresh.refresh_series(conn, fr_http, next_day, cnbc_http=cn_bad)
            }["US2Y"]
            assert q_us2y.status == "failed"
            assert refresh.QUARANTINE_MESSAGE in (q_us2y.message or "")
            assert store.list_freshness(conn)["US2Y"]["state"] == "quarantined"
            assert store.get_series(conn, "US2Y")[-1] == ("2026-12-01", 4.862)
    conn.close()

    # 5. Pre-cutover CNBC 503 cleanly falls back to FRED (never fails when FRED is healthy).
    conn_fb = connect(":memory:")
    _seed_bars(
        conn_fb,
        "WTI",
        [Bar("2026-11-24", 82.24, 82.24, 82.24, 82.24, None)],
        kind="future",
        source="fred",
    )
    with (
        httpx.Client(
            base_url="https://cnbc.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(503, request=r)),
        ) as cn_503,
        httpx.Client(
            base_url="https://fred.test",
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    text="observation_date,DCOILWTICO\n2026-11-24,82.24\n2026-12-01,86.72\n",
                )
            ),
        ) as fr_ok,
        httpx.Client(
            base_url="https://massive.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        ) as m_unused,
    ):
        fb_res = massive_refresh.refresh_symbols_massive(
            conn_fb,
            m_unused,
            ["WTI"],
            NOW_POST_MIDNIGHT,
            fred_http=fr_ok,
            cnbc_http=cn_503,
            sleeper=lambda _: None,
        )
        assert fb_res[0].status == "updated"
        assert store.last_source(conn_fb, "WTI") == "fred"
        assert store.get_bars(conn_fb, "WTI")[-1].close == pytest.approx(86.72)
    conn_fb.close()


def test_catchup_cnbc_gating_yahoo_vs_massive_and_edge_branches(monkeypatch, tmp_path):
    """Act On #1 + Consider regressions:
    - `source='yahoo'` catchup (and CLI `--catchup --source yahoo`) MUST make 0 CNBC requests and
      preserve FRED WTI weekly SLA exemption;
    - `source='massive'` catchup cuts over FRED WTI & lagging US2Y (`dataset_group='macro'`) and
      recovers same-day quarantined US2Y on `force=True`;
    - Empty-DB FRED pre-seed, cutover parity quarantine (>15bp/>10%), intraday filtering, and
      0.0-yield `_overlap_mismatch` seam checks all hold."""
    from app.actions.watchlist import ensure_fixed
    from app.data import cftc, fred

    conn = connect(":memory:")
    ensure_fixed(conn, NOW_POST_MIDNIGHT)
    for sym in [*freshness.CORE_BAR_SYMBOLS, *freshness.MACRO_BAR_LIST]:
        src = "fred" if sym == "WTI" else "massive"
        day = "2026-11-24" if sym == "WTI" else "2026-12-01"
        val = 82.24 if sym == "WTI" else 100.0
        _seed_bars(
            conn,
            sym,
            [Bar("2010-01-04", val, val, val, val, None), Bar(day, val, val, val, val, None)],
            kind="future" if sym == "WTI" else "etf",
            source=src,
        )
    for sym in freshness.CROSS_ASSET_DIVIDEND_SYMBOLS:
        store.replace_dividends(conn, sym, "2010-01-04", "2026-12-01", [], "massive", "t")
    for k in fred.SERIES:
        day = (
            "2026-11-27"
            if k in freshness.FRED_WEEKLY_KEYS
            else ("2026-11-30" if k == "US2Y" else "2026-12-01")
        )
        store.upsert_series(conn, k, [("2010-01-04", 1.5), (day, 4.86)], "fred", "t")
    for k in cboe.SERIES:
        store.upsert_series(conn, k, [("2026-12-01", 18.0)], "cboe", "t")
    for sym in cftc.CONTRACTS:
        store.upsert_cot(conn, sym, [cftc.CotReport("2026-11-24", 100000.0, 80000.0)], "t")
    conn.commit()

    cnbc_called: list[str] = []
    yahoo_called: list[str] = []

    def cn_handler(req: httpx.Request) -> httpx.Response:
        sym = req.url.params.get("symbol", "")
        cnbc_called.append(sym)
        if sym == "@CL.1":
            rows = [
                ("20261124000000", "82.40"),
                ("20261201000000", "84.36"),
                ("20261202000000", "99.99"),  # future intraday relative to NOW_POST_MIDNIGHT
            ]
        elif sym == "US2Y":
            rows = [
                ("20261130000000", "4.866"),
                ("20261201000000", "4.862"),
                ("20261202000000", "9.999"),  # future intraday -> must be excluded
            ]
        else:
            rows = []
        return httpx.Response(
            200,
            json={
                "barData": {
                    "priceBars": [
                        {"open": v, "high": v, "low": v, "close": v, "volume": 0, "tradeTime": t}
                        for t, v in rows
                    ]
                }
            },
        )

    def fr_handler(req: httpx.Request) -> httpx.Response:
        sid = req.url.params.get("id", "")
        day = "2026-11-27" if sid == "NFCI" else ("2026-11-30" if sid == "DGS2" else "2026-12-01")
        val = "4.86" if sid == "DGS2" else "3.50"
        return httpx.Response(200, text=f"observation_date,{sid}\n{day},{val}\n")

    def y_handler(req: httpx.Request) -> httpx.Response:
        yahoo_called.append(req.url.path)
        return httpx.Response(500, request=req)

    with (
        httpx.Client(base_url="https://cnbc.test", transport=httpx.MockTransport(cn_handler)) as cn,
        httpx.Client(base_url="https://fred.test", transport=httpx.MockTransport(fr_handler)) as fr,
        httpx.Client(base_url="https://yahoo.test", transport=httpx.MockTransport(y_handler)) as yh,
        httpx.Client(
            base_url="https://massive.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        ) as mh,
    ):
        # 1. `source='yahoo'` catchup even with `cnbc_http` passed: 0 CNBC calls, WTI untouched!
        y_res = refresh.refresh_catchup(
            conn, yh, fr, None, None, NOW_POST_MIDNIGHT, source="yahoo", cnbc_http=cn
        )
        assert cnbc_called == []
        assert yahoo_called == []
        assert store.last_source(conn, "WTI") == "fred"
        assert store.series_as_of_map(conn, ["US2Y"])["US2Y"][1] == "fred"
        assert any(r.symbol == "US2Y" for r in y_res)

        # 2. `source='massive'` catchup cuts over WTI & lagging US2Y to CNBC T+0, drops intraday
        #    2026-12-02 bar, and writes `dataset_group='macro'` for US2Y.
        m_res = refresh.refresh_catchup(
            conn,
            yh,
            fr,
            None,
            None,
            NOW_POST_MIDNIGHT,
            source="massive",
            massive_http=mh,
            cnbc_http=cn,
        )
        by_m = {r.symbol: r for r in m_res}
        assert by_m["WTI"].status == "revised"
        assert by_m["US2Y"].status == "revised"
        assert set(cnbc_called) == {"@CL.1", "US2Y"}
        assert store.get_bars(conn, "WTI")[-1].date == "2026-12-01"
        assert store.get_series(conn, "US2Y")[-1] == ("2026-12-01", 4.862)
        assert store.list_freshness(conn)["US2Y"]["dataset_group"] == "macro"

        # 3. Same-day quarantined US2Y is skipped on `force=False` and recovered on `force=True`.
        store.upsert_freshness(
            conn,
            dataset_key="US2Y",
            dataset_group="macro",
            source="cnbc",
            as_of="2026-12-01",
            sla_sessions=1,
            state="quarantined",
            last_error="manual test quarantine",
            updated_at=NOW_POST_MIDNIGHT.isoformat(),
        )
        conn.commit()
        assert (
            refresh.refresh_catchup(
                conn,
                yh,
                fr,
                None,
                None,
                NOW_POST_MIDNIGHT,
                source="massive",
                massive_http=mh,
                cnbc_http=cn,
                force=False,
            )
            == []
        )
        rec_res = refresh.refresh_catchup(
            conn,
            yh,
            fr,
            None,
            None,
            NOW_POST_MIDNIGHT,
            source="massive",
            massive_http=mh,
            cnbc_http=cn,
            force=True,
        )
        assert any(r.symbol == "US2Y" and r.status == "unchanged" for r in rec_res)
        assert store.list_freshness(conn)["US2Y"]["state"] == "ok"

    conn.close()

    # 4. CLI `scripts/refresh.py --catchup --source yahoo` must NOT open `cnbc.client()`.
    cli_cnbc_opened: list[bool] = []
    cli_seen_cnbc: list[object] = []
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "catchup_yahoo.sqlite"))
    monkeypatch.setattr(
        refresh_cli.cnbc,
        "client",
        lambda: (cli_cnbc_opened.append(True), httpx.Client())[1],
    )
    monkeypatch.setattr(
        refresh_cli,
        "refresh_catchup",
        lambda *a, **kw: (cli_seen_cnbc.append(kw.get("cnbc_http")), [])[1],
    )
    monkeypatch.setattr(refresh_cli.freshness, "has_sla_breach", lambda *a, **kw: False)
    assert refresh_cli.main(["--catchup", "--source", "yahoo"]) == 0
    assert cli_cnbc_opened == []
    assert cli_seen_cnbc == [None]

    # 4b. CLI full `scripts/refresh.py --source massive --force` forwards `force=True` & `cnbc_http`
    #     into `refresh_series` (so same-day quarantined US2Y recovers on `--force`).
    cli_series_kwargs: list[dict[str, object]] = []
    monkeypatch.setenv("MASSIVE_API_KEY", "test-key")
    monkeypatch.setattr(refresh_cli, "refresh_symbols", lambda *a, **kw: [])
    monkeypatch.setattr(
        refresh_cli,
        "refresh_earnings_nasdaq",
        lambda *a, **kw: refresh.SymbolResult("EARN", "unchanged", 0),
    )
    monkeypatch.setattr(
        refresh_cli,
        "refresh_series",
        lambda *a, **kw: (cli_series_kwargs.append(dict(kw)), [])[1],
    )
    monkeypatch.setattr(refresh_cli, "refresh_shiller", lambda *a, **kw: [])
    monkeypatch.setattr(refresh_cli, "refresh_cboe", lambda *a, **kw: [])
    monkeypatch.setattr(refresh_cli, "refresh_cftc", lambda *a, **kw: [])
    monkeypatch.setattr(refresh_cli, "capture_flows", lambda *a, **kw: [])
    assert refresh_cli.main(["--source", "massive", "--force"]) == 0
    assert len(cli_series_kwargs) == 1
    assert cli_series_kwargs[0]["force"] is True
    assert cli_series_kwargs[0]["cnbc_http"] is not None

    # 5. Empty-DB FRED pre-seed + cutover parity quarantine (>15bp yield & >10% WTI) +
    #    0.0-yield `_overlap_mismatch` seam guard.
    assert (
        refresh._overlap_mismatch(
            "US3M",
            {"2026-12-01": Bar("2026-12-01", 0.0, 0.0, 0.0, 0.0, None)},
            [Bar("2026-12-01", 0.05, 0.05, 0.05, 0.05, None)],
        )
        is not None
    )

    conn_empty = connect(":memory:")
    store.upsert_instrument(conn_empty, "US10Y", "rate", "US10Y")
    store.upsert_instrument(conn_empty, "WTI", "future", "WTI")
    conn_empty.commit()
    with (
        httpx.Client(
            base_url="https://fred.test",
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    text=(
                        "observation_date,DGS10\n2010-01-04,3.85\n2026-11-30,5.06\n"
                        if r.url.params.get("id") == "DGS10"
                        else "observation_date,DCOILWTICO\n2010-01-04,81.52\n2026-11-30,86.72\n"
                    ),
                )
            ),
        ) as fr_seed,
        httpx.Client(
            base_url="https://cnbc.test",
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    json={
                        "barData": {
                            "priceBars": [
                                {
                                    "open": "5.50"
                                    if r.url.params.get("symbol") == "US10Y"
                                    else "120.0",
                                    "high": "5.50"
                                    if r.url.params.get("symbol") == "US10Y"
                                    else "120.0",
                                    "low": "5.50"
                                    if r.url.params.get("symbol") == "US10Y"
                                    else "120.0",
                                    "close": "5.50"
                                    if r.url.params.get("symbol") == "US10Y"
                                    else "120.0",
                                    "volume": 0,
                                    "tradeTime": "20261130000000",
                                }
                            ]
                        }
                    },
                )
            ),
        ) as cn_bad_cut,
        httpx.Client(
            base_url="https://massive.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        ) as m_unused,
    ):
        q_cut = massive_refresh.refresh_symbols_massive(
            conn_empty,
            m_unused,
            ["US10Y", "WTI"],
            NOW_POST_MIDNIGHT,
            fred_http=fr_seed,
            cnbc_http=cn_bad_cut,
            sleeper=lambda _: None,
        )
        assert all(
            r.status == "failed" and refresh.QUARANTINE_MESSAGE in (r.message or "") for r in q_cut
        )
        # FRED pre-seed preserved 2010 history even though bad CNBC cutover quarantined!
        assert store.get_bars(conn_empty, "US10Y")[0].date == "2010-01-04"
        assert store.get_bars(conn_empty, "WTI")[0].date == "2010-01-04"
        assert store.last_source(conn_empty, "US10Y") == "fred"
        assert store.last_source(conn_empty, "WTI") == "fred"
    conn_empty.close()


def test_cnbc_cutover_refuses_stale_regression_partial_seed_history_and_us2y_force_clear():
    """Stale CNBC cutover must never delete newer stored observations (bars or US2Y series),
    partial 2Y CNBC-only seed must not set `full_history_at`, and `refresh_series(..., force=True)`
    clears prior `US2Y` quarantine cleanly across sources."""
    # 1. Existing FRED US10Y & US2Y at 2026-12-01; CNBC lags at 2026-11-30 -> MUST refuse cutover,
    #    preserve 2026-12-01 rows, keep source='fred', and fall back to FRED cleanly.
    conn = connect(":memory:")
    _seed_bars(
        conn,
        "US10Y",
        [
            Bar("2010-01-04", 3.85, 3.85, 3.85, 3.85, None),
            Bar("2026-11-30", 5.06, 5.06, 5.06, 5.06, None),
            Bar("2026-12-01", 5.10, 5.10, 5.10, 5.10, None),
        ],
        kind="rate",
        source="fred",
    )
    store.upsert_series(
        conn,
        "US2Y",
        [("2010-01-04", 1.09), ("2026-11-30", 4.18), ("2026-12-01", 4.24)],
        "fred",
        "2026-12-01T22:00:00+00:00",
    )
    conn.commit()

    fred_hits: list[str] = []

    def fred_handler(req: httpx.Request) -> httpx.Response:
        sid = req.url.params.get("id", "")
        fred_hits.append(sid)
        if sid == "DGS10":
            return httpx.Response(
                200, text="observation_date,DGS10\n2026-11-30,5.06\n2026-12-01,5.10\n"
            )
        if sid == "DGS2":
            return httpx.Response(
                200, text="observation_date,DGS2\n2026-11-30,4.18\n2026-12-01,4.24\n"
            )
        return httpx.Response(200, text=f"observation_date,{sid}\n2026-11-30,1.0\n")

    def cnbc_lagging(req: httpx.Request) -> httpx.Response:
        sym = req.url.params.get("symbol")
        val = "5.06" if sym == "US10Y" else "4.18"
        return httpx.Response(
            200,
            json={
                "barData": {
                    "priceBars": [
                        {
                            "open": val,
                            "high": val,
                            "low": val,
                            "close": val,
                            "volume": 0,
                            "tradeTime": "20261130000000",
                        }
                    ]
                }
            },
        )

    with (
        httpx.Client(
            base_url="https://fred.test", transport=httpx.MockTransport(fred_handler)
        ) as fr,
        httpx.Client(
            base_url="https://cnbc.test", transport=httpx.MockTransport(cnbc_lagging)
        ) as cn,
        httpx.Client(
            base_url="https://massive.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        ) as m_unused,
    ):
        bar_res = massive_refresh.refresh_symbols_massive(
            conn,
            m_unused,
            ["US10Y"],
            NOW_POST_MIDNIGHT,
            fred_http=fr,
            cnbc_http=cn,
            sleeper=lambda _: None,
        )
        series_res = refresh.refresh_series(conn, fr, NOW_POST_MIDNIGHT, cnbc_http=cn)

    assert bar_res[0].status == "unchanged"
    assert "DGS10" in fred_hits
    assert [b.date for b in store.get_bars(conn, "US10Y")] == [
        "2010-01-04",
        "2026-11-30",
        "2026-12-01",
    ]
    assert store.last_source(conn, "US10Y") == "fred"

    us2y_res = next(r for r in series_res if r.symbol == "US2Y")
    assert us2y_res.status == "unchanged"
    assert "DGS2" in fred_hits
    assert [d for d, _ in store.get_series(conn, "US2Y")] == [
        "2010-01-04",
        "2026-11-30",
        "2026-12-01",
    ]
    assert store.series_as_of_map(conn, ["US2Y"])["US2Y"] == ("2026-12-01", "fred")

    # 2. Cross-source quarantine clear on US2Y: quarantine US2Y during a CNBC cutover attempt, then
    #    recover via `--source yahoo --force` (`refresh_series(..., cnbc_http=None, force=True)`).
    refresh._record_freshness_state(
        conn, "US2Y", "cnbc", "2026-12-01", "quarantined", "basis mismatch", NOW_POST_MIDNIGHT
    )
    conn.commit()
    assert store.list_freshness(conn)["US2Y"]["state"] == "quarantined"

    with httpx.Client(
        base_url="https://fred.test", transport=httpx.MockTransport(fred_handler)
    ) as fr2:
        clear_res = refresh.refresh_series(conn, fr2, NOW_POST_MIDNIGHT, cnbc_http=None, force=True)
    assert next(r for r in clear_res if r.symbol == "US2Y").status == "unchanged"
    us2y_fresh = store.list_freshness(conn)["US2Y"]
    assert us2y_fresh["state"] == "ok"
    assert us2y_fresh["source"] == "fred"
    assert us2y_fresh["sla_sessions"] == freshness.SLA_FRED_DAILY
    assert us2y_fresh["last_error"] is None
    conn.close()

    # 3. Empty-DB FRED pre-seed + lagging CNBC refuses cutover without redundant FRED call, and
    #    CNBC-only 2Y seed (no FRED) does NOT set `instruments.full_history_at`.
    conn_empty = connect(":memory:")
    store.upsert_instrument(conn_empty, "US10Y", "rate", "US10Y")
    store.upsert_instrument(conn_empty, "US30Y", "rate", "US30Y")
    conn_empty.commit()

    preseed_fred_calls: list[str] = []

    def preseed_fred_handler(req: httpx.Request) -> httpx.Response:
        sid = req.url.params.get("id", "")
        preseed_fred_calls.append(sid)
        if sid == "DGS10":
            return httpx.Response(
                200,
                text="observation_date,DGS10\n2010-01-04,3.85\n2026-11-30,5.06\n2026-12-01,5.10\n",
            )
        if sid == "DGS2":
            return httpx.Response(
                200,
                text="observation_date,DGS2\n2010-01-04,1.09\n2026-11-30,4.18\n2026-12-01,4.24\n",
            )
        return httpx.Response(200, text=f"observation_date,{sid}\n2026-11-30,1.0\n")

    with (
        httpx.Client(
            base_url="https://fred.test", transport=httpx.MockTransport(preseed_fred_handler)
        ) as fr_pre,
        httpx.Client(
            base_url="https://cnbc.test", transport=httpx.MockTransport(cnbc_lagging)
        ) as cn_pre,
        httpx.Client(
            base_url="https://massive.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        ) as m_unused,
    ):
        res_pre = massive_refresh.refresh_symbols_massive(
            conn_empty,
            m_unused,
            ["US10Y"],
            NOW_POST_MIDNIGHT,
            fred_http=fr_pre,
            cnbc_http=cn_pre,
            sleeper=lambda _: None,
        )
        res_us2y_pre = refresh.refresh_series(
            conn_empty, fr_pre, NOW_POST_MIDNIGHT, cnbc_http=cn_pre
        )
        res_cnbc_only = massive_refresh.refresh_symbols_massive(
            conn_empty,
            m_unused,
            ["US30Y"],
            NOW_POST_MIDNIGHT,
            fred_http=None,
            cnbc_http=cn_pre,
            sleeper=lambda _: None,
        )

    assert res_pre[0].status == "updated"
    assert preseed_fred_calls.count("DGS10") == 1
    assert store.get_bars(conn_empty, "US10Y")[-1].date == "2026-12-01"
    assert store.last_source(conn_empty, "US10Y") == "fred"

    assert next(r for r in res_us2y_pre if r.symbol == "US2Y").status == "updated"
    assert preseed_fred_calls.count("DGS2") == 1
    assert store.series_as_of_map(conn_empty, ["US2Y"])["US2Y"] == ("2026-12-01", "fred")

    assert res_cnbc_only[0].status == "updated"
    assert store.last_source(conn_empty, "US30Y") == "cnbc"
    assert store.full_history_at(conn_empty, "US30Y") is None
    conn_empty.close()


def test_massive_agg_timestamps_preserve_utc_session_date_across_00z_02z_04z_and_05z() -> None:
    """Massive stamps daily aggs at 00:00Z (FX), 02:00Z (24/5 stocks), and 04:00Z/05:00Z (00:00 ET).

    All four must resolve to their exact UTC session calendar date without shifting -1 day into
    prior-evening EST/EDT (which previously manufactured Sunday bars & false scale-break alarms).
    """
    payload = {
        "status": "OK",
        "results": [
            # 2026-12-01T05:00:00Z (00:00 EST legacy stock bar)
            {"o": 100.0, "h": 102.0, "l": 99.0, "c": 101.0, "v": 5000, "t": 1796101200000},
            # 2026-07-15T04:00:00Z (00:00 EDT summer stock bar)
            {
                "o": 95.0,
                "h": 97.0,
                "l": 94.0,
                "c": 96.0,
                "v": 4000,
                "t": int(datetime(2026, 7, 15, 4, 0, tzinfo=UTC).timestamp() * 1000),
            },
            # 2026-12-29T00:00:00Z (00:00 UTC FX daily bar)
            {
                "o": 154.0,
                "h": 155.0,
                "l": 153.5,
                "c": 154.5,
                "v": 1000,
                "t": int(datetime(2026, 12, 29, 0, 0, tzinfo=UTC).timestamp() * 1000),
            },
            # 2026-12-30T02:00:00Z (24/5 stock daily bar; 21:00 EST prior evening)
            {"o": 130.0, "h": 133.0, "l": 129.0, "c": 132.0, "v": 6000, "t": 1798596000000},
        ],
    }
    bars = massive.parse_ticker_aggs(payload, include_volume=True)
    assert [(b.date, b.close) for b in bars] == [
        ("2026-07-15", 96.0),
        ("2026-12-01", 101.0),
        ("2026-12-29", 154.5),
        ("2026-12-30", 132.0),
    ]
