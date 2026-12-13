"""Strictly causal volatility-regime stratification & cross-asset stability matrix (v4 Wave 3B).

Pure numerical domain layer (`REGIME_STABILITY_VERSION = "regime-stability-v1.0"`):
- Allowed imports: non-I/O stdlib, `numpy`, `scipy`, and sibling `app.domain.*`.
- Strictly ZERO I/O, ZERO `pandas`, ZERO `adjclose`, ZERO global RNG, `BARE_IF_LIMIT = 0`.
- Hard anti-lookahead invariant: session `t`'s volatility regime label `regime[t]` is computed
  STRICTLY from lagged observations `<= t - 1` using trailing rolling causal windows (never
  same-day returns/VIX and never full-sample quantiles).
- Strict Dev/OOS separation: `split="dev_only"` physically truncates inputs `< dev_end_date`
  (default `verify_core.FINAL_OOS_START`) BEFORE evaluating any statistic or finiteness check.
- Fail-closed JSON safety: every output `.to_dict()` emits strictly finite floats or `None` +
  closed `MissingReason` codes (never `NaN`/`Inf`, never silent zero-filling).
"""

from __future__ import annotations

import bisect
import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from app.domain import quant_math as qm
from app.domain import strategy_validation as sv
from app.domain import verify_core

REGIME_STABILITY_VERSION = "regime-stability-v1.0"
TRADING_DAYS_PER_YEAR = 252.0
SQRT_252 = math.sqrt(TRADING_DAYS_PER_YEAR)

DEFAULT_ROLLING_WINDOW = 1260
DEFAULT_MIN_OBS = 252
DEFAULT_MIN_REGIME_COVERED_SESSIONS = 63
DEFAULT_LOW_SAMPLE_THRESHOLD = 252

VIX_CRISIS_LEVEL = 30.0
VIX_HIGH_LEVEL = 22.0
VIX_LOW_LEVEL = 15.0
VIX_RATIO_CRISIS = 1.05

PCT_CRISIS = 0.90
PCT_HIGH_VIX = 0.70
PCT_HIGH_ASSET = 0.75
PCT_LOW = 0.25

EWMA_RATIO_LOW = 0.80
EWMA_RATIO_HIGH = 1.20
EWMA_RATIO_CRISIS = 1.60

REGIME_CONCENTRATION_THRESHOLD = 0.75
OVERFIT_SINGLE_ASSET_SHARPE_MULT = 2.5

VolRegime = Literal["low_vol", "normal_vol", "high_vol", "crisis", "unknown"]
KnownVolRegime = Literal["low_vol", "normal_vol", "high_vol", "crisis"]
RegimeBasis = Literal["vix_hybrid", "asset_rv_percentile", "asset_ewma_ratio"]
StabilitySplit = Literal["dev_only", "full_unsealed"]
AssetClass = Literal[
    "us_equities",
    "sectors",
    "treasuries",
    "credit",
    "gold_metals",
    "commodities_fx",
    "intl_equities",
]
MissingReason = Literal[
    "insufficient_obs",
    "non_finite_input",
    "invalid_parameter",
    "length_mismatch",
    "missing_basis_series",
    "degenerate_variance",
    "non_positive_equity",
    "no_covered_regimes",
    "no_valid_assets",
]

KNOWN_VOL_REGIMES: tuple[KnownVolRegime, ...] = (
    "low_vol",
    "normal_vol",
    "high_vol",
    "crisis",
)
ALL_VOL_REGIMES: tuple[VolRegime, ...] = (
    "low_vol",
    "normal_vol",
    "high_vol",
    "crisis",
    "unknown",
)
VALID_VOL_REGIME_SET: frozenset[str] = frozenset(ALL_VOL_REGIMES)

ALL_ASSET_CLASSES: tuple[AssetClass, ...] = (
    "us_equities",
    "sectors",
    "treasuries",
    "credit",
    "gold_metals",
    "commodities_fx",
    "intl_equities",
)
VALID_ASSET_CLASS_SET: frozenset[str] = frozenset(ALL_ASSET_CLASSES)


# ---------------------------------------------------------------------------
# Internal numerical & validation helpers
# ---------------------------------------------------------------------------


def _finite_float(val: float | np.floating[Any] | None) -> float | None:
    if val is None:
        return None
    else:
        fval = float(val)
        return fval if math.isfinite(fval) else None


def _as_optional_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    else:
        pass
    try:
        fval = float(raw)
    except (TypeError, ValueError):
        return None
    return fval if math.isfinite(fval) else None


def _span_to_ewma_lambda(span: int) -> float:
    return 1.0 - 2.0 / float(span + 1)


def _compute_bartlett_hac_sharpe_any_n(values: np.ndarray) -> float | None:
    """Bartlett HAC annualized Sharpe matching `strategy_validation.compute_hac_sharpe`.

    Delegates directly to `sv.compute_hac_sharpe` when `n >= MIN_HAC_SESSIONS` (252), and uses
    the identical `1/T` PSD Bartlett autocovariance formula for shorter covered regimes (`2 <= n
    < 252`) where callers explicitly tag `low_sample=True`.
    """
    n_obs = int(values.size)
    if n_obs < 2:
        return None
    else:
        pass
    if n_obs >= sv.MIN_HAC_SESSIONS:
        return _finite_float(sv.compute_hac_sharpe(values.tolist()).sr_ann)
    else:
        pass

    x_bar = float(np.mean(values))
    if not math.isfinite(x_bar):
        return None
    else:
        pass
    centered = values - x_bar
    gamma_0 = float(np.dot(centered, centered)) / float(n_obs)
    if not math.isfinite(gamma_0) or gamma_0 <= 1e-18:
        return None
    else:
        pass
    lag_l = int(math.floor(4.0 * ((float(n_obs) / 100.0) ** (2.0 / 9.0))))
    max_k = min(lag_l, n_obs - 1)
    inv_tg0 = 1.0 / (float(n_obs) * gamma_0)
    denom_w = float(lag_l + 1)
    eta_sum = 0.0
    for k in range(1, max_k + 1):
        rho_k = float(np.dot(centered[k:], centered[:-k])) * inv_tg0
        eta_sum += (1.0 - float(k) / denom_w) * rho_k
    eta = 1.0 + 2.0 * eta_sum
    if not math.isfinite(eta) or eta <= 1e-12:
        return None
    else:
        return _finite_float(SQRT_252 * x_bar / math.sqrt(gamma_0 * eta))


def _max_drawdown_pct(returns: np.ndarray) -> float | None:
    if returns.size == 0:
        return None
    else:
        pass
    gross = 1.0 + returns
    if bool(np.any(gross <= 0.0)):
        return None
    else:
        pass
    log_eq = np.cumsum(np.log(gross))
    log_peak = np.maximum(0.0, np.maximum.accumulate(log_eq))
    worst_log_dd = float(np.min(log_eq - log_peak))
    return _finite_float(-math.expm1(worst_log_dd) * 100.0)


def _count_regime_spells(labels: Sequence[VolRegime], target: VolRegime) -> int:
    spells = 0
    in_spell = False
    for lbl in labels:
        if lbl == target:
            if not in_spell:
                spells += 1
                in_spell = True
            else:
                pass
        else:
            in_spell = False
    return spells


