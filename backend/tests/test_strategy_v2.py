"""Comprehensive tests for TradingBoard `strategy/2` (`engine_version="strategy-v2.0"`).

Covers:
1. Frozen `strategy/1` golden SHA-256 hash invariance & fail-closed rejection of v2 fields.
2. Pure-stdlib `_ledoit_wolf_const_corr_cov` exact numerical parity (`<= 1e-10`) against
   `quant_math.compute_ledoit_wolf_cov(..., target="constant_corr")` + degenerate edge cases.
3. Diversification proof: negatively correlated pair allocates strictly higher combined exposure
   under `cov_vol_target` than under naive `rho = 1.0` `vol_target`.
4. 10x future-data tamper anti-lookahead proof for `cov_vol_target` + `weekly`/`monthly` cadence
   + `rebalance_band=0.05` (bitwise identical targets & Stage A/B returns through `t`).
5. Turnover reduction proof (`weekly` + `rebalance_band=0.05` vs `daily`) & immediate protective
   `atr_trail` / `fixed_dd_stop` execution on non-rebalance sessions.
6. End-to-end API/CLI (`POST /api/strategies`, `POST /api/strategies/trials`, `GET /signal`,
   `tb strategy signal`) verifying `engine_version == "strategy-v2.0"`, intact 4-trigger ledger
   hash chain, plateau perturbation of `execution.rebalance_band`, and byte-identical
   `target_exposure/1` CLI/HTTP parity.
"""

from __future__ import annotations

import json
import math
import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cli import main as cli_main
from app.cli import transport as cli_transport
from app.data import store
from app.db import connect, get_conn, get_read_conn
from app.deps import get_now
from app.domain import quant_math as qm
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import memo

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


def _bars_from_log_returns(
    dates: list[str],
    log_rets: list[float],
    *,
    base_price: float = 100.0,
) -> list[Bar]:
    bars: list[Bar] = []
    px = base_price
    for i, d_str in enumerate(dates):
        r = log_rets[i] if i > 0 else 0.0
        next_close = max(1.0, px * math.exp(r))
        open_px = max(1.0, px * math.exp(0.35 * r))
        hi = max(open_px, next_close) * 1.006
        lo = min(open_px, next_close) * 0.994
        bars.append(
            Bar(
                date=d_str,
                open=round(open_px, 6),
                high=round(hi, 6),
                low=round(lo, 6),
                close=round(next_close, 6),
                volume=1_500_000.0,
            )
        )
        px = next_close
    return bars


