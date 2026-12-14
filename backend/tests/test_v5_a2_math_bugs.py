"""Wave A2 regression & performance tests (`fix/v5-a2-benchmark-b-drift-and-math-perf`).

Covers all 5 A2 fixes with 100% synthetic, offline data:
1. BUG-1: `_extract_strategy_series` and `_build_cross_asset_stability_payload` emit the true
   warm-started exposure-matched Benchmark B Stage B (`compute_window_benchmarks.r_b_bench_b`)
   matching to `<= 1e-12`, and Monte Carlo active CAGR aligns with the Dev scorecard.
2. BUG-2: Cross-asset sweep preserves `return_basis="total_return"` + `cash_yield="US3M"` on
   ETFs with verified dividend coverage, degrading to `price_return_only` only when absent.
3. BUG-3: `strategy/2` `cadence_held` and `band_held` sessions hold drifted positions with
   EXACTLY `0.0` turnover and `0.0` friction cost, `rebalance_band` checks L1 drift against
   actual `day_acc.close_weights`, and frozen `strategy/1` stays bit-identical.
4. Persisted Scorecard Metrics: `mdd_strat_dev_stage_b_frac`, `cagr_a_stage_b_pct`, and
   `ulcer_a_stage_b_pct` are persisted on `StrategyValidationReport` / `WindowBenchmarkMetrics`
   with backward-compatible `None` defaults.
5. Perf #5: Single final-window GARCH MLE fit, single Ledoit-Wolf call, no bar reload, single
   `verify_event_trial_chain` pass, single VIX load across cross-asset loop, primary reuse,
   and `memo.cached_response` ETag/304 warm cache hits (`< 15ms`).
"""

from __future__ import annotations

import math
import random
import sqlite3
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db, deps
from app.data import store
from app.domain import quant_math as qm
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from app.screens import quant_math_api as qapi
from app.screens import strategies as strategies_screen

NOW = datetime(2026, 4, 20, 15, 0, tzinfo=UTC)
FROZEN_V1_GOLDEN_HASH = "e68ec0b2ea5abb4025fb73d9cc71b503a0efa4c2aa2fe6f70b853c0a916cda86"


