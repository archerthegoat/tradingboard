"""Comprehensive integration & contract tests for TradingBoard v8.0 Wave 2 screens:
1. `/api/screens/market` (5 distilled dimensions: `collateral_state`, `vol_term_hysteresis`,
   `fed_pivots_and_carry`, `postclose_confirmation`, `octant_telemetry`, + 5Y `narrative_timeline`)
   and `GET /api/screens/market-timeline` (gzip <= 120 KB, ETag 304, milestone pins).
2. `/api/screens/macro-charts` (`yield_curve_regime`, `rmp_vs_qe_test`, `fed_pivots_and_carry`,
   `hy_oas_start_date`, 40Y `baa10y_percentiles` + PIT invariance, independent `$B`
   `fed_balance_sheet_delta_13w`, zero `net_liq`, zero GARCH MLE).
3. `/api/screens/volatility` (`vol_term_hysteresis`, `collateral_state` incl. State 3 washout,
   zero GARCH MLE hot path).
4. `/api/screens/breadth` (23Y `rsp_spy_ratio`, full 252d `above_ma200_pct`, true 3-state breadth,
   cooldown-deduplicated `top_divergence_dates == narrowing_dates`, PIT 10x future invariance).
5. `/api/screens/sectors` & `actions/pipeline/datasets.py` (`TRAIL_WEEKS = 12`, all 5 `flow_regime`
   quadrants, `flow_coverage_pct`, `postclose_confirmation` parity with `/api/screens/market`,
   and all 9 custom theme basket US-listed members guaranteed in `daily_flow_plan` Core tier).
6. Global zero-forbidden-word, zero-local-path, zero-`net_liq`, and strict finite JSON compliance.
"""

from __future__ import annotations

import gzip
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.actions.pipeline import datasets as datasets_mod
from app.actions.watchlist import ensure_fixed
from app.data import longbridge, massive, store
from app.db import connect, init_db, reset_init_cache
from app.deps import get_now
from app.domain import breadth as breadth_domain
from app.domain import calendar as cal
from app.domain import dossier as dossier_domain
from app.domain import events as events_domain
from app.domain import macro_dimensions as md
from app.domain import quant_math as qm
from app.domain.bars import Bar
from app.main import app
from app.screens import breadth as breadth_screen_mod
from app.screens import market as market_screen_mod
from app.screens import memo
from app.screens import sectors as sectors_screen_mod
from app.universe import BASKET_MEMBERS, XL

NOW = datetime(2026, 11, 20, 22, 0, tzinfo=UTC)


def _nyse_days(count: int, end_day: date = date(2026, 11, 20)) -> list[str]:
    out: list[str] = []
    cur = end_day
    while len(out) < count:
        if cal.is_nyse_trading_day(cur):
            out.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    out.reverse()
    return out


def _wednesdays(count: int, end_day: date = date(2026, 11, 18)) -> list[str]:
    cur = end_day
    while cur.weekday() != 2:
        cur -= timedelta(days=1)
    out = [(cur - timedelta(days=7 * i)).isoformat() for i in range(count)]
    out.reverse()
    return out


def _seed_bars(
    conn: sqlite3.Connection,
    symbol: str,
    days: list[str],
    closes: list[float],
    *,
    kind: str = "etf",
    volume: float = 1_500_000.0,
) -> None:
    store.upsert_instrument(conn, symbol, kind, symbol)
    bars = [
        Bar(d, c * 0.999, c * 1.006, c * 0.994, c, volume)
        for d, c in zip(days, closes, strict=True)
    ]
    store.upsert_bars(conn, symbol, bars, "synthetic", "2026-11-20T22:00:00+00:00")


