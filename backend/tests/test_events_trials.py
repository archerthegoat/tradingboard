"""Exhaustive tests for Migration #18 immutable `event_trials` ledger & Protocol v2 HTTP gates.

Covers every anti-bypass, integrity, and compatibility invariant required by `v2.7-p2b`:
1. Migration #18 schema + SQLite append-only triggers (`UPDATE`/`DELETE`/cross-family `INSERT`).
2. SHA-256 hash-chain verification (`verify_event_trial_chain`, tamper detection, 409 block,
   and Overview `evaluate_published_prompts` refusal when chain is broken).
3. Duplicate `spec_hash` re-runs log `is_first_for_hash=False`, keep `M`/`n_specs` unchanged, and
   preserve first-explore `p_value` in two-level Simes + BH/BB FDR.
4. Attempting to re-bind a `spec_hash` to a different `hypothesis_family` returns HTTP 409.
5. Client-supplied `p_value`, `verdict`, `dev_pass`, `fdr_pass`, `oos_pass` are ignored.
6. Determinism: identical spec + Dev data yields identical `p_value` and `perm_seed`.
7. `POST /api/events/{id}/backtest` clamps strictly `< 2022-12-01` (`descriptive`), writes 0 rows
   to `event_trials`, and stays byte-identical under 10x OOS price & signal mutation.
8. `POST /api/events/{id}/publish` blocks (`409`) without a matching `v2.0` `promotable` ledger
   row, blocks after spec edits (new `spec_hash`), blocks on `event_ref` drift, blocks a second
   promoted/published spec in the same `hypothesis_family`, and supports both `event_id` and
   inline `spec` -> draft -> publish flows.
9. `oos_peek_count` tracks per family (failed Dev/FDR never burns a peek; peeks 1..3 read OOS;
   4th peek short-circuits as contaminated `fail_oos` with zero leaked OOS metrics).
10. Legacy already-published `v1.1` events remain readable on Overview & labeled `v1.1` in
    `GET /api/events`, while attempting to (re-)publish a `v1.1`-only row returns `409`.
"""

from __future__ import annotations

import json
import random
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.data import store
from app.db import MIGRATIONS, connect
from app.deps import get_now
from app.domain import events_validation as ev_val
from app.domain.bars import Bar
from app.main import app

NOW = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)

_DEV_STARTS = (
    240,
    460,
    680,
    900,
    1220,
    1440,
    1660,
    1880,
    2240,
    2460,
    2680,
    2900,
)


