"""Production 3-Pillar live signals HTTP screen: `GET /api/screens/production-signals`.

Strictly read-only (`ReadConn`), `memo`-cached, zero LLM, zero personal positions, fails closed
with `None` / `"unknown"` / `"insufficient_data"` when history is incomplete.
"""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app.data import store
from app.deps import ReadConn
from app.domain import pillars_production as pp
from app.screens import memo

router = APIRouter()

AlertSource = Literal["p1_macro", "p2_cta", "p3_sector", "event_washout"]
AlertSeverity = Literal["info", "caution", "red"]


class P1EpisodeModel(BaseModel):
    start_date: str
    end_date: str
    duration_days: int
    peak_dd_63d_pct: float | None = None
    lead_days: int | None = None
    fwd_63d_ret_pct: float | None = None
    is_hit_10pct: bool | None = None


class P1TransitionModel(BaseModel):
    date: str
    from_state: pp.P1State
    to_state: pp.P1State
    haircut: float | None = None
    stressed_pillar_count: int
    available_pillar_count: int


class P1StatsModel(BaseModel):
    evaluated_days: int
    red_days: int
    major_dd_episodes: int
    recalled_dd_episodes: int
    precision_dd10_63d: float | None = None
    recall_dd15: float | None = None
    base_rate_dd10_63d: float | None = None
    false_alarms_per_year: float | None = None
    alert_budget_per_year: float = pp.ALERT_BUDGET_PER_YEAR
    within_alert_budget: bool | None = None
    median_lead_days: float | None = None


class P1TailOverlayModel(BaseModel):
    version: str = pp.PILLARS_VERSION
    as_of: str | None = None
    state: pp.P1State = "unknown"
    state_label: str = "数据不足"
    haircut: float | None = None
    stressed_pillar_count: int = 0
    available_pillar_count: int = 0
    enter_streak: int = 0
    enter_required_days: int = pp.P1_ENTER_DAYS
    calm_streak: int = 0
    exit_required_days: int = pp.P1_EXIT_DAYS
    hysteresis_active: bool = False
    credit_source_active: str = "none"
    long_history_credit_leg: str = pp.P1_LONG_HISTORY_CREDIT_LEG
    live_only_modifiers: list[str] = Field(default_factory=lambda: list(pp.P1_LIVE_ONLY_MODIFIERS))
    summary_zh: str = ""
    evidence_status: str = pp.P1_EVIDENCE_STATUS
    evidence_label_zh: str = pp.P1_EVIDENCE_LABEL_ZH
    episodes: list[P1EpisodeModel] = Field(default_factory=list)
    stats: P1StatsModel
    transitions: list[P1TransitionModel] = Field(default_factory=list)


class P2VoteDetailModel(BaseModel):
    lookback_days: int
    active: bool | None = None
    flip_price: float | None = None
    distance_pct: float | None = None
    distance_sigma: float | None = None
    action_hint_zh: str = ""


class P2PricePointModel(BaseModel):
    date: str
    close: float


class P2AnchorSchedulePointModel(BaseModel):
    day_offset: int
    lookback_days: int
    trigger_price: float


class ProductionPostureModel(BaseModel):
    code: pp.PostureCode = "unknown"
    label_zh: str = "数据不足"
    summary_zh: str = ""
    evidence_status: str = pp.P1_EVIDENCE_STATUS
    affects_personal_holdings: Literal[False] = False


class ProductionChangeModel(BaseModel):
    source: Literal["p1_macro", "p2_cta", "p3_sector"]
    kind: str
    title_zh: str
    detail_zh: str
    delta_pp: float | None = None
    symbol: str | None = None
    is_shadow: bool = False


class ProductionNextTriggerModel(BaseModel):
    symbol: str
    direction: Literal["up", "down"]
    lookback_days: int
    trigger_price: float
    distance_pct: float | None = None
    distance_sigma: float | None = None
    next_rung_label: str
    next_effective_exposure: float | None = None
    applies_to_session: str | None = None
    condition_zh: str


class P2FlipEventModel(BaseModel):
    date: str
    symbol: str
    from_votes_on: int
    to_votes_on: int
    from_rung: float
    to_rung: float
    close: float


