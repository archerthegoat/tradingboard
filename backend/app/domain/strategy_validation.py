"""Pure-Python Strategy Verification Protocol v1.2 (`strategy-proto-v1.2`, v5-d2).

Strictly pure Python (standard library + sibling `app.domain.*` only, zero I/O, zero Pydantic,
zero `pandas`/`numpy`, zero `adjclose`, `BARE_IF_LIMIT = 0`).

Implements all locked protocol invariants in `docs/modules/strategies.md` §3.4 + v1.1 G1–G5 +
v1.2 Dev risk math & worst-case drawdown pre-OOS hard promote gate:
- Server-side `derive_strategy_hypothesis_family` & multi-series Dev fingerprint
- Warm-started windowed Benchmark B (`w_bar_i` + uniform `selection_tilt_attribution`), multi-asset
  Benchmark A (`w_bar_i / e_bar`), and OOS Dev-`w_bar` sensitivity diagnostic
- Exact `math.sumprod` Stage A null kernel (`<= 1e-12` parity with `total_return.advance_session`
  on both `next_open` and `next_close` with dividends + US3M)
- Three matched nulls under unifying invariant N0 (Circular Time-Shift, discrete-ladder
  Spell-Shuffle, and `dip_buy` Stars-and-Bars Deployment Relocation) with Besag–Clifford `k=10`
  early stopping, SHA-256 sub-seeds, and intersection-union `p_family = max(p_applicable)`
- Lo(2002)-style Newey–West / Bartlett HAC Sharpe (`sr_hac`, plus gap-safe segmented HAC for LOCO),
  HAC-inflated Mertens SE, strategy-local `T_eff` DSR (diagnostic only; `verify_core` untouched),
  and doubled prefix-sum Politis–Romano stationary block bootstrap 95% CI
- Schmitt `delta = 0.05` activity gate (`N == 1`) + multi-asset rotation L1 dispersion & material
  rebalance activity (`N >= 2`, G5), causal forward embargo decoupled from warmup (G1), 3-fold
  Purged WF with bear Pareto dominance for `drawdown` (G2), gap-safe 4-window LOCO with crisis-
  insurance discipline (G4), common-window distribution-level `±20%` parameter plateau (G3),
  6-window Stage B Crisis Anatomy (with 10% ZigZag `n_bear_episodes`), causal Dev MinTRL +
  4-state volatility regime collapse guard + worst-case P95 MaxDD pre-OOS hard gate (v1.2), and
  Fresh-Tail OOS non-contradiction verdict (`evidence_grade = "dev_significant_oos_consistent"`)
"""

from __future__ import annotations

import bisect
import hashlib
import json
import math
import random
import re
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Literal

from app.domain import calendar as cal
from app.domain import events as ev
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import total_return as tr
from app.domain import verify_core

# Locked protocol constants (`STRATEGY_PROTOCOL_VERSION = "strategy-proto-v1.2"`).
DEFAULT_MAX_TOLERABLE_DD_FRAC = sp.DEFAULT_MAX_TOLERABLE_DD_FRAC
REQUIRED_PROMOTE_MC_ENGINES: tuple[str, ...] = (
    "block_bootstrap",
    "timing_jitter",
    "regime_stress",
)
REQUIRED_REGIME_STRESS_SCENARIO = "crisis_2x_overweight"
DEV_MIN_TRL_ALPHA = 0.05
DEV_MIN_TRL_SR_BENCHMARK_ANN = 0.0
REGIME_COLLAPSE_MIN_SESSIONS = 63
REGIME_COLLAPSE_ACTIVE_CAGR_PP = -15.0
REGIME_COLLAPSE_SHARPE_FLOOR = -0.50
VOL_REGIME_ROLLING_WINDOW = 1260
VOL_REGIME_MIN_OBS = 252
VOL_REGIME_RV_WINDOW = 21
VOL_REGIME_VIX_CRISIS_LEVEL = 30.0
VOL_REGIME_VIX_HIGH_LEVEL = 22.0
VOL_REGIME_VIX_LOW_LEVEL = 15.0
VOL_REGIME_PCT_CRISIS = 0.90
VOL_REGIME_PCT_HIGH_VIX = 0.70
VOL_REGIME_PCT_HIGH_ASSET = 0.75
VOL_REGIME_PCT_LOW = 0.25
KNOWN_VOL_REGIMES: tuple[str, ...] = ("low_vol", "normal_vol", "high_vol", "crisis")
MAX_CAGR_GIVEUP_PP = 1.0
BOOTSTRAP_MEAN_BLOCK = 40
BOOTSTRAP_RESAMPLES = 2_000
NULL_MAX_DRAWS = 5_000
BESAG_CLIFFORD_STOP_K = 10
MIN_CIRCULAR_SHIFT_GAP = 252
SCHMITT_DELTA = 0.05
DIP_BUY_DEPLOY_EPS = 0.025
MIN_DEV_ROUND_TRIPS = 10
MIN_DIP_BUY_EPISODES = 10
MIN_OOS_SWITCHES = 4
MIN_OOS_SESSIONS = 504
MIN_HAC_SESSIONS = 252
DEV_EXPOSURE_MIN = 0.10
DEV_EXPOSURE_MAX = 0.95
DEV_EXPOSURE_MAX_MULTI_ASSET = 1.00
MIN_MULTI_ASSET_L1_DISPERSION = 0.15
MATERIAL_REBALANCE_L1_THRESHOLD = 0.10
MIN_DEV_MATERIAL_REBALANCES = 10
MIN_OOS_MATERIAL_REBALANCES = 4
PLATEAU_MEDIAN_RETENTION_MIN = 0.60
PLATEAU_VARIANT_RETENTION_FLOOR = 0.40
PLATEAU_PASS_FRACTION_MIN = 0.75
PLATEAU_WORST_RETENTION_FLOOR = -0.10
PLATEAU_SMALL_N_MIN_RETENTION = 0.50
LOCO_DRAWDOWN_MAX_CAGR_GIVEUP_PP = 1.50
LOCO_DRAWDOWN_ULCER_RATIO_CAP = 1.05
LOCO_DRAWDOWN_MIN_CRISES_REDUCED = 2
BREAKEVEN_MIN_MULTIPLIER = 2.0
DEV_P_VALUE_THRESHOLD = verify_core.FDR_ALPHA
OOS_SHARPE_Z_FLOOR = -1.645
OOS_NET_ACTIVE_FLOOR = -0.005  # -0.5% annualized Stage B net active return
OOS_MDD_RATIO_CAP = 1.25
OOS_TURNOVER_RATIO_CAP = 1.50
OOS_DRAWDOWN_BENCH_A_MIN_DD = 0.10
WHIPSAW_MAX_ROUND_TRIP_SESSIONS = 21
ZIGZAG_BEAR_THRESHOLD = 0.10
DSR_MIN_FAMILY_ROWS_FOR_EMP_VAR = 10

EVIDENCE_GRADE_CONSISTENT: Literal["dev_significant_oos_consistent"] = (
    "dev_significant_oos_consistent"
)

# Strategy-local 6-window Crisis Anatomy calendar (`verify_core.CRISIS_WINDOWS` stays 4 windows).
STRATEGY_CRISIS_ANATOMY_WINDOWS: tuple[tuple[str, str, str], ...] = (
    ("DOTCOM_2000", "2000-03-24", "2002-10-09"),
    ("GFC_2008", "2007-10-09", "2009-03-09"),
    ("EURO_DEBT_2011", "2011-04-29", "2011-10-03"),
    ("QT_2018Q4", "2018-09-20", "2018-12-24"),
    ("COVID_2020", "2020-02-19", "2020-04-30"),
    ("RATE_SHOCK_2022", "2022-01-03", "2022-10-12"),
)

NullStatus = Literal["evaluated", "not_applicable", "insufficient_dev", "degenerate_observed"]


@dataclass(frozen=True)
class HacSharpeResult:
    """Lo(2002)-style Newey–West / Bartlett HAC annualized Sharpe + higher moments."""

    sr_ann: float | None
    sr_daily_hac: float | None
    sr_daily_raw: float | None
    mean_daily: float | None
    gamma_0: float | None
    eta: float | None
    lag_l: int
    n_obs: int
    skewness: float | None
    kurtosis: float | None
    missing_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sr_ann": self.sr_ann,
            "sr_daily_hac": self.sr_daily_hac,
            "sr_daily_raw": self.sr_daily_raw,
            "mean_daily": self.mean_daily,
            "gamma_0": self.gamma_0,
            "eta": self.eta,
            "lag_l": self.lag_l,
            "n_obs": self.n_obs,
            "skewness": self.skewness,
            "kurtosis": self.kurtosis,
            "missing_reason": self.missing_reason,
        }


@dataclass(frozen=True)
class StrategyDsrResult:
    """Diagnostic strategy-local Deflated Sharpe Ratio using `T_eff = T / eta`."""

    dsr: float | None
    sr_d: float | None
    sr_star: float | None
    eta: float | None
    t_eff: float | None
    skewness: float | None
    kurtosis: float | None
    n_trials_lineage: int
    used_empirical_var: bool
    valid: bool
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "dsr": self.dsr,
            "sr_d": self.sr_d,
            "sr_star": self.sr_star,
            "eta": self.eta,
            "t_eff": self.t_eff,
            "skewness": self.skewness,
            "kurtosis": self.kurtosis,
            "n_trials_lineage": self.n_trials_lineage,
            "used_empirical_var": self.used_empirical_var,
            "valid": self.valid,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class PolitisRomanoCiResult:
    """Deterministic Politis–Romano stationary block bootstrap 95% CI on Stage B active return."""

    mean_ann_pp: float
    ci_low_pp: float
    ci_high_pp: float
    mean_block_length: int
    n_boot: int
    n_obs: int
    excludes_zero: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "mean_ann_pp": self.mean_ann_pp,
            "ci_low_pp": self.ci_low_pp,
            "ci_high_pp": self.ci_high_pp,
            "mean_block_length": self.mean_block_length,
            "n_boot": self.n_boot,
            "n_obs": self.n_obs,
            "excludes_zero": self.excludes_zero,
        }


@dataclass(frozen=True)
class SchmittActivityResult:
    """Schmitt-band (`delta = 0.05`) exposure + multi-asset weight-vector activity metrics."""

    e_bar: float
    low_band: float
    high_band: float
    switches: int
    round_trips: int
    n_dip_episodes: int | None
    passed: bool
    block_code: str | None = None
    n_assets: int = 1
    mean_l1_dispersion: float | None = None
    material_rebalances: int | None = None
    activity_mode: Literal["scalar_schmitt", "multi_asset_rotation"] = "scalar_schmitt"

    def to_dict(self) -> dict[str, Any]:
        return {
            "e_bar": self.e_bar,
            "low_band": self.low_band,
            "high_band": self.high_band,
            "switches": self.switches,
            "round_trips": self.round_trips,
            "n_dip_episodes": self.n_dip_episodes,
            "passed": self.passed,
            "block_code": self.block_code,
            "n_assets": self.n_assets,
            "mean_l1_dispersion": self.mean_l1_dispersion,
            "material_rebalances": self.material_rebalances,
            "activity_mode": self.activity_mode,
        }


@dataclass(frozen=True)
class WindowBenchmarkMetrics:
    """Warm-started Stage A & Stage B returns and summaries for Benchmark B, A, and uniform tilt."""

    start_date: str
    end_date: str
    n_sessions: int
    w_bar: Mapping[str, float]
    e_bar: float
    r_a_bench_b: tuple[float, ...]
    r_b_bench_b: tuple[float, ...]
    unit_cost_bench_b: tuple[float, ...]
    r_a_bench_a: tuple[float, ...]
    r_b_bench_a: tuple[float, ...]
    cagr_b_stage_a_pct: float | None
    cagr_b_stage_b_pct: float | None
    ulcer_b_stage_a_pct: float | None
    ulcer_b_stage_b_pct: float | None
    mdd_b_stage_b_frac: float
    mdd_a_stage_b_frac: float
    selection_tilt_ann_stage_b_pp: float | None
    cagr_a_stage_b_pct: float | None = None
    ulcer_a_stage_b_pct: float | None = None

    def summary_dict(self) -> dict[str, Any]:
        return {
            "start_date": self.start_date,
            "end_date": self.end_date,
            "n_sessions": self.n_sessions,
            "w_bar": dict(self.w_bar),
            "e_bar": self.e_bar,
            "cagr_a_stage_b_pct": self.cagr_a_stage_b_pct,
            "ulcer_a_stage_b_pct": self.ulcer_a_stage_b_pct,
            "cagr_b_stage_a_pct": self.cagr_b_stage_a_pct,
            "cagr_b_stage_b_pct": self.cagr_b_stage_b_pct,
            "ulcer_b_stage_a_pct": self.ulcer_b_stage_a_pct,
            "ulcer_b_stage_b_pct": self.ulcer_b_stage_b_pct,
            "mdd_b_stage_b_frac": self.mdd_b_stage_b_frac,
            "mdd_a_stage_b_frac": self.mdd_a_stage_b_frac,
            "selection_tilt_ann_stage_b_pp": self.selection_tilt_ann_stage_b_pp,
        }


@dataclass(frozen=True)
class NullTestResult:
    """Result of one matched Stage A permutation null under Besag–Clifford stopping."""

    null_id: Literal["circular_shift", "spell_shuffle", "deployment_relocation"]
    applicable: bool
    status: NullStatus
    p_value: float | None
    stat_obs: float | None
    exceedances: int
    n_draws: int
    b_max: int
    early_stopped: bool
    sub_seed: str | None
    note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "null_id": self.null_id,
            "applicable": self.applicable,
            "status": self.status,
            "p_value": self.p_value,
            "stat_obs": self.stat_obs,
            "exceedances": self.exceedances,
            "n_draws": self.n_draws,
            "b_max": self.b_max,
            "early_stopped": self.early_stopped,
            "sub_seed": self.sub_seed,
            "note": self.note,
        }


@dataclass(frozen=True)
class WalkForwardFoldResult:
    """Single purged fold in the 3-fold chronological stability split."""

    fold_index: int
    start_date: str | None
    end_date: str | None
    n_sessions: int
    e_bar: float | None
    stat_stage_a: float | None
    delta_ulcer_stage_b_pct: float | None
    status: verify_core.FoldStatus
    fold_note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "fold_index": self.fold_index,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "n_sessions": self.n_sessions,
            "e_bar": self.e_bar,
            "stat_stage_a": self.stat_stage_a,
            "delta_ulcer_stage_b_pct": self.delta_ulcer_stage_b_pct,
            "status": self.status,
            "fold_note": self.fold_note,
        }


@dataclass(frozen=True)
class StrategyWalkForwardResult:
    """3-fold purged chronological stability check (`>= 2/3` folds pass; `na` never passes)."""

    folds: tuple[WalkForwardFoldResult, ...]
    passed_folds: int
    embargo_sessions: int
    cross_boundary_holding: bool | None
    passed: bool
    note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "folds": [f.to_dict() for f in self.folds],
            "passed_folds": self.passed_folds,
            "embargo_sessions": self.embargo_sessions,
            "cross_boundary_holding": self.cross_boundary_holding,
            "passed": self.passed,
            "note": self.note,
        }


@dataclass(frozen=True)
class LocoCrisisResult:
    """Single crisis leave-one-out check over `verify_core.CRISIS_WINDOWS`."""

    crisis_key: str
    start_date: str
    end_date: str
    covered: bool
    removed_sessions: int
    remaining_sessions: int
    stat_remaining: float | None
    status: verify_core.CrisisStatus
    cagr_giveup_rem_pp: float | None = None
    ulcer_ratio_rem: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "crisis_key": self.crisis_key,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "covered": self.covered,
            "removed_sessions": self.removed_sessions,
            "remaining_sessions": self.remaining_sessions,
            "stat_remaining": self.stat_remaining,
            "status": self.status,
            "cagr_giveup_rem_pp": self.cagr_giveup_rem_pp,
            "ulcer_ratio_rem": self.ulcer_ratio_rem,
        }


@dataclass(frozen=True)
class StrategyLocoResult:
    """4-window Leave-One-Crisis-Out summary."""

    crises: tuple[LocoCrisisResult, ...]
    covered_crises: int
    passed: bool
    reason: str | None = None
    crises_with_mdd_reduction: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "crises": [c.to_dict() for c in self.crises],
            "covered_crises": self.covered_crises,
            "passed": self.passed,
            "reason": self.reason,
            "crises_with_mdd_reduction": self.crises_with_mdd_reduction,
        }


@dataclass(frozen=True)
class PlateauVariantResult:
    """One `±20%` perturbed parameter point-metric evaluation."""

    param_path: str
    direction: Literal["minus_20", "plus_20"]
    base_value: int | float
    perturbed_value: int | float
    stat_stage_a: float | None
    retention_ratio: float | None
    passed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "param_path": self.param_path,
            "direction": self.direction,
            "base_value": self.base_value,
            "perturbed_value": self.perturbed_value,
            "stat_stage_a": self.stat_stage_a,
            "retention_ratio": self.retention_ratio,
            "passed": self.passed,
        }


@dataclass(frozen=True)
class StrategyPlateauResult:
    """`±20%` numeric parameter plateau stability result (no nested nulls)."""

    status: verify_core.PlateauStatus
    base_stat: float | None
    min_retention_ratio: float | None
    variants: tuple[PlateauVariantResult, ...]
    reason: str | None = None
    median_retention: float | None = None
    pass_fraction_40: float | None = None
    worst_retention: float | None = None
    common_start_date: str | None = None

    @property
    def passed(self) -> bool:
        return self.status in {"pass", "not_applicable"}

    @property
    def min_retention(self) -> float | None:
        return self.min_retention_ratio

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "passed": self.passed,
            "base_stat": self.base_stat,
            "min_retention_ratio": self.min_retention_ratio,
            "min_retention": self.min_retention_ratio,
            "median_retention": self.median_retention,
            "pass_fraction_40": self.pass_fraction_40,
            "worst_retention": self.worst_retention,
            "common_start_date": self.common_start_date,
            "variants": [v.to_dict() for v in self.variants],
            "reason": self.reason,
        }


@dataclass(frozen=True)
class CrisisAnatomyRow:
    """Stage B anatomy for one fixed crisis window in `STRATEGY_CRISIS_ANATOMY_WINDOWS`."""

    crisis_key: str
    start_date: str
    end_date: str
    covered: bool
    n_sessions: int
    mdd_a_pct: float | None
    mdd_b_pct: float | None
    mdd_strat_pct: float | None
    less_dd_pp: float | None
    triggered: bool | None
    lead_lag_sessions: int | None
    recovery_sessions: int | None
    recovery_censored: bool
    false_signal_count: int
    whipsaw_drag_pp: float | None
    n_bear_episodes: int
    synthetic_tr: bool
    less_dd_vs_dev_b_pp: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "crisis_key": self.crisis_key,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "covered": self.covered,
            "n_sessions": self.n_sessions,
            "mdd_a_pct": self.mdd_a_pct,
            "mdd_b_pct": self.mdd_b_pct,
            "mdd_strat_pct": self.mdd_strat_pct,
            "less_dd_pp": self.less_dd_pp,
            "less_dd_vs_dev_b_pp": self.less_dd_vs_dev_b_pp,
            "triggered": self.triggered,
            "lead_lag_sessions": self.lead_lag_sessions,
            "recovery_sessions": self.recovery_sessions,
            "recovery_censored": self.recovery_censored,
            "false_signal_count": self.false_signal_count,
            "whipsaw_drag_pp": self.whipsaw_drag_pp,
            "n_bear_episodes": self.n_bear_episodes,
            "synthetic_tr": self.synthetic_tr,
        }


@dataclass(frozen=True)
class StrategyOosResult:
    """Fresh-Tail sealed OOS non-contradiction test result (`2022-12-01+`)."""

    oos_start: str
    oos_scored_start: str | None
    oos_end: str | None
    n_sessions: int
    oos_peek_count: int
    oos_contaminated: bool
    status: verify_core.OosStatus
    passed: bool
    evidence_grade: Literal["dev_significant_oos_consistent"] | None
    switches: int
    e_bar_oos: float | None
    sr_oos_stage_a: float | None
    se_ann_oos: float | None
    sharpe_z_score: float | None
    ann_net_active_b: float | None
    mdd_b_strat_frac: float | None
    mdd_b_bench_b_frac: float | None
    mdd_b_bench_a_frac: float | None
    turn_ann_oos: float | None
    turn_ann_dev: float | None
    check1_sharpe_pass: bool | None
    check2_net_active_pass: bool | None
    check3_mdd_pass: bool | None
    check4_turnover_pass: bool | None
    dev_wbar_ann_net_active_b: float | None
    benchb_dev_wbar_sign_flip: bool
    reason: str | None = None
    mean_l1_dispersion_oos: float | None = None
    material_rebalances_oos: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "oos_start": self.oos_start,
            "oos_scored_start": self.oos_scored_start,
            "oos_end": self.oos_end,
            "n_sessions": self.n_sessions,
            "oos_peek_count": self.oos_peek_count,
            "oos_contaminated": self.oos_contaminated,
            "status": self.status,
            "passed": self.passed,
            "evidence_grade": self.evidence_grade,
            "switches": self.switches,
            "e_bar_oos": self.e_bar_oos,
            "sr_oos_stage_a": self.sr_oos_stage_a,
            "se_ann_oos": self.se_ann_oos,
            "sharpe_z_score": self.sharpe_z_score,
            "ann_net_active_b": self.ann_net_active_b,
            "mdd_b_strat_frac": self.mdd_b_strat_frac,
            "mdd_b_bench_b_frac": self.mdd_b_bench_b_frac,
            "mdd_b_bench_a_frac": self.mdd_b_bench_a_frac,
            "turn_ann_oos": self.turn_ann_oos,
            "turn_ann_dev": self.turn_ann_dev,
            "check1_sharpe_pass": self.check1_sharpe_pass,
            "check2_net_active_pass": self.check2_net_active_pass,
            "check3_mdd_pass": self.check3_mdd_pass,
            "check4_turnover_pass": self.check4_turnover_pass,
            "dev_wbar_ann_net_active_b": self.dev_wbar_ann_net_active_b,
            "benchb_dev_wbar_sign_flip": self.benchb_dev_wbar_sign_flip,
            "reason": self.reason,
            "mean_l1_dispersion_oos": self.mean_l1_dispersion_oos,
            "material_rebalances_oos": self.material_rebalances_oos,
        }


