"""Comprehensive tests for TradingBoard v7.0 Phase 1 pure domain modules:
- `app.domain.portfolio_combiner` (Multi-strategy Equal-Weight / Inv-Vol / ERC combiner)
- `app.domain.radar_synthesis` (Deterministic Chinese Daily Posture Synthesis Engine)

Covers:
1. AST domain purity (`test_v4_domain_purity.check_v4_numerical_domain_ast`), zero `scipy`/`pandas`
   in `portfolio_combiner.py`, stdlib-only purity in `radar_synthesis.py`, and `BARE_IF_LIMIT = 0`.
2. Mandatory Point-in-Time Truncation tests proving bit-exact weights & returns on `[:T]` vs
   `[:T+100]` (with 10x future crash shock!) across all weighting modes, rebalance frequencies,
   and warm-up / boundary / post-warmup cutoffs.
3. Mathematical invariants for `equal_weight`, `inverse_vol`, `erc` (`sum(w) == 1.0`, ERC marginal
   risk contributions equalized `< 1e-4`, diversification ratio `>= 1.0`, strict MaxDD reduction
   on negatively correlated pairs), target-weight merging, and JSON safety.
4. All 4 `radar_synthesis` posture regimes, Risk vs Bottom-Fishing vs Mixed warning banners,
   zero `FORBIDDEN_PROMPT_WORDS` (including adversarial sanitization), and graceful degradation
   when `combined_exposure_pct is None` or `macro_catalysts == []`.
"""

from __future__ import annotations

import ast
import json
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from app.domain import portfolio_combiner as pc
from app.domain import radar_synthesis as rs
from app.domain import series_core as ev_domain
from tests.test_v4_domain_purity import check_v4_numerical_domain_ast

DOMAIN_DIR = Path(__file__).resolve().parents[1] / "app" / "domain"


# ---------------------------------------------------------------------------
# Synthetic Deterministic Fixtures (Explicit Local PCG64 Generators Only)
# ---------------------------------------------------------------------------


def _make_trading_dates(n_days: int, start: date = date(2020, 1, 2)) -> list[str]:
    """Generate `n_days` deterministic weekday ISO dates (Mon-Fri)."""
    out: list[str] = []
    cur = start
    while len(out) < n_days:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _make_correlated_strategies(
    *,
    n_days: int = 340,
    vols_ann: tuple[float, ...] = (0.10, 0.20, 0.30),
    corr_matrix: list[list[float]] | None = None,
    drifts_ann: tuple[float, ...] | None = None,
    seed: int = 20260701,
) -> list[pc.StrategySeriesInput]:
    """Generate deterministic multi-strategy return/exposure inputs from a target covariance."""
    k = len(vols_ann)
    rng = np.random.Generator(np.random.PCG64(seed))
    if corr_matrix is None:
        corr = np.eye(k, dtype=np.float64)
    else:
        corr = np.asarray(corr_matrix, dtype=np.float64)
    daily_vols = np.asarray(vols_ann, dtype=np.float64) / math.sqrt(252.0)
    cov_d = np.outer(daily_vols, daily_vols) * corr
    chol = np.linalg.cholesky(cov_d)

    mu_ann = drifts_ann if drifts_ann is not None else tuple(0.08 for _ in range(k))
    mu_d = np.asarray(mu_ann, dtype=np.float64) / 252.0

    z = rng.standard_normal((n_days, k))
    rets = np.clip(z @ chol.T + mu_d[np.newaxis, :], -0.25, 0.25)
    dates = _make_trading_dates(n_days)

    out: list[pc.StrategySeriesInput] = []
    for i in range(k):
        exp_val = 0.5 + 0.1 * i
        out.append(
            pc.StrategySeriesInput(
                strategy_id=100 + i,
                key=f"strat_{i + 1}",
                name=f"Strategy {i + 1}",
                dates=dates,
                daily_returns=[float(v) for v in rets[:, i].tolist()],
                daily_exposures=[min(1.0, exp_val)] * n_days,
                target_weights={f"ETF{i + 1}": round(min(0.8, 0.4 + 0.1 * i), 4)},
                target_exposure=round(min(0.8, 0.4 + 0.1 * i), 4),
            )
        )
    return out


# ---------------------------------------------------------------------------
# 1. Domain Purity & Style Gate Verification
# ---------------------------------------------------------------------------


