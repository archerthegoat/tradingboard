"""`tb quant {ranks,factors,compute,freeze-tier-b}` CLI commands."""

from __future__ import annotations

import argparse
import sqlite3
from datetime import datetime
from typing import Any

from app.cli.envelope import markdown_header, markdown_warnings, num, table
from app.cli.errors import validation_error
from app.cli.transport import ApiClient, CliRuntime
from app.domain import cs_factors as csf
from app.screens import factor_lab

QuantResult = tuple[str | None, dict[str, Any], list[str], int | None]


def add_quant_subcommands(subparsers: argparse._SubParsersAction, add_common) -> None:
    sub_ranks = subparsers.add_parser(
        "ranks",
        help="查询最新截面因子排名、行业中性 z 分数与十分位",
        description="查询最新截面因子排名、行业中性 z 分数与十分位",
    )
    add_common(sub_ranks)
    sub_ranks.add_argument("--tier", choices=("A", "B"), default="A", help="资产池层级（A 或 B）")
    sub_ranks.add_argument(
        "--factor",
        default="composite",
        help="因子标识：composite / F1..F6 / F1_MOM..F6_ISSUANCE",
    )
    sub_ranks.add_argument("--as-of", default=None, help="可选截断日期 YYYY-MM-DD")

    sub_factors = subparsers.add_parser(
        "factors",
        help="查询 factor-proto-v1 截面因子评估表",
        description="查询 factor-proto-v1 截面因子评估表",
    )
    add_common(sub_factors)
    sub_factors.add_argument("--tier", choices=("A", "B"), default=None, help="可选层级过滤")
    sub_factors.add_argument(
        "--protocol", default=csf.FACTOR_PROTOCOL_V1, help="评估协议版本（默认 factor-proto-v1）"
    )

    sub_compute = subparsers.add_parser(
        "compute",
        help="执行 Dev 区间 factor-proto-v1 评估并刷新最新截面得分（仅 --db）",
        description="执行 Dev 区间 factor-proto-v1 评估并刷新最新截面得分（仅 --db）",
    )
    add_common(sub_compute)
    sub_compute.add_argument(
        "--tier", choices=("A", "B", "all"), default="all", help="计算层级（A/B/all）"
    )
    sub_compute.add_argument("--as-of", default=None, help="可选最新评分日期 YYYY-MM-DD")

    sub_freeze = subparsers.add_parser(
        "freeze-tier-b",
        help="将 Tier B 周度十分位顶/底组追加冻结至 SHA-256 哈希链前瞻账本（仅 --db）",
        description="将 Tier B 周度十分位顶/底组追加冻结至 SHA-256 哈希链前瞻账本（仅 --db）",
    )
    add_common(sub_freeze)
    sub_freeze.add_argument("--factor", default="COMPOSITE", help="冻结因子（默认 COMPOSITE）")
    sub_freeze.add_argument("--as-of", default=None, help="可选日期 YYYY-MM-DD（默认最新）")


def run_quant_ranks(
    runtime: CliRuntime,
    args: argparse.Namespace,
    *,
    conn: sqlite3.Connection | None = None,
) -> QuantResult:
    try:
        norm_factor = csf.normalize_factor_id(args.factor)
    except ValueError as exc:
        raise validation_error(f"参数无效：{exc}", code="invalid_factor") from exc
    if runtime.use_api():
        client = ApiClient(runtime.api_base_url(), write_token=runtime.resolve_write_token())
        params: dict[str, Any] = {"tier": args.tier, "factor": norm_factor}
        if args.as_of:
            params["as_of"] = args.as_of
        else:
            pass
        data = client.get_json("/api/quant/cross-section", params=params)
    else:
        assert conn is not None
        resp = factor_lab.read_cross_section_ranks(
            conn, tier=args.tier, factor=norm_factor, as_of=args.as_of
        )
        data = resp.model_dump()
    warnings: list[str] = []
    if data.get("tier") == "B":
        warnings.append("Tier B 为未核验幸存者偏差样本（live_rank_only_survivorship_unverified）")
    else:
        pass
    return data.get("as_of"), data, warnings, None


