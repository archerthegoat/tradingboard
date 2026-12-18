"""TradingBoard v8.0 event models & builders: Strategy lineage, condition series & episode paths."""

from __future__ import annotations

import json
import math
import sqlite3
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.data import store
from app.domain import events as ev
from app.domain import events_validation as ev_val
from app.domain.calendar import available_on
from app.screens import _events_models, memo
from app.screens._events_eval import (
    _dev_cutoff_date,
    _events_db_watermark,
    _extract_uncontaminated_oos_snapshot,
    _is_published_legacy_v11,
    _latest_specs_and_versions,
    _resolve_event_eval_context,
)
from app.screens._events_inputs import (
    EventInputs,
    _collect_needed_readings,
    catalog_keys,
    load_event_inputs,
)
from app.screens._events_models import (
    SERIES_META,
    EventEpisodeRecord,
    EventRecordModel,
    EventsListResponse,
    EventsRadarResponse,
    EventTimelinePoint,
    EventTimelineResponse,
    PublishedRadarEventItem,
)
from app.screens._events_views import (
    _build_events_radar,
    _build_radar_horizon_impacts,
    _FwdMetricsEntry,
)
from app.universe import EVENT_TARGET_SYMBOLS

EPISODE_FORWARD_PATH_STEPS: tuple[int, ...] = (0, 5, 10, 21, 42, 63, 84, 105, 126, 168, 210, 252)
MAX_TIMELINE_EPISODE_PATHS = 30
MAX_RADAR_EPISODE_PATHS = 25
MAX_CONDITION_SERIES = 4
_SERIES_LABELS: dict[str, str] = {key: label for key, label, _, _ in SERIES_META}
_OP_SYMBOLS: dict[str, str] = {"gt": ">", "ge": "≥", "lt": "<", "le": "≤"}


class EventLineageRefModel(BaseModel):
    """Compact Strategy reference linked to an Event."""

    id: int
    key: str
    name: str
    status: str


class EnrichedEventRecordModel(EventRecordModel):
    """Additive v8 EventRecordModel with downstream Strategy lineage."""

    referenced_by_strategies: list[EventLineageRefModel] = Field(default_factory=list)


class EnrichedEventsListResponse(EventsListResponse):
    """Additive v8 EventsListResponse carrying `referenced_by_strategies` on each event."""

    events: list[EnrichedEventRecordModel]


class EventConditionThresholdModel(BaseModel):
    """Horizontal threshold line rendered on the Event triggering condition subchart."""

    op: str
    value: float
    label: str


class EventConditionSeriesModel(BaseModel):
    """Point-in-time scalar indicator series aligned 1:1 with `price_series` dates."""

    condition_index: int
    kind: str
    reading: str
    label: str
    unit: str
    op: str
    threshold: float
    thresholds: list[EventConditionThresholdModel] = Field(default_factory=list)
    window: int | None = None
    change_mode: str | None = None
    dates: list[str] = Field(default_factory=list)
    values: list[float | None] = Field(default_factory=list)


class EpisodeForwardPathModel(BaseModel):
    """Real cumulative forward return trajectory (%) from an independent episode's onset close."""

    episode_index: int
    start_date: str
    end_date: str
    split: Literal["dev", "oos"]
    entry_close: float
    steps: list[int] = Field(default_factory=list)
    returns_pct: list[float | None] = Field(default_factory=list)


class EnrichedEventTimelineResponse(EventTimelineResponse):
    """Additive v8 EventTimelineResponse with condition subchart & real episode forward paths."""

    condition_series: list[EventConditionSeriesModel] = Field(default_factory=list)
    episode_forward_paths: list[EpisodeForwardPathModel] = Field(default_factory=list)


class EnrichedPublishedRadarEventItem(PublishedRadarEventItem):
    """Additive v8 PublishedRadarEventItem carrying real historical episode forward paths."""

    episode_forward_paths: list[EpisodeForwardPathModel] = Field(default_factory=list)