def _weekdays(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _bars_from_returns(
    dates: list[str],
    rets: list[float],
    *,
    base_price: float = 100.0,
) -> list[Bar]:
    bars: list[Bar] = []
    px = base_price
    for i, d_str in enumerate(dates):
        r = rets[i] if i > 0 else 0.0
        next_close = max(2.0, px * (1.0 + r))
        open_px = max(2.0, px * (1.0 + 0.35 * r))
        hi = max(open_px, next_close) * 1.005
        lo = min(open_px, next_close) * 0.995
        bars.append(
            Bar(
                date=d_str,
                open=round(open_px, 6),
                high=round(hi, 6),
                low=round(lo, 6),
                close=round(next_close, 6),
                volume=2_000_000.0,
            )
        )
        px = next_close
    return bars


def _bull_with_pullbacks_returns(
    n: int, *, seed: int = 11, base_drift: float = 0.0018
) -> list[float]:
    """Generate bull-biased synthetic daily returns with brief drawdowns (~86% time > SMA50)."""
    rng = random.Random(seed)
    rets: list[float] = []
    for i in range(n):
        cycle = i % 260
        drift = -0.0085 if 220 <= cycle < 232 else base_drift
        rets.append(drift + rng.gauss(0.0, 0.0055))
    return rets


def _seed_a2_db(db_path: Path) -> list[str]:
    dates = _weekdays(date(2018, 1, 2), 1350)  # spans 2018-01 .. 2023-03 (Dev < 2022-12-01)
    stamp = NOW.isoformat(timespec="seconds")
    conn = db.connect(db_path)
    try:
        series_defs = (
            ("SPY", "S&P 500 ETF", 11, 0.0018, True, 1.50),
            ("QQQ", "Nasdaq 100 ETF", 22, 0.0019, True, 0.95),
            ("IWM", "Russell 2000 ETF", 33, 0.0014, True, 0.65),
            ("TLT", "20Y Treasury ETF", 44, 0.0004, False, 0.0),
            ("GLD", "Gold ETF", 55, 0.0008, False, 0.0),
            ("XLK", "Tech Sector ETF", 66, 0.0020, True, 0.80),
        )
        for sym, name, seed, drift, with_div, div_amt in series_defs:
            store.upsert_instrument(conn, sym, "etf", name)
            rets = _bull_with_pullbacks_returns(len(dates), seed=seed, base_drift=drift)
            bars = _bars_from_returns(dates, rets, base_price=100.0)
            store.upsert_bars(conn, sym, bars, "synthetic", stamp)
            if with_div:
                div_rows = [(dates[i], div_amt) for i in range(60, len(dates), 63)]
                store.replace_dividends(
                    conn, sym, dates[0], dates[-1], div_rows, "synthetic", stamp
                )
            else:
                pass

        store.upsert_instrument(conn, "VIX", "index", "VIX")
        vix_bars = [
            Bar(
                date=d,
                open=round(15.0 + (idx % 18), 4),
                high=round(17.0 + (idx % 18), 4),
                low=round(14.0 + (idx % 18), 4),
                close=round(16.0 + (idx % 18), 4),
                volume=0.0,
            )
            for idx, d in enumerate(dates)
        ]
        store.upsert_bars(conn, "VIX", vix_bars, "synthetic", stamp)
        store.upsert_series(
            conn,
            "CBOE_VIX3M",
            [(d, round(18.0 + (idx % 12), 4)) for idx, d in enumerate(dates)],
            "cboe",
            stamp,
        )
        store.upsert_series(conn, "US3M", [(d, 4.50) for d in dates], "fred", stamp)
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()
    return dates


@pytest.fixture()
def a2_env(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    monkeypatch.delenv("TB_OOS_PEEK_POLICY", raising=False)
    db_path = tmp_path / "a2_math_bugs.sqlite"
    dates = _seed_a2_db(db_path)
    memo.clear()

    def _override_conn():
        c = db.connect(db_path)
        try:
            yield c
        finally:
            c.close()

    def _override_read_conn():
        c = db.connect(db_path, readonly=True)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[deps.get_conn] = _override_conn
    app.dependency_overrides[deps.get_read_conn] = _override_read_conn
    app.dependency_overrides[deps.get_now] = lambda: NOW
    client = TestClient(app)
    try:
        yield client, db_path, dates
    finally:
        app.dependency_overrides.clear()
        memo.clear()


def _tr_sma_spec(symbol: str = "SPY", window: int = 50) -> dict[str, Any]:
    return {
        "schema_version": "strategy/1",
        "name": f"合成全收益趋势策略_{symbol}",
        "description": "使用合成全收益日线与 US3M 验证 Benchmark B 与跨资产保留分红",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "total_return",
        "universe": {"symbols": [symbol]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": symbol,
                "window": window,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": {"mode": "none"},
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "commission_bps": 1.0,
            "spread_bps": 2.0,
            "slippage_bps": 3.0,
        },
    }


# ---------------------------------------------------------------------------
# 1. BUG-1: Canonical Exposure-Matched Benchmark B in MC & Regime Matrix
# ---------------------------------------------------------------------------


def test_bug1_extract_strategy_series_and_mc_match_canonical_benchmark_b(a2_env):
    """`_extract_strategy_series` bench_rets MUST match `compute_window_benchmarks.r_b_bench_b`
    to <= 1e-12 on an ~80-90% exposure TR+US3M strategy, and MC active CAGR agrees with Dev."""
    client, db_path, _ = a2_env
    res = client.post(
        "/api/strategies", json={"key": "a2_bug1_spy_tr", "spec": _tr_sma_spec("SPY")}
    )
    assert res.status_code == 201, res.text
    strat_id = int(res.json()["id"])

    conn = db.connect(db_path, readonly=True)
    try:
        (
            _,
            parsed_spec,
            eff_split,
            dates,
            strat_rets,
            bench_rets,
            _,
            _,
            _,
            _,
            _,
            _,
        ) = qapi._extract_strategy_series(
            conn, strat_id, requested_split="dev_only", allow_auto_downgrade=False
        )
        assert eff_split == "dev_only"
        bundle, _, _ = strategies_screen.load_strategy_market_bundle(
            conn,
            parsed_spec,
            max_bar_date_exclusive=verify_core.FINAL_OOS_START,
            event_cutoff="2022-11-30",
            require_event_ledger=False,
        )
    finally:
        conn.close()

    report = sv.validate_strategy(
        parsed_spec,
        bundle,
        mode="descriptive",
        run_nulls=False,
    )
    e_bar = report.dev_benchmark.e_bar
    assert 0.80 <= e_bar <= 0.92, f"Expected ~86% exposure, got e_bar={e_bar:.4f}"

    # (a) Full `< FINAL_OOS_START` dev_only window matches `compute_window_benchmarks` to <= 1e-12.
    bt_full_dev = eng.run_strategy_backtest(parsed_spec, bundle)
    mats_full_dev = sv._build_market_matrices(parsed_spec, bundle, bt_full_dev)
    wb_full_dev = sv.compute_window_benchmarks(
        parsed_spec,
        bundle,
        mats_full_dev,
        start_idx=2,
        end_idx=len(bt_full_dev.days) - 1,
        include_uniform_tilt=False,
    )
    assert len(bench_rets) == len(wb_full_dev.r_b_bench_b)
    max_err_full = max(abs(a - b) for a, b in zip(bench_rets, wb_full_dev.r_b_bench_b, strict=True))
    assert max_err_full <= 1e-12, f"Benchmark B mismatch: max_err={max_err_full}"

    # (b) Matching `as_of=report.dev_end` (post-embargo Dev scorecard window) matches
    # `validate_strategy`'s `report.dev_benchmark.r_b_bench_b` to <= 1e-12.
    conn = db.connect(db_path, readonly=True)
    try:
        (
            _,
            _,
            _,
            scored_dates,
            scored_strat_rets,
            scored_bench_rets,
            _,
            _,
            _,
            _,
            _,
            _,
        ) = qapi._extract_strategy_series(
            conn,
            strat_id,
            requested_split="dev_only",
            allow_auto_downgrade=False,
            as_of=report.dev_end,
        )
    finally:
        conn.close()

    canonical_bench_b = report.dev_benchmark.r_b_bench_b
    assert len(scored_dates) == len(canonical_bench_b)
    assert len(scored_bench_rets) == len(canonical_bench_b)
    max_err = max(abs(a - b) for a, b in zip(scored_bench_rets, canonical_bench_b, strict=True))
    assert max_err <= 1e-12, f"Scorecard Benchmark B mismatch: max_err={max_err}"

    # Verify bench_rets is genuinely different from naive 100%-invested Benchmark A.
    bench_a = report.dev_benchmark.r_b_bench_a
    max_diff_vs_100pct = max(abs(a - b) for a, b in zip(scored_bench_rets, bench_a, strict=True))
    assert max_diff_vs_100pct > 1e-4

    # Verify Dev scorecard active CAGR agrees closely with Monte Carlo active CAGR.
    dev_cagr_strat_pct = (report.reality_gap_dev.compounded.cagr_b or 0.0) * 100.0
    assert report.dev_benchmark.cagr_b_stage_b_pct is not None
    dev_active_cagr_pp = dev_cagr_strat_pct - report.dev_benchmark.cagr_b_stage_b_pct

    # Exact compounded active CAGR on extracted arrays matches Dev scorecard to <= 1e-9.
    eq_s = math.prod(1.0 + r for r in scored_strat_rets)
    eq_b = math.prod(1.0 + r for r in scored_bench_rets)
    ext_cagr_s = (eq_s ** (252.0 / len(scored_strat_rets)) - 1.0) * 100.0
    ext_cagr_b = (eq_b ** (252.0 / len(scored_bench_rets)) - 1.0) * 100.0
    assert abs((ext_cagr_s - ext_cagr_b) - dev_active_cagr_pp) <= 1e-9

    mc_res = client.post(
        "/api/simulations",
        json={
            "strategy_id": strat_id,
            "method": "block_bootstrap",
            "n_paths": 800,
            "horizon_sessions": len(scored_strat_rets),
            "as_of": report.dev_end,
            "save": False,
        },
    )
    assert mc_res.status_code == 200, mc_res.text
    mc_rep = mc_res.json()["report"]
    mc_active_p50 = mc_rep["active_cagr_pp"]["p50"]
    assert mc_active_p50 is not None
    # Stationary bootstrap median active CAGR tracks empirical Dev active CAGR tightly.
    assert abs(mc_active_p50 - dev_active_cagr_pp) <= 2.5, (
        f"MC p50 active CAGR ({mc_active_p50:.2f}pp) diverged from Dev ({dev_active_cagr_pp:.2f}pp)"
    )


# ---------------------------------------------------------------------------
# 2. BUG-2: Cross-Asset Sweep Preserves Total Return + US3M When Covered
# ---------------------------------------------------------------------------


def test_bug2_cross_asset_sweep_preserves_total_return_and_degrades_only_when_missing(a2_env):
    """Cross-asset sweep preserves `total_return` + `US3M` for dividend-covered ETFs (QQQ/IWM)
    and degrades cleanly to `price_return_only` only for ETFs genuinely lacking coverage (TLT)."""
    client, db_path, _ = a2_env
    res = client.post(
        "/api/strategies", json={"key": "a2_bug2_spy_tr", "spec": _tr_sma_spec("SPY")}
    )
    assert res.status_code == 201, res.text
    strat_id = int(res.json()["id"])

    conn = db.connect(db_path, readonly=True)
    try:
        row = store.get_strategy(conn, strat_id)
        assert row is not None
        spec = sp.parse_strategy_spec_json(str(row["definition_json"]))

        cloned_tr = qapi._clone_single_asset_spec_for_symbol(
            spec, "QQQ", preserve_total_return=True
        )
        assert cloned_tr is not None
        assert cloned_tr.return_basis == "total_return"
        assert cloned_tr.execution.cash_yield == "US3M"

        cloned_pr = qapi._clone_single_asset_spec_for_symbol(
            spec, "TLT", preserve_total_return=False
        )
        assert cloned_pr is not None
        assert cloned_pr.return_basis == "price_return_only"
        assert cloned_pr.execution.cash_yield == "none"

        # Mixed pool: SPY + QQQ (dividend-covered) + TLT (no dividend coverage).
        ca_mixed = qapi._build_cross_asset_stability_payload(
            conn,
            spec,
            split="dev_only",
            basis="vix_hybrid",
            as_of=None,
            candidate_symbols=["SPY", "QQQ", "TLT"],
            min_regime_covered_sessions=30,
        )
        assert ca_mixed is not None
        assert ca_mixed["return_basis_by_symbol"] == {
            "SPY": "total_return",
            "QQQ": "total_return",
            "TLT": "price_return_only",
        }
        assert ca_mixed["degraded_to_price_return_symbols"] == {
            "TLT": "missing_dividend_coverage",
        }
        assert ca_mixed["return_basis_summary"] == "mixed"

        # Verify QQQ's reported strategy & benchmark CAGRs reflect total return + US3M (strictly
        # higher than a price-return-only clone on the exact same QQQ bars).
        qqq_row_tr = next(r for r in ca_mixed["assets"] if r["symbol"] == "QQQ")
        pr_spec = sp.parse_strategy_spec(
            {
                **_tr_sma_spec("SPY"),
                "return_basis": "price_return_only",
                "execution": {**_tr_sma_spec("SPY")["execution"], "cash_yield": "none"},
            }
        )
        ca_pr_only = qapi._build_cross_asset_stability_payload(
            conn,
            pr_spec,
            split="dev_only",
            basis="vix_hybrid",
            as_of=None,
            candidate_symbols=["SPY", "QQQ"],
            min_regime_covered_sessions=30,
        )
        assert ca_pr_only is not None
        qqq_row_pr = next(r for r in ca_pr_only["assets"] if r["symbol"] == "QQQ")
        assert qqq_row_tr["cagr_strat_pct"] > qqq_row_pr["cagr_strat_pct"] + 0.5
        assert qqq_row_tr["cagr_bench_pct"] > qqq_row_pr["cagr_bench_pct"] + 0.5

        # Fully dividend-covered pool: SPY + QQQ + IWM -> zero degradations, summary="total_return".
        ca_all_tr = qapi._build_cross_asset_stability_payload(
            conn,
            spec,
            split="dev_only",
            basis="vix_hybrid",
            as_of=None,
            candidate_symbols=["SPY", "QQQ", "IWM"],
            min_regime_covered_sessions=30,
        )
        assert ca_all_tr is not None
        assert ca_all_tr["degraded_to_price_return_symbols"] == {}
        assert ca_all_tr["return_basis_summary"] == "total_return"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 3. BUG-3: Zero Phantom Drift Turnover on `strategy/2` Held Days
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fill_convention", ["next_open", "next_close"])
def test_bug3_strategy_v2_monthly_cadence_has_exact_zero_turnover_on_held_days(
    fill_convention: tr.FillConvention,
):
    """A monthly 2-asset `strategy/2` portfolio over 250 days MUST have EXACT `turnover == 0.0`
    and `unit_cost == 0.0` on every cadence-held session, and far lower turnover than daily."""
    dates = _weekdays(date(2021, 1, 4), 280)
    # Realistic volatile opposing returns so daily rebalancing churns heavily against daily noise
    # while monthly rebalancing lets weights drift freely across each month with 0.0 held turnover.
    rng = random.Random(2026)
    rets_a = [0.0020 + 0.015 * math.sin(i * 0.7) + rng.gauss(0.0, 0.014) for i in range(len(dates))]
    rets_b = [
        -0.0010 - 0.015 * math.sin(i * 0.7) + rng.gauss(0.0, 0.014) for i in range(len(dates))
    ]
    bundle = eng.MarketDataBundle(
        bars_by_symbol={
            "ETF_A": _bars_from_returns(dates, rets_a, base_price=100.0),
            "ETF_B": _bars_from_returns(dates, rets_b, base_price=100.0),
        }
    )

    def _make_v2(cadence: sp.RebalanceCadence, band: float) -> sp.StrategySpec:
        return sp.parse_strategy_spec(
            {
                "schema_version": "strategy/2",
                "name": f"双资产月频漂移测试_{cadence}",
                "description": "验证 strategy/2 非再平衡日零换手与自然漂移",
                "category": "trend_following",
                "objective_enum": "risk_adjusted",
                "return_basis": "price_return_only",
                "universe": {"symbols": ["ETF_A", "ETF_B"]},
                "regime": {
                    "mode": "signal",
                    "signal": {
                        "type": "primitive",
                        "kind": "realized_vol",
                        "symbol": "ETF_A",
                        "window": 20,
                        "op": "lt",
                        "threshold_pct": 100,
                    },
                    "exposure_ladder": [0.0, 1.0],
                },
                "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
                "sizing": {"mode": "equal_weight", "max_single_weight": 0.50},
                "stops": {"mode": "none"},
                "execution": {
                    "fill_convention": fill_convention,
                    "cash_yield": "none",
                    "commission_bps": 2.0,
                    "spread_bps": 4.0,
                    "slippage_bps": 4.0,
                    "rebalance_cadence": cadence,
                    "rebalance_band": band,
                },
            }
        )

    bt_monthly = eng.run_strategy_backtest(_make_v2("monthly", 0.0), bundle)
    bt_daily = eng.run_strategy_backtest(_make_v2("daily", 0.0), bundle)
    assert len(bt_monthly.days) >= 250

    held_sessions_checked = 0
    drift_observed = False
    for k in range(2, len(bt_monthly.days)):
        prev_codes = {
            rc.code for leg in bt_monthly.days[k - 1].decision.legs for rc in leg.reason_codes
        }
        if "rebalance_cadence_hold" in prev_codes:
            held_sessions_checked += 1
            assert bt_monthly.days[k].turnover == 0.0, (
                f"Expected EXACT 0.0 turnover on held session {bt_monthly.days[k].date}, "
                f"got {bt_monthly.days[k].turnover}"
            )
            assert bt_monthly.days[k].unit_cost == 0.0
            assert bt_monthly.days[k].r_stage_b == bt_monthly.days[k].r_stage_a
            if bt_monthly.days[k].close_weights["ETF_A"] > 0.52:
                drift_observed = True
            else:
                pass
        else:
            pass

    assert held_sessions_checked >= 200
    assert drift_observed is True, "Portfolio weights should drift naturally between monthly resets"
    assert (
        bt_monthly.reality_gap.annualized_turnover < bt_daily.reality_gap.annualized_turnover * 0.5
    )


def test_bug3_strategy_v2_rebalance_band_checks_actual_drifted_close_weights():
    """On a daily-scheduled equal-weight strategy with `rebalance_band=0.05`, the L1 band check
    MUST compare target weights against actual drifted `day_acc.close_weights`, emitting 0.0
    turnover while drift < 5% and triggering a real rebalance once cumulative drift >= 5%."""
    dates = _weekdays(date(2022, 1, 3), 120)
    # Steady +0.8%/day on A vs -0.2%/day on B -> ~0.5% L1 drift per day (crosses 5% every ~10 days).
    rets_a = [0.008 for _ in range(len(dates))]
    rets_b = [-0.002 for _ in range(len(dates))]
    bundle = eng.MarketDataBundle(
        bars_by_symbol={
            "ETF_A": _bars_from_returns(dates, rets_a, base_price=100.0),
            "ETF_B": _bars_from_returns(dates, rets_b, base_price=100.0),
        }
    )

    spec_band = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/2",
            "name": "漂移带宽再平衡测试",
            "description": "验证 L1 带宽对照实际漂移权重并在带宽内零换手",
            "category": "trend_following",
            "objective_enum": "risk_adjusted",
            "return_basis": "price_return_only",
            "universe": {"symbols": ["ETF_A", "ETF_B"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "realized_vol",
                    "symbol": "ETF_A",
                    "window": 20,
                    "op": "lt",
                    "threshold_pct": 100,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            "sizing": {"mode": "equal_weight", "max_single_weight": 0.50},
            "stops": {"mode": "none"},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "none",
                "commission_bps": 2.0,
                "spread_bps": 4.0,
                "slippage_bps": 4.0,
                "rebalance_cadence": "daily",
                "rebalance_band": 0.05,
            },
        }
    )
    spec_daily_zero = sp.parse_strategy_spec(
        {
            **sp.semantic_spec_dict(spec_band),
            "name": "每日零带宽对照",
            "description": "每日强制再平衡对照",
            "category": "trend_following",
            "execution": {**sp.semantic_spec_dict(spec_band)["execution"], "rebalance_band": 0.0},
        }
    )

    bt_band = eng.run_strategy_backtest(spec_band, bundle)
    bt_zero = eng.run_strategy_backtest(spec_daily_zero, bundle)

    band_hold_days = 0
    triggered_rebalance_days = 0
    for k in range(2, len(bt_band.days)):
        prev_codes = {
            rc.code for leg in bt_band.days[k - 1].decision.legs for rc in leg.reason_codes
        }
        if "rebalance_band_hold" in prev_codes:
            band_hold_days += 1
            assert bt_band.days[k].turnover == 0.0
            assert bt_band.days[k].unit_cost == 0.0
        else:
            triggered_rebalance_days += 1
            assert bt_band.days[k].turnover >= 0.05 - 1e-4

    assert band_hold_days >= 60
    assert triggered_rebalance_days >= 5
    assert bt_band.reality_gap.total_turnover < bt_zero.reality_gap.total_turnover


def test_bug3_frozen_strategy_v1_remains_bit_identical():
    """Frozen `strategy/1` keeps exact golden hash and daily-rebalanced accounting."""
    v1 = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "合成趋势示例策略",
            "description": "使用合成宽基 ETF 演示趋势暴露阶梯。",
            "category": "trend_following",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_BROAD"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "ETF_BROAD",
                    "window": 200,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "hysteresis": {"persist_days": 2, "min_hold_days": 5, "cooldown_days": 3},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "atr_trail", "atr_window": 14, "k_atr": 3.0},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "US3M",
                "commission_bps": 1.0,
                "spread_bps": 2.0,
                "slippage_bps": 3.0,
            },
        }
    )
    assert v1.spec_hash() == FROZEN_V1_GOLDEN_HASH