@dataclass(frozen=True)
class StrategyValidationReport:
    """Complete deterministic output of Strategy Verification Protocol v1."""

    engine_version: str
    protocol_version: str
    spec_hash: str
    hypothesis_family: str
    objective_enum: sp.ObjectiveEnum
    mode: verify_core.ValidationMode
    data_fingerprint: str
    perm_seed: str
    data_tier: tr.DataTier
    survivorship_unverified: bool
    dev_start: str | None
    dev_end: str | None
    oos_start: str
    oos_end: str | None
    n_sessions_dev: int
    n_sessions_oos: int
    embargo_sessions: int
    dev_activity: SchmittActivityResult
    dev_benchmark: WindowBenchmarkMetrics
    dev_hac_stage_a: HacSharpeResult
    dev_hac_stage_b: HacSharpeResult
    stat_obs_stage_a: float | None
    stat_obs_stage_b: float | None
    delta_ulcer_dev_stage_b_pct: float | None
    cagr_giveup_dev_stage_b_pp: float | None
    drawdown_constraints_pass: bool
    breakeven_linear: eng.BreakEvenFrictionResult | None
    breakeven_drawdown: eng.DrawdownBreakEvenGridResult | None
    breakeven_pass: bool
    null_tests: tuple[NullTestResult, ...]
    p_family: float | None
    n_perm_total: int
    bootstrap_ci: PolitisRomanoCiResult | None
    dsr: StrategyDsrResult
    walk_forward: StrategyWalkForwardResult
    loco: StrategyLocoResult
    plateau: StrategyPlateauResult
    crisis_anatomy: tuple[CrisisAnatomyRow, ...]
    reality_gap_dev: eng.RealityGapReport
    dev_turn_ann: float
    dev_pass: bool | None
    fdr_pass: bool | None
    oos_pass: bool | None
    oos: StrategyOosResult | None
    verdict: verify_core.ValidationVerdict
    evidence_grade: Literal["dev_significant_oos_consistent"] | None
    fail_reasons: tuple[str, ...]
    promotion_blocked_reason: str | None = None
    mdd_strat_dev_stage_b_frac: float | None = None
    cagr_a_stage_b_pct: float | None = None
    ulcer_a_stage_b_pct: float | None = None
    min_trl_sessions: float | None = None
    min_trl_passed: bool = False
    min_trl_reason: str | None = None
    regime_collapse_detected: bool = False
    worst_vol_regime_key: str | None = None
    worst_vol_regime_active_cagr_pp: float | None = None
    dev_vol_regime_summary: Mapping[str, Any] | None = None
    max_tolerable_dd_pct: float = DEFAULT_MAX_TOLERABLE_DD_FRAC

    def to_dict(self) -> dict[str, Any]:
        """Serialize into a canonical-JSON-safe dictionary suitable for `report_json`."""
        be_lin: dict[str, Any] | None = None
        if self.breakeven_linear is not None:
            be_lin = {
                "status": self.breakeven_linear.status,
                "multiplier": self.breakeven_linear.multiplier,
                "stage_a_mean_active": self.breakeven_linear.stage_a_mean_active,
                "mean_net_unit_cost": self.breakeven_linear.mean_net_unit_cost,
            }
        else:
            pass
        be_dd: dict[str, Any] | None = None
        if self.breakeven_drawdown is not None:
            be_dd = {
                "grid_multipliers": list(self.breakeven_drawdown.grid_multipliers),
                "passing_flags": list(self.breakeven_drawdown.passing_flags),
                "lower_bound_multiplier": self.breakeven_drawdown.lower_bound_multiplier,
                "first_failing_multiplier": self.breakeven_drawdown.first_failing_multiplier,
            }
        else:
            pass

        rg = self.reality_gap_dev
        return {
            "engine_version": self.engine_version,
            "protocol_version": self.protocol_version,
            "spec_hash": self.spec_hash,
            "hypothesis_family": self.hypothesis_family,
            "objective_enum": self.objective_enum,
            "mode": self.mode,
            "data_fingerprint": self.data_fingerprint,
            "perm_seed": self.perm_seed,
            "data_tier": self.data_tier,
            "survivorship_unverified": self.survivorship_unverified,
            "dev_start": self.dev_start,
            "dev_end": self.dev_end,
            "oos_start": self.oos_start,
            "oos_end": self.oos_end,
            "n_sessions_dev": self.n_sessions_dev,
            "n_sessions_oos": self.n_sessions_oos,
            "embargo_sessions": self.embargo_sessions,
            "sr_d": self.dev_hac_stage_a.sr_daily_raw,
            "eta": self.dev_hac_stage_a.eta,
            "dev_activity": self.dev_activity.to_dict(),
            "dev_benchmark": self.dev_benchmark.summary_dict(),
            "dev_hac_stage_a": self.dev_hac_stage_a.to_dict(),
            "dev_hac_stage_b": self.dev_hac_stage_b.to_dict(),
            "stat_obs_stage_a": self.stat_obs_stage_a,
            "stat_obs_stage_b": self.stat_obs_stage_b,
            "delta_ulcer_dev_stage_b_pct": self.delta_ulcer_dev_stage_b_pct,
            "cagr_giveup_dev_stage_b_pp": self.cagr_giveup_dev_stage_b_pp,
            "drawdown_constraints_pass": self.drawdown_constraints_pass,
            "breakeven_linear": be_lin,
            "breakeven_drawdown": be_dd,
            "breakeven_pass": self.breakeven_pass,
            "null_tests": [n.to_dict() for n in self.null_tests],
            "p_family": self.p_family,
            "n_perm_total": self.n_perm_total,
            "bootstrap_ci": self.bootstrap_ci.to_dict() if self.bootstrap_ci is not None else None,
            "dsr": self.dsr.to_dict(),
            "walk_forward": self.walk_forward.to_dict(),
            "loco": self.loco.to_dict(),
            "plateau": self.plateau.to_dict(),
            "crisis_anatomy": [c.to_dict() for c in self.crisis_anatomy],
            "reality_gap_dev": {
                "annualized_turnover": rg.annualized_turnover,
                "total_turnover": rg.total_turnover,
                "arithmetic": {
                    "n_return_sessions": rg.arithmetic.n_return_sessions,
                    "ann_252_a": rg.arithmetic.ann_252_a,
                    "ann_252_b": rg.arithmetic.ann_252_b,
                    "ann_252_commission": rg.arithmetic.ann_252_commission,
                    "ann_252_spread": rg.arithmetic.ann_252_spread,
                    "ann_252_slippage": rg.arithmetic.ann_252_slippage,
                    "arithmetic_residual": rg.arithmetic.arithmetic_residual,
                },
                "compounded": {
                    "attribution_convention": rg.compounded.attribution_convention,
                    "final_equity_a": rg.compounded.final_equity_a,
                    "final_equity_b": rg.compounded.final_equity_b,
                    "cagr_a": rg.compounded.cagr_a,
                    "cagr_b": rg.compounded.cagr_b,
                    "log_gap": rg.compounded.log_gap,
                    "total_return_gap": rg.compounded.total_return_gap,
                },
            },
            "dev_turn_ann": self.dev_turn_ann,
            "dev_pass": self.dev_pass,
            "fdr_pass": self.fdr_pass,
            "oos_pass": self.oos_pass,
            "oos": self.oos.to_dict() if self.oos is not None else None,
            "verdict": self.verdict,
            "evidence_grade": self.evidence_grade,
            "fail_reasons": list(self.fail_reasons),
            "promotion_blocked_reason": self.promotion_blocked_reason,
            "mdd_strat_dev_stage_b_frac": self.mdd_strat_dev_stage_b_frac,
            "cagr_a_stage_b_pct": self.cagr_a_stage_b_pct,
            "ulcer_a_stage_b_pct": self.ulcer_a_stage_b_pct,
            "min_trl_sessions": self.min_trl_sessions,
            "min_trl_passed": self.min_trl_passed,
            "min_trl_reason": self.min_trl_reason,
            "regime_collapse_detected": self.regime_collapse_detected,
            "worst_vol_regime_key": self.worst_vol_regime_key,
            "worst_vol_regime_active_cagr_pp": self.worst_vol_regime_active_cagr_pp,
            "dev_vol_regime_summary": (
                dict(self.dev_vol_regime_summary)
                if self.dev_vol_regime_summary is not None
                else None
            ),
            "max_tolerable_dd_pct": self.max_tolerable_dd_pct,
        }


# ---------------------------------------------------------------------------
# 1. Server-side hypothesis family, multi-series Dev fingerprint & sub-seeds
# ---------------------------------------------------------------------------


def _collect_all_primitives(spec: sp.StrategySpec) -> list[sp.PrimitiveNode]:
    out: list[sp.PrimitiveNode] = []

    def _walk(node: sp.SignalNode | None) -> None:
        if node is None:
            return
        elif isinstance(node, sp.PrimitiveNode):
            out.append(node)
        else:
            for ch in node.children:
                _walk(ch)

    _walk(spec.regime.signal)
    for vnode in spec.regime.votes:
        _walk(vnode)
    _walk(spec.selection.filter_signal)
    return out


def derive_strategy_hypothesis_family(
    spec: sp.StrategySpec,
    event_metadata: Mapping[str, sp.EventOrthogonalityMeta],
) -> str:
    """Deterministically derive server-side `hypothesis_family` from semantic spec + event lineage.

    Format: `strategy:{objective}:{'+'.join(sorted(price_factor_roots ∪ ref_event_families))}`.
    Clients may never supply or override this string.
    """
    tokens: set[str] = set()
    for sym in spec.universe.symbols:
        tokens.add(ev.reading_root(sym))
    if spec.selection.rank_by_rel_strength_benchmark is not None:
        tokens.add(ev.reading_root(spec.selection.rank_by_rel_strength_benchmark))
    else:
        pass

    for node in _collect_all_primitives(spec):
        if node.kind == "event_ref":
            ek = node.event_key or ""
            meta = event_metadata.get(ek)
            if meta is None:
                raise ValueError(f"missing_event_orthogonality_metadata: {ek!r}")
            else:
                fam = meta.hypothesis_family.strip()
                if not fam:
                    raise ValueError(f"empty_event_hypothesis_family: {ek!r}")
                else:
                    tokens.add(fam)
            if node.exit_event_ref is not None:
                ex_key = node.exit_event_ref.event_key
                ex_meta = event_metadata.get(ex_key)
                if ex_meta is None:
                    raise ValueError(f"missing_event_orthogonality_metadata: {ex_key!r}")
                else:
                    ex_fam = ex_meta.hypothesis_family.strip()
                    if not ex_fam:
                        raise ValueError(f"empty_event_hypothesis_family: {ex_key!r}")
                    else:
                        tokens.add(ex_fam)
            else:
                pass
        elif node.kind in {"series_level", "series_percentile"}:
            if node.series_key is not None:
                tokens.add(f"macro:{node.series_key}")
            else:
                pass
        else:
            if node.symbol and node.symbol != "$leg":
                tokens.add(ev.reading_root(node.symbol))
            else:
                pass
            if node.benchmark is not None:
                tokens.add(ev.reading_root(node.benchmark))
            else:
                pass

    return f"strategy:{spec.objective_enum}:{'+'.join(sorted(tokens))}"


def _encode_event_status_float(status: str | None) -> float:
    if status == "triggered":
        return 1.0
    elif status == "not_triggered":
        return 0.0
    else:
        return -1.0


def compute_strategy_data_fingerprint(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    *,
    oos_start: str = verify_core.FINAL_OOS_START,
    dev_end_date: str | None = None,
) -> str:
    """Compute Dev-only multi-series SHA-256 fingerprint strictly over scored Dev data.

    Covers `close:/open:/high:/low:/div:` for every referenced symbol, `us3m` fixings when
    `cash_yield == "US3M"`, and `event:<key>` timelines. When `dev_end_date` is omitted,
    automatically applies `resolve_dev_scored_cutoff` (purging `effective_embargo_sessions`
    before `oos_start`) so calling this helper directly on a full bundle, a truncated `explore`
    bundle, or a mutated-OOS bundle always yields the exact same fingerprint as `validate_strategy`.
    """
    _validate_domain_iso_date(oos_start, "oos_start")
    if dev_end_date is not None:
        _validate_domain_iso_date(dev_end_date, "dev_end_date")
    else:
        pass
    req_syms = sp.referenced_symbols(spec)
    primary_sym = spec.universe.symbols[0]
    primary_bars = bundle.bars_by_symbol.get(primary_sym, ())

    eff_dev_end = dev_end_date
    if eff_dev_end is None:
        try:
            eff_dev_end, _ = resolve_dev_scored_cutoff(spec, bundle, oos_start=oos_start)
        except ValueError:
            eff_dev_end = None
    else:
        pass

    def _in_dev(d: str) -> bool:
        return d < oos_start and (eff_dev_end is None or d <= eff_dev_end)

    primary_dates: list[str] = []
    primary_closes: list[float] = []
    for bar in primary_bars:
        if _in_dev(bar.date):
            primary_dates.append(bar.date)
            primary_closes.append(float(bar.close))
        else:
            pass

    extra_series: dict[str, list[tuple[str, float]]] = {}
    for sym in req_syms:
        bars = bundle.bars_by_symbol.get(sym, ())
        closes: list[tuple[str, float]] = []
        opens: list[tuple[str, float]] = []
        highs: list[tuple[str, float]] = []
        lows: list[tuple[str, float]] = []
        for bar in bars:
            if _in_dev(bar.date):
                closes.append((bar.date, float(bar.close)))
                opens.append((bar.date, float(bar.open)))
                highs.append((bar.date, float(bar.high)))
                lows.append((bar.date, float(bar.low)))
            else:
                pass
        extra_series[f"close:{sym}"] = closes
        extra_series[f"open:{sym}"] = opens
        extra_series[f"high:{sym}"] = highs
        extra_series[f"low:{sym}"] = lows

        if spec.return_basis == "total_return":
            dmap = bundle.dividends_by_symbol.get(sym, {})
            extra_series[f"div:{sym}"] = [
                (d, float(v)) for d, v in sorted(dmap.items()) if _in_dev(d)
            ]
        else:
            pass

    if spec.execution.cash_yield == "US3M":
        extra_series["us3m"] = [(d, float(r)) for d, r in sorted(bundle.us3m_fixings) if _in_dev(d)]
    else:
        pass

    for ek in sp.referenced_event_keys(spec):
        tmap = bundle.event_timelines.get(ek, {})
        extra_series[f"event:{ek}"] = [
            (d, _encode_event_status_float(st)) for d, st in sorted(tmap.items()) if _in_dev(d)
        ]

    for mk in sp.referenced_macro_series(spec):
        m_rule = bundle.macro_avail_rules.get(mk, sp.MACRO_SERIES_DEFAULT_AVAIL_RULES.get(mk, "t1"))
        m_pts = bundle.macro_series.get(mk, ())
        extra_series[f"macro:{mk}"] = [
            (obs_d, float(v))
            for obs_d, v in sorted(m_pts)
            if _in_dev(obs_d) and _in_dev(cal.available_on(obs_d, m_rule))
        ]

    return verify_core.compute_data_fingerprint(
        primary_dates,
        primary_closes,
        oos_start=oos_start,
        extra_series=extra_series,
    )


def derive_sub_seed(perm_seed: str, null_id: str, window_id: str) -> tuple[int, str]:
    """Derive deterministic 64-bit RNG sub-seed via SHA-256 (never built-in `hash()`)."""
    digest = hashlib.sha256(f"{perm_seed}|{null_id}|{window_id}".encode()).hexdigest()[:16]
    return int(digest, 16), digest


def resolve_strategy_data_tier(symbol_data_tiers: Mapping[str, tr.DataTier]) -> tr.DataTier:
    """Conservative worst-tier rollup across universe symbols."""
    tiers = set(symbol_data_tiers.values())
    if "synthetic_tr" in tiers:
        return "synthetic_tr"
    elif "untradeable_index" in tiers:
        return "untradeable_index"
    else:
        return "tradeable_etf"


# ---------------------------------------------------------------------------
# 2. Core statistics: HAC Sharpe, Mertens SE, Strategy DSR, Politis–Romano CI
# ---------------------------------------------------------------------------


def compute_hac_sharpe(excess_returns: Sequence[float]) -> HacSharpeResult:
    """Lo(2002)-style Newey–West / Bartlett HAC annualized Sharpe (`1/T` PSD autocovariances).

    Returns `sr_ann = None` with `missing_reason = "lo_variance_degenerate"` whenever
    `T < 252`, any value is non-finite, `gamma_0 <= 1e-18`, or `eta <= 1e-12`.
    """
    t_len = len(excess_returns)
    lag_l = int(math.floor(4.0 * ((t_len / 100.0) ** (2.0 / 9.0)))) if t_len > 0 else 0
    if t_len < MIN_HAC_SESSIONS:
        return HacSharpeResult(
            sr_ann=None,
            sr_daily_hac=None,
            sr_daily_raw=None,
            mean_daily=None,
            gamma_0=None,
            eta=None,
            lag_l=lag_l,
            n_obs=t_len,
            skewness=None,
            kurtosis=None,
            missing_reason="lo_variance_degenerate",
        )
    else:
        pass

    x_bar = math.fsum(excess_returns) / t_len
    if not math.isfinite(x_bar):
        return HacSharpeResult(
            sr_ann=None,
            sr_daily_hac=None,
            sr_daily_raw=None,
            mean_daily=None,
            gamma_0=None,
            eta=None,
            lag_l=lag_l,
            n_obs=t_len,
            skewness=None,
            kurtosis=None,
            missing_reason="lo_variance_degenerate",
        )
    else:
        pass

    centered = [x - x_bar for x in excess_returns]
    gamma_0 = math.sumprod(centered, centered) / t_len
    if not math.isfinite(gamma_0) or gamma_0 <= 1e-18:
        return HacSharpeResult(
            sr_ann=None,
            sr_daily_hac=None,
            sr_daily_raw=None,
            mean_daily=x_bar,
            gamma_0=gamma_0 if math.isfinite(gamma_0) else None,
            eta=None,
            lag_l=lag_l,
            n_obs=t_len,
            skewness=None,
            kurtosis=None,
            missing_reason="lo_variance_degenerate",
        )
    else:
        pass

    max_k = min(lag_l, t_len - 1)
    eta_sum = 0.0
    inv_t_g0 = 1.0 / (t_len * gamma_0)
    denom_w = lag_l + 1.0
    for k in range(1, max_k + 1):
        # 1/T denominator guarantees Bartlett long-run variance is positive semi-definite.
        rho_k = math.sumprod(centered[k:], centered[:-k]) * inv_t_g0
        eta_sum += (1.0 - k / denom_w) * rho_k
    eta = 1.0 + 2.0 * eta_sum
    if not math.isfinite(eta) or eta <= 1e-12:
        return HacSharpeResult(
            sr_ann=None,
            sr_daily_hac=None,
            sr_daily_raw=None,
            mean_daily=x_bar,
            gamma_0=gamma_0,
            eta=eta if math.isfinite(eta) else None,
            lag_l=lag_l,
            n_obs=t_len,
            skewness=None,
            kurtosis=None,
            missing_reason="lo_variance_degenerate",
        )
    else:
        pass

    sd_raw = math.sqrt(gamma_0)
    sr_daily_raw = x_bar / sd_raw
    sr_daily_hac = x_bar / math.sqrt(gamma_0 * eta)
    sr_ann = math.sqrt(252.0) * sr_daily_hac

    c_sq = [u * u for u in centered]
    m3 = math.sumprod(c_sq, centered) / t_len
    m4 = math.sumprod(c_sq, c_sq) / t_len
    skew = m3 / (gamma_0 * sd_raw)
    kurt = m4 / (gamma_0 * gamma_0)

    if not (math.isfinite(sr_ann) and math.isfinite(skew) and math.isfinite(kurt)):
        return HacSharpeResult(
            sr_ann=None,
            sr_daily_hac=None,
            sr_daily_raw=None,
            mean_daily=x_bar,
            gamma_0=gamma_0,
            eta=eta,
            lag_l=lag_l,
            n_obs=t_len,
            skewness=None,
            kurtosis=None,
            missing_reason="lo_variance_degenerate",
        )
    else:
        return HacSharpeResult(
            sr_ann=sr_ann,
            sr_daily_hac=sr_daily_hac,
            sr_daily_raw=sr_daily_raw,
            mean_daily=x_bar,
            gamma_0=gamma_0,
            eta=eta,
            lag_l=lag_l,
            n_obs=t_len,
            skewness=skew,
            kurtosis=kurt,
            missing_reason=None,
        )


def _fast_hac_sharpe_ann(excess_returns: Sequence[float]) -> float | None:
    """Fast scalar-only HAC annualized Sharpe used inside the 5,000-draw null loop."""
    t_len = len(excess_returns)
    if t_len < MIN_HAC_SESSIONS:
        return None
    else:
        pass
    x_bar = math.fsum(excess_returns) / t_len
    if not math.isfinite(x_bar):
        return None
    else:
        pass
    centered = [x - x_bar for x in excess_returns]
    gamma_0 = math.sumprod(centered, centered) / t_len
    if not math.isfinite(gamma_0) or gamma_0 <= 1e-18:
        return None
    else:
        pass
    lag_l = int(math.floor(4.0 * ((t_len / 100.0) ** (2.0 / 9.0))))
    max_k = min(lag_l, t_len - 1)
    inv_t_g0 = 1.0 / (t_len * gamma_0)
    denom_w = lag_l + 1.0
    eta_sum = 0.0
    for k in range(1, max_k + 1):
        eta_sum += (1.0 - k / denom_w) * (math.sumprod(centered[k:], centered[:-k]) * inv_t_g0)
    eta = 1.0 + 2.0 * eta_sum
    if not math.isfinite(eta) or eta <= 1e-12:
        return None
    else:
        sr = math.sqrt(252.0) * x_bar / math.sqrt(gamma_0 * eta)
        return sr if math.isfinite(sr) else None


def compute_hac_sharpe_segmented(return_segments: Sequence[Sequence[float]]) -> float | None:
    """Gap-safe Lo(2002) Bartlett HAC annualized Sharpe over contiguous segments (G4).

    Sums within-segment lag-`k` autocovariance cross-products ONLY, never pairing
    `seg_before[-1]` with `seg_after[0]` across an excised crisis gap. Guaranteed PSD via
    the sum of Bartlett-weighted segment quadratic forms and bit-identical to
    `_fast_hac_sharpe_ann` when `len(return_segments) == 1`.
    """
    non_empty = [seg for seg in return_segments if len(seg) > 0]
    t_len = sum(len(seg) for seg in non_empty)
    if t_len < MIN_HAC_SESSIONS:
        return None
    else:
        pass
    x_bar = math.fsum(math.fsum(seg) for seg in non_empty) / t_len
    if not math.isfinite(x_bar):
        return None
    else:
        pass
    c_segs = [[x - x_bar for x in seg] for seg in non_empty]
    gamma_0 = math.fsum(math.sumprod(c, c) for c in c_segs) / t_len
    if not math.isfinite(gamma_0) or gamma_0 <= 1e-18:
        return None
    else:
        pass
    lag_l = int(math.floor(4.0 * ((t_len / 100.0) ** (2.0 / 9.0))))
    max_seg_len = max(len(c) for c in c_segs)
    max_k = min(lag_l, max_seg_len - 1)
    inv_t_g0 = 1.0 / (t_len * gamma_0)
    denom_w = lag_l + 1.0
    eta_sum = 0.0
    for k in range(1, max_k + 1):
        cov_k = 0.0
        for c in c_segs:
            if len(c) > k:
                cov_k += math.sumprod(c[k:], c[:-k])
            else:
                pass
        eta_sum += (1.0 - k / denom_w) * (cov_k * inv_t_g0)
    eta = 1.0 + 2.0 * eta_sum
    if not math.isfinite(eta) or eta <= 1e-12:
        return None
    else:
        sr = math.sqrt(252.0) * x_bar / math.sqrt(gamma_0 * eta)
        return sr if math.isfinite(sr) else None


