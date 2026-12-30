"""Lean Quick Fact drawer & shared watchlist/trigger/dossier-summary helpers.

Serves `GET /api/screens/quick-fact/{symbol}` strictly from `daily_bars`, earnings calendar,
`watchlist_triggers`, `news_briefs`, and persisted `valuation_dossiers` (`dossier/1`).
ZERO `analyze_symbol()`, ZERO `val_lite`, ZERO auto-peers, ZERO reverse-DCF, ZERO playbooks.
"""

from __future__ import annotations

import json
import math
import operator
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.actions.watchlist import TriggerMetric, TriggerOp
from app.data import store
from app.deps import Now, ReadConn
from app.domain import dossier as dossier_domain
from app.domain import market as market_domain
from app.domain import momentum as momentum_domain
from app.domain import valuation as v
from app.domain.bars import Bar, ema
from app.screens import memo
from app.screens import news as news_screen
from app.screens.news import NewsBriefItem
from app.universe import BASKET_LABELS, BASKET_MEMBERS, INDEX, NON_STOCK_UNIVERSE, TRACKED, XL

router = APIRouter()

WatchlistBucket = Literal["plan", "portfolio", "watch"]
RECENT_BRIEFS_WINDOW_DAYS = 14
MAX_RECENT_BRIEFS_PER_SYMBOL = 10
EARNINGS_SOON_HIGH_DAYS = 7
EARNINGS_SOON_INFO_DAYS = 14

_HISTORY_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{0,23}$")
_SPX_SECTORS_PATH = Path(__file__).resolve().parents[1] / "data" / "spx_sectors.json"
_XL_SET = frozenset(XL)
_XL_LABELS: dict[str, str] = {sym: label for sym, label, _ in TRACKED if sym in _XL_SET}
_KNOWN_LABELS: dict[str, str] = {
    **{sym: label for sym, label, _ in INDEX},
    **{sym: label for sym, label, _ in TRACKED},
    **BASKET_LABELS,
}
_KNOWN_KINDS: dict[str, str] = {
    **{sym: kind for sym, _, kind in INDEX},
    **{sym: kind for sym, _, kind in TRACKED},
    **{sym: "basket" for sym in BASKET_MEMBERS},
}
_GICS_SECTOR_TO_XL: dict[str, str] = {
    "technology": "XLK",
    "information technology": "XLK",
    "communication services": "XLC",
    "consumer cyclical": "XLY",
    "consumer discretionary": "XLY",
    "consumer defensive": "XLP",
    "consumer staples": "XLP",
    "energy": "XLE",
    "financial services": "XLF",
    "financials": "XLF",
    "healthcare": "XLV",
    "health care": "XLV",
    "industrials": "XLI",
    "basic materials": "XLB",
    "materials": "XLB",
    "utilities": "XLU",
    "real estate": "XLRE",
}
_TRIGGER_COMPARISONS: dict[TriggerOp, Callable[[float, float], bool]] = {
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
}
TRIGGER_METRIC_LABELS_ZH: dict[TriggerMetric, str] = {
    "price": "价格",
    "pe_pct_5y": "5Y 估值分位",
    "ev_sales": "EV/Sales",
    "pb_now": "市净率 PB",
    "eps_rev_90d": "90D EPS 修正",
    "days_to_earnings": "距财报天数",
    "ma200_pct": "MA200 偏离",
    "dd_52w_pct": "52W 回撤",
    "ret_1d_pct": "单日涨跌幅",
}
TRIGGER_OP_SYMBOLS_ZH: dict[TriggerOp, str] = {"lt": "<", "le": "≤", "gt": ">", "ge": "≥"}

QuickFactAlertKind = Literal["trigger_hit", "earnings_soon", "ticker_catalyst"]
QuickFactAlertSeverity = Literal["high", "medium", "info"]


class EvaluatedWatchlistTriggerModel(BaseModel):
    id: int
    symbol: str
    metric: TriggerMetric
    op: TriggerOp
    value: float
    current_value: float | None = None
    triggered: bool = False
    note: str = ""
    updated_at: str | None = None


class QuickFactOhlcvModel(BaseModel):
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None


class QuickFactTechnicalsModel(BaseModel):
    ema20: float | None = None
    ma50: float | None = None
    ma200: float | None = None
    ma200_pct: float | None = None
    atr14: float | None = None
    atr14_pct: float | None = None
    high_52w: float | None = None
    low_52w: float | None = None
    dd_52w_pct: float | None = None
    vs_ema20_pct: float | None = None


