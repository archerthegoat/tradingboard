"""`tb watchlist sync-tv`: stdlib TradingView export parser & `plan+portfolio` watchlist sync."""

from __future__ import annotations

import argparse
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from app.actions import watchlist as watchlist_act
from app.cli.envelope import markdown_header, markdown_warnings, table
from app.cli.errors import CliError, data_or_sla_error, from_http_status, validation_error
from app.cli.transport import ApiClient, CliRuntime, build_read_api_client
from app.data import store

_TOKEN_SPLIT_RE = re.compile(r"[,;\s]+")


def parse_tradingview_text(text: str) -> list[str]:
    """Parse a TradingView TXT/CSV watchlist export into deduplicated clean ticker symbols.

    Strips `###SECTION` header lines/tokens and `EXCHANGE:` prefixes (e.g. `NASDAQ:NVDA -> NVDA`).
    """
    out: list[str] = []
    seen: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("###") or line.startswith("#"):
            continue
        else:
            pass
        for raw_tok in _TOKEN_SPLIT_RE.split(line):
            tok = raw_tok.strip().strip('"').strip("'")
            if not tok or tok.startswith("###") or tok.startswith("#"):
                continue
            else:
                pass
            if ":" in tok:
                _, tok = tok.rsplit(":", 1)
            else:
                pass
            sym = tok.strip().upper()
            if not sym:
                continue
            else:
                pass
            if not watchlist_act.SYMBOL.match(sym):
                raise ValueError(f"TradingView 文件包含无效代码：{raw_tok!r}")
            else:
                pass
            if sym not in seen:
                seen.add(sym)
                out.append(sym)
            else:
                pass
    return out


def parse_tradingview_file(path: str | Path) -> list[str]:
    """Read and parse a TradingView TXT/CSV watchlist file from disk."""
    target = Path(path)
    if not target.is_file():
        raise ValueError(f"文件不存在：{target}")
    else:
        pass
    try:
        raw_text = target.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(f"无法读取文件 {target}：{exc}") from exc
    return parse_tradingview_text(raw_text)


def add_sync_tv_subcommand(wl_actions: argparse._SubParsersAction, add_common) -> None:
    sub_sync = wl_actions.add_parser(
        "sync-tv",
        help="从 TradingView TXT/CSV 同步 plan/portfolio 观察池（portfolio 优先）",
        description="从 TradingView TXT/CSV 导出同步 plan 与 portfolio 观察池",
    )
    add_common(sub_sync)
    sub_sync.add_argument(
        "--plan",
        default=None,
        help="TradingView plan 观察列表导出的 TXT/CSV 文件路径",
    )
    sub_sync.add_argument(
        "--portfolio",
        default=None,
        help="TradingView portfolio 观察列表导出的 TXT/CSV 文件路径（优先级高于 --plan）",
    )
    sub_sync.add_argument(
        "--prune",
        action="store_true",
        help="移除未出现在本次 plan/portfolio 中的旧观察池标的（绝不删除指数行）",
    )


