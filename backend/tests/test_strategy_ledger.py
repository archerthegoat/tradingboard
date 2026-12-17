"""Tamper-proof Migration #20 `strategies` & `strategy_trials` ledger tests (v3.3-p2b)."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import sys
from datetime import date, timedelta

import pytest

from app import db
from app.data import store
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain.bars import Bar

HASH_E1 = "a" * 64
HASH_E2 = "b" * 64
FP_DEV_1 = "f" * 64
FP_DEV_2 = "e" * 64


def _make_price_spec(
    *,
    symbol: str = "SPY",
    window: int = 20,
    objective: sp.ObjectiveEnum = "risk_adjusted",
) -> tuple[sp.StrategySpec, str]:
    raw = {
        "schema_version": "strategy/1",
        "name": f"Synth Price {symbol} {window}",
        "description": "Synthetic price trend spec for ledger tests",
        "category": "trend_following",
        "objective_enum": objective,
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
        "selection": {},
        "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": {"mode": "none"},
        "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
    }
    parsed = sp.parse_strategy_spec(raw)
    return parsed, json.dumps(raw, sort_keys=True, separators=(",", ":"))


def _make_event_combo_spec(
    *,
    event_key: str,
    event_spec_hash: str,
    symbol: str = "SPY",
    window: int = 20,
    objective: sp.ObjectiveEnum = "risk_adjusted",
) -> tuple[sp.StrategySpec, str]:
    raw = {
        "schema_version": "strategy/1",
        "name": f"Synth Event Combo {event_key}",
        "description": "Synthetic event combo spec for ledger lineage tests",
        "category": "event_composition",
        "objective_enum": objective,
        "return_basis": "total_return",
        "universe": {"symbols": [symbol]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "combine",
                "op": "and",
                "children": [
                    {
                        "type": "primitive",
                        "kind": "close_above_sma",
                        "symbol": symbol,
                        "window": window,
                    },
                    {
                        "type": "primitive",
                        "kind": "event_ref",
                        "event_key": event_key,
                        "event_version": "v1",
                        "event_spec_hash": event_spec_hash,
                        "events_version": "v2.1",
                        "hold_days": 15,
                    },
                ],
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "selection": {},
        "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": {"mode": "none"},
        "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
    }
    parsed = sp.parse_strategy_spec(raw)
    return parsed, json.dumps(raw, sort_keys=True, separators=(",", ":"))


SPEC_S1, SPEC_JSON_S1 = _make_price_spec(symbol="SPY", window=20, objective="risk_adjusted")
SPEC_S2, SPEC_JSON_S2 = _make_price_spec(symbol="QQQ", window=30, objective="drawdown")
SPEC_E1, SPEC_JSON_E1 = _make_event_combo_spec(event_key="synth_vol_inv", event_spec_hash=HASH_E1)
SPEC_E2, SPEC_JSON_E2 = _make_event_combo_spec(event_key="synth_credit", event_spec_hash=HASH_E2)


@pytest.fixture()
def conn() -> sqlite3.Connection:
    c = db.connect(":memory:")
    yield c
    c.close()


def _insert_event_trial_row(
    conn: sqlite3.Connection,
    *,
    spec_hash: str,
    family: str,
    mode: str,
    verdict: str,
    dev_pass: int | None,
    fdr_pass: int | None,
    oos_pass: int | None,
    oos_peek_count: int,
    p_value: float = 0.005,
    is_first_for_hash: int = 1,
    oos_end: str | None = "2024-06-30",
    events_version: str = "v2.1",
) -> sqlite3.Row:
    rep = {
        "verdict": verdict,
        "spec_hash": spec_hash,
        "mode": mode,
        "hypothesis_family": family,
        "n_sessions_dev": 3000,
        "min_trl_sessions": 420.0,
        "min_trl_passed": True,
        "regime_collapse_detected": False,
    }
    return store.insert_event_trial(
        conn,
        fields={
            "created_at": "2026-12-01T00:00:00+00:00",
            "events_version": events_version,
            "spec_hash": spec_hash,
            "spec_json": "{}",
            "hypothesis_family": family,
            "mode": mode,
            "actor": "human",
            "actor_id": "tester",
            "event_id": None,
            "data_fingerprint": "d" * 64,
            "dev_start": "2010-01-04",
            "dev_end": "2022-11-30",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": oos_end,
            "primary_horizon": 63,
            "direction": -1,
            "n_episodes_dev": 12,
            "n_episodes_oos": 5 if mode == "promote_check" else None,
            "stat_obs": 3.5,
            "p_value": p_value,
            "n_perm": 5000,
            "perm_seed": "seed-ev",
            "is_first_for_hash": is_first_for_hash,
            "fdr_m": 1 if mode == "promote_check" else None,
            "fdr_threshold": 0.10 if mode == "promote_check" else None,
            "fdr_pass": fdr_pass,
            "dev_pass": dev_pass,
            "oos_pass": oos_pass,
            "oos_peek_count": oos_peek_count,
            "verdict": verdict,
            "report_json": verify_core.canonical_json(rep),
        },
    )


def _build_strategy_trial_fields(
    conn: sqlite3.Connection,
    *,
    spec: sp.StrategySpec = SPEC_S1,
    spec_json: str = SPEC_JSON_S1,
    family: str = "strategy:risk_adjusted:EQUITY_SPX",
    mode: str = "explore",
    verdict: str = "pass_dev",
    dev_pass: int | None = 1,
    fdr_pass: int | None = None,
    oos_pass: int | None = None,
    fdr_m: int | None = None,
    fdr_threshold: float | None = None,
    p_value: float | None = 0.004,
    is_first_for_hash: int = 1,
    data_fingerprint: str = FP_DEV_1,
    data_tier: str = "tradeable_etf",
    survivorship_unverified: int = 0,
    evidence_grade: str | None = None,
    oos_start: str = verify_core.FINAL_OOS_START,
    oos_scored_start: str | None = None,
    oos_end: str | None = None,
    engine_version: str = "strategy-v1.0",
    protocol_version: str = sp.STRATEGY_PROTOCOL_VERSION,
    strategy_id: int | None = None,
    bypass_lineage_family_check: bool = False,
) -> dict:
    spec_hash = spec.spec_hash()
    if bypass_lineage_family_check:
        lineage = {
            "refs": [],
            "event_trials_watermark_id": 0,
            "event_trials_head_hash": None,
            "event_families": [],
            "strategy_family_trials_incl": 1,
            "strategy_family_peeks_before": 0,
            "n_trials_lineage": 1,
            "lineage_peeks_before": 0,
            "oos_scored_start": oos_scored_start or oos_start,
            "embargo_sessions": sp.effective_embargo_sessions(spec),
        }
    else:
        lineage = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=spec_json,
            hypothesis_family=family,
            protocol_version=protocol_version,
            spec_hash=spec_hash,
            oos_start=oos_start,
            oos_scored_start=oos_scored_start,
            is_new_first_for_hash=(is_first_for_hash == 1 and p_value is not None),
        )
    consumed = 1 if (mode == "promote_check" and dev_pass == 1 and fdr_pass == 1) else 0
    oos_peek_count = int(lineage["lineage_peeks_before"]) + consumed
    rep = {
        "verdict": verdict,
        "spec_hash": spec_hash,
        "mode": mode,
        "hypothesis_family": family,
        "n_sessions_dev": 3000,
        "min_trl_sessions": 420.0,
        "min_trl_passed": True,
        "regime_collapse_detected": False,
    }
    return {
        "created_at": "2026-12-10T00:00:00+00:00",
        "engine_version": engine_version,
        "protocol_version": protocol_version,
        "spec_hash": spec_hash,
        "spec_json": spec_json,
        "hypothesis_family": family,
        "objective_enum": spec.objective_enum,
        "mode": mode,
        "actor": "human",
        "actor_id": "tester",
        "strategy_id": strategy_id,
        "data_fingerprint": data_fingerprint,
        "data_tier": data_tier,
        "survivorship_unverified": survivorship_unverified,
        "dev_start": "2010-01-04",
        "dev_end": "2022-11-30",
        "oos_start": oos_start,
        "oos_end": oos_end,
        "n_sessions_dev": 3000,
        "n_sessions_oos": 600 if mode == "promote_check" else None,
        "stat_obs": 0.85,
        "p_value": p_value,
        "n_perm": 5000,
        "perm_seed": "seed-st",
        "is_first_for_hash": is_first_for_hash,
        "fdr_m": fdr_m,
        "fdr_threshold": fdr_threshold,
        "fdr_pass": fdr_pass,
        "dev_pass": dev_pass,
        "oos_pass": oos_pass,
        "oos_peek_count": oos_peek_count,
        "verdict": verdict,
        "evidence_grade": evidence_grade,
        "lineage_json": verify_core.canonical_json(lineage),
        "python_version": (
            f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        ),
        "report_json": verify_core.canonical_json(rep),
    }


def _raw_insert_strategy_trial(conn: sqlite3.Connection, fields: dict) -> None:
    """Bypass `insert_strategy_trial` pre-validation via raw SQL (to test DDL + chain defense)."""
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
    conn.execute(f"INSERT INTO strategy_trials ({', '.join(cols)}) VALUES ({placeholders})", values)


def _seed_passing_dev_mc_runs(
    conn: sqlite3.Connection,
    *,
    spec_hash: str,
    data_fingerprint: str,
    strategy_id: int | None = None,
    mdd_p95_pct: float = 14.0,
) -> None:
    """Seed the 3 required passing Dev MC runs (`strategy-proto-v1.2` pre-OOS hard gate)."""
    for idx, (eng_name, scen_id) in enumerate(
        (
            ("block_bootstrap", "stationary_block"),
            ("timing_jitter", "timing_friction_jitter"),
            ("regime_stress", "crisis_2x_overweight"),
        ),
        start=1,
    ):
        store.save_simulation_run(
            conn,
            created_at=f"2026-12-09T00:0{idx}:00+00:00",
            mc_version="mc-v1.0",
            engine=eng_name,
            scenario_id=scen_id,
            strategy_id=strategy_id,
            event_id=None,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint,
            config_hash=hashlib.sha256(
                f"{spec_hash}:{data_fingerprint}:{eng_name}:{scen_id}".encode()
            ).hexdigest(),
            mc_seed=f"seed-{eng_name}-{idx}",
            split="dev_only",
            n_paths=1000,
            horizon_sessions=504,
            actor="agent",
            actor_id="tester",
            report_json=verify_core.canonical_json(
                {
                    "valid": True,
                    "split": "dev_only",
                    "engine": eng_name,
                    "scenario_id": scen_id,
                    "max_drawdown_pct": {"p95": mdd_p95_pct},
                }
            ),
        )


def _seed_promotable_trial(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    spec_json: str,
    family: str,
    *,
    fdr_m: int = 1,
) -> None:
    store.insert_strategy_trial(
        conn,
        fields=_build_strategy_trial_fields(
            conn,
            spec=spec,
            spec_json=spec_json,
            family=family,
            mode="explore",
            verdict="pass_dev",
            dev_pass=1,
            is_first_for_hash=1,
        ),
    )
    store.insert_strategy_trial(
        conn,
        fields=_build_strategy_trial_fields(
            conn,
            spec=spec,
            spec_json=spec_json,
            family=family,
            mode="promote_check",
            verdict="promotable",
            dev_pass=1,
            fdr_pass=1,
            oos_pass=1,
            fdr_m=fdr_m,
            fdr_threshold=0.10,
            is_first_for_hash=0,
            oos_end="2026-12-01",
            evidence_grade="dev_significant_oos_consistent",
        ),
    )
    conn.commit()


def test_migration_20_idempotent_and_event_trials_sql_byte_identical():
    """Migration #20 leaves `event_trials` table & trigger SQL 100% byte-identical."""
    c_pre = sqlite3.connect(":memory:")
    c_pre.row_factory = sqlite3.Row
    c_pre.executescript(db.SCHEMA.read_text())
    for i, script in enumerate(db.MIGRATIONS[:19], start=1):
        c_pre.executescript(f"BEGIN; {script} PRAGMA user_version = {i}; COMMIT;")
    pre_sql = list(
        c_pre.execute(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE tbl_name = 'event_trials' AND type IN ('table', 'trigger') ORDER BY type, name"
        )
    )
    pre_snapshot = [(r[0], r[1], r[2]) for r in pre_sql]

    db._ensure_schema(c_pre, memory=True)
    db._ensure_schema(c_pre, memory=True)
    assert c_pre.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    assert len(db.MIGRATIONS) >= 20

    post_sql = list(
        c_pre.execute(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE tbl_name = 'event_trials' AND type IN ('table', 'trigger') ORDER BY type, name"
        )
    )
    assert [(r[0], r[1], r[2]) for r in post_sql] == pre_snapshot
    ok, errs = store.verify_strategy_trial_chain(c_pre)
    assert ok is True and errs == []
    c_pre.close()


