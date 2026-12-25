"""`tb valuation facts` & `tb valuation calc`: strictly read-only stateless valuation CLI."""

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.cli.envelope import markdown_header, markdown_warnings, num, table, text
from app.cli.transport import ApiClient, CliRuntime, build_read_api_client, read_spec_text
from app.screens.valuation import (
    ValuationCalcRequest,
    ValuationCalcResponse,
    ValuationScreen,
    needs_db_hydration,
    parse_model_overrides,
    parse_symbol_list,
    read_valuation_facts,
    run_stateless_calc,
)

Snapshot = tuple[str | None, dict[str, Any], list[str]]
EARNINGS_LABELS = {"clear": "安全", "blackout": "黑窗", "unknown": "未知"}


def add_facts_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--symbols",
        default=None,
        help="逗号分隔的标的代码列表（如 STOCK_GROWTH,STOCK_CYCLE）；省略则读取库内自选股票",
    )
    sub.add_argument(
        "--symbols-file",
        type=Path,
        default=None,
        help="从外部文件读取观察池代码（每行一个或逗号分隔，支持 # 注释，适合 .local/ 观察池）",
    )
    sub.add_argument(
        "--model-override",
        default=None,
        help="临时指定单票商业模式视角（不落盘），如 STOCK_CYCLE=cycle,STOCK_SAAS=saas_capex",
    )
    sub.add_argument(
        "--as-of",
        default=None,
        help="截断日 YYYY-MM-DD（默认最新完整交易日）",
    )


def add_calc_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--spec",
        type=Path,
        required=True,
        help="估值情景计算 JSON 规格文件路径（纯无状态计算，绝不落盘）",
    )
    sub.add_argument(
        "--as-of",
        default=None,
        help="覆盖 spec 中的 as_of 截断日 YYYY-MM-DD（仅在按 symbol 补齐库内事实时生效）",
    )


def _read_symbols_file(path: Path) -> list[str]:
    if not path.is_file():
        raise ValueError(f"观察池文件不存在：{path}")
    else:
        pass
    lines: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.split("#", 1)[0].strip()
        if stripped:
            lines.append(stripped)
        else:
            pass
    parsed = parse_symbol_list(",".join(lines))
    return parsed or []


def _resolve_facts_inputs(args: argparse.Namespace) -> tuple[list[str] | None, dict[str, Any]]:
    symbols: list[str] | None = None
    combined: list[str] = []
    if args.symbols_file is not None:
        combined.extend(_read_symbols_file(args.symbols_file))
    else:
        pass
    if args.symbols is not None:
        combined.extend(parse_symbol_list(args.symbols) or [])
    else:
        pass
    if args.symbols is not None or args.symbols_file is not None:
        seen: set[str] = set()
        symbols = []
        for s in combined:
            if s not in seen:
                seen.add(s)
                symbols.append(s)
            else:
                pass
    else:
        pass
    overrides = parse_model_overrides(args.model_override)
    return symbols, overrides


_VALUATION_CLI_ROW_EXCLUDE = {
    "list_bucket",
    "primary_multiple_rule",
    "active_triggers",
    "recent_briefs",
    "ret_1m_pct",
    "ret_1d_pct",
    "ma200_pct",
    "dd_52w_pct",
    "val_lite",
}


def _valuation_screen_to_cli_data(screen: ValuationScreen) -> dict[str, Any]:
    data = screen.model_dump(exclude={"as_of", "warnings"})
    data["rows"] = [r.model_dump(exclude=_VALUATION_CLI_ROW_EXCLUDE) for r in screen.rows]
    return data


def facts(conn: sqlite3.Connection, args: argparse.Namespace, now: datetime) -> Snapshot:
    symbols, overrides = _resolve_facts_inputs(args)
    screen = read_valuation_facts(
        conn, now, symbols=symbols, model_overrides=overrides, as_of=args.as_of
    )
    data = _valuation_screen_to_cli_data(screen)
    return screen.as_of, data, list(screen.warnings)


def facts_api(
    runtime: CliRuntime,
    args: argparse.Namespace,
    *,
    api_client: ApiClient | None = None,
) -> Snapshot:
    symbols, _ = _resolve_facts_inputs(args)
    params: dict[str, Any] = {}
    if symbols is not None:
        params["symbols"] = ",".join(symbols)
    else:
        pass
    if args.model_override is not None:
        params["model_overrides"] = args.model_override
    else:
        pass
    if args.as_of is not None:
        params["as_of"] = args.as_of
    else:
        pass
    raw = build_read_api_client(runtime, api_client).get_json(
        "/api/screens/valuation",
        params=params or None,
    )
    screen = ValuationScreen.model_validate(raw)
    data = _valuation_screen_to_cli_data(screen)
    return screen.as_of, data, list(screen.warnings)


