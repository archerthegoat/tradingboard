"""Event trial hydration, FDR/promote eligibility, prompt evaluation, and list/get builders."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from fastapi import HTTPException

from app.data import store
from app.domain import events as ev
from app.domain import events_validation as ev_val
from app.screens import memo
from app.screens._events_inputs import (
    EventInputs,
    _collect_needed_readings,
    catalog_items,
    catalog_keys,
    load_event_inputs,
)
from app.screens._events_models import (
    EventOosSnapshotModel,
    EventPrompt,
    EventRecordModel,
    EventsListResponse,
    EventTrialFamilySummary,
    EventTrialModel,
    LegacyTrialSummaryModel,
)
from app.universe import (
    EVENT_TARGET_SYMBOLS,
)


def _normalize_v2_report_dict(raw: Any) -> Any:
    """Hydrate flat top-level `same_sign_*` & `dev_*`/`oos_*` keys from nested v2 report dicts.

    Older stored `event_trials.report_json` / `events.report` payloads serialized only nested
    `same_sign: {count, required, rate}`, `dev_range`, and `oos_range`, causing clients reading
    top-level `same_sign_count` / `same_sign_rate` to fall back to `0`. This read-side normalizer
    preserves every nested key while populating the flat aliases in memory (zero DB mutation).
    """
    if not isinstance(raw, Mapping):
        return raw
    else:
        pass
    out: dict[str, Any] = dict(raw)
    nested_v2 = out.get("protocol_v2")
    if isinstance(nested_v2, Mapping):
        out["protocol_v2"] = _normalize_v2_report_dict(nested_v2)
    else:
        pass

    ss = out.get("same_sign")
    if isinstance(ss, Mapping):
        if out.get("same_sign_count") is None and isinstance(ss.get("count"), (int, float)):
            if not isinstance(ss.get("count"), bool):
                out["same_sign_count"] = int(ss["count"])
            else:
                pass
        else:
            pass
        if out.get("same_sign_required") is None and isinstance(ss.get("required"), (int, float)):
            if not isinstance(ss.get("required"), bool):
                out["same_sign_required"] = int(ss["required"])
            else:
                pass
        else:
            pass
        if out.get("same_sign_rate") is None and isinstance(ss.get("rate"), (int, float)):
            if not isinstance(ss.get("rate"), bool):
                out["same_sign_rate"] = float(ss["rate"])
            else:
                pass
        else:
            pass
    elif out.get("same_sign_count") is None and isinstance(out.get("dev_onset_excess_pp"), list):
        xs = [
            float(x)
            for x in out["dev_onset_excess_pp"]
            if isinstance(x, (int, float)) and not isinstance(x, bool)
        ]
        cnt = sum(1 for x in xs if x > 0.0)
        out["same_sign_count"] = cnt
        if out.get("same_sign_rate") is None:
            out["same_sign_rate"] = round(cnt / len(xs), 4) if xs else None
        else:
            pass
    else:
        pass

    dev_r = out.get("dev_range")
    if isinstance(dev_r, Mapping):
        if out.get("dev_start") is None and isinstance(dev_r.get("start"), str):
            out["dev_start"] = dev_r["start"]
        else:
            pass
        if out.get("dev_end") is None and isinstance(dev_r.get("end"), str):
            out["dev_end"] = dev_r["end"]
        else:
            pass
        if out.get("dev_purge_end") is None and isinstance(dev_r.get("purge_end"), str):
            out["dev_purge_end"] = dev_r["purge_end"]
        else:
            pass
    else:
        pass

    oos_r = out.get("oos_range")
    if isinstance(oos_r, Mapping):
        if out.get("oos_start") is None and isinstance(oos_r.get("start"), str):
            out["oos_start"] = oos_r["start"]
        else:
            pass
        if out.get("oos_end") is None and isinstance(oos_r.get("end"), str):
            out["oos_end"] = oos_r["end"]
        else:
            pass
    else:
        pass
    return out


def _trial_row_to_model(row: sqlite3.Row) -> EventTrialModel:
    return EventTrialModel(
        id=int(row["id"]),
        created_at=str(row["created_at"]),
        events_version=str(row["events_version"]),
        spec_hash=str(row["spec_hash"]),
        hypothesis_family=str(row["hypothesis_family"]),
        mode=row["mode"],
        actor=row["actor"],
        actor_id=str(row["actor_id"]) if row["actor_id"] is not None else None,
        event_id=int(row["event_id"]) if row["event_id"] is not None else None,
        data_fingerprint=str(row["data_fingerprint"]),
        dev_start=str(row["dev_start"]) if row["dev_start"] is not None else None,
        dev_end=str(row["dev_end"]) if row["dev_end"] is not None else None,
        oos_start=str(row["oos_start"]),
        oos_end=str(row["oos_end"]) if row["oos_end"] is not None else None,
        primary_horizon=int(row["primary_horizon"]),
        direction=int(row["direction"]),
        n_episodes_dev=int(row["n_episodes_dev"]) if row["n_episodes_dev"] is not None else None,
        n_episodes_oos=int(row["n_episodes_oos"]) if row["n_episodes_oos"] is not None else None,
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
        report=_normalize_v2_report_dict(json.loads(row["report_json"])),
        prev_row_hash=str(row["prev_row_hash"]) if row["prev_row_hash"] is not None else None,
        row_hash=str(row["row_hash"]),
    )


def _try_trial_row_to_model(row: sqlite3.Row) -> EventTrialModel | None:
    """Safely deserialize and verify JSON-depth bounds without crashing read endpoints."""
    try:
        model = _trial_row_to_model(row)
        if store.exceeds_json_depth(model.report):
            return None
        else:
            pass
        return model
    except (ValueError, TypeError, RecursionError, json.JSONDecodeError, KeyError):
        return None


@dataclass(frozen=True)
class _EventTrialBatchIndex:
    """One-pass in-memory index over `event_trials` and cross-table strategy peeks."""

    family_by_hash: dict[str, str]
    current_trials_by_hash: dict[str, list[sqlite3.Row]]
    latest_legacy_by_hash: dict[str, sqlite3.Row]
    promotable_by_hash: dict[str, sqlite3.Row]
    family_ev_peeks: dict[str, int]
    family_strat_peeks: dict[str, int]
    family_promoted_hash: dict[str, str]

    @classmethod
    def load(cls, conn: sqlite3.Connection) -> _EventTrialBatchIndex:
        family_by_hash: dict[str, str] = {}
        current_trials_by_hash: dict[str, list[sqlite3.Row]] = {}
        latest_legacy_by_hash: dict[str, sqlite3.Row] = {}
        promotable_by_hash: dict[str, sqlite3.Row] = {}
        family_ev_peeks: dict[str, int] = {}
        family_promoted_hash: dict[str, str] = {}

        rows = conn.execute("SELECT * FROM event_trials ORDER BY id ASC").fetchall()
        for r in rows:
            raw_sh = r["spec_hash"]
            raw_fam = r["hypothesis_family"]
            raw_ver = r["events_version"]
            raw_verdict = r["verdict"]
            if (
                not isinstance(raw_sh, str)
                or not isinstance(raw_fam, str)
                or not isinstance(raw_ver, str)
                or not isinstance(raw_verdict, str)
            ):
                continue
            else:
                pass
            sh = raw_sh
            fam = raw_fam
            ver = raw_ver
            verdict = raw_verdict
            raw_peeks = r["oos_peek_count"]
            if isinstance(raw_peeks, int) and not isinstance(raw_peeks, bool):
                peeks = raw_peeks
            else:
                peeks = 0

            if sh not in family_by_hash:
                family_by_hash[sh] = fam
            else:
                pass
            prev_peeks = family_ev_peeks.get(fam, 0)
            if peeks > prev_peeks:
                family_ev_peeks[fam] = peeks
            else:
                pass

            if ver == ev.EVENTS_VERSION:
                current_trials_by_hash.setdefault(sh, []).append(r)
                if verdict == "promotable":
                    promotable_by_hash[sh] = r
                    if fam not in family_promoted_hash:
                        family_promoted_hash[fam] = sh
                    else:
                        pass
                else:
                    pass
            else:
                latest_legacy_by_hash[sh] = r

        family_strat_peeks: dict[str, int] = {}
        try:
            st_rows = conn.execute(
                "SELECT lineage_json FROM strategy_trials "
                "WHERE mode = 'promote_check' AND dev_pass = 1 AND fdr_pass = 1"
            ).fetchall()
        except sqlite3.OperationalError:
            st_rows = []
        for sr in st_rows:
            raw = sr["lineage_json"]
            if not isinstance(raw, str):
                continue
            else:
                pass
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            else:
                pass
            ev_fams = obj.get("event_families")
            if not isinstance(ev_fams, list):
                continue
            else:
                pass
            seen_in_row: set[str] = set()
            for item in ev_fams:
                if isinstance(item, dict):
                    ef_name = str(item.get("hypothesis_family", ""))
                    if ef_name and ef_name not in seen_in_row:
                        seen_in_row.add(ef_name)
                        family_strat_peeks[ef_name] = family_strat_peeks.get(ef_name, 0) + 1
                    else:
                        pass
                else:
                    pass

        return cls(
            family_by_hash=family_by_hash,
            current_trials_by_hash=current_trials_by_hash,
            latest_legacy_by_hash=latest_legacy_by_hash,
            promotable_by_hash=promotable_by_hash,
            family_ev_peeks=family_ev_peeks,
            family_strat_peeks=family_strat_peeks,
            family_promoted_hash=family_promoted_hash,
        )

    def combined_family_peeks(self, hypothesis_family: str) -> int:
        fam = hypothesis_family.strip()
        if not fam:
            return 0
        else:
            return self.family_ev_peeks.get(fam, 0) + self.family_strat_peeks.get(fam, 0)


def _compute_current_fdr(
    conn: sqlite3.Connection,
    *,
    include_summaries: bool = True,
    trial_index: _EventTrialBatchIndex | None = None,
) -> tuple[ev_val.SimesBHFdrResult, list[EventTrialFamilySummary]]:
    rows = store.list_fdr_registered_trials(conn, events_version=ev.EVENTS_VERSION)
    fdr_inputs = [
        ev_val.FdrTrialInput(
            spec_hash=str(r["spec_hash"]),
            hypothesis_family=str(r["hypothesis_family"]),
            p_value=float(r["p_value"]),
            is_first_for_hash=bool(r["is_first_for_hash"]),
        )
        for r in rows
    ]
    table = ev_val.evaluate_simes_bh_fdr(fdr_inputs, alpha=ev_val.FDR_ALPHA)
    if not include_summaries:
        return table, []
    else:
        pass
    summaries: list[EventTrialFamilySummary] = []
    for fam_res in sorted(
        table.families.values(), key=lambda item: (item.rank, item.hypothesis_family)
    ):
        if trial_index is not None:
            peeks = trial_index.combined_family_peeks(fam_res.hypothesis_family)
            promoted_hash = trial_index.family_promoted_hash.get(fam_res.hypothesis_family)
        else:
            peeks = store.get_family_oos_peek_count(
                conn, fam_res.hypothesis_family
            ) + store.count_strategy_lineage_peeks_for_event_family(conn, fam_res.hypothesis_family)
            promoted_hash = store.get_promoted_spec_in_family(
                conn, fam_res.hypothesis_family, events_version=ev.EVENTS_VERSION
            )
        summaries.append(
            EventTrialFamilySummary(
                hypothesis_family=fam_res.hypothesis_family,
                n_specs=fam_res.n_specs,
                simes_p=round(fam_res.simes_p, 6),
                rank=fam_res.rank,
                bh_threshold=round(fam_res.bh_threshold, 6),
                q_value=round(fam_res.q_value, 6),
                passed=fam_res.passed,
                oos_peek_count=peeks,
                oos_contaminated=peeks > ev_val.MAX_OOS_PEEKS_UNCONTAMINATED,
                promoted_spec_hash=promoted_hash,
            )
        )
    return table, summaries


def _safe_current_fdr(
    conn: sqlite3.Connection,
    *,
    chain_ok: bool,
    include_summaries: bool = True,
    trial_index: _EventTrialBatchIndex | None = None,
) -> tuple[ev_val.SimesBHFdrResult, list[EventTrialFamilySummary]]:
    """Compute live FDR table only when chain is intact; fail gracefully on corrupted read."""
    empty = ev_val.SimesBHFdrResult(
        alpha=ev_val.FDR_ALPHA, m_families=0, passing_families=0, families={}, specs={}
    )
    if not chain_ok:
        return empty, []
    else:
        pass
    try:
        return _compute_current_fdr(
            conn, include_summaries=include_summaries, trial_index=trial_index
        )
    except ValueError:
        return empty, []


def _dev_cutoff_date() -> str:
    return (date.fromisoformat(ev.FINAL_OOS_START) - timedelta(days=1)).isoformat()


def _is_published_legacy_v11(row: sqlite3.Row) -> bool:
    if str(row["status"]) != "published":
        return False
    else:
        pass
    raw_report = row["report"]
    if not raw_report:
        return False
    else:
        pass
    try:
        report = json.loads(raw_report)
    except json.JSONDecodeError:
        return False
    return (
        isinstance(report, dict)
        and report.get("events_version") == "v1.1"
        and _gate_is_valid(report)
    )


def _legacy_trial_to_summary(row: sqlite3.Row) -> LegacyTrialSummaryModel | None:
    """Build a read-only summary from an earlier protocol-version ledger row (e.g. v2.0)."""
    try:
        rep = json.loads(row["report_json"]) if row["report_json"] else {}
    except json.JSONDecodeError:
        rep = {}
    reasons: list[str] = []
    if isinstance(rep, dict) and isinstance(rep.get("failure_reasons"), list):
        reasons = [str(x) for x in rep["failure_reasons"] if isinstance(x, str)]
    else:
        pass
    return LegacyTrialSummaryModel(
        events_version=str(row["events_version"]),
        trial_id=int(row["id"]),
        hypothesis_family=str(row["hypothesis_family"]),
        verdict=str(row["verdict"]),
        n_episodes_dev=int(row["n_episodes_dev"]) if row["n_episodes_dev"] is not None else None,
        p_value=float(row["p_value"]) if row["p_value"] is not None else None,
        failure_reasons=reasons,
    )


def _parse_trial_report_dict(row: sqlite3.Row) -> dict[str, Any]:
    raw = row["report_json"]
    if not raw:
        return {}
    else:
        pass
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if isinstance(parsed, dict):
        return parsed
    else:
        return {}


def _compute_insufficient_recheck_date(hash_trials: Sequence[sqlite3.Row]) -> str | None:
    """Compute fixed pre-committed re-check date anchored to the first `insufficient_oos` trial."""
    insuff_rows = [
        r
        for r in hash_trials
        if str(r["mode"]) == "promote_check" and str(r["verdict"]) == "insufficient_oos"
    ]
    if not insuff_rows:
        return None
    else:
        pass
    first_row = insuff_rows[0]
    first_oos_end = (
        str(first_row["oos_end"])[:10]
        if first_row["oos_end"] is not None and str(first_row["oos_end"]).strip()
        else str(first_row["created_at"])[:10]
    )
    return ev_val.compute_insufficient_oos_recheck_after(first_oos_end, len(insuff_rows))


def _extract_uncontaminated_oos_snapshot(
    hash_trials: Sequence[sqlite3.Row],
) -> EventOosSnapshotModel | None:
    """Extract frozen OOS snapshot strictly from an uncontaminated `promote_check` ledger row.

    Never reads live post-freeze data and strictly returns `None` for contaminated trials.
    """
    recheck_after = _compute_insufficient_recheck_date(hash_trials)
    for r in reversed(hash_trials):
        if str(r["mode"]) != "promote_check":
            continue
        else:
            pass
        verdict = str(r["verdict"])
        if verdict not in ("promotable", "insufficient_oos", "fail_oos"):
            continue
        else:
            pass
        rep = _parse_trial_report_dict(r)
        oos = rep.get("oos")
        if not isinstance(oos, dict) or oos.get("oos_contaminated") is not False:
            return None
        else:
            pass
        onset_dates_raw = oos.get("onset_dates")
        onset_excess_raw = oos.get("onset_excess_pp")
        onset_dates = (
            [str(d) for d in onset_dates_raw if isinstance(d, str)]
            if isinstance(onset_dates_raw, list)
            else []
        )
        onset_excess = (
            [float(x) for x in onset_excess_raw if isinstance(x, (int, float))]
            if isinstance(onset_excess_raw, list)
            else []
        )
        return EventOosSnapshotModel(
            trial_id=int(r["id"]),
            verdict=verdict,  # type: ignore[arg-type]
            oos_start=str(oos.get("oos_start") or r["oos_start"]),
            oos_end=str(oos["oos_end"]) if isinstance(oos.get("oos_end"), str) else None,
            evaluable_days=int(oos.get("evaluable_days") or 0),
            n_episodes=int(oos.get("n_episodes") or 0),
            mean_excess_pp=(
                float(oos["mean_excess_pp"])
                if isinstance(oos.get("mean_excess_pp"), (int, float))
                else None
            ),
            median_excess_pp=(
                float(oos["median_excess_pp"])
                if isinstance(oos.get("median_excess_pp"), (int, float))
                else None
            ),
            win_rate=(
                float(oos["win_rate"]) if isinstance(oos.get("win_rate"), (int, float)) else None
            ),
            onset_dates=onset_dates,
            onset_excess_pp=onset_excess,
            oos_peek_count=int(oos.get("oos_peek_count") or r["oos_peek_count"] or 0),
            recheck_after=recheck_after if verdict == "insufficient_oos" else None,
        )
    return None


def _evaluate_promote_eligibility(
    conn: sqlite3.Connection,
    *,
    spec_hash: str,
    hypothesis_family: str | None,
    hash_trials: Sequence[sqlite3.Row],
    chain_ok: bool,
    refs_ok: bool = True,
    current_as_of: str | None,
    current_fingerprint: str | None = None,
    trial_index: _EventTrialBatchIndex | None = None,
) -> tuple[bool, str | None, str | None, int]:
    """Evaluate all 4 server-side `promote_check` hard guards.

    Returns `(eligible, block_reason, recheck_after, family_oos_peek_count)`.
    """
    fam = hypothesis_family.strip() if hypothesis_family and hypothesis_family.strip() else None
    if fam is None:
        prior_peeks = 0
    elif trial_index is not None:
        prior_peeks = trial_index.combined_family_peeks(fam)
    else:
        ev_peeks = store.get_family_oos_peek_count(conn, fam)
        strat_lineage_peeks = store.count_strategy_lineage_peeks_for_event_family(conn, fam)
        prior_peeks = ev_peeks + strat_lineage_peeks
    recheck_after = _compute_insufficient_recheck_date(hash_trials)

    if not chain_ok:
        return False, "试验账本哈希链异常，已阻断晋升检验", recheck_after, prior_peeks
    elif not refs_ok:
        return (
            False,
            (
                "引用的子事件版本已更新，请先基于最新子事件重新运行 "
                f"{ev.EVENTS_VERSION} 探索试验（explore → pass_dev）"
            ),
            None,
            prior_peeks,
        )
    else:
        pass

    if fam is not None:
        if trial_index is not None:
            promoted_hash = trial_index.family_promoted_hash.get(fam)
        else:
            promoted_hash = store.get_promoted_spec_in_family(
                conn, fam, events_version=ev.EVENTS_VERSION
            )
        if promoted_hash is not None and promoted_hash != spec_hash:
            return (
                False,
                (
                    f"假设族「{fam}」已存在晋升通过规格 {promoted_hash[:12]}，"
                    "按 Protocol v2 每族最多晋升 1 个规格"
                ),
                recheck_after,
                prior_peeks,
            )
        else:
            pass
    else:
        pass

    # Guard 1: Latest v2.1 `explore` trial must be `pass_dev` (and match exact `data_fingerprint`).
    explores = [r for r in hash_trials if str(r["mode"]) == "explore"]
    latest_explore = explores[-1] if explores else None
    if latest_explore is None or str(latest_explore["verdict"]) != "pass_dev":
        return (
            False,
            f"必须先通过 {ev.EVENTS_VERSION} 探索试验（explore → pass_dev）后才允许执行晋升检验",
            recheck_after,
            prior_peeks,
        )
    else:
        pass
    if current_fingerprint is not None:
        if str(latest_explore["data_fingerprint"]) != current_fingerprint:
            return (
                False,
                (
                    "Dev 区间底层数据指纹已变化，请先重新运行探索试验（explore）"
                    "确认当前数据仍通过 Dev 后再执行晋升检验"
                ),
                recheck_after,
                prior_peeks,
            )
        else:
            pass
    else:
        pass

    # Guard 2: Final OOS verdict lock (promotable or uncontaminated fail_oos cannot re-promote).
    for r in hash_trials:
        if str(r["mode"]) != "promote_check":
            continue
        else:
            pass
        v = str(r["verdict"])
        if v == "promotable":
            return (
                False,
                f"该规格已在 {ev.EVENTS_VERSION} 通过晋升检验（promotable），无需重复消耗 OOS 额度",
                None,
                prior_peeks,
            )
        elif v == "fail_oos":
            rep = _parse_trial_report_dict(r)
            oos_obj = rep.get("oos")
            if isinstance(oos_obj, dict) and oos_obj.get("oos_contaminated") is False:
                return (
                    False,
                    "该规格已在封存 OOS 验证中失败（fail_oos），按 Protocol v2 禁止重复晋升检验",
                    None,
                    prior_peeks,
                )
            else:
                pass
        else:
            pass

    # Guard 4 checked before Guard 3 so exhausted families show cap error rather than a future date.
    if prior_peeks >= ev_val.MAX_OOS_PEEKS_UNCONTAMINATED:
        return (
            False,
            (
                f"假设族「{fam}」封存 OOS 查看额度已用尽"
                f"（{prior_peeks}/{ev_val.MAX_OOS_PEEKS_UNCONTAMINATED}），"
                "按 Protocol v2 禁止继续晋升检验"
            ),
            None,
            prior_peeks,
        )
    else:
        pass

    # Guard 3: Fixed pre-committed re-check date for `insufficient_oos` (anchored to first check).
    if recheck_after is not None:
        if current_as_of is None or current_as_of < recheck_after:
            return (
                False,
                (
                    "该规格上次 OOS 样本不足（insufficient_oos），"
                    f"按固定周期锁定期须至 {recheck_after}（含）后方可复检"
                    f"（当前数据截止 {current_as_of or '未知'}）"
                ),
                recheck_after,
                prior_peeks,
            )
        else:
            pass
    else:
        pass

    return True, None, recheck_after, prior_peeks


def _resolve_event_eval_context(
    definition: Mapping[str, Any],
    report: Mapping[str, Any] | None,
    *,
    latest_specs: Mapping[str, ev.EventSpec],
    latest_versions: Mapping[str, int],
    by_kv: Mapping[tuple[str, int], ev.EventSpec],
) -> tuple[ev.EventSpec | None, dict[str, ev.EventSpec], bool, str | None]:
    """Resolve `(parsed_spec, eval_refs, refs_ok, spec_hash)` identically across all endpoints."""
    try:
        parsed_spec = ev.spec_from_dict(definition)
    except ValueError:
        return None, {}, False, None
    if isinstance(report, Mapping):
        refs_ok, pinned_specs, _ = _check_pinned_refs(parsed_spec, report, latest_versions, by_kv)
    else:
        refs_ok, pinned_specs = True, {}
    eval_refs = pinned_specs if (refs_ok and pinned_specs) else dict(latest_specs)
    try:
        spec_hash = ev.compute_spec_hash(parsed_spec, referenced_events=eval_refs)
    except ValueError:
        spec_hash = None
    return parsed_spec, eval_refs, refs_ok, spec_hash


def _row_to_model(
    row: sqlite3.Row,
    *,
    conn: sqlite3.Connection | None = None,
    latest_specs: Mapping[str, ev.EventSpec] | None = None,
    latest_versions: Mapping[str, int] | None = None,
    by_kv: Mapping[tuple[str, int], ev.EventSpec] | None = None,
    fdr_table: ev_val.SimesBHFdrResult | None = None,
    chain_ok: bool = True,
    current_as_of: str | None = None,
    trial_index: _EventTrialBatchIndex | None = None,
) -> EventRecordModel:
    definition = json.loads(row["definition"])
    report = _normalize_v2_report_dict(json.loads(row["report"])) if row["report"] else None
    spec_hash: str | None = None
    protocol_version: str | None = None
    hypothesis_family: str | None = None
    promotable_trial_id: int | None = None
    latest_trial_model: EventTrialModel | None = None
    legacy_trial_summary: LegacyTrialSummaryModel | None = None
    oos_snapshot: EventOosSnapshotModel | None = None
    live_fdr_passed: bool | None = None
    live_fdr_q: float | None = None
    oos_peek_count = 0
    oos_peeks_remaining = ev_val.MAX_OOS_PEEKS_UNCONTAMINATED
    promote_eligible = False
    promote_block_reason: str | None = None
    promote_recheck_after: str | None = None
    fdr_warning: str | None = None
    category: ev.EventCategory = "custom"
    try:
        parsed_for_cat = ev.spec_from_dict(definition)
        category = parsed_for_cat.category or ev.infer_event_category(parsed_for_cat.conditions)
    except ValueError:
        raw_cat = definition.get("category") if isinstance(definition, dict) else None
        if isinstance(raw_cat, str) and raw_cat in ev.VALID_EVENT_CATEGORIES:
            category = raw_cat  # type: ignore[assignment]
        else:
            category = "custom"

    if conn is not None:
        if latest_specs is None or latest_versions is None or by_kv is None:
            l_specs, l_vers, l_by_kv = _latest_specs_and_versions(conn)
        else:
            l_specs, l_vers, l_by_kv = dict(latest_specs), dict(latest_versions), dict(by_kv)
        parsed_spec, _, refs_ok, spec_hash = _resolve_event_eval_context(
            definition,
            report if isinstance(report, Mapping) else None,
            latest_specs=l_specs,
            latest_versions=l_vers,
            by_kv=l_by_kv,
        )

        if spec_hash is not None:
            if trial_index is not None:
                hypothesis_family = trial_index.family_by_hash.get(spec_hash)
                hash_trials = trial_index.current_trials_by_hash.get(spec_hash, [])
            else:
                hypothesis_family = store.get_spec_hash_family(conn, spec_hash)
                hash_trials = store.list_trials_for_hash(
                    conn, spec_hash, events_version=ev.EVENTS_VERSION
                )
            latest_row = hash_trials[-1] if hash_trials else None
            if latest_row is not None:
                latest_trial_model = _try_trial_row_to_model(latest_row)
                if latest_trial_model is not None and hypothesis_family is None:
                    hypothesis_family = latest_trial_model.hypothesis_family
                else:
                    pass
            else:
                if trial_index is not None:
                    legacy_row = trial_index.latest_legacy_by_hash.get(spec_hash)
                else:
                    legacy_row = store.get_latest_legacy_trial_for_hash(
                        conn, spec_hash, exclude_version=ev.EVENTS_VERSION
                    )
                if legacy_row is not None:
                    legacy_trial_summary = _legacy_trial_to_summary(legacy_row)
                else:
                    pass

            if chain_ok and refs_ok:
                oos_snapshot = _extract_uncontaminated_oos_snapshot(hash_trials)
            else:
                oos_snapshot = None

            if fdr_table is not None:
                spec_fdr = fdr_table.specs.get(spec_hash)
                if spec_fdr is not None:
                    live_fdr_passed = spec_fdr.passed
                    fam_fdr = fdr_table.families.get(spec_fdr.hypothesis_family)
                    live_fdr_q = (
                        fam_fdr.q_value if fam_fdr is not None else spec_fdr.within_family_q
                    )
                else:
                    pass
            else:
                pass

            eff_as_of = current_as_of
            if eff_as_of is None:
                target_sym = (
                    parsed_spec.target_symbol
                    if parsed_spec is not None
                    else ev.DEFAULT_TARGET_SYMBOL
                )
                eff_as_of = store.get_latest_bar_date(
                    conn, target_sym
                ) or store.get_latest_bar_date(conn, ev.DEFAULT_TARGET_SYMBOL)
            else:
                pass

            (
                promote_eligible,
                promote_block_reason,
                promote_recheck_after,
                oos_peek_count,
            ) = _evaluate_promote_eligibility(
                conn,
                spec_hash=spec_hash,
                hypothesis_family=hypothesis_family,
                hash_trials=hash_trials,
                chain_ok=chain_ok,
                refs_ok=refs_ok,
                current_as_of=eff_as_of,
                current_fingerprint=None,
                trial_index=trial_index,
            )
            oos_peeks_remaining = max(0, ev_val.MAX_OOS_PEEKS_UNCONTAMINATED - oos_peek_count)

            if chain_ok and refs_ok:
                if trial_index is not None:
                    prom_row = trial_index.promotable_by_hash.get(spec_hash)
                else:
                    prom_row = store.find_promotable_trial(
                        conn, spec_hash=spec_hash, events_version=ev.EVENTS_VERSION
                    )
            else:
                prom_row = None
            if prom_row is not None:
                promotable_trial_id = int(prom_row["id"])
                hypothesis_family = str(prom_row["hypothesis_family"])
                if fdr_table is not None:
                    spec_fdr = fdr_table.specs.get(spec_hash)
                    if spec_fdr is not None and not spec_fdr.passed:
                        fdr_warning = (
                            f"当前全账本共 {fdr_table.m_families} 个假设族，"
                            f"按最新 BH/BB 门槛（族内选择性 α={spec_fdr.within_family_alpha:.4f}）"
                            f"该规格当前不再通过 FDR（晋升时已冻结通过，仅供参考预警）"
                        )
                    else:
                        pass
                else:
                    pass
            else:
                pass
        else:
            pass
    else:
        pass

    if promotable_trial_id is not None:
        protocol_version = ev.EVENTS_VERSION
    elif isinstance(report, dict) and isinstance(report.get("events_version"), str):
        protocol_version = str(report["events_version"])
    elif latest_trial_model is not None:
        protocol_version = latest_trial_model.events_version
    elif legacy_trial_summary is not None:
        protocol_version = legacy_trial_summary.events_version
    else:
        protocol_version = None

    return EventRecordModel(
        id=int(row["id"]),
        key=str(row["key"]),
        version=int(row["version"]),
        status=row["status"],
        category=category,
        definition=definition,
        report=report,
        updated_at=str(row["updated_at"]),
        spec_hash=spec_hash,
        protocol_version=protocol_version,
        hypothesis_family=hypothesis_family,
        promotable_trial_id=promotable_trial_id,
        latest_trial=latest_trial_model,
        legacy_trial=legacy_trial_summary,
        oos_snapshot=oos_snapshot,
        live_fdr_passed=live_fdr_passed,
        live_fdr_q=live_fdr_q,
        oos_peek_count=oos_peek_count,
        oos_peeks_remaining=oos_peeks_remaining,
        promote_eligible=promote_eligible,
        promote_block_reason=promote_block_reason,
        promote_recheck_after=promote_recheck_after,
        fdr_warning=fdr_warning,
    )


def _latest_specs_and_versions(
    conn: sqlite3.Connection,
) -> tuple[dict[str, ev.EventSpec], dict[str, int], dict[tuple[str, int], ev.EventSpec]]:
    """Return latest specs, latest version numbers, and full `(key, version) -> EventSpec` map."""
    latest_specs: dict[str, ev.EventSpec] = {}
    latest_versions: dict[str, int] = {}
    by_kv: dict[tuple[str, int], ev.EventSpec] = {}
    for row in store.list_events(conn, include_archived=True):
        key = str(row["key"])
        ver = int(row["version"])
        try:
            spec = ev.spec_from_dict(json.loads(row["definition"]))
        except ValueError:
            continue
        by_kv[(key, ver)] = spec
        if key not in latest_specs:
            latest_specs[key] = spec
            latest_versions[key] = ver
        else:
            pass
    return latest_specs, latest_versions, by_kv


def _transitive_ref_versions(
    spec: ev.EventSpec,
    refs: Mapping[str, ev.EventSpec],
    versions: Mapping[str, int],
) -> dict[str, int]:
    """Collect exact versions of all transitively referenced `event_ref` dependencies."""
    pinned: dict[str, int] = {}
    seen: set[str] = {spec.key}
    stack: list[ev.EventSpec] = [spec]
    while stack:
        cur = stack.pop()
        for cond in cur.conditions:
            if cond.kind != "event_ref":
                continue
            else:
                pass
            dep_key = cond.reading
            if dep_key in seen:
                continue
            else:
                pass
            seen.add(dep_key)
            dep_spec = refs.get(dep_key)
            dep_ver = versions.get(dep_key)
            if dep_spec is not None and dep_ver is not None:
                pinned[dep_key] = dep_ver
                stack.append(dep_spec)
            else:
                pass
    return pinned


def _check_pinned_refs(
    spec: ev.EventSpec,
    report: Mapping[str, Any],
    latest_versions: Mapping[str, int],
    by_kv: Mapping[tuple[str, int], ev.EventSpec],
) -> tuple[bool, dict[str, ev.EventSpec], list[str]]:
    """Verify every transitive `event_ref` matches the exact version pinned during backtest."""
    direct_refs = [c.reading for c in spec.conditions if c.kind == "event_ref"]
    raw_pinned = report.get("referenced_event_versions")
    if not direct_refs:
        return True, {}, []
    else:
        pass
    if not isinstance(raw_pinned, Mapping):
        return False, {}, ["回测报告缺少引用子事件的版本绑定记录，须重新回测"]
    else:
        pass

    pinned_specs: dict[str, ev.EventSpec] = {}
    reasons: list[str] = []
    seen: set[str] = {spec.key}
    stack: list[ev.EventSpec] = [spec]
    while stack:
        cur = stack.pop()
        for cond in cur.conditions:
            if cond.kind != "event_ref":
                continue
            else:
                pass
            dep_key = cond.reading
            if dep_key in seen:
                continue
            else:
                pass
            seen.add(dep_key)
            pinned_ver = raw_pinned.get(dep_key)
            if isinstance(pinned_ver, bool) or not isinstance(pinned_ver, int):
                reasons.append(f"引用子事件 {dep_key} 缺少有效版本绑定，须重新回测")
                continue
            else:
                pass
            cur_ver = latest_versions.get(dep_key)
            if cur_ver is None:
                reasons.append(f"引用子事件 {dep_key} 不存在")
                continue
            else:
                pass
            if cur_ver != pinned_ver:
                reasons.append(
                    f"引用子事件 {dep_key} 已更新至 v{cur_ver}（回测基线为 v{pinned_ver}），"
                    "须重新回测后再挂出"
                )
                continue
            else:
                pass
            dep_spec = by_kv.get((dep_key, pinned_ver))
            if dep_spec is None:
                reasons.append(f"引用子事件 {dep_key} v{pinned_ver} 定义缺失")
                continue
            else:
                pass
            pinned_specs[dep_key] = dep_spec
            stack.append(dep_spec)
    return len(reasons) == 0, pinned_specs, reasons


def _gate_is_valid(report: Any) -> bool:
    if not isinstance(report, dict):
        return False
    else:
        pass
    gate = report.get("gate")
    if not isinstance(gate, dict):
        return False
    else:
        pass
    if gate.get("passed") is not True:
        return False
    else:
        pass
    min_samples = gate.get("min_samples")
    min_spread = gate.get("min_spread_pp")
    primary_horizon = gate.get("primary_horizon")
    min_episodes = gate.get("min_independent_episodes")
    obs_samples = gate.get("observed_samples")
    obs_spread = gate.get("observed_spread_pp")
    obs_episodes = gate.get("observed_episodes")
    if (
        isinstance(min_samples, bool)
        or not isinstance(min_samples, int)
        or isinstance(primary_horizon, bool)
        or not isinstance(primary_horizon, int)
        or isinstance(min_episodes, bool)
        or not isinstance(min_episodes, int)
        or isinstance(obs_samples, bool)
        or not isinstance(obs_samples, int)
        or isinstance(obs_episodes, bool)
        or not isinstance(obs_episodes, int)
        or isinstance(min_spread, bool)
        or not isinstance(min_spread, (int, float))
        or isinstance(obs_spread, bool)
        or not isinstance(obs_spread, (int, float))
    ):
        return False
    else:
        pass
    return (
        min_samples >= ev.MIN_GATE_SAMPLES
        and float(min_spread) >= ev.MIN_GATE_SPREAD_PP
        and primary_horizon >= ev.MIN_PRIMARY_HORIZON
        and min_episodes >= ev.MIN_INDEPENDENT_EPISODES
        and obs_samples >= min_samples
        and float(obs_spread) >= float(min_spread)
        and obs_episodes >= min_episodes
    )


def evaluate_published_prompts(conn: sqlite3.Connection, as_of: str | None) -> list[EventPrompt]:
    """Evaluate every published event on `as_of` via the exact shared domain predicate."""
    published_rows = store.list_published_events(conn)
    if not published_rows:
        return []
    else:
        pass

    series_keys, state_keys = catalog_keys()
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    parsed: list[tuple[sqlite3.Row, ev.EventSpec, dict[str, Any], dict[str, ev.EventSpec]]] = []
    needed: set[str] = set()
    for row in published_rows:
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

        # Allow newly published Protocol v2.1 events backed by a matching `promotable` ledger row,
        # while preserving already-published legacy v1.1 events read-only on Overview.
        is_legacy_v11 = (
            isinstance(report, dict)
            and report.get("events_version") == "v1.1"
            and _gate_is_valid(report)
        )
        v2_ok = False
        if chain_ok:
            try:
                cur_hash = ev.compute_spec_hash(
                    spec, referenced_events=pinned_specs if pinned_specs else latest_specs
                )
                v2_ok = (
                    store.find_promotable_trial(
                        conn, spec_hash=cur_hash, events_version=ev.EVENTS_VERSION
                    )
                    is not None
                )
            except ValueError:
                v2_ok = False
        else:
            pass

        if not v2_ok and not is_legacy_v11:
            continue
        else:
            pass

        parsed.append((row, spec, report if isinstance(report, dict) else {}, pinned_specs))
        needed.update(_collect_needed_readings(spec, pinned_specs))

    if not parsed:
        return []
    else:
        pass

    extra_targets = sorted(
        {
            spec.target_symbol
            for _, spec, _, _ in parsed
            if spec.target_symbol != ev.DEFAULT_TARGET_SYMBOL
        }
    )
    inputs = load_event_inputs(
        conn,
        needed_readings=frozenset(needed),
        extra_targets=extra_targets,
        include_regime_channels=False,
    )
    prompts: list[EventPrompt] = []
    for row, spec, report, pinned_specs in parsed:
        try:
            live = ev.evaluate_live_prompt(
                spec,
                as_of=as_of,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=pinned_specs,
                target_series=(
                    inputs.benchmark_for(spec.target_symbol)
                    if spec.target_symbol != ev.DEFAULT_TARGET_SYMBOL
                    else None
                ),
            )
        except ValueError as exc:
            live = ev.LiveEventEvaluation(
                event_key=spec.key,
                name=spec.name,
                status="data_incomplete",
                triggered=False,
                prompt=f"数据未齐（{exc}）",
                as_of=as_of,
                data_as_of=None,
                lagging_readings=(),
            )
        h63 = next(
            (h for h in report.get("horizons", []) if h.get("horizon_days") == 63),
            None,
        )
        prompts.append(
            EventPrompt(
                id=int(row["id"]),
                key=spec.key,
                version=int(row["version"]),
                name=spec.name,
                status=live.status,
                triggered=live.triggered,
                prompt=live.prompt,
                as_of=live.as_of,
                data_as_of=live.data_as_of,
                lagging_readings=list(live.lagging_readings),
                sample_63=h63["triggered"]["sample_count"] if h63 else None,
                median_return_63=h63["triggered"]["median_return_pct"] if h63 else None,
                median_drawdown_63=h63["triggered"]["median_drawdown_pct"] if h63 else None,
                control_median_return_63=h63["control"]["median_return_pct"] if h63 else None,
                control_median_drawdown_63=h63["control"]["median_drawdown_pct"] if h63 else None,
                invalidation_conditions=list(report.get("invalidation_conditions", [])),
            )
        )
    return prompts


def _unpublish_dependents(
    conn: sqlite3.Connection,
    changed_key: str,
    updated_at: str,
) -> None:
    """Auto-unpublish any published events that transitively reference `changed_key`."""
    latest_specs, _, by_kv = _latest_specs_and_versions(conn)
    for row in store.list_published_events(conn):
        if str(row["key"]) == changed_key:
            continue
        else:
            pass
        report = json.loads(row["report"]) if row["report"] else None
        raw_pinned = report.get("referenced_event_versions") if isinstance(report, dict) else None
        if isinstance(raw_pinned, dict) and changed_key in raw_pinned:
            store.set_event_status(
                conn, event_id=int(row["id"]), status="unpublished", updated_at=updated_at
            )
            continue
        else:
            pass
        try:
            spec = ev.spec_from_dict(json.loads(row["definition"]))
        except ValueError:
            continue
        # Fallback transitive check against stored/latest definitions.
        seen: set[str] = {spec.key}
        stack = [spec]
        depends = False
        while stack:
            cur = stack.pop()
            for cond in cur.conditions:
                if cond.kind != "event_ref":
                    continue
                else:
                    pass
                if cond.reading == changed_key:
                    depends = True
                    break
                else:
                    pass
                if cond.reading not in seen:
                    seen.add(cond.reading)
                    dep = latest_specs.get(cond.reading)
                    if dep is None and isinstance(raw_pinned, dict):
                        pv = raw_pinned.get(cond.reading)
                        if isinstance(pv, int):
                            dep = by_kv.get((cond.reading, pv))
                        else:
                            pass
                    else:
                        pass
                    if dep is not None:
                        stack.append(dep)
                    else:
                        pass
                else:
                    pass
            if depends:
                break
            else:
                pass
        if depends:
            store.set_event_status(
                conn, event_id=int(row["id"]), status="unpublished", updated_at=updated_at
            )
        else:
            pass


def _invalidate_event_caches(conn: sqlite3.Connection) -> None:
    memo.invalidate(conn, "market")
    memo.invalidate(conn, "event-timeline")
    memo.invalidate(conn, "event-co-occurrence")
    memo.invalidate(conn, "events-radar")
    memo.invalidate(conn, "events")
    memo.invalidate(conn, "screen_radar")
    memo.invalidate(conn, "search_index")


def _events_db_watermark(conn: sqlite3.Connection) -> tuple[int, str, str, str, int]:
    """Cheap index-backed watermark guarding against direct out-of-band & DDL mutations."""
    sv_row = conn.execute("PRAGMA schema_version").fetchone()
    schema_ver = int(sv_row[0]) if sv_row is not None else 0
    row = conn.execute(
        "SELECT "
        "(SELECT COUNT(*) FROM events), "
        "(SELECT COALESCE(MAX(updated_at), '') FROM events), "
        "(SELECT COALESCE(MAX(id), 0) FROM event_trials), "
        "(SELECT COALESCE(MAX(id), 0) FROM strategy_trials)"
    ).fetchone()
    if row is None:
        return (0, "", "0", "0", schema_ver)
    else:
        return (int(row[0]), str(row[1]), str(row[2]), str(row[3]), schema_ver)


def _now_iso(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


def _build_dev_descriptive_report(
    spec: ev.EventSpec,
    *,
    inputs: EventInputs,
    series_keys: frozenset[str],
    refs: Mapping[str, ev.EventSpec],
    latest_versions: Mapping[str, int],
    protocol_v2_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build Dev-only (`< FINAL_OOS_START`) descriptive report dict for `events.report`."""
    dev_cutoff = _dev_cutoff_date()
    bench = inputs.benchmark_for(spec.target_symbol)
    report = ev.backtest_event(
        spec,
        benchmark_prices=bench,
        series=inputs.series,
        states=inputs.states,
        cadences=inputs.cadences,
        avail_rules=inputs.avail_rules,
        eligible_series=series_keys,
        state_members=inputs.state_members,
        referenced_events=refs,
        as_of=dev_cutoff,
    )
    report_dict = ev.report_to_dict(report)
    if protocol_v2_override is not None:
        report_dict["protocol_v2"] = protocol_v2_override
        report_dict["spec_hash"] = protocol_v2_override["spec_hash"]
    else:
        v2_desc = ev.validate_event_v2(
            spec,
            benchmark_prices=bench,
            series=inputs.series,
            states=inputs.states,
            cadences=inputs.cadences,
            avail_rules=inputs.avail_rules,
            eligible_series=series_keys,
            state_members=inputs.state_members,
            referenced_events=refs,
            mode="descriptive",
            oos_start=ev.FINAL_OOS_START,
            as_of=dev_cutoff,
        )
        report_dict["protocol_v2"] = ev.validation_v2_to_dict(v2_desc)
        report_dict["spec_hash"] = v2_desc.spec_hash
    report_dict["referenced_event_versions"] = _transitive_ref_versions(spec, refs, latest_versions)
    return report_dict


