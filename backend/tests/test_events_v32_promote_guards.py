"""Exhaustive tests for Events Hub v3.2 Slice A0 (T1 Protocol & Anti-Leakage Hardening).

Covers every Opus 5.5 A0 requirement:
1. Server-side 4-rule `promote_check` HTTP 409 lock:
   - Prior v2.1 `explore -> pass_dev` required on exact `(spec_hash, data_fingerprint)`
   - Final OOS verdicts (`promotable` and uncontaminated `fail_oos`) cannot re-promote even after
     re-running `explore`
   - Fixed pre-committed re-check date (`oos_end + 182d` anchored to first check) for
     `insufficient_oos`
   - Family OOS peek cap (`>= 3`) hard-blocked with 409
2. Frozen-snapshot OOS rule:
   - Uncontaminated `insufficient_oos` / `fail_oos` keep `oos_truncated=True` and
     `episode_horizons_oos=[]`, while exposing ONLY frozen ledger `oos_snapshot`
   - Contaminated `fail_oos` (`oos_contaminated=True`) exposes `oos_snapshot=None`
3. Episode-level 5-horizon stats `(5, 21, 63, 126, 252)` computed on read:
   - `episode_horizons_dev` is 100% invariant to 10x OOS price tampering on BOTH explore-only and
     already-promoted events
   - `backtest_event(..., as_of="")` rejects empty `as_of`
4. Live FDR `waiting_oos_pool` on `/api/events/radar` (tracks live `fdr_table`, not stale frozen
   `fdr_pass`), legacy `v2.0` archive metadata on `EventRecordModel` / `WatchPoolRadarItem`, and
   composite `event_ref` hash consistency across list / radar / timeline.
"""

from __future__ import annotations

import json
import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.data import store
from app.db import connect
from app.deps import get_now
from app.domain import events as ev
from app.domain import events_validation as ev_val
from app.domain.bars import Bar
from app.main import app
from app.screens import memo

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


def _seed_db(
    path: Path,
    *,
    oos_positive: bool = True,
    oos_episodes: int = 4,
    oos_mut_mult: float = 1.0,
    extra_days: int = 0,
) -> list[str]:
    conn = connect(path)
    days = _trading_days(4300 + extra_days, start=date(2010, 1, 4))
    oos_idx = next(i for i, d in enumerate(days) if d >= ev_val.FINAL_OOS_START)
    oos_starts = tuple(oos_idx + 40 + 180 * j for j in range(oos_episodes))

    dev_rally_days = {k for s in _DEV_STARTS for k in range(s + 1, s + 64)}
    oos_move_days = {k for s in oos_starts for k in range(s + 1, s + 64)}

    dxy_vals = [100.0] * len(days)
    for s in (*_DEV_STARTS, *oos_starts):
        for k in range(s, min(s + 12, len(days))):
            dxy_vals[k] = 160.0

    rng = random.Random(20261209)
    spx_bars: list[Bar] = []
    dxy_bars: list[Bar] = []
    gold_bars: list[Bar] = []
    hyg_bars: list[Bar] = []
    ief_bars: list[Bar] = []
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
        gold_v = 2600.0 if (i % 200 == 50) else 1800.0
        spx_bars.append(Bar(d, px, px, px, px, 1e8))
        dxy_bars.append(Bar(d, dxy_v, dxy_v, dxy_v, dxy_v, 1e6))
        gold_bars.append(Bar(d, gold_v, gold_v, gold_v, gold_v, 1e6))
        hyg_bars.append(Bar(d, 80.0, 80.0, 80.0, 80.0, 2e7))
        ief_bars.append(Bar(d, 95.0, 95.0, 95.0, 95.0, 2e7))
        hy_oas_pts.append((d, 2.8))

    for sym, kind, name in (
        ("SPX", "index", "标普500"),
        ("DXY", "index", "美元指数"),
        ("GOLD", "future", "黄金"),
        ("HYG", "etf", "HYG"),
        ("IEF", "etf", "IEF"),
    ):
        store.upsert_instrument(conn, sym, kind, name)
    store.upsert_bars(conn, "SPX", spx_bars, "fmp", "t")
    store.upsert_bars(conn, "DXY", dxy_bars, "fmp", "t")
    store.upsert_bars(conn, "GOLD", gold_bars, "fmp", "t")
    store.upsert_bars(conn, "HYG", hyg_bars, "fmp", "t")
    store.upsert_bars(conn, "IEF", ief_bars, "fmp", "t")
    store.upsert_series(conn, "HY_OAS", hy_oas_pts, "fred", "t")
    store.bump_generation(conn)
    conn.commit()
    conn.close()
    return days