class _SlidingCausalPercentile:
    """Strictly causal O(log W) trailing rolling midrank percentile over valid finite values.

    Maintains all finite observations within `(idx - rolling_window, idx]` in sorted order so
    querying at `idx = t - 1` never inspects any future index `>= t`.
    """

    def __init__(self, rolling_window: int, min_obs: int) -> None:
        self._window = rolling_window
        self._min_obs = min_obs
        self._queue: deque[tuple[int, float]] = deque()
        self._sorted: list[float] = []

    def push_and_rank(self, idx: int, value: float | None) -> float | None:
        cutoff = idx - self._window
        while self._queue and self._queue[0][0] <= cutoff:
            _, old_val = self._queue.popleft()
            pos = bisect.bisect_left(self._sorted, old_val)
            self._sorted.pop(pos)

        if value is None or not math.isfinite(value):
            return None
        else:
            pass

        self._queue.append((idx, value))
        bisect.insort(self._sorted, value)
        n_valid = len(self._sorted)
        if n_valid < self._min_obs:
            return None
        else:
            pass

        lo = bisect.bisect_left(self._sorted, value)
        hi = bisect.bisect_right(self._sorted, value)
        less = lo
        equal = hi - lo
        return (float(less) + 0.5 * float(equal)) / float(n_valid)


# ---------------------------------------------------------------------------
# Part 1: Strictly Causal 4-State Volatility Regime Classifier
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CausalRegimeClassification:
    """Output of strictly causal (`<= t - 1` lagged) 4-state volatility regime classification."""

    regime_basis: RegimeBasis
    n_obs: int
    rolling_window: int
    min_obs: int
    regimes: tuple[VolRegime, ...]
    counts: Mapping[str, int]
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": REGIME_STABILITY_VERSION,
            "regime_basis": self.regime_basis,
            "n_obs": self.n_obs,
            "rolling_window": self.rolling_window,
            "min_obs": self.min_obs,
            "regimes": list(self.regimes),
            "counts": dict(self.counts),
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def _fail_classification(
    basis: RegimeBasis,
    n_obs: int,
    rolling_window: int,
    min_obs: int,
    reason: MissingReason,
) -> CausalRegimeClassification:
    return CausalRegimeClassification(
        regime_basis=basis,
        n_obs=n_obs,
        rolling_window=rolling_window,
        min_obs=min_obs,
        regimes=(),
        counts={k: 0 for k in ALL_VOL_REGIMES},
        valid=False,
        missing_reason=reason,
    )


def _count_all_regimes(regimes: Sequence[VolRegime]) -> dict[str, int]:
    counts: dict[str, int] = {k: 0 for k in ALL_VOL_REGIMES}
    for r in regimes:
        counts[r] = counts.get(r, 0) + 1
    return counts


def classify_causal_vol_regimes(
    *,
    regime_basis: RegimeBasis = "vix_hybrid",
    vix: Sequence[float | None] | np.ndarray | None = None,
    vix3m: Sequence[float | None] | np.ndarray | None = None,
    returns: Sequence[float | None] | np.ndarray | None = None,
    rolling_window: int = DEFAULT_ROLLING_WINDOW,
    min_obs: int = DEFAULT_MIN_OBS,
    rv_window: int = 21,
    ewma_fast_span: int = 21,
    ewma_slow_span: int = 252,
) -> CausalRegimeClassification:
    """Classify each trading session `t` into `low_vol | normal_vol | high_vol | crisis | unknown`.

    STRICT ANTI-LOOKAHEAD RULE:
    - `regimes[t]` depends EXCLUSIVELY on observations at indices `0 .. t - 1` (`regimes[0]` is
      always `"unknown"`). Same-day `vix[t]`, `vix3m[t]`, and `returns[t]` are NEVER read when
      assigning `regimes[t]`.
    - Rolling percentiles use a strictly trailing window `rolling_window` (default 1260 sessions)
      with warmup floor `min_obs` (default 252 sessions) and NEVER full-sample quantiles.
    """
    safe_basis: RegimeBasis = (
        regime_basis
        if regime_basis in ("vix_hybrid", "asset_rv_percentile", "asset_ewma_ratio")
        else "vix_hybrid"
    )
    if regime_basis not in ("vix_hybrid", "asset_rv_percentile", "asset_ewma_ratio"):
        return _fail_classification(safe_basis, 0, rolling_window, min_obs, "invalid_parameter")
    else:
        pass
    if rolling_window < 2 or min_obs < 2 or min_obs > rolling_window:
        return _fail_classification(safe_basis, 0, rolling_window, min_obs, "invalid_parameter")
    else:
        pass

    if safe_basis == "vix_hybrid":
        if vix is None:
            return _fail_classification(
                safe_basis, 0, rolling_window, min_obs, "missing_basis_series"
            )
        else:
            pass
        n_total = len(vix)
        if vix3m is not None and len(vix3m) != n_total:
            return _fail_classification(
                safe_basis, n_total, rolling_window, min_obs, "length_mismatch"
            )
        else:
            pass
        if n_total == 0:
            return _fail_classification(safe_basis, 0, rolling_window, min_obs, "insufficient_obs")
        else:
            pass

        out: list[VolRegime] = ["unknown"] * n_total
        tracker = _SlidingCausalPercentile(rolling_window=rolling_window, min_obs=min_obs)
        # Iterate lag_idx = 0 .. n_total - 2 -> assigns regimes[lag_idx + 1] strictly <= t - 1.
        for lag_idx in range(n_total - 1):
            v_lag = _as_optional_float(vix[lag_idx])
            if v_lag is not None and v_lag <= 0.0:
                v_lag = None
            else:
                pass
            p_lag = tracker.push_and_rank(lag_idx, v_lag)
            if v_lag is None or p_lag is None:
                out[lag_idx + 1] = "unknown"
                continue
            else:
                pass

            ratio_val: float | None = None
            if vix3m is not None:
                v3_lag = _as_optional_float(vix3m[lag_idx])
                if v3_lag is not None and v3_lag > 0.0:
                    ratio_val = v_lag / v3_lag
                else:
                    pass
            else:
                pass

            if (
                p_lag >= PCT_CRISIS
                or v_lag >= VIX_CRISIS_LEVEL
                or (ratio_val is not None and ratio_val >= VIX_RATIO_CRISIS)
            ):
                out[lag_idx + 1] = "crisis"
            elif p_lag >= PCT_HIGH_VIX or v_lag >= VIX_HIGH_LEVEL:
                out[lag_idx + 1] = "high_vol"
            elif p_lag < PCT_LOW and v_lag < VIX_LOW_LEVEL:
                out[lag_idx + 1] = "low_vol"
            else:
                out[lag_idx + 1] = "normal_vol"

        reg_tuple = tuple(out)
        return CausalRegimeClassification(
            regime_basis=safe_basis,
            n_obs=n_total,
            rolling_window=rolling_window,
            min_obs=min_obs,
            regimes=reg_tuple,
            counts=_count_all_regimes(reg_tuple),
            valid=True,
            missing_reason=None,
        )

    elif safe_basis == "asset_rv_percentile":
        if returns is None:
            return _fail_classification(
                safe_basis, 0, rolling_window, min_obs, "missing_basis_series"
            )
        else:
            pass
        if rv_window < 2:
            return _fail_classification(
                safe_basis, len(returns), rolling_window, min_obs, "invalid_parameter"
            )
        else:
            pass
        n_total = len(returns)
        if n_total == 0:
            return _fail_classification(safe_basis, 0, rolling_window, min_obs, "insufficient_obs")
        else:
            pass

        lam_rv = _span_to_ewma_lambda(rv_window)
        ewma_vol = qm.compute_causal_ewma_vol(returns, lam=lam_rv, seed_window=rv_window)
        out = ["unknown"] * n_total
        tracker = _SlidingCausalPercentile(rolling_window=rolling_window, min_obs=min_obs)
        for lag_idx in range(n_total - 1):
            vol_lag = ewma_vol[lag_idx]
            p_lag = tracker.push_and_rank(lag_idx, vol_lag)
            if vol_lag is None or p_lag is None:
                out[lag_idx + 1] = "unknown"
            elif p_lag >= PCT_CRISIS:
                out[lag_idx + 1] = "crisis"
            elif p_lag >= PCT_HIGH_ASSET:
                out[lag_idx + 1] = "high_vol"
            elif p_lag < PCT_LOW:
                out[lag_idx + 1] = "low_vol"
            else:
                out[lag_idx + 1] = "normal_vol"

        reg_tuple = tuple(out)
        return CausalRegimeClassification(
            regime_basis=safe_basis,
            n_obs=n_total,
            rolling_window=rolling_window,
            min_obs=min_obs,
            regimes=reg_tuple,
            counts=_count_all_regimes(reg_tuple),
            valid=True,
            missing_reason=None,
        )

    else:
        if returns is None:
            return _fail_classification(
                safe_basis, 0, rolling_window, min_obs, "missing_basis_series"
            )
        else:
            pass
        if ewma_fast_span < 2 or ewma_slow_span <= ewma_fast_span:
            return _fail_classification(
                safe_basis, len(returns), rolling_window, min_obs, "invalid_parameter"
            )
        else:
            pass
        n_total = len(returns)
        if n_total == 0:
            return _fail_classification(safe_basis, 0, rolling_window, min_obs, "insufficient_obs")
        else:
            pass

        fast_vol = qm.compute_causal_ewma_vol(
            returns, lam=_span_to_ewma_lambda(ewma_fast_span), seed_window=ewma_fast_span
        )
        slow_vol = qm.compute_causal_ewma_vol(
            returns, lam=_span_to_ewma_lambda(ewma_slow_span), seed_window=ewma_slow_span
        )
        out = ["unknown"] * n_total
        for lag_idx in range(n_total - 1):
            fv = fast_vol[lag_idx]
            sv_val = slow_vol[lag_idx]
            if fv is None or sv_val is None or sv_val <= 1e-12:
                out[lag_idx + 1] = "unknown"
            else:
                ratio = fv / sv_val
                if ratio >= EWMA_RATIO_CRISIS:
                    out[lag_idx + 1] = "crisis"
                elif ratio >= EWMA_RATIO_HIGH:
                    out[lag_idx + 1] = "high_vol"
                elif ratio < EWMA_RATIO_LOW:
                    out[lag_idx + 1] = "low_vol"
                else:
                    out[lag_idx + 1] = "normal_vol"

        reg_tuple = tuple(out)
        return CausalRegimeClassification(
            regime_basis=safe_basis,
            n_obs=n_total,
            rolling_window=rolling_window,
            min_obs=min_obs,
            regimes=reg_tuple,
            counts=_count_all_regimes(reg_tuple),
            valid=True,
            missing_reason=None,
        )


