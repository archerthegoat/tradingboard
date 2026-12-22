"""Offline synthetic unit tests for TradingBoard v3.2-lite CBOE volatility enhancements.

Covers:
- Official CBOE `VIX1D_History.csv` (`CLOSE`) and `VVIX_History.csv` (`VVIX`) parsing
  with strict zero-fill / non-finite rejection
- `refresh_cboe` + `freshness` auto-coverage for `CBOE_VIX1D` and `CBOE_VVIX`
- `VolatilityScreen` exact math for `vvix`, `vix1d`, `vix1d_vix_ratio`,
  `weekly_implied_move_pct`, and honest `gex.note`
- Strict backward compatibility when `CBOE_VIX1D` / `CBOE_VVIX` are missing or spiked
- `tb snapshot volatility --format json|md` and `tb schema volatility` contract conformance
"""

from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.actions import refresh
from app.actions.watchlist import ensure_fixed
from app.cli import main as cli_main
from app.cli import schemas as cli_schemas
from app.data import cboe, freshness, store
from app.db import connect
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from app.screens.volatility import GEX_UNAVAILABLE_NOTE, WEEKLY_IMPLIED_MOVE_BASIS
from app.universe import NON_STOCK_SERIES, NON_STOCK_UNIVERSE
from tests.test_downstream_contract import _assert_valid_against_schema

# Friday 2026-11-06 10:00 New York: 11-05 is complete, 11-06 session is still open.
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


def _seed_base_volatility_db(
    db_path: Path,
    *,
    vix_latest: float = 18.0,
    vxn_latest: float = 24.5,
    vix3m_latest: float = 21.0,
    include_vix1d: bool = False,
    vix1d_latest: float = 22.5,
    include_vvix: bool = False,
    vvix_latest: float = 104.2,
    include_vix: bool = True,
    include_vxn: bool = True,
) -> list[str]:
    days = _trading_days(260, date(2026, 11, 5))
    stamp = NOW.isoformat(timespec="seconds")
    conn = connect(db_path)
    try:
        ensure_fixed(conn, NOW)
        cboe_series: dict[str, list[tuple[str, float]]] = {
            "CBOE_VIX9D": [(d, round(16.0 + 0.01 * (i % 10), 4)) for i, d in enumerate(days[:-1])]
            + [(days[-1], 17.1)],
            "CBOE_VIX3M": [
                (d, round(vix3m_latest - 0.5 + 0.02 * (i % 10), 4)) for i, d in enumerate(days[:-1])
            ]
            + [(days[-1], vix3m_latest)],
            "CBOE_VIX6M": [(d, 22.5) for d in days],
            "CBOE_SKEW": [(d, 138.0) for d in days],
        }
        if include_vix:
            cboe_series["CBOE_VIX"] = [
                (d, round(15.0 + 0.02 * (i % 25), 4)) for i, d in enumerate(days[:-1])
            ] + [(days[-1], vix_latest)]
        else:
            pass
        if include_vxn:
            cboe_series["CBOE_VXN"] = [
                (d, round(20.0 + 0.03 * (i % 25), 4)) for i, d in enumerate(days[:-1])
            ] + [(days[-1], vxn_latest)]
        else:
            pass
        if include_vix1d:
            cboe_series["CBOE_VIX1D"] = [
                (d, round(14.0 + 0.04 * (i % 20), 4)) for i, d in enumerate(days[:-1])
            ] + [(days[-1], vix1d_latest)]
        else:
            pass
        if include_vvix:
            cboe_series["CBOE_VVIX"] = [
                (d, round(88.0 + 0.1 * (i % 30), 4)) for i, d in enumerate(days[:-1])
            ] + [(days[-1], vvix_latest)]
        else:
            pass

        for key, pts in cboe_series.items():
            store.upsert_series(conn, key, pts, "cboe", stamp)

        spy_bars = [
            Bar(d, 500.0 + i * 0.2, 502.0 + i * 0.2, 498.0 + i * 0.2, 500.0 + i * 0.2, 1_000_000.0)
            for i, d in enumerate(days)
        ]
        store.upsert_bars(conn, "SPY", spy_bars, "synthetic", stamp)
        conn.commit()
    finally:
        conn.close()
    return days


