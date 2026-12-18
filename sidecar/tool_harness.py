"""TB-as-Plugin Active Command Harness (Ring 0 Auto Tools + Ring 1 Confirm Proposals).

Orchestrates bounded OpenAI-compatible DeepSeek tool-calling over TradingBoard Core
(`sidecar/tb_client.py`) with 3-Ring permission enforcement (`BARE_IF_LIMIT = 0`):
- **Ring 0 (Auto-Execute)**: 10 read-only & stateless-compute tools (`tb_*`) executed
  autonomously during chat (max 4 rounds, max 8 tool calls total).
- **Ring 1 (1-Click Human Confirm Card)**: 9 mutating / research / notifier proposal tools
  (`propose_*`) that NEVER mutate state during chat. Instead they validate inputs, sanitize
  colloquial trigger notes so Core `_lint_trigger_note` never throws 422, compute human-readable
  diffs, persist an `ActionProposal` bound to a single-use `confirm_nonce`, and emit an SSE
  `action_proposal` event.
- **Dual-Stage Fast -> Deep Synthesis**: `fast_model` drives tool discovery & calling; when
  `mode == "deep"`, verified tool facts are handed to `deep_model` (`deepseek-reasoner`) for
  streamed chain-of-thought reasoning + final grounded response.
- **Ring 2 Physically Unreachable**: `TB_HUMAN_TOKEN`, OOS unsealing, promote/publish, shell,
  git, broker execution, and personal dollar files are blocked fail-closed.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import urllib.parse
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from sidecar import (
    action_store,
    context_pack,
    deepseek_client,
    holdings_overlay,
    notifier,
    research_analyst,
    tb_client,
)

MAX_TOOL_ROUNDS = 4
MAX_TOOL_CALLS = 8
MAX_HISTORY_MESSAGES = 12

VALID_TRIGGER_METRICS: frozenset[str] = frozenset(
    {
        "price",
        "pe_pct_5y",
        "ev_sales",
        "pb_now",
        "eps_rev_90d",
        "days_to_earnings",
        "ma200_pct",
        "dd_52w_pct",
        "ret_1d_pct",
    }
)
VALID_TRIGGER_OPS: frozenset[str] = frozenset({"lt", "le", "gt", "ge"})
VALID_COMBINER_WEIGHTINGS: frozenset[str] = frozenset({"equal_weight", "inverse_vol", "erc"})
COMBINER_WEIGHTING_ALIASES: Mapping[str, str] = {"inv_vol": "inverse_vol"}
VALID_COMBINER_REBALANCES: frozenset[str] = frozenset({"monthly", "weekly", "daily"})
VALID_PRESET_REBALANCES: frozenset[str] = frozenset({"monthly", "weekly"})
MIN_PRESET_COV_WINDOW = 60
MAX_PRESET_COV_WINDOW = 504
VALID_SCREENS: Mapping[str, str] = {
    "radar": "/api/screens/radar",
    "market": "/api/screens/market",
    "market_timeline": "/api/screens/market-timeline",
    "macro_charts": "/api/screens/macro-charts",
    "volatility": "/api/screens/volatility",
    "breadth": "/api/screens/breadth",
    "sectors": "/api/screens/sectors",
    "sector": "/api/screens/sector",
    "momentum": "/api/screens/momentum",
    "valuation": "/api/screens/valuation",
    "watchlist": "/api/screens/watchlist",
}

RING0_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "tb_get_screen",
        "tb_get_ticker_facts",
        "tb_list_triggers_and_watchlist",
        "tb_combine_strategies",
        "tb_get_strategy_or_event_detail",
        "tb_preview_monte_carlo",
        "tb_calc_valuation_scenarios",
        "tb_preview_strategy_backtest",
        "tb_get_news_and_inbox",
        "tb_get_playbooks_and_pending_dossiers",
    }
)

RING1_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "propose_watchlist_trigger",
        "propose_watchlist_sync",
        "propose_pin_combiner_preset",
        "propose_strategy_or_event_explore",
        "propose_save_monte_carlo",
        "propose_push_catalyst_note",
        "propose_run_equity_or_sector_research",
        "propose_decide_pending_dossier",
        "propose_send_digest_email",
    }
)

_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{0,23}$")
_OP_SYMBOLS: Mapping[str, str] = {"lt": "<", "le": "<=", "gt": ">", "ge": ">="}


def _fn_tool(
    name: str, description: str, properties: dict[str, Any], required: list[str]
) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


OPENAI_TOOLS: tuple[dict[str, Any], ...] = (
    # ---------------- Ring 0: Read-Only & Stateless Compute ----------------
    _fn_tool(
        "tb_get_screen",
        (
            "[Ring 0 只读] 读取 TradingBoard 核心屏幕数据"
            "（radar/market/volatility/breadth/sectors/valuation/watchlist/macro_charts/market_timeline）。"
        ),
        {
            "screen": {
                "type": "string",
                "enum": sorted(VALID_SCREENS.keys()),
            },
            "symbols": {"type": "array", "items": {"type": "string"}},
            "sector_key": {"type": "string"},
        },
        ["screen"],
    ),
    _fn_tool(
        "tb_get_ticker_facts",
        "[Ring 0 只读] 读取单个标的的速览（quick-fact）、估值事实、5Y 倍数历史与生效研究档案。",
        {
            "symbol": {"type": "string"},
            "include_history": {"type": "boolean"},
            "include_dossier": {"type": "boolean"},
        },
        ["symbol"],
    ),
    _fn_tool(
        "tb_list_triggers_and_watchlist",
        "[Ring 0 只读] 列出当前观察池触发器与自选名单。",
        {
            "symbol": {"type": "string"},
            "active_only": {"type": "boolean"},
        },
        [],
    ),
    _fn_tool(
        "tb_combine_strategies",
        (
            "[Ring 0 只读] 对 2..5 个策略进行因果多策略组合分析并读取当前钉选预设"
            "（支持 equal_weight/inverse_vol/erc）。"
        ),
        {
            "ids": {"type": "array", "items": {"type": "integer"}},
            "weighting": {"type": "string", "enum": sorted(VALID_COMBINER_WEIGHTINGS)},
            "rebalance": {"type": "string", "enum": sorted(VALID_COMBINER_REBALANCES)},
            "cov_window": {"type": "integer", "minimum": 20, "maximum": 504},
        },
        ["ids"],
    ),
    _fn_tool(
        "tb_get_strategy_or_event_detail",
        "[Ring 0 只读] 读取单个策略（严格 Dev 样本 tearsheet/signal）或单个风险事件详情与时间线。",
        {
            "kind": {"type": "string", "enum": ["strategy", "event"]},
            "item_id": {"type": "integer"},
            "include_tearsheet": {"type": "boolean"},
            "include_timeline": {"type": "boolean"},
        },
        ["kind", "item_id"],
    ),
    _fn_tool(
        "tb_preview_monte_carlo",
        "[Ring 0 只读] 无状态 <1s 交互式蒙特卡洛压力预览（严格 Dev 样本，不落库）。",
        {
            "strategy_id": {"type": "integer"},
            "method": {"type": "string", "enum": ["block_bootstrap", "regime_stress", "garch_fhs"]},
            "horizon_sessions": {"type": "integer"},
            "n_paths": {"type": "integer"},
            "vol_scale": {"type": "number"},
            "seed": {"type": "integer"},
        },
        ["strategy_id"],
    ),
    _fn_tool(
        "tb_calc_valuation_scenarios",
        "[Ring 0 只读] 调用核心确定性估值引擎计算 Bear/Base/Bull 目标价与敏感性矩阵。",
        {
            "method": {
                "type": "string",
                "enum": ["forward_pe", "ev_sales", "ev_ebitda", "pb", "faded_dcf"],
            },
            "symbol": {"type": "string"},
            "bear": {"type": "number"},
            "base": {"type": "number"},
            "bull": {"type": "number"},
            "price": {"type": "number"},
            "eps": {"type": "number"},
            "revenue": {"type": "number"},
            "ebitda": {"type": "number"},
            "book_value_per_share": {"type": "number"},
            "fcf": {"type": "number"},
            "net_debt": {"type": "number"},
            "shares": {"type": "number"},
            "discount_rate": {"type": "number"},
        },
        ["method", "bear", "base", "bull"],
    ),
    _fn_tool(
        "tb_preview_strategy_backtest",
        "[Ring 0 只读] 无状态 Dev-only 策略描述性回测预览（零 FDR 污染）。",
        {
            "spec": {"type": "object"},
            "as_of": {"type": "string"},
        },
        ["spec"],
    ),
    _fn_tool(
        "tb_get_news_and_inbox",
        "[Ring 0 只读] 获取 GrokBot 新闻催化（自动包裹防注入标签）及可选夜间研究收件箱。",
        {
            "scope": {"type": "string", "enum": ["macro", "sector", "ticker"]},
            "symbol": {"type": "string"},
            "pillar": {"type": "string", "enum": ["trend", "vol", "credit", "rates", "cross"]},
            "hours": {"type": "integer"},
            "min_importance": {"type": "integer"},
            "include_research_inbox": {"type": "boolean"},
        },
        [],
    ),
    _fn_tool(
        "tb_get_playbooks_and_pending_dossiers",
        "[Ring 0 只读] 读取行业研究框架（Sector Playbooks）、待审阅研究档案队列与增量重估触发器。",
        {
            "sector_key": {"type": "string"},
            "symbol": {"type": "string"},
            "include_triggers": {"type": "boolean"},
        },
        [],
    ),
    # ---------------- Ring 1: 1-Click Human Confirm Proposals ----------------
    _fn_tool(
        "propose_watchlist_trigger",
        (
            "[Ring 1 提案] 生成新增/修改/删除/批量创建观察池触发器的 1-Click 确认卡片"
            "（支持全部 9 项指标含 ma200_pct/dd_52w_pct/ret_1d_pct）。"
        ),
        {
            "action": {"type": "string", "enum": ["create", "patch", "delete", "batch"]},
            "symbol": {"type": "string"},
            "trigger_id": {"type": "integer"},
            "metric": {"type": "string", "enum": sorted(VALID_TRIGGER_METRICS)},
            "op": {"type": "string", "enum": sorted(VALID_TRIGGER_OPS)},
            "value": {"type": "number"},
            "note": {"type": "string"},
            "active": {"type": "boolean"},
            "items": {"type": "array", "items": {"type": "object"}},
        },
        ["action"],
    ),
    _fn_tool(
        "propose_watchlist_sync",
        "[Ring 1 提案] 先读取当前 plan/portfolio 名单计算精准 diff，生成同步自选池的确认卡片。",
        {
            "plan": {"type": "array", "items": {"type": "string"}},
            "portfolio": {"type": "array", "items": {"type": "string"}},
            "prune": {"type": "boolean"},
        },
        [],
    ),
    _fn_tool(
        "propose_pin_combiner_preset",
        (
            "[Ring 1 提案] 生成将多策略组合器配置钉选到 /radar 首页的确认卡片"
            "（权重 equal_weight/inverse_vol/erc，再平衡 monthly/weekly，cov_window 60..504）。"
        ),
        {
            "strategy_ids": {"type": "array", "items": {"type": "integer"}},
            "weighting": {"type": "string", "enum": sorted(VALID_COMBINER_WEIGHTINGS)},
            "rebalance": {"type": "string", "enum": sorted(VALID_PRESET_REBALANCES)},
            "cov_window": {
                "type": "integer",
                "minimum": MIN_PRESET_COV_WINDOW,
                "maximum": MAX_PRESET_COV_WINDOW,
            },
            "preset_key": {"type": "string"},
        },
        ["strategy_ids"],
    ),
    _fn_tool(
        "propose_strategy_or_event_explore",
        (
            "[Ring 1 提案] 生成创建/探索试验"
            "（严格 Dev explore，显式标注不可逆账本与 FDR 警告）或归档策略的确认卡片。"
        ),
        {
            "kind": {"type": "string", "enum": ["strategy", "event"]},
            "action": {"type": "string", "enum": ["explore", "create", "archive"]},
            "strategy_id": {"type": "integer"},
            "event_id": {"type": "integer"},
            "key": {"type": "string"},
            "hypothesis_family": {"type": "string"},
            "spec": {"type": "object"},
        },
        ["kind", "action"],
    ),
    _fn_tool(
        "propose_save_monte_carlo",
        (
            "[Ring 1 提案] 生成持久化保存 Dev-only 蒙特卡洛压力快照的确认卡片"
            "（n_paths <= 5000，超过 1000 自动走后台队列）。"
        ),
        {
            "strategy_id": {"type": "integer"},
            "event_id": {"type": "integer"},
            "method": {
                "type": "string",
                "enum": ["block_bootstrap", "cbb", "timing_jitter", "regime_stress", "garch_fhs"],
            },
            "scenario": {"type": "string"},
            "n_paths": {"type": "integer"},
            "horizon_sessions": {"type": "integer"},
            "vol_scale": {"type": "number"},
            "ruin_threshold_pct": {"type": "number"},
        },
        ["method"],
    ),
    _fn_tool(
        "propose_push_catalyst_note",
        "[Ring 1 提案] 生成推送结构化催化笔记至 /api/news/briefs 的确认卡片。",
        {
            "scope": {"type": "string", "enum": ["macro", "sector", "ticker"]},
            "symbol": {"type": "string"},
            "pillar": {"type": "string", "enum": ["trend", "vol", "credit", "rates", "cross"]},
            "catalyst_type": {
                "type": "string",
                "enum": [
                    "macro",
                    "policy",
                    "earnings",
                    "guidance",
                    "sector",
                    "geopolitics",
                    "risk",
                ],
            },
            "sentiment": {"type": "integer", "enum": [-1, 0, 1]},
            "importance": {"type": "integer"},
            "title": {"type": "string"},
            "summary": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "source_name": {"type": "string"},
            "source_url": {"type": "string"},
            "published_at": {"type": "string"},
        },
        ["scope", "catalyst_type", "sentiment", "importance", "title", "summary"],
    ),
    _fn_tool(
        "propose_run_equity_or_sector_research",
        (
            "[Ring 1 提案] 生成触发买方行业框架（Stage 1）、个股双代理研究（Stage 2）"
            "或增量重估（Stage 3）后台任务的确认卡片（仅写入 pending_review）。"
        ),
        {
            "research_kind": {
                "type": "string",
                "enum": ["ticker", "sector_playbook", "incremental_revaluation"],
            },
            "symbol": {"type": "string"},
            "sector_key": {"type": "string"},
            "basket_symbols": {"type": "array", "items": {"type": "string"}},
            "trigger_reason": {"type": "string"},
        },
        ["research_kind"],
    ),
    _fn_tool(
        "propose_decide_pending_dossier",
        "[Ring 1 提案] 生成对待审阅研究档案执行人工二次复核（approve/reject/ignore）的确认卡片。",
        {
            "symbol": {"type": "string"},
            "version": {"type": "integer"},
            "action": {"type": "string", "enum": ["approve", "reject", "ignore"]},
            "note": {"type": "string"},
        },
        ["symbol", "version", "action"],
    ),
    _fn_tool(
        "propose_send_digest_email",
        "[Ring 1 提案] 生成触发 SMTP/Gmail 晨报摘要或实时告警邮件推送的确认卡片。",
        {
            "mode": {"type": "string", "enum": ["morning", "alerts"]},
            "dry_run": {"type": "boolean"},
        },
        ["mode"],
    ),
)


def _validate_symbol(raw: Any, *, required: bool = True) -> str | None:
    if raw is None or not str(raw).strip():
        if required:
            raise ValueError("symbol is required")
        else:
            return None
    else:
        pass
    sym = str(raw).strip().upper()
    if _SYMBOL_RE.fullmatch(sym) is None:
        raise ValueError(f"Invalid symbol: {raw!r}")
    else:
        return sym


def _validate_positive_int(raw: Any, name: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"{name} must be a positive integer")
    else:
        pass
    iv = int(raw)
    if iv <= 0:
        raise ValueError(f"{name} must be > 0 (got {iv})")
    else:
        return iv


def _validate_finite_float(raw: Any, name: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    else:
        pass
    fv = float(raw)
    if not math.isfinite(fv):
        raise ValueError(f"{name} must be finite")
    else:
        return fv


def _normalize_combiner_weighting(raw: Any, *, strict: bool) -> str:
    cand = str(raw or "equal_weight").strip().lower()
    cand = COMBINER_WEIGHTING_ALIASES.get(cand, cand)
    if cand in VALID_COMBINER_WEIGHTINGS:
        return cand
    elif strict:
        raise ValueError(
            f"Unsupported weighting: {raw!r}; allowed: {sorted(VALID_COMBINER_WEIGHTINGS)}"
        )
    else:
        return "equal_weight"


def _safe_tool_error(exc: Exception) -> str:
    msg = str(exc).strip()
    cleaned = research_analyst.sanitize_research_text(msg, max_len=240)
    if not cleaned:
        return f"Tool execution error ({type(exc).__name__})"
    else:
        return cleaned


def _fmt_opt_num(val: Any, suffix: str = "", digits: int = 2) -> str:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return "缺失"
    else:
        fval = float(val)
        if not math.isfinite(fval):
            return "缺失"
        else:
            return f"{fval:.{digits}f}{suffix}"


def _build_ticker_rich_card(
    symbol: str,
    qf: Any,
    val_row: Mapping[str, Any],
    citation: str,
) -> dict[str, Any]:
    qf_d = qf if isinstance(qf, dict) else {}
    price = qf_d.get("price", val_row.get("price"))
    ret_1d = qf_d.get("ret_1d_pct")
    pe_5y = val_row.get("pe_5y") if isinstance(val_row.get("pe_5y"), Mapping) else {}
    metrics = [
        {"label": "最新价", "value": _fmt_opt_num(price, ""), "delta": _fmt_opt_num(ret_1d, "%")},
        {"label": "5Y PE 分位", "value": _fmt_opt_num(pe_5y.get("percentile_5y"), "%", digits=1)},
        {
            "label": "Forward PE",
            "value": _fmt_opt_num(val_row.get("forward_pe_fy1"), "x", digits=1),
        },
        {
            "label": "Rule of 40",
            "value": _fmt_opt_num(val_row.get("rule_of_40"), "", digits=1),
        },
    ]
    return {
        "card_id": f"card_ticker_{symbol}",
        "kind": "metric_grid",
        "title": f"{symbol} 确定性事实速览",
        "subtitle": str(qf_d.get("name") or val_row.get("name") or ""),
        "tone": "info",
        "symbol": symbol,
        "metrics": metrics,
        "citation": citation,
    }


def _execute_ring0_tool(
    name: str,
    args: Mapping[str, Any],
    *,
    client: tb_client.TradingBoardClient,
    inbox_reader: Callable[[int], dict[str, Any]] | None,
    citation: str,
) -> tuple[Any, str, dict[str, Any] | None]:
    """Execute an allowlisted Ring 0 tool -> `(payload_for_llm, summary, optional_rich_card)`."""
    if name == "tb_get_screen":
        screen = str(args.get("screen") or "radar").strip().lower()
        base_path = VALID_SCREENS.get(screen)
        if base_path is None:
            raise ValueError(f"Unsupported screen: {screen!r}")
        else:
            pass
        params: list[tuple[str, str]] = []
        raw_syms = args.get("symbols")
        if isinstance(raw_syms, list) and raw_syms:
            clean_syms = [
                s
                for s in (_validate_symbol(item, required=False) for item in raw_syms[:25])
                if s is not None
            ]
            if clean_syms:
                params.append(("symbols", ",".join(clean_syms)))
            else:
                pass
        else:
            pass
        if screen == "sector" and args.get("sector_key"):
            params.append(("symbol", str(args["sector_key"]).strip().upper()))
        else:
            pass
        full_path = f"{base_path}?{urllib.parse.urlencode(params)}" if params else base_path
        data = client.request_json("GET", full_path, ring=0)
        compacted = context_pack._compact_value(data)
        return compacted, f"已读取屏幕 {screen}", None

    elif name == "tb_get_ticker_facts":
        sym = _validate_symbol(args.get("symbol"), required=True)
        assert sym is not None
        qf = client.request_json(
            "GET", f"/api/screens/quick-fact/{urllib.parse.quote(sym, safe='')}", ring=0
        )
        val_raw = client.request_json(
            "GET", f"/api/screens/valuation?symbols={urllib.parse.quote(sym, safe='')}", ring=0
        )
        val_row = research_analyst._extract_valuation_row(val_raw, sym)
        bundle: dict[str, Any] = {
            "symbol": sym,
            "quick_fact": context_pack._compact_value(qf),
            "valuation": context_pack._compact_value(val_row),
        }
        if args.get("include_history"):
            try:
                hist = client.request_json(
                    "GET", f"/api/valuation/history/{urllib.parse.quote(sym, safe='')}", ring=0
                )
                bundle["history"] = context_pack._compact_value(hist)
            except tb_client.TradingBoardClientError:
                bundle["history"] = None
        else:
            pass
        if args.get("include_dossier", True):
            try:
                dossier = client.request_json(
                    "GET", f"/api/valuation/dossiers/{urllib.parse.quote(sym, safe='')}", ring=0
                )
                bundle["active_dossier"] = context_pack._compact_value(dossier)
            except tb_client.TradingBoardClientError:
                bundle["active_dossier"] = None
        else:
            pass
        card = _build_ticker_rich_card(sym, qf, val_row, citation)
        return bundle, f"已读取 {sym} 估值与速览事实", card

    elif name == "tb_list_triggers_and_watchlist":
        sym = _validate_symbol(args.get("symbol"), required=False)
        active_only = bool(args.get("active_only", True))
        qs_pairs: list[tuple[str, str]] = [("active_only", "true" if active_only else "false")]
        if sym is not None:
            qs_pairs.append(("symbol", sym))
        else:
            pass
        triggers_raw = client.request_json(
            "GET", f"/api/watchlist/triggers?{urllib.parse.urlencode(qs_pairs)}", ring=0
        )
        wl_raw = client.request_json("GET", "/api/screens/watchlist", ring=0)
        items = (
            triggers_raw.get("items")
            if isinstance(triggers_raw, dict) and isinstance(triggers_raw.get("items"), list)
            else []
        )
        card: dict[str, Any] | None = None
        if items:
            bullets = [
                f"#{t.get('id')} {t.get('symbol')} {t.get('metric')} "
                f"{_OP_SYMBOLS.get(str(t.get('op')), str(t.get('op')))} {t.get('value')} "
                f"{('· ' + str(t.get('note'))) if t.get('note') else ''}".strip()
                for t in items[:10]
                if isinstance(t, dict)
            ]
            card = {
                "card_id": f"card_triggers_{sym or 'all'}",
                "kind": "trigger_list",
                "title": f"{sym or '全部观察池'} 触发器列表（{len(items)} 条）",
                "tone": "info",
                "symbol": sym,
                "bullets": bullets,
                "citation": citation,
            }
        else:
            pass
        return (
            {
                "triggers": context_pack._compact_value(triggers_raw),
                "watchlist": context_pack._compact_value(wl_raw),
            },
            f"已读取 {len(items)} 条触发器与自选名单",
            card,
        )

    elif name == "tb_combine_strategies":
        raw_ids = args.get("ids")
        if not isinstance(raw_ids, list) or not (2 <= len(raw_ids) <= 5):
            raise ValueError("ids must contain 2..5 positive integer strategy IDs")
        else:
            pass
        ids_clean = [_validate_positive_int(x, "ids[]") for x in raw_ids]
        weighting = _normalize_combiner_weighting(args.get("weighting"), strict=False)
        rebalance = str(args.get("rebalance") or "monthly").strip().lower()
        if rebalance not in VALID_COMBINER_REBALANCES:
            rebalance = "monthly"
        else:
            pass
        raw_cw = args.get("cov_window")
        if raw_cw is None:
            cov_window = 126
        elif isinstance(raw_cw, bool):
            raise ValueError("cov_window must be an integer")
        else:
            cov_window = max(20, min(504, int(raw_cw)))
        qs = urllib.parse.urlencode(
            {
                "ids": ",".join(str(i) for i in ids_clean),
                "weighting": weighting,
                "rebalance": rebalance,
                "cov_window": cov_window,
            }
        )
        combined = client.request_json("GET", f"/api/strategies/combine?{qs}", ring=0)
        try:
            preset = client.request_json("GET", "/api/strategies/combine/preset", ring=0)
        except tb_client.TradingBoardClientError:
            preset = None
        comb_d = combined if isinstance(combined, dict) else {}
        stats = comb_d.get("portfolio_metrics") or comb_d.get("metrics") or {}
        stats_d = stats if isinstance(stats, Mapping) else {}
        card = {
            "card_id": f"card_combine_{'_'.join(str(i) for i in ids_clean)}",
            "kind": "metric_grid",
            "title": f"多策略组合分析（{len(ids_clean)} 策略 · {weighting}）",
            "tone": "violet",
            "metrics": [
                {"label": "组合夏普", "value": _fmt_opt_num(stats_d.get("sharpe"))},
                {"label": "最大回撤", "value": _fmt_opt_num(stats_d.get("max_dd_pct"), "%")},
                {"label": "年化收益", "value": _fmt_opt_num(stats_d.get("cagr_pct"), "%")},
                {"label": "权重方案", "value": weighting},
            ],
            "citation": citation,
        }
        return (
            {
                "combined": context_pack._compact_value(combined),
                "pinned_preset": context_pack._compact_value(preset),
            },
            f"已完成策略 {ids_clean} 组合分析（{weighting}）",
            card,
        )

    elif name == "tb_get_strategy_or_event_detail":
        kind = str(args.get("kind") or "strategy").strip().lower()
        item_id = _validate_positive_int(args.get("item_id"), "item_id")
        if kind == "strategy":
            detail = client.request_json("GET", f"/api/strategies/{item_id}", ring=0)
            out: dict[str, Any] = {"strategy": context_pack._compact_value(detail)}
            if args.get("include_tearsheet", True):
                try:
                    ts = client.request_json(
                        "GET", f"/api/strategies/{item_id}/tearsheet?split=dev_only", ring=0
                    )
                    out["tearsheet_dev"] = context_pack._compact_value(ts)
                except tb_client.TradingBoardClientError:
                    out["tearsheet_dev"] = None
            else:
                pass
            try:
                sig = client.request_json("GET", f"/api/strategies/{item_id}/signal", ring=0)
                out["signal"] = context_pack._compact_value(sig)
            except tb_client.TradingBoardClientError:
                out["signal"] = None
            return out, f"已读取策略 #{item_id}（Dev 样本）详情", None
        elif kind == "event":
            detail = client.request_json("GET", f"/api/events/{item_id}", ring=0)
            out_ev: dict[str, Any] = {"event": context_pack._compact_value(detail)}
            if args.get("include_timeline", True):
                try:
                    tl = client.request_json("GET", f"/api/events/{item_id}/timeline", ring=0)
                    out_ev["timeline"] = context_pack._compact_value(tl)
                except tb_client.TradingBoardClientError:
                    out_ev["timeline"] = None
            else:
                pass
            return out_ev, f"已读取事件 #{item_id} 详情与时间线", None
        else:
            raise ValueError(f"kind must be 'strategy' or 'event' (got {kind!r})")

    elif name == "tb_preview_monte_carlo":
        strategy_id = _validate_positive_int(args.get("strategy_id"), "strategy_id")
        method = str(args.get("method") or "block_bootstrap").strip().lower()
        if method not in ("block_bootstrap", "regime_stress", "garch_fhs"):
            method = "block_bootstrap"
        else:
            pass
        horizon = max(63, min(1260, int(args.get("horizon_sessions") or 252)))
        n_paths = max(200, min(2000, int(args.get("n_paths") or 1000)))
        vol_scale = max(0.5, min(2.5, float(args.get("vol_scale") or 1.0)))
        seed = max(1, min(999999, int(args.get("seed") or 42)))
        qs = urllib.parse.urlencode(
            {
                "strategy_id": strategy_id,
                "method": method,
                "horizon_sessions": horizon,
                "n_paths": n_paths,
                "vol_scale": vol_scale,
                "seed": seed,
            }
        )
        preview = client.request_json("GET", f"/api/math/monte-carlo/preview?{qs}", ring=0)
        prev_d = preview if isinstance(preview, dict) else {}
        rep = prev_d.get("report") if isinstance(prev_d.get("report"), Mapping) else prev_d
        mdd = (
            rep.get("max_drawdown_pct") if isinstance(rep.get("max_drawdown_pct"), Mapping) else {}
        )
        cagr = rep.get("cagr_pct") if isinstance(rep.get("cagr_pct"), Mapping) else {}
        card = {
            "card_id": f"card_mc_preview_{strategy_id}_{method}",
            "kind": "metric_grid",
            "title": f"策略 #{strategy_id} 蒙特卡洛预览（{method} · {n_paths} 路径）",
            "tone": "warn",
            "metrics": [
                {"label": "P50 年化", "value": _fmt_opt_num(cagr.get("p50"), "%")},
                {"label": "P95 回撤", "value": _fmt_opt_num(mdd.get("p95"), "%")},
                {"label": "波动缩放", "value": f"{vol_scale:.2f}x"},
                {"label": "样本拆分", "value": "dev_only"},
            ],
            "citation": citation,
        }
        return context_pack._compact_value(preview), f"已完成策略 #{strategy_id} MC 压力预览", card

    elif name == "tb_calc_valuation_scenarios":
        method = str(args.get("method") or "forward_pe").strip().lower()
        bear = _validate_finite_float(args.get("bear"), "bear")
        base = _validate_finite_float(args.get("base"), "base")
        bull = _validate_finite_float(args.get("bull"), "bull")
        req_body: dict[str, Any] = {
            "method": method,
            "bear": bear,
            "base": base,
            "bull": bull,
        }
        sym = _validate_symbol(args.get("symbol"), required=False)
        if sym is not None:
            req_body["symbol"] = sym
        else:
            pass
        for opt_k in (
            "price",
            "eps",
            "revenue",
            "ebitda",
            "book_value_per_share",
            "fcf",
            "net_debt",
            "shares",
            "discount_rate",
            "terminal_growth",
            "years",
            "as_of",
        ):
            if opt_k in args and args[opt_k] is not None:
                req_body[opt_k] = args[opt_k]
            else:
                pass
        calc = client.request_json("POST", "/api/valuation/calc", json_body=req_body, ring=0)
        targets = research_analyst._extract_calc_targets(calc)
        card = {
            "card_id": f"card_calc_{sym or 'custom'}",
            "kind": "metric_grid",
            "title": f"{sym or '标的'} 三情景估值测算（{method}）",
            "tone": "info",
            "symbol": sym,
            "metrics": [
                {"label": "Bear 目标价", "value": _fmt_opt_num(targets.get("bear"))},
                {"label": "Base 目标价", "value": _fmt_opt_num(targets.get("base"))},
                {"label": "Bull 目标价", "value": _fmt_opt_num(targets.get("bull"))},
            ],
            "citation": citation,
        }
        return context_pack._compact_value(calc), f"已完成 {sym or '目标'} 三情景确定性计算", card

    elif name == "tb_preview_strategy_backtest":
        spec = args.get("spec")
        if not isinstance(spec, Mapping):
            raise ValueError("spec object is required for tb_preview_strategy_backtest")
        else:
            pass
        body: dict[str, Any] = {"spec": dict(spec)}
        if args.get("as_of"):
            body["as_of"] = str(args["as_of"]).strip()
        else:
            pass
        res = client.request_json("POST", "/api/strategies/backtest", json_body=body, ring=0)
        return context_pack._compact_value(res), "已完成无状态 Dev-only 回测预览", None

    elif name == "tb_get_news_and_inbox":
        qs_pairs = []
        if args.get("scope"):
            qs_pairs.append(("scope", str(args["scope"]).strip().lower()))
        else:
            pass
        sym = _validate_symbol(args.get("symbol"), required=False)
        if sym is not None:
            qs_pairs.append(("symbol", sym))
        else:
            pass
        if args.get("pillar"):
            qs_pairs.append(("pillar", str(args["pillar"]).strip().lower()))
        else:
            pass
        hours = max(1, min(720, int(args.get("hours") or 72)))
        min_imp = max(1, min(3, int(args.get("min_importance") or 1)))
        qs_pairs.append(("hours", str(hours)))
        qs_pairs.append(("min_importance", str(min_imp)))
        news_raw = client.request_json(
            "GET", f"/api/news/briefs?{urllib.parse.urlencode(qs_pairs)}", ring=0
        )
        news_items = context_pack._normalize_news_items(news_raw)
        # Anti-prompt-injection: wrap all news payloads inside `<untrusted_news_data>`!
        untrusted_block = context_pack.wrap_untrusted_news_data(news_items)
        out_news: dict[str, Any] = {
            "count": len(news_items),
            "untrusted_news_data": untrusted_block,
        }
        if args.get("include_research_inbox") and inbox_reader is not None:
            out_news["research_inbox"] = context_pack._compact_value(inbox_reader(7))
        else:
            pass
        return out_news, f"已读取 {len(news_items)} 条外部催化（已防注入隔离）", None

    elif name == "tb_get_playbooks_and_pending_dossiers":
        sector_key = str(args.get("sector_key") or "").strip().upper()
        sym = _validate_symbol(args.get("symbol"), required=False)
        if sector_key:
            pb_path = f"/api/research/playbooks/{urllib.parse.quote(sector_key, safe='')}"
            try:
                playbooks = client.request_json("GET", pb_path, ring=0)
            except tb_client.TradingBoardClientError:
                playbooks = None
        else:
            playbooks = client.request_json("GET", "/api/research/playbooks", ring=0)
        pending_qs = f"?symbol={urllib.parse.quote(sym, safe='')}" if sym else ""
        pending = client.request_json("GET", f"/api/valuation/dossiers/pending{pending_qs}", ring=0)
        out_pb: dict[str, Any] = {
            "playbooks": context_pack._compact_value(playbooks),
            "pending_dossiers": context_pack._compact_value(pending),
        }
        if args.get("include_triggers"):
            out_pb["revaluation_triggers"] = research_analyst.detect_revaluation_triggers(
                client, symbols=[sym] if sym else None
            )
        else:
            pass
        pending_items = (
            pending.get("items")
            if isinstance(pending, dict) and isinstance(pending.get("items"), list)
            else []
        )
        card_pb: dict[str, Any] | None = None
        if pending_items:
            bullets: list[str] = []
            for it in pending_items[:8]:
                if not isinstance(it, dict):
                    continue
                else:
                    pass
                ds_obj = it.get("delta_summary")
                verdict_lbl = ds_obj.get("verdict", "new") if isinstance(ds_obj, dict) else "new"
                bullets.append(
                    f"{it.get('symbol')} v{it.get('version')}: "
                    f"Base={_fmt_opt_num(it.get('base_target'))} ({verdict_lbl})"
                )
            card_pb = {
                "card_id": f"card_pending_dossiers_{sym or 'all'}",
                "kind": "dossier_delta",
                "title": f"待人工二次审阅研究档案（{len(pending_items)} 份）",
                "tone": "violet",
                "symbol": sym,
                "bullets": bullets,
                "citation": citation,
            }
        else:
            pass
        return out_pb, f"已读取行业框架与 {len(pending_items)} 份待审阅档案", card_pb

    else:
        raise ValueError(f"Unknown Ring 0 tool: {name!r}")


def _propose_ring1_tool(
    name: str,
    args: Mapping[str, Any],
    *,
    client: tb_client.TradingBoardClient,
    store: action_store.ActionStore,
) -> action_store.ActionProposal:
    """Validate inputs, sanitize notes, compute exact diff, and store a Ring 1 proposal."""
    if name == "propose_watchlist_trigger":
        action = str(args.get("action") or "create").strip().lower()
        if action == "create":
            sym = _validate_symbol(args.get("symbol"), required=True)
            assert sym is not None
            metric = str(args.get("metric") or "").strip().lower()
            if metric not in VALID_TRIGGER_METRICS:
                raise ValueError(
                    f"Unsupported trigger metric {metric!r}; "
                    f"allowed: {sorted(VALID_TRIGGER_METRICS)}"
                )
            else:
                pass
            op = str(args.get("op") or "").strip().lower()
            if op not in VALID_TRIGGER_OPS:
                raise ValueError(f"Unsupported op {op!r}; allowed: {sorted(VALID_TRIGGER_OPS)}")
            else:
                pass
            val = _validate_finite_float(args.get("value"), "value")
            safe_note = research_analyst.sanitize_trigger_note(args.get("note") or "")
            body = {"symbol": sym, "metric": metric, "op": op, "value": val, "note": safe_note}
            op_sym = _OP_SYMBOLS[op]
            diff = [f"+ 新增触发器: {sym} {metric} {op_sym} {val}"]
            if safe_note:
                diff.append(f"+ 备注（已自动规范化）: {safe_note}")
            else:
                pass
            return store.create_proposal(
                tool_name=name,
                title=f"新增 {sym} 观察触发器",
                summary=f"{sym} {metric} {op_sym} {val}",
                diff_lines=diff,
                payload={"kind": "trigger_create", "body": body, "symbol": sym},
                invalidate_scopes=["watchlist_triggers", "watchlist", "radar", f"triggers:{sym}"],
            )

        elif action == "patch":
            tid = _validate_positive_int(args.get("trigger_id"), "trigger_id")
            patch_body: dict[str, Any] = {}
            diff_lines: list[str] = [f"~ 修改触发器 #{tid}:"]
            if args.get("op") is not None:
                op = str(args["op"]).strip().lower()
                if op not in VALID_TRIGGER_OPS:
                    raise ValueError(f"Unsupported op {op!r}")
                else:
                    patch_body["op"] = op
                    diff_lines.append(f"~ 条件运算符 -> {_OP_SYMBOLS[op]} ({op})")
            else:
                pass
            if args.get("value") is not None:
                val = _validate_finite_float(args["value"], "value")
                patch_body["value"] = val
                diff_lines.append(f"~ 阈值 -> {val}")
            else:
                pass
            if args.get("note") is not None:
                safe_note = research_analyst.sanitize_trigger_note(args["note"])
                patch_body["note"] = safe_note
                diff_lines.append(f"~ 备注 -> {safe_note}")
            else:
                pass
            if args.get("active") is not None:
                patch_body["active"] = bool(args["active"])
                diff_lines.append(f"~ 启用状态 -> {bool(args['active'])}")
            else:
                pass
            if not patch_body:
                raise ValueError("patch requires at least one of op/value/note/active")
            else:
                pass
            sym = _validate_symbol(args.get("symbol"), required=False)
            scopes = ["watchlist_triggers", "watchlist", "radar"]
            if sym:
                scopes.append(f"triggers:{sym}")
            else:
                pass
            return store.create_proposal(
                tool_name=name,
                title=f"更新触发器 #{tid}",
                summary=f"更新触发器 #{tid}（{', '.join(sorted(patch_body.keys()))}）",
                diff_lines=diff_lines,
                payload={"kind": "trigger_patch", "trigger_id": tid, "body": patch_body},
                invalidate_scopes=scopes,
            )

        elif action == "delete":
            tid = _validate_positive_int(args.get("trigger_id"), "trigger_id")
            sym = _validate_symbol(args.get("symbol"), required=False)
            scopes = ["watchlist_triggers", "watchlist", "radar"]
            if sym:
                scopes.append(f"triggers:{sym}")
            else:
                pass
            return store.create_proposal(
                tool_name=name,
                title=f"删除触发器 #{tid}",
                summary=f"移除观察池触发器 #{tid}",
                diff_lines=[f"- 删除触发器 #{tid}"],
                payload={"kind": "trigger_delete", "trigger_id": tid},
                invalidate_scopes=scopes,
            )

        elif action == "batch":
            raw_items = args.get("items")
            if not isinstance(raw_items, list) or not (1 <= len(raw_items) <= 30):
                raise ValueError("batch requires 1..30 trigger items")
            else:
                pass
            clean_items: list[dict[str, Any]] = []
            diff_lines = []
            scopes = ["watchlist_triggers", "watchlist", "radar"]
            for idx, raw_it in enumerate(raw_items):
                if not isinstance(raw_it, Mapping):
                    raise ValueError(f"items[{idx}] must be an object")
                else:
                    pass
                sym = _validate_symbol(raw_it.get("symbol"), required=True)
                assert sym is not None
                metric = str(raw_it.get("metric") or "").strip().lower()
                if metric not in VALID_TRIGGER_METRICS:
                    raise ValueError(f"items[{idx}].metric invalid: {metric!r}")
                else:
                    pass
                op = str(raw_it.get("op") or "").strip().lower()
                if op not in VALID_TRIGGER_OPS:
                    raise ValueError(f"items[{idx}].op invalid: {op!r}")
                else:
                    pass
                val = _validate_finite_float(raw_it.get("value"), f"items[{idx}].value")
                safe_note = research_analyst.sanitize_trigger_note(raw_it.get("note") or "")
                clean_items.append(
                    {"symbol": sym, "metric": metric, "op": op, "value": val, "note": safe_note}
                )
                diff_lines.append(
                    f"+ {sym} {metric} {_OP_SYMBOLS[op]} {val}"
                    + (f" ({safe_note})" if safe_note else "")
                )
                scopes.append(f"triggers:{sym}")
            return store.create_proposal(
                tool_name=name,
                title=f"批量新增 {len(clean_items)} 条观察触发器",
                summary=f"原子批量写入 {len(clean_items)} 条触发器规则",
                diff_lines=diff_lines,
                payload={"kind": "trigger_batch", "body": {"items": clean_items}},
                invalidate_scopes=scopes,
            )
        else:
            raise ValueError(f"Unsupported trigger action: {action!r}")

    elif name == "propose_watchlist_sync":
        # Read current plan/portfolio lists first to compute exact diff!
        cur_plan: list[str] = []
        cur_port: list[str] = []
        try:
            val_screen = client.request_json("GET", "/api/screens/valuation", ring=0)
            if isinstance(val_screen, dict) and isinstance(val_screen.get("rows"), list):
                for row in val_screen["rows"]:
                    if not isinstance(row, dict):
                        continue
                    else:
                        pass
                    s = str(row.get("symbol") or "").strip().upper()
                    b = str(row.get("list_bucket") or "").strip().lower()
                    if s and b == "portfolio" and s not in cur_port:
                        cur_port.append(s)
                    elif s and b == "plan" and s not in cur_plan:
                        cur_plan.append(s)
                    else:
                        pass
            else:
                pass
        except tb_client.TradingBoardClientError:
            pass

        def _norm_syms(raw_list: Any, fallback: list[str]) -> list[str]:
            if raw_list is None:
                return list(fallback)
            else:
                pass
            if not isinstance(raw_list, list):
                raise ValueError("plan and portfolio must be arrays of ticker symbols")
            else:
                pass
            out: list[str] = []
            for item in raw_list:
                s = _validate_symbol(item, required=False)
                if s is not None and s not in out:
                    out.append(s)
                else:
                    pass
            return out

        new_port = _norm_syms(args.get("portfolio"), cur_port)
        port_set = set(new_port)
        new_plan = [s for s in _norm_syms(args.get("plan"), cur_plan) if s not in port_set]
        prune = bool(args.get("prune", False))

        cur_all = set(cur_plan) | set(cur_port)
        new_all = set(new_plan) | set(new_port)
        added_port = [s for s in new_port if s not in cur_port]
        added_plan = [s for s in new_plan if s not in cur_plan]
        pruned_syms = sorted(cur_all - new_all) if prune else []

        diff_lines: list[str] = []
        if added_port:
            diff_lines.append(f"+ 加入 portfolio: {', '.join(added_port)}")
        else:
            pass
        if added_plan:
            diff_lines.append(f"+ 加入 plan: {', '.join(added_plan)}")
        else:
            pass
        if pruned_syms:
            diff_lines.append(f"- 清理移除 (prune=true): {', '.join(pruned_syms)}")
        else:
            pass
        if not diff_lines:
            diff_lines.append(
                f"~ 保持当前名单（portfolio={len(new_port)}, plan={len(new_plan)}, prune={prune}）"
            )
        else:
            pass
        return store.create_proposal(
            tool_name=name,
            title="同步自选观察池（plan / portfolio）",
            summary=f"portfolio={len(new_port)} 只, plan={len(new_plan)} 只, prune={prune}",
            diff_lines=diff_lines,
            payload={
                "kind": "watchlist_sync",
                "body": {"plan": new_plan, "portfolio": new_port, "prune": prune},
            },
            invalidate_scopes=["watchlist", "radar", "valuation"],
        )

    elif name == "propose_pin_combiner_preset":
        raw_ids = args.get("strategy_ids")
        if not isinstance(raw_ids, list) or not (2 <= len(raw_ids) <= 5):
            raise ValueError("strategy_ids must contain 2..5 integer strategy IDs")
        else:
            pass
        ids_clean = [_validate_positive_int(x, "strategy_ids[]") for x in raw_ids]
        weighting = _normalize_combiner_weighting(args.get("weighting"), strict=True)
        rebalance = str(args.get("rebalance") or "monthly").strip().lower()
        if rebalance not in VALID_PRESET_REBALANCES:
            raise ValueError(
                f"Unsupported rebalance: {rebalance!r}; allowed: {sorted(VALID_PRESET_REBALANCES)}"
            )
        else:
            pass
        raw_cw = args.get("cov_window")
        if raw_cw is None:
            cov_window = 126
        elif isinstance(raw_cw, bool):
            raise ValueError("cov_window must be an integer")
        else:
            cov_window = max(
                MIN_PRESET_COV_WINDOW,
                min(MAX_PRESET_COV_WINDOW, int(raw_cw)),
            )
        preset_key = str(args.get("preset_key") or "radar_default").strip() or "radar_default"
        body = {
            "preset_key": preset_key,
            "strategy_ids": ids_clean,
            "weighting": weighting,
            "rebalance": rebalance,
            "cov_window": cov_window,
            "actor": "agent",
        }
        return store.create_proposal(
            tool_name=name,
            title=f"钉选多策略组合预设（{preset_key}）",
            summary=f"策略 {ids_clean} · {weighting} · {rebalance} 再平衡",
            diff_lines=[
                f"~ 预设键: {preset_key}",
                f"~ 组合策略 IDs: {ids_clean}",
                f"~ 权重与再平衡: {weighting} / {rebalance} (cov_window={cov_window})",
            ],
            payload={"kind": "pin_combiner_preset", "body": body},
            invalidate_scopes=["pinned_preset", "combiner", "strategies", "radar"],
        )

    elif name == "propose_strategy_or_event_explore":
        kind = str(args.get("kind") or "strategy").strip().lower()
        action = str(args.get("action") or "explore").strip().lower()
        if kind not in ("strategy", "event"):
            raise ValueError(f"kind must be 'strategy' or 'event' (got {kind!r})")
        else:
            pass

        if action == "archive":
            if kind != "strategy":
                raise ValueError("Only strategies support archive via Sidecar")
            else:
                pass
            sid = _validate_positive_int(args.get("strategy_id"), "strategy_id")
            return store.create_proposal(
                tool_name=name,
                title=f"归档策略 #{sid}",
                summary=f"软归档非晋升策略 #{sid}（不可删除账本记录）",
                diff_lines=[f"~ POST /api/strategies/{sid}/archive"],
                payload={"kind": "strategy_archive", "strategy_id": sid},
                invalidate_scopes=["strategies", "radar"],
                ledger_warning="归档仅修改策略状态为 archived，不会删除历史哈希链试验记录。",
            )
        elif action == "create":
            spec = args.get("spec")
            if not isinstance(spec, Mapping):
                raise ValueError("spec object is required when action='create'")
            else:
                pass
            if kind == "strategy":
                key = str(args.get("key") or "").strip()
                if not key:
                    raise ValueError("key is required for strategy creation")
                else:
                    pass
                return store.create_proposal(
                    tool_name=name,
                    title=f"保存新策略草稿：{key}",
                    summary=f"创建策略草稿 {key}（status=draft）",
                    diff_lines=[f"+ POST /api/strategies (key={key})"],
                    payload={
                        "kind": "strategy_create",
                        "body": {"key": key, "spec": dict(spec)},
                    },
                    invalidate_scopes=["strategies", "radar"],
                )
            else:
                return store.create_proposal(
                    tool_name=name,
                    title=f"保存新事件草稿：{spec.get('key', 'event')}",
                    summary=f"创建事件草稿 {spec.get('key', '')}",
                    diff_lines=[f"+ POST /api/events (key={spec.get('key', '')})"],
                    payload={"kind": "event_create", "body": dict(spec)},
                    invalidate_scopes=["events", "radar"],
                )
        elif action == "explore":
            ledger_warning = (
                "⚠️ 不可逆账本提醒：运行 explore 试验将写入不可篡改的 SHA-256 哈希链账本"
                "并计入多假设检验 FDR 分母（严格限定 Dev 样本，不消耗 OOS 偷看配额）。"
            )
            if kind == "strategy":
                sid = (
                    _validate_positive_int(args.get("strategy_id"), "strategy_id")
                    if args.get("strategy_id") is not None
                    else None
                )
                spec = dict(args["spec"]) if isinstance(args.get("spec"), Mapping) else None
                if sid is None and spec is None:
                    raise ValueError("strategy explore requires strategy_id or spec")
                else:
                    pass
                body_st: dict[str, Any] = {"mode": "explore", "actor": "agent"}
                if sid is not None:
                    body_st["strategy_id"] = sid
                else:
                    pass
                if spec is not None:
                    body_st["spec"] = spec
                else:
                    pass
                return store.create_proposal(
                    tool_name=name,
                    title=f"运行策略 Dev Explore 试验（#{sid or 'draft'}）",
                    summary="写入 strategy_trials 账本并计算 Dev 指标与 FDR q 值（后台队列执行）",
                    diff_lines=[
                        f"+ POST /api/strategies/trials (mode=explore, strategy_id={sid})",
                        "! 严格 Dev-only，零 OOS 解封",
                    ],
                    payload={"kind": "strategy_explore", "body": body_st},
                    invalidate_scopes=["strategies", "radar"],
                    ledger_warning=ledger_warning,
                )
            else:
                eid = (
                    _validate_positive_int(args.get("event_id"), "event_id")
                    if args.get("event_id") is not None
                    else None
                )
                spec = dict(args["spec"]) if isinstance(args.get("spec"), Mapping) else None
                fam = str(args.get("hypothesis_family") or "custom").strip() or "custom"
                if eid is None and spec is None:
                    raise ValueError("event explore requires event_id or spec")
                else:
                    pass
                body_ev: dict[str, Any] = {
                    "hypothesis_family": fam,
                    "mode": "explore",
                    "actor": "agent",
                }
                if eid is not None:
                    body_ev["event_id"] = eid
                else:
                    pass
                if spec is not None:
                    body_ev["spec"] = spec
                else:
                    pass
                return store.create_proposal(
                    tool_name=name,
                    title=f"运行事件 Dev Explore 试验（#{eid or 'draft'}）",
                    summary=f"写入 event_trials 账本（family={fam}，后台队列执行）",
                    diff_lines=[
                        f"+ POST /api/events/trials (mode=explore, event_id={eid}, family={fam})",
                        "! 严格 Dev-only，零 OOS 解封",
                    ],
                    payload={"kind": "event_explore", "body": body_ev},
                    invalidate_scopes=["events", "radar"],
                    ledger_warning=ledger_warning,
                )
        else:
            raise ValueError(f"Unsupported action {action!r} (allowed: explore/create/archive)")

    elif name == "propose_save_monte_carlo":
        sid = (
            _validate_positive_int(args.get("strategy_id"), "strategy_id")
            if args.get("strategy_id") is not None
            else None
        )
        eid = (
            _validate_positive_int(args.get("event_id"), "event_id")
            if args.get("event_id") is not None
            else None
        )
        if sid is None and eid is None:
            raise ValueError("propose_save_monte_carlo requires strategy_id or event_id")
        else:
            pass
        method = str(args.get("method") or "block_bootstrap").strip().lower()
        n_paths = int(args.get("n_paths") or 2000)
        if n_paths < 50 or n_paths > tb_client.MAX_SIMULATION_PATHS:
            raise ValueError(f"n_paths must be in 50..{tb_client.MAX_SIMULATION_PATHS}")
        else:
            pass
        body_mc: dict[str, Any] = {
            "method": method,
            "n_paths": n_paths,
            "split": "dev_only",
            "save": True,
            "actor": "agent",
        }
        if sid is not None:
            body_mc["strategy_id"] = sid
        else:
            pass
        if eid is not None:
            body_mc["event_id"] = eid
        else:
            pass
        for opt_k in ("scenario", "horizon_sessions", "vol_scale", "ruin_threshold_pct"):
            if args.get(opt_k) is not None:
                body_mc[opt_k] = args[opt_k]
            else:
                pass
        async_hint = "（将进入后台 1-slot 队列执行）" if n_paths > 1000 else "（同步快速执行）"
        return store.create_proposal(
            tool_name=name,
            title=f"持久化保存蒙特卡洛压力快照（{method}）",
            summary=f"目标 #{sid or eid} · {n_paths} 路径 · dev_only {async_hint}",
            diff_lines=[
                f"+ POST /api/simulations (method={method}, n_paths={n_paths}, "
                "split=dev_only, save=true)",
            ],
            payload={"kind": "save_monte_carlo", "body": body_mc, "async": n_paths > 1000},
            invalidate_scopes=["simulations", "strategies"],
        )

    elif name == "propose_push_catalyst_note":
        scope = str(args.get("scope") or "macro").strip().lower()
        if scope not in ("macro", "sector", "ticker"):
            raise ValueError(f"Invalid scope: {scope!r}")
        else:
            pass
        sym = _validate_symbol(args.get("symbol"), required=(scope in ("sector", "ticker")))
        cat_type = str(args.get("catalyst_type") or "macro").strip().lower()
        sentiment = int(args.get("sentiment") or 0)
        if sentiment not in (-1, 0, 1):
            raise ValueError("sentiment must be -1, 0, or 1")
        else:
            pass
        importance = max(1, min(3, int(args.get("importance") or 2)))
        title = research_analyst.sanitize_research_text(
            args.get("title") or "", strict_action_words=True, max_len=190
        )
        summary = research_analyst.sanitize_research_text(
            args.get("summary") or "", strict_action_words=True, max_len=580
        )
        if not title or not summary:
            raise ValueError("title and summary are required")
        else:
            pass
        pub_at = str(
            args.get("published_at")
            or datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        )
        raw_tags = args.get("tags") if isinstance(args.get("tags"), list) else []
        clean_tags = [
            research_analyst.sanitize_research_text(t, strict_action_words=True, max_len=36)
            for t in raw_tags[:10]
            if research_analyst.sanitize_research_text(t, strict_action_words=True, max_len=36)
        ]
        src_url_raw = args.get("source_url")
        src_url = (
            str(src_url_raw).strip()
            if isinstance(src_url_raw, str)
            and str(src_url_raw).strip().lower().startswith("https://")
            else None
        )
        brief_obj: dict[str, Any] = {
            "scope": scope,
            "symbol": sym,
            "pillar": args.get("pillar"),
            "catalyst_type": cat_type,
            "sentiment": sentiment,
            "importance": importance,
            "title": title,
            "summary": summary,
            "tags": clean_tags,
            "source_name": research_analyst.sanitize_research_text(
                args.get("source_name") or "sidecar-analyst", max_len=60
            )
            or "sidecar-analyst",
            "source_url": src_url,
            "published_at": pub_at,
        }
        scopes = ["news", "radar"]
        if sym:
            scopes.append(f"quick_fact:{sym}")
        else:
            pass
        return store.create_proposal(
            tool_name=name,
            title=f"推送 {importance}★ 催化笔记（{sym or scope}）",
            summary=title,
            diff_lines=[
                f"+ POST /api/news/briefs [{scope}/{sym or 'ALL'}] ★{importance}",
                f"+ 标题: {title}",
                f"+ 摘要: {summary[:160]}",
            ],
            payload={"kind": "push_catalyst_note", "body": {"briefs": [brief_obj]}},
            invalidate_scopes=scopes,
        )

    elif name == "propose_run_equity_or_sector_research":
        rkind = str(args.get("research_kind") or "ticker").strip().lower()
        if rkind == "sector_playbook":
            skey = str(args.get("sector_key") or "").strip().upper()
            if not skey:
                raise ValueError("sector_key is required for sector_playbook research")
            else:
                pass
            b_syms = (
                [str(x).strip().upper() for x in args["basket_symbols"] if str(x).strip()]
                if isinstance(args.get("basket_symbols"), list)
                else None
            )
            return store.create_proposal(
                tool_name=name,
                title=f"启动买方行业框架研究：{skey}",
                summary=(
                    f"Stage 1 行业研究流水线 -> 生成 {skey} Sector Playbook"
                    "（仅写入 pending_review）"
                ),
                diff_lines=[
                    f"+ 后台队列执行 build_sector_playbook({skey})",
                    "+ 提交 PUT /api/research/playbooks/{sector_key} (status=pending_review)",
                ],
                payload={
                    "kind": "research_sector_playbook",
                    "sector_key": skey,
                    "basket_symbols": b_syms,
                },
                invalidate_scopes=["sector_playbooks", "radar"],
            )
        elif rkind in ("ticker", "incremental_revaluation"):
            sym = _validate_symbol(args.get("symbol"), required=True)
            assert sym is not None
            skey = str(args.get("sector_key") or "").strip().upper() or None
            reason = research_analyst.sanitize_research_text(
                args.get("trigger_reason") or "copilot_requested_research",
                strict_action_words=True,
                max_len=240,
            )
            label = (
                "增量重估（Stage 3 Delta）"
                if rkind == "incremental_revaluation"
                else "买方深度研究（Stage 2）"
            )
            return store.create_proposal(
                tool_name=name,
                title=f"启动 {sym} {label}",
                summary=(
                    "Analyst + 独立 Bear-Stress Critic + 零幻觉核验 -> "
                    "写入 pending_review（绝不覆盖 active）"
                ),
                diff_lines=[
                    f"+ 后台 1-slot 队列执行 {rkind}({sym})",
                    "+ 核心引擎重算 Bear/Base/Bull + verify-grounding 强校验",
                    f"+ 提交 PUT /api/valuation/dossiers/{sym}?submit_as_pending=true",
                ],
                payload={
                    "kind": f"research_{rkind}",
                    "symbol": sym,
                    "sector_key": skey,
                    "trigger_reason": reason,
                },
                invalidate_scopes=["dossiers_pending", "dossier", "radar", f"dossier:{sym}"],
            )
        else:
            raise ValueError(f"Unsupported research_kind: {rkind!r}")

    elif name == "propose_decide_pending_dossier":
        sym = _validate_symbol(args.get("symbol"), required=True)
        assert sym is not None
        ver = _validate_positive_int(args.get("version"), "version")
        act = str(args.get("action") or "").strip().lower()
        if act not in ("approve", "reject", "ignore"):
            raise ValueError("action must be approve, reject, or ignore")
        else:
            pass
        note = research_analyst.sanitize_research_text(
            args.get("note") or "", strict_action_words=True, max_len=400
        )
        body_dec: dict[str, Any] = {"version": ver, "action": act}
        if note:
            body_dec["note"] = note
        else:
            pass
        act_zh = {"approve": "批准生效", "reject": "驳回", "ignore": "忽略"}[act]
        return store.create_proposal(
            tool_name=name,
            title=f"{act_zh} {sym} v{ver} 待审阅档案",
            summary=f"人工二次复核决策：{sym} v{ver} -> {act}",
            diff_lines=[
                f"~ POST /api/valuation/dossiers/{sym}/decide (version={ver}, action={act})",
            ]
            + ([f"~ 复核备注: {note}"] if note else []),
            payload={"kind": "decide_pending_dossier", "symbol": sym, "body": body_dec},
            invalidate_scopes=[
                "dossiers_pending",
                "dossier",
                "valuation",
                "radar",
                f"dossier:{sym}",
            ],
        )

    elif name == "propose_send_digest_email":
        mode = str(args.get("mode") or "morning").strip().lower()
        if mode not in ("morning", "alerts"):
            raise ValueError("mode must be 'morning' or 'alerts'")
        else:
            pass
        dry_run = bool(args.get("dry_run", False))
        mode_zh = "盘前晨报摘要" if mode == "morning" else "实时告警推送"
        return store.create_proposal(
            tool_name=name,
            title=f"发送 {mode_zh} 邮件" + ("（Dry-Run 预览）" if dry_run else ""),
            summary=f"调用开源 SMTP/Gmail 推送器（mode={mode}, dry_run={dry_run}，含隐私墙拦截）",
            diff_lines=[
                f"+ sidecar.notifier.run_notifier(mode={mode!r}, dry_run={dry_run})",
                "+ 出站邮件强制过零美元/零账号/零路径隐私墙",
            ],
            payload={"kind": "send_digest_email", "mode": mode, "dry_run": dry_run},
            invalidate_scopes=["morning_brief"],
        )

    else:
        raise ValueError(f"Unknown Ring 1 proposal tool: {name!r}")


def _extract_generation(result: Any, client: tb_client.TradingBoardClient) -> int | None:
    if isinstance(result, dict):
        raw_g = result.get("generation", result.get("new_generation"))
        if isinstance(raw_g, int) and not isinstance(raw_g, bool):
            return raw_g
        else:
            pass
    else:
        pass
    try:
        st = client.request_json("GET", "/api/status", ring=0)
        gen, _ = context_pack._extract_generation_and_as_of(st)
        return gen
    except (tb_client.TradingBoardClientError, context_pack.SidecarIsolationError):
        return None


def execute_confirmed_proposal(
    proposal: action_store.ActionProposal,
    *,
    client: tb_client.TradingBoardClient,
    ds_client: deepseek_client.DeepSeekClient,
    job_queue: action_store.SingleSlotJobQueue,
    notifier_fn: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute a human-confirmed Ring 1 `ActionProposal` (sync or via 1-slot job queue)."""
    p = proposal.payload
    kind = str(p.get("kind") or "")
    scopes = list(proposal.invalidate_scopes)

    if kind == "trigger_create":
        res = client.request_json("POST", "/api/watchlist/triggers", json_body=p["body"], ring=1)
        return {
            "ok": True,
            "result": res,
            "new_generation": _extract_generation(res, client),
            "invalidate_scopes": scopes,
            "job_id": None,
        }

    elif kind == "trigger_patch":
        tid = int(p["trigger_id"])
        res = client.request_json(
            "PATCH", f"/api/watchlist/triggers/{tid}", json_body=p["body"], ring=1
        )
        return {
            "ok": True,
            "result": res,
            "new_generation": _extract_generation(res, client),
            "invalidate_scopes": scopes,
            "job_id": None,
        }

    elif kind == "trigger_delete":
        tid = int(p["trigger_id"])
        res = client.request_json("DELETE", f"/api/watchlist/triggers/{tid}", ring=1)
        return {
            "ok": True,
            "result": res,
            "new_generation": _extract_generation(res, client),
            "invalidate_scopes": scopes,
            "job_id": None,
        }

    elif kind == "trigger_batch":
        res = client.request_json(
            "POST", "/api/watchlist/triggers/batch", json_body=p["body"], ring=1
        )
        return {
            "ok": True,
            "result": res,
            "new_generation": _extract_generation(res, client),
            "invalidate_scopes": scopes,
            "job_id": None,
        }

    elif kind == "watchlist_sync":
        res = client.request_json("PUT", "/api/watchlist/sync", json_body=p["body"], ring=1)
        return {
            "ok": True,
            "result": res,
            "new_generation": _extract_generation(res, client),
            "invalidate_scopes": scopes,
            "job_id": None,
        }

    elif kind == "pin_combiner_preset":
        res = client.request_json(
            "PUT", "/api/strategies/combine/preset", json_body=p["body"], ring=1
        )
        return {
            "ok": True,
            "result": res,
            "new_generation": _extract_generation(res, client),
            "invalidate_scopes": scopes,
            "job_id": None,
        }

    elif kind == "strategy_create":
        res = client.request_json("POST", "/api/strategies", json_body=p["body"], ring=1)
        return {
            "ok": True,
            "result": res,
            "new_generation": _extract_generation(res, client),
            "invalidate_scopes": scopes,
            "job_id": None,
        }

    elif kind == "strategy_archive":
        sid = int(p["strategy_id"])
        res = client.request_json("POST", f"/api/strategies/{sid}/archive", ring=1)
        return {
            "ok": True,
            "result": res,
            "new_generation": _extract_generation(res, client),
            "invalidate_scopes": scopes,
            "job_id": None,
        }

    elif kind == "event_create":
        res = client.request_json("POST", "/api/events", json_body=p["body"], ring=1)
        return {
            "ok": True,
            "result": res,
            "new_generation": _extract_generation(res, client),
            "invalidate_scopes": scopes,
            "job_id": None,
        }

    elif kind in ("strategy_explore", "event_explore"):
        target_path = (
            "/api/strategies/trials" if kind == "strategy_explore" else "/api/events/trials"
        )
        body = dict(p["body"])

        def _run_explore(progress: action_store.JobProgressCallback) -> dict[str, Any]:
            progress(20, "running_explore_trial", "正在核心引擎执行 Dev-only 试验并写入账本")
            res_exp = client.request_json(
                "POST", target_path, json_body=body, ring=1, timeout=120.0
            )
            gen = _extract_generation(res_exp, client)
            progress(100, "done", "Dev Explore 试验已完成并写入账本")
            return {
                "trial_result": res_exp,
                "generation": gen,
                "invalidate_scopes": scopes,
            }

        job = job_queue.submit_job(
            tool_name=proposal.tool_name,
            fn=_run_explore,
            invalidate_scopes=scopes,
            initial_stage="queued",
            summary=proposal.summary,
        )
        return {
            "ok": True,
            "result": {"queued": True, "job_id": job.job_id},
            "new_generation": None,
            "invalidate_scopes": scopes,
            "job_id": job.job_id,
        }

    elif kind == "save_monte_carlo":
        body_mc = dict(p["body"])
        if p.get("async"):

            def _run_mc(progress: action_store.JobProgressCallback) -> dict[str, Any]:
                progress(20, "running_monte_carlo", "正在运行蒙特卡洛压力仿真并保存快照")
                res_mc = client.request_json(
                    "POST", "/api/simulations", json_body=body_mc, ring=1, timeout=120.0
                )
                gen = _extract_generation(res_mc, client)
                progress(100, "done", "蒙特卡洛压力快照已保存")
                return {
                    "simulation": res_mc,
                    "generation": gen,
                    "invalidate_scopes": scopes,
                }

            job = job_queue.submit_job(
                tool_name=proposal.tool_name,
                fn=_run_mc,
                invalidate_scopes=scopes,
                initial_stage="queued",
                summary=proposal.summary,
            )
            return {
                "ok": True,
                "result": {"queued": True, "job_id": job.job_id},
                "new_generation": None,
                "invalidate_scopes": scopes,
                "job_id": job.job_id,
            }
        else:
            res = client.request_json("POST", "/api/simulations", json_body=body_mc, ring=1)
            return {
                "ok": True,
                "result": res,
                "new_generation": _extract_generation(res, client),
                "invalidate_scopes": scopes,
                "job_id": None,
            }

    elif kind == "push_catalyst_note":
        res = client.request_json("POST", "/api/news/briefs", json_body=p["body"], ring=1)
        return {
            "ok": True,
            "result": res,
            "new_generation": _extract_generation(res, client),
            "invalidate_scopes": scopes,
            "job_id": None,
        }

    elif kind == "research_sector_playbook":
        skey = str(p["sector_key"])
        b_syms = p.get("basket_symbols")

        def _run_pb(progress: action_store.JobProgressCallback) -> dict[str, Any]:
            return research_analyst.build_sector_playbook(
                client,
                ds_client,
                sector_key=skey,
                basket_symbols=b_syms,
                persist=True,
                progress_cb=progress,
            )

        job = job_queue.submit_job(
            tool_name=proposal.tool_name,
            fn=_run_pb,
            invalidate_scopes=scopes,
            initial_stage="queued",
            summary=proposal.summary,
        )
        return {
            "ok": True,
            "result": {"queued": True, "job_id": job.job_id},
            "new_generation": None,
            "invalidate_scopes": scopes,
            "job_id": job.job_id,
        }

    elif kind == "research_ticker":
        sym = str(p["symbol"])
        skey = p.get("sector_key")
        reason = p.get("trigger_reason")

        def _run_tk(progress: action_store.JobProgressCallback) -> dict[str, Any]:
            return research_analyst.run_ticker_research(
                client,
                ds_client,
                symbol=sym,
                sector_key=skey,
                trigger_reason=reason,
                persist=True,
                progress_cb=progress,
            )

        job = job_queue.submit_job(
            tool_name=proposal.tool_name,
            fn=_run_tk,
            invalidate_scopes=scopes,
            initial_stage="queued",
            summary=proposal.summary,
        )
        return {
            "ok": True,
            "result": {"queued": True, "job_id": job.job_id},
            "new_generation": None,
            "invalidate_scopes": scopes,
            "job_id": job.job_id,
        }

    elif kind == "research_incremental_revaluation":
        sym = str(p["symbol"])

        def _run_inc(progress: action_store.JobProgressCallback) -> dict[str, Any]:
            return research_analyst.run_incremental_revaluation(
                client,
                ds_client,
                symbol=sym,
                persist=True,
                progress_cb=progress,
            )

        job = job_queue.submit_job(
            tool_name=proposal.tool_name,
            fn=_run_inc,
            invalidate_scopes=scopes,
            initial_stage="queued",
            summary=proposal.summary,
        )
        return {
            "ok": True,
            "result": {"queued": True, "job_id": job.job_id},
            "new_generation": None,
            "invalidate_scopes": scopes,
            "job_id": job.job_id,
        }

    elif kind == "decide_pending_dossier":
        sym = str(p["symbol"])
        path = f"/api/valuation/dossiers/{urllib.parse.quote(sym, safe='')}/decide"
        res = client.request_json("POST", path, json_body=p["body"], ring=1)
        return {
            "ok": True,
            "result": res,
            "new_generation": _extract_generation(res, client),
            "invalidate_scopes": scopes,
            "job_id": None,
        }

    elif kind == "send_digest_email":
        runner = notifier.run_notifier if notifier_fn is None else notifier_fn
        raw_out = runner(
            mode=p["mode"],
            dry_run=bool(p.get("dry_run", False)),
            tb_url=client.base_url,
        )
        # Strip `state_file` (local filesystem path) before returning to HTTP response!
        safe_out = (
            {k: v for k, v in raw_out.items() if k != "state_file"}
            if isinstance(raw_out, dict)
            else {"sent": True}
        )
        return {
            "ok": True,
            "result": safe_out,
            "new_generation": None,
            "invalidate_scopes": scopes,
            "job_id": None,
        }

    else:
        raise ValueError(f"Unsupported confirmed proposal kind: {kind!r}")