def test_strategies_immutability_ledger_guard_and_one_promoted_per_key_index(
    conn: sqlite3.Connection,
):
    # Mismatched `definition_json` vs `spec_hash` or invalid JSON MUST fail closed.
    with pytest.raises(ValueError, match="strategy_spec_hash_mismatch"):
        store.create_strategy_version(
            conn,
            key="evil_mismatch",
            spec_hash=SPEC_S1.spec_hash(),
            definition_json=SPEC_JSON_S2,
            created_at="2026-12-01T00:00:00+00:00",
            status="draft",
        )
    with pytest.raises(sp.StrategySpecError):
        store.create_strategy_version(
            conn,
            key="evil_bad_json",
            spec_hash=SPEC_S1.spec_hash(),
            definition_json="not json",
            created_at="2026-12-01T00:00:00+00:00",
            status="draft",
        )

    # Promoting without a verified `promotable` ledger row MUST fail closed (store AND raw SQL!).
    with pytest.raises(ValueError, match="strategy_promote_requires_promotable_trial"):
        store.create_strategy_version(
            conn,
            key="synth_trend_v1",
            spec_hash=SPEC_S1.spec_hash(),
            definition_json=SPEC_JSON_S1,
            created_at="2026-12-01T00:00:00+00:00",
            status="promoted",
        )
    s1 = store.create_strategy_version(
        conn,
        key="synth_trend_v1",
        spec_hash=SPEC_S1.spec_hash(),
        definition_json=SPEC_JSON_S1,
        created_at="2026-12-01T00:00:00+00:00",
        status="draft",
    )
    s2 = store.create_strategy_version(
        conn,
        key="synth_trend_v1",
        spec_hash=SPEC_S2.spec_hash(),
        definition_json=SPEC_JSON_S2,
        created_at="2026-12-02T00:00:00+00:00",
        status="draft",
    )
    conn.commit()
    assert s1["version"] == 1 and s2["version"] == 2

    with pytest.raises(ValueError, match="strategy_promote_requires_promotable_trial"):
        store.update_strategy_status(conn, int(s1["id"]), "promoted", "2026-12-03T00:00:00+00:00")

    # Raw SQL promotion without ledger backing, REPLACE, DELETE, and spec mutation ALL abort!
    with pytest.raises(sqlite3.IntegrityError, match="verified promotable trial"):
        conn.execute("UPDATE strategies SET status = 'promoted' WHERE id = ?", (s1["id"],))
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="verified promotable trial"):
        conn.execute(
            "INSERT INTO strategies (key, version, spec_hash, status, definition_json, "
            "latest_report_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
            (
                "raw_evil",
                1,
                SPEC_S1.spec_hash(),
                "promoted",
                SPEC_JSON_S1,
                "2026-12-01T00:00:00+00:00",
                "2026-12-01T00:00:00+00:00",
            ),
        )
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="REPLACE is forbidden"):
        conn.execute(
            "INSERT OR REPLACE INTO strategies (id, key, version, spec_hash, status, "
            "definition_json, latest_report_json, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)",
            (
                int(s1["id"]),
                "synth_trend_v1",
                1,
                SPEC_S1.spec_hash(),
                "draft",
                SPEC_JSON_S2,
                "2026-12-01T00:00:00+00:00",
                "2026-12-01T00:00:00+00:00",
            ),
        )
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="unpublish instead of delete"):
        conn.execute("DELETE FROM strategies WHERE id = ?", (s1["id"],))
    conn.rollback()

    # Mutating immutable identity/definition columns on `strategies` MUST abort via trigger.
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(
            "UPDATE strategies SET definition_json = '{}' WHERE id = ?",
            (s1["id"],),
        )
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(
            "UPDATE strategies SET spec_hash = ? WHERE id = ?",
            ("9" * 64, s1["id"]),
        )
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute("UPDATE strategies SET id = 99 WHERE id = ?", (s1["id"],))
    conn.rollback()
    # SQLite rowid aliases (`rowid`, `oid`, `_rowid_`) MUST NOT bypass
    # `trg_strategies_immutable_spec` or trigger `UPDATE OR REPLACE` silent deletion!
    for alias in ("rowid", "oid", "_rowid_"):
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(f"UPDATE strategies SET {alias} = 99 WHERE id = ?", (s1["id"],))
        conn.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(
            "UPDATE OR REPLACE strategies SET rowid = ? WHERE id = ?",
            (s2["id"], s1["id"]),
        )
    conn.rollback()
    assert store.get_strategy(conn, int(s1["id"])) is not None
    assert store.get_strategy(conn, int(s2["id"])) is not None
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(
            "UPDATE strategies SET created_at = '2020-01-01T00:00:00+00:00' WHERE id = ?",
            (s1["id"],),
        )
    conn.rollback()

    # Seed verified `promotable` trials for both S1 and S2 (different families).
    _seed_promotable_trial(
        conn, SPEC_S1, SPEC_JSON_S1, "strategy:risk_adjusted:EQUITY_SPX", fdr_m=1
    )
    _seed_promotable_trial(conn, SPEC_S2, SPEC_JSON_S2, "strategy:drawdown:QQQ", fdr_m=2)

    s1_prom = store.update_strategy_status(
        conn, int(s1["id"]), "promoted", "2026-12-03T00:00:00+00:00"
    )
    conn.commit()
    assert s1_prom is not None and s1_prom["status"] == "promoted"

    # Second promoted row for same key MUST abort (normal UPDATE, UPDATE OR REPLACE, and
    # INSERT OR REPLACE must NEVER delete v1 via partial unique index conflict!).
    with pytest.raises(sqlite3.IntegrityError):
        store.update_strategy_status(conn, int(s2["id"]), "promoted", "2026-12-03T00:00:00+00:00")
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="another version is promoted"):
        conn.execute(
            "UPDATE OR REPLACE strategies SET status = 'promoted' WHERE id = ?",
            (s2["id"],),
        )
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="REPLACE is forbidden"):
        conn.execute(
            "INSERT OR REPLACE INTO strategies (key, version, spec_hash, status, "
            "definition_json, latest_report_json, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
            (
                "synth_trend_v1",
                3,
                SPEC_S2.spec_hash(),
                "promoted",
                SPEC_JSON_S2,
                "2026-12-04T00:00:00+00:00",
                "2026-12-04T00:00:00+00:00",
            ),
        )
    conn.rollback()
    assert store.get_strategy(conn, int(s1["id"])) is not None

    # After unpublishing v1, v2 can be promoted cleanly.
    store.update_strategy_status(conn, int(s1["id"]), "unpublished", "2026-12-03T00:00:00+00:00")
    s2_prom = store.update_strategy_status(
        conn, int(s2["id"]), "promoted", "2026-12-03T00:00:00+00:00"
    )
    conn.commit()
    assert s2_prom is not None and s2_prom["status"] == "promoted"


def test_four_triggers_and_table_checks_and_tamper_detection(conn: sqlite3.Connection):
    f1 = _build_strategy_trial_fields(conn)
    row1 = store.insert_strategy_trial(conn, fields=f1)
    conn.commit()
    ok, errs = store.verify_strategy_trial_chain(conn)
    assert ok is True and errs == []

    # 1) UPDATE aborts
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE strategy_trials SET verdict = 'fail_dev' WHERE id = ?", (row1["id"],))
    conn.rollback()

    # 2) DELETE aborts
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM strategy_trials WHERE id = ?", (row1["id"],))
    conn.rollback()

    # 3) Explicit id aborts
    cols = (*store._STRATEGY_TRIAL_HASH_COLUMNS, "prev_row_hash", "row_hash")
    f2 = _build_strategy_trial_fields(
        conn, spec=SPEC_S2, spec_json=SPEC_JSON_S2, family="strategy:drawdown:QQQ"
    )
    bad_hash = store.compute_strategy_trial_row_hash(str(row1["row_hash"]), f2)
    with pytest.raises(sqlite3.IntegrityError, match="explicit id is forbidden"):
        conn.execute(
            f"INSERT INTO strategy_trials (id, {', '.join(cols)}) "
            f"VALUES (99, {', '.join('?' for _ in cols)})",
            [f2[c] for c in store._STRATEGY_TRIAL_HASH_COLUMNS] + [str(row1["row_hash"]), bad_hash],
        )
    conn.rollback()

    # 4) INSERT OR REPLACE aborts
    with pytest.raises(sqlite3.IntegrityError, match="REPLACE is forbidden"):
        conn.execute(
            f"INSERT OR REPLACE INTO strategy_trials (id, {', '.join(cols)}) "
            f"VALUES (?, {', '.join('?' for _ in cols)})",
            [int(row1["id"])]
            + [f1[c] for c in store._STRATEGY_TRIAL_HASH_COLUMNS]
            + [None, str(row1["row_hash"])],
        )
    conn.rollback()

    # 5) Bad prev_row_hash aborts
    with pytest.raises(sqlite3.IntegrityError, match="hash chain mismatch"):
        conn.execute(
            f"INSERT INTO strategy_trials ({', '.join(cols)}) "
            f"VALUES ({', '.join('?' for _ in cols)})",
            [f2[c] for c in store._STRATEGY_TRIAL_HASH_COLUMNS] + ["0" * 64, "9" * 64],
        )
    conn.rollback()

    # 6) Duplicate row_hash aborts
    with pytest.raises(sqlite3.IntegrityError, match="duplicate row_hash"):
        conn.execute(
            f"INSERT INTO strategy_trials ({', '.join(cols)}) "
            f"VALUES ({', '.join('?' for _ in cols)})",
            [f2[c] for c in store._STRATEGY_TRIAL_HASH_COLUMNS]
            + [str(row1["row_hash"]), str(row1["row_hash"])],
        )
    conn.rollback()

    # 7) Family drift on same spec_hash aborts via trigger
    f_drift = _build_strategy_trial_fields(
        conn,
        spec=SPEC_S1,
        spec_json=SPEC_JSON_S1,
        family="strategy:risk_adjusted:CREDIT",
        is_first_for_hash=0,
        bypass_lineage_family_check=True,
    )
    with pytest.raises(sqlite3.IntegrityError, match="hypothesis_family is immutable"):
        store.insert_strategy_trial(conn, fields=f_drift)
    conn.rollback()

    # 8) Table CHECK blocks promotable on synthetic_tr / survivorship_unverified=1 / missing grade
    #    AND blocks promote_check + dev_pass=1 with p_value IS NULL.
    for bad_kw in (
        {"data_tier": "synthetic_tr"},
        {"data_tier": "untradeable_index"},
        {"survivorship_unverified": 1},
        {"evidence_grade": None},
    ):
        f_bad_prom = _build_strategy_trial_fields(
            conn,
            mode="promote_check",
            verdict="promotable",
            dev_pass=1,
            fdr_pass=1,
            oos_pass=1,
            fdr_m=1,
            fdr_threshold=0.10,
            is_first_for_hash=0,
            oos_end="2026-12-01",
            evidence_grade=bad_kw.get("evidence_grade", "dev_significant_oos_consistent"),
            data_tier=bad_kw.get("data_tier", "tradeable_etf"),
            survivorship_unverified=bad_kw.get("survivorship_unverified", 0),
        )
        with pytest.raises(sqlite3.IntegrityError):
            store.insert_strategy_trial(conn, fields=f_bad_prom)
        conn.rollback()

    f_null_p = _build_strategy_trial_fields(
        conn,
        mode="promote_check",
        verdict="fail_oos",
        dev_pass=1,
        fdr_pass=1,
        oos_pass=0,
        p_value=None,
        is_first_for_hash=0,
        oos_end="2026-12-01",
    )
    with pytest.raises(sqlite3.IntegrityError):
        store.insert_strategy_trial(conn, fields=f_null_p)
    conn.rollback()

    # 9) DROP TRIGGER + direct tamper detected by verify_strategy_trial_chain
    conn.execute("DROP TRIGGER trg_strategy_trials_no_update")
    conn.execute("UPDATE strategy_trials SET stat_obs = 9.99 WHERE id = ?", (row1["id"],))
    conn.commit()
    ok_tamp, errs_tamp = store.verify_strategy_trial_chain(conn)
    assert ok_tamp is False
    assert any("trg_strategy_trials_no_update" in e for e in errs_tamp)
    assert any("row_hash" in e for e in errs_tamp)


