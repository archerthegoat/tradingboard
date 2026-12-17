"""Market dashboard: one sentence for the day, the market-state conclusion, changes since the
previous session, readings, the XL strip and mini charts in one payload."""

import json
import math
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.data import cftc, store
from app.data import shiller as shiller_data
from app.deps import ReadConn
from app.domain import breadth, market, positioning, risk, volatility
from app.domain import quant_math as qm
from app.domain import regime_stability as rs
from app.domain.market import ChangeMode, Series
from app.screens import memo
from app.screens.events import EventPrompt, evaluate_published_prompts
from app.screens.memo import remember
from app.screens.plumbing import PlumbingSummaryModel, load_plumbing_summary
from app.universe import TRACKED

router = APIRouter()

_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{0,23}$")
TRACKED_LABELS: dict[str, str] = {sym: label for sym, label, _ in TRACKED}
VOL_REGIME_LABELS: dict[str, str] = {
    "low_vol": "低波",
    "normal_vol": "常态",
    "high_vol": "高波",
    "crisis": "危机",
    "unknown": "数据不足",
}

Unit = Literal["", "%", "pp"]
Cadence = Literal["daily", "weekly"]
Direction = Literal["up", "down"]
Channel = Literal["trend", "volatility", "credit"]
# Legacy tb.market/1 CLI compatibility enum (active 4-pillar radar uses purely descriptive labels).
Stance = Literal["可以主动做", "保持保守"]
YEAR = market.YEAR

CHANNEL_TITLES: dict[Channel, str] = {"trend": "趋势", "volatility": "波动", "credit": "信用"}
STANCE_BY_CONCLUSION: dict[str, Stance] = {
    "calm": "可以主动做",
    "vol_shock": "保持保守",
    "trend_weak": "保持保守",
    "correction": "保持保守",
    "credit_stress": "保持保守",
    "risk_off": "保持保守",
}


class TrendRow(BaseModel):
    label: str
    vs_ma50: float | None
    vs_ma200: float | None
    drawdown: float | None


class Card(BaseModel):
    key: str
    label: str
    note: str
    risk_off: Direction | None
    unit: Unit
    value: float | None
    as_of: str | None
    change_mode: ChangeMode
    cadence: Cadence = "daily"
    change_1d: float | None
    change_1w: float | None
    change_1m: float | None
    sparkline: list[float]
    state: risk.State | None
    state_since: str | None
    trend: TrendRow


class Group(BaseModel):
    key: str
    title: str
    cards: list[Card]


class SectorCell(BaseModel):
    symbol: str
    label: str
    change_1w: float | None
    change_1m: float | None


class Point(BaseModel):
    time: str
    value: float


class Line(BaseModel):
    name: str
    scale: Literal["left", "right"]
    points: list[Point]


class MiniChart(BaseModel):
    key: str
    title: str
    lines: list[Line]
    note: str


class Conclusion(BaseModel):
    key: str
    name: str
    level: risk.State
    note: str
    since: str | None
    duration_days: int | None = None


class EpisodeHorizonStats(BaseModel):
    horizon_days: int
    episodes: int
    median_return_pct: float | None = None
    unconditional_median_return_pct: float | None = None
    excess_median_return_pp: float | None = None
    median_drawdown_pct: float | None = None
    unconditional_median_drawdown_pct: float | None = None
    excess_median_drawdown_pp: float | None = None
    same_sign_rate_pct: float | None = None
    status: risk.EpisodeStatus


class ChannelState(BaseModel):
    key: Channel
    title: str
    state: risk.State
    readings: list[str]


class StateChange(BaseModel):
    label: str
    before: risk.State
    after: risk.State


class Summary(BaseModel):
    conclusion: Conclusion
    previous_conclusion: str | None
    channels: list[ChannelState]
    previous_date: str | None
    changes: list[StateChange]
    sample_21: int | None = None
    median_return_21: float | None = None
    median_drawdown_21: float | None = None
    sample_63: int | None = None
    median_return_63: float | None = None
    median_drawdown_63: float | None = None
    episode_stats_21: EpisodeHorizonStats | None = None
    episode_stats_63: EpisodeHorizonStats | None = None


class Environment(BaseModel):
    conclusion: str
    level: risk.State
    stance: Stance | None
    sentiment: str
    appetite: str
    concentration: str


class Today(BaseModel):
    environment: Environment


class CotRow(BaseModel):
    symbol: str
    label: str
    net: float | None
    percentile: float | None
    crowd: str | None
    as_of: str | None


class Positioning(BaseModel):
    note: str
    rows: list[CotRow]


class TrendBenchmark(BaseModel):
    """First-class 200DMA benchmark position for SPY and QQQ (same domain helper as breadth)."""

    symbol: Literal["SPY", "QQQ"]
    label: str
    as_of: str | None
    close: float | None
    vs_ma200: float | None
    above_ma200: bool | None


class PillarMetricModel(BaseModel):
    key: str
    label: str
    value: float | None
    unit: str
    as_of: str | None
    state: risk.State | None = None
    detail: str | None = None


class FourPillarItemModel(BaseModel):
    key: market.PillarKey
    title: str
    state: risk.State
    state_label: str
    summary: str
    metrics: list[PillarMetricModel]


class FourPillarsRadarModel(BaseModel):
    """2-Plane 4-Pillar orthogonal descriptive telemetry radar (zero prescriptive wording)."""

    provenance: Literal["descriptive_telemetry"] = "descriptive_telemetry"
    as_of: str | None
    overall_state: risk.State
    regime_label: str
    pillars: list[FourPillarItemModel]
    trend_breadth: FourPillarItemModel
    vol_tail: FourPillarItemModel
    credit_funding: FourPillarItemModel
    rates_carry: FourPillarItemModel


class SlowCycleFootnoteModel(BaseModel):
    """Explicitly non-timing slow-cycle valuation footnote (Shiller CAPE & SPX ERP)."""

    provenance: Literal["slow_cycle_context"] = "slow_cycle_context"
    timing_eligible: Literal[False] = False
    disclaimer: str
    cape: float | None
    cape_as_of: str | None
    cape_percentile: float | None
    spx_erp_pct: float | None
    spx_erp_as_of: str | None


class RegimeZoneModel(BaseModel):
    start: str
    end: str
    level: risk.State
    label: str


class SpxRegimeChartModel(BaseModel):
    dates: list[str]
    spx_close: list[float]
    sma200: list[float | None]
    regime_zones: list[RegimeZoneModel]


class YieldCurveChartModel(BaseModel):
    tenors: list[str]
    today: list[float | None]
    ago_1m: list[float | None]
    ago_1y: list[float | None]
    spread_dates: list[str]
    spread_2s10s: list[float | None]
    spread_3m10s: list[float | None]


class CreditSpreadsChartModel(BaseModel):
    dates: list[str]
    hy_oas: list[float | None]
    baa10y: list[float | None]
    hy_oas_p20: list[float | None]
    hy_oas_p50: list[float | None]
    hy_oas_p80: list[float | None]


class FedBalanceSheetChartModel(BaseModel):
    """Standalone honest H.4.1 components in $T alongside SPX (zero synthetic liquidity index)."""

    dates: list[str]
    walcl_t: list[float | None]
    wresbal_t: list[float | None]
    wdtgal_t: list[float | None]
    rrpontsyd_t: list[float | None]
    spx_close: list[float | None]


