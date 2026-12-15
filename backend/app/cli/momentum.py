"""`tb momentum scan`: momentum v4 + institutional screener v5 payload & Markdown rendering.
No calculation lives here (docs/modules/cli.md, docs/modules/momentum.md)."""

import argparse
import sqlite3
from datetime import date, datetime
from typing import Any

from app.cli.envelope import markdown_header, markdown_warnings, num, table, text
from app.cli.errors import validation_error
from app.cli.transport import ApiClient, CliRuntime, build_read_api_client
from app.screens.momentum import MomentumScreen, build_params, read_momentum

Snapshot = tuple[str | None, dict[str, Any], list[str]]

SCOPE_LABELS = {
    "all": "全市场",
    "strong_xl": "仅强行业（标准 11 板块 Top K）",
    "strong_themes": "仅强主题（科技/AI 细分 Top K）",
    "strong_any": "强行业或强主题",
}

# Flag -> ScanParams field. Unset flags keep the domain default.
THRESHOLDS: dict[str, tuple[str, type, str]] = {
    "--top": ("top_n", int, "最多返回前 N 只，0 表示不截断（默认 20）"),
    "--streak-top": ("streak_top_n", int, "在榜/新进判断门槛 Top N（默认 20）"),
    "--streak-window": ("streak_window", int, "在榜计数回溯交易日窗口（默认 20）"),
    "--pick-top-pool": ("pick_top_pool", int, "精选买点候选前 N 池子大小（默认 20）"),
    "--pick-count": ("pick_count", int, "最多返回精选买点数量（默认 5）"),
    "--strong-xl-top-k": ("strong_xl_top_k", int, "标准 11 强板块 Top K（默认 3）"),
    "--strong-theme-top-k": ("strong_theme_top_k", int, "科技/AI 强主题 Top K（默认 3）"),
    "--w63": ("w_63", float, "63 日(3M)质量动量 Z 权重（默认 0.30）"),
    "--w126": ("w_126", float, "126 日(6M)质量动量 Z 权重（默认 0.40）"),
    "--w252": ("w_252", float, "252 日(12M)质量动量 Z 权重（默认 0.30）"),
    "--min-pullback": ("min_pullback_pct", float, "距 20 日高点最小回撤 %%（默认 2.0）"),
    "--max-pullback": ("max_pullback_pct", float, "距 20 日高点最大回撤 %%（默认 10.0）"),
    "--max-ema-gap": ("max_ema_gap_pct", float, "距 EMA10/EMA20 最大偏离 %%（默认 3.5）"),
    "--max-rvol": ("max_pullback_rvol", float, "5 日量比上限（默认 1.05）"),
    "--blackout-days": ("earnings_blackout_days", int, "财报回避自然日数（默认 14）"),
    "--min-rel-1m": ("min_rel_1m", float, "回调买点 1 月相对 SPY 最小超额，百分点（默认 0）"),
    "--min-adv": ("min_avg_dollar_volume", float, "20 日均成交额下限，美元（默认 2000 万）"),
    "--min-price": ("min_price", float, "最低收盘价，美元（默认 10）"),
    "--min-adr20": ("min_adr20_pct", float, "近 20 日日均振幅 ADR20%% 下限，0~50（默认 0）"),
    "--min-market-cap": (
        "min_market_cap",
        float,
        "点时市值下限，美元，例如 10000000000 表示 $10B（默认关闭）",
    ),
    "--max-ann-vol": (
        "max_ann_vol",
        float,
        "63 日年化实现波动率上限 %%，位于 (1, 500]（默认关闭）",
    ),
    "--max-single-day-gap": (
        "max_single_day_gap_pct",
        float,
        "近 126 交易日最大单日绝对跳空上限 %%（默认关闭）",
    ),
    "--max-atr": ("max_atr_pct", float, "14 日 Wilder ATR%% 上限，位于 (0, 50]（默认关闭）"),
    "--min-ttm-revenue": (
        "min_ttm_revenue",
        float,
        "点时 SEC TTM 营收下限，美元，仅认 filed<=as_of（默认关闭）",
    ),
    "--min-revenue-yoy": (
        "min_revenue_yoy_pct",
        float,
        "点时 SEC TTM 营收同比增速下限 %%，需连续 8 季且 filed<=as_of（默认关闭）",
    ),
    "--min-gross-margin": (
        "min_gross_margin_pct",
        float,
        "点时 SEC TTM 毛利率下限 %%，仅认 filed<=as_of（默认关闭）",
    ),
    "--max-ttm-pe": (
        "max_ttm_pe",
        float,
        "点时 TTM 市盈率上限（正盈利且 PE<=上限，亏损或缺失剔除，默认关闭）",
    ),
    "--exclude-sectors": (
        "exclude_sectors",
        str,
        "逗号分隔排除的标准 GICS 主板块代码，如 XLU,XLRE（默认关闭）",
    ),
    "--exclude-subindustries": (
        "exclude_subindustries",
        str,
        "逗号分隔排除的子行业/SIC 关键词（默认关闭，缺失元数据保守剔除并告警）",
    ),
    "--per-sector-cap": (
        "per_sector_cap",
        int,
        "最终 Top N 单 GICS 主板块席位上限（默认不限）",
    ),
    "--delta-lookback": (
        "delta_lookback_sessions",
        int,
        "周度增量变化对比回溯交易日数，1~60（默认 5）",
    ),
}
EARNINGS = {"clear": "安全", "unknown": "未知", "blackout": "黑窗"}
DROP_REASON_LABELS = {
    "excluded_by_v4_filter": "未过基础过滤",
    "excluded_by_sector_or_subindustry": "板块/子行业排除",
    "excluded_by_missing_data": "数据缺失剔除",
    "excluded_by_market_cap": "市值低于门槛",
    "excluded_by_vol_or_gap": "波动/跳空/ATR超限",
    "excluded_by_fundamental": "SEC基本面未达标",
    "excluded_by_sector_cap": "单板块席位上限",
    "rank_below_top": "排名跌出前N",
    "not_scored": "未入围评分池",
}