class EnrichedEventsRadarResponse(EventsRadarResponse):
    """Additive v8 EventsRadarResponse carrying real historical episode forward paths."""

    published_active: list[EnrichedPublishedRadarEventItem]
    published_all: list[EnrichedPublishedRadarEventItem]


_EVENTS_MODEL_NS = {**vars(_events_models), **globals()}
EnrichedEventRecordModel.model_rebuild(_types_namespace=_EVENTS_MODEL_NS)
EnrichedEventsListResponse.model_rebuild(_types_namespace=_EVENTS_MODEL_NS)
EnrichedEventTimelineResponse.model_rebuild(_types_namespace=_EVENTS_MODEL_NS)
EnrichedPublishedRadarEventItem.model_rebuild(_types_namespace=_EVENTS_MODEL_NS)
EnrichedEventsRadarResponse.model_rebuild(_types_namespace=_EVENTS_MODEL_NS)


def _parse_event_version_int(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    elif isinstance(raw, int):
        return raw if raw > 0 else None
    elif isinstance(raw, str):
        cleaned = raw.strip().lower()
        if cleaned.startswith("v"):
            cleaned = cleaned[1:]
        else:
            pass
        if cleaned.isdigit():
            val = int(cleaned)
            return val if val > 0 else None
        else:
            return None
    else:
        return None


def _extract_strategy_event_refs_from_def(raw_def: Any) -> list[tuple[str, int | None]]:
    """Recursively collect `(event_key, event_version_int)` refs from a strategy definition JSON."""
    out: list[tuple[str, int | None]] = []
    seen: set[tuple[str, int | None]] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, Mapping):
            if node.get("kind") == "event_ref":
                ek_raw = node.get("event_key")
                if isinstance(ek_raw, str) and ek_raw.strip():
                    pair = (
                        ek_raw.strip().lower(),
                        _parse_event_version_int(node.get("event_version")),
                    )
                    if pair not in seen:
                        seen.add(pair)
                        out.append(pair)
                    else:
                        pass
                else:
                    pass
                exit_ref = node.get("exit_event_ref")
                if isinstance(exit_ref, Mapping):
                    ex_ek = exit_ref.get("event_key")
                    if isinstance(ex_ek, str) and ex_ek.strip():
                        ex_pair = (
                            ex_ek.strip().lower(),
                            _parse_event_version_int(exit_ref.get("event_version")),
                        )
                        if ex_pair not in seen:
                            seen.add(ex_pair)
                            out.append(ex_pair)
                        else:
                            pass
                    else:
                        pass
                else:
                    pass
            else:
                pass
            for val in node.values():
                if isinstance(val, (Mapping, list)):
                    _walk(val)
                else:
                    pass
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, (Mapping, list)):
                    _walk(item)
                else:
                    pass
        else:
            pass

    _walk(raw_def)
    return out


def _strategies_lineage_watermark(conn: sqlite3.Connection) -> tuple[int, str]:
    try:
        row = conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(updated_at), '') FROM strategies"
        ).fetchone()
    except sqlite3.OperationalError:
        return (0, "")
    if row is None:
        return (0, "")
    else:
        return (int(row[0]), str(row[1]))


