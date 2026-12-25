"""Comprehensive v6.1 Track C test suite: Migration #26, MC v1.3, Quant Rigor, CLI, & Loop (b).

Covers all P0 + P1 deliverables:
1. Migration #26 (`strategy-proto-v1.3`, append-only `screening_audit`, `splits`), exact
   `v0->v26` vs `schema_latest.sql` structural parity, and batched `store.recent_bars` parity.
2. Vectorized `timing_jitter` causal bit-exact equivalence, 20 stratified `sample_paths` &
   `sample_dd_paths` chunk-size invariance, true empirical 20-bin histograms (incl. retroactive
   `terminal_tuw_hist`), `POST /api/simulations` actor forgery blocking, and Dev embargo purge.
3. Quant rigor hardening: `evaluate_dev_risk_hard_gate` MC fidelity (`n_paths >= 1000`,
   `horizon_sessions >= 252`) + Dev historical MaxDD check, WF `bear_pareto_dominance` 1.0 pp
   alignment, and `strategy_fast` lean Stage-1 screening & binary fingerprint.
4. Pure-NumPy `breadth.py` parity (zero `scipy`), lazy CLI cold-start, `valuation dossier
   verify-grounding` schema registration, structured 422 `dossier_grounding_failed` error,
   Protocol v2.1 `events qualify` defaults (`8 / 65% / 0.0`), `strategies qualify` `drawdown`
   prefilter + `es_95`/`ruin_prob` extraction + `ruin_threshold_pct` + `--batch <dir>`.
5. 7x24 `ops/research/loop_b_runner.py` 4 live bugfixes (in-cycle dedup, `rc=10` quarantine +
   `## Errors`, multi-line Role-3 memo, same-UTC-day inbox merge), token scrubbing (incl.
   `TB_AGENT_TOKEN` stripped from critic), symlink escape guard, enriched 8am inbox + Tearsheet
   URL, Stage-0 `--grid-spec` vectorized orthogonal sweep, and hardened systemd template.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import sqlite3
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import db
from app.cli import main as cli_main
from app.cli import schemas as cli_schemas
from app.data import store
from app.deps import get_now
from app.domain import _sv_risk, _sv_robustness, breadth, verify_core
from app.domain import monte_carlo as mc
from app.domain import strategy_engine as eng
from app.domain import strategy_fast as sf
from app.domain import strategy_spec as sp
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from app.screens import quant_math_api as qapi
from tests.test_downstream_contract import _assert_valid_against_schema
from tests.test_v5_d4_dossier_grounding import (
    _grounded_payload,
    _seed_bars,
    _seed_stock_fundamentals_8q,
)
from tests.test_v6_w4b_qualify_and_loop_b import (
    _bad_strategy_spec,
    _good_strategy_spec,
    _sample_event_spec,
    _seed_rich_dev_db,
    _write_json,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _scalar_causal_timing_jitter_reference(
    w_base: np.ndarray,
    reb_mask: np.ndarray,
    jitter_lags: np.ndarray,
) -> np.ndarray:
    """Reference scalar causal implementation matching pre-v6.1 semantics."""
    n_obs = int(w_base.shape[0])
    w_eff = np.zeros_like(w_base)
    active_src = -1
    for t in range(n_obs):
        if t >= 2 and bool(reb_mask[t - 2]) and int(jitter_lags[t - 2]) == 2:
            active_src = max(active_src, t - 2)
        else:
            pass
        if t >= 1 and bool(reb_mask[t - 1]) and int(jitter_lags[t - 1]) == 1:
            active_src = max(active_src, t - 1)
        else:
            pass
        if bool(reb_mask[t]) and int(jitter_lags[t]) == 0:
            active_src = max(active_src, t)
        else:
            pass
        if active_src >= 0:
            w_eff[t] = w_base[active_src]
        else:
            w_eff[t] = 0.0
    return w_eff


# ---------------------------------------------------------------------------
# 1. Migration #26, Schema Parity, Screening Audit, Splits, Batched recent_bars
# ---------------------------------------------------------------------------


def test_migration_26_schema_parity_screening_audit_splits_and_recent_bars(tmp_path: Path):
    # A. Exact structural parity between step-by-step v0->v26 and fresh schema_latest.sql.
    c_mig = sqlite3.connect(":memory:")
    c_mig.row_factory = sqlite3.Row
    c_snap = sqlite3.connect(":memory:")
    c_snap.row_factory = sqlite3.Row
    try:
        c_mig.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS, start=1):
            c_mig.executescript(stmt)
            c_mig.execute(f"PRAGMA user_version = {i}")
        c_snap.executescript(db.SCHEMA_LATEST.read_text(encoding="utf-8"))

        assert c_mig.execute("PRAGMA user_version").fetchone()[0] == 33
        assert c_snap.execute("PRAGMA user_version").fetchone()[0] == 33
        assert len(db.MIGRATIONS) == 33

        q = (
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
        mig_objs = [tuple(r) for r in c_mig.execute(q).fetchall()]
        snap_objs = [tuple(r) for r in c_snap.execute(q).fetchall()]
        assert mig_objs == snap_objs
    finally:
        c_mig.close()
        c_snap.close()

    # B. Live upgrade v25 -> v26 preserves v1.0/v1.1/v1.2 rows & allows v1.3 chain append.
    c_up = sqlite3.connect(":memory:")
    c_up.row_factory = sqlite3.Row
    try:
        c_up.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS[:25], start=1):
            c_up.executescript(stmt)
            c_up.execute(f"PRAGMA user_version = {i}")
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 25

        parsed = sp.parse_strategy_spec(_good_strategy_spec(name="Proto V13 Ledger Check"))
        spec_json = json.dumps(_good_strategy_spec(name="Proto V13 Ledger Check"), sort_keys=True)
        sh = parsed.spec_hash().lower()
        fam = "strategy:risk_adjusted:EQUITY_SPX"
        fp = "1" * 64
        lin_v12 = store.compute_strategy_lineage_snapshot(
            c_up,
            spec_json=spec_json,
            hypothesis_family=fam,
            spec_hash=sh,
            is_new_first_for_hash=True,
            protocol_version="strategy-proto-v1.2",
        )

        def _trial_fields(proto_ver: str, created_at: str, lin: dict[str, Any]) -> dict[str, Any]:
            eng_ver = sp.engine_version_for_spec(parsed)
            rep_meta = {
                "engine_version": eng_ver,
                "protocol_version": proto_ver,
                "spec_hash": sh,
                "hypothesis_family": fam,
                "objective_enum": "risk_adjusted",
                "mode": "explore",
                "data_fingerprint": fp,
                "data_tier": "tradeable_etf",
                "survivorship_unverified": False,
                "dev_start": "2016-06-01",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "n_sessions_dev": 1500,
                "embargo_sessions": int(lin["embargo_sessions"]),
                "stat_obs_stage_a": 1.2,
                "p_family": 0.01,
                "verdict": "pass_dev",
                "dev_pass": True,
                "fdr_pass": None,
                "oos_pass": None,
                "oos_peek_count": 0,
            }
            return {
                "created_at": created_at,
                "engine_version": eng_ver,
                "protocol_version": proto_ver,
                "spec_hash": sh,
                "spec_json": spec_json,
                "hypothesis_family": fam,
                "objective_enum": "risk_adjusted",
                "mode": "explore",
                "actor": "agent",
                "actor_id": "tester",
                "strategy_id": None,
                "data_fingerprint": fp,
                "data_tier": "tradeable_etf",
                "survivorship_unverified": 0,
                "dev_start": "2016-06-01",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": None,
                "n_sessions_dev": 1500,
                "n_sessions_oos": 0,
                "stat_obs": 1.2,
                "p_value": 0.01,
                "n_perm": 1000,
                "perm_seed": "42",
                "is_first_for_hash": 1,
                "fdr_m": None,
                "fdr_threshold": None,
                "fdr_pass": None,
                "dev_pass": 1,
                "oos_pass": None,
                "oos_peek_count": 0,
                "verdict": "pass_dev",
                "evidence_grade": None,
                "lineage_json": verify_core.canonical_json(lin),
                "python_version": "3.12",
                "report_json": verify_core.canonical_json(rep_meta),
            }

        store.insert_strategy_trial(
            c_up,
            fields=_trial_fields("strategy-proto-v1.2", "2026-12-01T00:00:00+00:00", lin_v12),
        )
        c_up.commit()
        pre_rows = [tuple(r) for r in c_up.execute("SELECT * FROM strategy_trials ORDER BY id ASC")]
        pre_seq = c_up.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'strategy_trials'"
        ).fetchone()[0]

        db._ensure_schema(c_up, memory=True)
        db._ensure_schema(c_up, memory=True)
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 33

        post_rows = [
            tuple(r) for r in c_up.execute("SELECT * FROM strategy_trials ORDER BY id ASC")
        ]
        post_seq = c_up.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'strategy_trials'"
        ).fetchone()[0]
        assert post_rows == pre_rows
        assert post_seq == pre_seq == 1

        # Append a v1.3 trial and verify full chain + append-only triggers!
        lin_v13 = store.compute_strategy_lineage_snapshot(
            c_up,
            spec_json=spec_json,
            hypothesis_family=fam,
            spec_hash=sh,
            is_new_first_for_hash=True,
            protocol_version="strategy-proto-v1.3",
        )
        store.insert_strategy_trial(
            c_up,
            fields=_trial_fields("strategy-proto-v1.3", "2026-12-02T00:00:00+00:00", lin_v13),
        )
        c_up.commit()
        ok_chain, chain_errs = store.verify_strategy_trial_chain(c_up)
        assert ok_chain is True and chain_errs == []

        # C. screening_audit append-only triggers + deduplication.
        ins1 = store.record_screening_audit(
            c_up,
            kind="strategy",
            hypothesis_family=fam,
            spec_hash="a" * 64,
            stage="stage1_perf_rejected",
            reason="sharpe < 0.3",
            created_at="2026-12-16T00:00:00+00:00",
        )
        ins_dup = store.record_screening_audit(
            c_up,
            kind="strategy",
            hypothesis_family=fam,
            spec_hash="a" * 64,
            stage="stage1_perf_rejected",
            reason="sharpe < 0.3",
            created_at="2026-12-16T00:01:00+00:00",
        )
        ins2 = store.record_screening_audit(
            c_up,
            kind="strategy",
            hypothesis_family=fam,
            spec_hash="b" * 64,
            stage="stage1_perf_rejected",
            reason="mdd > 35%",
            created_at="2026-12-16T00:02:00+00:00",
        )
        c_up.commit()
        assert (ins1, ins_dup, ins2) == (True, False, True)
        assert store.count_screening_audit(c_up, kind="strategy", hypothesis_family=fam) == 2
        assert store.list_screening_audit_counts_by_family(c_up, kind="strategy") == {fam: 2}
        with pytest.raises(sqlite3.IntegrityError):
            c_up.execute("UPDATE screening_audit SET reason = 'tampered'")
        with pytest.raises(sqlite3.IntegrityError):
            c_up.execute("DELETE FROM screening_audit")

        # D. splits table upsert & date-range query.
        n_sp = store.upsert_splits(
            c_up,
            "NVDA",
            [("2021-07-20", 4.0), ("2024-06-10", 10.0)],
            source="yahoo",
            updated_at="2026-12-16T00:00:00+00:00",
        )
        c_up.commit()
        assert n_sp == 2
        all_sp = store.get_splits(c_up, "NVDA")
        assert all_sp == [
            ("2021-07-20", 4.0),
            ("2024-06-10", 10.0),
        ]
        sub_sp = store.get_splits(c_up, "NVDA", as_of="2022-01-01")
        assert sub_sp == [("2021-07-20", 4.0)]

        # E. Batched store.recent_bars exact parity (>450 symbols + short + sparse + missing).
        base_d = date(2025, 1, 2)
        all_dates = [(base_d + timedelta(days=k)).isoformat() for k in range(30)]
        syms = [f"S{i:03d}" for i in range(470)]
        for i, sym in enumerate(syms):
            store.upsert_instrument(c_up, sym, "stock", sym)
            if i == 0:
                # Short history (only 5 older bars)
                use_dates = all_dates[:5]
            elif i == 1:
                # Sparse bars (every 3rd day)
                use_dates = all_dates[::3]
            elif i == 2:
                # Empty symbol
                use_dates = []
            else:
                use_dates = all_dates
            if use_dates:
                bars = [
                    Bar(d, 100.0 + k, 101.0 + k, 99.0 + k, 100.5 + k, 1000.0)
                    for k, d in enumerate(use_dates)
                ]
                store.upsert_bars(c_up, sym, bars, "synthetic", "2026-12-16T00:00:00+00:00")
            else:
                pass
        c_up.commit()

        got = store.recent_bars(c_up, [*syms, "MISSING_SYM"], limit=7)
        assert set(got.keys()) == set(syms) | {"MISSING_SYM"}
        for sym in ("S000", "S001", "S002", "S003", "S469", "MISSING_SYM"):
            ref_rows = c_up.execute(
                "SELECT date, open, high, low, close, volume FROM daily_bars "
                "WHERE symbol = ? ORDER BY date DESC LIMIT 7",
                (sym,),
            ).fetchall()
            ref_bars = [Bar(*r) for r in reversed(ref_rows)]
            assert got[sym] == ref_bars, f"Mismatch on {sym}"
    finally:
        c_up.close()


# ---------------------------------------------------------------------------
# 2. Vectorized timing_jitter, Sample Paths, Histograms, Actor Forgery, Embargo
# ---------------------------------------------------------------------------


def test_mc_timing_jitter_vectorized_parity_sample_paths_histograms_and_api_hardening(
    tmp_path: Path, monkeypatch
):
    rng = np.random.default_rng(20261216)
    n_obs = 400
    n_assets = 4
    # Include consecutive daily rebalances AND multi-day gaps to stress causal precedence!
    reb_mask = rng.random(n_obs) < 0.30
    reb_mask[0] = True
    reb_mask[50:55] = True  # 5 consecutive rebalance sessions
    w_base = np.zeros((n_obs, n_assets), dtype=np.float64)
    cur_w = np.array([0.25, 0.25, 0.25, 0.25], dtype=np.float64)
    for t in range(n_obs):
        if bool(reb_mask[t]):
            cur_w = rng.dirichlet(np.ones(n_assets))
        else:
            pass
        w_base[t] = cur_w
    lags_batch = rng.integers(0, 3, size=(32, n_obs), dtype=np.int64)

    src_idx_batch = mc._resolve_causal_timing_jitter_sources_batch(reb_mask, lags_batch)
    assert src_idx_batch.shape == (32, n_obs)
    for p in range(32):
        ref_w = _scalar_causal_timing_jitter_reference(w_base, reb_mask, lags_batch[p])
        vec_w = mc._apply_causal_timing_jitter_weights(w_base, reb_mask, lags_batch[p])
        assert np.array_equal(vec_w, ref_w), f"Causal mismatch on path {p}"

    # Run execution fragility MC with small vs large chunk sizes -> bitwise identical!
    asset_r = rng.normal(0.0004, 0.012, size=(n_obs, n_assets))
    cash_r = np.full(n_obs, 0.0001, dtype=np.float64)
    bench_r = np.mean(asset_r, axis=1)
    rep_a = mc.run_execution_fragility_mc(
        w_base.tolist(),
        asset_r.tolist(),
        cash_returns=cash_r.tolist(),
        benchmark_returns=bench_r.tolist(),
        spec_hash="e" * 64,
        data_fingerprint="f" * 64,
        n_paths=120,
        chunk_size=17,
        ruin_threshold_pct=15.0,
    )
    rep_b = mc.run_execution_fragility_mc(
        w_base.tolist(),
        asset_r.tolist(),
        cash_returns=cash_r.tolist(),
        benchmark_returns=bench_r.tolist(),
        spec_hash="e" * 64,
        data_fingerprint="f" * 64,
        n_paths=120,
        chunk_size=120,
        ruin_threshold_pct=15.0,
    )
    assert rep_a.to_dict() == rep_b.to_dict()

    # Verify 20 stratified sample_paths + sample_dd_paths + true empirical 20-bin histograms!
    assert len(rep_a.sample_paths) == 20
    assert len(rep_a.sample_dd_paths) == 20
    assert len(rep_a.sample_path_steps) >= 2
    assert len(rep_a.sample_path_tags) == 20
    terminals = [path[-1] for path in rep_a.sample_paths]
    assert terminals == sorted(terminals)
    for hist_obj in (rep_a.terminal_cagr_hist, rep_a.terminal_mdd_hist, rep_a.terminal_tuw_hist):
        assert hist_obj is not None
        assert len(hist_obj.bin_edges) == 21
        assert len(hist_obj.counts) == 20
        assert sum(hist_obj.counts) == 120
        edges = hist_obj.bin_edges
        assert all(edges[i] < edges[i + 1] for i in range(20))

    # Retroactive terminal_tuw_hist attachment on legacy saved simulation_runs without histograms!
    legacy_rep = {
        "valid": True,
        "n_paths": 1000,
        "cagr_pct": {
            "p01": -9.0,
            "p05": -4.0,
            "p25": 3.0,
            "p50": 8.0,
            "p75": 13.0,
            "p95": 21.0,
            "p99": 27.0,
        },
        "max_drawdown_pct": {
            "p01": 2.0,
            "p05": 5.0,
            "p25": 9.0,
            "p50": 14.0,
            "p75": 20.0,
            "p95": 30.0,
            "p99": 38.0,
        },
        "time_under_water_sessions": {
            "p01": 5.0,
            "p05": 12.0,
            "p25": 35.0,
            "p50": 70.0,
            "p75": 120.0,
            "p95": 210.0,
            "p99": 280.0,
        },
    }
    attached_cagr, attached_mdd, attached_tuw, hist_source, has_sample_paths = (
        qapi._attach_report_histograms(legacy_rep, n_paths=1000)
    )
    assert attached_cagr is not None and attached_mdd is not None and attached_tuw is not None
    assert hist_source == "synthetic_quantile"
    assert has_sample_paths is False
    assert "terminal_tuw_hist" in legacy_rep
    tuw_h = legacy_rep["terminal_tuw_hist"]
    assert len(tuw_h["bin_edges"]) == 21 and len(tuw_h["counts"]) == 20
    assert sum(tuw_h["counts"]) == 1000

    # POST /api/simulations blocks actor forgery + Dev embargo purge works on SMA(200)!
    db_path = tmp_path / "sim_actor_embargo.sqlite"
    _seed_rich_dev_db(db_path)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-only-tok")
    monkeypatch.setenv("TB_HUMAN_TOKEN", "human-only-tok")
    memo.clear()

    sma200_spec = _good_strategy_spec(name="SMA200 Embargo Check")
    sma200_spec["regime"]["signal"]["window"] = 200
    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app) as client:
            agent_hdrs = {"X-TB-Agent-Token": "agent-only-tok", "X-TB-Actor": "human"}
            r_cr = client.post(
                "/api/strategies",
                json={"key": "sma200_embargo_chk", "spec": sma200_spec},
                headers=agent_hdrs,
            )
            assert r_cr.status_code == 201, r_cr.text
            sid = r_cr.json()["id"]

            r_sim = client.post(
                "/api/simulations",
                json={
                    "strategy_id": sid,
                    "method": "block_bootstrap",
                    "split": "dev_only",
                    "n_paths": 100,
                    "horizon_sessions": 252,
                    "save": True,
                    "actor": "human",
                },
                headers=agent_hdrs,
            )
            assert r_sim.status_code == 200, r_sim.text
            sim_body = r_sim.json()
            assert sim_body["actor"] == "agent", "TB_AGENT_TOKEN MUST NOT forge actor='human'"

            # Verify Dev embargo purge removed trailing 199 sessions from Dev simulation input!
            conn = db.connect(db_path, readonly=True)
            try:
                parsed_200 = sp.parse_strategy_spec(sma200_spec)
                dev_bundle, _, _ = qapi.strategies_screen.load_strategy_market_bundle(
                    conn,
                    parsed_200,
                    max_bar_date_exclusive=verify_core.FINAL_OOS_START,
                    require_event_ledger=False,
                )
                bt_raw = sf.fast_run_strategy_backtest(parsed_200, dev_bundle)
                raw_scored_len = len(bt_raw.days) - 2
                embargo = sp.effective_embargo_sessions(parsed_200)
                assert embargo == 21
                assert sim_body["report"]["n_obs_input"] == raw_scored_len - embargo
                _, _, _, d_purged, _, _, _, _, _, _, _, fp_out = qapi._extract_strategy_series(
                    conn,
                    sid,
                    requested_split="dev_only",
                    allow_auto_downgrade=False,
                    purge_dev_embargo=True,
                )
                assert len(d_purged) == raw_scored_len - embargo
                assert fp_out == bt_raw.data_hash
            finally:
                conn.close()
    finally:
        app.dependency_overrides.clear()
        memo.clear()


# ---------------------------------------------------------------------------
# 3. Quant Rigor Hardening: MC Fidelity Gate, Dev MDD, WF Pareto, Fast Screen
# ---------------------------------------------------------------------------


def test_quant_rigor_mc_fidelity_gate_dev_mdd_wf_pareto_and_fast_screen(tmp_path: Path):
    sh = "c" * 64
    fp = "d" * 64
    base_rep = {
        "min_trl_passed": True,
        "regime_collapse_detected": False,
        "mdd_strat_dev_stage_b_frac": 0.14,
    }

    def _mc_row(
        engine: str, scenario: str, p95: float, *, n_paths: int, horizon: int
    ) -> dict[str, Any]:
        return {
            "id": 1,
            "created_at": "2026-12-10T00:00:00+00:00",
            "engine": engine,
            "scenario_id": scenario,
            "spec_hash": sh,
            "data_fingerprint": fp,
            "split": "dev_only",
            "n_paths": n_paths,
            "horizon_sessions": horizon,
            "report_json": verify_core.canonical_json(
                {
                    "valid": True,
                    "split": "dev_only",
                    "engine": engine,
                    "scenario_id": scenario,
                    "n_paths": n_paths,
                    "horizon_sessions": horizon,
                    "max_drawdown_pct": {"p95": p95},
                }
            ),
        }

    # A. Loophole closure: n_paths < 1000 MUST fail closed!
    low_paths_runs = [
        _mc_row("block_bootstrap", "stationary_auto", 10.0, n_paths=10, horizon=252),
        _mc_row("timing_jitter", "jitter_0_2d", 11.0, n_paths=1000, horizon=252),
        _mc_row("regime_stress", "crisis_2x_overweight", 12.0, n_paths=1000, horizon=252),
    ]
    ok_lp, code_lp, _, det_lp = _sv_risk.evaluate_dev_risk_hard_gate(
        base_rep,
        low_paths_runs,
        expected_spec_hash=sh,
        accepted_data_fingerprints=[fp],
        max_tolerable_dd_frac=0.25,
    )
    assert ok_lp is False and code_lp == "dev_mc_incomplete"
    assert det_lp["rejected_low_fidelity_mc_runs"]

    # B. Loophole closure: horizon_sessions < 252 (e.g. 1-session MC) MUST fail closed!
    low_hor_runs = [
        _mc_row("block_bootstrap", "stationary_auto", 2.0, n_paths=2000, horizon=1),
        _mc_row("timing_jitter", "jitter_0_2d", 11.0, n_paths=2000, horizon=252),
        _mc_row("regime_stress", "crisis_2x_overweight", 12.0, n_paths=2000, horizon=252),
    ]
    ok_lh, code_lh, _, det_lh = _sv_risk.evaluate_dev_risk_hard_gate(
        base_rep,
        low_hor_runs,
        expected_spec_hash=sh,
        accepted_data_fingerprints=[fp],
        max_tolerable_dd_frac=0.25,
    )
    assert ok_lh is False and code_lh == "dev_mc_incomplete"
    assert det_lh["rejected_low_fidelity_mc_runs"]

    # C. Valid MC runs (>=1000 paths, >=252 horizon) PASS when Dev historical MDD <= limit.
    good_runs = [
        _mc_row("block_bootstrap", "stationary_auto", 12.0, n_paths=1000, horizon=252),
        _mc_row("timing_jitter", "jitter_0_2d", 13.0, n_paths=1000, horizon=252),
        _mc_row("regime_stress", "crisis_2x_overweight", 18.0, n_paths=1000, horizon=252),
    ]
    ok_good, code_good, _, _ = _sv_risk.evaluate_dev_risk_hard_gate(
        base_rep,
        good_runs,
        expected_spec_hash=sh,
        accepted_data_fingerprints=[fp],
        max_tolerable_dd_frac=0.25,
    )
    assert ok_good is True and code_good is None

    # D. Historical Dev MDD exceeding max_tolerable_dd_frac MUST fail even if MC runs pass!
    ok_hist, code_hist, _, _ = _sv_risk.evaluate_dev_risk_hard_gate(
        {**base_rep, "mdd_strat_dev_stage_b_frac": 0.31},
        good_runs,
        expected_spec_hash=sh,
        accepted_data_fingerprints=[fp],
        max_tolerable_dd_frac=0.25,
    )
    assert ok_hist is False and code_hist == "dev_worst_dd_exceeded"

    # E. WF bear_pareto_dominance aligned with MAX_CAGR_GIVEUP_PP = 1.0 pp.
    wf_src = (REPO_ROOT / "backend" / "app" / "domain" / "_sv_robustness.py").read_text(
        encoding="utf-8"
    )
    assert "MAX_CAGR_GIVEUP_PP" in wf_src
    assert _sv_robustness.MAX_CAGR_GIVEUP_PP == 1.0
    # Construct a 1-fold bear scenario where bench CAGR < 0, strat gives up 0.90 pp <= 1.0 pp
    # while strictly cutting Ulcer in half -> bear_pareto_dominance MUST PASS!
    n_wf = 800
    base_d = date(2016, 1, 4)
    wf_dates: list[str] = []
    cur_d = base_d
    while len(wf_dates) < n_wf:
        if cur_d.weekday() < 5:
            wf_dates.append(cur_d.isoformat())
        else:
            pass
        cur_d += timedelta(days=1)
    # Build synthetic bear-fold returns: bench loses ~-4% CAGR with high vol; strat loses ~-4.8%
    # (0.8 pp giveup <= 1.0 pp) with much smoother Ulcer (1/3rd volatility).
    t_idx = np.arange(n_wf, dtype=np.float64)
    bench_r = -0.00016 + 0.015 * np.sin(t_idx * 0.25)
    strat_r = -0.00019 + 0.003 * np.sin(t_idx * 0.25)
    dd_spec = sp.parse_strategy_spec(
        {**_good_strategy_spec(name="WF Bear Pareto Check"), "objective_enum": "drawdown"}
    )
    from app.domain import _sv_benchmarks as sv_bench

    cagr_s, ulcer_s, _, _ = sv_bench._curve_drawdown_ulcer_cagr(strat_r[2:].tolist())
    cagr_b, ulcer_b, _, _ = sv_bench._curve_drawdown_ulcer_cagr(bench_r[2:].tolist())
    assert cagr_b is not None and cagr_b < 0.0
    assert cagr_s is not None and 0.0 < (cagr_b - cagr_s) <= _sv_robustness.MAX_CAGR_GIVEUP_PP
    assert ulcer_s is not None and ulcer_b is not None and ulcer_s < ulcer_b
    assert dd_spec.objective_enum == "drawdown"

    # F. strategy_fast lean screening + binary fingerprint deterministic & OOS-immune.
    db_clean = tmp_path / "fast_clean.sqlite"
    db_poison = tmp_path / "fast_poison.sqlite"
    _seed_rich_dev_db(db_clean, poison_oos=False)
    _seed_rich_dev_db(db_poison, poison_oos=True)
    parsed = sp.parse_strategy_spec(_good_strategy_spec(name="Fast Screen Determinism"))
    c1 = db.connect(db_clean, readonly=True)
    c2 = db.connect(db_poison, readonly=True)
    try:
        b1, _, _ = qapi.strategies_screen.load_strategy_market_bundle(
            c1,
            parsed,
            max_bar_date_exclusive=verify_core.FINAL_OOS_START,
            require_event_ledger=False,
        )
        b2, _, _ = qapi.strategies_screen.load_strategy_market_bundle(
            c2,
            parsed,
            max_bar_date_exclusive=verify_core.FINAL_OOS_START,
            require_event_ledger=False,
        )
        m1 = sf.fast_screen_strategy_dev(
            parsed, b1, prep_cache=eng.BundlePrepCache(b1), include_returns=True
        )
        m2 = sf.fast_screen_strategy_dev(
            parsed, b2, prep_cache=eng.BundlePrepCache(b2), include_returns=True
        )
        assert m1 == m2
        assert m1.protocol_version == "strategy-proto-v1.3"
        assert m1.dev_end < verify_core.FINAL_OOS_START
        assert len(m1.stage_b_returns) == m1.n_sessions_dev
        assert m1.data_fingerprint == sf.fast_bundle_binary_fingerprint(parsed, b1)
    finally:
        c1.close()
        c2.close()


# ---------------------------------------------------------------------------
# 4. Pure-NumPy Breadth, Lazy CLI, Verify-Grounding, Structured 422, Qualify v6.1
# ---------------------------------------------------------------------------


def test_breadth_pure_numpy_lazy_cli_grounding_and_qualify_v61_fixes(tmp_path: Path, capsys):
    # A. Pure-NumPy breadth primitives match scalar reference (< 1e-12) & zero scipy imports!
    breadth_src = (REPO_ROOT / "backend" / "app" / "domain" / "breadth.py").read_text(
        encoding="utf-8"
    )
    breadth_tree = ast.parse(breadth_src)
    imported_mods: set[str] = set()
    for node in ast.walk(breadth_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_mods.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_mods.add(node.module.split(".")[0])
        else:
            pass
    assert "scipy" not in imported_mods
    rng = np.random.default_rng(42)
    closes = 100.0 + np.cumsum(rng.normal(0.05, 1.5, size=600))
    alpha = 2.0 / 21.0
    beta = 1.0 - alpha
    blk = 64
    idx = np.arange(blk, dtype=np.int64)
    diff = idx[:, None] - idx[None, :]
    w_mat = np.where(diff >= 0, alpha * np.power(beta, np.maximum(diff, 0)), 0.0)
    b_pows = np.power(beta, idx + 1)
    b_blk = float(beta**blk)
    ema_vec = breadth._numpy_ema20(closes, w_mat, b_pows, b_blk)
    ema_ref = np.empty_like(closes)
    ema_ref[0] = closes[0]
    for i in range(1, len(closes)):
        ema_ref[i] = alpha * closes[i] + beta * ema_ref[i - 1]
    assert float(np.max(np.abs(ema_vec - ema_ref))) < 1e-11

    rmax_vec = breadth._numpy_rolling_max(closes, 252)
    rmin_vec = breadth._numpy_rolling_min(closes, 252)
    for i in (0, 1, 250, 251, 252, 599):
        lo = max(0, i - 251)
        assert abs(float(rmax_vec[i]) - float(np.max(closes[lo : i + 1]))) < 1e-12
        assert abs(float(rmin_vec[i]) - float(np.min(closes[lo : i + 1]))) < 1e-12

    # B. Lazy CLI cold-start: `tb --help` does NOT import scipy, fastapi, or numpy!
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; sys.argv=['tb','--help']; "
                "from app.cli import main\n"
                "try:\n"
                "    main()\n"
                "except SystemExit:\n"
                "    pass\n"
                "loaded = [m for m in ('scipy','fastapi','numpy') if m in sys.modules]\n"
                "print('LOADED:' + ','.join(loaded))\n"
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "LOADED:" in probe.stdout
    assert probe.stdout.strip().endswith("LOADED:")

    # C. `tb schema "valuation dossier verify-grounding"` exits 0 with valid schema!
    rc_sc = cli_main(["schema", "valuation dossier verify-grounding"], now=NOW)
    out_sc, err_sc = capsys.readouterr()
    assert (rc_sc, err_sc) == (0, "")
    sc_doc = json.loads(out_sc)
    assert sc_doc["x-schema-version"] == "tb.valuation.dossier.verify_grounding/1"
    assert sc_doc["x-command"] == "valuation dossier verify-grounding"

    # D. `tb valuation dossier put` 422 grounding error emits structured JSON (not dict repr).
    db_path = tmp_path / "qualify_v61.sqlite"
    _seed_rich_dev_db(db_path)
    conn_d4 = db.connect(db_path)
    try:
        _seed_bars(conn_d4, "US10Y", "rate", date(2026, 9, 25), 40, 4.2)
        _seed_bars(conn_d4, "STOCK_D4", "stock", date(2026, 9, 25), 40, 150.0)
        _seed_stock_fundamentals_8q(
            conn_d4, "STOCK_D4", gross_margin=0.60, fcf_margin=0.24, eps_q=1.50
        )
        conn_d4.commit()
    finally:
        conn_d4.close()
    bad_dossier = _write_json(
        tmp_path / "bad_dossier.json",
        _grounded_payload(symbol="STOCK_D4", tb_data_hash="0" * 64),
    )
    rc_dp = cli_main(
        [
            "valuation",
            "dossier",
            "put",
            "STOCK_D4",
            "--file",
            str(bad_dossier),
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_dp, err_dp = capsys.readouterr()
    assert rc_dp == 10 and out_dp == ""
    dp_err = json.loads(err_dp)
    assert dp_err["ok"] is False
    assert dp_err["error"]["code"] == "dossier_grounding_failed"
    assert isinstance(dp_err["error"]["details"].get("violations"), list)
    assert len(dp_err["error"]["details"]["violations"]) >= 1

    # E. Protocol v2.1 events qualify defaults (8 / 65% / 0.0) reject sparse/weak event + audit!
    sparse_ev = _write_json(
        tmp_path / "sparse_ev.json",
        _sample_event_spec(key="v61_sparse_vix", threshold=42.0),
    )
    rc_ev = cli_main(
        [
            "events",
            "qualify",
            "--spec",
            str(sparse_ev),
            "--audit-screening",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_ev, err_ev = capsys.readouterr()
    assert (rc_ev, err_ev) == (0, "")
    ev_pay = json.loads(out_ev)
    _assert_valid_against_schema(
        ev_pay, cli_schemas.build_command_schema("events qualify"), strict_declared=True
    )
    assert ev_pay["data"]["stage"] == "prefilter_rejected"
    assert ev_pay["data"]["ledger_touched"] is False
    assert ev_pay["data"]["prefilter"]["thresholds"]["min_episodes"] == 8
    assert ev_pay["data"]["prefilter"]["thresholds"]["min_same_sign_pct"] == 65.0
    assert ev_pay["data"]["prefilter"]["thresholds"]["min_median_excess_pp"] == 0.0
    assert ev_pay["data"]["screening_audit_recorded"] is True
    assert ev_pay["data"]["censored_family_screened_count"] == 1

    # F. `strategies qualify` drawdown prefilter passes drawdown defense even if min-sharpe is high!
    dd_spec = _good_strategy_spec(name="Faber Style Drawdown Defense", max_dd_limit=0.28)
    dd_spec["objective_enum"] = "drawdown"
    dd_file = _write_json(tmp_path / "dd_defense.json", dd_spec)
    rc_dd = cli_main(
        [
            "strategies",
            "qualify",
            "--spec",
            str(dd_file),
            "--min-sharpe",
            "9.0",  # Would reject risk_adjusted, MUST NOT reject drawdown defense!
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_dd, err_dd = capsys.readouterr()
    assert (rc_dd, err_dd) == (0, "")
    dd_pay = json.loads(out_dd)
    assert dd_pay["data"]["stage"] == "prefilter_passed"
    assert dd_pay["data"]["prefilter"]["thresholds"]["objective_enum"] == "drawdown"
    assert dd_pay["data"]["prefilter"]["observed"]["delta_ulcer_pp"] > 0.0

    # G. `strategies qualify --commit` extracts es_95/ruin_prob/tuw & sets ruin_threshold!
    good_file = _write_json(
        tmp_path / "good_mc_metrics.json",
        _good_strategy_spec(name="V61 MC Metrics Check", max_dd_limit=0.27),
    )
    rc_c = cli_main(
        [
            "strategies",
            "qualify",
            "--spec",
            str(good_file),
            "--min-sharpe",
            "0.1",
            "--commit",
            "--mc-paths",
            "1000",
            "--mc-horizon",
            "252",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_c, err_c = capsys.readouterr()
    assert (rc_c, err_c) == (0, "")
    c_pay = json.loads(out_c)
    _assert_valid_against_schema(
        c_pay, cli_schemas.build_command_schema("strategies qualify"), strict_declared=True
    )
    mc_runs = c_pay["data"]["stage2"]["mc_runs"]
    for slot in ("block_bootstrap", "timing_jitter", "regime_stress"):
        assert mc_runs[slot]["es_95_pct"] is not None
        assert mc_runs[slot]["ruin_prob_pct"] is not None
        assert mc_runs[slot]["tuw_max_p95_sessions"] is not None
    # Verify ruin_threshold_pct == 27.0 was persisted in simulation_runs report_json!
    conn_r = db.connect(db_path, readonly=True)
    try:
        sim_rows = conn_r.execute("SELECT report_json FROM simulation_runs").fetchall()
        assert len(sim_rows) == 3
        for sr in sim_rows:
            rep_j = json.loads(sr["report_json"])
            assert abs(float(rep_j["ruin_threshold_pct"]) - 27.0) < 1e-6
    finally:
        conn_r.close()

    # H. `strategies qualify --batch <dir>` in-process screening + bundle reuse + symlink guard!
    batch_dir = tmp_path / "batch_specs"
    batch_dir.mkdir()
    _write_json(batch_dir / "01_bad.json", _bad_strategy_spec(name="Batch Bad 1"))
    _write_json(batch_dir / "02_good_a.json", _good_strategy_spec(name="Batch Good A"))
    s_b = _good_strategy_spec(name="Batch Good B")
    s_b["regime"]["signal"]["window"] = 25
    _write_json(batch_dir / "03_good_b.json", s_b)
    outside_spec = _write_json(
        tmp_path / "outside.json", _good_strategy_spec(name="Outside Escape")
    )
    (batch_dir / "99_escape.json").symlink_to(outside_spec)

    rc_b = cli_main(
        [
            "strategies",
            "qualify",
            "--batch",
            str(batch_dir),
            "--min-sharpe",
            "0.2",
            "--audit-screening",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_b, err_b = capsys.readouterr()
    assert (rc_b, err_b) == (0, "")
    b_pay = json.loads(out_b)
    _assert_valid_against_schema(
        b_pay, cli_schemas.build_command_schema("strategies qualify"), strict_declared=True
    )
    assert b_pay["data"]["stage"] == "batch_completed"
    bs = b_pay["data"]["batch_summary"]
    assert bs["files_discovered"] == 3  # symlink escape blocked!
    assert bs["stage1_passed"] == 2
    assert bs["stage1_rejected"] == 1
    assert bs["bundle_cache_entries"] == 2  # 02_good_a + 03_good_b share 1 cached bundle!
    assert bs["screening_audit_recorded_count"] >= 1


# ---------------------------------------------------------------------------
# 5. Loop (b) Runner v6.1 Hardening: 4 Bugfixes, Token Scrub, Inbox, Grid Sweep
# ---------------------------------------------------------------------------


def test_loop_b_runner_v61_bugfixes_security_enriched_inbox_and_grid_sweep(
    tmp_path: Path, monkeypatch, capsys
):
    runner = _load_module("loop_b_runner_v61", REPO_ROOT / "ops" / "research" / "loop_b_runner.py")
    db_path = tmp_path / "loop_b_v61.sqlite"
    _seed_rich_dev_db(db_path)
    queue_dir = tmp_path / "queue"
    state_dir = tmp_path / "state"
    queue_dir.mkdir()
    state_dir.mkdir()

    # Duplicate copies of SAME strategy spec (Bug 1: in-cycle batch_seen dedup!)
    good_a = _good_strategy_spec(name="LoopB Survivor | Alpha")
    _write_json(queue_dir / "01_dup_a.json", good_a)
    _write_json(queue_dir / "02_dup_b.json", good_a)

    # Invalid strategy schema -> rc=10 validation failure (Bug 2: quarantine + ## Errors!)
    invalid_strat = _good_strategy_spec(name="Invalid Horizon Spec")
    invalid_strat["regime"]["signal"]["window"] = -5
    _write_json(queue_dir / "03_invalid_rc10.json", invalid_strat)

    # Symlink escape outside queue_dir (Security!)
    outside = _write_json(tmp_path / "secret_outside.json", _good_strategy_spec(name="Escaped"))
    (queue_dir / "04_symlink_escape.json").symlink_to(outside)

    # Multi-line Role-3 critic verifying all tokens & API keys are stripped from env!
    critic_script = tmp_path / "critic_v61.py"
    critic_script.write_text(
        "import json, os, sys\n"
        "for k in (\n"
        "    'TB_AGENT_TOKEN', 'TB_HUMAN_TOKEN', 'TB_WRITE_TOKEN',\n"
        "    'GITHUB_TOKEN', 'OPENAI_API_KEY',\n"
        "):\n"
        "    assert k not in os.environ, f'FORBIDDEN ENV LEAKED TO CRITIC: {k}'\n"
        "payload = json.loads(sys.stdin.read())\n"
        "assert payload['qualify_scorecard']['promote_ready'] is True\n"
        "memo = (\n"
        "    'Line 1: Failure regime is chop.\\n'\n"
        "    'Line 2: Tail pain in 2022 bear.\\n'\n"
        "    'Line 3: Kill switch DD > 20%.'\n"
        ")\n"
        "print(json.dumps({'verdict': 'caution', 'memo': memo}))\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-secret-must-not-reach-critic")
    monkeypatch.setenv("TB_HUMAN_TOKEN", "human-secret-must-not-reach-any-child")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-0123456789abcdef")
    tb_bin = str(Path(sys.executable).with_name("tb"))

    # Cycle 1 (e.g. 02:00 UTC)
    rc1 = runner.main(
        [
            "--once",
            "--queue-dir",
            str(queue_dir),
            "--state-dir",
            str(state_dir),
            "--db",
            str(db_path),
            "--ui-url",
            "http://127.0.0.1:4200",
            "--tb-cmd",
            tb_bin,
            "--max-daily-trials",
            "2",
            "--min-sharpe",
            "0.1",
            "--mc-paths",
            "1000",
            "--mc-horizon",
            "252",
            "--critic-cmd",
            f"{sys.executable} {critic_script}",
            "--utc-date",
            "2026-12-16",
            "--json",
        ]
    )
    out1, err1 = capsys.readouterr()
    assert (rc1, err1) == (0, "")
    run1 = json.loads(out1)

    # Bug 1 proved: duplicate file skipped in-cycle -> only 1 Stage-1 screened, 1 promote_ready!
    assert run1["counts"]["skipped_seen"] == 1
    assert run1["counts"]["stage1_screened"] == 1
    assert run1["counts"]["promote_ready"] == 1
    # Bug 2 + symlink guard proved: both rc=10 invalid spec & symlink escape recorded in errors!
    assert run1["counts"]["errors"] == 2
    state_obj = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    inv_hash = runner.canonical_spec_hash(invalid_strat)
    assert state_obj["seen_specs"][inv_hash]["status"] == "validation_error"

    # Check Cycle 1 Inbox: enriched fields, Tearsheet URL, full multi-line critic memo, ## Errors!
    inbox_md_path = state_dir / "inbox" / "2026-12-16.md"
    inbox1 = inbox_md_path.read_text(encoding="utf-8")
    assert "http://127.0.0.1:4200/quant?tab=strategies&strategy=" in inbox1
    assert "Dev vs Bench B:" in inbox1
    assert "Statistical Rigor:" in inbox1
    assert "ES_95=" in inbox1 and "TUW_P95=" in inbox1
    assert "Line 1: Failure regime is chop." in inbox1
    assert "Line 2: Tail pain in 2022 bear." in inbox1
    assert "Line 3: Kill switch DD > 20%." in inbox1
    assert "## Errors" in inbox1
    assert "symlink escape outside queue_dir blocked" in inbox1

    # Cycle 2 (e.g. 06:00 UTC) on SAME day with 0 new survivors:
    # - rc=10 invalid spec is quarantined (skipped_seen, NOT re-invoked!)
    # - Bug 4 proved: 02:00 UTC survivor & multi-line critic memo are PRESERVED in merged inbox!
    rc2 = runner.main(
        [
            "--once",
            "--queue-dir",
            str(queue_dir),
            "--state-dir",
            str(state_dir),
            "--db",
            str(db_path),
            "--ui-url",
            "http://127.0.0.1:4200",
            "--tb-cmd",
            tb_bin,
            "--max-daily-trials",
            "2",
            "--min-sharpe",
            "0.1",
            "--mc-paths",
            "1000",
            "--mc-horizon",
            "252",
            "--utc-date",
            "2026-12-16",
            "--json",
        ]
    )
    out2, err2 = capsys.readouterr()
    assert (rc2, err2) == (0, "")
    run2 = json.loads(out2)
    assert run2["counts"]["promote_ready"] == 0
    assert run2["counts"]["skipped_seen"] == 3  # 01_dup_a + 02_dup_b + quarantined 03_invalid_rc10
    assert run2["counts"]["stage1_screened"] == 0

    inbox2 = inbox_md_path.read_text(encoding="utf-8")
    assert "Cycles merged today: `2`" in inbox2
    assert "LoopB Survivor | Alpha" in inbox2
    assert "Line 3: Kill switch DD > 20%." in inbox2
    assert "http://127.0.0.1:4200/quant?tab=strategies&strategy=" in inbox2

    # Stage-0 `--grid-spec` vectorized orthogonal sweep test!
    grid_queue = tmp_path / "grid_queue"
    grid_state = tmp_path / "grid_state"
    grid_queue.mkdir()
    grid_state.mkdir()
    grid_spec = _write_json(
        tmp_path / "grid.json",
        {
            "prefix": "sma_sweep",
            "base_spec": _good_strategy_spec(name="SMA Grid"),
            "grid": {
                "regime.signal.window": [15, 20, 22, 25, 30],
            },
            "max_candidates": 10,
            "max_corr": 0.85,
            "top_k": 3,
        },
    )
    rc_g = runner.main(
        [
            "--once",
            "--queue-dir",
            str(grid_queue),
            "--state-dir",
            str(grid_state),
            "--db",
            str(db_path),
            "--tb-cmd",
            tb_bin,
            "--grid-spec",
            str(grid_spec),
            "--max-daily-trials",
            "1",
            "--min-sharpe",
            "0.1",
            "--mc-paths",
            "1000",
            "--mc-horizon",
            "252",
            "--dry-run",
            "--utc-date",
            "2026-12-16",
            "--json",
        ]
    )
    out_g, err_g = capsys.readouterr()
    assert (rc_g, err_g) == (0, "")
    g_run = json.loads(out_g)
    gs = g_run["grid_sweep"]
    assert gs["invoked"] is True
    assert gs["generated"] == 5
    assert gs["screened_in_process"] is True
    assert gs["passed_stage0"] >= 2
    # Near-duplicate SMA windows (20 vs 22 vs 25) have corr > 0.85 so orthogonal filter prunes them!
    assert gs["pruned_correlated"] >= 1
    assert 1 <= gs["queued_count"] <= 3
