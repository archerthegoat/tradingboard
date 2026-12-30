"""Comprehensive tests for Wave B3 `strategy-proto-v1.1`, Migration #23, and G1–G5 gates.

Covers:
1. Protocol version constants & atomic Migration #22 -> #23 upgrade preserving existing
   `strategy-proto-v1.0` rows byte-identically, verifying unbroken hash chain across v1.0 + v1.1,
   per-protocol FDR bucket & `is_first_for_hash` isolation, cross-protocol OOS peek preservation,
   and all 4 tamper-proof SQLite triggers.
2. G1: Backward `warmup_sessions` decoupled from causal forward `embargo_sessions` (preserves
   `RATE_SHOCK_2022` for `SMA(200)` and avoids 5-year chop for `pct_lookback=1260` while keeping
   zero OOS leakage).
3. G2: Strict Pareto fold dominance (`CAGR_strat > CAGR_B` AND `Ulcer_strat < Ulcer_B`) for
   `drawdown` WF folds when `CAGR_B <= 0` (`fold_note == "bear_pareto_dominance"`).
4. G3: `pct_threshold` perturbation on 0.05 grid `[0.05, 0.95]`, exact common scored start window
   `[t0_common .. dev_end]`, and distribution-level plateau robustness (`median >= 0.60`,
   `pass_fraction_40 >= 0.75`, `worst >= -0.10`, and `len <= 2` requiring all `>= 0.50`).
5. G4: Gap-safe contiguous-segment Bartlett HAC & Ulcer in LOCO, plus `drawdown` crisis-insurance
   discipline (`cagr_giveup_rem_pp <= 1.50`, `ulcer_strat_rem <= 1.05 * ulcer_b_rem`, and
   `>= 2` distinct historical crises with `delta_mdd > 0` so 1-crisis flukes fail).
6. G5: Multi-asset (`N >= 2`) full-investment band `e_bar in [0.10, 1.00]` with L1 weight-vector
   dispersion (`>= 0.15`) + material rebalance count (`>= 10` Dev / `>= 4` OOS) while strictly
   rejecting static buy-and-hold and preserving `N == 1` `[0.10, 0.95]` band.
"""

from __future__ import annotations

import json
import math
import random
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

Bar = tr.Bar

FP_DEV_V1 = "1" * 64
FP_DEV_V11 = "2" * 64