class CrossAssetRowModel(BaseModel):
    symbol: str
    name: str
    asset_class: market.CrossAssetClass
    price: float | None
    ret_1w: float | None
    ret_1m: float | None
    ret_3m: float | None
    ret_1y: float | None
    tsmom_126: float | None
    ann_vol: float | None
    ewma_vol: float | None
    garch_vol: float | None
    max_dd_1y: float | None
    vol_regime: rs.VolRegime


class _CrossAsset36Cache(BaseModel):
    rows: list[CrossAssetRowModel]


class MacroChartsResponse(BaseModel):
    range: market.MacroChartRange
    as_of: str | None
    spx_regime: SpxRegimeChartModel
    yield_curve: YieldCurveChartModel
    credit_spreads: CreditSpreadsChartModel
    fed_balance_sheet: FedBalanceSheetChartModel
    cross_asset_36: list[CrossAssetRowModel]


class VolRegimeZoneModel(BaseModel):
    start: str
    end: str
    regime: rs.VolRegime
    label: str


class MacroVolDrilldownResponse(BaseModel):
    symbol: str
    as_of: str | None
    window: int
    dates: list[str]
    ewma_vol_pct: list[float | None]
    rv21_vol_pct: list[float | None]
    garch_latest_pct: float | None
    regime_zones: list[VolRegimeZoneModel]


class IndexStructureKeyLevelsModel(BaseModel):
    close: float | None = None
    sma20: float | None = None
    sma50: float | None = None
    sma200: float | None = None
    high_52w: float | None = None
    low_52w: float | None = None


class IndexStructureSeriesModel(BaseModel):
    symbol: Literal["SPY", "QQQ"]
    label: str
    as_of: str | None = None
    dates: list[str] = Field(default_factory=list)
    closes: list[float] = Field(default_factory=list)
    sma20: list[float | None] = Field(default_factory=list)
    sma50: list[float | None] = Field(default_factory=list)
    sma200: list[float | None] = Field(default_factory=list)
    key_levels: IndexStructureKeyLevelsModel = Field(default_factory=IndexStructureKeyLevelsModel)


class BreadthExtremeSpanModel(BaseModel):
    start: str
    end: str
    kind: Literal["overbought_gt80", "oversold_lt20"]
    label: str
    peak_pct: float


class SpyQqqStructureModel(BaseModel):
    spy: IndexStructureSeriesModel
    qqq: IndexStructureSeriesModel
    breadth_extreme_spans: list[BreadthExtremeSpanModel] = Field(default_factory=list)


class MarketScreen(BaseModel):
    as_of: str | None
    risk_version: str
    today: Today
    summary: Summary
    four_pillars: FourPillarsRadarModel | None = None
    slow_cycle_footnote: SlowCycleFootnoteModel | None = None
    trend_benchmarks: list[TrendBenchmark] = Field(default_factory=list)
    spy_qqq_structure: SpyQqqStructureModel | None = None
    plumbing: PlumbingSummaryModel
    event_prompts: list[EventPrompt] = Field(default_factory=list)
    groups: list[Group]
    sectors: list[SectorCell]
    charts: list[MiniChart]
    positioning: Positioning


@dataclass(frozen=True)
class Reading:
    key: str
    label: str
    load: Callable[["Loader"], Series]
    note: str
    risk_off: Direction | None = None
    unit: Unit = ""
    mode: ChangeMode = "pct"
    cadence: Cadence = "daily"
    rule: risk.Rule | None = None
    channel: Channel | None = None


