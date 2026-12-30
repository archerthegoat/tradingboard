"""v23 `strategy-proto-v1.6` lifecycle CLI (`retire-legacy`, `register-pillars`, `rerun-v16`).

Strictly non-destructive maintenance & Dev-only verification helpers:
- `tb strategies retire-legacy`: marks stale `v1.0`/`v1.1`/`v1.2` strategy rows as
  `archived_legacy_protocol`, deduplicates legacy duplicate key `xasset8_tsmom_covvol_m_v2`,
  NEVER deletes rows, NEVER modifies `strategy_trials`, verifies ledger chain integrity, and
  asserts DSR `M` (unconditional registered count) is strictly preserved.
- `tb strategies register-pillars`: idempotently registers canonical `strategy/3` candidate
  specs for P1 (4-pillar macro overlay) and P2 (SPY/QQQ TSMOM) targeted at `strategy-proto-v1.6`
  without modifying `pillars_production.py`.
- `tb strategies rerun-v16`: runs a single Dev-only `strategy-proto-v1.6` `explore` trial
  (defaulting to `#22` `p2_v2_spy_ma_hysteresis_cta`, ZERO OOS peeks), and automatically marks
  the strategy `archived_legacy_protocol` when Dev gates fail.

Hard safety invariants:
- `BARE_IF_LIMIT = 0`.
- ZERO OOS access (`mode="explore"` only; physically truncated before `FINAL_OOS_START`).
- NEVER deletes `strategies` or `strategy_trials` rows.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException

from app.cli.envelope import markdown_header, markdown_warnings, table
from app.cli.errors import from_http_status, not_found_error, validation_error
from app.cli.transport import CliRuntime
from app.data import store
from app.domain import strategy_spec as sp
from app.screens import strategies as strategies_screen

LEGACY_RETIRE_PROTOCOLS: frozenset[str] = frozenset(
    {
        "strategy-proto-v1.0",
        "strategy-proto-v1.1",
        "strategy-proto-v1.2",
    }
)
DUPLICATE_LEGACY_KEYS: frozenset[str] = frozenset({"xasset8_tsmom_covvol_m_v2"})
DEFAULT_RERUN_KEY = "p2_v2_spy_ma_hysteresis_cta"
P1_PILLAR_KEY = "p1_macro_4pillar_overlay"
P2_PILLAR_KEY = "p2_spx_qqq_tsmom"
ARCHIVED_LEGACY_STATUS = "archived_legacy_protocol"

ProtoV16Result = tuple[str | None, dict[str, Any], list[str], int | None, bool]


def build_p1_macro_overlay_spec_dict() -> dict[str, Any]:
    """Canonical `strategy/3` spec for P1 4-pillar macro stress overlay (D2 Option A)."""
    return {
        "schema_version": "strategy/3",
        "name": "P1 Four-Pillar Macro Overlay",
        "description": (
            "P1 四支柱宏观压力叠加模板（D2 Option A）：SPY 200 日趋势、VIX 252 日分位、"
            "BAA10Y 信用利差 252 日分位（T+1 因果）与 CURVE_2Y 正斜率四票阶梯，"
            "3 日防抖确认，余量切入 SHY 避险槽，按 strategy-proto-v1.6 严格门禁复核。"
        ),
        "category": "event_composition",
        "objective_enum": "drawdown",
        "return_basis": "total_return",
        "universe": {"symbols": ["SPY"]},
        "regime": {
            "mode": "vote_ladder",
            "votes": [
                {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "SPY",
                    "window": 200,
                },
                {
                    "type": "primitive",
                    "kind": "series_percentile",
                    "series_key": "VIX",
                    "op": "lt",
                    "pct_lookback": 252,
                    "pct_threshold": 0.70,
                },
                {
                    "type": "primitive",
                    "kind": "series_percentile",
                    "series_key": "BAA10Y",
                    "op": "lt",
                    "pct_lookback": 252,
                    "pct_threshold": 0.70,
                },
                {
                    "type": "primitive",
                    "kind": "series_level",
                    "series_key": "CURVE_2Y",
                    "op": "gt",
                    "threshold": 0.0,
                },
            ],
            "exposure_ladder": [0.0, 0.25, 0.50, 0.75, 1.0],
        },
        "hysteresis": {
            "persist_days": 3,
            "min_hold_days": 0,
            "cooldown_days": 0,
        },
        "sizing": {
            "mode": "single_asset",
            "max_single_weight": 1.0,
        },
        "stops": {"mode": "none"},
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "commission_bps": 1.0,
            "spread_bps": 2.0,
            "slippage_bps": 3.0,
            "rebalance_cadence": "daily",
            "rebalance_band": 0.0,
            "defensive_asset": "SHY",
        },
        "risk_limits": {"max_tolerable_dd_pct": 0.25},
    }


def build_p2_spx_qqq_tsmom_spec_dict() -> dict[str, Any]:
    """Canonical `strategy/3` spec for P2 SPY/QQQ TSMOM (tradeable ETF proxy, D2 Option A)."""
    return {
        "schema_version": "strategy/3",
        "name": "P2 SPY QQQ TSMOM",
        "description": (
            "P2 指数时间序列动量模板（D2 Option A）：以可交易 ETF SPY（SPX 代理）与 QQQ 为标的，"
            "使用 21/63/252 日 TSMOM 投票阶梯配合单腿 252-21 日跳月动量过滤与 15% 波动目标，"
            "周频 5% 调仓带并配置 SHY 避险槽，按 strategy-proto-v1.6 严格门禁复核。"
        ),
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "total_return",
        "universe": {"symbols": ["QQQ", "SPY"]},
        "regime": {
            "mode": "vote_ladder",
            "votes": [
                {
                    "type": "primitive",
                    "kind": "tsmom",
                    "symbol": "SPY",
                    "lookback": 21,
                    "skip_days": 0,
                },
                {
                    "type": "primitive",
                    "kind": "tsmom",
                    "symbol": "SPY",
                    "lookback": 63,
                    "skip_days": 0,
                },
                {
                    "type": "primitive",
                    "kind": "tsmom",
                    "symbol": "SPY",
                    "lookback": 252,
                    "skip_days": 0,
                },
            ],
            "exposure_ladder": [0.0, 0.35, 0.65, 1.0],
        },
        "selection": {
            "filter_signal": {
                "type": "primitive",
                "kind": "tsmom",
                "symbol": "$leg",
                "lookback": 252,
                "skip_days": 21,
            }
        },
        "sizing": {
            "mode": "vol_target",
            "vol_window": 20,
            "target_vol_pct": 15,
            "max_single_weight": 0.5,
        },
        "stops": {"mode": "none"},
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "commission_bps": 1.0,
            "spread_bps": 2.0,
            "slippage_bps": 3.0,
            "rebalance_cadence": "weekly",
            "rebalance_band": 0.05,
            "defensive_asset": "SHY",
        },
        "risk_limits": {"max_tolerable_dd_pct": 0.25},
    }


def _canonical_pillar_specs() -> tuple[tuple[str, dict[str, Any]], ...]:
    return (
        (P1_PILLAR_KEY, build_p1_macro_overlay_spec_dict()),
        (P2_PILLAR_KEY, build_p2_spx_qqq_tsmom_spec_dict()),
    )


def _local_agent_request(runtime: CliRuntime) -> Any:
    headers: dict[str, str] = {}
    headers.update(runtime.resolve_write_headers(privileged=False))
    if runtime.actor.id:
        headers["X-TB-Actor-Id"] = runtime.actor.id
    else:
        pass
    return SimpleNamespace(
        headers=headers,
        app=SimpleNamespace(dependency_overrides={}),
        state=SimpleNamespace(),
    )


def _effective_apply(runtime: CliRuntime, args: argparse.Namespace) -> bool:
    return bool(getattr(args, "apply", False)) and not runtime.dry_run


def add_proto_v16_subcommands(st_actions: argparse._SubParsersAction, add_common) -> None:
    sub_retire = st_actions.add_parser(
        "retire-legacy",
        help="非破坏性归档遗留 v1.0/v1.1/v1.2 策略并去重重复键（永不删行、不降 DSR M）",
        description=(
            "将遗留 v1.0/v1.1/v1.2 策略标记为 archived_legacy_protocol，"
            "对重复键 xasset8_tsmom_covvol_m_v2 执行幂等去重归档；"
            "默认仅预演（dry-run），传 --apply 才落库。"
        ),
    )
    add_common(sub_retire)
    sub_retire.add_argument(
        "--apply",
        action="store_true",
        help="确认执行写库（省略或同时传 --dry-run 时仅输出预演计划）",
    )
    sub_retire.add_argument(
        "--dedupe-key",
        action="append",
        default=None,
        help="可选额外需要去重归档的策略 key（默认包含 xasset8_tsmom_covvol_m_v2）",
    )

    sub_reg = st_actions.add_parser(
        "register-pillars",
        help="幂等注册规范 P1/P2 strategy/3 候选规格（目标 strategy-proto-v1.6）",
        description=(
            "幂等注册 P1 四支柱宏观叠加与 P2 SPY/QQQ TSMOM 规范 strategy/3 候选策略，"
            "不修改 pillars_production.py；默认仅预演（dry-run），传 --apply 才落库。"
        ),
    )
    add_common(sub_reg)
    sub_reg.add_argument(
        "--apply",
        action="store_true",
        help="确认执行写库（省略或同时传 --dry-run 时仅输出预演计划）",
    )

    sub_rerun = st_actions.add_parser(
        "rerun-v16",
        help="仅 Dev 模式下以 strategy-proto-v1.6 重跑单只策略并在失败时自动归档（零 OOS）",
        description=(
            "默认针对 #22 p2_v2_spy_ma_hysteresis_cta 执行单次 strategy-proto-v1.6 "
            "Dev-only explore 重跑（严禁 OOS 窥探）；失败时自动标记 archived_legacy_protocol。"
        ),
    )
    add_common(sub_rerun)
    sub_rerun.add_argument(
        "--key",
        default=DEFAULT_RERUN_KEY,
        help=f"待重跑策略 key（默认 {DEFAULT_RERUN_KEY}）",
    )
    sub_rerun.add_argument(
        "--id",
        type=int,
        default=None,
        dest="strategy_id",
        help="可选待重跑策略数字 ID（提供时优先于 --key）",
    )
    sub_rerun.add_argument(
        "--dev-only",
        action="store_true",
        default=True,
        help="强制仅评估 Dev 样本（strategy-proto-v1.6 单次重跑硬约束，始终为 true）",
    )
    sub_rerun.add_argument(
        "--apply",
        action="store_true",
        help="确认执行写库并落盘 explore 账本行及失败自动归档",
    )


def _latest_trial_proto_by_hash(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute(
        "SELECT spec_hash, protocol_version FROM strategy_trials ORDER BY id ASC"
    ).fetchall()
    out: dict[str, str] = {}
    for row in rows:
        out[str(row["spec_hash"])] = str(row["protocol_version"])
    return out


def _plan_retire_legacy(
    conn: sqlite3.Connection,
    *,
    extra_dedupe_keys: list[str] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Compute non-destructive archival plan for legacy `v1.0..v1.2` & duplicate keys."""
    dedupe_keys = set(DUPLICATE_LEGACY_KEYS)
    if extra_dedupe_keys:
        for raw_k in extra_dedupe_keys:
            cleaned = str(raw_k).strip()
            if cleaned:
                dedupe_keys.add(cleaned)
            else:
                pass
    else:
        pass

    latest_proto = _latest_trial_proto_by_hash(conn)
    all_rows = list(
        conn.execute(
            "SELECT * FROM strategies "
            "ORDER BY key ASC, CASE WHEN status = 'promoted' THEN 0 ELSE 1 END ASC, "
            "version DESC, id DESC"
        )
    )

    by_key_active: dict[str, list[sqlite3.Row]] = {}
    for row in all_rows:
        st = str(row["status"])
        if st not in ("archived", ARCHIVED_LEGACY_STATUS):
            by_key_active.setdefault(str(row["key"]), []).append(row)
        else:
            pass

    plan: list[dict[str, Any]] = []
    skipped_promoted: list[dict[str, Any]] = []
    dedup_groups: list[dict[str, Any]] = []
    planned_ids: set[int] = set()

    # 1. Duplicate key deduplication (keep newest only if it is non-legacy).
    for key in sorted(dedupe_keys):
        group = by_key_active.get(key, [])
        if len(group) < 2:
            continue
        else:
            pass
        keeper = group[0]
        keeper_id = int(keeper["id"])
        archived_ids: list[int] = []
        for dup in group[1:]:
            dup_id = int(dup["id"])
            dup_status = str(dup["status"])
            dup_proto = latest_proto.get(str(dup["spec_hash"]))
            if dup_status == "promoted":
                skipped_promoted.append(
                    {
                        "id": dup_id,
                        "key": key,
                        "version": int(dup["version"]),
                        "reason": "promoted_requires_human_unpublish",
                    }
                )
            elif dup_id not in planned_ids:
                planned_ids.add(dup_id)
                archived_ids.append(dup_id)
                plan.append(
                    {
                        "id": dup_id,
                        "key": key,
                        "version": int(dup["version"]),
                        "spec_hash": str(dup["spec_hash"]),
                        "previous_status": dup_status,
                        "target_status": ARCHIVED_LEGACY_STATUS,
                        "latest_protocol_version": dup_proto,
                        "reason": "duplicate_legacy_key",
                    }
                )
            else:
                pass
        dedup_groups.append(
            {
                "key": key,
                "retained_id": keeper_id,
                "archived_ids": archived_ids,
            }
        )

    # 2. Stale v1.0/v1.1/v1.2 rows (never auto-archive promoted rows).
    for row in all_rows:
        rid = int(row["id"])
        if rid in planned_ids:
            continue
        else:
            pass
        st = str(row["status"])
        if st in ("archived", ARCHIVED_LEGACY_STATUS):
            continue
        else:
            pass
        proto = latest_proto.get(str(row["spec_hash"]))
        if proto not in LEGACY_RETIRE_PROTOCOLS:
            continue
        else:
            pass
        if st == "promoted":
            skipped_promoted.append(
                {
                    "id": rid,
                    "key": str(row["key"]),
                    "version": int(row["version"]),
                    "latest_protocol_version": proto,
                    "reason": "promoted_requires_human_unpublish",
                }
            )
        else:
            planned_ids.add(rid)
            plan.append(
                {
                    "id": rid,
                    "key": str(row["key"]),
                    "version": int(row["version"]),
                    "spec_hash": str(row["spec_hash"]),
                    "previous_status": st,
                    "target_status": ARCHIVED_LEGACY_STATUS,
                    "latest_protocol_version": proto,
                    "reason": f"legacy_protocol:{proto}",
                }
            )

    return plan, skipped_promoted, dedup_groups


