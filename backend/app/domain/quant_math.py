"""Standardized v4 numerical quantitative math & causal volatility primitives (`quant-math-v1.0`).

Pure numerical domain layer (PRD v4.0 / Wave 3A):
- Allowed imports: non-I/O stdlib, `numpy`, `scipy`, and sibling `app.domain.*`.
- Strictly ZERO I/O, ZERO `pandas`, ZERO `adjclose`, ZERO global RNG calls, `BARE_IF_LIMIT = 0`.
- Fail-closed missingness: every function returns typed frozen dataclasses with `.to_dict()`
  containing strictly JSON-safe finite floats or `None` + closed `missing_reason` codes (never
  `NaN`/`Inf`, never silent zero-filling or forward-filling).
- Strict anti-lookahead causality: `compute_causal_ewma_vol`, `compute_causal_garch11_vol`, and
  `rolling_ledoit_wolf_cov` consume strictly `<= t` inputs at every index `t`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from scipy import linalg, optimize, signal, special, stats

from app.domain import strategy_validation as sv

QUANT_MATH_VERSION = "quant-math-v1.0"
TRADING_DAYS_PER_YEAR = 252.0
SQRT_252 = math.sqrt(TRADING_DAYS_PER_YEAR)
BARTLETT_Z_95 = 1.959963984540054

MissingReason = Literal[
    "insufficient_obs",
    "insufficient_tail_obs",
    "non_finite_input",
    "invalid_parameter",
    "length_mismatch",
    "degenerate_variance",
    "non_positive_equity",
    "sharpe_not_above_benchmark",
    "degenerate_moment_denom",
    "collinear_factors",
    "singular_matrix",
    "non_mean_reverting",
    "optimizer_failed",
    "invalid_weights",
]

ShrinkageTarget = Literal["scaled_identity", "constant_corr"]
AdfRegression = Literal["c", "ct"]
AdfAutolag = Literal["AIC", "BIC"]
GarchDist = Literal["normal", "student_t"]
CausalWindowMode = Literal["expanding", "rolling"]

# MacKinnon (2010) finite-sample ADF critical value response surface coefficients:
# cv(n) = b_inf + b_1 / n + b_2 / n^2 + b_3 / n^3 (N=1 unit-root test).
_MACKINNON_CV: Mapping[AdfRegression, Mapping[str, tuple[float, float, float, float]]] = {
    "c": {
        "1%": (-3.43035, -6.5393, -16.786, -79.433),
        "5%": (-2.86154, -2.8903, -4.234, -40.040),
        "10%": (-2.56677, -1.5384, -2.809, 0.0),
    },
    "ct": {
        "1%": (-3.95877, -9.0531, -28.428, -134.155),
        "5%": (-3.41049, -4.3904, -9.036, -45.374),
        "10%": (-3.12705, -2.5856, -3.925, -22.380),
    },
}

# MacKinnon (1994) asymptotic ADF p-value response surface (Tables 3 & 4, N=1).
_MACKINNON_PVAL: Mapping[AdfRegression, Mapping[str, Any]] = {
    "c": {
        "tau_min": -18.83,
        "tau_star": -1.04,
        "tau_max": 2.74,
        "small": (2.1659, 1.4412, 0.038269),
        "large": (1.7339, 0.93202, -0.12745, -0.010368),
    },
    "ct": {
        "tau_min": -16.18,
        "tau_star": -1.61,
        "tau_max": 0.69,
        "small": (3.2512, 1.6047, 0.049588),
        "large": (2.5261, 0.61654, -0.37956, -0.060285),
    },
}

# Deterministic multi-start grid for GARCH(1,1) MLE (zero random starts).
_GARCH_STARTS: tuple[tuple[float, float], ...] = (
    (0.05, 0.90),
    (0.10, 0.85),
    (0.03, 0.94),
)


# ---------------------------------------------------------------------------
# Internal sanitization & numerical safety helpers
# ---------------------------------------------------------------------------


def _finite_float(val: float | np.floating[Any] | None) -> float | None:
    if val is None:
        return None
    else:
        fval = float(val)
        return fval if math.isfinite(fval) else None


def _to_clean_1d(
    values: Sequence[float | None] | np.ndarray,
) -> tuple[np.ndarray | None, MissingReason | None]:
    """Validate a 1-D numeric sequence with zero `None`/`bool`/`NaN`/`Inf` entries."""
    if isinstance(values, np.ndarray):
        if values.ndim != 1:
            return None, "invalid_parameter"
        else:
            pass
        if values.dtype == bool:
            return None, "non_finite_input"
        else:
            pass
        if values.dtype == object:
            seq: Sequence[Any] = values.tolist()
        else:
            arr = np.asarray(values, dtype=np.float64)
            if not bool(np.all(np.isfinite(arr))):
                return None, "non_finite_input"
            else:
                return arr, None
    else:
        seq = values

    out: list[float] = []
    for item in seq:
        if item is None or isinstance(item, bool):
            return None, "non_finite_input"
        else:
            pass
        try:
            fval = float(item)
        except (TypeError, ValueError):
            return None, "non_finite_input"
        if not math.isfinite(fval):
            return None, "non_finite_input"
        else:
            out.append(fval)
    return np.asarray(out, dtype=np.float64), None


def _to_clean_2d(
    returns_2d: Sequence[Sequence[float | None]] | np.ndarray,
    symbols: Sequence[str],
) -> tuple[np.ndarray | None, tuple[str, ...], MissingReason | None]:
    """Validate `(T, N)` numeric return matrix and matching unique non-empty `symbols`."""
    sym_tuple = tuple(s.strip() for s in symbols)
    if not sym_tuple or any(not s for s in sym_tuple) or len(set(sym_tuple)) != len(sym_tuple):
        return None, sym_tuple, "invalid_parameter"
    else:
        pass
    n_assets = len(sym_tuple)

    if isinstance(returns_2d, np.ndarray):
        if returns_2d.ndim != 2 or returns_2d.shape[1] != n_assets:
            return None, sym_tuple, "length_mismatch"
        else:
            pass
        if returns_2d.dtype == bool:
            return None, sym_tuple, "non_finite_input"
        else:
            pass
        if returns_2d.dtype == object:
            rows_seq: Sequence[Sequence[Any]] = returns_2d.tolist()
        else:
            arr = np.asarray(returns_2d, dtype=np.float64)
            if not bool(np.all(np.isfinite(arr))):
                return None, sym_tuple, "non_finite_input"
            else:
                return arr, sym_tuple, None
    else:
        rows_seq = returns_2d

    clean_rows: list[list[float]] = []
    for row in rows_seq:
        if len(row) != n_assets:
            return None, sym_tuple, "length_mismatch"
        else:
            pass
        clean_row: list[float] = []
        for item in row:
            if item is None or isinstance(item, bool):
                return None, sym_tuple, "non_finite_input"
            else:
                pass
            try:
                fval = float(item)
            except (TypeError, ValueError):
                return None, sym_tuple, "non_finite_input"
            if not math.isfinite(fval):
                return None, sym_tuple, "non_finite_input"
            else:
                clean_row.append(fval)
        clean_rows.append(clean_row)
    if not clean_rows:
        return np.empty((0, n_assets), dtype=np.float64), sym_tuple, None
    else:
        return np.asarray(clean_rows, dtype=np.float64), sym_tuple, None


def _bartlett_lag(n_obs: int) -> int:
    if n_obs <= 0:
        return 0
    else:
        return int(math.floor(4.0 * ((n_obs / 100.0) ** (2.0 / 9.0))))


def _safe_cond_from_svd(mat: np.ndarray) -> float | None:
    """Compute matrix condition number via SVD without dividing by zero."""
    if mat.size == 0:
        return None
    else:
        pass
    svals = linalg.svdvals(mat)
    if svals.size == 0 or not bool(np.all(np.isfinite(svals))):
        return None
    else:
        pass
    s_max = float(svals[0])
    s_min = float(svals[-1])
    if s_min <= 1e-15 or s_max <= 0.0:
        return None
    else:
        return _finite_float(s_max / s_min)


def _cov_to_corr(cov: np.ndarray) -> tuple[np.ndarray | None, MissingReason | None]:
    """Convert symmetric PSD covariance matrix to correlation matrix cleanly."""
    diag = np.diagonal(cov)
    if not bool(np.isfinite(diag).all()) or bool((diag <= 1e-18).any()):
        return None, "degenerate_variance"
    else:
        pass
    inv_stds = 1.0 / np.sqrt(diag)
    corr = cov * inv_stds[:, np.newaxis]
    corr *= inv_stds[np.newaxis, :]
    corr += corr.T
    corr *= 0.5
    np.clip(corr, -1.0, 1.0, out=corr)
    np.fill_diagonal(corr, 1.0)
    if not bool(np.isfinite(corr).all()):
        return None, "singular_matrix"
    else:
        return corr, None


def _safe_cond_from_eigvals(eigvals: np.ndarray) -> float | None:
    """Compute exact condition number for a real symmetric matrix from its eigenvalues."""
    if eigvals.size == 0 or not bool(np.all(np.isfinite(eigvals))):
        return None
    else:
        pass
    abs_e = np.abs(eigvals)
    s_max = float(np.max(abs_e))
    s_min = float(np.min(abs_e))
    if s_min <= 1e-15 or s_max <= 0.0:
        return None
    else:
        return _finite_float(s_max / s_min)


def _matrix_to_tuples(mat: np.ndarray) -> tuple[tuple[float, ...], ...]:
    return tuple(map(tuple, mat.tolist()))


def _matrix_to_lists(mat: tuple[tuple[float, ...], ...] | None) -> list[list[float]] | None:
    if mat is None:
        return None
    else:
        return [list(row) for row in mat]


# ---------------------------------------------------------------------------
# 1. Minimum Track Record Length (Bailey & Lopez de Prado + Lo HAC)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MinTrlResult:
    """Minimum Track Record Length required for Sharpe significance above benchmark."""

    min_trl_sessions: float | None
    min_trl_years: float | None
    min_trl_hac_sessions: float | None
    min_trl_hac_years: float | None
    min_trl_iid_sessions: float | None
    min_trl_iid_years: float | None
    observed_sessions: int
    sufficient: bool
    use_hac: bool
    alpha: float
    sr_benchmark_ann: float
    sr_ann_raw: float | None
    sr_ann_hac: float | None
    eta: float | None
    skewness: float | None
    kurtosis: float | None
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": QUANT_MATH_VERSION,
            "min_trl_sessions": self.min_trl_sessions,
            "min_trl_years": self.min_trl_years,
            "min_trl_hac_sessions": self.min_trl_hac_sessions,
            "min_trl_hac_years": self.min_trl_hac_years,
            "min_trl_iid_sessions": self.min_trl_iid_sessions,
            "min_trl_iid_years": self.min_trl_iid_years,
            "observed_sessions": self.observed_sessions,
            "sufficient": self.sufficient,
            "use_hac": self.use_hac,
            "alpha": self.alpha,
            "sr_benchmark_ann": self.sr_benchmark_ann,
            "sr_ann_raw": self.sr_ann_raw,
            "sr_ann_hac": self.sr_ann_hac,
            "eta": self.eta,
            "skewness": self.skewness,
            "kurtosis": self.kurtosis,
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def compute_min_trl(
    excess_returns: Sequence[float | None] | np.ndarray,
    *,
    sr_benchmark_ann: float = 0.0,
    alpha: float = 0.05,
    use_hac: bool = True,
) -> MinTrlResult:
    """Compute Bailey–Lopez de Prado MinTRL with Lo (2002) Bartlett HAC inflation.

    Reuses `strategy_validation.compute_hac_sharpe` so `eta`, `sr_daily_raw`, skewness, and
    kurtosis stay 100% consistent with the Strategy Verification Protocol.
    """
    n_raw = len(excess_returns)
    if (
        not math.isfinite(alpha)
        or alpha <= 0.0
        or alpha >= 0.5
        or not math.isfinite(sr_benchmark_ann)
    ):
        return MinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_hac_sessions=None,
            min_trl_hac_years=None,
            min_trl_iid_sessions=None,
            min_trl_iid_years=None,
            observed_sessions=n_raw,
            sufficient=False,
            use_hac=use_hac,
            alpha=float(alpha) if math.isfinite(alpha) else 0.05,
            sr_benchmark_ann=float(sr_benchmark_ann) if math.isfinite(sr_benchmark_ann) else 0.0,
            sr_ann_raw=None,
            sr_ann_hac=None,
            eta=None,
            skewness=None,
            kurtosis=None,
            valid=False,
            missing_reason="invalid_parameter",
        )
    else:
        pass

    arr, err = _to_clean_1d(excess_returns)
    if arr is None or err is not None:
        return MinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_hac_sessions=None,
            min_trl_hac_years=None,
            min_trl_iid_sessions=None,
            min_trl_iid_years=None,
            observed_sessions=n_raw,
            sufficient=False,
            use_hac=use_hac,
            alpha=alpha,
            sr_benchmark_ann=sr_benchmark_ann,
            sr_ann_raw=None,
            sr_ann_hac=None,
            eta=None,
            skewness=None,
            kurtosis=None,
            valid=False,
            missing_reason=err or "non_finite_input",
        )
    else:
        pass

    n_obs = int(arr.size)
    if n_obs < sv.MIN_HAC_SESSIONS:
        return MinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_hac_sessions=None,
            min_trl_hac_years=None,
            min_trl_iid_sessions=None,
            min_trl_iid_years=None,
            observed_sessions=n_obs,
            sufficient=False,
            use_hac=use_hac,
            alpha=alpha,
            sr_benchmark_ann=sr_benchmark_ann,
            sr_ann_raw=None,
            sr_ann_hac=None,
            eta=None,
            skewness=None,
            kurtosis=None,
            valid=False,
            missing_reason="insufficient_obs",
        )
    else:
        pass

    hac = sv.compute_hac_sharpe(arr.tolist())
    if (
        hac.sr_daily_raw is None
        or hac.sr_ann is None
        or hac.eta is None
        or hac.skewness is None
        or hac.kurtosis is None
        or hac.eta <= 1e-12
    ):
        return MinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_hac_sessions=None,
            min_trl_hac_years=None,
            min_trl_iid_sessions=None,
            min_trl_iid_years=None,
            observed_sessions=n_obs,
            sufficient=False,
            use_hac=use_hac,
            alpha=alpha,
            sr_benchmark_ann=sr_benchmark_ann,
            sr_ann_raw=None,
            sr_ann_hac=None,
            eta=hac.eta,
            skewness=hac.skewness,
            kurtosis=hac.kurtosis,
            valid=False,
            missing_reason="degenerate_variance",
        )
    else:
        pass

    sr_d = hac.sr_daily_raw
    sr_ann_raw = sr_d * SQRT_252
    sr_star_d = sr_benchmark_ann / SQRT_252
    if sr_d <= sr_star_d + 1e-12:
        return MinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_hac_sessions=None,
            min_trl_hac_years=None,
            min_trl_iid_sessions=None,
            min_trl_iid_years=None,
            observed_sessions=n_obs,
            sufficient=False,
            use_hac=use_hac,
            alpha=alpha,
            sr_benchmark_ann=sr_benchmark_ann,
            sr_ann_raw=_finite_float(sr_ann_raw),
            sr_ann_hac=_finite_float(hac.sr_ann),
            eta=_finite_float(hac.eta),
            skewness=_finite_float(hac.skewness),
            kurtosis=_finite_float(hac.kurtosis),
            valid=False,
            missing_reason="sharpe_not_above_benchmark",
        )
    else:
        pass

    moment_factor = 1.0 - hac.skewness * sr_d + ((hac.kurtosis - 1.0) / 4.0) * (sr_d * sr_d)
    if not math.isfinite(moment_factor) or moment_factor <= 1e-9:
        return MinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_hac_sessions=None,
            min_trl_hac_years=None,
            min_trl_iid_sessions=None,
            min_trl_iid_years=None,
            observed_sessions=n_obs,
            sufficient=False,
            use_hac=use_hac,
            alpha=alpha,
            sr_benchmark_ann=sr_benchmark_ann,
            sr_ann_raw=_finite_float(sr_ann_raw),
            sr_ann_hac=_finite_float(hac.sr_ann),
            eta=_finite_float(hac.eta),
            skewness=_finite_float(hac.skewness),
            kurtosis=_finite_float(hac.kurtosis),
            valid=False,
            missing_reason="degenerate_moment_denom",
        )
    else:
        pass

    z_alpha = float(stats.norm.ppf(1.0 - alpha))
    ratio_sq = (z_alpha / (sr_d - sr_star_d)) ** 2
    min_iid = 1.0 + moment_factor * ratio_sq
    min_hac = 1.0 + hac.eta * moment_factor * ratio_sq
    if not (math.isfinite(min_iid) and math.isfinite(min_hac)):
        return MinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_hac_sessions=None,
            min_trl_hac_years=None,
            min_trl_iid_sessions=None,
            min_trl_iid_years=None,
            observed_sessions=n_obs,
            sufficient=False,
            use_hac=use_hac,
            alpha=alpha,
            sr_benchmark_ann=sr_benchmark_ann,
            sr_ann_raw=_finite_float(sr_ann_raw),
            sr_ann_hac=_finite_float(hac.sr_ann),
            eta=_finite_float(hac.eta),
            skewness=_finite_float(hac.skewness),
            kurtosis=_finite_float(hac.kurtosis),
            valid=False,
            missing_reason="degenerate_moment_denom",
        )
    else:
        pass

    selected = min_hac if use_hac else min_iid
    return MinTrlResult(
        min_trl_sessions=selected,
        min_trl_years=selected / TRADING_DAYS_PER_YEAR,
        min_trl_hac_sessions=min_hac,
        min_trl_hac_years=min_hac / TRADING_DAYS_PER_YEAR,
        min_trl_iid_sessions=min_iid,
        min_trl_iid_years=min_iid / TRADING_DAYS_PER_YEAR,
        observed_sessions=n_obs,
        sufficient=(float(n_obs) >= selected),
        use_hac=use_hac,
        alpha=alpha,
        sr_benchmark_ann=sr_benchmark_ann,
        sr_ann_raw=_finite_float(sr_ann_raw),
        sr_ann_hac=_finite_float(hac.sr_ann),
        eta=_finite_float(hac.eta),
        skewness=_finite_float(hac.skewness),
        kurtosis=_finite_float(hac.kurtosis),
        valid=True,
        missing_reason=None,
    )


# ---------------------------------------------------------------------------
# 2. Time Under Water (TUW) & Drawdown Episode Extractor
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DrawdownEpisode:
    """Single contiguous underwater drawdown spell (supports right-censoring)."""

    start_idx: int
    trough_idx: int
    recovery_idx: int | None
    depth_pct: float
    duration_sessions: int
    time_to_trough_sessions: int
    time_to_recovery_sessions: int | None
    censored: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_idx": self.start_idx,
            "trough_idx": self.trough_idx,
            "recovery_idx": self.recovery_idx,
            "depth_pct": self.depth_pct,
            "duration_sessions": self.duration_sessions,
            "time_to_trough_sessions": self.time_to_trough_sessions,
            "time_to_recovery_sessions": self.time_to_recovery_sessions,
            "censored": self.censored,
        }


@dataclass(frozen=True)
class TimeUnderWaterResult:
    """Complete Time-Under-Water distribution with right-censored ongoing spell tracking."""

    n_obs: int
    max_drawdown_pct: float | None
    max_tuw_sessions: int | None
    max_tuw_years: float | None
    current_tuw_sessions: int | None
    current_underwater: bool
    max_tuw_is_censored: bool
    mean_tuw_sessions: float | None
    median_tuw_sessions: float | None
    p95_tuw_sessions: float | None
    pct_time_underwater: float | None
    n_episodes: int
    top_drawdown_episodes: tuple[DrawdownEpisode, ...]
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": QUANT_MATH_VERSION,
            "n_obs": self.n_obs,
            "max_drawdown_pct": self.max_drawdown_pct,
            "max_tuw_sessions": self.max_tuw_sessions,
            "max_tuw_years": self.max_tuw_years,
            "current_tuw_sessions": self.current_tuw_sessions,
            "current_underwater": self.current_underwater,
            "max_tuw_is_censored": self.max_tuw_is_censored,
            "mean_tuw_sessions": self.mean_tuw_sessions,
            "median_tuw_sessions": self.median_tuw_sessions,
            "p95_tuw_sessions": self.p95_tuw_sessions,
            "pct_time_underwater": self.pct_time_underwater,
            "n_episodes": self.n_episodes,
            "top_drawdown_episodes": [ep.to_dict() for ep in self.top_drawdown_episodes],
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def compute_time_under_water(
    returns: Sequence[float | None] | np.ndarray,
    *,
    top_n: int = 5,
) -> TimeUnderWaterResult:
    """Extract exact underwater spells and Time-Under-Water statistics from daily returns."""
    n_raw = len(returns)
    if top_n < 1:
        return TimeUnderWaterResult(
            n_obs=n_raw,
            max_drawdown_pct=None,
            max_tuw_sessions=None,
            max_tuw_years=None,
            current_tuw_sessions=None,
            current_underwater=False,
            max_tuw_is_censored=False,
            mean_tuw_sessions=None,
            median_tuw_sessions=None,
            p95_tuw_sessions=None,
            pct_time_underwater=None,
            n_episodes=0,
            top_drawdown_episodes=(),
            valid=False,
            missing_reason="invalid_parameter",
        )
    else:
        pass

    arr, err = _to_clean_1d(returns)
    if arr is None or err is not None:
        return TimeUnderWaterResult(
            n_obs=n_raw,
            max_drawdown_pct=None,
            max_tuw_sessions=None,
            max_tuw_years=None,
            current_tuw_sessions=None,
            current_underwater=False,
            max_tuw_is_censored=False,
            mean_tuw_sessions=None,
            median_tuw_sessions=None,
            p95_tuw_sessions=None,
            pct_time_underwater=None,
            n_episodes=0,
            top_drawdown_episodes=(),
            valid=False,
            missing_reason=err or "non_finite_input",
        )
    else:
        pass

    n_obs = int(arr.size)
    if n_obs < 1:
        return TimeUnderWaterResult(
            n_obs=0,
            max_drawdown_pct=None,
            max_tuw_sessions=None,
            max_tuw_years=None,
            current_tuw_sessions=None,
            current_underwater=False,
            max_tuw_is_censored=False,
            mean_tuw_sessions=None,
            median_tuw_sessions=None,
            p95_tuw_sessions=None,
            pct_time_underwater=None,
            n_episodes=0,
            top_drawdown_episodes=(),
            valid=False,
            missing_reason="insufficient_obs",
        )
    else:
        pass

    gross = 1.0 + arr
    if bool(np.any(gross <= 0.0)):
        return TimeUnderWaterResult(
            n_obs=n_obs,
            max_drawdown_pct=None,
            max_tuw_sessions=None,
            max_tuw_years=None,
            current_tuw_sessions=None,
            current_underwater=False,
            max_tuw_is_censored=False,
            mean_tuw_sessions=None,
            median_tuw_sessions=None,
            p95_tuw_sessions=None,
            pct_time_underwater=None,
            n_episodes=0,
            top_drawdown_episodes=(),
            valid=False,
            missing_reason="non_positive_equity",
        )
    else:
        pass

    # Compound in log space to avoid float overflow on very long high-growth paths.
    log_eq = np.cumsum(np.log(gross))
    log_peak = np.maximum(0.0, np.maximum.accumulate(log_eq))
    log_dd = log_eq - log_peak  # <= 0.0
    eps = 1e-12

    episodes: list[DrawdownEpisode] = []
    in_dd = False
    start_idx = 0
    trough_idx = 0
    max_depth_frac = 0.0
    global_max_dd_frac = 0.0
    total_underwater = 0

    for idx in range(n_obs):
        ldd = float(log_dd[idx])
        depth_frac = -math.expm1(ldd)  # 1 - exp(log_eq - log_peak) >= 0
        if depth_frac > global_max_dd_frac:
            global_max_dd_frac = depth_frac
        else:
            pass
        is_uw = depth_frac > eps
        if is_uw:
            total_underwater += 1
            if not in_dd:
                in_dd = True
                start_idx = idx
                trough_idx = idx
                max_depth_frac = depth_frac
            else:
                if depth_frac > max_depth_frac:
                    max_depth_frac = depth_frac
                    trough_idx = idx
                else:
                    pass
        else:
            if in_dd:
                episodes.append(
                    DrawdownEpisode(
                        start_idx=start_idx,
                        trough_idx=trough_idx,
                        recovery_idx=idx,
                        depth_pct=max_depth_frac * 100.0,
                        duration_sessions=idx - start_idx,
                        time_to_trough_sessions=trough_idx - start_idx + 1,
                        time_to_recovery_sessions=idx - trough_idx,
                        censored=False,
                    )
                )
                in_dd = False
                max_depth_frac = 0.0
            else:
                pass

    current_uw = in_dd
    current_tuw = 0
    if in_dd:
        current_tuw = n_obs - start_idx
        episodes.append(
            DrawdownEpisode(
                start_idx=start_idx,
                trough_idx=trough_idx,
                recovery_idx=None,
                depth_pct=max_depth_frac * 100.0,
                duration_sessions=current_tuw,
                time_to_trough_sessions=trough_idx - start_idx + 1,
                time_to_recovery_sessions=None,
                censored=True,
            )
        )
    else:
        pass

    pct_uw = (total_underwater / float(n_obs)) * 100.0
    if not episodes:
        return TimeUnderWaterResult(
            n_obs=n_obs,
            max_drawdown_pct=0.0,
            max_tuw_sessions=0,
            max_tuw_years=0.0,
            current_tuw_sessions=0,
            current_underwater=False,
            max_tuw_is_censored=False,
            mean_tuw_sessions=0.0,
            median_tuw_sessions=0.0,
            p95_tuw_sessions=0.0,
            pct_time_underwater=0.0,
            n_episodes=0,
            top_drawdown_episodes=(),
            valid=True,
            missing_reason=None,
        )
    else:
        pass

    durations = np.asarray([ep.duration_sessions for ep in episodes], dtype=np.float64)
    max_tuw = int(np.max(durations))
    max_censored = any(ep.censored and ep.duration_sessions == max_tuw for ep in episodes)
    ranked = sorted(
        episodes,
        key=lambda ep: (-ep.depth_pct, -ep.duration_sessions, ep.start_idx),
    )[:top_n]
    return TimeUnderWaterResult(
        n_obs=n_obs,
        max_drawdown_pct=global_max_dd_frac * 100.0,
        max_tuw_sessions=max_tuw,
        max_tuw_years=max_tuw / TRADING_DAYS_PER_YEAR,
        current_tuw_sessions=current_tuw,
        current_underwater=current_uw,
        max_tuw_is_censored=max_censored,
        mean_tuw_sessions=float(np.mean(durations)),
        median_tuw_sessions=float(np.median(durations)),
        p95_tuw_sessions=float(np.quantile(durations, 0.95, method="linear")),
        pct_time_underwater=pct_uw,
        n_episodes=len(episodes),
        top_drawdown_episodes=tuple(ranked),
        valid=True,
        missing_reason=None,
    )


# ---------------------------------------------------------------------------
# 3. Historical Empirical VaR & Exact Acerbi-Tasche Discrete ES / CVaR
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VarEsLevelResult:
    """Single-level Historical VaR and Acerbi-Tasche ES (positive loss % convention)."""

    confidence_level: float
    var_loss_pct: float | None
    es_loss_pct: float | None
    tail_obs: int
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "confidence_level": self.confidence_level,
            "var_loss_pct": self.var_loss_pct,
            "es_loss_pct": self.es_loss_pct,
            "tail_obs": self.tail_obs,
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


@dataclass(frozen=True)
class MultiHorizonEsResult:
    """Compounded rolling multi-horizon 95% VaR/ES with explicit non-overlapping count."""

    horizon_sessions: int
    confidence_level: float
    rolling_obs: int
    non_overlapping_windows: int
    var_loss_pct: float | None
    es_loss_pct: float | None
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "horizon_sessions": self.horizon_sessions,
            "confidence_level": self.confidence_level,
            "rolling_obs": self.rolling_obs,
            "non_overlapping_windows": self.non_overlapping_windows,
            "var_loss_pct": self.var_loss_pct,
            "es_loss_pct": self.es_loss_pct,
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


@dataclass(frozen=True)
class VarEsResult:
    """Empirical Historical VaR/ES suite with tail ratio and 5d/21d compounded ES."""

    n_obs: int
    by_level: Mapping[str, VarEsLevelResult]
    var_95_pct: float | None
    es_95_pct: float | None
    var_99_pct: float | None
    es_99_pct: float | None
    tail_ratio: float | None
    es_5d_95: MultiHorizonEsResult | None
    es_21d_95: MultiHorizonEsResult | None
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": QUANT_MATH_VERSION,
            "n_obs": self.n_obs,
            "by_level": {k: v.to_dict() for k, v in self.by_level.items()},
            "var_95_pct": self.var_95_pct,
            "es_95_pct": self.es_95_pct,
            "var_99_pct": self.var_99_pct,
            "es_99_pct": self.es_99_pct,
            "tail_ratio": self.tail_ratio,
            "es_5d_95": self.es_5d_95.to_dict() if self.es_5d_95 is not None else None,
            "es_21d_95": self.es_21d_95.to_dict() if self.es_21d_95 is not None else None,
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def _acerbi_tasche_var_es(
    sorted_returns: np.ndarray,
    confidence_level: float,
    *,
    min_tail_obs: int,
) -> VarEsLevelResult:
    """Exact Acerbi-Tasche (2002) discrete ES guaranteeing `es_loss_pct >= var_loss_pct`."""
    n_obs = int(sorted_returns.size)
    q_tail = 1.0 - confidence_level
    tail_mass = n_obs * q_tail
    k_int = int(math.floor(tail_mass))
    if k_int < min_tail_obs or k_int >= n_obs:
        return VarEsLevelResult(
            confidence_level=confidence_level,
            var_loss_pct=None,
            es_loss_pct=None,
            tail_obs=k_int,
            valid=False,
            missing_reason="insufficient_tail_obs",
        )
    else:
        pass

    var_q = float(np.quantile(sorted_returns, q_tail, method="linear"))
    frac = tail_mass - float(k_int)
    tail_sum = float(np.sum(sorted_returns[:k_int]))
    if frac > 0.0:
        tail_sum += frac * float(sorted_returns[k_int])
    else:
        pass
    es_mean = tail_sum / tail_mass
    return VarEsLevelResult(
        confidence_level=confidence_level,
        var_loss_pct=-var_q * 100.0,
        es_loss_pct=-es_mean * 100.0,
        tail_obs=k_int,
        valid=True,
        missing_reason=None,
    )


def _compute_multi_horizon_es(
    arr: np.ndarray,
    *,
    horizon: int,
    confidence_level: float = 0.95,
    min_tail_obs: int = 5,
) -> MultiHorizonEsResult:
    n_obs = int(arr.size)
    non_overlap = n_obs // horizon
    if n_obs < horizon:
        return MultiHorizonEsResult(
            horizon_sessions=horizon,
            confidence_level=confidence_level,
            rolling_obs=0,
            non_overlapping_windows=0,
            var_loss_pct=None,
            es_loss_pct=None,
            valid=False,
            missing_reason="insufficient_obs",
        )
    else:
        pass

    gross = 1.0 + arr
    if bool(np.any(gross <= 0.0)):
        return MultiHorizonEsResult(
            horizon_sessions=horizon,
            confidence_level=confidence_level,
            rolling_obs=n_obs - horizon + 1,
            non_overlapping_windows=non_overlap,
            var_loss_pct=None,
            es_loss_pct=None,
            valid=False,
            missing_reason="non_positive_equity",
        )
    else:
        pass

    log_g = np.log(gross)
    csum = np.concatenate(([0.0], np.cumsum(log_g)))
    roll_log = csum[horizon:] - csum[:-horizon]
    roll_rets = np.expm1(roll_log)
    roll_sorted = np.sort(roll_rets)
    lvl = _acerbi_tasche_var_es(roll_sorted, confidence_level, min_tail_obs=min_tail_obs)
    return MultiHorizonEsResult(
        horizon_sessions=horizon,
        confidence_level=confidence_level,
        rolling_obs=int(roll_rets.size),
        non_overlapping_windows=non_overlap,
        var_loss_pct=lvl.var_loss_pct,
        es_loss_pct=lvl.es_loss_pct,
        valid=lvl.valid,
        missing_reason=lvl.missing_reason,
    )


def compute_var_es(
    returns: Sequence[float | None] | np.ndarray,
    *,
    levels: Sequence[float] = (0.95, 0.99),
    min_tail_obs: int = 5,
) -> VarEsResult:
    """Compute Historical Empirical VaR, exact Acerbi-Tasche ES/CVaR, tail ratio, and 5d/21d ES."""
    n_raw = len(returns)
    if (
        not levels
        or min_tail_obs < 1
        or any((not math.isfinite(lv) or lv <= 0.5 or lv >= 1.0) for lv in levels)
    ):
        return VarEsResult(
            n_obs=n_raw,
            by_level={},
            var_95_pct=None,
            es_95_pct=None,
            var_99_pct=None,
            es_99_pct=None,
            tail_ratio=None,
            es_5d_95=None,
            es_21d_95=None,
            valid=False,
            missing_reason="invalid_parameter",
        )
    else:
        pass

    arr, err = _to_clean_1d(returns)
    if arr is None or err is not None:
        return VarEsResult(
            n_obs=n_raw,
            by_level={},
            var_95_pct=None,
            es_95_pct=None,
            var_99_pct=None,
            es_99_pct=None,
            tail_ratio=None,
            es_5d_95=None,
            es_21d_95=None,
            valid=False,
            missing_reason=err or "non_finite_input",
        )
    else:
        pass

    n_obs = int(arr.size)
    if n_obs < 1:
        return VarEsResult(
            n_obs=0,
            by_level={},
            var_95_pct=None,
            es_95_pct=None,
            var_99_pct=None,
            es_99_pct=None,
            tail_ratio=None,
            es_5d_95=None,
            es_21d_95=None,
            valid=False,
            missing_reason="insufficient_obs",
        )
    else:
        pass

    sorted_r = np.sort(arr)
    by_level: dict[str, VarEsLevelResult] = {}
    for lv in levels:
        key = f"{lv:g}"
        by_level[key] = _acerbi_tasche_var_es(sorted_r, float(lv), min_tail_obs=min_tail_obs)

    tail_ratio: float | None = None
    if n_obs >= 20:
        p95 = float(np.quantile(sorted_r, 0.95, method="linear"))
        p05 = float(np.quantile(sorted_r, 0.05, method="linear"))
        if p05 < -1e-12 and p95 > 0.0:
            tail_ratio = _finite_float(p95 / abs(p05))
        else:
            pass
    else:
        pass

    es_5d = _compute_multi_horizon_es(
        arr, horizon=5, confidence_level=0.95, min_tail_obs=min_tail_obs
    )
    es_21d = _compute_multi_horizon_es(
        arr, horizon=21, confidence_level=0.95, min_tail_obs=min_tail_obs
    )

    lvl_95 = by_level.get("0.95")
    lvl_99 = by_level.get("0.99")
    any_valid = any(item.valid for item in by_level.values())
    return VarEsResult(
        n_obs=n_obs,
        by_level=by_level,
        var_95_pct=lvl_95.var_loss_pct if lvl_95 is not None else None,
        es_95_pct=lvl_95.es_loss_pct if lvl_95 is not None else None,
        var_99_pct=lvl_99.var_loss_pct if lvl_99 is not None else None,
        es_99_pct=lvl_99.es_loss_pct if lvl_99 is not None else None,
        tail_ratio=tail_ratio,
        es_5d_95=es_5d,
        es_21d_95=es_21d,
        valid=any_valid,
        missing_reason=None if any_valid else "insufficient_tail_obs",
    )


# ---------------------------------------------------------------------------
# 4. Multi-Factor OLS Attribution with Newey-West Bartlett HAC SE
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FactorBetaResult:
    """Single-factor OLS slope, Newey-West HAC inference, OLS t-stat, and VIF."""

    name: str
    beta: float
    se_hac: float | None
    t_stat_hac: float | None
    p_value_hac: float | None
    se_ols: float | None
    t_stat_ols: float | None
    vif: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "beta": self.beta,
            "se_hac": self.se_hac,
            "t_stat_hac": self.t_stat_hac,
            "p_value_hac": self.p_value_hac,
            "se_ols": self.se_ols,
            "t_stat_ols": self.t_stat_ols,
            "vif": self.vif,
        }


@dataclass(frozen=True)
class FactorOlsResult:
    """Factor attribution OLS with Newey-West Bartlett HAC covariance and Information Ratio."""

    n_obs: int
    n_factors: int
    dof: int
    hac_lag: int
    condition_number: float | None
    alpha_daily: float | None
    alpha_ann_pct: float | None
    alpha_se_hac: float | None
    alpha_t_stat_hac: float | None
    alpha_p_value_hac: float | None
    alpha_t_stat_ols: float | None
    factors: Mapping[str, FactorBetaResult]
    r_squared: float | None
    adj_r_squared: float | None
    tracking_error_ann_pct: float | None
    information_ratio_ann: float | None
    information_ratio_hac: float | None
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": QUANT_MATH_VERSION,
            "n_obs": self.n_obs,
            "n_factors": self.n_factors,
            "dof": self.dof,
            "hac_lag": self.hac_lag,
            "condition_number": self.condition_number,
            "alpha_daily": self.alpha_daily,
            "alpha_ann_pct": self.alpha_ann_pct,
            "alpha_se_hac": self.alpha_se_hac,
            "alpha_t_stat_hac": self.alpha_t_stat_hac,
            "alpha_p_value_hac": self.alpha_p_value_hac,
            "alpha_t_stat_ols": self.alpha_t_stat_ols,
            "factors": {k: v.to_dict() for k, v in self.factors.items()},
            "r_squared": self.r_squared,
            "adj_r_squared": self.adj_r_squared,
            "tracking_error_ann_pct": self.tracking_error_ann_pct,
            "information_ratio_ann": self.information_ratio_ann,
            "information_ratio_hac": self.information_ratio_hac,
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def _fail_factor_ols(
    n_obs: int,
    n_factors: int,
    reason: MissingReason,
    *,
    cond: float | None = None,
) -> FactorOlsResult:
    return FactorOlsResult(
        n_obs=n_obs,
        n_factors=n_factors,
        dof=max(0, n_obs - n_factors - 1),
        hac_lag=_bartlett_lag(n_obs),
        condition_number=cond,
        alpha_daily=None,
        alpha_ann_pct=None,
        alpha_se_hac=None,
        alpha_t_stat_hac=None,
        alpha_p_value_hac=None,
        alpha_t_stat_ols=None,
        factors={},
        r_squared=None,
        adj_r_squared=None,
        tracking_error_ann_pct=None,
        information_ratio_ann=None,
        information_ratio_hac=None,
        valid=False,
        missing_reason=reason,
    )


def _compute_factor_vifs(f_mat: np.ndarray) -> list[float | None]:
    k = f_mat.shape[1]
    if k == 1:
        return [1.0]
    else:
        pass
    f_centered = f_mat - np.mean(f_mat, axis=0, keepdims=True)
    cov_f = (f_centered.T @ f_centered) / float(f_mat.shape[0])
    corr_f, err = _cov_to_corr(cov_f)
    if corr_f is None or err is not None:
        return [None] * k
    else:
        pass
    cond_c = _safe_cond_from_svd(corr_f)
    if cond_c is None or cond_c >= 1e8:
        return [None] * k
    else:
        inv_c = linalg.inv(corr_f)
        return [_finite_float(max(1.0, float(inv_c[j, j]))) for j in range(k)]


def compute_factor_ols(
    strategy_excess: Sequence[float | None] | np.ndarray,
    factor_returns_by_name: Mapping[str, Sequence[float | None] | np.ndarray],
    *,
    max_condition_number: float = 1e8,
    hac_lag: int | None = None,
) -> FactorOlsResult:
    """Fit factor attribution OLS via SVD with Newey-West Bartlett HAC inference and IR."""
    n_raw = len(strategy_excess)
    factor_names = sorted(factor_returns_by_name.keys())
    k_factors = len(factor_names)
    if (
        k_factors < 1
        or any(not name.strip() for name in factor_names)
        or not math.isfinite(max_condition_number)
        or max_condition_number <= 1.0
    ):
        return _fail_factor_ols(n_raw, k_factors, "invalid_parameter")
    else:
        pass

    y, y_err = _to_clean_1d(strategy_excess)
    if y is None or y_err is not None:
        return _fail_factor_ols(n_raw, k_factors, y_err or "non_finite_input")
    else:
        pass

    n_obs = int(y.size)
    min_obs = max(30, k_factors + 10)
    if n_obs < min_obs:
        return _fail_factor_ols(n_obs, k_factors, "insufficient_obs")
    else:
        pass

    factor_cols: list[np.ndarray] = []
    for name in factor_names:
        col, col_err = _to_clean_1d(factor_returns_by_name[name])
        if col is None or col_err is not None:
            return _fail_factor_ols(n_obs, k_factors, col_err or "non_finite_input")
        else:
            pass
        if int(col.size) != n_obs:
            return _fail_factor_ols(n_obs, k_factors, "length_mismatch")
        else:
            pass
        if float(np.std(col)) <= 1e-12:
            return _fail_factor_ols(n_obs, k_factors, "degenerate_variance")
        else:
            pass
        factor_cols.append(col)

    f_mat = np.column_stack(factor_cols)
    x_mat = np.column_stack([np.ones(n_obs, dtype=np.float64), f_mat])
    cond_x = _safe_cond_from_svd(x_mat)
    if cond_x is None or cond_x >= max_condition_number:
        return _fail_factor_ols(n_obs, k_factors, "collinear_factors", cond=cond_x)
    else:
        pass

    # SVD-based OLS + (X^T X)^(-1) = V * S^(-2) * V^T without squaring condition number.
    theta, _, rank, _ = linalg.lstsq(x_mat, y)
    if int(rank) < k_factors + 1 or not bool(np.all(np.isfinite(theta))):
        return _fail_factor_ols(n_obs, k_factors, "collinear_factors", cond=cond_x)
    else:
        pass

    _, svals, vt = linalg.svd(x_mat, full_matrices=False)
    if float(svals[-1]) <= 1e-12:
        return _fail_factor_ols(n_obs, k_factors, "collinear_factors", cond=cond_x)
    else:
        pass
    xtx_inv = (vt.T / (svals * svals)) @ vt

    resid = y - x_mat @ theta
    dof = n_obs - (k_factors + 1)
    y_centered = y - float(np.mean(y))
    tss = float(np.dot(y_centered, y_centered))
    if tss <= 1e-18:
        return _fail_factor_ols(n_obs, k_factors, "degenerate_variance", cond=cond_x)
    else:
        pass
    rss = float(np.dot(resid, resid))
    r_sq = max(0.0, min(1.0, 1.0 - rss / tss))
    adj_r_sq = 1.0 - (1.0 - r_sq) * (float(n_obs - 1) / float(dof))

    sigma2_ols = rss / float(dof)
    cov_ols = sigma2_ols * xtx_inv
    se_ols = np.sqrt(np.maximum(0.0, np.diag(cov_ols)))

    # Newey-West Bartlett HAC covariance matrix (caller-specified lag or Bartlett lag L).
    if hac_lag is not None:
        lag_l = max(0, min(int(hac_lag), max(0, n_obs - 2)))
    else:
        lag_l = _bartlett_lag(n_obs)
    z_mat = x_mat * resid[:, np.newaxis]
    meat = z_mat.T @ z_mat
    max_ell = min(lag_l, n_obs - 1)
    denom_w = float(lag_l + 1)
    for ell in range(1, max_ell + 1):
        w_ell = 1.0 - float(ell) / denom_w
        gamma_ell = z_mat[ell:].T @ z_mat[:-ell]
        meat = meat + w_ell * (gamma_ell + gamma_ell.T)
    dof_scale = float(n_obs) / float(dof)
    cov_hac = dof_scale * (xtx_inv @ meat @ xtx_inv)
    se_hac = np.sqrt(np.maximum(0.0, np.diag(cov_hac)))

    alpha_d = float(theta[0])
    alpha_ann_pct = alpha_d * TRADING_DAYS_PER_YEAR * 100.0
    a_se_hac = _finite_float(se_hac[0])
    a_se_ols = _finite_float(se_ols[0])
    if a_se_hac is not None and a_se_hac > 1e-15:
        a_t_hac: float | None = _finite_float(alpha_d / a_se_hac)
        a_p_hac: float | None = (
            _finite_float(2.0 * float(stats.t.sf(abs(a_t_hac), df=dof)))
            if a_t_hac is not None
            else None
        )
    else:
        a_t_hac = None
        a_p_hac = None
    if a_se_ols is not None and a_se_ols > 1e-15:
        a_t_ols: float | None = _finite_float(alpha_d / a_se_ols)
    else:
        a_t_ols = None

    vifs = _compute_factor_vifs(f_mat)
    factors_out: dict[str, FactorBetaResult] = {}
    for idx, name in enumerate(factor_names):
        col_i = idx + 1
        beta_v = float(theta[col_i])
        b_se_hac = _finite_float(se_hac[col_i])
        b_se_ols = _finite_float(se_ols[col_i])
        if b_se_hac is not None and b_se_hac > 1e-15:
            b_t_hac: float | None = _finite_float(beta_v / b_se_hac)
            b_p_hac: float | None = (
                _finite_float(2.0 * float(stats.t.sf(abs(b_t_hac), df=dof)))
                if b_t_hac is not None
                else None
            )
        else:
            b_t_hac = None
            b_p_hac = None
        if b_se_ols is not None and b_se_ols > 1e-15:
            b_t_ols: float | None = _finite_float(beta_v / b_se_ols)
        else:
            b_t_ols = None
        factors_out[name] = FactorBetaResult(
            name=name,
            beta=beta_v,
            se_hac=b_se_hac,
            t_stat_hac=b_t_hac,
            p_value_hac=b_p_hac,
            se_ols=b_se_ols,
            t_stat_ols=b_t_ols,
            vif=vifs[idx],
        )

    te_daily = float(np.std(resid, ddof=1))
    te_ann_pct = te_daily * SQRT_252 * 100.0
    if te_daily > 1e-15:
        ir_ann: float | None = _finite_float((alpha_d / te_daily) * SQRT_252)
    else:
        ir_ann = None

    # Bartlett HAC Information Ratio on regression residuals.
    res_centered = resid - float(np.mean(resid))
    gamma0_r = float(np.dot(res_centered, res_centered)) / float(n_obs)
    if gamma0_r > 1e-18:
        eta_sum = 0.0
        inv_tg0 = 1.0 / (float(n_obs) * gamma0_r)
        for ell in range(1, max_ell + 1):
            rho_ell = float(np.dot(res_centered[ell:], res_centered[:-ell])) * inv_tg0
            eta_sum += (1.0 - float(ell) / denom_w) * rho_ell
        eta_r = 1.0 + 2.0 * eta_sum
        if math.isfinite(eta_r) and eta_r > 1e-12:
            ir_hac: float | None = _finite_float((alpha_d / math.sqrt(gamma0_r * eta_r)) * SQRT_252)
        else:
            ir_hac = None
    else:
        ir_hac = None

    return FactorOlsResult(
        n_obs=n_obs,
        n_factors=k_factors,
        dof=dof,
        hac_lag=lag_l,
        condition_number=cond_x,
        alpha_daily=alpha_d,
        alpha_ann_pct=_finite_float(alpha_ann_pct),
        alpha_se_hac=a_se_hac,
        alpha_t_stat_hac=a_t_hac,
        alpha_p_value_hac=a_p_hac,
        alpha_t_stat_ols=a_t_ols,
        factors=factors_out,
        r_squared=_finite_float(r_sq),
        adj_r_squared=_finite_float(adj_r_sq),
        tracking_error_ann_pct=_finite_float(te_ann_pct),
        information_ratio_ann=ir_ann,
        information_ratio_hac=ir_hac,
        valid=True,
        missing_reason=None,
    )


# ---------------------------------------------------------------------------
# 5. Volatility Drag / Variance Drain Decomposition
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VolatilityDragResult:
    """Exact arithmetic vs geometric compounding drag decomposition (`0.5 * sigma^2` + crash)."""

    n_obs: int
    arith_ann_pct: float | None
    geom_cagr_pct: float | None
    log_growth_ann_pct: float | None
    ann_vol_pct: float | None
    approx_vol_drag_pct: float | None
    exact_drag_pct: float | None
    exact_log_drag_pct: float | None
    higher_moment_crash_drag_pct: float | None
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": QUANT_MATH_VERSION,
            "n_obs": self.n_obs,
            "arith_ann_pct": self.arith_ann_pct,
            "geom_cagr_pct": self.geom_cagr_pct,
            "log_growth_ann_pct": self.log_growth_ann_pct,
            "ann_vol_pct": self.ann_vol_pct,
            "approx_vol_drag_pct": self.approx_vol_drag_pct,
            "exact_drag_pct": self.exact_drag_pct,
            "exact_log_drag_pct": self.exact_log_drag_pct,
            "higher_moment_crash_drag_pct": self.higher_moment_crash_drag_pct,
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def compute_volatility_drag(
    returns: Sequence[float | None] | np.ndarray,
) -> VolatilityDragResult:
    """Decompose arithmetic vs geometric return drag into `0.5 * sigma^2` and higher moments."""
    n_raw = len(returns)
    arr, err = _to_clean_1d(returns)
    if arr is None or err is not None:
        return VolatilityDragResult(
            n_obs=n_raw,
            arith_ann_pct=None,
            geom_cagr_pct=None,
            log_growth_ann_pct=None,
            ann_vol_pct=None,
            approx_vol_drag_pct=None,
            exact_drag_pct=None,
            exact_log_drag_pct=None,
            higher_moment_crash_drag_pct=None,
            valid=False,
            missing_reason=err or "non_finite_input",
        )
    else:
        pass

    n_obs = int(arr.size)
    if n_obs < 2:
        return VolatilityDragResult(
            n_obs=n_obs,
            arith_ann_pct=None,
            geom_cagr_pct=None,
            log_growth_ann_pct=None,
            ann_vol_pct=None,
            approx_vol_drag_pct=None,
            exact_drag_pct=None,
            exact_log_drag_pct=None,
            higher_moment_crash_drag_pct=None,
            valid=False,
            missing_reason="insufficient_obs",
        )
    else:
        pass

    if bool(np.any(1.0 + arr <= 0.0)):
        return VolatilityDragResult(
            n_obs=n_obs,
            arith_ann_pct=None,
            geom_cagr_pct=None,
            log_growth_ann_pct=None,
            ann_vol_pct=None,
            approx_vol_drag_pct=None,
            exact_drag_pct=None,
            exact_log_drag_pct=None,
            higher_moment_crash_drag_pct=None,
            valid=False,
            missing_reason="non_positive_equity",
        )
    else:
        pass

    arith_ann_pct = float(np.mean(arr)) * TRADING_DAYS_PER_YEAR * 100.0
    log_mean = float(np.mean(np.log1p(arr)))
    log_growth_ann = log_mean * TRADING_DAYS_PER_YEAR
    log_growth_ann_pct = log_growth_ann * 100.0
    geom_cagr_pct = math.expm1(log_growth_ann) * 100.0
    ann_var = float(np.var(arr, ddof=1)) * TRADING_DAYS_PER_YEAR
    ann_vol_pct = math.sqrt(max(0.0, ann_var)) * 100.0
    approx_vol_drag_pct = 0.5 * ann_var * 100.0
    exact_drag_pct = arith_ann_pct - geom_cagr_pct
    exact_log_drag_pct = arith_ann_pct - log_growth_ann_pct
    crash_drag_pct = exact_log_drag_pct - approx_vol_drag_pct
    return VolatilityDragResult(
        n_obs=n_obs,
        arith_ann_pct=_finite_float(arith_ann_pct),
        geom_cagr_pct=_finite_float(geom_cagr_pct),
        log_growth_ann_pct=_finite_float(log_growth_ann_pct),
        ann_vol_pct=_finite_float(ann_vol_pct),
        approx_vol_drag_pct=_finite_float(approx_vol_drag_pct),
        exact_drag_pct=_finite_float(exact_drag_pct),
        exact_log_drag_pct=_finite_float(exact_log_drag_pct),
        higher_moment_crash_drag_pct=_finite_float(crash_drag_pct),
        valid=True,
        missing_reason=None,
    )


# ---------------------------------------------------------------------------
# 6. Analytical Ledoit-Wolf Shrinkage Covariance (+ Causal Rolling Wrapper)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LedoitWolfCovResult:
    """Analytical Ledoit-Wolf (2004) shrunk annualized covariance and correlation matrices."""

    symbols: tuple[str, ...]
    target: ShrinkageTarget
    n_obs: int
    n_assets: int
    shrinkage_delta: float | None
    cov_ann: tuple[tuple[float, ...], ...] | None
    corr: tuple[tuple[float, ...], ...] | None
    cond_sample: float | None
    cond_shrunk: float | None
    min_eig_shrunk: float | None
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": QUANT_MATH_VERSION,
            "symbols": list(self.symbols),
            "target": self.target,
            "n_obs": self.n_obs,
            "n_assets": self.n_assets,
            "shrinkage_delta": self.shrinkage_delta,
            "cov_ann": _matrix_to_lists(self.cov_ann),
            "corr": _matrix_to_lists(self.corr),
            "cond_sample": self.cond_sample,
            "cond_shrunk": self.cond_shrunk,
            "min_eig_shrunk": self.min_eig_shrunk,
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def _fail_lw(
    symbols: tuple[str, ...],
    target: ShrinkageTarget,
    n_obs: int,
    reason: MissingReason,
) -> LedoitWolfCovResult:
    return LedoitWolfCovResult(
        symbols=symbols,
        target=target,
        n_obs=n_obs,
        n_assets=len(symbols),
        shrinkage_delta=None,
        cov_ann=None,
        corr=None,
        cond_sample=None,
        cond_shrunk=None,
        min_eig_shrunk=None,
        valid=False,
        missing_reason=reason,
    )


def compute_ledoit_wolf_cov(
    returns_2d: Sequence[Sequence[float | None]] | np.ndarray,
    symbols: Sequence[str],
    *,
    target: ShrinkageTarget = "scaled_identity",
) -> LedoitWolfCovResult:
    """Compute exact analytical Ledoit-Wolf (2004) optimal shrinkage covariance.

    Supports both `scaled_identity` (Ledoit-Wolf 2004a JMVA) and `constant_corr`
    (Ledoit-Wolf 2004b JPM). Outputs annualized covariance (`252 * Sigma_LW`) and correlation.
    """
    sym_raw = tuple(s.strip() for s in symbols)
    if target not in ("scaled_identity", "constant_corr"):
        return _fail_lw(sym_raw, "scaled_identity", len(returns_2d), "invalid_parameter")
    else:
        pass

    arr, sym_tuple, err = _to_clean_2d(returns_2d, symbols)
    if arr is None or err is not None:
        return _fail_lw(sym_tuple, target, len(returns_2d), err or "non_finite_input")
    else:
        pass

    n_obs, n_assets = arr.shape
    if n_assets < 2:
        return _fail_lw(sym_tuple, target, n_obs, "invalid_parameter")
    else:
        pass
    if n_obs < 20:
        return _fail_lw(sym_tuple, target, n_obs, "insufficient_obs")
    else:
        pass

    x_mat = arr - np.mean(arr, axis=0, keepdims=True)
    sample_cov = (x_mat.T @ x_mat) / float(n_obs)
    sample_cov += sample_cov.T
    sample_cov *= 0.5
    if target == "scaled_identity":
        row_norm_sq = np.einsum("ij,ij->i", x_mat, x_mat)
        mean_norm4 = float(np.dot(row_norm_sq, row_norm_sq)) / float(n_obs)
        return _finish_lw_from_sample_cov(
            sample_cov,
            sym_tuple,
            n_obs,
            target,
            mean_norm4=mean_norm4,
        )
    else:
        return _finish_lw_from_sample_cov(
            sample_cov,
            sym_tuple,
            n_obs,
            target,
            x_mat=x_mat,
        )


def _sanitize_single_row(
    row: Any,
    n_assets: int,
) -> tuple[np.ndarray | None, MissingReason | None]:
    """Validate and convert ONE return row strictly causally (never inspects other rows)."""
    if isinstance(row, np.ndarray):
        if row.ndim != 1 or row.shape[0] != n_assets:
            return None, "length_mismatch"
        else:
            pass
        if row.dtype == bool:
            return None, "non_finite_input"
        else:
            pass
        if row.dtype != object:
            arr = np.asarray(row, dtype=np.float64)
            if not bool(np.all(np.isfinite(arr))):
                return None, "non_finite_input"
            else:
                return arr, None
        else:
            seq: Sequence[Any] = row.tolist()
    else:
        if len(row) != n_assets:
            return None, "length_mismatch"
        else:
            pass
        seq = row

    clean: list[float] = []
    for item in seq:
        if item is None or isinstance(item, bool):
            return None, "non_finite_input"
        else:
            pass
        try:
            fval = float(item)
        except (TypeError, ValueError):
            return None, "non_finite_input"
        if not math.isfinite(fval):
            return None, "non_finite_input"
        else:
            clean.append(fval)
    return np.asarray(clean, dtype=np.float64), None


def _finish_lw_from_sample_cov(
    sample_cov: np.ndarray,
    sym_tuple: tuple[str, ...],
    n_obs: int,
    target: ShrinkageTarget,
    *,
    mean_norm4: float | None = None,
    x_mat: np.ndarray | None = None,
) -> LedoitWolfCovResult:
    """Complete Ledoit-Wolf shrinkage, correlation, and conditioning from `sample_cov`."""
    n_assets = len(sym_tuple)
    diag_s = np.diagonal(sample_cov)
    if float(diag_s.max()) <= 1e-18:
        return _fail_lw(sym_tuple, target, n_obs, "degenerate_variance")
    else:
        pass

    sample_eigs = np.linalg.eigvalsh(sample_cov)
    sample_eigs_ann = sample_eigs * TRADING_DAYS_PER_YEAR
    cond_sample = _safe_cond_from_eigvals(sample_eigs_ann)

    if target == "scaled_identity":
        mu = float(diag_s.sum()) / float(n_assets)
        s_frob_sq = float(np.einsum("ij,ij->", sample_cov, sample_cov))
        # Exact identity: ||S - mu I||_F^2 = ||S||_F^2 - n * mu^2 (since tr(S) = n * mu).
        d_sq = max(0.0, s_frob_sq - float(n_assets) * mu * mu) / float(n_assets)
        assert mean_norm4 is not None
        b_bar_sq = max(0.0, (mean_norm4 - s_frob_sq) / (float(n_obs) * float(n_assets)))
        if d_sq <= 1e-24:
            delta = 0.0
        else:
            b_sq = min(b_bar_sq, d_sq)
            delta = max(0.0, min(1.0, b_sq / d_sq))

        shrunk_ann = ((1.0 - delta) * TRADING_DAYS_PER_YEAR) * sample_cov
        shrunk_ann.flat[:: n_assets + 1] += delta * mu * TRADING_DAYS_PER_YEAR
        corr_mat, corr_err = _cov_to_corr(shrunk_ann)
        if corr_mat is None or corr_err is not None:
            return _fail_lw(sym_tuple, target, n_obs, corr_err or "singular_matrix")
        else:
            pass
        # Exact spectrum shift: eig((1 - d) S + d mu I) = (1 - d) eig(S) + d mu.
        shrunk_eigs_ann = (1.0 - delta) * sample_eigs_ann + (delta * mu * TRADING_DAYS_PER_YEAR)
        min_eig = _finite_float(shrunk_eigs_ann[0])
        cond_shrunk = _safe_cond_from_eigvals(shrunk_eigs_ann)
    else:
        if bool((diag_s <= 1e-18).any()):
            return _fail_lw(sym_tuple, target, n_obs, "degenerate_variance")
        else:
            pass
        assert x_mat is not None
        stds = np.sqrt(diag_s)
        outer_stds = stds[:, np.newaxis] * stds[np.newaxis, :]
        sample_corr = sample_cov / outer_stds
        r_bar = float(sample_corr.sum() - float(n_assets)) / float(n_assets * (n_assets - 1))
        target_mat = r_bar * outer_stds
        np.fill_diagonal(target_mat, diag_s)

        y_sq = x_mat * x_mat
        pi_mat = (y_sq.T @ y_sq) / float(n_obs) - sample_cov * sample_cov
        pi_hat = float(pi_mat.sum())

        theta_mat = ((x_mat * y_sq).T @ x_mat) / float(n_obs) - diag_s[:, np.newaxis] * sample_cov
        ratio_mat = (1.0 / stds)[:, np.newaxis] * stds[np.newaxis, :]
        rho_off_mat = ratio_mat * theta_mat + (ratio_mat.T) * (theta_mat.T)
        np.fill_diagonal(rho_off_mat, 0.0)
        rho_hat = float(np.diagonal(pi_mat).sum()) + 0.5 * r_bar * float(rho_off_mat.sum())

        diff = target_mat - sample_cov
        gamma_hat = float(np.einsum("ij,ij->", diff, diff))
        if gamma_hat <= 1e-24:
            delta = 0.0
        else:
            kappa = (pi_hat - rho_hat) / gamma_hat
            delta = max(0.0, min(1.0, kappa / float(n_obs)))

        shrunk = (1.0 - delta) * sample_cov + delta * target_mat
        shrunk += shrunk.T
        shrunk *= 0.5
        shrunk_ann = shrunk * TRADING_DAYS_PER_YEAR
        corr_mat, corr_err = _cov_to_corr(shrunk_ann)
        if corr_mat is None or corr_err is not None:
            return _fail_lw(sym_tuple, target, n_obs, corr_err or "singular_matrix")
        else:
            pass
        shrunk_eigs_ann = np.linalg.eigvalsh(shrunk_ann)
        min_eig = _finite_float(shrunk_eigs_ann[0])
        cond_shrunk = _safe_cond_from_eigvals(shrunk_eigs_ann)

    return LedoitWolfCovResult(
        symbols=sym_tuple,
        target=target,
        n_obs=n_obs,
        n_assets=n_assets,
        shrinkage_delta=_finite_float(delta),
        cov_ann=_matrix_to_tuples(shrunk_ann),
        corr=_matrix_to_tuples(corr_mat),
        cond_sample=cond_sample,
        cond_shrunk=cond_shrunk,
        min_eig_shrunk=min_eig,
        valid=True,
        missing_reason=None,
    )


def rolling_ledoit_wolf_cov(
    returns_2d: Sequence[Sequence[float | None]] | np.ndarray,
    symbols: Sequence[str],
    *,
    window: int = 126,
    target: ShrinkageTarget = "scaled_identity",
) -> tuple[LedoitWolfCovResult | None, ...]:
    """Strictly causal rolling Ledoit-Wolf covariance (`t` reads ONLY `[t - window + 1 .. t]`).

    Uses O(N^2) rank-1 sliding covariance updates with periodic re-anchoring and single-spectrum
    eigenvalue shifts (`scaled_identity`) while never inspecting any row `> t`, guaranteeing
    exact bitwise invariance under arbitrary future mutation, NaN injection, or truncation.
    """
    if window < 20:
        raise ValueError(f"rolling_ledoit_wolf_cov requires window >= 20, got {window}")
    else:
        pass
    n_total = len(returns_2d)
    out: list[LedoitWolfCovResult | None] = [None] * n_total
    if n_total < window:
        return tuple(out)
    else:
        pass

    sym_tuple = tuple(s.strip() for s in symbols)
    if target not in ("scaled_identity", "constant_corr"):
        for idx in range(window - 1, n_total):
            out[idx] = _fail_lw(sym_tuple, "scaled_identity", window, "invalid_parameter")
        return tuple(out)
    else:
        pass
    if len(sym_tuple) < 2 or any(not s for s in sym_tuple) or len(set(sym_tuple)) != len(sym_tuple):
        for idx in range(window - 1, n_total):
            out[idx] = _fail_lw(sym_tuple, target, window, "invalid_parameter")
        return tuple(out)
    else:
        pass

    n_assets = len(sym_tuple)
    if isinstance(returns_2d, np.ndarray) and (
        returns_2d.ndim != 2 or returns_2d.shape[1] != n_assets
    ):
        for idx in range(window - 1, n_total):
            out[idx] = _fail_lw(sym_tuple, target, window, "length_mismatch")
        return tuple(out)
    else:
        pass

    is_fast_nd = (
        isinstance(returns_2d, np.ndarray)
        and returns_2d.dtype != bool
        and returns_2d.dtype != object
    )
    inv_w = 1.0 / float(window)
    reanchor_period = 128

    # Circular ring buffers storing strictly past/current rows `[0 .. idx]`.
    win_buf = np.zeros((window, n_assets), dtype=np.float64)
    r2_buf = np.zeros(window, dtype=np.float64)
    err_ring: list[MissingReason | None] = [None] * window
    bad_count = 0
    sum_x = np.zeros(n_assets, dtype=np.float64)
    s_xx = np.zeros((n_assets, n_assets), dtype=np.float64)
    valid_streak = 0
    outer_tmp = np.empty((n_assets, n_assets), dtype=np.float64)

    for idx in range(n_total):
        slot = idx % window
        if idx >= window:
            old_err = err_ring[slot]
            if old_err is not None:
                bad_count -= 1
            else:
                old_row = win_buf[slot]
                sum_x -= old_row
                np.multiply(old_row[:, np.newaxis], old_row[np.newaxis, :], out=outer_tmp)
                s_xx -= outer_tmp
        else:
            pass

        if is_fast_nd:
            raw_r = np.asarray(returns_2d[idx], dtype=np.float64)
            if bool(np.isfinite(raw_r).all()):
                cur_row: np.ndarray | None = raw_r
                cur_err: MissingReason | None = None
            else:
                cur_row = None
                cur_err = "non_finite_input"
        else:
            cur_row, cur_err = _sanitize_single_row(returns_2d[idx], n_assets)

        err_ring[slot] = cur_err
        if cur_err is not None or cur_row is None:
            bad_count += 1
            win_buf[slot].fill(0.0)
            r2_buf[slot] = 0.0
            valid_streak = 0
        else:
            win_buf[slot] = cur_row
            r2_buf[slot] = float(np.dot(cur_row, cur_row))
            sum_x += cur_row
            np.multiply(cur_row[:, np.newaxis], cur_row[np.newaxis, :], out=outer_tmp)
            s_xx += outer_tmp
            valid_streak += 1

        if idx < window - 1:
            continue
        else:
            pass

        if bad_count > 0:
            # Match exact first-row error precedence of `compute_ledoit_wolf_cov(win_slice)`.
            first_err: MissingReason = "non_finite_input"
            for off in range(window):
                e_slot = err_ring[(idx - window + 1 + off) % window]
                if e_slot is not None:
                    first_err = e_slot
                    break
                else:
                    pass
            out[idx] = _fail_lw(sym_tuple, target, window, first_err)
            continue
        else:
            pass

        # Periodic re-anchoring every `reanchor_period` valid steps keeps drift < 1e-13.
        if valid_streak == window or (valid_streak % reanchor_period == 0):
            sum_x = np.sum(win_buf, axis=0)
            s_xx = win_buf.T @ win_buf
        else:
            pass

        mu_x = sum_x * inv_w
        np.multiply(mu_x[:, np.newaxis], mu_x[np.newaxis, :], out=outer_tmp)
        sample_cov = s_xx * inv_w - outer_tmp
        sample_cov += sample_cov.T
        sample_cov *= 0.5

        if target == "scaled_identity":
            # Exact identity: ||x_t - mu||^2 = ||x_t||^2 - 2 (x_t . mu) + ||mu||^2.
            x_dot_mu = win_buf @ mu_x
            mu_norm_sq = float(np.dot(mu_x, mu_x))
            norm_sq = r2_buf - 2.0 * x_dot_mu + mu_norm_sq
            mean_norm4 = float(np.dot(norm_sq, norm_sq)) * inv_w
            out[idx] = _finish_lw_from_sample_cov(
                sample_cov,
                sym_tuple,
                window,
                target,
                mean_norm4=mean_norm4,
            )
        else:
            x_mat = win_buf - mu_x[np.newaxis, :]
            out[idx] = _finish_lw_from_sample_cov(
                sample_cov,
                sym_tuple,
                window,
                target,
                x_mat=x_mat,
            )
    return tuple(out)


# ---------------------------------------------------------------------------
# 7. PCA Explained Variance, Effective Independent Bets & Absorption Ratio
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PcaComponentLoadings:
    """Single principal component summary with deterministic-sign loadings by symbol."""

    component_index: int
    eigenvalue: float
    explained_variance_pct: float
    loadings: Mapping[str, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "component_index": self.component_index,
            "eigenvalue": self.eigenvalue,
            "explained_variance_pct": self.explained_variance_pct,
            "loadings": dict(self.loadings),
        }


@dataclass(frozen=True)
class PcaProfileResult:
    """PCA spectral profile, Effective Independent Bets (PR & Meucci), and MP noise edge."""

    symbols: tuple[str, ...]
    n_obs: int
    n_assets: int
    use_ledoit_wolf: bool
    shrinkage_delta: float | None
    eigenvalues: tuple[float, ...]
    explained_variance_ratios: tuple[float, ...]
    pc1_explained_pct: float | None
    top3_explained_pct: float | None
    n_eff_pr: float | None
    n_eff_shannon: float | None
    portfolio_n_eff: float | None
    absorption_ratio: float | None
    absorption_top_k: int
    lambda_plus: float | None
    n_signal_components: int | None
    top_loadings: tuple[PcaComponentLoadings, ...]
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": QUANT_MATH_VERSION,
            "symbols": list(self.symbols),
            "n_obs": self.n_obs,
            "n_assets": self.n_assets,
            "use_ledoit_wolf": self.use_ledoit_wolf,
            "shrinkage_delta": self.shrinkage_delta,
            "eigenvalues": list(self.eigenvalues),
            "explained_variance_ratios": list(self.explained_variance_ratios),
            "pc1_explained_pct": self.pc1_explained_pct,
            "top3_explained_pct": self.top3_explained_pct,
            "n_eff_pr": self.n_eff_pr,
            "n_eff_shannon": self.n_eff_shannon,
            "portfolio_n_eff": self.portfolio_n_eff,
            "absorption_ratio": self.absorption_ratio,
            "absorption_top_k": self.absorption_top_k,
            "lambda_plus": self.lambda_plus,
            "n_signal_components": self.n_signal_components,
            "top_loadings": [c.to_dict() for c in self.top_loadings],
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def _fail_pca(
    symbols: tuple[str, ...],
    n_obs: int,
    use_ledoit_wolf: bool,
    reason: MissingReason,
) -> PcaProfileResult:
    return PcaProfileResult(
        symbols=symbols,
        n_obs=n_obs,
        n_assets=len(symbols),
        use_ledoit_wolf=use_ledoit_wolf,
        shrinkage_delta=None,
        eigenvalues=(),
        explained_variance_ratios=(),
        pc1_explained_pct=None,
        top3_explained_pct=None,
        n_eff_pr=None,
        n_eff_shannon=None,
        portfolio_n_eff=None,
        absorption_ratio=None,
        absorption_top_k=0,
        lambda_plus=None,
        n_signal_components=None,
        top_loadings=(),
        valid=False,
        missing_reason=reason,
    )


def _resolve_portfolio_weights(
    portfolio_weights: Mapping[str, float] | Sequence[float],
    symbols: tuple[str, ...],
) -> tuple[np.ndarray | None, MissingReason | None]:
    if isinstance(portfolio_weights, Mapping):
        if set(portfolio_weights.keys()) != set(symbols):
            return None, "invalid_weights"
        else:
            pass
        w_list: list[float] = []
        for sym in symbols:
            raw_v = portfolio_weights[sym]
            if isinstance(raw_v, bool) or not isinstance(raw_v, (int, float)):
                return None, "invalid_weights"
            else:
                pass
            fv = float(raw_v)
            if not math.isfinite(fv):
                return None, "invalid_weights"
            else:
                w_list.append(fv)
        w_arr = np.asarray(w_list, dtype=np.float64)
    else:
        arr_w, err_w = _to_clean_1d(portfolio_weights)
        if arr_w is None or err_w is not None or int(arr_w.size) != len(symbols):
            return None, "invalid_weights"
        else:
            w_arr = arr_w
    if float(np.sum(np.abs(w_arr))) <= 1e-12:
        return None, "invalid_weights"
    else:
        return w_arr, None


def compute_pca_profile(
    returns_2d: Sequence[Sequence[float | None]] | np.ndarray,
    symbols: Sequence[str],
    *,
    use_ledoit_wolf: bool = True,
    lw_target: ShrinkageTarget = "scaled_identity",
    portfolio_weights: Mapping[str, float] | Sequence[float] | None = None,
    precomputed_lw: LedoitWolfCovResult | None = None,
) -> PcaProfileResult:
    """Compute correlation PCA, Participation Ratio, Meucci Effective Bets, and MP noise edge."""
    arr, sym_tuple, err = _to_clean_2d(returns_2d, symbols)
    if arr is None or err is not None:
        return _fail_pca(sym_tuple, len(returns_2d), use_ledoit_wolf, err or "non_finite_input")
    else:
        pass

    n_obs, n_assets = arr.shape
    if n_assets < 2:
        return _fail_pca(sym_tuple, n_obs, use_ledoit_wolf, "invalid_parameter")
    else:
        pass
    if n_obs < 20:
        return _fail_pca(sym_tuple, n_obs, use_ledoit_wolf, "insufficient_obs")
    else:
        pass

    w_arr: np.ndarray | None = None
    if portfolio_weights is not None:
        w_arr, w_err = _resolve_portfolio_weights(portfolio_weights, sym_tuple)
        if w_arr is None or w_err is not None:
            return _fail_pca(sym_tuple, n_obs, use_ledoit_wolf, w_err or "invalid_weights")
        else:
            pass
    else:
        pass

    shrinkage_delta: float | None = None
    if use_ledoit_wolf:
        if (
            precomputed_lw is not None
            and precomputed_lw.symbols == sym_tuple
            and precomputed_lw.target == lw_target
            and precomputed_lw.n_obs == n_obs
        ):
            lw_res = precomputed_lw
        else:
            lw_res = compute_ledoit_wolf_cov(arr, sym_tuple, target=lw_target)
        if not lw_res.valid or lw_res.corr is None or lw_res.cov_ann is None:
            return _fail_pca(
                sym_tuple,
                n_obs,
                use_ledoit_wolf,
                lw_res.missing_reason or "singular_matrix",
            )
        else:
            pass
        corr_mat = np.asarray(lw_res.corr, dtype=np.float64)
        cov_ann = np.asarray(lw_res.cov_ann, dtype=np.float64)
        shrinkage_delta = lw_res.shrinkage_delta
    else:
        x_mat = arr - np.mean(arr, axis=0, keepdims=True)
        cov_ann = ((x_mat.T @ x_mat) / float(n_obs)) * TRADING_DAYS_PER_YEAR
        cov_ann = 0.5 * (cov_ann + cov_ann.T)
        corr_opt, c_err = _cov_to_corr(cov_ann)
        if corr_opt is None or c_err is not None:
            return _fail_pca(sym_tuple, n_obs, use_ledoit_wolf, c_err or "degenerate_variance")
        else:
            corr_mat = corr_opt

    corr_sym = 0.5 * (corr_mat + corr_mat.T)
    off_diag_mask = ~np.eye(n_assets, dtype=bool)
    is_corr_identity = float(np.max(np.abs(corr_sym[off_diag_mask]))) < 1e-10
    if is_corr_identity:
        evals = np.ones(n_assets, dtype=np.float64)
        evecs = np.eye(n_assets, dtype=np.float64)
    else:
        evals_asc, evecs_asc = linalg.eigh(corr_sym)
        evals = np.maximum(0.0, evals_asc[::-1])
        evecs = evecs_asc[:, ::-1].copy()

        # Deterministic eigenvector sign convention: largest-magnitude entry is positive.
        for col in range(n_assets):
            vec = evecs[:, col]
            max_idx = int(np.argmax(np.abs(vec)))
            if float(vec[max_idx]) < 0.0:
                evecs[:, col] = -vec
            else:
                pass

    total_ev = float(np.sum(evals))
    if not math.isfinite(total_ev) or total_ev <= 1e-12:
        return _fail_pca(sym_tuple, n_obs, use_ledoit_wolf, "singular_matrix")
    else:
        pass

    ratios = evals / total_ev
    pc1_pct = float(ratios[0]) * 100.0
    top3_pct = float(np.sum(ratios[: min(3, n_assets)])) * 100.0
    sum_p_sq = float(np.sum(ratios * ratios))
    n_eff_pr = 1.0 / sum_p_sq if sum_p_sq > 1e-15 else None
    pos_ratios = ratios[ratios > 1e-15]
    entropy = -float(np.sum(pos_ratios * np.log(pos_ratios)))
    n_eff_shannon = math.exp(entropy)

    k_abs = max(1, int(math.ceil(n_assets / 5.0)))
    absorption_ratio = float(np.sum(ratios[:k_abs]))

    q_ratio = float(n_assets) / float(n_obs)
    lambda_plus = (1.0 + math.sqrt(q_ratio)) ** 2
    n_signal = int(np.sum(evals > lambda_plus))

    portfolio_n_eff: float | None = None
    if w_arr is not None:
        # Meucci (2009) Effective Number of Bets on covariance principal portfolios:
        # Sigma = E Lambda E^T, p_k = (E_k^T w)^2 * lambda_k / (w^T Sigma w).
        if is_corr_identity:
            cov_evals = np.maximum(0.0, np.diag(cov_ann))
            cov_evecs = np.eye(n_assets, dtype=np.float64)
        else:
            cov_ev_asc, cov_ec_asc = linalg.eigh(cov_ann)
            cov_evals = np.maximum(0.0, cov_ev_asc[::-1])
            cov_evecs = cov_ec_asc[:, ::-1]
        proj = cov_evecs.T @ w_arr
        contrib = (proj * proj) * cov_evals
        tot_var = float(np.sum(contrib))
        if tot_var > 1e-18:
            q_weights = contrib / tot_var
            pos_q = q_weights[q_weights > 1e-15]
            portfolio_n_eff = _finite_float(math.exp(-float(np.sum(pos_q * np.log(pos_q)))))
        else:
            portfolio_n_eff = None
    else:
        pass

    n_top = min(3, n_assets)
    top_loadings: list[PcaComponentLoadings] = []
    for col in range(n_top):
        loading_map = {sym_tuple[row]: float(evecs[row, col]) for row in range(n_assets)}
        top_loadings.append(
            PcaComponentLoadings(
                component_index=col + 1,
                eigenvalue=float(evals[col]),
                explained_variance_pct=float(ratios[col]) * 100.0,
                loadings=loading_map,
            )
        )

    return PcaProfileResult(
        symbols=sym_tuple,
        n_obs=n_obs,
        n_assets=n_assets,
        use_ledoit_wolf=use_ledoit_wolf,
        shrinkage_delta=shrinkage_delta,
        eigenvalues=tuple(float(v) for v in evals.tolist()),
        explained_variance_ratios=tuple(float(v) for v in ratios.tolist()),
        pc1_explained_pct=_finite_float(pc1_pct),
        top3_explained_pct=_finite_float(top3_pct),
        n_eff_pr=_finite_float(n_eff_pr),
        n_eff_shannon=_finite_float(n_eff_shannon),
        portfolio_n_eff=portfolio_n_eff,
        absorption_ratio=_finite_float(absorption_ratio),
        absorption_top_k=k_abs,
        lambda_plus=_finite_float(lambda_plus),
        n_signal_components=n_signal,
        top_loadings=tuple(top_loadings),
        valid=True,
        missing_reason=None,
    )


# ---------------------------------------------------------------------------
# 8. ACF, Ljung-Box (x & x^2), Pure NumPy/SciPy ADF (MacKinnon), OU Half-Life
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StationarityProfileResult:
    """Autocorrelation, ARCH clustering, Augmented Dickey-Fuller, and OU half-life diagnostics."""

    n_obs: int
    acf_lags: tuple[int, ...]
    acf_values: tuple[float, ...]
    bartlett_ci_95: float | None
    ljung_box_stat: float | None
    ljung_box_p_value: float | None
    ljung_box_sq_stat: float | None
    ljung_box_sq_p_value: float | None
    adf_regression: AdfRegression
    adf_used_lag: int | None
    adf_n_obs: int | None
    adf_stat: float | None
    adf_p_value: float | None
    adf_crit_1pct: float | None
    adf_crit_5pct: float | None
    adf_crit_10pct: float | None
    adf_stationary_5pct: bool | None
    ou_beta: float | None
    half_life_sessions: float | None
    is_mean_reverting: bool
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": QUANT_MATH_VERSION,
            "n_obs": self.n_obs,
            "acf_lags": list(self.acf_lags),
            "acf_values": list(self.acf_values),
            "bartlett_ci_95": self.bartlett_ci_95,
            "ljung_box_stat": self.ljung_box_stat,
            "ljung_box_p_value": self.ljung_box_p_value,
            "ljung_box_sq_stat": self.ljung_box_sq_stat,
            "ljung_box_sq_p_value": self.ljung_box_sq_p_value,
            "adf_regression": self.adf_regression,
            "adf_used_lag": self.adf_used_lag,
            "adf_n_obs": self.adf_n_obs,
            "adf_stat": self.adf_stat,
            "adf_p_value": self.adf_p_value,
            "adf_crit_1pct": self.adf_crit_1pct,
            "adf_crit_5pct": self.adf_crit_5pct,
            "adf_crit_10pct": self.adf_crit_10pct,
            "adf_stationary_5pct": self.adf_stationary_5pct,
            "ou_beta": self.ou_beta,
            "half_life_sessions": self.half_life_sessions,
            "is_mean_reverting": self.is_mean_reverting,
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def _fail_stationarity(
    n_obs: int,
    adf_regression: AdfRegression,
    reason: MissingReason,
) -> StationarityProfileResult:
    return StationarityProfileResult(
        n_obs=n_obs,
        acf_lags=(),
        acf_values=(),
        bartlett_ci_95=None,
        ljung_box_stat=None,
        ljung_box_p_value=None,
        ljung_box_sq_stat=None,
        ljung_box_sq_p_value=None,
        adf_regression=adf_regression,
        adf_used_lag=None,
        adf_n_obs=None,
        adf_stat=None,
        adf_p_value=None,
        adf_crit_1pct=None,
        adf_crit_5pct=None,
        adf_crit_10pct=None,
        adf_stationary_5pct=None,
        ou_beta=None,
        half_life_sessions=None,
        is_mean_reverting=False,
        valid=False,
        missing_reason=reason,
    )


def _mackinnon_crit(reg: AdfRegression, level: str, n_adf: int) -> float:
    b0, b1, b2, b3 = _MACKINNON_CV[reg][level]
    inv_n = 1.0 / float(n_adf)
    return b0 + b1 * inv_n + b2 * (inv_n**2) + b3 * (inv_n**3)


def _mackinnon_pvalue(tau: float, reg: AdfRegression) -> float:
    spec = _MACKINNON_PVAL[reg]
    if tau <= spec["tau_min"]:
        return 0.0
    elif tau >= spec["tau_max"]:
        return 1.0
    else:
        coefs = spec["small"] if tau <= spec["tau_star"] else spec["large"]
        poly_val = 0.0
        power = 1.0
        for coef in coefs:
            poly_val += float(coef) * power
            power *= tau
        p_val = float(stats.norm.cdf(poly_val))
        return max(0.0, min(1.0, p_val))


def _build_adf_design(
    y: np.ndarray,
    dy: np.ndarray,
    *,
    lag: int,
    start_row: int,
    regression: AdfRegression,
) -> tuple[np.ndarray, np.ndarray]:
    """Build `(X, target_dy)` for ADF regression over `dy[start_row:]` (aligned for AIC/BIC)."""
    target = dy[start_row:]
    n_rows = int(target.size)
    # y_{t-1} aligned to dy[t] = y[t+1] - y[t], so y_lag1 is y[start_row : start_row + n_rows].
    cols: list[np.ndarray] = [y[start_row : start_row + n_rows]]
    for j in range(1, lag + 1):
        cols.append(dy[start_row - j : start_row - j + n_rows])
    cols.append(np.ones(n_rows, dtype=np.float64))
    if regression == "ct":
        cols.append(np.arange(1.0, float(n_rows) + 1.0, dtype=np.float64))
    else:
        pass
    return np.column_stack(cols), target


def _fit_adf_regression(
    x_mat: np.ndarray,
    target: np.ndarray,
) -> tuple[float | None, float | None]:
    """Return `(tau_stat, rss)` for ADF regression (first column is `y_{t-1}`)."""
    n_rows, n_cols = x_mat.shape
    dof = n_rows - n_cols
    if dof <= 1:
        return None, None
    else:
        pass
    cond = _safe_cond_from_svd(x_mat)
    if cond is None or cond >= 1e12:
        return None, None
    else:
        pass
    theta, _, rank, _ = linalg.lstsq(x_mat, target)
    if int(rank) < n_cols or not bool(np.all(np.isfinite(theta))):
        return None, None
    else:
        pass
    resid = target - x_mat @ theta
    rss = float(np.dot(resid, resid))
    _, svals, vt = linalg.svd(x_mat, full_matrices=False)
    if float(svals[-1]) <= 1e-12:
        return None, None
    else:
        pass
    # Variance of theta[0] = (rss / dof) * [(X^T X)^(-1)]_{0,0}.
    v0 = vt[:, 0]
    xtx_inv_00 = float(np.sum((v0 * v0) / (svals * svals)))
    se_gamma = math.sqrt(max(0.0, (rss / float(dof)) * xtx_inv_00))
    if se_gamma <= 1e-15:
        return None, rss
    else:
        return float(theta[0]) / se_gamma, rss


def compute_stationarity_profile(
    series: Sequence[float | None] | np.ndarray,
    *,
    max_acf_lag: int = 21,
    adf_regression: AdfRegression = "c",
    adf_autolag: AdfAutolag = "AIC",
    adf_max_lag: int | None = None,
) -> StationarityProfileResult:
    """Compute sample ACF, Ljung-Box Q (x & x^2), ADF unit-root test, and exact OU half-life."""
    n_raw = len(series)
    safe_reg: AdfRegression = adf_regression if adf_regression in ("c", "ct") else "c"
    if (
        max_acf_lag < 1
        or adf_regression not in ("c", "ct")
        or adf_autolag not in ("AIC", "BIC")
        or (adf_max_lag is not None and adf_max_lag < 0)
    ):
        return _fail_stationarity(n_raw, safe_reg, "invalid_parameter")
    else:
        pass

    arr, err = _to_clean_1d(series)
    if arr is None or err is not None:
        return _fail_stationarity(n_raw, safe_reg, err or "non_finite_input")
    else:
        pass

    n_obs = int(arr.size)
    if n_obs < 30:
        return _fail_stationarity(n_obs, safe_reg, "insufficient_obs")
    else:
        pass

    centered = arr - float(np.mean(arr))
    ss_tot = float(np.dot(centered, centered))
    if ss_tot <= 1e-18:
        return _fail_stationarity(n_obs, safe_reg, "degenerate_variance")
    else:
        pass

    # 1. Sample ACF + Bartlett 95% bands + Ljung-Box on x and x^2 (ARCH clustering).
    eff_lag = min(max_acf_lag, n_obs - 2)
    lags = tuple(range(1, eff_lag + 1))
    acf_vals: list[float] = []
    lb_sum = 0.0
    for k in lags:
        rho_k = float(np.dot(centered[k:], centered[:-k])) / ss_tot
        acf_vals.append(rho_k)
        lb_sum += (rho_k * rho_k) / float(n_obs - k)
    lb_stat = float(n_obs * (n_obs + 2)) * lb_sum
    lb_pval = float(stats.chi2.sf(lb_stat, df=eff_lag))

    sq = centered * centered
    sq_centered = sq - float(np.mean(sq))
    ss_sq = float(np.dot(sq_centered, sq_centered))
    if ss_sq > 1e-24:
        lb_sq_sum = 0.0
        for k in lags:
            rho2_k = float(np.dot(sq_centered[k:], sq_centered[:-k])) / ss_sq
            lb_sq_sum += (rho2_k * rho2_k) / float(n_obs - k)
        lb_sq_stat: float | None = _finite_float(float(n_obs * (n_obs + 2)) * lb_sq_sum)
        lb_sq_pval: float | None = (
            _finite_float(float(stats.chi2.sf(lb_sq_stat, df=eff_lag)))
            if lb_sq_stat is not None
            else None
        )
    else:
        lb_sq_stat = None
        lb_sq_pval = None

    # 2. Augmented Dickey-Fuller test (strictly aligned AIC/BIC lag selection).
    dy = np.diff(arr)
    schwert_max = int(math.floor(12.0 * ((float(n_obs) / 100.0) ** 0.25)))
    cap_max = max(0, (n_obs - 10) // 3)
    p_max = min(schwert_max, cap_max) if adf_max_lag is None else min(adf_max_lag, cap_max)

    best_lag = 0
    best_ic = math.inf
    n_ic_rows = int(dy.size) - p_max
    for cand_lag in range(p_max + 1):
        x_ic, tgt_ic = _build_adf_design(
            arr, dy, lag=cand_lag, start_row=p_max, regression=safe_reg
        )
        _, rss_ic = _fit_adf_regression(x_ic, tgt_ic)
        if rss_ic is None or n_ic_rows <= x_ic.shape[1]:
            continue
        else:
            pass
        n_params = x_ic.shape[1]
        sigma2_ic = max(rss_ic / float(n_ic_rows), 1e-30)
        penalty = 2.0 if adf_autolag == "AIC" else math.log(float(n_ic_rows))
        ic_val = float(n_ic_rows) * math.log(sigma2_ic) + penalty * float(n_params)
        if ic_val < best_ic:
            best_ic = ic_val
            best_lag = cand_lag
        else:
            pass

    x_adf, tgt_adf = _build_adf_design(
        arr, dy, lag=best_lag, start_row=best_lag, regression=safe_reg
    )
    adf_n = int(tgt_adf.size)
    tau_stat, _ = _fit_adf_regression(x_adf, tgt_adf)
    if tau_stat is not None and math.isfinite(tau_stat):
        c1 = _mackinnon_crit(safe_reg, "1%", adf_n)
        c5 = _mackinnon_crit(safe_reg, "5%", adf_n)
        c10 = _mackinnon_crit(safe_reg, "10%", adf_n)
        adf_p: float | None = _finite_float(_mackinnon_pvalue(tau_stat, safe_reg))
        adf_stat_5pct: bool | None = bool(tau_stat < c5)
    else:
        c1 = None
        c5 = None
        c10 = None
        adf_p = None
        adf_stat_5pct = None

    # 3. Exact discrete Ornstein-Uhlenbeck half-life: dy_t = alpha + beta * y_{t-1} + eps_t.
    y_prev = arr[:-1]
    yp_c = y_prev - float(np.mean(y_prev))
    dy_c = dy - float(np.mean(dy))
    var_yp = float(np.dot(yp_c, yp_c))
    if var_yp > 1e-18:
        ou_beta: float | None = _finite_float(float(np.dot(yp_c, dy_c)) / var_yp)
    else:
        ou_beta = None

    if ou_beta is not None and -1.0 < ou_beta < 0.0:
        half_life: float | None = _finite_float(-math.log(2.0) / math.log1p(ou_beta))
        is_mr = half_life is not None
    else:
        half_life = None
        is_mr = False

    return StationarityProfileResult(
        n_obs=n_obs,
        acf_lags=lags,
        acf_values=tuple(acf_vals),
        bartlett_ci_95=_finite_float(BARTLETT_Z_95 / math.sqrt(float(n_obs))),
        ljung_box_stat=_finite_float(lb_stat),
        ljung_box_p_value=_finite_float(lb_pval),
        ljung_box_sq_stat=lb_sq_stat,
        ljung_box_sq_p_value=lb_sq_pval,
        adf_regression=safe_reg,
        adf_used_lag=best_lag,
        adf_n_obs=adf_n,
        adf_stat=_finite_float(tau_stat),
        adf_p_value=adf_p,
        adf_crit_1pct=_finite_float(c1),
        adf_crit_5pct=_finite_float(c5),
        adf_crit_10pct=_finite_float(c10),
        adf_stationary_5pct=adf_stat_5pct,
        ou_beta=ou_beta,
        half_life_sessions=half_life,
        is_mean_reverting=is_mr,
        valid=True,
        missing_reason=None,
    )


# ---------------------------------------------------------------------------
# 9. Strictly Causal Volatility Models: EWMA & GARCH(1,1) MLE / Expanding-Rolling
# ---------------------------------------------------------------------------


def compute_causal_ewma_vol(
    returns: Sequence[float | None] | np.ndarray,
    *,
    lam: float = 0.94,
    seed_window: int = 20,
) -> tuple[float | None, ...]:
    """Strictly causal RiskMetrics EWMA annualized volatility in percent (`<= t` only).

    Seeds variance as the SMA of squared returns over the first contiguous `seed_window` valid
    observations, then updates `var_t = lam * var_{t-1} + (1 - lam) * r_t^2`. Resets cleanly
    on any `None` / non-finite gap (zero forward-filling, bitwise anti-lookahead).
    """
    if not math.isfinite(lam) or lam <= 0.0 or lam >= 1.0:
        raise ValueError(f"EWMA lam must lie strictly in (0, 1), got {lam}")
    else:
        pass
    if seed_window < 2:
        raise ValueError(f"EWMA seed_window must be >= 2, got {seed_window}")
    else:
        pass

    n_total = len(returns)
    out: list[float | None] = [None] * n_total
    one_minus_lam = 1.0 - lam
    var_t: float | None = None
    seed_buf: list[float] = []

    for idx in range(n_total):
        raw = returns[idx]
        if raw is None or isinstance(raw, bool):
            var_t = None
            seed_buf.clear()
            out[idx] = None
            continue
        else:
            pass
        fval = float(raw)
        if not math.isfinite(fval):
            var_t = None
            seed_buf.clear()
            out[idx] = None
            continue
        else:
            pass

        r_sq = fval * fval
        if var_t is None:
            seed_buf.append(r_sq)
            if len(seed_buf) == seed_window:
                var_t = math.fsum(seed_buf) / float(seed_window)
                out[idx] = math.sqrt(max(0.0, var_t)) * SQRT_252 * 100.0
            else:
                out[idx] = None
        else:
            var_t = lam * var_t + one_minus_lam * r_sq
            out[idx] = math.sqrt(max(0.0, var_t)) * SQRT_252 * 100.0

    return tuple(out)


@dataclass(frozen=True)
class Garch11FitResult:
    """Deterministic GARCH(1,1) QML / Student-t MLE fit strictly on supplied window."""

    dist: GarchDist
    variance_targeting: bool
    n_obs: int
    mu: float | None
    omega: float | None
    alpha: float | None
    beta: float | None
    nu: float | None
    persistence: float | None
    unconditional_vol_ann_pct: float | None
    vol_half_life_sessions: float | None
    log_likelihood: float | None
    aic: float | None
    bic: float | None
    next_day_vol_ann_pct: float | None
    conditional_vol_ann_pct: tuple[float, ...]
    standardized_residuals: tuple[float, ...]
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": QUANT_MATH_VERSION,
            "dist": self.dist,
            "variance_targeting": self.variance_targeting,
            "n_obs": self.n_obs,
            "mu": self.mu,
            "omega": self.omega,
            "alpha": self.alpha,
            "beta": self.beta,
            "nu": self.nu,
            "persistence": self.persistence,
            "unconditional_vol_ann_pct": self.unconditional_vol_ann_pct,
            "vol_half_life_sessions": self.vol_half_life_sessions,
            "log_likelihood": self.log_likelihood,
            "aic": self.aic,
            "bic": self.bic,
            "next_day_vol_ann_pct": self.next_day_vol_ann_pct,
            "conditional_vol_ann_pct": list(self.conditional_vol_ann_pct),
            "standardized_residuals": list(self.standardized_residuals),
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def _fail_garch(
    dist: GarchDist,
    variance_targeting: bool,
    n_obs: int,
    reason: MissingReason,
) -> Garch11FitResult:
    return Garch11FitResult(
        dist=dist,
        variance_targeting=variance_targeting,
        n_obs=n_obs,
        mu=None,
        omega=None,
        alpha=None,
        beta=None,
        nu=None,
        persistence=None,
        unconditional_vol_ann_pct=None,
        vol_half_life_sessions=None,
        log_likelihood=None,
        aic=None,
        bic=None,
        next_day_vol_ann_pct=None,
        conditional_vol_ann_pct=(),
        standardized_residuals=(),
        valid=False,
        missing_reason=reason,
    )


def _garch11_variance_path(
    eps2_scaled: np.ndarray,
    omega_s: float,
    alpha: float,
    beta: float,
    sigma0_sq: float = 1.0,
) -> np.ndarray:
    """Exact causal GARCH(1,1) variance recursion via C-level 1st-order IIR filter."""
    u = np.empty_like(eps2_scaled)
    u[0] = sigma0_sq
    u[1:] = omega_s + alpha * eps2_scaled[:-1]
    return signal.lfilter([1.0], [1.0, -beta], u)


def _garch11_nll_normal(eps2_scaled: np.ndarray, sigma2: np.ndarray) -> float:
    if not bool(np.all(np.isfinite(sigma2))) or bool(np.any(sigma2 <= 1e-12)):
        return 1e12
    else:
        pass
    nll = 0.5 * float(np.sum(math.log(2.0 * math.pi) + np.log(sigma2) + eps2_scaled / sigma2))
    return nll if math.isfinite(nll) else 1e12


def _garch11_nll_student_t(eps2_scaled: np.ndarray, sigma2: np.ndarray, nu: float) -> float:
    if (
        not math.isfinite(nu)
        or nu <= 2.02
        or not bool(np.all(np.isfinite(sigma2)))
        or bool(np.any(sigma2 <= 1e-12))
    ):
        return 1e12
    else:
        pass
    n_obs = float(eps2_scaled.size)
    const = float(
        special.gammaln(0.5 * (nu + 1.0))
        - special.gammaln(0.5 * nu)
        - 0.5 * math.log(math.pi * (nu - 2.0))
    )
    ll = n_obs * const - 0.5 * float(
        np.sum(np.log(sigma2) + (nu + 1.0) * np.log1p(eps2_scaled / ((nu - 2.0) * sigma2)))
    )
    nll = -ll
    return nll if math.isfinite(nll) else 1e12


def fit_garch11_mle(
    returns: Sequence[float | None] | np.ndarray,
    *,
    dist: GarchDist = "normal",
    variance_targeting: bool = True,
) -> Garch11FitResult:
    """Fit GARCH(1,1) via deterministic multi-start constrained SLSQP (`alpha + beta <= 0.999`).

    Fits strictly on the passed `returns` slice; for full-history causal volatility forecasting
    without parameter lookahead, ALWAYS call `compute_causal_garch11_vol`.
    """
    n_raw = len(returns)
    safe_dist: GarchDist = dist if dist in ("normal", "student_t") else "normal"
    if dist not in ("normal", "student_t"):
        return _fail_garch(safe_dist, variance_targeting, n_raw, "invalid_parameter")
    else:
        pass

    arr, err = _to_clean_1d(returns)
    if arr is None or err is not None:
        return _fail_garch(safe_dist, variance_targeting, n_raw, err or "non_finite_input")
    else:
        pass

    n_obs = int(arr.size)
    if n_obs < 60:
        return _fail_garch(safe_dist, variance_targeting, n_obs, "insufficient_obs")
    else:
        pass

    mu = float(np.mean(arr))
    eps = arr - mu
    var_sample = float(np.mean(eps * eps))
    if not math.isfinite(var_sample) or var_sample <= 1e-18:
        return _fail_garch(safe_dist, variance_targeting, n_obs, "degenerate_variance")
    else:
        pass

    # Scale to unit sample variance so SLSQP step sizes and tolerances are scale-invariant.
    eps_scaled = eps / math.sqrt(var_sample)
    eps2_scaled = eps_scaled * eps_scaled
    max_persist = 0.999

    def _unpack(params: np.ndarray) -> tuple[float, float, float, float | None]:
        if variance_targeting:
            alpha_v = float(params[0])
            beta_v = float(params[1])
            omega_s = 1.0 - alpha_v - beta_v
            nu_v = float(params[2]) if safe_dist == "student_t" else None
        else:
            omega_s = float(params[0])
            alpha_v = float(params[1])
            beta_v = float(params[2])
            nu_v = float(params[3]) if safe_dist == "student_t" else None
        return omega_s, alpha_v, beta_v, nu_v

    def _objective(params: np.ndarray) -> float:
        omega_s, alpha_v, beta_v, nu_v = _unpack(params)
        if omega_s <= 1e-9 or alpha_v < 0.0 or beta_v < 0.0 or alpha_v + beta_v >= 0.9999:
            viol = max(0.0, alpha_v + beta_v - max_persist) + max(0.0, 1e-6 - omega_s)
            return 1e10 + 1e6 * (viol * viol)
        else:
            pass
        sigma2_s = _garch11_variance_path(eps2_scaled, omega_s, alpha_v, beta_v, sigma0_sq=1.0)
        if safe_dist == "normal":
            return _garch11_nll_normal(eps2_scaled, sigma2_s)
        else:
            assert nu_v is not None
            return _garch11_nll_student_t(eps2_scaled, sigma2_s, nu_v)

    if variance_targeting and safe_dist == "normal":
        bounds = [(1e-6, 0.998), (1e-6, 0.998)]
        constraints = (
            {
                "type": "ineq",
                "fun": lambda p: max_persist - p[0] - p[1],
                "jac": lambda _p: np.array([-1.0, -1.0], dtype=np.float64),
            },
        )
        starts = [np.array([a0, b0], dtype=np.float64) for a0, b0 in _GARCH_STARTS]
        k_free = 2
    elif variance_targeting and safe_dist == "student_t":
        bounds = [(1e-6, 0.998), (1e-6, 0.998), (2.1, 100.0)]
        constraints = (
            {
                "type": "ineq",
                "fun": lambda p: max_persist - p[0] - p[1],
                "jac": lambda _p: np.array([-1.0, -1.0, 0.0], dtype=np.float64),
            },
        )
        starts = [np.array([a0, b0, 8.0], dtype=np.float64) for a0, b0 in _GARCH_STARTS]
        k_free = 3
    elif (not variance_targeting) and safe_dist == "normal":
        bounds = [(1e-6, 2.0), (1e-6, 0.998), (1e-6, 0.998)]
        constraints = (
            {
                "type": "ineq",
                "fun": lambda p: max_persist - p[1] - p[2],
                "jac": lambda _p: np.array([0.0, -1.0, -1.0], dtype=np.float64),
            },
        )
        starts = [
            np.array([max(1e-4, 1.0 - a0 - b0), a0, b0], dtype=np.float64)
            for a0, b0 in _GARCH_STARTS
        ]
        k_free = 3
    else:
        bounds = [(1e-6, 2.0), (1e-6, 0.998), (1e-6, 0.998), (2.1, 100.0)]
        constraints = (
            {
                "type": "ineq",
                "fun": lambda p: max_persist - p[1] - p[2],
                "jac": lambda _p: np.array([0.0, -1.0, -1.0, 0.0], dtype=np.float64),
            },
        )
        starts = [
            np.array([max(1e-4, 1.0 - a0 - b0), a0, b0, 8.0], dtype=np.float64)
            for a0, b0 in _GARCH_STARTS
        ]
        k_free = 4

    best_nll = math.inf
    best_params: np.ndarray | None = None
    for x0 in starts:
        res = optimize.minimize(
            _objective,
            x0,
            method="SLSQP",
            bounds=bounds,
            constraints=constraints,
            options={"maxiter": 200, "ftol": 1e-8},
        )
        cand_x = np.asarray(res.x, dtype=np.float64)
        omega_c, alpha_c, beta_c, nu_c = _unpack(cand_x)
        feasible = (
            bool(np.all(np.isfinite(cand_x)))
            and omega_c > 1e-9
            and alpha_c >= 0.0
            and beta_c >= 0.0
            and (alpha_c + beta_c) <= max_persist + 1e-6
            and (nu_c is None or 2.05 <= nu_c <= 100.5)
        )
        if feasible:
            val_c = _objective(cand_x)
            if math.isfinite(val_c) and val_c < best_nll:
                best_nll = val_c
                best_params = cand_x
            else:
                pass
        else:
            pass

    if best_params is None or not math.isfinite(best_nll) or best_nll >= 1e9:
        return _fail_garch(safe_dist, variance_targeting, n_obs, "optimizer_failed")
    else:
        pass

    omega_s, alpha_v, beta_v, nu_v = _unpack(best_params)
    # Clamp numerical boundary slack strictly inside stationary region.
    persist = alpha_v + beta_v
    if persist > max_persist:
        shrink = max_persist / persist
        alpha_v *= shrink
        beta_v *= shrink
        persist = alpha_v + beta_v
        if variance_targeting:
            omega_s = 1.0 - persist
        else:
            pass
    else:
        pass

    omega = omega_s * var_sample
    sigma2_s = _garch11_variance_path(eps2_scaled, omega_s, alpha_v, beta_v, sigma0_sq=1.0)
    sigma2 = sigma2_s * var_sample
    if not bool(np.all(np.isfinite(sigma2))) or bool(np.any(sigma2 <= 0.0)):
        return _fail_garch(safe_dist, variance_targeting, n_obs, "optimizer_failed")
    else:
        pass

    sigma = np.sqrt(sigma2)
    cond_vol_ann_pct = sigma * SQRT_252 * 100.0
    std_resids = eps / sigma

    # Rescale NLL to original return scale: LL_orig = LL_scaled - 0.5 * T * log(var_sample).
    if safe_dist == "normal":
        nll_s = _garch11_nll_normal(eps2_scaled, sigma2_s)
    else:
        assert nu_v is not None
        nll_s = _garch11_nll_student_t(eps2_scaled, sigma2_s, nu_v)
    ll_orig = -nll_s - 0.5 * float(n_obs) * math.log(var_sample)
    # Count mean parameter mu + free variance/tail parameters for AIC/BIC.
    n_params_total = k_free + 1
    aic = 2.0 * float(n_params_total) - 2.0 * ll_orig
    bic = math.log(float(n_obs)) * float(n_params_total) - 2.0 * ll_orig

    uncond_var = omega / (1.0 - persist)
    uncond_vol_pct = math.sqrt(max(0.0, uncond_var)) * SQRT_252 * 100.0
    if 0.0 < persist < 1.0:
        vol_hl: float | None = _finite_float(math.log(0.5) / math.log(persist))
    else:
        vol_hl = None

    next_var = omega + alpha_v * float(eps[-1] * eps[-1]) + beta_v * float(sigma2[-1])
    next_vol_pct = math.sqrt(max(0.0, next_var)) * SQRT_252 * 100.0

    return Garch11FitResult(
        dist=safe_dist,
        variance_targeting=variance_targeting,
        n_obs=n_obs,
        mu=_finite_float(mu),
        omega=_finite_float(omega),
        alpha=_finite_float(alpha_v),
        beta=_finite_float(beta_v),
        nu=_finite_float(nu_v),
        persistence=_finite_float(persist),
        unconditional_vol_ann_pct=_finite_float(uncond_vol_pct),
        vol_half_life_sessions=vol_hl,
        log_likelihood=_finite_float(ll_orig),
        aic=_finite_float(aic),
        bic=_finite_float(bic),
        next_day_vol_ann_pct=_finite_float(next_vol_pct),
        conditional_vol_ann_pct=tuple(float(v) for v in cond_vol_ann_pct.tolist()),
        standardized_residuals=tuple(float(v) for v in std_resids.tolist()),
        valid=True,
        missing_reason=None,
    )


def compute_causal_garch11_vol(
    returns: Sequence[float | None] | np.ndarray,
    *,
    min_fit_window: int = 252,
    refit_every: int = 21,
    window_mode: CausalWindowMode = "expanding",
    rolling_window: int = 1260,
    dist: GarchDist = "normal",
    variance_targeting: bool = True,
) -> tuple[float | None, ...]:
    """Strictly causal GARCH(1,1) 1-step-ahead annualized vol forecast (`<= t` only, %).

    Fits `(omega, alpha, beta[, nu])` strictly on past observations `returns[:t+1]` (or trailing
    `rolling_window` sessions) every `refit_every` trading days, and filters causally forward
    between refits. Cleanly resets on any `None` / non-finite gap so future observations NEVER
    affect any earlier timestamp (bitwise invariance verified by 10x shock & truncation tests).
    """
    if min_fit_window < 60:
        raise ValueError(f"min_fit_window must be >= 60, got {min_fit_window}")
    else:
        pass
    if refit_every < 1:
        raise ValueError(f"refit_every must be >= 1, got {refit_every}")
    else:
        pass
    if window_mode not in ("expanding", "rolling"):
        raise ValueError(f"window_mode must be 'expanding' or 'rolling', got {window_mode!r}")
    else:
        pass
    if window_mode == "rolling" and rolling_window < min_fit_window:
        raise ValueError(
            f"rolling_window ({rolling_window}) must be >= min_fit_window ({min_fit_window})"
        )
    else:
        pass
    if dist not in ("normal", "student_t"):
        raise ValueError(f"dist must be 'normal' or 'student_t', got {dist!r}")
    else:
        pass

    n_total = len(returns)
    out: list[float | None] = [None] * n_total
    valid_run: list[float] = []
    last_fit: Garch11FitResult | None = None
    last_refit_idx = -1
    cur_var_next: float | None = None

    for idx in range(n_total):
        raw = returns[idx]
        if raw is None or isinstance(raw, bool):
            valid_run.clear()
            last_fit = None
            last_refit_idx = -1
            cur_var_next = None
            out[idx] = None
            continue
        else:
            pass
        fval = float(raw)
        if not math.isfinite(fval):
            valid_run.clear()
            last_fit = None
            last_refit_idx = -1
            cur_var_next = None
            out[idx] = None
            continue
        else:
            pass

        valid_run.append(fval)
        run_len = len(valid_run)
        if run_len < min_fit_window:
            out[idx] = None
            continue
        else:
            pass

        need_refit = last_fit is None or (idx - last_refit_idx) >= refit_every
        if need_refit:
            fit_slice = valid_run if window_mode == "expanding" else valid_run[-rolling_window:]
            fit = fit_garch11_mle(
                fit_slice,
                dist=dist,
                variance_targeting=variance_targeting,
            )
            if fit.valid and fit.next_day_vol_ann_pct is not None:
                last_fit = fit
                last_refit_idx = idx
                vol_frac = fit.next_day_vol_ann_pct / 100.0
                cur_var_next = (vol_frac * vol_frac) / TRADING_DAYS_PER_YEAR
                out[idx] = fit.next_day_vol_ann_pct
            else:
                # Fail-closed on refit failure: never silently reuse stale parameters past refit.
                last_fit = None
                cur_var_next = None
                out[idx] = None
        else:
            assert last_fit is not None
            assert cur_var_next is not None
            assert last_fit.mu is not None
            assert last_fit.omega is not None
            assert last_fit.alpha is not None
            assert last_fit.beta is not None
            eps_t = fval - last_fit.mu
            cur_var_next = (
                last_fit.omega + last_fit.alpha * (eps_t * eps_t) + last_fit.beta * cur_var_next
            )
            if math.isfinite(cur_var_next) and cur_var_next >= 0.0:
                out[idx] = math.sqrt(cur_var_next) * SQRT_252 * 100.0
            else:
                last_fit = None
                cur_var_next = None
                out[idx] = None

    return tuple(out)


__all__ = [
    "BARTLETT_Z_95",
    "QUANT_MATH_VERSION",
    "SQRT_252",
    "TRADING_DAYS_PER_YEAR",
    "AdfAutolag",
    "AdfRegression",
    "CausalWindowMode",
    "DrawdownEpisode",
    "FactorBetaResult",
    "FactorOlsResult",
    "Garch11FitResult",
    "GarchDist",
    "LedoitWolfCovResult",
    "MinTrlResult",
    "MissingReason",
    "MultiHorizonEsResult",
    "PcaComponentLoadings",
    "PcaProfileResult",
    "ShrinkageTarget",
    "StationarityProfileResult",
    "TimeUnderWaterResult",
    "VarEsLevelResult",
    "VarEsResult",
    "VolatilityDragResult",
    "compute_causal_ewma_vol",
    "compute_causal_garch11_vol",
    "compute_factor_ols",
    "compute_ledoit_wolf_cov",
    "compute_min_trl",
    "compute_pca_profile",
    "compute_stationarity_profile",
    "compute_time_under_water",
    "compute_var_es",
    "compute_volatility_drag",
    "fit_garch11_mle",
    "rolling_ledoit_wolf_cov",
]