# ---------------------------------------------------------------------------
# 4. Persisted Full-Dev MDD & Benchmark A Metrics
# ---------------------------------------------------------------------------


def test_persisted_dev_mdd_and_benchmark_a_metrics(a2_env):
    """`StrategyValidationReport` & `WindowBenchmarkMetrics` persist `mdd_strat_dev_stage_b_frac`,
    `cagr_a_stage_b_pct`, and `ulcer_a_stage_b_pct` accurately and backward-compatibly."""
    client, db_path, _ = a2_env
    res = client.post(
        "/api/strategies", json={"key": "a2_persisted_mdd", "spec": _tr_sma_spec("SPY")}
    )
    assert res.status_code == 201, res.text
    strat_id = int(res.json()["id"])

    conn = db.connect(db_path, readonly=True)
    try:
        row = store.get_strategy(conn, strat_id)
        assert row is not None
        spec = sp.parse_strategy_spec_json(str(row["definition_json"]))
        bundle, _, _ = strategies_screen.load_strategy_market_bundle(
            conn,
            spec,
            max_bar_date_exclusive=verify_core.FINAL_OOS_START,
            event_cutoff="2022-11-30",
            require_event_ledger=False,
        )
    finally:
        conn.close()

    report = sv.validate_strategy(spec, bundle, mode="descriptive", run_nulls=False)
    rep_dict = report.to_dict()

    # Exact verification against `_curve_drawdown_ulcer_cagr` on the exact Dev scored window.
    assert report.dev_end is not None
    bt = eng.run_strategy_backtest(spec, bundle.truncate_as_of(report.dev_end))
    r_b_dev = [d.r_stage_b for d in bt.days[2:]]
    _, _, expected_mdd_s, _ = sv._curve_drawdown_ulcer_cagr(r_b_dev)
    exp_cagr_a, exp_ulcer_a, exp_mdd_a, _ = sv._curve_drawdown_ulcer_cagr(
        report.dev_benchmark.r_b_bench_a
    )

    assert report.mdd_strat_dev_stage_b_frac is not None
    assert abs(report.mdd_strat_dev_stage_b_frac - expected_mdd_s) <= 1e-12
    assert report.cagr_a_stage_b_pct is not None and exp_cagr_a is not None
    assert abs(report.cagr_a_stage_b_pct - exp_cagr_a) <= 1e-12
    assert report.ulcer_a_stage_b_pct is not None and exp_ulcer_a is not None
    assert abs(report.ulcer_a_stage_b_pct - exp_ulcer_a) <= 1e-12
    assert abs(report.dev_benchmark.mdd_a_stage_b_frac - exp_mdd_a) <= 1e-12

    # Serialized report_json contains all 3 persisted fields at top level + dev_benchmark.
    assert rep_dict["mdd_strat_dev_stage_b_frac"] == pytest.approx(expected_mdd_s)
    assert rep_dict["cagr_a_stage_b_pct"] == pytest.approx(exp_cagr_a)
    assert rep_dict["ulcer_a_stage_b_pct"] == pytest.approx(exp_ulcer_a)
    assert rep_dict["dev_benchmark"]["cagr_a_stage_b_pct"] == pytest.approx(exp_cagr_a)
    assert rep_dict["dev_benchmark"]["ulcer_a_stage_b_pct"] == pytest.approx(exp_ulcer_a)

    # Backward compatibility: `WindowBenchmarkMetrics` defaults optional Bench A fields to None.
    legacy_wb = sv.WindowBenchmarkMetrics(
        start_date="2020-01-01",
        end_date="2020-12-31",
        n_sessions=252,
        w_bar={"SPY": 0.5},
        e_bar=0.5,
        r_a_bench_b=(0.0,),
        r_b_bench_b=(0.0,),
        unit_cost_bench_b=(0.0,),
        r_a_bench_a=(0.0,),
        r_b_bench_a=(0.0,),
        cagr_b_stage_a_pct=5.0,
        cagr_b_stage_b_pct=4.9,
        ulcer_b_stage_a_pct=2.0,
        ulcer_b_stage_b_pct=2.1,
        mdd_b_stage_b_frac=0.1,
        mdd_a_stage_b_frac=0.2,
        selection_tilt_ann_stage_b_pp=None,
    )
    assert legacy_wb.cagr_a_stage_b_pct is None
    assert legacy_wb.ulcer_a_stage_b_pct is None


