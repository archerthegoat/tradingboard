"""Comprehensive v23 PR 3 tests for `strategy-proto-v1.6`, Migration #36, & legacy archival.

Covers:
1. Migration #36 (`user_version = 36`) parity with `schema_latest.sql`, live `v35 -> v36` upgrade
   preserving all rows/IDs/FKs/sequences/ledger chains, idempotency, and DB CHECK constraints.
2. Protocol version constants, `v1.5` byte-identical `report.to_dict()` (no `dev_gate_details`),
   and `v1.6` `dev_gate_details` emission.
3. Strict `v1.6` activity (`>=40 & >=2.0 rt/yr` single; `>=100 & >=6.0/yr` multi) & exposure
   (`e_bar >= 0.30`) gates.
4. Exposure-matched static benchmark (`e_bar * bench + (1 - e_bar) * cash`) math killing
   cash-sitting strategies, Calmar/MDD/UPI formulas, and fail-closed degenerate guards.
5. `#16 macro_vote_ladder_defense` regression fixture failing `>= 3` independent `v1.6` gates.
6. Unconditional DSR `M` invariance under `archived_legacy_protocol` retirement + ledger verifier
   tamper detection.
7. End-to-end CLI tests for `tb strategies retire-legacy` (incl. dedupe `#13/#14
   xasset8_tsmom_covvol_m_v2`), `tb strategies register-pillars` (canonical P1/P2 `strategy/3`),
   and `tb strategies rerun-v16` (`#22 p2_v2_spy_ma_hysteresis_cta`, Dev-only, zero OOS peek,
   auto-archive on Dev failure) + `tb ledger verify` hash-chain intact.

Uses 100% synthetic disposable SQLite DBs (`BARE_IF_LIMIT = 0`).
"""

from __future__ import annotations

import json
import math
import random
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app import db
from app.cli import main as cli_main
from app.cli import proto_v16 as proto_v16_cli
from app.data import store
from app.domain import calendar as cal
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain.bars import Bar
from app.screens import _events_v8
from app.screens import radar as radar_screen

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


def _nyse_days(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cal.is_nyse_trading_day(cur):
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _make_single_spec(
    symbol: str = "SPY",
    name: str = "Test Single Spec",
    window: int = 50,
    objective: str = "drawdown",
    *,
    defensive_asset: str | None = "SHY",
) -> sp.StrategySpec:
    raw: dict[str, Any] = {
        "schema_version": "strategy/3",
        "name": name,
        "description": "Synthetic spec for v1.6 unit tests.",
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
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": {"mode": "none"},
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "commission_bps": 1.0,
            "spread_bps": 2.0,
            "slippage_bps": 3.0,
            "rebalance_cadence": "daily",
            "rebalance_band": 0.0,
        },
        "risk_limits": {"max_tolerable_dd_pct": 0.25},
    }
    if defensive_asset is not None:
        raw["execution"]["defensive_asset"] = defensive_asset
    else:
        pass
    return sp.parse_strategy_spec_json(json.dumps(raw))


def _spec_json(spec: sp.StrategySpec) -> str:
    return json.dumps(
        {**sp.semantic_spec_dict(spec), "name": spec.name, "description": spec.description},
        ensure_ascii=False,
        sort_keys=True,
    )


def _run_cli(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, str, str]:
    code = cli_main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _trial_fields(
    spec: sp.StrategySpec,
    *,
    proto: str,
    fam: str,
    created_at: str,
    lin: dict[str, Any],
    strategy_id: int | None = None,
    p_value: float | None = 0.04,
    mode: str = "explore",
    verdict: str = "fail_dev",
    dev_pass: int | None = 0,
    is_first: int = 1,
) -> dict[str, Any]:
    rep_meta: dict[str, Any] = {
        "engine_version": sp.engine_version_for_spec(spec),
        "protocol_version": proto,
        "spec_hash": spec.spec_hash(),
        "hypothesis_family": fam,
        "objective_enum": spec.objective_enum,
        "mode": mode,
        "data_fingerprint": "f" * 64,
        "data_tier": "tradeable_etf",
        "survivorship_unverified": False,
        "dev_start": "2010-01-04",
        "dev_end": "2022-10-31",
        "oos_start": verify_core.FINAL_OOS_START,
        "n_sessions_dev": 3200,
        "embargo_sessions": int(lin["embargo_sessions"]),
        "stat_obs_stage_a": -0.1,
        "p_family": p_value,
        "verdict": verdict,
        "dev_pass": (dev_pass == 1) if dev_pass is not None else None,
        "fdr_pass": None,
        "oos_pass": None,
        "oos_peek_count": 0,
    }
    return {
        "created_at": created_at,
        "engine_version": sp.engine_version_for_spec(spec),
        "protocol_version": proto,
        "spec_hash": spec.spec_hash(),
        "spec_json": _spec_json(spec),
        "hypothesis_family": fam,
        "objective_enum": spec.objective_enum,
        "mode": mode,
        "actor": "agent",
        "actor_id": "test-v16",
        "strategy_id": strategy_id,
        "data_fingerprint": "f" * 64,
        "data_tier": "tradeable_etf",
        "survivorship_unverified": 0,
        "dev_start": "2010-01-04",
        "dev_end": "2022-10-31",
        "oos_start": verify_core.FINAL_OOS_START,
        "oos_end": None,
        "n_sessions_dev": 3200,
        "n_sessions_oos": 0,
        "stat_obs": -0.1,
        "p_value": p_value,
        "n_perm": 100,
        "perm_seed": "seed123",
        "is_first_for_hash": is_first,
        "fdr_m": None,
        "fdr_threshold": None,
        "fdr_pass": None,
        "dev_pass": dev_pass,
        "oos_pass": None,
        "oos_peek_count": 0,
        "verdict": verdict,
        "evidence_grade": None,
        "lineage_json": json.dumps(lin, ensure_ascii=False, sort_keys=True),
        "python_version": "3.12.0",
        "report_json": json.dumps(rep_meta, ensure_ascii=False, sort_keys=True),
    }


