"""Wave 2 backend acceptance tests:
1. Unified 4-pillar Macro Stress Model (`macro_stress.py`) + `/radar` `verdict_slot` chips
   + Event-registry / transition narrative timeline (zero hardcoded `collateral_state_2` spam).
2. Native Daily SPX Scenario Projector (`spx_path.py`) + 5 `tb-3.6` synthetic acceptance tests
   + `GET /api/screens/spx-weekly-priors` + `tb snapshot spx-weekly-priors` CLI.
3. RRG v2 4-week smoothed RS-Momentum verification.
4. Canonical 8-row `cross_asset_matrix` across market/volatility/macro-charts.
5. Mocked offline `backfill_spdr_long_history` (`1999+` 11 SPDR ETFs, zero live network).
"""

from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db
from app.actions import backfill as backfill_act
from app.actions import watchlist as watchlist_act
from app.cli import main as cli_main
from app.data import store
from app.deps import get_now
from app.domain import macro_stress, pillars_production, rrg, spx_path
from app.domain.bars import Bar
from app.main import app as main_app
from app.screens import memo

NOW = datetime(2026, 12, 22, 22, 0, tzinfo=UTC)


def _trading_days(count: int, end_day: date) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < count:
        if spx_path.session_type_for_date(cur) is not None:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _synthetic_spx_bars(
    days: list[str],
    *,
    start_price: float = 5000.0,
    drift: float = 0.0004,
    amp: float = 0.008,
) -> list[Bar]:
    bars: list[Bar] = []
    price = start_price
    for idx, d in enumerate(days):
        wave = math.sin(idx * 0.27) * amp + math.cos(idx * 0.11) * (amp * 0.4)
        nxt = max(100.0, price * math.exp(drift + wave))
        op = price * (1.0 + wave * 0.2)
        hi = max(op, nxt) * (1.0 + abs(wave) * 0.6 + 0.002)
        lo = min(op, nxt) * (1.0 - abs(wave) * 0.6 - 0.002)
        bars.append(Bar(d, round(op, 2), round(hi, 2), round(lo, 2), round(nxt, 2), 1_000_000.0))
        price = nxt
    return bars


def _seed_bars(conn, symbol: str, bars: list[Bar], kind: str = "index") -> None:
    store.ensure_instrument(conn, symbol, kind, symbol)
    store.upsert_bars(conn, symbol, bars, "test", "2026-12-22T22:00:00Z")


# ---------------------------------------------------------------------------
# 1. Unified Macro Stress Model
# ---------------------------------------------------------------------------


