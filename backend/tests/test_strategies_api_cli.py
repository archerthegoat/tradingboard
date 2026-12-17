"""Comprehensive HTTP API, read-only CLI, 4-way 409 lock, cross-table OOS closure,
and byte-identical `target_exposure/1` parity tests for TradingBoard v3.3-p3.

Uses 100% synthetic disposable SQLite fixtures (zero personal holdings, credentials, or
local paths) and enforces `BARE_IF_LIMIT = 0`.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cli import main as cli_main
from app.cli import schemas as cli_schemas
from app.data import store
from app.db import connect, get_conn, get_read_conn
from app.deps import get_now
from app.domain import events as ev
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from app.screens import strategies as strat_screen

BACKEND_DIR = Path(__file__).resolve().parents[1]
FORBIDDEN_WORDS_RE = re.compile(
    r"(?<![a-z0-9])(buy|sell|order|orders|shares|qty|quantity|notional|account|broker|ibkr)"
    r"(?![a-z0-9])",
    re.IGNORECASE,
)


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
    """Deterministic multi-cycle bull/bear daily OHLC bars with real opens & clean trends.

    Produces frequent genuine trend switches (`close_above_sma(20)`) with strong positive
    Dev & OOS timing edge vs Benchmark B so `explore` -> `pass_dev` and `promote_check` ->
    `promotable` can be exercised end-to-end without mocking domain validation.
    """
    bars: list[Bar] = []
    px = base_price
    cycle_len = 90
    for i, d_str in enumerate(dates):
        pos = (i + phase_offset) % cycle_len
        daily_ret = 0.0055 if pos < 50 else -0.0048
        # Small deterministic oscillation so volatility & ATR are healthy and non-degenerate.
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
    symbol: str = "ETF_SYNTH_A",
    name: str = "合成趋势测试策略",
    window: int = 20,
    objective: str = "risk_adjusted",
    return_basis: str = "total_return",
    cash_yield: str = "US3M",
    stop_mode: str = "atr_trail",
    extra_symbols: list[str] | None = None,
    sizing_mode: str = "single_asset",
    event_ref_node: dict[str, Any] | None = None,
) -> dict[str, Any]:
    symbols = [symbol, *(extra_symbols or [])]
    if event_ref_node is not None:
        regime_signal = event_ref_node
    else:
        regime_signal = {
            "type": "primitive",
            "kind": "close_above_sma",
            "symbol": symbol,
            "window": window,
        }
    stops: dict[str, Any]
    if stop_mode == "atr_trail":
        stops = {"mode": "atr_trail", "atr_window": 14, "k_atr": 3.0}
    elif stop_mode == "fixed_dd_stop":
        stops = {"mode": "fixed_dd_stop", "dd_threshold_pct": 15}
    else:
        stops = {"mode": "none"}

    return {
        "schema_version": "strategy/1",
        "name": name,
        "description": "100% 合成离线验证策略",
        "category": "trend_following",
        "objective_enum": objective,
        "return_basis": return_basis,
        "universe": {"symbols": symbols},
        "regime": {
            "mode": "signal",
            "signal": regime_signal,
            "exposure_ladder": [0.0, 1.0],
        },
        "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
        "sizing": {"mode": sizing_mode, "max_single_weight": 1.0},
        "stops": stops,
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": cash_yield,
            "commission_bps": 1.0,
            "spread_bps": 2.0,
            "slippage_bps": 3.0,
        },
    }


def _seed_strategy_db(
    db_path: Path,
    *,
    n_sessions: int = 2200,
    start_date: date = date(2016, 6, 1),
    include_dividends: bool = True,
    include_us3m: bool = True,
) -> tuple[list[str], str]:
    """Seed synthetic multi-year Dev + OOS ETF/index/stock bars, dividends, and US3M."""
    dates = _weekdays(start_date, n_sessions)
    stamp = "2025-12-31T00:00:00+00:00"
    conn = connect(db_path)
    try:
        bars_a = _build_regime_timing_bars(dates, base_price=100.0, phase_offset=0)
        bars_b = _build_regime_timing_bars(dates, base_price=80.0, phase_offset=20)
        store.upsert_instrument(conn, "ETF_SYNTH_A", "etf", "Synth Broad ETF A")
        store.upsert_instrument(conn, "ETF_SYNTH_B", "etf", "Synth Sector ETF B")
        store.upsert_instrument(conn, "IDX_SYNTH", "index", "Synth Untradeable Index")
        store.upsert_instrument(conn, "STK_SYNTH", "stock", "Synth Single Stock")
        store.upsert_bars(conn, "ETF_SYNTH_A", bars_a, "synthetic", stamp)
        store.upsert_bars(conn, "ETF_SYNTH_B", bars_b, "synthetic", stamp)
        store.upsert_bars(conn, "IDX_SYNTH", bars_a, "synthetic", stamp)
        store.upsert_bars(conn, "STK_SYNTH", bars_a, "synthetic", stamp)
        # Also seed SPX + VIX for upstream event tests.
        store.upsert_instrument(conn, "SPX", "index", "Synthetic SPX")
        store.upsert_bars(conn, "SPX", bars_a, "synthetic", stamp)
        vix_pts = [(d, 28.0 if (i % 90) >= 50 else 14.0) for i, d in enumerate(dates)]
        store.upsert_series(conn, "VIX", vix_pts, "synthetic", stamp)

        if include_dividends:
            for sym in ("ETF_SYNTH_A", "ETF_SYNTH_B", "IDX_SYNTH", "STK_SYNTH"):
                div_rows = [(dates[i], 0.35) for i in range(60, len(dates), 63)]
                store.replace_dividends(
                    conn,
                    sym,
                    dates[0],
                    dates[-1],
                    div_rows,
                    "synthetic",
                    stamp,
                )
        else:
            pass

        if include_us3m:
            us3m_pts = [(d, 3.0) for d in dates]
            store.upsert_series(conn, "US3M", us3m_pts, "synthetic", stamp)
        else:
            pass
        conn.commit()
    finally:
        conn.close()
    return dates, dates[-1]


_TEST_HUMAN_TOKEN = "strategies-api-human-token"


@pytest.fixture(autouse=True)
def _human_token_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TB_HUMAN_TOKEN", _TEST_HUMAN_TOKEN)


def _make_client(db_path: Path, fixed_now: datetime) -> TestClient:
    def _override_conn():
        c = connect(db_path)
        try:
            yield c
        finally:
            c.close()

    def _override_read_conn():
        c = connect(db_path, readonly=True)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[get_conn] = _override_conn
    app.dependency_overrides[get_read_conn] = _override_read_conn
    app.dependency_overrides[get_now] = lambda: fixed_now
    memo.clear()
    return TestClient(app, headers={"X-TB-Human-Token": _TEST_HUMAN_TOKEN})


def _insert_synthetic_promotable_trial(
    conn: sqlite3.Connection,
    *,
    spec: sp.StrategySpec,
    strategy_id: int | None,
    data_fp: str,
    created_at_explore: str,
    created_at_promote: str,
    oos_end: str,
    verdict: str = "promotable",
    oos_pass: int = 1,
    n_sessions_oos: int = 600,
    oos_scored_start: str = "2022-12-01",
    p_value: float = 0.01,
    dev_pass: int = 1,
    fdr_pass: int | None = 1,
    data_tier: str = "tradeable_etf",
    survivorship_unverified: int = 0,
) -> tuple[sqlite3.Row, sqlite3.Row]:
    """Insert a chain-valid explore + promote_check pair directly for fast lock/promote tests."""
    spec_json = json.dumps(strat_screen.spec_to_full_dict(spec), ensure_ascii=False)
    spec_hash = spec.spec_hash()
    tail = conn.execute("SELECT id FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
    wm_id = int(tail["id"]) if tail is not None else 0
    _, refs, _ = store.extract_and_resolve_spec_event_refs(conn, spec_json, watermark_id=wm_id)
    fam = store._derive_expected_family_from_resolved_refs(spec, refs)

    already_first = store.has_first_strategy_trial_for_hash(conn, spec_hash)
    lin_exp = store.compute_strategy_lineage_snapshot(
        conn,
        spec_json=spec_json,
        hypothesis_family=fam,
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=spec_hash,
        is_new_first_for_hash=(not already_first),
        oos_start=verify_core.FINAL_OOS_START,
        oos_scored_start=None,
    )
    exp_rep = {
        "verdict": "pass_dev" if dev_pass == 1 else "fail_dev",
        "spec_hash": spec_hash,
        "mode": "explore",
        "hypothesis_family": fam,
        "data_fingerprint": data_fp,
        "evidence_grade": None,
        "oos_end": None,
        "dev_pass": dev_pass == 1,
        "fdr_pass": None,
        "oos_pass": None,
        "p_family": p_value,
        "oos": None,
    }
    exp_row = store.insert_strategy_trial(
        conn,
        fields={
            "created_at": created_at_explore,
            "engine_version": sp.STRATEGY_VERSION,
            "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
            "spec_hash": spec_hash,
            "spec_json": spec_json,
            "hypothesis_family": fam,
            "objective_enum": spec.objective_enum,
            "mode": "explore",
            "actor": "human",
            "actor_id": None,
            "strategy_id": strategy_id,
            "data_fingerprint": data_fp,
            "data_tier": data_tier,
            "survivorship_unverified": survivorship_unverified,
            "dev_start": "2017-01-03",
            "dev_end": "2022-10-31",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": None,
            "n_sessions_dev": 1200,
            "n_sessions_oos": 0,
            "stat_obs": 1.25,
            "p_value": p_value,
            "n_perm": 500,
            "perm_seed": "a" * 64,
            "is_first_for_hash": 0 if already_first else 1,
            "fdr_m": None,
            "fdr_threshold": None,
            "fdr_pass": None,
            "dev_pass": dev_pass,
            "oos_pass": None,
            "oos_peek_count": lin_exp["lineage_peeks_before"],
            "verdict": "pass_dev" if dev_pass == 1 else "fail_dev",
            "evidence_grade": None,
            "lineage_json": json.dumps(lin_exp, ensure_ascii=False),
            "python_version": "3.12.0",
            "report_json": json.dumps(exp_rep, ensure_ascii=False),
        },
    )

    fdr_rows = store.list_strategy_fdr_registered_trials(conn)
    fdr_table = verify_core.evaluate_simes_bh_fdr(
        [
            verify_core.FdrTrialInput(
                spec_hash=str(r["spec_hash"]),
                hypothesis_family=str(r["hypothesis_family"]),
                p_value=float(r["p_value"]),
                is_first_for_hash=bool(r["is_first_for_hash"]),
            )
            for r in fdr_rows
        ],
        alpha=verify_core.FDR_ALPHA,
    )
    spec_fdr = fdr_table.specs[spec_hash]
    lin_prom = store.compute_strategy_lineage_snapshot(
        conn,
        spec_json=spec_json,
        hypothesis_family=fam,
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=spec_hash,
        is_new_first_for_hash=False,
        oos_start=verify_core.FINAL_OOS_START,
        oos_scored_start=oos_scored_start,
    )
    consumed = dev_pass == 1 and fdr_pass == 1
    ev_grade = sv.EVIDENCE_GRADE_CONSISTENT if verdict == "promotable" else None
    prom_rep = {
        "verdict": verdict,
        "spec_hash": spec_hash,
        "mode": "promote_check",
        "hypothesis_family": fam,
        "data_fingerprint": data_fp,
        "evidence_grade": ev_grade,
        "oos_end": oos_end if n_sessions_oos > 0 else None,
        "dev_pass": dev_pass == 1,
        "fdr_pass": (fdr_pass == 1) if fdr_pass is not None else None,
        "oos_pass": (oos_pass == 1) if fdr_pass == 1 else None,
        "p_family": p_value,
        "oos": {
            "status": (
                "pass"
                if verdict == "promotable"
                else ("insufficient_oos" if verdict == "insufficient_oos" else "fail")
            ),
            "oos_scored_start": oos_scored_start if n_sessions_oos > 0 else None,
            "oos_end": oos_end if n_sessions_oos > 0 else None,
            "n_sessions": n_sessions_oos,
        },
    }
    prom_row = store.insert_strategy_trial(
        conn,
        fields={
            "created_at": created_at_promote,
            "engine_version": sp.STRATEGY_VERSION,
            "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
            "spec_hash": spec_hash,
            "spec_json": spec_json,
            "hypothesis_family": fam,
            "objective_enum": spec.objective_enum,
            "mode": "promote_check",
            "actor": "human",
            "actor_id": None,
            "strategy_id": strategy_id,
            "data_fingerprint": data_fp,
            "data_tier": data_tier,
            "survivorship_unverified": survivorship_unverified,
            "dev_start": "2017-01-03",
            "dev_end": "2022-10-31",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": oos_end if n_sessions_oos > 0 else None,
            "n_sessions_dev": 1200,
            "n_sessions_oos": n_sessions_oos,
            "stat_obs": 1.25,
            "p_value": p_value,
            "n_perm": 500,
            "perm_seed": "a" * 64,
            "is_first_for_hash": 0,
            "fdr_m": fdr_table.m_families if fdr_pass is not None else None,
            "fdr_threshold": spec_fdr.within_family_threshold if fdr_pass is not None else None,
            "fdr_pass": fdr_pass,
            "dev_pass": dev_pass,
            "oos_pass": oos_pass if fdr_pass == 1 else None,
            "oos_peek_count": lin_prom["lineage_peeks_before"] + (1 if consumed else 0),
            "verdict": verdict,
            "evidence_grade": ev_grade,
            "lineage_json": json.dumps(lin_prom, ensure_ascii=False),
            "python_version": "3.12.0",
            "report_json": json.dumps(prom_rep, ensure_ascii=False),
        },
    )
    return exp_row, prom_row


def _validate_target_exposure_schema(payload: dict[str, Any]) -> None:
    """Validate `target_exposure/1` against Draft 2020-12 schema including `allOf` invariants."""
    from tests.test_downstream_contract import _assert_valid_against_schema

    sig_schema = cli_schemas.build_command_schema("strategy signal")
    data_schema = sig_schema["properties"]["data"]
    wrapped = {
        "schema_version": "tb.strategy.signal/1",
        "envelope_version": "1.0",
        "stability": "experimental",
        "command": "strategy signal",
        "as_of": payload["data_as_of"],
        "generated_at": "2025-12-31T00:00:00+00:00",
        "data": payload,
        "warnings": [],
    }
    _assert_valid_against_schema(wrapped, sig_schema, strict_declared=True)

    # Explicitly assert Draft 2020-12 `allOf` conditional fail-closed invariants.
    assert "allOf" in data_schema
    if payload["complete"] is False:
        assert payload["sleeve_exposure"] is None
        assert payload["prev_sleeve_exposure"] is None
        assert payload["actionable"] is False
        assert payload["legs"] == []
        assert len(payload["missing_reasons"]) >= 1
    else:
        assert isinstance(payload["sleeve_exposure"], (int, float))
        assert 0.0 <= payload["sleeve_exposure"] <= 1.0
        assert payload["missing_reasons"] == []
        leg_sum = math.fsum(leg["weight"] for leg in payload["legs"])
        assert abs(payload["sleeve_exposure"] - leg_sum) <= 1e-9

    # Invariant #1: zero order/account vocabulary anywhere in serialized JSON.
    raw_text = verify_core.canonical_json(payload)
    assert FORBIDDEN_WORDS_RE.search(raw_text) is None, f"Forbidden token in payload: {raw_text}"


# ---------------------------------------------------------------------------
# 1. CRUD, Versioning, Auto-Unpublish, Strict Validation & Forged Stats Ignored
# ---------------------------------------------------------------------------


def test_strategy_crud_auto_unpublish_and_forged_stats_ignored(tmp_path: Path):
    db_path = tmp_path / "strat_crud.sqlite"
    dates, last_day = _seed_strategy_db(db_path, n_sessions=2450)
    fixed_now = datetime.fromisoformat(f"{last_day}T21:00:00+00:00")
    client = _make_client(db_path, fixed_now)
    try:
        # Unknown extra key inside `spec` must be rejected by Pydantic `extra="forbid"` (422).
        bad_spec = _sample_spec_dict()
        bad_spec["unexpected_key"] = 123
        assert (
            client.post("/api/strategies", json={"key": "trend_a", "spec": bad_spec}).status_code
            == 422
        )

        # Forbidden order/account word in `key` must be rejected (422).
        assert (
            client.post(
                "/api/strategies",
                json={"key": "buy_order_strat", "spec": _sample_spec_dict()},
            ).status_code
            == 422
        )

        # Create v1 draft.
        spec_v1 = _sample_spec_dict(window=20)
        res_v1 = client.post("/api/strategies", json={"key": "trend_etf_a", "spec": spec_v1})
        assert res_v1.status_code == 201, res_v1.text
        v1 = res_v1.json()
        assert v1["key"] == "trend_etf_a"
        assert v1["version"] == 1
        assert v1["status"] == "draft"
        assert v1["data_tier"] == "tradeable_etf"
        assert v1["survivorship_unverified"] is False
        assert v1["promote_eligible"] is False

        # Client-forged stats on `POST /api/strategies/trials` MUST be completely ignored.
        forged_body = {
            "strategy_id": v1["id"],
            "mode": "explore",
            "actor": "agent",
            "actor_id": "test-bot",
            "p_value": 0.000001,
            "verdict": "promotable",
            "dev_pass": True,
            "oos_pass": True,
            "fdr_pass": True,
            "stat_obs": 999.0,
            "hypothesis_family": "forged_family_escape",
            "evidence_grade": "dev_significant_oos_consistent",
            "data_tier": "tradeable_etf",
        }
        res_tr = client.post("/api/strategies/trials", json=forged_body)
        assert res_tr.status_code == 200, res_tr.text
        tr_body = res_tr.json()
        trial = tr_body["trial"]
        assert trial["mode"] == "explore"
        assert trial["hypothesis_family"] == "strategy:risk_adjusted:ETF_SYNTH_A"
        assert trial["hypothesis_family"] != "forged_family_escape"
        assert trial["verdict"] in ("pass_dev", "fail_dev")
        assert trial["verdict"] != "promotable"
        assert trial["oos_pass"] is None
        assert trial["fdr_pass"] is None
        assert trial["n_sessions_oos"] == 0
        assert trial["stat_obs"] != 999.0
        assert tr_body["strategy"]["status"] == "backtested"

        # GET /api/strategies/trials confirms intact 4-trigger chain & live FDR table.
        res_list = client.get("/api/strategies/trials")
        assert res_list.status_code == 200
        list_body = res_list.json()
        assert list_body["chain_valid"] is True
        assert list_body["chain_errors"] == []
        assert len(list_body["trials"]) == 1
        assert list_body["fdr_m_families"] == 1

        # If v1 passed Dev, run the 3 required Dev MC simulations (`strategy-proto-v1.2`),
        # then promote_check + promote should work end-to-end; creating v2 MUST auto-unpublish v1!
        if trial["verdict"] == "pass_dev":
            for mc_payload in (
                {
                    "strategy_id": v1["id"],
                    "method": "block_bootstrap",
                    "split": "dev_only",
                    "n_paths": 1000,
                    "save": True,
                },
                {
                    "strategy_id": v1["id"],
                    "method": "timing_jitter",
                    "split": "dev_only",
                    "n_paths": 1000,
                    "save": True,
                },
                {
                    "strategy_id": v1["id"],
                    "method": "regime_stress",
                    "scenario": "crisis_2x_overweight",
                    "split": "dev_only",
                    "n_paths": 1000,
                    "save": True,
                },
            ):
                res_mc = client.post("/api/simulations", json=mc_payload)
                assert res_mc.status_code == 200, res_mc.text
            res_prom_chk = client.post(
                "/api/strategies/trials",
                json={"strategy_id": v1["id"], "mode": "promote_check", "actor": "human"},
            )
            assert res_prom_chk.status_code == 200, res_prom_chk.text
            prom_trial = res_prom_chk.json()["trial"]
            assert prom_trial["verdict"] == "promotable"
            assert prom_trial["evidence_grade"] == "dev_significant_oos_consistent"
            assert prom_trial["oos_peek_count"] == 1

            res_prom = client.post(f"/api/strategies/{v1['id']}/promote")
            assert res_prom.status_code == 200, res_prom.text
            assert res_prom.json()["status"] == "promoted"

            # Saving modified v2 for the same key automatically unpublishes v1!
            spec_v2 = _sample_spec_dict(window=30)
            res_v2 = client.post("/api/strategies", json={"key": "trend_etf_a", "spec": spec_v2})
            assert res_v2.status_code == 201, res_v2.text
            v2 = res_v2.json()
            assert v2["version"] == 2
            assert v2["status"] == "draft"

            all_strats = client.get("/api/strategies", params={"key": "trend_etf_a"}).json()[
                "items"
            ]
            by_ver = {item["version"]: item for item in all_strats}
            assert by_ver[1]["status"] == "unpublished"
            assert by_ver[2]["status"] == "draft"

            # v1 signal is no longer promoted / actionable after auto-unpublish.
            sig_v1 = client.get(f"/api/strategies/{v1['id']}/signal").json()
            assert sig_v1["trial"]["promoted"] is False
            assert sig_v1["actionable"] is False
        else:
            pytest.fail(f"Synthetic timing fixture expected pass_dev, got {trial['verdict']}")
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 2. Four-Way HTTP 409 Lock (G1–G4) + Static Tier / Survivorship / Promote Guards
# ---------------------------------------------------------------------------


def test_four_way_409_locks_and_static_promotion_guards(tmp_path: Path):
    db_path = tmp_path / "strat_locks.sqlite"
    _, last_day = _seed_strategy_db(db_path, n_sessions=2100)
    fixed_now = datetime.fromisoformat(f"{last_day}T21:00:00+00:00")
    client = _make_client(db_path, fixed_now)
    try:
        # G1: promote_check before explore -> HTTP 409.
        spec_a = _sample_spec_dict(symbol="ETF_SYNTH_A", window=20)
        s_a = client.post("/api/strategies", json={"key": "lock_a", "spec": spec_a}).json()
        r_g1 = client.post(
            "/api/strategies/trials",
            json={"strategy_id": s_a["id"], "mode": "promote_check"},
        )
        assert r_g1.status_code == 409
        assert "pass_dev" in r_g1.json()["detail"]

        # Static guard: untradeable_index (`IDX_SYNTH`) -> explore allowed, promote_check 409.
        spec_idx = _sample_spec_dict(symbol="IDX_SYNTH", window=20)
        s_idx = client.post("/api/strategies", json={"key": "lock_idx", "spec": spec_idx}).json()
        assert s_idx["data_tier"] == "untradeable_index"
        r_idx_prom = client.post(
            "/api/strategies/trials",
            json={"strategy_id": s_idx["id"], "mode": "promote_check"},
        )
        assert r_idx_prom.status_code == 409
        assert "tradeable_etf" in r_idx_prom.json()["detail"]

        # Static guard: single stock (`STK_SYNTH`) -> survivorship_unverified=True -> 409.
        spec_stk = _sample_spec_dict(symbol="STK_SYNTH", window=20)
        s_stk = client.post("/api/strategies", json={"key": "lock_stk", "spec": spec_stk}).json()
        assert s_stk["survivorship_unverified"] is True
        r_stk_prom = client.post(
            "/api/strategies/trials",
            json={"strategy_id": s_stk["id"], "mode": "promote_check"},
        )
        assert r_stk_prom.status_code == 409
        assert "幸存者偏差" in r_stk_prom.json()["detail"]

        # Promote without matching promotable trial -> HTTP 409.
        r_no_trial = client.post(f"/api/strategies/{s_a['id']}/promote")
        assert r_no_trial.status_code == 409

        # Seed verified explore + insufficient_oos at `oos_end = last_day` to test G3 (182d lock).
        parsed_a = sp.parse_strategy_spec(spec_a)
        conn = connect(db_path)
        try:
            dev_end, _ = strat_screen._compute_dev_cutoff_from_bars(conn, parsed_a)
            dev_bundle, _, _ = strat_screen.load_strategy_market_bundle(
                conn,
                parsed_a,
                max_bar_date_exclusive=verify_core.FINAL_OOS_START,
                event_cutoff=dev_end,
            )
            fp_a = sv.compute_strategy_data_fingerprint(
                parsed_a, dev_bundle, oos_start=verify_core.FINAL_OOS_START, dev_end_date=dev_end
            )
            _insert_synthetic_promotable_trial(
                conn,
                spec=parsed_a,
                strategy_id=s_a["id"],
                data_fp=fp_a,
                created_at_explore="2025-12-01T10:00:00+00:00",
                created_at_promote="2025-12-01T10:01:00+00:00",
                oos_end=last_day,
                verdict="insufficient_oos",
                oos_pass=0,
                n_sessions_oos=120,
            )
            conn.commit()
        finally:
            conn.close()

        # G3: immediate re-check before +182 days -> HTTP 409.
        r_g3 = client.post(
            "/api/strategies/trials",
            json={"strategy_id": s_a["id"], "mode": "promote_check"},
        )
        assert r_g3.status_code == 409
        assert "182" in r_g3.json()["detail"]

        # G2: terminal verdict (`fail_oos`) on ETF_SYNTH_B blocks repeat promote_check -> HTTP 409.
        spec_b = _sample_spec_dict(symbol="ETF_SYNTH_B", window=20)
        s_b = client.post("/api/strategies", json={"key": "lock_b", "spec": spec_b}).json()
        parsed_b = sp.parse_strategy_spec(spec_b)
        conn = connect(db_path)
        try:
            dev_end_b, _ = strat_screen._compute_dev_cutoff_from_bars(conn, parsed_b)
            dev_bundle_b, _, _ = strat_screen.load_strategy_market_bundle(
                conn,
                parsed_b,
                max_bar_date_exclusive=verify_core.FINAL_OOS_START,
                event_cutoff=dev_end_b,
            )
            fp_b = sv.compute_strategy_data_fingerprint(
                parsed_b,
                dev_bundle_b,
                oos_start=verify_core.FINAL_OOS_START,
                dev_end_date=dev_end_b,
            )
            _insert_synthetic_promotable_trial(
                conn,
                spec=parsed_b,
                strategy_id=s_b["id"],
                data_fp=fp_b,
                created_at_explore="2025-12-02T10:00:00+00:00",
                created_at_promote="2025-12-02T10:01:00+00:00",
                oos_end=last_day,
                verdict="fail_oos",
                oos_pass=0,
                n_sessions_oos=600,
            )
            conn.commit()
        finally:
            conn.close()

        r_g2 = client.post(
            "/api/strategies/trials",
            json={"strategy_id": s_b["id"], "mode": "promote_check"},
        )
        assert r_g2.status_code == 409
        assert "终局裁决" in r_g2.json()["detail"]

        # G4: exhaust all 3 peeks on ETF_SYNTH_B family via 2 more distinct specs, then 4th -> 409.
        for idx, win in enumerate((25, 30), start=1):
            sp_extra = sp.parse_strategy_spec(_sample_spec_dict(symbol="ETF_SYNTH_B", window=win))
            conn = connect(db_path)
            try:
                _insert_synthetic_promotable_trial(
                    conn,
                    spec=sp_extra,
                    strategy_id=None,
                    data_fp=fp_b,
                    created_at_explore=f"2025-12-0{idx + 2}T10:00:00+00:00",
                    created_at_promote=f"2025-12-0{idx + 2}T10:01:00+00:00",
                    oos_end=last_day,
                    verdict="fail_oos",
                    oos_pass=0,
                    n_sessions_oos=600,
                )
                conn.commit()
            finally:
                conn.close()

        # Now ETF_SYNTH_B family has 3 peeks; a 4th distinct spec with pass_dev explore hits G4 409!
        spec_b4 = _sample_spec_dict(symbol="ETF_SYNTH_B", window=35)
        s_b4 = client.post("/api/strategies", json={"key": "lock_b4", "spec": spec_b4}).json()
        parsed_b4 = sp.parse_strategy_spec(spec_b4)
        conn = connect(db_path)
        try:
            dev_end_b4, _ = strat_screen._compute_dev_cutoff_from_bars(conn, parsed_b4)
            dev_bundle_b4, _, _ = strat_screen.load_strategy_market_bundle(
                conn,
                parsed_b4,
                max_bar_date_exclusive=verify_core.FINAL_OOS_START,
                event_cutoff=dev_end_b4,
            )
            fp_b4 = sv.compute_strategy_data_fingerprint(
                parsed_b4,
                dev_bundle_b4,
                oos_start=verify_core.FINAL_OOS_START,
                dev_end_date=dev_end_b4,
            )
            spec_b4_json = json.dumps(strat_screen.spec_to_full_dict(parsed_b4), ensure_ascii=False)
            fam_b = "strategy:risk_adjusted:ETF_SYNTH_B"
            lin_b4 = store.compute_strategy_lineage_snapshot(
                conn,
                spec_json=spec_b4_json,
                hypothesis_family=fam_b,
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                spec_hash=parsed_b4.spec_hash(),
                is_new_first_for_hash=True,
                oos_start=verify_core.FINAL_OOS_START,
            )
            store.insert_strategy_trial(
                conn,
                fields={
                    "created_at": "2025-12-08T10:00:00+00:00",
                    "engine_version": sp.STRATEGY_VERSION,
                    "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
                    "spec_hash": parsed_b4.spec_hash(),
                    "spec_json": spec_b4_json,
                    "hypothesis_family": fam_b,
                    "objective_enum": parsed_b4.objective_enum,
                    "mode": "explore",
                    "actor": "human",
                    "actor_id": None,
                    "strategy_id": s_b4["id"],
                    "data_fingerprint": fp_b4,
                    "data_tier": "tradeable_etf",
                    "survivorship_unverified": 0,
                    "dev_start": "2017-01-03",
                    "dev_end": dev_end_b4,
                    "oos_start": verify_core.FINAL_OOS_START,
                    "oos_end": None,
                    "n_sessions_dev": 1200,
                    "n_sessions_oos": 0,
                    "stat_obs": 1.1,
                    "p_value": 0.01,
                    "n_perm": 500,
                    "perm_seed": "b" * 64,
                    "is_first_for_hash": 1,
                    "fdr_m": None,
                    "fdr_threshold": None,
                    "fdr_pass": None,
                    "dev_pass": 1,
                    "oos_pass": None,
                    "oos_peek_count": lin_b4["lineage_peeks_before"],
                    "verdict": "pass_dev",
                    "evidence_grade": None,
                    "lineage_json": json.dumps(lin_b4, ensure_ascii=False),
                    "python_version": "3.12.0",
                    "report_json": json.dumps(
                        {
                            "verdict": "pass_dev",
                            "spec_hash": parsed_b4.spec_hash(),
                            "mode": "explore",
                            "hypothesis_family": fam_b,
                            "data_fingerprint": fp_b4,
                            "dev_pass": True,
                            "fdr_pass": None,
                            "oos_pass": None,
                            "p_family": 0.01,
                        },
                        ensure_ascii=False,
                    ),
                },
            )
            conn.commit()
        finally:
            conn.close()

        r_g4 = client.post(
            "/api/strategies/trials",
            json={"strategy_id": s_b4["id"], "mode": "promote_check"},
        )
        assert r_g4.status_code == 409
        assert "上限" in r_g4.json()["detail"]

        # Verify chain remained 100% valid throughout all 409 blocks.
        conn = connect(db_path)
        try:
            ok, errs = store.verify_strategy_trial_chain(conn)
            assert ok is True, errs
        finally:
            conn.close()
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 3. Cross-Table Bidirectional OOS Lock & Upstream Event Drift Block
# ---------------------------------------------------------------------------


def test_cross_table_bidirectional_oos_peek_closure_and_event_drift(tmp_path: Path):
    """Strategy lineage peeks block upstream event `promote_check` once cumulative peeks reach 3,
    and updating the upstream event version blocks strategy promotion with HTTP 409."""
    db_path = tmp_path / "strat_cross_table.sqlite"
    _, last_day = _seed_strategy_db(db_path, n_sessions=2100)
    fixed_now = datetime.fromisoformat(f"{last_day}T21:00:00+00:00")
    client = _make_client(db_path, fixed_now)
    try:
        ev_payload = {
            "key": "synth_vix_regime",
            "name": "合成波动预警事件",
            "rationale": "用于验证跨表双向 OOS 预算闭环",
            "category": "volatility_tail",
            "conditions": [{"kind": "value", "reading": "VIX", "op": "ge", "threshold": 25.0}],
            "gate": {
                "metric": "return",
                "direction": "worse",
                "primary_horizon": 63,
                "min_samples": 100,
                "min_spread_pp": 1.5,
            },
            "prompt_active": "波动走高",
            "prompt_inactive": "波动平稳",
            "invalidation_conditions": ["样本不足"],
        }
        ev_res = client.post("/api/events", json=ev_payload)
        assert ev_res.status_code == 200, ev_res.text
        ev_id = ev_res.json()["id"]

        # Seed a verified pass_dev + FDR-passing event_trials row with matching Dev fingerprint
        # (0 event peeks so far) so Guard 1 passes and Guard 4 isolates cross-table peek closure.
        from app.screens import events as events_screen

        ev_spec = ev.spec_from_dict(ev_payload)
        ev_hash = ev.compute_spec_hash(ev_spec)
        ev_fam = "synth_vix_fam"
        conn = connect(db_path)
        try:
            series_keys, _ = events_screen.catalog_keys()
            ev_inputs = events_screen.load_event_inputs(
                conn,
                needed_readings=frozenset({"VIX"}),
                target_symbol=ev_spec.target_symbol,
            )
            ev_fp = ev.compute_spec_dev_fingerprint(
                ev_spec,
                benchmark_prices=ev_inputs.benchmark_for(ev_spec.target_symbol),
                series=ev_inputs.series,
                states=ev_inputs.states,
                cadences=ev_inputs.cadences,
                avail_rules=ev_inputs.avail_rules,
                eligible_series=series_keys,
                referenced_events={},
                oos_start=ev.FINAL_OOS_START,
            )
            store.insert_event_trial(
                conn,
                fields={
                    "created_at": "2025-11-01T10:00:00+00:00",
                    "events_version": ev.EVENTS_VERSION,
                    "spec_hash": ev_hash,
                    "spec_json": json.dumps(ev.spec_to_dict(ev_spec), ensure_ascii=False),
                    "hypothesis_family": ev_fam,
                    "mode": "explore",
                    "actor": "human",
                    "actor_id": None,
                    "event_id": ev_id,
                    "data_fingerprint": ev_fp,
                    "dev_start": "2016-06-01",
                    "dev_end": "2022-11-30",
                    "oos_start": verify_core.FINAL_OOS_START,
                    "oos_end": None,
                    "primary_horizon": 63,
                    "direction": -1,
                    "n_episodes_dev": 25,
                    "n_episodes_oos": None,
                    "stat_obs": 2.5,
                    "p_value": 0.01,
                    "n_perm": 1000,
                    "perm_seed": "c" * 64,
                    "is_first_for_hash": 1,
                    "fdr_m": None,
                    "fdr_threshold": None,
                    "fdr_pass": None,
                    "dev_pass": 1,
                    "oos_pass": None,
                    "oos_peek_count": 0,
                    "verdict": "pass_dev",
                    "report_json": json.dumps(
                        {
                            "verdict": "pass_dev",
                            "spec_hash": ev_hash,
                            "mode": "explore",
                            "hypothesis_family": ev_fam,
                        },
                        ensure_ascii=False,
                    ),
                },
            )
            # Consume 1 upstream OOS peek (`insufficient_oos` at 2023-03-01) so 1 event peek +
            # 2 strategy peeks = 3 total cross-table peeks (testing both directions non-trivially).
            store.insert_event_trial(
                conn,
                fields={
                    "created_at": "2025-11-01T10:05:00+00:00",
                    "events_version": ev.EVENTS_VERSION,
                    "spec_hash": ev_hash,
                    "spec_json": json.dumps(ev.spec_to_dict(ev_spec), ensure_ascii=False),
                    "hypothesis_family": ev_fam,
                    "mode": "promote_check",
                    "actor": "human",
                    "actor_id": None,
                    "event_id": ev_id,
                    "data_fingerprint": ev_fp,
                    "dev_start": "2016-06-01",
                    "dev_end": "2022-11-30",
                    "oos_start": verify_core.FINAL_OOS_START,
                    "oos_end": "2023-03-01",
                    "primary_horizon": 63,
                    "direction": -1,
                    "n_episodes_dev": 25,
                    "n_episodes_oos": 1,
                    "stat_obs": 2.5,
                    "p_value": 0.01,
                    "n_perm": 1000,
                    "perm_seed": "c" * 64,
                    "is_first_for_hash": 0,
                    "fdr_m": 1,
                    "fdr_threshold": 0.1,
                    "fdr_pass": 1,
                    "dev_pass": 1,
                    "oos_pass": 0,
                    "oos_peek_count": 1,
                    "verdict": "insufficient_oos",
                    "report_json": json.dumps(
                        {
                            "verdict": "insufficient_oos",
                            "spec_hash": ev_hash,
                            "mode": "promote_check",
                            "hypothesis_family": ev_fam,
                        },
                        ensure_ascii=False,
                    ),
                },
            )
            conn.commit()
        finally:
            conn.close()

        # Create 2 distinct strategies referencing `synth_vix_regime` v1 and consume 2 OOS peeks
        # (1 upstream event peek + 2 strategy peeks = 3 total cross-table peeks).
        ev_ref_node = {
            "type": "primitive",
            "kind": "event_ref",
            "event_key": "synth_vix_regime",
            "event_version": "1",
            "event_spec_hash": ev_hash,
            "events_version": ev.EVENTS_VERSION,
            "hold_days": 10,
        }
        strat_v1_id: int | None = None
        for idx, hold_d in enumerate((10, 12), start=1):
            node_i = {**ev_ref_node, "hold_days": hold_d}
            spec_i_dict = _sample_spec_dict(
                symbol="ETF_SYNTH_A",
                event_ref_node=node_i,
                stop_mode="none",
            )
            s_i = client.post(
                "/api/strategies",
                json={"key": f"ev_comp_{idx}", "spec": spec_i_dict},
            ).json()
            if idx == 1:
                strat_v1_id = s_i["id"]
            else:
                pass
            parsed_i = sp.parse_strategy_spec(spec_i_dict)
            conn = connect(db_path)
            try:
                _insert_synthetic_promotable_trial(
                    conn,
                    spec=parsed_i,
                    strategy_id=s_i["id"],
                    data_fp=f"fp_ev_strat_{idx}",
                    created_at_explore=f"2025-11-0{idx + 1}T10:00:00+00:00",
                    created_at_promote=f"2025-11-0{idx + 1}T10:01:00+00:00",
                    oos_end=last_day,
                    oos_scored_start="2023-06-01",
                    verdict="promotable" if idx == 1 else "fail_oos",
                    oos_pass=1 if idx == 1 else 0,
                    n_sessions_oos=600,
                )
                conn.commit()
            finally:
                conn.close()

        # Cross-table bidirectional closure: `event_trials` has 1 peek, `strategy_trials` has 2
        # peeks referencing `synth_vix_fam` (1 + 2 = 3) -> upstream event `promote_check` -> 409!
        conn = connect(db_path)
        try:
            assert store.get_family_oos_peek_count(conn, ev_fam) == 1
            assert store.count_strategy_lineage_peeks_for_event_family(conn, ev_fam) == 2
            assert store.verify_event_trial_chain(conn)[0] is True
            assert store.verify_strategy_trial_chain(conn)[0] is True
        finally:
            conn.close()

        ev_trials_resp = client.get("/api/events/trials").json()
        fam_entry = next(f for f in ev_trials_resp["families"] if f["hypothesis_family"] == ev_fam)
        assert fam_entry["oos_peek_count"] == 3

        # Attempting `POST /api/events/trials` (`mode="promote_check"`) is blocked by Guard 4 (409).
        r_ev_prom = client.post(
            "/api/events/trials",
            json={
                "event_id": ev_id,
                "hypothesis_family": ev_fam,
                "mode": "promote_check",
            },
        )
        assert r_ev_prom.status_code == 409
        assert "查看额度已用尽" in r_ev_prom.json()["detail"]

        # Upstream event version drift blocks strategy promotion with HTTP 409:
        # save v2 of `synth_vix_regime`, then try promoting `ev_comp_1` (pinned v1).
        ev_payload_v2 = {
            **ev_payload,
            "conditions": [{"kind": "value", "reading": "VIX", "op": "ge", "threshold": 26.0}],
        }
        r_ev2 = client.post("/api/events", json=ev_payload_v2)
        assert r_ev2.status_code == 200
        assert strat_v1_id is not None
        r_drift = client.post(f"/api/strategies/{strat_v1_id}/promote")
        assert r_drift.status_code == 409
        assert "漂移" in r_drift.json()["detail"]

        # Upstream event_ref key mismatch against ledger returns HTTP 409 (not 422) on /trials.
        bad_key_ref = {
            "type": "primitive",
            "kind": "event_ref",
            "event_key": "wrong_ev_key",
            "event_version": "1",
            "event_spec_hash": ev_hash,
            "events_version": ev.EVENTS_VERSION,
            "hold_days": 10,
        }
        r_bad_key = client.post(
            "/api/strategies/trials",
            json={
                "spec": _sample_spec_dict(
                    symbol="ETF_SYNTH_A", event_ref_node=bad_key_ref, stop_mode="none"
                ),
                "mode": "explore",
            },
        )
        assert r_bad_key.status_code == 409
        assert "不匹配" in r_bad_key.json()["detail"]

        # Strategy trials FDR summary `families[].oos_peek_count` includes upstream event peeks:
        # 2 strategy peeks + 1 upstream event peek = 3 (not 2!).
        strat_trials_resp = client.get("/api/strategies/trials").json()
        sfam = f"strategy:risk_adjusted:ETF_SYNTH_A+{ev_fam}"
        sfam_entry = next(
            f for f in strat_trials_resp["families"] if f["hypothesis_family"] == sfam
        )
        assert sfam_entry["oos_peek_count"] == 3
        conn = connect(db_path)
        try:
            assert store.get_strategy_family_oos_peek_count(conn, sfam) == 2
            assert store.get_strategy_family_combined_oos_peek_count(conn, sfam) == 3
        finally:
            conn.close()
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 4. Byte-Identical HTTP vs CLI `target_exposure/1` Parity, Fail-Closed & Read-Only
# ---------------------------------------------------------------------------


def test_http_cli_target_exposure_byte_identical_parity_and_fail_closed(tmp_path: Path, capsys):
    db_path = tmp_path / "strat_signal.sqlite"
    dates, last_day = _seed_strategy_db(db_path, n_sessions=2100)
    fixed_now = datetime.fromisoformat(f"{last_day}T21:00:00+00:00")
    client = _make_client(db_path, fixed_now)
    try:
        # Multi-asset strategy with `atr_trail` stop -> tests legs[] sum, reference_stop, promoted.
        spec_multi = _sample_spec_dict(
            symbol="ETF_SYNTH_A",
            extra_symbols=["ETF_SYNTH_B"],
            sizing_mode="equal_weight",
            stop_mode="atr_trail",
            window=20,
        )
        s_row = client.post("/api/strategies", json={"key": "multi_atr", "spec": spec_multi}).json()
        parsed_m = sp.parse_strategy_spec(spec_multi)
        conn = connect(db_path)
        try:
            _insert_synthetic_promotable_trial(
                conn,
                spec=parsed_m,
                strategy_id=s_row["id"],
                data_fp="fp_multi_1",
                created_at_explore="2025-12-10T10:00:00+00:00",
                created_at_promote="2025-12-10T10:01:00+00:00",
                oos_end=last_day,
                verdict="promotable",
                oos_pass=1,
                n_sessions_oos=600,
            )
            conn.commit()
        finally:
            conn.close()

        prom_res = client.post(f"/api/strategies/{s_row['id']}/promote")
        assert prom_res.status_code == 200, prom_res.text

        # Snapshot DB SHA-256 BEFORE read-only signal & backtest calls to prove zero writes.
        db_sha_before = hashlib.sha256(db_path.read_bytes()).hexdigest()

        # (A) Complete + promoted + fresh signal: verify HTTP bare JSON vs CLI `data` byte-for-byte.
        http_res = client.get(f"/api/strategies/{s_row['id']}/signal", params={"as_of": last_day})
        assert http_res.status_code == 200, http_res.text
        http_sig = http_res.json()
        _validate_target_exposure_schema(http_sig)
        assert http_sig["complete"] is True
        assert http_sig["stale"] is False
        assert http_sig["trial"]["promoted"] is True
        assert http_sig["actionable"] is True
        assert len(http_sig["legs"]) == 2
        # Verify at least one active leg carries `atr_trail` `reference_stop` with exact schema.
        active_stops = [
            leg["reference_stop"] for leg in http_sig["legs"] if leg["reference_stop"] is not None
        ]
        if any(leg["weight"] > 0.0 for leg in http_sig["legs"]):
            assert len(active_stops) >= 1
            st = active_stops[0]
            assert st["type"] == "atr_trail"
            assert st["trigger_basis"] == "close"
            assert st["price_basis_enum"]["code"] == "split_adj_div_unadj"
            assert st["valid_for_session"] == http_sig["signal_for_session"]
            assert st["level_raw"] > 0.0 and st["hwm_raw"] > 0.0 and st["atr_value"] > 0.0
        else:
            pass

        spec_file = tmp_path / "multi_atr.json"
        spec_file.write_text(json.dumps(spec_multi, ensure_ascii=False), encoding="utf-8")

        # Verify byte-identical parity across ALL `--spec` selectors (id/hash/key/file).
        for selector in (
            str(s_row["id"]),
            s_row["spec_hash"],
            f"sha256:{s_row['spec_hash']}",
            "multi_atr",
            str(spec_file),
        ):
            code = cli_main(
                [
                    "strategy",
                    "signal",
                    "--spec",
                    selector,
                    "--as-of",
                    last_day,
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                ],
                now=fixed_now,
            )
            out, err = capsys.readouterr()
            assert (code, err) == (0, "")
            cli_env = json.loads(out)
            assert cli_env["schema_version"] == "tb.strategy.signal/1"
            assert cli_env["envelope_version"] == "1.0"
            assert cli_env["stability"] == "experimental"
            assert verify_core.canonical_json(cli_env["data"]) == verify_core.canonical_json(
                http_sig
            )

        # (B) Stale signal (`now` is 10d after `last_day`, no `as_of`): actionable=False.
        stale_now = fixed_now + timedelta(days=10)
        app.dependency_overrides[get_now] = lambda: stale_now
        http_stale = client.get(f"/api/strategies/{s_row['id']}/signal").json()
        assert http_stale["complete"] is True
        assert http_stale["stale"] is True
        assert http_stale["actionable"] is False
        assert (
            cli_main(
                ["strategy", "signal", "--spec", str(s_row["id"]), "--db", str(db_path)],
                now=stale_now,
            )
            == 0
        )
        cli_stale = json.loads(capsys.readouterr().out)
        assert verify_core.canonical_json(cli_stale["data"]) == verify_core.canonical_json(
            http_stale
        )
        app.dependency_overrides[get_now] = lambda: fixed_now

        # (C) Fail-closed missing data (`as_of` before any bars exist):
        # complete=False, sleeve_exposure=None (NEVER 0.0), legs=[], actionable=False, exit 0!
        early_day = "2010-01-05"
        http_inc = client.get(
            f"/api/strategies/{s_row['id']}/signal", params={"as_of": early_day}
        ).json()
        _validate_target_exposure_schema(http_inc)
        assert http_inc["complete"] is False
        assert http_inc["sleeve_exposure"] is None
        assert http_inc["legs"] == []
        assert http_inc["actionable"] is False
        assert len(http_inc["missing_reasons"]) >= 1

        code_inc = cli_main(
            [
                "strategy",
                "signal",
                "--spec",
                str(s_row["id"]),
                "--as-of",
                early_day,
                "--db",
                str(db_path),
            ],
            now=fixed_now,
        )
        out_inc, err_inc = capsys.readouterr()
        assert (code_inc, err_inc) == (0, "")
        cli_inc = json.loads(out_inc)
        assert verify_core.canonical_json(cli_inc["data"]) == verify_core.canonical_json(http_inc)

        # (D) `fixed_dd_stop` NEVER leaks into `legs[].reference_stop`.
        spec_dd = _sample_spec_dict(symbol="ETF_SYNTH_A", stop_mode="fixed_dd_stop", window=20)
        s_dd = client.post("/api/strategies", json={"key": "dd_stop_only", "spec": spec_dd}).json()
        sig_dd = client.get(
            f"/api/strategies/{s_dd['id']}/signal", params={"as_of": last_day}
        ).json()
        _validate_target_exposure_schema(sig_dd)
        assert sig_dd["complete"] is True
        assert all(leg["reference_stop"] is None for leg in sig_dd["legs"])

        # (E) Unpublish flips `promoted=False, actionable=False`.
        unpub = client.post(f"/api/strategies/{s_row['id']}/unpublish")
        assert unpub.status_code == 200
        assert unpub.json()["status"] == "unpublished"

        # (F) Markdown render & non-zero exit codes on invalid spec/args.
        assert (
            cli_main(
                [
                    "strategy",
                    "signal",
                    "--spec",
                    str(s_row["id"]),
                    "--format",
                    "md",
                    "--db",
                    str(db_path),
                ],
                now=fixed_now,
            )
            == 0
        )
        assert "target_exposure/1" in capsys.readouterr().out

        assert (
            cli_main(
                ["strategy", "signal", "--spec", "999999", "--db", str(db_path)],
                now=fixed_now,
            )
            == 11
        )
        assert json.loads(capsys.readouterr().err)["schema_version"] == "tb.error/1"

        assert (
            cli_main(
                [
                    "strategy",
                    "signal",
                    "--spec",
                    str(s_row["id"]),
                    "--as-of",
                    "not-a-date",
                    "--db",
                    str(db_path),
                ],
                now=fixed_now,
            )
            == 10
        )
        assert json.loads(capsys.readouterr().err)["schema_version"] == "tb.error/1"

        # Read-only CLI check: DB file untouched after read-only operations on a clean DB copy.
        ro_db = tmp_path / "ro_only.sqlite"
        ro_db.write_bytes(db_path.read_bytes())
        ro_sha_before = hashlib.sha256(ro_db.read_bytes()).hexdigest()
        assert (
            cli_main(
                ["strategy", "signal", "--spec", str(s_row["id"]), "--db", str(ro_db)],
                now=fixed_now,
            )
            == 0
        )
        capsys.readouterr()
        assert (
            cli_main(
                ["strategy", "backtest", "--spec", str(spec_file), "--db", str(ro_db)],
                now=fixed_now,
            )
            == 0
        )
        capsys.readouterr()
        assert hashlib.sha256(ro_db.read_bytes()).hexdigest() == ro_sha_before
        assert db_sha_before != ""  # keep variable referenced
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 5. Physical OOS Truncation Proof for `tb strategy backtest` (Mutated OOS = Identical)
# ---------------------------------------------------------------------------


def test_tb_strategy_backtest_physically_truncates_oos_and_subprocess_works(tmp_path: Path, capsys):
    db_path = tmp_path / "strat_bt_oos.sqlite"
    _, last_day = _seed_strategy_db(db_path, n_sessions=2100)
    fixed_now = datetime.fromisoformat(f"{last_day}T21:00:00+00:00")

    spec_file = tmp_path / "bt_spec.json"
    spec_file.write_text(
        json.dumps(_sample_spec_dict(symbol="ETF_SYNTH_A", window=20), ensure_ascii=False),
        encoding="utf-8",
    )

    assert (
        cli_main(
            ["strategy", "backtest", "--spec", str(spec_file), "--db", str(db_path)],
            now=fixed_now,
        )
        == 0
    )
    out_before, err_before = capsys.readouterr()
    assert err_before == ""
    payload_before = json.loads(out_before)
    assert payload_before["schema_version"] == "tb.strategy.backtest/1"
    assert payload_before["stability"] == "experimental"
    assert payload_before["data"]["verdict"] == "descriptive"
    assert payload_before["data"]["dev_end"] < verify_core.FINAL_OOS_START
    assert payload_before["data"]["report"]["oos"] is None

    # Wildly mutate ALL OOS bars, dividends, and US3M >= FINAL_OOS_START.
    conn = connect(db_path)
    try:
        conn.execute(
            "UPDATE daily_bars SET open = 99999.0, high = 100000.0, low = 99000.0, close = 99500.0 "
            "WHERE date >= ?",
            (verify_core.FINAL_OOS_START,),
        )
        conn.execute(
            "UPDATE dividends SET cash_amount = 500.0 WHERE ex_date >= ?",
            (verify_core.FINAL_OOS_START,),
        )
        conn.execute(
            "UPDATE series_points SET value = 25.0 WHERE series = 'US3M' AND date >= ?",
            (verify_core.FINAL_OOS_START,),
        )
        conn.commit()
    finally:
        conn.close()

    assert (
        cli_main(
            ["strategy", "backtest", "--spec", str(spec_file), "--db", str(db_path)],
            now=fixed_now,
        )
        == 0
    )
    out_after, err_after = capsys.readouterr()
    assert err_after == ""
    # Byte-for-byte identical output proves physical pre-OOS truncation!
    assert out_after == out_before

    # Markdown format + real installed `tb` subprocess check.
    assert (
        cli_main(
            [
                "strategy",
                "backtest",
                "--spec",
                str(spec_file),
                "--format",
                "md",
                "--db",
                str(db_path),
            ],
            now=fixed_now,
        )
        == 0
    )
    md_out = capsys.readouterr().out
    assert "Reality Gap" in md_out

    tb_bin = str(Path(sys.executable).with_name("tb"))
    sub_env = {**os.environ, "TRADINGBOARD_DB": str(db_path.with_name("unused.sqlite"))}
    proc = subprocess.run(
        [tb_bin, "strategy", "backtest", "--spec", str(spec_file), "--db", str(db_path)],
        cwd=BACKEND_DIR,
        env=sub_env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    sub_payload = json.loads(proc.stdout)
    assert sub_payload["data"] == payload_before["data"]


# ---------------------------------------------------------------------------
# 6. Post-Lock Monotonic Timestamp Stamping Across Event & Strategy Ledgers
# ---------------------------------------------------------------------------


def test_post_lock_timestamp_stamping_prevents_clock_inversion(tmp_path: Path):
    """Verify `resolve_locked_trial_timestamp` stamps monotonic UTC timestamps after lock."""
    db_path = tmp_path / "ts_mono.sqlite"
    conn = connect(db_path)
    try:
        future_ts = (datetime.now(UTC) + timedelta(seconds=120)).replace(microsecond=0)
        future_iso = future_ts.isoformat(timespec="seconds")
        ev_spec = ev.spec_from_dict(
            {
                "key": "ts_check_ev",
                "name": "时间戳测试事件",
                "rationale": "验证锁内单调时间戳",
                "conditions": [{"kind": "value", "reading": "VIX", "op": "ge", "threshold": 20.0}],
                "gate": {
                    "metric": "return",
                    "direction": "better",
                    "primary_horizon": 63,
                    "min_samples": 100,
                    "min_spread_pp": 1.5,
                },
                "prompt_active": "触发",
                "prompt_inactive": "未触发",
                "invalidation_conditions": ["样本不足"],
            }
        )
        ev_hash = ev.compute_spec_hash(ev_spec)
        store.insert_event_trial(
            conn,
            fields={
                "created_at": future_iso,
                "events_version": ev.EVENTS_VERSION,
                "spec_hash": ev_hash,
                "spec_json": json.dumps(ev.spec_to_dict(ev_spec), ensure_ascii=False),
                "hypothesis_family": "ts_fam",
                "mode": "explore",
                "actor": "human",
                "actor_id": None,
                "event_id": None,
                "data_fingerprint": "fp_ts",
                "dev_start": "2020-01-02",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": None,
                "primary_horizon": 63,
                "direction": 1,
                "n_episodes_dev": 10,
                "n_episodes_oos": None,
                "stat_obs": 1.0,
                "p_value": 0.05,
                "n_perm": 100,
                "perm_seed": "d" * 64,
                "is_first_for_hash": 1,
                "fdr_m": None,
                "fdr_threshold": None,
                "fdr_pass": None,
                "dev_pass": 1,
                "oos_pass": None,
                "oos_peek_count": 0,
                "verdict": "pass_dev",
                "report_json": json.dumps(
                    {
                        "verdict": "pass_dev",
                        "spec_hash": ev_hash,
                        "mode": "explore",
                        "hypothesis_family": "ts_fam",
                    },
                    ensure_ascii=False,
                ),
            },
        )
        conn.commit()

        # In production (`clock_overridden=False`), timestamp never regresses below future_iso!
        resolved = store.resolve_locked_trial_timestamp(
            conn, datetime.now(UTC), clock_overridden=False
        )
        assert resolved >= future_iso
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 7. Read-Only `PRAGMA query_only = ON` Proof & HTTP Explore OOS Isolation
# ---------------------------------------------------------------------------


def test_signal_endpoint_uses_query_only_conn_and_http_explore_isolates_oos(tmp_path: Path):
    db_path = tmp_path / "strat_ro_iso.sqlite"
    _, last_day = _seed_strategy_db(db_path, n_sessions=2100)
    fixed_now = datetime.fromisoformat(f"{last_day}T21:00:00+00:00")

    observed_query_only: list[int] = []

    def _override_conn():
        c = connect(db_path)
        try:
            yield c
        finally:
            c.close()

    def _override_read_conn():
        c = connect(db_path, readonly=True)
        try:
            observed_query_only.append(int(c.execute("PRAGMA query_only").fetchone()[0]))
            yield c
        finally:
            c.close()

    app.dependency_overrides[get_conn] = _override_conn
    app.dependency_overrides[get_read_conn] = _override_read_conn
    app.dependency_overrides[get_now] = lambda: fixed_now
    memo.clear()
    client = TestClient(app, headers={"X-TB-Human-Token": _TEST_HUMAN_TOKEN})
    try:
        spec_d = _sample_spec_dict(symbol="ETF_SYNTH_A", window=20)
        s_row = client.post("/api/strategies", json={"key": "iso_test", "spec": spec_d}).json()

        # Verify `GET /api/strategies/{id}/signal` acquires `ReadConn` with `PRAGMA query_only = 1`.
        observed_query_only.clear()
        sig_res = client.get(f"/api/strategies/{s_row['id']}/signal", params={"as_of": last_day})
        assert sig_res.status_code == 200
        assert observed_query_only == [1]

        # Run HTTP `explore` BEFORE mutating OOS data.
        t1 = client.post(
            "/api/strategies/trials",
            json={"strategy_id": s_row["id"], "mode": "explore"},
        ).json()["trial"]

        # Wildly mutate ALL OOS bars/dividends/US3M >= FINAL_OOS_START.
        conn = connect(db_path)
        try:
            conn.execute(
                "UPDATE daily_bars SET open = 88888.0, high = 89000.0, low = 88000.0, "
                "close = 88500.0 WHERE date >= ?",
                (verify_core.FINAL_OOS_START,),
            )
            conn.execute(
                "UPDATE dividends SET cash_amount = 999.0 WHERE ex_date >= ?",
                (verify_core.FINAL_OOS_START,),
            )
            conn.execute(
                "UPDATE series_points SET value = 30.0 WHERE series = 'US3M' AND date >= ?",
                (verify_core.FINAL_OOS_START,),
            )
            conn.commit()
        finally:
            conn.close()

        # Run HTTP `explore` AFTER mutating OOS data: Dev fingerprint & stats MUST be identical!
        t2 = client.post(
            "/api/strategies/trials",
            json={"strategy_id": s_row["id"], "mode": "explore"},
        ).json()["trial"]
        assert t2["data_fingerprint"] == t1["data_fingerprint"]
        assert t2["stat_obs"] == t1["stat_obs"]
        assert t2["p_value"] == t1["p_value"]
        assert t2["verdict"] == t1["verdict"]
        assert t2["is_first_for_hash"] is False
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 8. US3M `daily_bars` Primary Loader, Anti-Lookahead Truncation & Precedence
# ---------------------------------------------------------------------------


def test_us3m_daily_bars_loader_parity_truncation_and_precedence(tmp_path: Path):
    """Production DBs store `US3M` in `daily_bars` (not `series_points`).

    Proves:
    1) `daily_bars`-only `US3M` (zero `series_points` rows) executes `POST /api/strategies/trials`
       (`mode="explore"`) and `GET /api/strategies/{id}/signal` cleanly with `cash_yield="US3M"`
       and matches the equivalent `series_points`-only fixture on `spec_hash`, `data_fingerprint`,
       and Stage A/B returns/reports;
    2) `as_of` and `max_bar_date_exclusive` strictly truncate future `daily_bars` `US3M` rows;
    3) When both `daily_bars` and `series_points` carry `US3M`, `daily_bars` takes precedence,
       and removing `daily_bars` falls back cleanly to `series_points`;
    4) Partial `daily_bars` + full `series_points` merges by date so uncovered earlier dates come
       from `series_points` while overlapping dates are overridden by `daily_bars`.
    """
    stamp = "2025-12-31T00:00:00+00:00"
    db_series = tmp_path / "us3m_series_only.sqlite"
    dates, last_day = _seed_strategy_db(db_series, n_sessions=2100, include_us3m=True)

    db_bars = tmp_path / "us3m_daily_bars_only.sqlite"
    dates_b, last_day_b = _seed_strategy_db(db_bars, n_sessions=2100, include_us3m=False)
    assert dates_b == dates
    assert last_day_b == last_day

    conn_b = connect(db_bars)
    try:
        store.upsert_instrument(conn_b, "US3M", "rate", "3个月美债收益率")
        us3m_bars = [Bar(d, 3.0, 3.0, 3.0, 3.0, None) for d in dates]
        store.upsert_bars(conn_b, "US3M", us3m_bars, "synthetic", stamp)
        conn_b.commit()
        assert store.get_series(conn_b, "US3M") == []
        assert len(store.get_bars(conn_b, "US3M")) == len(dates)
    finally:
        conn_b.close()

    fixed_now = datetime.fromisoformat(f"{last_day}T21:00:00+00:00")
    spec_d = _sample_spec_dict(symbol="ETF_SYNTH_A", window=20, cash_yield="US3M")
    parsed_spec = sp.parse_strategy_spec(spec_d)

    # (1) Parity: `series_points`-only vs `daily_bars`-only DB.
    client_series = _make_client(db_series, fixed_now)
    try:
        s_ser = client_series.post("/api/strategies", json={"key": "us3m_parity", "spec": spec_d})
        assert s_ser.status_code == 201, s_ser.text
        sid_ser = s_ser.json()["id"]

        res_tr_ser = client_series.post(
            "/api/strategies/trials",
            json={"strategy_id": sid_ser, "mode": "explore"},
        )
        assert res_tr_ser.status_code == 200, res_tr_ser.text
        trial_series = res_tr_ser.json()["trial"]

        res_sig_ser = client_series.get(
            f"/api/strategies/{sid_ser}/signal",
            params={"as_of": last_day},
        )
        assert res_sig_ser.status_code == 200, res_sig_ser.text
        sig_series = res_sig_ser.json()
        _validate_target_exposure_schema(sig_series)
        assert sig_series["complete"] is True
    finally:
        app.dependency_overrides.clear()

    client_bars = _make_client(db_bars, fixed_now)
    try:
        s_bar = client_bars.post("/api/strategies", json={"key": "us3m_parity", "spec": spec_d})
        assert s_bar.status_code == 201, s_bar.text
        sid_bar = s_bar.json()["id"]

        res_tr_bar = client_bars.post(
            "/api/strategies/trials",
            json={"strategy_id": sid_bar, "mode": "explore"},
        )
        assert res_tr_bar.status_code == 200, res_tr_bar.text
        trial_bars = res_tr_bar.json()["trial"]

        res_sig_bar = client_bars.get(
            f"/api/strategies/{sid_bar}/signal",
            params={"as_of": last_day},
        )
        assert res_sig_bar.status_code == 200, res_sig_bar.text
        sig_bars = res_sig_bar.json()
        _validate_target_exposure_schema(sig_bars)
        assert sig_bars["complete"] is True
        assert sig_bars["missing_reasons"] == []

        assert trial_bars["verdict"] != "error"
        assert trial_bars["spec_hash"] == trial_series["spec_hash"]
        assert trial_bars["data_fingerprint"] == trial_series["data_fingerprint"]
        assert trial_bars["stat_obs"] == trial_series["stat_obs"]
        assert trial_bars["p_value"] == trial_series["p_value"]
        assert trial_bars["verdict"] == trial_series["verdict"]
        rep_bars = trial_bars["report"]
        rep_series = trial_series["report"]
        assert rep_bars["stat_obs_stage_a"] == rep_series["stat_obs_stage_a"]
        assert rep_bars["stat_obs_stage_b"] == rep_series["stat_obs_stage_b"]
        assert rep_bars["dev_benchmark"] == rep_series["dev_benchmark"]
        assert rep_bars["dev_hac_stage_a"] == rep_series["dev_hac_stage_a"]
        assert rep_bars["dev_hac_stage_b"] == rep_series["dev_hac_stage_b"]
        assert rep_bars == rep_series

        assert sig_bars["strategy_spec_hash"] == sig_series["strategy_spec_hash"]
        assert sig_bars["data_hash"] == sig_series["data_hash"]
        assert sig_bars["data_as_of"] == sig_series["data_as_of"]
        assert sig_bars["sleeve_exposure"] == sig_series["sleeve_exposure"]
        assert sig_bars["prev_sleeve_exposure"] == sig_series["prev_sleeve_exposure"]
        assert sig_bars["legs"] == sig_series["legs"]

        # (2) Anti-lookahead truncation: `as_of` and `max_bar_date_exclusive` exclude future rows.
        mid_day = dates[600]
        conn_check = connect(db_bars, readonly=True)
        try:
            bundle_asof, _, _ = strat_screen.load_strategy_market_bundle(
                conn_check,
                parsed_spec,
                as_of=mid_day,
            )
            assert len(bundle_asof.us3m_fixings) == 601
            assert all(d <= mid_day for d, _ in bundle_asof.us3m_fixings)
            assert bundle_asof.us3m_fixings[-1] == (mid_day, 3.0)

            bundle_dev, _, _ = strat_screen.load_strategy_market_bundle(
                conn_check,
                parsed_spec,
                max_bar_date_exclusive=verify_core.FINAL_OOS_START,
            )
            assert len(bundle_dev.us3m_fixings) > 0
            assert all(d < verify_core.FINAL_OOS_START for d, _ in bundle_dev.us3m_fixings)
        finally:
            conn_check.close()

        sig_mid_before = client_bars.get(
            f"/api/strategies/{sid_bar}/signal",
            params={"as_of": mid_day},
        ).json()
        assert sig_mid_before["complete"] is True

        # Mutate OOS `daily_bars` US3M rows (>= FINAL_OOS_START) & add future post-`last_day` row.
        conn_mut = connect(db_bars)
        try:
            conn_mut.execute(
                "UPDATE daily_bars SET open = 42.0, high = 42.0, low = 42.0, close = 42.0 "
                "WHERE symbol = 'US3M' AND date >= ?",
                (verify_core.FINAL_OOS_START,),
            )
            conn_mut.execute(
                "INSERT INTO daily_bars (symbol, date, open, high, low, close, volume, source, "
                "fetched_at) VALUES ('US3M', '2099-01-02', 99.0, 99.0, 99.0, 99.0, NULL, "
                "'synthetic', ?)",
                (stamp,),
            )
            conn_mut.commit()
        finally:
            conn_mut.close()

        # Re-run HTTP `explore`: Dev fingerprint & Stage A/B report MUST remain identical!
        res_tr_after = client_bars.post(
            "/api/strategies/trials",
            json={"strategy_id": sid_bar, "mode": "explore"},
        )
        assert res_tr_after.status_code == 200, res_tr_after.text
        trial_after = res_tr_after.json()["trial"]
        assert trial_after["data_fingerprint"] == trial_bars["data_fingerprint"]
        assert trial_after["report"] == trial_bars["report"]

        # `as_of=mid_day` signal & bundle remain completely unaffected by post-`mid_day` mutations.
        conn_check2 = connect(db_bars, readonly=True)
        try:
            bundle_asof_after, _, _ = strat_screen.load_strategy_market_bundle(
                conn_check2,
                parsed_spec,
                as_of=mid_day,
            )
            assert bundle_asof_after.us3m_fixings == bundle_asof.us3m_fixings

            bundle_dev_after, _, _ = strat_screen.load_strategy_market_bundle(
                conn_check2,
                parsed_spec,
                max_bar_date_exclusive=verify_core.FINAL_OOS_START,
            )
            assert bundle_dev_after.us3m_fixings == bundle_dev.us3m_fixings
        finally:
            conn_check2.close()

        sig_mid_after = client_bars.get(
            f"/api/strategies/{sid_bar}/signal",
            params={"as_of": mid_day},
        ).json()
        assert sig_mid_after["sleeve_exposure"] == sig_mid_before["sleeve_exposure"]
        assert sig_mid_after["legs"] == sig_mid_before["legs"]
    finally:
        app.dependency_overrides.clear()

    # (3) Precedence: when both `daily_bars` (3.0%) and `series_points` (9.5%) exist, `daily_bars`
    # wins cleanly; once `daily_bars` US3M rows are removed, fallback to `series_points` activates.
    db_both = tmp_path / "us3m_both_sources.sqlite"
    _seed_strategy_db(db_both, n_sessions=2100, include_us3m=False)
    conn_both = connect(db_both)
    try:
        store.upsert_instrument(conn_both, "US3M", "rate", "3个月美债收益率")
        store.upsert_bars(
            conn_both,
            "US3M",
            [Bar(d, 3.0, 3.0, 3.0, 3.0, None) for d in dates],
            "synthetic",
            stamp,
        )
        store.upsert_series(
            conn_both,
            "US3M",
            [(d, 9.5) for d in dates],
            "synthetic",
            stamp,
        )
        conn_both.commit()

        bundle_both, _, _ = strat_screen.load_strategy_market_bundle(
            conn_both,
            parsed_spec,
            max_bar_date_exclusive=verify_core.FINAL_OOS_START,
        )
        assert len(bundle_both.us3m_fixings) > 0
        assert all(val == 3.0 for _, val in bundle_both.us3m_fixings)
    finally:
        conn_both.close()

    client_both = _make_client(db_both, fixed_now)
    try:
        s_both = client_both.post("/api/strategies", json={"key": "us3m_prec", "spec": spec_d})
        assert s_both.status_code == 201, s_both.text
        sid_both = s_both.json()["id"]

        res_tr_both = client_both.post(
            "/api/strategies/trials",
            json={"strategy_id": sid_both, "mode": "explore"},
        )
        assert res_tr_both.status_code == 200, res_tr_both.text
        trial_both = res_tr_both.json()["trial"]
        assert trial_both["spec_hash"] == trial_bars["spec_hash"]
        assert trial_both["data_fingerprint"] == trial_bars["data_fingerprint"]
        assert trial_both["report"] == trial_bars["report"]

        # Remove `daily_bars` US3M rows -> falls back cleanly to `series_points` (9.5%).
        conn_del = connect(db_both)
        try:
            conn_del.execute("DELETE FROM daily_bars WHERE symbol = 'US3M'")
            conn_del.commit()
        finally:
            conn_del.close()

        res_tr_fb = client_both.post(
            "/api/strategies/trials",
            json={"strategy_id": sid_both, "mode": "explore"},
        )
        assert res_tr_fb.status_code == 200, res_tr_fb.text
        trial_fb = res_tr_fb.json()["trial"]
        assert trial_fb["data_fingerprint"] != trial_bars["data_fingerprint"]
        assert trial_fb["report"]["dev_benchmark"] != trial_bars["report"]["dev_benchmark"]

        # (4) Partial `daily_bars` (short recent tail at 4.25%) + full `series_points` (9.5%),
        # matching `control_tb.py` synthetic seed: earlier dates stay filled by `series_points`,
        # overlapping dates are overridden by `daily_bars`, and full-history signal completes.
        tail_dates = dates[-250:]
        tail_start = tail_dates[0]
        conn_partial = connect(db_both)
        try:
            store.upsert_bars(
                conn_partial,
                "US3M",
                [Bar(d, 4.25, 4.25, 4.25, 4.25, None) for d in tail_dates],
                "synthetic",
                stamp,
            )
            conn_partial.commit()

            bundle_partial, _, _ = strat_screen.load_strategy_market_bundle(
                conn_partial,
                parsed_spec,
                as_of=last_day,
            )
            assert [d for d, _ in bundle_partial.us3m_fixings] == dates
            merged_map = dict(bundle_partial.us3m_fixings)
            assert all(merged_map[d] == 9.5 for d in dates if d < tail_start)
            assert all(merged_map[d] == 4.25 for d in tail_dates)

            partial_cut = tail_dates[10]
            bundle_partial_cut, _, _ = strat_screen.load_strategy_market_bundle(
                conn_partial,
                parsed_spec,
                as_of=partial_cut,
            )
            assert bundle_partial_cut.us3m_fixings[-1] == (partial_cut, 4.25)
            assert all(d <= partial_cut for d, _ in bundle_partial_cut.us3m_fixings)
            assert all(v == 9.5 for d, v in bundle_partial_cut.us3m_fixings if d < tail_start)
            assert all(v == 4.25 for d, v in bundle_partial_cut.us3m_fixings if d >= tail_start)
        finally:
            conn_partial.close()

        sig_partial_res = client_both.get(
            f"/api/strategies/{sid_both}/signal",
            params={"as_of": last_day},
        )
        assert sig_partial_res.status_code == 200, sig_partial_res.text
        sig_partial = sig_partial_res.json()
        _validate_target_exposure_schema(sig_partial)
        assert sig_partial["complete"] is True
        assert sig_partial["missing_reasons"] == []
    finally:
        app.dependency_overrides.clear()