# ---------------------------------------------------------------------------
# Part 2: Volatility-Regime Stratified Performance & Stability Scorecard
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RegimePerformanceRow:
    """Stratified performance and tail-risk metrics inside a single volatility regime."""

    regime: VolRegime
    n_sessions: int
    pct_of_sample: float
    covered: bool
    n_spells: int
    low_sample: bool
    ann_return_pct: float | None
    ann_active_pp: float | None
    ann_vol_pct: float | None
    hac_sharpe: float | None
    strategy_hac_sharpe: float | None
    cagr_contrib_pp: float | None
    avg_exposure: float | None
    hist_var_95_pct: float | None
    hist_es_95_pct: float | None
    worst_day_pct: float | None
    turnover_ann: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "regime": self.regime,
            "n_sessions": self.n_sessions,
            "pct_of_sample": self.pct_of_sample,
            "covered": self.covered,
            "n_spells": self.n_spells,
            "low_sample": self.low_sample,
            "ann_return_pct": self.ann_return_pct,
            "ann_active_pp": self.ann_active_pp,
            "ann_vol_pct": self.ann_vol_pct,
            "hac_sharpe": self.hac_sharpe,
            "strategy_hac_sharpe": self.strategy_hac_sharpe,
            "cagr_contrib_pp": self.cagr_contrib_pp,
            "avg_exposure": self.avg_exposure,
            "hist_var_95_pct": self.hist_var_95_pct,
            "hist_es_95_pct": self.hist_es_95_pct,
            "worst_day_pct": self.worst_day_pct,
            "turnover_ann": self.turnover_ann,
        }


@dataclass(frozen=True)
class VolRegimeStabilityResult:
    """Full volatility-regime stratified scorecard and quantitative stability diagnostics."""

    split: StabilitySplit
    dev_end_date: str | None
    start_date: str | None
    end_date: str | None
    n_sessions_total: int
    unclassified_sessions: int
    min_regime_covered_sessions: int
    overall_cagr_pct: float | None
    overall_ann_active_pp: float | None
    overall_hac_sharpe: float | None
    by_regime: Mapping[str, RegimePerformanceRow]
    covered_regimes: int
    positive_regimes_count: int
    regime_active_dispersion: float | None
    worst_regime_key: KnownVolRegime | None
    worst_regime_active_pp: float | None
    crisis_tail_alpha_pp: float | None
    max_regime_active_share: float | None
    regime_concentration_flag: bool
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": REGIME_STABILITY_VERSION,
            "split": self.split,
            "dev_end_date": self.dev_end_date,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "n_sessions_total": self.n_sessions_total,
            "unclassified_sessions": self.unclassified_sessions,
            "min_regime_covered_sessions": self.min_regime_covered_sessions,
            "overall_cagr_pct": self.overall_cagr_pct,
            "overall_ann_active_pp": self.overall_ann_active_pp,
            "overall_hac_sharpe": self.overall_hac_sharpe,
            "by_regime": {k: v.to_dict() for k, v in self.by_regime.items()},
            "covered_regimes": self.covered_regimes,
            "positive_regimes_count": self.positive_regimes_count,
            "regime_active_dispersion": self.regime_active_dispersion,
            "worst_regime_key": self.worst_regime_key,
            "worst_regime_active_pp": self.worst_regime_active_pp,
            "crisis_tail_alpha_pp": self.crisis_tail_alpha_pp,
            "max_regime_active_share": self.max_regime_active_share,
            "regime_concentration_flag": self.regime_concentration_flag,
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def _fail_vol_stability(
    split: StabilitySplit,
    dev_end_date: str | None,
    min_covered: int,
    reason: MissingReason,
) -> VolRegimeStabilityResult:
    return VolRegimeStabilityResult(
        split=split,
        dev_end_date=dev_end_date,
        start_date=None,
        end_date=None,
        n_sessions_total=0,
        unclassified_sessions=0,
        min_regime_covered_sessions=min_covered,
        overall_cagr_pct=None,
        overall_ann_active_pp=None,
        overall_hac_sharpe=None,
        by_regime={},
        covered_regimes=0,
        positive_regimes_count=0,
        regime_active_dispersion=None,
        worst_regime_key=None,
        worst_regime_active_pp=None,
        crisis_tail_alpha_pp=None,
        max_regime_active_share=None,
        regime_concentration_flag=False,
        valid=False,
        missing_reason=reason,
    )