def run_retire_legacy(
    conn: sqlite3.Connection,
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
) -> ProtoV16Result:
    """Idempotently archive legacy `v1.0..v1.2` rows as `archived_legacy_protocol`."""
    apply_changes = _effective_apply(runtime, args)
    warnings: list[str] = []

    chain_ok_before, chain_errs_before = store.verify_strategy_trial_chain(conn)
    if not chain_ok_before:
        raise validation_error(
            f"账本防篡改校验失败，拒绝归档：{'; '.join(chain_errs_before[:3])}",
            code="ledger_chain_invalid",
        )
    else:
        pass

    dsr_before = store.count_registered_strategy_breakdown(conn)
    plan, skipped_promoted, dedup_groups = _plan_retire_legacy(
        conn, extra_dedupe_keys=getattr(args, "dedupe_key", None)
    )
    if skipped_promoted:
        warnings.append(
            f"跳过 {len(skipped_promoted)} 条已晋升遗留策略（须先由人工执行 unpublish）"
        )
    else:
        pass

    archived_count = 0
    replayed = False
    ts = now.astimezone(UTC).isoformat(timespec="seconds")
    if not apply_changes:
        warnings.append("dry-run/预览模式：未写入数据库（追加 --apply 执行非破坏性归档）")
    elif not plan:
        replayed = True
    else:
        try:
            conn.execute("BEGIN IMMEDIATE")
            for item in plan:
                updated = store.archive_strategy(
                    conn,
                    strategy_id=int(item["id"]),
                    updated_at=ts,
                    target_status=ARCHIVED_LEGACY_STATUS,
                )
                if updated is not None and str(updated["status"]) == ARCHIVED_LEGACY_STATUS:
                    archived_count += 1
                else:
                    pass
            if archived_count > 0:
                store.bump_generation(conn)
            else:
                pass
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            else:
                pass
            raise

    dsr_after = store.count_registered_strategy_breakdown(conn)
    if dsr_after["dsr_m_total_registered"] < dsr_before["dsr_m_total_registered"]:
        raise validation_error(
            "安全不变量违反：归档后 DSR M 下降",
            code="dsr_m_invariant_violated",
        )
    else:
        pass
    chain_ok_after, chain_errs_after = store.verify_strategy_trial_chain(conn)
    if not chain_ok_after:
        raise validation_error(
            f"归档后账本校验异常：{'; '.join(chain_errs_after[:3])}",
            code="ledger_chain_invalid",
        )
    else:
        pass

    data: dict[str, Any] = {
        "applied": apply_changes,
        "target_status": ARCHIVED_LEGACY_STATUS,
        "planned_count": len(plan),
        "archived_count": archived_count,
        "planned_rows": plan,
        "deduplicated_groups": dedup_groups,
        "skipped_promoted": skipped_promoted,
        "dsr_m_before": dsr_before["dsr_m_total_registered"],
        "dsr_m_after": dsr_after["dsr_m_total_registered"],
        "dsr_m_preserved": dsr_after["dsr_m_total_registered"]
        == dsr_before["dsr_m_total_registered"],
        "ledger_chain_ok": chain_ok_after,
    }
    return None, data, warnings, store.read_generation(conn), replayed


