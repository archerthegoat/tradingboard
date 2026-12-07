"""Market dashboard endpoint against a temp database."""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.data import store
from app.db import connect
from app.deps import get_now
from app.domain.bars import Bar
from app.main import app

NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "test.sqlite"))
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def dates(n: int) -> list[str]:
    first = date(2025, 1, 1)
    return [(first + timedelta(days=i)).isoformat() for i in range(n)]


def seed(symbol: str, values: list[float]) -> None:
    conn = connect()
    bars = [Bar(d, v, v, v, v, None) for d, v in zip(dates(len(values)), values, strict=True)]
    store.upsert_bars(conn, symbol, bars, "fmp", "t")
    conn.commit()
    conn.close()


def seed_series(key: str, values: list[float]) -> None:
    conn = connect()
    store.upsert_series(conn, key, list(zip(dates(len(values)), values, strict=True)), "fred", "t")
    conn.commit()
    conn.close()


def cards(body) -> dict[str, dict]:
    return {c["key"]: c for g in body["groups"] for c in g["cards"]}


def test_empty_database_still_lists_every_reading(client):
    body = client.get("/api/screens/market").json()
    assert [g["title"] for g in body["groups"]] == [
        "股市",
        "情绪",
        "集中度",
        "流动性",
        "风险",
        "利率",
        "商品",
    ]
    spx = cards(body)["SPX"]
    assert (spx["value"], spx["state"], spx["sparkline"]) == (None, "unknown", [])
    assert cards(body)["NDX"]["state"] is None
    summary = body["summary"]
    assert summary["conclusion"]["key"] == "unknown"
    assert [c["state"] for c in summary["channels"]] == ["unknown"] * 3
    assert summary["changes"] == []
    assert len(body["sectors"]) == 11


def test_readings_states_and_derived_values(client):
    seed("SPX", [100.0 + i for i in range(260)])
    seed("VIX", [15.0] * 259 + [30.0])
    seed_series("VIX3M", [20.0] * 260)
    seed("US10Y", [4.0] * 259 + [4.25])
    seed("US3M", [3.5] * 260)
    seed_series("US2Y", [3.75] * 260)

    body = client.get("/api/screens/market").json()
    by_key = cards(body)

    assert by_key["SPX"]["value"] == 359.0
    assert by_key["SPX"]["state"] == "normal"
    assert by_key["SPX"]["trend"]["label"] == "上升"
    assert by_key["SPX"]["risk_off"] == "down"
    assert len(by_key["SPX"]["sparkline"]) == 63
    assert (by_key["VIX"]["state"], by_key["VIX"]["state_since"]) == ("high", dates(260)[-1])
    assert by_key["VIX_RATIO"]["value"] == pytest.approx(1.5)
    assert by_key["US10Y"]["change_1d"] == pytest.approx(0.25)
    assert by_key["US10Y"]["change_mode"] == "diff"
    assert by_key["CURVE"]["value"] == pytest.approx(0.75)
    assert by_key["CURVE_2Y"]["value"] == pytest.approx(0.5)
    assert "OFF_DEF" not in by_key
    assert "IWM_NDX" not in by_key
    assert "RSP_SPY" not in by_key
    assert body["as_of"] == dates(260)[-1]
    # No credit data yet: the conclusion waits for every channel.
    assert body["summary"]["conclusion"]["key"] == "unknown"


def test_today_waits_for_data(client):
    today = client.get("/api/screens/market").json()["today"]
    assert today["environment"]["conclusion"] == "数据不足"
    env = today["environment"]
    assert env["stance"] is None
    assert "cash_floor" not in env
    assert "sentence" not in env
    assert "tiers_version" not in env
    assert (env["sentiment"], env["appetite"], env["concentration"]) == (
        "数据不足",
        "数据不足",
        "数据不足",
    )
    assert "direction" not in today


def test_today_reports_objective_stance_without_cash_floor(client):
    seed("SPX", [100.0 + i for i in range(260)])
    seed("VIX", [15.0] * 259 + [30.0])
    seed_series("VIX3M", [20.0] * 260)
    seed("HYG", [80.0] * 260)
    seed("IEF", [95.0] * 260)

    env = client.get("/api/screens/market").json()["today"]["environment"]
    assert env["stance"] == "保持保守"
    assert (env["sentiment"], env["appetite"]) == ("偏紧", "稳定")
    assert "cash_floor" not in env
    assert "sentence" not in env
    assert "tiers_version" not in env


