"""Volatility, credit/liquidity, CBOE IV term structure, and core ETF flow proxy screen."""

import math
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.data import cboe, squeezemetrics, store
from app.deps import ReadConn
from app.domain import market, spx_path, volatility
from app.domain.market import ChangeMode, Series
from app.screens import memo
from app.screens import options as options_screen
from app.screens.market import (
    GEX_AVAILABLE_NOTE,
    GEX_BASIS,
    GEX_SOURCE,
    RV20_WINDOW,
    CollateralStateModel,
    CrossAssetMatrixModel,
    GexRegime,
    VolTermHysteresisModel,
    build_collateral_state_model,
    build_cross_asset_matrix,
    build_vol_term_hysteresis_model,
    compute_spx_gex_stats,
    rolling_rv20_series,
)
from app.screens.memo import remember
from app.screens.plumbing import PlumbingPanelModel, load_plumbing_panel
from app.screens.sectors import _lag_sessions
from app.universe import (
    CORE_INDEX_FLOW_ETFS,
    FLOW_PROXY_DISCLAIMER,
    FLOW_PROXY_KIND,
    FLOW_PROXY_LABEL,
    TRACKED,
)

router = APIRouter()

HISTORY_POINTS = 252
ANCHOR_BAR_LIMIT = HISTORY_POINTS + RV20_WINDOW + 30
FLOW_LOOKBACK_SESSIONS = 20
FLOW_RECENT_DAYS_WINDOW = 5
LABELS = {sym: label for sym, label, _ in TRACKED}
Unit = Literal["", "%", "pp"]
Cadence = Literal["daily", "weekly"]

CORE_ANCHOR_SPEC: tuple[tuple[str, str, str], ...] = (
    ("SPY", "标普500", "us_broad"),
    ("QQQ", "纳指100", "us_broad"),
    ("IWM", "罗素2000", "us_broad"),
    ("EEM", "新兴市场", "international"),
    ("TLT", "20年+美债", "rates"),
    ("IEF", "7-10年美债", "rates"),
    ("HYG", "高收益债", "credit"),
    ("GLD", "黄金", "precious_metals"),
    ("USO", "原油", "commodities_fx"),
    ("DBC", "大宗商品", "commodities_fx"),
    ("UUP", "美元指数ETF", "commodities_fx"),
)

GEX_UNAVAILABLE_NOTE = "暂不基于公开 OI 静态方向假设估算 GEX，仅预留经成交方向标定的真 GEX 扩展槽"
WEEKLY_IMPLIED_MOVE_BASIS: Literal["risk_neutral_implied_dispersion_not_sr_wall"] = (
    "risk_neutral_implied_dispersion_not_sr_wall"
)
EXPECTED_RANGE_DISCLAIMER = "统计学波动标尺，非支撑阻力墙或方向预测；QQQ 沿用 SPX 净 Gamma 体制代理"
EXPECTED_RANGE_SPECS: tuple[tuple[str, str, str, str | None, bool], ...] = (
    ("SPX", "标普500指数", "VIX", None, True),
    ("SPY", "标普500 ETF", "VIX", None, True),
    ("QQQ", "纳指100 ETF", "VXN", squeezemetrics.GEX_KEY, False),
)


class IvPointModel(BaseModel):
    key: str
    label: str
    source: str
    as_of: str | None
    value: float | None
    change_1d: float | None
    change_1w: float | None
    change_1m: float | None
    pct_1y: float | None
    pct_5y: float | None
    obs_count: int


class TermRatioModel(BaseModel):
    key: str
    label: str
    as_of: str | None
    ratio: float | None
    spread: float | None
    inverted: bool | None
    pct_1y: float | None
    pct_5y: float | None
    obs_count: int


class HistoryPoint(BaseModel):
    date: str
    value: float


class CurveHistorySeries(BaseModel):
    key: str
    label: str
    source: str
    points: list[HistoryPoint]


class IvCurve(BaseModel):
    regime: volatility.CurveRegime
    regime_note: str
    points: list[IvPointModel]
    ratios: list[TermRatioModel]
    history: list[CurveHistorySeries]


class GexSlot(BaseModel):
    available: bool = False
    value: float | None = None
    as_of: str | None = None
    note: str = GEX_UNAVAILABLE_NOTE
    regime: GexRegime = "unavailable"
    change_1d: float | None = None
    pct_1y: float | None = None
    pct_5y: float | None = None
    obs_count: int = 0
    basis: str = GEX_BASIS
    source: str = GEX_SOURCE
    dix_pct: float | None = None
    dix_pct_1y: float | None = None
    history: list[HistoryPoint] = Field(default_factory=list)


class WeeklyImpliedMoveModel(BaseModel):
    spx_1w_pct: float | None = None
    ndx_1w_pct: float | None = None
    basis: Literal["risk_neutral_implied_dispersion_not_sr_wall"] = WEEKLY_IMPLIED_MOVE_BASIS


class RangeBandModel(BaseModel):
    low: float
    high: float
    width_pct: float


class StructureAnchorsModel(BaseModel):
    ema20: float | None = None
    ma50: float | None = None
    ma200: float | None = None
    atr14_pct: float | None = None


class ExpectedRangeHorizonModel(BaseModel):
    horizon_days: int
    label: str
    raw_sigma_pct: float
    raw_1sigma: RangeBandModel
    calibrated: bool
    regime_obs_count: int
    z_p68: float | None = None
    z_p80: float | None = None
    z_p90: float | None = None
    q16_z: float | None = None
    q84_z: float | None = None
    hist_in_1sigma_pct: float | None = None
    hist_in_1_5sigma_pct: float | None = None
    gex_band_68: RangeBandModel | None = None
    gex_tail_90: RangeBandModel | None = None
    calibration_note: str | None = None
    event_1d_iv_key: str | None = None
    event_1d_sigma_pct: float | None = None


class Prior1dCheckModel(BaseModel):
    prior_as_of: str
    band_source: volatility.RangeBandSource
    band_low: float
    band_high: float
    actual_close: float
    actual_high: float | None = None
    actual_low: float | None = None
    realized_return_pct: float
    realized_z: float | None = None
    status: volatility.PriorCheckStatus
    intraday_breach: volatility.IntradayBreach


class SymbolExpectedRangeModel(BaseModel):
    symbol: str
    label: str
    as_of: str
    close: float
    iv_key: str
    iv_value: float
    iv_as_of: str
    gex_proxy: str | None = None
    gex_value_bn: float | None = None
    gex_as_of: str | None = None
    gex_regime: GexRegime
    basis: str
    anchors: StructureAnchorsModel
    horizons: list[ExpectedRangeHorizonModel]
    prior_1d_check: Prior1dCheckModel | None = None