def test_macro_stress_causal_expanding_staleness_fallback_and_hysteresis() -> None:
    days = _trading_days(280, date(2026, 12, 22))
    # Steady baseline, sharp multi-pillar shock on days[-3], calm on days[-2] and days[-1].
    spx = [(d, 5000.0 + i * 2.0) for i, d in enumerate(days)]
    spx[-3] = (days[-3], 4200.0)
    vix = [(d, 14.0 + (i % 4) * 0.5) for i, d in enumerate(days)]
    vix[-3] = (days[-3], 42.0)
    vix3m = [(d, 18.0) for d in days]
    vix3m[-3] = (days[-3], 28.0)
    # HY_OAS stale (>10 cal days), BAA10Y fresh -> fallback to BAA10Y.
    hy_stale = [(d, 3.2) for d in days[:-20]]
    baa_fresh = [(d, 1.8 + (i % 3) * 0.05) for i, d in enumerate(days)]
    baa_fresh[-3] = (days[-3], 4.8)
    sofr = [(d, -1.0 + (i % 2) * 0.2) for i, d in enumerate(days)]
    sofr[-3] = (days[-3], 18.0)
    real10y = [(d, 1.5) for d in days]
    us10y = [(d, 4.2) for d in days]
    us2y = [(d, 3.9) for d in days]

    # On shock day: >= 3 stressed pillars -> high.
    snap_shock = macro_stress.evaluate_macro_stress(
        spx=spx[:-2],
        vix=vix[:-2],
        vix3m=vix3m[:-2],
        hy_oas=hy_stale,
        baa10y=baa_fresh[:-2],
        sofr_iorb_5d_bp=sofr[:-2],
        real10y=real10y[:-2],
        us10y=us10y[:-2],
        us2y=us2y[:-2],
        as_of=days[-3],
    )
    assert snap_shock.state == "high"
    assert snap_shock.stressed_pillar_count >= 3
    credit_metric = next(
        m
        for p in snap_shock.pillars
        if p.key == "credit_funding"
        for m in p.metrics
        if m.key == "credit_spread"
    )
    assert credit_metric.source_key == "BAA10Y"

    # 1st calm day after shock -> 2-day hysteresis keeps elevated state!
    snap_calm1 = macro_stress.evaluate_macro_stress(
        spx=spx[:-1],
        vix=vix[:-1],
        vix3m=vix3m[:-1],
        hy_oas=hy_stale,
        baa10y=baa_fresh[:-1],
        sofr_iorb_5d_bp=sofr[:-1],
        real10y=real10y[:-1],
        us10y=us10y[:-1],
        us2y=us2y[:-1],
        as_of=days[-2],
    )
    assert snap_calm1.stressed_pillar_count <= 1
    assert snap_calm1.state == "high"
    assert snap_calm1.hysteresis_active is True
    assert snap_calm1.calm_streak == 1

    # 2nd consecutive calm day -> exits cleanly to normal!
    snap_calm2 = macro_stress.evaluate_macro_stress(
        spx=spx,
        vix=vix,
        vix3m=vix3m,
        hy_oas=hy_stale,
        baa10y=baa_fresh,
        sofr_iorb_5d_bp=sofr,
        real10y=real10y,
        us10y=us10y,
        us2y=us2y,
        as_of=days[-1],
    )
    assert snap_calm2.state == "normal"
    assert snap_calm2.hysteresis_active is False
    assert snap_calm2.calm_streak >= 2

    # Insufficient history (< 60 obs) -> percentile is None.
    raw_v, _obs_d, pct_v, n_obs, stale_v = macro_stress.causal_expanding_percentile(
        vix[:30], days[29], min_obs=60
    )
    assert raw_v is not None and pct_v is None and n_obs == 30 and stale_v is False

    # Lag > 10 cal days -> stale & percentile is None.
    raw_s, _obs_s, pct_s, _n_s, stale_s = macro_stress.causal_expanding_percentile(
        hy_stale, days[-1], min_obs=60, max_lag_days=10
    )
    assert raw_s is not None and pct_s is None and stale_s is True


# ---------------------------------------------------------------------------
# 2. `tb-3.6` Native Daily SPX Scenario Projector (5 mandatory acceptance tests)
# ---------------------------------------------------------------------------


def test_tb36_1_future_tampering_zero_lookahead() -> None:
    days = _trading_days(400, date(2026, 12, 22))
    bars = _synthetic_spx_bars(days)
    vix = [(d, 16.0 + math.sin(i * 0.2) * 3.0) for i, d in enumerate(days)]
    vix9d = [(d, 15.0 + math.sin(i * 0.25) * 3.5) for i, d in enumerate(days)]
    vix3m = [(d, 19.0 + math.cos(i * 0.15) * 2.0) for i, d in enumerate(days)]
    cutoff = days[360]

    fc_base = spx_path.project_spx_path(
        bars[:361],
        vix_series=vix[:361],
        vix9d_series=vix9d[:361],
        vix3m_series=vix3m[:361],
        horizon_days=5,
        scorecard_days=252,
        as_of=cutoff,
    )
    # Tamper violently with future bars and IV strictly after cutoff.
    tampered_bars = list(bars[:361]) + [
        Bar(b.date, b.open * 3.0, b.high * 3.5, b.low * 2.0, b.close * 3.0, 9_999_999.0)
        for b in bars[361:]
    ]
    tampered_vix = list(vix[:361]) + [(d, 85.0) for d, _ in vix[361:]]
    tampered_vix9d = list(vix9d[:361]) + [(d, 95.0) for d, _ in vix9d[361:]]
    tampered_vix3m = list(vix3m[:361]) + [(d, 50.0) for d, _ in vix3m[361:]]

    fc_tampered = spx_path.project_spx_path(
        tampered_bars,
        vix_series=tampered_vix,
        vix9d_series=tampered_vix9d,
        vix3m_series=tampered_vix3m,
        horizon_days=5,
        scorecard_days=252,
        as_of=cutoff,
    )
    assert fc_tampered == fc_base


