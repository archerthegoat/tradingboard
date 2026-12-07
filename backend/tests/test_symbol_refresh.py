"""Offline tests for v2.5-3b stock-only watchlist lifecycle & `POST /api/data/refresh/symbols`."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app.actions.refresh import refresh_single_symbols
from app.data import edgar, massive, nasdaq, store, yahoo
from app.db import connect
from app.deps import (
    get_fred,
    get_nasdaq,
    get_now,
    get_optional_edgar,
    get_optional_massive,
    get_yahoo,
)
from app.domain.bars import Bar
from app.domain.edgar_facts import FinancialFact
from app.main import app

NOW = datetime(2026, 11, 5, 2, 0, tzinfo=UTC)


def _fast_massive_limiter() -> massive.MassiveRateLimiter:
    return massive.MassiveRateLimiter(
        calls_per_minute=1_000_000.0, buffer_seconds=0.0, sleeper=lambda _: None
    )


def _fast_yahoo_limiter() -> yahoo.YahooRateLimiter:
    return yahoo.YahooRateLimiter(
        rate_per_sec=1_000_000.0, jitter_fraction=0.0, sleeper=lambda _: None
    )


def _fast_edgar_limiter() -> edgar.EdgarRateLimiter:
    return edgar.EdgarRateLimiter(rate_per_sec=10.0, sleeper=lambda _: None)


def _fast_nasdaq_limiter() -> nasdaq.NasdaqRateLimiter:
    return nasdaq.NasdaqRateLimiter(rate_per_sec=1_000_000.0, sleeper=lambda _: None)


def _ts_ms(iso_day: str) -> int:
    return int(datetime.fromisoformat(f"{iso_day}T21:00:00+00:00").timestamp() * 1000)


def _ts_sec(iso_day: str) -> int:
    return int(datetime.fromisoformat(f"{iso_day}T21:00:00+00:00").timestamp())


def _yahoo_chart(
    instrument_type: str,
    name: str,
    bars: list[tuple[str, float]] | None = None,
) -> dict:
    pts = bars or [("2026-11-03", 100.0), ("2026-11-04", 104.0)]
    return {
        "chart": {
            "result": [
                {
                    "meta": {
                        "exchangeTimezoneName": "America/New_York",
                        "instrumentType": instrument_type,
                        "shortName": name,
                    },
                    "timestamp": [_ts_sec(d) for d, _ in pts],
                    "indicators": {
                        "quote": [
                            {
                                "open": [c for _, c in pts],
                                "high": [c + 1.0 for _, c in pts],
                                "low": [c - 1.0 for _, c in pts],
                                "close": [c for _, c in pts],
                                "volume": [100_000 for _ in pts],
                            }
                        ]
                    },
                }
            ],
            "error": None,
        }
    }


def _edgar_client(sym: str, cik_int: int, entity_name: str) -> httpx.Client:
    cik_str = str(cik_int).zfill(10)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/files/company_tickers.json"):
            return httpx.Response(
                200,
                json={"0": {"cik_str": cik_int, "ticker": sym, "title": entity_name}},
            )
        elif path.endswith(f"/submissions/CIK{cik_str}.json"):
            return httpx.Response(
                200,
                json={
                    "cik": str(cik_int),
                    "name": entity_name,
                    "sic": "7372",
                    "sicDescription": "Prepackaged Software",
                    "filings": {
                        "recent": {
                            "form": ["10-K"],
                            "accessionNumber": ["0000123456-26-000001"],
                            "filingDate": ["2026-10-20"],
                        }
                    },
                },
            )
        elif path.endswith(f"/api/xbrl/companyfacts/CIK{cik_str}.json"):
            return httpx.Response(
                200,
                json={
                    "cik": cik_int,
                    "entityName": entity_name,
                    "facts": {
                        "us-gaap": {
                            "Revenues": {
                                "units": {
                                    "USD": [
                                        {
                                            "start": "2025-10-01",
                                            "end": "2026-09-30",
                                            "val": 1_200_000_000,
                                            "form": "10-K",
                                            "accn": "0000123456-26-000001",
                                            "filed": "2026-10-20",
                                        }
                                    ]
                                }
                            }
                        }
                    },
                },
            )
        else:
            return httpx.Response(404)

    return httpx.Client(base_url="https://data.sec.gov", transport=httpx.MockTransport(handler))


def _sample_dossier(symbol: str) -> dict:
    return {
        "schema_version": "dossier/1",
        "symbol": symbol,
        "title": f"{symbol} Synthetic Research Dossier",
        "source_label": "synthetic-suite",
        "research_as_of": "2026-11-01",
        "review_by": "2027-02-01",
        "business_model": "growth",
        "thesis": {
            "summary": "Synthetic secular expansion thesis.",
            "pillars": [
                {
                    "id": "P1",
                    "title": "Demand durability",
                    "detail": "Consistent synthetic expansion.",
                    "evidence": ["E1"],
                }
            ],
            "variant_perception": "Synthetic consensus underestimates operating leverage.",
        },
        "runway": {
            "horizon_months": 12,
            "drivers": [
                {
                    "metric": "revenue_growth_pct",
                    "label": "Revenue Growth",
                    "current": 15.0,
                    "target": 18.0,
                    "unit": "%",
                    "by": "FY2027",
                    "evidence": ["E1"],
                }
            ],
            "catalysts": [],
        },
        "peers": {"basis": "forward_pe", "rows": []},
        "valuation": {
            "method": "forward_pe",
            "target_horizon": "2027-11-01",
            "capital_structure": "live",
            "scenarios": {
                "bear": {
                    "probability": 0.25,
                    "multiple": 15.0,
                    "driver_value": 5.0,
                    "driver_label": "FY2 EPS",
                    "narrative": "Bear case.",
                },
                "base": {
                    "probability": 0.50,
                    "multiple": 20.0,
                    "driver_value": 6.0,
                    "driver_label": "FY2 EPS",
                    "narrative": "Base case.",
                },
                "bull": {
                    "probability": 0.25,
                    "multiple": 25.0,
                    "driver_value": 7.0,
                    "driver_label": "FY2 EPS",
                    "narrative": "Bull case.",
                },
            },
        },
        "triggers": [
            {
                "id": "T1",
                "effect": "invalidate",
                "check": {
                    "kind": "metric",
                    "metric": "gross_margin_ttm_pct",
                    "op": "lt",
                    "value": 50,
                },
                "label": "Gross margin compression",
                "review_note": "Re-evaluate structural moat.",
            }
        ],
        "evidence": [
            {
                "id": "E1",
                "kind": "filing",
                "title": "Synthetic 10-K",
                "publisher": "SEC",
                "as_of": "2026-10-20",
                "url": "https://www.sec.gov/example",
            }
        ],
        "limitations": ["Synthetic test fixture only."],
    }


@pytest.fixture
def api_client(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "test.sqlite"))
    monkeypatch.setattr(massive, "STOCK_LIMITER", _fast_massive_limiter())
    monkeypatch.setattr(massive, "RATE_LIMIT_BACKOFF_SECONDS", ())
    monkeypatch.setattr(yahoo, "RATE_LIMITER", _fast_yahoo_limiter())
    monkeypatch.setattr(edgar, "RATE_LIMITER", _fast_edgar_limiter())
    monkeypatch.setattr(nasdaq, "RATE_LIMITER", _fast_nasdaq_limiter())
    monkeypatch.setattr("app.actions.refresh.longbridge.fetch_daily", lambda *a, **kw: [])
    app.dependency_overrides[get_now] = lambda: NOW
    app.dependency_overrides[get_optional_massive] = lambda: None
    app.dependency_overrides[get_optional_edgar] = lambda: None
    app.dependency_overrides[get_fred] = lambda: httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(404))
    )
    app.dependency_overrides[get_nasdaq] = lambda: httpx.Client(
        base_url="https://api.nasdaq.com",
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": {"rows": []}})),
    )
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def test_parse_massive_ticker_reference_and_equity_classification():
    cs = massive.parse_ticker_reference(
        {
            "status": "OK",
            "results": {
                "ticker": "SYMA",
                "name": "Synthetic Alpha Inc.",
                "market": "stocks",
                "type": "CS",
                "active": True,
            },
        }
    )
    assert cs is not None
    assert massive.is_equity_reference(cs) is True

    adr = massive.parse_ticker_reference(
        {
            "status": "OK",
            "results": {
                "ticker": "ADRA",
                "name": "Synthetic ADR Ltd.",
                "market": "stocks",
                "type": "ADRC",
                "active": True,
            },
        }
    )
    assert adr is not None
    assert massive.is_equity_reference(adr) is True

    etf = massive.parse_ticker_reference(
        {
            "status": "OK",
            "results": {
                "ticker": "ETFX",
                "name": "Synthetic Index ETF",
                "market": "stocks",
                "type": "ETF",
                "active": True,
            },
        }
    )
    assert etf is not None
    assert massive.is_equity_reference(etf) is False

    inactive = massive.parse_ticker_reference(
        {
            "status": "OK",
            "results": {
                "ticker": "OLDX",
                "name": "Delisted Co",
                "market": "stocks",
                "type": "CS",
                "active": False,
            },
        }
    )
    assert inactive is not None
    assert massive.is_equity_reference(inactive) is False

    with pytest.raises(ValueError, match="Massive API"):
        massive.parse_ticker_reference({"status": "ERROR", "error": "upstream fault"})


def test_parse_yahoo_instrument_meta_classification():
    eq = yahoo.parse_instrument_meta(_yahoo_chart("EQUITY", "Synthetic Eq"), "SYMA")
    assert eq is not None
    assert yahoo.is_equity_meta(eq) is True
    assert eq.name == "Synthetic Eq"

    etf = yahoo.parse_instrument_meta(_yahoo_chart("ETF", "Synthetic ETF"), "ETFX")
    assert etf is not None
    assert yahoo.is_equity_meta(etf) is False

    not_found = yahoo.parse_instrument_meta(
        {"chart": {"result": None, "error": {"code": "Not Found", "description": "No data"}}},
        "BADZZ",
    )
    assert not_found is None

    with pytest.raises(ValueError, match="Yahoo chart error"):
        yahoo.parse_instrument_meta(
            {"chart": {"result": None, "error": {"code": "Internal Error", "description": "boom"}}},
            "SYMA",
        )


def test_watchlist_delete_preserves_dossier_and_financial_facts(api_client):
    sym = "STOCK_GROWTH"
    assert (
        api_client.post("/api/watchlist", json={"symbol": sym, "kind": "stock"}).status_code == 201
    )

    conn = connect()
    store.upsert_bars(
        conn,
        sym,
        [Bar("2026-11-03", 100.0, 102.0, 99.0, 101.0, 50_000.0)],
        "massive",
        NOW.isoformat(timespec="seconds"),
    )
    store.upsert_financial_facts(
        conn,
        [
            FinancialFact(
                symbol=sym,
                cik="0000123456",
                taxonomy="us-gaap",
                concept="Revenues",
                start_date="2025-10-01",
                end_date="2026-09-30",
                value=1_000_000_000.0,
                unit="USD",
                form="10-K",
                accn="0000123456-26-000001",
                filed="2026-10-20",
            )
        ],
    )
    store.put_fundamental(
        conn,
        sym,
        "profile",
        [{"symbol": sym, "sector": "Technology"}],
        NOW.isoformat(timespec="seconds"),
    )
    conn.commit()
    conn.close()

    put = api_client.put(f"/api/valuation/dossiers/{sym}", json=_sample_dossier(sym))
    assert put.status_code == 201

    # Remove from watchlist -> must NOT delete dossier, facts, fundamentals, or bars.
    assert api_client.delete(f"/api/watchlist/{sym}").status_code == 204
    assert api_client.get(f"/api/valuation/dossiers/{sym}").status_code == 200

    conn = connect()
    assert store.watchlist_entry(conn, sym) is None
    assert store.get_active_dossier(conn, sym) is not None
    assert len(store.get_financial_facts(conn, sym)) == 1
    assert "profile" in store.get_fundamentals(conn, sym)
    assert store.has_bars(conn, sym) is True
    conn.close()


def test_watchlist_rejects_known_db_etf_and_request_caps(api_client):
    conn = connect()
    store.upsert_instrument(conn, "ETFX", "etf", "Synthetic ETF")
    conn.commit()
    conn.close()

    res = api_client.post("/api/watchlist", json={"symbol": "ETFX", "kind": "stock"})
    assert res.status_code == 409

    # Max 5 symbols cap + empty list + unknown extra field -> 422.
    assert (
        api_client.post(
            "/api/data/refresh/symbols",
            json={"symbols": ["S1", "S2", "S3", "S4", "S5", "S6"]},
        ).status_code
        == 422
    )
    assert api_client.post("/api/data/refresh/symbols", json={"symbols": []}).status_code == 422
    assert (
        api_client.post(
            "/api/data/refresh/symbols",
            json={"symbols": ["SYMA"], "unexpected_field": True},
        ).status_code
        == 422
    )


def test_refresh_symbols_massive_first_validates_equity_backfills_bars_and_edgar(api_client):
    seen_yahoo: list[str] = []

    def massive_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v3/reference/tickers/SYMA":
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": {
                        "ticker": "SYMA",
                        "name": "Synthetic Alpha Corp",
                        "market": "stocks",
                        "type": "CS",
                        "active": True,
                    },
                },
            )
        elif path.startswith("/v2/aggs/ticker/SYMA/range/1/day/"):
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {
                            "t": _ts_ms("2026-11-03"),
                            "o": 98.0,
                            "h": 101.0,
                            "l": 97.5,
                            "c": 100.0,
                            "v": 250_000,
                        },
                        {
                            "t": _ts_ms("2026-11-04"),
                            "o": 100.5,
                            "h": 105.0,
                            "l": 100.0,
                            "c": 104.0,
                            "v": 300_000,
                        },
                    ],
                },
            )
        else:
            return httpx.Response(404)

    def yahoo_handler(request: httpx.Request) -> httpx.Response:
        seen_yahoo.append(str(request.url))
        return httpx.Response(429)

    app.dependency_overrides[get_optional_massive] = lambda: httpx.Client(
        base_url="https://api.massive.test", transport=httpx.MockTransport(massive_handler)
    )
    app.dependency_overrides[get_yahoo] = lambda: httpx.Client(
        base_url="https://yahoo.test", transport=httpx.MockTransport(yahoo_handler)
    )
    app.dependency_overrides[get_optional_edgar] = lambda: _edgar_client(
        "SYMA", 123456, "Synthetic Alpha Corp"
    )

    add_res = api_client.post("/api/watchlist", json={"symbol": "SYMA", "kind": "stock"})
    assert add_res.status_code == 201
    assert add_res.json() == {"symbol": "SYMA", "has_bars": False}

    ref_res = api_client.post(
        "/api/data/refresh/symbols",
        json={"symbols": [" syma "], "scopes": ["bars", "edgar"]},
    )
    assert ref_res.status_code == 200
    body = ref_res.json()
    assert len(body["results"]) == 1
    item = body["results"][0]
    assert item["symbol"] == "SYMA"
    assert item["status"] == "updated"
    assert item["validated_stock"] is True
    assert item["rolled_back"] is False
    assert item["instrument_type"] == "CS"
    assert item["name"] == "Synthetic Alpha Corp"
    assert item["bars_status"] == "updated"
    assert item["new_bars"] == 2
    assert item["edgar_status"] == "updated"
    assert item["edgar_facts"] == 1
    assert body["calendar_status"] == "skipped"
    # Massive-first must NOT touch Yahoo (cloud-safe against Yahoo 429).
    assert seen_yahoo == []

    conn = connect()
    assert store.instrument_name(conn, "SYMA") == "Synthetic Alpha Corp"
    assert store.has_bars(conn, "SYMA") is True
    assert len(store.get_financial_facts(conn, "SYMA")) == 1
    conn.close()


def test_refresh_symbols_massive_rejects_etf_and_404_with_safe_rollback(api_client):
    def massive_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v3/reference/tickers/ETFX":
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": {
                        "ticker": "ETFX",
                        "name": "Synthetic Fund ETF",
                        "market": "stocks",
                        "type": "ETF",
                        "active": True,
                    },
                },
            )
        else:
            return httpx.Response(404)

    app.dependency_overrides[get_optional_massive] = lambda: httpx.Client(
        base_url="https://api.massive.test", transport=httpx.MockTransport(massive_handler)
    )
    app.dependency_overrides[get_yahoo] = lambda: httpx.Client(
        base_url="https://yahoo.test", transport=httpx.MockTransport(lambda r: httpx.Response(429))
    )

    assert api_client.post("/api/watchlist", json={"symbol": "ETFX"}).status_code == 201
    assert api_client.post("/api/watchlist", json={"symbol": "BADZZ"}).status_code == 201

    res = api_client.post(
        "/api/data/refresh/symbols",
        json={"symbols": ["ETFX", "BADZZ", "SPY"], "scopes": ["bars", "edgar"]},
    )
    assert res.status_code == 200
    items = {item["symbol"]: item for item in res.json()["results"]}

    assert items["ETFX"]["status"] == "rejected"
    assert items["ETFX"]["validated_stock"] is False
    assert items["ETFX"]["rolled_back"] is True
    assert items["ETFX"]["instrument_type"] == "ETF"

    assert items["BADZZ"]["status"] == "rejected"
    assert items["BADZZ"]["validated_stock"] is False
    assert items["BADZZ"]["rolled_back"] is True

    assert items["SPY"]["status"] == "rejected"
    assert items["SPY"]["validated_stock"] is False
    assert items["SPY"]["rolled_back"] is False

    conn = connect()
    assert store.watchlist_entry(conn, "ETFX") is None
    assert store.instrument_kind(conn, "ETFX") == "etf"
    assert store.watchlist_entry(conn, "BADZZ") is None
    assert store.instrument_exists(conn, "BADZZ") is False
    conn.close()

    # Re-adding ETFX is now blocked immediately at POST /api/watchlist (409).
    assert api_client.post("/api/watchlist", json={"symbol": "ETFX"}).status_code == 409


def test_refresh_symbols_yahoo_fallback_and_no_rollback_on_429(api_client):
    def yahoo_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/SYMB"):
            return httpx.Response(200, json=_yahoo_chart("EQUITY", "Synthetic Beta"))
        elif path.endswith("/ETFY"):
            return httpx.Response(200, json=_yahoo_chart("ETF", "Synthetic Beta ETF"))
        elif path.endswith("/RLIM"):
            return httpx.Response(429)
        else:
            return httpx.Response(404)

    app.dependency_overrides[get_optional_massive] = lambda: None
    app.dependency_overrides[get_optional_edgar] = lambda: None
    app.dependency_overrides[get_yahoo] = lambda: httpx.Client(
        base_url="https://yahoo.test", transport=httpx.MockTransport(yahoo_handler)
    )

    for sym in ("SYMB", "ETFY", "RLIM"):
        assert api_client.post("/api/watchlist", json={"symbol": sym}).status_code == 201

    conn = connect()
    resp = refresh_single_symbols(
        conn,
        ["SYMB", "ETFY", "RLIM"],
        NOW,
        scopes=["bars", "edgar"],
        massive_http=None,
        yahoo_http=httpx.Client(
            base_url="https://yahoo.test", transport=httpx.MockTransport(yahoo_handler)
        ),
        edgar_http=None,
        yahoo_limiter=_fast_yahoo_limiter(),
        yahoo_backoff_seconds=(),
    )
    items = {item.symbol: item for item in resp.results}

    # SYMB validated & updated; EDGAR gracefully skipped when unconfigured.
    assert items["SYMB"].status == "updated"
    assert items["SYMB"].validated_stock is True
    assert items["SYMB"].bars_status == "updated"
    assert items["SYMB"].new_bars == 2
    assert items["SYMB"].edgar_status == "skipped"
    assert items["SYMB"].name == "Synthetic Beta"

    # ETFY rolled back and re-classified as ETF.
    assert items["ETFY"].status == "rejected"
    assert items["ETFY"].rolled_back is True
    assert store.watchlist_entry(conn, "ETFY") is None
    assert store.instrument_kind(conn, "ETFY") == "etf"

    # RLIM hit Yahoo 429 -> failed, MUST NOT roll back from watchlist!
    assert items["RLIM"].status == "failed"
    assert items["RLIM"].rolled_back is False
    assert store.watchlist_entry(conn, "RLIM") is not None
    assert store.instrument_kind(conn, "RLIM") == "stock"
    conn.close()


def test_refresh_symbols_skips_reference_lookup_when_stock_already_has_bars_and_runs_calendar(
    api_client,
):
    ref_calls: list[str] = []

    def massive_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/v3/reference/tickers/"):
            ref_calls.append(request.url.path)
            return httpx.Response(500)
        elif request.url.path.startswith("/v2/aggs/ticker/SYMC/range/1/day/"):
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {
                            "t": _ts_ms("2026-11-02"),
                            "o": 49.0,
                            "h": 50.5,
                            "l": 48.5,
                            "c": 50.0,
                            "v": 100_000,
                        },
                        {
                            "t": _ts_ms("2026-11-03"),
                            "o": 50.0,
                            "h": 52.0,
                            "l": 49.5,
                            "c": 51.0,
                            "v": 120_000,
                        },
                    ],
                },
            )
        else:
            return httpx.Response(404)

    def nasdaq_handler(request: httpx.Request) -> httpx.Response:
        date_param = request.url.params.get("date")
        if date_param == "2026-11-05":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "rows": [
                            {
                                "symbol": "SYMC",
                                "time": "time-after-hours",
                                "epsForecast": "$1.20",
                            }
                        ]
                    }
                },
            )
        else:
            return httpx.Response(200, json={"data": {"rows": []}})

    conn = connect()
    store.upsert_instrument(conn, "SYMC", "stock", "Synthetic Gamma")
    store.upsert_bars(
        conn,
        "SYMC",
        [Bar("2026-11-02", 49.0, 50.5, 48.5, 50.0, 100_000.0)],
        "massive",
        NOW.isoformat(timespec="seconds"),
    )
    conn.commit()
    conn.close()

    app.dependency_overrides[get_optional_massive] = lambda: httpx.Client(
        base_url="https://api.massive.test", transport=httpx.MockTransport(massive_handler)
    )
    app.dependency_overrides[get_nasdaq] = lambda: httpx.Client(
        base_url="https://api.nasdaq.com", transport=httpx.MockTransport(nasdaq_handler)
    )

    res = api_client.post(
        "/api/data/refresh/symbols",
        json={"symbols": ["SYMC"], "scopes": ["bars", "calendar"]},
    )
    assert res.status_code == 200
    body = res.json()
    assert ref_calls == []
    assert body["results"][0]["status"] == "updated"
    assert body["results"][0]["new_bars"] == 1
    assert body["calendar_status"] == "updated"
    assert body["calendar_count"] == 1


def test_refresh_symbols_massive_429_does_not_rollback_watchlist(api_client):
    app.dependency_overrides[get_optional_massive] = lambda: httpx.Client(
        base_url="https://api.massive.test",
        transport=httpx.MockTransport(lambda r: httpx.Response(429)),
    )
    assert api_client.post("/api/watchlist", json={"symbol": "SYMD"}).status_code == 201

    res = api_client.post(
        "/api/data/refresh/symbols",
        json={"symbols": ["SYMD"], "scopes": ["bars"]},
    )
    assert res.status_code == 200
    item = res.json()["results"][0]
    assert item["status"] == "failed"
    assert item["validated_stock"] is False
    assert item["rolled_back"] is False

    conn = connect()
    assert store.watchlist_entry(conn, "SYMD") is not None
    assert store.instrument_kind(conn, "SYMD") == "stock"
    conn.close()


def test_refresh_symbols_preserves_index_watchlist_and_dossier_instruments(api_client):
    # SPX is in list='index' with 0 bars: must reject WITHOUT deleting from watchlist!
    res = api_client.post(
        "/api/data/refresh/symbols",
        json={"symbols": ["SPX"], "scopes": ["bars"]},
    )
    assert res.status_code == 200
    item = res.json()["results"][0]
    assert item["status"] == "rejected"
    assert item["rolled_back"] is False

    conn = connect()
    entry = store.watchlist_entry(conn, "SPX")
    assert entry is not None and entry["list"] == "index"
    conn.close()

    # An instrument with an active dossier must NEVER be deleted by delete_orphan_instrument
    # even if a 404 lookup happens on a 0-bar stock.
    sym = "DOSS"
    assert api_client.post("/api/watchlist", json={"symbol": sym}).status_code == 201
    assert (
        api_client.put(f"/api/valuation/dossiers/{sym}", json=_sample_dossier(sym)).status_code
        == 201
    )

    app.dependency_overrides[get_optional_massive] = lambda: httpx.Client(
        base_url="https://api.massive.test",
        transport=httpx.MockTransport(lambda r: httpx.Response(404)),
    )
    res2 = api_client.post(
        "/api/data/refresh/symbols",
        json={"symbols": [sym], "scopes": ["bars"]},
    )
    assert res2.status_code == 200
    assert res2.json()["results"][0]["status"] == "rejected"
    assert res2.json()["results"][0]["rolled_back"] is True

    conn = connect()
    assert store.watchlist_entry(conn, sym) is None
    assert store.instrument_exists(conn, sym) is True
    assert store.get_active_dossier(conn, sym) is not None
    conn.close()
