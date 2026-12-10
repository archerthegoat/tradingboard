"""Tamper-proof Migration #20 `strategies` & `strategy_trials` ledger tests (v3.3-p2b)."""

from __future__ import annotations

import json
import sqlite3
import sys

import pytest

from app import db
from app.data import store
from app.domain import verify_core

HASH_S1 = "1" * 64
HASH_S2 = "2" * 64
HASH_E1 = "a" * 64
HASH_E2 = "b" * 64
FP_DEV_1 = "f" * 64
FP_DEV_2 = "e" * 64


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
    spec_hash: str = HASH_S1,
    family: str = "strategy:risk_adjusted:EQUITY_SPX",
    objective_enum: str = "risk_adjusted",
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
    oos_end: str | None = None,
    ref_events: list[dict] | None = None,
    engine_version: str = "strategy-v1.0",
    protocol_version: str = "strategy-proto-v1.0",
    strategy_id: int | None = None,
) -> dict:
    lineage = store.compute_strategy_lineage_snapshot(
        conn,
        hypothesis_family=family,
        protocol_version=protocol_version,
        spec_hash=spec_hash,
        ref_events=ref_events or [],
        oos_scored_start=oos_start,
        embargo_sessions=21,
        is_new_first_for_hash=(is_first_for_hash == 1 and p_value is not None),
    )
    consumed = 1 if (mode == "promote_check" and dev_pass == 1 and fdr_pass == 1) else 0
    oos_peek_count = int(lineage["lineage_peeks_before"]) + consumed
    rep = {
        "verdict": verdict,
        "spec_hash": spec_hash,
        "mode": mode,
        "hypothesis_family": family,
    }
    return {
        "created_at": "2026-12-10T00:00:00+00:00",
        "engine_version": engine_version,
        "protocol_version": protocol_version,
        "spec_hash": spec_hash,
        "spec_json": "{}",
        "hypothesis_family": family,
        "objective_enum": objective_enum,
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
            "WHERE tbl_name = 'event_trials' ORDER BY type, name"
        )
    )
    pre_snapshot = [(r[0], r[1], r[2]) for r in pre_sql]

    # Apply Migration #20 and re-run _ensure_schema (idempotency check)
    db._ensure_schema(c_pre, memory=True)
    db._ensure_schema(c_pre, memory=True)
    assert c_pre.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    assert len(db.MIGRATIONS) == 20

    post_sql = list(
        c_pre.execute(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE tbl_name = 'event_trials' ORDER BY type, name"
        )
    )
    assert [(r[0], r[1], r[2]) for r in post_sql] == pre_snapshot
    ok, errs = store.verify_strategy_trial_chain(c_pre)
    assert ok is True and errs == []
    c_pre.close()


