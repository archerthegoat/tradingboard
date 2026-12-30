"""Pure-stdlib Dev MinTRL, 4-state causal vol regime summary, and pre-OOS risk hard gate.

Strictly pure Python (stdlib + sibling `app.domain.*` only, zero I/O, zero Pydantic,
zero `pandas`/`numpy`, zero `adjclose`, `BARE_IF_LIMIT = 0`).
"""

from __future__ import annotations

import bisect
import json
import math
from collections import deque
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from app.domain import strategy_spec as sp
from app.domain import verify_core
from app.domain._sv_stats import compute_hac_sharpe
from app.domain._sv_types import (
    DEFAULT_MAX_TOLERABLE_DD_FRAC,
    DEV_MIN_TRL_ALPHA,
    DEV_MIN_TRL_SR_BENCHMARK_ANN,
    KNOWN_VOL_REGIMES,
    MIN_HAC_SESSIONS,
    REGIME_COLLAPSE_ACTIVE_CAGR_PP,
    REGIME_COLLAPSE_MIN_SESSIONS,
    REGIME_COLLAPSE_SHARPE_FLOOR,
    REQUIRED_PROMOTE_MC_ENGINES,
    REQUIRED_REGIME_STRESS_SCENARIO,
    VOL_REGIME_MIN_OBS,
    VOL_REGIME_PCT_CRISIS,
    VOL_REGIME_PCT_HIGH_ASSET,
    VOL_REGIME_PCT_HIGH_VIX,
    VOL_REGIME_PCT_LOW,
    VOL_REGIME_ROLLING_WINDOW,
    VOL_REGIME_RV_WINDOW,
    VOL_REGIME_VIX_CRISIS_LEVEL,
    VOL_REGIME_VIX_HIGH_LEVEL,
    VOL_REGIME_VIX_LOW_LEVEL,
    DevMinTrlResult,
    DevVolRegimeRow,
    DevVolRegimeSummary,
)