def _iso_day(value: str) -> str:
    try:
        if len(value) != 10:
            raise ValueError(value)
        else:
            date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"不是合法日期 {value!r}，应为 YYYY-MM-DD") from exc
    return value


def add_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--sector-scope",
        choices=("all", "strong_xl", "strong_themes", "strong_any"),
        default="all",
        help="板块范围：all（全市场，默认）、strong_xl（仅强行业）、strong_themes（仅强主题）、strong_any",
    )
    sub.add_argument(
        "--only-pullback",
        action="store_true",
        help="只保留满足 Stage-2 缩量回调买点且避开财报黑窗的标的",
    )
    sub.add_argument(
        "--require-positive-ocf",
        action="store_true",
        help="要求点时 SEC TTM 经营现金流为正（仅认 filed<=as_of，缺数保守剔除）",
    )
    sub.add_argument(
        "--require-positive-net-income",
        action="store_true",
        help="要求点时 SEC TTM 净利润为正（剔除亏损股，仅认 filed<=as_of，缺数保守剔除）",
    )
    sub.add_argument(
        "--with-valuation-brief",
        action="store_true",
        help="按需为最终候选内联精简客观财务与估值摘要（复用 domain/valuation.py）",
    )
    sub.add_argument("--sector", default=None, help="只看某个板块/主题代码，例如 XLK、SMH、MEM")
    sub.add_argument(
        "--as-of", type=_iso_day, default=None, help="截断日 YYYY-MM-DD（默认最新完整交易日）"
    )
    for flag, (field, kind, summary) in THRESHOLDS.items():
        sub.add_argument(
            flag, dest=field, type=kind, default=None, metavar=kind.__name__.upper(), help=summary
        )


def scan(conn: sqlite3.Connection, args: argparse.Namespace, now: datetime) -> Snapshot:
    """Raises ValueError for an unknown sector or invalid thresholds."""
    overrides = {field: getattr(args, field) for field, _, _ in THRESHOLDS.values()}
    overrides["require_positive_ocf"] = bool(args.require_positive_ocf)
    overrides["require_positive_net_income"] = bool(args.require_positive_net_income)
    overrides["with_valuation_brief"] = bool(args.with_valuation_brief)
    params = build_params(
        sector_scope=args.sector_scope,
        only_pullback=args.only_pullback,
        **overrides,
    )
    screen = read_momentum(conn, now, params, sector=args.sector, as_of=args.as_of)
    data = screen.model_dump(exclude={"as_of", "warnings"})
    return screen.as_of, data, list(screen.warnings)


