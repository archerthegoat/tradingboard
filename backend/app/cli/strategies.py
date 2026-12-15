"""Strictly read-only `tb strategy backtest` and `tb strategy signal` CLI commands (v3.3-p3).

Hard invariants:
- Both commands operate exclusively on a read-only SQLite connection (`readonly=True` /
  `PRAGMA query_only = ON`) and never write to the database.
- `tb strategy backtest` runs physically truncated strictly before `FINAL_OOS_START - embargo`
  in `descriptive` mode (never touches or leaks OOS bars/events).
- `tb strategy signal` wraps the exact dict produced by
  `screens.strategies.build_target_exposure_signal` in the standard `tb.strategy.signal/1`
  envelope without mutation so
  `canonical_json(cli_payload["data"]) == canonical_json(http_signal_body)` byte-for-byte.
  Missing data emits `complete=false, sleeve_exposure=null, actionable=false` with exit code `0`;
  only invalid `--spec` / `--as-of` / missing DB returns a non-zero exit code.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from app.cli.envelope import markdown_header, markdown_warnings, num, table, text
from app.cli.errors import not_found_error
from app.cli.transport import read_spec_text
from app.data import store
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import verify_core
from app.screens import strategies as strategies_screen

Snapshot = tuple[str | None, dict[str, Any], list[str]]

_SHA256_SPEC_RE = re.compile(r"^(?:sha256:)?([0-9a-f]{64})$", re.IGNORECASE)


def add_backtest_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--spec",
        type=Path,
        required=True,
        help="声明式策略规格 strategy/1 JSON 文件路径",
    )
    sub.add_argument(
        "--as-of",
        default=None,
        help="点时截断日 YYYY-MM-DD（仅使用该日及以前的 Dev 数据，且强制早于 OOS 封存日）",
    )


def add_signal_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--spec",
        required=True,
        help=(
            "策略标识：策略数字 ID、64 位 spec_hash（可带 sha256: 前缀）、"
            "策略 key 或本地 JSON 文件路径"
        ),
    )
    sub.add_argument(
        "--as-of",
        default=None,
        help="点时截断日 YYYY-MM-DD（只使用该日及以前的数据；缺省为最新可用交易日）",
    )


def _load_strategy_file(path: Path | str) -> sp.StrategySpec:
    raw_text = read_spec_text(path, label="策略规格文件")
    return sp.parse_strategy_spec_json(raw_text)


def resolve_strategy_spec_arg(
    conn: sqlite3.Connection,
    raw_spec: str,
) -> tuple[sp.StrategySpec, sqlite3.Row | None]:
    """Resolve `--spec <id|hash|key|file|->` deterministically on a read-only connection."""
    cleaned = raw_spec.strip()
    if not cleaned:
        raise ValueError("--spec 不能为空")
    else:
        pass

    if cleaned == "-":
        spec = _load_strategy_file("-")
        row = store.get_strategy_by_spec_hash(conn, spec.spec_hash())
        return spec, row
    else:
        pass

    candidate_path = Path(cleaned)
    if candidate_path.is_file():
        spec = _load_strategy_file(candidate_path)
        row = store.get_strategy_by_spec_hash(conn, spec.spec_hash())
        return spec, row
    else:
        pass

    if cleaned.isdigit():
        row = store.get_strategy(conn, int(cleaned))
        if row is None:
            raise not_found_error(f"策略 #{cleaned} 不存在", code="strategy_not_found")
        else:
            return sp.parse_strategy_spec_json(str(row["definition_json"])), row
    else:
        pass

    hash_match = _SHA256_SPEC_RE.fullmatch(cleaned)
    if hash_match is not None:
        digest = hash_match.group(1).lower()
        row = store.get_strategy_by_spec_hash(conn, digest)
        if row is not None:
            return sp.parse_strategy_spec_json(str(row["definition_json"])), row
        else:
            trial_row = store.get_latest_strategy_trial_for_hash(conn, digest)
            if trial_row is not None:
                return sp.parse_strategy_spec_json(str(trial_row["spec_json"])), None
            else:
                raise not_found_error(
                    f"未找到 spec_hash={digest[:12]} 对应的策略",
                    code="strategy_not_found",
                )
    else:
        pass

    row_by_key = store.get_promoted_strategy_by_key(
        conn, cleaned
    ) or store.get_latest_strategy_by_key(conn, cleaned)
    if row_by_key is not None:
        return sp.parse_strategy_spec_json(str(row_by_key["definition_json"])), row_by_key
    else:
        raise not_found_error(
            f"无法解析 --spec {raw_spec!r}（非有效文件路径、策略 ID、spec_hash 或策略 key）",
            code="strategy_not_found",
        )


def run_strategy_backtest_cmd(
    conn: sqlite3.Connection,
    args: argparse.Namespace,
    now: datetime,
) -> Snapshot:
    """Execute read-only Dev-only descriptive strategy backtest (never touches OOS or writes DB)."""
    _ = now
    as_of_cutoff = strategies_screen.validate_optional_iso_day(args.as_of, param_name="--as-of")
    spec = _load_strategy_file(args.spec)

    # Check if database contains OOS bars >= FINAL_OOS_START purely for disclosure warning.
    has_oos_bars = False
    for sym in sp.referenced_symbols(spec):
        row = conn.execute(
            "SELECT 1 FROM daily_bars WHERE symbol = ? AND date >= ? LIMIT 1",
            (sym, verify_core.FINAL_OOS_START),
        ).fetchone()
        if row is not None:
            has_oos_bars = True
            break
        else:
            pass

    dev_scored_end, _ = strategies_screen._compute_dev_cutoff_from_bars(
        conn,
        spec,
        as_of=as_of_cutoff,
        oos_start=verify_core.FINAL_OOS_START,
    )
    eff_event_cutoff = dev_scored_end if as_of_cutoff is None else min(as_of_cutoff, dev_scored_end)
    dev_bundle, _, survivorship_unverified = strategies_screen.load_strategy_market_bundle(
        conn,
        spec,
        as_of=as_of_cutoff,
        max_bar_date_exclusive=verify_core.FINAL_OOS_START,
        event_cutoff=eff_event_cutoff,
        require_event_ledger=False,
    )
    report = sv.validate_strategy(
        spec,
        dev_bundle,
        mode="descriptive",
        oos_start=verify_core.FINAL_OOS_START,
        run_nulls=False,
        run_plateau=False,
        survivorship_unverified=survivorship_unverified,
    )

    warnings: list[str] = []
    if has_oos_bars:
        warnings.append(
            f"只读 CLI 回测按协议强制物理截断于样本外封存日 {verify_core.FINAL_OOS_START} 之前"
            f"（含 {report.embargo_sessions} 交易日 embargo，仅输出 Dev 描述性试算，绝不泄露 OOS）"
        )
    else:
        pass
    if report.data_tier != "tradeable_etf":
        warnings.append(
            f"当前标的池数据层级为 {report.data_tier}（非可交易 ETF），仅限探索研究、禁止晋升"
        )
    else:
        pass
    if report.survivorship_unverified:
        warnings.append("标的池包含未核验幸存者偏差的单股成分，默认阻断晋升")
    else:
        pass

    rb_enum = eng.RETURN_BASIS_ENUMS[spec.return_basis]
    data: dict[str, Any] = {
        "engine_version": report.engine_version,
        "protocol_version": report.protocol_version,
        "spec_hash": sp.format_sha256_prefixed(report.spec_hash),
        "hypothesis_family": report.hypothesis_family,
        "objective_enum": report.objective_enum,
        "return_basis": spec.return_basis,
        "return_basis_enum": {"code": rb_enum.code, "label": rb_enum.label},
        "data_tier": report.data_tier,
        "survivorship_unverified": report.survivorship_unverified,
        "oos_start": report.oos_start,
        "dev_start": report.dev_start,
        "dev_end": report.dev_end,
        "n_sessions_dev": report.n_sessions_dev,
        "embargo_sessions": report.embargo_sessions,
        "verdict": report.verdict,
        "report": report.to_dict(),
    }
    return report.dev_end, data, warnings


def run_strategy_signal_cmd(
    conn: sqlite3.Connection,
    args: argparse.Namespace,
    now: datetime,
) -> Snapshot:
    """Read `target_exposure/1` strictly read-only, byte-identical to HTTP GET /signal."""
    as_of_cutoff = strategies_screen.validate_optional_iso_day(args.as_of, param_name="--as-of")
    spec, strategy_row = resolve_strategy_spec_arg(conn, args.spec)
    signal_payload = strategies_screen.build_target_exposure_signal(
        conn,
        spec=spec,
        strategy_row=strategy_row,
        as_of=as_of_cutoff,
        now=now,
    )

    warnings: list[str] = []
    if not signal_payload["complete"]:
        reasons = "、".join(item["label"] for item in signal_payload["missing_reasons"])
        warnings.append(
            f"数据未齐（complete=false，sleeve_exposure=null，actionable=false）：{reasons}"
        )
    else:
        pass
    if signal_payload["stale"]:
        warnings.append(f"行情数据滞后（data_as_of={signal_payload['data_as_of'] or '无'}）")
    else:
        pass
    if signal_payload["complete"] and not signal_payload["actionable"]:
        warnings.append("当前信号未满足可行动门控（actionable=false：未晋升或数据滞后）")
    else:
        pass

    return signal_payload["data_as_of"], signal_payload, warnings


def strategy_backtest_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    rep = d["report"]
    rg = rep["reality_gap_dev"]
    arith = rg["arithmetic"]
    comp = rg["compounded"]
    cagr_a_pct = comp["cagr_a"] * 100.0 if comp["cagr_a"] is not None else None
    cagr_b_pct = comp["cagr_b"] * 100.0 if comp["cagr_b"] is not None else None
    lines = markdown_header(f"策略 Dev 描述性回测 · {d['spec_hash'][:19]}", payload)
    lines += [
        f"- 引擎 / 协议：`{d['engine_version']}` / `{d['protocol_version']}`",
        f"- 假设族：`{d['hypothesis_family']}` · 目标：`{d['objective_enum']}`"
        f"（{d['objective_detail_enum']['label']}）",
        f"- 收益口径：{d['return_basis_enum']['label']} · 数据层级：{d['data_tier_enum']['label']}",
        f"- Dev 区间：`{text(d['dev_start'])}` → `{text(d['dev_end'])}`（{d['n_sessions_dev']} 日，"
        f"embargo {d['embargo_sessions']} 日，OOS 封存起点 `{d['oos_start']}`）",
        "",
        "## Reality Gap 摘要（Dev）",
        "",
        *table(
            ["指标", "数值"],
            [
                ["Stage A 年化算术收益", num(arith["ann_252_a"] * 100.0, 2, "%")],
                ["Stage B 年化算术收益", num(arith["ann_252_b"] * 100.0, 2, "%")],
                ["年化换手率", num(rg["annualized_turnover"], 2, "x")],
                ["Stage A / B CAGR", f"{num(cagr_a_pct, 2, '%')} / {num(cagr_b_pct, 2, '%')}"],
                ["保本摩擦达标 (>=2.0x)", "是" if rep["breakeven_pass"] else "否"],
            ],
        ),
    ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def strategy_signal_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header(f"策略目标暴露信号 · {d['strategy_id']}", payload)
    exp_txt = (
        f"{d['sleeve_exposure'] * 100.0:.2f}%"
        if d["sleeve_exposure"] is not None
        else "null（数据未齐）"
    )
    lines += [
        f"- 契约：`{d['schema_version']}` · 规格哈希：`{d['strategy_spec_hash'][:23]}...`",
        f"- 数据日：`{text(d['data_as_of'])}` → 适用交易日：`{text(d['signal_for_session'])}`",
        (
            f"- 状态：complete=`{d['complete']}` · stale=`{d['stale']}`"
            f" · actionable=`{d['actionable']}`"
        ),
        f"- 组合目标暴露：{exp_txt}（{d['return_basis_enum']['label']}，{d['fill_convention']}）",
    ]
    def_alloc = d.get("defensive_allocation")
    if isinstance(def_alloc, dict):
        prev_def = (
            f"{def_alloc['prev_weight'] * 100.0:.2f}%"
            if def_alloc.get("prev_weight") is not None
            else "—"
        )
        lines.append(
            f"- 避险槽配置：`{def_alloc['symbol']}` "
            f"{def_alloc['weight'] * 100.0:.2f}%（前日目标 {prev_def}）"
        )
    else:
        pass
    lines += [
        "",
        "## 单腿目标暴露",
        "",
    ]
    if d["legs"]:
        rows = []
        for leg in d["legs"]:
            stop_txt = (
                f"ATR {leg['reference_stop']['level_raw']:.2f}"
                if leg["reference_stop"] is not None
                else "—"
            )
            reasons_txt = "、".join(rc["label"] for rc in leg["reason_codes"]) or "—"
            rows.append(
                [
                    leg["symbol"],
                    f"{leg['weight'] * 100.0:.2f}%",
                    f"{leg['prev_weight'] * 100.0:.2f}%" if leg["prev_weight"] is not None else "—",
                    leg["state"]["label"],
                    stop_txt,
                    reasons_txt,
                ]
            )
        lines += table(["标的", "目标权重", "前日目标", "状态", "参考止损(原始价)", "原因"], rows)
    else:
        lines.append("无有效单腿输出（数据未齐或空列表）。")
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"