def test_cboe_series_registry_universe_and_csv_parsing_drops_invalid_rows():
    assert cboe.SERIES["CBOE_VIX1D"] == (
        "VIX1D_History.csv",
        "CLOSE",
        "VIX1D（1日事件隐含波动）",
    )
    assert cboe.SERIES["CBOE_VVIX"] == (
        "VVIX_History.csv",
        "VVIX",
        "VVIX（波动率的波动率）",
    )
    for token in ("VIX1D", "VVIX", "CBOE_VIX1D", "CBOE_VVIX"):
        assert token in NON_STOCK_SERIES
        assert token in NON_STOCK_UNIVERSE

    vix1d_csv = (
        "\ufeffDATE,OPEN,HIGH,LOW,CLOSE\n"
        "05/13/2022,20.1,21.0,18.5,19.42\n"
        "05/16/2022,19.5,20.0,18.0,\n"
        "05/17/2022,0,0,0,0\n"
        "05/18/2022,-5,-4,-6,-1.25\n"
        "05/19/2022,18,19,17,NaN\n"
        "05/20/2022,18,19,17,inf\n"
        "05/23/2022,18,19,17,-inf\n"
        "2022-05-24,21.0,22.1,19.8,20.75\n"
    )
    assert cboe.parse_csv(vix1d_csv, "CLOSE") == [
        ("2022-05-13", 19.42),
        ("2022-05-24", 20.75),
    ]

    vvix_csv = (
        "\ufeffDATE,VVIX\n"
        "03/06/2006,82.15\n"
        "03/07/2006,\n"
        "03/08/2006,0\n"
        "03/09/2006,-10.0\n"
        "03/10/2006,NaN\n"
        "03/13/2006,inf\n"
        "03/14/2006,-inf\n"
        "2006-03-15,91.40\n"
    )
    assert cboe.parse_csv(vvix_csv, "VVIX") == [
        ("2006-03-06", 82.15),
        ("2006-03-15", 91.4),
    ]


def test_refresh_cboe_and_freshness_include_vix1d_and_vvix():
    conn = connect(":memory:")
    try:
        ensure_fixed(conn, NOW)

        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("VIX1D_History.csv"):
                return httpx.Response(
                    200,
                    request=request,
                    text=(
                        "DATE,OPEN,HIGH,LOW,CLOSE\n"
                        "11/04/2026,14.0,15.0,13.5,14.25\n"
                        "11/05/2026,15.0,16.5,14.5,16.10\n"
                        "11/06/2026,16.0,18.0,15.0,17.80\n"
                    ),
                )
            elif path.endswith("VVIX_History.csv"):
                return httpx.Response(
                    200,
                    request=request,
                    text="DATE,VVIX\n11/04/2026,96.5\n11/05/2026,101.8\n11/06/2026,110.0\n",
                )
            elif path.endswith("SKEW_History.csv"):
                return httpx.Response(200, request=request, text="DATE,SKEW\n11/05/2026,141.0\n")
            else:
                return httpx.Response(
                    200,
                    request=request,
                    text="DATE,OPEN,HIGH,LOW,CLOSE\n11/05/2026,18,19,17,18.5\n",
                )

        http = httpx.Client(base_url="https://cboe.test", transport=httpx.MockTransport(handler))
        try:
            results = refresh.refresh_cboe(conn, http, NOW)
        finally:
            http.close()

        by_key = {r.symbol: r for r in results}
        assert set(by_key) == set(cboe.SERIES)
        assert by_key["CBOE_VIX1D"].status == "updated"
        assert by_key["CBOE_VVIX"].status == "updated"
        # 2026-11-06 is still open at NOW -> must be filtered out.
        assert store.get_series(conn, "CBOE_VIX1D") == [
            ("2026-11-04", 14.25),
            ("2026-11-05", 16.1),
        ]
        assert store.get_series(conn, "CBOE_VVIX") == [
            ("2026-11-04", 96.5),
            ("2026-11-05", 101.8),
        ]

        snap = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        iv_items = {it.key: it for it in snap.all_items if it.group == "iv"}
        assert "CBOE_VIX1D" in iv_items and iv_items["CBOE_VIX1D"].state == "ok"
        assert "CBOE_VVIX" in iv_items and iv_items["CBOE_VVIX"].state == "ok"
    finally:
        conn.close()


