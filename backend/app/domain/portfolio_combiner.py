"""Pure zero-I/O multi-strategy portfolio combiner (`portfolio-combiner-v1.0`).

Strictly pure numerical domain layer:
- Imports ONLY non-I/O stdlib, `numpy`, and sibling `app.domain.*` (`quant_math`,
  `strategy_validation`). Zero `scipy`, zero `pandas`, zero I/O, zero SQLite,
  zero FastAPI/Pydantic, zero LLM, zero global RNG, `BARE_IF_LIMIT = 0`.
- Strict anti-lookahead causality:
  - At every decision date `t`, target weights `w_t` are computed strictly from aligned
    returns `<= t` (rolling Ledoit-Wolf shrinkage covariance over `cov_window` sessions,
    with expanding Ledoit-Wolf warm-up once `t + 1 >= 20`, and equal-weight fallback when
    fewer than 20 observations exist).
  - Weights `w_t` decided at the close of `t` are applied strictly to session `t + 1`:
    `ret_comb[t + 1] = sum_i w_t[i] * ret[i][t + 1]`.
  - Between rebalance dates (`monthly` / `weekly`), weights drift causally with realized
    returns `w_drifted[i] = w_applied[i] * (1 + r_i) / (1 + r_p)`. Rebalance dates depend
    strictly on `dates[t]` vs `dates[t - 1]` (never peeking at `dates[t + 1]`).
- Equal Risk Contribution (ERC) is solved via pure-NumPy Spinu (2013) cyclical coordinate
  descent with numerically stable rationalized quadratic roots (zero `scipy`).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

import numpy as np

from app.domain import quant_math as qm
from app.domain import strategy_validation as sv

COMBINER_VERSION = "portfolio-combiner-v1.0"
MIN_STRATEGIES = 2
MAX_STRATEGIES = 5
DEFAULT_COV_WINDOW = 126
MIN_COV_WINDOW = 20
MIN_EXPANDING_COV_OBS = 20
MIN_OVERLAP_SESSIONS = 2
TRADING_DAYS_PER_YEAR = 252.0
SQRT_252 = math.sqrt(TRADING_DAYS_PER_YEAR)

WeightingMethod = Literal["equal_weight", "inverse_vol", "erc"]
RebalanceFreq = Literal["monthly", "weekly", "daily"]

VALID_WEIGHTING_METHODS: frozenset[str] = frozenset({"equal_weight", "inverse_vol", "erc"})
VALID_REBALANCE_FREQS: frozenset[str] = frozenset({"monthly", "weekly", "daily"})


# ---------------------------------------------------------------------------
# Input / Output Frozen Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StrategySeriesInput:
    """Single strategy Stage-B net return, exposure, and optional live target allocation input."""

    strategy_id: int
    key: str
    name: str
    dates: Sequence[str]
    daily_returns: Sequence[float]
    daily_exposures: Sequence[float]
    target_weights: Mapping[str, float] | None = None
    target_exposure: float | None = None


@dataclass(frozen=True)
class StrategyIdentity:
    """Canonical strategy identifier tuple preserved in combiner outputs."""

    strategy_id: int
    key: str
    name: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "key": self.key,
            "name": self.name,
        }


@dataclass(frozen=True)
class PortfolioMetrics:
    """Summary risk/return statistics over the aligned overlapping window."""

    cagr_pct: float | None
    ann_vol_pct: float | None
    hac_sharpe: float | None
    max_dd_pct: float
    tuw_max_sessions: int
    avg_exposure_pct: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "cagr_pct": self.cagr_pct,
            "ann_vol_pct": self.ann_vol_pct,
            "hac_sharpe": self.hac_sharpe,
            "max_dd_pct": self.max_dd_pct,
            "tuw_max_sessions": self.tuw_max_sessions,
            "avg_exposure_pct": self.avg_exposure_pct,
        }


@dataclass(frozen=True)
class CorrelationMatrixSummary:
    """Ledoit-Wolf shrunk correlation matrix alongside raw sample Pearson correlation."""

    keys: tuple[str, ...]
    strategy_ids: tuple[int, ...]
    n_obs: int
    shrinkage_delta: float | None
    lw_shrunk: tuple[tuple[float, ...], ...] | None
    raw_pearson: tuple[tuple[float | None, ...], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "keys": list(self.keys),
            "strategy_ids": list(self.strategy_ids),
            "n_obs": self.n_obs,
            "shrinkage_delta": self.shrinkage_delta,
            "lw_shrunk": (
                [list(row) for row in self.lw_shrunk] if self.lw_shrunk is not None else None
            ),
            "raw_pearson": [list(row) for row in self.raw_pearson],
        }


@dataclass(frozen=True)
class DiversificationSummary:
    """Effective independent bets (Meucci PCA) and diversification ratio diagnostics."""

    n_strategies: int
    n_eff: float | None
    n_eff_ratio: float | None
    n_eff_pr: float | None
    diversification_ratio: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "n_strategies": self.n_strategies,
            "n_eff": self.n_eff,
            "n_eff_ratio": self.n_eff_ratio,
            "n_eff_pr": self.n_eff_pr,
            "diversification_ratio": self.diversification_ratio,
        }


@dataclass(frozen=True)
class PortfolioCombineResult:
    """Complete strictly-causal multi-strategy combination output (JSON-ready via `.to_dict()`)."""

    version: str
    weighting: WeightingMethod
    rebalance: RebalanceFreq
    cov_window: int
    n_common_sessions: int
    common_start: str
    common_end: str
    strategies: tuple[StrategyIdentity, ...]
    dates: tuple[str, ...]
    combined_returns: tuple[float, ...]
    combined_exposures: tuple[float, ...]
    weights_history: tuple[tuple[float, ...], ...]
    combined_equity: tuple[float, ...]
    combined_drawdown_pct: tuple[float, ...]
    individual_equities: Mapping[str, tuple[float, ...]]
    individual_drawdowns_pct: Mapping[str, tuple[float, ...]]
    combined_metrics: PortfolioMetrics
    individual_metrics: Mapping[str, PortfolioMetrics]
    delta_vs_best_single_dd_pp: float
    delta_vs_avg_sharpe: float | None
    latest_weights: Mapping[str, float]
    risk_contributions_pct: Mapping[str, float]
    correlation_matrix: CorrelationMatrixSummary
    diversification: DiversificationSummary
    combined_target_exposure: float
    combined_symbol_weights: Mapping[str, float]
    cash_weight: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "weighting": self.weighting,
            "rebalance": self.rebalance,
            "cov_window": self.cov_window,
            "n_common_sessions": self.n_common_sessions,
            "common_start": self.common_start,
            "common_end": self.common_end,
            "strategies": [s.to_dict() for s in self.strategies],
            "dates": list(self.dates),
            "combined_returns": list(self.combined_returns),
            "combined_exposures": list(self.combined_exposures),
            "weights_history": [list(row) for row in self.weights_history],
            "combined_equity": list(self.combined_equity),
            "combined_drawdown_pct": list(self.combined_drawdown_pct),
            "individual_equities": {k: list(v) for k, v in self.individual_equities.items()},
            "individual_drawdowns_pct": {
                k: list(v) for k, v in self.individual_drawdowns_pct.items()
            },
            "combined_metrics": self.combined_metrics.to_dict(),
            "individual_metrics": {k: v.to_dict() for k, v in self.individual_metrics.items()},
            "delta_vs_best_single_dd_pp": self.delta_vs_best_single_dd_pp,
            "delta_vs_avg_sharpe": self.delta_vs_avg_sharpe,
            "latest_weights": dict(self.latest_weights),
            "risk_contributions_pct": dict(self.risk_contributions_pct),
            "correlation_matrix": self.correlation_matrix.to_dict(),
            "diversification": self.diversification.to_dict(),
            "combined_target_exposure": self.combined_target_exposure,
            "combined_symbol_weights": dict(self.combined_symbol_weights),
            "cash_weight": self.cash_weight,
        }


# ---------------------------------------------------------------------------
# Pure-NumPy Weight Solvers (Zero SciPy)
# ---------------------------------------------------------------------------


def _finite_float(val: float | np.floating[Any] | None) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    else:
        fval = float(val)
        return fval if math.isfinite(fval) else None


def _equal_weights(n_assets: int) -> np.ndarray:
    return np.full(n_assets, 1.0 / float(n_assets), dtype=np.float64)


def _regularize_cov_pd(cov: np.ndarray) -> np.ndarray | None:
    """Symmetrize and ensure strict positive-definiteness for risk-based weight solvers."""
    arr = np.asarray(cov, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[0] != arr.shape[1] or arr.shape[0] < 2:
        return None
    else:
        pass
    if not bool(np.all(np.isfinite(arr))):
        return None
    else:
        pass
    sym = 0.5 * (arr + arr.T)
    diag = np.diagonal(sym)
    mean_diag = float(np.mean(diag))
    if not math.isfinite(mean_diag) or mean_diag <= 1e-18:
        return None
    else:
        pass
    if bool(np.any(diag <= 1e-18)):
        return None
    else:
        pass
    eigs = np.linalg.eigvalsh(sym)
    min_eig = float(eigs[0])
    floor = 1e-12 * mean_diag
    if min_eig < floor:
        shift = floor - min_eig
        sym = sym.copy()
        sym.flat[:: sym.shape[0] + 1] += shift
    else:
        pass
    return sym


def solve_inverse_vol_weights(cov: np.ndarray) -> np.ndarray:
    """Compute normalized inverse-volatility weights `w_i ~ 1 / sqrt(Sigma_ii)`."""
    arr = np.asarray(cov, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[0] != arr.shape[1] or arr.shape[0] < 2:
        raise ValueError("cov must be a square 2-D matrix of size >= 2")
    else:
        pass
    n_assets = arr.shape[0]
    if not bool(np.all(np.isfinite(arr))):
        return _equal_weights(n_assets)
    else:
        pass
    diag = np.diagonal(arr)
    if bool(np.any(diag <= 1e-18)):
        return _equal_weights(n_assets)
    else:
        pass
    inv_vol = 1.0 / np.sqrt(diag)
    total = float(np.sum(inv_vol))
    if not math.isfinite(total) or total <= 1e-18:
        return _equal_weights(n_assets)
    else:
        return inv_vol / total


def compute_risk_contributions(weights: np.ndarray, cov: np.ndarray) -> np.ndarray:
    """Return fractional risk contributions `RC_i = w_i * (Sigma @ w)_i / (w^T Sigma w)`."""
    w = np.asarray(weights, dtype=np.float64)
    sigma = np.asarray(cov, dtype=np.float64)
    n_assets = int(w.size)
    if w.ndim != 1 or sigma.shape != (n_assets, n_assets):
        raise ValueError("weights and cov dimensions do not match")
    else:
        pass
    if not (bool(np.all(np.isfinite(w))) and bool(np.all(np.isfinite(sigma)))):
        return _equal_weights(n_assets)
    else:
        pass
    sw = sigma @ w
    port_var = float(np.dot(w, sw))
    if not math.isfinite(port_var) or port_var <= 1e-18:
        return _equal_weights(n_assets)
    else:
        return (w * sw) / port_var


def solve_erc_weights(
    cov: np.ndarray,
    *,
    tol: float = 1e-10,
    max_iter: int = 2000,
) -> np.ndarray:
    """Solve Equal Risk Contribution `w_i * (Sigma @ w)_i = (w^T Sigma w) / K` in pure NumPy.

    Uses Spinu (2013) / Griveau-Billion–Richard–Roncalli (2013) cyclical coordinate descent
    on the strictly convex objective `0.5 * x^T Sigma x - (1/K) * sum(ln(x_i))` with
    rationalized quadratic updates, guaranteeing positive weights summing to 1.0 without
    any `scipy` dependency.
    """
    arr = np.asarray(cov, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[0] != arr.shape[1] or arr.shape[0] < 2:
        raise ValueError("cov must be a square 2-D matrix of size >= 2")
    else:
        pass
    n_assets = arr.shape[0]
    sigma = _regularize_cov_pd(arr)
    if sigma is None:
        return _equal_weights(n_assets)
    else:
        pass

    # Scale covariance to unit mean diagonal for scale-invariant conditioning.
    diag = np.diagonal(sigma).copy()
    scale = float(np.mean(diag))
    s_norm = sigma / scale
    s_diag = diag / scale
    budget = 1.0 / float(n_assets)

    # Warm-start from inverse-volatility weights normalized to unit portfolio vol.
    w_init = solve_inverse_vol_weights(s_norm)
    init_var = float(w_init @ s_norm @ w_init)
    if not math.isfinite(init_var) or init_var <= 1e-18:
        return _equal_weights(n_assets)
    else:
        pass
    x = w_init / math.sqrt(init_var)
    sx = s_norm @ x

    for _ in range(max_iter):
        for i in range(n_assets):
            a_i = float(s_diag[i])
            x_old = float(x[i])
            c_i = float(sx[i]) - a_i * x_old
            disc = math.sqrt(c_i * c_i + 4.0 * a_i * budget)
            x_new = (2.0 * budget) / (c_i + disc) if c_i >= 0.0 else (-c_i + disc) / (2.0 * a_i)
            delta_x = x_new - x_old
            x[i] = x_new
            sx += delta_x * s_norm[:, i]

        # Re-sync sx cleanly every step (K <= 5 so O(K^2) is trivial and prevents drift).
        sx = s_norm @ x
        x_sum = float(np.sum(x))
        if not math.isfinite(x_sum) or x_sum <= 1e-18:
            return _equal_weights(n_assets)
        else:
            pass
        w = x / x_sum
        sw = s_norm @ w
        p_var = float(np.dot(w, sw))
        if p_var > 1e-18:
            rc = (w * sw) / p_var
            max_err = float(np.max(np.abs(rc - budget)))
            if max_err <= tol:
                return w
            else:
                pass
        else:
            pass

    x_sum = float(np.sum(x))
    if not math.isfinite(x_sum) or x_sum <= 1e-18:
        return _equal_weights(n_assets)
    else:
        return x / x_sum


def _target_weights_for_cov(
    weighting: WeightingMethod,
    cov: np.ndarray | None,
    n_assets: int,
) -> np.ndarray:
    if weighting == "equal_weight" or cov is None:
        return _equal_weights(n_assets)
    elif weighting == "inverse_vol":
        return solve_inverse_vol_weights(cov)
    else:
        return solve_erc_weights(cov)


# ---------------------------------------------------------------------------
# Input Validation & Alignment Helpers
# ---------------------------------------------------------------------------


def _validate_iso_date(raw: str, label: str) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"{label} must be an ISO YYYY-MM-DD string")
    else:
        pass
    cleaned = raw.strip()
    if len(cleaned) != 10:
        raise ValueError(f"{label} must be YYYY-MM-DD, got {raw!r}")
    else:
        pass
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"{label} is not a valid calendar date: {raw!r}") from exc
    if parsed.isoformat() != cleaned:
        raise ValueError(f"{label} must be canonical YYYY-MM-DD, got {raw!r}")
    else:
        return cleaned


def _validate_finite_float(raw: Any, label: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, np.integer, np.floating)):
        raise ValueError(f"{label} must be a finite float, got {raw!r}")
    else:
        pass
    fval = float(raw)
    if not math.isfinite(fval):
        raise ValueError(f"{label} must be finite, got {raw!r}")
    else:
        return fval


def _sanitize_target_weights(
    raw_weights: Mapping[str, float] | None,
    key_label: str,
) -> dict[str, float] | None:
    if raw_weights is None:
        return None
    else:
        pass
    cleaned: dict[str, float] = {}
    for raw_sym, raw_w in raw_weights.items():
        if not isinstance(raw_sym, str) or not raw_sym.strip():
            raise ValueError(f"Strategy {key_label!r} target_weights contains empty symbol")
        else:
            pass
        sym = raw_sym.strip().upper()
        w_val = _validate_finite_float(raw_w, f"strategy {key_label!r} target_weights[{sym!r}]")
        if w_val < -1e-12:
            raise ValueError(
                f"Strategy {key_label!r} target_weights[{sym!r}] must be >= 0, got {w_val}"
            )
        else:
            pass
        cleaned[sym] = cleaned.get(sym, 0.0) + max(0.0, w_val)
    return cleaned


def _align_strategies(
    strategies: Sequence[StrategySeriesInput],
) -> tuple[
    tuple[StrategyIdentity, ...],
    tuple[str, ...],
    np.ndarray,
    np.ndarray,
    list[dict[str, float] | None],
    list[float | None],
]:
    """Validate and align `K` strategies on strictly overlapping sorted trading dates."""
    n_strat = len(strategies)
    if n_strat < MIN_STRATEGIES or n_strat > MAX_STRATEGIES:
        raise ValueError(
            f"combine_strategies requires {MIN_STRATEGIES} <= K <= {MAX_STRATEGIES}, got {n_strat}"
        )
    else:
        pass

    seen_ids: set[int] = set()
    seen_keys: set[str] = set()
    identities: list[StrategyIdentity] = []
    date_maps: list[dict[str, tuple[float, float]]] = []
    clean_tw_list: list[dict[str, float] | None] = []
    clean_te_list: list[float | None] = []

    for idx, strat in enumerate(strategies):
        if isinstance(strat.strategy_id, bool) or not isinstance(strat.strategy_id, int):
            raise ValueError(f"Strategy #{idx} strategy_id must be an int")
        else:
            pass
        if strat.strategy_id in seen_ids:
            raise ValueError(f"Duplicate strategy_id: {strat.strategy_id}")
        else:
            seen_ids.add(strat.strategy_id)

        clean_key = strat.key.strip() if isinstance(strat.key, str) else ""
        if not clean_key:
            raise ValueError(f"Strategy #{idx} key must be a non-empty string")
        else:
            pass
        if clean_key in seen_keys:
            raise ValueError(f"Duplicate strategy key: {clean_key!r}")
        else:
            seen_keys.add(clean_key)

        clean_name = strat.name.strip() if isinstance(strat.name, str) else ""
        if not clean_name:
            raise ValueError(f"Strategy {clean_key!r} name must be a non-empty string")
        else:
            pass

        n_dates = len(strat.dates)
        if n_dates != len(strat.daily_returns) or n_dates != len(strat.daily_exposures):
            raise ValueError(
                f"Strategy {clean_key!r} series length mismatch: "
                f"dates={n_dates}, returns={len(strat.daily_returns)}, "
                f"exposures={len(strat.daily_exposures)}"
            )
        else:
            pass
        if n_dates < MIN_OVERLAP_SESSIONS:
            raise ValueError(
                f"Strategy {clean_key!r} requires at least {MIN_OVERLAP_SESSIONS} sessions"
            )
        else:
            pass

        dmap: dict[str, tuple[float, float]] = {}
        for j in range(n_dates):
            iso_d = _validate_iso_date(strat.dates[j], f"strategy {clean_key!r} dates[{j}]")
            if iso_d in dmap:
                raise ValueError(f"Strategy {clean_key!r} has duplicate date {iso_d}")
            else:
                pass
            r_val = _validate_finite_float(
                strat.daily_returns[j], f"strategy {clean_key!r} daily_returns[{j}]"
            )
            if r_val <= -1.0:
                raise ValueError(
                    f"Strategy {clean_key!r} daily_returns[{j}] must be > -1.0, got {r_val}"
                )
            else:
                pass
            e_val = _validate_finite_float(
                strat.daily_exposures[j], f"strategy {clean_key!r} daily_exposures[{j}]"
            )
            if e_val < -1e-12:
                raise ValueError(
                    f"Strategy {clean_key!r} daily_exposures[{j}] must be >= 0, got {e_val}"
                )
            else:
                pass
            dmap[iso_d] = (r_val, max(0.0, e_val))

        clean_tw = _sanitize_target_weights(strat.target_weights, clean_key)
        clean_te: float | None = None
        if strat.target_exposure is not None:
            te_val = _validate_finite_float(
                strat.target_exposure, f"strategy {clean_key!r} target_exposure"
            )
            if te_val < -1e-12:
                raise ValueError(
                    f"Strategy {clean_key!r} target_exposure must be >= 0, got {te_val}"
                )
            else:
                clean_te = max(0.0, te_val)
        else:
            pass

        identities.append(
            StrategyIdentity(strategy_id=strat.strategy_id, key=clean_key, name=clean_name)
        )
        date_maps.append(dmap)
        clean_tw_list.append(clean_tw)
        clean_te_list.append(clean_te)

    common_set = set.intersection(*(set(dm.keys()) for dm in date_maps))
    common_dates = tuple(sorted(common_set))
    if len(common_dates) < MIN_OVERLAP_SESSIONS:
        raise ValueError(
            f"Insufficient overlapping trading dates across strategies: "
            f"found {len(common_dates)}, need >= {MIN_OVERLAP_SESSIONS}"
        )
    else:
        pass

    n_common = len(common_dates)
    returns_mat = np.empty((n_common, n_strat), dtype=np.float64)
    exposures_mat = np.empty((n_common, n_strat), dtype=np.float64)
    for col, dmap in enumerate(date_maps):
        for row, day in enumerate(common_dates):
            r_val, e_val = dmap[day]
            returns_mat[row, col] = r_val
            exposures_mat[row, col] = e_val

    return (
        tuple(identities),
        common_dates,
        returns_mat,
        exposures_mat,
        clean_tw_list,
        clean_te_list,
    )


# ---------------------------------------------------------------------------
# Rebalance Calendar, Metrics, Correlation & Diversification Helpers
# ---------------------------------------------------------------------------


def _is_causal_rebalance_day(
    rebalance: RebalanceFreq,
    dates: Sequence[str],
    idx: int,
) -> bool:
    """Return True if decision point `idx` triggers a rebalance using ONLY `dates[<= idx]`."""
    if rebalance == "daily":
        return True
    elif idx == 0:
        return False
    elif rebalance == "monthly":
        return dates[idx][:7] != dates[idx - 1][:7]
    else:
        cur_iso = date.fromisoformat(dates[idx]).isocalendar()
        prev_iso = date.fromisoformat(dates[idx - 1]).isocalendar()
        return (cur_iso.year, cur_iso.week) != (prev_iso.year, prev_iso.week)


def _equity_and_drawdown_pct(returns: np.ndarray) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Compute 1.0-indexed equity curve and underwater drawdown percent (`<= 0.0`)."""
    n_obs = int(returns.size)
    eq = np.empty(n_obs, dtype=np.float64)
    dd_pct = np.empty(n_obs, dtype=np.float64)
    cur = 1.0
    peak = 1.0
    for idx in range(n_obs):
        cur = cur * (1.0 + float(returns[idx]))
        if cur > peak:
            peak = cur
        else:
            pass
        eq[idx] = cur
        dd_pct[idx] = min(0.0, (cur / peak - 1.0) * 100.0) if peak > 0.0 else -100.0
    return tuple(float(v) for v in eq.tolist()), tuple(float(v) for v in dd_pct.tolist())


