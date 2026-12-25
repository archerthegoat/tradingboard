"""Regression suite for v11 Wave 1 Cross-Asset Vol, Macro Replay, Quant Strategies & Events fixes.

Covers all 5 live-confirmed P0 bugs:
1. Canonical RV20 parity between `/api/screens/volatility` (`core_anchors` + `vrp_series`)
   and `/api/screens/macro-charts` (`cross_asset_36` `rv20_pct`).
2. Point-in-time historical 4-pillar states & lead KPIs on `narrative_timeline.points`
   (zero split-brain, zero lookahead).
3. Legacy strategy `mdd_strat_dev_stage_b_frac`, Benchmark A CAGR/Ulcer, and Total Sharpe vs
   Excess IR hydration on `/api/strategies` and `/api/strategies/{id}` (strictly Dev-only).
4. Event Protocol v2 `same_sign_count`/`same_sign_rate` top-level serialization + read-side
   normalization (fixing `同向 0/N`) AND drawdown-metric primary excess alignment (Event #17).
5. Single-flight + generation-keyed caching for event detail (`/timeline` + `/co-occurrence` +
   sector fundamentals + macro co-occurrence index).
"""

from __future__ import annotations

import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.data import store
from app.db import connect
from app.domain import events as ev
from app.domain import market as market_domain
from app.domain import sector_fundamentals as sec_fund
from app.domain import strategy_spec as sp
from app.domain.bars import Bar
from app.main import app
from app.screens import _events_inputs, _events_views, _strategies_bundle, memo

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)


def _trading_days(n: int, end: date) -> list[str]:
    out: list[str] = []
    cur = end
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur -= timedelta(days=1)
    out.reverse()
    return out


def _make_bars_from_closes(dates: list[str], closes: list[float]) -> list[Bar]:
    bars: list[Bar] = []
    for d, c in zip(dates, closes, strict=True):
        bars.append(Bar(d, c * 0.999, c * 1.005, c * 0.995, c, 1_500_000.0))
    return bars


def _seed_bars(conn, symbol: str, bars: list[Bar], stamp: str) -> None:
    store.upsert_instrument(conn, symbol, "etf", symbol)
    store.upsert_bars(conn, symbol, bars, "synthetic", stamp)


# ---------------------------------------------------------------------------
# 1. Cross-Asset RV20 Parity (`volatility.core_anchors` == `macro_charts.cross_asset_36`)
# ---------------------------------------------------------------------------


