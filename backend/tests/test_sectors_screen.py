"""Sector page and drawer against a temp database."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.data import longbridge, store
from app.data.fmp import Holding
from app.db import connect
from app.deps import get_now
from app.domain.bars import Bar
from app.main import app
from tests.test_market_screen import NOW, dates
from tests.test_refresh import holding_row


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "test.sqlite"))
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def seed(symbol: str, values: list[float], volume: float = 1000.0) -> None:
    conn = connect()
    store.upsert_instrument(conn, symbol, "etf", None)
    bars = [Bar(d, v, v, v, v, volume) for d, v in zip(dates(len(values)), values, strict=True)]
    store.upsert_bars(conn, symbol, bars, "fmp", "t")
    conn.commit()
    conn.close()


def test_empty_database_lists_every_etf_without_values(client):
    body = client.get("/api/screens/sectors").json()
    assert [(g["key"], len(g["rows"]), g["computed"]) for g in body["groups"]] == [
        ("xl", 11, 0),
        ("themes", 18, 0),
        ("styles", 7, 0),
    ]
    assert body["trails"] == []
    assert [c["key"] for c in body["summary"]] == ["OFF_DEF", "MTUM_USMV"]
    assert body["flows_connected"] is False
    assert body["groups"][0]["rows"][0]["gap"] == "没有日线"
    assert [row["symbol"] for row in body["groups"][2]["rows"]] == [
        "QQQ",
        "IWM",
        "RSP",
        "MTUM",
        "USMV",
        "SPY",
        "DJI",
    ]


def test_rows_are_relative_to_spy_with_volume_and_flows(client):
    seed("SPY", [100.0] * 30)
    seed("XLK", [100.0] * 25 + [110.0] * 5)
    conn = connect()
    flow = longbridge.Flow(dates(30)[-1], 300.0, 100.0, 0, 0, 0, 0)
    store.upsert_flow(conn, "XLK", flow, "t")
    conn.commit()

    body = client.get("/api/screens/sectors").json()
    xlk = body["groups"][0]["rows"][0]
    assert xlk["symbol"] == "XLK"
    assert xlk["rel_1d"] == pytest.approx(0.0)
    assert xlk["rel_1w"] == pytest.approx(10.0)
    assert [t["period"] for t in body["trails"] if t["symbol"] == "XLK"] == ["day"]
    assert xlk["rel_3m"] is None
    assert xlk["gap"] == "区间收益历史不足"
    assert xlk["rvol_1d"] == pytest.approx(1.0)
    assert (xlk["large_net"], xlk["large_net_5d"]) == (200.0, None)
    assert body["groups"][0]["computed"] == 1
    assert body["flows_connected"] is True


def test_drawer_has_chart_ratio_and_holdings(client):
    seed("SPY", [100.0] * 60)
    seed("SMH", [100.0 + i for i in range(60)])
    conn = connect()
    holdings = [holding_row("SMH", "NVDA", 21.0), holding_row("SMH", "SKHY.KS", 4.0)]
    store.replace_holdings(
        conn,
        "SMH",
        [Holding(h["asset"], h["name"], h["weightPercentage"], "2026-11-06") for h in holdings],
        "t",
    )
    conn.commit()

    body = client.get("/api/screens/sector", params={"symbol": "SMH"}).json()
    assert len(body["candles"]) == 60
    assert body["ma_labels"] == ["50 日线", "200 日线"]
    assert len(body["ma_short"]) == 11 and body["ma_long"] == []
    assert body["ratio"][-1]["value"] == pytest.approx(1.59)
    assert [(h["symbol"], h["us_listed"]) for h in body["holdings"]] == [
        ("NVDA", True),
        ("SKHY.KS", False),
    ]
    assert body["holdings_as_of"] == "2026-11-06"

    week = client.get("/api/screens/sector", params={"symbol": "SMH", "period": "week"}).json()
    assert week["ma_labels"] == ["10 周线", "40 周线"]


def test_weekly_volume_average_skips_the_unfinished_week(client):
    conn = connect()
    store.upsert_instrument(conn, "XLK", "etf", None)
    store.upsert_instrument(conn, "SPY", "etf", None)
    monday = date(2026, 6, 15)
    bars = []
    for week in range(21):
        start = monday + timedelta(days=7 * week)
        for offset in range(5):
            day = (start + timedelta(days=offset)).isoformat()
            bars.append(Bar(day, 10, 10, 10, 10, 100))
    store.upsert_bars(conn, "XLK", bars, "fmp", "t")
    store.upsert_bars(conn, "SPY", bars, "fmp", "t")
    conn.commit()
    body = client.get("/api/screens/sector", params={"symbol": "XLK", "period": "week"}).json()
    assert body["volume"][-1]["time"] == "2026-11-02"
    assert body["volume_ma20"][-1]["time"] == "2026-10-26"
    assert body["volume_ma20"][-1]["value"] == pytest.approx(500)


def test_drawer_lists_all_stored_holdings_without_top15_truncation(client):
    seed("SPY", [100.0] * 5)
    seed("XLK", [100.0] * 5)
    conn = connect()
    store.replace_holdings(
        conn,
        "XLK",
        [Holding(f"S{i:02d}", f"Name {i}", 100 - i, "2026-11-06") for i in range(16)],
        "t",
    )
    conn.commit()
    body = client.get("/api/screens/sector", params={"symbol": "XLK"}).json()
    assert [h["symbol"] for h in body["holdings"]] == [f"S{i:02d}" for i in range(16)]
    assert body["holdings_total_count"] == 16


def test_drawer_is_only_for_sector_etfs(client):
    assert client.get("/api/screens/sector", params={"symbol": "MU"}).status_code == 404


def test_custom_basket_series_is_stored_on_materialize_not_on_get(client):
    from app.screens.sectors import materialize_baskets

    seed("CRWV", [10, 20, 30])
    seed("NBIS", [10, 10, 20])
    seed("EQIX", [10, 30, 30])
    # ecosystem_giant (`ORCL`) must NEVER dilute index bar synthesis.
    seed("ORCL", [10, 100, 100])
    # GET /api/screens/sectors must stay strictly read-only and never write to daily_bars.
    resp = client.get("/api/screens/sectors")
    assert resp.status_code == 200
    conn = connect()
    assert store.get_bars(conn, "AIDC") == []
    gen_before = store.read_generation(conn)

    # Write-side materialization persists basket bars/holdings and bumps generation.
    updated = materialize_baskets(conn, "2026-11-06T22:00:00+00:00")
    assert updated >= 1
    assert store.read_generation(conn) == gen_before + 1
    from app.data import baskets as data_baskets

    bars = store.get_bars(conn, "AIDC")
    constituent_rows = data_baskets.get_basket_constituents(conn, "AIDC")
    holdings = [row["asset"] for row in constituent_rows]
    assert store.get_holdings(conn, "AIDC") == []
    assert store.instrument(conn, "AIDC")["kind"] == "basket"
    source = conn.execute(
        "SELECT source FROM daily_bars WHERE symbol = 'AIDC' ORDER BY date DESC LIMIT 1"
    ).fetchone()[0]
    conn.close()
    from app.universe import BASKET_ALL_MEMBERS

    assert [bar.date for bar in bars] == dates(3)
    # linked_basket chains daily equal-weight returns from 100:
    # day 1->2: mean(1.0, 0.0, 2.0) = +1.0 (100 -> 200);
    # day 2->3: mean(0.5, 1.0, 0.0) = +0.5 (200 -> 300.0).
    assert bars[-1].close == pytest.approx(300.0)
    assert set(holdings) == set(BASKET_ALL_MEMBERS["AIDC"])
    orcl_row = next(row for row in constituent_rows if row["asset"] == "ORCL")
    assert float(orcl_row["weight"]) == 0.0
    assert str(orcl_row["role"]) == "ecosystem_giant"
    assert source == "basket"