def _compute_series_metrics(
    returns: np.ndarray,
    exposures: np.ndarray,
) -> PortfolioMetrics:
    """Compute CAGR, annualized vol, Lo(2002) HAC Sharpe, MaxDD, TUW, and avg exposure."""
    ret_list = [float(v) for v in returns.tolist()]
    cagr_pct, _, mdd_frac, _ = sv._curve_drawdown_ulcer_cagr(ret_list)
    if int(returns.size) >= 2:
        ann_vol = _finite_float(float(np.std(returns, ddof=1)) * SQRT_252 * 100.0)
    else:
        ann_vol = None

    hac_res = sv.compute_hac_sharpe(ret_list)
    hac_sharpe = _finite_float(hac_res.sr_ann)

    tuw = qm.compute_time_under_water(returns, top_n=1)
    if tuw.valid and tuw.max_drawdown_pct is not None and tuw.max_tuw_sessions is not None:
        max_dd_pct = float(tuw.max_drawdown_pct)
        tuw_max = int(tuw.max_tuw_sessions)
    else:
        max_dd_pct = float(mdd_frac * 100.0)
        tuw_max = 0

    avg_exp_pct = float(np.mean(exposures)) * 100.0
    return PortfolioMetrics(
        cagr_pct=_finite_float(cagr_pct),
        ann_vol_pct=ann_vol,
        hac_sharpe=hac_sharpe,
        max_dd_pct=max_dd_pct,
        tuw_max_sessions=tuw_max,
        avg_exposure_pct=avg_exp_pct,
    )


