"""`tb event-backtest --spec` and `tb legacy check` read-only CLI implementations (TB-P4)."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from app.cli.envelope import markdown_header, markdown_warnings, num, table, text
from app.cli.transport import read_spec_text
from app.data import legacy as legacy_data
from app.domain import events as ev
from app.screens import events as event_screen
from app.universe import EVENT_TARGET_SYMBOLS

Snapshot = tuple[str | None, dict[str, Any], list[str]]

DEFAULT_LEGACY_DIR = Path(__file__).resolve().parents[3] / "data" / "legacy"
LEGACY_DIR_ENV = "TRADINGBOARD_LEGACY_DIR"
PANEL_ENV = "TRADINGBOARD_LEGACY_PANEL"
WORKSTATION_ENV = "TRADINGBOARD_LEGACY_WORKSTATION"


def add_backtest_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--spec",
        type=Path,
        required=True,
        help="声明式事件规格 JSON 文件路径（支持单事件对象或 {event, referenced_events} 组合包）",
    )
    sub.add_argument(
        "--as-of",
        default=None,
        help="点时截断日 YYYY-MM-DD（只使用该日及以前的历史数据；缺省为最新交易日）",
    )
    sub.add_argument(
        "--legacy-panel",
        type=Path,
        default=None,
        help="可选只读历史 panel 目录（补充早期日线，绝不写源目录）",
    )
    sub.add_argument(
        "--legacy-workstation",
        type=Path,
        default=None,
        help="可选只读历史 workstation SQLite 文件（mode=ro，绝不写源目录）",
    )


def add_legacy_check_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--dir",
        type=Path,
        default=None,
        help=f"本地只读历史源目录（默认读 {LEGACY_DIR_ENV}，再默认 data/legacy）",
    )
    sub.add_argument(
        "--panel",
        type=Path,
        default=None,
        help=f"可选显式 panel 目录（覆盖 --dir 自动探测，环境 {PANEL_ENV}）",
    )
    sub.add_argument(
        "--workstation",
        type=Path,
        default=None,
        help=f"可选显式 workstation SQLite 文件（mode=ro，环境 {WORKSTATION_ENV}）",
    )


def _validate_iso_date(raw: str | None) -> str | None:
    if raw is None:
        return None
    else:
        pass
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError as exc:
        raise ValueError(f"--as-of 不是合法日期 YYYY-MM-DD：{raw}") from exc


def _load_spec_bundle(path: Path | str) -> tuple[ev.EventSpec, dict[str, ev.EventSpec]]:
    raw_text = read_spec_text(path, label="事件规格文件")
    try:
        raw = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"无法解析事件规格 JSON（{path}）：{exc}") from exc

    if not isinstance(raw, dict):
        raise ValueError("事件规格顶层必须为 JSON 对象")
    else:
        pass

    refs: dict[str, ev.EventSpec] = {}
    if "event" in raw:
        raw_refs = raw.get("referenced_events", [])
        if not isinstance(raw_refs, list):
            raise ValueError("referenced_events 必须为事件对象数组")
        else:
            pass
        for item in raw_refs:
            parsed_ref = ev.spec_from_dict(item)
            refs[parsed_ref.key] = parsed_ref
        target = ev.spec_from_dict(raw["event"])
    else:
        target = ev.spec_from_dict(raw)

    series_keys, state_keys = event_screen.catalog_keys()
    known_keys = frozenset(refs.keys()) | {target.key}
    validated_refs = {
        k: ev.validate_spec(
            v,
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            known_event_keys=known_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
        for k, v in refs.items()
    }
    validated_target = ev.validate_spec(
        target,
        available_series=series_keys,
        eligible_series=series_keys,
        available_states=state_keys,
        known_event_keys=known_keys,
        allowed_targets=EVENT_TARGET_SYMBOLS,
    )
    return validated_target, validated_refs


def run_event_backtest(conn: sqlite3.Connection, args: argparse.Namespace) -> Snapshot:
    """Execute read-only declarative event backtest against `--db` (+ optional RO legacy bars)."""
    as_of_cutoff = _validate_iso_date(args.as_of)
    spec, refs = _load_spec_bundle(args.spec)

    legacy_bars: dict[str, list] = {}
    warnings: list[str] = []
    if args.legacy_panel is not None and not args.legacy_panel.is_dir():
        raise ValueError(f"--legacy-panel 目录不存在：{args.legacy_panel}")
    else:
        pass
    if args.legacy_workstation is not None and not args.legacy_workstation.is_file():
        raise ValueError(f"--legacy-workstation 文件不存在：{args.legacy_workstation}")
    else:
        pass

    if args.legacy_panel is not None or args.legacy_workstation is not None:
        legacy_bars = legacy_data.load_legacy_bars(
            panel_dir=args.legacy_panel,
            workstation_db=args.legacy_workstation,
        )
    else:
        pass

    series_keys, _ = event_screen.catalog_keys()
    needed = event_screen._collect_needed_readings(spec, refs)
    inputs = event_screen.load_event_inputs(
        conn,
        legacy_bars=legacy_bars,
        needed_readings=needed,
        target_symbol=spec.target_symbol,
    )
    dev_last_day = (date.fromisoformat(ev.FINAL_OOS_START) - timedelta(days=1)).isoformat()
    backtest_cutoff = dev_last_day if as_of_cutoff is None else min(as_of_cutoff, dev_last_day)
    target_bench = inputs.benchmark_for(spec.target_symbol)

    report = ev.backtest_event(
        spec,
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
    v2_report = ev.validate_event_v2(
        spec,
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

    eligible_bench_dates = [d for d, _ in target_bench if as_of_cutoff is None or d <= as_of_cutoff]
    effective_as_of = max(eligible_bench_dates) if eligible_bench_dates else None
    has_oos_data = any(d >= ev.FINAL_OOS_START for d in eligible_bench_dates)

    # Anti-0-peek OOS oracle guard: cap live evaluation at `backtest_cutoff` (< FINAL_OOS_START)
    # so `tb event-backtest --as-of <OOS_DATE>` never leaks `live.triggered` on sealed OOS dates.
    eligible_dev_dates = [d for d, _ in target_bench if d <= backtest_cutoff]
    live_as_of = max(eligible_dev_dates) if eligible_dev_dates else None

    live = ev.evaluate_live_prompt(
        spec,
        as_of=live_as_of,
        series=inputs.series,
        states=inputs.states,
        cadences=inputs.cadences,
        avail_rules=inputs.avail_rules,
        eligible_series=series_keys,
        state_members=inputs.state_members,
        referenced_events=refs,
    )

    if effective_as_of is None:
        warnings.append(f"数据库没有 {spec.target_symbol} 日线：无法计算前瞻回测与实时事件判定")
    else:
        pass
    if has_oos_data:
        warnings.append(
            f"只读 CLI 回测按 Protocol v2 强制截断于样本外封存日 {ev.FINAL_OOS_START} 之前"
            "（仅 Dev 描述性视图，不输出置换 p 值与封存 OOS 指标）"
        )
    else:
        pass
    if live.status == "data_incomplete":
        warnings.append(
            f"截至 {live_as_of or effective_as_of or '—'} 实时判定数据未齐：{live.prompt}"
        )
    else:
        pass
    warnings.extend(report.overfitting_warnings)

    data = {
        "report": ev.report_to_dict(report),
        "protocol_v2": ev.validation_v2_to_dict(v2_report),
        "live": {
            "event_key": live.event_key,
            "name": live.name,
            "status": live.status,
            "triggered": live.triggered,
            "prompt": live.prompt,
            "as_of": live.as_of,
            "data_as_of": live.data_as_of,
            "lagging_readings": list(live.lagging_readings),
        },
        "legacy_supplement_symbols": len(legacy_bars),
    }
    return effective_as_of, data, warnings


def _env_path(name: str) -> Path | None:
    raw = os.environ.get(name, "").strip()
    return Path(raw) if raw else None


def run_legacy_check(args: argparse.Namespace) -> Snapshot:
    """Strictly read-only inspection of optional local legacy data sources (`mode=ro`)."""
    panel = args.panel if args.panel is not None else _env_path(PANEL_ENV)
    workstation = args.workstation if args.workstation is not None else _env_path(WORKSTATION_ENV)
    if args.dir is not None:
        legacy_dir: Path | None = args.dir
    elif panel is None and workstation is None:
        legacy_dir = _env_path(LEGACY_DIR_ENV) or DEFAULT_LEGACY_DIR
    else:
        legacy_dir = None

    report = legacy_data.inspect_legacy(
        legacy_dir=legacy_dir,
        panel_dir=panel,
        workstation_db=workstation,
    )
    dates = [
        d
        for d in (
            report.panel.max_date,
            report.workstation.max_date,
            *(item.max_date for item in report.extra_sqlite_files),
        )
        if d is not None
    ]
    as_of = max(dates) if dates else None

    def _src(s: legacy_data.LegacySourceSummary) -> dict[str, Any]:
        return {
            "kind": s.kind,
            "path": s.path,
            "exists": s.exists,
            "readable": s.readable,
            "symbols": s.symbols,
            "bars": s.bars,
            "invalid_rows": s.invalid_rows,
            "date_range": {"start": s.min_date, "end": s.max_date},
            "error": s.error,
        }

    data = {
        "read_only": True,
        "legacy_dir": report.legacy_dir,
        "panel": _src(report.panel),
        "workstation": _src(report.workstation),
        "extra_sqlite_files": [_src(s) for s in report.extra_sqlite_files],
        "overlap": {
            "symbols": report.overlap_symbols,
            "checked_bars": report.overlap_checked,
            "mismatch_symbols": len(report.overlap_mismatches),
            "mismatches": report.overlap_mismatches,
        },
    }
    return as_of, data, list(report.warnings)


def event_backtest_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    rep = d["report"]
    gate = rep["gate"]
    live = d["live"]
    dr = rep["date_range"]
    lines = markdown_header(f"事件流回测 · {rep['name']}", payload)
    lines += [
        f"- 规则版本：{rep['events_version']} · 事件键：`{rep['event_key']}` · "
        f"分类：`{rep.get('category', 'custom')}`",
        f"- 经济原理：{rep['rationale']}",
        f"- 回测区间：{text(dr['start'])} .. {text(dr['end'])}"
        f"（共 {rep['total_calendar_days']} 交易日，"
        f"有效评估 {rep['evaluated_days']} 日，数据不足 {rep['insufficient_days']} 日）",
        f"- 触发统计：触发 {rep['triggered_days']} 日 · "
        f"对照（{rep['control_mode']}）{rep['control_days']} 日 · "
        f"去重叠独立事件轮次 {rep['independent_episodes']} 次",
        f"- 硬门槛结论：**{'PASS（允许挂出）' if gate['passed'] else 'FAIL（禁止挂出）'}**（"
        f"{gate['primary_horizon']} 日 {gate['metric']} {gate['direction']}，"
        f"要求样本 ≥ {gate['min_samples']}、独立轮次 ≥ {gate['min_independent_episodes']} "
        f"且同向中位差 ≥ {gate['min_spread_pp']:.2f} pp；"
        f"实测样本 {gate['observed_samples']}、独立轮次 {gate['observed_episodes']}、"
        f"同向中位差 {num(gate['observed_spread_pp'], suffix=' pp')}）",
    ]
    if gate["reasons"]:
        lines += ["", "### 未通过原因", "", *(f"- {r}" for r in gate["reasons"])]
    else:
        pass

    target_sym = rep.get("target_symbol", ev.DEFAULT_TARGET_SYMBOL)
    lines += ["", f"## 多周期前瞻统计（{target_sym}）", ""]
    rows: list[list[str]] = []
    for h in rep["horizons"]:
        for label, bucket in (
            ("触发组", h["triggered"]),
            ("对照组", h["control"]),
            ("无条件全样本", h["unconditional"]),
        ):
            rows.append(
                [
                    f"{h['horizon_days']} 日",
                    label,
                    str(bucket["sample_count"]),
                    num(bucket["win_rate_pct"], suffix="%"),
                    num(bucket["median_return_pct"], suffix="%"),
                    num(bucket["mean_return_pct"], suffix="%"),
                    num(bucket["median_drawdown_pct"], suffix="%"),
                    num(bucket["max_drawdown_pct"], suffix="%"),
                    num(bucket.get("max_runup_pct"), suffix="%"),
                    num(bucket.get("payoff_ratio")),
                    num(bucket.get("profit_factor")),
                ]
            )
    lines += table(
        [
            "窗口",
            "分组",
            "样本",
            "胜率",
            "收益中位",
            "收益均值",
            "回撤中位",
            "最大回撤",
            "最大浮盈",
            "盈亏比",
            "盈利因子",
        ],
        rows,
    )

    p2 = d.get("protocol_v2")
    if isinstance(p2, dict):
        p2_dev = p2["dev_range"]
        p2_oos = p2["oos_range"]
        p2_inc = p2["incremental"]
        lines += [
            "",
            f"## Protocol v2 描述性诊断（{p2['protocol_version']} · mode={p2['mode']}）",
            "",
            f"- `spec_hash`：`{p2['spec_hash'][:16]}…` · Dev 区间：{text(p2_dev['start'])} .. "
            f"{text(p2_dev['end'])}（清洗截止 {text(p2_dev['purge_end'])}，"
            f"封存 OOS 起点 {p2_oos['start']}；只读 CLI 不返回稳健性闸门判定、置换 p 值与 OOS）",
            f"- Dev 聚类独立事件：{p2['n_episodes_dev']} 轮 · "
            f"状态格子超额均值：{num(p2['stat_obs'], suffix=' pp')}"
            f"（中位 {num(p2['median_excess_pp'], suffix=' pp')}）· "
            f"同向：{p2['same_sign']['count']}/{p2['n_episodes_dev']} · "
            f"增量覆盖：`{p2_inc['status']}`",
        ]
    else:
        pass

    lines += [
        "",
        "## 截至最新日实时判定（与总览页同源）",
        "",
        f"- 状态：`{live['status']}` · 数据截至：{text(live['data_as_of'])}",
        f"- 提示：{live['prompt']}",
        "",
        "## 失效条件",
        "",
        *(f"- {item}" for item in rep["invalidation_conditions"]),
    ]
    lines += markdown_warnings(payload["warnings"])
    return "\n".join(lines) + "\n"


def legacy_check_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header("只读历史源核查（mode=ro）", payload)
    lines += [f"- 探测目录：{text(d['legacy_dir'])}", "", "## 历史源明细", ""]
    sources = [d["panel"], d["workstation"], *d["extra_sqlite_files"]]
    rows = [
        [
            s["kind"],
            text(s["path"]),
            "是" if s["exists"] else "否",
            "是" if s["readable"] else "否",
            str(s["symbols"]),
            str(s["bars"]),
            f"{text(s['date_range']['start'])} .. {text(s['date_range']['end'])}",
            str(s["invalid_rows"]),
        ]
        for s in sources
    ]
    lines += table(
        ["来源", "路径", "存在", "可读", "标的数", "日线数", "日期区间", "异常跳过"],
        rows,
    )
    ov = d["overlap"]
    lines += [
        "",
        "## 重叠一致性",
        "",
        f"- 重叠标的：{ov['symbols']} · 校验日线：{ov['checked_bars']} · "
        f"差异超 0.1% 标的：{ov['mismatch_symbols']}",
    ]
    lines += markdown_warnings(payload["warnings"])
    return "\n".join(lines) + "\n"