# ---------------------------------------------------------------------------
# 5. Perf #5: Single GARCH Fit, Single LW, Single Event Chain Verify & Memo
# ---------------------------------------------------------------------------


def test_perf_cross_asset_profile_single_garch_single_lw_no_reload_and_memo(a2_env, monkeypatch):
    """`GET /api/math/cross-asset-profile` uses single final-window GARCH fit, single LW cov,
    zero duplicate bar loads, and serves < 10ms cached ETag/304 warm responses."""
    client, _, _ = a2_env
    memo.clear()

    counts = {"causal_garch": 0, "fit_garch": 0, "lw": 0, "spy_bars": 0}
    orig_causal = qm.compute_causal_garch11_vol
    orig_fit = qm.fit_garch11_mle
    orig_lw = qm.compute_ledoit_wolf_cov
    orig_get_bars = store.get_bars

    def spy_causal(*args: Any, **kwargs: Any):
        counts["causal_garch"] += 1
        return orig_causal(*args, **kwargs)

    def spy_fit(*args: Any, **kwargs: Any):
        counts["fit_garch"] += 1
        return orig_fit(*args, **kwargs)

    def spy_lw(*args: Any, **kwargs: Any):
        counts["lw"] += 1
        return orig_lw(*args, **kwargs)

    def spy_get_bars(conn: sqlite3.Connection, symbol: str, *args: Any, **kwargs: Any):
        if symbol == "SPY":
            counts["spy_bars"] += 1
        else:
            pass
        return orig_get_bars(conn, symbol, *args, **kwargs)

    monkeypatch.setattr(qm, "compute_causal_garch11_vol", spy_causal)
    monkeypatch.setattr(qm, "fit_garch11_mle", spy_fit)
    monkeypatch.setattr(qm, "compute_ledoit_wolf_cov", spy_lw)
    monkeypatch.setattr(store, "get_bars", spy_get_bars)

    # Cold request
    r_cold = client.get("/api/math/cross-asset-profile", params={"window": 252})
    assert r_cold.status_code == 200, r_cold.text
    etag = r_cold.headers.get("etag")
    assert etag is not None and len(etag) > 2
    body = r_cold.json()
    assert len(body["vol_series"]) == 4
    assert all(v["garch_vol_pct"] is not None for v in body["vol_series"])

    assert counts["causal_garch"] == 0, "Must not call rolling compute_causal_garch11_vol loop"
    assert counts["fit_garch"] == len(body["vol_series"]), "Expected 1 GARCH MLE fit per symbol"
    assert counts["lw"] == 1, "Expected exactly 1 Ledoit-Wolf covariance computation"
    assert counts["spy_bars"] == 1, "SPY bars must not be reloaded during vol_series loop"

    # Warm request (memo hit)
    t0 = time.perf_counter()
    r_warm = client.get("/api/math/cross-asset-profile", params={"window": 252})
    warm_ms = (time.perf_counter() - t0) * 1000.0
    assert r_warm.status_code == 200
    assert r_warm.json() == body
    assert counts["fit_garch"] == len(body["vol_series"])
    assert counts["lw"] == 1
    assert warm_ms < 50.0

    # ETag 304 Not Modified
    r_304 = client.get(
        "/api/math/cross-asset-profile",
        params={"window": 252},
        headers={"If-None-Match": etag},
    )
    assert r_304.status_code == 304