def test_tail_truncation_detected_after_drop_delete_trigger(conn: sqlite3.Connection):
    store.insert_strategy_trial(conn, fields=_build_strategy_trial_fields(conn))
    conn.commit()
    conn.execute("DROP TRIGGER trg_strategy_trials_no_delete")
    conn.execute("DELETE FROM strategy_trials WHERE id = 1")
    conn.commit()
    ok, errs = store.verify_strategy_trial_chain(conn)
    assert ok is False
    assert any("尾部截断" in e for e in errs)
    assert any("trg_strategy_trials_no_delete" in e for e in errs)


def test_cross_table_lineage_peeks_and_four_way_409_gates(conn: sqlite3.Connection):
    """Verifies authoritative spec-derived refs, watermark replay, Fresh-Tail lower bound,
    shared <=3 OOS peek budget, static tier/survivorship guards, and G1–G4 409 gates."""
    _insert_event_trial_row(
        conn,
        spec_hash=HASH_E1,
        family="vol_term",
        mode="explore",
        verdict="pass_dev",
        dev_pass=1,
        fdr_pass=None,
        oos_pass=None,
        oos_peek_count=0,
        is_first_for_hash=1,
    )
    _insert_event_trial_row(
        conn,
        spec_hash=HASH_E1,
        family="vol_term",
        mode="promote_check",
        verdict="insufficient_oos",
        dev_pass=1,
        fdr_pass=1,
        oos_pass=0,
        oos_peek_count=1,
        is_first_for_hash=0,
        oos_end="2024-06-30",
    )
    _insert_event_trial_row(
        conn,
        spec_hash=HASH_E1,
        family="vol_term",
        mode="promote_check",
        verdict="insufficient_oos",
        dev_pass=1,
        fdr_pass=1,
        oos_pass=0,
        oos_peek_count=2,
        is_first_for_hash=0,
        oos_end="2025-01-15",
    )
    conn.commit()

    strat_fam = "strategy:risk_adjusted:EQUITY_SPX+vol_term"

    # Malformed `as_of` rejected fail-closed.
    with pytest.raises(ValueError, match="ISO"):
        store.evaluate_strategy_promote_eligibility(
            conn,
            engine_version="strategy-v1.0",
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=SPEC_E1.spec_hash(),
            spec_json=SPEC_JSON_E1,
            hypothesis_family=strat_fam,
            data_fingerprint=FP_DEV_1,
            as_of="9999-99-99",
        )

    # Static non-promotable tier / survivorship rejected BEFORE OOS.
    el_tier = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=SPEC_E1.spec_hash(),
        spec_json=SPEC_JSON_E1,
        hypothesis_family=strat_fam,
        data_fingerprint=FP_DEV_1,
        as_of="2026-12-10",
        data_tier="untradeable_index",
    )
    assert el_tier.eligible is False and el_tier.block_code == "data_tier_not_tradeable_etf"

    el_surv = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=SPEC_E1.spec_hash(),
        spec_json=SPEC_JSON_E1,
        hypothesis_family=strat_fam,
        data_fingerprint=FP_DEV_1,
        as_of="2026-12-10",
        survivorship_unverified=True,
    )
    assert el_surv.eligible is False and el_surv.block_code == "survivorship_unverified"

    # G1 fails before any explore pass_dev row exists.
    el_g1 = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=SPEC_E1.spec_hash(),
        spec_json=SPEC_JSON_E1,
        hypothesis_family=strat_fam,
        data_fingerprint=FP_DEV_1,
        as_of="2026-12-10",
    )
    assert el_g1.eligible is False and el_g1.block_code == "missing_matching_pass_dev"
    assert el_g1.fresh_tail_last_peek_oos_end == "2025-01-15"

    # Fresh-Tail violation (< 2025-01-15 + 22 weekdays) rejected by lineage snapshot!
    with pytest.raises(ValueError, match="Fresh-Tail"):
        store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=SPEC_JSON_E1,
            hypothesis_family=strat_fam,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=SPEC_E1.spec_hash(),
            is_new_first_for_hash=True,
            oos_scored_start="2022-12-01",
        )

    # Insert matching explore pass_dev row (refs derived authoritatively from spec_json!).
    exp_row = store.insert_strategy_trial(
        conn,
        fields=_build_strategy_trial_fields(
            conn,
            spec=SPEC_E1,
            spec_json=SPEC_JSON_E1,
            family=strat_fam,
            mode="explore",
            verdict="pass_dev",
            dev_pass=1,
            is_first_for_hash=1,
        ),
    )
    conn.commit()
    assert exp_row["oos_peek_count"] == 2
    lin = json.loads(exp_row["lineage_json"])
    assert lin["n_trials_lineage"] == 2  # 1 strategy trial + 1 event trial
    assert lin["lineage_peeks_before"] == 2
    assert lin["event_trials_watermark_id"] == 3
    assert len(lin["refs"]) == 1 and lin["refs"][0]["event_key"] == "synth_vol_inv"
    assert lin["oos_scored_start"] > "2025-01-15"

    # Mismatched engine_version STILL fails G1.
    el_ver = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.1",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=SPEC_E1.spec_hash(),
        spec_json=SPEC_JSON_E1,
        hypothesis_family=strat_fam,
        data_fingerprint=FP_DEV_1,
        as_of="2026-12-10",
    )
    assert el_ver.eligible is False and el_ver.block_code == "missing_matching_pass_dev"

    # Seed the 3 required passing Dev MC runs (`strategy-proto-v1.2`), then matching key passes.
    _seed_passing_dev_mc_runs(
        conn,
        spec_hash=SPEC_E1.spec_hash(),
        data_fingerprint=FP_DEV_1,
    )
    conn.commit()
    el_ok = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=SPEC_E1.spec_hash(),
        spec_json=SPEC_JSON_E1,
        hypothesis_family=strat_fam,
        data_fingerprint=FP_DEV_1,
        as_of="2026-12-10",
    )
    assert el_ok.eligible is True and el_ok.lineage_peeks_before == 2

    # Consume 3rd (final) peek as insufficient_oos.
    prom_insuff = store.insert_strategy_trial(
        conn,
        fields=_build_strategy_trial_fields(
            conn,
            spec=SPEC_E1,
            spec_json=SPEC_JSON_E1,
            family=strat_fam,
            mode="promote_check",
            verdict="insufficient_oos",
            dev_pass=1,
            fdr_pass=1,
            oos_pass=0,
            fdr_m=1,
            fdr_threshold=0.10,
            is_first_for_hash=0,
            oos_end="2026-06-01",
        ),
    )
    conn.commit()
    assert prom_insuff["oos_peek_count"] == 3

    # Full cross-table replay passes cleanly!
    ok, errs = store.verify_strategy_trial_chain(conn)
    assert ok is True and errs == []

    # Before 182 days -> G3 blocks with recheck_cadence_not_reached.
    el_g3 = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=SPEC_E1.spec_hash(),
        spec_json=SPEC_JSON_E1,
        hypothesis_family=strat_fam,
        data_fingerprint=FP_DEV_1,
        as_of="2026-09-01",
    )
    assert el_g3.eligible is False and el_g3.block_code == "recheck_cadence_not_reached"
    assert el_g3.recheck_after == verify_core.compute_insufficient_oos_recheck_after(
        "2026-06-01", 1
    )

    # After 182 days -> G4 blocks because lineage budget (2 event + 1 strategy = 3) is exhausted!
    el_g4 = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=SPEC_E1.spec_hash(),
        spec_json=SPEC_JSON_E1,
        hypothesis_family=strat_fam,
        data_fingerprint=FP_DEV_1,
        as_of="2026-12-10",
    )
    assert el_g4.eligible is False and el_g4.block_code == "oos_peek_budget_exhausted"


def test_g2_blocks_repeat_promote_check_after_oos_pass_even_when_verdict_pass_dev(
    conn: sqlite3.Connection,
):
    """Hydrogen M1 regression: uncontaminated promote_check with oos_pass=1 is terminal in G2."""
    fam = "strategy:risk_adjusted:EQUITY_SPX"
    exp_f = _build_strategy_trial_fields(
        conn,
        spec=SPEC_S1,
        spec_json=SPEC_JSON_S1,
        family=fam,
        mode="explore",
        verdict="pass_dev",
        dev_pass=1,
        is_first_for_hash=1,
    )
    exp_f["created_at"] = "2026-01-10T00:00:00+00:00"
    store.insert_strategy_trial(conn, fields=exp_f)
    store.insert_strategy_trial(
        conn,
        fields=_build_strategy_trial_fields(
            conn,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family=fam,
            mode="promote_check",
            verdict="pass_dev",
            dev_pass=1,
            fdr_pass=1,
            oos_pass=1,
            fdr_m=1,
            fdr_threshold=0.10,
            is_first_for_hash=0,
            oos_end="2026-12-01",
            data_tier="untradeable_index",
            evidence_grade="dev_significant_oos_consistent",
        ),
    )
    conn.commit()
    ok, errs = store.verify_strategy_trial_chain(conn)
    assert ok is True and errs == []

    el = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=SPEC_S1.spec_hash(),
        spec_json=SPEC_JSON_S1,
        hypothesis_family=fam,
        data_fingerprint=FP_DEV_1,
        as_of="2026-12-10",
        data_tier="tradeable_etf",
    )
    assert el.eligible is False and el.block_code == "terminal_verdict_exists"