def _base_v1_spec_dict(**overrides: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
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
    spec.update(overrides)
    return spec


def _base_v2_spec_dict(**overrides: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "schema_version": "strategy/2",
        "name": "合成协方差定容策略",
        "description": "使用合成双标的验证 strategy/2 协方差波动率目标与因果再平衡。",
        "category": "volatility_managed",
        "objective_enum": "risk_adjusted",
        "return_basis": "total_return",
        "universe": {"symbols": ["ETF_SYNTH_A", "ETF_SYNTH_B"]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": "ETF_SYNTH_A",
                "window": 20,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
        "sizing": {
            "mode": "cov_vol_target",
            "max_single_weight": 0.70,
            "vol_window": 30,
            "target_vol_pct": 12,
        },
        "stops": {"mode": "atr_trail", "atr_window": 14, "k_atr": 3.0},
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "commission_bps": 1.0,
            "spread_bps": 2.0,
            "slippage_bps": 3.0,
            "rebalance_cadence": "weekly",
            "rebalance_band": 0.05,
        },
    }
    spec.update(overrides)
    return spec


# ---------------------------------------------------------------------------
# 1. Frozen strategy/1 golden hash invariance & v1/v2 validation boundaries
# ---------------------------------------------------------------------------


def test_frozen_v1_golden_hash_invariance_and_v2_field_rejections() -> None:
    """`strategy/1` keeps exact golden SHA-256 hash and fails closed on any v2 fields."""
    v1_spec = sp.parse_strategy_spec(_base_v1_spec_dict())
    sem_v1 = sp.semantic_spec_dict(v1_spec)
    assert "rebalance_cadence" not in sem_v1["execution"]
    assert "rebalance_band" not in sem_v1["execution"]
    assert sp.engine_version_for_spec(v1_spec) == "strategy-v1.0"
    assert v1_spec.spec_hash() == FROZEN_V1_GOLDEN_HASH

    # `strategy/1` MUST reject `cov_vol_target`, `rebalance_cadence`, and `rebalance_band`.
    bad_cov_v1 = _base_v1_spec_dict(
        universe={"symbols": ["ETF_A", "ETF_B"]},
        regime={
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": "ETF_A",
                "window": 20,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        sizing={
            "mode": "cov_vol_target",
            "vol_window": 30,
            "target_vol_pct": 12,
            "max_single_weight": 0.60,
        },
    )
    with pytest.raises(sp.StrategySpecError, match="strategy/2"):
        sp.parse_strategy_spec(bad_cov_v1)

    bad_cad_v1 = _base_v1_spec_dict()
    bad_cad_v1["execution"] = {**bad_cad_v1["execution"], "rebalance_cadence": "daily"}
    with pytest.raises(sp.StrategySpecError, match="strategy/2"):
        sp.parse_strategy_spec(bad_cad_v1)

    bad_band_v1 = _base_v1_spec_dict()
    bad_band_v1["execution"] = {**bad_band_v1["execution"], "rebalance_band": 0.0}
    with pytest.raises(sp.StrategySpecError, match="strategy/2"):
        sp.parse_strategy_spec(bad_band_v1)

    # `strategy/2` emits rebalance keys in semantic_spec_dict & engine_version="strategy-v2.0".
    v2_spec = sp.parse_strategy_spec(_base_v2_spec_dict())
    assert sp.engine_version_for_spec(v2_spec) == "strategy-v2.0"
    sem_v2 = sp.semantic_spec_dict(v2_spec)
    assert sem_v2["execution"]["rebalance_cadence"] == "weekly"
    assert sem_v2["execution"]["rebalance_band"] == 0.05
    assert v2_spec.exposure_is_discrete_ladder is False

    # Changing cadence or band MUST change spec_hash.
    v2_monthly = sp.parse_strategy_spec(
        _base_v2_spec_dict(
            execution={**_base_v2_spec_dict()["execution"], "rebalance_cadence": "monthly"}
        )
    )
    assert v2_monthly.spec_hash() != v2_spec.spec_hash()

    v2_band_zero = sp.parse_strategy_spec(
        _base_v2_spec_dict(execution={**_base_v2_spec_dict()["execution"], "rebalance_band": 0.0})
    )
    assert v2_band_zero.spec_hash() != v2_spec.spec_hash()

    # Validate cov_vol_target bounds & forbidden keys.
    bad_short_win = _base_v2_spec_dict()
    bad_short_win["sizing"] = {**bad_short_win["sizing"], "vol_window": 19}
    with pytest.raises(sp.StrategySpecError, match="out of bounds"):
        sp.parse_strategy_spec(bad_short_win)

    for forbidden_key, val in (("atr_window", 14), ("k_atr", 2.0), ("risk_budget_pct", 1.0)):
        bad_unused = _base_v2_spec_dict()
        bad_unused["sizing"] = {**bad_unused["sizing"], forbidden_key: val}
        with pytest.raises(sp.StrategySpecError, match="forbidden"):
            sp.parse_strategy_spec(bad_unused)

    # Validate rebalance_band grid & bounds & cadence enum.
    for bad_band in (-0.01, 0.015, 0.26, True):
        bad_ex = _base_v2_spec_dict()
        bad_ex["execution"] = {**bad_ex["execution"], "rebalance_band": bad_band}
        with pytest.raises(sp.StrategySpecError):
            sp.parse_strategy_spec(bad_ex)

    bad_cad = _base_v2_spec_dict()
    bad_cad["execution"] = {**bad_cad["execution"], "rebalance_cadence": "quarterly"}
    with pytest.raises(sp.StrategySpecError, match="rebalance_cadence"):
        sp.parse_strategy_spec(bad_cad)


def test_v2_perturbable_params_for_cov_vol_target_and_rebalance_band() -> None:
    """`perturbable_params` handles `cov_vol_target` (min window 20) and `rebalance_band`."""
    spec_band_05 = sp.parse_strategy_spec(_base_v2_spec_dict())
    params = {p.path: p for p in sp.perturbable_params(spec_band_05)}
    assert params["sizing.vol_window"].minus_20_value == 24
    assert params["sizing.vol_window"].plus_20_value == 36
    assert params["sizing.target_vol_pct"].minus_20_value == 10
    assert params["sizing.target_vol_pct"].plus_20_value == 14
    assert params["execution.rebalance_band"].base_value == 0.05
    assert params["execution.rebalance_band"].minus_20_value == 0.04
    assert params["execution.rebalance_band"].plus_20_value == 0.06

    # Applying perturbed `execution.rebalance_band` round-trips cleanly through parser.
    pert = sv.apply_perturbed_param(spec_band_05, "execution.rebalance_band", 0.04)
    assert pert.execution.rebalance_band == 0.04
    reparsed = sp.parse_strategy_spec(
        {
            **sp.semantic_spec_dict(pert),
            "name": pert.name,
            "description": pert.description,
            "category": pert.category,
        }
    )
    assert reparsed.execution.rebalance_band == 0.04

    # At vol_window=20 (lower bound for cov_vol_target) and band=0.01 / 0.25, bounds clamp safely.
    spec_edges = sp.parse_strategy_spec(
        _base_v2_spec_dict(
            sizing={
                "mode": "cov_vol_target",
                "vol_window": 20,
                "target_vol_pct": 12,
                "max_single_weight": 0.70,
            },
            execution={**_base_v2_spec_dict()["execution"], "rebalance_band": 0.25},
        )
    )
    edge_params = {p.path: p for p in sp.perturbable_params(spec_edges)}
    assert edge_params["sizing.vol_window"].minus_20_value == 20
    assert edge_params["sizing.vol_window"].plus_20_value == 24
    assert edge_params["execution.rebalance_band"].minus_20_value == 0.20
    assert edge_params["execution.rebalance_band"].plus_20_value == 0.25

    # When rebalance_band == 0.0 (or strategy/1), `execution.rebalance_band` is NOT perturbed.
    spec_zero = sp.parse_strategy_spec(
        _base_v2_spec_dict(execution={**_base_v2_spec_dict()["execution"], "rebalance_band": 0.0})
    )
    assert "execution.rebalance_band" not in {p.path for p in sp.perturbable_params(spec_zero)}
    v1_spec = sp.parse_strategy_spec(_base_v1_spec_dict())
    assert "execution.rebalance_band" not in {p.path for p in sp.perturbable_params(v1_spec)}


# ---------------------------------------------------------------------------
# 2. Pure-stdlib Ledoit-Wolf parity (`<= 1e-10`) vs `quant_math` + edge cases
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("n_assets", "n_obs", "seed"), [(2, 20, 11), (4, 63, 42), (7, 252, 99)])
def test_ledoit_wolf_const_corr_exact_parity_with_quant_math(
    n_assets: int, n_obs: int, seed: int
) -> None:
    """Pure-stdlib `_ledoit_wolf_const_corr_cov` matches `quant_math` (`constant_corr`) <= 1e-10."""
    rng = random.Random(seed)
    syms = tuple(f"SYNTH_{i}" for i in range(n_assets))
    common = [rng.gauss(0.0, 0.01) for _ in range(n_obs)]
    series: dict[str, list[float]] = {}
    for idx, sym in enumerate(syms):
        beta = -0.8 if idx == 1 else (0.4 + 0.15 * idx)
        idio_sd = 0.006 + 0.003 * idx
        series[sym] = [beta * common[t] + rng.gauss(0.0, idio_sd) for t in range(n_obs)]

    sigma_pure = eng._ledoit_wolf_const_corr_cov(series)
    rows_2d = [[series[sym][t] for sym in syms] for t in range(n_obs)]
    lw_qm = qm.compute_ledoit_wolf_cov(rows_2d, syms, target="constant_corr")
    assert lw_qm.valid is True
    assert lw_qm.cov_ann is not None

    for i, si in enumerate(syms):
        for j, sj in enumerate(syms):
            pure_ann = 252.0 * sigma_pure[(si, sj)]
            qm_ann = lw_qm.cov_ann[i][j]
            assert abs(pure_ann - qm_ann) <= 1e-10, (
                f"Parity mismatch for ({si}, {sj}): pure={pure_ann}, qm={qm_ann}"
            )
            assert sigma_pure[(si, sj)] == sigma_pure[(sj, si)]


def test_ledoit_wolf_const_corr_handles_degenerate_inputs_cleanly() -> None:
    """Handles empty, N==1, T<2, all-zero variance, and partial zero variance without errors."""
    assert eng._ledoit_wolf_const_corr_cov({}) == {}

    # T < 2
    assert eng._ledoit_wolf_const_corr_cov({"A": [0.01], "B": [-0.01]}) == {
        ("A", "A"): 0.0,
        ("A", "B"): 0.0,
        ("B", "A"): 0.0,
        ("B", "B"): 0.0,
    }
    assert eng._ledoit_wolf_const_corr_cov({"A": [], "B": []}) == {
        ("A", "A"): 0.0,
        ("A", "B"): 0.0,
        ("B", "A"): 0.0,
        ("B", "B"): 0.0,
    }

    # N == 1 -> exact daily sample variance (ddof=0)
    vals = [0.01, -0.02, 0.03, -0.01, 0.02]
    mean_v = math.fsum(vals) / len(vals)
    expected_var = math.fsum((v - mean_v) ** 2 for v in vals) / len(vals)
    single_cov = eng._ledoit_wolf_const_corr_cov({"ONLY": vals})
    assert abs(single_cov[("ONLY", "ONLY")] - expected_var) <= 1e-15

    # All zero variance
    zeros = eng._ledoit_wolf_const_corr_cov({"A": [0.0] * 30, "B": [0.005] * 30})
    assert all(v == 0.0 for v in zeros.values())

    # Partial zero variance (1 constant asset + 2 varying assets)
    rng = random.Random(7)
    r_a = [rng.gauss(0.0, 0.01) for _ in range(40)]
    r_b = [-0.6 * x + rng.gauss(0.0, 0.008) for x in r_a]
    part = eng._ledoit_wolf_const_corr_cov({"A": r_a, "B": r_b, "FLAT": [0.0] * 40})
    pair = eng._ledoit_wolf_const_corr_cov({"A": r_a, "B": r_b})
    assert part[("FLAT", "FLAT")] == 0.0
    assert part[("A", "FLAT")] == 0.0
    assert part[("FLAT", "B")] == 0.0
    assert abs(part[("A", "B")] - pair[("A", "B")]) <= 1e-15

    # Length mismatch & non-finite fail closed
    with pytest.raises(ValueError, match="length_mismatch"):
        eng._ledoit_wolf_const_corr_cov({"A": [0.01, 0.02], "B": [0.01]})
    with pytest.raises(ValueError, match="non_finite"):
        eng._ledoit_wolf_const_corr_cov({"A": [0.01, float("nan")], "B": [0.01, 0.02]})


# ---------------------------------------------------------------------------
# 3. Diversification proof (`cov_vol_target` > `vol_target` on rho < 0)
# ---------------------------------------------------------------------------


def test_cov_vol_target_diversification_allocates_strictly_higher_exposure_on_neg_corr() -> None:
    """On two strongly negatively correlated assets (`rho < 0`), `cov_vol_target` recognizes
    diversification and allocates strictly higher combined exposure than `vol_target`."""
    dates = _weekdays(date(2021, 1, 4), 160)
    rng = random.Random(2026)
    base_shocks = [rng.gauss(0.0, 0.016) for _ in range(len(dates))]
    r_a = [0.0004 + s + rng.gauss(0.0, 0.0025) for s in base_shocks]
    r_b = [0.0004 - 0.92 * s + rng.gauss(0.0, 0.0025) for s in base_shocks]

    bars_a = _bars_from_log_returns(dates, r_a, base_price=100.0)
    bars_b = _bars_from_log_returns(dates, r_b, base_price=100.0)
    bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_NEG_A": bars_a, "ETF_NEG_B": bars_b},
    )

    always_on_regime = {
        "mode": "signal",
        "signal": {
            "type": "primitive",
            "kind": "realized_vol",
            "symbol": "ETF_NEG_A",
            "window": 20,
            "op": "lt",
            "threshold_pct": 100,
        },
        "exposure_ladder": [0.0, 1.0],
    }

    spec_vt = sp.parse_strategy_spec(
        _base_v1_spec_dict(
            return_basis="price_return_only",
            universe={"symbols": ["ETF_NEG_A", "ETF_NEG_B"]},
            regime=always_on_regime,
            hysteresis={"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            sizing={
                "mode": "vol_target",
                "vol_window": 40,
                "target_vol_pct": 10,
                "max_single_weight": 0.60,
            },
            stops={"mode": "none"},
            execution={
                "fill_convention": "next_open",
                "cash_yield": "none",
                "commission_bps": 1.0,
                "spread_bps": 2.0,
                "slippage_bps": 3.0,
            },
        )
    )
    spec_cov = sp.parse_strategy_spec(
        _base_v2_spec_dict(
            return_basis="price_return_only",
            universe={"symbols": ["ETF_NEG_A", "ETF_NEG_B"]},
            regime=always_on_regime,
            hysteresis={"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            sizing={
                "mode": "cov_vol_target",
                "vol_window": 40,
                "target_vol_pct": 10,
                "max_single_weight": 0.60,
            },
            stops={"mode": "none"},
            execution={
                "fill_convention": "next_open",
                "cash_yield": "none",
                "commission_bps": 1.0,
                "spread_bps": 2.0,
                "slippage_bps": 3.0,
                "rebalance_cadence": "daily",
                "rebalance_band": 0.0,
            },
        )
    )

    bt_vt = eng.run_strategy_backtest(spec_vt, bundle)
    bt_cov = eng.run_strategy_backtest(spec_cov, bundle)
    assert len(bt_vt.days) == len(bt_cov.days) >= 100

    for d_vt, d_cov in zip(bt_vt.days, bt_cov.days, strict=True):
        exp_vt = d_vt.decision.sleeve_exposure
        exp_cov = d_cov.decision.sleeve_exposure
        assert exp_cov > exp_vt + 0.15, (
            f"Expected cov_vol_target ({exp_cov:.4f}) >> vol_target ({exp_vt:.4f}) on {d_cov.date}"
        )
        assert exp_cov <= 1.0 + 1e-12
        for w in d_cov.decision.target_weights.values():
            assert w <= 0.60 + 1e-12