class ExpectedRangesPanelModel(BaseModel):
    basis: str = volatility.EXPECTED_RANGE_BASIS
    min_regime_obs: int = volatility.EXPECTED_RANGE_MIN_REGIME_OBS
    disclaimer: str = EXPECTED_RANGE_DISCLAIMER
    symbols: list[SymbolExpectedRangeModel] = Field(default_factory=list)


class CreditLiquidityCard(BaseModel):
    key: str
    label: str
    unit: Unit
    source: str
    cadence: Cadence
    change_mode: ChangeMode
    as_of: str | None
    lag_sessions: int = 0
    value: float | None
    change_1d: float | None
    change_1w: float | None
    change_1m: float | None
    pct_1y: float | None


class EtfFlowProxyRow(BaseModel):
    symbol: str
    label: str
    flow_kind: volatility.FlowKind
    as_of: str | None
    large_in: float | None
    large_out: float | None
    large_net: float | None
    large_net_5d: float | None
    total_net: float | None
    large_share_pct: float | None
    sessions: int


class EtfFlowProxyPanel(BaseModel):
    flow_kind: volatility.FlowKind = FLOW_PROXY_KIND
    label: str = FLOW_PROXY_LABEL
    disclaimer: str = FLOW_PROXY_DISCLAIMER
    connected: bool
    rows: list[EtfFlowProxyRow]


class VrpPointModel(BaseModel):
    date: str
    vix: float
    rv20: float
    vrp: float


class CoreAnchorRvPointModel(BaseModel):
    date: str
    rv20_pct: float


class CoreAnchorModel(BaseModel):
    symbol: str
    label: str
    asset_class: str
    as_of: str | None = None
    price: float | None = None
    ret_1m_pct: float | None = None
    ret_6m_pct: float | None = None
    max_dd_1y_pct: float | None = None
    rv20_pct: float | None = None
    rv20_series: list[CoreAnchorRvPointModel] = Field(default_factory=list)


class SpxPriceBandModel(BaseModel):
    low: float
    high: float


class SpxBranchProbsModel(BaseModel):
    bear: float
    range: float
    bull: float
    sample_count: int
    dirichlet_prior: float


class SpxRegimeStateModel(BaseModel):
    above_ema20: bool | None = None
    above_ma50: bool | None = None


class SpxForecastDayModel(BaseModel):
    step: int
    date: str
    session_type: spx_path.SessionType
    events: list[str] = Field(default_factory=list)
    variance_mult: float
    mult_source: str
    cum_sigma_pct: float
    median: float
    band_68: SpxPriceBandModel
    band_90: SpxPriceBandModel


class SpxBucketScoreModel(BaseModel):
    n_origins: int
    brier_score: float | None = None
    brier_skill_vs_uniform: float | None = None
    cov_68_pct: float | None = None
    cov_90_pct: float | None = None


class SpxPathScorecardModel(BaseModel):
    n_origins: int
    brier_score: float | None = None
    brier_uniform: float
    brier_skill_vs_uniform: float | None = None
    cov_68_pct: float | None = None
    cov_90_pct: float | None = None
    by_vol_term: dict[str, SpxBucketScoreModel] = Field(default_factory=dict)
    by_gex_regime: dict[str, SpxBucketScoreModel] = Field(default_factory=dict)


class SpxHistoryBarModel(BaseModel):
    date: str
    o: float
    h: float
    l: float  # noqa: E741
    c: float
    ema20: float | None = None


class SpxAnchorsModel(BaseModel):
    daily_ema20: float | None = None
    daily_ma50: float | None = None
    daily_ma200: float | None = None
    swing_high_20d: float | None = None
    swing_low_20d: float | None = None


class SpxScenarioPathsModel(BaseModel):
    bear: list[float] = Field(default_factory=list)
    range: list[float] = Field(default_factory=list)
    bull: list[float] = Field(default_factory=list)


class SpxMilestoneBranchProbsModel(BaseModel):
    bear: float
    range: float
    bull: float


class SpxMilestoneModel(BaseModel):
    key: str
    label: str
    level: float
    side: spx_path.MilestoneSide
    p_by_branch: SpxMilestoneBranchProbsModel


class SpxWeeklyPriorsResponse(BaseModel):
    schema_version: Literal["tb.spx_weekly_priors/1"] = "tb.spx_weekly_priors/1"
    model_version: str = spx_path.SPX_PATH_MODEL_VERSION
    as_of: str | None = None
    spot: float | None = None
    horizon_days: int
    scorecard_days: int
    contains_personal_positions: Literal[False] = False
    is_sr_wall: Literal[False] = False
    vol_term_state: spx_path.VolTermState
    iv_source: str
    iv_annual_pct: float | None = None
    rv_annual_pct: float | None = None
    vrp_shrinkage_factor: float
    base_sigma_daily_pct: float | None = None
    gex_regime: spx_path.GexRegimeKey
    regime_state: SpxRegimeStateModel
    branch_probs: SpxBranchProbsModel
    days: list[SpxForecastDayModel] = Field(default_factory=list)
    fhs_sample_count: int = 0
    fhs_fallback_normal: bool = True
    scorecard: SpxPathScorecardModel
    warnings: list[str] = Field(default_factory=list)
    history: list[SpxHistoryBarModel] = Field(default_factory=list)
    anchors: SpxAnchorsModel = Field(default_factory=SpxAnchorsModel)
    scenario_paths: SpxScenarioPathsModel | None = None
    milestones: list[SpxMilestoneModel] = Field(default_factory=list)
    scenario_method: Literal["fhs_conditional_median"] = "fhs_conditional_median"


class SpxPathCompactSummaryModel(BaseModel):
    model_version: str = spx_path.SPX_PATH_MODEL_VERSION
    as_of: str | None = None
    spot: float | None = None
    horizon_days: int
    vol_term_state: spx_path.VolTermState
    branch_probs: SpxBranchProbsModel
    day_end_band_68: SpxPriceBandModel | None = None
    day_end_band_90: SpxPriceBandModel | None = None
    brier_score: float | None = None
    cov_68_pct: float | None = None
    cov_90_pct: float | None = None
    event_count: int = 0
    is_sr_wall: Literal[False] = False


