"""Comprehensive Wave 4A tests: Migration #21, soft archive, Quant Math & Monte Carlo HTTP/CLI.

Covers:
1. Migration #21 (`simulation_runs` + `'archived'` status on `events` & `strategies`) preserving
   all 4-trigger chains on `event_trials`/`strategy_trials` and `trg_strategies_no_delete`.
2. Soft archive HTTP & CLI (`POST /api/events/{id}/archive`, `POST /api/strategies/{id}/archive`),
   default hiding + `include_archived=true`, and rejecting published/promoted rows (409/exit 12).
3. `GET /api/ledger/verify` (clean + tampered chain).
4. `GET /api/math/cross-asset-profile` (Wave 4B UI contract + strict `<= as_of` truncation).
5. `POST /api/math/{metrics,factors,vol,cov,pca,stationarity,regime-matrix}` +
   `GET /api/math/regime-matrix` (read-only without write token, Dev truncation & 409 on unpromoted
   `full_unsealed`, Wave 4B `regimes` + `cross_asset.heatmap` + integer breadth counts).
6. `POST /api/simulations` (write-token guarded, all 5 engines, Dev-only guard, deterministic
   dedup vs `force_new=True`, `meta.generation` bump) + `GET /api/simulations`, `/{id}`, `/compare`.
7. `tb math *` and `tb simulate {run,list,get,compare}` in both `--db` and `--api` modes,
   including `--dry-run`, `--save`, `--compact`, `--format md`, and semantic exit codes.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import db, deps
from app.cli import _parser, math_cmd, simulate_cmd
from app.cli import main as cli_main
from app.cli.errors import EXIT_NOT_FOUND, EXIT_OK, EXIT_QUANT_GATE_BLOCKED
from app.cli.transport import ApiClient, resolve_runtime
from app.data import store
from app.domain import strategy_spec as sp
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import memo

NOW = datetime(2026, 4, 20, 15, 0, tzinfo=UTC)


def _synth_series(
    n: int,
    *,
    start: date,
    drift: float,
    amp: float,
    phase: int,
    shock_idx: int | None = None,
    shock_ret: float = 0.0,
) -> list[Bar]:
    bars: list[Bar] = []
    cur = start
    px = 100.0
    for i in range(n):
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        cyc = math.sin((i + phase) * 0.21) * amp + math.cos((i + phase * 2) * 0.07) * (amp * 0.5)
        r = drift + cyc
        if shock_idx is not None and i == shock_idx:
            r = shock_ret
        else:
            pass
        px = max(5.0, px * (1.0 + r))
        bars.append(
            Bar(
                date=cur.isoformat(),
                open=round(px * 0.999, 4),
                high=round(px * 1.007, 4),
                low=round(px * 0.993, 4),
                close=round(px, 4),
                volume=2_500_000.0,
            )
        )
        cur += timedelta(days=1)
    return bars


def _sample_strategy_spec(symbol: str = "SPY") -> dict[str, Any]:
    return {
        "schema_version": "strategy/1",
        "name": "合成趋势示例策略",
        "description": "用于 Wave 4A 量化数学与蒙特卡洛测试",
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
                "window": 20,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": {"mode": "atr_trail", "atr_window": 14, "k_atr": 3.0},
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "none",
            "commission_bps": 1.0,
            "spread_bps": 2.0,
            "slippage_bps": 3.0,
        },
    }


def _sample_event_spec(key: str = "v4a_vix_event") -> dict[str, Any]:
    return {
        "key": key,
        "name": "合成波动事件",
        "rationale": "用于测试 Wave 4A 事件归档与状态矩阵",
        "conditions": [{"kind": "value", "reading": "VIX", "op": "ge", "threshold": 20.0}],
        "gate": {
            "metric": "return",
            "direction": "better",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
        },
        "prompt_active": "波动高位",
        "prompt_inactive": "波动平稳",
        "invalidation_conditions": ["样本不足"],
    }


@pytest.fixture()
def v4a_env(tmp_path: Path, monkeypatch):
    """Isolated SQLite DB seeded with 2019..2024 cross-asset ETFs, VIX, and FastAPI TestClient."""
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    monkeypatch.delenv("TB_OOS_PEEK_POLICY", raising=False)
    db_path = tmp_path / "v4a_math_sim.sqlite"
    conn = db.connect(db_path)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        start_d = date(2019, 1, 2)
        n_bars = 1350  # covers 2019-01 .. 2024-05 (both Dev < 2022-12-01 and OOS >= 2022-12-01)
        etfs = (
            ("SPY", "S&P 500 ETF", 0.0005, 0.011, 1),
            ("QQQ", "Nasdaq 100 ETF", 0.0007, 0.015, 2),
            ("IWM", "Russell 2000 ETF", 0.0003, 0.014, 5),
            ("TLT", "20Y Treasury ETF", -0.0001, 0.009, 11),
            ("GLD", "Gold ETF", 0.0004, 0.008, 17),
            ("XLK", "Tech Sector ETF", 0.0008, 0.016, 3),
        )
        for sym, name, drift, amp, phase in etfs:
            store.upsert_instrument(conn, sym, "etf", name)
            bars = _synth_series(n_bars, start=start_d, drift=drift, amp=amp, phase=phase)
            store.upsert_bars(conn, sym, bars, "synthetic", stamp)
        store.upsert_instrument(conn, "VIX", "index", "VIX")
        vix_bars = _synth_series(n_bars, start=start_d, drift=0.0, amp=0.03, phase=9)
        scaled_vix = [
            Bar(
                date=b.date,
                open=round(16.0 + (idx % 15), 4),
                high=round(18.0 + (idx % 15), 4),
                low=round(15.0 + (idx % 15), 4),
                close=round(17.0 + (idx % 15), 4),
                volume=0.0,
            )
            for idx, b in enumerate(vix_bars)
        ]
        store.upsert_bars(conn, "VIX", scaled_vix, "synthetic", stamp)
        store.upsert_instrument(conn, "SPX", "index", "S&P 500")
        spx_bars = _synth_series(n_bars, start=start_d, drift=0.0005, amp=0.011, phase=1)
        store.upsert_bars(conn, "SPX", spx_bars, "synthetic", stamp)
        # Seed dividend coverage for SPY so ledger verify dividend sanity passes cleanly.
        store.replace_dividends(
            conn,
            "SPY",
            "2019-01-02",
            scaled_vix[-1].date,
            [("2021-03-19", 1.25)],
            "synthetic",
            stamp,
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    memo.clear()

    def _override_conn():
        c = db.connect(db_path)
        try:
            yield c
        finally:
            c.close()

    def _override_read_conn():
        c = db.connect(db_path, readonly=True)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[deps.get_conn] = _override_conn
    app.dependency_overrides[deps.get_read_conn] = _override_read_conn
    app.dependency_overrides[deps.get_now] = lambda: NOW
    client = TestClient(app)
    try:
        yield client, db_path
    finally:
        app.dependency_overrides.clear()
        memo.clear()


def test_migration_21_triggers_and_soft_archive(v4a_env, capsys, monkeypatch):
    """Migration #21 preserves 4-trigger chains, no-delete trigger, and soft archive."""
    client, db_path = v4a_env

    # 1. Create an event and a strategy via HTTP API.
    ev_res = client.post("/api/events", json=_sample_event_spec())
    assert ev_res.status_code == 200, ev_res.text
    ev_id = int(ev_res.json()["id"])

    st_res = client.post(
        "/api/strategies", json={"key": "v4a_trend", "spec": _sample_strategy_spec()}
    )
    assert st_res.status_code == 201, st_res.text
    st_id = int(st_res.json()["id"])

    # 2. Verify GET single-item endpoints & 404.
    assert client.get(f"/api/events/{ev_id}").status_code == 200
    assert client.get("/api/events/999999").status_code == 404
    assert client.get(f"/api/strategies/{st_id}").status_code == 200
    assert client.get("/api/strategies/999999").status_code == 404

    # 3. Verify 4-trigger chains + FK integrity + trg_strategies_no_delete + promote trigger.
    conn = db.connect(db_path)
    try:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        ev_ok, ev_errs = store.verify_event_trial_chain(conn)
        st_ok, st_errs = store.verify_strategy_trial_chain(conn)
        assert ev_ok and ev_errs == []
        assert st_ok and st_errs == []

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM strategies WHERE id = ?", (st_id,))
        conn.rollback()

        # Promotion trigger MUST still reject direct SQL promotion without a verified trial.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE strategies SET status = 'promoted' WHERE id = ?", (st_id,))
        conn.rollback()

        # Seed a verified promotable trial via store so strategy can be legally promoted.
        st_row = store.get_strategy(conn, st_id)
        assert st_row is not None
        parsed_sp = sp.parse_strategy_spec_json(str(st_row["definition_json"]))
        s_hash = str(st_row["spec_hash"])
        s_json = str(st_row["definition_json"])
        fam = "strategy:risk_adjusted:EQUITY_SPX"
        base_fields: dict[str, Any] = {
            "created_at": NOW.isoformat(),
            "engine_version": sp.STRATEGY_VERSION,
            "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
            "spec_hash": s_hash,
            "spec_json": s_json,
            "hypothesis_family": fam,
            "objective_enum": parsed_sp.objective_enum,
            "actor": "human",
            "actor_id": "tester",
            "strategy_id": st_id,
            "data_fingerprint": "fp-v4a-synth",
            "data_tier": "tradeable_etf",
            "survivorship_unverified": 0,
            "dev_start": "2019-01-02",
            "dev_end": "2022-11-30",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": None,
            "n_sessions_dev": 950,
            "n_sessions_oos": None,
            "stat_obs": 0.9,
            "p_value": 0.005,
            "n_perm": 2000,
            "perm_seed": "seed-v4a",
            "python_version": "3.12.0",
        }
        lineage_exp = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=s_json,
            hypothesis_family=fam,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=s_hash,
            oos_start=verify_core.FINAL_OOS_START,
            oos_scored_start=verify_core.FINAL_OOS_START,
            is_new_first_for_hash=True,
        )
        store.insert_strategy_trial(
            conn,
            fields={
                **base_fields,
                "is_first_for_hash": 1,
                "fdr_m": None,
                "fdr_threshold": None,
                "fdr_pass": None,
                "dev_pass": 1,
                "oos_pass": None,
                "oos_peek_count": 0,
                "mode": "explore",
                "verdict": "pass_dev",
                "evidence_grade": None,
                "lineage_json": verify_core.canonical_json(lineage_exp),
                "report_json": verify_core.canonical_json(
                    {
                        "verdict": "pass_dev",
                        "spec_hash": s_hash,
                        "mode": "explore",
                        "hypothesis_family": fam,
                    }
                ),
            },
        )
        lineage_pc = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=s_json,
            hypothesis_family=fam,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=s_hash,
            oos_start=verify_core.FINAL_OOS_START,
            oos_scored_start=verify_core.FINAL_OOS_START,
            is_new_first_for_hash=False,
        )
        store.insert_strategy_trial(
            conn,
            fields={
                **base_fields,
                "oos_end": "2024-05-01",
                "n_sessions_oos": 350,
                "is_first_for_hash": 0,
                "fdr_m": 1,
                "fdr_threshold": 0.10,
                "fdr_pass": 1,
                "dev_pass": 1,
                "oos_pass": 1,
                "oos_peek_count": 1,
                "mode": "promote_check",
                "verdict": "promotable",
                "evidence_grade": "dev_significant_oos_consistent",
                "lineage_json": verify_core.canonical_json(lineage_pc),
                "report_json": verify_core.canonical_json(
                    {
                        "verdict": "promotable",
                        "spec_hash": s_hash,
                        "mode": "promote_check",
                        "hypothesis_family": fam,
                    }
                ),
            },
        )
        conn.execute("UPDATE events SET status = 'published' WHERE id = ?", (ev_id,))
        conn.execute("UPDATE strategies SET status = 'promoted' WHERE id = ?", (st_id,))
        conn.commit()
    finally:
        conn.close()

    # Archive MUST reject published event & promoted strategy with HTTP 409!
    assert client.post(f"/api/events/{ev_id}/archive").status_code == 409
    assert client.post(f"/api/strategies/{st_id}/archive").status_code == 409

    # CLI archive on a promoted strategy MUST fail with exit code 12 (conflict).
    rc = cli_main(["strategies", "archive", str(st_id), "--db", str(db_path)], now=NOW)
    out, err = capsys.readouterr()
    assert rc == EXIT_QUANT_GATE_BLOCKED and out == ""
    assert json.loads(err)["schema_version"] == "tb.error/1"

    # 4. Unpublish requires TB_HUMAN_TOKEN (403 without), then archive succeeds and hides from list.
    assert client.post(f"/api/events/{ev_id}/unpublish").status_code == 403
    assert client.post(f"/api/strategies/{st_id}/unpublish").status_code == 403
    monkeypatch.setenv("TB_HUMAN_TOKEN", "v4a-unpublish-human-token")
    human_hdr = {"X-TB-Human-Token": "v4a-unpublish-human-token"}
    assert client.post(f"/api/events/{ev_id}/unpublish", headers=human_hdr).status_code == 200
    assert client.post(f"/api/strategies/{st_id}/unpublish", headers=human_hdr).status_code == 200
    monkeypatch.delenv("TB_HUMAN_TOKEN", raising=False)

    arc_ev = client.post(f"/api/events/{ev_id}/archive")
    assert arc_ev.status_code == 200 and arc_ev.json()["status"] == "archived"
    arc_st = client.post(f"/api/strategies/{st_id}/archive")
    assert arc_st.status_code == 200 and arc_st.json()["status"] == "archived"

    # Default list hides archived; include_archived=true reveals them.
    assert [e["id"] for e in client.get("/api/events").json()["events"]] == []
    assert [
        e["id"]
        for e in client.get("/api/events", params={"include_archived": "true"}).json()["events"]
    ] == [ev_id]
    assert [s["id"] for s in client.get("/api/strategies").json()["items"]] == []
    assert [
        s["id"]
        for s in client.get("/api/strategies", params={"include_archived": "true"}).json()["items"]
    ] == [st_id]

    # Archiving an already archived record is idempotent (200) and preserves rows & trial chain.
    assert client.post(f"/api/events/{ev_id}/archive").status_code == 200
    assert client.post(f"/api/strategies/{st_id}/archive").status_code == 200
    conn = db.connect(db_path, readonly=True)
    try:
        st_ok_after, st_errs_after = store.verify_strategy_trial_chain(conn)
        assert st_errs_after == [], st_errs_after
        assert st_ok_after is True
    finally:
        conn.close()