def _build_event_strategy_lineage_maps(
    conn: sqlite3.Connection,
) -> tuple[
    dict[tuple[str, int], list[EventLineageRefModel]],
    dict[str, list[EventLineageRefModel]],
    set[tuple[str, int]],
    dict[str, int],
]:
    """Build exact `(event_key, version)` & fallback `event_key` -> downstream Strategy ref maps."""
    existing_kv: set[tuple[str, int]] = set()
    latest_ev_ver: dict[str, int] = {}
    try:
        ev_rows = conn.execute(
            "SELECT key, version FROM events "
            "WHERE status != 'archived' ORDER BY key ASC, version DESC"
        ).fetchall()
    except sqlite3.OperationalError:
        ev_rows = []
    for er in ev_rows:
        ek = str(er["key"]).strip().lower()
        ev_v = int(er["version"])
        existing_kv.add((ek, ev_v))
        if ek not in latest_ev_ver or ev_v > latest_ev_ver[ek]:
            latest_ev_ver[ek] = ev_v
        else:
            pass

    try:
        strat_rows = conn.execute(
            "SELECT id, key, version, status, definition_json FROM strategies "
            "WHERE status != 'archived' "
            "ORDER BY key ASC, CASE status WHEN 'promoted' THEN 0 ELSE 1 END ASC, version DESC"
        ).fetchall()
    except sqlite3.OperationalError:
        strat_rows = []

    by_kv: dict[tuple[str, int], list[EventLineageRefModel]] = {}
    by_key_fallback: dict[str, list[EventLineageRefModel]] = {}
    seen_strat_keys: set[str] = set()
    for sr in strat_rows:
        s_key = str(sr["key"])
        if s_key in seen_strat_keys:
            continue
        else:
            pass
        seen_strat_keys.add(s_key)
        try:
            raw_def = json.loads(str(sr["definition_json"]))
        except (ValueError, TypeError):
            continue
        refs = _extract_strategy_event_refs_from_def(raw_def)
        if not refs:
            continue
        else:
            pass
        s_name = (
            str(raw_def.get("name") or "").strip() if isinstance(raw_def, Mapping) else ""
        ) or s_key
        s_model = EventLineageRefModel(
            id=int(sr["id"]),
            key=s_key,
            name=s_name,
            status=str(sr["status"]),
        )
        for ev_key, ev_ver in refs:
            if ev_ver is not None and (ev_key, ev_ver) in existing_kv:
                bucket = by_kv.setdefault((ev_key, ev_ver), [])
                if all(item.id != s_model.id for item in bucket):
                    bucket.append(s_model)
                else:
                    pass
            else:
                fb_bucket = by_key_fallback.setdefault(ev_key, [])
                if all(item.id != s_model.id for item in fb_bucket):
                    fb_bucket.append(s_model)
                else:
                    pass

    return by_kv, by_key_fallback, existing_kv, latest_ev_ver


def _resolve_strategies_for_event(
    event_key: str,
    event_version: int,
    *,
    by_kv: Mapping[tuple[str, int], list[EventLineageRefModel]],
    by_key_fallback: Mapping[str, list[EventLineageRefModel]],
    latest_ev_ver: Mapping[str, int],
) -> list[EventLineageRefModel]:
    ek = event_key.strip().lower()
    merged: list[EventLineageRefModel] = []
    seen_ids: set[int] = set()
    for item in by_kv.get((ek, event_version), ()):
        if item.id not in seen_ids:
            seen_ids.add(item.id)
            merged.append(item)
        else:
            pass
    if latest_ev_ver.get(ek) == event_version or not by_kv.get((ek, event_version)):
        if latest_ev_ver.get(ek, event_version) == event_version:
            for item in by_key_fallback.get(ek, ()):
                if item.id not in seen_ids:
                    seen_ids.add(item.id)
                    merged.append(item)
                else:
                    pass
        else:
            pass
    else:
        pass
    merged.sort(key=lambda item: (item.status != "promoted", item.key, item.id))
    return merged


def _enrich_event_record_with_lineage(
    conn: sqlite3.Connection,
    rec: EventRecordModel,
) -> EnrichedEventRecordModel:
    by_kv, by_fb, _, latest_ver = _build_event_strategy_lineage_maps(conn)
    refs = _resolve_strategies_for_event(
        rec.key,
        rec.version,
        by_kv=by_kv,
        by_key_fallback=by_fb,
        latest_ev_ver=latest_ver,
    )
    return EnrichedEventRecordModel(
        **rec.model_dump(),
        referenced_by_strategies=refs,
    )