def test_v7_domain_modules_pass_ast_purity_and_zero_scipy_rules() -> None:
    """Both new domain modules must pass v4 AST purity, BARE_IF_LIMIT=0, and zero-scipy rules."""
    combiner_path = DOMAIN_DIR / "portfolio_combiner.py"
    synth_path = DOMAIN_DIR / "radar_synthesis.py"
    assert combiner_path.exists()
    assert synth_path.exists()

    combiner_src = combiner_path.read_text(encoding="utf-8")
    synth_src = synth_path.read_text(encoding="utf-8")

    assert check_v4_numerical_domain_ast(combiner_src, "portfolio_combiner.py") == []
    assert check_v4_numerical_domain_ast(synth_src, "radar_synthesis.py") == []

    # Verify ZERO scipy and ZERO pandas imports in portfolio_combiner.py.
    comb_tree = ast.parse(combiner_src, filename="portfolio_combiner.py")
    for node in ast.walk(comb_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in {"scipy", "pandas"}, (
                    f"Forbidden import in combiner: {alias.name}"
                )
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            assert root not in {"scipy", "pandas"}, f"Forbidden import in combiner: {node.module}"

    # Verify ZERO third-party numerical imports in radar_synthesis.py (pure stdlib + app.domain).
    synth_tree = ast.parse(synth_src, filename="radar_synthesis.py")
    for node in ast.walk(synth_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in {"numpy", "scipy", "pandas"}, (
                    f"radar_synthesis must stay pure stdlib, got {alias.name}"
                )
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            assert root not in {"numpy", "scipy", "pandas"}, (
                f"radar_synthesis must stay pure stdlib, got {node.module}"
            )


# ---------------------------------------------------------------------------
# 2. Mandatory Point-in-Time Truncation Tests (Zero Future Leakage)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("weighting", ["equal_weight", "inverse_vol", "erc"])
@pytest.mark.parametrize("rebalance", ["monthly", "weekly", "daily"])
@pytest.mark.parametrize("cutoff_t", [60, 126, 220])
def test_combine_strategies_point_in_time_truncation_bit_exact(
    weighting: pc.WeightingMethod,
    rebalance: pc.RebalanceFreq,
    cutoff_t: int,
) -> None:
    """Prefix `[:T]` must yield BIT-EXACT weights, returns, equity & drawdowns vs `[:T+100]`
    even when `[T:T+100]` contains an extreme 10x regime shock!
    """
    full_len = cutoff_t + 100
    base = _make_correlated_strategies(
        n_days=full_len,
        vols_ann=(0.08, 0.18, 0.28),
        corr_matrix=[
            [1.0, 0.25, -0.35],
            [0.25, 1.0, 0.15],
            [-0.35, 0.15, 1.0],
        ],
        seed=90125,
    )

    # Inject an extreme future shock strictly at indices >= cutoff_t.
    shocked_full: list[pc.StrategySeriesInput] = []
    for idx, s in enumerate(base):
        rets_mut = list(s.daily_returns)
        exps_mut = list(s.daily_exposures)
        for t in range(cutoff_t, full_len):
            shock = -0.18 if (t + idx) % 2 == 0 else 0.16
            rets_mut[t] = shock
            exps_mut[t] = 0.05 if idx == 0 else 0.95
        shocked_full.append(
            pc.StrategySeriesInput(
                strategy_id=s.strategy_id,
                key=s.key,
                name=s.name,
                dates=s.dates,
                daily_returns=rets_mut,
                daily_exposures=exps_mut,
                target_weights=s.target_weights,
                target_exposure=s.target_exposure,
            )
        )

    prefix_inputs = [
        pc.StrategySeriesInput(
            strategy_id=s.strategy_id,
            key=s.key,
            name=s.name,
            dates=s.dates[:cutoff_t],
            daily_returns=s.daily_returns[:cutoff_t],
            daily_exposures=s.daily_exposures[:cutoff_t],
            target_weights=s.target_weights,
            target_exposure=s.target_exposure,
        )
        for s in base
    ]

    res_prefix = pc.combine_strategies(
        prefix_inputs,
        weighting=weighting,
        rebalance=rebalance,
        cov_window=126,
    )
    res_full = pc.combine_strategies(
        shocked_full,
        weighting=weighting,
        rebalance=rebalance,
        cov_window=126,
    )

    assert res_prefix.dates == res_full.dates[:cutoff_t]
    assert res_prefix.weights_history == res_full.weights_history[:cutoff_t]
    assert res_prefix.combined_returns == res_full.combined_returns[:cutoff_t]
    assert res_prefix.combined_equity == res_full.combined_equity[:cutoff_t]
    assert res_prefix.combined_drawdown_pct == res_full.combined_drawdown_pct[:cutoff_t]
    assert res_prefix.combined_exposures == res_full.combined_exposures[:cutoff_t]

    # Verify exact causal return formula: ret_comb[t] == sum_i w_applied[t][i] * ret[i][t].
    for t in range(cutoff_t):
        expected_r = sum(
            res_prefix.weights_history[t][i] * prefix_inputs[i].daily_returns[t]
            for i in range(len(prefix_inputs))
        )
        assert res_prefix.combined_returns[t] == pytest.approx(expected_r, rel=0.0, abs=1e-15)

    # On daily rebalance, `prefix.latest_weights` (<= T-1) must match `full.weights_history[T]`.
    if rebalance == "daily":
        for i, s in enumerate(prefix_inputs):
            assert res_prefix.latest_weights[s.key] == res_full.weights_history[cutoff_t][i]


# ---------------------------------------------------------------------------
# 3. Equal-Weight, Inverse-Vol, ERC & Diversification Invariants
# ---------------------------------------------------------------------------


def test_default_weighting_is_equal_weight_and_weights_sum_to_one() -> None:
    """Default `weighting` must be `'equal_weight'`, with exact 1/K weights summing to 1.0."""
    for k in (2, 3, 4, 5):
        strats = _make_correlated_strategies(
            n_days=280,
            vols_ann=tuple(0.10 + 0.04 * i for i in range(k)),
            seed=1000 + k,
        )
        res = pc.combine_strategies(strats)
        assert res.weighting == "equal_weight"
        assert res.rebalance == "monthly"
        assert res.cov_window == 126
        assert len(res.latest_weights) == k
        assert sum(res.latest_weights.values()) == pytest.approx(1.0, abs=1e-12)
        for key, w in res.latest_weights.items():
            assert w == pytest.approx(1.0 / k, abs=1e-12), f"Unexpected weight for {key}: {w}"
        assert sum(res.risk_contributions_pct.values()) == pytest.approx(100.0, abs=1e-9)
        for row in res.weights_history:
            assert sum(row) == pytest.approx(1.0, abs=1e-12)


def test_inverse_vol_allocates_strictly_higher_weight_to_lower_vol_strategy() -> None:
    """Inverse-vol weights must follow `1 / sqrt(Sigma_ii)` and favor lower volatility."""
    strats = _make_correlated_strategies(
        n_days=300,
        vols_ann=(0.06, 0.18, 0.36),
        seed=20260702,
    )
    res = pc.combine_strategies(strats, weighting="inverse_vol", rebalance="monthly")
    w1 = res.latest_weights["strat_1"]
    w2 = res.latest_weights["strat_2"]
    w3 = res.latest_weights["strat_3"]
    assert sum(res.latest_weights.values()) == pytest.approx(1.0, abs=1e-12)
    assert w1 > w2 > w3 > 0.0
    # Roughly 6:2:1 proportion (with Ledoit-Wolf shrinkage pulling slightly toward equal).
    assert w1 > 0.45
    assert w3 < 0.20


@pytest.mark.parametrize(
    ("cov_mat",),
    [
        # 2x2 negatively correlated, unequal vols
        ([[0.04, -0.024], [-0.024, 0.09]],),
        # 3x3 mixed correlations & wide vol dispersion
        (
            [
                [0.01, 0.008, -0.006],
                [0.008, 0.04, 0.015],
                [-0.006, 0.015, 0.16],
            ],
        ),
        # 5x5 strongly correlated block + hedge asset
        (
            [
                [0.040, 0.034, 0.032, 0.010, -0.012],
                [0.034, 0.045, 0.035, 0.012, -0.010],
                [0.032, 0.035, 0.050, 0.015, -0.008],
                [0.010, 0.012, 0.015, 0.025, 0.002],
                [-0.012, -0.010, -0.008, 0.002, 0.030],
            ],
        ),
    ],
)
def test_solve_erc_weights_equalizes_risk_contributions_tightly(
    cov_mat: list[list[float]],
) -> None:
    """Pure-NumPy CCD ERC solver must equalize marginal risk contributions well below 1e-4."""
    sigma = np.asarray(cov_mat, dtype=np.float64)
    k = sigma.shape[0]
    w = pc.solve_erc_weights(sigma)
    assert w.shape == (k,)
    assert float(np.sum(w)) == pytest.approx(1.0, abs=1e-12)
    assert bool(np.all(w > 0.0))

    rc = pc.compute_risk_contributions(w, sigma)
    assert float(np.sum(rc)) == pytest.approx(1.0, abs=1e-12)
    max_dev = float(np.max(np.abs(rc - 1.0 / k)))
    assert max_dev < 1e-8, f"ERC risk contributions not equalized: {rc} (max_dev={max_dev})"


def test_combine_strategies_erc_equalizes_risk_contributions_end_to_end() -> None:
    """End-to-end `weighting='erc'` must equalize `risk_contributions_pct` within `< 1e-4`."""
    strats = _make_correlated_strategies(
        n_days=320,
        vols_ann=(0.08, 0.16, 0.30, 0.22),
        corr_matrix=[
            [1.0, 0.65, 0.55, -0.30],
            [0.65, 1.0, 0.70, -0.20],
            [0.55, 0.70, 1.0, -0.15],
            [-0.30, -0.20, -0.15, 1.0],
        ],
        seed=20260703,
    )
    res = pc.combine_strategies(strats, weighting="erc", rebalance="monthly", cov_window=126)
    assert sum(res.latest_weights.values()) == pytest.approx(1.0, abs=1e-12)
    assert all(w > 0.0 for w in res.latest_weights.values())

    target_rc_pct = 100.0 / len(strats)
    for key, rc_pct in res.risk_contributions_pct.items():
        assert abs(rc_pct - target_rc_pct) < 1e-4, (
            f"Strategy {key} risk contribution {rc_pct:.6f}% deviated from {target_rc_pct:.4f}%"
        )

    # Check JSON serialization has zero NaN/Inf.
    serialized = json.dumps(res.to_dict(), allow_nan=False)
    assert '"weighting": "erc"' in serialized


def test_negatively_correlated_pair_improves_max_dd_and_diversification() -> None:
    """Combining a negatively correlated pair must strictly reduce MaxDD vs best single strategy
    and yield diversification_ratio > 1.0, n_eff > 1.0, and improved HAC Sharpe.
    """
    n_days = 400
    dates = _make_trading_dates(n_days)
    rng = np.random.Generator(np.random.PCG64(77777))

    # Construct two positive-drift strategies with genuine negative correlation (~ -0.55)
    # and independent idiosyncratic noise so both DR > 1.2 and Meucci n_eff > 1.3 hold.
    noise_a = rng.normal(0.0, 0.008, size=n_days)
    noise_idio = rng.normal(0.0, 0.0065, size=n_days)
    r_a = np.full(n_days, 0.0007, dtype=np.float64) + noise_a
    r_b = np.full(n_days, 0.0007, dtype=np.float64) - 0.55 * noise_a + noise_idio

    # Episode 1: Strategy A suffers deep drawdown while Strategy B gains steadily.
    r_a[80:110] = -0.009
    r_b[80:110] = 0.006
    # Episode 2: Strategy B suffers deep drawdown while Strategy A gains steadily.
    r_a[220:250] = 0.006
    r_b[220:250] = -0.009

    strats = [
        pc.StrategySeriesInput(
            strategy_id=1,
            key="trend_equity",
            name="Equity Trend",
            dates=dates,
            daily_returns=r_a.tolist(),
            daily_exposures=[0.8] * n_days,
            target_weights={"SPY": 0.6, "GLD": 0.2},
            target_exposure=0.8,
        ),
        pc.StrategySeriesInput(
            strategy_id=2,
            key="rates_hedge",
            name="Rates Hedge",
            dates=dates,
            daily_returns=r_b.tolist(),
            daily_exposures=[0.7] * n_days,
            target_weights={"SPY": 0.2, "TLT": 0.5},
            target_exposure=0.7,
        ),
    ]

    for mode in ("equal_weight", "inverse_vol", "erc"):
        res = pc.combine_strategies(strats, weighting=mode, rebalance="monthly", cov_window=126)
        best_single_dd = min(m.max_dd_pct for m in res.individual_metrics.values())
        assert res.combined_metrics.max_dd_pct < best_single_dd
        assert res.delta_vs_best_single_dd_pp < 0.0
        assert res.delta_vs_best_single_dd_pp == pytest.approx(
            res.combined_metrics.max_dd_pct - best_single_dd, abs=1e-12
        )

        # HAC Sharpe should be defined (n_days >= 252) and strictly exceed avg single Sharpe.
        assert res.combined_metrics.hac_sharpe is not None
        assert res.delta_vs_avg_sharpe is not None
        assert res.delta_vs_avg_sharpe > 0.0

        # Diversification diagnostics: on a symmetric negatively correlated 2-asset pair,
        # w ~ [0.5, 0.5] aligns closely with the (1, 1) principal portfolio so Meucci
        # portfolio_n_eff stays in [1, 2], while diversification_ratio and spectral n_eff_pr
        # clearly exceed 1.0.
        assert res.diversification.diversification_ratio is not None
        assert res.diversification.diversification_ratio > 1.3
        assert res.diversification.n_eff is not None
        assert 1.0 <= res.diversification.n_eff <= 2.0 + 1e-9
        assert res.diversification.n_eff_ratio is not None
        assert 0.5 - 1e-9 <= res.diversification.n_eff_ratio <= 1.0 + 1e-9
        assert res.diversification.n_eff_pr is not None
        assert res.diversification.n_eff_pr > 1.4

        # Correlation matrices: raw Pearson and Ledoit-Wolf shrunk both show negative correlation.
        assert res.correlation_matrix.lw_shrunk is not None
        assert res.correlation_matrix.lw_shrunk[0][1] < 0.0
        raw_corr = res.correlation_matrix.raw_pearson[0][1]
        assert raw_corr is not None and raw_corr < -0.5

    # Verify exact merged target exposure, symbol weights, and cash weight under equal_weight.
    res_ew = pc.combine_strategies(strats, weighting="equal_weight")
    assert res_ew.combined_target_exposure == pytest.approx(0.75, abs=1e-12)
    assert res_ew.combined_symbol_weights["SPY"] == pytest.approx(0.40, abs=1e-12)
    assert res_ew.combined_symbol_weights["TLT"] == pytest.approx(0.25, abs=1e-12)
    assert res_ew.combined_symbol_weights["GLD"] == pytest.approx(0.10, abs=1e-12)
    assert res_ew.cash_weight == pytest.approx(0.25, abs=1e-12)
    assert sum(res_ew.combined_symbol_weights.values()) + res_ew.cash_weight == pytest.approx(
        1.0, abs=1e-12
    )


def test_uncorrelated_strategies_and_rebalance_cadence_drift() -> None:
    """Uncorrelated 3-strategy pool yields DR > 1.3 & n_eff > 2.2; cadences differ cleanly."""
    strats = _make_correlated_strategies(
        n_days=280,
        vols_ann=(0.15, 0.15, 0.15),
        corr_matrix=[
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
        ],
        drifts_ann=(0.25, -0.05, 0.10),
        seed=54321,
    )
    res_m = pc.combine_strategies(strats, weighting="equal_weight", rebalance="monthly")
    res_w = pc.combine_strategies(strats, weighting="equal_weight", rebalance="weekly")
    res_d = pc.combine_strategies(strats, weighting="equal_weight", rebalance="daily")

    assert res_m.diversification.diversification_ratio is not None
    assert res_m.diversification.diversification_ratio > 1.3
    assert res_m.diversification.n_eff is not None
    assert res_m.diversification.n_eff > 2.2
    assert res_m.diversification.n_eff_ratio is not None
    assert res_m.diversification.n_eff_ratio > 0.7

    # Daily equal-weight resets every day; weekly/monthly drift between rebalance dates.
    for row in res_d.weights_history:
        assert all(w == pytest.approx(1.0 / 3.0, abs=1e-12) for w in row)
    assert res_m.weights_history != res_d.weights_history
    assert res_w.weights_history != res_m.weights_history


def test_combiner_date_alignment_short_overlap_and_validation_errors() -> None:
    """Verify date intersection, defensive-asset cash accounting, short overlap, and bad inputs."""
    dates_a = _make_trading_dates(30, start=date(2024, 1, 2))
    dates_b = dates_a[15:] + _make_trading_dates(10, start=date(2024, 3, 1))
    # Overlap is 15 sessions (< 20, so LW cov gracefully degrades to None / equal weight).
    s_a = pc.StrategySeriesInput(
        strategy_id=11,
        key="alpha_short",
        name="Alpha Short",
        dates=dates_a,
        daily_returns=[0.002 if i % 2 == 0 else -0.001 for i in range(len(dates_a))],
        daily_exposures=[0.6] * len(dates_a),
        target_weights={"SPY": 0.6, "CASH": 0.4},
        target_exposure=0.6,
    )
    s_b = pc.StrategySeriesInput(
        strategy_id=12,
        key="defensive_ief",
        name="Defensive Bond",
        dates=dates_b,
        daily_returns=[0.001 if i % 3 == 0 else -0.0005 for i in range(len(dates_b))],
        daily_exposures=[0.0] * len(dates_b),
        target_weights={"IEF": 1.0},
        target_exposure=0.0,
    )

    res = pc.combine_strategies([s_a, s_b], weighting="erc", rebalance="weekly")
    assert res.n_common_sessions == 15
    assert res.common_start == dates_a[15]
    assert res.common_end == dates_a[-1]
    assert res.combined_metrics.hac_sharpe is None  # < 252 sessions -> fail-closed None
    assert res.delta_vs_avg_sharpe is None
    assert res.correlation_matrix.lw_shrunk is None  # < 20 sessions -> fail-closed None
    assert res.latest_weights == {
        "alpha_short": pytest.approx(0.5),
        "defensive_ief": pytest.approx(0.5),
    }
    assert res.combined_target_exposure == pytest.approx(0.30, abs=1e-12)
    assert res.combined_symbol_weights == {
        "IEF": pytest.approx(0.50, abs=1e-12),
        "SPY": pytest.approx(0.30, abs=1e-12),
    }
    assert res.cash_weight == pytest.approx(0.20, abs=1e-12)
    json.dumps(res.to_dict(), allow_nan=False)

    # Validation error checks.
    with pytest.raises(ValueError, match="2 <= K <= 5"):
        pc.combine_strategies([s_a])
    with pytest.raises(ValueError, match="2 <= K <= 5"):
        pc.combine_strategies(_make_correlated_strategies(n_days=40, vols_ann=(0.1,) * 6))
    with pytest.raises(ValueError, match="Duplicate strategy_id"):
        pc.combine_strategies([s_a, s_a])
    with pytest.raises(ValueError, match="Unsupported weighting"):
        pc.combine_strategies([s_a, s_b], weighting="risk_parity")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="cov_window"):
        pc.combine_strategies([s_a, s_b], cov_window=10)


# ---------------------------------------------------------------------------
# 4. Radar Synthesis Engine Tests (All 4 Regimes, Banners, Zero Forbidden Words)
# ---------------------------------------------------------------------------


def _assert_zero_forbidden_words(result: rs.RadarSynthesisResult) -> None:
    """Assert every user-visible string in `RadarSynthesisResult` has zero forbidden words."""
    texts = [result.posture_label, result.headline, *result.drivers]
    if result.warning_banner is not None:
        texts.append(result.warning_banner.title)
        texts.append(result.warning_banner.detail)
    for text in texts:
        lowered = text.lower()
        for word in ev_domain.FORBIDDEN_PROMPT_WORDS:
            assert word.lower() not in lowered, (
                f"Forbidden prompt word {word!r} leaked into radar synthesis text: {text!r}"
            )


def test_radar_synthesis_all_four_posture_regimes() -> None:
    """Verify deterministic transitions across offensive, balanced, cautious, and defensive."""
    # 1. Offensive (`环境偏顺风`): all 4 pillars normal, ample funding, high exposure, no warnings.
    res_off = rs.synthesize_radar_posture(
        macro_pillars=rs.MacroPillarsInput(
            trend="normal",
            vol="normal",
            credit="normal",
            rates="normal",
            regime_label="四支柱平稳",
            funding_state="ample",
        ),
        combined_exposure_pct=82.5,
        prev_exposure_pct=78.0,
        macro_catalysts=[
            rs.MacroCatalystInput(
                title="美国核心通胀回落符合预期",
                summary="PCE 增速温和放缓，利率预期趋稳。",
                scope="macro",
                sentiment=1,
                importance=2,
            )
        ],
        watchlist_alert_count=1,
    )
    assert res_off.posture_code == "offensive"
    assert res_off.posture_label == "环境偏顺风"
    assert res_off.warning_banner is None
    assert 2 <= len(res_off.drivers) <= 4
    assert any("近 72h 宏观催化" in d for d in res_off.drivers)
    assert not any("近 48h" in d for d in res_off.drivers)
    assert res_off.exposure_delta_pp == pytest.approx(4.5)
    _assert_zero_forbidden_words(res_off)

    # 2. Balanced (`常态均衡`): 1 pillar in alert, no risk warning, moderate exposure.
    res_bal = rs.synthesize_radar_posture(
        macro_pillars=rs.MacroPillarsInput.from_pillar_map(
            {
                "trend_breadth": "normal",
                "vol_tail": "alert",
                "credit_funding": "normal",
                "rates_carry": "normal",
            },
            regime_label="局部警戒（尾部波动）",
            funding_state="ample",
        ),
        combined_exposure_pct=60.0,
        prev_exposure_pct=60.0,
    )
    assert res_bal.posture_code == "balanced"
    assert res_bal.posture_label == "常态均衡"
    assert res_bal.warning_banner is None
    assert 2 <= len(res_bal.drivers) <= 4
    _assert_zero_forbidden_words(res_bal)

    # 3. Cautious (`谨慎防御`): 1 pillar high + 1 risk warning event.
    risk_ev = rs.WarningEventInput(
        key="vix_term_inversion",
        name="VIX 期限结构倒挂",
        kind="risk_warning",
        target_symbol="SPX",
        horizon_21d_median_return_pct=-2.4,
        horizon_21d_median_drawdown_pct=-6.8,
        horizon_63d_median_return_pct=-3.1,
        horizon_63d_median_drawdown_pct=-11.2,
    )
    res_caut = rs.synthesize_radar_posture(
        macro_pillars=rs.MacroPillarsInput(
            trend="normal",
            vol="high",
            credit="normal",
            rates="normal",
            regime_label="尾部波动抬升",
            funding_state="ample",
        ),
        warning_events=[risk_ev],
        combined_exposure_pct=45.0,
        prev_exposure_pct=70.0,
    )
    assert res_caut.posture_code == "cautious"
    assert res_caut.posture_label == "谨慎防御"
    assert res_caut.warning_banner is not None
    assert res_caut.warning_banner.kind == "risk_warning"
    assert "vix_term_inversion" in res_caut.warning_banner.event_keys
    assert "21D" in res_caut.warning_banner.detail
    assert "63D" in res_caut.warning_banner.detail
    assert 2 <= len(res_caut.drivers) <= 4
    _assert_zero_forbidden_words(res_caut)

    # 4. Defensive (`高压防守区间`): credit high + funding stressed + trend high.
    res_def = rs.synthesize_radar_posture(
        macro_pillars=rs.MacroPillarsInput(
            trend="high",
            vol="high",
            credit="high",
            rates="alert",
            regime_label="多支柱同步承压",
            funding_state="stressed",
        ),
        warning_events=[risk_ev],
        combined_exposure_pct=15.0,
        prev_exposure_pct=45.0,
        watchlist_alert_count=4,
    )
    assert res_def.posture_code == "defensive"
    assert res_def.posture_label == "高压防守区间"
    assert res_def.warning_banner is not None
    assert res_def.warning_banner.kind == "risk_warning"
    assert 2 <= len(res_def.drivers) <= 4
    _assert_zero_forbidden_words(res_def)
    json.dumps(res_def.to_dict(), allow_nan=False)


def test_radar_synthesis_bottom_fishing_mixed_banners_and_driver_cap() -> None:
    """Verify bottom_fishing banner, mixed banner, and 4-driver cap when all 5 signals fire."""
    bottom_ev = rs.WarningEventInput(
        key="breadth_capitulation",
        name="广度极端冰点",
        kind="bottom_fishing",
        target_symbol="SPX",
        horizon_21d_median_return_pct=4.2,
        horizon_21d_median_drawdown_pct=-3.5,
        horizon_63d_median_return_pct=9.8,
        horizon_63d_median_drawdown_pct=-4.1,
    )
    risk_ev = rs.WarningEventInput(
        key="hy_oas_widening",
        name="高收益利差急扩",
        kind="risk_warning",
        target_symbol="SPX",
        horizon_63d_median_drawdown_pct=-12.5,
    )
    neutral_ev = rs.WarningEventInput(
        key="curve_steepening",
        name="收益率曲线走陡",
        kind="neutral",
    )

    # Bottom-fishing only banner during market stress.
    res_bf = rs.synthesize_radar_posture(
        macro_pillars=rs.MacroPillarsInput(
            trend="high",
            vol="high",
            credit="normal",
            rates="normal",
            funding_state="ample",
        ),
        warning_events=[bottom_ev, neutral_ev],
        combined_exposure_pct=35.0,
    )
    assert res_bf.posture_code == "defensive"
    assert res_bf.warning_banner is not None
    assert res_bf.warning_banner.kind == "bottom_fishing"
    assert res_bf.warning_banner.event_keys == ("breadth_capitulation",)
    assert "+9.8%" in res_bf.warning_banner.detail
    _assert_zero_forbidden_words(res_bf)

    # Mixed risk + bottom-fishing + catalysts + watchlist + exposure (all 5 active!).
    res_mix = rs.synthesize_radar_posture(
        macro_pillars=rs.MacroPillarsInput(
            trend="high",
            vol="alert",
            credit="alert",
            rates="normal",
            funding_state="tightening",
        ),
        warning_events=[risk_ev, bottom_ev],
        combined_exposure_pct=40.0,
        prev_exposure_pct=65.0,
        macro_catalysts=[
            rs.MacroCatalystInput(
                title="美联储纪要偏鹰派引发长端利率波动",
                summary="利率路径不确定性上升。",
                scope="macro",
                sentiment=-1,
                importance=3,
            ),
            rs.MacroCatalystInput(
                title="个股财报超预期（应被 scope 过滤）",
                summary="不应计入宏观催化。",
                scope="ticker",
                sentiment=1,
                importance=3,
            ),
        ],
        watchlist_alert_count=3,
    )
    assert res_mix.warning_banner is not None
    assert res_mix.warning_banner.kind == "mixed"
    assert res_mix.warning_banner.count == 2
    assert res_mix.macro_catalyst_count == 1
    assert 2 <= len(res_mix.drivers) <= 4
    assert any("观察池触发 3 项" in d for d in res_mix.drivers)
    assert any("近 72h 宏观催化" in d for d in res_mix.drivers)
    assert not any("近 48h" in d for d in res_mix.drivers)
    _assert_zero_forbidden_words(res_mix)


def test_radar_synthesis_degradation_and_adversarial_forbidden_word_sanitization() -> None:
    """Verify clean degradation with None exposure / empty catalysts / unknown pillars,
    and guarantee forbidden trade directives in untrusted inputs are neutralized.
    """
    # Zero promoted strategies, empty catalysts, all pillars unknown -> safe balanced fallback.
    res_empty = rs.synthesize_radar_posture(
        macro_pillars=rs.MacroPillarsInput(),
        warning_events=[],
        combined_exposure_pct=None,
        prev_exposure_pct=None,
        macro_catalysts=[],
        watchlist_alert_count=0,
    )
    assert res_empty.posture_code == "balanced"
    assert res_empty.posture_label == "常态均衡"
    assert res_empty.warning_banner is None
    assert res_empty.combined_exposure_pct is None
    assert res_empty.exposure_delta_pp is None
    assert 2 <= len(res_empty.drivers) <= 4
    _assert_zero_forbidden_words(res_empty)

    # Zero promoted strategies with clean calm macro -> still yields offensive cleanly!
    res_no_strat_calm = rs.synthesize_radar_posture(
        macro_pillars=rs.MacroPillarsInput(
            trend="normal",
            vol="normal",
            credit="normal",
            rates="normal",
            funding_state="ample",
        ),
        combined_exposure_pct=None,
        macro_catalysts=[],
    )
    assert res_no_strat_calm.posture_code == "offensive"
    assert 2 <= len(res_no_strat_calm.drivers) <= 4
    _assert_zero_forbidden_words(res_no_strat_calm)

    # Adversarial untrusted news & event names containing EVERY forbidden directive word.
    adv_res = rs.synthesize_radar_posture(
        macro_pillars=rs.MacroPillarsInput(
            trend="alert",
            vol="normal",
            credit="normal",
            rates="normal",
            regime_label="局部承压，切勿all-in买入或清仓卖出",
            funding_state="ample",
        ),
        warning_events=[
            rs.WarningEventInput(
                key="all-in",
                name="抄底买加仓做多信号",
                kind="bottom_fishing",
                horizon_63d_median_return_pct=5.5,
            )
        ],
        macro_catalysts=[
            rs.MacroCatalystInput(
                title="机构高呼立刻买入做多或减仓做空 ALL-IN 科技股",
                summary="测试禁用交易指令词过滤。",
                scope="macro",
                sentiment=1,
                importance=3,
            )
        ],
    )
    _assert_zero_forbidden_words(adv_res)
    assert adv_res.warning_banner is not None
    json.dumps(adv_res.to_dict(), allow_nan=False)