# ---------------------------------------------------------------------------
# 4. 10x future-data tamper anti-lookahead proof
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cadence", ["weekly", "monthly"])
def test_ten_x_future_tamper_anti_lookahead_cov_cadence_and_band(
    cadence: sp.RebalanceCadence,
) -> None:
    """Mutating all bars & dividends > `t` by 10x produces bitwise identical decisions and
    Stage A/B returns through `t` for `cov_vol_target` + `weekly`/`monthly` + `band=0.05`."""
    dates = _weekdays(date(2020, 1, 2), 260)
    rng = random.Random(314)
    r_a = [0.0006 + rng.gauss(0.0, 0.013) for _ in range(len(dates))]
    r_b = [0.0004 + 0.25 * r_a[i] + rng.gauss(0.0, 0.011) for i in range(len(dates))]
    bars_a = _bars_from_log_returns(dates, r_a, base_price=100.0)
    bars_b = _bars_from_log_returns(dates, r_b, base_price=80.0)

    divs_a = {dates[i]: 0.40 for i in range(45, len(dates), 63)}
    divs_b = {dates[i]: 0.25 for i in range(50, len(dates), 63)}
    cov = tr.DividendCoverageWindow(synced_from=dates[0], synced_to=dates[-1])
    us3m = tuple((d, 3.25) for d in dates)

    clean_bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_SYNTH_A": bars_a, "ETF_SYNTH_B": bars_b},
        dividends_by_symbol={"ETF_SYNTH_A": divs_a, "ETF_SYNTH_B": divs_b},
        coverage_by_symbol={"ETF_SYNTH_A": cov, "ETF_SYNTH_B": cov},
        us3m_fixings=us3m,
    )

    cut_idx = 160
    cut_date = dates[cut_idx]

    def _tamper_bars(src: list[Bar]) -> list[Bar]:
        out: list[Bar] = []
        for b in src:
            if b.date > cut_date:
                out.append(
                    Bar(
                        date=b.date,
                        open=b.open * 10.0,
                        high=b.high * 10.0,
                        low=b.low * 10.0,
                        close=b.close * 10.0,
                        volume=b.volume * 10.0,
                    )
                )
            else:
                out.append(b)
        return out

    tampered_divs_a = {d: (v * 10.0 if d > cut_date else v) for d, v in divs_a.items()}
    tampered_divs_a[dates[cut_idx + 1]] = 5.0
    tampered_divs_b = {d: (v * 10.0 if d > cut_date else v) for d, v in divs_b.items()}
    tampered_divs_b[dates[cut_idx + 2]] = 4.0

    tampered_bundle = eng.MarketDataBundle(
        bars_by_symbol={
            "ETF_SYNTH_A": _tamper_bars(bars_a),
            "ETF_SYNTH_B": _tamper_bars(bars_b),
        },
        dividends_by_symbol={"ETF_SYNTH_A": tampered_divs_a, "ETF_SYNTH_B": tampered_divs_b},
        coverage_by_symbol={"ETF_SYNTH_A": cov, "ETF_SYNTH_B": cov},
        us3m_fixings=tuple((d, 30.0 if d > cut_date else r) for d, r in us3m),
    )

    spec = sp.parse_strategy_spec(
        _base_v2_spec_dict(
            execution={
                **_base_v2_spec_dict()["execution"],
                "rebalance_cadence": cadence,
                "rebalance_band": 0.05,
            }
        )
    )

    bt_clean = eng.run_strategy_backtest(spec, clean_bundle)
    bt_tampered = eng.run_strategy_backtest(spec, tampered_bundle)

    clean_prefix = [d for d in bt_clean.days if d.date <= cut_date]
    tampered_prefix = [d for d in bt_tampered.days if d.date <= cut_date]
    assert len(clean_prefix) == len(tampered_prefix) >= 100

    for dc, dt in zip(clean_prefix, tampered_prefix, strict=True):
        assert dc.date == dt.date
        assert dc.decision.target_weights == dt.decision.target_weights
        assert dc.r_stage_a == dt.r_stage_a
        assert dc.r_stage_b == dt.r_stage_b
        assert dc.equity_a == dt.equity_a
        assert dc.equity_b == dt.equity_b
        assert dc.turnover == dt.turnover
        assert [[rc.code for rc in leg.reason_codes] for leg in dc.decision.legs] == [
            [rc.code for rc in leg.reason_codes] for leg in dt.decision.legs
        ]

    # Truncated live signal snapshot at `cut_date` must also match identically.
    sig_clean = eng.evaluate_strategy_signal(spec, clean_bundle, as_of=cut_date)
    sig_tampered = eng.evaluate_strategy_signal(spec, tampered_bundle, as_of=cut_date)
    assert sig_clean == sig_tampered
    assert sig_clean.engine_version == "strategy-v2.0"
    assert sig_clean.complete is True
    assert sig_clean.legs == clean_prefix[-1].decision.legs


