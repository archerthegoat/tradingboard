"""FMP refresh against a mocked transport; response shapes match the live API (2026-11-06)."""

import plistlib
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.actions import refresh
from app.actions.refresh import refresh_symbols
from app.actions.watchlist import ensure_fixed
from app.data import fmp, longbridge, store
from app.data.fmp import Holding
from app.db import connect
from app.domain.bars import Bar

# Friday 2026-11-06 10:00 New York: the 11-06 session is still open.
NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


def fmp_row(symbol: str, date: str, close: float, volume: int = 1000) -> dict:
    return {
        "symbol": symbol,
        "date": date,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "volume": volume,
        "change": 0,
        "changePercent": 0,
        "vwap": close,
    }


class FakeFmp:
    """Serves descending daily rows per provider symbol and records requests."""

    def __init__(
        self,
        daily: dict[str, list[dict]],
        names: dict[str, str] | None = None,
        holdings: dict[str, list[dict]] | None = None,
    ):
        self.daily = daily
        self.names = names or {}
        self.holdings = holdings or {}
        self.requests: list[httpx.Request] = []
        self.fail: set[str] = set()
        self.not_found: set[str] = set()
        self.limited: set[str] = set()
        self.drop_once: set[str] = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.endswith("/earnings-calendar"):
            return httpx.Response(200, json=[])
        symbol = request.url.params["symbol"]
        if symbol in self.drop_once:
            self.drop_once.discard(symbol)
            raise httpx.ConnectError("Server disconnected without sending a response.")
        if symbol in self.limited:
            return httpx.Response(429, json={"Error Message": "Limit Reach"})
        else:
            pass
        if symbol in self.not_found:
            return httpx.Response(404, json={"Error Message": "Not Found"})
        else:
            pass
        if symbol in self.fail:
            return httpx.Response(500, json={"Error Message": "boom"})
        if request.url.path.endswith("/etf/holdings"):
            return httpx.Response(200, json=self.holdings.get(symbol, []))
        if request.url.path.endswith("/profile"):
            return httpx.Response(200, json=[{"companyName": self.names.get(symbol)}])
        if request.url.path.endswith("/commitment-of-traders-report"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/symbol-positions-summary"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/insider-trading/search"):
            return httpx.Response(200, json=[])
        start, end = request.url.params["from"], request.url.params["to"]
        rows = [r for r in self.daily.get(symbol, []) if start <= r["date"] <= end]
        return httpx.Response(200, json=sorted(rows, key=lambda r: r["date"], reverse=True))

    def client(self) -> httpx.Client:
        return httpx.Client(
            base_url="https://fmp.test/stable", transport=httpx.MockTransport(self.handler)
        )

    def daily_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if "historical-price-eod" in r.url.path]


@pytest.fixture
def conn():
    c = connect(":memory:")
    try:
        yield c
    finally:
        c.close()


@pytest.fixture(autouse=True)
def _fast_rate_limits(monkeypatch):
    monkeypatch.setattr(
        fmp,
        "RATE_LIMITER",
        fmp.TokenBucket(rate_per_sec=1000.0, capacity=1000.0, sleeper=lambda _: None),
    )
    monkeypatch.setattr(refresh, "SPX_LB_REQUEST_DELAY", 0.0)


def seed(conn, symbol: str, kind: str, name: str | None, bars: list[tuple[str, float]]):
    store.upsert_instrument(conn, symbol, kind, name)
    store.upsert_bars(
        conn, symbol, [Bar(d, c, c, c, c, 1.0) for d, c in bars], "legacy:test", "2026-11-01T00:00Z"
    )
    conn.commit()


def test_new_symbol_gets_full_history_and_name(conn):
    store.upsert_instrument(conn, "NVDA", "stock", None)
    fmp = FakeFmp(
        {"NVDA": [fmp_row("NVDA", "2010-01-04", 4.6), fmp_row("NVDA", "2026-11-05", 190.0)]},
        names={"NVDA": "NVIDIA Corporation"},
    )

    (result,) = refresh_symbols(conn, fmp.client(), ["NVDA"], now=NOW)

    assert (result.status, result.new_bars) == ("updated", 2)
    assert fmp.daily_requests()[0].url.params["from"] == "2010-01-01"
    assert [b.date for b in store.get_bars(conn, "NVDA")] == ["2010-01-04", "2026-11-05"]
    assert conn.execute("SELECT name FROM instruments WHERE symbol='NVDA'").fetchone()[0] == (
        "NVIDIA Corporation"
    )


def test_fmp_quota_uses_longbridge_for_the_same_listing(conn, monkeypatch):
    store.upsert_instrument(conn, "NVDA", "stock", "NVIDIA")
    fmp = FakeFmp({})
    fmp.limited.add("NVDA")
    monkeypatch.setattr(
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: [Bar("2026-11-05", 1, 1, 1, 190.0, 10)],
    )

    (result,) = refresh_symbols(conn, fmp.client(), ["NVDA"], now=NOW)

    assert (result.status, result.new_bars) == ("updated", 1)
    assert store.get_bars(conn, "NVDA")[-1].close == 190.0
    source = conn.execute(
        "SELECT source FROM daily_bars WHERE symbol='NVDA' ORDER BY date DESC LIMIT 1"
    ).fetchone()[0]
    assert source == "longbridge"


def test_fmp_quota_keeps_the_error_when_longbridge_has_no_listing(conn, monkeypatch):
    store.upsert_instrument(conn, "US10Y", "rate", "10年")
    fmp = FakeFmp({})
    fmp.limited.add("^TNX")
    monkeypatch.setattr(refresh.longbridge, "fetch_daily", lambda symbol, start, end: [])

    (result,) = refresh_symbols(conn, fmp.client(), ["US10Y"], now=NOW)

    assert result.status == "failed"
    assert "429" in (result.message or "")


def test_fmp_empty_falls_back_to_longbridge_for_new_listing(conn, monkeypatch):
    store.upsert_instrument(conn, "ANT", "stock", "ANT")
    fmp = FakeFmp({})
    monkeypatch.setattr(
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: [
            Bar("2026-11-05", 20.0, 21.5, 19.8, 21.0, 12000),
            Bar("2026-11-06", 21.0, 22.0, 20.5, 21.8, 5000),
        ],
    )

    (result,) = refresh_symbols(conn, fmp.client(), ["ANT"], now=NOW)

    assert (result.status, result.new_bars) == ("updated", 1)
    assert [b.date for b in store.get_bars(conn, "ANT")] == ["2026-11-05"]
    source = conn.execute(
        "SELECT source FROM daily_bars WHERE symbol='ANT' ORDER BY date DESC LIMIT 1"
    ).fetchone()[0]
    assert source == "longbridge"


def test_fmp_404_falls_back_to_longbridge_for_new_listing(conn, monkeypatch):
    store.upsert_instrument(conn, "ANT", "stock", "ANT")
    fmp = FakeFmp({})
    fmp.not_found.add("ANT")
    monkeypatch.setattr(
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: [Bar("2026-11-05", 20.0, 21.5, 19.8, 21.0, 12000)],
    )

    (result,) = refresh_symbols(conn, fmp.client(), ["ANT"], now=NOW)

    assert (result.status, result.new_bars) == ("updated", 1)
    source = conn.execute(
        "SELECT source FROM daily_bars WHERE symbol='ANT' ORDER BY date DESC LIMIT 1"
    ).fetchone()[0]
    assert source == "longbridge"


def test_fmp_404_skips_longbridge_when_symbol_has_no_listing(conn, monkeypatch):
    store.upsert_instrument(conn, "US10Y", "rate", "10年")
    fmp = FakeFmp({})
    fmp.not_found.add("^TNX")
    called = False

    def fail_if_called(symbol, start, end):
        nonlocal called
        called = True
        return []

    monkeypatch.setattr(refresh.longbridge, "fetch_daily", fail_if_called)

    (result,) = refresh_symbols(conn, fmp.client(), ["US10Y"], now=NOW)

    assert called is False
    assert result.status == "failed"
    assert "404" in (result.message or "")


def test_longbridge_auth_failure_reports_hint_and_continues_other_symbols(conn, monkeypatch):
    store.upsert_instrument(conn, "ANT", "stock", "ANT")
    seed(conn, "AMD", "stock", "AMD", [("2010-01-04", 9.0), ("2026-11-03", 450.0)])
    fmp = FakeFmp({"AMD": [fmp_row("AMD", "2026-11-05", 455.0)]})

    def expired_cli(args: list[str]) -> str:
        raise RuntimeError("Authentication failed: Token refresh request failed")

    monkeypatch.setattr(refresh.longbridge, "run_cli", expired_cli)

    ant, amd = refresh_symbols(conn, fmp.client(), ["ANT", "AMD"], now=NOW)

    assert ant.status == "failed"
    assert "longbridge_auth_required" in (ant.message or "")
    assert "longbridge auth login" in (ant.message or "")
    assert (amd.status, amd.new_bars) == ("updated", 1)