def _extract_scored_slice(
    *,
    dates: Sequence[str],
    strategy_returns: Sequence[float | None] | np.ndarray,
    benchmark_returns: Sequence[float | None] | np.ndarray,
    regime_labels: Sequence[VolRegime],
    exposures: Sequence[float | None] | np.ndarray | None,
    turnovers: Sequence[float | None] | np.ndarray | None,
    split: StabilitySplit,
    dev_end_date: str,
) -> tuple[
    tuple[str, ...] | None,
    np.ndarray | None,
    np.ndarray | None,
    tuple[VolRegime, ...] | None,
    np.ndarray | None,
    np.ndarray | None,
    MissingReason | None,
]:
    """Physically truncate strictly `< dev_end_date` (when `dev_only`) BEFORE reading values."""
    n_total = len(dates)
    if (
        len(strategy_returns) != n_total
        or len(benchmark_returns) != n_total
        or len(regime_labels) != n_total
        or (exposures is not None and len(exposures) != n_total)
        or (turnovers is not None and len(turnovers) != n_total)
    ):
        return None, None, None, None, None, None, "length_mismatch"
    else:
        pass

    kept_dates: list[str] = []
    kept_strat: list[float] = []
    kept_bench: list[float] = []
    kept_reg: list[VolRegime] = []
    kept_exp: list[float] = []
    kept_turn: list[float] = []
    prev_d: str | None = None

    for idx in range(n_total):
        d_str = dates[idx]
        if split == "dev_only" and d_str >= dev_end_date:
            continue
        else:
            pass
        if prev_d is not None and d_str <= prev_d:
            return None, None, None, None, None, None, "invalid_parameter"
        else:
            pass
        prev_d = d_str

        rs = _as_optional_float(strategy_returns[idx])
        rb = _as_optional_float(benchmark_returns[idx])
        if rs is None or rb is None:
            return None, None, None, None, None, None, "non_finite_input"
        else:
            pass

        lbl = regime_labels[idx]
        if lbl not in VALID_VOL_REGIME_SET:
            return None, None, None, None, None, None, "invalid_parameter"
        else:
            pass

        if exposures is not None:
            ev = _as_optional_float(exposures[idx])
            if ev is None:
                return None, None, None, None, None, None, "non_finite_input"
            else:
                kept_exp.append(ev)
        else:
            pass

        if turnovers is not None:
            tv = _as_optional_float(turnovers[idx])
            if tv is None or tv < 0.0:
                return None, None, None, None, None, None, "non_finite_input"
            else:
                kept_turn.append(tv)
        else:
            pass

        kept_dates.append(d_str)
        kept_strat.append(rs)
        kept_bench.append(rb)
        kept_reg.append(lbl)

    if not kept_dates:
        return None, None, None, None, None, None, "insufficient_obs"
    else:
        pass

    arr_s = np.asarray(kept_strat, dtype=np.float64)
    arr_b = np.asarray(kept_bench, dtype=np.float64)
    if bool(np.any(1.0 + arr_s <= 0.0)) or bool(np.any(1.0 + arr_b <= 0.0)):
        return None, None, None, None, None, None, "non_positive_equity"
    else:
        pass

    arr_e = np.asarray(kept_exp, dtype=np.float64) if exposures is not None else None
    arr_t = np.asarray(kept_turn, dtype=np.float64) if turnovers is not None else None
    return tuple(kept_dates), arr_s, arr_b, tuple(kept_reg), arr_e, arr_t, None