# ---------------------------------------------------------------------------
# 5. Turnover reduction proof & immediate protective stops on non-rebalance days
# ---------------------------------------------------------------------------


def test_weekly_plus_band_dramatically_reduces_turnover_and_emits_hold_reasons() -> None:
    """`weekly` + `rebalance_band=0.05` drastically reduces turnover vs `daily` (`band=0.0`)."""
    dates = _weekdays(date(2020, 1, 2), 320)
    rng = random.Random(77)
    r_a = [0.0004 + 0.014 * rng.gauss(0.0, 1.0) for _ in range(len(dates))]
    r_b = [0.0004 + 0.014 * rng.gauss(0.0, 1.0) for _ in range(len(dates))]
    r_c = [0.0004 + 0.014 * rng.gauss(0.0, 1.0) for _ in range(len(dates))]
    r_bench = [0.0003 + 0.010 * rng.gauss(0.0, 1.0) for _ in range(len(dates))]
    bundle = eng.MarketDataBundle(
        bars_by_symbol={
            "ETF_SYNTH_A": _bars_from_log_returns(dates, r_a, base_price=100.0),
            "ETF_SYNTH_B": _bars_from_log_returns(dates, r_b, base_price=95.0),
            "ETF_SYNTH_C": _bars_from_log_returns(dates, r_c, base_price=90.0),
            "ETF_BENCH": _bars_from_log_returns(dates, r_bench, base_price=100.0),
        }
    )

    regime = {
        "mode": "signal",
        "signal": {
            "type": "primitive",
            "kind": "close_above_sma",
            "symbol": "ETF_BENCH",
            "window": 5,
        },
        "exposure_ladder": [0.0, 1.0],
    }

    def _make_spec(cadence: sp.RebalanceCadence, band: float) -> sp.StrategySpec:
        return sp.parse_strategy_spec(
            _base_v2_spec_dict(
                return_basis="price_return_only",
                universe={"symbols": ["ETF_SYNTH_A", "ETF_SYNTH_B", "ETF_SYNTH_C"]},
                regime=regime,
                selection={
                    "rank_by_rel_strength_benchmark": "ETF_BENCH",
                    "rank_window": 10,
                    "top_k": 2,
                },
                sizing={
                    "mode": "cov_vol_target",
                    "vol_window": 25,
                    "target_vol_pct": 12,
                    "max_single_weight": 0.60,
                },
                stops={"mode": "none"},
                execution={
                    "fill_convention": "next_open",
                    "cash_yield": "none",
                    "commission_bps": 1.0,
                    "spread_bps": 2.0,
                    "slippage_bps": 3.0,
                    "rebalance_cadence": cadence,
                    "rebalance_band": band,
                },
            )
        )

    bt_daily = eng.run_strategy_backtest(_make_spec("daily", 0.0), bundle)
    bt_weekly_zero = eng.run_strategy_backtest(_make_spec("weekly", 0.0), bundle)
    bt_weekly_band = eng.run_strategy_backtest(_make_spec("weekly", 0.05), bundle)
    bt_monthly_band = eng.run_strategy_backtest(_make_spec("monthly", 0.05), bundle)

    assert bt_weekly_band.reality_gap.total_turnover < bt_daily.reality_gap.total_turnover * 0.50
    assert bt_weekly_band.reality_gap.total_turnover < bt_weekly_zero.reality_gap.total_turnover
    assert bt_monthly_band.reality_gap.total_turnover < bt_weekly_band.reality_gap.total_turnover

    all_reasons_weekly = {
        rc.code
        for day in bt_weekly_band.days
        for leg in day.decision.legs
        for rc in leg.reason_codes
    }
    assert "rebalance_cadence_hold" in all_reasons_weekly
    assert "rebalance_band_hold" in all_reasons_weekly