def test_longbridge_fetch_daily_distinguishes_auth_from_other_cli_errors(monkeypatch):
    def auth_fail(args: list[str]) -> str:
        raise RuntimeError("Authentication failed: Token refresh request failed")

    with pytest.raises(longbridge.AuthError):
        longbridge.fetch_daily("ANT", "2026-11-01", "2026-11-05", run=auth_fail)

    def other_fail(args: list[str]) -> str:
        raise RuntimeError("symbol not found")

    assert longbridge.fetch_daily("ANT", "2026-11-01", "2026-11-05", run=other_fail) == []

    monkeypatch.setenv("LONGBRIDGE", "/nonexistent/longbridge-cli")
    assert longbridge.fetch_daily("ANT", "2026-11-01", "2026-11-05") == []


def test_longbridge_run_cli_raises_auth_error_on_expired_token(monkeypatch):
    class Expired:
        returncode = 1
        stderr = "Error: Authentication failed: Token refresh request failed"
        stdout = ""

    monkeypatch.setattr(longbridge.subprocess, "run", lambda *args, **kwargs: Expired())

    with pytest.raises(longbridge.AuthError, match="Authentication failed"):
        longbridge.run_cli(["kline", "history", "ANT.US"])


def test_longbridge_scale_break_does_not_replace_bars(conn, monkeypatch):
    seed(conn, "NVDA", "stock", "NVIDIA", [("2026-11-03", 100.0), ("2026-11-05", 100.0)])
    fmp = FakeFmp({})
    fmp.limited.add("NVDA")
    monkeypatch.setattr(
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: [
            Bar("2026-11-03", 1, 1, 1, 50.0, 1),
            Bar("2026-11-05", 1, 1, 1, 40.0, 1),
        ],
    )

    (result,) = refresh_symbols(conn, fmp.client(), ["NVDA"], now=NOW)

    assert result.status == "failed"
    assert result.message == "长桥和已存收盘不是同一尺度"
    assert store.get_bars(conn, "NVDA")[-1].close == 100.0


def test_long_history_only_fetches_recent_window(conn):
    seed(conn, "MU", "stock", "Micron", [("2010-01-04", 10.0), ("2026-11-03", 822.0)])
    fmp = FakeFmp({"MU": [fmp_row("MU", "2026-11-03", 822.0), fmp_row("MU", "2026-11-05", 656.39)]})

    (result,) = refresh_symbols(conn, fmp.client(), ["MU"], now=NOW)

    assert (result.status, result.new_bars) == ("updated", 1)
    assert fmp.daily_requests()[0].url.params["from"] == "2026-10-27"
    assert store.get_bars(conn, "MU")[-1].close == 656.39


def test_short_history_is_backfilled_from_the_standard_start(conn):
    seed(conn, "SPX", "index", "标普500指数", [("2025-10-29", 6800.0)])
    fmp = FakeFmp({"^GSPC": [fmp_row("^GSPC", "2010-01-04", 1132.99, volume=0)]})

    refresh_symbols(conn, fmp.client(), ["SPX"], now=NOW)

    assert fmp.daily_requests()[0].url.params["symbol"] == "^GSPC"
    assert fmp.daily_requests()[0].url.params["from"] == "2010-01-01"
    first = store.get_bars(conn, "SPX")[0]
    assert (first.date, first.volume) == ("2010-01-04", None)


def test_short_history_is_backfilled_only_once(conn):
    seed(conn, "XLC", "etf", "通信", [("2025-10-29", 100.0)])
    fmp = FakeFmp(
        {"XLC": [fmp_row("XLC", "2018-06-19", 50.0), fmp_row("XLC", "2026-11-05", 110.0)]}
    )

    refresh_symbols(conn, fmp.client(), ["XLC"], now=NOW)
    refresh_symbols(conn, fmp.client(), ["XLC"], now=NOW)

    assert [r.url.params["from"] for r in fmp.daily_requests()] == ["2010-01-01", "2026-10-29"]


def test_history_marked_complete_is_not_refetched_in_full(conn):
    seed(conn, "META", "stock", "Meta", [("2012-05-18", 38.0), ("2026-11-03", 600.0)])
    conn.execute("UPDATE instruments SET full_history_at = 'imported' WHERE symbol = 'META'")
    fmp = FakeFmp({"META": [fmp_row("META", "2026-11-05", 605.0)]})

    refresh_symbols(conn, fmp.client(), ["META"], now=NOW)

    assert fmp.daily_requests()[0].url.params["from"] == "2026-10-27"


def test_dashboard_symbols_use_provider_codes(conn):
    store.upsert_instrument(conn, "GOLD", "future", "黄金")
    fmp = FakeFmp({"GCUSD": [fmp_row("GCUSD", "2026-11-05", 4061.2)]})

    (result,) = refresh_symbols(conn, fmp.client(), ["GOLD"], now=NOW)

    assert result.status == "updated"
    assert fmp.daily_requests()[0].url.params["symbol"] == "GCUSD"


def test_session_still_open_in_new_york_is_not_stored(conn):
    seed(conn, "MU", "stock", "Micron", [("2010-01-04", 10.0), ("2026-11-05", 656.39)])
    fmp = FakeFmp({"MU": [fmp_row("MU", "2026-11-05", 656.39), fmp_row("MU", "2026-11-06", 600.0)]})

    (result,) = refresh_symbols(conn, fmp.client(), ["MU"], now=NOW)

    assert (result.status, result.new_bars) == ("unchanged", 0)
    assert store.get_bars(conn, "MU")[-1].date == "2026-11-05"


def test_revised_history_triggers_full_refetch(conn):
    seed(conn, "MU", "stock", "Micron", [("2010-01-04", 10.0), ("2026-11-03", 822.0)])
    fmp = FakeFmp({"MU": [fmp_row("MU", "2010-01-04", 5.0), fmp_row("MU", "2026-11-03", 411.0)]})

    (result,) = refresh_symbols(conn, fmp.client(), ["MU"], now=NOW)

    assert result.status == "revised"
    assert [r.url.params["from"] for r in fmp.daily_requests()] == ["2026-10-27", "2010-01-01"]
    assert [b.close for b in store.get_bars(conn, "MU")] == [5.0, 411.0]


def test_failure_keeps_existing_bars_and_other_symbols_continue(conn):
    seed(conn, "MU", "stock", "Micron", [("2010-01-04", 10.0), ("2026-11-03", 822.0)])
    seed(conn, "AMD", "stock", "AMD", [("2010-01-04", 9.0), ("2026-11-03", 450.0)])
    fmp = FakeFmp({"AMD": [fmp_row("AMD", "2026-11-05", 404.4)]})
    fmp.fail.add("MU")

    mu, amd = refresh_symbols(conn, fmp.client(), ["MU", "AMD"], now=NOW)

    assert mu.status == "failed" and mu.message
    assert [b.close for b in store.get_bars(conn, "MU")] == [10.0, 822.0]
    assert (amd.status, amd.new_bars) == ("updated", 1)


def test_dropped_connection_is_retried_once(conn, monkeypatch):
    monkeypatch.setattr(refresh, "RETRY_DELAY", 0)
    seed(conn, "XLV", "etf", "医疗", [("2010-01-04", 30.0), ("2026-11-04", 150.0)])
    fmp = FakeFmp({"XLV": [fmp_row("XLV", "2026-11-05", 151.0)]})
    fmp.drop_once.add("XLV")

    (result,) = refresh_symbols(conn, fmp.client(), ["XLV"], now=NOW)

    assert (result.status, result.new_bars) == ("updated", 1)
    assert len(fmp.daily_requests()) == 2


def holding_row(etf: str, asset: str, weight: float) -> dict:
    return {
        "symbol": etf,
        "asset": asset,
        "name": f"{asset} INC",
        "weightPercentage": weight,
        "updatedAt": "2026-11-06 17:56:45",
    }


def test_holdings_keep_the_largest_and_register_only_us_listings(conn):
    fmp = FakeFmp(
        {},
        holdings={
            "URA": [
                holding_row("URA", "CCO.TO", 22.1),
                holding_row("URA", "UEC", 4.1),
                holding_row("URA", "", 5.0),
                holding_row("URA", "BRK.B", 1.0),
            ]
        },
    )

    (result,) = refresh.refresh_holdings(conn, fmp.client(), ["URA"], NOW)

    assert (result.status, result.new_bars) == ("updated", 3)
    assert [r["asset"] for r in store.get_holdings(conn, "URA")] == ["CCO.TO", "UEC", "BRK.B"]
    assert store.instrument(conn, "UEC")["kind"] == "stock"
    assert store.instrument(conn, "CCO.TO") is None
    assert refresh.holding_stocks(conn, exclude=["BRK.B"]) == ["UEC"]