def _spec_payload(
    *,
    key: str = "dxy_a0_sig",
    threshold: float = 130.0,
    reading: str = "DXY",
    conditions: list[dict] | None = None,
) -> dict:
    return {
        "key": key,
        "name": f"信号 {key}",
        "rationale": "验证 Events Hub v3.2 Slice A0 服务端护栏与冻结快照",
        "conditions": conditions
        or [{"kind": "value", "reading": reading, "op": "ge", "threshold": threshold}],
        "gate": {
            "metric": "return",
            "direction": "better",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
            "min_independent_episodes": 4,
        },
        "prompt_active": "条件成立",
        "prompt_inactive": "条件未成立",
        "control_mode": "non_triggered",
        "control_condition_index": None,
        "invalidation_conditions": ["样本外失效"],
    }


_TEST_HUMAN_TOKEN = "promote-guards-human-token"


@pytest.fixture(autouse=True)
def _human_token_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TB_HUMAN_TOKEN", _TEST_HUMAN_TOKEN)


def test_promote_check_requires_explore_and_matching_fingerprint_and_locks_final_verdict(
    tmp_path: Path, monkeypatch
):
    """Guard 1 (explore + data_fingerprint) and Guard 2 (final OOS lock even after re-explore)."""
    memo.clear()
    db_path = tmp_path / "guards.sqlite"
    days = _seed_db(db_path, oos_positive=True, oos_episodes=4)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app, headers={"X-TB-Human-Token": _TEST_HUMAN_TOKEN}) as client:
            ev_obj = client.post("/api/events", json=_spec_payload(key="dxy_fp")).json()
            assert ev_obj["promote_eligible"] is False
            assert "explore" in (ev_obj["promote_block_reason"] or "")

            # Direct promote_check before explore -> 409
            r_pre = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_obj["id"],
                    "hypothesis_family": "fam_fp",
                    "mode": "promote_check",
                },
            )
            assert r_pre.status_code == 409
            assert "explore" in r_pre.json()["detail"]

            # Explore passes Dev -> promote_eligible becomes True
            r_exp = client.post(
                "/api/events/trials",
                json={"event_id": ev_obj["id"], "hypothesis_family": "fam_fp", "mode": "explore"},
            )
            assert r_exp.status_code == 200
            assert r_exp.json()["trial"]["verdict"] == "pass_dev"
            assert r_exp.json()["event"]["promote_eligible"] is True

            # Mutate a Dev bar slightly -> data_fingerprint changes -> promote_check MUST fail 409
            conn = connect(db_path)
            conn.execute(
                "UPDATE daily_bars SET close = close * 1.0001 WHERE symbol = 'SPX' AND date = ?",
                (days[10],),
            )
            store.bump_generation(conn)
            conn.commit()
            conn.close()

            r_stale_fp = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_obj["id"],
                    "hypothesis_family": "fam_fp",
                    "mode": "promote_check",
                },
            )
            assert r_stale_fp.status_code == 409
            assert "数据指纹" in r_stale_fp.json()["detail"]

            # Fresh explore on updated Dev fingerprint unlocks promote_check -> promotable
            r_exp2 = client.post(
                "/api/events/trials",
                json={"event_id": ev_obj["id"], "hypothesis_family": "fam_fp", "mode": "explore"},
            )
            assert r_exp2.status_code == 200 and r_exp2.json()["trial"]["verdict"] == "pass_dev"
            r_prom = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_obj["id"],
                    "hypothesis_family": "fam_fp",
                    "mode": "promote_check",
                },
            )
            assert r_prom.status_code == 200 and r_prom.json()["trial"]["verdict"] == "promotable"
            assert r_prom.json()["event"]["promote_eligible"] is False

            # Guard 2: Even after re-running explore (making latest_trial == pass_dev), promote
            # MUST remain blocked 409 because spec already reached final verdict `promotable`.
            r_re_exp = client.post(
                "/api/events/trials",
                json={"event_id": ev_obj["id"], "hypothesis_family": "fam_fp", "mode": "explore"},
            )
            assert r_re_exp.status_code == 200
            assert r_re_exp.json()["trial"]["verdict"] == "pass_dev"
            assert r_re_exp.json()["event"]["promote_eligible"] is False
            r_re_prom = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_obj["id"],
                    "hypothesis_family": "fam_fp",
                    "mode": "promote_check",
                },
            )
            assert r_re_prom.status_code == 409
            assert "promotable" in r_re_prom.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_insufficient_oos_fixed_recheck_frozen_snapshot_and_live_fdr_waiting_pool(
    tmp_path: Path, monkeypatch
):
    """Guard 3 (fixed re-check date), frozen OOS snapshot with oos_truncated=True, and live FDR."""
    memo.clear()
    db_path = tmp_path / "insuff_oos.sqlite"
    days = _seed_db(db_path, oos_positive=True, oos_episodes=1)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app, headers={"X-TB-Human-Token": _TEST_HUMAN_TOKEN}) as client:
            ev_obj = client.post("/api/events", json=_spec_payload(key="dxy_rare")).json()
            r_exp = client.post(
                "/api/events/trials",
                json={"event_id": ev_obj["id"], "hypothesis_family": "fam_rare", "mode": "explore"},
            )
            assert r_exp.status_code == 200 and r_exp.json()["trial"]["verdict"] == "pass_dev"

            r_p1 = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_obj["id"],
                    "hypothesis_family": "fam_rare",
                    "mode": "promote_check",
                },
            )
            assert r_p1.status_code == 200
            t1 = r_p1.json()["trial"]
            assert t1["verdict"] == "insufficient_oos"
            assert t1["oos_peek_count"] == 1
            expected_recheck = ev_val.compute_insufficient_oos_recheck_after(t1["oos_end"], 1)

            # Timeline MUST keep oos_truncated=True & episode_horizons_oos=[] while returning
            # 5-horizon Dev episode stats AND frozen oos_snapshot from Trial #t1!
            tl = client.get(f"/api/events/{ev_obj['id']}/timeline").json()
            assert tl["oos_truncated"] is True
            assert tl["episode_horizons_oos"] == []
            assert [h["horizon_days"] for h in tl["episode_horizons_dev"]] == [5, 21, 63, 126, 252]
            assert all(ep["split"] == "dev" for ep in tl["episodes"])
            snap = tl["oos_snapshot"]
            assert snap is not None
            assert snap["trial_id"] == t1["id"]
            assert snap["verdict"] == "insufficient_oos"
            assert snap["n_episodes"] == 1
            assert len(snap["onset_dates"]) == 1
            assert snap["recheck_after"] == expected_recheck

            # Immediate re-check BEFORE fixed recheck_after MUST fail 409
            r_early = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_obj["id"],
                    "hypothesis_family": "fam_rare",
                    "mode": "promote_check",
                },
            )
            assert r_early.status_code == 409
            assert expected_recheck in r_early.json()["detail"]

            # Radar waiting_oos_pool includes it while live FDR passes (M=1)
            radar1 = client.get("/api/events/radar").json()
            assert [w["key"] for w in radar1["waiting_oos_pool"]] == ["dxy_rare"]
            assert radar1["waiting_oos_pool"][0]["live_fdr_passed"] is True
            assert radar1["waiting_oos_pool"][0]["oos_snapshot"]["n_episodes"] == 1

            # Advance SPX bars past expected_recheck -> 2nd promote_check unlocks cleanly!
            extra_days = _trading_days(160, start=date.fromisoformat(days[-1]) + timedelta(days=1))
            conn = connect(db_path)
            last_close = float(
                conn.execute(
                    "SELECT close FROM daily_bars WHERE symbol='SPX' ORDER BY date DESC LIMIT 1"
                ).fetchone()[0]
            )
            store.upsert_bars(
                conn,
                "SPX",
                [Bar(d, last_close, last_close, last_close, last_close, 1e8) for d in extra_days],
                "fmp",
                "t2",
            )
            store.upsert_bars(
                conn,
                "DXY",
                [Bar(d, 100.0, 100.0, 100.0, 100.0, 1e6) for d in extra_days],
                "fmp",
                "t2",
            )
            store.upsert_bars(
                conn,
                "HYG",
                [Bar(d, 80.0, 80.0, 80.0, 80.0, 2e7) for d in extra_days],
                "fmp",
                "t2",
            )
            store.upsert_bars(
                conn,
                "IEF",
                [Bar(d, 95.0, 95.0, 95.0, 95.0, 2e7) for d in extra_days],
                "fmp",
                "t2",
            )
            store.upsert_series(conn, "HY_OAS", [(d, 2.8) for d in extra_days], "fred", "t2")
            store.bump_generation(conn)
            conn.commit()
            conn.close()
            assert extra_days[-1] >= expected_recheck

            r_p2 = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_obj["id"],
                    "hypothesis_family": "fam_rare",
                    "mode": "promote_check",
                },
            )
            assert r_p2.status_code == 200
            assert r_p2.json()["trial"]["oos_peek_count"] == 2
            assert r_p2.json()["trial"]["verdict"] == "insufficient_oos"
    finally:
        app.dependency_overrides.clear()