def compute_dev_min_trl(
    excess_returns: Sequence[float],
    *,
    sr_benchmark_ann: float = DEV_MIN_TRL_SR_BENCHMARK_ANN,
    alpha: float = DEV_MIN_TRL_ALPHA,
    use_hac: bool = True,
) -> DevMinTrlResult:
    """Closed-form pure-stdlib Bailey–López de Prado MinTRL matching `quant_math.compute_min_trl`.

    Uses `compute_hac_sharpe` (`Lo 2002` Bartlett HAC) and `verify_core.norm_ppf(1 - alpha)`:
      `M = 1 - gamma_3 * SR_d + ((gamma_4 - 1) / 4) * SR_d^2`
      `MinTRL_iid = 1 + M * (z / (SR_d - SR*_d))^2`
      `MinTRL_hac = 1 + eta * M * (z / (SR_d - SR*_d))^2`
    """
    n_obs = len(excess_returns)
    if (
        not math.isfinite(alpha)
        or alpha <= 0.0
        or alpha >= 0.5
        or not math.isfinite(sr_benchmark_ann)
    ):
        return DevMinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_iid_sessions=None,
            observed_sessions=n_obs,
            passed=False,
            alpha=alpha,
            sr_benchmark_ann=sr_benchmark_ann,
            sr_ann_raw=None,
            sr_ann_hac=None,
            eta=None,
            skewness=None,
            kurtosis=None,
            reason="invalid_parameter",
        )
    else:
        pass

    clean: list[float] = []
    for raw_v in excess_returns:
        if isinstance(raw_v, bool) or not isinstance(raw_v, (int, float)):
            return DevMinTrlResult(
                min_trl_sessions=None,
                min_trl_years=None,
                min_trl_iid_sessions=None,
                observed_sessions=n_obs,
                passed=False,
                alpha=alpha,
                sr_benchmark_ann=sr_benchmark_ann,
                sr_ann_raw=None,
                sr_ann_hac=None,
                eta=None,
                skewness=None,
                kurtosis=None,
                reason="non_finite_input",
            )
        else:
            fval = float(raw_v)
            if not math.isfinite(fval):
                return DevMinTrlResult(
                    min_trl_sessions=None,
                    min_trl_years=None,
                    min_trl_iid_sessions=None,
                    observed_sessions=n_obs,
                    passed=False,
                    alpha=alpha,
                    sr_benchmark_ann=sr_benchmark_ann,
                    sr_ann_raw=None,
                    sr_ann_hac=None,
                    eta=None,
                    skewness=None,
                    kurtosis=None,
                    reason="non_finite_input",
                )
            else:
                clean.append(fval)

    if n_obs < MIN_HAC_SESSIONS:
        return DevMinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_iid_sessions=None,
            observed_sessions=n_obs,
            passed=False,
            alpha=alpha,
            sr_benchmark_ann=sr_benchmark_ann,
            sr_ann_raw=None,
            sr_ann_hac=None,
            eta=None,
            skewness=None,
            kurtosis=None,
            reason="insufficient_obs",
        )
    else:
        pass

    hac = compute_hac_sharpe(clean)
    if (
        hac.sr_daily_raw is None
        or hac.sr_ann is None
        or hac.eta is None
        or hac.skewness is None
        or hac.kurtosis is None
        or hac.eta <= 1e-12
    ):
        return DevMinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_iid_sessions=None,
            observed_sessions=n_obs,
            passed=False,
            alpha=alpha,
            sr_benchmark_ann=sr_benchmark_ann,
            sr_ann_raw=None,
            sr_ann_hac=None,
            eta=hac.eta,
            skewness=hac.skewness,
            kurtosis=hac.kurtosis,
            reason="degenerate_variance",
        )
    else:
        pass

    sqrt_252 = math.sqrt(252.0)
    sr_d = hac.sr_daily_raw
    sr_ann_raw = sr_d * sqrt_252
    sr_star_d = sr_benchmark_ann / sqrt_252
    if sr_d <= sr_star_d + 1e-12:
        return DevMinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_iid_sessions=None,
            observed_sessions=n_obs,
            passed=False,
            alpha=alpha,
            sr_benchmark_ann=sr_benchmark_ann,
            sr_ann_raw=sr_ann_raw if math.isfinite(sr_ann_raw) else None,
            sr_ann_hac=hac.sr_ann,
            eta=hac.eta,
            skewness=hac.skewness,
            kurtosis=hac.kurtosis,
            reason="sharpe_not_above_benchmark",
        )
    else:
        pass

    moment_factor = 1.0 - hac.skewness * sr_d + ((hac.kurtosis - 1.0) / 4.0) * (sr_d * sr_d)
    if not math.isfinite(moment_factor) or moment_factor <= 1e-9:
        return DevMinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_iid_sessions=None,
            observed_sessions=n_obs,
            passed=False,
            alpha=alpha,
            sr_benchmark_ann=sr_benchmark_ann,
            sr_ann_raw=sr_ann_raw if math.isfinite(sr_ann_raw) else None,
            sr_ann_hac=hac.sr_ann,
            eta=hac.eta,
            skewness=hac.skewness,
            kurtosis=hac.kurtosis,
            reason="degenerate_moment_denom",
        )
    else:
        pass

    z_alpha = verify_core.norm_ppf(1.0 - alpha)
    ratio_sq = (z_alpha / (sr_d - sr_star_d)) ** 2
    min_iid = 1.0 + moment_factor * ratio_sq
    min_hac = 1.0 + hac.eta * moment_factor * ratio_sq
    if not (math.isfinite(min_iid) and math.isfinite(min_hac)):
        return DevMinTrlResult(
            min_trl_sessions=None,
            min_trl_years=None,
            min_trl_iid_sessions=None,
            observed_sessions=n_obs,
            passed=False,
            alpha=alpha,
            sr_benchmark_ann=sr_benchmark_ann,
            sr_ann_raw=sr_ann_raw if math.isfinite(sr_ann_raw) else None,
            sr_ann_hac=hac.sr_ann,
            eta=hac.eta,
            skewness=hac.skewness,
            kurtosis=hac.kurtosis,
            reason="degenerate_moment_denom",
        )
    else:
        pass

    selected = min_hac if use_hac else min_iid
    passed = float(n_obs) >= selected
    return DevMinTrlResult(
        min_trl_sessions=selected,
        min_trl_years=selected / 252.0,
        min_trl_iid_sessions=min_iid,
        observed_sessions=n_obs,
        passed=passed,
        alpha=alpha,
        sr_benchmark_ann=sr_benchmark_ann,
        sr_ann_raw=sr_ann_raw if math.isfinite(sr_ann_raw) else None,
        sr_ann_hac=hac.sr_ann,
        eta=hac.eta,
        skewness=hac.skewness,
        kurtosis=hac.kurtosis,
        reason=None if passed else "track_record_shorter_than_min_trl",
    )