def run_register_pillars(
    conn: sqlite3.Connection,
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
) -> ProtoV16Result:
    """Idempotently register canonical P1 & P2 `strategy/3` specs for `strategy-proto-v1.6`."""
    apply_changes = _effective_apply(runtime, args)
    warnings: list[str] = []
    ts = now.astimezone(UTC).isoformat(timespec="seconds")

    items: list[dict[str, Any]] = []
    created_count = 0
    if not apply_changes:
        warnings.append("dry-run/预览模式：未写入数据库（追加 --apply 注册 P1/P2 候选规格）")
    else:
        pass

    try:
        if apply_changes:
            conn.execute("BEGIN IMMEDIATE")
        else:
            pass
        for key, raw_spec in _canonical_pillar_specs():
            parsed = sp.parse_strategy_spec_json(json.dumps(raw_spec, ensure_ascii=False))
            spec_hash = parsed.spec_hash()
            def_json = json.dumps(raw_spec, ensure_ascii=False, sort_keys=True)
            existing = store.get_latest_strategy_by_key(conn, key)
            if existing is not None and str(existing["spec_hash"]) == spec_hash:
                items.append(
                    {
                        "key": key,
                        "strategy_id": int(existing["id"]),
                        "version": int(existing["version"]),
                        "spec_hash": spec_hash,
                        "status": str(existing["status"]),
                        "schema_version": parsed.schema_version,
                        "target_protocol_version": sp.STRATEGY_PROTOCOL_VERSION_V1_6,
                        "created": False,
                        "idempotent_replay": True,
                    }
                )
            elif not apply_changes:
                items.append(
                    {
                        "key": key,
                        "strategy_id": int(existing["id"]) if existing is not None else None,
                        "version": (int(existing["version"]) + 1) if existing is not None else 1,
                        "spec_hash": spec_hash,
                        "status": "draft",
                        "schema_version": parsed.schema_version,
                        "target_protocol_version": sp.STRATEGY_PROTOCOL_VERSION_V1_6,
                        "created": False,
                        "idempotent_replay": False,
                        "planned_create": True,
                    }
                )
            else:
                saved = store.create_strategy_version(
                    conn,
                    key=key,
                    spec_hash=spec_hash,
                    definition_json=def_json,
                    created_at=ts,
                    status="draft",
                )
                created_count += 1
                items.append(
                    {
                        "key": key,
                        "strategy_id": int(saved["id"]),
                        "version": int(saved["version"]),
                        "spec_hash": spec_hash,
                        "status": str(saved["status"]),
                        "schema_version": parsed.schema_version,
                        "target_protocol_version": sp.STRATEGY_PROTOCOL_VERSION_V1_6,
                        "created": True,
                        "idempotent_replay": False,
                    }
                )
        if apply_changes and created_count > 0:
            store.bump_generation(conn)
        else:
            pass
        if apply_changes:
            conn.commit()
        else:
            pass
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    replayed = apply_changes and created_count == 0
    dsr_m = store.count_total_registered_strategy_trials(conn)
    data: dict[str, Any] = {
        "applied": apply_changes,
        "target_protocol_version": sp.STRATEGY_PROTOCOL_VERSION_V1_6,
        "created_count": created_count,
        "pillars": items,
        "dsr_m_total_registered": dsr_m,
    }
    return None, data, warnings, store.read_generation(conn), replayed