class QuickFactActiveDossierSummaryModel(BaseModel):
    symbol: str
    version: int
    title: str
    thesis_headline: str
    method: str
    bear_target: float | None = None
    base_target: float | None = None
    bull_target: float | None = None
    base_upside_pct: float | None = None
    research_as_of: str
    review_by: str | None = None
    source_label: str | None = None
    tb_data_hash: str | None = None
    published_at: str


class QuickFactPendingDossierReviewModel(BaseModel):
    symbol: str
    version: int
    title: str | None = None
    trigger_reason: str | None = None
    delta_summary: dict[str, Any] | None = None
    critic: dict[str, Any] | None = None
    critic_summary: str | None = None
    old_base_target: float | None = None
    new_base_target: float | None = None
    bear_target: float | None = None
    bull_target: float | None = None
    current_price: float | None = None
    updated_at: str | None = None


class QuickFactAlertModel(BaseModel):
    kind: QuickFactAlertKind
    severity: QuickFactAlertSeverity
    title: str
    detail: str
    metric_value: float | None = None
    as_of: str | None = None


class QuickFactResponse(BaseModel):
    symbol: str
    name: str | None = None
    kind: str
    list_bucket: WatchlistBucket | None = None
    as_of: str | None = None
    price: float | None = None
    close: float | None = None
    ret_1d_pct: float | None = None
    ret_1m_pct: float | None = None
    ret_3m_pct: float | None = None
    sector_etf: str | None = None
    ohlcv: QuickFactOhlcvModel | None = None
    technicals: QuickFactTechnicalsModel
    next_earnings: str | None = None
    earnings_countdown_days: int | None = None
    has_dossier: bool = False
    active_triggers: list[EvaluatedWatchlistTriggerModel] = Field(default_factory=list)
    system_alerts: list[QuickFactAlertModel] = Field(default_factory=list)
    recent_briefs: list[NewsBriefItem] = Field(default_factory=list)
    active_dossier_summary: QuickFactActiveDossierSummaryModel | None = None
    pending_dossier_review: QuickFactPendingDossierReviewModel | None = None


def _qf_round(val: float | None, digits: int) -> float | None:
    if val is None or isinstance(val, bool) or not math.isfinite(float(val)):
        return None
    else:
        return round(float(val), digits)


def _validate_iso_day(value: str | None) -> str | None:
    if value is None:
        return None
    else:
        pass
    cleaned = value.strip()
    if len(cleaned) != 10 or cleaned[4] != "-" or cleaned[7] != "-":
        raise ValueError(f"无效截断日期 {value!r}：应为 YYYY-MM-DD")
    else:
        pass
    try:
        date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"无效截断日期 {value!r}：应为 YYYY-MM-DD") from exc
    return cleaned


def _validate_history_symbol(value: str) -> str:
    cleaned = value.strip().upper()
    if not cleaned or not _HISTORY_SYMBOL_RE.match(cleaned):
        raise ValueError(f"无效股票代码 {value!r}")
    else:
        return cleaned