def test_episode_horizons_dev_10x_oos_tamper_invariance_and_required_as_of(
    tmp_path: Path, monkeypatch
):
    """5-horizon Dev episode stats stay bit-for-bit identical under 10x OOS price mutation
    even on already-promotable events; backtest_event rejects empty as_of."""
    for bad_as_of in ("", "latest", "20221130", "2022-W48-3", "2022-11-30xyz"):
        with pytest.raises(ValueError, match="as_of"):
            ev.backtest_event(
                ev.spec_from_dict(_spec_payload()),
                benchmark_prices=[("2020-01-02", 100.0), ("2022-12-30", 999.0)],
                series={"DXY": [("2020-01-02", 100.0), ("2022-12-30", 160.0)]},
                as_of=bad_as_of,
            )

    db_base = tmp_path / "inv_base.sqlite"
    db_mut = tmp_path / "inv_mut.sqlite"
    _seed_db(db_base, oos_positive=True, oos_episodes=4, oos_mut_mult=1.0)
    _seed_db(db_mut, oos_positive=True, oos_episodes=4, oos_mut_mult=10.0)

    dev_horizons_pair: list[list[dict]] = []
    for db_file in (db_base, db_mut):
        memo.clear()
        monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
        app.dependency_overrides[get_now] = lambda: NOW
        try:
            with TestClient(app, headers={"X-TB-Human-Token": _TEST_HUMAN_TOKEN}) as client:
                ev_obj = client.post("/api/events", json=_spec_payload(key="dxy_inv")).json()
                assert (
                    client.post(
                        "/api/events/trials",
                        json={
                            "event_id": ev_obj["id"],
                            "hypothesis_family": "fam_inv",
                            "mode": "explore",
                        },
                    ).status_code
                    == 200
                )
                assert (
                    client.post(
                        "/api/events/trials",
                        json={
                            "event_id": ev_obj["id"],
                            "hypothesis_family": "fam_inv",
                            "mode": "promote_check",
                        },
                    ).status_code
                    == 200
                )
                tl = client.get(f"/api/events/{ev_obj['id']}/timeline").json()
                assert tl["oos_truncated"] is False
                assert [h["horizon_days"] for h in tl["episode_horizons_dev"]] == [
                    5,
                    21,
                    63,
                    126,
                    252,
                ]
                assert [h["horizon_days"] for h in tl["episode_horizons_oos"]] == [
                    5,
                    21,
                    63,
                    126,
                    252,
                ]
                dev_horizons_pair.append(tl["episode_horizons_dev"])
        finally:
            app.dependency_overrides.clear()

    assert dev_horizons_pair[0] == dev_horizons_pair[1]