class VolatilityScreen(BaseModel):
    as_of: str | None
    volatility_version: str
    iv_curve: IvCurve
    gex: GexSlot
    credit_liquidity: list[CreditLiquidityCard]
    funding_credit_leverage: PlumbingPanelModel
    etf_flow_proxy: EtfFlowProxyPanel
    vrp_series: list[VrpPointModel] = Field(default_factory=list)
    implied_daily_move_pct: float | None = None
    vvix: IvPointModel | None = None
    vix1d: IvPointModel | None = None
    vix1d_vix_ratio: TermRatioModel | None = None
    weekly_implied_move_pct: WeeklyImpliedMoveModel | None = None
    core_anchors: list[CoreAnchorModel] = Field(default_factory=list)
    rotation_verdict: str | None = None
    vol_term_hysteresis: VolTermHysteresisModel | None = None
    collateral_state: CollateralStateModel | None = None
    expected_ranges: ExpectedRangesPanelModel | None = None
    options_structure: options_screen.OptionsStructurePanelModel | None = None
    cross_asset_matrix: CrossAssetMatrixModel | None = None
    spx_path: SpxPathCompactSummaryModel | None = None


class _Loader:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self._bars: dict[str, Series] = {}
        self._series: dict[str, Series] = {}

    def bars(self, symbol: str) -> Series:
        if symbol not in self._bars:
            self._bars[symbol] = [(b.date, b.close) for b in store.get_bars(self.conn, symbol)]
        else:
            pass
        return self._bars[symbol]

    def series(self, key: str) -> Series:
        if key not in self._series:
            self._series[key] = store.get_series(self.conn, key)
        else:
            pass
        return self._series[key]

    def iv_series(self, cboe_key: str) -> tuple[Series, str]:
        """Prefer CBOE official CSV; honestly fall back to stored VIX/FRED VIX3M only when empty."""
        pts = self.series(cboe_key)
        if pts:
            return pts, "cboe"
        elif cboe_key == "CBOE_VIX":
            fallback = self.bars("VIX")
            if fallback:
                return fallback, "daily_bars:VIX"
            else:
                return [], "cboe"
        elif cboe_key == "CBOE_VIX3M":
            fallback = self.series("VIX3M")
            if fallback:
                return fallback, "fred:VXVCLS"
            else:
                return [], "cboe"
        else:
            return [], "cboe"


@dataclass(frozen=True)
class _CreditSpec:
    key: str
    label: str
    unit: Unit
    source: str
    load: Callable[[_Loader], Series]
    change_mode: ChangeMode = "pct"
    cadence: Cadence = "daily"


CREDIT_LIQUIDITY_SPECS: tuple[_CreditSpec, ...] = (
    _CreditSpec("MOVE", "MOVE（美债波动率）", "", "daily_bars", lambda x: x.bars("MOVE"), "pct"),
    _CreditSpec(
        "HY_OAS", "高收益信用利差（HY OAS）", "%", "fred", lambda x: x.series("HY_OAS"), "diff"
    ),
    _CreditSpec(
        "HYG_IEF",
        "高收益债 ÷ 美债（HYG ÷ IEF）",
        "",
        "daily_bars",
        lambda x: market.ratio(x.bars("HYG"), x.bars("IEF")),
        "pct",
    ),
    _CreditSpec(
        "NFCI", "金融条件指数（NFCI）", "", "fred", lambda x: x.series("NFCI"), "diff", "weekly"
    ),
    _CreditSpec(
        "SOFR", "担保隔夜融资利率（SOFR）", "%", "fred", lambda x: x.series("SOFR"), "diff"
    ),
    _CreditSpec("DXY", "美元指数（DXY）", "", "daily_bars", lambda x: x.bars("DXY"), "pct"),
    _CreditSpec(
        "USDJPY", "美元兑日元（套息平仓预警）", "", "daily_bars", lambda x: x.bars("USDJPY"), "pct"
    ),
    _CreditSpec("US2Y", "2年期美债收益率", "%", "fred", lambda x: x.series("US2Y"), "diff"),
    _CreditSpec("US10Y", "10年期美债收益率", "%", "daily_bars", lambda x: x.bars("US10Y"), "diff"),
    _CreditSpec("US30Y", "30年期美债收益率", "%", "daily_bars", lambda x: x.bars("US30Y"), "diff"),
    _CreditSpec(
        "CURVE_10Y_2Y",
        "收益率曲线（10Y − 2Y）",
        "pp",
        "derived",
        lambda x: market.spread(x.bars("US10Y"), x.series("US2Y")),
        "diff",
    ),
    _CreditSpec(
        "COPPER_GOLD",
        "铜金比（Copper ÷ Gold）",
        "",
        "daily_bars",
        lambda x: market.ratio(x.bars("COPPER"), x.bars("GOLD")),
        "pct",
    ),
    _CreditSpec("WTI", "WTI 原油", "", "daily_bars", lambda x: x.bars("WTI"), "pct"),
    _CreditSpec("GOLD", "黄金", "", "daily_bars", lambda x: x.bars("GOLD"), "pct"),
)

IV_SPECS: tuple[tuple[str, str, str], ...] = (
    ("VIX9D", "CBOE_VIX9D", cboe.SERIES["CBOE_VIX9D"][2]),
    ("VIX", "CBOE_VIX", cboe.SERIES["CBOE_VIX"][2]),
    ("VIX3M", "CBOE_VIX3M", cboe.SERIES["CBOE_VIX3M"][2]),
    ("VIX6M", "CBOE_VIX6M", cboe.SERIES["CBOE_VIX6M"][2]),
    ("VXN", "CBOE_VXN", cboe.SERIES["CBOE_VXN"][2]),
    ("SKEW", "CBOE_SKEW", cboe.SERIES["CBOE_SKEW"][2]),
)