def evaluate_vol_regime_stability(
    *,
    dates: Sequence[str],
    strategy_returns: Sequence[float | None] | np.ndarray,
    benchmark_returns: Sequence[float | None] | np.ndarray,
    regime_labels: Sequence[VolRegime],
    exposures: Sequence[float | None] | np.ndarray | None = None,
    turnovers: Sequence[float | None] | np.ndarray | None = None,
    split: StabilitySplit = "dev_only",
    dev_end_date: str = verify_core.FINAL_OOS_START,
    min_regime_covered_sessions: int = DEFAULT_MIN_REGIME_COVERED_SESSIONS,
) -> VolRegimeStabilityResult:
    """Stratify strategy vs paired Benchmark B performance across causal volatility regimes."""
    safe_split: StabilitySplit = split if split in ("dev_only", "full_unsealed") else "dev_only"
    eff_dev_end = dev_end_date if safe_split == "dev_only" else None
    if split not in ("dev_only", "full_unsealed") or min_regime_covered_sessions < 2:
        return _fail_vol_stability(
            safe_split, eff_dev_end, min_regime_covered_sessions, "invalid_parameter"
        )
    else:
        pass

    (
        scored_dates,
        arr_s,
        arr_b,
        scored_regs,
        arr_e,
        arr_t,
        slice_err,
    ) = _extract_scored_slice(
        dates=dates,
        strategy_returns=strategy_returns,
        benchmark_returns=benchmark_returns,
        regime_labels=regime_labels,
        exposures=exposures,
        turnovers=turnovers,
        split=safe_split,
        dev_end_date=dev_end_date,
    )
    if (
        slice_err is not None
        or scored_dates is None
        or arr_s is None
        or arr_b is None
        or scored_regs is None
    ):
        return _fail_vol_stability(
            safe_split,
            eff_dev_end,
            min_regime_covered_sessions,
            slice_err or "insufficient_obs",
        )
    else:
        pass

    n_tot = int(arr_s.size)
    arr_active = arr_s - arr_b
    log_s = np.log1p(arr_s)
    total_log_ann = (float(np.sum(log_s)) * TRADING_DAYS_PER_YEAR) / float(n_tot)
    overall_cagr = math.expm1(total_log_ann)
    overall_cagr_pct = overall_cagr * 100.0
    overall_active_pp = float(np.mean(arr_active)) * TRADING_DAYS_PER_YEAR * 100.0
    overall_hac_sr = _compute_bartlett_hac_sharpe_any_n(arr_active)

    # Exact CAGR attribution scaling so sum(cagr_contrib_pp) == overall_cagr_pct.
    cagr_scale = (overall_cagr / total_log_ann) if abs(total_log_ann) > 1e-12 else 1.0

    by_regime: dict[str, RegimePerformanceRow] = {}
    known_active_sums: dict[KnownVolRegime, float] = {}

    for reg in ALL_VOL_REGIMES:
        idxs = [i for i, lbl in enumerate(scored_regs) if lbl == reg]
        n_reg = len(idxs)
        pct_sample = (float(n_reg) / float(n_tot)) * 100.0
        n_spells = _count_regime_spells(scored_regs, reg)
        covered = reg != "unknown" and n_reg >= min_regime_covered_sessions
        low_sample = n_reg < DEFAULT_LOW_SAMPLE_THRESHOLD

        if n_reg == 0:
            by_regime[reg] = RegimePerformanceRow(
                regime=reg,
                n_sessions=0,
                pct_of_sample=0.0,
                covered=False,
                n_spells=0,
                low_sample=True,
                ann_return_pct=None,
                ann_active_pp=None,
                ann_vol_pct=None,
                hac_sharpe=None,
                strategy_hac_sharpe=None,
                cagr_contrib_pp=None,
                avg_exposure=None,
                hist_var_95_pct=None,
                hist_es_95_pct=None,
                worst_day_pct=None,
                turnover_ann=None,
            )
            if reg in KNOWN_VOL_REGIMES:
                known_active_sums[reg] = 0.0
            else:
                pass
            continue
        else:
            pass

        idx_arr = np.asarray(idxs, dtype=np.int64)
        rs_g = arr_s[idx_arr]
        da_g = arr_active[idx_arr]
        ls_g = log_s[idx_arr]

        ann_ret_pct = float(np.mean(rs_g)) * TRADING_DAYS_PER_YEAR * 100.0
        ann_act_pp = float(np.mean(da_g)) * TRADING_DAYS_PER_YEAR * 100.0
        ann_vol_pct = (
            _finite_float(float(np.std(rs_g, ddof=1)) * SQRT_252 * 100.0) if n_reg >= 2 else None
        )
        hac_sr = _compute_bartlett_hac_sharpe_any_n(da_g)
        strat_hac_sr = _compute_bartlett_hac_sharpe_any_n(rs_g)
        log_contrib_ann = (float(np.sum(ls_g)) * TRADING_DAYS_PER_YEAR) / float(n_tot)
        cagr_contrib_pp = _finite_float(log_contrib_ann * cagr_scale * 100.0)

        avg_exp = _finite_float(float(np.mean(arr_e[idx_arr]))) if arr_e is not None else None
        turn_ann = (
            _finite_float(float(np.mean(arr_t[idx_arr])) * TRADING_DAYS_PER_YEAR)
            if arr_t is not None
            else None
        )

        var_es = qm.compute_var_es(rs_g, levels=(0.95,))
        worst_day = _finite_float(float(np.min(rs_g)) * 100.0)

        by_regime[reg] = RegimePerformanceRow(
            regime=reg,
            n_sessions=n_reg,
            pct_of_sample=pct_sample,
            covered=covered,
            n_spells=n_spells,
            low_sample=low_sample,
            ann_return_pct=_finite_float(ann_ret_pct),
            ann_active_pp=_finite_float(ann_act_pp),
            ann_vol_pct=ann_vol_pct,
            hac_sharpe=hac_sr,
            strategy_hac_sharpe=strat_hac_sr,
            cagr_contrib_pp=cagr_contrib_pp,
            avg_exposure=avg_exp,
            hist_var_95_pct=var_es.var_95_pct,
            hist_es_95_pct=var_es.es_95_pct,
            worst_day_pct=worst_day,
            turnover_ann=turn_ann,
        )
        if reg in KNOWN_VOL_REGIMES:
            known_active_sums[reg] = float(np.sum(da_g))
        else:
            pass

    covered_rows = [by_regime[reg] for reg in KNOWN_VOL_REGIMES if by_regime[reg].covered]
    covered_count = len(covered_rows)
    pos_count = sum(
        1 for row in covered_rows if row.ann_active_pp is not None and row.ann_active_pp > 0.0
    )

    covered_actives = [
        float(row.ann_active_pp) for row in covered_rows if row.ann_active_pp is not None
    ]
    if len(covered_actives) >= 2:
        dispersion: float | None = _finite_float(float(np.std(covered_actives, ddof=1)))
    else:
        dispersion = None

    worst_key: KnownVolRegime | None = None
    worst_val: float | None = None
    for reg in KNOWN_VOL_REGIMES:
        row = by_regime[reg]
        if row.covered and row.ann_active_pp is not None:
            if worst_val is None or row.ann_active_pp < worst_val:
                worst_val = row.ann_active_pp
                worst_key = reg
            else:
                pass
        else:
            pass

    crisis_row = by_regime["crisis"]
    normal_row = by_regime["normal_vol"]
    if (
        crisis_row.covered
        and normal_row.covered
        and crisis_row.ann_active_pp is not None
        and normal_row.ann_active_pp is not None
    ):
        crisis_tail_alpha: float | None = _finite_float(
            crisis_row.ann_active_pp - normal_row.ann_active_pp
        )
    else:
        crisis_tail_alpha = None

    # Regime concentration check: > 75% of positive total active return from one single regime.
    total_known_active = math.fsum(known_active_sums.values())
    if total_known_active > 1e-12:
        max_contrib = max(known_active_sums.values())
        max_share: float | None = _finite_float(max_contrib / total_known_active)
        conc_flag = max_share is not None and max_share > REGIME_CONCENTRATION_THRESHOLD + 1e-12
    else:
        max_share = None
        conc_flag = False

    return VolRegimeStabilityResult(
        split=safe_split,
        dev_end_date=eff_dev_end,
        start_date=scored_dates[0],
        end_date=scored_dates[-1],
        n_sessions_total=n_tot,
        unclassified_sessions=by_regime["unknown"].n_sessions,
        min_regime_covered_sessions=min_regime_covered_sessions,
        overall_cagr_pct=_finite_float(overall_cagr_pct),
        overall_ann_active_pp=_finite_float(overall_active_pp),
        overall_hac_sharpe=overall_hac_sr,
        by_regime=by_regime,
        covered_regimes=covered_count,
        positive_regimes_count=pos_count,
        regime_active_dispersion=dispersion,
        worst_regime_key=worst_key,
        worst_regime_active_pp=worst_val,
        crisis_tail_alpha_pp=crisis_tail_alpha,
        max_regime_active_share=max_share,
        regime_concentration_flag=conc_flag,
        valid=True,
        missing_reason=None,
    )


# ---------------------------------------------------------------------------
# Part 3: 7-Asset-Class Cross-Asset Stability Matrix
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AssetStabilityInput:
    """Pre-computed per-asset returns and causal regime labels under frozen strategy rules."""

    symbol: str
    asset_class: AssetClass
    dates: Sequence[str]
    strategy_returns: Sequence[float | None] | np.ndarray
    benchmark_returns: Sequence[float | None] | np.ndarray
    regime_labels: Sequence[VolRegime]
    exposures: Sequence[float | None] | np.ndarray | None = None
    turnovers: Sequence[float | None] | np.ndarray | None = None