def _raw_pearson_matrix(returns_mat: np.ndarray) -> tuple[tuple[float | None, ...], ...]:
    """Compute pairwise sample Pearson correlation matrix cleanly without NaN propagation."""
    n_obs, n_assets = returns_mat.shape
    if n_obs < 2:
        return tuple(tuple(None for _ in range(n_assets)) for _ in range(n_assets))
    else:
        pass
    centered = returns_mat - np.mean(returns_mat, axis=0, keepdims=True)
    norms = np.sqrt(np.sum(centered * centered, axis=0))
    rows: list[tuple[float | None, ...]] = []
    for i in range(n_assets):
        row_vals: list[float | None] = []
        ni = float(norms[i])
        for j in range(n_assets):
            nj = float(norms[j])
            if ni <= 1e-15 or nj <= 1e-15:
                row_vals.append(None)
            elif i == j:
                row_vals.append(1.0)
            else:
                corr_ij = float(np.dot(centered[:, i], centered[:, j])) / (ni * nj)
                if math.isfinite(corr_ij):
                    row_vals.append(max(-1.0, min(1.0, corr_ij)))
                else:
                    row_vals.append(None)
        rows.append(tuple(row_vals))
    return tuple(rows)


def _compute_diversification_ratio(
    weights: np.ndarray,
    cov: np.ndarray | None,
) -> float | None:
    """Compute diversification ratio `(sum_i w_i * sigma_i) / sqrt(w^T Sigma w)`."""
    if cov is None:
        return None
    else:
        pass
    diag = np.diagonal(cov)
    if not bool(np.all(np.isfinite(diag))) or bool(np.any(diag < 0.0)):
        return None
    else:
        pass
    vols = np.sqrt(np.maximum(0.0, diag))
    weighted_avg_vol = float(np.dot(weights, vols))
    port_var = float(weights @ cov @ weights)
    if not math.isfinite(port_var) or port_var <= 1e-18:
        return None
    else:
        pass
    port_vol = math.sqrt(port_var)
    if port_vol <= 1e-15:
        return None
    else:
        dr = weighted_avg_vol / port_vol
        if not math.isfinite(dr):
            return None
        elif dr < 1.0 and (1.0 - dr) <= 1e-10:
            return 1.0
        else:
            return dr