def test_strategies_versioning_and_one_promoted_per_key_index(conn: sqlite3.Connection):
    s1 = store.create_strategy_version(
        conn,
        key="synth_trend_v1",
        spec_hash=HASH_S1,
        definition_json="{}",
        created_at="2026-12-01T00:00:00+00:00",
        status="promoted",
    )
    s2 = store.create_strategy_version(
        conn,
        key="synth_trend_v1",
        spec_hash=HASH_S2,
        definition_json="{}",
        created_at="2026-12-02T00:00:00+00:00",
        status="draft",
    )
    conn.commit()
    assert s1["version"] == 1 and s2["version"] == 2

    # Second promoted row for same key MUST abort via partial unique index
    with pytest.raises(sqlite3.IntegrityError):
        store.update_strategy_status(conn, int(s2["id"]), "promoted", "2026-12-03T00:00:00+00:00")
    conn.rollback()

    # After unpublishing v1, v2 can be promoted cleanly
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
    f2 = _build_strategy_trial_fields(conn, spec_hash=HASH_S2, family="strategy:drawdown:VOL_VIX")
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

    # 7) Family drift on same spec_hash aborts
    f_drift = _build_strategy_trial_fields(
        conn, spec_hash=HASH_S1, family="strategy:risk_adjusted:CREDIT", is_first_for_hash=0
    )
    with pytest.raises(sqlite3.IntegrityError, match="hypothesis_family is immutable"):
        store.insert_strategy_trial(conn, fields=f_drift)
    conn.rollback()

    # 8) Table CHECK blocks promotable on synthetic_tr / survivorship_unverified=1 / missing grade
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
    """Verifies cross-table watermark replay, shared <=3 OOS peek budget, NULL oos_end fail-closed,
    and all four HTTP 409 preconditions (G1–G4) including 182-day recheck cadence."""
    # Seed upstream event_trials: family `vol_term` has 1 explore + 2 promote_check peeks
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

    refs = [
        {
            "event_key": "synth_vol_inv",
            "event_version": "v1",
            "event_spec_hash": HASH_E1,
            "events_version": "v2.1",
            "event_id": None,
            "hypothesis_family": "vol_term",
        }
    ]
    strat_fam = "strategy:risk_adjusted:EQUITY_SPX+vol_term"

    # G1 fails before any explore pass_dev row exists
    el_g1 = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version="strategy-proto-v1.0",
        spec_hash=HASH_S1,
        hypothesis_family=strat_fam,
        data_fingerprint=FP_DEV_1,
        ref_events=refs,
        as_of="2026-12-10",
    )
    assert el_g1.eligible is False and el_g1.block_code == "missing_matching_pass_dev"

    # Insert matching explore pass_dev row (lineage_peeks_before=2 carried forward!)
    exp_row = store.insert_strategy_trial(
        conn,
        fields=_build_strategy_trial_fields(
            conn,
            spec_hash=HASH_S1,
            family=strat_fam,
            mode="explore",
            verdict="pass_dev",
            dev_pass=1,
            is_first_for_hash=1,
            ref_events=refs,
        ),
    )
    conn.commit()
    assert exp_row["oos_peek_count"] == 2
    lin = json.loads(exp_row["lineage_json"])
    assert lin["n_trials_lineage"] == 2  # 1 strategy trial + 1 event trial
    assert lin["lineage_peeks_before"] == 2
    assert lin["event_trials_watermark_id"] == 3

    # Mismatched engine_version or data_fingerprint STILL fails G1
    el_ver = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.1",
        protocol_version="strategy-proto-v1.0",
        spec_hash=HASH_S1,
        hypothesis_family=strat_fam,
        data_fingerprint=FP_DEV_1,
        ref_events=refs,
        as_of="2026-12-10",
    )
    assert el_ver.eligible is False and el_ver.block_code == "missing_matching_pass_dev"

    # Matching key is eligible (lineage_peeks_before = 2 < 3 -> 1 peek left!)
    el_ok = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version="strategy-proto-v1.0",
        spec_hash=HASH_S1,
        hypothesis_family=strat_fam,
        data_fingerprint=FP_DEV_1,
        ref_events=refs,
        as_of="2026-12-10",
    )
    assert el_ok.eligible is True and el_ok.lineage_peeks_before == 2

    # Consume 3rd (final) peek as insufficient_oos
    prom_insuff = store.insert_strategy_trial(
        conn,
        fields=_build_strategy_trial_fields(
            conn,
            spec_hash=HASH_S1,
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
            ref_events=refs,
        ),
    )
    conn.commit()
    assert prom_insuff["oos_peek_count"] == 3

    # Verify full chain replays cleanly across both tables!
    ok, errs = store.verify_strategy_trial_chain(conn)
    assert ok is True and errs == []

    # Before 182 days -> G3 blocks with recheck_cadence_not_reached
    el_g3 = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version="strategy-proto-v1.0",
        spec_hash=HASH_S1,
        hypothesis_family=strat_fam,
        data_fingerprint=FP_DEV_1,
        ref_events=refs,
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
        protocol_version="strategy-proto-v1.0",
        spec_hash=HASH_S1,
        hypothesis_family=strat_fam,
        data_fingerprint=FP_DEV_1,
        ref_events=refs,
        as_of="2026-12-10",
    )
    assert el_g4.eligible is False and el_g4.block_code == "oos_peek_budget_exhausted"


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
    refs = [
        {
            "event_key": "synth_credit",
            "event_version": "v1",
            "event_spec_hash": HASH_E2,
            "events_version": "v2.1",
            "event_id": None,
            "hypothesis_family": "credit_spread",
        }
    ]
    el = store.evaluate_strategy_promote_eligibility(
        conn,
        engine_version="strategy-v1.0",
        protocol_version="strategy-proto-v1.0",
        spec_hash=HASH_S2,
        hypothesis_family="strategy:risk_adjusted:EQUITY_SPX+credit_spread",
        data_fingerprint=FP_DEV_1,
        ref_events=refs,
        as_of="2026-12-10",
    )
    assert el.eligible is False and el.block_code == "lineage_peek_end_unknown"