def test_replay_catches_omitted_spec_refs_and_stale_fresh_tail(conn: sqlite3.Connection):
    """Sonnet A2 & M3 regression: omitting event_refs or forging stale Fresh-Tail fails replay."""
    _insert_event_trial_row(
        conn,
        spec_hash=HASH_E1,
        family="vol_term",
        mode="explore",
        verdict="pass_dev",
        dev_pass=1,
        fdr_pass=None,
        oos_pass=None,
        oos_peek_count=0,
        is_first_for_hash=1,
    )
    _insert_event_trial_row(
        conn,
        spec_hash=HASH_E1,
        family="vol_term",
        mode="promote_check",
        verdict="insufficient_oos",
        dev_pass=1,
        fdr_pass=1,
        oos_pass=0,
        oos_peek_count=1,
        is_first_for_hash=0,
        oos_end="2025-01-15",
    )
    conn.commit()

    # Craft a row that omits `refs` from `lineage_json` despite `spec_json` referencing HASH_E1.
    forged_lineage = {
        "refs": [],
        "event_trials_watermark_id": 2,
        "event_trials_head_hash": conn.execute(
            "SELECT row_hash FROM event_trials WHERE id = 2"
        ).fetchone()[0],
        "event_families": [],
        "strategy_family_trials_incl": 1,
        "strategy_family_peeks_before": 0,
        "n_trials_lineage": 1,
        "lineage_peeks_before": 0,
        "oos_scored_start": "2022-12-01",
        "embargo_sessions": sp.effective_embargo_sessions(SPEC_E1),
    }
    fam = "strategy:risk_adjusted:EQUITY_SPX+vol_term"
    fields = _build_strategy_trial_fields(
        conn,
        spec=SPEC_E1,
        spec_json=SPEC_JSON_E1,
        family=fam,
        mode="explore",
        verdict="pass_dev",
        dev_pass=1,
        is_first_for_hash=1,
        bypass_lineage_family_check=True,
    )
    fields["lineage_json"] = verify_core.canonical_json(forged_lineage)
    fields["oos_peek_count"] = 0
    store.insert_strategy_trial(conn, fields=fields)
    conn.commit()

    ok, errs = store.verify_strategy_trial_chain(conn)
    assert ok is False
    assert any("lineage_json.refs" in e for e in errs)
    assert any("Fresh-Tail" in e for e in errs)


def test_null_event_peek_oos_end_blocks_fresh_tail_fail_closed(conn: sqlite3.Connection):
    """Upstream event peek with `oos_end IS NULL` makes Fresh-Tail undefined -> block."""
    _insert_event_trial_row(
        conn,
        spec_hash=HASH_E2,
        family="credit_spread",
        mode="explore",
        verdict="pass_dev",
        dev_pass=1,
        fdr_pass=None,
        oos_pass=None,
        oos_peek_count=0,
        is_first_for_hash=1,
    )
    _insert_event_trial_row(
        conn,
        spec_hash=HASH_E2,
        family="credit_spread",
        mode="promote_check",
        verdict="insufficient_oos",
        dev_pass=1,
        fdr_pass=1,
        oos_pass=0,
        oos_peek_count=1,
        is_first_for_hash=0,
        oos_end=None,  # NULL oos_end!
    )
    conn.commit()
    el = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=SPEC_E2.spec_hash(),
        spec_json=SPEC_JSON_E2,
        hypothesis_family="strategy:risk_adjusted:EQUITY_SPX+credit_spread",
        data_fingerprint=FP_DEV_1,
        as_of="2026-12-10",
    )
    assert el.eligible is False and el.block_code == "lineage_peek_end_unknown"


def test_upstream_event_newer_fail_dev_invalidates_dev_fdr_and_g1_replay(
    conn: sqlite3.Connection,
):
    """Hydrogen A2 & Sonnet M1/Nit2 regressions:
    - Newer upstream `explore` `fail_dev` invalidates older `pass_dev`.
    - Invalid `spec_json` maps to `spec_invalid` block code (no uncaught exception).
    - Forged `promote_check/promotable` without preceding `explore/pass_dev` fails G1 replay.
    """
    _insert_event_trial_row(
        conn,
        spec_hash=HASH_E1,
        family="vol_term",
        mode="explore",
        verdict="pass_dev",
        dev_pass=1,
        fdr_pass=None,
        oos_pass=None,
        oos_peek_count=0,
        p_value=0.005,
        is_first_for_hash=1,
    )
    _insert_event_trial_row(
        conn,
        spec_hash=HASH_E1,
        family="vol_term",
        mode="explore",
        verdict="fail_dev",
        dev_pass=0,
        fdr_pass=None,
        oos_pass=None,
        oos_peek_count=0,
        p_value=0.45,
        is_first_for_hash=0,
    )
    conn.commit()
    assert (
        store._upstream_event_has_verified_dev_fdr(
            conn, event_spec_hash=HASH_E1, events_version="v2.1"
        )
        is False
    )

    el_bad_spec = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=SPEC_S1.spec_hash(),
        spec_json="{not valid json",
        hypothesis_family="strategy:risk_adjusted:EQUITY_SPX",
        data_fingerprint=FP_DEV_1,
        as_of="2026-12-10",
    )
    assert el_bad_spec.eligible is False and el_bad_spec.block_code == "spec_invalid"

    # Forged `promote_check/promotable` inserted with NO preceding `explore/pass_dev` row!
    store.insert_strategy_trial(
        conn,
        fields=_build_strategy_trial_fields(
            conn,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family="strategy:risk_adjusted:EQUITY_SPX",
            mode="promote_check",
            verdict="promotable",
            dev_pass=1,
            fdr_pass=1,
            oos_pass=1,
            fdr_m=1,
            fdr_threshold=0.10,
            is_first_for_hash=1,
            oos_end="2026-12-01",
            evidence_grade="dev_significant_oos_consistent",
        ),
    )
    conn.commit()
    ok_g1, errs_g1 = store.verify_strategy_trial_chain(conn)
    assert ok_g1 is False
    assert any("违背 G1" in e for e in errs_g1)


def test_sealed_oos_start_pinned_and_family_derivation_parity(conn: sqlite3.Connection):
    """Sonnet M1 & N3 regressions: `oos_start` is pinned to `FINAL_OOS_START` in snapshot+replay,
    and store family derivation matches `strategy_validation.derive_strategy_hypothesis_family`."""
    # Family derivation parity across pure-price and event_ref specs.
    assert store._derive_expected_family_from_resolved_refs(
        SPEC_S1, []
    ) == sv.derive_strategy_hypothesis_family(SPEC_S1, {})
    assert store._derive_expected_family_from_resolved_refs(
        SPEC_E1, [{"hypothesis_family": "vol_term"}]
    ) == sv.derive_strategy_hypothesis_family(
        SPEC_E1,
        {
            "synth_vol_inv": sp.EventOrthogonalityMeta(
                event_key="synth_vol_inv",
                category="vol",
                hypothesis_family="vol_term",
                reading_roots=frozenset({"VOL_VIX"}),
            )
        },
    )

    # Snapshot rejects forged `oos_start != FINAL_OOS_START` and unsupported `protocol_version`.
    with pytest.raises(ValueError, match="sealed oos_start mismatch"):
        store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=SPEC_JSON_S1,
            hypothesis_family="strategy:risk_adjusted:EQUITY_SPX",
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=SPEC_S1.spec_hash(),
            oos_start="2015-01-01",
            is_new_first_for_hash=True,
        )
    with pytest.raises(ValueError, match="unsupported protocol_version"):
        store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=SPEC_JSON_S1,
            hypothesis_family="strategy:risk_adjusted:EQUITY_SPX",
            protocol_version="custom-v0",
            spec_hash=SPEC_S1.spec_hash(),
            oos_start=verify_core.FINAL_OOS_START,
            is_new_first_for_hash=True,
        )
    el_bad_proto = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version="custom-v0",
        spec_hash=SPEC_S1.spec_hash(),
        spec_json=SPEC_JSON_S1,
        hypothesis_family="strategy:risk_adjusted:EQUITY_SPX",
        data_fingerprint=FP_DEV_1,
        as_of="2026-12-10",
    )
    assert el_bad_proto.eligible is False
    assert el_bad_proto.block_code == "unsupported_protocol_version"

    # Writer pre-validation AND DDL CHECK both block `oos_start != FINAL_OOS_START` & bad proto!
    forged_oos = _build_strategy_trial_fields(
        conn,
        spec=SPEC_S1,
        spec_json=SPEC_JSON_S1,
        family="strategy:risk_adjusted:EQUITY_SPX",
        oos_start="2015-01-01",
        bypass_lineage_family_check=True,
    )
    with pytest.raises(ValueError, match="sealed oos_start mismatch"):
        store.insert_strategy_trial(conn, fields=forged_oos)
    with pytest.raises(sqlite3.IntegrityError):
        _raw_insert_strategy_trial(conn, forged_oos)
    conn.rollback()

    forged_proto = _build_strategy_trial_fields(
        conn,
        spec=SPEC_S1,
        spec_json=SPEC_JSON_S1,
        family="strategy:risk_adjusted:EQUITY_SPX",
        protocol_version="custom-v0",
        bypass_lineage_family_check=True,
    )
    with pytest.raises(sqlite3.IntegrityError):
        store.insert_strategy_trial(conn, fields=forged_proto)
    conn.rollback()