def scan_api(
    runtime: CliRuntime,
    args: argparse.Namespace,
    *,
    api_client: ApiClient | None = None,
) -> Snapshot:
    """Fetch `momentum scan` via `GET /api/screens/momentum` (fail-closed on DB-only `--as-of`)."""
    if args.as_of is not None:
        raise validation_error(
            "参数无效：HTTP API 模式 `momentum scan` 暂不支持 `--as-of` 历史截断，"
            "请改用 `--db` 以避免静默跳过点时截断",
            code="api_param_unsupported",
            details={"command": "momentum scan", "flag": "--as-of"},
        )
    else:
        pass
    overrides = {field: getattr(args, field) for field, _, _ in THRESHOLDS.values()}
    overrides["require_positive_ocf"] = bool(args.require_positive_ocf)
    overrides["require_positive_net_income"] = bool(args.require_positive_net_income)
    overrides["with_valuation_brief"] = bool(args.with_valuation_brief)
    build_params(
        sector_scope=args.sector_scope,
        only_pullback=args.only_pullback,
        **overrides,
    )
    query: dict[str, Any] = {
        "sector_scope": args.sector_scope,
        "only_pullback": "true" if args.only_pullback else "false",
        "require_positive_ocf": "true" if args.require_positive_ocf else "false",
        "require_positive_net_income": "true" if args.require_positive_net_income else "false",
        "with_valuation_brief": "true" if args.with_valuation_brief else "false",
    }
    if args.sector is not None:
        query["sector"] = args.sector
    else:
        pass
    for field, _, _ in THRESHOLDS.values():
        val = getattr(args, field)
        if val is not None:
            query[field] = val
        else:
            pass
    raw = build_read_api_client(runtime, api_client).get_json("/api/screens/momentum", params=query)
    screen = MomentumScreen.model_validate(raw)
    data = screen.model_dump(exclude={"as_of", "warnings"})
    return screen.as_of, data, list(screen.warnings)


def _earnings(c: dict[str, Any]) -> str:
    status = EARNINGS[c["earnings_status"]]
    if c["next_earnings"] is None:
        return status
    else:
        return f"{status}（{c['next_earnings']}，{c['days_to_earnings']} 天）"


def _millions(value: float | None) -> float | None:
    return None if value is None else value / 1e6


def _primary_sector(c: dict[str, Any], strong_xl: set[str]) -> str:
    code = c["primary_sector"]
    if not code:
        return "—"
    else:
        label = c.get("primary_sector_label") or code
        sec_rank = c.get("sector_rank")
        sec_total = c.get("sector_total")
        rank_txt = f" #{sec_rank}/{sec_total}" if sec_rank and sec_total else ""
        text_label = f"{label}({code}){rank_txt}"
        return f"**{text_label}**" if code in strong_xl else text_label


def _rank_delta(value: int | None) -> str:
    if value is None:
        return "—"
    elif value > 0:
        return f"+{value}"
    elif value < 0:
        return str(value)
    else:
        return "0"


def _streak_text(c: dict[str, Any], win: int) -> str:
    if c["is_new_entry"]:
        return f"新进 ({c['days_in_top_20d']}/{win})"
    elif c["streak_days"] > 0:
        return f"连{c['streak_days']}天 ({c['days_in_top_20d']}/{win})"
    else:
        return f"— ({c['days_in_top_20d']}/{win})"


def _pullback_text(c: dict[str, Any]) -> str:
    if c["is_featured"]:
        return f"**精选#{c['featured_rank']}**"
    elif c["pullback_ready"]:
        return "买点"
    else:
        return "—"


def _strong_table(rows: list[dict[str, Any]]) -> list[str]:
    if not rows:
        return ["无"]
    else:
        return table(
            ["代码", "名称", "象限", "趋势", "1月相对强弱"],
            [
                [s["symbol"], s["label"], text(s["quadrant"]), s["trend"]]
                + [num(s["rel_1m"], suffix="pp")]
                for s in rows
            ],
        )


def _signed_z(value: float | None) -> str:
    if value is None:
        return "—"
    else:
        return f"{value:+.2f}"


def _billions(value: float | None) -> str:
    if value is None:
        return "—"
    elif abs(value) >= 1e9:
        return f"${value / 1e9:.1f}B"
    else:
        return f"${value / 1e6:.0f}M"


