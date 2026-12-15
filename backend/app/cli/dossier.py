"""`tb valuation dossier {list|get|history|validate|verify-grounding}`: read-only dossier CLI."""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pydantic import ValidationError

from app.cli.envelope import markdown_header, markdown_warnings, num, table, text
from app.cli.errors import not_found_error
from app.cli.transport import ApiClient, CliRuntime, build_read_api_client, read_spec_text
from app.data import store
from app.screens.dossier import (
    DossierInput,
    DossierListResponse,
    DossierValidateResponse,
    DossierVersionsResponse,
    DossierViewResponse,
    read_dossier_list,
    read_dossier_versions,
    read_dossier_view,
    run_dossier_validate,
    run_dossier_verify_grounding,
)

Snapshot = tuple[str | None, dict[str, Any], list[str]]
GroundingResultTuple = tuple[str | None, dict[str, Any], list[str], int | None, bool]

FRESHNESS_LABELS = {
    "fresh": "新鲜",
    "review_due": "待复核",
    "stale": "过期",
}
TRIGGER_STATE_LABELS = {
    "fired": "已触发",
    "armed": "待命",
    "unknown": "未知",
    "review_due": "待复核",
    "manual": "人工",
}
TRIGGER_EFFECT_LABELS = {
    "rerate_up": "上修",
    "rerate_down": "下修",
    "invalidate": "失效",
}


def add_list_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--state",
        default=None,
        help="逗号分隔的状态过滤：fired / review_due / stale / fresh / unknown",
    )
    sub.add_argument(
        "--include-archived",
        action="store_true",
        help="包含已软归档的研究档案",
    )
    sub.add_argument(
        "--as-of",
        default=None,
        help="截断日期 YYYY-MM-DD（默认最新完整交易日）",
    )


def add_get_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("symbol", help="个股代码（如 STOCK_GROWTH）")
    sub.add_argument(
        "--version",
        type=int,
        default=None,
        help="读取指定历史版本号（省略则读取当前生效版本）",
    )
    sub.add_argument(
        "--include-archived",
        action="store_true",
        help="当前无生效版本时允许回退读取最新归档版本",
    )
    sub.add_argument(
        "--as-of",
        default=None,
        help="截断日期 YYYY-MM-DD（默认最新完整交易日）",
    )


def add_history_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("symbol", help="个股代码（如 STOCK_GROWTH）")


def add_validate_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--file",
        type=Path,
        required=True,
        help="待校验的 dossier/1 JSON 文件路径（纯无状态试算，绝不写库）",
    )
    sub.add_argument(
        "--as-of",
        default=None,
        help="截断日期 YYYY-MM-DD（默认最新完整交易日或当日）",
    )


def add_verify_grounding_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--file",
        type=Path,
        required=True,
        help="待核验的 dossier/1 JSON 文件路径（或 '-' 读 stdin；无状态核验，绝不写库）",
    )
    sub.add_argument(
        "--as-of",
        default=None,
        help="截断日期 YYYY-MM-DD（默认最新完整交易日）",
    )


def _api_client_for(runtime: CliRuntime, api_client: ApiClient | None = None) -> ApiClient:
    if api_client is not None:
        return api_client
    else:
        tok_headers = runtime.resolve_write_headers(privileged=False)
        return ApiClient(
            runtime.api_base_url(),
            agent_token=tok_headers.get("X-TB-Agent-Token"),
            human_token=tok_headers.get("X-TB-Human-Token"),
            write_token=tok_headers.get("X-TB-Write-Token"),
            actor=runtime.resolve_effective_actor(privileged=False),
            actor_id=runtime.actor.id,
        )


def load_dossier_input(path: Path | str) -> DossierInput:
    raw_text = read_spec_text(path, label="档案文件")
    try:
        raw = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"无法解析档案 JSON 文件 {path}：{exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("档案 JSON 顶层必须是对象")
    else:
        pass
    try:
        return DossierInput.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(p) for p in first.get("loc", ()))
        raise ValueError(f"档案结构校验失败（{loc}）：{first['msg']}") from exc


