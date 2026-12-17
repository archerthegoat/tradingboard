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
from app.deps import Conn, Now, ReadConn, get_now, require_write_token, resolve_request_actor
from app.domain import events as ev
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
    terminal_cagr_hist: SimulationHistogramModel | None = None
    terminal_mdd_hist: SimulationHistogramModel | None = None
    terminal_tuw_hist: SimulationHistogramModel | None = None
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
    loaded_out: dict[str, tuple[list[str], list[float], tr.ReturnBasis]] | None = None,
) -> tuple[list[str], list[str], np.ndarray, ReturnBasisSummary]:
    """Align `(T, N)` return matrix over common dates strictly `<= as_of`."""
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

    mat = np.empty((len(ordered), len(kept_syms)), dtype=np.float64)
    for col_idx, sym in enumerate(kept_syms):
        dmap = per_sym_map[sym]
        for row_idx, d_str in enumerate(ordered):
            mat[row_idx, col_idx] = dmap[d_str]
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


def _attach_report_histograms(
    report_dict: dict[str, Any],
    n_paths: int,
) -> tuple[SimulationHistogramModel | None, SimulationHistogramModel | None]:
    """Ensure `terminal_cagr_hist`, `terminal_mdd_hist`, and `terminal_tuw_hist` exist."""
    raw_cagr_hist = report_dict.get("terminal_cagr_hist")
    if isinstance(raw_cagr_hist, Mapping) and "bin_edges" in raw_cagr_hist:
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

    raw_mdd_hist = report_dict.get("terminal_mdd_hist")
    if isinstance(raw_mdd_hist, Mapping) and "bin_edges" in raw_mdd_hist:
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

    raw_tuw_hist = report_dict.get("terminal_tuw_hist")
    if isinstance(raw_tuw_hist, Mapping) and "bin_edges" in raw_tuw_hist:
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

    report_dict["terminal_cagr_hist"] = cagr_hist_dict
    report_dict["terminal_mdd_hist"] = mdd_hist_dict
    if tuw_hist_dict is not None or "terminal_tuw_hist" in report_dict:
        report_dict["terminal_tuw_hist"] = tuw_hist_dict
    else:
        pass
    cagr_model = SimulationHistogramModel(**cagr_hist_dict) if cagr_hist_dict is not None else None
    mdd_model = SimulationHistogramModel(**mdd_hist_dict) if mdd_hist_dict is not None else None
    return cagr_model, mdd_model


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
    cagr_hist, mdd_hist = _attach_report_histograms(report_dict, n_paths_val)
    raw_tuw_hist = report_dict.get("terminal_tuw_hist")
    tuw_hist = (
        SimulationHistogramModel(**raw_tuw_hist) if isinstance(raw_tuw_hist, Mapping) else None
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
) -> SimulationRunItem:
    """Shared Monte Carlo runner + optional persistent saver for HTTP and CLI."""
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
        ) = _execute_joint_param_simulation(conn, req, validated_as_of=validated_as_of)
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
            )
            event_id = int(e_row["id"])
            spec_hash = e_hash
            dates = e_dates
            strat_rets = e_rets
            bench_rets = eb_rets
            data_fp = e_fp
        else:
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

    cagr_hist, mdd_hist = _attach_report_histograms(report_dict, n_paths_val)
    raw_tuw_hist = report_dict.get("terminal_tuw_hist")
    tuw_hist = (
        SimulationHistogramModel(**raw_tuw_hist) if isinstance(raw_tuw_hist, Mapping) else None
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
    """Resolve 1-D returns from inline list, Dev strategy backtest, or symbol bars."""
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
        if not s_rets:
            raise HTTPException(status_code=404, detail=f"未找到 {symbol.upper()} 有效日线")
        else:
            pass
        dates = d_list
        rets = s_rets
        as_of_eff = d_list[-1]
        ret_basis = basis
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
        pts = [
            (d, v)
            for d, v in store.get_series(conn, body.series_key.strip())
            if validated_as_of is None or d <= validated_as_of
        ]
        if not pts:
            raise HTTPException(
                status_code=404, detail=f"未找到序列 {body.series_key.strip()} 的观测值"
            )
        else:
            pass
        as_of_eff = pts[-1][0]
        vals = [float(v) for _, v in pts]
    elif body.symbol is not None and body.symbol.strip():
        sym = body.symbol.strip().upper()
        if body.use_returns:
            dates, rets, _ = _load_symbol_returns(conn, sym, as_of=validated_as_of)
            if not rets:
                raise HTTPException(status_code=404, detail=f"未找到 {sym} 有效日线")
            else:
                pass
            as_of_eff = dates[-1]
            vals = rets
        else:
            bars = [
                b
                for b in store.get_bars(conn, sym)
                if validated_as_of is None or b.date <= validated_as_of
            ]
            if not bars:
                raise HTTPException(status_code=404, detail=f"未找到 {sym} 有效日线")
            else:
                pass
            as_of_eff = bars[-1].date
            vals = [float(b.close) for b in bars]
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
    cache_key = (
        f"math:regime_matrix:v1:sid={strategy_id}:eid={event_id}:basis={basis}:"
        f"ca={int(include_cross_asset)}:as_of={validated_as_of or ''}"
    )
    try:
        # For promoted strategies / published events, GET displays unsealed history; for all
        # non-promoted specs, `allow_auto_downgrade=True` enforces physical Dev truncation.
        return memo.cached_response(
            request,
            conn,
            cache_key,
            lambda: compute_regime_matrix_response(
                conn,
                strategy_id=strategy_id,
                event_id=event_id,
                basis=basis,
                requested_split="full_unsealed",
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
) -> RegimeMatrixResponse:
    """Stateless read-only volatility-regime & cross-asset stability matrix calculator."""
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
    eff_actor = resolve_request_actor(request, explicit_actor=body.actor)
    eff_body = body.model_copy(update={"actor": eff_actor}) if eff_actor != body.actor else body
    try:
        return execute_simulation(conn, eff_body, now, clock_overridden=clock_overridden)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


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
    cache_key = (
        f"simulations:list:sid={strategy_id}:eid={event_id}:sh={spec_hash or ''}:"
        f"eng={engine or ''}:lim={limit}"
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
            items = [_simulation_row_to_item(r) for r in rows]
            filtered = [it for it in items if it.engine == engine][:limit]
            return SimulationsListResponse(items=filtered)
        else:
            rows = store.list_simulation_runs(
                conn,
                strategy_id=strategy_id,
                event_id=event_id,
                spec_hash=spec_hash,
                engine=engine,
                limit=limit,
            )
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
    cache_key = f"simulations:compare:a={a}:b={b}"

    def _build() -> SimulationCompareResponse:
        row_a = store.get_simulation_run(conn, a)
        if row_a is None:
            raise HTTPException(status_code=404, detail=f"模拟快照 #{a} 不存在")
        else:
            pass
        row_b = store.get_simulation_run(conn, b)
        if row_b is None:
            raise HTTPException(status_code=404, detail=f"模拟快照 #{b} 不存在")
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
    cache_key = f"simulations:get:{run_id}"

    def _build() -> SimulationRunItem:
        row = store.get_simulation_run(conn, run_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"模拟快照 #{run_id} 不存在")
        else:
            return _simulation_row_to_item(row)

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)