class P2AnnotationModel(BaseModel):
    key: str
    kind: Literal["event_washout", "event_context", "stretch_context"]
    title: str
    detail: str
    as_of: str | None = None
    active: bool = False
    affects_sizing: Literal[False] = False


class P2IndexCtaItemModel(BaseModel):
    symbol: str
    as_of: str | None = None
    close: float | None = None
    votes_on: int | None = None
    votes_total: int = len(pp.P2_LOOKBACKS)
    rung: float | None = None
    rung_label: str = "数据不足"
    ewma_vol_pct: float | None = None
    vol_target_mult: float | None = None
    target_exposure: float | None = None
    p1_haircut: float | None = None
    effective_exposure: float | None = None
    votes: list[P2VoteDetailModel] = Field(default_factory=list)
    next_down_price: float | None = None
    next_up_price: float | None = None
    recent_flips: list[P2FlipEventModel] = Field(default_factory=list)
    status: Literal["ok", "insufficient_data"] = "insufficient_data"
    price_series: list[P2PricePointModel] = Field(default_factory=list)
    anchor_schedule: list[P2AnchorSchedulePointModel] = Field(default_factory=list)
    flips_126d_count: int = 0
    prev_votes_on: int | None = None
    prev_effective_exposure: float | None = None


class P2IndexCtaModel(BaseModel):
    version: str = pp.PILLARS_VERSION
    lookbacks: list[int] = Field(default_factory=lambda: list(pp.P2_LOOKBACKS))
    vol_target: float = pp.P2_VOL_TARGET
    evidence_status: str = pp.P2_EVIDENCE_STATUS
    evidence_label_zh: str = pp.P2_EVIDENCE_LABEL_ZH
    items: list[P2IndexCtaItemModel] = Field(default_factory=list)
    annotations: list[P2AnnotationModel] = Field(default_factory=list)


class P3SectorItemModel(BaseModel):
    symbol: str
    as_of: str | None = None
    close: float | None = None
    status: pp.P3OverlayStatus = "idle"
    rank: int | None = None
    ret_126d_pct: float | None = None
    ret_252_ex21d_pct: float | None = None
    composite_rs_pct: float | None = None
    vol_63d_pct: float | None = None
    sleeve_weight: float = 0.0
    allocated_weight: float = 0.0
    delta_sleeve_weight_1w: float = 0.0
    delta_allocated_weight_1w: float = 0.0
    atr20: float | None = None
    atr20_stop_ref: float | None = None


class P3RebalanceEventModel(BaseModel):
    date: str
    spy_above_200dma: bool
    selected: list[str] = Field(default_factory=list)
    defensive_asset: str | None = None
    entered: list[str] = Field(default_factory=list)
    exited: list[str] = Field(default_factory=list)


class P3SectorRotationModel(BaseModel):
    version: str = pp.PILLARS_VERSION
    status: pp.P3State = "insufficient_data"
    as_of: str | None = None
    universe: list[str] = Field(default_factory=lambda: list(pp.SPDR_11))
    top_k: int = pp.P3_TOP_K
    exit_rank_buffer: int = pp.P3_EXIT_RANK_BUFFER
    spy_close: float | None = None
    spy_sma200: float | None = None
    spy_above_200dma: bool | None = None
    defensive_asset: str | None = None
    effective_equity_budget: float | None = None
    allocated_weights: dict[str, float] = Field(default_factory=dict)
    defensive_weight: float | None = None
    cash_weight: float | None = None
    top_symbols: list[str] = Field(default_factory=list)
    items: list[P3SectorItemModel] = Field(default_factory=list)
    recent_rebalances: list[P3RebalanceEventModel] = Field(default_factory=list)
    summary_zh: str = ""
    evidence_status: str = pp.P3_EVIDENCE_STATUS
    evidence_label_zh: str = pp.P3_EVIDENCE_LABEL_ZH


