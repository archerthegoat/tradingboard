"""Lightweight status endpoints (`GET /api/status`, `GET /api/status/stale`) for generation sync."""

import sqlite3
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app.data import freshness, store
from app.deps import Now, ReadConn
from app.screens import memo

router = APIRouter()

STATUS_STALE_PREVIEW_LIMIT = 20
_STATE_PRIORITY: dict[str, int] = {"quarantined": 0, "missing": 1, "stale": 2}
_CORE_BAR_KEYS: frozenset[str] = frozenset(freshness.CORE_BAR_SYMBOLS)


class FreshnessGroupModel(BaseModel):
    key: Literal["bars", "macro", "iv", "positioning", "fundamentals"]
    label: str
    fresh: int
    total: int
    state: Literal["ok", "late"]
    has_quarantined: bool = False


class FreshnessStaleModel(BaseModel):
    key: str
    group: Literal["bars", "macro", "iv", "positioning", "fundamentals"]
    as_of: str | None
    lag_sessions: int | None
    sla_sessions: int
    state: Literal["stale", "quarantined", "missing"]
    source: str
    last_error: str | None


class FreshnessPayload(BaseModel):
    expected_session: str | None
    groups: list[FreshnessGroupModel]
    stale: list[FreshnessStaleModel]
    stale_total: int = 0
    stale_truncated: bool = False


class StatusResponse(BaseModel):
    generation: int
    as_of: str | None
    generated_at: str
    cache_entries: int
    cache_bytes: int
    freshness: FreshnessPayload


class StatusStaleResponse(BaseModel):
    generation: int
    expected_session: str | None
    total: int
    items: list[FreshnessStaleModel]


class _FreshnessBundle(BaseModel):
    payload: FreshnessPayload
    all_stale: list[FreshnessStaleModel]


def _is_bulk_spx_bar(item: freshness.FreshnessItem) -> bool:
    return item.group == "bars" and item.key not in _CORE_BAR_KEYS


def _ordered_stale_models(
    snap: freshness.FreshnessSnapshot,
) -> tuple[list[FreshnessStaleModel], list[FreshnessStaleModel]]:
    """Return `(preview_stale, all_stale)`.

    Guarantees all `quarantined` items plus all non-bulk-SPX (`macro`, `iv`, `positioning`,
    `fundamentals`, and `CORE_BAR_SYMBOLS`) items are never evicted from the `/api/status`
    preview, while capping bulk non-core SPX tickers so polling payloads stay compact.
    """
    active = [it for it in snap.stale if it.state != "ok"]
    priority_items = sorted(
        (it for it in active if it.state == "quarantined" or not _is_bulk_spx_bar(it)),
        key=lambda it: _STATE_PRIORITY.get(it.state, 9),
    )
    bulk_spx_items = sorted(
        (it for it in active if it.state != "quarantined" and _is_bulk_spx_bar(it)),
        key=lambda it: _STATE_PRIORITY.get(it.state, 9),
    )

    def _to_model(it: freshness.FreshnessItem) -> FreshnessStaleModel:
        return FreshnessStaleModel(
            key=it.key,
            group=it.group,
            as_of=it.as_of,
            lag_sessions=it.lag_sessions,
            sla_sessions=it.sla_sessions,
            state=it.state,  # type: ignore[arg-type]
            source=it.source,
            last_error=it.last_error,
        )

    priority_models = [_to_model(it) for it in priority_items]
    bulk_models = [_to_model(it) for it in bulk_spx_items]
    all_stale = [*priority_models, *bulk_models]
    remaining_slots = max(0, STATUS_STALE_PREVIEW_LIMIT - len(priority_models))
    preview = [*priority_models, *bulk_models[:remaining_slots]]
    return preview, all_stale


def _build_freshness_bundle(conn: sqlite3.Connection, now: datetime) -> _FreshnessBundle:
    snap = freshness.evaluate_freshness(conn, now)
    preview_stale, all_stale = _ordered_stale_models(snap)
    quarantined_groups = {it.group for it in all_stale if it.state == "quarantined"}
    payload = FreshnessPayload(
        expected_session=snap.expected_session,
        groups=[
            FreshnessGroupModel(
                key=g.key,
                label=g.label,
                fresh=g.fresh,
                total=g.total,
                state=g.state,
                has_quarantined=g.key in quarantined_groups,
            )
            for g in snap.groups
        ],
        stale=preview_stale,
        stale_total=len(all_stale),
        stale_truncated=len(preview_stale) < len(all_stale),
    )
    return _FreshnessBundle(payload=payload, all_stale=all_stale)


@router.get("/api/status", operation_id="getStatus")
def get_status(conn: ReadConn, now: Now) -> StatusResponse:
    latest = store.last_closes(conn, "SPY", n=1)
    entry = memo.remember_entry(
        conn,
        "status:freshness",
        lambda: _build_freshness_bundle(conn, now),
        session_day=memo.ny_session_day(now),
    )
    bundle: _FreshnessBundle = entry.value
    generation = entry.stamp[0] if entry.stamp else store.read_generation(conn)
    entries, total_bytes = memo.stats()
    return StatusResponse(
        generation=generation,
        as_of=latest[0][0] if latest else None,
        generated_at=now.isoformat(timespec="seconds"),
        cache_entries=entries,
        cache_bytes=total_bytes,
        freshness=bundle.payload,
    )


@router.get("/api/status/stale", operation_id="getStatusStale")
def get_status_stale(conn: ReadConn, now: Now) -> StatusStaleResponse:
    entry = memo.remember_entry(
        conn,
        "status:freshness",
        lambda: _build_freshness_bundle(conn, now),
        session_day=memo.ny_session_day(now),
    )
    bundle: _FreshnessBundle = entry.value
    generation = entry.stamp[0] if entry.stamp else store.read_generation(conn)
    return StatusStaleResponse(
        generation=generation,
        expected_session=bundle.payload.expected_session,
        total=len(bundle.all_stale),
        items=bundle.all_stale,
    )