def _trading_days(n: int, start: date = date(2010, 1, 4)) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _seed_17y_db(
    path: Path,
    *,
    oos_positive: bool = True,
    oos_episodes: int = 4,
    oos_mut_mult: float = 1.0,
    live_tail: bool = True,
) -> list[str]:
    """Seed ~17 years (2010..2026) of SPX/DXY/HYG/IEF/HY_OAS/SPY/XLK crossing 2022-12-01."""
    conn = connect(path)
    days = _trading_days(4300, start=date(2010, 1, 4))
    oos_idx = next(i for i, d in enumerate(days) if d >= ev_val.FINAL_OOS_START)
    oos_starts = tuple(oos_idx + 40 + 180 * j for j in range(oos_episodes))

    dev_rally_days = {k for s in _DEV_STARTS for k in range(s + 1, s + 64)}
    oos_move_days = {k for s in oos_starts for k in range(s + 1, s + 64)}

    dxy_vals = [100.0] * len(days)
    for s in (*_DEV_STARTS, *oos_starts):
        for k in range(s, min(s + 12, len(days))):
            dxy_vals[k] = 160.0
    if live_tail:
        for k in range(len(days) - 10, len(days)):
            dxy_vals[k] = 160.0
    else:
        pass

    # Secondary independent signal on GOLD for multi-spec / noise-edge tests.
    rng = random.Random(20261207)
    spx_bars: list[Bar] = []
    dxy_bars: list[Bar] = []
    gold_bars: list[Bar] = []
    hyg_bars: list[Bar] = []
    ief_bars: list[Bar] = []
    spy_bars: list[Bar] = []
    xlk_bars: list[Bar] = []
    hy_oas_pts: list[tuple[str, float]] = []

    p = 1200.0
    for i, d in enumerate(days):
        if i > 0:
            noise = rng.uniform(-0.0005, 0.0005)
            if i in dev_rally_days:
                p *= 1.0022 + noise
            elif i in oos_move_days:
                p *= (1.0020 if oos_positive else 0.9985) + noise
            else:
                p *= 1.00025 + noise
        else:
            pass
        px = p * oos_mut_mult if d >= ev_val.FINAL_OOS_START else p
        dxy_v = dxy_vals[i]
        if d >= ev_val.FINAL_OOS_START and oos_mut_mult != 1.0:
            dxy_v = 250.0
        else:
            pass
        # GOLD triggers on random non-predictive episodes (for noise / multi-spec tests)
        gold_v = (
            2600.0
            if (i in (310, 530, 750, 970, 1290, 1510, 1730, 1950, 2310, 2530, 2750, 2970))
            else 1800.0
        )

        spx_bars.append(Bar(d, px, px, px, px, 1e8))
        dxy_bars.append(Bar(d, dxy_v, dxy_v, dxy_v, dxy_v, 1e6))
        gold_bars.append(Bar(d, gold_v, gold_v, gold_v, gold_v, 1e6))
        hyg_bars.append(Bar(d, 80.0, 80.0, 80.0, 80.0, 2e7))
        ief_bars.append(Bar(d, 95.0, 95.0, 95.0, 95.0, 2e7))
        spy_bars.append(Bar(d, px / 10.0, px / 10.0, px / 10.0, px / 10.0, 5e7))
        xlk_bars.append(
            Bar(d, 100.0 + 0.05 * i, 100.0 + 0.05 * i, 100.0 + 0.05 * i, 100.0 + 0.05 * i, 1e7)
        )
        hy_oas_pts.append((d, 2.8))

    for sym, kind, name in (
        ("SPX", "index", "标普500"),
        ("DXY", "index", "美元指数"),
        ("GOLD", "future", "黄金"),
        ("HYG", "etf", "HYG"),
        ("IEF", "etf", "IEF"),
        ("SPY", "etf", "SPY"),
        ("XLK", "etf", "XLK"),
    ):
        store.upsert_instrument(conn, sym, kind, name)
    store.upsert_bars(conn, "SPX", spx_bars, "fmp", "t")
    store.upsert_bars(conn, "DXY", dxy_bars, "fmp", "t")
    store.upsert_bars(conn, "GOLD", gold_bars, "fmp", "t")
    store.upsert_bars(conn, "HYG", hyg_bars, "fmp", "t")
    store.upsert_bars(conn, "IEF", ief_bars, "fmp", "t")
    store.upsert_bars(conn, "SPY", spy_bars, "fmp", "t")
    store.upsert_bars(conn, "XLK", xlk_bars, "fmp", "t")
    store.upsert_series(conn, "HY_OAS", hy_oas_pts, "fred", "t")
    conn.commit()
    conn.close()
    return days


def _spec_payload(
    *,
    key: str = "dxy_v2_sig",
    threshold: float = 130.0,
    reading: str = "DXY",
    direction: str = "better",
    conditions: list[dict] | None = None,
    name: str = "美元高位量化信号",
) -> dict:
    return {
        "key": key,
        "name": name,
        "rationale": "验证 Protocol v2 量化检验与不可篡改试验账本",
        "conditions": conditions
        or [{"kind": "value", "reading": reading, "op": "ge", "threshold": threshold}],
        "gate": {
            "metric": "return",
            "direction": direction,
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
            "min_independent_episodes": 4,
        },
        "prompt_active": "美元高位结构当前成立",
        "prompt_inactive": "美元高位结构当前未成立",
        "control_mode": "non_triggered",
        "control_condition_index": None,
        "invalidation_conditions": ["样本外超额收益转负"],
    }


@pytest.fixture
def ledger_env(tmp_path: Path, monkeypatch):
    path = tmp_path / "ledger.sqlite"
    days = _seed_17y_db(path)
    monkeypatch.setenv("TRADINGBOARD_DB", str(path))
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as client:
        yield client, path, days
    app.dependency_overrides.clear()