def test_replay_catches_unverified_upstream_event_and_non_iso_scored_start(
    conn: sqlite3.Connection,
):
    """Hydrogen R4 A1 + N1 + N2 regressions:
    - Newer upstream `promote_check` `dev_pass=0` invalidates earlier `explore` `pass_dev`.
    - Forged `promote_check/promotable` referencing an unverified upstream event fails chain replay.
    - Non-ISO `oos_scored_start` ('zzzz-zz-zz') in `lineage_json` / `report_json` fails replay.
    """
    _insert_event_trial_row(
        conn,
        spec_hash=HASH_E1,
        family="vol_term",
        mode="explore",
        verdict="pass_dev",
        dev_pass=1,
        fdr_pass=None,
        oos_pass=None,
        oos_peek_count=0,
        p_value=0.005,
        is_first_for_hash=1,
    )
    # Newer `promote_check` with `dev_pass = 0` invalidates earlier `explore` `pass_dev`.
    _insert_event_trial_row(
        conn,
        spec_hash=HASH_E1,
        family="vol_term",
        mode="promote_check",
        verdict="fail_dev",
        dev_pass=0,
        fdr_pass=None,
        oos_pass=None,
        oos_peek_count=0,
        p_value=0.45,
        is_first_for_hash=0,
    )
    conn.commit()
    assert (
        store._upstream_event_has_verified_dev_fdr(
            conn, event_spec_hash=HASH_E1, events_version="v2.1"
        )
        is False
    )

    strat_fam = "strategy:risk_adjusted:EQUITY_SPX+vol_term"
    store.insert_strategy_trial(
        conn,
        fields=_build_strategy_trial_fields(
            conn,
            spec=SPEC_E1,
            spec_json=SPEC_JSON_E1,
            family=strat_fam,
            mode="explore",
            verdict="pass_dev",
            dev_pass=1,
            is_first_for_hash=1,
        ),
    )
    # Forge a `promote_check/promotable` referencing the failed upstream event + bogus scored start.
    forged_prom = _build_strategy_trial_fields(
        conn,
        spec=SPEC_E1,
        spec_json=SPEC_JSON_E1,
        family=strat_fam,
        mode="promote_check",
        verdict="promotable",
        dev_pass=1,
        fdr_pass=1,
        oos_pass=1,
        fdr_m=1,
        fdr_threshold=0.10,
        is_first_for_hash=0,
        oos_end="2026-12-01",
        evidence_grade="dev_significant_oos_consistent",
    )
    lin_obj = json.loads(forged_prom["lineage_json"])
    lin_obj["oos_scored_start"] = "zzzz-zz-zz"
    forged_prom["lineage_json"] = verify_core.canonical_json(lin_obj)
    rep_obj = json.loads(forged_prom["report_json"])
    rep_obj["oos"] = {"oos_scored_start": "zzzz-zz-zz"}
    forged_prom["report_json"] = verify_core.canonical_json(rep_obj)
    store.insert_strategy_trial(conn, fields=forged_prom)
    conn.commit()

    ok, errs = store.verify_strategy_trial_chain(conn)
    assert ok is False
    assert any("未通过 Dev + FDR 校验" in e for e in errs)
    assert any("lineage_json.oos_scored_start 非合法 ISO 日期" in e for e in errs)
    assert any("report_json.oos.oos_scored_start 非合法 ISO 日期" in e for e in errs)


def test_strategies_table_audit_and_zero_oos_g3_created_at_fallback(conn: sqlite3.Connection):
    """Sonnet R4 N1 + N3 regressions:
    - `verify_strategy_trial_chain` audits `strategies` for `definition_json <-> spec_hash` parity
      and verified `promotable` trial backing even after trigger drop + recreate.
    - `insufficient_oos` with `oos_end = None` falls back to `created_at[:10]` in G3 eligibility
      and replay (never permanently bricking G3).
    """
    fam = "strategy:risk_adjusted:EQUITY_SPX"
    exp_f = _build_strategy_trial_fields(
        conn,
        spec=SPEC_S1,
        spec_json=SPEC_JSON_S1,
        family=fam,
        mode="explore",
        verdict="pass_dev",
        dev_pass=1,
        is_first_for_hash=1,
    )
    exp_f["created_at"] = "2026-01-10T00:00:00+00:00"
    store.insert_strategy_trial(conn, fields=exp_f)
    insuff_fields = _build_strategy_trial_fields(
        conn,
        spec=SPEC_S1,
        spec_json=SPEC_JSON_S1,
        family=fam,
        mode="promote_check",
        verdict="insufficient_oos",
        dev_pass=1,
        fdr_pass=1,
        oos_pass=0,
        fdr_m=1,
        fdr_threshold=0.10,
        is_first_for_hash=0,
        oos_end=None,
    )
    insuff_fields["created_at"] = "2026-01-10T00:00:00+00:00"
    store.insert_strategy_trial(conn, fields=insuff_fields)
    conn.commit()

    ok0, errs0 = store.verify_strategy_trial_chain(conn)
    assert ok0 is True and errs0 == []

    # Before 2026-01-10 + 182 days -> G3 blocks cleanly with computed recheck_after.
    el_early = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=SPEC_S1.spec_hash(),
        spec_json=SPEC_JSON_S1,
        hypothesis_family=fam,
        data_fingerprint=FP_DEV_1,
        as_of="2026-04-01",
    )
    assert el_early.eligible is False and el_early.block_code == "recheck_cadence_not_reached"
    expected_recheck = verify_core.compute_insufficient_oos_recheck_after("2026-01-10", 1)
    assert el_early.recheck_after == expected_recheck

    # On/after 2026-01-10 + 182 days -> eligible once required Dev MC runs exist.
    _seed_passing_dev_mc_runs(
        conn,
        spec_hash=SPEC_S1.spec_hash(),
        data_fingerprint=FP_DEV_1,
    )
    conn.commit()
    el_ready = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=SPEC_S1.spec_hash(),
        spec_json=SPEC_JSON_S1,
        hypothesis_family=fam,
        data_fingerprint=FP_DEV_1,
        as_of=expected_recheck,
    )
    assert el_ready.eligible is True and el_ready.recheck_after == expected_recheck

    # Tamper `strategies` by dropping + recreating triggers to forge `promoted` + wrong definition.
    s1 = store.create_strategy_version(
        conn,
        key="synth_audit_v1",
        spec_hash=SPEC_S1.spec_hash(),
        definition_json=SPEC_JSON_S1,
        created_at="2026-01-10T00:00:00+00:00",
        status="draft",
    )
    conn.commit()
    for trig in (
        "trg_strategies_immutable_spec",
        "trg_strategies_promote_requires_trial_update",
    ):
        conn.execute(f"DROP TRIGGER {trig}")
    conn.execute(
        "UPDATE strategies SET definition_json = ?, status = 'promoted' WHERE id = ?",
        (SPEC_JSON_S2, s1["id"]),
    )
    for trig in (
        "trg_strategies_immutable_spec",
        "trg_strategies_promote_requires_trial_update",
    ):
        conn.execute(store.STRATEGIES_TRIGGER_SQL[trig])
    conn.commit()

    ok_tamp, errs_tamp = store.verify_strategy_trial_chain(conn)
    assert ok_tamp is False
    assert any("definition_json 与 spec_hash 不一致" in e for e in errs_tamp)
    assert any("status=promoted 缺少匹配的已核验 promotable" in e for e in errs_tamp)


def test_iso_week_dates_and_malformed_oos_end_rejected_across_gates_and_replay(
    conn: sqlite3.Connection,
):
    """Sonnet R5 A1 + Hydrogen R5 A1/A3 regressions:
    - ISO week dates (`2022-W01-1`, `2099-W01-1`) are rejected in snapshot, eligibility, and replay.
    - Non-ISO `oos_end` (`9999-99-99`, `2026-W50-1`) cannot defeat G3 182-day cadence in replay.
    - Contradictory `explore` (`verdict='pass_dev', dev_pass=0` or `p_value=None`) blocked by DDL.
    """
    fam = "strategy:risk_adjusted:EQUITY_SPX"

    # Sonnet A1: ISO week date rejected in snapshot & eligibility (never sorts > YYYY-MM-DD).
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=SPEC_JSON_S1,
            hypothesis_family=fam,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=SPEC_S1.spec_hash(),
            oos_scored_start="2022-W01-1",
            is_new_first_for_hash=True,
        )
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        store.evaluate_strategy_promote_eligibility(
            conn,
            engine_version="strategy-v1.0",
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=SPEC_S1.spec_hash(),
            spec_json=SPEC_JSON_S1,
            hypothesis_family=fam,
            data_fingerprint=FP_DEV_1,
            as_of="2099-W01-1",
        )

    # Hydrogen A3: contradictory explore verdicts rejected by Migration #20 CHECK constraints.
    for bad_exp in (
        {"verdict": "pass_dev", "dev_pass": 0, "p_value": 0.004},
        {"verdict": "pass_dev", "dev_pass": 1, "p_value": None},
        {"verdict": "fail_dev", "dev_pass": 1, "p_value": 0.5},
    ):
        bad_fields = _build_strategy_trial_fields(
            conn,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family=fam,
            mode="explore",
            verdict=str(bad_exp["verdict"]),
            dev_pass=bad_exp["dev_pass"],
            p_value=bad_exp["p_value"],
            is_first_for_hash=1,
        )
        with pytest.raises(sqlite3.IntegrityError):
            store.insert_strategy_trial(conn, fields=bad_fields)
        conn.rollback()

    # Hydrogen A1: forged `oos_end='9999-99-99'` after `insufficient_oos` caught by replay!
    store.insert_strategy_trial(
        conn,
        fields=_build_strategy_trial_fields(
            conn,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family=fam,
            mode="explore",
            verdict="pass_dev",
            dev_pass=1,
            is_first_for_hash=1,
        ),
    )
    store.insert_strategy_trial(
        conn,
        fields=_build_strategy_trial_fields(
            conn,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family=fam,
            mode="promote_check",
            verdict="insufficient_oos",
            dev_pass=1,
            fdr_pass=1,
            oos_pass=0,
            fdr_m=1,
            fdr_threshold=0.10,
            is_first_for_hash=0,
            oos_end="2026-06-01",
        ),
    )
    forged_g3 = _build_strategy_trial_fields(
        conn,
        spec=SPEC_S1,
        spec_json=SPEC_JSON_S1,
        family=fam,
        mode="promote_check",
        verdict="promotable",
        dev_pass=1,
        fdr_pass=1,
        oos_pass=1,
        fdr_m=1,
        fdr_threshold=0.99,  # Forged fdr_threshold (Nit 1/3)
        is_first_for_hash=0,
        oos_end="9999-99-99",  # Malformed oos_end attempting to defeat G3!
        evidence_grade="dev_significant_oos_consistent",
    )
    lin_obj = json.loads(forged_g3["lineage_json"])
    lin_obj["oos_scored_start"] = "2022-W01-1"  # Week-date bypass attempt!
    forged_g3["lineage_json"] = verify_core.canonical_json(lin_obj)
    rep_obj = json.loads(forged_g3["report_json"])
    rep_obj["p_family"] = None  # Contradicts non-null p_value (Nit 2)
    rep_obj["oos"] = {"oos_scored_start": "2022-W01-1"}
    forged_g3["report_json"] = verify_core.canonical_json(rep_obj)
    # Writer pre-validation blocks malformed `oos_end` upfront (Sonnet M1); raw SQL bypass is
    # still caught by chain replay defense-in-depth!
    with pytest.raises(ValueError, match="ISO"):
        store.insert_strategy_trial(conn, fields=forged_g3)
    _raw_insert_strategy_trial(conn, forged_g3)
    conn.commit()

    ok, errs = store.verify_strategy_trial_chain(conn)
    assert ok is False
    assert any("oos_end 非合法 YYYY-MM-DD" in e for e in errs)
    assert any("违背 G3：复检日期非合法 YYYY-MM-DD" in e for e in errs)
    assert any("fdr_threshold 与重放不一致" in e for e in errs)
    assert any("lineage_json.oos_scored_start 非合法 ISO 日期" in e for e in errs)
    assert any("report_json.p_family 为空但 p_value 非空" in e for e in errs)
    assert any("report_json.oos.oos_scored_start 非合法 ISO 日期" in e for e in errs)