def test_cross_asset_rv20_canonical_parity_between_volatility_and_macro_charts(
    tmp_path: Path, monkeypatch
):
    db_file = tmp_path / "rv20_parity.sqlite"
    conn = connect(db_file)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        days = _trading_days(300, date(2026, 11, 5))

        # Construct realistic regime where trailing 20d vol spikes sharply above trailing 1Y vol
        # (reproducing the exact SPY 29.8% RV20 vs 15.8% 1Y ann_vol live divergence).
        def _regime_closes(base: float, quiet_amp: float, spike_amp: float) -> list[float]:
            vals = [base]
            for i in range(1, len(days)):
                amp = spike_amp if i >= len(days) - 22 else quiet_amp
                sign = 1.0 if (i % 2 == 0) else -1.0
                vals.append(vals[-1] * math.exp(sign * amp))
            return vals

        syms_all = [sym for sym, _ in market_domain.CROSS_ASSET_36_SPEC]
        for idx, sym in enumerate(syms_all):
            q_amp = 0.005 + (idx % 5) * 0.001
            s_amp = 0.018 + (idx % 7) * 0.003
            closes = _regime_closes(100.0 + idx * 5.0, q_amp, s_amp)
            _seed_bars(conn, sym, _make_bars_from_closes(days, closes), stamp)

        spy_bars = store.get_bars(conn, "SPY")
        _seed_bars(conn, "SPX", spy_bars, stamp)
        _seed_bars(
            conn,
            "VIX",
            _make_bars_from_closes(days, [22.0 + (i % 5) * 0.5 for i in range(len(days))]),
            stamp,
        )
        store.upsert_series(
            conn,
            "CBOE_VIX",
            [(d, 22.0 + (i % 5) * 0.5) for i, d in enumerate(days)],
            "cboe",
            stamp,
        )
        store.upsert_series(
            conn,
            "CBOE_VIX3M",
            [(d, 24.0 + (i % 4) * 0.3) for i, d in enumerate(days)],
            "cboe",
            stamp,
        )
        conn.commit()
    finally:
        conn.close()

    memo.clear()
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    with TestClient(app) as client:
        vol_resp = client.get("/api/screens/volatility")
        mc_resp = client.get("/api/screens/macro-charts", params={"range": "1Y"})

    assert vol_resp.status_code == 200
    assert mc_resp.status_code == 200
    vol_body = vol_resp.json()
    mc_body = mc_resp.json()

    anchors_by_sym = {a["symbol"]: a for a in vol_body["core_anchors"]}
    ca36_by_sym = {r["symbol"]: r for r in mc_body["cross_asset_36"]}
    shared_syms = set(anchors_by_sym) & set(ca36_by_sym)
    assert len(shared_syms) == 11

    for sym in sorted(shared_syms):
        anchor_rv20 = anchors_by_sym[sym]["rv20_pct"]
        row_rv20 = ca36_by_sym[sym]["rv20_pct"]
        row_ann_vol = ca36_by_sym[sym]["ann_vol"]
        assert anchor_rv20 is not None and anchor_rv20 > 0.0
        assert row_rv20 == anchor_rv20, f"{sym} RV20 mismatch: {anchor_rv20} != {row_rv20}"
        # Prove trailing 20d RV20 genuinely differs from 1Y ann_vol under recent vol spike.
        assert row_ann_vol is not None and abs(row_rv20 - row_ann_vol) > 5.0

    # VRP chart latest RV20 must also match SPY core anchor and SPY cross_asset_36 row identically.
    assert vol_body["vrp_series"]
    vrp_latest_rv20 = vol_body["vrp_series"][-1]["rv20"]
    assert vrp_latest_rv20 == anchors_by_sym["SPY"]["rv20_pct"] == ca36_by_sym["SPY"]["rv20_pct"]


# ---------------------------------------------------------------------------
# 2. Macro Historical Replay Point-in-Time Pillar States & Zero Lookahead
# ---------------------------------------------------------------------------