def test_holdings_are_refetched_at_most_weekly(conn):
    fmp = FakeFmp({}, holdings={"SMH": [holding_row("SMH", "NVDA", 21.0)]})
    refresh.refresh_holdings(conn, fmp.client(), ["SMH"], NOW)
    assert refresh.refresh_holdings(conn, fmp.client(), ["SMH"], NOW + timedelta(days=6)) == []
    (again,) = refresh.refresh_holdings(conn, fmp.client(), ["SMH"], NOW + timedelta(days=7))
    assert again.status == "updated"


def test_holdings_do_not_change_an_instrument_already_registered(conn):
    store.upsert_instrument(conn, "SMH", "etf", "半导体")
    fmp = FakeFmp({}, holdings={"XLK": [holding_row("XLK", "SMH", 2.0)]})
    refresh.refresh_holdings(conn, fmp.client(), ["XLK"], NOW)
    assert tuple(store.instrument(conn, "SMH")) == ("SMH", "半导体", "etf")


def test_capital_distribution_is_saved_per_session_and_failures_reported(conn):
    flow = longbridge.Flow("2026-11-06", 90.0, 62.0, 150.0, 105.0, 276.0, 320.0)

    def fetch(symbol: str) -> longbridge.Flow:
        if symbol == "XLE":
            raise RuntimeError("token expired")
        return flow

    xlk, xle = refresh.capture_flows(conn, ["XLK", "XLE"], NOW, fetch=fetch)

    assert (xlk.status, xle.status) == ("updated", "failed")
    assert "token expired" in xle.message
    assert store.large_net_flows(conn, "XLK") == [("2026-11-06", 28.0)]


def test_earnings_dates_are_stored_and_a_failed_fetch_keeps_them(conn):
    def ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {"symbol": "NVDA", "date": "2026-11-18", "epsEstimated": 1},
                {"date": "2026-11-18"},
            ],
        )

    http = httpx.Client(base_url="https://fmp.test/stable", transport=httpx.MockTransport(ok))
    refresh.refresh_earnings(conn, http, NOW)
    assert store.earnings_rows(conn) == [("NVDA", "2026-11-18")]

    def fail(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={})

    bad = httpx.Client(base_url="https://fmp.test/stable", transport=httpx.MockTransport(fail))
    refresh.refresh_earnings(conn, bad, NOW)
    assert store.earnings_rows(conn) == [("NVDA", "2026-11-18")]


def test_capital_cli_output_is_dated_by_the_new_york_session():
    text = (
        '{"symbol": "XLK.US", "timestamp": "2026-11-06T21:00:00Z",'
        ' "capital_in": {"large": "90531301.425", "medium": "1", "small": "2"},'
        ' "capital_out": {"large": "62372187.300", "medium": "3", "small": "4"}}\n\n'
        "New version 0.31.1 is available, run `longbridge update` to update.\n"
    )
    flow = longbridge.fetch_capital("XLK", run=lambda args: text)
    assert (flow.date, flow.large_in, flow.small_out) == ("2026-11-06", 90531301.425, 4.0)


def test_longbridge_supports_hyphenated_us_share_classes():
    assert longbridge.daily_symbol("BRK-B") == "BRK.B.US"
    assert longbridge.daily_symbol("BF-B") == "BF.B.US"
    assert longbridge.daily_symbol("BRK.B") == "BRK.B.US"
    assert longbridge.daily_symbol("CCO.TO") is None
    seen: list[list[str]] = []

    def fake_run(args: list[str]) -> str:
        seen.append(args)
        return (
            '{"symbol": "BRK.B.US", "timestamp": "2026-11-06T21:00:00Z",'
            ' "capital_in": {"large": "1", "medium": "0", "small": "0"},'
            ' "capital_out": {"large": "0", "medium": "0", "small": "0"}}'
        )

    longbridge.fetch_capital("BRK-B", run=fake_run)
    assert seen[0][1] == "BRK.B.US"


def test_fmp_429_circuit_breaker_skips_fmp_for_remaining_longbridge_symbols(conn, monkeypatch):
    store.upsert_instrument(conn, "NVDA", "stock", "NVIDIA")
    store.upsert_instrument(conn, "AAPL", "stock", "Apple")
    fmp = FakeFmp({})
    fmp.limited.update({"NVDA", "AAPL"})
    monkeypatch.setattr(
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: [Bar("2026-11-05", 10.0, 11.0, 9.0, 10.5, 100.0)],
    )

    nvda, aapl = refresh_symbols(conn, fmp.client(), ["NVDA", "AAPL"], now=NOW)

    assert (nvda.status, aapl.status) == ("updated", "updated")
    # Only the first symbol hit FMP 429; the second went straight to Longbridge.
    assert [r.url.params["symbol"] for r in fmp.daily_requests()] == ["NVDA"]


def test_refresh_spx_bars_skips_fresh_runs_parallel_longbridge_and_guards_scale(conn, monkeypatch):
    # SPY latest completed session is 2026-11-05.
    seed(conn, "SPY", "etf", "S&P 500", [("2026-11-05", 500.0)])
    # FRESH already has 260+ bars up through 2026-11-05 -> should be skipped without calling LB.
    fresh_days = [
        (datetime(2025, 1, 2, tzinfo=UTC) + timedelta(days=i)).date().isoformat()
        for i in range(260)
    ]
    fresh_days[-1] = "2026-11-05"
    seed(conn, "FRESH", "stock", "Fresh", [(d, 100.0) for d in fresh_days])
    # STALE is one day behind (2026-11-04) -> needs incremental update.
    stale_days = [*fresh_days[:-1]]
    seed(conn, "STALE", "stock", "Stale", [(d, 100.0) for d in stale_days])
    # SCALE is behind and Longbridge returns a 50% scale break -> must reject safely.
    seed(conn, "SCALE", "stock", "Scale", [("2026-11-04", 100.0)])

    called: list[str] = []

    def fake_lb(symbol: str, start: str, end: str) -> list[Bar]:
        called.append(symbol)
        if symbol == "AUTHX":
            raise longbridge.AuthError("token expired")
        if symbol == "SCALE":
            return [Bar("2026-11-04", 50.0, 50.0, 50.0, 50.0, 10.0)]
        return [
            Bar("2026-11-05", 101.0, 102.0, 100.0, 101.5, 5000.0),
            Bar("2026-11-06", 102.0, 103.0, 101.0, 102.5, 5000.0),  # incomplete -> filtered
        ]

    monkeypatch.setattr(refresh.longbridge, "fetch_daily", fake_lb)

    results = refresh.refresh_spx_bars(
        conn,
        None,
        NOW,
        symbols=["FRESH", "STALE", "BRK-B", "SCALE", "AUTHX"],
        source="longbridge",
        workers=2,
    )
    by_sym = {r.symbol: r for r in results}

    assert "FRESH" not in called
    assert (by_sym["FRESH"].status, by_sym["FRESH"].new_bars) == ("unchanged", 0)
    assert (by_sym["STALE"].status, by_sym["STALE"].new_bars) == ("updated", 1)
    assert (by_sym["BRK-B"].status, by_sym["BRK-B"].new_bars) == ("updated", 1)
    assert store.instrument_exists(conn, "BRK-B")
    assert [b.date for b in store.get_bars(conn, "BRK-B")] == ["2026-11-05"]
    assert by_sym["SCALE"].status == "failed" and "同一尺度" in (by_sym["SCALE"].message or "")
    assert by_sym["AUTHX"].status == "failed"
    assert "longbridge_auth_required" in (by_sym["AUTHX"].message or "")


