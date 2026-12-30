"""Comprehensive tests for v22.2 `strategy-proto-v1.5` (`MinTRL` fix, `v1.4` read-only freeze,
pooled `v1.4+v1.5` canonical family / FDR / lineage, `stage1_perf_rejected` DSR deflation,
Migration #34, and CLI Stage-1 protocol echo & canonical family accounting).
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.cli import main as cli_main
from app.cli import qualify as qualify_cli
from app.data import store
from app.deps import get_now
from app.domain import _sv_oos as sv_oos
from app.domain import spx_path, verify_core
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import total_return as tr
from app.domain._sv_types import DevMinTrlResult
from app.domain.bars import Bar
from app.main import app as main_app
from app.screens import memo

NOW = datetime(2026, 12, 29, 16, 0, tzinfo=UTC)


def _trading_days(count: int, end_day: date) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < count:
        if spx_path.session_type_for_date(cur) is not None:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _make_bars(
    days: list[str],
    closes: list[float],
    *,
    spread_pct: float = 0.006,
) -> list[Bar]:
    bars: list[Bar] = []
    for d, c in zip(days, closes, strict=True):
        op = c * 0.999
        hi = c * (1.0 + spread_pct)
        lo = c * (1.0 - spread_pct)
        bars.append(Bar(d, round(op, 4), round(hi, 4), round(lo, 4), round(c, 4), 1_000_000.0))
    return bars


def _synthetic_prices(
    days: list[str],
    *,
    start: float = 100.0,
    drift: float = 0.0005,
    amp: float = 0.006,
    phase: float = 0.0,
) -> list[float]:
    px = start
    out: list[float] = []
    for i in range(len(days)):
        ret = drift + math.sin(i * 0.19 + phase) * amp
        px = max(5.0, px * math.exp(ret))
        out.append(px)
    return out


def _make_spec(
    symbol: str = "SPY",
    name: str = "V15 Test Spec",
    *,
    objective: sp.ObjectiveEnum = "drawdown",
    window: int = 40,
) -> sp.StrategySpec:
    return sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": name,
            "description": f"Synthetic spec for {name}",
            "category": "trend_following",
            "objective_enum": objective,
            "return_basis": "price_return_only",
            "universe": {"symbols": [symbol]},
            "regime": {
                "mode": "signal",
                "exposure_ladder": [0.0, 1.0],
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": symbol,
                    "window": window,
                },
            },
            "selection": {},
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "none",
                "commission_bps": 1.0,
                "spread_bps": 1.0,
                "slippage_bps": 1.0,
            },
        }
    )


def _spec_json(spec: sp.StrategySpec) -> str:
    return json.dumps(
        {**sp.semantic_spec_dict(spec), "name": spec.name, "description": spec.description},
        sort_keys=True,
    )


def _bundle_with_crises(
    symbol: str = "SPY",
    *,
    data_tier: tr.DataTier = "tradeable_etf",
    start_year: int = 2006,
    end_year: int = 2023,
) -> eng.MarketDataBundle:
    cur = date(start_year, 1, 3)
    end_d = date(end_year, 12, 29)
    days: list[str] = []
    while cur <= end_d:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)

    px = 100.0
    closes: list[float] = []
    for i, d in enumerate(days):
        if "2007-10-09" <= d <= "2009-03-09":
            ret = -0.0032
        elif "2011-04-29" <= d <= "2011-10-03":
            ret = -0.0028
        elif "2018-09-20" <= d <= "2018-12-24":
            ret = -0.0035
        elif "2020-02-19" <= d <= "2020-04-30":
            ret = -0.0055
        elif "2022-01-03" <= d <= "2022-10-12":
            ret = -0.0020
        else:
            ret = 0.0005 + math.sin(i * 0.21) * 0.004
        px = max(10.0, px * math.exp(ret))
        closes.append(px)

    bars = tuple(_make_bars(days, closes, spread_pct=0.004))
    return eng.MarketDataBundle(
        bars_by_symbol={symbol: bars},
        dividends_by_symbol={},
        coverage_by_symbol={},
        us3m_fixings=(),
        event_timelines={},
        event_metadata={},
        symbol_data_tiers={symbol: data_tier},
    )


def _trial_fields(
    spec: sp.StrategySpec,
    *,
    proto: str,
    fam: str,
    created_at: str,
    lin: dict[str, object],
    mode: str = "explore",
    verdict: str = "pass_dev",
    p_value: float = 0.02,
    is_first: int = 1,
    fdr_m: int | None = None,
    fdr_thr: float | None = None,
    fdr_pass: int | None = None,
    oos_pass: int | None = None,
    oos_peek_count: int = 0,
    evidence_grade: str | None = None,
    strategy_id: int | None = None,
    data_fp: str = "d" * 64,
) -> dict[str, object]:
    sh = spec.spec_hash()
    eng_ver = sp.engine_version_for_spec(spec)
    rep_meta: dict[str, object] = {
        "engine_version": eng_ver,
        "protocol_version": proto,
        "spec_hash": sh,
        "hypothesis_family": fam,
        "objective_enum": spec.objective_enum,
        "mode": mode,
        "data_fingerprint": data_fp,
        "data_tier": "tradeable_etf",
        "survivorship_unverified": False,
        "dev_start": "2010-01-04",
        "dev_end": "2022-11-30",
        "oos_start": verify_core.FINAL_OOS_START,
        "n_sessions_dev": 3000,
        "embargo_sessions": int(lin["embargo_sessions"]),  # type: ignore[arg-type]
        "stat_obs_stage_a": 1.1,
        "p_family": p_value,
        "verdict": verdict,
        "dev_pass": True,
        "fdr_pass": (fdr_pass == 1) if fdr_pass is not None else None,
        "oos_pass": (oos_pass == 1) if oos_pass is not None else None,
        "oos_peek_count": oos_peek_count,
    }
    if oos_pass == 1:
        rep_meta["evidence_grade"] = evidence_grade
        rep_meta["oos"] = {
            "status": "pass",
            "oos_scored_start": "2023-01-03",
            "oos_end": "2025-12-31",
            "n_sessions": 500,
        }
    else:
        pass
    return {
        "created_at": created_at,
        "engine_version": eng_ver,
        "protocol_version": proto,
        "spec_hash": sh,
        "spec_json": _spec_json(spec),
        "hypothesis_family": fam,
        "objective_enum": spec.objective_enum,
        "mode": mode,
        "actor": "human",
        "actor_id": "tester",
        "strategy_id": strategy_id,
        "data_fingerprint": data_fp,
        "data_tier": "tradeable_etf",
        "survivorship_unverified": 0,
        "dev_start": "2010-01-04",
        "dev_end": "2022-11-30",
        "oos_start": verify_core.FINAL_OOS_START,
        "oos_end": "2025-12-31" if mode == "promote_check" else None,
        "n_sessions_dev": 3000,
        "n_sessions_oos": 500 if mode == "promote_check" else 0,
        "stat_obs": 1.1,
        "p_value": p_value,
        "n_perm": 1000,
        "perm_seed": "42",
        "is_first_for_hash": is_first,
        "fdr_m": fdr_m,
        "fdr_threshold": fdr_thr,
        "fdr_pass": fdr_pass,
        "dev_pass": 1,
        "oos_pass": oos_pass,
        "oos_peek_count": oos_peek_count,
        "verdict": verdict,
        "evidence_grade": evidence_grade,
        "lineage_json": verify_core.canonical_json(lin),
        "python_version": "3.12",
        "report_json": verify_core.canonical_json(rep_meta),
    }


def _legacy_v14_lineage(
    spec: sp.StrategySpec,
    *,
    strat_trials_incl: int = 1,
    factor_screen_trials: int = 0,
    peeks_before: int = 0,
    oos_scored_start: str | None = verify_core.FINAL_OOS_START,
) -> dict[str, object]:
    return {
        "refs": [],
        "event_trials_watermark_id": 0,
        "event_trials_head_hash": None,
        "event_families": [],
        "strategy_family_trials_incl": strat_trials_incl,
        "strategy_family_peeks_before": peeks_before,
        "factor_screen_trials": factor_screen_trials,
        "n_trials_lineage": strat_trials_incl + factor_screen_trials,
        "lineage_peeks_before": peeks_before,
        "oos_scored_start": oos_scored_start,
        "embargo_sessions": sp.effective_embargo_sessions(spec),
    }


# ---------------------------------------------------------------------------
# 1. Migration #34 (`user_version = 34`) & `schema_latest.sql` parity
# ---------------------------------------------------------------------------


def test_migration_34_upgrades_from_v33_and_matches_schema_latest() -> None:
    c_mig = sqlite3.connect(":memory:")
    c_snap = sqlite3.connect(":memory:")
    try:
        c_mig.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS, start=1):
            c_mig.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        c_snap.executescript(db.SCHEMA_LATEST.read_text(encoding="utf-8"))

        assert len(db.MIGRATIONS) == 35
        assert c_mig.execute("PRAGMA user_version").fetchone()[0] == 35
        assert c_snap.execute("PRAGMA user_version").fetchone()[0] == 35

        q = (
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
        assert c_mig.execute(q).fetchall() == c_snap.execute(q).fetchall()
    finally:
        c_mig.close()
        c_snap.close()

    # Live v33 -> v34 upgrade preserving existing v1.4 row byte-identically, then appending v1.5.
    c_up = sqlite3.connect(":memory:")
    c_up.row_factory = sqlite3.Row
    try:
        c_up.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS[:33], start=1):
            c_up.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 33

        spec_a = _make_spec("SPY", "Frozen V14 Row", window=40)
        fam_v14 = "strategy:v14:drawdown:US_EQUITY_BROAD"
        store.insert_strategy_trial(
            c_up,
            fields=_trial_fields(
                spec_a,
                proto=sp.STRATEGY_PROTOCOL_VERSION_V1_4,
                fam=fam_v14,
                created_at="2026-12-20T00:00:00+00:00",
                lin=_legacy_v14_lineage(spec_a, strat_trials_incl=1),
                p_value=0.04,
            ),
        )
        c_up.commit()
        pre_rows = [tuple(r) for r in c_up.execute("SELECT * FROM strategy_trials ORDER BY id ASC")]
        pre_seq = c_up.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'strategy_trials'"
        ).fetchone()[0]

        db._ensure_schema(c_up, memory=True)
        db._ensure_schema(c_up, memory=True)
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 35
        assert c_up.execute("PRAGMA foreign_key_check").fetchall() == []

        post_rows = [
            tuple(r) for r in c_up.execute("SELECT * FROM strategy_trials ORDER BY id ASC")
        ]
        post_seq = c_up.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'strategy_trials'"
        ).fetchone()[0]
        assert post_rows == pre_rows
        assert post_seq == pre_seq == 1

        # Append v1.5 explore + inconclusive_underpowered promote_check after upgrade.
        spec_b = _make_spec("QQQ", "New V15 Row", window=50)
        lin_v15 = store.compute_strategy_lineage_snapshot(
            c_up,
            spec_json=_spec_json(spec_b),
            hypothesis_family=fam_v14,
            spec_hash=spec_b.spec_hash(),
            is_new_first_for_hash=True,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
        )
        assert lin_v15["strategy_family_trials_incl"] == 2
        assert lin_v15["stage1_rejected_trials"] == 0
        store.insert_strategy_trial(
            c_up,
            fields=_trial_fields(
                spec_b,
                proto=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
                fam=fam_v14,
                created_at="2026-12-21T00:00:00+00:00",
                lin=lin_v15,
                p_value=0.02,
            ),
        )
        lin_v15_pc = store.compute_strategy_lineage_snapshot(
            c_up,
            spec_json=_spec_json(spec_b),
            hypothesis_family=fam_v14,
            spec_hash=spec_b.spec_hash(),
            is_new_first_for_hash=False,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
        )
        store.insert_strategy_trial(
            c_up,
            fields=_trial_fields(
                spec_b,
                proto=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
                fam=fam_v14,
                created_at="2026-12-22T00:00:00+00:00",
                lin=lin_v15_pc,
                mode="promote_check",
                verdict="inconclusive_underpowered",
                p_value=0.02,
                is_first=0,
                fdr_m=1,
                fdr_thr=0.05,
                fdr_pass=1,
                oos_pass=0,
                oos_peek_count=1,
            ),
        )
        c_up.commit()
        ok_chain, chain_errs = store.verify_strategy_trial_chain(c_up)
        assert ok_chain is True, chain_errs
    finally:
        c_up.close()


# ---------------------------------------------------------------------------
# 2. `v1.4` rejected for new writes; existing `v1.4` rows remain readable
# ---------------------------------------------------------------------------


def test_v14_frozen_for_writes_and_remains_readable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert sp.STRATEGY_PROTOCOL_VERSION == "strategy-proto-v1.2"
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_4 == "strategy-proto-v1.4"
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_5 == "strategy-proto-v1.5"
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_4 not in sp.ACTIVE_WRITE_PROTOCOL_VERSIONS
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_5 in sp.ACTIVE_WRITE_PROTOCOL_VERSIONS
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_4 in sp.SUPPORTED_STRATEGY_PROTOCOL_VERSIONS
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_5 in sp.SUPPORTED_STRATEGY_PROTOCOL_VERSIONS
    assert sp.effective_embargo_sessions_for_protocol(
        _make_spec(), sp.STRATEGY_PROTOCOL_VERSION_V1_5
    ) == sp.effective_embargo_sessions(_make_spec())

    db_file = tmp_path / "v14_frozen_ro.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-tok")
    monkeypatch.setenv("TB_HUMAN_TOKEN", "human-tok")
    main_app.dependency_overrides[get_now] = lambda: NOW
    memo.clear()

    days = _trading_days(900, date(2022, 11, 25))
    conn = db.connect(db_file)
    try:
        store.ensure_instrument(conn, "SPY", "etf", "SPY")
        px = _synthetic_prices(days, start=300.0, drift=0.0002, amp=0.015)
        store.upsert_bars(conn, "SPY", _make_bars(days, px), "test", "2022-11-26T00:00:00Z")

        spec_frozen = _make_spec("SPY", "Legacy V14 Row", window=40)
        fam = "strategy:v14:drawdown:US_EQUITY_BROAD"
        strat_row = store.create_strategy_version(
            conn,
            key="legacy_v14_strat",
            spec_hash=spec_frozen.spec_hash(),
            definition_json=_spec_json(spec_frozen),
            created_at="2026-12-20T00:00:00+00:00",
            status="backtested",
        )
        store.insert_strategy_trial(
            conn,
            fields=_trial_fields(
                spec_frozen,
                proto=sp.STRATEGY_PROTOCOL_VERSION_V1_4,
                fam=fam,
                created_at="2026-12-20T00:00:00+00:00",
                lin=_legacy_v14_lineage(spec_frozen),
                p_value=0.03,
                strategy_id=int(strat_row["id"]),
            ),
        )
        store.bump_generation(conn)
        conn.commit()

        # Store write/eligibility gates reject v1.4 explicitly.
        with pytest.raises(ValueError, match="unsupported protocol_version"):
            store.compute_strategy_lineage_snapshot(
                conn,
                spec_json=_spec_json(spec_frozen),
                hypothesis_family=fam,
                spec_hash=spec_frozen.spec_hash(),
                is_new_first_for_hash=False,
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_4,
            )
        elig_v14 = store.evaluate_strategy_promote_eligibility(
            conn,
            engine_version=sp.engine_version_for_spec(spec_frozen),
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_4,
            spec_hash=spec_frozen.spec_hash(),
            spec_json=_spec_json(spec_frozen),
            hypothesis_family=fam,
            data_fingerprint="d" * 64,
            as_of="2026-12-29",
        )
        assert elig_v14.eligible is False
        assert elig_v14.block_code == "unsupported_protocol_version"
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            # 1. Existing v1.4 row remains readable across list, detail, and trials endpoints.
            r_list = client.get("/api/strategies")
            assert r_list.status_code == 200, r_list.text
            items = {it["key"]: it for it in r_list.json()["items"]}
            rec = items["legacy_v14_strat"]
            assert rec["latest_trial"]["protocol_version"] == "strategy-proto-v1.4"
            assert rec["hypothesis_family"] == "strategy:v14:drawdown:US_EQUITY_BROAD"
            assert rec["live_fdr_passed"] is True
            assert rec["promote_eligible"] is False

            r_trials = client.get("/api/strategies/trials?protocol_version=strategy-proto-v1.4")
            assert r_trials.status_code == 200, r_trials.text
            tr_body = r_trials.json()
            assert tr_body["chain_valid"] is True, tr_body["chain_errors"]
            assert len(tr_body["trials"]) == 1
            assert tr_body["trials"][0]["protocol_version"] == "strategy-proto-v1.4"

            # 2. New write with v1.4 is rejected (HTTP 422).
            spec_new = _make_spec("SPY", "New Attempt", window=50)
            payload_v14 = {
                "spec": {
                    **sp.semantic_spec_dict(spec_new),
                    "name": spec_new.name,
                    "description": spec_new.description,
                },
                "mode": "explore",
                "protocol_version": "strategy-proto-v1.4",
            }
            r_bad = client.post(
                "/api/strategies/trials",
                json=payload_v14,
                headers={"X-TB-Agent-Token": "agent-tok"},
            )
            assert r_bad.status_code == 422, r_bad.text

            # 3. New write with v1.5 succeeds (HTTP 200).
            payload_v15 = {**payload_v14, "protocol_version": "strategy-proto-v1.5"}
            r_ok = client.post(
                "/api/strategies/trials",
                json=payload_v15,
                headers={"X-TB-Agent-Token": "agent-tok"},
            )
            assert r_ok.status_code == 200, r_ok.text
            body_v15 = r_ok.json()
            assert body_v15["trial"]["protocol_version"] == "strategy-proto-v1.5"
            assert body_v15["trial"]["hypothesis_family"] == "strategy:v14:drawdown:US_EQUITY_BROAD"
            assert body_v15["trial"]["lineage"]["strategy_family_trials_incl"] == 2
            assert body_v15["trial"]["lineage"]["stage1_rejected_trials"] == 0
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()


# ---------------------------------------------------------------------------
# 3. `v1.5` `drawdown` `min_trl` uses `r_b_dev - c_on`; `v1.4` stays on `d_b_dev`;
#    `v1.5` `risk_adjusted` & `dip_buy` stay on `d_b_dev`
# ---------------------------------------------------------------------------


def test_v15_drawdown_min_trl_cash_excess_and_objective_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, list[float]] = {}
    orig_min_trl = sv_oos.compute_dev_min_trl

    def _run_and_capture(
        label: str, spec: sp.StrategySpec, proto: str
    ) -> sv.StrategyValidationReport:
        def _spy(series, **_kwargs):
            captured[label] = [float(x) for x in series]
            return DevMinTrlResult(
                min_trl_sessions=500.0,
                min_trl_years=2.0,
                min_trl_iid_sessions=400.0,
                observed_sessions=len(series),
                passed=True,
                alpha=0.05,
                sr_benchmark_ann=0.0,
                sr_ann_raw=0.5,
                sr_ann_hac=0.5,
                eta=1.0,
                skewness=0.0,
                kurtosis=3.0,
                reason=None,
            )

        monkeypatch.setattr(sv_oos, "compute_dev_min_trl", _spy)
        try:
            return sv.validate_strategy(
                spec,
                bundle,
                mode="descriptive",
                protocol_version=proto,
            )
        finally:
            monkeypatch.setattr(sv_oos, "compute_dev_min_trl", orig_min_trl)

    bundle = _bundle_with_crises("SPY", start_year=2006, end_year=2023)
    s_dd = _make_spec("SPY", "DD Series", objective="drawdown")
    s_ra = _make_spec("SPY", "RA Series", objective="risk_adjusted")
    s_db = _make_spec("SPY", "DB Series", objective="dip_buy")

    rep_dd_v12 = _run_and_capture("dd_v12", s_dd, sp.STRATEGY_PROTOCOL_VERSION)
    rep_dd_v14 = _run_and_capture("dd_v14", s_dd, sp.STRATEGY_PROTOCOL_VERSION_V1_4)
    rep_dd_v15 = _run_and_capture("dd_v15", s_dd, sp.STRATEGY_PROTOCOL_VERSION_V1_5)
    _run_and_capture("ra_v14", s_ra, sp.STRATEGY_PROTOCOL_VERSION_V1_4)
    rep_ra_v15 = _run_and_capture("ra_v15", s_ra, sp.STRATEGY_PROTOCOL_VERSION_V1_5)
    _run_and_capture("db_v14", s_db, sp.STRATEGY_PROTOCOL_VERSION_V1_4)
    rep_db_v15 = _run_and_capture("db_v15", s_db, sp.STRATEGY_PROTOCOL_VERSION_V1_5)

    # Exact series equality/inequality checks:
    # - v1.5 drawdown matches v1.2 drawdown (cash-excess r_b_dev - c_on) & differs from v1.4.
    assert captured["dd_v15"] == captured["dd_v12"]
    assert captured["dd_v15"] != captured["dd_v14"]
    # - v1.5 risk_adjusted & dip_buy stay strictly on active excess d_b_dev (identical to v1.4).
    assert captured["ra_v15"] == captured["ra_v14"]
    assert captured["db_v15"] == captured["db_v14"]
    assert captured["dd_v14"] == captured["ra_v15"]

    # v1.5 retains v1.4's crisis_consistency (drawdown only) & canonical bucket family.
    assert rep_dd_v15.protocol_version == "strategy-proto-v1.5"
    assert (
        rep_dd_v15.hypothesis_family
        == rep_dd_v14.hypothesis_family
        == ("strategy:v14:drawdown:US_EQUITY_BROAD")
    )
    assert rep_dd_v15.crisis_consistency is not None
    assert rep_dd_v15.crisis_consistency == rep_dd_v14.crisis_consistency
    assert rep_dd_v12.crisis_consistency is None
    assert rep_ra_v15.crisis_consistency is None
    assert rep_db_v15.crisis_consistency is None

    # untradeable_index Dev-only tier allowed for both v1.4 and v1.5, forbidden for v1.2.
    assert sv.is_long_history_dev_tier_allowed(
        sp.STRATEGY_PROTOCOL_VERSION_V1_5, "untradeable_index", mode="explore"
    )
    assert sv.is_long_history_dev_tier_allowed(
        sp.STRATEGY_PROTOCOL_VERSION_V1_4, "untradeable_index", mode="explore"
    )
    assert not sv.is_long_history_dev_tier_allowed(
        sp.STRATEGY_PROTOCOL_VERSION, "untradeable_index", mode="explore"
    )


# ---------------------------------------------------------------------------
# 4. Pooled `v1.4 + v1.5` FDR `m`, `n_trials_lineage`, and per-family
#    `stage1_perf_rejected` audit counting
# ---------------------------------------------------------------------------


def test_v14_v15_pooled_fdr_lineage_and_stage1_rejected_counting() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        db._ensure_schema(conn, memory=True)

        s_spy = _make_spec("SPY", "SPY DD", window=40)
        s_qqq = _make_spec("QQQ", "QQQ DD", window=50)
        s_tlt = _make_spec("TLT", "TLT DD", window=40)
        s_gld = _make_spec("GLD", "GLD DD", window=40)

        fam_eq = "strategy:v14:drawdown:US_EQUITY_BROAD"
        fam_rates = "strategy:v14:drawdown:US_RATES"
        fam_cmdty = "strategy:v14:drawdown:COMMODITIES"

        assert (
            sv.derive_strategy_hypothesis_family(
                s_spy, {}, protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_4
            )
            == sv.derive_strategy_hypothesis_family(
                s_qqq, {}, protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5
            )
            == fam_eq
        )

        # Seed two historical v1.4 rows across two families (US_EQUITY_BROAD & US_RATES).
        store.insert_strategy_trial(
            conn,
            fields=_trial_fields(
                s_spy,
                proto=sp.STRATEGY_PROTOCOL_VERSION_V1_4,
                fam=fam_eq,
                created_at="2026-12-20T00:00:00+00:00",
                lin=_legacy_v14_lineage(s_spy, strat_trials_incl=1),
                p_value=0.04,
            ),
        )
        store.insert_strategy_trial(
            conn,
            fields=_trial_fields(
                s_tlt,
                proto=sp.STRATEGY_PROTOCOL_VERSION_V1_4,
                fam=fam_rates,
                created_at="2026-12-21T00:00:00+00:00",
                lin=_legacy_v14_lineage(s_tlt, strat_trials_incl=1),
                p_value=0.03,
            ),
        )

        # Record 2 global factor_screen audits, 3 per-family stage1_perf_rejected in fam_eq,
        # and 5 unrelated stage1_perf_rejected in fam_rates (must NOT leak into fam_eq).
        for idx in range(2):
            store.record_screening_audit(
                conn,
                created_at="2026-12-22T00:00:00+00:00",
                kind="strategy",
                hypothesis_family="factor_screen:global",
                spec_hash=f"{idx:064x}",
                stage="factor_screen",
                reason="factor test",
            )
        for idx in range(3):
            store.record_screening_audit(
                conn,
                created_at="2026-12-22T00:01:00+00:00",
                kind="strategy",
                hypothesis_family=fam_eq,
                spec_hash=f"{100 + idx:064x}",
                stage="stage1_perf_rejected",
                reason="stage1 eq reject",
            )
        for idx in range(5):
            store.record_screening_audit(
                conn,
                created_at="2026-12-22T00:02:00+00:00",
                kind="strategy",
                hypothesis_family=fam_rates,
                spec_hash=f"{200 + idx:064x}",
                stage="stage1_perf_rejected",
                reason="stage1 rates reject",
            )

        # Now add v1.5 QQQ (same canonical family US_EQUITY_BROAD) and v1.5 GLD (3rd family).
        lin_qqq = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=_spec_json(s_qqq),
            hypothesis_family=fam_eq,
            spec_hash=s_qqq.spec_hash(),
            is_new_first_for_hash=True,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
        )
        assert lin_qqq["strategy_family_trials_incl"] == 2  # pooled: v1.4 SPY + v1.5 QQQ
        assert lin_qqq["factor_screen_trials"] == 2
        assert lin_qqq["stage1_rejected_trials"] == 3  # strictly fam_eq, NOT fam_rates
        assert lin_qqq["n_trials_lineage"] == 2 + 2 + 3

        store.insert_strategy_trial(
            conn,
            fields=_trial_fields(
                s_qqq,
                proto=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
                fam=fam_eq,
                created_at="2026-12-23T00:00:00+00:00",
                lin=lin_qqq,
                p_value=0.02,
            ),
        )

        lin_gld = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=_spec_json(s_gld),
            hypothesis_family=fam_cmdty,
            spec_hash=s_gld.spec_hash(),
            is_new_first_for_hash=True,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
        )
        assert lin_gld["strategy_family_trials_incl"] == 1
        assert lin_gld["factor_screen_trials"] == 2
        assert lin_gld["stage1_rejected_trials"] == 0
        assert lin_gld["n_trials_lineage"] == 3
        store.insert_strategy_trial(
            conn,
            fields=_trial_fields(
                s_gld,
                proto=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
                fam=fam_cmdty,
                created_at="2026-12-24T00:00:00+00:00",
                lin=lin_gld,
                p_value=0.01,
            ),
        )

        # Pooled FDR across v1.4 + v1.5 has m_families == 3 and 2 specs in US_EQUITY_BROAD!
        fdr_rows = store.list_strategy_fdr_registered_trials(
            conn, protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5
        )
        assert len(fdr_rows) == 4
        fdr_inputs = [
            verify_core.FdrTrialInput(
                spec_hash=str(r["spec_hash"]),
                hypothesis_family=str(r["hypothesis_family"]),
                p_value=float(r["p_value"]),
                is_first_for_hash=bool(r["is_first_for_hash"]),
            )
            for r in fdr_rows
        ]
        fdr_res = verify_core.evaluate_simes_bh_fdr(fdr_inputs, alpha=verify_core.FDR_ALPHA)
        assert fdr_res.m_families == 3
        assert fdr_res.families[fam_eq].n_specs == 2
        assert fdr_res.families[fam_rates].n_specs == 1
        assert fdr_res.families[fam_cmdty].n_specs == 1

        # Re-running the SAME v1.4 spec_hash (`s_spy`) on v1.5 keeps chain valid & no FDR reset.
        lin_spy_v15 = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=_spec_json(s_spy),
            hypothesis_family=fam_eq,
            spec_hash=s_spy.spec_hash(),
            is_new_first_for_hash=True,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
        )
        assert lin_spy_v15["strategy_family_trials_incl"] == 2
        assert lin_spy_v15["n_trials_lineage"] == 2 + 2 + 3
        store.insert_strategy_trial(
            conn,
            fields=_trial_fields(
                s_spy,
                proto=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
                fam=fam_eq,
                created_at="2026-12-25T00:00:00+00:00",
                lin=lin_spy_v15,
                p_value=0.04,
            ),
        )

        # Persist a v1.5 promote_check for QQQ using the pooled FDR m=3 and verify chain replay!
        spec_fdr_qqq = fdr_res.specs[s_qqq.spec_hash()]
        lin_qqq_pc = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=_spec_json(s_qqq),
            hypothesis_family=fam_eq,
            spec_hash=s_qqq.spec_hash(),
            is_new_first_for_hash=False,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
            oos_scored_start="2023-01-03",
        )
        store.insert_strategy_trial(
            conn,
            fields=_trial_fields(
                s_qqq,
                proto=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
                fam=fam_eq,
                created_at="2026-12-26T00:00:00+00:00",
                lin=lin_qqq_pc,
                mode="promote_check",
                verdict="promotable",
                p_value=0.02,
                is_first=0,
                fdr_m=fdr_res.m_families,
                fdr_thr=spec_fdr_qqq.within_family_threshold,
                fdr_pass=1 if spec_fdr_qqq.passed else 0,
                oos_pass=1,
                oos_peek_count=1,
                evidence_grade="dev_significant_oos_consistent",
            ),
        )
        conn.commit()

        ok_chain, chain_errs = store.verify_strategy_trial_chain(conn)
        assert ok_chain is True, chain_errs

        # Sibling spec in same canonical family is blocked by family_already_promoted across pool.
        elig_sib = store.evaluate_strategy_promote_eligibility(
            conn,
            engine_version=sp.engine_version_for_spec(s_spy),
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
            spec_hash=s_spy.spec_hash(),
            spec_json=_spec_json(s_spy),
            hypothesis_family=fam_eq,
            data_fingerprint="d" * 64,
            as_of="2026-12-29",
        )
        assert elig_sib.eligible is False
        assert elig_sib.block_code == "family_already_promoted"

        # v1.2 remains untouched by v1.5's factor_screen & stage1_perf_rejected counts.
        lin_v12 = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=_spec_json(s_spy),
            hypothesis_family="strategy:drawdown:EQUITY_SPX",
            spec_hash=s_spy.spec_hash(),
            is_new_first_for_hash=True,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        )
        assert lin_v12["n_trials_lineage"] == 1
        assert "factor_screen_trials" not in lin_v12
        assert "stage1_rejected_trials" not in lin_v12
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 5. CLI Stage-1 `--protocol-version strategy-proto-v1.5` echo & canonical family
# ---------------------------------------------------------------------------


def test_cli_qualify_stage1_protocol_v15_echo_family_and_audit(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # A. Argparse exposes strategy-proto-v1.5 and rejects frozen strategy-proto-v1.4.
    root_p = argparse.ArgumentParser()
    sub_p = root_p.add_subparsers()
    qualify_cli.add_strategies_qualify_subcommand(sub_p, lambda _p: None)
    parsed_v15 = root_p.parse_args(
        ["qualify", "--spec", "x.json", "--protocol-version", "strategy-proto-v1.5"]
    )
    assert parsed_v15.protocol_version == "strategy-proto-v1.5"
    with pytest.raises(SystemExit):
        root_p.parse_args(
            ["qualify", "--spec", "x.json", "--protocol-version", "strategy-proto-v1.4"]
        )

    # B. End-to-end Stage-1 `--db` execution with `--protocol-version strategy-proto-v1.5`:
    #    echoes strategy-proto-v1.5, computes canonical family, logs screening_audit under it,
    #    and feeds directly into v1.5 `n_trials_lineage`.
    db_file = tmp_path / "qualify_v15.sqlite"
    days = _trading_days(900, date(2022, 11, 25))
    conn = db.connect(db_file)
    try:
        store.ensure_instrument(conn, "SPY", "etf", "SPY")
        px = _synthetic_prices(days, start=300.0, drift=0.0002, amp=0.015)
        store.upsert_bars(conn, "SPY", _make_bars(days, px), "test", "2022-11-26T00:00:00Z")
        conn.commit()
    finally:
        conn.close()

    spec = _make_spec("SPY", "CLI Stage1 V15", window=40)
    spec_dir = tmp_path / "specs"
    spec_dir.mkdir()
    spec_file = spec_dir / "spy_dd.json"
    spec_file.write_text(_spec_json(spec), encoding="utf-8")

    # Single-spec Stage-1 rejection with --protocol-version strategy-proto-v1.5
    rc = cli_main(
        [
            "strategies",
            "qualify",
            "--db",
            str(db_file),
            "--spec",
            str(spec_file),
            "--protocol-version",
            "strategy-proto-v1.5",
            "--min-sharpe",
            "99.0",
            "--audit-screening",
            "--format",
            "json",
        ]
    )
    out, err = capsys.readouterr()
    assert rc == 0, err
    env = json.loads(out)
    data = env["data"]
    assert data["stage"] == "prefilter_rejected"
    assert data["protocol_version"] == "strategy-proto-v1.5"
    assert data["hypothesis_family"] == "strategy:v14:drawdown:US_EQUITY_BROAD"
    assert data["screening_audit_recorded"] is True
    assert data["censored_family_screened_count"] == 1

    # Verify screening_audit row and downstream v1.5 lineage accounting.
    conn_ro = db.connect(db_file, readonly=True)
    try:
        assert (
            store.count_screening_audit(
                conn_ro,
                kind="strategy",
                hypothesis_family="strategy:v14:drawdown:US_EQUITY_BROAD",
                stage="stage1_perf_rejected",
            )
            == 1
        )
        lin = store.compute_strategy_lineage_snapshot(
            conn_ro,
            spec_json=_spec_json(spec),
            hypothesis_family="strategy:v14:drawdown:US_EQUITY_BROAD",
            spec_hash=spec.spec_hash(),
            is_new_first_for_hash=True,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
        )
        assert lin["stage1_rejected_trials"] == 1
        assert lin["n_trials_lineage"] == 2
    finally:
        conn_ro.close()

    # Batch Stage-1 also echoes strategy-proto-v1.5 & canonical family.
    rc_batch = cli_main(
        [
            "strategies",
            "qualify",
            "--db",
            str(db_file),
            "--batch",
            str(spec_dir),
            "--protocol-version",
            "strategy-proto-v1.5",
            "--min-sharpe",
            "99.0",
            "--format",
            "json",
        ]
    )
    out_b, err_b = capsys.readouterr()
    assert rc_batch == 0, err_b
    batch_data = json.loads(out_b)["data"]
    assert batch_data["protocol_version"] == "strategy-proto-v1.5"
    assert batch_data["results"][0]["hypothesis_family"] == (
        "strategy:v14:drawdown:US_EQUITY_BROAD"
    )

    # Default (no --protocol-version) stays backward-compatible with v1.3 echo & legacy family.
    rc_def = cli_main(
        [
            "strategies",
            "qualify",
            "--db",
            str(db_file),
            "--spec",
            str(spec_file),
            "--min-sharpe",
            "99.0",
            "--format",
            "json",
        ]
    )
    out_d, err_d = capsys.readouterr()
    assert rc_def == 0, err_d
    def_data = json.loads(out_d)["data"]
    assert def_data["protocol_version"] == "strategy-proto-v1.3"
    assert def_data["hypothesis_family"] == "strategy:drawdown:EQUITY_SPX"
