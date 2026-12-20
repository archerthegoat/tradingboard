"""Read-view payload builders for events radar, timeline, and macro co-occurrence."""

from __future__ import annotations

import json
import math
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import HTTPException

from app.data import store
from app.domain import events as ev
from app.domain import events_validation as ev_val
from app.domain import market as market_domain
from app.domain import plumbing as plumbing_domain
from app.domain import sector_fundamentals as sec_fund
from app.screens import memo
from app.screens._events_eval import (
    _check_pinned_refs,
    _dev_cutoff_date,
    _events_db_watermark,
    _EventTrialBatchIndex,
    _extract_uncontaminated_oos_snapshot,
    _gate_is_valid,
    _is_published_legacy_v11,
    _latest_specs_and_versions,
    _resolve_event_eval_context,
    _safe_current_fdr,
)
from app.screens._events_inputs import (
    EventInputs,
    _collect_needed_readings,
    catalog_keys,
    load_event_inputs,
)
from app.screens._events_models import (
    ConfluenceHorizonStatsModel,
    ConfluenceLivePolarityModel,
    ConfluencePillarHitModel,
    ConfluencePolarityHistoryModel,
    ConfluenceReportModel,
    CoOccurrenceMetricsModel,
    CoOccurrenceTodayModel,
    CoOccurrenceTriggerModel,
    EventCoOccurrenceResponse,
    EventEpisodeRecord,
    EventOosSnapshotModel,
    EventsRadarResponse,
    EventTimelinePoint,
    EventTimelineResponse,
    PublishedRadarEventItem,
    RadarHistoricalAnalog,
    RadarHorizonImpact,
    WatchPoolRadarItem,
)
from app.universe import (
    EVENT_TARGET_SYMBOLS,
)

_FwdMetricsEntry = tuple[list[float | None], list[float | None], list[float | None]]

_MACRO_INDEX_CACHE_MAX = 8
_MACRO_INDEX_CACHE_LOCK = threading.Lock()
_MACRO_INDEX_CACHE: OrderedDict[
    tuple[str, memo.Stamp], tuple[market_domain.PointInTimeMacroIndex, str | None]
] = OrderedDict()
_MACRO_INDEX_BUILD_LOCKS_GUARD = threading.Lock()
_MACRO_INDEX_BUILD_LOCKS: dict[tuple[str, memo.Stamp], tuple[threading.RLock, int]] = {}


@dataclass(frozen=True)
class _CachedEventEvalSeries:
    dates: tuple[str, ...]
    prices: tuple[float, ...]
    day_statuses: tuple[ev.DayStatus, ...]
    clusters: tuple[tuple[int, int, int], ...]
    eval_as_of: str | None
    inputs: EventInputs


_EVENT_EVAL_CACHE_MAX = 64
_EVENT_EVAL_CACHE_LOCK = threading.Lock()
_EventEvalCacheKey = tuple[str, memo.Stamp, int, tuple[int, str, str, str, int], bool]
_EVENT_EVAL_CACHE: OrderedDict[_EventEvalCacheKey, _CachedEventEvalSeries] = OrderedDict()
_EVENT_EVAL_LOCKS_GUARD = threading.Lock()
_EVENT_EVAL_LOCKS: dict[_EventEvalCacheKey, tuple[threading.RLock, int]] = {}


def clear_event_view_caches() -> None:
    """Clear bounded in-process event evaluation & macro co-occurrence caches."""
    with _MACRO_INDEX_CACHE_LOCK:
        _MACRO_INDEX_CACHE.clear()
    with _EVENT_EVAL_CACHE_LOCK:
        _EVENT_EVAL_CACHE.clear()


def _acquire_key_lock(
    guard: threading.Lock,
    table: dict[Any, tuple[threading.RLock, int]],
    key: Any,
) -> threading.RLock:
    with guard:
        entry = table.get(key)
        if entry is None:
            lock = threading.RLock()
            table[key] = (lock, 1)
        else:
            lock, cnt = entry
            table[key] = (lock, cnt + 1)
    lock.acquire()
    return lock


def _release_key_lock(
    guard: threading.Lock,
    table: dict[Any, tuple[threading.RLock, int]],
    key: Any,
    lock: threading.RLock,
) -> None:
    lock.release()
    with guard:
        entry = table.get(key)
        if entry is not None:
            _, cnt = entry
            if cnt <= 1:
                table.pop(key, None)
            else:
                table[key] = (lock, cnt - 1)
        else:
            pass


def _load_or_eval_event_series(
    conn: sqlite3.Connection,
    *,
    event_id: int,
    spec: ev.EventSpec,
    eval_refs: Mapping[str, ev.EventSpec],
    series_keys: frozenset[str],
    oos_truncated: bool,
) -> _CachedEventEvalSeries:
    """Single-flight generation-keyed event series evaluation shared by timeline & co-occurrence."""
    db_path = memo._db_file(conn)
    cache_key: _EventEvalCacheKey | None = None
    if db_path:
        db_stamp = memo._stamp(conn, db_path)
        wm = _events_db_watermark(conn)
        cache_key = (db_path, db_stamp, event_id, wm, oos_truncated)
        with _EVENT_EVAL_CACHE_LOCK:
            hit = _EVENT_EVAL_CACHE.get(cache_key)
            if hit is not None:
                _EVENT_EVAL_CACHE.move_to_end(cache_key)
                return hit
            else:
                pass
    else:
        pass

    flight_lock = (
        _acquire_key_lock(_EVENT_EVAL_LOCKS_GUARD, _EVENT_EVAL_LOCKS, cache_key)
        if cache_key is not None
        else None
    )
    try:
        if cache_key is not None:
            with _EVENT_EVAL_CACHE_LOCK:
                hit2 = _EVENT_EVAL_CACHE.get(cache_key)
                if hit2 is not None:
                    _EVENT_EVAL_CACHE.move_to_end(cache_key)
                    return hit2
                else:
                    pass
        else:
            pass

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
        day_statuses: list[ev.DayStatus] = [
            status_by_date.get(d, "insufficient_data") for d in dates
        ]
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

        built = _CachedEventEvalSeries(
            dates=tuple(dates),
            prices=tuple(prices),
            day_statuses=tuple(day_statuses),
            clusters=tuple((c[0], c[1], c[2]) for c in clusters),
            eval_as_of=eval_as_of,
            inputs=inputs,
        )
        if cache_key is not None:
            with _EVENT_EVAL_CACHE_LOCK:
                _EVENT_EVAL_CACHE[cache_key] = built
                _EVENT_EVAL_CACHE.move_to_end(cache_key)
                while len(_EVENT_EVAL_CACHE) > _EVENT_EVAL_CACHE_MAX:
                    _EVENT_EVAL_CACHE.popitem(last=False)
        else:
            pass
        return built
    finally:
        if cache_key is not None and flight_lock is not None:
            _release_key_lock(_EVENT_EVAL_LOCKS_GUARD, _EVENT_EVAL_LOCKS, cache_key, flight_lock)
        else:
            pass


