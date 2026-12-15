"""Tests for GET /api/events/{event_id}/timeline (v3.0-p4 Events Hub)."""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.data import store
from app.db import connect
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


def _seed_timeline_db(
    path: Path,
    *,
    oos_mut_mult: float = 1.0,
) -> tuple[list[str], list[float], list[float]]:
    """Seed 2010..2026 synthetic SPX, SMH, DXY, HYG, IEF, HY_OAS crossing FINAL_OOS_START."""
    conn = connect(path)
    days = _trading_days(4300, start=date(2010, 1, 4))
    oos_idx = next(i for i, d in enumerate(days) if d >= ev_val.FINAL_OOS_START)
    oos_starts = tuple(oos_idx + 40 + 180 * j for j in range(4))

    dev_rally_days = {k for s in _DEV_STARTS for k in range(s + 1, s + 64)}
    oos_rally_days = {k for s in oos_starts for k in range(s + 1, s + 64)}

    dxy_vals = [100.0] * len(days)
    for s in (*_DEV_STARTS, *oos_starts):
        for k in range(s, min(s + 10, len(days))):
            dxy_vals[k] = 160.0

    rng = random.Random(20261208)
    spx_bars: list[Bar] = []
    smh_bars: list[Bar] = []
    dxy_bars: list[Bar] = []
    hyg_bars: list[Bar] = []
    ief_bars: list[Bar] = []
    hy_oas_pts: list[tuple[str, float]] = []
    spx_closes: list[float] = []
    smh_closes: list[float] = []

    p_spx = 1200.0
    p_smh = 40.0
    for i, d in enumerate(days):
        if i > 0:
            noise = rng.uniform(-0.0004, 0.0004)
            if i in dev_rally_days:
                p_spx *= 1.0022 + noise
                p_smh *= 1.0036 + noise
            elif i in oos_rally_days:
                p_spx *= 1.0020 + noise
                p_smh *= 1.0032 + noise
            else:
                p_spx *= 1.00025 + noise
                p_smh *= 1.0004 + noise
        else:
            pass
        eff_spx = p_spx * oos_mut_mult if d >= ev_val.FINAL_OOS_START else p_spx
        eff_smh = p_smh * oos_mut_mult if d >= ev_val.FINAL_OOS_START else p_smh
        eff_dxy = dxy_vals[i] * oos_mut_mult if d >= ev_val.FINAL_OOS_START else dxy_vals[i]
        spx_closes.append(eff_spx)
        smh_closes.append(eff_smh)
        spx_bars.append(Bar(d, eff_spx, eff_spx * 1.004, eff_spx * 0.996, eff_spx, 1_000_000))
        smh_bars.append(Bar(d, eff_smh, eff_smh * 1.006, eff_smh * 0.994, eff_smh, 800_000))
        dxy_bars.append(Bar(d, eff_dxy, eff_dxy, eff_dxy, eff_dxy, 0))
        hyg_bars.append(Bar(d, 85.0, 85.5, 84.5, 85.0, 500_000))
        ief_bars.append(Bar(d, 100.0, 100.5, 99.5, 100.0, 500_000))
        hy_oas_pts.append((d, 3.8))

    for sym, kind, name in (
        ("SPX", "index", "标普500"),
        ("SMH", "etf", "半导体 ETF"),
        ("DXY", "index", "美元指数"),
        ("HYG", "etf", "HYG"),
        ("IEF", "etf", "IEF"),
    ):
        store.upsert_instrument(conn, sym, kind, name)
    store.upsert_bars(conn, "SPX", spx_bars, "fmp", "t")
    store.upsert_bars(conn, "SMH", smh_bars, "fmp", "t")
    store.upsert_bars(conn, "DXY", dxy_bars, "fmp", "t")
    store.upsert_bars(conn, "HYG", hyg_bars, "fmp", "t")
    store.upsert_bars(conn, "IEF", ief_bars, "fmp", "t")
    store.upsert_series(conn, "HY_OAS", hy_oas_pts, "fred", "t")
    conn.commit()
    conn.close()
    return days, spx_closes, smh_closes


