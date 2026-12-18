"""Market breadth & internal health screen (SP500 >=95% gate, divergence, offense/defense)."""

import json
import math
import sqlite3
from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.data import store
from app.deps import ReadConn
from app.domain import breadth, macro_dimensions
from app.domain.market import Series
from app.screens import memo
from app.screens.memo import remember
from app.universe import TRACKED

router = APIRouter()

SPX_MEMBERS = Path(__file__).resolve().parents[1] / "data" / "spx_members.json"
CONSTITUENT_BAR_LIMIT = 520
INTERNAL_FALLBACK_LOOKBACK = 5
THREE_STATE_COOLDOWN_DAYS = 10
LABELS = {sym: label for sym, label, _ in TRACKED}
LABELS.update(
    {
        "SPY": "标普500 ETF",
        "QQQ": "纳斯达克100 ETF",
        "IWM": "罗素2000 ETF",
        "RSP": "等权标普500 ETF",
    }
)
BREADTH_INDICES = ("SPY", "QQQ", "IWM", "RSP")


class BreadthCoverageModel(BaseModel):
    total: int
    aligned: int
    coverage_pct: float
    gate_pct: float
    gate_passed: bool
    gate_reason: str | None


class InternalBreadthModel(BaseModel):
    as_of: str | None
    coverage: BreadthCoverageModel
    above_ema20_pct: float | None
    above_ma50_pct: float | None
    above_ma200_pct: float | None
    new_high_52w: int | None
    new_low_52w: int | None
    net_new_high_52w: int | None
    eligible_ema20: int
    eligible_ma50: int
    eligible_ma200: int
    eligible_52w: int
    survivor_bias_warning: str


class BreadthHistoryPointModel(BaseModel):
    date: str
    coverage_pct: float
    gate_passed: bool
    above_ema20_pct: float | None
    above_ma50_pct: float | None
    above_ma200_pct: float | None
    net_new_high_52w: int | None
    spx_close: float | None = None
    rsp_spy_ratio: float | None = None


class IndexSnapshotModel(BaseModel):
    symbol: str
    label: str
    as_of: str | None
    close: float | None
    change_1d: float | None
    change_1w: float | None
    change_1m: float | None
    vs_ma50: float | None
    vs_ma200: float | None


class StructureRatioModel(BaseModel):
    key: str
    label: str
    group: breadth.RatioGroup
    as_of: str | None
    value: float | None
    change_1d: float | None
    change_1w: float | None
    change_1m: float | None
    above_ma50: bool | None
    pct_1y: float | None
    sparkline: list[float]


class BreadthScreen(BaseModel):
    as_of: str | None
    breadth_version: str
    survivor_bias_warning: str
    internal: InternalBreadthModel
    history: list[BreadthHistoryPointModel]
    top_divergence_dates: list[str] = Field(default_factory=list)
    breadth_state: macro_dimensions.BreadthStateCode = "unknown"
    breadth_state_label_zh: str = ""
    breadth_state_explainer_zh: str = ""
    breadth_state_tone: macro_dimensions.Tone = "neutral"
    narrowing_dates: list[str] = Field(default_factory=list)
    thrust_dates: list[str] = Field(default_factory=list)
    washout_dates: list[str] = Field(default_factory=list)
    indices: list[IndexSnapshotModel]
    divergence_ratios: list[StructureRatioModel]
    offense_defense: list[StructureRatioModel]


def _spx_constituents() -> tuple[str, ...]:
    if not SPX_MEMBERS.is_file():
        return ()
    else:
        loaded = json.loads(SPX_MEMBERS.read_text(encoding="utf-8"))
        return tuple(sym for sym in loaded if isinstance(sym, str))


def validate_as_of(as_of: str | None) -> str | None:
    if as_of is None:
        return None
    else:
        pass
    text = as_of.strip()
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        raise ValueError(f"无效日期格式 {as_of!r}（应为 YYYY-MM-DD）")
    else:
        pass
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"无效日期格式 {as_of!r}（应为 YYYY-MM-DD）") from exc
    return text


def _build_rsp_spy_by_date(
    rsp_series: Series,
    spy_series: Series,
    *,
    cutoff: str | None,
) -> dict[str, float]:
    """Compute exact-date aligned `RSP / SPY` across full causal history (`<= cutoff`)."""
    spy_map: dict[str, float] = {}
    for d, v in spy_series:
        day = d[:10]
        if cutoff is not None and day > cutoff:
            continue
        else:
            pass
        if math.isfinite(v) and v > 0.0:
            spy_map[day] = float(v)
        else:
            pass

    out: dict[str, float] = {}
    for d, rv in rsp_series:
        day = d[:10]
        if cutoff is not None and day > cutoff:
            continue
        else:
            pass
        if not math.isfinite(rv) or rv <= 0.0:
            continue
        else:
            pass
        sv = spy_map.get(day)
        if sv is not None and sv > 0.0:
            out[day] = float(rv) / sv
        else:
            pass
    return out