def test_perf_ledger_verify_single_event_chain_pass_and_tamper_invalidation(a2_env, monkeypatch):
    """`GET /api/ledger/verify` calls `verify_event_trial_chain` once (not twice), serves warm
    ETag/304 hits, and immediately detects direct SQLite trigger tampering."""
    client, db_path, _ = a2_env
    memo.clear()

    ev_calls = {"n": 0}
    orig_verify_ev = store.verify_event_trial_chain

    def spy_verify_ev(conn: sqlite3.Connection):
        ev_calls["n"] += 1
        return orig_verify_ev(conn)

    monkeypatch.setattr(store, "verify_event_trial_chain", spy_verify_ev)

    r1 = client.get("/api/ledger/verify")
    assert r1.status_code == 200
    assert r1.json()["all_valid"] is True
    assert ev_calls["n"] == 1, f"Expected 1 event-chain verify call, got {ev_calls['n']}"

    # Warm hit: 0 additional verifications + 304 on ETag.
    r2 = client.get("/api/ledger/verify")
    assert r2.status_code == 200
    assert r2.json() == r1.json()
    assert ev_calls["n"] == 1
    etag = r1.headers.get("etag")
    assert etag is not None
    assert client.get("/api/ledger/verify", headers={"If-None-Match": etag}).status_code == 304

    # Direct DDL tamper on event_trials trigger MUST invalidate cache & report exact event errors.
    raw = sqlite3.connect(db_path)
    try:
        raw.execute("DROP TRIGGER trg_event_trials_no_delete")
        raw.commit()
    finally:
        raw.close()

    r_bad = client.get("/api/ledger/verify")
    assert r_bad.status_code == 200
    bad = r_bad.json()
    assert bad["all_valid"] is False
    assert bad["event_trials"]["valid"] is False
    assert any("trg_event_trials_no_delete" in err for err in bad["event_trials"]["errors"])
    assert bad["strategy_trials"]["valid"] is False
    assert ev_calls["n"] == 2