class Loader:
    """Caches closes and FRED series for one request."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn, self.cache = conn, {}

    def preload_bars(self, symbols: list[str]) -> None:
        missing = [s for s in dict.fromkeys(symbols) if s not in self.cache]
        if missing:
            self.cache.update(store.batch_closes(self.conn, missing))
        else:
            pass

    def bars(self, symbol: str) -> Series:
        if symbol not in self.cache:
            self.cache[symbol] = store.get_closes(self.conn, symbol)
        else:
            pass
        return self.cache[symbol]

    def fred(self, key: str) -> Series:
        if ("fred", key) not in self.cache:
            self.cache[("fred", key)] = store.get_series(self.conn, key)
        else:
            pass
        return self.cache[("fred", key)]


def bars(symbol: str) -> Callable[[Loader], Series]:
    return lambda x: x.bars(symbol)


def fred(key: str) -> Callable[[Loader], Series]:
    return lambda x: x.fred(key)


def scaled(series: Series, factor: float) -> Series:
    return [(d, v * factor) for d, v in series]


def curve(short: Callable[[Loader], Series]) -> Callable[[Loader], Series]:
    return lambda x: market.spread(x.bars("US10Y"), short(x))


def _vix3m(loader: Loader) -> Series:
    """Prefer official CBOE_VIX3M (T+0) when populated and at least as fresh as FRED VIX3M."""
    cboe_pts = loader.fred("CBOE_VIX3M")
    fred_pts = loader.fred("VIX3M")
    if cboe_pts and (not fred_pts or cboe_pts[-1][0] >= fred_pts[-1][0]):
        return cboe_pts
    else:
        return fred_pts


GROUPS: list[tuple[str, str, list[Reading]]] = [
    (
        "equity",
        "股市",
        [
            Reading(
                "SPX",
                "标普500",
                bars("SPX"),
                "下跌偏避险；跌破 50 / 200 日线计入趋势渠道",
                "down",
                rule=risk.spx_trend,
                channel="trend",
            ),
            Reading("NDX", "纳斯达克100", bars("NDX"), "下跌偏避险", "down"),
            Reading("DJI", "道琼斯", bars("DJI"), "下跌偏避险", "down"),
            Reading("RUT", "罗素2000", bars("RUT"), "下跌偏避险", "down"),
            Reading("IWM", "IWM", bars("IWM"), "下跌偏避险", "down"),
            Reading("RSP", "标普等权", bars("RSP"), "下跌：等权一篮子走弱", "down"),
        ],
    ),
    (
        "sentiment",
        "情绪",
        [
            Reading(
                "VIX",
                "VIX",
                bars("VIX"),
                "上升：股市波动加大",
                "up",
                rule=risk.vix,
                channel="volatility",
            ),
            Reading(
                "VIX_RATIO",
                "VIX ÷ VIX3M",
                lambda x: market.ratio(x.bars("VIX"), _vix3m(x)),
                risk.VIX_TERM_INVERSION_READING_NOTE,
                "up",
                mode="diff",
                rule=risk.vix_ratio,
                channel="volatility",
            ),
            Reading(
                "RUT_NDX",
                "罗素2000 ÷ 纳斯达克100 ×100",
                lambda x: scaled(market.ratio(x.bars("RUT"), x.bars("NDX")), 100),
                "下降：小盘跟不上大型科技股，上涨不够广",
                "down",
            ),
        ],
    ),
    (
        "liquidity",
        "流动性",
        [
            Reading(
                "NFCI",
                "金融条件",
                fred("NFCI"),
                "芝加哥联储周度指数。上升：条件更紧，流动性更差",
                "up",
                mode="diff",
                cadence="weekly",
            ),
            Reading("DXY", "美元指数", bars("DXY"), "上升：全球美元流动性收紧", "up"),
            Reading(
                "USDJPY",
                "美元兑日元",
                bars("USDJPY"),
                "一周快速下跌（日元急升）：融资流动性骤紧",
                "down",
                rule=risk.usdjpy,
            ),
        ],
    ),
    (
        "risk",
        "风险",
        [
            Reading(
                "MOVE",
                "MOVE 美债波动率",
                bars("MOVE"),
                "上升：美债波动加大",
                "up",
                rule=risk.move,
                channel="volatility",
            ),
            Reading(
                "HY_OAS",
                "高收益债利差",
                fred("HY_OAS"),
                f"上升：信用压力加大（{risk.SYNC_STRESS_CAVEAT}）",
                "up",
                unit="%",
                mode="diff",
                rule=risk.hy_oas,
                channel="credit",
            ),
            Reading(
                "HYG_IEF",
                "HYG ÷ IEF",
                lambda x: market.ratio(x.bars("HYG"), x.bars("IEF")),
                f"下降：资金从高收益债转向美债（{risk.SYNC_STRESS_CAVEAT}）",
                "down",
                rule=risk.hyg_ief,
                channel="credit",
            ),
            Reading(
                "REAL10Y",
                "10年实际利率",
                fred("REAL10Y"),
                "上升：风险溢价和估值压力加大",
                "up",
                unit="%",
                mode="diff",
            ),
        ],
    ),
    (
        "rates",
        "利率",
        [
            Reading("US3M", "3个月美债", bars("US3M"), "无固定方向", unit="%", mode="diff"),
            Reading(
                "US2Y", "2年美债", fred("US2Y"), "反映对美联储政策的预期", unit="%", mode="diff"
            ),
            Reading("US10Y", "10年美债", bars("US10Y"), "无固定方向", unit="%", mode="diff"),
            Reading("US30Y", "30年美债", bars("US30Y"), "无固定方向", unit="%", mode="diff"),
            Reading(
                "CURVE",
                "10年 − 3个月",
                curve(lambda x: x.bars("US3M")),
                "小于 0 为倒挂",
                unit="pp",
                mode="diff",
            ),
            Reading(
                "CURVE_2Y",
                "10年 − 2年",
                curve(lambda x: x.fred("US2Y")),
                "小于 0 为倒挂",
                unit="pp",
                mode="diff",
            ),
        ],
    ),
    (
        "commodities",
        "商品",
        [
            Reading("GOLD", "黄金", bars("GOLD"), "无固定方向"),
            Reading("SILVER", "白银", bars("SILVER"), "无固定方向"),
            Reading("COPPER", "铜", bars("COPPER"), "下跌：经济预期转弱", "down"),
            Reading("WTI", "WTI 原油", bars("WTI"), "无固定方向"),
            Reading(
                "COPPER_GOLD",
                "铜金比 ×1000",
                lambda x: scaled(market.ratio(x.bars("COPPER"), x.bars("GOLD")), 1000),
                "下降：避险需求压过增长预期",
                "down",
            ),
        ],
    ),
]

SECTORS = [(s, label) for s, label, _ in TRACKED if s.startswith("XL")]


def _card(reading: Reading, series: Series, history: risk.History | None) -> Card:
    state, since = risk.run(history) if history is not None else (None, None)
    t = market.trend(series, reading.mode)
    short, medium, long = (1, 4, 13) if reading.cadence == "weekly" else (1, 5, 21)
    return Card(
        key=reading.key,
        label=reading.label,
        note=reading.note,
        risk_off=reading.risk_off,
        unit=reading.unit,
        value=series[-1][1] if series else None,
        as_of=series[-1][0] if series else None,
        change_mode=reading.mode,
        cadence=reading.cadence,
        change_1d=market.change(series, short, reading.mode),
        change_1w=market.change(series, medium, reading.mode),
        change_1m=market.change(series, long, reading.mode),
        sparkline=market.sparkline(series),
        state=state,
        state_since=since,
        trend=TrendRow(label=t.label, vs_ma50=t.vs_ma50, vs_ma200=t.vs_ma200, drawdown=t.drawdown),
    )


def _summary(
    readings: list[Reading],
    histories: dict[str, risk.History],
    calendar: list[str],
    spx: Series,
) -> Summary:
    members = {ch: [r.key for r in readings if r.channel == ch] for ch in CHANNEL_TITLES}
    a = risk.assess({k: histories[k] for keys in members.values() for k in keys}, members, calendar)
    labels = {r.key: r.label for r in readings}
    channels = [
        ChannelState(
            key=ch,
            title=title,
            state=a.today.channels[ch] if a.today else "unknown",
            readings=[labels[k] for k in members[ch]],
        )
        for ch, title in CHANNEL_TITLES.items()
    ]
    conclusion = a.today.conclusion if a.today else risk.UNKNOWN
    changes: list[StateChange] = []
    if a.today and a.previous:
        # Every reading with a rule, including those outside the three channels (USDJPY).
        for r in readings:
            if r.rule is None:
                continue
            else:
                pass
            before = risk.as_of(histories[r.key], [a.previous.date])[0]
            after = risk.as_of(histories[r.key], [a.today.date])[0]
            if before != after:
                changes.append(StateChange(label=r.label, before=before, after=after))
            else:
                pass
    else:
        pass
    days = risk.replay(histories, members, calendar)
    studied_21 = risk.forward_stats(days, spx, 21)
    studied_63 = risk.forward_stats(days, spx, 63)
    ep_21_map = risk.episode_forward_stats(days, spx, 21)
    ep_63_map = risk.episode_forward_stats(days, spx, 63)
    sample = studied_21.get(conclusion.key)
    longer = studied_63.get(conclusion.key)
    ep_21 = ep_21_map.get(conclusion.key)
    ep_63 = ep_63_map.get(conclusion.key)
    return Summary(
        conclusion=Conclusion(
            key=conclusion.key,
            name=conclusion.name,
            level=conclusion.level,
            note=conclusion.note,
            since=a.since,
            duration_days=a.duration_days,
        ),
        previous_conclusion=a.previous.conclusion.name if a.previous else None,
        channels=channels,
        previous_date=a.previous.date if a.previous else None,
        changes=changes,
        sample_21=None if sample is None else sample[0],
        median_return_21=None if sample is None else sample[1] * 100,
        median_drawdown_21=None if sample is None else sample[2] * 100,
        sample_63=None if longer is None else longer[0],
        median_return_63=None if longer is None else longer[1] * 100,
        median_drawdown_63=None if longer is None else longer[2] * 100,
        episode_stats_21=_episode_model(ep_21),
        episode_stats_63=_episode_model(ep_63),
    )


def _episode_model(stat: risk.EpisodeForwardStats | None) -> EpisodeHorizonStats | None:
    if stat is None:
        return None
    else:
        return EpisodeHorizonStats(
            horizon_days=stat.horizon_days,
            episodes=stat.episodes,
            median_return_pct=stat.median_return_pct,
            unconditional_median_return_pct=stat.unconditional_median_return_pct,
            excess_median_return_pp=stat.excess_median_return_pp,
            median_drawdown_pct=stat.median_drawdown_pct,
            unconditional_median_drawdown_pct=stat.unconditional_median_drawdown_pct,
            excess_median_drawdown_pp=stat.excess_median_drawdown_pp,
            same_sign_rate_pct=stat.same_sign_rate_pct,
            status=stat.status,
        )


FUTURES = tuple((symbol, label) for symbol, (_, label) in cftc.CONTRACTS.items())


def _positioning(conn: sqlite3.Connection) -> Positioning:
    rows = []
    for symbol, label in FUTURES:
        stored = store.cot_rows(conn, symbol)
        nets = [(day, positioning.net_position(long, short)) for day, long, short in stored]
        rank = positioning.percentile(nets)
        rows.append(
            CotRow(
                symbol=symbol,
                label=label,
                net=None if not nets else nets[-1][1],
                percentile=rank,
                crowd=positioning.crowd(rank),
                as_of=None if not nets else nets[-1][0],
            )
        )
    return Positioning(
        note="CFTC 官方周度非商业持仓（周二持仓、周五公布 → 下周一交易日可用，仅作现状描述）",
        rows=rows,
    )


def _points(series: Series, n: int = YEAR) -> list[Point]:
    return [Point(time=d, value=v) for d, v in series[-n:]]


def _number(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _charts(x: Loader, by_key: dict[str, Card], series: dict[str, Series]) -> list[MiniChart]:
    spx = x.bars("SPX")
    spx_trend = by_key["SPX"].trend
    hyg_ief = series["HYG_IEF"]
    hyg_ief_change = market.change(hyg_ief, 21, "pct")
    return [
        MiniChart(
            key="spx",
            title="标普500 与 200 日均线",
            lines=[
                Line(name="SPX", scale="right", points=_points(spx)),
                Line(
                    name="200 日均线",
                    scale="right",
                    points=_points(market.moving_average(spx, 200)),
                ),
            ],
            note=(
                f"相对 50 日线 {_number(spx_trend.vs_ma50)}%，"
                f"相对 200 日线 {_number(spx_trend.vs_ma200)}%"
            ),
        ),
        MiniChart(
            key="vix",
            title="VIX 与 VIX ÷ VIX3M",
            lines=[
                Line(name="VIX", scale="left", points=_points(x.bars("VIX"))),
                Line(name="VIX ÷ VIX3M", scale="right", points=_points(series["VIX_RATIO"])),
            ],
            note=(
                f"VIX {_number(by_key['VIX'].value)}，"
                f"期限结构比值 {_number(by_key['VIX_RATIO'].value)}"
                f"（大于 1 为倒挂：{risk.VIX_TERM_INVERSION_SUMMARY}）"
            ),
        ),
        MiniChart(
            key="curve",
            title="收益率曲线",
            lines=[
                Line(name="10年 − 3个月", scale="right", points=_points(series["CURVE"], 2 * YEAR)),
                Line(
                    name="10年 − 2年", scale="right", points=_points(series["CURVE_2Y"], 2 * YEAR)
                ),
            ],
            note=(
                f"10年 − 3个月 {_number(by_key['CURVE'].value)} 个百分点，"
                f"10年 − 2年 {_number(by_key['CURVE_2Y'].value)} 个百分点（小于 0 为倒挂）"
            ),
        ),
        MiniChart(
            key="credit",
            title="标普500 与 HYG ÷ IEF",
            lines=[
                Line(name="SPX", scale="left", points=_points(spx)),
                Line(name="HYG ÷ IEF", scale="right", points=_points(hyg_ief)),
            ],
            note=(
                f"HYG ÷ IEF 近一月 {_number(hyg_ief_change)}%；信用走弱属{risk.SYNC_STRESS_CAVEAT}"
            ),
        ),
    ]


def _sentiment(vix: risk.State | None, ratio: risk.State | None) -> str:
    known = [s for s in (vix, ratio) if s not in (None, "unknown")]
    if not known:
        return "数据不足"
    else:
        pass
    if "high" in known:
        return "偏紧"
    else:
        pass
    if "alert" in known:
        return "偏警戒"
    else:
        pass
    return "平稳"


def _appetite(credit: risk.State | None) -> str:
    return {"high": "下降", "alert": "转弱", "normal": "稳定"}.get(credit or "", "数据不足")


def _concentration(excess_1m: float | None) -> str:
    """Equal-weight minus cap-weight over 21 sessions. Two points is the line for 'clear'."""
    if excess_1m is None:
        return "数据不足"
    else:
        pass
    if excess_1m <= -2:
        return "集中在权重股"
    else:
        pass
    if excess_1m >= 2:
        return "扩散到等权"
    else:
        pass
    return "无明显集中"


def _excess_card(key: str, label: str, note: str, leg: Series, spy: Series) -> Card:
    month = market.rolling_excess(leg, spy, 21)
    as_of = month[-1][0] if month else (leg[-1][0] if leg else None)
    value = month[-1][1] if month else None
    return Card(
        key=key,
        label=label,
        note=note,
        risk_off="down",
        unit="%",
        value=value,
        as_of=as_of,
        change_mode="pct",
        change_1d=_last(market.rolling_excess(leg, spy, 1)),
        change_1w=_last(market.rolling_excess(leg, spy, 5)),
        change_1m=value,
        sparkline=market.sparkline(month),
        state=None,
        state_since=None,
        trend=TrendRow(label="—", vs_ma50=None, vs_ma200=None, drawdown=None),
    )


def _member_cards(
    conn: sqlite3.Connection,
    *,
    spx_members: list[str] | None = None,
    preloaded_bars: dict[str, list] | None = None,
) -> list[Card]:
    """One read of the last 200 closes, reused for the 200-day and 60-day shares."""
    symbols = spx_members if spx_members is not None else _spx_members()
    if preloaded_bars is not None:
        groups = [
            [b.close for b in reversed(preloaded_bars[sym])]
            for sym in symbols
            if preloaded_bars.get(sym)
        ]
    else:
        groups = list(store.recent_closes(conn, symbols, 200).values()) if symbols else []
    return [
        _member_breadth(groups, symbols, 200, "SPX_ABOVE_200", "站上 200 日线"),
        _member_breadth(groups, symbols, 60, "SPX_ABOVE_60", "站上 60 日线"),
    ]


def _member_breadth(
    groups: list[list[float]], symbols: list[str], window: int, key: str, label: str
) -> Card:
    value, known = market.share_above_mean(groups, window)
    return Card(
        key=key,
        label=label,
        note=f"标普成分收盘高于自身 {window} 日均线的比例。计入 {known}/{len(symbols)} 只",
        risk_off="down",
        unit="%",
        value=value,
        as_of=None,
        change_mode="pct",
        change_1d=None,
        change_1w=None,
        change_1m=None,
        sparkline=[],
        state=None,
        state_since=None,
        trend=TrendRow(label="—", vs_ma50=None, vs_ma200=None, drawdown=None),
    )


def _spx_members() -> list[str]:
    path = Path(__file__).resolve().parents[1] / "data" / "spx_members.json"
    if not path.is_file():
        return []
    else:
        pass
    loaded = json.loads(path.read_text())
    return [symbol for symbol in loaded if isinstance(symbol, str)]


def _breadth_card(members: list[Series], as_of: str | None) -> Card:
    week = market.share_up([market.change(s, 5, "pct") for s in members])
    return Card(
        key="XL_BREADTH",
        label="板块扩散",
        note="近一周收涨的 XL 板块占比。偏低：上涨集中在少数板块",
        risk_off="down",
        unit="%",
        value=week,
        as_of=as_of,
        change_mode="pct",
        change_1d=None,
        change_1w=None,
        change_1m=None,
        sparkline=[],
        state=None,
        state_since=None,
        trend=TrendRow(label="—", vs_ma50=None, vs_ma200=None, drawdown=None),
    )


def _last(series: Series) -> float | None:
    return series[-1][1] if series else None


def _today(conclusion: Conclusion, by_key: dict[str, Card], channels: list[ChannelState]) -> Today:
    credit = next((c.state for c in channels if c.key == "credit"), None)
    excess = by_key["RSP_EXCESS"].change_1m if "RSP_EXCESS" in by_key else None
    return Today(
        environment=Environment(
            conclusion=conclusion.name,
            level=conclusion.level,
            stance=STANCE_BY_CONCLUSION.get(conclusion.key),
            sentiment=_sentiment(by_key["VIX"].state, by_key["VIX_RATIO"].state),
            appetite=_appetite(credit),
            concentration=_concentration(excess),
        )
    )


TREND_BENCHMARKS: tuple[tuple[Literal["SPY", "QQQ"], str], ...] = (
    ("SPY", "标普500 ETF"),
    ("QQQ", "纳指100 ETF"),
)


def _trend_benchmarks(x: Loader, as_of: str | None) -> list[TrendBenchmark]:
    """Compute SPY and QQQ position vs 200DMA using the exact same domain helper as breadth."""
    out: list[TrendBenchmark] = []
    for sym, label in TREND_BENCHMARKS:
        series = x.bars(sym)
        snap = breadth.index_snapshot(sym, label, series, as_of=as_of)
        pts = volatility.truncate(series, as_of)
        if len(pts) >= breadth.MA200_WINDOW:
            ma200 = sum(v for _, v in pts[-breadth.MA200_WINDOW :]) / breadth.MA200_WINDOW
            above: bool | None = pts[-1][1] >= ma200 if ma200 > 0 else None
        else:
            above = None
        out.append(
            TrendBenchmark(
                symbol=sym,
                label=label,
                as_of=snap.as_of,
                close=snap.close,
                vs_ma200=snap.vs_ma200,
                above_ma200=above,
            )
        )
    return out


def _skew(loader: Loader) -> Series:
    """Prefer official CBOE_SKEW (T+0) when populated and at least as fresh as SKEW."""
    cboe_pts = loader.fred("CBOE_SKEW")
    fallback_pts = loader.fred("SKEW")
    if cboe_pts and (not fallback_pts or cboe_pts[-1][0] >= fallback_pts[-1][0]):
        return cboe_pts
    else:
        return fallback_pts


def _pillar_to_model(p: market.PillarReading) -> FourPillarItemModel:
    return FourPillarItemModel(
        key=p.key,
        title=p.title,
        state=p.state,
        state_label=p.state_label,
        summary=p.summary,
        metrics=[
            PillarMetricModel(
                key=m.key,
                label=m.label,
                value=m.value,
                unit=m.unit,
                as_of=m.as_of,
                state=m.state,
                detail=m.detail,
            )
            for m in p.metrics
        ],
    )


def _build_four_pillars(
    conn: sqlite3.Connection,
    x: Loader,
    plumbing_summary: PlumbingSummaryModel,
    as_of: str | None,
    *,
    spx_members: list[str] | None = None,
    preloaded_bars: dict[str, list] | None = None,
) -> FourPillarsRadarModel:
    members = spx_members if spx_members is not None else _spx_members()
    if as_of is not None and members:
        if preloaded_bars is not None:
            bars_by_sym: dict[str, list] = {}
            refetch: list[str] = []
            for sym in members:
                bs = preloaded_bars.get(sym, [])
                if bs and bs[-1].date > as_of:
                    refetch.append(sym)
                else:
                    bars_by_sym[sym] = bs
            if refetch:
                bars_by_sym.update(
                    store.recent_bars(conn, refetch, limit=breadth.MA200_WINDOW, as_of=as_of)
                )
            else:
                pass
        else:
            bars_by_sym = store.recent_bars(conn, members, limit=breadth.MA200_WINDOW, as_of=as_of)
        internal = breadth.compute_internal_breadth(members, bars_by_sym, as_of)
        above_ma50 = internal.above_ma50_pct
        above_ma200 = internal.above_ma200_pct
        breadth_day = internal.as_of if internal.coverage.gate_passed else None
    else:
        above_ma50 = None
        above_ma200 = None
        breadth_day = None

    snap = market.evaluate_four_pillars(
        as_of=as_of,
        spx=x.bars("SPX"),
        spy=x.bars("SPY"),
        qqq=x.bars("QQQ"),
        rsp=x.bars("RSP"),
        vix=x.bars("VIX"),
        vix3m=_vix3m(x),
        skew=_skew(x),
        hy_oas=x.fred("HY_OAS"),
        baa10y=x.fred("BAA10Y"),
        hyg_ief=market.ratio(x.bars("HYG"), x.bars("IEF")),
        us10y=x.bars("US10Y"),
        real10y=x.fred("REAL10Y"),
        move=x.bars("MOVE"),
        usdjpy=x.bars("USDJPY"),
        above_ma50_pct=above_ma50,
        above_ma200_pct=above_ma200,
        breadth_as_of=breadth_day,
        sofr_iorb_5d_median_bp=plumbing_summary.sofr_iorb_5d_median_bp,
        sofr_as_of=plumbing_summary.obs_dates.get("SOFR_IORB_BP"),
        funding_state=plumbing_summary.funding_state,
    )
    tb = _pillar_to_model(snap.trend_breadth)
    vt = _pillar_to_model(snap.vol_tail)
    cf = _pillar_to_model(snap.credit_funding)
    rc = _pillar_to_model(snap.rates_carry)
    return FourPillarsRadarModel(
        provenance=snap.provenance,
        as_of=snap.as_of,
        overall_state=snap.overall_state,
        regime_label=snap.regime_label,
        pillars=[tb, vt, cf, rc],
        trend_breadth=tb,
        vol_tail=vt,
        credit_funding=cf,
        rates_carry=rc,
    )


def _build_slow_cycle_footnote(x: Loader, as_of: str | None) -> SlowCycleFootnoteModel:
    snap = market.build_slow_cycle_footnote(
        x.fred(shiller_data.SERIES_KEY),
        x.fred("REAL10Y"),
        as_of=as_of,
    )
    return SlowCycleFootnoteModel(
        provenance=snap.provenance,
        timing_eligible=snap.timing_eligible,
        disclaimer=snap.disclaimer,
        cape=snap.cape,
        cape_as_of=snap.cape_as_of,
        cape_percentile=snap.cape_percentile,
        spx_erp_pct=snap.spx_erp_pct,
        spx_erp_as_of=snap.spx_erp_as_of,
    )


def _rolling_sma_values(values: list[float], window: int) -> list[float | None]:
    """Causal simple moving average aligned 1:1 with `values` (`None` before `window` bars)."""
    out: list[float | None] = []
    running = 0.0
    for idx, val in enumerate(values):
        running += val
        if idx >= window:
            running -= values[idx - window]
        else:
            pass
        if idx >= window - 1:
            out.append(round(running / float(window), 4))
        else:
            out.append(None)
    return out


def _build_index_structure_series(
    symbol: Literal["SPY", "QQQ"],
    label: str,
    raw_series: Series,
    as_of: str | None,
) -> IndexStructureSeriesModel:
    pts = [
        (d[:10], float(v))
        for d, v in volatility.truncate(raw_series, as_of)
        if math.isfinite(v) and v > 0.0
    ]
    if not pts:
        return IndexStructureSeriesModel(symbol=symbol, label=label)
    else:
        pass
    all_dates = [d for d, _ in pts]
    all_closes = [v for _, v in pts]
    sma20_all = _rolling_sma_values(all_closes, 20)
    sma50_all = _rolling_sma_values(all_closes, 50)
    sma200_all = _rolling_sma_values(all_closes, 200)

    tail_dates = all_dates[-YEAR:]
    tail_closes = [round(v, 4) for v in all_closes[-YEAR:]]
    tail_sma20 = sma20_all[-YEAR:]
    tail_sma50 = sma50_all[-YEAR:]
    tail_sma200 = sma200_all[-YEAR:]

    levels = IndexStructureKeyLevelsModel(
        close=tail_closes[-1] if tail_closes else None,
        sma20=tail_sma20[-1] if tail_sma20 else None,
        sma50=tail_sma50[-1] if tail_sma50 else None,
        sma200=tail_sma200[-1] if tail_sma200 else None,
        high_52w=max(tail_closes) if tail_closes else None,
        low_52w=min(tail_closes) if tail_closes else None,
    )
    return IndexStructureSeriesModel(
        symbol=symbol,
        label=label,
        as_of=tail_dates[-1] if tail_dates else None,
        dates=tail_dates,
        closes=tail_closes,
        sma20=tail_sma20,
        sma50=tail_sma50,
        sma200=tail_sma200,
        key_levels=levels,
    )


def _merge_breadth_extreme_spans(
    history: list[breadth.BreadthHistoryPoint],
) -> list[BreadthExtremeSpanModel]:
    spans: list[BreadthExtremeSpanModel] = []
    cur_kind: Literal["overbought_gt80", "oversold_lt20"] | None = None
    cur_start = ""
    cur_end = ""
    cur_peak = 0.0

    def _flush() -> None:
        if cur_kind is None:
            return
        else:
            pass
        lbl = "广度过热 (>80%)" if cur_kind == "overbought_gt80" else "广度超卖 (<20%)"
        spans.append(
            BreadthExtremeSpanModel(
                start=cur_start,
                end=cur_end,
                kind=cur_kind,
                label=lbl,
                peak_pct=round(cur_peak, 2),
            )
        )

    for pt in history:
        if not pt.gate_passed or pt.above_ma50_pct is None:
            _flush()
            cur_kind = None
            continue
        else:
            pass
        val = float(pt.above_ma50_pct)
        if val > 80.0:
            nxt_kind: Literal["overbought_gt80", "oversold_lt20"] | None = "overbought_gt80"
        elif val < 20.0:
            nxt_kind = "oversold_lt20"
        else:
            nxt_kind = None

        if nxt_kind is None:
            _flush()
            cur_kind = None
        elif nxt_kind != cur_kind:
            _flush()
            cur_kind = nxt_kind
            cur_start = pt.date
            cur_end = pt.date
            cur_peak = val
        else:
            cur_end = pt.date
            cur_peak = max(cur_peak, val) if nxt_kind == "overbought_gt80" else min(cur_peak, val)
    _flush()
    return spans


def _build_spy_qqq_structure(
    x: Loader,
    as_of: str | None,
    *,
    spx_members: list[str],
    spx_bars_map: dict[str, list],
) -> SpyQqqStructureModel:
    spy_struct = _build_index_structure_series("SPY", "标普500 ETF", x.bars("SPY"), as_of)
    qqq_struct = _build_index_structure_series("QQQ", "纳指100 ETF", x.bars("QQQ"), as_of)
    session_dates = spy_struct.dates
    if session_dates and spx_members and spx_bars_map:
        b_hist = breadth.compute_breadth_history(
            spx_members, spx_bars_map, session_dates, limit=YEAR
        )
        extreme_spans = _merge_breadth_extreme_spans(b_hist)
    else:
        extreme_spans = []
    return SpyQqqStructureModel(
        spy=spy_struct,
        qqq=qqq_struct,
        breadth_extreme_spans=extreme_spans,
    )


def _market_cache_key() -> str:
    return f"market:{risk.RISK_COPY_VERSION}:4p:v7"


def market_screen(conn: sqlite3.Connection) -> MarketScreen:
    return remember(conn, _market_cache_key(), lambda: _market_screen(conn))


@router.get("/api/screens/market", operation_id="getMarketScreen", response_model=MarketScreen)
def get_market_screen(request: Request, conn: ReadConn) -> Response:
    return memo.cached_response(request, conn, _market_cache_key(), lambda: _market_screen(conn))


_MARKET_PRELOAD_SYMBOLS: tuple[str, ...] = (
    "SPX",
    "NDX",
    "DJI",
    "RUT",
    "IWM",
    "RSP",
    "SPY",
    "QQQ",
    "SMH",
    "VIX",
    "DXY",
    "USDJPY",
    "MOVE",
    "HYG",
    "IEF",
    "US3M",
    "US10Y",
    "US30Y",
    "GOLD",
    "SILVER",
    "COPPER",
    "WTI",
    *(s for s, _ in SECTORS),
)


def _market_screen(conn: sqlite3.Connection) -> MarketScreen:
    x = Loader(conn)
    x.preload_bars(list(_MARKET_PRELOAD_SYMBOLS))
    spx_members = _spx_members()
    spx_bar_limit = breadth.HISTORY_DAYS + breadth.MA50_WINDOW + 10
    spx_bars_map = store.recent_bars(conn, spx_members, limit=spx_bar_limit) if spx_members else {}
    readings = [r for _, _, rs in GROUPS for r in rs]
    series = {r.key: r.load(x) for r in readings}
    histories = {r.key: risk.history(r.rule, series[r.key]) for r in readings if r.rule}
    groups = [
        Group(
            key=key,
            title=title,
            cards=[_card(r, series[r.key], histories.get(r.key)) for r in rs],
        )
        for key, title, rs in GROUPS
    ]
    by_key = {c.key: c for g in groups for c in g.cards}
    after_sentiment = next(i for i, g in enumerate(groups) if g.key == "sentiment") + 1
    groups.insert(
        after_sentiment,
        Group(
            key="concentration",
            title="集中度",
            cards=[
                _excess_card(
                    "RSP_EXCESS",
                    "等权相对标普",
                    "负值：等权跑输标普。只说明大票和其余股票不一样，看不出是科技还是工业",
                    x.bars("RSP"),
                    x.bars("SPY"),
                ),
                _excess_card(
                    "SMH_EXCESS",
                    "半导体相对标普",
                    "近 21 日。正值：这段偏差来自半导体",
                    x.bars("SMH"),
                    x.bars("SPY"),
                ),
                _excess_card(
                    "XLK_EXCESS",
                    "科技相对标普",
                    "近 21 日。正值：这段偏差来自科技",
                    x.bars("XLK"),
                    x.bars("SPY"),
                ),
                _excess_card(
                    "XLI_EXCESS",
                    "工业相对标普",
                    "近 21 日。正值：这段偏差来自工业，不是科技",
                    x.bars("XLI"),
                    x.bars("SPY"),
                ),
                _excess_card(
                    "DJI_EXCESS",
                    "道指相对标普",
                    "近 21 日。正值：这段偏差来自道指里的蓝筹",
                    x.bars("DJI"),
                    x.bars("SPY"),
                ),
                _breadth_card([x.bars(s) for s, _ in SECTORS], by_key["SPX"].as_of),
                *_member_cards(conn, spx_members=spx_members, preloaded_bars=spx_bars_map),
            ],
        ),
    )
    by_key = {c.key: c for g in groups for c in g.cards}
    calendar = [d for d, _ in x.bars("SPX")]
    sectors = [
        SectorCell(
            symbol=s,
            label=label,
            change_1w=market.change(x.bars(s), 5, "pct"),
            change_1m=market.change(x.bars(s), 21, "pct"),
        )
        for s, label in SECTORS
    ]
    summary = _summary(readings, histories, calendar, x.bars("SPX"))
    screen_as_of = by_key["SPX"].as_of
    plumbing_summary = load_plumbing_summary(conn, screen_as_of)
    return MarketScreen(
        as_of=screen_as_of,
        risk_version=risk.RISK_VERSION,
        today=_today(summary.conclusion, by_key, summary.channels),
        summary=summary,
        four_pillars=_build_four_pillars(
            conn,
            x,
            plumbing_summary,
            screen_as_of,
            spx_members=spx_members,
            preloaded_bars=spx_bars_map,
        ),
        slow_cycle_footnote=_build_slow_cycle_footnote(x, screen_as_of),
        trend_benchmarks=_trend_benchmarks(x, screen_as_of),
        spy_qqq_structure=_build_spy_qqq_structure(
            x,
            screen_as_of,
            spx_members=spx_members,
            spx_bars_map=spx_bars_map,
        ),
        plumbing=plumbing_summary,
        event_prompts=evaluate_published_prompts(conn, screen_as_of),
        groups=groups,
        sectors=sectors,
        charts=_charts(x, by_key, series),
        positioning=_positioning(conn),
    )


def _opt_round(val: float | None, digits: int) -> float | None:
    if val is None or isinstance(val, bool) or not math.isfinite(val):
        return None
    else:
        return round(float(val), digits)


def _validate_symbol(raw: str) -> str:
    cleaned = raw.strip().upper()
    if not cleaned or not _SYMBOL_RE.match(cleaned):
        raise HTTPException(status_code=422, detail=f"无效标的代码 {raw!r}")
    else:
        return cleaned


def _sample_ann_vol_pct(returns: list[float]) -> float | None:
    if len(returns) < 20:
        return None
    else:
        pass
    n = len(returns)
    mean = math.fsum(returns) / float(n)
    var = math.fsum((r - mean) * (r - mean) for r in returns) / float(n - 1)
    if not math.isfinite(var) or var < 0.0:
        return None
    else:
        return round(math.sqrt(var) * math.sqrt(float(YEAR)) * 100.0, 2)


def _build_cross_asset_36(conn: sqlite3.Connection, as_of: str | None) -> list[CrossAssetRowModel]:
    symbols = [sym for sym, _ in market.CROSS_ASSET_36_SPEC]
    bars_map = store.recent_bars(conn, symbols, limit=800, as_of=as_of)
    rows: list[CrossAssetRowModel] = []
    for sym, asset_class in market.CROSS_ASSET_36_SPEC:
        raw_bars = [b for b in bars_map.get(sym, ()) if math.isfinite(b.close) and b.close > 0.0]
        if not raw_bars:
            continue
        else:
            pass
        series: Series = [(b.date, b.close) for b in raw_bars]
        closes = [b.close for b in raw_bars]
        rets = [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes))]
        r_tail = rets[-756:]

        ann_vol = _sample_ann_vol_pct(rets[-YEAR:])
        if len(r_tail) >= 20:
            ewma_seq = qm.compute_causal_ewma_vol(r_tail, lam=0.94, seed_window=20)
            latest_ewma = next((v for v in reversed(ewma_seq) if v is not None), None)
            ewma_vol = _opt_round(latest_ewma, 2)
        else:
            ewma_vol = None

        # Hot UI path: skip slow 3-start SLSQP GARCH(1,1) MLE (keep nullable field for compat;
        # full GARCH MLE remains intact in `monte_carlo.py` garch_fhs and `tb math vol`).
        garch_vol: float | None = None

        if len(r_tail) >= 42:
            eff_min = min(rs.DEFAULT_MIN_OBS, max(20, len(r_tail) // 4))
            eff_win = max(eff_min, min(rs.DEFAULT_ROLLING_WINDOW, len(r_tail)))
            cls = rs.classify_causal_vol_regimes(
                regime_basis="asset_rv_percentile",
                returns=r_tail,
                rolling_window=eff_win,
                min_obs=eff_min,
            )
            vol_reg: rs.VolRegime = cls.regimes[-1] if cls.valid and cls.regimes else "unknown"
        else:
            vol_reg = "unknown"

        inst = store.instrument(conn, sym)
        display_name = TRACKED_LABELS.get(sym) or (
            str(inst["name"]) if inst and inst["name"] else sym
        )
        rows.append(
            CrossAssetRowModel(
                symbol=sym,
                name=display_name,
                asset_class=asset_class,
                price=round(closes[-1], 4),
                ret_1w=_opt_round(market.change(series, 5, "pct"), 2),
                ret_1m=_opt_round(market.change(series, 21, "pct"), 2),
                ret_3m=_opt_round(market.change(series, 63, "pct"), 2),
                ret_1y=_opt_round(market.change(series, YEAR, "pct"), 2),
                tsmom_126=_opt_round(market.change(series, 126, "pct"), 2),
                ann_vol=ann_vol,
                ewma_vol=ewma_vol,
                garch_vol=garch_vol,
                max_dd_1y=market.max_drawdown_pct(closes[-YEAR:]),
                vol_regime=vol_reg,
            )
        )
    return rows


def _macro_charts_cache_key(chart_range: market.MacroChartRange, as_of: str | None) -> str:
    if as_of is None:
        return f"macro-charts:r={chart_range}"
    else:
        return f"macro-charts:r={chart_range}:as_of={as_of[:10]}"


def _build_macro_charts_uncached(
    conn: sqlite3.Connection,
    *,
    chart_range: market.MacroChartRange = "5Y",
    as_of: str | None = None,
) -> MacroChartsResponse:
    """Build multi-year causal macro charts & 36-ETF cross-asset scoreboard."""
    x = Loader(conn)
    x.preload_bars(["SPX", "VIX", "US3M", "US5Y", "US10Y", "US30Y"])
    spx = x.bars("SPX")
    if as_of is not None:
        eff_as_of: str | None = as_of[:10]
    elif spx:
        eff_as_of = spx[-1][0]
    else:
        hy_tmp = x.fred("HY_OAS")
        eff_as_of = hy_tmp[-1][0] if hy_tmp else None

    start_date = market.range_start_date(eff_as_of, chart_range)
    vix = x.bars("VIX")
    vix_ratio = market.ratio(vix, _vix3m(x))
    hy_oas = x.fred("HY_OAS")
    baa10y = x.fred("BAA10Y")

    spx_reg = market.build_spx_regime_series(
        spx,
        vix=vix,
        hy_oas=hy_oas,
        baa10y=baa10y,
        vix_ratio=vix_ratio,
        as_of=eff_as_of,
        start_date=start_date,
    )
    us5y = x.bars("US5Y") or x.fred("US5Y") or x.fred("DGS5")
    yc = market.build_yield_curve_snapshot(
        us3m=x.bars("US3M"),
        us2y=x.fred("US2Y"),
        us5y=us5y,
        us10y=x.bars("US10Y"),
        us30y=x.bars("US30Y"),
        as_of=eff_as_of,
        start_date=start_date,
    )
    cs = market.build_credit_spreads_series(
        hy_oas=hy_oas,
        baa10y=baa10y,
        as_of=eff_as_of,
        start_date=start_date,
    )
    fed_bs = market.build_fed_balance_sheet_series(
        walcl=x.fred("WALCL"),
        wresbal=x.fred("WRESBAL"),
        wdtgal=x.fred("WDTGAL"),
        rrpontsyd=x.fred("RRPONTSYD"),
        spx=spx,
        as_of=eff_as_of,
        start_date=start_date,
    )
    ca36_key = f"macro-charts:ca36:{eff_as_of or 'none'}"
    cross_asset_36 = remember(
        conn, ca36_key, lambda: _CrossAsset36Cache(rows=_build_cross_asset_36(conn, eff_as_of))
    ).rows

    return MacroChartsResponse(
        range=chart_range,
        as_of=eff_as_of,
        spx_regime=SpxRegimeChartModel(
            dates=list(spx_reg.dates),
            spx_close=list(spx_reg.spx_close),
            sma200=list(spx_reg.sma200),
            regime_zones=[
                RegimeZoneModel(start=z.start, end=z.end, level=z.level, label=z.label)
                for z in spx_reg.regime_zones
            ],
        ),
        yield_curve=YieldCurveChartModel(
            tenors=list(yc.tenors),
            today=list(yc.today),
            ago_1m=list(yc.ago_1m),
            ago_1y=list(yc.ago_1y),
            spread_dates=list(yc.spread_dates),
            spread_2s10s=list(yc.spread_2s10s),
            spread_3m10s=list(yc.spread_3m10s),
        ),
        credit_spreads=CreditSpreadsChartModel(
            dates=list(cs.dates),
            hy_oas=list(cs.hy_oas),
            baa10y=list(cs.baa10y),
            hy_oas_p20=list(cs.hy_oas_p20),
            hy_oas_p50=list(cs.hy_oas_p50),
            hy_oas_p80=list(cs.hy_oas_p80),
        ),
        fed_balance_sheet=FedBalanceSheetChartModel(
            dates=list(fed_bs.dates),
            walcl_t=list(fed_bs.walcl_t),
            wresbal_t=list(fed_bs.wresbal_t),
            wdtgal_t=list(fed_bs.wdtgal_t),
            rrpontsyd_t=list(fed_bs.rrpontsyd_t),
            spx_close=list(fed_bs.spx_close),
        ),
        cross_asset_36=cross_asset_36,
    )


def build_macro_charts(
    conn: sqlite3.Connection,
    *,
    chart_range: market.MacroChartRange = "5Y",
    as_of: str | None = None,
) -> MacroChartsResponse:
    """Memo-cached multi-year causal macro charts & 36-ETF cross-asset scoreboard."""
    key = _macro_charts_cache_key(chart_range, as_of)
    return remember(
        conn,
        key,
        lambda: _build_macro_charts_uncached(conn, chart_range=chart_range, as_of=as_of),
    )


def _build_macro_vol_drilldown_uncached(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    window: int = 252,
    as_of: str | None = None,
) -> MacroVolDrilldownResponse:
    """Build trailing `window`-session EWMA, 21d RV, latest single-window GARCH, & regime zones."""
    sym = _validate_symbol(symbol)
    fetch_limit = window + 760
    bars_map = store.recent_bars(conn, [sym], limit=fetch_limit, as_of=as_of)
    raw_bars = [b for b in bars_map.get(sym, ()) if math.isfinite(b.close) and b.close > 0.0]
    if len(raw_bars) < 2:
        return MacroVolDrilldownResponse(
            symbol=sym,
            as_of=raw_bars[-1].date if raw_bars else None,
            window=window,
            dates=[],
            ewma_vol_pct=[],
            rv21_vol_pct=[],
            garch_latest_pct=None,
            regime_zones=[],
        )
    else:
        pass

    ret_dates = [raw_bars[i].date for i in range(1, len(raw_bars))]
    rets = [raw_bars[i].close / raw_bars[i - 1].close - 1.0 for i in range(1, len(raw_bars))]
    ewma_full = qm.compute_causal_ewma_vol(rets, lam=0.94, seed_window=20)
    rv21_full = market.rolling_realized_vol_21d(rets, window=21)

    # Hot UI path: skip slow 3-start SLSQP GARCH(1,1) MLE (keep nullable field for compat).
    garch_latest: float | None = None

    if len(rets) >= 42:
        eff_min = min(rs.DEFAULT_MIN_OBS, max(20, len(rets) // 4))
        eff_win = max(eff_min, min(rs.DEFAULT_ROLLING_WINDOW, len(rets)))
        cls = rs.classify_causal_vol_regimes(
            regime_basis="asset_rv_percentile",
            returns=rets,
            rolling_window=eff_win,
            min_obs=eff_min,
        )
        all_regimes: tuple[rs.VolRegime, ...] = (
            cls.regimes if cls.valid else tuple("unknown" for _ in rets)
        )
    else:
        all_regimes = tuple("unknown" for _ in rets)

    tail_dates = ret_dates[-window:]
    tail_ewma = [_opt_round(v, 2) for v in ewma_full[-window:]]
    tail_rv21 = rv21_full[-window:]
    tail_regimes = list(all_regimes[-window:])
    merged = market.merge_regime_zones(tail_dates, tail_regimes, VOL_REGIME_LABELS)
    zones = [
        VolRegimeZoneModel(start=st, end=en, regime=reg, label=lbl)  # type: ignore[arg-type]
        for st, en, reg, lbl in merged
    ]
    return MacroVolDrilldownResponse(
        symbol=sym,
        as_of=raw_bars[-1].date,
        window=window,
        dates=tail_dates,
        ewma_vol_pct=tail_ewma,
        rv21_vol_pct=tail_rv21,
        garch_latest_pct=garch_latest,
        regime_zones=zones,
    )


def _macro_vol_cache_key(sym: str, window: int, as_of: str | None) -> str:
    if as_of is None:
        return f"macro-charts:vol:{sym}:w={window}"
    else:
        return f"macro-charts:vol:{sym}:w={window}:as_of={as_of[:10]}"


def build_macro_vol_drilldown(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    window: int = 252,
    as_of: str | None = None,
) -> MacroVolDrilldownResponse:
    """Memo-cached trailing `window`-session EWMA, 21d RV, GARCH & regime zones."""
    sym = _validate_symbol(symbol)
    key = _macro_vol_cache_key(sym, window, as_of)
    return remember(
        conn,
        key,
        lambda: _build_macro_vol_drilldown_uncached(conn, sym, window=window, as_of=as_of),
    )


@router.get(
    "/api/screens/macro-charts",
    operation_id="getMacroCharts",
    response_model=MacroChartsResponse,
)
def get_macro_charts(
    request: Request,
    conn: ReadConn,
    chart_range: Annotated[market.MacroChartRange, Query(alias="range")] = "5Y",
) -> Response:
    """Multi-year interactive causal macro charts & 36-ETF cross-asset scoreboard (cached)."""
    return memo.cached_response(
        request,
        conn,
        _macro_charts_cache_key(chart_range, None),
        lambda: _build_macro_charts_uncached(conn, chart_range=chart_range),
    )


@router.get(
    "/api/screens/macro-charts/vol/{symbol}",
    operation_id="getMacroChartsVol",
    response_model=MacroVolDrilldownResponse,
)
def get_macro_charts_vol(
    symbol: str,
    request: Request,
    conn: ReadConn,
    window: Annotated[int, Query(ge=21, le=1260)] = 252,
) -> Response:
    """Daily causal EWMA/RV21/GARCH volatility drilldown for any ETF/symbol (cached)."""
    sym = _validate_symbol(symbol)
    return memo.cached_response(
        request,
        conn,
        _macro_vol_cache_key(sym, window, None),
        lambda: _build_macro_vol_drilldown_uncached(conn, sym, window=window),
    )
