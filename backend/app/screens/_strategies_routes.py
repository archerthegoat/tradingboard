"""FastAPI route handlers for `/api/strategies*`."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.data import store
from app.deps import (
    Conn,
    Now,
    ReadConn,
    _configured_tokens,
    _request_presents_agent_token,
    get_now,
    require_human_privilege,
    require_write_token,
    resolve_request_actor,
)
from app.domain import portfolio_combiner as pc
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import verify_core
from app.screens import events as events_screen
from app.screens import memo
from app.screens._strategies_bundle import (
    _check_upstream_events_not_drifted,
    _collect_spec_event_ref_tuples,
    _compute_dev_cutoff_from_bars,
    _compute_dev_sim_data_hash,
    _invalidate_strategy_caches,
    _latest_common_bar_date,
    _load_dev_vix_series,
    _resolve_event_spec_and_meta,
    _strategies_db_watermark,
    _StrategyReadContext,
    build_target_exposure_signal,
    load_strategy_market_bundle,
    resolve_universe_tiers_and_survivorship,
)
from app.screens._strategies_hydration import (
    _build_get_strategy,
    _build_list_strategies,
    _compute_current_strategy_fdr,
    _safe_current_strategy_fdr,
    _strategy_row_to_model,
    _strategy_trial_row_to_model,
    _try_strategy_trial_row_to_model,
)
from app.screens._strategies_models import (
    PinnedCombinerPresetModel,
    PinnedCombinerPresetRequest,
    PinnedCombinerPresetResponse,
    StrategyActor,
    StrategyBacktestRequest,
    StrategyBacktestResponse,
    StrategyCombineResponse,
    StrategyCompareResponse,
    StrategyCreateRequest,
    StrategyLineageEventRefModel,
    StrategyListResponse,
    StrategyRecordModel,
    StrategyStatus,
    StrategyTearsheetResponse,
    StrategyTrialCreateRequest,
    StrategyTrialModel,
    StrategyTrialResponse,
    StrategyTrialsListResponse,
    TargetExposureSignalResponse,
    TearsheetFreq,
    TearsheetSplit,
    _spec_input_to_raw_dict,
    _validate_strategy_key,
    spec_to_full_dict,
    validate_optional_iso_day,
)
from app.screens._strategies_tearsheet import (
    _build_combine_strategies,
    _build_compare_strategies,
    _build_strategy_tearsheet,
    _parse_combine_ids,
    _parse_compare_ids,
    build_stateless_strategy_backtest,
)

router = APIRouter()

_PRESET_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_MAX_PINNED_STRATEGY_IDS = 10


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


def _extract_event_refs_from_strategy_def(raw_def: Any) -> list[tuple[str, int | None]]:
    """Recursively extract `(event_key_lower, event_version_int)` from a strategy definition."""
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


def _events_lineage_watermark(conn: sqlite3.Connection) -> tuple[int, str]:
    try:
        row = conn.execute("SELECT COUNT(*), COALESCE(MAX(updated_at), '') FROM events").fetchone()
    except sqlite3.OperationalError:
        return (0, "")
    if row is None:
        return (0, "")
    else:
        return (int(row[0]), str(row[1]))


def _attach_referenced_events(
    conn: sqlite3.Connection,
    records: Sequence[StrategyRecordModel],
) -> None:
    """Hydrate `referenced_events` in-place for strategy records (strictly additive)."""
    if not records:
        return
    else:
        pass
    try:
        ev_rows = conn.execute(
            "SELECT id, key, version, status, definition FROM events "
            "WHERE status != 'archived' "
            "ORDER BY key ASC, CASE status WHEN 'published' THEN 0 ELSE 1 END ASC, version DESC"
        ).fetchall()
    except sqlite3.OperationalError:
        ev_rows = []
    by_kv: dict[tuple[str, int], StrategyLineageEventRefModel] = {}
    by_key_preferred: dict[str, StrategyLineageEventRefModel] = {}
    for er in ev_rows:
        ek_raw = str(er["key"])
        ek_low = ek_raw.strip().lower()
        ev_ver = int(er["version"])
        ev_name = ek_raw
        try:
            ev_def = json.loads(str(er["definition"]))
            if isinstance(ev_def, Mapping):
                raw_nm = ev_def.get("name")
                if isinstance(raw_nm, str) and raw_nm.strip():
                    ev_name = raw_nm.strip()
                else:
                    pass
            else:
                pass
        except (ValueError, TypeError):
            pass
        ref = StrategyLineageEventRefModel(
            id=int(er["id"]),
            key=ek_raw,
            name=ev_name,
            status=str(er["status"]),
        )
        if (ek_low, ev_ver) not in by_kv:
            by_kv[(ek_low, ev_ver)] = ref
        else:
            pass
        if ek_low not in by_key_preferred:
            by_key_preferred[ek_low] = ref
        else:
            pass

    for rec in records:
        pairs = _extract_event_refs_from_strategy_def(rec.definition)
        refs: list[StrategyLineageEventRefModel] = []
        seen_ids: set[int] = set()
        for ek_low, ev_ver in pairs:
            matched: StrategyLineageEventRefModel | None = None
            if ev_ver is not None and (ek_low, ev_ver) in by_kv:
                matched = by_kv[(ek_low, ev_ver)]
            elif ek_low in by_key_preferred:
                matched = by_key_preferred[ek_low]
            else:
                matched = None
            if matched is not None and matched.id not in seen_ids:
                seen_ids.add(matched.id)
                refs.append(matched)
            else:
                pass
        refs.sort(key=lambda r: (r.key, r.id))
        rec.referenced_events = refs


def _validate_preset_key(raw: str) -> str:
    cleaned = raw.strip().lower()
    if not cleaned or _PRESET_KEY_RE.fullmatch(cleaned) is None:
        raise ValueError(
            f"preset_key 非法：{raw!r}（仅允许小写字母/数字开头，含 a-z0-9_.-，长度 1..64）"
        )
    else:
        return cleaned


def _pinned_preset_row_to_model(row: sqlite3.Row) -> PinnedCombinerPresetModel:
    try:
        raw_ids = json.loads(str(row["strategy_ids_json"]))
    except (ValueError, TypeError):
        raw_ids = []
    parsed_ids: list[int] = []
    if isinstance(raw_ids, list):
        for item in raw_ids:
            if isinstance(item, int) and not isinstance(item, bool) and item > 0:
                if item not in parsed_ids:
                    parsed_ids.append(item)
                else:
                    pass
            else:
                pass
    else:
        pass
    raw_weighting = str(row["weighting"])
    weighting: pc.WeightingMethod = (
        raw_weighting  # type: ignore[assignment]
        if raw_weighting in pc.VALID_WEIGHTING_METHODS
        else "equal_weight"
    )
    raw_rebalance = str(row["rebalance"])
    rebalance: pc.RebalanceFreq = (
        raw_rebalance  # type: ignore[assignment]
        if raw_rebalance in pc.VALID_REBALANCE_FREQS
        else "monthly"
    )
    raw_cw = int(row["cov_window"])
    eff_cw = max(pc.MIN_COV_WINDOW, min(504, raw_cw))
    return PinnedCombinerPresetModel(
        preset_key=str(row["preset_key"]),
        strategy_ids=parsed_ids,
        weighting=weighting,
        rebalance=rebalance,
        cov_window=eff_cw,
        actor=str(row["actor"]),
        updated_at=str(row["updated_at"]),
    )


@router.get(
    "/api/strategies",
    operation_id="listStrategies",
    response_model=StrategyListResponse,
)
def list_strategies_endpoint(
    conn: ReadConn,
    now: Now,
    key: Annotated[str | None, Query()] = None,
    status: Annotated[StrategyStatus | None, Query()] = None,
    include_archived: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    summary: Annotated[bool, Query()] = False,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    clean_key = key.strip() if key and key.strip() else None
    wm = _strategies_db_watermark(conn)
    ewm = _events_lineage_watermark(conn)
    cache_key = (
        f"strategies:list:k={clean_key or ''}:s={status or ''}:"
        f"arch={int(bool(include_archived))}:lim={limit}:sum={int(bool(summary))}:"
        f"day={now.date().isoformat()}:wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}:sim={wm[5]}:"
        f"ewm={ewm[0]}:{ewm[1]}"
    )

    def _build() -> StrategyListResponse:
        resp = _build_list_strategies(
            conn,
            now,
            clean_key=clean_key,
            status=status,
            include_archived=include_archived,
            limit=limit,
            summary=summary,
        )
        _attach_referenced_events(conn, resp.items)
        return resp

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.post(
    "/api/strategies",
    status_code=201,
    operation_id="createStrategy",
    dependencies=[Depends(require_write_token)],
)
def create_strategy_endpoint(
    body: StrategyCreateRequest,
    conn: Conn,
    now: Now,
    request: Request,
) -> StrategyRecordModel:
    try:
        cleaned_key = _validate_strategy_key(body.key)
        parsed_spec = sp.parse_strategy_spec(_spec_input_to_raw_dict(body.spec))
    except (ValueError, sp.StrategySpecError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    spec_hash = parsed_spec.spec_hash()
    def_json = json.dumps(spec_to_full_dict(parsed_spec), ensure_ascii=False)

    if conn.in_transaction:
        conn.commit()
    else:
        pass

    clock_overridden = get_now in request.app.dependency_overrides
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)
        existing_promoted = conn.execute(
            "SELECT id FROM strategies WHERE key = ? AND status = 'promoted' LIMIT 1",
            (cleaned_key,),
        ).fetchone()
        if existing_promoted is not None:
            require_human_privilege(
                request,
                action=f"strategies overwrite promoted key '{cleaned_key}'",
            )
        else:
            pass
        # Parameter edits create a new version and auto-unpublish any prior promoted row.
        store.unpublish_promoted_strategies_for_key(conn, cleaned_key, ts)
        saved = store.create_strategy_version(
            conn,
            key=cleaned_key,
            spec_hash=spec_hash,
            definition_json=def_json,
            created_at=ts,
            status="draft",
        )
        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except (ValueError, sp.StrategySpecError) as exc:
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
        raise HTTPException(status_code=409, detail=f"策略保存约束冲突：{exc}") from exc
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    _invalidate_strategy_caches(conn)
    chain_ok, chain_errs = store.verify_strategy_trial_chain(conn)
    fdr_table, _ = _safe_current_strategy_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    created_model = _strategy_row_to_model(
        conn,
        saved,
        fdr_table=fdr_table,
        chain_ok=chain_ok,
        chain_errors=chain_errs,
        now=now,
        ctx=_StrategyReadContext(),
    )
    _attach_referenced_events(conn, [created_model])
    return created_model


@router.get(
    "/api/strategies/trials",
    operation_id="listStrategyTrials",
    response_model=StrategyTrialsListResponse,
)
def list_strategy_trials_endpoint(
    conn: ReadConn,
    spec_hash: Annotated[str | None, Query()] = None,
    hypothesis_family: Annotated[str | None, Query()] = None,
    protocol_version: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    clean_sh = spec_hash.strip() if spec_hash and spec_hash.strip() else None
    clean_fam = (
        hypothesis_family.strip() if hypothesis_family and hypothesis_family.strip() else None
    )
    ver_filter = (
        protocol_version.strip()
        if protocol_version is not None and protocol_version.strip()
        else "all"
    )
    wm = _strategies_db_watermark(conn)
    cache_key = (
        f"strategies:trials:sh={clean_sh or ''}:fam={clean_fam or ''}:pv={ver_filter}:"
        f"lim={limit}:wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}:sim={wm[5]}"
    )

    def _build() -> StrategyTrialsListResponse:
        chain_valid, chain_errors = store.verify_strategy_trial_chain(conn)
        fdr_table, families = _safe_current_strategy_fdr(conn, chain_ok=chain_valid)
        rows = store.list_strategy_trials(
            conn,
            spec_hash=clean_sh,
            hypothesis_family=clean_fam,
            protocol_version=ver_filter,
            limit=limit,
        )
        trials: list[StrategyTrialModel] = []
        for r in rows:
            model = _try_strategy_trial_row_to_model(r)
            if model is not None:
                trials.append(model)
            else:
                pass
        return StrategyTrialsListResponse(
            engine_version=sp.STRATEGY_VERSION,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            oos_start=verify_core.FINAL_OOS_START,
            chain_valid=chain_valid,
            chain_errors=chain_errors,
            fdr_m_families=fdr_table.m_families,
            fdr_passing_families=fdr_table.passing_families,
            families=families,
            trials=trials,
        )

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.post(
    "/api/strategies/trials",
    operation_id="runStrategyTrial",
    dependencies=[Depends(require_write_token)],
)
def run_strategy_trial_endpoint(
    body: StrategyTrialCreateRequest,
    conn: Conn,
    now: Now,
    request: Request,
) -> StrategyTrialResponse:
    if body.spec is None and body.strategy_id is None:
        raise HTTPException(status_code=422, detail="必须提供 spec 或 strategy_id 之一")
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
            request, action="strategies promote_check", explicit_actor=explicit_actor
        )
    else:
        pass

    if conn.in_transaction:
        conn.commit()
    else:
        pass

    clock_overridden = get_now in request.app.dependency_overrides
    updated_strategy_row: sqlite3.Row | None = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)

        strategy_row: sqlite3.Row | None = None
        if body.strategy_id is not None:
            strategy_row = store.get_strategy(conn, body.strategy_id)
            if strategy_row is None:
                raise HTTPException(status_code=404, detail=f"策略 #{body.strategy_id} 不存在")
            else:
                pass
        else:
            pass

        if body.spec is not None:
            validated_spec = sp.parse_strategy_spec(_spec_input_to_raw_dict(body.spec))
            if strategy_row is not None and validated_spec.spec_hash() != str(
                strategy_row["spec_hash"]
            ):
                raise ValueError("传入 spec 与 strategy_id 对应已存策略规格哈希不一致")
            else:
                pass
        else:
            assert strategy_row is not None
            validated_spec = sp.parse_strategy_spec_json(str(strategy_row["definition_json"]))

        spec_hash = validated_spec.spec_hash()
        spec_json_str = json.dumps(spec_to_full_dict(validated_spec), ensure_ascii=False)

        chain_ok, chain_errs = store.verify_strategy_trial_chain(conn)
        if not chain_ok:
            raise HTTPException(
                status_code=409,
                detail=f"策略试验账本哈希链异常，拒绝写入：{'；'.join(chain_errs[:3])}",
            )
        else:
            pass

        tail = conn.execute("SELECT id FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
        wm_id = int(tail["id"]) if tail is not None else 0
        _, resolved_refs, missing_ev = store.extract_and_resolve_spec_event_refs(
            conn, spec_json_str, watermark_id=wm_id
        )
        if missing_ev:
            raise HTTPException(
                status_code=409,
                detail=f"上游引用事件缺少账本记录：{', '.join(sorted(set(missing_ev)))}",
            )
        else:
            pass
        for ref in resolved_refs:
            if not store._upstream_event_has_verified_dev_fdr(
                conn,
                event_spec_hash=str(ref["event_spec_hash"]),
                events_version=str(ref["events_version"]),
                watermark_id=wm_id,
            ):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"上游引用事件 {ref['event_key']}（{str(ref['event_spec_hash'])[:12]}）"
                        "未通过 Dev + FDR 校验，禁止进入策略试验"
                    ),
                )
            else:
                pass
        if resolved_refs:
            latest_ev_specs, _, ev_by_kv = events_screen._latest_specs_and_versions(conn)
            for ek, ever_str, esh, evs_ver in _collect_spec_event_ref_tuples(validated_spec):
                if (
                    _resolve_event_spec_and_meta(
                        conn,
                        event_key=ek,
                        event_version=ever_str,
                        event_spec_hash=esh,
                        events_version=evs_ver,
                        latest_specs=latest_ev_specs,
                        by_kv=ev_by_kv,
                        require_ledger=True,
                    )
                    is None
                ):
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"上游引用事件 {ek}（{esh[:12]}）定义键不匹配或子事件哈希已漂移，"
                            "禁止进入策略试验"
                        ),
                    )
                else:
                    pass
        else:
            pass

        hypothesis_family = store._derive_expected_family_from_resolved_refs(
            validated_spec, resolved_refs
        )
        _, data_tier, survivorship_unverified = resolve_universe_tiers_and_survivorship(
            conn, validated_spec
        )

        # Physically isolate Dev evaluation strictly before FINAL_OOS_START (never reads OOS bars).
        dev_scored_end, _ = _compute_dev_cutoff_from_bars(conn, validated_spec)
        dev_bundle, _, _ = load_strategy_market_bundle(
            conn,
            validated_spec,
            max_bar_date_exclusive=verify_core.FINAL_OOS_START,
            event_cutoff=dev_scored_end,
            require_event_ledger=True,
        )
        dev_fingerprint = sv.compute_strategy_data_fingerprint(
            validated_spec,
            dev_bundle,
            oos_start=verify_core.FINAL_OOS_START,
            dev_end_date=dev_scored_end,
        )
        dev_vix = _load_dev_vix_series(conn, max_date_inclusive=dev_scored_end)

        already_has_first = store.has_first_strategy_trial_for_hash(
            conn, spec_hash, protocol_version=sp.STRATEGY_PROTOCOL_VERSION
        )
        emp_sr_var, fam_strat_rows = store.get_strategy_family_empirical_sr_stats(
            conn, hypothesis_family, protocol_version=sp.STRATEGY_PROTOCOL_VERSION
        )

        fdr_m_col: int | None = None
        fdr_thr_col: float | None = None
        fdr_pass_col: int | None = None

        if body.mode == "promote_check":
            eff_actor = require_human_privilege(
                request, action="strategies promote_check", explicit_actor=explicit_actor
            )
            lineage_guard = store.compute_strategy_lineage_snapshot(
                conn,
                spec_json=spec_json_str,
                hypothesis_family=hypothesis_family,
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                spec_hash=spec_hash,
                is_new_first_for_hash=False,
                oos_start=verify_core.FINAL_OOS_START,
                oos_scored_start=None,
            )
            peeks_before = int(lineage_guard["lineage_peeks_before"])
            if body.expected_peeks_used is not None and body.expected_peeks_used != peeks_before:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"OOS 偷看次数并发校验失败：预期 {body.expected_peeks_used}，"
                        f"当前策略谱系已消耗 {peeks_before} 次"
                    ),
                )
            else:
                pass
            current_market_as_of = _latest_common_bar_date(conn, validated_spec) or ts[:10]
            sim_dev_hash = _compute_dev_sim_data_hash(conn, validated_spec, dev_bundle=dev_bundle)
            accepted_sim_fps = tuple(fp for fp in (dev_fingerprint, sim_dev_hash) if fp)
            elig = store.evaluate_strategy_promote_eligibility(
                conn,
                engine_version=sp.engine_version_for_spec(validated_spec),
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                spec_hash=spec_hash,
                spec_json=spec_json_str,
                hypothesis_family=hypothesis_family,
                data_fingerprint=dev_fingerprint,
                as_of=current_market_as_of,
                data_tier=data_tier,
                survivorship_unverified=survivorship_unverified,
                verified_chain=(chain_ok, chain_errs),
                strategy_id=int(strategy_row["id"]) if strategy_row is not None else None,
                accepted_sim_data_fingerprints=accepted_sim_fps,
            )
            if not elig.eligible:
                raise HTTPException(
                    status_code=409,
                    detail=elig.block_reason or elig.block_code or "不满足策略晋升检验前置门控",
                )
            else:
                pass

            fdr_table, _ = _compute_current_strategy_fdr(conn, include_summaries=False)
            spec_fdr = fdr_table.specs.get(spec_hash)
            if spec_fdr is None:
                raise HTTPException(
                    status_code=409,
                    detail="当前规格缺少有效 Dev FDR 注册记录，请先运行 explore",
                )
            else:
                pass
            fdr_pass_bool = bool(spec_fdr.passed)
            fdr_m_col = fdr_table.m_families
            fdr_thr_col = spec_fdr.within_family_threshold
            fdr_pass_col = 1 if fdr_pass_bool else 0

            lineage_pre = store.compute_strategy_lineage_snapshot(
                conn,
                spec_json=spec_json_str,
                hypothesis_family=hypothesis_family,
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                spec_hash=spec_hash,
                is_new_first_for_hash=False,
                oos_start=verify_core.FINAL_OOS_START,
                oos_scored_start=None,
            )
            if fdr_pass_bool:
                # Only unseal post-OOS bars & event series AFTER G1-G5 and two-level FDR pass.
                eval_bundle, _, _ = load_strategy_market_bundle(
                    conn,
                    validated_spec,
                    as_of=None,
                    require_event_ledger=True,
                )
                peek_num = int(lineage_pre["lineage_peeks_before"]) + 1
            else:
                eval_bundle = dev_bundle
                peek_num = int(lineage_pre["lineage_peeks_before"])

            report = sv.validate_strategy(
                validated_spec,
                eval_bundle,
                mode="promote_check",
                oos_start=verify_core.FINAL_OOS_START,
                oos_peek_count=peek_num,
                fdr_pass=fdr_pass_bool,
                n_trials_lineage=int(lineage_pre["n_trials_lineage"]),
                empirical_sr_var=emp_sr_var,
                same_family_strategy_rows=fam_strat_rows,
                upstream_last_peek_oos_end=elig.fresh_tail_last_peek_oos_end,
                upstream_peek_end_unknown=False,
                survivorship_unverified=survivorship_unverified,
                vix_series=dev_vix,
            )
            if report.dev_pass is not True:
                fdr_m_col = None
                fdr_thr_col = None
                fdr_pass_col = None
            else:
                pass
        else:
            lineage_pre = store.compute_strategy_lineage_snapshot(
                conn,
                spec_json=spec_json_str,
                hypothesis_family=hypothesis_family,
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                spec_hash=spec_hash,
                is_new_first_for_hash=(not already_has_first),
                oos_start=verify_core.FINAL_OOS_START,
                oos_scored_start=None,
            )
            report = sv.validate_strategy(
                validated_spec,
                dev_bundle,
                mode="explore",
                oos_start=verify_core.FINAL_OOS_START,
                oos_peek_count=0,
                fdr_pass=None,
                n_trials_lineage=int(lineage_pre["n_trials_lineage"]),
                empirical_sr_var=emp_sr_var,
                same_family_strategy_rows=fam_strat_rows,
                survivorship_unverified=survivorship_unverified,
                vix_series=dev_vix,
            )

        is_first_flag = 1 if (not already_has_first and report.p_family is not None) else 0
        eff_oos_scored_start = (
            report.oos.oos_scored_start
            if (report.oos is not None and report.oos.oos_scored_start is not None)
            else None
        )
        lineage_obj = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=spec_json_str,
            hypothesis_family=hypothesis_family,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=spec_hash,
            is_new_first_for_hash=(is_first_flag == 1),
            oos_start=verify_core.FINAL_OOS_START,
            oos_scored_start=eff_oos_scored_start,
        )
        consumed_peek = (
            body.mode == "promote_check" and report.dev_pass is True and report.fdr_pass is True
        )
        logged_oos_peeks = int(lineage_obj["lineage_peeks_before"]) + (1 if consumed_peek else 0)
        report_dict = report.to_dict()
        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

        trial_fields: dict[str, Any] = {
            "created_at": ts,
            "engine_version": report.engine_version,
            "protocol_version": report.protocol_version,
            "spec_hash": spec_hash,
            "spec_json": spec_json_str,
            "hypothesis_family": hypothesis_family,
            "objective_enum": validated_spec.objective_enum,
            "mode": body.mode,
            "actor": eff_actor,
            "actor_id": eff_actor_id,
            "strategy_id": int(strategy_row["id"]) if strategy_row is not None else None,
            "data_fingerprint": report.data_fingerprint,
            "data_tier": report.data_tier,
            "survivorship_unverified": 1 if report.survivorship_unverified else 0,
            "dev_start": report.dev_start,
            "dev_end": report.dev_end,
            "oos_start": report.oos_start,
            "oos_end": report.oos_end,
            "n_sessions_dev": report.n_sessions_dev,
            "n_sessions_oos": report.n_sessions_oos,
            "stat_obs": (
                float(report.stat_obs_stage_a)
                if report.stat_obs_stage_a is not None and math.isfinite(report.stat_obs_stage_a)
                else None
            ),
            "p_value": report.p_family,
            "n_perm": report.n_perm_total if report.n_perm_total > 0 else None,
            "perm_seed": report.perm_seed,
            "is_first_for_hash": is_first_flag,
            "fdr_m": fdr_m_col,
            "fdr_threshold": fdr_thr_col,
            "fdr_pass": fdr_pass_col,
            "dev_pass": (1 if report.dev_pass else 0) if report.dev_pass is not None else None,
            "oos_pass": (1 if report.oos_pass else 0) if report.oos_pass is not None else None,
            "oos_peek_count": logged_oos_peeks,
            "verdict": report.verdict,
            "evidence_grade": report.evidence_grade,
            "lineage_json": json.dumps(lineage_obj, ensure_ascii=False),
            "python_version": py_ver,
            "report_json": json.dumps(report_dict, ensure_ascii=False),
        }
        saved_trial = store.insert_strategy_trial(conn, fields=trial_fields)

        if strategy_row is not None:
            next_status = "backtested" if str(strategy_row["status"]) == "draft" else None
            updated_strategy_row = store.update_strategy_report(
                conn,
                int(strategy_row["id"]),
                json.dumps(report_dict, ensure_ascii=False),
                ts,
                status=next_status,
            )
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
    except (ValueError, sp.StrategySpecError) as exc:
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
        raise HTTPException(status_code=409, detail=f"策略试验账本完整性约束拒收：{exc}") from exc
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    _invalidate_strategy_caches(conn)
    fdr_table_after, families_after = _safe_current_strategy_fdr(conn, chain_ok=True)
    fam_summary = next(
        (f for f in families_after if f.hypothesis_family == hypothesis_family), None
    )
    strat_model = (
        _strategy_row_to_model(
            conn,
            updated_strategy_row,
            fdr_table=fdr_table_after,
            chain_ok=True,
            chain_errors=[],
            now=now,
            ctx=_StrategyReadContext(),
        )
        if updated_strategy_row is not None
        else None
    )
    if strat_model is not None:
        _attach_referenced_events(conn, [strat_model])
    else:
        pass
    return StrategyTrialResponse(
        trial=_strategy_trial_row_to_model(saved_trial),
        strategy=strat_model,
        fdr_m_families=fdr_table_after.m_families,
        fdr_passing_families=fdr_table_after.passing_families,
        current_family_fdr=fam_summary,
    )


@router.post(
    "/api/strategies/{strategy_id}/promote",
    operation_id="promoteStrategy",
    dependencies=[Depends(require_write_token)],
)
def promote_strategy_endpoint(
    strategy_id: int,
    conn: Conn,
    now: Now,
    request: Request,
    actor: Annotated[StrategyActor | None, Query()] = None,
) -> StrategyRecordModel:
    require_human_privilege(request, action="strategies promote", explicit_actor=actor)
    if conn.in_transaction:
        conn.commit()
    else:
        pass

    clock_overridden = get_now in request.app.dependency_overrides
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)

        row = store.get_strategy(conn, strategy_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
        else:
            pass

        chain_ok, chain_errs = store.verify_strategy_trial_chain(conn)
        if not chain_ok:
            raise HTTPException(
                status_code=409,
                detail=f"策略账本哈希链异常，禁止晋升：{'；'.join(chain_errs[:3])}",
            )
        else:
            pass

        raw_def = str(row["definition_json"])
        spec_hash = str(row["spec_hash"])
        try:
            parsed_spec = sp.parse_strategy_spec_json(raw_def)
        except (ValueError, sp.StrategySpecError) as exc:
            raise HTTPException(status_code=409, detail=f"策略定义解析异常：{exc}") from exc
        if parsed_spec.spec_hash() != spec_hash:
            raise HTTPException(status_code=409, detail="策略定义哈希与 spec_hash 不一致")
        else:
            pass

        _, data_tier, survivorship_unverified = resolve_universe_tiers_and_survivorship(
            conn, parsed_spec
        )
        if data_tier != "tradeable_etf":
            raise HTTPException(
                status_code=409,
                detail=f"data_tier={data_tier} 不允许晋升（仅限 tradeable_etf）",
            )
        elif survivorship_unverified:
            raise HTTPException(
                status_code=409,
                detail="未核验幸存者偏差的标的池禁止晋升",
            )
        else:
            pass

        refs_ok, refs_err = _check_upstream_events_not_drifted(conn, parsed_spec)
        if not refs_ok:
            raise HTTPException(status_code=409, detail=refs_err or "上游引用事件未核验或已漂移")
        else:
            pass

        prom_trial = store.find_promotable_strategy_trial(conn, spec_hash=spec_hash)
        if prom_trial is None:
            raise HTTPException(
                status_code=409,
                detail=f"spec_hash {spec_hash[:12]} 缺少已核验的 promotable 账本记录，禁止晋升",
            )
        else:
            pass

        fam = str(prom_trial["hypothesis_family"])
        other_prom = conn.execute(
            "SELECT spec_hash FROM strategy_trials "
            "WHERE hypothesis_family = ? AND protocol_version = ? AND verdict = 'promotable' "
            "AND spec_hash != ? LIMIT 1",
            (fam, sp.STRATEGY_PROTOCOL_VERSION, spec_hash),
        ).fetchone()
        if other_prom is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"假设族「{fam}」已存在其他晋升规格 {str(other_prom['spec_hash'])[:12]}，"
                    "同族至多允许 1 个晋升规格"
                ),
            )
        else:
            pass

        # Ensure no other promoted row in `strategies` belongs to the same family.
        other_promoted_rows = list(
            conn.execute(
                "SELECT id, key, spec_hash FROM strategies "
                "WHERE status = 'promoted' AND spec_hash != ?",
                (spec_hash,),
            )
        )
        for orow in other_promoted_rows:
            otrial = store.find_promotable_strategy_trial(conn, spec_hash=str(orow["spec_hash"]))
            if otrial is not None and str(otrial["hypothesis_family"]) == fam:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"假设族「{fam}」已有其他已晋升策略 #{orow['id']}（{orow['key']}），"
                        "同族冲突禁止晋升"
                    ),
                )
            else:
                pass

        store.unpublish_promoted_strategies_for_key(
            conn, str(row["key"]), ts, exclude_id=strategy_id
        )
        updated = store.update_strategy_status(conn, strategy_id, "promoted", ts)
        assert updated is not None
        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except (ValueError, sqlite3.IntegrityError) as exc:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise HTTPException(status_code=409, detail=f"策略晋升被拒绝：{exc}") from exc
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    _invalidate_strategy_caches(conn)
    fdr_table, _ = _safe_current_strategy_fdr(conn, chain_ok=True, include_summaries=False)
    promoted_model = _strategy_row_to_model(
        conn,
        updated,
        fdr_table=fdr_table,
        chain_ok=True,
        chain_errors=[],
        now=now,
        ctx=_StrategyReadContext(),
    )
    _attach_referenced_events(conn, [promoted_model])
    return promoted_model


@router.post(
    "/api/strategies/{strategy_id}/unpublish",
    operation_id="unpublishStrategy",
    dependencies=[Depends(require_write_token)],
)
def unpublish_strategy_endpoint(
    strategy_id: int,
    conn: Conn,
    now: Now,
    request: Request,
) -> StrategyRecordModel:
    require_human_privilege(request, action="strategies unpublish")
    if conn.in_transaction:
        conn.commit()
    else:
        pass

    clock_overridden = get_now in request.app.dependency_overrides
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)
        row = store.get_strategy(conn, strategy_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
        else:
            pass
        updated = store.update_strategy_status(conn, strategy_id, "unpublished", ts)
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

    _invalidate_strategy_caches(conn)
    chain_ok, chain_errs = store.verify_strategy_trial_chain(conn)
    fdr_table, _ = _safe_current_strategy_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    updated_model = _strategy_row_to_model(
        conn,
        updated,
        fdr_table=fdr_table,
        chain_ok=chain_ok,
        chain_errors=chain_errs,
        now=now,
        ctx=_StrategyReadContext(),
    )
    _attach_referenced_events(conn, [updated_model])
    return updated_model


@router.get(
    "/api/strategies/{strategy_id}/signal",
    operation_id="getStrategySignal",
    response_model=TargetExposureSignalResponse,
)
def get_strategy_signal_endpoint(
    strategy_id: int,
    conn: ReadConn,
    now: Now,
    as_of: Annotated[str | None, Query()] = None,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    try:
        validated_as_of = validate_optional_iso_day(as_of)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    wm = _strategies_db_watermark(conn)
    ref_day = now.astimezone(UTC).date().isoformat()
    cache_key = (
        f"strategy:signal:v1:id={strategy_id}:a={validated_as_of or ''}:day={ref_day}:"
        f"wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"
    )

    def _build() -> TargetExposureSignalResponse:
        row = store.get_strategy(conn, strategy_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
        else:
            pass
        try:
            parsed_spec = sp.parse_strategy_spec_json(str(row["definition_json"]))
        except (ValueError, sp.StrategySpecError) as exc:
            raise HTTPException(status_code=422, detail=f"策略定义解析失败：{exc}") from exc
        payload = build_target_exposure_signal(
            conn,
            spec=parsed_spec,
            strategy_row=row,
            as_of=validated_as_of,
            now=now,
        )
        return TargetExposureSignalResponse.model_validate(payload)

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.post(
    "/api/strategies/backtest",
    operation_id="backtestStrategyStateless",
    response_model=StrategyBacktestResponse,
)
def backtest_strategy_stateless_endpoint(
    body: StrategyBacktestRequest,
    conn: ReadConn,
) -> StrategyBacktestResponse:
    """Stateless Dev-only descriptive backtest preview (query_only=ON, zero FDR pollution)."""
    try:
        parsed_spec = sp.parse_strategy_spec(_spec_input_to_raw_dict(body.spec))
        return build_stateless_strategy_backtest(conn, parsed_spec, as_of=body.as_of)
    except (ValueError, sp.StrategySpecError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _request_is_agent_caller(request: Request | None) -> bool:
    if request is None:
        return False
    else:
        pass
    agent_tok, _, _ = _configured_tokens()
    if _request_presents_agent_token(request, agent_tok):
        return True
    else:
        pass
    if (request.headers.get("X-TB-Agent-Token") or "").strip():
        return True
    else:
        pass
    actor_hdr = (request.headers.get("X-TB-Actor") or "").strip().lower()
    return actor_hdr == "agent"


@router.get(
    "/api/strategies/combine",
    operation_id="combineStrategies",
    response_model=StrategyCombineResponse,
)
def combine_strategies_endpoint(
    conn: ReadConn,
    ids: Annotated[str, Query(description="Comma-separated 2..5 integer strategy IDs")],
    weighting: Annotated[pc.WeightingMethod, Query()] = "equal_weight",
    rebalance: Annotated[pc.RebalanceFreq, Query()] = "monthly",
    cov_window: Annotated[int, Query(ge=pc.MIN_COV_WINDOW, le=504)] = pc.DEFAULT_COV_WINDOW,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """Combine 2..5 strategies causally (forces `dev_only` unless all are `promoted_verified`)."""
    parsed_ids = _parse_combine_ids(ids)
    is_agent = _request_is_agent_caller(request)
    wm = _strategies_db_watermark(conn)
    norm_ids = ",".join(str(i) for i in parsed_ids)
    cache_key = (
        f"strategies:combine:v1:ids={norm_ids}:w={weighting}:reb={rebalance}:cw={cov_window}:"
        f"agent={int(is_agent)}:wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"
    )

    def _build() -> StrategyCombineResponse:
        return _build_combine_strategies(
            conn,
            ids_raw=norm_ids,
            weighting=weighting,
            rebalance=rebalance,
            cov_window=cov_window,
            force_dev_only=is_agent,
        )

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.get(
    "/api/strategies/combine/preset",
    operation_id="getPinnedCombinerPreset",
    response_model=PinnedCombinerPresetResponse,
)
def get_pinned_combiner_preset_endpoint(
    conn: ReadConn,
    preset_key: Annotated[str, Query(description="Preset key (default: radar_default)")] = (
        "radar_default"
    ),
) -> PinnedCombinerPresetResponse:
    """Read a persisted pinned multi-strategy combiner preset (`query_only=ON`)."""
    try:
        clean_key = _validate_preset_key(preset_key)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    row = store.get_pinned_portfolio_preset(conn, clean_key)
    if row is None:
        return PinnedCombinerPresetResponse(
            preset_key=clean_key,
            configured=False,
            preset=None,
        )
    else:
        return PinnedCombinerPresetResponse(
            preset_key=clean_key,
            configured=True,
            preset=_pinned_preset_row_to_model(row),
        )


@router.put(
    "/api/strategies/combine/preset",
    operation_id="putPinnedCombinerPreset",
    response_model=PinnedCombinerPresetResponse,
    dependencies=[Depends(require_write_token)],
)
def put_pinned_combiner_preset_endpoint(
    body: PinnedCombinerPresetRequest,
    conn: Conn,
    now: Now,
    request: Request,
) -> PinnedCombinerPresetResponse:
    """Upsert a persisted pinned multi-strategy combiner preset (used by `/radar`)."""
    try:
        clean_key = _validate_preset_key(body.preset_key)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    dedup_ids: list[int] = []
    for raw_sid in body.strategy_ids:
        if isinstance(raw_sid, bool) or raw_sid <= 0:
            raise HTTPException(status_code=422, detail=f"非法策略 ID：{raw_sid!r}")
        else:
            pass
        if raw_sid not in dedup_ids:
            dedup_ids.append(int(raw_sid))
        else:
            pass
    if len(dedup_ids) > _MAX_PINNED_STRATEGY_IDS:
        raise HTTPException(
            status_code=422,
            detail=f"单次最多绑定 {_MAX_PINNED_STRATEGY_IDS} 个策略 ID，收到 {len(dedup_ids)} 个",
        )
    else:
        pass

    explicit_actor = body.actor if "actor" in body.model_fields_set else None
    eff_actor = resolve_request_actor(request, explicit_actor=explicit_actor)

    if conn.in_transaction:
        conn.commit()
    else:
        pass

    clock_overridden = get_now in request.app.dependency_overrides
    try:
        conn.execute("BEGIN IMMEDIATE")
        for sid in dedup_ids:
            if store.get_strategy(conn, sid) is None:
                raise HTTPException(status_code=404, detail=f"策略 #{sid} 不存在")
            else:
                pass
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)
        saved = store.upsert_pinned_portfolio_preset(
            conn,
            preset_key=clean_key,
            strategy_ids=dedup_ids,
            weighting=body.weighting,
            rebalance=body.rebalance,
            cov_window=body.cov_window,
            actor=eff_actor,
            updated_at=ts,
        )
        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except (ValueError, sqlite3.IntegrityError) as exc:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    _invalidate_strategy_caches(conn)
    memo.invalidate(conn, "screen_radar")
    return PinnedCombinerPresetResponse(
        preset_key=clean_key,
        configured=True,
        preset=_pinned_preset_row_to_model(saved),
    )


@router.get(
    "/api/strategies/compare",
    operation_id="compareStrategies",
    response_model=StrategyCompareResponse,
)
def compare_strategies_endpoint(
    conn: ReadConn,
    ids: Annotated[str, Query(description="Comma-separated 2..6 integer strategy IDs")],
    split: Annotated[TearsheetSplit, Query()] = "dev_only",
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """Compare 2..6 strategies on common overlap dates with pairwise return correlations."""
    if split == "full_unsealed" and _request_is_agent_caller(request):
        raise HTTPException(
            status_code=403,
            detail="禁止 agent / TB_AGENT_TOKEN 访问 split=full_unsealed（OOS 零偷看铁律）",
        )
    else:
        pass
    parsed_ids = _parse_compare_ids(ids)
    wm = _strategies_db_watermark(conn)
    norm_ids = ",".join(str(i) for i in parsed_ids)
    cache_key = (
        f"strategies:compare:v1:ids={norm_ids}:split={split}:"
        f"wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"
    )

    def _build() -> StrategyCompareResponse:
        return _build_compare_strategies(conn, ids_raw=norm_ids, split=split)

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.get(
    "/api/strategies/{strategy_id}/tearsheet",
    operation_id="getStrategyTearsheet",
    response_model=StrategyTearsheetResponse,
)
def get_strategy_tearsheet_endpoint(
    strategy_id: int,
    conn: ReadConn,
    split: Annotated[TearsheetSplit, Query()] = "dev_only",
    freq: Annotated[TearsheetFreq, Query()] = "daily",
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """Strategy tearsheet with Stage A/B curves, drawdowns, rolling stats, blotter & leg PnL."""
    if split == "full_unsealed" and _request_is_agent_caller(request):
        raise HTTPException(
            status_code=403,
            detail="禁止 agent / TB_AGENT_TOKEN 访问 split=full_unsealed（OOS 零偷看铁律）",
        )
    else:
        pass
    wm = _strategies_db_watermark(conn)
    cache_key = (
        f"strategy:tearsheet:v1:id={strategy_id}:split={split}:freq={freq}:"
        f"wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"
    )

    def _build() -> StrategyTearsheetResponse:
        return _build_strategy_tearsheet(conn, strategy_id, split=split, freq=freq)

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.get(
    "/api/strategies/{strategy_id}",
    operation_id="getStrategy",
    response_model=StrategyRecordModel,
)
def get_strategy_endpoint(
    strategy_id: int,
    conn: ReadConn,
    now: Now,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """Fetch a single strategy version with live FDR, lineage peek count & promote eligibility."""
    wm = _strategies_db_watermark(conn)
    ewm = _events_lineage_watermark(conn)
    cache_key = (
        f"strategy:item:{strategy_id}:day={now.date().isoformat()}:"
        f"wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}:sim={wm[5]}:"
        f"ewm={ewm[0]}:{ewm[1]}"
    )

    def _build() -> StrategyRecordModel:
        model = _build_get_strategy(conn, strategy_id, now)
        _attach_referenced_events(conn, [model])
        return model

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.post(
    "/api/strategies/{strategy_id}/archive",
    operation_id="archiveStrategy",
    dependencies=[Depends(require_write_token)],
)
def archive_strategy_endpoint(
    strategy_id: int,
    conn: Conn,
    now: Now,
    request: Request,
) -> StrategyRecordModel:
    """Soft-archive a non-promoted strategy without deleting rows (`trg_strategies_no_delete`)."""
    if conn.in_transaction:
        conn.commit()
    else:
        pass
    clock_overridden = get_now in request.app.dependency_overrides
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)
        row = store.get_strategy(conn, strategy_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
        else:
            pass
        try:
            updated = store.archive_strategy(conn, strategy_id=strategy_id, updated_at=ts)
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
    _invalidate_strategy_caches(conn)
    chain_ok, chain_errs = store.verify_strategy_trial_chain(conn)
    fdr_table, _ = _safe_current_strategy_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    updated_model = _strategy_row_to_model(
        conn,
        updated,
        fdr_table=fdr_table,
        chain_ok=chain_ok,
        chain_errors=chain_errs,
        now=now,
        ctx=_StrategyReadContext(),
    )
    _attach_referenced_events(conn, [updated_model])
    return updated_model
