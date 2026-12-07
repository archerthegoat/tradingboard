"""Offline unit and integration tests for CFTC official COT API, refresh, and market screen."""

from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app.actions import refresh
from app.data import cftc, store
from app.db import connect
from app.main import app

NOW = datetime(2026, 11, 20, 15, 0, tzinfo=UTC)


def test_cftc_parse_rows_parses_valid_drops_bad_dedups_and_allows_zero():
    raw = [
        {
            "report_date_as_yyyy_mm_dd": "2026-11-10T00:00:00.000",
            "noncomm_positions_long_all": "210000",
            "noncomm_positions_short_all": "45000",
        },
        {
            "report_date_as_yyyy_mm_dd": "2026-11-03T00:00:00.000",
            "noncomm_positions_long_all": "0",
            "noncomm_positions_short_all": "100",
        },
        # Duplicate date should take the later entry in payload.
        {
            "report_date_as_yyyy_mm_dd": "2026-11-10T00:00:00.000",
            "noncomm_positions_long_all": "215000",
            "noncomm_positions_short_all": "44000",
        },
        # Invalid rows dropped (negative, NaN, missing, bad date, bool, non-dict).
        {
            "report_date_as_yyyy_mm_dd": "2026-11-17T00:00:00.000",
            "noncomm_positions_long_all": "-5",
            "noncomm_positions_short_all": "10",
        },
        {
            "report_date_as_yyyy_mm_dd": "2026-11-17T00:00:00.000",
            "noncomm_positions_long_all": "NaN",
            "noncomm_positions_short_all": "10",
        },
        {
            "report_date_as_yyyy_mm_dd": "bad-date",
            "noncomm_positions_long_all": "100",
            "noncomm_positions_short_all": "50",
        },
        {
            "report_date_as_yyyy_mm_dd": "2026-11-17T00:00:00.000",
            "noncomm_positions_long_all": True,
            "noncomm_positions_short_all": "10",
        },
        "not-a-dict",
    ]
    parsed = cftc.parse_rows(raw)
    assert parsed == [
        cftc.CotReport("2026-11-03", 0.0, 100.0),
        cftc.CotReport("2026-11-10", 215000.0, 44000.0),
    ]

    with pytest.raises(ValueError, match="unexpected response"):
        cftc.parse_rows({"error": "bad"})