def _trading_dates(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _make_price_spec(
    *,
    symbol: str = "ETF_BROAD",
    window: int = 200,
    objective: sp.ObjectiveEnum = "risk_adjusted",
    hysteresis: dict | None = None,
    stops: dict | None = None,
    execution: dict | None = None,
    schema_version: str = "strategy/1",
) -> tuple[sp.StrategySpec, str]:
    raw = {
        "schema_version": schema_version,
        "name": f"Synth {symbol} SMA{window}",
        "description": "Synthetic test spec for strategy-proto-v1.1.",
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
        "hysteresis": hysteresis or {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": stops or {"mode": "none"},
        "execution": execution
        or {
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "commission_bps": 1.0,
            "spread_bps": 2.0,
            "slippage_bps": 3.0,
        },
    }
    parsed = sp.parse_strategy_spec(raw)
    return parsed, json.dumps(raw, sort_keys=True)


def _bars_from_daily_returns(dates: list[str], returns: list[float], start_px: float = 100.0):
    bars: list[Bar] = []
    px = start_px
    for d_str, r in zip(dates, returns, strict=True):
        o_p = px * (1.0 + 0.3 * r)
        c_p = px * (1.0 + r)
        hi = max(o_p, c_p) * 1.003
        lo = min(o_p, c_p) * 0.997
        bars.append(Bar(d_str, o_p, hi, lo, c_p, 1_000_000.0))
        px = c_p
    return tuple(bars)


def _bundle_from_returns(
    dates: list[str],
    returns_by_sym: dict[str, list[float]],
    us3m_pct: float = 2.0,
) -> eng.MarketDataBundle:
    bars_by_sym = {
        sym: _bars_from_daily_returns(dates, rets) for sym, rets in returns_by_sym.items()
    }
    divs = {sym: {} for sym in returns_by_sym}
    cov = {sym: tr.DividendCoverageWindow(dates[0], dates[-1]) for sym in returns_by_sym}
    tiers: dict[str, tr.DataTier] = {sym: "tradeable_etf" for sym in returns_by_sym}
    return eng.MarketDataBundle(
        bars_by_symbol=bars_by_sym,
        dividends_by_symbol=divs,
        coverage_by_symbol=cov,
        us3m_fixings=tuple((d, us3m_pct) for d in dates),
        symbol_data_tiers=tiers,
    )


def _raw_insert_trial_row(conn: sqlite3.Connection, fields: dict) -> sqlite3.Row:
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
        f"INSERT INTO strategy_trials ({', '.join(cols)}) VALUES ({placeholders})", values
    )
    saved = conn.execute("SELECT * FROM strategy_trials WHERE id = ?", (cur.lastrowid,)).fetchone()
    assert saved is not None
    return saved


# ---------------------------------------------------------------------------
# 1. Protocol Constants & Migration #22 -> #23 Backward-Compatible Upgrade
# ---------------------------------------------------------------------------


def test_protocol_version_constants_and_active_v1_1():
    assert sp.STRATEGY_PROTOCOL_VERSION == "strategy-proto-v1.2"
    assert set(sp.LEGACY_STRATEGY_PROTOCOL_VERSIONS) == {
        "strategy-proto-v1.0",
        "strategy-proto-v1.1",
    }
    assert set(sp.SUPPORTED_STRATEGY_PROTOCOL_VERSIONS) == {
        "strategy-proto-v1.0",
        "strategy-proto-v1.1",
        "strategy-proto-v1.2",
        "strategy-proto-v1.3",
        "strategy-proto-v1.4",
        "strategy-proto-v1.5",
        "strategy-proto-v1.6",
    }


def test_migration_22_to_23_preserves_v1_0_rows_byte_identically_and_appends_v1_1():
    """Real Migration #22 -> #23 upgrade test:
    - Existing v1.0 rows (including SMA(200) embargo=199 and v1.0-promoted strategy) survive
      100% byte-identical (`id`, `prev_row_hash`, `row_hash`, all 39 columns).
    - `verify_strategy_trial_chain` passes on upgraded v1.0 rows AND after appending new v1.1 rows.
    - Same `spec_hash` cleanly registers `is_first_for_hash=1` in v1.1 (isolated FDR bucket), while
      duplicate `is_first_for_hash=1` within v1.1 is aborted by trigger.
    - Cross-protocol sealed OOS peek budget is preserved (v1.0 peek still counts against <= 3 cap).
    """
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(db.SCHEMA.read_text())
        for idx, script in enumerate(db.MIGRATIONS[:22], start=1):
            conn.executescript(f"BEGIN; {script} PRAGMA user_version = {idx}; COMMIT;")
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 22

        spec_sma200, spec_json_sma200 = _make_price_spec(symbol="SPY", window=200)
        sh1 = spec_sma200.spec_hash()
        fam1 = "strategy:risk_adjusted:EQUITY_SPX"
        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

        # Seed a legacy v1.0 explore + promotable trial pair (embargo=199) at Migration #22.
        emb_v10 = sp.effective_embargo_sessions_for_protocol(spec_sma200, "strategy-proto-v1.0")
        assert emb_v10 == 199

        lin_v10_exp = {
            "refs": [],
            "event_trials_watermark_id": 0,
            "event_trials_head_hash": None,
            "event_families": [],
            "strategy_family_trials_incl": 1,
            "strategy_family_peeks_before": 0,
            "n_trials_lineage": 1,
            "lineage_peeks_before": 0,
            "oos_scored_start": verify_core.FINAL_OOS_START,
            "embargo_sessions": emb_v10,
        }
        v10_exp_fields = {
            "created_at": "2026-10-01T00:00:00+00:00",
            "engine_version": "strategy-v1.0",
            "protocol_version": "strategy-proto-v1.0",
            "spec_hash": sh1,
            "spec_json": spec_json_sma200,
            "hypothesis_family": fam1,
            "objective_enum": "risk_adjusted",
            "mode": "explore",
            "actor": "human",
            "actor_id": "legacy_user",
            "strategy_id": None,
            "data_fingerprint": FP_DEV_V1,
            "data_tier": "tradeable_etf",
            "survivorship_unverified": 0,
            "dev_start": "2006-01-04",
            "dev_end": "2022-02-15",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": None,
            "n_sessions_dev": 3900,
            "n_sessions_oos": None,
            "stat_obs": 0.72,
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
            "lineage_json": verify_core.canonical_json(lin_v10_exp),
            "python_version": py_ver,
            "report_json": verify_core.canonical_json(
                {
                    "verdict": "pass_dev",
                    "spec_hash": sh1,
                    "mode": "explore",
                    "hypothesis_family": fam1,
                }
            ),
        }
        _raw_insert_trial_row(conn, v10_exp_fields)

        v10_prom_fields = {
            **v10_exp_fields,
            "created_at": "2026-10-02T00:00:00+00:00",
            "mode": "promote_check",
            "oos_end": "2026-09-30",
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
                    "spec_hash": sh1,
                    "mode": "promote_check",
                    "hypothesis_family": fam1,
                }
            ),
        }
        _raw_insert_trial_row(conn, v10_prom_fields)

        # Also create an existing v1.0-promoted strategy in `strategies` BEFORE Migration #23.
        conn.execute(
            "INSERT INTO strategies "
            "(key, version, spec_hash, status, definition_json, latest_report_json, "
            "created_at, updated_at) "
            "VALUES (?, 1, ?, 'promoted', ?, NULL, ?, ?)",
            (
                "legacy_sma200",
                sh1,
                spec_json_sma200,
                "2026-10-02T00:00:00+00:00",
                "2026-10-02T00:00:00+00:00",
            ),
        )
        conn.commit()

        # Snapshot pre-migration rows & event_trials SQL byte-for-byte.
        pre_rows = [tuple(r) for r in conn.execute("SELECT * FROM strategy_trials ORDER BY id ASC")]
        pre_ev_sql = [
            tuple(r)
            for r in conn.execute(
                "SELECT type, name, sql FROM sqlite_master "
                "WHERE tbl_name = 'event_trials' AND type IN ('table', 'trigger') "
                "ORDER BY type, name"
            )
        ]
        assert len(pre_rows) == 2

        # Apply Migrations #23..#30 (and re-run idempotently).
        db._ensure_schema(conn, memory=True)
        db._ensure_schema(conn, memory=True)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 36
        assert len(db.MIGRATIONS) == 36

        # 1) Existing v1.0 rows, event_trials SQL, and all 5 strategy_trials indexes preserved!
        post_rows = [
            tuple(r) for r in conn.execute("SELECT * FROM strategy_trials ORDER BY id ASC")
        ]
        post_ev_sql = [
            tuple(r)
            for r in conn.execute(
                "SELECT type, name, sql FROM sqlite_master "
                "WHERE tbl_name = 'event_trials' AND type IN ('table', 'trigger') "
                "ORDER BY type, name"
            )
        ]
        st_indexes = {
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'index' AND tbl_name = 'strategy_trials'"
            )
        }
        assert post_rows == pre_rows
        assert post_ev_sql == pre_ev_sql
        assert {
            "idx_strategy_trials_spec_hash",
            "idx_strategy_trials_family",
            "idx_strategy_trials_gate_key",
            "idx_strategy_trials_proto_first",
            "idx_strategy_trials_fam_proto_verdict",
        }.issubset(st_indexes)

        # 2) Chain + triggers + v1.0 promoted strategy verify cleanly!
        ok_pre, errs_pre = store.verify_strategy_trial_chain(conn)
        assert ok_pre is True and errs_pre == []

        # 3) Active v1.1 FDR bucket is completely clean (zero contamination from legacy v1.0)!
        assert store.list_strategy_fdr_registered_trials(conn) == []
        v10_fdr = store.list_strategy_fdr_registered_trials(
            conn, protocol_version="strategy-proto-v1.0"
        )
        assert len(v10_fdr) == 1 and v10_fdr[0]["spec_hash"] == sh1
        assert store.has_first_strategy_trial_for_hash(conn, sh1) is False

        # 4) Legacy v1.0 rejected for new promote eligibility; active v1.1 accepted.
        el_legacy = store.evaluate_strategy_promote_eligibility(
            conn,
            engine_version="strategy-v1.0",
            protocol_version="strategy-proto-v1.0",
            spec_hash=sh1,
            spec_json=spec_json_sma200,
            hypothesis_family=fam1,
            data_fingerprint=FP_DEV_V11,
            as_of="2026-12-10",
        )
        assert (
            el_legacy.eligible is False and el_legacy.block_code == "unsupported_protocol_version"
        )

        # 5) Append new `strategy-proto-v1.1` explore row for SAME spec_hash (is_first=1, emb=21).
        lin_v11 = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=spec_json_sma200,
            hypothesis_family=fam1,
            spec_hash=sh1,
            is_new_first_for_hash=True,
        )
        assert lin_v11["embargo_sessions"] == 21
        assert lin_v11["strategy_family_trials_incl"] == 1  # clean v1.1 bucket
        assert lin_v11["strategy_family_peeks_before"] == 1  # preserved v1.0 sealed OOS peek!

        v11_exp = store.insert_strategy_trial(
            conn,
            fields={
                "created_at": "2026-12-01T00:00:00+00:00",
                "engine_version": "strategy-v1.0",
                "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
                "spec_hash": sh1,
                "spec_json": spec_json_sma200,
                "hypothesis_family": fam1,
                "objective_enum": "risk_adjusted",
                "mode": "explore",
                "actor": "human",
                "actor_id": "v11_tester",
                "strategy_id": None,
                "data_fingerprint": FP_DEV_V11,
                "data_tier": "tradeable_etf",
                "survivorship_unverified": 0,
                "dev_start": "2006-01-04",
                "dev_end": "2022-10-31",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": None,
                "n_sessions_dev": 4100,
                "n_sessions_oos": None,
                "stat_obs": 0.91,
                "p_value": 0.004,
                "n_perm": 5000,
                "perm_seed": "seed-v11",
                "is_first_for_hash": 1,
                "fdr_m": None,
                "fdr_threshold": None,
                "fdr_pass": None,
                "dev_pass": 1,
                "oos_pass": None,
                "oos_peek_count": 1,
                "verdict": "pass_dev",
                "evidence_grade": None,
                "lineage_json": verify_core.canonical_json(lin_v11),
                "python_version": py_ver,
                "report_json": verify_core.canonical_json(
                    {
                        "verdict": "pass_dev",
                        "spec_hash": sh1,
                        "mode": "explore",
                        "hypothesis_family": fam1,
                        "n_sessions_dev": 4100,
                        "min_trl_sessions": 420.0,
                        "min_trl_passed": True,
                        "regime_collapse_detected": False,
                    }
                ),
            },
        )
        conn.commit()
        assert v11_exp["id"] == 3
        assert v11_exp["prev_row_hash"] == post_rows[-1][-1]
        assert v11_exp["protocol_version"] == sp.STRATEGY_PROTOCOL_VERSION

        # 6) Duplicate `is_first_for_hash=1` within v1.1 MUST abort via trigger!
        with pytest.raises(sqlite3.IntegrityError, match="duplicate is_first_for_hash"):
            store.insert_strategy_trial(
                conn,
                fields={
                    **dict(v11_exp),
                    "created_at": "2026-12-02T00:00:00+00:00",
                    "is_first_for_hash": 1,
                },
            )
        conn.rollback()

        # 7) Family drift within v1.1, bad protocol_version, UPDATE, DELETE all abort via triggers!
        with pytest.raises(sqlite3.IntegrityError, match="hypothesis_family is immutable"):
            store.insert_strategy_trial(
                conn,
                fields={
                    **dict(v11_exp),
                    "created_at": "2026-12-02T00:00:00+00:00",
                    "hypothesis_family": "strategy:risk_adjusted:FORGED_FAMILY",
                    "is_first_for_hash": 0,
                },
            )
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            store.insert_strategy_trial(
                conn,
                fields={
                    **dict(v11_exp),
                    "created_at": "2026-12-02T00:00:00+00:00",
                    "protocol_version": "strategy-proto-v9.9",
                    "is_first_for_hash": 0,
                },
            )
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE strategy_trials SET verdict = 'error' WHERE id = 1")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM strategy_trials WHERE id = 1")

        # 8) Seed passing Dev MC runs, promote active trial & verify full chain passes 100%!
        for mc_idx, (eng_name, scen_id) in enumerate(
            (
                ("block_bootstrap", "stationary_block"),
                ("timing_jitter", "timing_friction_jitter"),
                ("regime_stress", "crisis_2x_overweight"),
            ),
            start=1,
        ):
            store.save_simulation_run(
                conn,
                created_at=f"2026-12-02T00:0{mc_idx}:00+00:00",
                mc_version="mc-v1.0",
                engine=eng_name,
                scenario_id=scen_id,
                strategy_id=None,
                event_id=None,
                spec_hash=sh1,
                data_fingerprint=FP_DEV_V11,
                config_hash=f"{mc_idx:064x}",
                mc_seed=f"seed-mc-{mc_idx}",
                split="dev_only",
                n_paths=1000,
                horizon_sessions=504,
                actor="agent",
                actor_id="v11_tester",
                report_json=verify_core.canonical_json(
                    {
                        "valid": True,
                        "split": "dev_only",
                        "engine": eng_name,
                        "scenario_id": scen_id,
                        "max_drawdown_pct": {"p95": 14.5},
                    }
                ),
            )
        conn.commit()
        el_v11 = store.evaluate_strategy_promote_eligibility(
            conn,
            engine_version="strategy-v1.0",
            spec_hash=sh1,
            spec_json=spec_json_sma200,
            hypothesis_family=fam1,
            data_fingerprint=FP_DEV_V11,
            as_of="2026-12-10",
        )
        assert el_v11.eligible is True and el_v11.lineage_peeks_before == 1

        lin_v11_prom = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=spec_json_sma200,
            hypothesis_family=fam1,
            spec_hash=sh1,
            is_new_first_for_hash=False,
        )
        v11_prom = store.insert_strategy_trial(
            conn,
            fields={
                **dict(v11_exp),
                "created_at": "2026-12-03T00:00:00+00:00",
                "mode": "promote_check",
                "oos_end": "2026-12-01",
                "n_sessions_oos": 700,
                "is_first_for_hash": 0,
                "fdr_m": 1,
                "fdr_threshold": 0.10,
                "fdr_pass": 1,
                "oos_pass": 1,
                "oos_peek_count": 2,
                "verdict": "promotable",
                "evidence_grade": "dev_significant_oos_consistent",
                "lineage_json": verify_core.canonical_json(lin_v11_prom),
                "report_json": verify_core.canonical_json(
                    {
                        "verdict": "promotable",
                        "spec_hash": sh1,
                        "mode": "promote_check",
                        "hypothesis_family": fam1,
                    }
                ),
            },
        )
        conn.commit()
        assert v11_prom["id"] == 4 and v11_prom["oos_peek_count"] == 2

        # New strategy row promoted under v1.1 passes DB trigger AND chain audit!
        s_new = store.create_strategy_version(
            conn,
            key="v11_sma200",
            spec_hash=sh1,
            definition_json=spec_json_sma200,
            created_at="2026-12-03T00:00:00+00:00",
            status="promoted",
        )
        conn.commit()
        assert s_new["status"] == "promoted"

        ok_final, errs_final = store.verify_strategy_trial_chain(conn)
        assert ok_final is True and errs_final == []
        # Active v1.1 FDR has 1 row; total readable rows = 4 (2 v1.0 + 2 v1.1).
        assert len(store.list_strategy_fdr_registered_trials(conn)) == 1
        assert len(store.list_strategy_trials(conn, protocol_version="all")) == 4
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 2. G1 — Decouple Backward `warmup_sessions` from Forward `embargo_sessions`
# ---------------------------------------------------------------------------