def test_volatility_screen_v32_lite_math_regime_isolation_and_gex_note(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "v32_populated.sqlite"
    # VIX=18.0 < VIX3M=21.0 (contango), VXN=24.5, VIX1D=36.0 (1-day event spike -> inverted ratio)
    _seed_base_volatility_db(
        db_file,
        vix_latest=18.0,
        vxn_latest=24.5,
        vix3m_latest=21.0,
        include_vix1d=True,
        vix1d_latest=36.0,
        include_vvix=True,
        vvix_latest=112.4,
    )
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()

    with TestClient(app) as client:
        resp = client.get("/api/screens/volatility")
    assert resp.status_code == 200
    body = resp.json()

    # Exact weekly implied move math & anti-S/R basis tag
    weekly = body["weekly_implied_move_pct"]
    assert weekly == {
        "spx_1w_pct": round(18.0 / math.sqrt(52.0), 2),
        "ndx_1w_pct": round(24.5 / math.sqrt(52.0), 2),
        "basis": WEEKLY_IMPLIED_MOVE_BASIS,
    }
    assert weekly["basis"] == "risk_neutral_implied_dispersion_not_sr_wall"

    # VVIX & VIX1D point models
    vvix = body["vvix"]
    assert vvix is not None
    assert vvix["key"] == "VVIX"
    assert vvix["source"] == "cboe"
    assert vvix["as_of"] == "2026-11-05"
    assert vvix["value"] == 112.4
    assert vvix["pct_1y"] == 100.0
    assert vvix["obs_count"] == 260

    vix1d = body["vix1d"]
    assert vix1d is not None
    assert vix1d["key"] == "VIX1D"
    assert vix1d["source"] == "cboe"
    assert vix1d["as_of"] == "2026-11-05"
    assert vix1d["value"] == 36.0
    assert vix1d["pct_1y"] == 100.0
    assert vix1d["obs_count"] == 260

    # VIX1D / VIX ratio model
    ratio = body["vix1d_vix_ratio"]
    assert ratio is not None
    assert ratio["key"] == "VIX1D_VIX"
    assert ratio["label"] == "VIX1D ÷ VIX"
    assert ratio["as_of"] == "2026-11-05"
    assert ratio["ratio"] == round(36.0 / 18.0, 4)
    assert ratio["spread"] == round(36.0 - 18.0, 4)
    assert ratio["inverted"] is True
    assert ratio["pct_1y"] == 100.0
    assert ratio["obs_count"] == 260

    # Hard compatibility rule: VIX1D spike MUST NOT enter iv_curve.ratios or flip curve_regime!
    assert [r["key"] for r in body["iv_curve"]["ratios"]] == [
        "VIX9D_VIX",
        "VIX_VIX3M",
        "VIX3M_VIX6M",
    ]
    assert body["iv_curve"]["regime"] == "contango"

    # Honest GEX slot (with backward-compatible PR B defaults when SM_SPX_GEX is absent)
    assert body["gex"] == {
        "available": False,
        "value": None,
        "as_of": None,
        "note": GEX_UNAVAILABLE_NOTE,
        "regime": "unavailable",
        "change_1d": None,
        "pct_1y": None,
        "pct_5y": None,
        "obs_count": 0,
        "basis": "dealer_oi_assumption_eod",
        "source": "squeezemetrics",
        "dix_pct": None,
        "dix_pct_1y": None,
        "history": [],
    }
    assert body["gex"]["note"] == (
        "暂不基于公开 OI 静态方向假设估算 GEX，仅预留经成交方向标定的真 GEX 扩展槽"
    )


def test_volatility_screen_missing_vix1d_vvix_is_byte_identical_on_existing_fields(
    tmp_path: Path, monkeypatch
):
    db_missing = tmp_path / "missing.sqlite"
    db_present = tmp_path / "present.sqlite"
    _seed_base_volatility_db(db_missing, include_vix1d=False, include_vvix=False)
    _seed_base_volatility_db(
        db_present, include_vix1d=True, vix1d_latest=32.0, include_vvix=True, vvix_latest=108.0
    )

    monkeypatch.setenv("TRADINGBOARD_DB", str(db_missing))
    memo.clear()
    with TestClient(app) as client:
        resp_missing = client.get("/api/screens/volatility")
    assert resp_missing.status_code == 200
    body_missing = resp_missing.json()

    monkeypatch.setenv("TRADINGBOARD_DB", str(db_present))
    memo.clear()
    with TestClient(app) as client:
        resp_present = client.get("/api/screens/volatility")
    assert resp_present.status_code == 200
    body_present = resp_present.json()

    # Missing DB returns honest None for missing VIX1D/VVIX fields
    assert body_missing["vvix"] is None
    assert body_missing["vix1d"] is None
    assert body_missing["vix1d_vix_ratio"] is None
    assert body_missing["weekly_implied_move_pct"] == body_present["weekly_implied_move_pct"]

    # Every legacy field is byte-for-byte identical regardless of VIX1D/VVIX presence
    for key in (
        "as_of",
        "iv_curve",
        "vrp_series",
        "implied_daily_move_pct",
        "vol_term_hysteresis",
        "collateral_state",
        "gex",
    ):
        assert json.dumps(body_missing[key], sort_keys=True) == json.dumps(
            body_present[key], sort_keys=True
        ), f"Legacy field {key!r} drifted when VIX1D/VVIX changed"


def test_volatility_weekly_implied_move_partial_and_misaligned_vix1d_dates(
    tmp_path: Path, monkeypatch
):
    # 1. VIX present, VXN absent -> spx_1w_pct computed, ndx_1w_pct is None.
    db_only_vix = tmp_path / "only_vix.sqlite"
    _seed_base_volatility_db(db_only_vix, vix_latest=20.0, include_vix=True, include_vxn=False)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_only_vix))
    memo.clear()
    with TestClient(app) as client:
        b1 = client.get("/api/screens/volatility").json()
    assert b1["weekly_implied_move_pct"] == {
        "spx_1w_pct": round(20.0 / math.sqrt(52.0), 2),
        "ndx_1w_pct": None,
        "basis": WEEKLY_IMPLIED_MOVE_BASIS,
    }

    # 2. Neither VIX nor VXN present -> weekly_implied_move_pct is None.
    db_neither = tmp_path / "neither.sqlite"
    _seed_base_volatility_db(db_neither, include_vix=False, include_vxn=False)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_neither))
    memo.clear()
    with TestClient(app) as client:
        b2 = client.get("/api/screens/volatility").json()
    assert b2["weekly_implied_move_pct"] is None

    # 3. Misaligned dates between CBOE_VIX1D and CBOE_VIX -> vix1d populated, ratio stays None.
    db_misaligned = tmp_path / "misaligned.sqlite"
    _seed_base_volatility_db(db_misaligned, include_vix1d=False, include_vvix=False)
    conn = connect(db_misaligned)
    try:
        store.upsert_series(
            conn, "CBOE_VIX1D", [("2020-01-02", 19.5)], "cboe", NOW.isoformat(timespec="seconds")
        )
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_misaligned))
    memo.clear()
    with TestClient(app) as client:
        b3 = client.get("/api/screens/volatility").json()
    assert b3["vix1d"] is not None and b3["vix1d"]["value"] == 19.5
    assert b3["vix1d_vix_ratio"] is None