def _build_episode_forward_paths(
    dates: Sequence[str],
    prices: Sequence[float],
    clusters: Sequence[Sequence[int]],
    *,
    max_episodes: int,
    steps: Sequence[int] = EPISODE_FORWARD_PATH_STEPS,
) -> list[EpisodeForwardPathModel]:
    """Compute real indexed cumulative forward return paths (%) for independent episodes."""
    if not clusters or not dates or not prices:
        return []
    else:
        pass
    total = len(clusters)
    start_offset = max(0, total - max(1, int(max_episodes)))
    step_list = [int(s) for s in steps]
    out: list[EpisodeForwardPathModel] = []
    n_prices = len(prices)

    for rel_i, cluster in enumerate(clusters[start_offset:]):
        ep_index = start_offset + rel_i + 1
        start_idx = int(cluster[0])
        end_idx = int(cluster[1])
        if start_idx < 0 or start_idx >= n_prices or end_idx < 0 or end_idx >= n_prices:
            continue
        else:
            pass
        entry_px = float(prices[start_idx])
        if not math.isfinite(entry_px) or entry_px <= 0.0:
            continue
        else:
            pass
        start_d = str(dates[start_idx])
        end_d = str(dates[end_idx])
        rets: list[float | None] = []
        for s in step_list:
            if s == 0:
                rets.append(0.0)
            elif start_idx + s < n_prices:
                fwd_px = float(prices[start_idx + s])
                if math.isfinite(fwd_px) and fwd_px > 0.0:
                    rets.append(round((fwd_px / entry_px - 1.0) * 100.0, 2))
                else:
                    rets.append(None)
            else:
                rets.append(None)
        out.append(
            EpisodeForwardPathModel(
                episode_index=ep_index,
                start_date=start_d,
                end_date=end_d,
                split="oos" if start_d >= ev.FINAL_OOS_START else "dev",
                entry_close=round(entry_px, 4),
                steps=step_list,
                returns_pct=rets,
            )
        )
    return out


def _collect_scalar_conditions(
    spec: ev.EventSpec,
    eval_refs: Mapping[str, ev.EventSpec],
) -> list[tuple[int, ev.EventCondition]]:
    """Collect direct scalar numeric conditions, falling back to transitive `event_ref` rules."""
    direct: list[tuple[int, ev.EventCondition]] = []
    for idx, cond in enumerate(spec.conditions):
        if cond.kind in ("value", "change", "drawdown_from_high", "percentile"):
            if cond.threshold is not None and math.isfinite(cond.threshold):
                direct.append((idx, cond))
            else:
                pass
        else:
            pass
    if direct:
        return direct[:MAX_CONDITION_SERIES]
    else:
        pass

    # Fallback: inspect referenced events if the wrapper event consists solely of `event_ref`.
    collected: list[tuple[int, ev.EventCondition]] = []
    seen_keys: set[str] = {spec.key}
    stack: list[ev.EventSpec] = [spec]
    while stack and len(collected) < MAX_CONDITION_SERIES:
        cur = stack.pop(0)
        for cond in cur.conditions:
            if cond.kind == "event_ref":
                dep_key = cond.reading
                if dep_key not in seen_keys and dep_key in eval_refs:
                    seen_keys.add(dep_key)
                    stack.append(eval_refs[dep_key])
                else:
                    pass
            elif (
                cur.key != spec.key
                and cond.kind in ("value", "change", "drawdown_from_high", "percentile")
                and cond.threshold is not None
                and math.isfinite(cond.threshold)
            ):
                collected.append((len(collected), cond))
                if len(collected) >= MAX_CONDITION_SERIES:
                    break
                else:
                    pass
            else:
                pass
    return collected


def _format_condition_meta(cond: ev.EventCondition) -> tuple[str, str, str]:
    assert cond.threshold is not None
    base_lbl = _SERIES_LABELS.get(cond.reading, cond.reading)
    op_sym = _OP_SYMBOLS.get(cond.op, cond.op)
    if cond.kind == "value":
        unit = ""
        label = f"{base_lbl} ({cond.reading})"
        thr_label = f"{op_sym} {cond.threshold:g}"
    elif cond.kind == "change":
        if cond.change_mode == "pct":
            unit = "%"
            label = f"{base_lbl} {cond.window}日涨跌幅 (%)"
            thr_label = f"{op_sym} {cond.threshold:g}%"
        else:
            unit = "Δ"
            label = f"{base_lbl} {cond.window}日变动"
            thr_label = f"{op_sym} {cond.threshold:g}"
    elif cond.kind == "drawdown_from_high":
        unit = "%"
        label = f"{base_lbl} {cond.window}日高点回撤 (%)"
        thr_label = f"{op_sym} {cond.threshold:g}%"
    else:
        unit = "P"
        label = f"{base_lbl} {cond.window}日分位 (%)"
        thr_label = f"{op_sym} P{cond.threshold:g}"
    return label, unit, thr_label