@dataclass(frozen=True)
class CrossAssetRow:
    """Per-asset generalization summary row inside the cross-asset stability matrix."""

    symbol: str
    asset_class: AssetClass
    n_sessions: int
    ann_active_pp: float | None
    hac_sharpe_active: float | None
    cagr_strat_pct: float | None
    cagr_bench_pct: float | None
    max_drawdown_strat_pct: float | None
    max_drawdown_bench_pct: float | None
    vol_drag_saved_pp: float | None
    covered_regimes: int
    positive_regimes_count: int
    regime_concentration_flag: bool
    per_vol_regime_active_pp: Mapping[str, float | None]
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "asset_class": self.asset_class,
            "n_sessions": self.n_sessions,
            "ann_active_pp": self.ann_active_pp,
            "hac_sharpe_active": self.hac_sharpe_active,
            "cagr_strat_pct": self.cagr_strat_pct,
            "cagr_bench_pct": self.cagr_bench_pct,
            "max_drawdown_strat_pct": self.max_drawdown_strat_pct,
            "max_drawdown_bench_pct": self.max_drawdown_bench_pct,
            "vol_drag_saved_pp": self.vol_drag_saved_pp,
            "covered_regimes": self.covered_regimes,
            "positive_regimes_count": self.positive_regimes_count,
            "regime_concentration_flag": self.regime_concentration_flag,
            "per_vol_regime_active_pp": dict(self.per_vol_regime_active_pp),
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


@dataclass(frozen=True)
class HeatmapCell:
    """Single cell `(asset_class, regime)` of the 2D Cross-Asset x Volatility-Regime heatmap."""

    asset_class: AssetClass
    regime: KnownVolRegime
    covered: bool
    n_assets_covered: int
    total_sessions: int
    mean_active_pp: float | None
    median_active_pp: float | None
    positive_asset_share: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_class": self.asset_class,
            "regime": self.regime,
            "covered": self.covered,
            "n_assets_covered": self.n_assets_covered,
            "total_sessions": self.total_sessions,
            "mean_active_pp": self.mean_active_pp,
            "median_active_pp": self.median_active_pp,
            "positive_asset_share": self.positive_asset_share,
        }


@dataclass(frozen=True)
class AssetClassSummary:
    """Aggregated performance summary for one of the 7 canonical asset classes."""

    asset_class: AssetClass
    n_assets: int
    n_valid_assets: int
    positive_assets: int
    mean_active_pp: float | None
    median_active_pp: float | None
    positive_class: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_class": self.asset_class,
            "n_assets": self.n_assets,
            "n_valid_assets": self.n_valid_assets,
            "positive_assets": self.positive_assets,
            "mean_active_pp": self.mean_active_pp,
            "median_active_pp": self.median_active_pp,
            "positive_class": self.positive_class,
        }


@dataclass(frozen=True)
class CrossAssetStabilityResult:
    """7-Asset-Class x 4-Volatility-Regime stability matrix and anti-overfit diagnostics."""

    split: StabilitySplit
    dev_end_date: str | None
    primary_symbol: str | None
    n_assets_total: int
    n_assets_valid: int
    n_positive_assets: int
    breadth_positive_assets: float | None
    n_classes_covered: int
    n_positive_classes: int
    breadth_positive_classes: float | None
    cross_asset_median_active_pp: float | None
    iqr_active_pp: float | None
    effective_independent_assets: float | None
    effective_independent_assets_pr: float | None
    active_pc1_explained_pct: float | None
    pca_common_sessions: int
    overfit_to_single_asset_flag: bool
    assets: tuple[CrossAssetRow, ...]
    asset_class_summaries: Mapping[str, AssetClassSummary]
    heatmap_asset_classes: tuple[AssetClass, ...]
    heatmap_regimes: tuple[KnownVolRegime, ...]
    heatmap_cells: tuple[HeatmapCell, ...]
    valid: bool
    missing_reason: MissingReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": REGIME_STABILITY_VERSION,
            "split": self.split,
            "dev_end_date": self.dev_end_date,
            "primary_symbol": self.primary_symbol,
            "n_assets_total": self.n_assets_total,
            "n_assets_valid": self.n_assets_valid,
            "n_positive_assets": self.n_positive_assets,
            "breadth_positive_assets": self.breadth_positive_assets,
            "n_classes_covered": self.n_classes_covered,
            "n_positive_classes": self.n_positive_classes,
            "breadth_positive_classes": self.breadth_positive_classes,
            "cross_asset_median_active_pp": self.cross_asset_median_active_pp,
            "iqr_active_pp": self.iqr_active_pp,
            "effective_independent_assets": self.effective_independent_assets,
            "effective_independent_assets_pr": self.effective_independent_assets_pr,
            "active_pc1_explained_pct": self.active_pc1_explained_pct,
            "pca_common_sessions": self.pca_common_sessions,
            "overfit_to_single_asset_flag": self.overfit_to_single_asset_flag,
            "assets": [row.to_dict() for row in self.assets],
            "asset_class_summaries": {
                k: v.to_dict() for k, v in self.asset_class_summaries.items()
            },
            "heatmap_asset_classes": list(self.heatmap_asset_classes),
            "heatmap_regimes": list(self.heatmap_regimes),
            "heatmap_cells": [cell.to_dict() for cell in self.heatmap_cells],
            "valid": self.valid,
            "missing_reason": self.missing_reason,
        }


def _fail_cross_asset(
    split: StabilitySplit,
    dev_end_date: str | None,
    primary_symbol: str | None,
    n_total: int,
    reason: MissingReason,
) -> CrossAssetStabilityResult:
    return CrossAssetStabilityResult(
        split=split,
        dev_end_date=dev_end_date,
        primary_symbol=primary_symbol,
        n_assets_total=n_total,
        n_assets_valid=0,
        n_positive_assets=0,
        breadth_positive_assets=None,
        n_classes_covered=0,
        n_positive_classes=0,
        breadth_positive_classes=None,
        cross_asset_median_active_pp=None,
        iqr_active_pp=None,
        effective_independent_assets=None,
        effective_independent_assets_pr=None,
        active_pc1_explained_pct=None,
        pca_common_sessions=0,
        overfit_to_single_asset_flag=False,
        assets=(),
        asset_class_summaries={},
        heatmap_asset_classes=ALL_ASSET_CLASSES,
        heatmap_regimes=KNOWN_VOL_REGIMES,
        heatmap_cells=(),
        valid=False,
        missing_reason=reason,
    )


def _compute_effective_independent_assets(
    active_by_symbol_date: Mapping[str, Mapping[str, float]],
) -> tuple[float | None, float | None, float | None, int]:
    """Compute `(n_eff_shannon, n_eff_pr, pc1_pct, common_sessions)` via `quant_math` PCA."""
    syms = sorted(active_by_symbol_date.keys())
    if not syms:
        return None, None, None, 0
    else:
        pass
    if len(syms) == 1:
        n_common = len(active_by_symbol_date[syms[0]])
        return 1.0, 1.0, 100.0, n_common
    else:
        pass

    common_dates: set[str] = set(active_by_symbol_date[syms[0]].keys())
    for sym in syms[1:]:
        common_dates.intersection_update(active_by_symbol_date[sym].keys())
    ordered_dates = sorted(common_dates)
    n_common = len(ordered_dates)
    if n_common < 20:
        return None, None, None, n_common
    else:
        pass

    mat = np.empty((n_common, len(syms)), dtype=np.float64)
    for col_idx, sym in enumerate(syms):
        dmap = active_by_symbol_date[sym]
        for row_idx, d_str in enumerate(ordered_dates):
            mat[row_idx, col_idx] = dmap[d_str]

    # Constant-correlation Ledoit-Wolf preserves exact 1.0 on collinear assets & exact N on
    # orthogonal assets while shrinking finite-sample correlation noise on real ETF panels.
    pca = qm.compute_pca_profile(mat, syms, use_ledoit_wolf=True, lw_target="constant_corr")
    if not pca.valid:
        pca = qm.compute_pca_profile(mat, syms, use_ledoit_wolf=True, lw_target="scaled_identity")
    else:
        pass
    if not pca.valid:
        return None, None, None, n_common
    else:
        return pca.n_eff_shannon, pca.n_eff_pr, pca.pc1_explained_pct, n_common


