"""Strategy trial hydration, family FDR summary, and list/get payload builders."""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime
from typing import Any

from fastapi import HTTPException

from app.data import store
from app.domain import strategy_spec as sp
from app.domain import verify_core
from app.screens import memo
from app.screens._strategies_bundle import (
    _DEV_FP_CACHE,
    _DEV_FP_CACHE_LOCK,
    _DEV_STAGE_B_CACHE,
    _DEV_STAGE_B_CACHE_LOCK,
    _cached_dev_fingerprint,
    _cached_dev_stage_b_metrics,
    _DevStageBMetrics,
    _StrategyReadContext,
    resolve_universe_tiers_and_survivorship,
)
from app.screens._strategies_models import (
    StrategyFamilyFdrSummaryModel,
    StrategyListResponse,
    StrategyRecordModel,
    StrategyStatus,
    StrategyTrialModel,
)


def _strategy_trial_row_to_model(
    row: sqlite3.Row,
    *,
    omit_report: bool = False,
) -> StrategyTrialModel:
    return StrategyTrialModel(
        id=int(row["id"]),
        created_at=str(row["created_at"]),
        engine_version=str(row["engine_version"]),
        protocol_version=str(row["protocol_version"]),
        spec_hash=str(row["spec_hash"]),
        hypothesis_family=str(row["hypothesis_family"]),
        objective_enum=row["objective_enum"],
        mode=row["mode"],
        actor=row["actor"],
        actor_id=str(row["actor_id"]) if row["actor_id"] is not None else None,
        strategy_id=int(row["strategy_id"]) if row["strategy_id"] is not None else None,
        data_fingerprint=str(row["data_fingerprint"]),
        data_tier=row["data_tier"],
        survivorship_unverified=bool(row["survivorship_unverified"]),
        dev_start=str(row["dev_start"]) if row["dev_start"] is not None else None,
        dev_end=str(row["dev_end"]) if row["dev_end"] is not None else None,
        oos_start=str(row["oos_start"]),
        oos_end=str(row["oos_end"]) if row["oos_end"] is not None else None,
        n_sessions_dev=int(row["n_sessions_dev"]) if row["n_sessions_dev"] is not None else None,
        n_sessions_oos=int(row["n_sessions_oos"]) if row["n_sessions_oos"] is not None else None,
        stat_obs=float(row["stat_obs"]) if row["stat_obs"] is not None else None,
        p_value=float(row["p_value"]) if row["p_value"] is not None else None,
        n_perm=int(row["n_perm"]) if row["n_perm"] is not None else None,
        perm_seed=str(row["perm_seed"]) if row["perm_seed"] is not None else None,
        is_first_for_hash=bool(row["is_first_for_hash"]),
        fdr_m=int(row["fdr_m"]) if row["fdr_m"] is not None else None,
        fdr_threshold=float(row["fdr_threshold"]) if row["fdr_threshold"] is not None else None,
        fdr_pass=bool(row["fdr_pass"]) if row["fdr_pass"] is not None else None,
        dev_pass=bool(row["dev_pass"]) if row["dev_pass"] is not None else None,
        oos_pass=bool(row["oos_pass"]) if row["oos_pass"] is not None else None,
        oos_peek_count=int(row["oos_peek_count"]),
        verdict=str(row["verdict"]),
        evidence_grade=str(row["evidence_grade"]) if row["evidence_grade"] is not None else None,
        lineage=json.loads(str(row["lineage_json"])),
        python_version=str(row["python_version"]),
        report={} if omit_report else json.loads(str(row["report_json"])),
        prev_row_hash=str(row["prev_row_hash"]) if row["prev_row_hash"] is not None else None,
        row_hash=str(row["row_hash"]),
    )


def _try_strategy_trial_row_to_model(
    row: sqlite3.Row,
    *,
    omit_report: bool = False,
) -> StrategyTrialModel | None:
    try:
        model = _strategy_trial_row_to_model(row, omit_report=omit_report)
        if store.exceeds_json_depth(model.report) or store.exceeds_json_depth(model.lineage):
            return None
        else:
            pass
        return model
    except (ValueError, TypeError, RecursionError, json.JSONDecodeError, KeyError):
        return None