def _split_contiguous_runs(global_indices: Sequence[int]) -> list[tuple[int, int]]:
    """Split sorted global indices into contiguous position slices `[(pos_s, pos_e_excl), ...]`."""
    n = len(global_indices)
    if n == 0:
        return []
    else:
        pass
    runs: list[tuple[int, int]] = []
    run_s = 0
    for pos in range(1, n):
        if global_indices[pos] != global_indices[pos - 1] + 1:
            runs.append((run_s, pos))
            run_s = pos
        else:
            pass
    runs.append((run_s, n))
    return runs


def _segmented_ulcer_cagr(
    return_segments: Sequence[Sequence[float]],
) -> tuple[float | None, float | None, float | None]:
    """Gap-safe `(cagr_pct, ulcer_pct, martin_ratio)` resetting HWM at each excised gap boundary."""
    non_empty = [seg for seg in return_segments if len(seg) > 0]
    n_total = sum(len(seg) for seg in non_empty)
    if n_total == 0:
        return None, None, None
    else:
        pass
    eq_total = 1.0
    sq_dd_sum = 0.0
    for seg in non_empty:
        seg_eq = 1.0
        seg_peak = 1.0
        for r in seg:
            gross = 1.0 + r
            if not math.isfinite(gross) or gross <= 0.0:
                return None, None, None
            else:
                pass
            eq_total *= gross
            seg_eq *= gross
            if seg_eq > seg_peak:
                seg_peak = seg_eq
            else:
                pass
            dd_pct = (1.0 - seg_eq / seg_peak) * 100.0
            sq_dd_sum += dd_pct * dd_pct
    ulcer_pct = math.sqrt(sq_dd_sum / n_total)
    cagr_pct = (eq_total ** (252.0 / n_total) - 1.0) * 100.0
    mr = cagr_pct / ulcer_pct if ulcer_pct > 1e-12 else None
    return cagr_pct, ulcer_pct, mr


def compute_mertens_hac_se(hac: HacSharpeResult) -> float | None:
    """HAC-inflated Mertens annualized Sharpe SE for OOS check #1 (`None` -> `se_degenerate`)."""
    if (
        hac.sr_daily_raw is None
        or hac.eta is None
        or hac.skewness is None
        or hac.kurtosis is None
        or hac.n_obs < MIN_HAC_SESSIONS
        or hac.eta <= 1e-12
    ):
        return None
    else:
        pass
    sr_d = hac.sr_daily_raw
    radicand = 1.0 + (-hac.skewness * sr_d + ((hac.kurtosis - 1.0) / 4.0) * sr_d * sr_d) / hac.eta
    if not math.isfinite(radicand) or radicand <= 1e-12:
        return None
    else:
        se = math.sqrt(252.0 / hac.n_obs) * math.sqrt(radicand)
        return se if math.isfinite(se) and se > 0.0 else None


def compute_strategy_dsr(
    hac: HacSharpeResult,
    *,
    n_trials_lineage: int,
    empirical_sr_var: float | None = None,
    same_family_strategy_rows: int = 0,
) -> StrategyDsrResult:
    """Strategy-local diagnostic DSR using effective sample size `T_eff = T / eta`.

    Reuses `verify_core.norm_ppf`, `norm_cdf`, and `EULER_MASCHERONI` without altering
    `verify_core.compute_deflated_sharpe_ratio`.
    """
    n_eff = max(1, int(n_trials_lineage))
    if (
        hac.sr_daily_raw is None
        or hac.eta is None
        or hac.skewness is None
        or hac.kurtosis is None
        or hac.eta <= 1e-12
    ):
        return StrategyDsrResult(
            dsr=None,
            sr_d=hac.sr_daily_raw,
            sr_star=None,
            eta=hac.eta,
            t_eff=None,
            skewness=hac.skewness,
            kurtosis=hac.kurtosis,
            n_trials_lineage=n_eff,
            used_empirical_var=False,
            valid=False,
            reason="HAC 矩退化，无法计算策略 DSR",
        )
    else:
        pass

    t_eff = hac.n_obs / hac.eta
    if not math.isfinite(t_eff) or t_eff <= 2.0:
        return StrategyDsrResult(
            dsr=None,
            sr_d=hac.sr_daily_raw,
            sr_star=None,
            eta=hac.eta,
            t_eff=t_eff if math.isfinite(t_eff) else None,
            skewness=hac.skewness,
            kurtosis=hac.kurtosis,
            n_trials_lineage=n_eff,
            used_empirical_var=False,
            valid=False,
            reason="有效样本量 T_eff <= 2，无法计算策略 DSR",
        )
    else:
        pass

    sr_d = hac.sr_daily_raw
    denom = 1.0 - hac.skewness * sr_d + ((hac.kurtosis - 1.0) / 4.0) * (sr_d * sr_d)
    if not math.isfinite(denom) or denom <= 1e-9:
        return StrategyDsrResult(
            dsr=None,
            sr_d=sr_d,
            sr_star=None,
            eta=hac.eta,
            t_eff=t_eff,
            skewness=hac.skewness,
            kurtosis=hac.kurtosis,
            n_trials_lineage=n_eff,
            used_empirical_var=False,
            valid=False,
            reason="高阶矩分母非正，策略 DSR 置空",
        )
    else:
        pass

    null_var = 1.0 / (t_eff - 1.0)
    used_emp = False
    if (
        empirical_sr_var is not None
        and math.isfinite(empirical_sr_var)
        and empirical_sr_var > 0.0
        and same_family_strategy_rows >= DSR_MIN_FAMILY_ROWS_FOR_EMP_VAR
    ):
        var_sr = max(null_var, empirical_sr_var)
        used_emp = empirical_sr_var > null_var
    else:
        var_sr = null_var

    if n_eff <= 1:
        sr_star = 0.0
    else:
        p1 = min(1.0 - 1e-12, max(1e-12, 1.0 - 1.0 / n_eff))
        p2 = min(1.0 - 1e-12, max(1e-12, 1.0 - 1.0 / (n_eff * math.e)))
        sr_star = math.sqrt(var_sr) * (
            (1.0 - verify_core.EULER_MASCHERONI) * verify_core.norm_ppf(p1)
            + verify_core.EULER_MASCHERONI * verify_core.norm_ppf(p2)
        )

    z_score = (sr_d - sr_star) * math.sqrt(t_eff - 1.0) / math.sqrt(denom)
    dsr_val = verify_core.norm_cdf(z_score)
    return StrategyDsrResult(
        dsr=round(dsr_val, 6),
        sr_d=sr_d,
        sr_star=sr_star,
        eta=hac.eta,
        t_eff=t_eff,
        skewness=hac.skewness,
        kurtosis=hac.kurtosis,
        n_trials_lineage=n_eff,
        used_empirical_var=used_emp,
        valid=True,
        reason=None,
    )


def compute_politis_romano_ci(
    stage_b_active_returns: Sequence[float],
    *,
    perm_seed: str,
    window_id: str = "dev",
    n_boot: int = BOOTSTRAP_RESAMPLES,
    mean_block_length: int = BOOTSTRAP_MEAN_BLOCK,
) -> PolitisRomanoCiResult | None:
    """Exact O(B * T / L) Politis–Romano stationary bootstrap 95% CI via doubled prefix sums."""
    t_len = len(stage_b_active_returns)
    if t_len < 2 or n_boot < 100 or mean_block_length < 1:
        return None
    else:
        pass

    pref = [0.0] * (2 * t_len + 1)
    acc = 0.0
    for idx in range(t_len):
        val = float(stage_b_active_returns[idx])
        if not math.isfinite(val):
            return None
        else:
            pass
        acc += val
        pref[idx + 1] = acc
    for idx in range(t_len):
        acc += float(stage_b_active_returns[idx])
        pref[t_len + idx + 1] = acc

    mean_ann_pp = (pref[t_len] / t_len) * 252.0 * 100.0
    p_geo = 1.0 / float(mean_block_length)
    log_1mp = math.log(1.0 - p_geo) if p_geo < 1.0 else -1e30

    seed_int, _ = derive_sub_seed(perm_seed, "politis_romano", window_id)
    rng = random.Random(seed_int)
    randrange = rng.randrange
    rand_u = rng.random
    log_fn = math.log
    scale = (252.0 * 100.0) / t_len

    boot_vals: list[float] = [0.0] * n_boot
    for b_idx in range(n_boot):
        rem = t_len
        tot = 0.0
        while rem > 0:
            start = randrange(t_len)
            blk = 1 if p_geo >= 1.0 else 1 + int(log_fn(1.0 - rand_u()) / log_1mp)
            take = blk if blk < rem else rem
            tot += pref[start + take] - pref[start]
            rem -= take
        boot_vals[b_idx] = tot * scale

    boot_vals.sort()
    lo_idx = int(0.025 * n_boot)
    hi_idx = min(n_boot - 1, max(0, int(0.975 * n_boot) - 1))
    ci_lo = boot_vals[lo_idx]
    ci_hi = boot_vals[hi_idx]
    return PolitisRomanoCiResult(
        mean_ann_pp=mean_ann_pp,
        ci_low_pp=ci_lo,
        ci_high_pp=ci_hi,
        mean_block_length=mean_block_length,
        n_boot=n_boot,
        n_obs=t_len,
        excludes_zero=(ci_lo > 0.0 or ci_hi < 0.0),
    )


# ---------------------------------------------------------------------------
# 3. Equity / Drawdown / Martin Ratio / Schmitt Activity / ZigZag helpers
# ---------------------------------------------------------------------------


def _curve_drawdown_ulcer_cagr(
    daily_returns: Sequence[float],
) -> tuple[float | None, float | None, float, float | None]:
    """Compute `(cagr_pct, ulcer_pct, mdd_frac, martin_ratio)` matching `strategy_engine`."""
    n = len(daily_returns)
    if n == 0:
        return None, None, 0.0, None
    else:
        pass
    eq = 1.0
    peak = 1.0
    sq_dd_sum = 0.0
    mdd_frac = 0.0
    for r in daily_returns:
        gross = 1.0 + r
        if not math.isfinite(gross) or gross <= 0.0:
            return None, None, 1.0, None
        else:
            pass
        eq *= gross
        if eq > peak:
            peak = eq
        else:
            pass
        dd_frac = 1.0 - eq / peak
        if dd_frac > mdd_frac:
            mdd_frac = dd_frac
        else:
            pass
        dd_pct = dd_frac * 100.0
        sq_dd_sum += dd_pct * dd_pct
    ulcer_pct = math.sqrt(sq_dd_sum / n)
    cagr_pct = (eq ** (252.0 / n) - 1.0) * 100.0
    mr = cagr_pct / ulcer_pct if ulcer_pct > 1e-12 else None
    return cagr_pct, ulcer_pct, mdd_frac, mr


def _primary_stat_from_returns(
    objective: sp.ObjectiveEnum,
    r_strat: Sequence[float],
    r_bench: Sequence[float],
    *,
    bench_mr: float | None = None,
    bench_cagr_pct: float | None = None,
    bench_precomputed: bool = False,
) -> float | None:
    """Compute pre-registered primary statistic `S` for `objective` on `(r_strat, r_bench)`."""
    n = len(r_strat)
    if n == 0 or len(r_bench) != n:
        return None
    else:
        pass

    if objective == "risk_adjusted":
        d = [r_strat[i] - r_bench[i] for i in range(n)]
        return _fast_hac_sharpe_ann(d)
    elif objective == "dip_buy":
        return 252.0 * (math.fsum(r_strat[i] - r_bench[i] for i in range(n)) / n)
    else:
        # `drawdown`: MR(strat) - MR(B), strictly matching `strategy_engine._martin_ratio`.
        # Negative-CAGR Martin Ratio is non-monotone in Ulcer -> fail-closed `None`.
        if bench_precomputed:
            b_cagr = bench_cagr_pct
            b_mr = bench_mr
        elif bench_cagr_pct is None or bench_mr is None:
            b_cagr, _, _, b_mr = _curve_drawdown_ulcer_cagr(r_bench)
        else:
            b_cagr = bench_cagr_pct
            b_mr = bench_mr
        if b_cagr is None or b_cagr <= 0.0 or b_mr is None:
            return None
        else:
            pass
        s_mr = eng._martin_ratio(r_strat)
        if s_mr is None:
            return None
        else:
            return s_mr - b_mr


def extract_dip_buy_episodes(exposures: Sequence[float]) -> tuple[float, list[tuple[int, int]]]:
    """Extract `(e_base, [(start, end_exclusive), ...])` where `e_t > e_base + 0.025`."""
    if not exposures:
        return 0.0, []
    else:
        pass
    e_base = min(exposures)
    thr = e_base + DIP_BUY_DEPLOY_EPS
    episodes: list[tuple[int, int]] = []
    in_ep = False
    ep_start = 0
    for idx, e_val in enumerate(exposures):
        deployed = e_val > thr
        if deployed and not in_ep:
            in_ep = True
            ep_start = idx
        elif not deployed and in_ep:
            in_ep = False
            episodes.append((ep_start, idx))
        else:
            pass
    if in_ep:
        episodes.append((ep_start, len(exposures)))
    else:
        pass
    return e_base, episodes


def compute_schmitt_switches(
    exposures: Sequence[float],
    *,
    center: float | None = None,
    delta: float = SCHMITT_DELTA,
) -> tuple[float, int, list[int], list[str | None]]:
    """Compute Schmitt-band `(center, switches, switch_indices, states)` on an exposure path.

    State becomes `'H'` when `e_t >= center + delta`, `'L'` when `e_t <= center - delta`,
    holds prior state inside the hysteresis band, and never counts the initial state assignment
    as a switch.
    """
    n = len(exposures)
    if n == 0:
        return 0.0, 0, [], []
    else:
        pass
    e_bar = (math.fsum(exposures) / n) if center is None else float(center)
    hi = e_bar + delta
    lo = e_bar - delta
    state: str | None = None
    switches = 0
    switch_indices: list[int] = []
    states: list[str | None] = [None] * n

    for idx, e_val in enumerate(exposures):
        if e_val >= hi:
            new_state: str | None = "H"
        elif e_val <= lo:
            new_state = "L"
        else:
            new_state = state

        if new_state is not None:
            if state is not None and new_state != state:
                switches += 1
                switch_indices.append(idx)
            else:
                pass
            state = new_state
        else:
            pass
        states[idx] = state
    return e_bar, switches, switch_indices, states


def compute_weight_vector_activity(
    weight_rows: Sequence[Sequence[float]],
) -> tuple[float, int]:
    """Compute multi-asset `(mean_l1_dispersion, material_rebalances)` (G5).

    - `mean_l1_dispersion = mean_t ||w_t - w_bar||_1`
    - `material_rebalances = count(t >= 1 : ||w_t - w_{t-1}||_1 >= 0.10)`
    Static buy-and-hold portfolios always yield `(0.0, 0)`.
    """
    t_len = len(weight_rows)
    if t_len == 0 or len(weight_rows[0]) == 0:
        return 0.0, 0
    else:
        pass
    n_syms = len(weight_rows[0])
    w_bar = [math.fsum(row[i] for row in weight_rows) / t_len for i in range(n_syms)]
    disp_sum = 0.0
    for row in weight_rows:
        disp_sum += math.fsum(abs(row[i] - w_bar[i]) for i in range(n_syms))
    mean_l1_disp = disp_sum / t_len

    mat_rebal = 0
    thr = MATERIAL_REBALANCE_L1_THRESHOLD - 1e-12
    for t in range(1, t_len):
        prev_row = weight_rows[t - 1]
        cur_row = weight_rows[t]
        step_l1 = math.fsum(abs(cur_row[i] - prev_row[i]) for i in range(n_syms))
        if step_l1 >= thr:
            mat_rebal += 1
        else:
            pass
    return mean_l1_disp, mat_rebal


def evaluate_dev_activity_gate(
    exposures: Sequence[float],
    *,
    objective: sp.ObjectiveEnum,
    weight_rows: Sequence[Sequence[float]] | None = None,
) -> SchmittActivityResult:
    """Apply Dev exposure & activity gates (`N == 1`: `[0.10, 0.95]` + Schmitt; `N >= 2`: G5).

    - Single-asset timing (`N == 1`): keeps `e_bar in [0.10, 0.95]` and `round_trips >= 10`
      strictly intact.
    - Multi-asset portfolios (`N >= 2`, G5): allows `e_bar in [0.10, 1.00]` and accepts either
      scalar Schmitt `round_trips >= 10` OR weight-vector rotation (`mean_l1_dispersion >= 0.15`
      AND `material_rebalances >= 10`). Static buy-and-hold fails both.
    - `dip_buy` always additionally requires `n_dip_episodes >= 10`.
    """
    e_bar, switches, _, _ = compute_schmitt_switches(exposures)
    round_trips = switches // 2
    n_dip: int | None = None
    if objective == "dip_buy":
        _, eps = extract_dip_buy_episodes(exposures)
        n_dip = len(eps)
    else:
        pass

    n_assets = len(weight_rows[0]) if (weight_rows and len(weight_rows[0]) > 0) else 1
    is_multi_asset = n_assets >= 2
    max_exp = DEV_EXPOSURE_MAX_MULTI_ASSET if is_multi_asset else DEV_EXPOSURE_MAX

    mean_l1_disp: float | None = None
    mat_rebal: int | None = None
    if weight_rows is not None and len(weight_rows) > 0:
        mean_l1_disp, mat_rebal = compute_weight_vector_activity(weight_rows)
    else:
        pass

    scalar_active = round_trips >= MIN_DEV_ROUND_TRIPS
    rotation_active = (
        is_multi_asset
        and mean_l1_disp is not None
        and mat_rebal is not None
        and mean_l1_disp >= MIN_MULTI_ASSET_L1_DISPERSION - 1e-12
        and mat_rebal >= MIN_DEV_MATERIAL_REBALANCES
    )
    dip_ok = objective != "dip_buy" or (n_dip is not None and n_dip >= MIN_DIP_BUY_EPISODES)

    if e_bar < DEV_EXPOSURE_MIN - 1e-12 or e_bar > max_exp + 1e-12:
        passed = False
        code: str | None = "exposure_out_of_band"
    elif (not scalar_active and not rotation_active) or not dip_ok:
        passed = False
        code = "insufficient_dev"
    else:
        passed = True
        code = None

    act_mode: Literal["scalar_schmitt", "multi_asset_rotation"] = (
        "multi_asset_rotation" if (rotation_active and not scalar_active) else "scalar_schmitt"
    )
    return SchmittActivityResult(
        e_bar=e_bar,
        low_band=e_bar - SCHMITT_DELTA,
        high_band=e_bar + SCHMITT_DELTA,
        switches=switches,
        round_trips=round_trips,
        n_dip_episodes=n_dip,
        passed=passed,
        block_code=code,
        n_assets=n_assets,
        mean_l1_dispersion=mean_l1_disp,
        material_rebalances=mat_rebal,
        activity_mode=act_mode,
    )


def _zigzag_bear_troughs(
    equity: Sequence[float], threshold: float = ZIGZAG_BEAR_THRESHOLD
) -> list[int]:
    """Identify trough indices of ZigZag down-legs with peak-to-trough drop `>= threshold`."""
    n = len(equity)
    if n < 2:
        return []
    else:
        pass
    troughs: list[int] = []
    trend = 0  # 0: undecided, +1: upswing, -1: downswing
    hi_val = equity[0]
    lo_idx = 0
    lo_val = equity[0]

    for i in range(1, n):
        v = equity[i]
        if trend == 0:
            if v > hi_val:
                hi_val = v
            else:
                pass
            if v < lo_val:
                lo_val = v
                lo_idx = i
            else:
                pass
            if hi_val > 0.0 and v <= hi_val * (1.0 - threshold):
                trend = -1
                lo_idx = i
                lo_val = v
            elif lo_val > 0.0 and v >= lo_val * (1.0 + threshold):
                trend = 1
                hi_val = v
            else:
                pass
        elif trend == 1:
            if v > hi_val:
                hi_val = v
            elif hi_val > 0.0 and v <= hi_val * (1.0 - threshold):
                trend = -1
                lo_idx = i
                lo_val = v
            else:
                pass
        else:
            if v < lo_val:
                lo_val = v
                lo_idx = i
            elif lo_val > 0.0 and v >= lo_val * (1.0 + threshold):
                troughs.append(lo_idx)
                trend = 1
                hi_val = v
            else:
                pass

    if trend == -1:
        troughs.append(lo_idx)
    else:
        pass
    return troughs


# ---------------------------------------------------------------------------
# 4. Exact `math.sumprod` Stage A kernel + Warm-Started Benchmark B / A
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _PrecomputedMarketMatrices:
    """Row-major length-M market return tuples aligned to `backtest.days` indices `0 .. T-1`."""

    symbols: tuple[str, ...]
    risky_symbols: tuple[str, ...]
    fill_convention: tr.FillConvention
    cash_yield: tr.CashYieldMode
    dates: tuple[str, ...]
    bars_map: Mapping[str, Mapping[str, tr.Bar]]
    divs_effective: Mapping[str, Mapping[str, float]]
    rid: tuple[tuple[float, ...], ...]  # index k -> r_id on days[k]
    y_mat: tuple[tuple[float, ...], ...]  # index k >= 1 -> (1 + r_id(k-1)) * r_on(k)
    r_cc: tuple[tuple[float, ...], ...]  # index k >= 1 -> (C_k + D_k)/C_{k-1} - 1
    c_on: tuple[float, ...]  # index k -> cash_accrual on days[k]
    target_rows: tuple[tuple[float, ...], ...]  # index k -> acct target weights at days[k]
    target_exps: tuple[float, ...]  # index k -> sum(target_rows[k]) (1.0 with defensive_asset)
    risky_exps: tuple[float, ...]  # index k -> decision.sleeve_exposure (risky sleeve only)