def test_capture_flows_retries_connection_limit_skips_fresh_and_drops_baskets(conn, monkeypatch):
    monkeypatch.setattr(refresh, "FLOW_RETRY_DELAY", 0.0)
    seed(conn, "SPY", "etf", "S&P 500", [("2026-11-05", 500.0)])
    flow = longbridge.Flow("2026-11-05", 90.0, 62.0, 10.0, 5.0, 2.0, 1.0)
    store.upsert_flow(conn, "XLK", flow, "2026-11-05T22:00:00+00:00")
    conn.commit()

    attempts: dict[str, int] = {}

    def flaky_fetch(symbol: str) -> longbridge.Flow:
        attempts[symbol] = attempts.get(symbol, 0) + 1
        if symbol == "XLF" and attempts[symbol] == 1:
            raise RuntimeError("connections limitation is hit, limit = 10, online = 10")
        return flow

    # MEM is a custom basket (should be skipped); XLK already has 2026-11-05 flow (skipped)
    results = refresh.capture_flows(
        conn, ["XLK", "XLF", "MEM", "XLK"], NOW, fetch=flaky_fetch, workers=2
    )
    by_sym = {r.symbol: r for r in results}

    assert set(by_sym) == {"XLK", "XLF"}
    assert by_sym["XLK"].status == "unchanged" and "XLK" not in attempts
    assert by_sym["XLF"].status == "updated" and attempts["XLF"] == 2
    assert store.large_net_flows(conn, "XLF") == [("2026-11-05", 28.0)]


def test_fmp_200_empty_and_incomplete_only_falls_back_to_longbridge_for_ipo_new(conn, monkeypatch):
    """Synthetic IPO_NEW: FMP 200 + [] or incomplete-only bars fall back to Longbridge."""
    store.upsert_instrument(conn, "IPONW", "stock", "IPO_NEW")
    store.upsert_instrument(conn, "IPONB", "stock", "IPO_NEW_B")
    fmp = FakeFmp({"IPONB": [fmp_row("IPONB", "2026-11-06", 25.0)]})
    monkeypatch.setattr(
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: [
            Bar("2026-11-05", 24.0, 25.5, 23.5, 25.0, 15000.0),
            Bar("2026-11-06", 25.0, 26.0, 24.8, 25.4, 8000.0),
        ],
    )

    first, second = refresh_symbols(conn, fmp.client(), ["IPONW", "IPONB"], now=NOW)

    assert (first.status, first.new_bars) == ("updated", 1)
    assert (second.status, second.new_bars) == ("updated", 1)
    assert [b.date for b in store.get_bars(conn, "IPONW")] == ["2026-11-05"]
    assert [b.date for b in store.get_bars(conn, "IPONB")] == ["2026-11-05"]
    assert store.last_source(conn, "IPONW") == "longbridge"
    assert store.last_source(conn, "IPONB") == "longbridge"


def test_longbridge_scale_break_rejects_overlap_over_8pct_but_allows_real_15pct_move(
    conn, monkeypatch
):
    """Reject >8% overlap mismatch; allow real >15% single-day moves when overlap matches."""
    seed(conn, "STKA", "stock", "STOCK_A", [("2026-11-03", 100.0), ("2026-11-04", 100.0)])
    seed(conn, "STKB", "stock", "STOCK_B", [("2026-11-03", 100.0), ("2026-11-04", 100.0)])
    seed(conn, "STKC", "stock", "STOCK_C", [("2026-11-03", 100.0), ("2026-11-04", 100.0)])
    fmp = FakeFmp({})

    def fake_lb(symbol: str, start: str, end: str) -> list[Bar]:
        if symbol == "STKA":
            # Overlap day 2026-11-04 differs by 9% (>8%) -> must block.
            return [
                Bar("2026-11-04", 91.0, 92.0, 90.0, 91.0, 1000.0),
                Bar("2026-11-05", 92.0, 93.0, 91.0, 92.0, 1000.0),
            ]
        if symbol == "STKB":
            # Overlap matches (0.5% diff), next day surges +18% -> must allow.
            return [
                Bar("2026-11-04", 100.0, 101.0, 99.5, 100.5, 1000.0),
                Bar("2026-11-05", 105.0, 120.0, 104.0, 118.0, 5000.0),
            ]
        # STKC: overlap matches, next day drops -17% -> must allow.
        return [
            Bar("2026-11-04", 100.0, 101.0, 99.0, 100.0, 1000.0),
            Bar("2026-11-05", 90.0, 91.0, 81.0, 83.0, 6000.0),
        ]

    monkeypatch.setattr(refresh.longbridge, "fetch_daily", fake_lb)

    blocked, surge, crash = refresh_symbols(conn, fmp.client(), ["STKA", "STKB", "STKC"], now=NOW)

    assert blocked.status == "failed"
    assert blocked.message == "长桥和已存收盘不是同一尺度"
    assert [b.date for b in store.get_bars(conn, "STKA")] == ["2026-11-03", "2026-11-04"]

    assert (surge.status, surge.new_bars) == ("updated", 1)
    assert store.get_bars(conn, "STKB")[-1].close == 118.0

    assert (crash.status, crash.new_bars) == ("updated", 1)
    assert store.get_bars(conn, "STKC")[-1].close == 83.0


def test_daily_refresh_scope_skips_inactive_etf_holdings_and_cash_indexes(conn):
    """Daily bar scope skips inactive ETF holdings; daily flow scope includes top-10 SSGA tail
    holdings while still skipping rank > 10 holdings and cash indexes."""
    ensure_fixed(conn, NOW)
    store.upsert_instrument(conn, "STKA", "stock", "STOCK_A")
    store.insert_watchlist(conn, "STKA", "watch", False, NOW.isoformat(timespec="seconds"))
    # Inactive ETF holdings: STKB is rank #1 in SSGA XLK (top-10 flow tail), STKC is rank #11.
    store.ensure_instrument(conn, "STKB", "stock", "STOCK_B")
    store.ensure_instrument(conn, "STKC", "stock", "STOCK_C")
    xlk_holdings = [
        Holding("STKB", "STOCK_B", 15.0, "2026-11-05"),
        Holding("STKA", "STOCK_A", 14.0, "2026-11-05"),
        *[
            Holding(f"SYN{chr(ord('A') + i)}", f"SYNTH_{i}", 12.0 - i, "2026-11-05")
            for i in range(8)
        ],
        Holding("STKC", "STOCK_C", 1.0, "2026-11-05"),
    ]
    store.replace_holdings(conn, "XLK", xlk_holdings, NOW.isoformat(timespec="seconds"))
    conn.commit()

    bar_targets = refresh.daily_bar_symbols(conn)
    assert "STKA" in bar_targets
    assert "XLK" in bar_targets
    assert "SPX" in bar_targets
    assert "STKB" not in bar_targets
    assert "STKC" not in bar_targets

    flow_targets, tail_set = refresh.daily_flow_plan(conn)
    assert flow_targets == refresh.daily_flow_symbols(conn)
    assert "XLK" in flow_targets and "XLK" not in tail_set
    assert "STKA" in flow_targets and "STKA" not in tail_set
    assert "STKB" in flow_targets and "STKB" in tail_set
    assert "STKC" not in flow_targets
    assert "SPX" not in flow_targets
    assert "NDX" not in flow_targets
    assert "VIX" not in flow_targets

    touched: list[str] = []
    flow = longbridge.Flow("2026-11-05", 10.0, 5.0, 2.0, 1.0, 1.0, 1.0)
    refresh.capture_flows(
        conn,
        flow_targets,
        NOW,
        fetch=lambda sym: (touched.append(sym), flow)[1],
        workers=1,
        non_blocking_symbols=tail_set,
    )
    assert "STKA" in touched
    assert "XLK" in touched
    assert "STKB" in touched
    assert "STKC" not in touched
    assert "SPX" not in touched


def test_longbridge_auth_hint_and_remediation_use_global_auth_code(conn, monkeypatch):
    store.upsert_instrument(conn, "IPONW", "stock", "IPO_NEW")
    fmp = FakeFmp({})

    def expired_cli(args: list[str]) -> str:
        raise longbridge.AuthError(
            longbridge.auth_error_message("Authentication failed: token expired")
        )

    monkeypatch.setattr(refresh.longbridge, "run_cli", expired_cli)

    (daily_res,) = refresh_symbols(conn, fmp.client(), ["IPONW"], now=NOW)
    assert daily_res.status == "failed"
    assert "LONGBRIDGE_REGION=global longbridge auth login --auth-code" in (daily_res.message or "")

    (flow_res,) = refresh.capture_flows(
        conn,
        ["IPONW"],
        NOW,
        fetch=lambda sym: (_ for _ in ()).throw(longbridge.AuthError("token expired")),
        workers=1,
    )
    assert flow_res.status == "failed"
    assert "LONGBRIDGE_REGION=global longbridge auth login --auth-code" in (flow_res.message or "")


def test_launchd_refresh_plist_and_env_example_configure_global_region():
    repo_root = Path(__file__).resolve().parents[2]
    plist = plistlib.loads((repo_root / "ops/launchd/com.tradingboard.refresh.plist").read_bytes())
    assert plist["EnvironmentVariables"]["LONGBRIDGE_REGION"] == "global"

    env_lines = (repo_root / ".env.example").read_text().splitlines()
    assert "LONGBRIDGE_REGION=global" in env_lines


