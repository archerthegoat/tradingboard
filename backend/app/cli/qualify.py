"""Two-stage FDR-protected Dev qualification CLI (`tb strategies qualify` & `tb events qualify`).

Collapses the multi-step D2 Dev qualification gauntlet into one idempotent, dual-transport
(`--db` / `--api`), strictly agent-scoped (`TB_AGENT_TOKEN`, `actor="agent"`) command:

- Stage 1 (Zero-Ledger Pre-Filter): fast Dev-only descriptive backtest against configurable
  thresholds. Rejects weak candidates cleanly with `stage="prefilter_rejected"` and
  `ledger_touched=False` (ZERO rows written to `strategy_trials` or `event_trials`, preventing
  Simes+BH FDR `M` inflation).
- Stage 2 (`--commit`, Budget-Capped D2 Qualification):
  - Checks optional UTC daily trial budget (`--max-daily-trials` / `--budget-file`).
  - Idempotently finds or creates the strategy/event by canonical `spec_hash`.
  - Runs Dev-only `explore` (reusing an existing fresh trial unless `--force-explore`).
  - For strategies: runs Dev `math metrics`, Dev `math regime-matrix`, and saves all 3 required
    Dev Monte Carlo stress suites (`block_bootstrap`, `timing_jitter`,
    `regime_stress(crisis_2x_overweight)`) comparing P95 MaxDD against
    `spec.risk_limits.max_tolerable_dd_pct`.
  - Emits crisp `promote_ready` verdict, exact failing gates, and copy-pasteable human-only
    `TB_HUMAN_TOKEN=... tb {strategies,events} promote-check ...` command.

Hard safety invariants:
- ZERO OOS access (`oos_accessed` is always `False`).
- NEVER reads or forwards `TB_HUMAN_TOKEN` and NEVER calls `promote-check` / `promote` / `publish`.
- `BARE_IF_LIMIT = 0`.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import sqlite3
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from app import deps
from app.cli.envelope import markdown_header, markdown_warnings, num, table, text
from app.cli.errors import (
    CliError,
    data_or_sla_error,
    from_http_status,
    validation_error,
)
from app.cli.transport import (
    HUMAN_TOKEN_ENV,
    ApiClient,
    CliRuntime,
    read_spec_text,
)
from app.data import store
from app.domain import events as ev
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import verify_core
from app.screens import events as events_screen
from app.screens import quant_math_api as qapi
from app.screens import strategies as strategies_screen
from app.universe import EVENT_TARGET_SYMBOLS

QualifyResult = tuple[str | None, dict[str, Any], list[str], int | None, bool]

DEFAULT_STRATEGY_MIN_SHARPE = 0.3
DEFAULT_STRATEGY_MAX_DD_PCT = 35.0
DEFAULT_STRATEGY_MIN_ACTIVE_RATIO = 0.10
DEFAULT_STRATEGY_MC_PATHS = 2000
DEFAULT_STRATEGY_MC_HORIZON = 252

DEFAULT_EVENT_MIN_EPISODES = 5
DEFAULT_EVENT_MIN_EXCESS_PP = 1.0

_REQUIRED_MC_RUNS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("block_bootstrap", {"method": "block_bootstrap"}),
    ("timing_jitter", {"method": "timing_jitter"}),
    (
        "regime_stress",
        {
            "method": "regime_stress",
            "scenario": sv.REQUIRED_REGIME_STRESS_SCENARIO,
        },
    ),
)

_NON_KEY_RE = re.compile(r"[^a-z0-9]+")
_FORBIDDEN_KEY_WORDS = frozenset(
    {
        "buy",
        "sell",
        "order",
        "orders",
        "shares",
        "qty",
        "quantity",
        "notional",
        "account",
        "broker",
        "ibkr",
        "long",
        "short",
    }
)


# ---------------------------------------------------------------------------
# Subcommand Argument Registration
# ---------------------------------------------------------------------------


def add_strategies_qualify_subcommand(
    st_actions: argparse._SubParsersAction,
    add_common,
) -> None:
    sub = st_actions.add_parser(
        "qualify",
        help="两阶段策略 Dev 预筛与预算受限 D2+MC 资格核验（仅 TB_AGENT_TOKEN，零 OOS 访问）",
        description=(
            "两阶段策略资格核验：Stage 1 零写库 Dev 预筛防 FDR 膨胀；"
            "Stage 2（--commit）预算受限自动串联 create/explore/math/3×Dev-MC 并输出可晋升判定。"
        ),
    )
    add_common(sub)
    sub.add_argument(
        "--spec",
        required=True,
        help="strategy/1..3 JSON 文件路径（或 '-' 从 stdin 读取）",
    )
    sub.add_argument(
        "--key",
        default=None,
        help="可选策略 key（Stage 2 创建草稿时使用；省略则由 spec.name 确定性派生）",
    )
    sub.add_argument(
        "--as-of",
        default=None,
        help="Stage 1 截断日期 YYYY-MM-DD（强制早于 OOS 封存日）",
    )
    sub.add_argument(
        "--min-sharpe",
        type=float,
        default=DEFAULT_STRATEGY_MIN_SHARPE,
        help=f"Stage 1 最低 Dev Stage-B HAC 夏普比率（默认 {DEFAULT_STRATEGY_MIN_SHARPE}）",
    )
    sub.add_argument(
        "--max-dd-pct",
        type=float,
        default=DEFAULT_STRATEGY_MAX_DD_PCT,
        help=(
            f"Stage 1 最大允许 Dev Stage-B 回撤百分比 0..100（默认 {DEFAULT_STRATEGY_MAX_DD_PCT}）"
        ),
    )
    sub.add_argument(
        "--min-active-ratio",
        type=float,
        default=DEFAULT_STRATEGY_MIN_ACTIVE_RATIO,
        help=f"Stage 1 最低 Dev 平均活跃暴露比例 0..1（默认 {DEFAULT_STRATEGY_MIN_ACTIVE_RATIO}）",
    )
    sub.add_argument(
        "--commit",
        action="store_true",
        help="仅当 Stage 1 通过时进入 Stage 2（创建/复用策略 + Dev explore + math + 3×Dev MC）",
    )
    sub.add_argument(
        "--force-explore",
        action="store_true",
        help="强制运行新一次 Dev explore（默认幂等复用当前指纹下已有 explore 试验）",
    )
    sub.add_argument(
        "--max-daily-trials",
        type=int,
        default=None,
        help="UTC 单日 Stage 2 账本试验上限（达到上限则阻断写库，保护 FDR 预算）",
    )
    sub.add_argument(
        "--budget-file",
        type=Path,
        default=None,
        help="可选 UTC 单日试验预算状态 JSON 文件路径",
    )
    sub.add_argument(
        "--mc-paths",
        type=int,
        default=DEFAULT_STRATEGY_MC_PATHS,
        help=f"Stage 2 蒙特卡洛路径条数（默认 {DEFAULT_STRATEGY_MC_PATHS}）",
    )
    sub.add_argument(
        "--mc-horizon",
        type=int,
        default=DEFAULT_STRATEGY_MC_HORIZON,
        help=f"Stage 2 蒙特卡洛视界交易日数（默认 {DEFAULT_STRATEGY_MC_HORIZON}）",
    )


def add_events_qualify_subcommand(
    ev_actions: argparse._SubParsersAction,
    add_common,
) -> None:
    sub = ev_actions.add_parser(
        "qualify",
        help="两阶段事件 Dev 预筛与预算受限资格核验（仅 TB_AGENT_TOKEN，零 OOS 访问）",
        description=(
            "两阶段事件资格核验：Stage 1 零账本 Dev 预筛防 FDR 膨胀；"
            "Stage 2（--commit）预算受限自动串联 create/explore 并输出可晋升判定。"
        ),
    )
    add_common(sub)
    sub.add_argument(
        "--spec",
        required=True,
        help="事件规格 JSON 文件路径（或 '-' 从 stdin 读取）",
    )
    sub.add_argument(
        "--family",
        default=None,
        help="可选假设族名称 hypothesis_family（省略则默认使用 spec.key）",
    )
    sub.add_argument(
        "--as-of",
        default=None,
        help="Stage 1 截断日期 YYYY-MM-DD（强制早于 OOS 封存日）",
    )
    sub.add_argument(
        "--min-episodes",
        type=int,
        default=DEFAULT_EVENT_MIN_EPISODES,
        help=f"Stage 1 最低 Dev 独立事件轮次（默认 {DEFAULT_EVENT_MIN_EPISODES}）",
    )
    sub.add_argument(
        "--min-excess-pp",
        type=float,
        default=DEFAULT_EVENT_MIN_EXCESS_PP,
        help=f"Stage 1 最低同向 Dev 超额收益均值 pp（默认 {DEFAULT_EVENT_MIN_EXCESS_PP}）",
    )
    sub.add_argument(
        "--commit",
        action="store_true",
        help="仅当 Stage 1 通过时进入 Stage 2（创建/复用事件 + Dev explore）",
    )
    sub.add_argument(
        "--force-explore",
        action="store_true",
        help="强制运行新一次 Dev explore（默认幂等复用已有 explore 试验）",
    )
    sub.add_argument(
        "--max-daily-trials",
        type=int,
        default=None,
        help="UTC 单日 Stage 2 账本试验上限（达到上限则阻断写库，保护 FDR 预算）",
    )
    sub.add_argument(
        "--budget-file",
        type=Path,
        default=None,
        help="可选 UTC 单日试验预算状态 JSON 文件路径",
    )


# ---------------------------------------------------------------------------
# Strict Agent-Only Auth, Validation & Budget Helpers
# ---------------------------------------------------------------------------


def _agent_only_headers(runtime: CliRuntime) -> dict[str, str]:
    """Resolve strictly non-human auth headers (`TB_AGENT_TOKEN` only; never `TB_HUMAN_TOKEN`)."""
    if runtime.explicit_write_token_env:
        if runtime.write_token_env == HUMAN_TOKEN_ENV:
            raise validation_error(
                "qualify 仅允许使用 TB_AGENT_TOKEN"
                "（严禁通过 --write-token-env 传入 TB_HUMAN_TOKEN）",
                code="human_token_forbidden_in_qualify",
            )
        else:
            pass
        tok = runtime.resolve_legacy_write_token()
        if not tok:
            return {}
        elif runtime.write_token_env == "TB_AGENT_TOKEN":
            return {"X-TB-Agent-Token": tok}
        else:
            return {"X-TB-Write-Token": tok}
    else:
        agent_tok = runtime.resolve_agent_token()
        if agent_tok:
            return {"X-TB-Agent-Token": agent_tok}
        else:
            legacy_tok = runtime.resolve_legacy_write_token()
            if legacy_tok:
                return {"X-TB-Write-Token": legacy_tok}
            else:
                return {}


def _agent_api_client(runtime: CliRuntime, api_client: ApiClient | None = None) -> ApiClient:
    if api_client is not None:
        return api_client
    else:
        tok_headers = _agent_only_headers(runtime)
        return ApiClient(
            runtime.api_base_url(),
            agent_token=tok_headers.get("X-TB-Agent-Token"),
            human_token=None,
            write_token=tok_headers.get("X-TB-Write-Token"),
            actor="agent",
            actor_id=runtime.actor.id,
        )


def _agent_local_request(runtime: CliRuntime) -> Any:
    headers: dict[str, str] = {"X-TB-Actor": "agent"}
    headers.update(_agent_only_headers(runtime))
    if runtime.actor.id:
        headers["X-TB-Actor-Id"] = runtime.actor.id
    else:
        pass
    return SimpleNamespace(
        headers=headers,
        app=SimpleNamespace(dependency_overrides={deps.get_now: True}),
    )


def _load_json_dict(raw_arg: str, *, label: str) -> dict[str, Any]:
    raw_text = read_spec_text(raw_arg, label=label)
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise validation_error(f"无法解析 {label} JSON：{exc}", code="invalid_json") from exc
    if not isinstance(parsed, dict):
        raise validation_error(f"{label} 顶层必须为 JSON 对象", code="invalid_json")
    else:
        return parsed


def _parse_pydantic(model_cls, payload: Mapping[str, Any]):
    try:
        return model_cls.model_validate(payload)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(p) for p in first.get("loc", ()))
        raise validation_error(f"参数校验失败（{loc}）：{first['msg']}") from exc


def _finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    else:
        fval = float(val)
        return fval if math.isfinite(fval) else None


def _derive_strategy_key(spec: sp.StrategySpec, explicit_key: str | None) -> str:
    if explicit_key is not None and explicit_key.strip():
        try:
            return strategies_screen._validate_strategy_key(explicit_key)
        except ValueError as exc:
            raise validation_error(str(exc), code="invalid_strategy_key") from exc
    else:
        pass

    slug = _NON_KEY_RE.sub("_", spec.name.strip().lower()).strip("_")
    tokens = [tok for tok in slug.split("_") if tok and tok not in _FORBIDDEN_KEY_WORDS]
    cleaned = "_".join(tokens)
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"strat_{spec.spec_hash()[:10]}"
    else:
        cleaned = cleaned[:56].rstrip("_")
    try:
        return strategies_screen._validate_strategy_key(cleaned)
    except ValueError:
        return f"strat_{spec.spec_hash()[:12]}"


def _validate_budget_args(max_daily_trials: int | None) -> None:
    if max_daily_trials is not None and max_daily_trials < 1:
        raise validation_error(
            f"--max-daily-trials 必须 >= 1，收到 {max_daily_trials}",
            code="invalid_budget_cap",
        )
    else:
        pass


def _read_budget_file_count(budget_file: Path | None, utc_date: str, bucket: str) -> int:
    if budget_file is None or not budget_file.is_file():
        return 0
    else:
        pass
    try:
        payload = json.loads(budget_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if not isinstance(payload, dict) or payload.get("utc_date") != utc_date:
        return 0
    else:
        raw_val = payload.get(bucket, 0)
        if isinstance(raw_val, int) and not isinstance(raw_val, bool) and raw_val >= 0:
            return raw_val
        else:
            return 0


def _write_budget_file_increment(budget_file: Path | None, utc_date: str, bucket: str) -> None:
    if budget_file is None:
        return
    else:
        pass
    state: dict[str, Any] = {
        "utc_date": utc_date,
        "strategies_trials": 0,
        "events_trials": 0,
        "total_trials": 0,
    }
    if budget_file.is_file():
        try:
            loaded = json.loads(budget_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and loaded.get("utc_date") == utc_date:
                state["strategies_trials"] = int(loaded.get("strategies_trials") or 0)
                state["events_trials"] = int(loaded.get("events_trials") or 0)
            else:
                pass
        except (OSError, ValueError, TypeError):
            pass
    else:
        pass
    state[bucket] = int(state.get(bucket, 0)) + 1
    state["total_trials"] = int(state["strategies_trials"]) + int(state["events_trials"])
    budget_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = budget_file.with_suffix(f"{budget_file.suffix}.tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, budget_file)


def _count_ledger_trials_today_db(conn: sqlite3.Connection, table_name: str, utc_date: str) -> int:
    sql = (
        f"SELECT COUNT(*) AS cnt FROM {table_name} "
        "WHERE mode = 'explore' AND substr(created_at, 1, 10) = ?"
    )
    row = conn.execute(sql, (utc_date,)).fetchone()
    return int(row["cnt"]) if row is not None else 0


def _count_ledger_trials_today_api(client: ApiClient, endpoint: str, utc_date: str) -> int:
    listing = client.get_json(endpoint, params={"limit": 500})
    trials = listing.get("trials") if isinstance(listing, dict) else []
    if not isinstance(trials, list):
        return 0
    else:
        pass
    cnt = 0
    for item in trials:
        if (
            isinstance(item, dict)
            and item.get("mode") == "explore"
            and str(item.get("created_at") or "")[:10] == utc_date
        ):
            cnt += 1
        else:
            pass
    return cnt


def _transport_cli_suffix(runtime: CliRuntime) -> str:
    if runtime.use_api() and runtime.api_url:
        return f" --api {runtime.api_url}"
    elif runtime.db_path is not None:
        return f" --db {runtime.db_path}"
    else:
        return ""


def _build_strategy_human_command(
    strategy_id: int,
    *,
    lineage_peeks_used: int,
    runtime: CliRuntime,
) -> str:
    suffix = _transport_cli_suffix(runtime)
    return (
        f"TB_HUMAN_TOKEN=<TB_HUMAN_TOKEN> tb strategies promote-check "
        f"--strategy {strategy_id} --confirm-oos-peek "
        f"--expected-peeks-used {lineage_peeks_used}{suffix}"
    )


def _build_event_human_command(
    family: str,
    event_id: int,
    *,
    oos_peek_count: int,
    runtime: CliRuntime,
) -> str:
    suffix = _transport_cli_suffix(runtime)
    return (
        f"TB_HUMAN_TOKEN=<TB_HUMAN_TOKEN> tb events promote-check "
        f"--family {family} --event {event_id} --confirm-oos-peek "
        f"--expected-peeks-used {oos_peek_count}{suffix}"
    )


def _extract_mc_metrics(
    sim_item: Mapping[str, Any],
) -> tuple[float | None, float | None, float | None]:
    report = sim_item.get("report")
    rep_map = report if isinstance(report, Mapping) else {}
    mdd_p95 = sv._extract_mc_run_mdd_p95_pct(sim_item, rep_map)
    es_95 = _finite_float(rep_map.get("es_95_pct"))
    if es_95 is None:
        tail = rep_map.get("tail_risk")
        if isinstance(tail, Mapping):
            es_95 = _finite_float(tail.get("es_95_pct"))
        else:
            pass
    else:
        pass
    ruin_prob = _finite_float(rep_map.get("ruin_probability_pct"))
    if ruin_prob is None:
        ruin_frac = _finite_float(rep_map.get("ruin_probability"))
        if ruin_frac is not None:
            ruin_prob = round(ruin_frac * 100.0, 4)
        else:
            pass
    else:
        pass
    return mdd_p95, es_95, ruin_prob


# ---------------------------------------------------------------------------
# Strategies Two-Stage Qualify
# ---------------------------------------------------------------------------


def _eval_strategy_prefilter(
    bt_data: Mapping[str, Any],
    *,
    min_sharpe: float,
    max_dd_pct: float,
    min_active_ratio: float,
) -> dict[str, Any]:
    report = bt_data.get("report")
    rep_map = report if isinstance(report, Mapping) else {}
    hac_b = rep_map.get("dev_hac_stage_b")
    sharpe_b = _finite_float(hac_b.get("sr_ann")) if isinstance(hac_b, Mapping) else None
    mdd_frac = _finite_float(rep_map.get("mdd_strat_dev_stage_b_frac"))
    mdd_pct = round(mdd_frac * 100.0, 4) if mdd_frac is not None else None
    act = rep_map.get("dev_activity")
    active_ratio = _finite_float(act.get("e_bar")) if isinstance(act, Mapping) else None
    rg = rep_map.get("reality_gap_dev")
    comp = rg.get("compounded") if isinstance(rg, Mapping) else None
    cagr_b = _finite_float(comp.get("cagr_b")) if isinstance(comp, Mapping) else None
    cagr_b_pct = round(cagr_b * 100.0, 4) if cagr_b is not None else None
    turn_ann = _finite_float(rg.get("annualized_turnover")) if isinstance(rg, Mapping) else None
    breakeven_pass = bool(rep_map.get("breakeven_pass")) if "breakeven_pass" in rep_map else None

    failed: list[str] = []
    if sharpe_b is None:
        failed.append("Dev Stage-B HAC 夏普比率缺失（样本不足或收益序列退化）")
    elif sharpe_b < min_sharpe:
        failed.append(f"Dev Stage-B HAC 夏普 {sharpe_b:.3f} < 预筛下限 {min_sharpe:.3f}")
    else:
        pass

    if mdd_pct is None:
        failed.append("Dev Stage-B 最大回撤缺失")
    elif mdd_pct > max_dd_pct:
        failed.append(f"Dev Stage-B 最大回撤 {mdd_pct:.2f}% > 预筛上限 {max_dd_pct:.2f}%")
    else:
        pass

    if active_ratio is None:
        failed.append("Dev 平均活跃暴露比例缺失")
    elif active_ratio < min_active_ratio:
        failed.append(f"Dev 平均活跃暴露比例 {active_ratio:.3f} < 预筛下限 {min_active_ratio:.3f}")
    else:
        pass

    return {
        "passed": len(failed) == 0,
        "thresholds": {
            "min_sharpe": float(min_sharpe),
            "max_dd_pct": float(max_dd_pct),
            "min_active_ratio": float(min_active_ratio),
        },
        "observed": {
            "dev_sharpe_b": sharpe_b,
            "dev_max_dd_pct": mdd_pct,
            "dev_active_ratio": active_ratio,
            "dev_cagr_b_pct": cagr_b_pct,
            "dev_annualized_turnover": turn_ann,
            "breakeven_pass": breakeven_pass,
        },
        "failed_reasons": failed,
    }


def _find_existing_strategy_api(client: ApiClient, spec_hash: str) -> dict[str, Any] | None:
    listing = client.get_json(
        "/api/strategies",
        params={"include_archived": "false", "limit": 500, "summary": "true"},
    )
    items = listing.get("items") if isinstance(listing, dict) else []
    if not isinstance(items, list):
        return None
    else:
        pass
    matches = [
        it
        for it in items
        if isinstance(it, dict)
        and str(it.get("spec_hash") or "").removeprefix("sha256:").lower() == spec_hash
    ]
    if not matches:
        return None
    else:
        return max(
            matches,
            key=lambda it: (
                1 if it.get("status") == "promoted" else 0,
                int(it.get("version") or 0),
                int(it.get("id") or 0),
            ),
        )


def _find_existing_strategy_db(conn: sqlite3.Connection, spec_hash: str) -> sqlite3.Row | None:
    row = conn.execute(
        """
        SELECT * FROM strategies
        WHERE spec_hash = ? AND status != 'archived'
        ORDER BY CASE WHEN status = 'promoted' THEN 0 ELSE 1 END, version DESC, id DESC
        LIMIT 1
        """,
        (spec_hash,),
    ).fetchone()
    return row


def run_strategies_qualify(
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> QualifyResult:
    """Execute two-stage `tb strategies qualify` over `--db` or `--api` (strictly Dev-only)."""
    _agent_only_headers(runtime)
    _validate_budget_args(args.max_daily_trials)
    if args.max_dd_pct <= 0.0 or args.max_dd_pct > 100.0:
        raise validation_error(
            f"--max-dd-pct 必须在 (0, 100] 区间内，收到 {args.max_dd_pct}",
            code="invalid_threshold",
        )
    else:
        pass
    if args.min_active_ratio < 0.0 or args.min_active_ratio > 1.0:
        raise validation_error(
            f"--min-active-ratio 必须在 [0, 1] 区间内，收到 {args.min_active_ratio}",
            code="invalid_threshold",
        )
    else:
        pass
    if args.mc_paths < 16 or args.mc_horizon < 5:
        raise validation_error(
            "--mc-paths 必须 >= 16 且 --mc-horizon 必须 >= 5",
            code="invalid_mc_params",
        )
    else:
        pass

    as_of_cutoff = strategies_screen.validate_optional_iso_day(args.as_of, param_name="--as-of")
    use_api = api_client is not None or runtime.use_api()
    if not use_api and conn is None:
        raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
    else:
        pass

    raw_spec = _load_json_dict(args.spec, label="策略规格文件")
    try:
        parsed_spec = sp.parse_strategy_spec(raw_spec)
    except (ValueError, sp.StrategySpecError) as exc:
        raise validation_error(str(exc), code="invalid_strategy_spec") from exc

    spec_hash = parsed_spec.spec_hash().lower()
    derived_key = _derive_strategy_key(parsed_spec, args.key)
    max_tol_dd_frac = parsed_spec.max_tolerable_dd_frac()
    max_tol_dd_pct = round(max_tol_dd_frac * 100.0, 4)
    utc_date = now.astimezone(UTC).date().isoformat()
    warnings: list[str] = []

    # ------------------------------------------------------------------
    # Stage 1: Zero-Ledger Dev Descriptive Backtest Pre-Filter
    # ------------------------------------------------------------------
    if use_api:
        client = _agent_api_client(runtime, api_client)
        bt_body: dict[str, Any] = {"spec": raw_spec}
        if as_of_cutoff is not None:
            bt_body["as_of"] = as_of_cutoff
        else:
            pass
        bt_data = dict(client.request_json("POST", "/api/strategies/backtest", json_body=bt_body))
        db_gen: int | None = None
    else:
        assert conn is not None
        client = None
        try:
            res_bt = strategies_screen.build_stateless_strategy_backtest(
                conn, parsed_spec, as_of=as_of_cutoff
            )
        except (ValueError, sp.StrategySpecError) as exc:
            raise validation_error(str(exc), code="strategy_backtest_failed") from exc
        bt_data = res_bt.model_dump()
        db_gen = store.read_generation(conn)

    prefilter = _eval_strategy_prefilter(
        bt_data,
        min_sharpe=float(args.min_sharpe),
        max_dd_pct=float(args.max_dd_pct),
        min_active_ratio=float(args.min_active_ratio),
    )

    dev_start = bt_data.get("dev_start")
    dev_end = bt_data.get("dev_end")
    n_sessions_dev = int(bt_data.get("n_sessions_dev") or 0)
    base_data: dict[str, Any] = {
        "stage": "prefilter_passed" if prefilter["passed"] else "prefilter_rejected",
        "commit_requested": bool(args.commit),
        "ledger_touched": False,
        "promote_ready": False,
        "oos_accessed": False,
        "spec_hash": spec_hash,
        "strategy_id": None,
        "strategy_key": derived_key,
        "strategy_created": False,
        "hypothesis_family": bt_data.get("hypothesis_family"),
        "engine_version": str(
            bt_data.get("engine_version") or sp.engine_version_for_spec(parsed_spec)
        ),
        "protocol_version": str(bt_data.get("protocol_version") or sp.STRATEGY_PROTOCOL_VERSION),
        "dev_start": dev_start,
        "dev_end": dev_end,
        "oos_start": str(bt_data.get("oos_start") or verify_core.FINAL_OOS_START),
        "n_sessions_dev": n_sessions_dev,
        "prefilter": prefilter,
        "budget": {
            "max_daily_trials": args.max_daily_trials,
            "budget_file": str(args.budget_file) if args.budget_file is not None else None,
            "utc_date": utc_date,
            "trials_used_before": 0,
            "trials_used_after": 0,
            "blocked": False,
        },
        "stage2": None,
        "failing_gates": [],
        "lineage_peeks_used": 0,
        "human_next_command": None,
    }

    if not prefilter["passed"]:
        base_data["failing_gates"] = [
            {"code": "prefilter_rejected", "reason": r} for r in prefilter["failed_reasons"]
        ]
        return dev_end, base_data, warnings, db_gen, False
    else:
        pass

    if not bool(args.commit):
        return dev_end, base_data, warnings, db_gen, False
    else:
        pass

    if runtime.dry_run:
        warnings.append(
            "dry-run 模式跳过 Stage 2 写库（未创建策略、未写入 strategy_trials 与 simulation_runs）"
        )
        return dev_end, base_data, warnings, db_gen, False
    else:
        pass

    # ------------------------------------------------------------------
    # Stage 2: Budget-Capped Idempotent D2 Qualification (Agent-Only, Dev-Only)
    # ------------------------------------------------------------------
    # Check if strategy & fresh explore already exist before consuming daily budget.
    existing_strat_id: int | None = None
    existing_strat_key: str | None = None
    existing_strat_obj: dict[str, Any] | None = None
    if use_api:
        assert client is not None
        found = _find_existing_strategy_api(client, spec_hash)
        if found is not None:
            existing_strat_id = int(found["id"])
            existing_strat_key = str(found["key"])
            existing_strat_obj = dict(client.get_json(f"/api/strategies/{existing_strat_id}"))
        else:
            pass
    else:
        assert conn is not None
        found_row = _find_existing_strategy_db(conn, spec_hash)
        if found_row is not None:
            existing_strat_id = int(found_row["id"])
            existing_strat_key = str(found_row["key"])
            existing_strat_obj = strategies_screen.get_strategy_endpoint(
                existing_strat_id, conn, now
            ).model_dump()
        else:
            pass

    existing_trial = (
        existing_strat_obj.get("latest_trial") if isinstance(existing_strat_obj, dict) else None
    )
    can_reuse_explore = (
        not bool(args.force_explore)
        and isinstance(existing_trial, dict)
        and existing_trial.get("mode") == "explore"
        and str(existing_trial.get("protocol_version") or "") == sp.STRATEGY_PROTOCOL_VERSION
        and str(existing_strat_obj.get("promote_block_code") or "") != "stale_data_fingerprint"
    )

    file_used = _read_budget_file_count(args.budget_file, utc_date, "strategies_trials")
    if args.max_daily_trials is not None:
        if use_api:
            assert client is not None
            ledger_used = _count_ledger_trials_today_api(client, "/api/strategies/trials", utc_date)
        else:
            assert conn is not None
            ledger_used = _count_ledger_trials_today_db(conn, "strategy_trials", utc_date)
        used_before = max(file_used, ledger_used)
    else:
        used_before = file_used

    base_data["budget"]["trials_used_before"] = used_before
    base_data["budget"]["trials_used_after"] = used_before

    if (
        not can_reuse_explore
        and args.max_daily_trials is not None
        and used_before >= int(args.max_daily_trials)
    ):
        base_data["stage"] = "budget_exhausted"
        base_data["budget"]["blocked"] = True
        base_data["failing_gates"] = [
            {
                "code": "daily_trial_budget_reached",
                "reason": (
                    f"UTC {utc_date} 策略试验预算已耗尽（{used_before}/{args.max_daily_trials}），"
                    "已阻断写入 strategy_trials 以保护 FDR"
                ),
            }
        ]
        warnings.append("DAILY_TRIAL_BUDGET_REACHED: 已跳过 Stage 2 账本写入")
        return dev_end, base_data, warnings, db_gen, False
    else:
        pass

    # Step 2.1: Idempotently ensure strategy record exists.
    if existing_strat_id is not None:
        strategy_id = existing_strat_id
        strategy_key = existing_strat_key or derived_key
        strategy_created = False
    else:
        create_req = _parse_pydantic(
            strategies_screen.StrategyCreateRequest,
            {"key": derived_key, "spec": raw_spec},
        )
        if use_api:
            assert client is not None
            created = dict(
                client.request_json(
                    "POST",
                    "/api/strategies",
                    json_body=create_req.model_dump(exclude_unset=True),
                )
            )
        else:
            assert conn is not None
            try:
                created = strategies_screen.create_strategy_endpoint(
                    create_req, conn, now, _agent_local_request(runtime)
                ).model_dump()
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
        strategy_id = int(created["id"])
        strategy_key = str(created["key"])
        strategy_created = True

    base_data["strategy_id"] = strategy_id
    base_data["strategy_key"] = strategy_key
    base_data["strategy_created"] = strategy_created

    # Step 2.2: Run or reuse Dev `explore` (strictly mode="explore", actor="agent", ZERO OOS!).
    ledger_touched = False
    explore_replayed = False
    if can_reuse_explore and isinstance(existing_trial, dict):
        trial_obj = dict(existing_trial)
        explore_replayed = True
    else:
        trial_req = _parse_pydantic(
            strategies_screen.StrategyTrialCreateRequest,
            {
                "strategy_id": strategy_id,
                "mode": "explore",
                "actor": "agent",
                "actor_id": runtime.actor.id,
            },
        )
        if use_api:
            assert client is not None
            trial_resp = dict(
                client.request_json(
                    "POST",
                    "/api/strategies/trials",
                    json_body=trial_req.model_dump(exclude_none=True),
                )
            )
        else:
            assert conn is not None
            try:
                trial_resp = strategies_screen.run_strategy_trial_endpoint(
                    trial_req, conn, now, _agent_local_request(runtime)
                ).model_dump()
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
        trial_obj = dict(trial_resp.get("trial") or {})
        ledger_touched = True
        _write_budget_file_increment(args.budget_file, utc_date, "strategies_trials")
        base_data["budget"]["trials_used_after"] = used_before + 1

    base_data["ledger_touched"] = ledger_touched

    # Step 2.3: Dev `math metrics` + Dev `math regime-matrix` (strictly dev_only).
    math_metrics_data: dict[str, Any] | None = None
    regime_matrix_data: dict[str, Any] | None = None
    try:
        metrics_req = qapi.MathMetricsRequest.model_validate(
            {
                "strategy_id": strategy_id,
                "sr_benchmark_ann": sv.DEV_MIN_TRL_SR_BENCHMARK_ANN,
                "alpha": sv.DEV_MIN_TRL_ALPHA,
                "use_hac": True,
                "top_n": 3,
            }
        )
        if use_api:
            assert client is not None
            math_metrics_data = dict(
                client.request_json(
                    "POST",
                    "/api/math/metrics",
                    json_body=metrics_req.model_dump(exclude_none=True),
                )
            )
        else:
            assert conn is not None
            math_metrics_data = dict(qapi.compute_math_metrics_endpoint(metrics_req, conn))
    except (CliError, HTTPException, ValueError) as exc:
        if isinstance(exc, CliError) and exc.exit_code in (14, 20, 21):
            raise
        else:
            warnings.append(f"Dev math metrics 计算跳过/异常：{exc}")
            math_metrics_data = {"ok": False, "error": str(exc)}

    try:
        reg_req = qapi.MathRegimeMatrixRequest.model_validate(
            {
                "strategy_id": strategy_id,
                "basis": "vix_hybrid",
                "split": "dev_only",
                "include_cross_asset": False,
                "min_regime_covered_sessions": sv.REGIME_COLLAPSE_MIN_SESSIONS,
            }
        )
        if use_api:
            assert client is not None
            regime_matrix_data = dict(
                client.request_json(
                    "POST",
                    "/api/math/regime-matrix",
                    json_body=reg_req.model_dump(exclude_none=True),
                )
            )
        else:
            assert conn is not None
            regime_matrix_data = qapi.compute_math_regime_matrix_endpoint(
                reg_req, conn
            ).model_dump()
    except (CliError, HTTPException, ValueError) as exc:
        if isinstance(exc, CliError) and exc.exit_code in (14, 20, 21):
            raise
        else:
            warnings.append(f"Dev regime-matrix 计算跳过/异常：{exc}")
            regime_matrix_data = {"ok": False, "error": str(exc)}

    # Step 2.4: Run & persist all 3 required Dev-only Monte Carlo stress suites (`--save`).
    mc_runs_summary: dict[str, dict[str, Any]] = {}
    worst_mc_engine: str | None = None
    worst_mc_mdd_p95: float | None = None
    mc_all_present = True
    mc_all_within_dd = True

    for slot, extra_cfg in _REQUIRED_MC_RUNS:
        sim_body: dict[str, Any] = {
            "strategy_id": strategy_id,
            "split": "dev_only",
            "n_paths": int(args.mc_paths),
            "horizon_sessions": int(args.mc_horizon),
            "save": True,
            "force_new": False,
            "actor": "agent",
            "actor_id": runtime.actor.id,
            **extra_cfg,
        }
        sim_req = _parse_pydantic(qapi.SimulationRunRequest, sim_body)
        try:
            if use_api:
                assert client is not None
                sim_item = dict(
                    client.request_json(
                        "POST",
                        "/api/simulations",
                        json_body=sim_req.model_dump(exclude_none=True),
                    )
                )
            else:
                assert conn is not None
                sim_item = qapi.execute_simulation(
                    conn, sim_req, now, clock_overridden=True
                ).model_dump()
            mdd_p95, es_95, ruin_prob = _extract_mc_metrics(sim_item)
            passed_dd = mdd_p95 is not None and (mdd_p95 / 100.0) <= max_tol_dd_frac + 1e-11
            if mdd_p95 is None:
                mc_all_present = False
                mc_all_within_dd = False
            else:
                if worst_mc_mdd_p95 is None or mdd_p95 > worst_mc_mdd_p95:
                    worst_mc_mdd_p95 = mdd_p95
                    worst_mc_engine = slot
                else:
                    pass
                if not passed_dd:
                    mc_all_within_dd = False
                else:
                    pass
            mc_runs_summary[slot] = {
                "ok": True,
                "id": sim_item.get("id"),
                "engine": sim_item.get("engine"),
                "scenario_id": sim_item.get("scenario_id"),
                "mdd_p95_pct": mdd_p95,
                "es_95_pct": es_95,
                "ruin_prob_pct": ruin_prob,
                "idempotent_replay": bool(sim_item.get("idempotent_replay", False)),
                "passed_dd_limit": passed_dd,
            }
        except (CliError, HTTPException, ValueError) as exc:
            if isinstance(exc, CliError) and exc.exit_code in (14, 20, 21):
                raise
            else:
                mc_all_present = False
                mc_all_within_dd = False
                warnings.append(f"Dev MC {slot} 失败：{exc}")
                mc_runs_summary[slot] = {
                    "ok": False,
                    "id": None,
                    "engine": slot,
                    "scenario_id": extra_cfg.get("scenario"),
                    "mdd_p95_pct": None,
                    "es_95_pct": None,
                    "ruin_prob_pct": None,
                    "idempotent_replay": False,
                    "passed_dd_limit": False,
                    "error": str(exc),
                }

    # Step 2.5: Refresh strategy record (includes exact D2 Dev gate & promote_eligible).
    if use_api:
        assert client is not None
        refreshed = dict(client.get_json(f"/api/strategies/{strategy_id}"))
    else:
        assert conn is not None
        refreshed = strategies_screen.get_strategy_endpoint(strategy_id, conn, now).model_dump()
        db_gen = store.read_generation(conn)

    trial_rep = trial_obj.get("report")
    trial_rep_map = trial_rep if isinstance(trial_rep, Mapping) else {}
    min_trl_passed = (
        bool(trial_rep_map.get("min_trl_passed")) if "min_trl_passed" in trial_rep_map else None
    )
    min_trl_sessions = _finite_float(trial_rep_map.get("min_trl_sessions"))
    regime_collapse = (
        bool(trial_rep_map.get("regime_collapse_detected"))
        if "regime_collapse_detected" in trial_rep_map
        else None
    )
    worst_vol_key = trial_rep_map.get("worst_vol_regime_key")
    worst_vol_active_pp = _finite_float(trial_rep_map.get("worst_vol_regime_active_cagr_pp"))

    dev_pass = trial_obj.get("dev_pass")
    fdr_pass = refreshed.get("live_fdr_passed")
    fdr_q = _finite_float(refreshed.get("live_fdr_q"))
    p_family = _finite_float(trial_obj.get("p_value"))
    lineage_peeks = int(refreshed.get("lineage_peeks_used") or 0)
    promote_eligible = bool(refreshed.get("promote_eligible", False))
    promote_block_code = refreshed.get("promote_block_code")
    promote_block_reason = refreshed.get("promote_block_reason")

    failing_gates: list[dict[str, str]] = []
    seen_codes: set[str] = set()

    def _add_gate(code: str, reason: str) -> None:
        if code not in seen_codes:
            seen_codes.add(code)
            failing_gates.append({"code": code, "reason": reason})
        else:
            pass

    if dev_pass is not True:
        raw_fails = trial_rep_map.get("fail_reasons")
        detail = (
            "；".join(str(x) for x in raw_fails[:3])
            if isinstance(raw_fails, list) and raw_fails
            else f"explore verdict={trial_obj.get('verdict')}"
        )
        _add_gate("dev_trial_failed", f"Dev 探索检验未通过：{detail}")
    else:
        pass

    if fdr_pass is False:
        _add_gate("fdr_not_passed", f"当前族 Simes+BH FDR 未通过（q={fdr_q}）")
    else:
        pass

    if min_trl_passed is not True:
        _add_gate(
            "dev_min_trl_failed",
            str(
                trial_rep_map.get("min_trl_reason")
                or f"Dev MinTRL 未达标（required={min_trl_sessions} sessions）"
            ),
        )
    else:
        pass

    if regime_collapse is True:
        _add_gate(
            "dev_regime_collapse",
            f"Dev 四态波动分层检测到单一状态塌陷"
            f"（worst={worst_vol_key}, active={worst_vol_active_pp} pp）",
        )
    else:
        pass

    if not mc_all_present:
        missing = [s for s, info in mc_runs_summary.items() if not info.get("ok")]
        _add_gate(
            "dev_mc_incomplete",
            f"必需的 3 项 Dev MC 模拟未全部完成：{', '.join(missing) or '数据不完整'}",
        )
    elif not mc_all_within_dd:
        _add_gate(
            "dev_worst_dd_exceeded",
            (
                f"Dev 最坏 MC 情景 {worst_mc_engine} P95 MaxDD={worst_mc_mdd_p95:.2f}% "
                f"超过风险上限 {max_tol_dd_pct:.2f}%"
            ),
        )
    else:
        pass

    if not promote_eligible:
        b_code = str(promote_block_code or "promote_not_eligible")
        b_reason = str(promote_block_reason or "服务端 promote_eligible=false")
        _add_gate(b_code, b_reason)
    else:
        pass

    promote_ready = promote_eligible and len(failing_gates) == 0
    human_cmd = (
        _build_strategy_human_command(
            strategy_id,
            lineage_peeks_used=lineage_peeks,
            runtime=runtime,
        )
        if promote_ready
        else None
    )

    base_data["stage"] = "qualified" if promote_ready else "qualification_failed"
    base_data["promote_ready"] = promote_ready
    base_data["hypothesis_family"] = (
        refreshed.get("hypothesis_family") or base_data["hypothesis_family"]
    )
    base_data["lineage_peeks_used"] = lineage_peeks
    base_data["failing_gates"] = failing_gates
    base_data["human_next_command"] = human_cmd
    base_data["stage2"] = {
        "executed": True,
        "explore_replayed": explore_replayed,
        "trial_id": trial_obj.get("id"),
        "trial_verdict": trial_obj.get("verdict"),
        "dev_pass": dev_pass,
        "fdr_pass": fdr_pass,
        "fdr_q": fdr_q,
        "p_family": p_family,
        "min_trl_passed": min_trl_passed,
        "min_trl_sessions": min_trl_sessions,
        "regime_collapse_detected": regime_collapse,
        "worst_vol_regime_key": worst_vol_key,
        "worst_vol_regime_active_cagr_pp": worst_vol_active_pp,
        "math_metrics": math_metrics_data,
        "regime_matrix": regime_matrix_data,
        "max_tolerable_dd_pct": max_tol_dd_pct,
        "mc_runs": mc_runs_summary,
        "worst_mc_engine": worst_mc_engine,
        "worst_mc_mdd_p95_pct": worst_mc_mdd_p95,
        "mc_dd_limit_passed": mc_all_present and mc_all_within_dd,
    }
    return dev_end, base_data, warnings, db_gen, explore_replayed


# ---------------------------------------------------------------------------
# Events Two-Stage Qualify
# ---------------------------------------------------------------------------


def _eval_event_prefilter(
    v2_dict: Mapping[str, Any],
    gate_dict: Mapping[str, Any] | None,
    *,
    min_episodes: int,
    min_excess_pp: float,
) -> dict[str, Any]:
    n_ep_raw = v2_dict.get("n_episodes_dev")
    n_ep = int(n_ep_raw) if isinstance(n_ep_raw, int) and not isinstance(n_ep_raw, bool) else 0
    stat_obs = _finite_float(v2_dict.get("stat_obs"))
    med_exc = _finite_float(v2_dict.get("median_excess_pp"))
    same_sign = v2_dict.get("same_sign")
    same_sign_cnt = (
        int(same_sign.get("count"))
        if isinstance(same_sign, Mapping) and isinstance(same_sign.get("count"), int)
        else 0
    )
    gate_passed = bool(gate_dict.get("passed")) if isinstance(gate_dict, Mapping) else None

    failed: list[str] = []
    if n_ep < min_episodes:
        failed.append(f"Dev 独立事件轮次 {n_ep} < 预筛下限 {min_episodes}")
    else:
        pass
    if stat_obs is None:
        failed.append("Dev 状态格子超额均值 stat_obs 缺失")
    elif stat_obs < min_excess_pp:
        failed.append(f"Dev 同向超额均值 {stat_obs:.2f} pp < 预筛下限 {min_excess_pp:.2f} pp")
    else:
        pass

    return {
        "passed": len(failed) == 0,
        "thresholds": {
            "min_episodes": int(min_episodes),
            "min_excess_pp": float(min_excess_pp),
        },
        "observed": {
            "n_episodes_dev": n_ep,
            "stat_obs_pp": stat_obs,
            "median_excess_pp": med_exc,
            "same_sign_count": same_sign_cnt,
            "gate_passed": gate_passed,
        },
        "failed_reasons": failed,
    }


def _find_existing_event_api(
    client: ApiClient,
    *,
    spec_hash: str,
    event_key: str,
) -> dict[str, Any] | None:
    listing = client.get_json("/api/events", params={"include_archived": "false"})
    items = listing.get("events") if isinstance(listing, dict) else []
    if not isinstance(items, list):
        return None
    else:
        pass
    by_hash = [
        it
        for it in items
        if isinstance(it, dict) and str(it.get("spec_hash") or "").lower() == spec_hash
    ]
    if by_hash:
        return max(
            by_hash,
            key=lambda it: (
                1 if it.get("status") == "published" else 0,
                int(it.get("version") or 0),
                int(it.get("id") or 0),
            ),
        )
    else:
        return None


def _find_existing_event_db(
    conn: sqlite3.Connection,
    *,
    spec_hash: str,
    refs: Mapping[str, ev.EventSpec],
    series_keys: frozenset[str],
    state_keys: frozenset[str],
) -> sqlite3.Row | None:
    rows = conn.execute(
        """
        SELECT * FROM events
        WHERE status != 'archived'
        ORDER BY CASE WHEN status = 'published' THEN 0 ELSE 1 END, version DESC, id DESC
        """
    ).fetchall()
    for row in rows:
        try:
            stored = ev.validate_spec(
                ev.spec_from_dict(json.loads(str(row["definition"]))),
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                known_event_keys=frozenset(refs.keys()),
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
            if ev.compute_spec_hash(stored, referenced_events=refs).lower() == spec_hash:
                return row
            else:
                pass
        except (ValueError, json.JSONDecodeError):
            continue
    return None


def run_events_qualify(
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> QualifyResult:
    """Execute two-stage `tb events qualify` over `--db` or `--api` (strictly Dev-only)."""
    _agent_only_headers(runtime)
    _validate_budget_args(args.max_daily_trials)
    if args.min_episodes < 0:
        raise validation_error(
            f"--min-episodes 必须 >= 0，收到 {args.min_episodes}",
            code="invalid_threshold",
        )
    else:
        pass

    as_of_cutoff = strategies_screen.validate_optional_iso_day(args.as_of, param_name="--as-of")
    use_api = api_client is not None or runtime.use_api()
    if not use_api and conn is None:
        raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
    else:
        pass

    raw_obj = _load_json_dict(args.spec, label="事件规格文件")
    create_req = _parse_pydantic(events_screen.EventCreateRequest, raw_obj)
    series_keys, state_keys = events_screen.catalog_keys()
    try:
        parsed_spec = ev.spec_from_dict(create_req.model_dump())
    except ValueError as exc:
        raise validation_error(str(exc), code="invalid_event_spec") from exc

    family = args.family.strip() if args.family and args.family.strip() else parsed_spec.key
    utc_date = now.astimezone(UTC).date().isoformat()
    warnings: list[str] = []

    dev_start: str | None = None
    dev_end: str | None = None
    existing_event_id: int | None = None
    temp_created_event_id: int | None = None
    keep_temp_api_draft = False
    existing_event_obj: dict[str, Any] | None = None
    client: ApiClient | None = None

    def _cleanup_temp_api_draft() -> None:
        nonlocal temp_created_event_id
        if (
            use_api
            and not keep_temp_api_draft
            and temp_created_event_id is not None
            and client is not None
        ):
            draft_id = temp_created_event_id
            temp_created_event_id = None
            with contextlib.suppress(CliError):
                client.request_json("POST", f"/api/events/{draft_id}/archive")
        else:
            pass

    try:
        if use_api:
            client = _agent_api_client(runtime, api_client)
            db_gen: int | None = None
            if as_of_cutoff is not None:
                warnings.append("HTTP API 模式事件预筛按服务端完整 Dev 区间执行（忽略 --as-of）")
            else:
                pass
            try:
                validated_local = ev.validate_spec(
                    parsed_spec,
                    available_series=series_keys,
                    eligible_series=series_keys,
                    available_states=state_keys,
                    known_event_keys=frozenset(),
                    allowed_targets=EVENT_TARGET_SYMBOLS,
                )
                spec_hash = ev.compute_spec_hash(validated_local, referenced_events={}).lower()
            except ValueError as exc:
                raise validation_error(str(exc), code="invalid_event_spec") from exc

            found = _find_existing_event_api(client, spec_hash=spec_hash, event_key=parsed_spec.key)
            if found is not None:
                existing_event_id = int(found["id"])
                bt_resp = dict(
                    client.request_json("POST", f"/api/events/{existing_event_id}/backtest")
                )
                existing_event_obj = dict(bt_resp.get("event") or found)
                rep_dict = dict(bt_resp.get("report") or {})
            elif runtime.dry_run:
                warnings.append(
                    "dry-run 模式在 --api 下不对未入库事件创建远端草稿；仅完成本地规格校验"
                )
                dry_data = {
                    "stage": "prefilter_rejected",
                    "commit_requested": bool(args.commit),
                    "ledger_touched": False,
                    "promote_ready": False,
                    "oos_accessed": False,
                    "spec_hash": spec_hash,
                    "event_id": None,
                    "event_key": parsed_spec.key,
                    "event_created": False,
                    "hypothesis_family": family,
                    "events_version": ev.EVENTS_VERSION,
                    "dev_start": None,
                    "dev_end": None,
                    "oos_start": ev.FINAL_OOS_START,
                    "prefilter": {
                        "passed": False,
                        "thresholds": {
                            "min_episodes": int(args.min_episodes),
                            "min_excess_pp": float(args.min_excess_pp),
                        },
                        "observed": {
                            "n_episodes_dev": 0,
                            "stat_obs_pp": None,
                            "median_excess_pp": None,
                            "same_sign_count": 0,
                            "gate_passed": None,
                        },
                        "failed_reasons": ["dry-run --api 模式跳过远端草稿创建与回测"],
                    },
                    "budget": {
                        "max_daily_trials": args.max_daily_trials,
                        "budget_file": (
                            str(args.budget_file) if args.budget_file is not None else None
                        ),
                        "utc_date": utc_date,
                        "trials_used_before": 0,
                        "trials_used_after": 0,
                        "blocked": False,
                    },
                    "stage2": None,
                    "failing_gates": [
                        {
                            "code": "dry_run_skipped",
                            "reason": "dry-run --api 模式未创建远端事件草稿，无法执行回测",
                        }
                    ],
                    "oos_peek_count": 0,
                    "human_next_command": None,
                }
                return None, dry_data, warnings, None, False
            else:
                # Create draft -> Dev-only descriptive backtest (ZERO event_trials rows!).
                # If rejected, non-commit, or an HTTP error occurs before Stage 2 commits,
                # the enclosing `finally` soft-archives the temporary draft cleanly.
                created_ev = dict(
                    client.request_json("POST", "/api/events", json_body=create_req.model_dump())
                )
                temp_created_event_id = int(created_ev["id"])
                bt_resp = dict(
                    client.request_json("POST", f"/api/events/{temp_created_event_id}/backtest")
                )
                existing_event_obj = dict(bt_resp.get("event") or created_ev)
                rep_dict = dict(bt_resp.get("report") or {})
                if isinstance(existing_event_obj.get("spec_hash"), str):
                    spec_hash = str(existing_event_obj["spec_hash"]).lower()
                else:
                    pass

            v2_dict = dict(rep_dict.get("protocol_v2") or {})
            gate_dict = rep_dict.get("gate") if isinstance(rep_dict.get("gate"), Mapping) else None
            dev_range = v2_dict.get("dev_range")
            if isinstance(dev_range, Mapping):
                dev_start = dev_range.get("start")
                dev_end = dev_range.get("end")
            else:
                pass
        else:
            assert conn is not None
            client = None
            refs, _, _ = events_screen._latest_specs_and_versions(conn)
            known_keys = frozenset(refs.keys())
            try:
                validated_spec = ev.validate_spec(
                    parsed_spec,
                    available_series=series_keys,
                    eligible_series=series_keys,
                    available_states=state_keys,
                    known_event_keys=known_keys,
                    allowed_targets=EVENT_TARGET_SYMBOLS,
                )
            except ValueError as exc:
                raise validation_error(str(exc), code="invalid_event_spec") from exc

            spec_hash = ev.compute_spec_hash(validated_spec, referenced_events=refs).lower()
            needed = events_screen._collect_needed_readings(validated_spec, refs)
            inputs = events_screen.load_event_inputs(
                conn,
                needed_readings=needed,
                target_symbol=validated_spec.target_symbol,
            )
            dev_last_day = (date.fromisoformat(ev.FINAL_OOS_START) - timedelta(days=1)).isoformat()
            backtest_cutoff = (
                dev_last_day if as_of_cutoff is None else min(as_of_cutoff, dev_last_day)
            )
            target_bench = inputs.benchmark_for(validated_spec.target_symbol)
            rep = ev.backtest_event(
                validated_spec,
                benchmark_prices=target_bench,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=refs,
                as_of=backtest_cutoff,
            )
            v2_rep = ev.validate_event_v2(
                validated_spec,
                benchmark_prices=target_bench,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=refs,
                mode="descriptive",
                oos_start=ev.FINAL_OOS_START,
                as_of=backtest_cutoff,
            )
            v2_dict = ev.validation_v2_to_dict(v2_rep)
            gate_dict = ev.report_to_dict(rep).get("gate")
            dev_range = v2_dict.get("dev_range")
            if isinstance(dev_range, Mapping):
                dev_start = dev_range.get("start")
                dev_end = dev_range.get("end")
            else:
                pass
            db_gen = store.read_generation(conn)

        prefilter = _eval_event_prefilter(
            v2_dict,
            gate_dict,
            min_episodes=int(args.min_episodes),
            min_excess_pp=float(args.min_excess_pp),
        )

        base_data: dict[str, Any] = {
            "stage": "prefilter_passed" if prefilter["passed"] else "prefilter_rejected",
            "commit_requested": bool(args.commit),
            "ledger_touched": False,
            "promote_ready": False,
            "oos_accessed": False,
            "spec_hash": spec_hash,
            "event_id": existing_event_id,
            "event_key": parsed_spec.key,
            "event_created": False,
            "hypothesis_family": family,
            "events_version": ev.EVENTS_VERSION,
            "dev_start": dev_start,
            "dev_end": dev_end,
            "oos_start": ev.FINAL_OOS_START,
            "prefilter": prefilter,
            "budget": {
                "max_daily_trials": args.max_daily_trials,
                "budget_file": str(args.budget_file) if args.budget_file is not None else None,
                "utc_date": utc_date,
                "trials_used_before": 0,
                "trials_used_after": 0,
                "blocked": False,
            },
            "stage2": None,
            "failing_gates": [],
            "oos_peek_count": 0,
            "human_next_command": None,
        }

        if not prefilter["passed"]:
            base_data["failing_gates"] = [
                {"code": "prefilter_rejected", "reason": r} for r in prefilter["failed_reasons"]
            ]
            return dev_end, base_data, warnings, db_gen, False
        else:
            pass

        if not bool(args.commit):
            return dev_end, base_data, warnings, db_gen, False
        else:
            pass

        if runtime.dry_run:
            warnings.append("dry-run 模式跳过 Stage 2 写库（未创建事件、未写入 event_trials）")
            return dev_end, base_data, warnings, db_gen, False
        else:
            pass

        # ------------------------------------------------------------------
        # Stage 2: Budget-Capped Idempotent Event Explore (Agent-Only, Dev-Only)
        # ------------------------------------------------------------------
        if not use_api:
            assert conn is not None
            refs_s2, _, _ = events_screen._latest_specs_and_versions(conn)
            found_row = _find_existing_event_db(
                conn,
                spec_hash=spec_hash,
                refs=refs_s2,
                series_keys=series_keys,
                state_keys=state_keys,
            )
            if found_row is not None:
                existing_event_id = int(found_row["id"])
                existing_event_obj = events_screen.get_event_endpoint(
                    existing_event_id, conn
                ).model_dump()
            else:
                pass
        else:
            pass

        existing_trial = (
            existing_event_obj.get("latest_trial") if isinstance(existing_event_obj, dict) else None
        )
        can_reuse_explore = (
            not bool(args.force_explore)
            and isinstance(existing_trial, dict)
            and existing_trial.get("mode") == "explore"
            and str(existing_trial.get("events_version") or "") == ev.EVENTS_VERSION
            and str(existing_trial.get("hypothesis_family") or "") == family
        )

        file_used = _read_budget_file_count(args.budget_file, utc_date, "events_trials")
        if args.max_daily_trials is not None:
            if use_api:
                assert client is not None
                ledger_used = _count_ledger_trials_today_api(client, "/api/events/trials", utc_date)
            else:
                assert conn is not None
                ledger_used = _count_ledger_trials_today_db(conn, "event_trials", utc_date)
            used_before = max(file_used, ledger_used)
        else:
            used_before = file_used

        base_data["budget"]["trials_used_before"] = used_before
        base_data["budget"]["trials_used_after"] = used_before

        if (
            not can_reuse_explore
            and args.max_daily_trials is not None
            and used_before >= int(args.max_daily_trials)
        ):
            base_data["stage"] = "budget_exhausted"
            base_data["budget"]["blocked"] = True
            base_data["failing_gates"] = [
                {
                    "code": "daily_trial_budget_reached",
                    "reason": (
                        f"UTC {utc_date} 事件试验预算已耗尽"
                        f"（{used_before}/{args.max_daily_trials}），"
                        "已阻断写入 event_trials 以保护 FDR"
                    ),
                }
            ]
            warnings.append("DAILY_TRIAL_BUDGET_REACHED: 已跳过 Stage 2 账本写入")
            return dev_end, base_data, warnings, db_gen, False
        else:
            pass

        # Step 2.1: Ensure event exists.
        if existing_event_id is not None:
            event_id = existing_event_id
            event_created = False
        elif temp_created_event_id is not None:
            event_id = temp_created_event_id
            event_created = True
        else:
            assert conn is not None
            try:
                created_ev_model = events_screen.create_event_endpoint(create_req, conn, now)
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            event_id = int(created_ev_model.id)
            event_created = True

        base_data["event_id"] = event_id
        base_data["event_created"] = event_created

        # Step 2.2: Run or reuse Dev `explore` (strictly mode="explore", actor="agent", ZERO OOS!).
        ledger_touched = False
        explore_replayed = False
        if can_reuse_explore and isinstance(existing_trial, dict):
            trial_obj = dict(existing_trial)
            explore_replayed = True
            keep_temp_api_draft = True
        else:
            trial_req = _parse_pydantic(
                events_screen.EventTrialCreateRequest,
                {
                    "hypothesis_family": family,
                    "event_id": event_id,
                    "mode": "explore",
                    "actor": "agent",
                    "actor_id": runtime.actor.id,
                },
            )
            if use_api:
                assert client is not None
                trial_resp = dict(
                    client.request_json(
                        "POST",
                        "/api/events/trials",
                        json_body=trial_req.model_dump(exclude_none=True),
                    )
                )
            else:
                assert conn is not None
                try:
                    trial_resp = events_screen.run_event_trial_endpoint(
                        trial_req, conn, now, _agent_local_request(runtime)
                    ).model_dump()
                except HTTPException as exc:
                    raise from_http_status(exc.status_code, str(exc.detail)) from exc
            keep_temp_api_draft = True
            trial_obj = dict(trial_resp.get("trial") or {})
            ledger_touched = True
            _write_budget_file_increment(args.budget_file, utc_date, "events_trials")
            base_data["budget"]["trials_used_after"] = used_before + 1

        base_data["ledger_touched"] = ledger_touched

        # Step 2.3: Refresh authoritative EventRecordModel for promote_eligible verdict.
        if use_api:
            assert client is not None
            refreshed = dict(client.get_json(f"/api/events/{event_id}"))
        else:
            assert conn is not None
            refreshed = events_screen.get_event_endpoint(event_id, conn).model_dump()
            db_gen = store.read_generation(conn)

        dev_pass = trial_obj.get("dev_pass")
        fdr_pass = refreshed.get("live_fdr_passed")
        fdr_q = _finite_float(refreshed.get("live_fdr_q"))
        p_value = _finite_float(trial_obj.get("p_value"))
        oos_peeks = int(refreshed.get("oos_peek_count") or 0)
        promote_eligible = bool(refreshed.get("promote_eligible", False))
        promote_block_reason = refreshed.get("promote_block_reason")

        failing_gates: list[dict[str, str]] = []
        seen_codes: set[str] = set()

        def _add_ev_gate(code: str, reason: str) -> None:
            if code not in seen_codes:
                seen_codes.add(code)
                failing_gates.append({"code": code, "reason": reason})
            else:
                pass

        if dev_pass is not True:
            rep_map = trial_obj.get("report")
            raw_fails = rep_map.get("failure_reasons") if isinstance(rep_map, Mapping) else None
            detail = (
                "；".join(str(x) for x in raw_fails[:3])
                if isinstance(raw_fails, list) and raw_fails
                else f"explore verdict={trial_obj.get('verdict')}"
            )
            _add_ev_gate("dev_trial_failed", f"事件 Dev 探索检验未通过：{detail}")
        else:
            pass

        if fdr_pass is False:
            _add_ev_gate("fdr_not_passed", f"事件族 Simes+BH FDR 未通过（q={fdr_q}）")
        else:
            pass

        if not promote_eligible:
            _add_ev_gate(
                "promote_not_eligible",
                str(promote_block_reason or "服务端 promote_eligible=false"),
            )
        else:
            pass

        promote_ready = promote_eligible and len(failing_gates) == 0
        human_cmd = (
            _build_event_human_command(
                family,
                event_id,
                oos_peek_count=oos_peeks,
                runtime=runtime,
            )
            if promote_ready
            else None
        )

        base_data["stage"] = "qualified" if promote_ready else "qualification_failed"
        base_data["promote_ready"] = promote_ready
        base_data["oos_peek_count"] = oos_peeks
        base_data["failing_gates"] = failing_gates
        base_data["human_next_command"] = human_cmd
        base_data["stage2"] = {
            "executed": True,
            "explore_replayed": explore_replayed,
            "trial_id": trial_obj.get("id"),
            "trial_verdict": trial_obj.get("verdict"),
            "dev_pass": dev_pass,
            "fdr_pass": fdr_pass,
            "fdr_q": fdr_q,
            "p_value": p_value,
            "n_episodes_dev": trial_obj.get("n_episodes_dev"),
            "stat_obs_pp": _finite_float(trial_obj.get("stat_obs")),
        }
        return dev_end, base_data, warnings, db_gen, explore_replayed
    finally:
        _cleanup_temp_api_draft()


# ---------------------------------------------------------------------------
# Markdown Renderer
# ---------------------------------------------------------------------------


def qualify_markdown(payload: dict[str, Any]) -> str:
    cmd = str(payload.get("command") or "qualify")
    d = payload["data"]
    is_strat = cmd == "strategies qualify"
    title = "策略两阶段 Dev 资格核验" if is_strat else "事件两阶段 Dev 资格核验"
    lines = markdown_header(title, payload)
    lines += [
        f"- 阶段结论：`{d['stage']}` · `promote_ready={d['promote_ready']}` · "
        f"`ledger_touched={d['ledger_touched']}` · `oos_accessed={d['oos_accessed']}`",
        f"- 规格哈希：`{d['spec_hash'][:16]}…` · 假设族：`{text(d.get('hypothesis_family'))}`",
        f"- Dev 区间：`{text(d.get('dev_start'))}` → `{text(d.get('dev_end'))}`"
        f"（OOS 封存起点 `{d.get('oos_start')}`）",
    ]
    pre = d["prefilter"]
    obs = pre["observed"]
    thr = pre["thresholds"]
    lines += ["", "## Stage 1 零账本预筛", ""]
    if is_strat:
        lines += table(
            ["指标", "实测", "阈值", "结论"],
            [
                [
                    "Dev Stage-B HAC 夏普",
                    num(obs.get("dev_sharpe_b"), 3),
                    f">= {thr['min_sharpe']:.3f}",
                    "PASS" if pre["passed"] else "检查",
                ],
                [
                    "Dev Stage-B MaxDD",
                    num(obs.get("dev_max_dd_pct"), 2, "%"),
                    f"<= {thr['max_dd_pct']:.2f}%",
                    "PASS" if pre["passed"] else "检查",
                ],
                [
                    "Dev 平均活跃暴露",
                    num(obs.get("dev_active_ratio"), 3),
                    f">= {thr['min_active_ratio']:.3f}",
                    "PASS" if pre["passed"] else "检查",
                ],
                [
                    "Dev Stage-B CAGR",
                    num(obs.get("dev_cagr_b_pct"), 2, "%"),
                    "—",
                    "—",
                ],
            ],
        )
    else:
        lines += table(
            ["指标", "实测", "阈值"],
            [
                ["Dev 独立事件轮次", str(obs.get("n_episodes_dev")), f">= {thr['min_episodes']}"],
                [
                    "Dev 同向超额均值",
                    num(obs.get("stat_obs_pp"), 2, " pp"),
                    f">= {thr['min_excess_pp']:.2f} pp",
                ],
                ["Dev 同向超额中位", num(obs.get("median_excess_pp"), 2, " pp"), "—"],
            ],
        )

    s2 = d.get("stage2")
    if isinstance(s2, dict) and s2.get("executed"):
        lines += ["", "## Stage 2 Dev 验证与 D2 风险门控", ""]
        if is_strat:
            lines += [
                f"- 策略 ID：`#{d.get('strategy_id')}`（`{d.get('strategy_key')}`） · "
                f"Trial：`#{s2.get('trial_id')}` (`{s2.get('trial_verdict')}`)",
                f"- `dev_pass={s2.get('dev_pass')}` · `fdr_pass={s2.get('fdr_pass')}` "
                f"(q={num(s2.get('fdr_q'), 4)}) · `min_trl_passed={s2.get('min_trl_passed')}` · "
                f"`regime_collapse={s2.get('regime_collapse_detected')}`",
                f"- 最坏 MC P95 MaxDD：{num(s2.get('worst_mc_mdd_p95_pct'), 2, '%')} "
                f"（引擎 `{text(s2.get('worst_mc_engine'))}`，"
                f"上限 `{num(s2.get('max_tolerable_dd_pct'), 2, '%')}`）",
                "",
            ]
            mc_rows = []
            for slot, info in (s2.get("mc_runs") or {}).items():
                mc_rows.append(
                    [
                        slot,
                        text(info.get("id")),
                        num(info.get("mdd_p95_pct"), 2, "%"),
                        num(info.get("es_95_pct"), 2, "%"),
                        "PASS" if info.get("passed_dd_limit") else "FAIL",
                    ]
                )
            lines += table(["MC 引擎", "Run ID", "P95 MaxDD", "ES 95%", "回撤上限"], mc_rows)
        else:
            lines += [
                f"- 事件 ID：`#{d.get('event_id')}`（`{d.get('event_key')}`） · "
                f"Trial：`#{s2.get('trial_id')}` (`{s2.get('trial_verdict')}`)",
                f"- `dev_pass={s2.get('dev_pass')}` · `fdr_pass={s2.get('fdr_pass')}` "
                f"(q={num(s2.get('fdr_q'), 4)}) · `p_value={num(s2.get('p_value'), 4)}`",
            ]
    else:
        pass

    fails = d.get("failing_gates") or []
    if fails:
        lines += ["", "## 未通过门控", ""]
        for item in fails:
            lines.append(f"- `{item['code']}`: {item['reason']}")
    else:
        pass

    next_cmd = d.get("human_next_command")
    if next_cmd:
        lines += [
            "",
            "## 人工 OOS 解封命令（仅限人工持 `TB_HUMAN_TOKEN` 执行）",
            "",
            "```bash",
            str(next_cmd),
            "```",
        ]
    else:
        pass

    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"