def _make_client(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    monkeypatch.setenv("TB_HUMAN_TOKEN", "timeline-human-token")
    app.dependency_overrides[get_now] = lambda: NOW
    return TestClient(app, headers={"X-TB-Human-Token": "timeline-human-token"})


def _spec_payload(key: str, *, target_symbol: str = "SPX") -> dict[str, object]:
    return {
        "key": key,
        "name": f"{target_symbol} 美元脉冲信号",
        "rationale": "美元极端跳升后常伴随风险资产均值回归",
        "target_symbol": target_symbol,
        "conditions": [
            {
                "kind": "value",
                "reading": "DXY",
                "op": "ge",
                "threshold": 130.0,
            }
        ],
        "gate": {
            "metric": "return",
            "direction": "better",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
            "min_independent_episodes": 4,
        },
        "prompt_active": "美元处于脉冲高位区间",
        "prompt_inactive": "美元处于常态区间",
        "control_mode": "non_triggered",
        "invalidation_conditions": ["DXY 回落至 110 以下"],
    }


def test_timeline_truncates_oos_for_draft_and_is_invariant_under_oos_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_clean = tmp_path / "clean.sqlite"
    db_mut = tmp_path / "mut.sqlite"
    _seed_timeline_db(db_clean, oos_mut_mult=1.0)
    _seed_timeline_db(db_mut, oos_mut_mult=10.0)

    try:
        client1 = _make_client(db_clean, monkeypatch)
        r_create1 = client1.post("/api/events", json=_spec_payload("dxy_draft_tl"))
        assert r_create1.status_code == 200
        ev1_id = r_create1.json()["id"]
        tl1 = client1.get(f"/api/events/{ev1_id}/timeline")
        assert tl1.status_code == 200
        body1 = tl1.json()

        client2 = _make_client(db_mut, monkeypatch)
        r_create2 = client2.post("/api/events", json=_spec_payload("dxy_draft_tl"))
        assert r_create2.status_code == 200
        ev2_id = r_create2.json()["id"]
        tl2 = client2.get(f"/api/events/{ev2_id}/timeline")
        assert tl2.status_code == 200
        body2 = tl2.json()
    finally:
        app.dependency_overrides.clear()

    assert body1["oos_truncated"] is True
    assert body1["oos_start"] == ev_val.FINAL_OOS_START
    assert body1["target_symbol"] == "SPX"
    assert len(body1["price_series"]) > 500
    assert all(pt["date"] < ev_val.FINAL_OOS_START for pt in body1["price_series"])
    assert len(body1["episodes"]) == len(_DEV_STARTS)
    assert all(ep["split"] == "dev" for ep in body1["episodes"])
    assert body1 == body2


def test_timeline_discloses_oos_after_promotable_and_tracks_smh_target_and_fails_closed_on_tamper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "promo.sqlite"
    days, _spx_closes, smh_closes = _seed_timeline_db(db_path)

    try:
        client = _make_client(db_path, monkeypatch)

        # 404 on unknown event_id
        assert client.get("/api/events/999999/timeline").status_code == 404

        # Create SMH-targeted event
        r_create = client.post(
            "/api/events", json=_spec_payload("smh_dxy_pulse", target_symbol="SMH")
        )
        assert r_create.status_code == 200
        ev_id = r_create.json()["id"]

        # Explore + promote_check -> promotable
        r_exp = client.post(
            "/api/events/trials",
            json={
                "event_id": ev_id,
                "hypothesis_family": "fx_semi_rebound",
                "mode": "explore",
                "actor": "agent",
                "actor_id": "unit-miner",
            },
        )
        assert r_exp.status_code == 200
        assert r_exp.json()["trial"]["verdict"] == "pass_dev"

        # Still truncated after explore-only (not yet promotable)
        tl_after_explore = client.get(f"/api/events/{ev_id}/timeline").json()
        assert tl_after_explore["oos_truncated"] is True

        r_pro = client.post(
            "/api/events/trials",
            json={
                "event_id": ev_id,
                "hypothesis_family": "fx_semi_rebound",
                "mode": "promote_check",
                "actor": "human",
                "actor_id": "unit-reviewer",
            },
        )
        assert r_pro.status_code == 200
        assert r_pro.json()["trial"]["verdict"] == "promotable"

        # Now promotable -> full Dev + OOS timeline on SMH prices
        tl_promo = client.get(f"/api/events/{ev_id}/timeline")
        assert tl_promo.status_code == 200
        body = tl_promo.json()
        assert body["oos_truncated"] is False
        assert body["target_symbol"] == "SMH"
        assert body["as_of"] == days[-1]

        dev_eps = [ep for ep in body["episodes"] if ep["split"] == "dev"]
        oos_eps = [ep for ep in body["episodes"] if ep["split"] == "oos"]
        assert len(dev_eps) == len(_DEV_STARTS)
        assert len(oos_eps) == 4

        # Verify exact SMH entry price and 21d/63d forward return/drawdown match domain formula
        ret21 = ev_val.compute_forward_metrics(smh_closes, 21, "return")
        dd21 = ev_val.compute_forward_metrics(smh_closes, 21, "drawdown")
        ret63 = ev_val.compute_forward_metrics(smh_closes, 63, "return")
        dd63 = ev_val.compute_forward_metrics(smh_closes, 63, "drawdown")
        first_ep = body["episodes"][0]
        first_idx = days.index(first_ep["start_date"])
        assert first_ep["entry_close"] == pytest.approx(round(smh_closes[first_idx], 4))
        assert first_ep["return_21d_pct"] == pytest.approx(round(ret21[first_idx] or 0.0, 2))
        assert first_ep["drawdown_21d_pct"] == pytest.approx(round(dd21[first_idx] or 0.0, 2))
        assert first_ep["return_63d_pct"] == pytest.approx(round(ret63[first_idx] or 0.0, 2))
        assert first_ep["drawdown_63d_pct"] == pytest.approx(round(dd63[first_idx] or 0.0, 2))
        assert first_ep["active_days"] == 10

        # Tamper with event_trials row_hash -> timeline MUST fail closed and re-truncate OOS
        conn = connect(db_path)
        conn.execute("DROP TRIGGER IF EXISTS trg_event_trials_no_update")
        conn.execute("UPDATE event_trials SET row_hash = ? WHERE id = 1", ("0" * 64,))
        conn.commit()
        conn.close()

        tl_tampered = client.get(f"/api/events/{ev_id}/timeline").json()
        assert tl_tampered["oos_truncated"] is True
        assert all(ep["split"] == "dev" for ep in tl_tampered["episodes"])
    finally:
        app.dependency_overrides.clear()


def test_timeline_truncates_oos_when_referenced_child_event_drifts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "drift.sqlite"
    _seed_timeline_db(db_path)

    try:
        client = _make_client(db_path, monkeypatch)

        # Create child event v1
        r_child1 = client.post("/api/events", json=_spec_payload("child_dxy"))
        assert r_child1.status_code == 200

        # Create parent composite event referencing child_dxy
        parent_payload = _spec_payload("parent_comp")
        parent_payload["conditions"] = [
            {"kind": "event_ref", "reading": "child_dxy", "op": "is_true"}
        ]
        r_parent = client.post("/api/events", json=parent_payload)
        assert r_parent.status_code == 200
        parent_id = r_parent.json()["id"]

        # Explore + promote_check parent -> promotable (pins child_dxy v1 in report)
        assert (
            client.post(
                "/api/events/trials",
                json={
                    "event_id": parent_id,
                    "hypothesis_family": "comp_drift_fam",
                    "mode": "explore",
                    "actor": "agent",
                },
            ).json()["trial"]["verdict"]
            == "pass_dev"
        )
        assert (
            client.post(
                "/api/events/trials",
                json={
                    "event_id": parent_id,
                    "hypothesis_family": "comp_drift_fam",
                    "mode": "promote_check",
                    "actor": "human",
                },
            ).json()["trial"]["verdict"]
            == "promotable"
        )

        # Before child drifts -> OOS disclosed
        tl_ok = client.get(f"/api/events/{parent_id}/timeline").json()
        assert tl_ok["oos_truncated"] is False
        assert any(ep["split"] == "oos" for ep in tl_ok["episodes"])

        # Bump child_dxy to v2 (drift!) -> parent timeline MUST fail closed & truncate OOS
        child_v2 = _spec_payload("child_dxy")
        child_v2["conditions"] = [
            {"kind": "value", "reading": "DXY", "op": "ge", "threshold": 135.0}
        ]
        assert client.post("/api/events", json=child_v2).status_code == 200

        tl_drifted = client.get(f"/api/events/{parent_id}/timeline").json()
        assert tl_drifted["oos_truncated"] is True
        assert all(ep["split"] == "dev" for ep in tl_drifted["episodes"])
    finally:
        app.dependency_overrides.clear()