def test_ledger_verify_endpoint_clean_and_tampered(v4a_env):
    """GET /api/ledger/verify verifies both 4-trigger chains and dividend coverage."""
    client, db_path = v4a_env

    res = client.get("/api/ledger/verify")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["schema_version"] == "tb.ledger.verify/1"
    assert body["all_valid"] is True
    assert body["event_trials"]["valid"] is True
    assert body["strategy_trials"]["valid"] is True
    assert body["dividends"]["checked"] is True
    assert body["dividends"]["sanity_ok"] is True
    assert body["dividends"]["coverage_symbols"] == 1

    # Drop one immutability trigger and verify /api/ledger/verify reports corruption.
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DROP TRIGGER trg_strategy_trials_no_delete")
        conn.commit()
    finally:
        conn.close()
    res_bad = client.get("/api/ledger/verify")
    assert res_bad.status_code == 200
    bad = res_bad.json()
    assert bad["all_valid"] is False
    assert bad["strategy_trials"]["valid"] is False


def test_cross_asset_profile_and_point_in_time_truncation(v4a_env):
    """GET /api/math/cross-asset-profile satisfies Wave 4B contract and strict `<= as_of`."""
    client, db_path = v4a_env

    res = client.get("/api/math/cross-asset-profile", params={"window": 252, "as_of": "2023-06-30"})
    assert res.status_code == 200, res.text
    d = res.json()
    assert d["schema_version"] == "tb.math.cross_asset/1"
    assert d["window"] == 252
    assert d["as_of"] <= "2023-06-30"
    assert len(d["symbols"]) >= 4
    assert all(s in d["asset_classes"] for s in d["symbols"])

    # PCA contract parity with CrossAssetPcaPanel.tsx
    pca = d["pca"]
    assert 0.0 <= pca["absorption_ratio"] <= 1.0
    assert pca["n_eff_pr"] >= 1.0 and pca["n_eff_shannon"] >= 1.0
    assert len(pca["top_loadings"]) >= 1
    assert "component" in pca["top_loadings"][0]
    assert "component_index" in pca["top_loadings"][0]
    assert pca["top_loadings"][0]["component"] == pca["top_loadings"][0]["component_index"]

    # Ledoit-Wolf shrinkage matrix parity
    lw = d["ledoit_wolf"]
    assert 0.0 <= lw["shrinkage_delta"] <= 1.0
    assert lw["symbols"] == d["symbols"]
    assert len(lw["corr_matrix"]) == len(d["symbols"])

    # Causal vol_series parity
    assert any(v["symbol"] == "SPY" for v in d["vol_series"])
    spy_vol = next(v for v in d["vol_series"] if v["symbol"] == "SPY")
    assert 2.0 <= spy_vol["ewma_vol_pct"] <= 100.0
    assert len(spy_vol["recent_points"]) > 0
    assert all(pt["date"] <= "2023-06-30" for pt in spy_vol["recent_points"])

    # Point-in-time truncation proof: append an extreme post-as_of bar and verify identical output.
    conn = db.connect(db_path)
    try:
        store.upsert_bars(
            conn,
            "SPY",
            [Bar("2025-01-15", 9999.0, 9999.0, 1.0, 1.0, 9_000_000.0)],
            "synthetic",
            NOW.isoformat(timespec="seconds"),
        )
        conn.commit()
    finally:
        conn.close()

    res_after = client.get(
        "/api/math/cross-asset-profile", params={"window": 252, "as_of": "2023-06-30"}
    )
    assert res_after.status_code == 200
    assert res_after.json() == d


