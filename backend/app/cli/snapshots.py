"""`tb snapshot market` and `tb snapshot sectors`: the page payloads, objective fields only, with
missing-data warnings and a Markdown rendering. No calculation lives here (docs/modules/cli.md)."""

import sqlite3
from datetime import datetime
from typing import Any

from app.cli.envelope import (
    is_stale,
    joined,
    markdown_header,
    markdown_warnings,
    num,
    table,
    text,
)
from app.cli.errors import not_found_error
from app.cli.transport import ApiClient, CliRuntime, build_read_api_client
from app.screens.breadth import BreadthScreen, breadth_screen, validate_as_of
from app.screens.holdings import HoldingsNotFoundError, HoldingsScreen, read_holdings_screen
from app.screens.market import MarketScreen, market_screen
from app.screens.risk_signals import RiskSignalsScreen, risk_signals_screen
from app.screens.rotation_pullbacks import (
    RotationPullbacksScreen,
    parse_groups,
    read_rotation_pullbacks_screen,
    validate_limit,
)
from app.screens.sectors import SectorsScreen, read_screen
from app.screens.volatility import (
    SpxWeeklyPriorsResponse,
    VolatilityScreen,
    spx_weekly_priors_screen,
    volatility_screen,
)

Snapshot = tuple[str | None, dict[str, Any], list[str]]

# Allowlist: the legacy cash floor, its sentence and the tier version stay out of the contract.
ENVIRONMENT_FIELDS = ("conclusion", "level", "stance", "sentiment", "appetite", "concentration")
STATE_NAMES = {"normal": "正常", "alert": "警戒", "high": "高", "unknown": "数据不足"}
FUNDING_STATE_NAMES = {
    "ample": "充裕 (ample)",
    "tightening": "边际收紧 (tightening)",
    "stressed": "承压 (stressed)",
    "unknown": "数据不足 (unknown)",
}
YES_NO = {True: "是", False: "否"}


def _market_from_screen(screen: MarketScreen) -> Snapshot:
    env = screen.today.environment
    data = {
        "risk_version": screen.risk_version,
        "environment": {field: getattr(env, field) for field in ENVIRONMENT_FIELDS},
        "summary": screen.summary.model_dump(),
        "trend_benchmarks": [b.model_dump() for b in screen.trend_benchmarks],
        "plumbing": screen.plumbing.model_dump(),
        "event_prompts": [],
        "groups": [
            {
                "key": g.key,
                "title": g.title,
                "cards": [c.model_dump(exclude={"sparkline"}) for c in g.cards],
            }
            for g in screen.groups
        ],
        "sectors": [s.model_dump() for s in screen.sectors],
        "positioning": screen.positioning.model_dump(),
    }
    return screen.as_of, data, _market_warnings(screen)


def market(conn: sqlite3.Connection) -> Snapshot:
    return _market_from_screen(market_screen(conn))


def market_api(
    runtime: CliRuntime,
    *,
    api_client: ApiClient | None = None,
) -> Snapshot:
    raw = build_read_api_client(runtime, api_client).get_json("/api/screens/market")
    return _market_from_screen(MarketScreen.model_validate(raw))


def _market_warnings(screen: MarketScreen) -> list[str]:
    warnings = []
    if screen.as_of is None:
        warnings.append("数据库没有 SPX 日线：as_of 为空，风险结论与历史前瞻无法计算")
    else:
        pass
    conclusion = screen.summary.conclusion
    if conclusion.key == "unknown":
        warnings.append(f"风险结论数据不足：{conclusion.note}")
    else:
        pass
    cards = [c for g in screen.groups for c in g.cards]
    missing = [c.label for c in cards if c.value is None]
    missing += [
        f"XL 板块条 {s.symbol}"
        for s in screen.sectors
        if s.change_1w is None or s.change_1m is None
    ]
    missing += [f"期货持仓 {r.label}" for r in screen.positioning.rows if r.net is None]
    stale = [
        f"{c.label}（截至 {c.as_of}）"
        for c in cards
        if c.value is not None and is_stale(c.as_of, screen.as_of, c.cadence)
    ]
    return warnings + joined("缺少读数", missing) + joined("读数滞后", stale)


_SECTORS_CLI_ROW_EXCLUDE = {
    "large_net_5d_days",
    "large_net_pct_dv",
    "prev_1w_rel_1m",
    "prev_1w_rel_3m",
    "flow_coverage_pct",
    "flow_regime",
    "asset_class",
    "coverage_status",
    "data_incomplete",
    "bar_coverage_pct",
    "is_high_beta_theme",
    "short_label",
}


def _cli_trail_dump(trail: Any) -> dict[str, Any]:
    dumped = trail.model_dump()
    pts = dumped.get("points")
    if dumped.get("period") == "week" and isinstance(pts, list) and len(pts) > 8:
        dumped["points"] = pts[-8:]
    else:
        pass
    return dumped


def _sectors_from_screen(screen: SectorsScreen) -> Snapshot:
    data = {
        "rrg_version": screen.rrg_version,
        "stretch_version": screen.stretch_version,
        "stretch_min_obs": screen.stretch_min_obs,
        "evidence_status": screen.evidence_status,
        "tier_version": screen.tier_version,
        "basket_version": screen.basket_version,
        "resilience_version": screen.resilience_version,
        "tier_benchmark_status": screen.tier_benchmark_status,
        "tier_benchmark_warning": screen.tier_benchmark_warning,
        "pullback_window": screen.pullback_window.model_dump(),
        "weekly_rrg_as_of": screen.weekly_rrg_as_of,
        "daily_rrg_as_of": screen.daily_rrg_as_of,
        "flows_connected": screen.flows_connected,
        "summary": [c.model_dump(exclude={"sparkline"}) for c in screen.summary],
        "groups": [
            {
                "key": g.key,
                "title": g.title,
                "computed": g.computed,
                "rows": [r.model_dump(exclude=_SECTORS_CLI_ROW_EXCLUDE) for r in g.rows],
            }
            for g in screen.groups
        ],
        "trails": [_cli_trail_dump(t) for t in screen.trails],
    }
    return screen.as_of, data, _sectors_warnings(screen)