def _credit_card(
    spec: _CreditSpec,
    loader: _Loader,
    *,
    ref_day: str | None = None,
    trading_dates: Sequence[str] = (),
) -> CreditLiquidityCard:
    pts = spec.load(loader)
    if not pts:
        return CreditLiquidityCard(
            key=spec.key,
            label=spec.label,
            unit=spec.unit,
            source=spec.source,
            cadence=spec.cadence,
            change_mode=spec.change_mode,
            as_of=None,
            lag_sessions=0,
            value=None,
            change_1d=None,
            change_1w=None,
            change_1m=None,
            pct_1y=None,
        )
    else:
        pass
    latest_day, latest_val = pts[-1]
    if spec.cadence == "weekly":
        c1d = None
        c1w = market.change(pts, 1, spec.change_mode)
        c1m = market.change(pts, 4, spec.change_mode)
        pct_1y = volatility.percentile_rank(pts, 52, 40)
        lag_sessions = 0
    else:
        c1d = market.change(pts, 1, spec.change_mode)
        c1w = market.change(pts, 5, spec.change_mode)
        c1m = market.change(pts, 21, spec.change_mode)
        pct_1y = volatility.percentile_rank(pts, volatility.WINDOW_1Y, volatility.MIN_OBS_1Y)
        lag_sessions = _lag_sessions(latest_day, ref_day, trading_dates)
    return CreditLiquidityCard(
        key=spec.key,
        label=spec.label,
        unit=spec.unit,
        source=spec.source,
        cadence=spec.cadence,
        change_mode=spec.change_mode,
        as_of=latest_day,
        lag_sessions=lag_sessions,
        value=round(latest_val, 4),
        change_1d=round(c1d, 4) if c1d is not None else None,
        change_1w=round(c1w, 4) if c1w is not None else None,
        change_1m=round(c1m, 4) if c1m is not None else None,
        pct_1y=pct_1y,
    )


def _build_flow_panel(conn: sqlite3.Connection, spy_dates: list[str]) -> EtfFlowProxyPanel:
    recent_cutoff = spy_dates[-FLOW_RECENT_DAYS_WINDOW:][0] if spy_dates else None
    recent_sessions = spy_dates if spy_dates else None
    rows: list[EtfFlowProxyRow] = []
    connected = False
    for sym in CORE_INDEX_FLOW_ETFS:
        raw = store.recent_flow_snapshots(conn, sym, limit=FLOW_LOOKBACK_SESSIONS)
        snaps = [volatility.FlowSnapshot(*r) for r in raw]
        summary = volatility.etf_flow_proxy(
            sym,
            LABELS.get(sym, sym),
            snaps,
            recent_sessions=recent_sessions,
        )
        if summary.as_of is not None and (recent_cutoff is None or summary.as_of >= recent_cutoff):
            connected = True
        else:
            pass
        rows.append(
            EtfFlowProxyRow(
                symbol=summary.symbol,
                label=summary.label,
                flow_kind=summary.flow_kind,
                as_of=summary.as_of,
                large_in=summary.large_in,
                large_out=summary.large_out,
                large_net=summary.large_net,
                large_net_5d=summary.large_net_5d,
                total_net=summary.total_net,
                large_share_pct=summary.large_share_pct,
                sessions=summary.sessions,
            )
        )
    return EtfFlowProxyPanel(connected=connected, rows=rows)


def _rolling_rv20_series(series: Series, *, limit: int = HISTORY_POINTS) -> list[tuple[str, float]]:
    """Delegate to canonical causal 20-session RV20 helper shared with `cross_asset_36`."""
    return rolling_rv20_series(series, limit=limit)


def _build_vrp_series(vix_series: Series, eq_series: Series) -> list[VrpPointModel]:
    """Align VIX against 20d realized volatility (`vrp = vix - rv20`) over trailing 1Y."""
    rv20_pts = _rolling_rv20_series(eq_series, limit=HISTORY_POINTS)
    if not rv20_pts or not vix_series:
        return []
    else:
        pass
    vix_map: dict[str, float] = {
        d[:10]: float(v) for d, v in vix_series if math.isfinite(v) and v > 0.0
    }
    out: list[VrpPointModel] = []
    for day, rv_val in rv20_pts:
        vix_val = vix_map.get(day)
        if vix_val is None:
            continue
        else:
            pass
        vix_r = round(vix_val, 2)
        rv_r = round(rv_val, 2)
        out.append(VrpPointModel(date=day, vix=vix_r, rv20=rv_r, vrp=round(vix_r - rv_r, 2)))
    return out[-HISTORY_POINTS:]


def _rotation_verdict_from_anchors(anchors: list[CoreAnchorModel]) -> str | None:
    """Deterministic 1-line Chinese cross-asset rotation summary (zero imperative words)."""
    ranked = [a for a in anchors if a.ret_1m_pct is not None]
    if len(ranked) < 2:
        return None
    else:
        pass
    ranked.sort(key=lambda a: (float(a.ret_1m_pct or 0.0), a.symbol))
    worst = ranked[0]
    best = ranked[-1]
    by_sym = {a.symbol: a.ret_1m_pct for a in ranked}
    eq_vals = [by_sym[s] for s in ("SPY", "QQQ", "IWM", "EEM") if by_sym.get(s) is not None]
    eq_avg = math.fsum(float(v) for v in eq_vals) / len(eq_vals) if eq_vals else None
    tlt_r = by_sym.get("TLT")
    gld_r = by_sym.get("GLD")
    hyg_r = by_sym.get("HYG")
    uup_r = by_sym.get("UUP")
    comm_vals = [by_sym[s] for s in ("USO", "DBC") if by_sym.get(s) is not None]
    comm_max = max(float(v) for v in comm_vals) if comm_vals else None

    b_txt = f"{best.symbol}（{float(best.ret_1m_pct or 0.0):+.1f}%）"
    w_txt = f"{worst.symbol}（{float(worst.ret_1m_pct or 0.0):+.1f}%）"

    if eq_avg is not None and eq_avg <= -1.5 and tlt_r is not None and tlt_r <= -1.5:
        return f"跨资产股债同步承压：近 1M 领涨 {b_txt}，领跌 {w_txt}，久期缓冲效力走弱。"
    elif (
        eq_avg is not None
        and eq_avg <= -1.5
        and (
            (tlt_r is not None and tlt_r >= 0.5)
            or (gld_r is not None and gld_r >= 0.5)
            or (uup_r is not None and uup_r >= 0.5)
        )
    ):
        return f"跨资产呈避险防御轮动：近 1M 领涨 {b_txt}，领跌 {w_txt}，防御资产相对占优。"
    elif eq_avg is not None and eq_avg >= 1.5 and (hyg_r is None or hyg_r >= 0.0):
        return f"跨资产风险偏好温和扩张：近 1M 领涨 {b_txt}，领跌 {w_txt}，权益资产占优。"
    elif comm_max is not None and comm_max >= 3.0 and best.symbol in ("USO", "DBC", "GLD"):
        return f"跨资产由大宗商品领跑：近 1M 领涨 {b_txt}，领跌 {w_txt}，实物通胀敏感资产活跃。"
    else:
        return f"跨资产呈结构分化轮动：近 1M 领涨 {b_txt}，领跌 {w_txt}。"


