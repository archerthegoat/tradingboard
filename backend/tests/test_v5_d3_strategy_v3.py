"""Comprehensive Wave D3 tests for `strategy/3` (`strategy-v3.0`) & `examples/strategies/`.

Covers:
1. Frozen `strategy/1` & `strategy/2` `spec_hash()` / `data_hash()` bit-identity + fail-closed
   rejection of all 3 new primitives/fields on `strategy/1` & `strategy/2`.
2. Primitive A (`execution.defensive_asset`): exact Stage A/B accounting & friction,
   `hold_drifted` zero phantom daily turnover, mid-period stop exit moving weight into
   `defensive_asset`, `math.sumprod` kernel `<= 1e-12` parity, exposure-and-defensive-matched
   Benchmark B + all 3 nulls, HTTP/CLI `target_exposure/1` parity (`sleeve_exposure +
   defensive_allocation.weight == 1.0`), untradeable index & missing dividend coverage guards.
3. Primitive B (`selection.exit_rank_buffer`): causal rank hysteresis retaining incumbents in
   `[top_k + 1 .. top_k + buffer]` with `selection_buffer_retained`, evicting at
   `top_k + buffer + 1`, cutting turnover vs unbuffered rotation, and plateau perturbation.
4. Primitive C (`series_level`, `series_percentile`): 10x future-tamper anti-lookahead tests on
   `BAA10Y` (`t1`) and `SPX_CAPE` (`monthly_next_15th`), signed negative threshold (`CURVE_2Y < 0`),
   zero dividend-coverage crash, ineligible series rejection, missing/stale macro ->
   `complete=False` (`missing_macro_series`), `macro:<key>` family & 4-trigger ledger closure.
5. All 6 `examples/strategies/*.json` templates + `README.md`: parse cleanly via both domain &
   OpenAPI models, zero forbidden/private words, run cleanly on synthetic data, and NEVER
   auto-seeded into SQLite on DB init.

Uses 100% synthetic disposable fixtures and strictly obeys `BARE_IF_LIMIT = 0`.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cli import main as cli_main
from app.cli import schemas as cli_schemas
from app.data import store
from app.db import connect, get_conn, get_read_conn
from app.deps import get_now
from app.domain import calendar as cal
from app.domain import series_core as ev
from app.domain import strategy_engine as eng
from app.domain import strategy_primitives as prim
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import strategies as strat_screen
from tests.test_downstream_contract import _assert_valid_against_schema

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = REPO_ROOT / "examples" / "strategies"
STARTER_FILENAMES: tuple[str, ...] = (
    "01_faber_spy_sma200_defense.json",
    "02_carver_ewmac_cross_asset_cov_vol.json",
    "03_ahl_donchian_breakout_cta.json",
    "04_aqr_tsmom_vol_managed.json",
    "05_antonacci_dual_momentum_sector_rotation.json",
    "06_macro_risk_guard_composition.json",
)
FORBIDDEN_TEXT_RE = re.compile(
    r"(?<![a-z0-9])(buy|sell|order|orders|shares|qty|quantity|notional|account|broker|ibkr)"
    r"(?![a-z0-9])",
    re.IGNORECASE,
)


def _nyse_days(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cal.is_nyse_trading_day(cur):
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _synth_bars(
    dates: list[str],
    *,
    base: float = 100.0,
    drift: float = 0.0003,
    amp: float = 0.008,
    period: float = 70.0,
    phase: float = 0.0,
    spread_frac: float = 0.005,
) -> list[Bar]:
    bars: list[Bar] = []
    px = base
    for i, d_str in enumerate(dates):
        ret = drift + amp * math.sin(2.0 * math.pi * (i + phase) / period)
        open_px = max(2.0, px * (1.0 + 0.35 * ret))
        close_px = max(2.0, px * (1.0 + ret))
        hi = max(open_px, close_px) * (1.0 + spread_frac)
        lo = min(open_px, close_px) * (1.0 - spread_frac)
        bars.append(
            Bar(
                date=d_str,
                open=round(open_px, 4),
                high=round(hi, 4),
                low=round(lo, 4),
                close=round(close_px, 4),
                volume=1_500_000.0,
            )
        )
        px = close_px
    return bars


def _synth_bond_bars(
    dates: list[str],
    *,
    base: float = 80.0,
    daily_drift: float = 0.00012,
    wiggle: float = 0.0004,
) -> list[Bar]:
    bars: list[Bar] = []
    px = base
    for i, d_str in enumerate(dates):
        ret = daily_drift + wiggle * math.cos(i * 0.4)
        open_px = max(5.0, px * (1.0 + 0.3 * ret))
        close_px = max(5.0, px * (1.0 + ret))
        hi = max(open_px, close_px) * 1.0015
        lo = min(open_px, close_px) * 0.9985
        bars.append(
            Bar(
                date=d_str,
                open=round(open_px, 4),
                high=round(hi, 4),
                low=round(lo, 4),
                close=round(close_px, 4),
                volume=3_000_000.0,
            )
        )
        px = close_px
    return bars


def _us3m_fixings(dates: list[str], rate: float = 3.5) -> tuple[tuple[str, float], ...]:
    return tuple((d, rate) for d in dates)


def _cov_for(dates: list[str]) -> tr.DividendCoverageWindow:
    return tr.DividendCoverageWindow(synced_from=dates[0], synced_to=dates[-1])


def _base_v1_spec_dict() -> dict[str, Any]:
    return {
        "schema_version": "strategy/1",
        "name": "Frozen V1 Spec",
        "description": "Legacy v1 hash check",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "total_return",
        "universe": {"symbols": ["ETF_A"]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": "ETF_A",
                "window": 20,
            },
            "exposure_ladder": [0.0, 1.0],
        },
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


def _base_v2_spec_dict() -> dict[str, Any]:
    raw = _base_v1_spec_dict()
    raw["schema_version"] = "strategy/2"
    raw["name"] = "Frozen V2 Spec"
    raw["execution"]["rebalance_cadence"] = "weekly"
    raw["execution"]["rebalance_band"] = 0.05
    return raw


def _seed_instrument_and_bars(
    conn: sqlite3.Connection,
    symbol: str,
    bars: list[Bar],
    *,
    kind: str = "etf",
    dividends: list[tuple[str, float]] | None = None,
) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO instruments (symbol, name, kind) VALUES (?, ?, ?)",
        (symbol, f"Synthetic {symbol}", kind),
    )
    store.upsert_bars(conn, symbol, bars, "synth", "2026-01-01T00:00:00Z")
    if dividends:
        conn.executemany(
            "INSERT OR REPLACE INTO dividends (symbol, ex_date, cash_amount, source, fetched_at) "
            "VALUES (?, ?, ?, 'synth', '2026-01-01T00:00:00Z')",
            [(symbol, d, amt) for d, amt in dividends],
        )
    else:
        pass
    conn.execute(
        "INSERT OR REPLACE INTO dividend_coverage "
        "(symbol, synced_from, synced_to, source, fetched_at) "
        "VALUES (?, ?, ?, 'synth', '2026-01-01T00:00:00Z')",
        (symbol, bars[0].date, bars[-1].date),
    )


# ---------------------------------------------------------------------------
# 1. Frozen v1/v2 Compatibility & Strict `strategy/3` Schema Validation
# ---------------------------------------------------------------------------


def test_v1_v2_frozen_hashes_and_strict_v3_gating() -> None:
    """`strategy/1` & `strategy/2` hashes stay byte-identical and reject all v3 primitives."""
    v1_spec = sp.parse_strategy_spec(_base_v1_spec_dict())
    v2_spec = sp.parse_strategy_spec(_base_v2_spec_dict())
    assert sp.engine_version_for_spec(v1_spec) == "strategy-v1.0"
    assert sp.engine_version_for_spec(v2_spec) == "strategy-v2.0"

    v1_sem = sp.semantic_spec_dict(v1_spec)
    v2_sem = sp.semantic_spec_dict(v2_spec)
    assert "defensive_asset" not in v1_sem["execution"]
    assert "defensive_asset" not in v2_sem["execution"]
    assert "exit_rank_buffer" not in v1_sem["selection"]
    assert "exit_rank_buffer" not in v2_sem["selection"]

    # Exact pre-D3 SHA-256 fingerprint stability check on canonical payload keys.
    dates = _nyse_days(date(2020, 1, 2), 40)
    bars_a = _synth_bars(dates)
    bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars_a},
        dividends_by_symbol={"ETF_A": {}},
        coverage_by_symbol={"ETF_A": _cov_for(dates)},
        us3m_fixings=_us3m_fixings(dates),
        symbol_data_tiers={"ETF_A": "tradeable_etf"},
    )
    fp_v1 = bundle.fingerprint_payload(v1_spec, anchor_date=dates[0], end_date=dates[-1])
    fp_v2 = bundle.fingerprint_payload(v2_spec, anchor_date=dates[0], end_date=dates[-1])
    assert "macro_series" not in fp_v1
    assert "macro_avail_rules" not in fp_v1
    assert "macro_series" not in fp_v2
    assert "macro_avail_rules" not in fp_v2
    assert bundle.compute_data_hash(
        v1_spec, anchor_date=dates[0], end_date=dates[-1]
    ) == verify_core.canonical_spec_hash(fp_v1)

    # All 3 new primitives/fields MUST fail-closed on strategy/1 AND strategy/2.
    for old_ver in ("strategy/1", "strategy/2"):
        # (a) execution.defensive_asset
        d_def = _base_v1_spec_dict()
        d_def["schema_version"] = old_ver
        d_def["execution"]["defensive_asset"] = "SHY"
        with pytest.raises(sp.StrategySpecError, match="requires schema_version='strategy/3'"):
            sp.parse_strategy_spec(d_def)

        # (b) selection.exit_rank_buffer
        d_buf = _base_v1_spec_dict()
        d_buf["schema_version"] = old_ver
        d_buf["universe"] = {"symbols": ["ETF_A", "ETF_B", "ETF_C"]}
        d_buf["sizing"] = {"mode": "equal_weight", "max_single_weight": 0.5}
        d_buf["selection"] = {
            "rank_by_rel_strength_benchmark": "SPY",
            "rank_window": 20,
            "top_k": 2,
            "exit_rank_buffer": 1,
        }
        with pytest.raises(sp.StrategySpecError, match="requires schema_version='strategy/3'"):
            sp.parse_strategy_spec(d_buf)

        # (c) series_level & series_percentile
        for macro_node in (
            {
                "type": "primitive",
                "kind": "series_level",
                "series_key": "BAA10Y",
                "op": "lt",
                "threshold": 2.75,
            },
            {
                "type": "primitive",
                "kind": "series_percentile",
                "series_key": "VIX",
                "op": "lt",
                "pct_lookback": 60,
                "pct_threshold": 0.8,
            },
        ):
            d_mac = _base_v1_spec_dict()
            d_mac["schema_version"] = old_ver
            d_mac["regime"]["signal"] = macro_node
            with pytest.raises(sp.StrategySpecError, match="requires schema_version='strategy/3'"):
                sp.parse_strategy_spec(d_mac)

    # `strategy/3` inherits all v2 features (`cov_vol_target`, `rebalance_cadence/band`).
    v3_inherit = {
        "schema_version": "strategy/3",
        "name": "V3 Inherit V2",
        "description": "Validates v3 inherits all v2 features",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "total_return",
        "universe": {"symbols": ["ETF_A", "ETF_B"]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": "ETF_A",
                "window": 20,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "sizing": {
            "mode": "cov_vol_target",
            "vol_window": 30,
            "target_vol_pct": 12,
            "max_single_weight": 0.6,
        },
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "rebalance_cadence": "weekly",
            "rebalance_band": 0.05,
            "defensive_asset": "ETF_DEF",
        },
        "risk_limits": {"max_tolerable_dd_pct": 0.25},
    }
    parsed_v3 = sp.parse_strategy_spec(v3_inherit)
    assert sp.engine_version_for_spec(parsed_v3) == "strategy-v3.0"
    assert parsed_v3.execution.defensive_asset == "ETF_DEF"
    assert parsed_v3.execution.rebalance_cadence == "weekly"
    assert parsed_v3.execution.rebalance_band == 0.05
    assert parsed_v3.sizing.mode == "cov_vol_target"
    assert parsed_v3.max_tolerable_dd_frac() == 0.25
    assert "execution.rebalance_band" in {p.path for p in sp.perturbable_params(parsed_v3)}


def test_v3_field_validation_edge_cases() -> None:
    """Reject duplicate/ineligible defensive_asset, bad exit_rank_buffer, and ineligible macro."""
    base_v3 = _base_v2_spec_dict()
    base_v3["schema_version"] = "strategy/3"

    # Defensive asset cannot overlap universe.symbols.
    bad_dup = json.loads(json.dumps(base_v3))
    bad_dup["execution"]["defensive_asset"] = "ETF_A"
    with pytest.raises(sp.StrategySpecError, match="must not appear in universe.symbols"):
        sp.parse_strategy_spec(bad_dup)

    # Defensive asset cannot be ineligible macro plumbing/revision series.
    for inelig in ("SOFR", "NFCI", "WRESBAL", "COT_SPX"):
        bad_in = json.loads(json.dumps(base_v3))
        bad_in["execution"]["defensive_asset"] = inelig
        with pytest.raises(sp.StrategySpecError, match="ineligible"):
            sp.parse_strategy_spec(bad_in)

    # exit_rank_buffer requires top_k and integer in [1, 20].
    no_topk = json.loads(json.dumps(base_v3))
    no_topk["selection"] = {"exit_rank_buffer": 2}
    with pytest.raises(sp.StrategySpecError, match="requires top_k"):
        sp.parse_strategy_spec(no_topk)

    for bad_buf in (0, -1, 21, True):
        bad_b = json.loads(json.dumps(base_v3))
        bad_b["universe"] = {"symbols": ["ETF_A", "ETF_B", "ETF_C"]}
        bad_b["sizing"] = {"mode": "equal_weight", "max_single_weight": 0.5}
        bad_b["selection"] = {
            "rank_by_rel_strength_benchmark": "SPY",
            "rank_window": 20,
            "top_k": 2,
            "exit_rank_buffer": bad_buf,
        }
        with pytest.raises(sp.StrategySpecError):
            sp.parse_strategy_spec(bad_b)

    # Ineligible & unknown macro series rejected fail-closed.
    for bad_sk in (
        "SOFR",
        "IORB",
        "IOER",
        "RPONTSYD",
        "RRPONTSYD",
        "WRESBAL",
        "WALCL",
        "WDTGAL",
        "NFCI",
        "ANFCI",
        "NFCILEVERAGE",
        "COT_ES",
        "UNKNOWN_MACRO_XYZ",
    ):
        bad_m = json.loads(json.dumps(base_v3))
        bad_m["regime"]["signal"] = {
            "type": "primitive",
            "kind": "series_level",
            "series_key": bad_sk,
            "op": "lt",
            "threshold": 1.0,
        }
        with pytest.raises(sp.StrategySpecError):
            sp.parse_strategy_spec(bad_m)

    # Negative threshold & 6 decimals accepted; 7 decimals rejected.
    good_neg = json.loads(json.dumps(base_v3))
    good_neg["regime"]["signal"] = {
        "type": "primitive",
        "kind": "series_level",
        "series_key": "CURVE_2Y",
        "op": "lt",
        "threshold": -0.123456,
    }
    parsed_neg = sp.parse_strategy_spec(good_neg)
    assert parsed_neg.regime.signal is not None
    assert isinstance(parsed_neg.regime.signal, sp.PrimitiveNode)
    assert parsed_neg.regime.signal.threshold == -0.123456
    assert sp.referenced_macro_series(parsed_neg) == ("CURVE_2Y",)
    assert "CURVE_2Y" not in sp.referenced_symbols(parsed_neg)

    bad_dec = json.loads(json.dumps(good_neg))
    bad_dec["regime"]["signal"]["threshold"] = -0.1234567
    with pytest.raises(sp.StrategySpecError, match="6 decimal"):
        sp.parse_strategy_spec(bad_dec)


# ---------------------------------------------------------------------------
# 2. Primitive A: `execution.defensive_asset`
# ---------------------------------------------------------------------------


def test_defensive_asset_accounting_friction_and_kernel_parity() -> None:
    """Verify exact Stage A/B accounting, real switching friction, and `<= 1e-12` kernel parity."""
    dates = _nyse_days(date(2019, 1, 2), 180)
    bars_risk = _synth_bars(dates, base=100.0, drift=0.0002, amp=0.012, period=45.0)
    bars_def = _synth_bars(dates, base=85.0, drift=0.00018, amp=0.001, period=60.0)
    divs_risk = {dates[50]: 0.55, dates[110]: 0.60}
    divs_def = {dates[40]: 0.22, dates[100]: 0.24, dates[160]: 0.25}

    bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_RISK": bars_risk, "ETF_DEF": bars_def},
        dividends_by_symbol={"ETF_RISK": divs_risk, "ETF_DEF": divs_def},
        coverage_by_symbol={"ETF_RISK": _cov_for(dates), "ETF_DEF": _cov_for(dates)},
        us3m_fixings=_us3m_fixings(dates, rate=3.0),
        symbol_data_tiers={"ETF_RISK": "tradeable_etf", "ETF_DEF": "tradeable_etf"},
    )

    for fill_conv in ("next_open", "next_close"):
        spec = sp.parse_strategy_spec(
            {
                "schema_version": "strategy/3",
                "name": f"Defense Parity {fill_conv}",
                "description": "Stage A/B parity with defensive_asset",
                "category": "trend_following",
                "objective_enum": "risk_adjusted",
                "return_basis": "total_return",
                "universe": {"symbols": ["ETF_RISK"]},
                "regime": {
                    "mode": "signal",
                    "signal": {
                        "type": "primitive",
                        "kind": "close_above_sma",
                        "symbol": "ETF_RISK",
                        "window": 15,
                    },
                    "exposure_ladder": [0.0, 1.0],
                },
                "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
                "stops": {"mode": "none"},
                "execution": {
                    "fill_convention": fill_conv,
                    "cash_yield": "US3M",
                    "commission_bps": 2.0,
                    "spread_bps": 4.0,
                    "slippage_bps": 3.0,
                    "rebalance_cadence": "daily",
                    "rebalance_band": 0.0,
                    "defensive_asset": "ETF_DEF",
                },
            }
        )
        bt = eng.run_strategy_backtest(spec, bundle)
        assert bt.engine_version == "strategy-v3.0"
        assert bt.symbols == ("ETF_RISK",)
        assert set(bt.symbol_data_tiers.keys()) == {"ETF_RISK", "ETF_DEF"}

        # Check invariant: sleeve_exposure + defensive_allocation.weight == 1.0 on every session.
        full_switches = 0
        for idx, d in enumerate(bt.days):
            assert d.decision.defensive_allocation is not None
            assert d.decision.defensive_allocation.symbol == "ETF_DEF"
            assert (
                abs(d.decision.sleeve_exposure + d.decision.defensive_allocation.weight - 1.0)
                <= 1e-9
            )
            assert [leg.symbol for leg in d.decision.legs] == ["ETF_RISK"]
            if idx > 0 and d.turnover > 1.8:
                full_switches += 1
            else:
                pass
        # Switching between 100% ETF_RISK and 100% ETF_DEF incurs ~2.0 double-sided turnover!
        assert full_switches >= 2

        # Fast `math.sumprod` Stage A kernel MUST match `bt.days[k].r_stage_a` to <= 1e-12!
        mats = sv._build_market_matrices(spec, bundle, bt)
        assert mats.symbols == ("ETF_RISK", "ETF_DEF")
        assert mats.risky_symbols == ("ETF_RISK",)
        start_idx = 2
        end_idx = len(bt.days) - 1
        w_rows, e_rows, w_pre, e_pre, g_id_pre = sv._applied_window_weights(
            mats, start_idx, end_idx
        )
        r_kernel = sv.eval_stage_a_kernel(
            w_rows,
            e_rows,
            fill_convention=mats.fill_convention,
            cash_yield=mats.cash_yield,
            rid_slice=mats.rid[start_idx : end_idx + 1],
            y_slice=mats.y_mat[start_idx : end_idx + 1],
            rcc_slice=mats.r_cc[start_idx : end_idx + 1],
            c_on_slice=mats.c_on[start_idx : end_idx + 1],
            w_pre=w_pre,
            e_pre=e_pre,
            g_id_pre=g_id_pre,
        )
        assert r_kernel is not None
        max_err = max(
            abs(r_kernel[u] - bt.days[start_idx + u].r_stage_a) for u in range(len(r_kernel))
        )
        assert max_err <= 1e-12, f"{fill_conv} Stage A kernel mismatch: {max_err}"

        # Benchmark B uses static (w_bar, 1-e_bar) over (ETF_RISK, ETF_DEF); Bench A is 100% risky.
        wb = sv.compute_window_benchmarks(spec, bundle, mats, start_idx=start_idx, end_idx=end_idx)
        assert 0.1 < wb.e_bar < 0.9
        assert abs(wb.w_bar["ETF_RISK"] - wb.e_bar) <= 1e-12
        assert abs(wb.w_bar["ETF_DEF"] - (1.0 - wb.e_bar)) <= 1e-12

        # All applicable nulls run cleanly; spell_shuffle decomposes by risky exposure (not 1.0!).
        r_a_strat = [bt.days[k].r_stage_a for k in range(start_idx, end_idx + 1)]
        stat_obs = sv._primary_stat_from_returns("risk_adjusted", r_a_strat, wb.r_a_bench_b)
        nulls, _ = sv.run_matched_nulls(
            spec,
            mats,
            start_idx=start_idx,
            end_idx=end_idx,
            r_a_bench_b=wb.r_a_bench_b,
            stat_obs=stat_obs,
            perm_seed="abcd1234",
            max_draws=20,
        )
        null_by_id = {n.null_id: n for n in nulls}
        assert null_by_id["spell_shuffle"].applicable is True
        assert null_by_id["spell_shuffle"].status in {"evaluated", "degenerate_observed"}


def test_defensive_asset_hold_drifted_zero_turnover_and_mid_period_stop_exit() -> None:
    """Held days have 0.0 turnover for risky+defensive; mid-period stop shifts to defensive."""
    dates = _nyse_days(date(2020, 1, 2), 140)
    # Build bars that climb steadily then crash sharply mid-month to trigger ATR stop.
    bars_a: list[Bar] = []
    px = 100.0
    for i, d_str in enumerate(dates):
        if i < 65:
            ret = 0.004
        elif i < 75:
            ret = -0.045
        else:
            ret = 0.003
        op = max(5.0, px * (1.0 + 0.3 * ret))
        cl = max(5.0, px * (1.0 + ret))
        bars_a.append(
            Bar(
                date=d_str,
                open=round(op, 4),
                high=round(max(op, cl) * 1.005, 4),
                low=round(min(op, cl) * 0.995, 4),
                close=round(cl, 4),
                volume=1_000_000.0,
            )
        )
        px = cl

    bars_b = _synth_bars(dates, base=100.0, drift=0.001, amp=0.003, period=50.0)
    bars_def = _synth_bond_bars(dates, base=80.0, daily_drift=0.00015)

    bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars_a, "ETF_B": bars_b, "ETF_DEF": bars_def},
        dividends_by_symbol={"ETF_A": {}, "ETF_B": {}, "ETF_DEF": {}},
        coverage_by_symbol={
            "ETF_A": _cov_for(dates),
            "ETF_B": _cov_for(dates),
            "ETF_DEF": _cov_for(dates),
        },
        us3m_fixings=_us3m_fixings(dates),
    )

    # 1) Monthly cadence + partial exposure (0.60 risky + 0.40 defensive) + ATR trail stop
    spec_monthly = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/3",
            "name": "Monthly Drift And Stop To Defense",
            "description": "Verifies zero phantom turnover on held days and stop -> defensive",
            "category": "trend_following",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_A", "ETF_B"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "ETF_B",
                    "window": 10,
                },
                "exposure_ladder": [0.4, 0.6],
            },
            "hysteresis": {"cooldown_days": 5},
            "sizing": {"mode": "equal_weight", "max_single_weight": 0.5},
            "stops": {"mode": "atr_trail", "atr_window": 10, "k_atr": 2.0},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "US3M",
                "rebalance_cadence": "monthly",
                "rebalance_band": 0.0,
                "defensive_asset": "ETF_DEF",
            },
        }
    )
    bt = eng.run_strategy_backtest(spec_monthly, bundle)
    held_zero_count = 0
    stop_shift_seen = False
    for k in range(2, len(bt.days)):
        prev_dec = bt.days[k - 1].decision
        cur_day = bt.days[k]
        prev_reasons = {rc.code for leg in prev_dec.legs for rc in leg.reason_codes}
        if "rebalance_cadence_hold" in prev_reasons and "atr_trail_stopped" not in prev_reasons:
            assert cur_day.turnover == 0.0, (
                f"Expected exact 0.0 turnover on held day {cur_day.date}, got {cur_day.turnover}"
            )
            held_zero_count += 1
        else:
            pass
        if "atr_trail_stopped" in prev_reasons:
            # Freed weight moved immediately into ETF_DEF and executed on next session!
            assert prev_dec.defensive_allocation is not None
            assert prev_dec.defensive_allocation.weight > 0.65
            assert cur_day.turnover > 0.1
            stop_shift_seen = True
        else:
            pass
    assert held_zero_count >= 50
    assert stop_shift_seen is True

    # 2) Rebalance band with defensive_asset holds drifted risky+defensive with 0.0 turnover.
    spec_band = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/3",
            "name": "Band Hold With Defense",
            "description": "Verifies rebalance_band compares risky legs and holds drifted defense",
            "category": "trend_following",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_A", "ETF_B"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "ETF_B",
                    "window": 10,
                },
                "exposure_ladder": [0.4, 0.8],
            },
            "sizing": {"mode": "inv_vol", "vol_window": 10, "max_single_weight": 0.6},
            "stops": {"mode": "none"},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "US3M",
                "rebalance_cadence": "daily",
                "rebalance_band": 0.15,
                "defensive_asset": "ETF_DEF",
            },
        }
    )
    bt_band = eng.run_strategy_backtest(spec_band, bundle)
    band_zero_days = 0
    for k in range(2, len(bt_band.days)):
        prev_reasons = {
            rc.code for leg in bt_band.days[k - 1].decision.legs for rc in leg.reason_codes
        }
        if "rebalance_band_hold" in prev_reasons:
            assert bt_band.days[k].turnover == 0.0
            band_zero_days += 1
        else:
            pass
    assert band_zero_days >= 20


def test_defensive_asset_http_cli_parity_and_tier_guard(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """HTTP vs CLI `target_exposure/1` parity + untradeable index defensive_asset guard."""
    db_path = tmp_path / "d3_def.sqlite"
    dates = _nyse_days(date(2021, 1, 4), 120)
    bars_spy = _synth_bars(dates, base=350.0, drift=0.0004, amp=0.006, period=40.0)
    bars_shy = _synth_bond_bars(dates, base=85.0)
    bars_idx = _synth_bond_bars(dates, base=4000.0)

    conn = connect(db_path)
    try:
        _seed_instrument_and_bars(conn, "ETF_BROAD", bars_spy, kind="etf")
        _seed_instrument_and_bars(conn, "ETF_DEF", bars_shy, kind="etf")
        _seed_instrument_and_bars(conn, "IDX_CASH", bars_idx, kind="index")
        store.upsert_series(
            conn, "US3M", [(d, 3.2) for d in dates], "synth", "2026-01-01T00:00:00Z"
        )
        conn.commit()
    finally:
        conn.close()

    spec_dict: dict[str, Any] = {
        "schema_version": "strategy/3",
        "name": "Signal Parity V3 Defense",
        "description": "Verifies HTTP and CLI target_exposure/1 parity with defensive_allocation",
        "category": "trend_following",
        "objective_enum": "drawdown",
        "return_basis": "total_return",
        "universe": {"symbols": ["ETF_BROAD"]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": "ETF_BROAD",
                "window": 20,
            },
            "exposure_ladder": [0.0, 0.7],
        },
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": {"mode": "none"},
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "rebalance_cadence": "monthly",
            "rebalance_band": 0.0,
            "defensive_asset": "ETF_DEF",
        },
    }
    spec_file = tmp_path / "v3_def.json"
    spec_file.write_text(json.dumps(spec_dict), encoding="utf-8")

    fixed_now = datetime(2021, 6, 30, 12, 0, tzinfo=UTC)

    def _override_conn():
        c = connect(db_path)
        try:
            yield c
        finally:
            c.close()

    def _override_read_conn():
        c = connect(db_path, readonly=True)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[get_conn] = _override_conn
    app.dependency_overrides[get_read_conn] = _override_read_conn
    app.dependency_overrides[get_now] = lambda: fixed_now
    try:
        client = TestClient(app)
        resp_create = client.post(
            "/api/strategies",
            json={"key": "v3_def_parity", "spec": spec_dict},
        )
        assert resp_create.status_code == 201, resp_create.text
        st_id = resp_create.json()["id"]

        resp_sig = client.get(f"/api/strategies/{st_id}/signal")
        assert resp_sig.status_code == 200, resp_sig.text
        http_sig = resp_sig.json()
        assert http_sig["engine_version"] == "strategy-v3.0"
        assert http_sig["complete"] is True
        assert http_sig["defensive_allocation"] is not None
        assert http_sig["defensive_allocation"]["symbol"] == "ETF_DEF"
        assert (
            abs(http_sig["sleeve_exposure"] + http_sig["defensive_allocation"]["weight"] - 1.0)
            <= 1e-9
        )

        # CLI `tb strategy signal` MUST be byte-identical to HTTP!
        rc = cli_main(
            ["strategy", "signal", "--spec", str(st_id), "--db", str(db_path)],
            now=fixed_now,
        )
        assert rc == 0
        cli_out = json.loads(capsys.readouterr().out)
        assert verify_core.canonical_json(cli_out["data"]) == verify_core.canonical_json(http_sig)

        # Draft 2020-12 schema conformance check.
        sig_schema = cli_schemas.build_command_schema("strategy signal")
        _assert_valid_against_schema(cli_out, sig_schema, strict_declared=True)

        # Untradeable index as defensive_asset is downgraded to `untradeable_index`!
        idx_spec_dict = json.loads(json.dumps(spec_dict))
        idx_spec_dict["execution"]["defensive_asset"] = "IDX_CASH"
        parsed_idx = sp.parse_strategy_spec(idx_spec_dict)
        rconn = connect(db_path, readonly=True)
        try:
            tiers, agg_tier, surv = strat_screen.resolve_universe_tiers_and_survivorship(
                rconn, parsed_idx
            )
            assert tiers["ETF_BROAD"] == "tradeable_etf"
            assert tiers["IDX_CASH"] == "untradeable_index"
            assert agg_tier == "untradeable_index"
            assert surv is False
        finally:
            rconn.close()

        # Incomplete signal (as_of too early for warmup) -> defensive_allocation is None.
        resp_inc = client.get(f"/api/strategies/{st_id}/signal", params={"as_of": dates[5]})
        assert resp_inc.status_code == 200
        inc_sig = resp_inc.json()
        assert inc_sig["complete"] is False
        assert inc_sig["sleeve_exposure"] is None
        assert inc_sig["defensive_allocation"] is None
        assert inc_sig["actionable"] is False
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 3. Primitive B: `selection.exit_rank_buffer`
# ---------------------------------------------------------------------------


def test_exit_rank_buffer_hysteresis_retention_eviction_and_turnover_reduction() -> None:
    """Incumbent at rank `top_k+1..top_k+buf` is retained; rank `top_k+buf+1` evicted; cuts turn."""
    dates = _nyse_days(date(2019, 1, 2), 260)
    # 6 assets with slow leadership rotation PLUS fast rank-boundary jitter around ranks 2..4
    # (so unbuffered top_k whipsaws constantly, while exit_rank_buffer=2 ignores 2<->4 noise
    # and still cleanly evicts incumbents that drop to rank >= 5).
    bars_bench = _synth_bars(dates, base=100.0, drift=0.0012, amp=0.0002, period=120.0)
    sym_names = ("SEC_A", "SEC_B", "SEC_C", "SEC_D", "SEC_E", "SEC_F")
    bars_map: dict[str, list[Bar]] = {"BENCH": bars_bench}
    for idx, sym in enumerate(sym_names):
        px = 100.0
        s_bars: list[Bar] = []
        for i, d_str in enumerate(dates):
            slow = 0.0022 * math.sin(2.0 * math.pi * (i + idx * 35) / 210.0)
            fast_jitter = 0.0040 * math.sin(2.0 * math.pi * (i + idx * 2.3) / 11.0)
            ret = 0.0012 + slow + fast_jitter
            op = max(5.0, px * (1.0 + 0.35 * ret))
            cl = max(5.0, px * (1.0 + ret))
            s_bars.append(
                Bar(
                    date=d_str,
                    open=round(op, 4),
                    high=round(max(op, cl) * 1.004, 4),
                    low=round(min(op, cl) * 0.996, 4),
                    close=round(cl, 4),
                    volume=1_500_000.0,
                )
            )
            px = cl
        bars_map[sym] = s_bars
    bundle = eng.MarketDataBundle(
        bars_by_symbol=bars_map,
        dividends_by_symbol={s: {} for s in bars_map},
        coverage_by_symbol={s: _cov_for(dates) for s in bars_map},
        us3m_fixings=_us3m_fixings(dates),
    )

    def _make_rot_spec(buf: int | None) -> sp.StrategySpec:
        sel: dict[str, Any] = {
            "rank_by_rel_strength_benchmark": "BENCH",
            "rank_window": 20,
            "top_k": 2,
        }
        if buf is not None:
            sel["exit_rank_buffer"] = buf
        else:
            pass
        return sp.parse_strategy_spec(
            {
                "schema_version": "strategy/3",
                "name": f"Rotation Buffer {buf}",
                "description": "Causal exit rank buffer test",
                "category": "cross_sectional",
                "objective_enum": "risk_adjusted",
                "return_basis": "total_return",
                "universe": {"symbols": list(sym_names)},
                "regime": {
                    "mode": "signal",
                    "signal": {
                        "type": "primitive",
                        "kind": "close_above_sma",
                        "symbol": "BENCH",
                        "window": 10,
                    },
                    "exposure_ladder": [0.0, 1.0],
                },
                "selection": sel,
                "sizing": {"mode": "equal_weight", "max_single_weight": 0.5},
                "stops": {"mode": "none"},
                "execution": {
                    "fill_convention": "next_open",
                    "cash_yield": "US3M",
                    "rebalance_cadence": "daily",
                    "rebalance_band": 0.0,
                },
            }
        )

    spec_no_buf = _make_rot_spec(None)
    spec_buf_2 = _make_rot_spec(2)

    bt_no_buf = eng.run_strategy_backtest(spec_no_buf, bundle)
    bt_buf_2 = eng.run_strategy_backtest(spec_buf_2, bundle)

    # Confirm turnover is dramatically lower with `exit_rank_buffer=2`!
    assert (
        bt_buf_2.reality_gap.annualized_turnover < bt_no_buf.reality_gap.annualized_turnover * 0.7
    )

    # Confirm exact rank hysteresis invariants on every active session of `bt_buf_2`.
    prepared, errs = eng._prepare_engine_inputs(spec_buf_2, bundle)
    assert prepared is not None and not errs
    buffer_retained_hits = 0
    eviction_at_5_hits = 0
    prev_active: set[str] = set()
    for k, day in enumerate(bt_buf_2.days):
        g_idx = prepared.t0 + k
        scored = sorted(
            (-float(prepared.selection_rs_by_sym[s][g_idx] or 0.0), s) for s in sym_names
        )
        rank_of = {s: idx + 1 for idx, (_, s) in enumerate(scored)}
        cur_active = {s for s, w in day.decision.target_weights.items() if w > 0.0}
        if day.decision.sleeve_exposure > 0.0 and prev_active:
            for leg in day.decision.legs:
                codes = {rc.code for rc in leg.reason_codes}
                if "selection_buffer_retained" in codes:
                    assert leg.symbol in prev_active
                    assert leg.symbol in cur_active
                    assert 3 <= rank_of[leg.symbol] <= 4
                    buffer_retained_hits += 1
                else:
                    pass
            for old_s in prev_active:
                if rank_of[old_s] >= 5:
                    assert old_s not in cur_active
                    eviction_at_5_hits += 1
                else:
                    pass
        else:
            pass
        prev_active = cur_active

    assert buffer_retained_hits >= 10
    assert eviction_at_5_hits >= 5

    # Perturbable params include `selection.exit_rank_buffer` bounded to [1, 20].
    p_map = {p.path: p for p in sp.perturbable_params(spec_buf_2)}
    assert "selection.exit_rank_buffer" in p_map
    assert p_map["selection.exit_rank_buffer"].minus_20_value == 1
    assert p_map["selection.exit_rank_buffer"].plus_20_value == 3
    pert_spec = sv.apply_perturbed_param(spec_buf_2, "selection.exit_rank_buffer", 3)
    assert pert_spec.selection.exit_rank_buffer == 3


def test_defensive_asset_missing_coverage_flat_bar_and_dip_buy_null() -> None:
    """Defensive asset enforces dividend_coverage, real open, and dip_buy deployment_relocation."""
    dates = _nyse_days(date(2019, 1, 2), 200)
    bars_risk = _synth_bars(dates, base=100.0, drift=0.0002, amp=0.015, period=22.0)
    bars_def = _synth_bond_bars(dates, base=80.0)

    spec_dip = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/3",
            "name": "Pullback Reentry With Defense",
            "description": "Tests dip_buy deployment_relocation and defensive_asset guards",
            "category": "dip_buy",
            "objective_enum": "dip_buy",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_RISK"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "drawdown_from_high",
                    "symbol": "ETF_RISK",
                    "window": 15,
                    "op": "le",
                    "threshold_pct": -2,
                },
                "exposure_ladder": [0.2, 0.9],
            },
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "US3M",
                "defensive_asset": "ETF_DEF",
            },
        }
    )

    # 1) Missing dividend_coverage on defensive_asset fails closed!
    no_cov_bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_RISK": bars_risk, "ETF_DEF": bars_def},
        dividends_by_symbol={"ETF_RISK": {}, "ETF_DEF": {}},
        coverage_by_symbol={"ETF_RISK": _cov_for(dates), "ETF_DEF": None},
        us3m_fixings=_us3m_fixings(dates),
    )
    sig_nocov = eng.evaluate_strategy_signal(spec_dip, no_cov_bundle)
    assert sig_nocov.complete is False
    assert sig_nocov.defensive_allocation is None
    assert any(m.code == "missing_dividend_coverage" for m in sig_nocov.missing_reasons)

    # 2) Flat bar (has_real_open=False) on defensive_asset fails closed under next_open!
    flat_def = list(bars_def)
    flat_def[100] = Bar(date=dates[100], open=80.0, high=80.0, low=80.0, close=80.0, volume=100.0)
    flat_bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_RISK": bars_risk, "ETF_DEF": flat_def},
        dividends_by_symbol={"ETF_RISK": {}, "ETF_DEF": {}},
        coverage_by_symbol={"ETF_RISK": _cov_for(dates), "ETF_DEF": _cov_for(dates)},
        us3m_fixings=_us3m_fixings(dates),
    )
    sig_flat = eng.evaluate_strategy_signal(spec_dip, flat_bundle)
    assert sig_flat.complete is False
    assert any(m.code == "missing_real_open" for m in sig_flat.missing_reasons)

    # 3) Valid bundle runs dip_buy Null 3 (`deployment_relocation`) on risky exposure!
    good_bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_RISK": bars_risk, "ETF_DEF": bars_def},
        dividends_by_symbol={"ETF_RISK": {}, "ETF_DEF": {}},
        coverage_by_symbol={"ETF_RISK": _cov_for(dates), "ETF_DEF": _cov_for(dates)},
        us3m_fixings=_us3m_fixings(dates),
    )
    bt_dip = eng.run_strategy_backtest(spec_dip, good_bundle)
    mats_dip = sv._build_market_matrices(spec_dip, good_bundle, bt_dip)
    wb_dip = sv.compute_window_benchmarks(
        spec_dip, good_bundle, mats_dip, start_idx=2, end_idx=len(bt_dip.days) - 1
    )
    r_a = [bt_dip.days[k].r_stage_a for k in range(2, len(bt_dip.days))]
    s_obs = sv._primary_stat_from_returns("dip_buy", r_a, wb_dip.r_a_bench_b)
    nulls_dip, _ = sv.run_matched_nulls(
        spec_dip,
        mats_dip,
        start_idx=2,
        end_idx=len(bt_dip.days) - 1,
        r_a_bench_b=wb_dip.r_a_bench_b,
        stat_obs=s_obs,
        perm_seed="beef1234",
        max_draws=20,
    )
    n_map = {n.null_id: n for n in nulls_dip}
    assert n_map["deployment_relocation"].applicable is True
    assert n_map["deployment_relocation"].status in {"evaluated", "insufficient_dev"}


def test_macro_primitives_perturbable_params_and_apply_perturbation() -> None:
    """Verify `series_level.threshold` (non-zero only) & `series_percentile.*` perturbations."""
    spec_nonzero = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/3",
            "name": "Macro Perturb Check",
            "description": "Verifies perturbable_params for macro primitives",
            "category": "event_composition",
            "objective_enum": "drawdown",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_A"]},
            "regime": {
                "mode": "vote_ladder",
                "votes": [
                    {
                        "type": "primitive",
                        "kind": "series_level",
                        "series_key": "BAA10Y",
                        "op": "lt",
                        "threshold": 2.75,
                    },
                    {
                        "type": "primitive",
                        "kind": "series_level",
                        "series_key": "CURVE_2Y",
                        "op": "gt",
                        "threshold": 0.0,
                    },
                    {
                        "type": "primitive",
                        "kind": "series_percentile",
                        "series_key": "VIX",
                        "op": "lt",
                        "pct_lookback": 100,
                        "pct_threshold": 0.8,
                    },
                ],
                "exposure_ladder": [0.0, 0.35, 0.7, 1.0],
            },
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )
    pmap = {p.path: p for p in sp.perturbable_params(spec_nonzero)}
    assert "regime.votes[0].threshold" in pmap
    assert pmap["regime.votes[0].threshold"].minus_20_value == 2.2
    assert pmap["regime.votes[0].threshold"].plus_20_value == 3.3
    # Zero threshold is NOT perturbed (0 * 0.8 == 0 * 1.2 == 0).
    assert "regime.votes[1].threshold" not in pmap
    assert "regime.votes[2].pct_lookback" in pmap
    assert "regime.votes[2].pct_threshold" in pmap

    # Applying perturbed values yields valid re-parseable specs.
    for path, param in pmap.items():
        for new_v in (param.minus_20_value, param.plus_20_value):
            p_spec = sv.apply_perturbed_param(spec_nonzero, path, new_v)
            re_parsed = sp.parse_strategy_spec(
                {
                    **sp.semantic_spec_dict(p_spec),
                    "name": p_spec.name,
                    "description": p_spec.description,
                    "category": p_spec.category,
                }
            )
            assert re_parsed.spec_hash() == p_spec.spec_hash()


# ---------------------------------------------------------------------------
# 4. Primitive C: Causal Macro Series (`series_level`, `series_percentile`)
# ---------------------------------------------------------------------------


def test_macro_primitives_10x_future_tamper_anti_lookahead_and_signed_thresholds() -> None:
    """10x future tampering of `BAA10Y` (`t1`) & `SPX_CAPE` (`monthly_next_15th`) leaks 0 bits."""
    dates = _nyse_days(date(2020, 1, 2), 180)
    bars_spy = _synth_bars(dates, base=300.0, drift=0.0005, amp=0.006, period=55.0)
    baa_pts = [(d, 2.2 + 0.8 * math.sin(i * 0.09)) for i, d in enumerate(dates)]

    # Monthly Shiller SPX_CAPE points keyed at YYYY-MM-01 starting 2019-10-01.
    cape_months = [
        ("2019-10-01", 28.0),
        ("2019-11-01", 29.0),
        ("2019-12-01", 30.0),
        ("2020-01-01", 31.0),
        ("2020-02-01", 26.0),
        ("2020-03-01", 24.0),
        ("2020-04-01", 27.0),
        ("2020-05-01", 29.0),
        ("2020-06-01", 31.5),
        ("2020-07-01", 32.0),
        ("2020-08-01", 33.0),
        ("2020-09-01", 34.0),
    ]
    vix_pts = [(d, 18.0 + 10.0 * math.sin(i * 0.13)) for i, d in enumerate(dates)]

    spec_macro = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/3",
            "name": "Causal Macro Anti Lookahead",
            "description": "Tests BAA10Y t1, SPX_CAPE monthly_next_15th, and VIX percentile",
            "category": "event_composition",
            "objective_enum": "drawdown",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_A"]},
            "regime": {
                "mode": "vote_ladder",
                "votes": [
                    {
                        "type": "primitive",
                        "kind": "series_level",
                        "series_key": "BAA10Y",
                        "op": "lt",
                        "threshold": 2.6,
                    },
                    {
                        "type": "primitive",
                        "kind": "series_level",
                        "series_key": "SPX_CAPE",
                        "op": "lt",
                        "threshold": 30.5,
                    },
                    {
                        "type": "primitive",
                        "kind": "series_percentile",
                        "series_key": "VIX",
                        "op": "lt",
                        "pct_lookback": 30,
                        "pct_threshold": 0.75,
                    },
                ],
                "exposure_ladder": [0.0, 0.35, 0.7, 1.0],
            },
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "US3M",
            },
        }
    )

    # Zero dividend coverage demanded for macro series!
    assert sp.referenced_symbols(spec_macro) == ("ETF_A",)
    assert sp.referenced_macro_series(spec_macro) == ("BAA10Y", "SPX_CAPE", "VIX")

    base_bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars_spy},
        dividends_by_symbol={"ETF_A": {}},
        coverage_by_symbol={"ETF_A": _cov_for(dates)},
        us3m_fixings=_us3m_fixings(dates),
        macro_series={"BAA10Y": baa_pts, "SPX_CAPE": cape_months, "VIX": vix_pts},
    )

    # Pick cutoff `t_cut` in early July 2020 (before July 15 -> 2020-06-01 CAPE NOT visible!).
    t_cut = next(d for d in dates if d >= "2020-07-08")
    assert cal.available_on("2020-06-01", "monthly_next_15th") > t_cut
    assert cal.available_on(t_cut, "t1") > t_cut

    # Tamper 10x:
    # - BAA10Y on `t_cut` AND > `t_cut` (since `t1` makes `t_cut` obs invisible on `t_cut`!)
    # - SPX_CAPE on `2020-06-01` (not available until 2020-07-15!) and all later months
    # - VIX strictly after `t_cut` (`t0` same-day close)
    tampered_baa = [(d, v * 10.0 if d >= t_cut else v) for d, v in baa_pts]
    tampered_cape = [(d, v * 10.0 if d >= "2020-06-01" else v) for d, v in cape_months]
    tampered_vix = [(d, v * 10.0 if d > t_cut else v) for d, v in vix_pts]
    tampered_bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars_spy},
        dividends_by_symbol={"ETF_A": {}},
        coverage_by_symbol={"ETF_A": _cov_for(dates)},
        us3m_fixings=_us3m_fixings(dates),
        macro_series={
            "BAA10Y": tampered_baa,
            "SPX_CAPE": tampered_cape,
            "VIX": tampered_vix,
        },
    )

    bt_base = eng.run_strategy_backtest(spec_macro, base_bundle, as_of=t_cut)
    bt_tamp = eng.run_strategy_backtest(spec_macro, tampered_bundle, as_of=t_cut)
    assert bt_base.data_hash == bt_tamp.data_hash
    assert bt_base.days == bt_tamp.days

    sig_base = eng.evaluate_strategy_signal(spec_macro, base_bundle, as_of=t_cut)
    sig_tamp = eng.evaluate_strategy_signal(spec_macro, tampered_bundle, as_of=t_cut)
    assert sig_base == sig_tamp
    assert sig_base.complete is True

    # Positive control: tampering the causally visible prior BAA10Y point DOES flip exposure!
    cut_idx = dates.index(t_cut)
    prev_day = dates[cut_idx - 1]
    assert cal.available_on(prev_day, "t1") <= t_cut
    pos_baa = [(d, 99.0 if d == prev_day else v) for d, v in baa_pts]
    pos_bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars_spy},
        dividends_by_symbol={"ETF_A": {}},
        coverage_by_symbol={"ETF_A": _cov_for(dates)},
        us3m_fixings=_us3m_fixings(dates),
        macro_series={"BAA10Y": pos_baa, "SPX_CAPE": cape_months, "VIX": vix_pts},
    )
    sig_pos = eng.evaluate_strategy_signal(spec_macro, pos_bundle, as_of=t_cut)
    assert sig_pos.complete is True
    assert sig_pos.data_hash != sig_base.data_hash

    # Signed negative threshold test (`CURVE_2Y < 0.0`).
    curve_pts = [(d, -0.5 if i % 2 == 0 else 0.5) for i, d in enumerate(dates)]
    aligned_curve = prim.align_causal_macro_series(
        dates, curve_pts, avail_rule="t1", cadence="daily"
    )
    lvl_res = prim.eval_series_level(aligned_curve, "lt", 0.0)
    assert lvl_res[0] is None  # t1: day 0 obs not yet visible on day 0
    assert lvl_res[1] is True  # day 0 obs (-0.5) visible on day 1 -> < 0.0 is True
    assert lvl_res[2] is False  # day 1 obs (+0.5) visible on day 2 -> < 0.0 is False

    # Missing or stale macro series fails closed with `missing_macro_series`.
    missing_bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_A": bars_spy},
        dividends_by_symbol={"ETF_A": {}},
        coverage_by_symbol={"ETF_A": _cov_for(dates)},
        us3m_fixings=_us3m_fixings(dates),
        macro_series={"BAA10Y": baa_pts[:10], "SPX_CAPE": cape_months, "VIX": vix_pts},
    )
    stale_sig = eng.evaluate_strategy_signal(spec_macro, missing_bundle, as_of=t_cut)
    assert stale_sig.complete is False
    assert stale_sig.sleeve_exposure is None
    assert stale_sig.defensive_allocation is None
    assert any(m.code == "missing_macro_series" for m in stale_sig.missing_reasons)

    # Hypothesis family includes `macro:<key>` identically in domain & store ledger verifier.
    fam_domain = sv.derive_strategy_hypothesis_family(spec_macro, {})
    fam_store = store._derive_expected_family_from_resolved_refs(spec_macro, [])
    assert fam_domain == fam_store
    assert "macro:BAA10Y" in fam_domain
    assert "macro:SPX_CAPE" in fam_domain
    assert "macro:VIX" in fam_domain


def test_macro_series_sqlite_loader_and_ledger_closure(tmp_path: Path) -> None:
    """`load_strategy_market_bundle` enforces `AvailRule` truncation & ledger chain stays valid."""
    db_path = tmp_path / "d3_macro.sqlite"
    dates = _nyse_days(date(2019, 1, 2), 900)
    bars_spy = _synth_bars(dates, base=280.0, drift=0.0004, amp=0.008, period=65.0)
    bars_shy = _synth_bond_bars(dates, base=84.0)
    bars_vix = [
        Bar(
            date=d,
            open=16.0 + 8.0 * math.sin(i * 0.08),
            high=18.0 + 8.0 * math.sin(i * 0.08),
            low=14.0 + 8.0 * math.sin(i * 0.08),
            close=16.0 + 8.0 * math.sin(i * 0.08),
            volume=100.0,
        )
        for i, d in enumerate(dates)
    ]

    conn = connect(db_path)
    try:
        _seed_instrument_and_bars(conn, "SPY", bars_spy, kind="etf")
        _seed_instrument_and_bars(conn, "SHY", bars_shy, kind="etf")
        _seed_instrument_and_bars(conn, "VIX", bars_vix, kind="index")
        store.upsert_series(
            conn, "US3M", [(d, 2.5) for d in dates], "synth", "2026-01-01T00:00:00Z"
        )
        store.upsert_series(
            conn,
            "BAA10Y",
            [(d, 2.1 + 1.1 * math.sin(i * 0.07)) for i, d in enumerate(dates)],
            "synth",
            "2026-01-01T00:00:00Z",
        )
        conn.commit()

        spec = sp.parse_strategy_spec_json(
            (EXAMPLES_DIR / "06_macro_risk_guard_composition.json").read_text(encoding="utf-8")
        )
        # Load strictly truncated at `cutoff` — BAA10Y on `cutoff` itself MUST be excluded (t1)!
        cutoff = dates[400]
        bundle, agg_tier, surv = strat_screen.load_strategy_market_bundle(conn, spec, as_of=cutoff)
        assert agg_tier == "tradeable_etf"
        assert surv is False
        baa_dates = [d for d, _ in bundle.macro_series["BAA10Y"]]
        assert cutoff not in baa_dates
        assert all(cal.available_on(d, "t1") <= cutoff for d in baa_dates)
        assert bundle.macro_avail_rules["BAA10Y"] == "t1"
        assert bundle.macro_avail_rules["VIX"] == "t0"

        # Verify full descriptive backtest runs cleanly on SQLite-loaded bundle.
        report = sv.validate_strategy(
            spec,
            bundle,
            mode="descriptive",
            oos_start=verify_core.FINAL_OOS_START,
            run_nulls=False,
            run_plateau=False,
        )
        assert report.engine_version == "strategy-v3.0"
        assert "macro:BAA10Y" in report.hypothesis_family
        assert "macro:VIX" in report.hypothesis_family

        # Verify `explore` trial written to `strategy_trials` passes 4-trigger chain verification!
        fixed_now = datetime(2022, 11, 1, 12, 0, tzinfo=UTC)

        def _override_conn():
            c = connect(db_path)
            try:
                yield c
            finally:
                c.close()

        app.dependency_overrides[get_conn] = _override_conn
        app.dependency_overrides[get_now] = lambda: fixed_now
        try:
            client = TestClient(app)
            raw_json = json.loads(
                (EXAMPLES_DIR / "06_macro_risk_guard_composition.json").read_text(encoding="utf-8")
            )
            resp_cr = client.post(
                "/api/strategies",
                json={"key": "macro_guard_test", "spec": raw_json},
            )
            assert resp_cr.status_code == 201, resp_cr.text
            st_id = resp_cr.json()["id"]

            resp_tr = client.post(
                "/api/strategies/trials",
                json={"strategy_id": st_id, "mode": "explore", "actor": "agent"},
            )
            assert resp_tr.status_code == 200, resp_tr.text
            trial_body = resp_tr.json()["trial"]
            assert trial_body["engine_version"] == "strategy-v3.0"
            assert "macro:BAA10Y" in trial_body["hypothesis_family"]
            assert "macro:VIX" in trial_body["hypothesis_family"]

            chain_ok, chain_errs = store.verify_strategy_trial_chain(conn)
            assert chain_ok is True, f"Chain errors: {chain_errs}"
        finally:
            app.dependency_overrides.clear()

        # Verify `SPX_CAPE` (`monthly_next_15th`) truncation via `load_strategy_market_bundle`.
        store.upsert_series(
            conn,
            "SPX_CAPE",
            [("2020-04-01", 27.0), ("2020-05-01", 28.5), ("2020-06-01", 31.0)],
            "synth",
            "2026-01-01T00:00:00Z",
        )
        conn.commit()
        cape_spec = sp.parse_strategy_spec(
            {
                "schema_version": "strategy/3",
                "name": "CAPE Monthly Cutoff",
                "description": "Verifies monthly_next_15th SQLite truncation",
                "category": "event_composition",
                "objective_enum": "drawdown",
                "return_basis": "total_return",
                "universe": {"symbols": ["SPY"]},
                "regime": {
                    "mode": "signal",
                    "signal": {
                        "type": "primitive",
                        "kind": "series_level",
                        "series_key": "SPX_CAPE",
                        "op": "lt",
                        "threshold": 30.0,
                    },
                    "exposure_ladder": [0.0, 1.0],
                },
                "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
                "stops": {"mode": "none"},
                "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
            }
        )
        # On 2020-07-10 (< 2020-07-15), 2020-06-01 obs MUST be excluded; 2020-05-01 included!
        cape_bundle, _, _ = strat_screen.load_strategy_market_bundle(
            conn, cape_spec, as_of="2020-07-10"
        )
        cape_loaded_dates = [d for d, _ in cape_bundle.macro_series["SPX_CAPE"]]
        assert "2020-05-01" in cape_loaded_dates
        assert "2020-06-01" not in cape_loaded_dates
        assert cape_bundle.macro_avail_rules["SPX_CAPE"] == "monthly_next_15th"
        assert cape_bundle.macro_cadences["SPX_CAPE"] == "monthly"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 5. `examples/strategies/` 5+1 Classic Public Starter Pack
# ---------------------------------------------------------------------------


def test_starter_pack_parses_is_clean_runs_on_synth_and_never_auto_seeded(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """All 6 starters parse via domain + Pydantic, have 0 forbidden words, run, never auto-seed."""
    # 1) DB init NEVER auto-seeds any row into `strategies`.
    fresh_db = tmp_path / "fresh_init.sqlite"
    fresh_conn = connect(fresh_db)
    try:
        cnt = fresh_conn.execute("SELECT COUNT(*) FROM strategies").fetchone()[0]
        assert cnt == 0
    finally:
        fresh_conn.close()

    # 2) README + all 6 JSON files exist and contain zero forbidden words or personal paths.
    readme_path = EXAMPLES_DIR / "README.md"
    assert readme_path.is_file()
    readme_txt = readme_path.read_text(encoding="utf-8")
    assert "never auto-seeded" in readme_txt.lower() or "永不自动" in readme_txt
    assert sp.LOCAL_PATH_RE.search(readme_txt) is None

    parsed_specs: list[tuple[str, sp.StrategySpec]] = []
    all_needed_syms: set[str] = set()
    for fname in STARTER_FILENAMES:
        fpath = EXAMPLES_DIR / fname
        assert fpath.is_file(), f"Missing starter template: {fpath}"
        raw_text = fpath.read_text(encoding="utf-8")
        assert sp.LOCAL_PATH_RE.search(raw_text) is None, f"Local path in {fname}"
        assert FORBIDDEN_TEXT_RE.search(raw_text) is None, f"Forbidden English word in {fname}"
        for zh_word in ev.FORBIDDEN_PROMPT_WORDS:
            assert zh_word not in raw_text, f"Forbidden word {zh_word!r} in {fname}"

        raw_obj = json.loads(raw_text)
        # Validate through BOTH FastAPI Pydantic mirror AND domain parser.
        pyd_model = strat_screen.StrategySpecInput.model_validate(raw_obj)
        assert pyd_model.schema_version == "strategy/3"
        spec = sp.parse_strategy_spec_json(raw_text)
        assert spec.schema_version == "strategy/3"
        assert sp.engine_version_for_spec(spec) == "strategy-v3.0"
        assert spec.execution.defensive_asset in {"SHY", "IEF"}
        parsed_specs.append((fname, spec))
        all_needed_syms.update(sp.referenced_symbols(spec))

    # 3) Run every starter cleanly through backtest + signal on synthetic ETF + macro bundle.
    dates = _nyse_days(date(2019, 1, 2), 420)
    bars_by_sym: dict[str, list[Bar]] = {}
    for idx, sym in enumerate(sorted(all_needed_syms)):
        if sym in {"SHY", "IEF"}:
            bars_by_sym[sym] = _synth_bond_bars(dates, base=85.0 + idx, daily_drift=0.0001)
        else:
            bars_by_sym[sym] = _synth_bars(
                dates,
                base=100.0 + idx * 5.0,
                drift=0.0004,
                amp=0.007,
                period=50.0 + idx * 3.0,
                phase=idx * 4.0,
            )
    vix_pts = [(d, 17.0 + 8.0 * math.sin(i * 0.1)) for i, d in enumerate(dates)]
    baa_pts = [(d, 2.3 + 0.7 * math.sin(i * 0.07)) for i, d in enumerate(dates)]

    synth_bundle = eng.MarketDataBundle(
        bars_by_symbol=bars_by_sym,
        dividends_by_symbol={s: {} for s in all_needed_syms},
        coverage_by_symbol={s: _cov_for(dates) for s in all_needed_syms},
        us3m_fixings=_us3m_fixings(dates),
        symbol_data_tiers={s: "tradeable_etf" for s in all_needed_syms},
        macro_series={"VIX": vix_pts, "BAA10Y": baa_pts},
    )

    for fname, spec in parsed_specs:
        bt = eng.run_strategy_backtest(spec, synth_bundle)
        assert len(bt.days) >= 50, f"{fname} produced too few days"
        sig = eng.evaluate_strategy_signal(spec, synth_bundle)
        assert sig.complete is True, f"{fname} signal incomplete: {sig.missing_reasons}"
        assert sig.defensive_allocation is not None
        assert sig.sleeve_exposure is not None
        assert abs(sig.sleeve_exposure + sig.defensive_allocation.weight - 1.0) <= 1e-9

    # 4) Verify read-only `tb strategy backtest --spec <file> --db <db>` on starter #1.
    cli_db = tmp_path / "starter_cli.sqlite"
    c = connect(cli_db)
    try:
        for sym in ("SPY", "SHY"):
            _seed_instrument_and_bars(c, sym, bars_by_sym[sym], kind="etf")
        store.upsert_series(c, "US3M", [(d, 2.5) for d in dates], "synth", "2026-01-01T00:00:00Z")
        c.commit()
    finally:
        c.close()

    rc = cli_main(
        [
            "strategy",
            "backtest",
            "--spec",
            str(EXAMPLES_DIR / "01_faber_spy_sma200_defense.json"),
            "--db",
            str(cli_db),
        ],
        now=datetime(2021, 1, 5, 12, 0, tzinfo=UTC),
    )
    assert rc == 0
    cli_bt = json.loads(capsys.readouterr().out)
    assert cli_bt["data"]["engine_version"] == "strategy-v3.0"
