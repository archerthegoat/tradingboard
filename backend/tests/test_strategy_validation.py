"""Comprehensive unit, adversarial, OOS-isolation, and perf tests for Strategy Validation v1.

Covers every locked invariant in `docs/modules/strategies.md` §3.4 (`v3.3-p2b`):
- Pure stdlib AST boundary & untouched `verify_core.CRISIS_WINDOWS`
- Server-side `derive_strategy_hypothesis_family` & multi-series Dev fingerprint sensitivity
- Exact `math.sumprod` Stage A null kernel ≡ `total_return.simulate_portfolio_returns` (`<= 1e-12`)
  for BOTH `next_open` and `next_close`, at identity AND random permutations, with ex-dividends
  and stale US3M fixings
- Warm-started Benchmark B (`w_bar_i`), null invariance, multi-asset Benchmark A & selection tilt,
  and OOS Dev-`w_bar` sign-flip diagnostic (`benchb_dev_wbar_sign_flip`)
- Lo(2002)-style Newey–West / Bartlett HAC Sharpe (`sr_hac`), Mertens SE, strategy-local `T_eff`
  DSR, and doubled prefix-sum Politis–Romano stationary block bootstrap 95% CI
- All 3 matched nulls (`circular_shift`, `spell_shuffle`, `deployment_relocation`) + Besag–Clifford
  early stopping + conservative `p_family = max(p_applicable)` + `None` as exceedance
- Schmitt `delta=0.05` activity gate, 3-fold Purged WF, 4-window LOCO, `±20%` parameter plateau,
  6-window Stage B Crisis Anatomy (incl. ZigZag 10% `n_bear_episodes` & `synthetic_tr`)
- Physical OOS isolation in `explore`, Fresh-Tail OOS trading-day shift, all 3 `insufficient_oos`
  triggers, all 4 `oos_pass` checks, fail-closed `lineage_peek_end_unknown`, and tier/survivorship
  promotion guards
- Real `N = 50, T = 10,000` synthetic performance benchmark gate (`<= 5 min`)
"""

from __future__ import annotations

import ast
import math
import random
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain.bars import Bar

BACKEND_APP = Path(__file__).resolve().parents[1] / "app"