def _build_core_anchors(
    conn: sqlite3.Connection,
) -> tuple[list[CoreAnchorModel], str | None]:
    syms = [sym for sym, _, _ in CORE_ANCHOR_SPEC]
    bars_map = store.recent_bars(conn, syms, limit=ANCHOR_BAR_LIMIT)
    anchors: list[CoreAnchorModel] = []
    for sym, label, asset_class in CORE_ANCHOR_SPEC:
        raw_bars = [b for b in bars_map.get(sym, ()) if math.isfinite(b.close) and b.close > 0.0]
        if not raw_bars:
            anchors.append(CoreAnchorModel(symbol=sym, label=label, asset_class=asset_class))
            continue
        else:
            pass
        series: Series = [(b.date, b.close) for b in raw_bars]
        closes = [b.close for b in raw_bars]
        r1m = market.change(series, 21, "pct")
        r6m = market.change(series, 126, "pct")
        mdd_1y = market.max_drawdown_pct(closes[-HISTORY_POINTS:])
        rv_pts = _rolling_rv20_series(series, limit=HISTORY_POINTS)
        rv_latest = rv_pts[-1][1] if rv_pts else None
        anchors.append(
            CoreAnchorModel(
                symbol=sym,
                label=label,
                asset_class=asset_class,
                as_of=raw_bars[-1].date,
                price=round(closes[-1], 4),
                ret_1m_pct=round(r1m, 2) if r1m is not None and math.isfinite(r1m) else None,
                ret_6m_pct=round(r6m, 2) if r6m is not None and math.isfinite(r6m) else None,
                max_dd_1y_pct=mdd_1y,
                rv20_pct=rv_latest,
                rv20_series=[CoreAnchorRvPointModel(date=d, rv20_pct=v) for d, v in rv_pts],
            )
        )
    return anchors, _rotation_verdict_from_anchors(anchors)


def _to_iv_point_model(point: volatility.IvPoint) -> IvPointModel:
    return IvPointModel(
        key=point.key,
        label=point.label,
        source=point.source,
        as_of=point.as_of,
        value=point.value,
        change_1d=point.change_1d,
        change_1w=point.change_1w,
        change_1m=point.change_1m,
        pct_1y=point.pct_1y,
        pct_5y=point.pct_5y,
        obs_count=point.obs_count,
    )


def _to_term_ratio_model(item: volatility.TermRatio) -> TermRatioModel:
    return TermRatioModel(
        key=item.key,
        label=item.label,
        as_of=item.as_of,
        ratio=item.ratio,
        spread=item.spread,
        inverted=item.inverted,
        pct_1y=item.pct_1y,
        pct_5y=item.pct_5y,
        obs_count=item.obs_count,
    )


def _build_weekly_implied_move(
    vix_point: IvPointModel | None,
    vxn_point: IvPointModel | None,
) -> WeeklyImpliedMoveModel | None:
    if (
        vix_point is not None
        and vix_point.value is not None
        and math.isfinite(vix_point.value)
        and vix_point.value > 0.0
    ):
        spx_1w_pct: float | None = round(vix_point.value / math.sqrt(52.0), 2)
    else:
        spx_1w_pct = None
    if (
        vxn_point is not None
        and vxn_point.value is not None
        and math.isfinite(vxn_point.value)
        and vxn_point.value > 0.0
    ):
        ndx_1w_pct: float | None = round(vxn_point.value / math.sqrt(52.0), 2)
    else:
        ndx_1w_pct = None
    if spx_1w_pct is None and ndx_1w_pct is None:
        return None
    else:
        return WeeklyImpliedMoveModel(spx_1w_pct=spx_1w_pct, ndx_1w_pct=ndx_1w_pct)


def _to_range_band_model(band: volatility.RangeBand | None) -> RangeBandModel | None:
    if band is None:
        return None
    else:
        return RangeBandModel(low=band.low, high=band.high, width_pct=band.width_pct)


def _to_symbol_expected_range_model(
    item: volatility.SymbolExpectedRange,
) -> SymbolExpectedRangeModel:
    prior = item.prior_1d_check
    if prior is not None:
        prior_model: Prior1dCheckModel | None = Prior1dCheckModel(
            prior_as_of=prior.prior_as_of,
            band_source=prior.band_source,
            band_low=prior.band_low,
            band_high=prior.band_high,
            actual_close=prior.actual_close,
            actual_high=prior.actual_high,
            actual_low=prior.actual_low,
            realized_return_pct=prior.realized_return_pct,
            realized_z=prior.realized_z,
            status=prior.status,
            intraday_breach=prior.intraday_breach,
        )
    else:
        prior_model = None
    return SymbolExpectedRangeModel(
        symbol=item.symbol,
        label=item.label,
        as_of=item.as_of,
        close=item.close,
        iv_key=item.iv_key,
        iv_value=item.iv_value,
        iv_as_of=item.iv_as_of,
        gex_proxy=item.gex_proxy,
        gex_value_bn=item.gex_value_bn,
        gex_as_of=item.gex_as_of,
        gex_regime=item.gex_regime,
        basis=item.basis,
        anchors=StructureAnchorsModel(
            ema20=item.anchors.ema20,
            ma50=item.anchors.ma50,
            ma200=item.anchors.ma200,
            atr14_pct=item.anchors.atr14_pct,
        ),
        horizons=[
            ExpectedRangeHorizonModel(
                horizon_days=h.horizon_days,
                label=h.label,
                raw_sigma_pct=h.raw_sigma_pct,
                raw_1sigma=RangeBandModel(
                    low=h.raw_1sigma.low,
                    high=h.raw_1sigma.high,
                    width_pct=h.raw_1sigma.width_pct,
                ),
                calibrated=h.calibrated,
                regime_obs_count=h.regime_obs_count,
                z_p68=h.z_p68,
                z_p80=h.z_p80,
                z_p90=h.z_p90,
                q16_z=h.q16_z,
                q84_z=h.q84_z,
                hist_in_1sigma_pct=h.hist_in_1sigma_pct,
                hist_in_1_5sigma_pct=h.hist_in_1_5sigma_pct,
                gex_band_68=_to_range_band_model(h.gex_band_68),
                gex_tail_90=_to_range_band_model(h.gex_tail_90),
                calibration_note=h.calibration_note,
                event_1d_iv_key=h.event_1d_iv_key,
                event_1d_sigma_pct=h.event_1d_sigma_pct,
            )
            for h in item.horizons
        ],
        prior_1d_check=prior_model,
    )