def _seed_macro_replay_db(
    db_file: Path, *, tail_vix: float = 14.0, tail_hy: float = 3.0
) -> list[str]:
    conn = connect(db_file)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        days = _trading_days(420, date(2026, 11, 5))
        spx_closes: list[float] = []
        vix_vals: list[float] = []
        vix3m_vals: list[float] = []
        hy_vals: list[float] = []
        us10y_vals: list[float] = []
        us2y_vals: list[float] = []
        real10y_vals: list[float] = []
        usdjpy_vals: list[float] = []
        move_vals: list[float] = []
        hyg_vals: list[float] = []
        ief_vals: list[float] = []

        price = 5000.0
        for i, _ in enumerate(days):
            # Crisis window in the middle (indices 240..280), calm recovery at the tail (320..419).
            if 240 <= i <= 280:
                price *= 0.994
                vix_v = 36.0
                vix3m_v = 30.0
                hy_v = 6.1
                u10 = 4.65
                u2 = 4.95
                r10 = 2.45
                jpy = 145.0 - (i - 240) * 0.4
                mv = 142.0
                hyg_v = 72.0 - (i - 240) * 0.15
            elif i >= 320:
                price = max(price * 1.003, 5500.0 + (i - 320) * 8.0)
                vix_v = tail_vix
                vix3m_v = tail_vix + 3.0
                hy_v = tail_hy
                u10 = 4.10
                u2 = 3.70
                r10 = 1.65
                jpy = 152.0
                mv = 86.0
                hyg_v = 81.0
            else:
                price *= 1.0008
                vix_v = 15.0
                vix3m_v = 18.0
                hy_v = 3.1
                u10 = 4.00
                u2 = 3.80
                r10 = 1.60
                jpy = 150.0
                mv = 88.0
                hyg_v = 80.0
            spx_closes.append(round(price, 2))
            vix_vals.append(vix_v)
            vix3m_vals.append(vix3m_v)
            hy_vals.append(hy_v)
            us10y_vals.append(u10)
            us2y_vals.append(u2)
            real10y_vals.append(r10)
            usdjpy_vals.append(jpy)
            move_vals.append(mv)
            hyg_vals.append(hyg_v)
            ief_vals.append(95.0)

        for sym, vals in [
            ("SPX", spx_closes),
            ("SPY", [c / 10.0 for c in spx_closes]),
            ("QQQ", [c / 11.0 for c in spx_closes]),
            ("RSP", [c / 30.0 for c in spx_closes]),
            ("VIX", vix_vals),
            ("US10Y", us10y_vals),
            ("USDJPY", usdjpy_vals),
            ("DXY", [103.0 for _ in days]),
            ("MOVE", move_vals),
            ("HYG", hyg_vals),
            ("IEF", ief_vals),
            ("GLD", [230.0 for _ in days]),
            ("TLT", [92.0 for _ in days]),
        ]:
            _seed_bars(conn, sym, _make_bars_from_closes(days, vals), stamp)

        for key, vals in [
            ("CBOE_VIX", vix_vals),
            ("CBOE_VIX3M", vix3m_vals),
            ("HY_OAS", hy_vals),
            ("BAA10Y", [round(v * 0.65, 4) for v in hy_vals]),
            ("US2Y", us2y_vals),
            ("REAL10Y", real10y_vals),
            ("SOFR", [4.80 for _ in days]),
            ("IORB", [4.82 for _ in days]),
        ]:
            store.upsert_series(conn, key, list(zip(days, vals, strict=True)), "synthetic", stamp)
        conn.commit()
        return days
    finally:
        conn.close()


def test_macro_historical_replay_carries_point_in_time_pillar_states_and_zero_lookahead(
    tmp_path: Path, monkeypatch
):
    db_calm_tail = tmp_path / "replay_calm.sqlite"
    db_shock_tail = tmp_path / "replay_shock.sqlite"
    days = _seed_macro_replay_db(db_calm_tail, tail_vix=14.0, tail_hy=3.0)
    _seed_macro_replay_db(db_shock_tail, tail_vix=48.0, tail_hy=8.5)

    memo.clear()
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_calm_tail))
    with TestClient(app) as client:
        resp_calm = client.get("/api/screens/market-timeline", params={"range": "5Y"})
    assert resp_calm.status_code == 200
    pts_calm = resp_calm.json()["points"]
    assert len(pts_calm) >= 20

    crisis_window_start = days[255]
    crisis_window_end = days[275]
    crisis_pt = next(p for p in pts_calm if crisis_window_start <= p["date"] <= crisis_window_end)
    latest_pt = pts_calm[-1]

    # Historical crisis point must show stressed pillar states & KPIs, NOT today's calm state!
    assert crisis_pt["pillar_states"]["vol_tail"]["state"] == "high"
    assert crisis_pt["pillar_states"]["vol_tail"]["tone"] == "neg"
    assert crisis_pt["pillar_states"]["credit_funding"]["state"] == "high"
    assert crisis_pt["vix"] == 36.0
    assert crisis_pt["hy_oas"] == 6.1
    assert crisis_pt["hy_oas_bps"] == 610.0
    assert crisis_pt["yc_10y2y_bps"] is not None and crisis_pt["yc_10y2y_bps"] < 0.0
    assert crisis_pt["move"] == 142.0

    # Latest point reflects today's calm recovery.
    assert latest_pt["pillar_states"]["vol_tail"]["state"] == "normal"
    assert latest_pt["pillar_states"]["vol_tail"]["tone"] == "pos"
    assert latest_pt["pillar_states"]["credit_funding"]["state"] == "normal"
    assert latest_pt["yc_10y2y_bps"] is not None and latest_pt["yc_10y2y_bps"] > 0.0

    # Zero-lookahead invariance: mutating tail (indices >= 320) must NOT alter crisis_pt at all.
    memo.clear()
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_shock_tail))
    with TestClient(app) as client:
        resp_shock = client.get("/api/screens/market-timeline", params={"range": "5Y"})
    assert resp_shock.status_code == 200
    pts_shock = resp_shock.json()["points"]
    crisis_pt_shock = next(p for p in pts_shock if p["date"] == crisis_pt["date"])
    assert crisis_pt_shock == crisis_pt