def _extract_v2_headline_stat_obs(
    report: Mapping[str, Any] | None,
    hash_trials: Sequence[sqlite3.Row],
) -> float | None:
    """Extract canonical Protocol v2 Dev headline `stat_obs` (pp) if recorded."""
    if hash_trials:
        latest_t = hash_trials[-1]
        raw_stat = latest_t["stat_obs"]
        if isinstance(raw_stat, (int, float)) and not isinstance(raw_stat, bool):
            fval = float(raw_stat)
            if math.isfinite(fval):
                return round(fval, 2)
            else:
                pass
        else:
            pass
    else:
        pass
    if isinstance(report, Mapping):
        nested_v2 = report.get("protocol_v2")
        v2_obj = nested_v2 if isinstance(nested_v2, Mapping) else report
        raw_s = v2_obj.get("stat_obs")
        if isinstance(raw_s, (int, float)) and not isinstance(raw_s, bool):
            fval = float(raw_s)
            if math.isfinite(fval):
                return round(fval, 2)
            else:
                pass
        else:
            pass
    else:
        pass
    return None


def _format_headline_stat_basis(spec: ev.EventSpec) -> str:
    metric_zh = "最大回撤" if spec.gate.metric == "drawdown" else "收益"
    dir_zh = "偏强" if spec.gate.direction == "better" else "偏弱/避险"
    return (
        f"{spec.gate.primary_horizon}日{metric_zh} · 宏观状态对照均值超额"
        f"（方向：{spec.gate.direction} / {dir_zh}）"
    )


def _build_radar_horizon_impacts(
    prices: Sequence[float],
    day_statuses: Sequence[ev.DayStatus],
    clusters: Sequence[Sequence[int]],
    *,
    direction: ev.GateDirection,
    metric: ev.GateMetric = "return",
    horizons: Sequence[int] = ev.DEFAULT_HORIZONS,
    fwd_cache: dict[tuple[str, int], _FwdMetricsEntry] | None = None,
    cache_symbol: str = "",
    primary_horizon: int | None = None,
    primary_stat_obs_pp: float | None = None,
) -> list[RadarHorizonImpact]:
    """Compute non-overlapping episode-level 5/21/63/126/252D impact stats for a published event."""
    dir_sign = 1 if direction == "better" else -1
    onset_indices = [c[0] for c in clusters]
    impacts: list[RadarHorizonImpact] = []
    for h in horizons:
        cache_key = (cache_symbol, h)
        if fwd_cache is not None and cache_key in fwd_cache:
            fwd_ret, fwd_dd, fwd_ru = fwd_cache[cache_key]
        else:
            fwd_ret = ev_val.compute_forward_metrics(prices, h, "return")
            fwd_dd = ev_val.compute_forward_metrics(prices, h, "drawdown")
            fwd_ru = ev_val.compute_forward_runup(prices, h)
            if fwd_cache is not None:
                fwd_cache[cache_key] = (fwd_ret, fwd_dd, fwd_ru)
            else:
                pass

        uncond_rets = [
            float(fwd_ret[i])
            for i in range(len(prices))
            if day_statuses[i] != "insufficient_data" and fwd_ret[i] is not None
        ]
        uncond_dds = [
            float(fwd_dd[i])
            for i in range(len(prices))
            if day_statuses[i] != "insufficient_data" and fwd_dd[i] is not None
        ]
        uncond_med = round(ev._median(uncond_rets), 2) if uncond_rets else None
        uncond_mean = round(math.fsum(uncond_rets) / len(uncond_rets), 2) if uncond_rets else None
        uncond_med_dd = round(ev._median(uncond_dds), 2) if uncond_dds else None
        uncond_mean_dd = round(math.fsum(uncond_dds) / len(uncond_dds), 2) if uncond_dds else None

        ep_rows: list[tuple[float, float, float]] = []
        for idx in onset_indices:
            r_val = fwd_ret[idx]
            d_val = fwd_dd[idx]
            u_val = fwd_ru[idx]
            if r_val is not None and d_val is not None and u_val is not None:
                ep_rows.append((float(r_val), float(d_val), float(u_val)))
            else:
                pass
        bucket = ev._summarize_bucket(ep_rows, dir_sign=dir_sign)
        ep_mean_dd = (
            round(math.fsum(d for _, d, _ in ep_rows) / len(ep_rows), 2) if ep_rows else None
        )
        excess_med = (
            round(bucket.median_return_pct - uncond_med, 2)
            if bucket.median_return_pct is not None and uncond_med is not None
            else None
        )
        excess_mean = (
            round(bucket.mean_return_pct - uncond_mean, 2)
            if bucket.mean_return_pct is not None and uncond_mean is not None
            else None
        )
        excess_med_dd = (
            round(bucket.median_drawdown_pct - uncond_med_dd, 2)
            if bucket.median_drawdown_pct is not None and uncond_med_dd is not None
            else None
        )
        excess_mean_dd = (
            round(ep_mean_dd - uncond_mean_dd, 2)
            if ep_mean_dd is not None and uncond_mean_dd is not None
            else None
        )

        if primary_horizon is not None and h == primary_horizon and primary_stat_obs_pp is not None:
            prim_excess: float | None = round(float(primary_stat_obs_pp), 2)
            basis = f"protocol_v2_regime_adj_mean_{metric}"
        elif metric == "drawdown":
            prim_excess = (
                round(dir_sign * excess_mean_dd, 2) if excess_mean_dd is not None else None
            )
            basis = "unconditional_mean_drawdown"
        else:
            prim_excess = round(dir_sign * excess_mean, 2) if excess_mean is not None else None
            basis = "unconditional_mean_return"

        impacts.append(
            RadarHorizonImpact(
                horizon_days=h,
                n_episodes=bucket.sample_count,
                metric=metric,
                win_rate_pct=bucket.win_rate_pct,
                median_return_pct=bucket.median_return_pct,
                mean_return_pct=bucket.mean_return_pct,
                unconditional_median_return_pct=uncond_med,
                unconditional_mean_return_pct=uncond_mean,
                excess_median_return_pp=excess_med,
                excess_mean_return_pp=excess_mean,
                median_drawdown_pct=bucket.median_drawdown_pct,
                max_drawdown_pct=bucket.max_drawdown_pct,
                unconditional_median_drawdown_pct=uncond_med_dd,
                unconditional_mean_drawdown_pct=uncond_mean_dd,
                excess_median_drawdown_pp=excess_med_dd,
                excess_mean_drawdown_pp=excess_mean_dd,
                primary_excess_pp=prim_excess,
                stat_basis=basis,
                median_runup_pct=bucket.median_runup_pct,
                max_runup_pct=bucket.max_runup_pct,
                payoff_ratio=bucket.payoff_ratio,
                profit_factor=bucket.profit_factor,
            )
        )
    return impacts