def _build_expected_ranges(
    conn: sqlite3.Connection,
    gex_raw: Series,
    iv_series_map: dict[str, Series],
    vix1d_pts: Series,
    as_of: str | None,
) -> ExpectedRangesPanelModel | None:
    symbols: list[SymbolExpectedRangeModel] = []
    for sym, label, iv_key, gex_proxy, use_vix1d in EXPECTED_RANGE_SPECS:
        raw_bars = store.get_bars(conn, sym)
        ohlc = [
            volatility.OhlcPoint(
                date=b.date,
                close=b.close,
                open=b.open,
                high=b.high,
                low=b.low,
            )
            for b in raw_bars
        ]
        envelope = volatility.expected_range_envelope(
            symbol=sym,
            label=label,
            bars=ohlc,
            iv_series=iv_series_map.get(iv_key, []),
            iv_key=iv_key,
            gex_series=gex_raw,
            gex_proxy=gex_proxy,
            vix1d_series=vix1d_pts if use_vix1d else None,
            as_of=as_of,
            include_prior_check=True,
        )
        if envelope is not None:
            symbols.append(_to_symbol_expected_range_model(envelope))
        else:
            pass
    if not symbols:
        return None
    else:
        return ExpectedRangesPanelModel(symbols=symbols)


def _build_volatility_screen(conn: sqlite3.Connection) -> VolatilityScreen:
    loader = _Loader(conn)
    iv_series_map: dict[str, Series] = {}
    iv_points: list[IvPointModel] = []
    history: list[CurveHistorySeries] = []
    for short_key, cboe_key, label in IV_SPECS:
        pts, src = loader.iv_series(cboe_key)
        iv_series_map[short_key] = pts
        point = volatility.iv_point(short_key, label, src, pts)
        iv_points.append(_to_iv_point_model(point))
        history.append(
            CurveHistorySeries(
                key=short_key,
                label=label,
                source=src,
                points=[HistoryPoint(date=d, value=round(v, 4)) for d, v in pts[-HISTORY_POINTS:]],
            )
        )

    ratio_objs = [
        volatility.term_ratio(
            "VIX9D_VIX", "VIX9D ÷ VIX", iv_series_map["VIX9D"], iv_series_map["VIX"]
        ),
        volatility.term_ratio(
            "VIX_VIX3M", "VIX ÷ VIX3M", iv_series_map["VIX"], iv_series_map["VIX3M"]
        ),
        volatility.term_ratio(
            "VIX3M_VIX6M", "VIX3M ÷ VIX6M", iv_series_map["VIX3M"], iv_series_map["VIX6M"]
        ),
    ]
    regime, regime_note = volatility.curve_regime(ratio_objs)
    ratios = [_to_term_ratio_model(r) for r in ratio_objs]

    vvix_pts, vvix_src = loader.iv_series("CBOE_VVIX")
    if vvix_pts:
        vvix_raw = volatility.iv_point("VVIX", cboe.SERIES["CBOE_VVIX"][2], vvix_src, vvix_pts)
        vvix: IvPointModel | None = (
            _to_iv_point_model(vvix_raw) if vvix_raw.value is not None else None
        )
    else:
        vvix = None

    vix1d_pts, vix1d_src = loader.iv_series("CBOE_VIX1D")
    if vix1d_pts:
        vix1d_raw = volatility.iv_point("VIX1D", cboe.SERIES["CBOE_VIX1D"][2], vix1d_src, vix1d_pts)
        vix1d: IvPointModel | None = (
            _to_iv_point_model(vix1d_raw) if vix1d_raw.value is not None else None
        )
    else:
        vix1d = None

    vix_pts = iv_series_map.get("VIX", [])
    if vix1d_pts and vix_pts:
        vix1d_ratio_raw = volatility.term_ratio("VIX1D_VIX", "VIX1D ÷ VIX", vix1d_pts, vix_pts)
        vix1d_vix_ratio: TermRatioModel | None = (
            _to_term_ratio_model(vix1d_ratio_raw) if vix1d_ratio_raw.ratio is not None else None
        )
    else:
        vix1d_vix_ratio = None

    spy_series = loader.bars("SPY")
    spy_dates = [d for d, _ in spy_series]
    spx_series = loader.bars("SPX") if not spy_dates else []
    spx_dates = [d for d, _ in spx_series]
    credit_trading_dates = spy_dates if spy_dates else spx_dates
    credit_ref_day = credit_trading_dates[-1] if credit_trading_dates else None
    credit_cards = [
        _credit_card(spec, loader, ref_day=credit_ref_day, trading_dates=credit_trading_dates)
        for spec in CREDIT_LIQUIDITY_SPECS
    ]
    flow_panel = _build_flow_panel(conn, spy_dates)

    eq_for_vrp = spy_series if spy_series else loader.bars("SPX")
    vrp_series = _build_vrp_series(vix_pts, eq_for_vrp)
    vix_point = next((p for p in iv_points if p.key == "VIX"), None)
    vxn_point = next((p for p in iv_points if p.key == "VXN"), None)
    if (
        vix_point is not None
        and vix_point.value is not None
        and math.isfinite(vix_point.value)
        and vix_point.value > 0.0
    ):
        implied_daily_move_pct: float | None = round(vix_point.value / 16.0, 2)
    else:
        implied_daily_move_pct = None
    weekly_implied_move_pct = _build_weekly_implied_move(vix_point, vxn_point)
    core_anchors, rotation_verdict = _build_core_anchors(conn)

    candidate_dates = [p.as_of for p in iv_points if p.as_of is not None]
    if spy_dates:
        candidate_dates.append(spy_dates[-1])
    else:
        pass
    as_of = max(candidate_dates) if candidate_dates else None

    vol_term_hysteresis = build_vol_term_hysteresis_model(
        vix_pts,
        iv_series_map.get("VIX3M", []),
        as_of=as_of,
        history_limit=HISTORY_POINTS,
    )
    gld_series = loader.bars("GLD") if loader.bars("GLD") else loader.bars("GOLD")
    slv_series = loader.bars("SLV") if loader.bars("SLV") else loader.bars("SILVER")
    collateral_state = build_collateral_state_model(
        dxy=loader.bars("DXY"),
        us10y=loader.bars("US10Y"),
        spy=spy_series,
        gld=gld_series,
        tlt=loader.bars("TLT"),
        us30y=loader.bars("US30Y"),
        slv=slv_series,
        wti=loader.bars("WTI"),
        vix=vix_pts,
        hy_oas=loader.series("HY_OAS"),
        as_of=as_of,
    )

    gex_raw = loader.series(squeezemetrics.GEX_KEY)
    gex_stats = compute_spx_gex_stats(
        gex_raw,
        loader.series(squeezemetrics.DIX_KEY),
        as_of=as_of,
        history_limit=HISTORY_POINTS,
    )
    if gex_stats is not None:
        raw_hist = gex_stats["history"]
        assert isinstance(raw_hist, list)
        gex_slot = GexSlot(
            available=True,
            value=gex_stats["value"],  # type: ignore[arg-type]
            as_of=gex_stats["as_of"],  # type: ignore[arg-type]
            note=GEX_AVAILABLE_NOTE,
            regime=gex_stats["regime"],  # type: ignore[arg-type]
            change_1d=gex_stats["change_1d"],  # type: ignore[arg-type]
            pct_1y=gex_stats["pct_1y"],  # type: ignore[arg-type]
            pct_5y=gex_stats["pct_5y"],  # type: ignore[arg-type]
            obs_count=int(gex_stats["obs_count"]),  # type: ignore[arg-type]
            basis=GEX_BASIS,
            source=GEX_SOURCE,
            dix_pct=gex_stats["dix_pct"],  # type: ignore[arg-type]
            dix_pct_1y=gex_stats["dix_pct_1y"],  # type: ignore[arg-type]
            history=[HistoryPoint(date=str(d), value=float(v)) for d, v in raw_hist],
        )
    else:
        gex_slot = GexSlot()

    expected_ranges = _build_expected_ranges(conn, gex_raw, iv_series_map, vix1d_pts, as_of)
    options_structure = options_screen.build_options_structure(
        conn,
        gex_value_bn=gex_slot.value,
        gex_regime=gex_slot.regime,
        as_of=as_of,
        symbol="SPY",
    )
    cross_asset_matrix = build_cross_asset_matrix(conn, as_of=as_of)
    spx_path_summary = build_spx_path_summary(conn, as_of=as_of)

    return VolatilityScreen(
        as_of=as_of,
        volatility_version=volatility.VERSION,
        iv_curve=IvCurve(
            regime=regime,
            regime_note=regime_note,
            points=iv_points,
            ratios=ratios,
            history=history,
        ),
        gex=gex_slot,
        credit_liquidity=credit_cards,
        funding_credit_leverage=load_plumbing_panel(conn, as_of),
        etf_flow_proxy=flow_panel,
        vrp_series=vrp_series,
        implied_daily_move_pct=implied_daily_move_pct,
        vvix=vvix,
        vix1d=vix1d,
        vix1d_vix_ratio=vix1d_vix_ratio,
        weekly_implied_move_pct=weekly_implied_move_pct,
        core_anchors=core_anchors,
        rotation_verdict=rotation_verdict,
        vol_term_hysteresis=vol_term_hysteresis,
        collateral_state=collateral_state,
        expected_ranges=expected_ranges,
        options_structure=options_structure,
        cross_asset_matrix=cross_asset_matrix,
        spx_path=spx_path_summary,
    )