def _build_breadth_screen(conn: sqlite3.Connection, as_of: str | None = None) -> BreadthScreen:
    cutoff_arg = validate_as_of(as_of)
    bars_cache: dict[str, Series] = {}

    def closes(symbol: str) -> Series:
        if symbol not in bars_cache:
            bars_cache[symbol] = [(b.date, b.close) for b in store.get_bars(conn, symbol)]
        else:
            pass
        return bars_cache[symbol]

    spy_all = closes("SPY")
    spy_series = [pt for pt in spy_all if cutoff_arg is None or pt[0] <= cutoff_arg]
    target_day = spy_series[-1][0] if spy_series else None
    cutoff = target_day if target_day is not None else cutoff_arg

    constituents = _spx_constituents()
    bars_by_symbol = (
        store.recent_bars(conn, list(constituents), limit=CONSTITUENT_BAR_LIMIT, as_of=target_day)
        if target_day is not None and constituents
        else {}
    )
    internal = breadth.compute_internal_breadth(constituents, bars_by_symbol, target_day)
    if cutoff_arg is None and not internal.coverage.gate_passed and len(spy_series) > 1:
        prior_days = [d for d, _ in spy_series[-2 : -(INTERNAL_FALLBACK_LOOKBACK + 2) : -1]]
        for cand_day in prior_days:
            cand_internal = breadth.compute_internal_breadth(constituents, bars_by_symbol, cand_day)
            if cand_internal.coverage.gate_passed:
                internal = cand_internal
                break
            else:
                pass
    else:
        pass
    session_dates = [d for d, _ in spy_series[-breadth.HISTORY_DAYS :]] if target_day else []
    history = (
        breadth.compute_breadth_history(
            constituents, bars_by_symbol, session_dates, limit=breadth.HISTORY_DAYS
        )
        if session_dates
        else []
    )

    index_cards = [
        breadth.index_snapshot(sym, LABELS.get(sym, sym), closes(sym), as_of=cutoff)
        for sym in BREADTH_INDICES
    ]

    div_ratios = [
        breadth.structure_ratio(
            "RSP_SPY",
            "标普等权 ÷ 标普市值（RSP ÷ SPY）",
            "divergence",
            closes("RSP"),
            closes("SPY"),
            as_of=cutoff,
        ),
        breadth.structure_ratio(
            "QQQ_SPY",
            "纳指100 ÷ 标普500（QQQ ÷ SPY）",
            "divergence",
            closes("QQQ"),
            closes("SPY"),
            as_of=cutoff,
        ),
        breadth.structure_ratio(
            "RUT_NDX",
            "罗素2000 ÷ 纳指100（RUT ÷ NDX）",
            "divergence",
            closes("RUT"),
            closes("NDX"),
            as_of=cutoff,
        ),
    ]
    off_def = [
        breadth.structure_ratio(
            "XLY_XLP",
            "可选 ÷ 必选消费（XLY ÷ XLP）",
            "offense_defense",
            closes("XLY"),
            closes("XLP"),
            as_of=cutoff,
        ),
        breadth.structure_ratio(
            "XLK_XLU",
            "科技 ÷ 公用事业（XLK ÷ XLU）",
            "offense_defense",
            closes("XLK"),
            closes("XLU"),
            as_of=cutoff,
        ),
        breadth.structure_ratio(
            "SOXX_SPY",
            "半导体 ÷ 标普500（SOXX ÷ SPY）",
            "offense_defense",
            closes("SOXX"),
            closes("SPY"),
            as_of=cutoff,
        ),
    ]

    spx_all = closes("SPX")
    spx_series = [pt for pt in spx_all if cutoff is None or pt[0] <= cutoff]
    spx_by_date = {
        d[:10]: round(float(v), 4) for d, v in spx_series if math.isfinite(v) and v > 0.0
    }
    rsp_spy_by_date = _build_rsp_spy_by_date(closes("RSP"), spy_all, cutoff=cutoff)

    if cutoff_arg is None and internal.coverage.gate_passed and internal.as_of is not None:
        three_state_as_of: str | None = internal.as_of
    else:
        three_state_as_of = cutoff

    three_state_rows = [
        {
            "date": p.date,
            "gate_passed": p.gate_passed,
            "spx_close": spx_by_date.get(p.date[:10]),
            "above_ema20_pct": p.above_ema20_pct,
            "above_ma50_pct": p.above_ma50_pct,
        }
        for p in history
    ]
    three_state = macro_dimensions.classify_breadth_three_state(
        three_state_rows,
        rsp_spy_by_date=rsp_spy_by_date if rsp_spy_by_date else None,
        cooldown_days=THREE_STATE_COOLDOWN_DAYS,
        as_of=three_state_as_of,
    )
    narrowing_dates = list(three_state.narrowing_dates)
    thrust_dates = list(three_state.thrust_dates)
    washout_dates = list(three_state.washout_dates)
    top_divergence_dates = list(narrowing_dates)

    return BreadthScreen(
        as_of=target_day,
        breadth_version=breadth.VERSION,
        survivor_bias_warning=breadth.SURVIVOR_BIAS_WARNING,
        internal=InternalBreadthModel(
            as_of=internal.as_of,
            coverage=BreadthCoverageModel(
                total=internal.coverage.total,
                aligned=internal.coverage.aligned,
                coverage_pct=internal.coverage.coverage_pct,
                gate_pct=internal.coverage.gate_pct,
                gate_passed=internal.coverage.gate_passed,
                gate_reason=internal.coverage.gate_reason,
            ),
            above_ema20_pct=internal.above_ema20_pct,
            above_ma50_pct=internal.above_ma50_pct,
            above_ma200_pct=internal.above_ma200_pct,
            new_high_52w=internal.new_high_52w,
            new_low_52w=internal.new_low_52w,
            net_new_high_52w=internal.net_new_high_52w,
            eligible_ema20=internal.eligible_ema20,
            eligible_ma50=internal.eligible_ma50,
            eligible_ma200=internal.eligible_ma200,
            eligible_52w=internal.eligible_52w,
            survivor_bias_warning=internal.survivor_bias_warning,
        ),
        history=[
            BreadthHistoryPointModel(
                date=p.date,
                coverage_pct=p.coverage_pct,
                gate_passed=p.gate_passed,
                above_ema20_pct=p.above_ema20_pct,
                above_ma50_pct=p.above_ma50_pct,
                above_ma200_pct=p.above_ma200_pct,
                net_new_high_52w=p.net_new_high_52w,
                spx_close=spx_by_date.get(p.date[:10]),
                rsp_spy_ratio=(
                    round(rsp_spy_by_date[p.date[:10]], 4)
                    if p.date[:10] in rsp_spy_by_date
                    else None
                ),
            )
            for p in history
        ],
        top_divergence_dates=top_divergence_dates,
        breadth_state=three_state.current_state,
        breadth_state_label_zh=three_state.current_label_zh,
        breadth_state_explainer_zh=three_state.current_explainer_zh,
        breadth_state_tone=three_state.current_tone,
        narrowing_dates=narrowing_dates,
        thrust_dates=thrust_dates,
        washout_dates=washout_dates,
        indices=[
            IndexSnapshotModel(
                symbol=item.symbol,
                label=item.label,
                as_of=item.as_of,
                close=item.close,
                change_1d=item.change_1d,
                change_1w=item.change_1w,
                change_1m=item.change_1m,
                vs_ma50=item.vs_ma50,
                vs_ma200=item.vs_ma200,
            )
            for item in index_cards
        ],
        divergence_ratios=[
            StructureRatioModel(
                key=r.key,
                label=r.label,
                group=r.group,
                as_of=r.as_of,
                value=r.value,
                change_1d=r.change_1d,
                change_1w=r.change_1w,
                change_1m=r.change_1m,
                above_ma50=r.above_ma50,
                pct_1y=r.pct_1y,
                sparkline=r.sparkline,
            )
            for r in div_ratios
        ],
        offense_defense=[
            StructureRatioModel(
                key=r.key,
                label=r.label,
                group=r.group,
                as_of=r.as_of,
                value=r.value,
                change_1d=r.change_1d,
                change_1w=r.change_1w,
                change_1m=r.change_1m,
                above_ma50=r.above_ma50,
                pct_1y=r.pct_1y,
                sparkline=r.sparkline,
            )
            for r in off_def
        ],
    )


def breadth_screen(conn: sqlite3.Connection, *, as_of: str | None = None) -> BreadthScreen:
    validated = validate_as_of(as_of)
    key = "breadth:v8" if validated is None else f"breadth:v8:{validated}"
    return remember(conn, key, lambda: _build_breadth_screen(conn, validated))


@router.get("/api/screens/breadth", operation_id="getBreadthScreen", response_model=BreadthScreen)
def get_breadth_screen(request: Request, conn: ReadConn, as_of: str | None = None) -> Response:
    try:
        validated = validate_as_of(as_of)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    key = "breadth:v8" if validated is None else f"breadth:v8:{validated}"
    return memo.cached_response(request, conn, key, lambda: _build_breadth_screen(conn, validated))