def sectors(conn: sqlite3.Connection, now: datetime) -> Snapshot:
    return _sectors_from_screen(read_screen(conn, now))


def sectors_api(
    runtime: CliRuntime,
    *,
    api_client: ApiClient | None = None,
) -> Snapshot:
    raw = build_read_api_client(runtime, api_client).get_json("/api/screens/sectors")
    return _sectors_from_screen(SectorsScreen.model_validate(raw))


def _sectors_warnings(screen: SectorsScreen) -> list[str]:
    warnings = []
    if screen.as_of is None:
        warnings.append("数据库没有 SPY 日线：as_of 为空，相对强弱、RRG 与摘要无法计算")
    else:
        pass
    if screen.tier_benchmark_warning:
        warnings.append(screen.tier_benchmark_warning)
    else:
        pass
    if not screen.flows_connected:
        warnings.append("长桥资金流未连接：近 5 个交易日没有大单快照，大单净额为空，不代表净额为 0")
    else:
        pass
    rows = [r for g in screen.groups for r in g.rows]
    gaps: dict[str, list[str]] = {}
    for row in rows:
        for reason in (row.gap or "").split("、"):
            if reason:
                gaps.setdefault(reason, []).append(row.symbol)
            else:
                pass
    for reason, symbols in gaps.items():
        warnings += joined(reason, symbols)
    stale = [f"{r.symbol}（截至 {r.as_of}）" for r in rows if is_stale(r.as_of, screen.as_of)]
    return warnings + joined("日线滞后", stale)


def _volatility_from_screen(screen: VolatilityScreen) -> Snapshot:
    fcl = screen.funding_credit_leverage
    data = {
        "volatility_version": screen.volatility_version,
        "iv_curve": {
            "regime": screen.iv_curve.regime,
            "regime_note": screen.iv_curve.regime_note,
            "points": [p.model_dump() for p in screen.iv_curve.points],
            "ratios": [r.model_dump() for r in screen.iv_curve.ratios],
        },
        "gex": {
            "available": screen.gex.available,
            "value": screen.gex.value,
            "as_of": screen.gex.as_of,
            "note": screen.gex.note,
        },
        "credit_liquidity": [c.model_dump() for c in screen.credit_liquidity],
        "funding_credit_leverage": {
            "as_of": fcl.as_of,
            "methodology_version": fcl.methodology_version,
            "evidence_status": fcl.evidence_status,
            "predictive_validity": fcl.predictive_validity,
            "summary": fcl.summary.model_dump(),
            "reserves_4w_change_tn": fcl.reserves_4w_change_tn,
            "reserves_13w_change_tn": fcl.reserves_13w_change_tn,
            "srf_takeup_days_252": fcl.srf_takeup_days_252,
            "series": [s.model_dump(exclude={"history"}) for s in fcl.series],
            "balance_sheet_obs_date": fcl.balance_sheet_obs_date,
            "balance_sheet_note": fcl.balance_sheet_note,
            "balance_sheet_components": [
                c.model_dump(exclude={"history"}) for c in fcl.balance_sheet_components
            ],
            "leverage_legend": fcl.leverage_legend.model_dump(),
            "caveats": list(fcl.caveats),
        },
        "etf_flow_proxy": screen.etf_flow_proxy.model_dump(),
        "vvix": screen.vvix.model_dump() if screen.vvix is not None else None,
        "vix1d": screen.vix1d.model_dump() if screen.vix1d is not None else None,
        "vix1d_vix_ratio": (
            screen.vix1d_vix_ratio.model_dump() if screen.vix1d_vix_ratio is not None else None
        ),
        "weekly_implied_move_pct": (
            screen.weekly_implied_move_pct.model_dump()
            if screen.weekly_implied_move_pct is not None
            else None
        ),
        "expected_ranges": (
            screen.expected_ranges.model_dump() if screen.expected_ranges is not None else None
        ),
    }
    return screen.as_of, data, _volatility_warnings(screen)


def volatility(conn: sqlite3.Connection) -> Snapshot:
    return _volatility_from_screen(volatility_screen(conn))


def volatility_api(
    runtime: CliRuntime,
    *,
    api_client: ApiClient | None = None,
) -> Snapshot:
    raw = build_read_api_client(runtime, api_client).get_json("/api/screens/volatility")
    return _volatility_from_screen(VolatilityScreen.model_validate(raw))


def _volatility_warnings(screen: VolatilityScreen) -> list[str]:
    warnings: list[str] = []
    if screen.as_of is None:
        warnings.append("数据库没有 CBOE IV 或 SPY 日线：as_of 为空")
    else:
        pass
    missing_iv = [p.key for p in screen.iv_curve.points if p.value is None]
    stale_iv = [
        f"{p.key}（截至 {p.as_of}）"
        for p in screen.iv_curve.points
        if p.value is not None and is_stale(p.as_of, screen.as_of)
    ]
    missing_credit = [c.label for c in screen.credit_liquidity if c.value is None]
    stale_credit = [
        f"{c.label}（截至 {c.as_of}）"
        for c in screen.credit_liquidity
        if c.value is not None and is_stale(c.as_of, screen.as_of, c.cadence)
    ]
    if not screen.etf_flow_proxy.connected:
        warnings.append(
            "核心指数 ETF 盘中大单流向代理未连接：近 5 个交易日无长桥快照，大单净额为空不代表 0"
        )
    else:
        pass
    missing_flows = [r.symbol for r in screen.etf_flow_proxy.rows if r.large_net is None]
    stale_flows = [
        f"{r.symbol}（截至 {r.as_of}）"
        for r in screen.etf_flow_proxy.rows
        if r.large_net is not None and is_stale(r.as_of, screen.as_of)
    ]
    return (
        warnings
        + joined("缺少 CBOE IV 序列", missing_iv)
        + joined("CBOE IV 滞后", stale_iv)
        + joined("缺少信用/流动性读数", missing_credit)
        + joined("信用/流动性滞后", stale_credit)
        + joined("缺少 ETF 大单代理快照", missing_flows)
        + joined("ETF 大单代理滞后", stale_flows)
    )