def test_tb36_2_dec23_pce_bump_dec24_early_close_and_skip_dec25() -> None:
    days = _trading_days(380, date(2026, 12, 22))
    bars = _synthetic_spx_bars(days)
    vix = [(d, 17.0) for d in days]
    vix3m = [(d, 20.0) for d in days]
    fc = spx_path.project_spx_path(
        bars,
        vix_series=vix,
        vix3m_series=vix3m,
        horizon_days=5,
        scorecard_days=120,
        as_of="2026-12-22",
    )
    by_date = {d.date: d for d in fc.days}
    assert "2026-12-25" not in by_date
    assert "2026-12-23" in by_date and "PCE" in by_date["2026-12-23"].events
    assert 1.10 <= by_date["2026-12-23"].variance_mult <= 1.85
    assert "2026-12-24" in by_date
    assert by_date["2026-12-24"].session_type == "early_1300"
    assert by_date["2026-12-24"].events == ()
    assert by_date["2026-12-24"].variance_mult == pytest.approx(0.65, abs=1e-4)

    # Also ensure an event on an early_1300 day never drops below 1.0x.
    mult_ev, src_ev = spx_path._day_multiplier(("FOMC",), "early_1300", {})
    assert mult_ev >= 1.0 and "early_close_protected" in src_ev


def test_tb36_3_backwardation_zero_vrp_shrinkage_and_vix9d() -> None:
    days = _trading_days(380, date(2026, 12, 22))
    bars = _synthetic_spx_bars(days)
    vix9d = [(d, 36.0) for d in days]
    vix = [(d, 28.0) for d in days]
    vix3m = [(d, 22.0) for d in days]
    fc = spx_path.project_spx_path(
        bars,
        vix_series=vix,
        vix9d_series=vix9d,
        vix3m_series=vix3m,
        horizon_days=5,
        scorecard_days=252,
    )
    assert fc.vol_term_state == "backwardation"
    assert fc.vrp_shrinkage_factor == 1.0
    assert fc.iv_source == "0.75*VIX9D+0.25*VIX"
    assert fc.iv_annual_pct == pytest.approx(0.75 * 36.0 + 0.25 * 28.0, abs=0.05)


def test_tb36_4_branch_probs_sum_one_and_brier_bounds() -> None:
    days = _trading_days(400, date(2026, 12, 22))
    bars = _synthetic_spx_bars(days)
    vix = [(d, 16.0) for d in days]
    vix3m = [(d, 19.0) for d in days]
    fc = spx_path.project_spx_path(
        bars,
        vix_series=vix,
        vix3m_series=vix3m,
        horizon_days=5,
        scorecard_days=252,
    )
    prob_sum = fc.branch_probs.bear + fc.branch_probs.range + fc.branch_probs.bull
    assert prob_sum == pytest.approx(1.0, abs=1e-6)
    assert fc.scorecard.n_origins > 0
    assert fc.scorecard.brier_score is not None
    assert 0.0 <= fc.scorecard.brier_score <= 2.0
    assert fc.contains_personal_positions is False
    assert fc.is_sr_wall is False


# ---------------------------------------------------------------------------
# 3. API, CLI, Verdict Slot, Narrative Timeline, Cross-Asset Matrix & RRG v2
# ---------------------------------------------------------------------------