def _build_market_matrices(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    backtest: eng.StrategyBacktestResult,
) -> _PrecomputedMarketMatrices:
    """Precompute exact row-major market tuples for fast `math.sumprod` Stage A replay."""
    risky_symbols = spec.universe.symbols
    def_sym = spec.execution.defensive_asset
    symbols = (*risky_symbols, def_sym) if def_sym is not None else risky_symbols
    days = backtest.days
    dates = tuple(d.date for d in days)

    bars_map: dict[str, dict[str, tr.Bar]] = {}
    for sym in symbols:
        bars_map[sym] = {b.date: b for b in bundle.bars_by_symbol.get(sym, ())}

    divs_effective: dict[str, Mapping[str, float]] = {}
    for sym in symbols:
        if spec.return_basis == "total_return":
            divs_effective[sym] = bundle.dividends_by_symbol.get(sym, {})
        else:
            divs_effective[sym] = {}

    zero_row = tuple(0.0 for _ in symbols)
    rid_list: list[tuple[float, ...]] = []
    y_list: list[tuple[float, ...]] = [zero_row]
    rcc_list: list[tuple[float, ...]] = [zero_row]

    for k, d_str in enumerate(dates):
        if spec.execution.fill_convention == "next_open":
            r_id_k = tuple(
                bars_map[sym][d_str].close / bars_map[sym][d_str].open - 1.0 for sym in symbols
            )
        else:
            r_id_k = zero_row
        rid_list.append(r_id_k)

        if k >= 1:
            prev_d = dates[k - 1]
            if spec.execution.fill_convention == "next_open":
                prev_rid = rid_list[k - 1]
                y_row = tuple(
                    (1.0 + prev_rid[i])
                    * (
                        (bars_map[sym][d_str].open + float(divs_effective[sym].get(d_str, 0.0)))
                        / bars_map[sym][prev_d].close
                        - 1.0
                    )
                    for i, sym in enumerate(symbols)
                )
                y_list.append(y_row)
                rcc_list.append(zero_row)
            else:
                rcc_row = tuple(
                    (bars_map[sym][d_str].close + float(divs_effective[sym].get(d_str, 0.0)))
                    / bars_map[sym][prev_d].close
                    - 1.0
                    for sym in symbols
                )
                y_list.append(zero_row)
                rcc_list.append(rcc_row)
        else:
            pass

    c_on = tuple(d.cash_accrual if spec.execution.cash_yield == "US3M" else 0.0 for d in days)
    t_rows_list: list[tuple[float, ...]] = []
    for d in days:
        risky_row = tuple(float(d.decision.target_weights.get(sym, 0.0)) for sym in risky_symbols)
        if def_sym is not None:
            if d.decision.defensive_allocation is not None:
                w_def = float(d.decision.defensive_allocation.weight)
            else:
                w_def = max(0.0, 1.0 - math.fsum(risky_row))
            t_rows_list.append((*risky_row, w_def))
        else:
            t_rows_list.append(risky_row)
    target_rows = tuple(t_rows_list)
    target_exps = tuple(math.fsum(row) for row in target_rows)
    risky_exps = tuple(float(d.decision.sleeve_exposure) for d in days)

    return _PrecomputedMarketMatrices(
        symbols=symbols,
        risky_symbols=risky_symbols,
        fill_convention=spec.execution.fill_convention,
        cash_yield=spec.execution.cash_yield,
        dates=dates,
        bars_map=bars_map,
        divs_effective=divs_effective,
        rid=tuple(rid_list),
        y_mat=tuple(y_list),
        r_cc=tuple(rcc_list),
        c_on=c_on,
        target_rows=target_rows,
        target_exps=target_exps,
        risky_exps=risky_exps,
    )


def _applied_risky_exposures(
    mats: _PrecomputedMarketMatrices,
    start_idx: int,
    end_idx: int,
) -> list[float]:
    """Extract applied risky sleeve exposure path for scored slice `[start_idx .. end_idx]`."""
    if start_idx < 2 or end_idx < start_idx:
        raise ValueError(f"invalid scored window [{start_idx}, {end_idx}] (requires start >= 2)")
    else:
        pass
    if mats.fill_convention == "next_open":
        return [mats.risky_exps[k - 1] for k in range(start_idx, end_idx + 1)]
    else:
        return [mats.risky_exps[k - 2] for k in range(start_idx, end_idx + 1)]


def _applied_window_weights(
    mats: _PrecomputedMarketMatrices,
    start_idx: int,
    end_idx: int,
) -> tuple[list[tuple[float, ...]], list[float], tuple[float, ...], float, float]:
    """Extract applied target rows for scored slice `[start_idx .. end_idx]` (`start_idx >= 2`).

    - `next_open`: session `k` applies `target_rows[k - 1]` intraday and carried
      `target_rows[k - 2]` from close of `k - 1`; pre-window state coming into `start_idx` is
      `target_rows[start_idx - 2]` with `G_id_pre = 1 + sumprod(W_pre, RID[start_idx - 1])`.
    - `next_close`: session `k` earns `r_cc(k)` strictly on `target_rows[k - 2]`.
    """
    if start_idx < 2 or end_idx < start_idx:
        raise ValueError(f"invalid scored window [{start_idx}, {end_idx}] (requires start >= 2)")
    else:
        pass

    if mats.fill_convention == "next_open":
        w_rows = [mats.target_rows[k - 1] for k in range(start_idx, end_idx + 1)]
        e_rows = [mats.target_exps[k - 1] for k in range(start_idx, end_idx + 1)]
        w_pre = mats.target_rows[start_idx - 2]
        e_pre = mats.target_exps[start_idx - 2]
        g_id_pre = 1.0 + math.sumprod(w_pre, mats.rid[start_idx - 1])
    else:
        w_rows = [mats.target_rows[k - 2] for k in range(start_idx, end_idx + 1)]
        e_rows = [mats.target_exps[k - 2] for k in range(start_idx, end_idx + 1)]
        w_pre = mats.target_rows[start_idx - 2]
        e_pre = mats.target_exps[start_idx - 2]
        g_id_pre = 1.0
    return w_rows, e_rows, w_pre, e_pre, g_id_pre


def eval_stage_a_kernel(
    ws: Sequence[tuple[float, ...]],
    es: Sequence[float],
    *,
    fill_convention: tr.FillConvention,
    cash_yield: tr.CashYieldMode,
    rid_slice: Sequence[tuple[float, ...]],
    y_slice: Sequence[tuple[float, ...]],
    rcc_slice: Sequence[tuple[float, ...]],
    c_on_slice: Sequence[float],
    w_pre: tuple[float, ...],
    e_pre: float,
    g_id_pre: float,
) -> list[float] | None:
    """Exact Stage A return kernel algebraically identical to `total_return.advance_session`.

    Uses `list(map(math.sumprod, ...))` so the inner `N`-asset dot products execute in C.
    Returns `None` if any session produces a non-positive or non-finite gross factor.
    """
    t_len = len(ws)
    sumprod = math.sumprod
    if fill_convention == "next_open":
        p_vals = list(map(sumprod, ws, rid_slice))
        g_ids = [1.0 + p for p in p_vals]
        wp = [w_pre, *ws[:-1]]
        ep = [e_pre, *es[:-1]]
        g_prev = [g_id_pre, *g_ids[:-1]]
        q_vals = list(map(sumprod, wp, y_slice))

        out = [0.0] * t_len
        if cash_yield == "US3M":
            for u in range(t_len):
                g_id_u = g_ids[u]
                g_pr_u = g_prev[u]
                if g_id_u <= 0.0 or g_pr_u <= 0.0:
                    return None
                else:
                    pass
                cash_w = 1.0 - ep[u]
                if cash_w < 0.0:
                    cash_w = 0.0
                else:
                    pass
                g_on_u = 1.0 + (q_vals[u] + cash_w * c_on_slice[u]) / g_pr_u
                if g_on_u <= 0.0:
                    return None
                else:
                    pass
                r_u = g_on_u * g_id_u - 1.0
                if not math.isfinite(r_u):
                    return None
                else:
                    out[u] = r_u
        else:
            for u in range(t_len):
                g_id_u = g_ids[u]
                g_pr_u = g_prev[u]
                if g_id_u <= 0.0 or g_pr_u <= 0.0:
                    return None
                else:
                    pass
                g_on_u = 1.0 + q_vals[u] / g_pr_u
                if g_on_u <= 0.0:
                    return None
                else:
                    pass
                r_u = g_on_u * g_id_u - 1.0
                if not math.isfinite(r_u):
                    return None
                else:
                    out[u] = r_u
        return out
    else:
        dots = list(map(sumprod, ws, rcc_slice))
        out = [0.0] * t_len
        if cash_yield == "US3M":
            for u in range(t_len):
                cash_w = 1.0 - es[u]
                if cash_w < 0.0:
                    cash_w = 0.0
                else:
                    pass
                r_u = dots[u] + cash_w * c_on_slice[u]
                if not math.isfinite(r_u) or 1.0 + r_u <= 0.0:
                    return None
                else:
                    out[u] = r_u
        else:
            for u in range(t_len):
                r_u = dots[u]
                if not math.isfinite(r_u) or 1.0 + r_u <= 0.0:
                    return None
                else:
                    out[u] = r_u
        return out


def _eval_constant_row_stage_a_for_indices(
    w_const: tuple[float, ...],
    indices: Sequence[int],
    mats: _PrecomputedMarketMatrices,
) -> list[float] | None:
    """Exact Stage A return of constant daily-rebalanced `w_const` on arbitrary indices `k >= 2`."""
    e_const = math.fsum(w_const)
    cash_w = max(0.0, 1.0 - e_const)
    sumprod = math.sumprod
    out: list[float] = []
    if mats.fill_convention == "next_open":
        for k in indices:
            g_id_prev = 1.0 + sumprod(w_const, mats.rid[k - 1])
            g_id_cur = 1.0 + sumprod(w_const, mats.rid[k])
            if g_id_prev <= 0.0 or g_id_cur <= 0.0:
                return None
            else:
                pass
            q_k = sumprod(w_const, mats.y_mat[k])
            c_k = mats.c_on[k] if mats.cash_yield == "US3M" else 0.0
            g_on_k = 1.0 + (q_k + cash_w * c_k) / g_id_prev
            if g_on_k <= 0.0:
                return None
            else:
                pass
            r_k = g_on_k * g_id_cur - 1.0
            if not math.isfinite(r_k):
                return None
            else:
                out.append(r_k)
        return out
    else:
        for k in indices:
            c_k = mats.c_on[k] if mats.cash_yield == "US3M" else 0.0
            r_k = sumprod(w_const, mats.r_cc[k]) + cash_w * c_k
            if not math.isfinite(r_k) or 1.0 + r_k <= 0.0:
                return None
            else:
                out.append(r_k)
        return out


def _simulate_constant_benchmark_warm_started(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    mats: _PrecomputedMarketMatrices,
    *,
    start_idx: int,
    end_idx: int,
    weights: Mapping[str, float],
    bench_symbols: tuple[str, ...] | None = None,
) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]]:
    """Simulate a constant-weight benchmark with B1 warm start `[start_idx - 2 .. end_idx]`.

    Returns `(r_stage_a, r_stage_b, unit_cost)` strictly over scored slice `[start_idx .. end_idx]`.
    """
    if start_idx < 2 or end_idx < start_idx:
        raise ValueError(f"warm start requires start_idx >= 2, got [{start_idx}, {end_idx}]")
    else:
        pass
    eff_syms = bench_symbols if bench_symbols is not None else spec.universe.symbols
    sim_dates = mats.dates[start_idx - 2 : end_idx + 1]
    def_sym = spec.execution.defensive_asset
    w_const = {sym: float(weights.get(sym, 0.0)) for sym in eff_syms}
    if def_sym is not None and def_sym in eff_syms and def_sym not in weights:
        risky_sum = math.fsum(w_const[sym] for sym in spec.universe.symbols if sym in w_const)
        w_const[def_sym] = max(0.0, 1.0 - risky_sum)
    else:
        pass
    # Clamp tiny floating sum excess > 1.0 safely.
    tot_w = max(math.fsum(w_const.values()), sum(w_const.values()))
    if tot_w > 1.0:
        scale = 1.0 / tot_w
        w_const = {sym: val * scale for sym, val in w_const.items()}
        while sum(w_const.values()) > 1.0 or math.fsum(w_const.values()) > 1.0:
            w_const = {sym: val * (1.0 - 1e-15) for sym, val in w_const.items()}
    else:
        pass
    target_list = [w_const for _ in sim_dates]
    costs = tr.CostAssumptions(
        commission_bps=spec.execution.commission_bps,
        spread_bps=spec.execution.spread_bps,
        slippage_bps=spec.execution.slippage_bps,
    )
    cov_arg = bundle.coverage_by_symbol if spec.return_basis == "total_return" else None
    sim = tr.simulate_portfolio_returns(
        sim_dates,
        mats.bars_map,
        mats.divs_effective,
        target_list,
        fill_convention=spec.execution.fill_convention,
        cash_yield=spec.execution.cash_yield,
        costs=costs,
        us3m_fixings=bundle.us3m_fixings if spec.execution.cash_yield == "US3M" else None,
        coverage_by_symbol=cov_arg,
        symbols=eff_syms,
        required_return_basis=spec.return_basis,
    )
    scored = sim.days[2:]
    r_a = tuple(d.r_stage_a for d in scored)
    r_b = tuple(d.r_stage_b for d in scored)
    u_cost = tuple(d.cost_commission + d.cost_spread + d.cost_slippage for d in scored)
    return r_a, r_b, u_cost