def run_rerun_v16(
    conn: sqlite3.Connection,
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
) -> ProtoV16Result:
    """Single Dev-only `strategy-proto-v1.6` explore rerun with auto-archive on Dev failure."""
    apply_changes = _effective_apply(runtime, args)
    warnings: list[str] = []
    if not bool(getattr(args, "dev_only", True)):
        raise validation_error("rerun-v16 仅支持 --dev-only（严禁 OOS 窥探）")
    else:
        pass

    strategy_id_arg = getattr(args, "strategy_id", None)
    key_arg = str(getattr(args, "key", DEFAULT_RERUN_KEY) or DEFAULT_RERUN_KEY).strip()
    if strategy_id_arg is not None:
        strat_row = store.get_strategy(conn, int(strategy_id_arg))
    else:
        strat_row = store.get_latest_strategy_by_key(conn, key_arg)
    if strat_row is None:
        label = f"#{strategy_id_arg}" if strategy_id_arg is not None else repr(key_arg)
        raise not_found_error(f"策略 {label} 不存在", code="strategy_not_found")
    else:
        pass

    strat_id = int(strat_row["id"])
    strat_key = str(strat_row["key"])
    spec_hash = str(strat_row["spec_hash"])
    prev_status = str(strat_row["status"])

    if not apply_changes:
        warnings.append(
            "dry-run/预览模式：未写入 strategy_trials 或修改策略状态（传 --apply 执行）"
        )
        data: dict[str, Any] = {
            "applied": False,
            "dev_only": True,
            "oos_accessed": False,
            "protocol_version": sp.STRATEGY_PROTOCOL_VERSION_V1_6,
            "strategy_id": strat_id,
            "key": strat_key,
            "spec_hash": spec_hash,
            "previous_status": prev_status,
            "new_status": prev_status,
            "auto_archived": False,
            "dsr_m_total_registered": store.count_total_registered_strategy_trials(conn),
        }
        return None, data, warnings, store.read_generation(conn), False
    else:
        pass

    req = strategies_screen.StrategyTrialCreateRequest(
        strategy_id=strat_id,
        mode="explore",
        actor="agent",
        actor_id=runtime.actor.id,
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_6,
    )
    try:
        resp = strategies_screen.run_strategy_trial_endpoint(
            req, conn, now, _local_agent_request(runtime)
        )
    except HTTPException as exc:
        raise from_http_status(exc.status_code, str(exc.detail)) from exc

    trial_model = resp.trial
    trial_report = trial_model.report if isinstance(trial_model.report, dict) else {}
    dev_pass = trial_model.dev_pass
    fail_reasons = (
        [str(x) for x in trial_report.get("fail_reasons")]
        if isinstance(trial_report.get("fail_reasons"), list)
        else []
    )
    dev_gate_details = (
        trial_report.get("dev_gate_details")
        if isinstance(trial_report.get("dev_gate_details"), dict)
        else None
    )

    auto_archived = False
    new_status = str((store.get_strategy(conn, strat_id) or strat_row)["status"])
    if dev_pass is False:
        if new_status == "promoted":
            warnings.append("策略当前为 promoted，未自动归档，请由人工先执行 unpublish")
        elif new_status != ARCHIVED_LEGACY_STATUS:
            ts = now.astimezone(UTC).isoformat(timespec="seconds")
            store.archive_strategy(
                conn,
                strategy_id=strat_id,
                updated_at=ts,
                target_status=ARCHIVED_LEGACY_STATUS,
            )
            store.bump_generation(conn)
            conn.commit()
            new_status = ARCHIVED_LEGACY_STATUS
            auto_archived = True
        else:
            pass
    else:
        pass

    data = {
        "applied": True,
        "dev_only": True,
        "oos_accessed": False,
        "protocol_version": sp.STRATEGY_PROTOCOL_VERSION_V1_6,
        "strategy_id": strat_id,
        "key": strat_key,
        "spec_hash": spec_hash,
        "trial_id": trial_model.id,
        "verdict": trial_model.verdict,
        "dev_pass": dev_pass,
        "fail_reasons": fail_reasons,
        "dev_gate_details": dev_gate_details,
        "previous_status": prev_status,
        "new_status": new_status,
        "auto_archived": auto_archived,
        "dsr_m_total_registered": store.count_total_registered_strategy_trials(conn),
    }
    return trial_model.dev_end, data, warnings, store.read_generation(conn), False