def test_stale_watermark_and_missing_scored_start_on_consumed_peek_caught(
    conn: sqlite3.Connection,
):
    """Sonnet R5 M1 + M2 & Hydrogen R5 N2 regressions:
    - Stale `event_trials_watermark_id=0` hiding an already-persisted `event_trials` row fails.
    - `fail_oos` row that consumed a peek with `lineage_json.oos_scored_start=None` fails.
    - Mismatched `report_json.oos.oos_scored_start != lineage_json.oos_scored_start` fails.
    """
    _insert_event_trial_row(
        conn,
        spec_hash=HASH_E1,
        family="vol_term",
        mode="explore",
        verdict="pass_dev",
        dev_pass=1,
        fdr_pass=None,
        oos_pass=None,
        oos_peek_count=0,
        p_value=0.005,
        is_first_for_hash=1,
    )
    conn.commit()

    fam = "strategy:risk_adjusted:EQUITY_SPX"
    # Forge an explore row claiming watermark 0 despite event_trials #1 existing 9 days earlier.
    stale_exp = _build_strategy_trial_fields(
        conn,
        spec=SPEC_S1,
        spec_json=SPEC_JSON_S1,
        family=fam,
        mode="explore",
        verdict="pass_dev",
        dev_pass=1,
        is_first_for_hash=1,
        bypass_lineage_family_check=True,
    )
    store.insert_strategy_trial(conn, fields=stale_exp)

    # Forge a `fail_oos` row that consumed a peek with `oos_scored_start = None` AND a separate
    # row where `report_json.oos.oos_scored_start` disagrees with `lineage_json`.
    no_scored = _build_strategy_trial_fields(
        conn,
        spec=SPEC_S1,
        spec_json=SPEC_JSON_S1,
        family=fam,
        mode="promote_check",
        verdict="fail_oos",
        dev_pass=1,
        fdr_pass=1,
        oos_pass=0,
        fdr_m=1,
        fdr_threshold=0.10,
        is_first_for_hash=0,
        oos_end="2026-12-01",
    )
    lin_no_s = json.loads(no_scored["lineage_json"])
    lin_no_s["oos_scored_start"] = None
    no_scored["lineage_json"] = verify_core.canonical_json(lin_no_s)
    store.insert_strategy_trial(conn, fields=no_scored)

    # Separate family row with `report_json.oos.oos_scored_start` EARLIER than `lineage_json`
    # AND another with `report_json.oos.oos_scored_start = None` (Hydrogen N1).
    fam2 = "strategy:drawdown:QQQ"
    exp2 = _build_strategy_trial_fields(
        conn,
        spec=SPEC_S2,
        spec_json=SPEC_JSON_S2,
        family=fam2,
        mode="explore",
        verdict="pass_dev",
        dev_pass=1,
        is_first_for_hash=1,
        oos_scored_start="2025-02-03",
    )
    rep2 = json.loads(exp2["report_json"])
    rep2["oos"] = {"oos_scored_start": "2024-01-02"}
    exp2["report_json"] = verify_core.canonical_json(rep2)
    store.insert_strategy_trial(conn, fields=exp2)

    exp3 = _build_strategy_trial_fields(
        conn,
        spec=SPEC_S2,
        spec_json=SPEC_JSON_S2,
        family=fam2,
        mode="explore",
        verdict="pass_dev",
        dev_pass=1,
        is_first_for_hash=0,
    )
    rep3 = json.loads(exp3["report_json"])
    rep3["oos"] = {"oos_scored_start": None}
    exp3["report_json"] = verify_core.canonical_json(rep3)
    store.insert_strategy_trial(conn, fields=exp3)
    conn.commit()

    ok, errs = store.verify_strategy_trial_chain(conn)
    assert ok is False
    assert any("滞后于已落库事件行" in e for e in errs)
    assert any("消耗 OOS 窥探但缺少有效 lineage_json.oos_scored_start" in e for e in errs)
    assert any(
        "report_json.oos.oos_scored_start 早于 lineage_json.oos_scored_start" in e for e in errs
    )
    assert any("report_json.oos.oos_scored_start 缺失或为空" in e for e in errs)


def test_same_second_watermark_naive_ts_holiday_start_and_malformed_upstream_oos_end():
    """Round-6 Hydrogen A1/M1/N1 + Sonnet A1/M1 regressions:
    - Same-second `strategy -> event` ordering (`wm=0`, equal UTC ts) does NOT false-positive.
    - Naive / non-ISO `strategy_trials.created_at` fails closed (never bypasses watermark check).
    - Holiday-pushed `report_json.oos.oos_scored_start > lineage_json.oos_scored_start` passes.
    - Non-canonical upstream `event_trials.oos_end` (`2024-W30-1`, `zzz` shadow, `9999-12-31`
      overflow) fails closed (`lineage_peek_end_unknown`, never drops Fresh-Tail to 2022-12-01).
    """
    # 1) Same-second strategy -> event ordering + holiday-pushed engine `oos_scored_start` PASSES.
    c1 = db.connect(":memory:")
    try:
        fam = "strategy:risk_adjusted:EQUITY_SPX"
        st_fields = _build_strategy_trial_fields(
            c1,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family=fam,
            mode="explore",
            verdict="pass_dev",
            dev_pass=1,
            is_first_for_hash=1,
        )
        st_fields["created_at"] = "2026-12-01T00:00:00+00:00"
        rep_hol = json.loads(st_fields["report_json"])
        rep_hol["oos"] = {"oos_scored_start": "2023-01-05"}  # >= default 2022-12-01
        st_fields["report_json"] = verify_core.canonical_json(rep_hol)
        store.insert_strategy_trial(c1, fields=st_fields)
        _insert_event_trial_row(
            c1,
            spec_hash=HASH_E1,
            family="vol_term",
            mode="explore",
            verdict="pass_dev",
            dev_pass=1,
            fdr_pass=None,
            oos_pass=None,
            oos_peek_count=0,
            is_first_for_hash=1,
        )
        c1.commit()
        ok1, errs1 = store.verify_strategy_trial_chain(c1)
        assert ok1 is True and errs1 == []
    finally:
        c1.close()

    # 2) Naive `strategy_trials.created_at` cannot bypass stale-watermark check.
    c2 = db.connect(":memory:")
    try:
        _insert_event_trial_row(
            c2,
            spec_hash=HASH_E1,
            family="vol_term",
            mode="explore",
            verdict="pass_dev",
            dev_pass=1,
            fdr_pass=None,
            oos_pass=None,
            oos_peek_count=0,
            is_first_for_hash=1,
        )
        naive_st = _build_strategy_trial_fields(
            c2,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family="strategy:risk_adjusted:EQUITY_SPX",
            mode="explore",
            verdict="pass_dev",
            dev_pass=1,
            is_first_for_hash=1,
            bypass_lineage_family_check=True,
        )
        naive_st["created_at"] = "2026-12-10T00:00:00"  # Naive (missing tz offset)!
        # Writer pre-validation rejects naive `created_at` upfront (Sonnet M1); raw SQL bypass
        # is still caught fail-closed by chain replay!
        with pytest.raises(ValueError, match="ISO-8601"):
            store.insert_strategy_trial(c2, fields=naive_st)
        _raw_insert_strategy_trial(c2, naive_st)
        c2.commit()
        ok2, errs2 = store.verify_strategy_trial_chain(c2)
        assert ok2 is False
        assert any("created_at 非带时区的合法 ISO-8601" in e for e in errs2)
    finally:
        c2.close()

    # 3) Malformed upstream `event_trials.oos_end` (`2024-W30-1`, `zzz` shadowing valid date,
    #    and `9999-12-31` overflow) NEVER drops Fresh-Tail embargo to 2022-12-01.
    for bad_ends in (["2024-W30-1"], ["2024/06/30"], ["2024-06-30", "zzz"]):
        c3 = db.connect(":memory:")
        try:
            _insert_event_trial_row(
                c3,
                spec_hash=HASH_E1,
                family="vol_term",
                mode="explore",
                verdict="pass_dev",
                dev_pass=1,
                fdr_pass=None,
                oos_pass=None,
                oos_peek_count=0,
                is_first_for_hash=1,
            )
            for idx_b, bad_end in enumerate(bad_ends, start=1):
                _insert_event_trial_row(
                    c3,
                    spec_hash=HASH_E1,
                    family="vol_term",
                    mode="promote_check",
                    verdict="insufficient_oos",
                    dev_pass=1,
                    fdr_pass=1,
                    oos_pass=0,
                    oos_peek_count=idx_b,
                    is_first_for_hash=0,
                    oos_end=bad_end,
                )
            c3.commit()
            strat_fam = "strategy:risk_adjusted:EQUITY_SPX+vol_term"
            snap = store.compute_strategy_lineage_snapshot(
                c3,
                spec_json=SPEC_JSON_E1,
                hypothesis_family=strat_fam,
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                spec_hash=SPEC_E1.spec_hash(),
                is_new_first_for_hash=True,
            )
            assert snap["oos_scored_start"] is None
            assert snap["event_families"][0]["has_null_peek_oos_end"] is True
            if "2024-06-30" in bad_ends:
                assert snap["event_families"][0]["last_peek_oos_end"] == "2024-06-30"
            else:
                assert snap["event_families"][0]["last_peek_oos_end"] is None
            el_bad = store.evaluate_strategy_promote_eligibility(
                c3,
                engine_version="strategy-v1.0",
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                spec_hash=SPEC_E1.spec_hash(),
                spec_json=SPEC_JSON_E1,
                hypothesis_family=strat_fam,
                data_fingerprint=FP_DEV_1,
                as_of="2026-12-10",
            )
            assert el_bad.eligible is False and el_bad.block_code == "lineage_peek_end_unknown"
        finally:
            c3.close()

    # 4) `9999-12-31` overflow raises ValueError (never uncaught OverflowError) & blocks promote.
    c4 = db.connect(":memory:")
    try:
        _insert_event_trial_row(
            c4,
            spec_hash=HASH_E1,
            family="vol_term",
            mode="explore",
            verdict="pass_dev",
            dev_pass=1,
            fdr_pass=None,
            oos_pass=None,
            oos_peek_count=0,
            is_first_for_hash=1,
        )
        _insert_event_trial_row(
            c4,
            spec_hash=HASH_E1,
            family="vol_term",
            mode="promote_check",
            verdict="insufficient_oos",
            dev_pass=1,
            fdr_pass=1,
            oos_pass=0,
            oos_peek_count=1,
            is_first_for_hash=0,
            oos_end="9999-12-31",
        )
        c4.commit()
        strat_fam = "strategy:risk_adjusted:EQUITY_SPX+vol_term"
        with pytest.raises(ValueError, match="日期溢出"):
            store.compute_strategy_lineage_snapshot(
                c4,
                spec_json=SPEC_JSON_E1,
                hypothesis_family=strat_fam,
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                spec_hash=SPEC_E1.spec_hash(),
                is_new_first_for_hash=True,
            )
        el_ovf = store.evaluate_strategy_promote_eligibility(
            c4,
            engine_version="strategy-v1.0",
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=SPEC_E1.spec_hash(),
            spec_json=SPEC_JSON_E1,
            hypothesis_family=strat_fam,
            data_fingerprint=FP_DEV_1,
            as_of="2026-12-10",
        )
        assert el_ovf.eligible is False and el_ovf.block_code == "lineage_peek_end_unknown"
    finally:
        c4.close()