def load_calc_request(spec_path: Path | str, as_of_override: str | None) -> ValuationCalcRequest:
    raw_text = read_spec_text(spec_path, label="规格文件")
    try:
        raw = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"无法解析 JSON 规格文件 {spec_path}：{exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("JSON 规格顶层必须是对象")
    else:
        pass
    if as_of_override is not None:
        raw = {**raw, "as_of": as_of_override}
    else:
        pass
    try:
        return ValuationCalcRequest.model_validate(raw)
    except ValidationError as exc:
        raise ValueError(f"计算规格字段无效：{exc.errors()[0]['msg']}") from exc


def calc_needs_db(req: ValuationCalcRequest) -> bool:
    return needs_db_hydration(req)


def calc(
    req: ValuationCalcRequest,
    conn: sqlite3.Connection | None,
    now: datetime,
) -> Snapshot:
    res = run_stateless_calc(req, conn=conn, now=now)
    return res.as_of, res.model_dump(exclude={"as_of"}), []


def calc_api(
    req: ValuationCalcRequest,
    runtime: CliRuntime,
    *,
    api_client: ApiClient | None = None,
) -> Snapshot:
    raw = build_read_api_client(runtime, api_client).request_json(
        "POST",
        "/api/valuation/calc",
        json_body=req.model_dump(mode="json", exclude_none=True),
    )
    res = ValuationCalcResponse.model_validate(raw)
    return res.as_of, res.model_dump(exclude={"as_of"}), []


def _rev_cell(rev: dict[str, Any]) -> str:
    r30 = rev["rev_30d"]
    r90 = rev["rev_90d"]
    parts: list[str] = []
    if r30["direction"] is not None:
        parts.append(f"30d:{r30['direction']}({r30['change_pct']:+.1f}%)")
    else:
        parts.append("30d:—")
    if r90["direction"] is not None:
        parts.append(f"90d:{r90['direction']}({r90['change_pct']:+.1f}%)")
    else:
        parts.append("90d:—")
    return " / ".join(parts)


def _earn_cell(row: dict[str, Any]) -> str:
    label = EARNINGS_LABELS.get(row["earnings_status"], row["earnings_status"])
    if row["next_earnings"] is None:
        return label
    else:
        return f"{label}({row['next_earnings']}, {row['days_to_earnings']}天)"


def _primary_multiple(row: dict[str, Any]) -> str:
    mod = row["active_model"]
    if mod == "cycle":
        return f"PB {num(row['pb_now'], 2, 'x')} ({num(row['pb_5y']['percentile_5y'], 0, '%')})"
    elif mod == "saas_capex":
        return f"EV/S {num(row['ev_ntm_sales'] or row['ev_sales_ttm'], 2, 'x')}"
    elif mod == "new":
        return f"PS {num(row['ps_now'], 2, 'x')}"
    else:
        pe_val = row["forward_pe_fy1"] if row["forward_pe_fy1"] is not None else row["ttm_pe"]
        return f"PE {num(pe_val, 1, 'x')} ({num(row['pe_5y']['percentile_5y'], 0, '%')})"