def proto_v16_markdown(payload: dict[str, Any]) -> str:
    cmd = str(payload.get("command") or "")
    d = payload["data"]
    lines = markdown_header(f"strategy-proto-v1.6 · {cmd}", payload)
    if cmd == "strategies retire-legacy":
        lines.append(
            f"- 已执行：`{d['applied']}` · 计划归档 `{d['planned_count']}` · "
            f"实际归档 `{d['archived_count']}` · "
            f"DSR M：`{d['dsr_m_before']}` → `{d['dsr_m_after']}`"
        )
        rows = [
            [str(r["id"]), r["key"], str(r["version"]), r["previous_status"], r["reason"]]
            for r in d.get("planned_rows") or []
        ]
        if rows:
            lines += ["", *table(["ID", "Key", "Ver", "原状态", "原因"], rows)]
        else:
            pass
    elif cmd == "strategies register-pillars":
        lines.append(
            f"- 已执行：`{d['applied']}` · 新增 `{d['created_count']}` · "
            f"DSR M：`{d['dsr_m_total_registered']}`"
        )
        rows = [
            [
                p["key"],
                str(p.get("strategy_id") or "—"),
                p["spec_hash"][:12],
                (
                    "新建"
                    if p.get("created")
                    else ("已存在" if p.get("idempotent_replay") else "计划新建")
                ),
            ]
            for p in d.get("pillars") or []
        ]
        if rows:
            lines += ["", *table(["Key", "ID", "SpecHash", "状态"], rows)]
        else:
            pass
    else:
        lines.append(
            f"- 策略：`#{d['strategy_id']} {d['key']}` · 判定：`{d.get('verdict')}` · "
            f"dev_pass=`{d.get('dev_pass')}` · 自动归档=`{d.get('auto_archived')}`"
        )
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"
