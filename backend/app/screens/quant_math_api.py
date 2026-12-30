"""v4 Quant Math, Volatility-Regime Matrix, Ledger Verify & Monte Carlo Simulation HTTP API.

Provides:
- `GET  /api/ledger/verify` (read-only mirror of `tb ledger verify`)
- `GET  /api/math/cross-asset-profile` (read-only cross-asset PCA, Ledoit-Wolf & causal vol panel)
- `GET  /api/math/regime-matrix` (read-only 4-state vol-regime & cross-asset stability matrix)
- `POST /api/math/{metrics,factors,vol,cov,pca,stationarity,regime-matrix}` (stateless compute)
- `POST /api/simulations` (Monte Carlo engines + optional deterministic persistence)
- `GET  /api/simulations`, `GET /api/simulations/compare`, `GET /api/simulations/{run_id}`

Hard invariants:
- Strictly ZERO lookahead (`<= as_of`), ZERO OOS leakage (`split="dev_only"` physically truncates
  `< verify_core.FINAL_OOS_START` for any non-promoted strategy or event).
- Fail-closed JSON safety: every numeric value is a finite float or `None` (never `NaN`/`Inf`).
- Pure numerical computation delegates exclusively to `app.domain.{quant_math,regime_stability,
  monte_carlo,total_return,strategy_engine,events}`.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.data import store
from app.deps import (
    Conn,
    Now,
    ReadConn,
    _configured_tokens,
    _request_presents_agent_token,
    enforce_cli_human_privilege,
    get_now,
    require_human_privilege,
    require_write_token,
    resolve_request_actor,
)
from app.domain import events as ev
from app.domain import factor_screen as fs
from app.domain import monte_carlo as mc
from app.domain import quant_math as qm
from app.domain import regime_stability as rs
from app.domain import strategy_engine as eng
from app.domain import strategy_fast as sf
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain.bars import Bar
from app.screens import events as events_screen
from app.screens import memo
from app.screens import strategies as strategies_screen

router = APIRouter()

ReturnBasisSummary = Literal["total_return", "price_return_only", "mixed"]
SimEngineApi = Literal[
    "block_bootstrap",
    "cbb",
    "timing_jitter",
    "regime_stress",
    "garch_fhs",
    "joint_param",
]
SimSplitMode = Literal["dev_only", "full_unsealed"]
ActorType = Literal["human", "agent"]
HistSource = Literal["empirical", "synthetic_quantile"]
PreviewMcMethod = Literal["block_bootstrap", "regime_stress", "garch_fhs"]

CROSS_ASSET_CLASS_MAP: dict[str, rs.AssetClass] = {
    "SPY": "us_equities",
    "QQQ": "us_equities",
    "IWM": "us_equities",
    "RSP": "us_equities",
    "MTUM": "us_equities",
    "USMV": "us_equities",
    "XLK": "sectors",
    "XLC": "sectors",
    "XLY": "sectors",
    "XLP": "sectors",
    "XLE": "sectors",
    "XLF": "sectors",
    "XLV": "sectors",
    "XLI": "sectors",
    "XLB": "sectors",
    "XLU": "sectors",
    "XLRE": "sectors",
    "SMH": "sectors",
    "SOXX": "sectors",
    "IGV": "sectors",
    "ITA": "sectors",
    "XBI": "sectors",
    "KRE": "sectors",
    "TLT": "treasuries",
    "IEF": "treasuries",
    "SHY": "treasuries",
    "HYG": "credit",
    "LQD": "credit",
    "GLD": "gold_metals",
    "SLV": "gold_metals",
    "USO": "commodities_fx",
    "DBC": "commodities_fx",
    "UUP": "commodities_fx",
    "EFA": "intl_equities",
    "EEM": "intl_equities",
}

DEFAULT_CROSS_ASSET_PANEL: tuple[str, ...] = (
    "SPY",
    "QQQ",
    "IWM",
    "RSP",
    "TLT",
    "IEF",
    "HYG",
    "GLD",
    "SLV",
    "XLK",
    "XLF",
    "XLE",
    "XLV",
    "XLI",
    "XLP",
    "XLU",
    "SMH",
    "EFA",
    "EEM",
)

DEFAULT_VOL_SERIES_SYMBOLS: tuple[str, ...] = ("SPY", "QQQ", "TLT", "GLD")
DEFAULT_FACTOR_SYMBOLS: tuple[str, ...] = ("SPY", "QQQ", "IWM", "TLT")

_DOMAIN_TO_API_ENGINE: dict[str, SimEngineApi] = {
    "stationary_block_bootstrap": "block_bootstrap",
    "circular_block_bootstrap": "cbb",
    "timing_friction_jitter": "timing_jitter",
    "regime_markov_stress": "regime_stress",
    "garch_fhs_stress": "garch_fhs",
}


# ---------------------------------------------------------------------------
# Pydantic Request / Response Models
# ---------------------------------------------------------------------------


class _BaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LedgerChainSectionModel(BaseModel):
    valid: bool
    status: Literal["ok", "corrupt"]
    count: int
    head_id: int | None
    head_hash: str | None
    errors: list[str]


class LedgerDividendsSectionModel(BaseModel):
    checked: bool
    sanity_ok: bool
    coverage_symbols: int
    dividend_rows: int
    invalid_coverage_rows: int
    orphan_dividend_rows: int
    non_positive_rows: int
    unmatched_ex_date_rows: int
    errors: list[str]


class LedgerVerifyResponse(BaseModel):
    schema_version: Literal["tb.ledger.verify/1"] = "tb.ledger.verify/1"
    all_valid: bool
    status: Literal["ok", "corrupt"]
    as_of: str | None
    db_user_version: int | None
    generation: int
    event_trials: LedgerChainSectionModel
    strategy_trials: LedgerChainSectionModel
    dividends: LedgerDividendsSectionModel
    warnings: list[str] = Field(default_factory=list)


class LedoitWolfSummaryModel(BaseModel):
    shrinkage_delta: float | None
    cond_sample: float | None
    cond_shrunk: float | None
    symbols: list[str]
    corr_matrix: list[list[float]]


class VolRecentPointModel(BaseModel):
    date: str
    ewma_vol_pct: float | None
    realized_21d_pct: float | None


class VolSeriesItemModel(BaseModel):
    symbol: str
    ann_vol_pct: float | None
    ewma_vol_pct: float | None
    garch_vol_pct: float | None
    vol_drag_pct: float | None
    regime_label: rs.VolRegime
    recent_points: list[VolRecentPointModel]


PcaVerdictLevel = Literal["red", "amber", "green"]


class PcaVerdictModel(BaseModel):
    verdict_level: PcaVerdictLevel
    verdict_headline: str
    spy_tlt_corr: float | None = None
    spy_tlt_hedge_label: str


class CrossAssetProfileResponse(BaseModel):
    schema_version: Literal["tb.math.cross_asset/1"] = "tb.math.cross_asset/1"
    as_of: str | None
    window: int
    return_basis: ReturnBasisSummary
    symbols: list[str]
    asset_classes: dict[str, str]
    pca: dict[str, Any] | None
    pca_verdict: PcaVerdictModel | None = None
    ledoit_wolf: LedoitWolfSummaryModel | None
    vol_series: list[VolSeriesItemModel]


class MathMetricsRequest(_BaseRequest):
    returns: list[float] | None = None
    symbol: str | None = None
    strategy_id: int | None = None
    as_of: str | None = None
    window: int | None = Field(default=None, ge=5, le=5000)
    sr_benchmark_ann: float = 0.0
    alpha: float = Field(default=0.05, gt=0.0, lt=0.5)
    use_hac: bool = True
    top_n: int = Field(default=5, ge=1, le=20)
    levels: list[float] = Field(default_factory=lambda: [0.95, 0.99])


class MathFactorsRequest(_BaseRequest):
    strategy_returns: list[float] | None = None
    strategy_id: int | None = None
    symbol: str | None = None
    factor_returns: dict[str, list[float]] | None = None
    factor_symbols: list[str] | None = None
    as_of: str | None = None
    window: int | None = Field(default=None, ge=20, le=5000)


class MathFactorScreenRequest(_BaseRequest):
    expression: str = Field(min_length=1, max_length=fs.MAX_EXPR_CHARS)
    name: str | None = Field(default=None, max_length=120)
    symbols: list[str] = Field(default_factory=list)
    returns_2d: list[list[float | None]] | None = None
    dates: list[str] | None = None
    benchmark_symbols: list[str] = Field(default_factory=lambda: list(DEFAULT_FACTOR_SYMBOLS))
    benchmark_returns: dict[str, list[float | None]] | None = None
    registry_returns: dict[str, list[float | None]] | None = None
    embargo_sessions: int = Field(default=fs.MIN_EMBARGO_SESSIONS, ge=21, le=252)
    as_of: str | None = None
    window: int = Field(default=5000, ge=80, le=5000)
    track: fs.EvalTrack = "cross_sectional"
    include_mimic_returns: bool = False


class FactorHorizonStatsModel(BaseModel):
    horizon: int
    rank_ic_mean: float | None = None
    rank_ic_std: float | None = None
    rank_ic_ir: float | None = None
    rank_ic_n_dates: int
    ts_ic_mean: float | None = None
    ts_ic_n_assets: int
    ts_ic_hac_t_stat: float | None = None


class FactorScreenResultModel(BaseModel):
    version: str
    valid: bool
    passed: bool
    missing_reason: str | None = None
    expression: str
    ast_depth: int | None = None
    ast_nodes: int | None = None
    dev_cutoff: str
    embargo_sessions: int
    n_sessions_input: int
    n_sessions_used: int
    n_assets: int
    start_date: str | None = None
    end_date: str | None = None
    by_horizon: dict[str, FactorHorizonStatsModel]
    selected_horizon: int | None = None
    n_horizons_tested: int = 0
    eval_track: fs.EvalTrack = "cross_sectional"
    rank_ic_mean: float | None = None
    rank_ic_ir: float | None = None
    ts_ic_mean: float | None = None
    ts_ic_hac_t_stat: float | None = None
    ic_decay: dict[str, float | None]
    lag1_autocorr: float | None = None
    max_corr_registry: float | None = None
    hac_alpha_ann_pct: float | None = None
    hac_alpha_t_stat: float | None = None
    hac_alpha_p_value: float | None = None
    hac_alpha_net_t_stat: float | None = None
    mimic_turnover_ann: float | None = None
    cs_ic_hac_t_stat: float | None = None
    proto_v1_passed: bool = False
    proto_v1_verdict: str | None = None
    proto_v1_fail_reasons: list[str] = Field(default_factory=list)
    ols_r_squared: float | None = None
    ols_condition_number: float | None = None
    ols_valid: bool
    ols_missing_reason: str | None = None
    checks: dict[str, bool]
    failed_reasons: list[str]


class MathFactorScreenResponse(BaseModel):
    schema_version: Literal["tb.math.factor_screen/1"] = "tb.math.factor_screen/1"
    name: str | None = None
    oos_accessed: Literal[False] = False
    dev_cutoff: str
    embargo_sessions: int
    return_basis: str
    as_of: str | None = None
    symbols: list[str]
    result: FactorScreenResultModel


class MathVolRequest(_BaseRequest):
    returns: list[float] | None = None
    symbol: str | None = None
    as_of: str | None = None
    window: int | None = Field(default=None, ge=20, le=5000)
    lam: float = Field(default=0.94, gt=0.0, lt=1.0)
    seed_window: int = Field(default=20, ge=2, le=252)
    dist: qm.GarchDist = "normal"
    fit_mle: bool = True
    causal_garch: bool = False
    tail_points: int = Field(default=63, ge=1, le=504)


class MathCovRequest(_BaseRequest):
    symbols: list[str] = Field(default_factory=list)
    returns_2d: list[list[float]] | None = None
    dates: list[str] | None = None
    target: qm.ShrinkageTarget = "scaled_identity"
    as_of: str | None = None
    window: int = Field(default=252, ge=20, le=2520)
    rolling_window: int | None = Field(default=None, ge=20, le=1260)


class MathPcaRequest(_BaseRequest):
    symbols: list[str] = Field(default_factory=list)
    returns_2d: list[list[float]] | None = None
    use_ledoit_wolf: bool = True
    target: qm.ShrinkageTarget = "scaled_identity"
    portfolio_weights: dict[str, float] | list[float] | None = None
    as_of: str | None = None
    window: int = Field(default=252, ge=20, le=2520)


class MathStationarityRequest(_BaseRequest):
    series: list[float] | None = None
    symbol: str | None = None
    series_key: str | None = None
    use_returns: bool = False
    as_of: str | None = None
    window: int | None = Field(default=None, ge=20, le=5000)
    max_acf_lag: int = Field(default=21, ge=1, le=63)
    adf_regression: qm.AdfRegression = "c"
    adf_autolag: qm.AdfAutolag = "AIC"
    adf_max_lag: int | None = Field(default=None, ge=0, le=60)


class MathRegimeMatrixRequest(_BaseRequest):
    strategy_id: int | None = None
    event_id: int | None = None
    dates: list[str] | None = None
    strategy_returns: list[float] | None = None
    benchmark_returns: list[float] | None = None
    regime_labels: list[rs.VolRegime] | None = None
    exposures: list[float] | None = None
    turnovers: list[float] | None = None
    basis: rs.RegimeBasis = "vix_hybrid"
    split: SimSplitMode = "dev_only"
    include_cross_asset: bool = False
    cross_asset_symbols: list[str] | None = None
    as_of: str | None = None
    min_regime_covered_sessions: int = Field(default=63, ge=2, le=500)


class RegimeMatrixResponse(BaseModel):
    schema_version: Literal["tb.math.regime_matrix/1"] = "tb.math.regime_matrix/1"
    split: SimSplitMode
    basis: str
    as_of: str | None = None
    stability: dict[str, Any] | None
    cross_asset: dict[str, Any] | None


class SimulationRunRequest(_BaseRequest):
    strategy_id: int | None = None
    event_id: int | None = None
    strategy_returns: list[float] | None = None
    benchmark_returns: list[float] | None = None
    dates: list[str] | None = None
    target_weights: list[list[float]] | None = None
    asset_tr_returns: list[list[float]] | None = None
    cash_returns: list[float] | None = None
    spec_hash: str | None = None
    method: SimEngineApi = "block_bootstrap"
    scenario: mc.VolStressScenario = "empirical_markov"
    innovations: mc.GarchInnovations = "empirical_fhs"
    student_t_df: float = Field(default=4.0, gt=2.0, le=100.0)
    vol_scale: float = Field(default=1.0, gt=0.0, le=10.0)
    mean_block_length: int | None = Field(default=None, ge=2, le=252)
    base_friction_bps: float = Field(default=6.0, ge=0.0, le=200.0)
    perturbation_fraction: float = Field(default=0.20, gt=0.0, lt=1.0)
    n_draws: int | None = Field(default=None, ge=4, le=512)
    n_paths: int = Field(default=2000, ge=50, le=20000)
    horizon_sessions: int | None = Field(default=None, ge=5, le=2520)
    ruin_threshold_pct: float = Field(default=50.0, gt=0.0, le=100.0)
    split: SimSplitMode = "dev_only"
    as_of: str | None = None
    save: bool = False
    force_new: bool = False
    actor: ActorType = "agent"
    actor_id: str | None = None


class SimulationHistogramModel(BaseModel):
    bin_edges: list[float]
    counts: list[int]


class SimulationRunItem(BaseModel):
    id: int | None
    created_at: str
    mc_version: str
    engine: SimEngineApi
    scenario_id: str
    strategy_id: int | None
    event_id: int | None
    spec_hash: str
    data_fingerprint: str
    config_hash: str
    mc_seed: str
    split: SimSplitMode
    n_paths: int
    horizon_sessions: int
    actor: ActorType
    actor_id: str | None
    saved: bool = True
    idempotent_replay: bool = False
    hist_source: HistSource = "empirical"
    has_sample_paths: bool = False
    terminal_cagr_hist: SimulationHistogramModel | None = None
    terminal_mdd_hist: SimulationHistogramModel | None = None
    terminal_tuw_hist: SimulationHistogramModel | None = None
    report: dict[str, Any]


class RealizedComparisonCurveModel(BaseModel):
    """Trailing recent realized strategy curve aligned to MC fan steps (never earliest slice)."""

    start_date: str
    end_date: str
    n_sessions: int
    window_label: str
    steps: list[int] = Field(default_factory=list)
    dates: list[str] = Field(default_factory=list)
    equity: list[float] = Field(default_factory=list)
    drawdown_pct: list[float] = Field(default_factory=list)
    bench_equity: list[float] | None = None
    terminal_return_pct: float
    max_drawdown_pct: float


class MonteCarloPreviewResponse(BaseModel):
    """Stateless read-only interactive Monte Carlo preview (`<1s`, zero SQLite writes)."""

    schema_version: Literal["tb.math.mc_preview/1"] = "tb.math.mc_preview/1"
    strategy_id: int
    strategy_key: str
    strategy_name: str
    method: PreviewMcMethod
    split: SimSplitMode
    oos_start: str = verify_core.FINAL_OOS_START
    horizon_sessions: int
    n_paths: int
    vol_scale: float
    seed: int
    mc_seed: str
    n_obs_input: int
    mean_block_length: int | None = None
    assumptions_note: str
    hist_source: HistSource = "empirical"
    has_sample_paths: bool = True
    equity_fan: list[dict[str, Any]] = Field(default_factory=list)
    drawdown_fan: list[dict[str, Any]] = Field(default_factory=list)
    sample_paths: list[list[float]] = Field(default_factory=list)
    sample_dd_paths: list[list[float]] = Field(default_factory=list)
    sample_path_steps: list[int] = Field(default_factory=list)
    sample_path_tags: list[str] = Field(default_factory=list)
    terminal_cagr_hist: SimulationHistogramModel | None = None
    terminal_mdd_hist: SimulationHistogramModel | None = None
    terminal_tuw_hist: SimulationHistogramModel | None = None
    realized_curve: RealizedComparisonCurveModel | None = None
    report: dict[str, Any]


class SimulationsListResponse(BaseModel):
    schema_version: Literal["tb.simulations/1"] = "tb.simulations/1"
    items: list[SimulationRunItem]


class SimulationCompareResponse(BaseModel):
    schema_version: Literal["tb.simulations.compare/1"] = "tb.simulations.compare/1"
    run_a: SimulationRunItem
    run_b: SimulationRunItem
    deltas_b_minus_a: dict[str, float | None]


# ---------------------------------------------------------------------------
# Internal Helpers: Safe Numerics, Point-in-Time Returns, Causal Regimes
# ---------------------------------------------------------------------------


def _finite(val: float | int | np.floating[Any] | None) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    else:
        fval = float(val)
        return fval if math.isfinite(fval) else None


def _is_iso_day(raw: Any) -> bool:
    if not isinstance(raw, str) or len(raw) != 10:
        return False
    else:
        pass
    try:
        return date.fromisoformat(raw).isoformat() == raw
    except ValueError:
        return False


def _validate_iso_day(raw: str | None, *, name: str = "as_of") -> str | None:
    if raw is None:
        return None
    else:
        pass
    cleaned = raw.strip()
    if not cleaned:
        return None
    else:
        pass
    if not _is_iso_day(cleaned):
        raise ValueError(f"{name} 必须为合法日期 YYYY-MM-DD，收到 {raw!r}")
    else:
        return cleaned


def _audit_dividends_db(conn: sqlite3.Connection) -> tuple[dict[str, Any], list[str]]:
    """Read-only sanity audit of `dividends` and `dividend_coverage` tables."""
    warnings: list[str] = []
    errors: list[str] = []
    tables = {
        str(r[0])
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name IN ('dividends', 'dividend_coverage')"
        )
    }
    if "dividends" not in tables or "dividend_coverage" not in tables:
        missing = sorted({"dividends", "dividend_coverage"} - tables)
        errors.append(f"缺少分红事实或覆盖表：{', '.join(missing)}")
        return (
            {
                "checked": True,
                "sanity_ok": False,
                "coverage_symbols": 0,
                "dividend_rows": 0,
                "invalid_coverage_rows": 0,
                "orphan_dividend_rows": 0,
                "non_positive_rows": 0,
                "unmatched_ex_date_rows": 0,
                "errors": errors,
            },
            warnings,
        )
    else:
        pass

    cov_rows = list(
        conn.execute("SELECT symbol, synced_from, synced_to, source FROM dividend_coverage")
    )
    cov_by_sym: dict[str, tuple[str, str]] = {}
    invalid_cov = 0
    for r in cov_rows:
        sym = str(r["symbol"])
        s_from = r["synced_from"]
        s_to = r["synced_to"]
        if not _is_iso_day(s_from) or not _is_iso_day(s_to) or str(s_from) > str(s_to):
            invalid_cov += 1
            errors.append(f"dividend_coverage 区间非法：{sym} ({s_from}..{s_to})")
        else:
            cov_by_sym[sym] = (str(s_from), str(s_to))

    div_rows = list(conn.execute("SELECT symbol, ex_date, cash_amount FROM dividends"))
    non_positive = 0
    orphan_rows = 0
    for r in div_rows:
        sym = str(r["symbol"])
        ex_date = r["ex_date"]
        amt = r["cash_amount"]
        amt_ok = (
            isinstance(amt, (int, float))
            and not isinstance(amt, bool)
            and math.isfinite(float(amt))
            and float(amt) > 0.0
        )
        if not amt_ok:
            non_positive += 1
            errors.append(f"dividends 金额非法：{sym} {ex_date} cash_amount={amt!r}")
        else:
            pass
        if not _is_iso_day(ex_date):
            orphan_rows += 1
            errors.append(f"dividends 除息日格式非法：{sym} ex_date={ex_date!r}")
        else:
            span = cov_by_sym.get(sym)
            if span is None or str(ex_date) < span[0] or str(ex_date) > span[1]:
                orphan_rows += 1
                errors.append(
                    f"dividends 孤立或越界记录：{sym} {ex_date}（覆盖区间：{span or '无'}）"
                )
            else:
                pass

    unmatched_row = conn.execute(
        "SELECT COUNT(*) FROM dividends d "
        "LEFT JOIN daily_bars b ON b.symbol = d.symbol AND b.date = d.ex_date "
        "WHERE b.symbol IS NULL"
    ).fetchone()
    unmatched_count = int(unmatched_row[0]) if unmatched_row is not None else 0
    if unmatched_count > 0:
        warnings.append(
            f"存在 {unmatched_count} 条分红除息日在 daily_bars 中无对应日线"
            "（对应策略 total_return 核算将按协议 fail-closed）"
        )
    else:
        pass

    return (
        {
            "checked": True,
            "sanity_ok": len(errors) == 0,
            "coverage_symbols": len(cov_rows),
            "dividend_rows": len(div_rows),
            "invalid_coverage_rows": invalid_cov,
            "orphan_dividend_rows": orphan_rows,
            "non_positive_rows": non_positive,
            "unmatched_ex_date_rows": unmatched_count,
            "errors": errors[:50],
        },
        warnings,
    )


def _ledger_chain_head(
    conn: sqlite3.Connection, table_name: str
) -> tuple[int, int | None, str | None]:
    cnt_row = conn.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()
    count = int(cnt_row[0]) if cnt_row is not None else 0
    head = conn.execute(
        f"SELECT id, row_hash FROM {table_name} ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if head is None:
        return count, None, None
    else:
        return count, int(head["id"]), str(head["row_hash"])


_UPSTREAM_EVENT_CHAIN_PREFIX = "上游 event_trials 链异常："


def build_ledger_verify(conn: sqlite3.Connection) -> LedgerVerifyResponse:
    """Shared read-only ledger & dividend integrity verifier for HTTP and CLI."""
    # `verify_strategy_trial_chain` unconditionally runs `verify_event_trial_chain` at step 9
    # and prefixes every upstream event error with `_UPSTREAM_EVENT_CHAIN_PREFIX`, so calling it
    # once verifies both chains without scanning `event_trials` twice.
    st_ok, st_errors = store.verify_strategy_trial_chain(conn)
    ev_errors = [
        err[len(_UPSTREAM_EVENT_CHAIN_PREFIX) :]
        for err in st_errors
        if err.startswith(_UPSTREAM_EVENT_CHAIN_PREFIX)
    ]
    ev_ok = len(ev_errors) == 0
    ev_count, ev_head_id, ev_head_hash = _ledger_chain_head(conn, "event_trials")
    st_count, st_head_id, st_head_hash = _ledger_chain_head(conn, "strategy_trials")
    div_dict, div_warnings = _audit_dividends_db(conn)

    uv_row = conn.execute("PRAGMA user_version").fetchone()
    schema_user_version = int(uv_row[0]) if uv_row is not None else None
    generation = store.read_generation(conn)
    latest = store.last_closes(conn, "SPY", n=1)
    as_of = latest[0][0] if latest else None

    all_valid = bool(ev_ok and st_ok and div_dict["sanity_ok"])
    return LedgerVerifyResponse(
        all_valid=all_valid,
        status="ok" if all_valid else "corrupt",
        as_of=as_of,
        db_user_version=schema_user_version,
        generation=generation,
        event_trials=LedgerChainSectionModel(
            valid=ev_ok,
            status="ok" if ev_ok else "corrupt",
            count=ev_count,
            head_id=ev_head_id,
            head_hash=ev_head_hash,
            errors=ev_errors,
        ),
        strategy_trials=LedgerChainSectionModel(
            valid=st_ok,
            status="ok" if st_ok else "corrupt",
            count=st_count,
            head_id=st_head_id,
            head_hash=st_head_hash,
            errors=st_errors,
        ),
        dividends=LedgerDividendsSectionModel(**div_dict),
        warnings=div_warnings,
    )


def _load_symbol_returns(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    as_of: str | None = None,
    max_date_exclusive: str | None = None,
) -> tuple[list[str], list[float], tr.ReturnBasis]:
    """Load strictly point-in-time daily returns (total return if dividend-covered else price)."""
    sym = symbol.strip().upper()
    raw_bars = store.get_bars(conn, sym)
    bars: list[Bar] = []
    for b in raw_bars:
        if (as_of is not None and b.date > as_of) or (
            max_date_exclusive is not None and b.date >= max_date_exclusive
        ):
            continue
        else:
            pass
        if math.isfinite(b.close) and b.close > 0.0:
            bars.append(b)
        else:
            pass

    if len(bars) < 2:
        return [], [], "price_return_only"
    else:
        pass

    start_d = bars[0].date
    end_d = bars[-1].date
    bar_dates = {b.date for b in bars}
    cov = store.get_dividend_coverage(conn, sym)
    use_tr = False
    divs_map: dict[str, float] = {}
    if cov is not None and cov[0] <= start_d and cov[1] >= end_d:
        raw_divs = store.get_dividends(conn, sym, start_date=start_d, end_date=end_d)
        if all(d in bar_dates for d, _ in raw_divs):
            use_tr = True
            divs_map = {d: float(amt) for d, amt in raw_divs}
        else:
            pass
    else:
        pass

    dates: list[str] = []
    rets: list[float] = []
    for idx in range(1, len(bars)):
        prev_c = bars[idx - 1].close
        cur_b = bars[idx]
        div_cash = divs_map.get(cur_b.date, 0.0) if use_tr else 0.0
        r = (cur_b.close + div_cash) / prev_c - 1.0
        if math.isfinite(r):
            dates.append(cur_b.date)
            rets.append(float(r))
        else:
            pass

    basis: tr.ReturnBasis = "total_return" if use_tr else "price_return_only"
    return dates, rets, basis


def _combine_return_bases(bases: Sequence[tr.ReturnBasis]) -> ReturnBasisSummary:
    unique = set(bases)
    if not unique:
        return "price_return_only"
    elif unique == {"total_return"}:
        return "total_return"
    elif unique == {"price_return_only"}:
        return "price_return_only"
    else:
        return "mixed"


def _align_symbol_return_panel(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
    *,
    as_of: str | None,
    window: int,
    max_date_exclusive: str | None = None,
    join: Literal["inner", "outer"] = "inner",
    min_finite_symbols: int = fs.MIN_CS_ASSETS,
    loaded_out: dict[str, tuple[list[str], list[float], tr.ReturnBasis]] | None = None,
) -> tuple[list[str], list[str], np.ndarray, ReturnBasisSummary]:
    """Align `(T, N)` return matrix strictly `<= as_of` (`inner` default; `outer` uses `NaN`)."""
    cleaned_syms = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
    per_sym_map: dict[str, dict[str, float]] = {}
    kept_syms: list[str] = []
    bases: list[tr.ReturnBasis] = []

    for sym in cleaned_syms:
        d_list, r_list, basis = _load_symbol_returns(
            conn, sym, as_of=as_of, max_date_exclusive=max_date_exclusive
        )
        if loaded_out is not None:
            loaded_out[sym] = (d_list, r_list, basis)
        else:
            pass
        if len(d_list) >= 20:
            per_sym_map[sym] = dict(zip(d_list, r_list, strict=True))
            kept_syms.append(sym)
            bases.append(basis)
        else:
            pass

    if not kept_syms:
        return [], [], np.empty((0, 0), dtype=np.float64), "price_return_only"
    else:
        pass

    if join == "outer":
        union_dates: set[str] = set()
        for sym in kept_syms:
            union_dates.update(per_sym_map[sym].keys())
        ordered = []
        for d_str in sorted(union_dates):
            if max_date_exclusive is not None and d_str >= max_date_exclusive:
                continue
            else:
                pass
            finite_cnt = 0
            for sym in kept_syms:
                rv = per_sym_map[sym].get(d_str)
                if rv is not None and math.isfinite(rv):
                    finite_cnt += 1
                else:
                    pass
            if finite_cnt >= min_finite_symbols:
                ordered.append(d_str)
            else:
                pass
    else:
        common_dates: set[str] = set(per_sym_map[kept_syms[0]].keys())
        for sym in kept_syms[1:]:
            common_dates.intersection_update(per_sym_map[sym].keys())
        ordered = sorted(common_dates)

    if len(ordered) > window:
        ordered = ordered[-window:]
    else:
        pass
    if not ordered:
        return [], kept_syms, np.empty((0, len(kept_syms)), dtype=np.float64), "price_return_only"
    else:
        pass

    mat = np.full((len(ordered), len(kept_syms)), np.nan, dtype=np.float64)
    for col_idx, sym in enumerate(kept_syms):
        dmap = per_sym_map[sym]
        for row_idx, d_str in enumerate(ordered):
            val = dmap.get(d_str)
            if val is not None and math.isfinite(val):
                mat[row_idx, col_idx] = val
            else:
                pass
    return ordered, kept_syms, mat, _combine_return_bases(bases)


def _compute_pca_verdict(
    pca_res: qm.PcaProfileResult,
    *,
    corr_symbols: Sequence[str] = (),
    corr_matrix: Sequence[Sequence[float]] | None = None,
) -> PcaVerdictModel:
    """Deterministic 1-line Chinese PCA concentration & SPY/TLT hedge verdict."""
    spy_tlt_corr: float | None = None
    if corr_matrix is not None and corr_symbols:
        sym_list = [str(s).upper() for s in corr_symbols]
        if "SPY" in sym_list and "TLT" in sym_list:
            i = sym_list.index("SPY")
            j = sym_list.index("TLT")
            if i < len(corr_matrix) and j < len(corr_matrix[i]):
                c_val = _finite(corr_matrix[i][j])
                if c_val is not None:
                    spy_tlt_corr = round(max(-1.0, min(1.0, c_val)), 3)
                else:
                    pass
            else:
                pass
        else:
            pass
    else:
        pass

    if spy_tlt_corr is None:
        hedge_label = "股债对冲样本缺失"
    elif spy_tlt_corr <= -0.20:
        hedge_label = f"股债负相关（{spy_tlt_corr:+.2f}，对冲有效）"
    elif spy_tlt_corr < 0.20:
        hedge_label = f"股债弱相关（{spy_tlt_corr:+.2f}，对冲中性）"
    else:
        hedge_label = f"股债正相关（{spy_tlt_corr:+.2f}，对冲失效）"

    pc1 = _finite(pca_res.pc1_explained_pct)
    n_eff = _finite(pca_res.n_eff_shannon)
    if n_eff is None:
        n_eff = _finite(pca_res.n_eff_pr)
    else:
        pass
    ar = _finite(pca_res.absorption_ratio)
    n_assets = int(pca_res.n_assets)
    eff_ratio = (n_eff / float(n_assets)) if (n_eff is not None and n_assets > 0) else None

    pc1_txt = f"{pc1:.1f}%" if pc1 is not None else "—"
    neff_txt = f"{n_eff:.1f}/{n_assets}" if (n_eff is not None and n_assets > 0) else "—"

    is_red = (
        (pc1 is not None and pc1 >= 55.0)
        or (ar is not None and ar >= 0.80)
        or (n_eff is not None and n_assets >= 6 and n_eff <= 2.5)
        or (pc1 is not None and pc1 >= 45.0 and spy_tlt_corr is not None and spy_tlt_corr >= 0.25)
    )
    is_amber = (
        (pc1 is not None and pc1 >= 38.0)
        or (ar is not None and ar >= 0.65)
        or (spy_tlt_corr is not None and spy_tlt_corr >= 0.20)
        or (eff_ratio is not None and eff_ratio < 0.30)
    )

    if is_red:
        level: PcaVerdictLevel = "red"
        headline = f"高宏观共振：PC1 解释 {pc1_txt} 方差，有效独立押注 {neff_txt}，{hedge_label}。"
    elif is_amber:
        level = "amber"
        headline = (
            f"相关性偏集中：PC1 解释 {pc1_txt} 方差，有效独立押注 {neff_txt}，{hedge_label}。"
        )
    else:
        level = "green"
        headline = (
            f"跨资产分散度良好：PC1 解释 {pc1_txt} 方差，有效独立押注 {neff_txt}，{hedge_label}。"
        )

    return PcaVerdictModel(
        verdict_level=level,
        verdict_headline=headline,
        spy_tlt_corr=spy_tlt_corr,
        spy_tlt_hedge_label=hedge_label,
    )


def _format_pca_dict(
    pca_res: qm.PcaProfileResult,
    *,
    verdict: PcaVerdictModel | None = None,
) -> dict[str, Any]:
    """Serialize `PcaProfileResult` keeping domain keys plus `component` alias & 1-line verdict."""
    raw = pca_res.to_dict()
    loadings_out: list[dict[str, Any]] = []
    for item in raw.get("top_loadings", []):
        if isinstance(item, Mapping):
            comp_idx = item.get("component_index")
            loadings_out.append(
                {
                    **dict(item),
                    "component": comp_idx,
                }
            )
        else:
            pass
    raw["top_loadings"] = loadings_out
    if verdict is not None:
        raw["verdict_level"] = verdict.verdict_level
        raw["verdict_headline"] = verdict.verdict_headline
        raw["spy_tlt_corr"] = verdict.spy_tlt_corr
        raw["spy_tlt_hedge_label"] = verdict.spy_tlt_hedge_label
    else:
        pass
    return raw


def _rolling_realized_21d(returns: Sequence[float]) -> list[float | None]:
    out: list[float | None] = []
    win = 21
    arr = np.asarray(returns, dtype=np.float64)
    for idx in range(len(returns)):
        if idx + 1 < win:
            out.append(None)
        else:
            seg = arr[idx + 1 - win : idx + 1]
            std = float(np.std(seg, ddof=1))
            out.append(_finite(std * qm.SQRT_252 * 100.0))
    return out


def _load_vix_maps(
    conn: sqlite3.Connection,
    cutoff: str | None,
) -> tuple[dict[str, float], dict[str, float]]:
    """Load strictly point-in-time `VIX` and `VIX3M` lookup maps (`<= cutoff`)."""
    vix_map = {
        b.date: float(b.close)
        for b in store.get_bars(conn, "VIX")
        if (cutoff is None or b.date <= cutoff) and math.isfinite(b.close) and b.close > 0.0
    }
    vix3m_pts = store.get_series(conn, "CBOE_VIX3M") or store.get_series(conn, "VIX3M")
    vix3m_map = {
        d: float(v)
        for d, v in vix3m_pts
        if (cutoff is None or d <= cutoff) and math.isfinite(v) and v > 0.0
    }
    return vix_map, vix3m_map


def _load_vix_aligned(
    conn: sqlite3.Connection,
    dates: Sequence[str],
    *,
    preloaded_vix: tuple[Mapping[str, float], Mapping[str, float]] | None = None,
) -> tuple[list[float | None], list[float | None], int]:
    """Load strictly aligned `VIX` and `VIX3M` series on `dates` (`<= dates[-1]`)."""
    if not dates:
        return [], [], 0
    else:
        pass
    if preloaded_vix is not None:
        vix_map, vix3m_map = preloaded_vix
    else:
        vix_map, vix3m_map = _load_vix_maps(conn, dates[-1])
    vix_aligned = [vix_map.get(d) for d in dates]
    vix3m_aligned = [vix3m_map.get(d) for d in dates]
    n_vix = sum(1 for v in vix_aligned if v is not None)
    return vix_aligned, vix3m_aligned, n_vix


def _classify_regimes_for_dates(
    conn: sqlite3.Connection,
    dates: Sequence[str],
    bench_returns: Sequence[float],
    *,
    basis: rs.RegimeBasis = "vix_hybrid",
    preloaded_vix: tuple[Mapping[str, float], Mapping[str, float]] | None = None,
) -> tuple[tuple[rs.VolRegime, ...], str]:
    """Classify strictly causal volatility regimes for `dates` with automatic clean fallback."""
    n_obs = len(dates)
    if n_obs == 0:
        return (), basis
    else:
        pass
    eff_min_obs = min(rs.DEFAULT_MIN_OBS, max(20, n_obs // 4))
    eff_window = max(eff_min_obs, min(rs.DEFAULT_ROLLING_WINDOW, n_obs))

    if basis == "vix_hybrid":
        vix_vals, vix3m_vals, n_vix = _load_vix_aligned(conn, dates, preloaded_vix=preloaded_vix)
        if n_vix >= eff_min_obs + 1:
            cls = rs.classify_causal_vol_regimes(
                regime_basis="vix_hybrid",
                vix=vix_vals,
                vix3m=vix3m_vals if any(v is not None for v in vix3m_vals) else None,
                rolling_window=eff_window,
                min_obs=eff_min_obs,
            )
            if cls.valid:
                return cls.regimes, "vix_hybrid"
            else:
                pass
        else:
            pass
        # Fall back cleanly to causal asset realized-volatility percentile if VIX is unavailable.
        cls_fb = rs.classify_causal_vol_regimes(
            regime_basis="asset_rv_percentile",
            returns=bench_returns,
            rolling_window=eff_window,
            min_obs=eff_min_obs,
        )
        if cls_fb.valid:
            return cls_fb.regimes, "asset_rv_percentile"
        else:
            return tuple("unknown" for _ in range(n_obs)), "asset_rv_percentile"
    else:
        cls = rs.classify_causal_vol_regimes(
            regime_basis=basis,
            returns=bench_returns,
            rolling_window=eff_window,
            min_obs=eff_min_obs,
        )
        if cls.valid:
            return cls.regimes, basis
        else:
            return tuple("unknown" for _ in range(n_obs)), basis


def build_cross_asset_profile(
    conn: sqlite3.Connection,
    *,
    window: int = 252,
    as_of: str | None = None,
    symbols: Sequence[str] | None = None,
) -> CrossAssetProfileResponse:
    """Compute cross-asset PCA, Ledoit-Wolf shrinkage correlation, and causal EWMA/GARCH vol."""
    validated_as_of = _validate_iso_day(as_of)
    candidate_syms = (
        list(symbols)
        if symbols is not None and len(symbols) > 0
        else list(DEFAULT_CROSS_ASSET_PANEL)
    )
    loaded_returns: dict[str, tuple[list[str], list[float], tr.ReturnBasis]] = {}
    dates, kept_syms, ret_mat, ret_basis = _align_symbol_return_panel(
        conn,
        candidate_syms,
        as_of=validated_as_of,
        window=window,
        loaded_out=loaded_returns,
    )
    eff_as_of = dates[-1] if dates else validated_as_of
    asset_classes = {sym: CROSS_ASSET_CLASS_MAP.get(sym, "us_equities") for sym in kept_syms}

    pca_dict: dict[str, Any] | None = None
    pca_verdict: PcaVerdictModel | None = None
    lw_model: LedoitWolfSummaryModel | None = None
    if len(kept_syms) >= 2 and ret_mat.shape[0] >= 20:
        lw_res = qm.compute_ledoit_wolf_cov(ret_mat, kept_syms, target="scaled_identity")
        pca_res = qm.compute_pca_profile(
            ret_mat,
            kept_syms,
            use_ledoit_wolf=True,
            lw_target="scaled_identity",
            precomputed_lw=lw_res,
        )
        lw_raw = lw_res.to_dict()
        if lw_res.valid and lw_raw.get("corr") is not None:
            lw_model = LedoitWolfSummaryModel(
                shrinkage_delta=lw_res.shrinkage_delta,
                cond_sample=lw_res.cond_sample,
                cond_shrunk=lw_res.cond_shrunk,
                symbols=list(lw_res.symbols),
                corr_matrix=lw_raw["corr"],
            )
        else:
            pass
        if pca_res.valid:
            pca_verdict = _compute_pca_verdict(
                pca_res,
                corr_symbols=lw_model.symbols if lw_model is not None else kept_syms,
                corr_matrix=lw_model.corr_matrix if lw_model is not None else None,
            )
            pca_dict = _format_pca_dict(pca_res, verdict=pca_verdict)
        else:
            pass
    else:
        pass

    vol_candidates = [
        sym
        for sym in DEFAULT_VOL_SERIES_SYMBOLS
        if (sym in loaded_returns and len(loaded_returns[sym][0]) > 0) or store.has_bars(conn, sym)
    ]
    if not vol_candidates:
        vol_candidates = kept_syms[:4]
    else:
        pass

    vol_items: list[VolSeriesItemModel] = []
    for sym in vol_candidates:
        if sym in loaded_returns:
            d_list, r_list, _ = loaded_returns[sym]
        else:
            d_list, r_list, _ = _load_symbol_returns(conn, sym, as_of=validated_as_of)
        if len(d_list) < 25:
            continue
        else:
            pass
        if eff_as_of is None:
            eff_as_of = d_list[-1]
        else:
            pass
        # Fit GARCH(1,1) MLE once on the strictly causal trailing 756-session window (`<= as_of`),
        # emitting the 1-step-ahead annualized vol forecast without redundant rolling refits.
        d_tail = d_list[-756:]
        r_tail = r_list[-756:]
        ewma_seq = qm.compute_causal_ewma_vol(r_tail, lam=0.94, seed_window=20)
        min_garch_obs = min(252, max(63, len(r_tail) // 2))
        if len(r_tail) >= min_garch_obs:
            garch_fit = qm.fit_garch11_mle(r_tail, dist="normal")
            garch_pct = (
                _finite(garch_fit.next_day_vol_ann_pct)
                if garch_fit.valid and garch_fit.next_day_vol_ann_pct is not None
                else None
            )
        else:
            garch_pct = None
        drag = qm.compute_volatility_drag(r_tail[-window:] if len(r_tail) > window else r_tail)
        rv21 = _rolling_realized_21d(r_tail)
        regimes, _ = _classify_regimes_for_dates(conn, d_tail, r_tail, basis="asset_rv_percentile")
        cur_regime: rs.VolRegime = regimes[-1] if regimes else "unknown"

        latest_ewma = next((v for v in reversed(ewma_seq) if v is not None), None)
        ewma_pct = _finite(latest_ewma) if latest_ewma is not None else None

        n_pts = min(63, len(d_tail))
        recent_points = [
            VolRecentPointModel(
                date=d_tail[i],
                ewma_vol_pct=_finite(ewma_seq[i]) if ewma_seq[i] is not None else None,
                realized_21d_pct=rv21[i],
            )
            for i in range(len(d_tail) - n_pts, len(d_tail))
        ]
        vol_items.append(
            VolSeriesItemModel(
                symbol=sym,
                ann_vol_pct=drag.ann_vol_pct if drag.valid else None,
                ewma_vol_pct=ewma_pct,
                garch_vol_pct=garch_pct,
                vol_drag_pct=drag.approx_vol_drag_pct if drag.valid else None,
                regime_label=cur_regime,
                recent_points=recent_points,
            )
        )

    return CrossAssetProfileResponse(
        as_of=eff_as_of,
        window=window,
        return_basis=ret_basis,
        symbols=kept_syms,
        asset_classes=asset_classes,
        pca=pca_dict,
        pca_verdict=pca_verdict,
        ledoit_wolf=lw_model,
        vol_series=vol_items,
    )


def _strategy_is_promoted_verified(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    if str(row["status"]) != "promoted":
        return False
    else:
        pass
    chain_ok, _ = store.verify_strategy_trial_chain(conn)
    if not chain_ok:
        return False
    else:
        pass
    prom = store.find_promotable_strategy_trial(conn, spec_hash=str(row["spec_hash"]))
    return prom is not None


def _event_is_published_verified(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    if str(row["status"]) != "published":
        return False
    else:
        pass
    if events_screen._is_published_legacy_v11(row):
        return True
    else:
        pass
    chain_ok, _ = store.verify_event_trial_chain(conn)
    if not chain_ok:
        return False
    else:
        pass
    latest_specs, _, _ = events_screen._latest_specs_and_versions(conn)
    try:
        spec = ev.spec_from_dict(json.loads(str(row["definition"])))
        spec_hash = ev.compute_spec_hash(spec, referenced_events=latest_specs)
    except (ValueError, json.JSONDecodeError):
        return False
    return (
        store.find_promotable_trial(conn, spec_hash=spec_hash, events_version=ev.EVENTS_VERSION)
        is not None
    )


def _extract_scored_strategy_arrays(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    bt: eng.StrategyBacktestResult,
) -> tuple[
    list[str],
    list[float],
    list[float],
    list[float],
    list[float],
    list[list[float]],
    list[list[float]],
    list[float],
]:
    """Extract canonical scored-window (`bt.days[2:]`) series with warm-started Benchmark B.

    Aligns 1:1 with `strategy_validation.validate_strategy` (`start_idx = 2`), using
    `sv.compute_window_benchmarks(...).r_b_bench_b` for exact exposure-matched `w_bar` +
    `US3M` cash yield + matching Stage B friction.
    """
    if len(bt.days) < 3:
        raise ValueError("insufficient_scored_sessions: fewer than 1 post-warmup scored session")
    else:
        pass

    mats = sv._build_market_matrices(spec, bundle, bt)
    wb = sv.compute_window_benchmarks(
        spec,
        bundle,
        mats,
        start_idx=2,
        end_idx=len(bt.days) - 1,
        include_uniform_tilt=False,
    )

    risky_syms = list(bt.symbols)
    def_sym = spec.execution.defensive_asset
    syms = [*risky_syms, def_sym] if def_sym is not None else list(risky_syms)
    scored_days = bt.days[2:]
    dates = [d.date for d in scored_days]
    # Use Stage B net returns (after commission + spread + slippage), matching `strategy_dev_net`.
    strat_rets = [float(d.r_stage_b) for d in scored_days]
    bench_rets = [float(r) for r in wb.r_b_bench_b]
    turnovers = [float(d.turnover) for d in scored_days]
    cash_rets = [float(d.cash_accrual) for d in scored_days]
    # Strictly causal target weights for session `k`'s `C_{k-1} -> C_k` return:
    # - `next_open`: decision made at close `k-1` fills at open `k` (lag = 1).
    # - `next_close`: close `k-1` decision fills at close `k`, earns on `k+1` (lag = 2).
    weight_lag = 1 if spec.execution.fill_convention == "next_open" else 2
    target_weights_2d: list[list[float]] = []
    exposures: list[float] = []
    for k in range(2, len(bt.days)):
        dec = bt.days[k - weight_lag].decision
        src_w = dec.target_weights
        row_w = [float(src_w.get(s, 0.0)) for s in risky_syms]
        exposures.append(float(dec.sleeve_exposure))
        if def_sym is not None:
            if dec.defensive_allocation is not None:
                w_def = float(dec.defensive_allocation.weight)
            else:
                w_def = max(0.0, 1.0 - sum(row_w))
            row_w.append(w_def)
        else:
            pass
        target_weights_2d.append(row_w)

    bars_by_sym_date: dict[str, dict[str, Bar]] = {
        s: {b.date: b for b in bundle.bars_by_symbol.get(s, ())} for s in syms
    }
    divs_by_sym = bundle.dividends_by_symbol
    asset_tr_returns_2d: list[list[float]] = []
    for k in range(2, len(bt.days)):
        prev_d = bt.days[k - 1].date
        d_str = bt.days[k].date
        row_rets: list[float] = []
        for s in syms:
            b_prev = bars_by_sym_date[s].get(prev_d)
            b_cur = bars_by_sym_date[s].get(d_str)
            if b_prev is not None and b_cur is not None and b_prev.close > 0.0:
                div_c = (
                    float(divs_by_sym.get(s, {}).get(d_str, 0.0))
                    if spec.return_basis == "total_return"
                    else 0.0
                )
                row_rets.append((b_cur.close + div_c) / b_prev.close - 1.0)
            else:
                row_rets.append(0.0)
        asset_tr_returns_2d.append(row_rets)

    return (
        dates,
        strat_rets,
        bench_rets,
        exposures,
        turnovers,
        target_weights_2d,
        asset_tr_returns_2d,
        cash_rets,
    )


def _purge_dev_embargo_arrays(
    spec: sp.StrategySpec,
    *,
    eff_split: SimSplitMode,
    as_of: str | None,
    dates: list[str],
    strat_rets: list[float],
    bench_rets: list[float],
    exposures: list[float],
    turnovers: list[float],
    target_weights_2d: list[list[float]],
    asset_tr_returns_2d: list[list[float]],
    cash_rets: list[float],
) -> tuple[
    list[str],
    list[float],
    list[float],
    list[float],
    list[float],
    list[list[float]],
    list[list[float]],
    list[float],
]:
    """Purge trailing `effective_embargo_sessions` before `FINAL_OOS_START` on Dev splits."""
    if eff_split == "dev_only" and (as_of is None or as_of >= verify_core.FINAL_OOS_START):
        embargo = sp.effective_embargo_sessions(spec)
        if embargo > 0 and len(dates) - embargo >= 20:
            keep = len(dates) - embargo
            return (
                dates[:keep],
                strat_rets[:keep],
                bench_rets[:keep],
                exposures[:keep],
                turnovers[:keep],
                target_weights_2d[:keep],
                asset_tr_returns_2d[:keep],
                cash_rets[:keep],
            )
        else:
            pass
    else:
        pass
    return (
        dates,
        strat_rets,
        bench_rets,
        exposures,
        turnovers,
        target_weights_2d,
        asset_tr_returns_2d,
        cash_rets,
    )


def build_preloaded_strategy_series(
    row: sqlite3.Row,
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    bt: eng.StrategyBacktestResult,
    *,
    eff_split: SimSplitMode = "dev_only",
    as_of: str | None = None,
    purge_dev_embargo: bool = True,
) -> tuple[
    sqlite3.Row,
    sp.StrategySpec,
    SimSplitMode,
    list[str],
    list[float],
    list[float],
    list[float],
    list[float],
    list[list[float]],
    list[list[float]],
    list[float],
    str,
]:
    """Extract embargo-purged Dev/Full return & weight arrays from an already-executed backtest."""
    (
        dates,
        strat_rets,
        bench_rets,
        exposures,
        turnovers,
        target_weights_2d,
        asset_tr_returns_2d,
        cash_rets,
    ) = _extract_scored_strategy_arrays(spec, bundle, bt)
    if purge_dev_embargo:
        (
            dates,
            strat_rets,
            bench_rets,
            exposures,
            turnovers,
            target_weights_2d,
            asset_tr_returns_2d,
            cash_rets,
        ) = _purge_dev_embargo_arrays(
            spec,
            eff_split=eff_split,
            as_of=as_of,
            dates=dates,
            strat_rets=strat_rets,
            bench_rets=bench_rets,
            exposures=exposures,
            turnovers=turnovers,
            target_weights_2d=target_weights_2d,
            asset_tr_returns_2d=asset_tr_returns_2d,
            cash_rets=cash_rets,
        )
    else:
        pass
    return (
        row,
        spec,
        eff_split,
        dates,
        strat_rets,
        bench_rets,
        exposures,
        turnovers,
        target_weights_2d,
        asset_tr_returns_2d,
        cash_rets,
        bt.data_hash,
    )


def _is_agent_token_request(request: Request | None) -> bool:
    """True when request presents `TB_AGENT_TOKEN`, `X-TB-Agent-Token`, or `X-TB-Actor: agent`."""
    if request is None:
        return False
    else:
        pass
    agent_tok, _, _ = _configured_tokens()
    if _request_presents_agent_token(request, agent_tok):
        return True
    else:
        pass
    if (request.headers.get("X-TB-Agent-Token") or "").strip():
        return True
    else:
        pass
    actor_hdr = (request.headers.get("X-TB-Actor") or "").strip().lower()
    return actor_hdr == "agent"


def _enforce_full_unsealed_privilege(
    *,
    request: Request | None,
    action: str,
    actor: str = "agent",
    explicit_actor: str | None = None,
) -> str:
    """Fail-closed OOS unseal gate: ALWAYS requires verified human privilege (`TB_HUMAN_TOKEN`)."""
    if request is not None:
        if _is_agent_token_request(request):
            raise HTTPException(
                status_code=403,
                detail=f"禁止 agent / TB_AGENT_TOKEN 访问 {action}（OOS 零偷看铁律）",
            )
        else:
            pass
        return require_human_privilege(request, action=action, explicit_actor=explicit_actor)
    else:
        return enforce_cli_human_privilege(
            action=action,
            actor=actor,
            explicit_actor=explicit_actor is not None,
        )


def _extract_strategy_series(
    conn: sqlite3.Connection,
    strategy_id: int,
    *,
    requested_split: SimSplitMode,
    allow_auto_downgrade: bool,
    as_of: str | None = None,
    preloaded_bundle: eng.MarketDataBundle | None = None,
    preloaded_backtest: eng.StrategyBacktestResult | None = None,
    purge_dev_embargo: bool = False,
    request: Request | None = None,
    require_human_for_full_unsealed: bool = False,
    actor: str = "agent",
    explicit_actor: str | None = None,
) -> tuple[
    sqlite3.Row,
    sp.StrategySpec,
    SimSplitMode,
    list[str],
    list[float],
    list[float],
    list[float],
    list[float],
    list[list[float]],
    list[list[float]],
    list[float],
    str,
]:
    """Run declarative strategy strictly respecting OOS sealing and extract daily return arrays.

    Returns `(row, spec, eff_split, dates, strat_rets, bench_rets, exposures, turnovers,
    target_weights_2d, asset_tr_returns_2d, cash_returns, data_fingerprint)` over the canonical
    scored window `bt.days[2:]` paired with warm-started exposure-matched Benchmark B Stage B,
    using `strategy-proto-v1.3` (`strategy_fast`) and purging `effective_embargo_sessions` on Dev.
    """
    if requested_split == "full_unsealed" and _is_agent_token_request(request):
        if allow_auto_downgrade:
            requested_split = "dev_only"
        else:
            raise HTTPException(
                status_code=403,
                detail="禁止 agent / TB_AGENT_TOKEN 访问 split=full_unsealed（OOS 零偷看铁律）",
            )
    else:
        pass

    row = store.get_strategy(conn, strategy_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
    else:
        pass
    try:
        spec = sp.parse_strategy_spec_json(str(row["definition_json"]))
    except (ValueError, sp.StrategySpecError) as exc:
        raise HTTPException(status_code=422, detail=f"策略定义解析失败：{exc}") from exc

    is_promoted = _strategy_is_promoted_verified(conn, row)
    if requested_split == "full_unsealed" and not is_promoted:
        if allow_auto_downgrade:
            eff_split: SimSplitMode = "dev_only"
        else:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"策略 #{strategy_id} 尚未通过 OOS 晋升门控，禁止访问 full_unsealed；"
                    "仅允许 split=dev_only"
                ),
            )
    else:
        eff_split = requested_split

    if eff_split == "full_unsealed" and require_human_for_full_unsealed:
        _enforce_full_unsealed_privilege(
            request=request,
            action="simulations full_unsealed",
            actor=actor,
            explicit_actor=explicit_actor,
        )
    else:
        pass

    max_excl = verify_core.FINAL_OOS_START if eff_split == "dev_only" else None
    eff_event_cut: str | None = as_of
    if eff_split == "dev_only":
        dev_last = (date.fromisoformat(verify_core.FINAL_OOS_START) - timedelta(days=1)).isoformat()
        eff_event_cut = dev_last if as_of is None else min(as_of, dev_last)
    else:
        pass

    if preloaded_bundle is not None:
        bundle = preloaded_bundle
    else:
        bundle, _, _ = strategies_screen.load_strategy_market_bundle(
            conn,
            spec,
            as_of=as_of,
            max_bar_date_exclusive=max_excl,
            event_cutoff=eff_event_cut,
            require_event_ledger=False,
        )
    try:
        bt = (
            preloaded_backtest
            if preloaded_backtest is not None
            else sf.fast_run_strategy_backtest(spec, bundle, as_of=as_of)
        )
        return build_preloaded_strategy_series(
            row,
            spec,
            bundle,
            bt,
            eff_split=eff_split,
            as_of=as_of,
            purge_dev_embargo=purge_dev_embargo,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"策略执行失败：{exc}") from exc


def _extract_event_series(
    conn: sqlite3.Connection,
    event_id: int,
    *,
    requested_split: SimSplitMode,
    allow_auto_downgrade: bool,
    as_of: str | None = None,
    request: Request | None = None,
    require_human_for_full_unsealed: bool = False,
    actor: str = "agent",
    explicit_actor: str | None = None,
) -> tuple[
    sqlite3.Row,
    ev.EventSpec,
    str,
    SimSplitMode,
    list[str],
    list[float],
    list[float],
    list[float],
    str,
]:
    """Extract strictly causal Dev/OOS-sealed event-active vs benchmark daily returns."""
    if requested_split == "full_unsealed" and _is_agent_token_request(request):
        if allow_auto_downgrade:
            requested_split = "dev_only"
        else:
            raise HTTPException(
                status_code=403,
                detail="禁止 agent / TB_AGENT_TOKEN 访问 split=full_unsealed（OOS 零偷看铁律）",
            )
    else:
        pass

    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass
    series_keys, state_keys = events_screen.catalog_keys()
    latest_specs, latest_versions, by_kv = events_screen._latest_specs_and_versions(conn)
    raw_def = json.loads(str(row["definition"]))
    raw_rep = json.loads(str(row["report"])) if row["report"] else None
    parsed_spec, eval_refs, _, spec_hash = events_screen._resolve_event_eval_context(
        raw_def,
        raw_rep if isinstance(raw_rep, Mapping) else None,
        latest_specs=latest_specs,
        latest_versions=latest_versions,
        by_kv=by_kv,
    )
    if parsed_spec is None or spec_hash is None:
        raise HTTPException(status_code=422, detail=f"事件 #{event_id} 定义或哈希解析失败")
    else:
        pass
    try:
        spec = ev.validate_spec(
            parsed_spec,
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            allowed_targets=events_screen.EVENT_TARGET_SYMBOLS,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    is_pub = _event_is_published_verified(conn, row)
    if requested_split == "full_unsealed" and not is_pub:
        if allow_auto_downgrade:
            eff_split: SimSplitMode = "dev_only"
        else:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"事件 #{event_id} 尚未通过 OOS 晋升并挂出，禁止访问 full_unsealed；"
                    "仅允许 split=dev_only"
                ),
            )
    else:
        eff_split = requested_split

    if eff_split == "full_unsealed" and require_human_for_full_unsealed:
        _enforce_full_unsealed_privilege(
            request=request,
            action="simulations full_unsealed",
            actor=actor,
            explicit_actor=explicit_actor,
        )
    else:
        pass

    needed = events_screen._collect_needed_readings(spec, eval_refs)
    inputs = events_screen.load_event_inputs(
        conn,
        needed_readings=needed,
        target_symbol=spec.target_symbol,
        include_regime_channels=False,
    )
    raw_bench = inputs.benchmark_for(spec.target_symbol)
    dev_last = (date.fromisoformat(ev.FINAL_OOS_START) - timedelta(days=1)).isoformat()
    cutoff = dev_last if eff_split == "dev_only" else as_of
    if eff_split == "dev_only" and as_of is not None:
        cutoff = min(as_of, dev_last)
    else:
        pass

    clean_bench = sorted(
        {
            d: float(p)
            for d, p in raw_bench
            if math.isfinite(p) and p > 0.0 and (cutoff is None or d <= cutoff)
        }.items()
    )
    if len(clean_bench) < 20:
        raise HTTPException(status_code=422, detail=f"事件 #{event_id} 目标标的日线不足")
    else:
        pass
    b_dates = [d for d, _ in clean_bench]
    b_prices = [p for _, p in clean_bench]
    eval_as_of = b_dates[-1]
    statuses, _ = ev.evaluate_event_series(
        spec,
        calendar=b_dates,
        series=inputs.series,
        states=inputs.states,
        cadences=inputs.cadences,
        avail_rules=inputs.avail_rules,
        eligible_series=series_keys,
        state_members=inputs.state_members,
        referenced_events=eval_refs,
        as_of=eval_as_of,
    )
    st_map = dict(statuses)

    # Causal event-active proxy: signal observed at close t-1 applies to return on session t
    # for `primary_horizon` sessions; direction=="better" goes 1.0 when active else 0.0;
    # direction=="worse" goes 0.0 (defensive cash) when active else 1.0 (stay invested).
    hold_n = max(1, int(spec.gate.primary_horizon))
    is_risk_warn = spec.gate.direction == "worse"
    dates_out: list[str] = []
    strat_rets: list[float] = []
    bench_rets: list[float] = []
    exposures: list[float] = []
    active_remaining = 0
    for idx in range(1, len(b_dates)):
        prev_st = st_map.get(b_dates[idx - 1], "insufficient_data")
        if prev_st == "triggered":
            active_remaining = hold_n
        else:
            pass
        in_window = active_remaining > 0
        if active_remaining > 0:
            active_remaining -= 1
        else:
            pass
        exp = (0.0 if in_window else 1.0) if is_risk_warn else (1.0 if in_window else 0.0)
        br = b_prices[idx] / b_prices[idx - 1] - 1.0
        dates_out.append(b_dates[idx])
        bench_rets.append(br)
        strat_rets.append(exp * br)
        exposures.append(exp)

    fp = hashlib.sha256(
        f"event|{spec_hash}|{eff_split}|{dates_out[0]}|{dates_out[-1]}|{len(dates_out)}".encode()
    ).hexdigest()
    return row, spec, spec_hash, eff_split, dates_out, strat_rets, bench_rets, exposures, fp


def _format_stability_dict(res: rs.VolRegimeStabilityResult) -> dict[str, Any]:
    raw = res.to_dict()
    raw["regimes"] = dict(raw["by_regime"])
    return raw


def _clone_single_asset_spec_for_symbol(
    spec: sp.StrategySpec,
    target_symbol: str,
    *,
    preserve_total_return: bool = False,
) -> sp.StrategySpec | None:
    """Clone a single-asset strategy with frozen parameters onto another ETF.

    When `preserve_total_return=True` and the primary spec uses `total_return`, preserves
    `return_basis="total_return"` and the primary spec's `cash_yield` (`US3M` / `none`).
    Otherwise degrades cleanly to `price_return_only` + `cash_yield="none"`.
    """
    if len(spec.universe.symbols) != 1:
        return None
    else:
        pass
    orig_sym = spec.universe.symbols[0]
    raw_dict = strategies_screen.spec_to_full_dict(spec)
    # Only clone when no event_ref nodes exist (event_ref is market/SPX-bound).
    for node in store._collect_spec_primitives(spec):
        if node.kind == "event_ref":
            return None
        else:
            pass

    def _replace_sym(obj: Any) -> Any:
        if isinstance(obj, dict):
            out: dict[str, Any] = {}
            for k, v in obj.items():
                if k == "symbol" and v == orig_sym:
                    out[k] = target_symbol
                else:
                    out[k] = _replace_sym(v)
            return out
        elif isinstance(obj, list):
            return [_replace_sym(x) for x in obj]
        else:
            return obj

    cloned_raw = _replace_sym(raw_dict)
    cloned_raw["universe"] = {"symbols": [target_symbol]}
    if preserve_total_return and spec.return_basis == "total_return":
        cloned_raw["return_basis"] = "total_return"
        cloned_raw["execution"] = {
            **dict(cloned_raw.get("execution") or {}),
            "cash_yield": spec.execution.cash_yield,
        }
    else:
        cloned_raw["return_basis"] = "price_return_only"
        cloned_raw["execution"] = {
            **dict(cloned_raw.get("execution") or {}),
            "cash_yield": "none",
        }
    try:
        return sp.parse_strategy_spec(cloned_raw)
    except (ValueError, sp.StrategySpecError):
        return None


def _degradation_reason_from_error(exc: ValueError) -> str | None:
    msg = str(exc)
    if "missing_dividend_coverage" in msg or "total_return_coverage_missing" in msg:
        return "missing_dividend_coverage"
    elif "unmatched_dividend_ex_date" in msg:
        return "unmatched_dividend_ex_date"
    elif "missing_us3m_fixing" in msg or "us3m_fixing" in msg:
        return "missing_us3m_fixing"
    else:
        return None


def _build_cross_asset_stability_payload(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    split: SimSplitMode,
    basis: rs.RegimeBasis,
    as_of: str | None,
    candidate_symbols: Sequence[str] | None,
    min_regime_covered_sessions: int,
    primary_precomputed: (
        tuple[
            list[str],
            list[float],
            list[float],
            list[float],
            list[float],
            tuple[rs.VolRegime, ...],
            rs.VolRegimeStabilityResult,
        ]
        | None
    ) = None,
) -> dict[str, Any] | None:
    """Evaluate frozen-parameter cross-asset stability matrix and format UI heatmap cells."""
    if len(spec.universe.symbols) != 1:
        return None
    else:
        pass
    primary = spec.universe.symbols[0]
    max_excl = verify_core.FINAL_OOS_START if split == "dev_only" else None
    dev_last = (date.fromisoformat(verify_core.FINAL_OOS_START) - timedelta(days=1)).isoformat()
    eff_event_cut = (
        (dev_last if as_of is None else min(as_of, dev_last)) if split == "dev_only" else as_of
    )

    pool = (
        list(candidate_symbols)
        if candidate_symbols
        else [
            primary,
            "SPY",
            "QQQ",
            "IWM",
            "XLK",
            "XLF",
            "XLE",
            "TLT",
            "IEF",
            "HYG",
            "GLD",
            "EFA",
            "EEM",
        ]
    )
    unique_pool = list(dict.fromkeys(s.strip().upper() for s in pool if s.strip()))

    preloaded_vix: tuple[dict[str, float], dict[str, float]] | None = None
    if basis == "vix_hybrid":
        preloaded_vix = _load_vix_maps(conn, eff_event_cut)
    else:
        pass

    asset_inputs: dict[str, rs.AssetStabilityInput] = {}
    per_asset_vol_res: dict[str, tuple[rs.AssetClass, rs.VolRegimeStabilityResult]] = {}
    return_basis_by_symbol: dict[str, tr.ReturnBasis] = {}
    degraded_symbols: dict[str, str] = {}

    def _try_run_candidate(
        cand_spec: sp.StrategySpec | None,
    ) -> tuple[
        sp.StrategySpec | None,
        eng.MarketDataBundle | None,
        eng.StrategyBacktestResult | None,
        ValueError | None,
    ]:
        if cand_spec is None:
            return None, None, None, None
        else:
            pass
        cand_bundle, _, _ = strategies_screen.load_strategy_market_bundle(
            conn,
            cand_spec,
            as_of=as_of,
            max_bar_date_exclusive=max_excl,
            event_cutoff=eff_event_cut,
            require_event_ledger=False,
        )
        try:
            bt = sf.fast_run_strategy_backtest(cand_spec, cand_bundle, as_of=as_of)
            return cand_spec, cand_bundle, bt, None
        except ValueError as exc:
            return None, None, None, exc

    for sym in unique_pool:
        if sym == primary and primary_precomputed is not None:
            p_dates, p_strat, p_bench, p_exp, p_turn, p_regs, p_stab = primary_precomputed
            if len(p_dates) < 58:
                continue
            else:
                pass
            ac_p: rs.AssetClass = CROSS_ASSET_CLASS_MAP.get(sym, "us_equities")
            asset_inputs[sym] = rs.AssetStabilityInput(
                symbol=sym,
                asset_class=ac_p,
                dates=p_dates,
                strategy_returns=p_strat,
                benchmark_returns=p_bench,
                regime_labels=p_regs,
                exposures=p_exp,
                turnovers=p_turn,
            )
            if p_stab.valid:
                per_asset_vol_res[sym] = (ac_p, p_stab)
            else:
                pass
            return_basis_by_symbol[sym] = spec.return_basis
            continue
        else:
            pass

        if not store.has_bars(conn, sym):
            continue
        else:
            pass

        used_spec: sp.StrategySpec | None = None
        used_bundle: eng.MarketDataBundle | None = None
        used_bt: eng.StrategyBacktestResult | None = None
        degraded_reason: str | None = None

        if sym == primary:
            used_spec, used_bundle, used_bt, _ = _try_run_candidate(spec)
        elif spec.return_basis == "total_return":
            if store.get_dividend_coverage(conn, sym) is not None:
                tr_spec = _clone_single_asset_spec_for_symbol(spec, sym, preserve_total_return=True)
                used_spec, used_bundle, used_bt, tr_err = _try_run_candidate(tr_spec)
                if used_bt is None:
                    if tr_err is not None:
                        degraded_reason = _degradation_reason_from_error(tr_err)
                        if degraded_reason is None:
                            continue
                        else:
                            pass
                    else:
                        continue
                else:
                    pass
            else:
                degraded_reason = "missing_dividend_coverage"

            if used_bt is None:
                pr_spec = _clone_single_asset_spec_for_symbol(
                    spec, sym, preserve_total_return=False
                )
                used_spec, used_bundle, used_bt, _ = _try_run_candidate(pr_spec)
            else:
                pass
        else:
            pr_spec = _clone_single_asset_spec_for_symbol(spec, sym, preserve_total_return=False)
            used_spec, used_bundle, used_bt, _ = _try_run_candidate(pr_spec)

        if used_spec is None or used_bundle is None or used_bt is None or len(used_bt.days) < 60:
            continue
        else:
            pass

        try:
            dates, strat_rets, bench_rets, exposures, turnovers, _, _, _ = (
                _extract_scored_strategy_arrays(used_spec, used_bundle, used_bt)
            )
        except ValueError:
            continue

        reg_labels, _ = _classify_regimes_for_dates(
            conn, dates, bench_rets, basis=basis, preloaded_vix=preloaded_vix
        )
        ac: rs.AssetClass = CROSS_ASSET_CLASS_MAP.get(sym, "us_equities")
        asset_inputs[sym] = rs.AssetStabilityInput(
            symbol=sym,
            asset_class=ac,
            dates=dates,
            strategy_returns=strat_rets,
            benchmark_returns=bench_rets,
            regime_labels=reg_labels,
            exposures=exposures,
            turnovers=turnovers,
        )
        v_res = rs.evaluate_vol_regime_stability(
            dates=dates,
            strategy_returns=strat_rets,
            benchmark_returns=bench_rets,
            regime_labels=reg_labels,
            split=split,
            dev_end_date=verify_core.FINAL_OOS_START,
            min_regime_covered_sessions=min_regime_covered_sessions,
        )
        if v_res.valid:
            per_asset_vol_res[sym] = (ac, v_res)
        else:
            pass
        return_basis_by_symbol[sym] = used_spec.return_basis
        if degraded_reason is not None:
            degraded_symbols[sym] = degraded_reason
        else:
            pass

    if len(asset_inputs) < 2:
        return None
    else:
        pass

    cross_res = rs.evaluate_cross_asset_stability(
        asset_inputs,
        primary_symbol=primary if primary in asset_inputs else None,
        split=split,
        dev_end_date=verify_core.FINAL_OOS_START,
        min_regime_covered_sessions=min_regime_covered_sessions,
    )
    if not cross_res.valid:
        return None
    else:
        pass

    raw = cross_res.to_dict()
    heatmap_out: list[dict[str, Any]] = []
    for cell in cross_res.heatmap_cells:
        sharpes: list[float] = []
        es_vals: list[float] = []
        for ac, v_res in per_asset_vol_res.values():
            if ac != cell.asset_class:
                continue
            else:
                pass
            reg_row = v_res.by_regime.get(cell.regime)
            if reg_row is not None and reg_row.covered:
                if reg_row.hac_sharpe is not None:
                    sharpes.append(reg_row.hac_sharpe)
                else:
                    pass
                if reg_row.hist_es_95_pct is not None:
                    es_vals.append(reg_row.hist_es_95_pct)
                else:
                    pass
            else:
                pass
        med_sharpe = _finite(float(np.median(sharpes))) if sharpes else None
        med_es = _finite(float(np.median(es_vals))) if es_vals else None
        heatmap_out.append(
            {
                "asset_class": cell.asset_class,
                "regime": cell.regime,
                "n_sessions": cell.total_sessions,
                "low_sample": (
                    not cell.covered or cell.total_sessions < rs.DEFAULT_LOW_SAMPLE_THRESHOLD
                ),
                "ann_active_pp": cell.median_active_pp,
                "hac_sharpe": med_sharpe,
                "hist_es_95_pct": med_es,
            }
        )

    # Align count fields 1:1 with Wave 4B `VolRegimeHeatmapCard` while preserving ratios explicitly.
    raw["breadth_positive_assets_ratio"] = cross_res.breadth_positive_assets
    raw["breadth_positive_classes_ratio"] = cross_res.breadth_positive_classes
    raw["breadth_positive_assets"] = int(cross_res.n_positive_assets)
    raw["total_assets"] = int(cross_res.n_assets_valid)
    raw["breadth_positive_classes"] = int(cross_res.n_positive_classes)
    raw["total_classes"] = int(cross_res.n_classes_covered)
    raw["heatmap"] = heatmap_out
    raw["return_basis_by_symbol"] = return_basis_by_symbol
    raw["degraded_to_price_return_symbols"] = degraded_symbols
    raw["return_basis_summary"] = _combine_return_bases(list(return_basis_by_symbol.values()))
    return raw


_JOINT_PARAM_SCENARIO_ID = "joint_param_perturbation"
_HIST_DEFAULT_BINS = 20


def _quantile_summary_to_histogram(
    q_dict: Mapping[str, Any] | None,
    n_paths: int,
    *,
    n_bins: int = _HIST_DEFAULT_BINS,
    lower_clip: float | None = None,
) -> dict[str, Any] | None:
    """Reconstruct a smooth 20-bin histogram from QuantileSummary anchors summing to `n_paths`."""
    if not isinstance(q_dict, Mapping) or n_paths < 1 or n_bins < 1:
        return None
    else:
        pass

    keys = ("p01", "p05", "p25", "p50", "p75", "p95", "p99")
    raw_vals: list[float] = []
    for k in keys:
        fv = _finite(q_dict.get(k))
        if fv is None:
            return None
        else:
            raw_vals.append(fv)

    vals = np.maximum.accumulate(np.asarray(raw_vals, dtype=np.float64))
    lo_span = max(0.0, float(vals[1] - vals[0]))
    hi_span = max(0.0, float(vals[6] - vals[5]))
    x_min = float(vals[0]) - 0.5 * lo_span
    if lower_clip is not None:
        x_min = max(lower_clip, x_min)
    else:
        pass
    x_max = float(vals[6]) + 0.5 * hi_span

    if x_max - x_min <= 1e-12:
        center = float(vals[3])
        if lower_clip is not None:
            x_min = max(lower_clip, center - 0.5)
            x_max = x_min + 1.0
        else:
            x_min = center - 0.5
            x_max = center + 0.5
        edges = np.linspace(x_min, x_max, n_bins + 1)
        counts = [0] * n_bins
        bin_idx = int(np.searchsorted(edges, center, side="right")) - 1
        bin_idx = max(0, min(n_bins - 1, bin_idx))
        counts[bin_idx] = int(n_paths)
        return {
            "bin_edges": [float(e) for e in edges],
            "counts": counts,
        }
    else:
        pass

    u_knots = np.asarray([0.0, 0.01, 0.05, 0.25, 0.50, 0.75, 0.95, 0.99, 1.0], dtype=np.float64)
    x_knots = np.maximum.accumulate(
        np.asarray(
            [
                x_min,
                float(vals[0]),
                float(vals[1]),
                float(vals[2]),
                float(vals[3]),
                float(vals[4]),
                float(vals[5]),
                float(vals[6]),
                x_max,
            ],
            dtype=np.float64,
        )
    )
    edges = np.linspace(float(x_knots[0]), float(x_knots[-1]), n_bins + 1)
    # Inverse-interpolate monotone CDF F(x) at bin edges (deduplicating flat x_knots segments).
    cdf_vals = np.interp(edges, x_knots, u_knots)
    cdf_vals[0] = 0.0
    cdf_vals[-1] = 1.0
    bin_probs = np.maximum(0.0, np.diff(cdf_vals))
    prob_sum = float(np.sum(bin_probs))
    if prob_sum <= 1e-15:
        bin_probs = np.full(n_bins, 1.0 / float(n_bins), dtype=np.float64)
    else:
        bin_probs = bin_probs / prob_sum

    # Hamilton largest-remainder apportionment so sum(counts) == n_paths exactly.
    raw_counts = bin_probs * float(n_paths)
    floor_counts = np.floor(raw_counts).astype(np.int64)
    remainder = int(n_paths) - int(np.sum(floor_counts))
    if remainder > 0:
        fracs = raw_counts - floor_counts
        order = np.argsort(-fracs, kind="mergesort")
        for idx in order[:remainder]:
            floor_counts[int(idx)] += 1
    else:
        pass
    return {
        "bin_edges": [float(e) for e in edges],
        "counts": [int(c) for c in floor_counts],
    }


def _report_has_sample_paths(report_dict: Mapping[str, Any]) -> bool:
    raw_sp = report_dict.get("sample_paths")
    if not isinstance(raw_sp, list) or len(raw_sp) == 0:
        return False
    else:
        return all(isinstance(path, (list, tuple)) and len(path) > 0 for path in raw_sp)


def _attach_report_histograms(
    report_dict: dict[str, Any],
    n_paths: int,
) -> tuple[
    SimulationHistogramModel | None,
    SimulationHistogramModel | None,
    SimulationHistogramModel | None,
    HistSource,
    bool,
]:
    """Attach empirical or honestly-flagged synthetic quantile histograms + sample_paths flag."""
    synthesized_any = False
    has_sample_paths = _report_has_sample_paths(report_dict)
    prior_hist_source = report_dict.get("hist_source")

    raw_cagr_hist = report_dict.get("terminal_cagr_hist")
    if (
        isinstance(raw_cagr_hist, Mapping)
        and "bin_edges" in raw_cagr_hist
        and "counts" in raw_cagr_hist
    ):
        cagr_hist_dict: dict[str, Any] | None = {
            "bin_edges": [float(x) for x in raw_cagr_hist["bin_edges"]],
            "counts": [int(c) for c in raw_cagr_hist["counts"]],
        }
    else:
        cagr_hist_dict = _quantile_summary_to_histogram(
            report_dict.get("cagr_pct"),
            n_paths,
            n_bins=_HIST_DEFAULT_BINS,
        )
        if cagr_hist_dict is not None:
            synthesized_any = True
        else:
            pass

    raw_mdd_hist = report_dict.get("terminal_mdd_hist")
    if (
        isinstance(raw_mdd_hist, Mapping)
        and "bin_edges" in raw_mdd_hist
        and "counts" in raw_mdd_hist
    ):
        mdd_hist_dict: dict[str, Any] | None = {
            "bin_edges": [float(x) for x in raw_mdd_hist["bin_edges"]],
            "counts": [int(c) for c in raw_mdd_hist["counts"]],
        }
    else:
        mdd_hist_dict = _quantile_summary_to_histogram(
            report_dict.get("max_drawdown_pct"),
            n_paths,
            n_bins=_HIST_DEFAULT_BINS,
            lower_clip=0.0,
        )
        if mdd_hist_dict is not None:
            synthesized_any = True
        else:
            pass

    raw_tuw_hist = report_dict.get("terminal_tuw_hist")
    if (
        isinstance(raw_tuw_hist, Mapping)
        and "bin_edges" in raw_tuw_hist
        and "counts" in raw_tuw_hist
    ):
        tuw_hist_dict: dict[str, Any] | None = {
            "bin_edges": [float(x) for x in raw_tuw_hist["bin_edges"]],
            "counts": [int(c) for c in raw_tuw_hist["counts"]],
        }
    else:
        tuw_hist_dict = _quantile_summary_to_histogram(
            report_dict.get("time_under_water_sessions"),
            n_paths,
            n_bins=_HIST_DEFAULT_BINS,
            lower_clip=0.0,
        )
        if tuw_hist_dict is not None:
            synthesized_any = True
        else:
            pass

    if synthesized_any or prior_hist_source == "synthetic_quantile":
        hist_source: HistSource = "synthetic_quantile"
    elif prior_hist_source == "empirical" or has_sample_paths:
        hist_source = "empirical"
    elif cagr_hist_dict is not None or mdd_hist_dict is not None or tuw_hist_dict is not None:
        # Legacy pre-v6 persisted rows saved synthesized histograms without real `sample_paths`.
        hist_source = "synthetic_quantile"
    else:
        hist_source = "empirical"

    report_dict["terminal_cagr_hist"] = cagr_hist_dict
    report_dict["terminal_mdd_hist"] = mdd_hist_dict
    if tuw_hist_dict is not None or "terminal_tuw_hist" in report_dict:
        report_dict["terminal_tuw_hist"] = tuw_hist_dict
    else:
        pass
    report_dict["hist_source"] = hist_source
    report_dict["has_sample_paths"] = has_sample_paths
    cagr_model = SimulationHistogramModel(**cagr_hist_dict) if cagr_hist_dict is not None else None
    mdd_model = SimulationHistogramModel(**mdd_hist_dict) if mdd_hist_dict is not None else None
    tuw_model = SimulationHistogramModel(**tuw_hist_dict) if tuw_hist_dict is not None else None
    return cagr_model, mdd_model, tuw_model, hist_source, has_sample_paths


def _build_joint_param_perturbation_specs(
    spec: sp.StrategySpec,
    perturbation_fraction: float,
) -> list[mc.PerturbationSpec]:
    """Convert `sp.perturbable_params(spec)` into `mc.PerturbationSpec` bounds for LHS sweep."""
    raw_params = sp.perturbable_params(spec)
    out: list[mc.PerturbationSpec] = []
    scale = max(1.0, perturbation_fraction / 0.20)
    for p in raw_params:
        is_int = isinstance(p.base_value, int) and not isinstance(p.base_value, bool)
        base_f = float(p.base_value)
        lo_20 = min(float(p.minus_20_value), float(p.plus_20_value))
        hi_20 = max(float(p.minus_20_value), float(p.plus_20_value))
        lo_v = base_f - (base_f - lo_20) * scale
        hi_v = base_f + (hi_20 - base_f) * scale
        if base_f > 0.0:
            lo_v = max(1.0 if is_int else 1e-4, lo_v)
        elif base_f < 0.0:
            hi_v = min(-1.0 if is_int else -1e-4, hi_v)
        else:
            pass
        if p.path == "selection.exit_rank_buffer":
            lo_v = max(float(sp.MIN_EXIT_RANK_BUFFER), lo_v)
            hi_v = min(float(sp.MAX_EXIT_RANK_BUFFER), hi_v)
        else:
            pass
        lo_v = min(lo_v, base_f)
        hi_v = max(hi_v, base_f)

        if is_int:
            step: float | None = 1.0
        elif p.path.endswith("k_atr"):
            step = 0.25
        elif p.path.endswith("pct_threshold") or p.path.endswith("rebalance_band"):
            step = 0.05
        else:
            step = None

        out.append(
            mc.PerturbationSpec(
                path=p.path,
                base_value=base_f,
                min_value=lo_v,
                max_value=hi_v,
                step=step,
                is_int=is_int,
            )
        )
    return out


def _execute_joint_param_simulation(
    conn: sqlite3.Connection,
    req: SimulationRunRequest,
    *,
    validated_as_of: str | None,
    request: Request | None = None,
    explicit_actor: str | None = None,
) -> tuple[
    int,
    str,
    SimSplitMode,
    str,
    str,
    str,
    int,
    int,
    dict[str, Any],
    dict[str, Any],
]:
    """Run Engine 2b (`run_joint_param_perturbation_mc`) under strict OOS sealing."""
    if req.split == "full_unsealed" and _is_agent_token_request(request):
        raise HTTPException(
            status_code=403,
            detail="禁止 agent / TB_AGENT_TOKEN 访问 split=full_unsealed（OOS 零偷看铁律）",
        )
    else:
        pass

    if req.strategy_id is None:
        raise HTTPException(
            status_code=422,
            detail="method=joint_param 联合参数扰动模拟必须指定 strategy_id",
        )
    else:
        pass

    row = store.get_strategy(conn, req.strategy_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"策略 #{req.strategy_id} 不存在")
    else:
        pass
    try:
        spec = sp.parse_strategy_spec_json(str(row["definition_json"]))
    except (ValueError, sp.StrategySpecError) as exc:
        raise HTTPException(status_code=422, detail=f"策略定义解析失败：{exc}") from exc

    is_promoted = _strategy_is_promoted_verified(conn, row)
    if req.split == "full_unsealed" and not is_promoted:
        raise HTTPException(
            status_code=409,
            detail=(
                f"策略 #{req.strategy_id} 尚未通过 OOS 晋升门控，禁止访问 full_unsealed；"
                "仅允许 split=dev_only"
            ),
        )
    else:
        pass
    if req.split == "full_unsealed":
        _enforce_full_unsealed_privilege(
            request=request,
            action="simulations full_unsealed",
            actor=req.actor,
            explicit_actor=explicit_actor,
        )
    else:
        pass
    eff_split: SimSplitMode = req.split

    if eff_split == "dev_only":
        try:
            dev_end_date, _ = strategies_screen._compute_dev_cutoff_from_bars(
                conn,
                spec,
                as_of=validated_as_of,
                oos_start=verify_core.FINAL_OOS_START,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Dev 区间数据不足：{exc}") from exc
        eval_as_of: str | None = (
            dev_end_date if validated_as_of is None else min(validated_as_of, dev_end_date)
        )
        bundle, _, _ = strategies_screen.load_strategy_market_bundle(
            conn,
            spec,
            as_of=eval_as_of,
            max_bar_date_exclusive=verify_core.FINAL_OOS_START,
            event_cutoff=eval_as_of,
            require_event_ledger=False,
        )
    else:
        eval_as_of = validated_as_of
        bundle, _, _ = strategies_screen.load_strategy_market_bundle(
            conn,
            spec,
            as_of=eval_as_of,
            require_event_ledger=False,
        )

    pert_specs = _build_joint_param_perturbation_specs(spec, req.perturbation_fraction)
    if not pert_specs:
        raise HTTPException(
            status_code=422,
            detail="该策略不包含可扰动的数值参数，无法执行 joint_param 模拟",
        )
    else:
        pass

    prep_cache = eng.BundlePrepCache(bundle)
    try:
        base_bt = sf.fast_run_strategy_backtest(
            spec, bundle, as_of=eval_as_of, prep_cache=prep_cache
        )
        if len(base_bt.days) < 3:
            raise ValueError("insufficient_scored_sessions: fewer than 1 scored session")
        else:
            pass
        base_mats = sv._build_market_matrices(spec, bundle, base_bt)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"基准策略执行失败：{exc}") from exc

    base_start_date = base_mats.dates[2]
    base_stat = sv._score_stage_a_from_common_start(spec, base_bt, base_mats, base_start_date)
    shared_fixings = (base_mats.us3m_fix_dates, base_mats.us3m_fix_rates)

    if req.n_draws is not None:
        eff_draws = int(req.n_draws)
    elif "n_paths" in req.model_fields_set:
        eff_draws = max(4, min(int(req.n_paths), 256))
    else:
        eff_draws = 64

    eval_cache: dict[tuple[tuple[str, int | float], ...], float | None] = {}

    def _evaluate_candidate(cand_map: Mapping[str, int | float]) -> float | None:
        cache_k = tuple(sorted(cand_map.items()))
        if cache_k in eval_cache:
            return eval_cache[cache_k]
        else:
            pass
        try:
            cur_spec = spec
            for p_path, p_val in cand_map.items():
                cur_spec = sv.apply_perturbed_param(cur_spec, p_path, p_val)
            pert_payload = {
                **sp.semantic_spec_dict(cur_spec),
                "name": spec.name,
                "description": spec.description,
                "category": spec.category,
            }
            pert_spec = sp.parse_strategy_spec(pert_payload)
            pert_bt = sf.fast_run_strategy_backtest(
                pert_spec, bundle, as_of=eval_as_of, prep_cache=prep_cache
            )
            pert_mats = sv._build_market_matrices(
                pert_spec,
                bundle,
                pert_bt,
                shared_bars_map=base_mats.bars_map,
                shared_fixings=shared_fixings,
            )
            if len(pert_mats.dates) < 3:
                score: float | None = None
            else:
                common_start = max(base_start_date, pert_mats.dates[2])
                score = sv._score_stage_a_from_common_start(
                    pert_spec, pert_bt, pert_mats, common_start
                )
        except (ValueError, sp.StrategySpecError):
            score = None
        eval_cache[cache_k] = score
        return score

    spec_hash = str(row["spec_hash"])
    jp_res = mc.run_joint_param_perturbation_mc(
        pert_specs,
        _evaluate_candidate,
        base_stat=base_stat,
        perturbation_fraction=req.perturbation_fraction,
        n_draws=eff_draws,
        spec_hash=spec_hash,
        data_fingerprint=base_bt.data_hash,
    )
    if not jp_res.valid:
        raise HTTPException(
            status_code=422,
            detail=f"联合参数扰动模拟计算未通过（reason={jp_res.missing_reason}）",
        )
    else:
        pass

    report_dict: dict[str, Any] = {
        **jp_res.to_dict(),
        "engine": "joint_param",
        "scenario_id": _JOINT_PARAM_SCENARIO_ID,
        "split": eff_split,
        "as_of": eval_as_of,
    }
    config_payload: dict[str, Any] = {
        "engine": "joint_param",
        "scenario_id": _JOINT_PARAM_SCENARIO_ID,
        "perturbation_fraction": req.perturbation_fraction,
        "n_draws": jp_res.n_draws,
        "split": eff_split,
        "as_of": validated_as_of,
    }
    return (
        int(row["id"]),
        spec_hash,
        eff_split,
        jp_res.mc_version,
        base_bt.data_hash,
        jp_res.mc_seed,
        int(jp_res.n_draws),
        max(1, len(base_bt.days) - 2),
        report_dict,
        config_payload,
    )


def _simulation_row_to_item(
    row: sqlite3.Row,
    *,
    saved: bool = True,
    idempotent_replay: bool = False,
) -> SimulationRunItem:
    report_dict = json.loads(str(row["report_json"]))
    raw_scenario = str(row["scenario_id"])
    if raw_scenario == _JOINT_PARAM_SCENARIO_ID or report_dict.get("engine") == "joint_param":
        resolved_engine: SimEngineApi = "joint_param"
    else:
        resolved_engine = row["engine"]
    n_paths_val = int(row["n_paths"])
    cagr_hist, mdd_hist, tuw_hist, hist_source, has_sample_paths = _attach_report_histograms(
        report_dict, n_paths_val
    )
    return SimulationRunItem(
        id=int(row["id"]),
        created_at=str(row["created_at"]),
        mc_version=str(row["mc_version"]),
        engine=resolved_engine,
        scenario_id=raw_scenario,
        strategy_id=int(row["strategy_id"]) if row["strategy_id"] is not None else None,
        event_id=int(row["event_id"]) if row["event_id"] is not None else None,
        spec_hash=str(row["spec_hash"]),
        data_fingerprint=str(row["data_fingerprint"]),
        config_hash=str(row["config_hash"]),
        mc_seed=str(row["mc_seed"]),
        split=row["split"],
        n_paths=n_paths_val,
        horizon_sessions=int(row["horizon_sessions"]),
        actor=row["actor"],
        actor_id=str(row["actor_id"]) if row["actor_id"] is not None else None,
        saved=saved,
        idempotent_replay=idempotent_replay,
        hist_source=hist_source,
        has_sample_paths=has_sample_paths,
        terminal_cagr_hist=cagr_hist,
        terminal_mdd_hist=mdd_hist,
        terminal_tuw_hist=tuw_hist,
        report=report_dict,
    )


def execute_simulation(
    conn: sqlite3.Connection,
    req: SimulationRunRequest,
    now: datetime,
    *,
    clock_overridden: bool = False,
    preloaded_strategy_series: tuple[Any, ...] | None = None,
    request: Request | None = None,
    explicit_actor: str | None = None,
) -> SimulationRunItem:
    """Shared Monte Carlo runner + optional persistent saver for HTTP and CLI."""
    if req.split == "full_unsealed" and _is_agent_token_request(request):
        raise HTTPException(
            status_code=403,
            detail="禁止 agent / TB_AGENT_TOKEN 访问 split=full_unsealed（OOS 零偷看铁律）",
        )
    else:
        pass

    validated_as_of = _validate_iso_day(req.as_of)
    sources_given = sum(
        1 for x in (req.strategy_id, req.event_id, req.strategy_returns) if x is not None
    )
    if sources_given != 1:
        raise HTTPException(
            status_code=422,
            detail="必须且仅能指定 strategy_id、event_id 或 strategy_returns 之一",
        )
    else:
        pass

    strategy_id: int | None = None
    event_id: int | None = None
    spec_hash = (req.spec_hash or "ad_hoc").strip() or "ad_hoc"
    eff_split: SimSplitMode = req.split
    mc_version_val: str
    api_engine: SimEngineApi
    db_engine: str
    scenario_id_val: str
    data_fp_val: str
    mc_seed_val: str
    n_paths_val: int
    horizon_val: int
    report_dict: dict[str, Any]
    config_payload: dict[str, Any]

    if req.method == "joint_param":
        (
            strategy_id,
            spec_hash,
            eff_split,
            mc_version_val,
            data_fp_val,
            mc_seed_val,
            n_paths_val,
            horizon_val,
            report_dict,
            config_payload,
        ) = _execute_joint_param_simulation(
            conn,
            req,
            validated_as_of=validated_as_of,
            request=request,
            explicit_actor=explicit_actor,
        )
        api_engine = "joint_param"
        # Persist under Engine 2 (`timing_jitter`) with distinct scenario_id so existing SQLite
        # CHECK constraint on `simulation_runs.engine` stays intact without DDL migrations.
        db_engine = "timing_jitter"
        scenario_id_val = _JOINT_PARAM_SCENARIO_ID
    else:
        dates: list[str] | None = list(req.dates) if req.dates is not None else None
        strat_rets: list[float]
        bench_rets: list[float] | None = (
            list(req.benchmark_returns) if req.benchmark_returns is not None else None
        )
        target_weights_2d: list[list[float]] | None = req.target_weights
        asset_tr_2d: list[list[float]] | None = req.asset_tr_returns
        cash_rets: list[float] | None = req.cash_returns
        data_fp: str | None = None

        if req.strategy_id is not None:
            if preloaded_strategy_series is not None:
                (
                    row,
                    _,
                    eff_split,
                    s_dates,
                    s_rets,
                    b_rets,
                    _,
                    _,
                    tw_2d,
                    atr_2d,
                    c_rets,
                    bt_fp,
                ) = preloaded_strategy_series
                if eff_split == "full_unsealed":
                    _enforce_full_unsealed_privilege(
                        request=request,
                        action="simulations full_unsealed",
                        actor=req.actor,
                        explicit_actor=explicit_actor,
                    )
                else:
                    pass
            else:
                (
                    row,
                    _,
                    eff_split,
                    s_dates,
                    s_rets,
                    b_rets,
                    _,
                    _,
                    tw_2d,
                    atr_2d,
                    c_rets,
                    bt_fp,
                ) = _extract_strategy_series(
                    conn,
                    req.strategy_id,
                    requested_split=req.split,
                    allow_auto_downgrade=False,
                    as_of=validated_as_of,
                    purge_dev_embargo=True,
                    request=request,
                    require_human_for_full_unsealed=True,
                    actor=req.actor,
                    explicit_actor=explicit_actor,
                )
            strategy_id = int(row["id"])
            spec_hash = str(row["spec_hash"])
            dates = s_dates
            strat_rets = s_rets
            bench_rets = b_rets
            target_weights_2d = tw_2d
            asset_tr_2d = atr_2d
            cash_rets = c_rets
            data_fp = bt_fp
        elif req.event_id is not None:
            (
                e_row,
                _,
                e_hash,
                eff_split,
                e_dates,
                e_rets,
                eb_rets,
                _,
                e_fp,
            ) = _extract_event_series(
                conn,
                req.event_id,
                requested_split=req.split,
                allow_auto_downgrade=False,
                as_of=validated_as_of,
                request=request,
                require_human_for_full_unsealed=True,
                actor=req.actor,
                explicit_actor=explicit_actor,
            )
            event_id = int(e_row["id"])
            spec_hash = e_hash
            dates = e_dates
            strat_rets = e_rets
            bench_rets = eb_rets
            data_fp = e_fp
        else:
            if req.split == "full_unsealed":
                _enforce_full_unsealed_privilege(
                    request=request,
                    action="simulations full_unsealed",
                    actor=req.actor,
                    explicit_actor=explicit_actor,
                )
            else:
                pass
            assert req.strategy_returns is not None
            strat_rets = list(req.strategy_returns)
            if spec_hash == "ad_hoc":
                raw_sig = verify_core.canonical_json(
                    {"returns": strat_rets[:20], "n": len(strat_rets)}
                )
                spec_hash = hashlib.sha256(raw_sig.encode()).hexdigest()
            else:
                pass

        common_mc: dict[str, Any] = {
            "benchmark_returns": bench_rets,
            "dates": dates,
            "n_paths": req.n_paths,
            "ruin_threshold_pct": req.ruin_threshold_pct,
            "split": eff_split,
            "dev_cutoff_date": verify_core.FINAL_OOS_START,
            "spec_hash": spec_hash,
            "data_fingerprint": data_fp,
        }
        if req.method in ("block_bootstrap", "cbb"):
            report = mc.run_block_bootstrap_mc(
                strat_rets,
                method="stationary" if req.method == "block_bootstrap" else "cbb",
                mean_block_length=req.mean_block_length,
                horizon_sessions=req.horizon_sessions,
                **common_mc,
            )
        elif req.method == "timing_jitter":
            if target_weights_2d is None or asset_tr_2d is None:
                target_weights_2d = [[1.0] for _ in strat_rets]
                asset_tr_2d = [[r] for r in strat_rets]
            else:
                pass
            report = mc.run_execution_fragility_mc(
                target_weights_2d,
                asset_tr_2d,
                cash_returns=cash_rets,
                base_friction_bps=req.base_friction_bps,
                **common_mc,
            )
        elif req.method == "regime_stress":
            if dates is not None and len(dates) == len(strat_rets):
                bench_for_reg = bench_rets if bench_rets is not None else strat_rets
                reg_labels, _ = _classify_regimes_for_dates(conn, dates, bench_for_reg)
            else:
                cls = rs.classify_causal_vol_regimes(
                    regime_basis="asset_rv_percentile",
                    returns=bench_rets if bench_rets is not None else strat_rets,
                    rolling_window=max(20, min(rs.DEFAULT_ROLLING_WINDOW, len(strat_rets))),
                    min_obs=min(rs.DEFAULT_MIN_OBS, max(20, len(strat_rets) // 4)),
                )
                reg_labels = cls.regimes if cls.valid else tuple("normal_vol" for _ in strat_rets)
            report = mc.run_vol_stress_mc(
                strat_rets,
                reg_labels,
                scenario=req.scenario,
                mean_block_length=req.mean_block_length or mc.DEFAULT_BLOCK_FALLBACK,
                horizon_sessions=req.horizon_sessions,
                **common_mc,
            )
        else:
            report = mc.run_garch_fhs_stress_mc(
                strat_rets,
                innovations=req.innovations,
                student_t_df=req.student_t_df,
                vol_scale=req.vol_scale,
                horizon_sessions=req.horizon_sessions,
                **common_mc,
            )

        if not report.valid:
            raise HTTPException(
                status_code=422,
                detail=f"蒙特卡洛模拟计算未通过（reason={report.missing_reason}）",
            )
        else:
            pass

        api_engine = _DOMAIN_TO_API_ENGINE.get(report.engine, req.method)
        db_engine = api_engine
        mc_version_val = report.mc_version
        scenario_id_val = report.scenario_id
        spec_hash = report.spec_hash
        data_fp_val = report.data_fingerprint
        mc_seed_val = report.mc_seed
        n_paths_val = report.n_paths
        horizon_val = report.horizon_sessions
        report_dict = report.to_dict()
        config_payload = {
            "engine": api_engine,
            "scenario": req.scenario if req.method == "regime_stress" else None,
            "innovations": req.innovations if req.method == "garch_fhs" else None,
            "student_t_df": req.student_t_df if req.method == "garch_fhs" else None,
            "vol_scale": req.vol_scale if req.method == "garch_fhs" else None,
            "mean_block_length": req.mean_block_length,
            "base_friction_bps": req.base_friction_bps if req.method == "timing_jitter" else None,
            "n_paths": n_paths_val,
            "horizon_sessions": horizon_val,
            "ruin_threshold_pct": req.ruin_threshold_pct,
            "split": eff_split,
            "as_of": validated_as_of,
        }

    cagr_hist, mdd_hist, tuw_hist, hist_source, has_sample_paths = _attach_report_histograms(
        report_dict, n_paths_val
    )
    config_hash = hashlib.sha256(verify_core.canonical_json(config_payload).encode()).hexdigest()
    now_iso = now.astimezone(UTC).isoformat(timespec="seconds")
    clean_actor_id = req.actor_id.strip() if req.actor_id and req.actor_id.strip() else None

    if not req.save:
        return SimulationRunItem(
            id=None,
            created_at=now_iso,
            mc_version=mc_version_val,
            engine=api_engine,
            scenario_id=scenario_id_val,
            strategy_id=strategy_id,
            event_id=event_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fp_val,
            config_hash=config_hash,
            mc_seed=mc_seed_val,
            split=eff_split,
            n_paths=n_paths_val,
            horizon_sessions=horizon_val,
            actor=req.actor,
            actor_id=clean_actor_id,
            saved=False,
            idempotent_replay=False,
            hist_source=hist_source,
            has_sample_paths=has_sample_paths,
            terminal_cagr_hist=cagr_hist,
            terminal_mdd_hist=mdd_hist,
            terminal_tuw_hist=tuw_hist,
            report=report_dict,
        )
    else:
        pass

    if conn.in_transaction:
        conn.commit()
    else:
        pass
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)
        saved_row, replayed = store.save_simulation_run(
            conn,
            created_at=ts,
            mc_version=mc_version_val,
            engine=db_engine,
            scenario_id=scenario_id_val,
            strategy_id=strategy_id,
            event_id=event_id,
            spec_hash=spec_hash,
            data_fingerprint=data_fp_val,
            config_hash=config_hash,
            mc_seed=mc_seed_val,
            split=eff_split,
            n_paths=n_paths_val,
            horizon_sessions=horizon_val,
            actor=req.actor,
            actor_id=clean_actor_id,
            report_json=json.dumps(report_dict, ensure_ascii=False, allow_nan=False),
            force_new=req.force_new,
        )
        if not replayed:
            store.bump_generation(conn)
        else:
            pass
        conn.commit()
        if not replayed:
            memo.invalidate(conn)
        else:
            pass
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    return _simulation_row_to_item(saved_row, saved=True, idempotent_replay=replayed)


def _compare_metric(
    rep_a: Mapping[str, Any],
    rep_b: Mapping[str, Any],
    key: str,
    sub_key: str | None = None,
) -> float | None:
    va = rep_a.get(key)
    vb = rep_b.get(key)
    if sub_key is not None:
        va = va.get(sub_key) if isinstance(va, Mapping) else None
        vb = vb.get(sub_key) if isinstance(vb, Mapping) else None
    else:
        pass
    fa = _finite(va)
    fb = _finite(vb)
    if fa is None or fb is None:
        return None
    else:
        return _finite(fb - fa)


# ---------------------------------------------------------------------------
# FastAPI Routes
# ---------------------------------------------------------------------------


def _ledger_verify_cache_key(conn: sqlite3.Connection) -> str:
    """Cheap O(1) cache key including `PRAGMA schema_version` and chain heads so direct DDL/row
    tampering (e.g. `DROP TRIGGER`) invalidates cached ledger responses deterministically."""
    sv_row = conn.execute("PRAGMA schema_version").fetchone()
    schema_ver = int(sv_row[0]) if sv_row is not None else 0
    ev_cnt, _, ev_head = _ledger_chain_head(conn, "event_trials")
    st_cnt, _, st_head = _ledger_chain_head(conn, "strategy_trials")
    return (
        f"ledger:verify:v1:sv={schema_ver}:ev={ev_cnt}:{ev_head or ''}:st={st_cnt}:{st_head or ''}"
    )


@router.get(
    "/api/ledger/verify",
    operation_id="verifyLedger",
    response_model=LedgerVerifyResponse,
)
def verify_ledger_endpoint(request: Request, conn: ReadConn) -> Response:
    """Read-only mirror of `tb ledger verify` (4-trigger hash chains + dividend sanity)."""
    return memo.cached_response(
        request,
        conn,
        _ledger_verify_cache_key(conn),
        lambda: build_ledger_verify(conn),
    )


def _parse_as_of_422(as_of: str | None) -> str | None:
    try:
        return _validate_iso_day(as_of)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _load_series_points(
    conn: sqlite3.Connection,
    key: str,
    *,
    as_of: str | None,
) -> list[tuple[str, float]]:
    """Load finite point-in-time `series_points` trying raw, upper, and `CBOE_` alias."""
    raw = key.strip()
    if not raw:
        return []
    else:
        pass
    upper = raw.upper()
    candidates: list[str] = [raw]
    if upper not in candidates:
        candidates.append(upper)
    else:
        pass
    if not upper.startswith("CBOE_"):
        cboe_cand = f"CBOE_{upper}"
        if cboe_cand not in candidates:
            candidates.append(cboe_cand)
        else:
            pass
    else:
        pass

    for cand in candidates:
        raw_pts = store.get_series(conn, cand)
        pts: list[tuple[str, float]] = []
        for d, v in raw_pts:
            if as_of is not None and d > as_of:
                continue
            else:
                pass
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if math.isfinite(fv):
                pts.append((d, fv))
            else:
                pass
        if pts:
            return pts
        else:
            pass
    return []


def _resolve_1d_returns(
    conn: sqlite3.Connection,
    *,
    returns: Sequence[float] | None,
    strategy_id: int | None,
    symbol: str | None,
    validated_as_of: str | None,
    window: int | None,
    missing_detail: str,
) -> tuple[list[float], list[str] | None, str | None, str]:
    """Resolve 1-D returns from inline list, Dev strategy backtest, symbol bars, or series."""
    dates: list[str] | None = None
    as_of_eff = validated_as_of
    ret_basis = "raw_input"
    if returns is not None:
        rets = list(returns)
    elif strategy_id is not None:
        _, _, _, d_list, s_rets, _, _, _, _, _, _, _ = _extract_strategy_series(
            conn,
            strategy_id,
            requested_split="dev_only",
            allow_auto_downgrade=True,
            as_of=validated_as_of,
            purge_dev_embargo=True,
        )
        dates = d_list
        rets = s_rets
        as_of_eff = d_list[-1] if d_list else validated_as_of
        ret_basis = "strategy_dev_net"
    elif symbol is not None and symbol.strip():
        d_list, s_rets, basis = _load_symbol_returns(conn, symbol, as_of=validated_as_of)
        if s_rets:
            dates = d_list
            rets = s_rets
            as_of_eff = d_list[-1]
            ret_basis = basis
        else:
            pts = _load_series_points(conn, symbol, as_of=validated_as_of)
            diff_dates: list[str] = []
            diff_vals: list[float] = []
            for idx in range(1, len(pts)):
                diff = pts[idx][1] - pts[idx - 1][1]
                if math.isfinite(diff):
                    diff_dates.append(pts[idx][0])
                    diff_vals.append(diff)
                else:
                    pass
            if not diff_vals:
                raise HTTPException(
                    status_code=404,
                    detail=f"未找到 {symbol.strip().upper()} 有效日线或序列",
                )
            else:
                pass
            dates = diff_dates
            rets = diff_vals
            as_of_eff = pts[-1][0]
            ret_basis = "series_level_diff"
    else:
        raise HTTPException(status_code=422, detail=missing_detail)

    if window is not None and len(rets) > window:
        rets = rets[-window:]
        if dates is not None:
            dates = dates[-window:]
        else:
            pass
    else:
        pass
    return rets, dates, as_of_eff, ret_basis


def _resolve_2d_panel(
    conn: sqlite3.Connection,
    *,
    returns_2d: list[list[float]] | None,
    symbols: list[str] | None,
    dates_in: list[str] | None,
    validated_as_of: str | None,
    window: int,
    insufficient_detail: str,
) -> tuple[Sequence[Sequence[float]] | np.ndarray, list[str], list[str] | None, str | None, str]:
    """Resolve 2-D multi-asset return matrix from inline arrays or DB cross-asset panel."""
    if returns_2d is not None:
        syms = _validate_inline_returns_2d(returns_2d, symbols)
        n_rows = len(returns_2d)
        rolling_dates: list[str] | None = None
        if dates_in is not None:
            if len(dates_in) != n_rows:
                raise HTTPException(
                    status_code=422,
                    detail=f"dates 长度（{len(dates_in)}）必须与 returns_2d 行数（{n_rows}）一致",
                )
            else:
                rolling_dates = list(dates_in)
        else:
            pass
        return returns_2d, syms, rolling_dates, validated_as_of, "raw_input"
    else:
        syms_in = symbols if symbols else list(DEFAULT_CROSS_ASSET_PANEL)
        dates, kept_syms, mat, basis = _align_symbol_return_panel(
            conn, syms_in, as_of=validated_as_of, window=window
        )
        if len(kept_syms) < 2 or mat.shape[0] < 20:
            raise HTTPException(status_code=422, detail=insufficient_detail)
        else:
            pass
        return mat, kept_syms, dates, dates[-1], basis


@router.get(
    "/api/math/cross-asset-profile",
    operation_id="getCrossAssetProfile",
    response_model=CrossAssetProfileResponse,
)
def get_cross_asset_profile_endpoint(
    request: Request,
    conn: ReadConn,
    window: Annotated[int, Query(ge=20, le=2520)] = 252,
    as_of: Annotated[str | None, Query()] = None,
    symbols: Annotated[str | None, Query()] = None,
) -> Response:
    """Read-only cross-asset PCA, Ledoit-Wolf correlation & causal EWMA/GARCH vol panel."""
    validated_as_of = _parse_as_of_422(as_of)
    sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()] if symbols else None
    sym_list = sym_list or None
    cache_key = (
        f"math:cross_asset:v1:w={window}:as_of={validated_as_of or ''}:"
        f"syms={','.join(sym_list) if sym_list else ''}"
    )
    try:
        return memo.cached_response(
            request,
            conn,
            cache_key,
            lambda: build_cross_asset_profile(
                conn, window=window, as_of=validated_as_of, symbols=sym_list
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/api/math/metrics", operation_id="computeMathMetrics")
def compute_math_metrics_endpoint(
    body: MathMetricsRequest,
    conn: ReadConn,
) -> dict[str, Any]:
    """Stateless read-only MinTRL, Time-Under-Water, VaR/ES & Volatility Drag calculator."""
    validated_as_of = _parse_as_of_422(body.as_of)
    rets, _, as_of_eff, ret_basis = _resolve_1d_returns(
        conn,
        returns=body.returns,
        strategy_id=body.strategy_id,
        symbol=body.symbol,
        validated_as_of=validated_as_of,
        window=body.window,
        missing_detail="必须提供 returns、symbol 或 strategy_id 之一",
    )
    min_trl = qm.compute_min_trl(
        rets,
        sr_benchmark_ann=body.sr_benchmark_ann,
        alpha=body.alpha,
        use_hac=body.use_hac,
    )
    tuw = qm.compute_time_under_water(rets, top_n=body.top_n)
    var_es = qm.compute_var_es(rets, levels=tuple(body.levels))
    drag = qm.compute_volatility_drag(rets)
    return {
        "schema_version": "tb.math.metrics/1",
        "as_of": as_of_eff,
        "return_basis": ret_basis,
        "n_obs": len(rets),
        "min_trl": min_trl.to_dict(),
        "time_under_water": tuw.to_dict(),
        "var_es": var_es.to_dict(),
        "vol_drag": drag.to_dict(),
    }


@router.post("/api/math/factors", operation_id="computeMathFactors")
def compute_math_factors_endpoint(
    body: MathFactorsRequest,
    conn: ReadConn,
) -> dict[str, Any]:
    """Stateless read-only Newey-West HAC multi-factor OLS attribution."""
    validated_as_of = _parse_as_of_422(body.as_of)

    def _compute() -> dict[str, Any]:
        as_of_eff = validated_as_of
        ret_basis = "raw_input"
        if body.strategy_returns is not None and body.factor_returns is not None:
            strat_arr = list(body.strategy_returns)
            fac_map = {k: list(v) for k, v in body.factor_returns.items()}
        else:
            s_rets, dates, _, ret_basis = _resolve_1d_returns(
                conn,
                returns=None,
                strategy_id=body.strategy_id,
                symbol=body.symbol,
                validated_as_of=validated_as_of,
                window=None,
                missing_detail="必须提供 strategy_returns+factor_returns，或 symbol/strategy_id",
            )
            assert dates is not None
            strat_by_d = dict(zip(dates, s_rets, strict=True))
            fac_syms = (
                [s.strip().upper() for s in body.factor_symbols if s.strip()]
                if body.factor_symbols
                else [s for s in DEFAULT_FACTOR_SYMBOLS if store.has_bars(conn, s)]
            )
            if not fac_syms:
                raise HTTPException(status_code=422, detail="缺少可用因子标的日线")
            else:
                pass
            fac_by_sym: dict[str, dict[str, float]] = {}
            common = set(strat_by_d.keys())
            for fsym in fac_syms:
                fd, fr, _ = _load_symbol_returns(conn, fsym, as_of=validated_as_of)
                if fd:
                    fmap = dict(zip(fd, fr, strict=True))
                    fac_by_sym[fsym] = fmap
                    common.intersection_update(fmap.keys())
                else:
                    pass
            ordered = sorted(common)
            if body.window is not None and len(ordered) > body.window:
                ordered = ordered[-body.window :]
            else:
                pass
            if not ordered:
                raise HTTPException(status_code=422, detail="标的与因子无重叠交易日")
            else:
                pass
            as_of_eff = ordered[-1]
            strat_arr = [strat_by_d[d] for d in ordered]
            fac_map = {fsym: [fmap[d] for d in ordered] for fsym, fmap in fac_by_sym.items()}

        ols = qm.compute_factor_ols(strat_arr, fac_map)
        return {
            "schema_version": "tb.math.factors/1",
            "as_of": as_of_eff,
            "return_basis": ret_basis,
            "factor_ols": ols.to_dict(),
        }

    if body.strategy_returns is None and body.factor_returns is None:
        norm_sym = body.symbol.strip().upper() if body.symbol and body.symbol.strip() else ""
        norm_fac = (
            ",".join(s.strip().upper() for s in body.factor_symbols if s.strip())
            if body.factor_symbols
            else ""
        )
        cache_key = (
            f"math:factors:v1:sid={body.strategy_id}:sym={norm_sym}:fac={norm_fac}:"
            f"as_of={validated_as_of or ''}:w={body.window}"
        )
        return memo.remember(conn, cache_key, _compute)
    else:
        return _compute()


def _run_factor_screen(
    conn: sqlite3.Connection,
    *,
    expression: str,
    name: str | None = None,
    symbols: Sequence[str] = (),
    returns_2d: Sequence[Sequence[float | None]] | None = None,
    dates: Sequence[str] | None = None,
    benchmark_symbols: Sequence[str] = DEFAULT_FACTOR_SYMBOLS,
    benchmark_returns: Mapping[str, Sequence[float | None]] | None = None,
    registry_returns: Mapping[str, Sequence[float | None]] | None = None,
    embargo_sessions: int = fs.MIN_EMBARGO_SESSIONS,
    as_of: str | None = None,
    window: int = 5000,
    track: fs.EvalTrack = "cross_sectional",
    include_mimic_returns: bool = False,
) -> dict[str, Any]:
    """Shared read-only Stage-0 factor screener strictly sealed `< FINAL_OOS_START`."""
    try:
        parsed_expr = fs.parse_factor_expression(expression)
    except fs.FactorExpressionError as exc:
        raise HTTPException(status_code=422, detail=f"非法因子表达式：{exc}") from exc

    validated_as_of = _parse_as_of_422(as_of)
    # Hard OOS seal: Stage-0 factor screening ALWAYS truncates strictly < FINAL_OOS_START
    # (for TB_AGENT_TOKEN, non-human, and unsealed callers alike — zero OOS access).
    sealed_cutoff = verify_core.FINAL_OOS_START
    eff_as_of = (
        validated_as_of
        if (validated_as_of is not None and validated_as_of < sealed_cutoff)
        else None
    )

    cleaned_syms = [s.strip().upper() for s in symbols if s.strip()]
    if returns_2d is not None:
        if dates is None or len(dates) != len(returns_2d):
            raise HTTPException(status_code=422, detail="returns_2d 必须与等长 dates 同时提供")
        else:
            pass
        if not cleaned_syms:
            raise HTTPException(status_code=422, detail="使用 returns_2d 时必须提供 symbols")
        else:
            pass
        expected_cols = len(cleaned_syms)
        for row_idx, row in enumerate(returns_2d):
            if len(row) != expected_cols:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"returns_2d 第 {row_idx} 行长度 {len(row)} "
                        f"与 symbols 数量 {expected_cols} 不一致"
                    ),
                )
            else:
                pass
        prev_d: str | None = None
        for d_str in dates:
            try:
                iso_ok = len(d_str) == 10 and date.fromisoformat(d_str).isoformat() == d_str
            except ValueError:
                iso_ok = False
            if not iso_ok:
                raise HTTPException(status_code=422, detail=f"dates 必须为 YYYY-MM-DD：{d_str}")
            elif prev_d is not None and d_str <= prev_d:
                raise HTTPException(status_code=422, detail="dates 必须严格按时间升序排列且无重复")
            else:
                prev_d = d_str
        ordered_dates = list(dates)
        eff_syms = cleaned_syms
        mat_raw: Any = returns_2d
        ret_basis: str = "raw_input"
        bench_map: dict[str, list[float | None]] = (
            {k.strip().upper(): list(v) for k, v in benchmark_returns.items()}
            if benchmark_returns is not None
            else {}
        )
    else:
        req_syms = (
            cleaned_syms
            if cleaned_syms
            else [s for s in DEFAULT_CROSS_ASSET_PANEL if store.has_bars(conn, s)]
        )
        if not req_syms:
            raise HTTPException(status_code=422, detail="缺少可用标的日线用于因子筛选")
        else:
            pass
        loaded_map: dict[str, tuple[list[str], list[float], tr.ReturnBasis]] = {}
        ordered_dates, eff_syms, mat_np, ret_basis = _align_symbol_return_panel(
            conn,
            req_syms,
            as_of=eff_as_of,
            window=window,
            max_date_exclusive=sealed_cutoff,
            join="outer",
            min_finite_symbols=fs.MIN_CS_ASSETS,
            loaded_out=loaded_map,
        )
        if not ordered_dates or not eff_syms:
            raise HTTPException(status_code=422, detail="标的面在 Dev 区间内无重叠交易日")
        else:
            pass
        mat_raw = mat_np
        wanted_benches = list(
            dict.fromkeys(
                [
                    *(s.strip().upper() for s in benchmark_symbols if s.strip()),
                    *parsed_expr.referenced_benchmarks,
                ]
            )
        )
        bench_map = {}
        for b_sym in wanted_benches:
            if b_sym in loaded_map:
                bd, br, _ = loaded_map[b_sym]
            else:
                bd, br, _ = _load_symbol_returns(
                    conn, b_sym, as_of=eff_as_of, max_date_exclusive=sealed_cutoff
                )
            if not bd:
                continue
            else:
                pass
            b_lookup = dict(zip(bd, br, strict=True))
            bench_map[b_sym] = [b_lookup.get(d) for d in ordered_dates]

    result = fs.screen_factor_panel(
        parsed_expr.source,
        ordered_dates,
        eff_syms,
        mat_raw,
        benchmark_returns=bench_map if bench_map else None,
        registry_returns=registry_returns,
        max_date_exclusive=sealed_cutoff,
        embargo_sessions=embargo_sessions,
        track=track,
    )
    return {
        "schema_version": "tb.math.factor_screen/1",
        "name": name,
        "oos_accessed": False,
        "dev_cutoff": sealed_cutoff,
        "embargo_sessions": max(fs.MIN_EMBARGO_SESSIONS, int(embargo_sessions)),
        "return_basis": ret_basis,
        "as_of": result.end_date,
        "symbols": eff_syms,
        "result": result.to_dict(include_mimic_returns=include_mimic_returns),
    }


def _record_factor_screen_audit(
    conn: sqlite3.Connection,
    now: datetime,
    payload: Mapping[str, Any],
    *,
    track: fs.EvalTrack = "cross_sectional",
) -> None:
    expr_str = str(payload["result"]["expression"])
    base_key = f"{expr_str}|{','.join(sorted(payload['symbols']))}"
    audit_key = base_key if track == "cross_sectional" else f"{base_key}|track={track}"
    audit_hash = hashlib.sha256(audit_key.encode("utf-8")).hexdigest()
    ts = now.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    try:
        inserted = store.record_screening_audit(
            conn,
            created_at=ts,
            kind="strategy",
            hypothesis_family="factor_screen:stage0",
            spec_hash=audit_hash,
            stage="factor_screen",
            reason=f"expr={expr_str[:120]}",
        )
        if inserted:
            conn.commit()
        else:
            pass
    except sqlite3.OperationalError:
        pass


@router.get(
    "/api/math/factor-screen",
    operation_id="screenMathFactorGet",
    response_model=MathFactorScreenResponse,
)
def screen_math_factor_get_endpoint(
    conn: Conn,
    now: Now,
    expression: Annotated[str, Query(min_length=1, max_length=fs.MAX_EXPR_CHARS)],
    name: Annotated[str | None, Query(max_length=120)] = None,
    symbols: Annotated[str | None, Query(max_length=512)] = None,
    window: Annotated[int, Query(ge=80, le=5000)] = 5000,
    embargo_sessions: Annotated[int, Query(ge=21, le=252)] = fs.MIN_EMBARGO_SESSIONS,
    track: Annotated[fs.EvalTrack, Query()] = "cross_sectional",
    as_of: Annotated[str | None, Query(max_length=32)] = None,
) -> MathFactorScreenResponse:
    """GET Stage-0 causal factor screener strictly sealed `< FINAL_OOS_START`."""
    if symbols is None:
        sym_list: list[str] = []
    else:
        raw_parts = [s.strip().upper() for s in symbols.split(",") if s.strip()]
        if not raw_parts:
            raise HTTPException(status_code=422, detail="symbols 不能为空白或纯分隔符")
        elif len(raw_parts) > 50:
            raise HTTPException(status_code=422, detail="symbols 数量不能超过 50 个")
        else:
            pass
        for sym in raw_parts:
            if not fs._SYMBOL_RE.match(sym):
                raise HTTPException(status_code=422, detail=f"非法标的代码：{sym}")
            else:
                pass
        sym_list = list(dict.fromkeys(raw_parts))
    payload = _run_factor_screen(
        conn,
        expression=expression,
        name=name,
        symbols=sym_list,
        benchmark_symbols=DEFAULT_FACTOR_SYMBOLS,
        window=window,
        embargo_sessions=embargo_sessions,
        as_of=as_of,
        track=track,
        include_mimic_returns=False,
    )
    _record_factor_screen_audit(conn, now, payload, track=track)
    return MathFactorScreenResponse.model_validate(payload)


@router.post("/api/math/factor-screen", operation_id="screenMathFactor")
def screen_math_factor_endpoint(
    body: MathFactorScreenRequest,
    request: Request,
    conn: Conn,
    now: Now,
) -> dict[str, Any]:
    """Read-only Stage-0 causal factor screener strictly sealed `< FINAL_OOS_START`.

    Idempotently appends each distinct valid `(expression, sorted_symbols)` screen into
    append-only `screening_audit` (`kind='strategy'`, `stage='factor_screen'`) so
    `strategy-proto-v1.4` honestly deflates DSR by recorded factor screens.
    """
    _ = _is_agent_token_request(request)
    payload = _run_factor_screen(
        conn,
        expression=body.expression,
        name=body.name,
        symbols=body.symbols,
        returns_2d=body.returns_2d,
        dates=body.dates,
        benchmark_symbols=body.benchmark_symbols,
        benchmark_returns=body.benchmark_returns,
        registry_returns=body.registry_returns,
        embargo_sessions=body.embargo_sessions,
        as_of=body.as_of,
        window=body.window,
        track=body.track,
        include_mimic_returns=body.include_mimic_returns,
    )
    _record_factor_screen_audit(conn, now, payload, track=body.track)
    return payload


@router.post("/api/math/vol", operation_id="computeMathVol")
def compute_math_vol_endpoint(
    body: MathVolRequest,
    conn: ReadConn,
) -> dict[str, Any]:
    """Stateless read-only causal EWMA, GARCH(1,1) MLE / causal filter, and vol-drag."""
    validated_as_of = _parse_as_of_422(body.as_of)
    rets, dates, as_of_eff, ret_basis = _resolve_1d_returns(
        conn,
        returns=body.returns,
        strategy_id=None,
        symbol=body.symbol,
        validated_as_of=validated_as_of,
        window=body.window,
        missing_detail="必须提供 returns 或 symbol",
    )

    ewma_seq = qm.compute_causal_ewma_vol(rets, lam=body.lam, seed_window=body.seed_window)
    garch_fit = qm.fit_garch11_mle(rets, dist=body.dist) if body.fit_mle else None
    garch_causal = (
        qm.compute_causal_garch11_vol(
            rets,
            min_fit_window=min(252, max(63, len(rets) // 2)),
            refit_every=42,
            dist=body.dist,
        )
        if body.causal_garch
        else None
    )
    drag = qm.compute_volatility_drag(rets)
    rv21 = _rolling_realized_21d(rets)

    latest_ewma = next((v for v in reversed(ewma_seq) if v is not None), None)
    latest_garch_causal = (
        next((v for v in reversed(garch_causal) if v is not None), None)
        if garch_causal is not None
        else None
    )
    n_tail = min(body.tail_points, len(rets))
    start_i = len(rets) - n_tail
    recent_points = [
        {
            "index": i,
            "date": dates[i] if dates is not None else None,
            "ewma_vol_pct": _finite(ewma_seq[i]) if ewma_seq[i] is not None else None,
            "garch_causal_vol_pct": (
                _finite(garch_causal[i])
                if garch_causal is not None and garch_causal[i] is not None
                else None
            ),
            "realized_21d_pct": rv21[i],
        }
        for i in range(start_i, len(rets))
    ]
    garch_fit_dict: dict[str, Any] | None = None
    if garch_fit is not None:
        gf_raw = garch_fit.to_dict()
        gf_raw["conditional_vol_ann_pct"] = gf_raw["conditional_vol_ann_pct"][-n_tail:]
        gf_raw["standardized_residuals"] = gf_raw["standardized_residuals"][-n_tail:]
        garch_fit_dict = gf_raw
    else:
        pass

    return {
        "schema_version": "tb.math.vol/1",
        "as_of": as_of_eff,
        "return_basis": ret_basis,
        "n_obs": len(rets),
        "ewma_vol_ann_pct": _finite(latest_ewma) if latest_ewma is not None else None,
        "garch_vol_ann_pct": (
            _finite(latest_garch_causal)
            if latest_garch_causal is not None
            else (garch_fit.next_day_vol_ann_pct if garch_fit is not None else None)
        ),
        "vol_drag": drag.to_dict(),
        "garch_fit": garch_fit_dict,
        "recent_points": recent_points,
    }


def _validate_inline_returns_2d(
    returns_2d: list[list[float]],
    symbols: list[str] | None,
) -> list[str]:
    if not returns_2d:
        raise HTTPException(status_code=422, detail="returns_2d 不能为空矩阵")
    else:
        pass
    n_cols = len(returns_2d[0])
    if n_cols < 2:
        raise HTTPException(status_code=422, detail="returns_2d 至少需要 2 列资产收益序列")
    else:
        pass
    if any(len(row) != n_cols for row in returns_2d):
        raise HTTPException(status_code=422, detail="returns_2d 每一行的列数必须一致")
    else:
        pass
    syms = list(symbols) if symbols else [f"A{i + 1}" for i in range(n_cols)]
    if len(syms) != n_cols:
        raise HTTPException(
            status_code=422,
            detail=f"symbols 长度（{len(syms)}）必须与 returns_2d 列数（{n_cols}）一致",
        )
    else:
        return syms


@router.post("/api/math/cov", operation_id="computeMathCov")
def compute_math_cov_endpoint(
    body: MathCovRequest,
    conn: ReadConn,
) -> dict[str, Any]:
    """Stateless read-only Ledoit-Wolf covariance & optional rolling correlation summary."""
    validated_as_of = _parse_as_of_422(body.as_of)
    mat_input, syms, rolling_dates_src, as_of_eff, ret_basis = _resolve_2d_panel(
        conn,
        returns_2d=body.returns_2d,
        symbols=body.symbols,
        dates_in=body.dates,
        validated_as_of=validated_as_of,
        window=body.window,
        insufficient_detail="有效标的或重叠交易日不足，无法估计协方差",
    )
    n_rows = int(mat_input.shape[0]) if isinstance(mat_input, np.ndarray) else len(mat_input)
    lw = qm.compute_ledoit_wolf_cov(mat_input, syms, target=body.target)

    rolling_payload: dict[str, Any] | None = None
    if body.rolling_window is not None:
        if body.rolling_window > n_rows:
            raise HTTPException(
                status_code=422,
                detail=f"rolling_window（{body.rolling_window}）不能超过可用样本行数（{n_rows}）",
            )
        else:
            pass
        rolled = qm.rolling_ledoit_wolf_cov(
            mat_input,
            syms,
            window=body.rolling_window,
            target=body.target,
        )
        roll_dates: list[str] = []
        roll_eff_rank: list[float | None] = []
        roll_avg_corr: list[float | None] = []
        roll_shrink: list[float | None] = []
        for idx, res_i in enumerate(rolled):
            if res_i is None:
                continue
            else:
                pass
            roll_dates.append(rolling_dates_src[idx] if rolling_dates_src is not None else str(idx))
            if res_i.valid and res_i.corr is not None:
                c_mat = np.asarray(res_i.corr, dtype=np.float64)
                n_a = int(c_mat.shape[0])
                avg_c = (
                    float((np.sum(c_mat) - float(n_a)) / float(n_a * (n_a - 1)))
                    if n_a >= 2
                    else None
                )
                eigs = np.linalg.eigvalsh(c_mat)
                pos = eigs[eigs > 1e-12]
                if pos.size > 0:
                    probs = pos / float(np.sum(pos))
                    eff_r: float | None = float(np.exp(-np.sum(probs * np.log(probs))))
                else:
                    eff_r = None
                roll_eff_rank.append(_finite(eff_r))
                roll_avg_corr.append(_finite(avg_c))
                roll_shrink.append(_finite(res_i.shrinkage_delta))
            else:
                roll_eff_rank.append(None)
                roll_avg_corr.append(None)
                roll_shrink.append(None)
        rolling_payload = {
            "window": body.rolling_window,
            "dates": roll_dates,
            "effective_rank": roll_eff_rank,
            "avg_corr": roll_avg_corr,
            "shrinkage_alpha": roll_shrink,
        }
    else:
        pass

    return {
        "schema_version": "tb.math.cov/1",
        "as_of": as_of_eff,
        "return_basis": ret_basis,
        "ledoit_wolf": lw.to_dict(),
        "rolling": rolling_payload,
    }


@router.post("/api/math/pca", operation_id="computeMathPca")
def compute_math_pca_endpoint(
    body: MathPcaRequest,
    conn: ReadConn,
) -> dict[str, Any]:
    """Stateless read-only PCA / Effective Independent Bets / Absorption Ratio calculator."""
    validated_as_of = _parse_as_of_422(body.as_of)
    mat_input, syms, _, as_of_eff, ret_basis = _resolve_2d_panel(
        conn,
        returns_2d=body.returns_2d,
        symbols=body.symbols,
        dates_in=None,
        validated_as_of=validated_as_of,
        window=body.window,
        insufficient_detail="有效标的或重叠交易日不足，无法计算 PCA",
    )
    lw_post = (
        qm.compute_ledoit_wolf_cov(mat_input, syms, target=body.target)
        if body.use_ledoit_wolf
        else None
    )
    pca_res = qm.compute_pca_profile(
        mat_input,
        syms,
        use_ledoit_wolf=body.use_ledoit_wolf,
        lw_target=body.target,
        portfolio_weights=body.portfolio_weights,
        precomputed_lw=lw_post,
    )
    pca_verdict_post: PcaVerdictModel | None = None
    if pca_res.valid:
        corr_post = (
            lw_post.to_dict().get("corr") if (lw_post is not None and lw_post.valid) else None
        )
        if corr_post is None and mat_input.shape[0] >= 2 and mat_input.shape[1] >= 2:
            raw_c = np.corrcoef(mat_input, rowvar=False)
            if np.all(np.isfinite(raw_c)):
                corr_post = raw_c.tolist()
            else:
                pass
        else:
            pass
        pca_verdict_post = _compute_pca_verdict(
            pca_res,
            corr_symbols=syms,
            corr_matrix=corr_post,
        )
    else:
        pass
    return {
        "schema_version": "tb.math.pca/1",
        "as_of": as_of_eff,
        "return_basis": ret_basis,
        "pca": _format_pca_dict(pca_res, verdict=pca_verdict_post),
    }


@router.post("/api/math/stationarity", operation_id="computeMathStationarity")
def compute_math_stationarity_endpoint(
    body: MathStationarityRequest,
    conn: ReadConn,
) -> dict[str, Any]:
    """Stateless read-only ADF unit-root, OU/AR(1) half-life, ACF & Ljung-Box diagnostics."""
    validated_as_of = _parse_as_of_422(body.as_of)

    as_of_eff = validated_as_of
    if body.series is not None:
        vals = list(body.series)
    elif body.series_key is not None and body.series_key.strip():
        pts = _load_series_points(conn, body.series_key, as_of=validated_as_of)
        if body.use_returns:
            diffs = [
                pts[i][1] - pts[i - 1][1]
                for i in range(1, len(pts))
                if math.isfinite(pts[i][1] - pts[i - 1][1])
            ]
            if not diffs:
                raise HTTPException(
                    status_code=404, detail=f"未找到序列 {body.series_key.strip()} 的足够观测值"
                )
            else:
                pass
            as_of_eff = pts[-1][0]
            vals = diffs
        else:
            if not pts:
                raise HTTPException(
                    status_code=404, detail=f"未找到序列 {body.series_key.strip()} 的观测值"
                )
            else:
                pass
            as_of_eff = pts[-1][0]
            vals = [v for _, v in pts]
    elif body.symbol is not None and body.symbol.strip():
        sym = body.symbol.strip().upper()
        if body.use_returns:
            dates, rets, _ = _load_symbol_returns(conn, sym, as_of=validated_as_of)
            if rets:
                as_of_eff = dates[-1]
                vals = rets
            else:
                pts = _load_series_points(conn, body.symbol, as_of=validated_as_of)
                diffs = [
                    pts[i][1] - pts[i - 1][1]
                    for i in range(1, len(pts))
                    if math.isfinite(pts[i][1] - pts[i - 1][1])
                ]
                if not diffs:
                    raise HTTPException(status_code=404, detail=f"未找到 {sym} 有效日线或序列")
                else:
                    pass
                as_of_eff = pts[-1][0]
                vals = diffs
        else:
            bars = [
                b
                for b in store.get_bars(conn, sym)
                if (validated_as_of is None or b.date <= validated_as_of)
                and math.isfinite(float(b.close))
            ]
            if bars:
                as_of_eff = bars[-1].date
                vals = [float(b.close) for b in bars]
            else:
                pts = _load_series_points(conn, body.symbol, as_of=validated_as_of)
                if not pts:
                    raise HTTPException(status_code=404, detail=f"未找到 {sym} 有效日线或序列")
                else:
                    pass
                as_of_eff = pts[-1][0]
                vals = [v for _, v in pts]
    else:
        raise HTTPException(status_code=422, detail="必须提供 series、symbol 或 series_key 之一")

    if body.window is not None and len(vals) > body.window:
        vals = vals[-body.window :]
    else:
        pass

    prof = qm.compute_stationarity_profile(
        vals,
        max_acf_lag=body.max_acf_lag,
        adf_regression=body.adf_regression,
        adf_autolag=body.adf_autolag,
        adf_max_lag=body.adf_max_lag,
    )
    return {
        "schema_version": "tb.math.stationarity/1",
        "as_of": as_of_eff,
        "n_obs": len(vals),
        "stationarity": prof.to_dict(),
    }


def compute_regime_matrix_response(
    conn: sqlite3.Connection,
    *,
    strategy_id: int | None = None,
    event_id: int | None = None,
    dates: Sequence[str] | None = None,
    strategy_returns: Sequence[float] | None = None,
    benchmark_returns: Sequence[float] | None = None,
    regime_labels: Sequence[rs.VolRegime] | None = None,
    exposures: Sequence[float] | None = None,
    turnovers: Sequence[float] | None = None,
    basis: rs.RegimeBasis = "vix_hybrid",
    requested_split: SimSplitMode = "dev_only",
    allow_auto_downgrade: bool = False,
    include_cross_asset: bool = False,
    cross_asset_symbols: Sequence[str] | None = None,
    as_of: str | None = None,
    min_regime_covered_sessions: int = 63,
    preloaded_strategy_series: tuple[Any, ...] | None = None,
) -> RegimeMatrixResponse:
    """Shared volatility-regime + cross-asset stability evaluator for HTTP GET/POST & CLI."""
    validated_as_of = _validate_iso_day(as_of)
    eff_split: SimSplitMode = requested_split
    eff_basis: str = basis
    cross_asset_payload: dict[str, Any] | None = None

    if strategy_id is not None:
        if preloaded_strategy_series is not None:
            (
                _,
                spec,
                eff_split,
                s_dates,
                s_rets,
                b_rets,
                s_exp,
                s_turn,
                _,
                _,
                _,
                _,
            ) = preloaded_strategy_series
        else:
            (
                _,
                spec,
                eff_split,
                s_dates,
                s_rets,
                b_rets,
                s_exp,
                s_turn,
                _,
                _,
                _,
                _,
            ) = _extract_strategy_series(
                conn,
                strategy_id,
                requested_split=requested_split,
                allow_auto_downgrade=allow_auto_downgrade,
                as_of=validated_as_of,
                purge_dev_embargo=True,
            )
        reg_labels, eff_basis = _classify_regimes_for_dates(conn, s_dates, b_rets, basis=basis)
        stab = rs.evaluate_vol_regime_stability(
            dates=s_dates,
            strategy_returns=s_rets,
            benchmark_returns=b_rets,
            regime_labels=reg_labels,
            exposures=s_exp,
            turnovers=s_turn,
            split=eff_split,
            dev_end_date=verify_core.FINAL_OOS_START,
            min_regime_covered_sessions=min_regime_covered_sessions,
        )
        if include_cross_asset:
            cross_asset_payload = _build_cross_asset_stability_payload(
                conn,
                spec,
                split=eff_split,
                basis=basis,
                as_of=validated_as_of,
                candidate_symbols=cross_asset_symbols,
                min_regime_covered_sessions=min_regime_covered_sessions,
                primary_precomputed=(s_dates, s_rets, b_rets, s_exp, s_turn, reg_labels, stab),
            )
        else:
            pass
        eff_as_of = s_dates[-1] if s_dates else validated_as_of
    elif event_id is not None:
        (
            _,
            _,
            _,
            eff_split,
            e_dates,
            e_rets,
            eb_rets,
            e_exp,
            _,
        ) = _extract_event_series(
            conn,
            event_id,
            requested_split=requested_split,
            allow_auto_downgrade=allow_auto_downgrade,
            as_of=validated_as_of,
        )
        reg_labels, eff_basis = _classify_regimes_for_dates(conn, e_dates, eb_rets, basis=basis)
        stab = rs.evaluate_vol_regime_stability(
            dates=e_dates,
            strategy_returns=e_rets,
            benchmark_returns=eb_rets,
            regime_labels=reg_labels,
            exposures=e_exp,
            split=eff_split,
            dev_end_date=verify_core.FINAL_OOS_START,
            min_regime_covered_sessions=min_regime_covered_sessions,
        )
        eff_as_of = e_dates[-1] if e_dates else validated_as_of
    elif dates is not None and strategy_returns is not None and benchmark_returns is not None:
        if regime_labels is not None:
            reg_labels_use = tuple(regime_labels)
        else:
            reg_labels_use, eff_basis = _classify_regimes_for_dates(
                conn, dates, benchmark_returns, basis=basis
            )
        stab = rs.evaluate_vol_regime_stability(
            dates=dates,
            strategy_returns=strategy_returns,
            benchmark_returns=benchmark_returns,
            regime_labels=reg_labels_use,
            exposures=exposures,
            turnovers=turnovers,
            split=eff_split,
            dev_end_date=verify_core.FINAL_OOS_START,
            min_regime_covered_sessions=min_regime_covered_sessions,
        )
        eff_as_of = dates[-1] if dates else validated_as_of
    else:
        raise HTTPException(
            status_code=422,
            detail="必须提供 strategy_id、event_id 或 dates+strategy_returns+benchmark_returns",
        )

    return RegimeMatrixResponse(
        split=eff_split,
        basis=eff_basis,
        as_of=eff_as_of,
        stability=_format_stability_dict(stab) if stab.valid else None,
        cross_asset=cross_asset_payload,
    )


_MC_PREVIEW_SAMPLE_PATHS = 25
_MC_PREVIEW_MAX_POINTS = 25


def _scale_returns_mean_preserving(arr: np.ndarray, vol_scale: float) -> np.ndarray:
    """Apply mean-preserving volatility scaling (`mu + vol_scale * (r - mu)`) safely."""
    if abs(vol_scale - 1.0) <= 1e-9:
        return arr
    else:
        mu = float(np.mean(arr))
        return np.clip(mu + vol_scale * (arr - mu), -0.99, 5.0)


def _build_trailing_realized_curve(
    dates: Sequence[str],
    strat_rets: Sequence[float],
    bench_rets: Sequence[float] | None,
    *,
    horizon_sessions: int,
    fan_steps: tuple[int, ...],
) -> RealizedComparisonCurveModel | None:
    """Build trailing recent realized equity/DD trajectory (never the earliest 1993 slice)."""
    n_total = len(strat_rets)
    if n_total < 2 or len(dates) != n_total:
        return None
    else:
        pass
    win = min(int(horizon_sessions), n_total)
    start_idx = n_total - win
    tail_dates = list(dates[start_idx:])
    tail_rets = list(strat_rets[start_idx:])
    anchor_date = dates[start_idx - 1] if start_idx > 0 else tail_dates[0]

    eq_daily = [1.0]
    dd_daily = [0.0]
    cur_eq = 1.0
    peak_eq = 1.0
    for r in tail_rets:
        cur_eq = max(0.0, cur_eq * (1.0 + float(r)))
        if cur_eq > peak_eq:
            peak_eq = cur_eq
        else:
            pass
        dd_pct = max(0.0, (1.0 - cur_eq / peak_eq) * 100.0) if peak_eq > 0.0 else 100.0
        eq_daily.append(cur_eq)
        dd_daily.append(dd_pct)

    bench_daily: list[float] | None = None
    if bench_rets is not None and len(bench_rets) == n_total:
        b_eq = [1.0]
        cur_b = 1.0
        for rb in bench_rets[start_idx:]:
            cur_b = max(0.0, cur_b * (1.0 + float(rb)))
            b_eq.append(cur_b)
        bench_daily = b_eq
    else:
        pass

    sample_steps = [int(s) for s in fan_steps if s <= win]
    if not sample_steps or sample_steps[0] != 0:
        sample_steps.insert(0, 0)
    else:
        pass
    if sample_steps[-1] != win:
        sample_steps.append(win)
    else:
        pass

    step_dates = [anchor_date if s == 0 else tail_dates[s - 1] for s in sample_steps]
    step_eq = [round(float(eq_daily[s]), 4) for s in sample_steps]
    step_dd = [round(float(dd_daily[s]), 2) for s in sample_steps]
    step_bench = (
        [round(float(bench_daily[s]), 4) for s in sample_steps] if bench_daily is not None else None
    )
    term_ret_pct = round((eq_daily[-1] - 1.0) * 100.0, 2)
    max_dd_pct = round(max(dd_daily), 2)
    return RealizedComparisonCurveModel(
        start_date=tail_dates[0],
        end_date=tail_dates[-1],
        n_sessions=win,
        window_label=f"最近 {win} 交易日实盘轨迹（{tail_dates[0]} → {tail_dates[-1]}）",
        steps=sample_steps,
        dates=step_dates,
        equity=step_eq,
        drawdown_pct=step_dd,
        bench_equity=step_bench,
        terminal_return_pct=term_ret_pct,
        max_drawdown_pct=max_dd_pct,
    )


def _build_monte_carlo_preview(
    conn: sqlite3.Connection,
    *,
    strategy_id: int,
    method: PreviewMcMethod,
    horizon_sessions: int,
    n_paths: int,
    vol_scale: float,
    seed: int,
    is_agent: bool,
) -> MonteCarloPreviewResponse:
    """Execute deterministic `<1s` read-only interactive Monte Carlo preview with 25 real paths."""
    req_split: SimSplitMode = "dev_only" if is_agent else "full_unsealed"
    (
        row,
        spec,
        eff_split,
        dates,
        strat_rets,
        bench_rets,
        _,
        _,
        _,
        _,
        _,
        data_fp,
    ) = _extract_strategy_series(
        conn,
        strategy_id,
        requested_split=req_split,
        allow_auto_downgrade=True,
        as_of=None,
        purge_dev_embargo=True,
    )

    strat_raw = np.asarray(strat_rets, dtype=np.float64)
    bench_raw = np.asarray(bench_rets, dtype=np.float64) if bench_rets is not None else None
    n_obs = int(strat_raw.size)
    if n_obs < 20:
        raise HTTPException(
            status_code=422,
            detail=(
                f"策略 #{strategy_id} 可用有效收益样本不足（n={n_obs} < 20），无法运行蒙特卡洛预览"
            ),
        )
    else:
        pass
    if not bool(np.all(np.isfinite(strat_raw))) or bool(np.any(1.0 + strat_raw <= 0.0)):
        raise HTTPException(status_code=422, detail="策略收益序列含非有限值或净值归零异常")
    else:
        pass
    if bench_raw is not None and (
        not bool(np.all(np.isfinite(bench_raw))) or bool(np.any(1.0 + bench_raw <= 0.0))
    ):
        bench_raw = None
    else:
        pass

    spec_hash = str(row["spec_hash"])
    fan_step = 21 if horizon_sessions <= 504 else max(21, horizon_sessions // 24)
    fan_steps = mc._build_fan_steps(horizon_sessions, fan_step)
    n_fan = len(fan_steps)
    micro_batch = mc._MC_MICRO_BATCH
    chunk_size = 500
    ruin_threshold_pct = 50.0
    dd_thresholds_pct = mc.DEFAULT_DD_THRESHOLDS_PCT

    engine_id: mc.McEngineId
    scenario_id: str
    mean_block_length: int | None = None
    has_benchmark = bench_raw is not None

    if method == "block_bootstrap":
        engine_id = "stationary_block_bootstrap"
        scenario_id = f"preview_stationary_vol{vol_scale:g}x"
        strat_use = _scale_returns_mean_preserving(strat_raw, vol_scale)
        bench_use = (
            _scale_returns_mean_preserving(bench_raw, vol_scale) if bench_raw is not None else None
        )
        mean_block_length = mc.estimate_auto_block_length(strat_use)
        seed_cfg = {
            "preview": True,
            "method": method,
            "mean_block_length": mean_block_length,
            "horizon_sessions": horizon_sessions,
            "n_paths": n_paths,
            "vol_scale": round(vol_scale, 4),
            "user_seed": int(seed),
            "split": eff_split,
        }
        seed_int, seed_hex = mc.derive_mc_seed(spec_hash, data_fp, seed_cfg, engine_id)
        log1p_s = np.log1p(strat_use)
        log1p_b = np.log1p(bench_use) if bench_use is not None else None
        assumptions_note = (
            f"Politis-Romano 平稳分块自助抽样（自动块长 {mean_block_length}d，"
            f"波动缩放 {vol_scale:g}x，seed={seed}，纯只读实时预览）。"
        )

        def _eval_chunk(
            p_start: int, p_end: int, f_steps: tuple[int, ...]
        ) -> dict[str, np.ndarray]:
            cur_m = p_end - p_start
            idx_mat = np.empty((cur_m, horizon_sessions), dtype=np.int32)
            b_first = p_start // micro_batch
            b_last = (p_end - 1) // micro_batch
            out_pos = 0
            for b_id in range(b_first, b_last + 1):
                rng_b = np.random.Generator(np.random.PCG64(mc._path_seed_64(seed_int, b_id)))
                batch_idx = mc._sample_stationary_block_indices_batch(
                    rng_b, micro_batch, n_obs, horizon_sessions, mean_block_length or 21
                )
                g0 = b_id * micro_batch
                lo = max(p_start, g0) - g0
                hi = min(p_end, g0 + micro_batch) - g0
                take = hi - lo
                idx_mat[out_pos : out_pos + take, :] = batch_idx[lo:hi, :]
                out_pos += take
            return mc._evaluate_indexed_chunk_metrics(
                idx_mat,
                strat_use,
                bench_use,
                f_steps,
                log1p_strat_1d=log1p_s,
                log1p_bench_1d=log1p_b,
            )

    elif method == "regime_stress":
        engine_id = "regime_markov_stress"
        scenario: mc.VolStressScenario = (
            "crisis_2x_overweight" if vol_scale > 1.05 else "empirical_markov"
        )
        scenario_id = f"preview_{scenario}_vol{vol_scale:g}x"
        strat_use = _scale_returns_mean_preserving(strat_raw, vol_scale)
        bench_use = (
            _scale_returns_mean_preserving(bench_raw, vol_scale) if bench_raw is not None else None
        )
        mean_block_length = mc.DEFAULT_BLOCK_FALLBACK
        bench_for_reg = bench_rets if bench_rets is not None else strat_rets
        reg_labels, _ = _classify_regimes_for_dates(conn, dates, bench_for_reg)
        active_names, pools, pi_init, trans_eff, onset_state, note_extra = (
            mc._build_regime_markov_model(
                reg_labels,
                scenario=scenario,
                mean_block_length=mean_block_length,
            )
        )
        labeled_count = sum(int(p.size) for p in pools.values())
        if not active_names or onset_state is None or labeled_count < 20:
            fallback_labels = tuple("normal_vol" for _ in range(n_obs))
            active_names, pools, pi_init, trans_eff, onset_state, note_extra = (
                mc._build_regime_markov_model(
                    fallback_labels,
                    scenario="empirical_markov",
                    mean_block_length=mean_block_length,
                )
            )
        else:
            pass
        assert onset_state is not None
        seed_cfg = {
            "preview": True,
            "method": method,
            "scenario": scenario,
            "mean_block_length": mean_block_length,
            "horizon_sessions": horizon_sessions,
            "n_paths": n_paths,
            "vol_scale": round(vol_scale, 4),
            "user_seed": int(seed),
            "split": eff_split,
        }
        seed_int, seed_hex = mc.derive_mc_seed(spec_hash, data_fp, seed_cfg, engine_id)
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
        log1p_s = np.log1p(strat_use)
        log1p_b = np.log1p(bench_use) if bench_use is not None else None
        assumptions_note = (
            f"因果 4 状态波动率马尔可夫分块压力测试（{scenario}，波动缩放 {vol_scale:g}x，"
            f"seed={seed}）。{note_extra}"
        )

        def _eval_chunk(
            p_start: int, p_end: int, f_steps: tuple[int, ...]
        ) -> dict[str, np.ndarray]:
            cur_m = p_end - p_start
            idx_mat = np.empty((cur_m, horizon_sessions), dtype=np.int32)
            b_first = p_start // micro_batch
            b_last = (p_end - 1) // micro_batch
            out_pos = 0
            for b_id in range(b_first, b_last + 1):
                rng_b = np.random.Generator(np.random.PCG64(mc._path_seed_64(seed_int, b_id)))
                batch_idx = mc._sample_regime_markov_batch_indices(
                    rng_b,
                    batch_size=micro_batch,
                    horizon=horizon_sessions,
                    mean_block=mean_block_length or 21,
                    all_pools=all_pools,
                    pool_lens=pool_lens,
                    pool_offsets=pool_offsets,
                    pi_cdf=pi_cdf,
                    trans_cdf=trans_cdf,
                    scenario=scenario,
                    onset_state=onset_state,
                    onset_sessions=63,
                )
                g0 = b_id * micro_batch
                lo = max(p_start, g0) - g0
                hi = min(p_end, g0 + micro_batch) - g0
                take = hi - lo
                idx_mat[out_pos : out_pos + take, :] = batch_idx[lo:hi, :]
                out_pos += take
            return mc._evaluate_indexed_chunk_metrics(
                idx_mat,
                strat_use,
                bench_use,
                f_steps,
                log1p_strat_1d=log1p_s,
                log1p_bench_1d=log1p_b,
            )

    else:
        engine_id = "garch_fhs_stress"
        scenario_id = f"preview_garch_fhs_vol{vol_scale:g}x"
        fit_s = qm.fit_garch11_mle(strat_raw, dist="normal", variance_targeting=True)
        scale2 = vol_scale * vol_scale
        if (
            fit_s.valid
            and fit_s.mu is not None
            and fit_s.omega is not None
            and fit_s.alpha is not None
            and fit_s.beta is not None
            and fit_s.next_day_vol_ann_pct is not None
            and len(fit_s.standardized_residuals) >= 20
        ):
            mu_s = float(fit_s.mu)
            omega_s = float(fit_s.omega) * scale2
            alpha_s = float(fit_s.alpha)
            beta_s = float(fit_s.beta)
            s0_vol = float(fit_s.next_day_vol_ann_pct) / 100.0
            sigma0_sq_s = ((s0_vol * s0_vol) / mc.TRADING_DAYS_PER_YEAR) * scale2
            z_pool_s = np.asarray(fit_s.standardized_residuals, dtype=np.float64)
            garch_note = (
                f"GARCH(1,1) FHS（alpha={alpha_s:.4f}, beta={beta_s:.4f}, "
                f"vol_scale={vol_scale:g}x, seed={seed}）。"
            )
        else:
            mu_s = float(np.mean(strat_raw))
            var_s = max(float(np.var(strat_raw, ddof=1)), 1e-8)
            omega_s = var_s * scale2
            alpha_s = 0.0
            beta_s = 0.0
            sigma0_sq_s = omega_s
            z_pool_s = (strat_raw - mu_s) / math.sqrt(var_s)
            garch_note = (
                f"GARCH(1,1) 未收敛，自动回退至白化经验残差 FHS"
                f"（vol_scale={vol_scale:g}x, seed={seed}）。"
            )
        z_pool_s = z_pool_s - float(np.mean(z_pool_s))
        z_sd_s = float(np.std(z_pool_s))
        if z_sd_s > 1e-12:
            z_pool_s = z_pool_s / z_sd_s
        else:
            pass

        z_pool_b: np.ndarray | None = None
        mu_b = 0.0
        omega_b = 0.0
        alpha_b = 0.0
        beta_b = 0.0
        sigma0_sq_b = 0.0
        if bench_raw is not None:
            fit_b = qm.fit_garch11_mle(bench_raw, dist="normal", variance_targeting=True)
            if (
                fit_b.valid
                and fit_b.mu is not None
                and fit_b.omega is not None
                and fit_b.alpha is not None
                and fit_b.beta is not None
                and fit_b.next_day_vol_ann_pct is not None
                and len(fit_b.standardized_residuals) == int(z_pool_s.size)
            ):
                mu_b = float(fit_b.mu)
                omega_b = float(fit_b.omega) * scale2
                alpha_b = float(fit_b.alpha)
                beta_b = float(fit_b.beta)
                b0_vol = float(fit_b.next_day_vol_ann_pct) / 100.0
                sigma0_sq_b = ((b0_vol * b0_vol) / mc.TRADING_DAYS_PER_YEAR) * scale2
                zb = np.asarray(fit_b.standardized_residuals, dtype=np.float64)
                zb = zb - float(np.mean(zb))
                z_sd_b = float(np.std(zb))
                if z_sd_b > 1e-12:
                    zb = zb / z_sd_b
                else:
                    pass
                z_pool_b = zb
            else:
                pass
        else:
            pass

        has_benchmark = z_pool_b is not None
        pool_len = int(z_pool_s.size)
        seed_cfg = {
            "preview": True,
            "method": method,
            "vol_scale": round(vol_scale, 4),
            "horizon_sessions": horizon_sessions,
            "n_paths": n_paths,
            "user_seed": int(seed),
            "split": eff_split,
        }
        seed_int, seed_hex = mc.derive_mc_seed(spec_hash, data_fp, seed_cfg, engine_id)
        assumptions_note = garch_note

        def _eval_chunk(
            p_start: int, p_end: int, f_steps: tuple[int, ...]
        ) -> dict[str, np.ndarray]:
            cur_m = p_end - p_start
            out = mc._alloc_chunk_metrics(cur_m, len(f_steps), has_benchmark)
            stripe_size = 500 if not has_benchmark else 250
            max_daily_var = 1.0
            s0 = 0
            while s0 < cur_m:
                s1 = min(cur_m, s0 + stripe_size)
                sm = s1 - s0
                g_start = p_start + s0
                g_end = p_start + s1
                z_s_t = np.empty((horizon_sessions, sm), dtype=np.float64)
                z_b_t = (
                    np.empty((horizon_sessions, sm), dtype=np.float64) if has_benchmark else None
                )
                b_first = g_start // micro_batch
                b_last = (g_end - 1) // micro_batch
                col_pos = 0
                for b_id in range(b_first, b_last + 1):
                    rng_b = np.random.Generator(np.random.PCG64(mc._path_seed_64(seed_int, b_id)))
                    g0 = b_id * micro_batch
                    lo = max(g_start, g0) - g0
                    hi = min(g_end, g0 + micro_batch) - g0
                    take = hi - lo
                    picks = rng_b.integers(0, pool_len, size=(horizon_sessions, micro_batch))
                    sub_picks = picks[:, lo:hi]
                    z_s_t[:, col_pos : col_pos + take] = z_pool_s[sub_picks]
                    if z_b_t is not None and z_pool_b is not None:
                        z_b_t[:, col_pos : col_pos + take] = z_pool_b[sub_picks]
                    else:
                        pass
                    col_pos += take

                sig2_s = np.full(sm, min(sigma0_sq_s, max_daily_var), dtype=np.float64)
                sig_buf = np.empty(sm, dtype=np.float64)
                eps_buf = np.empty(sm, dtype=np.float64)
                for t in range(horizon_sessions):
                    row_s = z_s_t[t]
                    np.sqrt(sig2_s, out=sig_buf)
                    np.multiply(sig_buf, row_s, out=eps_buf)
                    np.add(eps_buf, mu_s, out=row_s)
                    np.maximum(row_s, -1.0, out=row_s)
                    np.minimum(row_s, 5.0, out=row_s)
                    sig2_s = np.minimum(
                        omega_s + alpha_s * (eps_buf * eps_buf) + beta_s * sig2_s,
                        max_daily_var,
                    )

                if z_b_t is not None:
                    sig2_b = np.full(sm, min(sigma0_sq_b, max_daily_var), dtype=np.float64)
                    for t in range(horizon_sessions):
                        row_b = z_b_t[t]
                        np.sqrt(sig2_b, out=sig_buf)
                        np.multiply(sig_buf, row_b, out=eps_buf)
                        np.add(eps_buf, mu_b, out=row_b)
                        np.maximum(row_b, -1.0, out=row_b)
                        np.minimum(row_b, 5.0, out=row_b)
                        sig2_b = np.minimum(
                            omega_b + alpha_b * (eps_buf * eps_buf) + beta_b * sig2_b,
                            max_daily_var,
                        )
                else:
                    pass

                r_s_c = np.ascontiguousarray(z_s_t.T)
                del z_s_t
                r_b_c = np.ascontiguousarray(z_b_t.T) if z_b_t is not None else None
                del z_b_t
                sub_m = mc._evaluate_chunk_metrics(r_s_c, r_b_c, f_steps)
                del r_s_c, r_b_c
                mc._copy_stripe_metrics(out, sub_m, s0, s1, has_benchmark)
                del sub_m
                s0 = s1
            return out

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
        chunk_m = _eval_chunk(start, end, fan_steps)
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

    eq_qs = np.quantile(eq_fan_all, [0.05, 0.25, 0.50, 0.75, 0.95], axis=0, method="linear")
    dd_qs = np.quantile(dd_fan_all, [0.50, 0.75, 0.95, 0.99], axis=0, method="linear")
    bench_p50 = (
        np.quantile(bench_fan_all, 0.50, axis=0, method="linear")
        if bench_fan_all is not None
        else None
    )

    eq_fan_pts = [
        mc.EquityFanPoint(
            step_session=step,
            p05=round(float(eq_qs[0, fi]), 4),
            p25=round(float(eq_qs[1, fi]), 4),
            p50=round(float(eq_qs[2, fi]), 4),
            p75=round(float(eq_qs[3, fi]), 4),
            p95=round(float(eq_qs[4, fi]), 4),
            bench_b_p50=round(float(bench_p50[fi]), 4) if bench_p50 is not None else None,
        )
        for fi, step in enumerate(fan_steps)
    ]
    dd_fan_pts = [
        mc.DrawdownFanPoint(
            step_session=step,
            p50=round(float(dd_qs[0, fi]), 2),
            p75=round(float(dd_qs[1, fi]), 2),
            p95=round(float(dd_qs[2, fi]), 2),
            p99=round(float(dd_qs[3, fi]), 2),
        )
        for fi, step in enumerate(fan_steps)
    ]

    sample_paths, sample_dd_paths, sample_path_steps, sample_path_tags = (
        mc._extract_stratified_sample_paths(
            eq_fan_all,
            dd_fan_all,
            fan_steps,
            term_all,
            mdd_all,
            tuw_all,
            max_paths=_MC_PREVIEW_SAMPLE_PATHS,
            max_points=_MC_PREVIEW_MAX_POINTS,
        )
    )
    cagr_emp = mc._compute_empirical_histogram(
        cagr_all, n_bins=mc.DEFAULT_EMPIRICAL_HIST_BINS, edge_digits=3
    )
    mdd_emp = mc._compute_empirical_histogram(
        mdd_all, n_bins=mc.DEFAULT_EMPIRICAL_HIST_BINS, lower_clip=0.0, edge_digits=2
    )
    tuw_emp = mc._compute_empirical_histogram(
        tuw_all, n_bins=mc.DEFAULT_EMPIRICAL_HIST_BINS, lower_clip=0.0, edge_digits=1
    )

    obs_cagr = mc._compute_observed_cagr_pct(strat_raw)
    obs_rank: float | None = (
        float(np.mean(cagr_all <= obs_cagr) * 100.0)
        if (obs_cagr is not None and math.isfinite(obs_cagr))
        else None
    )
    prob_dd = {str(int(thr)): float(np.mean(mdd_all >= float(thr))) for thr in dd_thresholds_pct}
    report_obj = mc.MonteCarloReport(
        mc_version=mc.MC_VERSION,
        engine=engine_id,
        scenario_id=scenario_id,
        spec_hash=spec_hash,
        data_fingerprint=data_fp,
        mc_seed=seed_hex,
        split=eff_split,
        n_obs_input=n_obs,
        n_paths=n_paths,
        horizon_sessions=horizon_sessions,
        mean_block_length=mean_block_length,
        assumptions_note=assumptions_note,
        terminal_return_pct=mc._summarize_quantiles(term_all),
        cagr_pct=mc._summarize_quantiles(cagr_all),
        active_cagr_pp=mc._summarize_quantiles(active_all) if active_all is not None else None,
        max_drawdown_pct=mc._summarize_quantiles(mdd_all),
        time_under_water_sessions=mc._summarize_quantiles(tuw_all),
        sharpe_ann=mc._summarize_quantiles(sharpe_all),
        ulcer_index_pct=mc._summarize_quantiles(ulcer_all),
        calmar_ratio=mc._summarize_quantiles(calmar_all),
        prob_loss=float(np.mean(term_all < 0.0)),
        prob_underperform_bench_b=(
            float(np.mean(active_all < 0.0)) if active_all is not None else None
        ),
        prob_dd_exceeds=prob_dd,
        prob_tuw_exceeds_1y=float(np.mean(tuw_all >= 252.0)),
        prob_tuw_exceeds_2y=float(np.mean(tuw_all >= 504.0)),
        ruin_threshold_pct=ruin_threshold_pct,
        prob_ruin_or_stopout=float(np.mean(mdd_all >= ruin_threshold_pct)),
        es_95_terminal_return_pct=mc._acerbi_tasche_lower_tail_mean(term_all, 0.05),
        es_95_max_drawdown_pct=mc._acerbi_tasche_upper_tail_mean(mdd_all, 0.05),
        observed_path_percentile_rank=obs_rank,
        equity_fan=tuple(eq_fan_pts),
        drawdown_fan=tuple(dd_fan_pts),
        valid=True,
        missing_reason=None,
        sample_paths=sample_paths,
        sample_dd_paths=sample_dd_paths,
        sample_path_steps=sample_path_steps,
        sample_path_tags=sample_path_tags,
        terminal_cagr_hist=cagr_emp,
        terminal_mdd_hist=mdd_emp,
        terminal_tuw_hist=tuw_emp,
    )
    report_dict = report_obj.to_dict()
    report_dict["hist_source"] = "empirical"
    report_dict["has_sample_paths"] = len(sample_paths) > 0

    realized_curve = _build_trailing_realized_curve(
        dates,
        strat_rets,
        bench_rets,
        horizon_sessions=horizon_sessions,
        fan_steps=fan_steps,
    )
    cagr_model = (
        SimulationHistogramModel(bin_edges=list(cagr_emp.bin_edges), counts=list(cagr_emp.counts))
        if cagr_emp is not None
        else None
    )
    mdd_model = (
        SimulationHistogramModel(bin_edges=list(mdd_emp.bin_edges), counts=list(mdd_emp.counts))
        if mdd_emp is not None
        else None
    )
    tuw_model = (
        SimulationHistogramModel(bin_edges=list(tuw_emp.bin_edges), counts=list(tuw_emp.counts))
        if tuw_emp is not None
        else None
    )
    return MonteCarloPreviewResponse(
        strategy_id=int(row["id"]),
        strategy_key=str(row["key"]),
        strategy_name=spec.name or str(row["key"]),
        method=method,
        split=eff_split,
        horizon_sessions=horizon_sessions,
        n_paths=n_paths,
        vol_scale=vol_scale,
        seed=seed,
        mc_seed=seed_hex,
        n_obs_input=n_obs,
        mean_block_length=mean_block_length,
        assumptions_note=assumptions_note,
        hist_source="empirical",
        has_sample_paths=len(sample_paths) > 0,
        equity_fan=[pt.to_dict() for pt in eq_fan_pts],
        drawdown_fan=[pt.to_dict() for pt in dd_fan_pts],
        sample_paths=[list(p) for p in sample_paths],
        sample_dd_paths=[list(p) for p in sample_dd_paths],
        sample_path_steps=list(sample_path_steps),
        sample_path_tags=list(sample_path_tags),
        terminal_cagr_hist=cagr_model,
        terminal_mdd_hist=mdd_model,
        terminal_tuw_hist=tuw_model,
        realized_curve=realized_curve,
        report=report_dict,
    )


@router.get(
    "/api/math/monte-carlo/preview",
    operation_id="previewMonteCarlo",
    response_model=MonteCarloPreviewResponse,
)
def preview_monte_carlo_endpoint(
    request: Request,
    conn: ReadConn,
    strategy_id: Annotated[int, Query(ge=1)],
    method: Annotated[PreviewMcMethod, Query()] = "block_bootstrap",
    horizon_sessions: Annotated[int, Query(ge=63, le=1260)] = 252,
    n_paths: Annotated[int, Query(ge=200, le=2000)] = 1000,
    vol_scale: Annotated[float, Query(ge=0.5, le=2.5)] = 1.0,
    seed: Annotated[int, Query(ge=1, le=999999)] = 42,
) -> Response:
    """Stateless read-only `<1s` interactive Monte Carlo preview (25 real paths, zero DB writes)."""
    is_agent = _is_agent_token_request(request)
    st_row = store.get_strategy(conn, strategy_id)
    if st_row is None:
        raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
    else:
        pass
    wm_str = f"{st_row['status']}:{st_row['updated_at']}:{st_row['spec_hash']}"
    cache_key = (
        f"math:mc_preview:v1:sid={strategy_id}:m={method}:h={horizon_sessions}:"
        f"n={n_paths}:vs={vol_scale:.3f}:seed={seed}:agent={int(is_agent)}:wm={wm_str}"
    )
    return memo.cached_response(
        request,
        conn,
        cache_key,
        lambda: _build_monte_carlo_preview(
            conn,
            strategy_id=strategy_id,
            method=method,
            horizon_sessions=horizon_sessions,
            n_paths=n_paths,
            vol_scale=vol_scale,
            seed=seed,
            is_agent=is_agent,
        ),
    )


@router.get(
    "/api/math/regime-matrix",
    operation_id="getMathRegimeMatrix",
    response_model=RegimeMatrixResponse,
)
def get_math_regime_matrix_endpoint(
    request: Request,
    conn: ReadConn,
    strategy_id: Annotated[int | None, Query()] = None,
    event_id: Annotated[int | None, Query()] = None,
    basis: Annotated[rs.RegimeBasis, Query()] = "vix_hybrid",
    include_cross_asset: Annotated[bool, Query()] = True,
    as_of: Annotated[str | None, Query()] = None,
) -> Response:
    """Read-only GET convenience endpoint powering `VolRegimeHeatmapCard.tsx`."""
    if strategy_id is None and event_id is None:
        raise HTTPException(status_code=422, detail="必须提供 strategy_id 或 event_id 之一")
    else:
        pass
    validated_as_of = _parse_as_of_422(as_of)
    is_agent = _is_agent_token_request(request)
    cache_key = (
        f"math:regime_matrix:v1:sid={strategy_id}:eid={event_id}:basis={basis}:"
        f"ca={int(include_cross_asset)}:as_of={validated_as_of or ''}:agent={int(is_agent)}"
    )
    try:
        # For promoted strategies / published events, GET displays unsealed history to UI/human;
        # for non-promoted specs OR `TB_AGENT_TOKEN` callers, enforce physical Dev truncation.
        return memo.cached_response(
            request,
            conn,
            cache_key,
            lambda: compute_regime_matrix_response(
                conn,
                strategy_id=strategy_id,
                event_id=event_id,
                basis=basis,
                requested_split="dev_only" if is_agent else "full_unsealed",
                allow_auto_downgrade=True,
                include_cross_asset=include_cross_asset,
                as_of=validated_as_of,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/api/math/regime-matrix", operation_id="computeMathRegimeMatrix")
def compute_math_regime_matrix_endpoint(
    body: MathRegimeMatrixRequest,
    conn: ReadConn,
    request: Request = None,  # type: ignore[assignment]
) -> RegimeMatrixResponse:
    """Stateless read-only volatility-regime & cross-asset stability matrix calculator."""
    if request is not None and body.split == "full_unsealed" and _is_agent_token_request(request):
        raise HTTPException(
            status_code=403,
            detail="禁止 agent / TB_AGENT_TOKEN 访问 split=full_unsealed（OOS 零偷看铁律）",
        )
    else:
        pass
    try:
        return compute_regime_matrix_response(
            conn,
            strategy_id=body.strategy_id,
            event_id=body.event_id,
            dates=body.dates,
            strategy_returns=body.strategy_returns,
            benchmark_returns=body.benchmark_returns,
            regime_labels=body.regime_labels,
            exposures=body.exposures,
            turnovers=body.turnovers,
            basis=body.basis,
            requested_split=body.split,
            allow_auto_downgrade=False,
            include_cross_asset=body.include_cross_asset,
            cross_asset_symbols=body.cross_asset_symbols,
            as_of=body.as_of,
            min_regime_covered_sessions=body.min_regime_covered_sessions,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/api/simulations",
    operation_id="runSimulation",
    dependencies=[Depends(require_write_token)],
)
def run_simulation_endpoint(
    body: SimulationRunRequest,
    conn: Conn,
    now: Now,
    request: Request,
) -> SimulationRunItem:
    """Execute deterministic non-Gaussian Monte Carlo simulation (optional persistent save)."""
    clock_overridden = get_now in request.app.dependency_overrides
    explicit_actor = body.actor if "actor" in body.model_fields_set else None
    eff_actor = resolve_request_actor(request, explicit_actor=explicit_actor)
    eff_body = body.model_copy(update={"actor": eff_actor}) if eff_actor != body.actor else body
    try:
        return execute_simulation(
            conn,
            eff_body,
            now,
            clock_overridden=clock_overridden,
            request=request,
            explicit_actor=explicit_actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _sim_row_is_full_unsealed(row: sqlite3.Row | Mapping[str, Any]) -> bool:
    raw_split = row.get("split") if isinstance(row, Mapping) else row["split"]
    return str(raw_split or "").strip() == "full_unsealed"


@router.get(
    "/api/simulations",
    operation_id="listSimulations",
    response_model=SimulationsListResponse,
)
def list_simulations_endpoint(
    conn: ReadConn,
    strategy_id: Annotated[int | None, Query()] = None,
    event_id: Annotated[int | None, Query()] = None,
    spec_hash: Annotated[str | None, Query()] = None,
    engine: Annotated[SimEngineApi | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """List persisted Monte Carlo simulation snapshots (newest first, memo-cached)."""
    is_agent = _is_agent_token_request(request)
    cache_key = (
        f"simulations:list:sid={strategy_id}:eid={event_id}:sh={spec_hash or ''}:"
        f"eng={engine or ''}:lim={limit}:agent={1 if is_agent else 0}"
    )

    def _build() -> SimulationsListResponse:
        if engine in ("joint_param", "timing_jitter"):
            rows = store.list_simulation_runs(
                conn,
                strategy_id=strategy_id,
                event_id=event_id,
                spec_hash=spec_hash,
                engine="timing_jitter",
                limit=min(500, max(limit * 5, 100)),
            )
            if is_agent:
                rows = [r for r in rows if not _sim_row_is_full_unsealed(r)]
            else:
                pass
            items = [_simulation_row_to_item(r) for r in rows]
            filtered = [it for it in items if it.engine == engine][:limit]
            return SimulationsListResponse(items=filtered)
        else:
            fetch_limit = min(500, max(limit * 5, 100)) if is_agent else limit
            rows = store.list_simulation_runs(
                conn,
                strategy_id=strategy_id,
                event_id=event_id,
                spec_hash=spec_hash,
                engine=engine,
                limit=fetch_limit,
            )
            if is_agent:
                rows = [r for r in rows if not _sim_row_is_full_unsealed(r)][:limit]
            else:
                pass
            return SimulationsListResponse(items=[_simulation_row_to_item(r) for r in rows])

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.get(
    "/api/simulations/compare",
    operation_id="compareSimulations",
    response_model=SimulationCompareResponse,
)
def compare_simulations_endpoint(
    conn: ReadConn,
    a: Annotated[int, Query(ge=1)],
    b: Annotated[int, Query(ge=1)],
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """Compare two persisted simulation runs (`deltas_b_minus_a`, memo-cached)."""
    is_agent = _is_agent_token_request(request)
    cache_key = f"simulations:compare:a={a}:b={b}:agent={1 if is_agent else 0}"

    def _build() -> SimulationCompareResponse:
        row_a = store.get_simulation_run(conn, a)
        if row_a is None:
            raise HTTPException(status_code=404, detail=f"模拟快照 #{a} 不存在")
        elif is_agent and _sim_row_is_full_unsealed(row_a):
            raise HTTPException(
                status_code=403,
                detail="禁止 agent / TB_AGENT_TOKEN 读取 full_unsealed OOS 模拟快照",
            )
        else:
            pass
        row_b = store.get_simulation_run(conn, b)
        if row_b is None:
            raise HTTPException(status_code=404, detail=f"模拟快照 #{b} 不存在")
        elif is_agent and _sim_row_is_full_unsealed(row_b):
            raise HTTPException(
                status_code=403,
                detail="禁止 agent / TB_AGENT_TOKEN 读取 full_unsealed OOS 模拟快照",
            )
        else:
            pass
        item_a = _simulation_row_to_item(row_a)
        item_b = _simulation_row_to_item(row_b)
        ra = item_a.report
        rb = item_b.report
        deltas = {
            "cagr_p50_pp": _compare_metric(ra, rb, "cagr_pct", "p50"),
            "active_cagr_p50_pp": _compare_metric(ra, rb, "active_cagr_pp", "p50"),
            "max_drawdown_p50_pp": _compare_metric(ra, rb, "max_drawdown_pct", "p50"),
            "max_drawdown_p95_pp": _compare_metric(ra, rb, "max_drawdown_pct", "p95"),
            "es_95_max_drawdown_pp": _compare_metric(ra, rb, "es_95_max_drawdown_pct"),
            "tuw_p95_sessions": _compare_metric(ra, rb, "time_under_water_sessions", "p95"),
            "sharpe_p50": _compare_metric(ra, rb, "sharpe_ann", "p50"),
            "prob_loss": _compare_metric(ra, rb, "prob_loss"),
            "prob_underperform_bench_b": _compare_metric(ra, rb, "prob_underperform_bench_b"),
            "prob_ruin_or_stopout": _compare_metric(ra, rb, "prob_ruin_or_stopout"),
        }
        return SimulationCompareResponse(run_a=item_a, run_b=item_b, deltas_b_minus_a=deltas)

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.get(
    "/api/simulations/{run_id}",
    operation_id="getSimulation",
    response_model=SimulationRunItem,
)
def get_simulation_endpoint(
    run_id: int,
    conn: ReadConn,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """Fetch a single persisted Monte Carlo simulation snapshot by ID (memo-cached)."""
    is_agent = _is_agent_token_request(request)
    cache_key = f"simulations:get:{run_id}:agent={1 if is_agent else 0}"

    def _build() -> SimulationRunItem:
        row = store.get_simulation_run(conn, run_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"模拟快照 #{run_id} 不存在")
        elif is_agent and _sim_row_is_full_unsealed(row):
            raise HTTPException(
                status_code=403,
                detail="禁止 agent / TB_AGENT_TOKEN 读取 full_unsealed OOS 模拟快照",
            )
        else:
            return _simulation_row_to_item(row)

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)