# ---------------------------------------------------------------------------
# 3. Legacy Strategy MaxDD / Bench A / Total Sharpe & Excess IR Hydration
# ---------------------------------------------------------------------------


def _seed_strategy_db(db_file: Path, *, oos_crash: bool = False) -> int:
    conn = connect(db_file)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        dev_days = _trading_days(320, date(2022, 12, 30))
        oos_days = _trading_days(120, date(2023, 6, 30))
        all_days = dev_days + oos_days

        closes: list[float] = []
        p = 100.0
        for i, d in enumerate(all_days):
            if d < "2023-01-01":
                # Deterministic ~18% drawdown in mid-Dev followed by recovery.
                if 150 <= i <= 185:
                    p *= 0.994
                else:
                    p *= 1.0012
            else:
                p *= 0.98 if oos_crash else 1.001
            closes.append(round(p, 4))

        bars = _make_bars_from_closes(all_days, closes)
        _seed_bars(conn, "SPY", bars, stamp)
        _seed_bars(conn, "SPX", bars, stamp)
        store.replace_dividends(conn, "SPY", all_days[0], all_days[-1], [], "synthetic", stamp)
        store.upsert_series(
            conn,
            "US3M",
            [(d, 2.0) for d in all_days],
            "synthetic",
            stamp,
        )

        spec_dict = {
            "schema_version": "strategy/1",
            "name": "Legacy SPY 50MA Trend",
            "objective_enum": "drawdown",
            "return_basis": "total_return",
            "universe": {"symbols": ["SPY"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "SPY",
                    "window": 20,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "sizing": {"mode": "single_asset"},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
        parsed = sp.parse_strategy_spec(spec_dict)
        spec_hash = parsed.spec_hash()
        def_json = json.dumps(spec_dict, ensure_ascii=False)

        # Legacy report intentionally omits `mdd_strat_dev_stage_b_frac`, `cagr_a_stage_b_pct`,
        # `ulcer_a_stage_b_pct`, and `total_sharpe_stage_b`.
        legacy_report = {
            "engine_version": "strategy-v2.0",
            "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
            "spec_hash": spec_hash,
            "dev_start": dev_days[2],
            "dev_end": dev_days[-1],
            "dev_hac_stage_b": {"sr_ann": 0.42},
            "dev_benchmark": {
                "e_bar": 0.65,
                "cagr_b_stage_b_pct": 8.2,
                "ulcer_b_stage_b_pct": 4.1,
                "mdd_a_stage_b_frac": 0.19,
                "mdd_b_stage_b_frac": 0.13,
            },
            "reality_gap_dev": {
                "compounded": {"cagr_a": 0.10, "cagr_b": 0.095},
            },
            "verdict": "pass_dev",
        }

        cur = conn.execute(
            "INSERT INTO strategies "
            "(key, version, spec_hash, status, definition_json, latest_report_json, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "legacy_spy_trend",
                1,
                spec_hash,
                "backtested",
                def_json,
                json.dumps(legacy_report, ensure_ascii=False),
                stamp,
                stamp,
            ),
        )
        sid = int(cur.lastrowid)
        conn.commit()
        return sid
    finally:
        conn.close()


def test_legacy_strategy_hydrates_max_dd_bench_a_and_sharpe_with_zero_oos_leakage(
    tmp_path: Path, monkeypatch
):
    db_clean = tmp_path / "strat_clean.sqlite"
    db_crash = tmp_path / "strat_crash.sqlite"
    sid_clean = _seed_strategy_db(db_clean, oos_crash=False)
    sid_crash = _seed_strategy_db(db_crash, oos_crash=True)

    memo.clear()
    _strategies_bundle.clear_strategy_dev_cache()
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_clean))
    with TestClient(app) as client:
        list_resp = client.get("/api/strategies", params={"limit": 50})
        sum_resp = client.get("/api/strategies", params={"limit": 50, "summary": "true"})
        item_resp = client.get(f"/api/strategies/{sid_clean}")

    assert list_resp.status_code == 200
    assert sum_resp.status_code == 200
    assert item_resp.status_code == 200

    rec = list_resp.json()["items"][0]
    rep = rec["latest_report"]
    assert rep["mdd_strat_dev_stage_b_frac"] is not None
    assert 0.0 < rep["mdd_strat_dev_stage_b_frac"] < 0.5
    assert rep["cagr_a_stage_b_pct"] is not None
    assert rep["ulcer_a_stage_b_pct"] is not None
    assert rep["dev_benchmark"]["cagr_a_stage_b_pct"] == rep["cagr_a_stage_b_pct"]
    assert rep["dev_benchmark"]["ulcer_a_stage_b_pct"] == rep["ulcer_a_stage_b_pct"]
    assert rep["total_sharpe_stage_b"] is not None
    assert rep["excess_ir_stage_b"] == 0.42

    # Convenience top-level fields populated in both full and summary=true modes.
    assert rec["max_dd_pct"] == round(rep["mdd_strat_dev_stage_b_frac"] * 100.0, 2)
    assert rec["total_sharpe_b"] is not None
    assert rec["excess_ir_b"] == 0.42
    sum_rec = sum_resp.json()["items"][0]
    assert sum_rec["max_dd_pct"] == rec["max_dd_pct"]
    assert (
        item_resp.json()["latest_report"]["mdd_strat_dev_stage_b_frac"]
        == (rep["mdd_strat_dev_stage_b_frac"])
    )

    # Zero-OOS-leakage invariant: crashing OOS bars >= 2023-01-01 must NOT alter Dev MaxDD!
    memo.clear()
    _strategies_bundle.clear_strategy_dev_cache()
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_crash))
    with TestClient(app) as client:
        crash_item = client.get(f"/api/strategies/{sid_crash}").json()
    assert crash_item["max_dd_pct"] == rec["max_dd_pct"]
    assert (
        crash_item["latest_report"]["mdd_strat_dev_stage_b_frac"]
        == rep["mdd_strat_dev_stage_b_frac"]
    )