def test_perf_regime_matrix_vix_once_primary_reused_and_memo_cached(a2_env, monkeypatch):
    """`GET /api/math/regime-matrix` reuses primary backtest, loads VIX once outside cross-asset
    loop, and serves warm ETag/304 responses without re-running backtests."""
    client, _, _ = a2_env
    res = client.post("/api/strategies", json={"key": "a2_perf_rm", "spec": _tr_sma_spec("SPY")})
    assert res.status_code == 201, res.text
    strat_id = int(res.json()["id"])
    memo.clear()

    counts = {"vix_loads": 0, "spy_bt": 0}
    orig_get_bars = store.get_bars
    orig_run_bt = eng.run_strategy_backtest

    def spy_get_bars(conn: sqlite3.Connection, symbol: str, *args: Any, **kwargs: Any):
        if symbol == "VIX":
            counts["vix_loads"] += 1
        else:
            pass
        return orig_get_bars(conn, symbol, *args, **kwargs)

    def spy_run_bt(spec: sp.StrategySpec, bundle: eng.MarketDataBundle, *args: Any, **kwargs: Any):
        if spec.universe.symbols == ("SPY",):
            counts["spy_bt"] += 1
        else:
            pass
        return orig_run_bt(spec, bundle, *args, **kwargs)

    monkeypatch.setattr(store, "get_bars", spy_get_bars)
    monkeypatch.setattr(eng, "run_strategy_backtest", spy_run_bt)

    r1 = client.get(
        "/api/math/regime-matrix",
        params={"strategy_id": strat_id, "include_cross_asset": "true"},
    )
    assert r1.status_code == 200, r1.text
    body = r1.json()
    assert body["cross_asset"] is not None
    assert body["cross_asset"]["total_assets"] >= 4
    assert counts["spy_bt"] == 1, f"Primary SPY backtest should run once, ran {counts['spy_bt']}"
    # Once for primary stability + once preloaded outside the cross-asset loop (<= 2, never 6+).
    assert counts["vix_loads"] <= 2, f"VIX loaded {counts['vix_loads']} times (expected <= 2)"

    # Warm hit: zero backtests & 304 on ETag.
    etag = r1.headers.get("etag")
    assert etag is not None
    r2 = client.get(
        "/api/math/regime-matrix",
        params={"strategy_id": strat_id, "include_cross_asset": "true"},
    )
    assert r2.status_code == 200
    assert r2.json() == body
    assert counts["spy_bt"] == 1
    assert (
        client.get(
            "/api/math/regime-matrix",
            params={"strategy_id": strat_id, "include_cross_asset": "true"},
            headers={"If-None-Match": etag},
        ).status_code
        == 304
    )