def test_cli_snapshot_volatility_exposes_v32_lite_fields_and_conforms_to_schema(
    tmp_path: Path, capsys
):
    db_file = tmp_path / "cli_v32.sqlite"
    _seed_base_volatility_db(
        db_file,
        vix_latest=19.2,
        vxn_latest=25.6,
        include_vix1d=True,
        vix1d_latest=23.04,
        include_vvix=True,
        vvix_latest=106.5,
    )
    memo.clear()

    schema_doc = cli_schemas.build_command_schema("snapshot volatility")
    rc = cli_main(["snapshot", "volatility", "--format", "json", "--db", str(db_file)], now=NOW)
    out, err = capsys.readouterr()
    assert (rc, err) == (0, "")
    payload = json.loads(out)
    _assert_valid_against_schema(payload, schema_doc, strict_declared=True)

    data = payload["data"]
    assert data["vvix"]["value"] == 106.5
    assert data["vix1d"]["value"] == 23.04
    assert data["vix1d_vix_ratio"]["ratio"] == round(23.04 / 19.2, 4)
    assert data["weekly_implied_move_pct"] == {
        "spx_1w_pct": round(19.2 / math.sqrt(52.0), 2),
        "ndx_1w_pct": round(25.6 / math.sqrt(52.0), 2),
        "basis": WEEKLY_IMPLIED_MOVE_BASIS,
    }
    assert data["gex"]["available"] is False
    assert data["gex"]["note"] == GEX_UNAVAILABLE_NOTE

    rc_md = cli_main(["snapshot", "volatility", "--format", "md", "--db", str(db_file)], now=NOW)
    out_md, err_md = capsys.readouterr()
    assert (rc_md, err_md) == (0, "")
    assert "VIX1D ÷ VIX" in out_md
    assert "VVIX" in out_md
    assert "波动标尺，非支撑阻力" in out_md
