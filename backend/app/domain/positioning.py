"""Futures crowding, 13F change and insider net. None of these is a trade prompt.

Percentile bounds are the draft in the positioning module. Change them with the version.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

POSITIONING_VERSION = "v1"
CROWD_HIGH = 90
CROWD_LOW = 10
LOOKBACK_DAYS = 365 * 3
INSIDER_DAYS = 90

Crowd = Literal["多头拥挤", "空头拥挤"]


def net_position(long: float, short: float) -> float:
    """Leveraged-fund contracts only. Commercial hedges are not included."""
    return long - short


def percentile(rows: list[tuple[str, float]]) -> float | None:
    """Where the latest net sits in the prior three years, 0 at the low and 100 at the high."""
    if not rows:
        return None
    else:
        pass
    end = date.fromisoformat(rows[-1][0])
    start = (end - timedelta(days=LOOKBACK_DAYS)).isoformat()
    window = [value for day, value in rows if day >= start]
    if len(window) < 2:
        return None
    else:
        pass
    latest = window[-1]
    below = sum(value < latest for value in window)
    ties = sum(value == latest for value in window)
    return (below + (ties - 1) / 2) / (len(window) - 1) * 100


def crowd(rank: float | None) -> Crowd | None:
    if rank is None:
        return None
    else:
        pass
    if rank >= CROWD_HIGH:
        return "多头拥挤"
    else:
        pass
    if rank <= CROWD_LOW:
        return "空头拥挤"
    else:
        pass
    return None


def holder_change(latest: float | None, previous: float | None) -> float | None:
    if latest is None or not previous:
        return None
    else:
        pass
    return latest / previous - 1


def insider_net(prints: list[tuple[str, str, float]], today: str) -> float | None:
    """Open-market buy shares minus sell shares over 90 calendar days.

    Grants and exercises are not in `prints`. No open-market print means missing, not zero.
    """
    start = (date.fromisoformat(today) - timedelta(days=INSIDER_DAYS)).isoformat()
    bought = sold = 0.0
    seen = False
    for day, kind, shares in prints:
        if day < start or day > today:
            continue
        else:
            pass
        if kind == "公开买入":
            bought += shares
            seen = True
        elif kind == "公开卖出":
            sold += shares
            seen = True
        else:
            pass
    if not seen:
        return None
    else:
        pass
    return bought - sold


NAAIM_UNAVAILABLE_NOTE = (
    "naaim.org 未提供可直接抓取的结构化机器接口，当前采用 CFTC TFF "
    "资产管理机构（Asset Manager）官方周报仓位作为机构参与度代理指标。"
)


@dataclass(frozen=True)
class TffCohortStats:
    cohort: Literal["asset_manager", "leveraged_money"]
    label_zh: str
    long: float | None
    short: float | None
    net: float | None
    net_change_1w: float | None
    long_pct_oi: float | None
    short_pct_oi: float | None
    net_pct_oi: float | None
    long_ratio_pct: float | None
    net_pct_3y: float | None
    crowd: Crowd | None


@dataclass(frozen=True)
class TffContractSummary:
    symbol: str
    label: str
    as_of: str | None
    asset_manager: TffCohortStats
    leveraged_money: TffCohortStats
    divergence_note_zh: str


def _clean_tff_series(
    rows: Sequence[tuple[str, float]],
    as_of_iso: str | None,
) -> dict[str, float]:
    by_day: dict[str, float] = {}
    for raw_day, raw_val in rows:
        if raw_val is None or isinstance(raw_val, bool):
            continue
        else:
            pass
        text = raw_day.strip()[:10]
        if len(text) != 10:
            continue
        else:
            pass
        try:
            obs_iso = date.fromisoformat(text).isoformat()
        except ValueError:
            continue
        if as_of_iso is not None and obs_iso > as_of_iso:
            continue
        else:
            pass
        val = float(raw_val)
        if math.isfinite(val) and val >= 0.0:
            by_day[obs_iso] = val
        else:
            pass
    return by_day


def _summarize_tff_cohort(
    cohort: Literal["asset_manager", "leveraged_money"],
    label_zh: str,
    long_rows: Sequence[tuple[str, float]],
    short_rows: Sequence[tuple[str, float]],
    pct_oi_long_rows: Sequence[tuple[str, float]],
    pct_oi_short_rows: Sequence[tuple[str, float]],
    as_of_iso: str | None,
) -> tuple[str | None, TffCohortStats]:
    long_map = _clean_tff_series(long_rows, as_of_iso)
    short_map = _clean_tff_series(short_rows, as_of_iso)
    pct_long_map = _clean_tff_series(pct_oi_long_rows, as_of_iso)
    pct_short_map = _clean_tff_series(pct_oi_short_rows, as_of_iso)
    common_days = sorted(set(long_map) & set(short_map))
    if not common_days:
        return None, TffCohortStats(
            cohort=cohort,
            label_zh=label_zh,
            long=None,
            short=None,
            net=None,
            net_change_1w=None,
            long_pct_oi=None,
            short_pct_oi=None,
            net_pct_oi=None,
            long_ratio_pct=None,
            net_pct_3y=None,
            crowd=None,
        )
    else:
        pass
    net_series = [(day, net_position(long_map[day], short_map[day])) for day in common_days]
    latest_day = common_days[-1]
    latest_long = long_map[latest_day]
    latest_short = short_map[latest_day]
    latest_net = net_series[-1][1]
    if len(net_series) >= 2:
        net_change_1w: float | None = latest_net - net_series[-2][1]
    else:
        net_change_1w = None
    long_pct = pct_long_map.get(latest_day)
    short_pct = pct_short_map.get(latest_day)
    if long_pct is not None and short_pct is not None:
        net_pct: float | None = round(long_pct - short_pct, 2)
    else:
        net_pct = None
    gross = latest_long + latest_short
    if gross > 0.0:
        long_ratio_pct: float | None = round(latest_long / gross * 100.0, 2)
    else:
        long_ratio_pct = None
    net_pct_3y = percentile(net_series)
    return latest_day, TffCohortStats(
        cohort=cohort,
        label_zh=label_zh,
        long=latest_long,
        short=latest_short,
        net=latest_net,
        net_change_1w=net_change_1w,
        long_pct_oi=long_pct,
        short_pct_oi=short_pct,
        net_pct_oi=net_pct,
        long_ratio_pct=long_ratio_pct,
        net_pct_3y=net_pct_3y,
        crowd=crowd(net_pct_3y),
    )


def _tff_divergence_note(am: TffCohortStats, lev: TffCohortStats) -> str:
    if am.net is None or lev.net is None:
        return "资产管理机构或杠杆资金数据不完整，暂无法比较方向分歧。"
    elif am.net > 0.0 and lev.net < 0.0:
        return "资产管理机构净多、杠杆资金净空，长短线资金存在多空分歧。"
    elif am.net < 0.0 and lev.net > 0.0:
        return "资产管理机构净空、杠杆资金净多，长短线资金存在多空分歧。"
    elif am.net > 0.0 and lev.net > 0.0:
        return "资产管理机构与杠杆资金同向净多。"
    elif am.net < 0.0 and lev.net < 0.0:
        return "资产管理机构与杠杆资金同向净空。"
    else:
        return "至少一类资金处于净持平状态，方向分化不显著。"


def summarize_tff_contract(
    symbol: str,
    label: str,
    *,
    am_long: Sequence[tuple[str, float]],
    am_short: Sequence[tuple[str, float]],
    am_pct_oi_long: Sequence[tuple[str, float]] = (),
    am_pct_oi_short: Sequence[tuple[str, float]] = (),
    lev_long: Sequence[tuple[str, float]],
    lev_short: Sequence[tuple[str, float]],
    lev_pct_oi_long: Sequence[tuple[str, float]] = (),
    lev_pct_oi_short: Sequence[tuple[str, float]] = (),
    as_of: str | None = None,
) -> TffContractSummary:
    """Summarize CFTC TFF Asset Manager and Leveraged Money positioning for one contract."""
    as_of_iso: str | None = None
    if as_of is not None:
        text = as_of.strip()[:10]
        if len(text) == 10:
            as_of_iso = date.fromisoformat(text).isoformat()
        else:
            pass
    else:
        pass
    am_day, am_stats = _summarize_tff_cohort(
        "asset_manager",
        "资产管理机构",
        am_long,
        am_short,
        am_pct_oi_long,
        am_pct_oi_short,
        as_of_iso,
    )
    lev_day, lev_stats = _summarize_tff_cohort(
        "leveraged_money",
        "杠杆资金",
        lev_long,
        lev_short,
        lev_pct_oi_long,
        lev_pct_oi_short,
        as_of_iso,
    )
    days = [d for d in (am_day, lev_day) if d is not None]
    latest_as_of = max(days) if days else None
    return TffContractSummary(
        symbol=symbol.strip().upper(),
        label=label,
        as_of=latest_as_of,
        asset_manager=am_stats,
        leveraged_money=lev_stats,
        divergence_note_zh=_tff_divergence_note(am_stats, lev_stats),
    )
