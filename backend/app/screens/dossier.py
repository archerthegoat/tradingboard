"""Valuation Research Dossier (`dossier/1`) HTTP API & live evaluation adapter.

Published dossiers store structured fundamental research conclusions in the gitignored
runtime SQLite database (`valuation_dossiers`). Every Pydantic input layer uses
`extra="forbid"` and delegates structural, monotonicity, and privacy/position lint checks
to pure `app.domain.dossier`.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer

from app.data import store
from app.deps import (
    Conn,
    Now,
    ReadConn,
    _configured_tokens,
    _request_presents_agent_token,
    _request_presents_human_token,
    check_write_token,
    enforce_cli_human_privilege,
    require_human_privilege,
    require_write_token,
    resolve_request_actor,
)
from app.domain import dossier as d
from app.domain import valuation as v
from app.screens import memo
from app.screens.valuation import ValuationFactsRow, _validate_iso_day, read_valuation_facts
from app.universe import NON_STOCK_UNIVERSE

router = APIRouter()

VALID_STATE_FILTERS = frozenset({"fired", "review_due", "stale", "fresh", "unknown"})
MAX_RESEARCH_META_BYTES = 32 * 1024
MAX_PLAYBOOK_THESIS_CHARS = 24_000
MAX_PLAYBOOK_PROOFS_BYTES = 16 * 1024
SECTOR_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$")

DossierDecideAction = Literal["approve", "reject", "ignore"]
PlaybookStatus = Literal["pending_review", "active", "archived"]
PlaybookDecideAction = Literal["approve", "archive", "reject"]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ThesisPillarModel(_StrictModel):
    id: str
    title: str
    detail: str
    evidence: list[str] = Field(default_factory=list)


class DossierThesisModel(_StrictModel):
    summary: str
    pillars: list[ThesisPillarModel]
    variant_perception: str


class RunwayDriverModel(_StrictModel):
    metric: d.RunwayMetric
    label: str
    current: float
    target: float
    unit: d.RunwayUnit
    by: str
    evidence: list[str] = Field(default_factory=list)


class RunwayCatalystModel(_StrictModel):
    window_start: str
    window_end: str
    label: str
    skew: d.CatalystSkew
    links: list[d.ScenarioCase] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)


class DossierRunwayModel(_StrictModel):
    horizon_months: Literal[12, 24, 36]
    drivers: list[RunwayDriverModel] = Field(default_factory=list)
    catalysts: list[RunwayCatalystModel] = Field(default_factory=list)


class AuthoredMetricModel(_StrictModel):
    value: float
    as_of: str
    evidence: str | None = None


class PeerEntryModel(_StrictModel):
    symbol: str
    role: d.PeerRole
    rationale: str
    authored_metrics: dict[str, AuthoredMetricModel] = Field(default_factory=dict)


class DossierPeersModel(_StrictModel):
    basis: v.CalcMethod
    rows: list[PeerEntryModel] = Field(default_factory=list)


class PinnedCapitalModel(_StrictModel):
    net_debt: float | None = None
    shares: float | None = None
    as_of: str | None = None


class ScenarioSpecModel(_StrictModel):
    probability: float
    multiple: float
    driver_value: float
    driver_label: str
    narrative: str
    declared_target: float | None = None


class DossierScenariosModel(_StrictModel):
    bear: ScenarioSpecModel
    base: ScenarioSpecModel
    bull: ScenarioSpecModel


class DossierValuationModel(_StrictModel):
    method: v.CalcMethod
    target_horizon: str
    capital_structure: d.CapitalStructureMode = "live"
    pinned: PinnedCapitalModel | None = None
    scenarios: DossierScenariosModel
    discount_rate: float | None = None
    terminal_growth: float = v.TERMINAL_GROWTH
    years: int = 5


class MetricTriggerCheckModel(_StrictModel):
    kind: Literal["metric"]
    metric: str
    op: str
    value: float | str


class ManualTriggerCheckModel(_StrictModel):
    kind: Literal["manual"]
    check_by: str


class DossierTriggerModel(_StrictModel):
    id: str
    effect: d.TriggerEffect
    check: MetricTriggerCheckModel | ManualTriggerCheckModel = Field(discriminator="kind")
    label: str
    review_note: str


class EvidenceItemModel(_StrictModel):
    id: str
    kind: d.EvidenceKind
    title: str
    publisher: str
    as_of: str
    url: str | None = None


class DossierInput(_StrictModel):
    schema_version: Literal["dossier/1"] = "dossier/1"
    symbol: str
    title: str
    source_label: str
    research_as_of: str
    review_by: str
    business_model: v.BusinessModel
    thesis: DossierThesisModel
    runway: DossierRunwayModel
    peers: DossierPeersModel
    valuation: DossierValuationModel
    triggers: list[DossierTriggerModel]
    evidence: list[EvidenceItemModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    tb_data_hash: str | None = None


class PutDossierRequest(DossierInput):
    """Strict `PUT /api/valuation/dossiers/{symbol}` payload extending `dossier/1`."""

    submit_as_pending: bool = False
    delta_summary: dict[str, Any] | None = None
    critic: dict[str, Any] | None = None
    trigger_reason: str | None = None


class StoredDossierMeta(BaseModel):
    schema_version: str
    symbol: str
    title: str
    source_label: str
    research_as_of: str
    review_by: str
    business_model: v.BusinessModel
    thesis: DossierThesisModel
    runway: DossierRunwayModel
    peers: DossierPeersModel
    valuation: DossierValuationModel
    triggers: list[DossierTriggerModel]
    evidence: list[EvidenceItemModel]
    limitations: list[str]
    tb_data_hash: str | None = None
    version: int
    status: d.DossierWorkflowStatus
    published_at: str
    price_at_publish: float | None
    price_as_of_at_publish: str | None
    content_sha256: str
    dossier_version: str
    delta_summary: dict[str, Any] | None = None
    critic: dict[str, Any] | None = None
    trigger_reason: str | None = None
    reviewed_at: str | None = None
    review_note: str | None = None

    @model_serializer(mode="wrap")
    def _serialize_compact_workflow_meta(self, handler: Any) -> dict[str, Any]:
        out: dict[str, Any] = handler(self)
        for key in ("delta_summary", "critic", "trigger_reason", "reviewed_at", "review_note"):
            if out.get(key) is None:
                out.pop(key, None)
            else:
                pass
        return out


class LiveScenarioTargetModel(BaseModel):
    target_price: float | None
    upside_pct: float | None
    declared_target: float | None
    declared_mismatch_pct: float | None


class LiveTargetsModel(BaseModel):
    bear: LiveScenarioTargetModel
    base: LiveScenarioTargetModel
    bull: LiveScenarioTargetModel


class LiveProbWeightedModel(BaseModel):
    target_price: float | None
    upside_pct: float | None


class LiveConsensusGapModel(BaseModel):
    driver_label: str
    author: float
    consensus: float
    gap_pct: float
    source: str


class LiveTriggerEvalModel(BaseModel):
    id: str
    effect: d.TriggerEffect
    label: str
    review_note: str
    kind: Literal["metric", "manual"]
    state: d.TriggerState
    observed: float | str | None
    observed_as_of: str | None


class LiveFreshnessModel(BaseModel):
    days_since_research: int
    review_overdue: bool
    earnings_since_research: bool
    filing_since_research: bool = False
    price_drift_pct: float | None
    price_drifted: bool
    state: d.FreshnessState


class LivePeerMetricCellModel(BaseModel):
    value: float | None
    source: d.PeerMetricSource
    as_of: str | None


class LivePeerRowModel(BaseModel):
    symbol: str
    role: d.PeerRole
    rationale: str
    in_tb: bool
    as_of: str | None
    metrics: dict[str, float | None]
    authored_metrics: dict[str, AuthoredMetricModel]
    resolved_metrics: dict[str, LivePeerMetricCellModel] = Field(default_factory=dict)


class DossierLiveModel(BaseModel):
    as_of: str | None
    price: float | None
    targets: LiveTargetsModel
    prob_weighted: LiveProbWeightedModel
    range_position_pct: float | None
    consensus_gap: LiveConsensusGapModel | None
    triggers: list[LiveTriggerEvalModel]
    freshness: LiveFreshnessModel
    peers: list[LivePeerRowModel]
    warnings: list[str]


class DossierViewResponse(BaseModel):
    dossier: StoredDossierMeta
    live: DossierLiveModel


class DossierValidateResponse(BaseModel):
    valid: bool
    dossier_version: str
    content_sha256: str
    dossier: DossierInput
    live: DossierLiveModel


class DossierGroundingViolationModel(BaseModel):
    code: d.GroundingViolationCode
    field: str
    claimed: Any
    observed: Any
    message: str


class DossierGroundingResponse(BaseModel):
    ok: bool
    symbol: str
    research_as_of: str
    tb_data_hash: str | None
    checked_metrics: int
    violations: list[DossierGroundingViolationModel]


class DossierSummaryItem(BaseModel):
    symbol: str
    version: int
    status: d.DossierStatus
    title: str
    source_label: str
    business_model: v.BusinessModel
    method: v.CalcMethod
    research_as_of: str
    review_by: str
    published_at: str
    price: float | None
    bear_target: float | None
    base_target: float | None
    bull_target: float | None
    base_upside_pct: float | None
    prob_weighted_target: float | None
    prob_weighted_upside_pct: float | None
    range_position_pct: float | None
    fired_trigger_count: int
    invalidate_fired_count: int
    unknown_trigger_count: int
    manual_review_due_count: int
    freshness_state: d.FreshnessState
    earnings_since_research: bool
    filing_since_research: bool = False
    review_overdue: bool
    price_drift_pct: float | None
    price_drifted: bool


class DossierListResponse(BaseModel):
    dossier_version: str
    as_of: str | None
    items: list[DossierSummaryItem]


class DossierVersionSummary(BaseModel):
    version: int
    status: d.DossierWorkflowStatus
    title: str
    source_label: str
    research_as_of: str
    review_by: str
    published_at: str
    price_at_publish: float | None
    price_as_of_at_publish: str | None
    content_sha256: str
    method: v.CalcMethod
    bear_multiple: float | None = None
    base_multiple: float | None = None
    bull_multiple: float | None = None
    base_driver_label: str | None = None
    base_driver_value: float | None = None
    base_declared_target: float | None = None
    pillar_count: int = 0
    trigger_count: int = 0


class DossierVersionsResponse(BaseModel):
    symbol: str
    versions: list[DossierVersionSummary]


class ActiveBaselineComparisonModel(BaseModel):
    version: int
    title: str
    research_as_of: str
    published_at: str
    method: v.CalcMethod
    bear_target: float | None
    base_target: float | None
    bull_target: float | None
    prob_weighted_target: float | None
    base_multiple: float | None = None
    base_driver_value: float | None = None
    content_sha256: str


class PendingDossierTargetDeltaModel(BaseModel):
    bear_target_delta_pct: float | None = None
    base_target_delta_pct: float | None = None
    bull_target_delta_pct: float | None = None
    prob_weighted_delta_pct: float | None = None


class PendingDossierItem(BaseModel):
    symbol: str
    version: int
    status: Literal["pending_review"] = "pending_review"
    title: str
    source_label: str
    business_model: v.BusinessModel
    method: v.CalcMethod
    research_as_of: str
    review_by: str
    published_at: str
    content_sha256: str
    trigger_reason: str | None = None
    delta_summary: dict[str, Any] | None = None
    critic: dict[str, Any] | None = None
    price: float | None = None
    bear_target: float | None = None
    base_target: float | None = None
    bull_target: float | None = None
    base_upside_pct: float | None = None
    prob_weighted_target: float | None = None
    prob_weighted_upside_pct: float | None = None
    dossier: StoredDossierMeta
    live: DossierLiveModel
    active_baseline: ActiveBaselineComparisonModel | None = None
    target_delta: PendingDossierTargetDeltaModel | None = None


class PendingDossierListResponse(BaseModel):
    dossier_version: str
    as_of: str | None
    count: int
    items: list[PendingDossierItem]


class DecideDossierRequest(_StrictModel):
    version: int = Field(ge=1)
    action: DossierDecideAction
    note: str | None = None


class DecideDossierResponse(BaseModel):
    symbol: str
    version: int
    action: DossierDecideAction
    status: d.DossierWorkflowStatus
    superseded_version: int | None = None
    reviewed_at: str
    review_note: str | None = None
    generation: int
    dossier: StoredDossierMeta


class PutSectorPlaybookRequest(_StrictModel):
    title: str
    primary_multiple: str
    secondary_drivers: list[str] = Field(default_factory=list)
    peer_symbols: list[str] = Field(default_factory=list)
    thesis_md: str
    three_proofs: dict[str, Any] | list[Any] = Field(default_factory=dict)
    status: Literal["pending_review", "active"] = "pending_review"
    actor: str | None = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return d.lint_research_text(value, "title", max_len=200)

    @field_validator("primary_multiple")
    @classmethod
    def validate_primary_multiple(cls, value: str) -> str:
        return d.lint_research_text(value, "primary_multiple", max_len=80)

    @field_validator("secondary_drivers")
    @classmethod
    def validate_secondary_drivers(cls, items: list[str]) -> list[str]:
        if len(items) > 20:
            raise ValueError("secondary_drivers 最多允许 20 项")
        else:
            pass
        out: list[str] = []
        for idx, raw in enumerate(items):
            cleaned = d.lint_research_text(raw, f"secondary_drivers[{idx}]", max_len=120)
            out.append(cleaned)
        return out

    @field_validator("peer_symbols")
    @classmethod
    def validate_peer_symbols(cls, items: list[str]) -> list[str]:
        if len(items) > 30:
            raise ValueError("peer_symbols 最多允许 30 个代码")
        else:
            pass
        out: list[str] = []
        seen: set[str] = set()
        for raw in items:
            sym = raw.strip().upper()
            if not sym:
                continue
            else:
                pass
            if d.SYMBOL_RE.fullmatch(sym) is None:
                raise ValueError(f"peer_symbols 包含无效代码：{raw!r}")
            else:
                pass
            if sym not in seen:
                seen.add(sym)
                out.append(sym)
            else:
                pass
        return out

    @field_validator("thesis_md")
    @classmethod
    def validate_thesis_md(cls, value: str) -> str:
        return d.lint_research_text(value, "thesis_md", max_len=MAX_PLAYBOOK_THESIS_CHARS)

    @field_validator("three_proofs")
    @classmethod
    def validate_three_proofs(cls, value: dict[str, Any] | list[Any]) -> dict[str, Any] | list[Any]:
        d.lint_research_json_value(value, "three_proofs")
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_PLAYBOOK_PROOFS_BYTES:
            raise ValueError(f"three_proofs JSON 体积超过上限 {MAX_PLAYBOOK_PROOFS_BYTES} 字节")
        else:
            return value


class SectorPlaybookItem(BaseModel):
    sector_key: str
    title: str
    primary_multiple: str
    secondary_drivers: list[str]
    peer_symbols: list[str]
    thesis_md: str
    three_proofs: dict[str, Any] | list[Any]
    status: PlaybookStatus
    version: int
    actor: str
    updated_at: str


class SectorPlaybookListResponse(BaseModel):
    count: int
    items: list[SectorPlaybookItem]


class DecideSectorPlaybookRequest(_StrictModel):
    action: PlaybookDecideAction
    actor: str | None = None


class DecideSectorPlaybookResponse(BaseModel):
    playbook: SectorPlaybookItem
    action: PlaybookDecideAction
    generation: int


def _check_write_token(
    x_tb_write_token: str | None,
    authorization: str | None,
) -> None:
    check_write_token(x_tb_write_token, authorization)


def _is_agent_caller(request: Request | None) -> bool:
    """True when request presents `TB_AGENT_TOKEN`, `X-TB-Agent-Token`, or `X-TB-Actor: agent`."""
    if request is None:
        return False
    else:
        pass
    actor_hdr = (request.headers.get("X-TB-Actor") or "").strip().lower()
    if actor_hdr == "agent":
        return True
    else:
        pass
    agent_tok, human_tok, _ = _configured_tokens()
    if _request_presents_agent_token(request, agent_tok):
        return True
    else:
        pass
    if (request.headers.get("X-TB-Agent-Token") or "").strip():
        return True
    else:
        pass
    if _request_presents_human_token(request, human_tok, agent_tok):
        return False
    else:
        return False


def _parse_if_match(raw: str | None) -> int | None:
    if raw is None or not raw.strip():
        return None
    else:
        pass
    cleaned = raw.strip()
    if cleaned.startswith("W/"):
        cleaned = cleaned[2:].strip()
    else:
        pass
    if len(cleaned) >= 2 and cleaned[0] == '"' and cleaned[-1] == '"':
        cleaned = cleaned[1:-1].strip()
    else:
        pass
    if not cleaned.isdigit():
        raise HTTPException(412, f"If-Match 必须为非负整数版本号，收到 {raw!r}")
    else:
        return int(cleaned)


def _to_domain_content(inp: DossierInput) -> d.DossierContent:
    return d.parse_content_dict(
        inp.model_dump(exclude={"submit_as_pending", "delta_summary", "critic", "trigger_reason"})
    )


def _row_field(row: sqlite3.Row, key: str) -> Any:
    try:
        return row[key]
    except (IndexError, KeyError):
        return None


def _parse_optional_json_dict(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    else:
        pass
    text_val = str(raw).strip()
    if not text_val:
        return None
    else:
        pass
    parsed = json.loads(text_val)
    if isinstance(parsed, dict):
        return parsed
    else:
        return None


def _serialize_optional_research_dict(
    value: dict[str, Any] | None,
    field: str,
) -> str | None:
    if value is None:
        return None
    else:
        pass
    d.lint_research_json_value(value, field)
    serialized = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if len(serialized.encode("utf-8")) > MAX_RESEARCH_META_BYTES:
        raise ValueError(f"{field} JSON 体积超过上限 {MAX_RESEARCH_META_BYTES} 字节")
    else:
        return serialized


def _validate_sector_key(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned or SECTOR_KEY_RE.fullmatch(cleaned) is None:
        raise HTTPException(
            422, f"sector_key 格式无效：{raw!r}（仅允许字母/数字/下划线/短横线/点，最长 64 字符）"
        )
    else:
        return cleaned


def _row_to_stored_meta(row: sqlite3.Row, content: d.DossierContent) -> StoredDossierMeta:
    return StoredDossierMeta(
        **d.canonical_content_dict(content),
        version=int(row["version"]),
        status=row["status"],
        published_at=str(row["published_at"]),
        price_at_publish=(
            float(row["price_at_publish"]) if row["price_at_publish"] is not None else None
        ),
        price_as_of_at_publish=(
            str(row["price_as_of_at_publish"]) if row["price_as_of_at_publish"] else None
        ),
        content_sha256=str(row["content_sha256"]),
        dossier_version=d.DOSSIER_VERSION,
        delta_summary=_parse_optional_json_dict(_row_field(row, "delta_summary_json")),
        critic=_parse_optional_json_dict(_row_field(row, "critic_json")),
        trigger_reason=(
            str(_row_field(row, "trigger_reason"))
            if _row_field(row, "trigger_reason") is not None
            else None
        ),
        reviewed_at=(
            str(_row_field(row, "reviewed_at"))
            if _row_field(row, "reviewed_at") is not None
            else None
        ),
        review_note=(
            str(_row_field(row, "review_note"))
            if _row_field(row, "review_note") is not None
            else None
        ),
    )


def _row_to_playbook_item(row: sqlite3.Row) -> SectorPlaybookItem:
    drivers_raw = json.loads(str(row["secondary_drivers_json"]))
    peers_raw = json.loads(str(row["peer_symbols_json"]))
    proofs_raw = json.loads(str(row["three_proofs_json"]))
    return SectorPlaybookItem(
        sector_key=str(row["sector_key"]),
        title=str(row["title"]),
        primary_multiple=str(row["primary_multiple"]),
        secondary_drivers=[str(x) for x in drivers_raw] if isinstance(drivers_raw, list) else [],
        peer_symbols=[str(x) for x in peers_raw] if isinstance(peers_raw, list) else [],
        thesis_md=str(row["thesis_md"]),
        three_proofs=proofs_raw if isinstance(proofs_raw, (dict, list)) else {},
        status=row["status"],
        version=int(row["version"]),
        actor=str(row["actor"]),
        updated_at=str(row["updated_at"]),
    )


def _facts_snapshot(row: ValuationFactsRow) -> d.LiveFactsSnapshot:
    return d.LiveFactsSnapshot(
        symbol=row.symbol,
        as_of=row.as_of or row.data_date,
        price=row.price,
        shares=row.shares,
        net_debt=row.net_debt,
        discount_rate_pct=row.discount_rate_pct,
        eps_fy1=row.eps_fy1,
        eps_fy2=row.eps_fy2,
        revenue_fy1=row.revenue_fy1,
        revenue_fy2=row.revenue_fy2,
        estimates_source=row.estimates_source,
        ttm_pe=row.ttm_pe,
        forward_pe_fy1=row.forward_pe_fy1,
        forward_pe_fy2=row.forward_pe_fy2,
        pe_percentile_5y=row.pe_5y.percentile_5y,
        ev_ntm_sales=row.ev_ntm_sales,
        ev_sales_ttm=row.ev_sales_ttm,
        ev_ebitda_ttm=row.ev_ebitda_ttm,
        pb_now=row.pb_now,
        fcf_yield_pct=row.fcf_yield_pct,
        gross_margin_ttm_pct=row.gross_margin_ttm_pct,
        revenue_yoy_pct=row.revenue_yoy_pct,
        fcf_margin_pct=row.fcf_margin_pct,
        rule_of_40=row.rule_of_40,
        sbc_to_fcf_pct=row.sbc_to_fcf_pct,
        cash_runway_months=row.cash_runway_months,
        eps_rev_30d_direction=row.eps_revisions.rev_30d.direction,
        eps_rev_90d_direction=row.eps_revisions.rev_90d.direction,
        ps_now=row.ps_now,
        market_cap=row.market_cap,
        eps_ttm=row.eps_ttm,
        revenue_ttm=row.revenue_ttm,
        capex_to_revenue_pct=row.capex_to_revenue_pct,
        revenue_cagr_3y_pct=row.reverse_dcf_range.revenue_cagr_3y_pct,
    )


def _load_facts_map(
    conn: sqlite3.Connection | None,
    now: datetime,
    symbols: list[str],
    *,
    as_of: str | None,
) -> tuple[str, dict[str, d.LiveFactsSnapshot]]:
    if conn is None or not symbols:
        return as_of or now.date().isoformat(), {}
    else:
        pass
    unique_syms = list(dict.fromkeys(symbols))
    screen = read_valuation_facts(conn, now, symbols=unique_syms, as_of=as_of)
    eval_as_of = as_of or screen.as_of or now.date().isoformat()
    out = {row.symbol: _facts_snapshot(row) for row in screen.rows}
    return eval_as_of, out


def _live_to_model(ev: d.DossierLiveEval) -> DossierLiveModel:
    return DossierLiveModel(
        as_of=ev.as_of,
        price=ev.price,
        targets=LiveTargetsModel(
            bear=LiveScenarioTargetModel(
                target_price=ev.targets["bear"].target_price,
                upside_pct=ev.targets["bear"].upside_pct,
                declared_target=ev.targets["bear"].declared_target,
                declared_mismatch_pct=ev.targets["bear"].declared_mismatch_pct,
            ),
            base=LiveScenarioTargetModel(
                target_price=ev.targets["base"].target_price,
                upside_pct=ev.targets["base"].upside_pct,
                declared_target=ev.targets["base"].declared_target,
                declared_mismatch_pct=ev.targets["base"].declared_mismatch_pct,
            ),
            bull=LiveScenarioTargetModel(
                target_price=ev.targets["bull"].target_price,
                upside_pct=ev.targets["bull"].upside_pct,
                declared_target=ev.targets["bull"].declared_target,
                declared_mismatch_pct=ev.targets["bull"].declared_mismatch_pct,
            ),
        ),
        prob_weighted=LiveProbWeightedModel(
            target_price=ev.prob_weighted.target_price,
            upside_pct=ev.prob_weighted.upside_pct,
        ),
        range_position_pct=ev.range_position_pct,
        consensus_gap=(
            LiveConsensusGapModel(
                driver_label=ev.consensus_gap.driver_label,
                author=ev.consensus_gap.author,
                consensus=ev.consensus_gap.consensus,
                gap_pct=ev.consensus_gap.gap_pct,
                source=ev.consensus_gap.source,
            )
            if ev.consensus_gap is not None
            else None
        ),
        triggers=[
            LiveTriggerEvalModel(
                id=t.id,
                effect=t.effect,
                label=t.label,
                review_note=t.review_note,
                kind=t.kind,
                state=t.state,
                observed=t.observed,
                observed_as_of=t.observed_as_of,
            )
            for t in ev.triggers
        ],
        freshness=LiveFreshnessModel(
            days_since_research=ev.freshness.days_since_research,
            review_overdue=ev.freshness.review_overdue,
            earnings_since_research=ev.freshness.earnings_since_research,
            filing_since_research=ev.freshness.filing_since_research,
            price_drift_pct=ev.freshness.price_drift_pct,
            price_drifted=ev.freshness.price_drifted,
            state=ev.freshness.state,
        ),
        peers=[
            LivePeerRowModel(
                symbol=p.symbol,
                role=p.role,
                rationale=p.rationale,
                in_tb=p.in_tb,
                as_of=p.as_of,
                metrics=dict(p.metrics),
                authored_metrics={
                    k: AuthoredMetricModel(value=mv.value, as_of=mv.as_of, evidence=mv.evidence)
                    for k, mv in p.authored_metrics.items()
                },
                resolved_metrics={
                    k: LivePeerMetricCellModel(value=cv.value, source=cv.source, as_of=cv.as_of)
                    for k, cv in p.resolved_metrics.items()
                },
            )
            for p in ev.peers
        ],
        warnings=list(ev.warnings),
    )


def _row_to_view(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    now: datetime,
    *,
    as_of: str | None = None,
) -> DossierViewResponse:
    raw = json.loads(str(row["content_json"]))
    content = d.parse_content_dict(raw)
    want_syms = [content.symbol, *(p.symbol for p in content.peers.rows)]
    eval_as_of, facts_map = _load_facts_map(conn, now, want_syms, as_of=as_of)
    earnings_since = store.has_earnings_between(
        conn, content.symbol, content.research_as_of, eval_as_of
    )
    filing_since = store.has_sec_filing_between(
        conn, content.symbol, content.research_as_of, eval_as_of
    )
    live_eval = d.evaluate_dossier_live(
        content,
        facts_map.get(content.symbol),
        as_of=eval_as_of,
        earnings_since_research=earnings_since,
        filing_since_research=filing_since,
        price_at_publish=(
            float(row["price_at_publish"]) if row["price_at_publish"] is not None else None
        ),
        peer_facts_map=facts_map,
    )
    meta = _row_to_stored_meta(row, content)
    return DossierViewResponse(dossier=meta, live=_live_to_model(live_eval))


def _parse_state_filters(raw: str | None) -> set[str]:
    if raw is None or not raw.strip():
        return set()
    else:
        pass
    out: set[str] = set()
    for part in raw.split(","):
        tok = part.strip().lower()
        if not tok:
            continue
        elif tok not in VALID_STATE_FILTERS:
            raise ValueError(
                f"无效状态筛选 {tok!r}：仅支持 {', '.join(sorted(VALID_STATE_FILTERS))}"
            )
        else:
            out.add(tok)
    return out


def _matches_state_filters(item: DossierSummaryItem, states: set[str]) -> bool:
    if not states:
        return True
    else:
        pass
    if "fired" in states and item.fired_trigger_count > 0:
        return True
    else:
        pass
    if "unknown" in states and item.unknown_trigger_count > 0:
        return True
    else:
        pass
    if "review_due" in states and (
        item.freshness_state == "review_due" or item.manual_review_due_count > 0
    ):
        return True
    else:
        pass
    if "stale" in states and item.freshness_state == "stale":
        return True
    else:
        pass
    if (
        "fresh" in states
        and item.freshness_state == "fresh"
        and item.fired_trigger_count == 0
        and item.manual_review_due_count == 0
    ):
        return True
    else:
        pass
    return False


def read_dossier_list(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    state: str | None = None,
    include_archived: bool = False,
    as_of: str | None = None,
) -> DossierListResponse:
    """Read-only list of published dossiers with live upside, trigger counts, and freshness."""
    validated_as_of = _validate_iso_day(as_of)
    states = _parse_state_filters(state)
    rows = store.list_latest_dossiers(conn, include_archived=include_archived)
    if not rows:
        return DossierListResponse(
            dossier_version=d.DOSSIER_VERSION,
            as_of=validated_as_of,
            items=[],
        )
    else:
        pass

    parsed: list[tuple[sqlite3.Row, d.DossierContent]] = [
        (r, d.parse_content_dict(json.loads(str(r["content_json"])))) for r in rows
    ]
    symbols = [c.symbol for _, c in parsed]
    eval_as_of, facts_map = _load_facts_map(conn, now, symbols, as_of=validated_as_of)

    items: list[DossierSummaryItem] = []
    for row, content in parsed:
        earnings_since = store.has_earnings_between(
            conn, content.symbol, content.research_as_of, eval_as_of
        )
        filing_since = store.has_sec_filing_between(
            conn, content.symbol, content.research_as_of, eval_as_of
        )
        live = d.evaluate_dossier_live(
            content,
            facts_map.get(content.symbol),
            as_of=eval_as_of,
            earnings_since_research=earnings_since,
            filing_since_research=filing_since,
            price_at_publish=(
                float(row["price_at_publish"]) if row["price_at_publish"] is not None else None
            ),
        )
        fired_cnt = sum(1 for t in live.triggers if t.state == "fired")
        inv_fired = sum(1 for t in live.triggers if t.state == "fired" and t.effect == "invalidate")
        unknown_cnt = sum(1 for t in live.triggers if t.state == "unknown")
        manual_due = sum(1 for t in live.triggers if t.state == "review_due")
        summary = DossierSummaryItem(
            symbol=content.symbol,
            version=int(row["version"]),
            status=row["status"],
            title=content.title,
            source_label=content.source_label,
            business_model=content.business_model,
            method=content.valuation.method,
            research_as_of=content.research_as_of,
            review_by=content.review_by,
            published_at=str(row["published_at"]),
            price=live.price,
            bear_target=live.targets["bear"].target_price,
            base_target=live.targets["base"].target_price,
            bull_target=live.targets["bull"].target_price,
            base_upside_pct=live.targets["base"].upside_pct,
            prob_weighted_target=live.prob_weighted.target_price,
            prob_weighted_upside_pct=live.prob_weighted.upside_pct,
            range_position_pct=live.range_position_pct,
            fired_trigger_count=fired_cnt,
            invalidate_fired_count=inv_fired,
            unknown_trigger_count=unknown_cnt,
            manual_review_due_count=manual_due,
            freshness_state=live.freshness.state,
            earnings_since_research=live.freshness.earnings_since_research,
            filing_since_research=live.freshness.filing_since_research,
            review_overdue=live.freshness.review_overdue,
            price_drift_pct=live.freshness.price_drift_pct,
            price_drifted=live.freshness.price_drifted,
        )
        if _matches_state_filters(summary, states):
            items.append(summary)
        else:
            pass

    return DossierListResponse(dossier_version=d.DOSSIER_VERSION, as_of=eval_as_of, items=items)


def read_dossier_view(
    conn: sqlite3.Connection,
    symbol: str,
    now: datetime,
    *,
    version: int | None = None,
    include_archived: bool = False,
    as_of: str | None = None,
) -> DossierViewResponse | None:
    validated_as_of = _validate_iso_day(as_of)
    sym = symbol.strip().upper()
    if version is not None:
        row = store.get_dossier_version(conn, sym, version)
    elif include_archived:
        row = store.get_active_dossier(conn, sym) or store.get_latest_dossier(
            conn, sym, statuses=("active", "archived")
        )
    else:
        row = store.get_active_dossier(conn, sym)
    if row is None:
        return None
    else:
        return _row_to_view(conn, row, now, as_of=validated_as_of)


def read_dossier_versions(conn: sqlite3.Connection, symbol: str) -> DossierVersionsResponse | None:
    sym = symbol.strip().upper()
    rows = store.list_dossier_versions(conn, sym)
    if not rows:
        return None
    else:
        pass
    out: list[DossierVersionSummary] = []
    for row in rows:
        raw: dict[str, Any] = json.loads(str(row["content_json"]))
        val_raw = raw.get("valuation") if isinstance(raw.get("valuation"), dict) else {}
        sc_raw = val_raw.get("scenarios") if isinstance(val_raw.get("scenarios"), dict) else {}
        bear_sc = sc_raw.get("bear") if isinstance(sc_raw.get("bear"), dict) else {}
        base_sc = sc_raw.get("base") if isinstance(sc_raw.get("base"), dict) else {}
        bull_sc = sc_raw.get("bull") if isinstance(sc_raw.get("bull"), dict) else {}
        thesis_raw = raw.get("thesis") if isinstance(raw.get("thesis"), dict) else {}
        pillars_raw = (
            thesis_raw.get("pillars") if isinstance(thesis_raw.get("pillars"), list) else []
        )
        triggers_raw = raw.get("triggers") if isinstance(raw.get("triggers"), list) else []
        method_val = str(val_raw.get("method", "forward_pe"))
        if method_val not in v.VALID_CALC_METHODS:
            method_val = "forward_pe"
        else:
            pass
        out.append(
            DossierVersionSummary(
                version=int(row["version"]),
                status=row["status"],
                title=str(raw.get("title", "")),
                source_label=str(row["source_label"]),
                research_as_of=str(row["research_as_of"]),
                review_by=str(raw.get("review_by", "")),
                published_at=str(row["published_at"]),
                price_at_publish=(
                    float(row["price_at_publish"]) if row["price_at_publish"] is not None else None
                ),
                price_as_of_at_publish=(
                    str(row["price_as_of_at_publish"]) if row["price_as_of_at_publish"] else None
                ),
                content_sha256=str(row["content_sha256"]),
                method=method_val,  # type: ignore[arg-type]
                bear_multiple=(
                    float(bear_sc["multiple"]) if bear_sc.get("multiple") is not None else None
                ),
                base_multiple=(
                    float(base_sc["multiple"]) if base_sc.get("multiple") is not None else None
                ),
                bull_multiple=(
                    float(bull_sc["multiple"]) if bull_sc.get("multiple") is not None else None
                ),
                base_driver_label=(
                    str(base_sc["driver_label"]) if base_sc.get("driver_label") else None
                ),
                base_driver_value=(
                    float(base_sc["driver_value"])
                    if base_sc.get("driver_value") is not None
                    else None
                ),
                base_declared_target=(
                    float(base_sc["declared_target"])
                    if base_sc.get("declared_target") is not None
                    else None
                ),
                pillar_count=len(pillars_raw),
                trigger_count=len(triggers_raw),
            )
        )
    return DossierVersionsResponse(symbol=sym, versions=out)


def read_pending_dossiers(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    symbol: str | None = None,
    as_of: str | None = None,
) -> PendingDossierListResponse:
    """Return all `pending_review` dossiers with parsed delta/critic and active baseline diff."""
    validated_as_of = _validate_iso_day(as_of)
    sym_filter = symbol.strip().upper() if symbol and symbol.strip() else None
    pending_rows = store.list_pending_dossiers(conn, symbol=sym_filter)
    if not pending_rows:
        return PendingDossierListResponse(
            dossier_version=d.DOSSIER_VERSION,
            as_of=validated_as_of,
            count=0,
            items=[],
        )
    else:
        pass

    parsed_pending: list[tuple[sqlite3.Row, d.DossierContent]] = [
        (r, d.parse_content_dict(json.loads(str(r["content_json"])))) for r in pending_rows
    ]
    unique_syms = list(dict.fromkeys(c.symbol for _, c in parsed_pending))
    active_by_sym: dict[str, tuple[sqlite3.Row, d.DossierContent]] = {}
    want_syms: list[str] = []
    for _, content in parsed_pending:
        want_syms.append(content.symbol)
        want_syms.extend(p.symbol for p in content.peers.rows)
    for sym in unique_syms:
        arow = store.get_active_dossier(conn, sym)
        if arow is not None:
            acontent = d.parse_content_dict(json.loads(str(arow["content_json"])))
            active_by_sym[sym] = (arow, acontent)
            want_syms.extend(p.symbol for p in acontent.peers.rows)
        else:
            pass

    eval_as_of, facts_map = _load_facts_map(conn, now, want_syms, as_of=validated_as_of)

    active_eval_cache: dict[str, tuple[ActiveBaselineComparisonModel, d.DossierLiveEval]] = {}
    for sym, (arow, acontent) in active_by_sym.items():
        a_earn = store.has_earnings_between(conn, sym, acontent.research_as_of, eval_as_of)
        a_file = store.has_sec_filing_between(conn, sym, acontent.research_as_of, eval_as_of)
        a_live = d.evaluate_dossier_live(
            acontent,
            facts_map.get(sym),
            as_of=eval_as_of,
            earnings_since_research=a_earn,
            filing_since_research=a_file,
            price_at_publish=(
                float(arow["price_at_publish"]) if arow["price_at_publish"] is not None else None
            ),
            peer_facts_map=facts_map,
        )
        baseline = ActiveBaselineComparisonModel(
            version=int(arow["version"]),
            title=acontent.title,
            research_as_of=acontent.research_as_of,
            published_at=str(arow["published_at"]),
            method=acontent.valuation.method,
            bear_target=a_live.targets["bear"].target_price,
            base_target=a_live.targets["base"].target_price,
            bull_target=a_live.targets["bull"].target_price,
            prob_weighted_target=a_live.prob_weighted.target_price,
            base_multiple=acontent.valuation.scenarios.base.multiple,
            base_driver_value=acontent.valuation.scenarios.base.driver_value,
            content_sha256=str(arow["content_sha256"]),
        )
        active_eval_cache[sym] = (baseline, a_live)

    items: list[PendingDossierItem] = []
    for row, content in parsed_pending:
        p_earn = store.has_earnings_between(
            conn, content.symbol, content.research_as_of, eval_as_of
        )
        p_file = store.has_sec_filing_between(
            conn, content.symbol, content.research_as_of, eval_as_of
        )
        p_live = d.evaluate_dossier_live(
            content,
            facts_map.get(content.symbol),
            as_of=eval_as_of,
            earnings_since_research=p_earn,
            filing_since_research=p_file,
            price_at_publish=(
                float(row["price_at_publish"]) if row["price_at_publish"] is not None else None
            ),
            peer_facts_map=facts_map,
        )
        meta = _row_to_stored_meta(row, content)
        baseline_pair = active_eval_cache.get(content.symbol)
        if baseline_pair is not None:
            baseline_model, a_live = baseline_pair
            target_delta: PendingDossierTargetDeltaModel | None = PendingDossierTargetDeltaModel(
                bear_target_delta_pct=d.compute_target_delta_pct(
                    p_live.targets["bear"].target_price, a_live.targets["bear"].target_price
                ),
                base_target_delta_pct=d.compute_target_delta_pct(
                    p_live.targets["base"].target_price, a_live.targets["base"].target_price
                ),
                bull_target_delta_pct=d.compute_target_delta_pct(
                    p_live.targets["bull"].target_price, a_live.targets["bull"].target_price
                ),
                prob_weighted_delta_pct=d.compute_target_delta_pct(
                    p_live.prob_weighted.target_price, a_live.prob_weighted.target_price
                ),
            )
        else:
            baseline_model = None
            target_delta = None

        items.append(
            PendingDossierItem(
                symbol=content.symbol,
                version=int(row["version"]),
                title=content.title,
                source_label=content.source_label,
                business_model=content.business_model,
                method=content.valuation.method,
                research_as_of=content.research_as_of,
                review_by=content.review_by,
                published_at=str(row["published_at"]),
                content_sha256=str(row["content_sha256"]),
                trigger_reason=meta.trigger_reason,
                delta_summary=meta.delta_summary,
                critic=meta.critic,
                price=p_live.price,
                bear_target=p_live.targets["bear"].target_price,
                base_target=p_live.targets["base"].target_price,
                bull_target=p_live.targets["bull"].target_price,
                base_upside_pct=p_live.targets["base"].upside_pct,
                prob_weighted_target=p_live.prob_weighted.target_price,
                prob_weighted_upside_pct=p_live.prob_weighted.upside_pct,
                dossier=meta,
                live=_live_to_model(p_live),
                active_baseline=baseline_model,
                target_delta=target_delta,
            )
        )

    return PendingDossierListResponse(
        dossier_version=d.DOSSIER_VERSION,
        as_of=eval_as_of,
        count=len(items),
        items=items,
    )


def run_dossier_validate(
    inp: DossierInput,
    *,
    conn: sqlite3.Connection | None,
    now: datetime,
    as_of: str | None = None,
) -> DossierValidateResponse:
    """Stateless dry-run validation & live evaluation (never writes to SQLite)."""
    validated_as_of = _validate_iso_day(as_of)
    raw_content = _to_domain_content(inp)
    sym = raw_content.symbol.strip().upper()
    peer_syms = [p.symbol.strip().upper() for p in raw_content.peers.rows]
    want_syms = [sym, *peer_syms] if sym else []
    eval_as_of, facts_map = _load_facts_map(conn, now, want_syms, as_of=validated_as_of)
    normalized, _, digest = d.validate_dossier(raw_content, live_facts=facts_map.get(sym))
    earnings_since = (
        store.has_earnings_between(conn, normalized.symbol, normalized.research_as_of, eval_as_of)
        if conn is not None
        else False
    )
    filing_since = (
        store.has_sec_filing_between(conn, normalized.symbol, normalized.research_as_of, eval_as_of)
        if conn is not None
        else False
    )
    live_eval = d.evaluate_dossier_live(
        normalized,
        facts_map.get(normalized.symbol),
        as_of=eval_as_of,
        earnings_since_research=earnings_since,
        filing_since_research=filing_since,
        price_at_publish=None,
        peer_facts_map=facts_map,
    )
    return DossierValidateResponse(
        valid=True,
        dossier_version=d.DOSSIER_VERSION,
        content_sha256=digest,
        dossier=DossierInput.model_validate(d.canonical_content_dict(normalized)),
        live=_live_to_model(live_eval),
    )


def run_dossier_verify_grounding(
    inp: DossierInput,
    *,
    conn: sqlite3.Connection | None,
    now: datetime,
    as_of: str | None = None,
) -> DossierGroundingResponse:
    """Stateless zero-LLM anti-hallucination & PIT grounding verification (zero DB writes)."""
    validated_as_of = _validate_iso_day(as_of)
    raw_content = _to_domain_content(inp)
    sym = raw_content.symbol.strip().upper()
    peer_syms = [p.symbol.strip().upper() for p in raw_content.peers.rows]
    want_syms = [sym, *peer_syms] if sym else []
    _, facts_map = _load_facts_map(conn, now, want_syms, as_of=validated_as_of)
    normalized, _, _ = d.validate_dossier(raw_content, live_facts=facts_map.get(sym))
    res = d.verify_dossier_grounding(
        normalized,
        facts_map.get(normalized.symbol),
        peer_facts=facts_map,
    )
    return DossierGroundingResponse(
        ok=res.ok,
        symbol=res.symbol,
        research_as_of=res.research_as_of,
        tb_data_hash=res.tb_data_hash,
        checked_metrics=res.checked_metrics,
        violations=[
            DossierGroundingViolationModel(
                code=viol.code,
                field=viol.field,
                claimed=viol.claimed,
                observed=viol.observed,
                message=viol.message,
            )
            for viol in res.violations
        ],
    )


def _assert_stock_symbol(conn: sqlite3.Connection, symbol: str) -> None:
    if symbol in NON_STOCK_UNIVERSE:
        raise HTTPException(
            409, f"{symbol} 属于指数/ETF/宏观标的，研究档案仅支持个股（kind='stock'）"
        )
    else:
        pass
    kind = store.instrument_kind(conn, symbol)
    if kind is not None and kind != "stock":
        raise HTTPException(
            409, f"{symbol} 在库内类型为 {kind}，研究档案仅支持个股（kind='stock'）"
        )
    else:
        pass


@router.get(
    "/api/valuation/dossiers",
    operation_id="listValuationDossiers",
    response_model=DossierListResponse,
)
def list_dossiers(
    conn: ReadConn,
    now: Now,
    state: str | None = None,
    include_archived: bool = False,
    as_of: str | None = None,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    cache_key = (
        f"dossier:list:st={(state or '').strip().lower()}:arch={int(include_archived)}:"
        f"as_of={(as_of or '').strip()}"
    )
    day_bucket = memo.ny_session_day(now)

    def _build() -> DossierListResponse:
        return read_dossier_list(
            conn, now, state=state, include_archived=include_archived, as_of=as_of
        )

    try:
        if request is not None:
            return memo.cached_response(request, conn, cache_key, _build, session_day=day_bucket)
        else:
            return memo.remember(conn, cache_key, _build, session_day=day_bucket)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post(
    "/api/valuation/dossiers/validate",
    operation_id="validateValuationDossier",
    response_model=DossierValidateResponse,
)
def validate_dossier_endpoint(
    body: DossierInput,
    conn: ReadConn,
    now: Now,
    as_of: str | None = None,
) -> DossierValidateResponse:
    try:
        return run_dossier_validate(body, conn=conn, now=now, as_of=as_of)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post(
    "/api/valuation/dossiers/{symbol}/verify-grounding",
    operation_id="verifyValuationDossierGrounding",
    response_model=DossierGroundingResponse,
    dependencies=[Depends(require_write_token)],
)
def verify_dossier_grounding_endpoint(
    symbol: str,
    body: DossierInput,
    conn: ReadConn,
    now: Now,
    as_of: str | None = None,
    x_tb_write_token: str | None = Header(default=None, alias="X-TB-Write-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> DossierGroundingResponse:
    _check_write_token(x_tb_write_token, authorization)
    path_sym = symbol.strip().upper()
    body_sym = body.symbol.strip().upper()
    if not path_sym or path_sym != body_sym:
        raise HTTPException(409, f"路径代码 {path_sym!r} 与档案正文代码 {body_sym!r} 不一致")
    else:
        pass
    try:
        return run_dossier_verify_grounding(body, conn=conn, now=now, as_of=as_of)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get(
    "/api/valuation/dossiers/pending",
    operation_id="listPendingValuationDossiers",
    response_model=PendingDossierListResponse,
)
def list_pending_dossiers_endpoint(
    conn: ReadConn,
    now: Now,
    symbol: str | None = None,
    as_of: str | None = None,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """List all `pending_review` dossiers with parsed delta/critic and active baseline diffs."""
    sym_norm = symbol.strip().upper() if symbol and symbol.strip() else ""
    cache_key = f"dossier:pending:sym={sym_norm}:as_of={(as_of or '').strip()}"
    day_bucket = memo.ny_session_day(now)

    def _build() -> PendingDossierListResponse:
        return read_pending_dossiers(conn, now, symbol=sym_norm or None, as_of=as_of)

    try:
        if request is not None:
            return memo.cached_response(request, conn, cache_key, _build, session_day=day_bucket)
        else:
            return memo.remember(conn, cache_key, _build, session_day=day_bucket)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get(
    "/api/valuation/dossiers/{symbol}",
    operation_id="getValuationDossier",
    response_model=DossierViewResponse,
)
def get_dossier(
    symbol: str,
    response: Response,
    conn: ReadConn,
    now: Now,
    include_archived: bool = False,
    as_of: str | None = None,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    sym = symbol.strip().upper()
    cache_key = f"dossier:view:{sym}:arch={int(include_archived)}:as_of={(as_of or '').strip()}"
    day_bucket = memo.ny_session_day(now)

    def _build() -> DossierViewResponse:
        view = read_dossier_view(conn, sym, now, include_archived=include_archived, as_of=as_of)
        if view is None:
            raise HTTPException(404, f"未找到 {sym} 的生效研究档案")
        else:
            return view

    try:
        if request is not None:
            return memo.cached_response(
                request,
                conn,
                cache_key,
                _build,
                session_day=day_bucket,
                etag_fn=lambda v: f'"{v.dossier.version}"',
            )
        else:
            view = memo.remember(conn, cache_key, _build, session_day=day_bucket)
            response.headers["ETag"] = f'"{view.dossier.version}"'
            return view
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get(
    "/api/valuation/dossiers/{symbol}/versions",
    operation_id="listValuationDossierVersions",
    response_model=DossierVersionsResponse,
)
def list_versions(
    symbol: str,
    conn: ReadConn,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    sym = symbol.strip().upper()
    cache_key = f"dossier:versions:{sym}"

    def _build() -> DossierVersionsResponse:
        res = read_dossier_versions(conn, sym)
        if res is None:
            raise HTTPException(404, f"未找到 {sym} 的研究档案历史版本")
        else:
            return res

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.get(
    "/api/valuation/dossiers/{symbol}/versions/{version}",
    operation_id="getValuationDossierVersion",
    response_model=DossierViewResponse,
)
def get_version(
    symbol: str,
    version: int,
    conn: ReadConn,
    now: Now,
    as_of: str | None = None,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    sym = symbol.strip().upper()
    cache_key = f"dossier:version:{sym}:v={version}:as_of={(as_of or '').strip()}"
    day_bucket = memo.ny_session_day(now)

    def _build() -> DossierViewResponse:
        view = read_dossier_view(conn, sym, now, version=version, as_of=as_of)
        if view is None:
            raise HTTPException(404, f"未找到 {sym} v{version} 研究档案")
        else:
            return view

    try:
        if request is not None:
            return memo.cached_response(request, conn, cache_key, _build, session_day=day_bucket)
        else:
            return memo.remember(conn, cache_key, _build, session_day=day_bucket)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.put(
    "/api/valuation/dossiers/{symbol}",
    operation_id="putValuationDossier",
    response_model=DossierViewResponse,
    status_code=201,
    dependencies=[Depends(require_write_token)],
)
def put_dossier(
    symbol: str,
    body: PutDossierRequest,
    response: Response,
    conn: Conn,
    now: Now,
    submit_as_pending: bool = False,
    trigger_reason: str | None = None,
    if_match: str | None = Header(default=None, alias="If-Match"),
    x_tb_write_token: str | None = Header(default=None, alias="X-TB-Write-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> DossierViewResponse:
    _check_write_token(x_tb_write_token, authorization)

    path_sym = symbol.strip().upper()
    body_sym = body.symbol.strip().upper()
    if not path_sym or path_sym != body_sym:
        raise HTTPException(409, f"路径代码 {path_sym!r} 与档案正文代码 {body_sym!r} 不一致")
    else:
        pass
    if path_sym in NON_STOCK_UNIVERSE:
        raise HTTPException(
            409, f"{path_sym} 属于指数/ETF/宏观标的，研究档案仅支持个股（kind='stock'）"
        )
    else:
        pass

    expected_ver = _parse_if_match(if_match)

    is_pending = bool(submit_as_pending or getattr(body, "submit_as_pending", False))
    body_delta = getattr(body, "delta_summary", None)
    body_critic = getattr(body, "critic", None)
    body_trigger_reason = getattr(body, "trigger_reason", None)
    raw_trigger_reason = body_trigger_reason if body_trigger_reason is not None else trigger_reason
    try:
        delta_summary_json = _serialize_optional_research_dict(body_delta, "delta_summary")
        critic_json = _serialize_optional_research_dict(body_critic, "critic")
        if raw_trigger_reason is not None:
            cleaned_tr = d.lint_research_text(
                raw_trigger_reason, "trigger_reason", max_len=300, allow_empty=True
            )
            cleaned_trigger_reason: str | None = cleaned_tr if cleaned_tr else None
        else:
            cleaned_trigger_reason = None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    # Pre-validate domain rules & grounding against live facts before acquiring the write lock.
    raw_content = _to_domain_content(body)
    peer_syms = [p.symbol.strip().upper() for p in raw_content.peers.rows]
    _, facts_map = _load_facts_map(conn, now, [path_sym, *peer_syms], as_of=None)
    try:
        normalized, canonical_json, digest = d.validate_dossier(
            raw_content, live_facts=facts_map.get(path_sym)
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    grounding = d.verify_dossier_grounding(
        normalized,
        facts_map.get(path_sym),
        peer_facts=facts_map,
    )
    if not grounding.ok:
        summary = "；".join(
            f"[{viol.code}] {viol.field}: {viol.message}" for viol in grounding.violations
        )
        raise HTTPException(
            status_code=422,
            detail={
                "code": "dossier_grounding_failed",
                "message": (
                    f"研究档案事实核验未通过（{len(grounding.violations)} 项违规）：{summary}"
                ),
                "symbol": grounding.symbol,
                "research_as_of": grounding.research_as_of,
                "tb_data_hash": grounding.tb_data_hash,
                "checked_metrics": grounding.checked_metrics,
                "violations": [
                    {
                        "code": viol.code,
                        "field": viol.field,
                        "claimed": viol.claimed,
                        "observed": viol.observed,
                        "message": viol.message,
                    }
                    for viol in grounding.violations
                ],
            },
        )
    else:
        pass

    # Serialize stock check, If-Match, SHA-256 idempotency, and append-only version insert under
    # BEGIN IMMEDIATE so concurrent PUT/DELETE requests can never bypass optimistic concurrency.
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        _assert_stock_symbol(conn, path_sym)
        active_row = store.get_active_dossier(conn, path_sym)
        latest_row = store.get_latest_dossier(conn, path_sym)
        if expected_ver is not None:
            if active_row is not None:
                if int(active_row["version"]) != expected_ver:
                    raise HTTPException(
                        412,
                        f"版本冲突：当前生效版本为 v{active_row['version']}，"
                        f"If-Match 为 v{expected_ver}",
                    )
                else:
                    pass
            else:
                allowed_inactive = {0}
                if latest_row is not None:
                    allowed_inactive.add(int(latest_row["version"]))
                else:
                    pass
                if expected_ver not in allowed_inactive:
                    latest_ver = latest_row["version"] if latest_row else 0
                    raise HTTPException(
                        412,
                        f"版本冲突：当前无生效版本（最近版本 v{latest_ver}），"
                        f"If-Match 为 v{expected_ver}",
                    )
                else:
                    pass
        else:
            pass

        if not is_pending:
            # Idempotent match against active version -> 200 without creating a duplicate row.
            if active_row is not None and str(active_row["content_sha256"]) == digest:
                conn.rollback()
                response.status_code = 200
                response.headers["ETag"] = f'"{active_row["version"]}"'
                return _row_to_view(conn, active_row, now)
            else:
                pass
        else:
            latest_pending = store.get_latest_dossier(conn, path_sym, statuses=("pending_review",))
            if (
                latest_pending is not None
                and str(latest_pending["content_sha256"]) == digest
                and _row_field(latest_pending, "delta_summary_json") == delta_summary_json
                and _row_field(latest_pending, "critic_json") == critic_json
                and _row_field(latest_pending, "trigger_reason") == cleaned_trigger_reason
            ):
                conn.rollback()
                response.status_code = 200
                response.headers["ETag"] = f'"{latest_pending["version"]}"'
                return _row_to_view(conn, latest_pending, now)
            else:
                pass

        closes = store.last_closes(conn, path_sym, n=1)
        price_as_of_pub = closes[0][0] if closes else None
        price_at_pub = float(closes[0][1]) if closes else None
        next_ver = (int(latest_row["version"]) + 1) if latest_row is not None else 1
        saved = store.insert_dossier_version(
            conn,
            symbol=normalized.symbol,
            schema_version=normalized.schema_version,
            content_json=canonical_json,
            content_sha256=digest,
            source_label=normalized.source_label,
            research_as_of=normalized.research_as_of,
            published_at=now.isoformat().replace("+00:00", "Z"),
            price_at_publish=price_at_pub,
            price_as_of_at_publish=price_as_of_pub,
            next_version=next_ver,
            status="pending_review" if is_pending else "active",
            delta_summary_json=delta_summary_json,
            critic_json=critic_json,
            trigger_reason=cleaned_trigger_reason,
        )
        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise HTTPException(412, "并发写入版本冲突，请重新读取最新版本后重试") from exc
    except Exception:
        conn.rollback()
        raise
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "dossier")
    memo.invalidate(conn, "screen_radar")
    memo.invalidate(conn, "status")
    response.status_code = 201
    response.headers["ETag"] = f'"{saved["version"]}"'
    return _row_to_view(conn, saved, now)


@router.post(
    "/api/valuation/dossiers/{symbol}/decide",
    operation_id="decideValuationDossier",
    response_model=DecideDossierResponse,
    dependencies=[Depends(require_write_token)],
)
def decide_dossier_endpoint(
    symbol: str,
    body: DecideDossierRequest,
    conn: Conn,
    now: Now,
    x_tb_write_token: str | None = Header(default=None, alias="X-TB-Write-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> DecideDossierResponse:
    """Approve or reject/ignore a `pending_review` dossier version atomically."""
    _check_write_token(x_tb_write_token, authorization)
    sym = symbol.strip().upper()
    if not sym:
        raise HTTPException(422, "symbol 不能为空")
    else:
        pass
    try:
        if body.note is not None:
            cleaned = d.lint_research_text(
                body.note, "note", max_len=500, allow_empty=True, strict_action_words=True
            )
            cleaned_note: str | None = cleaned if cleaned else None
        else:
            cleaned_note = None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    reviewed_at = now.isoformat().replace("+00:00", "Z")
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        try:
            updated, superseded_ver = store.decide_dossier_version(
                conn,
                symbol=sym,
                version=body.version,
                action=body.action,
                reviewed_at=reviewed_at,
                review_note=cleaned_note,
            )
        except ValueError as exc:
            msg = str(exc)
            if msg.startswith("status_not_pending:"):
                cur_st = msg.split(":", 1)[1]
                raise HTTPException(
                    409,
                    (
                        f"{sym} v{body.version} 当前状态为 {cur_st}，"
                        "仅 pending_review 版本可执行审阅决策"
                    ),
                ) from exc
            else:
                raise HTTPException(422, msg) from exc
        if updated is None:
            raise HTTPException(404, f"未找到 {sym} v{body.version} 研究档案")
        else:
            pass
        gen = store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise

    memo.invalidate(conn, "dossier")
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "screen_radar")
    memo.invalidate(conn, "status")

    content = d.parse_content_dict(json.loads(str(updated["content_json"])))
    meta = _row_to_stored_meta(updated, content)
    return DecideDossierResponse(
        symbol=sym,
        version=int(updated["version"]),
        action=body.action,
        status=updated["status"],
        superseded_version=superseded_ver,
        reviewed_at=reviewed_at,
        review_note=cleaned_note,
        generation=gen,
        dossier=meta,
    )


@router.delete(
    "/api/valuation/dossiers/{symbol}",
    operation_id="deleteValuationDossier",
    status_code=204,
    dependencies=[Depends(require_write_token)],
)
def delete_dossier(
    symbol: str,
    conn: Conn,
    purge: bool = False,
    x_tb_write_token: str | None = Header(default=None, alias="X-TB-Write-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    request: Request = None,  # type: ignore[assignment]
) -> Response:
    _check_write_token(x_tb_write_token, authorization)
    if purge:
        if request is not None:
            require_human_privilege(request, action="valuation dossier purge")
        else:
            enforce_cli_human_privilege(
                action="valuation dossier purge", actor="agent", explicit_actor=False
            )
    else:
        pass
    sym = symbol.strip().upper()
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        changed = store.purge_dossier(conn, sym) if purge else store.archive_dossier(conn, sym)
        if changed > 0:
            store.bump_generation(conn)
            conn.commit()
        else:
            conn.rollback()
    except Exception:
        conn.rollback()
        raise
    if changed > 0:
        memo.invalidate(conn, "valuation")
        memo.invalidate(conn, "dossier")
        memo.invalidate(conn, "screen_radar")
    else:
        pass
    return Response(status_code=204)


@router.get(
    "/api/research/playbooks",
    operation_id="listSectorPlaybooks",
    response_model=SectorPlaybookListResponse,
)
def list_sector_playbooks_endpoint(
    conn: ReadConn,
    status: PlaybookStatus | None = None,
    include_archived: bool = False,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """List persisted buy-side sector playbooks."""
    cache_key = f"research:playbooks:st={status or ''}:arch={int(include_archived)}"

    def _build() -> SectorPlaybookListResponse:
        rows = store.list_sector_playbooks(conn, status=status, include_archived=include_archived)
        items = [_row_to_playbook_item(r) for r in rows]
        return SectorPlaybookListResponse(count=len(items), items=items)

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.get(
    "/api/research/playbooks/{sector_key}",
    operation_id="getSectorPlaybook",
    response_model=SectorPlaybookItem,
)
def get_sector_playbook_endpoint(
    sector_key: str,
    conn: ReadConn,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """Fetch a single sector playbook by `sector_key`."""
    key = _validate_sector_key(sector_key)
    cache_key = f"research:playbook:{key}"

    def _build() -> SectorPlaybookItem:
        row = store.get_sector_playbook(conn, key)
        if row is None:
            raise HTTPException(404, f"未找到行业研究框架 {key!r}")
        else:
            return _row_to_playbook_item(row)

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.put(
    "/api/research/playbooks/{sector_key}",
    operation_id="upsertSectorPlaybook",
    response_model=SectorPlaybookItem,
    dependencies=[Depends(require_write_token)],
)
def put_sector_playbook_endpoint(
    sector_key: str,
    body: PutSectorPlaybookRequest,
    conn: Conn,
    now: Now,
    x_tb_write_token: str | None = Header(default=None, alias="X-TB-Write-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    request: Request = None,  # type: ignore[assignment]
) -> SectorPlaybookItem:
    """Create or update a buy-side sector research playbook (token-gated, privacy-linted)."""
    _check_write_token(x_tb_write_token, authorization)
    key = _validate_sector_key(sector_key)
    if body.status == "active" and _is_agent_caller(request):
        raise HTTPException(
            status_code=403,
            detail=(
                "禁止 agent / TB_AGENT_TOKEN 直接将行业研究框架设为 active，"
                "必须提交为 pending_review 并经人工审阅"
            ),
        )
    else:
        pass
    eff_actor = resolve_request_actor(request, explicit_actor=body.actor, default="agent")
    updated_at = now.isoformat().replace("+00:00", "Z")
    drivers_json = json.dumps(body.secondary_drivers, ensure_ascii=False, separators=(",", ":"))
    peers_json = json.dumps(body.peer_symbols, ensure_ascii=False, separators=(",", ":"))
    proofs_json = json.dumps(
        body.three_proofs, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )

    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        saved = store.upsert_sector_playbook(
            conn,
            sector_key=key,
            title=body.title,
            primary_multiple=body.primary_multiple,
            secondary_drivers_json=drivers_json,
            peer_symbols_json=peers_json,
            thesis_md=body.thesis_md,
            three_proofs_json=proofs_json,
            status=body.status,
            actor=eff_actor,
            updated_at=updated_at,
        )
        store.bump_generation(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    memo.invalidate(conn, "research")
    memo.invalidate(conn, "dossier")
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "screen_radar")
    memo.invalidate(conn, "status")
    return _row_to_playbook_item(saved)


@router.post(
    "/api/research/playbooks/{sector_key}/decide",
    operation_id="decideSectorPlaybook",
    response_model=DecideSectorPlaybookResponse,
    dependencies=[Depends(require_write_token)],
)
def decide_sector_playbook_endpoint(
    sector_key: str,
    body: DecideSectorPlaybookRequest,
    conn: Conn,
    now: Now,
    x_tb_write_token: str | None = Header(default=None, alias="X-TB-Write-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    request: Request = None,  # type: ignore[assignment]
) -> DecideSectorPlaybookResponse:
    """Approve (`active`) or reject/archive (`archived`) a sector research playbook."""
    _check_write_token(x_tb_write_token, authorization)
    key = _validate_sector_key(sector_key)
    eff_actor = resolve_request_actor(request, explicit_actor=body.actor, default="human")
    updated_at = now.isoformat().replace("+00:00", "Z")

    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        updated = store.decide_sector_playbook(
            conn,
            key,
            action=body.action,
            actor=eff_actor,
            updated_at=updated_at,
        )
        if updated is None:
            raise HTTPException(404, f"未找到行业研究框架 {key!r}")
        else:
            pass
        gen = store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise

    memo.invalidate(conn, "research")
    memo.invalidate(conn, "dossier")
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "screen_radar")
    memo.invalidate(conn, "status")
    return DecideSectorPlaybookResponse(
        playbook=_row_to_playbook_item(updated),
        action=body.action,
        generation=gen,
    )
