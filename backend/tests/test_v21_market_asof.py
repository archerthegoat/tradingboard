"""v21.1 market & sectors as-of clarity tests: weekly close_date, RRG headers, and lag_sessions."""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.data import store
from app.db import connect
from app.deps import get_now
from app.domain.bars import Bar
from app.main import app
from app.screens import market as market_screen_mod
from app.screens import sectors as sectors_screen_mod

HOLIDAY_NOW = datetime(2026, 12, 29, 4, 0, tzinfo=UTC)


def _trading_days_through_holiday_week() -> list[str]:
    """Weekdays from 2026-06-01 through 2026-12-28, omitting Christmas Day 2026-12-25."""
    start = date(2026, 6, 1)
    end = date(2026, 12, 28)
    out: list[str] = []
    cur = start
    while cur <= end:
        iso = cur.isoformat()
        if cur.weekday() < 5 and iso != "2026-12-25":
            out.append(iso)
        else:
            pass
        cur += timedelta(days=1)
    return out


def _seed_bars(
    symbol: str,
    days: list[str],
    base: float = 100.0,
    slope: float = 0.25,
    kind: str = "etf",
) -> None:
    conn = connect()
    store.upsert_instrument(conn, symbol, kind, None)
    bars = [
        Bar(
            d,
            base + i * slope,
            base + i * slope + 0.5,
            base + i * slope - 0.5,
            base + i * slope,
            1000.0,
        )
        for i, d in enumerate(days)
    ]
    store.upsert_bars(conn, symbol, bars, "fmp", "t")
    conn.commit()
    conn.close()


def _seed_fred(key: str, days: list[str], value: float) -> None:
    conn = connect()
    store.upsert_series(conn, key, [(d, value) for d in days], "fred", "t")
    conn.commit()
    conn.close()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "test.sqlite"))
    sectors_screen_mod._clear_tier_cache()
    app.dependency_overrides[get_now] = lambda: HOLIDAY_NOW
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    sectors_screen_mod._clear_tier_cache()


def test_sectors_weekly_close_date_rrg_as_of_and_row_lag(client):
    full_days = _trading_days_through_holiday_week()
    assert full_days[-5:] == [
        "2026-12-21",
        "2026-12-22",
        "2026-12-23",
        "2026-12-24",
        "2026-12-28",
    ]
    days_thru_dec24 = [d for d in full_days if d <= "2026-12-24"]
    days_thru_dec23 = [d for d in full_days if d <= "2026-12-23"]

    _seed_bars("SPY", full_days, base=500.0, slope=0.3)
    _seed_bars("XLK", full_days, base=200.0, slope=0.45)
    _seed_bars("XLE", full_days, base=90.0, slope=0.1)
    _seed_bars("XRT", days_thru_dec24, base=75.0, slope=0.2)
    _seed_bars("XME", days_thru_dec24, base=60.0, slope=0.15)
    _seed_bars("XLF", days_thru_dec23, base=45.0, slope=0.18)

    resp = client.get("/api/screens/sectors")
    assert resp.status_code == 200
    body = resp.json()

    assert body["as_of"] == "2026-12-28"
    assert body["weekly_rrg_as_of"] == "2026-12-24"
    assert body["daily_rrg_as_of"] == "2026-12-28"

    weekly_xlk = next(t for t in body["trails"] if t["symbol"] == "XLK" and t["period"] == "week")
    last_w = weekly_xlk["points"][-1]
    assert last_w["date"] == "2026-12-21"
    assert last_w["close_date"] == "2026-12-24"

    # Per-symbol close_date stays honest when a sector missed Thursday 2026-12-24.
    weekly_xlf = next(t for t in body["trails"] if t["symbol"] == "XLF" and t["period"] == "week")
    last_xlf_w = weekly_xlf["points"][-1]
    assert last_xlf_w["date"] == "2026-12-21"
    assert last_xlf_w["close_date"] == "2026-12-23"

    daily_xlk = next(t for t in body["trails"] if t["symbol"] == "XLK" and t["period"] == "day")
    last_d = daily_xlk["points"][-1]
    assert last_d["date"] == "2026-12-28"
    assert last_d["close_date"] == "2026-12-28"

    rows = {r["symbol"]: r for g in body["groups"] for r in g["rows"]}
    assert rows["XLK"]["as_of"] == "2026-12-28"
    assert rows["XLK"]["lag_sessions"] == 0
    assert rows["XRT"]["as_of"] == "2026-12-24"
    assert rows["XRT"]["lag_sessions"] == 1
    assert rows["XME"]["as_of"] == "2026-12-24"
    assert rows["XME"]["lag_sessions"] == 1
    assert rows["XLF"]["as_of"] == "2026-12-23"
    assert rows["XLF"]["lag_sessions"] == 2


