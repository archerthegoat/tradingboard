"""Screen and action endpoints against a temp database, a fake FMP and a fixed clock."""

from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app.actions.watchlist import ensure_fixed, seed_initial
from app.data import cboe, cftc, fred, shiller, squeezemetrics, store, yahoo
from app.db import connect
from app.deps import get_cboe, get_cftc, get_cnbc, get_fred, get_now, get_shiller, get_yahoo
from app.domain.bars import Bar
from app.main import app
from app.universe import INITIAL_WATCH, TRACKED
from tests.test_fred import CSV, fake_fred

# Wednesday 2026-11-04 21:00 New York: that week is still in progress.
NOW = datetime(2026, 11, 5, 2, 0, tzinfo=UTC)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "test.sqlite"))
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def seed_bars(symbol: str, kind: str, closes: list[tuple[str, float]]) -> None:
    conn = connect()
    store.upsert_instrument(conn, symbol, kind, None)
    store.upsert_bars(
        conn, symbol, [Bar(d, c, c + 1, c - 1, c, None) for d, c in closes], "fmp", "t"
    )
    conn.commit()
    conn.close()


def screen(client) -> dict[str, list[dict]]:
    body = client.get("/api/screens/watchlist").json()
    return {s["key"]: s["rows"] for s in body["lists"]}


def symbols(client, key: str) -> list[str]:
    return [r["symbol"] for r in screen(client)[key]]


def add(client, symbol: str, holding: bool = False):
    return client.post("/api/watchlist", json={"symbol": symbol, "holding": holding})


def test_two_lists_exist_on_startup(client):
    body = client.get("/api/screens/watchlist").json()
    assert [(s["key"], s["title"]) for s in body["lists"]] == [
        ("portfolio", "持仓 Portfolio"),
        ("plan", "待买计划 Plan"),
        ("watch", "旧观察池 Watch"),
        ("index", "基准指数 Index"),
    ]
    assert symbols(client, "index") == ["SPX", "NDX", "VIX"]
    assert symbols(client, "portfolio") == []
    assert symbols(client, "plan") == []
    assert symbols(client, "watch") == []


def test_initial_watch_seed_has_zero_personal_holdings(tmp_path, monkeypatch):
    assert INITIAL_WATCH
    assert all(holding is False for _, _, holding in INITIAL_WATCH)
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "seed.sqlite"))
    conn = connect()
    try:
        ensure_fixed(conn, NOW)
        seed_initial(conn, NOW)
        rows = store.watchlist_rows(conn)
    finally:
        conn.close()
    watch_rows = [r for r in rows if r["list"] == "watch"]
    assert [r["symbol"] for r in watch_rows] == [sym for sym, _, _ in INITIAL_WATCH]
    assert all(r["holding"] == 0 for r in rows)


def test_add_mark_holding_star_and_remove(client):
    assert add(client, " mu ").json() == {"symbol": "MU", "has_bars": False}
    assert add(client, "MU").status_code == 409
    assert add(client, "bad sym").status_code == 422
    assert add(client, "STOCK_SYNTH", holding=True).status_code == 422

    # Personal `holding=True` mutation is retired in v4 (HTTP 422); `starred` remains mutable.
    assert (
        client.patch("/api/watchlist/MU", json={"holding": True, "starred": True}).status_code
        == 422
    )
    assert client.patch("/api/watchlist/MU", json={"starred": True}).status_code == 204
    (row,) = screen(client)["watch"]
    assert (row["symbol"], row["holding"], row["starred"], row["editable"]) == (
        "MU",
        False,
        True,
        True,
    )

    assert client.delete("/api/watchlist/MU").status_code == 204
    assert client.delete("/api/watchlist/MU").status_code == 404


def test_watch_list_preserves_insertion_order_and_rejects_holding(client):
    assert add(client, "AVGO").status_code == 201
    assert add(client, "AMD", holding=True).status_code == 422
    assert add(client, "AMD").status_code == 201
    assert add(client, "TSLA").status_code == 201
    assert add(client, "NVDA").status_code == 201
    assert symbols(client, "watch") == ["AVGO", "AMD", "TSLA", "NVDA"]


def test_watchlist_add_rejects_non_stock_etf_and_index(client):
    assert client.post("/api/watchlist", json={"symbol": "PLTR", "kind": "etf"}).status_code == 409
    assert add(client, "SMH").status_code == 409
    assert add(client, "SPY").status_code == 409
    assert add(client, "SPX").status_code == 409
    assert add(client, "VIX9D").status_code == 409
    assert symbols(client, "watch") == []


def test_index_list_cannot_be_edited_except_star(client):
    assert client.delete("/api/watchlist/SPX").status_code == 409
    assert client.patch("/api/watchlist/SPX", json={"holding": True}).status_code == 422
    assert client.patch("/api/watchlist/SPX", json={"starred": True}).status_code == 204