def test_g1_decoupled_warmup_and_causal_forward_embargo():
    sma200, _ = _make_price_spec(symbol="ETF_BROAD", window=200)
    assert sp.warmup_sessions(sma200) == 199
    assert sp.effective_embargo_sessions(sma200) == 21
    assert sp.effective_embargo_sessions_for_protocol(sma200, "strategy-proto-v1.0") == 199

    # Realized vol with pct_lookback=1260: warmup=1280, embargo=21 (no 5-year Dev chop!).
    rv_spec = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "Long Lookback Vol",
            "description": "Tests decoupling of pct_lookback=1260 from embargo.",
            "category": "volatility_managed",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_BROAD"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "realized_vol",
                    "symbol": "ETF_BROAD",
                    "window": 20,
                    "op": "lt",
                    "pct_lookback": 1260,
                    "pct_threshold": 0.80,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )
    assert sp.warmup_sessions(rv_spec) == 1280
    assert sp.effective_embargo_sessions(rv_spec) == 21

    # Event hold_days=63 & large hysteresis span propagate into causal forward embargo!
    ev_spec = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "Event Hold 63",
            "description": "Forward event hold propagates to embargo.",
            "category": "event_composition",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_BROAD"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "event_ref",
                    "event_key": "synth_evt",
                    "event_version": "v1",
                    "event_spec_hash": "a" * 64,
                    "events_version": "v2.1",
                    "hold_days": 63,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )
    assert sp.max_event_hold_sessions(ev_spec) == 63
    assert sp.effective_embargo_sessions(ev_spec) == 63

    hyst_spec, _ = _make_price_spec(
        window=20, hysteresis={"persist_days": 5, "min_hold_days": 30, "cooldown_days": 15}
    )
    assert sp.hysteresis_span_sessions(hyst_spec) == 50
    assert sp.effective_embargo_sessions(hyst_spec) == 50

    monthly_spec, _ = _make_price_spec(
        schema_version="strategy/2",
        window=50,
        execution={
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "rebalance_cadence": "monthly",
            "rebalance_band": 0.0,
        },
    )
    assert sp.cadence_sessions(monthly_spec) == 21
    assert sp.effective_embargo_sessions(monthly_spec) == 21

    # SMA(200) Dev cutoff preserves RATE_SHOCK_2022 (`2022-01-03..2022-10-12`) & zero OOS leak.
    dates = _trading_dates(date(2017, 1, 2), 2_000)
    rng = random.Random(101)
    rets = [rng.gauss(0.0003, 0.01) for _ in dates]
    bundle = _bundle_from_returns(dates, {"ETF_BROAD": rets})
    dev_end, n_purge = sv.resolve_dev_scored_cutoff(sma200, bundle)
    assert n_purge == 21
    assert "2022-10-20" <= dev_end < verify_core.FINAL_OOS_START
    # RATE_SHOCK_2022 ends 2022-10-12 -> 100% covered inside Dev!
    assert dev_end > "2022-10-12"

    # Physical OOS isolation: wildly mutate >= 2022-12-01 bars -> byte-identical explore report!
    mut_bars = list(bundle.bars_by_symbol["ETF_BROAD"])
    for i, b in enumerate(mut_bars):
        if b.date >= verify_core.FINAL_OOS_START:
            mut_bars[i] = Bar(b.date, b.open * 4.0, b.high * 5.0, b.low * 3.0, b.close * 4.5, 1.0)
        else:
            pass
    mut_bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_BROAD": tuple(mut_bars)},
        dividends_by_symbol=bundle.dividends_by_symbol,
        coverage_by_symbol=bundle.coverage_by_symbol,
        us3m_fixings=bundle.us3m_fixings,
        symbol_data_tiers=bundle.symbol_data_tiers,
    )
    rep1 = sv.validate_strategy(sma200, bundle, mode="descriptive", bootstrap_resamples=200)
    rep2 = sv.validate_strategy(sma200, mut_bundle, mode="descriptive", bootstrap_resamples=200)
    assert verify_core.canonical_json(rep1.to_dict()) == verify_core.canonical_json(rep2.to_dict())
    r2022 = next(r for r in rep1.crisis_anatomy if r.crisis_key == "RATE_SHOCK_2022")
    assert r2022.covered is True and r2022.n_sessions > 150