def list_dossiers_cmd(
    conn: sqlite3.Connection, args: argparse.Namespace, now: datetime
) -> Snapshot:
    res = read_dossier_list(
        conn,
        now,
        state=args.state,
        include_archived=bool(args.include_archived),
        as_of=args.as_of,
    )
    return res.as_of, res.model_dump(exclude={"as_of"}), []


def list_dossiers_api(
    runtime: CliRuntime,
    args: argparse.Namespace,
    *,
    api_client: ApiClient | None = None,
) -> Snapshot:
    params: dict[str, Any] = {}
    if args.state is not None:
        params["state"] = args.state
    else:
        pass
    if args.include_archived:
        params["include_archived"] = "true"
    else:
        pass
    if args.as_of is not None:
        params["as_of"] = args.as_of
    else:
        pass
    raw = build_read_api_client(runtime, api_client).get_json(
        "/api/valuation/dossiers", params=params or None
    )
    res = DossierListResponse.model_validate(raw)
    return res.as_of, res.model_dump(exclude={"as_of"}), []


def _strip_unset_tb_data_hash(payload: dict[str, Any]) -> dict[str, Any]:
    dos = payload.get("dossier")
    if isinstance(dos, dict) and dos.get("tb_data_hash") is None:
        dos.pop("tb_data_hash", None)
    else:
        pass
    return payload


def get_dossier_cmd(conn: sqlite3.Connection, args: argparse.Namespace, now: datetime) -> Snapshot:
    view = read_dossier_view(
        conn,
        args.symbol,
        now,
        version=args.version,
        include_archived=bool(args.include_archived),
        as_of=args.as_of,
    )
    if view is None:
        sym = args.symbol.strip().upper()
        if args.version is not None:
            raise not_found_error(
                f"未找到 {sym} v{args.version} 研究档案",
                code="dossier_not_found",
            )
        else:
            raise not_found_error(f"未找到 {sym} 的研究档案", code="dossier_not_found")
    else:
        return (
            view.live.as_of,
            _strip_unset_tb_data_hash(view.model_dump()),
            list(view.live.warnings),
        )


def get_dossier_api(
    runtime: CliRuntime,
    args: argparse.Namespace,
    *,
    api_client: ApiClient | None = None,
) -> Snapshot:
    sym = args.symbol.strip().upper()
    if not sym:
        raise ValueError("个股代码不能为空")
    else:
        pass
    encoded = quote(sym, safe="")
    params: dict[str, Any] = {}
    if args.as_of is not None:
        params["as_of"] = args.as_of
    else:
        pass
    if args.version is not None:
        path = f"/api/valuation/dossiers/{encoded}/versions/{args.version}"
    else:
        path = f"/api/valuation/dossiers/{encoded}"
        if args.include_archived:
            params["include_archived"] = "true"
        else:
            pass
    raw = build_read_api_client(runtime, api_client).get_json(path, params=params or None)
    view = DossierViewResponse.model_validate(raw)
    return (
        view.live.as_of,
        _strip_unset_tb_data_hash(view.model_dump()),
        list(view.live.warnings),
    )


def history_dossier_cmd(conn: sqlite3.Connection, args: argparse.Namespace) -> Snapshot:
    res = read_dossier_versions(conn, args.symbol)
    if res is None:
        raise not_found_error(
            f"未找到 {args.symbol.strip().upper()} 的研究档案历史版本",
            code="dossier_not_found",
        )
    else:
        return None, res.model_dump(), []


def history_dossier_api(
    runtime: CliRuntime,
    args: argparse.Namespace,
    *,
    api_client: ApiClient | None = None,
) -> Snapshot:
    sym = args.symbol.strip().upper()
    if not sym:
        raise ValueError("个股代码不能为空")
    else:
        pass
    encoded = quote(sym, safe="")
    raw = build_read_api_client(runtime, api_client).get_json(
        f"/api/valuation/dossiers/{encoded}/versions"
    )
    res = DossierVersionsResponse.model_validate(raw)
    return None, res.model_dump(), []


