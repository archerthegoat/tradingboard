"""End-to-end integration tests for Wave 3 (3B Fed/TFF + 3C News + 3A-A Options)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db, deps
from app.actions import refresh as refresh_act
from app.data import cftc, fed_futures, fred, store
from app.domain.bars import Bar
from app.main import app
from app.screens import memo

FIXED_NOW = datetime(2026, 12, 22, 21, 0, tzinfo=UTC)
WRITE_TOKEN = "w3-integration-test-token"


@pytest.fixture()
def w3_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "w3.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("TB_AGENT_TOKEN", WRITE_TOKEN)
    db.reset_init_cache()
    memo.clear()
    conn = db.connect(db_file)
    try:
        store.ensure_instrument(conn, "SPX", "index", "S&P 500")
        store.ensure_instrument(conn, "SPY", "etf", "SPY ETF")
        store.ensure_instrument(conn, "US3M", "rate", "3M Treasury")
        store.upsert_bars(
            conn,
            "SPX",
            [
                Bar("2026-12-18", 5990.0, 6010.0, 5980.0, 6000.0, None),
                Bar("2026-12-22", 6010.0, 6035.0, 6005.0, 6025.0, None),
            ],
            "synthetic",
            "2026-12-22T21:00:00Z",
        )
        store.upsert_bars(
            conn,
            "SPY",
            [
                Bar("2026-12-18", 598.0, 601.0, 597.0, 600.0, 1000000.0),
                Bar("2026-12-22", 600.0, 603.0, 599.0, 602.0, 1200000.0),
            ],
            "synthetic",
            "2026-12-22T21:00:00Z",
        )
        store.upsert_bars(
            conn,
            "US3M",
            [Bar("2026-12-22", 4.42, 4.42, 4.42, 4.42, None)],
            "synthetic",
            "2026-12-22T21:00:00Z",
        )
        conn.commit()
    finally:
        conn.close()

    def _override_now() -> datetime:
        return FIXED_NOW

    app.dependency_overrides[deps.get_now] = _override_now
    client = TestClient(app)
    try:
        yield client, db_file
    finally:
        app.dependency_overrides.clear()
        memo.clear()
        db.reset_init_cache()


def test_w3_fred_registry_unchanged() -> None:
    assert len(fred.SPECS) == 17
    assert "EFFR" not in fred.SPECS
    assert "DFEDTARU" not in fred.SPECS
    assert set(fed_futures.FED_POLICY_FRED_SERIES) == {
        "FED_TARGET_UPPER",
        "FED_TARGET_LOWER",
        "FED_EFFR",
        "UST_6M",
        "UST_1Y",
    }


def test_w3_screens_honest_empty_and_refresh_macro_intel_roundtrip(
    w3_env: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = w3_env
    monkeypatch.setattr(fed_futures, "ZQ_RATE_PER_SEC", 1000.0)
    monkeypatch.setattr(fed_futures, "ZQ_BACKOFF_SECONDS", ())

    # Empty state: honest nulls / chain_available=False (zero fabricated values)
    m0 = client.get("/api/screens/market")
    assert m0.status_code == 200
    mb0 = m0.json()
    assert mb0["fed_rate_path"]["baseline_rate"] is None
    assert mb0["fed_rate_path"]["futures_strip"] == []
    assert len(mb0["cftc_tff"]["contracts"]) == 3
    assert mb0["cftc_tff"]["contracts"][0]["asset_manager"]["net"] is None
    assert "naaim.org" in mb0["cftc_tff"]["naaim_note"]

    v0 = client.get("/api/screens/volatility")
    assert v0.status_code == 200
    vb0 = v0.json()
    assert vb0["options_structure"]["chain_available"] is False
    assert vb0["options_structure"]["gamma_flip"] is None
    assert vb0["options_structure"]["max_pain"] is None
    assert [r["symbol"] for r in vb0["options_structure"]["volume_pcr"]] == ["SPY", "QQQ", "IWM"]

    # Auth guard on /api/data/refresh/macro-intel
    assert client.post("/api/data/refresh/macro-intel").status_code == 401

    def fred_handler(req: httpx.Request) -> httpx.Response:
        sid = req.url.params["id"]
        val_map = {
            "DFEDTARU": "4.25",
            "DFEDTARL": "4.00",
            "EFFR": "4.14",
            "DGS6MO": "4.30",
            "DGS1": "4.20",
        }
        return httpx.Response(
            200, text=f"observation_date,{sid}\n2026-12-22,{val_map.get(sid, '4.00')}\n"
        )

    def yahoo_handler(req: httpx.Request) -> httpx.Response:
        # 2026-12 -> 95.86 (4.14%), 2027-06 -> 96.36 (3.64%), 2027-12 -> 96.64 (3.36%)
        path = req.url.path
        if "ZQZ26" in path:
            px = 95.86
        elif "ZQM27" in path:
            px = 96.36
        elif "ZQZ27" in path:
            px = 96.64
        else:
            px = 96.10
        payload = {
            "chart": {
                "result": [
                    {
                        "meta": {"exchangeTimezoneName": "America/New_York"},
                        "timestamp": [1797969600],
                        "indicators": {
                            "quote": [{"open": [px], "high": [px], "low": [px], "close": [px]}]
                        },
                    }
                ]
            }
        }
        return httpx.Response(200, json=payload)

    def cftc_handler(req: httpx.Request) -> httpx.Response:
        rows = [
            {
                "report_date_as_yyyy_mm_dd": "2026-12-09T00:00:00.000",
                "asset_mgr_positions_long": "100000",
                "asset_mgr_positions_short": "20000",
                "pct_of_oi_asset_mgr_long": "40.0",
                "pct_of_oi_asset_mgr_short": "8.0",
                "lev_money_positions_long": "30000",
                "lev_money_positions_short": "60000",
                "pct_of_oi_lev_money_long": "12.0",
                "pct_of_oi_lev_money_short": "24.0",
            },
            {
                "report_date_as_yyyy_mm_dd": "2026-12-16T00:00:00.000",
                "asset_mgr_positions_long": "110000",
                "asset_mgr_positions_short": "20000",
                "pct_of_oi_asset_mgr_long": "42.0",
                "pct_of_oi_asset_mgr_short": "7.5",
                "lev_money_positions_long": "28000",
                "lev_money_positions_short": "65000",
                "pct_of_oi_lev_money_long": "11.0",
                "pct_of_oi_lev_money_short": "25.0",
            },
        ]
        return httpx.Response(200, json=rows)

    def fake_lb_cli(args: list[str]) -> str:
        banner = "New version 0.35.0 is available, run `longbridge update` to update.\n\n"
        if args[:2] == ["option", "volume"]:
            sym = args[2]
            if sym == "SPY.US":
                return banner + json.dumps({"c": "6000000", "p": "7200000"})
            elif sym == "QQQ.US":
                return banner + json.dumps({"c": "4000000", "p": "4200000"})
            else:
                return banner + json.dumps({"c": "500000", "p": "900000"})
        elif args[:2] == ["option", "chain"]:
            return banner + json.dumps(
                [{"expiry_date": "2026-12-24"}, {"expiry_date": "2027-01-15"}]
            )
        elif args[:2] == ["finance-calendar", "macrodata"]:
            return banner + json.dumps(
                {
                    "date": "2026-12-22",
                    "list": [
                        {
                            "date": "2026-12-22",
                            "infos": [
                                {
                                    "market": "US",
                                    "content": "United States, PCE Price Index YoY",
                                    "date": "13:30",
                                    "datetime": str(int(FIXED_NOW.timestamp())),
                                    "type": "macrodata",
                                    "data_kv": [
                                        {"key": "Previous", "value": "2.4%"},
                                        {"key": "Estimate", "value": "2.5%"},
                                        {"key": "Actual", "value": "2.5%"},
                                    ],
                                }
                            ],
                        }
                    ],
                }
            )
        elif args[0] == "news":
            return banner + json.dumps(
                [
                    {
                        "id": "101",
                        "title": "US Equities Hold Steady Ahead of Year End",
                        "url": "https://longbridge.com/news/101",
                        "published_at": "2026-12-22T18:00:00Z",
                    }
                ]
            )
        else:
            raise AssertionError(f"Unexpected longbridge CLI args: {args}")

    monkeypatch.setattr(refresh_act.longbridge, "run_cli", fake_lb_cli)
    monkeypatch.setattr(
        refresh_act,
        "refresh_news_feeds",
        lambda conn, now: refresh_act._datasets.refresh_news_feeds(
            conn,
            now,
            rss_http=httpx.Client(
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(200, content=b"<rss><channel></channel></rss>")
                )
            ),
            run_lb=fake_lb_cli,
        ),
    )

    def _override_fred():
        yield httpx.Client(
            base_url="https://fred.test", transport=httpx.MockTransport(fred_handler)
        )

    def _override_yahoo():
        yield httpx.Client(
            base_url="https://yahoo.test", transport=httpx.MockTransport(yahoo_handler)
        )

    def _override_cftc():
        yield httpx.Client(transport=httpx.MockTransport(cftc_handler))

    app.dependency_overrides[deps.get_fred] = _override_fred
    app.dependency_overrides[deps.get_yahoo] = _override_yahoo
    app.dependency_overrides[deps.get_cftc] = _override_cftc

    resp = client.post(
        "/api/data/refresh/macro-intel",
        headers={"Authorization": f"Bearer {WRITE_TOKEN}"},
    )
    assert resp.status_code == 200
    statuses = {r["symbol"]: r["status"] for r in resp.json()["results"]}
    assert statuses["FED_EFFR"] == "updated"
    assert statuses["FF_FUT_STRIP"] == "updated"
    assert statuses["TFF_ES"] == "updated"
    assert statuses["NEWS_FEEDS"] == "updated"
    assert statuses["OPT_SPY"] == "updated"
    assert statuses["OPT_QQQ"] == "updated"
    assert statuses["OPT_IWM"] == "updated"

    # Verify populated /api/screens/market
    m1 = client.get("/api/screens/market")
    assert m1.status_code == 200
    mb1 = m1.json()
    frp = mb1["fed_rate_path"]
    assert frp["baseline_rate"] == 4.14
    assert frp["baseline_source"] == "EFFR"
    assert frp["terminal_6m_rate"] == 3.64
    assert frp["terminal_12m_rate"] == 3.36
    assert len(frp["futures_strip"]) == 13

    tff = mb1["cftc_tff"]
    es = next(c for c in tff["contracts"] if c["symbol"] == "ES")
    assert es["asset_manager"]["net"] == 90000.0
    assert es["asset_manager"]["net_change_1w"] == 10000.0
    assert es["leveraged_money"]["net"] == -37000.0
    assert len(cftc.TFF_CONTRACTS) == 3

    # Verify populated /api/screens/volatility (chain_available=False until full_chain pushed!)
    v1 = client.get("/api/screens/volatility")
    assert v1.status_code == 200
    opt = v1.json()["options_structure"]
    assert opt["chain_available"] is False
    assert opt["expiries"] == ["2026-12-24", "2027-01-15"]
    pcr_by_sym = {r["symbol"]: r["volume_pcr"] for r in opt["volume_pcr"]}
    assert pcr_by_sym == {"SPY": 1.2, "QQQ": 1.05, "IWM": 1.8}

    # Verify pushing a full_chain snapshot flips chain_available -> True cleanly
    assert (
        client.post(
            "/api/options/chain-snapshot",
            json={
                "symbol": "SPY",
                "as_of": "2026-12-22",
                "source": "synthetic_feed",
                "spot": 602.0,
                "contracts": [
                    {
                        "expiry": "2027-01-15",
                        "strike": 590.0,
                        "right": "put",
                        "oi": 5000,
                        "iv": 0.18,
                    },
                    {
                        "expiry": "2027-01-15",
                        "strike": 610.0,
                        "right": "call",
                        "oi": 8000,
                        "iv": 0.16,
                    },
                ],
            },
        ).status_code
        == 401
    )
    ing = client.post(
        "/api/options/chain-snapshot",
        headers={"Authorization": f"Bearer {WRITE_TOKEN}"},
        json={
            "symbol": "SPY",
            "as_of": "2026-12-22",
            "source": "synthetic_feed",
            "spot": 602.0,
            "contracts": [
                {
                    "expiry": "2027-01-15",
                    "strike": 590.0,
                    "right": "put",
                    "oi": 5000,
                    "iv": 0.18,
                },
                {
                    "expiry": "2027-01-15",
                    "strike": 610.0,
                    "right": "call",
                    "oi": 8000,
                    "iv": 0.16,
                },
            ],
        },
    )
    assert ing.status_code == 200
    assert ing.json()["call_wall"] == 610.0
    assert ing.json()["put_wall"] == 590.0

    v2 = client.get("/api/screens/volatility")
    assert v2.status_code == 200
    opt2 = v2.json()["options_structure"]
    assert opt2["chain_available"] is True
    assert opt2["call_wall"] == 610.0
    assert opt2["put_wall"] == 590.0

    # Verify news_briefs surfaced in /api/screens/radar
    rad = client.get("/api/screens/radar")
    assert rad.status_code == 200
    cat_sources = {c["source_name"] for c in rad.json()["macro_catalysts"]}
    assert "Longbridge Calendar" in cat_sources
    assert "Longbridge News" in cat_sources

    # Verify GET /api/options/summary does NOT hide fresh OPT_VOL_* behind lagging SM_SPX_GEX.
    conn_lag = db.connect(w3_env[1])
    try:
        store.upsert_series(conn_lag, "SM_SPX_GEX", [("2026-12-10", 2.5)], "sm", "t")
        conn_lag.commit()
    finally:
        conn_lag.close()
    memo.clear()
    opt_sum = client.get("/api/options/summary?symbol=SPY")
    assert opt_sum.status_code == 200
    sum_pcr = {r["symbol"]: r["volume_pcr"] for r in opt_sum.json()["volume_pcr"]}
    assert sum_pcr == {"SPY": 1.2, "QQQ": 1.05, "IWM": 1.8}


def test_w3_options_session_date_premarket_and_weekend_holiday(
    w3_env: tuple[TestClient, Path],
) -> None:
    client, db_file = w3_env

    def fake_opt_lb(args: list[str]) -> str:
        if args[:2] == ["option", "volume"]:
            sym = args[2]
            if sym == "SPY.US":
                return json.dumps({"c": "100", "p": "125"})
            elif sym == "QQQ.US":
                return json.dumps({"c": "200", "p": "180"})
            else:
                return json.dumps({"c": "50", "p": "85"})
        else:
            return json.dumps([{"expiry_date": "2027-01-15"}])

    # Pre-market ET (2026-12-23 05:00 NY = 10:00 UTC) with SPY latest bar 2026-12-22
    premarket_now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
    conn = db.connect(db_file)
    try:
        res = refresh_act.refresh_options_volume(conn, premarket_now, run_lb=fake_opt_lb)
        assert all(r.status == "updated" for r in res)
        assert store.get_series(conn, "OPT_VOL_PCR_SPY") == [("2026-12-22", 1.25)]
        snap = store.get_latest_options_chain_snapshot(conn, "SPY", "expiries_only")
        assert snap is not None and snap["as_of"] == "2026-12-22"
    finally:
        conn.close()

    memo.clear()
    vol = client.get("/api/screens/volatility")
    assert vol.status_code == 200
    opt = vol.json()["options_structure"]
    assert {r["symbol"]: r["volume_pcr"] for r in opt["volume_pcr"]} == {
        "SPY": 1.25,
        "QQQ": 0.9,
        "IWM": 1.7,
    }
    assert opt["expiries"] == ["2027-01-15"]

    # Weekend after Friday holiday: Sat 2026-12-26 with SPY Thu 2026-12-24 -> stamps 2026-12-24
    conn2 = db.connect(db_file)
    try:
        store.upsert_bars(
            conn2,
            "SPY",
            [Bar("2026-12-24", 603.0, 605.0, 602.0, 604.0, 900000.0)],
            "synthetic",
            "2026-12-24T21:00:00Z",
        )
        conn2.commit()
        sat_now = datetime(2026, 12, 26, 15, 0, tzinfo=UTC)
        refresh_act.refresh_options_volume(conn2, sat_now, run_lb=fake_opt_lb)
        pcr_dates = [d for d, _ in store.get_series(conn2, "OPT_VOL_PCR_SPY")]
        assert "2026-12-24" in pcr_dates
        assert "2026-12-25" not in pcr_dates
        assert "2026-12-26" not in pcr_dates
    finally:
        conn2.close()


def test_w3_options_session_date_edge_cases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.actions.pipeline.datasets import _resolve_options_session_date

    def _fresh_conn(name: str, dates: list[str]):
        db_file = tmp_path / f"{name}.sqlite"
        conn = db.connect(db_file)
        if dates:
            store.ensure_instrument(conn, "SPY", "etf", "SPY ETF")
            for idx, d in enumerate(dates):
                conn.execute(
                    "INSERT INTO daily_bars "
                    "(symbol, date, open, high, low, close, volume, source, fetched_at) "
                    "VALUES ('SPY', ?, 600, 601, 599, 600, 1000, 'syn', ?)",
                    (d, f"t{idx}"),
                )
            conn.commit()
        return conn

    # 1) Post-close trading day returns today even when SPY bar hasn't landed yet
    c1 = _fresh_conn("postclose", ["2026-12-22"])
    try:
        assert _resolve_options_session_date(c1, datetime(2026, 12, 23, 21, 30, tzinfo=UTC)) == (
            "2026-12-23"
        )
    finally:
        c1.close()

    # 2) Closed Friday holiday (Christmas) post-close returns prior trading day (Thu 2026-12-24)
    c2 = _fresh_conn("holiday", ["2026-12-24"])
    try:
        assert _resolve_options_session_date(c2, datetime(2026, 12, 25, 22, 0, tzinfo=UTC)) == (
            "2026-12-24"
        )
    finally:
        c2.close()

    # 3) Future & weekend SPY bars ignored on Sat 2026-12-26
    c3 = _fresh_conn("future_wknd", ["2026-12-24", "2026-12-26", "2026-12-28"])
    try:
        assert _resolve_options_session_date(c3, datetime(2026, 12, 26, 15, 0, tzinfo=UTC)) == (
            "2026-12-24"
        )
    finally:
        c3.close()

    # 4) Weekend SPY bar ignored on Wed pre-market 2026-12-23 05:00 NY
    c4 = _fresh_conn("pre_wknd", ["2026-12-20"])
    try:
        assert _resolve_options_session_date(c4, datetime(2026, 12, 23, 10, 0, tzinfo=UTC)) == (
            "2026-12-22"
        )
    finally:
        c4.close()

    # 5) Malformed SPY bar dates ("not-a-date" and "") never raise or return ""
    for label, bad_date in (("bad", "not-a-date"), ("empty", "")):
        cb = _fresh_conn(f"malformed_{label}", [])
        try:
            monkeypatch.setattr(
                store,
                "recent_bars",
                lambda *a, _d=bad_date, **kw: {"SPY": [Bar(_d, 1, 1, 1, 1, None)]},
            )
            assert _resolve_options_session_date(cb, datetime(2026, 12, 26, 15, 0, tzinfo=UTC)) == (
                "2026-12-24"
            )
            assert _resolve_options_session_date(cb, datetime(2026, 12, 23, 10, 0, tzinfo=UTC)) == (
                "2026-12-22"
            )
        finally:
            cb.close()

    # 6) Missing SPY bars fall back cleanly to previous_trading_day
    monkeypatch.undo()
    c6 = _fresh_conn("missing", [])
    try:
        assert _resolve_options_session_date(c6, datetime(2026, 12, 23, 10, 0, tzinfo=UTC)) == (
            "2026-12-22"
        )
        assert _resolve_options_session_date(c6, datetime(2026, 12, 26, 15, 0, tzinfo=UTC)) == (
            "2026-12-24"
        )
    finally:
        c6.close()


def test_w3_refresh_fed_rate_path_reports_breaker_message(
    w3_env: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, db_file = w3_env
    monkeypatch.setattr(fed_futures, "ZQ_BACKOFF_SECONDS", ())
    monkeypatch.setattr(fed_futures, "ZQ_RATE_PER_SEC", 1000.0)

    def always_429(req: httpx.Request) -> httpx.Response:
        return httpx.Response(429)

    conn = db.connect(db_file)
    try:
        with httpx.Client(
            base_url="https://yahoo.test",
            transport=httpx.MockTransport(always_429),
        ) as y_http:
            res = refresh_act.refresh_fed_rate_path(
                conn,
                None,
                y_http,
                datetime(2026, 12, 23, 10, 0, tzinfo=UTC),
            )
    finally:
        conn.close()
    assert len(res) == 1
    assert res[0].symbol == "FF_FUT_STRIP"
    assert res[0].status == "failed"
    assert "429" in (res[0].message or "")
    assert "熔断" in (res[0].message or "")
