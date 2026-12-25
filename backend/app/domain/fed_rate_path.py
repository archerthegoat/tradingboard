"""Pure domain calculations for the Fed policy rate path and ZQ futures curve.

Zero I/O, zero future leakage (`as_of` filters all curve and futures observations), and
missing observations remain `None` (never zero-filled or forward-filled).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

FUTURES_PREFIX = "FF_FUT_"
STEP_BP = 25.0
HOLD_BAND_BP = 12.5
CANONICAL_STEP_BPS: tuple[int, ...] = (-50, -25, 0, 25, 50)
ZQ_HORIZONS: tuple[tuple[str, str, int], ...] = (
    ("1m", "1个月 / 下次", 1),
    ("3m", "3个月", 3),
    ("6m", "6个月", 6),
    ("12m", "12个月", 12),
)
PRICING_NOTE_ZQ = "基于联邦基金期货 (ZQ) 隐含利率按相邻 25bp 档位线性拆解。"
PRICING_NOTE_UST = (
    "ZQ 期货曲线暂缺，当前基于美债短端收益率曲线 (3M/6M/1Y) 估算隐含概率；仅作方向参考。"
)
PRICING_NOTE_UNAVAILABLE = "缺乏可用的远期期货与短端收益率数据，无法计算加息/降息概率分布。"


@dataclass(frozen=True)
class RateCurveNode:
    key: str
    label: str
    rate: float | None
    as_of: str | None


@dataclass(frozen=True)
class FedFuturesNode:
    contract_month: str
    series_key: str
    implied_rate: float
    obs_date: str
    delta_vs_current_bp: float | None
    implied_cuts_25bp: float | None


@dataclass(frozen=True)
class RateStepProbability:
    delta_bp: int
    label_zh: str
    target_lower: float
    target_upper: float
    midpoint: float
    probability_pct: float


@dataclass(frozen=True)
class FedHorizonDistribution:
    horizon_key: str
    label_zh: str
    target_date: str | None
    implied_rate: float
    delta_vs_current_bp: float
    modal_step_bp: int
    buckets: tuple[RateStepProbability, ...]


@dataclass(frozen=True)
class FedRatePathSummary:
    as_of: str | None
    target_lower: float | None
    target_upper: float | None
    target_mid: float | None
    effr: float | None
    sofr: float | None
    iorb: float | None
    baseline_rate: float | None
    baseline_source: str | None
    terminal_6m_rate: float | None
    terminal_12m_rate: float | None
    priced_cuts_12m_bp: float | None
    priced_cuts_12m_steps: float | None
    front_curve_inversion_bp: float | None
    stance_label_zh: str
    curve_nodes: tuple[RateCurveNode, ...]
    futures_strip: tuple[FedFuturesNode, ...]
    pricing_source: str = "unavailable"
    pricing_source_note_zh: str = ""
    horizon_distributions: tuple[FedHorizonDistribution, ...] = ()


def _norm_zero(val: float) -> float:
    if val == 0.0:
        return 0.0
    else:
        return val


def _finite(val: float | None) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    else:
        pass
    num = float(val)
    if math.isfinite(num):
        return _norm_zero(num)
    else:
        return None


def _parse_iso_day(raw: str | None) -> date | None:
    if raw is None:
        return None
    else:
        pass
    text = raw.strip()[:10]
    if len(text) != 10:
        return None
    else:
        pass
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _clean_point(
    point: tuple[str, float] | None,
    as_of_iso: str | None,
) -> tuple[str | None, float | None]:
    if point is None:
        return None, None
    else:
        pass
    obs_raw, val_raw = point
    obs_date = _parse_iso_day(obs_raw)
    val = _finite(val_raw)
    if obs_date is None or val is None:
        return None, None
    else:
        pass
    obs_iso = obs_date.isoformat()
    if as_of_iso is not None and obs_iso > as_of_iso:
        return None, None
    else:
        pass
    return obs_iso, val


def _parse_contract_key(series_key: str) -> tuple[int, str] | None:
    if not series_key.startswith(FUTURES_PREFIX):
        return None
    else:
        pass
    suffix = series_key[len(FUTURES_PREFIX) :]
    if len(suffix) != 6 or not suffix.isascii() or not suffix.isdigit():
        return None
    else:
        pass
    year = int(suffix[:4])
    month = int(suffix[4:])
    if month < 1 or month > 12:
        return None
    else:
        pass
    return year * 12 + (month - 1), f"{year:04d}-{month:02d}"


def _latest_observation(
    rows: list[tuple[str, float]],
    as_of_iso: str | None,
) -> tuple[str, float] | None:
    best_day: str | None = None
    best_val: float | None = None
    for raw_day, raw_val in rows:
        obs_date = _parse_iso_day(raw_day)
        val = _finite(raw_val)
        if obs_date is None or val is None:
            continue
        else:
            pass
        obs_iso = obs_date.isoformat()
        if as_of_iso is not None and obs_iso > as_of_iso:
            continue
        else:
            pass
        if best_day is None or obs_iso >= best_day:
            best_day = obs_iso
            best_val = val
        else:
            pass
    if best_day is None or best_val is None:
        return None
    else:
        return best_day, best_val


def _pick_terminal_node(
    by_month_idx: dict[int, FedFuturesNode],
    target_idx: int,
) -> FedFuturesNode | None:
    if target_idx in by_month_idx:
        return by_month_idx[target_idx]
    else:
        pass
    candidates = [idx for idx in by_month_idx if abs(idx - target_idx) <= 1]
    if not candidates:
        return None
    else:
        pass
    chosen = min(candidates, key=lambda idx: (abs(idx - target_idx), idx - target_idx))
    return by_month_idx[chosen]


def _pick_terminal_rate(
    by_month_idx: dict[int, FedFuturesNode],
    target_idx: int,
) -> float | None:
    node = _pick_terminal_node(by_month_idx, target_idx)
    if node is None:
        return None
    else:
        return node.implied_rate


def _bucket_label_zh(delta_bp: int) -> str:
    if delta_bp == 0:
        return "维持 0bp"
    elif delta_bp < 0:
        return f"降息 {delta_bp}bp"
    else:
        return f"加息 +{delta_bp}bp"


def _build_step_buckets(
    current_mid: float,
    implied_rate: float,
) -> tuple[tuple[RateStepProbability, ...], int]:
    """Interpolate implied rate across adjacent 25bp steps with exact 100.0% sum."""
    delta_steps = (implied_rate - current_mid) / (STEP_BP / 100.0)
    lo = math.floor(delta_steps)
    frac = delta_steps - lo
    p_hi = _norm_zero(round(100.0 * frac, 1))
    p_lo = _norm_zero(round(100.0 - p_hi, 1))

    step_probs: dict[int, float] = {}
    lo_bp = lo * int(STEP_BP)
    hi_bp = (lo + 1) * int(STEP_BP)
    if p_lo > 0.0:
        step_probs[lo_bp] = p_lo
    else:
        pass
    if p_hi > 0.0:
        step_probs[hi_bp] = p_hi
    else:
        pass

    display_steps = sorted(set(CANONICAL_STEP_BPS) | set(step_probs))
    buckets = tuple(
        RateStepProbability(
            delta_bp=delta_bp,
            label_zh=_bucket_label_zh(delta_bp),
            target_lower=_norm_zero(round(current_mid + delta_bp / 100.0 - 0.125, 4)),
            target_upper=_norm_zero(round(current_mid + delta_bp / 100.0 + 0.125, 4)),
            midpoint=_norm_zero(round(current_mid + delta_bp / 100.0, 4)),
            probability_pct=step_probs.get(delta_bp, 0.0),
        )
        for delta_bp in display_steps
    )
    modal_bucket = min(
        buckets,
        key=lambda b: (-b.probability_pct, abs(b.delta_bp), b.delta_bp),
    )
    return buckets, modal_bucket.delta_bp


def _make_horizon_distribution(
    *,
    horizon_key: str,
    label_zh: str,
    target_date: str | None,
    anchor_rate: float,
    implied_rate: float,
) -> FedHorizonDistribution:
    clean_implied = _norm_zero(round(implied_rate, 4))
    buckets, modal_step_bp = _build_step_buckets(anchor_rate, clean_implied)
    return FedHorizonDistribution(
        horizon_key=horizon_key,
        label_zh=label_zh,
        target_date=target_date,
        implied_rate=clean_implied,
        delta_vs_current_bp=_norm_zero(round((clean_implied - anchor_rate) * 100.0, 1)),
        modal_step_bp=modal_step_bp,
        buckets=buckets,
    )


def _stance_label(
    priced_cuts_12m_bp: float | None,
    priced_cuts_12m_steps: float | None,
    *,
    pricing_source: str = "zq_futures",
) -> str:
    if priced_cuts_12m_bp is None or priced_cuts_12m_steps is None:
        return "远期利率定价数据不足"
    elif priced_cuts_12m_bp >= HOLD_BAND_BP:
        base = (
            f"市场定价偏宽松（未来12M隐含降息 "
            f"{priced_cuts_12m_bp:.0f}bp / {priced_cuts_12m_steps:.2f} 次）"
        )
    elif priced_cuts_12m_bp <= -HOLD_BAND_BP:
        base = (
            f"市场定价偏紧缩（未来12M隐含加息 "
            f"{abs(priced_cuts_12m_bp):.0f}bp / {abs(priced_cuts_12m_steps):.2f} 次）"
        )
    else:
        delta_bp = _norm_zero(-priced_cuts_12m_bp)
        base = f"市场定价基本持平（未来12M隐含变动 {delta_bp:+.0f}bp）"
    if pricing_source == "ust_curve_fallback":
        return f"{base} · 美债短端估算"
    else:
        return base


def build_fed_rate_path(
    *,
    as_of: str | None,
    target_lower: float | None,
    target_upper: float | None,
    effr: float | None,
    sofr: float | None,
    iorb: float | None,
    ust_3m: tuple[str, float] | None,
    ust_6m: tuple[str, float] | None,
    ust_1y: tuple[str, float] | None,
    ust_2y: tuple[str, float] | None,
    futures_series: dict[str, list[tuple[str, float]]],
) -> FedRatePathSummary:
    """Summarize the Fed policy rate baseline, front-end curve, and ZQ futures pricing."""
    as_of_date = _parse_iso_day(as_of)
    as_of_iso = as_of_date.isoformat() if as_of_date is not None else None

    clean_lower = _finite(target_lower)
    clean_upper = _finite(target_upper)
    clean_effr = _finite(effr)
    clean_sofr = _finite(sofr)
    clean_iorb = _finite(iorb)

    if clean_lower is not None and clean_upper is not None:
        target_mid: float | None = _norm_zero(round((clean_lower + clean_upper) / 2.0, 4))
    else:
        target_mid = None

    if clean_effr is not None:
        baseline_rate: float | None = clean_effr
        baseline_source: str | None = "EFFR"
    elif target_mid is not None:
        baseline_rate = target_mid
        baseline_source = "TARGET_MID"
    else:
        baseline_rate = None
        baseline_source = None

    parsed_contracts: dict[int, tuple[str, str, str, float]] = {}
    for key, rows in futures_series.items():
        meta = _parse_contract_key(key)
        if meta is None:
            continue
        else:
            pass
        latest = _latest_observation(rows, as_of_iso)
        if latest is None:
            continue
        else:
            pass
        month_idx, contract_month = meta
        obs_iso, rate = latest
        parsed_contracts[month_idx] = (contract_month, key, obs_iso, rate)

    if as_of_date is not None:
        ref_idx: int | None = as_of_date.year * 12 + (as_of_date.month - 1)
    elif parsed_contracts:
        ref_idx = min(parsed_contracts)
    else:
        ref_idx = None

    strip_nodes: list[FedFuturesNode] = []
    by_month_idx: dict[int, FedFuturesNode] = {}
    if ref_idx is not None:
        for month_idx in sorted(parsed_contracts):
            if month_idx < ref_idx:
                continue
            else:
                pass
            contract_month, series_key, obs_iso, rate = parsed_contracts[month_idx]
            if baseline_rate is not None:
                delta_bp: float | None = _norm_zero(round((rate - baseline_rate) * 100.0, 1))
                cuts_25bp: float | None = _norm_zero(round((baseline_rate - rate) / 0.25, 2))
            else:
                delta_bp = None
                cuts_25bp = None
            node = FedFuturesNode(
                contract_month=contract_month,
                series_key=series_key,
                implied_rate=_norm_zero(round(rate, 4)),
                obs_date=obs_iso,
                delta_vs_current_bp=delta_bp,
                implied_cuts_25bp=cuts_25bp,
            )
            strip_nodes.append(node)
            by_month_idx[month_idx] = node
    else:
        pass

    if ref_idx is not None:
        terminal_6m_rate = _pick_terminal_rate(by_month_idx, ref_idx + 6)
        terminal_12m_rate = _pick_terminal_rate(by_month_idx, ref_idx + 12)
    else:
        terminal_6m_rate = None
        terminal_12m_rate = None

    if terminal_12m_rate is not None and baseline_rate is not None:
        priced_cuts_12m_bp: float | None = _norm_zero(
            round((baseline_rate - terminal_12m_rate) * 100.0, 1)
        )
        priced_cuts_12m_steps: float | None = _norm_zero(
            round((baseline_rate - terminal_12m_rate) / (STEP_BP / 100.0), 2)
        )
    else:
        priced_cuts_12m_bp = None
        priced_cuts_12m_steps = None

    ust_3m_dt, ust_3m_val = _clean_point(ust_3m, as_of_iso)
    ust_6m_dt, ust_6m_val = _clean_point(ust_6m, as_of_iso)
    ust_1y_dt, ust_1y_val = _clean_point(ust_1y, as_of_iso)
    ust_2y_dt, ust_2y_val = _clean_point(ust_2y, as_of_iso)

    if ust_2y_val is not None and baseline_rate is not None:
        front_curve_inversion_bp: float | None = _norm_zero(
            round((ust_2y_val - baseline_rate) * 100.0, 1)
        )
    else:
        front_curve_inversion_bp = None

    curve_nodes = (
        RateCurveNode(
            "EFFR",
            "有效联邦基金利率 (EFFR)",
            clean_effr,
            as_of_iso if clean_effr is not None else None,
        ),
        RateCurveNode(
            "SOFR",
            "担保隔夜融资利率 (SOFR)",
            clean_sofr,
            as_of_iso if clean_sofr is not None else None,
        ),
        RateCurveNode(
            "IORB",
            "准备金余额利率 (IORB)",
            clean_iorb,
            as_of_iso if clean_iorb is not None else None,
        ),
        RateCurveNode("UST_3M", "3个月美债收益率", ust_3m_val, ust_3m_dt),
        RateCurveNode("UST_6M", "6个月美债收益率", ust_6m_val, ust_6m_dt),
        RateCurveNode("UST_1Y", "1年期美债收益率", ust_1y_val, ust_1y_dt),
        RateCurveNode("UST_2Y", "2年期美债收益率", ust_2y_val, ust_2y_dt),
    )

    anchor_rate = target_mid if target_mid is not None else baseline_rate
    zq_distributions: list[FedHorizonDistribution] = []
    if strip_nodes and anchor_rate is not None and ref_idx is not None:
        for horizon_key, label_zh, offset_months in ZQ_HORIZONS:
            node = _pick_terminal_node(by_month_idx, ref_idx + offset_months)
            if node is None:
                continue
            else:
                pass
            zq_distributions.append(
                _make_horizon_distribution(
                    horizon_key=horizon_key,
                    label_zh=label_zh,
                    target_date=node.contract_month,
                    anchor_rate=anchor_rate,
                    implied_rate=node.implied_rate,
                )
            )
    else:
        pass

    if zq_distributions:
        pricing_source = "zq_futures"
        pricing_source_note_zh = PRICING_NOTE_ZQ
        horizon_distributions: tuple[FedHorizonDistribution, ...] = tuple(zq_distributions)
    elif anchor_rate is not None and (
        ust_3m_val is not None or ust_6m_val is not None or ust_1y_val is not None
    ):
        ust_distributions: list[FedHorizonDistribution] = []
        for horizon_key, label_zh, ust_val in (
            ("3m", "3个月", ust_3m_val),
            ("6m", "6个月", ust_6m_val),
            ("12m", "12个月", ust_1y_val),
        ):
            if ust_val is None:
                continue
            else:
                pass
            ust_distributions.append(
                _make_horizon_distribution(
                    horizon_key=horizon_key,
                    label_zh=label_zh,
                    target_date=None,
                    anchor_rate=anchor_rate,
                    implied_rate=ust_val,
                )
            )
        pricing_source = "ust_curve_fallback"
        pricing_source_note_zh = PRICING_NOTE_UST
        horizon_distributions = tuple(ust_distributions)
        if ust_1y_val is not None:
            priced_cuts_12m_bp = _norm_zero(round((anchor_rate - ust_1y_val) * 100.0, 1))
            priced_cuts_12m_steps = _norm_zero(
                round((anchor_rate - ust_1y_val) / (STEP_BP / 100.0), 2)
            )
        else:
            pass
    else:
        pricing_source = "unavailable"
        pricing_source_note_zh = PRICING_NOTE_UNAVAILABLE
        horizon_distributions = ()

    return FedRatePathSummary(
        as_of=as_of_iso,
        target_lower=clean_lower,
        target_upper=clean_upper,
        target_mid=target_mid,
        effr=clean_effr,
        sofr=clean_sofr,
        iorb=clean_iorb,
        baseline_rate=baseline_rate,
        baseline_source=baseline_source,
        terminal_6m_rate=terminal_6m_rate,
        terminal_12m_rate=terminal_12m_rate,
        priced_cuts_12m_bp=priced_cuts_12m_bp,
        priced_cuts_12m_steps=priced_cuts_12m_steps,
        front_curve_inversion_bp=front_curve_inversion_bp,
        stance_label_zh=_stance_label(
            priced_cuts_12m_bp,
            priced_cuts_12m_steps,
            pricing_source=pricing_source,
        ),
        curve_nodes=curve_nodes,
        futures_strip=tuple(strip_nodes),
        pricing_source=pricing_source,
        pricing_source_note_zh=pricing_source_note_zh,
        horizon_distributions=horizon_distributions,
    )