class _PureSlidingCausalPercentile:
    """Pure-stdlib O(log W) trailing rolling midrank percentile over strictly past values."""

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
        return (float(lo) + 0.5 * float(hi - lo)) / float(n_valid)


def _pure_causal_ewma_vol(
    returns: Sequence[float],
    *,
    lam: float,
    seed_window: int,
) -> tuple[float | None, ...]:
    """Strictly causal EWMA annualized vol (%) matching `quant_math.compute_causal_ewma_vol`."""
    n_total = len(returns)
    out: list[float | None] = [None] * n_total
    one_minus_lam = 1.0 - lam
    sqrt_252 = math.sqrt(252.0)
    var_t: float | None = None
    seed_buf: list[float] = []
    for idx in range(n_total):
        raw_v = returns[idx]
        if isinstance(raw_v, bool) or not isinstance(raw_v, (int, float)):
            var_t = None
            seed_buf.clear()
            out[idx] = None
            continue
        else:
            fval = float(raw_v)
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
                out[idx] = math.sqrt(max(0.0, var_t)) * sqrt_252 * 100.0
            else:
                out[idx] = None
        else:
            var_t = lam * var_t + one_minus_lam * r_sq
            out[idx] = math.sqrt(max(0.0, var_t)) * sqrt_252 * 100.0
    return tuple(out)


def _pure_bartlett_hac_sharpe_any_n(values: Sequence[float]) -> float | None:
    """Pure-stdlib Bartlett HAC annualized Sharpe matching `regime_stability` for any `n >= 2`."""
    n_obs = len(values)
    if n_obs < 2:
        return None
    elif n_obs >= MIN_HAC_SESSIONS:
        return compute_hac_sharpe(values).sr_ann
    else:
        pass

    x_bar = math.fsum(values) / float(n_obs)
    if not math.isfinite(x_bar):
        return None
    else:
        pass
    centered = [v - x_bar for v in values]
    gamma_0 = math.fsum(c * c for c in centered) / float(n_obs)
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
        dot_k = math.sumprod(centered[k:], centered[:-k])
        rho_k = dot_k * inv_tg0
        eta_sum += (1.0 - float(k) / denom_w) * rho_k
    eta = 1.0 + 2.0 * eta_sum
    if not math.isfinite(eta) or eta <= 1e-12:
        return None
    else:
        sr_ann = math.sqrt(252.0) * x_bar / math.sqrt(gamma_0 * eta)
        return sr_ann if math.isfinite(sr_ann) else None