def test_fmp_error_messages_never_leak_api_key(conn):
    def rate_limited(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, request=request, json={"Error Message": "Limit Reach"})

    http = httpx.Client(
        base_url="https://fmp.test/stable",
        params={"apikey": "SECRET_TEST_KEY"},
        transport=httpx.MockTransport(rate_limited),
    )
    (h_res,) = refresh.refresh_holdings(conn, http, ["ETFSA"], NOW)
    (f_res,) = refresh.refresh_fundamentals(conn, http, ["STKA"], NOW)

    assert h_res.status == "failed" and "429" in (h_res.message or "")
    assert "SECRET_TEST_KEY" not in (h_res.message or "")
    assert f_res.status == "failed" and "429" in (f_res.message or "")
    assert "SECRET_TEST_KEY" not in (f_res.message or "")


def test_refresh_holdings_circuit_breaks_on_fmp_402_429_and_grades_failures(conn):
    calls: list[str] = []

    def handler_429(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.params["symbol"])
        return httpx.Response(429, request=request, json={"Error Message": "Limit Reach"})

    http = httpx.Client(
        base_url="https://fmp.test/stable", transport=httpx.MockTransport(handler_429)
    )
    results = refresh.refresh_holdings(conn, http, ["ETFSA", "ETFSB", "ETFSC"], NOW)

    assert calls == ["ETFSA"]
    assert len(results) == 3
    assert all(r.status == "failed" and r.fmp_quota_limited for r in results)
    assert refresh.has_blocking_failure(results) is False

    # Server 500 is NOT a quota degradation -> must remain a blocking failure.
    def handler_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, request=request, json={"Error Message": "boom"})

    http_500 = httpx.Client(
        base_url="https://fmp.test/stable", transport=httpx.MockTransport(handler_500)
    )
    (err_res,) = refresh.refresh_holdings(conn, http_500, ["ETFSA"], NOW)
    assert err_res.status == "failed" and err_res.fmp_quota_limited is False
    assert refresh.has_blocking_failure([err_res]) is True


def test_refresh_symbols_circuit_breaks_fmp_402_429_for_macro_and_keeps_real_failures_blocking(
    conn, monkeypatch
):
    store.upsert_instrument(conn, "STKA", "stock", "STOCK_A")
    store.upsert_instrument(conn, "US10Y", "rate", "10年")
    store.upsert_instrument(conn, "GOLD", "future", "黄金")
    calls: list[str] = []

    def handler_402(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.params["symbol"])
        return httpx.Response(402, request=request, json={"Error Message": "Upgrade plan"})

    http = httpx.Client(
        base_url="https://fmp.test/stable", transport=httpx.MockTransport(handler_402)
    )
    monkeypatch.setattr(
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: [Bar("2026-11-05", 10.0, 11.0, 9.5, 10.5, 1000.0)],
    )

    stka, us10y, gold = refresh_symbols(conn, http, ["STKA", "US10Y", "GOLD"], now=NOW)

    # First symbol triggered 402 and fell back to Longbridge; macro symbols circuit-broke.
    assert calls == ["STKA"]
    assert (stka.status, stka.new_bars) == ("updated", 1)
    assert us10y.status == "failed" and us10y.fmp_quota_limited is True
    assert gold.status == "failed" and gold.fmp_quota_limited is True
    assert refresh.has_blocking_failure([stka, us10y, gold]) is False

    # A Longbridge AuthError on a Longbridge-supported symbol MUST still block.
    monkeypatch.setattr(
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: (_ for _ in ()).throw(longbridge.AuthError("token expired")),
    )
    (auth_fail,) = refresh_symbols(conn, http, ["STKA"], now=NOW)
    assert auth_fail.status == "failed" and auth_fail.fmp_quota_limited is False
    assert refresh.has_blocking_failure([auth_fail]) is True

    # A non-quota FMP 500 on a macro symbol MUST still block.
    fmp_500 = FakeFmp({})
    fmp_500.fail.add("^TNX")
    (err_macro,) = refresh_symbols(conn, fmp_500.client(), ["US10Y"], now=NOW)
    assert err_macro.status == "failed" and err_macro.fmp_quota_limited is False
    assert refresh.has_blocking_failure([err_macro]) is True


def test_refresh_script_handles_missing_fmp_api_key_for_symbols_and_spx(tmp_path, monkeypatch):
    from scripts import refresh as refresh_script

    db_file = tmp_path / "tb.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.delenv("FMP_API_KEY", raising=False)

    init_conn = connect(db_file)
    try:
        store.upsert_instrument(init_conn, "STKA", "stock", "STOCK_A")
        init_conn.commit()
    finally:
        init_conn.close()

    monkeypatch.setattr(
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: [Bar("2026-11-05", 10.0, 11.0, 9.5, 10.5, 1000.0)],
    )
    monkeypatch.setattr(refresh, "spx_universe_symbols", lambda: ("STKA",))

    assert refresh_script.main(["--source", "auto", "STKA"]) == 0
    assert refresh_script.main(["--source", "auto", "--spx"]) == 0

    check_conn = connect(db_file)
    try:
        assert store.last_source(check_conn, "STKA") == "longbridge"
        assert [b.date for b in store.get_bars(check_conn, "STKA")] == ["2026-11-05"]
    finally:
        check_conn.close()


def test_revised_refetch_preserves_history_when_fmp_falls_back_to_longbridge(conn, monkeypatch):
    seed(conn, "STKA", "stock", "STOCK_A", [("2010-01-04", 10.0), ("2026-11-03", 100.0)])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("from") == refresh.HISTORY_START:
            return httpx.Response(429, request=request, json={"Error Message": "Limit Reach"})
        return httpx.Response(
            200,
            request=request,
            json=[
                fmp_row("STKA", "2026-11-03", 50.0),
                fmp_row("STKA", "2026-11-05", 52.0),
            ],
        )

    http = httpx.Client(
        base_url="https://fmp.test/stable",
        transport=httpx.MockTransport(handler),
    )
    monkeypatch.setattr(
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: [
            Bar("2026-11-03", 50.0, 51.0, 49.0, 50.0, 1000.0),
            Bar("2026-11-05", 51.0, 53.0, 50.0, 52.0, 1000.0),
        ],
    )

    (res,) = refresh_symbols(conn, http, ["STKA"], now=NOW)

    assert res.status == "failed"
    assert "保留已存历史" in (res.message or "")
    assert [(b.date, b.close) for b in store.get_bars(conn, "STKA")] == [
        ("2010-01-04", 10.0),
        ("2026-11-03", 100.0),
    ]


def test_stored_symbol_fails_and_keeps_full_history_unset_when_longbridge_errors(conn, monkeypatch):
    monkeypatch.setattr(longbridge, "DAILY_RETRY_DELAY", 0.0)
    seed(conn, "STKA", "stock", "STOCK_A", [("2025-11-04", 100.0)])
    assert store.full_history_at(conn, "STKA") is None

    def conn_limited_cli(args: list[str]) -> str:
        raise RuntimeError("connections limitation is hit, limit = 10")

    monkeypatch.setattr(refresh.longbridge, "run_cli", conn_limited_cli)

    (res,) = refresh_symbols(conn, None, ["STKA"], now=NOW, source="longbridge")
    assert res.status == "failed"
    assert res.fmp_quota_limited is False
    assert refresh.has_blocking_failure([res]) is True
    assert store.full_history_at(conn, "STKA") is None
    assert [(b.date, b.close) for b in store.get_bars(conn, "STKA")] == [("2025-11-04", 100.0)]

    (spx_res,) = refresh.refresh_spx_bars(
        conn, None, NOW, symbols=["STKA"], source="longbridge", workers=1
    )
    assert spx_res.status == "failed"
    assert [(b.date, b.close) for b in store.get_bars(conn, "STKA")] == [("2025-11-04", 100.0)]


def test_makefile_refresh_target_passes_source_flag():
    repo_root = Path(__file__).resolve().parents[2]
    makefile = (repo_root / "Makefile").read_text()
    assert "$(if $(SOURCE),--source $(SOURCE),) $(SYMBOLS)" in makefile


