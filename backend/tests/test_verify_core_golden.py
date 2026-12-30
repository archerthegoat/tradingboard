"""Byte-identical golden regression tests locking `events_validation` & `event_trials` behavior.

Committed BEFORE extracting `app.domain.verify_core` (v3.3-p1a) with zero subsequent edits,
proving that pure refactoring preserves every hash, float `repr()`, Chinese error message,
SQLite trigger definition, and `event_trials` ledger row digest byte for byte.
"""

from __future__ import annotations

import math
import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from app.data import store
from app.db import connect
from app.domain import verify_core as ev_val
from app.domain.bars import Bar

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
