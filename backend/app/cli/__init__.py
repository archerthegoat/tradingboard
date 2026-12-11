"""`tb`: the standard read-only CLI (docs/modules/cli.md). Also runs as `python -m app.cli`."""

import argparse
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from app import db
from app.cli import (
    contracts,
    dossier,
    events,
    momentum,
    schemas,
    snapshots,
    strategies,
    valuation,
    warm,
)
from app.cli.envelope import envelope, to_json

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
LEGACY_CHECK = "严格只读（mode=ro）校验本地可选历史数据源覆盖率、日期范围与重叠一致性"
WARM_CACHE = "通过本机回环 HTTP 串行预热全站 6 页与状态缓存（供定时刷新后调用）"
SCHEMA_HELP = "离线查询 tb CLI 契约目录与 Draft 2020-12 JSON Schema（无需数据库）"


class CliError(Exception):
    """A failure the user can act on; printed to stderr with exit code 1."""


def _common(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--format", choices=("json", "md"), default="json", help="输出格式（默认 json）"
    )
    sub.add_argument(
        "--db",
        type=Path,
        default=None,
        help="数据库文件；默认读 TRADINGBOARD_DB，再默认 data/tradingboard.sqlite",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tb", description="TradingBoard 标准只读 CLI")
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
    events.add_legacy_check_arguments(sub_leg_check)

    sub_warm = commands.add_parser("warm", help=WARM_CACHE, description=WARM_CACHE)
    warm.add_arguments(sub_warm)

    sub_schema = commands.add_parser("schema", help=SCHEMA_HELP, description=SCHEMA_HELP)
    sub_schema.add_argument(
        "--format",
        choices=("json", "md"),
        default="json",
        help="输出格式（默认 json；tb schema <cmd> 直接输出标准 JSON Schema）",
    )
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


def _open(path: Path | None) -> sqlite3.Connection:
    """Open an existing database only in read-only mode; never leave a new empty file behind."""
    target = path if path is not None else db.db_path()
    if not target.is_file():
        raise CliError(f"数据库不存在：{target}（先运行 make refresh，或用 --db 指定）")
    else:
        pass
    try:
        return db.connect(target, readonly=True)
    except sqlite3.Error as exc:
        raise CliError(f"无法读取数据库 {target}：{exc}") from exc


def _momentum(
    conn: sqlite3.Connection, args: argparse.Namespace, now: datetime
) -> momentum.Snapshot:
    try:
        return momentum.scan(conn, args, now)
    except ValueError as exc:
        raise CliError(f"参数无效：{exc}") from exc


def _run(args: argparse.Namespace, now: datetime) -> tuple[str, int]:
    if args.command == "schema":
        if args.list and args.target:
            raise CliError("参数无效：--list 与命令参数不能同时指定")
        elif args.list or (len(args.target) == 1 and args.target[0].strip().lower() == "list"):
            payload = envelope("schema", None, schemas.schema_list_data(), [], now)
            out = (
                schemas.schema_list_markdown(payload)
                if args.format == "md"
                else to_json(payload) + "\n"
            )
            return out, 0
        else:
            try:
                contract = contracts.resolve_command(args.target)
            except ValueError as exc:
                raise CliError(f"参数无效：{exc}") from exc
            doc = schemas.build_command_schema(contract.command)
            out = schemas.schema_doc_markdown(doc) if args.format == "md" else to_json(doc) + "\n"
            return out, 0
    else:
        pass

    if args.command == "warm":
        try:
            as_of, data, warnings, all_ok = warm.run_warm(args)
        except ValueError as exc:
            raise CliError(f"参数无效：{exc}") from exc
        payload = envelope("warm", as_of, data, warnings, now)
        out = warm.warm_markdown(payload) if args.format == "md" else to_json(payload) + "\n"
        return out, 0 if all_ok else 1
    else:
        pass

    if args.command == "legacy" and args.kind == "check":
        as_of, data, warnings = events.run_legacy_check(args)
        payload = envelope("legacy check", as_of, data, warnings, now)
        out = (
            events.legacy_check_markdown(payload)
            if args.format == "md"
            else to_json(payload) + "\n"
        )
        return out, 0
    else:
        pass

    if args.command == "valuation" and args.kind == "calc":
        try:
            req = valuation.load_calc_request(args.spec, args.as_of)
        except ValueError as exc:
            raise CliError(f"参数无效：{exc}") from exc
        conn: sqlite3.Connection | None = _open(args.db) if valuation.calc_needs_db(req) else None
        try:
            try:
                as_of, data, warnings = valuation.calc(req, conn, now)
            except ValueError as exc:
                raise CliError(f"参数无效：{exc}") from exc
            render = valuation.calc_markdown
        except sqlite3.Error as exc:
            raise CliError(f"无法读取数据库 {args.db or db.db_path()}：{exc}") from exc
        finally:
            if conn is not None:
                conn.close()
            else:
                pass
        payload = envelope(f"{args.command} {args.kind}", as_of, data, warnings, now)
        return (render(payload) if args.format == "md" else to_json(payload) + "\n"), 0
    else:
        pass

    if args.command == "valuation" and args.kind == "dossier" and args.dossier_action == "validate":
        try:
            inp = dossier.load_dossier_input(args.file)
        except ValueError as exc:
            raise CliError(f"参数无效：{exc}") from exc
        target_db = args.db if args.db is not None else db.db_path()
        if args.db is not None:
            conn_val: sqlite3.Connection | None = _open(args.db)
        elif target_db.is_file():
            conn_val = _open(target_db)
        else:
            conn_val = None
        try:
            try:
                as_of, data, warnings = dossier.validate_dossier_cmd(inp, conn_val, args, now)
            except ValueError as exc:
                raise CliError(f"参数无效：{exc}") from exc
            render = dossier.validate_markdown
        except sqlite3.Error as exc:
            raise CliError(f"无法读取数据库 {args.db or db.db_path()}：{exc}") from exc
        finally:
            if conn_val is not None:
                conn_val.close()
            else:
                pass
        payload = envelope("valuation dossier validate", as_of, data, warnings, now)
        return (render(payload) if args.format == "md" else to_json(payload) + "\n"), 0
    else:
        pass

    conn = _open(args.db)
    try:
        if args.command == "event-backtest":
            try:
                as_of, data, warnings = events.run_event_backtest(conn, args)
            except ValueError as exc:
                raise CliError(f"参数无效：{exc}") from exc
            render = events.event_backtest_markdown
            cmd_name = "event-backtest"
        elif args.command == "strategy" and args.kind == "backtest":
            try:
                as_of, data, warnings = strategies.run_strategy_backtest_cmd(conn, args, now)
            except ValueError as exc:
                raise CliError(f"参数无效：{exc}") from exc
            render = strategies.strategy_backtest_markdown
            cmd_name = "strategy backtest"
        elif args.command == "strategy" and args.kind == "signal":
            try:
                as_of, data, warnings = strategies.run_strategy_signal_cmd(conn, args, now)
            except ValueError as exc:
                raise CliError(f"参数无效：{exc}") from exc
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
                raise CliError(f"参数无效：{exc}") from exc
            cmd_name = f"valuation dossier {args.dossier_action}"
        elif args.command == "valuation":
            try:
                as_of, data, warnings = valuation.facts(conn, args, now)
            except ValueError as exc:
                raise CliError(f"参数无效：{exc}") from exc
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
                raise CliError(f"参数无效：{exc}") from exc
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
                raise CliError(f"参数无效：{exc}") from exc
            render = snapshots.holdings_markdown
            cmd_name = f"{args.command} {args.kind}"
        else:
            as_of, data, warnings = snapshots.sectors(conn, now)
            render = snapshots.sectors_markdown
            cmd_name = f"{args.command} {args.kind}"
    except sqlite3.Error as exc:
        raise CliError(f"无法读取数据库 {args.db or db.db_path()}：{exc}") from exc
    finally:
        conn.close()
    payload = envelope(cmd_name, as_of, data, warnings, now)
    return (render(payload) if args.format == "md" else to_json(payload) + "\n"), 0


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    """Entry point for `tb`. Returns the exit code: 0 ok, 1 runtime error, 2 bad arguments."""
    parser = _parser()
    try:
        args = parser.parse_args(argv)
        if args.command == "schema" and not args.list and not args.target:
            parser.error("请指定命令名称（如 `tb schema market`）或使用 `tb schema list`")
        else:
            pass
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    try:
        out, code = _run(args, now or datetime.now(UTC))
    except CliError as exc:
        print(f"tb: error: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(out)
    return code
