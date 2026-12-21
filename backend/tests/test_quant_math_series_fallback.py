"""Unit tests for `/api/math/*` `series_points` fallback (FRED / CBOE / negative-value series)."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, deps
from app.data import store
from app.domain.bars import Bar
from app.main import app
from app.screens import memo

NOW = datetime(2026, 12, 20, 15, 0, tzinfo=UTC)


def _trading_dates(n: int, *, start: date = date(2025, 1, 2)) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _seed_series_db(db_path: Path) -> list[str]:
    dates = _trading_dates(140)
    stamp = NOW.isoformat()
    conn = db.connect(db_path)
    try:
        # Seed SPY bars so factor OLS has a benchmark factor available.
        store.upsert_instrument(conn, "SPY", "etf", "SPDR S&P 500")
        spy_bars: list[Bar] = []
        px = 500.0
        for idx, d in enumerate(dates):
            px *= 1.0 + 0.0004 + 0.006 * math.sin(idx * 0.19)
            spy_bars.append(
                Bar(
                    date=d,
                    open=round(px * 0.999, 4),
                    high=round(px * 1.005, 4),
                    low=round(px * 0.995, 4),
                    close=round(px, 4),
                    volume=1_000_000.0,
                )
            )
        store.upsert_bars(conn, "SPY", spy_bars, "synthetic", stamp)

        # BAA10Y: mean-reverting positive spread levels (only in series_points, NOT daily_bars).
        baa_pts: list[tuple[str, float]] = []
        val = 1.85
        for idx, d in enumerate(dates):
            val = 1.85 + 0.72 * (val - 1.85) + 0.08 * math.sin(idx * 0.37)
            baa_pts.append((d, round(val, 4)))
        store.upsert_series(conn, "BAA10Y", baa_pts, "fred", stamp)

        # HY_OAS: positive credit spread series.
        hy_pts = [
            (d, round(3.40 + 0.35 * math.sin(idx * 0.15) + 0.10 * math.cos(idx * 0.41), 4))
            for idx, d in enumerate(dates)
        ]
        store.upsert_series(conn, "HY_OAS", hy_pts, "fred", stamp)

        # CBOE_VIX1D: stored under `CBOE_VIX1D`, queried via alias `VIX1D` / `vix1d`.
        vix1d_pts = [
            (d, round(15.5 + 3.2 * math.sin(idx * 0.27) + 1.1 * math.cos(idx * 0.11), 4))
            for idx, d in enumerate(dates)
        ]
        store.upsert_series(conn, "CBOE_VIX1D", vix1d_pts, "cboe", stamp)

        # REAL10Y: crosses zero and includes negative real yields (unsafe for pct return).
        real10y_pts = [
            (d, round(-0.65 + 0.012 * idx + 0.18 * math.sin(idx * 0.23), 4))
            for idx, d in enumerate(dates)
        ]
        store.upsert_series(conn, "REAL10Y", real10y_pts, "fred", stamp)

        # SOFR: funding rate series for metrics/factors verification.
        sofr_pts = [
            (d, round(4.35 + 0.05 * math.sin(idx * 0.21) + 0.02 * math.cos(idx * 0.47), 4))
            for idx, d in enumerate(dates)
        ]
        store.upsert_series(conn, "SOFR", sofr_pts, "fred", stamp)

        # SINGLE_PT: only 1 finite point -> ok for levels, 404 for use_returns / vol.
        store.upsert_series(conn, "SINGLE_PT", [(dates[-1], 2.5)], "fred", stamp)

        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()
    return dates


@pytest.fixture()
def series_math_client(tmp_path: Path):
    db_path = tmp_path / "series_math.sqlite"
    dates = _seed_series_db(db_path)
    memo.clear()

    def _override_read_conn():
        conn = db.connect(db_path, readonly=True)
        try:
            yield conn
        finally:
            conn.close()

    app.dependency_overrides[deps.get_read_conn] = _override_read_conn
    app.dependency_overrides[deps.get_now] = lambda: NOW
    client = TestClient(app)
    try:
        yield client, dates
    finally:
        app.dependency_overrides.clear()
        memo.clear()


def test_stationarity_falls_back_to_series_points_for_baa10y_hy_oas_and_vix1d(
    series_math_client,
):
    client, dates = series_math_client

    # 1. BAA10Y raw levels via `symbol` (not in daily_bars -> series_points fallback).
    r_baa = client.post(
        "/api/math/stationarity",
        json={"symbol": "BAA10Y", "use_returns": False},
    )
    assert r_baa.status_code == 200, r_baa.text
    d_baa = r_baa.json()
    assert d_baa["schema_version"] == "tb.math.stationarity/1"
    assert d_baa["as_of"] == dates[-1]
    assert d_baa["n_obs"] == len(dates)
    assert d_baa["stationarity"]["valid"] is True

    # Point-in-time `as_of` truncation works on series_points fallback.
    cutoff = dates[99]
    r_baa_pit = client.post(
        "/api/math/stationarity",
        json={"symbol": "baa10y", "use_returns": False, "as_of": cutoff},
    )
    assert r_baa_pit.status_code == 200, r_baa_pit.text
    assert r_baa_pit.json()["as_of"] == cutoff
    assert r_baa_pit.json()["n_obs"] == 100

    # 2. HY_OAS with `use_returns=True` -> first differences (len - 1).
    r_hy = client.post(
        "/api/math/stationarity",
        json={"symbol": "HY_OAS", "use_returns": True},
    )
    assert r_hy.status_code == 200, r_hy.text
    d_hy = r_hy.json()
    assert d_hy["as_of"] == dates[-1]
    assert d_hy["n_obs"] == len(dates) - 1
    assert d_hy["stationarity"]["valid"] is True

    # 3. VIX1D resolves `CBOE_VIX1D` alias via both `symbol` and `series_key`.
    r_v1d_sym = client.post(
        "/api/math/stationarity",
        json={"symbol": "VIX1D", "use_returns": False},
    )
    assert r_v1d_sym.status_code == 200, r_v1d_sym.text
    assert r_v1d_sym.json()["as_of"] == dates[-1]
    assert r_v1d_sym.json()["n_obs"] == len(dates)

    r_v1d_key = client.post(
        "/api/math/stationarity",
        json={"series_key": "vix1d", "use_returns": True},
    )
    assert r_v1d_key.status_code == 200, r_v1d_key.text
    assert r_v1d_key.json()["as_of"] == dates[-1]
    assert r_v1d_key.json()["n_obs"] == len(dates) - 1


def test_vol_metrics_and_factors_fallback_to_series_level_diff_for_negative_real10y(
    series_math_client,
):
    client, dates = series_math_client

    # REAL10Y crosses zero and has negative values -> level diff avoids divide-by-zero / sign flip.
    r_vol = client.post(
        "/api/math/vol",
        json={"symbol": "REAL10Y", "window": 120, "fit_mle": True},
    )
    assert r_vol.status_code == 200, r_vol.text
    d_vol = r_vol.json()
    assert d_vol["schema_version"] == "tb.math.vol/1"
    assert d_vol["return_basis"] == "series_level_diff"
    assert d_vol["as_of"] == dates[-1]
    assert d_vol["n_obs"] == 120
    assert d_vol["ewma_vol_ann_pct"] is not None
    assert math.isfinite(d_vol["ewma_vol_ann_pct"])

    # Metrics endpoint cleanly consumes `series_level_diff` without crashing.
    r_met = client.post("/api/math/metrics", json={"symbol": "SOFR", "window": 100})
    assert r_met.status_code == 200, r_met.text
    d_met = r_met.json()
    assert d_met["return_basis"] == "series_level_diff"
    assert d_met["as_of"] == dates[-1]
    assert d_met["n_obs"] == 100

    # Factors endpoint aligns `series_level_diff` dates cleanly against SPY bars.
    r_fac = client.post(
        "/api/math/factors",
        json={"symbol": "REAL10Y", "factor_symbols": ["SPY"], "window": 100},
    )
    assert r_fac.status_code == 200, r_fac.text
    d_fac = r_fac.json()
    assert d_fac["return_basis"] == "series_level_diff"
    assert d_fac["as_of"] == dates[-1]
    assert d_fac["factor_ols"]["valid"] is True


def test_missing_or_insufficient_series_returns_404(series_math_client):
    client, _dates = series_math_client

    r_miss_stat = client.post(
        "/api/math/stationarity",
        json={"symbol": "MISSING_MACRO_XYZ", "use_returns": False},
    )
    assert r_miss_stat.status_code == 404

    r_miss_vol = client.post("/api/math/vol", json={"symbol": "MISSING_MACRO_XYZ"})
    assert r_miss_vol.status_code == 404

    # Single-point series has <2 observations -> 404 for use_returns=True and /api/math/vol.
    r_single_ret = client.post(
        "/api/math/stationarity",
        json={"symbol": "SINGLE_PT", "use_returns": True},
    )
    assert r_single_ret.status_code == 404

    r_single_vol = client.post("/api/math/vol", json={"symbol": "SINGLE_PT"})
    assert r_single_vol.status_code == 404