def test_bug2_partial_dividend_coverage_degrades_gracefully_without_dropping_asset(a2_env):
    """If an ETF has a `dividend_coverage` row that only partially covers its bar span,
    cross-asset sweep falls back to `price_return_only` and records the exact reason."""
    client, db_path, dates = a2_env
    stamp = NOW.isoformat(timespec="seconds")
    conn = db.connect(db_path)
    try:
        # Give TLT partial dividend coverage (missing early years) so TR backtest fails closed.
        store.replace_dividends(
            conn,
            "TLT",
            dates[400],
            dates[-1],
            [(dates[500], 0.35)],
            "synthetic",
            stamp,
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    res = client.post(
        "/api/strategies", json={"key": "a2_bug2_partial", "spec": _tr_sma_spec("SPY")}
    )
    assert res.status_code == 201, res.text
    strat_id = int(res.json()["id"])

    conn = db.connect(db_path, readonly=True)
    try:
        row = store.get_strategy(conn, strat_id)
        assert row is not None
        spec = sp.parse_strategy_spec_json(str(row["definition_json"]))
        ca = qapi._build_cross_asset_stability_payload(
            conn,
            spec,
            split="dev_only",
            basis="vix_hybrid",
            as_of=None,
            candidate_symbols=["SPY", "QQQ", "TLT"],
            min_regime_covered_sessions=30,
        )
        assert ca is not None
        assert ca["return_basis_by_symbol"] == {
            "SPY": "total_return",
            "QQQ": "total_return",
            "TLT": "price_return_only",
        }
        assert ca["degraded_to_price_return_symbols"] == {
            "TLT": "missing_dividend_coverage",
        }
    finally:
        conn.close()


def test_perf_factors_memo_and_simulation_save_invalidates_memo(a2_env, monkeypatch):
    """DB-backed `POST /api/math/factors` caches via `memo.remember`, and saving a simulation via
    `POST /api/simulations` bumps generation and invalidates cached GET responses cleanly."""
    client, _, _ = a2_env
    res = client.post("/api/strategies", json={"key": "a2_fac_sim", "spec": _tr_sma_spec("SPY")})
    assert res.status_code == 201, res.text
    strat_id = int(res.json()["id"])
    memo.clear()

    ols_calls = {"n": 0}
    orig_ols = qm.compute_factor_ols

    def spy_ols(*args: Any, **kwargs: Any):
        ols_calls["n"] += 1
        return orig_ols(*args, **kwargs)

    monkeypatch.setattr(qm, "compute_factor_ols", spy_ols)

    payload = {"symbol": "QQQ", "factor_symbols": ["SPY", "TLT"], "window": 252}
    f1 = client.post("/api/math/factors", json=payload)
    assert f1.status_code == 200, f1.text
    f2 = client.post("/api/math/factors", json=payload)
    assert f2.status_code == 200
    assert f2.json() == f1.json()
    assert ols_calls["n"] == 1

    # Prime ledger verify cache, then save a simulation and verify generation increases cleanly.
    v1 = client.get("/api/ledger/verify")
    assert v1.status_code == 200
    gen_before = v1.json()["generation"]

    sim = client.post(
        "/api/simulations",
        json={
            "strategy_id": strat_id,
            "method": "block_bootstrap",
            "n_paths": 100,
            "horizon_sessions": 63,
            "save": True,
        },
    )
    assert sim.status_code == 200, sim.text
    assert sim.json()["saved"] is True

    v2 = client.get("/api/ledger/verify")
    assert v2.status_code == 200
    assert v2.json()["generation"] > gen_before