def evaluate_cross_asset_stability(
    assets: Mapping[str, AssetStabilityInput],
    *,
    primary_symbol: str | None = None,
    split: StabilitySplit = "dev_only",
    dev_end_date: str = verify_core.FINAL_OOS_START,
    min_regime_covered_sessions: int = DEFAULT_MIN_REGIME_COVERED_SESSIONS,
) -> CrossAssetStabilityResult:
    """Evaluate frozen-parameter generalization across asset classes and volatility regimes."""
    safe_split: StabilitySplit = split if split in ("dev_only", "full_unsealed") else "dev_only"
    eff_dev_end = dev_end_date if safe_split == "dev_only" else None
    if split not in ("dev_only", "full_unsealed") or min_regime_covered_sessions < 2:
        return _fail_cross_asset(
            safe_split, eff_dev_end, primary_symbol, len(assets), "invalid_parameter"
        )
    else:
        pass
    if not assets:
        return _fail_cross_asset(safe_split, eff_dev_end, primary_symbol, 0, "no_valid_assets")
    else:
        pass
    if primary_symbol is not None:
        valid_syms = {item.symbol.strip() or key.strip() for key, item in assets.items()}
        if primary_symbol not in valid_syms:
            return _fail_cross_asset(
                safe_split, eff_dev_end, primary_symbol, len(assets), "invalid_parameter"
            )
        else:
            pass
    else:
        pass

    rows: list[CrossAssetRow] = []
    valid_vol_results: dict[str, tuple[AssetClass, VolRegimeStabilityResult]] = {}
    active_by_sym_date: dict[str, dict[str, float]] = {}

    for key in sorted(assets.keys()):
        item = assets[key]
        sym = item.symbol.strip() or key.strip()
        if item.asset_class not in VALID_ASSET_CLASS_SET:
            return _fail_cross_asset(
                safe_split, eff_dev_end, primary_symbol, len(assets), "invalid_parameter"
            )
        else:
            pass

        vol_res = evaluate_vol_regime_stability(
            dates=item.dates,
            strategy_returns=item.strategy_returns,
            benchmark_returns=item.benchmark_returns,
            regime_labels=item.regime_labels,
            exposures=item.exposures,
            turnovers=item.turnovers,
            split=safe_split,
            dev_end_date=dev_end_date,
            min_regime_covered_sessions=min_regime_covered_sessions,
        )
        if not vol_res.valid:
            rows.append(
                CrossAssetRow(
                    symbol=sym,
                    asset_class=item.asset_class,
                    n_sessions=0,
                    ann_active_pp=None,
                    hac_sharpe_active=None,
                    cagr_strat_pct=None,
                    cagr_bench_pct=None,
                    max_drawdown_strat_pct=None,
                    max_drawdown_bench_pct=None,
                    vol_drag_saved_pp=None,
                    covered_regimes=0,
                    positive_regimes_count=0,
                    regime_concentration_flag=False,
                    per_vol_regime_active_pp={r: None for r in KNOWN_VOL_REGIMES},
                    valid=False,
                    missing_reason=vol_res.missing_reason,
                )
            )
            continue
        else:
            pass

        scored_dates, arr_s, arr_b, _, _, _, _ = _extract_scored_slice(
            dates=item.dates,
            strategy_returns=item.strategy_returns,
            benchmark_returns=item.benchmark_returns,
            regime_labels=item.regime_labels,
            exposures=item.exposures,
            turnovers=item.turnovers,
            split=safe_split,
            dev_end_date=dev_end_date,
        )
        assert scored_dates is not None and arr_s is not None and arr_b is not None

        drag_s = qm.compute_volatility_drag(arr_s)
        drag_b = qm.compute_volatility_drag(arr_b)
        if (
            drag_s.valid
            and drag_b.valid
            and drag_s.exact_drag_pct is not None
            and (drag_b.exact_drag_pct is not None)
        ):
            vol_drag_saved: float | None = _finite_float(
                drag_b.exact_drag_pct - drag_s.exact_drag_pct
            )
        else:
            vol_drag_saved = None

        cagr_bench_pct = drag_b.geom_cagr_pct if drag_b.valid else None
        mdd_s = _max_drawdown_pct(arr_s)
        mdd_b = _max_drawdown_pct(arr_b)

        per_reg_map: dict[str, float | None] = {}
        for reg in KNOWN_VOL_REGIMES:
            r_row = vol_res.by_regime[reg]
            per_reg_map[reg] = r_row.ann_active_pp if r_row.covered else None

        rows.append(
            CrossAssetRow(
                symbol=sym,
                asset_class=item.asset_class,
                n_sessions=vol_res.n_sessions_total,
                ann_active_pp=vol_res.overall_ann_active_pp,
                hac_sharpe_active=vol_res.overall_hac_sharpe,
                cagr_strat_pct=vol_res.overall_cagr_pct,
                cagr_bench_pct=cagr_bench_pct,
                max_drawdown_strat_pct=mdd_s,
                max_drawdown_bench_pct=mdd_b,
                vol_drag_saved_pp=vol_drag_saved,
                covered_regimes=vol_res.covered_regimes,
                positive_regimes_count=vol_res.positive_regimes_count,
                regime_concentration_flag=vol_res.regime_concentration_flag,
                per_vol_regime_active_pp=per_reg_map,
                valid=True,
                missing_reason=None,
            )
        )
        valid_vol_results[sym] = (item.asset_class, vol_res)
        active_by_sym_date[sym] = {
            d_str: float(arr_s[i] - arr_b[i]) for i, d_str in enumerate(scored_dates)
        }

    valid_rows = [row for row in rows if row.valid]
    n_valid = len(valid_rows)
    if n_valid == 0:
        return _fail_cross_asset(
            safe_split, eff_dev_end, primary_symbol, len(assets), "no_valid_assets"
        )
    else:
        pass

    valid_actives = [
        float(row.ann_active_pp) for row in valid_rows if row.ann_active_pp is not None
    ]
    n_pos_assets = sum(1 for v in valid_actives if v > 0.0)
    breadth_assets = _finite_float(float(n_pos_assets) / float(n_valid))
    if valid_actives:
        med_active: float | None = _finite_float(float(np.median(valid_actives)))
        q75 = float(np.quantile(valid_actives, 0.75, method="linear"))
        q25 = float(np.quantile(valid_actives, 0.25, method="linear"))
        iqr_active: float | None = _finite_float(q75 - q25)
    else:
        med_active = None
        iqr_active = None

    # Asset class summaries across all 7 canonical classes.
    class_summaries: dict[str, AssetClassSummary] = {}
    n_classes_cov = 0
    n_pos_classes = 0
    for ac in ALL_ASSET_CLASSES:
        all_ac = [r for r in rows if r.asset_class == ac]
        val_ac = [r for r in all_ac if r.valid and r.ann_active_pp is not None]
        if not val_ac:
            class_summaries[ac] = AssetClassSummary(
                asset_class=ac,
                n_assets=len(all_ac),
                n_valid_assets=0,
                positive_assets=0,
                mean_active_pp=None,
                median_active_pp=None,
                positive_class=False,
            )
        else:
            vals = [float(r.ann_active_pp) for r in val_ac if r.ann_active_pp is not None]
            mean_ac = float(np.mean(vals))
            med_ac = float(np.median(vals))
            pos_ac = sum(1 for v in vals if v > 0.0)
            is_pos_cls = mean_ac > 0.0
            n_classes_cov += 1
            if is_pos_cls:
                n_pos_classes += 1
            else:
                pass
            class_summaries[ac] = AssetClassSummary(
                asset_class=ac,
                n_assets=len(all_ac),
                n_valid_assets=len(val_ac),
                positive_assets=pos_ac,
                mean_active_pp=_finite_float(mean_ac),
                median_active_pp=_finite_float(med_ac),
                positive_class=is_pos_cls,
            )

    breadth_classes = (
        _finite_float(float(n_pos_classes) / float(n_classes_cov)) if n_classes_cov > 0 else None
    )

    # 2D Asset Class x Volatility Regime Heatmap.
    heatmap_cells: list[HeatmapCell] = []
    for ac in ALL_ASSET_CLASSES:
        ac_vol_items = [vres for ac_k, vres in valid_vol_results.values() if ac_k == ac]
        for reg in KNOWN_VOL_REGIMES:
            cell_vals: list[float] = []
            cell_sessions = 0
            for vres in ac_vol_items:
                r_row = vres.by_regime[reg]
                if r_row.covered and r_row.ann_active_pp is not None:
                    cell_vals.append(float(r_row.ann_active_pp))
                    cell_sessions += r_row.n_sessions
                else:
                    pass
            if not cell_vals:
                heatmap_cells.append(
                    HeatmapCell(
                        asset_class=ac,
                        regime=reg,
                        covered=False,
                        n_assets_covered=0,
                        total_sessions=0,
                        mean_active_pp=None,
                        median_active_pp=None,
                        positive_asset_share=None,
                    )
                )
            else:
                pos_cell = sum(1 for v in cell_vals if v > 0.0)
                heatmap_cells.append(
                    HeatmapCell(
                        asset_class=ac,
                        regime=reg,
                        covered=True,
                        n_assets_covered=len(cell_vals),
                        total_sessions=cell_sessions,
                        mean_active_pp=_finite_float(float(np.mean(cell_vals))),
                        median_active_pp=_finite_float(float(np.median(cell_vals))),
                        positive_asset_share=_finite_float(float(pos_cell) / float(len(cell_vals))),
                    )
                )

    n_eff_shannon, n_eff_pr, pc1_pct, pca_common = _compute_effective_independent_assets(
        active_by_sym_date
    )

    # Single-asset overfit flag: hero Sharpe > 2.5x cross-asset median AND < 50% positive peers.
    row_by_sym = {row.symbol: row for row in valid_rows}
    hero_row: CrossAssetRow | None = None
    if primary_symbol is not None and primary_symbol in row_by_sym:
        hero_row = row_by_sym[primary_symbol]
    else:
        sharpe_candidates = [row for row in valid_rows if row.hac_sharpe_active is not None]
        if sharpe_candidates:
            hero_row = max(
                sharpe_candidates,
                key=lambda r: (float(r.hac_sharpe_active or -math.inf), r.symbol),
            )
        else:
            pass

    overfit_flag = False
    if hero_row is not None and hero_row.hac_sharpe_active is not None and n_valid >= 2:
        peers = [row for row in valid_rows if row.symbol != hero_row.symbol]
        peer_pos_share = sum(
            1 for p in peers if p.ann_active_pp is not None and p.ann_active_pp > 0.0
        ) / float(len(peers))
        all_sharpes = [
            float(r.hac_sharpe_active) for r in valid_rows if r.hac_sharpe_active is not None
        ]
        if all_sharpes and hero_row.hac_sharpe_active > 0.0:
            med_sr = float(np.median(all_sharpes))
            if peer_pos_share < 0.50 and (
                med_sr <= 0.0
                or hero_row.hac_sharpe_active > OVERFIT_SINGLE_ASSET_SHARPE_MULT * med_sr
            ):
                overfit_flag = True
            else:
                pass
        else:
            pass
    else:
        pass

    return CrossAssetStabilityResult(
        split=safe_split,
        dev_end_date=eff_dev_end,
        primary_symbol=primary_symbol,
        n_assets_total=len(assets),
        n_assets_valid=n_valid,
        n_positive_assets=n_pos_assets,
        breadth_positive_assets=breadth_assets,
        n_classes_covered=n_classes_cov,
        n_positive_classes=n_pos_classes,
        breadth_positive_classes=breadth_classes,
        cross_asset_median_active_pp=med_active,
        iqr_active_pp=iqr_active,
        effective_independent_assets=n_eff_shannon,
        effective_independent_assets_pr=n_eff_pr,
        active_pc1_explained_pct=pc1_pct,
        pca_common_sessions=pca_common,
        overfit_to_single_asset_flag=overfit_flag,
        assets=tuple(rows),
        asset_class_summaries=class_summaries,
        heatmap_asset_classes=ALL_ASSET_CLASSES,
        heatmap_regimes=KNOWN_VOL_REGIMES,
        heatmap_cells=tuple(heatmap_cells),
        valid=True,
        missing_reason=None,
    )


