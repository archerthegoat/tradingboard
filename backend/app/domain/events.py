"""Declarative event-stream evaluation and point-in-time forward backtest engine (TB-P4).

Strictly pure Python with zero I/O, zero pandas/numpy, and zero lookahead.
Shared identically between `tb event-backtest --spec`, `/api/events/{id}/backtest`,
and live Overview event prompts on `GET /api/screens/market`.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from app.domain import risk
from app.domain.calendar import AvailRule, available_on, expected_obs_date
from app.domain.market import ChangeMode, Series

EVENTS_VERSION = "v1.1"

# Hard-threshold floors (docs/research/index-events.md & docs/modules/events.md).
# An event spec may tighten these floors, never loosen them.
MIN_GATE_SAMPLES = 100
MIN_GATE_SPREAD_PP = 1.5
MIN_PRIMARY_HORIZON = 63
MIN_INDEPENDENT_EPISODES = 4
DEFAULT_HORIZONS: tuple[int, ...] = (5, 21, 63)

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
MAX_LAG_DAYS: dict[str, int] = {"daily": 5, "weekly": 14}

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
Cadence = Literal["daily", "weekly"]

VALID_COMPARE_OPS = frozenset({"gt", "ge", "lt", "le"})
VALID_STATE_OPS = frozenset({"is", "is_not"})
VALID_REF_OPS = frozenset({"is_true", "is_false"})
VALID_RISK_STATES = frozenset({"normal", "alert", "high"})
VALID_METRICS = frozenset({"return", "drawdown"})
VALID_DIRECTIONS = frozenset({"better", "worse"})
VALID_CONTROL_MODES = frozenset({"non_triggered", "condition_subset"})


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


@dataclass(frozen=True)
class HorizonBucketStats:
    sample_count: int
    win_rate_pct: float | None
    median_return_pct: float | None
    mean_return_pct: float | None
    median_drawdown_pct: float | None
    max_drawdown_pct: float | None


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
        )
    )


def spec_to_dict(spec: EventSpec) -> dict[str, Any]:
    """Serialize an EventSpec into a deterministic JSON-compatible dict."""
    return {
        "key": spec.key,
        "name": spec.name,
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
    }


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
        }

    return {
        "events_version": report.events_version,
        "event_key": report.event_key,
        "name": report.name,
        "rationale": report.rationale,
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


def _eval_numeric_condition_on_day(
    cond: EventCondition,
    indexed: _IndexedSeries | None,
    day: str,
    *,
    strict_freshness: bool,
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
    # Truncate raw inputs at `as_of` upfront so future data never enters memory at all.
    trunc_series = {
        k: [
            (d, v)
            for d, v in pts
            if as_of is None
            or (
                d <= as_of
                if rule_map.get(k, "t0") == "t0"
                else available_on(d, rule_map[k]) <= as_of
            )
        ]
        for k, pts in series.items()
    }
    trunc_states = {
        k: [(d, s) for d, s in hist if as_of is None or d <= as_of]
        for k, hist in (states or {}).items()
    }

    idx_series = _index_series(trunc_series, cadence_map, rule_map)
    idx_states = _index_states(trunc_states, cadence_map, state_members or {})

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
                    matched, _, _ = _eval_numeric_condition_on_day(
                        cond,
                        idx_series.get(cond.reading),
                        day,
                        strict_freshness=False,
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
) -> LiveEventEvaluation:
    """Evaluate one published event on `as_of` for Overview display using strict freshness."""
    validated = validate_spec(spec, eligible_series=eligible_series)
    if as_of is None:
        return LiveEventEvaluation(
            event_key=validated.key,
            name=validated.name,
            status="data_incomplete",
            triggered=False,
            prompt="数据未齐（缺少标普 500 最新交易日）",
            as_of=None,
            data_as_of=None,
            lagging_readings=("SPX(缺失)",),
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


def _summarize_bucket(rows: Sequence[tuple[float, float]]) -> HorizonBucketStats:
    if not rows:
        return HorizonBucketStats(0, None, None, None, None, None)
    else:
        pass
    rets = [r for r, _ in rows]
    dds = [d for _, d in rows]
    n = len(rows)
    wins = sum(1 for r in rets if r > 0.0)
    return HorizonBucketStats(
        sample_count=n,
        win_rate_pct=round(wins / n * 100.0, 2),
        median_return_pct=round(_median(rets), 2),
        mean_return_pct=round(sum(rets) / n, 2),
        median_drawdown_pct=round(_median(dds), 2),
        max_drawdown_pct=round(min(dds), 2),
    )


def _count_independent_episodes(triggered_indices: Sequence[int], min_gap: int) -> int:
    """Count non-overlapping trigger clusters separated by at least `min_gap` sessions."""
    episodes = 0
    last_idx: int | None = None
    for idx in triggered_indices:
        if last_idx is None or idx - last_idx >= min_gap:
            episodes += 1
            last_idx = idx
        else:
            pass
    return episodes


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
    as_of: str | None = None,
) -> EventBacktestReport:
    """Run point-in-time event-stream backtest aligned with `domain/risk.py:forward_stats`."""
    validated = validate_spec(spec, eligible_series=eligible_series)
    clean_bench = sorted(
        ((d, v) for d, v in benchmark_prices if math.isfinite(v) and (as_of is None or d <= as_of)),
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
        as_of=as_of,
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

    horizon_reports: list[HorizonComparison] = []
    for h in unique_horizons:
        trig_rows: list[tuple[float, float]] = []
        ctrl_rows: list[tuple[float, float]] = []
        uncond_rows: list[tuple[float, float]] = []
        for i in range(len(bench_vals)):
            if not valid_mask[i] or i + h >= len(bench_vals) or bench_vals[i] <= 0.0:
                continue
            else:
                pass
            window = bench_vals[i : i + h + 1]
            ret_pct = (window[-1] / window[0] - 1.0) * 100.0
            dd_pct = (min(window) / window[0] - 1.0) * 100.0
            pair = (ret_pct, dd_pct)
            uncond_rows.append(pair)
            if triggered_mask[i]:
                trig_rows.append(pair)
            elif control_mask[i]:
                ctrl_rows.append(pair)
            else:
                pass

        trig_stats = _summarize_bucket(trig_rows)
        ctrl_stats = _summarize_bucket(ctrl_rows)
        uncond_stats = _summarize_bucket(uncond_rows)
        spread_ret = (
            round(
                _median([r for r, _ in trig_rows]) - _median([r for r, _ in ctrl_rows]),
                2,
            )
            if trig_rows and ctrl_rows
            else None
        )
        spread_dd = (
            round(
                _median([d for _, d in trig_rows]) - _median([d for _, d in ctrl_rows]),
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