def run_sync_tv(
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> tuple[str | None, dict[str, Any], list[str], int | None, bool]:
    plan_file = getattr(args, "plan", None)
    portfolio_file = getattr(args, "portfolio", None)
    prune = bool(getattr(args, "prune", False))

    if not plan_file and not portfolio_file:
        raise validation_error(
            "参数无效：至少需要指定 --plan 或 --portfolio 之一",
            code="missing_watchlist_file",
        )
    else:
        pass

    try:
        raw_plan = parse_tradingview_file(plan_file) if plan_file else []
        raw_portfolio = parse_tradingview_file(portfolio_file) if portfolio_file else []
        req = watchlist_act.SyncWatchlistRequest(
            plan=raw_plan,
            portfolio=raw_portfolio,
            prune=prune,
        )
    except (ValueError, ValidationError) as exc:
        raise validation_error(f"解析 TradingView 观察列表失败：{exc}") from exc

    plan_resolved, port_resolved = watchlist_act.resolve_sync_precedence(req.plan, req.portfolio)

    if runtime.dry_run:
        gen = store.read_generation(conn) if conn is not None else None
        return (
            None,
            {
                "plan": plan_resolved,
                "portfolio": port_resolved,
                "added": [],
                "moved": [],
                "pruned": [],
                "generation": gen,
                "prune": prune,
                "dry_run": True,
            },
            ["dry-run 模式仅解析并预览，未写入观察池"],
            gen,
            False,
        )
    else:
        pass

    use_api = api_client is not None or runtime.use_api()
    if use_api:
        if api_client is not None:
            client = api_client
        else:
            tok_headers = runtime.resolve_write_headers(privileged=False)
            client = ApiClient(
                runtime.api_base_url(),
                agent_token=tok_headers.get("X-TB-Agent-Token"),
                human_token=tok_headers.get("X-TB-Human-Token"),
                write_token=tok_headers.get("X-TB-Write-Token"),
                actor=runtime.resolve_effective_actor(privileged=False),
                actor_id=runtime.actor.id,
            )
        res_dict = client.request_json(
            "PUT",
            "/api/watchlist/sync",
            json_body=req.model_dump(),
        )
        gen_val = res_dict.get("generation") if isinstance(res_dict, dict) else None
        return None, dict(res_dict), [], gen_val if isinstance(gen_val, int) else None, False
    else:
        if conn is None:
            raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
        else:
            pass
        res_obj = watchlist_act.sync_watchlist(req, conn, now)
        data = res_obj.model_dump()
        return None, data, [], res_obj.generation, False


def sync_tv_markdown(payload: dict[str, Any]) -> str:
    data = payload["data"]
    lines = [
        *markdown_header("TradingView 观察池同步（portfolio > plan）", payload),
        f"- Portfolio：{len(data.get('portfolio', []))} 只 · Plan：{len(data.get('plan', []))} 只",
        f"- 新增：{len(data.get('added', []))} · 变更分组：{len(data.get('moved', []))} "
        f"· 清理：{len(data.get('pruned', []))} · Generation：`{data.get('generation')}`",
        "",
    ]
    rows = [
        ["portfolio", ", ".join(data.get("portfolio", [])) or "—"],
        ["plan", ", ".join(data.get("plan", [])) or "—"],
        ["added", ", ".join(data.get("added", [])) or "—"],
        ["moved", ", ".join(data.get("moved", [])) or "—"],
        ["pruned", ", ".join(data.get("pruned", [])) or "—"],
    ]
    lines.extend(table(["字段", "标的"], rows))
    lines.extend(markdown_warnings(payload.get("warnings", [])))
    return "\n".join(lines).rstrip() + "\n"


def add_triggers_subcommands(wl_actions: argparse._SubParsersAction, add_common) -> None:
    """Register `tb watchlist triggers {list|add|patch|rm}` subcommands."""
    sub_trig = wl_actions.add_parser(
        "triggers",
        help="管理观察池客观价格/估值/技术面触发器（list/add/patch/rm）",
        description="管理观察池客观触发器（严禁包含个人持仓或买卖指令词）",
    )
    trig_actions = sub_trig.add_subparsers(
        dest="trigger_action",
        required=True,
        metavar="<action>",
    )

    sub_list = trig_actions.add_parser(
        "list", help="列出观察池触发器", description="列出观察池触发器"
    )
    add_common(sub_list)
    sub_list.add_argument("--symbol", default=None, help="按标的过滤（如 NVDA）")
    sub_list.add_argument(
        "--all",
        dest="include_inactive",
        action="store_true",
        help="包含已停用（active=0）的触发器（默认仅显示启用中）",
    )

    sub_add = trig_actions.add_parser(
        "add", help="新增观察池触发器", description="新增观察池触发器"
    )
    add_common(sub_add)
    sub_add.add_argument("symbol", help="标的代码（如 NVDA）")
    sub_add.add_argument(
        "--metric",
        required=True,
        choices=watchlist_act.VALID_TRIGGER_METRICS,
        help="监控指标",
    )
    sub_add.add_argument(
        "--op",
        required=True,
        choices=watchlist_act.VALID_TRIGGER_OPS,
        help="比较运算符（lt / le / gt / ge）",
    )
    sub_add.add_argument("--value", required=True, type=float, help="触发阈值（有限数值）")
    sub_add.add_argument("--note", default="", help="客观复核备注（严禁个人持仓/指令词与本机路径）")

    sub_patch = trig_actions.add_parser(
        "patch", help="修改已有观察池触发器", description="修改已有观察池触发器"
    )
    add_common(sub_patch)
    sub_patch.add_argument("trigger_id", type=int, help="触发器 ID")
    sub_patch.add_argument(
        "--op",
        choices=watchlist_act.VALID_TRIGGER_OPS,
        default=None,
        help="新的比较运算符（lt / le / gt / ge）",
    )
    sub_patch.add_argument("--value", type=float, default=None, help="新的触发阈值")
    sub_patch.add_argument("--note", default=None, help="新的客观复核备注")
    active_grp = sub_patch.add_mutually_exclusive_group()
    active_grp.add_argument(
        "--active",
        dest="active_state",
        action="store_const",
        const=True,
        default=None,
        help="启用该触发器",
    )
    active_grp.add_argument(
        "--inactive",
        dest="active_state",
        action="store_const",
        const=False,
        default=None,
        help="停用该触发器",
    )

    sub_rm = trig_actions.add_parser("rm", help="删除观察池触发器", description="删除观察池触发器")
    add_common(sub_rm)
    sub_rm.add_argument("trigger_id", type=int, help="触发器 ID")
    sub_rm.add_argument(
        "--if-exists",
        action="store_true",
        help="触发器不存在时按幂等重放成功返回",
    )


def _write_api_client(runtime: CliRuntime, api_client: ApiClient | None) -> ApiClient:
    if api_client is not None:
        return api_client
    else:
        tok_headers = runtime.resolve_write_headers(privileged=False)
        return ApiClient(
            runtime.api_base_url(),
            agent_token=tok_headers.get("X-TB-Agent-Token"),
            human_token=tok_headers.get("X-TB-Human-Token"),
            write_token=tok_headers.get("X-TB-Write-Token"),
            actor=runtime.resolve_effective_actor(privileged=False),
            actor_id=runtime.actor.id,
        )


def run_triggers(
    action: str,
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> tuple[str | None, dict[str, Any], list[str], int | None, bool]:
    """Execute `tb watchlist triggers {list|add|patch|rm}` over `--db` or `--api`."""
    use_api = api_client is not None or runtime.use_api()

    if action == "list":
        raw_sym = getattr(args, "symbol", None)
        sym_norm = raw_sym.strip().upper() if isinstance(raw_sym, str) and raw_sym.strip() else None
        active_only = not bool(getattr(args, "include_inactive", False))
        if use_api:
            client = api_client if api_client is not None else build_read_api_client(runtime)
            params: dict[str, Any] = {"active_only": "true" if active_only else "false"}
            if sym_norm is not None:
                params["symbol"] = sym_norm
            else:
                pass
            res = client.get_json("/api/watchlist/triggers", params=params)
            items = list(res.get("items", [])) if isinstance(res, dict) else []
            return None, {"items": items, "count": len(items)}, [], None, False
        else:
            if conn is None:
                raise data_or_sla_error(
                    "内部状态异常：缺少数据库连接", code="missing_db_connection"
                )
            else:
                pass
            rows = store.list_watchlist_triggers(conn, symbol=sym_norm, active_only=active_only)
            items = [watchlist_act._trigger_row_to_item(r).model_dump() for r in rows]
            return (
                None,
                {"items": items, "count": len(items)},
                [],
                store.read_generation(conn),
                False,
            )

    elif action == "add":
        try:
            req = watchlist_act.CreateTriggerRequest(
                symbol=str(args.symbol),
                metric=args.metric,
                op=args.op,
                value=float(args.value),
                note=str(getattr(args, "note", "") or ""),
            )
        except (ValueError, ValidationError) as exc:
            raise validation_error(f"触发器参数无效：{exc}") from exc

        if runtime.dry_run:
            gen = store.read_generation(conn) if conn is not None else None
            return (
                None,
                {"trigger": req.model_dump(), "dry_run": True},
                ["dry-run 模式仅校验参数，未写入触发器"],
                gen,
                False,
            )
        else:
            pass

        if use_api:
            client = _write_api_client(runtime, api_client)
            res = client.request_json("POST", "/api/watchlist/triggers", json_body=req.model_dump())
            return None, dict(res), [], None, False
        else:
            if conn is None:
                raise data_or_sla_error(
                    "内部状态异常：缺少数据库连接", code="missing_db_connection"
                )
            else:
                pass
            item = watchlist_act.create_trigger(req, conn, now)
            return None, item.model_dump(), [], store.read_generation(conn), False

    elif action == "patch":
        tid = int(args.trigger_id)
        patch_fields: dict[str, Any] = {}
        if getattr(args, "op", None) is not None:
            patch_fields["op"] = args.op
        else:
            pass
        if getattr(args, "value", None) is not None:
            patch_fields["value"] = float(args.value)
        else:
            pass
        if getattr(args, "note", None) is not None:
            patch_fields["note"] = str(args.note)
        else:
            pass
        active_state = getattr(args, "active_state", None)
        if active_state is not None:
            patch_fields["active"] = bool(active_state)
        else:
            pass

        try:
            req_patch = watchlist_act.UpdateTriggerRequest(**patch_fields)
        except (ValueError, ValidationError) as exc:
            raise validation_error(f"触发器更新参数无效：{exc}") from exc

        if runtime.dry_run:
            gen = store.read_generation(conn) if conn is not None else None
            return (
                None,
                {
                    "id": tid,
                    "patch": req_patch.model_dump(exclude_none=True),
                    "dry_run": True,
                },
                ["dry-run 模式仅校验参数，未修改触发器"],
                gen,
                False,
            )
        else:
            pass

        if use_api:
            client = _write_api_client(runtime, api_client)
            res = client.request_json(
                "PATCH",
                f"/api/watchlist/triggers/{tid}",
                json_body=req_patch.model_dump(exclude_none=True),
            )
            return None, dict(res), [], None, False
        else:
            if conn is None:
                raise data_or_sla_error(
                    "内部状态异常：缺少数据库连接", code="missing_db_connection"
                )
            else:
                pass
            try:
                item = watchlist_act.update_trigger(tid, req_patch, conn, now)
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, item.model_dump(), [], store.read_generation(conn), False

    elif action == "rm":
        tid = int(args.trigger_id)
        if_exists = bool(getattr(args, "if_exists", False))
        if runtime.dry_run:
            gen = store.read_generation(conn) if conn is not None else None
            return (
                None,
                {"id": tid, "deleted": False, "dry_run": True},
                ["dry-run 模式未执行删除"],
                gen,
                False,
            )
        else:
            pass

        if use_api:
            client = _write_api_client(runtime, api_client)
            try:
                client.request_json("DELETE", f"/api/watchlist/triggers/{tid}")
            except CliError as exc:
                if if_exists and exc.http_status == 404:
                    return None, {"id": tid, "deleted": False}, [], None, True
                else:
                    raise
            return None, {"id": tid, "deleted": True}, [], None, False
        else:
            if conn is None:
                raise data_or_sla_error(
                    "内部状态异常：缺少数据库连接", code="missing_db_connection"
                )
            else:
                pass
            try:
                watchlist_act.delete_trigger(tid, conn)
            except HTTPException as exc:
                if if_exists and exc.status_code == 404:
                    return (
                        None,
                        {"id": tid, "deleted": False},
                        [],
                        store.read_generation(conn),
                        True,
                    )
                else:
                    raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, {"id": tid, "deleted": True}, [], store.read_generation(conn), False

    else:
        raise validation_error(f"不支持的触发器子命令：{action!r}")


def triggers_markdown(payload: dict[str, Any]) -> str:
    cmd = str(payload.get("command", "watchlist triggers"))
    data = payload["data"]
    lines = [*markdown_header(f"观察池触发器 · {cmd}", payload), ""]
    if cmd == "watchlist triggers list":
        items = data.get("items", [])
        rows = [
            [
                str(it.get("id", "")),
                str(it.get("symbol", "")),
                str(it.get("metric", "")),
                str(it.get("op", "")),
                str(it.get("value", "")),
                "启用" if it.get("active") else "停用",
                str(it.get("note", "") or "—"),
            ]
            for it in items
        ]
        if rows:
            lines.extend(table(["ID", "标的", "指标", "比较", "阈值", "状态", "备注"], rows))
        else:
            lines.append("当前无观察池触发器。")
    elif cmd == "watchlist triggers rm":
        lines.append(
            f"- 触发器 `#{data.get('id')}`：{'已删除' if data.get('deleted') else '未删除'}"
        )
    else:
        item = data.get("trigger", data)
        rows = [[str(k), str(v)] for k, v in item.items()]
        lines.extend(table(["字段", "值"], rows))
    lines.extend(markdown_warnings(payload.get("warnings", [])))
    return "\n".join(lines).rstrip() + "\n"