# ---------------------------------------------------------------------------
# 3. G2 — Pareto Fold Dominance for `drawdown` When `CAGR_B <= 0`
# ---------------------------------------------------------------------------


def test_g2_drawdown_wf_bear_pareto_dominance_pass_and_fail():
    """Fold 1 has CAGR_B < 0 (Dot-Com style bear fold):
    - Protective trend overlay (`CAGR_strat > CAGR_B` AND `Ulcer_strat < Ulcer_B`) -> `pass` with
      `fold_note == "bear_pareto_dominance"` (never falsely penalized via `na`!).
    - Inverted bear-holding loser (`CAGR_strat <= CAGR_B` or `Ulcer_strat >= Ulcer_B`) -> `fail`
      with `fold_note == "bear_pareto_dominance"`.
    """
    dates = _trading_dates(date(2000, 1, 3), 2_400)
    rng = random.Random(202)
    rets: list[float] = []
    for i in range(len(dates)):
        if i < 800:
            # Fold 1: severe persistent bear crash (QQQ 2000-2002), brief bounce so e_bar > 0.
            phase = i % 160
            drift = 0.0020 if phase < 40 else -0.0032
        else:
            # Folds 2 & 3: persistent alternating bull/bear trends with positive overall CAGR.
            phase = i % 120
            drift = 0.0028 if phase < 75 else -0.0024
        rets.append(drift + rng.gauss(0.0, 0.003))

    bundle = _bundle_from_returns(dates, {"ETF_BROAD": rets}, us3m_pct=2.0)

    spec_good, _ = _make_price_spec(symbol="ETF_BROAD", window=20, objective="drawdown")
    bt_good = eng.run_strategy_backtest(spec_good, bundle)
    mats_good = sv._build_market_matrices(spec_good, bundle, bt_good)
    wf_good = sv.evaluate_purged_walk_forward(
        spec_good,
        bundle,
        bt_good,
        mats_good,
        dev_start_idx=2,
        dev_end_idx=len(bt_good.days) - 1,
        oos_start_idx=None,
    )
    f1_good = wf_good.folds[0]
    assert f1_good.stat_stage_a is None  # CAGR_B <= 0 so Martin Ratio is undefined
    assert f1_good.fold_note == "bear_pareto_dominance"
    assert f1_good.status == "pass"
    assert wf_good.passed is True and wf_good.passed_folds >= 2

    # Inverted strategy (holds during crashes, cash during rallies) MUST FAIL the bear fold!
    spec_bad = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "Inverted Bear Loser",
            "description": "Holds strictly below SMA(20) to verify Pareto dominance fail branch.",
            "category": "custom",
            "objective_enum": "drawdown",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_BROAD"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "combine",
                    "op": "not",
                    "children": [
                        {
                            "type": "primitive",
                            "kind": "close_above_sma",
                            "symbol": "ETF_BROAD",
                            "window": 20,
                        }
                    ],
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )
    bt_bad = eng.run_strategy_backtest(spec_bad, bundle)
    mats_bad = sv._build_market_matrices(spec_bad, bundle, bt_bad)
    wf_bad = sv.evaluate_purged_walk_forward(
        spec_bad,
        bundle,
        bt_bad,
        mats_bad,
        dev_start_idx=2,
        dev_end_idx=len(bt_bad.days) - 1,
        oos_start_idx=None,
    )
    f1_bad = wf_bad.folds[0]
    assert f1_bad.stat_stage_a is None
    assert f1_bad.fold_note == "bear_pareto_dominance"
    assert f1_bad.status == "fail"