def _trading_dates(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _make_cyclic_regime_bundle(
    *,
    symbols: tuple[str, ...] = ("ETF_BROAD",),
    start_date: date = date(2006, 1, 2),
    n_days: int = 5_200,
    seed: int = 42,
    include_dividends: bool = True,
    us3m_rate: float = 3.0,
    strong_trend_signal: bool = True,
    symbol_data_tiers: dict[str, tr.DataTier] | None = None,
    oos_crash_magnitude: float = 0.0,
    oos_start: str = verify_core.FINAL_OOS_START,
) -> eng.MarketDataBundle:
    """Build deterministic multi-regime synthetic bars spanning 2008/2011/2018/2020/2022 + OOS.

    When `strong_trend_signal=True`, produces alternating persistent bull/bear phases (each ~45–90
    sessions) so a simple `close_above_sma(20)` trend strategy cleanly passes Dev activity,
    nulls, 3-fold WF, 4-window LOCO, plateau, Stage B, break-even, and Fresh-Tail OOS.
    """
    dates = _trading_dates(start_date, n_days)
    rng = random.Random(seed)
    bars_by_sym: dict[str, tuple[Bar, ...]] = {}
    divs_by_sym: dict[str, dict[str, float]] = {}
    cov_by_sym: dict[str, tr.DividendCoverageWindow] = {}

    for s_idx, sym in enumerate(symbols):
        bars: list[Bar] = []
        divs: dict[str, float] = {}
        price = 100.0 + 10.0 * s_idx
        phase_len = 55
        for i, d_str in enumerate(dates):
            if strong_trend_signal:
                # Deterministic alternating bull (+0.32%/d) / bear (-0.28%/d) phases across all
                # calendar decades so Dev, every WF fold, every LOCO subset, and OOS all contain
                # genuine trend regimes and >= 10% drawdowns.
                cycle = (i // phase_len) % 2
                drift = 0.0032 if cycle == 0 else -0.0028
                # Inject extra downturn in 2008, 2020, 2022 crisis windows for crisis anatomy.
                if (
                    "2008-01-01" <= d_str <= "2008-11-30"
                    or "2020-02-20" <= d_str <= "2020-04-10"
                    or "2022-01-05" <= d_str <= "2022-09-30"
                ):
                    drift = -0.0035
                if oos_crash_magnitude > 0.0 and d_str >= oos_start:
                    # Override OOS phase if a test wants a specific OOS crash or flat OOS.
                    oos_pos = i % 90
                    drift = -oos_crash_magnitude if oos_pos < 30 else 0.0018
                noise = rng.gauss(0.0, 0.0025)
            else:
                drift = 0.0002
                noise = rng.gauss(0.0, 0.009)

            open_p = price * (1.0 + 0.4 * drift + 0.5 * noise)
            close_p = open_p * (1.0 + 0.6 * drift + 0.5 * noise)
            open_p = max(1.0, open_p)
            close_p = max(1.0, close_p)
            hi = max(open_p, close_p) * 1.004
            lo = min(open_p, close_p) * 0.996
            bars.append(
                Bar(
                    date=d_str,
                    open=round(open_p, 6),
                    high=round(hi, 6),
                    low=round(lo, 6),
                    close=round(close_p, 6),
                    volume=1_000_000.0,
                )
            )
            if include_dividends and i > 0 and i % 63 == 0:
                divs[d_str] = round(close_p * 0.004, 6)
            price = close_p

        bars_by_sym[sym] = tuple(bars)
        divs_by_sym[sym] = divs
        cov_by_sym[sym] = tr.DividendCoverageWindow(
            synced_from=dates[0],
            synced_to=dates[-1],
        )

    # US3M fixings every 3rd trading day (tests <= 5 calendar day lag tolerance as well!).
    us3m = tuple((d, us3m_rate) for idx, d in enumerate(dates) if idx % 2 == 0)
    tiers: dict[str, tr.DataTier] = (
        dict(symbol_data_tiers)
        if symbol_data_tiers is not None
        else {sym: "tradeable_etf" for sym in symbols}
    )
    return eng.MarketDataBundle(
        bars_by_symbol=bars_by_sym,
        dividends_by_symbol=divs_by_sym,
        coverage_by_symbol=cov_by_sym,
        us3m_fixings=us3m,
        symbol_data_tiers=tiers,
    )


def _trend_spec(
    *,
    symbols: tuple[str, ...] = ("ETF_BROAD",),
    objective: sp.ObjectiveEnum = "risk_adjusted",
    sizing_mode: sp.SizingMode = "single_asset",
    fill_convention: tr.FillConvention = "next_open",
    cash_yield: tr.CashYieldMode = "US3M",
    return_basis: tr.ReturnBasis = "total_return",
    window: int = 20,
    commission_bps: float = 1.0,
    spread_bps: float = 2.0,
    slippage_bps: float = 3.0,
) -> sp.StrategySpec:
    raw = {
        "schema_version": "strategy/1",
        "name": "Synthetic Trend Timing",
        "description": "Synthetic trend strategy for protocol v1 tests",
        "category": "trend_following",
        "objective_enum": objective,
        "return_basis": return_basis,
        "universe": {"symbols": list(symbols)},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": symbols[0],
                "window": window,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "selection": {},
        "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
        "sizing": {"mode": sizing_mode, "max_single_weight": 1.0},
        "stops": {"mode": "none"},
        "execution": {
            "fill_convention": fill_convention,
            "cash_yield": cash_yield,
            "commission_bps": commission_bps,
            "spread_bps": spread_bps,
            "slippage_bps": slippage_bps,
        },
    }
    return sp.parse_strategy_spec(raw)


# ---------------------------------------------------------------------------
# 1. Pure stdlib AST boundary & shared verify_core immutability
# ---------------------------------------------------------------------------


def test_strategy_validation_is_pure_stdlib_and_verify_core_untouched():
    src = (BACKEND_APP / "domain" / "strategy_validation.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = {"pandas", "numpy", "pydantic", "sqlite3", "httpx", "requests", "fastapi", "os"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in forbidden, f"forbidden import {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            root = mod.split(".")[0]
            assert root not in forbidden, f"forbidden import from {mod}"
            if root == "app":
                assert mod.startswith("app.domain"), f"domain module imported non-domain: {mod}"
    # Check non-docstring AST identifiers and string literals for forbidden `adjclose`.
    doc_nodes: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        ):
            doc_nodes.add(id(node.body[0].value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            assert "adjclose" not in node.id.lower()
        elif isinstance(node, ast.Attribute):
            assert "adjclose" not in node.attr.lower()
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in doc_nodes
        ):
            assert "adjclose" not in node.value.lower()
    assert len(verify_core.CRISIS_WINDOWS) == 4
    assert len(sv.STRATEGY_CRISIS_ANATOMY_WINDOWS) == 6


# ---------------------------------------------------------------------------
# 2. Server-side family derivation & multi-series Dev fingerprint
# ---------------------------------------------------------------------------


def test_server_side_hypothesis_family_and_multi_series_dev_fingerprint():
    ev_hash = "a" * 64
    raw = {
        "schema_version": "strategy/1",
        "name": "Event Combo",
        "description": "Combines synthetic event with price trend",
        "category": "event_composition",
        "objective_enum": "drawdown",
        "return_basis": "total_return",
        "universe": {"symbols": ["SPY"]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "combine",
                "op": "and",
                "children": [
                    {"type": "primitive", "kind": "close_above_sma", "symbol": "SPY", "window": 20},
                    {
                        "type": "primitive",
                        "kind": "event_ref",
                        "event_key": "synth_credit_shock",
                        "event_version": "1",
                        "event_spec_hash": ev_hash,
                        "events_version": "v2.1",
                        "hold_days": 15,
                    },
                ],
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "selection": {},
        "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": {"mode": "none"},
        "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
    }
    spec = sp.parse_strategy_spec(raw)
    meta = {
        "synth_credit_shock": sp.EventOrthogonalityMeta(
            event_key="synth_credit_shock",
            category="credit",
            hypothesis_family="credit_spread",
            reading_roots=frozenset({"CREDIT_HY"}),
        )
    }
    fam = sv.derive_strategy_hypothesis_family(spec, meta)
    assert fam == "strategy:drawdown:EQUITY_SPX+credit_spread"

    with pytest.raises(ValueError, match="missing_event_orthogonality_metadata"):
        sv.derive_strategy_hypothesis_family(spec, {})

    # Build bundle spanning Dev + OOS with event timeline.
    base = _make_cyclic_regime_bundle(symbols=("SPY",), start_date=date(2021, 1, 4), n_days=700)
    dates = [b.date for b in base.bars_by_symbol["SPY"]]
    ev_tl = {d: ("triggered" if i % 50 == 0 else "not_triggered") for i, d in enumerate(dates)}
    bundle = eng.MarketDataBundle(
        bars_by_symbol=base.bars_by_symbol,
        dividends_by_symbol=base.dividends_by_symbol,
        coverage_by_symbol=base.coverage_by_symbol,
        us3m_fixings=base.us3m_fixings,
        event_timelines={"synth_credit_shock": ev_tl},
        event_metadata=meta,
        symbol_data_tiers=base.symbol_data_tiers,
    )
    fp_base = sv.compute_strategy_data_fingerprint(spec, bundle)

    # Mutating OOS bars, dividends, US3M, or events MUST leave Dev fingerprint byte-identical.
    oos_bars = list(bundle.bars_by_symbol["SPY"])
    for idx, b in enumerate(oos_bars):
        if b.date >= verify_core.FINAL_OOS_START:
            oos_bars[idx] = Bar(b.date, b.open * 9.0, b.high * 9.5, b.low * 8.5, b.close * 9.2, 1.0)
    oos_divs = dict(bundle.dividends_by_symbol["SPY"])
    oos_divs["2023-06-15"] = 99.9
    oos_us3m = [
        (d, 99.0 if d >= verify_core.FINAL_OOS_START else r) for d, r in bundle.us3m_fixings
    ]
    oos_ev = {
        d: ("triggered" if d >= verify_core.FINAL_OOS_START else st) for d, st in ev_tl.items()
    }
    mutated_oos = eng.MarketDataBundle(
        bars_by_symbol={"SPY": tuple(oos_bars)},
        dividends_by_symbol={"SPY": oos_divs},
        coverage_by_symbol=bundle.coverage_by_symbol,
        us3m_fixings=tuple(oos_us3m),
        event_timelines={"synth_credit_shock": oos_ev},
        event_metadata=meta,
        symbol_data_tiers=bundle.symbol_data_tiers,
    )
    assert sv.compute_strategy_data_fingerprint(spec, mutated_oos) == fp_base

    # Mutating Dev open, dividend, US3M, or event timeline MUST each change the fingerprint.
    dev_idx = 50
    b0 = bundle.bars_by_symbol["SPY"][dev_idx]
    dev_bars_open = list(bundle.bars_by_symbol["SPY"])
    dev_bars_open[dev_idx] = Bar(b0.date, b0.open + 0.01, b0.high, b0.low, b0.close, b0.volume)
    assert (
        sv.compute_strategy_data_fingerprint(
            spec,
            eng.MarketDataBundle(
                bars_by_symbol={"SPY": tuple(dev_bars_open)},
                dividends_by_symbol=bundle.dividends_by_symbol,
                coverage_by_symbol=bundle.coverage_by_symbol,
                us3m_fixings=bundle.us3m_fixings,
                event_timelines=bundle.event_timelines,
                event_metadata=meta,
                symbol_data_tiers=bundle.symbol_data_tiers,
            ),
        )
        != fp_base
    )

    dev_divs = dict(bundle.dividends_by_symbol["SPY"])
    dev_divs[b0.date] = 0.55
    assert (
        sv.compute_strategy_data_fingerprint(
            spec,
            eng.MarketDataBundle(
                bars_by_symbol=bundle.bars_by_symbol,
                dividends_by_symbol={"SPY": dev_divs},
                coverage_by_symbol=bundle.coverage_by_symbol,
                us3m_fixings=bundle.us3m_fixings,
                event_timelines=bundle.event_timelines,
                event_metadata=meta,
                symbol_data_tiers=bundle.symbol_data_tiers,
            ),
        )
        != fp_base
    )

    dev_us3m = list(bundle.us3m_fixings)
    dev_us3m[5] = (dev_us3m[5][0], dev_us3m[5][1] + 0.25)
    assert (
        sv.compute_strategy_data_fingerprint(
            spec,
            eng.MarketDataBundle(
                bars_by_symbol=bundle.bars_by_symbol,
                dividends_by_symbol=bundle.dividends_by_symbol,
                coverage_by_symbol=bundle.coverage_by_symbol,
                us3m_fixings=tuple(dev_us3m),
                event_timelines=bundle.event_timelines,
                event_metadata=meta,
                symbol_data_tiers=bundle.symbol_data_tiers,
            ),
        )
        != fp_base
    )

    dev_ev = dict(ev_tl)
    dev_ev[b0.date] = "triggered" if dev_ev[b0.date] != "triggered" else "not_triggered"
    assert (
        sv.compute_strategy_data_fingerprint(
            spec,
            eng.MarketDataBundle(
                bars_by_symbol=bundle.bars_by_symbol,
                dividends_by_symbol=bundle.dividends_by_symbol,
                coverage_by_symbol=bundle.coverage_by_symbol,
                us3m_fixings=bundle.us3m_fixings,
                event_timelines={"synth_credit_shock": dev_ev},
                event_metadata=meta,
                symbol_data_tiers=bundle.symbol_data_tiers,
            ),
        )
        != fp_base
    )


# ---------------------------------------------------------------------------
# 3. Exact `math.sumprod` Stage A kernel ≡ `advance_session` (<= 1e-12)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fill_convention", ["next_open", "next_close"])
def test_stage_a_sumprod_kernel_matches_advance_session_identity_and_shuffled(
    fill_convention: tr.FillConvention,
):
    """Proves exact algebraic equivalence (<= 1e-12) across 5 assets, ex-dividends & stale US3M."""
    syms = ("ETF_A", "ETF_B", "ETF_C", "ETF_D", "ETF_E")
    bundle = _make_cyclic_regime_bundle(
        symbols=syms,
        start_date=date(2019, 1, 2),
        n_days=320,
        seed=7,
        include_dividends=True,
        us3m_rate=4.25,
    )
    spec = _trend_spec(
        symbols=syms,
        sizing_mode="equal_weight",
        fill_convention=fill_convention,
        cash_yield="US3M",
    )
    bt = eng.run_strategy_backtest(spec, bundle)
    mats = sv._build_market_matrices(spec, bundle, bt)
    start_idx = 2
    end_idx = len(bt.days) - 1

    # (a) Identity permutation must match `bt.days[k].r_stage_a` to <= 1e-12 on every session.
    w_rows, e_rows, w_pre, e_pre, g_id_pre = sv._applied_window_weights(mats, start_idx, end_idx)
    r_id = sv.eval_stage_a_kernel(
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
    assert r_id is not None
    max_err_id = max(abs(r_id[u] - bt.days[start_idx + u].r_stage_a) for u in range(len(r_id)))
    assert max_err_id <= 1e-12

    # (b) Random permutation must match full `simulate_portfolio_returns` replay to <= 1e-12.
    rng = random.Random(1234)
    perm_idx = list(range(len(w_rows)))
    rng.shuffle(perm_idx)
    ws_shuf = [w_rows[p] for p in perm_idx]
    es_shuf = [e_rows[p] for p in perm_idx]
    r_shuf = sv.eval_stage_a_kernel(
        ws_shuf,
        es_shuf,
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
    assert r_shuf is not None

    # Replay that exact shuffled sequence via `simulate_portfolio_returns` with warm-start day 0..1.
    sim_dates = mats.dates[start_idx - 2 : end_idx + 1]
    w_pre_dict = {sym: w_pre[i] for i, sym in enumerate(syms)}
    if fill_convention == "next_open":
        # target_weights[t - 1] is applied in session t:
        # t=1 (date start_idx-1) applies w_pre -> ends day start_idx-1 with close_weights(w_pre)
        # t=2+u (date start_idx+u) applies ws_shuf[u]
        sim_targets = (
            [w_pre_dict]
            + [{sym: row[i] for i, sym in enumerate(syms)} for row in ws_shuf]
            + [w_pre_dict]
        )
    else:
        # next_close: t=2+u earns r_cc on target_weights[t - 2]:
        # t=1 applies ws_shuf[0] at close of start_idx-1 -> earns on t=2 (start_idx)
        sim_targets = [{sym: row[i] for i, sym in enumerate(syms)} for row in ws_shuf] + [
            w_pre_dict,
            w_pre_dict,
        ]

    sim = tr.simulate_portfolio_returns(
        sim_dates,
        mats.bars_map,
        mats.divs_effective,
        sim_targets,
        fill_convention=fill_convention,
        cash_yield="US3M",
        costs=tr.CostAssumptions(1.0, 2.0, 3.0),
        us3m_fixings=bundle.us3m_fixings,
        coverage_by_symbol=bundle.coverage_by_symbol,
        symbols=syms,
        required_return_basis="total_return",
    )
    max_err_shuf = max(abs(r_shuf[u] - sim.days[2 + u].r_stage_a) for u in range(len(r_shuf)))
    assert max_err_shuf <= 1e-12


# ---------------------------------------------------------------------------
# 4. Warm-started Benchmark B, HAC Sharpe, Mertens SE, Strategy DSR, Bootstrap
# ---------------------------------------------------------------------------


def test_benchmark_b_warm_start_avoids_entry_turnover_and_emits_tilt():
    syms = ("ETF_A", "ETF_B")
    bundle = _make_cyclic_regime_bundle(symbols=syms, start_date=date(2019, 1, 2), n_days=260)
    spec = _trend_spec(symbols=syms, sizing_mode="equal_weight")
    bt = eng.run_strategy_backtest(spec, bundle)
    mats = sv._build_market_matrices(spec, bundle, bt)
    bench = sv.compute_window_benchmarks(
        spec, bundle, mats, start_idx=2, end_idx=len(bt.days) - 1, include_uniform_tilt=True
    )
    # First scored day has tiny drift-rebalance cost (NOT full build-up cost ~ e_bar * 5 bps).
    assert bench.e_bar > 0.2
    buildup_cost = bench.e_bar * (1.0 + 1.0 + 3.0) / 10_000.0
    assert bench.unit_cost_bench_b[0] < 0.2 * buildup_cost
    assert bench.selection_tilt_ann_stage_b_pp is not None


def test_hac_sharpe_mertens_se_strategy_dsr_and_politis_romano():
    # Degenerate checks: too short & zero variance.
    short_res = sv.compute_hac_sharpe([0.001] * 100)
    assert short_res.sr_ann is None and short_res.missing_reason == "lo_variance_degenerate"
    zero_var = sv.compute_hac_sharpe([0.001] * 300)
    assert zero_var.sr_ann is None and zero_var.missing_reason == "lo_variance_degenerate"

    # AR(1) positively autocorrelated series -> eta > 1 -> HAC Sharpe < naive iid Sharpe.
    rng = random.Random(99)
    ar_pos: list[float] = []
    val = 0.0
    for _ in range(1_000):
        val = 0.55 * val + rng.gauss(0.0006, 0.005)
        ar_pos.append(val)
    hac_pos = sv.compute_hac_sharpe(ar_pos)
    assert hac_pos.lag_l == 6  # floor(4 * (1000/100)^(2/9)) = 6
    assert hac_pos.eta is not None and hac_pos.eta > 1.5
    assert hac_pos.sr_ann is not None and hac_pos.sr_daily_raw is not None
    naive_ann = math.sqrt(252.0) * hac_pos.sr_daily_raw
    assert hac_pos.sr_ann < naive_ann

    # Mertens SE finite & positive; degenerate when radicand <= 0.
    se_val = sv.compute_mertens_hac_se(hac_pos)
    assert se_val is not None and se_val > 0.0
    bad_hac = sv.HacSharpeResult(
        sr_ann=5.0,
        sr_daily_hac=0.3,
        sr_daily_raw=10.0,
        mean_daily=0.1,
        gamma_0=1e-4,
        eta=1.0,
        lag_l=6,
        n_obs=504,
        skewness=10.0,
        kurtosis=1.0,
    )
    assert sv.compute_mertens_hac_se(bad_hac) is None

    # Strategy DSR decreases as `n_trials_lineage` increases, and honors >= 10 empirical rows.
    dsr_1 = sv.compute_strategy_dsr(hac_pos, n_trials_lineage=1)
    dsr_50 = sv.compute_strategy_dsr(hac_pos, n_trials_lineage=50)
    assert dsr_1.valid and dsr_50.valid
    assert dsr_1.dsr is not None and dsr_50.dsr is not None and dsr_50.dsr < dsr_1.dsr
    dsr_emp_ignored = sv.compute_strategy_dsr(
        hac_pos, n_trials_lineage=20, empirical_sr_var=0.5, same_family_strategy_rows=9
    )
    dsr_emp_used = sv.compute_strategy_dsr(
        hac_pos, n_trials_lineage=20, empirical_sr_var=0.5, same_family_strategy_rows=10
    )
    assert dsr_emp_ignored.used_empirical_var is False
    assert dsr_emp_used.used_empirical_var is True
    assert dsr_emp_used.dsr is not None and dsr_emp_ignored.dsr is not None
    assert dsr_emp_used.dsr < dsr_emp_ignored.dsr

    # Politis–Romano CI deterministic and excludes zero for strong positive series.
    ci1 = sv.compute_politis_romano_ci(ar_pos, perm_seed="0123456789abcdef")
    ci2 = sv.compute_politis_romano_ci(ar_pos, perm_seed="0123456789abcdef")
    assert ci1 is not None and ci1 == ci2
    assert ci1.mean_block_length == sv.BOOTSTRAP_MEAN_BLOCK == 40
    assert ci1.ci_low_pp < ci1.mean_ann_pp < ci1.ci_high_pp


# ---------------------------------------------------------------------------
# 5. Schmitt activity gate, Matched Nulls (1/2/3), and `apply_perturbed_param`
# ---------------------------------------------------------------------------


def test_schmitt_switches_and_rotation_only_rejected():
    # Binary path: 24 flips -> 12 round trips -> passes.
    binary = [0.0 if (i // 10) % 2 == 0 else 1.0 for i in range(250)]
    act = sv.evaluate_dev_activity_gate(binary, objective="risk_adjusted")
    assert act.passed is True and act.round_trips >= 10

    # Constant 100% invested rotation-only path -> rejected as `exposure_out_of_band`.
    const_full = [1.0] * 300
    act_rot = sv.evaluate_dev_activity_gate(const_full, objective="risk_adjusted")
    assert act_rot.passed is False and act_rot.block_code == "exposure_out_of_band"

    # Multi-tier path: same-side tier moves (0.8 <-> 1.0 above e_bar=0.5) do NOT count as switches.
    same_side = [0.8 if i % 2 == 0 else 1.0 for i in range(200)]
    _, sw_same, _, _ = sv.compute_schmitt_switches(same_side, center=0.5)
    assert sw_same == 0

    # `None` exceedance is always conservative (True).
    assert sv._is_exceedance(None, 0.5) is True


def test_matched_nulls_all_three_types_and_p_family_max():
    # Single-asset `dip_buy` triggers all 3 nulls (shift + spell + deployment_relocation).
    bundle = _make_cyclic_regime_bundle(
        symbols=("ETF_BROAD",), start_date=date(2014, 1, 2), n_days=1_600, strong_trend_signal=True
    )
    spec_dip = _trend_spec(
        symbols=("ETF_BROAD",), objective="dip_buy", sizing_mode="single_asset", window=20
    )
    bt = eng.run_strategy_backtest(spec_dip, bundle)
    mats = sv._build_market_matrices(spec_dip, bundle, bt)
    bench = sv.compute_window_benchmarks(
        spec_dip, bundle, mats, start_idx=2, end_idx=len(bt.days) - 1
    )
    r_a = [d.r_stage_a for d in bt.days[2:]]
    obs = sv._primary_stat_from_returns("dip_buy", r_a, bench.r_a_bench_b)
    nulls, p_fam = sv.run_matched_nulls(
        spec_dip,
        mats,
        start_idx=2,
        end_idx=len(bt.days) - 1,
        r_a_bench_b=bench.r_a_bench_b,
        stat_obs=obs,
        perm_seed="abcdef0123456789",
        max_draws=400,
    )
    by_id = {n.null_id: n for n in nulls}
    assert by_id["circular_shift"].applicable and by_id["circular_shift"].status == "evaluated"
    assert by_id["spell_shuffle"].applicable and by_id["spell_shuffle"].status == "evaluated"
    assert (
        by_id["deployment_relocation"].applicable
        and by_id["deployment_relocation"].status == "evaluated"
    )
    assert p_fam == max(
        by_id["circular_shift"].p_value,  # type: ignore[type-var]
        by_id["spell_shuffle"].p_value,  # type: ignore[type-var]
        by_id["deployment_relocation"].p_value,  # type: ignore[type-var]
    )

    # Multi-asset `risk_adjusted` marks BOTH spell_shuffle and deployment_relocation not_applicable.
    bundle2 = _make_cyclic_regime_bundle(
        symbols=("ETF_A", "ETF_B"), start_date=date(2016, 1, 4), n_days=900
    )
    spec_ma = _trend_spec(
        symbols=("ETF_A", "ETF_B"), objective="risk_adjusted", sizing_mode="equal_weight"
    )
    bt2 = eng.run_strategy_backtest(spec_ma, bundle2)
    mats2 = sv._build_market_matrices(spec_ma, bundle2, bt2)
    bench2 = sv.compute_window_benchmarks(
        spec_ma, bundle2, mats2, start_idx=2, end_idx=len(bt2.days) - 1
    )
    r_a2 = [d.r_stage_a for d in bt2.days[2:]]
    obs2 = sv._primary_stat_from_returns("risk_adjusted", r_a2, bench2.r_a_bench_b)
    nulls2, p_fam2 = sv.run_matched_nulls(
        spec_ma,
        mats2,
        start_idx=2,
        end_idx=len(bt2.days) - 1,
        r_a_bench_b=bench2.r_a_bench_b,
        stat_obs=obs2,
        perm_seed="abcdef0123456789",
        max_draws=200,
    )
    by_id2 = {n.null_id: n for n in nulls2}
    assert by_id2["circular_shift"].applicable is True
    assert (
        by_id2["spell_shuffle"].applicable is False
        and by_id2["spell_shuffle"].status == "not_applicable"
    )
    assert (
        by_id2["deployment_relocation"].applicable is False
        and by_id2["deployment_relocation"].status == "not_applicable"
    )
    assert p_fam2 == by_id2["circular_shift"].p_value


def test_apply_perturbed_param_covers_votes_filter_sizing_and_stops():
    raw = {
        "schema_version": "strategy/1",
        "name": "Rich Perturb Spec",
        "description": "Tests every perturbable parameter path",
        "category": "cross_sectional",
        "objective_enum": "risk_adjusted",
        "return_basis": "total_return",
        "universe": {"symbols": ["ETF_A", "ETF_B"]},
        "regime": {
            "mode": "vote_ladder",
            "votes": [
                {
                    "type": "primitive",
                    "kind": "ema_cross",
                    "symbol": "ETF_A",
                    "fast": 10,
                    "slow": 40,
                },
                {
                    "type": "primitive",
                    "kind": "tsmom",
                    "symbol": "ETF_B",
                    "lookback": 60,
                    "skip_days": 5,
                },
            ],
            "exposure_ladder": [0.0, 0.5, 1.0],
        },
        "selection": {
            "filter_signal": {
                "type": "primitive",
                "kind": "drawdown_from_high",
                "symbol": "$leg",
                "window": 50,
                "op": "ge",
                "threshold_pct": -15,
            },
            "rank_by_rel_strength_benchmark": "SPY",
            "rank_window": 30,
            "top_k": 1,
        },
        "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
        "sizing": {
            "mode": "vol_target",
            "max_single_weight": 1.0,
            "vol_window": 20,
            "target_vol_pct": 15,
        },
        "stops": {"mode": "atr_trail", "atr_window": 14, "k_atr": 3.0},
        "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
    }
    spec = sp.parse_strategy_spec(raw)
    params = sp.perturbable_params(spec)
    assert len(params) >= 8
    for p in params:
        s_lo = sv.apply_perturbed_param(spec, p.path, p.minus_20_value)
        s_hi = sv.apply_perturbed_param(spec, p.path, p.plus_20_value)
        assert s_lo.spec_hash() != spec.spec_hash() or p.minus_20_value == p.base_value
        assert s_hi.spec_hash() != spec.spec_hash() or p.plus_20_value == p.base_value


# ---------------------------------------------------------------------------
# 6. Physical OOS isolation, End-to-End `explore` -> `promote_check`, Fresh-Tail OOS
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def cyclic_bundle_5400() -> eng.MarketDataBundle:
    """Shared deterministic 5,400-day multi-regime bundle spanning 2008/2011/2018/2020/2022+OOS."""
    return _make_cyclic_regime_bundle(
        symbols=("ETF_BROAD",),
        start_date=date(2006, 1, 2),
        n_days=5_400,
        seed=42,
        strong_trend_signal=True,
    )


@pytest.fixture(scope="module")
def cyclic_spec_ra() -> sp.StrategySpec:
    return _trend_spec(symbols=("ETF_BROAD",), objective="risk_adjusted", window=20)


@pytest.fixture(scope="module")
def cyclic_mut_bundle_5400(cyclic_bundle_5400: eng.MarketDataBundle) -> eng.MarketDataBundle:
    """Identical Dev history with wildly mutated OOS bars (>= 2022-12-01) for isolation proofs."""
    mut_bars = list(cyclic_bundle_5400.bars_by_symbol["ETF_BROAD"])
    for idx, b in enumerate(mut_bars):
        if b.date >= verify_core.FINAL_OOS_START:
            mut_bars[idx] = Bar(b.date, b.open * 5.0, b.high * 6.0, b.low * 4.0, b.close * 5.5, 1.0)
        else:
            pass
    return eng.MarketDataBundle(
        bars_by_symbol={"ETF_BROAD": tuple(mut_bars)},
        dividends_by_symbol=cyclic_bundle_5400.dividends_by_symbol,
        coverage_by_symbol=cyclic_bundle_5400.coverage_by_symbol,
        us3m_fixings=cyclic_bundle_5400.us3m_fixings,
        symbol_data_tiers=cyclic_bundle_5400.symbol_data_tiers,
    )


@pytest.fixture(scope="module")
def explore_report_5400(
    cyclic_spec_ra: sp.StrategySpec,
    cyclic_bundle_5400: eng.MarketDataBundle,
) -> sv.StrategyValidationReport:
    """Shared clean `explore` validation report so Dev assertions never recompute identically."""
    return sv.validate_strategy(cyclic_spec_ra, cyclic_bundle_5400, mode="explore")


def test_explore_physical_oos_isolation_and_fail_closed_guards(
    cyclic_bundle_5400: eng.MarketDataBundle,
    cyclic_spec_ra: sp.StrategySpec,
    cyclic_mut_bundle_5400: eng.MarketDataBundle,
    explore_report_5400: sv.StrategyValidationReport,
):
    bundle = cyclic_bundle_5400
    spec = cyclic_spec_ra
    mut_bundle = cyclic_mut_bundle_5400
    rep_explore = explore_report_5400

    assert rep_explore.verdict == "pass_dev"
    assert rep_explore.dev_pass is True
    assert rep_explore.oos is None and rep_explore.oos_end is None
    assert rep_explore.walk_forward.passed is True
    assert rep_explore.loco.passed is True and rep_explore.loco.covered_crises >= 3
    assert rep_explore.plateau.status == "pass"
    assert len(rep_explore.crisis_anatomy) == 6
    assert any(r.crisis_key == "GFC_2008" and r.covered for r in rep_explore.crisis_anatomy)

    # Hydrogen A1 regression: public `compute_strategy_data_fingerprint` auto-applies embargo
    # so full bundle, truncated Dev bundle, and `validate_strategy` all yield the exact same hash!
    dev_cut, _ = sv.resolve_dev_scored_cutoff(spec, bundle)
    fp_full = sv.compute_strategy_data_fingerprint(spec, bundle)
    fp_trunc = sv.compute_strategy_data_fingerprint(spec, bundle.truncate_as_of(dev_cut))
    assert fp_full == fp_trunc == rep_explore.data_fingerprint

    # Wildly mutate ALL OOS bars (>= 2022-12-01) -> `explore` output must be 100% byte-identical!
    rep_explore_mut = sv.validate_strategy(spec, mut_bundle, mode="explore")
    assert verify_core.canonical_json(rep_explore.to_dict()) == verify_core.canonical_json(
        rep_explore_mut.to_dict()
    )

    # Disabling nulls/plateau or overriding resample counts outside `descriptive` raises ValueError.
    with pytest.raises(ValueError, match="cannot be disabled outside descriptive mode"):
        sv.validate_strategy(spec, bundle, mode="explore", run_plateau=False)
    with pytest.raises(ValueError, match="cannot be disabled outside descriptive mode"):
        sv.validate_strategy(
            spec, bundle, mode="promote_check", fdr_pass=True, oos_peek_count=1, run_plateau=False
        )
    with pytest.raises(ValueError, match="cannot be disabled outside descriptive mode"):
        sv.validate_strategy(spec, bundle, mode="explore", run_nulls=False)
    with pytest.raises(ValueError, match="pinned to protocol constants"):
        sv.validate_strategy(spec, bundle, mode="explore", null_max_draws=300)
    with pytest.raises(ValueError, match="pinned to protocol constants"):
        sv.validate_strategy(spec, bundle, mode="explore", bootstrap_resamples=300)
    # Hydrogen M1 regression: `promote_check` with `fdr_pass=True` and `oos_peek_count < 1`
    # MUST fail closed BEFORE reading OOS!
    with pytest.raises(ValueError, match="requires oos_peek_count >= 1"):
        sv.validate_strategy(spec, bundle, mode="promote_check", fdr_pass=True, oos_peek_count=0)

    # `synthetic_tr` raises ValueError on `promote_check` (forbidden for OOS/promotion).
    synth_bundle = eng.MarketDataBundle(
        bars_by_symbol=bundle.bars_by_symbol,
        dividends_by_symbol=bundle.dividends_by_symbol,
        coverage_by_symbol=bundle.coverage_by_symbol,
        us3m_fixings=bundle.us3m_fixings,
        symbol_data_tiers={"ETF_BROAD": "synthetic_tr"},
    )
    with pytest.raises(ValueError, match="synthetic_tr_forbidden"):
        sv.validate_strategy(
            spec, synth_bundle, mode="promote_check", fdr_pass=True, oos_peek_count=1
        )


def test_full_promote_check_flow_matches_explore_and_passes_oos(
    cyclic_bundle_5400: eng.MarketDataBundle,
    cyclic_spec_ra: sp.StrategySpec,
    explore_report_5400: sv.StrategyValidationReport,
):
    # Full `promote_check` on clean bundle -> `promotable` + `dev_significant_oos_consistent`!
    rep_prom = sv.validate_strategy(
        cyclic_spec_ra,
        cyclic_bundle_5400,
        mode="promote_check",
        fdr_pass=True,
        oos_peek_count=1,
    )
    assert rep_prom.data_fingerprint == explore_report_5400.data_fingerprint
    assert rep_prom.perm_seed == explore_report_5400.perm_seed
    assert rep_prom.stat_obs_stage_a == explore_report_5400.stat_obs_stage_a
    assert rep_prom.p_family == explore_report_5400.p_family
    assert rep_prom.verdict == "promotable"
    assert rep_prom.oos_pass is True
    assert rep_prom.evidence_grade == "dev_significant_oos_consistent"
    assert rep_prom.oos is not None and rep_prom.oos.status == "pass"
    # Verify canonical JSON serialization works with zero NaN/Inf/type errors.
    rep_json = verify_core.canonical_json(rep_prom.to_dict())
    assert '"verdict":"promotable"' in rep_json


def test_promote_check_survivorship_unverified_blocks_before_oos(
    cyclic_spec_ra: sp.StrategySpec,
    cyclic_mut_bundle_5400: eng.MarketDataBundle,
    explore_report_5400: sv.StrategyValidationReport,
):
    # `survivorship_unverified=True` blocks BEFORE unsealing OOS: wildly mutated OOS yields
    # byte-identical Dev metrics & null OOS fields compared to clean `explore_report_5400`!
    rep_surv = sv.validate_strategy(
        cyclic_spec_ra,
        cyclic_mut_bundle_5400,
        mode="promote_check",
        fdr_pass=True,
        oos_peek_count=1,
        survivorship_unverified=True,
    )
    assert rep_surv.verdict != "promotable"
    assert rep_surv.oos is None and rep_surv.oos_pass is None and rep_surv.fdr_pass is None
    assert rep_surv.promotion_blocked_reason == "survivorship_unverified_cannot_promote"
    meta_keys = {"mode", "survivorship_unverified", "promotion_blocked_reason", "verdict"}
    surv_dev = {k: v for k, v in rep_surv.to_dict().items() if k not in meta_keys}
    clean_dev = {k: v for k, v in explore_report_5400.to_dict().items() if k not in meta_keys}
    assert verify_core.canonical_json(surv_dev) == verify_core.canonical_json(clean_dev)


def test_promote_check_untradeable_index_blocks_before_oos(
    cyclic_bundle_5400: eng.MarketDataBundle,
    cyclic_spec_ra: sp.StrategySpec,
):
    # `untradeable_index` blocks BEFORE unsealing OOS and keeps `synthetic_tr=False` on anatomy.
    idx_bundle = eng.MarketDataBundle(
        bars_by_symbol=cyclic_bundle_5400.bars_by_symbol,
        dividends_by_symbol=cyclic_bundle_5400.dividends_by_symbol,
        coverage_by_symbol=cyclic_bundle_5400.coverage_by_symbol,
        us3m_fixings=cyclic_bundle_5400.us3m_fixings,
        symbol_data_tiers={"ETF_BROAD": "untradeable_index"},
    )
    rep_idx = sv.validate_strategy(
        cyclic_spec_ra,
        idx_bundle,
        mode="promote_check",
        fdr_pass=True,
        oos_peek_count=1,
    )
    assert rep_idx.verdict != "promotable"
    assert rep_idx.oos is None and rep_idx.oos_pass is None and rep_idx.fdr_pass is None
    assert rep_idx.promotion_blocked_reason == "data_tier_untradeable_index_cannot_promote"
    # Hydrogen Nit 2 regression: `untradeable_index` does NOT set `synthetic_tr=True` on anatomy.
    assert all(row.synthetic_tr is False for row in rep_idx.crisis_anatomy)


def test_fresh_tail_oos_triggers_and_fail_closed_guards(
    cyclic_bundle_5400: eng.MarketDataBundle,
    cyclic_spec_ra: sp.StrategySpec,
):
    bundle = cyclic_bundle_5400
    spec = cyclic_spec_ra
    bt = eng.run_strategy_backtest(spec, bundle)
    mats = sv._build_market_matrices(spec, bundle, bt)
    dev_w = {"ETF_BROAD": 0.5}

    # 1) `upstream_peek_end_unknown=True` -> fail-closed `lineage_peek_end_unknown`.
    r_unk = sv.evaluate_fresh_tail_oos(
        spec,
        bundle,
        bt,
        mats,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=1.5,
        dev_turn_ann=5.0,
        dev_w_bar=dev_w,
        oos_peek_count=1,
        upstream_peek_end_unknown=True,
    )
    assert r_unk.status == "fail" and r_unk.reason == "lineage_peek_end_unknown"

    # 2) Contaminated (`oos_peek_count = 4 > 3`) -> fail-closed, zero OOS metrics exposed.
    r_contam = sv.evaluate_fresh_tail_oos(
        spec,
        bundle,
        bt,
        mats,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=1.5,
        dev_turn_ann=5.0,
        dev_w_bar=dev_w,
        oos_peek_count=4,
    )
    assert (
        r_contam.oos_contaminated is True
        and r_contam.status == "fail"
        and r_contam.sr_oos_stage_a is None
    )

    # 3) Fresh-Tail shift via `upstream_last_peek_oos_end` advances start by `1 + emb` trading days.
    r_plain = sv.evaluate_fresh_tail_oos(
        spec,
        bundle,
        bt,
        mats,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=1.0,
        dev_turn_ann=20.0,
        dev_w_bar=dev_w,
        oos_peek_count=1,
    )
    r_shifted = sv.evaluate_fresh_tail_oos(
        spec,
        bundle,
        bt,
        mats,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=1.0,
        dev_turn_ann=20.0,
        dev_w_bar=dev_w,
        oos_peek_count=1,
        upstream_last_peek_oos_end="2023-06-30",
    )
    assert r_plain.oos_scored_start is not None and r_shifted.oos_scored_start is not None
    assert r_shifted.oos_scored_start > "2023-06-30"
    j_idx = max(i for i, d in enumerate(mats.dates) if d <= "2023-06-30")
    exp_idx = j_idx + 1 + sp.effective_embargo_sessions(spec)
    assert r_shifted.oos_scored_start == mats.dates[exp_idx]

    # 4) Fresh-Tail pushed near end of history -> `T_oos < 504` -> `insufficient_oos`.
    r_short = sv.evaluate_fresh_tail_oos(
        spec,
        bundle,
        bt,
        mats,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=1.0,
        dev_turn_ann=20.0,
        dev_w_bar=dev_w,
        oos_peek_count=1,
        upstream_last_peek_oos_end="2025-06-01",
    )
    assert r_short.status == "insufficient_oos" and r_short.n_sessions < sv.MIN_OOS_SESSIONS

    # 5) `drawdown` objective when Benchmark A OOS max drawdown < 10% -> `insufficient_oos`.
    calm_dates = _trading_dates(date(2020, 1, 2), 1_400)
    calm_bars = []
    px = 100.0
    for d in calm_dates:
        # Smooth upward trend in OOS with zero >= 10% drawdown.
        ret = 0.0005 if d >= verify_core.FINAL_OOS_START else 0.0004
        o_p = px
        c_p = px * (1.0 + ret)
        calm_bars.append(Bar(d, o_p, max(o_p, c_p) * 1.002, min(o_p, c_p) * 0.998, c_p, 1e6))
        px = c_p
    calm_bundle = eng.MarketDataBundle(
        bars_by_symbol={"ETF_BROAD": tuple(calm_bars)},
        dividends_by_symbol={"ETF_BROAD": {}},
        coverage_by_symbol={"ETF_BROAD": tr.DividendCoverageWindow(calm_dates[0], calm_dates[-1])},
        us3m_fixings=tuple((d, 3.0) for d in calm_dates),
        symbol_data_tiers={"ETF_BROAD": "tradeable_etf"},
    )
    spec_dd = _trend_spec(symbols=("ETF_BROAD",), objective="drawdown", window=20)
    bt_dd = eng.run_strategy_backtest(spec_dd, calm_bundle)
    mats_dd = sv._build_market_matrices(spec_dd, calm_bundle, bt_dd)
    r_dd_insuff = sv.evaluate_fresh_tail_oos(
        spec_dd,
        calm_bundle,
        bt_dd,
        mats_dd,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=0.5,
        dev_turn_ann=10.0,
        dev_w_bar={"ETF_BROAD": 0.5},
        oos_peek_count=1,
    )
    assert r_dd_insuff.status == "insufficient_oos"
    assert r_dd_insuff.mdd_b_bench_a_frac is not None and r_dd_insuff.mdd_b_bench_a_frac < 0.10

    # 6) Check #4 turnover violation (`turn_ann_oos > 1.5 * dev_turn_ann`) -> `fail`.
    r_turn_fail = sv.evaluate_fresh_tail_oos(
        spec,
        bundle,
        bt,
        mats,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=1.0,
        dev_turn_ann=0.01,  # artificially tiny Dev turnover so check #4 fails
        dev_w_bar=dev_w,
        oos_peek_count=1,
    )
    assert r_turn_fail.status == "fail" and r_turn_fail.check4_turnover_pass is False

    # 7) Check #1 Sharpe degradation (`z < -1.645`) -> `fail`.
    r_sr_fail = sv.evaluate_fresh_tail_oos(
        spec,
        bundle,
        bt,
        mats,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=25.0,  # extreme Dev SR forces (SR_oos - SR_dev)/SE < -1.645
        dev_turn_ann=50.0,
        dev_w_bar=dev_w,
        oos_peek_count=1,
    )
    assert r_sr_fail.status == "fail" and r_sr_fail.check1_sharpe_pass is False

    # 8) OOS Dev-w_bar sensitivity sign flip (`benchb_dev_wbar_sign_flip`).
    r_flip = sv.evaluate_fresh_tail_oos(
        spec,
        bundle,
        bt,
        mats,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=0.5,
        dev_turn_ann=50.0,
        dev_w_bar={"ETF_BROAD": 1.0},  # extreme Dev w_bar vs OOS realized ~0.5
        oos_peek_count=1,
    )
    assert r_flip.dev_wbar_ann_net_active_b is not None
    assert isinstance(r_flip.benchb_dev_wbar_sign_flip, bool)

    # 9) Hydrogen Nit 2: `switches_oos < 4` -> `insufficient_oos` on smooth non-switching OOS.
    spec_ra_calm = _trend_spec(symbols=("ETF_BROAD",), objective="risk_adjusted", window=20)
    bt_calm = eng.run_strategy_backtest(spec_ra_calm, calm_bundle)
    mats_calm = sv._build_market_matrices(spec_ra_calm, calm_bundle, bt_calm)
    r_sw_insuff = sv.evaluate_fresh_tail_oos(
        spec_ra_calm,
        calm_bundle,
        bt_calm,
        mats_calm,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=0.5,
        dev_turn_ann=10.0,
        dev_w_bar={"ETF_BROAD": 0.5},
        oos_peek_count=1,
    )
    assert r_sw_insuff.status == "insufficient_oos" and r_sw_insuff.switches < sv.MIN_OOS_SWITCHES

    # 10) Hydrogen Nit 2: Check #2 (`ann_net_active_b < -0.5%`) & Check #3 (`MDD > 1.25x Bench B`).
    # Inverted trend (`not(close_above_sma(20))`) holds strictly in bear phases -> fails both!
    spec_inv = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "Inverted Trend Fail OOS",
            "description": "Buys strictly below SMA(20) to trigger OOS checks 2 and 3",
            "category": "custom",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["ETF_BROAD"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "combine",
                    "op": "not",
                    "children": [
                        {
                            "type": "primitive",
                            "kind": "close_above_sma",
                            "symbol": "ETF_BROAD",
                            "window": 20,
                        }
                    ],
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "selection": {},
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )
    bt_inv = eng.run_strategy_backtest(spec_inv, bundle)
    mats_inv = sv._build_market_matrices(spec_inv, bundle, bt_inv)
    r_c23 = sv.evaluate_fresh_tail_oos(
        spec_inv,
        bundle,
        bt_inv,
        mats_inv,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=0.5,
        dev_turn_ann=50.0,
        dev_w_bar={"ETF_BROAD": 0.5},
        oos_peek_count=1,
    )
    assert r_c23.status == "fail"
    assert r_c23.check2_net_active_pass is False
    assert r_c23.check3_mdd_pass is False


def test_descriptive_mode_and_crisis_anatomy_synthetic_tr_and_zigzag():
    bundle = _make_cyclic_regime_bundle(
        symbols=("ETF_BROAD",),
        start_date=date(2006, 1, 2),
        n_days=5_200,
        strong_trend_signal=True,
        symbol_data_tiers={"ETF_BROAD": "synthetic_tr"},
    )
    spec = _trend_spec(symbols=("ETF_BROAD",), objective="risk_adjusted", window=20)
    rep_desc = sv.validate_strategy(spec, bundle, mode="descriptive", bootstrap_resamples=200)
    assert rep_desc.verdict == "descriptive"
    assert rep_desc.dev_pass is None
    assert rep_desc.fdr_pass is None
    assert rep_desc.oos_pass is None
    assert rep_desc.null_tests == ()
    assert rep_desc.plateau.status == "not_applicable"
    assert rep_desc.data_tier == "synthetic_tr"
    assert len(rep_desc.crisis_anatomy) == 6
    assert all(row.synthetic_tr is True for row in rep_desc.crisis_anatomy)
    gfc = next(row for row in rep_desc.crisis_anatomy if row.crisis_key == "GFC_2008")
    assert gfc.covered is True
    assert gfc.mdd_a_pct is not None and gfc.mdd_a_pct > 10.0
    assert gfc.n_bear_episodes >= 1


def test_drawdown_objective_cagr_giveup_constraint():
    """Verify `drawdown` objective enforces `MAX_CAGR_GIVEUP_PP = 1.0` pp/yr and grid break-even."""
    assert sv.MAX_CAGR_GIVEUP_PP == 1.0
    bundle = _make_cyclic_regime_bundle(
        symbols=("ETF_BROAD",), start_date=date(2006, 1, 2), n_days=5_200, strong_trend_signal=True
    )
    spec_dd = _trend_spec(symbols=("ETF_BROAD",), objective="drawdown", window=20)
    rep_dd = sv.validate_strategy(spec_dd, bundle, mode="explore")
    assert rep_dd.breakeven_drawdown is not None and rep_dd.breakeven_linear is None
    assert rep_dd.delta_ulcer_dev_stage_b_pct is not None
    assert rep_dd.cagr_giveup_dev_stage_b_pp is not None
    # Hydrogen M2 regression: compounded CAGR matches scored Dev CAGR to <= 1e-12.
    assert rep_dd.dev_benchmark.cagr_b_stage_b_pct is not None
    assert rep_dd.reality_gap_dev.compounded.cagr_b is not None
    scored_strat_cagr_pct = (
        rep_dd.dev_benchmark.cagr_b_stage_b_pct - rep_dd.cagr_giveup_dev_stage_b_pp
    )
    rg_cagr_pct = rep_dd.reality_gap_dev.compounded.cagr_b * 100.0
    assert abs(scored_strat_cagr_pct - rg_cagr_pct) <= 1e-12


# ---------------------------------------------------------------------------
# 7. Performance Benchmark Gate: Synthetic `N = 50, T = 10,000` (<= 5 min)
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_perf_gate_n50_t10000_within_5_minute_budget():
    """Proves real `N=50, T=10,000` full `explore` + 5,000-shift kernel budget stays << 300s."""
    syms = tuple(f"ETF_{i:02d}" for i in range(50))
    # 10,000 trading days starting 1985-01-02 reaches ~2023-05 (Dev ~9,800 sessions).
    dates = _trading_dates(date(1985, 1, 2), 10_000)
    rng = random.Random(2026)
    bars_by_sym: dict[str, tuple[Bar, ...]] = {}
    divs_by_sym: dict[str, dict[str, float]] = {}
    cov_by_sym: dict[str, tr.DividendCoverageWindow] = {}
    for s_idx, sym in enumerate(syms):
        px = 50.0 + s_idx
        b_list: list[Bar] = []
        d_map: dict[str, float] = {}
        for i, d_str in enumerate(dates):
            r = rng.gauss(0.0003, 0.01)
            o_p = px
            c_p = max(1.0, px * (1.0 + r))
            hi = max(o_p, c_p) * 1.003
            lo = min(o_p, c_p) * 0.997
            b_list.append(Bar(d_str, o_p, hi, lo, c_p, 1_000_000.0))
            if i > 0 and i % 126 == 0:
                d_map[d_str] = round(c_p * 0.005, 4)
            px = c_p
        bars_by_sym[sym] = tuple(b_list)
        divs_by_sym[sym] = d_map
        cov_by_sym[sym] = tr.DividendCoverageWindow(dates[0], dates[-1])
    us3m = tuple((d, 3.0) for i, d in enumerate(dates) if i % 3 == 0)
    bundle = eng.MarketDataBundle(
        bars_by_symbol=bars_by_sym,
        dividends_by_symbol=divs_by_sym,
        coverage_by_symbol=cov_by_sym,
        us3m_fixings=us3m,
        symbol_data_tiers={sym: "tradeable_etf" for sym in syms},
    )
    spec = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": "Perf N50 T10k",
            "description": "Synthetic 50-asset 10k-session benchmark spec",
            "category": "trend_following",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": list(syms)},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": syms[0],
                    "window": 20,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "selection": {},
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            "sizing": {"mode": "equal_weight", "max_single_weight": 0.1},
            "stops": {"mode": "none"},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
    )

    t0 = time.perf_counter()
    rep = sv.validate_strategy(spec, bundle, mode="explore")
    elapsed_explore = time.perf_counter() - t0
    assert rep.n_sessions_dev >= 9_000
    assert elapsed_explore < 120.0, f"N=50, T=10k explore took {elapsed_explore:.1f}s >= 120s"

    # Measure the additional `promote_check` full-history backtest + OOS scoring overhead AND
    # 100 unstopped `eval_stage_a_kernel` + `_fast_hac_sharpe_ann` circular-shift draws
    # (linearly extrapolated to worst-case full 5,000 unstopped draws) to bound total `<= 300s`.
    t_full = time.perf_counter()
    bt_full = eng.run_strategy_backtest(spec, bundle)
    mats_full = sv._build_market_matrices(spec, bundle, bt_full)
    sv.evaluate_fresh_tail_oos(
        spec,
        bundle,
        bt_full,
        mats_full,
        oos_start=verify_core.FINAL_OOS_START,
        dev_sr_stage_a=rep.dev_hac_stage_a.sr_ann,
        dev_turn_ann=rep.dev_turn_ann,
        dev_w_bar=rep.dev_benchmark.w_bar,
        oos_peek_count=1,
    )
    elapsed_promote_extra = time.perf_counter() - t_full

    dev_cut, _ = sv.resolve_dev_scored_cutoff(spec, bundle, oos_start=verify_core.FINAL_OOS_START)
    dev_b = bundle.truncate_as_of(dev_cut)
    bt = eng.run_strategy_backtest(spec, dev_b)
    mats = sv._build_market_matrices(spec, dev_b, bt)
    end_i = len(bt.days) - 1
    w_rows, e_rows, w_pre, e_pre, g_id_pre = sv._applied_window_weights(mats, 2, end_i)
    rid_sl = mats.rid[2 : end_i + 1]
    y_sl = mats.y_mat[2 : end_i + 1]
    rcc_sl = mats.r_cc[2 : end_i + 1]
    c_sl = mats.c_on[2 : end_i + 1]
    r_b_ref = rep.dev_benchmark.r_a_bench_b

    t1 = time.perf_counter()
    for s in range(300, 400):
        r_null = sv.eval_stage_a_kernel(
            w_rows[s:] + w_rows[:s],
            e_rows[s:] + e_rows[:s],
            fill_convention="next_open",
            cash_yield="US3M",
            rid_slice=rid_sl,
            y_slice=y_sl,
            rcc_slice=rcc_sl,
            c_on_slice=c_sl,
            w_pre=w_pre,
            e_pre=e_pre,
            g_id_pre=g_id_pre,
        )
        assert r_null is not None
        d_null = [r_null[i] - r_b_ref[i] for i in range(len(r_null))]
        sv._fast_hac_sharpe_ann(d_null)
    elapsed_100 = time.perf_counter() - t1
    extrapolated_5000 = elapsed_100 * 50.0
    worst_case_total = elapsed_explore + elapsed_promote_extra + extrapolated_5000
    assert worst_case_total < 300.0, (
        f"N=50, T=10k worst-case promote_check {elapsed_explore:.1f}s + "
        f"{elapsed_promote_extra:.1f}s + {extrapolated_5000:.1f}s = {worst_case_total:.1f}s >= 300s"
    )