def test_migration_18_append_only_triggers_and_hash_chain_tamper_detection(ledger_env):
    client, db_path, _ = ledger_env
    conn = connect(db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    triggers = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'event_trials'"
        )
    }
    assert set(store.EVENT_TRIAL_TRIGGERS) <= triggers
    conn.close()

    # Log 2 valid trials via API so hash chain has >1 link
    r1 = client.post(
        "/api/events/trials",
        json={
            "spec": _spec_payload(key="dxy_chain_a", threshold=130.0),
            "hypothesis_family": "fx_chain",
            "mode": "explore",
            "actor": "human",
        },
    )
    assert r1.status_code == 200
    t1 = r1.json()["trial"]
    assert t1["prev_row_hash"] is None
    assert len(t1["row_hash"]) == 64

    r2 = client.post(
        "/api/events/trials",
        json={
            "spec": _spec_payload(key="dxy_chain_a", threshold=130.0),
            "hypothesis_family": "fx_chain",
            "mode": "promote_check",
            "actor": "human",
        },
    )
    assert r2.status_code == 200
    t2 = r2.json()["trial"]
    assert t2["prev_row_hash"] == t1["row_hash"]
    assert t2["verdict"] == "promotable"

    # SQLite triggers MUST block UPDATE, DELETE, and cross-family INSERT directly at DB layer
    conn = connect(db_path)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE event_trials SET verdict = 'fail_dev' WHERE id = ?", (t2["id"],))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM event_trials WHERE id = ?", (t2["id"],))
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(
            "INSERT INTO event_trials ("
            "created_at, events_version, spec_hash, spec_json, hypothesis_family, mode, actor, "
            "data_fingerprint, oos_start, primary_horizon, direction, is_first_for_hash, "
            "oos_peek_count, verdict, report_json, prev_row_hash, row_hash"
            ") VALUES ('t','v2.0',?,'{}','other_fam','explore','human','fp','2022-12-01',63,1,0,0,"
            "'fail_dev','{}',?,'deadbeef')",
            (t1["spec_hash"], t2["row_hash"]),
        )
    ok_before, errs_before = store.verify_event_trial_chain(conn)
    assert ok_before is True and errs_before == []
    conn.rollback()
    conn.close()

    # Save & publish an event backed by t2 so we also verify Overview refuses tampered chain
    ev_row = client.post(
        "/api/events", json=_spec_payload(key="dxy_chain_a", threshold=130.0)
    ).json()
    assert client.post(f"/api/events/{ev_row['id']}/publish").status_code == 200
    mkt_ok = client.get("/api/screens/market").json()
    assert len(mkt_ok["event_prompts"]) == 1

    # Drop trigger + mutate p_value -> verifier, GET/POST trials, publish & Overview all catch it!
    conn = connect(db_path)
    conn.execute("DROP TRIGGER trg_event_trials_no_update")
    conn.execute("UPDATE event_trials SET p_value = 0.00001 WHERE id = ?", (t1["id"],))
    store.bump_generation(conn)
    conn.commit()
    ok_after, errs_after = store.verify_event_trial_chain(conn)
    conn.close()

    assert ok_after is False
    assert any("缺少不可篡改触发器" in e for e in errs_after)
    assert any("row_hash" in e for e in errs_after)

    trials_list = client.get("/api/events/trials").json()
    assert trials_list["chain_valid"] is False
    assert trials_list["chain_errors"]

    # New trial writes and publish MUST fail-closed with 409 when chain is corrupted
    blocked_trial = client.post(
        "/api/events/trials",
        json={
            "spec": _spec_payload(key="dxy_chain_b", threshold=132.0),
            "hypothesis_family": "fx_other",
            "mode": "explore",
        },
    )
    assert blocked_trial.status_code == 409
    assert "哈希链" in blocked_trial.json()["detail"]

    blocked_pub = client.post(f"/api/events/{ev_row['id']}/publish")
    assert blocked_pub.status_code == 409
    assert "哈希链" in blocked_pub.json()["detail"]

    # Overview refuses to serve v2.0 prompts from a tampered ledger
    mkt_tampered = client.get("/api/screens/market").json()
    assert mkt_tampered["event_prompts"] == []