def test_zero_oos_insufficient_replay_promote_verdict_lock_and_family_already_promoted():
    """Round-7 Hydrogen A1 + Sonnet A1/M2 regressions:
    - Legitimate zero-OOS-session `insufficient_oos` (`n_sessions_oos=0`, `oos_scored_start=None`)
      passes `verify_strategy_trial_chain`, while non-zero-session `insufficient_oos` or `fail_oos`
      with `oos_scored_start=None` still fails closed.
    - Forged `promote_check` with `oos_pass=0` mislabelled as `pass_dev` or `error` is rejected by
      Migration #20 DDL CHECKs (cannot escape G2 terminal lock).
    - `family_already_promoted` blocks a second sibling spec in the same
      `(hypothesis_family, protocol_version)` in both eligibility and chain replay.
    """
    # 1) Legitimate zero-OOS-session `insufficient_oos` passes replay cleanly.
    c1 = db.connect(":memory:")
    try:
        fam = "strategy:risk_adjusted:EQUITY_SPX"
        store.insert_strategy_trial(
            c1,
            fields=_build_strategy_trial_fields(
                c1,
                spec=SPEC_S1,
                spec_json=SPEC_JSON_S1,
                family=fam,
                mode="explore",
                verdict="pass_dev",
                dev_pass=1,
                is_first_for_hash=1,
            ),
        )
        zero_insuff = _build_strategy_trial_fields(
            c1,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family=fam,
            mode="promote_check",
            verdict="insufficient_oos",
            dev_pass=1,
            fdr_pass=1,
            oos_pass=0,
            fdr_m=1,
            fdr_threshold=0.10,
            is_first_for_hash=0,
            oos_end=None,
        )
        zero_insuff["n_sessions_oos"] = 0
        rep_z = json.loads(zero_insuff["report_json"])
        rep_z["oos"] = {
            "status": "insufficient_oos",
            "n_sessions": 0,
            "oos_scored_start": None,
        }
        zero_insuff["report_json"] = verify_core.canonical_json(rep_z)
        store.insert_strategy_trial(c1, fields=zero_insuff)
        c1.commit()
        ok1, errs1 = store.verify_strategy_trial_chain(c1)
        assert ok1 is True and errs1 == []
    finally:
        c1.close()

    # Non-zero-session `insufficient_oos` with `rep.oos.oos_scored_start=None` STILL fails closed!
    c1b = db.connect(":memory:")
    try:
        fam = "strategy:risk_adjusted:EQUITY_SPX"
        store.insert_strategy_trial(
            c1b,
            fields=_build_strategy_trial_fields(
                c1b,
                spec=SPEC_S1,
                spec_json=SPEC_JSON_S1,
                family=fam,
                mode="explore",
                verdict="pass_dev",
                dev_pass=1,
                is_first_for_hash=1,
            ),
        )
        bad_insuff = _build_strategy_trial_fields(
            c1b,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family=fam,
            mode="promote_check",
            verdict="insufficient_oos",
            dev_pass=1,
            fdr_pass=1,
            oos_pass=0,
            fdr_m=1,
            fdr_threshold=0.10,
            is_first_for_hash=0,
            oos_end="2026-06-01",
        )
        bad_insuff["n_sessions_oos"] = 120
        rep_b = json.loads(bad_insuff["report_json"])
        rep_b["oos"] = {
            "status": "insufficient_oos",
            "n_sessions": 120,
            "oos_scored_start": None,
        }
        bad_insuff["report_json"] = verify_core.canonical_json(rep_b)
        store.insert_strategy_trial(c1b, fields=bad_insuff)
        c1b.commit()
        ok1b, errs1b = store.verify_strategy_trial_chain(c1b)
        assert ok1b is False
        assert any("report_json.oos.oos_scored_start 缺失或为空" in e for e in errs1b)
    finally:
        c1b.close()

    # 2) Forged `promote_check` with `oos_pass=0` mislabelled as `pass_dev` or `error` aborts!
    c2 = db.connect(":memory:")
    try:
        fam = "strategy:risk_adjusted:EQUITY_SPX"
        store.insert_strategy_trial(
            c2,
            fields=_build_strategy_trial_fields(
                c2,
                spec=SPEC_S1,
                spec_json=SPEC_JSON_S1,
                family=fam,
                mode="explore",
                verdict="pass_dev",
                dev_pass=1,
                is_first_for_hash=1,
            ),
        )
        c2.commit()
        for bad_verdict in ("pass_dev", "error"):
            forged_v = _build_strategy_trial_fields(
                c2,
                spec=SPEC_S1,
                spec_json=SPEC_JSON_S1,
                family=fam,
                mode="promote_check",
                verdict=bad_verdict,
                dev_pass=1,
                fdr_pass=1,
                oos_pass=0,
                fdr_m=1,
                fdr_threshold=0.10,
                is_first_for_hash=0,
                oos_end="2026-12-01",
            )
            with pytest.raises(sqlite3.IntegrityError):
                store.insert_strategy_trial(c2, fields=forged_v)
            c2.rollback()
    finally:
        c2.close()

    # 3) `family_already_promoted` blocks sibling spec in same `(hypothesis_family, proto)`.
    c3 = db.connect(":memory:")
    try:
        fam = "strategy:risk_adjusted:EQUITY_SPX"
        spec_sib, spec_json_sib = _make_price_spec(symbol="SPY", window=40)
        _seed_promotable_trial(c3, SPEC_S1, SPEC_JSON_S1, fam, fdr_m=1)
        store.insert_strategy_trial(
            c3,
            fields=_build_strategy_trial_fields(
                c3,
                spec=spec_sib,
                spec_json=spec_json_sib,
                family=fam,
                mode="explore",
                verdict="pass_dev",
                dev_pass=1,
                is_first_for_hash=1,
            ),
        )
        c3.commit()
        el_sib = store.evaluate_strategy_promote_eligibility(
            c3,
            engine_version="strategy-v1.0",
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=spec_sib.spec_hash(),
            spec_json=spec_json_sib,
            hypothesis_family=fam,
            data_fingerprint=FP_DEV_1,
            as_of="2026-12-10",
        )
        assert el_sib.eligible is False and el_sib.block_code == "family_already_promoted"

        # Direct insertion of a second `promotable` in the same family is caught by replay!
        store.insert_strategy_trial(
            c3,
            fields=_build_strategy_trial_fields(
                c3,
                spec=spec_sib,
                spec_json=spec_json_sib,
                family=fam,
                mode="promote_check",
                verdict="promotable",
                dev_pass=1,
                fdr_pass=1,
                oos_pass=1,
                fdr_m=1,
                fdr_threshold=0.10,
                is_first_for_hash=0,
                oos_end="2026-12-01",
                evidence_grade="dev_significant_oos_consistent",
            ),
        )
        c3.commit()
        ok3, errs3 = store.verify_strategy_trial_chain(c3)
        assert ok3 is False
        assert any("存在多个晋升规格" in e for e in errs3)
    finally:
        c3.close()


def test_error_verdict_writer_prevalidation_monotonic_ts_and_strategies_json_check():
    """Round-8 Sonnet A1 + M1 + M2 + M3 regressions:
    - `mode='promote_check', verdict='error', dev_pass=1` blocked by DDL CHECK (cannot brick FDR).
    - `insert_strategy_trial` rejects week dates, non-ISO dates, and backdated `created_at`.
    - Backdated `created_at` inserted via raw SQL is caught by `verify_strategy_trial_chain`.
    - Raw SQL `INSERT INTO strategies ... definition_json='not-json'` blocked by `json_valid`.
    """
    c = db.connect(":memory:")
    try:
        fam = "strategy:risk_adjusted:EQUITY_SPX"
        exp1 = _build_strategy_trial_fields(
            c,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family=fam,
            mode="explore",
            verdict="pass_dev",
            dev_pass=1,
            is_first_for_hash=1,
        )
        exp1["created_at"] = "2026-12-10T12:00:00+00:00"
        store.insert_strategy_trial(c, fields=exp1)
        c.commit()

        # Sonnet A1: `mode='promote_check', verdict='error', dev_pass=1` aborts at DDL CHECK.
        bad_err = _build_strategy_trial_fields(
            c,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family=fam,
            mode="promote_check",
            verdict="error",
            dev_pass=1,
            fdr_pass=None,
            oos_pass=None,
            p_value=0.004,
            is_first_for_hash=0,
        )
        bad_err["created_at"] = "2026-12-10T12:01:00+00:00"
        with pytest.raises(sqlite3.IntegrityError):
            store.insert_strategy_trial(c, fields=bad_err)
        c.rollback()

        # Clean `error` row with NULL dev/fdr/oos/grade inserts cleanly AND keeps chain valid!
        clean_err = _build_strategy_trial_fields(
            c,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family=fam,
            mode="promote_check",
            verdict="error",
            dev_pass=None,
            fdr_pass=None,
            oos_pass=None,
            fdr_m=None,
            fdr_threshold=None,
            p_value=None,
            is_first_for_hash=0,
        )
        clean_err["created_at"] = "2026-12-10T12:05:00+00:00"
        store.insert_strategy_trial(c, fields=clean_err)
        c.commit()
        ok_ce, errs_ce = store.verify_strategy_trial_chain(c)
        assert ok_ce is True and errs_ce == []

        # Hydrogen M1: `report_json="null"` / `"[]"` rejected by BOTH writer and DDL CHECK!
        for bad_rep_json in ("null", "[]"):
            f_null_rep = _build_strategy_trial_fields(
                c,
                spec=SPEC_S1,
                spec_json=SPEC_JSON_S1,
                family=fam,
                mode="explore",
                verdict="pass_dev",
                dev_pass=1,
                is_first_for_hash=0,
            )
            f_null_rep["created_at"] = "2026-12-10T12:08:00+00:00"
            f_null_rep["report_json"] = bad_rep_json
            with pytest.raises(ValueError, match="JSON 对象"):
                store.insert_strategy_trial(c, fields=f_null_rep)
            with pytest.raises(sqlite3.IntegrityError):
                _raw_insert_strategy_trial(c, f_null_rep)
            c.rollback()

        # Hydrogen M2: compact / week-date `created_at` prefixes rejected by writer upfront!
        for bad_ts in ("20261210T12:10:00+00:00", "2026-W50-1T12:10:00+00:00"):
            f_bad_ts = _build_strategy_trial_fields(
                c,
                spec=SPEC_S1,
                spec_json=SPEC_JSON_S1,
                family=fam,
                mode="explore",
                verdict="pass_dev",
                dev_pass=1,
                is_first_for_hash=0,
            )
            f_bad_ts["created_at"] = bad_ts
            with pytest.raises(ValueError, match="ISO-8601"):
                store.insert_strategy_trial(c, fields=f_bad_ts)

        # Hydrogen M3: domain `resolve_dev_scored_cutoff` / `compute_strategy_data_fingerprint` /
        # `validate_strategy` reject non-canonical `oos_start='2022-W01-1'` upfront.
        tiny_b = _build_e2e_cyclic_bundle(n_days=60)
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            sv.resolve_dev_scored_cutoff(SPEC_S1, tiny_b, oos_start="2022-W01-1")
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            sv.compute_strategy_data_fingerprint(SPEC_S1, tiny_b, oos_start="2022-W01-1")
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            sv.validate_strategy(SPEC_S1, tiny_b, mode="explore", oos_start="2022-W01-1")

        # Sonnet M1: `insert_strategy_trial` rejects week dates and compact dates upfront.
        for bad_field, bad_val in (("oos_end", "2024-W01-1"), ("dev_end", "20221130")):
            f_bad = _build_strategy_trial_fields(
                c,
                spec=SPEC_S1,
                spec_json=SPEC_JSON_S1,
                family=fam,
                mode="explore",
                verdict="pass_dev",
                dev_pass=1,
                is_first_for_hash=0,
            )
            f_bad["created_at"] = "2026-12-10T12:10:00+00:00"
            f_bad[bad_field] = bad_val
            with pytest.raises(ValueError, match="YYYY-MM-DD"):
                store.insert_strategy_trial(c, fields=f_bad)

        # Sonnet M3: raw SQL `definition_json='not-json'` blocked by `json_valid` CHECK.
        with pytest.raises(sqlite3.IntegrityError):
            c.execute(
                "INSERT INTO strategies (key, version, spec_hash, status, definition_json, "
                "latest_report_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
                (
                    "bad_raw_draft",
                    1,
                    SPEC_S1.spec_hash(),
                    "draft",
                    "not-json",
                    "2026-12-10T12:00:00+00:00",
                    "2026-12-10T12:00:00+00:00",
                ),
            )
        c.rollback()

        # Sonnet M2: backdated `created_at` rejected by writer AND caught by replay on raw SQL.
        backdated = _build_strategy_trial_fields(
            c,
            spec=SPEC_S1,
            spec_json=SPEC_JSON_S1,
            family=fam,
            mode="explore",
            verdict="pass_dev",
            dev_pass=1,
            is_first_for_hash=0,
        )
        backdated["created_at"] = "2026-12-09T00:00:00+00:00"
        with pytest.raises(ValueError, match="倒退"):
            store.insert_strategy_trial(c, fields=backdated)
        _raw_insert_strategy_trial(c, backdated)
        c.commit()
        ok_bd, errs_bd = store.verify_strategy_trial_chain(c)
        assert ok_bd is False
        assert any("created_at 倒退" in e for e in errs_bd)
    finally:
        c.close()