class P3OverlayEntryModel(BaseModel):
    """Compact per-SPDR P3 status overlay attached to `/api/screens/sectors`."""

    symbol: str
    status: pp.P3OverlayStatus
    rank: int | None = None
    composite_rs_pct: float | None = None
    sleeve_weight: float = 0.0
    allocated_weight: float = 0.0
    delta_weight_1w: float = 0.0
    atr20_stop_ref: float | None = None
    as_of: str | None = None


class ProductionAlertLogItemModel(BaseModel):
    date: str
    source: AlertSource
    severity: AlertSeverity
    title: str
    detail: str
    symbol: str | None = None


class HierarchicalCompositionModel(BaseModel):
    primary_symbol: Literal["SPX"] = "SPX"
    p1_haircut: float | None = None
    p2_target_exposure: float | None = None
    effective_equity_budget: float | None = None
    p3_is_shadow: Literal[True] = True
    p3_allocated_weights: dict[str, float] = Field(
        default_factory=dict,
        description=(
            "Deprecated: P3 is a shadow baseline; use p3_sector_rotation.allocated_weights."
        ),
    )
    defensive_asset: str | None = None
    defensive_weight: float | None = None
    cash_weight: float | None = Field(
        default=None,
        description="Deprecated: model unallocated residual, not a cash instruction.",
    )


class ProductionSignalsResponse(BaseModel):
    schema_version: Literal["tb.production_signals/1"] = "tb.production_signals/1"
    pillars_version: str = pp.PILLARS_VERSION
    as_of: str | None = None
    contains_personal_positions: Literal[False] = False
    p1_tail_overlay: P1TailOverlayModel
    p2_index_cta: P2IndexCtaModel
    p3_sector_rotation: P3SectorRotationModel
    composition: HierarchicalCompositionModel
    posture: ProductionPostureModel
    changes: list[ProductionChangeModel] = Field(default_factory=list)
    next_triggers: list[ProductionNextTriggerModel] = Field(default_factory=list)
    alert_log: list[ProductionAlertLogItemModel] = Field(default_factory=list)


_P1_HAIRCUT_BY_STATE: dict[pp.P1State, float | None] = {
    "normal": 1.0,
    "caution": 0.5,
    "red": 0.0,
    "unknown": None,
}


def _build_p2_annotations_and_event_alerts(
    conn: sqlite3.Connection,
) -> tuple[list[pp.P2Annotation], list[ProductionAlertLogItemModel]]:
    annotations: list[pp.P2Annotation] = []
    event_alerts: list[ProductionAlertLogItemModel] = []
    try:
        from app.screens._events_routes import _build_enriched_events_radar

        ev_radar = _build_enriched_events_radar(conn)
    except Exception:
        return annotations, event_alerts

    for pub_ev in ev_radar.published_all:
        is_washout = pub_ev.direction == "better"
        if not (pub_ev.triggered_today or pub_ev.recently_active or is_washout):
            continue
        else:
            pass
        kind: Literal["event_washout", "event_context"] = (
            "event_washout" if is_washout else "event_context"
        )
        if pub_ev.triggered_today:
            status_txt = "今日触发"
        elif pub_ev.recently_active:
            status_txt = "近期活跃"
        else:
            status_txt = "常态未触发"
        detail = f"目标 {pub_ev.target_symbol} · {status_txt}（仅供标注参考，不影响仓位缩放）"
        annotations.append(
            pp.P2Annotation(
                key=pub_ev.key,
                kind=kind,
                title=pub_ev.name,
                detail=detail,
                as_of=pub_ev.last_triggered_date or ev_radar.as_of,
                active=bool(pub_ev.triggered_today or pub_ev.recently_active),
                affects_sizing=False,
            )
        )
        if pub_ev.triggered_today or pub_ev.recently_active:
            event_alerts.append(
                ProductionAlertLogItemModel(
                    date=pub_ev.last_triggered_date or (ev_radar.as_of or ""),
                    source="event_washout",
                    severity="info" if is_washout else "caution",
                    title=f"事件标注 · {pub_ev.name}",
                    detail=detail,
                    symbol=pub_ev.target_symbol,
                )
            )
        else:
            pass
    return annotations[:12], event_alerts[:20]