__all__ = [
    "ALL_ASSET_CLASSES",
    "ALL_VOL_REGIMES",
    "DEFAULT_LOW_SAMPLE_THRESHOLD",
    "DEFAULT_MIN_OBS",
    "DEFAULT_MIN_REGIME_COVERED_SESSIONS",
    "DEFAULT_ROLLING_WINDOW",
    "EWMA_RATIO_CRISIS",
    "EWMA_RATIO_HIGH",
    "EWMA_RATIO_LOW",
    "KNOWN_VOL_REGIMES",
    "OVERFIT_SINGLE_ASSET_SHARPE_MULT",
    "PCT_CRISIS",
    "PCT_HIGH_ASSET",
    "PCT_HIGH_VIX",
    "PCT_LOW",
    "REGIME_CONCENTRATION_THRESHOLD",
    "REGIME_STABILITY_VERSION",
    "SQRT_252",
    "TRADING_DAYS_PER_YEAR",
    "VALID_ASSET_CLASS_SET",
    "VALID_VOL_REGIME_SET",
    "VIX_CRISIS_LEVEL",
    "VIX_HIGH_LEVEL",
    "VIX_LOW_LEVEL",
    "VIX_RATIO_CRISIS",
    "AssetClass",
    "AssetClassSummary",
    "AssetStabilityInput",
    "CausalRegimeClassification",
    "CrossAssetRow",
    "CrossAssetStabilityResult",
    "HeatmapCell",
    "KnownVolRegime",
    "MissingReason",
    "RegimeBasis",
    "RegimePerformanceRow",
    "StabilitySplit",
    "VolRegime",
    "VolRegimeStabilityResult",
    "classify_causal_vol_regimes",
    "evaluate_cross_asset_stability",
    "evaluate_vol_regime_stability",
]