def evaluate_dev_vol_regime_summary(
    dates: Sequence[str],
    r_strat_dev: Sequence[float],
    r_bench_b_dev: Sequence[float],
    r_bench_a_dev: Sequence[float],
    *,
    vix_by_date: Mapping[str, float] | None = None,
    rolling_window: int = VOL_REGIME_ROLLING_WINDOW,
    min_obs: int = VOL_REGIME_MIN_OBS,
    rv_window: int = VOL_REGIME_RV_WINDOW,
) -> DevVolRegimeSummary:
    """Strictly causal (`<= t - 1`) 4-state Dev volatility regime stability & collapse summary.

    Uses `vix_hybrid` when `vix_by_date` provides at least `min_obs + 1` valid positive Dev
    readings aligned with `dates`, otherwise falls back to `asset_rv_percentile` on
    `r_bench_a_dev` (21d EWMA realized vol trailing rolling percentile).
    Flags `regime_collapse_detected = True` iff any covered regime (`>= 63` sessions) suffers
    catastrophic collapse (`active_cagr_pp < -15.0` AND `hac_sharpe < -0.50`).
    """
    n_total = len(dates)
    if (
        n_total == 0
        or len(r_strat_dev) != n_total
        or len(r_bench_b_dev) != n_total
        or len(r_bench_a_dev) != n_total
    ):
        empty_rows = {
            reg: DevVolRegimeRow(
                regime=reg,
                n_sessions=0,
                covered=False,
                active_cagr_pp=None,
                hac_sharpe=None,
                collapsed=False,
            )
            for reg in KNOWN_VOL_REGIMES
        }
        return DevVolRegimeSummary(
            regime_basis="asset_rv_percentile",
            n_sessions_total=n_total,
            unclassified_sessions=n_total,
            covered_regimes=0,
            regime_collapse_detected=False,
            worst_vol_regime_key=None,
            worst_vol_regime_active_cagr_pp=None,
            worst_vol_regime_sharpe=None,
            by_regime=empty_rows,
        )
    else:
        pass

    use_vix = False
    vix_aligned: list[float | None] = []
    if vix_by_date is not None and n_total > min_obs:
        valid_vix_count = 0
        for d_str in dates[:-1]:
            raw_v = vix_by_date.get(d_str)
            if (
                raw_v is not None
                and not isinstance(raw_v, bool)
                and isinstance(raw_v, (int, float))
                and math.isfinite(float(raw_v))
                and float(raw_v) > 0.0
            ):
                vix_aligned.append(float(raw_v))
                valid_vix_count += 1
            else:
                vix_aligned.append(None)
        if valid_vix_count >= min_obs:
            use_vix = True
        else:
            pass
    else:
        pass

    regimes: list[str] = ["unknown"] * n_total
    tracker = _PureSlidingCausalPercentile(rolling_window=rolling_window, min_obs=min_obs)
    if use_vix:
        basis: Literal["vix_hybrid", "asset_rv_percentile"] = "vix_hybrid"
        for lag_idx in range(n_total - 1):
            v_lag = vix_aligned[lag_idx]
            p_lag = tracker.push_and_rank(lag_idx, v_lag)
            if v_lag is None or p_lag is None:
                regimes[lag_idx + 1] = "unknown"
            elif p_lag >= VOL_REGIME_PCT_CRISIS or v_lag >= VOL_REGIME_VIX_CRISIS_LEVEL:
                regimes[lag_idx + 1] = "crisis"
            elif p_lag >= VOL_REGIME_PCT_HIGH_VIX or v_lag >= VOL_REGIME_VIX_HIGH_LEVEL:
                regimes[lag_idx + 1] = "high_vol"
            elif p_lag < VOL_REGIME_PCT_LOW and v_lag < VOL_REGIME_VIX_LOW_LEVEL:
                regimes[lag_idx + 1] = "low_vol"
            else:
                regimes[lag_idx + 1] = "normal_vol"
    else:
        basis = "asset_rv_percentile"
        lam_rv = 1.0 - 2.0 / float(rv_window + 1)
        ewma_vol = _pure_causal_ewma_vol(r_bench_a_dev, lam=lam_rv, seed_window=rv_window)
        for lag_idx in range(n_total - 1):
            vol_lag = ewma_vol[lag_idx]
            p_lag = tracker.push_and_rank(lag_idx, vol_lag)
            if vol_lag is None or p_lag is None:
                regimes[lag_idx + 1] = "unknown"
            elif p_lag >= VOL_REGIME_PCT_CRISIS:
                regimes[lag_idx + 1] = "crisis"
            elif p_lag >= VOL_REGIME_PCT_HIGH_ASSET:
                regimes[lag_idx + 1] = "high_vol"
            elif p_lag < VOL_REGIME_PCT_LOW:
                regimes[lag_idx + 1] = "low_vol"
            else:
                regimes[lag_idx + 1] = "normal_vol"

    unclassified = sum(1 for r in regimes if r == "unknown")
    by_regime: dict[str, DevVolRegimeRow] = {}
    covered_count = 0
    collapse_detected = False
    worst_key: str | None = None
    worst_active: float | None = None
    worst_sharpe: float | None = None

    for reg in KNOWN_VOL_REGIMES:
        idxs = [i for i, lbl in enumerate(regimes) if lbl == reg]
        n_reg = len(idxs)
        covered = n_reg >= REGIME_COLLAPSE_MIN_SESSIONS
        if n_reg == 0:
            by_regime[reg] = DevVolRegimeRow(
                regime=reg,
                n_sessions=0,
                covered=False,
                active_cagr_pp=None,
                hac_sharpe=None,
                collapsed=False,
            )
            continue
        else:
            pass

        d_reg = [r_strat_dev[i] - r_bench_b_dev[i] for i in idxs]
        active_pp = (math.fsum(d_reg) / float(n_reg)) * 252.0 * 100.0
        active_pp_out = active_pp if math.isfinite(active_pp) else None
        hac_sr = _pure_bartlett_hac_sharpe_any_n(d_reg)
        collapsed = bool(
            covered
            and active_pp_out is not None
            and active_pp_out < REGIME_COLLAPSE_ACTIVE_CAGR_PP
            and hac_sr is not None
            and hac_sr < REGIME_COLLAPSE_SHARPE_FLOOR
        )
        by_regime[reg] = DevVolRegimeRow(
            regime=reg,
            n_sessions=n_reg,
            covered=covered,
            active_cagr_pp=active_pp_out,
            hac_sharpe=hac_sr,
            collapsed=collapsed,
        )
        if covered:
            covered_count += 1
            if collapsed:
                collapse_detected = True
            else:
                pass
            if active_pp_out is not None and (worst_active is None or active_pp_out < worst_active):
                worst_key = reg
                worst_active = active_pp_out
                worst_sharpe = hac_sr
            else:
                pass
        else:
            pass

    return DevVolRegimeSummary(
        regime_basis=basis,
        n_sessions_total=n_total,
        unclassified_sessions=unclassified,
        covered_regimes=covered_count,
        regime_collapse_detected=collapse_detected,
        worst_vol_regime_key=worst_key,
        worst_vol_regime_active_cagr_pp=worst_active,
        worst_vol_regime_sharpe=worst_sharpe,
        by_regime=by_regime,
    )


