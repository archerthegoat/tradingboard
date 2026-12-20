"""FastAPI route handlers for `/api/events*`."""

from __future__ import annotations

import json
import math
import sqlite3
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.data import store
from app.deps import (
    Conn,
    Now,
    ReadConn,
    enforce_cli_human_privilege,
    get_now,
    require_human_privilege,
    require_write_token,
    resolve_request_actor,
)
from app.domain import events as ev
from app.domain import events_validation as ev_val
from app.screens import memo
from app.screens._events_eval import (
    _build_dev_descriptive_report,
    _build_get_event,
    _build_list_events,
    _check_pinned_refs,
    _evaluate_promote_eligibility,
    _events_db_watermark,
    _invalidate_event_caches,
    _is_published_legacy_v11,
    _latest_specs_and_versions,
    _normalize_v2_report_dict,
    _now_iso,
    _row_to_model,
    _safe_current_fdr,
    _trial_row_to_model,
    _try_trial_row_to_model,
    _unpublish_dependents,
)
from app.screens._events_inputs import (
    _collect_needed_readings,
    catalog_keys,
    load_event_inputs,
)
from app.screens._events_models import (
    EventBacktestResponse,
    EventCoOccurrenceResponse,
    EventCreateRequest,
    EventRecordModel,
    EventTrialCreateRequest,
    EventTrialModel,
    EventTrialResponse,
    EventTrialsListResponse,
)
from app.screens._events_v8 import (
    MAX_RADAR_EPISODE_PATHS,  # noqa: F401
    EnrichedEventRecordModel,
    EnrichedEventsListResponse,
    EnrichedEventsRadarResponse,
    EnrichedEventTimelineResponse,
    EnrichedPublishedRadarEventItem,  # noqa: F401
    EpisodeForwardPathModel,  # noqa: F401
    _build_enriched_event_timeline,
    _build_enriched_events_radar,
    _build_event_strategy_lineage_maps,
    _enrich_event_record_with_lineage,
    _event_timeline_cache_key,
    _resolve_strategies_for_event,
    _strategies_lineage_watermark,
    read_enriched_event_timeline,  # noqa: F401
)
from app.screens._events_views import (
    _build_event_co_occurrence,
)
from app.universe import (
    EVENT_TARGET_SYMBOLS,
)

router = APIRouter()