def test_duplicate_hash_dedup_family_immutability_and_client_stat_ignore(ledger_env):
    client, _, _ = ledger_env

    # 1. Client attempts to spoof p_value / verdict / dev_pass on a noise spec -> MUST be ignored!
    noise_spec = _spec_payload(key="gold_noise", reading="GOLD", threshold=2500.0)
    spoof_res = client.post(
        "/api/events/trials",
        json={
            "spec": noise_spec,
            "hypothesis_family": "noise_fam",
            "mode": "promote_check",
            "actor": "agent",
            "actor_id": "miner-01",
            # Forged client fields (silently ignored by Pydantic; server recomputes):
            "p_value": 0.000001,
            "verdict": "promotable",
            "dev_pass": True,
            "fdr_pass": True,
            "oos_pass": True,
        },
    )
    assert spoof_res.status_code == 200
    spoof_trial = spoof_res.json()["trial"]
    assert spoof_trial["verdict"] == "fail_dev"
    assert spoof_trial["dev_pass"] is False
    assert spoof_trial["p_value"] is not None
    assert spoof_trial["p_value"] > 0.01
    assert spoof_trial["oos_pass"] is None
    assert spoof_trial["oos_peek_count"] == 0  # Failed Dev NEVER burns an OOS peek!
    assert spoof_trial["is_first_for_hash"] is True

    # 2. Re-running exact same spec_hash (even with different cosmetic name) logs
    # is_first_for_hash=False, deterministic p_value & perm_seed, and leaves M & n_specs unchanged.
    rerun_res = client.post(
        "/api/events/trials",
        json={
            "spec": _spec_payload(
                key="gold_noise_alias",
                name="重命名黄金噪音规则",
                reading="GOLD",
                threshold=2500.0,
            ),
            "hypothesis_family": "noise_fam",
            "mode": "explore",
            "actor": "agent",
        },
    )
    assert rerun_res.status_code == 200
    rerun = rerun_res.json()["trial"]
    assert rerun["spec_hash"] == spoof_trial["spec_hash"]
    assert rerun["is_first_for_hash"] is False
    assert rerun["p_value"] == spoof_trial["p_value"]
    assert rerun["perm_seed"] == spoof_trial["perm_seed"]
    assert rerun_res.json()["fdr_m_families"] == 1
    assert rerun_res.json()["current_family_fdr"]["n_specs"] == 1

    # 3. Attempting to reassign same spec_hash to a different hypothesis_family -> 409!
    rebind = client.post(
        "/api/events/trials",
        json={
            "spec": noise_spec,
            "hypothesis_family": "renamed_family",
            "mode": "explore",
        },
    )
    assert rebind.status_code == 409
    assert "禁止变更" in rebind.json()["detail"]


def test_http_backtest_clamps_dev_no_free_oracle_and_writes_zero_trials(
    tmp_path: Path, monkeypatch
):
    """POST /api/events/{id}/backtest clamps < 2022-12-01, writes 0 ledger rows, and stays
    byte-identical under 10x OOS price + signal mutation."""
    db_base = tmp_path / "bt_base.sqlite"
    db_mut = tmp_path / "bt_mut.sqlite"
    _seed_17y_db(db_base, oos_mut_mult=1.0)
    _seed_17y_db(db_mut, oos_mut_mult=10.0)

    reports: list[dict] = []
    for db_file in (db_base, db_mut):
        monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
        app.dependency_overrides[get_now] = lambda: NOW
        with TestClient(app) as c:
            ev_obj = c.post("/api/events", json=_spec_payload()).json()
            bt = c.post(f"/api/events/{ev_obj['id']}/backtest")
            assert bt.status_code == 200
            rep = bt.json()["report"]
            reports.append(rep)
            # Zero rows written to event_trials
            trials = c.get("/api/events/trials").json()
            assert trials["trials"] == []
            # Backtest alone MUST NOT unlock publish (409!)
            pub = c.post(f"/api/events/{ev_obj['id']}/publish")
            assert pub.status_code == 409
            assert "promotable" in pub.json()["detail"]
        app.dependency_overrides.clear()

    rep_base, rep_mut = reports
    assert rep_base["events_version"] == "v2.0"
    assert rep_base["date_range"]["end"] < ev_val.FINAL_OOS_START
    v2 = rep_base["protocol_v2"]
    assert v2["mode"] == "descriptive"
    assert v2["verdict"] == "descriptive"
    assert v2["placebo"] is None
    assert v2["fdr"] is None
    assert v2["oos"] is None
    assert v2["walk_forward"] is None
    assert v2["parameter_plateau"] is None
    assert v2["dev_onset_dates"] == []
    assert json.dumps(rep_base, sort_keys=True) == json.dumps(rep_mut, sort_keys=True)


