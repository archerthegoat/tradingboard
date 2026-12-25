"""Pure-Python causal macro dimensions & telemetry engines (`macro-dimensions-v1.0`).

Strictly pure domain layer:
- Imports ONLY Python stdlib + `app.domain.dossier` forbidden-word tables.
- Zero I/O, zero SQLite, zero httpx, zero FastAPI/Pydantic, zero numpy/scipy/pandas,
  zero `datetime.now()` / `date.today()`, and `BARE_IF_LIMIT = 0`.
- Strictly point-in-time causal: outputs at date `t` depend ONLY on observations `<= t`.
- Missing / non-finite inputs remain `None` (never forward-filled or zero-imputed).
- Every Chinese label, note, and explainer string is free of all directive & personal-position
  terms in `FORBIDDEN_POSITION_WORDS_ZH` and `FORBIDDEN_TEXT_WORDS_ZH`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from app.domain.dossier import FORBIDDEN_POSITION_WORDS_ZH, FORBIDDEN_TEXT_WORDS_ZH

MACRO_DIMENSIONS_VERSION = "macro-dimensions-v1.0"
MAX_INPUT_LAG_CALENDAR_DAYS = 10

Tone = Literal["pos", "neutral", "warn", "neg"]
CollateralStateCode = Literal[
    "state_1_normal_hedge",
    "state_2_centripetal",
    "state_3_macro_washout",
    "unknown",
]
VolTermState = Literal["contango", "flat", "backwardation", "missing"]
YieldCurveRegime = Literal[
    "inverted",
    "bull_steepener",
    "bear_steepener",
    "bull_flattener",
    "bear_flattener",
    "unknown",
]
RmpVsQeCode = Literal["rmp_tail_insurance", "duration_easing", "neutral", "unknown"]
PostcloseVerdictCode = Literal[
    "institutional_confirmed",
    "mixed_rebound",
    "weak_bounce_unconfirmed",
    "insufficient_data",
]
BreadthStateCode = Literal[
    "structural_narrowing",
    "breadth_thrust",
    "capitulation_washout",
    "short_term_crowded",
    "balanced",
    "unknown",
]
OctantBand = Literal["normal", "alert", "high", "unknown"]
OctantQuadrant = Literal["trend_breadth", "vol_tail", "credit_funding", "rates_carry"]
OctantAxisKey = Literal[
    "trend_spx",
    "breadth_ma50",
    "vix_level",
    "vix_term",
    "hy_oas",
    "sofr_iorb",
    "real10y_chg63d",
    "usdjpy_carry",
]

OCTANT_AXIS_ORDER: tuple[OctantAxisKey, ...] = (
    "trend_spx",
    "breadth_ma50",
    "vix_level",
    "vix_term",
    "hy_oas",
    "sofr_iorb",
    "real10y_chg63d",
    "usdjpy_carry",
)

ALL_FORBIDDEN_WORDS_ZH: tuple[str, ...] = tuple(
    dict.fromkeys((*FORBIDDEN_TEXT_WORDS_ZH, *FORBIDDEN_POSITION_WORDS_ZH))
)


# ---------------------------------------------------------------------------
# Internal Numeric & Compliance Helpers
# ---------------------------------------------------------------------------


def _finite(val: Any) -> float | None:
    """Return finite float or `None`; rejects `bool`, `NaN`, `Inf`, and non-numeric values."""
    if val is None or isinstance(val, bool):
        return None
    elif isinstance(val, (int, float)):
        fval = float(val)
        return fval if math.isfinite(fval) else None
    else:
        return None


def _finite_pos(val: Any) -> float | None:
    """Return finite strictly positive float or `None`."""
    fval = _finite(val)
    if fval is None or fval <= 0.0:
        return None
    else:
        return fval


def _round_or_none(val: float | None, digits: int = 2) -> float | None:
    if val is None:
        return None
    else:
        return round(val, digits)


def _norm_day(raw: str | None) -> str | None:
    if raw is None:
        return None
    else:
        cleaned = str(raw).strip()
        return cleaned[:10] if len(cleaned) >= 10 else None


def _iso_day_to_ordinal(day_str: str) -> int | None:
    """Convert strict `YYYY-MM-DD` to exact proleptic Gregorian day count without `datetime`."""
    if len(day_str) != 10 or day_str[4] != "-" or day_str[7] != "-":
        return None
    else:
        pass
    try:
        year = int(day_str[0:4])
        month = int(day_str[5:7])
        day = int(day_str[8:10])
    except ValueError:
        return None
    if month < 1 or month > 12 or day < 1 or day > 31:
        return None
    else:
        pass
    # Validate exact days in month (including Gregorian leap years).
    is_leap = (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0)
    max_days = (31, 29 if is_leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    if day > max_days[month - 1]:
        return None
    else:
        pass
    # Howard Hinnant's exact `days_from_civil` formula (zero external imports).
    y = year - 1 if month <= 2 else year
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (month + (-3 if month > 2 else 9)) + 2) // 5 + day - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def find_forbidden_words_zh(text: str) -> tuple[str, ...]:
    """Return any matched forbidden directive/position terms in `text` (case-insensitive)."""
    lowered = text.lower()
    hits: list[str] = []
    for word in ALL_FORBIDDEN_WORDS_ZH:
        if word.lower() in lowered:
            hits.append(word)
        else:
            pass
    return tuple(hits)


def _format_compact_flow(val: float) -> str:
    """Format an ETF block-flow proxy reading concisely with explicit sign."""
    abs_v = abs(val)
    if abs_v >= 1_000_000_000.0:
        return f"{val / 1_000_000_000.0:+.2f}B"
    elif abs_v >= 1_000_000.0:
        return f"{val / 1_000_000.0:+.2f}M"
    elif abs_v >= 1_000.0:
        return f"{val / 1_000.0:+.1f}K"
    else:
        return f"{val:+.2f}"


def _truncate_clean_series(
    series: Sequence[tuple[str, float | None]] | None,
    as_of: str | None,
    *,
    positive_only: bool = False,
) -> list[tuple[str, float]]:
    """Filter a `(date, value)` sequence strictly causally (`<= as_of`), dropping invalid points."""
    if not series:
        return []
    else:
        pass
    cutoff = _norm_day(as_of)
    by_day: dict[str, float] = {}
    for raw_day, raw_val in series:
        day = _norm_day(raw_day)
        if day is None:
            continue
        else:
            pass
        if cutoff is not None and day > cutoff:
            continue
        else:
            pass
        val = _finite_pos(raw_val) if positive_only else _finite(raw_val)
        if val is None:
            continue
        else:
            by_day[day] = val
    return sorted(by_day.items(), key=lambda item: item[0])


def _pct_change_n(series: Sequence[tuple[str, float]], n: int) -> float | None:
    if n <= 0 or len(series) <= n:
        return None
    else:
        pass
    prev = series[-1 - n][1]
    curr = series[-1][1]
    if prev <= 0.0:
        return None
    else:
        return (curr / prev - 1.0) * 100.0


def _bp_change_n(series: Sequence[tuple[str, float]], n: int) -> float | None:
    """Compute n-session yield change in basis points from a percentage-point yield series."""
    if n <= 0 or len(series) <= n:
        return None
    else:
        pass
    return (series[-1][1] - series[-1 - n][1]) * 100.0


def compute_rolling_corr_causal(
    series_a: Sequence[tuple[str, float | None]] | None,
    series_b: Sequence[tuple[str, float | None]] | None,
    *,
    window: int = 63,
    as_of: str | None = None,
) -> float | None:
    """Compute strictly causal trailing Pearson correlation of daily returns over `window` days."""
    if window < 2:
        raise ValueError("window must be >= 2")
    else:
        pass
    a_clean = _truncate_clean_series(series_a, as_of, positive_only=True)
    b_clean = _truncate_clean_series(series_b, as_of, positive_only=True)
    if len(a_clean) < window + 1 or len(b_clean) < window + 1:
        return None
    else:
        pass
    b_map = dict(b_clean)
    aligned = [(d, va, b_map[d]) for d, va in a_clean if d in b_map]
    if len(aligned) < window + 1:
        return None
    else:
        pass
    tail = aligned[-(window + 1) :]
    ra: list[float] = []
    rb: list[float] = []
    for idx in range(1, len(tail)):
        pa, pb = tail[idx - 1][1], tail[idx - 1][2]
        ca, cb = tail[idx][1], tail[idx][2]
        if pa <= 0.0 or pb <= 0.0:
            return None
        else:
            ra.append(ca / pa - 1.0)
            rb.append(cb / pb - 1.0)
    mean_a = sum(ra) / len(ra)
    mean_b = sum(rb) / len(rb)
    var_a = sum((x - mean_a) ** 2 for x in ra)
    var_b = sum((y - mean_b) ** 2 for y in rb)
    denom = math.sqrt(var_a * var_b)
    if denom <= 1e-15:
        return None
    else:
        cov = sum((x - mean_a) * (y - mean_b) for x, y in zip(ra, rb, strict=True))
        corr = max(-1.0, min(1.0, cov / denom))
        return round(corr, 4)


# ---------------------------------------------------------------------------
# 1. Collateral 3-State Machine (`classify_collateral_state`)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CollateralStateResult:
    """Deterministic 3-state dollar-collateral & cross-asset hedging classification."""

    as_of: str | None
    state_code: CollateralStateCode
    label_zh: str
    summary_zh: str
    tone: Tone
    cashification_signals: tuple[str, ...]
    cashification_signal_codes: tuple[str, ...]
    gold_silver_decoupling: float | None
    dxy_5d_pct: float | None
    us10y_5d_bp: float | None
    spy_5d_pct: float | None
    gld_5d_pct: float | None
    corr_gld_spy_63d: float | None
    corr_tlt_spy_63d: float | None
    us30y_5d_bp: float | None = None
    slv_5d_pct: float | None = None
    wti_5d_pct: float | None = None
    vix_level: float | None = None
    hy_oas_pct: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of,
            "state_code": self.state_code,
            "label_zh": self.label_zh,
            "summary_zh": self.summary_zh,
            "tone": self.tone,
            "cashification_signals": list(self.cashification_signals),
            "cashification_signal_codes": list(self.cashification_signal_codes),
            "gold_silver_decoupling": self.gold_silver_decoupling,
            "dxy_5d_pct": self.dxy_5d_pct,
            "us10y_5d_bp": self.us10y_5d_bp,
            "spy_5d_pct": self.spy_5d_pct,
            "gld_5d_pct": self.gld_5d_pct,
            "corr_gld_spy_63d": self.corr_gld_spy_63d,
            "corr_tlt_spy_63d": self.corr_tlt_spy_63d,
            "us30y_5d_bp": self.us30y_5d_bp,
            "slv_5d_pct": self.slv_5d_pct,
            "wti_5d_pct": self.wti_5d_pct,
            "vix_level": self.vix_level,
            "hy_oas_pct": self.hy_oas_pct,
        }


def classify_collateral_state(
    dxy_5d_pct: float | None = None,
    us10y_5d_bp: float | None = None,
    spy_5d_pct: float | None = None,
    gld_5d_pct: float | None = None,
    corr_gld_spy_63d: float | None = None,
    corr_tlt_spy_63d: float | None = None,
    *,
    us30y_5d_bp: float | None = None,
    slv_5d_pct: float | None = None,
    wti_5d_pct: float | None = None,
    vix_level: float | None = None,
    hy_oas_pct: float | None = None,
    as_of: str | None = None,
) -> CollateralStateResult:
    """Classify the 3-state collateral regime strictly from causal latest deltas & correlations."""
    dxy = _finite(dxy_5d_pct)
    us10y = _finite(us10y_5d_bp)
    spy = _finite(spy_5d_pct)
    gld = _finite(gld_5d_pct)
    corr_gld = _finite(corr_gld_spy_63d)
    corr_tlt = _finite(corr_tlt_spy_63d)
    us30y = _finite(us30y_5d_bp)
    slv = _finite(slv_5d_pct)
    wti = _finite(wti_5d_pct)
    vix = _finite(vix_level)
    hy_oas = _finite(hy_oas_pct)
    day = _norm_day(as_of)

    decoupling = round(gld - slv, 2) if (gld is not None and slv is not None) else None

    # Objective cashification micro-signals (each requires its own non-null inputs).
    signals: list[str] = []
    signal_codes: list[str] = []

    if (
        spy is not None
        and spy < 0.0
        and us30y is not None
        and (us30y >= 10.0 or (us10y is not None and us30y > 0.0 and (us30y - us10y) >= 3.0))
    ):
        signal_codes.append("us30y_reversal")
        signals.append(f"30Y 长债避险失速回吐（5D 收益率 {us30y:+.1f}bp，股跌长债亦承压）")
    else:
        pass

    if (
        spy is not None
        and spy <= -1.0
        and ((gld is not None and gld <= -1.5) or (slv is not None and slv <= -3.0))
    ):
        metal_parts: list[str] = []
        if gld is not None:
            metal_parts.append(f"GLD {gld:+.1f}%")
        else:
            pass
        if slv is not None:
            metal_parts.append(f"SLV {slv:+.1f}%")
        else:
            pass
        signal_codes.append("metals_equity_liquidation")
        signals.append(
            f"金银随权益同步急跌（SPY {spy:+.1f}%，{' / '.join(metal_parts)}），显现流动性变现特征"
        )
    else:
        pass

    if spy is not None and spy <= -1.0 and wti is not None and wti <= 0.5:
        signal_codes.append("wti_apathy")
        signals.append(f"原油反应冷淡（WTI 5D {wti:+.1f}%），未见供给飙升而偏需求失速/现金化特征")
    else:
        pass

    # State 3: Deep macro washout with Treasury bond hedge restored.
    washout_hit = (
        vix is not None
        and hy_oas is not None
        and corr_tlt is not None
        and vix >= 30.0
        and hy_oas >= 5.0
        and corr_tlt < -0.1
    )

    # State 2: Centripetal dollar-collateral squeeze (Path A: 4-asset simultaneous; Path B: corr).
    centripetal_4asset = (
        dxy is not None
        and us10y is not None
        and spy is not None
        and gld is not None
        and dxy > 0.0
        and us10y > 0.0
        and spy < 0.0
        and gld < 0.0
    )
    centripetal_corr = (
        spy is not None
        and us10y is not None
        and corr_gld is not None
        and corr_tlt is not None
        and spy < 0.0
        and corr_gld > 0.15
        and corr_tlt > 0.15
        and us10y > 10.0
    )

    has_core_4asset = dxy is not None and us10y is not None and spy is not None and gld is not None
    has_core_corr = (
        spy is not None and us10y is not None and corr_gld is not None and corr_tlt is not None
    )

    if centripetal_4asset or centripetal_corr:
        state_code: CollateralStateCode = "state_2_centripetal"
        label_zh = "状态二 · 跨资产同步抛售（美元现金化）"
        tone: Tone = "neg"
        if (
            centripetal_4asset
            and centripetal_corr
            and dxy is not None
            and us10y is not None
            and spy is not None
            and gld is not None
            and corr_gld is not None
            and corr_tlt is not None
        ):
            summary_zh = (
                f"美元走强（{dxy:+.1f}%）与 10Y 利率上行（{us10y:+.1f}bp）叠加股金同跌"
                f"（SPY {spy:+.1f}% / GLD {gld:+.1f}%），且股债金 63D 相关性同步转正"
                f"（GLD {corr_gld:+.2f} / TLT {corr_tlt:+.2f}），传统分散对冲阶段失效。"
            )
        elif (
            centripetal_4asset
            and dxy is not None
            and us10y is not None
            and spy is not None
            and gld is not None
        ):
            summary_zh = (
                f"DXY（{dxy:+.1f}%）与 US10Y（{us10y:+.1f}bp）同升，叠加 SPY（{spy:+.1f}%）"
                f"与 GLD（{gld:+.1f}%）同跌，跨资产呈现跨资产同步抛售（美元现金化）特征。"
            )
        elif (
            spy is not None and us10y is not None and corr_gld is not None and corr_tlt is not None
        ):
            summary_zh = (
                f"权益回落（SPY {spy:+.1f}%）伴随 10Y 利率走高（{us10y:+.1f}bp），"
                f"且 63D 股金（{corr_gld:+.2f}）与股债（{corr_tlt:+.2f}）相关性均高于 +0.15，"
                "传统避险缓冲阶段失灵。"
            )
        else:
            summary_zh = "跨资产显现跨资产同步抛售（美元现金化）特征，传统分散对冲阶段失灵。"
    elif washout_hit and vix is not None and hy_oas is not None and corr_tlt is not None:
        state_code = "state_3_macro_washout"
        label_zh = "状态三 · 宏观出清（债对冲恢复）"
        tone = "warn"
        summary_zh = (
            f"VIX {vix:.1f} 且 HY OAS {hy_oas:.2f}% 处于深幅出清区间，"
            f"同时 TLT/SPY 63D 相关性恢复负值（{corr_tlt:+.2f}），美债避险缓冲重新生效。"
        )
    elif has_core_4asset or has_core_corr:
        state_code = "state_1_normal_hedge"
        label_zh = "状态一 · 常规对冲"
        tone = "pos" if spy is not None and spy >= 0.0 and not signals else "neutral"
        if spy is not None and spy < 0.0:
            summary_zh = (
                f"权益阶段回撤（SPY 5D {spy:+.1f}%），但未触发股债金同向现金化条件，"
                "跨资产对冲机制总体维持常态。"
            )
        else:
            summary_zh = "股债金与美元变动处于常态结构，未见抵押品向心收缩或跨资产现金化共振。"
    else:
        state_code = "unknown"
        label_zh = "抵押品状态暂缺"
        tone = "neutral"
        summary_zh = "核心跨资产 5D 变动或 63D 相关性读数不完整，暂无法判定抵押品状态机。"

    return CollateralStateResult(
        as_of=day,
        state_code=state_code,
        label_zh=label_zh,
        summary_zh=summary_zh,
        tone=tone,
        cashification_signals=tuple(signals),
        cashification_signal_codes=tuple(signal_codes),
        gold_silver_decoupling=decoupling,
        dxy_5d_pct=_round_or_none(dxy, 2),
        us10y_5d_bp=_round_or_none(us10y, 1),
        spy_5d_pct=_round_or_none(spy, 2),
        gld_5d_pct=_round_or_none(gld, 2),
        corr_gld_spy_63d=_round_or_none(corr_gld, 4),
        corr_tlt_spy_63d=_round_or_none(corr_tlt, 4),
        us30y_5d_bp=_round_or_none(us30y, 1),
        slv_5d_pct=_round_or_none(slv, 2),
        wti_5d_pct=_round_or_none(wti, 2),
        vix_level=_round_or_none(vix, 2),
        hy_oas_pct=_round_or_none(hy_oas, 2),
    )


def classify_collateral_state_from_series(
    *,
    dxy: Sequence[tuple[str, float | None]] | None = None,
    us10y: Sequence[tuple[str, float | None]] | None = None,
    spy: Sequence[tuple[str, float | None]] | None = None,
    gld: Sequence[tuple[str, float | None]] | None = None,
    tlt: Sequence[tuple[str, float | None]] | None = None,
    us30y: Sequence[tuple[str, float | None]] | None = None,
    slv: Sequence[tuple[str, float | None]] | None = None,
    wti: Sequence[tuple[str, float | None]] | None = None,
    vix: Sequence[tuple[str, float | None]] | None = None,
    hy_oas: Sequence[tuple[str, float | None]] | None = None,
    as_of: str | None = None,
) -> CollateralStateResult:
    """Causal series wrapper computing 5D deltas & 63D return correlations strictly `<= as_of`."""
    dxy_s = _truncate_clean_series(dxy, as_of, positive_only=True)
    us10y_s = _truncate_clean_series(us10y, as_of, positive_only=False)
    spy_s = _truncate_clean_series(spy, as_of, positive_only=True)
    gld_s = _truncate_clean_series(gld, as_of, positive_only=True)
    tlt_s = _truncate_clean_series(tlt, as_of, positive_only=True)
    us30y_s = _truncate_clean_series(us30y, as_of, positive_only=False)
    slv_s = _truncate_clean_series(slv, as_of, positive_only=True)
    wti_s = _truncate_clean_series(wti, as_of, positive_only=True)
    vix_s = _truncate_clean_series(vix, as_of, positive_only=True)
    hy_s = _truncate_clean_series(hy_oas, as_of, positive_only=False)

    latest_days = [
        s[-1][0]
        for s in (dxy_s, us10y_s, spy_s, gld_s, tlt_s, us30y_s, slv_s, wti_s, vix_s, hy_s)
        if s
    ]
    explicit_as_of = _norm_day(as_of)
    if explicit_as_of is not None:
        resolved_as_of: str | None = explicit_as_of
    elif spy_s:
        resolved_as_of = spy_s[-1][0]
    elif latest_days:
        resolved_as_of = max(latest_days)
    else:
        resolved_as_of = None

    ref_ord: int | None = (
        _iso_day_to_ordinal(resolved_as_of) if resolved_as_of is not None else None
    )

    core_series: tuple[tuple[str, list[tuple[str, float]]], ...] = (
        ("DXY", dxy_s),
        ("US10Y", us10y_s),
        ("SPY", spy_s),
        ("GLD", gld_s),
        ("TLT", tlt_s),
    )
    stale_reasons: list[str] = []
    if ref_ord is None:
        stale_reasons.append("缺少参考日期")
    else:
        for label, seq in core_series:
            if not seq:
                stale_reasons.append(f"{label} 缺失")
            else:
                last_ord = _iso_day_to_ordinal(seq[-1][0])
                if last_ord is None:
                    stale_reasons.append(f"{label} 日期无效")
                else:
                    lag_days = ref_ord - last_ord
                    if lag_days > MAX_INPUT_LAG_CALENDAR_DAYS:
                        stale_reasons.append(f"{label} 滞后 {lag_days} 日")
                    else:
                        pass

    if stale_reasons:
        return CollateralStateResult(
            as_of=resolved_as_of,
            state_code="unknown",
            label_zh="抵押品状态暂缺（输入滞后）",
            summary_zh=(
                f"核心跨资产序列未满足新鲜度门禁（≤{MAX_INPUT_LAG_CALENDAR_DAYS} 自然日）："
                f"{'、'.join(stale_reasons)}，按 fail-closed 返回未知状态。"
            ),
            tone="neutral",
            cashification_signals=(),
            cashification_signal_codes=(),
            gold_silver_decoupling=None,
            dxy_5d_pct=_round_or_none(_pct_change_n(dxy_s, 5), 2),
            us10y_5d_bp=_round_or_none(_bp_change_n(us10y_s, 5), 1),
            spy_5d_pct=_round_or_none(_pct_change_n(spy_s, 5), 2),
            gld_5d_pct=_round_or_none(_pct_change_n(gld_s, 5), 2),
            corr_gld_spy_63d=None,
            corr_tlt_spy_63d=None,
            us30y_5d_bp=_round_or_none(_bp_change_n(us30y_s, 5), 1),
            slv_5d_pct=_round_or_none(_pct_change_n(slv_s, 5), 2),
            wti_5d_pct=_round_or_none(_pct_change_n(wti_s, 5), 2),
            vix_level=_round_or_none(vix_s[-1][1] if vix_s else None, 2),
            hy_oas_pct=_round_or_none(hy_s[-1][1] if hy_s else None, 2),
        )
    else:
        pass

    return classify_collateral_state(
        dxy_5d_pct=_pct_change_n(dxy_s, 5),
        us10y_5d_bp=_bp_change_n(us10y_s, 5),
        spy_5d_pct=_pct_change_n(spy_s, 5),
        gld_5d_pct=_pct_change_n(gld_s, 5),
        corr_gld_spy_63d=compute_rolling_corr_causal(gld_s, spy_s, window=63, as_of=resolved_as_of),
        corr_tlt_spy_63d=compute_rolling_corr_causal(tlt_s, spy_s, window=63, as_of=resolved_as_of),
        us30y_5d_bp=_bp_change_n(us30y_s, 5),
        slv_5d_pct=_pct_change_n(slv_s, 5),
        wti_5d_pct=_pct_change_n(wti_s, 5),
        vix_level=vix_s[-1][1] if vix_s else None,
        hy_oas_pct=hy_s[-1][1] if hy_s else None,
        as_of=resolved_as_of,
    )


# ---------------------------------------------------------------------------
# 2. Vol Term Structure Hysteresis (`compute_vol_term_hysteresis`)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VolTermHysteresisDay:
    """Single trading-day causal state in the VIX/VIX3M hysteresis walk."""

    date: str
    ratio: float | None
    term_state: VolTermState
    throttle_active: bool
    missing_fail_closed: bool
    contango_streak: int
    streak_label: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "ratio": self.ratio,
            "term_state": self.term_state,
            "throttle_active": self.throttle_active,
            "missing_fail_closed": self.missing_fail_closed,
            "contango_streak": self.contango_streak,
            "streak_label": self.streak_label,
        }


@dataclass(frozen=True, slots=True)
class VolTermHysteresisResult:
    """Latest causal VIX/VIX3M hysteresis snapshot plus optional daily history."""

    as_of: str | None
    ratio: float | None
    term_state: VolTermState
    throttle_active: bool
    missing_fail_closed: bool
    contango_streak: int
    unlock_required: int
    streak_label: str
    tone: Tone
    summary_zh: str
    history: tuple[VolTermHysteresisDay, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of,
            "ratio": self.ratio,
            "term_state": self.term_state,
            "throttle_active": self.throttle_active,
            "missing_fail_closed": self.missing_fail_closed,
            "contango_streak": self.contango_streak,
            "unlock_required": self.unlock_required,
            "streak_label": self.streak_label,
            "tone": self.tone,
            "summary_zh": self.summary_zh,
            "history": [pt.to_dict() for pt in self.history],
        }


def compute_vol_term_hysteresis(
    ratio_series: Sequence[tuple[str, float | None]],
    *,
    contango_threshold: float = 0.95,
    backwardation_threshold: float = 1.0,
    unlock_streak_required: int = 2,
    as_of: str | None = None,
    include_history: bool = True,
) -> VolTermHysteresisResult:
    """Causal walk over `(date, vix_vix3m_ratio)` with asymmetric hysteresis unlock."""
    if unlock_streak_required < 1:
        raise ValueError("unlock_streak_required must be >= 1")
    else:
        pass
    if contango_threshold > backwardation_threshold:
        raise ValueError("contango_threshold must be <= backwardation_threshold")
    else:
        pass

    cutoff = _norm_day(as_of)
    indexed: list[tuple[str, int, float | None]] = []
    for idx, (raw_day, raw_ratio) in enumerate(ratio_series):
        day = _norm_day(raw_day)
        if day is None:
            continue
        else:
            pass
        if cutoff is not None and day > cutoff:
            continue
        else:
            pass
        indexed.append((day, idx, _finite_pos(raw_ratio)))

    indexed.sort(key=lambda item: (item[0], item[1]))
    # Deduplicate identical dates by retaining the latest observation for that date.
    ordered: list[tuple[str, float | None]] = []
    for day, _, ratio_val in indexed:
        if ordered and ordered[-1][0] == day:
            ordered[-1] = (day, ratio_val)
        else:
            ordered.append((day, ratio_val))

    if not ordered:
        return VolTermHysteresisResult(
            as_of=None,
            ratio=None,
            term_state="missing",
            throttle_active=False,
            missing_fail_closed=True,
            contango_streak=0,
            unlock_required=unlock_streak_required,
            streak_label=f"0/{unlock_streak_required}",
            tone="neutral",
            summary_zh="缺少 VIX/VIX3M 期限结构序列，波动节流处于数据缺失保护态。",
            history=(),
        )
    else:
        pass

    throttle_active = False
    contango_streak = 0
    missing_fail_closed = False
    history_items: list[VolTermHysteresisDay] = []

    for day, ratio_val in ordered:
        if ratio_val is None:
            term_state: VolTermState = "missing"
            contango_streak = 0
            missing_fail_closed = True
        elif ratio_val > backwardation_threshold:
            term_state = "backwardation"
            throttle_active = True
            contango_streak = 0
            missing_fail_closed = False
        elif ratio_val < contango_threshold:
            term_state = "contango"
            missing_fail_closed = False
            contango_streak += 1
            if throttle_active and contango_streak >= unlock_streak_required:
                throttle_active = False
            else:
                pass
        else:
            term_state = "flat"
            contango_streak = 0
            missing_fail_closed = False

        shown_streak = min(contango_streak, unlock_streak_required)
        streak_label = f"{shown_streak}/{unlock_streak_required}"
        rounded_ratio = round(ratio_val, 4) if ratio_val is not None else None
        history_items.append(
            VolTermHysteresisDay(
                date=day,
                ratio=rounded_ratio,
                term_state=term_state,
                throttle_active=throttle_active,
                missing_fail_closed=missing_fail_closed,
                contango_streak=contango_streak,
                streak_label=streak_label,
            )
        )

    latest = history_items[-1]
    if latest.missing_fail_closed:
        tone: Tone = "warn" if latest.throttle_active else "neutral"
        if latest.throttle_active:
            summary_zh = (
                f"最新交易日 VIX/VIX3M 读数缺失，按 fail-closed 原则维持波动节流保护"
                f"（解锁连胜 {latest.streak_label}）。"
            )
        else:
            summary_zh = (
                "最新交易日 VIX/VIX3M 读数缺失，已标记 fail-closed 数据缺口，待读数恢复后复核。"
            )
    elif latest.throttle_active and latest.ratio is not None:
        if latest.term_state == "backwardation":
            tone = "neg"
            summary_zh = (
                f"VIX/VIX3M 期限倒挂（{latest.ratio:.3f} > {backwardation_threshold:.2f}），"
                f"波动节流已激活（解锁连胜 {latest.streak_label}）。"
            )
        elif latest.term_state == "flat":
            tone = "warn"
            summary_zh = (
                f"VIX/VIX3M 位于趋平警戒带（{latest.ratio:.3f}），波动节流保持锁定"
                f"（解锁连胜 {latest.streak_label}，需连续 {unlock_streak_required} 日 < "
                f"{contango_threshold:.2f}）。"
            )
        else:
            tone = "warn"
            summary_zh = (
                f"VIX/VIX3M 回落至升水区（{latest.ratio:.3f}），"
                f"波动节流处于滞回解锁确认期（{latest.streak_label}）。"
            )
    elif latest.ratio is not None:
        if latest.term_state == "contango":
            tone = "pos"
            summary_zh = (
                f"VIX/VIX3M 维持正常升水（{latest.ratio:.3f} < {contango_threshold:.2f}），"
                f"波动节流未激活（升水连胜 {latest.streak_label}）。"
            )
        else:
            tone = "warn"
            summary_zh = (
                f"VIX/VIX3M 趋平观察（{latest.ratio:.3f}），尚未触发倒挂节流，"
                "需留意近端隐含波动抬升。"
            )
    else:
        tone = "neutral"
        summary_zh = "最新交易日 VIX/VIX3M 读数暂缺，波动节流待读数恢复后复核。"

    return VolTermHysteresisResult(
        as_of=latest.date,
        ratio=latest.ratio,
        term_state=latest.term_state,
        throttle_active=latest.throttle_active,
        missing_fail_closed=latest.missing_fail_closed,
        contango_streak=latest.contango_streak,
        unlock_required=unlock_streak_required,
        streak_label=latest.streak_label,
        tone=tone,
        summary_zh=summary_zh,
        history=tuple(history_items) if include_history else (),
    )


# ---------------------------------------------------------------------------
# 3. RMP vs QE, Yield Curve Regime & Fed Pivots (`evaluate_rmp_vs_qe_and_fed_pivots`)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class YieldCurveRegimeReading:
    """2s10s curve level/slope regime classification with plain-Chinese explanation."""

    regime: YieldCurveRegime
    spread_2s10s_bp: float | None
    us2y_chg_21d_bp: float | None
    us10y_chg_21d_bp: float | None
    label_zh: str
    explainer_zh: str
    tone: Tone

    def to_dict(self) -> dict[str, Any]:
        return {
            "regime": self.regime,
            "spread_2s10s_bp": self.spread_2s10s_bp,
            "us2y_chg_21d_bp": self.us2y_chg_21d_bp,
            "us10y_chg_21d_bp": self.us10y_chg_21d_bp,
            "label_zh": self.label_zh,
            "explainer_zh": self.explainer_zh,
            "tone": self.tone,
        }


@dataclass(frozen=True, slots=True)
class RmpVsQeReading:
    """Short-end reserve management (RMP) vs long-end duration easing (QE) test."""

    code: RmpVsQeCode
    us3m_chg_21d_bp: float | None
    us10y_chg_21d_bp: float | None
    label_zh: str
    explainer_zh: str
    tone: Tone

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "us3m_chg_21d_bp": self.us3m_chg_21d_bp,
            "us10y_chg_21d_bp": self.us10y_chg_21d_bp,
            "label_zh": self.label_zh,
            "explainer_zh": self.explainer_zh,
            "tone": self.tone,
        }


@dataclass(frozen=True, slots=True)
class FedPivotTriggers:
    """Three objective boolean/null checks monitoring policy pivot pressure."""

    claims_gt_240k: bool | None
    curve_2s10s_inverted: bool | None
    spx_below_prior_swing_low: bool | None
    triggered_count: int
    available_count: int
    summary_zh: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "claims_gt_240k": self.claims_gt_240k,
            "curve_2s10s_inverted": self.curve_2s10s_inverted,
            "spx_below_prior_swing_low": self.spx_below_prior_swing_low,
            "triggered_count": self.triggered_count,
            "available_count": self.available_count,
            "summary_zh": self.summary_zh,
        }


@dataclass(frozen=True, slots=True)
class GrowthScareFlipReading:
    """Detects oil-firm + Treasury-yield-drop regime mismatch."""

    oil_firm_and_ust_down: bool | None
    wti_21d_pct: float | None
    us10y_chg_21d_bp: float | None
    label_zh: str
    explainer_zh: str
    tone: Tone

    def to_dict(self) -> dict[str, Any]:
        return {
            "oil_firm_and_ust_down": self.oil_firm_and_ust_down,
            "wti_21d_pct": self.wti_21d_pct,
            "us10y_chg_21d_bp": self.us10y_chg_21d_bp,
            "label_zh": self.label_zh,
            "explainer_zh": self.explainer_zh,
            "tone": self.tone,
        }


@dataclass(frozen=True, slots=True)
class JpyCarryAlertReading:
    """USDJPY intervention-zone and sharp yen-spike carry-unwind detector."""

    active: bool | None
    trigger_reason: str | None
    usdjpy_now: float | None
    usdjpy_5d_pct: float | None
    dxy_5d_pct: float | None
    label_zh: str
    explainer_zh: str
    tone: Tone

    def to_dict(self) -> dict[str, Any]:
        return {
            "active": self.active,
            "trigger_reason": self.trigger_reason,
            "usdjpy_now": self.usdjpy_now,
            "usdjpy_5d_pct": self.usdjpy_5d_pct,
            "dxy_5d_pct": self.dxy_5d_pct,
            "label_zh": self.label_zh,
            "explainer_zh": self.explainer_zh,
            "tone": self.tone,
        }


@dataclass(frozen=True, slots=True)
class RmpFedPivotsResult:
    """Bundled rates, RMP/QE, Fed pivot triggers, growth-scare flip, and JPY carry telemetry."""

    as_of: str | None
    yield_curve_regime: YieldCurveRegimeReading
    rmp_vs_qe_test: RmpVsQeReading
    fed_pivot_triggers: FedPivotTriggers
    growth_scare_flip: GrowthScareFlipReading
    jpy_carry_alert: JpyCarryAlertReading

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of,
            "yield_curve_regime": self.yield_curve_regime.to_dict(),
            "rmp_vs_qe_test": self.rmp_vs_qe_test.to_dict(),
            "fed_pivot_triggers": self.fed_pivot_triggers.to_dict(),
            "growth_scare_flip": self.growth_scare_flip.to_dict(),
            "jpy_carry_alert": self.jpy_carry_alert.to_dict(),
        }


def _eval_yield_curve_regime(
    us2y_now: float | None,
    us10y_now: float | None,
    us2y_chg_21d_bp: float | None,
    us10y_chg_21d_bp: float | None,
) -> YieldCurveRegimeReading:
    spread_bp = (
        round((us10y_now - us2y_now) * 100.0, 1)
        if (us2y_now is not None and us10y_now is not None)
        else None
    )
    if spread_bp is not None and spread_bp < 0.0:
        return YieldCurveRegimeReading(
            regime="inverted",
            spread_2s10s_bp=spread_bp,
            us2y_chg_21d_bp=_round_or_none(us2y_chg_21d_bp, 1),
            us10y_chg_21d_bp=_round_or_none(us10y_chg_21d_bp, 1),
            label_zh="收益率曲线倒挂（2s10s < 0）",
            explainer_zh=(
                f"10Y−2Y 利差为 {spread_bp:+.1f}bp（倒挂），短端利率高于长端，"
                "反映政策利率仍处相对限制性区间。"
            ),
            tone="neg",
        )
    elif us2y_chg_21d_bp is not None and us10y_chg_21d_bp is not None:
        slope_chg = us10y_chg_21d_bp - us2y_chg_21d_bp
        level_sum = us2y_chg_21d_bp + us10y_chg_21d_bp
        if abs(slope_chg) <= 1e-9 and abs(level_sum) <= 1e-9:
            return YieldCurveRegimeReading(
                regime="unknown",
                spread_2s10s_bp=spread_bp,
                us2y_chg_21d_bp=_round_or_none(us2y_chg_21d_bp, 1),
                us10y_chg_21d_bp=_round_or_none(us10y_chg_21d_bp, 1),
                label_zh="曲线形态平稳无方向",
                explainer_zh="近 21 日 2Y 与 10Y 收益率均无净变动，暂未呈现陡峭化或平坦化分化。",
                tone="neutral",
            )
        elif slope_chg > 0.0:
            if level_sum <= 0.0:
                return YieldCurveRegimeReading(
                    regime="bull_steepener",
                    spread_2s10s_bp=spread_bp,
                    us2y_chg_21d_bp=_round_or_none(us2y_chg_21d_bp, 1),
                    us10y_chg_21d_bp=_round_or_none(us10y_chg_21d_bp, 1),
                    label_zh="牛陡（Bull Steepener）",
                    explainer_zh=(
                        f"2Y 收益率 21D 变动 {us2y_chg_21d_bp:+.1f}bp 显著快于 10Y"
                        f"（{us10y_chg_21d_bp:+.1f}bp），短端快速计价宽松预期，常对应增长放缓前段。"
                    ),
                    tone="warn",
                )
            else:
                return YieldCurveRegimeReading(
                    regime="bear_steepener",
                    spread_2s10s_bp=spread_bp,
                    us2y_chg_21d_bp=_round_or_none(us2y_chg_21d_bp, 1),
                    us10y_chg_21d_bp=_round_or_none(us10y_chg_21d_bp, 1),
                    label_zh="熊陡（Bear Steepener）",
                    explainer_zh=(
                        f"10Y 收益率 21D 上行 {us10y_chg_21d_bp:+.1f}bp 快于 2Y"
                        f"（{us2y_chg_21d_bp:+.1f}bp），长端期限溢价与再通胀/供给压力抬升。"
                    ),
                    tone="warn",
                )
        else:
            if level_sum <= 0.0:
                return YieldCurveRegimeReading(
                    regime="bull_flattener",
                    spread_2s10s_bp=spread_bp,
                    us2y_chg_21d_bp=_round_or_none(us2y_chg_21d_bp, 1),
                    us10y_chg_21d_bp=_round_or_none(us10y_chg_21d_bp, 1),
                    label_zh="牛平（Bull Flattener）",
                    explainer_zh=(
                        f"10Y 收益率 21D 下行 {us10y_chg_21d_bp:+.1f}bp 快于 2Y"
                        f"（{us2y_chg_21d_bp:+.1f}bp），长端贴现率回落缓和估值压制。"
                    ),
                    tone="pos",
                )
            else:
                return YieldCurveRegimeReading(
                    regime="bear_flattener",
                    spread_2s10s_bp=spread_bp,
                    us2y_chg_21d_bp=_round_or_none(us2y_chg_21d_bp, 1),
                    us10y_chg_21d_bp=_round_or_none(us10y_chg_21d_bp, 1),
                    label_zh="熊平（Bear Flattener）",
                    explainer_zh=(
                        f"2Y 收益率 21D 上行 {us2y_chg_21d_bp:+.1f}bp 快于 10Y"
                        f"（{us10y_chg_21d_bp:+.1f}bp），短端重新定价鹰派政策路径，金融条件趋紧。"
                    ),
                    tone="warn",
                )
    else:
        return YieldCurveRegimeReading(
            regime="unknown",
            spread_2s10s_bp=spread_bp,
            us2y_chg_21d_bp=_round_or_none(us2y_chg_21d_bp, 1),
            us10y_chg_21d_bp=_round_or_none(us10y_chg_21d_bp, 1),
            label_zh="曲线形态暂缺",
            explainer_zh="缺少完整的 2Y/10Y 收益率或 21 日变动读数，暂无法判定收益率曲线形态。",
            tone="neutral",
        )


def _eval_rmp_vs_qe(
    us3m_chg_21d_bp: float | None,
    us10y_chg_21d_bp: float | None,
) -> RmpVsQeReading:
    if us3m_chg_21d_bp is None or us10y_chg_21d_bp is None:
        return RmpVsQeReading(
            code="unknown",
            us3m_chg_21d_bp=_round_or_none(us3m_chg_21d_bp, 1),
            us10y_chg_21d_bp=_round_or_none(us10y_chg_21d_bp, 1),
            label_zh="RMP/QE 甄别暂缺",
            explainer_zh="缺少 3M 或 10Y 的 21 日利率变动，暂无法区分短端托底与长端宽松。",
            tone="neutral",
        )
    elif us3m_chg_21d_bp <= -8.0 and us10y_chg_21d_bp > -6.0:
        return RmpVsQeReading(
            code="rmp_tail_insurance",
            us3m_chg_21d_bp=round(us3m_chg_21d_bp, 1),
            us10y_chg_21d_bp=round(us10y_chg_21d_bp, 1),
            label_zh="短端利率下行（流动性托底）",
            explainer_zh=(
                f"3M 收益率 21D 下行 {us3m_chg_21d_bp:+.1f}bp（≤ -8bp），但 10Y 仍保持黏性"
                f"（{us10y_chg_21d_bp:+.1f}bp > -6bp），更接近短端准备金流动性托底而非全面 QE。"
            ),
            tone="warn",
        )
    elif us10y_chg_21d_bp <= -15.0 or (us3m_chg_21d_bp <= -8.0 and us10y_chg_21d_bp <= -6.0):
        return RmpVsQeReading(
            code="duration_easing",
            us3m_chg_21d_bp=round(us3m_chg_21d_bp, 1),
            us10y_chg_21d_bp=round(us10y_chg_21d_bp, 1),
            label_zh="长端利率下行（估值压力缓和）",
            explainer_zh=(
                f"10Y 收益率 21D 下行 {us10y_chg_21d_bp:+.1f}bp（3M {us3m_chg_21d_bp:+.1f}bp），"
                "长端贴现率实质回落，久期压力明显缓和。"
            ),
            tone="pos",
        )
    else:
        return RmpVsQeReading(
            code="neutral",
            us3m_chg_21d_bp=round(us3m_chg_21d_bp, 1),
            us10y_chg_21d_bp=round(us10y_chg_21d_bp, 1),
            label_zh="利率传导中性",
            explainer_zh=(
                f"3M（{us3m_chg_21d_bp:+.1f}bp）与 10Y（{us10y_chg_21d_bp:+.1f}bp）"
                "未显现短端单独托底或长端显著宽松分化。"
            ),
            tone="neutral",
        )


def evaluate_rmp_vs_qe_and_fed_pivots(
    *,
    us2y_now: float | None = None,
    us10y_now: float | None = None,
    us2y_chg_21d_bp: float | None = None,
    us10y_chg_21d_bp: float | None = None,
    us3m_chg_21d_bp: float | None = None,
    initial_claims_k: float | None = None,
    spx_now: float | None = None,
    spx_prior_swing_low: float | None = None,
    wti_21d_pct: float | None = None,
    usdjpy_now: float | None = None,
    usdjpy_5d_pct: float | None = None,
    dxy_5d_pct: float | None = None,
    as_of: str | None = None,
) -> RmpFedPivotsResult:
    """Evaluate yield-curve regime, RMP vs QE test, Fed pivot triggers, growth-scare flip, & JPY."""
    u2 = _finite(us2y_now)
    u10 = _finite(us10y_now)
    u2_21d = _finite(us2y_chg_21d_bp)
    u10_21d = _finite(us10y_chg_21d_bp)
    u3m_21d = _finite(us3m_chg_21d_bp)
    claims = _finite(initial_claims_k)
    spx = _finite_pos(spx_now)
    swing_low = _finite_pos(spx_prior_swing_low)
    wti_21d = _finite(wti_21d_pct)
    jpy_now = _finite_pos(usdjpy_now)
    jpy_5d = _finite(usdjpy_5d_pct)
    dxy_5d = _finite(dxy_5d_pct)
    day = _norm_day(as_of)

    curve = _eval_yield_curve_regime(u2, u10, u2_21d, u10_21d)
    rmp_qe = _eval_rmp_vs_qe(u3m_21d, u10_21d)

    claims_hit = (claims > 240.0) if claims is not None else None
    curve_inv = ((u10 - u2) < 0.0) if (u2 is not None and u10 is not None) else None
    spx_broken = (spx < swing_low) if (spx is not None and swing_low is not None) else None
    checks = (claims_hit, curve_inv, spx_broken)
    available_count = sum(1 for item in checks if item is not None)
    triggered_count = sum(1 for item in checks if item is True)
    if available_count == 0:
        pivot_summary = "政策转向三项客观观察指标均暂缺，待数据补齐后复核。"
    else:
        pivot_summary = (
            f"政策转向三项客观条件触发 {triggered_count}/{available_count} 项"
            "（初请失业金 > 240k / 2s10s 倒挂 / SPX 跌破前低）。"
        )
    fed_pivots = FedPivotTriggers(
        claims_gt_240k=claims_hit,
        curve_2s10s_inverted=curve_inv,
        spx_below_prior_swing_low=spx_broken,
        triggered_count=triggered_count,
        available_count=available_count,
        summary_zh=pivot_summary,
    )

    if wti_21d is None or u10_21d is None:
        growth_scare = GrowthScareFlipReading(
            oil_firm_and_ust_down=None,
            wti_21d_pct=_round_or_none(wti_21d, 2),
            us10y_chg_21d_bp=_round_or_none(u10_21d, 1),
            label_zh="油债错位观测暂缺",
            explainer_zh="缺少 WTI 或 US10Y 的 21 日变动，暂无法判定增长担忧切换。",
            tone="neutral",
        )
    elif wti_21d > 2.0 and u10_21d < -15.0:
        growth_scare = GrowthScareFlipReading(
            oil_firm_and_ust_down=True,
            wti_21d_pct=round(wti_21d, 2),
            us10y_chg_21d_bp=round(u10_21d, 1),
            label_zh="增长担忧切换（油强债涨）",
            explainer_zh=(
                f"WTI 21D 走强 {wti_21d:+.1f}%（> +2%）但 10Y 收益率反向大降 "
                f"{u10_21d:+.1f}bp（< -15bp），债市优先定价增长放缓而非通胀走高。"
            ),
            tone="warn",
        )
    else:
        growth_scare = GrowthScareFlipReading(
            oil_firm_and_ust_down=False,
            wti_21d_pct=round(wti_21d, 2),
            us10y_chg_21d_bp=round(u10_21d, 1),
            label_zh="未见油强债涨错位",
            explainer_zh=(
                f"WTI 21D {wti_21d:+.1f}% 与 US10Y 21D {u10_21d:+.1f}bp "
                "未触发油价坚挺叠加长端急跌的增长担忧切换。"
            ),
            tone="neutral",
        )

    high_zone = (jpy_now >= 160.0) if jpy_now is not None else None
    sharp_unwind = (
        (dxy_5d < -0.8 and jpy_5d < -1.5) if (dxy_5d is not None and jpy_5d is not None) else None
    )
    if (
        high_zone is True
        and sharp_unwind is True
        and jpy_now is not None
        and jpy_5d is not None
        and dxy_5d is not None
    ):
        jpy_alert = JpyCarryAlertReading(
            active=True,
            trigger_reason="intervention_zone_and_carry_unwind",
            usdjpy_now=round(jpy_now, 2),
            usdjpy_5d_pct=round(jpy_5d, 2),
            dxy_5d_pct=round(dxy_5d, 2),
            label_zh="日元高位警戒叠加套息急拆",
            explainer_zh=(
                f"USDJPY 处于 {jpy_now:.2f}（≥ 160 干预敏感区）且 5D 急跌 {jpy_5d:+.2f}%"
                f"（DXY {dxy_5d:+.2f}%），套息去杠杆外溢风险显著抬升。"
            ),
            tone="neg",
        )
    elif sharp_unwind is True and jpy_5d is not None and dxy_5d is not None:
        jpy_alert = JpyCarryAlertReading(
            active=True,
            trigger_reason="sharp_yen_carry_unwind",
            usdjpy_now=_round_or_none(jpy_now, 2),
            usdjpy_5d_pct=round(jpy_5d, 2),
            dxy_5d_pct=round(dxy_5d, 2),
            label_zh="日元急升套息去杠杆预警",
            explainer_zh=(
                f"美元走弱（DXY 5D {dxy_5d:+.2f}%）伴随日元急升（USDJPY 5D {jpy_5d:+.2f}%），"
                "触发套息头寸快速平缓/回撤预警。"
            ),
            tone="neg",
        )
    elif high_zone is True and jpy_now is not None:
        jpy_alert = JpyCarryAlertReading(
            active=True,
            trigger_reason="usdjpy_intervention_zone",
            usdjpy_now=round(jpy_now, 2),
            usdjpy_5d_pct=_round_or_none(jpy_5d, 2),
            dxy_5d_pct=_round_or_none(dxy_5d, 2),
            label_zh="USDJPY 触及 160 干预敏感区",
            explainer_zh=(
                f"USDJPY 报 {jpy_now:.2f}（≥ 160.0），处于外储干预与政策口头警示高敏区间，"
                "需防范汇率突发双向波动。"
            ),
            tone="warn",
        )
    elif high_zone is None and sharp_unwind is None:
        jpy_alert = JpyCarryAlertReading(
            active=None,
            trigger_reason=None,
            usdjpy_now=None,
            usdjpy_5d_pct=_round_or_none(jpy_5d, 2),
            dxy_5d_pct=_round_or_none(dxy_5d, 2),
            label_zh="日元套息数据暂缺",
            explainer_zh="缺少 USDJPY 或 DXY 有效读数，暂无法评估套息波动预警。",
            tone="neutral",
        )
    else:
        jpy_alert = JpyCarryAlertReading(
            active=False,
            trigger_reason=None,
            usdjpy_now=_round_or_none(jpy_now, 2),
            usdjpy_5d_pct=_round_or_none(jpy_5d, 2),
            dxy_5d_pct=_round_or_none(dxy_5d, 2),
            label_zh="日元套息状态平稳",
            explainer_zh="USDJPY 未触及 160 敏感区，且近 5 日未现美元走弱叠加日元急升的套息急拆。",
            tone="neutral",
        )

    return RmpFedPivotsResult(
        as_of=day,
        yield_curve_regime=curve,
        rmp_vs_qe_test=rmp_qe,
        fed_pivot_triggers=fed_pivots,
        growth_scare_flip=growth_scare,
        jpy_carry_alert=jpy_alert,
    )


# ---------------------------------------------------------------------------
# 4. Objective 4-Column Post-Close Confirmation (`evaluate_postclose_confirmation`)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PostcloseColumnItem:
    """Single objective post-close verification column."""

    key: str
    label_zh: str
    passed: bool | None
    reading: str
    note_zh: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label_zh": self.label_zh,
            "passed": self.passed,
            "reading": self.reading,
            "note_zh": self.note_zh,
        }


@dataclass(frozen=True, slots=True)
class PostcloseConfirmationResult:
    """4-column post-close institutional confirmation verdict."""

    as_of: str | None
    columns: tuple[PostcloseColumnItem, ...]
    passed_count: int
    available_count: int
    verdict_code: PostcloseVerdictCode
    verdict_label_zh: str
    summary_zh: str
    tone: Tone

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of,
            "columns": [col.to_dict() for col in self.columns],
            "passed_count": self.passed_count,
            "available_count": self.available_count,
            "verdict_code": self.verdict_code,
            "verdict_label_zh": self.verdict_label_zh,
            "summary_zh": self.summary_zh,
            "tone": self.tone,
        }


def evaluate_postclose_confirmation(
    *,
    qqq_vs_spy_5d_pct: float | None = None,
    broad_etf_large_net_1d: float | None = None,
    xl_breadth_pct: float | None = None,
    spy_vs_daily_ema20_pct: float | None = None,
    spy_vs_weekly_ema20_pct: float | None = None,
    as_of: str | None = None,
) -> PostcloseConfirmationResult:
    """Evaluate 4 objective post-close confirmation pillars (never zero-imputes missing inputs)."""
    qqq_rel = _finite(qqq_vs_spy_5d_pct)
    large_net = _finite(broad_etf_large_net_1d)
    xl_breadth = _finite(xl_breadth_pct)
    spy_d_ema = _finite(spy_vs_daily_ema20_pct)
    spy_w_ema = _finite(spy_vs_weekly_ema20_pct)
    day = _norm_day(as_of)

    # Column 1: Tech relative leadership (QQQ vs SPY 5D)
    if qqq_rel is None:
        col_tech = PostcloseColumnItem(
            key="tech_leadership",
            label_zh="科技相对强度（QQQ vs SPY 5D）",
            passed=None,
            reading="—",
            note_zh="缺少 QQQ 相对 SPY 的 5 日超额收益读数。",
        )
    elif qqq_rel > 0.0:
        col_tech = PostcloseColumnItem(
            key="tech_leadership",
            label_zh="科技相对强度（QQQ vs SPY 5D）",
            passed=True,
            reading=f"{qqq_rel:+.2f}%",
            note_zh="QQQ 近 5 日跑赢 SPY，成长权重方向显现相对领涨确认。",
        )
    else:
        col_tech = PostcloseColumnItem(
            key="tech_leadership",
            label_zh="科技相对强度（QQQ vs SPY 5D）",
            passed=False,
            reading=f"{qqq_rel:+.2f}%",
            note_zh="QQQ 近 5 日弱于或持平 SPY，成长主线尚未确立相对领涨。",
        )

    # Column 2: Broad ETF large-order active net flow proxy (1D)
    if large_net is None:
        col_flow = PostcloseColumnItem(
            key="large_etf_flow",
            label_zh="宽基 ETF 大单净流向（1D 代理）",
            passed=None,
            reading="—",
            note_zh="缺少宽基 ETF 盘口大单净流向代理读数。",
        )
    elif large_net > 0.0:
        col_flow = PostcloseColumnItem(
            key="large_etf_flow",
            label_zh="宽基 ETF 大单净流向（1D 代理）",
            passed=True,
            reading=_format_compact_flow(large_net),
            note_zh="宽基 ETF 大单呈净流入，盘口承接代理偏积极（注：非官方一级申赎）。",
        )
    else:
        col_flow = PostcloseColumnItem(
            key="large_etf_flow",
            label_zh="宽基 ETF 大单净流向（1D 代理）",
            passed=False,
            reading=_format_compact_flow(large_net),
            note_zh="宽基 ETF 大单呈净流出或持平，盘口承接代理尚未确认回流。",
        )

    # Column 3: 11-sector XL breadth participation (>= 60%)
    if xl_breadth is None:
        col_xl = PostcloseColumnItem(
            key="sector_breadth",
            label_zh="11 行业 ETF 广度（XL 强势占比）",
            passed=None,
            reading="—",
            note_zh="缺少 11 大行业 ETF 参与广度读数。",
        )
    elif xl_breadth >= 60.0:
        col_xl = PostcloseColumnItem(
            key="sector_breadth",
            label_zh="11 行业 ETF 广度（XL 强势占比）",
            passed=True,
            reading=f"{xl_breadth:.1f}%",
            note_zh="11 大行业强势占比达 60% 及以上，反弹呈广谱板块扩散。",
        )
    else:
        col_xl = PostcloseColumnItem(
            key="sector_breadth",
            label_zh="11 行业 ETF 广度（XL 强势占比）",
            passed=False,
            reading=f"{xl_breadth:.1f}%",
            note_zh="11 大行业强势占比低于 60%，板块扩散度偏窄。",
        )

    # Column 4: Dual-timeframe SPY EMA20 reclaim (daily AND weekly >= 0)
    if spy_d_ema is None or spy_w_ema is None:
        d_txt = "—" if spy_d_ema is None else f"{spy_d_ema:+.2f}%"
        w_txt = "—" if spy_w_ema is None else f"{spy_w_ema:+.2f}%"
        col_ema = PostcloseColumnItem(
            key="ema20_reclaim",
            label_zh="SPY 双周期 EMA20 站上（日/周）",
            passed=None,
            reading=f"日 {d_txt} / 周 {w_txt}",
            note_zh="SPY 日线或周线 EMA20 偏离度不完整，暂无法完成双周期均线确认。",
        )
    elif spy_d_ema >= 0.0 and spy_w_ema >= 0.0:
        col_ema = PostcloseColumnItem(
            key="ema20_reclaim",
            label_zh="SPY 双周期 EMA20 站上（日/周）",
            passed=True,
            reading=f"日 {spy_d_ema:+.2f}% / 周 {spy_w_ema:+.2f}%",
            note_zh="SPY 同步站稳日线与周线 EMA20 之上，短中期均线结构完成收复。",
        )
    elif spy_d_ema >= 0.0:
        col_ema = PostcloseColumnItem(
            key="ema20_reclaim",
            label_zh="SPY 双周期 EMA20 站上（日/周）",
            passed=False,
            reading=f"日 {spy_d_ema:+.2f}% / 周 {spy_w_ema:+.2f}%",
            note_zh="SPY 仅收复日线 EMA20，尚未站回周线 EMA20，中期均线仍在修复。",
        )
    elif spy_w_ema >= 0.0:
        col_ema = PostcloseColumnItem(
            key="ema20_reclaim",
            label_zh="SPY 双周期 EMA20 站上（日/周）",
            passed=False,
            reading=f"日 {spy_d_ema:+.2f}% / 周 {spy_w_ema:+.2f}%",
            note_zh="SPY 仍在周线 EMA20 上方，但短期位于日线 EMA20 下方，短线动量承压。",
        )
    else:
        col_ema = PostcloseColumnItem(
            key="ema20_reclaim",
            label_zh="SPY 双周期 EMA20 站上（日/周）",
            passed=False,
            reading=f"日 {spy_d_ema:+.2f}% / 周 {spy_w_ema:+.2f}%",
            note_zh="SPY 同时位于日线与周线 EMA20 下方，均线趋势尚未收复。",
        )

    columns = (col_tech, col_flow, col_xl, col_ema)
    available_count = sum(1 for col in columns if col.passed is not None)
    passed_count = sum(1 for col in columns if col.passed is True)

    if available_count < 2:
        verdict_code: PostcloseVerdictCode = "insufficient_data"
        verdict_label_zh = "盘后确认数据不足"
        tone: Tone = "neutral"
        summary_zh = f"四维盘后确认仅 {available_count}/4 项可用，样本不足，暂不做强弱定性。"
    elif passed_count >= 3:
        verdict_code = "institutional_confirmed"
        verdict_label_zh = "机构盘后共振确认"
        tone = "pos"
        summary_zh = (
            f"四维盘后确认通过 {passed_count}/{available_count} 项，"
            "科技领涨、板块扩散、承接代理与均线结构形成多数共振。"
        )
    elif (available_count >= 3 and passed_count <= 1) or (
        available_count == 2 and passed_count == 0
    ):
        verdict_code = "weak_bounce_unconfirmed"
        verdict_label_zh = "弱反弹未获确认"
        tone = "neg"
        summary_zh = (
            f"四维盘后确认仅通过 {passed_count}/{available_count} 项，"
            "缺少机构承接与广谱板块扩散支撑，反弹持续性存疑。"
        )
    else:
        verdict_code = "mixed_rebound"
        verdict_label_zh = "盘后信号分化修复"
        tone = "warn"
        summary_zh = (
            f"四维盘后确认通过 {passed_count}/{available_count} 项，"
            "各维度冷暖不一，仍处震荡修复与二次验证阶段。"
        )

    return PostcloseConfirmationResult(
        as_of=day,
        columns=columns,
        passed_count=passed_count,
        available_count=available_count,
        verdict_code=verdict_code,
        verdict_label_zh=verdict_label_zh,
        summary_zh=summary_zh,
        tone=tone,
    )


# ---------------------------------------------------------------------------
# 5. Breadth Three-State Causal Walk (`classify_breadth_three_state`)
# ---------------------------------------------------------------------------

_BREADTH_META: Mapping[BreadthStateCode, tuple[str, str, Tone]] = {
    "structural_narrowing": (
        "结构收窄（头部集中）",
        "指数贴近 63 日高点，但站上 50DMA 成分股占比自高点回落 ≥ 12pp 且低于 55%，"
        "内部广度向头部权重收缩。",
        "warn",
    ),
    "breadth_thrust": (
        "广度推力（Breadth Thrust）",
        "20DMA 广度在 20 个交易日内由深度低位（< 25%）迅速拉升至 ≥ 80%，"
        "呈现广泛成分股同步转强的历史推力特征。",
        "pos",
    ),
    "capitulation_washout": (
        "全面出清（Capitulation Washout）",
        "20DMA 广度低于 20% 且 50DMA 广度低于 25%，成分股普遍跌破短中期均线，"
        "市场进入极端恐慌出清区间。",
        "neg",
    ),
    "short_term_crowded": (
        "短线偏拥挤（中性观察）",
        "短线 20DMA 广度达 85% 以上且前期未经低位出清，属强势行情中的短线节奏偏快，"
        "历史上为中性消化特征而非看空反转信号。",
        "neutral",
    ),
    "balanced": (
        "广度均衡",
        "成分股广度与指数走势总体匹配，未触发结构收窄、极端出清或广度推力状态。",
        "neutral",
    ),
    "unknown": (
        "广度数据暂缺",
        "缺少有效广度序列或成分覆盖门禁未通过，暂无法判定广度结构状态。",
        "neutral",
    ),
}


@dataclass(frozen=True, slots=True)
class BreadthThreeStateResult:
    """Causal breadth state classification with cooldown-deduplicated episode dates."""

    as_of: str | None
    current_state: BreadthStateCode
    current_label_zh: str
    current_explainer_zh: str
    current_tone: Tone
    narrowing_dates: tuple[str, ...]
    thrust_dates: tuple[str, ...]
    washout_dates: tuple[str, ...]
    per_date_state: Mapping[str, BreadthStateCode]

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of,
            "current_state": self.current_state,
            "current_label_zh": self.current_label_zh,
            "current_explainer_zh": self.current_explainer_zh,
            "current_tone": self.current_tone,
            "narrowing_dates": list(self.narrowing_dates),
            "thrust_dates": list(self.thrust_dates),
            "washout_dates": list(self.washout_dates),
            "per_date_state": dict(self.per_date_state),
        }


def classify_breadth_three_state(
    history: Sequence[Mapping[str, Any]],
    *,
    rsp_spy_by_date: Mapping[str, float] | None = None,
    cooldown_days: int = 10,
    as_of: str | None = None,
) -> BreadthThreeStateResult:
    """Walk daily breadth history causally, classifying each day & deduplicating episode dates."""
    if cooldown_days < 1:
        raise ValueError("cooldown_days must be >= 1")
    else:
        pass

    cutoff = _norm_day(as_of)
    parsed_rows: list[tuple[str, int, bool, float | None, float | None, float | None]] = []
    for idx, row in enumerate(history):
        day = _norm_day(row.get("date"))
        if day is None:
            continue
        else:
            pass
        if cutoff is not None and day > cutoff:
            continue
        else:
            pass
        gate_passed = bool(row.get("gate_passed", True))
        raw_spx = row.get("spx_close") if "spx_close" in row else row.get("spx")
        spx_val = _finite_pos(raw_spx)
        ema20_val = _finite(row.get("above_ema20_pct")) if gate_passed else None
        ma50_val = _finite(row.get("above_ma50_pct")) if gate_passed else None
        parsed_rows.append((day, idx, gate_passed, spx_val, ema20_val, ma50_val))

    parsed_rows.sort(key=lambda item: (item[0], item[1]))
    # Deduplicate same-date rows by retaining the latest entry for each date.
    rows: list[tuple[str, bool, float | None, float | None, float | None]] = []
    for day, _, gate_passed, spx_val, ema20_val, ma50_val in parsed_rows:
        if rows and rows[-1][0] == day:
            rows[-1] = (day, gate_passed, spx_val, ema20_val, ma50_val)
        else:
            rows.append((day, gate_passed, spx_val, ema20_val, ma50_val))

    if not rows:
        lbl, exp, tone = _BREADTH_META["unknown"]
        return BreadthThreeStateResult(
            as_of=None,
            current_state="unknown",
            current_label_zh=lbl,
            current_explainer_zh=exp,
            current_tone=tone,
            narrowing_dates=(),
            thrust_dates=(),
            washout_dates=(),
            per_date_state={},
        )
    else:
        pass

    rsp_items: list[tuple[str, float]] = []
    if rsp_spy_by_date is not None:
        rsp_items = _truncate_clean_series(
            list(rsp_spy_by_date.items()), cutoff, positive_only=True
        )
    else:
        pass
    use_rsp = len(rsp_items) > 0

    rsp_ptr = 0
    per_date: dict[str, BreadthStateCode] = {}
    narrowing_dates: list[str] = []
    thrust_dates: list[str] = []
    washout_dates: list[str] = []
    last_narrow_idx: int | None = None
    last_thrust_idx: int | None = None
    last_washout_idx: int | None = None

    for i, (day, gate_passed, spx_cur, ema20_cur, ma50_cur) in enumerate(rows):
        while rsp_ptr < len(rsp_items) and rsp_items[rsp_ptr][0] <= day:
            rsp_ptr += 1

        rsp_below_ma50: bool | None = None
        rsp_chg_21d_pct: float | None = None
        rsp_chg_10d_pct: float | None = None
        if use_rsp and rsp_ptr > 0 and rsp_items[rsp_ptr - 1][0] == day:
            rsp_cur = rsp_items[rsp_ptr - 1][1]
            if rsp_ptr >= 50:
                ma50_rsp = sum(v for _, v in rsp_items[rsp_ptr - 50 : rsp_ptr]) / 50.0
                rsp_below_ma50 = rsp_cur < ma50_rsp
            else:
                pass
            if rsp_ptr >= 22 and rsp_items[rsp_ptr - 22][1] > 0.0:
                rsp_chg_21d_pct = (rsp_cur / rsp_items[rsp_ptr - 22][1] - 1.0) * 100.0
            else:
                pass
            if rsp_ptr >= 11 and rsp_items[rsp_ptr - 11][1] > 0.0:
                rsp_chg_10d_pct = (rsp_cur / rsp_items[rsp_ptr - 11][1] - 1.0) * 100.0
            else:
                pass
        else:
            pass

        if not gate_passed or (ema20_cur is None and ma50_cur is None):
            per_date[day] = "unknown"
            continue
        else:
            pass

        # Trailing 20 prior sessions (< i) washout check for breadth_thrust vs short_term_crowded.
        prior_start = max(0, i - 20)
        had_prior_washout_20d = any(
            rows[k][3] is not None and rows[k][3] < 25.0 for k in range(prior_start, i)
        )

        # 1. Capitulation washout: above_ema20_pct < 20.0 AND above_ma50_pct < 25.0.
        is_washout = (
            ema20_cur is not None and ma50_cur is not None and ema20_cur < 20.0 and ma50_cur < 25.0
        )

        # 2. Breadth thrust: trailing 20d ema20 < 25, current ema20 >= 80, rsp/spy 10d >= 0.
        rsp_thrust_ok = (not use_rsp) or (rsp_chg_10d_pct is not None and rsp_chg_10d_pct >= 0.0)
        is_thrust = (
            had_prior_washout_20d and ema20_cur is not None and ema20_cur >= 80.0 and rsp_thrust_ok
        )

        # 3. Structural narrowing: SPX within 1.0% of 63d max, MA50 dropped >= 12pp from 63d max,
        #    MA50 < 55.0, and (when rsp_spy present) rsp/spy < 50DMA or 21d <= -1.5%.
        is_narrowing = False
        if spx_cur is not None and ma50_cur is not None and ma50_cur < 55.0:
            win63_start = max(0, i - 62)
            spx_win = [rows[k][2] for k in range(win63_start, i + 1) if rows[k][2] is not None]
            ma50_win = [rows[k][4] for k in range(win63_start, i + 1) if rows[k][4] is not None]
            if len(spx_win) >= 2 and len(ma50_win) >= 2:
                spx_max_63 = max(spx_win)
                ma50_max_63 = max(ma50_win)
                spx_near_high = spx_cur >= spx_max_63 * 0.99 - 1e-12
                ma50_dropped = (ma50_max_63 - ma50_cur) >= 12.0 - 1e-9
                rsp_narrow_ok = (not use_rsp) or (
                    (rsp_below_ma50 is True)
                    or (rsp_chg_21d_pct is not None and rsp_chg_21d_pct <= -1.5)
                )
                if spx_near_high and ma50_dropped and rsp_narrow_ok:
                    is_narrowing = True
                else:
                    pass
            else:
                pass
        else:
            pass

        # 4. Short-term crowded: above_ema20_pct >= 85.0 without prior washout (strictly neutral).
        is_crowded = ema20_cur is not None and ema20_cur >= 85.0 and not had_prior_washout_20d

        if is_washout:
            day_state: BreadthStateCode = "capitulation_washout"
            if last_washout_idx is None or (i - last_washout_idx) >= cooldown_days:
                washout_dates.append(day)
                last_washout_idx = i
            else:
                pass
        elif is_thrust:
            day_state = "breadth_thrust"
            if last_thrust_idx is None or (i - last_thrust_idx) >= cooldown_days:
                thrust_dates.append(day)
                last_thrust_idx = i
            else:
                pass
        elif is_narrowing:
            day_state = "structural_narrowing"
            if last_narrow_idx is None or (i - last_narrow_idx) >= cooldown_days:
                narrowing_dates.append(day)
                last_narrow_idx = i
            else:
                pass
        elif is_crowded:
            day_state = "short_term_crowded"
        else:
            day_state = "balanced"

        per_date[day] = day_state

    last_day = rows[-1][0]
    current_state = per_date[last_day]
    cur_label, cur_explainer, cur_tone = _BREADTH_META[current_state]
    return BreadthThreeStateResult(
        as_of=last_day,
        current_state=current_state,
        current_label_zh=cur_label,
        current_explainer_zh=cur_explainer,
        current_tone=cur_tone,
        narrowing_dates=tuple(narrowing_dates),
        thrust_dates=tuple(thrust_dates),
        washout_dates=tuple(washout_dates),
        per_date_state=per_date,
    )


# ---------------------------------------------------------------------------
# 6. Octant 8-Axis Unified Stress Ring (`compute_octant_telemetry`)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _OctantAxisSpec:
    key: OctantAxisKey
    quadrant: OctantQuadrant
    label_zh: str
    raw_unit: str
    anchors: tuple[tuple[float, float], ...]


_OCTANT_SPECS: Mapping[OctantAxisKey, _OctantAxisSpec] = {
    "trend_spx": _OctantAxisSpec(
        key="trend_spx",
        quadrant="trend_breadth",
        label_zh="SPX 相对 200DMA",
        raw_unit="%",
        anchors=((-18.0, 100.0), (-8.0, 75.0), (0.0, 45.0), (4.0, 20.0), (12.0, 5.0)),
    ),
    "breadth_ma50": _OctantAxisSpec(
        key="breadth_ma50",
        quadrant="trend_breadth",
        label_zh="SP500 > 50DMA 广度",
        raw_unit="%",
        anchors=((10.0, 100.0), (25.0, 75.0), (40.0, 45.0), (60.0, 25.0), (80.0, 10.0)),
    ),
    "vix_level": _OctantAxisSpec(
        key="vix_level",
        quadrant="vol_tail",
        label_zh="VIX 隐含波动率",
        raw_unit="",
        anchors=((10.0, 5.0), (15.0, 20.0), (20.0, 45.0), (30.0, 75.0), (45.0, 100.0)),
    ),
    "vix_term": _OctantAxisSpec(
        key="vix_term",
        quadrant="vol_tail",
        label_zh="VIX ÷ VIX3M 期限比",
        raw_unit="x",
        anchors=((0.80, 5.0), (0.88, 22.0), (0.95, 45.0), (1.00, 75.0), (1.15, 100.0)),
    ),
    "hy_oas": _OctantAxisSpec(
        key="hy_oas",
        quadrant="credit_funding",
        label_zh="高收益债利差 HY OAS",
        raw_unit="%",
        anchors=((2.5, 10.0), (3.0, 25.0), (3.5, 45.0), (5.0, 75.0), (8.0, 100.0)),
    ),
    "sofr_iorb": _OctantAxisSpec(
        key="sofr_iorb",
        quadrant="credit_funding",
        label_zh="SOFR − IORB 融资利差",
        raw_unit="bp",
        anchors=((-8.0, 5.0), (-3.0, 22.0), (0.0, 45.0), (5.0, 75.0), (15.0, 100.0)),
    ),
    "real10y_chg63d": _OctantAxisSpec(
        key="real10y_chg63d",
        quadrant="rates_carry",
        label_zh="10Y 实际利率 63D 变动",
        raw_unit="pp",
        anchors=((-0.40, 5.0), (0.0, 20.0), (0.30, 45.0), (0.50, 75.0), (0.90, 100.0)),
    ),
    "usdjpy_carry": _OctantAxisSpec(
        key="usdjpy_carry",
        quadrant="rates_carry",
        label_zh="USDJPY 5D 套息变动",
        raw_unit="%",
        anchors=((-5.0, 100.0), (-3.0, 75.0), (-2.0, 45.0), (0.0, 20.0), (2.0, 10.0)),
    ),
}


@dataclass(frozen=True, slots=True)
class OctantAxisReading:
    """Single spoke on the 8-axis unified 0..100 macro stress ring."""

    key: OctantAxisKey
    quadrant: OctantQuadrant
    label_zh: str
    raw_value: float | None
    raw_unit: str
    stress_score: float | None
    prev_stress_score: float | None
    delta_score: float | None
    band: OctantBand
    explainer_zh: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "quadrant": self.quadrant,
            "label_zh": self.label_zh,
            "raw_value": self.raw_value,
            "raw_unit": self.raw_unit,
            "stress_score": self.stress_score,
            "prev_stress_score": self.prev_stress_score,
            "delta_score": self.delta_score,
            "band": self.band,
            "explainer_zh": self.explainer_zh,
        }


@dataclass(frozen=True, slots=True)
class OctantSingleAxisBreach:
    """Single axis that individually crossed the high-stress threshold (`>= 75.0`)."""

    key: OctantAxisKey
    label_zh: str
    stress_score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label_zh": self.label_zh,
            "stress_score": self.stress_score,
        }


@dataclass(frozen=True, slots=True)
class OctantTelemetryResult:
    """Complete 8-axis macro stress ring telemetry with 1M shift attribution."""

    axes: tuple[OctantAxisReading, ...]
    composite_stress_score: float | None
    composite_band: OctantBand
    composite_regime_zh: str
    most_worsened_axis: OctantAxisKey | None
    most_improved_axis: OctantAxisKey | None
    available_axes: int
    single_axis_breaches: tuple[OctantSingleAxisBreach, ...] = ()
    has_single_axis_breach: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "axes": [ax.to_dict() for ax in self.axes],
            "composite_stress_score": self.composite_stress_score,
            "composite_band": self.composite_band,
            "composite_regime_zh": self.composite_regime_zh,
            "most_worsened_axis": self.most_worsened_axis,
            "most_improved_axis": self.most_improved_axis,
            "available_axes": self.available_axes,
            "single_axis_breaches": [b.to_dict() for b in self.single_axis_breaches],
            "has_single_axis_breach": self.has_single_axis_breach,
        }


def _piecewise_linear_stress(
    value: float | None,
    anchors: Sequence[tuple[float, float]],
) -> float | None:
    """Interpolate `value` onto clamped `[0.0, 100.0]` using monotonically sorted x-anchors."""
    if value is None:
        return None
    else:
        pass
    if value <= anchors[0][0]:
        return round(max(0.0, min(100.0, anchors[0][1])), 1)
    elif value >= anchors[-1][0]:
        return round(max(0.0, min(100.0, anchors[-1][1])), 1)
    else:
        pass
    for idx in range(len(anchors) - 1):
        x0, y0 = anchors[idx]
        x1, y1 = anchors[idx + 1]
        if x0 <= value <= x1:
            span = x1 - x0
            frac = (value - x0) / span if span > 0.0 else 0.0
            score = y0 + frac * (y1 - y0)
            return round(max(0.0, min(100.0, score)), 1)
        else:
            pass
    return round(max(0.0, min(100.0, anchors[-1][1])), 1)


def _octant_band(stress_score: float | None) -> OctantBand:
    if stress_score is None:
        return "unknown"
    elif stress_score >= 75.0:
        return "high"
    elif stress_score >= 45.0:
        return "alert"
    else:
        return "normal"


def _format_octant_raw(spec: _OctantAxisSpec, val: float) -> str:
    if spec.key in ("trend_spx", "real10y_chg63d", "usdjpy_carry", "sofr_iorb"):
        return f"{val:+.2f}{spec.raw_unit}"
    elif spec.key == "vix_term":
        return f"{val:.3f}{spec.raw_unit}"
    elif spec.key == "breadth_ma50":
        return f"{val:.1f}{spec.raw_unit}"
    else:
        return f"{val:.2f}{spec.raw_unit}"


def _build_octant_explainer(
    spec: _OctantAxisSpec,
    raw_value: float | None,
    stress_score: float | None,
    band: OctantBand,
    delta_score: float | None,
) -> str:
    if raw_value is None or stress_score is None:
        return f"{spec.label_zh}读数暂缺，不作补零或插值。"
    else:
        pass
    band_zh = {
        "normal": "常态绿区",
        "alert": "警戒琥珀区",
        "high": "高压玫红区",
        "unknown": "暂缺",
    }[band]
    raw_txt = _format_octant_raw(spec, raw_value)
    if delta_score is None:
        return f"{spec.label_zh}当前 {raw_txt}，对应压力分 {stress_score:.1f}（{band_zh}）。"
    elif delta_score > 0.0:
        return (
            f"{spec.label_zh}当前 {raw_txt}，压力分 {stress_score:.1f}（{band_zh}，"
            f"较 1 月前抬升 {delta_score:+.1f}）。"
        )
    elif delta_score < 0.0:
        return (
            f"{spec.label_zh}当前 {raw_txt}，压力分 {stress_score:.1f}（{band_zh}，"
            f"较 1 月前缓和 {delta_score:+.1f}）。"
        )
    else:
        return (
            f"{spec.label_zh}当前 {raw_txt}，压力分 {stress_score:.1f}"
            f"（{band_zh}，较 1 月前持平）。"
        )


def compute_octant_telemetry(
    axes_now: Mapping[str, float | None],
    axes_prev_1m: Mapping[str, float | None] | None = None,
) -> OctantTelemetryResult:
    """Map 8 canonical macro axes onto a unified `0..100` stress ring (`None` stays `None`)."""
    out_axes: list[OctantAxisReading] = []
    valid_scores: list[float] = []
    breach_items: list[OctantSingleAxisBreach] = []
    alert_labels: list[str] = []

    most_worsened_axis: OctantAxisKey | None = None
    max_delta = 0.0
    most_improved_axis: OctantAxisKey | None = None
    min_delta = 0.0

    for key in OCTANT_AXIS_ORDER:
        spec = _OCTANT_SPECS[key]
        raw_now = _finite(axes_now.get(key))
        score_now = _piecewise_linear_stress(raw_now, spec.anchors)
        raw_prev = _finite(axes_prev_1m.get(key)) if axes_prev_1m is not None else None
        score_prev = _piecewise_linear_stress(raw_prev, spec.anchors)
        delta_score = (
            round(score_now - score_prev, 1)
            if (score_now is not None and score_prev is not None)
            else None
        )
        band = _octant_band(score_now)
        explainer = _build_octant_explainer(spec, raw_now, score_now, band, delta_score)

        if score_now is not None:
            valid_scores.append(score_now)
        else:
            pass
        if band == "high" and score_now is not None:
            breach_items.append(
                OctantSingleAxisBreach(
                    key=key,
                    label_zh=spec.label_zh,
                    stress_score=score_now,
                )
            )
        elif band == "alert":
            alert_labels.append(spec.label_zh)
        else:
            pass

        if delta_score is not None:
            if delta_score > max_delta:
                max_delta = delta_score
                most_worsened_axis = key
            else:
                pass
            if delta_score < min_delta:
                min_delta = delta_score
                most_improved_axis = key
            else:
                pass
        else:
            pass

        out_axes.append(
            OctantAxisReading(
                key=key,
                quadrant=spec.quadrant,
                label_zh=spec.label_zh,
                raw_value=_round_or_none(raw_now, 4),
                raw_unit=spec.raw_unit,
                stress_score=score_now,
                prev_stress_score=score_prev,
                delta_score=delta_score,
                band=band,
                explainer_zh=explainer,
            )
        )

    breach_items.sort(key=lambda b: (-b.stress_score, b.key))
    single_axis_breaches = tuple(breach_items)
    has_single_axis_breach = len(single_axis_breaches) > 0

    available_axes = len(valid_scores)
    composite_score = round(sum(valid_scores) / available_axes, 1) if available_axes > 0 else None
    composite_band: OctantBand = _octant_band(composite_score)

    if composite_band == "unknown" or composite_score is None:
        composite_regime_zh = "八维遥测数据暂缺"
    elif composite_band == "high":
        if len(single_axis_breaches) >= 2:
            composite_regime_zh = (
                f"多指标同步高压（{len(single_axis_breaches)} 项高压 / {len(alert_labels)} 项警戒）"
            )
        else:
            composite_regime_zh = f"多指标同步高压（综合压力 {composite_score:.1f}）"
    elif composite_band == "alert":
        if len(single_axis_breaches) == 1:
            composite_regime_zh = "多项指标警戒（单轴超阈）"
        elif len(single_axis_breaches) >= 2:
            composite_regime_zh = f"多项指标警戒（{len(single_axis_breaches)} 项单轴超阈）"
        elif len(alert_labels) >= 3:
            composite_regime_zh = f"多项指标进入警戒区（{len(alert_labels)} 项警戒）"
        elif len(alert_labels) >= 1:
            composite_regime_zh = f"局部警戒观察（{' / '.join(alert_labels[:2])}）"
        else:
            composite_regime_zh = "多项指标进入警戒区"
    else:
        if has_single_axis_breach:
            composite_regime_zh = f"宏观压力平稳（单轴超阈：{single_axis_breaches[0].label_zh}）"
        elif len(alert_labels) >= 1:
            composite_regime_zh = f"宏观压力平稳（局部警戒：{' / '.join(alert_labels[:2])}）"
        else:
            composite_regime_zh = "宏观压力平稳（8项常态）"

    return OctantTelemetryResult(
        axes=tuple(out_axes),
        composite_stress_score=composite_score,
        composite_band=composite_band,
        composite_regime_zh=composite_regime_zh,
        most_worsened_axis=most_worsened_axis,
        most_improved_axis=most_improved_axis,
        available_axes=available_axes,
        single_axis_breaches=single_axis_breaches,
        has_single_axis_breach=has_single_axis_breach,
    )