def test_watchlist_row_shows_latest_close_and_change(client):
    seed_bars("SPX", "index", [("2026-11-03", 100.0), ("2026-11-04", 110.0)])
    row = screen(client)["index"][0]
    assert (row["symbol"], row["close"], row["as_of"]) == ("SPX", 110.0, "2026-11-04")
    assert row["change_pct"] == pytest.approx(10.0)
    assert "role" not in row and "level" not in row


def test_retired_legacy_v1_routes_are_absent_from_openapi(client):
    paths = set(app.openapi()["paths"])
    retired = {
        "/api/screens/plan",
        "/api/plan/{symbol}",
        "/api/plan/{symbol}/mark",
        "/api/screens/decisions",
        "/api/screens/news",
        "/api/screens/backtest",
        "/api/backtest/{rule}",
        "/api/screens/analysis",
        "/api/analysis/{subject}",
        "/api/screens/chart",
        "/api/valuation/{symbol}/events",
        "/api/valuation/rebuild",
    }
    assert paths.isdisjoint(retired)
    assert {
        "/api/screens/market",
        "/api/screens/breadth",
        "/api/screens/volatility",
        "/api/screens/sectors",
        "/api/screens/momentum",
        "/api/screens/valuation",
        "/api/screens/radar",
        "/api/screens/search-index",
        "/api/screens/research-inbox",
        "/api/valuation/calc",
        "/api/events",
        "/api/strategies/combine",
        "/api/news/briefs",
        "/api/news/metrics",
        "/api/watchlist/sync",
        "/api/watchlist/triggers",
    } <= paths


def test_v7_readonly_news_triggers_and_research_inbox_smoke(client, monkeypatch):
    monkeypatch.delenv("TB_RESEARCH_INBOX_DIR", raising=False)

    briefs_res = client.get("/api/news/briefs")
    assert briefs_res.status_code == 200
    briefs_body = briefs_res.json()
    assert briefs_body["schema_version"] == "tb.news.briefs/1"
    assert isinstance(briefs_body["items"], list)
    assert briefs_body["count"] == len(briefs_body["items"])

    triggers_res = client.get("/api/watchlist/triggers")
    assert triggers_res.status_code == 200
    triggers_body = triggers_res.json()
    assert isinstance(triggers_body["items"], list)

    inbox_res = client.get("/api/screens/research-inbox")
    assert inbox_res.status_code == 200
    inbox_body = inbox_res.json()
    assert inbox_body["schema_version"] == "tb.research_inbox/1"
    assert inbox_body["oos_accessed"] is False
    assert isinstance(inbox_body["days"], list)
    assert isinstance(inbox_body["promote_ready_cards"], list)


def _yahoo_chart_payload(day_epochs: list[tuple[int, float]]) -> dict:
    return {
        "chart": {
            "result": [
                {
                    "meta": {"exchangeTimezoneName": "America/New_York"},
                    "timestamp": [ts for ts, _ in day_epochs],
                    "indicators": {
                        "quote": [
                            {
                                "open": [c for _, c in day_epochs],
                                "high": [c + 1.0 for _, c in day_epochs],
                                "low": [c - 1.0 for _, c in day_epochs],
                                "close": [c for _, c in day_epochs],
                                "volume": [1000 for _ in day_epochs],
                            }
                        ]
                    },
                }
            ],
            "error": None,
        }
    }


def _fast_yahoo_limiter() -> yahoo.YahooRateLimiter:
    return yahoo.YahooRateLimiter(
        rate_per_sec=100_000.0, jitter_fraction=0.0, sleeper=lambda _: None
    )


def test_refresh_works_without_fmp_key_and_updates_status_freshness(client, monkeypatch):
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    monkeypatch.setattr(yahoo, "RATE_LIMITER", _fast_yahoo_limiter())
    monkeypatch.setattr("app.actions.refresh.longbridge.fetch_daily", lambda *a, **kw: [])
    day_ts = int(datetime(2026, 11, 4, 21, 0, tzinfo=UTC).timestamp())

    def fake_yahoo(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_yahoo_chart_payload([(day_ts, 100.0)]))

    app.dependency_overrides[get_yahoo] = lambda: httpx.Client(
        base_url="https://yahoo.test", transport=httpx.MockTransport(fake_yahoo)
    )
    app.dependency_overrides[get_fred] = lambda: fake_fred({"VXVCLS": CSV}, [])
    app.dependency_overrides[get_cboe] = lambda: httpx.Client(
        base_url="https://cboe.test",
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                text=(
                    "DATE,SKEW\n11/04/2026,142.5\n"
                    if r.url.path.endswith("SKEW_History.csv")
                    else "DATE,VVIX\n11/04/2026,101.2\n"
                    if r.url.path.endswith("VVIX_History.csv")
                    else "DATE,OPEN,HIGH,LOW,CLOSE\n11/04/2026,18,19,17,18.5\n"
                ),
            )
        ),
    )
    app.dependency_overrides[get_cftc] = lambda: httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                json=[
                    {
                        "report_date_as_yyyy_mm_dd": "2026-11-03T00:00:00.000",
                        "noncomm_positions_long_all": "120000",
                        "noncomm_positions_short_all": "90000",
                    }
                ],
            )
        )
    )
    app.dependency_overrides[get_cnbc] = lambda: httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(503))
    )
    app.dependency_overrides[get_shiller] = lambda: httpx.Client(
        base_url="https://shiller.test",
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, text="Date,SP500,PE10\n2026-09-01,6500,36.5\n")
        ),
    )
    monkeypatch.setattr(
        "app.actions.refresh.squeezemetrics.client",
        lambda: httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    text="date,price,dix,gex\n2026-11-04,5800.0,0.43,5070000000\n",
                )
            )
        ),
    )
    response = client.post("/api/data/refresh")
    assert response.status_code == 200
    status = client.get("/api/status").json()
    assert status["as_of"] == "2026-11-04"
    assert status["generated_at"].startswith("2026-11-05")
    assert status["freshness"]["expected_session"] == "2026-11-04"
    assert [g["key"] for g in status["freshness"]["groups"]] == [
        "bars",
        "macro",
        "iv",
        "positioning",
        "fundamentals",
    ]


