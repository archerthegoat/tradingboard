"""Pure shared series/orthogonality primitives extracted from the retired Events stack.

Strictly pure Python (standard library only, zero I/O, zero `pandas`/`numpy`, zero `adjclose`,
zero global RNG, `BARE_IF_LIMIT = 0`).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

GateDirection = Literal["better", "worse"]
DayStatus = Literal["triggered", "not_triggered", "insufficient_data"]
EventCategory = Literal[
    "macro_valuation",
    "volatility_tail",
    "credit_liquidity",
    "sector_fundamental",
    "breadth_rotation",
    "custom",
]

MAX_LAG_DAYS: dict[str, int] = {"daily": 5, "weekly": 14, "monthly": 80}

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

# Series permanently barred from historical backtesting (short-history plumbing / revision risk).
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
    """Return rejection reason if `reading` is barred from historical backtesting."""
    cleaned = reading.strip()
    upper = cleaned.upper()
    if upper in INELIGIBLE_SERIES_REASONS:
        return INELIGIBLE_SERIES_REASONS[upper]
    elif upper.startswith("COT_"):
        return INELIGIBLE_SERIES_REASONS["COT_SNAPSHOTS"]
    else:
        return None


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


@dataclass(frozen=True)
class ConfluenceEventInput:
    """One verified signal stream supplied to orthogonal pillar confluence checks."""

    event_id: int
    key: str
    name: str
    category: EventCategory
    hypothesis_family: str
    direction: GateDirection
    reading_roots: frozenset[str]
    statuses: Mapping[str, DayStatus]


def are_events_orthogonal(a: ConfluenceEventInput, b: ConfluenceEventInput) -> bool:
    """Two entries are orthogonal iff category, family, and reading roots are all disjoint."""
    return (
        a.category != b.category
        and a.hypothesis_family != b.hypothesis_family
        and a.reading_roots.isdisjoint(b.reading_roots)
    )


__all__ = [
    "ConfluenceEventInput",
    "DayStatus",
    "EventCategory",
    "FORBIDDEN_PROMPT_WORDS",
    "GateDirection",
    "INELIGIBLE_SERIES_REASONS",
    "MAX_LAG_DAYS",
    "_precompute_rolling_drawdowns",
    "are_events_orthogonal",
    "is_series_ineligible",
    "reading_root",
]
