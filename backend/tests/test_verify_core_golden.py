"""Byte-identical golden regression tests locking `events_validation` & `event_trials` behavior.

Committed BEFORE extracting `app.domain.verify_core` (v3.3-p1a) with zero subsequent edits,
proving that pure refactoring preserves every hash, float `repr()`, Chinese error message,
SQLite trigger definition, and `event_trials` ledger row digest byte for byte.
"""

from __future__ import annotations

import hashlib
import math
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

FROZEN_NOW = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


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


def _seed_golden_db(path: Path) -> None:
    conn = connect(path)
    days = _trading_days(4300, start=date(2010, 1, 4))
    oos_idx = next(i for i, d in enumerate(days) if d >= ev_val.FINAL_OOS_START)
    dev_starts = (240, 460, 680, 900, 1220, 1440, 1660, 1880, 2240, 2460, 2680, 2900)
    oos_starts = tuple(oos_idx + 40 + 180 * j for j in range(4))
    dev_rally_days = {k for s in dev_starts for k in range(s + 1, s + 64)}
    oos_move_days = {k for s in oos_starts for k in range(s + 1, s + 64)}

    dxy_vals = [100.0] * len(days)
    for s in (*dev_starts, *oos_starts):
        for k in range(s, min(s + 12, len(days))):
            dxy_vals[k] = 160.0
    for k in range(len(days) - 10, len(days)):
        dxy_vals[k] = 160.0

    rng = random.Random(20261207)
    spx_bars: list[Bar] = []
    dxy_bars: list[Bar] = []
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
                p *= 1.0020 + noise
            else:
                p *= 1.00025 + noise
        else:
            pass
        spx_bars.append(Bar(d, p, p, p, p, 1e8))
        dxy_bars.append(Bar(d, dxy_vals[i], dxy_vals[i], dxy_vals[i], dxy_vals[i], 1e6))
        hyg_bars.append(Bar(d, 80.0, 80.0, 80.0, 80.0, 2e7))
        ief_bars.append(Bar(d, 95.0, 95.0, 95.0, 95.0, 2e7))
        spy_bars.append(Bar(d, p / 10.0, p / 10.0, p / 10.0, p / 10.0, 5e7))
        xlk_bars.append(
            Bar(d, 100.0 + 0.05 * i, 100.0 + 0.05 * i, 100.0 + 0.05 * i, 100.0 + 0.05 * i, 1e7)
        )
        hy_oas_pts.append((d, 2.8))

    for sym, kind, name in (
        ("SPX", "index", "SPX"),
        ("DXY", "index", "DXY"),
        ("HYG", "etf", "HYG"),
        ("IEF", "etf", "IEF"),
        ("SPY", "etf", "SPY"),
        ("XLK", "etf", "XLK"),
    ):
        store.upsert_instrument(conn, sym, kind, name)
    store.upsert_bars(conn, "SPX", spx_bars, "fmp", "t")
    store.upsert_bars(conn, "DXY", dxy_bars, "fmp", "t")
    store.upsert_bars(conn, "HYG", hyg_bars, "fmp", "t")
    store.upsert_bars(conn, "IEF", ief_bars, "fmp", "t")
    store.upsert_bars(conn, "SPY", spy_bars, "fmp", "t")
    store.upsert_bars(conn, "XLK", xlk_bars, "fmp", "t")
    store.upsert_series(conn, "HY_OAS", hy_oas_pts, "fred", "t")
    conn.commit()
    conn.close()


def test_golden_canonical_json_spec_hash_and_errors() -> None:
    spec_a = {
        "z": -0.0,
        "a": [1.00000000004, {"中文": "测试", "flag": True, "none": None}],
        "m": (3, -0.00000000001),
    }
    spec_b = {
        "a": [1.0, {"flag": True, "none": None, "中文": "测试"}],
        "m": [3, 0.0],
        "z": 0.0,
    }
    expected_json = (
        '{"a":[1.0,{"flag":true,"none":null,"\\u4e2d\\u6587":"\\u6d4b\\u8bd5"}],'
        '"m":[3,0.0],"z":0.0}'
    )
    expected_hash = "23e3c6f7acec1c585bfd73cf6f7ead0d9456e49feeed22d95fd9c7c7ffce9e1a"

    assert ev_val.canonical_json(spec_a) == expected_json
    assert ev_val.canonical_spec_hash(spec_a) == expected_hash
    assert ev_val.canonical_spec_hash(spec_b) == expected_hash

    with pytest.raises(ValueError, match="canonical_spec_hash 不允许 NaN 或 Inf 数值"):
        ev_val.canonical_spec_hash({"x": math.nan})
    with pytest.raises(TypeError, match="canonical_spec_hash 不支持的类型：set"):
        ev_val.canonical_spec_hash({"x": {1, 2}})

    assert ev_val.normalize_state(None) is None
    assert ev_val.normalize_state("  UNKNOWN ") is None
    assert ev_val.normalize_state("") is None
    assert ev_val.normalize_state(" Alert ") == "alert"


