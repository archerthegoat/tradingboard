"""Wave B1 unit & integration tests: Strategy Tearsheet, Multi-Strategy Comparator,
Stateless Preview Backtest, `?summary=true`, Chain Fast-Path, Joint-Param MC,
Rolling Ledoit-Wolf Cov, MC Terminal Histograms, and Dual-Transport CLI.

100% synthetic offline fixtures (zero network, zero touches to production DB).
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db, deps
from app.cli import _parser, ops_cmd
from app.cli import main as cli_main
from app.cli.errors import EXIT_OK, EXIT_QUANT_GATE_BLOCKED
from app.cli.transport import ApiClient, resolve_runtime
from app.data import store
from app.domain import strategy_spec as sp
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from app.screens import strategies as strategies_screen

NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


def _trading_days(start: str, end: str) -> list[str]:
    cur = date.fromisoformat(start)
    stop = date.fromisoformat(end)
    out: list[str] = []
    while cur <= stop:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _build_synthetic_bars(
    days: list[str],
    *,
    drift: float,
    amp: float,
    phase: float,
    base_price: float = 100.0,
) -> list[Bar]:
    bars: list[Bar] = []
    price = base_price
    for i, d in enumerate(days):
        # Embed deterministic 2020 and 2022 bear dips so drawdowns, stops & crises are rich.
        if "2020-02-20" <= d <= "2020-03-25":
            ret = -0.012 + 0.002 * math.sin(i + phase)
        elif "2022-01-10" <= d <= "2022-06-15":
            ret = -0.0035 + 0.004 * math.sin(0.35 * i + phase)
        else:
            ret = drift + amp * math.sin(0.18 * i + phase) + 0.004 * math.cos(0.07 * i + phase)
        open_p = price * (1.0 + 0.25 * ret)
        close_p = max(1.0, price * (1.0 + ret))
        hi_p = max(open_p, close_p) * 1.007
        lo_p = min(open_p, close_p) * 0.993
        bars.append(Bar(d, open_p, hi_p, lo_p, close_p, 2_000_000.0))
        price = close_p
    return bars


def _spec_single(
    symbol: str = "SPY",
    window: int = 50,
    *,
    name: str = "Synth Trend",
    stops_mode: str = "none",
) -> dict[str, Any]:
    stops_obj: dict[str, Any]
    if stops_mode == "atr_trail":
        stops_obj = {
            "mode": "atr_trail",
            "atr_window": 14,
            "k_atr": 2.5,
            "reentry_policy": "signal_on_after_cooldown",
        }
    else:
        stops_obj = {"mode": "none", "reentry_policy": "signal_on_after_cooldown"}
    return {
        "schema_version": "strategy/1",
        "name": name,
        "description": "Synthetic test strategy",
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
        "sizing": {"mode": "single_asset"},
        "stops": stops_obj,
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "commission_bps": 2.0,
            "spread_bps": 2.0,
            "slippage_bps": 2.0,
        },
    }


def _spec_multi(symbols: list[str], window: int = 60, name: str = "Synth Multi") -> dict[str, Any]:
    return {
        "schema_version": "strategy/1",
        "name": name,
        "description": "Synthetic multi-asset strategy",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "total_return",
        "universe": {"symbols": symbols},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": symbols[0],
                "window": window,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "sizing": {"mode": "equal_weight"},
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "commission_bps": 2.0,
            "spread_bps": 2.0,
            "slippage_bps": 2.0,
        },
    }


def _seed_promoted_trial_and_promote(
    conn: sqlite3.Connection, strategy_id: int, *, hour_offset: int = 0
) -> None:
    """Insert a chain-valid explore + promote_check pair & promote strategy for OOS tests."""
    row = store.get_strategy(conn, strategy_id)
    assert row is not None
    spec_json = str(row["definition_json"])
    spec_hash = str(row["spec_hash"])
    parsed = sp.parse_strategy_spec_json(spec_json)
    fam = store._derive_expected_family_from_resolved_refs(parsed, [])
    data_fp = "a" * 64
    base_dt = datetime(2026, 11, 1, 10, 0, tzinfo=UTC) + timedelta(hours=hour_offset * 2)
    ts_exp = base_dt.isoformat(timespec="seconds")
    ts_prom = (base_dt + timedelta(hours=1)).isoformat(timespec="seconds")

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
        "verdict": "pass_dev",
        "spec_hash": spec_hash,
        "mode": "explore",
        "hypothesis_family": fam,
        "data_fingerprint": data_fp,
        "evidence_grade": None,
        "oos_end": None,
        "dev_pass": True,
        "fdr_pass": None,
        "oos_pass": None,
        "p_family": 0.005,
        "oos": None,
    }
    store.insert_strategy_trial(
        conn,
        fields={
            "created_at": ts_exp,
            "engine_version": sp.engine_version_for_spec(parsed),
            "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
            "spec_hash": spec_hash,
            "spec_json": spec_json,
            "hypothesis_family": fam,
            "objective_enum": parsed.objective_enum,
            "mode": "explore",
            "actor": "human",
            "actor_id": "test-promoter",
            "strategy_id": strategy_id,
            "data_fingerprint": data_fp,
            "data_tier": "tradeable_etf",
            "survivorship_unverified": 0,
            "dev_start": "2018-06-01",
            "dev_end": "2022-11-01",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": None,
            "n_sessions_dev": 900,
            "n_sessions_oos": 0,
            "stat_obs": 1.25,
            "p_value": 0.005,
            "n_perm": 500,
            "perm_seed": "b" * 64,
            "is_first_for_hash": 0 if already_first else 1,
            "fdr_m": None,
            "fdr_threshold": None,
            "fdr_pass": None,
            "dev_pass": 1,
            "oos_pass": None,
            "oos_peek_count": lin_exp["lineage_peeks_before"],
            "verdict": "pass_dev",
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
        oos_scored_start=verify_core.FINAL_OOS_START,
    )
    prom_rep = {
        "verdict": "promotable",
        "spec_hash": spec_hash,
        "mode": "promote_check",
        "hypothesis_family": fam,
        "data_fingerprint": data_fp,
        "evidence_grade": "dev_significant_oos_consistent",
        "oos_end": "2025-06-30",
        "dev_pass": True,
        "fdr_pass": True,
        "oos_pass": True,
        "p_family": 0.005,
        "oos": {
            "status": "pass",
            "oos_scored_start": verify_core.FINAL_OOS_START,
            "oos_end": "2025-06-30",
            "n_sessions": 600,
        },
        "heavy_blob": ["x" * 200 for _ in range(10)],
    }
    store.insert_strategy_trial(
        conn,
        fields={
            "created_at": ts_prom,
            "engine_version": sp.engine_version_for_spec(parsed),
            "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
            "spec_hash": spec_hash,
            "spec_json": spec_json,
            "hypothesis_family": fam,
            "objective_enum": parsed.objective_enum,
            "mode": "promote_check",
            "actor": "human",
            "actor_id": "test-promoter",
            "strategy_id": strategy_id,
            "data_fingerprint": data_fp,
            "data_tier": "tradeable_etf",
            "survivorship_unverified": 0,
            "dev_start": "2018-06-01",
            "dev_end": "2022-11-01",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": "2025-06-30",
            "n_sessions_dev": 900,
            "n_sessions_oos": 600,
            "stat_obs": 1.25,
            "p_value": 0.005,
            "n_perm": 500,
            "perm_seed": "b" * 64,
            "is_first_for_hash": 0,
            "fdr_m": fdr_table.m_families,
            "fdr_threshold": spec_fdr.within_family_threshold,
            "fdr_pass": 1,
            "dev_pass": 1,
            "oos_pass": 1,
            "oos_peek_count": lin_prom["lineage_peeks_before"] + 1,
            "verdict": "promotable",
            "evidence_grade": "dev_significant_oos_consistent",
            "lineage_json": json.dumps(lin_prom, ensure_ascii=False),
            "python_version": "3.12.0",
            "report_json": json.dumps(prom_rep, ensure_ascii=False),
        },
    )
    store.update_strategy_report(
        conn,
        strategy_id,
        json.dumps({"verdict": "promotable", "heavy": list(range(500))}),
        ts_prom,
        status="promoted",
    )
    store.bump_generation(conn)
    conn.commit()


@pytest.fixture
def b1_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "v5_b1.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    monkeypatch.delenv("TRADINGBOARD_API_URL", raising=False)
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    db.reset_init_cache()
    memo.clear()
    strategies_screen.clear_strategy_dev_cache()

    days = _trading_days("2018-01-02", "2025-06-30")
    stamp = NOW.isoformat(timespec="seconds")
    conn = db.connect(db_path)
    try:
        specs_cfg = [
            ("SPY", 0.00045, 0.008, 0.0, 260.0),
            ("QQQ", 0.00055, 0.011, 0.7, 160.0),
            ("TLT", 0.00010, 0.006, 2.3, 120.0),
            ("GLD", 0.00030, 0.007, 1.4, 130.0),
        ]
        for sym, drift, amp, phase, base_p in specs_cfg:
            store.upsert_instrument(conn, sym, "etf", f"{sym} ETF")
            bars = _build_synthetic_bars(days, drift=drift, amp=amp, phase=phase, base_price=base_p)
            store.upsert_bars(conn, sym, bars, "synthetic", stamp)
            store.replace_dividends(
                conn,
                sym,
                days[0],
                days[-1],
                [(days[120], 0.65), (days[500], 0.70), (days[900], 0.75)],
                "synthetic",
                stamp,
            )
        store.upsert_series(conn, "US3M", [(d, 2.5) for d in days], "synthetic", stamp)
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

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
    with TestClient(app) as client:
        yield client, db_path
    app.dependency_overrides.clear()
    memo.clear()
    strategies_screen.clear_strategy_dev_cache()
    db.reset_init_cache()


# ---------------------------------------------------------------------------
# 1. Strategy Tearsheet API (Contract, OOS Seal, Weekly Downsampling, Caching)
# ---------------------------------------------------------------------------


def test_strategy_tearsheet_contract_oos_seal_weekly_and_etag(b1_env):
    client, db_path = b1_env
    s_res = client.post(
        "/api/strategies",
        json={
            "key": "b1_ts_multi",
            "spec": _spec_multi(["SPY", "QQQ", "TLT"], window=40, name="B1 Multi"),
        },
    )
    assert s_res.status_code == 201, s_res.text
    sid = int(s_res.json()["id"])

    # Unpromoted strategy MUST reject split=full_unsealed with 409 Conflict!
    r_oos_blocked = client.get(f"/api/strategies/{sid}/tearsheet?split=full_unsealed")
    assert r_oos_blocked.status_code == 409

    # Missing strategy -> 404
    assert client.get("/api/strategies/999999/tearsheet").status_code == 404

    # Default split=dev_only, freq=daily
    r_daily = client.get(f"/api/strategies/{sid}/tearsheet")
    assert r_daily.status_code == 200, r_daily.text
    etag_daily = r_daily.headers.get("etag")
    assert etag_daily is not None
    d = r_daily.json()

    assert d["strategy_id"] == sid
    assert d["strategy_key"] == "b1_ts_multi"
    assert d["version"] == 1
    assert d["split"] == "dev_only"
    assert d["freq"] == "daily"
    assert d["oos_start"] == verify_core.FINAL_OOS_START
    assert d["dev_end_date"] < verify_core.FINAL_OOS_START
    assert d["symbols"] == ["QQQ", "SPY", "TLT"]

    ser = d["series"]
    dates = ser["dates"]
    n = len(dates)
    assert n > 500
    assert dates[-1] <= d["dev_end_date"]
    assert all(dt < verify_core.FINAL_OOS_START for dt in dates)

    # All 4 equity curves normalized to 1.0 at scored start
    for eq_key in ("equity_a", "equity_b", "equity_bench_a", "equity_bench_b"):
        assert len(ser[eq_key]) == n
        assert ser[eq_key][0] == pytest.approx(1.0)
        assert all(math.isfinite(v) and v > 0.0 for v in ser[eq_key])

    # Underwater DD <= 0.0 fractional
    for dd_key in ("underwater_dd_b", "underwater_dd_bench_b"):
        assert len(ser[dd_key]) == n
        assert ser[dd_key][0] == pytest.approx(0.0)
        assert all(-1.0 <= v <= 0.0 for v in ser[dd_key])

    # Exposure & weights_by_symbol + CASH sum to 1.0
    assert len(ser["exposure"]) == n
    assert set(ser["weights_by_symbol"].keys()) == {"SPY", "QQQ", "TLT", "CASH"}
    for i in range(n):
        assert 0.0 <= ser["exposure"][i] <= 1.0 + 1e-12
        w_sum = sum(ser["weights_by_symbol"][k][i] for k in ("SPY", "QQQ", "TLT", "CASH"))
        assert w_sum == pytest.approx(1.0, abs=1e-9)

    # Rolling metrics warmup masks and finite post-warmup values
    assert all(v is None for v in ser["rolling_252d_sharpe"][:251])
    assert any(v is not None and math.isfinite(v) for v in ser["rolling_252d_sharpe"][251:])
    assert all(v is None for v in ser["rolling_63d_vol"][:62])
    assert all(v is None for v in ser["rolling_63d_vol_bench_b"][:62])
    vol_vals = [v for v in ser["rolling_63d_vol"][62:] if v is not None]
    assert len(vol_vals) > 100 and all(0.0 <= v < 2.0 for v in vol_vals)
    assert all(v is None for v in ser["rolling_252d_beta_spy"][:251])
    assert any(v is not None and math.isfinite(v) for v in ser["rolling_252d_beta_spy"][251:])
    assert all(v is None for v in ser["rolling_252d_active_cagr"][:251])
    assert any(v is not None and math.isfinite(v) for v in ser["rolling_252d_active_cagr"][251:])

    # Crisis windows intersecting span
    cw_keys = {cw["key"] for cw in d["crisis_windows"]}
    assert {"QT_2018Q4", "COVID_2020", "RATE_SHOCK_2022"} <= cw_keys
    for cw in d["crisis_windows"]:
        assert {"key", "label", "start", "end"} == set(cw.keys())
        assert dates[0] <= cw["start"] <= cw["end"] <= dates[-1]

    # Calendar returns 12-month Jan..Dec grid + YTD consistency
    assert len(d["calendar_returns"]) >= 4
    for yr_row in d["calendar_returns"]:
        assert len(yr_row["months"]) == 12
        assert len(yr_row["active_months"]) == 12
        comp_prod = 1.0
        for mv in yr_row["months"]:
            if mv is not None:
                comp_prod *= 1.0 + mv / 100.0
            else:
                pass
        assert (comp_prod - 1.0) * 100.0 == pytest.approx(yr_row["ytd_pct"], abs=1e-6)
        assert yr_row["active_ytd_pp"] == pytest.approx(
            yr_row["ytd_pct"] - yr_row["bench_b_ytd_pct"], abs=1e-6
        )

    # Top drawdowns match underwater_dd_b
    assert 1 <= len(d["top_drawdowns"]) <= 5
    td0 = d["top_drawdowns"][0]
    assert td0["rank"] == 1
    assert td0["depth_pct"] == pytest.approx(-min(ser["underwater_dd_b"]) * 100.0, abs=1e-6)
    assert td0["start_date"] <= td0["trough_date"]

    # Blotter & leg attribution
    assert d["blotter_total_events"] >= len(d["blotter"])
    assert len(d["blotter"]) <= 500
    assert len(d["blotter"]) > 0
    for ev_row in d["blotter"]:
        assert ev_row["turnover"] > 1e-6 or ev_row["stop_triggered"] is True
        for leg in ev_row["legs"]:
            assert leg["delta_w"] == pytest.approx(leg["new_w"] - leg["prev_w"], abs=1e-9)

    attr_syms = [a["symbol"] for a in d["leg_attribution"]]
    assert attr_syms == ["QQQ", "SPY", "TLT", "CASH"]
    assert sum(a["avg_weight"] for a in d["leg_attribution"]) == pytest.approx(1.0, abs=1e-9)
    # Sum of leg PnL contributions should stay close to compounded Stage B total return %
    total_ret_b_pct = (ser["equity_b"][-1] - 1.0) * 100.0
    assert sum(a["pnl_contribution_pct"] for a in d["leg_attribution"]) == pytest.approx(
        total_ret_b_pct, abs=2.5
    )

    # ETag 304 hit
    r_304 = client.get(f"/api/strategies/{sid}/tearsheet", headers={"If-None-Match": etag_daily})
    assert r_304.status_code == 304

    # Weekly downsampling preserves start/end & full analytical tables while shrinking series ~5x
    r_weekly = client.get(f"/api/strategies/{sid}/tearsheet?freq=weekly")
    assert r_weekly.status_code == 200
    w = r_weekly.json()
    assert w["freq"] == "weekly"
    assert len(w["series"]["dates"]) < n // 3
    assert w["series"]["dates"][0] == dates[0]
    assert w["series"]["dates"][-1] == dates[-1]
    assert w["series"]["equity_b"][0] == pytest.approx(1.0)
    assert w["series"]["equity_b"][-1] == pytest.approx(ser["equity_b"][-1])
    assert w["calendar_returns"] == d["calendar_returns"]
    assert w["top_drawdowns"] == d["top_drawdowns"]
    assert w["leg_attribution"] == d["leg_attribution"]

    # Zero OOS leakage proof: corrupt post-OOS bars and confirm dev_only tearsheet is bit-identical
    conn = db.connect(db_path)
    try:
        store.upsert_bars(
            conn,
            "SPY",
            [Bar("2023-06-15", 99999.0, 99999.0, 1.0, 50000.0, 9_000_000.0)],
            "synthetic",
            NOW.isoformat(timespec="seconds"),
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()
    memo.clear()
    r_after_oos_mut = client.get(f"/api/strategies/{sid}/tearsheet")
    assert r_after_oos_mut.status_code == 200
    assert r_after_oos_mut.json() == d

    # Promote strategy -> split=full_unsealed now succeeds and includes OOS dates >= 2022-12-01!
    conn = db.connect(db_path)
    try:
        # Restore sane SPY bar first so backtest remains positive
        store.upsert_bars(
            conn,
            "SPY",
            [Bar("2023-06-15", 350.0, 355.0, 348.0, 352.0, 2_000_000.0)],
            "synthetic",
            NOW.isoformat(timespec="seconds"),
        )
        _seed_promoted_trial_and_promote(conn, sid)
    finally:
        conn.close()
    memo.clear()
    r_unsealed = client.get(f"/api/strategies/{sid}/tearsheet?split=full_unsealed")
    assert r_unsealed.status_code == 200, r_unsealed.text
    u = r_unsealed.json()
    assert u["split"] == "full_unsealed"
    assert u["series"]["dates"][-1] >= verify_core.FINAL_OOS_START


# ---------------------------------------------------------------------------
# 2. Multi-Strategy Compare API (Route Ordering, Validation, OOS Seal, Corrs)
# ---------------------------------------------------------------------------


def test_strategy_compare_route_ordering_validation_oos_seal_and_correlations(b1_env):
    client, db_path = b1_env
    s1 = int(
        client.post(
            "/api/strategies",
            json={"key": "cmp_spy", "spec": _spec_single("SPY", 40, name="Cmp SPY")},
        ).json()["id"]
    )
    s2 = int(
        client.post(
            "/api/strategies",
            json={"key": "cmp_qqq", "spec": _spec_single("QQQ", 55, name="Cmp QQQ")},
        ).json()["id"]
    )
    s3 = int(
        client.post(
            "/api/strategies",
            json={"key": "cmp_gld", "spec": _spec_single("GLD", 30, name="Cmp GLD")},
        ).json()["id"]
    )

    # Validation edge cases -> 422 (and proves /compare is NOT swallowed by /{strategy_id:int}!)
    assert client.get(f"/api/strategies/compare?ids={s1}").status_code == 422
    assert client.get(f"/api/strategies/compare?ids={s1},{s1}").status_code == 422
    assert client.get("/api/strategies/compare?ids=1,2,3,4,5,6,7").status_code == 422
    assert client.get("/api/strategies/compare?ids=abc,def").status_code == 422
    assert client.get(f"/api/strategies/compare?ids={s1},999999").status_code == 404

    # Promote s1 only -> full_unsealed with (s1, s2) MUST STILL fail-closed with 409!
    conn = db.connect(db_path)
    try:
        _seed_promoted_trial_and_promote(conn, s1)
    finally:
        conn.close()
    memo.clear()
    assert (
        client.get(f"/api/strategies/compare?ids={s1},{s2}&split=full_unsealed").status_code == 409
    )

    # Valid 3-strategy dev_only comparison
    r = client.get(f"/api/strategies/compare?ids={s1},{s2},{s3}")
    assert r.status_code == 200, r.text
    etag = r.headers.get("etag")
    assert etag is not None
    body = r.json()
    assert body["split"] == "dev_only"
    assert body["common_start"] == body["dates"][0]
    assert body["common_end"] == body["dates"][-1]
    assert body["n_common_sessions"] == len(body["dates"])
    assert body["common_end"] < verify_core.FINAL_OOS_START

    assert len(body["items"]) == 3
    for it in body["items"]:
        assert len(it["normalized_equity_b"]) == body["n_common_sessions"]
        assert it["normalized_equity_b"][0] == pytest.approx(1.0)
        assert all(v <= 0.0 for v in it["underwater_dd_b"])
        assert it["mdd_b_pct"] >= 0.0
        assert it["annualized_turnover"] >= 0.0

    cm = body["correlation_matrix"]
    assert cm["strategy_ids"] == [s1, s2, s3]
    assert len(cm["labels"]) == 3
    for mat_key in ("total_return_corr", "active_return_corr"):
        mat = cm[mat_key]
        assert len(mat) == 3 and all(len(row) == 3 for row in mat)
        for i in range(3):
            if mat[i][i] is not None:
                assert mat[i][i] == pytest.approx(1.0)
            else:
                pass
            for j in range(3):
                if mat[i][j] is not None:
                    assert -1.0 <= mat[i][j] <= 1.0
                    assert mat[i][j] == pytest.approx(mat[j][i])
                else:
                    pass

    # Memo ETag 304 hit
    assert (
        client.get(
            f"/api/strategies/compare?ids={s1},{s2},{s3}",
            headers={"If-None-Match": etag},
        ).status_code
        == 304
    )


# ---------------------------------------------------------------------------
# 3. Stateless Preview Backtest, ?summary=true & Chain Fast-Path
# ---------------------------------------------------------------------------


def test_stateless_backtest_summary_flag_and_single_chain_verify_fast_path(
    b1_env, monkeypatch: pytest.MonkeyPatch
):
    client, db_path = b1_env
    # Enable write token to confirm POST /api/strategies/backtest is pure stateless read-only.
    monkeypatch.setenv("TB_WRITE_TOKEN", "b1-write-secret")
    hdr = {"X-TB-Write-Token": "b1-write-secret"}

    # 1) Stateless POST /api/strategies/backtest writes ZERO DB rows and needs NO write token!
    bt_res = client.post(
        "/api/strategies/backtest",
        json={"spec": _spec_single("SPY", 50, name="Stateless Preview")},
    )
    assert bt_res.status_code == 200, bt_res.text
    bt_body = bt_res.json()
    assert bt_body["verdict"] == "descriptive"
    assert bt_body["dev_end"] < verify_core.FINAL_OOS_START
    assert "reality_gap_dev" in bt_body["report"]
    assert "dev_benchmark" in bt_body["report"]

    conn = db.connect(db_path, readonly=True)
    try:
        assert conn.execute("SELECT COUNT(*) FROM strategies").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM strategy_trials").fetchone()[0] == 0
    finally:
        conn.close()

    # 2) Seed 4 strategies + 1 promoted trial with heavy report JSON
    ids: list[int] = []
    for idx, win in enumerate((30, 40, 50, 60)):
        r = client.post(
            "/api/strategies",
            json={"key": f"fast_s{idx}", "spec": _spec_single("SPY", win, name=f"S{idx}")},
            headers=hdr,
        )
        assert r.status_code == 201
        ids.append(int(r.json()["id"]))

    conn = db.connect(db_path)
    try:
        _seed_promoted_trial_and_promote(conn, ids[0])
    finally:
        conn.close()
    memo.clear()
    strategies_screen.clear_strategy_dev_cache()

    # 3) Chain fast-path: cold GET /api/strategies calls verify_strategy_trial_chain ONCE!
    verify_calls = 0
    orig_verify = store.verify_strategy_trial_chain

    def spy_verify(*args, **kwargs):
        nonlocal verify_calls
        verify_calls += 1
        return orig_verify(*args, **kwargs)

    monkeypatch.setattr(store, "verify_strategy_trial_chain", spy_verify)

    full_res = client.get("/api/strategies")
    assert full_res.status_code == 200
    assert verify_calls == 1
    full_items = {it["id"]: it for it in full_res.json()["items"]}
    assert full_items[ids[0]]["latest_report"] is not None
    assert len(full_items[ids[0]]["latest_trial"]["report"]) > 0

    # 4) ?summary=true omits heavy latest_report & latest_trial.report while keeping summary metrics
    sum_res = client.get("/api/strategies?summary=true")
    assert sum_res.status_code == 200
    assert verify_calls == 2  # Once more for the cold summary cache key (still NOT 1 + 4!)
    assert len(sum_res.content) < len(full_res.content)
    sum_items = {it["id"]: it for it in sum_res.json()["items"]}
    assert sum_items[ids[0]]["latest_report"] is None
    assert sum_items[ids[0]]["latest_trial"]["report"] == {}
    assert sum_items[ids[0]]["latest_trial"]["verdict"] == "promotable"
    assert sum_items[ids[0]]["latest_trial"]["stat_obs"] == pytest.approx(1.25)
    assert sum_items[ids[0]]["promotable_trial_id"] == full_items[ids[0]]["promotable_trial_id"]


# ---------------------------------------------------------------------------
# 4. Joint-Param MC Wiring, MC Terminal Histograms & Rolling Ledoit-Wolf Cov
# ---------------------------------------------------------------------------


def test_joint_param_mc_wiring_histograms_and_rolling_ledoit_wolf_cov(
    b1_env, monkeypatch: pytest.MonkeyPatch
):
    client, _ = b1_env
    monkeypatch.setenv("TB_WRITE_TOKEN", "mc-secret")
    hdr = {"X-TB-Write-Token": "mc-secret"}

    st_id = int(
        client.post(
            "/api/strategies",
            json={
                "key": "b1_jp_strat",
                "spec": _spec_single("SPY", 50, name="JP Strat", stops_mode="atr_trail"),
            },
            headers=hdr,
        ).json()["id"]
    )

    # 1) joint_param requires write token, strategy_id, and blocks full_unsealed on unpromoted!
    assert (
        client.post(
            "/api/simulations", json={"strategy_id": st_id, "method": "joint_param"}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/simulations",
            json={"strategy_returns": [0.001] * 80, "method": "joint_param"},
            headers=hdr,
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/simulations",
            json={
                "strategy_id": st_id,
                "method": "joint_param",
                "n_draws": 8,
                "split": "full_unsealed",
            },
            headers=hdr,
        ).status_code
        == 409
    )

    # 2) joint_param executes Dev-only, persists cleanly to simulation_runs & deduplicates!
    jp_payload = {
        "strategy_id": st_id,
        "method": "joint_param",
        "perturbation_fraction": 0.20,
        "n_draws": 10,
        "save": True,
    }
    r_jp = client.post("/api/simulations", json=jp_payload, headers=hdr)
    assert r_jp.status_code == 200, r_jp.text
    jp = r_jp.json()
    assert jp["engine"] == "joint_param"
    assert jp["scenario_id"] == "joint_param_perturbation"
    assert jp["split"] == "dev_only"
    assert jp["saved"] is True and isinstance(jp["id"], int)
    assert jp["idempotent_replay"] is False
    assert jp["report"]["valid"] is True
    assert jp["report"]["n_valid_draws"] >= 1
    assert jp["report"]["stat_quantiles"] is not None
    assert jp["terminal_cagr_hist"] is None
    assert jp["terminal_mdd_hist"] is None

    # Idempotent replay
    r_jp_dup = client.post("/api/simulations", json=jp_payload, headers=hdr)
    assert r_jp_dup.status_code == 200
    assert r_jp_dup.json()["id"] == jp["id"]
    assert r_jp_dup.json()["idempotent_replay"] is True

    # GET /{id} and engine filtering distinguish joint_param vs timing_jitter cleanly!
    r_tj = client.post(
        "/api/simulations",
        json={"strategy_id": st_id, "method": "timing_jitter", "n_paths": 64, "save": True},
        headers=hdr,
    )
    assert r_tj.status_code == 200, r_tj.text
    tj_id = r_tj.json()["id"]

    assert client.get(f"/api/simulations/{jp['id']}").json()["engine"] == "joint_param"
    jp_list = client.get("/api/simulations", params={"engine": "joint_param"}).json()["items"]
    assert [it["id"] for it in jp_list] == [jp["id"]]
    tj_list = client.get("/api/simulations", params={"engine": "timing_jitter"}).json()["items"]
    assert [it["id"] for it in tj_list] == [tj_id]

    # 3) Standard MC runs include 20-bin terminal_cagr_hist & terminal_mdd_hist summing to n_paths
    r_bb = client.post(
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
    assert r_bb.status_code == 200, r_bb.text
    bb = r_bb.json()
    for hist_key in ("terminal_cagr_hist", "terminal_mdd_hist"):
        h_top = bb[hist_key]
        h_rep = bb["report"][hist_key]
        assert h_top is not None and h_top == h_rep
        assert len(h_top["bin_edges"]) == 21
        assert len(h_top["counts"]) == 20
        assert sum(h_top["counts"]) == 128
        assert all(c >= 0 for c in h_top["counts"])
        assert all(h_top["bin_edges"][i] < h_top["bin_edges"][i + 1] for i in range(20))
    assert bb["terminal_mdd_hist"]["bin_edges"][0] >= 0.0

    # Persisted GET also preserves histograms
    bb_got = client.get(f"/api/simulations/{bb['id']}").json()
    assert bb_got["terminal_cagr_hist"] == bb["terminal_cagr_hist"]
    assert bb_got["terminal_mdd_hist"] == bb["terminal_mdd_hist"]

    # 4) POST /api/math/cov rolling_window wiring
    cov_static = client.post(
        "/api/math/cov", json={"symbols": ["SPY", "QQQ", "TLT", "GLD"], "window": 180}
    )
    assert cov_static.status_code == 200
    assert cov_static.json()["rolling"] is None

    cov_roll = client.post(
        "/api/math/cov",
        json={"symbols": ["SPY", "QQQ", "TLT", "GLD"], "window": 180, "rolling_window": 63},
    )
    assert cov_roll.status_code == 200, cov_roll.text
    roll = cov_roll.json()["rolling"]
    assert roll is not None
    assert roll["window"] == 63
    expected_pts = 180 - 63 + 1
    assert len(roll["dates"]) == expected_pts
    assert len(roll["effective_rank"]) == expected_pts
    assert len(roll["avg_corr"]) == expected_pts
    assert len(roll["shrinkage_alpha"]) == expected_pts
    assert all(1.0 - 1e-6 <= v <= 4.0 + 1e-6 for v in roll["effective_rank"])
    assert all(-1.0 <= v <= 1.0 for v in roll["avg_corr"])
    assert all(0.0 <= v <= 1.0 for v in roll["shrinkage_alpha"])

    # rolling_window > window -> 422
    assert (
        client.post(
            "/api/math/cov",
            json={"symbols": ["SPY", "QQQ"], "window": 60, "rolling_window": 120},
        ).status_code
        == 422
    )


# ---------------------------------------------------------------------------
# 5. Dual-Transport CLI: tearsheet, compare, and backtest --api
# ---------------------------------------------------------------------------


def test_cli_strategies_tearsheet_compare_and_backtest_dual_transport(
    b1_env, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    client, db_path = b1_env
    s1 = int(
        client.post(
            "/api/strategies",
            json={"key": "cli_s1", "spec": _spec_single("SPY", 40, name="CLI S1")},
        ).json()["id"]
    )
    s2 = int(
        client.post(
            "/api/strategies",
            json={"key": "cli_s2", "spec": _spec_single("QQQ", 50, name="CLI S2")},
        ).json()["id"]
    )
    api_adapter = ApiClient("http://testserver", client=client)

    # 1) tb strategies tearsheet --db (JSON & Markdown) + --api parity + OOS gate exit 12
    rc_ts = cli_main(
        ["strategies", "tearsheet", str(s1), "--period", "weekly", "--db", str(db_path)],
        now=NOW,
    )
    out_ts, err_ts = capsys.readouterr()
    assert rc_ts == EXIT_OK and err_ts == ""
    env_ts = json.loads(out_ts)
    assert env_ts["schema_version"] == "tb.strategies.tearsheet/1"
    assert env_ts["data"]["strategy_id"] == s1
    assert env_ts["data"]["freq"] == "weekly"

    rc_ts_md = cli_main(
        ["strategies", "tearsheet", str(s1), "--format", "md", "--db", str(db_path)],
        now=NOW,
    )
    out_ts_md, _ = capsys.readouterr()
    assert rc_ts_md == EXIT_OK and "分腿归因" in out_ts_md

    rc_ts_oos = cli_main(
        [
            "strategies",
            "tearsheet",
            str(s1),
            "--split",
            "full_unsealed",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_oos, err_oos = capsys.readouterr()
    assert rc_ts_oos == EXIT_QUANT_GATE_BLOCKED and out_oos == ""
    assert json.loads(err_oos)["error"]["category"] == "quant_gate_blocked"

    args_ts_api = _parser().parse_args(
        ["strategies", "tearsheet", str(s1), "--period", "weekly", "--api", "http://testserver"]
    )
    _, ts_api_data, _, _, _ = ops_cmd.run_strategies_ops(
        "tearsheet", resolve_runtime(args_ts_api), args_ts_api, NOW, api_client=api_adapter
    )
    assert ts_api_data == env_ts["data"]

    # 2) tb strategies compare --db (JSON & Markdown) + --api parity
    rc_cmp = cli_main(
        ["strategies", "compare", f"{s1},{s2}", "--db", str(db_path)],
        now=NOW,
    )
    out_cmp, err_cmp = capsys.readouterr()
    assert rc_cmp == EXIT_OK and err_cmp == ""
    env_cmp = json.loads(out_cmp)
    assert env_cmp["schema_version"] == "tb.strategies.compare/1"
    assert env_cmp["data"]["correlation_matrix"]["strategy_ids"] == [s1, s2]

    rc_cmp_md = cli_main(
        ["strategies", "compare", f"{s1},{s2}", "--format", "md", "--db", str(db_path)],
        now=NOW,
    )
    out_cmp_md, _ = capsys.readouterr()
    assert rc_cmp_md == EXIT_OK and "HAC夏普" in out_cmp_md

    args_cmp_api = _parser().parse_args(
        ["strategies", "compare", f"{s1},{s2}", "--api", "http://testserver"]
    )
    _, cmp_api_data, _, _, _ = ops_cmd.run_strategies_ops(
        "compare", resolve_runtime(args_cmp_api), args_cmp_api, NOW, api_client=api_adapter
    )
    assert cmp_api_data == env_cmp["data"]

    # 3) tb strategies backtest --api via spec JSON file AND via numeric strategy ID
    spec_file = tmp_path / "preview_spec.json"
    spec_file.write_text(json.dumps(_spec_single("SPY", 40, name="CLI S1")), encoding="utf-8")

    rc_bt_db = cli_main(
        ["strategies", "backtest", "--spec", str(spec_file), "--db", str(db_path)],
        now=NOW,
    )
    out_bt_db, err_bt_db = capsys.readouterr()
    assert rc_bt_db == EXIT_OK and err_bt_db == ""
    bt_db_data = json.loads(out_bt_db)["data"]

    args_bt_file_api = _parser().parse_args(
        ["strategies", "backtest", "--spec", str(spec_file), "--api", "http://testserver"]
    )
    _, bt_api_data, _, _, _ = ops_cmd.run_strategies_ops(
        "backtest",
        resolve_runtime(args_bt_file_api),
        args_bt_file_api,
        NOW,
        api_client=api_adapter,
    )
    assert bt_api_data == bt_db_data

    args_bt_id_api = _parser().parse_args(
        ["strategies", "backtest", "--spec", str(s1), "--api", "http://testserver"]
    )
    _, bt_id_api_data, _, _, _ = ops_cmd.run_strategies_ops(
        "backtest",
        resolve_runtime(args_bt_id_api),
        args_bt_id_api,
        NOW,
        api_client=api_adapter,
    )
    assert bt_id_api_data["spec_hash"] == bt_db_data["spec_hash"]
    assert bt_id_api_data["verdict"] == "descriptive"


def test_tearsheet_stops_attribution_and_compare_full_unsealed_all_promoted(b1_env):
    client, db_path = b1_env
    s_stop = int(
        client.post(
            "/api/strategies",
            json={
                "key": "b1_stop_strat",
                "spec": _spec_single("SPY", 50, name="ATR Stop", stops_mode="atr_trail"),
            },
        ).json()["id"]
    )
    s_other = int(
        client.post(
            "/api/strategies",
            json={
                "key": "b1_other_prom",
                "spec": _spec_single("QQQ", 50, name="QQQ Promoted"),
            },
        ).json()["id"]
    )

    r_ts = client.get(f"/api/strategies/{s_stop}/tearsheet")
    assert r_ts.status_code == 200, r_ts.text
    ts = r_ts.json()
    spy_attr = next(a for a in ts["leg_attribution"] if a["symbol"] == "SPY")
    cash_attr = next(a for a in ts["leg_attribution"] if a["symbol"] == "CASH")
    assert spy_attr["stop_count"] >= 1
    assert cash_attr["stop_count"] == 0
    assert cash_attr["annualized_turnover"] == 0.0
    assert any(ev["stop_triggered"] is True for ev in ts["blotter"])

    # Promote BOTH strategies (distinct hypothesis families: SPY vs QQQ) -> full_unsealed compare!
    conn = db.connect(db_path)
    try:
        _seed_promoted_trial_and_promote(conn, s_stop, hour_offset=0)
        _seed_promoted_trial_and_promote(conn, s_other, hour_offset=1)
    finally:
        conn.close()
    memo.clear()
    r_cmp = client.get(f"/api/strategies/compare?ids={s_stop},{s_other}&split=full_unsealed")
    assert r_cmp.status_code == 200, r_cmp.text
    cmp_body = r_cmp.json()
    assert cmp_body["split"] == "full_unsealed"
    assert cmp_body["common_end"] >= verify_core.FINAL_OOS_START
