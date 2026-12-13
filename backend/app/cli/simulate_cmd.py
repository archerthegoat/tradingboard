"""`tb simulate {run,list,get,compare}`: deterministic Monte Carlo simulation CLI.

Dual-transport (`--db` direct SQLite vs `--api` HTTP JSON), supporting `--save`, `--dry-run`,
`--force-new`, strict Dev-only anti-OOS-oracle protection, and `tb.error/1` exit codes.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from app.cli.envelope import markdown_header, markdown_warnings, num, table, text
from app.cli.errors import data_or_sla_error, from_http_status, validation_error
from app.cli.transport import ApiClient, CliRuntime, read_spec_text
from app.data import store
from app.screens import quant_math_api as qapi

SimResult = tuple[str | None, dict[str, Any], list[str], int | None, bool]


def add_simulate_subcommands(subparsers: argparse._SubParsersAction, add_common) -> None:
    sub_run = subparsers.add_parser(
        "run",
        help="运行确定性非高斯蒙特卡洛模拟（可选 --save 持久化快照）",
        description="运行确定性非高斯蒙特卡洛模拟（可选 --save 持久化快照）",
    )
    add_common(sub_run)
    sub_run.add_argument("--strategy", type=int, default=None, help="策略 ID")
    sub_run.add_argument("--event", type=int, default=None, help="事件 ID")
    sub_run.add_argument(
        "--spec",
        default=None,
        help="可选 JSON 输入文件路径（或 '-' 从 stdin 读取）",
    )
    sub_run.add_argument(
        "--method",
        choices=("block_bootstrap", "cbb", "timing_jitter", "regime_stress", "garch_fhs"),
        default=None,
        help="蒙特卡洛引擎（默认 block_bootstrap）",
    )
    sub_run.add_argument(
        "--scenario",
        choices=("empirical_markov", "crisis_2x_overweight", "vol_shock_onset"),
        default=None,
        help="波动状态压力场景（regime_stress 专用）",
    )
    sub_run.add_argument(
        "--innovations",
        choices=("empirical_fhs", "student_t"),
        default=None,
        help="GARCH 残差抽样方式（garch_fhs 专用）",
    )
    sub_run.add_argument("--student-t-df", type=float, default=None, help="Student-t 自由度")
    sub_run.add_argument("--vol-scale", type=float, default=None, help="GARCH 波动放大倍数")
    sub_run.add_argument("--mean-block-length", type=int, default=None, help="块自助平均块长")
    sub_run.add_argument("--base-friction-bps", type=float, default=None, help="基准单边摩擦 bps")
    sub_run.add_argument("--n-paths", type=int, default=None, help="模拟路径条数（默认 2000）")
    sub_run.add_argument("--horizon", type=int, default=None, help="模拟视界交易日数")
    sub_run.add_argument("--ruin-threshold", type=float, default=None, help="止损/破产回撤阈值 %%")
    sub_run.add_argument(
        "--split",
        choices=("dev_only", "full_unsealed"),
        default=None,
        help="样本划分（未晋升策略/事件强制 dev_only）",
    )
    sub_run.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")
    sub_run.add_argument(
        "--save",
        action="store_true",
        help="持久化快照至 simulation_runs（自动去重；与 --dry-run 同时使用时强制不落盘）",
    )
    sub_run.add_argument(
        "--force-new",
        action="store_true",
        help="忽略去重索引强制新增一条模拟快照记录",
    )

    sub_list = subparsers.add_parser(
        "list",
        help="列出已持久化的蒙特卡洛模拟快照",
        description="列出已持久化的蒙特卡洛模拟快照",
    )
    add_common(sub_list)
    sub_list.add_argument("--strategy", type=int, default=None, help="按策略 ID 过滤")
    sub_list.add_argument("--event", type=int, default=None, help="按事件 ID 过滤")
    sub_list.add_argument("--spec-hash", default=None, help="按 spec_hash 过滤")
    sub_list.add_argument(
        "--engine",
        choices=("block_bootstrap", "cbb", "timing_jitter", "regime_stress", "garch_fhs"),
        default=None,
        help="按引擎类型过滤",
    )
    sub_list.add_argument("--limit", type=int, default=20, help="最多返回条数（默认 20）")

    sub_get = subparsers.add_parser(
        "get",
        help="读取单条模拟快照详情",
        description="读取单条模拟快照详情",
    )
    add_common(sub_get)
    sub_get.add_argument("run_id", type=int, help="模拟快照 ID")

    sub_cmp = subparsers.add_parser(
        "compare",
        help="对比两条模拟快照的分位数与尾险差异（B - A）",
        description="对比两条模拟快照的分位数与尾险差异（B - A）",
    )
    add_common(sub_cmp)
    sub_cmp.add_argument("run_a", type=int, help="基准快照 ID (A)")
    sub_cmp.add_argument("run_b", type=int, help="对比快照 ID (B)")


def _client_for(runtime: CliRuntime, api_client: ApiClient | None) -> ApiClient:
    if api_client is not None:
        return api_client
    else:
        return ApiClient(
            runtime.api_base_url(),
            write_token=runtime.resolve_write_token(),
            actor=runtime.actor.type,
            actor_id=runtime.actor.id,
        )


def _load_optional_spec(raw_spec: str | None) -> dict[str, Any]:
    if raw_spec is None:
        return {}
    else:
        pass
    raw_text = read_spec_text(raw_spec, label="模拟输入规格文件")
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise validation_error(f"无法解析模拟 JSON 规格：{exc}", code="invalid_json") from exc
    if not isinstance(parsed, dict):
        raise validation_error("模拟 JSON 规格顶层必须为对象", code="invalid_json")
    else:
        return parsed


def simulate_needs_write(kind: str, args: argparse.Namespace, runtime: CliRuntime) -> bool:
    return kind == "run" and bool(getattr(args, "save", False)) and not runtime.dry_run


def run_simulate_command(
    kind: str,
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> SimResult:
    """Execute `tb simulate {run,list,get,compare}` via `--db` or `--api`."""
    use_api = api_client is not None or runtime.use_api()
    if not use_api and conn is None:
        raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
    else:
        pass

    if kind == "run":
        spec_dict = _load_optional_spec(getattr(args, "spec", None))
        effective_save = bool(args.save) and not runtime.dry_run
        body: dict[str, Any] = {
            **spec_dict,
            **({"strategy_id": args.strategy} if args.strategy is not None else {}),
            **({"event_id": args.event} if args.event is not None else {}),
            **({"mean_block_length": args.mean_block_length} if args.mean_block_length else {}),
            **({"horizon_sessions": args.horizon} if args.horizon is not None else {}),
            **({"as_of": args.as_of} if args.as_of else {}),
            **({"method": args.method} if args.method is not None else {}),
            **({"scenario": args.scenario} if args.scenario is not None else {}),
            **({"innovations": args.innovations} if args.innovations is not None else {}),
            **({"student_t_df": args.student_t_df} if args.student_t_df is not None else {}),
            **({"vol_scale": args.vol_scale} if args.vol_scale is not None else {}),
            **(
                {"base_friction_bps": args.base_friction_bps}
                if args.base_friction_bps is not None
                else {}
            ),
            **({"n_paths": args.n_paths} if args.n_paths is not None else {}),
            **(
                {"ruin_threshold_pct": args.ruin_threshold}
                if args.ruin_threshold is not None
                else {}
            ),
            **({"split": args.split} if args.split is not None else {}),
            "save": effective_save,
            "force_new": bool(args.force_new),
            "actor": runtime.actor.type,
            "actor_id": runtime.actor.id,
        }
        try:
            req = qapi.SimulationRunRequest.model_validate(body)
        except ValidationError as exc:
            first = exc.errors()[0]
            loc = ".".join(str(p) for p in first.get("loc", ()))
            raise validation_error(f"模拟参数校验失败（{loc}）：{first['msg']}") from exc

        warnings: list[str] = []
        if args.save and runtime.dry_run:
            warnings.append("dry-run 模式已禁用 --save 写库，仅返回内存试算结果")
        else:
            pass

        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST",
                "/api/simulations",
                json_body=req.model_dump(exclude_none=True),
            )
            gen = None
        else:
            assert conn is not None
            try:
                item = qapi.execute_simulation(conn, req, now, clock_overridden=True)
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            except ValueError as exc:
                raise validation_error(str(exc)) from exc
            data = item.model_dump()
            gen = store.read_generation(conn)

        return (
            args.as_of,
            data,
            warnings,
            gen,
            bool(data.get("idempotent_replay", False)),
        )

    elif kind == "list":
        if use_api:
            params: dict[str, Any] = {"limit": args.limit}
            if args.strategy is not None:
                params["strategy_id"] = args.strategy
            else:
                pass
            if args.event is not None:
                params["event_id"] = args.event
            else:
                pass
            if args.spec_hash:
                params["spec_hash"] = args.spec_hash
            else:
                pass
            if args.engine:
                params["engine"] = args.engine
            else:
                pass
            data = _client_for(runtime, api_client).get_json("/api/simulations", params=params)
            gen = None
        else:
            assert conn is not None
            resp = qapi.list_simulations_endpoint(
                conn,
                strategy_id=args.strategy,
                event_id=args.event,
                spec_hash=args.spec_hash,
                engine=args.engine,
                limit=args.limit,
            )
            data = resp.model_dump()
            gen = store.read_generation(conn)
        return None, data, [], gen, False

    elif kind == "get":
        if use_api:
            data = _client_for(runtime, api_client).get_json(f"/api/simulations/{args.run_id}")
            gen = None
        else:
            assert conn is not None
            try:
                data = qapi.get_simulation_endpoint(args.run_id, conn).model_dump()
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            gen = store.read_generation(conn)
        return None, data, [], gen, False

    else:
        if use_api:
            data = _client_for(runtime, api_client).get_json(
                "/api/simulations/compare", params={"a": args.run_a, "b": args.run_b}
            )
            gen = None
        else:
            assert conn is not None
            try:
                data = qapi.compare_simulations_endpoint(conn, args.run_a, args.run_b).model_dump()
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            gen = store.read_generation(conn)
        return None, data, [], gen, False


def simulate_markdown(payload: dict[str, Any]) -> str:
    cmd = payload.get("command", "simulate")
    d = payload["data"]
    lines = markdown_header(f"蒙特卡洛模拟 · {cmd}", payload)
    if cmd == "simulate list":
        items = d.get("items") or []
        lines.append(f"- 快照数：{len(items)}")
        lines.append("")
        if items:
            lines += table(
                ["ID", "引擎", "场景", "划分", "路径数", "视界", "P50 CAGR", "P95 MaxDD"],
                [
                    [
                        str(it["id"]),
                        str(it["engine"]),
                        str(it["scenario_id"]),
                        str(it["split"]),
                        str(it["n_paths"]),
                        str(it["horizon_sessions"]),
                        num((it.get("report") or {}).get("cagr_pct", {}).get("p50"), 2, "%"),
                        num(
                            (it.get("report") or {}).get("max_drawdown_pct", {}).get("p95"), 2, "%"
                        ),
                    ]
                    for it in items
                ],
            )
        else:
            lines.append("暂无模拟快照。")
    elif cmd == "simulate compare":
        deltas = d.get("deltas_b_minus_a") or {}
        lines += [
            f"- 对比：#{d['run_a']['id']} ({d['run_a']['engine']}) → "
            f"#{d['run_b']['id']} ({d['run_b']['engine']})",
            "",
            *table(["指标", "差值 (B - A)"], [[k, num(v, 3)] for k, v in deltas.items()]),
        ]
    else:
        rep = d.get("report") or {}
        cagr = rep.get("cagr_pct") or {}
        mdd = rep.get("max_drawdown_pct") or {}
        lines += [
            f"- ID：`{text(d.get('id'))}` · 引擎：`{d.get('engine')}` · "
            f"场景：`{d.get('scenario_id')}` · 划分：`{d.get('split')}` · "
            f"种子：`{d.get('mc_seed')}`",
            f"- 路径：{d.get('n_paths')} × {d.get('horizon_sessions')} 交易日 · "
            f"已落盘：{'是' if d.get('saved') else '否'}",
            f"- CAGR P05/P50/P95：{num(cagr.get('p05'), 2, '%')} / "
            f"{num(cagr.get('p50'), 2, '%')} / {num(cagr.get('p95'), 2, '%')}",
            f"- MaxDD P50/P95/ES95：{num(mdd.get('p50'), 2, '%')} / "
            f"{num(mdd.get('p95'), 2, '%')} / {num(rep.get('es_95_max_drawdown_pct'), 2, '%')}",
            f"- 风险概率：P(亏损)={num(rep.get('prob_loss'), 3)} · "
            f"P(跑输基准B)={num(rep.get('prob_underperform_bench_b'), 3)} · "
            f"P(止损/破产)={num(rep.get('prob_ruin_or_stopout'), 3)}",
        ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"