def _extract_mc_run_mdd_p95_pct(
    run: Mapping[str, Any],
    report_obj: Mapping[str, Any] | None,
) -> float | None:
    """Extract finite P95 MaxDD in percent `[0.0, 100.0]` from a simulation run + parsed report."""
    raw_val: Any = None
    if report_obj is not None:
        mdd_block = report_obj.get("max_drawdown_pct")
        if isinstance(mdd_block, Mapping):
            raw_val = mdd_block.get("p95")
        else:
            raw_val = report_obj.get("mdd_p95_pct")
    else:
        raw_val = run.get("mdd_p95_pct")
    if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
        return None
    else:
        fval = float(raw_val)
        if not math.isfinite(fval) or fval < 0.0 or fval > 100.0:
            return None
        else:
            return fval


def _classify_required_mc_slot(
    engine: str,
    scenario_id: str,
    report_engine: str | None,
) -> str | None:
    """Map a `simulation_runs` record to one of the 3 mandatory Dev MC slots (or None)."""
    if engine == "block_bootstrap" and report_engine in (
        None,
        "block_bootstrap",
        "stationary_block_bootstrap",
    ):
        return "block_bootstrap"
    elif (
        engine == "timing_jitter"
        and scenario_id != "joint_param_perturbation"
        and report_engine in (None, "timing_jitter", "timing_friction_jitter")
    ):
        return "timing_jitter"
    elif (
        engine == "regime_stress"
        and scenario_id == REQUIRED_REGIME_STRESS_SCENARIO
        and report_engine in (None, "regime_stress", "regime_markov_stress")
    ):
        return "regime_stress"
    else:
        return None


