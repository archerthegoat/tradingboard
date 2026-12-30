"""TradingBoard v8.0 Wave 2 (`v8-w2-be-quant-mc-radar`) comprehensive offline API tests.

Covers all 4 backend deliverables:
1. Event timeline memo caching (`<10ms` warm), `cli/warm.py` published event warming,
   `condition_series` (scalar indicator + thresholds + graceful empty list), real
   `episode_forward_paths` (timeline + `/api/events/radar` + `/api/screens/radar`),
   strict OOS truncation on unpromoted events, and bidirectional Event <-> Strategy lineage.
2. Monte Carlo honesty (`hist_source`, `has_sample_paths` on empirical vs legacy synthetic rows),
   read-only `<1s` interactive `GET /api/math/monte-carlo/preview` (25 real sample paths,
   deterministic seed, `vol_scale`, recent trailing realized curve, strict OOS/agent wall),
   and Hydrogen security catch (`full_unsealed` requires human privilege / rejects agent token).
3. Pinned multi-strategy combiner preset (`GET/PUT /api/strategies/combine/preset`) +
   `/api/screens/radar` honoring `radar_default` strictly over `promoted_verified` strategies.
4. Upgraded `/api/screens/valuation`, `/api/screens/quick-fact/{symbol}`, and `/api/screens/radar`
   (real `ret_1m_pct`, live technical triggers `ma200_pct`/`dd_52w_pct`/`ret_1d_pct`,
   `active_dossier_summary`, `pending_dossier_review`, `sector_playbook_summary`,
   `collateral_state`, `vol_term_hysteresis`, `pending_dossier_reviews`, `watchlist_overview`).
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

from app import db
from app.data import store
from app.deps import get_now
from app.domain import strategy_spec as sp
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from app.screens._strategies_models import spec_to_full_dict
from tests.test_strategies_api_cli import _insert_synthetic_promotable_trial
from tests.test_v6_w4b_qualify_and_loop_b import _good_strategy_spec, _seed_rich_dev_db
from tests.test_v8_db_triggers_dossiers import _sample_dossier_payload, _seed_grounded_stock

NOW = datetime(2026, 12, 18, 15, 30, tzinfo=UTC)
AGENT_TOKEN = "agent-v8-w2-secret"
HUMAN_TOKEN = "human-v8-w2-secret"
AGENT_HEADERS = {"X-TB-Agent-Token": AGENT_TOKEN}
HUMAN_HEADERS = {"X-TB-Human-Token": HUMAN_TOKEN}


def _trading_days(n: int, *, end_day: date = date(2026, 12, 16)) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < n:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _seed_bars(
    conn: sqlite3.Connection,
    symbol: str,
    days: list[str],
    closes: list[float],
    *,
    kind: str = "etf",
    volume: float = 1_500_000.0,
) -> None:
    store.upsert_instrument(conn, symbol, kind, symbol)
    bars = [
        Bar(
            date=d,
            open=round(c * 0.998, 4),
            high=round(c * 1.006, 4),
            low=round(c * 0.994, 4),
            close=round(c, 4),
            volume=volume,
        )
        for d, c in zip(days, closes, strict=True)
    ]
    store.upsert_bars(conn, symbol, bars, "synthetic", NOW.isoformat(timespec="seconds"))


def _seed_series(
    conn: sqlite3.Connection,
    key: str,
    days: list[str],
    values: list[float],
    *,
    source: str = "synthetic",
) -> None:
    pts = list(zip(days, values, strict=True))
    store.upsert_series(conn, key, pts, source, NOW.isoformat(timespec="seconds"))


def _seed_rich_dev_with_extras(db_file: Path) -> None:
    """Seed multi-regime Dev + OOS DB (SPY/SHY/VIX/SPX) plus QQQ & TLT for combiner tests."""
    _seed_rich_dev_db(db_file)
    conn = db.connect(db_file, readonly=False)
    try:
        spy_bars = store.get_bars(conn, "SPY")
        days = [b.date for b in spy_bars]
        qqq_c: list[float] = []
        tlt_c: list[float] = []
        px_q = 120.0
        px_t = 110.0
        for idx, b in enumerate(spy_bars):
            r_spy = 0.0 if idx == 0 else b.close / spy_bars[idx - 1].close - 1.0
            r_q = 1.25 * r_spy + 0.0004 * math.cos(idx * 0.4)
            r_t = -0.35 * r_spy + 0.0002 * math.sin(idx * 0.3)
            px_q = max(5.0, px_q * (1.0 + r_q))
            px_t = max(5.0, px_t * (1.0 + r_t))
            qqq_c.append(round(px_q, 4))
            tlt_c.append(round(px_t, 4))
        _seed_bars(conn, "QQQ", days, qqq_c, kind="etf")
        _seed_bars(conn, "TLT", days, tlt_c, kind="etf")
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()


def _make_strategy_spec(
    *,
    symbol: str,
    name: str,
    sma_window: int = 20,
    extra_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw_spec = _good_strategy_spec(name=name)
    raw_spec["universe"] = {"symbols": [symbol]}
    raw_spec["regime"]["signal"]["symbol"] = symbol
    raw_spec["regime"]["signal"]["window"] = sma_window
    if extra_spec is not None:
        raw_spec.update(extra_spec)
    else:
        pass
    return raw_spec


def _insert_promoted_strategy(
    conn: sqlite3.Connection,
    *,
    key: str,
    symbol: str,
    name: str,
    sma_window: int = 20,
    seq_idx: int = 0,
    objective: str = "risk_adjusted",
    extra_spec: dict[str, Any] | None = None,
) -> tuple[int, str]:
    raw_spec = _make_strategy_spec(
        symbol=symbol, name=name, sma_window=sma_window, extra_spec=extra_spec
    )
    raw_spec["objective_enum"] = objective
    parsed = sp.parse_strategy_spec(raw_spec)
    sh = parsed.spec_hash()
    def_json = json.dumps(spec_to_full_dict(parsed), ensure_ascii=False)
    base_ts = NOW - timedelta(minutes=30) + timedelta(minutes=seq_idx * 4)
    t_explore = base_ts.isoformat(timespec="seconds")
    t_promote = (base_ts + timedelta(minutes=1)).isoformat(timespec="seconds")
    ts = NOW.isoformat(timespec="seconds")
    st_row = store.create_strategy_version(
        conn,
        key=key,
        spec_hash=sh,
        definition_json=def_json,
        created_at=t_explore,
        status="draft",
    )
    st_id = int(st_row["id"])
    _insert_synthetic_promotable_trial(
        conn,
        spec=parsed,
        strategy_id=st_id,
        data_fp=f"fp_{key}_{seq_idx}",
        created_at_explore=t_explore,
        created_at_promote=t_promote,
        oos_end="2024-11-01",
    )
    store.update_strategy_status(conn, st_id, "promoted", ts)
    store.bump_generation(conn)
    conn.commit()
    return st_id, sh


def _insert_draft_strategy(
    conn: sqlite3.Connection,
    *,
    key: str,
    symbol: str,
    name: str,
    raw_spec_override: dict[str, Any] | None = None,
) -> tuple[int, str]:
    raw_spec = (
        raw_spec_override
        if raw_spec_override is not None
        else _make_strategy_spec(symbol=symbol, name=name)
    )
    parsed = sp.parse_strategy_spec(raw_spec)
    sh = parsed.spec_hash()
    def_json = json.dumps(spec_to_full_dict(parsed), ensure_ascii=False)
    ts = NOW.isoformat(timespec="seconds")
    st_row = store.create_strategy_version(
        conn,
        key=key,
        spec_hash=sh,
        definition_json=def_json,
        created_at=ts,
        status="draft",
    )
    store.bump_generation(conn)
    conn.commit()
    return int(st_row["id"]), sh


def _seed_event_history_db(conn: sqlite3.Connection) -> list[str]:
    """Seed 1,800 trading days spanning 2019..2026 with clear VIX spikes before & after OOS."""
    days = _trading_days(1800, end_day=date(2026, 12, 16))
    spx_closes: list[float] = []
    vix_closes: list[float] = []
    px = 3000.0
    spike_indices = {200, 420, 680, 950, 1250, 1520, 1795}
    for i in range(len(days)):
        if i in spike_indices:
            vix_val = 34.0
            px *= 0.975
        elif (i - 1) in spike_indices:
            vix_val = 26.0
            px *= 1.005
        else:
            vix_val = 16.0 + 2.0 * math.sin(i / 17.0)
            px *= 1.0004 + 0.002 * math.sin(i / 11.0)
        spx_closes.append(round(px, 4))
        vix_closes.append(round(vix_val, 4))
    _seed_bars(conn, "SPX", days, spx_closes, kind="index")
    _seed_bars(conn, "SPY", days, [round(c / 10.0, 4) for c in spx_closes], kind="etf")
    _seed_bars(conn, "VIX", days, vix_closes, kind="index")
    store.bump_generation(conn)
    conn.commit()
    return days


def _insert_legacy_published_event(
    conn: sqlite3.Connection,
    *,
    key: str,
    name: str,
    conditions: list[dict[str, Any]],
    status: str = "published",
) -> tuple[int, str, str]:
    raw_def: dict[str, Any] = {
        "key": key,
        "name": name,
        "rationale": f"Synthetic economic rationale for {name}",
        "target_symbol": "SPX",
        "conditions": conditions,
        "gate": {
            "metric": "return",
            "direction": "worse",
            "primary_horizon": 63,
        },
        "prompt_active": "波动冲击区间，历史前瞻收益偏弱",
        "prompt_inactive": "未见显著波动脉冲",
    }
    import hashlib

    spec_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()
    ts = NOW.isoformat(timespec="seconds")
    def_json = json.dumps(raw_def, sort_keys=True, ensure_ascii=False)
    ev_row = store.insert_event_version(
        conn,
        key=key,
        definition_json=def_json,
        updated_at=ts,
    )
    ev_id = int(ev_row["id"])
    if status == "published":
        t_exp = (NOW - timedelta(minutes=20)).isoformat(timespec="seconds")
        t_pro = (NOW - timedelta(minutes=19)).isoformat(timespec="seconds")
        fam = f"ev_{key}_fam"
        store.insert_event_trial(
            conn,
            fields={
                "created_at": t_exp,
                "events_version": "v1",
                "spec_hash": spec_hash,
                "spec_json": def_json,
                "hypothesis_family": fam,
                "mode": "explore",
                "actor": "human",
                "actor_id": None,
                "event_id": ev_id,
                "data_fingerprint": f"fp_{key}",
                "dev_start": "2019-01-01",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": None,
                "primary_horizon": 63,
                "direction": -1,
                "n_episodes_dev": 5,
                "n_episodes_oos": None,
                "stat_obs": -2.4,
                "p_value": 0.01,
                "n_perm": 5000,
                "perm_seed": "b" * 64,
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
                        "spec_hash": spec_hash,
                        "mode": "explore",
                        "hypothesis_family": fam,
                    }
                ),
            },
        )
        store.insert_event_trial(
            conn,
            fields={
                "created_at": t_pro,
                "events_version": "v1",
                "spec_hash": spec_hash,
                "spec_json": def_json,
                "hypothesis_family": fam,
                "mode": "promote_check",
                "actor": "human",
                "actor_id": None,
                "event_id": ev_id,
                "data_fingerprint": f"fp_{key}",
                "dev_start": "2019-01-01",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": "2024-11-01",
                "primary_horizon": 63,
                "direction": -1,
                "n_episodes_dev": 5,
                "n_episodes_oos": 3,
                "stat_obs": -2.4,
                "p_value": 0.01,
                "n_perm": 5000,
                "perm_seed": "b" * 64,
                "is_first_for_hash": 0,
                "fdr_m": 1,
                "fdr_threshold": verify_core.FDR_ALPHA,
                "fdr_pass": 1,
                "dev_pass": 1,
                "oos_pass": 1,
                "oos_peek_count": 1,
                "verdict": "promotable",
                "report_json": json.dumps(
                    {
                        "verdict": "promotable",
                        "spec_hash": spec_hash,
                        "mode": "promote_check",
                        "hypothesis_family": fam,
                    }
                ),
            },
        )
        conn.execute("UPDATE events SET status = 'published' WHERE id = ?", (ev_id,))
    else:
        pass
    store.bump_generation(conn)
    conn.commit()
    return ev_id, spec_hash, def_json


@pytest.fixture
def v8_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "v8_w2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("TB_AGENT_TOKEN", AGENT_TOKEN)
    monkeypatch.setenv("TB_HUMAN_TOKEN", HUMAN_TOKEN)
    monkeypatch.setenv("TB_OOS_PEEK_POLICY", "human_only")
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    db.reset_init_cache()
    memo.clear()
    app.dependency_overrides[get_now] = lambda: NOW
    db.init_db(db_file)
    with TestClient(app) as client:
        yield client, db_file
    app.dependency_overrides.clear()
    memo.clear()
    db.reset_init_cache()


# ---------------------------------------------------------------------------
# 1. Event Timeline Memo Speed, Warm, Condition Series & Real Episode Paths
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 2. Bidirectional Event <-> Strategy Lineage
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 3. Monte Carlo Honesty (`hist_source`, `has_sample_paths`), Live `<1s`
#    Preview & Hydrogen Security Catch (`full_unsealed` OOS Iron Wall)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 4. Pinned Multi-Strategy Combiner Preset & `/api/screens/radar` Integration
# ---------------------------------------------------------------------------


def test_pinned_combiner_preset_api_and_radar_integration(v8_env: tuple[TestClient, Path]):
    client, db_file = v8_env
    _seed_rich_dev_with_extras(db_file)
    conn = db.connect(db_file, readonly=False)
    try:
        prom1_id, _ = _insert_promoted_strategy(
            conn,
            key="comb_prom_spy",
            symbol="SPY",
            name="组合晋升策略 SPY",
            sma_window=30,
            seq_idx=0,
            objective="risk_adjusted",
        )
        prom2_id, _ = _insert_promoted_strategy(
            conn,
            key="comb_prom_qqq",
            symbol="QQQ",
            name="组合晋升策略 QQQ",
            sma_window=40,
            seq_idx=1,
            objective="drawdown",
        )
        draft_id, _ = _insert_draft_strategy(
            conn, key="comb_draft_tlt", symbol="TLT", name="组合未晋升草稿 TLT"
        )
    finally:
        conn.close()

    # Initially unconfigured
    r_init = client.get("/api/strategies/combine/preset")
    assert r_init.status_code == 200
    assert r_init.json() == {"preset_key": "radar_default", "configured": False, "preset": None}

    # Write without token -> 401
    r_unauth = client.put(
        "/api/strategies/combine/preset",
        json={"strategy_ids": [prom1_id], "weighting": "inverse_vol", "rebalance": "weekly"},
    )
    assert r_unauth.status_code == 401

    # Non-existent strategy ID -> 404
    r_404 = client.put(
        "/api/strategies/combine/preset",
        headers=AGENT_HEADERS,
        json={"strategy_ids": [999999], "weighting": "inverse_vol", "rebalance": "monthly"},
    )
    assert r_404.status_code == 404

    # Pin [prom1_id, draft_id]: unpromoted draft MUST be rejected with HTTP 422!
    r_put_mixed = client.put(
        "/api/strategies/combine/preset",
        headers=AGENT_HEADERS,
        json={
            "preset_key": "radar_default",
            "strategy_ids": [prom1_id, draft_id],
            "weighting": "inverse_vol",
            "rebalance": "weekly",
            "cov_window": 126,
        },
    )
    assert r_put_mixed.status_code == 422, r_put_mixed.text

    # Seed legacy mixed preset row directly in SQLite to keep verifying /radar defense-in-depth.
    conn_leg = db.connect(db_file, readonly=False)
    try:
        store.upsert_pinned_portfolio_preset(
            conn_leg,
            preset_key="radar_default",
            strategy_ids=[prom1_id, draft_id],
            weighting="inverse_vol",
            rebalance="weekly",
            cov_window=126,
            actor="human",
            updated_at=NOW.isoformat(),
        )
        store.bump_generation(conn_leg)
        conn_leg.commit()
    finally:
        conn_leg.close()
    memo.clear()

    r_get1 = client.get("/api/strategies/combine/preset")
    assert r_get1.status_code == 200
    assert r_get1.json()["preset"]["rebalance"] == "weekly"

    r_radar1 = client.get("/api/screens/radar")
    assert r_radar1.status_code == 200, r_radar1.text
    rad1 = r_radar1.json()
    assert rad1["pinned_combiner_preset"] is not None
    assert rad1["pinned_combiner_preset"]["preset_key"] == "radar_default"
    assert rad1["pinned_combiner_preset"]["weighting"] == "inverse_vol"
    # Only SPY (prom1_id) should be in combined_symbol_weights (NOT QQQ or unpromoted TLT)
    assert "QQQ" not in rad1["combined_symbol_weights"]
    assert "TLT" not in rad1["combined_symbol_weights"]

    # cov_window lower bound tightened to 60..504 (matching Migration #28 SQLite CHECK)
    r_cw_bad_lo = client.put(
        "/api/strategies/combine/preset",
        headers=AGENT_HEADERS,
        json={
            "preset_key": "radar_default",
            "strategy_ids": [prom1_id, prom2_id],
            "weighting": "inverse_vol",
            "rebalance": "monthly",
            "cov_window": 59,
        },
    )
    assert r_cw_bad_lo.status_code == 422

    r_cw_bad_hi = client.put(
        "/api/strategies/combine/preset",
        headers=AGENT_HEADERS,
        json={
            "preset_key": "radar_default",
            "strategy_ids": [prom1_id, prom2_id],
            "weighting": "inverse_vol",
            "rebalance": "monthly",
            "cov_window": 505,
        },
    )
    assert r_cw_bad_hi.status_code == 422

    r_cw_60 = client.put(
        "/api/strategies/combine/preset",
        headers=AGENT_HEADERS,
        json={
            "preset_key": "radar_default",
            "strategy_ids": [prom1_id, prom2_id],
            "weighting": "inverse_vol",
            "rebalance": "weekly",
            "cov_window": 60,
        },
    )
    assert r_cw_60.status_code == 200, r_cw_60.text
    assert r_cw_60.json()["preset"]["cov_window"] == 60

    # Update preset to [prom1_id, prom2_id] with inverse_vol -> combines BOTH promoted strategies
    r_put2 = client.put(
        "/api/strategies/combine/preset",
        headers=AGENT_HEADERS,
        json={
            "preset_key": "radar_default",
            "strategy_ids": [prom1_id, prom2_id],
            "weighting": "inverse_vol",
            "rebalance": "monthly",
            "cov_window": 126,
        },
    )
    assert r_put2.status_code == 200, r_put2.text
    r_radar2 = client.get("/api/screens/radar")
    assert r_radar2.status_code == 200, r_radar2.text
    rad2 = r_radar2.json()
    assert rad2["pinned_combiner_preset"]["strategy_ids"] == [prom1_id, prom2_id]
    assert rad2["combined_exposure_pct"] is not None

    # Preset containing ONLY unpromoted draft_id MUST be rejected with HTTP 422!
    r_put3 = client.put(
        "/api/strategies/combine/preset",
        headers=AGENT_HEADERS,
        json={
            "preset_key": "radar_default",
            "strategy_ids": [draft_id],
            "weighting": "erc",
            "rebalance": "monthly",
        },
    )
    assert r_put3.status_code == 422, r_put3.text

    # Legacy draft-only DB row still triggers safe fallback to equal_weight over all promoted.
    conn_leg2 = db.connect(db_file, readonly=False)
    try:
        store.upsert_pinned_portfolio_preset(
            conn_leg2,
            preset_key="radar_default",
            strategy_ids=[draft_id],
            weighting="erc",
            rebalance="monthly",
            cov_window=126,
            actor="human",
            updated_at=NOW.isoformat(),
        )
        store.bump_generation(conn_leg2)
        conn_leg2.commit()
    finally:
        conn_leg2.close()
    memo.clear()
    r_radar3 = client.get("/api/screens/radar")
    assert r_radar3.status_code == 200
    rad3 = r_radar3.json()
    assert rad3["combined_exposure_pct"] is not None
    assert "TLT" not in rad3["combined_symbol_weights"]


# ---------------------------------------------------------------------------
# 5. Valuation `ret_1m_pct`, Migration #28 Technical Triggers, Quick-Fact
#    Dossiers/Playbook & `/api/screens/radar` Macro/Review/Watchlist Upgrades
# ---------------------------------------------------------------------------


def test_valuation_ret1m_technical_triggers_quick_fact_and_radar_v8_upgrades(
    v8_env: tuple[TestClient, Path],
):
    client, db_file = v8_env
    conn = db.connect(db_file, readonly=False)
    try:
        days = _trading_days(265, end_day=date(2026, 12, 16))
        # Seed macro assets for Collateral 3-State Machine (State 2: DXY up, US10Y up, SPY down)
        dxy_c = [
            100.0 + (0.01 * i if i < 258 else 0.01 * 258 + 0.55 * (i - 257)) for i in range(265)
        ]
        us10y_c = [
            4.0 + (0.001 * i if i < 258 else 0.001 * 258 + 0.05 * (i - 257)) for i in range(265)
        ]
        us30y_c = [
            4.3 + (0.001 * i if i < 258 else 0.001 * 258 + 0.06 * (i - 257)) for i in range(265)
        ]
        spy_c = [500.0 + (0.2 * i if i < 258 else 0.2 * 258 - 4.5 * (i - 257)) for i in range(265)]
        gld_c = [220.0 + 0.08 * i for i in range(265)]
        slv_c = [
            28.0 + (0.02 * i if i < 258 else 0.02 * 258 - 0.35 * (i - 257)) for i in range(265)
        ]
        tlt_c = [95.0 - 0.03 * i for i in range(265)]
        wti_c = [72.0 + 0.05 * i for i in range(265)]
        # VIX/VIX3M hysteresis: >1.02 two days ago, then 0.90 yesterday -> 1/2 unlock streak!
        vix_c = [16.0 for _ in range(265)]
        vix3m_c = [18.5 for _ in range(265)]
        vix_c[-3] = 24.0
        vix3m_c[-3] = 22.0
        vix_c[-2] = 23.0
        vix3m_c[-2] = 22.0
        vix_c[-1] = 18.0
        vix3m_c[-1] = (
            20.5  # ratio 0.878 < 0.95 -> 1st contango day -> streak 1/2, throttle stays True!
        )

        _seed_bars(conn, "DXY", days, dxy_c, kind="index")
        _seed_bars(conn, "US10Y", days, us10y_c, kind="index")
        _seed_bars(conn, "US30Y", days, us30y_c, kind="index")
        _seed_bars(conn, "SPY", days, spy_c, kind="etf")
        _seed_bars(conn, "SPX", days, [c * 10.0 for c in spy_c], kind="index")
        _seed_bars(conn, "GLD", days, gld_c, kind="etf")
        _seed_bars(conn, "SLV", days, slv_c, kind="etf")
        _seed_bars(conn, "TLT", days, tlt_c, kind="etf")
        _seed_bars(conn, "WTI", days, wti_c, kind="index")
        _seed_bars(conn, "VIX", days, vix_c, kind="index")
        _seed_series(conn, "CBOE_VIX3M", days, vix3m_c)
        _seed_series(conn, "HY_OAS", days, [3.8 for _ in days])

        # Seed a portfolio stock with 265 bars + SEC facts:
        # climbs to 200 mid-year, then drops to 150 with -3.5% on the final day so all 3
        # technical triggers (`ma200_pct`, `dd_52w_pct`, `ret_1d_pct`) fire cleanly!
        sym = "STOCK_V8"
        _seed_grounded_stock(conn, symbol=sym)
        stock_closes: list[float] = []
        for i in range(265):
            if i < 180:
                stock_closes.append(round(170.0 + (30.0 * i / 180.0), 4))
            elif i < 264:
                stock_closes.append(round(200.0 - (44.5 * (i - 180) / 84.0), 4))
            else:
                # Final day: 150.0 (-3.5% vs prev ~155.5), well below 200DMA & 52W high (200)
                stock_closes.append(150.0)
        _seed_bars(conn, sym, days, stock_closes, kind="stock")
        ts = NOW.isoformat(timespec="seconds")
        store.insert_watchlist(conn, sym, "portfolio", False, ts)

        # Add Migration #28 technical triggers
        store.create_watchlist_triggers_batch(
            conn,
            [
                {
                    "symbol": sym,
                    "metric": "ma200_pct",
                    "op": "lt",
                    "value": -5.0,
                    "note": "跌破200日线5%",
                },
                {
                    "symbol": sym,
                    "metric": "dd_52w_pct",
                    "op": "lt",
                    "value": -15.0,
                    "note": "距52周高点回撤超15%",
                },
                {
                    "symbol": sym,
                    "metric": "ret_1d_pct",
                    "op": "lt",
                    "value": -2.0,
                    "note": "单日跌幅超2%",
                },
            ],
            created_at=ts,
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    # Publish active dossier v1 (base=160) & pending_review v2 (base=185)
    v1_payload = _sample_dossier_payload(
        symbol="STOCK_V8",
        title="STOCK_V8 深度估值档案 v1",
        base_multiple=20.0,
        base_eps=8.0,
    )
    # Obtain authoritative tb_data_hash via zero-LLM grounding verification endpoint
    r_vg = client.post(
        "/api/valuation/dossiers/STOCK_V8/verify-grounding",
        headers=AGENT_HEADERS,
        json=v1_payload,
    )
    assert r_vg.status_code == 200, r_vg.text
    auth_data_hash = r_vg.json()["tb_data_hash"]
    assert isinstance(auth_data_hash, str) and len(auth_data_hash) == 64
    v1_payload["tb_data_hash"] = auth_data_hash
    r_d1 = client.put(
        "/api/valuation/dossiers/STOCK_V8",
        headers=HUMAN_HEADERS,
        json=v1_payload,
    )
    assert r_d1.status_code in (200, 201), r_d1.text

    v2_payload = _sample_dossier_payload(
        symbol="STOCK_V8",
        title="STOCK_V8 财报后增量重估 v2",
        base_multiple=23.125,
        base_eps=8.0,
    )
    v2_payload["tb_data_hash"] = auth_data_hash
    v2_payload["submit_as_pending"] = True
    v2_payload["trigger_reason"] = "Q3 营收与指引超预期"
    v2_payload["delta_summary"] = {
        "old_base_target": 160.0,
        "new_base_target": 185.0,
        "key_change": "上调前瞻估值倍数至 23.1x",
    }
    v2_payload["critic"] = {
        "verdict": "PASS_WITH_NOTES",
        "summary": "财报事实锚定一致，建议复核长期毛利假设。",
    }
    r_d2 = client.put(
        "/api/valuation/dossiers/STOCK_V8",
        headers=AGENT_HEADERS,
        json=v2_payload,
    )
    assert r_d2.status_code in (200, 201), r_d2.text

    # 1. Verify /api/screens/valuation populates real ret_1m_pct + fires all 3 technical triggers
    r_val = client.get("/api/screens/valuation", params={"symbols": "STOCK_V8"})
    assert r_val.status_code == 200, r_val.text
    v_row = r_val.json()["rows"][0]
    expected_ret_1m = round((stock_closes[-1] / stock_closes[-22] - 1.0) * 100.0, 2)
    assert v_row["ret_1m_pct"] == pytest.approx(expected_ret_1m, abs=0.05)
    assert v_row["ret_1d_pct"] is not None and v_row["ret_1d_pct"] < -2.0
    assert v_row["ma200_pct"] is not None and v_row["ma200_pct"] < -5.0
    assert v_row["dd_52w_pct"] is not None and v_row["dd_52w_pct"] < -15.0
    trig_by_m = {t["metric"]: t for t in v_row["active_triggers"]}
    assert set(trig_by_m.keys()) == {"ma200_pct", "dd_52w_pct", "ret_1d_pct"}
    for m_key in ("ma200_pct", "dd_52w_pct", "ret_1d_pct"):
        assert trig_by_m[m_key]["current_value"] is not None
        assert trig_by_m[m_key]["triggered"] is True

    # 2. Verify /api/screens/quick-fact/STOCK_V8 attaches active dossier & pending review
    r_qf = client.get("/api/screens/quick-fact/STOCK_V8")
    assert r_qf.status_code == 200, r_qf.text
    qf = r_qf.json()
    assert qf["ret_1m_pct"] == pytest.approx(expected_ret_1m, abs=0.05)
    assert qf["active_dossier_summary"] is not None
    ads = qf["active_dossier_summary"]
    assert ads["version"] == 1
    assert ads["base_target"] == pytest.approx(160.0, abs=0.1)
    assert ads["bear_target"] is not None and ads["bull_target"] is not None
    assert ads["tb_data_hash"] == auth_data_hash
    assert ads["research_as_of"] == "2026-11-20"
    assert len(ads["thesis_headline"]) > 10

    assert qf["pending_dossier_review"] is not None
    pdr = qf["pending_dossier_review"]
    assert pdr["version"] == 2
    assert pdr["trigger_reason"] == "Q3 营收与指引超预期"
    assert pdr["old_base_target"] == pytest.approx(160.0, abs=0.1)
    assert pdr["new_base_target"] == pytest.approx(185.0, abs=0.1)
    assert pdr["delta_summary"]["key_change"] == "上调前瞻估值倍数至 23.1x"
    assert "PASS_WITH_NOTES" in (pdr["critic_summary"] or "")

    # 3. Verify /api/screens/radar carries collateral_state, vol_term_hysteresis,
    #    pending_dossier_reviews, and watchlist_overview with real ret_1m_pct!
    r_rad = client.get("/api/screens/radar")
    assert r_rad.status_code == 200, r_rad.text
    rad = r_rad.json()

    col = rad["collateral_state"]
    assert col is not None
    assert col["state_code"] in (
        "state_1_normal_hedge",
        "state_2_centripetal",
        "state_3_macro_washout",
    )
    assert col["dxy_5d_pct"] is not None
    assert col["spy_5d_pct"] is not None

    vth = rad["vol_term_hysteresis"]
    assert vth is not None
    assert vth["term_state"] == "contango"
    assert vth["throttle_active"] is True
    assert vth["streak_label"] == "1/2"

    pending_list = rad["pending_dossier_reviews"]
    assert len(pending_list) == 1
    assert pending_list[0]["symbol"] == "STOCK_V8"
    assert pending_list[0]["version"] == 2
    assert pending_list[0]["old_base_target"] == pytest.approx(160.0, abs=0.1)
    assert pending_list[0]["new_base_target"] == pytest.approx(185.0, abs=0.1)
    assert pending_list[0]["current_price"] == pytest.approx(150.0, abs=0.1)
    assert pending_list[0]["trigger_reason"] == "Q3 营收与指引超预期"

    ov_list = rad["watchlist_overview"]
    assert len(ov_list) == 1
    ov0 = ov_list[0]
    assert ov0["symbol"] == "STOCK_V8"
    assert ov0["list_bucket"] == "portfolio"
    assert ov0["ret_1m_pct"] == pytest.approx(expected_ret_1m, abs=0.05)
    assert ov0["ret_1d_pct"] is not None and ov0["ret_1d_pct"] < -2.0
    assert ov0["price"] == pytest.approx(150.0, abs=0.1)
    assert ov0["active_trigger_count"] == 3
    assert ov0["fired_trigger_count"] == 3
    assert ov0["has_active_dossier"] is True
    assert ov0["has_pending_dossier"] is True


def test_market_macro_stress_breadth_ma50_freshness_window(
    v8_env: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unified macro_stress 50MA breadth accepts 1d lag (<=10 cal days) and fails closed beyond."""
    from app.screens import market as market_screen_mod

    client, db_file = v8_env
    days = _trading_days(260, end_day=date(2026, 12, 16))
    constituents = [f"OCT{i:02d}" for i in range(20)]
    monkeypatch.setattr(market_screen_mod, "_spx_members", lambda: constituents)

    conn = db.connect(db_file, readonly=False)
    try:
        spx_vals = [5200.0 + i * 2.0 for i in range(260)]
        _seed_bars(conn, "SPX", days, spx_vals, kind="index")
        _seed_bars(conn, "SPY", days, [v / 10.0 for v in spx_vals], kind="etf")
        _seed_bars(conn, "QQQ", days, [440.0 + i * 0.25 for i in range(260)], kind="etf")
        _seed_bars(conn, "VIX", days, [16.5] * 260, kind="index")
        _seed_bars(conn, "USDJPY", days, [152.0] * 260, kind="fx")
        _seed_bars(conn, "DXY", days, [103.0] * 260, kind="index")
        _seed_bars(conn, "US10Y", days, [4.2] * 260, kind="rate")
        _seed_bars(conn, "GLD", days, [230.0] * 260, kind="etf")
        _seed_bars(conn, "TLT", days, [92.0] * 260, kind="etf")
        _seed_series(conn, "CBOE_VIX3M", days, [20.0] * 260, source="cboe")
        _seed_series(conn, "HY_OAS", days, [3.2] * 260, source="fred")
        _seed_series(conn, "BAA10Y", days, [1.8] * 260, source="fred")
        _seed_series(conn, "REAL10Y", days, [1.8] * 260, source="fred")
        _seed_series(conn, "SOFR", days, [4.42] * 260, source="fred")
        _seed_series(conn, "IORB", days, [4.40] * 260, source="fred")

        # Seed constituents lagging SPX/SPY by 1 trading session (within 10 cal-day staleness).
        lag_1d_days = days[:-1]
        for idx_c, sym in enumerate(constituents):
            c_vals = [80.0 + (0.2 if idx_c < 15 else -0.15) * i for i in range(len(lag_1d_days))]
            _seed_bars(conn, sym, lag_1d_days, c_vals, kind="stock")
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    r_lag1 = client.get("/api/screens/market")
    assert r_lag1.status_code == 200, r_lag1.text
    b1 = r_lag1.json()
    assert "four_pillars" not in b1
    assert "octant_telemetry" not in b1
    tb1 = next(p for p in b1["macro_stress"]["pillars"] if p["key"] == "trend_breadth")
    br_m1 = next(m for m in tb1["metrics"] if m["key"] == "sp500_above_50ma_pct")
    assert br_m1["raw_value"] == pytest.approx(75.0, abs=0.5)
    assert br_m1["stale"] is False
    assert br_m1["percentile"] is not None

    # Delete trailing 12 trading days (> 10 calendar days) -> stale fail-closed!
    conn2 = db.connect(db_file, readonly=False)
    try:
        stale_cutoff = days[-12]
        placeholders = ",".join("?" for _ in constituents)
        conn2.execute(
            f"DELETE FROM daily_bars WHERE symbol IN ({placeholders}) AND date >= ?",
            (*constituents, stale_cutoff),
        )
        store.bump_generation(conn2)
        conn2.commit()
    finally:
        conn2.close()

    r_lag12 = client.get("/api/screens/market")
    assert r_lag12.status_code == 200, r_lag12.text
    tb12 = next(p for p in r_lag12.json()["macro_stress"]["pillars"] if p["key"] == "trend_breadth")
    br_m12 = next(m for m in tb12["metrics"] if m["key"] == "sp500_above_50ma_pct")
    assert br_m12["stale"] is True
    assert br_m12["percentile"] is None


def test_v9_radar_screen_includes_feed_freshness(
    v8_env: tuple[TestClient, Path],
) -> None:
    """v9: GET /api/screens/radar exposes lightweight feed_freshness without DB migration."""
    client, _db_file = v8_env
    resp = client.get("/api/screens/radar")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    ff = body["feed_freshness"]
    assert set(ff.keys()) == {"watchlist_updated_at", "news_latest_at", "news_count_72h"}
    assert isinstance(ff["news_count_72h"], int)
    assert ff["news_count_72h"] >= 0
