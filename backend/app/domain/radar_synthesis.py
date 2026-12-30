"""Deterministic pure-Python Radar Daily Posture Synthesis Engine (`radar-synthesis-v1.0`).

Strictly pure domain layer:
- Imports ONLY stdlib + `app.domain.events.FORBIDDEN_PROMPT_WORDS`.
- Zero I/O, zero SQLite, zero FastAPI/Pydantic, zero LLM, zero NumPy/SciPy, `BARE_IF_LIMIT = 0`.
- Produces a deterministic Chinese Daily Posture Verdict (`offensive | balanced | cautious |
  defensive`), 1 concise human headline, 2-4 factual bullet drivers, and an optional Risk /
  Bottom-Fishing Warning Pattern callout banner — strictly verified to contain ZERO
  imperative trading words from `events.FORBIDDEN_PROMPT_WORDS`.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from app.domain.series_core import FORBIDDEN_PROMPT_WORDS

SYNTHESIS_VERSION = "radar-synthesis-v1.0"

PillarState = Literal["normal", "alert", "high", "unknown"]
FundingState = Literal["ample", "tightening", "stressed", "unknown"]
WarningEventKind = Literal["risk_warning", "bottom_fishing", "neutral"]
PostureCode = Literal["offensive", "balanced", "cautious", "defensive"]
WarningBannerKind = Literal["risk_warning", "bottom_fishing", "mixed"]

VALID_PILLAR_STATES: frozenset[str] = frozenset({"normal", "alert", "high", "unknown"})
VALID_FUNDING_STATES: frozenset[str] = frozenset({"ample", "tightening", "stressed", "unknown"})
VALID_WARNING_KINDS: frozenset[str] = frozenset({"risk_warning", "bottom_fishing", "neutral"})

POSTURE_LABELS: Mapping[PostureCode, str] = {
    "offensive": "环境偏顺风",
    "balanced": "常态均衡",
    "cautious": "谨慎防御",
    "defensive": "高压防守区间",
}

_PILLAR_NAMES_ZH: Mapping[str, str] = {
    "trend": "趋势",
    "vol": "波动",
    "credit": "信用",
    "rates": "利率",
}

_PILLAR_STATE_ZH: Mapping[PillarState, str] = {
    "normal": "平稳",
    "alert": "警戒",
    "high": "高压",
    "unknown": "暂缺",
}

_FUNDING_STATE_ZH: Mapping[FundingState, str] = {
    "ample": "充裕",
    "tightening": "趋紧",
    "stressed": "紧张承压",
    "unknown": "暂缺",
}

_PILLAR_KEY_ALIASES: Mapping[str, str] = {
    "trend": "trend",
    "trend_breadth": "trend",
    "vol": "vol",
    "volatility": "vol",
    "vol_tail": "vol",
    "credit": "credit",
    "credit_funding": "credit",
    "rates": "rates",
    "rates_carry": "rates",
}

_FORBIDDEN_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(re.escape(word), flags=re.IGNORECASE) for word in FORBIDDEN_PROMPT_WORDS
)
_WHITESPACE_RE = re.compile(r"\s+")


# ---------------------------------------------------------------------------
# Input / Output Frozen Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MacroPillarsInput:
    """Four-pillar macro state snapshot plus regime label and funding plumbing state."""

    trend: PillarState = "unknown"
    vol: PillarState = "unknown"
    credit: PillarState = "unknown"
    rates: PillarState = "unknown"
    regime_label: str | None = None
    funding_state: FundingState = "unknown"

    @classmethod
    def from_pillar_map(
        cls,
        pillars: Mapping[str, str],
        *,
        regime_label: str | None = None,
        funding_state: str = "unknown",
    ) -> MacroPillarsInput:
        """Build `MacroPillarsInput` from either short keys (`trend/vol/credit/rates`) or
        `market.FourPillarsSnapshot` keys (`trend_breadth/vol_tail/credit_funding/rates_carry`).
        """
        resolved: dict[str, PillarState] = {
            "trend": "unknown",
            "vol": "unknown",
            "credit": "unknown",
            "rates": "unknown",
        }
        for raw_key, raw_state in pillars.items():
            canonical = _PILLAR_KEY_ALIASES.get(str(raw_key).strip().lower())
            if canonical is None:
                continue
            else:
                pass
            st = str(raw_state).strip().lower()
            if st in VALID_PILLAR_STATES:
                resolved[canonical] = st  # type: ignore[assignment]
            else:
                resolved[canonical] = "unknown"

        fs_clean = str(funding_state).strip().lower() if funding_state else "unknown"
        safe_fs: FundingState = (
            fs_clean  # type: ignore[assignment]
            if fs_clean in VALID_FUNDING_STATES
            else "unknown"
        )
        return cls(
            trend=resolved["trend"],
            vol=resolved["vol"],
            credit=resolved["credit"],
            rates=resolved["rates"],
            regime_label=regime_label,
            funding_state=safe_fs,
        )


@dataclass(frozen=True)
class WarningEventInput:
    """Triggered Risk / Bottom-Fishing Warning Pattern event with historical 21d/63d stats."""

    key: str
    name: str
    kind: WarningEventKind = "neutral"
    target_symbol: str = "SPX"
    horizon_21d_median_return_pct: float | None = None
    horizon_21d_median_drawdown_pct: float | None = None
    horizon_63d_median_return_pct: float | None = None
    horizon_63d_median_drawdown_pct: float | None = None
    prompt: str | None = None


@dataclass(frozen=True)
class MacroCatalystInput:
    """Structured GrokBot news brief summary (`scope == 'macro'` eligible for radar synthesis)."""

    title: str
    summary: str
    scope: str = "macro"
    sentiment: int = 0
    importance: int = 1
    pillar: str | None = None
    published_at: str | None = None


@dataclass(frozen=True)
class WarningBanner:
    """Optional Risk / Bottom-Fishing Warning Pattern callout displayed at top of `/radar`."""

    kind: WarningBannerKind
    title: str
    detail: str
    event_keys: tuple[str, ...]
    count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "title": self.title,
            "detail": self.detail,
            "event_keys": list(self.event_keys),
            "count": self.count,
        }


@dataclass(frozen=True)
class RadarSynthesisResult:
    """Deterministic Chinese Daily Posture Verdict for the War-Room Radar cockpit."""

    version: str
    posture_code: PostureCode
    posture_label: str
    headline: str
    drivers: tuple[str, ...]
    warning_banner: WarningBanner | None
    stress_score: int
    n_risk_warnings: int
    n_bottom_fishing: int
    combined_exposure_pct: float | None
    exposure_delta_pp: float | None
    watchlist_alert_count: int
    macro_catalyst_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "posture_code": self.posture_code,
            "posture_label": self.posture_label,
            "headline": self.headline,
            "drivers": list(self.drivers),
            "warning_banner": (
                self.warning_banner.to_dict() if self.warning_banner is not None else None
            ),
            "stress_score": self.stress_score,
            "n_risk_warnings": self.n_risk_warnings,
            "n_bottom_fishing": self.n_bottom_fishing,
            "combined_exposure_pct": self.combined_exposure_pct,
            "exposure_delta_pp": self.exposure_delta_pp,
            "watchlist_alert_count": self.watchlist_alert_count,
            "macro_catalyst_count": self.macro_catalyst_count,
        }


# ---------------------------------------------------------------------------
# Text Sanitization & Forbidden-Word Enforcement
# ---------------------------------------------------------------------------


def _finite_float_or_none(val: float | int | None) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    else:
        fval = float(val)
        return fval if math.isfinite(fval) else None


def _sanitize_untrusted_text(raw: str | None, *, max_len: int = 80) -> str:
    """Clean whitespace, strip forbidden imperative words, and clamp length safely."""
    if not raw or not isinstance(raw, str):
        return ""
    else:
        pass
    cleaned = _WHITESPACE_RE.sub(" ", raw).strip()
    for pat in _FORBIDDEN_PATTERNS:
        cleaned = pat.sub("", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" ·—-:,;，。；：")
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    else:
        return cleaned


def contains_forbidden_prompt_word(text: str) -> str | None:
    """Return the first matched forbidden word from `FORBIDDEN_PROMPT_WORDS`, or `None`."""
    lowered = text.lower()
    for word in FORBIDDEN_PROMPT_WORDS:
        if word.lower() in lowered:
            return word
        else:
            pass
    return None


def _assert_clean_verdict_texts(
    headline: str,
    drivers: Sequence[str],
    warning_banner: WarningBanner | None,
) -> None:
    """Fail-closed internal guard ensuring zero forbidden trade directives ever leave synthesis."""
    fields: list[tuple[str, str]] = [("headline", headline)]
    for idx, drv in enumerate(drivers):
        fields.append((f"drivers[{idx}]", drv))
    if warning_banner is not None:
        fields.append(("warning_banner.title", warning_banner.title))
        fields.append(("warning_banner.detail", warning_banner.detail))
    else:
        pass
    for label, text in fields:
        hit = contains_forbidden_prompt_word(text)
        if hit is not None:
            raise ValueError(f"Radar synthesis output `{label}` matched forbidden word: {hit!r}")
        else:
            pass


# ---------------------------------------------------------------------------
# Deterministic Posture, Banner & Driver Builders
# ---------------------------------------------------------------------------


def _normalize_pillar_state(raw: str) -> PillarState:
    cleaned = str(raw).strip().lower()
    if cleaned in VALID_PILLAR_STATES:
        return cleaned  # type: ignore[return-value]
    else:
        return "unknown"


def _normalize_funding_state(raw: str) -> FundingState:
    cleaned = str(raw).strip().lower()
    if cleaned in VALID_FUNDING_STATES:
        return cleaned  # type: ignore[return-value]
    else:
        return "unknown"


def _normalize_warning_kind(raw: str) -> WarningEventKind:
    cleaned = str(raw).strip().lower()
    if cleaned in VALID_WARNING_KINDS:
        return cleaned  # type: ignore[return-value]
    else:
        return "neutral"


def _format_event_horizon_stats(ev_item: WarningEventInput) -> str:
    """Format available 21d/63d historical median return & drawdown stats (no zero-fill)."""
    parts: list[str] = []
    r21 = _finite_float_or_none(ev_item.horizon_21d_median_return_pct)
    d21 = _finite_float_or_none(ev_item.horizon_21d_median_drawdown_pct)
    if r21 is not None and d21 is not None:
        parts.append(f"21D 中位收益 {r21:+.1f}% / 中位回撤 {d21:.1f}%")
    elif r21 is not None:
        parts.append(f"21D 中位收益 {r21:+.1f}%")
    elif d21 is not None:
        parts.append(f"21D 中位回撤 {d21:.1f}%")
    else:
        pass

    r63 = _finite_float_or_none(ev_item.horizon_63d_median_return_pct)
    d63 = _finite_float_or_none(ev_item.horizon_63d_median_drawdown_pct)
    if r63 is not None and d63 is not None:
        parts.append(f"63D 中位收益 {r63:+.1f}% / 中位回撤 {d63:.1f}%")
    elif r63 is not None:
        parts.append(f"63D 中位收益 {r63:+.1f}%")
    elif d63 is not None:
        parts.append(f"63D 中位回撤 {d63:.1f}%")
    else:
        pass

    return "；".join(parts)


def _build_warning_banner(
    risk_events: Sequence[WarningEventInput],
    bottom_events: Sequence[WarningEventInput],
) -> WarningBanner | None:
    """Construct optional Risk / Bottom-Fishing Pattern callout banner."""
    if not risk_events and not bottom_events:
        return None
    else:
        pass

    if risk_events and not bottom_events:
        lead = risk_events[0]
        lead_name = (
            _sanitize_untrusted_text(lead.name, max_len=36)
            or _sanitize_untrusted_text(lead.key, max_len=36)
            or "风险模式"
        )
        stats_str = _format_event_horizon_stats(lead)
        if len(risk_events) == 1:
            prefix = f"风险预警模式「{lead_name}」已触发"
        else:
            prefix = f"共 {len(risk_events)} 项风险预警模式触发（主预警：{lead_name}）"
        detail = (
            f"{prefix}；历史统计：{stats_str}。" if stats_str else f"{prefix}，需留意尾部波动放大。"
        )
        return WarningBanner(
            kind="risk_warning",
            title=f"风险预警模式触发（{len(risk_events)} 项）",
            detail=detail,
            event_keys=tuple(e.key for e in risk_events),
            count=len(risk_events),
        )
    elif bottom_events and not risk_events:
        lead = bottom_events[0]
        lead_name = (
            _sanitize_untrusted_text(lead.name, max_len=36)
            or _sanitize_untrusted_text(lead.key, max_len=36)
            or "低位模式"
        )
        stats_str = _format_event_horizon_stats(lead)
        if len(bottom_events) == 1:
            prefix = f"历史低位特征模式「{lead_name}」已触发"
        else:
            prefix = f"共 {len(bottom_events)} 项历史低位特征模式触发（代表：{lead_name}）"
        detail = (
            f"{prefix}；历史统计：{stats_str}（仅作客观赔率参考）。"
            if stats_str
            else f"{prefix}（仅作客观历史统计参考）。"
        )
        return WarningBanner(
            kind="bottom_fishing",
            title=f"历史底部特征模式触发（{len(bottom_events)} 项）",
            detail=detail,
            event_keys=tuple(e.key for e in bottom_events),
            count=len(bottom_events),
        )
    else:
        r_lead = risk_events[0]
        b_lead = bottom_events[0]
        r_name = (
            _sanitize_untrusted_text(r_lead.name, max_len=28)
            or _sanitize_untrusted_text(r_lead.key, max_len=28)
            or "风险模式"
        )
        b_name = (
            _sanitize_untrusted_text(b_lead.name, max_len=28)
            or _sanitize_untrusted_text(b_lead.key, max_len=28)
            or "低位模式"
        )
        r_stats = _format_event_horizon_stats(r_lead)
        b_stats = _format_event_horizon_stats(b_lead)
        r_part = f"风险模式「{r_name}」（{r_stats}）" if r_stats else f"风险模式「{r_name}」"
        b_part = f"低位模式「{b_name}」（{b_stats}）" if b_stats else f"低位模式「{b_name}」"
        return WarningBanner(
            kind="mixed",
            title=f"风险预警（{len(risk_events)}）与底部特征（{len(bottom_events)}）并存",
            detail=f"{r_part}与{b_part}同步出现，短期波动与中期赔率特征分化。",
            event_keys=tuple(e.key for e in (*risk_events, *bottom_events)),
            count=len(risk_events) + len(bottom_events),
        )


def _derive_regime_summary(
    pillar_states: Mapping[str, PillarState],
    raw_regime_label: str | None,
) -> str:
    cleaned = _sanitize_untrusted_text(raw_regime_label, max_len=40)
    if cleaned:
        return cleaned
    else:
        pass
    highs = [_PILLAR_NAMES_ZH[k] for k, st in pillar_states.items() if st == "high"]
    alerts = [_PILLAR_NAMES_ZH[k] for k, st in pillar_states.items() if st == "alert"]
    known = [st for st in pillar_states.values() if st != "unknown"]
    if not known:
        return "支柱数据暂缺"
    elif len(highs) >= 2:
        return f"多支柱高压（{'/'.join(highs)}）"
    elif highs:
        return f"{highs[0]}支柱高压"
    elif alerts:
        return f"局部警戒（{'/'.join(alerts)}）"
    else:
        return "四支柱平稳"


def _build_headline(
    *,
    posture_code: PostureCode,
    regime_text: str,
    n_known_pillars: int,
    combined_exposure_pct: float | None,
    n_risk_warnings: int,
    n_bottom_fishing: int,
) -> str:
    if posture_code == "offensive":
        if combined_exposure_pct is not None:
            return (
                f"宏观四支柱与资金面保持平稳，组合目标敞口处于 {combined_exposure_pct:.0f}%，"
                "整体环境偏积极。"
            )
        else:
            return "宏观四支柱与资金面保持平稳，无风险预警触发，当前环境偏积极。"
    elif posture_code == "defensive":
        if n_bottom_fishing > 0:
            return (
                f"宏观呈现高压承压态势（{regime_text}），同步伴随 {n_bottom_fishing} 项低位特征，"
                "当前处于高压防守区间。"
            )
        else:
            return f"多维度风险压力共振（{regime_text}），尾部波动显著抬升，当前处于高压防守区间。"
    elif posture_code == "cautious":
        if n_risk_warnings > 0:
            return (
                f"宏观呈「{regime_text}」且触发 {n_risk_warnings} 项风险预警模式，"
                "整体处于谨慎防御状态。"
            )
        else:
            return f"宏观出现局部承压信号（{regime_text}），风险特征抬升，当前处于谨慎防御状态。"
    else:
        if n_known_pillars == 0:
            return "宏观支柱读数暂缺，整体维持常态观察状态，待最新数据同步后复核。"
        elif combined_exposure_pct is not None:
            return (
                f"宏观处于常态均衡区间（{regime_text}），目标敞口 {combined_exposure_pct:.0f}%，"
                "风险与趋势结构相对平衡。"
            )
        else:
            return f"宏观处于常态均衡区间（{regime_text}），暂未出现系统性失衡信号。"


def _build_macro_driver(
    pillar_states: Mapping[str, PillarState],
    regime_text: str,
    funding_state: FundingState,
) -> str:
    pillar_parts = [
        f"{_PILLAR_NAMES_ZH[k]}{_PILLAR_STATE_ZH[pillar_states[k]]}"
        for k in ("trend", "vol", "credit", "rates")
    ]
    return (
        f"宏观四支柱（{regime_text}）：{' · '.join(pillar_parts)}；"
        f"资金面{_FUNDING_STATE_ZH[funding_state]}。"
    )


def _build_warning_driver(
    risk_events: Sequence[WarningEventInput],
    bottom_events: Sequence[WarningEventInput],
) -> str | None:
    if not risk_events and not bottom_events:
        return None
    else:
        pass
    segments: list[str] = []
    if risk_events:
        names = "、".join(
            (
                _sanitize_untrusted_text(e.name, max_len=24)
                or _sanitize_untrusted_text(e.key, max_len=24)
                or "风险模式"
            )
            for e in risk_events[:2]
        )
        lead_stats = _format_event_horizon_stats(risk_events[0])
        if lead_stats:
            segments.append(f"风险预警 {len(risk_events)} 项（{names}；{lead_stats}）")
        else:
            segments.append(f"风险预警 {len(risk_events)} 项（{names}）")
    else:
        pass
    if bottom_events:
        names = "、".join(
            (
                _sanitize_untrusted_text(e.name, max_len=24)
                or _sanitize_untrusted_text(e.key, max_len=24)
                or "低位模式"
            )
            for e in bottom_events[:2]
        )
        lead_stats = _format_event_horizon_stats(bottom_events[0])
        if lead_stats:
            segments.append(f"底部特征 {len(bottom_events)} 项（{names}；{lead_stats}）")
        else:
            segments.append(f"底部特征 {len(bottom_events)} 项（{names}）")
    else:
        pass
    return "历史模式信号：" + "；".join(segments) + "。"


def _build_exposure_driver(
    combined_exposure_pct: float | None,
    exposure_delta_pp: float | None,
) -> str | None:
    if combined_exposure_pct is None:
        return None
    else:
        pass
    if exposure_delta_pp is not None:
        if abs(exposure_delta_pp) < 0.05:
            return f"已晋升策略组合目标敞口 {combined_exposure_pct:.1f}%（较前一日持平）。"
        else:
            return (
                f"已晋升策略组合目标敞口 {combined_exposure_pct:.1f}%"
                f"（较前一日变动 {exposure_delta_pp:+.1f} pp）。"
            )
    else:
        return f"已晋升策略组合目标敞口 {combined_exposure_pct:.1f}%。"


def _build_catalyst_driver(
    macro_catalysts: Sequence[MacroCatalystInput],
    *,
    watchlist_alert_count: int = 0,
    append_watchlist: bool = False,
) -> str | None:
    if not macro_catalysts:
        return None
    else:
        pass
    top = macro_catalysts[0]
    top_title = _sanitize_untrusted_text(top.title, max_len=44) or _sanitize_untrusted_text(
        top.summary, max_len=44
    )
    neg_cnt = sum(1 for c in macro_catalysts if c.sentiment < 0)
    pos_cnt = sum(1 for c in macro_catalysts if c.sentiment > 0)
    if neg_cnt > pos_cnt:
        tone = "偏谨慎"
    elif pos_cnt > neg_cnt:
        tone = "偏正面"
    else:
        tone = "中性分化"

    if top_title:
        base = f"近 72h 宏观催化 {len(macro_catalysts)} 条（情绪{tone}），焦点：{top_title}"
    else:
        base = f"近 72h 宏观催化 {len(macro_catalysts)} 条（情绪{tone}）"

    if append_watchlist and watchlist_alert_count > 0:
        return f"{base}；观察池触发 {watchlist_alert_count} 项条件提醒。"
    else:
        return f"{base}。"


# ---------------------------------------------------------------------------
# Main Public Entry Point
# ---------------------------------------------------------------------------


def synthesize_radar_posture(
    *,
    macro_pillars: MacroPillarsInput,
    warning_events: Sequence[WarningEventInput] = (),
    combined_exposure_pct: float | None = None,
    prev_exposure_pct: float | None = None,
    macro_catalysts: Sequence[MacroCatalystInput] = (),
    watchlist_alert_count: int = 0,
) -> RadarSynthesisResult:
    """Deterministically synthesize the Chinese Daily Posture Verdict for `/radar`.

    Degrades cleanly when `combined_exposure_pct is None` (0 promoted strategies),
    `macro_catalysts == []`, or any macro pillar is `'unknown'`. Guaranteed free of
    all `domain/events.py::FORBIDDEN_PROMPT_WORDS`.
    """
    pillar_states: dict[str, PillarState] = {
        "trend": _normalize_pillar_state(macro_pillars.trend),
        "vol": _normalize_pillar_state(macro_pillars.vol),
        "credit": _normalize_pillar_state(macro_pillars.credit),
        "rates": _normalize_pillar_state(macro_pillars.rates),
    }
    funding_state = _normalize_funding_state(macro_pillars.funding_state)

    clean_exp = _finite_float_or_none(combined_exposure_pct)
    if clean_exp is not None:
        clean_exp = max(0.0, min(200.0, clean_exp))
    else:
        pass
    clean_prev_exp = _finite_float_or_none(prev_exposure_pct)
    if clean_prev_exp is not None:
        clean_prev_exp = max(0.0, min(200.0, clean_prev_exp))
    else:
        pass
    exp_delta_pp = (
        round(clean_exp - clean_prev_exp, 2)
        if (clean_exp is not None and clean_prev_exp is not None)
        else None
    )

    safe_wl_alerts = (
        max(0, int(watchlist_alert_count)) if not isinstance(watchlist_alert_count, bool) else 0
    )

    # Classify triggered warning events deterministically.
    risk_events: list[WarningEventInput] = []
    bottom_events: list[WarningEventInput] = []
    for ev_item in warning_events:
        kind = _normalize_warning_kind(ev_item.kind)
        if kind == "risk_warning":
            risk_events.append(ev_item)
        elif kind == "bottom_fishing":
            bottom_events.append(ev_item)
        else:
            pass

    # Strictly retain `scope == 'macro'` catalysts and rank deterministically.
    macro_only: list[MacroCatalystInput] = []
    for cat in macro_catalysts:
        if str(cat.scope).strip().lower() == "macro":
            macro_only.append(cat)
        else:
            pass
    macro_only.sort(
        key=lambda c: (
            -int(c.importance),
            -abs(int(c.sentiment)),
            str(c.published_at or ""),
            str(c.title),
        )
    )

    # Stress score calculation (purely deterministic, transparent integer weights).
    n_high = sum(1 for st in pillar_states.values() if st == "high")
    n_alert = sum(1 for st in pillar_states.values() if st == "alert")
    n_known = sum(1 for st in pillar_states.values() if st != "unknown")

    stress_score = n_high * 3 + n_alert
    if funding_state == "stressed":
        stress_score += 2
    elif funding_state == "tightening":
        stress_score += 1
    else:
        pass

    stress_score += min(4, len(risk_events) * 2)

    neg_high_imp = sum(1 for c in macro_only if int(c.importance) >= 2 and int(c.sentiment) < 0)
    stress_score += min(2, neg_high_imp)

    if clean_exp is not None:
        if clean_exp <= 30.0:
            stress_score += 2
        elif clean_exp <= 50.0:
            stress_score += 1
        else:
            pass
    else:
        pass

    # Map to the 4 canonical posture regimes.
    credit_systemic = pillar_states["credit"] == "high" and (
        funding_state == "stressed" or n_alert >= 1 or len(risk_events) >= 1
    )
    if n_high >= 2 or credit_systemic or stress_score >= 7:
        posture_code: PostureCode = "defensive"
    elif (
        n_high >= 1
        or funding_state == "stressed"
        or len(risk_events) >= 1
        or n_alert >= 2
        or stress_score >= 3
    ):
        posture_code = "cautious"
    elif (
        n_known >= 3
        and n_high == 0
        and n_alert == 0
        and funding_state in ("ample", "unknown")
        and len(risk_events) == 0
        and neg_high_imp == 0
        and (clean_exp is None or clean_exp >= 65.0)
    ):
        posture_code = "offensive"
    else:
        posture_code = "balanced"

    posture_label = POSTURE_LABELS[posture_code]
    regime_text = _derive_regime_summary(pillar_states, macro_pillars.regime_label)
    warning_banner = _build_warning_banner(risk_events, bottom_events)
    headline = _build_headline(
        posture_code=posture_code,
        regime_text=regime_text,
        n_known_pillars=n_known,
        combined_exposure_pct=clean_exp,
        n_risk_warnings=len(risk_events),
        n_bottom_fishing=len(bottom_events),
    )

    # Assemble 2-4 crisp bullet facts covering all active signal dimensions.
    drivers: list[str] = [_build_macro_driver(pillar_states, regime_text, funding_state)]
    warn_driver = _build_warning_driver(risk_events, bottom_events)
    exp_driver = _build_exposure_driver(clean_exp, exp_delta_pp)
    has_catalysts = len(macro_only) > 0
    has_wl = safe_wl_alerts > 0

    if warn_driver is not None:
        drivers.append(warn_driver)
    else:
        pass
    if exp_driver is not None:
        drivers.append(exp_driver)
    else:
        pass

    # Ensure total bullets remain strictly within 2..4 without dropping watchlist alerts.
    remaining_slots = 4 - len(drivers)
    if has_catalysts and has_wl and remaining_slots == 1:
        cat_combined = _build_catalyst_driver(
            macro_only,
            watchlist_alert_count=safe_wl_alerts,
            append_watchlist=True,
        )
        if cat_combined is not None:
            drivers.append(cat_combined)
        else:
            pass
    else:
        if has_catalysts and len(drivers) < 4:
            cat_drv = _build_catalyst_driver(macro_only)
            if cat_drv is not None:
                drivers.append(cat_drv)
            else:
                pass
        else:
            pass
        if has_wl and len(drivers) < 4:
            drivers.append(f"观察池触发 {safe_wl_alerts} 项计划/持仓监控条件提醒，待逐项核对。")
        else:
            pass

    if len(drivers) < 2:
        if clean_exp is None:
            drivers.append("当前尚无已晋升实盘策略，态势判定仅依据宏观支柱与历史模式客观读数。")
        else:
            drivers.append("近 72h 无新增高权重宏观冲击，观察池暂无触发条件提醒。")
    else:
        pass

    drivers_tuple = tuple(drivers[:4])
    _assert_clean_verdict_texts(headline, drivers_tuple, warning_banner)

    return RadarSynthesisResult(
        version=SYNTHESIS_VERSION,
        posture_code=posture_code,
        posture_label=posture_label,
        headline=headline,
        drivers=drivers_tuple,
        warning_banner=warning_banner,
        stress_score=stress_score,
        n_risk_warnings=len(risk_events),
        n_bottom_fishing=len(bottom_events),
        combined_exposure_pct=clean_exp,
        exposure_delta_pp=exp_delta_pp,
        watchlist_alert_count=safe_wl_alerts,
        macro_catalyst_count=len(macro_only),
    )


__all__ = [
    "POSTURE_LABELS",
    "SYNTHESIS_VERSION",
    "VALID_FUNDING_STATES",
    "VALID_PILLAR_STATES",
    "VALID_WARNING_KINDS",
    "FundingState",
    "MacroCatalystInput",
    "MacroPillarsInput",
    "PillarState",
    "PostureCode",
    "RadarSynthesisResult",
    "WarningBanner",
    "WarningBannerKind",
    "WarningEventInput",
    "WarningEventKind",
    "contains_forbidden_prompt_word",
    "synthesize_radar_posture",
]