# ---------------------------------------------------------------------------
# 4. Events `same_sign_count` Normalization + Event #17 Drawdown Excess Alignment
# ---------------------------------------------------------------------------


def test_events_same_sign_normalization_and_drawdown_event17_excess_alignment(
    tmp_path: Path, monkeypatch
):
    db_file = tmp_path / "events_fix4.sqlite"
    conn = connect(db_file)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        days = _trading_days(600, date(2022, 12, 30))
        # Build NDX + SPX + VIX with periodic VIX surges followed by NDX drawdowns.
        ndx_closes: list[float] = []
        vix_closes: list[float] = []
        p = 10000.0
        for i in range(len(days)):
            if i in (100, 260, 420):
                vix_v = 38.0
            elif (100 < i <= 140) or (260 < i <= 300) or (420 < i <= 460):
                p *= 0.994
                vix_v = 26.0
            else:
                p *= 1.0012
                vix_v = 16.0
            ndx_closes.append(round(p, 2))
            vix_closes.append(vix_v)

        _seed_bars(conn, "NDX", _make_bars_from_closes(days, ndx_closes), stamp)
        _seed_bars(conn, "SPX", _make_bars_from_closes(days, ndx_closes), stamp)
        _seed_bars(conn, "VIX", _make_bars_from_closes(days, vix_closes), stamp)

        ev_def = {
            "key": "ndx_vix_1m_surge_drawdown_126d",
            "name": "NDX VIX 1M 飙升 126D 回撤事件",
            "rationale": "VIX 飙升反映短期恐慌与流动性收缩，纳指 126 日最大回撤压力显著扩大。",
            "prompt_active": "NDX 处于 VIX 飙升触发窗口，历史 126 日回撤偏大。",
            "prompt_inactive": "当前未触发 VIX 飙升回撤条件。",
            "category": "custom",
            "target_symbol": "NDX",
            "logic": "all",
            "conditions": [
                {
                    "kind": "value",
                    "reading": "VIX",
                    "op": "ge",
                    "threshold": 30.0,
                }
            ],
            "gate": {
                "metric": "drawdown",
                "direction": "worse",
                "primary_horizon": 126,
                "min_samples": ev.MIN_GATE_SAMPLES,
                "min_spread_pp": 2.0,
            },
        }
        spec = ev.spec_from_dict(ev_def)
        spec_hash = ev.compute_spec_hash(spec)

        # Stored legacy v2 report with ONLY nested `same_sign` (NO top-level `same_sign_count`),
        # reproducing the exact live DB bug that caused `同向 0/16` across all 17 events!
        stored_v2 = {
            "events_version": ev.EVENTS_VERSION,
            "protocol_version": "protocol-v2.0",
            "mode": "explore",
            "verdict": "pass_dev",
            "event_key": spec.key,
            "name": spec.name,
            "target_symbol": "NDX",
            "spec_hash": spec_hash,
            "hypothesis_family": "vol_ndx",
            "primary_horizon": 126,
            "metric": "drawdown",
            "direction": "worse",
            "direction_sign": -1,
            "dev_range": {"start": days[0], "end": days[-1], "purge_end": days[-127]},
            "oos_range": {"start": ev.FINAL_OOS_START, "end": None},
            "n_episodes_dev": 16,
            "stat_obs": 17.21,
            "median_excess_pp": 14.5,
            "min_spread_pp": 2.0,
            "same_sign": {"count": 14, "required": 11, "rate": 0.875},
            "dev_pass": True,
            "failure_reasons": [],
        }

        cur = conn.execute(
            "INSERT INTO events (key, version, status, definition, report, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                spec.key,
                1,
                "backtested",
                json.dumps(ev_def, ensure_ascii=False),
                json.dumps({"protocol_v2": stored_v2}, ensure_ascii=False),
                stamp,
            ),
        )
        ev_id = int(cur.lastrowid)
        store.insert_event_trial(
            conn,
            fields={
                "created_at": stamp,
                "events_version": ev.EVENTS_VERSION,
                "spec_hash": spec_hash,
                "spec_json": json.dumps(ev.spec_to_dict(spec), ensure_ascii=False),
                "hypothesis_family": "vol_ndx",
                "mode": "explore",
                "actor": "agent",
                "actor_id": "test",
                "event_id": ev_id,
                "data_fingerprint": "fp-test",
                "dev_start": days[0],
                "dev_end": days[-1],
                "oos_start": ev.FINAL_OOS_START,
                "oos_end": None,
                "primary_horizon": 126,
                "direction": -1,
                "n_episodes_dev": 16,
                "n_episodes_oos": 0,
                "stat_obs": 17.21,
                "p_value": 0.005,
                "n_perm": 200,
                "perm_seed": "seed-1",
                "is_first_for_hash": 1,
                "fdr_m": None,
                "fdr_threshold": None,
                "fdr_pass": None,
                "dev_pass": 1,
                "oos_pass": None,
                "oos_peek_count": 0,
                "verdict": "pass_dev",
                "report_json": json.dumps(stored_v2, ensure_ascii=False),
            },
        )
        conn.commit()
    finally:
        conn.close()

    memo.clear()
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    with TestClient(app) as client:
        list_res = client.get("/api/events")
        item_res = client.get(f"/api/events/{ev_id}")
        trials_res = client.get("/api/events/trials")
        tl_res = client.get(f"/api/events/{ev_id}/timeline")

    assert list_res.status_code == 200
    assert item_res.status_code == 200
    assert trials_res.status_code == 200
    assert tl_res.status_code == 200

    # 4a: Top-level same_sign_count / same_sign_rate & dev_start/end hydrated everywhere!
    ev_item = item_res.json()
    assert ev_item["report"]["protocol_v2"]["same_sign_count"] == 14
    assert ev_item["report"]["protocol_v2"]["same_sign_required"] == 11
    assert ev_item["report"]["protocol_v2"]["same_sign_rate"] == 0.875
    assert ev_item["report"]["protocol_v2"]["dev_start"] == days[0]
    assert ev_item["latest_trial"]["report"]["same_sign_count"] == 14
    assert ev_item["latest_trial"]["report"]["same_sign_rate"] == 0.875

    list_ev = list_res.json()["events"][0]
    assert list_ev["latest_trial"]["report"]["same_sign_count"] == 14
    assert trials_res.json()["trials"][0]["report"]["same_sign_count"] == 14

    # 4b: Event #17 drawdown headline & 126D primary horizon row aligned unambiguously!
    tl = tl_res.json()
    assert tl["metric"] == "drawdown"
    assert tl["direction"] == "worse"
    assert tl["headline_stat_obs_pp"] == 17.21
    assert "126日最大回撤" in tl["headline_stat_basis"]
    h126 = next(h for h in tl["episode_horizons_dev"] if h["horizon_days"] == 126)
    assert h126["metric"] == "drawdown"
    assert h126["primary_excess_pp"] == 17.21
    assert h126["stat_basis"] == "protocol_v2_regime_adj_mean_drawdown"
    assert h126["excess_mean_drawdown_pp"] is not None
    assert h126["excess_median_return_pp"] is not None