# ---------------------------------------------------------------------------
# 4. G3 — Common-Window Distribution-Level Plateau + `pct_threshold` Perturb
# ---------------------------------------------------------------------------


def test_g3_pct_threshold_perturbation_and_distribution_rules():
    # 1) `pct_threshold` included in `sp.perturbable_params` on 0.05 grid in [0.05, 0.95].
    for base_pt, exp_lo, exp_hi in (
        (0.80, 0.65, 0.95),
        (0.50, 0.40, 0.60),
        (0.05, 0.05, 0.10),
        (0.95, 0.75, 0.95),
    ):
        rv_spec = sp.parse_strategy_spec(
            {
                "schema_version": "strategy/1",
                "name": f"RV pct {base_pt}",
                "description": "Tests pct_threshold perturbation.",
                "category": "volatility_managed",
                "objective_enum": "risk_adjusted",
                "return_basis": "total_return",
                "universe": {"symbols": ["ETF_BROAD"]},
                "regime": {
                    "mode": "signal",
                    "signal": {
                        "type": "primitive",
                        "kind": "realized_vol",
                        "symbol": "ETF_BROAD",
                        "window": 20,
                        "op": "lt",
                        "pct_lookback": 100,
                        "pct_threshold": base_pt,
                    },
                    "exposure_ladder": [0.0, 1.0],
                },
                "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
                "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
                "stops": {"mode": "none"},
                "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
            }
        )
        pmap = {p.path: p for p in sp.perturbable_params(rv_spec)}
        assert "regime.signal.pct_threshold" in pmap
        pt_param = pmap["regime.signal.pct_threshold"]
        assert pt_param.minus_20_value == exp_lo
        assert pt_param.plus_20_value == exp_hi
        # Round-trip apply + re-parse MUST succeed cleanly!
        for cand in (exp_lo, exp_hi):
            pert = sv.apply_perturbed_param(rv_spec, pt_param.path, cand)
            reparsed = sp.parse_strategy_spec(
                {
                    **sp.semantic_spec_dict(pert),
                    "name": rv_spec.name,
                    "description": rv_spec.description,
                    "category": rv_spec.category,
                }
            )
            assert reparsed.regime.signal is not None
            assert isinstance(reparsed.regime.signal, sp.PrimitiveNode)
            assert reparsed.regime.signal.pct_threshold == cand

    # 2) Distribution-level robustness criteria unit checks.
    # 4 variants: 1 soft corner (0.25) with strong median (0.675) & 75% >= 0.40 -> PASS!
    ok1, med1, frac1, worst1, _ = sv.evaluate_plateau_distribution([0.80, 0.70, 0.65, 0.25])
    assert ok1 is True and med1 == pytest.approx(0.675) and frac1 == 0.75 and worst1 == 0.25

    # Catastrophic cliff reversal (< -0.10) -> FAIL!
    ok2, _, _, worst2, _ = sv.evaluate_plateau_distribution([0.90, 0.85, 0.80, -0.15])
    assert ok2 is False and worst2 == -0.15

    # Low median (< 0.60) -> FAIL!
    ok3, med3, _, _, _ = sv.evaluate_plateau_distribution([0.85, 0.55, 0.50, 0.45])
    assert ok3 is False and med3 == pytest.approx(0.525)

    # Low pass_fraction_40 (< 0.75) -> FAIL!
    ok4, _, frac4, _, _ = sv.evaluate_plateau_distribution([0.95, 0.85, 0.35, 0.30])
    assert ok4 is False and frac4 == 0.50

    # Small-N guard (`len <= 2`): 1-param strategy with [0.45, 0.95] MUST FAIL (< 0.50)!
    ok5, _, _, _, _ = sv.evaluate_plateau_distribution([0.45, 0.95])
    assert ok5 is False
    ok6, _, _, _, _ = sv.evaluate_plateau_distribution([0.55, 0.85])
    assert ok6 is True

    # Any degenerate `None` variant -> FAIL!
    ok7, _, _, _, _ = sv.evaluate_plateau_distribution([0.90, 0.85, 0.80, None])
    assert ok7 is False


