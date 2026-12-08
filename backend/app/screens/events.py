"""Declarative macro/micro event backtest API & shared Overview prompt evaluator (TB-P4).

Completely independent of frozen 1.0 `domain/backtest.py` and `backtest_runs`.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.data import fred as fred_data
from app.data import shiller as shiller_data
from app.data import store
from app.deps import Conn, Now, ReadConn
from app.domain import events as ev
from app.domain import events_validation as ev_val
from app.domain import market as market_domain
from app.domain import risk
from app.domain import sector_fundamentals as sec_fund
from app.domain.bars import Bar
from app.domain.calendar import AvailRule
from app.domain.market import Series
from app.screens import memo
from app.screens import sectors as sectors_screen
from app.universe import (
    BASKET_MEMBERS,
    EVENT_TARGET_SYMBOLS,
    INDUSTRY_PROXY_LABELS,
    INDUSTRY_PROXY_MEMBERS,
    SECTOR_ETFS,
    SECTOR_FUNDAMENTAL_GROUPS,
    XL,
)

SPX_SECTORS_PATH = Path(__file__).resolve().parents[1] / "data" / "spx_sectors.json"

_SECTOR_FUND_CACHE_MAX = 64
_SECTOR_FUND_CACHE_LOCK = threading.Lock()
_SECTOR_FUND_CACHE: OrderedDict[tuple[object, ...], Series] = OrderedDict()


def clear_sector_fundamental_cache() -> None:
    """Clear the bounded in-process sector-fundamental series cache (used by tests)."""
    with _SECTOR_FUND_CACHE_LOCK:
        _SECTOR_FUND_CACHE.clear()


def _db_file_path(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA database_list").fetchone()
    if row is None or not row[2]:
        return ""
    else:
        return str(Path(row[2]).resolve())


router = APIRouter()

EventStatus = Literal["draft", "backtested", "published", "unpublished"]

CHANNEL_MEMBERS: dict[str, tuple[str, ...]] = {
    "trend": ("SPX",),
    "volatility": ("VIX", "VIX_RATIO", "MOVE"),
    "credit": ("HY_OAS", "HYG_IEF"),
}

STATE_RULES: dict[str, tuple[str, risk.Rule]] = {
    "STATE_SPX": ("SPX", risk.spx_trend),
    "STATE_VIX": ("VIX", risk.vix),
    "STATE_VIX_RATIO": ("VIX_RATIO", risk.vix_ratio),
    "STATE_MOVE": ("MOVE", risk.move),
    "STATE_HY_OAS": ("HY_OAS", risk.hy_oas),
    "STATE_HYG_IEF": ("HYG_IEF", risk.hyg_ief),
    "STATE_USDJPY": ("USDJPY", risk.usdjpy),
}

SERIES_META: tuple[tuple[str, str, ev.Cadence, str], ...] = (
    ("SPX", "标普500", "daily", "market"),
    ("NDX", "纳斯达克100", "daily", "market"),
    ("DJI", "道琼斯", "daily", "market"),
    ("RUT", "罗素2000", "daily", "market"),
    ("IWM", "IWM", "daily", "market"),
    ("RSP", "标普等权", "daily", "market"),
    ("VIX", "VIX", "daily", "volatility"),
    ("VIX_RATIO", "VIX ÷ VIX3M", "daily", "volatility"),
    ("VIX9D", "CBOE VIX9D", "daily", "volatility"),
    ("VIX3M", "CBOE VIX3M", "daily", "volatility"),
    ("VIX6M", "CBOE VIX6M", "daily", "volatility"),
    ("VXN", "CBOE VXN", "daily", "volatility"),
    ("SKEW", "CBOE SKEW", "daily", "volatility"),
    ("RUT_NDX", "罗素2000 ÷ 纳斯达克100 ×100", "daily", "market"),
    ("DXY", "美元指数", "daily", "liquidity"),
    ("USDJPY", "美元兑日元", "daily", "liquidity"),
    ("MOVE", "MOVE 美债波动率", "daily", "volatility"),
    ("HY_OAS", "高收益债利差", "daily", "credit"),
    ("BAA10Y", "穆迪 Baa 投资级信用利差（1986+，T+1）", "daily", "credit"),
    ("AAA10Y", "穆迪 Aaa 投资级信用利差（1986+，T+1）", "daily", "credit"),
    ("BAA_AAA", "穆迪 Baa − Aaa 信用质量利差（1986+，T+1）", "daily", "credit"),
    ("HYG_IEF", "HYG ÷ IEF", "daily", "credit"),
    ("SPX_CAPE", "标普500 席勒周期调整市盈率 CAPE（月频滞后）", "monthly", "valuation"),
    ("SPX_ERP", "标普500 席勒超额收益率（100/CAPE − REAL10Y，T+1）", "daily", "valuation"),
    ("REAL10Y", "10年实际利率", "daily", "rates"),
    ("US3M", "3个月美债收益率", "daily", "rates"),
    ("US2Y", "2年美债收益率", "daily", "rates"),
    ("US10Y", "10年美债收益率", "daily", "rates"),
    ("US30Y", "30年美债收益率", "daily", "rates"),
    ("CURVE", "10年 − 3个月利差", "daily", "rates"),
    ("CURVE_2Y", "10年 − 2年利差", "daily", "rates"),
    ("GOLD", "黄金", "daily", "commodities"),
    ("SILVER", "白银", "daily", "commodities"),
    ("COPPER", "铜", "daily", "commodities"),
    ("WTI", "WTI 原油", "daily", "commodities"),
    ("COPPER_GOLD", "铜金比 ×1000", "daily", "commodities"),
    ("RSP_EXCESS", "等权相对标普 21 日超额", "daily", "breadth"),
    ("SMH_EXCESS", "半导体相对标普 21 日超额", "daily", "breadth"),
    ("XLK_EXCESS", "科技相对标普 21 日超额", "daily", "breadth"),
    ("XLI_EXCESS", "工业相对标普 21 日超额", "daily", "breadth"),
    ("DJI_EXCESS", "道指相对标普 21 日超额", "daily", "breadth"),
)

STATE_META: tuple[tuple[str, str, str], ...] = (
    ("CHANNEL_TREND", "趋势渠道状态", "channel"),
    ("CHANNEL_VOLATILITY", "波动渠道状态", "channel"),
    ("CHANNEL_CREDIT", "信用渠道状态", "channel"),
    ("STATE_SPX", "标普500 趋势状态", "reading_state"),
    ("STATE_VIX", "VIX 状态", "reading_state"),
    ("STATE_VIX_RATIO", "VIX ÷ VIX3M 状态", "reading_state"),
    ("STATE_MOVE", "MOVE 状态", "reading_state"),
    ("STATE_HY_OAS", "高收益债利差状态", "reading_state"),
    ("STATE_HYG_IEF", "HYG ÷ IEF 状态", "reading_state"),
    ("STATE_USDJPY", "美元兑日元状态", "reading_state"),
)


class CatalogItem(BaseModel):
    key: str
    label: str
    kind: Literal["series", "state"]
    group: str
    cadence: ev.Cadence


class EventConditionModel(BaseModel):
    kind: ev.ConditionKind
    reading: str
    op: str
    threshold: float | None = None
    window: int | None = None
    change_mode: market_domain.ChangeMode = "pct"
    target_state: str | None = None


class GateConfigModel(BaseModel):
    metric: ev.GateMetric = "return"
    direction: ev.GateDirection = "better"
    primary_horizon: int = ev.MIN_PRIMARY_HORIZON
    min_samples: int = ev.MIN_GATE_SAMPLES
    min_spread_pp: float = ev.MIN_GATE_SPREAD_PP
    min_independent_episodes: int = ev.MIN_INDEPENDENT_EPISODES


class EventCreateRequest(BaseModel):
    key: str
    name: str
    rationale: str
    conditions: list[EventConditionModel]
    gate: GateConfigModel = Field(default_factory=GateConfigModel)
    prompt_active: str
    prompt_inactive: str
    control_mode: ev.ControlMode = "non_triggered"
    control_condition_index: int | None = None
    invalidation_conditions: list[str] = Field(default_factory=list)
    target_symbol: str = ev.DEFAULT_TARGET_SYMBOL


class EventTrialModel(BaseModel):
    id: int
    created_at: str
    events_version: str
    spec_hash: str
    hypothesis_family: str
    mode: Literal["explore", "promote_check"]
    actor: Literal["human", "agent"]
    actor_id: str | None = None
    event_id: int | None = None
    data_fingerprint: str
    dev_start: str | None = None
    dev_end: str | None = None
    oos_start: str
    oos_end: str | None = None
    primary_horizon: int
    direction: int
    n_episodes_dev: int | None = None
    n_episodes_oos: int | None = None
    stat_obs: float | None = None
    p_value: float | None = None
    n_perm: int | None = None
    perm_seed: str | None = None
    is_first_for_hash: bool
    fdr_m: int | None = None
    fdr_threshold: float | None = None
    fdr_pass: bool | None = None
    dev_pass: bool | None = None
    oos_pass: bool | None = None
    oos_peek_count: int
    verdict: str
    report: dict[str, Any]
    prev_row_hash: str | None = None
    row_hash: str


class EventTrialFamilySummary(BaseModel):
    hypothesis_family: str
    n_specs: int
    simes_p: float
    rank: int
    bh_threshold: float
    q_value: float
    passed: bool
    oos_peek_count: int
    oos_contaminated: bool
    promoted_spec_hash: str | None = None


class EventTrialCreateRequest(BaseModel):
    """Server-computed trial request. Any client-supplied stats/p_value are ignored."""

    spec: EventCreateRequest | None = None
    event_id: int | None = None
    hypothesis_family: str
    mode: Literal["explore", "promote_check"] = "explore"
    actor: Literal["human", "agent"] = "human"
    actor_id: str | None = None


class EventRecordModel(BaseModel):
    id: int
    key: str
    version: int
    status: EventStatus
    definition: dict[str, Any]
    report: dict[str, Any] | None
    updated_at: str
    spec_hash: str | None = None
    protocol_version: str | None = None
    hypothesis_family: str | None = None
    promotable_trial_id: int | None = None
    latest_trial: EventTrialModel | None = None
    fdr_warning: str | None = None


class EventsListResponse(BaseModel):
    events_version: str
    catalog: list[CatalogItem]
    allowed_targets: list[str] = Field(default_factory=lambda: sorted(EVENT_TARGET_SYMBOLS))
    events: list[EventRecordModel]


class EventBacktestResponse(BaseModel):
    event: EventRecordModel
    report: dict[str, Any]


class EventTrialResponse(BaseModel):
    trial: EventTrialModel
    event: EventRecordModel | None = None
    fdr_m_families: int
    fdr_passing_families: int
    current_family_fdr: EventTrialFamilySummary | None = None


class EventTrialsListResponse(BaseModel):
    events_version: str
    oos_start: str
    chain_valid: bool
    chain_errors: list[str]
    fdr_m_families: int
    fdr_passing_families: int
    families: list[EventTrialFamilySummary]
    trials: list[EventTrialModel]


class EventTimelinePoint(BaseModel):
    date: str
    close: float
    triggered: bool
    episode_start: bool


class EventEpisodeRecord(BaseModel):
    episode_index: int
    start_date: str
    end_date: str
    active_days: int
    span_days: int
    entry_close: float
    return_21d_pct: float | None = None
    drawdown_21d_pct: float | None = None
    return_63d_pct: float | None = None
    drawdown_63d_pct: float | None = None
    split: Literal["dev", "oos"]


class EventTimelineResponse(BaseModel):
    event_id: int
    key: str
    version: int
    name: str
    target_symbol: str
    primary_horizon: int
    direction: ev.GateDirection
    metric: ev.GateMetric
    as_of: str | None = None
    oos_start: str
    oos_truncated: bool
    evaluated_days: int
    triggered_days: int
    price_series: list[EventTimelinePoint]
    episodes: list[EventEpisodeRecord]


class EventPrompt(BaseModel):
    id: int
    key: str
    version: int
    name: str
    status: ev.LiveStatus
    triggered: bool
    prompt: str
    as_of: str | None
    data_as_of: str | None
    lagging_readings: list[str]
    sample_63: int | None = None
    median_return_63: float | None = None
    median_drawdown_63: float | None = None
    control_median_return_63: float | None = None
    control_median_drawdown_63: float | None = None
    invalidation_conditions: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class EventInputs:
    benchmark_spx: Series
    series: dict[str, Series]
    states: dict[str, risk.History]
    cadences: dict[str, ev.Cadence]
    avail_rules: dict[str, AvailRule]
    state_members: dict[str, tuple[str, ...]]
    target_prices: dict[str, Series] | None = None

    def benchmark_for(self, target_symbol: str) -> Series:
        sym = target_symbol.strip().upper() or ev.DEFAULT_TARGET_SYMBOL
        if self.target_prices is not None and sym in self.target_prices:
            return self.target_prices[sym]
        elif sym in self.series:
            return self.series[sym]
        elif sym == ev.DEFAULT_TARGET_SYMBOL:
            return self.benchmark_spx
        else:
            return []


def _spx_sector_members_map() -> dict[str, list[str]]:
    """Map each standard GICS `XL*` sector to its S&P 500 constituent list from static JSON."""
    if not SPX_SECTORS_PATH.is_file():
        return {}
    else:
        pass
    loaded = json.loads(SPX_SECTORS_PATH.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        return {}
    else:
        pass
    by_sector: dict[str, list[str]] = {}
    for sym, sec in loaded.items():
        if isinstance(sym, str) and isinstance(sec, str) and sec in XL:
            by_sector.setdefault(sec, []).append(sym.strip().upper())
        else:
            pass
    return by_sector


def _sector_fundamental_constituents(conn: sqlite3.Connection, group_sym: str) -> list[str]:
    """Resolve US-GAAP constituents for a sector/industry fundamental aggregate group."""
    sym = group_sym.strip().upper()
    if sym in XL:
        static_map = _spx_sector_members_map()
        members = static_map.get(sym, [])
        if members:
            return members
        else:
            return [str(h["asset"]).strip().upper() for h in store.get_holdings(conn, sym)]
    elif sym in INDUSTRY_PROXY_MEMBERS:
        return list(INDUSTRY_PROXY_MEMBERS[sym])
    elif sym in BASKET_MEMBERS:
        return list(BASKET_MEMBERS[sym])
    else:
        return []


def _sector_fundamental_label(sym: str) -> str:
    if sym in INDUSTRY_PROXY_LABELS:
        return f"{sym}（{INDUSTRY_PROXY_LABELS[sym]}）"
    elif sym in sectors_screen.LABELS:
        return f"{sym}（{sectors_screen.LABELS[sym]}）"
    else:
        return sym


def catalog_items() -> list[CatalogItem]:
    items = [
        CatalogItem(key=key, label=label, kind="series", group=group, cadence=cadence)
        for key, label, cadence, group in SERIES_META
    ]
    for sym in SECTOR_ETFS:
        items.append(
            CatalogItem(
                key=f"SECTOR_REL_1M:{sym}",
                label=f"{sym} 相对 SPY 1月超额（点时）",
                kind="series",
                group="sector",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_REL_3M:{sym}",
                label=f"{sym} 相对 SPY 3月超额（点时）",
                kind="series",
                group="sector",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_RVOL_5D:{sym}",
                label=f"{sym} 5日相对成交量（点时）",
                kind="series",
                group="sector",
                cadence="daily",
            )
        )
    for sym in SECTOR_FUNDAMENTAL_GROUPS:
        lbl = _sector_fundamental_label(sym)
        items.append(
            CatalogItem(
                key=f"SECTOR_PE:{sym}",
                label=f"{lbl} 整体 TTM 市盈率 PE（点时聚合）",
                kind="series",
                group="sector_fundamental",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_DEBT_EQUITY:{sym}",
                label=f"{lbl} 整体资产负债杠杆 Debt/Equity（点时聚合）",
                kind="series",
                group="sector_fundamental",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_NET_DEBT_EBITDA:{sym}",
                label=f"{lbl} 整体净债务/EBITDA（点时聚合）",
                kind="series",
                group="sector_fundamental",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_GROSS_MARGIN:{sym}",
                label=f"{lbl} 整体 TTM 毛利率 %（点时聚合）",
                kind="series",
                group="sector_fundamental",
                cadence="daily",
            )
        )
    for key, label, group in STATE_META:
        items.append(CatalogItem(key=key, label=label, kind="state", group=group, cadence="daily"))
    return items


def catalog_keys() -> tuple[frozenset[str], frozenset[str]]:
    items = catalog_items()
    series_keys = frozenset(
        item.key
        for item in items
        if item.kind == "series"
        and ev.is_series_ineligible(item.key) is None
        and item.key not in fred_data.EVENTS_INELIGIBLE_KEYS
    )
    state_keys = frozenset(item.key for item in items if item.kind == "state")
    return series_keys, state_keys


def _merge_bars(primary: list[Bar], legacy: Sequence[Bar] | None) -> list[Bar]:
    """Merge read-only legacy bars underneath main DB bars (main DB wins on overlap)."""
    if not legacy:
        return primary
    else:
        pass
    by_date: dict[str, Bar] = {b.date: b for b in legacy}
    for b in primary:
        by_date[b.date] = b
    return [by_date[d] for d in sorted(by_date)]


def load_event_inputs(
    conn: sqlite3.Connection,
    *,
    legacy_bars: Mapping[str, Sequence[Bar]] | None = None,
    needed_readings: frozenset[str] | None = None,
    target_symbol: str = ev.DEFAULT_TARGET_SYMBOL,
    extra_targets: Sequence[str] | None = None,
) -> EventInputs:
    """Load point-in-time market, channel, valuation, and sector series (+ optional RO legacy)."""
    bar_cache: dict[str, list[Bar]] = {}
    fred_cache: dict[str, Series] = {}
    leg = legacy_bars or {}

    def get_bars(symbol: str) -> list[Bar]:
        if symbol not in bar_cache:
            bar_cache[symbol] = _merge_bars(store.get_bars(conn, symbol), leg.get(symbol))
        else:
            pass
        return bar_cache[symbol]

    def closes(symbol: str) -> Series:
        return [(b.date, b.close) for b in get_bars(symbol)]

    def fred(key: str) -> Series:
        if key not in fred_cache:
            fred_cache[key] = store.get_series(conn, key)
        else:
            pass
        return fred_cache[key]

    def cboe_series(cboe_key: str, fallback_key: str) -> Series:
        pts = fred(cboe_key)
        if pts:
            return pts
        else:
            return fred(fallback_key)

    def scaled(s: Series, factor: float) -> Series:
        return [(d, v * factor) for d, v in s]

    spx = closes("SPX")
    spy = closes("SPY")
    vix = closes("VIX")
    vix3m_fred = fred("VIX3M")
    vix3m_cboe = cboe_series("CBOE_VIX3M", "VIX3M")
    if vix3m_cboe and (not vix3m_fred or vix3m_cboe[-1][0] >= vix3m_fred[-1][0]):
        vix3m_for_ratio = vix3m_cboe
    else:
        vix3m_for_ratio = vix3m_fred
    us10y = closes("US10Y")

    series: dict[str, Series] = {
        "SPX": spx,
        "NDX": closes("NDX"),
        "DJI": closes("DJI"),
        "RUT": closes("RUT"),
        "IWM": closes("IWM"),
        "RSP": closes("RSP"),
        "VIX": vix,
        "VIX_RATIO": market_domain.ratio(vix, vix3m_for_ratio),
        "VIX9D": cboe_series("CBOE_VIX9D", "VIX9D"),
        "VIX3M": vix3m_cboe,
        "VIX6M": cboe_series("CBOE_VIX6M", "VIX6M"),
        "VXN": cboe_series("CBOE_VXN", "VXN"),
        "SKEW": cboe_series("CBOE_SKEW", "SKEW"),
        "RUT_NDX": scaled(market_domain.ratio(closes("RUT"), closes("NDX")), 100.0),
        "DXY": closes("DXY"),
        "USDJPY": closes("USDJPY"),
        "MOVE": closes("MOVE"),
        "HY_OAS": fred("HY_OAS"),
        "BAA10Y": fred("BAA10Y"),
        "AAA10Y": fred("AAA10Y"),
        "BAA_AAA": market_domain.spread(fred("BAA10Y"), fred("AAA10Y")),
        "HYG_IEF": market_domain.ratio(closes("HYG"), closes("IEF")),
        "SPX_CAPE": fred(shiller_data.SERIES_KEY),
        "SPX_ERP": ev.compute_point_in_time_spx_erp(
            fred(shiller_data.SERIES_KEY),
            fred("REAL10Y"),
        ),
        "REAL10Y": fred("REAL10Y"),
        "US3M": closes("US3M"),
        "US2Y": fred("US2Y"),
        "US10Y": us10y,
        "US30Y": closes("US30Y"),
        "CURVE": market_domain.spread(us10y, closes("US3M")),
        "CURVE_2Y": market_domain.spread(us10y, fred("US2Y")),
        "GOLD": closes("GOLD"),
        "SILVER": closes("SILVER"),
        "COPPER": closes("COPPER"),
        "WTI": closes("WTI"),
        "COPPER_GOLD": scaled(market_domain.ratio(closes("COPPER"), closes("GOLD")), 1000.0),
        "RSP_EXCESS": market_domain.rolling_excess(closes("RSP"), spy, 21),
        "SMH_EXCESS": market_domain.rolling_excess(closes("SMH"), spy, 21),
        "XLK_EXCESS": market_domain.rolling_excess(closes("XLK"), spy, 21),
        "XLI_EXCESS": market_domain.rolling_excess(closes("XLI"), spy, 21),
        "DJI_EXCESS": market_domain.rolling_excess(closes("DJI"), spy, 21),
    }

    cadences: dict[str, ev.Cadence] = {key: cad for key, _, cad, _ in SERIES_META}
    avail_rules: dict[str, AvailRule] = {
        "BAA10Y": fred_data.SPECS["BAA10Y"].avail_rule,
        "AAA10Y": fred_data.SPECS["AAA10Y"].avail_rule,
        "BAA_AAA": fred_data.SPECS["BAA10Y"].avail_rule,
        "SPX_CAPE": shiller_data.AVAIL_RULE,
        "SPX_ERP": "t1",
    }

    # Build point-in-time sector features lazily for requested sector keys (or all if unspecified).
    sector_syms = (
        sorted(
            {
                key.split(":", 1)[1]
                for key in needed_readings
                if key.startswith(("SECTOR_REL_1M:", "SECTOR_REL_3M:", "SECTOR_RVOL_5D:"))
            }
        )
        if needed_readings is not None
        else list(SECTOR_ETFS)
    )
    for sym in sector_syms:
        bars = get_bars(sym)
        sym_closes = [(b.date, b.close) for b in bars]
        sym_vols = [(b.date, b.volume) for b in bars]
        rel1m_key = f"SECTOR_REL_1M:{sym}"
        rel3m_key = f"SECTOR_REL_3M:{sym}"
        rvol_key = f"SECTOR_RVOL_5D:{sym}"
        if needed_readings is None or rel1m_key in needed_readings:
            series[rel1m_key] = ev.compute_point_in_time_sector_rel(sym_closes, spy, 21)
            cadences[rel1m_key] = "daily"
        else:
            pass
        if needed_readings is None or rel3m_key in needed_readings:
            series[rel3m_key] = ev.compute_point_in_time_sector_rel(sym_closes, spy, 63)
            cadences[rel3m_key] = "daily"
        else:
            pass
        if needed_readings is None or rvol_key in needed_readings:
            series[rvol_key] = ev.compute_point_in_time_rvol(sym_vols, 5, 20)
            cadences[rvol_key] = "daily"
        else:
            pass

    def target_closes(symbol: str) -> Series:
        direct = closes(symbol)
        if direct:
            return direct
        elif symbol in BASKET_MEMBERS:
            parts: list[Series] = []
            for member in BASKET_MEMBERS[symbol]:
                member_closes = closes(member)
                if member_closes:
                    parts.append(member_closes)
                else:
                    pass
            if len(parts) < 2:
                return []
            else:
                return (
                    market_domain.linked_basket(parts)
                    if symbol == "MEM"
                    else market_domain.basket(parts)
                )
        else:
            return []

    norm_target = target_symbol.strip().upper() or ev.DEFAULT_TARGET_SYMBOL
    target_prices: dict[str, Series] = {"SPX": spx}
    targets_to_load: list[str] = []
    if norm_target != "SPX":
        targets_to_load.append(norm_target)
    else:
        pass
    for extra in extra_targets or ():
        norm_extra = extra.strip().upper()
        if norm_extra and norm_extra != "SPX" and norm_extra not in targets_to_load:
            targets_to_load.append(norm_extra)
        else:
            pass
    for t_sym in targets_to_load:
        target_prices[t_sym] = target_closes(t_sym)

    # Lazily compute point-in-time sector/industry SEC fundamental aggregates ONLY when requested.
    if needed_readings is not None:
        req_fund_metrics: dict[str, set[sec_fund.SectorFundamentalMetric]] = {}
        for key in needed_readings:
            parsed_fund = sec_fund.parse_sector_fundamental_key(key)
            if parsed_fund is not None:
                metric_name, grp_sym = parsed_fund
                req_fund_metrics.setdefault(grp_sym, set()).add(metric_name)
            else:
                pass
        if req_fund_metrics:
            fund_calendar = sorted(
                {d for d, _ in spx} | {d for d, _ in target_prices.get(norm_target, ())}
            )
            group_members: dict[str, list[str]] = {
                grp: _sector_fundamental_constituents(conn, grp) for grp in req_fund_metrics
            }
            metric_to_prefix = {v: k for k, v in sec_fund.METRIC_PREFIX_TO_KEY.items()}
            db_path_key = _db_file_path(conn) if legacy_bars is None else ""
            cal_sig = (
                fund_calendar[0] if fund_calendar else "",
                fund_calendar[-1] if fund_calendar else "",
                len(fund_calendar),
                hashlib.sha256("\n".join(fund_calendar).encode("ascii")).hexdigest()[:16],
            )

            missing_by_grp: dict[str, set[sec_fund.SectorFundamentalMetric]] = {}
            group_fingerprints: dict[tuple[str, bool], tuple[object, ...]] = {}
            for grp_sym, metrics_set in req_fund_metrics.items():
                members = group_members.get(grp_sym, [])
                for m_name in metrics_set:
                    if db_path_key:
                        need_b = m_name == "pe"
                        fp_key = (grp_sym, need_b)
                        if fp_key not in group_fingerprints:
                            group_fingerprints[fp_key] = store.sector_fundamental_fingerprint(
                                conn, members, include_bars=need_b
                            )
                        else:
                            pass
                        cache_key = (
                            db_path_key,
                            grp_sym,
                            m_name,
                            tuple(members),
                            cal_sig,
                            group_fingerprints[fp_key],
                        )
                        with _SECTOR_FUND_CACHE_LOCK:
                            hit = _SECTOR_FUND_CACHE.get(cache_key)
                            if hit is not None:
                                _SECTOR_FUND_CACHE.move_to_end(cache_key)
                            else:
                                pass
                        if hit is not None:
                            full_key = f"{metric_to_prefix[m_name]}{grp_sym}"
                            series[full_key] = list(hit)
                            cadences[full_key] = "daily"
                            continue
                        else:
                            pass
                    else:
                        pass
                    missing_by_grp.setdefault(grp_sym, set()).add(m_name)

            if missing_by_grp:
                all_constituents = sorted(
                    {m for grp in missing_by_grp for m in group_members.get(grp, ())}
                )
                all_req_metrics = frozenset(
                    m for metrics_set in missing_by_grp.values() for m in metrics_set
                )
                facts_by_sym = (
                    store.list_financial_facts_for_symbols(
                        conn,
                        all_constituents,
                        concepts=sec_fund.concepts_for_metrics(all_req_metrics),
                    )
                    if all_constituents
                    else {}
                )
                subs_by_sym = (
                    store.list_edgar_submissions(conn, all_constituents) if all_constituents else {}
                )
                pe_members = sorted(
                    {
                        m
                        for grp, metrics_set in missing_by_grp.items()
                        if "pe" in metrics_set
                        for m in group_members.get(grp, ())
                    }
                )
                bars_by_sym = {m: get_bars(m) for m in pe_members}
                for grp_sym, metrics_set in missing_by_grp.items():
                    members = group_members.get(grp_sym, [])
                    computed_map = sec_fund.compute_sector_fundamental_series(
                        calendar=fund_calendar,
                        constituents=members,
                        bars_by_symbol=bars_by_sym,
                        facts_by_symbol=facts_by_sym,
                        submissions_by_symbol=subs_by_sym,
                        metrics=frozenset(metrics_set),
                    )
                    for m_name, pts in computed_map.items():
                        full_key = f"{metric_to_prefix[m_name]}{grp_sym}"
                        series[full_key] = pts
                        cadences[full_key] = "daily"
                        if db_path_key:
                            need_b = m_name == "pe"
                            fp = group_fingerprints.get((grp_sym, need_b))
                            if fp is not None:
                                cache_key = (
                                    db_path_key,
                                    grp_sym,
                                    m_name,
                                    tuple(members),
                                    cal_sig,
                                    fp,
                                )
                                with _SECTOR_FUND_CACHE_LOCK:
                                    _SECTOR_FUND_CACHE[cache_key] = list(pts)
                                    _SECTOR_FUND_CACHE.move_to_end(cache_key)
                                    while len(_SECTOR_FUND_CACHE) > _SECTOR_FUND_CACHE_MAX:
                                        _SECTOR_FUND_CACHE.popitem(last=False)
                            else:
                                pass
                        else:
                            pass
            else:
                pass
        else:
            pass
    else:
        pass

    # Replay risk reading histories and channel states strictly point-in-time.
    rule_histories: dict[str, risk.History] = {}
    states: dict[str, risk.History] = {}
    state_members: dict[str, tuple[str, ...]] = {}
    for state_key, (series_key, rule_fn) in STATE_RULES.items():
        hist = risk.history(rule_fn, series[series_key])
        rule_histories[series_key] = hist
        states[state_key] = hist
        cadences[state_key] = "daily"
        state_members[state_key] = (series_key,)

    calendar = [d for d, _ in spx]
    member_lists = {ch: list(keys) for ch, keys in CHANNEL_MEMBERS.items()}
    replayed = risk.replay(rule_histories, member_lists, calendar)
    for ch_key, reading_keys in CHANNEL_MEMBERS.items():
        state_key = f"CHANNEL_{ch_key.upper()}"
        ch_hist: risk.History = [(day.date, day.channels[ch_key]) for day in replayed]
        if ch_key == "credit":
            ch_hist = ev.fill_credit_channel_with_baa10y(
                ch_hist,
                series["BAA10Y"],
                avail_rule=fred_data.SPECS["BAA10Y"].avail_rule,
            )
        else:
            pass
        states[state_key] = ch_hist
        cadences[state_key] = "daily"
        state_members[state_key] = reading_keys

    return EventInputs(
        benchmark_spx=spx,
        series=series,
        states=states,
        cadences=cadences,
        avail_rules=avail_rules,
        state_members=state_members,
        target_prices=target_prices,
    )


def _trial_row_to_model(row: sqlite3.Row) -> EventTrialModel:
    return EventTrialModel(
        id=int(row["id"]),
        created_at=str(row["created_at"]),
        events_version=str(row["events_version"]),
        spec_hash=str(row["spec_hash"]),
        hypothesis_family=str(row["hypothesis_family"]),
        mode=row["mode"],
        actor=row["actor"],
        actor_id=str(row["actor_id"]) if row["actor_id"] is not None else None,
        event_id=int(row["event_id"]) if row["event_id"] is not None else None,
        data_fingerprint=str(row["data_fingerprint"]),
        dev_start=str(row["dev_start"]) if row["dev_start"] is not None else None,
        dev_end=str(row["dev_end"]) if row["dev_end"] is not None else None,
        oos_start=str(row["oos_start"]),
        oos_end=str(row["oos_end"]) if row["oos_end"] is not None else None,
        primary_horizon=int(row["primary_horizon"]),
        direction=int(row["direction"]),
        n_episodes_dev=int(row["n_episodes_dev"]) if row["n_episodes_dev"] is not None else None,
        n_episodes_oos=int(row["n_episodes_oos"]) if row["n_episodes_oos"] is not None else None,
        stat_obs=float(row["stat_obs"]) if row["stat_obs"] is not None else None,
        p_value=float(row["p_value"]) if row["p_value"] is not None else None,
        n_perm=int(row["n_perm"]) if row["n_perm"] is not None else None,
        perm_seed=str(row["perm_seed"]) if row["perm_seed"] is not None else None,
        is_first_for_hash=bool(row["is_first_for_hash"]),
        fdr_m=int(row["fdr_m"]) if row["fdr_m"] is not None else None,
        fdr_threshold=float(row["fdr_threshold"]) if row["fdr_threshold"] is not None else None,
        fdr_pass=bool(row["fdr_pass"]) if row["fdr_pass"] is not None else None,
        dev_pass=bool(row["dev_pass"]) if row["dev_pass"] is not None else None,
        oos_pass=bool(row["oos_pass"]) if row["oos_pass"] is not None else None,
        oos_peek_count=int(row["oos_peek_count"]),
        verdict=str(row["verdict"]),
        report=json.loads(row["report_json"]),
        prev_row_hash=str(row["prev_row_hash"]) if row["prev_row_hash"] is not None else None,
        row_hash=str(row["row_hash"]),
    )


def _try_trial_row_to_model(row: sqlite3.Row) -> EventTrialModel | None:
    """Safely deserialize and verify JSON-serializability without crashing read endpoints."""
    try:
        model = _trial_row_to_model(row)
        if store.exceeds_json_depth(model.report):
            return None
        else:
            pass
        model.model_dump_json()
        return model
    except (ValueError, TypeError, RecursionError, json.JSONDecodeError, KeyError):
        return None


def _compute_current_fdr(
    conn: sqlite3.Connection,
) -> tuple[ev_val.SimesBHFdrResult, list[EventTrialFamilySummary]]:
    rows = store.list_fdr_registered_trials(conn, events_version=ev.EVENTS_VERSION)
    fdr_inputs = [
        ev_val.FdrTrialInput(
            spec_hash=str(r["spec_hash"]),
            hypothesis_family=str(r["hypothesis_family"]),
            p_value=float(r["p_value"]),
            is_first_for_hash=bool(r["is_first_for_hash"]),
        )
        for r in rows
    ]
    table = ev_val.evaluate_simes_bh_fdr(fdr_inputs, alpha=ev_val.FDR_ALPHA)
    summaries: list[EventTrialFamilySummary] = []
    for fam_res in sorted(
        table.families.values(), key=lambda item: (item.rank, item.hypothesis_family)
    ):
        peeks = store.get_family_oos_peek_count(conn, fam_res.hypothesis_family)
        promoted_hash = store.get_promoted_spec_in_family(
            conn, fam_res.hypothesis_family, events_version=ev.EVENTS_VERSION
        )
        summaries.append(
            EventTrialFamilySummary(
                hypothesis_family=fam_res.hypothesis_family,
                n_specs=fam_res.n_specs,
                simes_p=round(fam_res.simes_p, 6),
                rank=fam_res.rank,
                bh_threshold=round(fam_res.bh_threshold, 6),
                q_value=round(fam_res.q_value, 6),
                passed=fam_res.passed,
                oos_peek_count=peeks,
                oos_contaminated=peeks > ev_val.MAX_OOS_PEEKS_UNCONTAMINATED,
                promoted_spec_hash=promoted_hash,
            )
        )
    return table, summaries


def _safe_current_fdr(
    conn: sqlite3.Connection,
    *,
    chain_ok: bool,
) -> tuple[ev_val.SimesBHFdrResult, list[EventTrialFamilySummary]]:
    """Compute live FDR table only when chain is intact; fail gracefully on corrupted read."""
    empty = ev_val.SimesBHFdrResult(
        alpha=ev_val.FDR_ALPHA, m_families=0, passing_families=0, families={}, specs={}
    )
    if not chain_ok:
        return empty, []
    else:
        pass
    try:
        return _compute_current_fdr(conn)
    except ValueError:
        return empty, []


def _dev_cutoff_date() -> str:
    return (date.fromisoformat(ev.FINAL_OOS_START) - timedelta(days=1)).isoformat()


def _is_published_legacy_v11(row: sqlite3.Row) -> bool:
    if str(row["status"]) != "published":
        return False
    else:
        pass
    raw_report = row["report"]
    if not raw_report:
        return False
    else:
        pass
    try:
        report = json.loads(raw_report)
    except json.JSONDecodeError:
        return False
    return (
        isinstance(report, dict)
        and report.get("events_version") == "v1.1"
        and _gate_is_valid(report)
    )


def _row_to_model(
    row: sqlite3.Row,
    *,
    conn: sqlite3.Connection | None = None,
    latest_specs: Mapping[str, ev.EventSpec] | None = None,
    fdr_table: ev_val.SimesBHFdrResult | None = None,
    chain_ok: bool = True,
) -> EventRecordModel:
    definition = json.loads(row["definition"])
    report = json.loads(row["report"]) if row["report"] else None
    spec_hash: str | None = None
    protocol_version: str | None = None
    hypothesis_family: str | None = None
    promotable_trial_id: int | None = None
    latest_trial_model: EventTrialModel | None = None
    fdr_warning: str | None = None

    if conn is not None:
        refs = latest_specs if latest_specs is not None else _latest_specs_and_versions(conn)[0]
        try:
            parsed_spec = ev.spec_from_dict(definition)
            spec_hash = ev.compute_spec_hash(parsed_spec, referenced_events=refs)
        except ValueError:
            spec_hash = None

        if spec_hash is not None:
            hypothesis_family = store.get_spec_hash_family(conn, spec_hash)
            latest_row = store.get_latest_trial_for_hash(
                conn, spec_hash, events_version=ev.EVENTS_VERSION
            )
            if latest_row is not None:
                latest_trial_model = _try_trial_row_to_model(latest_row)
                if latest_trial_model is not None and hypothesis_family is None:
                    hypothesis_family = latest_trial_model.hypothesis_family
                else:
                    pass
            else:
                pass
            prom_row = (
                store.find_promotable_trial(
                    conn, spec_hash=spec_hash, events_version=ev.EVENTS_VERSION
                )
                if chain_ok
                else None
            )
            if prom_row is not None:
                promotable_trial_id = int(prom_row["id"])
                hypothesis_family = str(prom_row["hypothesis_family"])
                if fdr_table is not None:
                    spec_fdr = fdr_table.specs.get(spec_hash)
                    if spec_fdr is not None and not spec_fdr.passed:
                        fdr_warning = (
                            f"当前全账本共 {fdr_table.m_families} 个假设族，"
                            f"按最新 BH/BB 门槛（族内选择性 α={spec_fdr.within_family_alpha:.4f}）"
                            f"该规格当前不再通过 FDR（晋升时已冻结通过，仅供参考预警）"
                        )
                    else:
                        pass
                else:
                    pass
            else:
                pass
        else:
            pass
    else:
        pass

    if promotable_trial_id is not None:
        protocol_version = ev.EVENTS_VERSION
    elif isinstance(report, dict) and isinstance(report.get("events_version"), str):
        protocol_version = str(report["events_version"])
    elif latest_trial_model is not None:
        protocol_version = latest_trial_model.events_version
    else:
        protocol_version = None

    return EventRecordModel(
        id=int(row["id"]),
        key=str(row["key"]),
        version=int(row["version"]),
        status=row["status"],
        definition=definition,
        report=report,
        updated_at=str(row["updated_at"]),
        spec_hash=spec_hash,
        protocol_version=protocol_version,
        hypothesis_family=hypothesis_family,
        promotable_trial_id=promotable_trial_id,
        latest_trial=latest_trial_model,
        fdr_warning=fdr_warning,
    )


def _latest_specs_and_versions(
    conn: sqlite3.Connection,
) -> tuple[dict[str, ev.EventSpec], dict[str, int], dict[tuple[str, int], ev.EventSpec]]:
    """Return latest specs, latest version numbers, and full `(key, version) -> EventSpec` map."""
    latest_specs: dict[str, ev.EventSpec] = {}
    latest_versions: dict[str, int] = {}
    by_kv: dict[tuple[str, int], ev.EventSpec] = {}
    for row in store.list_events(conn):
        key = str(row["key"])
        ver = int(row["version"])
        try:
            spec = ev.spec_from_dict(json.loads(row["definition"]))
        except ValueError:
            continue
        by_kv[(key, ver)] = spec
        if key not in latest_specs:
            latest_specs[key] = spec
            latest_versions[key] = ver
        else:
            pass
    return latest_specs, latest_versions, by_kv


def _transitive_ref_versions(
    spec: ev.EventSpec,
    refs: Mapping[str, ev.EventSpec],
    versions: Mapping[str, int],
) -> dict[str, int]:
    """Collect exact versions of all transitively referenced `event_ref` dependencies."""
    pinned: dict[str, int] = {}
    seen: set[str] = {spec.key}
    stack: list[ev.EventSpec] = [spec]
    while stack:
        cur = stack.pop()
        for cond in cur.conditions:
            if cond.kind != "event_ref":
                continue
            else:
                pass
            dep_key = cond.reading
            if dep_key in seen:
                continue
            else:
                pass
            seen.add(dep_key)
            dep_spec = refs.get(dep_key)
            dep_ver = versions.get(dep_key)
            if dep_spec is not None and dep_ver is not None:
                pinned[dep_key] = dep_ver
                stack.append(dep_spec)
            else:
                pass
    return pinned


def _check_pinned_refs(
    spec: ev.EventSpec,
    report: Mapping[str, Any],
    latest_versions: Mapping[str, int],
    by_kv: Mapping[tuple[str, int], ev.EventSpec],
) -> tuple[bool, dict[str, ev.EventSpec], list[str]]:
    """Verify every transitive `event_ref` matches the exact version pinned during backtest."""
    direct_refs = [c.reading for c in spec.conditions if c.kind == "event_ref"]
    raw_pinned = report.get("referenced_event_versions")
    if not direct_refs:
        return True, {}, []
    else:
        pass
    if not isinstance(raw_pinned, Mapping):
        return False, {}, ["回测报告缺少引用子事件的版本绑定记录，须重新回测"]
    else:
        pass

    pinned_specs: dict[str, ev.EventSpec] = {}
    reasons: list[str] = []
    seen: set[str] = {spec.key}
    stack: list[ev.EventSpec] = [spec]
    while stack:
        cur = stack.pop()
        for cond in cur.conditions:
            if cond.kind != "event_ref":
                continue
            else:
                pass
            dep_key = cond.reading
            if dep_key in seen:
                continue
            else:
                pass
            seen.add(dep_key)
            pinned_ver = raw_pinned.get(dep_key)
            if isinstance(pinned_ver, bool) or not isinstance(pinned_ver, int):
                reasons.append(f"引用子事件 {dep_key} 缺少有效版本绑定，须重新回测")
                continue
            else:
                pass
            cur_ver = latest_versions.get(dep_key)
            if cur_ver is None:
                reasons.append(f"引用子事件 {dep_key} 不存在")
                continue
            else:
                pass
            if cur_ver != pinned_ver:
                reasons.append(
                    f"引用子事件 {dep_key} 已更新至 v{cur_ver}（回测基线为 v{pinned_ver}），"
                    "须重新回测后再挂出"
                )
                continue
            else:
                pass
            dep_spec = by_kv.get((dep_key, pinned_ver))
            if dep_spec is None:
                reasons.append(f"引用子事件 {dep_key} v{pinned_ver} 定义缺失")
                continue
            else:
                pass
            pinned_specs[dep_key] = dep_spec
            stack.append(dep_spec)
    return len(reasons) == 0, pinned_specs, reasons


def _collect_needed_readings(
    spec: ev.EventSpec, refs: Mapping[str, ev.EventSpec]
) -> frozenset[str]:
    readings: set[str] = set()
    seen: set[str] = set()
    stack = [spec]
    while stack:
        cur = stack.pop()
        if cur.key in seen:
            continue
        else:
            pass
        seen.add(cur.key)
        for cond in cur.conditions:
            if cond.kind == "event_ref":
                ref_spec = refs.get(cond.reading)
                if ref_spec is not None:
                    stack.append(ref_spec)
                else:
                    pass
            else:
                readings.add(cond.reading)
    return frozenset(readings)


def _gate_is_valid(report: Any) -> bool:
    if not isinstance(report, dict):
        return False
    else:
        pass
    gate = report.get("gate")
    if not isinstance(gate, dict):
        return False
    else:
        pass
    if gate.get("passed") is not True:
        return False
    else:
        pass
    min_samples = gate.get("min_samples")
    min_spread = gate.get("min_spread_pp")
    primary_horizon = gate.get("primary_horizon")
    min_episodes = gate.get("min_independent_episodes")
    obs_samples = gate.get("observed_samples")
    obs_spread = gate.get("observed_spread_pp")
    obs_episodes = gate.get("observed_episodes")
    if (
        isinstance(min_samples, bool)
        or not isinstance(min_samples, int)
        or isinstance(primary_horizon, bool)
        or not isinstance(primary_horizon, int)
        or isinstance(min_episodes, bool)
        or not isinstance(min_episodes, int)
        or isinstance(obs_samples, bool)
        or not isinstance(obs_samples, int)
        or isinstance(obs_episodes, bool)
        or not isinstance(obs_episodes, int)
        or isinstance(min_spread, bool)
        or not isinstance(min_spread, (int, float))
        or isinstance(obs_spread, bool)
        or not isinstance(obs_spread, (int, float))
    ):
        return False
    else:
        pass
    return (
        min_samples >= ev.MIN_GATE_SAMPLES
        and float(min_spread) >= ev.MIN_GATE_SPREAD_PP
        and primary_horizon >= ev.MIN_PRIMARY_HORIZON
        and min_episodes >= ev.MIN_INDEPENDENT_EPISODES
        and obs_samples >= min_samples
        and float(obs_spread) >= float(min_spread)
        and obs_episodes >= min_episodes
    )


def evaluate_published_prompts(conn: sqlite3.Connection, as_of: str | None) -> list[EventPrompt]:
    """Evaluate every published event on `as_of` via the exact shared domain predicate."""
    published_rows = store.list_published_events(conn)
    if not published_rows:
        return []
    else:
        pass

    series_keys, state_keys = catalog_keys()
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    parsed: list[tuple[sqlite3.Row, ev.EventSpec, dict[str, Any], dict[str, ev.EventSpec]]] = []
    needed: set[str] = set()
    for row in published_rows:
        report = json.loads(row["report"]) if row["report"] else None
        try:
            spec = ev.validate_spec(
                ev.spec_from_dict(json.loads(row["definition"])),
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
        except ValueError:
            continue

        refs_ok, pinned_specs, _ = _check_pinned_refs(
            spec, report if isinstance(report, dict) else {}, latest_versions, by_kv
        )
        if not refs_ok:
            continue
        else:
            pass

        # Allow newly published Protocol v2.0 events backed by a matching `promotable` ledger row,
        # while preserving already-published legacy v1.1 events read-only on Overview.
        is_legacy_v11 = (
            isinstance(report, dict)
            and report.get("events_version") == "v1.1"
            and _gate_is_valid(report)
        )
        v2_ok = False
        if chain_ok:
            try:
                cur_hash = ev.compute_spec_hash(
                    spec, referenced_events=pinned_specs if pinned_specs else latest_specs
                )
                v2_ok = (
                    store.find_promotable_trial(
                        conn, spec_hash=cur_hash, events_version=ev.EVENTS_VERSION
                    )
                    is not None
                )
            except ValueError:
                v2_ok = False
        else:
            pass

        if not v2_ok and not is_legacy_v11:
            continue
        else:
            pass

        parsed.append((row, spec, report if isinstance(report, dict) else {}, pinned_specs))
        needed.update(_collect_needed_readings(spec, pinned_specs))

    if not parsed:
        return []
    else:
        pass

    extra_targets = sorted(
        {
            spec.target_symbol
            for _, spec, _, _ in parsed
            if spec.target_symbol != ev.DEFAULT_TARGET_SYMBOL
        }
    )
    inputs = load_event_inputs(
        conn,
        needed_readings=frozenset(needed),
        extra_targets=extra_targets,
    )
    prompts: list[EventPrompt] = []
    for row, spec, report, pinned_specs in parsed:
        try:
            live = ev.evaluate_live_prompt(
                spec,
                as_of=as_of,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=pinned_specs,
                target_series=(
                    inputs.benchmark_for(spec.target_symbol)
                    if spec.target_symbol != ev.DEFAULT_TARGET_SYMBOL
                    else None
                ),
            )
        except ValueError as exc:
            live = ev.LiveEventEvaluation(
                event_key=spec.key,
                name=spec.name,
                status="data_incomplete",
                triggered=False,
                prompt=f"数据未齐（{exc}）",
                as_of=as_of,
                data_as_of=None,
                lagging_readings=(),
            )
        h63 = next(
            (h for h in report.get("horizons", []) if h.get("horizon_days") == 63),
            None,
        )
        prompts.append(
            EventPrompt(
                id=int(row["id"]),
                key=spec.key,
                version=int(row["version"]),
                name=spec.name,
                status=live.status,
                triggered=live.triggered,
                prompt=live.prompt,
                as_of=live.as_of,
                data_as_of=live.data_as_of,
                lagging_readings=list(live.lagging_readings),
                sample_63=h63["triggered"]["sample_count"] if h63 else None,
                median_return_63=h63["triggered"]["median_return_pct"] if h63 else None,
                median_drawdown_63=h63["triggered"]["median_drawdown_pct"] if h63 else None,
                control_median_return_63=h63["control"]["median_return_pct"] if h63 else None,
                control_median_drawdown_63=h63["control"]["median_drawdown_pct"] if h63 else None,
                invalidation_conditions=list(report.get("invalidation_conditions", [])),
            )
        )
    return prompts


def _unpublish_dependents(
    conn: sqlite3.Connection,
    changed_key: str,
    updated_at: str,
) -> None:
    """Auto-unpublish any published events that transitively reference `changed_key`."""
    latest_specs, _, by_kv = _latest_specs_and_versions(conn)
    for row in store.list_published_events(conn):
        if str(row["key"]) == changed_key:
            continue
        else:
            pass
        report = json.loads(row["report"]) if row["report"] else None
        raw_pinned = report.get("referenced_event_versions") if isinstance(report, dict) else None
        if isinstance(raw_pinned, dict) and changed_key in raw_pinned:
            store.set_event_status(
                conn, event_id=int(row["id"]), status="unpublished", updated_at=updated_at
            )
            continue
        else:
            pass
        try:
            spec = ev.spec_from_dict(json.loads(row["definition"]))
        except ValueError:
            continue
        # Fallback transitive check against stored/latest definitions.
        seen: set[str] = {spec.key}
        stack = [spec]
        depends = False
        while stack:
            cur = stack.pop()
            for cond in cur.conditions:
                if cond.kind != "event_ref":
                    continue
                else:
                    pass
                if cond.reading == changed_key:
                    depends = True
                    break
                else:
                    pass
                if cond.reading not in seen:
                    seen.add(cond.reading)
                    dep = latest_specs.get(cond.reading)
                    if dep is None and isinstance(raw_pinned, dict):
                        pv = raw_pinned.get(cond.reading)
                        if isinstance(pv, int):
                            dep = by_kv.get((cond.reading, pv))
                        else:
                            pass
                    else:
                        pass
                    if dep is not None:
                        stack.append(dep)
                    else:
                        pass
                else:
                    pass
            if depends:
                break
            else:
                pass
        if depends:
            store.set_event_status(
                conn, event_id=int(row["id"]), status="unpublished", updated_at=updated_at
            )
        else:
            pass


def _now_iso(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


def _build_dev_descriptive_report(
    spec: ev.EventSpec,
    *,
    inputs: EventInputs,
    series_keys: frozenset[str],
    refs: Mapping[str, ev.EventSpec],
    latest_versions: Mapping[str, int],
    protocol_v2_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build Dev-only (`< FINAL_OOS_START`) descriptive report dict for `events.report`."""
    dev_cutoff = _dev_cutoff_date()
    bench = inputs.benchmark_for(spec.target_symbol)
    report = ev.backtest_event(
        spec,
        benchmark_prices=bench,
        series=inputs.series,
        states=inputs.states,
        cadences=inputs.cadences,
        avail_rules=inputs.avail_rules,
        eligible_series=series_keys,
        state_members=inputs.state_members,
        referenced_events=refs,
        as_of=dev_cutoff,
    )
    report_dict = ev.report_to_dict(report)
    if protocol_v2_override is not None:
        report_dict["protocol_v2"] = protocol_v2_override
        report_dict["spec_hash"] = protocol_v2_override["spec_hash"]
    else:
        v2_desc = ev.validate_event_v2(
            spec,
            benchmark_prices=bench,
            series=inputs.series,
            states=inputs.states,
            cadences=inputs.cadences,
            avail_rules=inputs.avail_rules,
            eligible_series=series_keys,
            state_members=inputs.state_members,
            referenced_events=refs,
            mode="descriptive",
            oos_start=ev.FINAL_OOS_START,
            as_of=dev_cutoff,
        )
        report_dict["protocol_v2"] = ev.validation_v2_to_dict(v2_desc)
        report_dict["spec_hash"] = v2_desc.spec_hash
    report_dict["referenced_event_versions"] = _transitive_ref_versions(spec, refs, latest_versions)
    return report_dict