def _breadth_from_screen(screen: BreadthScreen) -> Snapshot:
    data = {
        "breadth_version": screen.breadth_version,
        "survivor_bias_warning": screen.survivor_bias_warning,
        "internal": screen.internal.model_dump(),
        "indices": [item.model_dump() for item in screen.indices],
        "divergence_ratios": [
            r.model_dump(exclude={"sparkline"}) for r in screen.divergence_ratios
        ],
        "offense_defense": [r.model_dump(exclude={"sparkline"}) for r in screen.offense_defense],
    }
    return screen.as_of, data, _breadth_warnings(screen)


def breadth(conn: sqlite3.Connection, *, as_of: str | None = None) -> Snapshot:
    return _breadth_from_screen(breadth_screen(conn, as_of=as_of))


def breadth_api(
    runtime: CliRuntime,
    *,
    as_of: str | None = None,
    api_client: ApiClient | None = None,
) -> Snapshot:
    validated = validate_as_of(as_of)
    params = {"as_of": validated} if validated is not None else None
    raw = build_read_api_client(runtime, api_client).get_json("/api/screens/breadth", params=params)
    return _breadth_from_screen(BreadthScreen.model_validate(raw))


def _breadth_warnings(screen: BreadthScreen) -> list[str]:
    warnings: list[str] = [screen.survivor_bias_warning]
    if screen.as_of is None:
        warnings.append("数据库没有 SPY 日线：as_of 为空，SP500 内部广度无法计算")
    else:
        pass
    cov = screen.internal.coverage
    if not cov.gate_passed and cov.gate_reason:
        warnings.append(cov.gate_reason)
    elif screen.internal.above_ma200_pct is None or screen.internal.net_new_high_52w is None:
        warnings.append("部分成分股历史长度不足 200/252 个交易日，对应长周期内部广度指标已保持为空")
    else:
        pass
    if (
        cov.gate_passed
        and screen.internal.as_of is not None
        and screen.as_of is not None
        and screen.internal.as_of != screen.as_of
    ):
        warnings.append(
            f"SP500 内部广度回溯至最近达标日 {screen.internal.as_of}（最新 SPY 为 {screen.as_of}）"
        )
    else:
        pass

    missing_indices = [item.symbol for item in screen.indices if item.close is None]
    stale_indices = [
        f"{item.symbol}（截至 {item.as_of}）"
        for item in screen.indices
        if item.close is not None and is_stale(item.as_of, screen.as_of)
    ]
    ratios = [*screen.divergence_ratios, *screen.offense_defense]
    missing_ratios = [r.key for r in ratios if r.value is None]
    stale_ratios = [
        f"{r.key}（截至 {r.as_of}）"
        for r in ratios
        if r.value is not None and is_stale(r.as_of, screen.as_of)
    ]
    return (
        warnings
        + joined("缺少核心指数日线", missing_indices)
        + joined("核心指数滞后", stale_indices)
        + joined("缺少结构比值读数", missing_ratios)
        + joined("结构比值滞后", stale_ratios)
    )


def _holdings_from_screen(screen: HoldingsScreen) -> Snapshot:
    data = screen.model_dump(exclude={"as_of", "warnings"})
    return screen.as_of, data, list(screen.warnings)


def holdings(conn: sqlite3.Connection, *, etf_filter: str | None = None) -> Snapshot:
    try:
        screen = read_holdings_screen(conn, etf_filter=etf_filter)
    except HoldingsNotFoundError as exc:
        raise not_found_error(
            exc.message,
            code="etf_holdings_not_found",
            details={"missing_etfs": exc.missing, "available_etfs": exc.available},
        ) from exc
    return _holdings_from_screen(screen)


def holdings_api(
    runtime: CliRuntime,
    *,
    etf_filter: str | None = None,
    api_client: ApiClient | None = None,
) -> Snapshot:
    if etf_filter is not None and not etf_filter.strip():
        raise ValueError("--etf 参数不能为空")
    else:
        pass
    params = {"etf": etf_filter} if etf_filter is not None else None
    raw = build_read_api_client(runtime, api_client).get_json(
        "/api/screens/holdings", params=params
    )
    return _holdings_from_screen(HoldingsScreen.model_validate(raw))


def _state(value: str | None) -> str:
    return "—" if value is None else STATE_NAMES.get(value, value)


def _change(card: dict[str, Any], key: str) -> str:
    if card["change_mode"] == "pct":
        suffix = "%"
    elif card["unit"] in ("%", "pp"):
        suffix = "pp"
    else:
        suffix = ""
    return num(card[key], suffix=suffix)


def _episode_status_label(ep: dict[str, Any] | None) -> str:
    if not isinstance(ep, dict):
        return "样本不足"
    else:
        pass
    status_enum = ep.get("status_enum")
    if isinstance(status_enum, dict) and isinstance(status_enum.get("label"), str):
        return status_enum["label"]
    else:
        return {
            "insufficient_episodes": "样本不足",
            "not_significant": "未达显著",
            "notable": "历史偏离显著",
        }.get(str(ep.get("status") or ""), "样本不足")


def _signed_pp(value: float | None) -> str:
    if value is None:
        return "—"
    else:
        return f"{value:+.1f}pp"