def test_tb36_5_api_422_cli_radar_market_volatility_and_cross_asset_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_file = tmp_path / "wave2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW

    days = _trading_days(380, date(2026, 12, 22))
    spx_bars = _synthetic_spx_bars(days)
    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        _seed_bars(conn, "SPX", spx_bars, kind="index")
        _seed_bars(
            conn,
            "SPY",
            [
                Bar(b.date, b.open / 10, b.high / 10, b.low / 10, b.close / 10, b.volume)
                for b in spx_bars
            ],
            kind="etf",
        )
        for idx_s, sym in enumerate(("QQQ", "IWM", "EFA", "TLT", "GLD", "DBC", "UUP")):
            _seed_bars(
                conn,
                sym,
                _synthetic_spx_bars(
                    days, start_price=100.0 + idx_s * 15.0, drift=0.0002 * (idx_s - 2)
                ),
                kind="etf",
            )
        store.upsert_series(conn, "CBOE_VIX", [(d, 16.5) for d in days], "cboe", "t")
        store.upsert_series(conn, "CBOE_VIX9D", [(d, 15.2) for d in days], "cboe", "t")
        store.upsert_series(conn, "CBOE_VIX3M", [(d, 19.2) for d in days], "cboe", "t")
        store.upsert_series(conn, "HY_OAS", [(d, 3.1) for d in days], "fred", "t")
        store.upsert_series(conn, "US2Y", [(d, 3.8) for d in days], "fred", "t")
        store.upsert_series(conn, "REAL10Y", [(d, 1.7) for d in days], "fred", "t")
        _seed_bars(conn, "US10Y", [Bar(d, 4.2, 4.2, 4.2, 4.2, None) for d in days], kind="rate")
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            # 1) SPX weekly priors happy path + strict 422 checks
            r_ok = client.get("/api/screens/spx-weekly-priors?horizon_days=5&scorecard_days=252")
            assert r_ok.status_code == 200, r_ok.text
            p_body = r_ok.json()
            assert p_body["schema_version"] == "tb.spx_weekly_priors/1"
            assert p_body["model_version"] == "spx-path-v1"
            assert p_body["contains_personal_positions"] is False
            assert p_body["is_sr_wall"] is False
            assert len(p_body["days"]) == 5

            for bad_qs in (
                "horizon_days=2",
                "horizon_days=11",
                "scorecard_days=10",
                "scorecard_days=600",
                "portfolio=1",
                "spx_7600=true",
                "unknown_param=xyz",
            ):
                r_bad = client.get(f"/api/screens/spx-weekly-priors?{bad_qs}")
                assert r_bad.status_code == 422, (
                    f"Expected 422 for {bad_qs}, got {r_bad.status_code}"
                )

            # 2) /api/screens/market: macro_stress + cross_asset_matrix + zero spam pins
            r_mkt = client.get("/api/screens/market")
            assert r_mkt.status_code == 200, r_mkt.text
            m_body = r_mkt.json()
            assert m_body["macro_stress"]["version"] == "v1"
            assert len(m_body["macro_stress"]["pillars"]) == 4
            assert len(m_body["cross_asset_matrix"]["rows"]) == 8
            assert m_body["cross_asset_matrix"]["rows"][0]["symbol"] == "SPY"
            assert m_body["cross_asset_matrix"]["rows"][-1]["symbol"] == "UUP"
            assert all(
                pin["kind"] != "collateral_state_2"
                for pin in m_body["narrative_timeline"]["milestone_pins"]
            )

            # 3) /api/screens/volatility: cross_asset_matrix + compact spx_path summary
            r_vol = client.get("/api/screens/volatility")
            assert r_vol.status_code == 200, r_vol.text
            v_body = r_vol.json()
            assert len(v_body["cross_asset_matrix"]["rows"]) == 8
            assert v_body["spx_path"]["model_version"] == "spx-path-v1"
            assert v_body["spx_path"]["is_sr_wall"] is False

            # 4) /api/screens/radar: clean 6-chip verdict_slot (descriptive omits p1_haircut)
            r_rad = client.get("/api/screens/radar")
            assert r_rad.status_code == 200, r_rad.text
            rad_body = r_rad.json()
            chip_keys = [c["key"] for c in rad_body["verdict_slot"]["chips"]]
            assert chip_keys == [
                "state",
                "spx",
                "macro_stress",
                "vol_term",
                "opex",
                "fed_12m",
            ]
            assert "候选未晋升" not in rad_body["verdict_slot"]["line"]
            for chip in rad_body["verdict_slot"]["chips"][1:]:
                assert chip["tone"] == "neutral"
            assert rad_body["spx_path"]["model_version"] == "spx-path-v1"

            # 5) /api/screens/macro-charts: additive cross_asset_matrix
            r_mc = client.get("/api/screens/macro-charts?range=1Y")
            assert r_mc.status_code == 200, r_mc.text
            assert len(r_mc.json()["cross_asset_matrix"]["rows"]) == 8

        # 6) CLI `tb snapshot spx-weekly-priors` (JSON + MD) and `tb schema spx-weekly-priors`
        assert cli_main(["snapshot", "spx-weekly-priors", "--horizon-days", "5"], now=NOW) == 0
        cli_out, cli_err = capsys.readouterr()
        assert cli_err == ""
        cli_doc = json.loads(cli_out)
        assert cli_doc["schema_version"] == "tb.spx_weekly_priors/1"
        assert cli_doc["data"]["model_version"] == "spx-path-v1"

        assert cli_main(["snapshot", "spx-weekly-priors", "--format", "md"], now=NOW) == 0
        md_out = capsys.readouterr().out
        assert "spx-path-v1" in md_out and "is_sr_wall=False" in md_out

        assert cli_main(["schema", "spx-weekly-priors"], now=NOW) == 0
        sch_doc = json.loads(capsys.readouterr().out)
        assert sch_doc["x-schema-version"] == "tb.spx_weekly_priors/1"
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()


