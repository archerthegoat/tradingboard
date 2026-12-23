"""Pure options chain analytics, OPEX cycle calendar, and volume PCR summaries.

Strictly pure Python with zero I/O. Missing data stays `None`; never fabricates Greeks, OI,
walls, Max Pain, or Gamma Flip when full chain inputs are absent.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.domain import volatility
from app.domain.market import Series

OptionRight = Literal["call", "put"]
OpexWindow = Literal["opex_day", "opex_week", "post_opex", "mid_cycle"]

DEALER_GEX_BASIS = "eod_oi_dealer_long_call_short_put"
DEFAULT_RISK_FREE_RATE = 0.045
GAMMA_FLIP_STEPS = 41
GAMMA_FLIP_MIN_RATIO = 0.75
GAMMA_FLIP_MAX_RATIO = 1.25
MIN_VOLUME_PCR_1Y_OBS = 20
CONTRACT_MULTIPLIER = 100.0
MAX_ABS_D1 = 40.0


@dataclass(frozen=True)
class OptionContractInput:
    expiry: str
    strike: float
    right: OptionRight
    oi: int
    volume: int | None = None
    iv: float | None = None
    gamma: float | None = None


@dataclass(frozen=True)
class ExpiryChainSummary:
    expiry: str
    call_oi: int
    put_oi: int
    oi_pcr: float | None
    net_gex_bn: float
    call_wall: float | None
    put_wall: float | None
    max_pain: float | None


@dataclass(frozen=True)
class ChainAnalytics:
    spot: float
    as_of: str
    total_net_gex_bn: float
    gamma_flip: float | None
    call_wall: float | None
    put_wall: float | None
    max_pain: float | None
    oi_pcr: float | None
    basis: str
    per_expiry: tuple[ExpiryChainSummary, ...]


@dataclass(frozen=True)
class OpexContext:
    as_of: str
    next_monthly_opex: str
    days_to_opex: int
    prev_monthly_opex: str
    days_since_prev_opex: int
    opex_window: OpexWindow
    gex_regime: volatility.GexRegime
    regime_explainer_zh: str


@dataclass(frozen=True)
class VolumePcrSummary:
    symbol: str
    label: str
    as_of: str | None
    call_volume: int | None
    put_volume: int | None
    volume_pcr: float | None
    volume_pcr_1y_pct: float | None


def bs_gamma(
    spot: float,
    strike: float,
    t_years: float,
    iv: float,
    r: float = DEFAULT_RISK_FREE_RATE,
) -> float | None:
    """Black-Scholes Gamma for a European option, or None on invalid/non-positive inputs."""
    if not (
        math.isfinite(spot)
        and math.isfinite(strike)
        and math.isfinite(t_years)
        and math.isfinite(iv)
        and math.isfinite(r)
    ):
        return None
    else:
        pass
    if spot <= 0.0 or strike <= 0.0 or t_years <= 0.0 or iv <= 0.0:
        return None
    else:
        pass
    sigma_sqrt_t = iv * math.sqrt(t_years)
    if not math.isfinite(sigma_sqrt_t) or sigma_sqrt_t <= 0.0:
        return None
    else:
        pass
    d1 = (math.log(spot / strike) + (r + 0.5 * iv * iv) * t_years) / sigma_sqrt_t
    if not math.isfinite(d1):
        return None
    else:
        pass
    if abs(d1) > MAX_ABS_D1:
        return 0.0
    else:
        pass
    pdf = math.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi)
    gamma = pdf / (spot * sigma_sqrt_t)
    if math.isfinite(gamma):
        return gamma
    else:
        return None


def _wall_strike(oi_by_strike: dict[float, int]) -> float | None:
    positive = [(strike, oi) for strike, oi in oi_by_strike.items() if oi > 0]
    if not positive:
        return None
    else:
        pass
    # Deterministic tie-break: smallest strike when aggregate OI matches.
    positive.sort(key=lambda item: (-item[1], item[0]))
    return positive[0][0]


def _max_pain_strike(
    call_oi_by_strike: dict[float, int],
    put_oi_by_strike: dict[float, int],
) -> float | None:
    candidates = sorted(
        {k for k, v in call_oi_by_strike.items() if v > 0}
        | {k for k, v in put_oi_by_strike.items() if v > 0}
    )
    if not candidates:
        return None
    else:
        pass
    best_strike = candidates[0]
    best_payout = math.inf
    for settle in candidates:
        call_payout = math.fsum(
            max(0.0, settle - k) * oi for k, oi in call_oi_by_strike.items() if oi > 0
        )
        put_payout = math.fsum(
            max(0.0, k - settle) * oi for k, oi in put_oi_by_strike.items() if oi > 0
        )
        total_payout = call_payout + put_payout
        if total_payout < best_payout:
            best_payout = total_payout
            best_strike = settle
        else:
            pass
    return best_strike


def _contract_gamma_at_spot(
    contract: OptionContractInput,
    eval_spot: float,
    t_years: float,
    r: float,
    *,
    prefer_supplied: bool,
) -> float | None:
    has_supplied = (
        contract.gamma is not None and math.isfinite(contract.gamma) and contract.gamma > 0.0
    )
    has_iv = (
        contract.iv is not None
        and math.isfinite(contract.iv)
        and contract.iv > 0.0
        and t_years > 0.0
    )
    if prefer_supplied and has_supplied:
        return float(contract.gamma)  # type: ignore[arg-type]
    elif has_iv:
        return bs_gamma(eval_spot, contract.strike, t_years, float(contract.iv), r=r)  # type: ignore[arg-type]
    elif has_supplied:
        return float(contract.gamma)  # type: ignore[arg-type]
    else:
        return None


def _net_gex_bn_at_spot(
    eval_spot: float,
    items: Sequence[tuple[OptionContractInput, float]],
    r: float,
    *,
    prefer_supplied: bool,
) -> float:
    total = 0.0
    scale = CONTRACT_MULTIPLIER * eval_spot * eval_spot * 0.01 / 1e9
    for contract, t_years in items:
        if contract.oi <= 0:
            continue
        else:
            pass
        gamma = _contract_gamma_at_spot(
            contract, eval_spot, t_years, r, prefer_supplied=prefer_supplied
        )
        if gamma is None:
            continue
        else:
            pass
        sign = 1.0 if contract.right == "call" else -1.0
        total += sign * gamma * contract.oi * scale
    return total


def _find_gamma_flip(
    spot: float,
    items: Sequence[tuple[OptionContractInput, float]],
    r: float,
) -> float | None:
    if not items or GAMMA_FLIP_STEPS < 2:
        return None
    else:
        pass
    low_spot = spot * GAMMA_FLIP_MIN_RATIO
    high_spot = spot * GAMMA_FLIP_MAX_RATIO
    step = (high_spot - low_spot) / (GAMMA_FLIP_STEPS - 1)
    grid: list[tuple[float, float]] = []
    for idx in range(GAMMA_FLIP_STEPS):
        s_val = low_spot + step * idx
        g_val = _net_gex_bn_at_spot(s_val, items, r, prefer_supplied=False)
        grid.append((s_val, g_val))

    crossings: list[float] = []
    for idx in range(len(grid) - 1):
        s0, g0 = grid[idx]
        s1, g1 = grid[idx + 1]
        if g0 == 0.0 and g1 == 0.0:
            continue
        elif g0 == 0.0:
            crossings.append(s0)
        elif (g0 < 0.0 and g1 > 0.0) or (g0 > 0.0 and g1 < 0.0):
            s_flip = s0 + (0.0 - g0) * (s1 - s0) / (g1 - g0)
            crossings.append(s_flip)
        else:
            pass

    last_s, last_g = grid[-1]
    prev_g = grid[-2][1]
    if last_g == 0.0 and prev_g != 0.0:
        crossings.append(last_s)
    else:
        pass

    if not crossings:
        return None
    else:
        best = min(crossings, key=lambda val: abs(val - spot))
        return round(best, 2)


def compute_chain_analytics(
    spot: float,
    as_of: str,
    contracts: Sequence[OptionContractInput],
    *,
    r: float = DEFAULT_RISK_FREE_RATE,
) -> ChainAnalytics:
    """Compute EOD dealer net GEX ($B/1% move), walls, Max Pain, OI PCR, and Gamma Flip."""
    if not math.isfinite(spot) or spot <= 0.0:
        raise ValueError(f"spot 必须为正有限数值：{spot!r}")
    else:
        pass
    if not math.isfinite(r):
        raise ValueError(f"无风险利率 r 必须为有限数值：{r!r}")
    else:
        pass
    as_of_date = date.fromisoformat(as_of)

    prepared_all: list[tuple[OptionContractInput, float]] = []
    by_expiry: dict[str, list[tuple[OptionContractInput, float]]] = {}
    agg_call_oi = 0
    agg_put_oi = 0
    agg_call_by_strike: dict[float, int] = {}
    agg_put_by_strike: dict[float, int] = {}

    for c in contracts:
        if not math.isfinite(c.strike) or c.strike <= 0.0:
            raise ValueError(f"strike 必须为正有限数值：{c.strike!r}")
        else:
            pass
        if c.oi < 0:
            raise ValueError(f"oi 不能为负数：{c.oi}")
        else:
            pass
        if c.right not in ("call", "put"):
            raise ValueError(f"right 必须为 'call' 或 'put'：{c.right!r}")
        else:
            pass
        exp_date = date.fromisoformat(c.expiry)
        t_years = max(0, (exp_date - as_of_date).days) / 365.0
        entry = (c, t_years)
        prepared_all.append(entry)
        by_expiry.setdefault(exp_date.isoformat(), []).append(entry)
        if c.right == "call":
            agg_call_oi += c.oi
            agg_call_by_strike[c.strike] = agg_call_by_strike.get(c.strike, 0) + c.oi
        else:
            agg_put_oi += c.oi
            agg_put_by_strike[c.strike] = agg_put_by_strike.get(c.strike, 0) + c.oi

    per_expiry: list[ExpiryChainSummary] = []
    for exp_iso in sorted(by_expiry.keys()):
        exp_items = by_expiry[exp_iso]
        e_call_oi = 0
        e_put_oi = 0
        e_call_map: dict[float, int] = {}
        e_put_map: dict[float, int] = {}
        for c, _ in exp_items:
            if c.right == "call":
                e_call_oi += c.oi
                e_call_map[c.strike] = e_call_map.get(c.strike, 0) + c.oi
            else:
                e_put_oi += c.oi
                e_put_map[c.strike] = e_put_map.get(c.strike, 0) + c.oi
        e_pcr = round(e_put_oi / e_call_oi, 4) if e_call_oi > 0 else None
        e_gex = _net_gex_bn_at_spot(spot, exp_items, r, prefer_supplied=True)
        per_expiry.append(
            ExpiryChainSummary(
                expiry=exp_iso,
                call_oi=e_call_oi,
                put_oi=e_put_oi,
                oi_pcr=e_pcr,
                net_gex_bn=round(e_gex, 4),
                call_wall=_wall_strike(e_call_map),
                put_wall=_wall_strike(e_put_map),
                max_pain=_max_pain_strike(e_call_map, e_put_map),
            )
        )

    total_net_gex = _net_gex_bn_at_spot(spot, prepared_all, r, prefer_supplied=True)
    agg_pcr = round(agg_put_oi / agg_call_oi, 4) if agg_call_oi > 0 else None
    gamma_flip = _find_gamma_flip(spot, prepared_all, r)

    return ChainAnalytics(
        spot=round(spot, 4),
        as_of=as_of_date.isoformat(),
        total_net_gex_bn=round(total_net_gex, 4),
        gamma_flip=gamma_flip,
        call_wall=_wall_strike(agg_call_by_strike),
        put_wall=_wall_strike(agg_put_by_strike),
        max_pain=_max_pain_strike(agg_call_by_strike, agg_put_by_strike),
        oi_pcr=agg_pcr,
        basis=DEALER_GEX_BASIS,
        per_expiry=tuple(per_expiry),
    )


def _third_friday(year: int, month: int) -> date:
    first_day = date(year, month, 1)
    offset = (4 - first_day.weekday()) % 7
    return date(year, month, 1 + offset + 14)


def next_monthly_opex_date(ref_date: date) -> date:
    """Return the monthly OPEX (3rd Friday) on or after `ref_date`."""
    current = _third_friday(ref_date.year, ref_date.month)
    if ref_date <= current:
        return current
    elif ref_date.month == 12:
        return _third_friday(ref_date.year + 1, 1)
    else:
        return _third_friday(ref_date.year, ref_date.month + 1)


def previous_monthly_opex_date(ref_date: date) -> date:
    """Return the most recent monthly OPEX (3rd Friday) strictly before `ref_date`."""
    current = _third_friday(ref_date.year, ref_date.month)
    if ref_date > current:
        return current
    elif ref_date.month == 1:
        return _third_friday(ref_date.year - 1, 12)
    else:
        return _third_friday(ref_date.year, ref_date.month - 1)


def build_opex_context(
    as_of: date,
    gex_value_bn: float | None,
    gex_regime: volatility.GexRegime,
) -> OpexContext:
    """Build monthly OPEX cycle position and factual Chinese Gamma-regime explanation."""
    next_opex = next_monthly_opex_date(as_of)
    prev_opex = previous_monthly_opex_date(as_of)
    days_to = (next_opex - as_of).days
    days_since = (as_of - prev_opex).days

    if days_to == 0:
        window: OpexWindow = "opex_day"
        window_note = "今日为月度期权到期日（OPEX），大量临近到期合约正在集中衰减或移仓"
    elif days_to <= 5:
        window = "opex_week"
        window_note = f"处于月度 OPEX 到期周（距 {next_opex.isoformat()} 剩 {days_to} 个自然日）"
    elif days_since <= 5:
        window = "post_opex"
        window_note = (
            f"处于月度 OPEX 结算后窗口（距上期 {prev_opex.isoformat()} 已过 {days_since} 天），"
            "旧合约 Gamma 约束释放后波动结构通常经历再定价"
        )
    else:
        window = "mid_cycle"
        window_note = f"处于月度期权周期中段（距下期 {next_opex.isoformat()} 剩 {days_to} 天）"

    if gex_value_bn is not None and math.isfinite(gex_value_bn):
        gex_txt = f"当前标普代理净 GEX 为 {gex_value_bn:+.2f}B（每 1% 波动）"
    else:
        gex_txt = "当前缺少标普代理净 GEX 数值"

    if gex_regime == "positive_dampening":
        regime_note = (
            f"{window_note}；{gex_txt}，处于正 Gamma 阻尼环境——"
            "做市商对冲倾向反向吸收日内涨跌，到期结算后若正 Gamma 大幅衰减，区间约束可能减弱。"
        )
    elif gex_regime == "negative_amplifying":
        regime_note = (
            f"{window_note}；{gex_txt}，处于负 Gamma 放大环境——"
            "做市商顺势对冲容易放大日内波幅，临近或跨越到期切换时波动弹性往往较高。"
        )
    elif gex_regime == "neutral":
        regime_note = (
            f"{window_note}；{gex_txt}，处于中性过渡带——"
            "正负 Gamma 切换敏感度较高，到期移仓可能改变次日对冲方向。"
        )
    else:
        regime_note = (
            f"{window_note}；{gex_txt}，暂无法判定正负 Gamma 阻尼/放大状态。"
        )

    return OpexContext(
        as_of=as_of.isoformat(),
        next_monthly_opex=next_opex.isoformat(),
        days_to_opex=days_to,
        prev_monthly_opex=prev_opex.isoformat(),
        days_since_prev_opex=days_since,
        opex_window=window,
        gex_regime=gex_regime,
        regime_explainer_zh=regime_note,
    )


def build_volume_pcr_row(
    symbol: str,
    label: str,
    *,
    call_series: Series,
    put_series: Series,
    pcr_series: Series,
    as_of: str | None = None,
) -> VolumePcrSummary:
    """Summarize latest exact-date options volume PCR and trailing 1Y percentile (>=20 obs)."""
    calls = volatility.truncate(call_series, as_of)
    puts = volatility.truncate(put_series, as_of)
    pcrs = volatility.truncate(pcr_series, as_of)

    call_map = {d: v for d, v in calls if math.isfinite(v) and v >= 0.0}
    put_map = {d: v for d, v in puts if math.isfinite(v) and v >= 0.0}
    pcr_map = {d: v for d, v in pcrs if math.isfinite(v) and v >= 0.0}

    candidate_days: list[str] = []
    if pcr_map:
        candidate_days.append(max(pcr_map.keys()))
    else:
        pass
    if call_map:
        candidate_days.append(max(call_map.keys()))
    else:
        pass
    if put_map:
        candidate_days.append(max(put_map.keys()))
    else:
        pass

    if not candidate_days:
        return VolumePcrSummary(
            symbol=symbol,
            label=label,
            as_of=None,
            call_volume=None,
            put_volume=None,
            volume_pcr=None,
            volume_pcr_1y_pct=None,
        )
    else:
        pass

    latest_day = max(candidate_days)
    raw_call = call_map.get(latest_day)
    raw_put = put_map.get(latest_day)
    call_vol = int(round(raw_call)) if raw_call is not None else None
    put_vol = int(round(raw_put)) if raw_put is not None else None

    if latest_day in pcr_map:
        latest_pcr: float | None = round(pcr_map[latest_day], 4)
    elif call_vol is not None and put_vol is not None and call_vol > 0:
        latest_pcr = round(put_vol / call_vol, 4)
    else:
        latest_pcr = None

    filtered_pcr = [(d, v) for d, v in pcrs if math.isfinite(v) and v >= 0.0]
    pct_1y = volatility.percentile_rank(
        filtered_pcr,
        volatility.WINDOW_1Y,
        MIN_VOLUME_PCR_1Y_OBS,
        as_of=latest_day,
    )
    return VolumePcrSummary(
        symbol=symbol,
        label=label,
        as_of=latest_day,
        call_volume=call_vol,
        put_volume=put_vol,
        volume_pcr=latest_pcr,
        volume_pcr_1y_pct=pct_1y,
    )