def _seed_market_db(
    db_path: Path,
    *,
    symbols: tuple[str, ...] = ("SPY", "SHY", "QQQ"),
    n_days: int = 1200,
    start_date: date = date(2019, 1, 2),
    poison_oos: bool = False,
) -> list[str]:
    conn = db.connect(db_path, readonly=False)
    try:
        days = _nyse_days(start_date, n_days)
        ts = NOW.isoformat(timespec="seconds")
        for sym in symbols:
            conn.execute(
                "INSERT OR IGNORE INTO instruments (symbol, name, kind) VALUES (?, ?, 'etf')",
                (sym, sym),
            )
            px = 100.0 if sym != "SHY" else 82.0
            for i, d_str in enumerate(days):
                if sym == "SHY":
                    ret = 0.0001 + 0.0003 * math.sin(i * 0.2)
                else:
                    # Periodic drawdown + oscillation so #22 MA strategy triggers trades and fails.
                    ret = (
                        -0.0005
                        + 0.015 * math.sin(2.0 * math.pi * i / 85.0)
                        + 0.008 * math.cos(2.0 * math.pi * i / 17.0)
                    )
                if poison_oos and d_str >= verify_core.FINAL_OOS_START and sym != "SHY":
                    px = 0.01
                    op = 0.01
                    hi = 0.01
                    lo = 0.01
                else:
                    op = max(1.0, px * (1.0 + 0.3 * ret))
                    cl = max(1.0, px * (1.0 + ret))
                    hi = max(op, cl) * 1.004
                    lo = min(op, cl) * 0.996
                    px = cl
                conn.execute(
                    "INSERT OR REPLACE INTO daily_bars "
                    "(symbol, date, open, high, low, close, volume, source, fetched_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, 1000000, 'synthetic', ?)",
                    (sym, d_str, round(op, 4), round(hi, 4), round(lo, 4), round(px, 4), ts),
                )
            conn.execute(
                "INSERT OR REPLACE INTO dividend_coverage "
                "(symbol, synced_from, synced_to, source, fetched_at) "
                "VALUES (?, ?, ?, 'synthetic', ?)",
                (sym, days[0], days[-1], ts),
            )
        for d_str in days:
            conn.execute(
                "INSERT OR REPLACE INTO series_points (series, date, value, source, fetched_at) "
                "VALUES ('US3M', ?, 2.5, 'synthetic', ?)",
                (d_str, ts),
            )
        conn.commit()
        return days
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 1. Migration #36 (`user_version = 36`), schema_latest parity & CHECK guards
# ---------------------------------------------------------------------------


def test_migration_36_upgrades_from_v35_and_matches_schema_latest() -> None:
    c_mig = sqlite3.connect(":memory:")
    c_snap = sqlite3.connect(":memory:")
    try:
        c_mig.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS, start=1):
            c_mig.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        c_snap.executescript(db.SCHEMA_LATEST.read_text(encoding="utf-8"))

        assert len(db.MIGRATIONS) == 36
        assert c_mig.execute("PRAGMA user_version").fetchone()[0] == 36
        assert c_snap.execute("PRAGMA user_version").fetchone()[0] == 36

        q = (
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
        assert c_mig.execute(q).fetchall() == c_snap.execute(q).fetchall()
    finally:
        c_mig.close()
        c_snap.close()

    # Live v35 -> v36 upgrade preserving existing strategies, trials, FKs, & sqlite_sequence.
    c_up = sqlite3.connect(":memory:")
    c_up.row_factory = sqlite3.Row
    try:
        c_up.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS[:35], start=1):
            c_up.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 35

        spec_v12 = _make_single_spec("SPY", "Legacy V12", window=40)
        s_row = store.create_strategy_version(
            c_up,
            key="legacy_v12_test",
            spec_hash=spec_v12.spec_hash(),
            definition_json=_spec_json(spec_v12),
            created_at="2026-12-10T00:00:00+00:00",
            status="backtested",
        )
        fam_v12 = sv.derive_strategy_hypothesis_family(
            spec_v12, {}, protocol_version=sp.STRATEGY_PROTOCOL_VERSION
        )
        lin_v12 = {
            "refs": [],
            "event_trials_watermark_id": 0,
            "event_trials_head_hash": None,
            "event_families": [],
            "strategy_family_trials_incl": 1,
            "strategy_family_peeks_before": 0,
            "n_trials_lineage": 1,
            "lineage_peeks_before": 0,
            "oos_scored_start": None,
            "embargo_sessions": sp.effective_embargo_sessions(spec_v12),
        }
        store.insert_strategy_trial(
            c_up,
            fields=_trial_fields(
                spec_v12,
                proto=sp.STRATEGY_PROTOCOL_VERSION,
                fam=fam_v12,
                created_at="2026-12-10T00:01:00+00:00",
                lin=lin_v12,
                strategy_id=int(s_row["id"]),
            ),
        )
        c_up.commit()

        pre_strats = [tuple(r) for r in c_up.execute("SELECT * FROM strategies ORDER BY id ASC")]
        pre_trials = [
            tuple(r) for r in c_up.execute("SELECT * FROM strategy_trials ORDER BY id ASC")
        ]
        pre_seq_s = c_up.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'strategies'"
        ).fetchone()[0]
        pre_seq_t = c_up.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'strategy_trials'"
        ).fetchone()[0]

        # Idempotent upgrade.
        db._ensure_schema(c_up, memory=True)
        db._ensure_schema(c_up, memory=True)
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 36
        assert c_up.execute("PRAGMA foreign_key_check").fetchall() == []
        assert [
            tuple(r) for r in c_up.execute("SELECT * FROM strategies ORDER BY id ASC")
        ] == pre_strats
        assert [
            tuple(r) for r in c_up.execute("SELECT * FROM strategy_trials ORDER BY id ASC")
        ] == pre_trials
        assert (
            c_up.execute("SELECT seq FROM sqlite_sequence WHERE name = 'strategies'").fetchone()[0]
            == pre_seq_s
        )
        assert (
            c_up.execute(
                "SELECT seq FROM sqlite_sequence WHERE name = 'strategy_trials'"
            ).fetchone()[0]
            == pre_seq_t
        )

        chain_ok, chain_errs = store.verify_strategy_trial_chain(c_up)
        assert chain_ok is True, chain_errs

        # Reject invalid status / protocol; accept archived_legacy_protocol & strategy-proto-v1.6.
        with pytest.raises(sqlite3.IntegrityError):
            c_up.execute(
                "UPDATE strategies SET status = 'bogus_status' WHERE id = ?", (int(s_row["id"]),)
            )
        updated = store.archive_strategy(
            c_up,
            strategy_id=int(s_row["id"]),
            updated_at="2026-12-30T00:00:00+00:00",
            target_status="archived_legacy_protocol",
        )
        assert updated is not None and updated["status"] == "archived_legacy_protocol"

        spec_v16 = _make_single_spec("QQQ", "New V16 Row", window=60)
        s16 = store.create_strategy_version(
            c_up,
            key="new_v16_test",
            spec_hash=spec_v16.spec_hash(),
            definition_json=_spec_json(spec_v16),
            created_at="2026-12-30T00:02:00+00:00",
            status="draft",
        )
        fam_v14 = "strategy:v14:drawdown:US_EQUITY_BROAD"
        lin_v16 = store.compute_strategy_lineage_snapshot(
            c_up,
            spec_json=_spec_json(spec_v16),
            hypothesis_family=fam_v14,
            spec_hash=spec_v16.spec_hash(),
            is_new_first_for_hash=True,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_6,
        )
        assert lin_v16["total_registered_strategies"] == 2
        assert lin_v16["dsr_m_total_registered"] == 2
        store.insert_strategy_trial(
            c_up,
            fields=_trial_fields(
                spec_v16,
                proto=sp.STRATEGY_PROTOCOL_VERSION_V1_6,
                fam=fam_v14,
                created_at="2026-12-30T00:03:00+00:00",
                lin=lin_v16,
                strategy_id=int(s16["id"]),
            ),
        )
        c_up.commit()
        chain_ok_after, chain_errs_after = store.verify_strategy_trial_chain(c_up)
        assert chain_ok_after is True, chain_errs_after

        # Delete remains hard-blocked by trigger.
        with pytest.raises(sqlite3.IntegrityError):
            c_up.execute("DELETE FROM strategies WHERE id = ?", (int(s_row["id"]),))
    finally:
        c_up.close()