def facts_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    mc = d["macro_context"]
    lines = markdown_header("无状态估值事实表", payload)
    lines += [
        f"- 规则版本：{d['version']}；10 年美债基准：{num(d['risk_free'], 2, '%')}；"
        f"标的数：{len(d['rows'])}",
        f"- 客观宏观背景：10Y 实际利率 {num(mc['real10y_level_pct'], 2, '%')}"
        f"（5Y 分位 {num(mc['real10y_percentile_5y'], 0, '%')}）；"
        f"风险状态 {mc['risk_conclusion_label']}（级别 {mc['risk_level']}）",
        "",
        "## 观察池横向对比",
        "",
    ]
    if d["rows"]:
        headers = [
            "代码",
            "模式",
            "现价",
            "核心倍数(5Y分位)",
            "毛利率",
            "FCF Yield",
            "Rule40",
            "EPS 修正",
            "财报",
            "风险标红",
        ]
        rows = [
            [
                r["symbol"],
                r["model_label"],
                num(r["price"]),
                _primary_multiple(r),
                num(r["gross_margin_ttm_pct"], 1, "%"),
                num(r["fcf_yield_pct"], 1, "%"),
                num(r["rule_of_40"], 1),
                _rev_cell(r["eps_revisions"]),
                _earn_cell(r),
                "**高峰低PE陷阱**" if r["peak_low_pe_trap"] else "—",
            ]
            for r in d["rows"]
        ]
        lines += table(headers, rows)
    else:
        lines += ["暂无可展示标的"]

    for r in d["rows"]:
        lines += ["", f"### {r['symbol']} · {text(r['name'])}（{r['model_label']}）", ""]
        if r["peak_low_pe_trap"] and r["peak_low_pe_trap_reason"]:
            lines.append(f"> **[红色警示]** {r['peak_low_pe_trap_reason']}")
            lines.append("")
        else:
            pass
        lines.append(f"- 模式依据：{r['model_reason']}")
        pb = r["price_bands"]
        if pb["primary_metric"] is not None:
            lines.append(
                f"- 5 年自身历史估值价格带（主口径 {pb['primary_label']}，"
                f"{pb['primary_independent_quarters']} 个独立财季）："
                f"P20 {num(pb['primary_p20_price'])} / "
                f"P50 {num(pb['primary_median_price'])} / "
                f"P80 {num(pb['primary_p80_price'])}；"
                f"位置：{text(pb['primary_position_label'])}"
                f"（分位 {num(pb['primary_percentile_5y'], 0, '%')}）"
            )
        else:
            lines.append("- 5 年自身历史估值价格带：有效历史样本或基础数据不足")
        for band in pb["bands"]:
            if band["suppressed"] and band["suppression_reason"]:
                lines.append(f"  - 价格带抑制（{band['label']}）：{band['suppression_reason']}")
            else:
                pass
        rdcf = r["reverse_dcf_range"]
        if rdcf["eligible"]:
            gap_txt = (
                f"{rdcf['expectation_gap_pp']:+.1f}pp"
                if rdcf["expectation_gap_pp"] is not None
                else "—"
            )
            lines.append(
                f"- 反向 DCF 隐含起步增速（次级参考，WACC 8%–12% × 永续 2%–4%）："
                f"区间 {num(rdcf['min_implied_growth_pct'], 1, '%')}–"
                f"{num(rdcf['max_implied_growth_pct'], 1, '%')}；"
                f"基准(10%/3%) {num(rdcf['base_implied_growth_pct'], 1, '%')}；"
                f"CAPM({num(r['discount_rate_pct'], 1, '%')}) "
                f"{num(r['reverse_dcf_growth_pct'], 1, '%')}；"
                f"扣 SBC {num(rdcf['sbc_adjusted_implied_growth_pct'], 1, '%')}；"
                f"近 3 年营收 CAGR {num(rdcf['revenue_cagr_3y_pct'], 1, '%')}（预期差 {gap_txt}）"
            )
        else:
            lines.append(f"- 反向 DCF（次级参考）：暂不适用（{text(rdcf['ineligible_reason'])}）")
        lines.append(
            f"- 稀释与常态化：SBC/市值 {num(r['sbc_to_mcap_pct'], 2, '%')}；"
            f"正常化 PE {num(r['normalized_pe'], 1, 'x')}"
        )
        q4 = r["quality_4q"]
        lines.append(
            f"- 近 4 季质检：毛利率趋势 {text(q4['gross_margin_trend'])}；"
            f"CFO/净利润 {num(q4['ttm_cfo_to_net_income'], 2, 'x')}"
        )
        for note in q4["notes"]:
            lines.append(f"  - 质检提示：{note}")
        for lim in r["limitations"]:
            lines.append(f"  - 数据说明：{lim}")

    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def calc_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header(f"无状态估值情景计算 · {text(d['symbol'])}", payload)
    implied_txt = num(d["implied_metric_value"], 2, d["implied_metric_unit"])
    lines += [
        f"- 方法：`{d['method']}`；现价：{num(d['price'])}；"
        f"{d['implied_metric_name']}：{implied_txt}",
        f"- 声明：{d['stateless_notice']}",
        "",
        "## 三情景目标价",
        "",
    ]
    lines += table(
        ["情景", "假设", "目标价", "相对现价空间"],
        [
            [
                s["label"],
                num(s["assumption"], 2, s["assumption_unit"]),
                num(s["target_price"]),
                f"{s['upside_pct']:+.1f}%",
            ]
            for s in d["scenarios"]
        ],
    )
    if d["sensitivity"]:
        lines += [
            "",
            f"## 敏感性矩阵（行：{d['sensitivity_row_axis']} × 列：{d['sensitivity_col_axis']}）",
            "",
        ]
        lines += table(
            [d["sensitivity_row_axis"], "悲观", "基准", "乐观"],
            [
                [
                    row["row_label"],
                    num(row["bear_price"]),
                    num(row["base_price"]),
                    num(row["bull_price"]),
                ]
                for row in d["sensitivity"]
            ],
        )
    else:
        pass
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"