_SPX_PRIORS_ALLOWED_PARAMS: frozenset[str] = frozenset({"horizon_days", "scorecard_days", "as_of"})


def _forecast_to_response(fc: spx_path.SpxPathForecast) -> SpxWeeklyPriorsResponse:
    if fc.scenario_paths is not None:
        scenario_paths_model: SpxScenarioPathsModel | None = SpxScenarioPathsModel(
            bear=list(fc.scenario_paths.bear),
            range=list(fc.scenario_paths.range),
            bull=list(fc.scenario_paths.bull),
        )
    else:
        scenario_paths_model = None
    return SpxWeeklyPriorsResponse(
        model_version=fc.model_version,
        as_of=fc.as_of,
        spot=fc.spot,
        horizon_days=fc.horizon_days,
        scorecard_days=fc.scorecard_days,
        vol_term_state=fc.vol_term_state,
        iv_source=fc.iv_source,
        iv_annual_pct=fc.iv_annual_pct,
        rv_annual_pct=fc.rv_annual_pct,
        vrp_shrinkage_factor=fc.vrp_shrinkage_factor,
        base_sigma_daily_pct=fc.base_sigma_daily_pct,
        gex_regime=fc.gex_regime,
        regime_state=SpxRegimeStateModel(
            above_ema20=fc.regime_state.above_ema20,
            above_ma50=fc.regime_state.above_ma50,
        ),
        branch_probs=SpxBranchProbsModel(
            bear=fc.branch_probs.bear,
            range=fc.branch_probs.range,
            bull=fc.branch_probs.bull,
            sample_count=fc.branch_probs.sample_count,
            dirichlet_prior=fc.branch_probs.dirichlet_prior,
        ),
        days=[
            SpxForecastDayModel(
                step=d.step,
                date=d.date,
                session_type=d.session_type,
                events=list(d.events),
                variance_mult=d.variance_mult,
                mult_source=d.mult_source,
                cum_sigma_pct=d.cum_sigma_pct,
                median=d.median,
                band_68=SpxPriceBandModel(low=d.band_68.low, high=d.band_68.high),
                band_90=SpxPriceBandModel(low=d.band_90.low, high=d.band_90.high),
            )
            for d in fc.days
        ],
        fhs_sample_count=fc.fhs_sample_count,
        fhs_fallback_normal=fc.fhs_fallback_normal,
        scorecard=SpxPathScorecardModel(
            n_origins=fc.scorecard.n_origins,
            brier_score=fc.scorecard.brier_score,
            brier_uniform=fc.scorecard.brier_uniform,
            brier_skill_vs_uniform=fc.scorecard.brier_skill_vs_uniform,
            cov_68_pct=fc.scorecard.cov_68_pct,
            cov_90_pct=fc.scorecard.cov_90_pct,
            by_vol_term={
                k: SpxBucketScoreModel(
                    n_origins=v.n_origins,
                    brier_score=v.brier_score,
                    brier_skill_vs_uniform=v.brier_skill_vs_uniform,
                    cov_68_pct=v.cov_68_pct,
                    cov_90_pct=v.cov_90_pct,
                )
                for k, v in fc.scorecard.by_vol_term.items()
            },
            by_gex_regime={
                k: SpxBucketScoreModel(
                    n_origins=v.n_origins,
                    brier_score=v.brier_score,
                    brier_skill_vs_uniform=v.brier_skill_vs_uniform,
                    cov_68_pct=v.cov_68_pct,
                    cov_90_pct=v.cov_90_pct,
                )
                for k, v in fc.scorecard.by_gex_regime.items()
            },
        ),
        warnings=list(fc.warnings),
        history=[
            SpxHistoryBarModel(
                date=b.date,
                o=b.o,
                h=b.h,
                l=b.l,
                c=b.c,
                ema20=b.ema20,
            )
            for b in fc.history
        ],
        anchors=SpxAnchorsModel(
            daily_ema20=fc.anchors.daily_ema20,
            daily_ma50=fc.anchors.daily_ma50,
            daily_ma200=fc.anchors.daily_ma200,
            swing_high_20d=fc.anchors.swing_high_20d,
            swing_low_20d=fc.anchors.swing_low_20d,
        ),
        scenario_paths=scenario_paths_model,
        milestones=[
            SpxMilestoneModel(
                key=m.key,
                label=m.label,
                level=m.level,
                side=m.side,
                p_by_branch=SpxMilestoneBranchProbsModel(
                    bear=m.p_by_branch.bear,
                    range=m.p_by_branch.range,
                    bull=m.p_by_branch.bull,
                ),
            )
            for m in fc.milestones
        ],
        scenario_method=fc.scenario_method,
    )