def _sample_cov_ann(returns_mat: np.ndarray) -> np.ndarray | None:
    """Fallback annualized sample covariance for short `< 20` overlap windows."""
    n_obs = returns_mat.shape[0]
    if n_obs < 2:
        return None
    else:
        pass
    centered = returns_mat - np.mean(returns_mat, axis=0, keepdims=True)
    cov = ((centered.T @ centered) / float(n_obs - 1)) * TRADING_DAYS_PER_YEAR
    cov = 0.5 * (cov + cov.T)
    if not bool(np.all(np.isfinite(cov))) or float(np.max(np.diagonal(cov))) <= 1e-18:
        return None
    else:
        return cov


# ---------------------------------------------------------------------------
# Main Public Entry Point
# ---------------------------------------------------------------------------


def combine_strategies(
    strategies: Sequence[StrategySeriesInput],
    *,
    weighting: WeightingMethod = "equal_weight",
    rebalance: RebalanceFreq = "monthly",
    cov_window: int = DEFAULT_COV_WINDOW,
) -> PortfolioCombineResult:
    """Combine `2 <= K <= 5` strategies with strict point-in-time causality.

    Parameters
    ----------
    strategies:
        Sequence of `2..5` `StrategySeriesInput` records with Stage-B net daily returns.
    weighting:
        Portfolio weighting scheme: `'equal_weight'` (default), `'inverse_vol'`, or `'erc'`.
    rebalance:
        Rebalance cadence: `'monthly'` (default), `'weekly'`, or `'daily'`.
    cov_window:
        Rolling Ledoit-Wolf shrinkage covariance window in trading sessions (default `126`,
        minimum `20`). Expanding Ledoit-Wolf covariance is used causally during warm-up
        for `20 <= t + 1 < cov_window`, with equal-weight fallback for `t + 1 < 20`.
    """
    if weighting not in VALID_WEIGHTING_METHODS:
        valid_w = sorted(VALID_WEIGHTING_METHODS)
        raise ValueError(f"Unsupported weighting={weighting!r}; expected one of {valid_w}")
    else:
        pass
    if rebalance not in VALID_REBALANCE_FREQS:
        valid_r = sorted(VALID_REBALANCE_FREQS)
        raise ValueError(f"Unsupported rebalance={rebalance!r}; expected one of {valid_r}")
    else:
        pass
    if (
        isinstance(cov_window, bool)
        or not isinstance(cov_window, int)
        or cov_window < MIN_COV_WINDOW
    ):
        raise ValueError(f"cov_window must be an int >= {MIN_COV_WINDOW}, got {cov_window!r}")
    else:
        pass

    (
        identities,
        common_dates,
        returns_mat,
        exposures_mat,
        clean_tw_list,
        clean_te_list,
    ) = _align_strategies(strategies)

    n_common, n_strat = returns_mat.shape
    keys = tuple(ident.key for ident in identities)
    strat_ids = tuple(ident.strategy_id for ident in identities)

    # Precompute strictly causal rolling Ledoit-Wolf covariance when needed for risk-based rules.
    rolling_lw: tuple[qm.LedoitWolfCovResult | None, ...] | None = None
    if weighting != "equal_weight" and n_common >= cov_window:
        rolling_lw = qm.rolling_ledoit_wolf_cov(
            returns_mat,
            keys,
            window=cov_window,
            target="scaled_identity",
        )
    else:
        pass

    def _causal_cov_at(idx: int) -> np.ndarray | None:
        """Strictly causal Ledoit-Wolf covariance using ONLY returns `<= idx`."""
        n_avail = idx + 1
        if n_avail < MIN_EXPANDING_COV_OBS:
            return None
        elif rolling_lw is not None and idx >= cov_window - 1:
            lw_entry = rolling_lw[idx]
            if lw_entry is not None and lw_entry.valid and lw_entry.cov_ann is not None:
                return np.asarray(lw_entry.cov_ann, dtype=np.float64)
            else:
                return None
        else:
            start_i = max(0, idx - cov_window + 1)
            lw_sub = qm.compute_ledoit_wolf_cov(
                returns_mat[start_i : idx + 1],
                keys,
                target="scaled_identity",
            )
            if lw_sub.valid and lw_sub.cov_ann is not None:
                return np.asarray(lw_sub.cov_ann, dtype=np.float64)
            else:
                return None

    # Causal simulation loop:
    # `w_cur` is strictly known before session `idx` opens and applied to `returns_mat[idx]`.
    w_cur = _equal_weights(n_strat)
    has_cov_rebalanced = False
    weights_hist = np.empty((n_common, n_strat), dtype=np.float64)
    combined_rets = np.empty(n_common, dtype=np.float64)
    combined_exps = np.empty(n_common, dtype=np.float64)

    for idx in range(n_common):
        weights_hist[idx] = w_cur
        day_rets = returns_mat[idx]
        day_exps = exposures_mat[idx]
        r_p = float(np.dot(w_cur, day_rets))
        e_p = float(np.dot(w_cur, day_exps))
        combined_rets[idx] = r_p
        combined_exps[idx] = e_p

        if idx == n_common - 1:
            break
        else:
            pass

        # End-of-day causal weight drift using strictly session `idx` realized returns.
        gross_vec = w_cur * (1.0 + day_rets)
        gross_sum = float(np.sum(gross_vec))
        if math.isfinite(gross_sum) and gross_sum > 1e-15:
            w_drifted = gross_vec / gross_sum
        else:
            w_drifted = w_cur.copy()

        scheduled_rebal = _is_causal_rebalance_day(rebalance, common_dates, idx)
        warmup_ready_trigger = (
            weighting != "equal_weight"
            and not has_cov_rebalanced
            and (idx + 1) >= MIN_EXPANDING_COV_OBS
        )
        if scheduled_rebal or warmup_ready_trigger:
            if weighting == "equal_weight":
                w_cur = _equal_weights(n_strat)
            else:
                cov_t = _causal_cov_at(idx)
                if cov_t is not None:
                    w_cur = _target_weights_for_cov(weighting, cov_t, n_strat)
                    has_cov_rebalanced = True
                elif scheduled_rebal:
                    w_cur = _equal_weights(n_strat)
                else:
                    w_cur = w_drifted
        else:
            w_cur = w_drifted

    # Latest causal covariance at `T - 1` (strictly `<= common_dates[-1]`) for live target weights,
    # risk contributions, and diversification ratio.
    sigma_latest = _causal_cov_at(n_common - 1)
    latest_w_vec = _target_weights_for_cov(weighting, sigma_latest, n_strat)

    cov_for_diag = sigma_latest if sigma_latest is not None else _sample_cov_ann(returns_mat)
    if cov_for_diag is not None:
        rc_frac = compute_risk_contributions(latest_w_vec, cov_for_diag)
    else:
        rc_frac = _equal_weights(n_strat)

    latest_weights_map = {keys[i]: float(latest_w_vec[i]) for i in range(n_strat)}
    risk_contrib_pct_map = {keys[i]: float(rc_frac[i] * 100.0) for i in range(n_strat)}

    # Equity curves, underwater drawdown series, and performance metrics.
    comb_eq, comb_dd = _equity_and_drawdown_pct(combined_rets)
    comb_metrics = _compute_series_metrics(combined_rets, combined_exps)

    ind_equities: dict[str, tuple[float, ...]] = {}
    ind_drawdowns: dict[str, tuple[float, ...]] = {}
    ind_metrics: dict[str, PortfolioMetrics] = {}
    for col, key in enumerate(keys):
        s_rets = returns_mat[:, col]
        s_exps = exposures_mat[:, col]
        s_eq, s_dd = _equity_and_drawdown_pct(s_rets)
        ind_equities[key] = s_eq
        ind_drawdowns[key] = s_dd
        ind_metrics[key] = _compute_series_metrics(s_rets, s_exps)

    best_single_dd = min(m.max_dd_pct for m in ind_metrics.values())
    delta_vs_best_single_dd_pp = float(comb_metrics.max_dd_pct - best_single_dd)

    ind_sharpes = [m.hac_sharpe for m in ind_metrics.values()]
    if comb_metrics.hac_sharpe is not None and all(s is not None for s in ind_sharpes):
        valid_sharpes = [float(s) for s in ind_sharpes if s is not None]
        avg_single_sharpe = math.fsum(valid_sharpes) / float(len(valid_sharpes))
        delta_vs_avg_sharpe: float | None = float(comb_metrics.hac_sharpe - avg_single_sharpe)
    else:
        delta_vs_avg_sharpe = None

    # Full-overlap Ledoit-Wolf shrunk correlation + raw Pearson + PCA Effective Bets.
    full_lw = qm.compute_ledoit_wolf_cov(returns_mat, keys, target="scaled_identity")
    raw_pearson = _raw_pearson_matrix(returns_mat)
    corr_summary = CorrelationMatrixSummary(
        keys=keys,
        strategy_ids=strat_ids,
        n_obs=n_common,
        shrinkage_delta=full_lw.shrinkage_delta if full_lw.valid else None,
        lw_shrunk=full_lw.corr if full_lw.valid else None,
        raw_pearson=raw_pearson,
    )

    pca_res = qm.compute_pca_profile(
        returns_mat,
        keys,
        use_ledoit_wolf=True,
        lw_target="scaled_identity",
        portfolio_weights=latest_w_vec,
        precomputed_lw=full_lw if full_lw.valid else None,
    )
    n_eff = pca_res.portfolio_n_eff if pca_res.valid else None
    n_eff_ratio = _finite_float(n_eff / float(n_strat)) if n_eff is not None else None
    n_eff_pr = pca_res.n_eff_pr if pca_res.valid else None
    div_ratio = _compute_diversification_ratio(latest_w_vec, cov_for_diag)
    div_summary = DiversificationSummary(
        n_strategies=n_strat,
        n_eff=n_eff,
        n_eff_ratio=n_eff_ratio,
        n_eff_pr=n_eff_pr,
        diversification_ratio=div_ratio,
    )

    # Combined latest target exposure and merged ETF/asset target weights + cash weight.
    eff_target_exps: list[float] = []
    any_target_weights = any(tw is not None for tw in clean_tw_list)
    merged_sym_raw: dict[str, float] = {}

    for i in range(n_strat):
        w_i = float(latest_w_vec[i])
        tw_i = clean_tw_list[i]
        te_i = clean_te_list[i]
        if te_i is not None:
            eff_exp_i = te_i
        elif tw_i is not None:
            eff_exp_i = math.fsum(val for sym, val in tw_i.items() if sym != "CASH")
        else:
            eff_exp_i = float(exposures_mat[-1, i])
        eff_target_exps.append(eff_exp_i)

        if tw_i is not None:
            for sym, sym_w in tw_i.items():
                if sym == "CASH":
                    continue
                else:
                    pass
                contrib = w_i * sym_w
                if contrib > 1e-12:
                    merged_sym_raw[sym] = merged_sym_raw.get(sym, 0.0) + contrib
                else:
                    pass
        else:
            pass

    combined_target_exposure = float(
        math.fsum(float(latest_w_vec[i]) * eff_target_exps[i] for i in range(n_strat))
    )
    ordered_sym_items = sorted(merged_sym_raw.items(), key=lambda kv: (-kv[1], kv[0]))
    combined_symbol_weights = {sym: float(val) for sym, val in ordered_sym_items}

    if any_target_weights:
        invested_sum = math.fsum(combined_symbol_weights.values())
        cash_weight = max(0.0, 1.0 - invested_sum)
    else:
        cash_weight = max(0.0, 1.0 - combined_target_exposure)

    return PortfolioCombineResult(
        version=COMBINER_VERSION,
        weighting=weighting,
        rebalance=rebalance,
        cov_window=cov_window,
        n_common_sessions=n_common,
        common_start=common_dates[0],
        common_end=common_dates[-1],
        strategies=identities,
        dates=common_dates,
        combined_returns=tuple(float(v) for v in combined_rets.tolist()),
        combined_exposures=tuple(float(v) for v in combined_exps.tolist()),
        weights_history=tuple(tuple(float(v) for v in row) for row in weights_hist.tolist()),
        combined_equity=comb_eq,
        combined_drawdown_pct=comb_dd,
        individual_equities=ind_equities,
        individual_drawdowns_pct=ind_drawdowns,
        combined_metrics=comb_metrics,
        individual_metrics=ind_metrics,
        delta_vs_best_single_dd_pp=delta_vs_best_single_dd_pp,
        delta_vs_avg_sharpe=delta_vs_avg_sharpe,
        latest_weights=latest_weights_map,
        risk_contributions_pct=risk_contrib_pct_map,
        correlation_matrix=corr_summary,
        diversification=div_summary,
        combined_target_exposure=combined_target_exposure,
        combined_symbol_weights=combined_symbol_weights,
        cash_weight=cash_weight,
    )


__all__ = [
    "COMBINER_VERSION",
    "DEFAULT_COV_WINDOW",
    "MAX_STRATEGIES",
    "MIN_COV_WINDOW",
    "MIN_EXPANDING_COV_OBS",
    "MIN_OVERLAP_SESSIONS",
    "MIN_STRATEGIES",
    "VALID_REBALANCE_FREQS",
    "VALID_WEIGHTING_METHODS",
    "CorrelationMatrixSummary",
    "DiversificationSummary",
    "PortfolioCombineResult",
    "PortfolioMetrics",
    "RebalanceFreq",
    "StrategyIdentity",
    "StrategySeriesInput",
    "WeightingMethod",
    "combine_strategies",
    "compute_risk_contributions",
    "solve_erc_weights",
    "solve_inverse_vol_weights",
]
