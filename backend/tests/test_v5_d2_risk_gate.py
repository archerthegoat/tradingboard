"""Wave D2 (`strategy-proto-v1.2`) Dev Risk Math & Worst-Case Drawdown Hard Promote Gate Tests.

Covers:
1. `strategy/1` & `strategy/2` `spec_hash()` byte-identical compatibility when `risk_limits`
   is omitted, plus strict `risk_limits.max_tolerable_dd_pct` validation (`(0.05, 0.80]`).
2. Migration #23 -> #24 live upgrade preserving historical `v1.0` & `v1.1` rows (`id`,
   `prev_row_hash`, `row_hash`, `sqlite_sequence`) byte-identically, preserving all 4 tamper
   triggers, isolating `v1.2` FDR buckets, preserving cross-protocol OOS peek budgets (`<= 3`),
   and verifying mixed `v1.0 + v1.1 + v1.2` chains `(True, [])`.
3. Pure-stdlib `compute_dev_min_trl` exact numerical parity against `quant_math.compute_min_trl`.
4. Strictly causal (`<= t - 1`) 4-state Dev volatility regime summary anti-lookahead and
   single-regime collapse detection (`active_cagr_pp < -15.0` AND `hac_sharpe < -0.50`, `n >= 63`).
5. Pure-domain `evaluate_dev_risk_hard_gate` matrix (`dev_min_trl_failed`, `dev_regime_collapse`,
   `dev_mc_incomplete`, `dev_worst_dd_exceeded`, anti-spoofing of `joint_param` / `full_unsealed` /
   wrong `regime_stress` scenario / stale fingerprint, exact percentage-point unit normalization).
6. End-to-end HTTP `promote-check` with `TB_HUMAN_TOKEN`: blocked (`409`) with **0 OOS peeks**
   for incomplete Dev MC, excess P95 MaxDD (`31.0% > 25.0%`), `dev_min_trl_failed`, and
   `dev_regime_collapse`; succeeds cleanly (`200`, `promotable`, `oos_peek_count == 1`) once all
   3 real Dev MC runs (`block_bootstrap`, `timing_jitter`, `regime_stress:crisis_2x_overweight`)
   pass `P95 MaxDD <= max_tolerable_dd_pct`.

100% synthetic disposable fixtures; zero personal holdings/paths; enforces `BARE_IF_LIMIT = 0`.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db
from app.data import store
from app.db import connect, get_conn, get_read_conn
from app.deps import get_now
from app.domain import quant_math as qm
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import strategies as strat_screen

FP_DEV_V10 = "1" * 64
FP_DEV_V11 = "2" * 64
FP_DEV_V12 = "3" * 64


def _weekdays(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _build_regime_timing_bars(
    dates: list[str],
    *,
    base_price: float = 100.0,
    phase_offset: int = 0,
) -> list[Bar]:
    """Deterministic multi-cycle bull/bear OHLC bars yielding genuine `pass_dev` & low MaxDD."""
    bars: list[Bar] = []
    px = base_price
    cycle_len = 90
    for i, d_str in enumerate(dates):
        pos = (i + phase_offset) % cycle_len
        daily_ret = 0.0055 if pos < 50 else -0.0048
        wiggle = 0.0012 * math.sin(i * 0.7)
        open_px = max(5.0, px * (1.0 + 0.35 * (daily_ret + wiggle)))
        close_px = max(5.0, px * (1.0 + daily_ret + wiggle))
        hi = max(open_px, close_px) * 1.006
        lo = min(open_px, close_px) * 0.994
        bars.append(
            Bar(
                date=d_str,
                open=round(open_px, 4),
                high=round(hi, 4),
                low=round(lo, 4),
                close=round(close_px, 4),
                volume=2_000_000.0,
            )
        )
        px = close_px
    return bars


def _sample_spec_dict(
    *,
    schema_version: str = "strategy/1",
    symbol: str = "ETF_D2_A",
    name: str = "D2 风控门控合成策略",
    window: int = 20,
    risk_limits: dict[str, Any] | None = None,
) -> dict[str, Any]:
    execution: dict[str, Any] = {
        "fill_convention": "next_open",
        "cash_yield": "US3M",
        "commission_bps": 1.0,
        "spread_bps": 2.0,
        "slippage_bps": 3.0,
    }
    if schema_version == "strategy/2":
        execution["rebalance_cadence"] = "weekly"
        execution["rebalance_band"] = 0.05
    else:
        pass

    payload: dict[str, Any] = {
        "schema_version": schema_version,
        "name": name,
        "description": "100% 合成离线风控门控验证策略",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "total_return",
        "universe": {"symbols": [symbol]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": symbol,
                "window": window,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": {"mode": "atr_trail", "atr_window": 14, "k_atr": 3.0},
        "execution": execution,
    }
    if risk_limits is not None:
        payload["risk_limits"] = risk_limits
    else:
        pass
    return payload


def _seed_d2_db(db_path: Path, *, n_sessions: int = 2200) -> tuple[list[str], str]:
    dates = _weekdays(date(2016, 6, 1), n_sessions)
    stamp = "2026-12-10T00:00:00+00:00"
    conn = connect(db_path)
    try:
        for sym, base_px, offset in (
            ("ETF_D2_A", 100.0, 0),
            ("ETF_D2_B", 85.0, 15),
            ("ETF_D2_C", 92.0, 30),
        ):
            bars = _build_regime_timing_bars(dates, base_price=base_px, phase_offset=offset)
            store.upsert_instrument(conn, sym, "etf", f"Synth {sym}")
            store.upsert_bars(conn, sym, bars, "synthetic", stamp)
            divs = [(dates[k], 0.25) for k in range(60, len(dates), 63)]
            store.replace_dividends(conn, sym, dates[0], dates[-1], divs, "synthetic", stamp)
        store.upsert_series(conn, "US3M", [(d, 2.0) for d in dates], "synthetic", stamp)
        # Seed deterministic multi-regime synthetic VIX series spanning low/normal/high/crisis.
        vix_pts: list[tuple[str, float]] = []
        for idx, d_str in enumerate(dates):
            phase = idx % 200
            if phase < 50:
                v_val = 12.5 + 0.02 * phase
            elif phase < 120:
                v_val = 17.5 + 0.03 * (phase - 50)
            elif phase < 170:
                v_val = 24.0 + 0.08 * (phase - 120)
            else:
                v_val = 34.0 + 0.15 * (phase - 170)
            vix_pts.append((d_str, round(v_val, 3)))
        store.upsert_series(conn, "VIX", vix_pts, "synthetic", stamp)
        conn.commit()
    finally:
        conn.close()
    return dates, dates[-1]


def _make_client(db_path: Path, *, now: datetime) -> TestClient:
    def _override_write():
        conn = connect(db_path, readonly=False)
        try:
            yield conn
        finally:
            conn.close()

    def _override_read():
        conn = connect(db_path, readonly=True)
        try:
            yield conn
        finally:
            conn.close()

    app.dependency_overrides[get_conn] = _override_write
    app.dependency_overrides[get_read_conn] = _override_read
    app.dependency_overrides[get_now] = lambda: now
    strat_screen.clear_strategy_dev_cache()
    return TestClient(app)


def _raw_insert_trial_row(conn: sqlite3.Connection, fields: dict[str, Any]) -> sqlite3.Row:
    prev = conn.execute("SELECT row_hash FROM strategy_trials ORDER BY id DESC LIMIT 1").fetchone()
    prev_hash = str(prev["row_hash"]) if prev is not None else None
    normalized = {
        col: store._norm_trial_field(col, fields[col], table_name="strategy_trials")
        for col in store._STRATEGY_TRIAL_HASH_COLUMNS
    }
    row_hash = store.compute_strategy_trial_row_hash(prev_hash, normalized)
    cols = (*store._STRATEGY_TRIAL_HASH_COLUMNS, "prev_row_hash", "row_hash")
    placeholders = ", ".join("?" for _ in cols)
    values = [normalized[col] for col in store._STRATEGY_TRIAL_HASH_COLUMNS] + [prev_hash, row_hash]
    cur = conn.execute(
        f"INSERT INTO strategy_trials ({', '.join(cols)}) VALUES ({placeholders})",
        values,
    )
    saved = conn.execute("SELECT * FROM strategy_trials WHERE id = ?", (cur.lastrowid,)).fetchone()
    assert saved is not None
    return saved


def _seed_sim_run(
    conn: sqlite3.Connection,
    *,
    engine: str,
    scenario_id: str,
    spec_hash: str,
    data_fingerprint: str,
    mdd_p95_pct: float,
    strategy_id: int | None = None,
    split: str = "dev_only",
    valid: bool = True,
    created_at: str = "2026-12-10T09:00:00+00:00",
    report_engine: str | None = None,
) -> sqlite3.Row:
    cfg_seed = f"{engine}|{scenario_id}|{spec_hash}|{data_fingerprint}|{mdd_p95_pct}|{created_at}"
    rep_obj: dict[str, Any] = {
        "valid": valid,
        "split": split,
        "engine": report_engine if report_engine is not None else engine,
        "scenario_id": scenario_id,
        "max_drawdown_pct": {"p95": mdd_p95_pct},
    }
    row, _ = store.save_simulation_run(
        conn,
        created_at=created_at,
        mc_version="mc-v1.0",
        engine=engine,
        scenario_id=scenario_id,
        strategy_id=strategy_id,
        event_id=None,
        spec_hash=spec_hash,
        data_fingerprint=data_fingerprint,
        config_hash=hashlib.sha256(cfg_seed.encode("utf-8")).hexdigest(),
        mc_seed=f"seed-{engine}-{scenario_id}",
        split=split,
        n_paths=1000,
        horizon_sessions=504,
        actor="agent",
        actor_id="d2-tester",
        report_json=verify_core.canonical_json(rep_obj),
        force_new=True,
    )
    return row


# ---------------------------------------------------------------------------
# 1. Spec Hash Backward Compatibility & `risk_limits` Validation
# ---------------------------------------------------------------------------


def test_spec_hash_backward_compatibility_and_risk_limits_validation():
    for schema_ver in ("strategy/1", "strategy/2"):
        base_raw = _sample_spec_dict(schema_version=schema_ver, window=200)
        base_spec = sp.parse_strategy_spec(base_raw)
        base_sem = base_spec.semantic_dict()
        assert "risk_limits" not in base_sem
        assert base_spec.risk_limits is None
        assert sp.resolve_max_tolerable_dd_frac(base_spec) == pytest.approx(0.25)
        assert base_spec.max_tolerable_dd_frac() == pytest.approx(0.25)

        # Pre-D2 frozen canonical dict without `risk_limits` must yield byte-identical hash!
        frozen_hash = verify_core.canonical_spec_hash(base_sem)
        assert base_spec.spec_hash() == frozen_hash

        # Omitting / None / empty `risk_limits` must keep `spec_hash()` 100% byte-identical.
        for noop_rl in (None, {}, {"max_tolerable_dd_pct": None}):
            raw_copy = dict(base_raw)
            raw_copy["risk_limits"] = noop_rl
            parsed_noop = sp.parse_strategy_spec(raw_copy)
            assert parsed_noop.risk_limits is None
            assert parsed_noop.semantic_dict() == base_sem
            assert parsed_noop.spec_hash() == frozen_hash

        # Explicit `risk_limits.max_tolerable_dd_pct` is serialized and alters `spec_hash()`.
        raw_custom = _sample_spec_dict(
            schema_version=schema_ver,
            window=200,
            risk_limits={"max_tolerable_dd_pct": 0.20},
        )
        custom_spec = sp.parse_strategy_spec(raw_custom)
        assert custom_spec.risk_limits is not None
        assert custom_spec.risk_limits.max_tolerable_dd_pct == pytest.approx(0.20)
        assert sp.resolve_max_tolerable_dd_frac(custom_spec) == pytest.approx(0.20)
        assert custom_spec.semantic_dict()["risk_limits"] == {"max_tolerable_dd_pct": 0.20}
        assert custom_spec.spec_hash() != frozen_hash

        # Upper boundary 0.80 is inclusive and valid.
        raw_hi = _sample_spec_dict(
            schema_version=schema_ver,
            window=200,
            risk_limits={"max_tolerable_dd_pct": 0.80},
        )
        hi_spec = sp.parse_strategy_spec(raw_hi)
        assert sp.resolve_max_tolerable_dd_frac(hi_spec) == pytest.approx(0.80)

    # Protocol-versioned embargo replay: v1.0 stays lookback-coupled (199); v1.1 & v1.2 use 21.
    sma200_spec = sp.parse_strategy_spec(_sample_spec_dict(window=200))
    assert sp.effective_embargo_sessions_for_protocol(sma200_spec, "strategy-proto-v1.0") == 199
    assert sp.effective_embargo_sessions_for_protocol(sma200_spec, "strategy-proto-v1.1") == 21
    assert sp.effective_embargo_sessions_for_protocol(sma200_spec, "strategy-proto-v1.2") == 21

    # Invalid `risk_limits` values & unknown keys MUST fail closed.
    bad_risk_limits: list[Any] = [
        {"max_tolerable_dd_pct": 0.05},  # lower bound is strictly > 0.05
        {"max_tolerable_dd_pct": 0.0},
        {"max_tolerable_dd_pct": -0.25},
        {"max_tolerable_dd_pct": 0.8001},
        {"max_tolerable_dd_pct": 25.0},  # percent instead of fraction rejected!
        {"max_tolerable_dd_pct": True},
        {"max_tolerable_dd_pct": float("nan")},
        {"max_tolerable_dd_pct": float("inf")},
        {"max_tolerable_dd_pct": "0.25"},
        {"max_tolerable_dd_pct": 0.25, "extra_key": 1},
        "invalid_not_object",
    ]
    for bad_rl in bad_risk_limits:
        raw_bad = _sample_spec_dict(window=20)
        raw_bad["risk_limits"] = bad_rl
        with pytest.raises(sp.StrategySpecError):
            sp.parse_strategy_spec(raw_bad)


# ---------------------------------------------------------------------------
# 2. Migration #23 -> #24 Live Upgrade Preserving v1.0 & v1.1 Byte-Identically
# ---------------------------------------------------------------------------


def test_migration_23_to_24_preserves_v1_0_and_v1_1_rows_and_isolates_v1_2_fdr():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(db.SCHEMA.read_text())
        for idx, script in enumerate(db.MIGRATIONS[:23], start=1):
            conn.executescript(f"BEGIN; {script} PRAGMA user_version = {idx}; COMMIT;")
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 23

        spec = sp.parse_strategy_spec(_sample_spec_dict(symbol="SPY", window=200))
        spec_json = verify_core.canonical_json(strat_screen.spec_to_full_dict(spec))
        sh = spec.spec_hash()
        fam = "strategy:risk_adjusted:EQUITY_SPX"
        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

        # Seed a v1.0 explore + promotable pair (embargo=199, peek #1).
        lin_v10 = {
            "refs": [],
            "event_trials_watermark_id": 0,
            "event_trials_head_hash": None,
            "event_families": [],
            "strategy_family_trials_incl": 1,
            "strategy_family_peeks_before": 0,
            "n_trials_lineage": 1,
            "lineage_peeks_before": 0,
            "oos_scored_start": verify_core.FINAL_OOS_START,
            "embargo_sessions": 199,
        }
        v10_exp = {
            "created_at": "2026-08-01T00:00:00+00:00",
            "engine_version": "strategy-v1.0",
            "protocol_version": "strategy-proto-v1.0",
            "spec_hash": sh,
            "spec_json": spec_json,
            "hypothesis_family": fam,
            "objective_enum": "risk_adjusted",
            "mode": "explore",
            "actor": "human",
            "actor_id": "v10_user",
            "strategy_id": None,
            "data_fingerprint": FP_DEV_V10,
            "data_tier": "tradeable_etf",
            "survivorship_unverified": 0,
            "dev_start": "2006-01-04",
            "dev_end": "2022-02-15",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": None,
            "n_sessions_dev": 3900,
            "n_sessions_oos": None,
            "stat_obs": 0.71,
            "p_value": 0.008,
            "n_perm": 5000,
            "perm_seed": "seed-v10",
            "is_first_for_hash": 1,
            "fdr_m": None,
            "fdr_threshold": None,
            "fdr_pass": None,
            "dev_pass": 1,
            "oos_pass": None,
            "oos_peek_count": 0,
            "verdict": "pass_dev",
            "evidence_grade": None,
            "lineage_json": verify_core.canonical_json(lin_v10),
            "python_version": py_ver,
            "report_json": verify_core.canonical_json(
                {
                    "verdict": "pass_dev",
                    "spec_hash": sh,
                    "mode": "explore",
                    "hypothesis_family": fam,
                }
            ),
        }
        _raw_insert_trial_row(conn, v10_exp)
        _raw_insert_trial_row(
            conn,
            {
                **v10_exp,
                "created_at": "2026-08-02T00:00:00+00:00",
                "mode": "promote_check",
                "oos_end": "2026-07-31",
                "n_sessions_oos": 650,
                "is_first_for_hash": 0,
                "fdr_m": 1,
                "fdr_threshold": 0.10,
                "fdr_pass": 1,
                "oos_pass": 1,
                "oos_peek_count": 1,
                "verdict": "promotable",
                "evidence_grade": "dev_significant_oos_consistent",
                "report_json": verify_core.canonical_json(
                    {
                        "verdict": "promotable",
                        "spec_hash": sh,
                        "mode": "promote_check",
                        "hypothesis_family": fam,
                    }
                ),
            },
        )

        # Seed a v1.1 explore + promotable pair (embargo=21, peek #2).
        lin_v11 = {
            "refs": [],
            "event_trials_watermark_id": 0,
            "event_trials_head_hash": None,
            "event_families": [],
            "strategy_family_trials_incl": 1,
            "strategy_family_peeks_before": 1,
            "n_trials_lineage": 1,
            "lineage_peeks_before": 1,
            "oos_scored_start": verify_core.FINAL_OOS_START,
            "embargo_sessions": 21,
        }
        v11_exp = {
            **v10_exp,
            "created_at": "2026-10-01T00:00:00+00:00",
            "protocol_version": "strategy-proto-v1.1",
            "actor_id": "v11_user",
            "data_fingerprint": FP_DEV_V11,
            "dev_end": "2022-10-31",
            "n_sessions_dev": 4100,
            "perm_seed": "seed-v11",
            "is_first_for_hash": 1,
            "oos_peek_count": 1,
            "lineage_json": verify_core.canonical_json(lin_v11),
        }
        _raw_insert_trial_row(conn, v11_exp)
        _raw_insert_trial_row(
            conn,
            {
                **v11_exp,
                "created_at": "2026-10-02T00:00:00+00:00",
                "mode": "promote_check",
                "oos_end": "2026-09-30",
                "n_sessions_oos": 680,
                "is_first_for_hash": 0,
                "fdr_m": 1,
                "fdr_threshold": 0.10,
                "fdr_pass": 1,
                "oos_pass": 1,
                "oos_peek_count": 2,
                "verdict": "promotable",
                "evidence_grade": "dev_significant_oos_consistent",
                "report_json": verify_core.canonical_json(
                    {
                        "verdict": "promotable",
                        "spec_hash": sh,
                        "mode": "promote_check",
                        "hypothesis_family": fam,
                    }
                ),
            },
        )
        conn.execute(
            "INSERT INTO strategies "
            "(key, version, spec_hash, status, definition_json, latest_report_json, "
            "created_at, updated_at) "
            "VALUES (?, 1, ?, 'promoted', ?, NULL, ?, ?)",
            (
                "legacy_v11_strat",
                sh,
                spec_json,
                "2026-10-02T00:00:00+00:00",
                "2026-10-02T00:00:00+00:00",
            ),
        )
        conn.commit()

        pre_rows = [tuple(r) for r in conn.execute("SELECT * FROM strategy_trials ORDER BY id ASC")]
        pre_seq = conn.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'strategy_trials'"
        ).fetchone()[0]
        assert len(pre_rows) == 4 and pre_seq == 4

        # Live upgrade Migration #23 -> #28 (and idempotent re-run).
        db._ensure_schema(conn, memory=True)
        db._ensure_schema(conn, memory=True)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 28
        assert len(db.MIGRATIONS) == 28

        post_rows = [
            tuple(r) for r in conn.execute("SELECT * FROM strategy_trials ORDER BY id ASC")
        ]
        post_seq = conn.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'strategy_trials'"
        ).fetchone()[0]
        assert post_rows == pre_rows
        assert post_seq == pre_seq == 4

        # Chain + all 4 tamper triggers verify cleanly right after upgrade!
        ok_pre, errs_pre = store.verify_strategy_trial_chain(conn)
        assert ok_pre is True and errs_pre == []

        # v1.2 FDR bucket is completely isolated from v1.0 & v1.1!
        assert store.list_strategy_fdr_registered_trials(conn) == []
        assert (
            len(
                store.list_strategy_fdr_registered_trials(
                    conn, protocol_version="strategy-proto-v1.0"
                )
            )
            == 1
        )
        assert (
            len(
                store.list_strategy_fdr_registered_trials(
                    conn, protocol_version="strategy-proto-v1.1"
                )
            )
            == 1
        )

        # Cross-protocol OOS peek budget preserves BOTH v1.0 + v1.1 peeks (= 2)!
        lin_v12_exp = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=spec_json,
            hypothesis_family=fam,
            spec_hash=sh,
            is_new_first_for_hash=True,
        )
        assert lin_v12_exp["embargo_sessions"] == 21
        assert lin_v12_exp["strategy_family_trials_incl"] == 1
        assert lin_v12_exp["strategy_family_peeks_before"] == 2

        v12_exp = store.insert_strategy_trial(
            conn,
            fields={
                **v11_exp,
                "created_at": "2026-12-01T00:00:00+00:00",
                "protocol_version": "strategy-proto-v1.2",
                "actor_id": "v12_user",
                "data_fingerprint": FP_DEV_V12,
                "perm_seed": "seed-v12",
                "is_first_for_hash": 1,
                "oos_peek_count": 2,
                "lineage_json": verify_core.canonical_json(lin_v12_exp),
                "report_json": verify_core.canonical_json(
                    {
                        "verdict": "pass_dev",
                        "spec_hash": sh,
                        "mode": "explore",
                        "hypothesis_family": fam,
                        "n_sessions_dev": 4100,
                        "min_trl_sessions": 450.0,
                        "min_trl_passed": True,
                        "regime_collapse_detected": False,
                    }
                ),
            },
        )
        conn.commit()
        assert v12_exp["id"] == 5 and v12_exp["protocol_version"] == "strategy-proto-v1.2"

        # All 4 tamper triggers stay enforced on v1.2 rows!
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE strategy_trials SET verdict = 'error' WHERE id = 1")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM strategy_trials WHERE id = 5")
        with pytest.raises(sqlite3.IntegrityError, match="duplicate is_first_for_hash"):
            store.insert_strategy_trial(
                conn,
                fields={
                    **dict(v12_exp),
                    "created_at": "2026-12-02T00:00:00+00:00",
                    "is_first_for_hash": 1,
                },
            )
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="hypothesis_family is immutable"):
            store.insert_strategy_trial(
                conn,
                fields={
                    **dict(v12_exp),
                    "created_at": "2026-12-02T00:00:00+00:00",
                    "hypothesis_family": "strategy:risk_adjusted:DRIFTED",
                    "is_first_for_hash": 0,
                },
            )
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            store.insert_strategy_trial(
                conn,
                fields={
                    **dict(v12_exp),
                    "created_at": "2026-12-02T00:00:00+00:00",
                    "protocol_version": "strategy-proto-v9.9",
                    "is_first_for_hash": 0,
                },
            )
        conn.rollback()

        # Seed passing Dev MC runs -> eligible with 2 peeks used -> append 3rd (final) peek!
        for eng_name, scen_id in (
            ("block_bootstrap", "stationary_block"),
            ("timing_jitter", "timing_friction_jitter"),
            ("regime_stress", "crisis_2x_overweight"),
        ):
            _seed_sim_run(
                conn,
                engine=eng_name,
                scenario_id=scen_id,
                spec_hash=sh,
                data_fingerprint=FP_DEV_V12,
                mdd_p95_pct=16.0,
            )
        conn.commit()
        el = store.evaluate_strategy_promote_eligibility(
            conn,
            engine_version="strategy-v1.0",
            spec_hash=sh,
            spec_json=spec_json,
            hypothesis_family=fam,
            data_fingerprint=FP_DEV_V12,
            as_of="2026-12-10",
        )
        assert el.eligible is True and el.lineage_peeks_before == 2

        lin_v12_prom = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=spec_json,
            hypothesis_family=fam,
            spec_hash=sh,
            is_new_first_for_hash=False,
        )
        v12_prom = store.insert_strategy_trial(
            conn,
            fields={
                **dict(v12_exp),
                "created_at": "2026-12-03T00:00:00+00:00",
                "mode": "promote_check",
                "oos_end": "2026-12-01",
                "n_sessions_oos": 720,
                "is_first_for_hash": 0,
                "fdr_m": 1,
                "fdr_threshold": 0.10,
                "fdr_pass": 1,
                "oos_pass": 1,
                "oos_peek_count": 3,
                "verdict": "promotable",
                "evidence_grade": "dev_significant_oos_consistent",
                "lineage_json": verify_core.canonical_json(lin_v12_prom),
                "report_json": verify_core.canonical_json(
                    {
                        "verdict": "promotable",
                        "spec_hash": sh,
                        "mode": "promote_check",
                        "hypothesis_family": fam,
                    }
                ),
            },
        )
        conn.commit()
        assert v12_prom["oos_peek_count"] == 3

        # Mixed v1.0 + v1.1 + v1.2 ledger verifies 100% cleanly!
        ok_mix, errs_mix = store.verify_strategy_trial_chain(conn)
        assert ok_mix is True and errs_mix == []
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 3. Pure-Stdlib MinTRL Parity & Causal 4-State Vol Regime Collapse
# ---------------------------------------------------------------------------


def test_pure_stdlib_min_trl_matches_quant_math_exactly():
    strong_rets = [0.0012 + 0.004 * math.sin(i * 0.41) for i in range(1200)]
    weak_rets = [0.00012 + 0.012 * math.sin(i * 0.41) for i in range(500)]
    neg_rets = [-0.0008 + 0.006 * math.sin(i * 0.37) for i in range(500)]
    short_rets = [0.002 + 0.003 * math.sin(i * 0.5) for i in range(120)]

    for series, expected_pass in (
        (strong_rets, True),
        (weak_rets, False),
        (neg_rets, False),
        (short_rets, False),
    ):
        for use_hac in (True, False):
            pure = sv.compute_dev_min_trl(series, use_hac=use_hac)
            ref = qm.compute_min_trl(series, use_hac=use_hac)
            assert pure.passed is ref.sufficient
            assert pure.passed is expected_pass
            if ref.min_trl_sessions is None:
                assert pure.min_trl_sessions is None
            else:
                assert pure.min_trl_sessions is not None
                assert pure.min_trl_sessions == pytest.approx(ref.min_trl_sessions, rel=1e-7)


def test_dev_vol_regime_summary_causal_anti_lookahead_and_collapse_detection():
    dates = _weekdays(date(2016, 1, 4), 1000)
    # Construct deterministic VIX with > 63 sessions in every regime after 252d warmup.
    vix_map: dict[str, float] = {}
    for i, d_str in enumerate(dates):
        if i < 260:
            vix_map[d_str] = 16.0 + (i % 15) * 0.6
        elif i < 420:
            vix_map[d_str] = 12.0
        elif i < 600:
            vix_map[d_str] = 18.0
        elif i < 780:
            vix_map[d_str] = 25.0
        else:
            vix_map[d_str] = 38.0

    bench_a = [0.0004 + 0.008 * math.sin(i * 0.31) for i in range(len(dates))]
    bench_b = [0.5 * r for r in bench_a]
    # Healthy strategy outperforms slightly across all regimes.
    strat_healthy = [bench_b[i] + 0.0003 + 0.001 * math.cos(i * 0.23) for i in range(len(dates))]
    # Collapsing strategy blows up catastrophically during crisis (`i >= 780`, > 63 sessions).
    strat_collapse = list(strat_healthy)
    for i in range(780, len(dates)):
        strat_collapse[i] = bench_b[i] - 0.0025 + 0.0015 * math.sin(i * 0.7)

    healthy_sum = sv.evaluate_dev_vol_regime_summary(
        dates, strat_healthy, bench_b, bench_a, vix_by_date=vix_map
    )
    assert healthy_sum.regime_basis == "vix_hybrid"
    assert healthy_sum.regime_collapse_detected is False
    assert healthy_sum.covered_regimes >= 3

    collapse_sum = sv.evaluate_dev_vol_regime_summary(
        dates, strat_collapse, bench_b, bench_a, vix_by_date=vix_map
    )
    assert collapse_sum.regime_basis == "vix_hybrid"
    assert collapse_sum.regime_collapse_detected is True
    assert collapse_sum.worst_vol_regime_key == "crisis"
    assert collapse_sum.worst_vol_regime_active_cagr_pp is not None
    assert collapse_sum.worst_vol_regime_active_cagr_pp < -15.0
    assert collapse_sum.worst_vol_regime_sharpe is not None
    assert collapse_sum.worst_vol_regime_sharpe < -0.50

    # Anti-lookahead check: prefix [:700] must be 100% invariant to extreme shocks after index 700
    # in BOTH `vix_hybrid` and `asset_rv_percentile` modes.
    cut = 700
    vix_mut = dict(vix_map)
    for d_str in dates[cut:]:
        vix_mut[d_str] = 95.0
    base_prefix_vix = sv.evaluate_dev_vol_regime_summary(
        dates[:cut], strat_healthy[:cut], bench_b[:cut], bench_a[:cut], vix_by_date=vix_map
    )
    mut_prefix_vix = sv.evaluate_dev_vol_regime_summary(
        dates[:cut], strat_healthy[:cut], bench_b[:cut], bench_a[:cut], vix_by_date=vix_mut
    )
    assert base_prefix_vix.to_dict() == mut_prefix_vix.to_dict()

    rv_sum = sv.evaluate_dev_vol_regime_summary(
        dates[:cut], strat_healthy[:cut], bench_b[:cut], bench_a[:cut], vix_by_date=None
    )
    assert rv_sum.regime_basis == "asset_rv_percentile"
    assert rv_sum.regime_collapse_detected is False


# ---------------------------------------------------------------------------
# 4. Pure-Domain `evaluate_dev_risk_hard_gate` Unit Matrix
# ---------------------------------------------------------------------------


def test_pure_domain_evaluate_dev_risk_hard_gate_unit_matrix():
    ok_rep = {
        "n_sessions_dev": 1500,
        "min_trl_sessions": 420.0,
        "min_trl_passed": True,
        "regime_collapse_detected": False,
        "worst_vol_regime_key": "high_vol",
        "worst_vol_regime_active_cagr_pp": 2.1,
    }
    sh = "a" * 64
    fp = "b" * 64

    def _run(
        engine: str,
        scenario_id: str,
        p95_pct: float,
        *,
        split: str = "dev_only",
        valid: bool = True,
        data_fp: str = fp,
        report_engine: str | None = None,
        n_paths: int = 1000,
        horizon_sessions: int = 252,
    ) -> dict[str, Any]:
        return {
            "id": 1,
            "created_at": "2026-12-10T00:00:00+00:00",
            "engine": engine,
            "scenario_id": scenario_id,
            "spec_hash": sh,
            "data_fingerprint": data_fp,
            "split": split,
            "n_paths": n_paths,
            "horizon_sessions": horizon_sessions,
            "report_json": verify_core.canonical_json(
                {
                    "valid": valid,
                    "split": split,
                    "engine": report_engine if report_engine is not None else engine,
                    "scenario_id": scenario_id,
                    "n_paths": n_paths,
                    "horizon_sessions": horizon_sessions,
                    "max_drawdown_pct": {"p95": p95_pct},
                }
            ),
        }

    # 1) MinTRL failure & missing MinTRL fail closed
    passed, code, _, _ = sv.evaluate_dev_risk_hard_gate({**ok_rep, "min_trl_passed": False}, [])
    assert passed is False and code == "dev_min_trl_failed"
    passed_none, code_none, _, _ = sv.evaluate_dev_risk_hard_gate({}, [])
    assert passed_none is False and code_none == "dev_min_trl_failed"

    # 2) Regime collapse failure
    passed, code, _, _ = sv.evaluate_dev_risk_hard_gate(
        {**ok_rep, "regime_collapse_detected": True}, []
    )
    assert passed is False and code == "dev_regime_collapse"

    # 3) Incomplete MC: missing one, full_unsealed, joint_param spoof, wrong regime_stress scenario,
    # invalid report, and stale data_fingerprint all fail with `dev_mc_incomplete`!
    spoofed_runs = [
        _run(
            "block_bootstrap", "stationary_block", 12.0, report_engine="stationary_block_bootstrap"
        ),
        _run(
            "timing_jitter",
            "joint_param_perturbation",
            10.0,
            report_engine="joint_param",
        ),  # spoof!
        _run(
            "regime_stress", "empirical_markov", 14.0, report_engine="regime_markov_stress"
        ),  # wrong scenario!
        _run(
            "regime_stress", "crisis_2x_overweight", 15.0, split="full_unsealed"
        ),  # forbidden split!
        _run("timing_jitter", "timing_friction_jitter", 11.0, valid=False),  # invalid!
        _run("timing_jitter", "timing_friction_jitter", 11.0, data_fp="c" * 64),  # stale fp!
    ]
    passed, code, _, details = sv.evaluate_dev_risk_hard_gate(
        ok_rep,
        spoofed_runs,
        expected_spec_hash=sh,
        accepted_data_fingerprints=(fp,),
    )
    assert passed is False and code == "dev_mc_incomplete"
    assert set(details["missing_mc_runs"]) == {
        "timing_jitter",
        "regime_stress(crisis_2x_overweight)",
    }

    # 4) Worst P95 MaxDD exceeded (`31.0% > 25.0%`) & custom limit (`21.0% > 20.0%`)
    bad_dd_runs = [
        _run(
            "block_bootstrap", "stationary_block", 14.0, report_engine="stationary_block_bootstrap"
        ),
        _run(
            "timing_jitter", "timing_friction_jitter", 16.0, report_engine="timing_friction_jitter"
        ),
        _run("regime_stress", "crisis_2x_overweight", 31.0, report_engine="regime_markov_stress"),
    ]
    passed, code, reason, details = sv.evaluate_dev_risk_hard_gate(
        ok_rep,
        bad_dd_runs,
        max_tolerable_dd_frac=0.25,
        expected_spec_hash=sh,
        accepted_data_fingerprints=(fp,),
    )
    assert passed is False and code == "dev_worst_dd_exceeded"
    assert reason is not None and "31.00%" in reason and "25.00%" in reason
    assert details["worst_mc_engine"] == "regime_stress"
    assert details["worst_mc_mdd_p95_frac"] == pytest.approx(0.31)

    # 5) Exact unit normalization: low 0.4% drawdown (<= 1.0%) must be 0.004 frac, NOT 40%!
    # And exact boundary 25.0% <= 0.25 passes!
    boundary_runs = [
        _run(
            "block_bootstrap", "stationary_block", 0.4, report_engine="stationary_block_bootstrap"
        ),
        _run(
            "timing_jitter", "timing_friction_jitter", 12.5, report_engine="timing_friction_jitter"
        ),
        _run("regime_stress", "crisis_2x_overweight", 25.0, report_engine="regime_markov_stress"),
    ]
    passed, code, reason, details = sv.evaluate_dev_risk_hard_gate(
        ok_rep,
        boundary_runs,
        max_tolerable_dd_frac=0.25,
        expected_spec_hash=sh,
        accepted_data_fingerprints=(fp,),
    )
    assert passed is True and code is None and reason is None
    assert details["matched_mc_runs"]["block_bootstrap"]["mdd_p95_frac"] == pytest.approx(0.004)
    assert details["worst_mc_mdd_p95_frac"] == pytest.approx(0.25)

    # Same runs fail when custom strategy `max_tolerable_dd_frac = 0.20`.
    passed_tight, code_tight, _, _ = sv.evaluate_dev_risk_hard_gate(
        ok_rep,
        boundary_runs,
        max_tolerable_dd_frac=0.20,
        expected_spec_hash=sh,
        accepted_data_fingerprints=(fp,),
    )
    assert passed_tight is False and code_tight == "dev_worst_dd_exceeded"


# ---------------------------------------------------------------------------
# 5. HTTP End-to-End `promote-check` Gate Enforcement & 0-OOS-Peek Guarantee
# ---------------------------------------------------------------------------


def test_http_promote_check_blocks_incomplete_mc_and_excess_dd_with_zero_oos_peeks_then_passes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("TB_HUMAN_TOKEN", "human-secret-d2-token")
    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-secret-d2-token")
    monkeypatch.setenv("TB_OOS_PEEK_POLICY", "human_only")

    db_path = tmp_path / "d2_e2e.sqlite"
    _, _ = _seed_d2_db(db_path)
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    human_headers = {
        "Authorization": "Bearer human-secret-d2-token",
        "X-TB-Actor": "human",
    }
    agent_headers = {
        "Authorization": "Bearer agent-secret-d2-token",
        "X-TB-Actor": "agent",
    }

    # Confirm OpenAPI schema parity stays 100% untouched.
    repo_root = Path(__file__).resolve().parents[2]
    assert app.openapi() == json.loads((repo_root / "openapi.json").read_text())

    client = _make_client(db_path, now=now)
    try:
        spec_dict = _sample_spec_dict(
            symbol="ETF_D2_A",
            window=20,
            risk_limits={"max_tolerable_dd_pct": 0.25},
        )
        r_create = client.post(
            "/api/strategies",
            json={"key": "d2_trend_etf_a", "spec": spec_dict},
            headers=agent_headers,
        )
        assert r_create.status_code == 201, r_create.text
        strat = r_create.json()
        assert strat["definition"]["risk_limits"] == {"max_tolerable_dd_pct": 0.25}

        # Step 1: Explore passes Dev and persists MinTRL + causal 4-state vol regime summary.
        r_exp = client.post(
            "/api/strategies/trials",
            json={"strategy_id": strat["id"], "mode": "explore", "actor": "agent"},
            headers=agent_headers,
        )
        assert r_exp.status_code == 200, r_exp.text
        exp_trial = r_exp.json()["trial"]
        assert exp_trial["protocol_version"] == "strategy-proto-v1.2"
        assert exp_trial["verdict"] == "pass_dev"
        assert exp_trial["oos_peek_count"] == 0
        exp_rep = exp_trial["report"]
        assert exp_rep["min_trl_passed"] is True
        assert exp_rep["min_trl_sessions"] is not None
        assert exp_rep["regime_collapse_detected"] is False
        assert exp_rep["max_tolerable_dd_pct"] == pytest.approx(0.25)

        # Step 2: Without Dev MC runs, promote_eligible is False (`dev_mc_incomplete`) and
        # `promote_check` returns HTTP 409 while spending ZERO OOS peeks!
        s_pre = client.get(f"/api/strategies/{strat['id']}").json()
        assert s_pre["promote_eligible"] is False
        assert s_pre["promote_block_code"] == "dev_mc_incomplete"
        assert s_pre["lineage_peeks_used"] == 0

        r_block_mc = client.post(
            "/api/strategies/trials",
            json={"strategy_id": strat["id"], "mode": "promote_check", "actor": "human"},
            headers=human_headers,
        )
        assert r_block_mc.status_code == 409, r_block_mc.text
        assert "block_bootstrap" in r_block_mc.json()["detail"]
        assert "crisis_2x_overweight" in r_block_mc.json()["detail"]

        # Verify ZERO OOS peeks consumed and ZERO new rows appended to `strategy_trials`!
        trials_after_mc_block = client.get("/api/strategies/trials").json()["trials"]
        assert len(trials_after_mc_block) == 1
        assert trials_after_mc_block[0]["oos_peek_count"] == 0

        # Step 3: Seed all 3 Dev MC runs with `regime_stress(crisis_2x_overweight)` P95 MaxDD=31.0%
        # (> 25.0% limit) -> blocked (`409` / `dev_worst_dd_exceeded`), STILL ZERO OOS peeks!
        conn = connect(db_path)
        try:
            _seed_sim_run(
                conn,
                engine="block_bootstrap",
                scenario_id="stationary_block",
                spec_hash=strat["spec_hash"],
                data_fingerprint=exp_trial["data_fingerprint"],
                mdd_p95_pct=12.0,
                strategy_id=strat["id"],
                created_at="2026-12-10T08:00:00+00:00",
            )
            _seed_sim_run(
                conn,
                engine="timing_jitter",
                scenario_id="timing_friction_jitter",
                spec_hash=strat["spec_hash"],
                data_fingerprint=exp_trial["data_fingerprint"],
                mdd_p95_pct=14.0,
                strategy_id=strat["id"],
                created_at="2026-12-10T08:01:00+00:00",
            )
            _seed_sim_run(
                conn,
                engine="regime_stress",
                scenario_id="crisis_2x_overweight",
                spec_hash=strat["spec_hash"],
                data_fingerprint=exp_trial["data_fingerprint"],
                mdd_p95_pct=31.0,
                strategy_id=strat["id"],
                created_at="2026-12-10T08:02:00+00:00",
            )
            conn.commit()
        finally:
            conn.close()

        s_bad_dd = client.get(f"/api/strategies/{strat['id']}").json()
        assert s_bad_dd["promote_eligible"] is False
        assert s_bad_dd["promote_block_code"] == "dev_worst_dd_exceeded"
        assert s_bad_dd["lineage_peeks_used"] == 0

        r_block_dd = client.post(
            "/api/strategies/trials",
            json={"strategy_id": strat["id"], "mode": "promote_check", "actor": "human"},
            headers=human_headers,
        )
        assert r_block_dd.status_code == 409, r_block_dd.text
        assert "31.00%" in r_block_dd.json()["detail"]
        assert "25.00%" in r_block_dd.json()["detail"]
        assert len(client.get("/api/strategies/trials").json()["trials"]) == 1

        # Step 4: Run all 3 REAL Dev MC simulations via `POST /api/simulations` (newer timestamp
        # 2026-12-10T12:00:00+00:00 supersedes the seeded 31% stress run, and verifies exact
        # `bt.data_hash` <-> `accepted_sim_data_fingerprints` bridge!).
        for mc_req in (
            {
                "strategy_id": strat["id"],
                "method": "block_bootstrap",
                "split": "dev_only",
                "n_paths": 1000,
                "save": True,
            },
            {
                "strategy_id": strat["id"],
                "method": "timing_jitter",
                "split": "dev_only",
                "n_paths": 1000,
                "save": True,
            },
            {
                "strategy_id": strat["id"],
                "method": "regime_stress",
                "scenario": "crisis_2x_overweight",
                "split": "dev_only",
                "n_paths": 1000,
                "save": True,
            },
        ):
            r_mc = client.post("/api/simulations", json=mc_req, headers=agent_headers)
            assert r_mc.status_code == 200, r_mc.text
            mc_body = r_mc.json()
            assert mc_body["split"] == "dev_only"
            assert mc_body["saved"] is True
            assert mc_body["report"]["max_drawdown_pct"]["p95"] <= 25.0

        s_ready = client.get(f"/api/strategies/{strat['id']}").json()
        assert s_ready["promote_eligible"] is True
        assert s_ready["promote_block_code"] is None
        assert s_ready["lineage_peeks_used"] == 0

        # Step 5: Human promote-check now unseals OOS cleanly -> promotable (peek #1)!
        r_prom_chk = client.post(
            "/api/strategies/trials",
            json={"strategy_id": strat["id"], "mode": "promote_check", "actor": "human"},
            headers=human_headers,
        )
        assert r_prom_chk.status_code == 200, r_prom_chk.text
        prom_trial = r_prom_chk.json()["trial"]
        assert prom_trial["verdict"] == "promotable"
        assert prom_trial["oos_peek_count"] == 1
        assert prom_trial["evidence_grade"] == "dev_significant_oos_consistent"

        # Ledger chain integrity remains 100% intact!
        list_trials = client.get("/api/strategies/trials").json()
        assert list_trials["chain_valid"] is True
        assert list_trials["chain_errors"] == []
    finally:
        app.dependency_overrides.clear()


def test_http_promote_check_blocks_min_trl_failed_and_regime_collapse_with_zero_oos_peeks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("TB_HUMAN_TOKEN", "human-secret-d2-token")
    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-secret-d2-token")
    monkeypatch.setenv("TB_OOS_PEEK_POLICY", "human_only")

    db_path = tmp_path / "d2_trl_regime.sqlite"
    _, _ = _seed_d2_db(db_path)
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    human_headers = {
        "Authorization": "Bearer human-secret-d2-token",
        "X-TB-Actor": "human",
    }
    agent_headers = {
        "Authorization": "Bearer agent-secret-d2-token",
        "X-TB-Actor": "agent",
    }

    client = _make_client(db_path, now=now)
    try:
        cases = [
            (
                "d2_min_trl_fail",
                "ETF_D2_B",
                {
                    "n_sessions_dev": 1500,
                    "min_trl_sessions": 4200.0,
                    "min_trl_passed": False,
                    "regime_collapse_detected": False,
                },
                "dev_min_trl_failed",
                "MinTRL",
            ),
            (
                "d2_regime_collapse",
                "ETF_D2_C",
                {
                    "n_sessions_dev": 1500,
                    "min_trl_sessions": 420.0,
                    "min_trl_passed": True,
                    "regime_collapse_detected": True,
                    "worst_vol_regime_key": "crisis",
                    "worst_vol_regime_active_cagr_pp": -24.5,
                },
                "dev_regime_collapse",
                "塌陷",
            ),
        ]
        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

        for idx, (skey, sym, risk_fields, expected_code, expected_substr) in enumerate(
            cases, start=1
        ):
            spec_dict = _sample_spec_dict(symbol=sym, window=20)
            r_cr = client.post(
                "/api/strategies",
                json={"key": skey, "spec": spec_dict},
                headers=agent_headers,
            )
            assert r_cr.status_code == 201, r_cr.text
            strat = r_cr.json()
            parsed = sp.parse_strategy_spec(spec_dict)
            spec_json_str = json.dumps(strat_screen.spec_to_full_dict(parsed), ensure_ascii=False)
            fam = f"strategy:risk_adjusted:{sym}"

            # Insert valid hash-chained `pass_dev` explore row with failing MinTRL/regime collapse
            # PLUS all 3 passing Dev MC runs to isolate the exact target gate!
            conn = connect(db_path)
            try:
                dev_end, _ = strat_screen._compute_dev_cutoff_from_bars(conn, parsed)
                dev_bundle, _, _ = strat_screen.load_strategy_market_bundle(
                    conn,
                    parsed,
                    max_bar_date_exclusive=verify_core.FINAL_OOS_START,
                    event_cutoff=dev_end,
                )
                dev_fp = sv.compute_strategy_data_fingerprint(
                    parsed,
                    dev_bundle,
                    oos_start=verify_core.FINAL_OOS_START,
                    dev_end_date=dev_end,
                )
                lin = store.compute_strategy_lineage_snapshot(
                    conn,
                    spec_json=spec_json_str,
                    hypothesis_family=fam,
                    spec_hash=strat["spec_hash"],
                    is_new_first_for_hash=True,
                )
                rep_obj = {
                    "verdict": "pass_dev",
                    "spec_hash": strat["spec_hash"],
                    "mode": "explore",
                    "hypothesis_family": fam,
                    "data_fingerprint": dev_fp,
                    "dev_pass": True,
                    "p_family": 0.005,
                    **risk_fields,
                }
                store.insert_strategy_trial(
                    conn,
                    fields={
                        "created_at": f"2026-12-10T0{idx}:00:00+00:00",
                        "engine_version": "strategy-v1.0",
                        "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
                        "spec_hash": strat["spec_hash"],
                        "spec_json": spec_json_str,
                        "hypothesis_family": fam,
                        "objective_enum": "risk_adjusted",
                        "mode": "explore",
                        "actor": "agent",
                        "actor_id": "d2-tester",
                        "strategy_id": strat["id"],
                        "data_fingerprint": dev_fp,
                        "data_tier": "tradeable_etf",
                        "survivorship_unverified": 0,
                        "dev_start": "2016-06-01",
                        "dev_end": dev_end,
                        "oos_start": verify_core.FINAL_OOS_START,
                        "oos_end": None,
                        "n_sessions_dev": 1500,
                        "n_sessions_oos": None,
                        "stat_obs": 0.75,
                        "p_value": 0.005,
                        "n_perm": 5000,
                        "perm_seed": f"seed-d2-{idx}",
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
                        "python_version": py_ver,
                        "report_json": verify_core.canonical_json(rep_obj),
                    },
                )
                for eng_name, scen_id in (
                    ("block_bootstrap", "stationary_block"),
                    ("timing_jitter", "timing_friction_jitter"),
                    ("regime_stress", "crisis_2x_overweight"),
                ):
                    _seed_sim_run(
                        conn,
                        engine=eng_name,
                        scenario_id=scen_id,
                        spec_hash=strat["spec_hash"],
                        data_fingerprint=dev_fp,
                        mdd_p95_pct=11.0,
                        strategy_id=strat["id"],
                    )
                conn.commit()
            finally:
                conn.close()

            s_info = client.get(f"/api/strategies/{strat['id']}").json()
            assert s_info["promote_eligible"] is False
            assert s_info["promote_block_code"] == expected_code
            assert s_info["lineage_peeks_used"] == 0

            r_prom = client.post(
                "/api/strategies/trials",
                json={"strategy_id": strat["id"], "mode": "promote_check", "actor": "human"},
                headers=human_headers,
            )
            assert r_prom.status_code == 409, r_prom.text
            assert expected_substr in r_prom.json()["detail"]

            # Confirm ZERO OOS peeks spent on this strategy's family!
            s_after = client.get(f"/api/strategies/{strat['id']}").json()
            assert s_after["lineage_peeks_used"] == 0
    finally:
        app.dependency_overrides.clear()