def test_protective_atr_trail_and_fixed_dd_stops_fire_immediately_on_non_rebalance_days() -> None:
    """On a non-scheduled Wednesday (`weekly` cadence), `atr_trail` stops the crashing leg to 0.0
    immediately while the unstopped leg holds `prev_targets` with `rebalance_cadence_hold`."""
    # Start on a Monday so weekday alignment is deterministic.
    dates = _weekdays(date(2022, 1, 3), 90)
    assert date.fromisoformat(dates[0]).weekday() == 0

    # Pick a Wednesday well after warmup (`vol_window=20`, `atr_window=14`).
    crash_idx = next(i for i in range(45, 70) if date.fromisoformat(dates[i]).weekday() == 2)
    assert date.fromisoformat(dates[crash_idx]).weekday() == 2  # Wednesday

    bars_crash: list[Bar] = []
    bars_steady: list[Bar] = []
    px_c = 100.0
    px_s = 100.0
    for i, d_str in enumerate(dates):
        ret_c = -0.18 if i == crash_idx else 0.002 + 0.0015 * math.sin(i * 0.9)
        ret_s = 0.0018 + 0.0012 * math.cos(i * 0.7)

        oc = px_c * (1.0 + 0.3 * ret_c)
        cc = px_c * (1.0 + ret_c)
        bars_crash.append(
            Bar(
                date=d_str,
                open=round(oc, 4),
                high=round(max(oc, cc) * 1.005, 4),
                low=round(min(oc, cc) * 0.995, 4),
                close=round(cc, 4),
                volume=1_000_000.0,
            )
        )
        os_ = px_s * (1.0 + 0.3 * ret_s)
        cs_ = px_s * (1.0 + ret_s)
        bars_steady.append(
            Bar(
                date=d_str,
                open=round(os_, 4),
                high=round(max(os_, cs_) * 1.005, 4),
                low=round(min(os_, cs_) * 0.995, 4),
                close=round(cs_, 4),
                volume=1_000_000.0,
            )
        )
        px_c = cc
        px_s = cs_

    bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_CRASH": bars_crash, "ETF_STEADY": bars_steady}
    )

    spec_atr = sp.parse_strategy_spec(
        _base_v2_spec_dict(
            return_basis="price_return_only",
            universe={"symbols": ["ETF_CRASH", "ETF_STEADY"]},
            regime={
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "realized_vol",
                    "symbol": "ETF_STEADY",
                    "window": 20,
                    "op": "lt",
                    "threshold_pct": 100,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            hysteresis={"persist_days": 1, "min_hold_days": 0, "cooldown_days": 3},
            sizing={
                "mode": "cov_vol_target",
                "vol_window": 20,
                "target_vol_pct": 25,
                "max_single_weight": 0.60,
            },
            stops={"mode": "atr_trail", "atr_window": 14, "k_atr": 2.0},
            execution={
                "fill_convention": "next_open",
                "cash_yield": "none",
                "commission_bps": 1.0,
                "spread_bps": 2.0,
                "slippage_bps": 3.0,
                "rebalance_cadence": "weekly",
                "rebalance_band": 0.05,
            },
        )
    )

    bt = eng.run_strategy_backtest(spec_atr, bundle)
    eval_dates = [d.date for d in bt.days]
    crash_k = eval_dates.index(dates[crash_idx])
    assert eng.is_scheduled_rebalance(crash_k, eval_dates, "weekly") is False

    prev_rec = bt.days[crash_k - 1]
    crash_rec = bt.days[crash_k]
    assert prev_rec.decision.target_weights["ETF_CRASH"] > 0.0
    assert prev_rec.decision.target_weights["ETF_STEADY"] > 0.0

    # Crashing leg stops immediately on Wednesday to 0.0; steady leg holds prev_weight unchanged.
    assert crash_rec.decision.target_weights["ETF_CRASH"] == 0.0
    assert (
        crash_rec.decision.target_weights["ETF_STEADY"]
        == prev_rec.decision.target_weights["ETF_STEADY"]
    )
    legs_by_sym = {leg.symbol: leg for leg in crash_rec.decision.legs}
    crash_reasons = {rc.code for rc in legs_by_sym["ETF_CRASH"].reason_codes}
    steady_reasons = {rc.code for rc in legs_by_sym["ETF_STEADY"].reason_codes}
    assert legs_by_sym["ETF_CRASH"].state.code == "flat_stopped_atr"
    assert "atr_trail_stopped" in crash_reasons
    assert "rebalance_cadence_hold" not in crash_reasons
    assert "rebalance_cadence_hold" in steady_reasons
    assert legs_by_sym["ETF_STEADY"].reference_stop is not None

    # Also prove `fixed_dd_stop` fires immediately on a non-rebalance Wednesday.
    spec_dd = sp.parse_strategy_spec(
        _base_v2_spec_dict(
            return_basis="price_return_only",
            universe={"symbols": ["ETF_CRASH", "ETF_STEADY"]},
            regime={
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "realized_vol",
                    "symbol": "ETF_STEADY",
                    "window": 20,
                    "op": "lt",
                    "threshold_pct": 100,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            hysteresis={"persist_days": 1, "min_hold_days": 0, "cooldown_days": 2},
            sizing={"mode": "equal_weight", "max_single_weight": 0.50},
            stops={"mode": "fixed_dd_stop", "dd_threshold_pct": 5},
            execution={
                "fill_convention": "next_open",
                "cash_yield": "none",
                "commission_bps": 1.0,
                "spread_bps": 2.0,
                "slippage_bps": 3.0,
                "rebalance_cadence": "weekly",
                "rebalance_band": 0.0,
            },
        )
    )
    bt_dd = eng.run_strategy_backtest(spec_dd, bundle)
    dd_k = [d.date for d in bt_dd.days].index(dates[crash_idx])
    assert bt_dd.days[dd_k - 1].decision.sleeve_exposure > 0.0
    assert bt_dd.days[dd_k].decision.sleeve_exposure == 0.0
    for leg in bt_dd.days[dd_k].decision.legs:
        assert leg.state.code == "flat_stopped_dd"
        assert "fixed_dd_stopped" in {rc.code for rc in leg.reason_codes}


# ---------------------------------------------------------------------------
# 6. End-to-end API / CLI + 4-trigger ledger + byte-exact `target_exposure/1` parity
# ---------------------------------------------------------------------------


def _seed_v2_db(db_path: Path) -> str:
    dates = _weekdays(date(2017, 1, 2), 1850)
    stamp = "2025-12-31T00:00:00+00:00"
    conn = connect(db_path)
    try:
        bars_a: list[Bar] = []
        bars_b: list[Bar] = []
        px_a = 100.0
        px_b = 90.0
        for i, d_str in enumerate(dates):
            pos = i % 90
            ret_a = (0.0052 if pos < 50 else -0.0044) + 0.0014 * math.sin(i * 0.7)
            ret_b = (0.0046 if pos < 52 else -0.0038) + 0.0016 * math.cos(i * 0.6)
            oa = max(5.0, px_a * (1.0 + 0.35 * ret_a))
            ca = max(5.0, px_a * (1.0 + ret_a))
            bars_a.append(
                Bar(
                    date=d_str,
                    open=round(oa, 4),
                    high=round(max(oa, ca) * 1.006, 4),
                    low=round(min(oa, ca) * 0.994, 4),
                    close=round(ca, 4),
                    volume=2_000_000.0,
                )
            )
            ob = max(5.0, px_b * (1.0 + 0.35 * ret_b))
            cb = max(5.0, px_b * (1.0 + ret_b))
            bars_b.append(
                Bar(
                    date=d_str,
                    open=round(ob, 4),
                    high=round(max(ob, cb) * 1.006, 4),
                    low=round(min(ob, cb) * 0.994, 4),
                    close=round(cb, 4),
                    volume=2_000_000.0,
                )
            )
            px_a = ca
            px_b = cb

        store.upsert_instrument(conn, "ETF_SYNTH_A", "etf", "Synth Broad ETF A")
        store.upsert_instrument(conn, "ETF_SYNTH_B", "etf", "Synth Sector ETF B")
        store.upsert_bars(conn, "ETF_SYNTH_A", bars_a, "synthetic", stamp)
        store.upsert_bars(conn, "ETF_SYNTH_B", bars_b, "synthetic", stamp)
        for sym in ("ETF_SYNTH_A", "ETF_SYNTH_B"):
            div_rows = [(dates[i], 0.30) for i in range(60, len(dates), 63)]
            store.replace_dividends(conn, sym, dates[0], dates[-1], div_rows, "synthetic", stamp)
        store.upsert_series(conn, "US3M", [(d, 3.0) for d in dates], "synthetic", stamp)
        conn.commit()
    finally:
        conn.close()
    return dates[-1]


def test_e2e_strategy_v2_api_trial_ledger_and_cli_signal_byte_parity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """End-to-end `POST /api/strategies` + `explore` trial + `GET /signal` + `tb strategy signal`
    proving `engine_version == 'strategy-v2.0'`, intact 4-trigger chain, and byte-exact parity."""
    assert cli_transport.DEFAULT_API_TIMEOUT_SECONDS == 180.0

    db_path = tmp_path / "strategy_v2.sqlite"
    last_date = _seed_v2_db(db_path)
    fixed_now = datetime.fromisoformat(f"{last_date}T16:00:00+00:00").astimezone(UTC)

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
    memo.clear()

    try:
        client = TestClient(app)

        # 1. API rejects v2 fields when schema_version == "strategy/1" (HTTP 422).
        bad_v1_payload = _base_v1_spec_dict()
        bad_v1_payload["execution"] = {
            **bad_v1_payload["execution"],
            "rebalance_cadence": "weekly",
        }
        r_bad = client.post(
            "/api/strategies", json={"key": "bad_v1_cadence", "spec": bad_v1_payload}
        )
        assert r_bad.status_code == 422

        # 2. POST /api/strategies with a valid strategy/2 spec succeeds (HTTP 201).
        spec_v2 = _base_v2_spec_dict()
        r_create = client.post(
            "/api/strategies", json={"key": "synth_cov_weekly_v2", "spec": spec_v2}
        )
        assert r_create.status_code == 201, r_create.text
        created = r_create.json()
        strat_id = int(created["id"])
        assert created["definition"]["schema_version"] == "strategy/2"
        assert created["definition"]["execution"]["rebalance_cadence"] == "weekly"
        assert created["definition"]["execution"]["rebalance_band"] == 0.05

        # 3. POST /api/strategies/trials (mode="explore") records engine_version="strategy-v2.0".
        r_trial = client.post(
            "/api/strategies/trials",
            json={"strategy_id": strat_id, "mode": "explore", "actor": "human"},
        )
        assert r_trial.status_code == 200, r_trial.text
        trial_resp = r_trial.json()
        assert trial_resp["trial"]["engine_version"] == "strategy-v2.0"
        assert trial_resp["trial"]["protocol_version"] == sp.STRATEGY_PROTOCOL_VERSION
        assert trial_resp["trial"]["report"]["engine_version"] == "strategy-v2.0"

        # 4-trigger ledger hash chain MUST verify cleanly with zero errors.
        r_trials = client.get("/api/strategies/trials")
        assert r_trials.status_code == 200
        trials_list = r_trials.json()
        assert trials_list["chain_valid"] is True
        assert trials_list["chain_errors"] == []

        # 4. GET /api/strategies/{id}/signal returns target_exposure/1 with strategy-v2.0.
        r_sig = client.get(f"/api/strategies/{strat_id}/signal")
        assert r_sig.status_code == 200, r_sig.text
        http_sig = r_sig.json()
        assert http_sig["schema_version"] == "target_exposure/1"
        assert http_sig["engine_version"] == "strategy-v2.0"
        assert http_sig["protocol_version"] == sp.STRATEGY_PROTOCOL_VERSION
        assert http_sig["complete"] is True
        # Unpromoted draft physically truncates signal evaluation strictly < FINAL_OOS_START.
        assert http_sig["data_as_of"] is not None
        assert http_sig["data_as_of"] < verify_core.FINAL_OOS_START
        assert http_sig["actionable"] is False
        assert len(http_sig["legs"]) == 2

        # 5. CLI `tb strategy signal` MUST be byte-for-byte identical to HTTP /signal,
        # and conform strictly to Draft 2020-12 `target_exposure/1` schema.
        rc = cli_main(
            [
                "strategy",
                "signal",
                "--spec",
                str(strat_id),
                "--db",
                str(db_path),
                "--format",
                "json",
            ],
            now=fixed_now,
        )
        assert rc == 0
        out, err = capsys.readouterr()
        assert err == ""
        cli_env = json.loads(out)
        assert cli_env["schema_version"] == "tb.strategy.signal/1"
        assert verify_core.canonical_json(cli_env["data"]) == verify_core.canonical_json(http_sig)

        from app.cli import schemas as cli_schemas
        from tests.test_downstream_contract import _assert_valid_against_schema

        _assert_valid_against_schema(
            cli_env,
            cli_schemas.build_command_schema("strategy signal"),
            strict_declared=True,
        )
    finally:
        app.dependency_overrides.clear()
        memo.clear()