def _build_list_events(
    conn: sqlite3.Connection,
    *,
    include_archived: bool,
) -> EventsListResponse:
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    trial_index = _EventTrialBatchIndex.load(conn)
    fdr_table, _ = _safe_current_fdr(
        conn, chain_ok=chain_ok, include_summaries=False, trial_index=trial_index
    )
    spx_as_of = store.get_latest_bar_date(conn, ev.DEFAULT_TARGET_SYMBOL)
    as_of_by_sym: dict[str, str | None] = {ev.DEFAULT_TARGET_SYMBOL: spx_as_of}
    models: list[EventRecordModel] = []
    for row in store.list_events(conn, include_archived=include_archived):
        raw_def = json.loads(row["definition"])
        raw_target = (
            str(raw_def.get("target_symbol") or ev.DEFAULT_TARGET_SYMBOL).strip().upper()
            if isinstance(raw_def, dict)
            else ev.DEFAULT_TARGET_SYMBOL
        )
        if raw_target not in as_of_by_sym:
            as_of_by_sym[raw_target] = store.get_latest_bar_date(conn, raw_target) or spx_as_of
        else:
            pass
        models.append(
            _row_to_model(
                row,
                conn=conn,
                latest_specs=latest_specs,
                latest_versions=latest_versions,
                by_kv=by_kv,
                fdr_table=fdr_table,
                chain_ok=chain_ok,
                current_as_of=as_of_by_sym[raw_target],
                trial_index=trial_index,
            )
        )
    return EventsListResponse(
        events_version=ev.EVENTS_VERSION,
        catalog=catalog_items(),
        events=models,
    )


def _build_get_event(conn: sqlite3.Connection, event_id: int) -> EventRecordModel:
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    trial_index = _EventTrialBatchIndex.load(conn)
    fdr_table, _ = _safe_current_fdr(
        conn, chain_ok=chain_ok, include_summaries=False, trial_index=trial_index
    )
    raw_def = json.loads(row["definition"])
    raw_target = (
        str(raw_def.get("target_symbol") or ev.DEFAULT_TARGET_SYMBOL).strip().upper()
        if isinstance(raw_def, dict)
        else ev.DEFAULT_TARGET_SYMBOL
    )
    spx_as_of = store.get_latest_bar_date(conn, ev.DEFAULT_TARGET_SYMBOL)
    cur_as_of = store.get_latest_bar_date(conn, raw_target) or spx_as_of
    return _row_to_model(
        row,
        conn=conn,
        latest_specs=latest_specs,
        latest_versions=latest_versions,
        by_kv=by_kv,
        fdr_table=fdr_table,
        chain_ok=chain_ok,
        current_as_of=cur_as_of,
        trial_index=trial_index,
    )
