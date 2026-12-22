"""Tests for SqueezeMetrics zero-key SPX daily GEX (+ DIX), pipeline, freshness, and screens."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.actions import refresh
from app.actions.watchlist import ensure_fixed
from app.data import freshness, squeezemetrics, store
from app.db import connect
from app.domain.bars import Bar
from app.main import app
from app.screens import market as market_screen
from app.screens import memo

# Friday 2026-11-06 10:00 New York: 2026-11-05 complete, 2026-11-06 still open.
NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


def _trading_days(count: int, end_day: date = date(2026, 11, 5)) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def test_parse_dix_csv_keeps_negative_and_zero_gex_and_validates_dix():
    sample = (
        "\ufeffdate,price,dix,gex\n"
        "2026-11-04,5820.5,0.442,-2500000000\n"
        "2026-11-02,5790.0,0.415,0.0\n"
        "2026-11-03,5800.0,1.25,1800000000\n"  # invalid dix > 1 dropped, valid gex kept
        "2026-11-05,5850.0,0.0,NaN\n"  # invalid dix == 0 & NaN gex dropped
        "bad-date,5800.0,0.42,1000000000\n"
        "2026-11-06,5860.0,,inf\n"
    )
    parsed = squeezemetrics.parse_dix_csv(sample)
    assert parsed["SM_SPX_GEX"] == [
        ("2026-11-02", 0.0),
        ("2026-11-03", 1_800_000_000.0),
        ("2026-11-04", -2_500_000_000.0),
    ]
    assert parsed["SM_SPX_DIX"] == [
        ("2026-11-02", 0.415),
        ("2026-11-04", 0.442),
    ]

    assert squeezemetrics.parse_dix_csv("   ") == {"SM_SPX_GEX": [], "SM_SPX_DIX": []}
    with pytest.raises(ValueError, match="missing required columns"):
        squeezemetrics.parse_dix_csv("date,price\n2026-11-05,5800\n")


def test_refresh_squeezemetrics_single_get_filters_open_session_and_non_blocking_errors():
    conn = connect(":memory:")
    try:
        calls: list[str] = []

        def ok_handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return httpx.Response(
                200,
                text=(
                    "date,price,dix,gex\n"
                    "2026-11-04,5800.0,0.42,-1200000000\n"
                    "2026-11-05,5840.0,0.43,5070000000\n"
                    "2026-11-06,5860.0,0.44,6100000000\n"
                ),
            )

        with httpx.Client(transport=httpx.MockTransport(ok_handler)) as http:
            res = refresh.refresh_squeezemetrics(conn, http, NOW)

        assert len(calls) == 1
        assert calls[0] == squeezemetrics.URL
        by_key = {r.symbol: r for r in res}
        assert by_key["SM_SPX_GEX"].status == "updated"
        assert by_key["SM_SPX_GEX"].new_bars == 2
        assert by_key["SM_SPX_DIX"].status == "updated"
        assert by_key["SM_SPX_DIX"].new_bars == 2
        # Open session 2026-11-06 MUST be filtered out; negative GEX MUST be preserved.
        assert store.get_series(conn, "SM_SPX_GEX") == [
            ("2026-11-04", -1_200_000_000.0),
            ("2026-11-05", 5_070_000_000.0),
        ]
        assert store.get_series(conn, "SM_SPX_DIX") == [
            ("2026-11-04", 0.42),
            ("2026-11-05", 0.43),
        ]

        # Targeted single-key refresh works and idempotently returns unchanged.
        with httpx.Client(transport=httpx.MockTransport(ok_handler)) as http:
            single_res = refresh.refresh_squeezemetrics(conn, http, NOW, keys=["SM_SPX_GEX"])
        assert [r.symbol for r in single_res] == ["SM_SPX_GEX"]
        assert single_res[0].status == "unchanged"

        # Upstream failure is strictly non-blocking and preserves existing DB rows.
        def err_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="unavailable")

        with httpx.Client(transport=httpx.MockTransport(err_handler)) as bad_http:
            fail_res = refresh.refresh_squeezemetrics(conn, bad_http, NOW)
        assert all(r.status == "failed" and r.non_blocking is True for r in fail_res)
        assert len(store.get_series(conn, "SM_SPX_GEX")) == 2

        # Freshness registration: group=macro, source=squeezemetrics, SLA=2, non-blocking.
        snap = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        sm_items = {it.key: it for it in snap.all_items if it.key in squeezemetrics.SERIES}
        assert set(sm_items) == set(squeezemetrics.SERIES)
        for item in sm_items.values():
            assert item.group == "macro"
            assert item.source == "squeezemetrics"
            assert item.sla_sessions == freshness.SLA_SQUEEZEMETRICS == 2
            assert item.state == "ok"
        assert set(squeezemetrics.SERIES).issubset(freshness.NON_BLOCKING_SUPPLEMENTAL_KEYS)
    finally:
        conn.close()


def test_refresh_catchup_and_unquarantine_support_targeted_squeezemetrics():
    conn = connect(":memory:")
    try:
        ensure_fixed(conn, NOW)
        stamp = NOW.isoformat(timespec="seconds")
        store.upsert_bars(
            conn, "SPY", [Bar("2026-11-05", 580, 581, 579, 580, 1e6)], "synthetic", stamp
        )
        store.upsert_series(conn, "SM_SPX_GEX", [("2026-10-20", -5e8)], "squeezemetrics", stamp)
        conn.commit()

        requested: list[str] = []

        def sm_handler(request: httpx.Request) -> httpx.Response:
            requested.append(str(request.url))
            return httpx.Response(
                200,
                text="date,price,dix,gex\n2026-11-05,5840.0,0.435,2400000000\n",
            )

        with httpx.Client(transport=httpx.MockTransport(sm_handler)) as sm_http:
            res = refresh.refresh_catchup(
                conn, None, None, None, None, NOW, squeezemetrics_http=sm_http
            )
        assert len(requested) == 1
        assert any(r.symbol == "SM_SPX_GEX" and r.status == "updated" for r in res)
        assert store.get_series(conn, "SM_SPX_GEX")[-1] == ("2026-11-05", 2_400_000_000.0)

        # Real unquarantine_symbols(..., heal=True) clears sticky quarantine and records state="ok".
        store.upsert_freshness(
            conn,
            dataset_key="SM_SPX_GEX",
            dataset_group="macro",
            source="squeezemetrics",
            as_of="2026-10-20",
            sla_sessions=freshness.SLA_SQUEEZEMETRICS,
            state="quarantined",
            last_error="boom",
            updated_at=stamp,
        )
        conn.commit()
        with httpx.Client(transport=httpx.MockTransport(sm_handler)) as sm_http:
            uq = refresh.unquarantine_symbols(
                conn,
                symbols=["SM_SPX_GEX"],
                heal=True,
                now=NOW,
                squeezemetrics_http=sm_http,
            )
        assert len(requested) == 2
        assert uq["cleared"] == ["SM_SPX_GEX"]
        fresh_row = store.list_freshness(conn)["SM_SPX_GEX"]
        assert fresh_row["state"] == "ok"
        assert fresh_row["as_of"] == "2026-11-05"
        assert fresh_row["last_error"] is None
    finally:
        conn.close()


def test_volatility_and_market_screens_gex_available_and_unavailable(tmp_path: Path, monkeypatch):
    days = _trading_days(260, date(2026, 11, 5))
    stamp = NOW.isoformat(timespec="seconds")

    # 1. Absent SM_SPX_GEX -> backward-compatible unavailable / None.
    empty_gex_db = tmp_path / "no_gex.sqlite"
    c0 = connect(empty_gex_db)
    try:
        ensure_fixed(c0, NOW)
        store.upsert_bars(
            c0,
            "SPY",
            [
                Bar(d, 580.0 + i * 0.1, 581.0 + i * 0.1, 579.0, 580.0 + i * 0.1, 1e6)
                for i, d in enumerate(days)
            ],
            "synthetic",
            stamp,
        )
        store.upsert_bars(
            c0,
            "SPX",
            [Bar(d, 5800.0 + i, 5810.0 + i, 5790.0, 5800.0 + i, 1e6) for i, d in enumerate(days)],
            "synthetic",
            stamp,
        )
        store.upsert_series(c0, "CBOE_VIX", [(d, 17.5) for d in days], "cboe", stamp)
        store.upsert_series(c0, "CBOE_VIX3M", [(d, 20.0) for d in days], "cboe", stamp)
        c0.commit()
    finally:
        c0.close()

    memo.clear()
    monkeypatch.setenv("TRADINGBOARD_DB", str(empty_gex_db))
    with TestClient(app) as client:
        v0 = client.get("/api/screens/volatility").json()
        m0 = client.get("/api/screens/market").json()
    assert v0["gex"]["available"] is False
    assert v0["gex"]["value"] is None
    assert v0["gex"]["regime"] == "unavailable"
    assert v0["gex"]["history"] == []
    assert m0["spx_gex"] is None

    # 2. Populated SM_SPX_GEX & SM_SPX_DIX (incl. negative regime check) -> full slot & summary.
    with_gex_db = tmp_path / "with_gex.sqlite"
    c1 = connect(with_gex_db)
    try:
        ensure_fixed(c1, NOW)
        store.upsert_bars(
            c1,
            "SPY",
            [
                Bar(d, 580.0 + i * 0.1, 581.0 + i * 0.1, 579.0, 580.0 + i * 0.1, 1e6)
                for i, d in enumerate(days)
            ],
            "synthetic",
            stamp,
        )
        store.upsert_bars(
            c1,
            "SPX",
            [Bar(d, 5800.0 + i, 5810.0 + i, 5790.0, 5800.0 + i, 1e6) for i, d in enumerate(days)],
            "synthetic",
            stamp,
        )
        store.upsert_series(c1, "CBOE_VIX", [(d, 17.5) for d in days], "cboe", stamp)
        store.upsert_series(c1, "CBOE_VIX3M", [(d, 20.0) for d in days], "cboe", stamp)
        gex_pts = [(d, (-1.5 + (i % 6) * 1.1) * 1e9) for i, d in enumerate(days[:-2])] + [
            (days[-2], 3_570_000_000.0),
            (days[-1], 5_070_000_000.0),
        ]
        dix_pts = [(d, 0.38 + (i % 10) * 0.01) for i, d in enumerate(days[:-1])] + [
            (days[-1], 0.4312)
        ]
        store.upsert_series(c1, "SM_SPX_GEX", gex_pts, "squeezemetrics", stamp)
        store.upsert_series(c1, "SM_SPX_DIX", dix_pts, "squeezemetrics", stamp)
        c1.commit()
    finally:
        c1.close()

    memo.clear()
    monkeypatch.setenv("TRADINGBOARD_DB", str(with_gex_db))
    with TestClient(app) as client:
        v1 = client.get("/api/screens/volatility").json()
        m1 = client.get("/api/screens/market").json()

    gex = v1["gex"]
    assert gex["available"] is True
    assert gex["value"] == 5.07
    assert gex["change_1d"] == 1.5
    assert gex["regime"] == "positive_dampening"
    assert gex["obs_count"] == 260
    assert gex["pct_1y"] is not None and 0.0 <= gex["pct_1y"] <= 100.0
    assert gex["pct_5y"] is None  # < 1000 obs -> honest None
    assert gex["dix_pct"] == 43.12
    assert gex["dix_pct_1y"] is not None
    assert gex["basis"] == "dealer_oi_assumption_eod"
    assert gex["source"] == "squeezemetrics"
    assert len(gex["history"]) == 252
    assert gex["history"][-1] == {"date": days[-1], "value": 5.07}

    mg = m1["spx_gex"]
    assert mg is not None
    assert mg["available"] is True
    assert mg["value_bn"] == 5.07
    assert mg["change_1d_bn"] == 1.5
    assert mg["regime"] == "positive_dampening"
    assert mg["pct_1y"] == gex["pct_1y"]
    assert mg["dix_pct"] == 43.12
    assert mg["as_of"] == days[-1]

    # Regime boundaries & causal truncation check
    assert market_screen.classify_gex_regime(-0.01) == "negative_amplifying"
    assert market_screen.classify_gex_regime(0.0) == "neutral"
    assert market_screen.classify_gex_regime(0.99) == "neutral"
    assert market_screen.classify_gex_regime(1.0) == "positive_dampening"
    assert market_screen.classify_gex_regime(None) == "unavailable"
    shocked = market_screen.compute_spx_gex_stats(
        gex_pts + [("2026-12-01", -99e9)],
        dix_pts + [("2026-12-01", 0.99)],
        as_of=days[-1],
    )
    assert shocked is not None and shocked["value"] == 5.07 and shocked["dix_pct"] == 43.12

    # Tiny negative (-0.004B) and near-1 (+0.996B) MUST classify on raw unrounded value, no -0.0.
    tiny_neg = market_screen.compute_spx_gex_stats([(days[-1], -4_000_000.0)], [], as_of=days[-1])
    assert tiny_neg is not None
    assert tiny_neg["regime"] == "negative_amplifying"
    assert tiny_neg["value"] == 0.0
    assert not math.copysign(1.0, float(tiny_neg["value"])) < 0.0
    near_one = market_screen.compute_spx_gex_stats([(days[-1], 996_000_000.0)], [], as_of=days[-1])
    assert near_one is not None
    assert near_one["regime"] == "neutral"
    assert near_one["value"] == 1.0

    # Missing same-day DIX MUST stay None (never silently forward-fill prior session's DIX).
    lagged_dix = market_screen.compute_spx_gex_stats(
        [(days[-2], 2_000_000_000.0), (days[-1], 3_000_000_000.0)],
        [(days[-2], 0.44)],
        as_of=days[-1],
    )
    assert lagged_dix is not None
    assert lagged_dix["as_of"] == days[-1]
    assert lagged_dix["dix_pct"] is None
    assert lagged_dix["dix_pct_1y"] is None

    # VolatilityScreen MUST clamp SM_SPX_GEX/DIX at screen `as_of` (no post-as_of leak).
    future_db = tmp_path / "future_gex.sqlite"
    c2 = connect(future_db)
    try:
        ensure_fixed(c2, NOW)
        store.upsert_bars(
            c2,
            "SPY",
            [
                Bar(d, 500 + i * 0.2, 501 + i * 0.2, 499 + i * 0.2, 500 + i * 0.2, 1e6)
                for i, d in enumerate(days)
            ],
            "synthetic",
            stamp,
        )
        store.upsert_series(
            c2,
            "SM_SPX_GEX",
            gex_pts + [("2026-12-01", -9_900_000_000.0)],
            "squeezemetrics",
            stamp,
        )
        store.upsert_series(
            c2, "SM_SPX_DIX", dix_pts + [("2026-12-01", 0.99)], "squeezemetrics", stamp
        )
        c2.commit()
    finally:
        c2.close()
    memo.clear()
    monkeypatch.setenv("TRADINGBOARD_DB", str(future_db))
    with TestClient(app) as client:
        v_clamped = client.get("/api/screens/volatility").json()
    assert v_clamped["as_of"] == days[-1]
    assert v_clamped["gex"]["as_of"] == days[-1]
    assert v_clamped["gex"]["value"] == 5.07
    assert v_clamped["gex"]["dix_pct"] == 43.12

    # Populated tb snapshot volatility preserves strict 4-field `tb.volatility/1` gex projection.
    from app.cli import schemas as cli_schemas
    from app.cli import snapshots as cli_snapshots

    c3 = connect(with_gex_db)
    try:
        _, snap_data, _ = cli_snapshots.volatility(c3)
    finally:
        c3.close()
    assert set(snap_data["gex"].keys()) == {"available", "value", "as_of", "note"}
    assert snap_data["gex"]["available"] is True
    assert snap_data["gex"]["value"] == 5.07
    assert snap_data["gex"]["as_of"] == days[-1]
    schema = cli_schemas.build_command_schema("snapshot volatility")
    gex_props = set(schema["properties"]["data"]["properties"]["gex"]["properties"].keys())
    assert gex_props == {"available", "value", "as_of", "note"}
