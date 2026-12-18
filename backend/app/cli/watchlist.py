"""`tb watchlist sync-tv`: stdlib TradingView export parser & `plan+portfolio` watchlist sync."""

from __future__ import annotations

import argparse
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.actions import watchlist as watchlist_act
from app.cli.envelope import markdown_header, markdown_warnings, table
from app.cli.errors import data_or_sla_error, validation_error
from app.cli.transport import ApiClient, CliRuntime
from app.data import store

_TOKEN_SPLIT_RE = re.compile(r"[,;\s]+")


def parse_tradingview_text(text: str) -> list[str]:
    """Parse a TradingView TXT/CSV watchlist export into deduplicated clean ticker symbols.

    Strips `###SECTION` header lines/tokens and `EXCHANGE:` prefixes (e.g. `NASDAQ:NVDA -> NVDA`).
    """
    out: list[str] = []
    seen: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("###") or line.startswith("#"):
            continue
        else:
            pass
        for raw_tok in _TOKEN_SPLIT_RE.split(line):
            tok = raw_tok.strip().strip('"').strip("'")
            if not tok or tok.startswith("###") or tok.startswith("#"):
                continue
            else:
                pass
            if ":" in tok:
                _, tok = tok.rsplit(":", 1)
            else:
                pass
            sym = tok.strip().upper()
            if not sym:
                continue
            else:
                pass
            if not watchlist_act.SYMBOL.match(sym):
                raise ValueError(f"TradingView 文件包含无效代码：{raw_tok!r}")
            else:
                pass
            if sym not in seen:
                seen.add(sym)
                out.append(sym)
            else:
                pass
    return out


def parse_tradingview_file(path: str | Path) -> list[str]:
    """Read and parse a TradingView TXT/CSV watchlist file from disk."""
    target = Path(path)
    if not target.is_file():
        raise ValueError(f"文件不存在：{target}")
    else:
        pass
    try:
        raw_text = target.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(f"无法读取文件 {target}：{exc}") from exc
    return parse_tradingview_text(raw_text)


def add_sync_tv_subcommand(wl_actions: argparse._SubParsersAction, add_common) -> None:
    sub_sync = wl_actions.add_parser(
        "sync-tv",
        help="从 TradingView TXT/CSV 同步 plan/portfolio 观察池（portfolio 优先）",
        description="从 TradingView TXT/CSV 导出同步 plan 与 portfolio 观察池",
    )
    add_common(sub_sync)
    sub_sync.add_argument(
        "--plan",
        default=None,
        help="TradingView plan 观察列表导出的 TXT/CSV 文件路径",
    )
    sub_sync.add_argument(
        "--portfolio",
        default=None,
        help="TradingView portfolio 观察列表导出的 TXT/CSV 文件路径（优先级高于 --plan）",
    )
    sub_sync.add_argument(
        "--prune",
        action="store_true",
        help="移除未出现在本次 plan/portfolio 中的旧观察池标的（绝不删除指数行）",
    )


def run_sync_tv(
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> tuple[str | None, dict[str, Any], list[str], int | None, bool]:
    plan_file = getattr(args, "plan", None)
    portfolio_file = getattr(args, "portfolio", None)
    prune = bool(getattr(args, "prune", False))

    if not plan_file and not portfolio_file:
        raise validation_error(
            "参数无效：至少需要指定 --plan 或 --portfolio 之一",
            code="missing_watchlist_file",
        )
    else:
        pass

    try:
        raw_plan = parse_tradingview_file(plan_file) if plan_file else []
        raw_portfolio = parse_tradingview_file(portfolio_file) if portfolio_file else []
        req = watchlist_act.SyncWatchlistRequest(
            plan=raw_plan,
            portfolio=raw_portfolio,
            prune=prune,
        )
    except (ValueError, ValidationError) as exc:
        raise validation_error(f"解析 TradingView 观察列表失败：{exc}") from exc

    plan_resolved, port_resolved = watchlist_act.resolve_sync_precedence(req.plan, req.portfolio)

    if runtime.dry_run:
        gen = store.read_generation(conn) if conn is not None else None
        return (
            None,
            {
                "plan": plan_resolved,
                "portfolio": port_resolved,
                "added": [],
                "moved": [],
                "pruned": [],
                "generation": gen,
                "prune": prune,
                "dry_run": True,
            },
            ["dry-run 模式仅解析并预览，未写入观察池"],
            gen,
            False,
        )
    else:
        pass

    use_api = api_client is not None or runtime.use_api()
    if use_api:
        if api_client is not None:
            client = api_client
        else:
            tok_headers = runtime.resolve_write_headers(privileged=False)
            client = ApiClient(
                runtime.api_base_url(),
                agent_token=tok_headers.get("X-TB-Agent-Token"),
                human_token=tok_headers.get("X-TB-Human-Token"),
                write_token=tok_headers.get("X-TB-Write-Token"),
                actor=runtime.resolve_effective_actor(privileged=False),
                actor_id=runtime.actor.id,
            )
        res_dict = client.request_json(
            "PUT",
            "/api/watchlist/sync",
            json_body=req.model_dump(),
        )
        gen_val = res_dict.get("generation") if isinstance(res_dict, dict) else None
        return None, dict(res_dict), [], gen_val if isinstance(gen_val, int) else None, False
    else:
        if conn is None:
            raise data_or_sla_error("内部状态异常：缺少数据库连接", code="missing_db_connection")
        else:
            pass
        res_obj = watchlist_act.sync_watchlist(req, conn, now)
        data = res_obj.model_dump()
        return None, data, [], res_obj.generation, False


def sync_tv_markdown(payload: dict[str, Any]) -> str:
    data = payload["data"]
    lines = [
        *markdown_header("TradingView 观察池同步（portfolio > plan）", payload),
        f"- Portfolio：{len(data.get('portfolio', []))} 只 · Plan：{len(data.get('plan', []))} 只",
        f"- 新增：{len(data.get('added', []))} · 变更分组：{len(data.get('moved', []))} "
        f"· 清理：{len(data.get('pruned', []))} · Generation：`{data.get('generation')}`",
        "",
    ]
    rows = [
        ["portfolio", ", ".join(data.get("portfolio", [])) or "—"],
        ["plan", ", ".join(data.get("plan", [])) or "—"],
        ["added", ", ".join(data.get("added", [])) or "—"],
        ["moved", ", ".join(data.get("moved", [])) or "—"],
        ["pruned", ", ".join(data.get("pruned", [])) or "—"],
    ]
    lines.extend(table(["字段", "标的"], rows))
    lines.extend(markdown_warnings(payload.get("warnings", [])))
    return "\n".join(lines).rstrip() + "\n"
