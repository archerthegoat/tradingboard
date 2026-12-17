"""Dedicated deterministic, non-Gaussian Monte Carlo simulation stage (`mc-v1.0`, Wave 3C).

Pure numerical domain layer (PRD v4.0 / Wave 3C):
- Allowed imports: non-I/O stdlib, `numpy`, `scipy`, and sibling `app.domain.*`.
- Strictly ZERO I/O, ZERO `pandas`, ZERO `adjclose`, ZERO global RNG calls (`BARE_IF_LIMIT = 0`).
  All randomness uses local `np.random.Generator(np.random.PCG64(seed))` derived deterministically
  from SHA-256 (`derive_mc_seed`) + per-path SplitMix64 avalanche, guaranteeing exact bitwise
  invariance across repeated runs AND across arbitrary `chunk_size` values.
- Strict anti-OOS-oracle truncation: under `split="dev_only"` (default), all inputs are physically
  truncated to `dates < dev_cutoff_date` (`FINAL_OOS_START = "2022-12-01"`) BEFORE any parameter
  fitting, block-length selection, transition estimation, or resampling.
- Three complementary non-Gaussian engines (NO naive IID Gaussian GBM):
  1. `run_block_bootstrap_mc`: Paired Politis-Romano Stationary / Circular Block Bootstrap.
  2. `run_execution_fragility_mc` + `run_joint_param_perturbation_mc`: Strictly causal non-negative
     rebalance timing-jitter (`delta in {0, +1, +2}`), log-normal friction shocks, and stratified
     Latin Hypercube joint multi-parameter perturbation.
  3. `run_vol_stress_mc` + `run_garch_fhs_stress_mc`: Causal Regime-Markov tilted block stress
     (`empirical_markov`, `crisis_2x_overweight`, `vol_shock_onset`) and GARCH(1,1) Filtered
     Historical Simulation / Student-t volatility-scaled stress.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

import numpy as np

from app.domain import quant_math as qm
from app.domain import verify_core

MC_VERSION = "mc-v1.0"
TRADING_DAYS_PER_YEAR = 252.0
SQRT_252 = math.sqrt(TRADING_DAYS_PER_YEAR)
DEFAULT_DEV_CUTOFF = verify_core.FINAL_OOS_START
DEFAULT_CHUNK_SIZE = 1_000
_MC_MICRO_BATCH = 250
DEFAULT_FAN_STEP = 21
DEFAULT_SAMPLE_PATHS = 20
DEFAULT_SAMPLE_PATH_MAX_POINTS = 13
DEFAULT_EMPIRICAL_HIST_BINS = 20
DEFAULT_DD_THRESHOLDS_PCT: tuple[int, ...] = (10, 15, 20, 30, 40, 50)
MIN_AUTO_BLOCK = 10
MAX_AUTO_BLOCK = 63
DEFAULT_BLOCK_FALLBACK = 21
LOG_EQ_CAP = 200.0
KNOWN_REGIMES: tuple[str, ...] = ("low_vol", "normal_vol", "high_vol", "crisis")

McEngineId = Literal[
    "stationary_block_bootstrap",
    "circular_block_bootstrap",
    "timing_friction_jitter",
    "regime_markov_stress",
    "garch_fhs_stress",
]
McSplitMode = Literal["dev_only", "full_unsealed"]
BlockMethod = Literal["stationary", "cbb"]
VolStressScenario = Literal["empirical_markov", "crisis_2x_overweight", "vol_shock_onset"]
GarchInnovations = Literal["empirical_fhs", "student_t"]

McMissingReason = Literal[
    "insufficient_obs",
    "non_finite_input",
    "invalid_parameter",
    "length_mismatch",
    "non_positive_equity",
    "invalid_dates",
    "insufficient_regime_labels",
    "garch_fit_failed",
    "no_valid_draws",
]


# ---------------------------------------------------------------------------
# Determinism, Seed Locking & Input Sanitization
# ---------------------------------------------------------------------------


def derive_mc_seed(
    spec_hash: str,
    data_fingerprint: str,
    config_dict: Mapping[str, Any],
    engine_id: str,
) -> tuple[int, str]:
    """Derive a deterministic 64-bit MC seed via SHA-256 over canonical config and provenance."""
    cfg_json = verify_core.canonical_json(config_dict)
    raw = f"{spec_hash}|{data_fingerprint}|{cfg_json}|{engine_id}".encode()
    digest = hashlib.sha256(raw).hexdigest()[:16]
    return int(digest, 16), digest


def _path_seed_64(base_seed: int, path_idx: int) -> int:
    """SplitMix64 avalanche producing an orthogonal 64-bit seed per path (chunk-invariant)."""
    mask = 0xFFFFFFFFFFFFFFFF
    z = (base_seed + ((path_idx + 1) * 0x9E3779B97F4A7C15)) & mask
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & mask
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & mask
    return (z ^ (z >> 31)) & mask


def _finite_float(val: float | np.floating[Any] | None) -> float | None:
    if val is None:
        return None
    else:
        fval = float(val)
        return fval if math.isfinite(fval) else None


def _validate_iso_dates(dates: Sequence[str]) -> bool:
    prev: str | None = None
    for raw in dates:
        if not isinstance(raw, str) or len(raw) != 10:
            return False
        else:
            pass
        try:
            parsed = date.fromisoformat(raw).isoformat()
        except ValueError:
            return False
        if parsed != raw:
            return False
        else:
            pass
        if prev is not None and raw <= prev:
            return False
        else:
            pass
        prev = raw
    return True


def _to_clean_1d(
    values: Sequence[float | None] | np.ndarray,
) -> tuple[np.ndarray | None, McMissingReason | None]:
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
    matrix: Sequence[Sequence[float | None]] | np.ndarray,
) -> tuple[np.ndarray | None, McMissingReason | None]:
    if isinstance(matrix, np.ndarray):
        if matrix.ndim != 2:
            return None, "invalid_parameter"
        else:
            pass
        if matrix.dtype == bool:
            return None, "non_finite_input"
        else:
            pass
        if matrix.dtype == object:
            rows_seq: Sequence[Sequence[Any]] = matrix.tolist()
        else:
            arr = np.asarray(matrix, dtype=np.float64)
            if not bool(np.all(np.isfinite(arr))):
                return None, "non_finite_input"
            else:
                return arr, None
    else:
        rows_seq = matrix

    if not rows_seq:
        return None, "insufficient_obs"
    else:
        pass
    width = len(rows_seq[0])
    if width < 1:
        return None, "invalid_parameter"
    else:
        pass
    out: list[list[float]] = []
    for row in rows_seq:
        if len(row) != width:
            return None, "length_mismatch"
        else:
            pass
        clean_r: list[float] = []
        for item in row:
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
                clean_r.append(fval)
        out.append(clean_r)
    return np.asarray(out, dtype=np.float64), None


def _resolve_split_slice(
    n_total: int,
    dates: Sequence[str] | None,
    *,
    split: McSplitMode,
    dev_cutoff_date: str,
) -> tuple[int | None, tuple[str, ...] | None, McMissingReason | None]:
    """Return `(effective_len, effective_dates, err)` applying strict Dev physical truncation."""
    if split not in ("dev_only", "full_unsealed"):
        return None, None, "invalid_parameter"
    else:
        pass
    if dates is None:
        return n_total, None, None
    else:
        pass
    if len(dates) != n_total:
        return None, None, "length_mismatch"
    else:
        pass
    if not _validate_iso_dates(dates):
        return None, None, "invalid_dates"
    else:
        pass
    if split == "dev_only":
        try:
            parsed_cut = date.fromisoformat(dev_cutoff_date).isoformat()
        except ValueError:
            return None, None, "invalid_dates"
        if parsed_cut != dev_cutoff_date:
            return None, None, "invalid_dates"
        else:
            pass
        eff_dates = tuple(d for d in dates if d < dev_cutoff_date)
        return len(eff_dates), eff_dates, None
    else:
        return n_total, tuple(dates), None


def _hash_mc_inputs(
    *,
    split: McSplitMode,
    dev_cutoff_date: str,
    dates: tuple[str, ...] | None,
    arrays: Sequence[tuple[str, np.ndarray]],
    labels: Sequence[str] | None = None,
) -> str:
    """Compute SHA-256 fingerprint strictly over the post-truncation MC inputs."""
    h = hashlib.sha256()
    h.update(f"mc_split={split}|cutoff={dev_cutoff_date}\n".encode())
    if dates is not None:
        h.update(f"dates:{len(dates)}\n".encode())
        for d in dates:
            h.update(f"{d}\n".encode())
    else:
        pass
    for name, arr in arrays:
        h.update(f"arr:{name}:{arr.shape}\n".encode())
        # Normalize -0.0 -> +0.0 before hashing bytes.
        norm = np.where(arr == 0.0, 0.0, arr).astype("<f8", copy=False)
        h.update(norm.tobytes())
    if labels is not None:
        h.update(f"labels:{len(labels)}\n".encode())
        for lb in labels:
            h.update(f"{lb}\n".encode())
    else:
        pass
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Unified Output Schema (`MonteCarloReport` + `JointParamPerturbationResult`)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class QuantileSummary:
    """Standardized distribution summary (`p01..p99`, mean, std) — strictly finite."""

    p01: float
    p05: float
    p25: float
    p50: float
    p75: float
    p95: float
    p99: float
    mean: float
    std: float

    def to_dict(self) -> dict[str, float]:
        return {
            "p01": self.p01,
            "p05": self.p05,
            "p25": self.p25,
            "p50": self.p50,
            "p75": self.p75,
            "p95": self.p95,
            "p99": self.p99,
            "mean": self.mean,
            "std": self.std,
        }


@dataclass(frozen=True)
class EquityFanPoint:
    """Compact monthly equity quantile slice for Read-Only Board fan chart."""

    step_session: int
    p05: float
    p25: float
    p50: float
    p75: float
    p95: float
    bench_b_p50: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_session": self.step_session,
            "p05": self.p05,
            "p25": self.p25,
            "p50": self.p50,
            "p75": self.p75,
            "p95": self.p95,
            "bench_b_p50": self.bench_b_p50,
        }


@dataclass(frozen=True)
class DrawdownFanPoint:
    """Compact monthly drawdown (%) quantile slice for Read-Only Board fan chart."""

    step_session: int
    p50: float
    p75: float
    p95: float
    p99: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_session": self.step_session,
            "p50": self.p50,
            "p75": self.p75,
            "p95": self.p95,
            "p99": self.p99,
        }


@dataclass(frozen=True)
class EmpiricalHistogram:
    """True empirical histogram computed directly over all simulated Monte Carlo paths."""

    bin_edges: tuple[float, ...]
    counts: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "bin_edges": list(self.bin_edges),
            "counts": list(self.counts),
        }


@dataclass(frozen=True)
class MonteCarloReport:
    """Unified JSON-safe Monte Carlo simulation distribution, tail risk & fan-chart report."""

    mc_version: str
    engine: McEngineId
    scenario_id: str
    spec_hash: str
    data_fingerprint: str
    mc_seed: str
    split: McSplitMode
    n_obs_input: int
    n_paths: int
    horizon_sessions: int
    mean_block_length: int | None
    assumptions_note: str
    terminal_return_pct: QuantileSummary | None
    cagr_pct: QuantileSummary | None
    active_cagr_pp: QuantileSummary | None
    max_drawdown_pct: QuantileSummary | None
    time_under_water_sessions: QuantileSummary | None
    sharpe_ann: QuantileSummary | None
    ulcer_index_pct: QuantileSummary | None
    calmar_ratio: QuantileSummary | None
    prob_loss: float | None
    prob_underperform_bench_b: float | None
    prob_dd_exceeds: Mapping[str, float]
    prob_tuw_exceeds_1y: float | None
    prob_tuw_exceeds_2y: float | None
    ruin_threshold_pct: float | None
    prob_ruin_or_stopout: float | None
    es_95_terminal_return_pct: float | None
    es_95_max_drawdown_pct: float | None
    observed_path_percentile_rank: float | None
    equity_fan: tuple[EquityFanPoint, ...]
    drawdown_fan: tuple[DrawdownFanPoint, ...]
    valid: bool
    missing_reason: McMissingReason | None = None
    sample_paths: tuple[tuple[float, ...], ...] = ()
    sample_dd_paths: tuple[tuple[float, ...], ...] = ()
    sample_path_steps: tuple[int, ...] = ()
    sample_path_tags: tuple[str, ...] = ()
    terminal_cagr_hist: EmpiricalHistogram | None = None
    terminal_mdd_hist: EmpiricalHistogram | None = None
    terminal_tuw_hist: EmpiricalHistogram | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mc_version": self.mc_version,
            "engine": self.engine,
            "scenario_id": self.scenario_id,
            "spec_hash": self.spec_hash,
            "data_fingerprint": self.data_fingerprint,
            "mc_seed": self.mc_seed,
            "split": self.split,
            "n_obs_input": self.n_obs_input,
            "n_paths": self.n_paths,
            "horizon_sessions": self.horizon_sessions,
            "mean_block_length": self.mean_block_length,
            "assumptions_note": self.assumptions_note,
            "terminal_return_pct": (
                self.terminal_return_pct.to_dict() if self.terminal_return_pct is not None else None
            ),
            "cagr_pct": self.cagr_pct.to_dict() if self.cagr_pct is not None else None,
            "active_cagr_pp": (
                self.active_cagr_pp.to_dict() if self.active_cagr_pp is not None else None
            ),
            "max_drawdown_pct": (
                self.max_drawdown_pct.to_dict() if self.max_drawdown_pct is not None else None
            ),
            "time_under_water_sessions": (
                self.time_under_water_sessions.to_dict()
                if self.time_under_water_sessions is not None
                else None
            ),
            "sharpe_ann": self.sharpe_ann.to_dict() if self.sharpe_ann is not None else None,
            "ulcer_index_pct": (
                self.ulcer_index_pct.to_dict() if self.ulcer_index_pct is not None else None
            ),
            "calmar_ratio": self.calmar_ratio.to_dict() if self.calmar_ratio is not None else None,
            "prob_loss": self.prob_loss,
            "prob_underperform_bench_b": self.prob_underperform_bench_b,
            "prob_dd_exceeds": dict(self.prob_dd_exceeds),
            "prob_tuw_exceeds_1y": self.prob_tuw_exceeds_1y,
            "prob_tuw_exceeds_2y": self.prob_tuw_exceeds_2y,
            "ruin_threshold_pct": self.ruin_threshold_pct,
            "prob_ruin_or_stopout": self.prob_ruin_or_stopout,
            "es_95_terminal_return_pct": self.es_95_terminal_return_pct,
            "es_95_max_drawdown_pct": self.es_95_max_drawdown_pct,
            "observed_path_percentile_rank": self.observed_path_percentile_rank,
            "equity_fan": [pt.to_dict() for pt in self.equity_fan],
            "drawdown_fan": [pt.to_dict() for pt in self.drawdown_fan],
            "sample_paths": [list(path) for path in self.sample_paths],
            "sample_dd_paths": [list(path) for path in self.sample_dd_paths],
            "sample_path_steps": list(self.sample_path_steps),
            "sample_path_tags": list(self.sample_path_tags),
            "terminal_cagr_hist": (
                self.terminal_cagr_hist.to_dict() if self.terminal_cagr_hist is not None else None
            ),
            "terminal_mdd_hist": (
                self.terminal_mdd_hist.to_dict() if self.terminal_mdd_hist is not None else None
            ),
            "terminal_tuw_hist": (
                self.terminal_tuw_hist.to_dict() if self.terminal_tuw_hist is not None else None
            ),
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def _fail_report(
    *,
    engine: McEngineId,
    scenario_id: str,
    spec_hash: str,
    data_fingerprint: str,
    mc_seed: str,
    split: McSplitMode,
    n_obs_input: int,
    n_paths: int,
    horizon_sessions: int,
    ruin_threshold_pct: float,
    reason: McMissingReason,
    assumptions_note: str = "",
) -> MonteCarloReport:
    return MonteCarloReport(
        mc_version=MC_VERSION,
        engine=engine,
        scenario_id=scenario_id,
        spec_hash=spec_hash,
        data_fingerprint=data_fingerprint,
        mc_seed=mc_seed,
        split=split,
        n_obs_input=n_obs_input,
        n_paths=n_paths,
        horizon_sessions=horizon_sessions,
        mean_block_length=None,
        assumptions_note=assumptions_note,
        terminal_return_pct=None,
        cagr_pct=None,
        active_cagr_pp=None,
        max_drawdown_pct=None,
        time_under_water_sessions=None,
        sharpe_ann=None,
        ulcer_index_pct=None,
        calmar_ratio=None,
        prob_loss=None,
        prob_underperform_bench_b=None,
        prob_dd_exceeds={},
        prob_tuw_exceeds_1y=None,
        prob_tuw_exceeds_2y=None,
        ruin_threshold_pct=_finite_float(ruin_threshold_pct),
        prob_ruin_or_stopout=None,
        es_95_terminal_return_pct=None,
        es_95_max_drawdown_pct=None,
        observed_path_percentile_rank=None,
        equity_fan=(),
        drawdown_fan=(),
        valid=False,
        missing_reason=reason,
    )


# ---------------------------------------------------------------------------
# Vectorized Path Risk & Fan-Chart Aggregation
# ---------------------------------------------------------------------------


def _summarize_quantiles(values: np.ndarray) -> QuantileSummary | None:
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return None
    else:
        pass
    qs = np.quantile(finite, [0.01, 0.05, 0.25, 0.50, 0.75, 0.95, 0.99], method="linear")
    mean_v = float(np.mean(finite))
    std_v = float(np.std(finite, ddof=1)) if finite.size > 1 else 0.0
    if not (bool(np.all(np.isfinite(qs))) and math.isfinite(mean_v) and math.isfinite(std_v)):
        return None
    else:
        return QuantileSummary(
            p01=float(qs[0]),
            p05=float(qs[1]),
            p25=float(qs[2]),
            p50=float(qs[3]),
            p75=float(qs[4]),
            p95=float(qs[5]),
            p99=float(qs[6]),
            mean=mean_v,
            std=std_v,
        )


def _acerbi_tasche_lower_tail_mean(values: np.ndarray, tail_prob: float = 0.05) -> float | None:
    """Exact discrete ES on lower tail (e.g. worst 5% terminal returns)."""
    finite = values[np.isfinite(values)]
    n = int(finite.size)
    if n == 0:
        return None
    else:
        pass
    ordered = np.sort(finite)
    mass = float(n) * tail_prob
    k = int(math.floor(mass))
    if k <= 0:
        return _finite_float(ordered[0])
    elif k >= n:
        return _finite_float(np.mean(ordered))
    else:
        frac = mass - float(k)
        tot = float(np.sum(ordered[:k])) + frac * float(ordered[k])
        return _finite_float(tot / mass)


def _acerbi_tasche_upper_tail_mean(values: np.ndarray, tail_prob: float = 0.05) -> float | None:
    """Exact discrete ES on upper tail (e.g. worst 5% largest MaxDD)."""
    neg = _acerbi_tasche_lower_tail_mean(-values, tail_prob=tail_prob)
    return None if neg is None else -neg


def _build_fan_steps(horizon: int, fan_step: int) -> tuple[int, ...]:
    steps = list(range(0, horizon + 1, fan_step))
    if steps[-1] != horizon:
        steps.append(horizon)
    else:
        pass
    return tuple(steps)


def _compute_observed_cagr_pct(returns: np.ndarray) -> float | None:
    n = int(returns.size)
    if n == 0:
        return None
    else:
        pass
    gross = 1.0 + returns
    if bool(np.any(gross <= 0.0)):
        return -100.0
    else:
        log_mean = float(np.mean(np.log(gross)))
        return _finite_float(math.expm1(log_mean * TRADING_DAYS_PER_YEAR) * 100.0)


def _evaluate_chunk_metrics(
    r_strat: np.ndarray,
    r_bench: np.ndarray | None,
    fan_steps: tuple[int, ...],
    *,
    log1p_strat: np.ndarray | None = None,
    log1p_bench: np.ndarray | None = None,
) -> dict[str, np.ndarray]:
    """Vectorized per-path log-space ruin-masked metrics (bitwise chunk-size invariant)."""
    n_chunk, horizon = r_strat.shape
    ann_exp = TRADING_DAYS_PER_YEAR / float(horizon)
    n_fan = len(fan_steps)
    eq_fan_chunk = np.empty((n_chunk, n_fan), dtype=np.float64)
    dd_fan_chunk = np.empty((n_chunk, n_fan), dtype=np.float64)

    mean_r = np.mean(r_strat, axis=1)
    if horizon > 1:
        std_r = np.std(r_strat, axis=1, ddof=1)
        sharpe = np.where(
            std_r > 1e-12, (mean_r / np.where(std_r > 1e-12, std_r, 1.0)) * SQRT_252, np.nan
        )
    else:
        sharpe = np.full(n_chunk, np.nan, dtype=np.float64)

    # Unconditional per-path log-space accumulation with per-step ruin mask (zero chunk-level
    # branching on value semantics => exact bitwise chunk_size invariance and zero overflow).
    if log1p_strat is not None:
        ruined: np.ndarray | None = None
        buf = log1p_strat
    else:
        is_ruin = r_strat <= -1.0 + 1e-12
        if bool(np.any(is_ruin)):
            ruined = np.maximum.accumulate(is_ruin, axis=1)
            safe_r = np.where(is_ruin, 0.0, r_strat)
            del is_ruin
            buf = np.log1p(safe_r)
            del safe_r
        else:
            del is_ruin
            ruined = None
            buf = np.log1p(r_strat)
    np.cumsum(buf, axis=1, out=buf)

    term_log_eq = buf[:, -1].copy()
    if ruined is not None:
        term_ruined = ruined[:, -1]
        term_ret_pct = np.where(
            term_ruined,
            -100.0,
            np.expm1(np.minimum(term_log_eq, LOG_EQ_CAP)) * 100.0,
        )
        cagr_pct = np.where(
            term_ruined,
            -100.0,
            np.expm1(np.minimum(term_log_eq * ann_exp, LOG_EQ_CAP)) * 100.0,
        )
    else:
        term_ret_pct = np.expm1(np.minimum(term_log_eq, LOG_EQ_CAP)) * 100.0
        cagr_pct = np.expm1(np.minimum(term_log_eq * ann_exp, LOG_EQ_CAP)) * 100.0

    nz_fi = [fi for fi, s in enumerate(fan_steps) if s > 0]
    nz_cols = np.asarray([fan_steps[fi] - 1 for fi in nz_fi], dtype=np.intp)
    for fi, step in enumerate(fan_steps):
        if step == 0:
            eq_fan_chunk[:, fi] = 1.0
            dd_fan_chunk[:, fi] = 0.0
        else:
            pass
    if nz_fi:
        eq_slices = np.exp(np.minimum(buf[:, nz_cols], LOG_EQ_CAP))
        if ruined is not None:
            eq_fan_chunk[:, nz_fi] = np.where(ruined[:, nz_cols], 0.0, eq_slices)
        else:
            eq_fan_chunk[:, nz_fi] = eq_slices
    else:
        pass

    log_peak = np.maximum.accumulate(buf, axis=1)
    np.maximum(0.0, log_peak, out=log_peak)
    buf -= log_peak
    del log_peak
    np.expm1(buf, out=buf)
    np.negative(buf, out=buf)
    np.clip(buf, 0.0, 1.0, out=buf)
    if ruined is not None:
        buf[ruined] = 1.0
        del ruined
    else:
        pass

    max_dd_pct = np.max(buf, axis=1) * 100.0
    if nz_fi:
        dd_fan_chunk[:, nz_fi] = buf[:, nz_cols] * 100.0
    else:
        pass

    # Vectorized exact max consecutive underwater sessions (zero Python inner loop).
    uw = buf > 1e-12
    buf *= buf
    ulcer_pct = np.sqrt(np.mean(buf, axis=1)) * 100.0
    del buf

    csum_uw = np.cumsum(uw, axis=1, dtype=np.int32)
    reset = np.where(uw, 0, csum_uw)
    del uw
    np.maximum.accumulate(reset, axis=1, out=reset)
    csum_uw -= reset
    del reset
    max_tuw = np.max(csum_uw, axis=1).astype(np.float64)
    del csum_uw

    calmar = np.where(
        max_dd_pct > 1e-9,
        cagr_pct / np.where(max_dd_pct > 1e-9, max_dd_pct, 1.0),
        np.nan,
    )

    out: dict[str, np.ndarray] = {
        "term_ret_pct": term_ret_pct,
        "cagr_pct": cagr_pct,
        "max_dd_pct": max_dd_pct,
        "max_tuw": max_tuw,
        "sharpe": sharpe,
        "ulcer_pct": ulcer_pct,
        "calmar": calmar,
        "eq_fan": eq_fan_chunk,
        "dd_fan": dd_fan_chunk,
    }

    if r_bench is not None:
        bench_fan_chunk = np.empty((n_chunk, n_fan), dtype=np.float64)
        single_bench = r_bench.ndim == 2 and r_bench.shape[0] == 1 and n_chunk > 1
        if log1p_bench is not None:
            ruined_b: np.ndarray | None = None
            buf_b = log1p_bench
        else:
            is_ruin_b = r_bench <= -1.0 + 1e-12
            if bool(np.any(is_ruin_b)):
                ruined_b = np.maximum.accumulate(is_ruin_b, axis=1)
                safe_b = np.where(is_ruin_b, 0.0, r_bench)
                del is_ruin_b
                buf_b = np.log1p(safe_b)
                del safe_b
            else:
                del is_ruin_b
                ruined_b = None
                buf_b = np.log1p(r_bench)
        np.cumsum(buf_b, axis=1, out=buf_b)
        if ruined_b is not None:
            cagr_b = np.where(
                ruined_b[:, -1],
                -100.0,
                np.expm1(np.minimum(buf_b[:, -1] * ann_exp, LOG_EQ_CAP)) * 100.0,
            )
        else:
            cagr_b = np.expm1(np.minimum(buf_b[:, -1] * ann_exp, LOG_EQ_CAP)) * 100.0
        for fi, step in enumerate(fan_steps):
            if step == 0:
                bench_fan_chunk[:, fi] = 1.0
            else:
                pass
        if nz_fi:
            b_slices = np.exp(np.minimum(buf_b[:, nz_cols], LOG_EQ_CAP))
            if ruined_b is not None:
                b_vals = np.where(ruined_b[:, nz_cols], 0.0, b_slices)
            else:
                b_vals = b_slices
            bench_fan_chunk[:, nz_fi] = b_vals
        else:
            pass
        del buf_b, ruined_b
        out["active_cagr_pp"] = cagr_pct - (float(cagr_b[0]) if single_bench else cagr_b)
        out["bench_fan"] = bench_fan_chunk
    else:
        pass

    return out


def _alloc_chunk_metrics(n_chunk: int, n_fan: int, has_bench: bool) -> dict[str, np.ndarray]:
    out: dict[str, np.ndarray] = {
        "term_ret_pct": np.empty(n_chunk, dtype=np.float64),
        "cagr_pct": np.empty(n_chunk, dtype=np.float64),
        "max_dd_pct": np.empty(n_chunk, dtype=np.float64),
        "max_tuw": np.empty(n_chunk, dtype=np.float64),
        "sharpe": np.empty(n_chunk, dtype=np.float64),
        "ulcer_pct": np.empty(n_chunk, dtype=np.float64),
        "calmar": np.empty(n_chunk, dtype=np.float64),
        "eq_fan": np.empty((n_chunk, n_fan), dtype=np.float64),
        "dd_fan": np.empty((n_chunk, n_fan), dtype=np.float64),
    }
    if has_bench:
        out["active_cagr_pp"] = np.empty(n_chunk, dtype=np.float64)
        out["bench_fan"] = np.empty((n_chunk, n_fan), dtype=np.float64)
    else:
        pass
    return out


def _copy_stripe_metrics(
    out: dict[str, np.ndarray],
    sub_m: dict[str, np.ndarray],
    s0: int,
    s1: int,
    has_bench: bool,
) -> None:
    out["term_ret_pct"][s0:s1] = sub_m["term_ret_pct"]
    out["cagr_pct"][s0:s1] = sub_m["cagr_pct"]
    out["max_dd_pct"][s0:s1] = sub_m["max_dd_pct"]
    out["max_tuw"][s0:s1] = sub_m["max_tuw"]
    out["sharpe"][s0:s1] = sub_m["sharpe"]
    out["ulcer_pct"][s0:s1] = sub_m["ulcer_pct"]
    out["calmar"][s0:s1] = sub_m["calmar"]
    out["eq_fan"][s0:s1, :] = sub_m["eq_fan"]
    out["dd_fan"][s0:s1, :] = sub_m["dd_fan"]
    if has_bench:
        out["active_cagr_pp"][s0:s1] = sub_m["active_cagr_pp"]
        out["bench_fan"][s0:s1, :] = sub_m["bench_fan"]
    else:
        pass


def _evaluate_indexed_chunk_metrics(
    idx_mat: np.ndarray,
    strat_arr: np.ndarray,
    bench_arr: np.ndarray | None,
    fan_steps: tuple[int, ...],
    stripe_size: int = 200,
    *,
    log1p_strat_1d: np.ndarray | None = None,
    log1p_bench_1d: np.ndarray | None = None,
) -> dict[str, np.ndarray]:
    """Evaluate metrics for an `(M, H)` int32 index chunk in bounded-RAM stripes."""
    n_chunk = int(idx_mat.shape[0])
    has_bench = bench_arr is not None
    out = _alloc_chunk_metrics(n_chunk, len(fan_steps), has_bench)
    no_ruin_s = not bool(np.any(strat_arr <= -1.0 + 1e-12))
    lp_s_1d = (
        (log1p_strat_1d if log1p_strat_1d is not None else np.log1p(strat_arr))
        if no_ruin_s
        else None
    )
    no_ruin_b = bench_arr is not None and not bool(np.any(bench_arr <= -1.0 + 1e-12))
    lp_b_1d = (
        (log1p_bench_1d if log1p_bench_1d is not None else np.log1p(bench_arr))
        if (bench_arr is not None and no_ruin_b)
        else None
    )

    s0 = 0
    while s0 < n_chunk:
        s1 = min(n_chunk, s0 + stripe_size)
        sub_idx = idx_mat[s0:s1]
        r_s = strat_arr[sub_idx]
        lp_s = lp_s_1d[sub_idx] if lp_s_1d is not None else None
        r_b = bench_arr[sub_idx] if bench_arr is not None else None
        lp_b = lp_b_1d[sub_idx] if lp_b_1d is not None else None
        sub_m = _evaluate_chunk_metrics(r_s, r_b, fan_steps, log1p_strat=lp_s, log1p_bench=lp_b)
        del r_s, r_b, lp_s, lp_b
        _copy_stripe_metrics(out, sub_m, s0, s1, has_bench)
        del sub_m
        s0 = s1

    return out


def _compact_strict_edges(edges: np.ndarray, digits: int) -> tuple[float, ...]:
    rounded = tuple(round(float(e), digits) for e in edges)
    if all(rounded[i] < rounded[i + 1] for i in range(len(rounded) - 1)):
        return rounded
    else:
        return tuple(float(e) for e in edges)


def _compute_empirical_histogram(
    values: np.ndarray,
    *,
    n_bins: int = DEFAULT_EMPIRICAL_HIST_BINS,
    lower_clip: float | None = None,
    edge_digits: int = 3,
) -> EmpiricalHistogram | None:
    """Compute a true empirical histogram directly over simulated paths (`sum(counts)==n_valid`)."""
    finite_vals = values[np.isfinite(values)]
    n_valid = int(finite_vals.size)
    if n_valid < 1 or n_bins < 1:
        return None
    else:
        pass
    vmin = float(np.min(finite_vals))
    vmax = float(np.max(finite_vals))
    lo = max(float(lower_clip), vmin) if lower_clip is not None else vmin
    if vmax - lo <= 1e-9:
        center = vmin
        if lower_clip is not None:
            span_lo = max(float(lower_clip), center - 0.5)
            span_hi = span_lo + 1.0
        else:
            span_lo = center - 0.5
            span_hi = center + 0.5
        edges = np.linspace(span_lo, span_hi, n_bins + 1)
        counts = [0] * n_bins
        bin_idx = int(np.searchsorted(edges, center, side="right")) - 1
        bin_idx = max(0, min(n_bins - 1, bin_idx))
        counts[bin_idx] = n_valid
        return EmpiricalHistogram(
            bin_edges=_compact_strict_edges(edges, edge_digits),
            counts=tuple(counts),
        )
    else:
        counts_arr, edges_arr = np.histogram(finite_vals, bins=n_bins, range=(lo, vmax))
        return EmpiricalHistogram(
            bin_edges=_compact_strict_edges(edges_arr, edge_digits),
            counts=tuple(int(c) for c in counts_arr),
        )


def _extract_stratified_sample_paths(
    eq_fan_all: np.ndarray,
    dd_fan_all: np.ndarray,
    fan_steps: tuple[int, ...],
    term_all: np.ndarray,
    mdd_all: np.ndarray,
    tuw_all: np.ndarray,
    *,
    max_paths: int = DEFAULT_SAMPLE_PATHS,
    max_points: int = DEFAULT_SAMPLE_PATH_MAX_POINTS,
) -> tuple[
    tuple[tuple[float, ...], ...],
    tuple[tuple[float, ...], ...],
    tuple[int, ...],
    tuple[str, ...],
]:
    """Deterministically select up to 20 stratified trajectories sorted by terminal equity.

    Consumes ZERO RNG draws and breaks ties stably via `(term_all, mdd_all, path_idx)`,
    guaranteeing exact bitwise chunk-size invariance across arbitrary `chunk_size` values
    while keeping full 5Y JSON reports compact (`< 20 KB`).
    """
    n_paths = int(term_all.size)
    n_fan = len(fan_steps)
    if n_paths < 1 or max_paths < 1 or n_fan < 1:
        return (), (), (), ()
    else:
        pass

    if n_fan <= max_points:
        col_indices = list(range(n_fan))
    else:
        raw_cols = np.round(np.linspace(0, n_fan - 1, max_points)).astype(np.int64).tolist()
        col_indices = []
        for ci in raw_cols:
            if not col_indices or col_indices[-1] != ci:
                col_indices.append(ci)
            else:
                pass
    col_arr = np.asarray(col_indices, dtype=np.intp)
    sampled_steps = tuple(int(fan_steps[ci]) for ci in col_indices)

    order = np.lexsort((np.arange(n_paths, dtype=np.int64), mdd_all, term_all))
    k = min(int(max_paths), n_paths)
    if k == n_paths:
        ranks = np.arange(n_paths, dtype=np.int64)
    else:
        ranks = np.round(np.linspace(0, n_paths - 1, k)).astype(np.int64)
    seen_ranks: list[int] = []
    for r_pos in ranks.tolist():
        if not seen_ranks or seen_ranks[-1] != r_pos:
            seen_ranks.append(r_pos)
        else:
            pass

    worst_mdd_idx = int(np.argmax(mdd_all))
    longest_tuw_idx = int(np.argmax(tuw_all))
    p05_rank = int(round(0.05 * max(0, n_paths - 1)))
    p50_rank = int(round(0.50 * max(0, n_paths - 1)))
    p95_rank = int(round(0.95 * max(0, n_paths - 1)))

    p05_slot = min(seen_ranks, key=lambda r: abs(r - p05_rank))
    p50_slot = min(seen_ranks, key=lambda r: abs(r - p50_rank))
    p95_slot = min(seen_ranks, key=lambda r: abs(r - p95_rank))

    eq_out: list[tuple[float, ...]] = []
    dd_out: list[tuple[float, ...]] = []
    tags_out: list[str] = []
    denom = float(max(1, n_paths - 1))
    for r_pos in seen_ranks:
        p_idx = int(order[r_pos])
        rank_pct = round(100.0 * float(r_pos) / denom, 1)
        if p_idx == worst_mdd_idx:
            tag = "worst_mdd"
        elif p_idx == longest_tuw_idx:
            tag = "longest_tuw"
        elif r_pos == p50_slot:
            tag = "p50"
        elif r_pos == p05_slot:
            tag = "p05"
        elif r_pos == p95_slot:
            tag = "p95"
        else:
            tag = f"q{int(round(rank_pct)):02d}"
        eq_out.append(tuple(round(float(v), 3) for v in eq_fan_all[p_idx, col_arr].tolist()))
        dd_out.append(tuple(round(float(v), 1) for v in dd_fan_all[p_idx, col_arr].tolist()))
        tags_out.append(tag)
    return tuple(eq_out), tuple(dd_out), sampled_steps, tuple(tags_out)


def _run_chunked_simulation(
    *,
    engine: McEngineId,
    scenario_id: str,
    spec_hash: str,
    data_fingerprint: str,
    mc_seed_hex: str,
    split: McSplitMode,
    n_obs_input: int,
    n_paths: int,
    horizon_sessions: int,
    mean_block_length: int | None,
    assumptions_note: str,
    observed_cagr_pct: float | None,
    has_benchmark: bool,
    ruin_threshold_pct: float,
    dd_thresholds_pct: Sequence[int],
    fan_step: int,
    chunk_size: int,
    chunk_evaluator: Callable[[int, int, tuple[int, ...]], dict[str, np.ndarray]],
) -> MonteCarloReport:
    """Execute a chunked simulation loop and assemble the unified `MonteCarloReport`."""
    fan_steps = _build_fan_steps(horizon_sessions, fan_step)
    n_fan = len(fan_steps)

    term_all = np.empty(n_paths, dtype=np.float64)
    cagr_all = np.empty(n_paths, dtype=np.float64)
    mdd_all = np.empty(n_paths, dtype=np.float64)
    tuw_all = np.empty(n_paths, dtype=np.float64)
    sharpe_all = np.empty(n_paths, dtype=np.float64)
    ulcer_all = np.empty(n_paths, dtype=np.float64)
    calmar_all = np.empty(n_paths, dtype=np.float64)
    active_all = np.empty(n_paths, dtype=np.float64) if has_benchmark else None
    eq_fan_all = np.empty((n_paths, n_fan), dtype=np.float64)
    dd_fan_all = np.empty((n_paths, n_fan), dtype=np.float64)
    bench_fan_all = np.empty((n_paths, n_fan), dtype=np.float64) if has_benchmark else None

    start = 0
    while start < n_paths:
        end = min(n_paths, start + chunk_size)
        chunk_m = chunk_evaluator(start, end, fan_steps)
        term_all[start:end] = chunk_m["term_ret_pct"]
        cagr_all[start:end] = chunk_m["cagr_pct"]
        mdd_all[start:end] = chunk_m["max_dd_pct"]
        tuw_all[start:end] = chunk_m["max_tuw"]
        sharpe_all[start:end] = chunk_m["sharpe"]
        ulcer_all[start:end] = chunk_m["ulcer_pct"]
        calmar_all[start:end] = chunk_m["calmar"]
        eq_fan_all[start:end, :] = chunk_m["eq_fan"]
        dd_fan_all[start:end, :] = chunk_m["dd_fan"]
        if active_all is not None and bench_fan_all is not None:
            active_all[start:end] = chunk_m["active_cagr_pp"]
            bench_fan_all[start:end, :] = chunk_m["bench_fan"]
        else:
            pass
        del chunk_m
        start = end

    # Assemble compact fan chart curves (4dp equity / 2dp drawdown => < 10 KB compact JSON).
    eq_qs = np.quantile(eq_fan_all, [0.05, 0.25, 0.50, 0.75, 0.95], axis=0, method="linear")
    dd_qs = np.quantile(dd_fan_all, [0.50, 0.75, 0.95, 0.99], axis=0, method="linear")
    bench_p50 = (
        np.quantile(bench_fan_all, 0.50, axis=0, method="linear")
        if bench_fan_all is not None
        else None
    )

    eq_fan_pts: list[EquityFanPoint] = []
    dd_fan_pts: list[DrawdownFanPoint] = []
    for fi, step in enumerate(fan_steps):
        eq_fan_pts.append(
            EquityFanPoint(
                step_session=step,
                p05=round(float(eq_qs[0, fi]), 4),
                p25=round(float(eq_qs[1, fi]), 4),
                p50=round(float(eq_qs[2, fi]), 4),
                p75=round(float(eq_qs[3, fi]), 4),
                p95=round(float(eq_qs[4, fi]), 4),
                bench_b_p50=round(float(bench_p50[fi]), 4) if bench_p50 is not None else None,
            )
        )
        dd_fan_pts.append(
            DrawdownFanPoint(
                step_session=step,
                p50=round(float(dd_qs[0, fi]), 2),
                p75=round(float(dd_qs[1, fi]), 2),
                p95=round(float(dd_qs[2, fi]), 2),
                p99=round(float(dd_qs[3, fi]), 2),
            )
        )

    prob_dd = {str(int(thr)): float(np.mean(mdd_all >= float(thr))) for thr in dd_thresholds_pct}
    if observed_cagr_pct is not None and math.isfinite(observed_cagr_pct):
        obs_rank: float | None = float(np.mean(cagr_all <= observed_cagr_pct) * 100.0)
    else:
        obs_rank = None

    sample_paths, sample_dd_paths, sample_path_steps, sample_path_tags = (
        _extract_stratified_sample_paths(
            eq_fan_all,
            dd_fan_all,
            fan_steps,
            term_all,
            mdd_all,
            tuw_all,
            max_paths=DEFAULT_SAMPLE_PATHS,
            max_points=DEFAULT_SAMPLE_PATH_MAX_POINTS,
        )
    )
    cagr_hist = _compute_empirical_histogram(
        cagr_all, n_bins=DEFAULT_EMPIRICAL_HIST_BINS, edge_digits=3
    )
    mdd_hist = _compute_empirical_histogram(
        mdd_all, n_bins=DEFAULT_EMPIRICAL_HIST_BINS, lower_clip=0.0, edge_digits=2
    )
    tuw_hist = _compute_empirical_histogram(
        tuw_all, n_bins=DEFAULT_EMPIRICAL_HIST_BINS, lower_clip=0.0, edge_digits=1
    )

    return MonteCarloReport(
        mc_version=MC_VERSION,
        engine=engine,
        scenario_id=scenario_id,
        spec_hash=spec_hash,
        data_fingerprint=data_fingerprint,
        mc_seed=mc_seed_hex,
        split=split,
        n_obs_input=n_obs_input,
        n_paths=n_paths,
        horizon_sessions=horizon_sessions,
        mean_block_length=mean_block_length,
        assumptions_note=assumptions_note,
        terminal_return_pct=_summarize_quantiles(term_all),
        cagr_pct=_summarize_quantiles(cagr_all),
        active_cagr_pp=_summarize_quantiles(active_all) if active_all is not None else None,
        max_drawdown_pct=_summarize_quantiles(mdd_all),
        time_under_water_sessions=_summarize_quantiles(tuw_all),
        sharpe_ann=_summarize_quantiles(sharpe_all),
        ulcer_index_pct=_summarize_quantiles(ulcer_all),
        calmar_ratio=_summarize_quantiles(calmar_all),
        prob_loss=float(np.mean(term_all < 0.0)),
        prob_underperform_bench_b=(
            float(np.mean(active_all < 0.0)) if active_all is not None else None
        ),
        prob_dd_exceeds=prob_dd,
        prob_tuw_exceeds_1y=float(np.mean(tuw_all >= 252.0)),
        prob_tuw_exceeds_2y=float(np.mean(tuw_all >= 504.0)),
        ruin_threshold_pct=ruin_threshold_pct,
        prob_ruin_or_stopout=float(np.mean(mdd_all >= ruin_threshold_pct)),
        es_95_terminal_return_pct=_acerbi_tasche_lower_tail_mean(term_all, 0.05),
        es_95_max_drawdown_pct=_acerbi_tasche_upper_tail_mean(mdd_all, 0.05),
        observed_path_percentile_rank=obs_rank,
        equity_fan=tuple(eq_fan_pts),
        drawdown_fan=tuple(dd_fan_pts),
        valid=True,
        missing_reason=None,
        sample_paths=sample_paths,
        sample_dd_paths=sample_dd_paths,
        sample_path_steps=sample_path_steps,
        sample_path_tags=sample_path_tags,
        terminal_cagr_hist=cagr_hist,
        terminal_mdd_hist=mdd_hist,
        terminal_tuw_hist=tuw_hist,
    )


def _validate_common_mc_params(
    *,
    n_paths: int,
    horizon_sessions: int | None,
    ruin_threshold_pct: float,
    dd_thresholds_pct: Sequence[int],
    fan_step: int,
    chunk_size: int,
) -> McMissingReason | None:
    if (
        n_paths < 10
        or (horizon_sessions is not None and horizon_sessions < 2)
        or not math.isfinite(ruin_threshold_pct)
        or ruin_threshold_pct <= 0.0
        or ruin_threshold_pct > 100.0
        or fan_step < 1
        or chunk_size < 1
        or any(thr <= 0 or thr > 100 for thr in dd_thresholds_pct)
    ):
        return "invalid_parameter"
    else:
        return None


# ---------------------------------------------------------------------------
# Engine 1: Paired Stationary / Circular Block Bootstrap
# ---------------------------------------------------------------------------


def _politis_white_block_length_1d(series: np.ndarray) -> float:
    """Patton-Politis-White (2009) automatic stationary block length on one 1-D series."""
    n = int(series.size)
    if n < 40:
        return float(DEFAULT_BLOCK_FALLBACK)
    else:
        pass
    u = series - float(np.mean(series))
    gamma0 = float(np.dot(u, u)) / float(n)
    if gamma0 <= 1e-18:
        return float(DEFAULT_BLOCK_FALLBACK)
    else:
        pass
    max_lag = min(40, n // 4)
    g_sum = 0.0
    g0_long = gamma0
    m_half = max(1, max_lag // 2)
    for k in range(1, max_lag + 1):
        gamma_k = float(np.dot(u[k:], u[:-k])) / float(n)
        # Flat-top trapezoid kernel w(k/M): 1 for k <= M/2, linear taper to 0 at M.
        w_k = 1.0 if k <= m_half else max(0.0, 2.0 * (1.0 - float(k) / float(max_lag)))
        g_sum += 2.0 * w_k * float(k) * gamma_k
        g0_long += 2.0 * w_k * gamma_k
    d_sb = 2.0 * max(g0_long, 1e-18) ** 2
    if not math.isfinite(g_sum) or abs(g_sum) <= 1e-18 or d_sb <= 1e-30:
        return float(DEFAULT_BLOCK_FALLBACK)
    else:
        b_opt = ((2.0 * (g_sum * g_sum) / d_sb) * float(n)) ** (1.0 / 3.0)
        return b_opt if math.isfinite(b_opt) else float(DEFAULT_BLOCK_FALLBACK)


def estimate_auto_block_length(returns: np.ndarray) -> int:
    """Estimate deterministic auto block length capturing both return & vol-clustering memory."""
    b_ret = _politis_white_block_length_1d(returns)
    centered = returns - float(np.mean(returns))
    b_vol = _politis_white_block_length_1d(centered * centered)
    chosen = int(round(max(b_ret, b_vol)))
    return max(MIN_AUTO_BLOCK, min(MAX_AUTO_BLOCK, chosen))


def _sample_stationary_block_indices_batch(
    rng: np.random.Generator,
    batch_size: int,
    n_obs: int,
    horizon: int,
    mean_block: int,
) -> np.ndarray:
    """Vectorized Politis-Romano stationary block indices for `(batch_size, horizon)` int32."""
    if mean_block <= 1:
        return rng.integers(0, n_obs, size=(batch_size, horizon), dtype=np.int32)
    else:
        pass
    p_geo = 1.0 / float(mean_block)
    n_init = max(8, int(math.ceil(float(horizon) / float(mean_block) * 1.25)) + 16)
    lengths = rng.geometric(p_geo, size=(batch_size, n_init))
    starts = rng.integers(0, n_obs, size=(batch_size, n_init))
    row_sums = np.sum(lengths, axis=1)
    while int(np.min(row_sums)) < horizon:
        deficit = horizon - int(np.min(row_sums))
        extra_n = max(8, int(math.ceil(float(deficit) / float(mean_block) * 1.3)) + 12)
        extra_l = rng.geometric(p_geo, size=(batch_size, extra_n))
        extra_s = rng.integers(0, n_obs, size=(batch_size, extra_n))
        lengths = np.concatenate((lengths, extra_l), axis=1)
        starts = np.concatenate((starts, extra_s), axis=1)
        row_sums = row_sums + np.sum(extra_l, axis=1)

    cum = np.cumsum(lengths, axis=1)
    prev_cum = cum - lengths
    eff_len = np.clip(horizon - prev_cum, 0, lengths)
    eff_flat = eff_len.ravel()
    nz = eff_flat > 0
    nz_len = eff_flat[nz]
    nz_start = starts.ravel()[nz]
    seg_pos = np.cumsum(nz_len) - nz_len
    total_el = batch_size * horizon
    base_delta = nz_start - seg_pos
    flat_idx = (
        (np.repeat(base_delta, nz_len) + np.arange(total_el, dtype=np.int64)) % n_obs
    ).astype(np.int32, copy=False)
    return flat_idx.reshape((batch_size, horizon))


def _sample_cbb_indices_batch(
    rng: np.random.Generator,
    batch_size: int,
    n_obs: int,
    horizon: int,
    block_length: int,
) -> np.ndarray:
    """Vectorized Circular Block Bootstrap indices for `(batch_size, horizon)` int32."""
    n_blocks = int(math.ceil(float(horizon) / float(block_length)))
    starts = rng.integers(0, n_obs, size=(batch_size, n_blocks))
    offsets = np.arange(block_length, dtype=np.int64)
    idx_3d = (starts[:, :, np.newaxis] + offsets[np.newaxis, np.newaxis, :]) % n_obs
    return idx_3d.reshape((batch_size, n_blocks * block_length))[:, :horizon].astype(
        np.int32, copy=False
    )


def _sample_stationary_block_indices(
    rng: np.random.Generator,
    n_obs: int,
    horizon: int,
    mean_block: int,
) -> np.ndarray:
    """Exact Politis-Romano stationary block indices for one path (zero inner block loop)."""
    if mean_block <= 1:
        return rng.integers(0, n_obs, size=horizon)
    else:
        pass
    p_geo = 1.0 / float(mean_block)
    n_init = max(8, int(math.ceil(float(horizon) / float(mean_block))) + 32)
    starts = rng.integers(0, n_obs, size=n_init)
    lengths = rng.geometric(p_geo, size=n_init)
    total = int(np.sum(lengths))
    while total < horizon:
        extra_n = max(8, int(math.ceil(float(horizon - total) / float(mean_block))) + 16)
        starts = np.concatenate((starts, rng.integers(0, n_obs, size=extra_n)))
        extra_l = rng.geometric(p_geo, size=extra_n)
        lengths = np.concatenate((lengths, extra_l))
        total += int(np.sum(extra_l))

    cum = np.cumsum(lengths)
    trim_k = int(np.searchsorted(cum, horizon, side="left")) + 1
    starts_t = starts[:trim_k]
    lengths_t = lengths[:trim_k]
    cum_t = cum[:trim_k]
    total_t = int(cum_t[-1])
    block_pos = cum_t - lengths_t
    offsets = np.arange(total_t, dtype=np.int64) - np.repeat(block_pos, lengths_t)
    full_idx = (np.repeat(starts_t, lengths_t) + offsets) % n_obs
    return full_idx[:horizon]


def _sample_cbb_indices(
    rng: np.random.Generator,
    n_obs: int,
    horizon: int,
    block_length: int,
) -> np.ndarray:
    """Exact Circular Block Bootstrap indices for one path."""
    n_blocks = int(math.ceil(float(horizon) / float(block_length)))
    starts = rng.integers(0, n_obs, size=n_blocks)
    offsets = np.arange(block_length, dtype=np.int64)
    idx_2d = (starts[:, np.newaxis] + offsets[np.newaxis, :]) % n_obs
    return idx_2d.ravel()[:horizon]


def run_block_bootstrap_mc(
    strategy_returns: Sequence[float | None] | np.ndarray,
    *,
    benchmark_returns: Sequence[float | None] | np.ndarray | None = None,
    dates: Sequence[str] | None = None,
    method: BlockMethod = "stationary",
    mean_block_length: int | None = None,
    n_paths: int = 5_000,
    horizon_sessions: int | None = None,
    ruin_threshold_pct: float = 50.0,
    dd_thresholds_pct: Sequence[int] = DEFAULT_DD_THRESHOLDS_PCT,
    fan_step: int = DEFAULT_FAN_STEP,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    split: McSplitMode = "dev_only",
    dev_cutoff_date: str = DEFAULT_DEV_CUTOFF,
    spec_hash: str = "ad_hoc",
    data_fingerprint: str | None = None,
) -> MonteCarloReport:
    """Engine 1: Paired Politis-Romano Stationary or Circular Block Bootstrap Monte Carlo."""
    engine_id: McEngineId = (
        "stationary_block_bootstrap" if method == "stationary" else "circular_block_bootstrap"
    )
    scenario_id = "stationary_block" if method == "stationary" else "circular_block"
    n_raw = len(strategy_returns)
    h_raw = horizon_sessions if horizon_sessions is not None else n_raw
    param_err = _validate_common_mc_params(
        n_paths=n_paths,
        horizon_sessions=horizon_sessions,
        ruin_threshold_pct=ruin_threshold_pct,
        dd_thresholds_pct=dd_thresholds_pct,
        fan_step=fan_step,
        chunk_size=chunk_size,
    )
    if (
        param_err is not None
        or method not in ("stationary", "cbb")
        or (mean_block_length is not None and mean_block_length < 1)
    ):
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_raw,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="invalid_parameter",
        )
    else:
        pass

    eff_len, eff_dates, split_err = _resolve_split_slice(
        n_raw, dates, split=split, dev_cutoff_date=dev_cutoff_date
    )
    if eff_len is None or split_err is not None:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_raw,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason=split_err or "invalid_dates",
        )
    else:
        pass

    if benchmark_returns is not None and len(benchmark_returns) != n_raw:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=eff_len,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="length_mismatch",
        )
    else:
        pass

    # Physically slice BEFORE validation/fitting so post-cutoff mutations never affect Dev.
    strat_arr, s_err = _to_clean_1d(strategy_returns[:eff_len])
    if strat_arr is None or s_err is not None:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=eff_len,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason=s_err or "non_finite_input",
        )
    else:
        pass

    bench_arr: np.ndarray | None = None
    if benchmark_returns is not None:
        bench_arr, b_err = _to_clean_1d(benchmark_returns[:eff_len])
        if bench_arr is None or b_err is not None:
            return _fail_report(
                engine=engine_id,
                scenario_id=scenario_id,
                spec_hash=spec_hash,
                data_fingerprint=data_fingerprint or "",
                mc_seed="",
                split=split,
                n_obs_input=eff_len,
                n_paths=n_paths,
                horizon_sessions=max(0, h_raw),
                ruin_threshold_pct=ruin_threshold_pct,
                reason=b_err or "non_finite_input",
            )
        else:
            pass
    else:
        pass

    n_obs = int(strat_arr.size)
    if n_obs < 20:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_obs,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="insufficient_obs",
        )
    else:
        pass

    if bool(np.any(1.0 + strat_arr <= 0.0)) or (
        bench_arr is not None and bool(np.any(1.0 + bench_arr <= 0.0))
    ):
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_obs,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="non_positive_equity",
        )
    else:
        pass

    horizon = horizon_sessions if horizon_sessions is not None else n_obs
    eff_block = (
        int(mean_block_length)
        if mean_block_length is not None
        else estimate_auto_block_length(strat_arr)
    )
    eff_block = min(eff_block, n_obs)

    hash_arrays: list[tuple[str, np.ndarray]] = [("strat", strat_arr)]
    if bench_arr is not None:
        hash_arrays.append(("bench", bench_arr))
    else:
        pass
    fp = (
        data_fingerprint
        if data_fingerprint is not None
        else _hash_mc_inputs(
            split=split,
            dev_cutoff_date=dev_cutoff_date,
            dates=eff_dates,
            arrays=hash_arrays,
        )
    )
    # Exclude `chunk_size` from seed config so chunk_size never changes simulation draws.
    seed_cfg = {
        "method": method,
        "mean_block_length": eff_block,
        "n_paths": n_paths,
        "horizon_sessions": horizon,
        "split": split,
    }
    seed_int, seed_hex = derive_mc_seed(spec_hash, fp, seed_cfg, engine_id)

    def _eval_chunk(p_start: int, p_end: int, fan_steps: tuple[int, ...]) -> dict[str, np.ndarray]:
        cur_m = p_end - p_start
        idx_mat = np.empty((cur_m, horizon), dtype=np.int32)
        b_first = p_start // _MC_MICRO_BATCH
        b_last = (p_end - 1) // _MC_MICRO_BATCH
        out_pos = 0
        for b_id in range(b_first, b_last + 1):
            rng_b = np.random.Generator(np.random.PCG64(_path_seed_64(seed_int, b_id)))
            if method == "stationary":
                batch_idx = _sample_stationary_block_indices_batch(
                    rng_b, _MC_MICRO_BATCH, n_obs, horizon, eff_block
                )
            else:
                batch_idx = _sample_cbb_indices_batch(
                    rng_b, _MC_MICRO_BATCH, n_obs, horizon, eff_block
                )
            g0 = b_id * _MC_MICRO_BATCH
            lo = max(p_start, g0) - g0
            hi = min(p_end, g0 + _MC_MICRO_BATCH) - g0
            take = hi - lo
            idx_mat[out_pos : out_pos + take, :] = batch_idx[lo:hi, :]
            out_pos += take
        return _evaluate_indexed_chunk_metrics(idx_mat, strat_arr, bench_arr, fan_steps)

    block_kind = (
        f"Politis-Romano stationary geometric blocks (mean L={eff_block})"
        if method == "stationary"
        else f"Circular fixed blocks (L={eff_block})"
    )
    pair_note = (
        "paired strategy/Benchmark-B indices" if bench_arr is not None else "unpaired strategy"
    )
    note = f"{block_kind}, {pair_note}; preserves serial dependence and volatility clustering."

    return _run_chunked_simulation(
        engine=engine_id,
        scenario_id=scenario_id,
        spec_hash=spec_hash,
        data_fingerprint=fp,
        mc_seed_hex=seed_hex,
        split=split,
        n_obs_input=n_obs,
        n_paths=n_paths,
        horizon_sessions=horizon,
        mean_block_length=eff_block,
        assumptions_note=note,
        observed_cagr_pct=_compute_observed_cagr_pct(strat_arr),
        has_benchmark=(bench_arr is not None),
        ruin_threshold_pct=ruin_threshold_pct,
        dd_thresholds_pct=dd_thresholds_pct,
        fan_step=fan_step,
        chunk_size=chunk_size,
        chunk_evaluator=_eval_chunk,
    )


# ---------------------------------------------------------------------------
# Engine 2: Causal Timing-Jitter, Friction-Shock & Joint Parameter Perturbation
# ---------------------------------------------------------------------------


def _resolve_causal_timing_jitter_sources_batch(
    rebalance_mask: np.ndarray,
    delays_2d: np.ndarray,
) -> np.ndarray:
    """Vectorized causal source-index resolver for `delay in {0, 1, 2}` (`np.maximum.accumulate`).

    For every path `p` and session `t`, returns the exact latest rebalance source index
    `s <= t` such that `rebalance_mask[s]` and `s + delays_2d[p, s] <= t` (or `-1` if none).
    Strictly causal (zero lookahead) and bit-exact with the scalar arrival scheduler.
    """
    n_paths, n_obs = delays_2d.shape
    cand = np.full((n_paths, n_obs), -1, dtype=np.int64)
    idx_1d = np.arange(n_obs, dtype=np.int64)
    rebal_1d = np.asarray(rebalance_mask, dtype=bool)
    if n_obs > 2:
        m2 = rebal_1d[:-2] & (delays_2d[:, :-2] == 2)
        cand[:, 2:] = np.where(m2, idx_1d[:-2], cand[:, 2:])
    else:
        pass
    if n_obs > 1:
        m1 = rebal_1d[:-1] & (delays_2d[:, :-1] == 1)
        cand[:, 1:] = np.where(m1, idx_1d[:-1], cand[:, 1:])
    else:
        pass
    m0 = rebal_1d & (delays_2d == 0)
    cand = np.where(m0, idx_1d, cand)
    return np.maximum.accumulate(cand, axis=1)


def _apply_causal_timing_jitter_weights(
    target_weights: np.ndarray,
    rebalance_mask: np.ndarray,
    delays_by_t: np.ndarray,
) -> np.ndarray:
    """Apply strictly causal non-negative rebalance delays (`delta >= 0`, ZERO lookahead).

    On session `t`, realized weight `w_eff[t]` is the target weight of the most recent
    rebalance event `s <= t` whose effective arrival `s + delays_by_t[s] <= t`.
    Never reads `target_weights[k]` for any `k > t`.
    """
    n_obs, n_assets = target_weights.shape
    if n_obs == 0:
        return np.zeros((0, n_assets), dtype=np.float64)
    else:
        pass
    delays_1d = np.asarray(delays_by_t, dtype=np.int64)
    if bool(np.all((delays_1d >= 0) & (delays_1d <= 2))):
        eff_src = _resolve_causal_timing_jitter_sources_batch(
            rebalance_mask, delays_1d[np.newaxis, :]
        )[0]
        w_padded = np.empty((n_obs + 1, n_assets), dtype=np.float64)
        w_padded[0, :] = 0.0
        w_padded[1:, :] = target_weights
        return w_padded[eff_src + 1]
    else:
        w_eff = np.zeros((n_obs, n_assets), dtype=np.float64)
        scheduled_src: dict[int, int] = {}
        cur_w = np.zeros(n_assets, dtype=np.float64)
        last_applied_src = -1
        for t in range(n_obs):
            if bool(rebalance_mask[t]):
                delay = int(delays_1d[t])
                arr_t = t + delay
                if arr_t < n_obs:
                    prev_src = scheduled_src.get(arr_t, -1)
                    if t > prev_src:
                        scheduled_src[arr_t] = t
                    else:
                        pass
                else:
                    pass
            else:
                pass
            if t in scheduled_src:
                src_idx = scheduled_src[t]
                if src_idx > last_applied_src:
                    cur_w = target_weights[src_idx]
                    last_applied_src = src_idx
                else:
                    pass
            else:
                pass
            w_eff[t, :] = cur_w
        return w_eff


def run_execution_fragility_mc(
    target_weights: Sequence[Sequence[float | None]] | np.ndarray,
    asset_tr_returns: Sequence[Sequence[float | None]] | np.ndarray,
    *,
    cash_returns: Sequence[float | None] | np.ndarray | None = None,
    benchmark_returns: Sequence[float | None] | np.ndarray | None = None,
    dates: Sequence[str] | None = None,
    base_friction_bps: float = 6.0,
    delay_probs: tuple[float, float, float] = (0.50, 0.35, 0.15),
    friction_log_sigma: float = 0.35,
    friction_mult_bounds: tuple[float, float] = (0.5, 4.0),
    n_paths: int = 1_000,
    ruin_threshold_pct: float = 50.0,
    dd_thresholds_pct: Sequence[int] = DEFAULT_DD_THRESHOLDS_PCT,
    fan_step: int = DEFAULT_FAN_STEP,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    split: McSplitMode = "dev_only",
    dev_cutoff_date: str = DEFAULT_DEV_CUTOFF,
    spec_hash: str = "ad_hoc",
    data_fingerprint: str | None = None,
) -> MonteCarloReport:
    """Engine 2a: Strictly causal timing-jitter (`delta in {0, +1, +2}`) & friction-shock MC."""
    engine_id: McEngineId = "timing_friction_jitter"
    scenario_id = "timing_friction_jitter"
    n_raw = len(target_weights)

    param_err = _validate_common_mc_params(
        n_paths=n_paths,
        horizon_sessions=None,
        ruin_threshold_pct=ruin_threshold_pct,
        dd_thresholds_pct=dd_thresholds_pct,
        fan_step=fan_step,
        chunk_size=chunk_size,
    )
    probs_ok = (
        len(delay_probs) == 3
        and all(math.isfinite(p) and p >= 0.0 for p in delay_probs)
        and abs(sum(delay_probs) - 1.0) <= 1e-9
    )
    lo_m, hi_m = friction_mult_bounds
    bounds_ok = math.isfinite(lo_m) and math.isfinite(hi_m) and 0.0 <= lo_m <= hi_m
    if (
        param_err is not None
        or not probs_ok
        or not bounds_ok
        or not math.isfinite(base_friction_bps)
        or base_friction_bps < 0.0
        or not math.isfinite(friction_log_sigma)
        or friction_log_sigma < 0.0
    ):
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_raw,
            n_paths=n_paths,
            horizon_sessions=max(0, n_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="invalid_parameter",
        )
    else:
        pass

    eff_len, eff_dates, split_err = _resolve_split_slice(
        n_raw, dates, split=split, dev_cutoff_date=dev_cutoff_date
    )
    if eff_len is None or split_err is not None:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_raw,
            n_paths=n_paths,
            horizon_sessions=max(0, n_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason=split_err or "invalid_dates",
        )
    else:
        pass

    if (
        len(asset_tr_returns) != n_raw
        or (cash_returns is not None and len(cash_returns) != n_raw)
        or (benchmark_returns is not None and len(benchmark_returns) != n_raw)
    ):
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=eff_len,
            n_paths=n_paths,
            horizon_sessions=max(0, eff_len),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="length_mismatch",
        )
    else:
        pass

    w_arr, w_err = _to_clean_2d(target_weights[:eff_len])
    r_arr, r_err = _to_clean_2d(asset_tr_returns[:eff_len])
    if w_arr is None or w_err is not None or r_arr is None or r_err is not None:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=eff_len,
            n_paths=n_paths,
            horizon_sessions=max(0, eff_len),
            ruin_threshold_pct=ruin_threshold_pct,
            reason=w_err or r_err or "non_finite_input",
        )
    else:
        pass

    if w_arr.shape != r_arr.shape:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=eff_len,
            n_paths=n_paths,
            horizon_sessions=max(0, eff_len),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="length_mismatch",
        )
    else:
        pass

    n_obs, _ = w_arr.shape
    if n_obs < 10:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_obs,
            n_paths=n_paths,
            horizon_sessions=n_obs,
            ruin_threshold_pct=ruin_threshold_pct,
            reason="insufficient_obs",
        )
    else:
        pass

    if cash_returns is not None:
        cash_arr, c_err = _to_clean_1d(cash_returns[:eff_len])
        if cash_arr is None or c_err is not None:
            return _fail_report(
                engine=engine_id,
                scenario_id=scenario_id,
                spec_hash=spec_hash,
                data_fingerprint=data_fingerprint or "",
                mc_seed="",
                split=split,
                n_obs_input=n_obs,
                n_paths=n_paths,
                horizon_sessions=n_obs,
                ruin_threshold_pct=ruin_threshold_pct,
                reason=c_err or "non_finite_input",
            )
        else:
            pass
    else:
        cash_arr = np.zeros(n_obs, dtype=np.float64)

    bench_arr: np.ndarray | None = None
    if benchmark_returns is not None:
        bench_arr, b_err = _to_clean_1d(benchmark_returns[:eff_len])
        if bench_arr is None or b_err is not None:
            return _fail_report(
                engine=engine_id,
                scenario_id=scenario_id,
                spec_hash=spec_hash,
                data_fingerprint=data_fingerprint or "",
                mc_seed="",
                split=split,
                n_obs_input=n_obs,
                n_paths=n_paths,
                horizon_sessions=n_obs,
                ruin_threshold_pct=ruin_threshold_pct,
                reason=b_err or "non_finite_input",
            )
        else:
            pass
    else:
        pass

    if (
        bool(np.any(1.0 + r_arr <= 0.0))
        or bool(np.any(1.0 + cash_arr <= 0.0))
        or (bench_arr is not None and bool(np.any(1.0 + bench_arr <= 0.0)))
    ):
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_obs,
            n_paths=n_paths,
            horizon_sessions=n_obs,
            ruin_threshold_pct=ruin_threshold_pct,
            reason="non_positive_equity",
        )
    else:
        pass

    # Identify causal rebalance triggers (initial non-zero entry + any weight change).
    rebal_mask = np.zeros(n_obs, dtype=bool)
    rebal_mask[0] = float(np.sum(np.abs(w_arr[0]))) > 1e-12
    if n_obs > 1:
        rebal_mask[1:] = np.sum(np.abs(w_arr[1:] - w_arr[:-1]), axis=1) > 1e-12
    else:
        pass

    # Compute exact unjittered baseline return path for observed percentile rank.
    base_rate = base_friction_bps / 10_000.0
    base_turn = np.empty(n_obs, dtype=np.float64)
    base_turn[0] = float(np.sum(np.abs(w_arr[0])))
    if n_obs > 1:
        base_turn[1:] = np.sum(np.abs(w_arr[1:] - w_arr[:-1]), axis=1)
    else:
        pass
    base_cash_w = np.maximum(0.0, 1.0 - np.sum(w_arr, axis=1))
    base_net_r = np.sum(w_arr * r_arr, axis=1) + base_cash_w * cash_arr - base_turn * base_rate

    hash_arrays: list[tuple[str, np.ndarray]] = [
        ("weights", w_arr),
        ("asset_r", r_arr),
        ("cash_r", cash_arr),
    ]
    if bench_arr is not None:
        hash_arrays.append(("bench_r", bench_arr))
    else:
        pass
    fp = (
        data_fingerprint
        if data_fingerprint is not None
        else _hash_mc_inputs(
            split=split,
            dev_cutoff_date=dev_cutoff_date,
            dates=eff_dates,
            arrays=hash_arrays,
        )
    )
    seed_cfg = {
        "base_friction_bps": base_friction_bps,
        "delay_probs": list(delay_probs),
        "friction_log_sigma": friction_log_sigma,
        "friction_mult_bounds": list(friction_mult_bounds),
        "n_paths": n_paths,
        "split": split,
    }
    seed_int, seed_hex = derive_mc_seed(spec_hash, fp, seed_cfg, engine_id)
    p_delay_arr = np.asarray(delay_probs, dtype=np.float64)
    cdf0 = float(p_delay_arr[0])
    cdf1 = float(p_delay_arr[0] + p_delay_arr[1])
    n_assets = w_arr.shape[1]
    w_padded = np.empty((n_obs + 1, n_assets), dtype=np.float64)
    w_padded[0, :] = 0.0
    w_padded[1:, :] = w_arr
    cash_w_padded = np.maximum(0.0, 1.0 - np.sum(w_padded, axis=1))
    w_abs_sum_padded = np.sum(np.abs(w_padded), axis=1)

    # Precompute 3-state settled/transition gross-return tables ONCE (exact for delay in {0,1,2}):
    # At any session t, every rebalance s <= t - 2 has arrived (s + delay <= t), so eff_src[p, t]
    # can ONLY be s_settled[t], t - 1 (if rebal[t-1] & delay<=1), or t (if rebal[t] & delay==0).
    idx_1d = np.arange(n_obs, dtype=np.int64)
    latest_rebal = np.maximum.accumulate(np.where(rebal_mask, idx_1d, -1))
    s_settled = np.full(n_obs, -1, dtype=np.int64)
    if n_obs > 2:
        s_settled[2:] = latest_rebal[:-2]
    else:
        pass
    gross_settled = (
        np.sum(w_padded[s_settled + 1] * r_arr, axis=1) + cash_w_padded[s_settled + 1] * cash_arr
    )
    gross_tm1 = np.zeros(n_obs, dtype=np.float64)
    if n_obs > 1:
        gross_tm1[1:] = (
            np.sum(w_padded[1:n_obs] * r_arr[1:], axis=1) + cash_w_padded[1:n_obs] * cash_arr[1:]
        )
    else:
        pass
    gross_t = np.sum(w_padded[1:] * r_arr, axis=1) + cash_w_padded[1:] * cash_arr

    r_cols = np.flatnonzero(rebal_mask)
    r_cols_tm1 = r_cols[r_cols + 1 < n_obs]
    # Columns where eff_src[p, t] can possibly differ from eff_src[p, t - 1] (for t >= 1):
    change_mask = np.zeros(n_obs, dtype=bool)
    if r_cols.size > 0:
        change_mask[r_cols] = True
        c1 = r_cols + 1
        change_mask[c1[c1 < n_obs]] = True
        c2 = r_cols + 2
        change_mask[c2[c2 < n_obs]] = True
    else:
        pass
    change_mask[0] = False
    cand_change_cols = np.flatnonzero(change_mask)
    bench_row_1d: np.ndarray | None = bench_arr[np.newaxis, :] if bench_arr is not None else None
    stripe_cap = min(_MC_MICRO_BATCH, 256)

    def _eval_chunk(p_start: int, p_end: int, fan_steps: tuple[int, ...]) -> dict[str, np.ndarray]:
        cur_m = p_end - p_start
        r_s = np.empty((cur_m, n_obs), dtype=np.float64)
        s0 = 0
        while s0 < cur_m:
            s1 = min(cur_m, s0 + stripe_cap)
            sm = s1 - s0
            u_del = np.empty((sm, n_obs), dtype=np.float64)
            if friction_log_sigma > 0.0:
                z_fric: np.ndarray | None = np.empty((sm, n_obs), dtype=np.float64)
            else:
                z_fric = None
            for li in range(sm):
                p_idx = p_start + s0 + li
                rng_p = np.random.Generator(np.random.PCG64(_path_seed_64(seed_int, p_idx)))
                # Strictly causal per-session draws so prefix [:t*+1] is independent of length.
                u_del[li, :] = rng_p.random(n_obs)
                if z_fric is not None:
                    z_fric[li, :] = rng_p.normal(0.0, friction_log_sigma, size=n_obs)
                else:
                    pass

            eff_src = np.broadcast_to(s_settled[np.newaxis, :], (sm, n_obs)).copy()
            r_stripe = np.broadcast_to(gross_settled[np.newaxis, :], (sm, n_obs)).copy()

            if r_cols_tm1.size > 0:
                t_arr1 = r_cols_tm1 + 1
                hit1 = u_del[:, r_cols_tm1] < cdf1
                eff_src[:, t_arr1] = np.where(hit1, r_cols_tm1[np.newaxis, :], eff_src[:, t_arr1])
                r_stripe[:, t_arr1] = np.where(hit1, gross_tm1[t_arr1], r_stripe[:, t_arr1])
            else:
                pass
            if r_cols.size > 0:
                hit0 = u_del[:, r_cols] < cdf0
                eff_src[:, r_cols] = np.where(hit0, r_cols[np.newaxis, :], eff_src[:, r_cols])
                r_stripe[:, r_cols] = np.where(hit0, gross_t[r_cols], r_stripe[:, r_cols])
            else:
                pass

            if base_rate > 0.0:
                # Session t == 0 initial turnover
                t0_active = eff_src[:, 0] >= 0
                if bool(np.any(t0_active)):
                    turn0 = w_abs_sum_padded[eff_src[t0_active, 0] + 1]
                    if z_fric is not None:
                        fm0 = np.clip(np.exp(z_fric[t0_active, 0]), lo_m, hi_m)
                        r_stripe[t0_active, 0] -= turn0 * base_rate * fm0
                    else:
                        r_stripe[t0_active, 0] -= turn0 * base_rate
                else:
                    pass
                # Sparse turnover ONLY on candidate transition columns where eff_src changed!
                if cand_change_cols.size > 0:
                    cur_c = eff_src[:, cand_change_cols]
                    prev_c = eff_src[:, cand_change_cols - 1]
                    nz_p, nz_ci = np.nonzero(cur_c != prev_c)
                    if nz_p.size > 0:
                        nz_t = cand_change_cols[nz_ci]
                        src_new = cur_c[nz_p, nz_ci] + 1
                        src_old = prev_c[nz_p, nz_ci] + 1
                        turn_nz = np.sum(np.abs(w_padded[src_new] - w_padded[src_old]), axis=1)
                        if z_fric is not None:
                            fm_nz = np.clip(np.exp(z_fric[nz_p, nz_t]), lo_m, hi_m)
                            r_stripe[nz_p, nz_t] -= turn_nz * base_rate * fm_nz
                        else:
                            r_stripe[nz_p, nz_t] -= turn_nz * base_rate
                    else:
                        pass
                else:
                    pass
            else:
                pass

            r_s[s0:s1, :] = r_stripe
            s0 = s1

        return _evaluate_chunk_metrics(r_s, bench_row_1d, fan_steps)

    note = (
        f"Strictly causal non-negative rebalance delays delta in {{0,+1,+2}} "
        f"(probs={delay_probs}) + log-normal friction shock sigma={friction_log_sigma} "
        f"clamped to [{lo_m}, {hi_m}]x around {base_friction_bps} bps."
    )
    return _run_chunked_simulation(
        engine=engine_id,
        scenario_id=scenario_id,
        spec_hash=spec_hash,
        data_fingerprint=fp,
        mc_seed_hex=seed_hex,
        split=split,
        n_obs_input=n_obs,
        n_paths=n_paths,
        horizon_sessions=n_obs,
        mean_block_length=None,
        assumptions_note=note,
        observed_cagr_pct=_compute_observed_cagr_pct(base_net_r),
        has_benchmark=(bench_arr is not None),
        ruin_threshold_pct=ruin_threshold_pct,
        dd_thresholds_pct=dd_thresholds_pct,
        fan_step=fan_step,
        chunk_size=chunk_size,
        chunk_evaluator=_eval_chunk,
    )


@dataclass(frozen=True)
class PerturbationSpec:
    """Single numeric strategy parameter eligible for joint ±pct neighborhood perturbation."""

    path: str
    base_value: float
    min_value: float
    max_value: float
    step: float | None = None
    is_int: bool = False


@dataclass(frozen=True)
class JointParamPerturbationResult:
    """Engine 2b: Stratified Latin Hypercube joint multi-parameter fragility summary."""

    mc_version: str
    mc_seed: str
    n_params: int
    n_draws: int
    n_valid_draws: int
    perturbation_fraction: float | None
    base_stat: float | None
    stat_quantiles: QuantileSummary | None
    param_retention_p10: float | None
    param_retention_p50: float | None
    param_retention_min: float | None
    prob_positive_under_joint_perturbation: float | None
    prob_above_half_base: float | None
    worst_neighbor_stat: float | None
    worst_neighbor_diff: Mapping[str, Mapping[str, int | float]]
    valid: bool
    missing_reason: McMissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mc_version": self.mc_version,
            "mc_seed": self.mc_seed,
            "n_params": self.n_params,
            "n_draws": self.n_draws,
            "n_valid_draws": self.n_valid_draws,
            "perturbation_fraction": self.perturbation_fraction,
            "base_stat": self.base_stat,
            "stat_quantiles": (
                self.stat_quantiles.to_dict() if self.stat_quantiles is not None else None
            ),
            "param_retention_p10": self.param_retention_p10,
            "param_retention_p50": self.param_retention_p50,
            "param_retention_min": self.param_retention_min,
            "prob_positive_under_joint_perturbation": self.prob_positive_under_joint_perturbation,
            "prob_above_half_base": self.prob_above_half_base,
            "worst_neighbor_stat": self.worst_neighbor_stat,
            "worst_neighbor_diff": {k: dict(v) for k, v in self.worst_neighbor_diff.items()},
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def _snap_param_value(spec: PerturbationSpec, raw_val: float) -> int | float:
    clamped = max(spec.min_value, min(spec.max_value, raw_val))
    if spec.step is not None and spec.step > 0.0:
        snapped = round(clamped / spec.step) * spec.step
        clamped = max(spec.min_value, min(spec.max_value, snapped))
    else:
        pass
    if spec.is_int:
        return int(round(clamped))
    else:
        return round(float(clamped), 10)


def run_joint_param_perturbation_mc(
    param_specs: Sequence[PerturbationSpec],
    evaluator: Callable[[Mapping[str, int | float]], float | None],
    *,
    base_stat: float | None = None,
    perturbation_fraction: float = 0.20,
    n_draws: int = 128,
    spec_hash: str = "ad_hoc",
    data_fingerprint: str = "ad_hoc",
) -> JointParamPerturbationResult:
    """Engine 2b: Deterministic Latin Hypercube joint ±pct perturbation across all parameters."""
    n_params = len(param_specs)
    has_duplicate_paths = len({p.path for p in param_specs}) != n_params
    if (
        n_params < 1
        or has_duplicate_paths
        or n_draws < 4
        or not math.isfinite(perturbation_fraction)
        or perturbation_fraction <= 0.0
        or perturbation_fraction >= 1.0
        or any(
            (
                not p.path.strip()
                or not math.isfinite(p.base_value)
                or not math.isfinite(p.min_value)
                or not math.isfinite(p.max_value)
                or p.min_value > p.max_value
                or (p.step is not None and (not math.isfinite(p.step) or p.step <= 0.0))
            )
            for p in param_specs
        )
    ):
        return JointParamPerturbationResult(
            mc_version=MC_VERSION,
            mc_seed="",
            n_params=n_params,
            n_draws=n_draws,
            n_valid_draws=0,
            perturbation_fraction=_finite_float(perturbation_fraction),
            base_stat=None,
            stat_quantiles=None,
            param_retention_p10=None,
            param_retention_p50=None,
            param_retention_min=None,
            prob_positive_under_joint_perturbation=None,
            prob_above_half_base=None,
            worst_neighbor_stat=None,
            worst_neighbor_diff={},
            valid=False,
            missing_reason="invalid_parameter",
        )
    else:
        pass

    ordered_specs = tuple(sorted(param_specs, key=lambda p: p.path))
    seed_cfg = {
        "perturbation_fraction": perturbation_fraction,
        "n_draws": n_draws,
        "params": [
            {
                "path": p.path,
                "base": p.base_value,
                "min": p.min_value,
                "max": p.max_value,
                "step": p.step,
                "is_int": p.is_int,
            }
            for p in ordered_specs
        ],
    }
    seed_int, seed_hex = derive_mc_seed(
        spec_hash, data_fingerprint, seed_cfg, "joint_param_perturbation"
    )
    rng = np.random.Generator(np.random.PCG64(seed_int))

    base_map: dict[str, int | float] = {
        p.path: _snap_param_value(p, p.base_value) for p in ordered_specs
    }
    resolved_base = (
        _finite_float(base_stat) if base_stat is not None else _finite_float(evaluator(base_map))
    )

    # Latin Hypercube stratified draws in [-perturbation_fraction, +perturbation_fraction]^K.
    lhs_offsets = np.empty((n_draws, n_params), dtype=np.float64)
    edges = np.linspace(-perturbation_fraction, perturbation_fraction, n_draws + 1)
    widths = np.diff(edges)
    for j in range(n_params):
        perm = rng.permutation(n_draws)
        u_in = rng.random(n_draws)
        strata_vals = edges[:-1] + u_in * widths
        lhs_offsets[:, j] = strata_vals[perm]

    valid_stats: list[float] = []
    worst_stat: float | None = None
    worst_params: dict[str, int | float] | None = None

    for d_idx in range(n_draws):
        cand_map: dict[str, int | float] = {}
        for j, p in enumerate(ordered_specs):
            offset = float(lhs_offsets[d_idx, j])
            if abs(p.base_value) > 1e-12:
                raw_v = p.base_value * (1.0 + offset)
            else:
                span = p.max_value - p.min_value
                raw_v = p.base_value + offset * span
            cand_map[p.path] = _snap_param_value(p, raw_v)

        val = _finite_float(evaluator(cand_map))
        if val is not None:
            valid_stats.append(val)
            if worst_stat is None or val < worst_stat:
                worst_stat = val
                worst_params = cand_map
            else:
                pass
        else:
            pass

    if not valid_stats:
        return JointParamPerturbationResult(
            mc_version=MC_VERSION,
            mc_seed=seed_hex,
            n_params=n_params,
            n_draws=n_draws,
            n_valid_draws=0,
            perturbation_fraction=perturbation_fraction,
            base_stat=resolved_base,
            stat_quantiles=None,
            param_retention_p10=None,
            param_retention_p50=None,
            param_retention_min=None,
            prob_positive_under_joint_perturbation=None,
            prob_above_half_base=None,
            worst_neighbor_stat=None,
            worst_neighbor_diff={},
            valid=False,
            missing_reason="no_valid_draws",
        )
    else:
        pass

    stats_arr = np.asarray(valid_stats, dtype=np.float64)
    q_sum = _summarize_quantiles(stats_arr)
    prob_pos = float(np.mean(stats_arr > 0.0))

    if resolved_base is not None and resolved_base > 1e-12:
        retentions = stats_arr / resolved_base
        ret_p10: float | None = _finite_float(np.quantile(retentions, 0.10, method="linear"))
        ret_p50: float | None = _finite_float(np.quantile(retentions, 0.50, method="linear"))
        ret_min: float | None = _finite_float(np.min(retentions))
        prob_half: float | None = float(np.mean(retentions >= 0.50))
    else:
        ret_p10 = None
        ret_p50 = None
        ret_min = None
        prob_half = None

    worst_diff: dict[str, dict[str, int | float]] = {}
    if worst_params is not None:
        for p in ordered_specs:
            worst_diff[p.path] = {
                "base": base_map[p.path],
                "perturbed": worst_params[p.path],
            }
    else:
        pass

    return JointParamPerturbationResult(
        mc_version=MC_VERSION,
        mc_seed=seed_hex,
        n_params=n_params,
        n_draws=n_draws,
        n_valid_draws=len(valid_stats),
        perturbation_fraction=perturbation_fraction,
        base_stat=resolved_base,
        stat_quantiles=q_sum,
        param_retention_p10=ret_p10,
        param_retention_p50=ret_p50,
        param_retention_min=ret_min,
        prob_positive_under_joint_perturbation=prob_pos,
        prob_above_half_base=prob_half,
        worst_neighbor_stat=worst_stat,
        worst_neighbor_diff=worst_diff,
        valid=True,
        missing_reason=None,
    )


# ---------------------------------------------------------------------------
# Engine 3a: Causal Regime-Markov Tilted Block Stress Resampling
# ---------------------------------------------------------------------------


def _build_regime_markov_model(
    labels: Sequence[str],
    *,
    scenario: VolStressScenario,
    mean_block_length: int,
) -> tuple[
    tuple[str, ...],
    dict[int, np.ndarray],
    np.ndarray,
    np.ndarray,
    int | None,
    str,
]:
    """Build active regime pools, block-horizon empirical/tilted transitions, and initial dist."""
    idx_by_regime: dict[str, list[int]] = {r: [] for r in KNOWN_REGIMES}
    for i, raw in enumerate(labels):
        norm = raw.strip().lower()
        if norm in idx_by_regime:
            idx_by_regime[norm].append(i)
        else:
            pass

    active_names = tuple(r for r in KNOWN_REGIMES if len(idx_by_regime[r]) > 0)
    n_states = len(active_names)
    if n_states == 0:
        return (), {}, np.empty(0), np.empty((0, 0)), None, ""
    else:
        pass

    state_id = {name: i for i, name in enumerate(active_names)}
    pools = {
        state_id[name]: np.asarray(idx_by_regime[name], dtype=np.int64) for name in active_names
    }
    counts = np.asarray([len(idx_by_regime[name]) for name in active_names], dtype=np.float64)
    pi_emp = counts / float(np.sum(counts))

    # Estimate empirical 1-day transition matrix from consecutive known-regime sessions.
    trans_1d = np.zeros((n_states, n_states), dtype=np.float64)
    prev_s: int | None = None
    for raw in labels:
        norm = raw.strip().lower()
        cur_s = state_id.get(norm)
        if cur_s is not None and prev_s is not None:
            trans_1d[prev_s, cur_s] += 1.0
        else:
            pass
        prev_s = cur_s

    for s in range(n_states):
        row_sum = float(np.sum(trans_1d[s]))
        if row_sum > 0.0:
            trans_1d[s] /= row_sum
            # Prevent boundary-artifact absorbing states (e.g. Dev ending mid-crisis).
            if n_states > 1 and trans_1d[s, s] >= 1.0 - 1e-12:
                escape = 1.0 / (row_sum + 1.0)
                trans_1d[s] = (1.0 - escape) * trans_1d[s] + escape * pi_emp
                trans_1d[s] /= float(np.sum(trans_1d[s]))
            else:
                pass
        else:
            trans_1d[s] = pi_emp

    # Raise 1-day Markov chain to mean_block_length so block-step transitions match empirical
    # switching frequency and preserve the exact empirical stationary distribution.
    trans = np.linalg.matrix_power(trans_1d, max(1, mean_block_length))
    trans = np.maximum(trans, 0.0)
    for s in range(n_states):
        rs = float(np.sum(trans[s]))
        if rs > 0.0:
            trans[s] /= rs
        else:
            trans[s] = pi_emp

    note_extra = ""
    pi_init = pi_emp.copy()
    trans_eff = trans.copy()

    if scenario == "crisis_2x_overweight":
        # Tilt transition probabilities into crisis/high_vol by 2.0x and boost stress stickiness.
        stress_ids = [state_id[name] for name in ("high_vol", "crisis") if name in state_id]
        if stress_ids:
            tilt = np.ones(n_states, dtype=np.float64)
            for sid in stress_ids:
                tilt[sid] = 2.0
            pi_init = pi_init * tilt
            pi_init /= float(np.sum(pi_init))
            for s in range(n_states):
                row_t = trans_eff[s] * tilt
                if s in stress_ids:
                    # Also reinforce stress persistence (halfway toward 1.0 stay probability).
                    row_t[s] = max(row_t[s], 0.5 * (row_t[s] + float(np.sum(row_t))))
                else:
                    pass
                trans_eff[s] = row_t / float(np.sum(row_t))
            tilted_names = [active_names[sid] for sid in stress_ids]
            note_extra = (
                f"Tilted {'/'.join(tilted_names)} weights 2x with boosted stress persistence."
            )
        else:
            note_extra = (
                "No high_vol/crisis observations in Dev; fell back to empirical transitions."
            )
    elif scenario == "vol_shock_onset":
        note_extra = (
            "Forced immediate onset in stressed volatility regime before Markov transition."
        )
    else:
        note_extra = "Empirical 4-state Markov regime transition baseline."

    onset_state: int | None = None
    if "crisis" in state_id:
        onset_state = state_id["crisis"]
    elif "high_vol" in state_id:
        onset_state = state_id["high_vol"]
        if scenario == "vol_shock_onset":
            note_extra += " (crisis absent in Dev; fell back to high_vol for onset shock.)"
        else:
            pass
    else:
        onset_state = n_states - 1
        if scenario == "vol_shock_onset":
            note_extra += (
                f" (crisis/high_vol absent in Dev; fell back to {active_names[onset_state]}.)"
            )
        else:
            pass

    return active_names, pools, pi_init, trans_eff, onset_state, note_extra


def _sample_regime_markov_batch_indices(
    rng: np.random.Generator,
    *,
    batch_size: int,
    horizon: int,
    mean_block: int,
    all_pools: np.ndarray,
    pool_lens: np.ndarray,
    pool_offsets: np.ndarray,
    pi_cdf: np.ndarray,
    trans_cdf: np.ndarray,
    scenario: VolStressScenario,
    onset_state: int,
    onset_sessions: int,
) -> np.ndarray:
    """Vectorized Regime-Markov block switching across `(batch_size, horizon)` int32 paths."""
    out = np.empty((batch_size, horizon), dtype=np.int32)
    n_states = int(pool_lens.size)
    p_geo = 1.0 / float(max(1, mean_block))
    pos0 = 0

    if scenario == "vol_shock_onset" and onset_sessions > 0:
        force_n = min(horizon, onset_sessions)
        onset_len = int(pool_lens[onset_state])
        onset_base = int(pool_offsets[onset_state])
        onset_local = _sample_stationary_block_indices_batch(
            rng, batch_size, onset_len, force_n, mean_block
        )
        out[:, :force_n] = all_pools[onset_base + onset_local]
        pos0 = force_n
        if pos0 >= horizon:
            return out
        else:
            pass
        u_after = rng.random(batch_size)
        cur_state = np.minimum(
            np.searchsorted(trans_cdf[onset_state], u_after, side="right"),
            n_states - 1,
        )
    else:
        u0 = rng.random(batch_size)
        cur_state = np.minimum(np.searchsorted(pi_cdf, u0, side="right"), n_states - 1)

    rem = horizon - pos0
    if p_geo >= 1.0:
        n_blocks = rem
        lengths = np.ones((batch_size, n_blocks), dtype=np.int64)
    else:
        n_init = max(8, int(math.ceil(float(rem) / float(mean_block) * 1.25)) + 16)
        lengths = rng.geometric(p_geo, size=(batch_size, n_init))
        row_sums = np.sum(lengths, axis=1)
        while int(np.min(row_sums)) < rem:
            deficit = rem - int(np.min(row_sums))
            extra_n = max(8, int(math.ceil(float(deficit) / float(mean_block) * 1.3)) + 12)
            extra_l = rng.geometric(p_geo, size=(batch_size, extra_n))
            lengths = np.concatenate((lengths, extra_l), axis=1)
            row_sums = row_sums + np.sum(extra_l, axis=1)
        n_blocks = int(lengths.shape[1])

    states = np.empty((batch_size, n_blocks), dtype=np.int64)
    states[:, 0] = cur_state
    if n_blocks > 1:
        u_tr = rng.random((batch_size, n_blocks - 1))
        for k in range(1, n_blocks):
            cdfs = trans_cdf[cur_state]
            nxt = np.sum(cdfs <= u_tr[:, k - 1 : k], axis=1)
            cur_state = np.minimum(nxt, n_states - 1)
            states[:, k] = cur_state
    else:
        pass

    cum = np.cumsum(lengths, axis=1)
    prev_cum = cum - lengths
    eff_len = np.clip(rem - prev_cum, 0, lengths)
    eff_flat = eff_len.ravel()
    nz = eff_flat > 0
    nz_len = eff_flat[nz]
    nz_state = states.ravel()[nz]
    nz_plen = pool_lens[nz_state]
    nz_pbase = pool_offsets[nz_state]
    nz_start = np.floor(rng.random(nz_state.size) * nz_plen).astype(np.int64)

    seg_pos = np.cumsum(nz_len) - nz_len
    total_el = batch_size * rem
    local_idx = (
        np.repeat(nz_start - seg_pos, nz_len) + np.arange(total_el, dtype=np.int64)
    ) % np.repeat(nz_plen, nz_len)
    flat_idx = all_pools[np.repeat(nz_pbase, nz_len) + local_idx]
    out[:, pos0:] = flat_idx.reshape((batch_size, rem))
    return out


def _sample_regime_markov_path_indices(
    rng: np.random.Generator,
    *,
    horizon: int,
    mean_block: int,
    pools: Mapping[int, np.ndarray],
    pi_cdf: np.ndarray,
    trans_cdf: np.ndarray,
    scenario: VolStressScenario,
    onset_state: int,
    onset_sessions: int,
) -> np.ndarray:
    """Sample one horizon-length index path via Regime-Markov block switching."""
    out = np.empty(horizon, dtype=np.int64)
    p_geo = 1.0 / float(max(1, mean_block))
    pos = 0

    def _fill_from_state(state: int, count: int) -> None:
        nonlocal pos
        pool = pools[state]
        plen = int(pool.size)
        start = int(rng.integers(0, plen))
        offsets = (start + np.arange(count, dtype=np.int64)) % plen
        out[pos : pos + count] = pool[offsets]
        pos += count

    if scenario == "vol_shock_onset" and onset_sessions > 0:
        force_n = min(horizon, onset_sessions)
        while pos < force_n:
            blk = 1 if p_geo >= 1.0 else int(rng.geometric(p_geo))
            take = min(blk, force_n - pos)
            _fill_from_state(onset_state, take)
        u_after = float(rng.random())
        cur_state = min(
            int(np.searchsorted(trans_cdf[onset_state], u_after, side="right")),
            trans_cdf.shape[1] - 1,
        )
    else:
        u0 = float(rng.random())
        cur_state = int(np.searchsorted(pi_cdf, u0, side="right"))
        cur_state = min(cur_state, int(pi_cdf.size) - 1)

    while pos < horizon:
        blk = 1 if p_geo >= 1.0 else int(rng.geometric(p_geo))
        take = min(blk, horizon - pos)
        _fill_from_state(cur_state, take)
        if pos < horizon:
            u_tr = float(rng.random())
            next_s = int(np.searchsorted(trans_cdf[cur_state], u_tr, side="right"))
            cur_state = min(next_s, trans_cdf.shape[1] - 1)
        else:
            pass
    return out


def run_vol_stress_mc(
    strategy_returns: Sequence[float | None] | np.ndarray,
    regime_labels: Sequence[str],
    *,
    benchmark_returns: Sequence[float | None] | np.ndarray | None = None,
    dates: Sequence[str] | None = None,
    scenario: VolStressScenario = "empirical_markov",
    onset_crisis_sessions: int = 63,
    mean_block_length: int = 21,
    n_paths: int = 5_000,
    horizon_sessions: int | None = None,
    ruin_threshold_pct: float = 50.0,
    dd_thresholds_pct: Sequence[int] = DEFAULT_DD_THRESHOLDS_PCT,
    fan_step: int = DEFAULT_FAN_STEP,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    split: McSplitMode = "dev_only",
    dev_cutoff_date: str = DEFAULT_DEV_CUTOFF,
    spec_hash: str = "ad_hoc",
    data_fingerprint: str | None = None,
) -> MonteCarloReport:
    """Engine 3a: Causal Regime-Markov Tilted Block Stress Monte Carlo."""
    engine_id: McEngineId = "regime_markov_stress"
    n_raw = len(strategy_returns)
    h_raw = horizon_sessions if horizon_sessions is not None else n_raw
    param_err = _validate_common_mc_params(
        n_paths=n_paths,
        horizon_sessions=horizon_sessions,
        ruin_threshold_pct=ruin_threshold_pct,
        dd_thresholds_pct=dd_thresholds_pct,
        fan_step=fan_step,
        chunk_size=chunk_size,
    )
    if (
        param_err is not None
        or scenario not in ("empirical_markov", "crisis_2x_overweight", "vol_shock_onset")
        or mean_block_length < 1
        or onset_crisis_sessions < 0
    ):
        return _fail_report(
            engine=engine_id,
            scenario_id=str(scenario),
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_raw,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="invalid_parameter",
        )
    else:
        pass

    if len(regime_labels) != n_raw or (
        benchmark_returns is not None and len(benchmark_returns) != n_raw
    ):
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_raw,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="length_mismatch",
        )
    else:
        pass

    eff_len, eff_dates, split_err = _resolve_split_slice(
        n_raw, dates, split=split, dev_cutoff_date=dev_cutoff_date
    )
    if eff_len is None or split_err is not None:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_raw,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason=split_err or "invalid_dates",
        )
    else:
        pass

    strat_arr, s_err = _to_clean_1d(strategy_returns[:eff_len])
    if strat_arr is None or s_err is not None:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=eff_len,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason=s_err or "non_finite_input",
        )
    else:
        pass

    bench_arr: np.ndarray | None = None
    if benchmark_returns is not None:
        bench_arr, b_err = _to_clean_1d(benchmark_returns[:eff_len])
        if bench_arr is None or b_err is not None:
            return _fail_report(
                engine=engine_id,
                scenario_id=scenario,
                spec_hash=spec_hash,
                data_fingerprint=data_fingerprint or "",
                mc_seed="",
                split=split,
                n_obs_input=eff_len,
                n_paths=n_paths,
                horizon_sessions=max(0, h_raw),
                ruin_threshold_pct=ruin_threshold_pct,
                reason=b_err or "non_finite_input",
            )
        else:
            pass
    else:
        pass

    eff_labels = tuple(str(lb).strip().lower() for lb in regime_labels[:eff_len])
    n_obs = int(strat_arr.size)
    if n_obs < 20:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_obs,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="insufficient_obs",
        )
    else:
        pass

    if bool(np.any(1.0 + strat_arr <= 0.0)) or (
        bench_arr is not None and bool(np.any(1.0 + bench_arr <= 0.0))
    ):
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_obs,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="non_positive_equity",
        )
    else:
        pass

    active_names, pools, pi_init, trans_eff, onset_state, note_extra = _build_regime_markov_model(
        eff_labels, scenario=scenario, mean_block_length=mean_block_length
    )
    labeled_count = sum(int(p.size) for p in pools.values())
    if not active_names or onset_state is None or labeled_count < 20:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_obs,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="insufficient_regime_labels",
        )
    else:
        pass

    horizon = horizon_sessions if horizon_sessions is not None else n_obs
    hash_arrays: list[tuple[str, np.ndarray]] = [("strat", strat_arr)]
    if bench_arr is not None:
        hash_arrays.append(("bench", bench_arr))
    else:
        pass
    fp = (
        data_fingerprint
        if data_fingerprint is not None
        else _hash_mc_inputs(
            split=split,
            dev_cutoff_date=dev_cutoff_date,
            dates=eff_dates,
            arrays=hash_arrays,
            labels=eff_labels,
        )
    )
    seed_cfg = {
        "scenario": scenario,
        "onset_crisis_sessions": onset_crisis_sessions,
        "mean_block_length": mean_block_length,
        "n_paths": n_paths,
        "horizon_sessions": horizon,
        "split": split,
    }
    seed_int, seed_hex = derive_mc_seed(spec_hash, fp, seed_cfg, engine_id)

    pi_cdf = np.cumsum(pi_init)
    pi_cdf[-1] = 1.0
    trans_cdf = np.cumsum(trans_eff, axis=1)
    trans_cdf[:, -1] = 1.0

    n_states = len(active_names)
    pool_lens = np.asarray([int(pools[s].size) for s in range(n_states)], dtype=np.int64)
    pool_offsets = np.zeros(n_states, dtype=np.int64)
    if n_states > 1:
        np.cumsum(pool_lens[:-1], out=pool_offsets[1:])
    else:
        pass
    all_pools = np.concatenate([pools[s] for s in range(n_states)]).astype(np.int32, copy=False)

    def _eval_chunk(p_start: int, p_end: int, fan_steps: tuple[int, ...]) -> dict[str, np.ndarray]:
        cur_m = p_end - p_start
        idx_mat = np.empty((cur_m, horizon), dtype=np.int32)
        b_first = p_start // _MC_MICRO_BATCH
        b_last = (p_end - 1) // _MC_MICRO_BATCH
        out_pos = 0
        for b_id in range(b_first, b_last + 1):
            rng_b = np.random.Generator(np.random.PCG64(_path_seed_64(seed_int, b_id)))
            batch_idx = _sample_regime_markov_batch_indices(
                rng_b,
                batch_size=_MC_MICRO_BATCH,
                horizon=horizon,
                mean_block=mean_block_length,
                all_pools=all_pools,
                pool_lens=pool_lens,
                pool_offsets=pool_offsets,
                pi_cdf=pi_cdf,
                trans_cdf=trans_cdf,
                scenario=scenario,
                onset_state=onset_state,
                onset_sessions=onset_crisis_sessions,
            )
            g0 = b_id * _MC_MICRO_BATCH
            lo = max(p_start, g0) - g0
            hi = min(p_end, g0 + _MC_MICRO_BATCH) - g0
            take = hi - lo
            idx_mat[out_pos : out_pos + take, :] = batch_idx[lo:hi, :]
            out_pos += take
        return _evaluate_indexed_chunk_metrics(idx_mat, strat_arr, bench_arr, fan_steps)

    note = (
        f"Regime-Markov block stress ({scenario}, active_regimes={list(active_names)}, "
        f"mean_block={mean_block_length}): {note_extra}"
    )
    return _run_chunked_simulation(
        engine=engine_id,
        scenario_id=scenario,
        spec_hash=spec_hash,
        data_fingerprint=fp,
        mc_seed_hex=seed_hex,
        split=split,
        n_obs_input=n_obs,
        n_paths=n_paths,
        horizon_sessions=horizon,
        mean_block_length=mean_block_length,
        assumptions_note=note,
        observed_cagr_pct=_compute_observed_cagr_pct(strat_arr),
        has_benchmark=(bench_arr is not None),
        ruin_threshold_pct=ruin_threshold_pct,
        dd_thresholds_pct=dd_thresholds_pct,
        fan_step=fan_step,
        chunk_size=chunk_size,
        chunk_evaluator=_eval_chunk,
    )


# ---------------------------------------------------------------------------
# Engine 3b: GARCH(1,1) Filtered Historical Simulation (FHS) & Student-t Stress
# ---------------------------------------------------------------------------


def run_garch_fhs_stress_mc(
    strategy_returns: Sequence[float | None] | np.ndarray,
    *,
    benchmark_returns: Sequence[float | None] | np.ndarray | None = None,
    dates: Sequence[str] | None = None,
    innovations: GarchInnovations = "empirical_fhs",
    student_t_df: float = 4.0,
    vol_scale: float = 1.0,
    garch_dist: qm.GarchDist = "normal",
    n_paths: int = 5_000,
    horizon_sessions: int | None = None,
    ruin_threshold_pct: float = 50.0,
    dd_thresholds_pct: Sequence[int] = DEFAULT_DD_THRESHOLDS_PCT,
    fan_step: int = DEFAULT_FAN_STEP,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    split: McSplitMode = "dev_only",
    dev_cutoff_date: str = DEFAULT_DEV_CUTOFF,
    spec_hash: str = "ad_hoc",
    data_fingerprint: str | None = None,
) -> MonteCarloReport:
    """Engine 3b: GARCH(1,1) Filtered Historical Simulation (FHS) & Student-t stress MC."""
    engine_id: McEngineId = "garch_fhs_stress"
    scenario_id = (
        f"garch_fhs_x{vol_scale:g}"
        if innovations == "empirical_fhs"
        else f"garch_student_t_df{student_t_df:g}_x{vol_scale:g}"
    )
    n_raw = len(strategy_returns)
    h_raw = horizon_sessions if horizon_sessions is not None else n_raw
    param_err = _validate_common_mc_params(
        n_paths=n_paths,
        horizon_sessions=horizon_sessions,
        ruin_threshold_pct=ruin_threshold_pct,
        dd_thresholds_pct=dd_thresholds_pct,
        fan_step=fan_step,
        chunk_size=chunk_size,
    )
    if (
        param_err is not None
        or innovations not in ("empirical_fhs", "student_t")
        or garch_dist not in ("normal", "student_t")
        or not math.isfinite(vol_scale)
        or vol_scale <= 0.0
        or (innovations == "student_t" and (not math.isfinite(student_t_df) or student_t_df <= 2.1))
    ):
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_raw,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="invalid_parameter",
        )
    else:
        pass

    eff_len, eff_dates, split_err = _resolve_split_slice(
        n_raw, dates, split=split, dev_cutoff_date=dev_cutoff_date
    )
    if eff_len is None or split_err is not None:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_raw,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason=split_err or "invalid_dates",
        )
    else:
        pass

    if benchmark_returns is not None and len(benchmark_returns) != n_raw:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=eff_len,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="length_mismatch",
        )
    else:
        pass

    strat_arr, s_err = _to_clean_1d(strategy_returns[:eff_len])
    if strat_arr is None or s_err is not None:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=eff_len,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason=s_err or "non_finite_input",
        )
    else:
        pass

    bench_arr: np.ndarray | None = None
    if benchmark_returns is not None:
        bench_arr, b_err = _to_clean_1d(benchmark_returns[:eff_len])
        if bench_arr is None or b_err is not None:
            return _fail_report(
                engine=engine_id,
                scenario_id=scenario_id,
                spec_hash=spec_hash,
                data_fingerprint=data_fingerprint or "",
                mc_seed="",
                split=split,
                n_obs_input=eff_len,
                n_paths=n_paths,
                horizon_sessions=max(0, h_raw),
                ruin_threshold_pct=ruin_threshold_pct,
                reason=b_err or "non_finite_input",
            )
        else:
            pass
    else:
        pass

    n_obs = int(strat_arr.size)
    if n_obs < 60:
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_obs,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="insufficient_obs",
        )
    else:
        pass

    if bool(np.any(1.0 + strat_arr <= 0.0)) or (
        bench_arr is not None and bool(np.any(1.0 + bench_arr <= 0.0))
    ):
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_obs,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="non_positive_equity",
        )
    else:
        pass

    # Fit GARCH(1,1) strictly on truncated Dev slice (zero OOS leakage!).
    fit_s = qm.fit_garch11_mle(strat_arr, dist=garch_dist, variance_targeting=True)
    if (
        not fit_s.valid
        or fit_s.mu is None
        or fit_s.omega is None
        or fit_s.alpha is None
        or fit_s.beta is None
        or fit_s.next_day_vol_ann_pct is None
    ):
        return _fail_report(
            engine=engine_id,
            scenario_id=scenario_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fingerprint or "",
            mc_seed="",
            split=split,
            n_obs_input=n_obs,
            n_paths=n_paths,
            horizon_sessions=max(0, h_raw),
            ruin_threshold_pct=ruin_threshold_pct,
            reason="garch_fit_failed",
        )
    else:
        pass

    # Optional paired benchmark GARCH-FHS (only when empirical_fhs + valid benchmark fit).
    fit_b: qm.Garch11FitResult | None = None
    if bench_arr is not None and innovations == "empirical_fhs":
        cand_b = qm.fit_garch11_mle(bench_arr, dist=garch_dist, variance_targeting=True)
        if (
            cand_b.valid
            and cand_b.mu is not None
            and cand_b.omega is not None
            and cand_b.alpha is not None
            and cand_b.beta is not None
            and cand_b.next_day_vol_ann_pct is not None
        ):
            fit_b = cand_b
        else:
            pass
    else:
        pass

    horizon = horizon_sessions if horizon_sessions is not None else n_obs
    hash_arrays: list[tuple[str, np.ndarray]] = [("strat", strat_arr)]
    if bench_arr is not None:
        hash_arrays.append(("bench", bench_arr))
    else:
        pass
    fp = (
        data_fingerprint
        if data_fingerprint is not None
        else _hash_mc_inputs(
            split=split,
            dev_cutoff_date=dev_cutoff_date,
            dates=eff_dates,
            arrays=hash_arrays,
        )
    )
    seed_cfg = {
        "innovations": innovations,
        "student_t_df": student_t_df if innovations == "student_t" else None,
        "vol_scale": vol_scale,
        "garch_dist": garch_dist,
        "n_paths": n_paths,
        "horizon_sessions": horizon,
        "split": split,
    }
    seed_int, seed_hex = derive_mc_seed(spec_hash, fp, seed_cfg, engine_id)

    mu_s = fit_s.mu
    scale2 = vol_scale * vol_scale
    omega_s = fit_s.omega * scale2
    alpha_s = fit_s.alpha
    beta_s = fit_s.beta
    s0_vol = fit_s.next_day_vol_ann_pct / 100.0
    sigma0_sq_s = ((s0_vol * s0_vol) / TRADING_DAYS_PER_YEAR) * scale2

    z_pool_s = np.asarray(fit_s.standardized_residuals, dtype=np.float64)
    z_pool_s = z_pool_s - float(np.mean(z_pool_s))
    z_sd_s = float(np.std(z_pool_s))
    if z_sd_s > 1e-12:
        z_pool_s = z_pool_s / z_sd_s
    else:
        pass

    z_pool_b: np.ndarray | None = None
    if fit_b is not None:
        assert fit_b.mu is not None
        assert fit_b.omega is not None
        assert fit_b.alpha is not None
        assert fit_b.beta is not None
        assert fit_b.next_day_vol_ann_pct is not None
        mu_b = fit_b.mu
        omega_b = fit_b.omega * scale2
        alpha_b = fit_b.alpha
        beta_b = fit_b.beta
        b0_vol = fit_b.next_day_vol_ann_pct / 100.0
        sigma0_sq_b = ((b0_vol * b0_vol) / TRADING_DAYS_PER_YEAR) * scale2
        zb = np.asarray(fit_b.standardized_residuals, dtype=np.float64)
        zb = zb - float(np.mean(zb))
        z_sd_b = float(np.std(zb))
        if z_sd_b > 1e-12:
            zb = zb / z_sd_b
        else:
            pass
        z_pool_b = zb
    else:
        mu_b = 0.0
        omega_b = 0.0
        alpha_b = 0.0
        beta_b = 0.0
        sigma0_sq_b = 0.0

    t_norm_factor = (
        math.sqrt((student_t_df - 2.0) / student_t_df) if innovations == "student_t" else 1.0
    )
    pool_len = int(z_pool_s.size)

    def _eval_chunk(p_start: int, p_end: int, fan_steps: tuple[int, ...]) -> dict[str, np.ndarray]:
        cur_m = p_end - p_start
        has_bench = z_pool_b is not None
        out = _alloc_chunk_metrics(cur_m, len(fan_steps), has_bench)
        # Process in 500-path stripes in contiguous `(horizon, sm)` layout so E3b stays < 25 MB RAM
        # while slashing per-step Python dispatch count by 2.5x.
        stripe_size = 500 if not has_bench else 250
        max_daily_var = 1.0
        s0 = 0
        while s0 < cur_m:
            s1 = min(cur_m, s0 + stripe_size)
            sm = s1 - s0
            g_start = p_start + s0
            g_end = p_start + s1
            z_s_t = np.empty((horizon, sm), dtype=np.float64)
            z_b_t = np.empty((horizon, sm), dtype=np.float64) if has_bench else None

            b_first = g_start // _MC_MICRO_BATCH
            b_last = (g_end - 1) // _MC_MICRO_BATCH
            col_pos = 0
            for b_id in range(b_first, b_last + 1):
                rng_b = np.random.Generator(np.random.PCG64(_path_seed_64(seed_int, b_id)))
                g0 = b_id * _MC_MICRO_BATCH
                lo = max(g_start, g0) - g0
                hi = min(g_end, g0 + _MC_MICRO_BATCH) - g0
                take = hi - lo
                if innovations == "empirical_fhs":
                    picks = rng_b.integers(0, pool_len, size=(horizon, _MC_MICRO_BATCH))
                    sub_picks = picks[:, lo:hi]
                    z_s_t[:, col_pos : col_pos + take] = z_pool_s[sub_picks]
                    if z_b_t is not None and z_pool_b is not None:
                        z_b_t[:, col_pos : col_pos + take] = z_pool_b[sub_picks]
                    else:
                        pass
                else:
                    draws_t = rng_b.standard_t(student_t_df, size=(horizon, _MC_MICRO_BATCH))
                    np.multiply(
                        draws_t[:, lo:hi],
                        t_norm_factor,
                        out=z_s_t[:, col_pos : col_pos + take],
                    )
                col_pos += take

            # Cap daily conditional variance at 1.0 (100% daily std ~1587% ann vol) to prevent
            # float64 overflow on extreme Student-t stress draws while preserving genuine ruin.
            sig2_s = np.full(sm, min(sigma0_sq_s, max_daily_var), dtype=np.float64)
            sig_buf = np.empty(sm, dtype=np.float64)
            eps_buf = np.empty(sm, dtype=np.float64)
            for t in range(horizon):
                row_s = z_s_t[t]
                np.sqrt(sig2_s, out=sig_buf)
                np.multiply(sig_buf, row_s, out=eps_buf)
                np.add(eps_buf, mu_s, out=row_s)
                np.maximum(row_s, -1.0, out=row_s)
                np.minimum(row_s, 5.0, out=row_s)
                sig2_s = np.minimum(
                    omega_s + alpha_s * (eps_buf * eps_buf) + beta_s * sig2_s, max_daily_var
                )

            if z_b_t is not None:
                sig2_b = np.full(sm, min(sigma0_sq_b, max_daily_var), dtype=np.float64)
                for t in range(horizon):
                    row_b = z_b_t[t]
                    np.sqrt(sig2_b, out=sig_buf)
                    np.multiply(sig_buf, row_b, out=eps_buf)
                    np.add(eps_buf, mu_b, out=row_b)
                    np.maximum(row_b, -1.0, out=row_b)
                    np.minimum(row_b, 5.0, out=row_b)
                    sig2_b = np.minimum(
                        omega_b + alpha_b * (eps_buf * eps_buf) + beta_b * sig2_b, max_daily_var
                    )
            else:
                pass

            r_s_c = np.ascontiguousarray(z_s_t.T)
            del z_s_t
            r_b_c = np.ascontiguousarray(z_b_t.T) if z_b_t is not None else None
            del z_b_t
            sub_m = _evaluate_chunk_metrics(r_s_c, r_b_c, fan_steps)
            del r_s_c, r_b_c
            _copy_stripe_metrics(out, sub_m, s0, s1, has_bench)
            del sub_m
            s0 = s1
        return out

    innov_desc = (
        "empirical whitened FHS residuals"
        if innovations == "empirical_fhs"
        else f"variance-normalized Student-t(df={student_t_df:g}) innovations"
    )
    if bench_arr is not None and z_pool_b is None:
        if innovations == "student_t":
            bench_caveat = " Benchmark pairing omitted under univariate Student-t innovations."
        else:
            bench_caveat = " Benchmark pairing omitted because benchmark GARCH(1,1) fit failed."
    else:
        bench_caveat = ""
    note = (
        f"GARCH(1,1) ({garch_dist}, alpha={alpha_s:.4f}, beta={beta_s:.4f}, "
        f"vol_scale={vol_scale:g}x) with {innov_desc}.{bench_caveat} "
        "Linearity caveat: scales strategy-level returns linearly with volatility; "
        "for nonlinear stop-loss or discrete-ladder rules, treat Regime-Markov Block "
        "Stress as primary."
    )
    return _run_chunked_simulation(
        engine=engine_id,
        scenario_id=scenario_id,
        spec_hash=spec_hash,
        data_fingerprint=fp,
        mc_seed_hex=seed_hex,
        split=split,
        n_obs_input=n_obs,
        n_paths=n_paths,
        horizon_sessions=horizon,
        mean_block_length=None,
        assumptions_note=note,
        observed_cagr_pct=_compute_observed_cagr_pct(strat_arr),
        has_benchmark=(z_pool_b is not None),
        ruin_threshold_pct=ruin_threshold_pct,
        dd_thresholds_pct=dd_thresholds_pct,
        fan_step=fan_step,
        chunk_size=chunk_size,
        chunk_evaluator=_eval_chunk,
    )


__all__ = [
    "DEFAULT_BLOCK_FALLBACK",
    "DEFAULT_CHUNK_SIZE",
    "DEFAULT_DD_THRESHOLDS_PCT",
    "DEFAULT_DEV_CUTOFF",
    "DEFAULT_FAN_STEP",
    "KNOWN_REGIMES",
    "MAX_AUTO_BLOCK",
    "MC_VERSION",
    "MIN_AUTO_BLOCK",
    "SQRT_252",
    "TRADING_DAYS_PER_YEAR",
    "BlockMethod",
    "DrawdownFanPoint",
    "EquityFanPoint",
    "GarchInnovations",
    "JointParamPerturbationResult",
    "McEngineId",
    "McMissingReason",
    "McSplitMode",
    "MonteCarloReport",
    "PerturbationSpec",
    "QuantileSummary",
    "VolStressScenario",
    "derive_mc_seed",
    "estimate_auto_block_length",
    "run_block_bootstrap_mc",
    "run_execution_fragility_mc",
    "run_garch_fhs_stress_mc",
    "run_joint_param_perturbation_mc",
    "run_vol_stress_mc",
]
