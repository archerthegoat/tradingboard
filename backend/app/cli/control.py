"""AI-Native v4 bootstrap CLI commands: `tb data status`, `tb data stale`, `tb ledger verify`."""

from __future__ import annotations

import argparse
import math
import sqlite3
from datetime import date, datetime
from typing import Any

from app.cli.envelope import markdown_header, markdown_warnings, table, text
from app.cli.errors import data_or_sla_error, ledger_corrupt_error, validation_error
from app.cli.transport import ApiClient, CliRuntime
from app.data import store
from app.screens import status as status_screen

VALID_FRESHNESS_GROUPS: tuple[str, ...] = (
    "bars",
    "macro",
    "iv",
    "positioning",
    "fundamentals",
)
_VALID_GROUP_SET = frozenset(VALID_FRESHNESS_GROUPS)

ControlResult = tuple[str | None, dict[str, Any], list[str], int | None]


def add_stale_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--group",
        default=None,
        help="逗号分隔的数据集分组过滤：bars / macro / iv / positioning / fundamentals",
    )


def _parse_group_filter(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    else:
        pass
    parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
    if not parts:
        raise validation_error("参数无效：--group 不能为空", code="invalid_freshness_group")
    else:
        pass
    unknown = [p for p in parts if p not in _VALID_GROUP_SET]
    if unknown:
        allowed = ", ".join(VALID_FRESHNESS_GROUPS)
        raise validation_error(
            f"参数无效：未知数据集分组 {', '.join(unknown)}（可选：{allowed}）",
            code="invalid_freshness_group",
            details={"unknown_groups": unknown, "allowed_groups": list(VALID_FRESHNESS_GROUPS)},
        )
    else:
        pass
    return list(dict.fromkeys(parts))


def _is_iso_day(raw: Any) -> bool:
    if not isinstance(raw, str) or len(raw) != 10:
        return False
    else:
        pass
    try:
        date.fromisoformat(raw)
        return True
    except ValueError:
        return False


def _status_warnings(as_of: str | None, freshness_payload: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    if as_of is None:
        warnings.append("数据库没有 SPY 日线：as_of 为空")
    else:
        pass
    groups = freshness_payload.get("groups") or []
    quarantined_groups = [
        str(g.get("key")) for g in groups if isinstance(g, dict) and g.get("has_quarantined")
    ]
    if quarantined_groups:
        warnings.append(f"存在已隔离（quarantined）数据集分组：{'、'.join(quarantined_groups)}")
    else:
        pass
    stale_total = int(freshness_payload.get("stale_total") or 0)
    if stale_total > 0:
        warnings.append(f"当前存在 {stale_total} 项非正常（stale/quarantined/missing）数据集")
    else:
        pass
    return warnings


def run_data_status(
    runtime: CliRuntime,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> ControlResult:
    """Fetch database generation, `as_of`, and freshness summary via `--db` or `--api`."""
    if api_client is not None:
        raw = api_client.get_json("/api/status")
        transport = "api"
    elif runtime.use_api():
        client = ApiClient(
            runtime.api_base_url(),
            write_token=runtime.resolve_write_token(),
        )
        raw = client.get_json("/api/status")
        transport = "api"
    else:
        if conn is None:
            raise data_or_sla_error(
                "内部状态异常：缺少只读数据库连接",
                code="missing_db_connection",
            )
        else:
            pass
        raw = status_screen.get_status(conn, now).model_dump()
        transport = "db"

    generation = int(raw["generation"])
    as_of = raw.get("as_of")
    freshness_payload = dict(raw["freshness"])
    data: dict[str, Any] = {
        "transport": transport,
        "generation": generation,
        "as_of": as_of,
        "cache_entries": int(raw.get("cache_entries", 0)),
        "cache_bytes": int(raw.get("cache_bytes", 0)),
        "freshness": freshness_payload,
    }
    return as_of, data, _status_warnings(as_of, freshness_payload), generation


def run_data_stale(
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> ControlResult:
    """Fetch full stale/quarantined/missing dataset list via `--db` or `--api`."""
    group_filter = _parse_group_filter(getattr(args, "group", None))
    if api_client is not None:
        raw = api_client.get_json("/api/status/stale")
        transport = "api"
    elif runtime.use_api():
        client = ApiClient(
            runtime.api_base_url(),
            write_token=runtime.resolve_write_token(),
        )
        raw = client.get_json("/api/status/stale")
        transport = "api"
    else:
        if conn is None:
            raise data_or_sla_error(
                "内部状态异常：缺少只读数据库连接",
                code="missing_db_connection",
            )
        else:
            pass
        raw = status_screen.get_status_stale(conn, now).model_dump()
        transport = "db"

    generation = int(raw["generation"])
    expected_session = raw.get("expected_session")
    all_items = list(raw.get("items") or [])
    unfiltered_total = int(raw.get("total", len(all_items)))
    if group_filter is not None:
        allowed = set(group_filter)
        filtered = [it for it in all_items if str(it.get("group")) in allowed]
    else:
        filtered = all_items

    warnings: list[str] = []
    if expected_session is None:
        warnings.append("无法确定预期交易日（expected_session 为空）")
    else:
        pass
    quarantined_n = sum(1 for it in filtered if it.get("state") == "quarantined")
    if quarantined_n > 0:
        warnings.append(f"存在 {quarantined_n} 项已隔离（quarantined）数据集")
    else:
        pass

    data: dict[str, Any] = {
        "transport": transport,
        "generation": generation,
        "expected_session": expected_session,
        "group_filter": group_filter,
        "total": len(filtered),
        "unfiltered_total": unfiltered_total,
        "items": filtered,
    }
    return expected_session, data, warnings, generation


def _audit_dividends_db(conn: sqlite3.Connection) -> tuple[dict[str, Any], list[str]]:
    """Read-only sanity audit of `dividends` and `dividend_coverage` tables."""
    warnings: list[str] = []
    errors: list[str] = []
    tables = {
        str(r[0])
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name IN ('dividends', 'dividend_coverage')"
        )
    }
    if "dividends" not in tables or "dividend_coverage" not in tables:
        missing = sorted({"dividends", "dividend_coverage"} - tables)
        errors.append(f"缺少分红事实或覆盖表：{', '.join(missing)}")
        return (
            {
                "checked": True,
                "sanity_ok": False,
                "coverage_symbols": 0,
                "dividend_rows": 0,
                "invalid_coverage_rows": 0,
                "orphan_dividend_rows": 0,
                "non_positive_rows": 0,
                "unmatched_ex_date_rows": 0,
                "errors": errors,
            },
            warnings,
        )
    else:
        pass

    cov_rows = list(
        conn.execute("SELECT symbol, synced_from, synced_to, source FROM dividend_coverage")
    )
    cov_by_sym: dict[str, tuple[str, str]] = {}
    invalid_cov = 0
    for r in cov_rows:
        sym = str(r["symbol"])
        s_from = r["synced_from"]
        s_to = r["synced_to"]
        if not _is_iso_day(s_from) or not _is_iso_day(s_to) or str(s_from) > str(s_to):
            invalid_cov += 1
            errors.append(f"dividend_coverage 区间非法：{sym} ({s_from}..{s_to})")
        else:
            cov_by_sym[sym] = (str(s_from), str(s_to))

    div_rows = list(conn.execute("SELECT symbol, ex_date, cash_amount FROM dividends"))
    non_positive = 0
    orphan_rows = 0
    for r in div_rows:
        sym = str(r["symbol"])
        ex_date = r["ex_date"]
        amt = r["cash_amount"]
        amt_ok = (
            isinstance(amt, (int, float))
            and not isinstance(amt, bool)
            and math.isfinite(float(amt))
            and float(amt) > 0.0
        )
        if not amt_ok:
            non_positive += 1
            errors.append(f"dividends 金额非法：{sym} {ex_date} cash_amount={amt!r}")
        else:
            pass
        if not _is_iso_day(ex_date):
            orphan_rows += 1
            errors.append(f"dividends 除息日格式非法：{sym} ex_date={ex_date!r}")
        else:
            span = cov_by_sym.get(sym)
            if span is None or str(ex_date) < span[0] or str(ex_date) > span[1]:
                orphan_rows += 1
                errors.append(
                    f"dividends 孤立或越界记录：{sym} {ex_date}（覆盖区间：{span or '无'}）"
                )
            else:
                pass

    unmatched_row = conn.execute(
        "SELECT COUNT(*) FROM dividends d "
        "LEFT JOIN daily_bars b ON b.symbol = d.symbol AND b.date = d.ex_date "
        "WHERE b.symbol IS NULL"
    ).fetchone()
    unmatched_count = int(unmatched_row[0]) if unmatched_row is not None else 0
    if unmatched_count > 0:
        warnings.append(
            f"存在 {unmatched_count} 条分红除息日在 daily_bars 中无对应日线"
            "（对应策略 total_return 核算将按协议 fail-closed）"
        )
    else:
        pass

    return (
        {
            "checked": True,
            "sanity_ok": len(errors) == 0,
            "coverage_symbols": len(cov_rows),
            "dividend_rows": len(div_rows),
            "invalid_coverage_rows": invalid_cov,
            "orphan_dividend_rows": orphan_rows,
            "non_positive_rows": non_positive,
            "unmatched_ex_date_rows": unmatched_count,
            "errors": errors[:50],
        },
        warnings,
    )


def _ledger_chain_head(
    conn: sqlite3.Connection, table_name: str
) -> tuple[int, int | None, str | None]:
    cnt_row = conn.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()
    count = int(cnt_row[0]) if cnt_row is not None else 0
    head = conn.execute(
        f"SELECT id, row_hash FROM {table_name} ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if head is None:
        return count, None, None
    else:
        return count, int(head["id"]), str(head["row_hash"])


def run_ledger_verify(
    runtime: CliRuntime,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> ControlResult:
    """Verify both 4-trigger SHA-256 trial ledgers and dividend coverage sanity.

    Exits with `EXIT_LEDGER_CORRUPT` (21) when either `event_trials` or `strategy_trials`
    chain/trigger verification fails, and `EXIT_DATA_OR_SLA_ERROR` (20) on dividend sanity errors.
    """
    _ = now
    warnings: list[str] = []

    if api_client is not None or runtime.use_api():
        client = (
            api_client
            if api_client is not None
            else ApiClient(
                runtime.api_base_url(),
                write_token=runtime.resolve_write_token(),
            )
        )
        ledger_resp: dict[str, Any] | None = None
        try:
            cand = client.get_json("/api/ledger/verify")
            if isinstance(cand, dict) and "event_trials" in cand and "strategy_trials" in cand:
                ledger_resp = cand
            else:
                ledger_resp = None
        except Exception:
            ledger_resp = None

        if ledger_resp is not None:
            event_section = dict(ledger_resp["event_trials"])
            strategy_section = dict(ledger_resp["strategy_trials"])
            div_section = dict(ledger_resp["dividends"])
            warnings.extend(list(ledger_resp.get("warnings") or []))
            as_of = ledger_resp.get("as_of")
            generation = int(ledger_resp["generation"])
            raw_uv = ledger_resp.get("db_user_version")
            schema_user_version = int(raw_uv) if raw_uv is not None else None
            transport = "api"
        else:
            ev_resp = client.get_json("/api/events/trials", params={"limit": 1})
            st_resp = client.get_json("/api/strategies/trials", params={"limit": 1})
            status_resp = client.get_json("/api/status")

            ev_trials = ev_resp.get("trials") or []
            st_trials = st_resp.get("trials") or []
            ev_head = ev_trials[0] if ev_trials else None
            st_head = st_trials[0] if st_trials else None
            ev_ok = bool(ev_resp.get("chain_valid", False))
            st_ok = bool(st_resp.get("chain_valid", False))
            ev_errors = list(ev_resp.get("chain_errors") or [])
            st_errors = list(st_resp.get("chain_errors") or [])

            event_section = {
                "valid": ev_ok,
                "status": "ok" if ev_ok else "corrupt",
                "count": None,
                "head_id": int(ev_head["id"]) if isinstance(ev_head, dict) else None,
                "head_hash": str(ev_head["row_hash"]) if isinstance(ev_head, dict) else None,
                "errors": ev_errors,
            }
            strategy_section = {
                "valid": st_ok,
                "status": "ok" if st_ok else "corrupt",
                "count": None,
                "head_id": int(st_head["id"]) if isinstance(st_head, dict) else None,
                "head_hash": str(st_head["row_hash"]) if isinstance(st_head, dict) else None,
                "errors": st_errors,
            }
            div_section = {
                "checked": False,
                "sanity_ok": True,
                "coverage_symbols": None,
                "dividend_rows": None,
                "invalid_coverage_rows": None,
                "orphan_dividend_rows": None,
                "non_positive_rows": None,
                "unmatched_ex_date_rows": None,
                "errors": [],
            }
            warnings.append(
                "经由 HTTP API 仅校验 event_trials 与 strategy_trials 哈希链；"
                "分红覆盖完整性审计请使用 --db 直接只读执行"
            )
            as_of = status_resp.get("as_of")
            generation = int(status_resp["generation"])
            schema_user_version = None
            transport = "api"
    else:
        if conn is None:
            raise data_or_sla_error(
                "内部状态异常：缺少只读数据库连接",
                code="missing_db_connection",
            )
        else:
            pass
        ev_ok, ev_errors = store.verify_event_trial_chain(conn)
        ev_count, ev_head_id, ev_head_hash = _ledger_chain_head(conn, "event_trials")
        st_ok, st_errors = store.verify_strategy_trial_chain(conn)
        st_count, st_head_id, st_head_hash = _ledger_chain_head(conn, "strategy_trials")
        div_section, div_warnings = _audit_dividends_db(conn)
        warnings.extend(div_warnings)

        uv_row = conn.execute("PRAGMA user_version").fetchone()
        schema_user_version = int(uv_row[0]) if uv_row is not None else None
        generation = store.read_generation(conn)
        latest = store.last_closes(conn, "SPY", n=1)
        as_of = latest[0][0] if latest else None
        transport = "db"

        event_section = {
            "valid": ev_ok,
            "status": "ok" if ev_ok else "corrupt",
            "count": ev_count,
            "head_id": ev_head_id,
            "head_hash": ev_head_hash,
            "errors": ev_errors,
        }
        strategy_section = {
            "valid": st_ok,
            "status": "ok" if st_ok else "corrupt",
            "count": st_count,
            "head_id": st_head_id,
            "head_hash": st_head_hash,
            "errors": st_errors,
        }

    chains_ok = bool(event_section["valid"] and strategy_section["valid"])
    div_ok = bool(div_section["sanity_ok"]) if div_section["checked"] else True
    all_valid = chains_ok and div_ok
    data: dict[str, Any] = {
        "transport": transport,
        "all_valid": all_valid,
        "status": "ok" if all_valid else "corrupt",
        "db_user_version": schema_user_version,
        "generation": generation,
        "event_trials": event_section,
        "strategy_trials": strategy_section,
        "dividends": div_section,
    }

    if not chains_ok:
        bad_parts: list[str] = []
        if not event_section["valid"]:
            bad_parts.append(f"event_trials({len(event_section['errors'])}项异常)")
        else:
            pass
        if not strategy_section["valid"]:
            bad_parts.append(f"strategy_trials({len(strategy_section['errors'])}项异常)")
        else:
            pass
        raise ledger_corrupt_error(
            f"不可篡改试验账本校验失败：{'、'.join(bad_parts)}",
            code="ledger_chain_corrupt",
            details=data,
        )
    else:
        pass

    if not div_ok:
        raise data_or_sla_error(
            f"分红覆盖账本完整性异常（{len(div_section['errors'])} 项）",
            code="dividend_coverage_sanity_failed",
            retryable=False,
            details=data,
        )
    else:
        pass

    return as_of, data, warnings, generation


def data_status_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    fr = d["freshness"]
    lines = markdown_header("数据状态与新鲜度摘要", payload)
    lines += [
        f"- 传输通道：`{d['transport']}` · Generation：`{d['generation']}`"
        f" · 预期交易日：`{text(fr['expected_session'])}`",
        f"- 异常数据集：{fr['stale_total']} 项"
        f"{'（预览已截断，运行 `tb data stale` 查看全部）' if fr['stale_truncated'] else ''}",
        "",
        "## 数据集分组新鲜度",
        "",
        *table(
            ["分组", "名称", "新鲜/总数", "状态", "含隔离"],
            [
                [
                    g["key"],
                    g["label"],
                    f"{g['fresh']}/{g['total']}",
                    g["state"],
                    "是" if g["has_quarantined"] else "否",
                ]
                for g in fr["groups"]
            ],
        ),
    ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def data_stale_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header("异常与滞后数据集明细", payload)
    gf = ", ".join(d["group_filter"]) if d["group_filter"] else "全部"
    lines += [
        f"- 传输通道：`{d['transport']}` · Generation：`{d['generation']}`"
        f" · 分组过滤：{gf} · 条目数：{d['total']} / {d['unfiltered_total']}",
        "",
    ]
    if d["items"]:
        lines += table(
            ["分组", "代码/键", "状态", "截至", "滞后/SLA", "来源", "最近错误"],
            [
                [
                    it["group"],
                    it["key"],
                    it["state"],
                    text(it["as_of"]),
                    f"{text(it['lag_sessions'])}/{it['sla_sessions']}",
                    it["source"],
                    text(it["last_error"]),
                ]
                for it in d["items"]
            ],
        )
    else:
        lines.append("全部数据集处于正常新鲜状态。")
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def ledger_verify_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    ev = d["event_trials"]
    st = d["strategy_trials"]
    div = d["dividends"]
    lines = markdown_header("不可篡改账本与分红覆盖核验", payload)
    lines += [
        f"- 传输通道：`{d['transport']}` · 总体状态：`{d['status']}`"
        f" · Generation：`{d['generation']}` · DB Schema：`{text(d['db_user_version'])}`",
        "",
        *table(
            ["账本", "状态", "行数", "Head ID", "Head Hash"],
            [
                [
                    "event_trials",
                    ev["status"],
                    text(ev["count"]),
                    text(ev["head_id"]),
                    text(ev["head_hash"])[:16] if ev["head_hash"] else "—",
                ],
                [
                    "strategy_trials",
                    st["status"],
                    text(st["count"]),
                    text(st["head_id"]),
                    text(st["head_hash"])[:16] if st["head_hash"] else "—",
                ],
            ],
        ),
        "",
        "## 分红覆盖完整性",
        "",
        f"- 已检查：{'是' if div['checked'] else '否（API 模式跳过）'} · "
        f"覆盖标的数：{text(div['coverage_symbols'])} · 分红行数：{text(div['dividend_rows'])} · "
        f"未匹配除息日：{text(div['unmatched_ex_date_rows'])}",
    ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"