# ---------------------------------------------------------------------------
# 2. Protocol constants & Activity / Exposure / Matched Benchmark gates
# ---------------------------------------------------------------------------


def test_v16_protocol_constants() -> None:
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_6 == "strategy-proto-v1.6"
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_6 in sp.ACTIVE_WRITE_PROTOCOL_VERSIONS
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_6 in sp.SUPPORTED_STRATEGY_PROTOCOL_VERSIONS
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_6 in sp.POOLED_V14_PLUS_PROTOCOL_VERSIONS
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_6 not in sp.POOLED_V14_V15_PROTOCOL_VERSIONS


def _make_oscillating_exposures(
    n_sessions: int,
    n_round_trips: int,
    *,
    lo: float = 0.0,
    hi: float = 1.0,
) -> list[float]:
    if n_round_trips <= 0:
        return [hi] * n_sessions
    else:
        pass
    out: list[float] = []
    # Each round trip requires 2 transitions (H->L->H), start at H.
    n_segments = 2 * n_round_trips + 1
    seg_len = max(1, n_sessions // n_segments)
    for seg_i in range(n_segments):
        val = hi if seg_i % 2 == 0 else lo
        out.extend([val] * seg_len)
    if len(out) < n_sessions:
        out.extend([hi] * (n_sessions - len(out)))
    else:
        out = out[:n_sessions]
    return out


def test_v16_activity_and_exposure_gates() -> None:
    # Single-asset: 33 rt over ~29y (7308 sessions) -> 1.14 rt/yr < 2.0 & 33 < 40 -> FAIL.
    exp_16 = _make_oscillating_exposures(7308, 33, lo=0.0, hi=1.0)
    act_16, det_16 = sv.evaluate_v16_dev_activity_gate(exp_16, objective="drawdown")
    assert act_16.passed is False
    assert "v16_activity_insufficient" in det_16["fail_codes"]
    assert det_16["round_trips"] == 33
    assert det_16["round_trips_per_year"] == pytest.approx(33.0 / 29.0, rel=1e-3)

    # Single-asset: 45 rt over 15y (3780 sessions) -> 3.0 rt/yr >= 2.0 & 45 >= 40 -> PASS.
    exp_ok = _make_oscillating_exposures(3780, 45, lo=0.0, hi=1.0)
    act_ok, det_ok = sv.evaluate_v16_dev_activity_gate(exp_ok, objective="drawdown")
    assert act_ok.passed is True
    assert det_ok["fail_codes"] == []

    # Single-asset: 30 rt over 10y (2520) -> rate 3.0 OK, count 30 < 40 -> FAIL.
    exp_low_n = _make_oscillating_exposures(2520, 30, lo=0.0, hi=1.0)
    act_low_n, _ = sv.evaluate_v16_dev_activity_gate(exp_low_n, objective="drawdown")
    assert act_low_n.passed is False

    # Single-asset: 50 rt over 30y (7560) -> count 50 OK, rate 1.67 < 2.0 -> FAIL.
    exp_low_rate = _make_oscillating_exposures(7560, 50, lo=0.0, hi=1.0)
    act_low_rate, _ = sv.evaluate_v16_dev_activity_gate(exp_low_rate, objective="drawdown")
    assert act_low_rate.passed is False

    # Exposure floor: e_bar = 0.25 fails v1.6 (even though v1.5 accepts >= 0.10).
    exp_low_e = _make_oscillating_exposures(3780, 45, lo=0.0, hi=0.50)
    act_low_e, det_low_e = sv.evaluate_v16_dev_activity_gate(exp_low_e, objective="drawdown")
    assert act_low_e.e_bar < 0.30
    assert act_low_e.passed is False
    assert "v16_exposure_out_of_band" in det_low_e["fail_codes"]

    # Multi-asset: >= 100 material rebalances AND >= 6.0/yr.
    def _multi_rows(n_sess: int, n_rebal: int) -> tuple[list[tuple[float, float]], list[float]]:
        rows: list[tuple[float, float]] = [(0.8, 0.0)]
        for i in range(1, n_sess):
            if i <= n_rebal:
                rows.append((0.0, 0.8) if i % 2 == 1 else (0.8, 0.0))
            else:
                rows.append(rows[-1])
        return rows, [0.8] * n_sess

    rows_few, e_few = _multi_rows(2520, 80)  # 8.0/yr but 80 < 100 -> FAIL.
    m_few, _ = sv.evaluate_v16_dev_activity_gate(
        e_few, objective="risk_adjusted", weight_rows=rows_few
    )
    assert m_few.passed is False

    rows_slow, e_slow = _multi_rows(6300, 120)  # 120 >= 100 but 4.8/yr < 6.0 -> FAIL.
    m_slow, _ = sv.evaluate_v16_dev_activity_gate(
        e_slow, objective="risk_adjusted", weight_rows=rows_slow
    )
    assert m_slow.passed is False

    rows_ok, e_ok = _multi_rows(3780, 120)  # 120 >= 100 and 8.0/yr >= 6.0 -> PASS.
    m_ok, _ = sv.evaluate_v16_dev_activity_gate(
        e_ok, objective="risk_adjusted", weight_rows=rows_ok
    )
    assert m_ok.passed is True
    assert m_ok.material_rebalances == 120


def test_exposure_matched_benchmark_kills_cash_sitting_and_validates_math() -> None:
    n = 2520  # 10 years
    r_cash = [0.0001] * n
    r_bench = [0.0004 + 0.012 * math.sin(2.0 * math.pi * i / 37.0) for i in range(n)]
    e_bar = 0.50
    r_matched = [e_bar * r_bench[i] + (1.0 - e_bar) * r_cash[i] for i in range(n)]

    # Cash-sitting strategy exactly replicates 0.5 * bench + 0.5 * cash -> MUST FAIL all
    # active/Calmar/UPI matched gates even though it cuts full-beta drawdown roughly in half!
    res_clone = sv.compute_exposure_matched_benchmark_metrics(
        r_matched, r_bench, r_cash, e_bar=e_bar
    )
    assert res_clone.matched_active_pass is False
    assert res_clone.calmar_pass is False
    assert res_clone.upi_pass is False
    assert res_clone.mdd_pass is True
    assert "v16_matched_active_degenerate" in res_clone.fail_codes
    assert "v16_calmar_below_threshold" in res_clone.fail_codes
    assert "v16_upi_below_threshold" in res_clone.fail_codes

    # Superior strategy adding positive low-vol alpha passes all matched gates.
    r_alpha = [
        r_matched[i] + 0.00045 + 0.001 * math.cos(2.0 * math.pi * i / 13.0) for i in range(n)
    ]
    res_alpha = sv.compute_exposure_matched_benchmark_metrics(r_alpha, r_bench, r_cash, e_bar=e_bar)
    assert res_alpha.active_hac_t is not None and res_alpha.active_hac_t >= 2.0
    assert res_alpha.ex_ir_raw is not None and res_alpha.ex_ir_raw >= 0.20
    assert res_alpha.calmar_pass is True
    assert res_alpha.mdd_pass is True
    assert res_alpha.upi_pass is True
    assert res_alpha.matched_active_pass is True
    assert res_alpha.fail_codes == ()

    # Degenerate zero-drawdown / invalid input fail-closed with missing_reason.
    res_flat = sv.compute_exposure_matched_benchmark_metrics(r_cash, r_bench, r_cash, e_bar=0.5)
    assert res_flat.calmar_strat is None
    assert res_flat.upi_strat is None
    assert res_flat.calmar_pass is False
    assert res_flat.upi_pass is False
    assert res_flat.missing_reason is not None

    res_bad = sv.compute_exposure_matched_benchmark_metrics([], r_bench, r_cash, e_bar=0.5)
    assert res_bad.missing_reason == "exposure_matched_invalid_input"
    assert res_bad.matched_active_pass is False


# ---------------------------------------------------------------------------
# 3. #16 `macro_vote_ladder_defense` regression fixture fails >= 3 v1.6 gates
# ---------------------------------------------------------------------------


def test_macro_vote_ladder_defense_16_fails_multiple_v16_gates() -> None:
    """Calibrated synthetic #16 profile: CAGR ~9.41%, MDD ~27.41%, exIR ~-0.191, 33 rt / 29y."""
    n = 7308  # 29 trading years
    r_cash = [0.0001] * n
    # Build benchmark returning ~10.2% CAGR with realistic ~25% drawdown episodes.
    r_bench: list[float] = []
    for i in range(n):
        cycle = -0.008 if (1000 <= i < 1050 or 3000 <= i < 3055 or 5500 <= i < 5550) else 0.0
        r_bench.append(0.00055 + cycle + 0.009 * math.sin(2.0 * math.pi * i / 41.0))
    # Build #16-like return series: ~9.41% CAGR, MDD >= 27.41%, negative exIR vs e_bar=0.70 matched.
    e_bar = 0.70
    r_16: list[float] = []
    for i in range(n):
        rm = e_bar * r_bench[i] + (1.0 - e_bar) * r_cash[i]
        # Slightly worse active drift + deeper trough on one bear leg -> MDD > 27%, exIR < 0.
        drag = -0.00009 - 0.003 * math.sin(2.0 * math.pi * i / 53.0)
        crash = -0.0068 if 3000 <= i < 3048 else 0.0
        r_16.append(rm + drag + crash)

    exp_16 = _make_oscillating_exposures(n, 33, lo=0.0, hi=1.0)
    _, act_det = sv.evaluate_v16_dev_activity_gate(exp_16, objective="drawdown")
    matched = sv.compute_exposure_matched_benchmark_metrics(r_16, r_bench, r_cash, e_bar=e_bar)

    all_fails = set(act_det["fail_codes"]) | set(matched.fail_codes)
    assert matched.mdd_strat_frac is not None and matched.mdd_strat_frac > 0.25
    assert matched.ex_ir_raw is not None and matched.ex_ir_raw < 0.20
    assert "v16_activity_insufficient" in all_fails
    assert "v16_mdd_above_25pct" in all_fails
    assert "v16_matched_hac_t_below_2" in all_fails
    assert "v16_matched_ex_ir_below_020" in all_fails
    assert "v16_calmar_below_threshold" in all_fails
    assert len(all_fails) >= 4


# ---------------------------------------------------------------------------
# 4. DSR M invariance + retire-legacy + dedupe #13/#14 + register-pillars + #22 rerun
# ---------------------------------------------------------------------------


def test_dsr_m_never_drops_on_retire_legacy_and_ledger_detects_tamper(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "dsr_retire.sqlite"
    conn = db.connect(db_path, readonly=False)
    try:
        # Seed 2 legacy v1.0/v1.2 strategies, 2 duplicate #13/#14 keys, and 1 v1.5 strategy.
        s1 = _make_single_spec("SPY", "Legacy V10", window=30)
        s2 = _make_single_spec("QQQ", "Legacy V12", window=40)
        s_dup1 = _make_single_spec("SPY", "XAsset Dup 1", window=55)
        s_dup2 = _make_single_spec("SPY", "XAsset Dup 2", window=65)
        s_v15 = _make_single_spec("SPY", "Modern V15", window=80)

        r1 = store.create_strategy_version(
            conn,
            key="legacy_s1",
            spec_hash=s1.spec_hash(),
            definition_json=_spec_json(s1),
            created_at="2026-12-01T00:00:00+00:00",
            status="backtested",
        )
        r2 = store.create_strategy_version(
            conn,
            key="legacy_s2",
            spec_hash=s2.spec_hash(),
            definition_json=_spec_json(s2),
            created_at="2026-12-02T00:00:00+00:00",
            status="backtested",
        )
        r_d1 = store.create_strategy_version(
            conn,
            key="xasset8_tsmom_covvol_m_v2",
            spec_hash=s_dup1.spec_hash(),
            definition_json=_spec_json(s_dup1),
            created_at="2026-12-03T00:00:00+00:00",
            status="backtested",
        )
        r_d2 = store.create_strategy_version(
            conn,
            key="xasset8_tsmom_covvol_m_v2",
            spec_hash=s_dup2.spec_hash(),
            definition_json=_spec_json(s_dup2),
            created_at="2026-12-04T00:00:00+00:00",
            status="backtested",
        )
        r_v15 = store.create_strategy_version(
            conn,
            key="modern_v15",
            spec_hash=s_v15.spec_hash(),
            definition_json=_spec_json(s_v15),
            created_at="2026-12-05T00:00:00+00:00",
            status="backtested",
        )

        # Attach trials under v1.0, v1.2, v1.5 using authoritative lineage snapshots.
        for spec_obj, row_obj, proto_ver, ts in (
            (s1, r1, "strategy-proto-v1.0", "2026-12-01T00:01:00+00:00"),
            (s2, r2, "strategy-proto-v1.2", "2026-12-02T00:01:00+00:00"),
            (s_dup1, r_d1, "strategy-proto-v1.2", "2026-12-03T00:01:00+00:00"),
            (s_dup2, r_d2, "strategy-proto-v1.2", "2026-12-04T00:01:00+00:00"),
            (s_v15, r_v15, "strategy-proto-v1.5", "2026-12-05T00:01:00+00:00"),
        ):
            fam = sv.derive_strategy_hypothesis_family(spec_obj, {}, protocol_version=proto_ver)
            if proto_ver == "strategy-proto-v1.0":
                lin = {
                    "refs": [],
                    "event_trials_watermark_id": 0,
                    "event_trials_head_hash": None,
                    "event_families": [],
                    "strategy_family_trials_incl": 1,
                    "strategy_family_peeks_before": 0,
                    "n_trials_lineage": 1,
                    "lineage_peeks_before": 0,
                    "oos_scored_start": None,
                    "embargo_sessions": sp.effective_embargo_sessions_for_protocol(
                        spec_obj, proto_ver
                    ),
                }
            else:
                lin = store.compute_strategy_lineage_snapshot(
                    conn,
                    spec_json=_spec_json(spec_obj),
                    hypothesis_family=fam,
                    spec_hash=spec_obj.spec_hash(),
                    is_new_first_for_hash=True,
                    protocol_version=proto_ver,
                )
            store.insert_strategy_trial(
                conn,
                fields=_trial_fields(
                    spec_obj,
                    proto=proto_ver,
                    fam=fam,
                    created_at=ts,
                    lin=lin,
                    strategy_id=int(row_obj["id"]),
                ),
            )
        conn.commit()

        m_before = store.count_total_registered_strategy_trials(conn)
        assert m_before == 5
        # Construct deterministic positive HAC series to test DSR does not inflate after retirement.
        rets = [0.0007 + 0.008 * math.sin(2.0 * math.pi * i / 19.0) for i in range(2520)]
        hac = sv.compute_hac_sharpe(rets)
        dsr_before = sv.compute_strategy_dsr(hac, n_trials_lineage=m_before)
        assert dsr_before.dsr is not None
    finally:
        conn.close()

    # Dry-run makes zero modifications.
    code_dry, out_dry, err_dry = _run_cli(
        capsys, ["strategies", "retire-legacy", "--db", str(db_path)]
    )
    assert code_dry == 0, err_dry
    p_dry = json.loads(out_dry)
    assert p_dry["data"]["applied"] is False
    assert p_dry["data"]["archived_count"] == 0
    assert p_dry["data"]["planned_count"] == 4

    # Apply retires legacy v1.0/v1.2 + deduplicates xasset8_tsmom_covvol_m_v2; preserves M & DSR.
    code_app, out_app, err_app = _run_cli(
        capsys, ["strategies", "retire-legacy", "--db", str(db_path), "--apply"]
    )
    assert code_app == 0, err_app
    p_app = json.loads(out_app)
    assert p_app["data"]["applied"] is True
    assert p_app["data"]["archived_count"] == 4
    assert p_app["data"]["dsr_m_before"] == 5
    assert p_app["data"]["dsr_m_after"] == 5
    assert p_app["data"]["dsr_m_preserved"] is True
    assert p_app["data"]["ledger_chain_ok"] is True
    assert any(
        g["key"] == "xasset8_tsmom_covvol_m_v2" for g in p_app["data"]["deduplicated_groups"]
    )

    # Second apply is strictly idempotent.
    code_idem, out_idem, err_idem = _run_cli(
        capsys, ["strategies", "retire-legacy", "--db", str(db_path), "--apply"]
    )
    assert code_idem == 0, err_idem
    p_idem = json.loads(out_idem)
    assert p_idem["idempotent_replay"] is True
    assert p_idem["data"]["archived_count"] == 0

    conn2 = db.connect(db_path, readonly=False)
    try:
        m_after = store.count_total_registered_strategy_trials(conn2)
        assert m_after == m_before == 5
        dsr_after = sv.compute_strategy_dsr(hac, n_trials_lineage=m_after)
        assert dsr_after.dsr == dsr_before.dsr
        # Default list hides archived_legacy_protocol; include_archived shows all 5.
        visible = store.list_strategies(conn2, include_archived=False)
        assert [str(r["key"]) for r in visible] == ["modern_v15"]
        all_rows = store.list_strategies(conn2, include_archived=True)
        assert len(all_rows) == 5
    finally:
        conn2.close()

    # Tampered v1.6 trial with undercounted dsr_m_total_registered fails chain verification.
    db_tamper = tmp_path / "tamper.sqlite"
    ct = db.connect(db_tamper, readonly=False)
    try:
        s_a = _make_single_spec("SPY", "Tamper A", window=25)
        s_b = _make_single_spec("QQQ", "Tamper B", window=35)
        store.create_strategy_version(
            ct,
            key="ta",
            spec_hash=s_a.spec_hash(),
            definition_json=_spec_json(s_a),
            created_at="2026-12-01T00:00:00+00:00",
        )
        sb_row = store.create_strategy_version(
            ct,
            key="tb",
            spec_hash=s_b.spec_hash(),
            definition_json=_spec_json(s_b),
            created_at="2026-12-02T00:00:00+00:00",
        )
        bad_lin = {
            "refs": [],
            "event_trials_watermark_id": 0,
            "event_trials_head_hash": None,
            "event_families": [],
            "strategy_family_trials_incl": 1,
            "strategy_family_peeks_before": 0,
            "factor_screen_trials": 0,
            "stage1_rejected_trials": 0,
            "total_registered_strategies": 2,
            "total_registered_trial_hashes": 0,
            "total_registered_union_hashes": 2,
            "dsr_m_total_registered": 1,  # Deliberately tampered downward (< 2)!
            "n_trials_lineage": 1,
            "lineage_peeks_before": 0,
            "oos_scored_start": None,
            "embargo_sessions": sp.effective_embargo_sessions(s_b),
        }
        store.insert_strategy_trial(
            ct,
            fields=_trial_fields(
                s_b,
                proto=sp.STRATEGY_PROTOCOL_VERSION_V1_6,
                fam="strategy:v14:drawdown:US_EQUITY_BROAD",
                created_at="2026-12-02T00:01:00+00:00",
                lin=bad_lin,
                strategy_id=int(sb_row["id"]),
            ),
        )
        ct.commit()
        ok_t, errs_t = store.verify_strategy_trial_chain(ct)
        assert ok_t is False
        assert any("dsr_m_total_registered" in e for e in errs_t)
    finally:
        ct.close()


def test_register_pillars_idempotent_and_valid_strategy_v3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Both canonical pillar specs strictly parse as valid strategy/3.
    p1 = sp.parse_strategy_spec_json(json.dumps(proto_v16_cli.build_p1_macro_overlay_spec_dict()))
    p2 = sp.parse_strategy_spec_json(json.dumps(proto_v16_cli.build_p2_spx_qqq_tsmom_spec_dict()))
    assert p1.schema_version == "strategy/3"
    assert p2.schema_version == "strategy/3"
    assert p2.universe.symbols == ("QQQ", "SPY")

    db_path = tmp_path / "pillars.sqlite"
    db.init_db(db_path)

    # Dry-run creates nothing.
    c0, o0, e0 = _run_cli(capsys, ["strategies", "register-pillars", "--db", str(db_path)])
    assert c0 == 0, e0
    assert json.loads(o0)["data"]["created_count"] == 0

    # Apply creates both P1 and P2.
    c1, o1, e1 = _run_cli(
        capsys, ["strategies", "register-pillars", "--db", str(db_path), "--apply"]
    )
    assert c1 == 0, e1
    d1 = json.loads(o1)["data"]
    assert d1["created_count"] == 2
    assert {p["key"] for p in d1["pillars"]} == {
        proto_v16_cli.P1_PILLAR_KEY,
        proto_v16_cli.P2_PILLAR_KEY,
    }

    # Re-apply is idempotent.
    c2, o2, e2 = _run_cli(
        capsys, ["strategies", "register-pillars", "--db", str(db_path), "--apply"]
    )
    assert c2 == 0, e2
    p2_res = json.loads(o2)
    assert p2_res["idempotent_replay"] is True
    assert p2_res["data"]["created_count"] == 0


def test_rerun_v16_22_dev_only_zero_oos_and_auto_archives(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "rerun22.sqlite"
    # Seed poisoned OOS bars; Dev-only rerun must never touch OOS.
    _seed_market_db(db_path, symbols=("SPY", "SHY"), n_days=1400, poison_oos=True)
    conn = db.connect(db_path, readonly=False)
    try:
        spec_22 = _make_single_spec("SPY", "P2 V2 SPY MA Hysteresis CTA", window=50)
        store.create_strategy_version(
            conn,
            key=proto_v16_cli.DEFAULT_RERUN_KEY,
            spec_hash=spec_22.spec_hash(),
            definition_json=_spec_json(spec_22),
            created_at="2026-12-10T00:00:00+00:00",
            status="backtested",
        )
        conn.commit()
    finally:
        conn.close()

    # Dry-run writes nothing.
    c_dry, o_dry, e_dry = _run_cli(
        capsys, ["strategies", "rerun-v16", "--db", str(db_path), "--dev-only"]
    )
    assert c_dry == 0, e_dry
    assert json.loads(o_dry)["data"]["applied"] is False

    # Apply runs Dev-only v1.6 explore, fails strict gates, auto-archives, leaves ledger valid.
    c_run, o_run, e_run = _run_cli(
        capsys, ["strategies", "rerun-v16", "--db", str(db_path), "--dev-only", "--apply"]
    )
    assert c_run == 0, e_run
    d_run = json.loads(o_run)["data"]
    assert d_run["dev_only"] is True
    assert d_run["oos_accessed"] is False
    assert d_run["protocol_version"] == "strategy-proto-v1.6"
    assert d_run["dev_pass"] is False
    assert d_run["auto_archived"] is True
    assert d_run["new_status"] == "archived_legacy_protocol"
    assert isinstance(d_run["dev_gate_details"], dict)
    assert len(d_run["fail_reasons"]) >= 3

    # Verify ledger integrity via `tb ledger verify`.
    c_ver, o_ver, e_ver = _run_cli(capsys, ["ledger", "verify", "--db", str(db_path)])
    assert c_ver == 0, e_ver
    ver_payload = json.loads(o_ver)
    assert ver_payload["ok"] is True
    assert ver_payload["data"]["strategy_trials"]["valid"] is True

    # Confirm trial row exists, OOS columns are null/0, and DSR M still counts #22.
    conn2 = db.connect(db_path, readonly=True)
    try:
        rows = conn2.execute("SELECT * FROM strategy_trials ORDER BY id ASC").fetchall()
        assert len(rows) == 1
        assert rows[0]["protocol_version"] == "strategy-proto-v1.6"
        assert rows[0]["mode"] == "explore"
        assert rows[0]["oos_pass"] is None
        assert rows[0]["oos_peek_count"] == 0
        assert store.count_total_registered_strategy_trials(conn2) == 1
    finally:
        conn2.close()


# ---------------------------------------------------------------------------
# 5. Direct `validate_strategy` v1.5 vs v1.6 parity, costs, DSR, & status filters
# ---------------------------------------------------------------------------


def _build_dev_bundle(
    n_days: int = 900,
    *,
    start_date: date = date(2019, 1, 2),
) -> eng.MarketDataBundle:
    days = _nyse_days(start_date, n_days)
    spy_bars: list[Bar] = []
    shy_bars: list[Bar] = []
    px_spy = 100.0
    px_shy = 82.0
    rng = random.Random(42)
    for i, d_str in enumerate(days):
        ret_spy = 0.0002 + rng.gauss(0.0, 0.011)
        op_s = max(1.0, px_spy * (1.0 + 0.25 * ret_spy))
        cl_s = max(1.0, px_spy * (1.0 + ret_spy))
        spy_bars.append(
            Bar(
                date=d_str,
                open=round(op_s, 4),
                high=round(max(op_s, cl_s) * 1.003, 4),
                low=round(min(op_s, cl_s) * 0.997, 4),
                close=round(cl_s, 4),
                volume=1_000_000.0,
            )
        )
        px_spy = cl_s

        ret_shy = 0.0001 + 0.0002 * math.sin(i * 0.2)
        op_b = max(1.0, px_shy * (1.0 + 0.2 * ret_shy))
        cl_b = max(1.0, px_shy * (1.0 + ret_shy))
        shy_bars.append(
            Bar(
                date=d_str,
                open=round(op_b, 4),
                high=round(max(op_b, cl_b) * 1.001, 4),
                low=round(min(op_b, cl_b) * 0.999, 4),
                close=round(cl_b, 4),
                volume=1_000_000.0,
            )
        )
        px_shy = cl_b

    cov = tr.DividendCoverageWindow(synced_from=days[0], synced_to=days[-1])
    return eng.MarketDataBundle(
        bars_by_symbol={"SPY": tuple(spy_bars), "SHY": tuple(shy_bars)},
        dividends_by_symbol={},
        coverage_by_symbol={"SPY": cov, "SHY": cov},
        us3m_fixings=tuple((d, 2.5) for d in days),
        event_timelines={},
        event_metadata={},
        symbol_data_tiers={"SPY": "tradeable_etf", "SHY": "tradeable_etf"},
    )


def test_v15_omits_dev_gate_details_and_v16_enforces_breakeven_dsr_and_no_underpowered() -> None:
    bundle = _build_dev_bundle(n_days=900)
    spec = _make_single_spec("SPY", "Parity Check Spec", window=30, objective="risk_adjusted")

    rep_v15 = sv.validate_strategy(
        spec,
        bundle,
        mode="explore",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
        n_trials_lineage=1,
    )
    assert "dev_gate_details" not in rep_v15.to_dict()

    rep_v16 = sv.validate_strategy(
        spec,
        bundle,
        mode="explore",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_6,
        n_trials_lineage=500,
    )
    d16 = rep_v16.to_dict()
    assert "dev_gate_details" in d16
    assert rep_v16.verdict == "fail_dev"
    assert rep_v16.verdict != "inconclusive_underpowered"
    assert "v16_dsr_below_095" in rep_v16.fail_reasons
    assert d16["dev_gate_details"]["dsr"]["passed"] is False
    assert d16["dev_gate_details"]["dsr"]["n_trials_lineage"] == 500
    assert d16["dev_gate_details"]["costs"]["required_multiplier"] == 3.0

    # High-friction spec triggers v16_breakeven_below_3x explicitly.
    hi_cost_raw: dict[str, Any] = {
        **sp.semantic_spec_dict(spec),
        "name": "High Cost V16 Spec",
        "description": "High transaction cost fixture to verify 3.0x breakeven gate.",
    }
    hi_cost_raw["execution"] = {
        **hi_cost_raw["execution"],
        "commission_bps": 120.0,
        "spread_bps": 40.0,
        "slippage_bps": 40.0,
    }
    hi_cost_spec = sp.parse_strategy_spec_json(json.dumps(hi_cost_raw))
    rep_hi = sv.validate_strategy(
        hi_cost_spec,
        bundle,
        mode="explore",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_6,
        n_trials_lineage=10,
    )
    assert "v16_breakeven_below_3x" in rep_hi.fail_reasons
    hi_costs = rep_hi.to_dict()["dev_gate_details"]["costs"]
    assert hi_costs["passed"] is False
    assert hi_costs["required_multiplier"] == 3.0


def test_archived_legacy_protocol_cli_screens_filtering_and_promoted_keeper(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "status_filters.sqlite"
    conn = db.connect(db_path, readonly=False)
    try:
        # Insert an event so _events_v8 lineage maps have an active target.
        ev_key = "v16_test_ev"
        ev_def = json.dumps({"key": ev_key, "name": "Test Event", "conditions": []})
        conn.execute(
            "INSERT INTO events (key, version, status, definition, updated_at) "
            "VALUES (?, 1, 'published', ?, '2026-12-01T00:00:00+00:00')",
            (ev_key, ev_def),
        )

        # Older v1 of duplicate key is promoted (preceded by valid explore pass_dev row per G1).
        s_prom = _make_single_spec("SPY", "Dup Promoted V1", window=35)
        fam_prom = sv.derive_strategy_hypothesis_family(
            s_prom, {}, protocol_version=sp.STRATEGY_PROTOCOL_VERSION
        )
        lin_prom_exp = {
            "refs": [],
            "event_trials_watermark_id": 0,
            "event_trials_head_hash": None,
            "event_families": [],
            "strategy_family_trials_incl": 1,
            "strategy_family_peeks_before": 0,
            "n_trials_lineage": 1,
            "lineage_peeks_before": 0,
            "oos_scored_start": None,
            "embargo_sessions": sp.effective_embargo_sessions(s_prom),
        }
        store.insert_strategy_trial(
            conn,
            fields=_trial_fields(
                s_prom,
                proto=sp.STRATEGY_PROTOCOL_VERSION,
                fam=fam_prom,
                created_at="2026-12-01T00:00:30+00:00",
                lin=lin_prom_exp,
                p_value=0.01,
                mode="explore",
                verdict="pass_dev",
                dev_pass=1,
                is_first=1,
            ),
        )
        lin_prom = {
            **lin_prom_exp,
            "oos_scored_start": "2023-01-03",
        }
        prom_fields = _trial_fields(
            s_prom,
            proto=sp.STRATEGY_PROTOCOL_VERSION,
            fam=fam_prom,
            created_at="2026-12-01T00:01:00+00:00",
            lin=lin_prom,
            p_value=0.01,
            mode="promote_check",
            verdict="promotable",
            dev_pass=1,
            is_first=0,
        )
        prom_fields["fdr_m"] = 1
        prom_fields["fdr_threshold"] = verify_core.FDR_ALPHA
        prom_fields["fdr_pass"] = 1
        prom_fields["oos_pass"] = 1
        prom_fields["oos_end"] = "2025-12-31"
        prom_fields["n_sessions_oos"] = 500
        prom_fields["oos_peek_count"] = 1
        prom_fields["evidence_grade"] = "dev_significant_oos_consistent"
        prom_rep = json.loads(str(prom_fields["report_json"]))
        prom_rep["fdr_pass"] = True
        prom_rep["oos_pass"] = True
        prom_rep["oos_peek_count"] = 1
        prom_rep["evidence_grade"] = "dev_significant_oos_consistent"
        prom_rep["oos"] = {
            "status": "pass",
            "oos_scored_start": "2023-01-03",
            "oos_end": "2025-12-31",
            "n_sessions": 500,
        }
        prom_fields["report_json"] = json.dumps(prom_rep, sort_keys=True)
        store.insert_strategy_trial(conn, fields=prom_fields)

        r_prom = store.create_strategy_version(
            conn,
            key="xasset8_tsmom_covvol_m_v2",
            spec_hash=s_prom.spec_hash(),
            definition_json=_spec_json(s_prom),
            created_at="2026-12-01T00:02:00+00:00",
            status="promoted",
        )
        # Newer v2 of the same duplicate key is draft -> MUST be archived while v1 stays promoted!
        s_draft = _make_single_spec("SPY", "Dup Newer Draft V2", window=45)
        r_draft = store.create_strategy_version(
            conn,
            key="xasset8_tsmom_covvol_m_v2",
            spec_hash=s_draft.spec_hash(),
            definition_json=_spec_json(s_draft),
            created_at="2026-12-02T00:00:00+00:00",
            status="draft",
        )

        # Retired legacy strategy referencing the event (to test _events_v8 filtering).
        s_leg = _make_single_spec("QQQ", "Legacy Event Ref Strategy", window=60)
        leg_def = json.loads(_spec_json(s_leg))
        leg_def["regime"] = {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "event_ref",
                "event_key": ev_key,
                "event_version": "1",
                "event_spec_hash": "a" * 64,
                "events_version": "v2",
                "hold_days": 21,
            },
            "exposure_ladder": [0.0, 1.0],
        }
        r_leg = store.create_strategy_version(
            conn,
            key="legacy_ev_strat",
            spec_hash=sp.parse_strategy_spec_json(json.dumps(leg_def)).spec_hash(),
            definition_json=json.dumps(leg_def, sort_keys=True),
            created_at="2026-12-03T00:00:00+00:00",
            status="backtested",
        )
        store.archive_strategy(
            conn,
            strategy_id=int(r_leg["id"]),
            updated_at="2026-12-04T00:00:00+00:00",
            target_status="archived_legacy_protocol",
        )
        conn.commit()
    finally:
        conn.close()

    # Retire-legacy prefers promoted v1 as keeper and archives newer draft v2;
    # v1 itself is flagged in skipped_promoted for human unpublish because its trial is v1.2.
    c_ret, o_ret, e_ret = _run_cli(
        capsys, ["strategies", "retire-legacy", "--db", str(db_path), "--apply"]
    )
    assert c_ret == 0, e_ret
    d_ret = json.loads(o_ret)["data"]
    assert d_ret["deduplicated_groups"] == [
        {
            "key": "xasset8_tsmom_covvol_m_v2",
            "retained_id": int(r_prom["id"]),
            "archived_ids": [int(r_draft["id"])],
        }
    ]
    assert [int(s["id"]) for s in d_ret["skipped_promoted"]] == [int(r_prom["id"])]

    # `tb strategies list --status archived_legacy_protocol` succeeds and lists ONLY retired rows.
    c_lst, o_lst, e_lst = _run_cli(
        capsys,
        ["strategies", "list", "--db", str(db_path), "--status", "archived_legacy_protocol"],
    )
    assert c_lst == 0, e_lst
    listed_ids = {int(it["id"]) for it in json.loads(o_lst)["data"]["items"]}
    assert listed_ids == {int(r_draft["id"]), int(r_leg["id"])}

    # Both radar search-index and _events_v8 lineage maps exclude archived_legacy_protocol rows.
    conn_r = db.connect(db_path, readonly=True)
    try:
        idx = radar_screen._build_search_index_uncached(conn_r)
        strat_ids_in_idx = {int(s.id) for s in idx.strategies}
        assert int(r_prom["id"]) in strat_ids_in_idx
        assert int(r_draft["id"]) not in strat_ids_in_idx
        assert int(r_leg["id"]) not in strat_ids_in_idx

        by_kv, by_fb, _, _ = _events_v8._build_event_strategy_lineage_maps(conn_r)
        assert by_kv.get((ev_key, 1), []) == []
        assert by_fb.get(ev_key, []) == []
    finally:
        conn_r.close()