def _normalize_weights_for_benchmark_a(
    symbols: tuple[str, ...],
    w_bar: Mapping[str, float],
    fallback_w_bar: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """Compute fully invested static Benchmark A weights `w_bar_i / e_bar` (or uniform `1/N`)."""
    e_sum = math.fsum(w_bar.get(sym, 0.0) for sym in symbols)
    if e_sum > 1e-12:
        raw = [max(0.0, float(w_bar.get(sym, 0.0))) / e_sum for sym in symbols]
    elif fallback_w_bar is not None:
        fb_sum = math.fsum(fallback_w_bar.get(sym, 0.0) for sym in symbols)
        if fb_sum > 1e-12:
            raw = [max(0.0, float(fallback_w_bar.get(sym, 0.0))) / fb_sum for sym in symbols]
        else:
            raw = [1.0 / len(symbols) for _ in symbols]
    else:
        raw = [1.0 / len(symbols) for _ in symbols]

    # Ensure floating sum never exceeds 1.0 (avoid `_validate_target_weights` 1.0 + 1e-9 edge).
    tot = math.fsum(raw)
    if tot > 1.0:
        scale = 1.0 / tot
        raw = [v * scale for v in raw]
        while sum(raw) > 1.0:
            raw = [v * (1.0 - 1e-15) for v in raw]
    else:
        pass
    return {sym: raw[i] for i, sym in enumerate(symbols)}


def compute_window_benchmarks(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    mats: _PrecomputedMarketMatrices,
    *,
    start_idx: int,
    end_idx: int,
    override_w_bar: Mapping[str, float] | None = None,
    fallback_bench_a_weights: Mapping[str, float] | None = None,
    include_uniform_tilt: bool = True,
) -> WindowBenchmarkMetrics:
    """Compute warm-started Benchmark B (`w_bar_i` + optional `defensive_asset`), Bench A, tilt."""
    symbols = spec.universe.symbols
    def_sym = spec.execution.defensive_asset
    acct_symbols = mats.symbols
    w_rows, _, _, _, _ = _applied_window_weights(mats, start_idx, end_idx)
    n_sess = len(w_rows)
    if override_w_bar is not None:
        w_bar_risky = {sym: float(override_w_bar.get(sym, 0.0)) for sym in symbols}
    else:
        w_bar_risky = {
            sym: math.fsum(row[i] for row in w_rows) / n_sess for i, sym in enumerate(symbols)
        }
    e_bar = math.fsum(w_bar_risky.values())
    if e_bar > 1.0:
        scale = 1.0 / e_bar
        w_bar_risky = {sym: val * scale for sym, val in w_bar_risky.items()}
        e_bar = math.fsum(w_bar_risky.values())
    else:
        pass

    w_bar = dict(w_bar_risky)
    if def_sym is not None:
        w_bar[def_sym] = max(0.0, 1.0 - e_bar)
    else:
        pass

    r_a_b, r_b_b, uc_b = _simulate_constant_benchmark_warm_started(
        spec,
        bundle,
        mats,
        start_idx=start_idx,
        end_idx=end_idx,
        weights=w_bar,
        bench_symbols=acct_symbols,
    )
    w_a = _normalize_weights_for_benchmark_a(symbols, w_bar_risky, fallback_bench_a_weights)
    r_a_a, r_b_a, _ = _simulate_constant_benchmark_warm_started(
        spec,
        bundle,
        mats,
        start_idx=start_idx,
        end_idx=end_idx,
        weights=w_a,
        bench_symbols=symbols,
    )

    cagr_b_a, ulcer_b_a, _, _ = _curve_drawdown_ulcer_cagr(r_a_b)
    cagr_b_b, ulcer_b_b, mdd_b_b, _ = _curve_drawdown_ulcer_cagr(r_b_b)
    cagr_a_b, ulcer_a_b, mdd_a_b, _ = _curve_drawdown_ulcer_cagr(r_b_a)

    tilt_pp: float | None = None
    if include_uniform_tilt and len(symbols) > 1:
        w_uni = {sym: e_bar / len(symbols) for sym in symbols}
        if def_sym is not None:
            w_uni[def_sym] = max(0.0, 1.0 - e_bar)
        else:
            pass
        _, r_b_uni, _ = _simulate_constant_benchmark_warm_started(
            spec,
            bundle,
            mats,
            start_idx=start_idx,
            end_idx=end_idx,
            weights=w_uni,
            bench_symbols=acct_symbols,
        )
        tilt_pp = (math.fsum(r_b_b[i] - r_b_uni[i] for i in range(n_sess)) / n_sess) * 252.0 * 100.0
    else:
        pass

    return WindowBenchmarkMetrics(
        start_date=mats.dates[start_idx],
        end_date=mats.dates[end_idx],
        n_sessions=n_sess,
        w_bar=w_bar,
        e_bar=e_bar,
        r_a_bench_b=r_a_b,
        r_b_bench_b=r_b_b,
        unit_cost_bench_b=uc_b,
        r_a_bench_a=r_a_a,
        r_b_bench_a=r_b_a,
        cagr_b_stage_a_pct=cagr_b_a,
        cagr_b_stage_b_pct=cagr_b_b,
        ulcer_b_stage_a_pct=ulcer_b_a,
        ulcer_b_stage_b_pct=ulcer_b_b,
        mdd_b_stage_b_frac=mdd_b_b,
        mdd_a_stage_b_frac=mdd_a_b,
        selection_tilt_ann_stage_b_pp=tilt_pp,
        cagr_a_stage_b_pct=cagr_a_b,
        ulcer_a_stage_b_pct=ulcer_a_b,
    )


# ---------------------------------------------------------------------------
# 5. Three Matched Nulls (N0: Stage A only, fixed Benchmark B, Besag–Clifford)
# ---------------------------------------------------------------------------


def _is_exceedance(stat_null: float | None, stat_obs: float) -> bool:
    if stat_null is None or not math.isfinite(stat_null):
        return True
    else:
        tol = 1e-12 * max(1.0, abs(stat_obs))
        return stat_null >= stat_obs - tol


def run_matched_nulls(
    spec: sp.StrategySpec,
    mats: _PrecomputedMarketMatrices,
    *,
    start_idx: int,
    end_idx: int,
    r_a_bench_b: Sequence[float],
    stat_obs: float | None,
    perm_seed: str,
    window_id: str = "dev",
    max_draws: int = NULL_MAX_DRAWS,
    stop_k: int = BESAG_CLIFFORD_STOP_K,
) -> tuple[tuple[NullTestResult, ...], float | None]:
    """Run applicable matched nulls on `[start_idx .. end_idx]` and return `(results, p_family)`."""
    w_rows, e_rows, w_pre, e_pre, g_id_pre = _applied_window_weights(mats, start_idx, end_idx)
    risky_e_rows = _applied_risky_exposures(mats, start_idx, end_idx)
    t_len = len(w_rows)
    rid_sl = mats.rid[start_idx : end_idx + 1]
    y_sl = mats.y_mat[start_idx : end_idx + 1]
    rcc_sl = mats.r_cc[start_idx : end_idx + 1]
    c_on_sl = mats.c_on[start_idx : end_idx + 1]

    bench_cagr_a: float | None = None
    bench_mr_a: float | None = None
    if spec.objective_enum == "drawdown":
        bench_cagr_a, _, _, bench_mr_a = _curve_drawdown_ulcer_cagr(r_a_bench_b)
    else:
        pass

    def _eval_perm(ws: Sequence[tuple[float, ...]], es: Sequence[float]) -> float | None:
        r_a_null = eval_stage_a_kernel(
            ws,
            es,
            fill_convention=mats.fill_convention,
            cash_yield=mats.cash_yield,
            rid_slice=rid_sl,
            y_slice=y_sl,
            rcc_slice=rcc_sl,
            c_on_slice=c_on_sl,
            w_pre=w_pre,
            e_pre=e_pre,
            g_id_pre=g_id_pre,
        )
        if r_a_null is None:
            return None
        else:
            return _primary_stat_from_returns(
                spec.objective_enum,
                r_a_null,
                r_a_bench_b,
                bench_mr=bench_mr_a,
                bench_cagr_pct=bench_cagr_a,
                bench_precomputed=True,
            )

    results: list[NullTestResult] = []

    # ---- Null 1: Circular Time-Shift (always applicable) ----
    valid_shifts = list(range(MIN_CIRCULAR_SHIFT_GAP, t_len - MIN_CIRCULAR_SHIFT_GAP + 1))
    if stat_obs is None or not math.isfinite(stat_obs):
        results.append(
            NullTestResult(
                null_id="circular_shift",
                applicable=True,
                status="degenerate_observed",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=min(len(valid_shifts), max_draws),
                early_stopped=False,
                sub_seed=None,
                note="valid and conservative (degenerate observed statistic)",
            )
        )
    elif not valid_shifts:
        results.append(
            NullTestResult(
                null_id="circular_shift",
                applicable=True,
                status="insufficient_dev",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=0,
                early_stopped=False,
                sub_seed=None,
                note="valid and conservative (T_W < 504, zero valid circular shifts)",
            )
        )
    else:
        seed_int, sub_hex = derive_sub_seed(perm_seed, "circular_shift", window_id)
        rng = random.Random(seed_int)
        b_max = min(len(valid_shifts), max_draws)
        chosen_shifts = rng.sample(valid_shifts, b_max)
        exc = 0
        draws = 0
        stopped = False
        for shift in chosen_shifts:
            draws += 1
            ws = w_rows[shift:] + w_rows[:shift]
            es = e_rows[shift:] + e_rows[:shift]
            s_null = _eval_perm(ws, es)
            if _is_exceedance(s_null, stat_obs):
                exc += 1
                if exc >= stop_k:
                    stopped = True
                    break
                else:
                    pass
            else:
                pass
        p_val = (exc + 1.0) / (draws + 1.0)
        results.append(
            NullTestResult(
                null_id="circular_shift",
                applicable=True,
                status="evaluated",
                p_value=p_val,
                stat_obs=stat_obs,
                exceedances=exc,
                n_draws=draws,
                b_max=b_max,
                early_stopped=stopped,
                sub_seed=sub_hex,
                note="valid and conservative (Besag-Clifford sequential stopping, |s| >= 252)",
            )
        )

    # ---- Null 2: Spell-Shuffle (iff `spec.exposure_is_discrete_ladder`) ----
    if not spec.exposure_is_discrete_ladder:
        results.append(
            NullTestResult(
                null_id="spell_shuffle",
                applicable=False,
                status="not_applicable",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=0,
                early_stopped=False,
                sub_seed=None,
                note="not_applicable (requires N == 1 and single_asset discrete ladder)",
            )
        )
    elif stat_obs is None or not math.isfinite(stat_obs):
        results.append(
            NullTestResult(
                null_id="spell_shuffle",
                applicable=True,
                status="degenerate_observed",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=max_draws,
                early_stopped=False,
                sub_seed=None,
                note="valid and conservative (degenerate observed statistic)",
            )
        )
    else:
        # Decompose into maximal constant (level_row, length) runs by risky exposure.
        spells: list[tuple[tuple[float, ...], float, int]] = []
        cur_row = w_rows[0]
        cur_exp = e_rows[0]
        cur_risky_exp = risky_e_rows[0]
        cur_len = 1
        for idx in range(1, t_len):
            if abs(risky_e_rows[idx] - cur_risky_exp) <= 1e-12:
                cur_len += 1
            else:
                spells.append((cur_row, cur_exp, cur_len))
                cur_row = w_rows[idx]
                cur_exp = e_rows[idx]
                cur_risky_exp = risky_e_rows[idx]
                cur_len = 1
        spells.append((cur_row, cur_exp, cur_len))

        seed_int, sub_hex = derive_sub_seed(perm_seed, "spell_shuffle", window_id)
        rng = random.Random(seed_int)
        exc = 0
        draws = 0
        stopped = False
        work_spells = list(spells)
        for _ in range(max_draws):
            draws += 1
            rng.shuffle(work_spells)
            ws_list: list[tuple[float, ...]] = []
            es_list: list[float] = []
            for s_row, s_exp, s_len in work_spells:
                ws_list.extend([s_row] * s_len)
                es_list.extend([s_exp] * s_len)
            s_null = _eval_perm(ws_list, es_list)
            if _is_exceedance(s_null, stat_obs):
                exc += 1
                if exc >= stop_k:
                    stopped = True
                    break
                else:
                    pass
            else:
                pass
        p_val = (exc + 1.0) / (draws + 1.0)
        results.append(
            NullTestResult(
                null_id="spell_shuffle",
                applicable=True,
                status="evaluated",
                p_value=p_val,
                stat_obs=stat_obs,
                exceedances=exc,
                n_draws=draws,
                b_max=max_draws,
                early_stopped=stopped,
                sub_seed=sub_hex,
                note="valid and conservative (maximal (level, length) spell Fisher-Yates shuffle)",
            )
        )

    # ---- Null 3: `dip_buy` Deployment Relocation (Stars-and-Bars) ----
    if spec.objective_enum != "dip_buy":
        results.append(
            NullTestResult(
                null_id="deployment_relocation",
                applicable=False,
                status="not_applicable",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=0,
                early_stopped=False,
                sub_seed=None,
                note="not_applicable (objective_enum != 'dip_buy')",
            )
        )
    elif stat_obs is None or not math.isfinite(stat_obs):
        results.append(
            NullTestResult(
                null_id="deployment_relocation",
                applicable=True,
                status="degenerate_observed",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=max_draws,
                early_stopped=False,
                sub_seed=None,
                note="valid and conservative (degenerate observed statistic)",
            )
        )
    else:
        _, ep_spans = extract_dip_buy_episodes(risky_e_rows)
        k_eps = len(ep_spans)
        if k_eps < MIN_DIP_BUY_EPISODES:
            results.append(
                NullTestResult(
                    null_id="deployment_relocation",
                    applicable=True,
                    status="insufficient_dev",
                    p_value=None,
                    stat_obs=stat_obs,
                    exceedances=0,
                    n_draws=0,
                    b_max=max_draws,
                    early_stopped=False,
                    sub_seed=None,
                    note=(
                        f"insufficient_dev (dip_buy episodes K={k_eps} < {MIN_DIP_BUY_EPISODES})"
                    ),
                )
            )
        else:
            ep_w_blocks = [w_rows[s:e] for s, e in ep_spans]
            ep_e_blocks = [e_rows[s:e] for s, e in ep_spans]
            in_ep_mask = [False] * t_len
            for s, e in ep_spans:
                for idx in range(s, e):
                    in_ep_mask[idx] = True
            base_w = [w_rows[idx] for idx in range(t_len) if not in_ep_mask[idx]]
            base_e = [e_rows[idx] for idx in range(t_len) if not in_ep_mask[idx]]
            m_base = len(base_w)
            free_slots = m_base - (k_eps - 1)  # Always >= 0 since episodes are maximal runs.

            seed_int, sub_hex = derive_sub_seed(perm_seed, "deployment_relocation", window_id)
            rng = random.Random(seed_int)
            ep_order = list(range(k_eps))
            exc = 0
            draws = 0
            stopped = False
            universe_size = free_slots + k_eps

            for _ in range(max_draws):
                draws += 1
                rng.shuffle(ep_order)
                bars = sorted(rng.sample(range(universe_size), k_eps))
                ws_list = []
                es_list = []
                b_cursor = 0
                prev_bar = -1
                for j in range(k_eps):
                    g_free = bars[j] - prev_bar - 1
                    gap = g_free if j == 0 else g_free + 1
                    if gap > 0:
                        ws_list.extend(base_w[b_cursor : b_cursor + gap])
                        es_list.extend(base_e[b_cursor : b_cursor + gap])
                        b_cursor += gap
                    else:
                        pass
                    ep_id = ep_order[j]
                    ws_list.extend(ep_w_blocks[ep_id])
                    es_list.extend(ep_e_blocks[ep_id])
                    prev_bar = bars[j]
                tail_gap = (universe_size - 1) - prev_bar
                if tail_gap > 0:
                    ws_list.extend(base_w[b_cursor : b_cursor + tail_gap])
                    es_list.extend(base_e[b_cursor : b_cursor + tail_gap])
                else:
                    pass

                s_null = _eval_perm(ws_list, es_list)
                if _is_exceedance(s_null, stat_obs):
                    exc += 1
                    if exc >= stop_k:
                        stopped = True
                        break
                    else:
                        pass
                else:
                    pass

            p_val = (exc + 1.0) / (draws + 1.0)
            results.append(
                NullTestResult(
                    null_id="deployment_relocation",
                    applicable=True,
                    status="evaluated",
                    p_value=p_val,
                    stat_obs=stat_obs,
                    exceedances=exc,
                    n_draws=draws,
                    b_max=max_draws,
                    early_stopped=stopped,
                    sub_seed=sub_hex,
                    note="valid and conservative (Stars-and-Bars non-overlapping relocation)",
                )
            )

    applicable = [r for r in results if r.applicable]
    if not applicable or any(r.p_value is None for r in applicable):
        p_family: float | None = None
    else:
        p_family = max(float(r.p_value) for r in applicable if r.p_value is not None)
    return tuple(results), p_family


# ---------------------------------------------------------------------------
# 6. 3-fold Purged WF, 4-window LOCO, ±20% Parameter Plateau, 6-window Anatomy
# ---------------------------------------------------------------------------


def evaluate_purged_walk_forward(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    *,
    dev_start_idx: int,
    dev_end_idx: int,
    oos_start_idx: int | None,
) -> StrategyWalkForwardResult:
    """3-fold chronological purged sub-period stability split (`>= 2/3` pass; `na` != pass)."""
    t_dev = dev_end_idx - dev_start_idx + 1
    emb = sp.effective_embargo_sessions(spec)
    folds: list[WalkForwardFoldResult] = []
    passed_count = 0

    for fold_idx in range(3):
        raw_s = (fold_idx * t_dev) // 3
        raw_e = ((fold_idx + 1) * t_dev) // 3
        eff_s = raw_s + emb if fold_idx > 0 else raw_s
        n_sess = raw_e - eff_s
        if n_sess < MIN_HAC_SESSIONS:
            g_s = dev_start_idx + eff_s
            g_e = dev_start_idx + raw_e - 1
            s_date = mats.dates[g_s] if 0 <= g_s < len(mats.dates) and n_sess > 0 else None
            e_date = mats.dates[g_e] if 0 <= g_e < len(mats.dates) and n_sess > 0 else None
            folds.append(
                WalkForwardFoldResult(
                    fold_index=fold_idx + 1,
                    start_date=s_date,
                    end_date=e_date,
                    n_sessions=max(0, n_sess),
                    e_bar=None,
                    stat_stage_a=None,
                    delta_ulcer_stage_b_pct=None,
                    status="na",
                )
            )
            continue
        else:
            pass

        g_s = dev_start_idx + eff_s
        g_e = dev_start_idx + raw_e - 1
        bench = compute_window_benchmarks(
            spec,
            bundle,
            mats,
            start_idx=g_s,
            end_idx=g_e,
            include_uniform_tilt=False,
        )
        r_a_strat = [backtest.days[k].r_stage_a for k in range(g_s, g_e + 1)]
        r_b_strat = [backtest.days[k].r_stage_b for k in range(g_s, g_e + 1)]
        stat_a = _primary_stat_from_returns(
            spec.objective_enum,
            r_a_strat,
            bench.r_a_bench_b,
        )
        cagr_s_a, ulcer_s_a, _, _ = _curve_drawdown_ulcer_cagr(r_a_strat)
        cagr_s_b, ulcer_s_b, _, _ = _curve_drawdown_ulcer_cagr(r_b_strat)
        delta_ulcer: float | None = None
        if bench.ulcer_b_stage_b_pct is not None and ulcer_s_b is not None:
            delta_ulcer = bench.ulcer_b_stage_b_pct - ulcer_s_b
        else:
            pass

        fold_note: str | None = None
        if (
            spec.objective_enum == "drawdown"
            and stat_a is None
            and bench.cagr_b_stage_a_pct is not None
            and bench.cagr_b_stage_a_pct <= 0.0
        ):
            # G2: Bear-fold strict Pareto dominance when Benchmark B CAGR <= 0.
            fold_note = "bear_pareto_dominance"
            if (
                cagr_s_a is not None
                and ulcer_s_a is not None
                and bench.ulcer_b_stage_a_pct is not None
                and cagr_s_b is not None
                and ulcer_s_b is not None
                and bench.cagr_b_stage_b_pct is not None
                and bench.ulcer_b_stage_b_pct is not None
                and cagr_s_a > bench.cagr_b_stage_a_pct
                and ulcer_s_a < bench.ulcer_b_stage_a_pct
                and cagr_s_b > bench.cagr_b_stage_b_pct
                and ulcer_s_b < bench.ulcer_b_stage_b_pct
            ):
                f_status: verify_core.FoldStatus = "pass"
                passed_count += 1
            else:
                f_status = "fail"
        elif stat_a is None:
            f_status = "na"
        elif spec.objective_enum == "drawdown":
            if stat_a > 0.0 and delta_ulcer is not None and delta_ulcer > 0.0:
                f_status = "pass"
                passed_count += 1
            else:
                f_status = "fail"
        else:
            if stat_a > 0.0:
                f_status = "pass"
                passed_count += 1
            else:
                f_status = "fail"

        folds.append(
            WalkForwardFoldResult(
                fold_index=fold_idx + 1,
                start_date=mats.dates[g_s],
                end_date=mats.dates[g_e],
                n_sessions=n_sess,
                e_bar=bench.e_bar,
                stat_stage_a=stat_a,
                delta_ulcer_stage_b_pct=delta_ulcer,
                status=f_status,
                fold_note=fold_note,
            )
        )

    cross_boundary: bool | None = None
    if oos_start_idx is not None and oos_start_idx > dev_end_idx:
        cross_boundary = False
        for sym in spec.universe.symbols:
            if all(
                backtest.days[k].decision.target_weights.get(sym, 0.0) > 0.0
                for k in range(dev_end_idx, oos_start_idx)
            ):
                cross_boundary = True
                break
            else:
                pass
    else:
        pass

    return StrategyWalkForwardResult(
        folds=tuple(folds),
        passed_folds=passed_count,
        embargo_sessions=emb,
        cross_boundary_holding=cross_boundary,
        passed=(passed_count >= 2),
        note="固定声明式参数单遍切片分期稳定性（非参数重拟合样本外）",
    )


def _count_crises_with_mdd_reduction(
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    all_dev_indices: Sequence[int],
    w_all: Sequence[tuple[float, ...]],
    n_syms: int,
    crisis_anatomy: Sequence[CrisisAnatomyRow] | None,
) -> int:
    """Count distinct historical crises where strategy reduced MaxDD (`delta_mdd > 0`, G4)."""
    if crisis_anatomy is not None:
        count = 0
        for row in crisis_anatomy:
            if (
                not row.covered
                or row.less_dd_pp is None
                or row.less_dd_pp <= 0.0
                or (row.less_dd_vs_dev_b_pp is not None and row.less_dd_vs_dev_b_pp <= 0.0)
            ):
                continue
            else:
                count += 1
        return count
    else:
        n_dev = len(w_all)
        if n_dev == 0:
            return 0
        else:
            pass
        w_bar_dev = tuple(
            math.fsum(w_all[p][i] for p in range(n_dev)) / n_dev for i in range(n_syms)
        )
        count = 0
        for _, c_start, c_end in STRATEGY_CRISIS_ANATOMY_WINDOWS:
            c_idx = [g for g in all_dev_indices if c_start <= mats.dates[g] <= c_end]
            if len(c_idx) < 2:
                continue
            else:
                pass
            r_a_s_c = [backtest.days[g].r_stage_a for g in c_idx]
            r_a_b_c = _eval_constant_row_stage_a_for_indices(w_bar_dev, c_idx, mats)
            if r_a_b_c is None:
                continue
            else:
                pass
            _, _, mdd_s, _ = _curve_drawdown_ulcer_cagr(r_a_s_c)
            _, _, mdd_b, _ = _curve_drawdown_ulcer_cagr(r_a_b_c)
            if mdd_b - mdd_s > 0.0:
                count += 1
            else:
                pass
        return count


def evaluate_strategy_loco(
    spec: sp.StrategySpec,
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    *,
    dev_start_idx: int,
    dev_end_idx: int,
    crisis_anatomy: Sequence[CrisisAnatomyRow] | None = None,
) -> StrategyLocoResult:
    """4-window gap-safe Leave-One-Crisis-Out over `verify_core.CRISIS_WINDOWS` (G4).

    - Splits remaining sessions into contiguous segments `[seg_before, seg_after]` so Bartlett
      HAC lag-`k` autocovariances and Ulcer high-water marks NEVER cross excised crisis gaps.
    - For `drawdown`: verifies crisis-insurance non-degradation outside each deleted crisis
      (`cagr_giveup_rem_pp <= 1.50` AND `ulcer_strat_rem <= ulcer_b_rem * 1.05`) PLUS MaxDD
      reduction (`delta_mdd > 0`) in `>= 2` distinct historical crises.
    - For `risk_adjusted` / `dip_buy`: requires strictly positive gap-safe remaining primary stat.
    """
    all_dev_indices = list(range(dev_start_idx, dev_end_idx + 1))
    w_all, _, _, _, _ = _applied_window_weights(mats, dev_start_idx, dev_end_idx)
    n_syms = len(mats.symbols)

    crises: list[LocoCrisisResult] = []
    covered_count = 0
    failed_keys: list[str] = []

    for c_key, c_start, c_end in verify_core.CRISIS_WINDOWS:
        rem_pos: list[int] = []
        rem_global: list[int] = []
        removed = 0
        for pos, g_idx in enumerate(all_dev_indices):
            d_str = mats.dates[g_idx]
            if c_start <= d_str <= c_end:
                removed += 1
            else:
                rem_pos.append(pos)
                rem_global.append(g_idx)

        if removed == 0:
            crises.append(
                LocoCrisisResult(
                    crisis_key=c_key,
                    start_date=c_start,
                    end_date=c_end,
                    covered=False,
                    removed_sessions=0,
                    remaining_sessions=len(all_dev_indices),
                    stat_remaining=None,
                    status="na",
                )
            )
            continue
        else:
            pass

        covered_count += 1
        n_rem = len(rem_global)
        if n_rem < MIN_HAC_SESSIONS:
            failed_keys.append(c_key)
            crises.append(
                LocoCrisisResult(
                    crisis_key=c_key,
                    start_date=c_start,
                    end_date=c_end,
                    covered=True,
                    removed_sessions=removed,
                    remaining_sessions=n_rem,
                    stat_remaining=None,
                    status="fail",
                )
            )
            continue
        else:
            pass

        w_bar_rem = tuple(
            math.fsum(w_all[pos][i] for pos in rem_pos) / n_rem for i in range(n_syms)
        )
        r_a_b_rem = _eval_constant_row_stage_a_for_indices(w_bar_rem, rem_global, mats)
        r_a_s_rem = [backtest.days[g_idx].r_stage_a for g_idx in rem_global]
        seg_spans = _split_contiguous_runs(rem_global)

        cagr_giveup_rem_pp: float | None = None
        ulcer_ratio_rem: float | None = None
        if r_a_b_rem is None:
            s_rem: float | None = None
            c_passed = False
        elif spec.objective_enum == "risk_adjusted":
            d_segs = [
                [r_a_s_rem[p] - r_a_b_rem[p] for p in range(s_p, e_p)] for s_p, e_p in seg_spans
            ]
            s_rem = compute_hac_sharpe_segmented(d_segs)
            c_passed = s_rem is not None and s_rem > 0.0
        elif spec.objective_enum == "dip_buy":
            s_rem = 252.0 * (math.fsum(r_a_s_rem[i] - r_a_b_rem[i] for i in range(n_rem)) / n_rem)
            c_passed = s_rem is not None and s_rem > 0.0
        else:
            s_segs = [r_a_s_rem[s_p:e_p] for s_p, e_p in seg_spans]
            b_segs = [r_a_b_rem[s_p:e_p] for s_p, e_p in seg_spans]
            cagr_s_rem, ulcer_s_rem, mr_s_rem = _segmented_ulcer_cagr(s_segs)
            cagr_b_rem, ulcer_b_rem, mr_b_rem = _segmented_ulcer_cagr(b_segs)
            if (
                cagr_b_rem is not None
                and cagr_b_rem > 0.0
                and mr_s_rem is not None
                and mr_b_rem is not None
            ):
                s_rem = mr_s_rem - mr_b_rem
            else:
                s_rem = None
            if cagr_b_rem is not None and cagr_s_rem is not None:
                cagr_giveup_rem_pp = cagr_b_rem - cagr_s_rem
            else:
                pass
            if ulcer_s_rem is not None and ulcer_b_rem is not None:
                if ulcer_b_rem > 1e-12:
                    ulcer_ratio_rem = ulcer_s_rem / ulcer_b_rem
                elif ulcer_s_rem <= 1e-12:
                    ulcer_ratio_rem = 1.0
                else:
                    ulcer_ratio_rem = None
            else:
                pass
            c_passed = (
                cagr_giveup_rem_pp is not None
                and cagr_giveup_rem_pp <= LOCO_DRAWDOWN_MAX_CAGR_GIVEUP_PP + 1e-12
                and ulcer_s_rem is not None
                and ulcer_b_rem is not None
                and ulcer_s_rem <= ulcer_b_rem * LOCO_DRAWDOWN_ULCER_RATIO_CAP + 1e-12
            )

        if c_passed:
            c_status: verify_core.CrisisStatus = "pass"
        else:
            c_status = "fail"
            failed_keys.append(c_key)

        crises.append(
            LocoCrisisResult(
                crisis_key=c_key,
                start_date=c_start,
                end_date=c_end,
                covered=True,
                removed_sessions=removed,
                remaining_sessions=n_rem,
                stat_remaining=s_rem,
                status=c_status,
                cagr_giveup_rem_pp=cagr_giveup_rem_pp,
                ulcer_ratio_rem=ulcer_ratio_rem,
            )
        )

    crises_mdd_reduced: int | None = None
    if spec.objective_enum == "drawdown":
        crises_mdd_reduced = _count_crises_with_mdd_reduction(
            backtest, mats, all_dev_indices, w_all, n_syms, crisis_anatomy
        )
    else:
        pass

    if covered_count == 0:
        return StrategyLocoResult(
            crises=tuple(crises),
            covered_crises=0,
            passed=False,
            reason="Dev 区间未覆盖任何固定危机窗口，无法验证危机剔除稳健性",
            crises_with_mdd_reduction=crises_mdd_reduced,
        )
    elif failed_keys:
        if spec.objective_enum == "drawdown":
            fail_msg = (
                f"剔除危机窗口（{'、'.join(failed_keys)}）后非危机段退化超限"
                f"（需 CAGR 放弃 <= {LOCO_DRAWDOWN_MAX_CAGR_GIVEUP_PP:.2f}pp 且 "
                f"Ulcer <= {LOCO_DRAWDOWN_ULCER_RATIO_CAP:.2f}x）"
            )
        else:
            fail_msg = f"剔除危机窗口（{'、'.join(failed_keys)}）后主指标非正或退化"
        return StrategyLocoResult(
            crises=tuple(crises),
            covered_crises=covered_count,
            passed=False,
            reason=fail_msg,
            crises_with_mdd_reduction=crises_mdd_reduced,
        )
    elif (
        spec.objective_enum == "drawdown"
        and crises_mdd_reduced is not None
        and crises_mdd_reduced < LOCO_DRAWDOWN_MIN_CRISES_REDUCED
    ):
        return StrategyLocoResult(
            crises=tuple(crises),
            covered_crises=covered_count,
            passed=False,
            reason=(
                f"drawdown 策略仅在 {crises_mdd_reduced} 轮历史危机中降低最大回撤"
                f"（需 >= {LOCO_DRAWDOWN_MIN_CRISES_REDUCED} 轮，防止单次危机巧合）"
            ),
            crises_with_mdd_reduction=crises_mdd_reduced,
        )
    else:
        return StrategyLocoResult(
            crises=tuple(crises),
            covered_crises=covered_count,
            passed=True,
            reason=None,
            crises_with_mdd_reduction=crises_mdd_reduced,
        )


def _update_signal_node_by_tokens(
    node: sp.SignalNode,
    tokens: Sequence[str],
    new_value: int | float,
) -> sp.SignalNode:
    if len(tokens) == 1:
        field_name = tokens[0]
        if not isinstance(node, sp.PrimitiveNode):
            raise ValueError(f"expected PrimitiveNode for leaf field {field_name!r}")
        elif field_name == "threshold":
            rounded = round(float(new_value), sp.MAX_SERIES_THRESHOLD_DECIMALS)
            if rounded == 0.0:
                rounded = 0.0
            else:
                pass
            return replace(node, threshold=rounded)
        else:
            return replace(node, **{field_name: new_value})
    else:
        head = tokens[0]
        if not (head.startswith("children[") and head.endswith("]")):
            raise ValueError(f"unexpected signal path segment: {head!r}")
        else:
            pass
        if not isinstance(node, sp.CombineNode):
            raise ValueError(f"expected CombineNode for segment {head!r}")
        else:
            pass
        idx = int(head[len("children[") : -1])
        updated_child = _update_signal_node_by_tokens(node.children[idx], tokens[1:], new_value)
        new_children = tuple(
            updated_child if i == idx else ch for i, ch in enumerate(node.children)
        )
        return replace(node, children=new_children)


def apply_perturbed_param(
    spec: sp.StrategySpec,
    param_path: str,
    new_value: int | float,
) -> sp.StrategySpec:
    """Return a copy of `spec` with one `sp.perturbable_params` numeric leaf updated."""
    parts = param_path.split(".")
    section = parts[0]
    if section == "regime":
        sub = parts[1]
        if sub == "signal":
            if spec.regime.signal is None:
                raise ValueError("regime.signal is None")
            else:
                new_sig = _update_signal_node_by_tokens(spec.regime.signal, parts[2:], new_value)
                return replace(spec, regime=replace(spec.regime, signal=new_sig))
        elif sub.startswith("votes[") and sub.endswith("]"):
            v_idx = int(sub[len("votes[") : -1])
            new_vote = _update_signal_node_by_tokens(spec.regime.votes[v_idx], parts[2:], new_value)
            new_votes = tuple(
                new_vote if i == v_idx else v for i, v in enumerate(spec.regime.votes)
            )
            return replace(spec, regime=replace(spec.regime, votes=new_votes))
        else:
            raise ValueError(f"unsupported regime path: {param_path!r}")
    elif section == "selection":
        if parts[1] == "filter_signal":
            if spec.selection.filter_signal is None:
                raise ValueError("selection.filter_signal is None")
            else:
                new_flt = _update_signal_node_by_tokens(
                    spec.selection.filter_signal, parts[2:], new_value
                )
                return replace(spec, selection=replace(spec.selection, filter_signal=new_flt))
        else:
            return replace(spec, selection=replace(spec.selection, **{parts[1]: new_value}))
    elif section == "sizing":
        return replace(spec, sizing=replace(spec.sizing, **{parts[1]: new_value}))
    elif section == "stops":
        return replace(spec, stops=replace(spec.stops, **{parts[1]: new_value}))
    elif section == "execution":
        return replace(spec, execution=replace(spec.execution, **{parts[1]: new_value}))
    else:
        raise ValueError(f"unsupported perturbable path: {param_path!r}")


def _score_stage_a_from_common_start(
    spec: sp.StrategySpec,
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    common_start_date: str,
) -> float | None:
    """Compute Stage A primary stat strictly over `[common_start_date .. end]` (G3)."""
    n_days = len(mats.dates)
    if n_days < 3:
        return None
    else:
        pass
    start_idx: int | None = None
    for idx in range(2, n_days):
        if mats.dates[idx] >= common_start_date:
            start_idx = idx
            break
        else:
            pass
    if start_idx is None:
        return None
    else:
        pass
    end_idx = n_days - 1
    w_rows, _, _, _, _ = _applied_window_weights(mats, start_idx, end_idx)
    n_p = len(w_rows)
    w_bar = tuple(math.fsum(row[i] for row in w_rows) / n_p for i in range(len(mats.symbols)))
    idx_range = list(range(start_idx, end_idx + 1))
    r_a_b = _eval_constant_row_stage_a_for_indices(w_bar, idx_range, mats)
    if r_a_b is None:
        return None
    else:
        r_a_s = [backtest.days[k].r_stage_a for k in idx_range]
        return _primary_stat_from_returns(spec.objective_enum, r_a_s, r_a_b)


def evaluate_plateau_distribution(
    ratios: Sequence[float | None],
) -> tuple[bool, float | None, float | None, float | None, str | None]:
    """Evaluate G3 distribution-level plateau robustness over variant retention ratios.

    Criteria:
    - Zero degenerate (`None` / non-finite) variants
    - `median_retention >= 0.60`
    - `pass_fraction_40 >= 0.75`
    - `worst_retention >= -0.10` (tightened to `>= 0.50` when `len(ratios) <= 2` so 1-param
      strategies cannot slip through trivially)
    """
    m = len(ratios)
    if m == 0:
        return False, None, None, None, "无有效扰动变体"
    else:
        pass
    finite = sorted(r for r in ratios if r is not None and math.isfinite(r))
    any_degenerate = len(finite) < m
    pass_frac_40 = sum(1 for r in finite if r >= PLATEAU_VARIANT_RETENTION_FLOOR - 1e-12) / m
    if finite:
        mid = len(finite) // 2
        median_ret: float | None = (
            finite[mid] if len(finite) % 2 == 1 else 0.5 * (finite[mid - 1] + finite[mid])
        )
        worst_ret: float | None = finite[0]
    else:
        median_ret = None
        worst_ret = None

    if any_degenerate or median_ret is None or worst_ret is None:
        return (
            False,
            median_ret,
            pass_frac_40,
            worst_ret,
            "存在退化或无法计算的 ±20% 参数扰动变体",
        )
    else:
        pass

    worst_floor = PLATEAU_SMALL_N_MIN_RETENTION if m <= 2 else PLATEAU_WORST_RETENTION_FLOOR
    med_ok = median_ret >= PLATEAU_MEDIAN_RETENTION_MIN - 1e-12
    frac_ok = pass_frac_40 >= PLATEAU_PASS_FRACTION_MIN - 1e-12
    worst_ok = worst_ret >= worst_floor - 1e-12
    passed = med_ok and frac_ok and worst_ok
    if passed:
        return True, median_ret, pass_frac_40, worst_ret, None
    else:
        reasons: list[str] = []
        if not med_ok:
            reasons.append(f"中位保留率 {median_ret:.2f} < {PLATEAU_MEDIAN_RETENTION_MIN:.2f}")
        else:
            pass
        if not frac_ok:
            reasons.append(f"40% 保留通过比例 {pass_frac_40:.2f} < {PLATEAU_PASS_FRACTION_MIN:.2f}")
        else:
            pass
        if not worst_ok:
            reasons.append(f"最差变体保留率 {worst_ret:.2f} < {worst_floor:.2f}")
        else:
            pass
        return False, median_ret, pass_frac_40, worst_ret, "；".join(reasons)


def evaluate_strategy_plateau(
    spec: sp.StrategySpec,
    dev_bundle: eng.MarketDataBundle,
    *,
    dev_end_date: str,
    base_stat: float | None,
    base_backtest: eng.StrategyBacktestResult | None = None,
    base_mats: _PrecomputedMarketMatrices | None = None,
) -> StrategyPlateauResult:
    """Common-window distribution-level `±20%` numeric parameter plateau check (G3)."""
    params = sp.perturbable_params(spec)
    if not params:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="无数值可扰动参数",
        )
    else:
        pass
    if base_stat is None or not math.isfinite(base_stat) or base_stat <= 0.0:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="基准主指标非正或退化，跳过参数高原检验",
        )
    else:
        pass

    eff_base_bt = (
        base_backtest
        if base_backtest is not None
        else eng.run_strategy_backtest(spec, dev_bundle, as_of=dev_end_date)
    )
    eff_base_mats = (
        base_mats
        if base_mats is not None
        else _build_market_matrices(spec, dev_bundle, eff_base_bt)
    )
    if len(eff_base_mats.dates) < 3:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="基准公共窗口交易日不足",
        )
    else:
        pass

    # Phase 1: run all unique ±20% variants to determine exact common scored start `t0_common`.
    pending: list[
        tuple[
            sp.PerturbableParam,
            Literal["minus_20", "plus_20"],
            int | float,
            sp.StrategySpec | None,
            eng.StrategyBacktestResult | None,
            _PrecomputedMarketMatrices | None,
        ]
    ] = []
    seen_hashes: set[str] = {spec.spec_hash()}
    common_start_date = eff_base_mats.dates[2]

    for param in params:
        candidates: tuple[tuple[Literal["minus_20", "plus_20"], int | float], ...] = (
            ("minus_20", param.minus_20_value),
            ("plus_20", param.plus_20_value),
        )
        for direction, new_val in candidates:
            if new_val == param.base_value:
                continue
            else:
                pass
            try:
                raw_pert = apply_perturbed_param(spec, param.path, new_val)
                pert_payload = {
                    **sp.semantic_spec_dict(raw_pert),
                    "name": spec.name,
                    "description": spec.description,
                    "category": spec.category,
                }
                pert_spec = sp.parse_strategy_spec(pert_payload)
                pert_hash = pert_spec.spec_hash()
                if pert_hash in seen_hashes:
                    continue
                else:
                    seen_hashes.add(pert_hash)
                pert_bt = eng.run_strategy_backtest(pert_spec, dev_bundle, as_of=dev_end_date)
                pert_mats = _build_market_matrices(pert_spec, dev_bundle, pert_bt)
                if len(pert_mats.dates) >= 3 and pert_mats.dates[2] > common_start_date:
                    common_start_date = pert_mats.dates[2]
                else:
                    pass
                pending.append((param, direction, new_val, pert_spec, pert_bt, pert_mats))
            except (ValueError, sp.StrategySpecError):
                pending.append((param, direction, new_val, None, None, None))

    if not pending:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="所有 ±20% 扰动在边界截断后与原参数重合",
            common_start_date=common_start_date,
        )
    else:
        pass

    # Phase 2: score base AND every variant over the exact same `[common_start_date .. dev_end]`.
    base_stat_common = _score_stage_a_from_common_start(
        spec, eff_base_bt, eff_base_mats, common_start_date
    )
    if base_stat_common is None or not math.isfinite(base_stat_common) or base_stat_common <= 0.0:
        fail_variants = tuple(
            PlateauVariantResult(
                param_path=param.path,
                direction=direction,
                base_value=param.base_value,
                perturbed_value=new_val,
                stat_stage_a=None,
                retention_ratio=None,
                passed=False,
            )
            for param, direction, new_val, _, _, _ in pending
        )
        return StrategyPlateauResult(
            status="fail",
            base_stat=base_stat_common,
            min_retention_ratio=None,
            variants=fail_variants,
            reason="公共计分窗口基准主指标非正或退化",
            median_retention=None,
            pass_fraction_40=0.0,
            worst_retention=None,
            common_start_date=common_start_date,
        )
    else:
        pass

    per_var_floor = (
        PLATEAU_SMALL_N_MIN_RETENTION if len(pending) <= 2 else PLATEAU_VARIANT_RETENTION_FLOOR
    )
    variants: list[PlateauVariantResult] = []
    ratios: list[float | None] = []
    for param, direction, new_val, pert_spec, pert_bt, pert_mats in pending:
        if pert_spec is None or pert_bt is None or pert_mats is None:
            s_var: float | None = None
        else:
            s_var = _score_stage_a_from_common_start(
                pert_spec, pert_bt, pert_mats, common_start_date
            )
        if s_var is None or not math.isfinite(s_var):
            ratio: float | None = None
            v_pass = False
        else:
            ratio = s_var / base_stat_common
            v_pass = ratio >= per_var_floor - 1e-12
        ratios.append(ratio)
        variants.append(
            PlateauVariantResult(
                param_path=param.path,
                direction=direction,
                base_value=param.base_value,
                perturbed_value=new_val,
                stat_stage_a=s_var,
                retention_ratio=ratio,
                passed=v_pass,
            )
        )

    dist_pass, median_ret, pass_frac_40, worst_ret, fail_reason = evaluate_plateau_distribution(
        ratios
    )
    return StrategyPlateauResult(
        status="pass" if dist_pass else "fail",
        base_stat=base_stat_common,
        min_retention_ratio=worst_ret,
        variants=tuple(variants),
        reason=fail_reason,
        median_retention=median_ret,
        pass_fraction_40=pass_frac_40,
        worst_retention=worst_ret,
        common_start_date=common_start_date,
    )


