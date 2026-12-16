"""`tb`: TradingBoard AI-Native CLI control plane (docs/modules/cli.md).

Also runs as `python -m app.cli`. Supports both direct SQLite (`--db` / `TRADINGBOARD_DB`) and
HTTP JSON API (`--api` / `TRADINGBOARD_API_URL`) transports, structured `tb.error/1` errors on
stderr in JSON mode, and 10 deterministic semantic exit codes.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from app import db
from app.cli import (
    contracts,
    control,
    dossier,
    events,
    math_cmd,
    momentum,
    ops_cmd,
    schemas,
    simulate_cmd,
    snapshots,
    strategies,
    valuation,
    warm,
)
from app.cli.envelope import envelope, to_json
from app.cli.errors import (
    EXIT_DATA_OR_SLA_ERROR,
    EXIT_OK,
    EXIT_USAGE,
    EXIT_VALIDATION,
    CliError,
    data_or_sla_error,
    internal_error,
    not_found_error,
    render_error,
    validation_error,
)
from app.cli.transport import (
    DEFAULT_WRITE_TOKEN_ENV,
    CliRuntime,
    resolve_runtime,
)

SNAPSHOTS = {
    "market": "最新客观市场态度、风险结论与宏观/风险/利率/商品读数",
    "breadth": "SP500 内部市场广度（≥95%覆盖门禁 + 幸存者偏差声明）、大小盘背离与进攻/防守比",
    "sectors": "标准 11 + 17 个核心赛道（含 9 个自建篮子）+ 风格的 RS、RRG 与资金流",
    "volatility": "CBOE 期权 IV 期限曲线、信用/流动性与核心指数 ETF 盘中大单流向代理",
    "holdings": "公开 ETF 成分权重只读快照导出（不含任何个人持仓权重）",
}
MOMENTUM_SCAN = (
    "v4 中期波段质量动量榜（63/126/252 对数斜率 × R² ÷ √下行波动）+ Stage-2 趋势与回调买点标记"
)
VALUATION_FACTS = (
    "无状态观察池估值客观事实：4 类商业模式倍数与 5 年分位、高峰低 PE 陷阱警示、"
    "近 4 季质检与 30/90 天 EPS 修正"
)
VALUATION_CALC = "纯函数无状态估值情景与击球区敏感性反算（绝不写入数据库或个人策略）"
VALUATION_DOSSIER = "只读查询与试算已发布的估值研究档案（dossier/1，写入统一走 HTTP PUT）"
EVENT_BACKTEST = (
    "声明式事件流历史回测（点时防前瞻、5/21/63日收益/胜率/回撤对照、硬门槛与失效条件，绝不写库）"
)
STRATEGY_BACKTEST = (
    "声明式策略 Dev 描述性回测（严格只读、物理截断于 OOS 封存日之前，绝不写库、不泄露 OOS）"
)
STRATEGY_SIGNAL = (
    "声明式策略目标暴露只读信号 target_exposure/1"
    "（严格只读，data 与 HTTP /signal 规范 JSON 逐字节等价）"
)
DATA_STATUS = "查询数据库 generation、as_of 与数据集新鲜度摘要（支持 --db 与 --api 双通道）"
DATA_STALE = "查询全部滞后、隔离或缺失数据集明细（支持 --group 与 --db / --api 双通道）"
LEDGER_VERIFY = "校验 event_trials / strategy_trials 四触发器哈希链与分红覆盖完整性（异常退出 21）"
LEGACY_CHECK = "严格只读（mode=ro）校验本地可选历史数据源覆盖率、日期范围与重叠一致性"
WARM_CACHE = "通过本机回环 HTTP 串行预热全站页面与状态缓存（供定时刷新后调用）"
SCHEMA_HELP = "离线查询 tb CLI 契约目录与 Draft 2020-12 JSON Schema（无需数据库）"


def _add_global_flags(parser: argparse.ArgumentParser, *, suppress_defaults: bool) -> None:
    """Register global agent control-plane flags on root and subparsers."""
    d_none = argparse.SUPPRESS if suppress_defaults else None
    d_false = argparse.SUPPRESS if suppress_defaults else False
    parser.add_argument(
        "--format",
        choices=("json", "md"),
        default=d_none,
        help="输出格式（默认 json）",
    )
    parser.add_argument(
        "--json",
        dest="json_mode",
        action="store_true",
        default=d_false,
        help="显式启用 JSON 输出（与 --format json 等价，默认即 JSON）",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        default=d_false,
        help="输出单行紧凑 JSON（适合 Agent 管道消费）",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=d_none,
        help="数据库文件；默认读 TRADINGBOARD_DB，再默认 data/tradingboard.sqlite",
    )
    parser.add_argument(
        "--api",
        default=d_none,
        help="远程或本机 HTTP API 地址（或读 TRADINGBOARD_API_URL，与 --db 互斥）",
    )
    parser.add_argument(
        "--write-token-env",
        default=d_none,
        help=(
            "承载写操作令牌的环境变量名（默认优先 TB_AGENT_TOKEN / TB_HUMAN_TOKEN，"
            f"兼容已弃用的 {DEFAULT_WRITE_TOKEN_ENV}，绝不从命令行明文传密钥）"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=d_false,
        help="试算/演练模式（校验并预览而不落盘）",
    )
    parser.add_argument(
        "--actor",
        choices=("agent", "human"),
        default=d_none,
        help="执行主体角色（agent 或 human，默认读 TB_ACTOR 再默认 agent）",
    )
    parser.add_argument(
        "--actor-id",
        default=d_none,
        help="执行主体标识（默认读 TB_ACTOR_ID）",
    )


def _common(sub: argparse.ArgumentParser) -> None:
    _add_global_flags(sub, suppress_defaults=True)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tb", description="TradingBoard AI-Native CLI 控制面")
    _add_global_flags(parser, suppress_defaults=False)
    commands = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    snapshot = commands.add_parser("snapshot", help="导出只读快照", description="导出只读快照")
    kinds = snapshot.add_subparsers(dest="kind", required=True, metavar="<kind>")
    for name, summary in SNAPSHOTS.items():
        sub_snap = kinds.add_parser(name, help=summary, description=summary)
        _common(sub_snap)
        if name == "breadth":
            sub_snap.add_argument(
                "--as-of",
                default=None,
                help="截断日期 YYYY-MM-DD（默认最新交易日）",
            )
        elif name == "holdings":
            sub_snap.add_argument(
                "--etf",
                default=None,
                help="仅导出指定公开 ETF（支持逗号分隔，如 SPY,XLK）；省略则导出全部已存公开 ETF",
            )
        else:
            pass

    data_cmd = commands.add_parser(
        "data", help="数据状态与新鲜度控制面", description="数据状态与新鲜度控制面"
    )
    data_actions = data_cmd.add_subparsers(dest="kind", required=True, metavar="<action>")
    sub_data_status = data_actions.add_parser("status", help=DATA_STATUS, description=DATA_STATUS)
    _common(sub_data_status)
    sub_data_stale = data_actions.add_parser("stale", help=DATA_STALE, description=DATA_STALE)
    _common(sub_data_stale)
    control.add_stale_arguments(sub_data_stale)
    ops_cmd.add_data_ops_subcommands(data_actions, _common)

    wl_cmd = commands.add_parser(
        "watchlist", help="观察池名单管理与查询（严禁写入个人持仓）", description="观察池名单管理"
    )
    wl_actions = wl_cmd.add_subparsers(dest="kind", required=True, metavar="<action>")
    ops_cmd.add_watchlist_subcommands(wl_actions, _common)

    mkt_cmd = commands.add_parser(
        "market", help="市场板块/主题明细查询", description="市场板块/主题明细查询"
    )
    mkt_actions = mkt_cmd.add_subparsers(dest="kind", required=True, metavar="<action>")
    ops_cmd.add_market_subcommands(mkt_actions, _common)

    math_parser = commands.add_parser(
        "math",
        help="量化数学、波动建模、PCA 与状态稳定性分析（无状态只读）",
        description="量化数学、波动建模、PCA 与状态稳定性分析",
    )
    math_actions = math_parser.add_subparsers(dest="kind", required=True, metavar="<action>")
    math_cmd.add_math_subcommands(math_actions, _common)

    sim_parser = commands.add_parser(
        "simulate",
        help="确定性非高斯蒙特卡洛模拟与快照管理",
        description="确定性非高斯蒙特卡洛模拟与快照管理",
    )
    sim_actions = sim_parser.add_subparsers(dest="kind", required=True, metavar="<action>")
    simulate_cmd.add_simulate_subcommands(sim_actions, _common)

    ledger_cmd = commands.add_parser(
        "ledger", help="不可篡改账本与数据完整性核验", description="不可篡改账本与数据完整性核验"
    )
    ledger_actions = ledger_cmd.add_subparsers(dest="kind", required=True, metavar="<action>")
    sub_ledger_verify = ledger_actions.add_parser(
        "verify", help=LEDGER_VERIFY, description=LEDGER_VERIFY
    )
    _common(sub_ledger_verify)

    scan = commands.add_parser("momentum", help="动量榜扫描", description="动量榜扫描")
    actions = scan.add_subparsers(dest="kind", required=True, metavar="<action>")
    sub = actions.add_parser("scan", help=MOMENTUM_SCAN, description=MOMENTUM_SCAN)
    _common(sub)
    momentum.add_arguments(sub)

    val = commands.add_parser(
        "valuation", help="无状态估值研究与情景计算", description="无状态估值研究与情景计算"
    )
    val_actions = val.add_subparsers(dest="kind", required=True, metavar="<action>")
    sub_facts = val_actions.add_parser("facts", help=VALUATION_FACTS, description=VALUATION_FACTS)
    _common(sub_facts)
    valuation.add_facts_arguments(sub_facts)
    sub_calc = val_actions.add_parser("calc", help=VALUATION_CALC, description=VALUATION_CALC)
    _common(sub_calc)
    valuation.add_calc_arguments(sub_calc)
    sub_dossier = val_actions.add_parser(
        "dossier", help=VALUATION_DOSSIER, description=VALUATION_DOSSIER
    )
    dossier_actions = sub_dossier.add_subparsers(
        dest="dossier_action", required=True, metavar="<action>"
    )
    sub_d_list = dossier_actions.add_parser("list", help="列出已发布研究档案与实时空间/触发状态")
    _common(sub_d_list)
    dossier.add_list_arguments(sub_d_list)
    sub_d_get = dossier_actions.add_parser("get", help="读取指定个股的研究档案与实时重算视图")
    _common(sub_d_get)
    dossier.add_get_arguments(sub_d_get)
    sub_d_hist = dossier_actions.add_parser("history", help="查看指定个股的研究档案版本历史")
    _common(sub_d_hist)
    dossier.add_history_arguments(sub_d_hist)
    sub_d_val = dossier_actions.add_parser(
        "validate", help="无状态校验并试算本地 dossier/1 JSON 文件（绝不写库）"
    )
    _common(sub_d_val)
    dossier.add_validate_arguments(sub_d_val)
    sub_d_ground = dossier_actions.add_parser(
        "verify-grounding",
        help=(
            "无状态确定性核验 dossier/1 事实容差、tb_data_hash、非空证据与 PIT 截断"
            "（支持 --db / --api，绝不写库）"
        ),
    )
    _common(sub_d_ground)
    dossier.add_verify_grounding_arguments(sub_d_ground)
    ops_cmd.add_valuation_ops_subcommands(val_actions, dossier_actions, _common)

    events_cmd = commands.add_parser(
        "events",
        help="事件全生命周期管理（目录/列表/雷达/探索/受门控晋升检验/挂出/归档）",
        description="事件全生命周期管理",
    )
    events_actions = events_cmd.add_subparsers(dest="kind", required=True, metavar="<action>")
    ops_cmd.add_events_subcommands(events_actions, _common)

    strategies_cmd = commands.add_parser(
        "strategies",
        help="策略全生命周期管理（列表/创建/探索/受门控晋升检验/晋升/归档/信号）",
        description="策略全生命周期管理",
    )
    strategies_actions = strategies_cmd.add_subparsers(
        dest="kind", required=True, metavar="<action>"
    )
    ops_cmd.add_strategies_subcommands(strategies_actions, _common)

    sub_eb = commands.add_parser("event-backtest", help=EVENT_BACKTEST, description=EVENT_BACKTEST)
    _common(sub_eb)
    events.add_backtest_arguments(sub_eb)

    strat = commands.add_parser(
        "strategy",
        help="声明式策略验证只读回测与目标暴露信号",
        description="声明式策略验证只读回测与目标暴露信号",
    )
    strat_actions = strat.add_subparsers(dest="kind", required=True, metavar="<action>")
    sub_strat_bt = strat_actions.add_parser(
        "backtest", help=STRATEGY_BACKTEST, description=STRATEGY_BACKTEST
    )
    _common(sub_strat_bt)
    strategies.add_backtest_arguments(sub_strat_bt)
    sub_strat_sig = strat_actions.add_parser(
        "signal", help=STRATEGY_SIGNAL, description=STRATEGY_SIGNAL
    )
    _common(sub_strat_sig)
    strategies.add_signal_arguments(sub_strat_sig)

    leg = commands.add_parser(
        "legacy", help="本地历史数据源只读校验", description="本地历史数据源只读校验"
    )
    leg_actions = leg.add_subparsers(dest="kind", required=True, metavar="<action>")
    sub_leg_check = leg_actions.add_parser("check", help=LEGACY_CHECK, description=LEGACY_CHECK)
    _common(sub_leg_check)
    events.add_legacy_check_arguments(sub_leg_check)

    sub_warm = commands.add_parser("warm", help=WARM_CACHE, description=WARM_CACHE)
    _common(sub_warm)
    warm.add_arguments(sub_warm)

    sub_schema = commands.add_parser("schema", help=SCHEMA_HELP, description=SCHEMA_HELP)
    _common(sub_schema)
    sub_schema.add_argument(
        "--list",
        action="store_true",
        help="列出全部 CLI 命令契约目录（输出 tb.schema/1 标准信封）",
    )
    sub_schema.add_argument(
        "target",
        nargs="*",
        metavar="<command>",
        help="命令名称、别名、契约版本（如 market、snapshot market、tb.market/1）或 list",
    )
    return parser


def _resolved_command_name(args: argparse.Namespace) -> str | None:
    cmd = getattr(args, "command", None)
    if not isinstance(cmd, str):
        return None
    elif cmd == "valuation" and getattr(args, "kind", None) == "dossier":
        action = getattr(args, "dossier_action", None)
        return f"valuation dossier {action}" if action else "valuation dossier"
    elif cmd in (
        "snapshot",
        "data",
        "ledger",
        "momentum",
        "valuation",
        "strategy",
        "legacy",
        "math",
        "simulate",
        "watchlist",
        "market",
        "events",
        "strategies",
    ):
        kind = getattr(args, "kind", None)
        return f"{cmd} {kind}" if kind else cmd
    else:
        return cmd


def _open(path: Path | None) -> sqlite3.Connection:
    """Open an existing database only in read-only mode; never leave a new empty file behind."""
    target = path if path is not None else db.db_path()
    if not target.is_file():
        raise data_or_sla_error(
            f"数据库不存在：{target}（先运行 make refresh，或用 --db 指定）",
            code="db_not_found",
            retryable=False,
            details={"db_path": str(target)},
        )
    else:
        pass
    try:
        return db.connect(target, readonly=True)
    except sqlite3.Error as exc:
        raise data_or_sla_error(
            f"无法读取数据库 {target}：{exc}",
            code="db_unreadable",
            retryable=False,
            details={"db_path": str(target)},
        ) from exc


def _open_rw(path: Path | None) -> sqlite3.Connection:
    """Open an existing database in read-write mode for mutating CLI operations."""
    target = path if path is not None else db.db_path()
    if not target.is_file():
        raise data_or_sla_error(
            f"数据库不存在：{target}（先运行 make refresh，或用 --db 指定）",
            code="db_not_found",
            retryable=False,
            details={"db_path": str(target)},
        )
    else:
        pass
    try:
        return db.connect(target, readonly=False)
    except sqlite3.Error as exc:
        raise data_or_sla_error(
            f"无法以可写模式打开数据库 {target}：{exc}",
            code="db_unreadable",
            retryable=False,
            details={"db_path": str(target)},
        ) from exc


def _momentum(
    conn: sqlite3.Connection, args: argparse.Namespace, now: datetime
) -> momentum.Snapshot:
    try:
        return momentum.scan(conn, args, now)
    except ValueError as exc:
        raise validation_error(f"参数无效：{exc}") from exc


_API_SUPPORTED_COMMANDS: frozenset[str] = frozenset(
    {
        "snapshot market",
        "snapshot breadth",
        "snapshot volatility",
        "snapshot sectors",
        "snapshot holdings",
        "momentum scan",
        "valuation facts",
        "valuation calc",
        "valuation dossier list",
        "valuation dossier get",
        "valuation dossier history",
        "valuation dossier validate",
        "strategy backtest",
        "strategy signal",
        "warm",
        "data status",
        "data stale",
        "data refresh",
        "data sync-symbols",
        "data sync-spx",
        "data catchup",
        "data sync-weekly",
        "data sync-fundamentals",
        "data sync-dividends",
        "data sync-flows",
        "ledger verify",
        "math metrics",
        "math factors",
        "math vol",
        "math cov",
        "math pca",
        "math stationarity",
        "math regime-matrix",
        "math cross-asset",
        "simulate run",
        "simulate list",
        "simulate get",
        "simulate compare",
        "watchlist list",
        "watchlist add",
        "watchlist star",
        "watchlist remove",
        "market sector",
        "valuation history",
        "valuation dossier verify-grounding",
        "valuation dossier put",
        "valuation dossier archive",
        "events catalog",
        "events list",
        "events get",
        "events radar",
        "events timeline",
        "events create",
        "events backtest",
        "events explore",
        "events promote-check",
        "events publish",
        "events unpublish",
        "events archive",
        "events trials",
        "events qualify",
        "strategies list",
        "strategies get",
        "strategies create",
        "strategies backtest",
        "strategies tearsheet",
        "strategies compare",
        "strategies explore",
        "strategies promote-check",
        "strategies promote",
        "strategies unpublish",
        "strategies archive",
        "strategies signal",
        "strategies trials",
        "strategies qualify",
    }
)


def _reject_unsupported_api_transport(cmd_label: str | None) -> None:
    label = cmd_label or "<unknown>"
    raise validation_error(
        f"参数无效：命令 `{label}` 暂不支持 `--api` / `TRADINGBOARD_API_URL` 远程传输，"
        "请改用 `--db` 或调用对应 HTTP 接口",
        code="api_transport_unsupported",
        details={
            "command": label,
            "supported_api_commands": sorted(_API_SUPPORTED_COMMANDS),
        },
    )


def _run(args: argparse.Namespace, runtime: CliRuntime, now: datetime) -> tuple[str, int]:
    fmt = runtime.output_format
    compact = runtime.compact
    cmd_label = _resolved_command_name(args)

    if runtime.explicit_api and cmd_label not in _API_SUPPORTED_COMMANDS:
        _reject_unsupported_api_transport(cmd_label)
    else:
        pass

    if args.command == "schema":
        if args.list and args.target:
            raise validation_error(
                "参数无效：--list 与命令参数不能同时指定",
                code="conflicting_flags",
            )
        elif args.list or (len(args.target) == 1 and args.target[0].strip().lower() == "list"):
            payload = envelope("schema", None, schemas.schema_list_data(), [], now)
            out = (
                schemas.schema_list_markdown(payload)
                if fmt == "md"
                else to_json(payload, compact=compact) + "\n"
            )
            return out, EXIT_OK
        else:
            try:
                contract = contracts.resolve_command(args.target)
            except ValueError as exc:
                raise not_found_error(f"参数无效：{exc}", code="unknown_command_schema") from exc
            doc = schemas.build_command_schema(contract.command)
            out = (
                schemas.schema_doc_markdown(doc)
                if fmt == "md"
                else to_json(doc, compact=compact) + "\n"
            )
            return out, EXIT_OK
    else:
        pass

    if args.command == "warm":
        try:
            as_of, data, warnings, all_ok = warm.run_warm(args, runtime=runtime)
        except ValueError as exc:
            raise validation_error(f"参数无效：{exc}") from exc
        payload = envelope("warm", as_of, data, warnings, now)
        out = (
            warm.warm_markdown(payload) if fmt == "md" else to_json(payload, compact=compact) + "\n"
        )
        return out, EXIT_OK if all_ok else EXIT_DATA_OR_SLA_ERROR
    else:
        pass

    if args.command == "legacy" and args.kind == "check":
        if runtime.use_api():
            _reject_unsupported_api_transport(cmd_label)
        else:
            pass
        as_of, data, warnings = events.run_legacy_check(args)
        payload = envelope("legacy check", as_of, data, warnings, now)
        out = (
            events.legacy_check_markdown(payload)
            if fmt == "md"
            else to_json(payload, compact=compact) + "\n"
        )
        return out, EXIT_OK
    else:
        pass

    if args.command == "math":
        conn_math: sqlite3.Connection | None = None
        if not runtime.use_api():
            conn_math = _open(runtime.db_path)
        else:
            pass
        try:
            as_of, data, warnings, db_gen = math_cmd.run_math_command(
                args.kind, runtime, args, now, conn=conn_math
            )
        except sqlite3.Error as exc:
            raise data_or_sla_error(
                f"无法读取数据库 {runtime.db_path or db.db_path()}：{exc}",
                code="db_unreadable",
                retryable=False,
            ) from exc
        finally:
            if conn_math is not None:
                conn_math.close()
            else:
                pass
        payload = envelope(
            f"math {args.kind}",
            as_of,
            data,
            warnings,
            now,
            ok=True,
            dry_run=runtime.dry_run,
            idempotent_replay=False,
            db_generation=db_gen,
            actor=runtime.actor.to_dict(),
        )
        out = (
            math_cmd.math_markdown(payload)
            if fmt == "md"
            else to_json(payload, compact=compact) + "\n"
        )
        return out, EXIT_OK
    else:
        pass

    if args.command == "simulate":
        conn_sim: sqlite3.Connection | None = None
        if not runtime.use_api():
            needs_rw = simulate_cmd.simulate_needs_write(args.kind, args, runtime)
            conn_sim = _open_rw(runtime.db_path) if needs_rw else _open(runtime.db_path)
        else:
            pass
        try:
            as_of, data, warnings, db_gen, replayed = simulate_cmd.run_simulate_command(
                args.kind, runtime, args, now, conn=conn_sim
            )
        except sqlite3.Error as exc:
            raise data_or_sla_error(
                f"无法访问数据库 {runtime.db_path or db.db_path()}：{exc}",
                code="db_unreadable",
                retryable=False,
            ) from exc
        finally:
            if conn_sim is not None:
                conn_sim.close()
            else:
                pass
        payload = envelope(
            f"simulate {args.kind}",
            as_of,
            data,
            warnings,
            now,
            ok=True,
            dry_run=runtime.dry_run,
            idempotent_replay=replayed,
            db_generation=db_gen,
            actor=runtime.actor.to_dict(),
        )
        out = (
            simulate_cmd.simulate_markdown(payload)
            if fmt == "md"
            else to_json(payload, compact=compact) + "\n"
        )
        return out, EXIT_OK
    else:
        pass

    is_v4_ops = (
        (args.command == "data" and args.kind not in ("status", "stale"))
        or args.command in ("watchlist", "market", "events", "strategies")
        or (args.command == "valuation" and args.kind == "history")
        or (
            args.command == "valuation"
            and args.kind == "dossier"
            and args.dossier_action in ("put", "archive")
        )
    )
    if is_v4_ops:
        assert cmd_label is not None
        conn_ops: sqlite3.Connection | None = None
        if not runtime.use_api():
            needs_rw = ops_cmd.command_needs_write(cmd_label, runtime, args=args)
            conn_ops = _open_rw(runtime.db_path) if needs_rw else _open(runtime.db_path)
        else:
            pass
        try:
            if args.command == "data":
                as_of, data, warnings, db_gen, replayed = ops_cmd.run_data_ops(
                    args.kind, runtime, args, now, conn=conn_ops
                )
            elif args.command == "watchlist":
                as_of, data, warnings, db_gen, replayed = ops_cmd.run_watchlist_ops(
                    args.kind, runtime, args, now, conn=conn_ops
                )
            elif args.command == "market":
                as_of, data, warnings, db_gen, replayed = ops_cmd.run_market_sector(
                    runtime, args, now, conn=conn_ops
                )
            elif args.command == "valuation" and args.kind == "history":
                as_of, data, warnings, db_gen, replayed = ops_cmd.run_valuation_history(
                    runtime, args, now, conn=conn_ops
                )
            elif args.command == "valuation" and args.dossier_action == "put":
                as_of, data, warnings, db_gen, replayed = ops_cmd.run_dossier_put(
                    runtime, args, now, conn=conn_ops
                )
            elif args.command == "valuation" and args.dossier_action == "archive":
                as_of, data, warnings, db_gen, replayed = ops_cmd.run_dossier_archive(
                    runtime, args, now, conn=conn_ops
                )
            elif args.command == "events":
                as_of, data, warnings, db_gen, replayed = ops_cmd.run_events_ops(
                    args.kind, runtime, args, now, conn=conn_ops
                )
            else:
                as_of, data, warnings, db_gen, replayed = ops_cmd.run_strategies_ops(
                    args.kind, runtime, args, now, conn=conn_ops
                )
        except sqlite3.Error as exc:
            raise data_or_sla_error(
                f"无法访问数据库 {runtime.db_path or db.db_path()}：{exc}",
                code="db_unreadable",
                retryable=False,
            ) from exc
        finally:
            if conn_ops is not None:
                conn_ops.close()
            else:
                pass
        _experimental_ops_schemas = {
            "data unquarantine": "tb.data.unquarantine/1",
            "strategies tearsheet": "tb.strategies.tearsheet/1",
            "strategies compare": "tb.strategies.compare/1",
        }
        _privileged_ops = {
            "events promote-check",
            "events publish",
            "strategies promote-check",
            "strategies promote",
        }
        _agent_only_ops = {
            "events qualify",
            "strategies qualify",
        }
        if cmd_label in _agent_only_ops:
            eff_actor_type = "agent"
        else:
            eff_actor_type = runtime.resolve_effective_actor(
                privileged=cmd_label in _privileged_ops
            )
        eff_actor_dict = {
            "type": eff_actor_type,
            "id": runtime.actor.id,
        }
        if cmd_label in _experimental_ops_schemas:
            payload = {
                "schema_version": _experimental_ops_schemas[cmd_label],
                "envelope_version": contracts.ENVELOPE_VERSION_V1_1,
                "stability": "experimental",
                "command": cmd_label,
                "as_of": as_of,
                "generated_at": now.astimezone(UTC).isoformat(timespec="seconds"),
                "data": data,
                "warnings": warnings,
                "ok": True,
                "dry_run": runtime.dry_run,
                "idempotent_replay": replayed,
                "db_generation": db_gen,
                "actor": eff_actor_dict,
            }
        else:
            payload = envelope(
                cmd_label,
                as_of,
                data,
                warnings,
                now,
                ok=True,
                dry_run=runtime.dry_run,
                idempotent_replay=replayed,
                db_generation=db_gen,
                actor=eff_actor_dict,
            )
        out = (
            ops_cmd.ops_markdown(payload)
            if fmt == "md"
            else to_json(payload, compact=compact) + "\n"
        )
        return out, EXIT_OK
    else:
        pass

    if args.command in ("data", "ledger"):
        conn_ctl: sqlite3.Connection | None = None
        if not runtime.use_api():
            conn_ctl = _open(runtime.db_path)
        else:
            pass
        try:
            if args.command == "data" and args.kind == "status":
                as_of, data, warnings, db_gen = control.run_data_status(runtime, now, conn=conn_ctl)
                render = control.data_status_markdown
                cmd_name = "data status"
            elif args.command == "data" and args.kind == "stale":
                as_of, data, warnings, db_gen = control.run_data_stale(
                    runtime, args, now, conn=conn_ctl
                )
                render = control.data_stale_markdown
                cmd_name = "data stale"
            else:
                as_of, data, warnings, db_gen = control.run_ledger_verify(
                    runtime, now, conn=conn_ctl
                )
                render = control.ledger_verify_markdown
                cmd_name = "ledger verify"
        except sqlite3.Error as exc:
            raise data_or_sla_error(
                f"无法读取数据库 {runtime.db_path or db.db_path()}：{exc}",
                code="db_unreadable",
                retryable=False,
            ) from exc
        finally:
            if conn_ctl is not None:
                conn_ctl.close()
            else:
                pass
        payload = envelope(
            cmd_name,
            as_of,
            data,
            warnings,
            now,
            ok=True,
            dry_run=runtime.dry_run,
            idempotent_replay=False,
            db_generation=db_gen,
            actor=runtime.actor.to_dict(),
        )
        out = render(payload) if fmt == "md" else to_json(payload, compact=compact) + "\n"
        return out, EXIT_OK
    else:
        pass

    if args.command == "valuation" and args.kind == "calc":
        try:
            req = valuation.load_calc_request(args.spec, args.as_of)
        except ValueError as exc:
            raise validation_error(f"参数无效：{exc}") from exc
        if runtime.use_api():
            as_of, data, warnings = valuation.calc_api(req, runtime)
        else:
            needs_db = valuation.calc_needs_db(req)
            conn_calc: sqlite3.Connection | None = _open(runtime.db_path) if needs_db else None
            try:
                try:
                    as_of, data, warnings = valuation.calc(req, conn_calc, now)
                except ValueError as exc:
                    raise validation_error(f"参数无效：{exc}") from exc
            except sqlite3.Error as exc:
                raise data_or_sla_error(
                    f"无法读取数据库 {runtime.db_path or db.db_path()}：{exc}",
                    code="db_unreadable",
                    retryable=False,
                ) from exc
            finally:
                if conn_calc is not None:
                    conn_calc.close()
                else:
                    pass
        payload = envelope(f"{args.command} {args.kind}", as_of, data, warnings, now)
        out = (
            valuation.calc_markdown(payload)
            if fmt == "md"
            else to_json(payload, compact=compact) + "\n"
        )
        return out, EXIT_OK
    else:
        pass

    if (
        args.command == "valuation"
        and args.kind == "dossier"
        and args.dossier_action == "verify-grounding"
    ):
        try:
            inp = dossier.load_dossier_input(args.file)
        except ValueError as exc:
            raise validation_error(f"参数无效：{exc}") from exc
        conn_ground: sqlite3.Connection | None = None
        if not runtime.use_api():
            target_db = runtime.db_path if runtime.db_path is not None else db.db_path()
            if runtime.db_path is not None:
                conn_ground = _open(runtime.db_path)
            elif target_db.is_file():
                conn_ground = _open(target_db)
            else:
                conn_ground = None
        else:
            pass
        try:
            try:
                as_of, data, warnings, db_gen, grounded_ok = dossier.verify_grounding_dossier_cmd(
                    inp, runtime, args, now, conn=conn_ground
                )
            except ValueError as exc:
                raise validation_error(f"参数无效：{exc}") from exc
        except sqlite3.Error as exc:
            raise data_or_sla_error(
                f"无法读取数据库 {runtime.db_path or db.db_path()}：{exc}",
                code="db_unreadable",
                retryable=False,
            ) from exc
        finally:
            if conn_ground is not None:
                conn_ground.close()
            else:
                pass
        payload = {
            "schema_version": "tb.valuation.dossier.verify_grounding/1",
            "envelope_version": contracts.ENVELOPE_VERSION_V1_1,
            "stability": "experimental",
            "command": "valuation dossier verify-grounding",
            "as_of": as_of,
            "generated_at": now.astimezone(UTC).isoformat(timespec="seconds"),
            "data": data,
            "warnings": warnings,
            "ok": grounded_ok,
            "dry_run": runtime.dry_run,
            "idempotent_replay": False,
            "db_generation": db_gen,
            "actor": runtime.actor.to_dict(),
        }
        out = (
            dossier.verify_grounding_markdown(payload)
            if fmt == "md"
            else to_json(payload, compact=compact) + "\n"
        )
        return out, EXIT_OK if grounded_ok else EXIT_VALIDATION
    else:
        pass

    if args.command == "valuation" and args.kind == "dossier" and args.dossier_action == "validate":
        try:
            inp = dossier.load_dossier_input(args.file)
        except ValueError as exc:
            raise validation_error(f"参数无效：{exc}") from exc
        if runtime.use_api():
            as_of, data, warnings = dossier.validate_dossier_api(inp, runtime, args)
        else:
            target_db = runtime.db_path if runtime.db_path is not None else db.db_path()
            if runtime.db_path is not None:
                conn_val: sqlite3.Connection | None = _open(runtime.db_path)
            elif target_db.is_file():
                conn_val = _open(target_db)
            else:
                conn_val = None
            try:
                try:
                    as_of, data, warnings = dossier.validate_dossier_cmd(inp, conn_val, args, now)
                except ValueError as exc:
                    raise validation_error(f"参数无效：{exc}") from exc
            except sqlite3.Error as exc:
                raise data_or_sla_error(
                    f"无法读取数据库 {runtime.db_path or db.db_path()}：{exc}",
                    code="db_unreadable",
                    retryable=False,
                ) from exc
            finally:
                if conn_val is not None:
                    conn_val.close()
                else:
                    pass
        payload = envelope("valuation dossier validate", as_of, data, warnings, now)
        out = (
            dossier.validate_markdown(payload)
            if fmt == "md"
            else to_json(payload, compact=compact) + "\n"
        )
        return out, EXIT_OK
    else:
        pass

    if runtime.use_api():
        if args.command == "event-backtest":
            _reject_unsupported_api_transport(cmd_label)
        elif args.command == "strategy" and args.kind == "backtest":
            try:
                as_of, data, warnings = strategies.run_strategy_backtest_api(runtime, args)
            except ValueError as exc:
                raise validation_error(f"参数无效：{exc}") from exc
            render = strategies.strategy_backtest_markdown
            cmd_name = "strategy backtest"
        elif args.command == "strategy" and args.kind == "signal":
            try:
                as_of, data, warnings = strategies.run_strategy_signal_api(runtime, args)
            except ValueError as exc:
                raise validation_error(f"参数无效：{exc}") from exc
            render = strategies.strategy_signal_markdown
            cmd_name = "strategy signal"
        elif args.command == "momentum":
            try:
                as_of, data, warnings = momentum.scan_api(runtime, args)
            except ValueError as exc:
                raise validation_error(f"参数无效：{exc}") from exc
            render = momentum.momentum_markdown
            cmd_name = f"{args.command} {args.kind}"
        elif args.command == "valuation" and args.kind == "dossier":
            try:
                if args.dossier_action == "list":
                    as_of, data, warnings = dossier.list_dossiers_api(runtime, args)
                    render = dossier.list_markdown
                elif args.dossier_action == "get":
                    as_of, data, warnings = dossier.get_dossier_api(runtime, args)
                    render = dossier.view_markdown
                else:
                    as_of, data, warnings = dossier.history_dossier_api(runtime, args)
                    render = dossier.history_markdown
            except ValueError as exc:
                raise validation_error(f"参数无效：{exc}") from exc
            cmd_name = f"valuation dossier {args.dossier_action}"
        elif args.command == "valuation":
            try:
                as_of, data, warnings = valuation.facts_api(runtime, args)
            except ValueError as exc:
                raise validation_error(f"参数无效：{exc}") from exc
            render = valuation.facts_markdown
            cmd_name = f"{args.command} {args.kind}"
        elif args.kind == "market":
            as_of, data, warnings = snapshots.market_api(runtime)
            render = snapshots.market_markdown
            cmd_name = f"{args.command} {args.kind}"
        elif args.kind == "breadth":
            try:
                as_of, data, warnings = snapshots.breadth_api(runtime, as_of=args.as_of)
            except ValueError as exc:
                raise validation_error(f"参数无效：{exc}") from exc
            render = snapshots.breadth_markdown
            cmd_name = f"{args.command} {args.kind}"
        elif args.kind == "volatility":
            as_of, data, warnings = snapshots.volatility_api(runtime)
            render = snapshots.volatility_markdown
            cmd_name = f"{args.command} {args.kind}"
        elif args.kind == "holdings":
            try:
                as_of, data, warnings = snapshots.holdings_api(runtime, etf_filter=args.etf)
            except ValueError as exc:
                raise validation_error(f"参数无效：{exc}") from exc
            render = snapshots.holdings_markdown
            cmd_name = f"{args.command} {args.kind}"
        else:
            as_of, data, warnings = snapshots.sectors_api(runtime)
            render = snapshots.sectors_markdown
            cmd_name = f"{args.command} {args.kind}"
    else:
        conn = _open(runtime.db_path)
        try:
            if args.command == "event-backtest":
                try:
                    as_of, data, warnings = events.run_event_backtest(conn, args)
                except ValueError as exc:
                    raise validation_error(f"参数无效：{exc}") from exc
                render = events.event_backtest_markdown
                cmd_name = "event-backtest"
            elif args.command == "strategy" and args.kind == "backtest":
                try:
                    as_of, data, warnings = strategies.run_strategy_backtest_cmd(conn, args, now)
                except ValueError as exc:
                    raise validation_error(f"参数无效：{exc}") from exc
                render = strategies.strategy_backtest_markdown
                cmd_name = "strategy backtest"
            elif args.command == "strategy" and args.kind == "signal":
                try:
                    as_of, data, warnings = strategies.run_strategy_signal_cmd(conn, args, now)
                except ValueError as exc:
                    raise validation_error(f"参数无效：{exc}") from exc
                render = strategies.strategy_signal_markdown
                cmd_name = "strategy signal"
            elif args.command == "momentum":
                as_of, data, warnings = _momentum(conn, args, now)
                render = momentum.momentum_markdown
                cmd_name = f"{args.command} {args.kind}"
            elif args.command == "valuation" and args.kind == "dossier":
                try:
                    if args.dossier_action == "list":
                        as_of, data, warnings = dossier.list_dossiers_cmd(conn, args, now)
                        render = dossier.list_markdown
                    elif args.dossier_action == "get":
                        as_of, data, warnings = dossier.get_dossier_cmd(conn, args, now)
                        render = dossier.view_markdown
                    else:
                        as_of, data, warnings = dossier.history_dossier_cmd(conn, args)
                        render = dossier.history_markdown
                except ValueError as exc:
                    raise validation_error(f"参数无效：{exc}") from exc
                cmd_name = f"valuation dossier {args.dossier_action}"
            elif args.command == "valuation":
                try:
                    as_of, data, warnings = valuation.facts(conn, args, now)
                except ValueError as exc:
                    raise validation_error(f"参数无效：{exc}") from exc
                render = valuation.facts_markdown
                cmd_name = f"{args.command} {args.kind}"
            elif args.kind == "market":
                as_of, data, warnings = snapshots.market(conn)
                render = snapshots.market_markdown
                cmd_name = f"{args.command} {args.kind}"
            elif args.kind == "breadth":
                try:
                    as_of, data, warnings = snapshots.breadth(conn, as_of=args.as_of)
                except ValueError as exc:
                    raise validation_error(f"参数无效：{exc}") from exc
                render = snapshots.breadth_markdown
                cmd_name = f"{args.command} {args.kind}"
            elif args.kind == "volatility":
                as_of, data, warnings = snapshots.volatility(conn)
                render = snapshots.volatility_markdown
                cmd_name = f"{args.command} {args.kind}"
            elif args.kind == "holdings":
                try:
                    as_of, data, warnings = snapshots.holdings(conn, etf_filter=args.etf)
                except ValueError as exc:
                    raise validation_error(f"参数无效：{exc}") from exc
                render = snapshots.holdings_markdown
                cmd_name = f"{args.command} {args.kind}"
            else:
                as_of, data, warnings = snapshots.sectors(conn, now)
                render = snapshots.sectors_markdown
                cmd_name = f"{args.command} {args.kind}"
        except sqlite3.Error as exc:
            raise data_or_sla_error(
                f"无法读取数据库 {runtime.db_path or db.db_path()}：{exc}",
                code="db_unreadable",
                retryable=False,
            ) from exc
        finally:
            conn.close()
    payload = envelope(cmd_name, as_of, data, warnings, now)
    out = render(payload) if fmt == "md" else to_json(payload, compact=compact) + "\n"
    return out, EXIT_OK


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    """Entry point for `tb`; returns semantic exit codes (0/2/10/11/12/13/14/20/21/1)."""
    parser = _parser()
    try:
        args = parser.parse_args(argv)
        if args.command == "schema" and not args.list and not args.target:
            parser.error("请指定命令名称（如 `tb schema market`）或使用 `tb schema list`")
        else:
            pass
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE

    cmd_label = _resolved_command_name(args)
    raw_fmt = "md" if getattr(args, "format", None) == "md" else "json"
    compact_flag = bool(getattr(args, "compact", False))
    try:
        runtime = resolve_runtime(args)
        raw_fmt = runtime.output_format
        compact_flag = runtime.compact
        out, code = _run(args, runtime, now or datetime.now(UTC))
    except CliError as exc:
        sys.stderr.write(
            render_error(exc, command=cmd_label, output_format=raw_fmt, compact=compact_flag)
        )
        return exc.exit_code
    except Exception as exc:
        wrapped = internal_error(
            f"内部未处理异常：{type(exc).__name__}: {exc}",
            code="unhandled_exception",
            details={"exception_type": type(exc).__name__},
        )
        sys.stderr.write(
            render_error(wrapped, command=cmd_label, output_format=raw_fmt, compact=compact_flag)
        )
        return wrapped.exit_code
    sys.stdout.write(out)
    return code