def _weekly_delta_lines(delta: dict[str, Any] | None) -> list[str]:
    if not delta:
        return []
    else:
        pass
    prior = delta.get("prior_as_of")
    lookback = delta.get("lookback_sessions", 5)
    top_n = delta.get("effective_top_n", 20)
    if delta.get("insufficient_history") or not prior:
        return [
            "",
            f"## 周度增量变化（回溯 {lookback} 交易日）",
            "",
            "历史交易日不足，暂无周度对比结果",
        ]
    else:
        pass
    new_e = delta.get("new_weekly_entrants") or []
    sustained = delta.get("sustained_leaders") or []
    pb_ready = delta.get("pullback_ready") or []
    dropped = delta.get("dropped_from_top") or []
    lines = [
        "",
        f"## 周度增量变化（对比 {prior}，回溯 {lookback} 交易日 · Top {top_n}）",
        "",
        f"- 本周新进（{len(new_e)}）："
        + ("、".join(f"{e['symbol']}(#{e['current_rank']})" for e in new_e) if new_e else "无"),
        f"- 持续领涨（{len(sustained)}）："
        + (
            "、".join(
                f"{e['symbol']}(#{e['current_rank']}，{_rank_delta(e['rank_change'])})"
                for e in sustained
            )
            if sustained
            else "无"
        ),
        f"- 回调就绪（{len(pb_ready)}）："
        + (
            "、".join(f"{e['symbol']}(#{e['current_rank']})" for e in pb_ready)
            if pb_ready
            else "无"
        ),
    ]
    if dropped:
        lines.append(
            f"- 跌出 Top {top_n}（{len(dropped)}）："
            + "、".join(
                f"{item['symbol']}(原#{item['prior_rank']}，"
                f"{DROP_REASON_LABELS.get(item['drop_reason'], item['drop_reason'])})"
                for item in dropped
            )
        )
    else:
        lines.append(f"- 跌出 Top {top_n}（0）：无")
    return lines


def _valuation_brief_lines(candidates: list[dict[str, Any]]) -> list[str]:
    with_brief = [c for c in candidates if c.get("valuation_brief") is not None]
    if not with_brief:
        return []
    else:
        pass
    headers = [
        "代码",
        "商业模式",
        "点时市值",
        "TTM营收",
        "营收YoY",
        "毛利率",
        "TTM OCF",
        "PE(TTM)",
        "PB",
        "EV/Sales",
        "来源",
    ]
    rows = []
    for c in with_brief:
        b = c["valuation_brief"]
        rows.append(
            [
                c["symbol"],
                str(b["business_model"]),
                _billions(b.get("market_cap")),
                _billions(b.get("revenue_ttm")),
                num(b.get("revenue_yoy_pct"), 1, suffix="%"),
                num(b.get("gross_margin_ttm_pct"), 1, suffix="%"),
                _billions(b.get("ocf_ttm")),
                num(b.get("ttm_pe"), 1, suffix="x"),
                num(b.get("pb_now"), 1, suffix="x"),
                num(b.get("ev_sales_ttm"), 1, suffix="x"),
                text(b.get("facts_source")),
            ]
        )
    return ["", "## 客观估值摘要（按需内联）", "", *table(headers, rows)]


