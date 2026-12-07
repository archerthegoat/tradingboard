"""Declarative macro/micro event backtest API & shared Overview prompt evaluator (TB-P4).

Completely independent of frozen 1.0 `domain/backtest.py` and `backtest_runs`.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.data import fred as fred_data
from app.data import store
from app.deps import Conn, Now, ReadConn
from app.domain import events as ev
from app.domain import market as market_domain
from app.domain import risk
from app.domain.bars import Bar
from app.domain.calendar import AvailRule
from app.domain.market import Series
from app.screens import memo
from app.universe import SECTOR_ETFS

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
    ("HYG_IEF", "HYG ÷ IEF", "daily", "credit"),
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


class EventRecordModel(BaseModel):
    id: int
    key: str
    version: int
    status: EventStatus
    definition: dict[str, Any]
    report: dict[str, Any] | None
    updated_at: str


class EventsListResponse(BaseModel):
    events_version: str
    catalog: list[CatalogItem]
    events: list[EventRecordModel]


class EventBacktestResponse(BaseModel):
    event: EventRecordModel
    report: dict[str, Any]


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
) -> EventInputs:
    """Load point-in-time market, channel, and sector series (+ optional RO legacy bars)."""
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
        "HYG_IEF": market_domain.ratio(closes("HYG"), closes("IEF")),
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
    avail_rules: dict[str, AvailRule] = {"BAA10Y": fred_data.SPECS["BAA10Y"].avail_rule}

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
        states[state_key] = [(day.date, day.channels[ch_key]) for day in replayed]
        cadences[state_key] = "daily"
        state_members[state_key] = reading_keys

    return EventInputs(
        benchmark_spx=spx,
        series=series,
        states=states,
        cadences=cadences,
        avail_rules=avail_rules,
        state_members=state_members,
    )


def _row_to_model(row: sqlite3.Row) -> EventRecordModel:
    return EventRecordModel(
        id=int(row["id"]),
        key=str(row["key"]),
        version=int(row["version"]),
        status=row["status"],
        definition=json.loads(row["definition"]),
        report=json.loads(row["report"]) if row["report"] else None,
        updated_at=str(row["updated_at"]),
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
    _, latest_versions, by_kv = _latest_specs_and_versions(conn)
    parsed: list[tuple[sqlite3.Row, ev.EventSpec, dict[str, Any], dict[str, ev.EventSpec]]] = []
    needed: set[str] = set()
    for row in published_rows:
        report = json.loads(row["report"]) if row["report"] else None
        if not _gate_is_valid(report):
            continue
        else:
            pass
        try:
            spec = ev.validate_spec(
                ev.spec_from_dict(json.loads(row["definition"])),
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
            )
        except ValueError:
            continue
        refs_ok, pinned_specs, _ = _check_pinned_refs(spec, report, latest_versions, by_kv)
        if not refs_ok:
            continue
        else:
            pass
        parsed.append((row, spec, report, pinned_specs))
        needed.update(_collect_needed_readings(spec, pinned_specs))

    if not parsed:
        return []
    else:
        pass

    inputs = load_event_inputs(conn, needed_readings=frozenset(needed))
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


@router.get("/api/events", operation_id="listEvents")
def list_events_endpoint(conn: ReadConn) -> EventsListResponse:
    return EventsListResponse(
        events_version=ev.EVENTS_VERSION,
        catalog=catalog_items(),
        events=[_row_to_model(row) for row in store.list_events(conn)],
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
    return _row_to_model(row)


@router.post("/api/events/{event_id}/backtest", operation_id="backtestEvent")
def backtest_event_endpoint(event_id: int, conn: Conn, now: Now) -> EventBacktestResponse:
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
        )
        needed = _collect_needed_readings(spec, refs)
        inputs = load_event_inputs(conn, needed_readings=needed)
        report = ev.backtest_event(
            spec,
            benchmark_prices=inputs.benchmark_spx,
            series=inputs.series,
            states=inputs.states,
            cadences=inputs.cadences,
            avail_rules=inputs.avail_rules,
            eligible_series=series_keys,
            state_members=inputs.state_members,
            referenced_events=refs,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    report_dict = ev.report_to_dict(report)
    report_dict["referenced_event_versions"] = _transitive_ref_versions(spec, refs, latest_versions)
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
    return EventBacktestResponse(event=_row_to_model(updated), report=report_dict)


@router.post("/api/events/{event_id}/publish", operation_id="publishEvent")
def publish_event_endpoint(event_id: int, conn: Conn, now: Now) -> EventRecordModel:
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass
    if row["status"] == "draft":
        raise HTTPException(status_code=409, detail="该事件仍为草稿状态，须先运行回测并通过硬门槛")
    else:
        pass
    report = json.loads(row["report"]) if row["report"] else None
    if not isinstance(report, dict):
        raise HTTPException(status_code=409, detail="该事件尚未运行回测，禁止挂出")
    else:
        pass

    if not _gate_is_valid(report):
        gate = report.get("gate", {})
        reasons = gate.get("reasons") or [
            f"未满足默认硬门槛（{ev.MIN_PRIMARY_HORIZON}日样本≥{ev.MIN_GATE_SAMPLES}、"
            f"独立事件≥{ev.MIN_INDEPENDENT_EPISODES}轮、中位差≥{ev.MIN_GATE_SPREAD_PP}pp）"
        ]
        raise HTTPException(
            status_code=409,
            detail=f"回测未通过硬门槛，禁止挂出：{'；'.join(str(r) for r in reasons)}",
        )
    else:
        pass

    series_keys, state_keys = catalog_keys()
    _, latest_versions, by_kv = _latest_specs_and_versions(conn)
    try:
        spec = ev.validate_spec(
            ev.spec_from_dict(json.loads(row["definition"])),
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    refs_ok, _, ref_reasons = _check_pinned_refs(spec, report, latest_versions, by_kv)
    if not refs_ok:
        raise HTTPException(
            status_code=409,
            detail=f"引用事件版本已漂移，禁止挂出：{'；'.join(ref_reasons)}",
        )
    else:
        pass

    updated = store.set_event_status(
        conn, event_id=event_id, status="published", updated_at=_now_iso(now)
    )
    store.bump_generation(conn)
    conn.commit()
    memo.invalidate(conn, "market")
    assert updated is not None
    return _row_to_model(updated)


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
    return _row_to_model(updated)