def _sanitize_history(history: Sequence[Mapping[str, Any]] | None) -> list[dict[str, str]]:
    if not history:
        return []
    else:
        pass
    out: list[dict[str, str]] = []
    for msg in list(history)[-MAX_HISTORY_MESSAGES:]:
        if not isinstance(msg, Mapping):
            continue
        else:
            pass
        role = str(msg.get("role") or "").strip().lower()
        if role not in ("user", "assistant"):
            continue
        else:
            pass
        content = context_pack._clean_text(msg.get("content"), max_len=2000)
        if content:
            out.append({"role": role, "content": content})
        else:
            pass
    return out


def stream_harness_chat(
    *,
    message: str,
    history: Sequence[Mapping[str, Any]] | None = None,
    mode: Literal["fast", "deep"] = "fast",
    ui_context: Mapping[str, Any] | None = None,
    conversation_id: str | None = None,
    client: tb_client.TradingBoardClient,
    ds_client: deepseek_client.DeepSeekClient,
    store: action_store.ActionStore,
    holdings_file: str | Path | None = None,
    inbox_reader: Callable[[int], dict[str, Any]] | None = None,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Run the bounded Ring 0/1 tool-calling harness and yield `(sse_event, payload)` pairs."""
    clean_msg = context_pack._clean_text(message, max_len=4000)
    if not clean_msg:
        yield ("error", {"error": "message 不能为空"})
        return
    else:
        pass

    generation: int | None = None
    as_of: str | None = None
    status_snapshot: dict[str, Any] = {}
    try:
        st_raw = client.request_json("GET", "/api/status", ring=0)
        if isinstance(st_raw, dict):
            status_snapshot = st_raw
            generation, as_of = context_pack._extract_generation_and_as_of(st_raw)
        else:
            pass
    except (tb_client.TradingBoardClientError, context_pack.SidecarIsolationError):
        pass

    holdings_weights = holdings_overlay.load_holdings_overlay(holdings_file)
    page_val = (
        str(ui_context.get("page") or "radar").strip().lower()
        if isinstance(ui_context, Mapping) and ui_context.get("page")
        else "radar"
    )
    target_model = ds_client.config.deep_model if mode == "deep" else ds_client.config.fast_model

    hash_inputs: list[Any] = [
        {"generation": generation, "as_of": as_of, "page": page_val, "status": status_snapshot}
    ]

    def _current_hash() -> tuple[str, str]:
        canon = json.dumps(hash_inputs, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canon.encode("utf-8")).hexdigest()
        return digest, f"[tb_data_hash:{digest[:12]}]"

    init_hash, init_citation = _current_hash()
    yield (
        "meta",
        {
            "tb_data_hash": init_hash,
            "citation": init_citation,
            "as_of": as_of,
            "generation": generation,
            "page": page_val,
            "mode": mode,
            "model": target_model,
            "holdings_overlay_active": holdings_weights is not None,
            "oos_accessed": False,
            "conversation_id": conversation_id,
        },
    )

    ui_block = context_pack.format_ui_context_block(ui_context)
    holdings_block = (
        json.dumps(holdings_weights, ensure_ascii=False, sort_keys=True)
        if holdings_weights is not None
        else "null"
    )
    context_preamble = (
        f"## Live Workspace UI Context\n{ui_block}\n\n"
        f"## Core Status\n- as_of: {as_of or '缺失'}\n- generation: {generation}\n"
        f"- tb_data_hash: {init_hash[:12]}\n- oos_accessed: false\n\n"
        f"## Optional Anonymized Holdings Overlay (% Weights Only)\n{holdings_block}\n"
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": context_pack.HARNESS_SYSTEM_PROMPT},
        {"role": "system", "content": context_preamble},
        *_sanitize_history(history),
        {"role": "user", "content": clean_msg},
    ]

    total_tool_calls = 0
    tool_outputs_digest: list[dict[str, Any]] = []
    final_fast_response: deepseek_client.DeepSeekResponse | None = None

    for _round_idx in range(MAX_TOOL_ROUNDS):
        if total_tool_calls >= MAX_TOOL_CALLS:
            break
        else:
            pass
        resp = ds_client.chat_complete(
            messages,
            model=ds_client.config.fast_model,
            temperature=0.2,
            max_tokens=1600,
            tools=list(OPENAI_TOOLS),
            tool_choice="auto",
        )
        if not resp.tool_calls:
            final_fast_response = resp
            break
        else:
            pass

        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": resp.content,
            "tool_calls": [tc.to_openai_dict() for tc in resp.tool_calls],
        }
        if resp.reasoning_content:
            assistant_msg["reasoning_content"] = resp.reasoning_content
        else:
            pass
        messages.append(assistant_msg)

        for tc in resp.tool_calls:
            if total_tool_calls >= MAX_TOOL_CALLS:
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(
                            {"error": "Tool call budget reached (max 8 calls per turn)"},
                            ensure_ascii=False,
                        ),
                    }
                )
                continue
            else:
                pass
            total_tool_calls += 1
            ring: Literal[0, 1] = 1 if tc.name in RING1_TOOL_NAMES else 0
            try:
                parsed_args = tc.parsed_arguments()
            except ValueError as exc:
                err_txt = _safe_tool_error(exc)
                yield (
                    "tool_trace",
                    {
                        "call_id": tc.id,
                        "tool_name": tc.name,
                        "ring": ring,
                        "status": "error",
                        "error": err_txt,
                        "duration_ms": 0,
                    },
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps({"error": err_txt}, ensure_ascii=False),
                    }
                )
                continue

            yield (
                "tool_trace",
                {
                    "call_id": tc.id,
                    "tool_name": tc.name,
                    "ring": ring,
                    "status": "running",
                    "args": context_pack._compact_value(parsed_args),
                },
            )
            t0 = time.monotonic()

            try:
                if tc.name in RING0_TOOL_NAMES:
                    _, cur_citation = _current_hash()
                    tool_payload, summary, rich_card = _execute_ring0_tool(
                        tc.name,
                        parsed_args,
                        client=client,
                        inbox_reader=inbox_reader,
                        citation=cur_citation,
                    )
                    dur_ms = int((time.monotonic() - t0) * 1000)
                    hash_inputs.append({"tool": tc.name, "output": tool_payload})
                    _, new_citation = _current_hash()
                    if rich_card is not None:
                        rich_card["citation"] = new_citation
                        yield ("rich_card", rich_card)
                    else:
                        pass
                    yield (
                        "tool_trace",
                        {
                            "call_id": tc.id,
                            "tool_name": tc.name,
                            "ring": 0,
                            "status": "ok",
                            "summary": summary,
                            "duration_ms": dur_ms,
                        },
                    )
                    tool_outputs_digest.append(
                        {"tool": tc.name, "ring": 0, "summary": summary, "data": tool_payload}
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": json.dumps(tool_payload, ensure_ascii=False),
                        }
                    )

                elif tc.name in RING1_TOOL_NAMES:
                    proposal = _propose_ring1_tool(tc.name, parsed_args, client=client, store=store)
                    dur_ms = int((time.monotonic() - t0) * 1000)
                    public_prop = proposal.to_public_dict()
                    yield ("action_proposal", public_prop)
                    yield (
                        "tool_trace",
                        {
                            "call_id": tc.id,
                            "tool_name": tc.name,
                            "ring": 1,
                            "status": "proposed",
                            "summary": f"已生成确认卡片：{proposal.title}",
                            "duration_ms": dur_ms,
                        },
                    )
                    tool_outputs_digest.append(
                        {
                            "tool": tc.name,
                            "ring": 1,
                            "status": "pending_confirmation",
                            "proposal_id": proposal.proposal_id,
                            "title": proposal.title,
                            "summary": proposal.summary,
                            "diff_lines": proposal.diff_lines,
                        }
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": json.dumps(
                                {
                                    "status": "pending_confirmation",
                                    "proposal_id": proposal.proposal_id,
                                    "title": proposal.title,
                                    "summary": proposal.summary,
                                    "diff_lines": proposal.diff_lines,
                                    "instruction": (
                                        "请告知用户点击右侧确认卡片执行，切勿宣称已写入。"
                                    ),
                                },
                                ensure_ascii=False,
                            ),
                        }
                    )
                else:
                    raise context_pack.SidecarIsolationError(
                        f"Blocked unknown/unallowlisted tool: {tc.name!r}"
                    )
            except Exception as exc:
                dur_ms = int((time.monotonic() - t0) * 1000)
                err_txt = _safe_tool_error(exc)
                yield (
                    "tool_trace",
                    {
                        "call_id": tc.id,
                        "tool_name": tc.name,
                        "ring": ring,
                        "status": "error",
                        "error": err_txt,
                        "duration_ms": dur_ms,
                    },
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps({"error": err_txt}, ensure_ascii=False),
                    }
                )

    final_hash, final_citation = _current_hash()

    # Dual-Stage Synthesis:
    # - `mode == "deep"`: hand verified facts & tool results to `deep_model` for streamed reasoning.
    # - `mode == "fast"` with `final_fast_response` already produced: stream it immediately!
    # - Otherwise (budget exhausted while calling tools): stream final answer via `fast_model`.
    if mode == "deep":
        deep_messages: list[dict[str, Any]] = [
            {"role": "system", "content": context_pack.HARNESS_SYSTEM_PROMPT},
            {"role": "system", "content": context_preamble},
            *_sanitize_history(history),
            {
                "role": "user",
                "content": (
                    f"{clean_msg}\n\n"
                    f"## Verified Tool Outputs (Ring 0 & Ring 1 Proposals)\n"
                    f"{json.dumps(tool_outputs_digest, ensure_ascii=False, sort_keys=True)}\n\n"
                    f"请结合以上验证后的确定性数据完成深度中文分析，末尾附带 `{final_citation}`。"
                ),
            },
        ]
        finish_reason = "stop"
        usage: dict[str, Any] = {}
        for chunk in ds_client.stream_chat(
            deep_messages,
            model=ds_client.config.deep_model,
            temperature=None,
            max_tokens=2048,
        ):
            ctype = str(chunk.get("type") or "")
            if ctype == "reasoning":
                yield ("reasoning", {"text": str(chunk.get("text") or "")})
            elif ctype == "delta":
                yield ("delta", {"text": str(chunk.get("text") or "")})
            elif ctype == "done":
                finish_reason = str(chunk.get("finish_reason") or "stop")
                usage = chunk.get("usage") if isinstance(chunk.get("usage"), dict) else {}
            else:
                pass
        yield (
            "done",
            {
                "tb_data_hash": final_hash,
                "citation": final_citation,
                "finish_reason": finish_reason,
                "usage": usage,
                "tool_calls_executed": total_tool_calls,
            },
        )
    elif final_fast_response is not None:
        if final_fast_response.reasoning_content:
            yield ("reasoning", {"text": final_fast_response.reasoning_content})
        else:
            pass
        text = final_fast_response.content
        if text:
            if final_citation not in text and "[tb_data_hash:" not in text:
                text = f"{text.rstrip()}\n\n{final_citation}"
            else:
                pass
            yield ("delta", {"text": text})
        else:
            pass
        yield (
            "done",
            {
                "tb_data_hash": final_hash,
                "citation": final_citation,
                "finish_reason": final_fast_response.finish_reason or "stop",
                "usage": final_fast_response.usage,
                "tool_calls_executed": total_tool_calls,
            },
        )
    else:
        synth_messages = list(messages) + [
            {
                "role": "user",
                "content": (
                    "工具调用预算已用尽。请立即基于已获取的工具返回结果给出清晰、完整的中文结论，"
                    f"末尾附带 `{final_citation}`。"
                ),
            }
        ]
        finish_reason = "stop"
        usage = {}
        for chunk in ds_client.stream_chat(
            synth_messages,
            model=ds_client.config.fast_model,
            temperature=0.2,
            max_tokens=1600,
        ):
            ctype = str(chunk.get("type") or "")
            if ctype == "reasoning":
                yield ("reasoning", {"text": str(chunk.get("text") or "")})
            elif ctype == "delta":
                yield ("delta", {"text": str(chunk.get("text") or "")})
            elif ctype == "done":
                finish_reason = str(chunk.get("finish_reason") or "stop")
                usage = chunk.get("usage") if isinstance(chunk.get("usage"), dict) else {}
            else:
                pass
        yield (
            "done",
            {
                "tb_data_hash": final_hash,
                "citation": final_citation,
                "finish_reason": finish_reason,
                "usage": usage,
                "tool_calls_executed": total_tool_calls,
            },
        )