def test_stateless_math_post_endpoints_and_dev_truncation(v4a_env, monkeypatch):
    """POST /api/math/* are open without write token and enforce Dev-only truncation."""
    client, _ = v4a_env
    # Enable TB_WRITE_TOKEN to prove pure read-only POST /api/math/* do NOT require it.
    monkeypatch.setenv("TB_WRITE_TOKEN", "secret-token-for-test")

    st_res = client.post(
        "/api/strategies",
        json={"key": "v4a_math_strat", "spec": _sample_strategy_spec("SPY")},
        headers={"X-TB-Write-Token": "secret-token-for-test"},
    )
    assert st_res.status_code == 201
    st_id = int(st_res.json()["id"])

    # 1. metrics (DB symbol + strategy)
    m_sym = client.post("/api/math/metrics", json={"symbol": "SPY", "window": 252})
    assert m_sym.status_code == 200, m_sym.text
    assert m_sym.json()["schema_version"] == "tb.math.metrics/1"
    assert m_sym.json()["n_obs"] == 252
    assert (
        "min_trl" in m_sym.json()
        and "time_under_water" in m_sym.json()
        and "var_es" in m_sym.json()
    )

    m_st = client.post("/api/math/metrics", json={"strategy_id": st_id})
    assert m_st.status_code == 200, m_st.text
    assert m_st.json()["as_of"] < "2022-12-01"

    # 2. factors
    f_res = client.post(
        "/api/math/factors",
        json={"symbol": "QQQ", "factor_symbols": ["SPY", "TLT", "GLD"], "window": 252},
    )
    assert f_res.status_code == 200, f_res.text
    assert "factor_ols" in f_res.json()
    fac_items = f_res.json()["factor_ols"]["factors"]
    fac_names = sorted(
        fac_items.keys() if isinstance(fac_items, dict) else [it["name"] for it in fac_items]
    )
    assert fac_names == ["GLD", "SPY", "TLT"]

    # 3. vol
    v_res = client.post(
        "/api/math/vol",
        json={"symbol": "SPY", "window": 300, "fit_mle": True, "tail_points": 30},
    )
    assert v_res.status_code == 200, v_res.text
    assert 2.0 <= v_res.json()["ewma_vol_ann_pct"] <= 100.0
    assert len(v_res.json()["recent_points"]) == 30

    # 4. cov & pca (including empty/malformed returns_2d -> 422, never 500)
    for bad_payload in (
        {"returns_2d": []},
        {"returns_2d": [[]]},
        {"returns_2d": [[0.01], [0.02]]},
        {"returns_2d": [[0.01, 0.02], [0.01]]},
        {"returns_2d": [[0.01, 0.02], [0.02, 0.01]], "symbols": ["ONLY_ONE"]},
    ):
        assert client.post("/api/math/cov", json=bad_payload).status_code == 422
        assert client.post("/api/math/pca", json=bad_payload).status_code == 422

    cov_res = client.post(
        "/api/math/cov", json={"symbols": ["SPY", "QQQ", "TLT", "GLD"], "window": 252}
    )
    assert cov_res.status_code == 200, cov_res.text
    assert len(cov_res.json()["ledoit_wolf"]["corr"]) == 4

    pca_res = client.post(
        "/api/math/pca", json={"symbols": ["SPY", "QQQ", "TLT", "GLD"], "window": 252}
    )
    assert pca_res.status_code == 200, pca_res.text
    assert pca_res.json()["pca"]["n_eff_shannon"] >= 1.0

    # 5. stationarity
    st_stat = client.post(
        "/api/math/stationarity", json={"symbol": "SPY", "use_returns": True, "window": 252}
    )
    assert st_stat.status_code == 200, st_stat.text
    assert "adf_stat" in st_stat.json()["stationarity"]

    # 6. regime-matrix GET & POST (Dev-only + Wave 4B contract parity)
    rm_get = client.get(
        "/api/math/regime-matrix",
        params={"strategy_id": st_id, "include_cross_asset": "true"},
    )
    assert rm_get.status_code == 200, rm_get.text
    rm = rm_get.json()
    assert rm["schema_version"] == "tb.math.regime_matrix/1"
    assert rm["split"] == "dev_only"
    assert rm["as_of"] < "2022-12-01"
    assert "by_regime" in rm["stability"] and "regimes" in rm["stability"]
    assert rm["stability"]["regimes"] == rm["stability"]["by_regime"]
    ca = rm["cross_asset"]
    assert ca is not None
    assert isinstance(ca["breadth_positive_assets"], int)
    assert isinstance(ca["breadth_positive_classes"], int)
    assert 0 <= ca["breadth_positive_assets"] <= ca["total_assets"]
    assert 0 <= ca["breadth_positive_classes"] <= ca["total_classes"]
    assert isinstance(ca["heatmap"], list) and len(ca["heatmap"]) > 0

    # Non-promoted strategy MUST reject full_unsealed with 409!
    rm_oos = client.post(
        "/api/math/regime-matrix",
        json={"strategy_id": st_id, "split": "full_unsealed"},
    )
    assert rm_oos.status_code == 409


