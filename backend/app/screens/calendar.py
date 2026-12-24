"""Read-only US Tier-1 macro & monthly OpEx calendar endpoint (`GET /api/calendar/macro`).

Strictly public deterministic calendar data (`contains_personal_positions: false`):
- Exposes upcoming/recent FOMC, CPI, PCE, NFP releases and 3rd-Friday US equity OpEx dates.
- Rejects any unknown or personal-position query parameters fail-closed with HTTP 422.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.deps import Now
from app.domain import macro_calendar as mcal

router = APIRouter()

ALLOWED_QUERY_PARAMS: frozenset[str] = frozenset({"days_back", "days_ahead", "as_of"})


class MacroCalendarItemModel(BaseModel):
    """Single deterministic US macro release or monthly equity OpEx calendar entry."""

    date: str
    event_code: Literal["FOMC", "CPI", "PCE", "NFP", "OPEX"]
    title: str
    release_time_et: str
    published_at: str
    pillar: Literal["rates", "cross", "vol"]
    is_quarterly_opex: bool = False
    days_from_ref: int


class MacroCalendarResponse(BaseModel):
    """Public deterministic macro & OpEx calendar response (zero personal data)."""

    schema_version: Literal["tb.calendar_macro/1"] = "tb.calendar_macro/1"
    as_of: str
    contains_personal_positions: Literal[False] = False
    window_days_back: int
    window_days_ahead: int
    events: list[MacroCalendarItemModel] = Field(default_factory=list)


def _resolve_ref_date(as_of: str | None, fallback_day: date) -> date:
    if as_of is None:
        return fallback_day
    else:
        cleaned = as_of.strip()
        if len(cleaned) != 10:
            raise ValueError("as_of 必须为 YYYY-MM-DD 格式")
        else:
            return date.fromisoformat(cleaned)


@router.get(
    "/api/calendar/macro",
    operation_id="getMacroCalendar",
    response_model=MacroCalendarResponse,
)
def get_macro_calendar(
    request: Request,
    now: Now,
    days_back: int = Query(default=14, ge=0, le=90, description="向前回溯自然日数"),
    days_ahead: int = Query(default=90, ge=1, le=365, description="向后前瞻自然日数"),
    as_of: str | None = Query(default=None, description="可选参考日期 YYYY-MM-DD"),
) -> MacroCalendarResponse:
    """Return deterministic US Tier-1 macro releases (FOMC/CPI/PCE/NFP) and 3rd-Friday OpEx."""
    unexpected = sorted(set(request.query_params.keys()) - ALLOWED_QUERY_PARAMS)
    if unexpected:
        raise HTTPException(
            status_code=422,
            detail=f"不支持或禁止传入的查询参数：{', '.join(unexpected)}",
        )
    else:
        pass
    try:
        ref_day = _resolve_ref_date(as_of, now.astimezone(mcal.NEW_YORK).date())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    rows = mcal.list_macro_calendar_with_opex(
        ref_day,
        days_back=days_back,
        days_ahead=days_ahead,
    )
    return MacroCalendarResponse(
        as_of=ref_day.isoformat(),
        window_days_back=days_back,
        window_days_ahead=days_ahead,
        events=[MacroCalendarItemModel.model_validate(row) for row in rows],
    )