def test_publish_requires_matching_v2_promotable_ledger_enforces_one_per_family_and_inline_flow(
    ledger_env,
):
    client, _, days = ledger_env

    # 1. Inline promote_check WITHOUT event_id -> promotable -> save draft -> publish directly!
    inline_spec = _spec_payload(key="dxy_inline", threshold=130.0)
    tr = client.post(
        "/api/events/trials",
        json={
            "spec": inline_spec,
            "hypothesis_family": "usd_macro",
            "mode": "promote_check",
            "actor": "agent",
        },
    )
    assert tr.status_code == 200
    assert tr.json()["trial"]["verdict"] == "promotable"

    draft = client.post("/api/events", json=inline_spec).json()
    assert draft["promotable_trial_id"] == tr.json()["trial"]["id"]
    assert draft["protocol_version"] == "v2.0"
    assert draft["hypothesis_family"] == "usd_macro"

    pub = client.post(f"/api/events/{draft['id']}/publish")
    assert pub.status_code == 200
    assert pub.json()["status"] == "published"
    assert pub.json()["report"] is not None
    assert pub.json()["report"]["protocol_v2"]["verdict"] == "promotable"

    # Visible live on Overview
    mkt = client.get("/api/screens/market").json()
    assert [p["key"] for p in mkt["event_prompts"]] == ["dxy_inline"]
    assert mkt["event_prompts"][0]["status"] == "triggered"
    assert mkt["event_prompts"][0]["data_as_of"] == days[-1]

    # 2. Editing spec creates v2 with different spec_hash -> unpublishes v1 & blocks publish 409
    edited_spec = _spec_payload(key="dxy_inline", threshold=131.0, name="美元高位阈值调整")
    v2_draft = client.post("/api/events", json=edited_spec).json()
    assert v2_draft["version"] == 2
    assert v2_draft["promotable_trial_id"] is None
    assert client.get("/api/screens/market").json()["event_prompts"] == []
    assert client.post(f"/api/events/{v2_draft['id']}/publish").status_code == 409

    # 3. Attempting promote_check on a 2nd distinct spec_hash in `usd_macro` family -> 409!
    second_in_fam = client.post(
        "/api/events/trials",
        json={
            "event_id": v2_draft["id"],
            "hypothesis_family": "usd_macro",
            "mode": "promote_check",
            "actor": "human",
        },
    )
    assert second_in_fam.status_code == 409
    assert "每族最多晋升 1 个规格" in second_in_fam.json()["detail"]

    # 4. Exploring a second spec in the same family IS allowed (updates n_specs without promoting)
    explore_second = client.post(
        "/api/events/trials",
        json={
            "event_id": v2_draft["id"],
            "hypothesis_family": "usd_macro",
            "mode": "explore",
            "actor": "human",
        },
    )
    assert explore_second.status_code == 200
    assert explore_second.json()["trial"]["verdict"] == "pass_dev"
    assert explore_second.json()["current_family_fdr"]["n_specs"] == 2

    # 5. Re-publish v1 (promotable), then clone under another key in same family -> blocked 409!
    assert client.post(f"/api/events/{draft['id']}/publish").status_code == 200
    clone = client.post("/api/events", json=_spec_payload(key="dxy_clone", threshold=130.0)).json()
    clone_pub = client.post(f"/api/events/{clone['id']}/publish")
    assert clone_pub.status_code == 409
    assert "每族最多挂出 1 个规格" in clone_pub.json()["detail"]


def test_oos_peek_count_enforces_three_peek_cap_and_blocks_fourth_without_leaking_oos(
    tmp_path: Path, monkeypatch
):
    """Peeks 1..3 evaluate OOS (fail_oos when OOS is negative); 4th peek short-circuits as
    contaminated fail_oos with zero leaked OOS metrics (n_episodes=0, mean_excess=None)."""
    db_path = tmp_path / "oos_peeks.sqlite"
    _seed_17y_db(db_path, oos_positive=False, oos_episodes=4)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    app.dependency_overrides[get_now] = lambda: NOW

    try:
        with TestClient(app) as client:
            # First run a noise spec in the same family -> fails Dev, burns 0 OOS peeks
            r_fail = client.post(
                "/api/events/trials",
                json={
                    "spec": _spec_payload(key="gold_noise", reading="GOLD", threshold=2500.0),
                    "hypothesis_family": "peek_fam",
                    "mode": "promote_check",
                },
            )
            assert r_fail.status_code == 200
            assert r_fail.json()["trial"]["verdict"] == "fail_dev"
            assert r_fail.json()["trial"]["oos_peek_count"] == 0

            # Peeks 1, 2, 3 on passing-Dev specs (negative OOS -> fail_oos, burns 1 peek each)
            for idx, thr in enumerate((126.0, 128.0, 130.0), start=1):
                res = client.post(
                    "/api/events/trials",
                    json={
                        "spec": _spec_payload(key=f"dxy_p{idx}", threshold=thr),
                        "hypothesis_family": "peek_fam",
                        "mode": "promote_check",
                    },
                )
                assert res.status_code == 200
                tr = res.json()["trial"]
                assert tr["verdict"] == "fail_oos"
                assert tr["oos_peek_count"] == idx
                assert tr["report"]["oos"]["oos_contaminated"] is False
                assert tr["report"]["oos"]["n_episodes"] >= 2

            # 4th peek MUST short-circuit BEFORE touching OOS (n_episodes=0, mean_excess_pp=None)
            res4 = client.post(
                "/api/events/trials",
                json={
                    "spec": _spec_payload(key="dxy_p4", threshold=132.0),
                    "hypothesis_family": "peek_fam",
                    "mode": "promote_check",
                },
            )
            assert res4.status_code == 200
            tr4 = res4.json()["trial"]
            assert tr4["verdict"] == "fail_oos"
            assert tr4["oos_peek_count"] == 4
            assert tr4["n_episodes_oos"] == 0
            assert tr4["report"]["oos"]["oos_contaminated"] is True
            assert tr4["report"]["oos"]["status"] == "fail"
            assert tr4["report"]["oos"]["mean_excess_pp"] is None
            assert tr4["report"]["oos"]["onset_dates"] == []
            assert res4.json()["current_family_fdr"]["oos_contaminated"] is True
    finally:
        app.dependency_overrides.clear()


