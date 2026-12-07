"""Market dashboard: one sentence for the day, the market-state conclusion, changes since the
previous session, readings, the XL strip and mini charts in one payload."""

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app.data import cftc, store
from app.deps import ReadConn
from app.domain import breadth, market, positioning, risk, volatility
from app.domain.market import ChangeMode, Series
from app.screens import memo
from app.screens.events import EventPrompt, evaluate_published_prompts
from app.screens.memo import remember
from app.screens.plumbing import PlumbingSummaryModel, load_plumbing_summary
from app.universe import TRACKED

router = APIRouter()

Unit = Literal["", "%", "pp"]
Cadence = Literal["daily", "weekly"]
Direction = Literal["up", "down"]
Channel = Literal["trend", "volatility", "credit"]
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


class MarketScreen(BaseModel):
    as_of: str | None
    risk_version: str
    today: Today
    summary: Summary
    trend_benchmarks: list[TrendBenchmark] = Field(default_factory=list)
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

    def bars(self, symbol: str) -> Series:
        if symbol not in self.cache:
            self.cache[symbol] = [(b.date, b.close) for b in store.get_bars(self.conn, symbol)]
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


def _member_cards(conn: sqlite3.Connection) -> list[Card]:
    """One read of the last 200 closes, reused for the 200-day and 60-day shares."""
    symbols = _spx_members()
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


def _market_cache_key() -> str:
    return f"market:{risk.RISK_COPY_VERSION}"


def market_screen(conn: sqlite3.Connection) -> MarketScreen:
    return remember(conn, _market_cache_key(), lambda: _market_screen(conn))


@router.get("/api/screens/market", operation_id="getMarketScreen", response_model=MarketScreen)
def get_market_screen(request: Request, conn: ReadConn) -> Response:
    return memo.cached_response(request, conn, _market_cache_key(), lambda: _market_screen(conn))


def _market_screen(conn: sqlite3.Connection) -> MarketScreen:
    x = Loader(conn)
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
                *_member_cards(conn),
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
    return MarketScreen(
        as_of=screen_as_of,
        risk_version=risk.RISK_VERSION,
        today=_today(summary.conclusion, by_key, summary.channels),
        summary=summary,
        trend_benchmarks=_trend_benchmarks(x, screen_as_of),
        plumbing=load_plumbing_summary(conn, screen_as_of),
        event_prompts=evaluate_published_prompts(conn, screen_as_of),
        groups=groups,
        sectors=sectors,
        charts=_charts(x, by_key, series),
        positioning=_positioning(conn),
    )