def _load_spx_path_response(
    conn: sqlite3.Connection,
    *,
    horizon_days: int = 5,
    scorecard_days: int = 252,
    as_of: str | None = None,
) -> SpxWeeklyPriorsResponse:
    if horizon_days < 3 or horizon_days > 10:
        raise ValueError("horizon_days 必须在 3..10 之间")
    else:
        pass
    if scorecard_days < 20 or scorecard_days > 504:
        raise ValueError("scorecard_days 必须在 20..504 之间")
    else:
        pass
    eff_as_of: str | None = None
    if as_of is not None:
        cleaned = as_of.strip()
        if len(cleaned) != 10:
            raise ValueError("as_of 必须为 YYYY-MM-DD 格式")
        else:
            from datetime import date as _date

            _date.fromisoformat(cleaned)
            eff_as_of = cleaned
    else:
        pass
    loader = _Loader(conn)
    spx_bars = store.get_bars(conn, "SPX", end_date=eff_as_of)
    vix_pts, _ = loader.iv_series("CBOE_VIX")
    vix9d_pts, _ = loader.iv_series("CBOE_VIX9D")
    vix3m_pts, _ = loader.iv_series("CBOE_VIX3M")
    gex_pts = loader.series(squeezemetrics.GEX_KEY)
    fc = spx_path.project_spx_path(
        spx_bars,
        vix_series=vix_pts,
        vix9d_series=vix9d_pts,
        vix3m_series=vix3m_pts,
        gex_series=gex_pts,
        horizon_days=horizon_days,
        scorecard_days=scorecard_days,
        as_of=eff_as_of,
    )
    return _forecast_to_response(fc)


def spx_weekly_priors_screen(
    conn: sqlite3.Connection,
    *,
    horizon_days: int = 5,
    scorecard_days: int = 252,
    as_of: str | None = None,
) -> SpxWeeklyPriorsResponse:
    key = f"spx-weekly-priors:v2:h={horizon_days}:sc={scorecard_days}:a={as_of or 'live'}"
    return remember(
        conn,
        key,
        lambda: _load_spx_path_response(
            conn,
            horizon_days=horizon_days,
            scorecard_days=scorecard_days,
            as_of=as_of,
        ),
    )


def build_spx_path_summary(
    conn: sqlite3.Connection,
    *,
    horizon_days: int = 5,
    scorecard_days: int = 252,
    as_of: str | None = None,
) -> SpxPathCompactSummaryModel | None:
    resp = spx_weekly_priors_screen(
        conn,
        horizon_days=horizon_days,
        scorecard_days=scorecard_days,
        as_of=as_of,
    )
    if resp.spot is None:
        return None
    else:
        last_day = resp.days[-1] if resp.days else None
        ev_cnt = sum(len(d.events) for d in resp.days)
        return SpxPathCompactSummaryModel(
            model_version=resp.model_version,
            as_of=resp.as_of,
            spot=resp.spot,
            horizon_days=resp.horizon_days,
            vol_term_state=resp.vol_term_state,
            branch_probs=resp.branch_probs,
            day_end_band_68=last_day.band_68 if last_day is not None else None,
            day_end_band_90=last_day.band_90 if last_day is not None else None,
            brier_score=resp.scorecard.brier_score,
            cov_68_pct=resp.scorecard.cov_68_pct,
            cov_90_pct=resp.scorecard.cov_90_pct,
            event_count=ev_cnt,
            is_sr_wall=False,
        )


def volatility_screen(conn: sqlite3.Connection) -> VolatilityScreen:
    return remember(conn, "volatility:v14", lambda: _build_volatility_screen(conn))


@router.get(
    "/api/screens/volatility", operation_id="getVolatilityScreen", response_model=VolatilityScreen
)
def get_volatility_screen(request: Request, conn: ReadConn) -> Response:
    return memo.cached_response(
        request, conn, "volatility:v14", lambda: _build_volatility_screen(conn)
    )


@router.get(
    "/api/screens/spx-weekly-priors",
    operation_id="getSpxWeeklyPriors",
    response_model=SpxWeeklyPriorsResponse,
)
def get_spx_weekly_priors(
    request: Request,
    conn: ReadConn,
    horizon_days: int = 5,
    scorecard_days: int = 252,
    as_of: str | None = None,
) -> Response:
    """Native daily SPX scenario cone & trailing causal OOS scorecard (zero personal data)."""
    unexpected = sorted(set(request.query_params.keys()) - _SPX_PRIORS_ALLOWED_PARAMS)
    if unexpected:
        raise HTTPException(
            status_code=422,
            detail=f"不支持或禁止传入的查询参数：{', '.join(unexpected)}",
        )
    else:
        pass
    if horizon_days < 3 or horizon_days > 10:
        raise HTTPException(status_code=422, detail="horizon_days 必须在 3..10 之间")
    else:
        pass
    if scorecard_days < 20 or scorecard_days > 504:
        raise HTTPException(status_code=422, detail="scorecard_days 必须在 20..504 之间")
    else:
        pass
    try:
        key = f"spx-weekly-priors:v2:h={horizon_days}:sc={scorecard_days}:a={as_of or 'live'}"
        return memo.cached_response(
            request,
            conn,
            key,
            lambda: _load_spx_path_response(
                conn,
                horizon_days=horizon_days,
                scorecard_days=scorecard_days,
                as_of=as_of,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
