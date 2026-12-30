"""Protocol constants and frozen report dataclasses for `strategy_validation`.

Strictly pure Python (stdlib + sibling `app.domain.*` only, zero I/O, zero Pydantic,
zero `pandas`/`numpy`, zero `adjclose`, `BARE_IF_LIMIT = 0`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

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
CRISIS_CONSISTENCY_MIN_FRAC = 0.60
CRISIS_CONSISTENCY_MIN_COVERED = 1
BREAKEVEN_MIN_MULTIPLIER = 2.0

# Strict `strategy-proto-v1.6` Dev hard-gate thresholds (frozen v1.0..v1.5 constants untouched).
V16_MIN_DEV_ROUND_TRIPS = 40
V16_MIN_DEV_ROUND_TRIPS_PER_YEAR = 2.0
V16_MIN_DEV_MATERIAL_REBALANCES = 100
V16_MIN_DEV_MATERIAL_REBALANCES_PER_YEAR = 6.0
V16_DEV_EXPOSURE_MIN = 0.30
V16_MATCHED_ACTIVE_HAC_T_MIN = 2.0
V16_MATCHED_EX_IR_MIN = 0.20
V16_CALMAR_FLOOR = 0.50
V16_CALMAR_BENCH_MULT = 1.25
V16_MAX_DEV_MDD_FRAC = 0.25
V16_UPI_BENCH_MULT = 1.20
V16_BREAKEVEN_MIN_MULTIPLIER = 3.0
V16_DSR_MIN = 0.95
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
class ExposureMatchedBenchmarkResult:
    """`strategy-proto-v1.6` exposure-matched benchmark (`e_bar*bench + (1-e_bar)*cash`)."""

    e_bar: float
    n_sessions: int
    active_hac: HacSharpeResult
    active_hac_t: float | None
    ex_ir_raw: float | None
    ex_ir_hac: float | None
    cagr_strat_pct: float | None
    mdd_strat_frac: float | None
    calmar_strat: float | None
    ulcer_strat_pct: float | None
    ann_excess_cash_strat_pct: float | None
    upi_strat: float | None
    cagr_matched_pct: float | None
    mdd_matched_frac: float | None
    calmar_matched: float | None
    ulcer_matched_pct: float | None
    ann_excess_cash_matched_pct: float | None
    upi_matched: float | None
    cagr_cash_pct: float | None
    calmar_required: float | None
    upi_required: float | None
    matched_active_pass: bool
    calmar_pass: bool
    mdd_pass: bool
    upi_pass: bool
    fail_codes: tuple[str, ...]
    missing_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "e_bar": self.e_bar,
            "n_sessions": self.n_sessions,
            "active_hac": self.active_hac.to_dict(),
            "active_hac_t": self.active_hac_t,
            "ex_ir_raw": self.ex_ir_raw,
            "ex_ir_hac": self.ex_ir_hac,
            "cagr_strat_pct": self.cagr_strat_pct,
            "mdd_strat_frac": self.mdd_strat_frac,
            "calmar_strat": self.calmar_strat,
            "ulcer_strat_pct": self.ulcer_strat_pct,
            "ann_excess_cash_strat_pct": self.ann_excess_cash_strat_pct,
            "upi_strat": self.upi_strat,
            "cagr_matched_pct": self.cagr_matched_pct,
            "mdd_matched_frac": self.mdd_matched_frac,
            "calmar_matched": self.calmar_matched,
            "ulcer_matched_pct": self.ulcer_matched_pct,
            "ann_excess_cash_matched_pct": self.ann_excess_cash_matched_pct,
            "upi_matched": self.upi_matched,
            "cagr_cash_pct": self.cagr_cash_pct,
            "calmar_required": self.calmar_required,
            "upi_required": self.upi_required,
            "matched_active_pass": self.matched_active_pass,
            "calmar_pass": self.calmar_pass,
            "mdd_pass": self.mdd_pass,
            "upi_pass": self.upi_pass,
            "fail_codes": list(self.fail_codes),
            "missing_reason": self.missing_reason,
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
class CrisisConsistencyWindowResult:
    """Single historical crisis Ulcer comparison for `strategy-proto-v1.4` `drawdown` specs."""

    crisis_key: str
    start_date: str
    end_date: str
    covered: bool
    n_sessions: int
    ulcer_strat_pct: float | None
    ulcer_b_pct: float | None
    ulcer_lower: bool | None
    status: verify_core.CrisisStatus

    def to_dict(self) -> dict[str, Any]:
        return {
            "crisis_key": self.crisis_key,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "covered": self.covered,
            "n_sessions": self.n_sessions,
            "ulcer_strat_pct": self.ulcer_strat_pct,
            "ulcer_b_pct": self.ulcer_b_pct,
            "ulcer_lower": self.ulcer_lower,
            "status": self.status,
        }


@dataclass(frozen=True)
class StrategyCrisisConsistencyResult:
    """`strategy-proto-v1.4` drawdown robustness gate replacing LOCO."""

    windows: tuple[CrisisConsistencyWindowResult, ...]
    covered_crises: int
    crises_lower_ulcer: int
    win_fraction: float | None
    calm_sessions: int
    calm_cagr_giveup_pp: float | None
    passed: bool
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "windows": [w.to_dict() for w in self.windows],
            "covered_crises": self.covered_crises,
            "crises_lower_ulcer": self.crises_lower_ulcer,
            "win_fraction": self.win_fraction,
            "calm_sessions": self.calm_sessions,
            "calm_cagr_giveup_pp": self.calm_cagr_giveup_pp,
            "passed": self.passed,
            "reason": self.reason,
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
    crisis_consistency: StrategyCrisisConsistencyResult | None = None
    dev_long_history_index_tier: bool = False
    dev_gate_details: Mapping[str, Any] | None = None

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
        payload: dict[str, Any] = {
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
        if self.crisis_consistency is not None:
            payload["crisis_consistency"] = self.crisis_consistency.to_dict()
        else:
            pass
        if self.dev_long_history_index_tier:
            payload["dev_long_history_index_tier"] = True
        else:
            pass
        if self.dev_gate_details is not None:
            payload["dev_gate_details"] = dict(self.dev_gate_details)
        else:
            pass
        return payload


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
