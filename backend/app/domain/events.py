"""Declarative event-stream evaluation and point-in-time forward backtest engine (TB-P4).

Strictly pure Python with zero I/O, zero pandas/numpy, and zero lookahead.
Shared identically between `tb event-backtest --spec`, `/api/events/{id}/backtest`,
and live Overview event prompts on `GET /api/screens/market`.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right, insort
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from app.domain import events_validation as ev_val
from app.domain import risk
from app.domain import sector_fundamentals as sec_fund
from app.domain.calendar import AvailRule, available_on, expected_obs_date
from app.domain.market import ChangeMode, Series

EVENTS_VERSION = ev_val.PROTOCOL_V2_VERSION
PROTOCOL_V2_VERSION = ev_val.PROTOCOL_V2_VERSION
BAA10Y_CREDIT_FALLBACK_HIGH_PCT = 2.75
FINAL_OOS_START = ev_val.FINAL_OOS_START
DEFAULT_TARGET_SYMBOL = "SPX"

# Hard-threshold floors (docs/research/index-events.md & docs/modules/events.md).
# An event spec may tighten these floors, never loosen them.
MIN_GATE_SAMPLES = 100
MIN_GATE_SPREAD_PP = 1.5
MIN_PRIMARY_HORIZON = 63
MIN_INDEPENDENT_EPISODES = 4
DEFAULT_HORIZONS: tuple[int, ...] = (5, 21, 63, 126, 252)
CONFLUENCE_WINDOW_DAYS = 5
CONFLUENCE_MIN_DESCRIPTIVE_EPISODES = 8

# Series permanently ineligible for `/events` historical backtesting (Wave 2C-1 hard guard):
# - Short-history / monetary plumbing series (`SOFR`, `IORB`, `IOER`, `RPONTSYD`, `RRPONTSYD`,
#   `WRESBAL`, `WALCL`, `WDTGAL`) are descriptive context only (`predictive_validity = NO-GO`).
# - Chicago Fed financial condition series (`NFCI`, `ANFCI`, `NFCILEVERAGE`) revise full history
#   weekly without ALFRED vintages (revision look-ahead risk).
# - `cot_snapshots` / `COT_*` carry Tuesday holdings released Friday -> Monday available only.
INELIGIBLE_SERIES_REASONS: dict[str, str] = {
    "SOFR": "货币市场管道利率（2018+ 样本短，纯描述性，不可用于历史回测）",
    "IORB": "美联储管理利率（2021-07+，纯描述性，不可用于历史回测）",
    "IOER": "已停更历史管理利率（2008..2021-07，纯描述性，不可用于历史回测）",
    "RPONTSYD": "常备回购便利/临时公开市场回购动用（纯描述性管道指标，不可用于历史回测）",
    "RRPONTSYD": "隔夜逆回购缓冲（纯描述性管道指标，不可用于历史回测）",
    "WRESBAL": "H.4.1 银行准备金周均（纯描述性管道指标，不可用于历史回测）",
    "WALCL": "H.4.1 美联储总资产（仅作拆解展示，不可用于历史回测）",
    "WDTGAL": "H.4.1 财政部 TGA 账户（仅作拆解展示，不可用于历史回测）",
    "NFCI": "每周重估全历史且无 ALFRED vintage（存在修订前瞻偏差，不可用于历史回测）",
    "ANFCI": "每周重估全历史且无 ALFRED vintage（存在修订前瞻偏差，不可用于历史回测）",
    "NFCILEVERAGE": "偏重季频 Z.1 且每周重估全历史（存在修订前瞻偏差，不可用于历史回测）",
    "COT_SNAPSHOTS": "CFTC COT 为周二持仓/周五公布→周一可用，仅作描述性现状展示，不可用于历史回测",
}


def is_series_ineligible(reading: str) -> str | None:
    """Return rejection reason if `reading` is explicitly barred from `/events` backtesting."""
    cleaned = reading.strip()
    upper = cleaned.upper()
    if upper in INELIGIBLE_SERIES_REASONS:
        return INELIGIBLE_SERIES_REASONS[upper]
    elif upper.startswith("COT_"):
        return INELIGIBLE_SERIES_REASONS["COT_SNAPSHOTS"]
    else:
        return None


# Maximum calendar-day lag allowed during historical point-in-time carry-forward.
MAX_LAG_DAYS: dict[str, int] = {"daily": 5, "weekly": 14, "monthly": 80}

# Imperative trading words forbidden in objective status prompt text.
FORBIDDEN_PROMPT_WORDS: tuple[str, ...] = (
    "买入",
    "卖出",
    "加仓",
    "清仓",
    "减仓",
    "做多",
    "做空",
    "抄底买",
    "all-in",
)

ConditionKind = Literal[
    "percentile",
    "change",
    "drawdown_from_high",
    "value",
    "channel_state",
    "event_ref",
]
CompareOp = Literal["gt", "ge", "lt", "le"]
StateOp = Literal["is", "is_not"]
RefOp = Literal["is_true", "is_false"]
GateMetric = Literal["return", "drawdown"]
GateDirection = Literal["better", "worse"]
ControlMode = Literal["non_triggered", "condition_subset"]
DayStatus = Literal["triggered", "not_triggered", "insufficient_data"]
LiveStatus = Literal["triggered", "not_triggered", "data_incomplete"]
Cadence = Literal["daily", "weekly", "monthly"]
EventCategory = Literal[
    "macro_valuation",
    "volatility_tail",
    "credit_liquidity",
    "sector_fundamental",
    "breadth_rotation",
    "custom",
]

VALID_COMPARE_OPS = frozenset({"gt", "ge", "lt", "le"})
VALID_STATE_OPS = frozenset({"is", "is_not"})
VALID_REF_OPS = frozenset({"is_true", "is_false"})
VALID_RISK_STATES = frozenset({"normal", "alert", "high"})
VALID_METRICS = frozenset({"return", "drawdown"})
VALID_DIRECTIONS = frozenset({"better", "worse"})
VALID_CONTROL_MODES = frozenset({"non_triggered", "condition_subset"})
VALID_EVENT_CATEGORIES = frozenset(
    {
        "macro_valuation",
        "volatility_tail",
        "credit_liquidity",
        "sector_fundamental",
        "breadth_rotation",
        "custom",
    }
)

_VOLATILITY_READINGS = frozenset(
    {
        "VIX",
        "VIX_RATIO",
        "VIX9D",
        "VIX3M",
        "VIX6M",
        "VXN",
        "SKEW",
        "MOVE",
        "CHANNEL_VOLATILITY",
        "STATE_VIX",
        "STATE_VIX_RATIO",
        "STATE_MOVE",
    }
)
_CREDIT_LIQ_READINGS = frozenset(
    {
        "HY_OAS",
        "BAA10Y",
        "AAA10Y",
        "BAA_AAA",
        "HYG_IEF",
        "DXY",
        "USDJPY",
        "CHANNEL_CREDIT",
        "STATE_HY_OAS",
        "STATE_HYG_IEF",
        "STATE_USDJPY",
    }
)
_MACRO_VAL_READINGS = frozenset(
    {
        "SPX_CAPE",
        "SPX_ERP",
        "US10Y",
        "US2Y",
        "US3M",
        "US30Y",
        "REAL10Y",
        "CURVE",
        "CURVE_2Y",
        "GOLD",
        "SILVER",
        "COPPER",
        "WTI",
        "COPPER_GOLD",
    }
)
_BREADTH_READINGS = frozenset(
    {
        "RUT_NDX",
        "RSP",
        "IWM",
        "RUT",
        "RSP_EXCESS",
        "SMH_EXCESS",
        "XLK_EXCESS",
        "XLI_EXCESS",
        "DJI_EXCESS",
    }
)


def infer_event_category(conditions: Sequence[EventCondition]) -> EventCategory:
    """Deterministically infer a 6-bucket category from condition readings for legacy specs."""
    readings = [c.reading.strip().upper() for c in conditions if c.kind != "event_ref"]
    if any(r.startswith(sec_fund.SECTOR_FUNDAMENTAL_PREFIXES) for r in readings):
        return "sector_fundamental"
    elif any(r in _CREDIT_LIQ_READINGS for r in readings):
        return "credit_liquidity"
    elif any(r in _VOLATILITY_READINGS for r in readings):
        return "volatility_tail"
    elif any(r in _MACRO_VAL_READINGS for r in readings):
        return "macro_valuation"
    elif any(
        r in _BREADTH_READINGS or r.startswith(("SECTOR_REL_", "SECTOR_RVOL_")) for r in readings
    ):
        return "breadth_rotation"
    else:
        return "custom"


def reading_root(reading: str) -> str:
    """Map a catalog reading key to its primary underlying factor root for orthogonality."""
    raw = reading.strip().upper()
    if ":" in raw:
        prefix, sym = raw.split(":", 1)
        if prefix.startswith("SECTOR_"):
            return f"SECTOR:{sym}"
        else:
            return raw
    elif raw in {
        "VIX",
        "VIX_RATIO",
        "VIX9D",
        "VIX3M",
        "VIX6M",
        "VXN",
        "SKEW",
        "STATE_VIX",
        "STATE_VIX_RATIO",
        "CHANNEL_VOLATILITY",
    }:
        return "VOL_VIX"
    elif raw in {"MOVE", "STATE_MOVE"}:
        return "VOL_MOVE"
    elif raw in {
        "HY_OAS",
        "HYG_IEF",
        "BAA10Y",
        "AAA10Y",
        "BAA_AAA",
        "CHANNEL_CREDIT",
        "STATE_HY_OAS",
        "STATE_HYG_IEF",
    }:
        return "CREDIT"
    elif raw in {"SPX", "SPY", "STATE_SPX", "CHANNEL_TREND"}:
        return "EQUITY_SPX"
    elif raw in {"SPX_CAPE", "SPX_ERP"}:
        return "VAL_CAPE"
    elif raw in {"US10Y", "US2Y", "US3M", "US30Y", "REAL10Y", "CURVE", "CURVE_2Y"}:
        return "RATES"
    elif raw in {"DXY", "USDJPY", "STATE_USDJPY"}:
        return "FX_LIQ"
    elif raw.endswith("_EXCESS"):
        return f"SECTOR:{raw[:-7]}"
    elif raw in {"GOLD", "SILVER", "COPPER", "WTI", "COPPER_GOLD"}:
        return "COMMODITIES"
    else:
        return raw


@dataclass(frozen=True)
class EventCondition:
    """One declarative point-in-time predicate in an event's AND list."""

    kind: ConditionKind
    reading: str
    op: str
    threshold: float | None = None
    window: int | None = None
    change_mode: ChangeMode = "pct"
    target_state: str | None = None


@dataclass(frozen=True)
class GateConfig:
    """Pre-declared pass/fail bar for an event. Floors cannot be loosened."""

    metric: GateMetric = "return"
    direction: GateDirection = "better"
    primary_horizon: int = MIN_PRIMARY_HORIZON
    min_samples: int = MIN_GATE_SAMPLES
    min_spread_pp: float = MIN_GATE_SPREAD_PP
    min_independent_episodes: int = MIN_INDEPENDENT_EPISODES


@dataclass(frozen=True)
class EventSpec:
    """Complete declarative definition of one macro/micro event."""

    key: str
    name: str
    rationale: str
    conditions: tuple[EventCondition, ...]
    gate: GateConfig
    prompt_active: str
    prompt_inactive: str
    control_mode: ControlMode = "non_triggered"
    control_condition_index: int | None = None
    invalidation_conditions: tuple[str, ...] = ()
    target_symbol: str = DEFAULT_TARGET_SYMBOL
    category: EventCategory | None = None


@dataclass(frozen=True)
class HorizonBucketStats:
    sample_count: int
    win_rate_pct: float | None
    median_return_pct: float | None
    mean_return_pct: float | None
    median_drawdown_pct: float | None
    max_drawdown_pct: float | None
    median_runup_pct: float | None = None
    max_runup_pct: float | None = None
    payoff_ratio: float | None = None
    profit_factor: float | None = None


@dataclass(frozen=True)
class HorizonComparison:
    horizon_days: int
    triggered: HorizonBucketStats
    control: HorizonBucketStats
    unconditional: HorizonBucketStats
    spread_median_return_pp: float | None
    spread_median_drawdown_pp: float | None


@dataclass(frozen=True)
class GateEvaluation:
    metric: GateMetric
    direction: GateDirection
    primary_horizon: int
    min_samples: int
    min_spread_pp: float
    min_independent_episodes: int
    observed_samples: int
    observed_spread_pp: float | None
    observed_episodes: int
    passed: bool
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class EventBacktestReport:
    events_version: str
    event_key: str
    name: str
    rationale: str
    date_start: str | None
    date_end: str | None
    total_calendar_days: int
    evaluated_days: int
    insufficient_days: int
    triggered_days: int
    control_days: int
    control_mode: ControlMode
    independent_episodes: int
    horizons: tuple[HorizonComparison, ...]
    gate: GateEvaluation
    overfitting_warnings: tuple[str, ...]
    invalidation_conditions: tuple[str, ...]
    target_symbol: str = DEFAULT_TARGET_SYMBOL
    category: EventCategory = "custom"


@dataclass(frozen=True)
class LiveEventEvaluation:
    event_key: str
    name: str
    status: LiveStatus
    triggered: bool
    prompt: str
    as_of: str | None
    data_as_of: str | None
    lagging_readings: tuple[str, ...]


@dataclass(frozen=True)
class _IndexedSeries:
    dates: tuple[str, ...]
    avail_dates: tuple[str, ...]
    values: tuple[float, ...]
    cadence: Cadence
    avail_rule: AvailRule = "t0"


@dataclass(frozen=True)
class _IndexedStates:
    dates: tuple[str, ...]
    states: tuple[risk.State, ...]
    cadence: Cadence
    member_series: tuple[str, ...]


def fill_credit_channel_with_baa10y(
    credit_history: risk.History,
    baa10y: Series,
    *,
    avail_rule: AvailRule = "t1",
    high_threshold: float = BAA10Y_CREDIT_FALLBACK_HIGH_PCT,
) -> risk.History:
    """Fill historical `'unknown'` `CHANNEL_CREDIT` days strictly causally from `BAA10Y`.

    Leaves every day where primary credit readings (`HY_OAS` / `HYG_IEF`) already produced a
    non-unknown state 100% untouched. Applies `available_on(..., avail_rule)` (T+1 for FRED
    `BAA10Y`) and the standard daily staleness ceiling (`MAX_LAG_DAYS['daily'] = 5` days),
    mapping into the two-state `{normal, high}` credit stress regime matching post-2007 single-
    member `HYG_IEF` behavior (avoiding a pre-2007 sparse `'alert'` island).
    """
    if not credit_history or not baa10y:
        return list(credit_history)
    else:
        pass

    by_avail: dict[str, float] = {}
    for obs_day, val in sorted(baa10y, key=lambda item: item[0]):
        if not math.isfinite(val):
            continue
        else:
            pass
        avail_day = available_on(obs_day, avail_rule)
        by_avail[avail_day] = float(val)

    if not by_avail:
        return list(credit_history)
    else:
        pass

    avail_dates = sorted(by_avail)
    avail_vals = [by_avail[d] for d in avail_dates]
    max_lag = MAX_LAG_DAYS["daily"]

    filled: risk.History = []
    for day, state in credit_history:
        if state != "unknown":
            filled.append((day, state))
            continue
        else:
            pass
        pos = bisect_right(avail_dates, day) - 1
        if pos >= 0 and _lag_days(avail_dates[pos], day) <= max_lag:
            fallback_state: risk.State = "high" if avail_vals[pos] >= high_threshold else "normal"
            filled.append((day, fallback_state))
        else:
            filled.append((day, "unknown"))
    return filled


def _parse_day(raw: str) -> date:
    return date.fromisoformat(raw[:10])


def _lag_days(earlier: str, later: str) -> int:
    return (_parse_day(later) - _parse_day(earlier)).days


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    else:
        return (ordered[mid - 1] + ordered[mid]) / 2.0


def _compare_numeric(val: float, op: str, threshold: float) -> bool:
    if op == "gt":
        return val > threshold
    elif op == "ge":
        return val >= threshold
    elif op == "lt":
        return val < threshold
    elif op == "le":
        return val <= threshold
    else:
        raise ValueError(f"不支持的数值比较符：{op}")