def test_golden_fingerprint_seed_embargo_and_recheck() -> None:
    spec_hash = "23e3c6f7acec1c585bfd73cf6f7ead0d9456e49feeed22d95fd9c7c7ffce9e1a"
    dates = ["2020-01-02", "2020-01-03", "2022-11-30", "2022-12-01", "2023-01-03"]
    prices = [3257.85, 3234.85, 4080.11, 4076.57, 3824.14]
    cells = [
        ("normal", "normal"),
        ("alert", "unknown"),
        ("high", " HIGH "),
        ("normal", "normal"),
        ("high", "high"),
    ]
    extra = {
        "VIX": [("2020-01-02", 12.47), ("2022-12-01", 19.84)],
        "US3M": [("2020-01-02", 1.54)],
    }

    fp = ev_val.compute_data_fingerprint(dates, prices, regime_cells=cells, extra_series=extra)
    assert fp == "648cc717dfae24adfa049c7191c4782a2e097113a42a626bfb2d3281b3507fd1"

    # Mutating OOS (>= 2022-12-01) must leave fingerprint byte-identical.
    fp_mut = ev_val.compute_data_fingerprint(
        dates,
        [3257.85, 3234.85, 4080.11, 99999.0, 1.0],
        regime_cells=cells,
        extra_series={"VIX": [("2020-01-02", 12.47), ("2022-12-01", 99.9)], "US3M": extra["US3M"]},
    )
    assert fp_mut == fp

    seed_int, seed_hex = ev_val.derive_perm_seed(spec_hash, fp)
    assert seed_int == 5147334962625788149
    assert seed_hex == "476f01e0734238f5"

    assert ev_val.effective_embargo_sessions(["2022-11-29", "2022-11-30"]) == 21
    assert ev_val.effective_embargo_sessions(["2022-11-15"]) == 10
    assert ev_val.effective_embargo_sessions(["2020-01-02"]) == 0
    assert ev_val.compute_insufficient_oos_recheck_after("2025-06-30", 1) == "2025-12-29"
    assert ev_val.compute_insufficient_oos_recheck_after("2025-06-30", 2) == "2026-06-29"


def test_golden_norm_dsr_bootstrap_and_fdr_exact_repr() -> None:
    norm_vals = [
        ev_val.norm_cdf(-2.5),
        ev_val.norm_cdf(0.0),
        ev_val.norm_cdf(1.96),
        ev_val.norm_ppf(0.001),
        ev_val.norm_ppf(0.5),
        ev_val.norm_ppf(0.975),
        ev_val.norm_ppf(0.999),
    ]
    assert [repr(v) for v in norm_vals] == [
        "0.006209665325776159",
        "0.5",
        "0.9750021048517796",
        "-3.090232304709404",
        "0.0",
        "1.959963986120195",
        "3.090232304709404",
    ]

    ep_vals = [2.4, 3.1, 1.8, 4.5, 2.9, 3.6, 1.2, 5.1, 2.7, 3.3]
    dsr = ev_val.compute_deflated_sharpe_ratio(ep_vals, n_trials=25, empirical_sr_var=0.18)
    assert dsr == ev_val.DeflatedSharpeResult(
        dsr=0.9991,
        sr_episode=2.6256,
        sr_star=0.8473,
        skewness=0.2126,
        kurtosis=2.4362,
        n_trials=25,
        k_episodes=10,
        valid=True,
        reason=None,
    )

    boot = ev_val.compute_bootstrap_ci(ep_vals, perm_seed="476f01e0734238f5", n_boot=1000)
    assert boot == ev_val.BootstrapCiResult(
        mean_pp=3.06,
        ci_low_pp=2.39,
        ci_high_pp=3.73,
        n_boot=1000,
        k_episodes=10,
        excludes_zero=True,
    )

    fdr = ev_val.evaluate_simes_bh_fdr(
        [
            ev_val.FdrTrialInput("h1", "fam_a", 0.004, True),
            ev_val.FdrTrialInput("h1", "fam_a", 0.500, False),
            ev_val.FdrTrialInput("h2", "fam_a", 0.045, True),
            ev_val.FdrTrialInput("h3", "fam_b", 0.080, True),
            ev_val.FdrTrialInput("h4", "fam_c", 0.250, True),
        ],
        alpha=0.10,
    )
    assert fdr.m_families == 3
    assert fdr.passing_families == 1
    assert repr(fdr.families["fam_a"].q_value) == "0.024"
    assert repr(fdr.families["fam_a"].bh_threshold) == "0.03333333333333333"
    assert fdr.families["fam_a"].passed is True
    assert fdr.families["fam_b"].passed is False
    assert fdr.specs["h1"].passed is True
    assert fdr.specs["h2"].passed is False
    assert repr(fdr.specs["h1"].within_family_threshold) == "0.016666666666666666"