def _build_alert_log(
    p1: pp.P1TailOverlayResult,
    p2: pp.P2IndexCtaResult,
    p3: pp.P3SectorRotationResult,
    event_alerts: list[ProductionAlertLogItemModel],
) -> list[ProductionAlertLogItemModel]:
    items: list[ProductionAlertLogItemModel] = []
    for tr in p1.transitions:
        sev: AlertSeverity = (
            "red" if tr.to_state == "red" else ("caution" if tr.to_state == "caution" else "info")
        )
        hc_txt = f"{tr.haircut:.1f}×" if tr.haircut is not None else "—"
        items.append(
            ProductionAlertLogItemModel(
                date=tr.date,
                source="p1_macro",
                severity=sev,
                title=f"P1 尾部预警：{tr.from_state} → {tr.to_state}",
                detail=(
                    f"{tr.available_pillar_count} 支柱中 {tr.stressed_pillar_count} 项承压，"
                    f"风险系数 {hc_txt}"
                ),
                symbol="SPX",
            )
        )
    for cta in p2.items:
        for fl in cta.recent_flips:
            items.append(
                ProductionAlertLogItemModel(
                    date=fl.date,
                    source="p2_cta",
                    severity="info",
                    title=f"P2 {fl.symbol} 档位切换：{fl.from_votes_on}/3 → {fl.to_votes_on}/3",
                    detail=f"收盘 {fl.close:,.2f}，票档 {fl.to_rung:.2f}",
                    symbol=fl.symbol,
                )
            )
    for rb in p3.recent_rebalances:
        if rb.spy_above_200dma:
            detail = (
                f"Top-3: {'/'.join(rb.selected)}"
                f"{' · 入: ' + ','.join(rb.entered) if rb.entered else ''}"
                f"{' · 出: ' + ','.join(rb.exited) if rb.exited else ''}"
            )
            sev_p3: AlertSeverity = "info"
        else:
            detail = f"SPY 低于 200DMA，切换防御资产 {rb.defensive_asset or 'CASH'}"
            sev_p3 = "caution"
        items.append(
            ProductionAlertLogItemModel(
                date=rb.date,
                source="p3_sector",
                severity=sev_p3,
                title="P3 板块轮动周频调仓",
                detail=detail,
                symbol=None,
            )
        )
    items.extend(event_alerts)
    items.sort(key=lambda row: row.date, reverse=True)
    return items[:40]