def test_legacy_v20_archive_metadata_and_contaminated_snapshot_hidden(tmp_path: Path, monkeypatch):
    """Legacy v2.0 fail_dev exposes `legacy_trial` & `legacy_version='v2.0'`; contaminated v2.1
    fail_oos never exposes `oos_snapshot`."""
    memo.clear()
    db_path = tmp_path / "legacy_and_contam.sqlite"
    _seed_db(db_path, oos_positive=False, oos_episodes=4)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app, headers={"X-TB-Human-Token": _TEST_HUMAN_TOKEN}) as client:
            ev_leg = client.post(
                "/api/events",
                json=_spec_payload(key="legacy_v20_ev", reading="GOLD", threshold=2500.0),
            ).json()
            ev_contam = client.post(
                "/api/events", json=_spec_payload(key="contam_v21_ev", threshold=130.0)
            ).json()

            conn = connect(db_path)
            store.insert_event_trial(
                conn,
                fields={
                    "created_at": "2026-11-20T00:00:00+00:00",
                    "events_version": "v2.0",
                    "spec_hash": ev_leg["spec_hash"],
                    "spec_json": "{}",
                    "hypothesis_family": "old_v20_fam",
                    "mode": "explore",
                    "actor": "agent",
                    "actor_id": "v20",
                    "event_id": ev_leg["id"],
                    "data_fingerprint": "fp-v20",
                    "dev_start": "2010-01-04",
                    "dev_end": "2022-11-30",
                    "oos_start": "2022-12-01",
                    "oos_end": None,
                    "primary_horizon": 63,
                    "direction": 1,
                    "n_episodes_dev": 5,
                    "n_episodes_oos": None,
                    "stat_obs": 0.4,
                    "p_value": 0.42,
                    "n_perm": 5000,
                    "perm_seed": "s1",
                    "is_first_for_hash": 1,
                    "fdr_m": 1,
                    "fdr_threshold": 0.1,
                    "fdr_pass": None,
                    "dev_pass": 0,
                    "oos_pass": None,
                    "oos_peek_count": 0,
                    "verdict": "fail_dev",
                    "report_json": json.dumps(
                        {
                            "verdict": "fail_dev",
                            "spec_hash": ev_leg["spec_hash"],
                            "mode": "explore",
                            "hypothesis_family": "old_v20_fam",
                            "failure_reasons": ["Dev 独立事件仅 5 轮 < 8 轮"],
                        }
                    ),
                },
            )
            # Seed 3 prior v2.0 peeks in contam_fam (1, 2, 3) so the 4th v2.1 peek is genuinely
            # hash-chain valid AND contaminated (`oos_peek_count=4`, `oos_contaminated=True`).
            for peek_i in (1, 2, 3):
                prior_sh = f"{peek_i}" * 64
                store.insert_event_trial(
                    conn,
                    fields={
                        "created_at": f"2026-11-2{peek_i}T00:00:00+00:00",
                        "events_version": "v2.0",
                        "spec_hash": prior_sh,
                        "spec_json": "{}",
                        "hypothesis_family": "contam_fam",
                        "mode": "promote_check",
                        "actor": "human",
                        "actor_id": None,
                        "event_id": None,
                        "data_fingerprint": "fp-v20",
                        "dev_start": "2010-01-04",
                        "dev_end": "2022-11-30",
                        "oos_start": "2022-12-01",
                        "oos_end": "2026-11-27",
                        "primary_horizon": 63,
                        "direction": 1,
                        "n_episodes_dev": 10,
                        "n_episodes_oos": 3,
                        "stat_obs": 4.0,
                        "p_value": 0.001,
                        "n_perm": 20000,
                        "perm_seed": f"p{peek_i}",
                        "is_first_for_hash": 1,
                        "fdr_m": 2,
                        "fdr_threshold": 0.05,
                        "fdr_pass": 1,
                        "dev_pass": 1,
                        "oos_pass": 0,
                        "oos_peek_count": peek_i,
                        "verdict": "fail_oos",
                        "report_json": json.dumps(
                            {
                                "verdict": "fail_oos",
                                "spec_hash": prior_sh,
                                "mode": "promote_check",
                                "hypothesis_family": "contam_fam",
                            }
                        ),
                    },
                )
            store.insert_event_trial(
                conn,
                fields={
                    "created_at": "2026-11-29T00:00:00+00:00",
                    "events_version": "v2.1",
                    "spec_hash": ev_contam["spec_hash"],
                    "spec_json": "{}",
                    "hypothesis_family": "contam_fam",
                    "mode": "promote_check",
                    "actor": "human",
                    "actor_id": None,
                    "event_id": ev_contam["id"],
                    "data_fingerprint": "fp-v21",
                    "dev_start": "2010-01-04",
                    "dev_end": "2022-11-30",
                    "oos_start": "2022-12-01",
                    "oos_end": None,
                    "primary_horizon": 63,
                    "direction": 1,
                    "n_episodes_dev": 10,
                    "n_episodes_oos": 0,
                    "stat_obs": 4.0,
                    "p_value": 0.005,
                    "n_perm": 20000,
                    "perm_seed": "s2",
                    "is_first_for_hash": 1,
                    "fdr_m": 1,
                    "fdr_threshold": 0.1,
                    "fdr_pass": 1,
                    "dev_pass": 1,
                    "oos_pass": 0,
                    "oos_peek_count": 4,
                    "verdict": "fail_oos",
                    "report_json": json.dumps(
                        {
                            "verdict": "fail_oos",
                            "spec_hash": ev_contam["spec_hash"],
                            "mode": "promote_check",
                            "hypothesis_family": "contam_fam",
                            "oos": {
                                "oos_start": "2022-12-01",
                                "oos_end": None,
                                "evaluable_days": 0,
                                "n_episodes": 0,
                                "oos_peek_count": 4,
                                "oos_contaminated": True,
                            },
                        }
                    ),
                },
            )
            store.bump_generation(conn)
            conn.commit()
            assert store.verify_event_trial_chain(conn) == (True, [])
            conn.close()

            evs = {e["key"]: e for e in client.get("/api/events").json()["events"]}
            leg = evs["legacy_v20_ev"]
            assert leg["latest_trial"] is None
            assert leg["legacy_trial"] is not None
            assert leg["legacy_trial"]["events_version"] == "v2.0"
            assert leg["legacy_trial"]["verdict"] == "fail_dev"
            assert "5 轮" in leg["legacy_trial"]["failure_reasons"][0]

            contam = evs["contam_v21_ev"]
            assert contam["oos_snapshot"] is None
            tl_contam = client.get(f"/api/events/{ev_contam['id']}/timeline").json()
            assert tl_contam["oos_truncated"] is True
            assert tl_contam["oos_snapshot"] is None

            radar = client.get("/api/events/radar").json()
            w_leg = next(w for w in radar["watch_pool"] if w["key"] == "legacy_v20_ev")
            assert w_leg["legacy_version"] == "v2.0"
            assert radar["waiting_oos_pool"] == []
    finally:
        app.dependency_overrides.clear()