@lru_cache(maxsize=1)
def _load_spx_sector_etfs() -> dict[str, str]:
    if not _SPX_SECTORS_PATH.is_file():
        return {}
    else:
        pass
    raw = json.loads(_SPX_SECTORS_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    else:
        return {
            str(sym).strip().upper(): str(etf).strip().upper()
            for sym, etf in raw.items()
            if isinstance(sym, str) and isinstance(etf, str) and str(etf).strip().upper() in _XL_SET
        }


def _resolve_sector_etf(
    symbol: str,
    sector: str | None,
) -> tuple[str | None, Literal["spx_constituent", "gics_sector"] | None]:
    sym_up = symbol.strip().upper()
    spx_map = _load_spx_sector_etfs()
    if sym_up in spx_map:
        return spx_map[sym_up], "spx_constituent"
    elif sector:
        mapped = _GICS_SECTOR_TO_XL.get(sector.strip().lower())
        return (mapped, "gics_sector") if mapped is not None else (None, None)
    else:
        return None, None


def _compute_atr14(bars: Sequence[Bar]) -> float | None:
    if len(bars) < 15:
        return None
    else:
        pass
    trs: list[float] = []
    for idx in range(len(bars) - 14, len(bars)):
        cur = bars[idx]
        prev_close = bars[idx - 1].close
        if (
            not math.isfinite(cur.high)
            or not math.isfinite(cur.low)
            or not math.isfinite(prev_close)
        ):
            return None
        else:
            trs.append(
                max(cur.high - cur.low, abs(cur.high - prev_close), abs(cur.low - prev_close))
            )
    return round(sum(trs) / 14.0, 4) if len(trs) == 14 else None


def _compute_bar_technicals(
    bars: Sequence[Bar],
    cutoff: str | None,
) -> tuple[float | None, float | None, float | None, float | None]:
    """Compute point-in-time `(ret_1d_pct, ret_1m_pct, ma200_pct, dd_52w_pct)` (`<= cutoff`)."""
    eligible = [
        b
        for b in bars
        if (cutoff is None or b.date <= cutoff) and math.isfinite(b.close) and b.close > 0.0
    ]
    if not eligible:
        return None, None, None, None
    else:
        pass
    series = [(b.date, b.close) for b in eligible]
    closes = [b.close for b in eligible]
    ret_1d = _qf_round(market_domain.change(series, 1, "pct"), 2)
    ret_1m = _qf_round(market_domain.change(series, 21, "pct"), 2)
    if len(closes) >= 200:
        ma200 = sum(closes[-200:]) / 200.0
        ma200_pct = _qf_round((closes[-1] / ma200 - 1.0) * 100.0, 2) if ma200 > 0.0 else None
    else:
        ma200_pct = None
    dd_52w = _qf_round(market_domain.trailing_drawdown_pct(series, 252), 2)
    return ret_1d, ret_1m, ma200_pct, dd_52w


def _compute_ema20_atr_pct(
    bars: Sequence[Bar],
    cutoff: str | None,
) -> tuple[float | None, float | None]:
    """Compute point-in-time `(vs_ema20_pct, atr14_pct)` (`<= cutoff`)."""
    eligible = [
        b
        for b in bars
        if (cutoff is None or b.date <= cutoff) and math.isfinite(b.close) and b.close > 0.0
    ]
    if not eligible:
        return None, None
    else:
        closes = [b.close for b in eligible]
        ema20_val = ema(closes, 20)[-1] if len(closes) >= 20 else None
        vs_ema20 = (
            round((closes[-1] / ema20_val - 1.0) * 100.0, 2)
            if ema20_val is not None and ema20_val > 0.0
            else None
        )
        return vs_ema20, _qf_round(momentum_domain.atr14_pct(eligible), 2)


def _next_earnings_countdown(
    conn: sqlite3.Connection,
    sym: str,
    as_of: str | None,
) -> tuple[str | None, int | None]:
    if as_of is None:
        return None, None
    else:
        pass
    try:
        dates, _, _ = store.symbol_earnings_with_fetched_at(conn, sym)
    except sqlite3.OperationalError:
        return None, None
    ref = date.fromisoformat(as_of)
    upcoming = sorted(d for d in dates if isinstance(d, str) and len(d) >= 10 and d[:10] >= as_of)
    if not upcoming:
        return None, None
    else:
        nxt = upcoming[0][:10]
        try:
            days = (date.fromisoformat(nxt) - ref).days
        except ValueError:
            return nxt, None
        return nxt, days


def _extract_trigger_metric_value(
    metric: TriggerMetric,
    facts: v.SymbolValuationFacts | None,
    *,
    price_fallback: float | None = None,
    ma200_pct: float | None = None,
    dd_52w_pct: float | None = None,
    ret_1d_pct: float | None = None,
    days_to_earnings: int | None = None,
) -> float | None:
    if metric == "price":
        raw: float | None = (
            facts.price if (facts is not None and facts.price is not None) else price_fallback
        )
    elif metric == "ma200_pct":
        raw = ma200_pct
    elif metric == "dd_52w_pct":
        raw = dd_52w_pct
    elif metric == "ret_1d_pct":
        raw = ret_1d_pct
    elif metric == "days_to_earnings":
        if days_to_earnings is not None:
            raw = float(days_to_earnings)
        elif facts is not None and facts.days_to_earnings is not None:
            raw = float(facts.days_to_earnings)
        else:
            raw = None
    elif facts is None:
        raw = None
    elif metric == "pe_pct_5y":
        raw = facts.pe_5y.percentile_5y
    elif metric == "ev_sales":
        raw = facts.ev_sales_ttm if facts.ev_sales_ttm is not None else facts.ev_ntm_sales
    elif metric == "pb_now":
        raw = facts.pb_now
    elif metric == "eps_rev_90d":
        raw = facts.eps_revisions.rev_90d.change_pct
    else:
        raw = None
    if raw is None or isinstance(raw, bool) or not math.isfinite(float(raw)):
        return None
    else:
        return round(float(raw), 4)


def evaluate_watchlist_triggers(
    trigger_rows: list[sqlite3.Row],
    facts: v.SymbolValuationFacts | None,
    *,
    price_fallback: float | None = None,
    ma200_pct: float | None = None,
    dd_52w_pct: float | None = None,
    ret_1d_pct: float | None = None,
    days_to_earnings: int | None = None,
) -> list[EvaluatedWatchlistTriggerModel]:
    out: list[EvaluatedWatchlistTriggerModel] = []
    for row in trigger_rows:
        metric: TriggerMetric = row["metric"]
        op: TriggerOp = row["op"]
        threshold = float(row["value"])
        cur_val = _extract_trigger_metric_value(
            metric,
            facts,
            price_fallback=price_fallback,
            ma200_pct=ma200_pct,
            dd_52w_pct=dd_52w_pct,
            ret_1d_pct=ret_1d_pct,
            days_to_earnings=days_to_earnings,
        )
        hit = (
            _TRIGGER_COMPARISONS[op](cur_val, threshold)
            if (cur_val is not None and math.isfinite(threshold))
            else False
        )
        out.append(
            EvaluatedWatchlistTriggerModel(
                id=int(row["id"]),
                symbol=str(row["symbol"]),
                metric=metric,
                op=op,
                value=threshold,
                current_value=cur_val,
                triggered=hit,
                note=str(row["note"] or ""),
                updated_at=str(row["updated_at"]) if row["updated_at"] else None,
            )
        )
    return out


def format_trigger_value(metric: TriggerMetric, value: float) -> str:
    if metric in ("pe_pct_5y", "eps_rev_90d", "ma200_pct", "dd_52w_pct", "ret_1d_pct"):
        return f"{value:g}%"
    elif metric in ("ev_sales", "pb_now"):
        return f"{value:g}x"
    elif metric == "days_to_earnings":
        return f"{int(round(value))} 天" if abs(value - round(value)) < 1e-6 else f"{value:g} 天"
    else:
        return f"${value:g}"


def format_trigger_alert_text(
    symbol: str,
    trig: EvaluatedWatchlistTriggerModel,
) -> tuple[str, str]:
    label = TRIGGER_METRIC_LABELS_ZH[trig.metric]
    op_sym = TRIGGER_OP_SYMBOLS_ZH[trig.op]
    val_txt = format_trigger_value(trig.metric, trig.value)
    cur_txt = (
        format_trigger_value(trig.metric, trig.current_value)
        if trig.current_value is not None
        else "—"
    )
    return f"{symbol} {label} {op_sym} {val_txt}", (
        trig.note or f"当前 {cur_txt}，满足条件 {label} {op_sym} {val_txt}"
    )


def classify_earnings_soon_severity(days_to_earnings: int | None) -> QuickFactAlertSeverity | None:
    if days_to_earnings is None or days_to_earnings < 0:
        return None
    elif days_to_earnings <= EARNINGS_SOON_HIGH_DAYS:
        return "high"
    elif days_to_earnings <= EARNINGS_SOON_INFO_DAYS:
        return "info"
    else:
        return None


def _recent_ticker_briefs_map(
    conn: sqlite3.Connection,
    ref_now: datetime,
    *,
    cutoff: str | None = None,
    symbol: str | None = None,
) -> dict[str, list[NewsBriefItem]]:
    since_iso = (
        (ref_now.astimezone(UTC) - timedelta(days=RECENT_BRIEFS_WINDOW_DAYS))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    rows = store.list_news_briefs(
        conn,
        scope="ticker",
        symbol=symbol,
        since_iso=since_iso,
        limit=MAX_RECENT_BRIEFS_PER_SYMBOL if symbol is not None else 250,
    )
    grouped: dict[str, list[NewsBriefItem]] = {}
    for row in rows:
        item = news_screen._row_to_brief_item(row)
        if cutoff is not None and item.published_at[:10] > cutoff:
            continue
        else:
            pass
        if not item.symbol:
            continue
        else:
            pass
        bucket = grouped.setdefault(item.symbol, [])
        if len(bucket) < MAX_RECENT_BRIEFS_PER_SYMBOL:
            bucket.append(item)
        else:
            pass
    return grouped


def _parse_json_mapping(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    elif isinstance(raw, Mapping):
        return dict(raw)
    elif isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, Mapping) else None
    else:
        return None


def _extract_dossier_targets(
    content: Mapping[str, Any],
    facts: v.SymbolValuationFacts | None = None,
) -> tuple[float | None, float | None, float | None]:
    val_raw = content.get("valuation")
    if not isinstance(val_raw, Mapping):
        return None, None, None
    else:
        pass
    method_raw = val_raw.get("method")
    method: v.CalcMethod = (
        method_raw  # type: ignore[assignment]
        if isinstance(method_raw, str) and method_raw in v.VALID_CALC_METHODS
        else "forward_pe"
    )
    scenarios_raw = val_raw.get("scenarios")
    if not isinstance(scenarios_raw, Mapping):
        return None, None, None
    else:
        pass
    cap_mode = str(val_raw.get("capital_structure") or "live")
    pinned = val_raw.get("pinned") if isinstance(val_raw.get("pinned"), Mapping) else {}
    if cap_mode == "pinned":
        shares = _qf_round(pinned.get("shares"), 6)
        net_debt = _qf_round(pinned.get("net_debt"), 6)
    else:
        shares = (
            facts.shares
            if (facts is not None and facts.shares is not None)
            else _qf_round(pinned.get("shares"), 6)
        )
        net_debt = (
            facts.net_debt
            if (facts is not None and facts.net_debt is not None)
            else _qf_round(pinned.get("net_debt"), 6)
        )
    disc_raw = val_raw.get("discount_rate")
    disc_rate = (
        float(disc_raw)
        if isinstance(disc_raw, (int, float))
        and not isinstance(disc_raw, bool)
        and math.isfinite(float(disc_raw))
        else (facts.discount_rate_pct if facts is not None else None)
    )
    term_raw = val_raw.get("terminal_growth")
    term_g = (
        float(term_raw)
        if isinstance(term_raw, (int, float))
        and not isinstance(term_raw, bool)
        and math.isfinite(float(term_raw))
        else v.TERMINAL_GROWTH
    )
    years_raw = val_raw.get("years")
    years = (
        int(years_raw)
        if isinstance(years_raw, int) and not isinstance(years_raw, bool) and years_raw > 0
        else 5
    )
    out_targets: list[float | None] = []
    for case_key in ("bear", "base", "bull"):
        sc_raw = scenarios_raw.get(case_key)
        if not isinstance(sc_raw, Mapping):
            out_targets.append(None)
            continue
        else:
            pass
        decl = sc_raw.get("declared_target")
        decl_f = _qf_round(decl, 2) if isinstance(decl, (int, float)) else None
        drv = sc_raw.get("driver_value")
        mult = sc_raw.get("multiple")
        if (
            isinstance(drv, (int, float))
            and not isinstance(drv, bool)
            and isinstance(mult, (int, float))
            and not isinstance(mult, bool)
            and math.isfinite(float(drv))
            and math.isfinite(float(mult))
        ):
            sc_spec = dossier_domain.ScenarioSpec(
                probability=float(sc_raw.get("probability") or 0.0),
                multiple=float(mult),
                driver_value=float(drv),
                driver_label=str(sc_raw.get("driver_label") or ""),
                narrative=str(sc_raw.get("narrative") or ""),
                declared_target=decl_f,
            )
            computed = dossier_domain._scenario_target_price(
                method,
                sc_spec,
                shares=shares,
                net_debt=net_debt,
                discount_rate=disc_rate,
                terminal_growth=term_g,
                years=years,
            )
            out_targets.append(computed if computed is not None else decl_f)
        else:
            out_targets.append(decl_f)
    return out_targets[0], out_targets[1], out_targets[2]


def _summarize_critic_payload(critic: Mapping[str, Any] | None) -> str | None:
    if not critic:
        return None
    else:
        pass
    parts: list[str] = []
    verdict = critic.get("verdict") or critic.get("status")
    if isinstance(verdict, str) and verdict.strip():
        parts.append(verdict.strip())
    else:
        pass
    for key in ("summary", "headline", "conclusion", "note", "notes"):
        val = critic.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val.strip())
            break
        else:
            pass
    if not parts:
        issues = critic.get("issues") or critic.get("warnings") or critic.get("flags")
        if isinstance(issues, list) and issues:
            parts.append(f"{len(issues)} 项复核提示：{str(issues[0]).strip()[:80]}")
        else:
            pass
    else:
        pass
    return " · ".join(parts)[:220] if parts else None


def build_active_dossier_summary_model(
    row: sqlite3.Row | None,
    *,
    current_price: float | None,
    facts: v.SymbolValuationFacts | None = None,
) -> QuickFactActiveDossierSummaryModel | None:
    if row is None:
        return None
    else:
        pass
    content = _parse_json_mapping(row["content_json"])
    if content is None:
        return None
    else:
        pass
    bear_t, base_t, bull_t = _extract_dossier_targets(content, facts=facts)
    upside = (
        round((base_t / current_price - 1.0) * 100.0, 1)
        if (
            base_t is not None
            and current_price is not None
            and current_price > 0.0
            and math.isfinite(base_t)
        )
        else None
    )
    thesis_obj = content.get("thesis")
    raw_sum = thesis_obj.get("summary") if isinstance(thesis_obj, Mapping) else None
    title = str(content.get("title") or "").strip() or str(row["symbol"])
    thesis_headline = (
        raw_sum.strip()[:240] if isinstance(raw_sum, str) and raw_sum.strip() else title
    )
    val_obj = content.get("valuation")
    method_str = (
        str(val_obj.get("method") or "forward_pe") if isinstance(val_obj, Mapping) else "forward_pe"
    )
    tb_hash_raw = content.get("tb_data_hash")
    review_by_raw = content.get("review_by")
    return QuickFactActiveDossierSummaryModel(
        symbol=str(row["symbol"]).upper(),
        version=int(row["version"]),
        title=title,
        thesis_headline=thesis_headline,
        method=method_str,
        bear_target=bear_t,
        base_target=base_t,
        bull_target=bull_t,
        base_upside_pct=upside,
        research_as_of=str(row["research_as_of"]),
        review_by=review_by_raw.strip()
        if isinstance(review_by_raw, str) and review_by_raw.strip()
        else None,
        source_label=str(row["source_label"]) if row["source_label"] else None,
        tb_data_hash=tb_hash_raw.strip()
        if isinstance(tb_hash_raw, str) and tb_hash_raw.strip()
        else None,
        published_at=str(row["published_at"]),
    )


def build_pending_dossier_review_model(
    pending_row: sqlite3.Row,
    *,
    active_row: sqlite3.Row | None,
    current_price: float | None,
    facts: v.SymbolValuationFacts | None = None,
) -> QuickFactPendingDossierReviewModel:
    content = _parse_json_mapping(pending_row["content_json"]) or {}
    bear_t, new_base_t, bull_t = _extract_dossier_targets(content, facts=facts)
    delta_summary = _parse_json_mapping(pending_row["delta_summary_json"])
    critic = _parse_json_mapping(pending_row["critic_json"])
    old_base_t: float | None = None
    if active_row is not None:
        _, old_base_t, _ = _extract_dossier_targets(
            _parse_json_mapping(active_row["content_json"]) or {}, facts=facts
        )
    else:
        pass
    if old_base_t is None and delta_summary is not None:
        for k in ("old_base_target", "previous_base_target", "prior_base_target"):
            cand = delta_summary.get(k)
            if (
                isinstance(cand, (int, float))
                and not isinstance(cand, bool)
                and math.isfinite(float(cand))
            ):
                old_base_t = round(float(cand), 2)
                break
            else:
                pass
    else:
        pass
    title_raw = content.get("title")
    trig_raw = pending_row["trigger_reason"]
    return QuickFactPendingDossierReviewModel(
        symbol=str(pending_row["symbol"]).upper(),
        version=int(pending_row["version"]),
        title=title_raw.strip() if isinstance(title_raw, str) and title_raw.strip() else None,
        trigger_reason=trig_raw.strip() if isinstance(trig_raw, str) and trig_raw.strip() else None,
        delta_summary=delta_summary,
        critic=critic,
        critic_summary=_summarize_critic_payload(critic),
        old_base_target=old_base_t,
        new_base_target=new_base_t,
        bear_target=bear_t,
        bull_target=bull_t,
        current_price=_qf_round(current_price, 4),
        updated_at=str(pending_row["reviewed_at"] or pending_row["published_at"]),
    )


def _resolve_quick_fact_kind(sym: str, inst: sqlite3.Row | None) -> str:
    known_kind = _KNOWN_KINDS.get(sym)
    if sym in BASKET_MEMBERS:
        return "basket"
    elif known_kind is not None:
        return known_kind
    elif inst is not None and inst["kind"]:
        return str(inst["kind"])
    elif sym in NON_STOCK_UNIVERSE:
        return "etf"
    else:
        return "stock"


def _quick_fact_watermark(conn: sqlite3.Connection, symbol: str) -> str:
    parts: list[str] = []
    queries = (
        ("SELECT list FROM watchlist WHERE symbol = ?", (symbol,)),
        (
            "SELECT COUNT(*), COALESCE(MAX(version), 0), COALESCE(MAX(published_at), ''), "
            "COALESCE(MAX(reviewed_at), '') FROM valuation_dossiers WHERE symbol = ?",
            (symbol,),
        ),
        (
            "SELECT COUNT(*), COALESCE(MAX(updated_at), '') "
            "FROM watchlist_triggers WHERE symbol = ?",
            (symbol,),
        ),
        (
            "SELECT COUNT(*), COALESCE(MAX(published_at), '') FROM news_briefs WHERE symbol = ?",
            (symbol,),
        ),
    )
    for sql, params in queries:
        try:
            row = conn.execute(sql, params).fetchone()
            parts.append(",".join(str(x) for x in row) if row is not None else "0")
        except sqlite3.OperationalError:
            parts.append("na")
    return "|".join(parts)


def _build_system_alerts(
    *,
    sym: str,
    as_of: str | None,
    next_earnings: str | None,
    days_to_earnings: int | None,
    sym_triggers: list[EvaluatedWatchlistTriggerModel],
    sym_briefs: list[NewsBriefItem],
    now: datetime,
) -> list[QuickFactAlertModel]:
    alerts: list[QuickFactAlertModel] = []
    for trig in sym_triggers:
        if trig.triggered:
            title, detail = format_trigger_alert_text(sym, trig)
            alerts.append(
                QuickFactAlertModel(
                    kind="trigger_hit",
                    severity="high",
                    title=title,
                    detail=detail,
                    metric_value=trig.current_value,
                    as_of=as_of,
                )
            )
        else:
            pass
    earn_sev = classify_earnings_soon_severity(days_to_earnings)
    if earn_sev is not None and days_to_earnings is not None:
        alerts.append(
            QuickFactAlertModel(
                kind="earnings_soon",
                severity=earn_sev,
                title=f"{sym} 距财报窗口 {days_to_earnings} 天",
                detail=f"预计财报日期 {next_earnings or '待确认'}",
                metric_value=float(days_to_earnings),
                as_of=as_of,
            )
        )
    else:
        pass
    cutoff_72h = (
        (now.astimezone(UTC) - timedelta(hours=72))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    for brief in [b for b in sym_briefs if b.published_at >= cutoff_72h][:2]:
        alerts.append(
            QuickFactAlertModel(
                kind="ticker_catalyst",
                severity="high" if brief.importance >= 3 else "info",
                title=f"{sym} 催化：{brief.title}",
                detail=brief.summary,
                metric_value=float(brief.importance),
                as_of=brief.published_at[:10],
            )
        )
    sev_rank = {"high": 0, "medium": 1, "info": 2}
    alerts.sort(key=lambda a: (sev_rank.get(a.severity, 3), a.kind))
    return alerts


def build_quick_fact(conn: sqlite3.Connection, now: datetime, symbol: str) -> QuickFactResponse:
    """Zero-404 lean Quick Fact payload (ZERO `analyze_symbol`, ZERO `val_lite`)."""
    sym = _validate_history_symbol(symbol)
    wl_entry = store.watchlist_entry(conn, sym)
    list_bucket: WatchlistBucket | None = (
        str(wl_entry["list"])  # type: ignore[assignment]
        if wl_entry is not None and str(wl_entry["list"]) in ("plan", "portfolio", "watch")
        else None
    )
    inst = store.instrument(conn, sym)
    kind = _resolve_quick_fact_kind(sym, inst)
    inst_name = str(inst["name"]) if inst is not None and inst["name"] else None
    display_name = inst_name or _KNOWN_LABELS.get(sym) or sym

    all_bars = [b for b in store.get_bars(conn, sym) if math.isfinite(b.close) and b.close > 0.0]
    series = [(b.date, b.close) for b in all_bars]
    closes = [b.close for b in all_bars]
    as_of = all_bars[-1].date if all_bars else None
    price = round(closes[-1], 4) if closes else None
    ohlcv = (
        QuickFactOhlcvModel(
            date=all_bars[-1].date,
            open=round(all_bars[-1].open, 4),
            high=round(all_bars[-1].high, 4),
            low=round(all_bars[-1].low, 4),
            close=round(all_bars[-1].close, 4),
            volume=round(all_bars[-1].volume, 2)
            if all_bars[-1].volume is not None and math.isfinite(all_bars[-1].volume)
            else None,
        )
        if all_bars
        else None
    )
    ema20_val = round(ema(closes, 20)[-1], 4) if len(closes) >= 20 else None
    ma50_val = round(sum(closes[-50:]) / 50.0, 4) if len(closes) >= 50 else None
    ma200_val = round(sum(closes[-200:]) / 200.0, 4) if len(closes) >= 200 else None
    ma200_pct_val = (
        round((price / ma200_val - 1.0) * 100.0, 2)
        if price is not None and ma200_val is not None and ma200_val > 0.0
        else None
    )
    win_52w = all_bars[-252:] if all_bars else []
    high_52w = round(max(b.high for b in win_52w), 4) if win_52w else None
    low_52w = round(min(b.low for b in win_52w), 4) if win_52w else None
    atr14_abs = _compute_atr14(all_bars)
    atr14_pct_val = _qf_round(momentum_domain.atr14_pct(all_bars), 2)
    dd_52w = market_domain.trailing_drawdown_pct(series, 252) if series else None
    vs_ema20 = (
        round((price / ema20_val - 1.0) * 100.0, 2)
        if price is not None and ema20_val is not None and ema20_val > 0.0
        else None
    )
    ret_1d = _qf_round(market_domain.change(series, 1, "pct"), 2)
    ret_1m = _qf_round(market_domain.change(series, 21, "pct"), 2)
    ret_3m = _qf_round(market_domain.change(series, 63, "pct"), 2)
    next_earn, days_to_earn = _next_earnings_countdown(conn, sym, as_of)
    sector_etf: str | None = sym if sym in _XL_SET else _resolve_sector_etf(sym, None)[0]

    sym_triggers = evaluate_watchlist_triggers(
        store.list_watchlist_triggers(conn, symbol=sym, active_only=True),
        None,
        price_fallback=price,
        ma200_pct=ma200_pct_val,
        dd_52w_pct=dd_52w,
        ret_1d_pct=ret_1d,
        days_to_earnings=days_to_earn,
    )
    sym_briefs = _recent_ticker_briefs_map(conn, now, symbol=sym).get(sym, [])
    dossier_row = store.get_active_dossier(conn, sym)
    pending_rows = store.list_pending_dossiers(conn, symbol=sym)
    pending_row = pending_rows[0] if pending_rows else None

    return QuickFactResponse(
        symbol=sym,
        name=display_name,
        kind=kind,
        list_bucket=list_bucket,
        as_of=as_of,
        price=price,
        close=price,
        ret_1d_pct=ret_1d,
        ret_1m_pct=ret_1m,
        ret_3m_pct=ret_3m,
        sector_etf=sector_etf,
        ohlcv=ohlcv,
        technicals=QuickFactTechnicalsModel(
            ema20=ema20_val,
            ma50=ma50_val,
            ma200=ma200_val,
            ma200_pct=ma200_pct_val,
            atr14=atr14_abs,
            atr14_pct=atr14_pct_val,
            high_52w=high_52w,
            low_52w=low_52w,
            dd_52w_pct=dd_52w,
            vs_ema20_pct=vs_ema20,
        ),
        next_earnings=next_earn,
        earnings_countdown_days=days_to_earn,
        has_dossier=dossier_row is not None,
        active_triggers=sym_triggers,
        system_alerts=_build_system_alerts(
            sym=sym,
            as_of=as_of,
            next_earnings=next_earn,
            days_to_earnings=days_to_earn,
            sym_triggers=sym_triggers,
            sym_briefs=sym_briefs,
            now=now,
        ),
        recent_briefs=sym_briefs,
        active_dossier_summary=build_active_dossier_summary_model(dossier_row, current_price=price),
        pending_dossier_review=(
            build_pending_dossier_review_model(
                pending_row, active_row=dossier_row, current_price=price
            )
            if pending_row is not None
            else None
        ),
    )


@router.get(
    "/api/screens/quick-fact/{symbol}",
    operation_id="getQuickFact",
    response_model=QuickFactResponse,
)
def get_quick_fact(symbol: str, request: Request, conn: ReadConn, now: Now) -> Response:
    """Zero-404 lean Quick Fact card for any symbol in `daily_bars` (stocks, ETFs, baskets)."""
    try:
        sym = _validate_history_symbol(symbol)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    cache_key = f"valuation:quick-fact:v3:{sym}:wm={_quick_fact_watermark(conn, sym)}"
    return memo.cached_response(
        request,
        conn,
        cache_key,
        lambda: build_quick_fact(conn, now, sym),
        session_day=memo.ny_session_day(now),
    )