def _check_prompt_text(label: str, text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        raise ValueError(f"{label}不能为空")
    else:
        pass
    lowered = cleaned.lower()
    for word in FORBIDDEN_PROMPT_WORDS:
        if word in lowered:
            raise ValueError(f"{label}不可包含交易下单指令词「{word}」，仅描述客观状态")
        else:
            pass
    return cleaned


def validate_spec(
    spec: EventSpec,
    *,
    available_series: frozenset[str] | None = None,
    eligible_series: frozenset[str] | None = None,
    available_states: frozenset[str] | None = None,
    known_event_keys: frozenset[str] | None = None,
    allowed_targets: frozenset[str] | None = None,
) -> EventSpec:
    """Validate structural, mathematical, eligibility, and hard-gate invariants of an EventSpec."""
    key = spec.key.strip()
    if not key:
        raise ValueError("事件 key 不能为空")
    else:
        pass
    name = spec.name.strip()
    if not name:
        raise ValueError("事件名称不能为空")
    else:
        pass
    target_symbol = (
        spec.target_symbol.strip().upper()
        if isinstance(spec.target_symbol, str) and spec.target_symbol.strip()
        else DEFAULT_TARGET_SYMBOL
    )
    if allowed_targets is not None and target_symbol not in allowed_targets:
        raise ValueError(f"不支持的事件目标标的 target_symbol：{target_symbol}")
    else:
        pass
    rationale = spec.rationale.strip()
    if not rationale:
        raise ValueError("经济原理 rationale 不能为空")
    else:
        pass
    prompt_active = _check_prompt_text("触发提示 prompt_active", spec.prompt_active)
    prompt_inactive = _check_prompt_text("未触发提示 prompt_inactive", spec.prompt_inactive)

    if not spec.conditions:
        raise ValueError("事件至少需要 1 条条件")
    else:
        pass
    if spec.control_mode not in VALID_CONTROL_MODES:
        raise ValueError(f"不支持的对照组模式：{spec.control_mode}")
    else:
        pass
    if spec.control_mode == "condition_subset":
        idx = spec.control_condition_index
        if idx is None or idx < 0 or idx >= len(spec.conditions):
            raise ValueError("condition_subset 对照组必须指定合法的 control_condition_index")
        else:
            pass
    else:
        pass

    gate = spec.gate
    if gate.metric not in VALID_METRICS:
        raise ValueError(f"不支持的回测指标：{gate.metric}")
    else:
        pass
    if gate.direction not in VALID_DIRECTIONS:
        raise ValueError(f"不支持的预示方向：{gate.direction}")
    else:
        pass
    if gate.primary_horizon < MIN_PRIMARY_HORIZON:
        raise ValueError(f"主核对窗口 primary_horizon 不可低于 {MIN_PRIMARY_HORIZON} 个交易日")
    else:
        pass
    if gate.min_samples < MIN_GATE_SAMPLES:
        raise ValueError(f"通过标准样本量 min_samples 不可低于 {MIN_GATE_SAMPLES}")
    else:
        pass
    if not math.isfinite(gate.min_spread_pp) or gate.min_spread_pp < MIN_GATE_SPREAD_PP:
        raise ValueError(f"通过标准中位差 min_spread_pp 不可低于 {MIN_GATE_SPREAD_PP} 个百分点")
    else:
        pass
    if gate.min_independent_episodes < MIN_INDEPENDENT_EPISODES:
        raise ValueError(
            f"通过标准最少独立事件轮次 min_independent_episodes 不可低于 {MIN_INDEPENDENT_EPISODES}"
        )
    else:
        pass

    for idx, cond in enumerate(spec.conditions):
        _validate_condition(
            cond,
            idx,
            self_key=key,
            available_series=available_series,
            eligible_series=eligible_series,
            available_states=available_states,
            known_event_keys=known_event_keys,
        )

    invalidations = tuple(item.strip() for item in spec.invalidation_conditions if item.strip())
    if spec.category is None:
        resolved_category: EventCategory = infer_event_category(spec.conditions)
    elif isinstance(spec.category, str) and spec.category.strip() in VALID_EVENT_CATEGORIES:
        resolved_category = spec.category.strip()  # type: ignore[assignment]
    else:
        raise ValueError(f"不支持的事件分类 category：{spec.category}")
    return EventSpec(
        key=key,
        name=name,
        rationale=rationale,
        conditions=spec.conditions,
        gate=gate,
        prompt_active=prompt_active,
        prompt_inactive=prompt_inactive,
        control_mode=spec.control_mode,
        control_condition_index=spec.control_condition_index,
        invalidation_conditions=invalidations,
        target_symbol=target_symbol,
        category=resolved_category,
    )


def _validate_condition(
    cond: EventCondition,
    idx: int,
    *,
    self_key: str,
    available_series: frozenset[str] | None,
    eligible_series: frozenset[str] | None,
    available_states: frozenset[str] | None,
    known_event_keys: frozenset[str] | None,
) -> None:
    if not cond.reading or not cond.reading.strip():
        raise ValueError(f"条件 #{idx} 缺少读数 reading")
    else:
        pass

    if cond.kind in ("percentile", "change", "drawdown_from_high", "value"):
        if cond.op not in VALID_COMPARE_OPS:
            raise ValueError(f"条件 #{idx} 数值比较符无效：{cond.op}")
        else:
            pass
        if cond.threshold is None or not math.isfinite(cond.threshold):
            raise ValueError(f"条件 #{idx} 必须提供有限数值门槛 threshold")
        else:
            pass
        ineligible_reason = is_series_ineligible(cond.reading)
        if ineligible_reason is not None:
            raise ValueError(
                f"条件 #{idx} 引用的序列不合格（events_eligible=False）："
                f"{cond.reading}（{ineligible_reason}）"
            )
        else:
            pass
        if eligible_series is not None and cond.reading not in eligible_series:
            raise ValueError(
                f"条件 #{idx} 引用的序列不在事件回测合格白名单（events_eligible）内：{cond.reading}"
            )
        else:
            pass
        if available_series is not None and cond.reading not in available_series:
            raise ValueError(f"条件 #{idx} 引用了未知序列读数：{cond.reading}")
        else:
            pass

        if cond.kind == "percentile":
            if cond.window is None or cond.window < 2:
                raise ValueError(f"条件 #{idx} percentile 的 window 必须 ≥ 2")
            else:
                pass
            if cond.threshold < 0.0 or cond.threshold > 100.0:
                raise ValueError(f"条件 #{idx} percentile 的 threshold 必须在 [0, 100]")
            else:
                pass
        elif cond.kind == "change":
            if cond.window is None or cond.window < 1:
                raise ValueError(f"条件 #{idx} change 的 window 必须 ≥ 1")
            else:
                pass
            if cond.change_mode not in ("pct", "diff"):
                raise ValueError(f"条件 #{idx} change_mode 无效：{cond.change_mode}")
            else:
                pass
        elif cond.kind == "drawdown_from_high":
            if cond.window is None or cond.window < 2:
                raise ValueError(f"条件 #{idx} drawdown_from_high 的 window 必须 ≥ 2")
            else:
                pass
            if cond.threshold > 0.0:
                raise ValueError(
                    f"条件 #{idx} drawdown_from_high 的 threshold 应 ≤ 0（如 -10 表示回撤 10%）"
                )
            else:
                pass
        else:
            pass
    elif cond.kind == "channel_state":
        if cond.op not in VALID_STATE_OPS:
            raise ValueError(f"条件 #{idx} channel_state 比较符无效：{cond.op}")
        else:
            pass
        if cond.target_state not in VALID_RISK_STATES:
            raise ValueError(f"条件 #{idx} channel_state 目标档位无效：{cond.target_state}")
        else:
            pass
        if available_states is not None and cond.reading not in available_states:
            raise ValueError(f"条件 #{idx} 引用了未知渠道/规则状态：{cond.reading}")
        else:
            pass
    elif cond.kind == "event_ref":
        if cond.op not in VALID_REF_OPS:
            raise ValueError(f"条件 #{idx} event_ref 比较符无效：{cond.op}")
        else:
            pass
        if cond.reading == self_key:
            raise ValueError(f"条件 #{idx} 不能自引用事件 {self_key}")
        else:
            pass
        if known_event_keys is not None and cond.reading not in known_event_keys:
            raise ValueError(f"条件 #{idx} 引用了未定义的事件：{cond.reading}")
        else:
            pass
    else:
        raise ValueError(f"条件 #{idx} 不支持的类型：{cond.kind}")


def _parse_strict_float(raw: Any, label: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"{label} 必须为有限数值")
    else:
        pass
    val = float(raw)
    if not math.isfinite(val):
        raise ValueError(f"{label} 必须为有限数值")
    else:
        return val


def _parse_strict_int(raw: Any, label: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"{label} 必须为整数")
    else:
        return int(raw)


def spec_from_dict(raw: Mapping[str, Any]) -> EventSpec:
    """Parse an EventSpec from a JSON-compatible dictionary."""
    if not isinstance(raw, Mapping):
        raise ValueError("事件规格必须为 JSON 对象")
    else:
        pass

    raw_conds = raw.get("conditions")
    if not isinstance(raw_conds, list) or not raw_conds:
        raise ValueError("conditions 必须为非空数组")
    else:
        pass

    conds: list[EventCondition] = []
    for idx, item in enumerate(raw_conds):
        if not isinstance(item, Mapping):
            raise ValueError(f"条件 #{idx} 必须为对象")
        else:
            pass
        threshold_raw = item.get("threshold")
        threshold = (
            _parse_strict_float(threshold_raw, f"条件 #{idx} threshold")
            if threshold_raw is not None
            else None
        )
        window_raw = item.get("window")
        window = (
            _parse_strict_int(window_raw, f"条件 #{idx} window") if window_raw is not None else None
        )
        conds.append(
            EventCondition(
                kind=str(item.get("kind", "")),  # type: ignore[arg-type]
                reading=str(item.get("reading", "")),
                op=str(item.get("op", "")),
                threshold=threshold,
                window=window,
                change_mode=str(item.get("change_mode", "pct")),  # type: ignore[arg-type]
                target_state=(
                    str(item["target_state"]) if item.get("target_state") is not None else None
                ),
            )
        )

    raw_gate = raw.get("gate")
    if raw_gate is None:
        gate_map: Mapping[str, Any] = {}
    elif isinstance(raw_gate, Mapping):
        gate_map = raw_gate
    else:
        raise ValueError("gate 必须为 JSON 对象")
    gate = GateConfig(
        metric=str(gate_map.get("metric", "return")),  # type: ignore[arg-type]
        direction=str(gate_map.get("direction", "better")),  # type: ignore[arg-type]
        primary_horizon=_parse_strict_int(
            gate_map.get("primary_horizon", MIN_PRIMARY_HORIZON),
            "gate.primary_horizon",
        ),
        min_samples=_parse_strict_int(
            gate_map.get("min_samples", MIN_GATE_SAMPLES),
            "gate.min_samples",
        ),
        min_spread_pp=_parse_strict_float(
            gate_map.get("min_spread_pp", MIN_GATE_SPREAD_PP),
            "gate.min_spread_pp",
        ),
        min_independent_episodes=_parse_strict_int(
            gate_map.get("min_independent_episodes", MIN_INDEPENDENT_EPISODES),
            "gate.min_independent_episodes",
        ),
    )

    raw_inval = raw.get("invalidation_conditions", [])
    if isinstance(raw_inval, list):
        invalidations = tuple(str(x) for x in raw_inval)
    else:
        raise ValueError("invalidation_conditions 必须为字符串数组")

    ctrl_idx_raw = raw.get("control_condition_index")
    ctrl_idx = (
        _parse_strict_int(ctrl_idx_raw, "control_condition_index")
        if ctrl_idx_raw is not None
        else None
    )

    raw_target = raw.get("target_symbol")
    if raw_target is None:
        target_sym = DEFAULT_TARGET_SYMBOL
    elif isinstance(raw_target, str):
        target_sym = raw_target.strip().upper() or DEFAULT_TARGET_SYMBOL
    else:
        raise ValueError("target_symbol 必须为字符串")

    raw_cat = raw.get("category")
    if raw_cat is None:
        parsed_cat: EventCategory | None = None
    elif isinstance(raw_cat, str):
        cleaned_cat = raw_cat.strip()
        if not cleaned_cat:
            parsed_cat = None
        elif cleaned_cat in VALID_EVENT_CATEGORIES:
            parsed_cat = cleaned_cat  # type: ignore[assignment]
        else:
            raise ValueError(f"不支持的事件分类 category：{raw_cat}")
    else:
        raise ValueError("category 必须为字符串")

    return validate_spec(
        EventSpec(
            key=str(raw.get("key", "")),
            name=str(raw.get("name", "")),
            rationale=str(raw.get("rationale", "")),
            conditions=tuple(conds),
            gate=gate,
            prompt_active=str(raw.get("prompt_active", "")),
            prompt_inactive=str(raw.get("prompt_inactive", "")),
            control_mode=str(raw.get("control_mode", "non_triggered")),  # type: ignore[arg-type]
            control_condition_index=ctrl_idx,
            invalidation_conditions=invalidations,
            target_symbol=target_sym,
            category=parsed_cat,
        )
    )


def spec_to_dict(spec: EventSpec) -> dict[str, Any]:
    """Serialize an EventSpec into a deterministic JSON-compatible dict."""
    resolved_cat: EventCategory = (
        spec.category
        if spec.category in VALID_EVENT_CATEGORIES
        else infer_event_category(spec.conditions)
    )
    out: dict[str, Any] = {
        "key": spec.key,
        "name": spec.name,
        "category": resolved_cat,
        "rationale": spec.rationale,
        "conditions": [
            {
                "kind": c.kind,
                "reading": c.reading,
                "op": c.op,
                "threshold": c.threshold,
                "window": c.window,
                "change_mode": c.change_mode,
                "target_state": c.target_state,
            }
            for c in spec.conditions
        ],
        "gate": {
            "metric": spec.gate.metric,
            "direction": spec.gate.direction,
            "primary_horizon": spec.gate.primary_horizon,
            "min_samples": spec.gate.min_samples,
            "min_spread_pp": spec.gate.min_spread_pp,
            "min_independent_episodes": spec.gate.min_independent_episodes,
        },
        "prompt_active": spec.prompt_active,
        "prompt_inactive": spec.prompt_inactive,
        "control_mode": spec.control_mode,
        "control_condition_index": spec.control_condition_index,
        "invalidation_conditions": list(spec.invalidation_conditions),
        "target_symbol": spec.target_symbol,
    }
    return out


def report_to_dict(report: EventBacktestReport) -> dict[str, Any]:
    """Serialize an EventBacktestReport into a JSON-compatible dictionary."""

    def _bucket(b: HorizonBucketStats) -> dict[str, Any]:
        return {
            "sample_count": b.sample_count,
            "win_rate_pct": b.win_rate_pct,
            "median_return_pct": b.median_return_pct,
            "mean_return_pct": b.mean_return_pct,
            "median_drawdown_pct": b.median_drawdown_pct,
            "max_drawdown_pct": b.max_drawdown_pct,
            "median_runup_pct": b.median_runup_pct,
            "max_runup_pct": b.max_runup_pct,
            "payoff_ratio": b.payoff_ratio,
            "profit_factor": b.profit_factor,
        }

    return {
        "events_version": report.events_version,
        "event_key": report.event_key,
        "name": report.name,
        "category": report.category,
        "rationale": report.rationale,
        "target_symbol": report.target_symbol,
        "date_range": {"start": report.date_start, "end": report.date_end},
        "total_calendar_days": report.total_calendar_days,
        "evaluated_days": report.evaluated_days,
        "insufficient_days": report.insufficient_days,
        "triggered_days": report.triggered_days,
        "control_days": report.control_days,
        "control_mode": report.control_mode,
        "independent_episodes": report.independent_episodes,
        "horizons": [
            {
                "horizon_days": h.horizon_days,
                "triggered": _bucket(h.triggered),
                "control": _bucket(h.control),
                "unconditional": _bucket(h.unconditional),
                "spread_median_return_pp": h.spread_median_return_pp,
                "spread_median_drawdown_pp": h.spread_median_drawdown_pp,
            }
            for h in report.horizons
        ],
        "gate": {
            "metric": report.gate.metric,
            "direction": report.gate.direction,
            "primary_horizon": report.gate.primary_horizon,
            "min_samples": report.gate.min_samples,
            "min_spread_pp": report.gate.min_spread_pp,
            "min_independent_episodes": report.gate.min_independent_episodes,
            "observed_samples": report.gate.observed_samples,
            "observed_spread_pp": report.gate.observed_spread_pp,
            "observed_episodes": report.gate.observed_episodes,
            "passed": report.gate.passed,
            "reasons": list(report.gate.reasons),
        },
        "overfitting_warnings": list(report.overfitting_warnings),
        "invalidation_conditions": list(report.invalidation_conditions),
    }


def _index_series(
    raw_series: Mapping[str, Series],
    cadences: Mapping[str, Cadence],
    avail_rules: Mapping[str, AvailRule] | None = None,
) -> dict[str, _IndexedSeries]:
    rules = avail_rules or {}
    out: dict[str, _IndexedSeries] = {}
    for key, pts in raw_series.items():
        cleaned = sorted(
            ((d, v) for d, v in pts if math.isfinite(v)),
            key=lambda item: item[0],
        )
        # Keep the latest value if duplicate dates ever exist.
        dedup_dates: list[str] = []
        dedup_vals: list[float] = []
        for d, v in cleaned:
            if dedup_dates and dedup_dates[-1] == d:
                dedup_vals[-1] = v
            else:
                dedup_dates.append(d)
                dedup_vals.append(v)
        rule = rules.get(key, "t0")
        if rule == "t0":
            avail_dates = tuple(dedup_dates)
        else:
            avail_dates = tuple(available_on(d, rule) for d in dedup_dates)
        out[key] = _IndexedSeries(
            dates=tuple(dedup_dates),
            avail_dates=avail_dates,
            values=tuple(dedup_vals),
            cadence=cadences.get(key, "daily"),
            avail_rule=rule,
        )
    return out


def _index_states(
    raw_states: Mapping[str, risk.History],
    cadences: Mapping[str, Cadence],
    state_members: Mapping[str, Sequence[str]],
) -> dict[str, _IndexedStates]:
    out: dict[str, _IndexedStates] = {}
    for key, hist in raw_states.items():
        ordered = sorted(hist, key=lambda item: item[0])
        dedup_dates: list[str] = []
        dedup_states: list[risk.State] = []
        for d, s in ordered:
            if dedup_dates and dedup_dates[-1] == d:
                dedup_states[-1] = s
            else:
                dedup_dates.append(d)
                dedup_states.append(s)
        out[key] = _IndexedStates(
            dates=tuple(dedup_dates),
            states=tuple(dedup_states),
            cadence=cadences.get(key, "daily"),
            member_series=tuple(state_members.get(key, ())),
        )
    return out


def compute_point_in_time_spx_erp(
    spx_cape: Series,
    real10y: Series,
    *,
    cape_avail_rule: AvailRule = "monthly_next_15th",
    rate_avail_rule: AvailRule = "t1",
) -> Series:
    """Compute Shiller Excess CAPE Yield (`100 / CAPE - REAL10Y`, in %) strictly point-in-time.

    Aligned on `REAL10Y` observation dates (`avail_rule='t1'`). For each rate observation `d_r`
    whose causal availability is `eff_d = available_on(d_r, rate_avail_rule)`, pairs strictly
    with the latest `SPX_CAPE` observation `(d_c, cape)` satisfying
    `available_on(d_c, cape_avail_rule) <= eff_d` and `_lag_days(d_c, eff_d) <= 80`.
    """
    cape_clean = sorted(
        ((d[:10], v) for d, v in spx_cape if math.isfinite(v) and v > 0.0),
        key=lambda item: item[0],
    )
    cape_dates: list[str] = []
    cape_avail: list[str] = []
    cape_vals: list[float] = []
    for d, v in cape_clean:
        if cape_dates and cape_dates[-1] == d:
            cape_vals[-1] = v
        else:
            cape_dates.append(d)
            cape_avail.append(d if cape_avail_rule == "t0" else available_on(d, cape_avail_rule))
            cape_vals.append(v)

    rate_clean = sorted(
        ((d[:10], v) for d, v in real10y if math.isfinite(v)),
        key=lambda item: item[0],
    )
    rate_dedup: list[tuple[str, float]] = []
    for d, v in rate_clean:
        if rate_dedup and rate_dedup[-1][0] == d:
            rate_dedup[-1] = (d, v)
        else:
            rate_dedup.append((d, v))

    if not cape_dates or not rate_dedup:
        return []
    else:
        pass

    out: Series = []
    for d_r, r_val in rate_dedup:
        eff_d = d_r if rate_avail_rule == "t0" else available_on(d_r, rate_avail_rule)
        pos = bisect_right(cape_avail, eff_d) - 1
        if pos < 0:
            continue
        else:
            pass
        obs_c = cape_dates[pos]
        if _lag_days(obs_c, eff_d) > MAX_LAG_DAYS["monthly"]:
            continue
        else:
            pass
        erp = (100.0 / cape_vals[pos]) - r_val
        if math.isfinite(erp):
            out.append((d_r, round(erp, 4)))
        else:
            pass
    return out


def compute_point_in_time_sector_rel(
    sector_series: Series,
    benchmark_series: Series,
    observations: int,
) -> Series:
    """Compute rolling relative-to-benchmark return (pp) strictly using data <= each day."""
    if observations < 1:
        raise ValueError("observations must be >= 1")
    else:
        pass
    sec_map: dict[str, float] = {}
    for d, v in sorted(sector_series, key=lambda item: item[0]):
        if math.isfinite(v):
            sec_map[d] = v
        else:
            pass
    bench_map: dict[str, float] = {}
    for d, v in sorted(benchmark_series, key=lambda item: item[0]):
        if math.isfinite(v):
            bench_map[d] = v
        else:
            pass
    # Align on shared trading days in chronological order.
    shared: list[tuple[str, float, float]] = [
        (d, sec_map[d], bench_map[d]) for d in sorted(sec_map) if d in bench_map
    ]
    out: Series = []
    for i in range(observations, len(shared)):
        day, s_now, b_now = shared[i]
        _, s_prev, b_prev = shared[i - observations]
        if s_prev > 0.0 and b_prev > 0.0:
            rel_pp = ((s_now - s_prev) / s_prev - (b_now - b_prev) / b_prev) * 100.0
            out.append((day, rel_pp))
        else:
            pass
    return out


def compute_point_in_time_rvol(
    volumes: Sequence[tuple[str, float | None]],
    days: int = 5,
    base: int = 20,
) -> Series:
    """Compute trailing relative volume strictly using volume observations <= each day."""
    if days < 1 or base < 1:
        raise ValueError("days and base must be >= 1")
    else:
        pass
    dedup_map: dict[str, float | None] = {}
    for d, v in sorted(volumes, key=lambda item: item[0]):
        dedup_map[d] = v
    ordered = [(d, dedup_map[d]) for d in sorted(dedup_map)]
    start = base if days == 1 else max(days, base) - 1
    out: Series = []
    for i in range(start, len(ordered)):
        day = ordered[i][0]
        if days == 1:
            recent = [v for _, v in ordered[i : i + 1]]
            prior = [v for _, v in ordered[i - base : i]]
        else:
            recent = [v for _, v in ordered[i - days + 1 : i + 1]]
            prior = [v for _, v in ordered[i - base + 1 : i + 1]]
        if (
            len(recent) < days
            or len(prior) < base
            or any(v is None or not math.isfinite(v) for v in recent)
            or any(v is None or not math.isfinite(v) for v in prior)
        ):
            continue
        else:
            pass
        base_mean = sum(float(v) for v in prior if v is not None) / base
        if base_mean > 0.0:
            recent_mean = sum(float(v) for v in recent if v is not None) / days
            out.append((day, recent_mean / base_mean))
        else:
            pass
    return out


def _precompute_rolling_percentiles(
    values: Sequence[float],
    window: int,
) -> list[float | None]:
    """Compute exact symmetric mid-rank rolling percentiles in O(N log W) time.

    Bit-for-bit equivalent to:
      `(count(x < v) + (count(x == v) - 1) / 2.0) / (window - 1) * 100.0`
    over `values[pos - window + 1 : pos + 1]`.
    """
    n = len(values)
    out: list[float | None] = [None] * n
    if window < 2 or n < window:
        return out
    else:
        pass
    sw: list[float] = []
    denom = float(window - 1)
    for pos, cur in enumerate(values):
        insort(sw, cur)
        if pos >= window:
            old_val = values[pos - window]
            old_idx = bisect_left(sw, old_val)
            sw.pop(old_idx)
        else:
            pass
        if pos + 1 >= window:
            lo = bisect_left(sw, cur)
            hi = bisect_right(sw, cur)
            ties = hi - lo
            out[pos] = (lo + (ties - 1) / 2.0) / denom * 100.0
        else:
            pass
    return out


def _precompute_rolling_drawdowns(
    values: Sequence[float],
    window: int,
) -> list[float | None]:
    """Compute exact rolling drawdown from `window`-observation high in O(N) time."""
    n = len(values)
    out: list[float | None] = [None] * n
    if window < 2 or n < window:
        return out
    else:
        pass
    dq: deque[int] = deque()
    for pos, cur in enumerate(values):
        while dq and values[dq[-1]] <= cur:
            dq.pop()
        dq.append(pos)
        cutoff = pos - window
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if pos + 1 >= window:
            peak = values[dq[0]]
            if peak > 0.0:
                out[pos] = (cur - peak) / peak * 100.0
            else:
                out[pos] = None
        else:
            pass
    return out


def _eval_numeric_condition_on_day(
    cond: EventCondition,
    indexed: _IndexedSeries | None,
    day: str,
    *,
    strict_freshness: bool,
    precomputed_pct: Sequence[float | None] | None = None,
    precomputed_dd: Sequence[float | None] | None = None,
) -> tuple[bool | None, str | None, bool]:
    """Evaluate a numeric condition on `day` strictly using observations <= `day`.

    Returns `(matched_or_none, obs_date_or_none, is_lagging)`.
    `matched_or_none is None` signifies `insufficient_data`.
    """
    if indexed is None or not indexed.dates:
        return None, None, True
    else:
        pass
    pos = bisect_right(indexed.avail_dates, day) - 1
    if pos < 0:
        return None, None, True
    else:
        pass

    obs_date = indexed.dates[pos]
    lag = _lag_days(obs_date, day)
    if strict_freshness:
        if indexed.avail_rule != "t0":
            exp_obs = expected_obs_date(day, indexed.avail_rule)
            if obs_date < exp_obs:
                return None, obs_date, True
            else:
                pass
        elif (
            indexed.cadence == "daily"
            and obs_date < day
            or indexed.cadence == "weekly"
            and lag > MAX_LAG_DAYS["weekly"]
            or indexed.cadence == "monthly"
            and lag > MAX_LAG_DAYS["monthly"]
        ):
            return None, obs_date, True
        else:
            pass
    else:
        if lag > MAX_LAG_DAYS[indexed.cadence]:
            return None, obs_date, True
        else:
            pass

    current = indexed.values[pos]
    assert cond.threshold is not None

    if cond.kind == "value":
        return _compare_numeric(current, cond.op, cond.threshold), obs_date, False
    elif cond.kind == "percentile":
        assert cond.window is not None
        if pos + 1 < cond.window:
            return None, obs_date, False
        else:
            pass
        if precomputed_pct is not None:
            rank = precomputed_pct[pos]
            if rank is None:
                return None, obs_date, False
            else:
                return _compare_numeric(rank, cond.op, cond.threshold), obs_date, False
        else:
            window_vals = indexed.values[pos - cond.window + 1 : pos + 1]
            below = sum(1 for x in window_vals if x < current)
            ties = sum(1 for x in window_vals if x == current)
            rank = (below + (ties - 1) / 2.0) / (cond.window - 1) * 100.0
            return _compare_numeric(rank, cond.op, cond.threshold), obs_date, False
    elif cond.kind == "change":
        assert cond.window is not None
        if pos < cond.window:
            return None, obs_date, False
        else:
            pass
        prev = indexed.values[pos - cond.window]
        if cond.change_mode == "pct":
            if prev == 0.0:
                return None, obs_date, False
            else:
                val = (current - prev) / prev * 100.0
        else:
            val = current - prev
        return _compare_numeric(val, cond.op, cond.threshold), obs_date, False
    elif cond.kind == "drawdown_from_high":
        assert cond.window is not None
        if pos + 1 < cond.window:
            return None, obs_date, False
        else:
            pass
        if precomputed_dd is not None:
            dd_pct = precomputed_dd[pos]
            if dd_pct is None:
                return None, obs_date, False
            else:
                return _compare_numeric(dd_pct, cond.op, cond.threshold), obs_date, False
        else:
            peak = max(indexed.values[pos - cond.window + 1 : pos + 1])
            if peak <= 0.0:
                return None, obs_date, False
            else:
                pass
            dd_pct = (current - peak) / peak * 100.0
            return _compare_numeric(dd_pct, cond.op, cond.threshold), obs_date, False
    else:
        raise ValueError(f"非数值条件类型：{cond.kind}")


def _eval_state_condition_on_day(
    cond: EventCondition,
    state_idx: _IndexedStates | None,
    series_map: Mapping[str, _IndexedSeries],
    day: str,
    *,
    strict_freshness: bool,
) -> tuple[bool | None, str | None, list[str]]:
    """Evaluate a channel_state / reading_state condition on `day`."""
    if state_idx is None or not state_idx.dates:
        return None, None, [cond.reading]
    else:
        pass

    lagging: list[str] = []
    earliest_date: str | None = None
    if strict_freshness and state_idx.member_series:
        for member in state_idx.member_series:
            ms = series_map.get(member)
            if ms is None or not ms.dates:
                lagging.append(f"{member}(缺失)")
                continue
            else:
                pass
            mpos = bisect_right(ms.dates, day) - 1
            if mpos < 0:
                lagging.append(f"{member}(无历史)")
                continue
            else:
                pass
            mdate = ms.dates[mpos]
            if earliest_date is None or mdate < earliest_date:
                earliest_date = mdate
            else:
                pass
            if (
                ms.cadence == "daily"
                and mdate < day
                or ms.cadence == "weekly"
                and _lag_days(mdate, day) > MAX_LAG_DAYS["weekly"]
            ):
                lagging.append(f"{member}({mdate})")
            else:
                pass
        if lagging:
            return None, earliest_date, lagging
        else:
            pass
    else:
        pass

    pos = bisect_right(state_idx.dates, day) - 1
    if pos < 0:
        return None, earliest_date, [cond.reading]
    else:
        pass
    obs_date = state_idx.dates[pos]
    effective_date = earliest_date if earliest_date is not None else obs_date
    lag = _lag_days(obs_date, day)
    if strict_freshness:
        if (
            state_idx.cadence == "daily"
            and obs_date < day
            or state_idx.cadence == "weekly"
            and lag > MAX_LAG_DAYS["weekly"]
        ):
            return None, effective_date, [f"{cond.reading}({obs_date})"]
        else:
            pass
    else:
        if lag > MAX_LAG_DAYS[state_idx.cadence]:
            return None, effective_date, [f"{cond.reading}({obs_date})"]
        else:
            pass

    state = state_idx.states[pos]
    if state == "unknown":
        return None, effective_date, []
    else:
        pass
    assert cond.target_state is not None
    if cond.op == "is":
        return state == cond.target_state, effective_date, []
    elif cond.op == "is_not":
        return state != cond.target_state, effective_date, []
    else:
        raise ValueError(f"channel_state 比较符无效：{cond.op}")


def _resolve_topo_order(
    target: EventSpec,
    referenced_events: Mapping[str, EventSpec],
) -> list[EventSpec]:
    """Topological order for evaluating target + transitive `event_ref` dependencies."""
    by_key: dict[str, EventSpec] = dict(referenced_events)
    by_key[target.key] = target

    visiting: set[str] = set()
    visited: set[str] = set()
    order: list[EventSpec] = []

    def dfs(key: str) -> None:
        if key in visiting:
            raise ValueError(f"事件引用存在循环依赖：{key}")
        else:
            pass
        if key in visited:
            return
        else:
            pass
        spec = by_key.get(key)
        if spec is None:
            raise ValueError(f"找不到被引用的事件定义：{key}")
        else:
            pass
        visiting.add(key)
        for cond in spec.conditions:
            if cond.kind == "event_ref":
                dfs(cond.reading)
            else:
                pass
        visiting.remove(key)
        visited.add(key)
        order.append(spec)

    dfs(target.key)
    return order


def evaluate_event_series(
    spec: EventSpec,
    *,
    calendar: Sequence[str],
    series: Mapping[str, Series],
    states: Mapping[str, risk.History] | None = None,
    cadences: Mapping[str, Cadence] | None = None,
    avail_rules: Mapping[str, AvailRule] | None = None,
    eligible_series: frozenset[str] | None = None,
    state_members: Mapping[str, Sequence[str]] | None = None,
    referenced_events: Mapping[str, EventSpec] | None = None,
    as_of: str | None = None,
) -> tuple[list[tuple[str, DayStatus]], dict[str, list[bool | None]]]:
    """Evaluate `spec` on every date in `calendar` (<= `as_of`), strictly point-in-time.

    Returns:
      - `statuses`: list of `(date, DayStatus)` for `spec`
      - `cond_results`: map from condition index (as str) -> per-day `bool | None` for `spec`
        (used by `condition_subset` control groups).
    """
    validated = validate_spec(spec, eligible_series=eligible_series)
    refs = {
        k: validate_spec(v, eligible_series=eligible_series)
        for k, v in (referenced_events or {}).items()
    }
    order = _resolve_topo_order(validated, refs)

    cal = sorted({d for d in calendar if as_of is None or d <= as_of})
    cadence_map = cadences or {}
    rule_map = avail_rules or {}

    # Index ONLY series/states referenced by `order` to avoid wasted work on 40+ unrelated keys.
    needed_series: set[str] = set()
    needed_states: set[str] = set()
    needed_pct_windows: set[tuple[str, int]] = set()
    needed_dd_windows: set[tuple[str, int]] = set()
    for spec_item in order:
        for c in spec_item.conditions:
            if c.kind == "channel_state":
                needed_states.add(c.reading)
            elif c.kind != "event_ref":
                needed_series.add(c.reading)
                if c.kind == "percentile" and c.window is not None:
                    needed_pct_windows.add((c.reading, c.window))
                elif c.kind == "drawdown_from_high" and c.window is not None:
                    needed_dd_windows.add((c.reading, c.window))
                else:
                    pass
            else:
                pass

    # Truncate raw inputs at `as_of` upfront so future data never enters memory at all.
    trunc_series = {
        k: [
            (d, v)
            for d, v in series[k]
            if as_of is None
            or (
                d <= as_of
                if rule_map.get(k, "t0") == "t0"
                else available_on(d, rule_map[k]) <= as_of
            )
        ]
        for k in needed_series
        if k in series
    }
    raw_states = states or {}
    trunc_states = {
        k: [(d, s) for d, s in raw_states[k] if as_of is None or d <= as_of]
        for k in needed_states
        if k in raw_states
    }

    idx_series = _index_series(trunc_series, cadence_map, rule_map)
    idx_states = _index_states(trunc_states, cadence_map, state_members or {})

    pct_tables: dict[tuple[str, int], list[float | None]] = {}
    for s_key, win in needed_pct_windows:
        s_idx = idx_series.get(s_key)
        if s_idx is not None:
            pct_tables[(s_key, win)] = _precompute_rolling_percentiles(s_idx.values, win)
        else:
            pass

    dd_tables: dict[tuple[str, int], list[float | None]] = {}
    for s_key, win in needed_dd_windows:
        s_idx = idx_series.get(s_key)
        if s_idx is not None:
            dd_tables[(s_key, win)] = _precompute_rolling_drawdowns(s_idx.values, win)
        else:
            pass

    evaluated_by_key: dict[str, list[DayStatus]] = {}
    target_cond_results: dict[str, list[bool | None]] = {}

    for current_spec in order:
        statuses: list[DayStatus] = []
        per_cond: list[list[bool | None]] = [[] for _ in current_spec.conditions]
        for day_i, day in enumerate(cal):
            any_insufficient = False
            all_true = True
            for cond_i, cond in enumerate(current_spec.conditions):
                matched: bool | None
                if cond.kind == "event_ref":
                    ref_status = evaluated_by_key[cond.reading][day_i]
                    if ref_status == "insufficient_data":
                        matched = None
                    elif cond.op == "is_true":
                        matched = ref_status == "triggered"
                    else:
                        matched = ref_status == "not_triggered"
                elif cond.kind == "channel_state":
                    matched, _, _ = _eval_state_condition_on_day(
                        cond,
                        idx_states.get(cond.reading),
                        idx_series,
                        day,
                        strict_freshness=False,
                    )
                else:
                    pct_tbl = (
                        pct_tables.get((cond.reading, cond.window))
                        if cond.kind == "percentile" and cond.window is not None
                        else None
                    )
                    dd_tbl = (
                        dd_tables.get((cond.reading, cond.window))
                        if cond.kind == "drawdown_from_high" and cond.window is not None
                        else None
                    )
                    matched, _, _ = _eval_numeric_condition_on_day(
                        cond,
                        idx_series.get(cond.reading),
                        day,
                        strict_freshness=False,
                        precomputed_pct=pct_tbl,
                        precomputed_dd=dd_tbl,
                    )
                per_cond[cond_i].append(matched)
                if matched is None:
                    any_insufficient = True
                    all_true = False
                elif not matched:
                    all_true = False
                else:
                    pass
            if any_insufficient:
                statuses.append("insufficient_data")
            elif all_true:
                statuses.append("triggered")
            else:
                statuses.append("not_triggered")
        evaluated_by_key[current_spec.key] = statuses
        if current_spec.key == validated.key:
            target_cond_results = {str(i): col for i, col in enumerate(per_cond)}
        else:
            pass

    paired = list(zip(cal, evaluated_by_key[validated.key], strict=True))
    return paired, target_cond_results


def evaluate_live_prompt(
    spec: EventSpec,
    *,
    as_of: str | None,
    series: Mapping[str, Series],
    states: Mapping[str, risk.History] | None = None,
    cadences: Mapping[str, Cadence] | None = None,
    avail_rules: Mapping[str, AvailRule] | None = None,
    eligible_series: frozenset[str] | None = None,
    state_members: Mapping[str, Sequence[str]] | None = None,
    referenced_events: Mapping[str, EventSpec] | None = None,
    target_series: Series | None = None,
) -> LiveEventEvaluation:
    """Evaluate one published event on `as_of` for Overview display using strict freshness."""
    validated = validate_spec(spec, eligible_series=eligible_series)
    if as_of is None:
        target_sym = validated.target_symbol
        prompt_msg = (
            "数据未齐（缺少标普 500 最新交易日）"
            if target_sym == DEFAULT_TARGET_SYMBOL
            else f"数据未齐（缺少 {target_sym} 最新交易日）"
        )
        return LiveEventEvaluation(
            event_key=validated.key,
            name=validated.name,
            status="data_incomplete",
            triggered=False,
            prompt=prompt_msg,
            as_of=None,
            data_as_of=None,
            lagging_readings=(f"{target_sym}(缺失)",),
        )
    else:
        pass

    refs = {
        k: validate_spec(v, eligible_series=eligible_series)
        for k, v in (referenced_events or {}).items()
    }
    order = _resolve_topo_order(validated, refs)
    cadence_map = cadences or {}
    rule_map = avail_rules or {}
    trunc_series = {
        k: [
            (d, v)
            for d, v in pts
            if (
                d <= as_of
                if rule_map.get(k, "t0") == "t0"
                else available_on(d, rule_map[k]) <= as_of
            )
        ]
        for k, pts in series.items()
    }
    trunc_states = {
        k: [(d, s) for d, s in hist if d <= as_of] for k, hist in (states or {}).items()
    }
    idx_series = _index_series(trunc_series, cadence_map, rule_map)
    idx_states = _index_states(trunc_states, cadence_map, state_members or {})

    live_by_key: dict[str, DayStatus] = {}
    earliest_obs: str | None = None
    lagging: list[str] = []

    def _note_date(obs_date: str | None) -> None:
        nonlocal earliest_obs
        if obs_date is not None and (earliest_obs is None or obs_date < earliest_obs):
            earliest_obs = obs_date
        else:
            pass

    for current_spec in order:
        any_insufficient = False
        all_true = True
        for cond in current_spec.conditions:
            matched: bool | None
            if cond.kind == "event_ref":
                ref_status = live_by_key[cond.reading]
                if ref_status == "insufficient_data":
                    matched = None
                elif cond.op == "is_true":
                    matched = ref_status == "triggered"
                else:
                    matched = ref_status == "not_triggered"
            elif cond.kind == "channel_state":
                matched, obs_date, lags = _eval_state_condition_on_day(
                    cond,
                    idx_states.get(cond.reading),
                    idx_series,
                    as_of,
                    strict_freshness=True,
                )
                _note_date(obs_date)
                for item in lags:
                    if item not in lagging:
                        lagging.append(item)
                    else:
                        pass
            else:
                matched, obs_date, is_lag = _eval_numeric_condition_on_day(
                    cond,
                    idx_series.get(cond.reading),
                    as_of,
                    strict_freshness=True,
                )
                _note_date(obs_date)
                if is_lag:
                    tag = f"{cond.reading}({obs_date or '缺失'})"
                    if tag not in lagging:
                        lagging.append(tag)
                    else:
                        pass
                else:
                    pass

            if matched is None:
                any_insufficient = True
                all_true = False
            elif not matched:
                all_true = False
            else:
                pass

        if any_insufficient:
            live_by_key[current_spec.key] = "insufficient_data"
        elif all_true:
            live_by_key[current_spec.key] = "triggered"
        else:
            live_by_key[current_spec.key] = "not_triggered"

    if target_series is not None:
        target_dates = [d for d, _ in target_series if d <= as_of]
        if not target_dates:
            tag = f"{validated.target_symbol}(缺失)"
            if tag not in lagging:
                lagging.append(tag)
            else:
                pass
        else:
            latest_target_d = max(target_dates)
            _note_date(latest_target_d)
            if latest_target_d < as_of:
                tag = f"{validated.target_symbol}({latest_target_d})"
                if tag not in lagging:
                    lagging.append(tag)
                else:
                    pass
            else:
                pass
    else:
        pass

    final = live_by_key[validated.key]
    if final == "insufficient_data" or lagging:
        detail = f"（滞后/缺数：{'、'.join(lagging)}）" if lagging else "（历史窗口不足）"
        return LiveEventEvaluation(
            event_key=validated.key,
            name=validated.name,
            status="data_incomplete",
            triggered=False,
            prompt=f"数据未齐{detail}",
            as_of=as_of,
            data_as_of=earliest_obs,
            lagging_readings=tuple(lagging),
        )
    elif final == "triggered":
        return LiveEventEvaluation(
            event_key=validated.key,
            name=validated.name,
            status="triggered",
            triggered=True,
            prompt=validated.prompt_active,
            as_of=as_of,
            data_as_of=earliest_obs,
            lagging_readings=(),
        )
    else:
        return LiveEventEvaluation(
            event_key=validated.key,
            name=validated.name,
            status="not_triggered",
            triggered=False,
            prompt=validated.prompt_inactive,
            as_of=as_of,
            data_as_of=earliest_obs,
            lagging_readings=(),
        )


def _summarize_bucket(
    rows: Sequence[tuple[float, float, float]],
    *,
    dir_sign: int = 1,
) -> HorizonBucketStats:
    if not rows:
        return HorizonBucketStats(0, None, None, None, None, None, None, None, None, None)
    else:
        pass
    rets = [r for r, _, _ in rows]
    dds = [d for _, d, _ in rows]
    runups = [u for _, _, u in rows]
    n = len(rows)
    wins = sum(1 for r in rets if r > 0.0)
    dir_rets = [dir_sign * r for r in rets]
    dir_wins = [x for x in dir_rets if x > 0.0]
    dir_losses = [-x for x in dir_rets if x < 0.0]
    if dir_wins and dir_losses:
        avg_win = sum(dir_wins) / len(dir_wins)
        avg_loss = sum(dir_losses) / len(dir_losses)
        sum_win = sum(dir_wins)
        sum_loss = sum(dir_losses)
        payoff_ratio: float | None = round(avg_win / avg_loss, 2) if avg_loss > 1e-12 else None
        profit_factor: float | None = round(sum_win / sum_loss, 2) if sum_loss > 1e-12 else None
    else:
        payoff_ratio = None
        profit_factor = None
    return HorizonBucketStats(
        sample_count=n,
        win_rate_pct=round(wins / n * 100.0, 2),
        median_return_pct=round(_median(rets), 2),
        mean_return_pct=round(sum(rets) / n, 2),
        median_drawdown_pct=round(_median(dds), 2),
        max_drawdown_pct=round(min(dds), 2),
        median_runup_pct=round(_median(runups), 2),
        max_runup_pct=round(max(runups), 2),
        payoff_ratio=payoff_ratio,
        profit_factor=profit_factor,
    )


def _count_independent_episodes(triggered_indices: Sequence[int], min_gap: int) -> int:
    """Count non-overlapping trigger clusters separated by at least `min_gap` sessions.

    Cluster definition (Protocol v2): a new episode starts only when
    `idx - last_triggered_idx >= min_gap` (updating `last_triggered_idx` on every triggered day).
    """
    return len(ev_val.extract_cluster_onsets(triggered_indices, min_gap))


def backtest_event(
    spec: EventSpec,
    *,
    benchmark_prices: Series,
    series: Mapping[str, Series],
    states: Mapping[str, risk.History] | None = None,
    cadences: Mapping[str, Cadence] | None = None,
    avail_rules: Mapping[str, AvailRule] | None = None,
    eligible_series: frozenset[str] | None = None,
    state_members: Mapping[str, Sequence[str]] | None = None,
    referenced_events: Mapping[str, EventSpec] | None = None,
    horizons: Sequence[int] = DEFAULT_HORIZONS,
    as_of: str,
) -> EventBacktestReport:
    """Run point-in-time event-stream backtest aligned with `domain/risk.py:forward_stats`.

    `as_of` is strictly required so callers must explicitly bind the truncation boundary (e.g.
    `< FINAL_OOS_START` for Dev-only descriptive checks) and cannot accidentally leak OOS data.
    """
    raw_as_of = as_of.strip() if isinstance(as_of, str) else ""
    if not raw_as_of:
        raise ValueError("backtest_event 必须显式指定非空截断日期 as_of（防无意读取全量 OOS）")
    else:
        pass
    try:
        parsed_as_of = date.fromisoformat(raw_as_of)
    except ValueError as exc:
        raise ValueError(
            f"backtest_event 截断日期 as_of 格式非法（需 YYYY-MM-DD）: {as_of!r}"
        ) from exc
    as_of_norm = parsed_as_of.isoformat()
    if raw_as_of != as_of_norm:
        raise ValueError(f"backtest_event 截断日期 as_of 必须严格为 YYYY-MM-DD 格式: {as_of!r}")
    else:
        pass
    validated = validate_spec(spec, eligible_series=eligible_series)
    clean_bench = sorted(
        ((d, v) for d, v in benchmark_prices if math.isfinite(v) and d <= as_of_norm),
        key=lambda item: item[0],
    )
    # Deduplicate benchmark dates while preserving latest value.
    bench_dates: list[str] = []
    bench_vals: list[float] = []
    for d, v in clean_bench:
        if bench_dates and bench_dates[-1] == d:
            bench_vals[-1] = v
        else:
            bench_dates.append(d)
            bench_vals.append(v)

    # Ensure primary_horizon is always included among evaluated horizons.
    unique_horizons = sorted(
        {int(h) for h in horizons if int(h) > 0} | {validated.gate.primary_horizon}
    )
    statuses, cond_results = evaluate_event_series(
        validated,
        calendar=bench_dates,
        series=series,
        states=states,
        cadences=cadences,
        avail_rules=avail_rules,
        eligible_series=eligible_series,
        state_members=state_members,
        referenced_events=referenced_events,
        as_of=as_of_norm,
    )

    triggered_mask: list[bool] = []
    control_mask: list[bool] = []
    valid_mask: list[bool] = []
    ctrl_col = (
        cond_results.get(str(validated.control_condition_index))
        if validated.control_mode == "condition_subset"
        else None
    )

    for i, (_, st) in enumerate(statuses):
        is_valid = st != "insufficient_data"
        is_trig = st == "triggered"
        if validated.control_mode == "condition_subset" and ctrl_col is not None:
            is_ctrl = st == "not_triggered" and ctrl_col[i] is True
        else:
            is_ctrl = st == "not_triggered"
        valid_mask.append(is_valid)
        triggered_mask.append(is_trig)
        control_mask.append(is_ctrl)

    dir_sign = 1 if validated.gate.direction == "better" else -1
    horizon_reports: list[HorizonComparison] = []
    for h in unique_horizons:
        fwd_ret = ev_val.compute_forward_metrics(bench_vals, h, "return")
        fwd_dd = ev_val.compute_forward_metrics(bench_vals, h, "drawdown")
        fwd_ru = ev_val.compute_forward_runup(bench_vals, h)
        trig_rows: list[tuple[float, float, float]] = []
        ctrl_rows: list[tuple[float, float, float]] = []
        uncond_rows: list[tuple[float, float, float]] = []
        for i in range(len(bench_vals)):
            if not valid_mask[i]:
                continue
            else:
                pass
            r_val = fwd_ret[i]
            d_val = fwd_dd[i]
            u_val = fwd_ru[i]
            if r_val is None or d_val is None or u_val is None:
                continue
            else:
                pass
            triple = (r_val, d_val, u_val)
            uncond_rows.append(triple)
            if triggered_mask[i]:
                trig_rows.append(triple)
            elif control_mask[i]:
                ctrl_rows.append(triple)
            else:
                pass

        trig_stats = _summarize_bucket(trig_rows, dir_sign=dir_sign)
        ctrl_stats = _summarize_bucket(ctrl_rows, dir_sign=dir_sign)
        uncond_stats = _summarize_bucket(uncond_rows, dir_sign=dir_sign)
        spread_ret = (
            round(
                _median([r for r, _, _ in trig_rows]) - _median([r for r, _, _ in ctrl_rows]),
                2,
            )
            if trig_rows and ctrl_rows
            else None
        )
        spread_dd = (
            round(
                _median([d for _, d, _ in trig_rows]) - _median([d for _, d, _ in ctrl_rows]),
                2,
            )
            if trig_rows and ctrl_rows
            else None
        )
        horizon_reports.append(
            HorizonComparison(
                horizon_days=h,
                triggered=trig_stats,
                control=ctrl_stats,
                unconditional=uncond_stats,
                spread_median_return_pp=spread_ret,
                spread_median_drawdown_pp=spread_dd,
            )
        )

    primary = next(
        hr for hr in horizon_reports if hr.horizon_days == validated.gate.primary_horizon
    )
    triggered_indices = [i for i, flag in enumerate(triggered_mask) if flag]
    complete_primary_triggered = [
        i
        for i in triggered_indices
        if i + validated.gate.primary_horizon < len(bench_vals) and bench_vals[i] > 0.0
    ]
    episodes = _count_independent_episodes(
        complete_primary_triggered, validated.gate.primary_horizon
    )
    gate_eval = _evaluate_gate(validated.gate, primary, episodes)

    evaluated_days = sum(1 for v in valid_mask if v)
    insufficient_days = len(valid_mask) - evaluated_days
    triggered_days = len(triggered_indices)
    control_days = sum(1 for c in control_mask if c)

    overfitting_warnings = _build_overfitting_warnings(
        bench_dates=bench_dates,
        evaluated_days=evaluated_days,
        primary=primary,
        episodes=episodes,
        horizon_reports=horizon_reports,
        gate_eval=gate_eval,
    )

    refs_valid = {
        k: validate_spec(v, eligible_series=eligible_series)
        for k, v in (referenced_events or {}).items()
    }
    topo_for_warn = _resolve_topo_order(validated, refs_valid)
    uses_sector_fundamentals = any(
        c.reading.startswith(sec_fund.SECTOR_FUNDAMENTAL_PREFIXES)
        for s in topo_for_warn
        for c in s.conditions
    )
    if uses_sector_fundamentals:
        overfitting_warnings.append(sec_fund.SURVIVOR_BIAS_WARNING)
    else:
        pass

    default_invalidations = [
        "事件所用任一核心读数滞后于最新 SPX 交易日（或缺失）时，实时提示自动降级为「数据未齐」",
        "修改任意条件、窗口或门槛后，原通过结果自动作废，须按新版本重新通过硬门槛回测",
    ]
    invalidation_conditions = tuple(
        list(validated.invalidation_conditions)
        + [item for item in default_invalidations if item not in validated.invalidation_conditions]
    )

    return EventBacktestReport(
        events_version=EVENTS_VERSION,
        event_key=validated.key,
        name=validated.name,
        rationale=validated.rationale,
        date_start=bench_dates[0] if bench_dates else None,
        date_end=bench_dates[-1] if bench_dates else None,
        total_calendar_days=len(bench_dates),
        evaluated_days=evaluated_days,
        insufficient_days=insufficient_days,
        triggered_days=triggered_days,
        control_days=control_days,
        control_mode=validated.control_mode,
        independent_episodes=episodes,
        horizons=tuple(horizon_reports),
        gate=gate_eval,
        overfitting_warnings=tuple(overfitting_warnings),
        invalidation_conditions=invalidation_conditions,
        target_symbol=validated.target_symbol,
        category=validated.category or infer_event_category(validated.conditions),
    )


def _evaluate_gate(
    gate: GateConfig, primary: HorizonComparison, observed_episodes: int
) -> GateEvaluation:
    reasons: list[str] = []
    obs_samples = primary.triggered.sample_count
    if obs_samples < gate.min_samples:
        reasons.append(
            f"{gate.primary_horizon} 日完整窗口触发样本仅 {obs_samples} 天，"
            f"低于硬门槛 {gate.min_samples} 天"
        )
    else:
        pass

    if observed_episodes < gate.min_independent_episodes:
        reasons.append(
            f"按 {gate.primary_horizon} 日去重叠独立事件仅 {observed_episodes} 轮，"
            f"低于硬门槛 {gate.min_independent_episodes} 轮"
        )
    else:
        pass

    if primary.control.sample_count == 0:
        reasons.append(f"{gate.primary_horizon} 日完整窗口对照组样本为 0，无法比较差异")
    else:
        pass

    if gate.metric == "return":
        raw_spread = primary.spread_median_return_pp
        metric_label = "收益中位数"
    else:
        raw_spread = primary.spread_median_drawdown_pp
        metric_label = "回撤中位数"

    if raw_spread is None:
        observed_directional: float | None = None
        reasons.append(f"缺少 {gate.primary_horizon} 日{metric_label}对照数据")
    else:
        # "better" means triggered median > control median (higher return or shallower drawdown).
        # "worse" means triggered median < control median (lower return or deeper drawdown).
        observed_directional = raw_spread if gate.direction == "better" else -raw_spread
        if observed_directional < 0.0:
            reasons.append(
                f"{gate.primary_horizon} 日{metric_label}方向与预示「{gate.direction}」相反"
                f"（触发减对照 {raw_spread:+.2f} pp）"
            )
        elif observed_directional < gate.min_spread_pp:
            reasons.append(
                f"{gate.primary_horizon} 日{metric_label}同向优势仅 {observed_directional:.2f} pp，"
                f"低于硬门槛 {gate.min_spread_pp:.2f} pp"
            )
        else:
            pass

    return GateEvaluation(
        metric=gate.metric,
        direction=gate.direction,
        primary_horizon=gate.primary_horizon,
        min_samples=gate.min_samples,
        min_spread_pp=gate.min_spread_pp,
        min_independent_episodes=gate.min_independent_episodes,
        observed_samples=obs_samples,
        observed_spread_pp=round(observed_directional, 2)
        if observed_directional is not None
        else None,
        observed_episodes=observed_episodes,
        passed=len(reasons) == 0,
        reasons=tuple(reasons),
    )


def _build_overfitting_warnings(
    *,
    bench_dates: Sequence[str],
    evaluated_days: int,
    primary: HorizonComparison,
    episodes: int,
    horizon_reports: Sequence[HorizonComparison],
    gate_eval: GateEvaluation,
) -> list[str]:
    warnings: list[str] = []
    if len(bench_dates) < 1260:
        warnings.append(
            f"回测历史仅 {len(bench_dates)} 个交易日（不足 5 年 / 1260 日），跨周期样本外稳健性有限"
        )
    else:
        pass
    if evaluated_days > 0 and evaluated_days < len(bench_dates) * 0.5:
        warnings.append(
            f"有效评估日仅占总日历 {evaluated_days}/{len(bench_dates)}，"
            "部分读数历史较短可能集中于单一宏观周期"
        )
    else:
        pass
    if primary.triggered.sample_count > 0 and episodes < 5:
        warnings.append(
            f"虽然触发 {primary.triggered.sample_count} 个完整窗口日，"
            f"但按 {primary.horizon_days} 日去重叠仅对应 "
            f"{episodes} 个独立事件轮次（< 5），存在样本聚集与过拟合风险"
        )
    else:
        pass
    h21 = next((hr for hr in horizon_reports if hr.horizon_days == 21), None)
    if (
        h21 is not None
        and not gate_eval.passed
        and h21.triggered.sample_count >= gate_eval.min_samples
    ):
        raw_21 = (
            h21.spread_median_return_pp
            if gate_eval.metric == "return"
            else h21.spread_median_drawdown_pp
        )
        if raw_21 is not None:
            dir_21 = raw_21 if gate_eval.direction == "better" else -raw_21
            if dir_21 >= gate_eval.min_spread_pp:
                warnings.append(
                    f"21 日窗口看似达标（+{dir_21:.2f} pp），"
                    f"但主核对 {gate_eval.primary_horizon} 日未通过；"
                    "按规则严禁仅凭短窗口挂出"
                )
            else:
                pass
        else:
            pass
    else:
        pass
    return warnings


@dataclass(frozen=True)
class ParameterPlateauVariant:
    """One ±20% numeric parameter perturbation evaluated strictly on Dev."""

    label: str
    condition_index: int
    parameter: Literal["threshold", "window"]
    direction: Literal["-20%", "+20%"]
    original_value: float
    perturbed_value: float
    n_episodes_dev: int
    mean_excess_pp: float | None
    passed: bool


@dataclass(frozen=True)
class ParameterPlateauResult:
    """±20% parameter plateau stability check on Dev."""

    status: ev_val.PlateauStatus
    passed: bool
    min_required_episodes: int
    min_required_excess_pp: float | None
    variants: tuple[ParameterPlateauVariant, ...]
    reason: str | None = None


@dataclass(frozen=True)
class EventValidationV2Report:
    """Complete Protocol v2 (`v2.1`) quantitative validation report for one EventSpec."""

    protocol_version: str
    mode: ev_val.ValidationMode
    verdict: ev_val.ValidationVerdict
    event_key: str
    name: str
    spec_hash: str
    hypothesis_family: str | None
    data_fingerprint: str
    primary_horizon: int
    metric: GateMetric
    direction: GateDirection
    direction_sign: int
    control_mode: ControlMode
    dev_start: str | None
    dev_end: str | None
    dev_purge_end: str | None
    embargo_days: int
    oos_start: str
    oos_end: str | None
    dev_evaluable_days: int
    n_episodes_dev: int
    dev_onset_dates: tuple[str, ...]
    dev_onset_excess_pp: tuple[float, ...]
    stat_obs: float | None
    median_excess_pp: float | None
    min_spread_pp: float
    same_sign_count: int
    same_sign_required: int
    same_sign_rate: float | None
    incremental: ev_val.IncrementalEvaluation
    walk_forward: ev_val.WalkForwardResult | None
    leave_one_episode_out: ev_val.LeaveOneEpisodeOutResult | None
    leave_one_crisis_out: ev_val.LeaveOneCrisisOutResult | None
    parameter_plateau: ParameterPlateauResult | None
    placebo: ev_val.PlaceboResult | None
    fdr: ev_val.FamilyFdrResult | None
    spec_fdr: ev_val.SpecFdrResult | None
    fdr_m_families: int | None
    oos: ev_val.SealedOosResult | None
    dev_pass: bool | None
    fdr_pass: bool | None
    oos_pass: bool | None
    failure_reasons: tuple[str, ...]
    target_symbol: str = DEFAULT_TARGET_SYMBOL
    dsr: ev_val.DeflatedSharpeResult | None = None
    bootstrap_ci: ev_val.BootstrapCiResult | None = None
    wfe_dev: float | None = None
    wfe_oos: float | None = None
    cycle_breakdown: tuple[ev_val.CycleBucketResult, ...] = ()


def semantic_spec_dict(
    spec: EventSpec,
    *,
    referenced_events: Mapping[str, EventSpec] | None = None,
) -> dict[str, Any]:
    """Build the truly canonical semantic representation of `spec` for `spec_hash`.

    Invariants:
    - Order-invariant over commutative `AND` conditions (conditions are canonically sorted).
    - Key-invariant over both the target spec AND transitively referenced `event_ref` sub-events
      (each `event_ref` hashes the referenced spec's own canonical `spec_hash`, never its `key`).
    - Case-folded on series/state reading identifiers.
    - Tracks `control_condition` by canonical predicate (not fragile positional index) when
      `control_mode == 'condition_subset'`.
    - Excludes `key`, `name`, `rationale`, prompts, invalidation text, and gate floor thresholds.
    """
    validated = validate_spec(spec)
    refs = {k: validate_spec(v) for k, v in (referenced_events or {}).items()}
    order = _resolve_topo_order(validated, refs)

    def _cond_payload(c: EventCondition, dep_hashes: Mapping[str, str]) -> dict[str, Any]:
        if c.kind == "event_ref":
            reading_canon = f"event_ref:{dep_hashes[c.reading]}"
        else:
            reading_canon = c.reading.strip().upper()
        return {
            "kind": c.kind,
            "reading": reading_canon,
            "op": c.op,
            "threshold": c.threshold,
            "window": c.window,
            "change_mode": c.change_mode if c.kind == "change" else None,
            "target_state": c.target_state if c.kind == "channel_state" else None,
        }

    def _single_semantic(s: EventSpec, dep_hashes: Mapping[str, str]) -> dict[str, Any]:
        raw_conds = [_cond_payload(c, dep_hashes) for c in s.conditions]
        ctrl_cond: dict[str, Any] | None
        if s.control_mode == "condition_subset" and s.control_condition_index is not None:
            ctrl_cond = raw_conds[s.control_condition_index]
        else:
            ctrl_cond = None
        sorted_conds = sorted(raw_conds, key=ev_val.canonical_json)
        sem_out: dict[str, Any] = {
            "conditions": sorted_conds,
            "primary_horizon": s.gate.primary_horizon,
            "metric": s.gate.metric,
            "direction": s.gate.direction,
            "control_mode": s.control_mode,
            "control_condition": ctrl_cond,
        }
        # Omit default "SPX" so existing v2.0 `spec_hash` values remain byte-for-byte identical.
        if s.target_symbol != DEFAULT_TARGET_SYMBOL:
            sem_out["target_symbol"] = s.target_symbol
        else:
            pass
        return sem_out

    dep_hashes: dict[str, str] = {}
    final_semantic: dict[str, Any] = {}
    for cur in order:
        sem = _single_semantic(cur, dep_hashes)
        if cur.key == validated.key:
            final_semantic = sem
        else:
            dep_hashes[cur.key] = ev_val.canonical_spec_hash(sem)
    return final_semantic


def compute_spec_hash(
    spec: EventSpec,
    *,
    referenced_events: Mapping[str, EventSpec] | None = None,
) -> str:
    """Compute the 64-hex SHA-256 semantic hash for `spec`."""
    return ev_val.canonical_spec_hash(semantic_spec_dict(spec, referenced_events=referenced_events))


def _clean_benchmark(
    benchmark_prices: Series,
    *,
    as_of: str | None = None,
    before_date: str | None = None,
) -> tuple[list[str], list[float]]:
    cleaned = sorted(
        (
            (d, v)
            for d, v in benchmark_prices
            if math.isfinite(v)
            and (as_of is None or d <= as_of)
            and (before_date is None or d < before_date)
        ),
        key=lambda item: item[0],
    )
    dates: list[str] = []
    vals: list[float] = []
    for d, v in cleaned:
        if dates and dates[-1] == d:
            vals[-1] = v
        else:
            dates.append(d)
            vals.append(v)
    return dates, vals


def _truncate_inputs(
    *,
    series: Mapping[str, Series],
    states: Mapping[str, risk.History] | None,
    avail_rules: Mapping[str, AvailRule] | None,
    as_of: str | None = None,
    before_date: str | None = None,
) -> tuple[dict[str, Series], dict[str, risk.History]]:
    """Truncate raw series and states strictly to `d <= as_of` and `d < before_date`."""
    rule_map = avail_rules or {}
    out_series: dict[str, Series] = {}
    for k, pts in series.items():
        rule = rule_map.get(k, "t0")
        kept: Series = []
        for d, v in pts:
            eff_d = d if rule == "t0" else available_on(d, rule)
            if (as_of is None or eff_d <= as_of) and (before_date is None or eff_d < before_date):
                kept.append((d, v))
            else:
                pass
        out_series[k] = kept

    out_states: dict[str, risk.History] = {}
    for k, hist in (states or {}).items():
        out_states[k] = [
            (d, s)
            for d, s in hist
            if (as_of is None or d <= as_of) and (before_date is None or d < before_date)
        ]
    return out_series, out_states


def _extract_regime_cells(
    calendar: Sequence[str],
    states: Mapping[str, risk.History],
    cadences: Mapping[str, Cadence],
) -> list[ev_val.RegimeCell]:
    """Align point-in-time `(CHANNEL_TREND, CHANNEL_CREDIT)` states to `calendar`."""
    idx_states = _index_states(states, cadences, {})
    trend_idx = idx_states.get("CHANNEL_TREND")
    credit_idx = idx_states.get("CHANNEL_CREDIT")

    def _state_on(idx: _IndexedStates | None, day: str) -> str | None:
        if idx is None or not idx.dates:
            return None
        else:
            pass
        pos = bisect_right(idx.dates, day) - 1
        if pos < 0:
            return None
        else:
            pass
        obs_date = idx.dates[pos]
        if _lag_days(obs_date, day) > MAX_LAG_DAYS[idx.cadence]:
            return None
        else:
            pass
        return ev_val.normalize_state(idx.states[pos])

    return [(_state_on(trend_idx, day), _state_on(credit_idx, day)) for day in calendar]


def _extract_masks(
    statuses: Sequence[tuple[str, DayStatus]],
    cond_results: Mapping[str, Sequence[bool | None]],
    spec: EventSpec,
) -> tuple[list[bool], list[bool], list[bool]]:
    valid_mask: list[bool] = []
    triggered_mask: list[bool] = []
    control_mask: list[bool] = []
    ctrl_col = (
        cond_results.get(str(spec.control_condition_index))
        if spec.control_mode == "condition_subset"
        else None
    )
    for i, (_, st) in enumerate(statuses):
        is_valid = st != "insufficient_data"
        is_trig = st == "triggered"
        if spec.control_mode == "condition_subset" and ctrl_col is not None:
            is_ctrl = st == "not_triggered" and ctrl_col[i] is True
        else:
            is_ctrl = st == "not_triggered"
        valid_mask.append(is_valid)
        triggered_mask.append(is_trig)
        control_mask.append(is_ctrl)
    return valid_mask, triggered_mask, control_mask


_PlateauSpecEntry = tuple[
    str,
    int,
    Literal["threshold", "window"],
    Literal["-20%", "+20%"],
    float,
    float,
    EventSpec,
]


def _dev_condition_feature_std(
    cond: EventCondition,
    dev_series: Mapping[str, Series],
) -> float:
    """Compute Dev-only standard deviation of a numeric condition's feature distribution.

    Used strictly for additive ±20%-std perturbation when a condition threshold is 0 or near-0.
    """
    pts = dev_series.get(cond.reading, ())
    vals = [v for _, v in sorted(pts, key=lambda item: item[0]) if math.isfinite(v)]
    if len(vals) < 2:
        return 0.0
    else:
        pass

    feats: list[float]
    if cond.kind == "value":
        feats = vals
    elif cond.kind == "change":
        w = cond.window or 1
        feats = []
        for i in range(w, len(vals)):
            prev = vals[i - w]
            if cond.change_mode == "pct":
                if prev != 0.0:
                    feats.append((vals[i] - prev) / prev * 100.0)
                else:
                    pass
            else:
                feats.append(vals[i] - prev)
    elif cond.kind == "drawdown_from_high":
        w = cond.window or 2
        feats = []
        for i in range(w - 1, len(vals)):
            peak = max(vals[i - w + 1 : i + 1])
            if peak > 0.0:
                feats.append((vals[i] - peak) / peak * 100.0)
            else:
                pass
    else:
        return 0.0

    if len(feats) < 2:
        return 0.0
    else:
        pass
    mean_v = sum(feats) / len(feats)
    var = sum((x - mean_v) ** 2 for x in feats) / len(feats)
    return math.sqrt(var)


def _build_plateau_specs(
    spec: EventSpec,
    dev_series: Mapping[str, Series] | None = None,
) -> list[_PlateauSpecEntry]:
    """Build ±20% numeric parameter perturbation variants for `spec`.

    - `percentile`: perturbs tail distance symmetrically (`100 - p` for `gt`/`ge`, `p` for
      `lt`/`le`), clamped strictly within `[0.5, 99.5]`.
    - `value`/`change`/`drawdown_from_high`: uses relative ±20% for well-away-from-zero
      thresholds, and additive `±0.20 * dev_std` (strictly Dev-only) for zero or near-zero
      thresholds (`threshold == 0` or `0.20 * |threshold| < 0.05 * dev_std`).
    """
    variants: list[_PlateauSpecEntry] = []
    step = ev_val.PLATEAU_STEP_FRACTION
    d_series = dev_series or {}

    for idx, cond in enumerate(spec.conditions):
        if cond.kind not in ("percentile", "change", "drawdown_from_high", "value"):
            continue
        else:
            pass

        if cond.threshold is not None:
            thr_candidates: list[tuple[Literal["-20%", "+20%"], float]] = []
            if cond.kind == "percentile":
                if cond.op in ("gt", "ge"):
                    tail = 100.0 - cond.threshold
                    if tail <= 1e-12:
                        lo_thr = 98.0
                        hi_thr = 99.5
                    else:
                        lo_thr = max(0.5, min(99.5, 100.0 - tail * (1.0 + step)))
                        hi_thr = max(0.5, min(99.5, 100.0 - tail * (1.0 - step)))
                    thr_candidates = [("-20%", lo_thr), ("+20%", hi_thr)]
                else:
                    tail = cond.threshold
                    if tail <= 1e-12:
                        lo_thr = 0.5
                        hi_thr = 2.0
                    else:
                        lo_thr = max(0.5, min(99.5, tail * (1.0 - step)))
                        hi_thr = max(0.5, min(99.5, tail * (1.0 + step)))
                    thr_candidates = [("-20%", lo_thr), ("+20%", hi_thr)]
            else:
                dev_std = _dev_condition_feature_std(cond, d_series)
                use_additive = cond.threshold == 0.0 or (
                    dev_std > 0.0 and abs(cond.threshold) * step < 0.05 * dev_std
                )
                if use_additive:
                    delta = step * dev_std
                    if delta > 1e-12:
                        lo_thr = cond.threshold - delta
                        hi_thr = cond.threshold + delta
                        if cond.kind == "drawdown_from_high":
                            lo_thr = min(0.0, lo_thr)
                            hi_thr = min(0.0, hi_thr)
                        else:
                            pass
                        thr_candidates = [("-20%", lo_thr), ("+20%", hi_thr)]
                    else:
                        pass
                else:
                    lo_thr = cond.threshold * (1.0 - step)
                    hi_thr = cond.threshold * (1.0 + step)
                    if cond.kind == "drawdown_from_high":
                        lo_thr = min(0.0, lo_thr)
                        hi_thr = min(0.0, hi_thr)
                    else:
                        pass
                    thr_candidates = [("-20%", lo_thr), ("+20%", hi_thr)]

            for dir_label, new_thr in thr_candidates:
                if abs(new_thr - cond.threshold) <= 1e-12:
                    continue
                else:
                    pass
                new_cond = EventCondition(
                    kind=cond.kind,
                    reading=cond.reading,
                    op=cond.op,
                    threshold=new_thr,
                    window=cond.window,
                    change_mode=cond.change_mode,
                    target_state=cond.target_state,
                )
                new_conds = list(spec.conditions)
                new_conds[idx] = new_cond
                var_spec = EventSpec(
                    key=spec.key,
                    name=spec.name,
                    rationale=spec.rationale,
                    conditions=tuple(new_conds),
                    gate=spec.gate,
                    prompt_active=spec.prompt_active,
                    prompt_inactive=spec.prompt_inactive,
                    control_mode=spec.control_mode,
                    control_condition_index=spec.control_condition_index,
                    invalidation_conditions=spec.invalidation_conditions,
                    target_symbol=spec.target_symbol,
                )
                label = f"cond[{idx}].{cond.reading}.threshold{dir_label}({new_thr:.4g})"
                variants.append(
                    (
                        label,
                        idx,
                        "threshold",
                        dir_label,
                        float(cond.threshold),
                        float(new_thr),
                        var_spec,
                    )
                )
        else:
            pass

        if cond.window is not None:
            min_win = 1 if cond.kind == "change" else 2
            low_w = max(min_win, int(round(cond.window * (1.0 - step))))
            high_w = max(min_win, int(round(cond.window * (1.0 + step))))
            if low_w == cond.window and cond.window > min_win:
                low_w = cond.window - 1
            else:
                pass
            if high_w == cond.window:
                high_w = cond.window + 1
            else:
                pass
            for dir_label, new_w in (("-20%", low_w), ("+20%", high_w)):
                if new_w == cond.window:
                    continue
                else:
                    pass
                new_cond = EventCondition(
                    kind=cond.kind,
                    reading=cond.reading,
                    op=cond.op,
                    threshold=cond.threshold,
                    window=new_w,
                    change_mode=cond.change_mode,
                    target_state=cond.target_state,
                )
                new_conds = list(spec.conditions)
                new_conds[idx] = new_cond
                var_spec = EventSpec(
                    key=spec.key,
                    name=spec.name,
                    rationale=spec.rationale,
                    conditions=tuple(new_conds),
                    gate=spec.gate,
                    prompt_active=spec.prompt_active,
                    prompt_inactive=spec.prompt_inactive,
                    control_mode=spec.control_mode,
                    control_condition_index=spec.control_condition_index,
                    invalidation_conditions=spec.invalidation_conditions,
                    target_symbol=spec.target_symbol,
                )
                label = f"cond[{idx}].{cond.reading}.window{dir_label}({new_w})"
                variants.append(
                    (
                        label,
                        idx,
                        "window",
                        dir_label,  # type: ignore[arg-type]
                        float(cond.window),
                        float(new_w),
                        var_spec,
                    )
                )
        else:
            pass

    return variants


def evaluate_parameter_plateau(
    spec: EventSpec,
    *,
    dev_dates: Sequence[str],
    dev_prices: Sequence[float],
    dev_metrics: Sequence[float | None],
    dev_regime_cells: Sequence[ev_val.RegimeCell],
    dev_price_limit_excl: int,
    dev_series: Mapping[str, Series],
    dev_states: Mapping[str, risk.History],
    cadences: Mapping[str, Cadence],
    avail_rules: Mapping[str, AvailRule],
    eligible_series: frozenset[str] | None,
    state_members: Mapping[str, Sequence[str]],
    referenced_events: Mapping[str, EventSpec],
    base_episodes: int,
    base_stat_obs: float | None,
) -> ParameterPlateauResult:
    """Evaluate ±20% parameter plateau stability strictly on already-truncated Dev inputs."""
    specs = _build_plateau_specs(spec, dev_series=dev_series)
    min_req_ep = max(ev_val.PLATEAU_MIN_EPISODES_FLOOR, base_episodes // 2)
    min_req_ex = (
        round(base_stat_obs * ev_val.PLATEAU_MIN_RETENTION, 4)
        if base_stat_obs is not None and base_stat_obs > 0.0
        else None
    )
    if not specs:
        return ParameterPlateauResult(
            status="not_applicable",
            passed=True,
            min_required_episodes=min_req_ep,
            min_required_excess_pp=min_req_ex,
            variants=(),
            reason=None,
        )
    else:
        pass

    h = spec.gate.primary_horizon
    dir_sign = 1 if spec.gate.direction == "better" else -1
    var_results: list[ParameterPlateauVariant] = []
    failed_labels: list[str] = []

    for label, cond_idx, param_name, dir_label, orig_val, pert_val, var_spec in specs:
        v_statuses, v_conds = evaluate_event_series(
            var_spec,
            calendar=dev_dates,
            series=dev_series,
            states=dev_states,
            cadences=cadences,
            avail_rules=avail_rules,
            eligible_series=eligible_series,
            state_members=state_members,
            referenced_events=referenced_events,
        )
        v_valid, v_trig, v_ctrl = _extract_masks(v_statuses, v_conds, var_spec)
        v_eval = [
            i
            for i in range(len(dev_dates))
            if v_valid[i] and i + h < dev_price_limit_excl and dev_metrics[i] is not None
        ]
        v_eval_set = set(v_eval)
        v_trig_valid = [i for i in range(len(dev_dates)) if v_trig[i] and dev_prices[i] > 0.0]
        v_onsets = [t for t in ev_val.extract_cluster_onsets(v_trig_valid, h) if t in v_eval_set]

        v_baselines = ev_val.compute_regime_baselines(
            v_eval,
            dev_metrics,
            v_trig,
            v_onsets,
            dev_regime_cells,
            horizon=h,
            control_mask=v_ctrl,
        )
        v_excess: list[float] = []
        for t in v_onsets:
            t_raw, c_raw = dev_regime_cells[t]
            mu, level = v_baselines.resolve(
                (ev_val.normalize_state(t_raw), ev_val.normalize_state(c_raw))
            )
            m_val = dev_metrics[t]
            if mu is not None and level != "missing" and m_val is not None:
                v_excess.append(dir_sign * (m_val - mu))
            else:
                pass

        v_ep = len(v_excess)
        v_mean = (sum(v_excess) / v_ep) if v_ep > 0 else None
        v_ok = (
            v_ep >= min_req_ep
            and v_mean is not None
            and v_mean > 0.0
            and base_stat_obs is not None
            and base_stat_obs > 0.0
            and v_mean >= ev_val.PLATEAU_MIN_RETENTION * base_stat_obs - 1e-12
        )
        if not v_ok:
            failed_labels.append(label)
        else:
            pass
        var_results.append(
            ParameterPlateauVariant(
                label=label,
                condition_index=cond_idx,
                parameter=param_name,
                direction=dir_label,
                original_value=round(orig_val, 6),
                perturbed_value=round(pert_val, 6),
                n_episodes_dev=v_ep,
                mean_excess_pp=round(v_mean, 4) if v_mean is not None else None,
                passed=v_ok,
            )
        )

    all_ok = base_stat_obs is not None and base_stat_obs > 0.0 and len(failed_labels) == 0
    if all_ok:
        status: ev_val.PlateauStatus = "pass"
        reason: str | None = None
    else:
        status = "fail"
        reason = (
            f"±20% 参数稳健性高原检验未通过（{len(failed_labels)}/{len(var_results)} 组失效："
            f"{'、'.join(failed_labels[:3])}）"
        )
    return ParameterPlateauResult(
        status=status,
        passed=all_ok,
        min_required_episodes=min_req_ep,
        min_required_excess_pp=min_req_ex,
        variants=tuple(var_results),
        reason=reason,
    )


def compute_spec_dev_fingerprint(
    spec: EventSpec,
    *,
    benchmark_prices: Series,
    series: Mapping[str, Series],
    states: Mapping[str, risk.History] | None = None,
    cadences: Mapping[str, Cadence] | None = None,
    avail_rules: Mapping[str, AvailRule] | None = None,
    eligible_series: frozenset[str] | None = None,
    referenced_events: Mapping[str, EventSpec] | None = None,
    oos_start: str = FINAL_OOS_START,
    as_of: str | None = None,
) -> str:
    """Compute exact Dev-only `data_fingerprint` matching `validate_event_v2` (no placebo)."""
    oos_start_norm = oos_start.strip()[:10]
    as_of_norm = as_of.strip()[:10] if as_of is not None and as_of.strip() else None
    validated = validate_spec(spec, eligible_series=eligible_series)
    refs = {
        k: validate_spec(v, eligible_series=eligible_series)
        for k, v in (referenced_events or {}).items()
    }
    topo_specs = _resolve_topo_order(validated, refs)
    cadence_map = cadences or {}
    rule_map = avail_rules or {}
    dev_dates, dev_prices = _clean_benchmark(
        benchmark_prices, as_of=as_of_norm, before_date=oos_start_norm
    )
    dev_series, dev_states = _truncate_inputs(
        series=series,
        states=states,
        avail_rules=rule_map,
        as_of=as_of_norm,
        before_date=oos_start_norm,
    )
    dev_regime_cells = _extract_regime_cells(dev_dates, dev_states, cadence_map)
    used_series_keys = sorted(
        {
            c.reading
            for s in topo_specs
            for c in s.conditions
            if c.kind in ("percentile", "change", "drawdown_from_high", "value")
            and c.reading in dev_series
        }
    )
    extra_dev_series = {k: dev_series[k] for k in used_series_keys}
    return ev_val.compute_data_fingerprint(
        dev_dates,
        dev_prices,
        oos_start=oos_start_norm,
        regime_cells=dev_regime_cells,
        extra_series=extra_dev_series,
    )


def validate_event_v2(
    spec: EventSpec,
    *,
    benchmark_prices: Series,
    series: Mapping[str, Series],
    states: Mapping[str, risk.History] | None = None,
    cadences: Mapping[str, Cadence] | None = None,
    avail_rules: Mapping[str, AvailRule] | None = None,
    eligible_series: frozenset[str] | None = None,
    state_members: Mapping[str, Sequence[str]] | None = None,
    referenced_events: Mapping[str, EventSpec] | None = None,
    mode: ev_val.ValidationMode = "explore",
    oos_start: str = ev_val.FINAL_OOS_START,
    embargo_days: int = ev_val.DEFAULT_EMBARGO_DAYS,
    as_of: str | None = None,
    hypothesis_family: str | None = None,
    prior_fdr_trials: Sequence[ev_val.FdrTrialInput] | None = None,
    oos_peek_count: int = 0,
    n_perm_base: int = ev_val.DEFAULT_PERM_BASE,
    n_perm_adaptive: int = ev_val.DEFAULT_PERM_ADAPTIVE,
) -> EventValidationV2Report:
    """Run Events Protocol v2 (`v2.1`) quantitative validation with strict OOS isolation.

    Modes:
      - `descriptive`: Dev-only descriptive summary (no placebo, no robustness gate oracle, no
        per-onset excess tuning vector, no OOS).
      - `explore`: Dev-only full robustness validation + Stars-and-Bars placebo (`p_value`);
        NEVER reads OOS.
      - `promote_check`: Dev + placebo + hierarchical Simes/BH/Benjamini-Bogomolov FDR; only if
        Dev, candidate FDR, and `oos_peek_count <= 3` ALL pass does it evaluate Sealed Final OOS
        (`>= oos_start`) using strictly Dev-fitted baselines.
    """
    if mode not in ("descriptive", "explore", "promote_check"):
        raise ValueError(f"不支持的验证模式：{mode}")
    else:
        pass
    oos_start_norm = date.fromisoformat(oos_start[:10]).isoformat()
    as_of_norm = date.fromisoformat(as_of[:10]).isoformat() if as_of is not None else None
    fam_clean = (
        hypothesis_family.strip()
        if isinstance(hypothesis_family, str) and hypothesis_family.strip()
        else None
    )

    validated = validate_spec(spec, eligible_series=eligible_series)
    refs = {
        k: validate_spec(v, eligible_series=eligible_series)
        for k, v in (referenced_events or {}).items()
    }
    topo_specs = _resolve_topo_order(validated, refs)
    spec_hash = compute_spec_hash(validated, referenced_events=refs)
    cadence_map = cadences or {}
    rule_map = avail_rules or {}
    members_map = state_members or {}
    h = validated.gate.primary_horizon
    dir_sign = 1 if validated.gate.direction == "better" else -1
    eff_min_spread = max(ev_val.DEFAULT_MIN_EXCESS_SPREAD_PP, validated.gate.min_spread_pp)

    # HARD SEAL: truncate ALL inputs strictly `< oos_start_norm` BEFORE any Dev calculation.
    # In `descriptive` and `explore` modes, raw inputs are never touched again after this point.
    dev_dates, dev_prices = _clean_benchmark(
        benchmark_prices, as_of=as_of_norm, before_date=oos_start_norm
    )
    dev_series, dev_states = _truncate_inputs(
        series=series,
        states=states,
        avail_rules=rule_map,
        as_of=as_of_norm,
        before_date=oos_start_norm,
    )
    dev_regime_cells = _extract_regime_cells(dev_dates, dev_states, cadence_map)
    used_series_keys = sorted(
        {
            c.reading
            for s in topo_specs
            for c in s.conditions
            if c.kind in ("percentile", "change", "drawdown_from_high", "value")
            and c.reading in dev_series
        }
    )
    extra_dev_series = {k: dev_series[k] for k in used_series_keys}
    data_fingerprint = ev_val.compute_data_fingerprint(
        dev_dates,
        dev_prices,
        oos_start=oos_start_norm,
        regime_cells=dev_regime_cells,
        extra_series=extra_dev_series,
    )

    eff_embargo = ev_val.effective_embargo_sessions(dev_dates, oos_start_norm, embargo_days)
    dev_price_limit_excl = max(0, len(dev_dates) - eff_embargo)
    dev_purge_end = dev_dates[dev_price_limit_excl - 1] if dev_price_limit_excl > 0 else None

    dev_statuses, dev_conds = evaluate_event_series(
        validated,
        calendar=dev_dates,
        series=dev_series,
        states=dev_states,
        cadences=cadence_map,
        avail_rules=rule_map,
        eligible_series=eligible_series,
        state_members=members_map,
        referenced_events=refs,
    )
    dev_valid, dev_trig, dev_ctrl = _extract_masks(dev_statuses, dev_conds, validated)
    dev_metrics = ev_val.compute_forward_metrics(dev_prices, h, validated.gate.metric)
    dev_evaluable = [
        i
        for i in range(len(dev_dates))
        if dev_valid[i] and i + h < dev_price_limit_excl and dev_metrics[i] is not None
    ]
    dev_evaluable_set = set(dev_evaluable)

    dev_trig_valid = [i for i in range(len(dev_dates)) if dev_trig[i] and dev_prices[i] > 0.0]
    dev_all_onsets = ev_val.extract_cluster_onsets(dev_trig_valid, h)
    dev_onsets = [t for t in dev_all_onsets if t in dev_evaluable_set]

    dev_baselines = ev_val.compute_regime_baselines(
        dev_evaluable,
        dev_metrics,
        dev_trig,
        dev_onsets,
        dev_regime_cells,
        horizon=h,
        control_mask=dev_ctrl,
    )
    incremental = ev_val.evaluate_incremental_coverage(dev_onsets, dev_regime_cells, dev_baselines)

    excess_by_idx: dict[int, float] = {}
    for i in dev_evaluable:
        t_raw, c_raw = dev_regime_cells[i]
        mu, level = dev_baselines.resolve(
            (ev_val.normalize_state(t_raw), ev_val.normalize_state(c_raw))
        )
        m_val = dev_metrics[i]
        if mu is not None and level != "missing" and m_val is not None:
            excess_by_idx[i] = dir_sign * (m_val - mu)
        else:
            pass

    scored_onsets = [t for t in dev_onsets if t in excess_by_idx]
    onset_dates = tuple(dev_dates[t] for t in scored_onsets)
    onset_excess_map = {t: excess_by_idx[t] for t in scored_onsets}
    onset_excess = [onset_excess_map[t] for t in scored_onsets]

    n_ep_dev = len(scored_onsets)
    stat_obs = (sum(onset_excess) / n_ep_dev) if n_ep_dev > 0 else None
    median_excess = _median(onset_excess) if n_ep_dev > 0 else None
    same_sign_count = sum(1 for x in onset_excess if x > 0.0)
    same_sign_required = (
        math.ceil(ev_val.MIN_SAME_SIGN_RATE * n_ep_dev) if n_ep_dev > 0 else ev_val.MIN_DEV_EPISODES
    )
    same_sign_rate = (same_sign_count / n_ep_dev) if n_ep_dev > 0 else None

    loo: ev_val.LeaveOneEpisodeOutResult | None = None
    walk_forward: ev_val.WalkForwardResult | None = None
    crisis_loo: ev_val.LeaveOneCrisisOutResult | None = None
    plateau: ParameterPlateauResult | None = None
    placebo: ev_val.PlaceboResult | None = None
    fdr_res: ev_val.FamilyFdrResult | None = None
    spec_fdr_res: ev_val.SpecFdrResult | None = None
    fdr_m: int | None = None
    oos_res: ev_val.SealedOosResult | None = None
    dev_pass: bool | None = None
    fdr_pass: bool | None = None
    oos_pass: bool | None = None
    dsr_res: ev_val.DeflatedSharpeResult | None = None
    boot_ci_res: ev_val.BootstrapCiResult | None = None
    wfe_dev_val: float | None = None
    wfe_oos_val: float | None = None
    cycle_res: tuple[ev_val.CycleBucketResult, ...] = ()
    failure_reasons: list[str] = []
    verdict: ev_val.ValidationVerdict

    if mode == "descriptive":
        # Descriptive mode deliberately withholds robustness gate verdicts, per-onset excess
        # vectors, placebo p-values, and OOS metrics so read-only CLI cannot act as a free oracle.
        verdict = "descriptive"
        reported_onset_dates: tuple[str, ...] = ()
        reported_onset_excess: tuple[float, ...] = ()
    else:
        reported_onset_dates = onset_dates
        reported_onset_excess = tuple(round(v, 4) for v in onset_excess)

        loo = ev_val.evaluate_leave_one_episode_out(onset_excess)
        walk_forward = ev_val.evaluate_purged_walk_forward(
            dev_dates,
            dev_evaluable,
            scored_onsets,
            dev_metrics,
            dev_trig,
            dev_regime_cells,
            horizon=h,
            dir_sign=dir_sign,
            dev_price_limit_excl=dev_price_limit_excl,
            control_mask=dev_ctrl,
            all_dev_onsets=dev_all_onsets,
        )
        crisis_loo = ev_val.evaluate_leave_one_crisis_out(
            dev_dates,
            scored_onsets,
            onset_excess_map,
            horizon=h,
            dev_evaluable_indices=dev_evaluable,
        )
        plateau = evaluate_parameter_plateau(
            validated,
            dev_dates=dev_dates,
            dev_prices=dev_prices,
            dev_metrics=dev_metrics,
            dev_regime_cells=dev_regime_cells,
            dev_price_limit_excl=dev_price_limit_excl,
            dev_series=dev_series,
            dev_states=dev_states,
            cadences=cadence_map,
            avail_rules=rule_map,
            eligible_series=eligible_series,
            state_members=members_map,
            referenced_events=refs,
            base_episodes=n_ep_dev,
            base_stat_obs=stat_obs,
        )

        if n_ep_dev < ev_val.MIN_DEV_EPISODES:
            failure_reasons.append(
                f"Dev 区间去重叠聚类独立事件仅 {n_ep_dev} 轮，"
                f"低于 Protocol v2 底线 {ev_val.MIN_DEV_EPISODES} 轮"
            )
        else:
            pass
        if n_ep_dev > 0 and same_sign_count < same_sign_required:
            failure_reasons.append(
                f"Dev 同向独立事件仅 {same_sign_count}/{n_ep_dev} 轮，"
                f"低于要求 ≥ {same_sign_required} 轮（65%）"
            )
        else:
            pass
        if stat_obs is None:
            failure_reasons.append("缺少有效的 Dev 状态格子超额均值")
        elif stat_obs < eff_min_spread - 1e-12:
            failure_reasons.append(
                f"Dev 状态格子超额均值仅 {stat_obs:+.2f} pp，低于经济底线 {eff_min_spread:.2f} pp"
            )
        else:
            pass
        if not incremental.passed and incremental.reason is not None:
            failure_reasons.append(incremental.reason)
        else:
            pass
        if not walk_forward.passed and walk_forward.reason is not None:
            failure_reasons.append(walk_forward.reason)
        else:
            pass
        if not loo.passed and loo.reason is not None:
            failure_reasons.append(loo.reason)
        else:
            pass
        if not crisis_loo.passed and crisis_loo.reason is not None:
            failure_reasons.append(crisis_loo.reason)
        else:
            pass
        if not plateau.passed and plateau.reason is not None:
            failure_reasons.append(plateau.reason)
        else:
            pass

        # Restrict placebo pool to `(dev_ctrl[i] or dev_trig[i])` so `condition_subset` draws
        # strictly within the conditioning universe (zero drift bias when base condition has edge).
        elig_for_placebo = [
            i for i in dev_evaluable if i in excess_by_idx and (dev_ctrl[i] or dev_trig[i])
        ]
        if n_ep_dev >= 1 and ev_val.count_non_overlapping_windows(elig_for_placebo, h) >= n_ep_dev:
            placebo = ev_val.run_stars_and_bars_placebo(
                elig_for_placebo,
                excess_by_idx,
                scored_onsets,
                horizon=h,
                spec_hash=spec_hash,
                data_fingerprint=data_fingerprint,
                n_perm_base=n_perm_base,
                n_perm_adaptive=n_perm_adaptive,
            )
            if placebo.p_value > ev_val.FDR_ALPHA + 1e-15:
                failure_reasons.append(
                    f"Stars-and-Bars 置换检验 p={placebo.p_value:.4f} > {ev_val.FDR_ALPHA:.2f}"
                )
            else:
                pass
        else:
            failure_reasons.append("Dev 合格区间不足，无法执行 Stars-and-Bars 置换检验")

        # Diagnostic anti-overfitting metrics computed strictly on Dev episodes (zero OOS touch).
        _, diag_perm_seed = ev_val.derive_perm_seed(spec_hash, data_fingerprint)
        distinct_specs = {t.spec_hash for t in (prior_fdr_trials or ()) if t.is_first_for_hash}
        distinct_specs.add(spec_hash)
        dsr_res = ev_val.compute_deflated_sharpe_ratio(
            onset_excess,
            n_trials=len(distinct_specs),
        )
        boot_ci_res = ev_val.compute_bootstrap_ci(
            onset_excess,
            perm_seed=diag_perm_seed,
        )

        dev_pass = len(failure_reasons) == 0
        if mode == "explore":
            verdict = "pass_dev" if dev_pass else "fail_dev"
        else:
            # promote_check: evaluate FDR only after Dev passes; evaluate OOS only after Dev + FDR
            # + uncontaminated peek budget.
            if not dev_pass:
                verdict = "fail_dev"
            else:
                assert placebo is not None
                fam = fam_clean if fam_clean is not None else validated.key
                fdr_trials = list(prior_fdr_trials or ())
                fdr_trials.append(
                    ev_val.FdrTrialInput(
                        spec_hash=spec_hash,
                        hypothesis_family=fam,
                        p_value=placebo.p_value,
                        is_first_for_hash=True,
                    )
                )
                fdr_table = ev_val.evaluate_simes_bh_fdr(fdr_trials, alpha=ev_val.FDR_ALPHA)
                fdr_m = fdr_table.m_families
                fdr_res = fdr_table.families[fam]
                spec_fdr_res = fdr_table.specs[spec_hash]
                fdr_pass = spec_fdr_res.passed
                if not fdr_pass:
                    if not fdr_res.passed:
                        failure_reasons.append(
                            f"两级 Simes + BH-FDR 族级检验未通过（族 {fam}："
                            f"Simes p={fdr_res.simes_p:.4f}，q={fdr_res.q_value:.4f} "
                            f"> {ev_val.FDR_ALPHA:.2f}，M={fdr_m}）"
                        )
                    else:
                        failure_reasons.append(
                            f"Benjamini-Bogomolov 族内候选检验未通过（族 {fam}："
                            f"候选 p={spec_fdr_res.registered_p:.4f}，"
                            f"族内 q={spec_fdr_res.within_family_q:.4f} > "
                            f"选择性门槛 {spec_fdr_res.within_family_alpha:.4f}）"
                        )
                    verdict = "fail_fdr"
                elif oos_peek_count > ev_val.MAX_OOS_PEEKS_UNCONTAMINATED:
                    # Short-circuit BEFORE touching OOS data so contaminated families cannot act
                    # as a free OOS oracle.
                    oos_res = ev_val.evaluate_sealed_oos(
                        (),
                        (),
                        (),
                        (),
                        (),
                        dev_baselines,
                        oos_start=oos_start_norm,
                        dir_sign=dir_sign,
                        oos_peek_count=oos_peek_count,
                    )
                    oos_pass = False
                    if oos_res.reason is not None:
                        failure_reasons.append(oos_res.reason)
                    else:
                        pass
                    verdict = "fail_oos"
                else:
                    # Only NOW inspect the Sealed Final OOS slice (`>= oos_start_norm`).
                    all_dates, all_prices = _clean_benchmark(
                        benchmark_prices, as_of=as_of_norm, before_date=None
                    )
                    all_series, all_states = _truncate_inputs(
                        series=series,
                        states=states,
                        avail_rules=rule_map,
                        as_of=as_of_norm,
                        before_date=None,
                    )
                    all_regime_cells = _extract_regime_cells(all_dates, all_states, cadence_map)
                    all_statuses, all_conds = evaluate_event_series(
                        validated,
                        calendar=all_dates,
                        series=all_series,
                        states=all_states,
                        cadences=cadence_map,
                        avail_rules=rule_map,
                        eligible_series=eligible_series,
                        state_members=members_map,
                        referenced_events=refs,
                    )
                    all_valid, all_trig, _ = _extract_masks(all_statuses, all_conds, validated)
                    all_metrics = ev_val.compute_forward_metrics(
                        all_prices, h, validated.gate.metric
                    )
                    all_trig_valid = [
                        i for i in range(len(all_dates)) if all_trig[i] and all_prices[i] > 0.0
                    ]
                    all_onsets = ev_val.extract_cluster_onsets(all_trig_valid, h)
                    oos_evaluable = [
                        i
                        for i in range(len(all_dates))
                        if all_dates[i] >= oos_start_norm
                        and all_valid[i]
                        and i + h < len(all_dates)
                        and all_metrics[i] is not None
                    ]
                    oos_evaluable_set = set(oos_evaluable)
                    oos_onsets = [t for t in all_onsets if t in oos_evaluable_set]
                    oos_res = ev_val.evaluate_sealed_oos(
                        all_dates,
                        oos_evaluable,
                        oos_onsets,
                        all_metrics,
                        all_regime_cells,
                        dev_baselines,
                        oos_start=oos_start_norm,
                        dir_sign=dir_sign,
                        oos_peek_count=oos_peek_count,
                    )
                    oos_pass = oos_res.passed
                    if oos_res.status == "insufficient_oos":
                        if oos_res.reason is not None:
                            failure_reasons.append(oos_res.reason)
                        else:
                            pass
                        verdict = "insufficient_oos"
                    elif not oos_res.passed:
                        if oos_res.reason is not None:
                            failure_reasons.append(oos_res.reason)
                        else:
                            pass
                        verdict = "fail_oos"
                    else:
                        verdict = "promotable"

        wfe_dev_val, wfe_oos_val = ev_val.compute_walk_forward_efficiency(
            walk_forward, stat_obs, oos_res
        )
        cycle_res = ev_val.evaluate_cycle_breakdown(
            dev_dates,
            dev_evaluable,
            scored_onsets,
            onset_excess_map,
            oos_result=oos_res,
        )

    return EventValidationV2Report(
        protocol_version=PROTOCOL_V2_VERSION,
        mode=mode,
        verdict=verdict,
        event_key=validated.key,
        name=validated.name,
        spec_hash=spec_hash,
        hypothesis_family=fam_clean,
        data_fingerprint=data_fingerprint,
        primary_horizon=h,
        metric=validated.gate.metric,
        direction=validated.gate.direction,
        direction_sign=dir_sign,
        control_mode=validated.control_mode,
        dev_start=dev_dates[0] if dev_dates else None,
        dev_end=dev_dates[-1] if dev_dates else None,
        dev_purge_end=dev_purge_end,
        embargo_days=eff_embargo,
        oos_start=oos_start_norm,
        oos_end=oos_res.oos_end if oos_res is not None else None,
        dev_evaluable_days=len(dev_evaluable),
        n_episodes_dev=n_ep_dev,
        dev_onset_dates=reported_onset_dates,
        dev_onset_excess_pp=reported_onset_excess,
        stat_obs=round(stat_obs, 4) if stat_obs is not None else None,
        median_excess_pp=round(median_excess, 4) if median_excess is not None else None,
        min_spread_pp=eff_min_spread,
        same_sign_count=same_sign_count,
        same_sign_required=same_sign_required,
        same_sign_rate=round(same_sign_rate, 4) if same_sign_rate is not None else None,
        incremental=incremental,
        walk_forward=walk_forward,
        leave_one_episode_out=loo,
        leave_one_crisis_out=crisis_loo,
        parameter_plateau=plateau,
        placebo=placebo,
        fdr=fdr_res,
        spec_fdr=spec_fdr_res,
        fdr_m_families=fdr_m,
        oos=oos_res,
        dev_pass=dev_pass,
        fdr_pass=fdr_pass,
        oos_pass=oos_pass,
        failure_reasons=tuple(failure_reasons),
        target_symbol=validated.target_symbol,
        dsr=dsr_res,
        bootstrap_ci=boot_ci_res,
        wfe_dev=wfe_dev_val,
        wfe_oos=wfe_oos_val,
        cycle_breakdown=cycle_res,
    )


def validation_v2_to_dict(report: EventValidationV2Report) -> dict[str, Any]:
    """Serialize an `EventValidationV2Report` into a deterministic JSON-compatible dict."""
    placebo_dict: dict[str, Any] | None
    if report.placebo is not None:
        placebo_dict = {
            "stat_obs": round(report.placebo.stat_obs, 4),
            "p_value": round(report.placebo.p_value, 6),
            "n_perm": report.placebo.n_perm,
            "perm_seed": report.placebo.perm_seed,
            "ge_count": report.placebo.ge_count,
            "k_onsets": report.placebo.k_onsets,
            "eligible_days": report.placebo.eligible_days,
            "extended_adaptive": report.placebo.extended_adaptive,
            "sampler": report.placebo.sampler,
        }
    else:
        placebo_dict = None

    fdr_dict: dict[str, Any] | None
    if report.fdr is not None:
        sf = report.spec_fdr
        fdr_dict = {
            "hypothesis_family": report.fdr.hypothesis_family,
            "n_specs": report.fdr.n_specs,
            "m_families": report.fdr_m_families,
            "simes_p": round(report.fdr.simes_p, 6),
            "rank": report.fdr.rank,
            "bh_threshold": round(report.fdr.bh_threshold, 6),
            "q_value": round(report.fdr.q_value, 6),
            "family_passed": report.fdr.passed,
            "registered_p": round(sf.registered_p, 6) if sf is not None else None,
            "rank_in_family": sf.rank_in_family if sf is not None else None,
            "within_family_alpha": round(sf.within_family_alpha, 6) if sf is not None else None,
            "within_family_threshold": (
                round(sf.within_family_threshold, 6) if sf is not None else None
            ),
            "within_family_q": round(sf.within_family_q, 6) if sf is not None else None,
            "passed": sf.passed if sf is not None else report.fdr.passed,
        }
    else:
        fdr_dict = None

    oos_dict: dict[str, Any] | None
    if report.oos is not None:
        oos_dict = {
            "oos_start": report.oos.oos_start,
            "oos_end": report.oos.oos_end,
            "evaluable_days": report.oos.evaluable_days,
            "n_episodes": report.oos.n_episodes,
            "missing_baseline_episodes": report.oos.missing_baseline_episodes,
            "mean_excess_pp": report.oos.mean_excess_pp,
            "median_excess_pp": report.oos.median_excess_pp,
            "win_rate": report.oos.win_rate,
            "status": report.oos.status,
            "passed": report.oos.passed,
            "oos_peek_count": report.oos.oos_peek_count,
            "oos_contaminated": report.oos.oos_contaminated,
            "onset_dates": list(report.oos.onset_dates),
            "onset_excess_pp": list(report.oos.onset_excess_pp),
            "reason": report.oos.reason,
        }
    else:
        oos_dict = None

    wf_dict: dict[str, Any] | None
    if report.walk_forward is not None:
        wf_dict = {
            "evaluable_folds": report.walk_forward.evaluable_folds,
            "passing_folds": report.walk_forward.passing_folds,
            "passed": report.walk_forward.passed,
            "reason": report.walk_forward.reason,
            "folds": [
                {
                    "fold_index": f.fold_index,
                    "date_start": f.date_start,
                    "date_end": f.date_end,
                    "evaluable_days": f.evaluable_days,
                    "n_episodes": f.n_episodes,
                    "mean_excess_pp": f.mean_excess_pp,
                    "same_sign_rate": f.same_sign_rate,
                    "status": f.status,
                }
                for f in report.walk_forward.folds
            ],
        }
    else:
        wf_dict = None

    loo_dict: dict[str, Any] | None
    if report.leave_one_episode_out is not None:
        loo_dict = {
            "total_excess_pp": report.leave_one_episode_out.total_excess_pp,
            "best_episode_excess_pp": report.leave_one_episode_out.best_episode_excess_pp,
            "max_episode_share": report.leave_one_episode_out.max_episode_share,
            "mean_without_best_pp": report.leave_one_episode_out.mean_without_best_pp,
            "passed": report.leave_one_episode_out.passed,
            "reason": report.leave_one_episode_out.reason,
        }
    else:
        loo_dict = None

    crisis_dict: dict[str, Any] | None
    if report.leave_one_crisis_out is not None:
        crisis_dict = {
            "covered_crises": report.leave_one_crisis_out.covered_crises,
            "passed": report.leave_one_crisis_out.passed,
            "reason": report.leave_one_crisis_out.reason,
            "crises": [
                {
                    "crisis_key": c.crisis_key,
                    "window_start": c.window_start,
                    "window_end": c.window_end,
                    "covered": c.covered,
                    "dropped_episodes": c.dropped_episodes,
                    "remaining_episodes": c.remaining_episodes,
                    "mean_excess_pp": c.mean_excess_pp,
                    "status": c.status,
                }
                for c in report.leave_one_crisis_out.crises
            ],
        }
    else:
        crisis_dict = None

    plateau_dict: dict[str, Any] | None
    if report.parameter_plateau is not None:
        plateau_dict = {
            "status": report.parameter_plateau.status,
            "passed": report.parameter_plateau.passed,
            "min_required_episodes": report.parameter_plateau.min_required_episodes,
            "min_required_excess_pp": report.parameter_plateau.min_required_excess_pp,
            "reason": report.parameter_plateau.reason,
            "variants": [
                {
                    "label": v.label,
                    "condition_index": v.condition_index,
                    "parameter": v.parameter,
                    "direction": v.direction,
                    "original_value": v.original_value,
                    "perturbed_value": v.perturbed_value,
                    "n_episodes_dev": v.n_episodes_dev,
                    "mean_excess_pp": v.mean_excess_pp,
                    "passed": v.passed,
                }
                for v in report.parameter_plateau.variants
            ],
        }
    else:
        plateau_dict = None

    return {
        "protocol_version": report.protocol_version,
        "mode": report.mode,
        "verdict": report.verdict,
        "event_key": report.event_key,
        "name": report.name,
        "target_symbol": report.target_symbol,
        "spec_hash": report.spec_hash,
        "hypothesis_family": report.hypothesis_family,
        "data_fingerprint": report.data_fingerprint,
        "primary_horizon": report.primary_horizon,
        "metric": report.metric,
        "direction": report.direction,
        "direction_sign": report.direction_sign,
        "control_mode": report.control_mode,
        "dev_start": report.dev_start,
        "dev_end": report.dev_end,
        "dev_purge_end": report.dev_purge_end,
        "oos_start": report.oos_start,
        "oos_end": report.oos_end,
        "dev_range": {
            "start": report.dev_start,
            "end": report.dev_end,
            "purge_end": report.dev_purge_end,
            "embargo_days": report.embargo_days,
        },
        "oos_range": {
            "start": report.oos_start,
            "end": report.oos_end,
        },
        "dev_evaluable_days": report.dev_evaluable_days,
        "n_episodes_dev": report.n_episodes_dev,
        "dev_onset_dates": list(report.dev_onset_dates),
        "dev_onset_excess_pp": list(report.dev_onset_excess_pp),
        "stat_obs": report.stat_obs,
        "median_excess_pp": report.median_excess_pp,
        "min_spread_pp": report.min_spread_pp,
        "same_sign_count": report.same_sign_count,
        "same_sign_required": report.same_sign_required,
        "same_sign_rate": report.same_sign_rate,
        "same_sign": {
            "count": report.same_sign_count,
            "required": report.same_sign_required,
            "rate": report.same_sign_rate,
        },
        "incremental": {
            "status": report.incremental.status,
            "passed": report.incremental.passed,
            "n_onsets": report.incremental.n_onsets,
            "joint_onsets": report.incremental.joint_onsets,
            "trend_only_onsets": report.incremental.trend_only_onsets,
            "unconditional_onsets": report.incremental.unconditional_onsets,
            "missing_onsets": report.incremental.missing_onsets,
            "fallback_onset_share": report.incremental.fallback_onset_share,
            "onset_levels": list(report.incremental.onset_levels),
            "reason": report.incremental.reason,
        },
        "walk_forward": wf_dict,
        "leave_one_episode_out": loo_dict,
        "leave_one_crisis_out": crisis_dict,
        "parameter_plateau": plateau_dict,
        "placebo": placebo_dict,
        "fdr": fdr_dict,
        "oos": oos_dict,
        "dsr": (
            {
                "dsr": report.dsr.dsr,
                "sr_episode": report.dsr.sr_episode,
                "sr_star": report.dsr.sr_star,
                "skewness": report.dsr.skewness,
                "kurtosis": report.dsr.kurtosis,
                "n_trials": report.dsr.n_trials,
                "k_episodes": report.dsr.k_episodes,
                "valid": report.dsr.valid,
                "reason": report.dsr.reason,
            }
            if report.dsr is not None
            else None
        ),
        "bootstrap_ci": (
            {
                "mean_pp": report.bootstrap_ci.mean_pp,
                "ci_low_pp": report.bootstrap_ci.ci_low_pp,
                "ci_high_pp": report.bootstrap_ci.ci_high_pp,
                "n_boot": report.bootstrap_ci.n_boot,
                "k_episodes": report.bootstrap_ci.k_episodes,
                "excludes_zero": report.bootstrap_ci.excludes_zero,
            }
            if report.bootstrap_ci is not None
            else None
        ),
        "wfe_dev": report.wfe_dev,
        "wfe_oos": report.wfe_oos,
        "cycle_breakdown": [
            {
                "cycle_key": b.cycle_key,
                "label": b.label,
                "start_date": b.start_date,
                "end_date": b.end_date,
                "split": b.split,
                "covered": b.covered,
                "evaluable_days": b.evaluable_days,
                "n_episodes": b.n_episodes,
                "mean_excess_pp": b.mean_excess_pp,
                "win_rate_pct": b.win_rate_pct,
            }
            for b in report.cycle_breakdown
        ],
        "dev_pass": report.dev_pass,
        "fdr_pass": report.fdr_pass,
        "oos_pass": report.oos_pass,
        "failure_reasons": list(report.failure_reasons),
    }


# ---------------------------------------------------------------------------
# Cross-Event Orthogonal Pillar Confluence (strictly causal, polarity-separated)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConfluenceEventInput:
    """One verified published event stream supplied to orthogonal pillar confluence."""

    event_id: int
    key: str
    name: str
    category: EventCategory
    hypothesis_family: str
    direction: GateDirection
    reading_roots: frozenset[str]
    statuses: Mapping[str, DayStatus]


@dataclass(frozen=True)
class ConfluencePillarHit:
    """One event active inside the causal backward `[t-4, t]` confluence window."""

    event_id: int
    key: str
    name: str
    category: EventCategory
    hypothesis_family: str
    direction: GateDirection
    reading_roots: tuple[str, ...]
    trigger_date: str
    is_orthogonal_pillar: bool


@dataclass(frozen=True)
class ConfluenceHorizonStats:
    """Forward benchmark stats for single-pillar vs >=2 orthogonal-pillar episodes."""

    horizon_days: int
    single_episodes: int
    single_median_return_pct: float | None
    single_win_rate_pct: float | None
    single_max_drawdown_pct: float | None
    single_max_runup_pct: float | None
    single_descriptive_only: bool
    multi_episodes: int
    multi_median_return_pct: float | None
    multi_win_rate_pct: float | None
    multi_max_drawdown_pct: float | None
    multi_max_runup_pct: float | None
    multi_descriptive_only: bool
    spread_median_return_pp: float | None


@dataclass(frozen=True)
class ConfluencePolarityHistory:
    """Dev vs OOS historical orthogonal confluence comparison for one polarity."""

    direction: GateDirection
    dev: tuple[ConfluenceHorizonStats, ...]
    oos: tuple[ConfluenceHorizonStats, ...]


@dataclass(frozen=True)
class ConfluenceLivePolarity:
    """Live `[as_of - 4, as_of]` orthogonal pillar status for one polarity."""

    direction: GateDirection
    active_event_count: int
    orthogonal_pillar_count: int
    resonance_active: bool
    hits: tuple[ConfluencePillarHit, ...]


@dataclass(frozen=True)
class ConfluenceReport:
    """Complete live + historical (Dev/OOS split) orthogonal pillar confluence analysis."""

    as_of: str | None
    window_days: int
    benchmark_symbol: str
    oos_start: str
    conflicting: bool
    live_risk_warning: ConfluenceLivePolarity
    live_opportunity: ConfluenceLivePolarity
    history_risk_warning: ConfluencePolarityHistory
    history_opportunity: ConfluencePolarityHistory


def spec_reading_roots(
    spec: EventSpec,
    *,
    referenced_events: Mapping[str, EventSpec] | None = None,
) -> frozenset[str]:
    """Collect canonical primary factor roots across `spec` and transitive `event_ref`s."""
    validated = validate_spec(spec)
    refs = {k: validate_spec(v) for k, v in (referenced_events or {}).items()}
    order = _resolve_topo_order(validated, refs)
    return frozenset(
        reading_root(c.reading) for s in order for c in s.conditions if c.kind != "event_ref"
    )


def are_events_orthogonal(a: ConfluenceEventInput, b: ConfluenceEventInput) -> bool:
    """Two events are orthogonal iff category, family, and reading roots are all disjoint."""
    return (
        a.category != b.category
        and a.hypothesis_family != b.hypothesis_family
        and a.reading_roots.isdisjoint(b.reading_roots)
    )


def _max_orthogonal_clique(
    active: Sequence[ConfluenceEventInput],
) -> tuple[ConfluenceEventInput, ...]:
    """Deterministically find the largest mutually orthogonal subset of active events."""
    ordered = sorted(active, key=lambda e: (e.key, e.event_id))
    n = len(ordered)
    if n <= 1:
        return tuple(ordered)
    else:
        pass

    adj: list[set[int]] = [set() for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            if are_events_orthogonal(ordered[i], ordered[j]):
                adj[i].add(j)
                adj[j].add(i)
            else:
                pass

    if n > 24:
        # Deterministic greedy fallback for unusually large active sets.
        chosen_idx: list[int] = []
        for idx in sorted(range(n), key=lambda i: (-len(adj[i]), ordered[i].key)):
            if all(idx in adj[c] for c in chosen_idx):
                chosen_idx.append(idx)
            else:
                pass
        chosen_idx.sort()
        return tuple(ordered[i] for i in chosen_idx)
    else:
        pass

    best: list[int] = []

    def _search(candidates: list[int], current: list[int]) -> None:
        nonlocal best
        if len(current) + len(candidates) <= len(best):
            return
        else:
            pass
        if not candidates:
            if len(current) > len(best):
                best = list(current)
            else:
                pass
            return
        else:
            pass
        for pos, v in enumerate(candidates):
            if len(current) + (len(candidates) - pos) <= len(best):
                break
            else:
                pass
            next_cands = [u for u in candidates[pos + 1 :] if u in adj[v]]
            current.append(v)
            _search(next_cands, current)
            current.pop()

    _search(list(range(n)), [])
    return tuple(ordered[i] for i in best)


def _summarize_confluence_split(
    dates: Sequence[str],
    prices: Sequence[float],
    pillar_counts: Sequence[int],
    *,
    is_oos: bool,
    oos_start: str,
    horizons: Sequence[int],
) -> tuple[ConfluenceHorizonStats, ...]:
    """Compute clustered non-overlapping single- vs multi-pillar stats on one Dev or OOS split."""
    n = len(dates)
    if is_oos:
        split_mask = [d >= oos_start for d in dates]
        limit_excl = n
    else:
        split_mask = [d < oos_start for d in dates]
        dev_end_excl = next((i for i, d in enumerate(dates) if d >= oos_start), n)
        limit_excl = dev_end_excl

    out: list[ConfluenceHorizonStats] = []
    for h in horizons:
        fwd_ret = ev_val.compute_forward_metrics(prices, h, "return")
        fwd_dd = ev_val.compute_forward_metrics(prices, h, "drawdown")
        fwd_ru = ev_val.compute_forward_runup(prices, h)

        single_days = [
            i
            for i in range(limit_excl)
            if split_mask[i] and pillar_counts[i] == 1 and prices[i] > 0.0
        ]
        multi_days = [
            i
            for i in range(limit_excl)
            if split_mask[i] and pillar_counts[i] >= 2 and prices[i] > 0.0
        ]

        single_onsets = [
            t
            for t in ev_val.extract_cluster_onsets(single_days, h)
            if t + h < limit_excl and fwd_ret[t] is not None
        ]
        multi_onsets = [
            t
            for t in ev_val.extract_cluster_onsets(multi_days, h)
            if t + h < limit_excl and fwd_ret[t] is not None
        ]

        def _agg(
            onsets: Sequence[int],
            rets_arr: Sequence[float | None],
            dds_arr: Sequence[float | None],
            rus_arr: Sequence[float | None],
        ) -> tuple[int, float | None, float | None, float | None, float | None]:
            if not onsets:
                return 0, None, None, None, None
            else:
                pass
            rets = [float(rets_arr[t]) for t in onsets if rets_arr[t] is not None]
            dds = [float(dds_arr[t]) for t in onsets if dds_arr[t] is not None]
            rus = [float(rus_arr[t]) for t in onsets if rus_arr[t] is not None]
            cnt = len(rets)
            if cnt == 0:
                return 0, None, None, None, None
            else:
                pass
            med_r = round(_median(rets), 2)
            win_r = round(sum(1 for r in rets if r > 0.0) / cnt * 100.0, 2)
            max_dd = round(min(dds), 2) if dds else None
            max_ru = round(max(rus), 2) if rus else None
            return cnt, med_r, win_r, max_dd, max_ru

        s_n, s_med, s_win, s_dd, s_ru = _agg(single_onsets, fwd_ret, fwd_dd, fwd_ru)
        m_n, m_med, m_win, m_dd, m_ru = _agg(multi_onsets, fwd_ret, fwd_dd, fwd_ru)
        spread = round(m_med - s_med, 2) if m_med is not None and s_med is not None else None
        out.append(
            ConfluenceHorizonStats(
                horizon_days=h,
                single_episodes=s_n,
                single_median_return_pct=s_med,
                single_win_rate_pct=s_win,
                single_max_drawdown_pct=s_dd,
                single_max_runup_pct=s_ru,
                single_descriptive_only=s_n < CONFLUENCE_MIN_DESCRIPTIVE_EPISODES,
                multi_episodes=m_n,
                multi_median_return_pct=m_med,
                multi_win_rate_pct=m_win,
                multi_max_drawdown_pct=m_dd,
                multi_max_runup_pct=m_ru,
                multi_descriptive_only=m_n < CONFLUENCE_MIN_DESCRIPTIVE_EPISODES,
                spread_median_return_pp=spread,
            )
        )
    return tuple(out)


def compute_orthogonal_confluence(
    events: Sequence[ConfluenceEventInput],
    *,
    benchmark_prices: Series,
    benchmark_symbol: str = DEFAULT_TARGET_SYMBOL,
    window_days: int = CONFLUENCE_WINDOW_DAYS,
    oos_start: str = FINAL_OOS_START,
    horizons: Sequence[int] = DEFAULT_HORIZONS,
) -> ConfluenceReport:
    """Compute causal `[t-window+1, t]` orthogonal pillar confluence across published events.

    Enforces:
    - Backward-only rolling window `[t - window_days + 1, t]` (zero future lookahead).
    - Strict polarity separation (`worse` risk warnings vs `better` opportunity signals),
      flagging simultaneous opposing triggers explicitly as `conflicting = True`.
    - True orthogonality requiring distinct `category`, distinct `hypothesis_family`, AND
      disjoint primary `reading_roots`.
    - Historical forward returns split cleanly into `dev (< oos_start)` and `oos (>= oos_start)`.
    """
    if window_days < 1:
        raise ValueError("window_days must be >= 1")
    else:
        pass

    dedup: dict[str, float] = {}
    for d, p in benchmark_prices:
        if math.isfinite(p) and p > 0.0:
            dedup[d] = float(p)
        else:
            pass
    ordered_bench = sorted(dedup.items())
    dates = [d for d, _ in ordered_bench]
    prices = [p for _, p in ordered_bench]
    n = len(dates)

    if n == 0:
        empty_worse = ConfluenceLivePolarity("worse", 0, 0, False, ())
        empty_better = ConfluenceLivePolarity("better", 0, 0, False, ())
        return ConfluenceReport(
            as_of=None,
            window_days=window_days,
            benchmark_symbol=benchmark_symbol,
            oos_start=oos_start,
            conflicting=False,
            live_risk_warning=empty_worse,
            live_opportunity=empty_better,
            history_risk_warning=ConfluencePolarityHistory("worse", (), ()),
            history_opportunity=ConfluencePolarityHistory("better", (), ()),
        )
    else:
        pass

    worse_counts = [0] * n
    better_counts = [0] * n
    last_trig_idx: list[int | None] = [None] * len(events)
    last_worse_active: list[tuple[ConfluenceEventInput, str]] = []
    last_better_active: list[tuple[ConfluenceEventInput, str]] = []
    last_worse_clique: tuple[ConfluenceEventInput, ...] = ()
    last_better_clique: tuple[ConfluenceEventInput, ...] = ()

    for t, day in enumerate(dates):
        w_active: list[tuple[ConfluenceEventInput, str]] = []
        b_active: list[tuple[ConfluenceEventInput, str]] = []
        for idx, ev_in in enumerate(events):
            if ev_in.statuses.get(day) == "triggered":
                last_trig_idx[idx] = t
            else:
                pass
            lt = last_trig_idx[idx]
            if lt is not None and t - lt < window_days:
                pair = (ev_in, dates[lt])
                if ev_in.direction == "worse":
                    w_active.append(pair)
                else:
                    b_active.append(pair)
            else:
                pass

        w_clique = _max_orthogonal_clique([item[0] for item in w_active])
        b_clique = _max_orthogonal_clique([item[0] for item in b_active])
        worse_counts[t] = len(w_clique)
        better_counts[t] = len(b_clique)
        if t == n - 1:
            last_worse_active = w_active
            last_better_active = b_active
            last_worse_clique = w_clique
            last_better_clique = b_clique
        else:
            pass

    def _build_live(
        direction: GateDirection,
        active_pairs: Sequence[tuple[ConfluenceEventInput, str]],
        clique: Sequence[ConfluenceEventInput],
    ) -> ConfluenceLivePolarity:
        pillar_ids = {e.event_id for e in clique}
        hits = tuple(
            ConfluencePillarHit(
                event_id=e.event_id,
                key=e.key,
                name=e.name,
                category=e.category,
                hypothesis_family=e.hypothesis_family,
                direction=e.direction,
                reading_roots=tuple(sorted(e.reading_roots)),
                trigger_date=trig_d,
                is_orthogonal_pillar=e.event_id in pillar_ids,
            )
            for e, trig_d in sorted(active_pairs, key=lambda item: (item[0].key, item[0].event_id))
        )
        p_count = len(clique)
        return ConfluenceLivePolarity(
            direction=direction,
            active_event_count=len(hits),
            orthogonal_pillar_count=p_count,
            resonance_active=p_count >= 2,
            hits=hits,
        )

    live_worse = _build_live("worse", last_worse_active, last_worse_clique)
    live_better = _build_live("better", last_better_active, last_better_clique)
    conflicting = (
        live_worse.orthogonal_pillar_count >= 1 and live_better.orthogonal_pillar_count >= 1
    )

    h_list = tuple(sorted({int(h) for h in horizons if int(h) > 0}))
    hist_worse = ConfluencePolarityHistory(
        direction="worse",
        dev=_summarize_confluence_split(
            dates, prices, worse_counts, is_oos=False, oos_start=oos_start, horizons=h_list
        ),
        oos=_summarize_confluence_split(
            dates, prices, worse_counts, is_oos=True, oos_start=oos_start, horizons=h_list
        ),
    )
    hist_better = ConfluencePolarityHistory(
        direction="better",
        dev=_summarize_confluence_split(
            dates, prices, better_counts, is_oos=False, oos_start=oos_start, horizons=h_list
        ),
        oos=_summarize_confluence_split(
            dates, prices, better_counts, is_oos=True, oos_start=oos_start, horizons=h_list
        ),
    )

    return ConfluenceReport(
        as_of=dates[-1],
        window_days=window_days,
        benchmark_symbol=benchmark_symbol,
        oos_start=oos_start,
        conflicting=conflicting,
        live_risk_warning=live_worse,
        live_opportunity=live_better,
        history_risk_warning=hist_worse,
        history_opportunity=hist_better,
    )