def test_cftc_fetch_cot_builds_contract_query_and_rejects_unknown_symbol():
    seen_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_params.append(dict(request.url.params))
        return httpx.Response(
            200,
            json=[
                {
                    "report_date_as_yyyy_mm_dd": "2026-11-17T00:00:00.000",
                    "noncomm_positions_long_all": "210051",
                    "noncomm_positions_short_all": "43919",
                }
            ],
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        rows = cftc.fetch_cot(http, "GC", "2026-10-01", "2026-11-20")
        assert rows == [cftc.CotReport("2026-11-17", 210051.0, 43919.0)]
        assert "cftc_contract_market_code='088691'" in seen_params[0]["$where"]
        assert "2026-10-01T00:00:00.000" in seen_params[0]["$where"]
        assert "2026-11-20T23:59:59.999" in seen_params[0]["$where"]

        with pytest.raises(ValueError, match="unknown CFTC COT symbol"):
            cftc.fetch_cot(http, "UNKNOWN", "2026-10-01", "2026-11-20")


def test_refresh_cftc_incremental_overlap_and_preserves_prior_on_error(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "cftc.sqlite"))
    where_clauses: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        where = request.url.params["$where"]
        for sym, (code, _) in cftc.CONTRACTS.items():
            if f"'{code}'" in where:
                where_clauses[sym] = where
                if sym == "ZN":
                    return httpx.Response(503, text="upstream down")
                if sym == "DX":
                    return httpx.Response(200, json=[])
                return httpx.Response(
                    200,
                    json=[
                        {
                            "report_date_as_yyyy_mm_dd": "2026-11-10T00:00:00.000",
                            "noncomm_positions_long_all": "200000",
                            "noncomm_positions_short_all": "100000",
                        },
                        {
                            "report_date_as_yyyy_mm_dd": "2026-11-17T00:00:00.000",
                            "noncomm_positions_long_all": "210000",
                            "noncomm_positions_short_all": "95000",
                        },
                    ],
                )
        return httpx.Response(404)

    conn = connect()
    try:
        # Seed prior ES and ZN rows to verify 35-day overlap & error preservation.
        store.upsert_cot(
            conn,
            "ES",
            [cftc.CotReport("2026-11-10", 190000.0, 100000.0)],
            "2026-11-11T00:00:00Z",
        )
        store.upsert_cot(
            conn,
            "ZN",
            [cftc.CotReport("2026-11-10", 500000.0, 1200000.0)],
            "2026-11-11T00:00:00Z",
        )
        conn.commit()

        with httpx.Client(transport=httpx.MockTransport(handler)) as http:
            results = refresh.refresh_cftc(conn, http, NOW)

        by_sym = {r.symbol: r for r in results}
        assert set(by_sym) == {"COT_ES", "COT_NQ", "COT_GC", "COT_ZN", "COT_DX"}
        # ES used incremental 35-day overlap (2026-10-06) and added 1 new week (2026-11-17).
        assert "2026-10-06T00:00:00.000" in where_clauses["ES"]
        assert (by_sym["COT_ES"].status, by_sym["COT_ES"].new_bars) == ("updated", 1)
        # GC had no prior rows so requested ~4-year lookback (2022-11-21) and added 2 rows.
        assert "2022-11-21T00:00:00.000" in where_clauses["GC"]
        assert (by_sym["COT_GC"].status, by_sym["COT_GC"].new_bars) == ("updated", 2)
        # ZN failed HTTP 503 but preserved its prior row untouched.
        assert by_sym["COT_ZN"].status == "failed"
        assert store.cot_rows(conn, "ZN") == [("2026-11-10", 500000.0, 1200000.0)]
        # DX returned empty with no prior rows -> failed honestly.
        assert by_sym["COT_DX"].status == "failed"

        # Second run with same dates returns unchanged; empty DX with seeded row is unchanged.
        store.upsert_cot(
            conn, "DX", [cftc.CotReport("2026-11-10", 30000.0, 20000.0)], "2026-11-11T00:00:00Z"
        )
        conn.commit()
        with httpx.Client(transport=httpx.MockTransport(handler)) as http:
            second = {r.symbol: r for r in refresh.refresh_cftc(conn, http, NOW)}
        assert (second["COT_ES"].status, second["COT_ES"].new_bars) == ("unchanged", 0)
        assert (second["COT_DX"].status, second["COT_DX"].new_bars) == ("unchanged", 0)
    finally:
        conn.close()


def test_market_screen_exposes_all_five_macro_cot_contracts(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "market_cot.sqlite"))
    conn = connect()
    try:
        for sym, offset in (("ES", 1), ("NQ", 2), ("GC", 3), ("ZN", -4), ("DX", 5)):
            reports = [
                cftc.CotReport(f"2026-09-{day:02d}", 100.0 + i * 10 * offset, 80.0)
                for i, day in enumerate((1, 8, 15, 22, 29))
            ]
            store.upsert_cot(conn, sym, reports, "t")
        conn.commit()
    finally:
        conn.close()

    with TestClient(app) as client:
        body = client.get("/api/screens/market").json()
    rows = body["positioning"]["rows"]
    assert [r["symbol"] for r in rows] == ["ES", "NQ", "GC", "ZN", "DX"]
    by_sym = {r["symbol"]: r for r in rows}
    assert by_sym["GC"]["label"] == "黄金期货"
    assert by_sym["ZN"]["label"] == "10年美债期货"
    assert by_sym["DX"]["label"] == "美元指数期货"
    assert by_sym["GC"]["crowd"] == "多头拥挤"
    assert by_sym["ZN"]["crowd"] == "空头拥挤"
    assert by_sym["DX"]["as_of"] == "2026-09-29"