def evaluate_crisis_anatomy(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    *,
    dev_w_bar: Mapping[str, float],
    dev_e_bar: float,
    data_tier: tr.DataTier,
) -> tuple[CrisisAnatomyRow, ...]:
    """Build Stage B 6-window Crisis Anatomy table with ZigZag 10% `n_bear_episodes`."""
    days = backtest.days
    m_len = len(days)
    synthetic_flag = data_tier == "synthetic_tr"

    # Compute full-timeline Benchmark A & Dev-w_bar Benchmark B Stage B returns (from index 2..M-1).
    zigzag_troughs_global: set[int] = set()
    r_b_dev_b_full: tuple[float, ...] | None = None
    if m_len >= 4:
        w_a_full = _normalize_weights_for_benchmark_a(spec.universe.symbols, dev_w_bar)
        _, r_b_a_full, _ = _simulate_constant_benchmark_warm_started(
            spec,
            bundle,
            mats,
            start_idx=2,
            end_idx=m_len - 1,
            weights=w_a_full,
            bench_symbols=spec.universe.symbols,
        )
        _, r_b_dev_b_full, _ = _simulate_constant_benchmark_warm_started(
            spec,
            bundle,
            mats,
            start_idx=2,
            end_idx=m_len - 1,
            weights=dev_w_bar,
            bench_symbols=mats.symbols,
        )
        eq_a = [1.0]
        cur = 1.0
        for r in r_b_a_full:
            cur *= 1.0 + r
            eq_a.append(cur)
        for tr_pos in _zigzag_bear_troughs(eq_a, ZIGZAG_BEAR_THRESHOLD):
            if tr_pos >= 1:
                zigzag_troughs_global.add(2 + tr_pos - 1)
            else:
                pass
    else:
        pass

    rows: list[CrisisAnatomyRow] = []
    for c_key, c_start, c_end in STRATEGY_CRISIS_ANATOMY_WINDOWS:
        win_indices = [k for k in range(2, m_len) if c_start <= mats.dates[k] <= c_end]
        if len(win_indices) < 2:
            rows.append(
                CrisisAnatomyRow(
                    crisis_key=c_key,
                    start_date=c_start,
                    end_date=c_end,
                    covered=False,
                    n_sessions=len(win_indices),
                    mdd_a_pct=None,
                    mdd_b_pct=None,
                    mdd_strat_pct=None,
                    less_dd_pp=None,
                    triggered=None,
                    lead_lag_sessions=None,
                    recovery_sessions=None,
                    recovery_censored=False,
                    false_signal_count=0,
                    whipsaw_drag_pp=None,
                    n_bear_episodes=0,
                    synthetic_tr=synthetic_flag,
                )
            )
            continue
        else:
            pass

        w_s = win_indices[0]
        w_e = win_indices[-1]
        bench = compute_window_benchmarks(
            spec,
            bundle,
            mats,
            start_idx=w_s,
            end_idx=w_e,
            fallback_bench_a_weights=dev_w_bar,
            include_uniform_tilt=False,
        )
        r_b_strat = [days[k].r_stage_b for k in range(w_s, w_e + 1)]
        _, _, mdd_s_frac, _ = _curve_drawdown_ulcer_cagr(r_b_strat)
        mdd_a_pct = bench.mdd_a_stage_b_frac * 100.0
        mdd_b_pct = bench.mdd_b_stage_b_frac * 100.0
        mdd_s_pct = mdd_s_frac * 100.0
        less_dd_pp = mdd_a_pct - mdd_s_pct
        if r_b_dev_b_full is not None:
            _, _, mdd_dev_b_frac, _ = _curve_drawdown_ulcer_cagr(r_b_dev_b_full[w_s - 2 : w_e - 1])
            less_dd_vs_dev_b_pp: float | None = mdd_dev_b_frac * 100.0 - mdd_s_pct
        else:
            less_dd_vs_dev_b_pp = None

        # Benchmark A peak & trough indices inside `[w_s .. w_e]` realizing `mdd_a_pct`.
        eq_a_w = 1.0
        peak_a_val = 1.0
        peak_a_rel = 0
        best_dd_a = -1.0
        a_peak_rel = 0
        a_trough_rel = 0
        for rel, r in enumerate(bench.r_b_bench_a):
            eq_a_w *= 1.0 + r
            if eq_a_w > peak_a_val:
                peak_a_val = eq_a_w
                peak_a_rel = rel
            else:
                pass
            dd = 1.0 - eq_a_w / peak_a_val
            if dd > best_dd_a:
                best_dd_a = dd
                a_peak_rel = peak_a_rel
                a_trough_rel = rel
            else:
                pass

        # Strategy peak & trough inside `[w_s .. w_e]` + recovery sessions on Stage B equity.
        strat_peak_eq = days[w_s - 1].equity_b
        best_dd_s = 0.0
        s_peak_target = strat_peak_eq
        s_trough_global = w_s
        for k in range(w_s, w_e + 1):
            eq_k = days[k].equity_b
            if eq_k > strat_peak_eq:
                strat_peak_eq = eq_k
            else:
                pass
            dd_k = 1.0 - eq_k / strat_peak_eq if strat_peak_eq > 0.0 else 0.0
            if dd_k > best_dd_s:
                best_dd_s = dd_k
                s_peak_target = strat_peak_eq
                s_trough_global = k
            else:
                pass

        if best_dd_s <= 1e-12:
            recovery_sessions: int | None = 0
            recovery_censored = False
        else:
            rec_found: int | None = None
            for k in range(s_trough_global + 1, m_len):
                if days[k].equity_b >= s_peak_target - 1e-12:
                    rec_found = k - s_trough_global
                    break
                else:
                    pass
            recovery_sessions = rec_found
            recovery_censored = rec_found is None

        # Schmitt states (using Dev `e_bar` on risky exposure) for trigger, lead/lag & whipsaw.
        e_win = _applied_risky_exposures(mats, w_s, w_e)
        _, _, sw_rel, states_win = compute_schmitt_switches(e_win, center=dev_e_bar)
        first_l_rel: int | None = None
        for rel in range(0, a_trough_rel + 1):
            if states_win[rel] == "L":
                first_l_rel = rel
                break
            else:
                pass
        triggered = first_l_rel is not None
        lead_lag = (first_l_rel - a_peak_rel) if first_l_rel is not None else None

        # Short defensive round-trips (`H -> L -> H` <= 21 sessions) & whipsaw drag (100 * sum d^B).
        d_b_win = [r_b_strat[i] - bench.r_b_bench_b[i] for i in range(len(r_b_strat))]
        false_cnt = 0
        whipsaw_sum = 0.0
        sw_pos = 0
        while sw_pos < len(sw_rel):
            s0 = sw_rel[sw_pos]
            if states_win[s0] == "L" and sw_pos + 1 < len(sw_rel):
                s1 = sw_rel[sw_pos + 1]
                if s1 - s0 <= WHIPSAW_MAX_ROUND_TRIP_SESSIONS:
                    false_cnt += 1
                    whipsaw_sum += math.fsum(d_b_win[s0 : s1 + 1])
                else:
                    pass
                sw_pos += 2
            else:
                sw_pos += 1
        whipsaw_drag_pp = whipsaw_sum * 100.0

        n_bear = sum(1 for g_t in zigzag_troughs_global if w_s <= g_t <= w_e)

        rows.append(
            CrisisAnatomyRow(
                crisis_key=c_key,
                start_date=c_start,
                end_date=c_end,
                covered=True,
                n_sessions=len(win_indices),
                mdd_a_pct=mdd_a_pct,
                mdd_b_pct=mdd_b_pct,
                mdd_strat_pct=mdd_s_pct,
                less_dd_pp=less_dd_pp,
                triggered=triggered,
                lead_lag_sessions=lead_lag,
                recovery_sessions=recovery_sessions,
                recovery_censored=recovery_censored,
                false_signal_count=false_cnt,
                whipsaw_drag_pp=whipsaw_drag_pp,
                n_bear_episodes=n_bear,
                synthetic_tr=synthetic_flag,
                less_dd_vs_dev_b_pp=less_dd_vs_dev_b_pp,
            )
        )

    return tuple(rows)


# ---------------------------------------------------------------------------
# 7. Fresh-Tail OOS Non-Contradiction Test
# ---------------------------------------------------------------------------


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _validate_domain_iso_date(raw: str, label: str) -> None:
    if not isinstance(raw, str) or _ISO_DATE_RE.fullmatch(raw) is None:
        raise ValueError(f"{label} 必须为 YYYY-MM-DD 规范日期，实测 {raw!r}")
    else:
        pass
    if date.fromisoformat(raw).isoformat() != raw:
        raise ValueError(f"{label} 非规范 YYYY-MM-DD 日期：{raw!r}")
    else:
        pass


def _resolve_fresh_tail_oos_start_idx(
    dates: Sequence[str],
    *,
    oos_start: str,
    embargo_sessions: int,
    upstream_last_peek_oos_end: str | None,
) -> int | None:
    """Resolve trading-session index `start = max(idx(first >= oos_start), j + 1 + emb)`."""
    _validate_domain_iso_date(oos_start, "oos_start")
    if upstream_last_peek_oos_end is not None:
        _validate_domain_iso_date(upstream_last_peek_oos_end, "upstream_last_peek_oos_end")
    else:
        pass
    base_idx: int | None = None
    for idx, d_str in enumerate(dates):
        if d_str >= oos_start:
            base_idx = idx
            break
        else:
            pass
    if base_idx is None:
        return None
    else:
        pass

    start_idx = max(2, base_idx)
    if upstream_last_peek_oos_end is not None:
        j_idx = -1
        for idx, d_str in enumerate(dates):
            if d_str <= upstream_last_peek_oos_end:
                j_idx = idx
            else:
                break
        start_idx = max(start_idx, j_idx + 1 + embargo_sessions)
    else:
        pass
    return start_idx if start_idx < len(dates) else None