def _confluence_report_to_model(rep: ev.ConfluenceReport) -> ConfluenceReportModel:
    def _live(live: ev.ConfluenceLivePolarity) -> ConfluenceLivePolarityModel:
        return ConfluenceLivePolarityModel(
            direction=live.direction,
            active_event_count=live.active_event_count,
            orthogonal_pillar_count=live.orthogonal_pillar_count,
            resonance_active=live.resonance_active,
            hits=[
                ConfluencePillarHitModel(
                    event_id=h.event_id,
                    key=h.key,
                    name=h.name,
                    category=h.category,
                    hypothesis_family=h.hypothesis_family,
                    direction=h.direction,
                    reading_roots=list(h.reading_roots),
                    trigger_date=h.trigger_date,
                    is_orthogonal_pillar=h.is_orthogonal_pillar,
                )
                for h in live.hits
            ],
        )

    def _hist(hist: ev.ConfluencePolarityHistory) -> ConfluencePolarityHistoryModel:
        def _rows(items: Sequence[ev.ConfluenceHorizonStats]) -> list[ConfluenceHorizonStatsModel]:
            return [
                ConfluenceHorizonStatsModel(
                    horizon_days=item.horizon_days,
                    single_episodes=item.single_episodes,
                    single_median_return_pct=item.single_median_return_pct,
                    single_win_rate_pct=item.single_win_rate_pct,
                    single_max_drawdown_pct=item.single_max_drawdown_pct,
                    single_max_runup_pct=item.single_max_runup_pct,
                    single_descriptive_only=item.single_descriptive_only,
                    multi_episodes=item.multi_episodes,
                    multi_median_return_pct=item.multi_median_return_pct,
                    multi_win_rate_pct=item.multi_win_rate_pct,
                    multi_max_drawdown_pct=item.multi_max_drawdown_pct,
                    multi_max_runup_pct=item.multi_max_runup_pct,
                    multi_descriptive_only=item.multi_descriptive_only,
                    spread_median_return_pp=item.spread_median_return_pp,
                )
                for item in items
            ]

        return ConfluencePolarityHistoryModel(
            direction=hist.direction,
            dev=_rows(hist.dev),
            oos=_rows(hist.oos),
        )

    return ConfluenceReportModel(
        as_of=rep.as_of,
        window_days=rep.window_days,
        benchmark_symbol=rep.benchmark_symbol,
        oos_start=rep.oos_start,
        conflicting=rep.conflicting,
        live_risk_warning=_live(rep.live_risk_warning),
        live_opportunity=_live(rep.live_opportunity),
        history_risk_warning=_hist(rep.history_risk_warning),
        history_opportunity=_hist(rep.history_opportunity),
    )