def _build_condition_series(
    spec: ev.EventSpec,
    *,
    inputs: EventInputs,
    eval_refs: Mapping[str, ev.EventSpec],
    timeline_dates: Sequence[str],
    eval_as_of: str | None,
) -> list[EventConditionSeriesModel]:
    """Extract strictly causal scalar indicator series aligned 1:1 to `timeline_dates`."""
    if not timeline_dates:
        return []
    else:
        pass
    scalar_conds = _collect_scalar_conditions(spec, eval_refs)
    if not scalar_conds:
        return []
    else:
        pass

    rule_map = inputs.avail_rules
    needed_keys = sorted(
        {cond.reading for _, cond in scalar_conds if cond.reading in inputs.series}
    )
    if not needed_keys:
        return []
    else:
        pass

    # Physically truncate raw indicator series at `eval_as_of` so OOS values never enter memory.
    trunc_series = {
        k: [
            (d, v)
            for d, v in inputs.series[k]
            if eval_as_of is None
            or (
                d <= eval_as_of
                if rule_map.get(k, "t0") == "t0"
                else available_on(d, rule_map[k]) <= eval_as_of
            )
        ]
        for k in needed_keys
    }
    indexed_map = ev._index_series(trunc_series, inputs.cadences, rule_map)
    date_list = [str(d) for d in timeline_dates]

    out: list[EventConditionSeriesModel] = []
    for cond_idx, cond in scalar_conds:
        indexed = indexed_map.get(cond.reading)
        if indexed is None or not indexed.dates or cond.threshold is None:
            continue
        else:
            pass
        pct_table = (
            ev._precompute_rolling_percentiles(indexed.values, cond.window)
            if (cond.kind == "percentile" and cond.window is not None)
            else None
        )
        dd_table = (
            ev._precompute_rolling_drawdowns(indexed.values, cond.window)
            if (cond.kind == "drawdown_from_high" and cond.window is not None)
            else None
        )
        max_lag = ev.MAX_LAG_DAYS[indexed.cadence]
        vals: list[float | None] = []
        any_valid = False
        for day in date_list:
            pos = bisect_right(indexed.avail_dates, day) - 1
            if pos < 0:
                vals.append(None)
                continue
            else:
                pass
            obs_date = indexed.dates[pos]
            if ev._lag_days(obs_date, day) > max_lag:
                vals.append(None)
                continue
            else:
                pass

            raw_val: float | None
            if cond.kind == "value":
                raw_val = indexed.values[pos]
            elif cond.kind == "percentile":
                raw_val = pct_table[pos] if pct_table is not None else None
            elif cond.kind == "drawdown_from_high":
                raw_val = dd_table[pos] if dd_table is not None else None
            elif cond.kind == "change":
                if cond.window is None or pos < cond.window:
                    raw_val = None
                else:
                    prev_v = indexed.values[pos - cond.window]
                    cur_v = indexed.values[pos]
                    if cond.change_mode == "pct":
                        raw_val = ((cur_v - prev_v) / prev_v * 100.0) if prev_v != 0.0 else None
                    else:
                        raw_val = cur_v - prev_v
            else:
                raw_val = None

            if raw_val is not None and math.isfinite(raw_val):
                vals.append(round(float(raw_val), 4))
                any_valid = True
            else:
                vals.append(None)

        if not any_valid:
            continue
        else:
            pass
        lbl, unit, thr_lbl = _format_condition_meta(cond)
        thr_val = round(float(cond.threshold), 4)
        out.append(
            EventConditionSeriesModel(
                condition_index=cond_idx,
                kind=cond.kind,
                reading=cond.reading,
                label=lbl,
                unit=unit,
                op=cond.op,
                threshold=thr_val,
                thresholds=[EventConditionThresholdModel(op=cond.op, value=thr_val, label=thr_lbl)],
                window=cond.window,
                change_mode=cond.change_mode if cond.kind == "change" else None,
                dates=date_list,
                values=vals,
            )
        )
    return out