def test_refresh_covers_lists_tracked_symbols_and_fred_series(client, monkeypatch):
    add(client, "MU")
    monkeypatch.setattr(yahoo, "RATE_LIMITER", _fast_yahoo_limiter())
    spx_ts = int(datetime(2010, 1, 4, 21, 0, tzinfo=UTC).timestamp())

    def fake_yahoo_handler(request: httpx.Request) -> httpx.Response:
        ticker = request.url.path.rsplit("/", 1)[-1]
        if ticker == "^GSPC":
            return httpx.Response(200, json=_yahoo_chart_payload([(spx_ts, 1132.99)]))
        return httpx.Response(200, json={"chart": {"result": [], "error": None}})

    def fake_cboe_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("SKEW_History.csv"):
            return httpx.Response(200, text="DATE,SKEW\n11/04/2026,142.5\n")
        if request.url.path.endswith("VVIX_History.csv"):
            return httpx.Response(200, text="DATE,VVIX\n11/04/2026,101.2\n")
        return httpx.Response(200, text="DATE,OPEN,HIGH,LOW,CLOSE\n11/04/2026,18,19,17,18.5\n")

    def fake_cftc_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "report_date_as_yyyy_mm_dd": "2026-11-03T00:00:00.000",
                    "noncomm_positions_long_all": "120000",
                    "noncomm_positions_short_all": "90000",
                }
            ],
        )

    app.dependency_overrides[get_yahoo] = lambda: httpx.Client(
        base_url="https://yahoo.test", transport=httpx.MockTransport(fake_yahoo_handler)
    )
    app.dependency_overrides[get_fred] = lambda: fake_fred({"VXVCLS": CSV}, [])
    app.dependency_overrides[get_cboe] = lambda: httpx.Client(
        base_url="https://cboe.test", transport=httpx.MockTransport(fake_cboe_handler)
    )
    app.dependency_overrides[get_cftc] = lambda: httpx.Client(
        transport=httpx.MockTransport(fake_cftc_handler)
    )
    app.dependency_overrides[get_cnbc] = lambda: httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(503))
    )
    app.dependency_overrides[get_shiller] = lambda: httpx.Client(
        base_url="https://shiller.test",
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, text="Date,SP500,PE10\n2026-09-01,6500,36.5\n")
        ),
    )
    monkeypatch.setattr("app.actions.refresh.longbridge.fetch_daily", lambda *a, **kw: [])
    monkeypatch.setattr(
        "app.actions.refresh.squeezemetrics.client",
        lambda: httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    text="date,price,dix,gex\n2026-11-04,5800.0,0.43,5070000000\n",
                )
            )
        ),
    )
    body = client.post("/api/data/refresh").json()
    by_symbol = {r["symbol"]: r for r in body["results"]}
    expected = (
        {"SPX", "NDX", "VIX", "MU"}
        | set(fred.SERIES)
        | {shiller.SERIES_KEY}
        | set(squeezemetrics.SERIES)
        | set(cboe.SERIES)
        | {f"COT_{sym}" for sym in cftc.CONTRACTS}
        | {s for s, _, _ in TRACKED}
    )
    assert set(by_symbol) == expected
    assert by_symbol["VIX3M"]["status"] == "updated"
    assert by_symbol[shiller.SERIES_KEY]["status"] == "updated"
    assert by_symbol[squeezemetrics.GEX_KEY]["status"] == "updated"
    assert by_symbol["CBOE_VIX9D"]["status"] == "updated"
    assert by_symbol["COT_GC"]["status"] == "updated"
    assert by_symbol["COT_ZN"]["status"] == "updated"
    assert by_symbol["COT_DX"]["status"] == "updated"
    assert by_symbol["SPX"]["status"] == "updated"
    assert (by_symbol["XLK"]["status"], by_symbol["XLK"]["message"]) == (
        "failed",
        "Yahoo 没有返回有效收盘数据",
    )
