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
from concurrent.futures import ThreadPoolExecutor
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


_TEST_HUMAN_TOKEN = "events-trials-human-token"


@pytest.fixture
def ledger_env(tmp_path: Path, monkeypatch):
    path = tmp_path / "ledger.sqlite"
    days = _seed_17y_db(path)
    monkeypatch.setenv("TRADINGBOARD_DB", str(path))
    monkeypatch.setenv("TB_HUMAN_TOKEN", _TEST_HUMAN_TOKEN)
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app, headers={"X-TB-Human-Token": _TEST_HUMAN_TOKEN}) as client:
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

    # SQLite triggers & CHECKs MUST block UPDATE, DELETE, INSERT OR REPLACE, bad prev_hash,
    # invalid p_value/verdict combinations, and cross-family INSERT directly at DB layer.
    conn = connect(db_path)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE event_trials SET verdict = 'fail_dev' WHERE id = ?", (t2["id"],))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM event_trials WHERE id = ?", (t2["id"],))
    # ACT-ON-1 regression: INSERT OR REPLACE targeting tail row MUST abort (even with recursive off)
    with pytest.raises(sqlite3.IntegrityError, match="REPLACE"):
        conn.execute(
            "INSERT OR REPLACE INTO event_trials ("
            "id, created_at, events_version, spec_hash, spec_json, hypothesis_family, mode, actor, "
            "data_fingerprint, oos_start, primary_horizon, direction, p_value, is_first_for_hash, "
            "dev_pass, fdr_pass, oos_pass, oos_peek_count, verdict, report_json, prev_row_hash, "
            "row_hash"
            ") VALUES (?,'t','v2.0',?,'{}','fx_chain','promote_check','human','fp','2022-12-01',"
            "63,1,0.0001,0,1,1,1,1,'promotable','{}',?,?)",
            (t2["id"], t1["spec_hash"], t1["row_hash"], "a" * 64),
        )
    # Explicit gap id MUST abort
    with pytest.raises(sqlite3.IntegrityError, match="explicit id"):
        conn.execute(
            "INSERT INTO event_trials ("
            "id, created_at, events_version, spec_hash, spec_json, hypothesis_family, mode, actor, "
            "data_fingerprint, oos_start, primary_horizon, direction, is_first_for_hash, "
            "oos_peek_count, verdict, report_json, prev_row_hash, row_hash"
            ") VALUES (99,'t','v2.0',?,'{}','fx_chain','explore','human','fp','2022-12-01',"
            "63,1,0,0,'fail_dev','{}',?,?)",
            (t1["spec_hash"], t2["row_hash"], "b" * 64),
        )
    # Bad prev_row_hash MUST abort
    with pytest.raises(sqlite3.IntegrityError, match="hash chain mismatch"):
        conn.execute(
            "INSERT INTO event_trials ("
            "created_at, events_version, spec_hash, spec_json, hypothesis_family, mode, actor, "
            "data_fingerprint, oos_start, primary_horizon, direction, is_first_for_hash, "
            "oos_peek_count, verdict, report_json, prev_row_hash, row_hash"
            ") VALUES ('t','v2.0',?,'{}','fx_chain','explore','human','fp','2022-12-01',"
            "63,1,0,0,'fail_dev','{}',?,?)",
            (t1["spec_hash"], "0" * 64, "c" * 64),
        )
    # CHECK constraint: out-of-range p_value and bogus promotable row MUST abort
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO event_trials ("
            "created_at, events_version, spec_hash, spec_json, hypothesis_family, mode, actor, "
            "data_fingerprint, oos_start, primary_horizon, direction, p_value, is_first_for_hash, "
            "oos_peek_count, verdict, report_json, prev_row_hash, row_hash"
            ") VALUES ('t','v2.0',?,'{}','fx_chain','explore','human','fp','2022-12-01',"
            "63,1,1.5,0,0,'fail_dev','{}',?,?)",
            (t1["spec_hash"], t2["row_hash"], "d" * 64),
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO event_trials ("
            "created_at, events_version, spec_hash, spec_json, hypothesis_family, mode, actor, "
            "data_fingerprint, oos_start, primary_horizon, direction, p_value, is_first_for_hash, "
            "dev_pass, fdr_pass, oos_pass, oos_peek_count, verdict, report_json, prev_row_hash, "
            "row_hash"
            ") VALUES ('t','v2.0',?,'{}','fx_chain','promote_check','human','fp','2022-12-01',"
            "63,1,0.01,0,0,1,1,1,'promotable','{}',?,?)",
            (t1["spec_hash"], t2["row_hash"], "e" * 64),
        )
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(
            "INSERT INTO event_trials ("
            "created_at, events_version, spec_hash, spec_json, hypothesis_family, mode, actor, "
            "data_fingerprint, oos_start, primary_horizon, direction, is_first_for_hash, "
            "oos_peek_count, verdict, report_json, prev_row_hash, row_hash"
            ") VALUES ('t','v2.0',?,'{}','other_fam','explore','human','fp','2022-12-01',63,1,0,0,"
            "'fail_dev','{}',?,?)",
            (t1["spec_hash"], t2["row_hash"], "f" * 64),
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

    # Drop trigger + mutate p_value -> verifier, GET/POST trials, GET /events, publish & Overview
    # all detect tampering gracefully without HTTP 500!
    conn = connect(db_path)
    conn.execute("DROP TRIGGER trg_event_trials_no_update")
    conn.execute("UPDATE event_trials SET p_value = 0.00001 WHERE id = ?", (t1["id"],))
    store.bump_generation(conn)
    conn.commit()
    ok_after, errs_after = store.verify_event_trial_chain(conn)
    conn.close()

    assert ok_after is False
    assert any("缺少防篡改触发器" in e for e in errs_after)
    assert any("row_hash" in e for e in errs_after)

    trials_list_res = client.get("/api/events/trials")
    assert trials_list_res.status_code == 200
    trials_list = trials_list_res.json()
    assert trials_list["chain_valid"] is False
    assert trials_list["chain_errors"]
    assert trials_list["families"] == []

    # GET /api/events must also stay 200 and hide promotable_trial_id when chain is corrupted
    evs_tampered = client.get("/api/events")
    assert evs_tampered.status_code == 200
    ev_after = next(e for e in evs_tampered.json()["events"] if e["id"] == ev_row["id"])
    assert ev_after["promotable_trial_id"] is None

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
    # Also calling promote_check BEFORE explore must be blocked with 409.
    noise_spec = _spec_payload(key="gold_noise", reading="GOLD", threshold=2500.0)
    pre_prom = client.post(
        "/api/events/trials",
        json={"spec": noise_spec, "hypothesis_family": "noise_fam", "mode": "promote_check"},
    )
    assert pre_prom.status_code == 409
    spoof_res = client.post(
        "/api/events/trials",
        json={
            "spec": noise_spec,
            "hypothesis_family": "noise_fam",
            "mode": "explore",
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
        monkeypatch.setenv("TB_HUMAN_TOKEN", _TEST_HUMAN_TOKEN)
        app.dependency_overrides[get_now] = lambda: NOW
        with TestClient(app, headers={"X-TB-Human-Token": _TEST_HUMAN_TOKEN}) as c:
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
    assert rep_base["events_version"] == "v2.1"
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

    # 1. Inline explore -> promote_check WITHOUT event_id -> promotable -> save draft -> publish!
    inline_spec = _spec_payload(key="dxy_inline", threshold=130.0)
    assert (
        client.post(
            "/api/events/trials",
            json={
                "spec": inline_spec,
                "hypothesis_family": "usd_macro",
                "mode": "promote_check",
                "actor": "human",
            },
        ).status_code
        == 409
    )
    exp = client.post(
        "/api/events/trials",
        json={
            "spec": inline_spec,
            "hypothesis_family": "usd_macro",
            "mode": "explore",
            "actor": "agent",
        },
    )
    assert exp.status_code == 200
    assert exp.json()["trial"]["verdict"] == "pass_dev"
    tr = client.post(
        "/api/events/trials",
        json={
            "spec": inline_spec,
            "hypothesis_family": "usd_macro",
            "mode": "promote_check",
            "actor": "human",
        },
    )
    assert tr.status_code == 200
    assert tr.json()["trial"]["verdict"] == "promotable"

    draft = client.post("/api/events", json=inline_spec).json()
    assert draft["promotable_trial_id"] == tr.json()["trial"]["id"]
    assert draft["protocol_version"] == "v2.1"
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
    """Peeks 1..3 evaluate OOS (fail_oos when OOS is negative); 4th peek is hard-blocked with
    HTTP 409 before touching OOS (zero leaked OOS metrics and zero extra ledger contamination)."""
    db_path = tmp_path / "oos_peeks.sqlite"
    _seed_17y_db(db_path, oos_positive=False, oos_episodes=4)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    monkeypatch.setenv("TB_HUMAN_TOKEN", _TEST_HUMAN_TOKEN)
    app.dependency_overrides[get_now] = lambda: NOW

    try:
        with TestClient(app, headers={"X-TB-Human-Token": _TEST_HUMAN_TOKEN}) as client:
            # First run a noise spec in the same family -> fails Dev, burns 0 OOS peeks;
            # attempting promote_check on a failed-Dev spec is blocked with 409.
            noise_spec = _spec_payload(key="gold_noise", reading="GOLD", threshold=2500.0)
            r_fail = client.post(
                "/api/events/trials",
                json={
                    "spec": noise_spec,
                    "hypothesis_family": "peek_fam",
                    "mode": "explore",
                },
            )
            assert r_fail.status_code == 200
            assert r_fail.json()["trial"]["verdict"] == "fail_dev"
            assert r_fail.json()["trial"]["oos_peek_count"] == 0
            r_fail_prom = client.post(
                "/api/events/trials",
                json={
                    "spec": noise_spec,
                    "hypothesis_family": "peek_fam",
                    "mode": "promote_check",
                },
            )
            assert r_fail_prom.status_code == 409

            # Peeks 1, 2, 3 on passing-Dev specs (negative OOS -> fail_oos, burns 1 peek each)
            for idx, thr in enumerate((126.0, 128.0, 130.0), start=1):
                sp = _spec_payload(key=f"dxy_p{idx}", threshold=thr)
                r_exp = client.post(
                    "/api/events/trials",
                    json={"spec": sp, "hypothesis_family": "peek_fam", "mode": "explore"},
                )
                assert r_exp.status_code == 200
                assert r_exp.json()["trial"]["verdict"] == "pass_dev"
                res = client.post(
                    "/api/events/trials",
                    json={"spec": sp, "hypothesis_family": "peek_fam", "mode": "promote_check"},
                )
                assert res.status_code == 200
                tr = res.json()["trial"]
                assert tr["verdict"] == "fail_oos"
                assert tr["oos_peek_count"] == idx
                assert tr["report"]["oos"]["oos_contaminated"] is False
                assert tr["report"]["oos"]["n_episodes"] >= 2

            # 4th spec passes explore, then promote_check MUST be hard-blocked with 409 (0 OOS leak)
            sp4 = _spec_payload(key="dxy_p4", threshold=132.0)
            r_exp4 = client.post(
                "/api/events/trials",
                json={"spec": sp4, "hypothesis_family": "peek_fam", "mode": "explore"},
            )
            assert r_exp4.status_code == 200
            assert r_exp4.json()["trial"]["verdict"] == "pass_dev"
            res4 = client.post(
                "/api/events/trials",
                json={"spec": sp4, "hypothesis_family": "peek_fam", "mode": "promote_check"},
            )
            assert res4.status_code == 409
            assert "额度已用尽" in res4.json()["detail"]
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
    assert ev_list["events_version"] == "v2.1"
    rec = next(e for e in ev_list["events"] if e["id"] == ev_id)
    assert rec["status"] == "published"
    assert rec["protocol_version"] == "v1.1"
    assert rec["promotable_trial_id"] is None

    # 2. Overview continues to display already-published v1.1 prompt read-only
    mkt = client.get("/api/screens/market").json()
    assert [p["key"] for p in mkt["event_prompts"]] == ["legacy_dxy_v11"]
    assert mkt["event_prompts"][0]["status"] == "triggered"
    assert mkt["event_prompts"][0]["data_as_of"] == days[-1]

    # 2b. ACT-ON-3 regression: running a non-promotable v2 trial OR descriptive backtest on the
    # published legacy v1.1 event MUST NOT overwrite its v1.1 report or hide it from Overview!
    bt_legacy = client.post(f"/api/events/{ev_id}/backtest")
    assert bt_legacy.status_code == 200
    assert bt_legacy.json()["event"]["status"] == "published"
    assert bt_legacy.json()["event"]["protocol_version"] == "v1.1"

    exp_legacy = client.post(
        "/api/events/trials",
        json={"event_id": ev_id, "hypothesis_family": "legacy_explore", "mode": "explore"},
    )
    assert exp_legacy.status_code == 200
    assert exp_legacy.json()["trial"]["verdict"] == "pass_dev"
    assert exp_legacy.json()["event"]["status"] == "published"
    assert exp_legacy.json()["event"]["protocol_version"] == "v1.1"
    assert exp_legacy.json()["event"]["report"]["events_version"] == "v1.1"

    mkt_still = client.get("/api/screens/market").json()
    assert [p["key"] for p in mkt_still["event_prompts"]] == ["legacy_dxy_v11"]

    # 3. Unpublish -> attempting to re-publish without a v2.0 promotable trial MUST fail 409!
    assert client.post(f"/api/events/{ev_id}/unpublish").status_code == 200
    repub = client.post(f"/api/events/{ev_id}/publish")
    assert repub.status_code == 409
    assert "promotable" in repub.json()["detail"]


def test_verify_chain_catches_neutered_trigger_tail_truncation_and_forged_fdr_replay(
    tmp_path: Path,
):
    """ACT-ON-2 regressions: neutered same-name trigger, tail deletion (sqlite_sequence > max_id),
    and hash-chained forged promotable row with bogus FDR/peek replay MUST ALL fail verify."""
    # Case A: neutered trigger body with same name
    db_a = tmp_path / "neutered.sqlite"
    conn = connect(db_a)
    conn.execute("DROP TRIGGER trg_event_trials_no_delete")
    conn.execute(
        "CREATE TRIGGER trg_event_trials_no_delete BEFORE DELETE ON event_trials "
        "BEGIN SELECT 1; END"
    )
    conn.commit()
    ok_a, errs_a = store.verify_event_trial_chain(conn)
    conn.close()
    assert ok_a is False
    assert any("触发器定义被修改" in e for e in errs_a)

    # Case B: tail truncation (delete tail row + recreate exact trigger -> sqlite_sequence > max_id)
    db_b = tmp_path / "truncated.sqlite"
    conn = connect(db_b)
    base_fields = {
        "created_at": "2026-11-30T00:00:00+00:00",
        "events_version": "v2.0",
        "spec_hash": "1" * 64,
        "spec_json": "{}",
        "hypothesis_family": "fam_trunc",
        "mode": "explore",
        "actor": "human",
        "actor_id": None,
        "event_id": None,
        "data_fingerprint": "fp",
        "dev_start": "2010-01-04",
        "dev_end": "2022-11-30",
        "oos_start": "2022-12-01",
        "oos_end": None,
        "primary_horizon": 63,
        "direction": 1,
        "n_episodes_dev": 12,
        "n_episodes_oos": None,
        "stat_obs": 2.5,
        "p_value": 0.02,
        "n_perm": 5000,
        "perm_seed": "abcd",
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
                "spec_hash": "1" * 64,
                "mode": "explore",
                "hypothesis_family": "fam_trunc",
            }
        ),
    }
    store.insert_event_trial(conn, fields=base_fields)
    conn.commit()
    assert store.verify_event_trial_chain(conn)[0] is True

    conn.execute("DROP TRIGGER trg_event_trials_no_delete")
    conn.execute("DELETE FROM event_trials WHERE id = 1")
    conn.execute(store.EVENT_TRIAL_TRIGGER_SQL["trg_event_trials_no_delete"])
    conn.commit()
    ok_b, errs_b = store.verify_event_trial_chain(conn)
    conn.close()
    assert ok_b is False
    assert any("sqlite_sequence" in e for e in errs_b)

    # Case C: hash-chained forged promotable row with high p=0.90 claiming fdr_pass=1 -> caught!
    db_c = tmp_path / "forged_fdr.sqlite"
    conn = connect(db_c)
    forged = dict(base_fields)
    forged.update(
        {
            "mode": "promote_check",
            "p_value": 0.90,
            "fdr_m": 1,
            "fdr_threshold": 0.10,
            "fdr_pass": 1,
            "dev_pass": 1,
            "oos_pass": 1,
            "oos_peek_count": 1,
            "verdict": "promotable",
            "report_json": json.dumps(
                {
                    "verdict": "promotable",
                    "spec_hash": "1" * 64,
                    "mode": "promote_check",
                    "hypothesis_family": "fam_trunc",
                }
            ),
        }
    )
    store.insert_event_trial(conn, fields=forged)
    conn.commit()
    ok_c, errs_c = store.verify_event_trial_chain(conn)
    conn.close()
    assert ok_c is False
    assert any("fdr_pass 与重放不一致" in e for e in errs_c)


def test_concurrent_publish_same_family_serializes_under_begin_immediate(ledger_env):
    """ACT-ON-4 regression: concurrent publishes of cloned keys in the same hypothesis_family
    MUST serialize via BEGIN IMMEDIATE so strictly one succeeds (200) and one gets 409."""
    client, _, _ = ledger_env
    spec_a = _spec_payload(key="race_key_a", threshold=130.0)
    spec_b = _spec_payload(key="race_key_b", threshold=130.0)
    exp = client.post(
        "/api/events/trials",
        json={"spec": spec_a, "hypothesis_family": "race_fam", "mode": "explore"},
    )
    assert exp.status_code == 200 and exp.json()["trial"]["verdict"] == "pass_dev"
    tr = client.post(
        "/api/events/trials",
        json={"spec": spec_a, "hypothesis_family": "race_fam", "mode": "promote_check"},
    )
    assert tr.status_code == 200
    assert tr.json()["trial"]["verdict"] == "promotable"

    ev_a = client.post("/api/events", json=spec_a).json()
    ev_b = client.post("/api/events", json=spec_b).json()

    def _pub(eid: int) -> int:
        return client.post(f"/api/events/{eid}/publish").status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_pub, ev_a["id"])
        f2 = pool.submit(_pub, ev_b["id"])
        codes = sorted([f1.result(), f2.result()])

    assert codes == [200, 409]
    mkt = client.get("/api/screens/market").json()
    assert len(mkt["event_prompts"]) == 1


def test_sqlite_typeof_checks_and_exception_safe_chain_verifier_prevent_dos(
    tmp_path: Path, monkeypatch
):
    """Round-2 ACT-ON-2 residual regression:
    1. Migration #18 typeof() & `IS 1` CHECKs reject TEXT-in-int (`oos_peek_count='x'`), BLOBs,
       and `verdict='promotable'` with `dev_pass=NULL` at SQLite DDL layer.
    2. Even on an unconstrained table carrying `oos_peek_count='x'`, BLOB values, or deeply nested
       `report_json`, `verify_event_trial_chain` returns `(False, errors)` without raising and
       HTTP read endpoints stay 200 while writes/publish fail-closed with 409."""
    # Part 1: Migration #18 CHECKs reject type-confusion & NULL-promotable inserts
    db_strict = tmp_path / "strict_types.sqlite"
    conn = connect(db_strict)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO event_trials ("
            "created_at, events_version, spec_hash, spec_json, hypothesis_family, mode, actor, "
            "data_fingerprint, oos_start, primary_horizon, direction, is_first_for_hash, "
            "oos_peek_count, verdict, report_json, prev_row_hash, row_hash"
            ") VALUES ('t','v2.0',?,'{}','fam','explore','human','fp','2022-12-01',63,1,0,"
            "'x','fail_dev','{}',NULL,?)",
            ("1" * 64, "a" * 64),
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO event_trials ("
            "created_at, events_version, spec_hash, spec_json, hypothesis_family, mode, actor, "
            "actor_id, data_fingerprint, oos_start, primary_horizon, direction, "
            "is_first_for_hash, oos_peek_count, verdict, report_json, prev_row_hash, row_hash"
            ") VALUES ('t','v2.0',?,'{}','fam','explore','human',?,'fp','2022-12-01',63,1,0,"
            "0,'fail_dev','{}',NULL,?)",
            ("1" * 64, b"\x00\x01", "b" * 64),
        )
    # 3-valued NULL bypass on promotable (dev_pass=NULL) MUST abort (`dev_pass IS 1`)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO event_trials ("
            "created_at, events_version, spec_hash, spec_json, hypothesis_family, mode, actor, "
            "data_fingerprint, oos_start, primary_horizon, direction, p_value, is_first_for_hash, "
            "dev_pass, fdr_pass, oos_pass, oos_peek_count, verdict, report_json, prev_row_hash, "
            "row_hash"
            ") VALUES ('t','v2.0',?,'{}','fam','promote_check','human','fp','2022-12-01',63,1,"
            "0.001,1,NULL,1,1,1,'promotable','{}',NULL,?)",
            ("1" * 64, "c" * 64),
        )
    conn.close()

    # Part 2: Legacy/corrupted table lacking CHECKs with 'x', BLOB, and deeply nested report_json
    # MUST NOT raise in verify_event_trial_chain or HTTP 500 any API endpoint!
    db_corrupt = tmp_path / "corrupt_types.sqlite"
    _seed_17y_db(db_corrupt)
    conn = connect(db_corrupt)
    conn.execute("DROP TABLE event_trials")
    conn.execute(
        """
        CREATE TABLE event_trials (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT, events_version TEXT, spec_hash TEXT, spec_json TEXT,
            hypothesis_family TEXT, mode TEXT, actor TEXT, actor_id TEXT, event_id INTEGER,
            data_fingerprint TEXT, dev_start TEXT, dev_end TEXT, oos_start TEXT, oos_end TEXT,
            primary_horizon INTEGER, direction INTEGER, n_episodes_dev INTEGER,
            n_episodes_oos INTEGER, stat_obs REAL, p_value REAL, n_perm INTEGER, perm_seed TEXT,
            is_first_for_hash INTEGER, fdr_m INTEGER, fdr_threshold REAL, fdr_pass INTEGER,
            dev_pass INTEGER, oos_pass INTEGER, oos_peek_count INTEGER, verdict TEXT,
            report_json TEXT, prev_row_hash TEXT, row_hash TEXT
        )
        """
    )
    deep_json = "[" * 1500 + "]" * 1500
    conn.execute(
        "INSERT INTO event_trials ("
        "created_at, events_version, spec_hash, spec_json, hypothesis_family, mode, actor, "
        "actor_id, data_fingerprint, oos_start, primary_horizon, direction, is_first_for_hash, "
        "oos_peek_count, verdict, report_json, prev_row_hash, row_hash"
        ") VALUES ('t','v2.0',?,'{}','fam','explore','human',?,'fp','2022-12-01',63,1,0,"
        "'x','fail_dev',?,NULL,?)",
        ("1" * 64, b"\xff\xfe", deep_json, "d" * 64),
    )
    conn.commit()
    ok, errs = store.verify_event_trial_chain(conn)
    conn.close()
    assert ok is False
    assert errs

    monkeypatch.setenv("TRADINGBOARD_DB", str(db_corrupt))
    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app) as client:
            r_evs = client.get("/api/events")
            assert r_evs.status_code == 200
            r_tr = client.get("/api/events/trials")
            assert r_tr.status_code == 200
            assert r_tr.json()["chain_valid"] is False
            r_mkt = client.get("/api/screens/market")
            assert r_mkt.status_code == 200
            assert r_mkt.json()["event_prompts"] == []
            r_post = client.post(
                "/api/events/trials",
                json={"spec": _spec_payload(), "hypothesis_family": "f", "mode": "explore"},
            )
            assert r_post.status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_deep_dict_report_json_depth_bound_prevents_serialization_500(tmp_path: Path, monkeypatch):
    """Round-3 F1 regression: 450-level dict-root report_json (even on a real Migration #18 table
    with valid recomputed SHA-256 hash matching an existing event) MUST be flagged by
    verify_event_trial_chain and never cause PydanticSerializationError HTTP 500 on read routes."""
    db_path = tmp_path / "deep_dict.sqlite"
    _seed_17y_db(db_path)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    monkeypatch.setenv("TB_HUMAN_TOKEN", _TEST_HUMAN_TOKEN)
    app.dependency_overrides[get_now] = lambda: NOW

    try:
        with TestClient(app, headers={"X-TB-Human-Token": _TEST_HUMAN_TOKEN}) as client:
            ev_obj = client.post("/api/events", json=_spec_payload(key="deep_evt")).json()
            spec_hash = ev_obj["spec_hash"]
            assert isinstance(spec_hash, str) and len(spec_hash) == 64

            # Build a 450-level dict-root JSON matching all top-level metadata fields
            nested = '{"a":' * 450 + "1" + "}" * 450
            deep_report_json = (
                f'{{"verdict":"fail_dev","spec_hash":"{spec_hash}",'
                f'"mode":"explore","hypothesis_family":"deep_fam","nest":{nested}}}'
            )
            conn = connect(db_path)
            fields = {
                "created_at": "2026-11-30T00:00:00+00:00",
                "events_version": "v2.1",
                "spec_hash": spec_hash,
                "spec_json": "{}",
                "hypothesis_family": "deep_fam",
                "mode": "explore",
                "actor": "human",
                "actor_id": None,
                "event_id": ev_obj["id"],
                "data_fingerprint": "fp",
                "dev_start": "2010-01-04",
                "dev_end": "2022-11-30",
                "oos_start": "2022-12-01",
                "oos_end": None,
                "primary_horizon": 63,
                "direction": 1,
                "n_episodes_dev": 0,
                "n_episodes_oos": None,
                "stat_obs": None,
                "p_value": None,
                "n_perm": None,
                "perm_seed": None,
                "is_first_for_hash": 0,
                "fdr_m": None,
                "fdr_threshold": None,
                "fdr_pass": None,
                "dev_pass": 0,
                "oos_pass": None,
                "oos_peek_count": 0,
                "verdict": "fail_dev",
                "report_json": deep_report_json,
            }
            store.insert_event_trial(conn, fields=fields)
            conn.commit()
            ok, errs = store.verify_event_trial_chain(conn)
            conn.close()

            assert ok is False
            assert any("嵌套深度超过上限" in e for e in errs)

            # Read endpoints MUST return HTTP 200 (never PydanticSerializationError 500)
            r_trials = client.get("/api/events/trials")
            assert r_trials.status_code == 200
            assert r_trials.json()["chain_valid"] is False
            assert r_trials.json()["trials"] == []

            r_events = client.get("/api/events")
            assert r_events.status_code == 200
            ev_after = next(e for e in r_events.json()["events"] if e["id"] == ev_obj["id"])
            assert ev_after["promotable_trial_id"] is None
            assert ev_after["latest_trial"] is None

            r_mkt = client.get("/api/screens/market")
            assert r_mkt.status_code == 200

            # Write/publish endpoints fail-closed with 409
            assert (
                client.post(
                    "/api/events/trials",
                    json={"spec": _spec_payload(), "hypothesis_family": "f2", "mode": "explore"},
                ).status_code
                == 409
            )
            assert client.post(f"/api/events/{ev_obj['id']}/publish").status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_mixed_v20_and_v21_trial_chain_scopes_fdr_per_version_and_preserves_global_peeks(
    ledger_env,
):
    """Protocol v2.1 ledger must verify mixed v2.0 + v2.1 hash chains cleanly, start a fresh
    v2.1 FDR pool (`fdr_m=1`, `is_first_for_hash=1`), preserve global `oos_peek_count` across
    versions (anti-tamper), and enforce global `spec_hash -> hypothesis_family` immutability."""
    client, db_path, _ = ledger_env
    spec_dict = _spec_payload(key="dxy_mixed_ver", threshold=130.0)
    draft = client.post("/api/events", json=spec_dict).json()
    spec_hash = draft["spec_hash"]
    assert isinstance(spec_hash, str) and len(spec_hash) == 64

    # Seed two legacy v2.0 trials in the append-only hash chain (simulating prior v2.0 archive):
    # - row 1: other legacy family (`legacy_only_fam`) explore
    # - row 2: same spec_hash & `usd_mixed_fam` promote_check with 1 OOS peek consumed
    conn = connect(db_path)
    try:
        store.insert_event_trial(
            conn,
            fields={
                "created_at": "2026-11-29T00:00:00+00:00",
                "events_version": "v2.0",
                "spec_hash": "a" * 64,
                "spec_json": "{}",
                "hypothesis_family": "legacy_only_fam",
                "mode": "explore",
                "actor": "agent",
                "actor_id": "v20-seed",
                "event_id": None,
                "data_fingerprint": "fp-v20",
                "dev_start": "2010-01-04",
                "dev_end": "2022-11-30",
                "oos_start": "2022-12-01",
                "oos_end": None,
                "primary_horizon": 63,
                "direction": 1,
                "n_episodes_dev": 10,
                "n_episodes_oos": None,
                "stat_obs": 0.5,
                "p_value": 0.45,
                "n_perm": 5000,
                "perm_seed": "seed-1",
                "is_first_for_hash": 1,
                "fdr_m": 1,
                "fdr_threshold": 0.10,
                "fdr_pass": None,
                "dev_pass": 0,
                "oos_pass": None,
                "oos_peek_count": 0,
                "verdict": "fail_dev",
                "report_json": json.dumps(
                    {
                        "verdict": "fail_dev",
                        "spec_hash": "a" * 64,
                        "mode": "explore",
                        "hypothesis_family": "legacy_only_fam",
                    }
                ),
            },
        )
        store.insert_event_trial(
            conn,
            fields={
                "created_at": "2026-11-29T01:00:00+00:00",
                "events_version": "v2.0",
                "spec_hash": spec_hash,
                "spec_json": "{}",
                "hypothesis_family": "usd_mixed_fam",
                "mode": "promote_check",
                "actor": "human",
                "actor_id": None,
                "event_id": draft["id"],
                "data_fingerprint": "fp-v20",
                "dev_start": "2010-01-04",
                "dev_end": "2022-11-30",
                "oos_start": "2022-12-01",
                "oos_end": "2026-11-27",
                "primary_horizon": 63,
                "direction": 1,
                "n_episodes_dev": 10,
                "n_episodes_oos": 3,
                "stat_obs": 5.0,
                "p_value": 0.001,
                "n_perm": 20000,
                "perm_seed": "seed-2",
                "is_first_for_hash": 1,
                "fdr_m": 2,
                "fdr_threshold": 0.05,
                "fdr_pass": 1,
                "dev_pass": 1,
                "oos_pass": 0,
                "oos_peek_count": 1,
                "verdict": "fail_oos",
                "report_json": json.dumps(
                    {
                        "verdict": "fail_oos",
                        "spec_hash": spec_hash,
                        "mode": "promote_check",
                        "hypothesis_family": "usd_mixed_fam",
                    }
                ),
            },
        )
        conn.commit()
        ok_pre, errs_pre = store.verify_event_trial_chain(conn)
        assert ok_pre is True, errs_pre
    finally:
        conn.close()

    # 1. Cross-version family immutability MUST still reject changing family for the same spec_hash.
    bad_fam = client.post(
        "/api/events/trials",
        json={
            "event_id": draft["id"],
            "hypothesis_family": "hijacked_fam",
            "mode": "explore",
        },
    )
    assert bad_fam.status_code == 409

    # 2. Running v2.1 explore -> promote_check on the SAME spec_hash & family MUST:
    #    - start a clean v2.1 FDR pool (`fdr_m=1`, `is_first_for_hash=True` on explore)
    #    - carry forward global `oos_peek_count` (1 -> 2, NEVER reset to 1!)
    #    - keep full mixed v2.0 + v2.1 hash chain valid!
    r_exp_v21 = client.post(
        "/api/events/trials",
        json={
            "event_id": draft["id"],
            "hypothesis_family": "usd_mixed_fam",
            "mode": "explore",
            "actor": "human",
        },
    )
    assert r_exp_v21.status_code == 200, r_exp_v21.text
    assert r_exp_v21.json()["trial"]["verdict"] == "pass_dev"
    assert r_exp_v21.json()["trial"]["is_first_for_hash"] is True

    r_v21 = client.post(
        "/api/events/trials",
        json={
            "event_id": draft["id"],
            "hypothesis_family": "usd_mixed_fam",
            "mode": "promote_check",
            "actor": "human",
        },
    )
    assert r_v21.status_code == 200, r_v21.text
    tr_v21 = r_v21.json()["trial"]
    assert tr_v21["events_version"] == "v2.1"
    assert tr_v21["is_first_for_hash"] is False
    assert tr_v21["fdr_m"] == 1
    assert tr_v21["oos_peek_count"] == 2
    assert tr_v21["verdict"] == "promotable"

    # 3. Default GET /api/events/trials shows v2.1 (2 rows); ?events_version=all returns all 4.
    list_v21 = client.get("/api/events/trials").json()
    assert list_v21["chain_valid"] is True
    assert list_v21["events_version"] == "v2.1"
    assert list_v21["fdr_m_families"] == 1
    assert len(list_v21["trials"]) == 2

    list_all = client.get("/api/events/trials", params={"events_version": "all"}).json()
    assert list_all["chain_valid"] is True
    assert len(list_all["trials"]) == 4