def _collect_strategy_family_metadata(
    conn: sqlite3.Connection,
) -> tuple[dict[str, set[str]], dict[str, set[str]], set[str]]:
    """Collect cross-protocol `(peer_families_by_fam, hashes_by_fam, protocols_seen)`."""
    rows = list(
        conn.execute(
            "SELECT hypothesis_family, protocol_version, spec_hash, spec_json, lineage_json "
            "FROM strategy_trials ORDER BY id ASC"
        )
    )
    fams_by_hash: dict[str, set[str]] = {}
    hashes_by_fam: dict[str, set[str]] = {}
    peer_fams: dict[str, set[str]] = {}
    protos_seen: set[str] = set()
    tail = conn.execute("SELECT id FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
    wm_id = int(tail["id"]) if tail is not None else 0

    for r in rows:
        fam = str(r["hypothesis_family"]).strip()
        sh = str(r["spec_hash"]).strip()
        proto = str(r["protocol_version"]).strip()
        if proto:
            protos_seen.add(proto)
        else:
            pass
        if not fam:
            continue
        else:
            pass
        peer_fams.setdefault(fam, set())
        if sh:
            fams_by_hash.setdefault(sh, set()).add(fam)
            hashes_by_fam.setdefault(fam, set()).add(sh)
        else:
            pass
        raw_spec = r["spec_json"]
        if isinstance(raw_spec, str) and raw_spec:
            try:
                parsed_spec = sp.parse_strategy_spec_json(raw_spec)
                _, resolved_refs, missing_ev = store.extract_and_resolve_spec_event_refs(
                    conn, raw_spec, watermark_id=wm_id
                )
                if not missing_ev:
                    eq_fams = store._equivalent_strategy_families(parsed_spec, resolved_refs)
                    peer_fams[fam].update(ef for ef in eq_fams if ef)
                else:
                    pass
            except (ValueError, TypeError, KeyError, sp.StrategySpecError):
                pass
        else:
            pass

    for shared_fams in fams_by_hash.values():
        if len(shared_fams) > 1:
            for f in shared_fams:
                peer_fams.setdefault(f, set()).update(shared_fams)
        else:
            pass
    return peer_fams, hashes_by_fam, protos_seen


def _compute_current_strategy_fdr(
    conn: sqlite3.Connection,
    *,
    protocol_version: str = sp.STRATEGY_PROTOCOL_VERSION,
    include_summaries: bool = True,
    peer_families_map: dict[str, set[str]] | None = None,
) -> tuple[verify_core.SimesBHFdrResult, list[StrategyFamilyFdrSummaryModel]]:
    rows = store.list_strategy_fdr_registered_trials(conn, protocol_version=protocol_version)
    fdr_inputs = [
        verify_core.FdrTrialInput(
            spec_hash=str(r["spec_hash"]),
            hypothesis_family=str(r["hypothesis_family"]),
            p_value=float(r["p_value"]),
            is_first_for_hash=bool(r["is_first_for_hash"]),
        )
        for r in rows
    ]
    table = verify_core.evaluate_simes_bh_fdr(fdr_inputs, alpha=verify_core.FDR_ALPHA)
    if not include_summaries:
        return table, []
    else:
        pass
    peer_map = peer_families_map if peer_families_map is not None else {}
    summaries: list[StrategyFamilyFdrSummaryModel] = []
    for fam_res in sorted(
        table.families.values(), key=lambda item: (item.rank, item.hypothesis_family)
    ):
        peeks = store.get_strategy_family_combined_oos_peek_count(
            conn,
            fam_res.hypothesis_family,
            peer_families=peer_map.get(fam_res.hypothesis_family),
        )
        promoted_hash = store.get_promoted_strategy_spec_in_family(
            conn, fam_res.hypothesis_family, protocol_version=protocol_version
        )
        summaries.append(
            StrategyFamilyFdrSummaryModel(
                hypothesis_family=fam_res.hypothesis_family,
                n_specs=fam_res.n_specs,
                simes_p=round(fam_res.simes_p, 6),
                rank=fam_res.rank,
                bh_threshold=round(fam_res.bh_threshold, 6),
                q_value=round(fam_res.q_value, 6),
                passed=fam_res.passed,
                oos_peek_count=peeks,
                oos_contaminated=peeks > verify_core.MAX_OOS_PEEKS_UNCONTAMINATED,
                promoted_spec_hash=promoted_hash,
            )
        )
    return table, summaries


def _safe_current_strategy_fdr(
    conn: sqlite3.Connection,
    *,
    chain_ok: bool,
    protocol_version: str = sp.STRATEGY_PROTOCOL_VERSION,
    include_summaries: bool = True,
    peer_families_map: dict[str, set[str]] | None = None,
) -> tuple[verify_core.SimesBHFdrResult, list[StrategyFamilyFdrSummaryModel]]:
    empty = verify_core.SimesBHFdrResult(
        alpha=verify_core.FDR_ALPHA, m_families=0, passing_families=0, families={}, specs={}
    )
    if not chain_ok:
        return empty, []
    else:
        pass
    try:
        return _compute_current_strategy_fdr(
            conn,
            protocol_version=protocol_version,
            include_summaries=include_summaries,
            peer_families_map=peer_families_map,
        )
    except ValueError:
        return empty, []


def _safe_all_protocol_strategy_families(
    conn: sqlite3.Connection,
    *,
    chain_ok: bool,
    primary_protocol_version: str = sp.STRATEGY_PROTOCOL_VERSION,
) -> tuple[verify_core.SimesBHFdrResult, list[StrategyFamilyFdrSummaryModel]]:
    """Aggregate family summaries & peer-aware OOS peeks across ALL supported protocols."""
    peer_map, hashes_by_fam, protos_seen = _collect_strategy_family_metadata(conn)
    primary_table, primary_summaries = _safe_current_strategy_fdr(
        conn,
        chain_ok=chain_ok,
        protocol_version=primary_protocol_version,
        include_summaries=True,
        peer_families_map=peer_map,
    )
    if not chain_ok:
        return primary_table, []
    else:
        pass

    by_fam: dict[str, StrategyFamilyFdrSummaryModel] = {
        s.hypothesis_family: s for s in primary_summaries
    }
    other_protos = sorted(
        (p for p in sp.SUPPORTED_STRATEGY_PROTOCOL_VERSIONS if p != primary_protocol_version),
        reverse=True,
    )
    for proto in other_protos:
        if proto not in protos_seen:
            continue
        else:
            pass
        _, proto_summaries = _safe_current_strategy_fdr(
            conn,
            chain_ok=True,
            protocol_version=proto,
            include_summaries=True,
            peer_families_map=peer_map,
        )
        for item in proto_summaries:
            if item.hypothesis_family not in by_fam:
                by_fam[item.hypothesis_family] = item
            else:
                pass

    for fam, sh_set in sorted(hashes_by_fam.items()):
        if fam in by_fam:
            continue
        else:
            pass
        peeks = store.get_strategy_family_combined_oos_peek_count(
            conn,
            fam,
            peer_families=peer_map.get(fam),
        )
        by_fam[fam] = StrategyFamilyFdrSummaryModel(
            hypothesis_family=fam,
            n_specs=len(sh_set),
            simes_p=1.0,
            rank=0,
            bh_threshold=0.0,
            q_value=1.0,
            passed=False,
            oos_peek_count=peeks,
            oos_contaminated=peeks > verify_core.MAX_OOS_PEEKS_UNCONTAMINATED,
            promoted_spec_hash=None,
        )

    merged = sorted(
        by_fam.values(),
        key=lambda item: (item.rank == 0, item.rank, item.hypothesis_family),
    )
    return primary_table, merged


def _finite_number(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    else:
        fval = float(val)
        return fval if math.isfinite(fval) else None


def _report_needs_stage_b_hydration(rep: dict[str, Any] | None) -> bool:
    if not isinstance(rep, dict) or not rep:
        return False
    else:
        pass
    bench = rep.get("dev_benchmark") if isinstance(rep.get("dev_benchmark"), dict) else {}
    has_mdd = _finite_number(rep.get("mdd_strat_dev_stage_b_frac")) is not None
    has_cagr_a = (
        _finite_number(rep.get("cagr_a_stage_b_pct")) is not None
        or _finite_number(bench.get("cagr_a_stage_b_pct")) is not None
    )
    has_ulcer_a = (
        _finite_number(rep.get("ulcer_a_stage_b_pct")) is not None
        or _finite_number(bench.get("ulcer_a_stage_b_pct")) is not None
    )
    has_total_sr = _finite_number(rep.get("total_sharpe_stage_b")) is not None
    return not (has_mdd and has_cagr_a and has_ulcer_a and has_total_sr)


def _hydrate_report_with_stage_b(
    rep: dict[str, Any],
    metrics: _DevStageBMetrics,
) -> dict[str, Any]:
    """Return a copy of `rep` with missing Stage B MDD / Bench A / Sharpe fields hydrated."""
    out = dict(rep)
    if (
        _finite_number(out.get("mdd_strat_dev_stage_b_frac")) is None
        and metrics.mdd_strat_dev_stage_b_frac is not None
    ):
        out["mdd_strat_dev_stage_b_frac"] = metrics.mdd_strat_dev_stage_b_frac
    else:
        pass

    raw_bench = out.get("dev_benchmark")
    bench_copy: dict[str, Any] | None = dict(raw_bench) if isinstance(raw_bench, dict) else None
    if metrics.cagr_a_stage_b_pct is not None:
        if _finite_number(out.get("cagr_a_stage_b_pct")) is None:
            out["cagr_a_stage_b_pct"] = metrics.cagr_a_stage_b_pct
        else:
            pass
        if bench_copy is not None and _finite_number(bench_copy.get("cagr_a_stage_b_pct")) is None:
            bench_copy["cagr_a_stage_b_pct"] = metrics.cagr_a_stage_b_pct
        else:
            pass
    else:
        pass
    if metrics.ulcer_a_stage_b_pct is not None:
        if _finite_number(out.get("ulcer_a_stage_b_pct")) is None:
            out["ulcer_a_stage_b_pct"] = metrics.ulcer_a_stage_b_pct
        else:
            pass
        if bench_copy is not None and _finite_number(bench_copy.get("ulcer_a_stage_b_pct")) is None:
            bench_copy["ulcer_a_stage_b_pct"] = metrics.ulcer_a_stage_b_pct
        else:
            pass
    else:
        pass
    if bench_copy is not None:
        out["dev_benchmark"] = bench_copy
    else:
        pass

    if (
        _finite_number(out.get("total_sharpe_stage_b")) is None
        and metrics.total_sharpe_stage_b is not None
    ):
        out["total_sharpe_stage_b"] = round(metrics.total_sharpe_stage_b, 4)
    else:
        pass

    hac_b = out.get("dev_hac_stage_b") if isinstance(out.get("dev_hac_stage_b"), dict) else {}
    existing_ir = _finite_number(out.get("excess_ir_stage_b")) or _finite_number(
        hac_b.get("sr_ann")
    )
    if existing_ir is not None:
        out["excess_ir_stage_b"] = round(existing_ir, 4)
    elif metrics.excess_ir_stage_b is not None:
        out["excess_ir_stage_b"] = round(metrics.excess_ir_stage_b, 4)
    else:
        pass
    return out


def _strategy_row_to_model(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    *,
    fdr_table: verify_core.SimesBHFdrResult,
    chain_ok: bool,
    now: datetime,
    chain_errors: list[str] | None = None,
    summary: bool = False,
    ctx: _StrategyReadContext | None = None,
    db_path: str | None = None,
    db_stamp: memo.Stamp | None = None,
    fdr_tables_by_proto: dict[str, verify_core.SimesBHFdrResult] | None = None,
) -> StrategyRecordModel:
    raw_def_str = str(row["definition_json"])
    definition_obj: dict[str, Any] = json.loads(raw_def_str)
    parsed_spec = sp.parse_strategy_spec_json(raw_def_str)
    spec_hash = str(row["spec_hash"])
    _, data_tier, survivorship_unverified = resolve_universe_tiers_and_survivorship(
        conn, parsed_spec, ctx=ctx
    )

    if ctx is not None and ctx.latest_trials_by_hash is not None:
        latest_trial_row = ctx.latest_trials_by_hash.get(spec_hash)
    else:
        latest_trial_row = store.get_latest_strategy_trial_for_hash(
            conn, spec_hash, protocol_version="active", fallback_any_protocol=True
        )
    latest_proto = str(latest_trial_row["protocol_version"]) if latest_trial_row is not None else ""
    row_proto = (
        latest_proto
        if latest_proto
        in (sp.ACTIVE_WRITE_PROTOCOL_VERSIONS | sp.POOLED_V14_PLUS_PROTOCOL_VERSIONS)
        else sp.STRATEGY_PROTOCOL_VERSION
    )
    latest_trial_model = (
        _try_strategy_trial_row_to_model(latest_trial_row, omit_report=summary)
        if latest_trial_row is not None
        else None
    )
    latest_dsr_out: float | None = None
    dsr_m_total_out: int | None = None
    if latest_trial_row is not None and latest_trial_row["report_json"]:
        try:
            raw_trial_rep = json.loads(str(latest_trial_row["report_json"]))
        except (TypeError, ValueError, json.JSONDecodeError):
            raw_trial_rep = None
        if isinstance(raw_trial_rep, dict):
            dsr_raw = raw_trial_rep.get("dsr")
            if isinstance(dsr_raw, (int, float)) and not isinstance(dsr_raw, bool):
                latest_dsr_out = _finite_number(dsr_raw)
            elif isinstance(dsr_raw, dict):
                latest_dsr_out = _finite_number(dsr_raw.get("dsr"))
                m_raw = dsr_raw.get("n_trials_total")
                if m_raw is None:
                    m_raw = dsr_raw.get("n_trials_lineage")
                else:
                    pass
                if isinstance(m_raw, int) and not isinstance(m_raw, bool) and m_raw >= 0:
                    dsr_m_total_out = m_raw
                else:
                    pass
            else:
                pass
        else:
            pass
    else:
        pass
    if not chain_ok:
        prom_trial = None
    elif ctx is not None and ctx.promotable_trials_by_hash is not None:
        prom_trial = ctx.promotable_trials_by_hash.get(spec_hash)
    else:
        prom_trial = store.find_promotable_strategy_trial(conn, spec_hash=spec_hash)
    promotable_trial_id = int(prom_trial["id"]) if prom_trial is not None else None

    latest_report_obj: dict[str, Any] | None = None
    if not summary and row["latest_report_json"]:
        try:
            cand_rep = json.loads(str(row["latest_report_json"]))
            if isinstance(cand_rep, dict) and not store.exceeds_json_depth(cand_rep):
                latest_report_obj = cand_rep
            else:
                pass
        except json.JSONDecodeError:
            latest_report_obj = None
    else:
        pass

    # Hydrate missing Stage B MDD / Bench A CAGR & Ulcer / Total Sharpe & Excess IR in memory
    # so legacy stored reports never render `MaxDD = —` across overview, directory, combiner, or
    # dual benchmark tables (strictly Dev-only, zero OOS access, zero SQLite mutation).
    trial_rep = latest_trial_model.report if latest_trial_model is not None else None
    need_stage_b = (
        _report_needs_stage_b_hydration(trial_rep)
        or _report_needs_stage_b_hydration(latest_report_obj)
        or (summary and (latest_trial_row is not None or bool(row["latest_report_json"])))
    )
    stage_b_metrics: _DevStageBMetrics | None = None
    if need_stage_b:
        dev_end_hint: str | None = None
        if isinstance(trial_rep, dict) and isinstance(trial_rep.get("dev_end"), str):
            dev_end_hint = str(trial_rep["dev_end"])
        elif isinstance(latest_report_obj, dict) and isinstance(
            latest_report_obj.get("dev_end"), str
        ):
            dev_end_hint = str(latest_report_obj["dev_end"])
        elif latest_trial_row is not None and latest_trial_row["dev_end"] is not None:
            dev_end_hint = str(latest_trial_row["dev_end"])
        else:
            pass
        stage_b_metrics = _cached_dev_stage_b_metrics(
            conn,
            parsed_spec,
            spec_hash=spec_hash,
            dev_end_hint=dev_end_hint,
            ctx=ctx,
            db_path=db_path,
            db_stamp=db_stamp,
        )
        if stage_b_metrics is not None:
            if latest_trial_model is not None and latest_trial_model.report:
                latest_trial_model = latest_trial_model.model_copy(
                    update={
                        "report": _hydrate_report_with_stage_b(
                            latest_trial_model.report, stage_b_metrics
                        )
                    }
                )
            else:
                pass
            if latest_report_obj is not None and latest_report_obj:
                latest_report_obj = _hydrate_report_with_stage_b(latest_report_obj, stage_b_metrics)
            else:
                pass
        else:
            pass
    else:
        pass

    prim_rep: dict[str, Any] | None = (
        latest_trial_model.report
        if (latest_trial_model is not None and latest_trial_model.report)
        else latest_report_obj
    )
    raw_mdd_frac = (
        _finite_number(prim_rep.get("mdd_strat_dev_stage_b_frac"))
        if isinstance(prim_rep, dict)
        else None
    )
    if raw_mdd_frac is None and isinstance(latest_report_obj, dict):
        raw_mdd_frac = _finite_number(latest_report_obj.get("mdd_strat_dev_stage_b_frac"))
    else:
        pass
    if raw_mdd_frac is None and stage_b_metrics is not None:
        raw_mdd_frac = stage_b_metrics.mdd_strat_dev_stage_b_frac
    else:
        pass
    max_dd_pct_out = round(abs(raw_mdd_frac) * 100.0, 2) if raw_mdd_frac is not None else None

    raw_total_sr = (
        _finite_number(prim_rep.get("total_sharpe_stage_b")) if isinstance(prim_rep, dict) else None
    )
    if raw_total_sr is None and stage_b_metrics is not None:
        raw_total_sr = stage_b_metrics.total_sharpe_stage_b
    else:
        pass
    total_sharpe_out = round(raw_total_sr, 4) if raw_total_sr is not None else None

    prim_hac_b = (
        prim_rep.get("dev_hac_stage_b")
        if isinstance(prim_rep, dict) and isinstance(prim_rep.get("dev_hac_stage_b"), dict)
        else {}
    )
    raw_excess_ir = (
        _finite_number(prim_rep.get("excess_ir_stage_b")) if isinstance(prim_rep, dict) else None
    )
    if raw_excess_ir is None:
        raw_excess_ir = _finite_number(prim_hac_b.get("sr_ann"))
    else:
        pass
    if raw_excess_ir is None and stage_b_metrics is not None:
        raw_excess_ir = stage_b_metrics.excess_ir_stage_b
    else:
        pass
    excess_ir_out = round(raw_excess_ir, 4) if raw_excess_ir is not None else None

    # Derive hypothesis_family and promote eligibility safely without failing list endpoints.
    hypothesis_family: str | None = None
    promote_eligible = False
    promote_block_code: str | None = None
    promote_block_reason: str | None = None
    promote_recheck_after: str | None = None
    lineage_peeks_used = 0
    verified_chain_arg: tuple[bool, list[str]] | None = (
        (chain_ok, chain_errors) if chain_errors is not None else None
    )

    try:
        if ctx is not None:
            wm_id = ctx.get_event_watermark_id(conn)
        else:
            tail = conn.execute("SELECT id FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
            wm_id = int(tail["id"]) if tail is not None else 0
        _, resolved_refs, missing_ev = store.extract_and_resolve_spec_event_refs(
            conn, raw_def_str, watermark_id=wm_id
        )
        if not missing_ev:
            hypothesis_family = store._derive_expected_family_from_resolved_refs(
                parsed_spec, resolved_refs, protocol_version=row_proto
            )
            try:
                _, dev_fp, latest_common, sim_dev_hash = _cached_dev_fingerprint(
                    conn,
                    parsed_spec,
                    spec_hash=spec_hash,
                    wm_id=wm_id,
                    ctx=ctx,
                    db_path=db_path,
                    db_stamp=db_stamp,
                )
                current_as_of = latest_common or now.date().isoformat()
                accepted_sim_fps = tuple(fp for fp in (dev_fp, sim_dev_hash) if fp)
                elig = store.evaluate_strategy_promote_eligibility(
                    conn,
                    engine_version=sp.engine_version_for_spec(parsed_spec),
                    protocol_version=row_proto,
                    spec_hash=spec_hash,
                    spec_json=raw_def_str,
                    hypothesis_family=hypothesis_family,
                    data_fingerprint=dev_fp,
                    as_of=current_as_of,
                    data_tier=data_tier,
                    survivorship_unverified=survivorship_unverified,
                    verified_chain=verified_chain_arg,
                    strategy_id=int(row["id"]),
                    accepted_sim_data_fingerprints=accepted_sim_fps,
                )
                promote_eligible = elig.eligible
                promote_block_code = elig.block_code
                promote_block_reason = elig.block_reason
                promote_recheck_after = elig.recheck_after
                lineage_peeks_used = elig.lineage_peeks_before
            except (ValueError, sp.StrategySpecError) as exc:
                promote_eligible = False
                promote_block_code = "insufficient_dev_data"
                promote_block_reason = f"当前库内 Dev 区间行情/数据未齐：{exc}"
                _, _, ev_peeks_fallback, _ = store._recompute_event_lineage_at_watermark(
                    conn, resolved_refs, wm_id
                )
                lineage_peeks_used = (
                    store.get_strategy_family_oos_peek_count(
                        conn,
                        hypothesis_family,
                        peer_families=store._equivalent_strategy_families(
                            parsed_spec, resolved_refs
                        ),
                        spec_hash=spec_hash,
                    )
                    + ev_peeks_fallback
                )
        else:
            promote_eligible = False
            promote_block_code = "upstream_event_unverified_or_drifted"
            promote_block_reason = f"引用事件缺少账本记录：{', '.join(sorted(set(missing_ev)))}"
    except (ValueError, sp.StrategySpecError) as exc:
        promote_eligible = False
        promote_block_code = "spec_invalid"
        promote_block_reason = str(exc)

    live_fdr_passed: bool | None = None
    live_fdr_q: float | None = None
    if chain_ok:
        if row_proto == sp.STRATEGY_PROTOCOL_VERSION:
            eff_fdr_table = fdr_table
        elif fdr_tables_by_proto is not None and row_proto in fdr_tables_by_proto:
            eff_fdr_table = fdr_tables_by_proto[row_proto]
        else:
            eff_fdr_table, _ = _safe_current_strategy_fdr(
                conn,
                chain_ok=True,
                protocol_version=row_proto,
                include_summaries=False,
            )
            if fdr_tables_by_proto is not None:
                fdr_tables_by_proto[row_proto] = eff_fdr_table
            else:
                pass
        spec_fdr = eff_fdr_table.specs.get(spec_hash)
        if spec_fdr is not None:
            live_fdr_passed = spec_fdr.passed
            fam_fdr = eff_fdr_table.families.get(spec_fdr.hypothesis_family)
            live_fdr_q = fam_fdr.q_value if fam_fdr is not None else spec_fdr.within_family_q
        else:
            pass
    else:
        pass

    return StrategyRecordModel(
        id=int(row["id"]),
        key=str(row["key"]),
        version=int(row["version"]),
        spec_hash=spec_hash,
        status=row["status"],
        definition=definition_obj,
        objective_enum=parsed_spec.objective_enum,
        return_basis=parsed_spec.return_basis,
        data_tier=data_tier,
        survivorship_unverified=survivorship_unverified,
        hypothesis_family=hypothesis_family,
        promotable_trial_id=promotable_trial_id,
        latest_trial=latest_trial_model,
        latest_report=latest_report_obj,
        live_fdr_passed=live_fdr_passed,
        live_fdr_q=live_fdr_q,
        lineage_peeks_used=lineage_peeks_used,
        oos_peeks_remaining=max(0, verify_core.MAX_OOS_PEEKS_UNCONTAMINATED - lineage_peeks_used),
        promote_eligible=promote_eligible,
        promote_block_code=promote_block_code,
        promote_block_reason=promote_block_reason,
        promote_recheck_after=promote_recheck_after,
        max_dd_pct=max_dd_pct_out,
        total_sharpe_b=total_sharpe_out,
        excess_ir_b=excess_ir_out,
        latest_dsr=latest_dsr_out,
        dsr_m_total_registered=dsr_m_total_out,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _build_list_strategies(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    clean_key: str | None,
    status: StrategyStatus | None,
    include_archived: bool,
    limit: int,
    summary: bool = False,
) -> StrategyListResponse:
    chain_valid, chain_errors = store.verify_strategy_trial_chain(conn)
    fdr_table, _ = _safe_current_strategy_fdr(conn, chain_ok=chain_valid, include_summaries=False)
    rows = store.list_strategies(
        conn,
        key=clean_key,
        status=status,
        include_archived=include_archived,
        limit=limit,
    )
    ctx = _StrategyReadContext()
    db_path = memo._db_file(conn)
    db_stamp = memo._stamp(conn, db_path) if db_path else None
    wm_id = ctx.get_event_watermark_id(conn)
    if rows:
        ctx.preload_strategy_trials(
            conn,
            [str(r["spec_hash"]) for r in rows],
            chain_ok=chain_valid,
        )
        syms_to_preload: list[str] = []
        need_divs = False
        need_us3m = False
        with _DEV_FP_CACHE_LOCK:
            cached_keys = set(_DEV_FP_CACHE.keys()) if (db_path and db_stamp is not None) else set()
        with _DEV_STAGE_B_CACHE_LOCK:
            cached_stage_b_hashes = (
                {k[2] for k in _DEV_STAGE_B_CACHE if k[0] == db_path and k[1] == db_stamp}
                if (db_path and db_stamp is not None)
                else set()
            )
        for r in rows:
            try:
                ps = sp.parse_strategy_spec_json(str(r["definition_json"]))
            except (ValueError, sp.StrategySpecError):
                continue
            for u_sym in ps.universe.symbols:
                syms_to_preload.append(u_sym)
            sh = str(r["spec_hash"])
            is_cached = (
                db_path
                and db_stamp is not None
                and (db_path, db_stamp, sh, wm_id) in cached_keys
                and sh in cached_stage_b_hashes
            )
            if not is_cached:
                syms_to_preload.extend(sp.referenced_symbols(ps))
                if ps.return_basis == "total_return":
                    need_divs = True
                else:
                    pass
                if ps.execution.cash_yield == "US3M":
                    need_us3m = True
                else:
                    pass
            else:
                pass
        if syms_to_preload or need_us3m:
            ctx.preload_symbols(
                conn,
                syms_to_preload,
                need_dividends=need_divs,
                need_us3m=need_us3m,
            )
        else:
            pass
    else:
        pass
    fdr_tables_by_proto: dict[str, verify_core.SimesBHFdrResult] = {
        sp.STRATEGY_PROTOCOL_VERSION: fdr_table
    }
    items = [
        _strategy_row_to_model(
            conn,
            r,
            fdr_table=fdr_table,
            chain_ok=chain_valid,
            chain_errors=chain_errors,
            summary=summary,
            now=now,
            ctx=ctx,
            db_path=db_path,
            db_stamp=db_stamp,
            fdr_tables_by_proto=fdr_tables_by_proto,
        )
        for r in rows
    ]
    return StrategyListResponse(
        engine_version=sp.STRATEGY_VERSION,
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        oos_start=verify_core.FINAL_OOS_START,
        chain_valid=chain_valid,
        chain_errors=chain_errors,
        fdr_m_families=fdr_table.m_families,
        fdr_passing_families=fdr_table.passing_families,
        items=items,
    )


def _build_get_strategy(
    conn: sqlite3.Connection,
    strategy_id: int,
    now: datetime,
) -> StrategyRecordModel:
    row = store.get_strategy(conn, strategy_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
    else:
        pass
    chain_ok, chain_errs = store.verify_strategy_trial_chain(conn)
    fdr_table, _ = _safe_current_strategy_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    ctx = _StrategyReadContext()
    db_path = memo._db_file(conn)
    db_stamp = memo._stamp(conn, db_path) if db_path else None
    return _strategy_row_to_model(
        conn,
        row,
        fdr_table=fdr_table,
        chain_ok=chain_ok,
        chain_errors=chain_errs,
        now=now,
        ctx=ctx,
        db_path=db_path,
        db_stamp=db_stamp,
        fdr_tables_by_proto={sp.STRATEGY_PROTOCOL_VERSION: fdr_table},
    )