def test_market_cross_asset_and_card_lag_sessions_without_forward_fill(client):
    full_days = _trading_days_through_holiday_week()
    days_thru_dec24 = [d for d in full_days if d <= "2026-12-24"]
    weekly_nfci_days = [
        d for d in full_days if date.fromisoformat(d).weekday() == 4 and d <= "2026-12-18"
    ]

    _seed_bars("SPX", full_days, base=5800.0, slope=2.0, kind="index")
    _seed_bars("SPY", full_days, base=580.0, slope=0.2, kind="etf")
    _seed_bars("DBC", days_thru_dec24, base=22.0, slope=0.02, kind="etf")
    _seed_bars("GLD", days_thru_dec24, base=240.0, slope=0.1, kind="etf")
    _seed_bars("UUP", days_thru_dec24, base=28.0, slope=0.01, kind="etf")
    _seed_bars("WTI", days_thru_dec24, base=70.0, slope=0.05, kind="index")
    _seed_bars("GOLD", days_thru_dec24, base=2600.0, slope=1.0, kind="index")
    _seed_fred("NFCI", weekly_nfci_days, -0.45)

    resp = client.get("/api/screens/market")
    assert resp.status_code == 200
    body = resp.json()

    assert body["as_of"] == "2026-12-28"
    matrix_rows = {r["symbol"]: r for r in body["cross_asset_matrix"]["rows"]}
    assert matrix_rows["SPY"]["as_of"] == "2026-12-28"
    assert matrix_rows["SPY"]["lag_sessions"] == 0
    for sym in ("DBC", "GLD", "UUP"):
        assert matrix_rows[sym]["as_of"] == "2026-12-24"
        assert matrix_rows[sym]["lag_sessions"] == 1

    cards = {c["key"]: c for g in body["groups"] for c in g["cards"]}
    assert cards["SPX"]["as_of"] == "2026-12-28"
    assert cards["SPX"]["lag_sessions"] == 0
    assert cards["WTI"]["as_of"] == "2026-12-24"
    assert cards["WTI"]["lag_sessions"] == 1
    assert cards["GOLD"]["as_of"] == "2026-12-24"
    assert cards["GOLD"]["lag_sessions"] == 1
    assert cards["NFCI"]["cadence"] == "weekly"
    assert cards["NFCI"]["as_of"] == "2026-12-18"
    assert cards["NFCI"]["lag_sessions"] == 0


def test_cross_asset_matrix_falls_back_to_spx_dates_when_spy_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "fallback.sqlite"))
    full_days = _trading_days_through_holiday_week()
    days_thru_dec24 = [d for d in full_days if d <= "2026-12-24"]

    _seed_bars("SPX", full_days, base=5800.0, slope=2.0, kind="index")
    _seed_bars("GLD", full_days, base=240.0, slope=0.1, kind="etf")
    _seed_bars("DBC", days_thru_dec24, base=22.0, slope=0.02, kind="etf")

    conn = connect()
    try:
        matrix = market_screen_mod.build_cross_asset_matrix(conn)
    finally:
        conn.close()

    assert matrix.as_of == "2026-12-28"
    rows = {r.symbol: r for r in matrix.rows}
    assert rows["GLD"].as_of == "2026-12-28"
    assert rows["GLD"].lag_sessions == 0
    assert rows["DBC"].as_of == "2026-12-24"
    assert rows["DBC"].lag_sessions == 1


def test_volatility_credit_liquidity_lag_sessions(tmp_path, monkeypatch):
    from app.screens import volatility as volatility_screen_mod

    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "vol_lag.sqlite"))
    full_days = _trading_days_through_holiday_week()
    days_thru_dec24 = [d for d in full_days if d <= "2026-12-24"]

    _seed_bars("SPY", full_days, base=580.0, slope=0.5, kind="etf")
    _seed_bars("WTI", days_thru_dec24, base=75.0, slope=0.05, kind="future")
    _seed_bars("MOVE", days_thru_dec24, base=90.0, slope=0.1, kind="index")
    _seed_bars("US10Y", full_days, base=4.5, slope=0.01, kind="rate")
    weekly_days = [
        d for d in full_days if date.fromisoformat(d).weekday() == 4 or d == "2026-12-18"
    ]
    _seed_fred("NFCI", weekly_days, -0.4)

    conn = connect()
    try:
        screen = volatility_screen_mod.volatility_screen(conn)
    finally:
        conn.close()

    by_key = {c.key: c for c in screen.credit_liquidity}
    assert by_key["WTI"].as_of == "2026-12-24"
    assert by_key["WTI"].lag_sessions == 1
    assert by_key["MOVE"].as_of == "2026-12-24"
    assert by_key["MOVE"].lag_sessions == 1
    assert by_key["US10Y"].as_of == "2026-12-28"
    assert by_key["US10Y"].lag_sessions == 0
    assert by_key["NFCI"].cadence == "weekly"
    assert by_key["NFCI"].lag_sessions == 0