@router.get("/api/events", operation_id="listEvents")
def list_events_endpoint(conn: ReadConn) -> EventsListResponse:
    latest_specs, _, _ = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok)
    return EventsListResponse(
        events_version=ev.EVENTS_VERSION,
        catalog=catalog_items(),
        events=[
            _row_to_model(
                row,
                conn=conn,
                latest_specs=latest_specs,
                fdr_table=fdr_table,
                chain_ok=chain_ok,
            )
            for row in store.list_events(conn)
        ],
    )


@router.post("/api/events", operation_id="createEvent")
def create_event_endpoint(body: EventCreateRequest, conn: Conn, now: Now) -> EventRecordModel:
    series_keys, state_keys = catalog_keys()
    refs, _, _ = _latest_specs_and_versions(conn)
    known_keys = frozenset(refs.keys())
    try:
        spec = ev.spec_from_dict(body.model_dump())
        validated = ev.validate_spec(
            spec,
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            known_event_keys=known_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
        # Validate DAG acyclicity upfront before storing.
        ev.evaluate_event_series(
            validated,
            calendar=[],
            series={},
            eligible_series=series_keys,
            referenced_events=refs,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    ts = _now_iso(now)
    row = store.insert_event_version(
        conn,
        key=validated.key,
        definition_json=json.dumps(ev.spec_to_dict(validated), ensure_ascii=False),
        updated_at=ts,
    )
    _unpublish_dependents(conn, validated.key, ts)
    store.bump_generation(conn)
    conn.commit()
    memo.invalidate(conn, "market")
    latest_specs, _, _ = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok)
    return _row_to_model(
        row, conn=conn, latest_specs=latest_specs, fdr_table=fdr_table, chain_ok=chain_ok
    )


@router.get("/api/events/trials", operation_id="listEventTrials")
def list_event_trials_endpoint(
    conn: ReadConn,
    spec_hash: str | None = Query(default=None),
    hypothesis_family: str | None = Query(default=None),
    events_version: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> EventTrialsListResponse:
    chain_valid, chain_errors = store.verify_event_trial_chain(conn)
    fdr_table, families = _safe_current_fdr(conn, chain_ok=chain_valid)
    ver_filter = (
        events_version.strip()
        if events_version is not None and events_version.strip()
        else ev.EVENTS_VERSION
    )
    rows = store.list_event_trials(
        conn,
        spec_hash=spec_hash.strip() if spec_hash and spec_hash.strip() else None,
        hypothesis_family=(
            hypothesis_family.strip() if hypothesis_family and hypothesis_family.strip() else None
        ),
        events_version=ver_filter,
        limit=limit,
    )
    parsed_trials: list[EventTrialModel] = []
    for r in rows:
        model = _try_trial_row_to_model(r)
        if model is not None:
            parsed_trials.append(model)
        else:
            pass
    return EventTrialsListResponse(
        events_version=ev.EVENTS_VERSION,
        oos_start=ev.FINAL_OOS_START,
        chain_valid=chain_valid,
        chain_errors=chain_errors,
        fdr_m_families=fdr_table.m_families,
        fdr_passing_families=fdr_table.passing_families,
        families=families,
        trials=parsed_trials,
    )


@router.post("/api/events/trials", operation_id="runEventTrial")
def run_event_trial_endpoint(
    body: EventTrialCreateRequest, conn: Conn, now: Now
) -> EventTrialResponse:
    fam = body.hypothesis_family.strip()
    if not fam:
        raise HTTPException(status_code=422, detail="hypothesis_family 不能为空")
    else:
        pass
    if body.spec is None and body.event_id is None:
        raise HTTPException(status_code=422, detail="必须提供 spec 或 event_id 之一")
    else:
        pass

    series_keys, state_keys = catalog_keys()
    refs, latest_versions, _ = _latest_specs_and_versions(conn)
    known_keys = frozenset(refs.keys())

    event_row: sqlite3.Row | None = None
    if body.event_id is not None:
        event_row = store.get_event(conn, body.event_id)
        if event_row is None:
            raise HTTPException(status_code=404, detail=f"事件 #{body.event_id} 不存在")
        else:
            pass
    else:
        pass

    try:
        if body.spec is not None:
            raw_spec = ev.spec_from_dict(body.spec.model_dump())
            validated = ev.validate_spec(
                raw_spec,
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                known_event_keys=known_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
            if event_row is not None:
                stored_spec = ev.validate_spec(
                    ev.spec_from_dict(json.loads(event_row["definition"])),
                    available_series=series_keys,
                    eligible_series=series_keys,
                    available_states=state_keys,
                    known_event_keys=known_keys,
                    allowed_targets=EVENT_TARGET_SYMBOLS,
                )
                if ev.compute_spec_hash(validated, referenced_events=refs) != ev.compute_spec_hash(
                    stored_spec, referenced_events=refs
                ):
                    raise ValueError("传入 spec 与 event_id 对应已存事件规格哈希不一致")
                else:
                    pass
            else:
                pass
        else:
            assert event_row is not None
            validated = ev.validate_spec(
                ev.spec_from_dict(json.loads(event_row["definition"])),
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                known_event_keys=known_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
        spec_hash = ev.compute_spec_hash(validated, referenced_events=refs)
        needed = _collect_needed_readings(validated, refs)
        inputs = load_event_inputs(
            conn, needed_readings=needed, target_symbol=validated.target_symbol
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Execute server-side Protocol v2 computation + append-only ledger insert atomically inside
    # one `BEGIN IMMEDIATE` transaction so concurrent calls cannot race on FDR/peek/chain state.
    if conn.in_transaction:
        conn.commit()
    else:
        pass

    ts = _now_iso(now)
    updated_event_row: sqlite3.Row | None = None
    try:
        conn.execute("BEGIN IMMEDIATE")

        chain_ok, chain_errs = store.verify_event_trial_chain(conn)
        if not chain_ok:
            raise HTTPException(
                status_code=409,
                detail=f"试验账本哈希链异常，拒绝写入：{'；'.join(chain_errs[:3])}",
            )
        else:
            pass

        existing_fam = store.get_spec_hash_family(conn, spec_hash)
        if existing_fam is not None and existing_fam != fam:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"spec_hash {spec_hash[:12]} 已绑定假设族「{existing_fam}」，"
                    f"按 Protocol v2 禁止变更为「{fam}」"
                ),
            )
        else:
            pass

        if body.mode == "promote_check":
            promoted_hash = store.get_promoted_spec_in_family(
                conn, fam, events_version=ev.EVENTS_VERSION
            )
            if promoted_hash is not None and promoted_hash != spec_hash:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"假设族「{fam}」已存在晋升通过规格 {promoted_hash[:12]}，"
                        "按 Protocol v2 每族最多晋升 1 个规格"
                    ),
                )
            else:
                pass
        else:
            pass

        prior_rows = store.list_fdr_registered_trials(conn, events_version=ev.EVENTS_VERSION)
        prior_fdr_trials = [
            ev_val.FdrTrialInput(
                spec_hash=str(r["spec_hash"]),
                hypothesis_family=str(r["hypothesis_family"]),
                p_value=float(r["p_value"]),
                is_first_for_hash=bool(r["is_first_for_hash"]),
            )
            for r in prior_rows
        ]
        prior_peeks = store.get_family_oos_peek_count(conn, fam)
        already_has_first = store.has_first_trial_for_hash(
            conn, spec_hash, events_version=ev.EVENTS_VERSION
        )

        v2_report = ev.validate_event_v2(
            validated,
            benchmark_prices=inputs.benchmark_for(validated.target_symbol),
            series=inputs.series,
            states=inputs.states,
            cadences=inputs.cadences,
            avail_rules=inputs.avail_rules,
            eligible_series=series_keys,
            state_members=inputs.state_members,
            referenced_events=refs,
            mode=body.mode,
            oos_start=ev.FINAL_OOS_START,
            hypothesis_family=fam,
            prior_fdr_trials=prior_fdr_trials,
            oos_peek_count=prior_peeks + 1,
        )
        v2_dict = ev.validation_v2_to_dict(v2_report)
        is_first_flag = 1 if (not already_has_first and v2_report.placebo is not None) else 0
        logged_oos_peeks = (
            prior_peeks + 1
            if (body.mode == "promote_check" and v2_report.oos is not None)
            else prior_peeks
        )

        fdr_threshold_val: float | None = None
        if v2_report.spec_fdr is not None:
            fdr_threshold_val = v2_report.spec_fdr.within_family_threshold
        elif v2_report.fdr is not None:
            fdr_threshold_val = v2_report.fdr.bh_threshold
        else:
            pass

        trial_fields: dict[str, Any] = {
            "created_at": ts,
            "events_version": ev.EVENTS_VERSION,
            "spec_hash": spec_hash,
            "spec_json": json.dumps(ev.spec_to_dict(validated), ensure_ascii=False),
            "hypothesis_family": fam,
            "mode": body.mode,
            "actor": body.actor,
            "actor_id": body.actor_id.strip() if body.actor_id and body.actor_id.strip() else None,
            "event_id": body.event_id,
            "data_fingerprint": v2_report.data_fingerprint,
            "dev_start": v2_report.dev_start,
            "dev_end": v2_report.dev_end,
            "oos_start": v2_report.oos_start,
            "oos_end": v2_report.oos_end,
            "primary_horizon": v2_report.primary_horizon,
            "direction": v2_report.direction_sign,
            "n_episodes_dev": v2_report.n_episodes_dev,
            "n_episodes_oos": v2_report.oos.n_episodes if v2_report.oos is not None else None,
            "stat_obs": v2_report.stat_obs,
            "p_value": v2_report.placebo.p_value if v2_report.placebo is not None else None,
            "n_perm": v2_report.placebo.n_perm if v2_report.placebo is not None else None,
            "perm_seed": v2_report.placebo.perm_seed if v2_report.placebo is not None else None,
            "is_first_for_hash": is_first_flag,
            "fdr_m": v2_report.fdr_m_families,
            "fdr_threshold": fdr_threshold_val,
            "fdr_pass": (1 if v2_report.fdr_pass else 0)
            if v2_report.fdr_pass is not None
            else None,
            "dev_pass": (1 if v2_report.dev_pass else 0)
            if v2_report.dev_pass is not None
            else None,
            "oos_pass": (1 if v2_report.oos_pass else 0)
            if v2_report.oos_pass is not None
            else None,
            "oos_peek_count": logged_oos_peeks,
            "verdict": v2_report.verdict,
            "report_json": json.dumps(v2_dict, ensure_ascii=False),
        }
        saved_trial = store.insert_event_trial(conn, fields=trial_fields)

        if event_row is not None:
            # Preserve already-published legacy v1.1 events read-only (keep their v1.1 report and
            # Overview visibility intact) unless this trial promotes them cleanly to v2.0.
            preserve_legacy_v11 = (
                _is_published_legacy_v11(event_row) and v2_report.verdict != "promotable"
            )
            if preserve_legacy_v11:
                updated_event_row = store.get_event(conn, int(event_row["id"]))
            else:
                desc_report = _build_dev_descriptive_report(
                    validated,
                    inputs=inputs,
                    series_keys=series_keys,
                    refs=refs,
                    latest_versions=latest_versions,
                    protocol_v2_override=v2_dict,
                )
                next_status = (
                    "backtested" if event_row["status"] == "draft" else str(event_row["status"])
                )
                conn.execute(
                    "UPDATE events SET status = ?, report = ?, updated_at = ? WHERE id = ?",
                    (
                        next_status,
                        json.dumps(desc_report, ensure_ascii=False),
                        ts,
                        int(event_row["id"]),
                    ),
                )
                updated_event_row = store.get_event(conn, int(event_row["id"]))
        else:
            pass

        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except sqlite3.IntegrityError as exc:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise HTTPException(status_code=409, detail=f"试验账本完整性约束拒收：{exc}") from exc
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    memo.invalidate(conn, "market")
    fdr_table, families = _safe_current_fdr(conn, chain_ok=True)
    fam_summary = next((f for f in families if f.hypothesis_family == fam), None)
    event_model = (
        _row_to_model(updated_event_row, conn=conn, latest_specs=refs, fdr_table=fdr_table)
        if updated_event_row is not None
        else None
    )
    return EventTrialResponse(
        trial=_trial_row_to_model(saved_trial),
        event=event_model,
        fdr_m_families=fdr_table.m_families,
        fdr_passing_families=fdr_table.passing_families,
        current_family_fdr=fam_summary,
    )


@router.get("/api/events/{event_id}/timeline", operation_id="getEventTimeline")
def get_event_timeline_endpoint(event_id: int, conn: ReadConn) -> EventTimelineResponse:
    """Target-symbol historical price series, clustered trigger markers & 21/63d episode ledger.

    Enforces strict anti-OOS-oracle protection: unpublished / non-promotable events are
    truncated strictly to `< FINAL_OOS_START` so the timeline chart cannot leak sealed OOS data.
    """
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass

    series_keys, state_keys = catalog_keys()
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    report = json.loads(row["report"]) if row["report"] else None
    try:
        spec = ev.validate_spec(
            ev.spec_from_dict(json.loads(row["definition"])),
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if isinstance(report, dict):
        refs_ok, pinned_specs, _ = _check_pinned_refs(spec, report, latest_versions, by_kv)
    else:
        refs_ok, pinned_specs = True, {}

    eval_refs = pinned_specs if (refs_ok and pinned_specs) else latest_specs
    try:
        spec_hash = ev.compute_spec_hash(spec, referenced_events=eval_refs)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    chain_ok, _ = store.verify_event_trial_chain(conn)
    promotable = chain_ok and (
        store.find_promotable_trial(conn, spec_hash=spec_hash, events_version=ev.EVENTS_VERSION)
        is not None
    )
    legacy_v11 = _is_published_legacy_v11(row)
    allow_oos = refs_ok and (promotable or legacy_v11)
    oos_truncated = not allow_oos

    try:
        needed = _collect_needed_readings(spec, eval_refs)
        inputs = load_event_inputs(conn, needed_readings=needed, target_symbol=spec.target_symbol)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    raw_bench = inputs.benchmark_for(spec.target_symbol)
    dedup_bench: dict[str, float] = {}
    for d, p in raw_bench:
        if p > 0.0 and math.isfinite(p):
            dedup_bench[d] = float(p)
        else:
            pass
    clean_bench = sorted(dedup_bench.items())

    eval_as_of: str | None
    if oos_truncated:
        dev_cutoff = _dev_cutoff_date()
        clean_bench = [(d, p) for d, p in clean_bench if d <= dev_cutoff]
        eval_as_of = dev_cutoff
    else:
        eval_as_of = clean_bench[-1][0] if clean_bench else None

    dates = [d for d, _ in clean_bench]
    prices = [p for _, p in clean_bench]

    if dates:
        try:
            statuses, _ = ev.evaluate_event_series(
                spec,
                calendar=dates,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=eval_refs,
                as_of=eval_as_of,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        statuses = []

    status_by_date = dict(statuses)
    day_statuses = [status_by_date.get(d, "insufficient_data") for d in dates]

    evaluated_days = sum(1 for st in day_statuses if st != "insufficient_data")
    triggered_indices = [i for i, st in enumerate(day_statuses) if st == "triggered"]

    gap = spec.gate.primary_horizon
    clusters: list[list[int]] = []
    last_trig: int | None = None
    for idx in triggered_indices:
        if last_trig is None or idx - last_trig >= gap:
            clusters.append([idx, idx, 1])
        else:
            clusters[-1][1] = idx
            clusters[-1][2] += 1
        last_trig = idx

    onset_indices = {c[0] for c in clusters}
    ret_21 = ev_val.compute_forward_metrics(prices, 21, "return")
    dd_21 = ev_val.compute_forward_metrics(prices, 21, "drawdown")
    ret_63 = ev_val.compute_forward_metrics(prices, 63, "return")
    dd_63 = ev_val.compute_forward_metrics(prices, 63, "drawdown")

    episodes: list[EventEpisodeRecord] = []
    for ep_i, (start_idx, end_idx, active_days) in enumerate(clusters, start=1):
        start_d = dates[start_idx]
        r21 = ret_21[start_idx]
        d21 = dd_21[start_idx]
        r63 = ret_63[start_idx]
        d63 = dd_63[start_idx]
        episodes.append(
            EventEpisodeRecord(
                episode_index=ep_i,
                start_date=start_d,
                end_date=dates[end_idx],
                active_days=active_days,
                span_days=end_idx - start_idx + 1,
                entry_close=round(prices[start_idx], 4),
                return_21d_pct=round(r21, 2) if r21 is not None else None,
                drawdown_21d_pct=round(d21, 2) if d21 is not None else None,
                return_63d_pct=round(r63, 2) if r63 is not None else None,
                drawdown_63d_pct=round(d63, 2) if d63 is not None else None,
                split="oos" if start_d >= ev.FINAL_OOS_START else "dev",
            )
        )

    first_eval = next(
        (i for i, st in enumerate(day_statuses) if st != "insufficient_data"),
        None,
    )
    chart_start = first_eval if first_eval is not None else max(0, len(dates) - 252)
    price_series = [
        EventTimelinePoint(
            date=dates[i],
            close=round(prices[i], 4),
            triggered=day_statuses[i] == "triggered",
            episode_start=i in onset_indices,
        )
        for i in range(chart_start, len(dates))
    ]

    return EventTimelineResponse(
        event_id=int(row["id"]),
        key=str(row["key"]),
        version=int(row["version"]),
        name=spec.name,
        target_symbol=spec.target_symbol,
        primary_horizon=spec.gate.primary_horizon,
        direction=spec.gate.direction,
        metric=spec.gate.metric,
        as_of=dates[-1] if dates else None,
        oos_start=ev.FINAL_OOS_START,
        oos_truncated=oos_truncated,
        evaluated_days=evaluated_days,
        triggered_days=len(triggered_indices),
        price_series=price_series,
        episodes=episodes,
    )


@router.post("/api/events/{event_id}/backtest", operation_id="backtestEvent")
def backtest_event_endpoint(event_id: int, conn: Conn, now: Now) -> EventBacktestResponse:
    """Dev-only (`< FINAL_OOS_START`) descriptive backtest (no placebo, no OOS, no ledger write)."""
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass
    series_keys, state_keys = catalog_keys()
    refs, latest_versions, _ = _latest_specs_and_versions(conn)
    try:
        spec = ev.validate_spec(
            ev.spec_from_dict(json.loads(row["definition"])),
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
        needed = _collect_needed_readings(spec, refs)
        inputs = load_event_inputs(conn, needed_readings=needed, target_symbol=spec.target_symbol)
        report_dict = _build_dev_descriptive_report(
            spec,
            inputs=inputs,
            series_keys=series_keys,
            refs=refs,
            latest_versions=latest_versions,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if _is_published_legacy_v11(row):
        # Preserve already-published legacy v1.1 rows read-only; return fresh Dev report in-memory.
        chain_ok, _ = store.verify_event_trial_chain(conn)
        fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok)
        return EventBacktestResponse(
            event=_row_to_model(
                row, conn=conn, latest_specs=refs, fdr_table=fdr_table, chain_ok=chain_ok
            ),
            report=report_dict,
        )
    else:
        pass

    updated = store.save_event_backtest(
        conn,
        event_id=event_id,
        report_json=json.dumps(report_dict, ensure_ascii=False),
        updated_at=_now_iso(now),
    )
    store.bump_generation(conn)
    conn.commit()
    memo.invalidate(conn, "market")
    assert updated is not None
    chain_ok, _ = store.verify_event_trial_chain(conn)
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok)
    return EventBacktestResponse(
        event=_row_to_model(
            updated, conn=conn, latest_specs=refs, fdr_table=fdr_table, chain_ok=chain_ok
        ),
        report=report_dict,
    )


@router.post("/api/events/{event_id}/publish", operation_id="publishEvent")
def publish_event_endpoint(event_id: int, conn: Conn, now: Now) -> EventRecordModel:
    """Publish to Overview ONLY if a matching Protocol v2.1 `promotable` ledger row exists."""
    pre_row = store.get_event(conn, event_id)
    if pre_row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass

    series_keys, state_keys = catalog_keys()
    pre_specs, _, _ = _latest_specs_and_versions(conn)
    try:
        pre_spec = ev.validate_spec(
            ev.spec_from_dict(json.loads(pre_row["definition"])),
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Pre-load market/series inputs outside `BEGIN IMMEDIATE` if a descriptive report refresh
    # might be needed so SQLite write locks remain sub-millisecond.
    pre_report = json.loads(pre_row["report"]) if pre_row["report"] else None
    pre_v2 = pre_report.get("protocol_v2") if isinstance(pre_report, dict) else None
    pre_needs_refresh = (
        not isinstance(pre_report, dict)
        or pre_report.get("events_version") != ev.EVENTS_VERSION
        or not isinstance(pre_v2, dict)
        or pre_v2.get("verdict") != "promotable"
    )
    pre_needed = _collect_needed_readings(pre_spec, pre_specs) if pre_needs_refresh else None
    preloaded_inputs = (
        load_event_inputs(conn, needed_readings=pre_needed, target_symbol=pre_spec.target_symbol)
        if pre_needed is not None
        else None
    )

    if conn.in_transaction:
        conn.commit()
    else:
        pass

    ts = _now_iso(now)
    updated: sqlite3.Row | None = None
    latest_specs: dict[str, ev.EventSpec] = {}
    try:
        conn.execute("BEGIN IMMEDIATE")

        row = store.get_event(conn, event_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
        else:
            pass

        chain_ok, chain_errs = store.verify_event_trial_chain(conn)
        if not chain_ok:
            raise HTTPException(
                status_code=409,
                detail=f"试验账本哈希链异常，禁止挂出：{'；'.join(chain_errs[:3])}",
            )
        else:
            pass

        latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
        try:
            spec = ev.validate_spec(
                ev.spec_from_dict(json.loads(row["definition"])),
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
            cur_spec_hash = ev.compute_spec_hash(spec, referenced_events=latest_specs)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        report = json.loads(row["report"]) if row["report"] else None
        if isinstance(report, dict):
            refs_ok, _, ref_reasons = _check_pinned_refs(spec, report, latest_versions, by_kv)
            if not refs_ok:
                raise HTTPException(
                    status_code=409,
                    detail=f"引用事件版本已漂移，禁止挂出：{'；'.join(ref_reasons)}",
                )
            else:
                pass
        else:
            pass

        promotable_trial = store.find_promotable_trial(
            conn, spec_hash=cur_spec_hash, events_version=ev.EVENTS_VERSION
        )
        if promotable_trial is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"缺少与当前规格哈希（{cur_spec_hash[:12]}）匹配的 Protocol "
                    f"{ev.EVENTS_VERSION} 晋升通过（promotable）试验账本记录，禁止挂出"
                ),
            )
        else:
            pass

        # Enforce at most 1 published v2.1 spec per hypothesis_family atomically under write lock.
        target_family = str(promotable_trial["hypothesis_family"])
        for pub_row in store.list_published_events(conn):
            if int(pub_row["id"]) == event_id or str(pub_row["key"]) == str(row["key"]):
                continue
            else:
                pass
            try:
                other_spec = ev.spec_from_dict(json.loads(pub_row["definition"]))
                other_hash = ev.compute_spec_hash(other_spec, referenced_events=latest_specs)
            except ValueError:
                continue
            other_fam = store.get_spec_hash_family(conn, other_hash)
            if other_fam == target_family:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"假设族「{target_family}」已有已挂出事件 "
                        f"{pub_row['key']} v{pub_row['version']}，"
                        "按 Protocol v2 每族最多挂出 1 个规格"
                    ),
                )
            else:
                pass

        cur_v2 = report.get("protocol_v2") if isinstance(report, dict) else None
        needs_report_refresh = (
            not isinstance(report, dict)
            or report.get("events_version") != ev.EVENTS_VERSION
            or not isinstance(cur_v2, dict)
            or cur_v2.get("verdict") != "promotable"
        )
        if needs_report_refresh:
            cur_needed = _collect_needed_readings(spec, latest_specs)
            inputs = (
                preloaded_inputs
                if (
                    preloaded_inputs is not None
                    and pre_needed == cur_needed
                    and pre_spec.target_symbol == spec.target_symbol
                )
                else load_event_inputs(
                    conn, needed_readings=cur_needed, target_symbol=spec.target_symbol
                )
            )
            try:
                desc_report = _build_dev_descriptive_report(
                    spec,
                    inputs=inputs,
                    series_keys=series_keys,
                    refs=latest_specs,
                    latest_versions=latest_versions,
                    protocol_v2_override=json.loads(promotable_trial["report_json"]),
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            store.save_event_backtest(
                conn,
                event_id=event_id,
                report_json=json.dumps(desc_report, ensure_ascii=False),
                updated_at=ts,
            )
        else:
            pass

        updated = store.set_event_status(conn, event_id=event_id, status="published", updated_at=ts)
        store.bump_generation(conn)
        conn.commit()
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

    memo.invalidate(conn, "market")
    assert updated is not None
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=True)
    return _row_to_model(
        updated, conn=conn, latest_specs=latest_specs, fdr_table=fdr_table, chain_ok=True
    )


@router.post("/api/events/{event_id}/unpublish", operation_id="unpublishEvent")
def unpublish_event_endpoint(event_id: int, conn: Conn, now: Now) -> EventRecordModel:
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass
    updated = store.set_event_status(
        conn, event_id=event_id, status="unpublished", updated_at=_now_iso(now)
    )
    store.bump_generation(conn)
    conn.commit()
    memo.invalidate(conn, "market")
    assert updated is not None
    latest_specs, _, _ = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok)
    return _row_to_model(
        updated, conn=conn, latest_specs=latest_specs, fdr_table=fdr_table, chain_ok=chain_ok
    )