def test_conclusion_and_changes_since_the_previous_session(client):
    seed("SPX", [100.0 + i for i in range(260)])
    seed("VIX", [15.0] * 259 + [30.0])
    seed_series("VIX3M", [20.0] * 260)
    seed("HYG", [80.0] * 260)
    seed("IEF", [95.0] * 260)

    summary = client.get("/api/screens/market").json()["summary"]
    assert summary["conclusion"] == {
        "key": "vol_shock",
        "name": "情绪性波动",
        "level": "alert",
        "note": "波动先行，价格和信用尚未确认",
        "since": dates(260)[-1],
        "duration_days": 1,
    }
    assert summary["previous_conclusion"] == "顺势"
    assert summary["previous_date"] == dates(260)[-2]
    assert {c["key"]: c["state"] for c in summary["channels"]} == {
        "trend": "normal",
        "volatility": "high",
        "credit": "normal",
    }
    assert summary["changes"] == [
        {"label": "VIX", "before": "normal", "after": "high"},
        {"label": "VIX ÷ VIX3M", "before": "normal", "after": "high"},
    ]


def test_equal_weight_lag_is_called_concentration(client):
    seed("SPY", [100.0] * 9 + [110.0] * 21)
    seed("RSP", [100.0] * 30)
    seed("XLK", [100.0] * 25 + [110.0] * 5)
    seed("XLE", [100.0] * 25 + [90.0] * 5)
    body = client.get("/api/screens/market").json()
    env = body["today"]["environment"]
    card = cards(body)["RSP_EXCESS"]
    assert card["value"] == pytest.approx(-10.0)
    assert card["label"] == "等权相对标普"
    assert env["concentration"] == "集中在权重股"
    assert cards(body)["SMH_EXCESS"]["label"] == "半导体相对标普"
    assert cards(body)["XLK_EXCESS"]["label"] == "科技相对标普"
    assert cards(body)["XLI_EXCESS"]["label"] == "工业相对标普"
    assert cards(body)["DJI_EXCESS"]["label"] == "道指相对标普"
    breadth = cards(body)["XL_BREADTH"]
    assert breadth["value"] == pytest.approx(50.0)


def test_equal_weight_and_russell_are_not_ratios_against_spy(client):
    seed("RSP", [50.0] * 25 + [55.0] * 5)
    seed("SPY", [100.0] * 25 + [130.0] * 5)
    seed("RUT", [200.0] * 25 + [220.0] * 5)
    seed("NDX", [100.0] * 30)
    by_key = cards(client.get("/api/screens/market").json())
    assert by_key["RSP"]["value"] == 55.0
    assert by_key["RSP"]["change_1w"] == pytest.approx(10.0)
    assert by_key["RSP"]["label"] == "标普等权"
    assert by_key["RUT_NDX"]["value"] == pytest.approx(220.0)
    assert by_key["RUT_NDX"]["change_1w"] == pytest.approx(10.0)


def test_sector_strip_is_each_etfs_own_change(client):
    seed("SPY", [100.0] * 25 + [120.0] * 5)
    seed("XLK", [100.0] * 25 + [110.0] * 5)
    strip = {s["symbol"]: s for s in client.get("/api/screens/market").json()["sectors"]}
    assert strip["XLK"]["change_1w"] == pytest.approx(10.0)
    assert strip["XLE"]["change_1w"] is None


def test_mini_charts_cover_one_year(client):
    seed("SPX", [100.0 + i for i in range(400)])
    charts = {c["key"]: c for c in client.get("/api/screens/market").json()["charts"]}
    assert list(charts) == ["spx", "vix", "curve", "credit"]
    spx = charts["spx"]
    assert [line["name"] for line in spx["lines"]] == ["SPX", "200 日均线"]
    assert len(spx["lines"][0]["points"]) == 252


def test_market_vix_ratio_prefers_cboe_vix3m_over_lagging_fred_vix3m(client):
    from app.screens import events as events_screen

    seed("VIX", [20.0] * 29 + [25.0])
    # FRED VIX3M lags by 1 session (29 pts), while official CBOE_VIX3M is current (30 pts).
    seed_series("VIX3M", [20.0] * 29)
    seed_series("CBOE_VIX3M", [20.0] * 29 + [25.0])
    by_key = cards(client.get("/api/screens/market").json())
    assert by_key["VIX_RATIO"]["as_of"] == by_key["VIX"]["as_of"]
    assert by_key["VIX_RATIO"]["value"] == pytest.approx(1.0)

    # Events screen `VIX_RATIO` series matches MarketPage freshness preference.
    conn = connect()
    try:
        ev_inputs = events_screen.load_event_inputs(conn, needed_readings=frozenset({"VIX_RATIO"}))
    finally:
        conn.close()
    assert ev_inputs.series["VIX_RATIO"][-1] == (by_key["VIX"]["as_of"], pytest.approx(1.0))