def evaluate_fresh_tail_oos(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    backtest: eng.StrategyBacktestResult,
    mats: _PrecomputedMarketMatrices,
    *,
    oos_start: str,
    dev_sr_stage_a: float | None,
    dev_turn_ann: float,
    dev_w_bar: Mapping[str, float],
    oos_peek_count: int,
    upstream_last_peek_oos_end: str | None = None,
    upstream_peek_end_unknown: bool = False,
) -> StrategyOosResult:
    """Evaluate Fresh-Tail sealed OOS non-contradiction checks (4 checks + 3 insufficient gates)."""
    if upstream_peek_end_unknown:
        return StrategyOosResult(
            oos_start=oos_start,
            oos_scored_start=None,
            oos_end=None,
            n_sessions=0,
            oos_peek_count=oos_peek_count,
            oos_contaminated=False,
            status="fail",
            passed=False,
            evidence_grade=None,
            switches=0,
            e_bar_oos=None,
            sr_oos_stage_a=None,
            se_ann_oos=None,
            sharpe_z_score=None,
            ann_net_active_b=None,
            mdd_b_strat_frac=None,
            mdd_b_bench_b_frac=None,
            mdd_b_bench_a_frac=None,
            turn_ann_oos=None,
            turn_ann_dev=dev_turn_ann,
            check1_sharpe_pass=None,
            check2_net_active_pass=None,
            check3_mdd_pass=None,
            check4_turnover_pass=None,
            dev_wbar_ann_net_active_b=None,
            benchb_dev_wbar_sign_flip=False,
            reason="lineage_peek_end_unknown",
        )
    else:
        pass

    if oos_peek_count > verify_core.MAX_OOS_PEEKS_UNCONTAMINATED:
        return StrategyOosResult(
            oos_start=oos_start,
            oos_scored_start=None,
            oos_end=None,
            n_sessions=0,
            oos_peek_count=oos_peek_count,
            oos_contaminated=True,
            status="fail",
            passed=False,
            evidence_grade=None,
            switches=0,
            e_bar_oos=None,
            sr_oos_stage_a=None,
            se_ann_oos=None,
            sharpe_z_score=None,
            ann_net_active_b=None,
            mdd_b_strat_frac=None,
            mdd_b_bench_b_frac=None,
            mdd_b_bench_a_frac=None,
            turn_ann_oos=None,
            turn_ann_dev=dev_turn_ann,
            check1_sharpe_pass=None,
            check2_net_active_pass=None,
            check3_mdd_pass=None,
            check4_turnover_pass=None,
            dev_wbar_ann_net_active_b=None,
            benchb_dev_wbar_sign_flip=False,
            reason=(
                f"血缘 OOS 查看次数已达 {oos_peek_count} 次"
                f"（> {verify_core.MAX_OOS_PEEKS_UNCONTAMINATED}），阻断读取"
            ),
        )
    else:
        pass

    emb = sp.effective_embargo_sessions(spec)
    oos_idx = _resolve_fresh_tail_oos_start_idx(
        mats.dates,
        oos_start=oos_start,
        embargo_sessions=emb,
        upstream_last_peek_oos_end=upstream_last_peek_oos_end,
    )
    all_oos_dates = [d for d in mats.dates if d >= oos_start]
    oos_end_date = all_oos_dates[-1] if all_oos_dates else None

    if oos_idx is None:
        return StrategyOosResult(
            oos_start=oos_start,
            oos_scored_start=None,
            oos_end=oos_end_date,
            n_sessions=0,
            oos_peek_count=oos_peek_count,
            oos_contaminated=False,
            status="insufficient_oos",
            passed=False,
            evidence_grade=None,
            switches=0,
            e_bar_oos=None,
            sr_oos_stage_a=None,
            se_ann_oos=None,
            sharpe_z_score=None,
            ann_net_active_b=None,
            mdd_b_strat_frac=None,
            mdd_b_bench_b_frac=None,
            mdd_b_bench_a_frac=None,
            turn_ann_oos=None,
            turn_ann_dev=dev_turn_ann,
            check1_sharpe_pass=None,
            check2_net_active_pass=None,
            check3_mdd_pass=None,
            check4_turnover_pass=None,
            dev_wbar_ann_net_active_b=None,
            benchb_dev_wbar_sign_flip=False,
            reason=f"OOS 新鲜尾有效交易日 0 < {MIN_OOS_SESSIONS}",
        )
    else:
        pass

    oos_end_idx = len(mats.dates) - 1
    n_oos = oos_end_idx - oos_idx + 1
    scored_start_date = mats.dates[oos_idx]
    scored_end_date = mats.dates[oos_end_idx]

    w_oos, _, _, _, _ = _applied_window_weights(mats, oos_idx, oos_end_idx)
    n_risky_oos = len(spec.universe.symbols)
    w_oos_risky = [row[:n_risky_oos] for row in w_oos]
    e_oos = _applied_risky_exposures(mats, oos_idx, oos_end_idx)
    e_bar_oos, switches_oos, _, _ = compute_schmitt_switches(e_oos)
    is_multi_asset_oos = n_risky_oos >= 2
    oos_l1_disp, oos_mat_rebal = compute_weight_vector_activity(w_oos_risky)
    bench_oos = compute_window_benchmarks(
        spec,
        bundle,
        mats,
        start_idx=oos_idx,
        end_idx=oos_end_idx,
        fallback_bench_a_weights=dev_w_bar,
        include_uniform_tilt=False,
    )
    # B3: Dev-`w_bar` sensitivity diagnostic over OOS.
    _, r_b_dev_wbar_oos, _ = _simulate_constant_benchmark_warm_started(
        spec,
        bundle,
        mats,
        start_idx=oos_idx,
        end_idx=oos_end_idx,
        weights=dev_w_bar,
        bench_symbols=mats.symbols,
    )
    r_a_strat_oos = [backtest.days[k].r_stage_a for k in range(oos_idx, oos_end_idx + 1)]
    r_b_strat_oos = [backtest.days[k].r_stage_b for k in range(oos_idx, oos_end_idx + 1)]
    turn_ann_oos = (
        math.fsum(backtest.days[k].turnover for k in range(oos_idx, oos_end_idx + 1))
        * 252.0
        / n_oos
    )
    _, _, mdd_s_oos_frac, _ = _curve_drawdown_ulcer_cagr(r_b_strat_oos)

    d_a_oos = [r_a_strat_oos[i] - bench_oos.r_a_bench_b[i] for i in range(n_oos)]
    d_b_oos = [r_b_strat_oos[i] - bench_oos.r_b_bench_b[i] for i in range(n_oos)]
    ann_net_active_b = (math.fsum(d_b_oos) / n_oos) * 252.0
    dev_wbar_ann_active_b = (
        math.fsum(r_b_strat_oos[i] - r_b_dev_wbar_oos[i] for i in range(n_oos)) / n_oos
    ) * 252.0
    sign_flip = (
        (ann_net_active_b >= OOS_NET_ACTIVE_FLOOR)
        != (dev_wbar_ann_active_b >= OOS_NET_ACTIVE_FLOOR)
    ) or ((ann_net_active_b >= 0.0) != (dev_wbar_ann_active_b >= 0.0))

    # Check the 3 `insufficient_oos` triggers.
    insuff_reasons: list[str] = []
    if n_oos < MIN_OOS_SESSIONS:
        insuff_reasons.append(f"OOS 新鲜尾有效交易日 {n_oos} < {MIN_OOS_SESSIONS}")
    else:
        pass
    oos_scalar_active = switches_oos >= MIN_OOS_SWITCHES
    oos_rotation_active = (
        is_multi_asset_oos
        and oos_l1_disp >= MIN_MULTI_ASSET_L1_DISPERSION - 1e-12
        and oos_mat_rebal >= MIN_OOS_MATERIAL_REBALANCES
    )
    if not oos_scalar_active and not oos_rotation_active:
        if is_multi_asset_oos:
            insuff_reasons.append(
                f"OOS 活跃度不足（Schmitt 切换 {switches_oos} < {MIN_OOS_SWITCHES}，"
                f"L1 权重分散 {oos_l1_disp:.3f} < {MIN_MULTI_ASSET_L1_DISPERSION:.2f} 或 "
                f"实质调仓 {oos_mat_rebal} < {MIN_OOS_MATERIAL_REBALANCES}）"
            )
        else:
            insuff_reasons.append(f"OOS Schmitt 切换 {switches_oos} < {MIN_OOS_SWITCHES}")
    else:
        pass
    if (
        spec.objective_enum == "drawdown"
        and bench_oos.mdd_a_stage_b_frac < OOS_DRAWDOWN_BENCH_A_MIN_DD
    ):
        insuff_reasons.append(
            f"drawdown 目标 OOS Benchmark A 最大回撤 "
            f"{bench_oos.mdd_a_stage_b_frac * 100:.2f}% < 10.0%"
        )
    else:
        pass

    hac_oos = compute_hac_sharpe(d_a_oos)
    se_ann_oos = compute_mertens_hac_se(hac_oos)

    if insuff_reasons:
        return StrategyOosResult(
            oos_start=oos_start,
            oos_scored_start=scored_start_date,
            oos_end=scored_end_date,
            n_sessions=n_oos,
            oos_peek_count=oos_peek_count,
            oos_contaminated=False,
            status="insufficient_oos",
            passed=False,
            evidence_grade=None,
            switches=switches_oos,
            e_bar_oos=e_bar_oos,
            sr_oos_stage_a=hac_oos.sr_ann,
            se_ann_oos=se_ann_oos,
            sharpe_z_score=None,
            ann_net_active_b=ann_net_active_b,
            mdd_b_strat_frac=mdd_s_oos_frac,
            mdd_b_bench_b_frac=bench_oos.mdd_b_stage_b_frac,
            mdd_b_bench_a_frac=bench_oos.mdd_a_stage_b_frac,
            turn_ann_oos=turn_ann_oos,
            turn_ann_dev=dev_turn_ann,
            check1_sharpe_pass=None,
            check2_net_active_pass=None,
            check3_mdd_pass=None,
            check4_turnover_pass=None,
            dev_wbar_ann_net_active_b=dev_wbar_ann_active_b,
            benchb_dev_wbar_sign_flip=sign_flip,
            reason="；".join(insuff_reasons),
            mean_l1_dispersion_oos=oos_l1_disp,
            material_rebalances_oos=oos_mat_rebal,
        )
    else:
        pass

    # Evaluate the 4 non-contradiction checks.
    fail_list: list[str] = []
    z_score: float | None = None
    if hac_oos.sr_ann is None or dev_sr_stage_a is None or se_ann_oos is None:
        c1_pass = False
        fail_list.append("se_degenerate" if se_ann_oos is None else "lo_variance_degenerate")
    else:
        z_score = (hac_oos.sr_ann - dev_sr_stage_a) / se_ann_oos
        c1_pass = z_score >= OOS_SHARPE_Z_FLOOR
        if not c1_pass:
            fail_list.append(f"OOS 主动 HAC 夏普退化 z={z_score:.3f} < {OOS_SHARPE_Z_FLOOR}")
        else:
            pass

    c2_pass = ann_net_active_b >= OOS_NET_ACTIVE_FLOOR
    if not c2_pass:
        fail_list.append(f"OOS Stage B 年化净主动收益 {ann_net_active_b * 100:.2f}% < -0.50%")
    else:
        pass

    c3_pass = mdd_s_oos_frac <= OOS_MDD_RATIO_CAP * bench_oos.mdd_b_stage_b_frac + 1e-12
    if not c3_pass:
        fail_list.append(
            f"OOS Stage B MDD {mdd_s_oos_frac * 100:.2f}% > 1.25 × Benchmark B "
            f"({bench_oos.mdd_b_stage_b_frac * 100:.2f}%)"
        )
    else:
        pass

    c4_pass = turn_ann_oos <= OOS_TURNOVER_RATIO_CAP * dev_turn_ann + 1e-12
    if not c4_pass:
        fail_list.append(f"OOS 年化换手 {turn_ann_oos:.3f} > 1.50 × Dev ({dev_turn_ann:.3f})")
    else:
        pass

    all_passed = c1_pass and c2_pass and c3_pass and c4_pass
    return StrategyOosResult(
        oos_start=oos_start,
        oos_scored_start=scored_start_date,
        oos_end=scored_end_date,
        n_sessions=n_oos,
        oos_peek_count=oos_peek_count,
        oos_contaminated=False,
        status="pass" if all_passed else "fail",
        passed=all_passed,
        evidence_grade=EVIDENCE_GRADE_CONSISTENT if all_passed else None,
        switches=switches_oos,
        e_bar_oos=e_bar_oos,
        sr_oos_stage_a=hac_oos.sr_ann,
        se_ann_oos=se_ann_oos,
        sharpe_z_score=z_score,
        ann_net_active_b=ann_net_active_b,
        mdd_b_strat_frac=mdd_s_oos_frac,
        mdd_b_bench_b_frac=bench_oos.mdd_b_stage_b_frac,
        mdd_b_bench_a_frac=bench_oos.mdd_a_stage_b_frac,
        turn_ann_oos=turn_ann_oos,
        turn_ann_dev=dev_turn_ann,
        check1_sharpe_pass=c1_pass,
        check2_net_active_pass=c2_pass,
        check3_mdd_pass=c3_pass,
        check4_turnover_pass=c4_pass,
        dev_wbar_ann_net_active_b=dev_wbar_ann_active_b,
        benchb_dev_wbar_sign_flip=sign_flip,
        reason=None if all_passed else "；".join(fail_list),
        mean_l1_dispersion_oos=oos_l1_disp,
        material_rebalances_oos=oos_mat_rebal,
    )


# ---------------------------------------------------------------------------
# 8. Top-Level Strategy Validation Entrypoint
# ---------------------------------------------------------------------------


def resolve_dev_scored_cutoff(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    *,
    oos_start: str = verify_core.FINAL_OOS_START,
) -> tuple[str, int]:
    """Compute `(dev_scored_end_date, n_purge)` strictly from common pre-OOS trading sessions."""
    _validate_domain_iso_date(oos_start, "oos_start")
    req_syms = sp.referenced_symbols(spec)
    common_dates: set[str] | None = None
    for sym in req_syms:
        s_dates = {b.date for b in bundle.bars_by_symbol.get(sym, ()) if b.date < oos_start}
        if common_dates is None:
            common_dates = s_dates
        else:
            common_dates &= s_dates
    dev_dates = sorted(common_dates) if common_dates else []
    if not dev_dates:
        raise ValueError("insufficient_dev_dates: no common pre-OOS trading sessions")
    else:
        pass
    emb = sp.effective_embargo_sessions(spec)
    n_purge = verify_core.effective_embargo_sessions(dev_dates, oos_start, embargo_days=emb)
    if len(dev_dates) <= n_purge:
        raise ValueError(
            f"insufficient_dev_dates: {len(dev_dates)} pre-OOS sessions <= embargo {n_purge}"
        )
    else:
        return dev_dates[len(dev_dates) - 1 - n_purge], n_purge


@dataclass(frozen=True)
class DevMinTrlResult:
    """Pure-stdlib Bailey–López de Prado Minimum Track Record Length (Lo HAC adjusted)."""

    min_trl_sessions: float | None
    min_trl_years: float | None
    min_trl_iid_sessions: float | None
    observed_sessions: int
    passed: bool
    alpha: float
    sr_benchmark_ann: float
    sr_ann_raw: float | None
    sr_ann_hac: float | None
    eta: float | None
    skewness: float | None
    kurtosis: float | None
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_trl_sessions": self.min_trl_sessions,
            "min_trl_years": self.min_trl_years,
            "min_trl_iid_sessions": self.min_trl_iid_sessions,
            "observed_sessions": self.observed_sessions,
            "passed": self.passed,
            "alpha": self.alpha,
            "sr_benchmark_ann": self.sr_benchmark_ann,
            "sr_ann_raw": self.sr_ann_raw,
            "sr_ann_hac": self.sr_ann_hac,
            "eta": self.eta,
            "skewness": self.skewness,
            "kurtosis": self.kurtosis,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class DevVolRegimeRow:
    """Pure-stdlib causal Dev volatility regime bucket statistics."""

    regime: str
    n_sessions: int
    covered: bool
    active_cagr_pp: float | None
    hac_sharpe: float | None
    collapsed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "regime": self.regime,
            "n_sessions": self.n_sessions,
            "covered": self.covered,
            "active_cagr_pp": self.active_cagr_pp,
            "hac_sharpe": self.hac_sharpe,
            "collapsed": self.collapsed,
        }


@dataclass(frozen=True)
class DevVolRegimeSummary:
    """Pure-stdlib strictly causal (`<= t - 1`) 4-state Dev volatility regime summary."""

    regime_basis: Literal["vix_hybrid", "asset_rv_percentile"]
    n_sessions_total: int
    unclassified_sessions: int
    covered_regimes: int
    regime_collapse_detected: bool
    worst_vol_regime_key: str | None
    worst_vol_regime_active_cagr_pp: float | None
    worst_vol_regime_sharpe: float | None
    by_regime: Mapping[str, DevVolRegimeRow]

    def to_dict(self) -> dict[str, Any]:
        return {
            "regime_basis": self.regime_basis,
            "n_sessions_total": self.n_sessions_total,
            "unclassified_sessions": self.unclassified_sessions,
            "covered_regimes": self.covered_regimes,
            "regime_collapse_detected": self.regime_collapse_detected,
            "worst_vol_regime_key": self.worst_vol_regime_key,
            "worst_vol_regime_active_cagr_pp": self.worst_vol_regime_active_cagr_pp,
            "worst_vol_regime_sharpe": self.worst_vol_regime_sharpe,
            "by_regime": {k: v.to_dict() for k, v in self.by_regime.items()},
        }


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
) -> tuple[bool, str | None, str | None, dict[str, Any]]:
    """Pure-domain pre-OOS Dev risk hard gate (`strategy-proto-v1.2`, zero I/O).

    Evaluates 4 sequential hard checks BEFORE `promote-check` may unseal OOS (so blocked
    strategies return HTTP 409 / CLI exit 12 and consume ZERO OOS peeks):
      1. `dev_min_trl_failed`: `min_trl_passed` must be `True`.
      2. `dev_regime_collapse`: causal 4-state Dev volatility regime must not suffer collapse.
      3. `dev_mc_incomplete`: persisted `dev_only` valid `simulation_runs` matching the spec and
         accepted Dev data fingerprint(s) must cover all 3 required engines: `block_bootstrap`,
         `timing_jitter` (excluding `joint_param`), and `regime_stress(crisis_2x_overweight)`.
      4. `dev_worst_dd_exceeded`: every required Dev MC run's P95 MaxDD (`mdd_p95_pct / 100.0`)
         must be `<= max_tolerable_dd_frac`.
    """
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
    if missing_labels:
        mc_reason = (
            f"缺少必需的 Dev 蒙特卡洛压力测试记录：{', '.join(missing_labels)}"
            "（需在 Dev 区间完成全部 3 项有效模拟后方可进入 OOS 晋升检查）"
        )
        return False, "dev_mc_incomplete", mc_reason, details
    else:
        pass

    # 4. Worst-case P95 MaxDD hard ceiling across all 3 required Dev MC runs
    worst_slot: str | None = None
    worst_run: dict[str, Any] | None = None
    breaches: list[str] = []
    for slot in REQUIRED_PROMOTE_MC_ENGINES:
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