def test_refresh_script_default_and_flows_only_exit_codes(tmp_path, monkeypatch):
    from scripts import refresh as refresh_script

    db_file = tmp_path / "tb.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))

    fail_xlf = True

    class FakeProc:
        def __init__(self, returncode: int, stdout: str = "", stderr: str = ""):
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    def fake_subprocess(cmd, **kwargs):
        if "capital" in cmd:
            if fail_xlf and "XLF.US" in cmd:
                return FakeProc(1, stderr="boom")
            return FakeProc(
                0,
                stdout=(
                    '{"timestamp":"2026-11-05T21:00:00Z",'
                    '"capital_in":{"large":"10","medium":"2","small":"1"},'
                    '"capital_out":{"large":"5","medium":"1","small":"1"}}'
                ),
            )
        raise AssertionError(f"Unexpected subprocess command: {cmd}")

    monkeypatch.setattr(refresh, "FLOW_RETRY_DELAY", 0.0)
    monkeypatch.setattr(longbridge.subprocess, "run", fake_subprocess)
    assert refresh_script.main(["--flows-only"]) == 1
    fail_xlf = False
    assert refresh_script.main(["--flows-only"]) == 0

    fmp_daily_calls: list[str] = []

    def fmp_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/etf/holdings"):
            return httpx.Response(402, request=request, json={"Error Message": "Upgrade plan"})
        if request.url.path.endswith("/earnings-calendar"):
            return httpx.Response(200, request=request, json=[])
        if request.url.path.endswith("/profile"):
            return httpx.Response(200, request=request, json=[{"companyName": "Test"}])
        sym = request.url.params["symbol"]
        fmp_daily_calls.append(sym)
        return httpx.Response(200, request=request, json=[fmp_row(sym, "2026-11-05", 100.0)])

    def fred_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, request=request, text="DATE,VALUE\n2026-11-05,4.2\n")

    def cboe_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("SKEW_History.csv"):
            return httpx.Response(200, request=request, text="DATE,SKEW\n11/05/2026,142.0\n")
        if request.url.path.endswith("VVIX_History.csv"):
            return httpx.Response(200, request=request, text="DATE,VVIX\n11/05/2026,102.0\n")
        return httpx.Response(
            200, request=request, text="DATE,OPEN,HIGH,LOW,CLOSE\n11/05/2026,18,19,17,18.2\n"
        )

    monkeypatch.setenv("FMP_API_KEY", "test-key")
    monkeypatch.setattr(
        refresh_script.fmp,
        "client",
        lambda: httpx.Client(
            base_url="https://fmp.test/stable",
            transport=httpx.MockTransport(fmp_handler),
        ),
    )
    monkeypatch.setattr(
        refresh_script.fred,
        "client",
        lambda: httpx.Client(
            base_url="https://fred.test",
            transport=httpx.MockTransport(fred_handler),
        ),
    )

    def cftc_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            request=request,
            json=[
                {
                    "report_date_as_yyyy_mm_dd": "2026-11-03T00:00:00.000",
                    "noncomm_positions_long_all": "100000",
                    "noncomm_positions_short_all": "80000",
                }
            ],
        )

    monkeypatch.setattr(
        refresh_script.cboe,
        "client",
        lambda: httpx.Client(
            base_url="https://cboe.test",
            transport=httpx.MockTransport(cboe_handler),
        ),
    )
    monkeypatch.setattr(
        refresh_script.cftc,
        "client",
        lambda: httpx.Client(
            transport=httpx.MockTransport(cftc_handler),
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
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: [Bar("2026-11-05", 10.0, 11.0, 9.5, 10.5, 1000.0)],
    )
    assert refresh_script.main(["--source", "auto"]) == 0
    assert len(fmp_daily_calls) > 0

    # Key-free mode: an empty Longbridge result on a stored symbol MUST exit 1.
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    monkeypatch.setattr(
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: (
            [] if symbol == "SPY" else [Bar("2026-11-05", 10.0, 11.0, 9.5, 10.5, 1000.0)]
        ),
    )
    assert refresh_script.main(["--source", "auto"]) == 1


def test_longbridge_fetch_daily_retries_transient_error_and_does_not_retry_symbol_not_found(
    monkeypatch,
):
    monkeypatch.setattr(longbridge, "DAILY_RETRY_DELAY", 0.0)

    transient_attempts = 0

    def transient_then_ok(args: list[str]) -> str:
        nonlocal transient_attempts
        transient_attempts += 1
        if transient_attempts == 1:
            raise RuntimeError("connections limitation is hit, limit = 10")
        return (
            '[{"time": "2026-11-05T21:00:00Z", "open": "10.0", "high": "11.0", '
            '"low": "9.5", "close": "10.5", "volume": "1000"}]'
        )

    bars = longbridge.fetch_daily("STKA", "2026-11-01", "2026-11-05", run=transient_then_ok)
    assert transient_attempts == 2
    assert [(b.date, b.close) for b in bars] == [("2026-11-05", 10.5)]

    timeout_attempts = 0

    def timeout_then_ok(args: list[str]) -> str:
        nonlocal timeout_attempts
        timeout_attempts += 1
        if timeout_attempts == 1:
            raise RuntimeError("Error: connect timeout")
        if timeout_attempts == 2:
            raise RuntimeError("error sending request for url (https://openapi.longbridge.com/...)")
        return (
            '[{"time": "2026-11-05T21:00:00Z", "open": "10.0", "high": "11.0", '
            '"low": "9.5", "close": "10.5", "volume": "1000"}]'
        )

    bars_after_timeout = longbridge.fetch_daily(
        "STKA", "2026-11-01", "2026-11-05", run=timeout_then_ok
    )
    assert timeout_attempts == 3
    assert [(b.date, b.close) for b in bars_after_timeout] == [("2026-11-05", 10.5)]

    not_found_attempts = 0

    def permanent_not_found(args: list[str]) -> str:
        nonlocal not_found_attempts
        not_found_attempts += 1
        raise RuntimeError("symbol not found")

    assert longbridge.fetch_daily("STKA", "2026-11-01", "2026-11-05", run=permanent_not_found) == []
    assert not_found_attempts == 1


def _synthetic_history(days: int = 260, end_day: str = "2026-11-04") -> list[tuple[str, float]]:
    end = datetime.fromisoformat(f"{end_day}T00:00:00+00:00").date()
    return [((end - timedelta(days=i)).isoformat(), 100.0) for i in range(days - 1, -1, -1)]


def test_fmp_token_bucket_paces_burst_and_concurrent_reservations():
    with pytest.raises(ValueError, match="positive"):
        fmp.TokenBucket(rate_per_sec=0.0, capacity=1.0)
    with pytest.raises(ValueError, match="positive"):
        fmp.TokenBucket(rate_per_sec=1.0, capacity=0.0)

    now = [100.0]
    waits: list[float] = []
    bucket = fmp.TokenBucket(
        rate_per_sec=2.0,
        capacity=2.0,
        clock=lambda: now[0],
        sleeper=waits.append,
    )
    with pytest.raises(ValueError, match="positive"):
        bucket.acquire(0.0)
    with pytest.raises(ValueError, match="capacity"):
        bucket.acquire(3.0)

    # First two tokens come from burst capacity with zero wait; next two pace at 0.5s each.
    assert [bucket.acquire() for _ in range(4)] == [0.0, 0.0, 0.5, 1.0]
    assert waits == [0.5, 1.0]

    # Concurrent calls receive strictly increasing reserved wait slots.
    conc_waits: list[float] = []
    conc_lock = threading.Lock()
    conc_bucket = fmp.TokenBucket(
        rate_per_sec=4.0,
        capacity=1.0,
        clock=lambda: 10.0,
        sleeper=lambda d: None,
    )

    def worker():
        w = conc_bucket.acquire()
        with conc_lock:
            conc_waits.append(w)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(conc_waits) == [0.0, 0.25, 0.5, 0.75]


def test_fmp_parse_and_fetch_eod_bulk_csv_and_json_use_split_adjusted_close():
    # CSV payload with dividend-adjusted adjClose that MUST be ignored in favor of close.
    csv_text = (
        "symbol,date,open,high,low,close,adjClose,volume\n"
        "STKA,2026-11-05,100.0,104.0,99.0,103.5,88.0,500000\n"
        "SPX,2026-11-05,5200,5220,5190,5210,5210,0\n"
        "BADDATE,2026-11-04,10,12,9,11,11,100\n"
        "BADHL,2026-11-05,10,9,11,10,10,100\n"
        "ZERO,2026-11-05,0,10,9,10,10,100\n"
    )
    parsed_csv = fmp.parse_eod_bulk(csv_text, "text/csv")
    assert set(parsed_csv) == {"STKA", "SPX", "BADDATE"}
    assert parsed_csv["STKA"] == Bar("2026-11-05", 100.0, 104.0, 99.0, 103.5, 500000.0)
    assert parsed_csv["SPX"].volume is None

    # fetch_eod_bulk filters to the requested day and invokes limiter.acquire().
    acquired = 0
    waits: list[float] = []
    bucket = fmp.TokenBucket(
        rate_per_sec=1.0, capacity=1.0, clock=lambda: 0.0, sleeper=waits.append
    )

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal acquired
        acquired += 1
        if request.url.params["date"] == "2026-11-05":
            return httpx.Response(200, text=csv_text, headers={"content-type": "text/csv"})
        return httpx.Response(
            200,
            json=[
                {
                    "symbol": "STKB",
                    "date": "2026-11-04",
                    "open": 50.0,
                    "high": 52.0,
                    "low": 49.0,
                    "close": 51.0,
                    "adjClose": 42.0,
                    "volume": 1200,
                },
                {
                    "symbol": "OTHERDAY",
                    "date": "2026-11-03",
                    "open": 10.0,
                    "high": 11.0,
                    "low": 9.0,
                    "close": 10.5,
                    "volume": 100,
                },
            ],
        )

    http = httpx.Client(base_url="https://fmp.test/stable", transport=httpx.MockTransport(handler))
    res_csv = fmp.fetch_eod_bulk(http, "2026-11-05", limiter=bucket)
    res_json = fmp.fetch_eod_bulk(http, "2026-11-04", limiter=bucket)
    assert acquired == 2
    assert set(res_csv) == {"STKA", "SPX"}
    assert set(res_json) == {"STKB"}
    assert res_json["STKB"].close == 51.0
    assert waits == [1.0]


def test_refresh_spx_bars_uses_fmp_eod_bulk_and_guards_split_jump(conn):
    # NOW = 2026-11-06 10:00 NY: 11-05 is complete, 11-06 is open.
    seed(conn, "SPY", "etf", "SPY", [("2026-11-04", 500.0), ("2026-11-05", 505.0)])
    hist = _synthetic_history(260, "2026-11-04")
    for sym in ("STKA", "STKB", "STKC", "STKSPLIT"):
        seed(conn, sym, "stock", sym, hist)

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/eod-bulk"):
            return httpx.Response(
                200,
                request=request,
                json=[
                    {
                        "symbol": "STKA",
                        "date": "2026-11-05",
                        "open": 101.0,
                        "high": 102.0,
                        "low": 100.0,
                        "close": 101.5,
                        "volume": 1000,
                    },
                    {
                        "symbol": "STKB",
                        "date": "2026-11-05",
                        "open": 102.0,
                        "high": 103.0,
                        "low": 101.0,
                        "close": 102.0,
                        "volume": 2000,
                    },
                    {
                        "symbol": "STKC",
                        "date": "2026-11-05",
                        "open": 103.0,
                        "high": 104.0,
                        "low": 102.0,
                        "close": 103.0,
                        "volume": 3000,
                    },
                    # >40% jump triggers split-jump guard -> per-symbol overlap fetch
                    {
                        "symbol": "STKSPLIT",
                        "date": "2026-11-05",
                        "open": 50.0,
                        "high": 51.0,
                        "low": 49.0,
                        "close": 50.0,
                        "volume": 9000,
                    },
                ],
            )
        assert request.url.params["symbol"] == "STKSPLIT"
        return httpx.Response(
            200,
            request=request,
            json=[
                fmp_row("STKSPLIT", "2026-11-04", 100.0),
                fmp_row("STKSPLIT", "2026-11-05", 105.0),
                fmp_row("STKSPLIT", "2026-11-06", 106.0),  # incomplete NY session -> filtered
            ],
        )

    http = httpx.Client(base_url="https://fmp.test/stable", transport=httpx.MockTransport(handler))
    results = refresh.refresh_spx_bars(
        conn, http, NOW, symbols=["STKA", "STKB", "STKC", "STKSPLIT"]
    )
    by_sym = {r.symbol: r for r in results}

    assert calls.count("/stable/eod-bulk") == 1
    assert calls.count("/stable/historical-price-eod/full") == 1
    assert all((by_sym[s].status, by_sym[s].new_bars) == ("updated", 1) for s in by_sym)
    assert store.get_bars(conn, "STKA")[-1].close == 101.5
    assert store.get_bars(conn, "STKSPLIT")[-1].date == "2026-11-05"
    assert store.get_bars(conn, "STKSPLIT")[-1].close == 105.0


def test_refresh_spx_bars_circuit_breaks_fmp_429_on_bulk_and_mid_batch_without_avalanche(
    conn, monkeypatch
):
    seed(conn, "SPY", "etf", "SPY", [("2026-11-05", 505.0)])
    hist = _synthetic_history(260, "2026-11-04")
    syms = ["STKA", "STKB", "STKC", "STKD", "STKE"]
    for sym in syms:
        seed(conn, sym, "stock", sym, hist)

    lb_calls: list[str] = []

    def ok_lb(symbol: str, start: str, end: str) -> list[Bar]:
        lb_calls.append(symbol)
        return [Bar("2026-11-05", 100.0, 102.0, 99.0, 101.0, 1000.0)]

    monkeypatch.setattr(refresh.longbridge, "fetch_daily", ok_lb)

    # Scenario 1: /eod-bulk returns 429 -> 1 FMP request total, immediate serial LB switch.
    fmp_calls_1: list[str] = []

    def handler_bulk_429(request: httpx.Request) -> httpx.Response:
        fmp_calls_1.append(request.url.path)
        return httpx.Response(429, request=request, json={"Error Message": "Limit Reach"})

    res1 = refresh.refresh_spx_bars(
        conn,
        httpx.Client(
            base_url="https://fmp.test/stable", transport=httpx.MockTransport(handler_bulk_429)
        ),
        NOW,
        symbols=syms,
    )
    assert fmp_calls_1 == ["/stable/eod-bulk"]
    assert lb_calls == syms
    assert all(r.status == "updated" for r in res1)

    # Scenario 2: /eod-bulk returns 402 (unavailable), symbol #1 OK on FMP, symbol #2 hits 429 ->
    # FMP stops immediately (never queries #3..#5) and #3..#5 finish on LB.
    conn.execute("DELETE FROM daily_bars WHERE date >= '2026-11-05' AND symbol != 'SPY'")
    conn.commit()
    lb_calls.clear()
    fmp_calls_2: list[tuple[str, str | None]] = []

    def handler_mid_429(request: httpx.Request) -> httpx.Response:
        fmp_calls_2.append((request.url.path, request.url.params.get("symbol")))
        if request.url.path.endswith("/eod-bulk"):
            return httpx.Response(402, request=request, json={"Error Message": "Upgrade"})
        if request.url.params["symbol"] == "STKA":
            return httpx.Response(200, request=request, json=[fmp_row("STKA", "2026-11-05", 101.0)])
        if request.url.params["symbol"] == "STKB":
            return httpx.Response(429, request=request, json={"Error Message": "Limit Reach"})
        raise AssertionError("FMP must not be queried after 429 circuit break")

    res2 = refresh.refresh_spx_bars(
        conn,
        httpx.Client(
            base_url="https://fmp.test/stable", transport=httpx.MockTransport(handler_mid_429)
        ),
        NOW,
        symbols=syms,
    )
    assert fmp_calls_2 == [
        ("/stable/eod-bulk", None),
        ("/stable/historical-price-eod/full", "STKA"),
        ("/stable/historical-price-eod/full", "STKB"),
    ]
    assert lb_calls == ["STKB", "STKC", "STKD", "STKE"]
    assert all(r.status == "updated" for r in res2)

    # Scenario 3: Both FMP 429 AND Longbridge AuthError on symbol #1 -> abort batch immediately.
    conn.execute("DELETE FROM daily_bars WHERE date >= '2026-11-05' AND symbol != 'SPY'")
    conn.commit()
    fmp_calls_3: list[str] = []
    lb_auth_calls: list[str] = []

    def handler_all_429(request: httpx.Request) -> httpx.Response:
        fmp_calls_3.append(request.url.params.get("symbol", "bulk"))
        return httpx.Response(429, request=request, json={"Error Message": "Limit Reach"})

    def auth_fail(symbol: str, start: str, end: str) -> list[Bar]:
        lb_auth_calls.append(symbol)
        raise longbridge.AuthError("token expired")

    monkeypatch.setattr(refresh.longbridge, "fetch_daily", auth_fail)
    res3 = refresh.refresh_spx_bars(
        conn,
        httpx.Client(
            base_url="https://fmp.test/stable", transport=httpx.MockTransport(handler_all_429)
        ),
        NOW,
        symbols=syms,
    )
    assert fmp_calls_3 == ["bulk"]
    assert lb_auth_calls == ["STKA"]
    assert all(r.status == "failed" and r.message == refresh.LONGBRIDGE_AUTH_HINT for r in res3)


def test_refresh_spx_bars_prioritizes_incremental_caps_backfill_and_resumes_checkpoints(
    tmp_path, monkeypatch
):
    db_file = tmp_path / "spx_resume.sqlite"
    conn = connect(db_file)
    try:
        seed(conn, "SPY", "etf", "SPY", [("2026-11-05", 505.0)])
        hist = _synthetic_history(260, "2026-11-04")
        # 2 incremental stocks (>=260 bars, lagging 1 day) + 3 backfill stocks (<260 bars)
        seed(conn, "STKIA", "stock", "INC_A", hist)
        seed(conn, "STKIB", "stock", "INC_B", hist)
        seed(conn, "STKBA", "stock", "BF_A", [("2026-11-04", 50.0)])
        seed(conn, "STKBB", "stock", "BF_B", [("2026-11-04", 50.0)])
        seed(conn, "STKBC", "stock", "BF_C", [("2026-11-04", 50.0)])

        order: list[str] = []

        def lb_fetch(symbol: str, start: str, end: str) -> list[Bar]:
            order.append(symbol)
            return [
                Bar(
                    "2026-11-04",
                    100.0,
                    101.0,
                    99.0,
                    100.0 if symbol.startswith("STKI") else 50.0,
                    1.0,
                ),
                Bar("2026-11-05", 100.0, 102.0, 99.0, 101.0, 1000.0),
            ]

        monkeypatch.setattr(refresh.longbridge, "fetch_daily", lb_fetch)

        # Cap backfill_limit=1 while allowing both incremental items; STKBB/STKBC are deferred.
        res_cap = refresh.refresh_spx_bars(
            conn,
            None,
            NOW,
            symbols=["STKBA", "STKIA", "STKBB", "STKIB", "STKBC"],
            source="longbridge",
            backfill_limit=1,
        )
        assert order == ["STKIA", "STKIB", "STKBA"]
        cap_map = {r.symbol: r for r in res_cap}
        assert (cap_map["STKBB"].status, cap_map["STKBB"].message) == (
            "unchanged",
            refresh.SPX_DEFERRED_MESSAGE,
        )
        assert (cap_map["STKBC"].status, cap_map["STKBC"].message) == (
            "unchanged",
            refresh.SPX_DEFERRED_MESSAGE,
        )

        # Checkpoint commits + circuit breaker + resume on a fresh SQLite connection:
        # Reset 5 incremental targets, succeed 2 (committed via commit_every=2), fail 2 -> break #5.
        ckpt_syms = ["STKCA", "STKCB", "STKCC", "STKCD", "STKCE"]
        for sym in ckpt_syms:
            seed(conn, sym, "stock", sym, hist)

        breaker_calls: list[str] = []

        def lb_breaker(symbol: str, start: str, end: str) -> list[Bar]:
            breaker_calls.append(symbol)
            if symbol in {"STKCC", "STKCD"}:
                return []
            return [Bar("2026-11-05", 100.0, 102.0, 99.0, 101.0, 1000.0)]

        monkeypatch.setattr(refresh.longbridge, "fetch_daily", lb_breaker)
        res_break = refresh.refresh_spx_bars(
            conn,
            None,
            NOW,
            symbols=ckpt_syms,
            source="longbridge",
            commit_every=2,
            max_lb_failures=2,
        )
        bmap = {r.symbol: r for r in res_break}
        assert breaker_calls == ["STKCA", "STKCB", "STKCC", "STKCD"]
        assert bmap["STKCE"].status == "failed"
        assert bmap["STKCE"].message == refresh.SPX_LB_BREAKER_MESSAGE

        # Verify on a SEPARATE connection that STKCA & STKCB were checkpoint-committed.
        conn.rollback()
        ro_conn = connect(db_file)
        try:
            assert store.get_bars(ro_conn, "STKCA")[-1].date == "2026-11-05"
            assert store.get_bars(ro_conn, "STKCB")[-1].date == "2026-11-05"
            assert store.get_bars(ro_conn, "STKCC")[-1].date == "2026-11-04"
        finally:
            ro_conn.close()

        # Re-run skips STKCA & STKCB (already aligned with SPY) and finishes STKCC..STKCE!
        resumed_calls: list[str] = []

        def lb_resume(symbol: str, start: str, end: str) -> list[Bar]:
            resumed_calls.append(symbol)
            return [Bar("2026-11-05", 100.0, 102.0, 99.0, 101.0, 1000.0)]

        monkeypatch.setattr(refresh.longbridge, "fetch_daily", lb_resume)
        res_resume = refresh.refresh_spx_bars(
            conn,
            None,
            NOW,
            symbols=ckpt_syms,
            source="longbridge",
        )
        assert resumed_calls == ["STKCC", "STKCD", "STKCE"]
        assert [(r.symbol, r.status) for r in res_resume] == [
            ("STKCA", "unchanged"),
            ("STKCB", "unchanged"),
            ("STKCC", "updated"),
            ("STKCD", "updated"),
            ("STKCE", "updated"),
        ]
    finally:
        conn.close()


def test_refresh_spx_bars_longbridge_runs_serially_and_ignores_scale_break_for_breaker(
    conn, monkeypatch
):
    seed(conn, "SPY", "etf", "SPY", [("2026-11-05", 505.0)])
    syms = ["STKSA", "STKSB", "STKSC", "STKAA", "STKAB"]
    for sym in syms:
        seed(conn, sym, "stock", sym, [("2026-11-04", 100.0)])

    in_flight = 0
    max_concurrent = 0
    lock = threading.Lock()
    called: list[str] = []

    def fake_lb(symbol: str, start: str, end: str) -> list[Bar]:
        nonlocal in_flight, max_concurrent
        with lock:
            in_flight += 1
            max_concurrent = max(max_concurrent, in_flight)
            called.append(symbol)
        try:
            if symbol in {"STKSA", "STKSB"}:
                # Overlap scale break: must fail without tripping consecutive failure breaker.
                return [Bar("2026-11-04", 50.0, 50.0, 50.0, 50.0, 10.0)]
            if symbol == "STKAA":
                raise longbridge.AuthError("token expired")
            return [Bar("2026-11-05", 100.0, 102.0, 99.0, 101.0, 1000.0)]
        finally:
            with lock:
                in_flight -= 1

    monkeypatch.setattr(refresh.longbridge, "fetch_daily", fake_lb)

    # Pass workers=4 to confirm callers cannot re-enable concurrent LB bursts on SPX.
    results = refresh.refresh_spx_bars(
        conn,
        None,
        NOW,
        symbols=syms,
        source="longbridge",
        workers=4,
        max_lb_failures=2,
    )
    by_sym = {r.symbol: r for r in results}

    assert max_concurrent == 1
    assert called == ["STKSA", "STKSB", "STKSC", "STKAA"]
    assert "同一尺度" in (by_sym["STKSA"].message or "")
    assert by_sym["STKSC"].status == "updated"
    assert by_sym["STKAA"].message == refresh.LONGBRIDGE_AUTH_HINT
    assert by_sym["STKAB"].message == refresh.LONGBRIDGE_AUTH_HINT


def test_refresh_script_spx_cli_backfill_limit_max_symbols_and_exit_codes(
    tmp_path, monkeypatch, capsys
):
    from scripts import refresh as refresh_script

    db_file = tmp_path / "cli_spx.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.delenv("FMP_API_KEY", raising=False)

    init_conn = connect(db_file)
    try:
        seed(init_conn, "SPY", "etf", "SPY", [("2026-11-05", 500.0)])
        for sym in ("STKA", "STKB", "STKC"):
            store.upsert_instrument(init_conn, sym, "stock", sym)
        init_conn.commit()
    finally:
        init_conn.close()

    monkeypatch.setattr(refresh, "spx_universe_symbols", lambda: ("STKA", "STKB", "STKC"))

    fetched: list[str] = []

    def ok_lb(symbol: str, start: str, end: str) -> list[Bar]:
        fetched.append(symbol)
        return [Bar("2026-11-05", 10.0, 11.0, 9.5, 10.5, 1000.0)]

    monkeypatch.setattr(refresh.longbridge, "fetch_daily", ok_lb)
    rc = refresh_script.main(
        ["--spx", "--source", "longbridge", "--backfill-limit", "1", "--max-symbols", "2"]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert fetched == ["STKA"]
    assert "updated=1 unchanged=0 deferred=2 failed=0" in out

    # Negative --backfill-limit is rejected cleanly.
    assert refresh_script.main(["--spx", "--backfill-limit", "-1"]) == 2

    # AuthError exits non-zero (1).
    monkeypatch.setattr(
        refresh.longbridge,
        "fetch_daily",
        lambda symbol, start, end: (_ for _ in ()).throw(longbridge.AuthError("expired")),
    )
    assert refresh_script.main(["--spx", "--source", "longbridge", "--backfill-limit", "1"]) == 1
