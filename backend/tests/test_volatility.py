"""Tests for CBOE official CSVs, volatility/IV term-structure domain, screen API, and CLI."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.actions import refresh
from app.actions.watchlist import ensure_fixed
from app.cli import main as cli_main
from app.data import cboe, fred, longbridge, store
from app.db import connect
from app.domain import volatility
from app.domain.bars import Bar
from app.main import app
from app.universe import CORE_INDEX_FLOW_ETFS, FLOW_PROXY_DISCLAIMER, FLOW_PROXY_KIND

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


def test_cboe_parse_csv_handles_mmddyyyy_skew_bom_and_drops_invalid_rows():
    vix_csv = (
        "\ufeffDATE,OPEN,HIGH,LOW,CLOSE\n"
        "11/03/2026,15.0,16.0,14.5,15.2\n"
        "11/04/2026,15.5,16.2,15.0,\n"
        "11/05/2026,16.0,17.0,15.8,16.4\n"
        "bad-date,1,2,1,2\n"
        "11/06/2026,0,0,0,0\n"
        "2026-11-07,17.0,18.0,16.5,17.1\n"
    )
    assert cboe.parse_csv(vix_csv, "CLOSE") == [
        ("2026-11-03", 15.2),
        ("2026-11-05", 16.4),
        ("2026-11-07", 17.1),
    ]

    skew_csv = "DATE,SKEW\n11/04/2026,140.5\n11/05/2026,NaN\n11/06/2026,145.9\n"
    assert cboe.parse_csv(skew_csv, "SKEW") == [
        ("2026-11-04", 140.5),
        ("2026-11-06", 145.9),
    ]

    with pytest.raises(ValueError, match="missing required columns"):
        cboe.parse_csv("DATE,OTHER\n11/05/2026,10\n", "CLOSE")


def test_cboe_client_follows_307_redirects_from_cdn_cboe():
    def redirect_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "cdn.cboe.com":
            return httpx.Response(
                307,
                headers={
                    "Location": "https://cdn-api.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
                },
            )
        return httpx.Response(200, text="DATE,OPEN,HIGH,LOW,CLOSE\n11/05/2026,15,16,14,15.5\n")

    with cboe.client() as real_cfg:
        assert real_cfg.follow_redirects is True

    client = httpx.Client(
        base_url=cboe.BASE_URL,
        follow_redirects=real_cfg.follow_redirects,
        transport=httpx.MockTransport(redirect_handler),
    )
    try:
        assert cboe.fetch_series(client, "CBOE_VIX") == [("2026-11-05", 15.5)]
    finally:
        client.close()


def test_refresh_cboe_filters_open_session_and_keeps_prior_on_error():
    conn = connect(":memory:")
    try:
        store.upsert_series(conn, "CBOE_VIX", [("2026-11-04", 15.0)], "cboe", "2026-11-05T00:00Z")
        conn.commit()

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("VIX6M_History.csv"):
                return httpx.Response(503, request=request, text="down")
            if request.url.path.endswith("SKEW_History.csv"):
                return httpx.Response(
                    200,
                    request=request,
                    text="DATE,SKEW\n11/05/2026,144.2\n11/06/2026,150.0\n",
                )
            if request.url.path.endswith("VVIX_History.csv"):
                return httpx.Response(
                    200,
                    request=request,
                    text="DATE,VVIX\n11/05/2026,102.5\n11/06/2026,108.0\n",
                )
            return httpx.Response(
                200,
                request=request,
                text=(
                    "DATE,OPEN,HIGH,LOW,CLOSE\n"
                    "11/04/2026,15,16,14,15.0\n"
                    "11/05/2026,16,17,15,16.5\n"
                    "11/06/2026,17,18,16,17.5\n"
                ),
            )

        http = httpx.Client(base_url="https://cboe.test", transport=httpx.MockTransport(handler))
        results = refresh.refresh_cboe(conn, http, NOW)
        by_key = {r.symbol: r for r in results}

        assert by_key["CBOE_VIX"].status == "updated" and by_key["CBOE_VIX"].new_bars == 1
        assert by_key["CBOE_SKEW"].status == "updated"
        assert by_key["CBOE_VIX6M"].status == "failed"
        # 2026-11-06 NY session is still open at NOW -> must NOT be stored!
        assert store.get_series(conn, "CBOE_VIX") == [
            ("2026-11-04", 15.0),
            ("2026-11-05", 16.5),
        ]
        assert store.get_series(conn, "CBOE_SKEW") == [("2026-11-05", 144.2)]
    finally:
        conn.close()


def test_fred_includes_sofr_and_daily_flow_symbols_include_all_core_etfs():
    assert fred.SERIES["SOFR"] == "SOFR"
    assert CORE_INDEX_FLOW_ETFS == ["SPY", "QQQ", "IWM", "RSP", "HYG", "TLT"]

    conn = connect(":memory:")
    try:
        ensure_fixed(conn, NOW)
        assert store.instrument_exists(conn, "TLT")
        flows = refresh.daily_flow_symbols(conn)
        for etf in CORE_INDEX_FLOW_ETFS:
            assert etf in flows
    finally:
        conn.close()


def test_volatility_domain_point_in_time_truncation_and_percentiles():
    days = _trading_days(1265, date(2026, 11, 5))
    cutoff = days[-6]  # 5 sessions before end
    base_vix = [(d, 12.0 + (i % 20) * 0.5) for i, d in enumerate(days)]
    base_vix3m = [(d, 15.0 + (i % 15) * 0.4) for i, d in enumerate(days)]
    base_flows = [
        volatility.FlowSnapshot(d, 100.0 + i, 80.0, 20.0, 15.0, 10.0, 10.0)
        for i, d in enumerate(days[-15:])
    ]

    # Add extreme future shocks AFTER `cutoff`.
    shocked_vix = [(d, 99.0 if d > cutoff else v) for d, v in base_vix] + [("2026-12-01", 120.0)]
    shocked_vix3m = [(d, 50.0 if d > cutoff else v) for d, v in base_vix3m] + [("2026-12-01", 40.0)]
    shocked_flows = [
        volatility.FlowSnapshot("2026-12-01", 9e9, 0.0, 0.0, 0.0, 0.0, 0.0)
        if f.date > cutoff
        else f
        for f in base_flows
    ] + [volatility.FlowSnapshot("2026-12-02", 9e9, 0.0, 0.0, 0.0, 0.0, 0.0)]

    # Point-in-time results at `cutoff` MUST be bit-for-bit identical regardless of future rows.
    p_clean = volatility.iv_point("VIX", "VIX", "cboe", base_vix, as_of=cutoff)
    p_shock = volatility.iv_point("VIX", "VIX", "cboe", shocked_vix, as_of=cutoff)
    assert p_clean == p_shock
    assert p_clean.as_of == cutoff
    assert p_clean.pct_1y is not None and 0.0 <= p_clean.pct_1y <= 100.0
    assert p_clean.pct_5y is not None and 0.0 <= p_clean.pct_5y <= 100.0

    r_clean = volatility.term_ratio("VIX_VIX3M", "VIX ÷ VIX3M", base_vix, base_vix3m, as_of=cutoff)
    r_shock = volatility.term_ratio(
        "VIX_VIX3M", "VIX ÷ VIX3M", shocked_vix, shocked_vix3m, as_of=cutoff
    )
    assert r_clean == r_shock
    assert r_clean.pct_1y is not None and r_clean.pct_5y is not None

    f_clean = volatility.etf_flow_proxy("SPY", "SPY", base_flows, as_of=cutoff)
    f_shock = volatility.etf_flow_proxy("SPY", "SPY", shocked_flows, as_of=cutoff)
    assert f_clean == f_shock
    assert f_clean.flow_kind == FLOW_PROXY_KIND
    assert f_clean.large_net_5d is not None

    # Short history (<200 obs for 1Y, <5 sessions for flow 5D) stays None (never fabricated).
    short_series = [(d, 15.0 + i) for i, d in enumerate(days[-30:])]
    short_pt = volatility.iv_point("VIX", "VIX", "cboe", short_series)
    assert short_pt.pct_1y is None and short_pt.pct_5y is None
    short_flow = volatility.etf_flow_proxy("SPY", "SPY", base_flows[-3:])
    assert short_flow.large_net is not None and short_flow.large_net_5d is None


def test_volatility_curve_regimes_and_exact_date_alignment():
    # Misaligned dates must NOT forward-fill.
    near = [("2026-11-03", 18.0), ("2026-11-05", 24.0)]
    far = [("2026-11-03", 20.0), ("2026-11-04", 21.0)]
    aligned = volatility.term_ratio("VIX_VIX3M", "VIX ÷ VIX3M", near, far)
    assert aligned.as_of == "2026-11-03"
    assert aligned.ratio == 0.9
    assert aligned.inverted is False

    # Contango / Flat / Backwardation / Unknown regime checks.
    assert volatility.curve_regime([])[0] == "unknown"
    assert (
        volatility.curve_regime(
            [
                volatility.TermRatio(
                    "VIX_VIX3M", "VIX ÷ VIX3M", "2026-11-05", 0.88, -2.5, False, None, None, 10
                )
            ]
        )[0]
        == "contango"
    )
    assert (
        volatility.curve_regime(
            [
                volatility.TermRatio(
                    "VIX_VIX3M", "VIX ÷ VIX3M", "2026-11-05", 0.97, -0.6, False, None, None, 10
                )
            ]
        )[0]
        == "flat"
    )
    assert (
        volatility.curve_regime(
            [
                volatility.TermRatio(
                    "VIX_VIX3M", "VIX ÷ VIX3M", "2026-11-05", 1.04, 0.9, True, None, None, 10
                )
            ]
        )[0]
        == "backwardation"
    )


def _seed_volatility_db(db_path):
    days = _trading_days(260, date(2026, 11, 5))
    conn = connect(db_path)
    try:
        ensure_fixed(conn, NOW)
        stamp = NOW.isoformat(timespec="seconds")
        cboe_levels = {
            "CBOE_VIX9D": 24.2,
            "CBOE_VIX": 23.0,
            "CBOE_VIX3M": 22.0,
            "CBOE_VIX6M": 23.5,
            "CBOE_VXN": 31.0,
            "CBOE_SKEW": 145.0,
        }
        for key, base in cboe_levels.items():
            pts = [(d, round(base * (0.9 + 0.1 * (i / len(days))), 3)) for i, d in enumerate(days)]
            store.upsert_series(conn, key, pts, "cboe", stamp)

        for key, base in (("HY_OAS", 3.2), ("US2Y", 4.1), ("SOFR", 4.35)):
            pts = [(d, base) for d in days]
            store.upsert_series(conn, key, pts, "fred", stamp)
        store.upsert_series(conn, "NFCI", [(d, -0.3) for d in days[::5]], "fred", stamp)

        for sym, base in (
            ("SPY", 580.0),
            ("MOVE", 96.0),
            ("HYG", 79.0),
            ("IEF", 94.0),
            ("DXY", 104.0),
            ("USDJPY", 152.0),
            ("US10Y", 4.3),
            ("US30Y", 4.5),
            ("COPPER", 4.4),
            ("GOLD", 2600.0),
            ("WTI", 71.0),
        ):
            bars = [Bar(d, base, base * 1.01, base * 0.99, base, 1_000_000.0) for d in days]
            store.upsert_bars(conn, sym, bars, "synthetic", stamp)

        for etf in CORE_INDEX_FLOW_ETFS:
            for i, d in enumerate(days[-6:]):
                flow = longbridge.Flow(
                    date=d,
                    large_in=120_000_000.0 + i * 1_000_000.0,
                    large_out=95_000_000.0,
                    medium_in=40_000_000.0,
                    medium_out=35_000_000.0,
                    small_in=15_000_000.0,
                    small_out=14_000_000.0,
                )
                store.upsert_flow(conn, etf, flow, stamp)
        conn.commit()
    finally:
        conn.close()


def test_volatility_api_and_cli_json_md_contract_and_readonly(tmp_path, monkeypatch, capsys):
    db_file = tmp_path / "vol.sqlite"
    _seed_volatility_db(db_file)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))

    # 1. HTTP API check
    with TestClient(app) as client:
        resp = client.get("/api/screens/volatility")
    assert resp.status_code == 200
    body = resp.json()
    assert body["as_of"] == "2026-11-05"
    assert body["volatility_version"] == volatility.VERSION
    assert body["iv_curve"]["regime"] == "backwardation"
    assert [p["key"] for p in body["iv_curve"]["points"]] == [
        "VIX9D",
        "VIX",
        "VIX3M",
        "VIX6M",
        "VXN",
        "SKEW",
    ]
    assert [r["key"] for r in body["iv_curve"]["ratios"]] == [
        "VIX9D_VIX",
        "VIX_VIX3M",
        "VIX3M_VIX6M",
    ]
    assert body["gex"]["available"] is False and body["gex"]["value"] is None
    credit_keys = {c["key"] for c in body["credit_liquidity"]}
    assert {
        "MOVE",
        "HY_OAS",
        "HYG_IEF",
        "NFCI",
        "SOFR",
        "DXY",
        "USDJPY",
        "CURVE_10Y_2Y",
    } <= credit_keys
    flow_panel = body["etf_flow_proxy"]
    assert flow_panel["flow_kind"] == FLOW_PROXY_KIND
    assert flow_panel["disclaimer"] == FLOW_PROXY_DISCLAIMER
    assert flow_panel["connected"] is True
    assert [r["symbol"] for r in flow_panel["rows"]] == CORE_INDEX_FLOW_ETFS
    assert all(
        r["flow_kind"] == FLOW_PROXY_KIND and r["large_net_5d"] is not None
        for r in flow_panel["rows"]
    )

    # 2. CLI JSON & Markdown check + strict DB read-only invariance
    before_sha = hashlib.sha256(db_file.read_bytes()).hexdigest()
    rc_json = cli_main(
        ["snapshot", "volatility", "--format", "json", "--db", str(db_file)], now=NOW
    )
    out_json = capsys.readouterr().out
    assert rc_json == 0
    env = json.loads(out_json)
    assert env["schema_version"] == "tb.volatility/1"
    assert env["envelope_version"] == "1.0"
    assert env["stability"] == "stable"
    assert env["command"] == "snapshot volatility"
    assert env["data"]["iv_curve"]["regime_enum"] == {"code": "backwardation", "label": "倒挂"}
    assert env["as_of"] == "2026-11-05"
    assert env["warnings"] == []
    assert env["data"]["etf_flow_proxy"]["flow_kind"] == FLOW_PROXY_KIND
    assert "history" not in env["data"]["iv_curve"]

    rc_md = cli_main(["snapshot", "volatility", "--format", "md", "--db", str(db_file)], now=NOW)
    out_md = capsys.readouterr().out
    assert rc_md == 0
    assert "波动、信用与期权 IV 曲线快照" in out_md
    assert FLOW_PROXY_KIND in out_md
    assert "绝非 ETF 一级市场官方申赎净流入" in out_md
    assert "TLT" in out_md and "SOFR" in out_md
    assert hashlib.sha256(db_file.read_bytes()).hexdigest() == before_sha


def test_volatility_handles_empty_db_short_spy_history_gapped_5d_and_stale_flow_warning(
    tmp_path, monkeypatch, capsys
):
    # 1. Completely empty DB must succeed with as_of=None and clear warnings (no crash).
    empty_db = tmp_path / "empty.sqlite"
    c0 = connect(empty_db)
    c0.close()
    monkeypatch.setenv("TRADINGBOARD_DB", str(empty_db))
    with TestClient(app) as client:
        resp_empty = client.get("/api/screens/volatility")
    assert resp_empty.status_code == 200
    body_empty = resp_empty.json()
    assert body_empty["as_of"] is None
    assert body_empty["iv_curve"]["regime"] == "unknown"
    assert body_empty["etf_flow_proxy"]["connected"] is False

    rc_empty = cli_main(
        ["snapshot", "volatility", "--format", "json", "--db", str(empty_db)], now=NOW
    )
    assert rc_empty == 0
    env_empty = json.loads(capsys.readouterr().out)
    assert env_empty["as_of"] is None and len(env_empty["warnings"]) >= 1

    # 2. Short SPY history (2 bars < 5) must NOT raise IndexError in _build_flow_panel.
    short_db = tmp_path / "short_spy.sqlite"
    c1 = connect(short_db)
    try:
        ensure_fixed(c1, NOW)
        stamp = NOW.isoformat(timespec="seconds")
        store.upsert_bars(
            c1,
            "SPY",
            [
                Bar("2026-11-04", 580, 581, 579, 580, 1e6),
                Bar("2026-11-05", 581, 582, 580, 581, 1e6),
            ],
            "synthetic",
            stamp,
        )
        store.upsert_flow(
            c1,
            "SPY",
            longbridge.Flow("2026-11-05", 100.0, 60.0, 10.0, 10.0, 5.0, 5.0),
            stamp,
        )
        c1.commit()
    finally:
        c1.close()

    monkeypatch.setenv("TRADINGBOARD_DB", str(short_db))
    with TestClient(app) as client:
        resp_short = client.get("/api/screens/volatility")
    assert resp_short.status_code == 200
    short_body = resp_short.json()
    assert short_body["as_of"] == "2026-11-05"
    assert short_body["etf_flow_proxy"]["connected"] is True
    spy_row = next(r for r in short_body["etf_flow_proxy"]["rows"] if r["symbol"] == "SPY")
    assert spy_row["large_net"] == 40.0 and spy_row["large_net_5d"] is None

    # 3. Gapped 5D flow snapshots -> large_net_5d stays None; stale per-row flow warns in CLI.
    gapped_db = tmp_path / "gapped.sqlite"
    c2 = connect(gapped_db)
    try:
        ensure_fixed(c2, NOW)
        stamp = NOW.isoformat(timespec="seconds")
        days = _trading_days(10, date(2026, 11, 5))
        store.upsert_bars(
            c2,
            "SPY",
            [Bar(d, 580, 581, 579, 580, 1e6) for d in days],
            "synthetic",
            stamp,
        )
        # SPY has 5 snapshots but misses days[-2] (a gap inside trailing 5 sessions).
        for d in [days[0], days[-5], days[-4], days[-3], days[-1]]:
            store.upsert_flow(
                c2, "SPY", longbridge.Flow(d, 100.0, 70.0, 10.0, 10.0, 5.0, 5.0), stamp
            )
        # QQQ has only a stale snapshot (>4 calendar days old).
        store.upsert_flow(
            c2, "QQQ", longbridge.Flow("2026-10-25", 100.0, 80.0, 10.0, 10.0, 5.0, 5.0), stamp
        )
        c2.commit()
    finally:
        c2.close()

    rc_gap = cli_main(
        ["snapshot", "volatility", "--format", "json", "--db", str(gapped_db)], now=NOW
    )
    assert rc_gap == 0
    env_gap = json.loads(capsys.readouterr().out)
    rows_gap = {r["symbol"]: r for r in env_gap["data"]["etf_flow_proxy"]["rows"]}
    assert rows_gap["SPY"]["large_net"] == 30.0
    assert rows_gap["SPY"]["large_net_5d"] is None
    assert any("ETF 大单代理滞后" in w and "QQQ" in w for w in env_gap["warnings"])