def _build_e2e_cyclic_bundle(*, n_days: int = 3_900) -> eng.MarketDataBundle:
    """Fast synthetic cyclic regime market bundle spanning 2011..2026 for real report-to-ledger."""
    days: list[str] = []
    cur = date(2011, 1, 3)
    while len(days) < n_days:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    bars: list[Bar] = []
    divs: dict[str, float] = {}
    px = 100.0
    for i, d_str in enumerate(days):
        phase = (i // 110) % 2
        drift = 0.0020 if phase == 0 else -0.0014
        wave = 0.003 * math.sin(i * 0.27) + 0.002 * math.cos(i * 0.13)
        r = drift + wave
        o_p = px
        c_p = max(5.0, px * (1.0 + r))
        hi = max(o_p, c_p) * 1.003
        lo = min(o_p, c_p) * 0.997
        bars.append(Bar(d_str, o_p, hi, lo, c_p, 1_000_000.0))
        if i > 0 and i % 63 == 0:
            divs[d_str] = round(c_p * 0.004, 4)
        else:
            pass
        px = c_p
    us3m = tuple((d, 3.0) for d in days)
    return eng.MarketDataBundle(
        bars_by_symbol={"SPY": tuple(bars)},
        dividends_by_symbol={"SPY": divs},
        coverage_by_symbol={"SPY": tr.DividendCoverageWindow(days[0], days[-1])},
        us3m_fixings=us3m,
        symbol_data_tiers={"SPY": "tradeable_etf"},
    )


def _trial_fields_from_report(
    conn: sqlite3.Connection,
    *,
    spec_json: str,
    rep: sv.StrategyValidationReport,
    created_at: str,
    is_first_for_hash: int,
    fdr_m: int | None = None,
    fdr_threshold: float | None = None,
) -> dict:
    oos_scored = rep.oos.oos_scored_start if rep.oos is not None else None
    lineage = store.compute_strategy_lineage_snapshot(
        conn,
        spec_json=spec_json,
        hypothesis_family=rep.hypothesis_family,
        protocol_version=rep.protocol_version,
        spec_hash=rep.spec_hash,
        oos_start=rep.oos_start,
        oos_scored_start=oos_scored,
        is_new_first_for_hash=(is_first_for_hash == 1 and rep.p_family is not None),
    )
    fdr_int = None if rep.fdr_pass is None else (1 if rep.fdr_pass else 0)
    dev_int = None if rep.dev_pass is None else (1 if rep.dev_pass else 0)
    oos_int = None if rep.oos_pass is None else (1 if rep.oos_pass else 0)
    consumed = 1 if (rep.mode == "promote_check" and dev_int == 1 and fdr_int == 1) else 0
    return {
        "created_at": created_at,
        "engine_version": rep.engine_version,
        "protocol_version": rep.protocol_version,
        "spec_hash": rep.spec_hash,
        "spec_json": spec_json,
        "hypothesis_family": rep.hypothesis_family,
        "objective_enum": rep.objective_enum,
        "mode": rep.mode,
        "actor": "human",
        "actor_id": "e2e-tester",
        "strategy_id": None,
        "data_fingerprint": rep.data_fingerprint,
        "data_tier": rep.data_tier,
        "survivorship_unverified": 1 if rep.survivorship_unverified else 0,
        "dev_start": rep.dev_start,
        "dev_end": rep.dev_end,
        "oos_start": rep.oos_start,
        "oos_end": rep.oos_end,
        "n_sessions_dev": rep.n_sessions_dev,
        "n_sessions_oos": rep.n_sessions_oos if rep.mode == "promote_check" else None,
        "stat_obs": rep.stat_obs_stage_a,
        "p_value": rep.p_family,
        "n_perm": rep.n_perm_total,
        "perm_seed": rep.perm_seed,
        "is_first_for_hash": is_first_for_hash,
        "fdr_m": fdr_m,
        "fdr_threshold": fdr_threshold,
        "fdr_pass": fdr_int,
        "dev_pass": dev_int,
        "oos_pass": oos_int,
        "oos_peek_count": int(lineage["lineage_peeks_before"]) + consumed,
        "verdict": rep.verdict,
        "evidence_grade": rep.evidence_grade,
        "lineage_json": verify_core.canonical_json(lineage),
        "python_version": (
            f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        ),
        "report_json": verify_core.canonical_json(rep.to_dict()),
    }


def test_real_validate_strategy_report_to_ledger_and_promote_e2e():
    """Sonnet R8 M4 + Hydrogen R7 A1 real E2E regression:
    Feeds real `sv.validate_strategy(...)` reports (`explore` -> `promote_check/promotable` AND
    zero-OOS-session `insufficient_oos`) through `compute_strategy_lineage_snapshot` ->
    `insert_strategy_trial` -> `verify_strategy_trial_chain` -> `create_strategy_version`.
    """
    bundle = _build_e2e_cyclic_bundle(n_days=3_900)
    as_of = bundle.bars_by_symbol["SPY"][-1].date

    # 1) Full E2E: explore -> eligibility -> promote_check/promotable -> promoted strategy row!
    c1 = db.connect(":memory:")
    try:
        rep_exp = sv.validate_strategy(SPEC_S1, bundle, mode="explore")
        assert rep_exp.verdict == "pass_dev" and rep_exp.dev_pass is True
        store.insert_strategy_trial(
            c1,
            fields=_trial_fields_from_report(
                c1,
                spec_json=SPEC_JSON_S1,
                rep=rep_exp,
                created_at="2026-12-10T10:00:00+00:00",
                is_first_for_hash=1,
            ),
        )
        c1.commit()

        # Seed passing Dev MC runs required by `strategy-proto-v1.2` before OOS unseal.
        _seed_passing_dev_mc_runs(
            c1,
            spec_hash=rep_exp.spec_hash,
            data_fingerprint=rep_exp.data_fingerprint,
        )
        c1.commit()

        el = store.evaluate_strategy_promote_eligibility(
            c1,
            engine_version=rep_exp.engine_version,
            protocol_version=rep_exp.protocol_version,
            spec_hash=rep_exp.spec_hash,
            spec_json=SPEC_JSON_S1,
            hypothesis_family=rep_exp.hypothesis_family,
            data_fingerprint=rep_exp.data_fingerprint,
            as_of=as_of,
            data_tier=rep_exp.data_tier,
            survivorship_unverified=rep_exp.survivorship_unverified,
        )
        assert el.eligible is True

        rep_prom = sv.validate_strategy(
            SPEC_S1,
            bundle,
            mode="promote_check",
            fdr_pass=True,
            oos_peek_count=el.lineage_peeks_before + 1,
        )
        assert rep_prom.verdict == "promotable" and rep_prom.oos_pass is True
        store.insert_strategy_trial(
            c1,
            fields=_trial_fields_from_report(
                c1,
                spec_json=SPEC_JSON_S1,
                rep=rep_prom,
                created_at="2026-12-10T10:05:00+00:00",
                is_first_for_hash=0,
                fdr_m=1,
                fdr_threshold=verify_core.FDR_ALPHA,
            ),
        )
        c1.commit()

        ok, errs = store.verify_strategy_trial_chain(c1)
        assert ok is True and errs == []

        promoted = store.create_strategy_version(
            c1,
            key="synth_e2e_spy",
            spec_hash=SPEC_S1.spec_hash(),
            definition_json=SPEC_JSON_S1,
            created_at="2026-12-10T10:10:00+00:00",
            status="promoted",
            latest_report_json=verify_core.canonical_json(rep_prom.to_dict()),
        )
        c1.commit()
        assert promoted["status"] == "promoted"
        ok_post, errs_post = store.verify_strategy_trial_chain(c1)
        assert ok_post is True and errs_post == []
    finally:
        c1.close()

    # 2) Real zero-OOS-session `insufficient_oos` from `validate_strategy` persists & replays OK!
    c2 = db.connect(":memory:")
    try:
        dev_only_bundle = bundle.truncate_as_of("2022-11-30")
        rep_e = sv.validate_strategy(SPEC_S1, dev_only_bundle, mode="explore")
        assert rep_e.verdict == "pass_dev"
        store.insert_strategy_trial(
            c2,
            fields=_trial_fields_from_report(
                c2,
                spec_json=SPEC_JSON_S1,
                rep=rep_e,
                created_at="2026-12-10T11:00:00+00:00",
                is_first_for_hash=1,
            ),
        )
        rep_z = sv.validate_strategy(
            SPEC_S1,
            dev_only_bundle,
            mode="promote_check",
            fdr_pass=True,
            oos_peek_count=1,
        )
        assert rep_z.verdict == "insufficient_oos"
        assert rep_z.n_sessions_oos == 0 and rep_z.oos is not None
        assert rep_z.oos.oos_scored_start is None
        store.insert_strategy_trial(
            c2,
            fields=_trial_fields_from_report(
                c2,
                spec_json=SPEC_JSON_S1,
                rep=rep_z,
                created_at="2026-12-10T11:05:00+00:00",
                is_first_for_hash=0,
                fdr_m=1,
                fdr_threshold=verify_core.FDR_ALPHA,
            ),
        )
        c2.commit()
        ok_z, errs_z = store.verify_strategy_trial_chain(c2)
        assert ok_z is True and errs_z == []
    finally:
        c2.close()
