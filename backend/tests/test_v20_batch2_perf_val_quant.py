"""Regression tests for TradingBoard Batch 2 backend fixes (`#139`).

Covers:
1. `/api/screens/radar` `cockpit_scalars` bundle + safe payload deduplication
   (`macro_stress.transitions == []` on `/radar`, blank duplicate arrays on `warning_events`).
2. `val_lite._compute_red_flags`: loss-making companies never trigger `margin_peak`.
3. `QuickFact.valuation_band.percentile_5y` clamped `[0, 100]` and `QuickFact.reverse_dcf`
   `expectation_gap_pp` + 2dp `rev_cagr_3y_pct` alignment with `val_lite.priced_in_gap_pct`.
4. `GET /api/strategies/trials`: aggregates families & `oos_peek_count` across ALL
   `SUPPORTED_STRATEGY_PROTOCOL_VERSIONS` (incl. `v1.0`) + peer families sharing `spec_hash`.
5. `PUT /api/strategies/combine/preset`: rejects unpromoted/`dev_only` combinations with HTTP 422.
6. `GET /api/strategies/combine`: exposes `risky_exposure` & `defensive_bond_weight`.
7. `events`: disjoint `waiting_oos_pool` vs `watch_pool`, and `episode_horizons_oos` primary
   horizon `primary_excess_pp` alignment with `oos_snapshot.mean_excess_pp`.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.actions import watchlist as watchlist_act
from app.data import store
from app.deps import get_now
from app.domain import events as ev
from app.domain import strategy_spec as sp
from app.domain import val_lite as vl
from app.domain import valuation as v
from app.domain import verify_core
from app.main import app as main_app
from app.screens import _events_views, memo
from app.screens import valuation as valuation_screen
from app.screens._strategies_models import spec_to_full_dict
from tests.test_v17_wave4_backend import (
    _make_bars,
    _make_quarterly_fundamentals,
    _seed_edgar_stock,
    _trading_days,
)

NOW = datetime(2026, 12, 16, 21, 0, tzinfo=UTC)
AGENT_TOKEN = "b2-agent-token"
HUMAN_TOKEN = "b2-human-token"


def _simple_strategy_spec(symbol: str, *, sma_window: int = 20, defensive: str | None = None):
    exec_cfg: dict[str, object] = {"fill_convention": "next_open", "cash_yield": "none"}
    schema_ver = "strategy/1"
    if defensive is not None:
        exec_cfg["defensive_asset"] = defensive
        schema_ver = "strategy/3"
    else:
        pass
    return {
        "schema_version": schema_ver,
        "name": f"B2 {symbol} SMA{sma_window}",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "price_return_only",
        "universe": {"symbols": [symbol]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": symbol,
                "window": sma_window,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "sizing": {"mode": "single_asset"},
        "stops": {"mode": "none"},
        "execution": exec_cfg,
    }


def _insert_strategy_trial_row(
    conn: sqlite3.Connection,
    *,
    created_at: str,
    protocol_version: str,
    spec_obj: sp.StrategySpec,
    mode: str,
    p_value: float | None,
    is_first_for_hash: int,
    dev_pass: int | None,
    fdr_pass: int | None,
    oos_pass: int | None,
    oos_peek_count: int,
    verdict: str,
    hypothesis_family_override: str | None = None,
) -> int:
    sh = spec_obj.spec_hash()
    spec_json = json.dumps(spec_to_full_dict(spec_obj))
    fam = (
        hypothesis_family_override
        if hypothesis_family_override is not None
        else store._derive_expected_family_from_resolved_refs(
            spec_obj, [], protocol_version=protocol_version
        )
    )
    embargo = sp.effective_embargo_sessions_for_protocol(spec_obj, protocol_version)
    if hypothesis_family_override is None and protocol_version in sp.ACTIVE_WRITE_PROTOCOL_VERSIONS:
        lineage_obj = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=spec_json,
            hypothesis_family=fam,
            protocol_version=protocol_version,
            spec_hash=sh,
            is_new_first_for_hash=(is_first_for_hash == 1),
            oos_start=verify_core.FINAL_OOS_START,
            oos_scored_start=None,
        )
    else:
        consumed_peek = mode == "promote_check" and dev_pass == 1 and fdr_pass == 1
        prior_peeks = max(0, oos_peek_count - (1 if consumed_peek else 0))
        lineage_obj = {
            "event_trials_watermark_id": 0,
            "refs": [],
            "event_families": [],
            "embargo_sessions": embargo,
            "strategy_family_trials_incl": 1,
            "strategy_family_peeks_before": prior_peeks,
            "n_trials_lineage": 1,
            "lineage_peeks_before": prior_peeks,
            **({"oos_scored_start": verify_core.FINAL_OOS_START} if consumed_peek else {}),
        }
    oos_end = "2026-12-16" if mode == "promote_check" else None
    rep_obj = {
        "engine_version": sp.STRATEGY_VERSION,
        "protocol_version": protocol_version,
        "spec_hash": sh,
        "hypothesis_family": fam,
        "objective_enum": spec_obj.objective_enum,
        "mode": mode,
        "data_fingerprint": "fp-b2",
        "data_tier": "tradeable_etf",
        "survivorship_unverified": False,
        "dev_start": "2015-01-02",
        "dev_end": "2022-11-30",
        "oos_start": verify_core.FINAL_OOS_START,
        "oos_end": oos_end,
        "n_sessions_dev": 1900,
        "n_sessions_oos": 1000 if mode == "promote_check" else 0,
        "embargo_sessions": embargo,
        "dev_pass": bool(dev_pass) if dev_pass is not None else None,
        "fdr_pass": bool(fdr_pass) if fdr_pass is not None else None,
        "oos_pass": bool(oos_pass) if oos_pass is not None else None,
        "oos_peek_count": oos_peek_count,
        "verdict": verdict,
        "evidence_grade": "B" if verdict == "promotable" else None,
    }
    row = store.insert_strategy_trial(
        conn,
        fields={
            "created_at": created_at,
            "engine_version": sp.STRATEGY_VERSION,
            "protocol_version": protocol_version,
            "spec_hash": sh,
            "spec_json": spec_json,
            "hypothesis_family": fam,
            "objective_enum": spec_obj.objective_enum,
            "mode": mode,
            "actor": "human",
            "actor_id": "tester",
            "strategy_id": None,
            "data_fingerprint": "fp-b2",
            "data_tier": "tradeable_etf",
            "survivorship_unverified": 0,
            "dev_start": "2015-01-02",
            "dev_end": "2022-11-30",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": oos_end,
            "n_sessions_dev": 1900,
            "n_sessions_oos": 1000 if mode == "promote_check" else None,
            "stat_obs": 0.45,
            "p_value": p_value,
            "n_perm": 2000,
            "perm_seed": "b2-seed",
            "is_first_for_hash": is_first_for_hash,
            "fdr_m": 1 if mode == "promote_check" else None,
            "fdr_threshold": 0.1 if mode == "promote_check" else None,
            "fdr_pass": fdr_pass,
            "dev_pass": dev_pass,
            "oos_pass": oos_pass,
            "oos_peek_count": oos_peek_count,
            "verdict": verdict,
            "evidence_grade": "B" if verdict == "promotable" else None,
            "lineage_json": json.dumps(lineage_obj),
            "python_version": "3.12.0",
            "report_json": json.dumps(rep_obj),
        },
    )
    return int(row["id"])


# ---------------------------------------------------------------------------
# 1. Valuation: margin_peak guard, clamped percentile_5y, reverse DCF gap parity
# ---------------------------------------------------------------------------


def test_val_lite_loss_making_never_flags_margin_peak() -> None:
    days = _trading_days(1300)
    bars = _make_bars(days, [25.0] * len(days))

    # Loss-making company improving from -120% to -20% margins -> P90 rank, MUST NOT flag peak!
    f_improving_loss = _make_quarterly_fundamentals(
        num_quarters=20,
        nm_fn=lambda i: -0.20 if i >= 16 else -1.20,
        om_fn=lambda i: -0.15 if i >= 16 else -1.10,
        cfo_mult=-0.5,
        capex_abs=1.0,
        cash=500.0,
        total_debt=0.0,
    )
    r_loss = vl.compute_val_lite(bars=bars, fundamentals=f_improving_loss, as_of=days[-1])
    assert r_loss.margin_cycle_pct_5y is not None and r_loss.margin_cycle_pct_5y >= 80.0
    assert r_loss.op_margin_pct_5y is not None and r_loss.op_margin_pct_5y >= 80.0
    assert all(fl.code != "margin_peak" for fl in r_loss.red_flags)

    # Mixed case: positive TTM operating margin at P90, negative TTM net margin at P90.
    f_mixed = _make_quarterly_fundamentals(
        num_quarters=20,
        nm_fn=lambda i: -0.05 if i >= 16 else -0.50,
        om_fn=lambda i: 0.12 if i >= 16 else -0.20,
        cfo_mult=0.8,
        capex_abs=1.0,
        cash=500.0,
        total_debt=0.0,
    )
    r_mixed = vl.compute_val_lite(bars=bars, fundamentals=f_mixed, as_of=days[-1])
    peak_flags = [fl for fl in r_mixed.red_flags if fl.code == "margin_peak"]
    assert len(peak_flags) == 1
    assert "营业利润率" in peak_flags[0].detail
    assert "净利率" not in peak_flags[0].detail

    # Positive TTM margins at P90 MUST still trigger margin_peak.
    f_pos_peak = _make_quarterly_fundamentals(
        num_quarters=20,
        nm_fn=lambda i: 0.30 if i >= 16 else 0.10,
        om_fn=lambda i: 0.35 if i >= 16 else 0.12,
    )
    r_pos = vl.compute_val_lite(bars=bars, fundamentals=f_pos_peak, as_of=days[-1])
    assert any(fl.code == "margin_peak" for fl in r_pos.red_flags)


def test_quick_fact_clamped_percentile_and_reverse_dcf_gap_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    days = _trading_days(1350)
    # Growing revenue -> exact fractional 3Y CAGR where 1dp vs 2dp subtraction can drift.
    closes = [100.0 + i * 0.01 for i in range(len(days))]
    # Drop final price sharply so band_position_pct < 0 (below P20).
    closes[-1] = 28.0
    bars = _make_bars(days, closes)
    fundamentals = _make_quarterly_fundamentals(
        num_quarters=20,
        rev_fn=lambda i: 100.0 * (1.0325**i),
        nm_fn=lambda _i: 0.22,
        om_fn=lambda _i: 0.26,
        cfo_mult=1.2,
        capex_abs=1.0,
        cash=50.0,
        total_debt=10.0,
        shares=20.0,
    )

    # At US10Y = 5.0%, val_lite discount rate = clamp(5.0 + 5.0, 8.0, 12.0) = 10.0%
    # which equals valuation.REVERSE_DCF_BASE_DISCOUNT_RATE (10.0%).
    vl_res = vl.compute_val_lite(
        bars=bars,
        fundamentals=fundamentals,
        as_of=days[-1],
        us10y_pct=5.0,
    )
    facts = v.analyze_symbol(
        symbol="SYN_GAP",
        name="Synthetic Gap",
        bars=bars,
        fundamentals=fundamentals,
        risk_free=5.0,
        as_of=days[-1],
    )
    if (
        vl_res.priced_in_gap_pct is not None
        and facts.reverse_dcf_range.expectation_gap_pp is not None
    ):
        assert vl_res.priced_in_gap_pct == facts.reverse_dcf_range.expectation_gap_pp
    else:
        pass

    db_file = tmp_path / "qf_b2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW
    stamp = NOW.isoformat(timespec="seconds")
    conn = db.connect(db_file)
    try:
        store.upsert_instrument(conn, "US10Y", "rate", "US10Y")
        store.upsert_bars(conn, "US10Y", _make_bars(days, [5.0] * len(days)), "yahoo", stamp)
        store.upsert_instrument(conn, "STK_GAP", "stock", "Gap Stock")
        store.upsert_bars(conn, "STK_GAP", bars, "yahoo", stamp)
        _seed_edgar_stock(conn, "STK_GAP")
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        qf = valuation_screen.build_quick_fact(db.connect(db_file, readonly=True), NOW, "STK_GAP")
        assert qf.valuation_band is not None
        assert qf.valuation_band.percentile_5y is not None
        assert 0.0 <= qf.valuation_band.percentile_5y <= 100.0
        assert qf.reverse_dcf is not None
        if qf.reverse_dcf.expectation_gap_pp is not None:
            assert qf.reverse_dcf.implied_growth_pct is not None
            assert qf.reverse_dcf.rev_cagr_3y_pct is not None
            assert qf.reverse_dcf.expectation_gap_pp == pytest.approx(
                round(qf.reverse_dcf.implied_growth_pct - qf.reverse_dcf.rev_cagr_3y_pct, 2)
            )
        else:
            pass
    finally:
        main_app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 2. /api/screens/radar cockpit_scalars + safe payload deduplication
# ---------------------------------------------------------------------------


def test_radar_cockpit_scalars_and_payload_dedup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "radar_b2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW
    days = _trading_days(320)
    stamp = NOW.isoformat(timespec="seconds")

    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        for sym, kind, base in (
            ("SPY", "etf", 500.0),
            ("QQQ", "etf", 430.0),
            ("IWM", "etf", 210.0),
            ("XLK", "etf", 220.0),
            ("XLF", "etf", 45.0),
            ("SPX", "index", 5000.0),
            ("DXY", "fx", 104.0),
            ("GLD", "etf", 210.0),
            ("USDJPY", "fx", 152.0),
            ("US10Y", "rate", 4.25),
            ("VIX", "index", 16.0),
        ):
            store.upsert_instrument(conn, sym, kind, f"{sym} Label")
            vals = [base * (1.0 + 0.0005 * i) for i in range(len(days))]
            store.upsert_bars(conn, sym, _make_bars(days, vals), "yahoo", stamp)
        store.upsert_series(
            conn, "OPT_VOL_CALL_SPY", [(d, 1_000_000.0) for d in days[-40:]], "cboe", stamp
        )
        store.upsert_series(
            conn, "OPT_VOL_PUT_SPY", [(d, 1_100_000.0) for d in days[-40:]], "cboe", stamp
        )
        store.upsert_series(conn, "OPT_VOL_PCR_SPY", [(d, 1.10) for d in days[-40:]], "cboe", stamp)
        store.upsert_series(
            conn, "OPT_VOL_CALL_QQQ", [(d, 800_000.0) for d in days[-40:]], "cboe", stamp
        )
        store.upsert_series(
            conn, "OPT_VOL_PUT_QQQ", [(d, 720_000.0) for d in days[-40:]], "cboe", stamp
        )
        store.upsert_series(conn, "OPT_VOL_PCR_QQQ", [(d, 0.90) for d in days[-40:]], "cboe", stamp)
        store.upsert_series(
            conn, "OPT_VOL_CALL_IWM", [(d, 400_000.0) for d in days[-40:]], "cboe", stamp
        )
        store.upsert_series(
            conn, "OPT_VOL_PUT_IWM", [(d, 520_000.0) for d in days[-40:]], "cboe", stamp
        )
        store.upsert_series(conn, "OPT_VOL_PCR_IWM", [(d, 1.30) for d in days[-40:]], "cboe", stamp)
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            r_rad = client.get("/api/screens/radar")
            assert r_rad.status_code == 200, r_rad.text
            body = r_rad.json()
            cs = body["cockpit_scalars"]
            assert cs is not None
            assert [it["key"] for it in cs["fx_gold"]] == ["dxy", "gold", "usdjpy"]
            assert cs["fx_gold"][0]["value"] is not None
            assert cs["fx_gold"][1]["symbol"] in ("GOLD", "GLD")
            assert cs["fx_gold"][2]["value"] is not None
            assert cs["postclose_confirmation"] is not None
            assert cs["breadth_summary"] is not None
            assert cs["rotation_counts"] is not None
            assert [r["symbol"] for r in cs["volume_pcr"]] == ["SPY", "QQQ", "IWM"]
            assert cs["opex_summary"] is not None
            tile_syms = {t["symbol"] for t in cs["sector_tiles"]}
            assert {"XLK", "XLF"} <= tile_syms
            assert cs["production_brief"] is not None
            assert "p1_state" in cs["production_brief"]
            assert "effective_equity_budget" in cs["production_brief"]

            if body["macro_stress"] is not None:
                assert body["macro_stress"]["transitions"] == []
            else:
                pass
            for we in body["warning_events"]:
                assert we["price_trace"] == []
                assert we["price_series"]["dates"] == []
                assert we["episode_forward_paths"] == []
    finally:
        main_app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 3. Quant Lab: v1.0 family aggregation + peer peeks + combine defensive bonds
# ---------------------------------------------------------------------------


def test_strategy_trials_aggregates_v10_families_and_peer_peeks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "strat_v10_b2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW
    conn = db.connect(db_file)
    try:
        spec_v10 = sp.parse_strategy_spec(_simple_strategy_spec("SPY", sma_window=30))
        raw_v12 = _simple_strategy_spec("QQQ", sma_window=30)
        raw_v12["objective_enum"] = "drawdown"
        spec_v12 = sp.parse_strategy_spec(raw_v12)
        v10_fam = store._derive_expected_family_from_resolved_refs(
            spec_v10, [], protocol_version="strategy-proto-v1.0"
        )
        v12_fam = store._derive_expected_family_from_resolved_refs(
            spec_v12, [], protocol_version=sp.STRATEGY_PROTOCOL_VERSION
        )
        # Legacy v1.0 family with 1 consumed OOS peek
        _insert_strategy_trial_row(
            conn,
            created_at="2026-12-01T10:00:00+00:00",
            protocol_version="strategy-proto-v1.0",
            spec_obj=spec_v10,
            mode="explore",
            p_value=0.02,
            is_first_for_hash=1,
            dev_pass=1,
            fdr_pass=None,
            oos_pass=None,
            oos_peek_count=0,
            verdict="pass_dev",
        )
        _insert_strategy_trial_row(
            conn,
            created_at="2026-12-02T10:00:00+00:00",
            protocol_version="strategy-proto-v1.0",
            spec_obj=spec_v10,
            mode="promote_check",
            p_value=0.02,
            is_first_for_hash=0,
            dev_pass=1,
            fdr_pass=1,
            oos_pass=0,
            oos_peek_count=1,
            verdict="fail_oos",
        )
        # Separate v1.2 family with 0 own peeks so both families must appear in families[].
        _insert_strategy_trial_row(
            conn,
            created_at="2026-12-03T10:00:00+00:00",
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_obj=spec_v12,
            mode="explore",
            p_value=0.03,
            is_first_for_hash=1,
            dev_pass=1,
            fdr_pass=None,
            oos_pass=None,
            oos_peek_count=0,
            verdict="pass_dev",
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            r_all = client.get("/api/strategies/trials")
            assert r_all.status_code == 200, r_all.text
            body = r_all.json()
            assert body["chain_valid"] is True, body["chain_errors"]
            fams_by_name = {f["hypothesis_family"]: f for f in body["families"]}
            assert v10_fam in fams_by_name
            assert v12_fam in fams_by_name
            assert fams_by_name[v10_fam]["oos_peek_count"] == 1
            assert fams_by_name[v12_fam]["oos_peek_count"] == 0
    finally:
        main_app.dependency_overrides.clear()

    # Unit check peer-family rename sharing the same spec_hash propagates OOS peek count.
    from app.screens._strategies_hydration import _safe_all_protocol_strategy_families

    db_peer = tmp_path / "strat_peer_b2.sqlite"
    c_peer = db.connect(db_peer)
    try:
        s_peer = sp.parse_strategy_spec(_simple_strategy_spec("SPY", sma_window=40))
        _insert_strategy_trial_row(
            c_peer,
            created_at="2026-12-01T10:00:00+00:00",
            protocol_version="strategy-proto-v1.0",
            spec_obj=s_peer,
            hypothesis_family_override="legacy_peer_a",
            mode="promote_check",
            p_value=0.02,
            is_first_for_hash=1,
            dev_pass=1,
            fdr_pass=1,
            oos_pass=0,
            oos_peek_count=1,
            verdict="fail_oos",
        )
        _insert_strategy_trial_row(
            c_peer,
            created_at="2026-12-02T10:00:00+00:00",
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_obj=s_peer,
            hypothesis_family_override="renamed_peer_b",
            mode="explore",
            p_value=0.03,
            is_first_for_hash=1,
            dev_pass=1,
            fdr_pass=None,
            oos_pass=None,
            oos_peek_count=0,
            verdict="pass_dev",
        )
        c_peer.commit()
        _, peer_fams = _safe_all_protocol_strategy_families(c_peer, chain_ok=True)
        by_peer = {f.hypothesis_family: f for f in peer_fams}
        assert by_peer["legacy_peer_a"].oos_peek_count == 1
        assert by_peer["renamed_peer_b"].oos_peek_count == 1
    finally:
        c_peer.close()


def test_combine_risky_and_defensive_bond_weight_and_preset_rejects_dev_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "comb_b2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("TB_AGENT_TOKEN", AGENT_TOKEN)
    monkeypatch.setenv("TB_HUMAN_TOKEN", HUMAN_TOKEN)
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW
    days = _trading_days(260, end_day=date(2022, 11, 30))
    stamp = NOW.isoformat(timespec="seconds")

    conn = db.connect(db_file)
    try:
        # Downtrend SPY so strat 1 allocates 100% IEF and strat 2 stays 100% cash.
        spy_vals = [500.0 - i * 0.6 for i in range(len(days))]
        ief_vals = [100.0 + i * 0.05 for i in range(len(days))]
        us3m_pts = [(d, 4.0) for d in days]
        store.upsert_instrument(conn, "SPY", "etf", "SPY")
        store.upsert_instrument(conn, "IEF", "etf", "IEF")
        store.upsert_bars(conn, "SPY", _make_bars(days, spy_vals), "yahoo", stamp)
        store.upsert_bars(conn, "IEF", _make_bars(days, ief_vals), "yahoo", stamp)
        store.upsert_series(conn, "US3M", us3m_pts, "fred", stamp)

        s1_raw = _simple_strategy_spec("SPY", sma_window=20, defensive="IEF")
        s2_raw = _simple_strategy_spec("SPY", sma_window=25, defensive=None)
        s1_spec = sp.parse_strategy_spec(s1_raw)
        s2_spec = sp.parse_strategy_spec(s2_raw)
        s1 = store.create_strategy_version(
            conn,
            key="b2_def_ief",
            spec_hash=s1_spec.spec_hash(),
            definition_json=json.dumps(s1_raw),
            created_at=stamp,
            status="draft",
        )
        s2 = store.create_strategy_version(
            conn,
            key="b2_cash_only",
            spec_hash=s2_spec.spec_hash(),
            definition_json=json.dumps(s2_raw),
            created_at=stamp,
            status="draft",
        )
        sid1, sid2 = int(s1["id"]), int(s2["id"])
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            r_comb = client.get(
                "/api/strategies/combine",
                params={"ids": f"{sid1},{sid2}", "weighting": "equal_weight"},
            )
            assert r_comb.status_code == 200, r_comb.text
            comb = r_comb.json()
            assert comb["split"] == "dev_only"
            assert comb["risky_exposure"] == pytest.approx(0.0, abs=1e-4)
            assert comb["defensive_bond_weight"] == pytest.approx(0.5, abs=1e-4)
            assert comb["cash_weight"] == pytest.approx(0.5, abs=1e-4)

            r_pin = client.put(
                "/api/strategies/combine/preset",
                headers={"X-TB-Agent-Token": AGENT_TOKEN},
                json={
                    "preset_key": "radar_default",
                    "strategy_ids": [sid1, sid2],
                    "weighting": "equal_weight",
                    "rebalance": "monthly",
                },
            )
            assert r_pin.status_code == 422, r_pin.text
    finally:
        main_app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 4. Events Lab: disjoint waiting_oos_pool / watch_pool + OOS primary_excess_pp
# ---------------------------------------------------------------------------


def test_events_oos_horizon_aligns_with_oos_snapshot_primary_excess() -> None:
    prices = [100.0 + (i % 10) * 0.5 for i in range(260)]
    statuses: list[ev.DayStatus] = ["idle"] * len(prices)
    clusters = [[10, 12, 3], [90, 92, 3]]
    impacts = _events_views._build_radar_horizon_impacts(
        prices,
        statuses,
        clusters,
        direction="better",
        metric="drawdown",
        horizons=(63, 126),
        primary_horizon=126,
        primary_stat_obs_pp=17.10,
    )
    by_h = {row.horizon_days: row for row in impacts}
    assert by_h[126].primary_excess_pp == pytest.approx(17.10)
    assert by_h[126].stat_basis == "protocol_v2_regime_adj_mean_drawdown"
    assert by_h[63].stat_basis == "unconditional_mean_drawdown"


def test_events_radar_waiting_oos_pool_disjoint_from_watch_pool(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "ev_disjoint_b2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW
    end_d = date(2026, 12, 16)
    days = _trading_days(320, end_day=end_d)
    stamp = NOW.isoformat(timespec="seconds")

    conn = db.connect(db_file)
    try:
        store.upsert_instrument(conn, "SPX", "index", "S&P 500")
        store.upsert_bars(
            conn, "SPX", _make_bars(days, [4500.0 + i for i in range(len(days))]), "yahoo", stamp
        )
        store.upsert_series(conn, "DXY", [(d, 102.0) for d in days], "fred", stamp)
        raw_def = {
            "key": "ev_wait_disjoint",
            "name": "Waiting OOS Disjoint Test",
            "category": "credit_liquidity",
            "target_symbol": "SPX",
            "rationale": "Verify waiting_oos_pool and watch_pool stay disjoint.",
            "conditions": [{"kind": "value", "reading": "DXY", "op": "ge", "threshold": 120.0}],
            "gate": {
                "metric": "return",
                "direction": "better",
                "primary_horizon": 63,
                "min_samples": 100,
                "min_spread_pp": 1.5,
                "min_independent_episodes": 4,
            },
            "prompt_active": "active",
            "prompt_inactive": "inactive",
        }
        ev_spec = ev.spec_from_dict(raw_def)
        sh = ev.compute_spec_hash(ev_spec, referenced_events={})
        ev_row = store.insert_event_version(
            conn,
            key="ev_wait_disjoint",
            definition_json=json.dumps(raw_def),
            updated_at=stamp,
        )
        ev_id = int(ev_row["id"])
        store.insert_event_trial(
            conn,
            fields={
                "created_at": "2026-11-28T10:00:00+00:00",
                "events_version": ev.EVENTS_VERSION,
                "spec_hash": sh,
                "spec_json": json.dumps(raw_def),
                "hypothesis_family": "fam_wait_disjoint",
                "mode": "explore",
                "actor": "agent",
                "actor_id": "test",
                "event_id": ev_id,
                "data_fingerprint": "fp-ev",
                "dev_start": days[0],
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": None,
                "primary_horizon": 63,
                "direction": 1,
                "n_episodes_dev": 8,
                "n_episodes_oos": None,
                "stat_obs": 4.2,
                "p_value": 0.01,
                "n_perm": 20000,
                "perm_seed": "seed-ev",
                "is_first_for_hash": 1,
                "fdr_m": 1,
                "fdr_threshold": 0.1,
                "fdr_pass": None,
                "dev_pass": 1,
                "oos_pass": None,
                "oos_peek_count": 0,
                "verdict": "pass_dev",
                "report_json": json.dumps(
                    {
                        "verdict": "pass_dev",
                        "spec_hash": sh,
                        "mode": "explore",
                        "hypothesis_family": "fam_wait_disjoint",
                    }
                ),
            },
        )
        store.insert_event_trial(
            conn,
            fields={
                "created_at": "2026-11-29T10:00:00+00:00",
                "events_version": ev.EVENTS_VERSION,
                "spec_hash": sh,
                "spec_json": json.dumps(raw_def),
                "hypothesis_family": "fam_wait_disjoint",
                "mode": "promote_check",
                "actor": "human",
                "actor_id": "test",
                "event_id": ev_id,
                "data_fingerprint": "fp-ev",
                "dev_start": days[0],
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": "2026-11-29",
                "primary_horizon": 63,
                "direction": 1,
                "n_episodes_dev": 8,
                "n_episodes_oos": 1,
                "stat_obs": 4.2,
                "p_value": 0.01,
                "n_perm": 20000,
                "perm_seed": "seed-ev",
                "is_first_for_hash": 0,
                "fdr_m": 1,
                "fdr_threshold": 0.1,
                "fdr_pass": 1,
                "dev_pass": 1,
                "oos_pass": None,
                "oos_peek_count": 1,
                "verdict": "insufficient_oos",
                "report_json": json.dumps(
                    {
                        "verdict": "insufficient_oos",
                        "spec_hash": sh,
                        "mode": "promote_check",
                        "hypothesis_family": "fam_wait_disjoint",
                        "oos": {
                            "oos_start": verify_core.FINAL_OOS_START,
                            "oos_end": "2026-11-29",
                            "evaluable_days": 500,
                            "n_episodes": 1,
                            "mean_excess_pp": 17.10,
                            "median_excess_pp": 17.10,
                            "win_rate": 1.0,
                            "oos_contaminated": False,
                            "oos_peek_count": 1,
                            "onset_dates": ["2024-08-05"],
                            "onset_excess_pp": [17.10],
                        },
                    }
                ),
            },
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            r_ev = client.get("/api/events/radar")
            assert r_ev.status_code == 200, r_ev.text
            body = r_ev.json()
            wait_keys = {w["key"] for w in body["waiting_oos_pool"]}
            watch_keys = {w["key"] for w in body["watch_pool"]}
            assert "ev_wait_disjoint" in wait_keys
            assert wait_keys.isdisjoint(watch_keys)
    finally:
        main_app.dependency_overrides.clear()
