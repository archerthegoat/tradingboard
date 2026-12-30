"""Valuation Research Dossier (`dossier/1`) pure-domain validation & live evaluation engine.

Strictly pure Python: zero I/O, zero pandas/numpy, zero Pydantic, zero lookahead.
Published dossiers store structured fundamental research conclusions (valuation target
price != personal order/price ladder). Personal position/cost/order fields and phrases
are hard-rejected at validation time.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any, Literal
from urllib.parse import urlparse

from app.domain import valuation as v
from app.domain.series_core import FORBIDDEN_PROMPT_WORDS

DOSSIER_VERSION = "v1.0"
SCHEMA_VERSION = "dossier/1"
MAX_DOSSIER_BYTES = 64 * 1024
MAX_REVIEW_HORIZON_DAYS = 180
DEFAULT_PRICE_DRIFT_REVIEW_PCT = 25.0
DEFAULT_STALE_DAYS = 180
PROBABILITY_SUM_TOLERANCE = 0.001
DECLARED_MISMATCH_WARN_PCT = 1.0
DEFAULT_GROUNDING_REL_TOL = 0.05
DEFAULT_GROUNDING_ABS_TOL = 0.01

SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{0,23}$")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
LOCAL_PATH_RE = re.compile(r"(/Users/|/home/|[A-Za-z]:\\|\.local/)", re.IGNORECASE)

GroundingViolationCode = Literal[
    "pit_evidence_future_date",
    "empty_evidence",
    "pillar_missing_evidence",
    "null_fact_fabricated",
    "numeric_fact_mismatch",
    "data_hash_mismatch",
]

DossierStatus = Literal["active", "superseded", "archived"]
DossierWorkflowStatus = Literal["pending_review", "active", "superseded", "archived", "rejected"]
FreshnessState = Literal["fresh", "review_due", "stale"]
TriggerEffect = Literal["rerate_up", "rerate_down", "invalidate"]
TriggerState = Literal["fired", "armed", "unknown", "review_due", "manual"]
PeerRole = Literal["direct", "adjacent", "aspirational"]
PeerMetricSource = Literal["live", "authored", "missing"]
ESTIMATE_DEPENDENT_PEER_METRICS = frozenset({"forward_pe_fy1", "forward_pe_fy2", "ev_ntm_sales"})
CatalystSkew = Literal["up", "down", "binary"]
EvidenceKind = Literal["filing", "transcript", "dataset", "article", "model"]
CapitalStructureMode = Literal["live", "pinned"]
ScenarioCase = Literal["bear", "base", "bull"]
RunwayMetric = Literal[
    "revenue_growth_pct",
    "gross_margin_pct",
    "operating_margin_pct",
    "fcf_margin_pct",
    "eps",
    "revenue",
    "capex_to_revenue_pct",
    "custom",
]
RunwayUnit = Literal["%", "$", "x", "abs"]

VALID_HORIZON_MONTHS = frozenset({12, 24, 36})
VALID_RUNWAY_METRICS = frozenset(
    {
        "revenue_growth_pct",
        "gross_margin_pct",
        "operating_margin_pct",
        "fcf_margin_pct",
        "eps",
        "revenue",
        "capex_to_revenue_pct",
        "custom",
    }
)
VALID_RUNWAY_UNITS = frozenset({"%", "$", "x", "abs"})
VALID_CATALYST_SKEWS = frozenset({"up", "down", "binary"})
VALID_SCENARIO_CASES = frozenset({"bear", "base", "bull"})
VALID_PEER_ROLES = frozenset({"direct", "adjacent", "aspirational"})
VALID_CAPITAL_MODES = frozenset({"live", "pinned"})
VALID_TRIGGER_EFFECTS = frozenset({"rerate_up", "rerate_down", "invalidate"})
VALID_EVIDENCE_KINDS = frozenset({"filing", "transcript", "dataset", "article", "model"})
VALID_NUMERIC_OPS = frozenset({"gt", "ge", "lt", "le"})
VALID_DIRECTION_OPS = frozenset({"eq", "ne"})
VALID_DIRECTIONS = frozenset({"上修", "持平", "下修"})

NUMERIC_TRIGGER_METRICS = frozenset(
    {
        "price",
        "ttm_pe",
        "forward_pe_fy1",
        "forward_pe_fy2",
        "pe_percentile_5y",
        "ev_ntm_sales",
        "ev_ebitda_ttm",
        "pb_now",
        "fcf_yield_pct",
        "gross_margin_ttm_pct",
        "revenue_yoy_pct",
        "fcf_margin_pct",
        "rule_of_40",
        "sbc_to_fcf_pct",
        "cash_runway_months",
    }
)
DIRECTION_TRIGGER_METRICS = frozenset({"eps_rev_30d_direction", "eps_rev_90d_direction"})
ALL_TRIGGER_METRICS = NUMERIC_TRIGGER_METRICS | DIRECTION_TRIGGER_METRICS

# Personal position / order terms forbidden in published research dossiers.
FORBIDDEN_POSITION_WORDS_ZH: tuple[str, ...] = (
    "持仓",
    "仓位",
    "股数",
    "成本价",
    "止损",
    "止盈",
    "建仓",
    "挂单",
    "价格梯",
    "买点价",
    "目标权重",
)
FORBIDDEN_TEXT_WORDS_ZH: tuple[str, ...] = tuple(
    dict.fromkeys((*FORBIDDEN_PROMPT_WORDS, *FORBIDDEN_POSITION_WORDS_ZH))
)
FORBIDDEN_TEXT_REGEXES_EN: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("all-in", re.compile(r"\ball-in\b", re.IGNORECASE)),
    ("shares_held", re.compile(r"\bshares[_\s-]+held\b", re.IGNORECASE)),
    ("cost_basis", re.compile(r"\bcost[_\s-]+basis\b", re.IGNORECASE)),
    ("stop_loss", re.compile(r"\bstop[_\s-]+loss\b", re.IGNORECASE)),
    ("position_size", re.compile(r"\bposition[_\s-]+size\b", re.IGNORECASE)),
    ("my_position", re.compile(r"\bmy[_\s-]+position\b", re.IGNORECASE)),
    ("entry_price", re.compile(r"\bentry[_\s-]+price\b", re.IGNORECASE)),
    ("buy_zone", re.compile(r"\bbuy[_\s-]+zone\b", re.IGNORECASE)),
    ("target_weight", re.compile(r"\btarget[_\s-]+weight\b", re.IGNORECASE)),
    ("ladder", re.compile(r"\bladder\b", re.IGNORECASE)),
    ("ibkr", re.compile(r"\bibkr\b", re.IGNORECASE)),
)
FORBIDDEN_REVIEW_NOTE_REGEXES_EN: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("buy", re.compile(r"\bbuy\b", re.IGNORECASE)),
    ("sell", re.compile(r"\bsell\b", re.IGNORECASE)),
    ("trim", re.compile(r"\btrim\b", re.IGNORECASE)),
    ("short", re.compile(r"\bshort\b", re.IGNORECASE)),
)


@dataclass(frozen=True, slots=True)
class ThesisPillar:
    id: str
    title: str
    detail: str
    evidence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DossierThesis:
    summary: str
    pillars: tuple[ThesisPillar, ...]
    variant_perception: str


@dataclass(frozen=True, slots=True)
class RunwayDriver:
    metric: RunwayMetric
    label: str
    current: float
    target: float
    unit: RunwayUnit
    by: str
    evidence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RunwayCatalyst:
    window_start: str
    window_end: str
    label: str
    skew: CatalystSkew
    links: tuple[ScenarioCase, ...]
    evidence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DossierRunway:
    horizon_months: int
    drivers: tuple[RunwayDriver, ...]
    catalysts: tuple[RunwayCatalyst, ...]


@dataclass(frozen=True, slots=True)
class AuthoredMetric:
    value: float
    as_of: str
    evidence: str | None = None


@dataclass(frozen=True, slots=True)
class PeerEntry:
    symbol: str
    role: PeerRole
    rationale: str
    authored_metrics: Mapping[str, AuthoredMetric]


@dataclass(frozen=True, slots=True)
class DossierPeers:
    basis: v.CalcMethod
    rows: tuple[PeerEntry, ...]


@dataclass(frozen=True, slots=True)
class PinnedCapital:
    net_debt: float | None = None
    shares: float | None = None
    as_of: str | None = None


@dataclass(frozen=True, slots=True)
class ScenarioSpec:
    probability: float
    multiple: float
    driver_value: float
    driver_label: str
    narrative: str
    declared_target: float | None = None


@dataclass(frozen=True, slots=True)
class DossierScenarios:
    bear: ScenarioSpec
    base: ScenarioSpec
    bull: ScenarioSpec


@dataclass(frozen=True, slots=True)
class DossierValuation:
    method: v.CalcMethod
    target_horizon: str
    capital_structure: CapitalStructureMode
    pinned: PinnedCapital | None
    scenarios: DossierScenarios
    discount_rate: float | None = None
    terminal_growth: float = v.TERMINAL_GROWTH
    years: int = 5


@dataclass(frozen=True, slots=True)
class MetricTriggerCheck:
    kind: Literal["metric"]
    metric: str
    op: str
    value: float | str


@dataclass(frozen=True, slots=True)
class ManualTriggerCheck:
    kind: Literal["manual"]
    check_by: str


TriggerCheck = MetricTriggerCheck | ManualTriggerCheck


@dataclass(frozen=True, slots=True)
class DossierTrigger:
    id: str
    effect: TriggerEffect
    check: TriggerCheck
    label: str
    review_note: str


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    id: str
    kind: EvidenceKind
    title: str
    publisher: str
    as_of: str
    url: str | None = None


@dataclass(frozen=True, slots=True)
class DossierContent:
    schema_version: str
    symbol: str
    title: str
    source_label: str
    research_as_of: str
    review_by: str
    business_model: v.BusinessModel
    thesis: DossierThesis
    runway: DossierRunway
    peers: DossierPeers
    valuation: DossierValuation
    triggers: tuple[DossierTrigger, ...]
    evidence: tuple[EvidenceItem, ...]
    limitations: tuple[str, ...]
    tb_data_hash: str | None = None


@dataclass(frozen=True, slots=True)
class LiveFactsSnapshot:
    """Normalized read-only live facts projection consumed by pure dossier evaluation."""

    symbol: str
    as_of: str | None
    price: float | None
    shares: float | None
    net_debt: float | None
    discount_rate_pct: float | None
    eps_fy1: float | None
    eps_fy2: float | None
    revenue_fy1: float | None
    revenue_fy2: float | None
    estimates_source: str | None
    ttm_pe: float | None
    forward_pe_fy1: float | None
    forward_pe_fy2: float | None
    pe_percentile_5y: float | None
    ev_ntm_sales: float | None
    ev_sales_ttm: float | None
    ev_ebitda_ttm: float | None
    pb_now: float | None
    fcf_yield_pct: float | None
    gross_margin_ttm_pct: float | None
    revenue_yoy_pct: float | None
    fcf_margin_pct: float | None
    rule_of_40: float | None
    sbc_to_fcf_pct: float | None
    cash_runway_months: float | None
    eps_rev_30d_direction: str | None
    eps_rev_90d_direction: str | None
    ps_now: float | None = None
    market_cap: float | None = None
    eps_ttm: float | None = None
    revenue_ttm: float | None = None
    capex_to_revenue_pct: float | None = None
    revenue_cagr_3y_pct: float | None = None


@dataclass(frozen=True, slots=True)
class DossierGroundingViolation:
    """Single deterministic anti-hallucination or PIT grounding violation."""

    code: GroundingViolationCode
    field: str
    claimed: Any
    observed: Any
    message: str


@dataclass(frozen=True, slots=True)
class DossierGroundingResult:
    """Deterministic verification outcome binding a dossier to authoritative TB live facts."""

    ok: bool
    symbol: str
    research_as_of: str
    tb_data_hash: str | None
    checked_metrics: int
    violations: tuple[DossierGroundingViolation, ...]


@dataclass(frozen=True, slots=True)
class LiveScenarioTarget:
    target_price: float | None
    upside_pct: float | None
    declared_target: float | None
    declared_mismatch_pct: float | None


@dataclass(frozen=True, slots=True)
class LiveProbWeighted:
    target_price: float | None
    upside_pct: float | None


@dataclass(frozen=True, slots=True)
class LiveConsensusGap:
    driver_label: str
    author: float
    consensus: float
    gap_pct: float
    source: str


@dataclass(frozen=True, slots=True)
class LiveTriggerEval:
    id: str
    effect: TriggerEffect
    label: str
    review_note: str
    kind: Literal["metric", "manual"]
    state: TriggerState
    observed: float | str | None
    observed_as_of: str | None


@dataclass(frozen=True, slots=True)
class LiveFreshness:
    days_since_research: int
    review_overdue: bool
    earnings_since_research: bool
    price_drift_pct: float | None
    price_drifted: bool
    state: FreshnessState
    filing_since_research: bool = False


@dataclass(frozen=True, slots=True)
class LivePeerMetricCell:
    value: float | None
    source: PeerMetricSource
    as_of: str | None


@dataclass(frozen=True, slots=True)
class LivePeerRow:
    symbol: str
    role: PeerRole
    rationale: str
    in_tb: bool
    as_of: str | None
    metrics: Mapping[str, float | None]
    authored_metrics: Mapping[str, AuthoredMetric]
    resolved_metrics: Mapping[str, LivePeerMetricCell] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DossierLiveEval:
    as_of: str | None
    price: float | None
    targets: Mapping[ScenarioCase, LiveScenarioTarget]
    prob_weighted: LiveProbWeighted
    range_position_pct: float | None
    consensus_gap: LiveConsensusGap | None
    triggers: tuple[LiveTriggerEval, ...]
    freshness: LiveFreshness
    peers: tuple[LivePeerRow, ...]
    warnings: tuple[str, ...]


def _parse_iso_day(raw: str, field: str) -> date:
    cleaned = raw.strip()
    if len(cleaned) != 10 or cleaned[4] != "-" or cleaned[7] != "-":
        raise ValueError(f"{field} 必须为 YYYY-MM-DD 格式：{raw!r}")
    else:
        pass
    try:
        return date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"{field} 不是合法日期：{raw!r}") from exc


def _require_finite(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} 必须是有限数值")
    else:
        pass
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{field} 必须是有限数值")
    else:
        pass
    return fval


def _require_pos(value: Any, field: str) -> float:
    fval = _require_finite(value, field)
    if fval <= 0.0:
        raise ValueError(f"{field} 必须大于 0")
    else:
        pass
    return fval


def _require_text(value: str, field: str, *, max_len: int, allow_empty: bool = False) -> str:
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise ValueError(f"{field} 不能为空")
    else:
        pass
    if len(cleaned) > max_len:
        raise ValueError(f"{field} 长度超过上限 {max_len} 字")
    else:
        pass
    return cleaned


def _lint_text(value: str, field: str, *, strict_action_words: bool = False) -> None:
    if LOCAL_PATH_RE.search(value):
        raise ValueError(f"{field} 禁止包含本地路径或 .local/ 引用")
    else:
        pass
    lowered = value.lower()
    for word in FORBIDDEN_TEXT_WORDS_ZH:
        if word.lower() in lowered:
            raise ValueError(
                f"{field} 包含禁止的交易指令或个人仓位词 {word!r}"
                "（研究档案不存储个人仓位或挂单策略）"
            )
        else:
            pass
    for label, pattern in FORBIDDEN_TEXT_REGEXES_EN:
        if pattern.search(value):
            raise ValueError(
                f"{field} 包含禁止的交易指令或个人仓位词 {label!r}"
                "（研究档案不存储个人仓位或挂单策略）"
            )
        else:
            pass
    if strict_action_words:
        for label, pattern in FORBIDDEN_REVIEW_NOTE_REGEXES_EN:
            if pattern.search(value):
                raise ValueError(f"{field} 包含禁止的交易指令词 {label!r}（请仅填写估值复核说明）")
            else:
                pass
    else:
        pass


def lint_research_text(
    value: str,
    field: str,
    *,
    max_len: int | None = None,
    allow_empty: bool = False,
    strict_action_words: bool = False,
) -> str:
    """Validate and privacy-lint freeform research/review/playbook text (pure, zero I/O)."""
    cleaned = value.replace("\x00", "").strip()
    if not allow_empty and not cleaned:
        raise ValueError(f"{field} 不能为空")
    else:
        pass
    if max_len is not None and len(cleaned) > max_len:
        raise ValueError(f"{field} 长度超过上限 {max_len} 字")
    else:
        pass
    if cleaned:
        _lint_text(cleaned, field, strict_action_words=strict_action_words)
    else:
        pass
    return cleaned


def lint_research_json_value(value: Any, field: str, *, max_depth: int = 8) -> None:
    """Recursively validate JSON-like research metadata (no NaN/Inf, no paths/position words)."""
    if max_depth < 0:
        raise ValueError(f"{field} 嵌套层级过深")
    else:
        pass
    if value is None or isinstance(value, bool):
        return
    elif isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise ValueError(f"{field} 包含非有限数值")
        else:
            return
    elif isinstance(value, str):
        cleaned = value.replace("\x00", "")
        if cleaned.strip():
            _lint_text(cleaned, field)
        else:
            pass
        return
    elif isinstance(value, Mapping):
        for k, v_item in value.items():
            if not isinstance(k, str):
                raise ValueError(f"{field} 的键必须为字符串")
            else:
                pass
            _lint_text(k, f"{field}.{k}")
            lint_research_json_value(v_item, f"{field}.{k}", max_depth=max_depth - 1)
        return
    elif isinstance(value, (list, tuple)):
        for idx, elem in enumerate(value):
            lint_research_json_value(elem, f"{field}[{idx}]", max_depth=max_depth - 1)
        return
    else:
        raise ValueError(f"{field} 包含不支持的类型：{type(value).__name__}")


def compute_target_delta_pct(candidate: float | None, baseline: float | None) -> float | None:
    """Return percentage change from `baseline` to `candidate` (rounded to 2dp), or None."""
    if candidate is None or baseline is None:
        return None
    else:
        pass
    if not (math.isfinite(candidate) and math.isfinite(baseline)) or baseline <= 0.0:
        return None
    else:
        return round((candidate / baseline - 1.0) * 100.0, 2)


def _validate_https_url(url: str | None, field: str) -> str | None:
    if url is None:
        return None
    else:
        pass
    cleaned = url.strip()
    if not cleaned:
        return None
    else:
        pass
    if LOCAL_PATH_RE.search(cleaned):
        raise ValueError(f"{field} 禁止包含本地路径")
    else:
        pass
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ValueError(f"{field} 仅允许合法的 https:// 链接")
    else:
        pass
    return cleaned


def canonical_content_dict(content: DossierContent) -> dict[str, Any]:
    """Convert `DossierContent` to a deterministic JSON-serializable dict."""
    raw = asdict(content)
    # Normalize nested mappings to plain dicts for canonical JSON.
    for row in raw["peers"]["rows"]:
        row["authored_metrics"] = dict(row["authored_metrics"])
    # Preserve byte-identical canonical JSON & SHA-256 when optional tb_data_hash is unset.
    if raw.get("tb_data_hash") is None:
        raw.pop("tb_data_hash", None)
    else:
        pass
    return raw


def content_sha256(content: DossierContent) -> tuple[str, str]:
    """Return `(canonical_json, sha256_hex)` and enforce the 64 KiB payload ceiling."""
    payload = json.dumps(
        canonical_content_dict(content),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    encoded = payload.encode("utf-8")
    if len(encoded) > MAX_DOSSIER_BYTES:
        raise ValueError(f"研究档案体积 {len(encoded)} 字节超过上限 {MAX_DOSSIER_BYTES} 字节")
    else:
        pass
    return payload, hashlib.sha256(encoded).hexdigest()


def _check_evidence_refs(refs: tuple[str, ...], known: set[str], field: str) -> None:
    for ref in refs:
        if ref not in known:
            raise ValueError(f"{field} 引用了未定义的证据 ID {ref!r}")
        else:
            pass


def _scenario_target_price(
    method: v.CalcMethod,
    scenario: ScenarioSpec,
    *,
    shares: float | None,
    net_debt: float | None,
    discount_rate: float | None,
    terminal_growth: float,
    years: int,
) -> float | None:
    if method in {"forward_pe", "pb"}:
        return round(scenario.driver_value * scenario.multiple, 2)
    elif method in {"ev_sales", "ev_ebitda"}:
        if shares is None or shares <= 0.0 or net_debt is None or not math.isfinite(net_debt):
            return None
        else:
            ev_equity = scenario.driver_value * scenario.multiple - net_debt
            return round(max(0.0, ev_equity / shares), 2)
    else:
        # faded_dcf
        if (
            shares is None
            or shares <= 0.0
            or net_debt is None
            or not math.isfinite(net_debt)
            or discount_rate is None
            or not math.isfinite(discount_rate)
            or discount_rate <= terminal_growth
        ):
            return None
        else:
            return round(
                v.dcf_faded_per_share(
                    scenario.driver_value,
                    scenario.multiple,
                    discount_rate,
                    net_debt,
                    shares,
                    years=years,
                    terminal=terminal_growth,
                ),
                2,
            )


def validate_dossier(
    content: DossierContent,
    *,
    live_facts: LiveFactsSnapshot | None = None,
) -> tuple[DossierContent, str, str]:
    """Validate all structural, boundary, privacy-lint, and monotonicity invariants.

    Returns `(normalized_content, canonical_json, sha256_hex)` or raises `ValueError`.
    """
    if content.schema_version != SCHEMA_VERSION:
        raise ValueError(
            f"仅支持 schema_version={SCHEMA_VERSION!r}，收到 {content.schema_version!r}"
        )
    else:
        pass

    symbol = content.symbol.strip().upper()
    if not SYMBOL_RE.match(symbol):
        raise ValueError(f"无效股票代码 {content.symbol!r}")
    else:
        pass

    title = _require_text(content.title, "title", max_len=120)
    _lint_text(title, "title")
    source_label = _require_text(content.source_label, "source_label", max_len=40)
    _lint_text(source_label, "source_label")

    research_day = _parse_iso_day(content.research_as_of, "research_as_of")
    review_day = _parse_iso_day(content.review_by, "review_by")
    if review_day < research_day:
        raise ValueError("review_by 不能早于 research_as_of")
    elif review_day > research_day + timedelta(days=MAX_REVIEW_HORIZON_DAYS):
        raise ValueError(f"review_by 不能晚于 research_as_of + {MAX_REVIEW_HORIZON_DAYS} 天")
    else:
        pass

    if content.business_model not in v.VALID_BUSINESS_MODELS:
        raise ValueError(f"无效 business_model {content.business_model!r}")
    else:
        pass

    # Evidence items first so all downstream evidence references can be verified.
    if len(content.evidence) > 50:
        raise ValueError("evidence 最多允许 50 条")
    else:
        pass
    seen_ev_ids: set[str] = set()
    norm_evidence: list[EvidenceItem] = []
    for idx, ev_item in enumerate(content.evidence):
        ev_id = _require_text(ev_item.id, f"evidence[{idx}].id", max_len=32)
        _lint_text(ev_id, f"evidence[{idx}].id")
        if ev_id in seen_ev_ids:
            raise ValueError(f"evidence ID 重复：{ev_id!r}")
        else:
            seen_ev_ids.add(ev_id)
        if ev_item.kind not in VALID_EVIDENCE_KINDS:
            raise ValueError(f"evidence[{idx}].kind 无效：{ev_item.kind!r}")
        else:
            pass
        ev_title = _require_text(ev_item.title, f"evidence[{idx}].title", max_len=200)
        _lint_text(ev_title, f"evidence[{idx}].title")
        ev_pub = _require_text(ev_item.publisher, f"evidence[{idx}].publisher", max_len=80)
        _lint_text(ev_pub, f"evidence[{idx}].publisher")
        ev_day = _parse_iso_day(ev_item.as_of, f"evidence[{idx}].as_of").isoformat()
        ev_url = _validate_https_url(ev_item.url, f"evidence[{idx}].url")
        norm_evidence.append(
            EvidenceItem(
                id=ev_id,
                kind=ev_item.kind,
                title=ev_title,
                publisher=ev_pub,
                as_of=ev_day,
                url=ev_url,
            )
        )

    # Thesis
    thesis_summary = _require_text(content.thesis.summary, "thesis.summary", max_len=600)
    _lint_text(thesis_summary, "thesis.summary")
    variant_perception = _require_text(
        content.thesis.variant_perception, "thesis.variant_perception", max_len=400
    )
    _lint_text(variant_perception, "thesis.variant_perception")
    if not (1 <= len(content.thesis.pillars) <= 5):
        raise ValueError("thesis.pillars 数量必须在 1..5 条之间")
    else:
        pass
    seen_pillar_ids: set[str] = set()
    norm_pillars: list[ThesisPillar] = []
    for idx, p in enumerate(content.thesis.pillars):
        pid = _require_text(p.id, f"thesis.pillars[{idx}].id", max_len=32)
        _lint_text(pid, f"thesis.pillars[{idx}].id")
        if pid in seen_pillar_ids:
            raise ValueError(f"thesis.pillars ID 重复：{pid!r}")
        else:
            seen_pillar_ids.add(pid)
        ptitle = _require_text(p.title, f"thesis.pillars[{idx}].title", max_len=80)
        _lint_text(ptitle, f"thesis.pillars[{idx}].title")
        pdetail = _require_text(p.detail, f"thesis.pillars[{idx}].detail", max_len=600)
        _lint_text(pdetail, f"thesis.pillars[{idx}].detail")
        prefs = tuple(ref.strip() for ref in p.evidence if ref.strip())
        _check_evidence_refs(prefs, seen_ev_ids, f"thesis.pillars[{idx}].evidence")
        norm_pillars.append(ThesisPillar(id=pid, title=ptitle, detail=pdetail, evidence=prefs))

    # Runway
    if content.runway.horizon_months not in VALID_HORIZON_MONTHS:
        raise ValueError("runway.horizon_months 仅支持 12 / 24 / 36")
    else:
        pass
    if len(content.runway.drivers) > 8:
        raise ValueError("runway.drivers 最多允许 8 条")
    else:
        pass
    norm_drivers: list[RunwayDriver] = []
    for idx, drv in enumerate(content.runway.drivers):
        if drv.metric not in VALID_RUNWAY_METRICS:
            raise ValueError(f"runway.drivers[{idx}].metric 无效：{drv.metric!r}")
        else:
            pass
        if drv.unit not in VALID_RUNWAY_UNITS:
            raise ValueError(f"runway.drivers[{idx}].unit 无效：{drv.unit!r}")
        else:
            pass
        dlabel = _require_text(drv.label, f"runway.drivers[{idx}].label", max_len=80)
        _lint_text(dlabel, f"runway.drivers[{idx}].label")
        dby = _require_text(drv.by, f"runway.drivers[{idx}].by", max_len=40)
        _lint_text(dby, f"runway.drivers[{idx}].by")
        dcur = _require_finite(drv.current, f"runway.drivers[{idx}].current")
        dtgt = _require_finite(drv.target, f"runway.drivers[{idx}].target")
        drefs = tuple(ref.strip() for ref in drv.evidence if ref.strip())
        _check_evidence_refs(drefs, seen_ev_ids, f"runway.drivers[{idx}].evidence")
        norm_drivers.append(
            RunwayDriver(
                metric=drv.metric,
                label=dlabel,
                current=dcur,
                target=dtgt,
                unit=drv.unit,
                by=dby,
                evidence=drefs,
            )
        )

    if len(content.runway.catalysts) > 12:
        raise ValueError("runway.catalysts 最多允许 12 条")
    else:
        pass
    norm_catalysts: list[RunwayCatalyst] = []
    for idx, cat in enumerate(content.runway.catalysts):
        ws = _parse_iso_day(cat.window_start, f"runway.catalysts[{idx}].window_start")
        we = _parse_iso_day(cat.window_end, f"runway.catalysts[{idx}].window_end")
        if we < ws:
            raise ValueError(f"runway.catalysts[{idx}] window_end 不能早于 window_start")
        else:
            pass
        clabel = _require_text(cat.label, f"runway.catalysts[{idx}].label", max_len=120)
        _lint_text(clabel, f"runway.catalysts[{idx}].label")
        if cat.skew not in VALID_CATALYST_SKEWS:
            raise ValueError(f"runway.catalysts[{idx}].skew 无效：{cat.skew!r}")
        else:
            pass
        for lnk in cat.links:
            if lnk not in VALID_SCENARIO_CASES:
                raise ValueError(f"runway.catalysts[{idx}].links 无效：{lnk!r}")
            else:
                pass
        crefs = tuple(ref.strip() for ref in cat.evidence if ref.strip())
        _check_evidence_refs(crefs, seen_ev_ids, f"runway.catalysts[{idx}].evidence")
        norm_catalysts.append(
            RunwayCatalyst(
                window_start=ws.isoformat(),
                window_end=we.isoformat(),
                label=clabel,
                skew=cat.skew,
                links=tuple(dict.fromkeys(cat.links)),
                evidence=crefs,
            )
        )

    # Peers
    if content.peers.basis not in v.VALID_CALC_METHODS:
        raise ValueError(f"peers.basis 无效：{content.peers.basis!r}")
    else:
        pass
    if len(content.peers.rows) > 12:
        raise ValueError("peers.rows 最多允许 12 行")
    else:
        pass
    seen_peers: set[str] = set()
    norm_peers: list[PeerEntry] = []
    for idx, peer in enumerate(content.peers.rows):
        psym = peer.symbol.strip().upper()
        if not SYMBOL_RE.match(psym):
            raise ValueError(f"peers.rows[{idx}].symbol 无效：{peer.symbol!r}")
        else:
            pass
        if psym == symbol:
            raise ValueError(f"peers.rows[{idx}].symbol 不能与主标的 {symbol} 相同")
        else:
            pass
        if psym in seen_peers:
            raise ValueError(f"peers.rows 中代码重复：{psym}")
        else:
            seen_peers.add(psym)
        if peer.role not in VALID_PEER_ROLES:
            raise ValueError(f"peers.rows[{idx}].role 无效：{peer.role!r}")
        else:
            pass
        prat = _require_text(peer.rationale, f"peers.rows[{idx}].rationale", max_len=200)
        _lint_text(prat, f"peers.rows[{idx}].rationale")
        norm_am: dict[str, AuthoredMetric] = {}
        for mkey, mval in peer.authored_metrics.items():
            clean_key = _require_text(mkey, f"peers.rows[{idx}].authored_metrics key", max_len=40)
            _lint_text(clean_key, f"peers.rows[{idx}].authored_metrics key")
            mv = _require_finite(
                mval.value, f"peers.rows[{idx}].authored_metrics[{clean_key}].value"
            )
            md = _parse_iso_day(
                mval.as_of, f"peers.rows[{idx}].authored_metrics[{clean_key}].as_of"
            ).isoformat()
            mev = mval.evidence.strip() if mval.evidence else None
            if mev is not None:
                _check_evidence_refs(
                    (mev,),
                    seen_ev_ids,
                    f"peers.rows[{idx}].authored_metrics[{clean_key}].evidence",
                )
            else:
                pass
            norm_am[clean_key] = AuthoredMetric(value=mv, as_of=md, evidence=mev)
        norm_peers.append(
            PeerEntry(symbol=psym, role=peer.role, rationale=prat, authored_metrics=norm_am)
        )

    # Valuation scenarios
    val = content.valuation
    if val.method not in v.VALID_CALC_METHODS:
        raise ValueError(f"valuation.method 无效：{val.method!r}")
    else:
        pass
    target_horizon = _parse_iso_day(val.target_horizon, "valuation.target_horizon").isoformat()
    if val.capital_structure not in VALID_CAPITAL_MODES:
        raise ValueError(f"valuation.capital_structure 无效：{val.capital_structure!r}")
    else:
        pass

    norm_pinned: PinnedCapital | None = None
    if val.pinned is not None:
        p_nd = (
            _require_finite(val.pinned.net_debt, "valuation.pinned.net_debt")
            if val.pinned.net_debt is not None
            else None
        )
        p_sh = (
            _require_pos(val.pinned.shares, "valuation.pinned.shares")
            if val.pinned.shares is not None
            else None
        )
        p_as_of = (
            _parse_iso_day(val.pinned.as_of, "valuation.pinned.as_of").isoformat()
            if val.pinned.as_of is not None
            else None
        )
        norm_pinned = PinnedCapital(net_debt=p_nd, shares=p_sh, as_of=p_as_of)
    else:
        pass

    needs_capital = val.method in {"ev_sales", "ev_ebitda", "faded_dcf"}
    if val.capital_structure == "pinned" and needs_capital:
        if norm_pinned is None or norm_pinned.shares is None or norm_pinned.net_debt is None:
            raise ValueError(
                f"方法 {val.method} 在 capital_structure='pinned' 时"
                "必须提供 pinned.shares 与 pinned.net_debt"
            )
        else:
            pass
    else:
        pass

    disc_rate = (
        _require_pos(val.discount_rate, "valuation.discount_rate")
        if val.discount_rate is not None
        else None
    )
    term_growth = _require_finite(val.terminal_growth, "valuation.terminal_growth")
    if val.years < 1 or val.years > 15:
        raise ValueError("valuation.years 必须在 1..15 之间")
    else:
        pass
    if val.method == "faded_dcf" and disc_rate is not None and disc_rate <= term_growth:
        raise ValueError("valuation.discount_rate 必须严格大于 valuation.terminal_growth")
    else:
        pass

    def _norm_scenario(case_name: str, sc: ScenarioSpec) -> ScenarioSpec:
        prob = _require_finite(sc.probability, f"valuation.scenarios.{case_name}.probability")
        if prob < 0.0 or prob > 1.0:
            raise ValueError(f"valuation.scenarios.{case_name}.probability 必须在 0..1 之间")
        else:
            pass
        if val.method == "faded_dcf":
            mult = _require_finite(sc.multiple, f"valuation.scenarios.{case_name}.multiple")
        else:
            mult = _require_pos(sc.multiple, f"valuation.scenarios.{case_name}.multiple")
        drv_val = _require_pos(sc.driver_value, f"valuation.scenarios.{case_name}.driver_value")
        drv_lbl = _require_text(
            sc.driver_label, f"valuation.scenarios.{case_name}.driver_label", max_len=80
        )
        _lint_text(drv_lbl, f"valuation.scenarios.{case_name}.driver_label")
        narr = _require_text(
            sc.narrative, f"valuation.scenarios.{case_name}.narrative", max_len=400
        )
        _lint_text(narr, f"valuation.scenarios.{case_name}.narrative")
        decl = (
            _require_pos(sc.declared_target, f"valuation.scenarios.{case_name}.declared_target")
            if sc.declared_target is not None
            else None
        )
        return ScenarioSpec(
            probability=prob,
            multiple=mult,
            driver_value=drv_val,
            driver_label=drv_lbl,
            narrative=narr,
            declared_target=decl,
        )

    sc_bear = _norm_scenario("bear", val.scenarios.bear)
    sc_base = _norm_scenario("base", val.scenarios.base)
    sc_bull = _norm_scenario("bull", val.scenarios.bull)
    prob_sum = sc_bear.probability + sc_base.probability + sc_bull.probability
    if abs(prob_sum - 1.0) > PROBABILITY_SUM_TOLERANCE:
        raise ValueError(
            f"三情景概率之和必须等于 1 ± {PROBABILITY_SUM_TOLERANCE}，当前为 {prob_sum:.4f}"
        )
    else:
        pass

    # Check target-price monotonicity under available capital structure.
    shares_eff, net_debt_eff, disc_eff = _resolve_capital_inputs(
        val.capital_structure, norm_pinned, disc_rate, live_facts
    )
    t_bear = _scenario_target_price(
        val.method,
        sc_bear,
        shares=shares_eff,
        net_debt=net_debt_eff,
        discount_rate=disc_eff,
        terminal_growth=term_growth,
        years=val.years,
    )
    t_base = _scenario_target_price(
        val.method,
        sc_base,
        shares=shares_eff,
        net_debt=net_debt_eff,
        discount_rate=disc_eff,
        terminal_growth=term_growth,
        years=val.years,
    )
    t_bull = _scenario_target_price(
        val.method,
        sc_bull,
        shares=shares_eff,
        net_debt=net_debt_eff,
        discount_rate=disc_eff,
        terminal_growth=term_growth,
        years=val.years,
    )
    if t_bear is not None and t_base is not None and t_bull is not None:
        if not (t_bear <= t_base <= t_bull):
            raise ValueError(
                f"计算目标价必须单调递增 bear <= base <= bull，"
                f"当前为 {t_bear} / {t_base} / {t_bull}"
            )
        else:
            pass
    elif val.method in {"ev_sales", "ev_ebitda"}:
        ev_bear = sc_bear.driver_value * sc_bear.multiple
        ev_base = sc_base.driver_value * sc_base.multiple
        ev_bull = sc_bull.driver_value * sc_bull.multiple
        if not (ev_bear <= ev_base <= ev_bull):
            raise ValueError("EV 情景假设必须满足 bear <= base <= bull")
        else:
            pass
    else:
        if not (sc_bear.multiple <= sc_base.multiple <= sc_bull.multiple):
            raise ValueError("faded_dcf 情景增速假设必须满足 bear <= base <= bull")
        elif not (sc_bear.driver_value <= sc_base.driver_value <= sc_bull.driver_value):
            raise ValueError("faded_dcf 离线校验要求基期 FCF 假设满足 bear <= base <= bull")
        else:
            pass

    # Triggers (1..20, at least 1 invalidate)
    if not (1 <= len(content.triggers) <= 20):
        raise ValueError("triggers 数量必须在 1..20 条之间")
    else:
        pass
    seen_trig_ids: set[str] = set()
    has_invalidate = False
    norm_triggers: list[DossierTrigger] = []
    for idx, trig in enumerate(content.triggers):
        tid = _require_text(trig.id, f"triggers[{idx}].id", max_len=32)
        _lint_text(tid, f"triggers[{idx}].id")
        if tid in seen_trig_ids:
            raise ValueError(f"triggers ID 重复：{tid!r}")
        else:
            seen_trig_ids.add(tid)
        if trig.effect not in VALID_TRIGGER_EFFECTS:
            raise ValueError(f"triggers[{idx}].effect 无效：{trig.effect!r}")
        else:
            pass
        if trig.effect == "invalidate":
            has_invalidate = True
        else:
            pass
        tlabel = _require_text(trig.label, f"triggers[{idx}].label", max_len=160)
        _lint_text(tlabel, f"triggers[{idx}].label")
        tnote = _require_text(trig.review_note, f"triggers[{idx}].review_note", max_len=200)
        _lint_text(tnote, f"triggers[{idx}].review_note", strict_action_words=True)

        chk = trig.check
        if isinstance(chk, MetricTriggerCheck):
            if chk.metric not in ALL_TRIGGER_METRICS:
                raise ValueError(f"triggers[{idx}].check.metric 不在白名单内：{chk.metric!r}")
            else:
                pass
            if chk.metric in NUMERIC_TRIGGER_METRICS:
                if chk.op not in VALID_NUMERIC_OPS:
                    raise ValueError(
                        f"triggers[{idx}].check.op 对数值指标仅支持 gt/ge/lt/le：{chk.op!r}"
                    )
                else:
                    pass
                val_norm: float | str = _require_finite(chk.value, f"triggers[{idx}].check.value")
            else:
                if chk.op not in VALID_DIRECTION_OPS:
                    raise ValueError(f"triggers[{idx}].check.op 对方向指标仅支持 eq/ne：{chk.op!r}")
                else:
                    pass
                if not isinstance(chk.value, str) or chk.value not in VALID_DIRECTIONS:
                    raise ValueError(
                        f"triggers[{idx}].check.value 对方向指标仅支持 "
                        f"上修/持平/下修：{chk.value!r}"
                    )
                else:
                    pass
                val_norm = chk.value
            norm_chk: TriggerCheck = MetricTriggerCheck(
                kind="metric", metric=chk.metric, op=chk.op, value=val_norm
            )
        else:
            cby = _parse_iso_day(chk.check_by, f"triggers[{idx}].check.check_by").isoformat()
            norm_chk = ManualTriggerCheck(kind="manual", check_by=cby)

        norm_triggers.append(
            DossierTrigger(
                id=tid,
                effect=trig.effect,
                check=norm_chk,
                label=tlabel,
                review_note=tnote,
            )
        )

    if not has_invalidate:
        raise ValueError("triggers 至少必须包含 1 条 effect='invalidate' 的失效触发器")
    else:
        pass

    # Limitations
    if len(content.limitations) > 20:
        raise ValueError("limitations 最多允许 20 条")
    else:
        pass
    norm_limitations: list[str] = []
    for idx, lim in enumerate(content.limitations):
        cleaned_lim = _require_text(lim, f"limitations[{idx}]", max_len=300)
        _lint_text(cleaned_lim, f"limitations[{idx}]")
        norm_limitations.append(cleaned_lim)

    # Optional tb_data_hash provenance binding
    norm_data_hash: str | None = None
    if content.tb_data_hash is not None:
        cleaned_hash = content.tb_data_hash.strip().lower()
        if cleaned_hash:
            if not SHA256_HEX_RE.fullmatch(cleaned_hash):
                raise ValueError("tb_data_hash 必须为 64 位十六进制 SHA-256 哈希")
            else:
                norm_data_hash = cleaned_hash
        else:
            pass
    else:
        pass

    normalized = DossierContent(
        schema_version=SCHEMA_VERSION,
        symbol=symbol,
        title=title,
        source_label=source_label,
        research_as_of=research_day.isoformat(),
        review_by=review_day.isoformat(),
        business_model=content.business_model,
        thesis=DossierThesis(
            summary=thesis_summary,
            pillars=tuple(norm_pillars),
            variant_perception=variant_perception,
        ),
        runway=DossierRunway(
            horizon_months=content.runway.horizon_months,
            drivers=tuple(norm_drivers),
            catalysts=tuple(norm_catalysts),
        ),
        peers=DossierPeers(basis=content.peers.basis, rows=tuple(norm_peers)),
        valuation=DossierValuation(
            method=val.method,
            target_horizon=target_horizon,
            capital_structure=val.capital_structure,
            pinned=norm_pinned,
            scenarios=DossierScenarios(bear=sc_bear, base=sc_base, bull=sc_bull),
            discount_rate=disc_rate,
            terminal_growth=term_growth,
            years=val.years,
        ),
        triggers=tuple(norm_triggers),
        evidence=tuple(norm_evidence),
        limitations=tuple(norm_limitations),
        tb_data_hash=norm_data_hash,
    )
    canonical_json, digest = content_sha256(normalized)
    return normalized, canonical_json, digest


def _resolve_capital_inputs(
    mode: CapitalStructureMode,
    pinned: PinnedCapital | None,
    discount_rate: float | None,
    facts: LiveFactsSnapshot | None,
) -> tuple[float | None, float | None, float | None]:
    if mode == "pinned":
        shares = pinned.shares if pinned is not None else None
        net_debt = pinned.net_debt if pinned is not None else None
    else:
        shares = facts.shares if facts is not None else None
        net_debt = facts.net_debt if facts is not None else None
    disc = discount_rate
    if disc is None and facts is not None:
        disc = facts.discount_rate_pct
    else:
        pass
    return shares, net_debt, disc


def _observed_metric(facts: LiveFactsSnapshot | None, metric: str) -> float | str | None:
    if facts is None:
        return None
    else:
        return getattr(facts, metric, None)


def _eval_numeric_op(observed: float, op: str, threshold: float) -> bool:
    checks = {
        "gt": observed > threshold,
        "ge": observed >= threshold,
        "lt": observed < threshold,
        "le": observed <= threshold,
    }
    return checks[op]


def _eval_direction_op(observed: str, op: str, expected: str) -> bool:
    if op == "eq":
        return observed == expected
    else:
        return observed != expected


def _consensus_gap(
    val: DossierValuation, facts: LiveFactsSnapshot | None
) -> LiveConsensusGap | None:
    if facts is None:
        return None
    else:
        pass
    base = val.scenarios.base
    is_fy2 = re.search(r"\bFY2\b", base.driver_label, re.IGNORECASE) is not None
    consensus: float | None = None
    if val.method == "forward_pe":
        consensus = facts.eps_fy2 if is_fy2 else facts.eps_fy1
    elif val.method == "ev_sales":
        consensus = facts.revenue_fy2 if is_fy2 else facts.revenue_fy1
    else:
        return None
    if consensus is None or consensus <= 0.0:
        return None
    else:
        pass
    gap_pct = round((base.driver_value / consensus - 1.0) * 100.0, 2)
    raw_src = (facts.estimates_source or "").strip()
    if not raw_src:
        source = "非官方"
    elif "非官方" in raw_src:
        source = raw_src
    else:
        source = f"非官方（{raw_src}）"
    return LiveConsensusGap(
        driver_label=base.driver_label,
        author=base.driver_value,
        consensus=consensus,
        gap_pct=gap_pct,
        source=source,
    )


def _peer_metrics_subset(facts: LiveFactsSnapshot) -> dict[str, float | None]:
    return {
        "price": facts.price,
        "ttm_pe": facts.ttm_pe,
        "forward_pe_fy1": facts.forward_pe_fy1,
        "pe_percentile_5y": facts.pe_percentile_5y,
        "ev_ntm_sales": facts.ev_ntm_sales,
        "ev_sales_ttm": facts.ev_sales_ttm,
        "ev_ebitda_ttm": facts.ev_ebitda_ttm,
        "pb_now": facts.pb_now,
        "ps_now": facts.ps_now,
        "revenue_yoy_pct": facts.revenue_yoy_pct,
        "gross_margin_ttm_pct": facts.gross_margin_ttm_pct,
        "fcf_margin_pct": facts.fcf_margin_pct,
        "fcf_yield_pct": facts.fcf_yield_pct,
        "rule_of_40": facts.rule_of_40,
    }


def _resolve_peer_metrics(
    pf: LiveFactsSnapshot | None,
    *,
    in_tb: bool,
    live_map: Mapping[str, float | None],
    authored: Mapping[str, AuthoredMetric],
) -> dict[str, LivePeerMetricCell]:
    """Resolve per-cell provenance without masking negative-denominator live N/A values."""
    standard_keys = (
        "price",
        "ttm_pe",
        "forward_pe_fy1",
        "pe_percentile_5y",
        "ev_ntm_sales",
        "ev_sales_ttm",
        "ev_ebitda_ttm",
        "pb_now",
        "ps_now",
        "revenue_yoy_pct",
        "gross_margin_ttm_pct",
        "fcf_margin_pct",
        "fcf_yield_pct",
        "rule_of_40",
    )
    all_keys = list(dict.fromkeys((*standard_keys, *authored.keys())))
    out: dict[str, LivePeerMetricCell] = {}
    for key in all_keys:
        am = authored.get(key)
        if in_tb and pf is not None:
            if key in live_map:
                lv = live_map[key]
                if lv is not None and math.isfinite(lv):
                    out[key] = LivePeerMetricCell(value=lv, source="live", as_of=pf.as_of)
                elif (
                    key in ESTIMATE_DEPENDENT_PEER_METRICS
                    and pf.estimates_source is None
                    and am is not None
                ):
                    out[key] = LivePeerMetricCell(value=am.value, source="authored", as_of=am.as_of)
                else:
                    out[key] = LivePeerMetricCell(value=None, source="missing", as_of=pf.as_of)
            elif am is not None:
                out[key] = LivePeerMetricCell(value=am.value, source="authored", as_of=am.as_of)
            else:
                out[key] = LivePeerMetricCell(value=None, source="missing", as_of=pf.as_of)
        else:
            if am is not None:
                out[key] = LivePeerMetricCell(value=am.value, source="authored", as_of=am.as_of)
            else:
                out[key] = LivePeerMetricCell(value=None, source="missing", as_of=None)
    return out


def evaluate_dossier_live(
    content: DossierContent,
    facts: LiveFactsSnapshot | None,
    *,
    as_of: str,
    earnings_since_research: bool,
    price_at_publish: float | None,
    filing_since_research: bool = False,
    peer_facts_map: Mapping[str, LiveFactsSnapshot] | None = None,
    drift_threshold_pct: float = DEFAULT_PRICE_DRIFT_REVIEW_PCT,
    stale_days: int = DEFAULT_STALE_DAYS,
) -> DossierLiveEval:
    """Deterministically evaluate targets, range position, triggers, freshness, and peers."""
    eval_day = _parse_iso_day(as_of, "as_of")
    research_day = _parse_iso_day(content.research_as_of, "research_as_of")
    review_day = _parse_iso_day(content.review_by, "review_by")

    warnings: list[str] = []
    if eval_day < research_day:
        warnings.append(
            f"评估截断日 {as_of} 早于研究截止日 {content.research_as_of}，请核对点时口径"
        )
    else:
        pass

    live_price = facts.price if facts is not None and facts.price and facts.price > 0.0 else None
    if live_price is None:
        warnings.append(f"缺少 {content.symbol} 截至 {as_of} 的有效收盘价，暂无法计算涨跌空间")
    else:
        pass

    val = content.valuation
    shares_eff, net_debt_eff, disc_eff = _resolve_capital_inputs(
        val.capital_structure, val.pinned, val.discount_rate, facts
    )
    if val.method in {"ev_sales", "ev_ebitda", "faded_dcf"} and (
        shares_eff is None or net_debt_eff is None
    ):
        warnings.append(
            f"缺少有效股本或净债务，暂无法按 {val.capital_structure} 口径计算 {val.method} 目标价"
        )
    elif val.method == "faded_dcf" and (disc_eff is None or disc_eff <= val.terminal_growth):
        warnings.append("缺少有效折现率（或折现率不高于永续增速），暂无法计算 faded_dcf 目标价")
    else:
        pass

    targets: dict[ScenarioCase, LiveScenarioTarget] = {}
    cases_map: tuple[tuple[ScenarioCase, ScenarioSpec], ...] = (
        ("bear", val.scenarios.bear),
        ("base", val.scenarios.base),
        ("bull", val.scenarios.bull),
    )
    for case_name, sc in cases_map:
        px = _scenario_target_price(
            val.method,
            sc,
            shares=shares_eff,
            net_debt=net_debt_eff,
            discount_rate=disc_eff,
            terminal_growth=val.terminal_growth,
            years=val.years,
        )
        upside = (
            round((px / live_price - 1.0) * 100.0, 2)
            if px is not None and live_price is not None
            else None
        )
        mismatch: float | None = None
        if sc.declared_target is not None and px is not None and px > 0.0:
            mismatch = round(abs(sc.declared_target - px) / px * 100.0, 2)
            if mismatch > DECLARED_MISMATCH_WARN_PCT:
                warnings.append(
                    f"{case_name} 情景声明目标价 {sc.declared_target:.2f} 与公式计算值 "
                    f"{px:.2f} 偏差 {mismatch:.2f}%（> {DECLARED_MISMATCH_WARN_PCT:.0f}%）"
                )
            else:
                pass
        else:
            pass
        targets[case_name] = LiveScenarioTarget(
            target_price=px,
            upside_pct=upside,
            declared_target=sc.declared_target,
            declared_mismatch_pct=mismatch,
        )

    tb = targets["bear"].target_price
    tm = targets["base"].target_price
    tu = targets["bull"].target_price
    if tb is not None and tm is not None and tu is not None:
        pw_px = round(
            val.scenarios.bear.probability * tb
            + val.scenarios.base.probability * tm
            + val.scenarios.bull.probability * tu,
            2,
        )
        pw_up = round((pw_px / live_price - 1.0) * 100.0, 2) if live_price is not None else None
        prob_weighted = LiveProbWeighted(target_price=pw_px, upside_pct=pw_up)
        if live_price is not None and tu > tb:
            range_pos: float | None = round((live_price - tb) / (tu - tb) * 100.0, 1)
        else:
            range_pos = None
    else:
        prob_weighted = LiveProbWeighted(target_price=None, upside_pct=None)
        range_pos = None

    # Evaluate triggers strictly without zero-filling missing data.
    facts_as_of = facts.as_of if facts is not None else None
    eval_triggers: list[LiveTriggerEval] = []
    for trig in content.triggers:
        chk = trig.check
        if isinstance(chk, MetricTriggerCheck):
            obs = _observed_metric(facts, chk.metric)
            if obs is None:
                tstate: TriggerState = "unknown"
            elif chk.metric in NUMERIC_TRIGGER_METRICS:
                if isinstance(obs, (int, float)) and not isinstance(obs, bool):
                    fired = _eval_numeric_op(float(obs), chk.op, float(chk.value))
                    tstate = "fired" if fired else "armed"
                else:
                    tstate = "unknown"
            else:
                if isinstance(obs, str):
                    fired = _eval_direction_op(obs, chk.op, str(chk.value))
                    tstate = "fired" if fired else "armed"
                else:
                    tstate = "unknown"
            eval_triggers.append(
                LiveTriggerEval(
                    id=trig.id,
                    effect=trig.effect,
                    label=trig.label,
                    review_note=trig.review_note,
                    kind="metric",
                    state=tstate,
                    observed=obs,
                    observed_as_of=facts_as_of if obs is not None else None,
                )
            )
        else:
            check_day = _parse_iso_day(chk.check_by, "check_by")
            tstate = "review_due" if eval_day > check_day else "manual"
            eval_triggers.append(
                LiveTriggerEval(
                    id=trig.id,
                    effect=trig.effect,
                    label=trig.label,
                    review_note=trig.review_note,
                    kind="manual",
                    state=tstate,
                    observed=chk.check_by,
                    observed_as_of=as_of,
                )
            )

    # Freshness rules
    days_since = (eval_day - research_day).days
    review_overdue = eval_day > review_day
    if live_price is not None and price_at_publish is not None and price_at_publish > 0.0:
        drift_pct: float | None = round((live_price / price_at_publish - 1.0) * 100.0, 2)
        price_drifted = abs(drift_pct) >= drift_threshold_pct
    else:
        drift_pct = None
        price_drifted = False

    if days_since > stale_days:
        freshness_state: FreshnessState = "stale"
    elif review_overdue or earnings_since_research or filing_since_research or price_drifted:
        freshness_state = "review_due"
    else:
        freshness_state = "fresh"

    freshness = LiveFreshness(
        days_since_research=days_since,
        review_overdue=review_overdue,
        earnings_since_research=bool(earnings_since_research),
        filing_since_research=bool(filing_since_research),
        price_drift_pct=drift_pct,
        price_drifted=price_drifted,
        state=freshness_state,
    )

    # Peer alignment
    peer_map = peer_facts_map or {}
    eval_peers: list[LivePeerRow] = []
    for peer in content.peers.rows:
        pf = peer_map.get(peer.symbol)
        has_tb_data = pf is not None and (
            pf.price is not None
            or pf.ttm_pe is not None
            or pf.pb_now is not None
            or pf.ps_now is not None
        )
        if has_tb_data and pf is not None:
            live_subset = _peer_metrics_subset(pf)
            eval_peers.append(
                LivePeerRow(
                    symbol=peer.symbol,
                    role=peer.role,
                    rationale=peer.rationale,
                    in_tb=True,
                    as_of=pf.as_of,
                    metrics=live_subset,
                    authored_metrics=peer.authored_metrics,
                    resolved_metrics=_resolve_peer_metrics(
                        pf, in_tb=True, live_map=live_subset, authored=peer.authored_metrics
                    ),
                )
            )
        else:
            eval_peers.append(
                LivePeerRow(
                    symbol=peer.symbol,
                    role=peer.role,
                    rationale=peer.rationale,
                    in_tb=False,
                    as_of=None,
                    metrics={},
                    authored_metrics=peer.authored_metrics,
                    resolved_metrics=_resolve_peer_metrics(
                        None, in_tb=False, live_map={}, authored=peer.authored_metrics
                    ),
                )
            )

    return DossierLiveEval(
        as_of=facts_as_of or as_of,
        price=live_price,
        targets=targets,
        prob_weighted=prob_weighted,
        range_position_pct=range_pos,
        consensus_gap=_consensus_gap(val, facts),
        triggers=tuple(eval_triggers),
        freshness=freshness,
        peers=tuple(eval_peers),
        warnings=tuple(warnings),
    )


def parse_content_dict(raw: Mapping[str, Any]) -> DossierContent:
    """Reconstruct a `DossierContent` dataclass tree from a validated canonical JSON dict."""
    thesis_raw = raw["thesis"]
    pillars = tuple(
        ThesisPillar(
            id=str(p["id"]),
            title=str(p["title"]),
            detail=str(p["detail"]),
            evidence=tuple(str(e) for e in p.get("evidence", ())),
        )
        for p in thesis_raw["pillars"]
    )
    runway_raw = raw["runway"]
    drivers = tuple(
        RunwayDriver(
            metric=d["metric"],
            label=str(d["label"]),
            current=float(d["current"]),
            target=float(d["target"]),
            unit=d["unit"],
            by=str(d["by"]),
            evidence=tuple(str(e) for e in d.get("evidence", ())),
        )
        for d in runway_raw.get("drivers", ())
    )
    catalysts = tuple(
        RunwayCatalyst(
            window_start=str(c["window_start"]),
            window_end=str(c["window_end"]),
            label=str(c["label"]),
            skew=c["skew"],
            links=tuple(c.get("links", ())),
            evidence=tuple(str(e) for e in c.get("evidence", ())),
        )
        for c in runway_raw.get("catalysts", ())
    )
    peers_raw = raw["peers"]
    peer_rows: list[PeerEntry] = []
    for pr in peers_raw.get("rows", ()):
        am_raw = pr.get("authored_metrics") or {}
        am = {
            str(k): AuthoredMetric(
                value=float(mv["value"]),
                as_of=str(mv["as_of"]),
                evidence=str(mv["evidence"]) if mv.get("evidence") else None,
            )
            for k, mv in am_raw.items()
        }
        peer_rows.append(
            PeerEntry(
                symbol=str(pr["symbol"]),
                role=pr["role"],
                rationale=str(pr["rationale"]),
                authored_metrics=am,
            )
        )

    val_raw = raw["valuation"]
    pin_raw = val_raw.get("pinned")
    pinned = (
        PinnedCapital(
            net_debt=float(pin_raw["net_debt"]) if pin_raw.get("net_debt") is not None else None,
            shares=float(pin_raw["shares"]) if pin_raw.get("shares") is not None else None,
            as_of=str(pin_raw["as_of"]) if pin_raw.get("as_of") is not None else None,
        )
        if pin_raw is not None
        else None
    )

    def _sc(d: Mapping[str, Any]) -> ScenarioSpec:
        return ScenarioSpec(
            probability=float(d["probability"]),
            multiple=float(d["multiple"]),
            driver_value=float(d["driver_value"]),
            driver_label=str(d["driver_label"]),
            narrative=str(d["narrative"]),
            declared_target=(
                float(d["declared_target"]) if d.get("declared_target") is not None else None
            ),
        )

    sc_raw = val_raw["scenarios"]
    triggers: list[DossierTrigger] = []
    for tr in raw["triggers"]:
        chk_raw = tr["check"]
        if chk_raw["kind"] == "metric":
            chk: TriggerCheck = MetricTriggerCheck(
                kind="metric",
                metric=str(chk_raw["metric"]),
                op=str(chk_raw["op"]),
                value=chk_raw["value"],
            )
        else:
            chk = ManualTriggerCheck(kind="manual", check_by=str(chk_raw["check_by"]))
        triggers.append(
            DossierTrigger(
                id=str(tr["id"]),
                effect=tr["effect"],
                check=chk,
                label=str(tr["label"]),
                review_note=str(tr["review_note"]),
            )
        )

    evidence = tuple(
        EvidenceItem(
            id=str(ev["id"]),
            kind=ev["kind"],
            title=str(ev["title"]),
            publisher=str(ev["publisher"]),
            as_of=str(ev["as_of"]),
            url=str(ev["url"]) if ev.get("url") else None,
        )
        for ev in raw.get("evidence", ())
    )

    raw_hash = raw.get("tb_data_hash")
    tb_data_hash = (
        str(raw_hash).strip().lower() if isinstance(raw_hash, str) and raw_hash.strip() else None
    )

    return DossierContent(
        schema_version=str(raw["schema_version"]),
        symbol=str(raw["symbol"]),
        title=str(raw["title"]),
        source_label=str(raw["source_label"]),
        research_as_of=str(raw["research_as_of"]),
        review_by=str(raw["review_by"]),
        business_model=raw["business_model"],
        thesis=DossierThesis(
            summary=str(thesis_raw["summary"]),
            pillars=pillars,
            variant_perception=str(thesis_raw["variant_perception"]),
        ),
        runway=DossierRunway(
            horizon_months=int(runway_raw["horizon_months"]),
            drivers=drivers,
            catalysts=catalysts,
        ),
        peers=DossierPeers(basis=peers_raw["basis"], rows=tuple(peer_rows)),
        valuation=DossierValuation(
            method=val_raw["method"],
            target_horizon=str(val_raw["target_horizon"]),
            capital_structure=val_raw["capital_structure"],
            pinned=pinned,
            scenarios=DossierScenarios(
                bear=_sc(sc_raw["bear"]),
                base=_sc(sc_raw["base"]),
                bull=_sc(sc_raw["bull"]),
            ),
            discount_rate=(
                float(val_raw["discount_rate"])
                if val_raw.get("discount_rate") is not None
                else None
            ),
            terminal_growth=float(val_raw.get("terminal_growth", v.TERMINAL_GROWTH)),
            years=int(val_raw.get("years", 5)),
        ),
        triggers=tuple(triggers),
        evidence=evidence,
        limitations=tuple(str(x) for x in raw.get("limitations", ())),
        tb_data_hash=tb_data_hash,
    )


RUNWAY_DRIVER_PCT_TO_SNAPSHOT_FIELD: dict[str, str] = {
    "revenue_growth_pct": "revenue_yoy_pct",
    "gross_margin_pct": "gross_margin_ttm_pct",
    "fcf_margin_pct": "fcf_margin_pct",
    "capex_to_revenue_pct": "capex_to_revenue_pct",
}

PEER_METRIC_TO_SNAPSHOT_FIELD: dict[str, str] = {
    # Exact LiveFactsSnapshot numeric fields
    "price": "price",
    "shares": "shares",
    "net_debt": "net_debt",
    "discount_rate_pct": "discount_rate_pct",
    "market_cap": "market_cap",
    "eps_ttm": "eps_ttm",
    "eps_fy1": "eps_fy1",
    "eps_fy2": "eps_fy2",
    "revenue_ttm": "revenue_ttm",
    "revenue_fy1": "revenue_fy1",
    "revenue_fy2": "revenue_fy2",
    "ttm_pe": "ttm_pe",
    "forward_pe_fy1": "forward_pe_fy1",
    "forward_pe_fy2": "forward_pe_fy2",
    "pe_percentile_5y": "pe_percentile_5y",
    "ev_ntm_sales": "ev_ntm_sales",
    "ev_sales_ttm": "ev_sales_ttm",
    "ev_ebitda_ttm": "ev_ebitda_ttm",
    "pb_now": "pb_now",
    "ps_now": "ps_now",
    "fcf_yield_pct": "fcf_yield_pct",
    "gross_margin_ttm_pct": "gross_margin_ttm_pct",
    "revenue_yoy_pct": "revenue_yoy_pct",
    "fcf_margin_pct": "fcf_margin_pct",
    "capex_to_revenue_pct": "capex_to_revenue_pct",
    "revenue_cagr_3y_pct": "revenue_cagr_3y_pct",
    "rule_of_40": "rule_of_40",
    "sbc_to_fcf_pct": "sbc_to_fcf_pct",
    "cash_runway_months": "cash_runway_months",
    # Canonical shorthand aliases -> exact LiveFactsSnapshot fields
    "pe": "ttm_pe",
    "pb": "pb_now",
    "ps": "ps_now",
    "ev_sales": "ev_sales_ttm",
    "ev_ebitda": "ev_ebitda_ttm",
    "fcf_yield": "fcf_yield_pct",
    "gross_margin": "gross_margin_ttm_pct",
    "gross_margin_pct": "gross_margin_ttm_pct",
    "revenue_growth_pct": "revenue_yoy_pct",
    "revenue_cagr_3y": "revenue_cagr_3y_pct",
    "fcf_margin": "fcf_margin_pct",
}

_EXTERNAL_EVIDENCE_KINDS = frozenset({"filing", "transcript", "article", "dataset"})
_TRACKED_NUMERIC_FIELDS: tuple[str, ...] = (
    "price",
    "shares",
    "net_debt",
    "market_cap",
    "eps_ttm",
    "eps_fy1",
    "eps_fy2",
    "revenue_ttm",
    "revenue_fy1",
    "revenue_fy2",
    "ttm_pe",
    "forward_pe_fy1",
    "forward_pe_fy2",
    "ev_ntm_sales",
    "ev_sales_ttm",
    "ev_ebitda_ttm",
    "pb_now",
    "ps_now",
    "fcf_yield_pct",
    "gross_margin_ttm_pct",
    "revenue_yoy_pct",
    "fcf_margin_pct",
    "capex_to_revenue_pct",
    "revenue_cagr_3y_pct",
    "rule_of_40",
    "sbc_to_fcf_pct",
    "cash_runway_months",
)


def compute_live_facts_hash(live_facts: LiveFactsSnapshot | None) -> str | None:
    """Compute canonical deterministic SHA-256 over symbol, as_of, and sorted non-null facts."""
    if live_facts is None:
        return None
    else:
        pass
    raw = asdict(live_facts)
    symbol = str(raw.pop("symbol", "")).strip().upper()
    as_of = raw.pop("as_of", None)
    non_null_facts: dict[str, Any] = {}
    for key in sorted(raw):
        val = raw[key]
        if val is None:
            continue
        elif isinstance(val, bool):
            non_null_facts[key] = val
        elif isinstance(val, (int, float)):
            fval = float(val)
            if math.isfinite(fval):
                non_null_facts[key] = round(0.0 if fval == 0.0 else fval, 8)
            else:
                continue
        else:
            non_null_facts[key] = str(val)
    canonical_payload = {
        "symbol": symbol,
        "as_of": as_of,
        "facts": non_null_facts,
    }
    encoded = json.dumps(
        canonical_payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _has_tb_facts(facts: LiveFactsSnapshot | None) -> bool:
    if facts is None:
        return False
    else:
        pass
    for attr in _TRACKED_NUMERIC_FIELDS:
        val = getattr(facts, attr, None)
        if (
            isinstance(val, (int, float))
            and not isinstance(val, bool)
            and math.isfinite(float(val))
        ):
            return True
        else:
            pass
    return False


def _is_tracked_snapshot(facts: LiveFactsSnapshot | None) -> bool:
    if facts is None:
        return False
    else:
        return _has_tb_facts(facts) or (facts.as_of is not None and bool(facts.as_of.strip()))


def _is_tb_publisher(publisher: str) -> bool:
    norm = re.sub(r"[^a-z0-9]", "", publisher.lower())
    return norm in {"tb", "tradingboard"} or "tradingboard" in norm


def _has_external_non_tb_evidence(
    refs: tuple[str, ...], ev_by_id: Mapping[str, EvidenceItem]
) -> bool:
    for ref in refs:
        ev = ev_by_id.get(ref.strip())
        if ev is None:
            continue
        elif ev.kind in _EXTERNAL_EVIDENCE_KINDS and not _is_tb_publisher(ev.publisher):
            return True
        else:
            pass
    return False


def _resolve_runway_driver_field(driver: RunwayDriver) -> str | None:
    if driver.metric in RUNWAY_DRIVER_PCT_TO_SNAPSHOT_FIELD:
        if driver.unit == "%":
            return RUNWAY_DRIVER_PCT_TO_SNAPSHOT_FIELD[driver.metric]
        else:
            return None
    elif driver.metric == "eps" and driver.unit == "$":
        if re.search(r"\bFY2\b", driver.label, re.IGNORECASE) is not None:
            return "eps_fy2"
        elif re.search(r"\bFY1\b", driver.label, re.IGNORECASE) is not None:
            return "eps_fy1"
        else:
            return "eps_ttm"
    elif driver.metric == "revenue" and driver.unit == "$":
        if re.search(r"\bFY2\b", driver.label, re.IGNORECASE) is not None:
            return "revenue_fy2"
        elif re.search(r"\bFY1\b", driver.label, re.IGNORECASE) is not None:
            return "revenue_fy1"
        else:
            return "revenue_ttm"
    else:
        return None


def _resolve_peer_metric_field(metric_key: str) -> str | None:
    return PEER_METRIC_TO_SNAPSHOT_FIELD.get(metric_key.strip().lower())


def _within_tolerance(claimed: float, observed: float, *, rel_tol: float, abs_tol: float) -> bool:
    if not (math.isfinite(claimed) and math.isfinite(observed)):
        return False
    else:
        pass
    allowed = max(abs_tol, rel_tol * abs(observed))
    return abs(claimed - observed) <= allowed + 1e-12


def _check_numeric_claim(
    *,
    field_path: str,
    snap_field: str,
    claimed: float,
    snap: LiveFactsSnapshot,
    evidence_refs: tuple[str, ...],
    ev_by_id: Mapping[str, EvidenceItem],
    rel_tol: float,
    abs_tol: float,
    violations: list[DossierGroundingViolation],
) -> None:
    obs_raw = getattr(snap, snap_field, None)
    if (
        isinstance(obs_raw, (int, float))
        and not isinstance(obs_raw, bool)
        and math.isfinite(obs_raw)
    ):
        observed = float(obs_raw)
        if not _within_tolerance(claimed, observed, rel_tol=rel_tol, abs_tol=abs_tol):
            allowed = max(abs_tol, rel_tol * abs(observed))
            violations.append(
                DossierGroundingViolation(
                    code="numeric_fact_mismatch",
                    field=field_path,
                    claimed=claimed,
                    observed=observed,
                    message=(
                        f"{field_path} 声明值 {claimed} 与 TradingBoard 权威值 "
                        f"{snap.symbol}.{snap_field}={observed} 偏差超出容差 ±{allowed:.4g}"
                    ),
                )
            )
        else:
            pass
    else:
        # Authoritative TradingBoard metric is None (missing/unavailable).
        if abs(claimed) <= abs_tol:
            violations.append(
                DossierGroundingViolation(
                    code="null_fact_fabricated",
                    field=field_path,
                    claimed=claimed,
                    observed=None,
                    message=(
                        f"{field_path} 将 TradingBoard 缺失指标 {snap.symbol}.{snap_field}=null "
                        f"填报为 {claimed}（禁止以 0 替代缺失事实）"
                    ),
                )
            )
        elif not _has_external_non_tb_evidence(evidence_refs, ev_by_id):
            violations.append(
                DossierGroundingViolation(
                    code="null_fact_fabricated",
                    field=field_path,
                    claimed=claimed,
                    observed=None,
                    message=(
                        f"{field_path} 声明数值 {claimed}，但 TradingBoard 权威指标 "
                        f"{snap.symbol}.{snap_field} 为 null 且缺少明确的外部非 TB 来源证据引用"
                    ),
                )
            )
        else:
            pass


def verify_dossier_grounding(
    content: DossierContent,
    live_facts: LiveFactsSnapshot | None,
    *,
    peer_facts: Mapping[str, LiveFactsSnapshot] | None = None,
    expected_data_hash: str | None = None,
    rel_tol: float = DEFAULT_GROUNDING_REL_TOL,
    abs_tol: float = DEFAULT_GROUNDING_ABS_TOL,
) -> DossierGroundingResult:
    """Zero-LLM deterministic anti-hallucination & PIT grounding gate for `dossier/1`.

    Enforces 4 hard invariants:
    1. PIT evidence cutoff (`pit_evidence_future_date`): every `evidence[*].as_of`, peer
       `authored_metrics[*].as_of`, and `valuation.pinned.as_of` MUST be `<= research_as_of`.
    2. Non-empty evidence discipline (`empty_evidence` / `pillar_missing_evidence`):
       `len(content.evidence) >= 1` and every `thesis.pillars[*]` cites >= 1 valid evidence ID.
    3. Null-to-zero / missing-fact fabrication (`null_fact_fabricated`): claiming `0`/`0.0` or
       an unsourced numeric value when a tracked TradingBoard metric is `None`.
    4. Numeric fact grounding & `tb_data_hash` binding (`numeric_fact_mismatch` /
       `data_hash_mismatch`): `runway.drivers[*].current` and tracked peer `authored_metrics`
       must match authoritative `LiveFactsSnapshot` within `max(abs_tol, rel_tol * abs(observed))`.
    """
    if not (math.isfinite(rel_tol) and rel_tol >= 0.0):
        raise ValueError(f"rel_tol 必须为非负有限数，收到 {rel_tol!r}")
    else:
        pass
    if not (math.isfinite(abs_tol) and abs_tol >= 0.0):
        raise ValueError(f"abs_tol 必须为非负有限数，收到 {abs_tol!r}")
    else:
        pass

    symbol = content.symbol.strip().upper()
    research_day = _parse_iso_day(content.research_as_of, "research_as_of")
    research_iso = research_day.isoformat()
    violations: list[DossierGroundingViolation] = []

    # 1. Non-empty evidence & PIT cutoff on every evidence item.
    ev_by_id: dict[str, EvidenceItem] = {}
    if len(content.evidence) == 0:
        violations.append(
            DossierGroundingViolation(
                code="empty_evidence",
                field="evidence",
                claimed=0,
                observed=1,
                message="evidence 不可为空数组（研究档案必须至少包含 1 条可核验来源）",
            )
        )
    else:
        for idx, item in enumerate(content.evidence):
            ev_id = item.id.strip()
            if ev_id:
                ev_by_id[ev_id] = item
            else:
                pass
            ev_day = _parse_iso_day(item.as_of, f"evidence[{idx}].as_of")
            if ev_day > research_day:
                violations.append(
                    DossierGroundingViolation(
                        code="pit_evidence_future_date",
                        field=f"evidence[{idx}].as_of",
                        claimed=ev_day.isoformat(),
                        observed=research_iso,
                        message=(
                            f"证据 {ev_id or idx} 日期 {ev_day.isoformat()} 晚于研究截止日 "
                            f"{research_iso}（违反 PIT 截断，禁止混入未来信息）"
                        ),
                    )
                )
            else:
                pass

    # Also enforce PIT cutoff on pinned capital structure snapshot date if declared.
    if content.valuation.pinned is not None and content.valuation.pinned.as_of is not None:
        pinned_day = _parse_iso_day(content.valuation.pinned.as_of, "valuation.pinned.as_of")
        if pinned_day > research_day:
            violations.append(
                DossierGroundingViolation(
                    code="pit_evidence_future_date",
                    field="valuation.pinned.as_of",
                    claimed=pinned_day.isoformat(),
                    observed=research_iso,
                    message=(
                        f"valuation.pinned.as_of ({pinned_day.isoformat()}) 晚于研究截止日 "
                        f"{research_iso}（违反 PIT 截断）"
                    ),
                )
            )
        else:
            pass
    else:
        pass

    # 2. Every core thesis pillar MUST cite >= 1 valid evidence reference.
    for idx, pillar in enumerate(content.thesis.pillars):
        valid_refs = [ref.strip() for ref in pillar.evidence if ref.strip() in ev_by_id]
        if not valid_refs:
            violations.append(
                DossierGroundingViolation(
                    code="pillar_missing_evidence",
                    field=f"thesis.pillars[{idx}].evidence",
                    claimed=list(pillar.evidence),
                    observed=sorted(ev_by_id),
                    message=(
                        f"核心论点支柱 {pillar.id} 必须至少引用 1 条有效 evidence 条目"
                        "（不可为空数组或悬空引用）"
                    ),
                )
            )
        else:
            pass

    # 3 & 4. Numeric grounding & null-fabrication checks on runway drivers and peers.
    checked_metrics = 0
    if _is_tracked_snapshot(live_facts) and live_facts is not None:
        for idx, drv in enumerate(content.runway.drivers):
            snap_field = _resolve_runway_driver_field(drv)
            if snap_field is None:
                continue
            else:
                pass
            checked_metrics += 1
            _check_numeric_claim(
                field_path=f"runway.drivers[{idx}].current",
                snap_field=snap_field,
                claimed=float(drv.current),
                snap=live_facts,
                evidence_refs=drv.evidence,
                ev_by_id=ev_by_id,
                rel_tol=rel_tol,
                abs_tol=abs_tol,
                violations=violations,
            )
    else:
        pass

    norm_peer_facts: dict[str, LiveFactsSnapshot] = {}
    if peer_facts is not None:
        for k, pf_snap in peer_facts.items():
            norm_peer_facts[k.strip().upper()] = pf_snap
    else:
        pass

    for p_idx, peer in enumerate(content.peers.rows):
        psym = peer.symbol.strip().upper()
        pf = norm_peer_facts.get(psym)
        peer_tracked = _is_tracked_snapshot(pf) and pf is not None
        for mkey, am in peer.authored_metrics.items():
            am_day = _parse_iso_day(am.as_of, f"peers.rows[{p_idx}].authored_metrics[{mkey}].as_of")
            if am_day > research_day:
                violations.append(
                    DossierGroundingViolation(
                        code="pit_evidence_future_date",
                        field=f"peers.rows[{p_idx}].authored_metrics[{mkey}].as_of",
                        claimed=am_day.isoformat(),
                        observed=research_iso,
                        message=(
                            f"同业 {psym} 指标 {mkey} 日期 {am_day.isoformat()} 晚于研究截止日 "
                            f"{research_iso}（违反 PIT 截断）"
                        ),
                    )
                )
            else:
                pass
            if not peer_tracked or pf is None:
                continue
            else:
                pass
            snap_field = _resolve_peer_metric_field(mkey)
            if snap_field is None:
                continue
            else:
                pass
            checked_metrics += 1
            am_refs = (am.evidence,) if am.evidence else ()
            _check_numeric_claim(
                field_path=f"peers.rows[{p_idx}].authored_metrics[{mkey}].value",
                snap_field=snap_field,
                claimed=float(am.value),
                snap=pf,
                evidence_refs=am_refs,
                ev_by_id=ev_by_id,
                rel_tol=rel_tol,
                abs_tol=abs_tol,
                violations=violations,
            )

    # 4b. Compute canonical tb_data_hash and verify binding when declared.
    computed_hash = compute_live_facts_hash(live_facts)
    declared_raw = expected_data_hash if expected_data_hash is not None else content.tb_data_hash
    if declared_raw is not None and declared_raw.strip():
        claimed_hash = declared_raw.strip().lower()
        if computed_hash is None or claimed_hash != computed_hash:
            violations.append(
                DossierGroundingViolation(
                    code="data_hash_mismatch",
                    field="tb_data_hash",
                    claimed=claimed_hash,
                    observed=computed_hash,
                    message=(
                        f"tb_data_hash 不匹配：声明 {claimed_hash[:12]}...，"
                        f"当前权威事实快照为 "
                        f"{(computed_hash[:12] + '...') if computed_hash else 'null'}"
                    ),
                )
            )
        else:
            pass
    else:
        pass

    return DossierGroundingResult(
        ok=len(violations) == 0,
        symbol=symbol,
        research_as_of=research_iso,
        tb_data_hash=computed_hash,
        checked_metrics=checked_metrics,
        violations=tuple(violations),
    )