# ---------------------------------------------------------------------------
# 5. Event Detail Single-Flight + Generation-Keyed Caching Speedup
# ---------------------------------------------------------------------------


def test_event_detail_caching_single_flight_and_warm_latency(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "events_cache.sqlite"
    conn = connect(db_file)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        days = _trading_days(260, date(2022, 12, 30))
        closes = [100.0 + i * 0.2 for i in range(len(days))]
        for sym in ("SPX", "SPY", "QQQ", "RSP", "VIX", "HYG", "IEF", "US10Y", "MOVE", "USDJPY"):
            _seed_bars(conn, sym, _make_bars_from_closes(days, closes), stamp)
        _seed_bars(conn, "XLI", _make_bars_from_closes(days, closes), stamp)

        ev_def = {
            "key": "IND_HIGH_LEVERAGE_RATE_SQUEEZE",
            "name": "工业高杠杆利率挤压",
            "rationale": "工业板块杠杆处于高位时对利率上行更敏感，前瞻风险回报承压。",
            "prompt_active": "工业板块杠杆触及高位挤压区间。",
            "prompt_inactive": "工业板块杠杆未触及高位挤压区间。",
            "category": "custom",
            "target_symbol": "XLI",
            "logic": "all",
            "conditions": [
                {
                    "kind": "value",
                    "reading": "SECTOR_DEBT_EQUITY:XLI",
                    "op": "ge",
                    "threshold": 0.5,
                }
            ],
            "gate": {
                "metric": "return",
                "direction": "worse",
                "primary_horizon": 63,
                "min_samples": ev.MIN_GATE_SAMPLES,
                "min_spread_pp": 2.0,
            },
        }
        cur1 = conn.execute(
            "INSERT INTO events (key, version, status, definition, report, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("IND_HIGH_LEVERAGE_RATE_SQUEEZE", 1, "backtested", json.dumps(ev_def), None, stamp),
        )
        ev1_id = int(cur1.lastrowid)
        ev_def2 = dict(ev_def, key="IND_HIGH_LEVERAGE_RATE_SQUEEZE_2", name="工业高杠杆镜像")
        cur2 = conn.execute(
            "INSERT INTO events (key, version, status, definition, report, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("IND_HIGH_LEVERAGE_RATE_SQUEEZE_2", 1, "backtested", json.dumps(ev_def2), None, stamp),
        )
        ev2_id = int(cur2.lastrowid)
        conn.commit()
    finally:
        conn.close()

    memo.clear()
    _events_inputs.clear_sector_fundamental_cache()
    _events_views.clear_event_view_caches()
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))

    sf_calls = 0
    eval_calls = 0
    macro_idx_calls = 0

    orig_sf = sec_fund.compute_sector_fundamental_series
    orig_eval = ev.evaluate_event_series
    orig_macro_init = market_domain.PointInTimeMacroIndex.__init__

    def _spy_sf(*args, **kwargs):
        nonlocal sf_calls
        sf_calls += 1
        time.sleep(0.03)
        return orig_sf(*args, **kwargs)

    def _spy_eval(*args, **kwargs):
        nonlocal eval_calls
        eval_calls += 1
        return orig_eval(*args, **kwargs)

    def _spy_macro_init(self, *args, **kwargs):
        nonlocal macro_idx_calls
        macro_idx_calls += 1
        return orig_macro_init(self, *args, **kwargs)

    monkeypatch.setattr(sec_fund, "compute_sector_fundamental_series", _spy_sf)
    monkeypatch.setattr(ev, "evaluate_event_series", _spy_eval)
    monkeypatch.setattr(market_domain.PointInTimeMacroIndex, "__init__", _spy_macro_init)

    with TestClient(app) as client:
        # Fire concurrent /timeline + /co-occurrence for ev1 (simulating browser click).
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_tl = pool.submit(client.get, f"/api/events/{ev1_id}/timeline")
            f_co = pool.submit(client.get, f"/api/events/{ev1_id}/co-occurrence")
            r_tl = f_tl.result()
            r_co = f_co.result()
        assert r_tl.status_code == 200
        assert r_co.status_code == 200

        # Single-flight guarantees sector fundamentals AND event series each ran ONCE, not twice!
        assert sf_calls == 1
        assert eval_calls == 1
        assert macro_idx_calls == 1

        # Clicking a SECOND event reuses cached sector fundamentals AND cached macro index!
        r2_co = client.get(f"/api/events/{ev2_id}/co-occurrence")
        assert r2_co.status_code == 200
        assert sf_calls == 1
        assert macro_idx_calls == 1

        # Warm repeat view on ev1 returns in well under 200ms with zero recomputation.
        t0 = time.perf_counter()
        r_tl_warm = client.get(f"/api/events/{ev1_id}/timeline")
        r_co_warm = client.get(f"/api/events/{ev1_id}/co-occurrence")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert r_tl_warm.status_code == 200
        assert r_co_warm.status_code == 200
        assert elapsed_ms < 200.0
        assert sf_calls == 1
        assert eval_calls == 2
        assert macro_idx_calls == 1

        # Warm snapshot on a RW connection (with generation >= 1), then simulate process restart
        # by clearing RAM caches ONLY: SQLite `screen_snapshots` serves persisted timeline with
        # 0 sector-fundamental recomputation!
        rw_conn = connect(db_file)
        try:
            store.bump_generation(rw_conn)
            rw_conn.commit()
            _events_views.clear_event_view_caches()
            with _events_inputs._SECTOR_FUND_CACHE_LOCK:
                _events_inputs._SECTOR_FUND_CACHE.clear()
            memo.clear()
            before_warm_sf = sf_calls
            _events_inputs.load_event_inputs(
                rw_conn,
                needed_readings=frozenset({"SECTOR_DEBT_EQUITY:XLI"}),
                target_symbol="XLI",
                include_regime_channels=False,
            )
            assert sf_calls == before_warm_sf + 1
            # Now wipe RAM caches to simulate restart; persisted snapshot must avoid recompute!
            memo._CACHE.clear()
            with _events_inputs._SECTOR_FUND_CACHE_LOCK:
                _events_inputs._SECTOR_FUND_CACHE.clear()
            _events_views.clear_event_view_caches()
            memo.preload_persisted_snapshots(rw_conn)
            r_restart = client.get(f"/api/events/{ev1_id}/timeline")
            assert r_restart.status_code == 200
            assert sf_calls == before_warm_sf + 1
        finally:
            rw_conn.close()