def test_rrg_v2_uses_4_week_smoothed_momentum() -> None:
    assert rrg.RRG_VERSION == "v2"
    weekly = [(f"2025-W{i:02d}", 100.0 * (1.015**i)) for i in range(40)]
    bench = [(f"2025-W{i:02d}", 100.0) for i in range(40)]
    pts = rrg.rrg(weekly, bench)
    assert len(pts) == 40 - (rrg.WINDOW + rrg.MOMENTUM_LOOKBACK - 1)
    assert pts[-1].ratio > 100.0
    assert pts[-1].momentum > 100.0
    # Verify exact 4-week smoothed RS-Momentum ratio.
    prev4_mean = sum(p.ratio for p in pts[-5:-1]) / 4.0
    assert pts[-1].momentum == pytest.approx(pts[-1].ratio / prev4_mean * 100.0, abs=1e-9)


def test_backfill_spdr_long_history_offline_mocked(tmp_path: Path) -> None:
    assert len(backfill_act.SPDR_LONG_BAR_SYMBOLS) == 11
    assert set(backfill_act.SPDR_LONG_BAR_SYMBOLS) == {
        "XLK",
        "XLF",
        "XLV",
        "XLI",
        "XLY",
        "XLP",
        "XLE",
        "XLU",
        "XLB",
        "XLRE",
        "XLC",
    }
    db_file = tmp_path / "spdr_bf.sqlite"
    conn = db.connect(db_file)
    try:
        existing_days = [f"2010-01-{d:02d}" for d in (4, 5, 6, 7, 8)]
        _seed_bars(
            conn,
            "XLK",
            [Bar(d, 22.0, 22.5, 21.8, 22.0, 1000.0) for d in existing_days],
            kind="etf",
        )
        conn.commit()

        payload = [
            {"date": d, "open": 20.0, "high": 20.5, "low": 19.5, "close": 20.0, "volume": 500.0}
            for d in ("1999-01-04", "1999-01-05")
        ] + [
            {"date": d, "open": 22.0, "high": 22.5, "low": 21.8, "close": 22.0, "volume": 1000.0}
            for d in existing_days
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=payload)

        with httpx.Client(
            base_url="https://financialmodelingprep.com/stable",
            transport=httpx.MockTransport(handler),
        ) as client:
            results = backfill_act.backfill_spdr_long_history(
                conn,
                NOW,
                client,
                symbols=["XLK"],
            )
        assert len(results) == 1
        assert results[0].status == "updated"
        assert results[0].new_bars == 2
        stored = store.get_bars(conn, "XLK")
        assert stored[0].date == "1999-01-04"
        assert stored[-1].date == "2010-01-08"
    finally:
        conn.close()