def market_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    env, s = d["environment"], d["summary"]
    c = s["conclusion"]
    dur = f"第 {c['duration_days']} 日 · " if c.get("duration_days") is not None else ""
    since = f"{dur}自 {c['since']}" if c["since"] else ""
    meta = f"（{_state(env['level'])}{'，' + since if since else ''}）"
    channel_line = " · ".join(f"{ch['title']} {_state(ch['state'])}" for ch in s["channels"])
    lines = markdown_header("市场快照", payload)
    lines += [
        f"- 风险规则版本：{d['risk_version']}",
        "",
        "## 今日",
        "",
        f"- 市场状态：{env['conclusion']}{meta} —— {c['note']}",
        f"- 三渠道：{channel_line}",
        f"- 上一交易日（{text(s['previous_date'])}）：{text(s['previous_conclusion'])}",
        "",
        "## 渠道",
        "",
        *table(
            ["渠道", "状态", "读数"],
            [[ch["title"], _state(ch["state"]), "、".join(ch["readings"])] for ch in s["channels"]],
        ),
    ]
    benchmarks = d.get("trend_benchmarks") or []
    if benchmarks:
        lines += [
            "",
            "## 主趋势基线（SPY / QQQ 相对 200 日均线）",
            "",
            *table(
                ["标的", "收盘", "相对 200DMA", "位置", "截至"],
                [
                    [
                        f"{b['symbol']} {b['label']}",
                        num(b.get("close")),
                        num(b.get("vs_ma200"), suffix="%"),
                        (
                            "—"
                            if b.get("above_ma200") is None
                            else ("站上 200DMA" if b["above_ma200"] else "跌破 200DMA")
                        ),
                        text(b.get("as_of")),
                    ]
                    for b in benchmarks
                ],
            ),
        ]
    else:
        pass
    lines += [
        "",
        "## 与上一交易日相比",
        "",
        *(
            [f"- {x['label']}：{_state(x['before'])} → {_state(x['after'])}" for x in s["changes"]]
            or ["无变化"]
        ),
        "",
        "## 同类状态独立轮次历史参照（SPX，相对无条件基准）",
        "",
        *table(
            ["窗口", "独立样本", "相对基准超额", "中位收益 / 基准", "回撤超额", "同向占比", "判定"],
            [
                [
                    f"{n} 日",
                    (
                        f"{ep['episodes']} 轮"
                        if isinstance(ep, dict) and ep.get("episodes") is not None
                        else "—"
                    ),
                    _signed_pp(ep.get("excess_median_return_pp") if isinstance(ep, dict) else None),
                    (
                        f"{num(ep.get('median_return_pct'), digits=1, suffix='%')} / "
                        f"{num(ep.get('unconditional_median_return_pct'), digits=1, suffix='%')}"
                        if isinstance(ep, dict)
                        else "—"
                    ),
                    _signed_pp(
                        ep.get("excess_median_drawdown_pp") if isinstance(ep, dict) else None
                    ),
                    (
                        num(ep.get("same_sign_rate_pct"), digits=0, suffix="%")
                        if isinstance(ep, dict)
                        else "—"
                    ),
                    _episode_status_label(ep),
                ]
                for n in (21, 63)
                for ep in (s.get(f"episode_stats_{n}"),)
            ],
        ),
    ]
    plumb = d.get("plumbing")
    if isinstance(plumb, dict):
        f_state = FUNDING_STATE_NAMES.get(
            str(plumb.get("funding_state")), str(plumb.get("funding_state"))
        )
        lines += [
            "",
            "## 宏观资金管道水位（纯描述性，非卖出/逃顶信号）",
            "",
            f"- 资金面水位：{f_state} · 证据级别：`{plumb.get('evidence_status')}`"
            f" · 预测有效性：`{plumb.get('predictive_validity')}`",
            *table(
                [
                    "SOFR−IORB",
                    "5日中位",
                    "期末/税日窗口",
                    "SRF动用($B)",
                    "ON RRP($B)",
                    "准备金($T)",
                    "BAA10Y",
                    "ANFCI",
                    "NFCI杠杆",
                ],
                [
                    [
                        num(plumb.get("sofr_iorb_bp"), 1, suffix=" bp"),
                        num(plumb.get("sofr_iorb_5d_median_bp"), 1, suffix=" bp"),
                        YES_NO.get(plumb.get("is_period_end_window"), "—"),
                        num(plumb.get("srf_takeup_bn"), 3),
                        num(plumb.get("rrp_buffer_bn"), 3),
                        num(plumb.get("reserves_tn"), 3),
                        num(plumb.get("baa10y_pct"), 2, suffix="%"),
                        num(plumb.get("anfci"), 3),
                        num(plumb.get("nfci_leverage"), 3),
                    ]
                ],
            ),
        ]
    else:
        pass
    prompts = d.get("event_prompts") or []
    if prompts:
        status_map = {
            "triggered": "已触发",
            "not_triggered": "未触发",
            "data_incomplete": "数据未齐",
        }
        lines += ["", "## 宏观事件提示（已通过硬门槛挂出）", ""]
        lines += table(
            ["事件", "状态", "提示", "数据截至", "63日样本/收益中位"],
            [
                [
                    f"{p['name']} (v{p['version']})",
                    status_map.get(p["status"], p["status"]),
                    p["prompt"],
                    text(p["data_as_of"]),
                    f"{text(p['sample_63'])} / {num(p['median_return_63'], suffix='%')}",
                ]
                for p in prompts
            ],
        )
    else:
        pass
    for g in d["groups"]:
        rows = [
            [
                card["label"],
                num(card["value"], suffix=card["unit"]),
                text(card["as_of"]),
                _change(card, "change_1d"),
                _change(card, "change_1w"),
                _change(card, "change_1m"),
                _state(card["state"]),
            ]
            for card in g["cards"]
        ]
        lines += ["", f"## {g['title']}", ""]
        lines += table(["读数", "值", "截至", "近1日", "近1周", "近1月", "状态"], rows)
    lines += ["", "## XL 板块（自身涨跌）", ""]
    lines += table(
        ["板块", "代码", "近1周", "近1月"],
        [
            [x["label"], x["symbol"], *[num(x[k], suffix="%") for k in ("change_1w", "change_1m")]]
            for x in d["sectors"]
        ],
    )
    pos = d["positioning"]
    lines += ["", f"## 期货持仓（{pos['note']}）", ""]
    lines += table(
        ["合约", "净头寸", "百分位", "拥挤度", "截至"],
        [
            [r["label"], num(r["net"], 0), num(r["percentile"], 0), text(r["crowd"])]
            + [text(r["as_of"])]
            for r in pos["rows"]
        ],
    )
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def _val_rank(st: dict[str, Any], vk: str, rk: str, sfx: str = "") -> str:
    return f"{num(st.get(vk), suffix=sfx)} ({num(st.get(rk), 0, suffix='%')})"


