"""Lightweight status endpoints (`GET /api/status`, `GET /api/status/stale`) for generation sync."""

import json
import os
import sqlite3
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.data import freshness, store
from app.deps import Now, ReadConn
from app.screens import memo

router = APIRouter()

STATUS_STALE_PREVIEW_LIMIT = 20
_STATE_PRIORITY: dict[str, int] = {"quarantined": 0, "missing": 1, "stale": 2}
_CORE_BAR_KEYS: frozenset[str] = frozenset(freshness.CORE_BAR_SYMBOLS)
HEALTH_SCHEMA_VERSION = "tb.unit_health/1"
HEALTH_DIR_ENV = "TB_HEALTH_DIR"
HEALTH_STALE_HOURS_ENV = "TB_HEALTH_STALE_HOURS"
HEALTH_MAX_FILE_BYTES = 65536
_DAILY_STALE_HOURS = 36.0
_REFRESH_STALE_HOURS = 84.0
_WEEKLY_STALE_HOURS = 192.0
_AUTOMATION_SEVERITY: dict[str, int] = {
    "failed": 0,
    "stale": 1,
    "degraded": 2,
    "paused": 3,
    "ok": 4,
}
_VALID_HEALTH_STATUSES: frozenset[str] = frozenset({"ok", "degraded", "failed", "paused"})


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


class UnitHealthModel(BaseModel):
    unit: str
    status: Literal["ok", "degraded", "failed", "paused", "stale"]
    last_run_at: str | None = None
    last_ok_at: str | None = None
    age_hours: float | None = None
    exit_code: int | None = None
    summary: str | None = None
    error: str | None = None
    action_needed_count: int = 0


class StatusResponse(BaseModel):
    generation: int
    as_of: str | None
    generated_at: str
    cache_entries: int
    cache_bytes: int
    freshness: FreshnessPayload
    automation: list[UnitHealthModel] = Field(default_factory=list)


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


def _parse_health_ts(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    else:
        pass
    try:
        parsed = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    else:
        return parsed.astimezone(UTC)


def _health_stale_threshold(unit: str) -> float:
    raw_override = os.environ.get(HEALTH_STALE_HOURS_ENV, "").strip()
    if raw_override:
        try:
            val = float(raw_override)
            if val > 0:
                return val
            else:
                pass
        except ValueError:
            pass
    else:
        pass
    if unit == "tradingboard-refresh-weekly":
        return _WEEKLY_STALE_HOURS
    elif unit.startswith("tradingboard-refresh"):
        return _REFRESH_STALE_HOURS
    else:
        return _DAILY_STALE_HOURS


def _read_health_file(path: Path, now_utc: datetime) -> UnitHealthModel | None:
    if path.name.startswith(".") or path.name.endswith(".tmp") or path.suffix != ".json":
        return None
    else:
        pass
    o_nofollow = getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), os.O_RDONLY | o_nofollow)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > HEALTH_MAX_FILE_BYTES:
            return None
        else:
            raw_bytes = os.read(fd, HEALTH_MAX_FILE_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(raw_bytes) > HEALTH_MAX_FILE_BYTES:
        return None
    else:
        pass
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict) or parsed.get("schema_version") != HEALTH_SCHEMA_VERSION:
        return None
    else:
        pass
    unit = str(parsed.get("unit") or "").strip()
    if not unit:
        return None
    else:
        pass
    raw_status = str(parsed.get("status") or "").strip().lower()
    if raw_status not in _VALID_HEALTH_STATUSES:
        return None
    else:
        pass
    last_run_raw = parsed.get("last_run_at")
    last_run_dt = _parse_health_ts(last_run_raw)
    age_hours: float | None = None
    if last_run_dt is not None:
        age_hours = round(max(0.0, (now_utc - last_run_dt).total_seconds() / 3600.0), 2)
    else:
        pass
    raw_action = parsed.get("action_needed_count")
    if isinstance(raw_action, int) and not isinstance(raw_action, bool) and raw_action >= 0:
        action_needed = raw_action
    else:
        action_needed = 0
    final_status: Literal["ok", "degraded", "failed", "paused", "stale"] = raw_status  # type: ignore[assignment]
    if final_status == "ok" and age_hours is not None and age_hours > _health_stale_threshold(unit):
        final_status = "stale"
        action_needed = max(1, action_needed)
    else:
        pass
    raw_rc = parsed.get("exit_code")
    exit_code = raw_rc if isinstance(raw_rc, int) and not isinstance(raw_rc, bool) else None
    last_ok_raw = parsed.get("last_ok_at")
    summary_raw = parsed.get("summary")
    error_raw = parsed.get("error")
    return UnitHealthModel(
        unit=unit[:80],
        status=final_status,
        last_run_at=last_run_dt.isoformat() if last_run_dt is not None else None,
        last_ok_at=str(last_ok_raw)[:64] if isinstance(last_ok_raw, str) and last_ok_raw else None,
        age_hours=age_hours,
        exit_code=exit_code,
        summary=str(summary_raw)[:240] if isinstance(summary_raw, str) and summary_raw else None,
        error=str(error_raw)[:240] if isinstance(error_raw, str) and error_raw else None,
        action_needed_count=action_needed,
    )


def _read_automation_health(now: datetime, health_dir: Path | None = None) -> list[UnitHealthModel]:
    """Read `tb.unit_health/1` files from `TB_HEALTH_DIR` (max depth 1, O_NOFOLLOW, <=64KB)."""
    if health_dir is None:
        raw_dir = os.environ.get(HEALTH_DIR_ENV, "").strip()
        if not raw_dir:
            return []
        else:
            root = Path(raw_dir)
    else:
        root = health_dir
    if root.is_symlink() or not root.is_dir():
        return []
    else:
        pass
    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    candidates: list[Path] = []
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    for entry in entries:
        if entry.name.startswith(".") or entry.is_symlink():
            continue
        elif entry.is_file():
            candidates.append(entry)
        elif entry.is_dir():
            try:
                sub_entries = sorted(entry.iterdir(), key=lambda p: p.name)
            except OSError:
                continue
            for sub in sub_entries:
                if sub.name.startswith(".") or sub.is_symlink():
                    continue
                elif sub.is_file():
                    candidates.append(sub)
                else:
                    pass
        else:
            pass
    units: list[UnitHealthModel] = []
    for cand in candidates:
        model = _read_health_file(cand, now_utc)
        if model is not None:
            units.append(model)
        else:
            pass
    units.sort(key=lambda u: (_AUTOMATION_SEVERITY.get(u.status, 9), u.unit))
    return units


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
        automation=_read_automation_health(now),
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