@router.get("/api/events", operation_id="listEvents", response_model=EnrichedEventsListResponse)
def list_events_endpoint(
    conn: ReadConn,
    include_archived: bool = Query(default=False),
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    wm = _events_db_watermark(conn)
    sl_wm = _strategies_lineage_watermark(conn)
    cache_key = (
        f"events:list:v2:arch={int(bool(include_archived))}:"
        f"wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}:sl={sl_wm[0]}:{sl_wm[1]}"
    )

    def _build() -> EnrichedEventsListResponse:
        base = _build_list_events(conn, include_archived=include_archived)
        by_kv, by_fb, _, latest_ver = _build_event_strategy_lineage_maps(conn)
        enriched_events = [
            EnrichedEventRecordModel(
                **rec.model_dump(),
                referenced_by_strategies=_resolve_strategies_for_event(
                    rec.key,
                    rec.version,
                    by_kv=by_kv,
                    by_key_fallback=by_fb,
                    latest_ev_ver=latest_ver,
                ),
            )
            for rec in base.events
        ]
        return EnrichedEventsListResponse(
            events_version=base.events_version,
            catalog=base.catalog,
            allowed_targets=base.allowed_targets,
            events=enriched_events,
        )

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


def _would_auto_unpublish_published_event(conn: sqlite3.Connection, changed_key: str) -> bool:
    """Return True when creating a new version of `changed_key` would unpublish a published row."""
    own_pub = conn.execute(
        "SELECT id FROM events WHERE key = ? AND status = 'published' LIMIT 1",
        (changed_key,),
    ).fetchone()
    if own_pub is not None:
        return True
    else:
        pass
    latest_specs, _, _ = _latest_specs_and_versions(conn)
    for row in store.list_published_events(conn):
        if str(row["key"]) == changed_key:
            return True
        else:
            pass
        report = json.loads(row["report"]) if row["report"] else None
        raw_pinned = report.get("referenced_event_versions") if isinstance(report, dict) else None
        if isinstance(raw_pinned, dict) and changed_key in raw_pinned:
            return True
        else:
            pass
        try:
            spec = ev.spec_from_dict(json.loads(row["definition"]))
        except ValueError:
            continue
        seen: set[str] = {spec.key}
        stack = [spec]
        while stack:
            cur = stack.pop()
            for cond in cur.conditions:
                if cond.kind != "event_ref":
                    continue
                else:
                    pass
                if cond.reading == changed_key:
                    return True
                else:
                    pass
                if cond.reading not in seen:
                    seen.add(cond.reading)
                    dep = latest_specs.get(cond.reading)
                    if dep is not None:
                        stack.append(dep)
                    else:
                        pass
                else:
                    pass
    return False


@router.post(
    "/api/events",
    operation_id="createEvent",
    dependencies=[Depends(require_write_token)],
)
def create_event_endpoint(
    body: EventCreateRequest,
    conn: Conn,
    now: Now,
    request: Request = None,  # type: ignore[assignment]
) -> EventRecordModel:
    series_keys, state_keys = catalog_keys()
    refs, _, _ = _latest_specs_and_versions(conn)
    known_keys = frozenset(refs.keys())
    try:
        spec = ev.spec_from_dict(body.model_dump())
        validated = ev.validate_spec(
            spec,
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            known_event_keys=known_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
        # Validate DAG acyclicity upfront before storing.
        ev.evaluate_event_series(
            validated,
            calendar=[],
            series={},
            eligible_series=series_keys,
            referenced_events=refs,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if conn.in_transaction:
        conn.commit()
    else:
        pass

    ts = _now_iso(now)
    try:
        conn.execute("BEGIN IMMEDIATE")
        if _would_auto_unpublish_published_event(conn, validated.key):
            if request is not None:
                require_human_privilege(
                    request,
                    action=f"events overwrite published key '{validated.key}'",
                )
            else:
                enforce_cli_human_privilege(
                    action=f"events overwrite published key '{validated.key}'",
                    actor="agent",
                    explicit_actor=False,
                )
        else:
            pass
        row = store.insert_event_version(
            conn,
            key=validated.key,
            definition_json=json.dumps(ev.spec_to_dict(validated), ensure_ascii=False),
            updated_at=ts,
        )
        _unpublish_dependents(conn, validated.key, ts)
        store.bump_generation(conn)
        conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    _invalidate_event_caches(conn)
    latest_specs, _, _ = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    return _row_to_model(
        row, conn=conn, latest_specs=latest_specs, fdr_table=fdr_table, chain_ok=chain_ok
    )


@router.get(
    "/api/events/trials",
    operation_id="listEventTrials",
    response_model=EventTrialsListResponse,
)
def list_event_trials_endpoint(
    conn: ReadConn,
    spec_hash: str | None = Query(default=None),
    hypothesis_family: str | None = Query(default=None),
    events_version: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    clean_sh = spec_hash.strip() if spec_hash and spec_hash.strip() else None
    clean_fam = (
        hypothesis_family.strip() if hypothesis_family and hypothesis_family.strip() else None
    )
    ver_filter = (
        events_version.strip()
        if events_version is not None and events_version.strip()
        else ev.EVENTS_VERSION
    )
    wm = _events_db_watermark(conn)
    cache_key = (
        f"events:trials:v2:sh={clean_sh or ''}:fam={clean_fam or ''}:ev={ver_filter}:"
        f"lim={limit}:wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"
    )

    def _build() -> EventTrialsListResponse:
        chain_valid, chain_errors = store.verify_event_trial_chain(conn)
        fdr_table, families = _safe_current_fdr(conn, chain_ok=chain_valid)
        rows = store.list_event_trials(
            conn,
            spec_hash=clean_sh,
            hypothesis_family=clean_fam,
            events_version=ver_filter,
            limit=limit,
        )
        parsed_trials: list[EventTrialModel] = []
        for r in rows:
            model = _try_trial_row_to_model(r)
            if model is not None:
                parsed_trials.append(model)
            else:
                pass
        return EventTrialsListResponse(
            events_version=ev.EVENTS_VERSION,
            oos_start=ev.FINAL_OOS_START,
            chain_valid=chain_valid,
            chain_errors=chain_errors,
            fdr_m_families=fdr_table.m_families,
            fdr_passing_families=fdr_table.passing_families,
            families=families,
            trials=parsed_trials,
        )

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.post(
    "/api/events/trials",
    operation_id="runEventTrial",
    dependencies=[Depends(require_write_token)],
)
def run_event_trial_endpoint(
    body: EventTrialCreateRequest, conn: Conn, now: Now, request: Request
) -> EventTrialResponse:
    fam = body.hypothesis_family.strip()
    if not fam:
        raise HTTPException(status_code=422, detail="hypothesis_family 不能为空")
    else:
        pass
    if body.spec is None and body.event_id is None:
        raise HTTPException(status_code=422, detail="必须提供 spec 或 event_id 之一")
    else:
        pass

    explicit_actor = body.actor if "actor" in body.model_fields_set else None
    eff_actor = resolve_request_actor(request, explicit_actor=explicit_actor)
    eff_actor_id = (
        body.actor_id.strip()
        if body.actor_id and body.actor_id.strip()
        else ((request.headers.get("X-TB-Actor-Id") or "").strip() or None)
    )
    if body.mode == "promote_check":
        eff_actor = require_human_privilege(
            request, action="events promote_check", explicit_actor=explicit_actor
        )
    else:
        pass

    series_keys, state_keys = catalog_keys()

    # Execute spec/ref snapshot, inputs load, Protocol v2 computation, ledger insert, and event
    # status/report update atomically inside one `BEGIN IMMEDIATE` transaction so concurrent calls
    # or child-event updates cannot mix stale `spec_hash`/`inputs` with newer `refs`/`status`.
    if conn.in_transaction:
        conn.commit()
    else:
        pass

    clock_overridden = get_now in request.app.dependency_overrides
    updated_event_row: sqlite3.Row | None = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)

        refs, latest_versions, _ = _latest_specs_and_versions(conn)
        known_keys = frozenset(refs.keys())

        event_row: sqlite3.Row | None = None
        if body.event_id is not None:
            event_row = store.get_event(conn, body.event_id)
            if event_row is None:
                raise HTTPException(status_code=404, detail=f"事件 #{body.event_id} 不存在")
            else:
                pass
        else:
            pass

        if body.spec is not None:
            raw_spec = ev.spec_from_dict(body.spec.model_dump())
            validated = ev.validate_spec(
                raw_spec,
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                known_event_keys=known_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
            if event_row is not None:
                stored_spec = ev.validate_spec(
                    ev.spec_from_dict(json.loads(event_row["definition"])),
                    available_series=series_keys,
                    eligible_series=series_keys,
                    available_states=state_keys,
                    known_event_keys=known_keys,
                    allowed_targets=EVENT_TARGET_SYMBOLS,
                )
                if ev.compute_spec_hash(validated, referenced_events=refs) != ev.compute_spec_hash(
                    stored_spec, referenced_events=refs
                ):
                    raise ValueError("传入 spec 与 event_id 对应已存事件规格哈希不一致")
                else:
                    pass
            else:
                pass
        else:
            assert event_row is not None
            validated = ev.validate_spec(
                ev.spec_from_dict(json.loads(event_row["definition"])),
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                known_event_keys=known_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
        spec_hash = ev.compute_spec_hash(validated, referenced_events=refs)
        needed = _collect_needed_readings(validated, refs)
        inputs = load_event_inputs(
            conn, needed_readings=needed, target_symbol=validated.target_symbol
        )

        chain_ok, chain_errs = store.verify_event_trial_chain(conn)
        if not chain_ok:
            raise HTTPException(
                status_code=409,
                detail=f"试验账本哈希链异常，拒绝写入：{'；'.join(chain_errs[:3])}",
            )
        else:
            pass

        existing_fam = store.get_spec_hash_family(conn, spec_hash)
        if existing_fam is not None and existing_fam != fam:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"spec_hash {spec_hash[:12]} 已绑定假设族「{existing_fam}」，"
                    f"按 Protocol v2 禁止变更为「{fam}」"
                ),
            )
        else:
            pass

        if body.mode == "promote_check":
            eff_actor = require_human_privilege(
                request, action="events promote_check", explicit_actor=explicit_actor
            )
            prior_peeks_check = store.get_family_oos_peek_count(conn, fam)
            if (
                body.expected_peeks_used is not None
                and body.expected_peeks_used != prior_peeks_check
            ):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"OOS 偷看次数并发校验失败：预期 {body.expected_peeks_used}，"
                        f"当前假设族「{fam}」账本已消耗 {prior_peeks_check} 次"
                    ),
                )
            else:
                pass
            bench_series = inputs.benchmark_for(validated.target_symbol)
            bench_dates_valid = [d for d, p in bench_series if math.isfinite(p) and p > 0.0]
            current_bench_as_of = (
                max(bench_dates_valid) if bench_dates_valid else now.date().isoformat()
            )
            current_fp = ev.compute_spec_dev_fingerprint(
                validated,
                benchmark_prices=bench_series,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                referenced_events=refs,
                oos_start=ev.FINAL_OOS_START,
            )
            hash_trials_v2 = store.list_trials_for_hash(
                conn, spec_hash, events_version=ev.EVENTS_VERSION
            )
            elig, block_reason, _, _ = _evaluate_promote_eligibility(
                conn,
                spec_hash=spec_hash,
                hypothesis_family=fam,
                hash_trials=hash_trials_v2,
                chain_ok=True,
                current_as_of=current_bench_as_of,
                current_fingerprint=current_fp,
            )
            if not elig:
                raise HTTPException(
                    status_code=409,
                    detail=block_reason or "当前规格不满足 Protocol v2 晋升检验前置门控",
                )
            else:
                pass
        else:
            pass

        prior_rows = store.list_fdr_registered_trials(conn, events_version=ev.EVENTS_VERSION)
        prior_fdr_trials = [
            ev_val.FdrTrialInput(
                spec_hash=str(r["spec_hash"]),
                hypothesis_family=str(r["hypothesis_family"]),
                p_value=float(r["p_value"]),
                is_first_for_hash=bool(r["is_first_for_hash"]),
            )
            for r in prior_rows
        ]
        prior_peeks = store.get_family_oos_peek_count(conn, fam)
        already_has_first = store.has_first_trial_for_hash(
            conn, spec_hash, events_version=ev.EVENTS_VERSION
        )

        v2_report = ev.validate_event_v2(
            validated,
            benchmark_prices=inputs.benchmark_for(validated.target_symbol),
            series=inputs.series,
            states=inputs.states,
            cadences=inputs.cadences,
            avail_rules=inputs.avail_rules,
            eligible_series=series_keys,
            state_members=inputs.state_members,
            referenced_events=refs,
            mode=body.mode,
            oos_start=ev.FINAL_OOS_START,
            hypothesis_family=fam,
            prior_fdr_trials=prior_fdr_trials,
            oos_peek_count=prior_peeks + 1,
        )
        v2_dict = ev.validation_v2_to_dict(v2_report)
        is_first_flag = 1 if (not already_has_first and v2_report.placebo is not None) else 0
        logged_oos_peeks = (
            prior_peeks + 1
            if (body.mode == "promote_check" and v2_report.oos is not None)
            else prior_peeks
        )

        fdr_threshold_val: float | None = None
        if v2_report.spec_fdr is not None:
            fdr_threshold_val = v2_report.spec_fdr.within_family_threshold
        elif v2_report.fdr is not None:
            fdr_threshold_val = v2_report.fdr.bh_threshold
        else:
            pass

        trial_fields: dict[str, Any] = {
            "created_at": ts,
            "events_version": ev.EVENTS_VERSION,
            "spec_hash": spec_hash,
            "spec_json": json.dumps(ev.spec_to_dict(validated), ensure_ascii=False),
            "hypothesis_family": fam,
            "mode": body.mode,
            "actor": eff_actor,
            "actor_id": eff_actor_id,
            "event_id": body.event_id,
            "data_fingerprint": v2_report.data_fingerprint,
            "dev_start": v2_report.dev_start,
            "dev_end": v2_report.dev_end,
            "oos_start": v2_report.oos_start,
            "oos_end": v2_report.oos_end,
            "primary_horizon": v2_report.primary_horizon,
            "direction": v2_report.direction_sign,
            "n_episodes_dev": v2_report.n_episodes_dev,
            "n_episodes_oos": v2_report.oos.n_episodes if v2_report.oos is not None else None,
            "stat_obs": v2_report.stat_obs,
            "p_value": v2_report.placebo.p_value if v2_report.placebo is not None else None,
            "n_perm": v2_report.placebo.n_perm if v2_report.placebo is not None else None,
            "perm_seed": v2_report.placebo.perm_seed if v2_report.placebo is not None else None,
            "is_first_for_hash": is_first_flag,
            "fdr_m": v2_report.fdr_m_families,
            "fdr_threshold": fdr_threshold_val,
            "fdr_pass": (1 if v2_report.fdr_pass else 0)
            if v2_report.fdr_pass is not None
            else None,
            "dev_pass": (1 if v2_report.dev_pass else 0)
            if v2_report.dev_pass is not None
            else None,
            "oos_pass": (1 if v2_report.oos_pass else 0)
            if v2_report.oos_pass is not None
            else None,
            "oos_peek_count": logged_oos_peeks,
            "verdict": v2_report.verdict,
            "report_json": json.dumps(v2_dict, ensure_ascii=False),
        }
        saved_trial = store.insert_event_trial(conn, fields=trial_fields)

        if event_row is not None:
            # Preserve already-published legacy v1.1 events read-only (keep their v1.1 report and
            # Overview visibility intact) unless this trial promotes them cleanly to v2.1.
            preserve_legacy_v11 = (
                _is_published_legacy_v11(event_row) and v2_report.verdict != "promotable"
            )
            if preserve_legacy_v11:
                updated_event_row = event_row
            else:
                desc_report = _build_dev_descriptive_report(
                    validated,
                    inputs=inputs,
                    series_keys=series_keys,
                    refs=refs,
                    latest_versions=latest_versions,
                    protocol_v2_override=v2_dict,
                )
                next_status = (
                    "backtested" if event_row["status"] == "draft" else str(event_row["status"])
                )
                conn.execute(
                    "UPDATE events SET status = ?, report = ?, updated_at = ? WHERE id = ?",
                    (
                        next_status,
                        json.dumps(desc_report, ensure_ascii=False),
                        ts,
                        int(event_row["id"]),
                    ),
                )
                updated_event_row = store.get_event(conn, int(event_row["id"]))
        else:
            pass

        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except ValueError as exc:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise HTTPException(status_code=409, detail=f"试验账本完整性约束拒收：{exc}") from exc
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    _invalidate_event_caches(conn)
    fdr_table, families = _safe_current_fdr(conn, chain_ok=True)
    fam_summary = next((f for f in families if f.hypothesis_family == fam), None)
    event_model = (
        _row_to_model(updated_event_row, conn=conn, latest_specs=refs, fdr_table=fdr_table)
        if updated_event_row is not None
        else None
    )
    return EventTrialResponse(
        trial=_trial_row_to_model(saved_trial),
        event=event_model,
        fdr_m_families=fdr_table.m_families,
        fdr_passing_families=fdr_table.passing_families,
        current_family_fdr=fam_summary,
    )


@router.get(
    "/api/events/radar",
    operation_id="getEventsRadar",
    response_model=EnrichedEventsRadarResponse,
)
def get_events_radar_endpoint(request: Request, conn: ReadConn) -> Response:
    """Three-layer Active Events Radar + Orthogonal Confluence + real episode paths (cached)."""
    return memo.cached_response(
        request, conn, "events-radar", lambda: _build_enriched_events_radar(conn)
    )


@router.get(
    "/api/events/{event_id}/timeline",
    operation_id="getEventTimeline",
    response_model=EnrichedEventTimelineResponse,
)
def get_event_timeline_endpoint(event_id: int, request: Request, conn: ReadConn) -> Response:
    """Target-symbol historical price series, condition subchart, clustered markers & real paths.

    Cached via `memo.cached_response` per database generation & event watermark with ETag/304.
    Enforces strict anti-OOS-oracle protection: unpublished / non-promotable events are
    truncated strictly to `< FINAL_OOS_START` so the timeline chart cannot leak sealed OOS data.
    """
    cache_key = _event_timeline_cache_key(conn, event_id)
    return memo.cached_response(
        request, conn, cache_key, lambda: _build_enriched_event_timeline(conn, event_id)
    )


@router.get(
    "/api/events/{event_id}/co-occurrence",
    operation_id="getEventCoOccurrence",
    response_model=EventCoOccurrenceResponse,
)
def get_event_co_occurrence_endpoint(event_id: int, request: Request, conn: ReadConn) -> Response:
    """Today's 4-pillar descriptive macro state alongside every point-in-time historical trigger.

    Cached via `memo.cached_response` with DB watermark protection; strictly redacts OOS forward
    returns for any unpromoted event.
    """
    wm = _events_db_watermark(conn)
    cache_key = f"event-co-occurrence:{event_id}:wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"
    return memo.cached_response(
        request, conn, cache_key, lambda: _build_event_co_occurrence(conn, event_id)
    )


@router.post(
    "/api/events/{event_id}/backtest",
    operation_id="backtestEvent",
    dependencies=[Depends(require_write_token)],
)
def backtest_event_endpoint(event_id: int, conn: Conn, now: Now) -> EventBacktestResponse:
    """Dev-only (`< FINAL_OOS_START`) descriptive backtest (no placebo, no OOS, no ledger write)."""
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass
    series_keys, state_keys = catalog_keys()
    refs, latest_versions, _ = _latest_specs_and_versions(conn)
    try:
        spec = ev.validate_spec(
            ev.spec_from_dict(json.loads(row["definition"])),
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
        needed = _collect_needed_readings(spec, refs)
        inputs = load_event_inputs(conn, needed_readings=needed, target_symbol=spec.target_symbol)
        report_dict = _build_dev_descriptive_report(
            spec,
            inputs=inputs,
            series_keys=series_keys,
            refs=refs,
            latest_versions=latest_versions,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if _is_published_legacy_v11(row):
        # Preserve already-published legacy v1.1 rows read-only; return fresh Dev report in-memory.
        chain_ok, _ = store.verify_event_trial_chain(conn)
        fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok, include_summaries=False)
        return EventBacktestResponse(
            event=_row_to_model(
                row, conn=conn, latest_specs=refs, fdr_table=fdr_table, chain_ok=chain_ok
            ),
            report=_normalize_v2_report_dict(report_dict),
        )
    else:
        pass

    updated = store.save_event_backtest(
        conn,
        event_id=event_id,
        report_json=json.dumps(report_dict, ensure_ascii=False),
        updated_at=_now_iso(now),
    )
    store.bump_generation(conn)
    conn.commit()
    _invalidate_event_caches(conn)
    assert updated is not None
    chain_ok, _ = store.verify_event_trial_chain(conn)
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    return EventBacktestResponse(
        event=_row_to_model(
            updated, conn=conn, latest_specs=refs, fdr_table=fdr_table, chain_ok=chain_ok
        ),
        report=_normalize_v2_report_dict(report_dict),
    )


@router.post(
    "/api/events/{event_id}/publish",
    operation_id="publishEvent",
    dependencies=[Depends(require_write_token)],
)
def publish_event_endpoint(
    event_id: int,
    conn: Conn,
    now: Now,
    request: Request,
    actor: Literal["human", "agent"] | None = Query(default=None),
) -> EventRecordModel:
    """Publish to Overview ONLY if a matching Protocol v2.1 `promotable` ledger row exists."""
    require_human_privilege(request, action="events publish", explicit_actor=actor)
    pre_row = store.get_event(conn, event_id)
    if pre_row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass

    series_keys, state_keys = catalog_keys()
    pre_specs, _, _ = _latest_specs_and_versions(conn)
    try:
        pre_spec = ev.validate_spec(
            ev.spec_from_dict(json.loads(pre_row["definition"])),
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Pre-load market/series inputs outside `BEGIN IMMEDIATE` if a descriptive report refresh
    # might be needed so SQLite write locks remain sub-millisecond.
    pre_report = json.loads(pre_row["report"]) if pre_row["report"] else None
    pre_v2 = pre_report.get("protocol_v2") if isinstance(pre_report, dict) else None
    pre_needs_refresh = (
        not isinstance(pre_report, dict)
        or pre_report.get("events_version") != ev.EVENTS_VERSION
        or not isinstance(pre_v2, dict)
        or pre_v2.get("verdict") != "promotable"
    )
    pre_needed = _collect_needed_readings(pre_spec, pre_specs) if pre_needs_refresh else None
    preloaded_inputs = (
        load_event_inputs(conn, needed_readings=pre_needed, target_symbol=pre_spec.target_symbol)
        if pre_needed is not None
        else None
    )

    if conn.in_transaction:
        conn.commit()
    else:
        pass

    ts = _now_iso(now)
    updated: sqlite3.Row | None = None
    latest_specs: dict[str, ev.EventSpec] = {}
    try:
        conn.execute("BEGIN IMMEDIATE")

        row = store.get_event(conn, event_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
        else:
            pass

        chain_ok, chain_errs = store.verify_event_trial_chain(conn)
        if not chain_ok:
            raise HTTPException(
                status_code=409,
                detail=f"试验账本哈希链异常，禁止挂出：{'；'.join(chain_errs[:3])}",
            )
        else:
            pass

        latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
        try:
            spec = ev.validate_spec(
                ev.spec_from_dict(json.loads(row["definition"])),
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
            cur_spec_hash = ev.compute_spec_hash(spec, referenced_events=latest_specs)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        report = json.loads(row["report"]) if row["report"] else None
        if isinstance(report, dict):
            refs_ok, _, ref_reasons = _check_pinned_refs(spec, report, latest_versions, by_kv)
            if not refs_ok:
                raise HTTPException(
                    status_code=409,
                    detail=f"引用事件版本已漂移，禁止挂出：{'；'.join(ref_reasons)}",
                )
            else:
                pass
        else:
            pass

        promotable_trial = store.find_promotable_trial(
            conn, spec_hash=cur_spec_hash, events_version=ev.EVENTS_VERSION
        )
        if promotable_trial is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"缺少与当前规格哈希（{cur_spec_hash[:12]}）匹配的 Protocol "
                    f"{ev.EVENTS_VERSION} 晋升通过（promotable）试验账本记录，禁止挂出"
                ),
            )
        else:
            pass

        # Enforce at most 1 published v2.1 spec per hypothesis_family atomically under write lock.
        target_family = str(promotable_trial["hypothesis_family"])
        for pub_row in store.list_published_events(conn):
            if int(pub_row["id"]) == event_id or str(pub_row["key"]) == str(row["key"]):
                continue
            else:
                pass
            try:
                other_spec = ev.spec_from_dict(json.loads(pub_row["definition"]))
                other_hash = ev.compute_spec_hash(other_spec, referenced_events=latest_specs)
            except ValueError:
                continue
            other_fam = store.get_spec_hash_family(conn, other_hash)
            if other_fam == target_family:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"假设族「{target_family}」已有已挂出事件 "
                        f"{pub_row['key']} v{pub_row['version']}，"
                        "按 Protocol v2 每族最多挂出 1 个规格"
                    ),
                )
            else:
                pass

        cur_v2 = report.get("protocol_v2") if isinstance(report, dict) else None
        needs_report_refresh = (
            not isinstance(report, dict)
            or report.get("events_version") != ev.EVENTS_VERSION
            or not isinstance(cur_v2, dict)
            or cur_v2.get("verdict") != "promotable"
        )
        if needs_report_refresh:
            cur_needed = _collect_needed_readings(spec, latest_specs)
            inputs = (
                preloaded_inputs
                if (
                    preloaded_inputs is not None
                    and pre_needed == cur_needed
                    and pre_spec.target_symbol == spec.target_symbol
                )
                else load_event_inputs(
                    conn, needed_readings=cur_needed, target_symbol=spec.target_symbol
                )
            )
            try:
                desc_report = _build_dev_descriptive_report(
                    spec,
                    inputs=inputs,
                    series_keys=series_keys,
                    refs=latest_specs,
                    latest_versions=latest_versions,
                    protocol_v2_override=json.loads(promotable_trial["report_json"]),
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            store.save_event_backtest(
                conn,
                event_id=event_id,
                report_json=json.dumps(desc_report, ensure_ascii=False),
                updated_at=ts,
            )
        else:
            pass

        updated = store.set_event_status(conn, event_id=event_id, status="published", updated_at=ts)
        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    _invalidate_event_caches(conn)
    assert updated is not None
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=True, include_summaries=False)
    return _row_to_model(
        updated, conn=conn, latest_specs=latest_specs, fdr_table=fdr_table, chain_ok=True
    )


@router.post(
    "/api/events/{event_id}/unpublish",
    operation_id="unpublishEvent",
    dependencies=[Depends(require_write_token)],
)
def unpublish_event_endpoint(
    event_id: int,
    conn: Conn,
    now: Now,
    request: Request = None,  # type: ignore[assignment]
) -> EventRecordModel:
    if request is not None:
        require_human_privilege(request, action="events unpublish")
    else:
        enforce_cli_human_privilege(action="events unpublish", actor="agent", explicit_actor=False)
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass
    updated = store.set_event_status(
        conn, event_id=event_id, status="unpublished", updated_at=_now_iso(now)
    )
    store.bump_generation(conn)
    conn.commit()
    _invalidate_event_caches(conn)
    assert updated is not None
    latest_specs, _, _ = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    return _row_to_model(
        updated, conn=conn, latest_specs=latest_specs, fdr_table=fdr_table, chain_ok=chain_ok
    )


@router.get(
    "/api/events/{event_id}", operation_id="getEvent", response_model=EnrichedEventRecordModel
)
def get_event_endpoint(
    event_id: int,
    conn: ReadConn,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """Fetch a single event version with live FDR, OOS snapshot, lineage & promote eligibility."""
    wm = _events_db_watermark(conn)
    sl_wm = _strategies_lineage_watermark(conn)
    cache_key = (
        f"events:item:v2:{event_id}:wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"
        f":sl={sl_wm[0]}:{sl_wm[1]}"
    )

    def _build() -> EnrichedEventRecordModel:
        return _enrich_event_record_with_lineage(conn, _build_get_event(conn, event_id))

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.post(
    "/api/events/{event_id}/archive",
    operation_id="archiveEvent",
    dependencies=[Depends(require_write_token)],
)
def archive_event_endpoint(event_id: int, conn: Conn, now: Now) -> EventRecordModel:
    """Soft-archive a non-published event without deleting rows or touching `event_trials`."""
    if conn.in_transaction:
        conn.commit()
    else:
        pass
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = store.get_event(conn, event_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
        else:
            pass
        try:
            updated = store.archive_event(conn, event_id=event_id, updated_at=_now_iso(now))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        assert updated is not None
        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    _invalidate_event_caches(conn)
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    return _row_to_model(
        updated,
        conn=conn,
        latest_specs=latest_specs,
        latest_versions=latest_versions,
        by_kv=by_kv,
        fdr_table=fdr_table,
        chain_ok=chain_ok,
    )
