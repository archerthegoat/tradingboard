"""Production regime signals HTTP screen: `GET /api/screens/production-signals`.

D2 Option A (`tb.production_signals/2`):
- Strictly read-only (`ReadConn`), `memo`-cached, zero LLM, zero personal positions.
- Deletes the dev-negative P3 shadow baseline and replaces it with Tier A `F1_MOM + F2_LOW_RISK`
  cross-sectional sector ranks read from `cs_scores` (honest `insufficient_data` if empty).
- Checks `strategies` + `strategy_trials` for canonical P1 (`p1_macro_4pillar_overlay`) and
  P2 (`p2_spx_qqq_tsmom`) rows promoted under `strategy-proto-v1.6`. Until promoted, emits
  descriptive regime labels ONLY (`descriptive_only=True`, `evidence_status="candidate_unpromoted"`,
  exposure fields set to `None`).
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

P1_PILLAR_KEY = "p1_macro_4pillar_overlay"
P2_PILLAR_KEY = "p2_spx_qqq_tsmom"
PROTO_V16 = "strategy-proto-v1.6"

AlertSource = Literal["p1_macro", "p2_cta", "sector_cs"]
AlertSeverity = Literal["info", "caution", "red"]
EvidenceStatus = Literal["candidate_unpromoted", "promoted"]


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
    source: Literal["p1_macro", "p2_cta", "sector_cs"]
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
    kind: Literal["stretch_context"]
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


class SectorCsRankItemModel(BaseModel):
    symbol: str
    as_of: str | None = None
    rank: int | None = None
    status: pp.SectorLeaderStatus = "insufficient_data"
    f1_mom_z: float | None = None
    f2_low_risk_z: float | None = None
    combined_z: float | None = None
    f1_decile: int | None = None
    f2_decile: int | None = None


class SectorCsRanksModel(BaseModel):
    version: str = pp.PILLARS_VERSION
    status: pp.SectorCsState = "insufficient_data"
    as_of: str | None = None
    tier: Literal["A"] = "A"
    factors: list[str] = Field(default_factory=lambda: list(pp.SECTOR_CS_FACTORS))
    top_k: int = pp.SECTOR_CS_TOP_K
    top_symbols: list[str] = Field(default_factory=list)
    items: list[SectorCsRankItemModel] = Field(default_factory=list)
    summary_zh: str = ""
    evidence_status: str = pp.SECTOR_CS_EVIDENCE_STATUS
    evidence_label_zh: str = pp.SECTOR_CS_EVIDENCE_LABEL_ZH


class P3OverlayEntryModel(BaseModel):
    """Compact per-SPDR Tier A `F1_MOM + F2_LOW_RISK` overlay for `/api/screens/sectors`."""

    symbol: str
    status: Literal["held", "entering", "exiting", "blocked_by_trend", "idle"]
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
    descriptive_only: bool = True
    evidence_status: EvidenceStatus = "candidate_unpromoted"
    p1_haircut: float | None = None
    p2_target_exposure: float | None = None
    effective_equity_budget: float | None = None
    combined_exposure_pct: float | None = None


class ProductionSignalsResponse(BaseModel):
    schema_version: Literal["tb.production_signals/2"] = "tb.production_signals/2"
    pillars_version: str = pp.PILLARS_VERSION
    as_of: str | None = None
    contains_personal_positions: Literal[False] = False
    descriptive_only: bool = True
    evidence_status: EvidenceStatus = "candidate_unpromoted"
    p1_promoted: bool = False
    p2_promoted: bool = False
    p1_tail_overlay: P1TailOverlayModel
    p2_index_cta: P2IndexCtaModel
    sector_cs_ranks: SectorCsRanksModel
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


def _is_pillar_promoted_v16(conn: sqlite3.Connection, key: str) -> bool:
    """Return True iff `key` is `promoted` with a promotable `strategy-proto-v1.6` trial."""
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM strategies AS s "
            "INNER JOIN strategy_trials AS t ON t.spec_hash = s.spec_hash "
            "WHERE s.key = ? AND s.status = 'promoted' "
            "AND t.protocol_version = ? AND t.verdict = 'promotable'",
            (key, PROTO_V16),
        ).fetchone()
    except sqlite3.OperationalError:
        return False
    return bool(row is not None and int(row[0]) > 0)


def _pillars_watermark(conn: sqlite3.Connection) -> str:
    try:
        row = conn.execute(
            "SELECT "
            "(SELECT COALESCE(MAX(as_of), '') FROM cs_scores WHERE tier = 'A'), "
            "(SELECT COUNT(*) FROM cs_scores WHERE tier = 'A'), "
            "(SELECT COALESCE(MAX(updated_at), '') FROM strategies), "
            "(SELECT COUNT(*) FROM strategies WHERE status = 'promoted'), "
            "(SELECT COALESCE(MAX(id), 0) FROM strategy_trials)"
        ).fetchone()
    except sqlite3.OperationalError:
        return "0"
    if row is None:
        return "0"
    else:
        return f"{row[0]}:{row[1]}:{row[2]}:{row[3]}:{row[4]}"


def _load_tier_a_sector_cs_scores(
    conn: sqlite3.Connection,
    *,
    as_of: str | None = None,
) -> pp.SectorCsRanksResult:
    try:
        if as_of is not None:
            dt_row = conn.execute(
                "SELECT MAX(as_of) FROM cs_scores "
                "WHERE tier = 'A' AND factor_id IN ('F1_MOM', 'F2_LOW_RISK') AND as_of <= ?",
                (as_of[:10],),
            ).fetchone()
        else:
            dt_row = conn.execute(
                "SELECT MAX(as_of) FROM cs_scores "
                "WHERE tier = 'A' AND factor_id IN ('F1_MOM', 'F2_LOW_RISK')"
            ).fetchone()
    except sqlite3.OperationalError:
        return pp.rank_tier_a_sectors_f1_f2(f1_scores={}, f2_scores={}, as_of=None)

    eff_dt = str(dt_row[0]) if dt_row is not None and dt_row[0] is not None else None
    if eff_dt is None:
        return pp.rank_tier_a_sectors_f1_f2(f1_scores={}, f2_scores={}, as_of=None)
    else:
        pass

    placeholders = ",".join("?" for _ in pp.SPDR_11)
    rows = conn.execute(
        "SELECT symbol, factor_id, z_sector_neutral, decile FROM cs_scores "
        f"WHERE tier = 'A' AND as_of = ? AND factor_id IN ('F1_MOM', 'F2_LOW_RISK') "
        f"AND symbol IN ({placeholders})",
        (eff_dt, *pp.SPDR_11),
    ).fetchall()
    f1_map: dict[str, tuple[float | None, int | None]] = {}
    f2_map: dict[str, tuple[float | None, int | None]] = {}
    for sym_raw, fid_raw, z_raw, dec_raw in rows:
        sym = str(sym_raw).upper()
        fid = str(fid_raw)
        z_val = float(z_raw) if z_raw is not None else None
        dec_val = int(dec_raw) if dec_raw is not None else None
        if fid == "F1_MOM":
            f1_map[sym] = (z_val, dec_val)
        elif fid == "F2_LOW_RISK":
            f2_map[sym] = (z_val, dec_val)
        else:
            pass

    return pp.rank_tier_a_sectors_f1_f2(
        f1_scores=f1_map,
        f2_scores=f2_map,
        as_of=eff_dt,
    )


def _build_stretch_annotations(spx_bars: list) -> list[pp.P2Annotation]:
    """Emit objective descriptive SPX stretch annotations (zero event-washout dependency)."""
    if len(spx_bars) < 200:
        return []
    else:
        pass
    closes = [float(b.close) for b in spx_bars if b.close is not None and b.close > 0.0]
    if len(closes) < 200:
        return []
    else:
        pass
    last_close = closes[-1]
    sma200 = sum(closes[-200:]) / 200.0
    if sma200 <= 0.0:
        return []
    else:
        pass
    dist_pct = (last_close / sma200 - 1.0) * 100.0
    as_of_day = spx_bars[-1].date[:10]
    return [
        pp.P2Annotation(
            key="spx_sma200_stretch",
            kind="stretch_context",
            title="SPX 距 200DMA 偏离",
            detail=(
                f"SPX 收盘 {last_close:,.2f}，距 200DMA（{sma200:,.2f}）偏离 "
                f"{dist_pct:+.1f}%（纯描述性标注）。"
            ),
            as_of=as_of_day,
            active=abs(dist_pct) >= 10.0,
            affects_sizing=False,
        )
    ]


def _build_alert_log(
    p1: pp.P1TailOverlayResult,
    p2: pp.P2IndexCtaResult,
    *,
    descriptive_only: bool,
) -> list[ProductionAlertLogItemModel]:
    items: list[ProductionAlertLogItemModel] = []
    for tr in p1.transitions:
        sev: AlertSeverity = (
            "red" if tr.to_state == "red" else ("caution" if tr.to_state == "caution" else "info")
        )
        if descriptive_only:
            detail = f"{tr.available_pillar_count} 支柱中 {tr.stressed_pillar_count} 项承压"
        else:
            hc_txt = f"{tr.haircut:.1f}×" if tr.haircut is not None else "—"
            detail = (
                f"{tr.available_pillar_count} 支柱中 {tr.stressed_pillar_count} 项承压，"
                f"风险系数 {hc_txt}"
            )
        items.append(
            ProductionAlertLogItemModel(
                date=tr.date,
                source="p1_macro",
                severity=sev,
                title=f"P1 尾部预警：{tr.from_state} → {tr.to_state}",
                detail=detail,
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
                    detail=f"收盘 {fl.close:,.2f}",
                    symbol=fl.symbol,
                )
            )
    items.sort(key=lambda row: row.date, reverse=True)
    return items[:40]


def _format_descriptive_p1_summary(model: P1TailOverlayModel) -> str:
    avail = model.available_pillar_count
    stressed = model.stressed_pillar_count
    if avail <= 0:
        return f"{model.state_label} · 宏观支柱有效数据暂缺。"
    elif stressed <= 0:
        return f"{model.state_label} · {avail} 项宏观支柱均处平稳区间。"
    elif stressed >= avail:
        return f"{model.state_label} · {avail} 项宏观支柱全部承压。"
    else:
        return f"{model.state_label} · {avail} 项宏观支柱中 {stressed} 项承压，其余暂平稳。"


def _redact_p1_for_descriptive(model: P1TailOverlayModel) -> P1TailOverlayModel:
    redacted_tr = [t.model_copy(update={"haircut": None}) for t in model.transitions]
    return model.model_copy(
        update={
            "haircut": None,
            "evidence_status": "candidate_unpromoted",
            "evidence_label_zh": pp.P1_EVIDENCE_LABEL_ZH,
            "summary_zh": _format_descriptive_p1_summary(model),
            "transitions": redacted_tr,
        }
    )


def _redact_p2_for_descriptive(model: P2IndexCtaModel) -> P2IndexCtaModel:
    redacted_items = [
        it.model_copy(
            update={
                "rung": None,
                "target_exposure": None,
                "p1_haircut": None,
                "effective_exposure": None,
                "prev_effective_exposure": None,
                "vol_target_mult": None,
            }
        )
        for it in model.items
    ]
    return model.model_copy(
        update={
            "evidence_status": "candidate_unpromoted",
            "evidence_label_zh": pp.P2_EVIDENCE_LABEL_ZH,
            "items": redacted_items,
        }
    )


def build_production_signals(
    conn: sqlite3.Connection,
    *,
    as_of: str | None = None,
) -> ProductionSignalsResponse:
    """Compute memo-cached `tb.production_signals/2` response."""
    from app.screens import market as market_screen

    wm = _pillars_watermark(conn)
    key = f"production_signals:v2:{as_of or 'live'}:wm={wm}"

    def _compute() -> ProductionSignalsResponse:
        p1_promoted = _is_pillar_promoted_v16(conn, P1_PILLAR_KEY)
        p2_promoted = _is_pillar_promoted_v16(conn, P2_PILLAR_KEY)
        both_promoted = p1_promoted and p2_promoted
        descriptive_only = not both_promoted
        ev_status: EvidenceStatus = "promoted" if both_promoted else "candidate_unpromoted"

        spx_bars = store.get_bars(conn, "SPX")
        qqq_bars = store.get_bars(conn, "QQQ")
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

        annotations = _build_stretch_annotations(spx_bars)
        p2_res = pp.compute_p2_index_cta(
            spx_bars=spx_bars,
            qqq_bars=qqq_bars,
            p1_haircut=p1_res.haircut,
            prev_p1_haircut=prev_p1_haircut,
            annotations=annotations,
            as_of=eff_as_of,
        )
        spx_cta = p2_res.items[0]
        sector_cs = _load_tier_a_sector_cs_scores(conn, as_of=eff_as_of)
        sig_as_of = eff_as_of or spx_cta.as_of or sector_cs.as_of

        posture_res = pp.compute_production_posture(
            p1_res, p2_res, descriptive_only=descriptive_only
        )
        changes_res = pp.compute_production_changes(
            sig_as_of, p1_res, p2_res, descriptive_only=descriptive_only
        )
        next_triggers_res = pp.compute_production_next_triggers(
            sig_as_of, p1_res, p2_res, descriptive_only=descriptive_only
        )
        alert_log = _build_alert_log(p1_res, p2_res, descriptive_only=descriptive_only)

        p1_model = P1TailOverlayModel.model_validate(p1_res.to_dict())
        p2_model = P2IndexCtaModel.model_validate(p2_res.to_dict())
        if not p1_promoted:
            p1_model = _redact_p1_for_descriptive(p1_model)
        else:
            p1_model = p1_model.model_copy(
                update={"evidence_status": "promoted", "evidence_label_zh": "已过 v1.6 晋升"}
            )
        if not p2_promoted:
            p2_model = _redact_p2_for_descriptive(p2_model)
        else:
            p2_model = p2_model.model_copy(
                update={"evidence_status": "promoted", "evidence_label_zh": "已过 v1.6 晋升"}
            )

        if both_promoted:
            eff_exp = spx_cta.effective_exposure
            comb_pct = round(eff_exp * 100.0, 1) if eff_exp is not None else None
            composition = HierarchicalCompositionModel(
                primary_symbol="SPX",
                descriptive_only=False,
                evidence_status="promoted",
                p1_haircut=p1_res.haircut,
                p2_target_exposure=spx_cta.target_exposure,
                effective_equity_budget=eff_exp,
                combined_exposure_pct=comb_pct,
            )
        else:
            composition = HierarchicalCompositionModel(
                primary_symbol="SPX",
                descriptive_only=True,
                evidence_status="candidate_unpromoted",
                p1_haircut=None,
                p2_target_exposure=None,
                effective_equity_budget=None,
                combined_exposure_pct=None,
            )

        return ProductionSignalsResponse(
            as_of=sig_as_of,
            descriptive_only=descriptive_only,
            evidence_status=ev_status,
            p1_promoted=p1_promoted,
            p2_promoted=p2_promoted,
            p1_tail_overlay=p1_model,
            p2_index_cta=p2_model,
            sector_cs_ranks=SectorCsRanksModel.model_validate(sector_cs.to_dict()),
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
    """Return `{symbol: P3OverlayEntryModel}` derived from Tier A `F1_MOM + F2_LOW_RISK` ranks."""
    sector_cs = _load_tier_a_sector_cs_scores(conn, as_of=as_of)
    out: dict[str, P3OverlayEntryModel] = {}
    for item in sector_cs.items:
        ov_status: Literal["held", "idle"] = "held" if item.status == "leader" else "idle"
        out[item.symbol] = P3OverlayEntryModel(
            symbol=item.symbol,
            status=ov_status,
            rank=item.rank,
            composite_rs_pct=item.combined_z,
            sleeve_weight=0.0,
            allocated_weight=0.0,
            delta_weight_1w=0.0,
            atr20_stop_ref=None,
            as_of=item.as_of,
        )
    return out


@router.get(
    "/api/screens/production-signals",
    operation_id="getProductionSignals",
    response_model=ProductionSignalsResponse,
)
def get_production_signals_endpoint(
    conn: ReadConn,
    request: Request,
) -> Response:
    """Read-only `tb.production_signals/2` payload (zero LLM, zero personal data)."""
    wm = _pillars_watermark(conn)
    key = f"production_signals:http:v2:wm={wm}"
    return memo.cached_response(
        request,
        conn,
        key,
        lambda: build_production_signals(conn),
    )