def sectors_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header("板块快照", payload)
    pw = d.get("pullback_window") or {}
    if pw.get("active"):
        pw_line = (
            f"已激活（{pw.get('phase', '—')}）· "
            f"{text(pw.get('t_high'))} → {text(pw.get('t_low'))} · "
            f"回撤 {num(pw.get('spx_drawdown_pct'), suffix='%')} / "
            f"反弹 {num(pw.get('spx_rebound_pct'), suffix='%')}"
        )
    else:
        pw_line = f"未激活（{pw.get('phase', 'none')}）"
    lines += [
        f"- RRG 版本：{d['rrg_version']} · 核心赛道引擎：{d.get('tier_version', '—')} / "
        f"{d.get('basket_version', '—')} / {d.get('resilience_version', '—')}",
        f"- 伸展与波动分位卡：{d.get('stretch_version', '—')} · "
        f"证据级别 `{d.get('evidence_status', 'descriptive_only')}`"
        f"（纯描述性，非预测告警；最小分位窗口 {d.get('stretch_min_obs', 252)} 交易日）",
        f"- 大盘回调窗口（SPX）：{pw_line}",
        f"- 长桥资金流：{'已连接' if d['flows_connected'] else '未连接'}",
        "",
        "## 摘要",
        "",
        *table(
            ["指标", "近1周", "站上 50 日线"],
            [
                [c["label"], num(c["change_1w"], suffix="%"), YES_NO.get(c["above_ma50"], "—")]
                for c in d["summary"]
            ],
        ),
    ]
    headers = ["板块", "代码", "1日", "1周", "1月", "3月", "6月", "趋势", "距高点"]
    headers += [
        "量比1日",
        "量比5日",
        "大单净额",
        "大单覆盖",
        "中位1周",
        "EMA20广度",
        "龙头/情绪",
        "象限",
        "截至",
        "缺口",
    ]
    for g in d["groups"]:
        rows = []
        for r in g["rows"]:
            lc = r.get("leader_count")
            sc = r.get("spec_count")
            tier_pair = f"{lc}/{sc}" if lc is not None and sc is not None else "—"
            hype_mark = "🔥" if r.get("is_local_hype") else ""
            rows.append(
                [
                    r["label"],
                    r["symbol"],
                    *[num(r[f"rel_{p}"], suffix="%") for p in ("1d", "1w", "1m", "3m", "6m")],
                    text(r["trend"]),
                    num(r["drawdown"], suffix="%"),
                    num(r["rvol_1d"]),
                    num(r["rvol_5d"]),
                    num(r["large_net"], 0),
                    text(r.get("flow_coverage")),
                    num(r.get("median_1w"), suffix="%"),
                    num(r.get("breadth_ema20_pct"), 0, suffix="%"),
                    f"{tier_pair}{hype_mark}",
                    text(r["quadrant"]),
                    text(r["as_of"]),
                    text(r["gap"]),
                ]
            )
        lines += ["", f"## {g['title']}（已计算 {g['computed']} / 共 {len(g['rows'])}）", ""]
        lines += table(headers, rows)
        stretch_rows = []
        for r in g["rows"]:
            st = r.get("stretch") or {}
            if not st:
                continue
            else:
                pass
            tag = "2026篮子·仅现状" if st.get("is_custom_basket") else "—"
            stretch_rows.append(
                [
                    r["symbol"],
                    r["label"],
                    _val_rank(st, "ext50_pct", "ext50_pct_rank", "%"),
                    _val_rank(st, "ext200_pct", "ext200_pct_rank", "%"),
                    _val_rank(st, "sigma_200d", "sigma_200d_pct_rank"),
                    _val_rank(st, "rv20_pct", "rv20_pct_rank", "%"),
                    num(st.get("rv20_rv60_ratio"), 2, suffix="×"),
                    num(st.get("rel63_pct"), suffix="%"),
                    str(st.get("obs_days", 0)),
                    tag,
                ]
            )
        if stretch_rows:
            lines += [
                "",
                f"### {g['title']} · 伸展与波动分位卡（纯描述性，分位仅限自身历史）",
                "",
                *table(
                    [
                        "代码",
                        "名称",
                        "50日伸展(分位)",
                        "200日伸展(分位)",
                        "200日σ(分位)",
                        "RV20(分位)",
                        "RV20/60",
                        "63日相对SPY",
                        "样本日",
                        "说明",
                    ],
                    stretch_rows,
                ),
            ]
        else:
            pass
    weekly = sum(t["period"] == "week" for t in d["trails"])
    daily = len(d["trails"]) - weekly
    lines += [
        "",
        "## RRG 轨迹",
        "",
        f"- 共 {len(d['trails'])} 条（周线 {weekly}、日线 {daily}），点位见 JSON",
    ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def volatility_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    iv = d["iv_curve"]
    gex = d["gex"]
    flow = d["etf_flow_proxy"]
    lines = markdown_header("波动、信用与期权 IV 曲线快照", payload)
    lines += [
        f"- 规则版本：{d['volatility_version']}",
        f"- 期限结构状态：{iv['regime']} — {iv['regime_note']}",
        f"- SPX GEX 扩展槽：{'可用' if gex['available'] else '暂未接入'}（{gex['note']}）",
    ]
    vix1d_ratio = d.get("vix1d_vix_ratio")
    if isinstance(vix1d_ratio, dict) and vix1d_ratio.get("ratio") is not None:
        lines.append(
            f"- 1日事件溢价（VIX1D ÷ VIX）：{num(vix1d_ratio.get('ratio'), 3)}"
            f"（1Y分位 {num(vix1d_ratio.get('pct_1y'), suffix='%')}，"
            f"截至 {text(vix1d_ratio.get('as_of'))}）"
        )
    else:
        pass
    vvix_pt = d.get("vvix")
    if isinstance(vvix_pt, dict) and vvix_pt.get("value") is not None:
        lines.append(
            f"- VVIX（波中波）：{num(vvix_pt.get('value'))}"
            f"（1Y分位 {num(vvix_pt.get('pct_1y'), suffix='%')}，"
            f"5Y分位 {num(vvix_pt.get('pct_5y'), suffix='%')}，截至 {text(vvix_pt.get('as_of'))}）"
        )
    else:
        pass
    weekly_move = d.get("weekly_implied_move_pct")
    if isinstance(weekly_move, dict):
        lines.append(
            f"- 周度 ±1σ 隐含离散度（波动标尺，非支撑阻力）："
            f"SPX ±{num(weekly_move.get('spx_1w_pct'), suffix='%')} / "
            f"NDX ±{num(weekly_move.get('ndx_1w_pct'), suffix='%')}"
        )
    else:
        pass
    lines += [
        "",
        "## 期权 IV 曲线（CBOE 官方免费日线 CSV）",
        "",
        *table(
            ["指标", "最新值", "1日", "1周", "1月", "1年分位", "5年分位", "来源", "截至"],
            [
                [
                    p["key"],
                    num(p["value"]),
                    num(p["change_1d"]),
                    num(p["change_1w"]),
                    num(p["change_1m"]),
                    num(p["pct_1y"], suffix="%"),
                    num(p["pct_5y"], suffix="%"),
                    text(p["source"]),
                    text(p["as_of"]),
                ]
                for p in iv["points"]
            ],
        ),
        "",
        "## 期限结构比值与倒挂判定",
        "",
        *table(
            ["比值", "数值", "利差", "倒挂", "1年分位", "5年分位", "截至"],
            [
                [
                    r["label"],
                    num(r["ratio"], 3),
                    num(r["spread"]),
                    YES_NO.get(r["inverted"], "—"),
                    num(r["pct_1y"], suffix="%"),
                    num(r["pct_5y"], suffix="%"),
                    text(r["as_of"]),
                ]
                for r in iv["ratios"]
            ],
        ),
        "",
        "## 信用与跨资产流动性",
        "",
        *table(
            ["指标", "最新值", "1日", "1周", "1月", "1年分位", "来源", "截至"],
            [
                [
                    c["label"],
                    num(c["value"], suffix=c["unit"]),
                    _change(c, "change_1d"),
                    _change(c, "change_1w"),
                    _change(c, "change_1m"),
                    num(c["pct_1y"], suffix="%"),
                    text(c["source"]),
                    text(c["as_of"]),
                ]
                for c in d["credit_liquidity"]
            ],
        ),
        "",
        f"## {flow['label']}",
        "",
        f"> 口径声明（`{flow['flow_kind']}`）：{flow['disclaimer']}",
        "",
        *table(
            ["代码", "名称", "大单净额", "5日大单净额", "全单净额", "大单占比", "截至"],
            [
                [
                    r["symbol"],
                    r["label"],
                    num(r["large_net"], 0),
                    num(r["large_net_5d"], 0),
                    num(r["total_net"], 0),
                    num(r["large_share_pct"], suffix="%"),
                    text(r["as_of"]),
                ]
                for r in flow["rows"]
            ],
        ),
    ]
    fcl = d.get("funding_credit_leverage")
    if isinstance(fcl, dict):
        ps = fcl.get("summary") or {}
        legend = fcl.get("leverage_legend") or {}
        f_state = FUNDING_STATE_NAMES.get(
            str(ps.get("funding_state")), str(ps.get("funding_state"))
        )
        lines += [
            "",
            "## 宏观资金管道、信用与杠杆水位（纯描述性，非预测信号）",
            "",
            f"- 水位分档：{f_state} · 口径：`{fcl.get('methodology_version')}`"
            f" · `{fcl.get('evidence_status')}` / `{fcl.get('predictive_validity')}`",
            f"- NFCILEVERAGE 符号说明：{legend.get('positive_meaning', '')}"
            f"；{legend.get('negative_meaning', '')}",
            "",
            *table(
                [
                    "指标",
                    "最新值",
                    "单位",
                    "1周变化",
                    "1月变化",
                    "扩展分位",
                    "有效观测",
                    "滞后口径",
                    "观测日",
                ],
                [
                    [
                        s["label"],
                        num(s["value"], 3 if s["unit"] in ("bn_usd", "tn_usd", "z_score") else 2),
                        s["unit"],
                        num(s["change_1w"], 2),
                        num(s["change_1m"], 2),
                        num(s["expanding_percentile"], 1, suffix="%"),
                        str(s["n_obs"]),
                        s["avail_rule"],
                        text(s["obs_date"]),
                    ]
                    for s in fcl.get("series") or []
                ],
            ),
        ]
    else:
        pass
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def breadth_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    internal = d["internal"]
    cov = internal["coverage"]
    gate_label = "PASS" if cov["gate_passed"] else "BLOCKED"
    internal_as_of = internal.get("as_of")
    top_as_of = payload.get("as_of")
    internal_as_of_suffix = (
        f"（内部广度截至 {internal_as_of}）"
        if internal_as_of and top_as_of and internal_as_of != top_as_of
        else ""
    )
    lines = markdown_header("市场广度与结构快照", payload)
    lines += [
        f"- 规则版本：{d['breadth_version']}",
        (
            f"- 成分覆盖率门禁（≥{cov['gate_pct']:.0f}%）：{gate_label}"
            f"（{cov['aligned']}/{cov['total']} = {cov['coverage_pct']:.2f}%）"
            f"{internal_as_of_suffix}"
        ),
        f"- 幸存者偏差声明：{d['survivor_bias_warning']}",
        "",
        "## SP500 内部广度",
        "",
        *table(
            ["指标", "读数", "合格样本"],
            [
                [
                    "站上 20EMA 占比",
                    num(internal["above_ema20_pct"], suffix="%"),
                    str(internal["eligible_ema20"]),
                ],
                [
                    "站上 50MA 占比",
                    num(internal["above_ma50_pct"], suffix="%"),
                    str(internal["eligible_ma50"]),
                ],
                [
                    "站上 200MA 占比",
                    num(internal["above_ma200_pct"], suffix="%"),
                    str(internal["eligible_ma200"]),
                ],
                ["52 周新高家数", text(internal["new_high_52w"]), str(internal["eligible_52w"])],
                ["52 周新低家数", text(internal["new_low_52w"]), str(internal["eligible_52w"])],
                [
                    "52 周净新高（新高－新低）",
                    text(internal["net_new_high_52w"]),
                    str(internal["eligible_52w"]),
                ],
            ],
        ),
        "",
        "## 核心宽基与等权指数",
        "",
        *table(
            ["代码", "名称", "收盘", "1日", "1周", "1月", "距50日线", "距200日线", "截至"],
            [
                [
                    item["symbol"],
                    item["label"],
                    num(item["close"]),
                    num(item["change_1d"], suffix="%"),
                    num(item["change_1w"], suffix="%"),
                    num(item["change_1m"], suffix="%"),
                    num(item["vs_ma50"], suffix="%"),
                    num(item["vs_ma200"], suffix="%"),
                    text(item["as_of"]),
                ]
                for item in d["indices"]
            ],
        ),
        "",
        "## 大小盘与等权背离",
        "",
        *table(
            ["比值", "最新值", "1日", "1周", "1月", "站上50日均线", "1年分位", "截至"],
            [
                [
                    r["label"],
                    num(r["value"], 4),
                    num(r["change_1d"], suffix="%"),
                    num(r["change_1w"], suffix="%"),
                    num(r["change_1m"], suffix="%"),
                    YES_NO.get(r["above_ma50"], "—"),
                    num(r["pct_1y"], suffix="%"),
                    text(r["as_of"]),
                ]
                for r in d["divergence_ratios"]
            ],
        ),
        "",
        "## 进攻 / 防守比",
        "",
        *table(
            ["比值", "最新值", "1日", "1周", "1月", "站上50日均线", "1年分位", "截至"],
            [
                [
                    r["label"],
                    num(r["value"], 4),
                    num(r["change_1d"], suffix="%"),
                    num(r["change_1w"], suffix="%"),
                    num(r["change_1m"], suffix="%"),
                    YES_NO.get(r["above_ma50"], "—"),
                    num(r["pct_1y"], suffix="%"),
                    text(r["as_of"]),
                ]
                for r in d["offense_defense"]
            ],
        ),
    ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def holdings_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header("公开 ETF 成分权重只读导出", payload)
    lines += [
        f"- 包含个人持仓权重：{YES_NO.get(d['contains_personal_weights'], '否')}",
        f"- 导出 ETF 数量：{d['etf_count']}",
    ]
    for item in d["etfs"]:
        lines += [
            "",
            (
                f"## {item['etf']}（截至 {text(item['as_of'])}，"
                f"成分 {item['constituent_count']} 只，权重和 {item['weight_sum_pct']:.2f}%）"
            ),
            "",
            f"- 覆盖说明：{item['coverage_note']}",
            "",
            *table(
                ["成分代码", "名称", "公开权重"],
                [
                    [h["asset"], text(h["name"]), num(h["weight"], suffix="%")]
                    for h in item["holdings"]
                ],
            ),
        ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def _rotation_pullbacks_from_screen(screen: RotationPullbacksScreen) -> Snapshot:
    data = screen.model_dump()
    return screen.as_of, data, list(screen.warnings)


def rotation_pullbacks(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    groups: str | None = "themes,xl",
    include_overextended: bool = True,
    limit: int = 25,
    as_of: str | None = None,
) -> Snapshot:
    return _rotation_pullbacks_from_screen(
        read_rotation_pullbacks_screen(
            conn,
            now,
            groups=groups,
            include_overextended=include_overextended,
            limit=limit,
            as_of=as_of,
        )
    )


def rotation_pullbacks_api(
    runtime: CliRuntime,
    *,
    groups: str | None = "themes,xl",
    include_overextended: bool = True,
    limit: int = 25,
    as_of: str | None = None,
    api_client: ApiClient | None = None,
) -> Snapshot:
    parsed_groups = parse_groups(groups)
    parsed_limit = validate_limit(limit)
    params: dict[str, Any] = {
        "groups": ",".join(parsed_groups),
        "include_overextended": "true" if include_overextended else "false",
        "limit": parsed_limit,
    }
    if as_of is not None:
        params["as_of"] = validate_as_of(as_of)
    else:
        pass
    raw = build_read_api_client(runtime, api_client).get_json(
        "/api/screens/rotation-pullbacks",
        params=params,
    )
    return _rotation_pullbacks_from_screen(RotationPullbacksScreen.model_validate(raw))


def rotation_pullbacks_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header("v3.5 板块轮动与个股健康小回调扫描", payload)
    lines += [
        f"- 扫描版本：`{d['scanner_version']}` · 分组：`{', '.join(d['groups'])}`",
        (
            f"- 仅供参考：{YES_NO.get(d['advisory_only'], '是')} · "
            f"包含个人持仓：{YES_NO.get(d['contains_personal_positions'], '否')}"
        ),
        "",
        "## Layer 1 · 目标轮动板块",
        "",
        *table(
            [
                "代码",
                "名称",
                "分组",
                "桶",
                "形态",
                "连领周",
                "Ratio",
                "Mom",
                "EMA20广度",
                "资金确认",
            ],
            [
                [
                    t["symbol"],
                    t["label"],
                    t["group"],
                    t["rotation_bucket"],
                    t["rotation_subtype"],
                    str(t["leader_streak_weeks"]),
                    num(t["ratio"]),
                    num(t["momentum"]),
                    num(t["breadth_ema20_pct"], suffix="%"),
                    YES_NO.get(t["flow_confirmed"], "否"),
                ]
                for t in d["target_sectors"]
            ],
        ),
        "",
        "## Layer 2 · 健康小回调候选池（leader / core_mid）",
        "",
        *table(
            [
                "代码",
                "主板块",
                "层级",
                "收盘",
                "距H20",
                "距H20(ATR)",
                "距EMA20",
                "锚点",
                "缩量",
                "资金",
                "企稳",
            ],
            [
                [
                    c["symbol"],
                    c["primary_sector"],
                    c["tier"],
                    num(c["close"]),
                    num(c["pullback_pct_from_20d_high"], suffix="%"),
                    num(c["pullback_atr"]),
                    num(c["dist_ema20_pct"], suffix="%"),
                    text(c["pullback_anchor"]),
                    c["volume_contraction"],
                    c["flow_status"],
                    c["stabilization_hint"],
                ]
                for c in d["candidates"]
            ],
        ),
    ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def _spx_priors_from_screen(resp: SpxWeeklyPriorsResponse) -> Snapshot:
    return resp.as_of, resp.model_dump(), list(resp.warnings)


def spx_weekly_priors(
    conn: sqlite3.Connection,
    *,
    horizon_days: int = 5,
    scorecard_days: int = 252,
    as_of: str | None = None,
) -> Snapshot:
    return _spx_priors_from_screen(
        spx_weekly_priors_screen(
            conn,
            horizon_days=horizon_days,
            scorecard_days=scorecard_days,
            as_of=as_of,
        )
    )


def spx_weekly_priors_api(
    runtime: CliRuntime,
    *,
    horizon_days: int = 5,
    scorecard_days: int = 252,
    as_of: str | None = None,
    api_client: ApiClient | None = None,
) -> Snapshot:
    if horizon_days < 3 or horizon_days > 10:
        raise ValueError("horizon_days 必须在 3..10 之间")
    else:
        pass
    if scorecard_days < 20 or scorecard_days > 504:
        raise ValueError("scorecard_days 必须在 20..504 之间")
    else:
        pass
    params: dict[str, Any] = {
        "horizon_days": horizon_days,
        "scorecard_days": scorecard_days,
    }
    if as_of is not None:
        params["as_of"] = validate_as_of(as_of)
    else:
        pass
    raw = build_read_api_client(runtime, api_client).get_json(
        "/api/screens/spx-weekly-priors",
        params=params,
    )
    return _spx_priors_from_screen(SpxWeeklyPriorsResponse.model_validate(raw))


def spx_weekly_priors_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    bp = d["branch_probs"]
    sc = d["scorecard"]
    lines = markdown_header("SPX 每日场景路径与因果 OOS 记分卡", payload)
    lines += [
        f"- 模型版本：`{d['model_version']}` · 现价：`{num(d.get('spot'))}` · "
        f"波动期限：`{d['vol_term_state']}` · VRP 折减：`{d['vrp_shrinkage_factor']}`",
        f"- 非支撑/阻力声明：`is_sr_wall={d['is_sr_wall']}` · "
        f"包含个人仓位：`{d['contains_personal_positions']}`",
        f"- 3 分支先验概率：Bear {bp['bear'] * 100:.1f}% / "
        f"Range {bp['range'] * 100:.1f}% / Bull {bp['bull'] * 100:.1f}%"
        f"（样本 {bp['sample_count']}）",
        f"- OOS 记分卡（{sc['n_origins']} 起点）：Brier {num(sc.get('brier_score'), 4)} "
        f"(Skill {num(sc.get('brier_skill_vs_uniform'), 3)}) · "
        f"68% 覆盖 {num(sc.get('cov_68_pct'), 1, suffix='%')} · "
        f"90% 覆盖 {num(sc.get('cov_90_pct'), 1, suffix='%')}",
        "",
        *table(
            ["步", "交易日", "盘型", "事件", "方差乘数", "累计σ%", "68% 区间", "90% 区间"],
            [
                [
                    str(row["step"]),
                    row["date"],
                    row["session_type"],
                    ",".join(row["events"]) or "—",
                    f"{row['variance_mult']:.2f}×",
                    num(row["cum_sigma_pct"], 2, suffix="%"),
                    f"{row['band_68']['low']:.0f}–{row['band_68']['high']:.0f}",
                    f"{row['band_90']['low']:.0f}–{row['band_90']['high']:.0f}",
                ]
                for row in d["days"]
            ],
        ),
    ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def _risk_signals_from_screen(screen: RiskSignalsScreen) -> Snapshot:
    return screen.as_of, screen.model_dump(), list(screen.warnings)


def risk_signals(conn: sqlite3.Connection, *, as_of: str | None = None) -> Snapshot:
    return _risk_signals_from_screen(risk_signals_screen(conn, as_of=as_of))


def risk_signals_api(
    runtime: CliRuntime,
    *,
    as_of: str | None = None,
    api_client: ApiClient | None = None,
) -> Snapshot:
    validated = validate_as_of(as_of)
    params = {"as_of": validated} if validated is not None else None
    raw = build_read_api_client(runtime, api_client).get_json(
        "/api/screens/risk-signals",
        params=params,
    )
    return _risk_signals_from_screen(RiskSignalsScreen.model_validate(raw))


def risk_signals_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    sm = d["summary"]
    lines = markdown_header("系统风险状态与拐点事件快照", payload)
    lines += [
        f"- 规则版本：`{d['version']}` · 冷却去重：{d['cooldown_days']} 交易日",
        f"- 当前状态机：**{sm['regime']}** ({sm['label_zh']}) · "
        f"四柱承压 {sm['stressed_pillar_count']}/{sm['available_pillar_count']}",
        f"- {sm['summary_zh']}",
        "",
        "## 状态机前瞻 SPX 统计（严格因果）",
        "",
        *table(
            ["状态", "样本日", "20D 胜率", "20D 中位", "20D 最差回撤", "60D 胜率", "60D 中位"],
            [
                [
                    f"{fs['regime']} {fs['label_zh']}",
                    str(fs["sample_count"]),
                    num(fs.get("win_rate_20d"), 1, suffix="%"),
                    num(fs.get("median_ret_20d"), 2, suffix="%"),
                    num(fs.get("worst_dd_20d"), 2, suffix="%"),
                    num(fs.get("win_rate_60d"), 1, suffix="%"),
                    num(fs.get("median_ret_60d"), 2, suffix="%"),
                ]
                for fs in sm.get("forward_stats") or []
            ],
        ),
        "",
        "## 6 大结构与拐点事件（20D 冷却去重）",
        "",
        *table(
            ["事件", "类别", "状态", "次数", "最近触发", "20D 胜率", "20D 中位", "短样本"],
            [
                [
                    ev["name_zh"],
                    ev["category"],
                    ev["status"],
                    str(ev["n_triggers"]),
                    text(ev.get("last_triggered_date")),
                    num(ev.get("win_rate_20d"), 1, suffix="%"),
                    num(ev.get("median_ret_20d"), 2, suffix="%"),
                    YES_NO.get(ev["short_sample"], "—"),
                ]
                for ev in d.get("events") or []
            ],
        ),
    ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"