def test_golden_end_to_end_event_trials_ledger_byte_identical(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "golden_trials.sqlite"
    _seed_golden_db(db_path)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    app.dependency_overrides[get_now] = lambda: FROZEN_NOW

    spec_payload = {
        "key": "golden_dxy_sig",
        "name": "黄金基准美元信号",
        "rationale": "验证 verify_core 抽离前后账本逐字节一致",
        "conditions": [{"kind": "value", "reading": "DXY", "op": "ge", "threshold": 130.0}],
        "gate": {
            "metric": "return",
            "direction": "better",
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

    human_tok = "golden-human-token"
    monkeypatch.setenv("TB_HUMAN_TOKEN", human_tok)
    try:
        with TestClient(app, headers={"X-TB-Human-Token": human_tok}) as client:
            c_res = client.post("/api/events", json=spec_payload)
            assert c_res.status_code == 200
            ev_id = c_res.json()["id"]

            e_res = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_id,
                    "hypothesis_family": "golden_fx",
                    "mode": "explore",
                    "actor": "human",
                },
            )
            assert e_res.status_code == 200

            p_res = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_id,
                    "hypothesis_family": "golden_fx",
                    "mode": "promote_check",
                    "actor": "human",
                },
            )
            assert p_res.status_code == 200

            pub_res = client.post(f"/api/events/{ev_id}/publish")
            assert pub_res.status_code == 200
            assert pub_res.json()["status"] == "published"
    finally:
        app.dependency_overrides.clear()

    conn = connect(db_path)
    try:
        assert store.verify_event_trial_chain(conn) == (True, [])
        stored_triggers = {
            str(row[0]): store._norm_trigger_sql(str(row[1] or ""))
            for row in conn.execute(
                "SELECT name, sql FROM sqlite_master "
                "WHERE type = 'trigger' AND tbl_name = 'event_trials'"
            )
        }
        for name, expected_sql in store.EVENT_TRIAL_TRIGGER_SQL.items():
            assert stored_triggers[name] == store._norm_trigger_sql(expected_sql)

        rows = [
            dict(r) for r in conn.execute("SELECT * FROM event_trials ORDER BY id ASC").fetchall()
        ]
        assert len(rows) == 2

        r1, r2 = rows
        expected_spec = "9146aeb6b45699a44dd962dcfe2a5c58d8604a4440914e81cc45e359e9e5f481"
        expected_fp = "45bdcc333ff5d005fa74b295e90afc05928ed756a45f72731ba1b4461e465ae5"
        expected_r1_hash = "da74c78647a7361aff645b652b47285c5f5dac124cd7ec40eb38acfce1c4f9f7"
        expected_r2_hash = "73d734515579a57cf7bf9a66f715eec5b003ed9877265699e3c62d5c0c77db7a"

        assert r1["mode"] == "explore"
        assert r1["verdict"] == "pass_dev"
        assert r1["spec_hash"] == expected_spec
        assert r1["data_fingerprint"] == expected_fp
        assert r1["perm_seed"] == "d4fb62858ba349a1"
        assert repr(r1["stat_obs"]) == "11.2058"
        assert repr(r1["p_value"]) == "4.99975e-05"
        assert r1["prev_row_hash"] is None
        assert r1["row_hash"] == expected_r1_hash
        assert (
            hashlib.sha256(r1["report_json"].encode("utf-8")).hexdigest()
            == "2b962a27ee852f50cea1388cfbd01b4601b56457ce12a260d4ae1586979c7e45"
        )

        assert r2["mode"] == "promote_check"
        assert r2["verdict"] == "promotable"
        assert r2["spec_hash"] == expected_spec
        assert r2["data_fingerprint"] == expected_fp
        assert r2["perm_seed"] == "d4fb62858ba349a1"
        assert repr(r2["stat_obs"]) == "11.2058"
        assert repr(r2["p_value"]) == "4.99975e-05"
        assert r2["prev_row_hash"] == expected_r1_hash
        assert r2["row_hash"] == expected_r2_hash
        assert (
            hashlib.sha256(r2["report_json"].encode("utf-8")).hexdigest()
            == "747046cc5a294bc7fbc3988429fc3053eebef75ac341b044b0739d6e64179970"
        )
    finally:
        conn.close()