def test_g3_plateau_aligns_base_and_variants_to_common_start_date():
    """Base & all perturbed variants score over the exact same `[common_start_date .. dev_end]`."""
    dates = _trading_dates(date(2012, 1, 2), 1_800)
    rng = random.Random(303)
    rets = [
        (0.0022 if (i // 60) % 2 == 0 else -0.0018) + rng.gauss(0.0, 0.004)
        for i in range(len(dates))
    ]
    bundle = _bundle_from_returns(dates, {"ETF_BROAD": rets})
    spec = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "EMA + RV Common Window",
            "description": "Verifies common scored window alignment across ±20% variants.",
            "category": "trend_following",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_BROAD"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "combine",
                    "op": "and",
                    "children": [
                        {
                            "type": "primitive",
                            "kind": "close_above_sma",
                            "symbol": "ETF_BROAD",
                            "window": 50,
                        },
                        {
                            "type": "primitive",
                            "kind": "realized_vol",
                            "symbol": "ETF_BROAD",
                            "window": 20,
                            "op": "lt",
                            "pct_lookback": 100,
                            "pct_threshold": 0.80,
                        },
                    ],
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )
    bt = eng.run_strategy_backtest(spec, bundle)
    mats = sv._build_market_matrices(spec, bundle, bt)
    plateau = sv.evaluate_strategy_plateau(
        spec,
        bundle,
        dev_end_date=dates[-1],
        base_stat=1.0,
        base_backtest=bt,
        base_mats=mats,
    )
    # Longest +20% variant is `pct_lookback=120` (+ window=20 = 140), strictly later than base!
    assert plateau.common_start_date is not None
    assert plateau.common_start_date > mats.dates[2]
    assert any(v.param_path.endswith("pct_threshold") for v in plateau.variants)
    pdict = plateau.to_dict()
    for key in (
        "status",
        "passed",
        "min_retention_ratio",
        "min_retention",
        "median_retention",
        "pass_fraction_40",
        "worst_retention",
        "common_start_date",
        "variants",
    ):
        assert key in pdict


# ---------------------------------------------------------------------------
# 5. G4 — Gap-Safe LOCO HAC & Crisis-Insurance Discipline
# ---------------------------------------------------------------------------


def test_g4_gap_safe_segmented_hac_never_crosses_gap_boundary():
    rng = random.Random(404)
    single = [0.0006 + rng.gauss(0.0, 0.008) for _ in range(600)]
    # Single segment must be bit-identical (<= 1e-12) to `_fast_hac_sharpe_ann`.
    sr_single = sv._fast_hac_sharpe_ann(single)
    sr_seg1 = sv.compute_hac_sharpe_segmented([single])
    assert sr_single is not None and sr_seg1 is not None
    assert abs(sr_single - sr_seg1) <= 1e-12

    # Two segments with extreme boundary spikes at seg_a[-1] and seg_b[0]:
    seg_a = [0.0005 + rng.gauss(0.0, 0.005) for _ in range(300)]
    seg_b = [0.0005 + rng.gauss(0.0, 0.005) for _ in range(300)]
    seg_a[-1] = 0.25
    seg_b[0] = 0.25

    sr_concat = sv._fast_hac_sharpe_ann(seg_a + seg_b)
    sr_gap_safe = sv.compute_hac_sharpe_segmented([seg_a, seg_b])
    assert sr_concat is not None and sr_gap_safe is not None
    # Concatenating pairs seg_a[-1]*seg_b[0] = +0.0625 across the excised gap, inflating eta!
    assert sr_gap_safe != pytest.approx(sr_concat, rel=1e-3)
    assert sr_gap_safe > sr_concat

    # Hand-verify exact within-segment Bartlett HAC formula!
    t_tot = len(seg_a) + len(seg_b)
    x_bar = (math.fsum(seg_a) + math.fsum(seg_b)) / t_tot
    ca = [x - x_bar for x in seg_a]
    cb = [x - x_bar for x in seg_b]
    g0 = (math.sumprod(ca, ca) + math.sumprod(cb, cb)) / t_tot
    lag_l = int(math.floor(4.0 * ((t_tot / 100.0) ** (2.0 / 9.0))))
    eta_expected = 1.0 + 2.0 * math.fsum(
        (1.0 - k / (lag_l + 1.0))
        * (math.sumprod(ca[k:], ca[:-k]) + math.sumprod(cb[k:], cb[:-k]))
        / (t_tot * g0)
        for k in range(1, lag_l + 1)
    )
    sr_expected = math.sqrt(252.0) * x_bar / math.sqrt(g0 * eta_expected)
    assert abs(sr_gap_safe - sr_expected) <= 1e-12

    # Gap-safe Ulcer resets HWM at gap boundary (crash at end of seg_a never leaks into seg_b!).
    s1 = [0.02] * 50 + [-0.02] * 50  # ends well below its peak
    s2 = [0.001] * 100  # steady recovery after excised gap (0% drawdown on its own!)
    _, ulcer_seg, _ = sv._segmented_ulcer_cagr([s1, s2])
    _, ulcer_concat, _, _ = sv._curve_drawdown_ulcer_cagr(s1 + s2)
    assert ulcer_seg is not None and ulcer_concat is not None
    assert ulcer_seg < ulcer_concat


def test_g4_drawdown_loco_crisis_insurance_passes_and_rejects_one_crisis_fluke():
    """Drawdown LOCO:
    - Crisis-insurance overlay protecting >= 2 crises with <= 1.50pp non-crisis CAGR giveup and
      Ulcer <= 1.05x PASSES even when buy-and-hold edges it out slightly in excised bull periods.
    - A 1-crisis fluke (only 1 crisis with `delta_mdd > 0`) MUST STILL FAIL LOCO!
    """
    # Span 2007-01-02 through 2022-10-31 (covers GFC_2008, EURO_DEBT_2011, 2018, 2020, 2022).
    dates = _trading_dates(date(2007, 1, 2), 4_120)
    rng = random.Random(505)
    rets: list[float] = []
    for d in dates:
        if (
            ("2007-10-09" <= d <= "2009-03-09")
            or ("2011-04-29" <= d <= "2011-10-03")
            or ("2020-02-19" <= d <= "2020-04-30")
            or ("2022-01-03" <= d <= "2022-10-12")
        ):
            drift = -0.0032
        else:
            drift = 0.0006
        rets.append(drift + rng.gauss(0.0, 0.004))

    bundle = _bundle_from_returns(dates, {"ETF_BROAD": rets}, us3m_pct=2.0)
    spec_dd, _ = _make_price_spec(symbol="ETF_BROAD", window=30, objective="drawdown")
    bt = eng.run_strategy_backtest(spec_dd, bundle)
    mats = sv._build_market_matrices(spec_dd, bundle, bt)
    end_idx = len(bt.days) - 1
    bench_dev = sv.compute_window_benchmarks(
        spec_dd, bundle, mats, start_idx=2, end_idx=end_idx, include_uniform_tilt=False
    )
    anatomy = sv.evaluate_crisis_anatomy(
        spec_dd,
        bundle,
        bt,
        mats,
        dev_w_bar=bench_dev.w_bar,
        dev_e_bar=bench_dev.e_bar,
        data_tier="tradeable_etf",
    )

    loco_ok = sv.evaluate_strategy_loco(
        spec_dd, bt, mats, dev_start_idx=2, dev_end_idx=end_idx, crisis_anatomy=anatomy
    )
    assert loco_ok.passed is True
    assert loco_ok.crises_with_mdd_reduction is not None and loco_ok.crises_with_mdd_reduction >= 2
    assert any(
        c.cagr_giveup_rem_pp is not None and c.ulcer_ratio_rem is not None for c in loco_ok.crises
    )

    # Standalone LOCO (crisis_anatomy=None) also enforces >= 2 crises MDD reduction cleanly!
    loco_standalone = sv.evaluate_strategy_loco(
        spec_dd, bt, mats, dev_start_idx=2, dev_end_idx=end_idx
    )
    assert loco_standalone.passed is True
    assert (
        loco_standalone.crises_with_mdd_reduction is not None
        and loco_standalone.crises_with_mdd_reduction >= 2
    )

    # Inverted strategy that degrades outside crises (> 1.50pp CAGR giveup / > 1.05x Ulcer) FAILS!
    spec_bad_dd = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "Inverted Crisis Loser",
            "description": "Inverse trend degrades outside crises and fails drawdown LOCO.",
            "category": "custom",
            "objective_enum": "drawdown",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_BROAD"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "combine",
                    "op": "not",
                    "children": [
                        {
                            "type": "primitive",
                            "kind": "close_above_sma",
                            "symbol": "ETF_BROAD",
                            "window": 30,
                        }
                    ],
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )
    bt_bad = eng.run_strategy_backtest(spec_bad_dd, bundle)
    mats_bad = sv._build_market_matrices(spec_bad_dd, bundle, bt_bad)
    loco_bad = sv.evaluate_strategy_loco(
        spec_bad_dd, bt_bad, mats_bad, dev_start_idx=2, dev_end_idx=len(bt_bad.days) - 1
    )
    assert loco_bad.passed is False

    # 1-crisis fluke MUST FAIL even if non-crisis segments do not degrade!
    fluke_anatomy = tuple(
        sv.CrisisAnatomyRow(
            crisis_key=r.crisis_key,
            start_date=r.start_date,
            end_date=r.end_date,
            covered=r.covered,
            n_sessions=r.n_sessions,
            mdd_a_pct=r.mdd_a_pct,
            mdd_b_pct=r.mdd_b_pct,
            mdd_strat_pct=r.mdd_strat_pct,
            less_dd_pp=15.0 if r.crisis_key == "GFC_2008" else -2.0,
            triggered=r.triggered,
            lead_lag_sessions=r.lead_lag_sessions,
            recovery_sessions=r.recovery_sessions,
            recovery_censored=r.recovery_censored,
            false_signal_count=r.false_signal_count,
            whipsaw_drag_pp=r.whipsaw_drag_pp,
            n_bear_episodes=r.n_bear_episodes,
            synthetic_tr=r.synthetic_tr,
            less_dd_vs_dev_b_pp=12.0 if r.crisis_key == "GFC_2008" else -2.0,
        )
        for r in anatomy
    )
    loco_fluke = sv.evaluate_strategy_loco(
        spec_dd, bt, mats, dev_start_idx=2, dev_end_idx=end_idx, crisis_anatomy=fluke_anatomy
    )
    assert loco_fluke.passed is False
    assert loco_fluke.crises_with_mdd_reduction == 1