def test_simulations_api_all_engines_persistence_dedup_and_token_guard(v4a_env, monkeypatch):
    """POST/GET /api/simulations: write token, 5 engines, Dev-only guard, dedup & compare."""
    client, db_path = v4a_env
    monkeypatch.setenv("TB_WRITE_TOKEN", "sim-secret")
    hdr = {"X-TB-Write-Token": "sim-secret"}

    st_res = client.post(
        "/api/strategies",
        json={"key": "v4a_mc_strat", "spec": _sample_strategy_spec("SPY")},
        headers=hdr,
    )
    assert st_res.status_code == 201
    st_id = int(st_res.json()["id"])

    # Missing token -> 401
    unauth = client.post(
        "/api/simulations",
        json={"strategy_id": st_id, "method": "block_bootstrap", "n_paths": 128},
    )
    assert unauth.status_code == 401

    # Non-promoted full_unsealed -> 409
    oos_block = client.post(
        "/api/simulations",
        json={
            "strategy_id": st_id,
            "method": "block_bootstrap",
            "n_paths": 128,
            "split": "full_unsealed",
        },
        headers=hdr,
    )
    assert oos_block.status_code == 409

    # Run all 5 engines (save first two to verify persistence, dedup, generation bump, compare).
    conn = db.connect(db_path, readonly=True)
    gen_before = store.read_generation(conn)
    conn.close()

    engines_payloads: list[tuple[str, dict[str, Any]]] = [
        ("block_bootstrap", {"method": "block_bootstrap", "save": True}),
        ("cbb", {"method": "cbb", "save": True}),
        ("timing_jitter", {"method": "timing_jitter", "save": False}),
        (
            "regime_stress",
            {"method": "regime_stress", "scenario": "crisis_2x_overweight", "save": False},
        ),
        (
            "garch_fhs",
            {"method": "garch_fhs", "innovations": "student_t", "student_t_df": 5.0, "save": False},
        ),
    ]
    saved_ids: list[int] = []
    for engine_name, extra in engines_payloads:
        resp = client.post(
            "/api/simulations",
            json={"strategy_id": st_id, "n_paths": 128, "horizon_sessions": 63, **extra},
            headers=hdr,
        )
        assert resp.status_code == 200, f"{engine_name} failed: {resp.text}"
        body = resp.json()
        assert body["engine"] == engine_name
        assert body["split"] == "dev_only"
        assert body["n_paths"] == 128
        if engine_name == "timing_jitter":
            assert body["horizon_sessions"] >= 63
        else:
            assert body["horizon_sessions"] == 63
        rep = body["report"]
        assert 0.0 <= rep["prob_loss"] <= 1.0
        assert rep["equity_fan"][0]["p50"] == pytest.approx(1.0)
        if extra["save"]:
            assert body["saved"] is True and isinstance(body["id"], int)
            saved_ids.append(body["id"])
        else:
            assert body["saved"] is False and body["id"] is None

    # Verify meta.generation bumped when saved.
    conn = db.connect(db_path, readonly=True)
    gen_after = store.read_generation(conn)
    conn.close()
    assert gen_after >= gen_before + 2

    # Deterministic dedup replay: identical save=True returns exact id & idempotent_replay=True.
    dup = client.post(
        "/api/simulations",
        json={
            "strategy_id": st_id,
            "method": "block_bootstrap",
            "n_paths": 128,
            "horizon_sessions": 63,
            "save": True,
        },
        headers=hdr,
    )
    assert dup.status_code == 200
    assert dup.json()["id"] == saved_ids[0]
    assert dup.json()["idempotent_replay"] is True

    # force_new=True inserts a distinct row.
    forced = client.post(
        "/api/simulations",
        json={
            "strategy_id": st_id,
            "method": "block_bootstrap",
            "n_paths": 128,
            "horizon_sessions": 63,
            "save": True,
            "force_new": True,
        },
        headers=hdr,
    )
    assert forced.status_code == 200
    assert forced.json()["id"] != saved_ids[0]
    assert forced.json()["idempotent_replay"] is False

    # GET list / get / compare (read-only, open without write token)
    listed = client.get("/api/simulations", params={"strategy_id": st_id, "limit": 10})
    assert listed.status_code == 200
    assert listed.json()["schema_version"] == "tb.simulations/1"
    assert len(listed.json()["items"]) == 3

    got = client.get(f"/api/simulations/{saved_ids[0]}")
    assert got.status_code == 200 and got.json()["id"] == saved_ids[0]
    assert client.get("/api/simulations/999999").status_code == 404

    cmp_res = client.get("/api/simulations/compare", params={"a": saved_ids[0], "b": saved_ids[1]})
    assert cmp_res.status_code == 200
    cmp_body = cmp_res.json()
    assert cmp_body["schema_version"] == "tb.simulations.compare/1"
    assert "cagr_p50_pp" in cmp_body["deltas_b_minus_a"]