def _collect_strings(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for val in obj.values():
            out.extend(_collect_strings(val))
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            out.extend(_collect_strings(item))
    else:
        pass
    return out


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "v8_screens.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    reset_init_cache()
    memo.clear()
    app.dependency_overrides[get_now] = lambda: NOW
    init_db(db_path)
    with TestClient(app) as client:
        yield client, db_path
    app.dependency_overrides.clear()
    memo.clear()
    reset_init_cache()


# ---------------------------------------------------------------------------
# 1. Empty DB graceful degradation across all v8 endpoints
# ---------------------------------------------------------------------------


def test_empty_db_all_v8_endpoints_degrade_cleanly(isolated_env) -> None:
    client, _ = isolated_env

    m = client.get("/api/screens/market")
    assert m.status_code == 200
    mb = m.json()
    assert mb["collateral_state"]["state_code"] == "unknown"
    assert mb["vol_term_hysteresis"]["term_state"] == "missing"
    assert mb["vol_term_hysteresis"]["missing_fail_closed"] is True
    assert mb["vol_term_hysteresis"]["streak_label"] == "0/2"
    assert mb["fed_pivots_and_carry"]["yield_curve_regime"]["regime"] == "unknown"
    assert mb["fed_pivots_and_carry"]["fed_pivot_triggers"]["available_count"] == 0
    assert mb["postclose_confirmation"]["verdict_code"] == "insufficient_data"
    assert mb["octant_telemetry"]["available_axes"] == 0
    assert mb["octant_telemetry"]["composite_band"] == "unknown"
    assert mb["narrative_timeline"]["points"] == []

    tl = client.get("/api/screens/market-timeline")
    assert tl.status_code == 200
    assert tl.json()["points"] == []

    mc = client.get("/api/screens/macro-charts")
    assert mc.status_code == 200
    mcb = mc.json()
    assert mcb["yield_curve_regime"]["regime"] == "unknown"
    assert mcb["rmp_vs_qe_test"]["code"] == "unknown"
    assert mcb["hy_oas_start_date"] is None
    assert mcb["baa10y_percentiles"]["obs_count"] == 0
    assert mcb["fed_balance_sheet_delta_13w"]["dates"] == []

    v = client.get("/api/screens/volatility")
    assert v.status_code == 200
    vb = v.json()
    assert vb["vol_term_hysteresis"]["term_state"] == "missing"
    assert vb["collateral_state"]["state_code"] == "unknown"

    b = client.get("/api/screens/breadth")
    assert b.status_code == 200
    bb = b.json()
    assert bb["breadth_state"] == "unknown"
    assert bb["narrowing_dates"] == []
    assert bb["thrust_dates"] == []
    assert bb["washout_dates"] == []

    s = client.get("/api/screens/sectors")
    assert s.status_code == 200
    sb = s.json()
    assert sb["postclose_confirmation"]["verdict_code"] == "insufficient_data"
    first_row = sb["groups"][0]["rows"][0]
    assert first_row["flow_regime"] == "unavailable"
    assert first_row["flow_coverage_pct"] is None


# ---------------------------------------------------------------------------
# 2. `/api/screens/market`: All 5 distilled dimensions + Octant 8-axis shift
# ---------------------------------------------------------------------------


def test_market_screen_all_five_v8_dimensions_and_octant_telemetry(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_path = isolated_env
    days = _nyse_days(260, date(2026, 11, 20))
    constituents = [f"MKT{i:02d}" for i in range(20)]
    monkeypatch.setattr(market_screen_mod, "_spx_members", lambda: constituents)

    conn = connect(db_path)
    try:
        # SPX rallies for 250 days, then drops below prior 63d swing low on final 5 days.
        spx_vals = [5200.0 + i * 2.0 for i in range(254)] + [
            5550.0,
            5480.0,
            5400.0,
            5320.0,
            5250.0,
            5180.0,
        ]
        spy_vals = [v / 10.0 for v in spx_vals]
        # QQQ outperforms SPY over trailing 5 days -> Column 1 passes.
        qqq_vals = [440.0 + i * 0.25 for i in range(254)] + [
            502.0,
            503.0,
            504.0,
            506.0,
            508.0,
            512.0,
        ]
        # State 2: DXY up (+2%), US10Y up (+20bp), US30Y up (+25bp), SPY down, GLD down (-3%),
        # SLV down even harder (-7% -> gold_silver_decoupling > 0), WTI flat (-0.5% -> wti_apathy).
        dxy_vals = [103.0] * 255 + [103.4, 103.8, 104.2, 104.7, 105.1]
        us10y_vals = [4.20] * 255 + [4.24, 4.28, 4.32, 4.36, 4.40]
        us30y_vals = [4.45] * 255 + [4.50, 4.55, 4.60, 4.65, 4.70]
        us3m_vals = [4.30] * 260
        gld_vals = [230.0] * 255 + [228.5, 227.0, 225.5, 224.0, 223.1]
        slv_vals = [28.0] * 255 + [27.5, 27.0, 26.6, 26.3, 26.04]
        tlt_vals = [92.0] * 255 + [91.5, 91.0, 90.5, 90.0, 89.5]
        wti_vals = [72.0] * 255 + [71.9, 71.8, 71.8, 71.7, 71.64]
        # USDJPY crosses >= 160 intervention zone.
        usdjpy_vals = [154.0] * 255 + [156.0, 157.5, 158.8, 159.8, 160.8]
        # VIX/VIX3M hysteresis: backwardation at -4, flat at -3, contango at -2 (1/2) & -1 (2/2)
        # Wait: let's keep final day at 1/2 so throttle_active stays True (locks on -3, flat -2,
        # contango -1 -> 1/2!).
        vix_vals = [16.0] * 257 + [24.0, 19.4, 18.4]
        vix3m_vals = [20.0] * 260

        _seed_bars(conn, "SPX", days, spx_vals, kind="index")
        _seed_bars(conn, "SPY", days, spy_vals, kind="etf")
        _seed_bars(conn, "QQQ", days, qqq_vals, kind="etf")
        _seed_bars(conn, "RSP", days, [170.0 + 0.05 * i for i in range(260)], kind="etf")
        _seed_bars(conn, "IWM", days, [210.0 + 0.05 * i for i in range(260)], kind="etf")
        _seed_bars(conn, "DXY", days, dxy_vals, kind="index")
        _seed_bars(conn, "US3M", days, us3m_vals, kind="rate")
        _seed_bars(conn, "US10Y", days, us10y_vals, kind="rate")
        _seed_bars(conn, "US30Y", days, us30y_vals, kind="rate")
        _seed_bars(conn, "GLD", days, gld_vals, kind="etf")
        _seed_bars(conn, "SLV", days, slv_vals, kind="etf")
        _seed_bars(conn, "TLT", days, tlt_vals, kind="etf")
        _seed_bars(conn, "WTI", days, wti_vals, kind="future")
        _seed_bars(conn, "USDJPY", days, usdjpy_vals, kind="fx")
        _seed_bars(conn, "VIX", days, vix_vals, kind="index")
        _seed_bars(conn, "HYG", days, [80.0] * 260, kind="etf")
        _seed_bars(conn, "IEF", days, [95.0] * 260, kind="etf")
        _seed_bars(conn, "MOVE", days, [95.0] * 260, kind="index")

        # 8 of 11 XL sectors positive over 5D (72.7% >= 60% -> Column 3 passes).
        for idx_xl, xl in enumerate(XL):
            tail_step = 0.6 if idx_xl < 8 else -0.6
            xl_vals = [100.0] * 255 + [100.0 + tail_step * (k + 1) for k in range(5)]
            _seed_bars(conn, xl, days, xl_vals, kind="etf")

        # 16/20 constituents strong -> 80% above MA50.
        for idx_c, sym in enumerate(constituents):
            c_vals = [80.0 + (0.2 if idx_c < 16 else -0.15) * i for i in range(260)]
            _seed_bars(conn, sym, days, c_vals, kind="stock")

        store.upsert_series(
            conn, "CBOE_VIX3M", list(zip(days, vix3m_vals, strict=True)), "cboe", "t"
        )
        # US2Y > US10Y (inverted curve!)
        store.upsert_series(conn, "US2Y", [(d, 4.75) for d in days], "fred", "t")
        # HY_OAS jumps within trailing 15 sessions (< 21d 1M lookback) so Octant shows +delta.
        hy_vals = [3.0] * 245 + [4.4] * 15
        store.upsert_series(conn, "HY_OAS", list(zip(days, hy_vals, strict=True)), "fred", "t")
        real_vals = [1.60] * 190 + [2.25] * 70
        store.upsert_series(conn, "REAL10Y", list(zip(days, real_vals, strict=True)), "fred", "t")
        store.upsert_series(conn, "SOFR", [(d, 4.44) for d in days], "fred", "t")
        store.upsert_series(conn, "IORB", [(d, 4.40) for d in days], "fred", "t")
        # FRED ICSA in raw persons (255,000 -> normalized to 255.0k > 240k!)
        store.upsert_series(conn, "ICSA", [(d, 255_000.0) for d in days[::5]], "fred", "t")

        # Broad ETF positive 1D large net flow -> Column 2 passes.
        store.upsert_flow(
            conn,
            "SPY",
            longbridge.Flow(days[-1], 600_000_000.0, 250_000_000.0, 0, 0, 0, 0),
            "t",
        )
        conn.commit()
    finally:
        conn.close()

    resp = client.get("/api/screens/market")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # 1. Collateral State 2 + all 3 cashification micro-signals + gold/silver decoupling
    col = body["collateral_state"]
    assert col["state_code"] == "state_2_centripetal"
    assert col["tone"] == "neg"
    assert col["gold_silver_decoupling"] is not None and col["gold_silver_decoupling"] > 0.0
    assert set(col["cashification_signal_codes"]) == {
        "us30y_reversal",
        "metals_equity_liquidation",
        "wti_apathy",
    }

    # 2. Vol term hysteresis: 1.20 backwardation -> 0.97 flat -> 0.92 contango (1/2, still locked!)
    vt = body["vol_term_hysteresis"]
    assert vt["term_state"] == "contango"
    assert vt["throttle_active"] is True
    assert vt["missing_fail_closed"] is False
    assert vt["contango_streak"] == 1
    assert vt["streak_label"] == "1/2"
    assert len(vt["history"]) == 252
    assert vt["history"][-3]["term_state"] == "backwardation"
    assert vt["history"][-2]["term_state"] == "flat"
    assert vt["history"][-1]["streak_label"] == "1/2"

    # 3. Fed pivots & carry: inverted curve, 3/3 pivot triggers (ICSA 255k + 2s10s<0 + SPX<swing),
    #    USDJPY >= 160 alert.
    fpc = body["fed_pivots_and_carry"]
    assert fpc["yield_curve_regime"]["regime"] == "inverted"
    piv = fpc["fed_pivot_triggers"]
    assert piv["claims_gt_240k"] is True
    assert piv["curve_2s10s_inverted"] is True
    assert piv["spx_below_prior_swing_low"] is True
    assert piv["triggered_count"] == 3
    assert piv["available_count"] == 3
    assert fpc["jpy_carry_alert"]["active"] is True
    assert fpc["jpy_carry_alert"]["trigger_reason"] == "usdjpy_intervention_zone"

    # 4. Post-close 4-column confirmation (3/4 pass: QQQ>SPY, SPY flow>0, XL>=60%; SPY below EMA20)
    pc = body["postclose_confirmation"]
    assert pc["available_count"] == 4
    assert pc["passed_count"] == 3
    assert pc["verdict_code"] == "institutional_confirmed"
    col_map = {c["key"]: c for c in pc["columns"]}
    assert col_map["tech_leadership"]["passed"] is True
    assert col_map["large_etf_flow"]["passed"] is True
    assert col_map["sector_breadth"]["passed"] is True
    assert col_map["ema20_reclaim"]["passed"] is False

    # 5. Octant 8-axis unified stress ring (Today vs 1M ago)
    octant = body["octant_telemetry"]
    assert octant["available_axes"] == 8
    assert [ax["key"] for ax in octant["axes"]] == list(md.OCTANT_AXIS_ORDER)
    assert octant["composite_stress_score"] is not None
    assert 0.0 <= octant["composite_stress_score"] <= 100.0
    hy_ax = next(ax for ax in octant["axes"] if ax["key"] == "hy_oas")
    assert hy_ax["prev_stress_score"] is not None
    assert hy_ax["delta_score"] is not None and hy_ax["delta_score"] > 0.0
    assert octant["most_worsened_axis"] is not None

    # Verify fail-closed missing day behavior when CBOE_VIX3M lags VIX by 1 session
    conn2 = connect(db_path)
    try:
        conn2.execute(
            "DELETE FROM series_points WHERE series = 'CBOE_VIX3M' AND date = ?", (days[-1],)
        )
        store.bump_generation(conn2)
        conn2.commit()
    finally:
        conn2.close()
    resp_lag = client.get("/api/screens/market")
    assert resp_lag.status_code == 200
    vt_lag = resp_lag.json()["vol_term_hysteresis"]
    assert vt_lag["term_state"] == "missing"
    assert vt_lag["missing_fail_closed"] is True
    assert vt_lag["throttle_active"] is True
    assert vt_lag["streak_label"] == "0/2"


# ---------------------------------------------------------------------------
# 3. 5Y Narrative Timeline (compact gzip <= 120 KB, pins, Octant scores, ETag)
# ---------------------------------------------------------------------------


def test_market_narrative_timeline_5y_compact_gzip_pins_and_endpoint(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_path = isolated_env
    days = _nyse_days(1350, date(2026, 11, 20))
    constituents = [f"NTL{i:02d}" for i in range(20)]
    monkeypatch.setattr(market_screen_mod, "_spx_members", lambda: constituents)

    conn = connect(db_path)
    try:
        n = len(days)
        spx_vals: list[float] = []
        vix_vals: list[float] = []
        hy_vals: list[float] = []
        dxy_vals: list[float] = []
        us10y_vals: list[float] = []
        gld_vals: list[float] = []
        tlt_vals: list[float] = []
        for i in range(n):
            base_spx = 3800.0 + i * 1.4
            if 400 <= i <= 425:
                # VIX >= 30 & regime switch shock episode
                spx_vals.append(base_spx * 0.85)
                vix_vals.append(36.0)
                hy_vals.append(3.6)
            elif 700 <= i <= 730:
                # HY OAS >= 5.0% credit stress episode
                spx_vals.append(base_spx * 0.90)
                vix_vals.append(24.0)
                hy_vals.append(5.6)
            elif 950 <= i <= 965:
                # Collateral State 2 episode (DXY up, US10Y up, SPY down, GLD down)
                spx_vals.append(base_spx - (i - 949) * 35.0)
                vix_vals.append(22.0)
                hy_vals.append(3.4)
            else:
                spx_vals.append(base_spx)
                vix_vals.append(15.0)
                hy_vals.append(3.1)

            if 950 <= i <= 965:
                dxy_vals.append(102.0 + (i - 949) * 0.4)
                us10y_vals.append(4.0 + (i - 949) * 0.05)
                gld_vals.append(220.0 - (i - 949) * 2.5)
            else:
                dxy_vals.append(102.0)
                us10y_vals.append(4.0)
                gld_vals.append(220.0)
            tlt_vals.append(95.0)

        # RSP surges faster than SPY during trailing thrust window so RSP/SPY 10D >= 0.
        rsp_vals = [
            150.0 + 0.02 * i if i < n - 38 else 180.0 + 1.5 * (i - (n - 38)) for i in range(n)
        ]
        _seed_bars(conn, "SPX", days, spx_vals, kind="index")
        _seed_bars(conn, "SPY", days, [v / 10.0 for v in spx_vals], kind="etf")
        _seed_bars(conn, "RSP", days, rsp_vals, kind="etf")
        _seed_bars(conn, "VIX", days, vix_vals, kind="index")
        _seed_bars(conn, "DXY", days, dxy_vals, kind="index")
        _seed_bars(conn, "US10Y", days, us10y_vals, kind="rate")
        _seed_bars(conn, "GLD", days, gld_vals, kind="etf")
        _seed_bars(conn, "TLT", days, tlt_vals, kind="etf")
        _seed_bars(conn, "USDJPY", days, [150.0] * n, kind="fx")

        # Breadth washout around days[-45..-38] followed by sharp thrust around days[-30..-20].
        tail_days = days[-320:]
        for idx_c, sym in enumerate(constituents):
            c_vals: list[float] = []
            for k in range(len(tail_days)):
                if 270 <= k <= 282:
                    c_vals.append(60.0 - (k - 270) * 1.5)
                elif k > 282:
                    c_vals.append(125.0 + (k - 282) * 1.2 + idx_c * 0.1)
                else:
                    c_vals.append(100.0 + k * 0.1)
            _seed_bars(conn, sym, tail_days, c_vals, kind="stock")

        store.upsert_series(conn, "CBOE_VIX3M", [(d, 19.0) for d in days], "cboe", "t")
        store.upsert_series(conn, "HY_OAS", list(zip(days, hy_vals, strict=True)), "fred", "t")
        store.upsert_series(conn, "REAL10Y", [(d, 1.8) for d in days], "fred", "t")
        store.upsert_series(conn, "SOFR", [(d, 4.38) for d in days], "fred", "t")
        store.upsert_series(conn, "IORB", [(d, 4.40) for d in days], "fred", "t")
        conn.commit()
    finally:
        conn.close()

    res_mkt = client.get("/api/screens/market")
    assert res_mkt.status_code == 200
    tl_embedded = res_mkt.json()["narrative_timeline"]

    res_tl = client.get("/api/screens/market-timeline", params={"range": "5Y"})
    assert res_tl.status_code == 200
    assert "etag" in res_tl.headers
    tl_standalone = res_tl.json()

    # Warm ETag 304 on dedicated timeline endpoint
    res_304 = client.get(
        "/api/screens/market-timeline",
        params={"range": "5Y"},
        headers={"If-None-Match": res_tl.headers["etag"]},
    )
    assert res_304.status_code == 304

    assert tl_embedded == tl_standalone
    pts = tl_standalone["points"]
    assert 240 <= len(pts) <= 380

    # Gzipped payload budget <= 120 KB
    gz_bytes = gzip.compress(json.dumps(tl_standalone, separators=(",", ":")).encode("utf-8"))
    assert len(gz_bytes) <= 120 * 1024

    # Every point carries all 8 Octant axis scores
    for pt in pts:
        assert set(pt["octant_scores"]) == set(md.OCTANT_AXIS_ORDER)

    # All milestone pin kinds present and snapped to points[]
    pin_kinds = {p["kind"] for p in tl_standalone["milestone_pins"]}
    assert {
        "regime_switch",
        "vix_shock",
        "hy_oas_stress",
        "collateral_state_2",
        "breadth_washout",
        "breadth_thrust",
    } <= pin_kinds
    point_dates = {p["date"] for p in pts}
    for pin in tl_standalone["milestone_pins"]:
        assert pin["date"] in point_dates
        assert pin["spx_close"] is not None

    zones = tl_standalone["regime_zones"]
    assert zones[0]["start"] == pts[0]["date"]
    assert zones[-1]["end"] == pts[-1]["date"]


# ---------------------------------------------------------------------------
# 4. `/api/screens/macro-charts` v8 upgrades (RMP/QE, BAA10Y 40Y, 13W delta)
# ---------------------------------------------------------------------------


def test_macro_charts_v8_yield_curve_rmp_baa10y_40y_and_delta_13w(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_path = isolated_env
    days = _nyse_days(500, date(2026, 11, 20))
    weds = _wednesdays(60, date(2026, 11, 18))

    conn = connect(db_path)
    try:
        _seed_bars(conn, "SPX", days, [4800.0 + i * 1.5 for i in range(len(days))], kind="index")
        _seed_bars(conn, "VIX", days, [15.5] * len(days), kind="index")
        # US3M falls -15bp over 21d while US10Y stays sticky (-2bp) -> RMP tail insurance!
        us3m_vals = [4.40] * (len(days) - 21) + [4.25] * 21
        us10y_vals = [4.25] * (len(days) - 21) + [4.23] * 21
        # US2Y falls -25bp over 21d (faster than 10Y) with 10Y > 2Y -> bull_steepener!
        us2y_vals = [4.10] * (len(days) - 21) + [3.85] * 21
        _seed_bars(conn, "US3M", days, us3m_vals, kind="rate")
        _seed_bars(conn, "US10Y", days, us10y_vals, kind="rate")
        _seed_bars(conn, "US30Y", days, [4.50] * len(days), kind="rate")
        _seed_bars(conn, "WTI", days, [70.0] * len(days), kind="future")
        _seed_bars(conn, "USDJPY", days, [151.0] * len(days), kind="fx")
        _seed_bars(conn, "DXY", days, [104.0] * len(days), kind="index")

        store.upsert_series(conn, "US2Y", list(zip(days, us2y_vals, strict=True)), "fred", "t")
        # BAA10Y starts at days[0] (long horizon), HY_OAS starts much later at days[220].
        baa_vals = [1.5 + (i % 40) * 0.05 for i in range(len(days))]
        store.upsert_series(conn, "BAA10Y", list(zip(days, baa_vals, strict=True)), "fred", "t")
        store.upsert_series(
            conn,
            "HY_OAS",
            [(d, 3.2 + (idx % 20) * 0.04) for idx, d in enumerate(days[220:])],
            "fred",
            "t",
        )
        # WALCL decreases -3,000 M/wk (-3 B/wk -> -39 B over 13w)
        # WRESBAL increases +2,000 M/wk (+2 B/wk -> +26 B over 13w)
        # WDTGAL increases +1,000 M/wk (+1 B/wk -> +13 B over 13w)
        # RRPONTSYD decreases -5 B/wk (-65 B over 13w)
        store.upsert_series(
            conn, "WALCL", [(d, 7_200_000.0 - i * 3_000.0) for i, d in enumerate(weds)], "fred", "t"
        )
        store.upsert_series(
            conn,
            "WRESBAL",
            [(d, 3_100_000.0 + i * 2_000.0) for i, d in enumerate(weds)],
            "fred",
            "t",
        )
        store.upsert_series(
            conn,
            "WDTGAL",
            [(d, 600_000.0 + i * 1_000.0) for i, d in enumerate(weds)],
            "fred",
            "t",
        )
        store.upsert_series(
            conn, "RRPONTSYD", [(d, 400.0 - i * 5.0) for i, d in enumerate(weds)], "fred", "t"
        )
        conn.commit()
    finally:
        conn.close()

    garch_calls = 0
    real_fit = qm.fit_garch11_mle

    def spy_fit(*args, **kwargs):
        nonlocal garch_calls
        garch_calls += 1
        return real_fit(*args, **kwargs)

    monkeypatch.setattr(qm, "fit_garch11_mle", spy_fit)

    res = client.get("/api/screens/macro-charts", params={"range": "1Y"})
    assert res.status_code == 200, res.text
    assert "net_liq" not in res.text.lower()
    assert garch_calls == 0

    body = res.json()
    assert body["yield_curve_regime"]["regime"] == "bull_steepener"
    assert body["yield_curve_regime"]["label_zh"]
    assert body["yield_curve_regime"]["explainer_zh"]
    assert body["rmp_vs_qe_test"]["code"] == "rmp_tail_insurance"
    assert body["fed_pivots_and_carry"]["yield_curve_regime"] == body["yield_curve_regime"]
    assert body["fed_pivots_and_carry"]["rmp_vs_qe_test"] == body["rmp_vs_qe_test"]

    assert body["hy_oas_start_date"] == days[220]
    baa = body["baa10y_percentiles"]
    assert baa["start_date"] == days[0]
    assert baa["start_date"] < body["hy_oas_start_date"]
    assert baa["p20"] <= baa["p50"] <= baa["p80"]
    for p20, p50, p80 in zip(baa["baa10y_p20"], baa["baa10y_p50"], baa["baa10y_p80"], strict=True):
        if p20 is not None and p50 is not None and p80 is not None:
            assert p20 <= p50 <= p80
        else:
            pass

    # Existing fed_balance_sheet keeps exact 6 keys (backwards-compatible!)
    assert set(body["fed_balance_sheet"]) == {
        "dates",
        "walcl_t",
        "wresbal_t",
        "wdtgal_t",
        "rrpontsyd_t",
        "spx_close",
    }

    # Independent 13-week marginal changes in $B (NEVER summed net liquidity)
    d13 = body["fed_balance_sheet_delta_13w"]
    assert d13["unit"] == "bn_usd"
    assert d13["latest_walcl_delta_13w_b"] == pytest.approx(-39.0)
    assert d13["latest_wresbal_delta_13w_b"] == pytest.approx(26.0)
    assert d13["latest_wdtgal_delta_13w_b"] == pytest.approx(13.0)
    assert d13["latest_rrpontsyd_delta_13w_b"] == pytest.approx(-65.0)

    # PIT 10x future-shock invariance on baa10y_percentiles & fed_balance_sheet_delta_13w
    cutoff = days[-60]
    conn_r = connect(db_path)
    try:
        clean_cut = market_screen_mod._build_macro_charts_uncached(
            conn_r, chart_range="1Y", as_of=cutoff
        )
    finally:
        conn_r.close()
    conn_m = connect(db_path)
    try:
        store.upsert_series(
            conn_m,
            "BAA10Y",
            [(d, 25.0) for d in days[-40:]],
            "fred",
            "shock",
        )
        store.upsert_series(
            conn_m,
            "WALCL",
            [(d, 99_000_000.0) for d in weds[-8:]],
            "fred",
            "shock",
        )
        conn_m.commit()
        shocked_cut = market_screen_mod._build_macro_charts_uncached(
            conn_m, chart_range="1Y", as_of=cutoff
        )
    finally:
        conn_m.close()
    assert clean_cut.baa10y_percentiles == shocked_cut.baa10y_percentiles
    assert clean_cut.fed_balance_sheet_delta_13w == shocked_cut.fed_balance_sheet_delta_13w


# ---------------------------------------------------------------------------
# 5. `/api/screens/volatility`: hysteresis + State 3 washout, zero GARCH MLE
# ---------------------------------------------------------------------------


def test_volatility_screen_surfaces_vol_term_hysteresis_and_collateral_state_no_garch(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_path = isolated_env
    days = _nyse_days(120, date(2026, 11, 20))

    conn = connect(db_path)
    try:
        # Build negatively correlated TLT & SPY (corr_tlt_spy_63d < -0.1) + VIX=36 + HY_OAS=5.6%
        # -> State 3 Macro Washout (bond hedge restored)!
        spy_vals: list[float] = []
        tlt_vals: list[float] = []
        spy_p, tlt_p = 500.0, 95.0
        for i in range(len(days)):
            step = 0.015 if i % 2 == 0 else -0.014
            spy_p *= 1.0 + step
            tlt_p *= 1.0 - step * 0.9
            spy_vals.append(round(spy_p, 4))
            tlt_vals.append(round(tlt_p, 4))
        _seed_bars(conn, "SPY", days, spy_vals, kind="etf")
        _seed_bars(conn, "TLT", days, tlt_vals, kind="etf")
        _seed_bars(conn, "GLD", days, [220.0 + 0.05 * i for i in range(len(days))], kind="etf")
        _seed_bars(conn, "DXY", days, [103.0] * len(days), kind="index")
        _seed_bars(conn, "US10Y", days, [4.2 - 0.002 * i for i in range(len(days))], kind="rate")

        # VIX/VIX3M: backwardation (-3), contango (-2 -> 1/2), contango (-1 -> 2/2 unlocked!)
        vix_pts = [(d, 36.0) for d in days[:-3]] + [
            (days[-3], 36.0),
            (days[-2], 32.0),
            (days[-1], 32.0),
        ]
        vix3m_pts = [(d, 35.0) for d in days[:-2]] + [
            (days[-2], 36.0),
            (days[-1], 36.0),
        ]
        store.upsert_series(conn, "CBOE_VIX", vix_pts, "cboe", "t")
        store.upsert_series(conn, "CBOE_VIX3M", vix3m_pts, "cboe", "t")
        store.upsert_series(conn, "HY_OAS", [(d, 5.6) for d in days], "fred", "t")
        conn.commit()
    finally:
        conn.close()

    garch_calls = 0
    real_fit = qm.fit_garch11_mle

    def spy_fit(*args, **kwargs):
        nonlocal garch_calls
        garch_calls += 1
        return real_fit(*args, **kwargs)

    monkeypatch.setattr(qm, "fit_garch11_mle", spy_fit)

    res = client.get("/api/screens/volatility")
    assert res.status_code == 200, res.text
    assert garch_calls == 0
    body = res.json()

    vt = body["vol_term_hysteresis"]
    assert vt["term_state"] == "contango"
    assert vt["throttle_active"] is False
    assert vt["streak_label"] == "2/2"
    assert vt["contango_streak"] == 2
    assert len(vt["history"]) == len(days)

    col = body["collateral_state"]
    assert col["state_code"] == "state_3_macro_washout"
    assert col["tone"] == "warn"
    assert col["corr_tlt_spy_63d"] is not None and col["corr_tlt_spy_63d"] < -0.1


# ---------------------------------------------------------------------------
# 6. `/api/screens/breadth`: 3-state, 23Y RSP/SPY, MA200 on all 252d, dedup
# ---------------------------------------------------------------------------


def test_breadth_v8_three_state_rsp_spy_ma200_dedup_and_pit_invariance(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_path = isolated_env
    # 480 sessions ensures every single point in trailing 252d history has >= 200 warmup bars!
    days = _nyse_days(480, date(2026, 11, 20))
    constituents = tuple(f"BRD{i:02d}" for i in range(20))
    monkeypatch.setattr(breadth_screen_mod, "_spx_constituents", lambda: constituents)

    conn = connect(db_path)
    try:
        # SPX steadily makes fresh highs across the entire window.
        spx_vals = [4000.0 + 3.0 * i for i in range(len(days))]
        spy_vals = [v / 10.0 for v in spx_vals]
        # RSP lags SPY sharply in the last 35 days so RSP/SPY drops below its 50DMA & 21d <= -1.5%.
        rsp_vals = [
            160.0 + 0.12 * i if i < 445 else 213.4 - 0.6 * (i - 445) for i in range(len(days))
        ]
        _seed_bars(conn, "SPX", days, spx_vals, kind="index")
        _seed_bars(conn, "SPY", days, spy_vals, kind="etf")
        _seed_bars(conn, "RSP", days, rsp_vals, kind="etf")

        # 20 constituents all rally until day 435 (100% above MA50), then 12/20 break down
        # for 30+ consecutive days (above_ma50_pct drops to 40.0% < 55.0%, >= 12pp drop!).
        for idx_c, sym in enumerate(constituents):
            if idx_c < 12:
                c_vals = [
                    80.0 + 0.2 * i if i < 435 else 167.0 - 1.8 * (i - 435) for i in range(len(days))
                ]
            else:
                c_vals = [80.0 + 0.2 * i for i in range(len(days))]
            _seed_bars(conn, sym, days, c_vals, kind="stock")
        conn.commit()
    finally:
        conn.close()

    res = client.get("/api/screens/breadth")
    assert res.status_code == 200, res.text
    body = res.json()

    hist = body["history"]
    assert len(hist) == breadth_domain.HISTORY_DAYS == 252

    # Every single history point has MA200, MA50, EMA20, SPX close, and exact RSP/SPY ratio!
    rsp_map = dict(zip(days, rsp_vals, strict=True))
    spy_map = dict(zip(days, spy_vals, strict=True))
    for pt in hist:
        assert pt["gate_passed"] is True
        assert pt["above_ema20_pct"] is not None
        assert pt["above_ma50_pct"] is not None
        assert pt["above_ma200_pct"] is not None
        assert pt["spx_close"] is not None
        expected_ratio = round(rsp_map[pt["date"]] / spy_map[pt["date"]], 4)
        assert pt["rsp_spy_ratio"] == pytest.approx(expected_ratio, abs=1e-4)

    # Structural narrowing state + cooldown deduplication (eliminates 40+ consecutive spam pins!)
    assert body["breadth_state"] == "structural_narrowing"
    assert body["breadth_state_tone"] == "warn"
    assert body["breadth_state_label_zh"]
    assert body["breadth_state_explainer_zh"]
    assert body["top_divergence_dates"] == body["narrowing_dates"]
    assert 1 <= len(body["narrowing_dates"]) <= 5
    day_idx = {d: i for i, d in enumerate(days)}
    narrow_indices = [day_idx[d] for d in body["narrowing_dates"]]
    assert all(b - a >= 10 for a, b in zip(narrow_indices, narrow_indices[1:], strict=False))

    # PIT 10x future-shock invariance at cutoff = days[-15]
    cutoff = days[-15]
    pit_clean = client.get("/api/screens/breadth", params={"as_of": cutoff}).json()
    conn_m = connect(db_path)
    try:
        for sym in (*constituents, "SPX", "SPY", "RSP"):
            shock_bars = [Bar(d, 9999.0, 9999.0, 9999.0, 9999.0, 1_000_000.0) for d in days[-14:]]
            store.upsert_bars(conn_m, sym, shock_bars, "shock", "shock")
        store.bump_generation(conn_m)
        conn_m.commit()
    finally:
        conn_m.close()
    pit_shock = client.get("/api/screens/breadth", params={"as_of": cutoff}).json()
    assert pit_clean == pit_shock


def test_breadth_v8_washout_to_breadth_thrust_transition(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_path = isolated_env
    days = _nyse_days(320, date(2026, 11, 20))
    constituents = tuple(f"THR{i:02d}" for i in range(20))
    monkeypatch.setattr(breadth_screen_mod, "_spx_constituents", lambda: constituents)

    conn = connect(db_path)
    try:
        spx_vals = [5000.0] * 290 + [4600.0] * 12 + [5050.0 + 15.0 * k for k in range(18)]
        spy_vals = [v / 10.0 for v in spx_vals]
        # RSP rallies faster than SPY during thrust -> RSP/SPY 10D >= 0!
        rsp_vals = [170.0] * 290 + [152.0] * 12 + [175.0 + 1.2 * k for k in range(18)]
        _seed_bars(conn, "SPX", days, spx_vals, kind="index")
        _seed_bars(conn, "SPY", days, spy_vals, kind="etf")
        _seed_bars(conn, "RSP", days, rsp_vals, kind="etf")

        # All 20 stocks collapse (washout: EMA20=0%, MA50=0%), then surge above EMA20 (100%).
        for idx_c, sym in enumerate(constituents):
            c_vals = (
                [100.0 + idx_c * 0.1] * 290
                + [65.0 - k * 1.5 for k in range(12)]
                + [120.0 + k * 2.0 for k in range(18)]
            )
            _seed_bars(conn, sym, days, c_vals, kind="stock")
        conn.commit()
    finally:
        conn.close()

    res = client.get("/api/screens/breadth")
    assert res.status_code == 200, res.text
    body = res.json()
    assert len(body["washout_dates"]) >= 1
    assert len(body["thrust_dates"]) >= 1
    assert body["breadth_state"] == "breadth_thrust"
    assert body["breadth_state_tone"] == "pos"


# ---------------------------------------------------------------------------
# 7. `/api/screens/sectors` (12W RRG, 5 flow_regimes, coverage_pct, postclose)
#    & `datasets.py` (all 9 custom theme basket members in Core daily_flow_plan)
# ---------------------------------------------------------------------------


def test_sectors_v8_12w_rrg_flow_regime_coverage_postclose_and_datasets_9_baskets(
    isolated_env,
) -> None:
    assert sectors_screen_mod.TRAIL_WEEKS == 12
    client, db_path = isolated_env
    # 175 trading days (~35 weeks) -> weekly RRG has full 12-week orbital trail!
    days = _nyse_days(175, date(2026, 11, 20))

    conn = connect(db_path)
    try:
        ensure_fixed(conn, NOW)
        _seed_bars(conn, "SPY", days, [500.0 + 0.15 * i for i in range(len(days))], kind="etf")
        _seed_bars(conn, "QQQ", days, [440.0 + 0.25 * i for i in range(len(days))], kind="etf")
        _seed_bars(conn, "IWM", days, [200.0 + 0.08 * i for i in range(len(days))], kind="etf")
        _seed_bars(conn, "RSP", days, [170.0 + 0.07 * i for i in range(len(days))], kind="etf")
        _seed_bars(conn, "MTUM", days, [190.0 + 0.10 * i for i in range(len(days))], kind="etf")
        _seed_bars(conn, "USMV", days, [90.0 + 0.03 * i for i in range(len(days))], kind="etf")

        for idx_xl, xl in enumerate(XL):
            slope = 0.22 if idx_xl < 8 else -0.05
            _seed_bars(conn, xl, days, [100.0 + slope * i for i in range(len(days))], kind="etf")

        # Seed custom basket members for QUANTUM (4/5 = 80% flow coverage -> sustained_inflow)
        # and MEM (2/5 = 40% flow coverage < 70% gate -> unavailable).
        for m_sym in (*BASKET_MEMBERS["QUANTUM"], *BASKET_MEMBERS["MEM"]):
            _seed_bars(conn, m_sym, days, [50.0 + 0.1 * i for i in range(len(days))], kind="stock")

        # 5 distinct flow_regime patterns across XL ETFs + broad SPY flow:
        # XLK: 1D +200k, 5D +600k -> sustained_inflow
        for d in days[-5:]:
            store.upsert_flow(
                conn, "XLK", longbridge.Flow(d, 300_000.0, 100_000.0, 0, 0, 0, 0), "t"
            )
            store.upsert_flow(
                conn, "SPY", longbridge.Flow(d, 500_000.0, 200_000.0, 0, 0, 0, 0), "t"
            )
        # XLF: 4 days -200k, last day +100k -> 1D +100k, 5D -700k -> short_bounce
        for d in days[-5:-1]:
            store.upsert_flow(
                conn, "XLF", longbridge.Flow(d, 100_000.0, 300_000.0, 0, 0, 0, 0), "t"
            )
        store.upsert_flow(
            conn, "XLF", longbridge.Flow(days[-1], 250_000.0, 150_000.0, 0, 0, 0, 0), "t"
        )
        # XLE: 4 days +200k, last day -100k -> 1D -100k, 5D +700k -> distribution
        for d in days[-5:-1]:
            store.upsert_flow(
                conn, "XLE", longbridge.Flow(d, 300_000.0, 100_000.0, 0, 0, 0, 0), "t"
            )
        store.upsert_flow(
            conn, "XLE", longbridge.Flow(days[-1], 100_000.0, 200_000.0, 0, 0, 0, 0), "t"
        )
        # XLV: 5 days -200k -> 1D -200k, 5D -1000k -> sustained_outflow
        for d in days[-5:]:
            store.upsert_flow(
                conn, "XLV", longbridge.Flow(d, 100_000.0, 300_000.0, 0, 0, 0, 0), "t"
            )
        # XLU: zero flow rows -> unavailable, flow_coverage_pct == 0.0

        # QUANTUM: 5 of 7 index members have 5d positive flow (71.4% >= 70% gate)
        for m_sym in BASKET_MEMBERS["QUANTUM"][:5]:
            for d in days[-5:]:
                store.upsert_flow(
                    conn, m_sym, longbridge.Flow(d, 250_000.0, 50_000.0, 0, 0, 0, 0), "t"
                )
        # MEM: only 2 of 8 index members have flow (25% < 70% gate)
        for m_sym in ("MU", "WDC"):
            for d in days[-5:]:
                store.upsert_flow(
                    conn, m_sym, longbridge.Flow(d, 250_000.0, 50_000.0, 0, 0, 0, 0), "t"
                )
        conn.commit()

        # Verify datasets.py includes ALL 10 custom theme baskets' US-listed index members in Core!
        assert len(BASKET_MEMBERS) == 10
        ordered, tail = datasets_mod.daily_flow_plan(conn, max_symbols=10)
        basket_core = datasets_mod.custom_basket_flow_symbols()
        expected_us_basket_members = {
            m.replace(".", "-")
            for members in BASKET_MEMBERS.values()
            for m in members
            if m not in massive.NON_US_EXPLICIT_SYMBOLS
        }
        assert set(basket_core) == expected_us_basket_members
        assert len(basket_core) == 83
        for sym in expected_us_basket_members:
            assert sym in ordered
            assert sym not in tail
    finally:
        conn.close()

    res = client.get("/api/screens/sectors")
    assert res.status_code == 200, res.text
    body = res.json()

    # 12W weekly RRG orbital trail
    xlk_week = next(t for t in body["trails"] if t["symbol"] == "XLK" and t["period"] == "week")
    assert len(xlk_week["points"]) == 12

    rows_by_sym = {r["symbol"]: r for g in body["groups"] for r in g["rows"]}
    assert rows_by_sym["XLK"]["flow_regime"] == "sustained_inflow"
    assert rows_by_sym["XLK"]["flow_coverage_pct"] == pytest.approx(100.0)
    assert rows_by_sym["XLF"]["flow_regime"] == "short_bounce"
    assert rows_by_sym["XLF"]["flow_coverage_pct"] == pytest.approx(100.0)
    assert rows_by_sym["XLE"]["flow_regime"] == "distribution"
    assert rows_by_sym["XLE"]["flow_coverage_pct"] == pytest.approx(100.0)
    assert rows_by_sym["XLV"]["flow_regime"] == "sustained_outflow"
    assert rows_by_sym["XLV"]["flow_coverage_pct"] == pytest.approx(100.0)
    assert rows_by_sym["XLU"]["flow_regime"] == "unavailable"
    assert rows_by_sym["XLU"]["flow_coverage_pct"] == pytest.approx(0.0)

    assert rows_by_sym["QUANTUM"]["flow_coverage"] == "5/7"
    assert rows_by_sym["QUANTUM"]["flow_coverage_pct"] == pytest.approx(71.4)
    assert rows_by_sym["QUANTUM"]["flow_regime"] == "sustained_inflow"

    assert rows_by_sym["MEM"]["flow_coverage"] == "2/8"
    assert rows_by_sym["MEM"]["flow_coverage_pct"] == pytest.approx(25.0)
    assert rows_by_sym["MEM"]["flow_regime"] == "unavailable"

    # postclose_confirmation parity between /api/screens/sectors and /api/screens/market
    sec_pc = body["postclose_confirmation"]
    assert sec_pc is not None
    assert sec_pc["verdict_code"] == "institutional_confirmed"
    assert sec_pc["passed_count"] == 4
    assert sec_pc["available_count"] == 4

    mkt_res = client.get("/api/screens/market")
    assert mkt_res.status_code == 200
    assert mkt_res.json()["postclose_confirmation"] == sec_pc


# ---------------------------------------------------------------------------
# 8. Global compliance sweep (zero forbidden words, zero local paths, finite JSON)
# ---------------------------------------------------------------------------


def test_v8_all_endpoints_forbidden_words_privacy_and_strict_json_compliance(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_path = isolated_env
    days = _nyse_days(260, date(2026, 11, 20))
    weds = _wednesdays(30, date(2026, 11, 18))
    constituents = tuple(f"CMP{i:02d}" for i in range(20))
    monkeypatch.setattr(market_screen_mod, "_spx_members", lambda: list(constituents))
    monkeypatch.setattr(breadth_screen_mod, "_spx_constituents", lambda: constituents)

    conn = connect(db_path)
    try:
        for sym, base in (
            ("SPX", 5000.0),
            ("SPY", 500.0),
            ("QQQ", 450.0),
            ("RSP", 170.0),
            ("IWM", 210.0),
            ("VIX", 18.0),
            ("DXY", 104.0),
            ("US3M", 4.3),
            ("US10Y", 4.2),
            ("US30Y", 4.5),
            ("GLD", 230.0),
            ("SLV", 28.0),
            ("TLT", 92.0),
            ("WTI", 70.0),
            ("USDJPY", 155.0),
            ("HYG", 80.0),
            ("IEF", 95.0),
            ("MOVE", 95.0),
        ):
            _seed_bars(conn, sym, days, [base + 0.05 * i for i in range(len(days))])
        for xl in XL:
            _seed_bars(conn, xl, days, [100.0 + 0.05 * i for i in range(len(days))])
        for sym in constituents:
            _seed_bars(conn, sym, days, [80.0 + 0.05 * i for i in range(len(days))], kind="stock")
        store.upsert_series(conn, "CBOE_VIX3M", [(d, 20.0) for d in days], "cboe", "t")
        store.upsert_series(conn, "US2Y", [(d, 4.1) for d in days], "fred", "t")
        store.upsert_series(conn, "HY_OAS", [(d, 3.3) for d in days], "fred", "t")
        store.upsert_series(conn, "BAA10Y", [(d, 1.8) for d in days], "fred", "t")
        store.upsert_series(conn, "REAL10Y", [(d, 1.9) for d in days], "fred", "t")
        store.upsert_series(conn, "SOFR", [(d, 4.38) for d in days], "fred", "t")
        store.upsert_series(conn, "IORB", [(d, 4.40) for d in days], "fred", "t")
        store.upsert_series(conn, "WALCL", [(d, 7_000_000.0) for d in weds], "fred", "t")
        store.upsert_series(conn, "WRESBAL", [(d, 3_200_000.0) for d in weds], "fred", "t")
        store.upsert_series(conn, "WDTGAL", [(d, 700_000.0) for d in weds], "fred", "t")
        store.upsert_series(conn, "RRPONTSYD", [(d, 120.0) for d in weds], "fred", "t")
        conn.commit()
    finally:
        conn.close()

    forbidden_words = tuple(
        dict.fromkeys(
            (
                *dossier_domain.FORBIDDEN_TEXT_WORDS_ZH,
                *dossier_domain.FORBIDDEN_POSITION_WORDS_ZH,
                *events_domain.FORBIDDEN_PROMPT_WORDS,
                "可以主动做",
                "保持保守",
            )
        )
    )

    mkt = client.get("/api/screens/market").json()
    tl = client.get("/api/screens/market-timeline").json()
    mc = client.get("/api/screens/macro-charts").json()
    vol = client.get("/api/screens/volatility").json()
    brd = client.get("/api/screens/breadth").json()
    sec = client.get("/api/screens/sectors").json()

    v8_slices = {
        "market_v8": {
            "collateral_state": mkt["collateral_state"],
            "vol_term_hysteresis": mkt["vol_term_hysteresis"],
            "fed_pivots_and_carry": mkt["fed_pivots_and_carry"],
            "postclose_confirmation": mkt["postclose_confirmation"],
            "octant_telemetry": mkt["octant_telemetry"],
            "narrative_timeline": mkt["narrative_timeline"],
        },
        "market_timeline": tl,
        "macro_charts_v8": {
            "yield_curve_regime": mc["yield_curve_regime"],
            "rmp_vs_qe_test": mc["rmp_vs_qe_test"],
            "fed_pivots_and_carry": mc["fed_pivots_and_carry"],
            "hy_oas_start_date": mc["hy_oas_start_date"],
            "baa10y_percentiles": mc["baa10y_percentiles"],
            "fed_balance_sheet_delta_13w": mc["fed_balance_sheet_delta_13w"],
        },
        "volatility_v8": {
            "vol_term_hysteresis": vol["vol_term_hysteresis"],
            "collateral_state": vol["collateral_state"],
        },
        "breadth_v8": {
            "breadth_state": brd["breadth_state"],
            "breadth_state_label_zh": brd["breadth_state_label_zh"],
            "breadth_state_explainer_zh": brd["breadth_state_explainer_zh"],
            "breadth_state_tone": brd["breadth_state_tone"],
            "narrowing_dates": brd["narrowing_dates"],
            "thrust_dates": brd["thrust_dates"],
            "washout_dates": brd["washout_dates"],
        },
        "sectors_v8": {
            "postclose_confirmation": sec["postclose_confirmation"],
        },
    }

    # Strict finite JSON check (rejects NaN / Infinity)
    serialized = json.dumps(v8_slices, ensure_ascii=False, allow_nan=False)
    assert "/Users/" not in serialized
    assert "/home/" not in serialized
    assert "net_liq" not in serialized.lower()

    for label, payload in v8_slices.items():
        for text in _collect_strings(payload):
            low = text.lower()
            for bad in forbidden_words:
                assert bad.lower() not in low, f"Forbidden word {bad!r} in {label}: {text!r}"


def test_v9_market_screen_macro_catalysts_and_timeline_pin_denoising(
    isolated_env,
) -> None:
    """v9: /api/screens/market exposes top 5 72h macro_catalysts & denoised >=21-session pins."""
    client, db_path = isolated_env
    # Seed 6 recent macro news briefs directly into news_briefs (read-only on /market).
    conn = connect(db_path)
    try:
        rows = []
        for idx in range(6):
            pub = (
                (NOW - timedelta(hours=idx + 1))
                .isoformat(timespec="seconds")
                .replace("+00:00", "Z")
            )
            ing = NOW.isoformat(timespec="seconds").replace("+00:00", "Z")
            exp = (NOW + timedelta(days=30)).isoformat(timespec="seconds").replace("+00:00", "Z")
            rows.append(
                {
                    "dedup_hash": f"{idx:064x}",
                    "scope": "macro",
                    "symbol": None,
                    "pillar": "rates",
                    "catalyst_type": "policy",
                    "sentiment": 0,
                    "importance": 2,
                    "title": f"Macro Catalyst #{idx}",
                    "summary": f"Objective summary {idx}",
                    "tags_json": "[]",
                    "source_name": "Federal Reserve",
                    "source_url": None,
                    "published_at": pub,
                    "ingested_at": ing,
                    "expires_at": exp,
                }
            )
        store.upsert_news_briefs(conn, rows)
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    resp = client.get("/api/screens/market")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # Top 5 recent 72h macro catalysts exposed on /market with provenance.
    cats = body["macro_catalysts"]
    assert len(cats) == 5
    assert cats[0]["title"] == "Macro Catalyst #0"
    assert cats[0]["provenance"] == "fact"

    # Octant telemetry includes single_axis_breaches & has_single_axis_breach.
    octant = body["octant_telemetry"]
    assert "single_axis_breaches" in octant
    assert isinstance(octant["has_single_axis_breach"], bool)

    # _denoise_milestone_pins enforces >= 21-session cooldown per kind while preserving onset.
    sample_dates = _nyse_days(80, date(2026, 11, 20))
    idx_map = {d: i for i, d in enumerate(sample_dates)}
    raw_pins = [
        market_screen_mod.NarrativeMilestonePinModel(
            date=sample_dates[i],
            kind="vix_shock",
            label_zh="VIX 恐慌脉冲",
            detail_zh="test",
            tone="neg",
            spx_close=5000.0,
        )
        for i in (5, 10, 20, 26, 30, 50)
    ]
    denoised = market_screen_mod._denoise_milestone_pins(
        raw_pins, idx_map, min_cooldown_sessions=21
    )
    assert [p.date for p in denoised] == [sample_dates[5], sample_dates[26], sample_dates[50]]