# ---------------------------------------------------------------------------
# 6. G5 — Multi-Asset Rotation Activity & Full-Investment Band (`N >= 2`)
# ---------------------------------------------------------------------------


def test_g5_multi_asset_rotation_activity_gate_and_oos_support():
    # 1) N == 1 single-asset 100%-invested STILL rejected as `exposure_out_of_band`!
    act_single_full = sv.evaluate_dev_activity_gate(
        [1.0] * 300, objective="risk_adjusted", weight_rows=[(1.0,)] * 300
    )
    assert act_single_full.passed is False and act_single_full.block_code == "exposure_out_of_band"

    # 2) N == 2 idle (`e_bar < 0.10`) STILL rejected as `exposure_out_of_band`!
    act_ma_idle = sv.evaluate_dev_activity_gate(
        [0.05] * 300, objective="risk_adjusted", weight_rows=[(0.025, 0.025)] * 300
    )
    assert act_ma_idle.passed is False and act_ma_idle.block_code == "exposure_out_of_band"

    # 3) N == 2 static 50/50 buy-and-hold (`e_bar = 1.00`): L1 disp=0, rebal=0 -> FAIL!
    act_ma_static = sv.evaluate_dev_activity_gate(
        [1.0] * 300, objective="risk_adjusted", weight_rows=[(0.5, 0.5)] * 300
    )
    assert act_ma_static.passed is False and act_ma_static.block_code == "insufficient_dev"
    assert act_ma_static.mean_l1_dispersion == 0.0 and act_ma_static.material_rebalances == 0

    # 4) N == 2 single-flip rotator (1 rebalance < 10) -> FAIL!
    w_one_flip = [(1.0, 0.0)] * 150 + [(0.0, 1.0)] * 150
    act_one_flip = sv.evaluate_dev_activity_gate(
        [1.0] * 300, objective="risk_adjusted", weight_rows=w_one_flip
    )
    assert act_one_flip.passed is False and act_one_flip.block_code == "insufficient_dev"
    assert act_one_flip.mean_l1_dispersion == pytest.approx(1.0)
    assert act_one_flip.material_rebalances == 1

    # 5) N == 2 active 100%-invested SPY <-> TLT rotator (15 switches) -> PASS!
    w_rot = [(1.0, 0.0) if (i // 20) % 2 == 0 else (0.0, 1.0) for i in range(320)]
    act_rot = sv.evaluate_dev_activity_gate(
        [1.0] * 320, objective="risk_adjusted", weight_rows=w_rot
    )
    assert act_rot.passed is True
    assert act_rot.activity_mode == "multi_asset_rotation"
    assert act_rot.mean_l1_dispersion is not None and act_rot.mean_l1_dispersion >= 0.15
    assert act_rot.material_rebalances is not None and act_rot.material_rebalances >= 10

    # 6) End-to-end 100%-invested Top-1 rotation passes BOTH Dev & Fresh-Tail OOS activity!
    dates = _trading_dates(date(2016, 1, 4), 2_450)
    rng = random.Random(606)
    r_a: list[float] = []
    r_b: list[float] = []
    r_bench: list[float] = []
    for i in range(len(dates)):
        # Alternating leadership every ~80 sessions between ETF_A and ETF_B.
        a_leads = (i // 80) % 2 == 0
        r_a.append((0.0020 if a_leads else -0.0005) + rng.gauss(0.0, 0.003))
        r_b.append((-0.0005 if a_leads else 0.0020) + rng.gauss(0.0, 0.003))
        r_bench.append(0.0004 + rng.gauss(0.0, 0.002))

    bundle = _bundle_from_returns(
        dates,
        {"ETF_A": r_a, "ETF_B": r_b, "ETF_BENCH": r_bench},
        us3m_pct=2.0,
    )
    # Regime is effectively always on (`realized_vol < 100%` -> e_t = 1.00 always), while selection
    # rotates 100% between ETF_A and ETF_B via `rank_by_rel_strength_benchmark` (`top_k = 1`).
    rot_spec = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "Dual Asset Top-1 Rotation",
            "description": "100% invested SPY/TLT-style rotation between ETF_A and ETF_B.",
            "category": "cross_sectional",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_A", "ETF_B"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "realized_vol",
                    "symbol": "ETF_BENCH",
                    "window": 20,
                    "op": "lt",
                    "threshold_pct": 100,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "selection": {
                "rank_by_rel_strength_benchmark": "ETF_BENCH",
                "rank_window": 30,
                "top_k": 1,
            },
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            "sizing": {"mode": "equal_weight", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )
    rep_dev = sv.validate_strategy(rot_spec, bundle, mode="descriptive", bootstrap_resamples=200)
    assert rep_dev.dev_activity.e_bar == pytest.approx(1.0)
    assert rep_dev.dev_activity.switches == 0
    assert rep_dev.dev_activity.passed is True
    assert rep_dev.dev_activity.activity_mode == "multi_asset_rotation"

    # Fresh-Tail OOS accepts multi-asset rotation (>= 4 material rebalances, 0 scalar switches).
    full_bt = eng.run_strategy_backtest(rot_spec, bundle)
    full_mats = sv._build_market_matrices(rot_spec, bundle, full_bt)
    oos_res = sv.evaluate_fresh_tail_oos(
        rot_spec,
        bundle,
        full_bt,
        full_mats,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=0.5,
        dev_turn_ann=25.0,
        dev_w_bar=rep_dev.dev_benchmark.w_bar,
        oos_peek_count=1,
    )
    assert oos_res.switches == 0
    assert oos_res.mean_l1_dispersion_oos is not None and oos_res.mean_l1_dispersion_oos >= 0.15
    assert oos_res.material_rebalances_oos is not None and oos_res.material_rebalances_oos >= 4
    assert oos_res.status != "insufficient_oos"