def validate_strategy(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    *,
    mode: verify_core.ValidationMode = "explore",
    oos_start: str = verify_core.FINAL_OOS_START,
    oos_peek_count: int = 0,
    fdr_pass: bool | None = None,
    n_trials_lineage: int = 1,
    empirical_sr_var: float | None = None,
    same_family_strategy_rows: int = 0,
    upstream_last_peek_oos_end: str | None = None,
    upstream_peek_end_unknown: bool = False,
    survivorship_unverified: bool = False,
    run_nulls: bool | None = None,
    run_plateau: bool | None = None,
    null_max_draws: int = NULL_MAX_DRAWS,
    bootstrap_resamples: int = BOOTSTRAP_RESAMPLES,
    vix_series: Sequence[tuple[str, float]] | None = None,
) -> StrategyValidationReport:
    """Execute Strategy Verification Protocol v1 in `descriptive`, `explore`, or `promote_check`.

    Physical OOS isolation:
    - In `descriptive` and `explore` modes, `bundle` is IMMEDIATELY truncated to `<= dev_scored_end`
      (strictly before `oos_start` minus `effective_embargo_sessions`) before running the engine,
      computing fingerprints, nulls, plateau, or crisis anatomy — OOS bars are never read.
    - In `promote_check` mode, Dev fingerprint and Dev validation strictly use `[2 .. dev_end_idx]`
      yielding bit-identical Dev metrics, fingerprint, and `perm_seed` as `explore`.
    """
    _validate_domain_iso_date(oos_start, "oos_start")
    if upstream_last_peek_oos_end is not None:
        _validate_domain_iso_date(upstream_last_peek_oos_end, "upstream_last_peek_oos_end")
    else:
        pass
    if mode != "descriptive":
        if run_nulls is False or run_plateau is False:
            raise ValueError(
                "run_nulls and run_plateau cannot be disabled outside descriptive mode"
            )
        else:
            pass
        if null_max_draws != NULL_MAX_DRAWS or bootstrap_resamples != BOOTSTRAP_RESAMPLES:
            raise ValueError(
                "null_max_draws and bootstrap_resamples are pinned to protocol constants "
                "outside descriptive mode"
            )
        else:
            pass
    else:
        pass

    hypothesis_family = derive_strategy_hypothesis_family(spec, bundle.event_metadata)
    spec_hash = spec.spec_hash()
    dev_scored_end, _ = resolve_dev_scored_cutoff(spec, bundle, oos_start=oos_start)
    emb = sp.effective_embargo_sessions(spec)

    # Physical Dev truncation: `descriptive`, `explore`, and the entire Dev phase of
    # `promote_check` run strictly on `dev_bundle` (zero OOS bars ever read prior to unsealing).
    dev_bundle = bundle.truncate_as_of(dev_scored_end)
    data_fp = compute_strategy_data_fingerprint(
        spec,
        dev_bundle,
        oos_start=oos_start,
        dev_end_date=dev_scored_end,
    )
    _, perm_seed = verify_core.derive_perm_seed(spec_hash, data_fp)

    dev_backtest = eng.run_strategy_backtest(spec, dev_bundle)
    data_tier = resolve_strategy_data_tier(dev_backtest.symbol_data_tiers)
    if mode == "promote_check" and data_tier == "synthetic_tr":
        raise ValueError("synthetic_tr_forbidden_for_oos_and_promotion")
    else:
        pass

    dev_mats = _build_market_matrices(spec, dev_bundle, dev_backtest)
    dev_end_idx = len(dev_mats.dates) - 1
    if dev_end_idx < 2:
        raise ValueError("insufficient_dev_scored_sessions: fewer than 1 post-warmup Dev session")
    else:
        pass
    dev_start_idx = 2
    n_dev = dev_end_idx - dev_start_idx + 1

    # Dev activity gate (strictly risky sleeve exposure & risky columns), benchmarks, HAC Sharpe.
    w_dev, _, _, _, _ = _applied_window_weights(dev_mats, dev_start_idx, dev_end_idx)
    n_risky_dev = len(spec.universe.symbols)
    w_dev_risky = [row[:n_risky_dev] for row in w_dev]
    e_dev_risky = _applied_risky_exposures(dev_mats, dev_start_idx, dev_end_idx)
    dev_activity = evaluate_dev_activity_gate(
        e_dev_risky,
        objective=spec.objective_enum,
        weight_rows=w_dev_risky,
    )
    dev_bench = compute_window_benchmarks(
        spec,
        dev_bundle,
        dev_mats,
        start_idx=dev_start_idx,
        end_idx=dev_end_idx,
        include_uniform_tilt=True,
    )

    r_a_dev = [dev_backtest.days[k].r_stage_a for k in range(dev_start_idx, dev_end_idx + 1)]
    r_b_dev = [dev_backtest.days[k].r_stage_b for k in range(dev_start_idx, dev_end_idx + 1)]
    uc_dev = [dev_backtest.days[k].unit_cost for k in range(dev_start_idx, dev_end_idx + 1)]
    d_a_dev = [r_a_dev[i] - dev_bench.r_a_bench_b[i] for i in range(n_dev)]
    d_b_dev = [r_b_dev[i] - dev_bench.r_b_bench_b[i] for i in range(n_dev)]

    dev_hac_a = compute_hac_sharpe(d_a_dev)
    dev_hac_b = compute_hac_sharpe(d_b_dev)
    dev_dates_scored = dev_mats.dates[dev_start_idx : dev_end_idx + 1]
    if spec.objective_enum == "drawdown":
        min_trl_series = [r_b_dev[i] - dev_mats.c_on[dev_start_idx + i] for i in range(n_dev)]
    else:
        min_trl_series = d_b_dev
    dev_min_trl = compute_dev_min_trl(
        min_trl_series,
        sr_benchmark_ann=DEV_MIN_TRL_SR_BENCHMARK_ANN,
        alpha=DEV_MIN_TRL_ALPHA,
        use_hac=True,
    )
    dev_vix_by_date: dict[str, float] | None = None
    if vix_series is not None:
        filtered_vix: dict[str, float] = {}
        for v_date, v_val in vix_series:
            if (
                isinstance(v_date, str)
                and v_date <= dev_scored_end
                and not isinstance(v_val, bool)
                and isinstance(v_val, (int, float))
                and math.isfinite(float(v_val))
                and float(v_val) > 0.0
            ):
                filtered_vix[v_date] = float(v_val)
            else:
                pass
        dev_vix_by_date = filtered_vix if filtered_vix else None
    elif "VIX" in dev_bundle.bars_by_symbol:
        filtered_vix = {
            b.date: float(b.close)
            for b in dev_bundle.bars_by_symbol["VIX"]
            if b.date <= dev_scored_end and math.isfinite(b.close) and b.close > 0.0
        }
        dev_vix_by_date = filtered_vix if filtered_vix else None
    else:
        pass
    dev_vol_regime = evaluate_dev_vol_regime_summary(
        dev_dates_scored,
        r_b_dev,
        dev_bench.r_b_bench_b,
        dev_bench.r_b_bench_a,
        vix_by_date=dev_vix_by_date,
    )
    resolved_max_dd_frac = sp.resolve_max_tolerable_dd_frac(spec)
    stat_obs_a = _primary_stat_from_returns(
        spec.objective_enum,
        r_a_dev,
        dev_bench.r_a_bench_b,
    )
    stat_obs_b = _primary_stat_from_returns(
        spec.objective_enum,
        r_b_dev,
        dev_bench.r_b_bench_b,
    )

    cagr_s_b, ulcer_s_b, mdd_s_b, _ = _curve_drawdown_ulcer_cagr(r_b_dev)
    delta_ulcer_dev: float | None = None
    cagr_giveup_dev: float | None = None
    if dev_bench.ulcer_b_stage_b_pct is not None and ulcer_s_b is not None:
        delta_ulcer_dev = dev_bench.ulcer_b_stage_b_pct - ulcer_s_b
    else:
        pass
    if dev_bench.cagr_b_stage_b_pct is not None and cagr_s_b is not None:
        cagr_giveup_dev = dev_bench.cagr_b_stage_b_pct - cagr_s_b
    else:
        pass

    if spec.objective_enum == "drawdown":
        dd_constraints_pass = (
            delta_ulcer_dev is not None
            and delta_ulcer_dev > 0.0
            and cagr_giveup_dev is not None
            and cagr_giveup_dev <= MAX_CAGR_GIVEUP_PP + 1e-12
        )
    else:
        dd_constraints_pass = True

    # Break-even friction multiplier gate (>= 2.0x).
    if spec.objective_enum == "drawdown":
        be_lin: eng.BreakEvenFrictionResult | None = None
        be_dd: eng.DrawdownBreakEvenGridResult | None = eng.scan_drawdown_breakeven_grid(
            r_a_dev, uc_dev, dev_bench.r_a_bench_b, dev_bench.unit_cost_bench_b
        )
        be_pass = be_dd.lower_bound_multiplier >= BREAKEVEN_MIN_MULTIPLIER - 1e-12
    else:
        be_dd = None
        be_lin = eng.compute_breakeven_friction_multiplier(
            r_a_dev, uc_dev, dev_bench.r_a_bench_b, dev_bench.unit_cost_bench_b
        )
        if be_lin.status == "unbounded_non_positive_net_cost":
            be_pass = True
        elif be_lin.status == "finite" and be_lin.multiplier is not None:
            be_pass = be_lin.multiplier >= BREAKEVEN_MIN_MULTIPLIER - 1e-12
        else:
            be_pass = False

    # Dev Reality Gap strictly over `[dev_start_idx - 1 .. dev_end_idx]`, rebasing Day-1 equity
    # to 1.0 so `compounded` matches `r_a_dev` / `r_b_dev` without unscored Day-1 build-up bleed.
    costs = tr.CostAssumptions(
        commission_bps=spec.execution.commission_bps,
        spread_bps=spec.execution.spread_bps,
        slippage_bps=spec.execution.slippage_bps,
    )
    base_eq_a = dev_backtest.days[dev_start_idx - 1].equity_a
    base_eq_b = dev_backtest.days[dev_start_idx - 1].equity_b
    dev_acct_slice = [
        tr.DailyLegAccounting(
            date=d.date,
            r_stage_a=d.r_stage_a,
            r_stage_b=d.r_stage_b,
            turnover=d.turnover,
            cost_commission=d.cost_commission,
            cost_spread=d.cost_spread,
            cost_slippage=d.cost_slippage,
            cash_accrual=d.cash_accrual,
            equity_a=d.equity_a / base_eq_a,
            equity_b=d.equity_b / base_eq_b,
            close_weights=d.close_weights,
            drifted_rebalance_weights=d.drifted_rebalance_weights,
        )
        for d in dev_backtest.days[dev_start_idx - 1 : dev_end_idx + 1]
    ]
    rg_dev = eng.build_reality_gap_report(dev_acct_slice, costs)
    dev_turn_ann = (
        math.fsum(dev_backtest.days[k].turnover for k in range(dev_start_idx, dev_end_idx + 1))
        * 252.0
        / n_dev
    )

    # Matched nulls, Politis–Romano CI, Strategy DSR.
    do_nulls = (mode != "descriptive") if run_nulls is None else bool(run_nulls)
    if do_nulls:
        null_results, p_family = run_matched_nulls(
            spec,
            dev_mats,
            start_idx=dev_start_idx,
            end_idx=dev_end_idx,
            r_a_bench_b=dev_bench.r_a_bench_b,
            stat_obs=stat_obs_a,
            perm_seed=perm_seed,
            window_id="dev",
            max_draws=null_max_draws,
        )
    else:
        null_results = ()
        p_family = None
    n_perm_total = sum(r.n_draws for r in null_results)

    boot_ci = compute_politis_romano_ci(
        d_b_dev,
        perm_seed=perm_seed,
        window_id="dev",
        n_boot=bootstrap_resamples,
    )
    dsr_res = compute_strategy_dsr(
        dev_hac_a,
        n_trials_lineage=n_trials_lineage,
        empirical_sr_var=empirical_sr_var,
        same_family_strategy_rows=same_family_strategy_rows,
    )

    # 3-fold Purged WF, 6-window Crisis Anatomy, 4-window gap-safe LOCO, ±20% Parameter Plateau.
    wf_res = evaluate_purged_walk_forward(
        spec,
        dev_bundle,
        dev_backtest,
        dev_mats,
        dev_start_idx=dev_start_idx,
        dev_end_idx=dev_end_idx,
        oos_start_idx=None,
    )
    crisis_rows = evaluate_crisis_anatomy(
        spec,
        dev_bundle,
        dev_backtest,
        dev_mats,
        dev_w_bar=dev_bench.w_bar,
        dev_e_bar=dev_bench.e_bar,
        data_tier=data_tier,
    )
    loco_res = evaluate_strategy_loco(
        spec,
        dev_backtest,
        dev_mats,
        dev_start_idx=dev_start_idx,
        dev_end_idx=dev_end_idx,
        crisis_anatomy=crisis_rows,
    )
    do_plateau = (mode != "descriptive") if run_plateau is None else bool(run_plateau)
    if do_plateau:
        plateau_res = evaluate_strategy_plateau(
            spec,
            dev_bundle,
            dev_end_date=dev_scored_end,
            base_stat=stat_obs_a,
            base_backtest=dev_backtest,
            base_mats=dev_mats,
        )
    else:
        plateau_res = StrategyPlateauResult(
            status="not_applicable",
            base_stat=stat_obs_a,
            min_retention_ratio=None,
            variants=(),
            reason="descriptive 模式跳过参数高原",
        )

    # Explicit `dev_pass` conjunction (docs/modules/strategies.md §3.4 item 0).
    fail_reasons: list[str] = []
    if not dev_activity.passed:
        fail_reasons.append(dev_activity.block_code or "dev_activity_failed")
    else:
        pass
    if p_family is None or p_family > DEV_P_VALUE_THRESHOLD + 1e-12:
        fail_reasons.append("p_family_above_threshold")
    else:
        pass
    if not wf_res.passed:
        fail_reasons.append("walk_forward_failed")
    else:
        pass
    if not loco_res.passed:
        fail_reasons.append("loco_failed")
    else:
        pass
    if plateau_res.status not in {"pass", "not_applicable"}:
        fail_reasons.append("plateau_failed")
    else:
        pass
    if stat_obs_b is None or stat_obs_b <= 0.0:
        fail_reasons.append("stage_b_net_active_non_positive")
    else:
        pass
    if not be_pass:
        fail_reasons.append("breakeven_below_2x")
    else:
        pass
    if not dd_constraints_pass:
        fail_reasons.append("drawdown_constraints_failed")
    else:
        pass

    dev_passed_bool = len(fail_reasons) == 0

    # Resolve verdict across modes; only unseal full bundle when Dev + FDR + peek guards pass.
    oos_res: StrategyOosResult | None = None
    fdr_pass_out: bool | None = None
    oos_pass_out: bool | None = None
    ev_grade: Literal["dev_significant_oos_consistent"] | None = None
    prom_blocked: str | None = None

    if mode == "descriptive":
        dev_pass_out: bool | None = None
        verdict: verify_core.ValidationVerdict = "descriptive"
    elif mode == "explore":
        dev_pass_out = dev_passed_bool
        verdict = "pass_dev" if dev_passed_bool else "fail_dev"
    else:
        dev_pass_out = dev_passed_bool
        if not dev_passed_bool:
            verdict = "fail_dev"
        elif data_tier != "tradeable_etf":
            # Static non-promotable guard: block BEFORE touching sealed OOS or consuming a peek.
            verdict = "pass_dev"
            prom_blocked = f"data_tier_{data_tier}_cannot_promote"
        elif survivorship_unverified:
            # Static non-promotable guard: block BEFORE touching sealed OOS or consuming a peek.
            verdict = "pass_dev"
            prom_blocked = "survivorship_unverified_cannot_promote"
        elif fdr_pass is False:
            fdr_pass_out = False
            verdict = "fail_fdr"
            fail_reasons.append("fdr_failed")
        elif fdr_pass is None:
            raise ValueError("promote_check requires explicit fdr_pass (True/False)")
        elif oos_peek_count < 1:
            raise ValueError("promote_check with fdr_pass=True requires oos_peek_count >= 1")
        else:
            fdr_pass_out = True
            if (
                upstream_peek_end_unknown
                or oos_peek_count > verify_core.MAX_OOS_PEEKS_UNCONTAMINATED
            ):
                # Do NOT touch the full bundle when contaminated or Fresh-Tail start is unknown.
                oos_res = evaluate_fresh_tail_oos(
                    spec,
                    dev_bundle,
                    dev_backtest,
                    dev_mats,
                    oos_start=oos_start,
                    dev_sr_stage_a=dev_hac_a.sr_ann,
                    dev_turn_ann=dev_turn_ann,
                    dev_w_bar=dev_bench.w_bar,
                    oos_peek_count=oos_peek_count,
                    upstream_last_peek_oos_end=upstream_last_peek_oos_end,
                    upstream_peek_end_unknown=upstream_peek_end_unknown,
                )
            else:
                full_backtest = eng.run_strategy_backtest(spec, bundle)
                full_mats = _build_market_matrices(spec, bundle, full_backtest)
                oos_idx = _resolve_fresh_tail_oos_start_idx(
                    full_mats.dates,
                    oos_start=oos_start,
                    embargo_sessions=emb,
                    upstream_last_peek_oos_end=upstream_last_peek_oos_end,
                )
                full_dev_end_idx = full_mats.dates.index(dev_mats.dates[dev_end_idx])
                if oos_idx is not None and oos_idx > full_dev_end_idx:
                    cb_hold = False
                    for sym in spec.universe.symbols:
                        if all(
                            full_backtest.days[k].decision.target_weights.get(sym, 0.0) > 0.0
                            for k in range(full_dev_end_idx, oos_idx)
                        ):
                            cb_hold = True
                            break
                        else:
                            pass
                    wf_res = replace(wf_res, cross_boundary_holding=cb_hold)
                else:
                    pass
                oos_res = evaluate_fresh_tail_oos(
                    spec,
                    bundle,
                    full_backtest,
                    full_mats,
                    oos_start=oos_start,
                    dev_sr_stage_a=dev_hac_a.sr_ann,
                    dev_turn_ann=dev_turn_ann,
                    dev_w_bar=dev_bench.w_bar,
                    oos_peek_count=oos_peek_count,
                    upstream_last_peek_oos_end=upstream_last_peek_oos_end,
                    upstream_peek_end_unknown=False,
                )

            if oos_res.status == "insufficient_oos":
                oos_pass_out = False
                verdict = "insufficient_oos"
                if oos_res.reason:
                    fail_reasons.append(oos_res.reason)
                else:
                    pass
            elif oos_res.status == "fail":
                oos_pass_out = False
                verdict = "fail_oos"
                if oos_res.reason:
                    fail_reasons.append(oos_res.reason)
                else:
                    pass
            else:
                oos_pass_out = True
                ev_grade = EVIDENCE_GRADE_CONSISTENT
                if not (1 <= oos_peek_count <= verify_core.MAX_OOS_PEEKS_UNCONTAMINATED):
                    raise ValueError(f"invalid_oos_peek_count_for_promotion: {oos_peek_count}")
                else:
                    verdict = "promotable"

    return StrategyValidationReport(
        engine_version=sp.engine_version_for_spec(spec),
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=spec_hash,
        hypothesis_family=hypothesis_family,
        objective_enum=spec.objective_enum,
        mode=mode,
        data_fingerprint=data_fp,
        perm_seed=perm_seed,
        data_tier=data_tier,
        survivorship_unverified=survivorship_unverified,
        dev_start=dev_mats.dates[dev_start_idx],
        dev_end=dev_mats.dates[dev_end_idx],
        oos_start=oos_start,
        oos_end=oos_res.oos_end if oos_res is not None else None,
        n_sessions_dev=n_dev,
        n_sessions_oos=oos_res.n_sessions if oos_res is not None else 0,
        embargo_sessions=emb,
        dev_activity=dev_activity,
        dev_benchmark=dev_bench,
        dev_hac_stage_a=dev_hac_a,
        dev_hac_stage_b=dev_hac_b,
        stat_obs_stage_a=stat_obs_a,
        stat_obs_stage_b=stat_obs_b,
        delta_ulcer_dev_stage_b_pct=delta_ulcer_dev,
        cagr_giveup_dev_stage_b_pp=cagr_giveup_dev,
        drawdown_constraints_pass=dd_constraints_pass,
        breakeven_linear=be_lin,
        breakeven_drawdown=be_dd,
        breakeven_pass=be_pass,
        null_tests=null_results,
        p_family=p_family,
        n_perm_total=n_perm_total,
        bootstrap_ci=boot_ci,
        dsr=dsr_res,
        walk_forward=wf_res,
        loco=loco_res,
        plateau=plateau_res,
        crisis_anatomy=crisis_rows,
        reality_gap_dev=rg_dev,
        dev_turn_ann=dev_turn_ann,
        dev_pass=dev_pass_out,
        fdr_pass=fdr_pass_out,
        oos_pass=oos_pass_out,
        oos=oos_res,
        verdict=verdict,
        evidence_grade=ev_grade,
        fail_reasons=tuple(fail_reasons),
        promotion_blocked_reason=prom_blocked,
        mdd_strat_dev_stage_b_frac=mdd_s_b,
        cagr_a_stage_b_pct=dev_bench.cagr_a_stage_b_pct,
        ulcer_a_stage_b_pct=dev_bench.ulcer_a_stage_b_pct,
        min_trl_sessions=dev_min_trl.min_trl_sessions,
        min_trl_passed=dev_min_trl.passed,
        min_trl_reason=dev_min_trl.reason,
        regime_collapse_detected=dev_vol_regime.regime_collapse_detected,
        worst_vol_regime_key=dev_vol_regime.worst_vol_regime_key,
        worst_vol_regime_active_cagr_pp=dev_vol_regime.worst_vol_regime_active_cagr_pp,
        dev_vol_regime_summary=dev_vol_regime.to_dict(),
        max_tolerable_dd_pct=resolved_max_dd_frac,
    )


__all__ = [
    "BESAG_CLIFFORD_STOP_K",
    "BOOTSTRAP_MEAN_BLOCK",
    "BOOTSTRAP_RESAMPLES",
    "BREAKEVEN_MIN_MULTIPLIER",
    "DEFAULT_MAX_TOLERABLE_DD_FRAC",
    "DEV_EXPOSURE_MAX",
    "DEV_EXPOSURE_MAX_MULTI_ASSET",
    "DEV_EXPOSURE_MIN",
    "DEV_MIN_TRL_ALPHA",
    "DEV_MIN_TRL_SR_BENCHMARK_ANN",
    "DEV_P_VALUE_THRESHOLD",
    "DIP_BUY_DEPLOY_EPS",
    "DSR_MIN_FAMILY_ROWS_FOR_EMP_VAR",
    "EVIDENCE_GRADE_CONSISTENT",
    "KNOWN_VOL_REGIMES",
    "LOCO_DRAWDOWN_MAX_CAGR_GIVEUP_PP",
    "LOCO_DRAWDOWN_MIN_CRISES_REDUCED",
    "LOCO_DRAWDOWN_ULCER_RATIO_CAP",
    "MATERIAL_REBALANCE_L1_THRESHOLD",
    "MAX_CAGR_GIVEUP_PP",
    "MIN_CIRCULAR_SHIFT_GAP",
    "MIN_DEV_MATERIAL_REBALANCES",
    "MIN_DEV_ROUND_TRIPS",
    "MIN_DIP_BUY_EPISODES",
    "MIN_HAC_SESSIONS",
    "MIN_MULTI_ASSET_L1_DISPERSION",
    "MIN_OOS_MATERIAL_REBALANCES",
    "MIN_OOS_SESSIONS",
    "MIN_OOS_SWITCHES",
    "NULL_MAX_DRAWS",
    "OOS_DRAWDOWN_BENCH_A_MIN_DD",
    "OOS_MDD_RATIO_CAP",
    "OOS_NET_ACTIVE_FLOOR",
    "OOS_SHARPE_Z_FLOOR",
    "OOS_TURNOVER_RATIO_CAP",
    "PLATEAU_MEDIAN_RETENTION_MIN",
    "PLATEAU_PASS_FRACTION_MIN",
    "PLATEAU_SMALL_N_MIN_RETENTION",
    "PLATEAU_VARIANT_RETENTION_FLOOR",
    "PLATEAU_WORST_RETENTION_FLOOR",
    "REGIME_COLLAPSE_ACTIVE_CAGR_PP",
    "REGIME_COLLAPSE_MIN_SESSIONS",
    "REGIME_COLLAPSE_SHARPE_FLOOR",
    "REQUIRED_PROMOTE_MC_ENGINES",
    "REQUIRED_REGIME_STRESS_SCENARIO",
    "SCHMITT_DELTA",
    "STRATEGY_CRISIS_ANATOMY_WINDOWS",
    "WHIPSAW_MAX_ROUND_TRIP_SESSIONS",
    "ZIGZAG_BEAR_THRESHOLD",
    "CrisisAnatomyRow",
    "DevMinTrlResult",
    "DevVolRegimeRow",
    "DevVolRegimeSummary",
    "HacSharpeResult",
    "LocoCrisisResult",
    "NullStatus",
    "NullTestResult",
    "PlateauVariantResult",
    "PolitisRomanoCiResult",
    "SchmittActivityResult",
    "StrategyDsrResult",
    "StrategyLocoResult",
    "StrategyOosResult",
    "StrategyPlateauResult",
    "StrategyValidationReport",
    "StrategyWalkForwardResult",
    "WalkForwardFoldResult",
    "WindowBenchmarkMetrics",
    "apply_perturbed_param",
    "compute_dev_min_trl",
    "compute_hac_sharpe",
    "compute_hac_sharpe_segmented",
    "compute_mertens_hac_se",
    "compute_politis_romano_ci",
    "compute_schmitt_switches",
    "compute_strategy_data_fingerprint",
    "compute_strategy_dsr",
    "compute_weight_vector_activity",
    "compute_window_benchmarks",
    "derive_strategy_hypothesis_family",
    "derive_sub_seed",
    "eval_stage_a_kernel",
    "evaluate_crisis_anatomy",
    "evaluate_dev_activity_gate",
    "evaluate_dev_risk_hard_gate",
    "evaluate_dev_vol_regime_summary",
    "evaluate_fresh_tail_oos",
    "evaluate_plateau_distribution",
    "evaluate_purged_walk_forward",
    "evaluate_strategy_loco",
    "evaluate_strategy_plateau",
    "extract_dip_buy_episodes",
    "resolve_dev_scored_cutoff",
    "resolve_strategy_data_tier",
    "run_matched_nulls",
    "validate_strategy",
]
