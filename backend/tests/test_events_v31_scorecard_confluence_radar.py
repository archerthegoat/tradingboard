"""Offline deterministic tests for Slice 3 (v3.0-p10):
- Bit-exact O(N log W) rolling percentile & O(N) rolling drawdown equivalence
- 6-category EventSpec enum + deterministic fallback + spec_hash invariance
- Diagnostic DSR, Bootstrap 95% CI, WFE (dev/oos), Disjoint Cycle Breakdown, MAE/MFE/Payoff/PF
- Strictly causal [t-4, t] Cross-Event Orthogonal Pillar Confluence (polarity + orthogonality)
- Dual-layer GET /api/events/radar (zero OOS leakage on watch_pool) & cached ETag /timeline
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.data import store
from app.db import connect, init_db
from app.domain import events as ev
from app.domain import events_validation as ev_val
from app.domain.bars import Bar
from app.main import app
from app.screens import memo


def _trading_days(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _make_spec(**overrides) -> ev.EventSpec:
    base = {
        "key": "TEST_EVT",
        "name": "测试事件",
        "rationale": "用于测试分类与哈希不变性",
        "conditions": (
            ev.EventCondition(kind="percentile", reading="VIX", op="ge", threshold=80.0, window=20),
        ),
        "gate": ev.GateConfig(
            metric="return",
            direction="better",
            primary_horizon=63,
            min_samples=100,
            min_spread_pp=1.5,
            min_independent_episodes=4,
        ),
        "prompt_active": "波动处于历史高位区间",
        "prompt_inactive": "波动未处于历史高位区间",
    }
    base.update(overrides)
    return ev.EventSpec(**base)


def test_rolling_percentile_and_drawdown_bit_exact_equivalence():
    rng = random.Random(20261208)
    values = [
        round(rng.choice([10.0, 12.5, 15.0, 15.0, rng.uniform(5.0, 50.0)]), 3) for _ in range(420)
    ]
    for win in (2, 5, 20, 120):
        fast_pct = ev._precompute_rolling_percentiles(values, win)
        fast_dd = ev._precompute_rolling_drawdowns(values, win)
        for pos in range(len(values)):
            if pos + 1 < win:
                assert fast_pct[pos] is None
                assert fast_dd[pos] is None
            else:
                slice_vals = values[pos - win + 1 : pos + 1]
                cur = values[pos]
                below = sum(1 for x in slice_vals if x < cur)
                ties = sum(1 for x in slice_vals if x == cur)
                naive_pct = (below + (ties - 1) / 2.0) / (win - 1) * 100.0
                assert fast_pct[pos] is not None
                assert math.isclose(fast_pct[pos], naive_pct, rel_tol=0.0, abs_tol=1e-12)

                peak = max(slice_vals)
                naive_dd = (cur - peak) / peak * 100.0 if peak > 0.0 else None
                assert fast_dd[pos] is not None and naive_dd is not None
                assert math.isclose(fast_dd[pos], naive_dd, rel_tol=0.0, abs_tol=1e-12)


def test_category_enum_fallback_and_spec_hash_invariance():
    # Deterministic fallback inference across all 6 buckets
    cases = [
        ("SECTOR_PE:SMH", "sector_fundamental"),
        ("BAA10Y", "credit_liquidity"),
        ("VIX_RATIO", "volatility_tail"),
        ("SPX_CAPE", "macro_valuation"),
        ("RUT_NDX", "breadth_rotation"),
        ("SPX", "custom"),
    ]
    for reading, expected_cat in cases:
        cond = ev.EventCondition(kind="value", reading=reading, op="ge", threshold=10.0)
        assert ev.infer_event_category((cond,)) == expected_cat
        spec = ev.validate_spec(_make_spec(conditions=(cond,), category=None))
        assert spec.category == expected_cat

    # Mutating `category` MUST NOT alter `spec_hash` (ledger stability + anti-forgery)
    base_spec = _make_spec(category="volatility_tail")
    base_hash = ev.compute_spec_hash(base_spec)
    for cat in ev.VALID_EVENT_CATEGORIES:
        alt_spec = _make_spec(category=cat)
        assert ev.compute_spec_hash(alt_spec) == base_hash

    # Invalid category rejected cleanly
    try:
        ev.validate_spec(_make_spec(category="not_a_category"))  # type: ignore[arg-type]
        raise AssertionError("Expected ValueError for invalid category")
    except ValueError as exc:
        assert "category" in str(exc)


def test_dsr_bootstrap_wfe_cycle_breakdown_and_mfe_payoff_guards():
    # Acklam norm_ppf round-trip accuracy
    for z in (-3.5, -2.0, -1.0, -0.25, 0.0, 0.25, 1.0, 1.96, 3.5):
        p = ev_val.norm_cdf(z)
        assert abs(ev_val.norm_ppf(p) - z) < 1e-7

    # DSR guards: K < 8 invalid, zero variance invalid, small-K negative denom invalid
    small = ev_val.compute_deflated_sharpe_ratio([3.0, 4.0, 2.0, 5.0], n_trials=5)
    assert small.valid is False and small.dsr is None

    zero_var = ev_val.compute_deflated_sharpe_ratio([2.5] * 10, n_trials=5)
    assert zero_var.valid is False and zero_var.dsr is None

    # Monotonic penalty as N rises + non-zero SR* variance floor even when N=5 (<10)
    ep_excess = [4.2, 3.8, 5.1, 2.9, 4.5, 6.0, 1.8, 3.4, 4.9, 3.1]
    dsr_1 = ev_val.compute_deflated_sharpe_ratio(ep_excess, n_trials=1)
    dsr_5 = ev_val.compute_deflated_sharpe_ratio(ep_excess, n_trials=5)
    dsr_50 = ev_val.compute_deflated_sharpe_ratio(ep_excess, n_trials=50)
    assert dsr_1.valid and dsr_5.valid and dsr_50.valid
    assert dsr_1.sr_star == 0.0
    assert dsr_5.sr_star is not None and dsr_5.sr_star > 0.0
    assert dsr_1.dsr is not None and dsr_5.dsr is not None and dsr_50.dsr is not None
    assert dsr_1.dsr > dsr_5.dsr > dsr_50.dsr

    # Deterministic Bootstrap 95% CI
    assert ev_val.compute_bootstrap_ci([2.0, 3.0, 4.0], perm_seed="0123456789abcdef") is None
    b1 = ev_val.compute_bootstrap_ci(ep_excess, perm_seed="0123456789abcdef")
    b2 = ev_val.compute_bootstrap_ci(ep_excess, perm_seed="0123456789abcdef")
    assert b1 is not None and b1 == b2
    assert b1.ci_low_pp <= b1.mean_pp <= b1.ci_high_pp
    assert b1.excludes_zero is True

    # WFE guards: dev floor >= 0.5pp, OOS strictly None when sealed or contaminated
    wf = ev_val.WalkForwardResult(
        folds=(
            ev_val.WalkForwardFoldResult(1, "2010-01-01", "2014-01-01", 800, 3, 2.0, 0.67, "pass"),
            ev_val.WalkForwardFoldResult(2, "2014-01-02", "2018-01-01", 800, 3, 3.0, 1.0, "pass"),
            ev_val.WalkForwardFoldResult(3, "2018-01-02", "2022-11-30", 800, 1, None, None, "na"),
        ),
        evaluable_folds=2,
        passing_folds=2,
        passed=True,
    )
    wfe_dev_low, wfe_oos_none = ev_val.compute_walk_forward_efficiency(wf, 0.3, None)
    assert wfe_dev_low is None and wfe_oos_none is None

    wfe_dev_ok, wfe_oos_sealed = ev_val.compute_walk_forward_efficiency(wf, 4.0, None)
    assert wfe_dev_ok == 0.5 and wfe_oos_sealed is None

    oos_ok = ev_val.SealedOosResult(
        oos_start="2022-12-01",
        oos_end="2026-11-01",
        evaluable_days=700,
        n_episodes=3,
        missing_baseline_episodes=0,
        mean_excess_pp=2.8,
        median_excess_pp=2.6,
        win_rate=0.67,
        status="pass",
        passed=True,
        oos_peek_count=1,
        oos_contaminated=False,
        onset_dates=("2023-03-01", "2024-08-05", "2025-04-07"),
        onset_excess_pp=(2.1, 3.0, 3.3),
    )
    _, wfe_oos_val = ev_val.compute_walk_forward_efficiency(wf, 4.0, oos_ok)
    assert wfe_oos_val == 0.7

    # Cycle breakdown: strictly disjoint Dev spans, honest `covered=False`, OOS only when unsealed
    spans = ev_val.MACRO_CYCLE_BUCKETS
    for prev, nxt in zip(spans, spans[1:], strict=False):
        assert date.fromisoformat(prev[3]) + timedelta(days=1) == date.fromisoformat(nxt[2])

    dev_dates = ["2012-05-01", "2015-08-24", "2020-03-23", "2022-06-15"]
    cycles_sealed = ev_val.evaluate_cycle_breakdown(
        dev_dates, [0, 1, 2, 3], [1, 2], {1: 3.0, 2: 5.0}, oos_result=None
    )
    assert len(cycles_sealed) == 6
    assert all(c.split == "dev" for c in cycles_sealed)
    pre10 = [c for c in cycles_sealed if c.end_date and c.end_date <= "2009-03-09"]
    assert all(c.covered is False and c.n_episodes == 0 for c in pre10)
    qe = next(c for c in cycles_sealed if c.cycle_key == "QE_BULL_2009_2019")
    assert qe.covered is True and qe.n_episodes == 1 and qe.mean_excess_pp == 3.0

    cycles_unsealed = ev_val.evaluate_cycle_breakdown(
        dev_dates, [0, 1, 2, 3], [1, 2], {1: 3.0, 2: 5.0}, oos_result=oos_ok
    )
    assert len(cycles_unsealed) == 7
    assert cycles_unsealed[-1].cycle_key == "SEALED_OOS_2023_PLUS"
    assert cycles_unsealed[-1].split == "oos" and cycles_unsealed[-1].n_episodes == 3

    # Raw MFE (>=0) & MAE (<=0) never inverted on `worse`; Payoff/PF return None when n_losses==0
    all_win_stats = ev._summarize_bucket([(5.0, -1.0, 8.0), (3.0, -2.0, 6.0)], dir_sign=1)
    assert all_win_stats.payoff_ratio is None and all_win_stats.profit_factor is None
    assert all_win_stats.max_runup_pct == 8.0 and all_win_stats.max_drawdown_pct == -2.0

    worse_mixed = ev._summarize_bucket([(-6.0, -9.0, 1.5), (2.0, -1.0, 4.0)], dir_sign=-1)
    assert worse_mixed.max_runup_pct == 4.0  # raw price runup stays >= 0
    assert worse_mixed.max_drawdown_pct == -9.0
    assert worse_mixed.payoff_ratio == 3.0
    assert worse_mixed.profit_factor == 3.0


def test_orthogonal_confluence_causal_window_polarity_and_orthogonality():
    days = _trading_days(date(2022, 1, 3), 360)
    bench = [(d, 100.0 + i * 0.1) for i, d in enumerate(days)]

    # Two NON-orthogonal events (VIX and VIX_RATIO share reading root `VOL_VIX`)
    st_a = {d: ("triggered" if i == 357 else "not_triggered") for i, d in enumerate(days)}
    st_b = {d: ("triggered" if i == 359 else "not_triggered") for i, d in enumerate(days)}
    ev_vix = ev.ConfluenceEventInput(
        event_id=1,
        key="E_VIX",
        name="VIX 高位",
        category="volatility_tail",
        hypothesis_family="fam_a",
        direction="worse",
        reading_roots=frozenset({ev.reading_root("VIX")}),
        statuses=st_a,
    )
    ev_vix_ratio = ev.ConfluenceEventInput(
        event_id=2,
        key="E_VIX_RATIO",
        name="VIX 期限倒挂",
        category="macro_valuation",
        hypothesis_family="fam_b",
        direction="worse",
        reading_roots=frozenset({ev.reading_root("VIX_RATIO")}),
        statuses=st_b,
    )
    assert not ev.are_events_orthogonal(ev_vix, ev_vix_ratio)
    rep_non_orth = ev.compute_orthogonal_confluence([ev_vix, ev_vix_ratio], benchmark_prices=bench)
    assert rep_non_orth.live_risk_warning.active_event_count == 2
    assert rep_non_orth.live_risk_warning.orthogonal_pillar_count == 1
    assert rep_non_orth.live_risk_warning.resonance_active is False

    # Two TRULY orthogonal events (volatility_tail/VIX vs credit_liquidity/BAA10Y) within [t-4, t]
    ev_credit = ev.ConfluenceEventInput(
        event_id=3,
        key="E_BAA",
        name="信用利差走阔",
        category="credit_liquidity",
        hypothesis_family="fam_credit",
        direction="worse",
        reading_roots=frozenset({ev.reading_root("BAA10Y")}),
        statuses=st_b,
    )
    assert ev.are_events_orthogonal(ev_vix, ev_credit)
    rep_orth = ev.compute_orthogonal_confluence([ev_vix, ev_credit], benchmark_prices=bench)
    assert rep_orth.live_risk_warning.orthogonal_pillar_count == 2
    assert rep_orth.live_risk_warning.resonance_active is True
    assert rep_orth.conflicting is False

    # Causal check: firing on day t+1 MUST NOT affect confluence on day t
    st_future = {d: ("triggered" if i == 359 else "not_triggered") for i, d in enumerate(days)}
    ev_future = ev.ConfluenceEventInput(
        event_id=4,
        key="E_FUTURE",
        name="未来触发",
        category="credit_liquidity",
        hypothesis_family="fam_credit",
        direction="worse",
        reading_roots=frozenset({ev.reading_root("BAA10Y")}),
        statuses=st_future,
    )
    rep_at_358 = ev.compute_orthogonal_confluence([ev_vix, ev_future], benchmark_prices=bench[:359])
    assert rep_at_358.live_risk_warning.orthogonal_pillar_count == 1

    # Conflicting opposite polarity in same [t-4, t] window
    ev_opp = ev.ConfluenceEventInput(
        event_id=5,
        key="E_OPP",
        name="反向机会信号",
        category="breadth_rotation",
        hypothesis_family="fam_breadth",
        direction="better",
        reading_roots=frozenset({ev.reading_root("RUT_NDX")}),
        statuses=st_b,
    )
    rep_conflict = ev.compute_orthogonal_confluence([ev_vix, ev_opp], benchmark_prices=bench)
    assert rep_conflict.conflicting is True
    assert rep_conflict.live_risk_warning.orthogonal_pillar_count == 1
    assert rep_conflict.live_opportunity.orthogonal_pillar_count == 1

    # Dev/OOS split & descriptive_only flag (< 8 episodes) across 5 horizons (5/21/63/126/252D)
    assert len(rep_orth.history_risk_warning.dev) == 5
    assert len(rep_orth.history_risk_warning.oos) == 5
    assert all(row.multi_descriptive_only for row in rep_orth.history_risk_warning.dev)


def _seed_radar_db(db_path: Path, *, tamper_oos_prices: bool = False) -> list[str]:
    init_db(db_path)
    conn = connect(db_path)
    days = _trading_days(date(2010, 1, 4), 3800)
    spx_bars: list[Bar] = []
    dxy_bars: list[Bar] = []
    vix_bars: list[Bar] = []
    hyg_bars: list[Bar] = []
    ief_bars: list[Bar] = []
    baa_pts: list[tuple[str, float]] = []

    price = 1000.0
    for i, d in enumerate(days):
        phase = i % 150
        is_trigger_win = phase < 12 or i >= len(days) - 5
        in_post_rally = phase < 75 or i >= len(days) - 5
        step = 1.0025 if in_post_rally else 0.9997
        if tamper_oos_prices and d >= ev.FINAL_OOS_START:
            step = 0.992
        else:
            pass
        price *= step
        spx_bars.append(Bar(d, price, price * 1.005, price * 0.995, price, 1_000_000.0))
        dxy_val = 155.0 if is_trigger_win else 95.0
        dxy_bars.append(Bar(d, dxy_val, dxy_val, dxy_val, dxy_val, None))
        vix_val = 42.0 if (i % 150) < 12 or i >= len(days) - 3 else 15.0
        vix_bars.append(Bar(d, vix_val, vix_val, vix_val, vix_val, None))
        hyg_bars.append(Bar(d, 80.0, 80.0, 80.0, 80.0, 100.0))
        ief_bars.append(Bar(d, 100.0, 100.0, 100.0, 100.0, 100.0))
        baa_pts.append((d, 3.2 if (i % 200) < 50 else 1.8))

    for sym, kind in (
        ("SPX", "index"),
        ("DXY", "fx"),
        ("VIX", "index"),
        ("HYG", "etf"),
        ("IEF", "etf"),
    ):
        store.ensure_instrument(conn, sym, kind, sym)
    store.replace_bars(conn, "SPX", spx_bars, "test", "2026-12-08T00:00:00Z")
    store.replace_bars(conn, "DXY", dxy_bars, "test", "2026-12-08T00:00:00Z")
    store.replace_bars(conn, "VIX", vix_bars, "test", "2026-12-08T00:00:00Z")
    store.replace_bars(conn, "HYG", hyg_bars, "test", "2026-12-08T00:00:00Z")
    store.replace_bars(conn, "IEF", ief_bars, "test", "2026-12-08T00:00:00Z")
    store.upsert_series(conn, "BAA10Y", baa_pts, "test", "2026-12-08T00:00:00Z")
    store.bump_generation(conn)
    conn.commit()
    conn.close()
    return days


def test_events_radar_zero_oos_leakage_and_cached_etag_timeline(tmp_path: Path, monkeypatch):
    memo.clear()
    db_base = tmp_path / "radar_base.sqlite"
    db_tamper = tmp_path / "radar_tamper.sqlite"
    _seed_radar_db(db_base, tamper_oos_prices=False)
    _seed_radar_db(db_tamper, tamper_oos_prices=True)

    draft_payload = {
        "key": "DXY_WATCH",
        "name": "美元高位观察池候选",
        "category": "credit_liquidity",
        "rationale": "验证观察池仅回报近30日触发感知且零 OOS 结果泄露",
        "conditions": [{"kind": "value", "reading": "DXY", "op": "ge", "threshold": 120.0}],
        "gate": {
            "metric": "return",
            "direction": "better",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
            "min_independent_episodes": 4,
        },
        "prompt_active": "美元处于高位区间",
        "prompt_inactive": "美元未处于高位区间",
    }

    snapshots: list[tuple[dict, dict]] = []
    for db_file in (db_base, db_tamper):
        memo.clear()
        monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
        with TestClient(app) as client:
            ev_res = client.post("/api/events", json=draft_payload)
            assert ev_res.status_code == 200
            ev_id = ev_res.json()["id"]
            assert ev_res.json()["category"] == "credit_liquidity"

            # Radar returns watch_pool item with zero OOS return fields
            radar_res = client.get("/api/events/radar")
            assert radar_res.status_code == 200
            assert "ETag" in radar_res.headers
            radar_304 = client.get(
                "/api/events/radar",
                headers={"If-None-Match": radar_res.headers["ETag"]},
            )
            assert radar_304.status_code == 304
            radar_body = radar_res.json()
            assert radar_body["published_active"] == []
            assert len(radar_body["watch_pool"]) == 1
            wp = radar_body["watch_pool"][0]
            assert wp["key"] == "DXY_WATCH"
            assert wp["triggered_today"] is True
            assert wp["triggered_last_30d"] is True
            # Ensure NO forward outcome keys exist on watch_pool items
            for forbidden in ("historical_impact", "return_63d_pct", "mean_excess_pp", "oos"):
                assert forbidden not in wp

            # Timeline endpoint caches with ETag, returns 304, truncates OOS, exposes 126d/252d
            tl_res = client.get(f"/api/events/{ev_id}/timeline")
            assert tl_res.status_code == 200
            assert "ETag" in tl_res.headers
            tl_304 = client.get(
                f"/api/events/{ev_id}/timeline",
                headers={"If-None-Match": tl_res.headers["ETag"]},
            )
            assert tl_304.status_code == 304
            tl_body = tl_res.json()
            assert tl_body["oos_truncated"] is True
            assert tl_body["category"] == "credit_liquidity"
            assert tl_body["episodes"]
            ep0 = tl_body["episodes"][0]
            assert "return_126d_pct" in ep0 and "return_252d_pct" in ep0 and "runup_63d_pct" in ep0
            assert all(pt["date"] < ev.FINAL_OOS_START for pt in tl_body["price_series"])
            snapshots.append((radar_body["watch_pool"][0], tl_body))

    # 10x OOS price tamper MUST produce byte-identical watch_pool and truncated timeline!
    assert snapshots[0][0] == snapshots[1][0]
    assert snapshots[0][1] == snapshots[1][1]


def test_published_events_radar_and_v21_trial_diagnostics_end_to_end(tmp_path: Path, monkeypatch):
    memo.clear()
    db_file = tmp_path / "radar_pub.sqlite"
    _seed_radar_db(db_file, tamper_oos_prices=False)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    human_tok = "radar-pub-human-token"
    monkeypatch.setenv("TB_HUMAN_TOKEN", human_tok)

    with TestClient(app, headers={"X-TB-Human-Token": human_tok}) as client:
        # Create two orthogonal events: credit_liquidity (DXY) + volatility_tail (VIX)
        p1 = {
            "key": "DXY_HIGH_PUB",
            "name": "美元极端高位",
            "category": "credit_liquidity",
            "rationale": "美元走强后市场表现",
            "conditions": [{"kind": "value", "reading": "DXY", "op": "ge", "threshold": 120.0}],
            "gate": {
                "metric": "return",
                "direction": "better",
                "primary_horizon": 63,
                "min_samples": 100,
                "min_spread_pp": 1.5,
                "min_independent_episodes": 4,
            },
            "prompt_active": "美元高位触发",
            "prompt_inactive": "美元未触发",
        }
        p2 = {
            "key": "VIX_SPIKE_PUB",
            "name": "VIX 恐慌脉冲",
            "category": "volatility_tail",
            "rationale": "波动脉冲后修复",
            "conditions": [{"kind": "value", "reading": "VIX", "op": "ge", "threshold": 30.0}],
            "gate": {
                "metric": "return",
                "direction": "better",
                "primary_horizon": 63,
                "min_samples": 100,
                "min_spread_pp": 1.5,
                "min_independent_episodes": 4,
            },
            "prompt_active": "VIX 恐慌脉冲触发",
            "prompt_inactive": "VIX 未触发",
        }
        e1 = client.post("/api/events", json=p1).json()
        e2 = client.post("/api/events", json=p2).json()

        # Run explore trial and confirm new diagnostic fields are populated cleanly without OOS leak
        tr1 = client.post(
            "/api/events/trials",
            json={"event_id": e1["id"], "hypothesis_family": "fam_fx", "mode": "explore"},
        )
        assert tr1.status_code == 200
        rep1 = tr1.json()["trial"]["report"]
        assert rep1["dsr"] is not None and rep1["dsr"]["k_episodes"] >= 8
        assert rep1["bootstrap_ci"] is not None and rep1["bootstrap_ci"]["n_boot"] == 1000
        assert rep1["wfe_oos"] is None  # strictly sealed in explore mode
        assert len(rep1["cycle_breakdown"]) == 6
        assert all(b["split"] == "dev" for b in rep1["cycle_breakdown"])

        # Run explore for e2 before promote_check (server enforces explore -> pass_dev first).
        tr2 = client.post(
            "/api/events/trials",
            json={"event_id": e2["id"], "hypothesis_family": "fam_vol", "mode": "explore"},
        )
        assert tr2.status_code == 200
        assert tr2.json()["trial"]["verdict"] == "pass_dev"

        # Promote and publish both orthogonal events
        for ev_obj, fam in ((e1, "fam_fx"), (e2, "fam_vol")):
            pr = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_obj["id"],
                    "hypothesis_family": fam,
                    "mode": "promote_check",
                },
            )
            assert pr.status_code == 200
            assert pr.json()["trial"]["verdict"] == "promotable", pr.json()["trial"]["report"][
                "failure_reasons"
            ]
            pub = client.post(f"/api/events/{ev_obj['id']}/publish")
            assert pub.status_code == 200

        radar = client.get("/api/events/radar").json()
        assert radar["events_version"] == "v2.1"
        assert radar["chain_valid"] is True
        assert len(radar["published_active"]) == 2
        assert radar["confluence"]["live_opportunity"]["orthogonal_pillar_count"] == 2
        assert radar["confluence"]["live_opportunity"]["resonance_active"] is True
        assert radar["confluence"]["conflicting"] is False
        first_pub = radar["published_active"][0]
        assert first_pub["current_episode_start"] is not None
        assert first_pub["active_trading_days"] >= 1
        assert [h["horizon_days"] for h in first_pub["historical_impact"]] == [5, 21, 63, 126, 252]
        assert len(first_pub["recent_analogs"]) >= 1
