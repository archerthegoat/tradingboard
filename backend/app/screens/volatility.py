"""Volatility, credit/liquidity, CBOE IV term structure, and core ETF flow proxy screen."""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from app.data import cboe, store
from app.deps import ReadConn
from app.domain import market, volatility
from app.domain.market import ChangeMode, Series
from app.screens import memo
from app.screens.memo import remember
from app.screens.plumbing import PlumbingPanelModel, load_plumbing_panel
from app.universe import (
    CORE_INDEX_FLOW_ETFS,
    FLOW_PROXY_DISCLAIMER,
    FLOW_PROXY_KIND,
    FLOW_PROXY_LABEL,
    TRACKED,
)

router = APIRouter()

HISTORY_POINTS = 252
FLOW_LOOKBACK_SESSIONS = 20
FLOW_RECENT_DAYS_WINDOW = 5
LABELS = {sym: label for sym, label, _ in TRACKED}
Unit = Literal["", "%", "pp"]
Cadence = Literal["daily", "weekly"]

GEX_UNAVAILABLE_NOTE = (
    "当前无稳定免费公开 SPX Gamma 敞口（GEX）数据源，按数据诚实原则暂不估算填充，仅预留扩展槽。"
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


class CreditLiquidityCard(BaseModel):
    key: str
    label: str
    unit: Unit
    source: str
    cadence: Cadence
    change_mode: ChangeMode
    as_of: str | None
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


class VolatilityScreen(BaseModel):
    as_of: str | None
    volatility_version: str
    iv_curve: IvCurve
    gex: GexSlot
    credit_liquidity: list[CreditLiquidityCard]
    funding_credit_leverage: PlumbingPanelModel
    etf_flow_proxy: EtfFlowProxyPanel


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


def _credit_card(spec: _CreditSpec, loader: _Loader) -> CreditLiquidityCard:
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
    else:
        c1d = market.change(pts, 1, spec.change_mode)
        c1w = market.change(pts, 5, spec.change_mode)
        c1m = market.change(pts, 21, spec.change_mode)
        pct_1y = volatility.percentile_rank(pts, volatility.WINDOW_1Y, volatility.MIN_OBS_1Y)
    return CreditLiquidityCard(
        key=spec.key,
        label=spec.label,
        unit=spec.unit,
        source=spec.source,
        cadence=spec.cadence,
        change_mode=spec.change_mode,
        as_of=latest_day,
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


def _build_volatility_screen(conn: sqlite3.Connection) -> VolatilityScreen:
    loader = _Loader(conn)
    iv_series_map: dict[str, Series] = {}
    iv_points: list[IvPointModel] = []
    history: list[CurveHistorySeries] = []
    for short_key, cboe_key, label in IV_SPECS:
        pts, src = loader.iv_series(cboe_key)
        iv_series_map[short_key] = pts
        point = volatility.iv_point(short_key, label, src, pts)
        iv_points.append(
            IvPointModel(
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
        )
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
    ratios = [
        TermRatioModel(
            key=r.key,
            label=r.label,
            as_of=r.as_of,
            ratio=r.ratio,
            spread=r.spread,
            inverted=r.inverted,
            pct_1y=r.pct_1y,
            pct_5y=r.pct_5y,
            obs_count=r.obs_count,
        )
        for r in ratio_objs
    ]

    credit_cards = [_credit_card(spec, loader) for spec in CREDIT_LIQUIDITY_SPECS]
    spy_dates = [d for d, _ in loader.bars("SPY")]
    flow_panel = _build_flow_panel(conn, spy_dates)

    candidate_dates = [p.as_of for p in iv_points if p.as_of is not None]
    if spy_dates:
        candidate_dates.append(spy_dates[-1])
    else:
        pass
    as_of = max(candidate_dates) if candidate_dates else None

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
        gex=GexSlot(),
        credit_liquidity=credit_cards,
        funding_credit_leverage=load_plumbing_panel(conn, as_of),
        etf_flow_proxy=flow_panel,
    )


def volatility_screen(conn: sqlite3.Connection) -> VolatilityScreen:
    return remember(conn, "volatility", lambda: _build_volatility_screen(conn))


@router.get(
    "/api/screens/volatility", operation_id="getVolatilityScreen", response_model=VolatilityScreen
)
def get_volatility_screen(request: Request, conn: ReadConn) -> Response:
    return memo.cached_response(request, conn, "volatility", lambda: _build_volatility_screen(conn))