def validate_dossier_cmd(
    inp: DossierInput,
    conn: sqlite3.Connection | None,
    args: argparse.Namespace,
    now: datetime,
) -> Snapshot:
    res = run_dossier_validate(inp, conn=conn, now=now, as_of=args.as_of)
    return res.live.as_of, _strip_unset_tb_data_hash(res.model_dump()), list(res.live.warnings)


def validate_dossier_api(
    inp: DossierInput,
    runtime: CliRuntime,
    args: argparse.Namespace,
    *,
    api_client: ApiClient | None = None,
) -> Snapshot:
    params = {"as_of": args.as_of} if args.as_of else None
    raw = build_read_api_client(runtime, api_client).request_json(
        "POST",
        "/api/valuation/dossiers/validate",
        params=params,
        json_body=inp.model_dump(mode="json"),
    )
    res = DossierValidateResponse.model_validate(raw)
    return res.live.as_of, _strip_unset_tb_data_hash(res.model_dump()), list(res.live.warnings)


def verify_grounding_dossier_cmd(
    inp: DossierInput,
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> GroundingResultTuple:
    """Execute stateless `verify-grounding` over `--db` (read-only) or `--api`."""
    if api_client is not None or runtime.use_api():
        sym = inp.symbol.strip().upper()
        params = {"as_of": args.as_of} if args.as_of else None
        raw = _api_client_for(runtime, api_client).request_json(
            "POST",
            f"/api/valuation/dossiers/{sym}/verify-grounding",
            params=params,
            json_body=inp.model_dump(),
        )
        data = dict(raw) if isinstance(raw, dict) else {}
        grounded_ok = bool(data.get("ok", False))
        as_of_val = args.as_of or data.get("research_as_of")
        return (str(as_of_val) if as_of_val else None), data, [], None, grounded_ok
    else:
        res = run_dossier_verify_grounding(inp, conn=conn, now=now, as_of=args.as_of)
        warnings: list[str] = []
        if conn is None:
            warnings.append("未找到本地数据库，仅执行离线结构/证据/PIT 核验，跳过实时数值比对")
        else:
            pass
        db_gen = store.read_generation(conn) if conn is not None else None
        as_of_val = args.as_of or res.research_as_of
        return as_of_val, res.model_dump(), warnings, db_gen, res.ok


def list_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header("估值研究档案列表（只读）", payload)
    lines += [f"- 档案引擎版本：{d['dossier_version']}；条目数：{len(d['items'])}", ""]
    if d["items"]:
        headers = [
            "代码",
            "版本",
            "状态",
            "现价",
            "Base目标",
            "空间",
            "区间位置",
            "已触发",
            "新鲜度",
            "研究截止",
        ]
        rows = [
            [
                it["symbol"],
                f"v{it['version']}",
                it["status"],
                num(it["price"]),
                num(it["base_target"]),
                num(it["base_upside_pct"], 1, "%"),
                num(it["range_position_pct"], 1, "%"),
                str(it["fired_trigger_count"]),
                FRESHNESS_LABELS.get(it["freshness_state"], it["freshness_state"]),
                it["research_as_of"],
            ]
            for it in d["items"]
        ]
        lines += table(headers, rows)
    else:
        lines += ["暂无已发布研究档案"]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def _render_live_section(live: dict[str, Any]) -> list[str]:
    targets = live["targets"]
    pw = live["prob_weighted"]
    fresh = live["freshness"]
    lines = [
        "## 实时重算目标价",
        "",
        f"- 现价：{num(live['price'])}（as_of {text(live['as_of'])}）；"
        f"概率加权：{num(pw['target_price'])}（{num(pw['upside_pct'], 1, '%')}）；"
        f"Bear→Bull 位置：{num(live['range_position_pct'], 1, '%')}",
        f"- 新鲜度：{FRESHNESS_LABELS.get(fresh['state'], fresh['state'])}"
        f"（距研究 {fresh['days_since_research']} 天；"
        f"超复核期={'是' if fresh['review_overdue'] else '否'}；"
        f"期间财报={'是' if fresh['earnings_since_research'] else '否'}；"
        f"期间10-Q/10-K申报={'是' if fresh['filing_since_research'] else '否'}；"
        f"价格漂移={num(fresh['price_drift_pct'], 1, '%')}）",
        "",
    ]
    rows = [
        [
            case,
            num(targets[case]["target_price"]),
            num(targets[case]["upside_pct"], 1, "%"),
            num(targets[case]["declared_target"]),
            num(targets[case]["declared_mismatch_pct"], 2, "%"),
        ]
        for case in ("bear", "base", "bull")
    ]
    lines += table(["情景", "目标价", "隐含空间", "声明目标价", "偏差"], rows)
    lines += ["", "## 重定价 / 失效触发器", ""]
    t_rows = [
        [
            t["id"],
            TRIGGER_EFFECT_LABELS.get(t["effect"], t["effect"]),
            TRIGGER_STATE_LABELS.get(t["state"], t["state"]),
            t["label"],
            text(t["observed"]),
        ]
        for t in live["triggers"]
    ]
    lines += table(["ID", "影响", "状态", "条件", "实测值"], t_rows)
    return lines


def view_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    dos = d["dossier"]
    lines = markdown_header(f"估值研究档案 · {dos['symbol']} v{dos['version']}", payload)
    lines += [
        f"- 标题：{dos['title']}（来源：{dos['source_label']} · 状态：{dos['status']}）",
        f"- 研究截止：{dos['research_as_of']} · 复核截止：{dos['review_by']} · "
        f"方法：`{dos['valuation']['method']}`",
        "",
        "## 核心论点",
        "",
        dos["thesis"]["summary"],
        "",
        f"- 与共识分歧：{dos['thesis']['variant_perception']}",
        "",
    ]
    lines += _render_live_section(d["live"])
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def history_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header(f"估值研究档案版本历史 · {d['symbol']}", payload)
    rows = [
        [
            f"v{v['version']}",
            v["status"],
            v["research_as_of"],
            v["review_by"],
            v["published_at"][:19],
            num(v["price_at_publish"]),
            v["content_sha256"][:10],
        ]
        for v in d["versions"]
    ]
    lines += table(
        ["版本", "状态", "研究截止", "复核期", "发布时间", "发布时价", "SHA256"],
        rows,
    )
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def validate_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    dos = d["dossier"]
    lines = markdown_header(f"估值研究档案试算校验 · {dos['symbol']}", payload)
    lines += [
        f"- 校验通过：是（`{d['dossier_version']}` · "
        f"SHA256 `{d['content_sha256'][:12]}` · 未写库）",
        "",
    ]
    lines += _render_live_section(d["live"])
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def verify_grounding_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    ok_label = "通过（PASS）" if d.get("ok") else "未通过（FAIL）"
    data_hash = d.get("tb_data_hash")
    hash_label = f"`{str(data_hash)[:16]}...`" if data_hash else "—"
    lines = markdown_header(f"估值研究档案事实与 PIT 核验 · {d['symbol']}", payload)
    lines += [
        f"- 核验结论：{ok_label}",
        f"- 研究截止日：`{d['research_as_of']}` · 核对指标数：{d['checked_metrics']} · "
        f"事实快照哈希：{hash_label}",
        "",
    ]
    violations = d.get("violations") or []
    if violations:
        lines += ["## 违规明细", ""]
        rows = [
            [
                str(v["code"]),
                str(v["field"]),
                text(v.get("claimed")),
                text(v.get("observed")),
                str(v["message"]),
            ]
            for v in violations
        ]
        lines += table(["违规代码", "字段", "声明值", "权威值", "说明"], rows)
    else:
        lines += ["全部 PIT 截断、非空证据、null 防编造与数值容差核验均已通过（未写库）。"]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"