def test_math_and_simulate_cli_dual_transport(v4a_env, capsys):
    """`tb math *` and `tb simulate {run,list,get,compare}` work cleanly in --db & --api modes."""
    client, db_path = v4a_env

    st_res = client.post(
        "/api/strategies", json={"key": "v4a_cli_mc", "spec": _sample_strategy_spec("SPY")}
    )
    assert st_res.status_code == 201
    st_id = int(st_res.json()["id"])

    # 1. --db mode: math cross-asset (JSON compact + Markdown)
    rc = cli_main(
        ["math", "cross-asset", "--window", "252", "--compact", "--db", str(db_path)], now=NOW
    )
    out, err = capsys.readouterr()
    assert rc == EXIT_OK and err == ""
    assert "\n" not in out.strip()
    env_ca = json.loads(out)
    assert env_ca["envelope_version"] == "1.1"
    assert env_ca["schema_version"] == "tb.math.cross_asset/1"

    rc_md = cli_main(
        ["math", "cross-asset", "--window", "252", "--format", "md", "--db", str(db_path)],
        now=NOW,
    )
    out_md, _ = capsys.readouterr()
    assert rc_md == EXIT_OK and "PCA：" in out_md

    # 2. --db mode: simulate run --dry-run suppresses --save
    rc_dry = cli_main(
        [
            "simulate",
            "run",
            "--strategy",
            str(st_id),
            "--method",
            "block_bootstrap",
            "--n-paths",
            "128",
            "--horizon",
            "63",
            "--save",
            "--dry-run",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_dry, _ = capsys.readouterr()
    assert rc_dry == EXIT_OK
    dry_env = json.loads(out_dry)
    assert dry_env["dry_run"] is True
    assert dry_env["data"]["saved"] is False
    assert dry_env["data"]["id"] is None

    # 3. --db mode: simulate run --save twice -> second is idempotent_replay=True
    run_argv = [
        "simulate",
        "run",
        "--strategy",
        str(st_id),
        "--method",
        "block_bootstrap",
        "--n-paths",
        "128",
        "--horizon",
        "63",
        "--save",
        "--db",
        str(db_path),
    ]
    assert cli_main(run_argv, now=NOW) == EXIT_OK
    r1 = json.loads(capsys.readouterr().out)
    assert r1["idempotent_replay"] is False
    run_id_1 = int(r1["data"]["id"])

    assert cli_main(run_argv, now=NOW) == EXIT_OK
    r2 = json.loads(capsys.readouterr().out)
    assert r2["idempotent_replay"] is True
    assert int(r2["data"]["id"]) == run_id_1

    # Missing run -> exit 11 (not_found)
    rc_nf = cli_main(["simulate", "get", "999999", "--db", str(db_path)], now=NOW)
    out_nf, err_nf = capsys.readouterr()
    assert rc_nf == EXIT_NOT_FOUND and out_nf == ""
    assert json.loads(err_nf)["error"]["category"] == "not_found"

    # 4. --api transport via FastAPI TestClient adapter
    api_adapter = ApiClient("http://testserver", client=client)
    p_ca = _parser().parse_args(["math", "cross-asset", "--api", "http://testserver"])
    _, ca_api_data, _, _ = math_cmd.run_math_command(
        "cross-asset", resolve_runtime(p_ca), p_ca, NOW, api_client=api_adapter
    )
    assert ca_api_data["schema_version"] == "tb.math.cross_asset/1"

    p_sl = _parser().parse_args(
        ["simulate", "list", "--strategy", str(st_id), "--api", "http://testserver"]
    )
    _, sl_api_data, _, _, _ = simulate_cmd.run_simulate_command(
        "list", resolve_runtime(p_sl), p_sl, NOW, api_client=api_adapter
    )
    assert len(sl_api_data["items"]) == 1
    assert sl_api_data["items"][0]["id"] == run_id_1


def test_migration_20_to_21_upgrade_preserves_existing_rows_and_triggers(tmp_path: Path):
    """Upgrading a populated v20 SQLite DB to v21 preserves rows, FKs, and all triggers."""
    v20_path = tmp_path / "upgrade_v20.sqlite"
    raw = sqlite3.connect(v20_path)
    raw.row_factory = sqlite3.Row
    try:
        raw.executescript(db.SCHEMA.read_text())
        for idx, sql in enumerate(db.MIGRATIONS[:20], start=1):
            raw.executescript(f"BEGIN; {sql} PRAGMA user_version = {idx}; COMMIT;")
        raw.execute("PRAGMA foreign_keys = ON")
        assert raw.execute("PRAGMA user_version").fetchone()[0] == 20

        # Seed one event and one strategy directly in v20 schema before Migration #21 runs.
        spec_dict = _sample_strategy_spec("SPY")
        parsed_spec = sp.parse_strategy_spec(spec_dict)
        ev_def = json.dumps(_sample_event_spec("v20_preserved_ev"), ensure_ascii=False)
        raw.execute(
            "INSERT INTO events (key, version, status, definition, updated_at) "
            "VALUES ('v20_preserved_ev', 1, 'draft', ?, '2026-01-01T00:00:00Z')",
            (ev_def,),
        )
        raw.execute(
            "INSERT INTO strategies "
            "(key, version, spec_hash, status, definition_json, created_at, updated_at) "
            "VALUES ('v20_preserved_st', 1, ?, 'draft', ?, '2026-01-01T00:00:00Z', "
            "'2026-01-01T00:00:00Z')",
            (parsed_spec.spec_hash(), json.dumps(spec_dict, ensure_ascii=False)),
        )
        raw.commit()
    finally:
        raw.close()

    # Open via db.connect() to apply Migration #21 automatically.
    upgraded = db.connect(v20_path)
    try:
        assert upgraded.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
        assert upgraded.execute("PRAGMA foreign_key_check").fetchall() == []
        assert upgraded.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
        assert upgraded.execute("SELECT COUNT(*) FROM strategies").fetchone()[0] == 1

        # Verify simulation_runs table & dedup index exist.
        idx_rows = {
            r["name"]
            for r in upgraded.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' "
                "AND tbl_name = 'simulation_runs'"
            ).fetchall()
        }
        assert "idx_simulation_runs_dedup" in idx_rows

        # Verify all 4-trigger chains and strategies no-delete trigger survived upgrade.
        ev_ok, ev_errs = store.verify_event_trial_chain(upgraded)
        st_ok, st_errs = store.verify_strategy_trial_chain(upgraded)
        assert ev_ok and ev_errs == []
        assert st_ok and st_errs == []
        with pytest.raises(sqlite3.IntegrityError):
            upgraded.execute("DELETE FROM strategies WHERE key = 'v20_preserved_st'")
        upgraded.rollback()

        # Verify newly added 'archived' status works on migrated rows.
        upgraded.execute("UPDATE events SET status = 'archived' WHERE key = 'v20_preserved_ev'")
        upgraded.execute("UPDATE strategies SET status = 'archived' WHERE key = 'v20_preserved_st'")
        upgraded.commit()
    finally:
        upgraded.close()


def test_extract_strategy_series_uses_stage_b_net_and_causal_decision_weights(v4a_env):
    """`_extract_strategy_series` MUST use Stage B net returns (`r_stage_b`), warm-started
    exposure-matched Benchmark B Stage B (`bt.days[2:]` canonical scored window), and strictly
    causal `decision.target_weights` (lag 1 for `next_open`, lag 2 for `next_close`)."""
    from app.domain import strategy_engine as eng
    from app.domain import strategy_validation as sv
    from app.screens import quant_math_api as qapi
    from app.screens import strategies as strategies_screen

    client, db_path = v4a_env

    def _make_dual_spec(fill_conv: str) -> dict[str, Any]:
        return {
            "schema_version": "strategy/1",
            "name": f"高摩擦双资产策略_{fill_conv}",
            "description": "验证 Stage B 净收益与严格因果目标权重",
            "category": "trend_following",
            "objective_enum": "risk_adjusted",
            "return_basis": "price_return_only",
            "universe": {"symbols": ["SPY", "QQQ"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "SPY",
                    "window": 20,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "sizing": {"mode": "equal_weight", "max_single_weight": 0.5},
            "stops": {"mode": "none"},
            "execution": {
                "fill_convention": fill_conv,
                "cash_yield": "none",
                "commission_bps": 25.0,
                "spread_bps": 25.0,
                "slippage_bps": 25.0,
            },
        }

    for fill_conv, expected_lag in (("next_open", 1), ("next_close", 2)):
        st_res = client.post(
            "/api/strategies",
            json={"key": f"v4a_causal_{fill_conv}", "spec": _make_dual_spec(fill_conv)},
        )
        assert st_res.status_code == 201, st_res.text
        st_id = int(st_res.json()["id"])

        conn = db.connect(db_path, readonly=True)
        try:
            (
                _,
                parsed_spec,
                _,
                dates,
                strat_rets,
                bench_rets,
                exposures,
                _,
                target_w_2d,
                _,
                _,
                _,
            ) = qapi._extract_strategy_series(
                conn, st_id, requested_split="dev_only", allow_auto_downgrade=True
            )
            bundle, _, _ = strategies_screen.load_strategy_market_bundle(
                conn,
                parsed_spec,
                max_bar_date_exclusive=verify_core.FINAL_OOS_START,
                event_cutoff="2022-11-30",
                require_event_ledger=False,
            )
            bt = eng.run_strategy_backtest(parsed_spec, bundle)
        finally:
            conn.close()

        scored_days = bt.days[2:]
        assert len(dates) == len(scored_days)
        # 1. Stage B net returns (NOT Stage A gross), strictly lower compounded equity under 75bps.
        assert strat_rets == [float(d.r_stage_b) for d in scored_days]
        eq_extracted = 1.0
        eq_gross = 1.0
        for r_net, d in zip(strat_rets, scored_days, strict=True):
            eq_extracted *= 1.0 + r_net
            eq_gross *= 1.0 + float(d.r_stage_a)
        expected_eq_b = float(bt.days[-1].equity_b / bt.days[1].equity_b)
        assert eq_extracted == pytest.approx(expected_eq_b, rel=1e-9)
        assert eq_extracted < eq_gross

        # 2. Canonical warm-started Benchmark B Stage B parity (<= 1e-12).
        mats = sv._build_market_matrices(parsed_spec, bundle, bt)
        wb = sv.compute_window_benchmarks(
            parsed_spec,
            bundle,
            mats,
            start_idx=2,
            end_idx=len(bt.days) - 1,
            include_uniform_tilt=False,
        )
        assert len(bench_rets) == len(wb.r_b_bench_b)
        max_bench_diff = max(abs(a - b) for a, b in zip(bench_rets, wb.r_b_bench_b, strict=True))
        assert max_bench_diff <= 1e-12

        # 3. Strictly causal decision.target_weights aligned to scored slice `bt.days[2:]`.
        syms = list(bt.symbols)
        for u in range(len(scored_days)):
            k = u + 2
            expected_row = [
                float(bt.days[k - expected_lag].decision.target_weights.get(s, 0.0)) for s in syms
            ]
            assert target_w_2d[u] == expected_row
            assert exposures[u] == pytest.approx(sum(expected_row))


def _gaussian_bars(
    n: int,
    *,
    start: date,
    ann_vol: float,
    seed: int,
    tail_ann_vol: float | None = None,
    tail_len: int = 80,
) -> list[Bar]:
    """Deterministic Gaussian-return synthetic OHLCV bars with target annualized vol (decimal)."""
    rng = np.random.Generator(np.random.PCG64(seed))
    daily_sigma = ann_vol / math.sqrt(252.0)
    tail_sigma = (tail_ann_vol / math.sqrt(252.0)) if tail_ann_vol is not None else daily_sigma
    bars: list[Bar] = []
    cur = start
    px = 100.0
    for i in range(n):
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        sigma = tail_sigma if tail_ann_vol is not None and i >= n - tail_len else daily_sigma
        ret = float(rng.normal(0.0002, sigma))
        ret = max(-0.20, min(0.20, ret))
        px = max(5.0, px * (1.0 + ret))
        bars.append(
            Bar(
                date=cur.isoformat(),
                open=round(px * 0.999, 4),
                high=round(px * 1.006, 4),
                low=round(px * 0.994, 4),
                close=round(px, 4),
                volume=3_000_000.0,
            )
        )
        cur += timedelta(days=1)
    return bars


def test_causal_vol_pct_unit_scale_and_per_asset_regime_regression(v4a_env):
    """Regression: causal EWMA/GARCH vol endpoints MUST output annualized % (never 100x),
    and per-asset vol cards MUST classify regimes via each asset's own `asset_rv_percentile`."""
    client, db_path = v4a_env
    stamp = NOW.isoformat(timespec="seconds")
    start_d = date(2021, 1, 4)
    n_bars = 650

    # Replace SPY/QQQ/TLT/GLD with realistic Gaussian synthetic bars (~15-25% vol for equities,
    # calm tail for TLT) and spike VIX to extreme crisis (85) at the tail to verify per-asset
    # regime independence from equity VIX.
    specs = (
        ("SPY", 0.18, 101, None),
        ("QQQ", 0.22, 202, None),
        ("TLT", 0.14, 303, 0.08),
        ("GLD", 0.16, 404, None),
    )
    conn = db.connect(db_path)
    try:
        ref_dates: list[str] = []
        for sym, ann_vol, seed, tail_vol in specs:
            bars = _gaussian_bars(
                n_bars, start=start_d, ann_vol=ann_vol, seed=seed, tail_ann_vol=tail_vol
            )
            store.replace_bars(conn, sym, bars, "synthetic", stamp)
            if not ref_dates:
                ref_dates = [b.date for b in bars]
            else:
                pass
        # Seed normal VIX first (around 17..20), then verify spike later.
        calm_vix = [
            Bar(date=d, open=18.0, high=19.0, low=17.0, close=18.0, volume=0.0) for d in ref_dates
        ]
        store.replace_bars(conn, "VIX", calm_vix, "synthetic", stamp)
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()
    memo.clear()

    # 1. GET /api/math/cross-asset-profile unit scale checks across all vol cards.
    ca_res = client.get("/api/math/cross-asset-profile", params={"window": 252})
    assert ca_res.status_code == 200, ca_res.text
    ca = ca_res.json()
    vol_by_sym = {item["symbol"]: item for item in ca["vol_series"]}
    assert {"SPY", "QQQ", "TLT", "GLD"}.issubset(vol_by_sym.keys())

    # Realistic ~15-25% equity returns sanity check.
    assert 15.0 <= vol_by_sym["SPY"]["ann_vol_pct"] <= 25.0
    assert 15.0 <= vol_by_sym["QQQ"]["ann_vol_pct"] <= 25.0

    for sym in ("SPY", "QQQ", "TLT", "GLD"):
        item = vol_by_sym[sym]
        ann_vol = item["ann_vol_pct"]
        ewma_vol = item["ewma_vol_pct"]
        garch_vol = item["garch_vol_pct"]
        assert ann_vol is not None and 2.0 <= ann_vol <= 100.0
        assert ewma_vol is not None and 2.0 <= ewma_vol <= 100.0
        assert garch_vol is not None and 2.0 <= garch_vol <= 100.0
        assert ann_vol / 3.0 <= ewma_vol <= ann_vol * 3.0
        assert ann_vol / 3.0 <= garch_vol <= ann_vol * 3.0

        recent_pts = item["recent_points"]
        assert len(recent_pts) > 0
        for pt in recent_pts:
            pt_ewma = pt["ewma_vol_pct"]
            pt_rv = pt["realized_21d_pct"]
            assert pt_ewma is not None and 2.0 <= pt_ewma <= 100.0
            assert pt_rv is not None and 2.0 <= pt_rv <= 100.0
            assert pt_rv / 3.0 <= pt_ewma <= pt_rv * 3.0

    # 2. Verify TLT vol card uses its own causal vol percentile (not equity VIX).
    tlt_regime_before = vol_by_sym["TLT"]["regime_label"]
    assert tlt_regime_before in ("low_vol", "normal_vol")

    conn = db.connect(db_path)
    try:
        spiked_vix = [
            Bar(
                date=d,
                open=85.0 if idx >= len(ref_dates) - 45 else 18.0,
                high=88.0 if idx >= len(ref_dates) - 45 else 19.0,
                low=82.0 if idx >= len(ref_dates) - 45 else 17.0,
                close=85.0 if idx >= len(ref_dates) - 45 else 18.0,
                volume=0.0,
            )
            for idx, d in enumerate(ref_dates)
        ]
        store.replace_bars(conn, "VIX", spiked_vix, "synthetic", stamp)
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()
    memo.clear()

    ca_after = client.get("/api/math/cross-asset-profile", params={"window": 252})
    assert ca_after.status_code == 200, ca_after.text
    tlt_after = next(v for v in ca_after.json()["vol_series"] if v["symbol"] == "TLT")
    assert tlt_after["regime_label"] == tlt_regime_before

    # 3. POST /api/math/vol unit scale checks (both DB symbol and inline ~20% synthetic returns,
    #    exercising both causal_garch=True and causal_garch=False paths).
    inline_rng = np.random.Generator(np.random.PCG64(505))
    inline_rets = [float(x) for x in inline_rng.normal(0.0002, 0.20 / math.sqrt(252.0), size=420)]

    vol_payloads: list[dict[str, Any]] = [
        {"symbol": "SPY", "window": 420, "fit_mle": True, "causal_garch": True, "tail_points": 40},
        {
            "returns": inline_rets,
            "fit_mle": True,
            "causal_garch": True,
            "tail_points": 40,
        },
        {
            "returns": inline_rets,
            "fit_mle": True,
            "causal_garch": False,
            "tail_points": 40,
        },
    ]
    for payload in vol_payloads:
        res = client.post("/api/math/vol", json=payload)
        assert res.status_code == 200, res.text
        body = res.json()
        ann_vol = body["vol_drag"]["ann_vol_pct"]
        ewma_ann = body["ewma_vol_ann_pct"]
        garch_ann = body["garch_vol_ann_pct"]
        assert ann_vol is not None and 15.0 <= ann_vol <= 25.0
        assert ewma_ann is not None and 2.0 <= ewma_ann <= 100.0
        assert garch_ann is not None and 2.0 <= garch_ann <= 100.0
        assert ann_vol / 3.0 <= ewma_ann <= ann_vol * 3.0
        assert ann_vol / 3.0 <= garch_ann <= ann_vol * 3.0

        garch_fit = body["garch_fit"]
        assert garch_fit is not None and garch_fit["next_day_vol_ann_pct"] is not None
        mle_vol = garch_fit["next_day_vol_ann_pct"]
        assert 2.0 <= mle_vol <= 100.0
        assert mle_vol / 3.0 <= garch_ann <= mle_vol * 3.0

        recent_pts = body["recent_points"]
        assert len(recent_pts) == 40
        for pt in recent_pts:
            pt_ewma = pt["ewma_vol_pct"]
            pt_rv = pt["realized_21d_pct"]
            assert pt_ewma is not None and 2.0 <= pt_ewma <= 100.0
            assert pt_rv is not None and 2.0 <= pt_rv <= 100.0
            assert pt_rv / 3.0 <= pt_ewma <= pt_rv * 3.0
            if payload["causal_garch"]:
                pt_garch = pt["garch_causal_vol_pct"]
                assert pt_garch is not None and 2.0 <= pt_garch <= 100.0
                assert pt_rv / 3.0 <= pt_garch <= pt_rv * 3.0
            else:
                assert pt["garch_causal_vol_pct"] is None