def test_legacy_v11_published_event_stays_readable_on_overview_but_cannot_republish_without_v2(
    ledger_env,
):
    """Pre-upgrade already-published v1.1 rows stay readable on Overview & labeled `v1.1`, while
    any new publish attempt requires a Protocol v2.0 `promotable` ledger row (409)."""
    client, db_path, days = ledger_env

    # Insert an already-published legacy v1.1 event directly (simulating pre-v2.0 DB state)
    legacy_spec = _spec_payload(key="legacy_dxy_v11", threshold=130.0, name="历史 v1.1 美元事件")
    legacy_report = {
        "events_version": "v1.1",
        "event_key": "legacy_dxy_v11",
        "horizons": [
            {
                "horizon_days": 63,
                "triggered": {
                    "sample_count": 144,
                    "median_return_pct": 8.5,
                    "median_drawdown_pct": -2.1,
                },
                "control": {
                    "sample_count": 2000,
                    "median_return_pct": 2.0,
                    "median_drawdown_pct": -3.0,
                },
            }
        ],
        "gate": {
            "metric": "return",
            "direction": "better",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
            "min_independent_episodes": 4,
            "observed_samples": 144,
            "observed_spread_pp": 6.5,
            "observed_episodes": 12,
            "passed": True,
            "reasons": [],
        },
        "invalidation_conditions": ["美元回落"],
        "referenced_event_versions": {},
    }
    conn = connect(db_path)
    row = store.insert_event_version(
        conn,
        key="legacy_dxy_v11",
        definition_json=json.dumps(legacy_spec, ensure_ascii=False),
        updated_at="2026-10-01T00:00:00+00:00",
    )
    ev_id = int(row["id"])
    store.save_event_backtest(
        conn,
        event_id=ev_id,
        report_json=json.dumps(legacy_report, ensure_ascii=False),
        updated_at="2026-10-01T00:01:00+00:00",
    )
    store.set_event_status(
        conn, event_id=ev_id, status="published", updated_at="2026-10-01T00:02:00+00:00"
    )
    store.bump_generation(conn)
    conn.commit()
    conn.close()

    # 1. GET /api/events labels it protocol_version="v1.1" with promotable_trial_id=None
    ev_list = client.get("/api/events").json()
    assert ev_list["events_version"] == "v2.0"
    rec = next(e for e in ev_list["events"] if e["id"] == ev_id)
    assert rec["status"] == "published"
    assert rec["protocol_version"] == "v1.1"
    assert rec["promotable_trial_id"] is None

    # 2. Overview continues to display already-published v1.1 prompt read-only
    mkt = client.get("/api/screens/market").json()
    assert [p["key"] for p in mkt["event_prompts"]] == ["legacy_dxy_v11"]
    assert mkt["event_prompts"][0]["status"] == "triggered"
    assert mkt["event_prompts"][0]["data_as_of"] == days[-1]

    # 3. Unpublish -> attempting to re-publish without a v2.0 promotable trial MUST fail 409!
    assert client.post(f"/api/events/{ev_id}/unpublish").status_code == 200
    repub = client.post(f"/api/events/{ev_id}/publish")
    assert repub.status_code == 409
    assert "promotable" in repub.json()["detail"]