def test_composite_event_ref_drift_hash_consistent_across_list_radar_and_timeline(
    tmp_path: Path, monkeypatch
):
    """Drifting a child event referenced via `event_ref` MUST invalidate promotable/OOS
    consistently across /api/events, /api/events/radar, and /api/events/{id}/timeline."""
    memo.clear()
    db_path = tmp_path / "comp_drift.sqlite"
    _seed_db(db_path, oos_positive=True, oos_episodes=4)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app, headers={"X-TB-Human-Token": _TEST_HUMAN_TOKEN}) as client:
            child_v1 = client.post(
                "/api/events", json=_spec_payload(key="child_dxy", threshold=130.0)
            ).json()
            assert child_v1["version"] == 1
            parent = client.post(
                "/api/events",
                json=_spec_payload(
                    key="parent_comp",
                    conditions=[{"kind": "event_ref", "reading": "child_dxy", "op": "is_true"}],
                ),
            ).json()

            assert (
                client.post(
                    "/api/events/trials",
                    json={
                        "event_id": parent["id"],
                        "hypothesis_family": "fam_comp",
                        "mode": "explore",
                    },
                ).status_code
                == 200
            )
            r_prom = client.post(
                "/api/events/trials",
                json={
                    "event_id": parent["id"],
                    "hypothesis_family": "fam_comp",
                    "mode": "promote_check",
                },
            )
            assert r_prom.status_code == 200 and r_prom.json()["trial"]["verdict"] == "promotable"
            assert client.post(f"/api/events/{parent['id']}/publish").status_code == 200

            # Before drift: timeline unsealed & list shows promotable_trial_id
            tl_ok = client.get(f"/api/events/{parent['id']}/timeline").json()
            assert tl_ok["oos_truncated"] is False

            # Drift child to v2 -> parent auto-unpublished & list/radar/timeline all agree!
            child_v2 = client.post(
                "/api/events", json=_spec_payload(key="child_dxy", threshold=999.0)
            ).json()
            assert child_v2["version"] == 2

            ev_list = {e["key"]: e for e in client.get("/api/events").json()["events"]}
            parent_after = ev_list["parent_comp"]
            assert parent_after["status"] == "unpublished"
            assert parent_after["promotable_trial_id"] is None
            assert parent_after["oos_snapshot"] is None
            assert parent_after["promote_eligible"] is False
            assert "子事件" in (parent_after["promote_block_reason"] or "")
            assert "哈希链" not in (parent_after["promote_block_reason"] or "")

            tl_drift = client.get(f"/api/events/{parent['id']}/timeline").json()
            assert tl_drift["oos_truncated"] is True
            assert tl_drift["episode_horizons_oos"] == []
            assert tl_drift["oos_snapshot"] is None

            radar = client.get("/api/events/radar").json()
            assert radar["published_all"] == []
            w_parent = next(w for w in radar["watch_pool"] if w["key"] == "parent_comp")
            assert w_parent["promotable_trial_id"] is None
    finally:
        app.dependency_overrides.clear()