def run_quant_factors(
    runtime: CliRuntime,
    args: argparse.Namespace,
    *,
    conn: sqlite3.Connection | None = None,
) -> QuantResult:
    if runtime.use_api():
        client = ApiClient(runtime.api_base_url(), write_token=runtime.resolve_write_token())
        params: dict[str, Any] = {"protocol": args.protocol}
        if args.tier:
            params["tier"] = args.tier
        else:
            pass
        data = client.get_json("/api/quant/factors", params=params)
    else:
        assert conn is not None
        resp = factor_lab.read_cs_factor_evals(conn, tier=args.tier, protocol=args.protocol)
        data = resp.model_dump()
    return None, data, [], None


def run_quant_compute(
    conn: sqlite3.Connection,
    args: argparse.Namespace,
    *,
    dry_run: bool = False,
) -> QuantResult:
    data = factor_lab.compute_and_persist_cs_factors(
        conn, tier=args.tier, as_of=args.as_of, dry_run=dry_run
    )
    return data.get("as_of"), data, [], None


def run_quant_freeze_tier_b(
    conn: sqlite3.Connection,
    args: argparse.Namespace,
    now: datetime,
    *,
    dry_run: bool = False,
) -> QuantResult:
    try:
        data = factor_lab.freeze_tier_b_forward_ledger(
            conn,
            factor_id=args.factor,
            as_of=args.as_of,
            now=now,
            dry_run=dry_run,
        )
    except ValueError as exc:
        raise validation_error(f"无法冻结 Tier B 快照：{exc}", code="freeze_failed") from exc
    return data.get("as_of"), data, ["Tier B 仅记录前瞻样本，严禁用于历史晋升"], None


def quant_ranks_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header(f"截面排名 Tier {d['tier']} / {d['factor']}", payload)
    lines += [
        f"- 幸存者状态：`{d['survivorship_status']}` · `promotable={d['promotable']}`",
        "",
        *table(
            ["标的", "类别", "板块", "Raw", "Z(中性)", "分位", "十分位"],
            [
                [
                    r["symbol"],
                    r["asset_class"],
                    r["sector"],
                    num(r["raw"], 4),
                    num(r["z_sector_neutral"], 3),
                    num(r["rank_pct"], 3),
                    str(r["decile"]) if r["decile"] is not None else "-",
                ]
                for r in d["rows"][:40]
            ],
        ),
    ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def quant_factors_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header(f"截面因子评估（{d['protocol']}）", payload)
    lines += table(
        ["因子", "层级", "结论", "日期数", "中位N", "IC", "IC-IR", "IC-t", "QSpread净年化", "Q-t"],
        [
            [
                it["factor_id"],
                it["tier"],
                it["verdict"],
                str(it["n_dates"]),
                num(it["median_n"], 1),
                num(it["ic_mean"], 4),
                num(it["ic_ir"], 2),
                num(it["ic_hac_t"], 2),
                num(it["qspread_net_ann"], 4),
                num(it["qspread_hac_t"], 2),
            ]
            for it in d["items"]
        ],
    )
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def quant_compute_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header("截面因子计算完成", payload)
    lines.append(
        f"- 评估条目：{d['eval_count']} · 得分行数：{d['score_rows']} · dry_run={d['dry_run']}"
    )
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def quant_freeze_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header("Tier B 前瞻账本冻结", payload)
    lines.append(
        f"- 日期：{d['as_of']} · 因子：{d['factor_id']} · 顶十分位 {len(d['top_decile'])} 只 · "
        f"底十分位 {len(d['bottom_decile'])} 只 · hash={d['row_hash'][:12]}..."
    )
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"