def _build_events_radar(conn: sqlite3.Connection) -> EventsRadarResponse:
    """Build Dual-Layer Active Events Radar + Cross-Event Orthogonal Pillar Confluence.

    - Layer 1 (`published_active` / `published_all`): strictly verified published events.
    - Layer 2 (`watch_pool`): non-published latest drafts/candidates with near-30d trigger
      awareness ONLY — zero 2023+ OOS outcome leakage by construction.
    - Layer 3 (`confluence`): causal `[t-4, t]` orthogonal pillar confluence over verified
      published events, split into Dev (`< FINAL_OOS_START`) and OOS (`>= FINAL_OOS_START`).
    """
    recent_window = 30
    series_keys, state_keys = catalog_keys()
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    trial_index = _EventTrialBatchIndex.load(conn)
    fdr_table, _ = _safe_current_fdr(
        conn, chain_ok=chain_ok, include_summaries=False, trial_index=trial_index
    )
    all_rows = store.list_events(conn)

    verified_published: list[
        tuple[
            sqlite3.Row,
            ev.EventSpec,
            dict[str, Any],
            dict[str, ev.EventSpec],
            str | None,
            str | None,
        ]
    ] = []
    published_keys: set[str] = set()
    published_needed: set[str] = set()
    needed: set[str] = set()
    extra_targets: set[str] = set()

    for row in store.list_published_events(conn):
        report = json.loads(row["report"]) if row["report"] else None
        try:
            spec = ev.validate_spec(
                ev.spec_from_dict(json.loads(row["definition"])),
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
        except ValueError:
            continue
        refs_ok, pinned_specs, _ = _check_pinned_refs(
            spec, report if isinstance(report, dict) else {}, latest_versions, by_kv
        )
        if not refs_ok:
            continue
        else:
            pass
        is_legacy_v11 = (
            isinstance(report, dict)
            and report.get("events_version") == "v1.1"
            and _gate_is_valid(report)
        )
        v2_ok = False
        fam_name: str | None = None
        proto_ver: str | None = "v1.1" if is_legacy_v11 else None
        if chain_ok:
            try:
                cur_hash = ev.compute_spec_hash(
                    spec, referenced_events=pinned_specs if pinned_specs else latest_specs
                )
                prom_row = trial_index.promotable_by_hash.get(cur_hash)
                if prom_row is not None:
                    v2_ok = True
                    fam_name = str(prom_row["hypothesis_family"])
                    proto_ver = ev.EVENTS_VERSION
                else:
                    pass
            except ValueError:
                v2_ok = False
        else:
            pass
        if not v2_ok and not is_legacy_v11:
            continue
        else:
            pass
        eval_refs = pinned_specs if pinned_specs else latest_specs
        verified_published.append(
            (row, spec, report if isinstance(report, dict) else {}, eval_refs, fam_name, proto_ver)
        )
        published_keys.add(spec.key)
        pub_readings = _collect_needed_readings(spec, eval_refs)
        published_needed.update(pub_readings)
        needed.update(pub_readings)
        if spec.target_symbol != ev.DEFAULT_TARGET_SYMBOL:
            extra_targets.add(spec.target_symbol)
        else:
            pass

    # Collect latest non-published event per key for read-only watch pool (trigger awareness ONLY).
    watch_candidates: list[
        tuple[
            sqlite3.Row,
            ev.EventSpec,
            dict[str, ev.EventSpec],
            str | None,
            str | None,
            int | None,
            bool,
            bool | None,
            float | None,
            int,
            EventOosSnapshotModel | None,
            str | None,
            str | None,
            bool,
            bool,
        ]
    ] = []
    seen_watch_keys: set[str] = set()
    for row in all_rows:
        key = str(row["key"])
        if key in published_keys or key in seen_watch_keys:
            continue
        else:
            pass
        seen_watch_keys.add(key)
        raw_def = json.loads(row["definition"])
        raw_rep = json.loads(row["report"]) if row["report"] else None
        parsed_spec, eval_refs, refs_ok, cur_hash = _resolve_event_eval_context(
            raw_def,
            raw_rep if isinstance(raw_rep, Mapping) else None,
            latest_specs=latest_specs,
            latest_versions=latest_versions,
            by_kv=by_kv,
        )
        if parsed_spec is None or cur_hash is None:
            continue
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
        except ValueError:
            continue
        fam_name = trial_index.family_by_hash.get(cur_hash)
        hash_trials = trial_index.current_trials_by_hash.get(cur_hash, [])
        latest_trial = hash_trials[-1] if hash_trials else None
        latest_verdict = str(latest_trial["verdict"]) if latest_trial is not None else None
        if fam_name is None and latest_trial is not None:
            fam_name = str(latest_trial["hypothesis_family"])
        else:
            pass
        legacy_ver: str | None = None
        if latest_trial is None:
            leg_row = trial_index.latest_legacy_by_hash.get(cur_hash)
            if leg_row is not None:
                legacy_ver = str(leg_row["events_version"])
            else:
                pass
        else:
            pass
        explores_for_hash = [r for r in hash_trials if str(r["mode"]) == "explore"]
        dev_passed = bool(explores_for_hash and str(explores_for_hash[-1]["verdict"]) == "pass_dev")
        spec_fdr = fdr_table.specs.get(cur_hash) if (chain_ok and refs_ok) else None
        live_fdr_passed = spec_fdr.passed if spec_fdr is not None else None
        live_fdr_q: float | None = None
        if spec_fdr is not None:
            fam_fdr = fdr_table.families.get(spec_fdr.hypothesis_family)
            live_fdr_q = fam_fdr.q_value if fam_fdr is not None else spec_fdr.within_family_q
        else:
            pass
        fam_peeks = trial_index.combined_family_peeks(fam_name) if fam_name else 0
        fam_promoted_hash = (
            trial_index.family_promoted_hash.get(fam_name) if (fam_name and chain_ok) else None
        )
        fam_blocked_by_other_promotable = (
            fam_promoted_hash is not None and fam_promoted_hash != cur_hash
        )
        oos_snap = (
            _extract_uncontaminated_oos_snapshot(hash_trials) if (chain_ok and refs_ok) else None
        )
        recheck_after = (
            oos_snap.recheck_after
            if (
                oos_snap is not None
                and oos_snap.verdict == "insufficient_oos"
                and fam_peeks < ev_val.MAX_OOS_PEEKS_UNCONTAMINATED
                and not fam_blocked_by_other_promotable
            )
            else None
        )
        prom_row = trial_index.promotable_by_hash.get(cur_hash) if (chain_ok and refs_ok) else None
        prom_id = int(prom_row["id"]) if prom_row is not None else None

        # Avoid loading 500-SPX `financial_facts` (`SECTOR_*` fundamentals) on cold radar for
        # unpromoted/watch-only drafts unless already referenced by an active published event.
        w_readings = _collect_needed_readings(spec, eval_refs)
        unpub_sec_fund = [
            rk
            for rk in w_readings
            if sec_fund.parse_sector_fundamental_key(rk) is not None and rk not in published_needed
        ]
        defer_watch_eval = len(unpub_sec_fund) > 0
        if not defer_watch_eval:
            needed.update(w_readings)
        else:
            pass

        watch_candidates.append(
            (
                row,
                spec,
                eval_refs,
                fam_name,
                latest_verdict,
                prom_id,
                dev_passed,
                live_fdr_passed,
                live_fdr_q,
                fam_peeks,
                oos_snap,
                recheck_after,
                legacy_ver,
                fam_blocked_by_other_promotable,
                defer_watch_eval,
            )
        )

    inputs = load_event_inputs(
        conn,
        needed_readings=frozenset(needed),
        extra_targets=sorted(extra_targets),
        include_regime_channels=False,
    )

    spx_clean_map: dict[str, float] = {}
    for d, p in inputs.benchmark_spx:
        if math.isfinite(p) and p > 0.0:
            spx_clean_map[d] = float(p)
        else:
            pass
    spx_clean = sorted(spx_clean_map.items())
    spx_dates = [d for d, _ in spx_clean]
    as_of = spx_dates[-1] if spx_dates else None

    published_all: list[PublishedRadarEventItem] = []
    confluence_inputs: list[ev.ConfluenceEventInput] = []
    fwd_metrics_cache: dict[
        tuple[str, int], tuple[list[float | None], list[float | None], list[float | None]]
    ] = {}

    for row, spec, _, eval_refs, fam_name, proto_ver in verified_published:
        raw_bench = inputs.benchmark_for(spec.target_symbol)
        dedup_b: dict[str, float] = {}
        for d, p in raw_bench:
            if math.isfinite(p) and p > 0.0:
                dedup_b[d] = float(p)
            else:
                pass
        clean_b = sorted(dedup_b.items())
        b_dates = [d for d, _ in clean_b]
        b_prices = [p for _, p in clean_b]
        b_as_of = b_dates[-1] if b_dates else as_of

        try:
            statuses, _ = ev.evaluate_event_series(
                spec,
                calendar=b_dates,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=eval_refs,
                as_of=b_as_of,
            )
            live = ev.evaluate_live_prompt(
                spec,
                as_of=b_as_of,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=eval_refs,
                target_series=(
                    raw_bench if spec.target_symbol != ev.DEFAULT_TARGET_SYMBOL else None
                ),
            )
        except ValueError as exc:
            statuses = []
            live = ev.LiveEventEvaluation(
                event_key=spec.key,
                name=spec.name,
                status="data_incomplete",
                triggered=False,
                prompt=f"数据未齐（{exc}）",
                as_of=b_as_of,
                data_as_of=None,
                lagging_readings=(),
            )

        status_by_date = dict(statuses)
        day_statuses = [status_by_date.get(d, "insufficient_data") for d in b_dates]
        trig_indices = [i for i, st in enumerate(day_statuses) if st == "triggered"]

        gap = spec.gate.primary_horizon
        clusters: list[list[int]] = []
        last_t: int | None = None
        for idx in trig_indices:
            if last_t is None or idx - last_t >= gap:
                clusters.append([idx, idx, 1])
            else:
                clusters[-1][1] = idx
                clusters[-1][2] += 1
            last_t = idx

        if clusters and b_dates:
            latest_start, latest_end, latest_active = clusters[-1]
            cur_ep_start: str | None = b_dates[latest_start]
            last_trig_date: str | None = b_dates[latest_end]
            days_since_end = (len(b_dates) - 1) - latest_end
            days_since_start: int | None = (len(b_dates) - 1) - latest_start
            recently_active = live.triggered or days_since_end < recent_window
            active_days = latest_active
        else:
            cur_ep_start = None
            last_trig_date = None
            days_since_start = None
            recently_active = live.triggered
            active_days = 0

        impacts = _build_radar_horizon_impacts(
            b_prices,
            day_statuses,
            clusters,
            direction=spec.gate.direction,
            fwd_cache=fwd_metrics_cache,
            cache_symbol=spec.target_symbol,
        )

        ret_5, _, _ = fwd_metrics_cache[(spec.target_symbol, 5)]
        ret_21, _, _ = fwd_metrics_cache[(spec.target_symbol, 21)]
        ret_63, dd_63, ru_63 = fwd_metrics_cache[(spec.target_symbol, 63)]
        ret_126, _, _ = fwd_metrics_cache[(spec.target_symbol, 126)]
        ret_252, _, _ = fwd_metrics_cache[(spec.target_symbol, 252)]

        analogs: list[RadarHistoricalAnalog] = []
        for s_idx, e_idx, a_days in reversed(clusters[-5:]):
            sd = b_dates[s_idx]
            analogs.append(
                RadarHistoricalAnalog(
                    start_date=sd,
                    end_date=b_dates[e_idx],
                    active_days=a_days,
                    split="oos" if sd >= ev.FINAL_OOS_START else "dev",
                    return_5d_pct=round(ret_5[s_idx], 2) if ret_5[s_idx] is not None else None,
                    return_21d_pct=round(ret_21[s_idx], 2) if ret_21[s_idx] is not None else None,
                    return_63d_pct=round(ret_63[s_idx], 2) if ret_63[s_idx] is not None else None,
                    return_126d_pct=(
                        round(ret_126[s_idx], 2) if ret_126[s_idx] is not None else None
                    ),
                    return_252d_pct=(
                        round(ret_252[s_idx], 2) if ret_252[s_idx] is not None else None
                    ),
                    drawdown_63d_pct=round(dd_63[s_idx], 2) if dd_63[s_idx] is not None else None,
                    runup_63d_pct=round(ru_63[s_idx], 2) if ru_63[s_idx] is not None else None,
                )
            )

        cat = spec.category or ev.infer_event_category(spec.conditions)
        published_all.append(
            PublishedRadarEventItem(
                event_id=int(row["id"]),
                key=spec.key,
                version=int(row["version"]),
                name=spec.name,
                category=cat,
                hypothesis_family=fam_name,
                target_symbol=spec.target_symbol,
                direction=spec.gate.direction,
                primary_horizon=spec.gate.primary_horizon,
                protocol_version=proto_ver,
                status=live.status,
                triggered_today=live.triggered,
                recently_active=recently_active,
                current_episode_start=cur_ep_start,
                last_triggered_date=last_trig_date,
                active_trading_days=active_days,
                days_since_activation=days_since_start,
                prompt=live.prompt,
                data_as_of=live.data_as_of,
                lagging_readings=list(live.lagging_readings),
                historical_impact=impacts,
                recent_analogs=analogs,
            )
        )

        # Common-benchmark SPX status stream for cross-event orthogonal confluence.
        if spec.target_symbol == ev.DEFAULT_TARGET_SYMBOL:
            spx_status_map = status_by_date
        else:
            try:
                spx_st, _ = ev.evaluate_event_series(
                    spec,
                    calendar=spx_dates,
                    series=inputs.series,
                    states=inputs.states,
                    cadences=inputs.cadences,
                    avail_rules=inputs.avail_rules,
                    eligible_series=series_keys,
                    state_members=inputs.state_members,
                    referenced_events=eval_refs,
                    as_of=as_of,
                )
                spx_status_map = dict(spx_st)
            except ValueError:
                spx_status_map = {}

        confluence_inputs.append(
            ev.ConfluenceEventInput(
                event_id=int(row["id"]),
                key=spec.key,
                name=spec.name,
                category=cat,
                hypothesis_family=fam_name or spec.key,
                direction=spec.gate.direction,
                reading_roots=ev.spec_reading_roots(spec, referenced_events=eval_refs),
                statuses=spx_status_map,
            )
        )

    published_all.sort(
        key=lambda item: (
            not item.triggered_today,
            not item.recently_active,
            item.days_since_activation if item.days_since_activation is not None else 999_999,
            item.key,
        )
    )
    published_active = [item for item in published_all if item.recently_active]

    # Watch pool: ONLY evaluate trailing `recent_window` sessions for trigger awareness.
    # Never computes or returns any 5D/21D or 2023+ live forward outcomes (zero OOS leakage).
    watch_calendar = spx_dates[-recent_window:] if spx_dates else []
    watch_pool: list[WatchPoolRadarItem] = []
    fam_blocked_event_ids: set[int] = set()
    for (
        row,
        spec,
        eval_refs,
        fam_name,
        latest_verdict,
        prom_id,
        dev_passed,
        live_fdr_passed,
        live_fdr_q,
        fam_peeks,
        oos_snap,
        recheck_after,
        legacy_ver,
        fam_blocked,
        defer_watch_eval,
    ) in watch_candidates:
        if fam_blocked:
            fam_blocked_event_ids.add(int(row["id"]))
        else:
            pass
        if watch_calendar and not defer_watch_eval:
            try:
                w_st, _ = ev.evaluate_event_series(
                    spec,
                    calendar=watch_calendar,
                    series=inputs.series,
                    states=inputs.states,
                    cadences=inputs.cadences,
                    avail_rules=inputs.avail_rules,
                    eligible_series=series_keys,
                    state_members=inputs.state_members,
                    referenced_events=eval_refs,
                    as_of=watch_calendar[-1],
                )
            except ValueError:
                w_st = []
        else:
            w_st = []
        trig_dates = [d for d, st in w_st if st == "triggered"]
        trig_today = bool(w_st and w_st[-1][1] == "triggered")
        trig_30d = len(trig_dates) > 0
        recent_d = trig_dates[-1] if trig_dates else None
        cat = spec.category or ev.infer_event_category(spec.conditions)
        watch_pool.append(
            WatchPoolRadarItem(
                event_id=int(row["id"]),
                key=spec.key,
                version=int(row["version"]),
                name=spec.name,
                category=cat,
                hypothesis_family=fam_name,
                target_symbol=spec.target_symbol,
                direction=spec.gate.direction,
                primary_horizon=spec.gate.primary_horizon,
                status=row["status"],
                latest_verdict=latest_verdict,
                promotable_trial_id=prom_id,
                dev_passed=dev_passed,
                live_fdr_passed=live_fdr_passed,
                live_fdr_q=live_fdr_q,
                oos_peek_count=fam_peeks,
                oos_snapshot=oos_snap,
                promote_recheck_after=recheck_after,
                legacy_version=legacy_ver,
                triggered_today=trig_today,
                triggered_last_30d=trig_30d,
                recent_trigger_date=recent_d,
            )
        )
    watch_pool.sort(
        key=lambda item: (
            not item.triggered_today,
            not item.triggered_last_30d,
            item.latest_verdict not in ("promotable", "pass_dev", "insufficient_oos"),
            item.key,
        )
    )
    # Dev+FDR passed · waiting for OOS episodes (strictly live FDR, zero stale frozen FDR).
    waiting_oos_pool = [
        item
        for item in watch_pool
        if item.dev_passed
        and item.live_fdr_passed is True
        and item.promotable_trial_id is None
        and item.event_id not in fam_blocked_event_ids
        and item.oos_snapshot is not None
        and item.oos_snapshot.verdict == "insufficient_oos"
        and item.oos_peek_count < ev_val.MAX_OOS_PEEKS_UNCONTAMINATED
    ]

    confluence_rep = ev.compute_orthogonal_confluence(
        confluence_inputs,
        benchmark_prices=spx_clean,
        benchmark_symbol=ev.DEFAULT_TARGET_SYMBOL,
        oos_start=ev.FINAL_OOS_START,
    )

    return EventsRadarResponse(
        events_version=ev.EVENTS_VERSION,
        as_of=as_of,
        recent_window_days=recent_window,
        oos_start=ev.FINAL_OOS_START,
        chain_valid=chain_ok,
        published_active=published_active,
        published_all=published_all,
        waiting_oos_pool=waiting_oos_pool,
        watch_pool=watch_pool,
        confluence=_confluence_report_to_model(confluence_rep),
    )


def _build_event_timeline(conn: sqlite3.Connection, event_id: int) -> EventTimelineResponse:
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
    ret_5 = ev_val.compute_forward_metrics(prices, 5, "return")
    dd_5 = ev_val.compute_forward_metrics(prices, 5, "drawdown")
    ru_5 = ev_val.compute_forward_runup(prices, 5)
    ret_21 = ev_val.compute_forward_metrics(prices, 21, "return")
    dd_21 = ev_val.compute_forward_metrics(prices, 21, "drawdown")
    ru_21 = ev_val.compute_forward_runup(prices, 21)
    ret_63 = ev_val.compute_forward_metrics(prices, 63, "return")
    dd_63 = ev_val.compute_forward_metrics(prices, 63, "drawdown")
    ru_63 = ev_val.compute_forward_runup(prices, 63)
    ret_126 = ev_val.compute_forward_metrics(prices, 126, "return")
    dd_126 = ev_val.compute_forward_metrics(prices, 126, "drawdown")
    ru_126 = ev_val.compute_forward_runup(prices, 126)
    ret_252 = ev_val.compute_forward_metrics(prices, 252, "return")
    dd_252 = ev_val.compute_forward_metrics(prices, 252, "drawdown")
    ru_252 = ev_val.compute_forward_runup(prices, 252)

    episodes: list[EventEpisodeRecord] = []
    for ep_i, (start_idx, end_idx, active_days) in enumerate(clusters, start=1):
        start_d = dates[start_idx]
        r5 = ret_5[start_idx]
        d5 = dd_5[start_idx]
        u5 = ru_5[start_idx]
        r21 = ret_21[start_idx]
        d21 = dd_21[start_idx]
        u21 = ru_21[start_idx]
        r63 = ret_63[start_idx]
        d63 = dd_63[start_idx]
        u63 = ru_63[start_idx]
        r126 = ret_126[start_idx]
        d126 = dd_126[start_idx]
        u126 = ru_126[start_idx]
        r252 = ret_252[start_idx]
        d252 = dd_252[start_idx]
        u252 = ru_252[start_idx]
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

    # Episode-level 5-horizon stats strictly partitioned at FINAL_OOS_START so Dev stats are
    # mathematically invariant to OOS prices even for already-promoted events.
    oos_split_idx = next(
        (i for i, d in enumerate(dates) if d >= ev.FINAL_OOS_START),
        len(dates),
    )
    headline_stat_obs_pp = _extract_v2_headline_stat_obs(
        report if isinstance(report, Mapping) else None, hash_trials
    )
    headline_stat_basis = _format_headline_stat_basis(spec)
    dev_clusters = [c for c in clusters if c[0] < oos_split_idx]
    episode_horizons_dev = _build_radar_horizon_impacts(
        prices[:oos_split_idx],
        day_statuses[:oos_split_idx],
        dev_clusters,
        direction=spec.gate.direction,
        metric=spec.gate.metric,
        horizons=ev.DEFAULT_HORIZONS,
        primary_horizon=spec.gate.primary_horizon,
        primary_stat_obs_pp=headline_stat_obs_pp,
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
            metric=spec.gate.metric,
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

    return EventTimelineResponse(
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
        headline_stat_obs_pp=headline_stat_obs_pp,
        headline_stat_basis=headline_stat_basis,
    )


def _co_occurrence_metrics_model(m: market_domain.CoOccurrenceMetrics) -> CoOccurrenceMetricsModel:
    return CoOccurrenceMetricsModel(
        vix=m.vix,
        hy_oas=m.hy_oas,
        real10y=m.real10y,
        move=m.move,
        spx_dd_63d=m.spx_dd_63d,
    )


def _load_macro_index_for_co_occurrence(
    conn: sqlite3.Connection,
) -> tuple[market_domain.PointInTimeMacroIndex, str | None]:
    db_path = memo._db_file(conn)
    cache_key: tuple[str, memo.Stamp] | None = None
    if db_path:
        cache_key = (db_path, memo._stamp(conn, db_path))
        with _MACRO_INDEX_CACHE_LOCK:
            hit = _MACRO_INDEX_CACHE.get(cache_key)
            if hit is not None:
                _MACRO_INDEX_CACHE.move_to_end(cache_key)
                return hit
            else:
                pass
    else:
        pass

    flight_lock = (
        _acquire_key_lock(_MACRO_INDEX_BUILD_LOCKS_GUARD, _MACRO_INDEX_BUILD_LOCKS, cache_key)
        if cache_key is not None
        else None
    )
    try:
        if cache_key is not None:
            with _MACRO_INDEX_CACHE_LOCK:
                hit2 = _MACRO_INDEX_CACHE.get(cache_key)
                if hit2 is not None:
                    _MACRO_INDEX_CACHE.move_to_end(cache_key)
                    return hit2
                else:
                    pass
        else:
            pass

        bar_syms = [
            "SPX",
            "SPY",
            "QQQ",
            "RSP",
            "VIX",
            "HYG",
            "IEF",
            "US10Y",
            "MOVE",
            "USDJPY",
        ]
        closes_map = store.batch_closes(conn, bar_syms)
        spx = closes_map.get("SPX", [])
        vix3m_cboe = store.get_series(conn, "CBOE_VIX3M")
        vix3m_fred = store.get_series(conn, "VIX3M")
        if vix3m_cboe and (not vix3m_fred or vix3m_cboe[-1][0] >= vix3m_fred[-1][0]):
            vix3m = vix3m_cboe
        else:
            vix3m = vix3m_fred

        skew_cboe = store.get_series(conn, "CBOE_SKEW")
        skew_fb = store.get_series(conn, "SKEW")
        if skew_cboe and (not skew_fb or skew_cboe[-1][0] >= skew_fb[-1][0]):
            skew = skew_cboe
        else:
            skew = skew_fb

        sofr_rows = plumbing_domain.compute_sofr_iorb_spread(
            store.get_series(conn, "SOFR"),
            store.get_series(conn, "IOER"),
            store.get_series(conn, "IORB"),
            as_of=None,
        )
        sofr_5d = plumbing_domain.compute_rolling_median([(d, v) for d, v, _ in sofr_rows])

        idx = market_domain.PointInTimeMacroIndex(
            spx=spx,
            spy=closes_map.get("SPY", []),
            qqq=closes_map.get("QQQ", []),
            rsp=closes_map.get("RSP", []),
            vix=closes_map.get("VIX", []),
            vix3m=vix3m,
            skew=skew,
            hy_oas=store.get_series(conn, "HY_OAS"),
            baa10y=store.get_series(conn, "BAA10Y"),
            hyg_ief=market_domain.ratio(closes_map.get("HYG", []), closes_map.get("IEF", [])),
            us10y=closes_map.get("US10Y", []),
            real10y=store.get_series(conn, "REAL10Y"),
            move=closes_map.get("MOVE", []),
            usdjpy=closes_map.get("USDJPY", []),
            sofr_iorb_5d_series=sofr_5d,
        )
        spx_as_of = spx[-1][0] if spx else None
        built = (idx, spx_as_of)
        if cache_key is not None:
            with _MACRO_INDEX_CACHE_LOCK:
                _MACRO_INDEX_CACHE[cache_key] = built
                _MACRO_INDEX_CACHE.move_to_end(cache_key)
                while len(_MACRO_INDEX_CACHE) > _MACRO_INDEX_CACHE_MAX:
                    _MACRO_INDEX_CACHE.popitem(last=False)
        else:
            pass
        return built
    finally:
        if cache_key is not None and flight_lock is not None:
            _release_key_lock(
                _MACRO_INDEX_BUILD_LOCKS_GUARD,
                _MACRO_INDEX_BUILD_LOCKS,
                cache_key,
                flight_lock,
            )
        else:
            pass


def _build_event_co_occurrence(
    conn: sqlite3.Connection, event_id: int
) -> EventCoOccurrenceResponse:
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
    promotable = chain_ok and (
        store.find_promotable_trial(conn, spec_hash=spec_hash, events_version=ev.EVENTS_VERSION)
        is not None
    )
    legacy_v11 = _is_published_legacy_v11(row)
    allow_oos = refs_ok and (promotable or legacy_v11)
    oos_redacted = not allow_oos

    eval_cached = _load_or_eval_event_series(
        conn,
        event_id=event_id,
        spec=spec,
        eval_refs=eval_refs,
        series_keys=series_keys,
        oos_truncated=oos_redacted,
    )
    dates = list(eval_cached.dates)
    prices = list(eval_cached.prices)
    onset_indices = [c[0] for c in eval_cached.clusters]

    macro_index, spx_as_of = _load_macro_index_for_co_occurrence(conn)
    today_date = spx_as_of or (dates[-1] if dates else None)
    today_state = macro_index.evaluate(today_date)

    oos_split_idx = next(
        (i for i, d in enumerate(dates) if d >= ev.FINAL_OOS_START),
        len(dates),
    )
    # Physical truncation < FINAL_OOS_START guarantees zero OOS price leakage when unpromoted.
    fwd_prices = prices if allow_oos else prices[:oos_split_idx]
    ret_63 = ev_val.compute_forward_metrics(fwd_prices, 63, "return")
    ret_126 = ev_val.compute_forward_metrics(fwd_prices, 126, "return")
    ret_252 = ev_val.compute_forward_metrics(fwd_prices, 252, "return")
    ret_primary = ev_val.compute_forward_metrics(fwd_prices, spec.gate.primary_horizon, "return")
    dir_sign = 1 if spec.gate.direction == "better" else -1

    triggers: list[CoOccurrenceTriggerModel] = []
    for start_idx in onset_indices:
        trig_date = dates[start_idx]
        split: Literal["dev", "oos"] = "oos" if trig_date >= ev.FINAL_OOS_START else "dev"
        hist_state = macro_index.evaluate(trig_date)
        sim = market_domain.compute_co_occurrence_similarity(today_state, hist_state)

        if split == "oos" and oos_redacted:
            r63_val: float | None = None
            r126_val: float | None = None
            r252_val: float | None = None
            outcome: Literal["win", "loss", "pending"] = "pending"
        else:
            r63_raw = ret_63[start_idx] if start_idx < len(ret_63) else None
            r126_raw = ret_126[start_idx] if start_idx < len(ret_126) else None
            r252_raw = ret_252[start_idx] if start_idx < len(ret_252) else None
            prim_raw = ret_primary[start_idx] if start_idx < len(ret_primary) else None
            r63_val = round(r63_raw, 2) if r63_raw is not None else None
            r126_val = round(r126_raw, 2) if r126_raw is not None else None
            r252_val = round(r252_raw, 2) if r252_raw is not None else None
            if prim_raw is None:
                outcome = "pending"
            elif prim_raw * dir_sign > 0.0:
                outcome = "win"
            else:
                outcome = "loss"

        triggers.append(
            CoOccurrenceTriggerModel(
                trigger_date=trig_date,
                split=split,
                trend_breadth=hist_state.trend_breadth,
                vol_tail=hist_state.vol_tail,
                credit_funding=hist_state.credit_funding,
                rates_carry=hist_state.rates_carry,
                metrics=_co_occurrence_metrics_model(hist_state.metrics),
                fwd_63d_pct=r63_val,
                fwd_126d_pct=r126_val,
                fwd_252d_pct=r252_val,
                outcome=outcome,
                similarity_score=sim,
            )
        )

    return EventCoOccurrenceResponse(
        event_id=int(row["id"]),
        event_key=str(row["key"]),
        title=spec.name,
        as_of=today_date,
        oos_redacted=oos_redacted,
        today=CoOccurrenceTodayModel(
            date=today_state.date,
            trend_breadth=today_state.trend_breadth,
            vol_tail=today_state.vol_tail,
            credit_funding=today_state.credit_funding,
            rates_carry=today_state.rates_carry,
            metrics=_co_occurrence_metrics_model(today_state.metrics),
        ),
        historical_triggers=triggers,
    )