def test_freshest_vix_precedence_across_market_pillars_and_radar(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "freshest_vix.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    main_app.dependency_overrides[get_now] = lambda: NOW
    memo.clear()

    days = _trading_days(280, date(2026, 12, 22))
    conn = db.connect(db_file)
    try:
        _seed_bars(conn, "SPX", _synthetic_spx_bars(days, start_price=5000.0), kind="index")
        _seed_bars(conn, "SPY", _synthetic_spx_bars(days, start_price=500.0), kind="etf")
        _seed_bars(conn, "QQQ", _synthetic_spx_bars(days, start_price=420.0), kind="etf")
        # Stale VIX bar stops 20 trading days early at 42.0; CBOE_VIX is fresh at 15.5.
        _seed_bars(
            conn,
            "VIX",
            [Bar(d, 42.0, 42.5, 41.5, 42.0, 0.0) for d in days[:-20]],
            kind="index",
        )
        store.upsert_series(conn, "CBOE_VIX", [(d, 15.5) for d in days], "cboe", "t")
        store.upsert_series(conn, "CBOE_VIX3M", [(d, 19.0) for d in days], "cboe", "t")
        store.upsert_series(conn, "HY_OAS", [(d, 3.0) for d in days], "fred", "t")
        store.upsert_series(conn, "BAA10Y", [(d, 1.9) for d in days], "fred", "t")
        store.upsert_series(conn, "US2Y", [(d, 3.9) for d in days], "fred", "t")
        store.upsert_series(conn, "REAL10Y", [(d, 1.6) for d in days], "fred", "t")
        _seed_bars(conn, "US10Y", [Bar(d, 4.1, 4.1, 4.1, 4.1, 0.0) for d in days], kind="rate")
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            r_mkt = client.get("/api/screens/market")
            assert r_mkt.status_code == 200, r_mkt.text
            mkt = r_mkt.json()
            vix_reading = next(
                card for grp in mkt["groups"] for card in grp["cards"] if card["key"] == "VIX"
            )
            assert vix_reading["value"] == pytest.approx(15.5, abs=1e-4)
            assert vix_reading["as_of"] == days[-1]
            mkt_vix_metric = next(
                m
                for p in mkt["macro_stress"]["pillars"]
                if p["key"] == "vol_tail"
                for m in p["metrics"]
                if m["key"] == "vix_level"
            )
            assert mkt_vix_metric["raw_value"] == pytest.approx(15.5, abs=1e-4)

            r_ps = client.get("/api/screens/production-signals")
            assert r_ps.status_code == 200, r_ps.text
            p1 = r_ps.json()["p1_tail_overlay"]
            assert p1["available_pillar_count"] == 4
            assert p1["state"] == "normal"

            r_rad = client.get("/api/screens/radar")
            assert r_rad.status_code == 200, r_rad.text
            rad = r_rad.json()
            assert rad["collateral_state"]["vix_level"] == pytest.approx(15.5, abs=1e-4)
            assert rad["vol_term_hysteresis"]["ratio"] == pytest.approx(15.5 / 19.0, abs=1e-3)
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()


def test_hy_oas_warmup_falls_back_to_baa10y() -> None:
    days = _trading_days(220, date(2026, 12, 22))
    spx = [(d, 5000.0 + i) for i, d in enumerate(days)]
    vix = [(d, 15.0) for d in days]
    vix3m = [(d, 18.0) for d in days]
    # HY_OAS fresh with only 30 observations (<60 warmup); BAA10Y warmed up with 220 observations.
    hy_warmup = [(d, 3.2 + (i % 3) * 0.05) for i, d in enumerate(days[-30:])]
    baa_full = [(d, 1.8 + (i % 5) * 0.05) for i, d in enumerate(days)]
    sofr = [(d, -1.0) for d in days]
    real10y = [(d, 1.5) for d in days]
    us10y = [(d, 4.1) for d in days]
    us2y = [(d, 3.8) for d in days]

    snap = macro_stress.evaluate_macro_stress(
        spx=spx,
        vix=vix,
        vix3m=vix3m,
        hy_oas=hy_warmup,
        baa10y=baa_full,
        sofr_iorb_5d_bp=sofr,
        real10y=real10y,
        us10y=us10y,
        us2y=us2y,
        as_of=days[-1],
    )
    credit_m = next(
        m
        for p in snap.pillars
        if p.key == "credit_funding"
        for m in p.metrics
        if m.key == "credit_spread"
    )
    assert credit_m.source_key == "BAA10Y"
    assert credit_m.percentile is not None

    p1 = pillars_production.compute_p1_tail_overlay(
        spx=spx,
        vix=vix,
        vix3m=vix3m,
        hy_oas=hy_warmup,
        baa10y=baa_full,
        sofr_iorb_5d_bp=sofr,
        real10y=real10y,
        us10y=us10y,
        us2y=us2y,
        as_of=days[-1],
    )
    assert p1.credit_source_active == "BAA10Y"