def evaluate_dev_risk_hard_gate(
    report_dict: Mapping[str, Any] | None,
    dev_sim_runs: Sequence[Mapping[str, Any]],
    *,
    max_tolerable_dd_frac: float = DEFAULT_MAX_TOLERABLE_DD_FRAC,
    expected_spec_hash: str | None = None,
    accepted_data_fingerprints: Sequence[str] | None = None,
    require_mc: bool = True,
) -> tuple[bool, str | None, str | None, dict[str, Any]]:
    """Pure-domain pre-OOS Dev risk hard gate (`strategy-proto-v1.2`, zero I/O).

    Evaluates 4 sequential hard checks BEFORE `promote-check` may unseal OOS (so blocked
    strategies return HTTP 409 / CLI exit 12 and consume ZERO OOS peeks):
      1. `dev_min_trl_failed`: `min_trl_passed` must be `True`.
      2. `dev_regime_collapse`: causal 4-state Dev volatility regime must not suffer collapse.
      3. `dev_mc_incomplete`: persisted `dev_only` valid `simulation_runs` matching the spec and
         accepted Dev data fingerprint(s) must cover all 3 required engines: `block_bootstrap`,
         `timing_jitter` (excluding `joint_param`), and `regime_stress(crisis_2x_overweight)`,
         each with `n_paths >= 1000` and `horizon_sessions >= 252`.
      4. `dev_worst_dd_exceeded`: both Dev historical `mdd_strat_dev_stage_b_frac` and every
         required Dev MC run's P95 MaxDD (`mdd_p95_pct / 100.0`) must be `<= max_tolerable_dd_frac`.
    """
    min_mc_horizon = 252
    min_mc_paths = 1000

    def _positive_int(raw: Any) -> int | None:
        if isinstance(raw, bool):
            return None
        elif isinstance(raw, int):
            return raw if raw > 0 else None
        else:
            return None

    if (
        isinstance(max_tolerable_dd_frac, bool)
        or not isinstance(max_tolerable_dd_frac, (int, float))
        or not math.isfinite(float(max_tolerable_dd_frac))
        or float(max_tolerable_dd_frac) <= sp.MIN_TOLERABLE_DD_FRAC
        or float(max_tolerable_dd_frac) > sp.MAX_TOLERABLE_DD_FRAC
    ):
        raise ValueError(
            f"max_tolerable_dd_frac must lie in "
            f"({sp.MIN_TOLERABLE_DD_FRAC}, {sp.MAX_TOLERABLE_DD_FRAC}], "
            f"got {max_tolerable_dd_frac!r}"
        )
    else:
        eff_max_dd = float(max_tolerable_dd_frac)

    rep_map: Mapping[str, Any] = report_dict if isinstance(report_dict, Mapping) else {}
    min_trl_passed = rep_map.get("min_trl_passed")
    min_trl_sessions = rep_map.get("min_trl_sessions")
    n_sessions_dev = rep_map.get("n_sessions_dev")
    regime_collapse_flag = rep_map.get("regime_collapse_detected")
    worst_vol_regime_key = rep_map.get("worst_vol_regime_key")
    worst_vol_active_pp = rep_map.get("worst_vol_regime_active_cagr_pp")
    vol_summary = rep_map.get("dev_vol_regime_summary")

    details: dict[str, Any] = {
        "max_tolerable_dd_frac": eff_max_dd,
        "max_tolerable_dd_pct": round(eff_max_dd * 100.0, 4),
        "min_trl_sessions": min_trl_sessions,
        "min_trl_passed": min_trl_passed,
        "regime_collapse_detected": regime_collapse_flag,
        "worst_vol_regime_key": worst_vol_regime_key,
        "worst_vol_regime_active_cagr_pp": worst_vol_active_pp,
        "required_mc_engines": list(REQUIRED_PROMOTE_MC_ENGINES),
        "required_regime_stress_scenario": REQUIRED_REGIME_STRESS_SCENARIO,
        "matched_mc_runs": {},
        "missing_mc_runs": [],
        "rejected_low_fidelity_mc_runs": [],
        "min_required_mc_paths": min_mc_paths,
        "min_required_mc_horizon_sessions": min_mc_horizon,
        "dev_hist_mdd_frac": None,
        "dev_hist_mdd_pct": None,
        "worst_mc_engine": None,
        "worst_mc_scenario_id": None,
        "worst_mc_mdd_p95_pct": None,
        "worst_mc_mdd_p95_frac": None,
    }

    # 1. MinTRL check (fail-closed if False or missing)
    if min_trl_passed is not True:
        if (
            isinstance(min_trl_sessions, (int, float))
            and not isinstance(min_trl_sessions, bool)
            and math.isfinite(float(min_trl_sessions))
            and isinstance(n_sessions_dev, int)
            and not isinstance(n_sessions_dev, bool)
        ):
            reason = (
                f"Dev 有效样本期未达 MinTRL 门槛（观测 {n_sessions_dev} 日 < 所需 "
                f"{float(min_trl_sessions):.1f} 日，95% 置信度不足）"
            )
        else:
            reason = (
                "Dev MinTRL 有效观测期未达标或缺少 MinTRL 评估记录"
                "（无法证明夏普比率在 95% 置信度下显著大于零）"
            )
        return False, "dev_min_trl_failed", reason, details
    else:
        pass

    # 2. Causal 4-state volatility regime collapse check
    summary_collapsed = False
    if isinstance(vol_summary, Mapping):
        if vol_summary.get("regime_collapse_detected") is True:
            summary_collapsed = True
        else:
            by_reg = vol_summary.get("by_regime")
            if isinstance(by_reg, Mapping):
                for reg_row in by_reg.values():
                    if not isinstance(reg_row, Mapping):
                        continue
                    else:
                        pass
                    if reg_row.get("collapsed") is True:
                        summary_collapsed = True
                        break
                    else:
                        pass
                    rn = reg_row.get("n_sessions")
                    ra = reg_row.get("active_cagr_pp")
                    rs = reg_row.get("hac_sharpe")
                    if (
                        isinstance(rn, int)
                        and not isinstance(rn, bool)
                        and rn >= REGIME_COLLAPSE_MIN_SESSIONS
                        and isinstance(ra, (int, float))
                        and not isinstance(ra, bool)
                        and math.isfinite(float(ra))
                        and float(ra) < REGIME_COLLAPSE_ACTIVE_CAGR_PP
                        and isinstance(rs, (int, float))
                        and not isinstance(rs, bool)
                        and math.isfinite(float(rs))
                        and float(rs) < REGIME_COLLAPSE_SHARPE_FLOOR
                    ):
                        summary_collapsed = True
                        break
                    else:
                        pass
            else:
                pass
    else:
        pass

    corrupt_collapse_flag = regime_collapse_flag is not None and not isinstance(
        regime_collapse_flag, bool
    )
    if regime_collapse_flag is True or summary_collapsed or corrupt_collapse_flag:
        if (
            isinstance(worst_vol_regime_key, str)
            and worst_vol_regime_key
            and isinstance(worst_vol_active_pp, (int, float))
            and not isinstance(worst_vol_active_pp, bool)
            and math.isfinite(float(worst_vol_active_pp))
        ):
            reg_reason = (
                f"Dev 因果四态波动分层检测到单一状态塌陷（最差状态 {worst_vol_regime_key}，"
                f"年化超额 {float(worst_vol_active_pp):.2f} pp，低于塌陷底线 "
                f"{REGIME_COLLAPSE_ACTIVE_CAGR_PP:.1f} pp 且 HAC 夏普 < "
                f"{REGIME_COLLAPSE_SHARPE_FLOOR:.2f}）"
            )
        else:
            reg_reason = "Dev 因果四态波动分层检测到单一状态塌陷，禁止进入 OOS 晋升检查"
        return False, "dev_regime_collapse", reg_reason, details
    else:
        pass

    # 3. Required Dev-only Monte Carlo coverage check
    accepted_fps: frozenset[str] | None = (
        frozenset(str(fp) for fp in accepted_data_fingerprints if isinstance(fp, str) and fp)
        if accepted_data_fingerprints is not None
        else None
    )

    candidates_by_slot: dict[str, list[tuple[tuple[str, int, int], dict[str, Any]]]] = {
        slot: [] for slot in REQUIRED_PROMOTE_MC_ENGINES
    }
    for idx, raw_run in enumerate(dev_sim_runs):
        if not isinstance(raw_run, Mapping):
            continue
        else:
            pass
        run_split = raw_run.get("split")
        if run_split != "dev_only":
            continue
        else:
            pass
        if expected_spec_hash is not None:
            if str(raw_run.get("spec_hash") or "") != expected_spec_hash:
                continue
            else:
                pass
        else:
            pass
        run_fp = str(raw_run.get("data_fingerprint") or "")
        if accepted_fps is not None and run_fp not in accepted_fps:
            continue
        else:
            pass

        report_obj: Mapping[str, Any] | None = None
        if isinstance(raw_run.get("report"), Mapping):
            report_obj = raw_run["report"]
        elif isinstance(raw_run.get("report_json"), str):
            try:
                decoded = json.loads(raw_run["report_json"])
            except (TypeError, ValueError):
                continue
            if isinstance(decoded, Mapping):
                report_obj = decoded
            else:
                continue
        else:
            pass

        if report_obj is not None:
            if report_obj.get("valid") is not True:
                continue
            else:
                pass
            rep_split = report_obj.get("split")
            if rep_split is not None and rep_split != "dev_only":
                continue
            else:
                pass
            rep_engine_raw = report_obj.get("engine")
            rep_engine = str(rep_engine_raw) if isinstance(rep_engine_raw, str) else None
        else:
            if raw_run.get("valid") is not True:
                continue
            else:
                pass
            rep_engine = None

        run_engine = str(raw_run.get("engine") or "")
        run_scenario = str(raw_run.get("scenario_id") or "")
        slot = _classify_required_mc_slot(run_engine, run_scenario, rep_engine)
        if slot is None:
            continue
        else:
            pass

        p95_pct = _extract_mc_run_mdd_p95_pct(raw_run, report_obj)
        if p95_pct is None:
            continue
        else:
            pass

        run_n_paths = _positive_int(raw_run.get("n_paths"))
        if run_n_paths is None and report_obj is not None:
            run_n_paths = _positive_int(report_obj.get("n_paths"))
        else:
            pass
        run_horizon = _positive_int(raw_run.get("horizon_sessions"))
        if run_horizon is None and report_obj is not None:
            run_horizon = _positive_int(report_obj.get("horizon_sessions"))
        else:
            pass
        if (
            run_n_paths is None
            or run_n_paths < min_mc_paths
            or run_horizon is None
            or run_horizon < min_mc_horizon
        ):
            details["rejected_low_fidelity_mc_runs"].append(
                {
                    "engine": run_engine,
                    "scenario_id": run_scenario,
                    "n_paths": run_n_paths,
                    "horizon_sessions": run_horizon,
                    "reason": (
                        f"requires n_paths >= {min_mc_paths} "
                        f"and horizon_sessions >= {min_mc_horizon}"
                    ),
                }
            )
            continue
        else:
            pass

        raw_id = raw_run.get("id")
        run_id = int(raw_id) if isinstance(raw_id, int) and not isinstance(raw_id, bool) else 0
        created_at = str(raw_run.get("created_at") or "")
        sort_key = (created_at, run_id, -idx)
        candidates_by_slot[slot].append(
            (
                sort_key,
                {
                    "id": run_id if run_id > 0 else None,
                    "engine": run_engine,
                    "scenario_id": run_scenario,
                    "n_paths": run_n_paths,
                    "horizon_sessions": run_horizon,
                    "mdd_p95_pct": p95_pct,
                    "mdd_p95_frac": p95_pct / 100.0,
                    "data_fingerprint": run_fp or None,
                    "created_at": created_at or None,
                },
            )
        )

    matched: dict[str, dict[str, Any]] = {}
    missing_labels: list[str] = []
    for slot in REQUIRED_PROMOTE_MC_ENGINES:
        cands = candidates_by_slot[slot]
        if not cands:
            if slot == "regime_stress":
                missing_labels.append(f"regime_stress({REQUIRED_REGIME_STRESS_SCENARIO})")
            else:
                missing_labels.append(slot)
        else:
            cands.sort(key=lambda item: item[0], reverse=True)
            matched[slot] = cands[0][1]

    details["matched_mc_runs"] = matched
    details["missing_mc_runs"] = missing_labels
    if require_mc and missing_labels:
        mc_reason = (
            f"缺少必需的 Dev 蒙特卡洛压力测试记录：{', '.join(missing_labels)}"
            "（需在 Dev 区间完成全部 3 项有效模拟后方可进入 OOS 晋升检查）"
        )
        return False, "dev_mc_incomplete", mc_reason, details
    else:
        pass

    # 4. Worst-case MaxDD hard ceiling across Dev historical Stage-B + all 3 required Dev MC runs
    worst_slot: str | None = None
    worst_run: dict[str, Any] | None = None
    breaches: list[str] = []

    raw_hist_mdd = rep_map.get("mdd_strat_dev_stage_b_frac")
    if (
        isinstance(raw_hist_mdd, (int, float))
        and not isinstance(raw_hist_mdd, bool)
        and math.isfinite(float(raw_hist_mdd))
        and float(raw_hist_mdd) >= 0.0
    ):
        hist_mdd_frac = float(raw_hist_mdd)
        hist_mdd_pct = round(hist_mdd_frac * 100.0, 4)
        details["dev_hist_mdd_frac"] = hist_mdd_frac
        details["dev_hist_mdd_pct"] = hist_mdd_pct
        if hist_mdd_frac > eff_max_dd + 1e-11:
            breaches.append(f"Dev 历史 Stage-B MaxDD={hist_mdd_pct:.2f}%")
        else:
            pass
    else:
        pass

    for slot in REQUIRED_PROMOTE_MC_ENGINES:
        if slot not in matched:
            continue
        else:
            run_info = matched[slot]
        p95_frac = float(run_info["mdd_p95_frac"])
        p95_pct = float(run_info["mdd_p95_pct"])
        if worst_run is None or p95_frac > float(worst_run["mdd_p95_frac"]):
            worst_slot = slot
            worst_run = run_info
        else:
            pass
        if p95_frac > eff_max_dd + 1e-11:
            scen = str(run_info["scenario_id"])
            label = f"{slot}({scen})" if scen else slot
            breaches.append(f"{label} P95 MaxDD={p95_pct:.2f}%")
        else:
            pass

    if worst_run is not None:
        details["worst_mc_engine"] = worst_slot
        details["worst_mc_scenario_id"] = worst_run["scenario_id"]
        details["worst_mc_mdd_p95_pct"] = worst_run["mdd_p95_pct"]
        details["worst_mc_mdd_p95_frac"] = worst_run["mdd_p95_frac"]
    else:
        pass

    if breaches:
        dd_reason = (
            f"Dev 最坏情景 P95 最大回撤超限：{'; '.join(breaches)}，"
            f"超过策略可承受回撤底线 {eff_max_dd * 100.0:.2f}%"
        )
        return False, "dev_worst_dd_exceeded", dd_reason, details
    else:
        return True, None, None, details