def momentum_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    cov, ec, p = d["coverage"], d["earnings_coverage"], d["params"]
    strong_xl = {s["symbol"] for s in d["strong_xl"]}
    window = f"{ec['start']} 至 {ec['end']}" if ec else "未验证"
    scope = SCOPE_LABELS.get(d["sector_scope"], d["sector_scope"])
    pb_mode = "仅回调买点" if d["only_pullback"] else "质量动量全榜"
    top_label = "不限" if p["top_n"] == 0 else f"Top {p['top_n']}"
    win = d["streak_window_days"] or p["streak_window"]
    screener_ver = d.get("screener_version", "v5")
    lines = markdown_header("动量榜", payload)
    lines += [
        f"- 规则版本：{d['version']}（筛选器 {screener_ver}）；模式：{pb_mode}；行业范围：{scope}；"
        f"行业筛选：{text(d['sector'])}；截断：{top_label}；"
        f"均额下限：${p['min_avg_dollar_volume'] / 1e6:.0f}M；"
        f"最小 ADR20%：{p['min_adr20_pct']:.1f}%",
        f"- 权重：63日 {p['w_63']:.2f} / 126日 {p['w_126']:.2f} / 252日 {p['w_252']:.2f}"
        f"（对数斜率 × R² ÷ √下行波动，满 253 日准入）；财报日历覆盖：{window}",
        f"- 底池 {cov['universe_count']}，已评估 {cov['evaluated_count']}，"
        f"历史不足或滞后 {cov['insufficient_history_count']}，"
        f"标准行业已归类 {cov['tagged_count']} / 未归类 {cov['untagged_count']}，"
        f"多头 {cov['uptrend_count']} / 破位 {cov['broken_count']}，"
        f"回调买点 {cov['pullback_ready_count']}，强行业标的 {cov['strong_xl_count']}，"
        f"新进 Top{p['streak_top_n']} {cov['new_entry_count']}，"
        f"前{p['pick_top_pool']}精选买点 {cov['featured_pick_count']}",
    ]
    v5_exclusions = (
        cov.get("excluded_by_market_cap", 0)
        + cov.get("excluded_by_vol_or_gap", 0)
        + cov.get("excluded_by_fundamental", 0)
        + cov.get("excluded_by_missing_data", 0)
        + cov.get("excluded_by_sector_or_subindustry", 0)
        + cov.get("excluded_by_sector_cap", 0)
    )
    if v5_exclusions > 0:
        lines.append(
            f"- 机构卫生剔除：缺数 {cov.get('excluded_by_missing_data', 0)}，"
            f"市值 {cov.get('excluded_by_market_cap', 0)}，"
            f"波动/跳空/ATR {cov.get('excluded_by_vol_or_gap', 0)}，"
            f"基本面 {cov.get('excluded_by_fundamental', 0)}，"
            f"板块/子行业 {cov.get('excluded_by_sector_or_subindustry', 0)}，"
            f"单板块上限 {cov.get('excluded_by_sector_cap', 0)}"
        )
    else:
        pass
    lines += [
        "",
        f"## 标准 11 强板块（Top {p['strong_xl_top_k']}）",
        "",
    ]
    lines += _strong_table(d["strong_xl"])
    lines += ["", f"## 前 {p['pick_top_pool']} 精选买点（最多 {p['pick_count']} 只）", ""]
    if d["featured_picks"]:
        lines += table(
            [
                "精选",
                "总榜",
                "代码",
                "标准行业",
                "质量分",
                "趋势R²",
                "距20日高点",
                "均线偏离",
                "5日量比",
                "依据",
            ],
            [
                [
                    f"#{c['featured_rank']}",
                    f"#{c['rank']}",
                    c["symbol"],
                    _primary_sector(c, strong_xl),
                    num(c["score"], 3),
                    num(c["r2_126d"], 2),
                    num(c["pullback_pct"], suffix="%"),
                    num(c["ema_gap_pct"], suffix="%"),
                    num(c["rvol_5d"]),
                    text(c["featured_reason"]),
                ]
                for c in d["featured_picks"]
            ],
        )
    else:
        lines += [f"当前前 {p['pick_top_pool']} 名暂无满足缩量回调买点的标的"]
    if d["sector_scope"] in {"strong_themes", "strong_any"}:
        lines += ["", f"## 科技/AI 强主题（Top {p['strong_theme_top_k']}）", ""]
        lines += _strong_table(d["strong_themes"])
    else:
        pass
    lines += ["", f"## 动量榜（{len(d['candidates'])}，强行业加粗）", ""]
    headers = ["#", "1日/5日变动", f"在榜(Top{p['streak_top_n']})", "代码", "标准行业", "趋势"]
    headers += [
        "收盘",
        "质量分",
        "趋势R²",
        "63d Z",
        "126d Z",
        "252d Z",
        "ADR20%",
        "ATR14%",
        "距20日高点",
        "5日量比",
        "买点",
        "财报",
    ]
    rows = [
        [
            str(c["rank"]),
            f"{_rank_delta(c['rank_change_1d'])} / {_rank_delta(c['rank_change_5d'])}",
            _streak_text(c, win),
            c["symbol"],
            _primary_sector(c, strong_xl),
            c["trend_state"],
            num(c["close"]),
            num(c["score"], 3),
            num(c["r2_126d"], 2),
            _signed_z(c["z_63d"]),
            _signed_z(c["z_126d"]),
            _signed_z(c["z_252d"]),
            num(c.get("adr20_pct"), 1, suffix="%"),
            num(c.get("atr14_pct"), 1, suffix="%"),
            num(c["pullback_pct"], suffix="%"),
            num(c["rvol_5d"]),
            _pullback_text(c),
            _earnings(c),
        ]
        for c in d["candidates"]
    ]
    lines += table(headers, rows) if rows else ["无符合条件的标的"]
    lines += _weekly_delta_lines(d.get("weekly_delta"))
    lines += _valuation_brief_lines(d.get("candidates") or [])
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"