def _event_timeline_cache_key(conn: sqlite3.Connection, event_id: int) -> str:
    wm = _events_db_watermark(conn)
    return f"event-timeline:{event_id}:wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"


def _build_enriched_event_timeline(
    conn: sqlite3.Connection, event_id: int
) -> EnrichedEventTimelineResponse:
    """Single-pass event timeline builder with condition subchart & real episode forward paths."""
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass

    series_keys, state_keys = catalog_keys()
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    raw_def = json.loads(row["definition"])
    report = json.loads(row["report"]) if row["report"] else None
    parsed_spec, eval_refs, refs_ok, spec_hash = _resolve_event_eval_context(
        raw_def,
        report if isinstance(report, Mapping) else None,
        latest_specs=latest_specs,
        latest_versions=latest_versions,
        by_kv=by_kv,
    )
    if parsed_spec is None or spec_hash is None:
        raise HTTPException(status_code=422, detail=f"事件 #{event_id} 定义或哈希解析失败")
    else:
        pass
    try:
        spec = ev.validate_spec(
            parsed_spec,
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    chain_ok, _ = store.verify_event_trial_chain(conn)
    hash_trials = store.list_trials_for_hash(conn, spec_hash, events_version=ev.EVENTS_VERSION)
    promotable = chain_ok and (
        store.find_promotable_trial(conn, spec_hash=spec_hash, events_version=ev.EVENTS_VERSION)
        is not None
    )
    legacy_v11 = _is_published_legacy_v11(row)
    allow_oos = refs_ok and (promotable or legacy_v11)
    oos_truncated = not allow_oos
    oos_snapshot = (
        _extract_uncontaminated_oos_snapshot(hash_trials) if (chain_ok and refs_ok) else None
    )

    try:
        needed = _collect_needed_readings(spec, eval_refs)
        inputs = load_event_inputs(
            conn,
            needed_readings=needed,
            target_symbol=spec.target_symbol,
            include_regime_channels=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    raw_bench = inputs.benchmark_for(spec.target_symbol)
    dedup_bench: dict[str, float] = {}
    for d, p in raw_bench:
        if p > 0.0 and math.isfinite(p):
            dedup_bench[d] = float(p)
        else:
            pass
    clean_bench = sorted(dedup_bench.items())

    eval_as_of: str | None
    if oos_truncated:
        dev_cutoff = _dev_cutoff_date()
        clean_bench = [(d, p) for d, p in clean_bench if d <= dev_cutoff]
        eval_as_of = dev_cutoff
    else:
        eval_as_of = clean_bench[-1][0] if clean_bench else None

    dates = [d for d, _ in clean_bench]
    prices = [p for _, p in clean_bench]

    if dates:
        try:
            statuses, _ = ev.evaluate_event_series(
                spec,
                calendar=dates,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=eval_refs,
                as_of=eval_as_of,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        statuses = []

    status_by_date = dict(statuses)
    day_statuses = [status_by_date.get(d, "insufficient_data") for d in dates]

    evaluated_days = sum(1 for st in day_statuses if st != "insufficient_data")
    triggered_indices = [i for i, st in enumerate(day_statuses) if st == "triggered"]

    gap = spec.gate.primary_horizon
    clusters: list[list[int]] = []
    last_trig: int | None = None
    for idx in triggered_indices:
        if last_trig is None or idx - last_trig >= gap:
            clusters.append([idx, idx, 1])
        else:
            clusters[-1][1] = idx
            clusters[-1][2] += 1
        last_trig = idx

    onset_indices = {c[0] for c in clusters}
    fwd_full: dict[tuple[str, int], _FwdMetricsEntry] = {}
    for h in ev.DEFAULT_HORIZONS:
        fwd_full[(spec.target_symbol, h)] = (
            ev_val.compute_forward_metrics(prices, h, "return"),
            ev_val.compute_forward_metrics(prices, h, "drawdown"),
            ev_val.compute_forward_runup(prices, h),
        )
    ret_5, dd_5, ru_5 = fwd_full[(spec.target_symbol, 5)]
    ret_21, dd_21, ru_21 = fwd_full[(spec.target_symbol, 21)]
    ret_63, dd_63, ru_63 = fwd_full[(spec.target_symbol, 63)]
    ret_126, dd_126, ru_126 = fwd_full[(spec.target_symbol, 126)]
    ret_252, dd_252, ru_252 = fwd_full[(spec.target_symbol, 252)]

    episodes: list[EventEpisodeRecord] = []
    for ep_i, (start_idx, end_idx, active_days) in enumerate(clusters, start=1):
        start_d = dates[start_idx]
        r5, d5, u5 = ret_5[start_idx], dd_5[start_idx], ru_5[start_idx]
        r21, d21, u21 = ret_21[start_idx], dd_21[start_idx], ru_21[start_idx]
        r63, d63, u63 = ret_63[start_idx], dd_63[start_idx], ru_63[start_idx]
        r126, d126, u126 = ret_126[start_idx], dd_126[start_idx], ru_126[start_idx]
        r252, d252, u252 = ret_252[start_idx], dd_252[start_idx], ru_252[start_idx]
        episodes.append(
            EventEpisodeRecord(
                episode_index=ep_i,
                start_date=start_d,
                end_date=dates[end_idx],
                active_days=active_days,
                span_days=end_idx - start_idx + 1,
                entry_close=round(prices[start_idx], 4),
                return_5d_pct=round(r5, 2) if r5 is not None else None,
                drawdown_5d_pct=round(d5, 2) if d5 is not None else None,
                runup_5d_pct=round(u5, 2) if u5 is not None else None,
                return_21d_pct=round(r21, 2) if r21 is not None else None,
                drawdown_21d_pct=round(d21, 2) if d21 is not None else None,
                runup_21d_pct=round(u21, 2) if u21 is not None else None,
                return_63d_pct=round(r63, 2) if r63 is not None else None,
                drawdown_63d_pct=round(d63, 2) if d63 is not None else None,
                runup_63d_pct=round(u63, 2) if u63 is not None else None,
                return_126d_pct=round(r126, 2) if r126 is not None else None,
                drawdown_126d_pct=round(d126, 2) if d126 is not None else None,
                runup_126d_pct=round(u126, 2) if u126 is not None else None,
                return_252d_pct=round(r252, 2) if r252 is not None else None,
                drawdown_252d_pct=round(d252, 2) if d252 is not None else None,
                runup_252d_pct=round(u252, 2) if u252 is not None else None,
                split="oos" if start_d >= ev.FINAL_OOS_START else "dev",
            )
        )

    oos_split_idx = next(
        (i for i, d in enumerate(dates) if d >= ev.FINAL_OOS_START),
        len(dates),
    )
    dev_clusters = [c for c in clusters if c[0] < oos_split_idx]
    dev_cache = fwd_full if oos_split_idx == len(dates) else None
    episode_horizons_dev = _build_radar_horizon_impacts(
        prices[:oos_split_idx],
        day_statuses[:oos_split_idx],
        dev_clusters,
        direction=spec.gate.direction,
        horizons=ev.DEFAULT_HORIZONS,
        fwd_cache=dev_cache,
        cache_symbol=spec.target_symbol,
    )
    if allow_oos and oos_split_idx < len(dates):
        oos_clusters = [
            [c[0] - oos_split_idx, c[1] - oos_split_idx, c[2]]
            for c in clusters
            if c[0] >= oos_split_idx
        ]
        episode_horizons_oos = _build_radar_horizon_impacts(
            prices[oos_split_idx:],
            day_statuses[oos_split_idx:],
            oos_clusters,
            direction=spec.gate.direction,
            horizons=ev.DEFAULT_HORIZONS,
        )
    else:
        episode_horizons_oos = []

    first_eval = next(
        (i for i, st in enumerate(day_statuses) if st != "insufficient_data"),
        None,
    )
    chart_start = first_eval if first_eval is not None else max(0, len(dates) - 252)
    price_series = [
        EventTimelinePoint(
            date=dates[i],
            close=round(prices[i], 4),
            triggered=day_statuses[i] == "triggered",
            episode_start=i in onset_indices,
        )
        for i in range(chart_start, len(dates))
    ]
    timeline_dates = [pt.date for pt in price_series]
    condition_series = _build_condition_series(
        spec,
        inputs=inputs,
        eval_refs=eval_refs,
        timeline_dates=timeline_dates,
        eval_as_of=eval_as_of,
    )
    episode_forward_paths = _build_episode_forward_paths(
        dates,
        prices,
        clusters,
        max_episodes=MAX_TIMELINE_EPISODE_PATHS,
    )

    return EnrichedEventTimelineResponse(
        event_id=int(row["id"]),
        key=str(row["key"]),
        version=int(row["version"]),
        name=spec.name,
        category=spec.category or ev.infer_event_category(spec.conditions),
        target_symbol=spec.target_symbol,
        primary_horizon=spec.gate.primary_horizon,
        direction=spec.gate.direction,
        metric=spec.gate.metric,
        as_of=dates[-1] if dates else None,
        oos_start=ev.FINAL_OOS_START,
        oos_truncated=oos_truncated,
        evaluated_days=evaluated_days,
        triggered_days=len(triggered_indices),
        price_series=price_series,
        episodes=episodes,
        episode_horizons_dev=episode_horizons_dev,
        episode_horizons_oos=episode_horizons_oos,
        oos_snapshot=oos_snapshot,
        condition_series=condition_series,
        episode_forward_paths=episode_forward_paths,
    )


def read_enriched_event_timeline(
    conn: sqlite3.Connection, event_id: int
) -> EnrichedEventTimelineResponse:
    """Memo-cached enriched event timeline shared by `/api/events/{id}/timeline` & radar."""
    return memo.remember(
        conn,
        _event_timeline_cache_key(conn, event_id),
        lambda: _build_enriched_event_timeline(conn, event_id),
    )


def _build_enriched_events_radar(conn: sqlite3.Connection) -> EnrichedEventsRadarResponse:
    """Enrich `/api/events/radar` published events with compact real `episode_forward_paths`."""
    base = _build_events_radar(conn)
    paths_by_id: dict[int, list[EpisodeForwardPathModel]] = {}
    for item in base.published_all:
        try:
            tl = read_enriched_event_timeline(conn, item.event_id)
            paths_by_id[item.event_id] = list(tl.episode_forward_paths[-MAX_RADAR_EPISODE_PATHS:])
        except HTTPException:
            paths_by_id[item.event_id] = []

    pub_all_enriched = [
        EnrichedPublishedRadarEventItem(
            **item.model_dump(),
            episode_forward_paths=paths_by_id.get(item.event_id, []),
        )
        for item in base.published_all
    ]
    pub_active_ids = {item.event_id for item in base.published_active}
    pub_active_enriched = [item for item in pub_all_enriched if item.event_id in pub_active_ids]
    return EnrichedEventsRadarResponse(
        events_version=base.events_version,
        as_of=base.as_of,
        recent_window_days=base.recent_window_days,
        oos_start=base.oos_start,
        chain_valid=base.chain_valid,
        published_active=pub_active_enriched,
        published_all=pub_all_enriched,
        waiting_oos_pool=base.waiting_oos_pool,
        watch_pool=base.watch_pool,
        confluence=base.confluence,
    )