def build_production_signals(
    conn: sqlite3.Connection,
    *,
    as_of: str | None = None,
) -> ProductionSignalsResponse:
    """Compute memo-cached 3-pillar production signals response."""
    from app.screens import market as market_screen
    from app.screens._events_eval import _events_db_watermark

    wm = _events_db_watermark(conn)
    key = f"production_signals:v3:{as_of or 'live'}:ewm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:{wm[4]}"

    def _compute() -> ProductionSignalsResponse:
        spx_bars = store.get_bars(conn, "SPX")
        qqq_bars = store.get_bars(conn, "QQQ")
        spy_bars = store.get_bars(conn, "SPY")
        ief_bars = store.get_bars(conn, "IEF")
        shy_bars = store.get_bars(conn, "SHY")
        spdr_bars = {sym: store.get_bars(conn, sym) for sym in pp.SPDR_11}

        stress_inputs = market_screen.load_macro_stress_inputs(conn, as_of=as_of)
        eff_as_of = stress_inputs.as_of

        p1_res = pp.compute_p1_tail_overlay(
            spx=stress_inputs.spx,
            breadth_above_50ma_pct=stress_inputs.breadth_above_50ma_pct,
            vix=stress_inputs.vix,
            vix3m=stress_inputs.vix3m,
            hy_oas=stress_inputs.hy_oas,
            baa10y=stress_inputs.baa10y,
            sofr_iorb_5d_bp=stress_inputs.sofr_iorb_5d_bp,
            real10y=stress_inputs.real10y,
            us10y=stress_inputs.us10y,
            us2y=stress_inputs.us2y,
            as_of=eff_as_of,
        )
        eff_day = eff_as_of[:10] if eff_as_of is not None else None
        last_tr = p1_res.transitions[-1] if p1_res.transitions else None
        if eff_day is not None and last_tr is not None and last_tr.date[:10] == eff_day:
            prev_p1_haircut = _P1_HAIRCUT_BY_STATE[last_tr.from_state]
        else:
            prev_p1_haircut = p1_res.haircut
        annotations, event_alerts = _build_p2_annotations_and_event_alerts(conn)
        p2_res = pp.compute_p2_index_cta(
            spx_bars=spx_bars,
            qqq_bars=qqq_bars,
            p1_haircut=p1_res.haircut,
            prev_p1_haircut=prev_p1_haircut,
            annotations=annotations,
            as_of=eff_as_of,
        )
        spx_cta = p2_res.items[0]
        eff_budget = spx_cta.effective_exposure
        p3_res = pp.compute_p3_sector_rotation(
            spdr_bars=spdr_bars,
            spy_bars=spy_bars,
            ief_bars=ief_bars,
            shy_bars=shy_bars,
            effective_equity_budget=eff_budget,
            as_of=eff_as_of,
        )
        sig_as_of = eff_as_of or p3_res.as_of or spx_cta.as_of
        posture_res = pp.compute_production_posture(p1_res, p2_res)
        changes_res = pp.compute_production_changes(sig_as_of, p1_res, p2_res, p3_res)
        next_triggers_res = pp.compute_production_next_triggers(sig_as_of, p1_res, p2_res)
        alert_log = _build_alert_log(p1_res, p2_res, p3_res, event_alerts)
        composition = HierarchicalCompositionModel(
            primary_symbol="SPX",
            p1_haircut=p1_res.haircut,
            p2_target_exposure=spx_cta.target_exposure,
            effective_equity_budget=eff_budget,
            p3_is_shadow=True,
            p3_allocated_weights=dict(p3_res.allocated_weights),
            defensive_asset=p3_res.defensive_asset,
            defensive_weight=p3_res.defensive_weight,
            cash_weight=p3_res.cash_weight,
        )
        return ProductionSignalsResponse(
            as_of=sig_as_of,
            p1_tail_overlay=P1TailOverlayModel.model_validate(p1_res.to_dict()),
            p2_index_cta=P2IndexCtaModel.model_validate(p2_res.to_dict()),
            p3_sector_rotation=P3SectorRotationModel.model_validate(p3_res.to_dict()),
            composition=composition,
            posture=ProductionPostureModel.model_validate(posture_res.to_dict()),
            changes=[ProductionChangeModel.model_validate(c.to_dict()) for c in changes_res],
            next_triggers=[
                ProductionNextTriggerModel.model_validate(t.to_dict()) for t in next_triggers_res
            ],
            alert_log=alert_log,
        )

    return memo.remember(conn, key, _compute)


def build_p3_overlay_map(
    conn: sqlite3.Connection,
    *,
    as_of: str | None = None,
) -> dict[str, P3OverlayEntryModel]:
    """Return `{symbol: P3OverlayEntryModel}` for additive `/api/screens/sectors` overlay."""
    sig = build_production_signals(conn, as_of=as_of)
    return {
        item.symbol: P3OverlayEntryModel(
            symbol=item.symbol,
            status=item.status,
            rank=item.rank,
            composite_rs_pct=item.composite_rs_pct,
            sleeve_weight=item.sleeve_weight,
            allocated_weight=item.allocated_weight,
            delta_weight_1w=item.delta_allocated_weight_1w,
            atr20_stop_ref=item.atr20_stop_ref,
            as_of=item.as_of,
        )
        for item in sig.p3_sector_rotation.items
    }


@router.get(
    "/api/screens/production-signals",
    operation_id="getProductionSignals",
    response_model=ProductionSignalsResponse,
)
def get_production_signals_endpoint(
    conn: ReadConn,
    request: Request,
) -> Response:
    """Read-only 3-pillar production decision workbench payload (zero LLM, zero personal data)."""
    from app.screens._events_eval import _events_db_watermark

    wm = _events_db_watermark(conn)
    key = f"production_signals:http:v2:ewm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:{wm[4]}"
    return memo.cached_response(
        request,
        conn,
        key,
        lambda: build_production_signals(conn),
    )
