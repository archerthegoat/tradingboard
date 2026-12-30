"""v4 Agent Operations CLI: data sync, watchlist, market sector, valuation history/dossier,
events lifecycle, strategies lifecycle, and gated OOS controls.

Supports dual `--db` (direct SQLite) and `--api` (HTTP JSON) transports, `--dry-run`,
`TB_OOS_PEEK_POLICY`, atomic `expected_peeks_used`, and 10 semantic exit codes.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from contextlib import ExitStack, nullcontext
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException, Response
from pydantic import ValidationError

from app import deps
from app.actions import refresh as refresh_act
from app.actions import watchlist as watchlist_act
from app.cli import dossier as dossier_cli
from app.cli import proto_v16 as proto_v16_cli
from app.cli import qualify as qualify_cli
from app.cli import strategies as strat_cli
from app.cli.envelope import markdown_header, markdown_warnings, num, table, text
from app.cli.errors import (
    CliError,
    auth_required_error,
    data_or_sla_error,
    from_http_status,
    not_found_error,
    validation_error,
)
from app.cli.transport import ApiClient, CliRuntime, read_spec_text
from app.data import (
    cboe,
    cftc,
    cnbc,
    edgar,
    fmp,
    fred,
    massive,
    nasdaq,
    shiller,
    squeezemetrics,
    store,
    yahoo,
)
from app.domain import events as ev
from app.domain import strategy_spec as sp
from app.screens import dossier as dossier_screen
from app.screens import events as events_screen
from app.screens import sectors as sectors_screen
from app.screens import strategies as strategies_screen
from app.screens import valuation as valuation_screen
from app.screens import watchlist as watchlist_screen

OpsResult = tuple[str | None, dict[str, Any], list[str], int | None, bool]


def _make_local_request(
    runtime: CliRuntime, *, clock_overridden: bool = True, privileged: bool = False
) -> Any:
    overrides = {deps.get_now: True} if clock_overridden else {}
    headers: dict[str, str] = {"X-TB-Actor": runtime.resolve_effective_actor(privileged=privileged)}
    headers.update(runtime.resolve_write_headers(privileged=privileged))
    if runtime.actor.id:
        headers["X-TB-Actor-Id"] = runtime.actor.id
    else:
        pass
    return SimpleNamespace(
        headers=headers,
        app=SimpleNamespace(dependency_overrides=overrides),
    )


def _client_for(
    runtime: CliRuntime, api_client: ApiClient | None = None, *, privileged: bool = False
) -> ApiClient:
    if api_client is not None:
        return api_client
    else:
        tok_headers = runtime.resolve_write_headers(privileged=privileged)
        return ApiClient(
            runtime.api_base_url(),
            agent_token=tok_headers.get("X-TB-Agent-Token"),
            human_token=tok_headers.get("X-TB-Human-Token"),
            write_token=tok_headers.get("X-TB-Write-Token"),
            actor=runtime.resolve_effective_actor(privileged=privileged),
            actor_id=runtime.actor.id,
        )


def _split_csv(raw: str | None) -> list[str] | None:
    if raw is None or not raw.strip():
        return None
    else:
        return [s.strip().upper() for s in raw.split(",") if s.strip()]


def _load_json_object(spec_arg: str, *, label: str) -> dict[str, Any]:
    raw_text = read_spec_text(spec_arg, label=label)
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise validation_error(f"无法解析 {label} JSON：{exc}", code="invalid_json") from exc
    if not isinstance(parsed, dict):
        raise validation_error(f"{label} 顶层必须为 JSON 对象", code="invalid_json")
    else:
        return parsed


def _parse_pydantic(model_cls, payload: dict[str, Any]):
    try:
        return model_cls.model_validate(payload)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(p) for p in first.get("loc", ()))
        raise validation_error(f"参数校验失败（{loc}）：{first['msg']}") from exc


def _enforce_cli_oos_policy(runtime: CliRuntime, *, action: str) -> str:
    try:
        return deps.enforce_cli_human_privilege(
            action=action,
            actor=runtime.actor.type,
            explicit_actor=runtime.explicit_actor,
        )
    except HTTPException as exc:
        raise auth_required_error(
            str(exc.detail),
            code="oos_policy_human_only",
            http_status=exc.status_code,
        ) from exc


# ---------------------------------------------------------------------------
# Subparser Registration
# ---------------------------------------------------------------------------


def add_data_ops_subcommands(data_actions: argparse._SubParsersAction, add_common) -> None:
    sub_ref = data_actions.add_parser(
        "refresh", help="刷新核心跟踪标的、宏观、IV 与持仓数据", description="刷新核心跟踪数据"
    )
    add_common(sub_ref)
    sub_ref.add_argument(
        "--source", choices=("massive", "yahoo", "auto", "longbridge", "fmp"), default=None
    )
    sub_ref.add_argument("--force", action="store_true", help="强制刷新")

    sub_sym = data_actions.add_parser(
        "sync-symbols",
        help="按需校验并补拉 1..5 只个股的日线/EDGAR/财报日历",
        description="按需校验并补拉 1..5 只个股的日线/EDGAR/财报日历",
    )
    add_common(sub_sym)
    sub_sym.add_argument("symbols", nargs="+", help="1..5 个股票代码")
    sub_sym.add_argument("--scopes", default="bars,edgar", help="逗号分隔范围：bars,edgar,calendar")
    sub_sym.add_argument("--no-validate-stock", action="store_true", help="跳过远程个股类型校验")
    sub_sym.add_argument("--force", action="store_true", help="强制刷新")

    sub_spx = data_actions.add_parser(
        "sync-spx",
        help="增量刷新 SP500 成分与自定义主题篮子日线",
        description="增量刷新 SP500 成分与自定义主题篮子日线",
    )
    add_common(sub_spx)
    sub_spx.add_argument("--symbols", default=None, help="可选逗号分隔代码子集")
    sub_spx.add_argument(
        "--source", choices=("massive", "yahoo", "auto", "longbridge", "fmp"), default=None
    )
    sub_spx.add_argument("--force", action="store_true", help="强制刷新")
    sub_spx.add_argument("--backfill-limit", type=int, default=25, help="单次短历史回补上限")
    sub_spx.add_argument("--max-symbols", type=int, default=None, help="单次最大处理标的数")

    sub_cu = data_actions.add_parser(
        "catchup", help="幂等补拉滞后或超 SLA 数据集", description="幂等补拉滞后或超 SLA 数据集"
    )
    add_common(sub_cu)
    sub_cu.add_argument(
        "--source", choices=("massive", "yahoo", "auto", "longbridge", "fmp"), default=None
    )
    sub_cu.add_argument("--force", action="store_true", help="强制补拉")

    sub_wk = data_actions.add_parser(
        "sync-weekly",
        help="周度任务：COT、公开 ETF 成分、EDGAR、Shiller 与分红",
        description="周度任务：COT、公开 ETF 成分、EDGAR、Shiller 与分红",
    )
    add_common(sub_wk)
    sub_wk.add_argument("--force", action="store_true", help="强制刷新")
    sub_wk.add_argument("--edgar-symbols", default=None, help="可选逗号分隔 EDGAR 标的")
    sub_wk.add_argument("--dividend-symbols", default=None, help="可选逗号分隔分红标的")

    sub_fn = data_actions.add_parser(
        "sync-fundamentals",
        help="刷新观察池或指定个股 SEC EDGAR（或 FMP）基本面",
        description="刷新观察池或指定个股 SEC EDGAR（或 FMP）基本面",
    )
    add_common(sub_fn)
    sub_fn.add_argument("--symbols", default=None, help="可选逗号分隔代码")
    sub_fn.add_argument("--source", choices=("edgar", "fmp"), default="edgar")
    sub_fn.add_argument("--force", action="store_true", help="强制刷新")

    sub_dv = data_actions.add_parser(
        "sync-dividends",
        help="同步拆股复权现金分红事实与覆盖区间（Yahoo v8）",
        description="同步拆股复权现金分红事实与覆盖区间（Yahoo v8）",
    )
    add_common(sub_dv)
    sub_dv.add_argument("--symbols", default=None, help="可选逗号分隔 ETF 代码")
    sub_dv.add_argument("--force", action="store_true", help="强制全量重拉")

    sub_fl = data_actions.add_parser(
        "sync-flows",
        help="抓取长桥盘中大单/主动流向代理快照",
        description="抓取长桥盘中大单/主动流向代理快照",
    )
    add_common(sub_fl)
    sub_fl.add_argument("--symbols", default=None, help="可选逗号分隔代码")
    sub_fl.add_argument("--force", action="store_true", help="忽略当日已抓快照强制重抓")
    sub_fl.add_argument("--workers", type=int, default=2, help="并发数（默认 2）")

    sub_uq = data_actions.add_parser(
        "unquarantine",
        help="解除数据集隔离状态，可选 --heal 从权威数据源重写校准",
        description="解除数据集隔离状态，可选 --heal 从权威数据源重写校准",
    )
    add_common(sub_uq)
    sub_uq.add_argument(
        "--symbol",
        dest="symbols",
        action="append",
        nargs="+",
        default=None,
        help="指定要解除隔离的标的代码（支持空格/逗号分隔或重复传入）",
    )
    sub_uq.add_argument(
        "--all",
        dest="all_quarantined",
        action="store_true",
        help="解除当前全部处于 quarantined 状态的标的",
    )
    sub_uq.add_argument(
        "--heal",
        action="store_true",
        help="解除隔离后立即从权威源（Massive/Yahoo）拉取并重写校准历史窗口",
    )
    sub_uq.add_argument(
        "--source",
        choices=("massive", "yahoo", "auto", "longbridge", "fmp"),
        default=None,
        help="可选指定 --heal 数据源（默认配置 MASSIVE_API_KEY 用 massive，否则 yahoo）",
    )


def add_watchlist_subcommands(wl_actions: argparse._SubParsersAction, add_common) -> None:
    sub_list = wl_actions.add_parser("list", help="列出指数与观察池名单", description="列出观察池")
    add_common(sub_list)

    sub_add = wl_actions.add_parser(
        "add", help="添加个股至观察池（严禁 holding=true）", description="添加个股至观察池"
    )
    add_common(sub_add)
    sub_add.add_argument("symbol", help="个股代码")
    sub_add.add_argument(
        "--kind", dest="instrument_kind", choices=("stock", "etf"), default="stock"
    )
    sub_add.add_argument(
        "--holding",
        action="store_true",
        help="已退役：禁止写入个人持仓标记（传入必报错退出 10）",
    )
    sub_add.add_argument("--if-not-exists", action="store_true", help="已存在时按幂等重放成功返回")
    sub_add.add_argument("--sync", action="store_true", help="添加后自动串联 sync-symbols")

    sub_star = wl_actions.add_parser(
        "star", help="设置/取消观察池标星", description="设置观察池标星"
    )
    add_common(sub_star)
    sub_star.add_argument("symbol", help="个股代码")
    sub_star.add_argument("--off", action="store_true", help="取消标星（默认设为标星）")

    sub_rm = wl_actions.add_parser("remove", help="从观察池移除标的", description="移除观察池标的")
    add_common(sub_rm)
    sub_rm.add_argument("symbol", help="个股代码")
    sub_rm.add_argument("--if-exists", action="store_true", help="不存在时按幂等重放成功返回")


def add_market_subcommands(mkt_actions: argparse._SubParsersAction, add_common) -> None:
    sub_sec = mkt_actions.add_parser(
        "sector", help="查询单个板块/主题的 RRG 轨迹、成分与资金流详情", description="查询板块详情"
    )
    add_common(sub_sec)
    sub_sec.add_argument("symbol", help="板块/主题代码（如 XLK、SMH、MEM）")
    sub_sec.add_argument("--period", choices=("day", "week"), default="day")
    sub_sec.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")


def add_valuation_ops_subcommands(
    val_actions: argparse._SubParsersAction,
    dossier_actions: argparse._SubParsersAction,
    add_common,
) -> None:
    sub_hist = val_actions.add_parser(
        "history",
        help="查询个股点时 PE/PS/PB/EV-Sales 历史倍数序列",
        description="查询个股点时历史倍数序列",
    )
    add_common(sub_hist)
    sub_hist.add_argument("symbol", help="个股代码")
    sub_hist.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")

    sub_put = dossier_actions.add_parser(
        "put",
        help="发布或更新个股估值研究档案（支持 --if-match 与 --dry-run）",
        description="发布或更新个股估值研究档案",
    )
    add_common(sub_put)
    sub_put.add_argument("symbol", help="个股代码")
    sub_put.add_argument("--file", required=True, help="dossier/1 JSON 文件路径（或 '-' 读 stdin）")
    sub_put.add_argument("--if-match", default=None, help="乐观锁版本号（If-Match）")

    sub_arc = dossier_actions.add_parser(
        "archive",
        help="软归档个股估值研究档案（物理清理需显式 --purge --confirm-purge）",
        description="软归档估值研究档案",
    )
    add_common(sub_arc)
    sub_arc.add_argument("symbol", help="个股代码")
    sub_arc.add_argument("--purge", action="store_true", help="物理清除该标的全部研究档案版本")
    sub_arc.add_argument(
        "--confirm-purge", action="store_true", help="确认执行物理清除（与 --purge 配套必填）"
    )


def add_events_subcommands(ev_actions: argparse._SubParsersAction, add_common) -> None:
    sub_cat = ev_actions.add_parser("catalog", help="列出事件可用读数与状态目录")
    add_common(sub_cat)

    sub_list = ev_actions.add_parser("list", help="列出事件版本与实时门控状态")
    add_common(sub_list)
    sub_list.add_argument("--include-archived", action="store_true", help="包含已软归档事件")

    sub_get = ev_actions.add_parser("get", help="读取单个事件详情")
    add_common(sub_get)
    sub_get.add_argument("event_id", type=int, help="事件 ID")

    sub_radar = ev_actions.add_parser("radar", help="读取三层事件雷达与正交共振面板")
    add_common(sub_radar)

    sub_tl = ev_actions.add_parser("timeline", help="读取事件历史时间线与周期统计")
    add_common(sub_tl)
    sub_tl.add_argument("event_id", type=int, help="事件 ID")

    sub_cr = ev_actions.add_parser("create", help="创建新事件草稿版本")
    add_common(sub_cr)
    sub_cr.add_argument("--spec", required=True, help="事件规格 JSON 文件路径（或 '-' 读 stdin）")

    sub_bt = ev_actions.add_parser("backtest", help="运行已存事件 Dev 描述性回测")
    add_common(sub_bt)
    sub_bt.add_argument("event_id", type=int, help="事件 ID")

    sub_ex = ev_actions.add_parser("explore", help="运行 Protocol v2 Dev 探索试验并入账")
    add_common(sub_ex)
    sub_ex.add_argument("--family", required=True, help="假设族名称 hypothesis_family")
    sub_ex.add_argument("--event", type=int, default=None, help="已存事件 ID")
    sub_ex.add_argument("--spec", default=None, help="事件规格 JSON 文件路径（或 '-' 读 stdin）")

    sub_pc = ev_actions.add_parser("promote-check", help="执行受门控的 OOS 晋升检验并入账")
    add_common(sub_pc)
    sub_pc.add_argument("--family", required=True, help="假设族名称 hypothesis_family")
    sub_pc.add_argument("--event", type=int, default=None, help="已存事件 ID")
    sub_pc.add_argument("--spec", default=None, help="事件规格 JSON 文件路径（或 '-' 读 stdin）")
    sub_pc.add_argument(
        "--confirm-oos-peek",
        action="store_true",
        help="显式确认消耗 1 次 OOS 检验预算（必填）",
    )
    sub_pc.add_argument(
        "--expected-peeks-used",
        type=int,
        default=None,
        help="预期当前假设族已消耗 OOS 次数（原子并发防竞态校验，必填）",
    )

    sub_pub = ev_actions.add_parser("publish", help="将通过晋升检验的事件挂出至总览")
    add_common(sub_pub)
    sub_pub.add_argument("event_id", type=int, help="事件 ID")
    sub_pub.add_argument("--confirm-publish", action="store_true", help="显式确认挂出操作（必填）")

    sub_unpub = ev_actions.add_parser("unpublish", help="下线已挂出事件")
    add_common(sub_unpub)
    sub_unpub.add_argument("event_id", type=int, help="事件 ID")

    sub_arc = ev_actions.add_parser("archive", help="软归档非挂出态事件（绝不删行）")
    add_common(sub_arc)
    sub_arc.add_argument("event_id", type=int, help="事件 ID")

    sub_tr = ev_actions.add_parser("trials", help="查询 event_trials 不可篡改账本与实时 FDR")
    add_common(sub_tr)
    sub_tr.add_argument("--spec-hash", default=None, help="按 spec_hash 过滤")
    sub_tr.add_argument("--family", default=None, help="按假设族过滤")
    sub_tr.add_argument("--events-version", default=None, help="协议版本（默认当前）")
    sub_tr.add_argument("--limit", type=int, default=100, help="最多返回条数")

    qualify_cli.add_events_qualify_subcommand(ev_actions, add_common)


def add_strategies_subcommands(st_actions: argparse._SubParsersAction, add_common) -> None:
    sub_list = st_actions.add_parser("list", help="列出策略版本与实时晋升门控")
    add_common(sub_list)
    sub_list.add_argument("--key", default=None, help="按策略 key 过滤")
    sub_list.add_argument(
        "--status",
        choices=(
            "draft",
            "backtested",
            "promoted",
            "unpublished",
            "archived",
            "archived_legacy_protocol",
        ),
        default=None,
    )
    sub_list.add_argument("--include-archived", action="store_true", help="包含已软归档策略")
    sub_list.add_argument("--limit", type=int, default=200)

    sub_get = st_actions.add_parser("get", help="读取单个策略详情")
    add_common(sub_get)
    sub_get.add_argument("strategy_id", type=int, help="策略 ID")

    sub_cr = st_actions.add_parser("create", help="创建新策略草稿版本")
    add_common(sub_cr)
    sub_cr.add_argument("--key", required=True, help="策略键 key")
    sub_cr.add_argument("--spec", required=True, help="strategy/1 JSON 文件路径（或 '-' 读 stdin）")

    sub_bt = st_actions.add_parser("backtest", help="只读 Dev 描述性策略回测")
    add_common(sub_bt)
    sub_bt.add_argument("--spec", required=True, help="策略 JSON 文件、ID、spec_hash 或 key")
    sub_bt.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")

    sub_ex = st_actions.add_parser("explore", help="运行策略 Dev 探索试验并入账")
    add_common(sub_ex)
    sub_ex.add_argument("--strategy", type=int, default=None, help="已存策略 ID")
    sub_ex.add_argument("--spec", default=None, help="strategy/1 JSON 文件路径（或 '-' 读 stdin）")

    sub_pc = st_actions.add_parser("promote-check", help="执行受门控的策略 OOS 晋升检验并入账")
    add_common(sub_pc)
    sub_pc.add_argument("--strategy", type=int, default=None, help="已存策略 ID")
    sub_pc.add_argument("--spec", default=None, help="strategy/1 JSON 文件路径（或 '-' 读 stdin）")
    sub_pc.add_argument(
        "--confirm-oos-peek",
        action="store_true",
        help="显式确认消耗 1 次 OOS 检验预算（必填）",
    )
    sub_pc.add_argument(
        "--expected-peeks-used",
        type=int,
        default=None,
        help="预期当前策略谱系已消耗 OOS 次数（原子并发防竞态校验，必填）",
    )

    sub_prom = st_actions.add_parser("promote", help="晋升已通过检验的策略")
    add_common(sub_prom)
    sub_prom.add_argument("strategy_id", type=int, help="策略 ID")
    sub_prom.add_argument(
        "--confirm-publish", action="store_true", help="显式确认晋升发布操作（必填）"
    )

    sub_unpub = st_actions.add_parser("unpublish", help="下线已晋升策略")
    add_common(sub_unpub)
    sub_unpub.add_argument("strategy_id", type=int, help="策略 ID")

    sub_arc = st_actions.add_parser("archive", help="软归档非晋升态策略（绝不删行）")
    add_common(sub_arc)
    sub_arc.add_argument("strategy_id", type=int, help="策略 ID")

    sub_sig = st_actions.add_parser("signal", help="读取策略目标暴露信号 target_exposure/1")
    add_common(sub_sig)
    sub_sig.add_argument("--strategy", type=int, default=None, help="策略 ID")
    sub_sig.add_argument("--spec", default=None, help="策略 ID / spec_hash / key / JSON 文件")
    sub_sig.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")

    sub_tr = st_actions.add_parser("trials", help="查询 strategy_trials 不可篡改账本与实时 FDR")
    add_common(sub_tr)
    sub_tr.add_argument("--spec-hash", default=None, help="按 spec_hash 过滤")
    sub_tr.add_argument("--family", default=None, help="按假设族过滤")
    sub_tr.add_argument("--protocol-version", default=None, help="协议版本")
    sub_tr.add_argument("--limit", type=int, default=100)

    sub_ts = st_actions.add_parser(
        "tearsheet", help="生成策略机构级 Tearsheet（净值/回撤/滚动指标/流水/归因）"
    )
    add_common(sub_ts)
    sub_ts.add_argument("strategy_id", type=int, help="策略 ID")
    sub_ts.add_argument(
        "--split",
        choices=("dev_only", "full_unsealed"),
        default="dev_only",
        help="样本划分（未晋升策略强制 dev_only）",
    )
    sub_ts.add_argument(
        "--period",
        choices=("daily", "weekly"),
        default="daily",
        help="时间序列采样频率（daily 或 weekly）",
    )

    sub_cmp = st_actions.add_parser(
        "compare", help="多策略同区间叠加对比与相关性矩阵（2..6 个策略）"
    )
    add_common(sub_cmp)
    sub_cmp.add_argument("ids", help="逗号分隔的 2..6 个策略 ID，如 2,3,12")
    sub_cmp.add_argument(
        "--split",
        choices=("dev_only", "full_unsealed"),
        default="dev_only",
        help="样本划分（任一未晋升则拒绝 full_unsealed）",
    )

    qualify_cli.add_strategies_qualify_subcommand(st_actions, add_common)
    proto_v16_cli.add_proto_v16_subcommands(st_actions, add_common)


# ---------------------------------------------------------------------------
# Command Classification: Read-Only vs Read-Write
# ---------------------------------------------------------------------------


def command_needs_write(
    cmd_name: str,
    runtime: CliRuntime,
    *,
    args: argparse.Namespace | None = None,
) -> bool:
    """True when direct `--db` mode requires a writable SQLite connection."""
    if runtime.dry_run:
        return False
    elif cmd_name in ("events qualify", "strategies qualify"):
        return bool(getattr(args, "commit", False))
    elif cmd_name in (
        "strategies retire-legacy",
        "strategies register-pillars",
        "strategies rerun-v16",
    ):
        return bool(getattr(args, "apply", False))
    else:
        pass
    write_cmds = {
        "data refresh",
        "data sync-symbols",
        "data sync-spx",
        "data catchup",
        "data sync-weekly",
        "data sync-fundamentals",
        "data sync-dividends",
        "data sync-flows",
        "data unquarantine",
        "watchlist add",
        "watchlist star",
        "watchlist remove",
        "valuation dossier put",
        "valuation dossier archive",
        "events create",
        "events backtest",
        "events explore",
        "events promote-check",
        "events publish",
        "events unpublish",
        "events archive",
        "strategies create",
        "strategies explore",
        "strategies promote-check",
        "strategies promote",
        "strategies unpublish",
        "strategies archive",
    }
    return cmd_name in write_cmds


# ---------------------------------------------------------------------------
# Data Sync Operations
# ---------------------------------------------------------------------------


def _flatten_symbol_args(raw_groups: list[list[str]] | None) -> list[str]:
    if not raw_groups:
        return []
    else:
        pass
    out: list[str] = []
    seen: set[str] = set()
    for group in raw_groups:
        for token in group:
            for part in token.split(","):
                cleaned = part.strip().upper()
                if cleaned and cleaned not in seen:
                    seen.add(cleaned)
                    out.append(cleaned)
                else:
                    pass
    return out


def _build_data_request(kind: str, args: argparse.Namespace) -> Any:
    """Validate and construct the typed Pydantic request model for any `tb data <action>`."""
    if kind == "refresh":
        return None
    elif kind == "unquarantine":
        syms = _flatten_symbol_args(getattr(args, "symbols", None))
        all_q = bool(getattr(args, "all_quarantined", False))
        if all_q and syms:
            raise validation_error("参数冲突：--symbol 与 --all 不能同时指定")
        elif not all_q and not syms:
            raise validation_error("参数缺失：必须指定 --symbol <SYM...> 或 --all")
        else:
            pass
        return {
            "symbols": syms or None,
            "all_quarantined": all_q,
            "heal": bool(getattr(args, "heal", False)),
            "source": getattr(args, "source", None),
        }
    elif kind == "sync-symbols":
        scopes = [s.strip().lower() for s in args.scopes.split(",") if s.strip()]
        return _parse_pydantic(
            refresh_act.SymbolRefreshRequest,
            {
                "symbols": list(args.symbols),
                "scopes": scopes,
                "validate_stock": not args.no_validate_stock,
                "force": bool(args.force),
            },
        )
    elif kind == "sync-spx":
        return _parse_pydantic(
            refresh_act.RefreshSpxRequest,
            {
                "symbols": _split_csv(args.symbols),
                "source": args.source,
                "force": bool(args.force),
                "backfill_limit": args.backfill_limit,
                "max_symbols": args.max_symbols,
            },
        )
    elif kind == "catchup":
        return _parse_pydantic(
            refresh_act.RefreshCatchupRequest,
            {"source": args.source, "force": bool(args.force)},
        )
    elif kind == "sync-weekly":
        return _parse_pydantic(
            refresh_act.RefreshWeeklyRequest,
            {
                "force": bool(args.force),
                "edgar_symbols": _split_csv(args.edgar_symbols),
                "dividend_symbols": _split_csv(args.dividend_symbols),
            },
        )
    elif kind == "sync-fundamentals":
        return _parse_pydantic(
            refresh_act.RefreshFundamentalsRequest,
            {
                "symbols": _split_csv(args.symbols),
                "source": args.source,
                "force": bool(args.force),
            },
        )
    elif kind == "sync-dividends":
        return _parse_pydantic(
            refresh_act.RefreshDividendsRequest,
            {"symbols": _split_csv(args.symbols), "force": bool(args.force)},
        )
    else:
        return _parse_pydantic(
            refresh_act.RefreshFlowsRequest,
            {
                "symbols": _split_csv(args.symbols),
                "force": bool(args.force),
                "workers": args.workers,
            },
        )


def run_data_ops(
    kind: str,
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> OpsResult:
    use_api = api_client is not None or runtime.use_api()
    req_model = _build_data_request(kind, args)
    if runtime.dry_run:
        plan: dict[str, Any] = {
            "action": f"data {kind}",
            "transport": "api" if use_api else "db",
            "planned": True,
            "executed": False,
        }
        if req_model is not None:
            if isinstance(req_model, dict):
                plan["request"] = dict(req_model)
            else:
                plan["request"] = req_model.model_dump()
        else:
            pass
        gen = store.read_generation(conn) if conn is not None else None
        return None, plan, ["dry-run 模式未发起远程抓取或写库"], gen, False
    else:
        pass

    if use_api:
        client = _client_for(runtime, api_client)
        if kind == "refresh":
            data = client.request_json("POST", "/api/data/refresh")
        elif kind == "sync-symbols":
            data = client.request_json(
                "POST", "/api/data/refresh/symbols", json_body=req_model.model_dump()
            )
        elif kind == "sync-spx":
            data = client.request_json(
                "POST", "/api/data/refresh/spx", json_body=req_model.model_dump(exclude_none=True)
            )
        elif kind == "catchup":
            data = client.request_json(
                "POST",
                "/api/data/refresh/catchup",
                json_body=req_model.model_dump(exclude_none=True),
            )
        elif kind == "sync-weekly":
            data = client.request_json(
                "POST",
                "/api/data/refresh/weekly",
                json_body=req_model.model_dump(exclude_none=True),
            )
        elif kind == "sync-fundamentals":
            data = client.request_json(
                "POST",
                "/api/data/refresh/fundamentals",
                json_body=req_model.model_dump(exclude_none=True),
            )
        elif kind == "sync-dividends":
            data = client.request_json(
                "POST",
                "/api/data/refresh/dividends",
                json_body=req_model.model_dump(exclude_none=True),
            )
        elif kind == "unquarantine":
            raise validation_error(
                "命令 `data unquarantine` 仅支持 `--db` 本地 SQLite 操作，"
                "暂不支持 `--api` 远程传输",
                code="api_transport_unsupported",
            )
        else:
            data = client.request_json(
                "POST",
                "/api/data/refresh/flows",
                json_body=req_model.model_dump(exclude_none=True),
            )
        return None, dict(data), [], None, False
    else:
        pass

    if conn is None:
        raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
    else:
        pass

    with ExitStack() as stack:
        y_http = stack.enter_context(yahoo.client())
        fr_http = stack.enter_context(fred.client())
        cb_http = stack.enter_context(cboe.client())
        cf_http = stack.enter_context(cftc.client())
        cn_http = stack.enter_context(cnbc.client())
        sh_http = stack.enter_context(shiller.client())
        sm_http = stack.enter_context(squeezemetrics.client())
        nq_http = stack.enter_context(nasdaq.client())
        m_http = stack.enter_context(massive.client() if massive.is_configured() else nullcontext())
        ed_http = stack.enter_context(edgar.client() if edgar.is_configured() else nullcontext())
        fmp_http = stack.enter_context(
            fmp.client() if bool(os.environ.get("FMP_API_KEY", "").strip()) else nullcontext()
        )

        if kind == "refresh":
            res = refresh_act.refresh(
                conn, y_http, fr_http, cb_http, cf_http, cn_http, sh_http, now, m_http
            )
            data = res.model_dump()
        elif kind == "sync-symbols":
            res = refresh_act.refresh_symbols_endpoint(
                req_model, conn, y_http, fr_http, nq_http, now, m_http, ed_http
            )
            data = res.model_dump()
        elif kind == "sync-spx":
            res = refresh_act.refresh_spx_endpoint(
                conn, y_http, now, m_http, fmp_http, body=req_model
            )
            data = res.model_dump()
        elif kind == "catchup":
            res = refresh_act.refresh_catchup_endpoint(
                conn,
                y_http,
                fr_http,
                cb_http,
                cf_http,
                cn_http,
                sh_http,
                now,
                m_http,
                ed_http,
                body=req_model,
            )
            data = res.model_dump()
        elif kind == "sync-weekly":
            res = refresh_act.refresh_weekly_endpoint(
                conn, y_http, cf_http, sh_http, now, ed_http, m_http, body=req_model
            )
            data = res.model_dump()
        elif kind == "sync-fundamentals":
            res = refresh_act.refresh_fundamentals_endpoint(
                conn, y_http, now, ed_http, fmp_http, body=req_model
            )
            data = res.model_dump()
        elif kind == "sync-dividends":
            res = refresh_act.refresh_dividends_endpoint(conn, y_http, now, m_http, body=req_model)
            data = res.model_dump()
        elif kind == "unquarantine":
            data = refresh_act.unquarantine_symbols(
                conn,
                symbols=req_model["symbols"],
                all_quarantined=bool(req_model["all_quarantined"]),
                heal=bool(req_model["heal"]),
                now=now,
                source=req_model["source"],
                massive_http=m_http,
                yahoo_http=y_http,
                fred_http=fr_http,
                cboe_http=cb_http,
                cnbc_http=cn_http,
                shiller_http=sh_http,
                squeezemetrics_http=sm_http,
            )
        else:
            res = refresh_act.refresh_flows_endpoint(conn, now, body=req_model)
            data = res.model_dump()

    return None, data, [], store.read_generation(conn), False


# ---------------------------------------------------------------------------
# Watchlist Operations
# ---------------------------------------------------------------------------


def run_watchlist_ops(
    kind: str,
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> OpsResult:
    use_api = api_client is not None or runtime.use_api()
    if not use_api and conn is None:
        raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
    else:
        pass

    if kind == "list":
        if use_api:
            data = _client_for(runtime, api_client).get_json("/api/screens/watchlist")
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            data = watchlist_screen.watchlist_screen(conn).model_dump()
            return None, data, [], store.read_generation(conn), False

    elif kind == "add":
        if getattr(args, "holding", False):
            raise validation_error(
                "个人持仓标记（holding）已退役，TradingBoard 禁止写入个人持仓状态",
                code="holding_flag_retired",
            )
        else:
            pass
        req = _parse_pydantic(
            watchlist_act.AddRequest,
            {"symbol": args.symbol, "kind": args.instrument_kind, "holding": False},
        )
        if runtime.dry_run:
            return (
                None,
                {"symbol": req.symbol, "kind": req.kind, "added": False, "dry_run": True},
                ["dry-run 模式未写入观察池"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass

        replayed = False
        if use_api:
            client = _client_for(runtime, api_client)
            try:
                res_dict = client.request_json("POST", "/api/watchlist", json_body=req.model_dump())
                data = dict(res_dict)
            except CliError as exc:
                if args.if_not_exists and exc.http_status == 409 and "已在名单" in exc.message:
                    replayed = True
                    data = {"symbol": req.symbol, "has_bars": False, "already_exists": True}
                else:
                    raise
            if args.sync:
                sync_res = client.request_json(
                    "POST",
                    "/api/data/refresh/symbols",
                    json_body={"symbols": [req.symbol], "scopes": ["bars", "edgar"]},
                )
                data["sync"] = sync_res
            else:
                pass
            return None, data, [], None, replayed
        else:
            assert conn is not None
            try:
                res_obj = watchlist_act.add(req, conn, now)
                data = res_obj.model_dump()
            except HTTPException as exc:
                if args.if_not_exists and exc.status_code == 409 and "已在名单" in str(exc.detail):
                    replayed = True
                    data = {
                        "symbol": req.symbol,
                        "has_bars": store.has_bars(conn, req.symbol),
                        "already_exists": True,
                    }
                else:
                    raise from_http_status(exc.status_code, str(exc.detail)) from exc
            if args.sync:
                ns = argparse.Namespace(
                    symbols=[req.symbol],
                    scopes="bars,edgar",
                    no_validate_stock=False,
                    force=False,
                )
                _, sync_data, _, _, _ = run_data_ops("sync-symbols", runtime, ns, now, conn=conn)
                data["sync"] = sync_data
            else:
                pass
            return None, data, [], store.read_generation(conn), replayed

    elif kind == "star":
        sym = args.symbol.strip().upper()
        starred = not bool(args.off)
        req = _parse_pydantic(watchlist_act.UpdateRequest, {"starred": starred})
        if runtime.dry_run:
            return (
                None,
                {"symbol": sym, "starred": starred, "updated": False},
                ["dry-run 模式未更新观察池标星"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass
        if use_api:
            _client_for(runtime, api_client).request_json(
                "PATCH", f"/api/watchlist/{sym}", json_body={"starred": starred}
            )
            return None, {"symbol": sym, "starred": starred, "updated": True}, [], None, False
        else:
            assert conn is not None
            try:
                watchlist_act.update(sym, req, conn)
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return (
                None,
                {"symbol": sym, "starred": starred, "updated": True},
                [],
                store.read_generation(conn),
                False,
            )

    else:
        sym = args.symbol.strip().upper()
        if runtime.dry_run:
            return (
                None,
                {"symbol": sym, "removed": False},
                ["dry-run 模式未从观察池删除"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass
        replayed = False
        if use_api:
            try:
                _client_for(runtime, api_client).request_json("DELETE", f"/api/watchlist/{sym}")
                data = {"symbol": sym, "removed": True}
            except CliError as exc:
                if args.if_exists and exc.http_status == 404:
                    replayed = True
                    data = {"symbol": sym, "removed": False, "not_found": True}
                else:
                    raise
            return None, data, [], None, replayed
        else:
            assert conn is not None
            try:
                watchlist_act.remove(sym, conn)
                data = {"symbol": sym, "removed": True}
            except HTTPException as exc:
                if args.if_exists and exc.status_code == 404:
                    replayed = True
                    data = {"symbol": sym, "removed": False, "not_found": True}
                else:
                    raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, data, [], store.read_generation(conn), replayed


# ---------------------------------------------------------------------------
# Market Sector Detail & Valuation History / Dossier Mutations
# ---------------------------------------------------------------------------


def run_market_sector(
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> OpsResult:
    sym = args.symbol.strip().upper()
    if api_client is not None or runtime.use_api():
        params: dict[str, Any] = {"symbol": sym, "period": args.period}
        data = _client_for(runtime, api_client).get_json("/api/screens/sector", params=params)
        return data.get("as_of"), dict(data), [], None, False
    else:
        if conn is None:
            raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
        else:
            pass
        ranked = {s for _, _, members in sectors_screen.SECTOR_GROUPS for s in members}
        if sym not in ranked:
            raise not_found_error(f"不在板块页范围内：{sym}", code="sector_not_found")
        else:
            pass
        try:
            cutoff = valuation_screen._validate_iso_day(args.as_of) if args.as_of else None
            detail = sectors_screen._build_sector_detail(conn, now, sym, args.period, as_of=cutoff)
        except HTTPException as exc:
            raise from_http_status(exc.status_code, str(exc.detail)) from exc
        except ValueError as exc:
            raise validation_error(str(exc)) from exc
        data = detail.model_dump()
        return data.get("as_of"), data, [], store.read_generation(conn), False


def run_valuation_history(
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> OpsResult:
    sym = args.symbol.strip().upper()
    if api_client is not None or runtime.use_api():
        params = {"as_of": args.as_of} if args.as_of else None
        data = _client_for(runtime, api_client).get_json(
            f"/api/valuation/history/{sym}", params=params
        )
        return data.get("as_of"), dict(data), [], None, False
    else:
        if conn is None:
            raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
        else:
            pass
        try:
            res = valuation_screen.read_valuation_multiple_history(
                conn, now, symbol=sym, as_of=args.as_of
            )
        except ValueError as exc:
            raise validation_error(str(exc)) from exc
        except HTTPException as exc:
            raise from_http_status(exc.status_code, str(exc.detail)) from exc
        data = res.model_dump()
        return data.get("as_of"), data, [], store.read_generation(conn), False


def run_dossier_put(
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> OpsResult:
    sym = args.symbol.strip().upper()
    try:
        inp = dossier_cli.load_dossier_input(args.file)
    except ValueError as exc:
        raise validation_error(str(exc)) from exc

    if runtime.dry_run:
        if api_client is not None or runtime.use_api():
            data = _client_for(runtime, api_client).request_json(
                "POST", "/api/valuation/dossiers/validate", json_body=inp.model_dump()
            )
            return (
                (data.get("live") or {}).get("as_of"),
                dict(data),
                ["dry-run 模式仅校验未落盘"],
                None,
                False,
            )
        else:
            try:
                val = dossier_screen.run_dossier_validate(inp, conn=conn, now=now)
            except ValueError as exc:
                raise validation_error(str(exc)) from exc
            data = val.model_dump()
            return (
                val.live.as_of,
                data,
                ["dry-run 模式仅校验未落盘"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
    else:
        pass

    if api_client is not None or runtime.use_api():
        extra_headers = {"If-Match": str(args.if_match)} if args.if_match is not None else None
        data = _client_for(runtime, api_client).request_json(
            "PUT",
            f"/api/valuation/dossiers/{sym}",
            json_body=inp.model_dump(),
            headers=extra_headers,
        )
        return (data.get("live") or {}).get("as_of"), dict(data), [], None, False
    else:
        if conn is None:
            raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
        else:
            pass
        resp = Response()
        try:
            view = dossier_screen.put_dossier(
                sym,
                inp,
                resp,
                conn,
                now,
                if_match=args.if_match,
                x_tb_write_token=runtime.resolve_write_token(),
                authorization=None,
            )
        except HTTPException as exc:
            raise from_http_status(exc.status_code, str(exc.detail)) from exc
        replayed = resp.status_code == 200
        return (
            view.live.as_of,
            view.model_dump(),
            list(view.live.warnings),
            store.read_generation(conn),
            replayed,
        )


def run_dossier_archive(
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> OpsResult:
    _ = now
    sym = args.symbol.strip().upper()
    purge = bool(args.purge)
    if purge and not bool(args.confirm_purge):
        raise validation_error(
            "物理清除研究档案需要显式传入 --confirm-purge",
            code="confirm_purge_required",
        )
    else:
        pass
    if runtime.dry_run:
        return (
            None,
            {"symbol": sym, "purge": purge, "archived": False},
            ["dry-run 模式未归档或清除研究档案"],
            store.read_generation(conn) if conn is not None else None,
            False,
        )
    else:
        pass

    if api_client is not None or runtime.use_api():
        params = {"purge": "true"} if purge else None
        _client_for(runtime, api_client).request_json(
            "DELETE", f"/api/valuation/dossiers/{sym}", params=params
        )
        return None, {"symbol": sym, "purge": purge, "archived": True}, [], None, False
    else:
        if conn is None:
            raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
        else:
            pass
        try:
            dossier_screen.delete_dossier(
                sym,
                conn,
                purge=purge,
                x_tb_write_token=runtime.resolve_write_token(),
                authorization=None,
            )
        except HTTPException as exc:
            raise from_http_status(exc.status_code, str(exc.detail)) from exc
        return (
            None,
            {"symbol": sym, "purge": purge, "archived": True},
            [],
            store.read_generation(conn),
            False,
        )


# ---------------------------------------------------------------------------
# Events Lifecycle Operations
# ---------------------------------------------------------------------------


def run_events_ops(
    kind: str,
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> OpsResult:
    use_api = api_client is not None or runtime.use_api()
    if not use_api and conn is None:
        raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
    else:
        pass

    if kind == "catalog":
        if use_api:
            raw = _client_for(runtime, api_client).get_json("/api/events")
            data = {
                "events_version": raw["events_version"],
                "catalog": raw["catalog"],
                "allowed_targets": raw["allowed_targets"],
            }
            return None, data, [], None, False
        else:
            assert conn is not None
            data = {
                "events_version": ev.EVENTS_VERSION,
                "catalog": [it.model_dump() for it in events_screen.catalog_items()],
                "allowed_targets": sorted(events_screen.EVENT_TARGET_SYMBOLS),
            }
            return None, data, [], store.read_generation(conn), False

    elif kind == "list":
        inc = bool(args.include_archived)
        if use_api:
            params = {"include_archived": "true"} if inc else None
            data = _client_for(runtime, api_client).get_json("/api/events", params=params)
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            data = events_screen.list_events_endpoint(conn, include_archived=inc).model_dump()
            return None, data, [], store.read_generation(conn), False

    elif kind == "get":
        if use_api:
            data = _client_for(runtime, api_client).get_json(f"/api/events/{args.event_id}")
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                data = events_screen.get_event_endpoint(args.event_id, conn).model_dump()
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, data, [], store.read_generation(conn), False

    elif kind == "radar":
        if use_api:
            data = _client_for(runtime, api_client).get_json("/api/events/radar")
            return data.get("as_of"), dict(data), [], None, False
        else:
            assert conn is not None
            res = events_screen._build_events_radar(conn)
            return res.as_of, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "timeline":
        if use_api:
            data = _client_for(runtime, api_client).get_json(
                f"/api/events/{args.event_id}/timeline"
            )
            return data.get("as_of"), dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = events_screen._build_event_timeline(conn, args.event_id)
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return res.as_of, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "create":
        raw_obj = _load_json_object(args.spec, label="事件规格文件")
        req = _parse_pydantic(events_screen.EventCreateRequest, raw_obj)
        if runtime.dry_run:
            return (
                None,
                {"created": False, "key": req.key, "definition": req.model_dump()},
                ["dry-run 模式已校验事件规格，未写库"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", "/api/events", json_body=req.model_dump()
            )
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = events_screen.create_event_endpoint(req, conn, now)
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "backtest":
        if runtime.dry_run:
            return (
                None,
                {"event_id": args.event_id, "backtested": False},
                ["dry-run 模式未执行写库回测"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", f"/api/events/{args.event_id}/backtest"
            )
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = events_screen.backtest_event_endpoint(args.event_id, conn, now)
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind in ("explore", "promote-check"):
        mode: str = "explore" if kind == "explore" else "promote_check"
        privileged = mode == "promote_check"
        if privileged:
            if not bool(args.confirm_oos_peek):
                raise validation_error(
                    "执行 OOS 晋升检验必须显式传入 --confirm-oos-peek",
                    code="confirm_oos_peek_required",
                )
            else:
                pass
            if args.expected_peeks_used is None or args.expected_peeks_used < 0:
                raise validation_error(
                    "执行 OOS 晋升检验必须显式传入非负整数 --expected-peeks-used <N>",
                    code="expected_peeks_used_required",
                )
            else:
                pass
            if not use_api or runtime.dry_run:
                _enforce_cli_oos_policy(runtime, action="events promote-check")
            else:
                pass
        else:
            pass

        spec_payload: dict[str, Any] | None = None
        if args.spec is not None:
            spec_payload = _load_json_object(args.spec, label="事件规格文件")
        else:
            pass
        eff_actor = runtime.resolve_effective_actor(privileged=privileged)
        req_dict: dict[str, Any] = {
            "hypothesis_family": args.family,
            "mode": mode,
            "actor": eff_actor,
            "actor_id": runtime.actor.id,
        }
        if args.event is not None:
            req_dict["event_id"] = args.event
        else:
            pass
        if spec_payload is not None:
            req_dict["spec"] = spec_payload
        else:
            pass
        if privileged:
            req_dict["expected_peeks_used"] = args.expected_peeks_used
        else:
            pass
        req = _parse_pydantic(events_screen.EventTrialCreateRequest, req_dict)

        if runtime.dry_run:
            return (
                None,
                {
                    "mode": mode,
                    "hypothesis_family": req.hypothesis_family,
                    "event_id": req.event_id,
                    "expected_peeks_used": req.expected_peeks_used,
                    "executed": False,
                },
                ["dry-run 模式已校验试验参数，未写入 event_trials"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass

        if use_api:
            data = _client_for(runtime, api_client, privileged=privileged).request_json(
                "POST", "/api/events/trials", json_body=req.model_dump(exclude_none=True)
            )
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = events_screen.run_event_trial_endpoint(
                    req, conn, now, _make_local_request(runtime, privileged=privileged)
                )
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "publish":
        if not bool(args.confirm_publish):
            raise validation_error(
                "挂出事件必须显式传入 --confirm-publish",
                code="confirm_publish_required",
            )
        else:
            pass
        if not use_api or runtime.dry_run:
            _enforce_cli_oos_policy(runtime, action="events publish")
        else:
            pass
        eff_actor = runtime.resolve_effective_actor(privileged=True)
        if runtime.dry_run:
            return (
                None,
                {"event_id": args.event_id, "published": False},
                ["dry-run 模式未执行挂出写库"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass
        if use_api:
            data = _client_for(runtime, api_client, privileged=True).request_json(
                "POST",
                f"/api/events/{args.event_id}/publish",
                params={"actor": eff_actor},
            )
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = events_screen.publish_event_endpoint(
                    args.event_id,
                    conn,
                    now,
                    _make_local_request(runtime, privileged=True),
                    actor=eff_actor,
                )
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "unpublish":
        if runtime.dry_run:
            return (
                None,
                {"event_id": args.event_id, "unpublished": False},
                ["dry-run 模式未执行下线写库"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", f"/api/events/{args.event_id}/unpublish"
            )
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = events_screen.unpublish_event_endpoint(args.event_id, conn, now)
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "archive":
        if runtime.dry_run:
            return (
                None,
                {"event_id": args.event_id, "archived": False},
                ["dry-run 模式未执行归档写库"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", f"/api/events/{args.event_id}/archive"
            )
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = events_screen.archive_event_endpoint(args.event_id, conn, now)
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "qualify":
        return qualify_cli.run_events_qualify(runtime, args, now, conn=conn, api_client=api_client)

    else:
        if use_api:
            params: dict[str, Any] = {"limit": args.limit}
            if args.spec_hash:
                params["spec_hash"] = args.spec_hash
            else:
                pass
            if args.family:
                params["hypothesis_family"] = args.family
            else:
                pass
            if args.events_version:
                params["events_version"] = args.events_version
            else:
                pass
            data = _client_for(runtime, api_client).get_json("/api/events/trials", params=params)
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            res = events_screen.list_event_trials_endpoint(
                conn,
                spec_hash=args.spec_hash,
                hypothesis_family=args.family,
                events_version=args.events_version,
                limit=args.limit,
            )
            return None, res.model_dump(), [], store.read_generation(conn), False


# ---------------------------------------------------------------------------
# Strategies Lifecycle Operations
# ---------------------------------------------------------------------------


def run_strategies_ops(
    kind: str,
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> OpsResult:
    use_api = api_client is not None or runtime.use_api()
    if not use_api and conn is None:
        raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
    else:
        pass

    if kind == "list":
        if use_api:
            params: dict[str, Any] = {"limit": args.limit}
            if args.key:
                params["key"] = args.key
            else:
                pass
            if args.status:
                params["status"] = args.status
            else:
                pass
            if args.include_archived:
                params["include_archived"] = "true"
            else:
                pass
            data = _client_for(runtime, api_client).get_json("/api/strategies", params=params)
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            res = strategies_screen.list_strategies_endpoint(
                conn,
                now,
                key=args.key,
                status=args.status,
                include_archived=bool(args.include_archived),
                limit=args.limit,
            )
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "get":
        if use_api:
            data = _client_for(runtime, api_client).get_json(f"/api/strategies/{args.strategy_id}")
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = strategies_screen.get_strategy_endpoint(args.strategy_id, conn, now)
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "create":
        raw_spec = _load_json_object(args.spec, label="策略规格文件")
        req = _parse_pydantic(
            strategies_screen.StrategyCreateRequest, {"key": args.key, "spec": raw_spec}
        )
        if runtime.dry_run:
            try:
                parsed = sp.parse_strategy_spec(raw_spec)
            except (ValueError, sp.StrategySpecError) as exc:
                raise validation_error(str(exc)) from exc
            return (
                None,
                {"created": False, "key": req.key, "spec_hash": parsed.spec_hash()},
                ["dry-run 模式已校验策略规格，未写库"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", "/api/strategies", json_body=req.model_dump(exclude_unset=True)
            )
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = strategies_screen.create_strategy_endpoint(
                    req, conn, now, _make_local_request(runtime)
                )
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "backtest":
        if use_api:
            cleaned_spec = str(args.spec).strip()
            if cleaned_spec.isdigit():
                strat_obj = _client_for(runtime, api_client).get_json(
                    f"/api/strategies/{int(cleaned_spec)}"
                )
                raw_spec = strat_obj.get("definition")
                if not isinstance(raw_spec, dict):
                    raise validation_error(
                        f"策略 #{cleaned_spec} 返回缺少有效 definition 规格",
                        code="invalid_strategy_spec",
                    )
                else:
                    pass
            else:
                raw_spec = _load_json_object(args.spec, label="策略规格文件")
            bt_req_dict: dict[str, Any] = {"spec": raw_spec}
            if args.as_of:
                bt_req_dict["as_of"] = args.as_of
            else:
                pass
            bt_req = _parse_pydantic(strategies_screen.StrategyBacktestRequest, bt_req_dict)
            data = _client_for(runtime, api_client).request_json(
                "POST",
                "/api/strategies/backtest",
                json_body=bt_req.model_dump(exclude_none=True),
            )
            return data.get("dev_end"), dict(data), [], None, False
        else:
            assert conn is not None
            try:
                spec_obj, _ = strat_cli.resolve_strategy_spec_arg(conn, args.spec)
                res_bt = strategies_screen.build_stateless_strategy_backtest(
                    conn, spec_obj, as_of=args.as_of
                )
            except (ValueError, sp.StrategySpecError) as exc:
                raise validation_error(str(exc)) from exc
            return (
                res_bt.dev_end,
                res_bt.model_dump(),
                [],
                store.read_generation(conn),
                False,
            )

    elif kind == "tearsheet":
        if use_api:
            data = _client_for(runtime, api_client).get_json(
                f"/api/strategies/{args.strategy_id}/tearsheet",
                params={"split": args.split, "freq": args.period},
            )
            dates_list = (data.get("series") or {}).get("dates") or []
            ts_as_of = dates_list[-1] if dates_list else data.get("dev_end_date")
            return ts_as_of, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res_ts = strategies_screen._build_strategy_tearsheet(
                    conn,
                    args.strategy_id,
                    split=args.split,
                    freq=args.period,
                )
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            except ValueError as exc:
                raise validation_error(str(exc)) from exc
            ts_as_of = res_ts.series.dates[-1] if res_ts.series.dates else res_ts.dev_end_date
            return ts_as_of, res_ts.model_dump(), [], store.read_generation(conn), False

    elif kind == "compare":
        if use_api:
            data = _client_for(runtime, api_client).get_json(
                "/api/strategies/compare",
                params={"ids": args.ids, "split": args.split},
            )
            return data.get("common_end"), dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res_cmp = strategies_screen._build_compare_strategies(
                    conn,
                    ids_raw=args.ids,
                    split=args.split,
                )
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            except ValueError as exc:
                raise validation_error(str(exc)) from exc
            return (
                res_cmp.common_end,
                res_cmp.model_dump(),
                [],
                store.read_generation(conn),
                False,
            )

    elif kind in ("explore", "promote-check"):
        mode: str = "explore" if kind == "explore" else "promote_check"
        privileged = mode == "promote_check"
        if privileged:
            if not bool(args.confirm_oos_peek):
                raise validation_error(
                    "执行策略 OOS 晋升检验必须显式传入 --confirm-oos-peek",
                    code="confirm_oos_peek_required",
                )
            else:
                pass
            if args.expected_peeks_used is None or args.expected_peeks_used < 0:
                raise validation_error(
                    "执行策略 OOS 晋升检验必须显式传入非负整数 --expected-peeks-used <N>",
                    code="expected_peeks_used_required",
                )
            else:
                pass
            if not use_api or runtime.dry_run:
                _enforce_cli_oos_policy(runtime, action="strategies promote-check")
            else:
                pass
        else:
            pass

        eff_actor = runtime.resolve_effective_actor(privileged=privileged)
        req_dict: dict[str, Any] = {
            "mode": mode,
            "actor": eff_actor,
            "actor_id": runtime.actor.id,
        }
        if args.strategy is not None:
            req_dict["strategy_id"] = args.strategy
        else:
            pass
        if args.spec is not None:
            req_dict["spec"] = _load_json_object(args.spec, label="策略规格文件")
        else:
            pass
        if privileged:
            req_dict["expected_peeks_used"] = args.expected_peeks_used
        else:
            pass
        req = _parse_pydantic(strategies_screen.StrategyTrialCreateRequest, req_dict)

        if runtime.dry_run:
            return (
                None,
                {
                    "mode": mode,
                    "strategy_id": req.strategy_id,
                    "expected_peeks_used": req.expected_peeks_used,
                    "executed": False,
                },
                ["dry-run 模式已校验策略试验参数，未写入 strategy_trials"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass

        if use_api:
            data = _client_for(runtime, api_client, privileged=privileged).request_json(
                "POST", "/api/strategies/trials", json_body=req.model_dump(exclude_none=True)
            )
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = strategies_screen.run_strategy_trial_endpoint(
                    req, conn, now, _make_local_request(runtime, privileged=privileged)
                )
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "promote":
        if not bool(args.confirm_publish):
            raise validation_error(
                "晋升发布策略必须显式传入 --confirm-publish",
                code="confirm_publish_required",
            )
        else:
            pass
        if not use_api or runtime.dry_run:
            _enforce_cli_oos_policy(runtime, action="strategies promote")
        else:
            pass
        eff_actor = runtime.resolve_effective_actor(privileged=True)
        if runtime.dry_run:
            return (
                None,
                {"strategy_id": args.strategy_id, "promoted": False},
                ["dry-run 模式未执行策略晋升写库"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass
        if use_api:
            data = _client_for(runtime, api_client, privileged=True).request_json(
                "POST",
                f"/api/strategies/{args.strategy_id}/promote",
                params={"actor": eff_actor},
            )
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = strategies_screen.promote_strategy_endpoint(
                    args.strategy_id,
                    conn,
                    now,
                    _make_local_request(runtime, privileged=True),
                    actor=eff_actor,
                )
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "unpublish":
        if runtime.dry_run:
            return (
                None,
                {"strategy_id": args.strategy_id, "unpublished": False},
                ["dry-run 模式未执行策略下线写库"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", f"/api/strategies/{args.strategy_id}/unpublish"
            )
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = strategies_screen.unpublish_strategy_endpoint(
                    args.strategy_id, conn, now, _make_local_request(runtime)
                )
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "archive":
        if runtime.dry_run:
            return (
                None,
                {"strategy_id": args.strategy_id, "archived": False},
                ["dry-run 模式未执行策略归档写库"],
                store.read_generation(conn) if conn is not None else None,
                False,
            )
        else:
            pass
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", f"/api/strategies/{args.strategy_id}/archive"
            )
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            try:
                res = strategies_screen.archive_strategy_endpoint(
                    args.strategy_id, conn, now, _make_local_request(runtime)
                )
            except HTTPException as exc:
                raise from_http_status(exc.status_code, str(exc.detail)) from exc
            return None, res.model_dump(), [], store.read_generation(conn), False

    elif kind == "signal":
        if use_api:
            strat_id = args.strategy
            if strat_id is None and args.spec is not None and str(args.spec).strip().isdigit():
                strat_id = int(str(args.spec).strip())
            else:
                pass
            if strat_id is None:
                raise validation_error(
                    "HTTP API 模式 `strategies signal` 需要指定数字 --strategy <ID>"
                )
            else:
                pass
            params = {"as_of": args.as_of} if args.as_of else None
            data = _client_for(runtime, api_client).get_json(
                f"/api/strategies/{strat_id}/signal", params=params
            )
            return data.get("data_as_of"), dict(data), [], None, False
        else:
            assert conn is not None
            raw_spec = str(args.strategy) if args.strategy is not None else args.spec
            if not raw_spec:
                raise validation_error("必须提供 --strategy <ID> 或 --spec")
            else:
                pass
            ns = argparse.Namespace(spec=raw_spec, as_of=args.as_of)
            try:
                as_of, sig_data, warns = strat_cli.run_strategy_signal_cmd(conn, ns, now)
            except ValueError as exc:
                raise validation_error(str(exc)) from exc
            return as_of, sig_data, warns, store.read_generation(conn), False

    elif kind == "qualify":
        return qualify_cli.run_strategies_qualify(
            runtime, args, now, conn=conn, api_client=api_client
        )

    elif kind in ("retire-legacy", "register-pillars", "rerun-v16"):
        if use_api:
            raise validation_error(
                f"参数无效：命令 `strategies {kind}` 暂不支持 `--api`，请改用 `--db`",
                code="api_transport_unsupported",
            )
        else:
            pass
        assert conn is not None
        if kind == "retire-legacy":
            return proto_v16_cli.run_retire_legacy(conn, runtime, args, now)
        elif kind == "register-pillars":
            return proto_v16_cli.run_register_pillars(conn, runtime, args, now)
        else:
            return proto_v16_cli.run_rerun_v16(conn, runtime, args, now)

    else:
        if use_api:
            params = {"limit": args.limit}
            if args.spec_hash:
                params["spec_hash"] = args.spec_hash
            else:
                pass
            if args.family:
                params["hypothesis_family"] = args.family
            else:
                pass
            if args.protocol_version:
                params["protocol_version"] = args.protocol_version
            else:
                pass
            data = _client_for(runtime, api_client).get_json(
                "/api/strategies/trials", params=params
            )
            return None, dict(data), [], None, False
        else:
            assert conn is not None
            res = strategies_screen.list_strategy_trials_endpoint(
                conn,
                spec_hash=args.spec_hash,
                hypothesis_family=args.family,
                protocol_version=args.protocol_version,
                limit=args.limit,
            )
            return None, res.model_dump(), [], store.read_generation(conn), False


def ops_markdown(payload: dict[str, Any]) -> str:
    """Concise human-readable Markdown renderer for v4 agent operations commands."""
    cmd = payload.get("command", "ops")
    if cmd in ("events qualify", "strategies qualify"):
        return qualify_cli.qualify_markdown(payload)
    elif cmd in (
        "strategies retire-legacy",
        "strategies register-pillars",
        "strategies rerun-v16",
    ):
        return proto_v16_cli.proto_v16_markdown(payload)
    else:
        pass
    d = payload["data"]
    lines = markdown_header(f"控制面操作 · {cmd}", payload)
    if cmd == "watchlist list":
        for lst in d.get("lists") or []:
            lines += ["", f"## {lst.get('title', lst.get('key'))}", ""]
            rows = [
                [
                    r["symbol"],
                    r["kind"],
                    "★" if r.get("starred") else "",
                    num(r.get("close")),
                    num(r.get("change_pct"), 2, "%"),
                ]
                for r in lst.get("rows") or []
            ]
            lines += table(["代码", "类型", "标星", "收盘", "涨跌"], rows) if rows else ["空"]
    elif cmd == "strategies tearsheet":
        ser = d.get("series") or {}
        dates_seq = ser.get("dates") or []
        eq_b_seq = ser.get("equity_b") or []
        final_ret = ((eq_b_seq[-1] - 1.0) * 100.0) if eq_b_seq else None
        start_txt = dates_seq[0] if dates_seq else "—"
        end_txt = dates_seq[-1] if dates_seq else "—"
        syms_txt = ", ".join(d.get("symbols") or [])
        lines += [
            f"- 策略：`#{d.get('strategy_id')} {d.get('strategy_key')} v{d.get('version')}` · "
            f"划分：`{d.get('split')}` · 频率：`{d.get('freq')}`",
            f"- 区间：`{start_txt}` → `{end_txt}`"
            f"（{len(dates_seq)} 点） · Stage B 累计收益：{num(final_ret, 2, '%')}",
            f"- 交易流水事件：{d.get('blotter_total_events', 0)} 笔 · 标的：{syms_txt}",
        ]
        attr_rows = d.get("leg_attribution") or []
        if attr_rows:
            lines += [
                "",
                "## 分腿归因",
                "",
                *table(
                    ["标的", "平均权重", "PnL 贡献", "年化换手", "年化摩擦(bps)", "止损次数"],
                    [
                        [
                            a["symbol"],
                            num((a.get("avg_weight") or 0.0) * 100.0, 1, "%"),
                            num(a.get("pnl_contribution_pct"), 2, "%"),
                            num(a.get("annualized_turnover"), 2, "x"),
                            num(a.get("cost_drag_bps"), 1),
                            str(a.get("stop_count", 0)),
                        ]
                        for a in attr_rows
                    ],
                ),
            ]
        else:
            pass
    elif cmd == "strategies compare":
        lines += [
            f"- 划分：`{d.get('split')}` · 公共区间：`{d.get('common_start')}` → "
            f"`{d.get('common_end')}`（{d.get('n_common_sessions', 0)} 交易日）",
            "",
        ]
        cmp_items = d.get("items") or []
        if cmp_items:
            lines += table(
                ["ID", "策略", "CAGR(B)", "超额(pp)", "HAC夏普", "MaxDD", "Ulcer", "年化换手"],
                [
                    [
                        str(it["strategy_id"]),
                        f"{it['strategy_key']} v{it['version']}",
                        num(it.get("cagr_b_pct"), 2, "%"),
                        num(it.get("active_cagr_pp"), 2, "pp"),
                        num(it.get("hac_sharpe_b"), 2),
                        num(it.get("mdd_b_pct"), 2, "%"),
                        num(it.get("ulcer_b_pct"), 2, "%"),
                        num(it.get("annualized_turnover"), 2, "x"),
                    ]
                    for it in cmp_items
                ],
            )
        else:
            lines.append("无对比项。")
    elif isinstance(d, dict) and "results" in d and isinstance(d["results"], list):
        rows = [
            [
                str(r.get("symbol", "")),
                str(r.get("status", "")),
                str(r.get("new_bars", 0)),
                text(r.get("message")),
            ]
            for r in d["results"]
        ]
        lines += ["", *table(["标的", "状态", "新增", "说明"], rows)] if rows else ["", "无条目。"]
    else:
        lines += [
            "",
            "```json",
            json.dumps(d, ensure_ascii=False, indent=2)[:4000],
            "```",
        ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"