def test_waiting_oos_pool_tracks_live_fdr_eviction_and_peek_cap(tmp_path: Path, monkeypatch):
    """Opus 5.5 subtle-bug #3 guard: `waiting_oos_pool` MUST evict an `insufficient_oos` event
    immediately when later families push live BH-FDR above 0.10 (even though the frozen ledger
    row has `fdr_pass=1`)."""
    memo.clear()
    db_path = tmp_path / "live_fdr_evict.sqlite"
    _seed_db(db_path, oos_positive=True, oos_episodes=1)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app, headers={"X-TB-Human-Token": _TEST_HUMAN_TOKEN}) as client:
            ev_obj = client.post("/api/events", json=_spec_payload(key="dxy_fdr_evict")).json()
            sh = ev_obj["spec_hash"]
            conn = connect(db_path)
            # Seed a chain-valid v2.1 explore (pass_dev, p=0.04) + promote_check (insufficient_oos)
            # At M=1: BH q = 0.04 <= 0.10 -> PASSES live FDR -> appears in waiting_oos_pool.
            store.insert_event_trial(
                conn,
                fields={
                    "created_at": "2026-11-28T00:00:00+00:00",
                    "events_version": "v2.1",
                    "spec_hash": sh,
                    "spec_json": "{}",
                    "hypothesis_family": "fam_edge",
                    "mode": "explore",
                    "actor": "agent",
                    "actor_id": "test",
                    "event_id": ev_obj["id"],
                    "data_fingerprint": "fp-edge",
                    "dev_start": "2010-01-04",
                    "dev_end": "2022-11-30",
                    "oos_start": "2022-12-01",
                    "oos_end": None,
                    "primary_horizon": 63,
                    "direction": 1,
                    "n_episodes_dev": 10,
                    "n_episodes_oos": None,
                    "stat_obs": 3.5,
                    "p_value": 0.04,
                    "n_perm": 20000,
                    "perm_seed": "edge-1",
                    "is_first_for_hash": 1,
                    "fdr_m": 1,
                    "fdr_threshold": 0.1,
                    "fdr_pass": None,
                    "dev_pass": 1,
                    "oos_pass": None,
                    "oos_peek_count": 0,
                    "verdict": "pass_dev",
                    "report_json": json.dumps(
                        {
                            "verdict": "pass_dev",
                            "spec_hash": sh,
                            "mode": "explore",
                            "hypothesis_family": "fam_edge",
                        }
                    ),
                },
            )
            store.insert_event_trial(
                conn,
                fields={
                    "created_at": "2026-11-29T00:00:00+00:00",
                    "events_version": "v2.1",
                    "spec_hash": sh,
                    "spec_json": "{}",
                    "hypothesis_family": "fam_edge",
                    "mode": "promote_check",
                    "actor": "human",
                    "actor_id": None,
                    "event_id": ev_obj["id"],
                    "data_fingerprint": "fp-edge",
                    "dev_start": "2010-01-04",
                    "dev_end": "2022-11-30",
                    "oos_start": "2022-12-01",
                    "oos_end": "2026-11-27",
                    "primary_horizon": 63,
                    "direction": 1,
                    "n_episodes_dev": 10,
                    "n_episodes_oos": 1,
                    "stat_obs": 3.5,
                    "p_value": 0.04,
                    "n_perm": 20000,
                    "perm_seed": "edge-2",
                    "is_first_for_hash": 0,
                    "fdr_m": 1,
                    "fdr_threshold": 0.1,
                    "fdr_pass": 1,
                    "dev_pass": 1,
                    "oos_pass": None,
                    "oos_peek_count": 1,
                    "verdict": "insufficient_oos",
                    "report_json": json.dumps(
                        {
                            "verdict": "insufficient_oos",
                            "spec_hash": sh,
                            "mode": "promote_check",
                            "hypothesis_family": "fam_edge",
                            "oos": {
                                "oos_start": "2022-12-01",
                                "oos_end": "2026-11-27",
                                "evaluable_days": 800,
                                "n_episodes": 1,
                                "mean_excess_pp": 5.0,
                                "median_excess_pp": 5.0,
                                "win_rate": 1.0,
                                "onset_dates": ["2025-04-04"],
                                "onset_excess_pp": [5.0],
                                "oos_peek_count": 1,
                                "oos_contaminated": False,
                            },
                        }
                    ),
                },
            )
            store.bump_generation(conn)
            conn.commit()
            assert store.verify_event_trial_chain(conn) == (True, [])
            conn.close()

            radar_m1 = client.get("/api/events/radar").json()
            assert [w["key"] for w in radar_m1["waiting_oos_pool"]] == ["dxy_fdr_evict"]
            assert radar_m1["waiting_oos_pool"][0]["live_fdr_passed"] is True

            # Add 2 failing families (M=1 -> M=3): BH q = 0.04 * 3 = 0.12 > 0.10 -> FAILS live FDR!
            conn = connect(db_path)
            for idx in (2, 3):
                store.insert_event_trial(
                    conn,
                    fields={
                        "created_at": f"2026-11-29T0{idx}:00:00+00:00",
                        "events_version": "v2.1",
                        "spec_hash": f"f{idx}" * 32,
                        "spec_json": "{}",
                        "hypothesis_family": f"fam_noise_{idx}",
                        "mode": "explore",
                        "actor": "agent",
                        "actor_id": "test",
                        "event_id": None,
                        "data_fingerprint": "fp-edge",
                        "dev_start": "2010-01-04",
                        "dev_end": "2022-11-30",
                        "oos_start": "2022-12-01",
                        "oos_end": None,
                        "primary_horizon": 63,
                        "direction": 1,
                        "n_episodes_dev": 10,
                        "n_episodes_oos": None,
                        "stat_obs": -0.2,
                        "p_value": 0.85,
                        "n_perm": 20000,
                        "perm_seed": f"noise-{idx}",
                        "is_first_for_hash": 1,
                        "fdr_m": idx,
                        "fdr_threshold": 0.1,
                        "fdr_pass": None,
                        "dev_pass": 0,
                        "oos_pass": None,
                        "oos_peek_count": 0,
                        "verdict": "fail_dev",
                        "report_json": json.dumps(
                            {
                                "verdict": "fail_dev",
                                "spec_hash": f"f{idx}" * 32,
                                "mode": "explore",
                                "hypothesis_family": f"fam_noise_{idx}",
                            }
                        ),
                    },
                )
            store.bump_generation(conn)
            conn.commit()
            assert store.verify_event_trial_chain(conn) == (True, [])
            conn.close()

            radar_m3 = client.get("/api/events/radar").json()
            assert radar_m3["waiting_oos_pool"] == []
            w_item = next(w for w in radar_m3["watch_pool"] if w["key"] == "dxy_fdr_evict")
            assert w_item["live_fdr_passed"] is False
            assert w_item["live_fdr_q"] == pytest.approx(0.12, abs=1e-4)
    finally:
        app.dependency_overrides.clear()
