"""Declarative Quantitative Strategy Verification API & `target_exposure/1` Builder (v3.3-p3).

Provides the 6 HTTP endpoints defined in `docs/modules/strategies.md` §5.1 plus the single
shared service builder for `target_exposure/1` consumed identically by both HTTP
`GET /api/strategies/{id}/signal` (`PRAGMA query_only = ON`) and read-only CLI
`tb strategy signal` (guaranteeing byte-identical canonical JSON).

Hard boundaries:
- Strictly open-source pure software engine: zero broker credentials, zero account/order fields.
- Pydantic v2 `extra="forbid"` mirrors `strategy/1` for OpenAPI, while `app.domain.strategy_spec`
  remains the single source of truth for semantic validation and canonical `spec_hash`.
- `POST /api/strategies/trials` ignores any client-supplied statistics, runs inside one
  `BEGIN IMMEDIATE` transaction with post-lock UTC timestamp stamping, enforces the 4-way HTTP 409
  lock (G1–G4) + static tier/survivorship guards, and physically isolates OOS bars & event series
  from `explore` / Dev evaluation.
"""

from __future__ import annotations

import json
import math
import sqlite3
import sys
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.cli.envelope import is_stale as is_date_stale
from app.data import store
from app.deps import (
    Conn,
    Now,
    ReadConn,
    enforce_oos_peek_policy,
    get_now,
    require_write_token,
    resolve_request_actor,
)
from app.domain import events as ev
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain.bars import Bar
from app.screens import events as events_screen
from app.screens import memo

router = APIRouter()

StrategyStatus = Literal["draft", "backtested", "promoted", "unpublished", "archived"]
StrategyTrialMode = Literal["explore", "promote_check"]
StrategyActor = Literal["human", "agent"]

VERDICT_ENUMS: Mapping[str, tuple[str, str]] = {
    "descriptive": ("descriptive", "描述性试算"),
    "pass_dev": ("pass_dev", "Dev 通过"),
    "fail_dev": ("fail_dev", "Dev 未通过"),
    "fail_fdr": ("fail_fdr", "FDR 未通过"),
    "insufficient_oos": ("insufficient_oos", "OOS 样本不足"),
    "fail_oos": ("fail_oos", "OOS 未通过"),
    "promotable": ("promotable", "可晋升"),
    "error": ("error", "执行异常"),
}

OOS_STATUS_ENUMS: Mapping[str, tuple[str, str]] = {
    "oos_pass": ("oos_pass", "OOS 非矛盾通过"),
    "oos_fail": ("oos_fail", "OOS 未通过"),
    "insufficient_oos": ("insufficient_oos", "OOS 样本不足"),
    "not_evaluated": ("not_evaluated", "尚未评估 OOS"),
}


# ---------------------------------------------------------------------------
# Strict Pydantic v2 OpenAPI Mirror Models (`strategy/1` & `target_exposure/1`)
# ---------------------------------------------------------------------------


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EventExitRefInput(_StrictModel):
    event_key: str
    event_version: str
    event_spec_hash: str
    events_version: str


class PrimitiveNodeInput(_StrictModel):
    type: Literal["primitive"] = "primitive"
    kind: sp.PrimitiveKind
    symbol: str | None = None
    window: int | None = None
    fast: int | None = None
    slow: int | None = None
    lookback: int | None = None
    skip_days: int | None = None
    entry_n: int | None = None
    exit_n: int | None = None
    op: sp.CompareOp | None = None
    threshold_pct: int | None = None
    pct_lookback: int | None = None
    pct_threshold: float | None = None
    benchmark: str | None = None
    event_key: str | None = None
    event_version: str | None = None
    event_spec_hash: str | None = None
    events_version: str | None = None
    hold_days: int | None = None
    exit_event_ref: EventExitRefInput | None = None


class CombineNodeInput(_StrictModel):
    type: Literal["combine"] = "combine"
    op: sp.CombineOp
    children: list[SignalNodeInput]
    k: int | None = None


SignalNodeInput = Annotated[
    PrimitiveNodeInput | CombineNodeInput,
    Field(discriminator="type"),
]
CombineNodeInput.model_rebuild()


class UniverseSpecInput(_StrictModel):
    symbols: list[str]


class RegimeSpecInput(_StrictModel):
    mode: sp.RegimeMode = "signal"
    signal: SignalNodeInput | None = None
    votes: list[SignalNodeInput] | None = None
    exposure_ladder: list[float]


class SelectionSpecInput(_StrictModel):
    filter_signal: SignalNodeInput | None = None
    rank_by_rel_strength_benchmark: str | None = None
    rank_window: int | None = None
    top_k: int | None = None


class HysteresisSpecInput(_StrictModel):
    persist_days: int | None = None
    min_hold_days: int | None = None
    cooldown_days: int | None = None


class SizingSpecInput(_StrictModel):
    mode: sp.SizingMode
    max_single_weight: float | None = None
    vol_window: int | None = None
    target_vol_pct: int | None = None
    atr_window: int | None = None
    k_atr: float | None = None
    risk_budget_pct: float | None = None


class StopsSpecInput(_StrictModel):
    mode: sp.StopMode = "none"
    atr_window: int | None = None
    k_atr: float | None = None
    dd_threshold_pct: int | None = None
    reentry_policy: sp.ReentryPolicy = "signal_on_after_cooldown"


class ExecutionSpecInput(_StrictModel):
    fill_convention: tr.FillConvention = "next_open"
    cash_yield: tr.CashYieldMode = "US3M"
    commission_bps: float | None = None
    spread_bps: float | None = None
    slippage_bps: float | None = None
    rebalance_cadence: sp.RebalanceCadence | None = None
    rebalance_band: float | None = None


class StrategySpecInput(_StrictModel):
    schema_version: Literal["strategy/1", "strategy/2"] = "strategy/1"
    name: str
    description: str | None = ""
    category: sp.StrategyCategory = "custom"
    objective_enum: sp.ObjectiveEnum
    return_basis: tr.ReturnBasis
    universe: UniverseSpecInput
    regime: RegimeSpecInput
    selection: SelectionSpecInput | None = None
    hysteresis: HysteresisSpecInput | None = None
    sizing: SizingSpecInput
    stops: StopsSpecInput | None = None
    execution: ExecutionSpecInput | None = None


StrategySpecInput.model_rebuild()


class StrategyCreateRequest(_StrictModel):
    key: str
    spec: StrategySpecInput


class StrategyTrialCreateRequest(BaseModel):
    """Server-computed trial request. Any client-supplied stats/p_value/verdict are ignored."""

    strategy_id: int | None = None
    spec: StrategySpecInput | None = None
    mode: StrategyTrialMode = "explore"
    actor: StrategyActor = "human"
    actor_id: str | None = None
    expected_peeks_used: int | None = None


class EnumItemModel(_StrictModel):
    code: str
    label: str


class ReferenceStopModel(_StrictModel):
    type: Literal["atr_trail"]
    level_raw: float
    hwm_raw: float
    trigger_basis: Literal["close"]
    price_basis_enum: EnumItemModel
    valid_for_session: str
    atr_value: float
    atr_window: int
    k_atr: float


class TargetExposureLegModel(_StrictModel):
    symbol: str
    weight: float
    prev_weight: float | None
    state: EnumItemModel
    reason_codes: list[EnumItemModel]
    reference_stop: ReferenceStopModel | None


class TargetExposureTrialModel(_StrictModel):
    trial_id: int
    ledger_head_hash: str
    verdict_enum: EnumItemModel
    oos_status_enum: EnumItemModel
    evidence_grade: str | None
    peeks_used: int
    promoted: bool
    promoted_at: str | None


class CostAssumptionsModel(_StrictModel):
    commission_bps: float
    spread_bps: float
    slippage_bps: float
    cash_yield: tr.CashYieldMode


class TargetExposureSignalResponse(_StrictModel):
    """Exact bare `target_exposure/1` contract response (`docs/modules/strategies.md` §5.2)."""

    schema_version: Literal["target_exposure/1"]
    producer: Literal["tradingboard"]
    engine_version: str
    protocol_version: str
    stability: Literal["experimental", "stable"]
    strategy_id: str
    strategy_spec_hash: str
    data_hash: str | None
    return_basis: tr.ReturnBasis
    return_basis_enum: EnumItemModel
    data_as_of: str | None
    signal_for_session: str | None
    signal_basis: Literal["close"]
    fill_convention: tr.FillConvention
    stale: bool
    complete: bool
    actionable: bool
    missing_reasons: list[EnumItemModel]
    sleeve_exposure: float | None
    prev_sleeve_exposure: float | None
    legs: list[TargetExposureLegModel]
    trial: TargetExposureTrialModel | None
    cost_assumptions: CostAssumptionsModel


class StrategyTrialModel(BaseModel):
    id: int
    created_at: str
    engine_version: str
    protocol_version: str
    spec_hash: str
    hypothesis_family: str
    objective_enum: sp.ObjectiveEnum
    mode: StrategyTrialMode
    actor: StrategyActor
    actor_id: str | None = None
    strategy_id: int | None = None
    data_fingerprint: str
    data_tier: tr.DataTier
    survivorship_unverified: bool
    dev_start: str | None = None
    dev_end: str | None = None
    oos_start: str
    oos_end: str | None = None
    n_sessions_dev: int | None = None
    n_sessions_oos: int | None = None
    stat_obs: float | None = None
    p_value: float | None = None
    n_perm: int | None = None
    perm_seed: str | None = None
    is_first_for_hash: bool
    fdr_m: int | None = None
    fdr_threshold: float | None = None
    fdr_pass: bool | None = None
    dev_pass: bool | None = None
    oos_pass: bool | None = None
    oos_peek_count: int
    verdict: str
    evidence_grade: str | None = None
    lineage: dict[str, Any]
    python_version: str
    report: dict[str, Any]
    prev_row_hash: str | None = None
    row_hash: str


class StrategyFamilyFdrSummaryModel(BaseModel):
    hypothesis_family: str
    n_specs: int
    simes_p: float
    rank: int
    bh_threshold: float
    q_value: float
    passed: bool
    oos_peek_count: int
    oos_contaminated: bool
    promoted_spec_hash: str | None = None


class StrategyTrialsListResponse(BaseModel):
    engine_version: str
    protocol_version: str
    oos_start: str
    chain_valid: bool
    chain_errors: list[str]
    fdr_m_families: int
    fdr_passing_families: int
    families: list[StrategyFamilyFdrSummaryModel]
    trials: list[StrategyTrialModel]


class StrategyRecordModel(BaseModel):
    id: int
    key: str
    version: int
    spec_hash: str
    status: StrategyStatus
    definition: dict[str, Any]
    objective_enum: sp.ObjectiveEnum
    return_basis: tr.ReturnBasis
    data_tier: tr.DataTier
    survivorship_unverified: bool
    hypothesis_family: str | None = None
    promotable_trial_id: int | None = None
    latest_trial: StrategyTrialModel | None = None
    latest_report: dict[str, Any] | None = None
    live_fdr_passed: bool | None = None
    live_fdr_q: float | None = None
    lineage_peeks_used: int = 0
    oos_peeks_remaining: int = verify_core.MAX_OOS_PEEKS_UNCONTAMINATED
    promote_eligible: bool = False
    promote_block_code: str | None = None
    promote_block_reason: str | None = None
    promote_recheck_after: str | None = None
    created_at: str
    updated_at: str


class StrategyListResponse(BaseModel):
    engine_version: str
    protocol_version: str
    oos_start: str
    chain_valid: bool
    chain_errors: list[str]
    fdr_m_families: int
    fdr_passing_families: int
    items: list[StrategyRecordModel]


class StrategyTrialResponse(BaseModel):
    trial: StrategyTrialModel
    strategy: StrategyRecordModel | None = None
    fdr_m_families: int
    fdr_passing_families: int
    current_family_fdr: StrategyFamilyFdrSummaryModel | None = None


# ---------------------------------------------------------------------------
# Helpers: Spec Serialization, Key Validation, MarketDataBundle Loader
# ---------------------------------------------------------------------------


def _spec_input_to_raw_dict(inp: StrategySpecInput) -> dict[str, Any]:
    raw = inp.model_dump(exclude_unset=True)
    if "schema_version" not in raw:
        raw["schema_version"] = inp.schema_version
    else:
        pass
    return raw


def spec_to_full_dict(spec: sp.StrategySpec) -> dict[str, Any]:
    """Serialize `StrategySpec` preserving display fields + canonical semantic fields."""
    sem = sp.semantic_spec_dict(spec)
    return {
        "schema_version": sem["schema_version"],
        "name": spec.name,
        "description": spec.description,
        "category": spec.category,
        "objective_enum": sem["objective_enum"],
        "return_basis": sem["return_basis"],
        "universe": sem["universe"],
        "regime": sem["regime"],
        "selection": sem["selection"],
        "hysteresis": sem["hysteresis"],
        "sizing": sem["sizing"],
        "stops": sem["stops"],
        "execution": sem["execution"],
    }


_KEY_FORBIDDEN_TOKENS = frozenset(
    {
        "buy",
        "sell",
        "order",
        "orders",
        "shares",
        "qty",
        "quantity",
        "notional",
        "account",
        "broker",
        "ibkr",
    }
)


def _validate_strategy_key(raw_key: str) -> str:
    cleaned = raw_key.strip()
    if not cleaned or sp.EVENT_KEY_RE.fullmatch(cleaned) is None:
        raise ValueError(
            f"策略 key 非法：{raw_key!r}（仅允许小写字母/数字开头，含 a-z0-9_.-，长度 1..64）"
        )
    else:
        pass
    if sp.LOCAL_PATH_RE.search(cleaned) is not None:
        raise ValueError("策略 key 禁止包含本机绝对路径或私有目录标记")
    else:
        pass
    tokens = [tok for tok in cleaned.replace("-", "_").replace(".", "_").split("_") if tok]
    if sp.FORBIDDEN_ENGLISH_RE.search(cleaned) is not None or any(
        tok in _KEY_FORBIDDEN_TOKENS for tok in tokens
    ):
        raise ValueError("策略 key 禁止包含交易指令或账户/券商词汇")
    else:
        pass
    return cleaned


def validate_optional_iso_day(raw: str | None, *, param_name: str = "as_of") -> str | None:
    """Strictly validate an optional `YYYY-MM-DD` date parameter."""
    if raw is None:
        return None
    else:
        pass
    cleaned = raw.strip()
    if not cleaned:
        return None
    else:
        pass
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"{param_name} 必须为合法日期 YYYY-MM-DD，收到 {raw!r}") from exc
    if parsed.isoformat() != cleaned:
        raise ValueError(f"{param_name} 必须为规范 YYYY-MM-DD 日期，收到 {raw!r}")
    else:
        return cleaned


_DEV_FP_CACHE_MAX = 256
_DEV_FP_CACHE_LOCK = threading.Lock()
_DevFpCacheKey = tuple[str, memo.Stamp, str, int]
_DevFpCacheVal = tuple[str, str, str | None]
_DEV_FP_CACHE: OrderedDict[_DevFpCacheKey, _DevFpCacheVal] = OrderedDict()


def clear_strategy_dev_cache() -> None:
    """Clear the bounded in-process Dev fingerprint cache (used by tests & invalidation)."""
    with _DEV_FP_CACHE_LOCK:
        _DEV_FP_CACHE.clear()


def _invalidate_strategy_caches(conn: sqlite3.Connection) -> None:
    """Drop cached strategy list/item views (and cross-table event peek views) after writes."""
    memo.invalidate(conn, "strategies")
    memo.invalidate(conn, "strategy")
    memo.invalidate(conn, "events")
    clear_strategy_dev_cache()


def _strategies_db_watermark(conn: sqlite3.Connection) -> tuple[int, str, str, str, int]:
    """Cheap index-backed watermark guarding against direct out-of-band & DDL mutations."""
    sv_row = conn.execute("PRAGMA schema_version").fetchone()
    schema_ver = int(sv_row[0]) if sv_row is not None else 0
    row = conn.execute(
        "SELECT "
        "(SELECT COUNT(*) FROM strategies), "
        "(SELECT COALESCE(MAX(updated_at), '') FROM strategies), "
        "(SELECT COALESCE(MAX(id), 0) FROM strategy_trials), "
        "(SELECT COALESCE(MAX(id), 0) FROM event_trials)"
    ).fetchone()
    if row is None:
        return (0, "", "0", "0", schema_ver)
    else:
        return (int(row[0]), str(row[1]), str(row[2]), str(row[3]), schema_ver)


@dataclass
class _StrategyReadContext:
    """Request-local shared cache deduplicating SQLite reads across strategy rows."""

    bars_by_symbol: dict[str, list[Bar]] = field(default_factory=dict)
    dividends_by_symbol: dict[str, list[tuple[str, float]]] = field(default_factory=dict)
    coverage_by_symbol: dict[str, tuple[str, str, str] | None] = field(default_factory=dict)
    instrument_kinds: dict[str, str | None] = field(default_factory=dict)
    us3m_series: list[tuple[str, float]] | None = None
    us3m_bars: list[Bar] | None = None
    event_watermark_id: int | None = None
    latest_event_specs: (
        tuple[dict[str, ev.EventSpec], dict[str, int], dict[tuple[str, int], ev.EventSpec]] | None
    ) = None
    latest_trials_by_hash: dict[str, sqlite3.Row | None] | None = None
    promotable_trials_by_hash: dict[str, sqlite3.Row | None] | None = None

    def get_bars(self, conn: sqlite3.Connection, symbol: str) -> list[Bar]:
        if symbol not in self.bars_by_symbol:
            self.bars_by_symbol[symbol] = store.get_bars(conn, symbol)
        else:
            pass
        return self.bars_by_symbol[symbol]

    def preload_symbols(
        self,
        conn: sqlite3.Connection,
        symbols: Sequence[str],
        *,
        need_dividends: bool,
        need_us3m: bool,
    ) -> None:
        missing_bars = [s for s in dict.fromkeys(symbols) if s not in self.bars_by_symbol]
        if missing_bars:
            for sym in missing_bars:
                self.bars_by_symbol[sym] = []
            rows = conn.execute(
                "SELECT symbol, date, open, high, low, close, volume FROM daily_bars "
                "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)) "
                "ORDER BY symbol, date",
                (json.dumps(missing_bars),),
            )
            for r in rows:
                self.bars_by_symbol[str(r[0])].append(Bar(r[1], r[2], r[3], r[4], r[5], r[6]))
        else:
            pass

        missing_kinds = [s for s in dict.fromkeys(symbols) if s not in self.instrument_kinds]
        if missing_kinds:
            for sym in missing_kinds:
                self.instrument_kinds[sym] = None
            krows = conn.execute(
                "SELECT symbol, kind FROM instruments "
                "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?))",
                (json.dumps(missing_kinds),),
            )
            for kr in krows:
                self.instrument_kinds[str(kr[0])] = str(kr[1]) if kr[1] is not None else None
        else:
            pass

        if need_dividends:
            missing_divs = [s for s in dict.fromkeys(symbols) if s not in self.dividends_by_symbol]
            if missing_divs:
                for sym in missing_divs:
                    self.dividends_by_symbol[sym] = []
                    self.coverage_by_symbol[sym] = None
                drows = conn.execute(
                    "SELECT symbol, ex_date, cash_amount FROM dividends "
                    "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)) "
                    "ORDER BY symbol, ex_date",
                    (json.dumps(missing_divs),),
                )
                for dr in drows:
                    self.dividends_by_symbol[str(dr[0])].append((str(dr[1]), float(dr[2])))
                crows = conn.execute(
                    "SELECT symbol, synced_from, synced_to, source FROM dividend_coverage "
                    "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?))",
                    (json.dumps(missing_divs),),
                )
                for cr in crows:
                    self.coverage_by_symbol[str(cr[0])] = (
                        str(cr[1]),
                        str(cr[2]),
                        str(cr[3]),
                    )
            else:
                pass
        else:
            pass

        if need_us3m:
            if self.us3m_series is None:
                self.us3m_series = store.get_series(conn, "US3M")
            else:
                pass
            if self.us3m_bars is None:
                self.us3m_bars = self.get_bars(conn, "US3M")
            else:
                pass
        else:
            pass

    def get_dividends(
        self, conn: sqlite3.Connection, symbol: str, *, end_date: str | None = None
    ) -> list[tuple[str, float]]:
        if symbol not in self.dividends_by_symbol:
            self.dividends_by_symbol[symbol] = store.get_dividends(conn, symbol)
        else:
            pass
        all_divs = self.dividends_by_symbol[symbol]
        if end_date is None:
            return all_divs
        else:
            return [(d, amt) for d, amt in all_divs if d <= end_date]

    def get_dividend_coverage(
        self, conn: sqlite3.Connection, symbol: str
    ) -> tuple[str, str, str] | None:
        if symbol not in self.coverage_by_symbol:
            self.coverage_by_symbol[symbol] = store.get_dividend_coverage(conn, symbol)
        else:
            pass
        return self.coverage_by_symbol[symbol]

    def get_instrument_kind(self, conn: sqlite3.Connection, symbol: str) -> str | None:
        if symbol not in self.instrument_kinds:
            self.instrument_kinds[symbol] = store.instrument_kind(conn, symbol)
        else:
            pass
        return self.instrument_kinds[symbol]

    def get_us3m_series(self, conn: sqlite3.Connection) -> list[tuple[str, float]]:
        if self.us3m_series is None:
            self.us3m_series = store.get_series(conn, "US3M")
        else:
            pass
        return self.us3m_series

    def get_us3m_bars(self, conn: sqlite3.Connection) -> list[Bar]:
        if self.us3m_bars is None:
            self.us3m_bars = self.get_bars(conn, "US3M")
        else:
            pass
        return self.us3m_bars

    def get_event_watermark_id(self, conn: sqlite3.Connection) -> int:
        if self.event_watermark_id is None:
            tail = conn.execute("SELECT id FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
            self.event_watermark_id = int(tail["id"]) if tail is not None else 0
        else:
            pass
        return self.event_watermark_id

    def get_latest_event_specs(
        self, conn: sqlite3.Connection
    ) -> tuple[dict[str, ev.EventSpec], dict[str, int], dict[tuple[str, int], ev.EventSpec]]:
        if self.latest_event_specs is None:
            self.latest_event_specs = events_screen._latest_specs_and_versions(conn)
        else:
            pass
        return self.latest_event_specs

    def preload_strategy_trials(
        self,
        conn: sqlite3.Connection,
        spec_hashes: Sequence[str],
        *,
        chain_ok: bool,
    ) -> None:
        unique = list(dict.fromkeys(spec_hashes))
        latest_map: dict[str, sqlite3.Row | None] = {h: None for h in unique}
        prom_map: dict[str, sqlite3.Row | None] = {h: None for h in unique}
        if unique:
            all_rows = conn.execute(
                "SELECT * FROM strategy_trials "
                "WHERE protocol_version = ? "
                "AND spec_hash IN (SELECT DISTINCT value FROM json_each(?)) "
                "ORDER BY id DESC",
                (sp.STRATEGY_PROTOCOL_VERSION, json.dumps(unique)),
            ).fetchall()
            for tr_row in all_rows:
                sh = str(tr_row["spec_hash"])
                if latest_map.get(sh) is None:
                    latest_map[sh] = tr_row
                else:
                    pass
                if (
                    chain_ok
                    and prom_map.get(sh) is None
                    and str(tr_row["oos_start"]) == verify_core.FINAL_OOS_START
                    and str(tr_row["verdict"]) == "promotable"
                    and str(tr_row["mode"]) == "promote_check"
                    and tr_row["dev_pass"] == 1
                    and tr_row["fdr_pass"] == 1
                    and tr_row["oos_pass"] == 1
                    and str(tr_row["data_tier"]) == "tradeable_etf"
                    and tr_row["survivorship_unverified"] == 0
                    and str(tr_row["evidence_grade"]) == "dev_significant_oos_consistent"
                ):
                    prom_map[sh] = tr_row
                else:
                    pass
        else:
            pass
        self.latest_trials_by_hash = latest_map
        self.promotable_trials_by_hash = prom_map


def resolve_universe_tiers_and_survivorship(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    ctx: _StrategyReadContext | None = None,
) -> tuple[dict[str, tr.DataTier], tr.DataTier, bool]:
    """Classify each universe symbol from `instruments.kind` (fail-closed for non-ETF)."""
    tiers: dict[str, tr.DataTier] = {}
    survivorship_unverified = False
    for sym in spec.universe.symbols:
        kind = (
            ctx.get_instrument_kind(conn, sym)
            if ctx is not None
            else store.instrument_kind(conn, sym)
        )
        if kind == "etf":
            tiers[sym] = "tradeable_etf"
        elif kind == "stock":
            tiers[sym] = "tradeable_etf"
            survivorship_unverified = True
        else:
            tiers[sym] = "untradeable_index"
    agg_tier = sv.resolve_strategy_data_tier(tiers)
    return tiers, agg_tier, survivorship_unverified


def _collect_spec_event_ref_tuples(spec: sp.StrategySpec) -> list[tuple[str, str, str, str]]:
    """Return sorted unique `(event_key, event_version, event_spec_hash, events_version)` refs."""
    raw_refs: dict[tuple[str, str, str, str], None] = {}
    for node in store._collect_spec_primitives(spec):
        if node.kind == "event_ref" and node.event_key is not None:
            raw_refs[
                (
                    node.event_key,
                    str(node.event_version or ""),
                    str(node.event_spec_hash or ""),
                    str(node.events_version or ""),
                )
            ] = None
            if node.exit_event_ref is not None:
                ex = node.exit_event_ref
                raw_refs[
                    (ex.event_key, ex.event_version, ex.event_spec_hash, ex.events_version)
                ] = None
            else:
                pass
        else:
            pass
    return sorted(raw_refs.keys())


def _resolve_event_spec_and_meta(
    conn: sqlite3.Connection,
    *,
    event_key: str,
    event_version: str,
    event_spec_hash: str,
    events_version: str,
    latest_specs: Mapping[str, ev.EventSpec],
    by_kv: Mapping[tuple[str, int], ev.EventSpec],
    require_ledger: bool,
) -> tuple[ev.EventSpec, dict[str, ev.EventSpec], sp.EventOrthogonalityMeta] | None:
    """Resolve pinned upstream event definition + orthogonality metadata from ledger/store."""
    trial_row = conn.execute(
        "SELECT spec_json, hypothesis_family FROM event_trials "
        "WHERE events_version = ? AND spec_hash = ? ORDER BY id ASC LIMIT 1",
        (events_version, event_spec_hash),
    ).fetchone()

    ev_spec: ev.EventSpec | None = None
    fam_name: str | None = None
    if trial_row is not None:
        fam_name = str(trial_row["hypothesis_family"])
        try:
            parsed = ev.spec_from_dict(json.loads(str(trial_row["spec_json"])))
        except (ValueError, json.JSONDecodeError):
            parsed = None
        if parsed is not None and parsed.key == event_key:
            ev_spec = parsed
        else:
            return None
    elif not require_ledger:
        cand = by_kv.get((event_key, int(event_version))) if event_version.isdigit() else None
        if cand is None:
            cand = latest_specs.get(event_key)
        else:
            pass
        if cand is None:
            return None
        else:
            ev_spec = cand
            fam_name = f"unregistered:{cand.key}"
    else:
        return None

    # Resolve transitive sub-event definitions (if any) and verify hash matches pinned hash.
    sub_refs: dict[str, ev.EventSpec] = dict(latest_specs)
    try:
        actual_hash = ev.compute_spec_hash(ev_spec, referenced_events=sub_refs)
    except ValueError:
        return None
    if actual_hash != event_spec_hash:
        return None
    else:
        pass

    roots = ev.spec_reading_roots(ev_spec, referenced_events=sub_refs)
    cat = ev_spec.category or ev.infer_event_category(ev_spec.conditions)
    meta = sp.EventOrthogonalityMeta(
        event_key=ev_spec.key,
        category=cat,
        hypothesis_family=fam_name or f"unregistered:{ev_spec.key}",
        reading_roots=roots,
    )
    return ev_spec, sub_refs, meta


def _check_upstream_events_not_drifted(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
) -> tuple[bool, str | None]:
    """Verify pinned `event_ref`s exist in `event_trials`, pass Dev+FDR, and have not drifted."""
    ref_tuples = _collect_spec_event_ref_tuples(spec)
    if not ref_tuples:
        return True, None
    else:
        pass
    tail = conn.execute("SELECT id FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
    wm_id = int(tail["id"]) if tail is not None else 0
    latest_specs, latest_versions, by_kv = events_screen._latest_specs_and_versions(conn)
    for ek, ever_str, esh, evs_ver in ref_tuples:
        resolved = _resolve_event_spec_and_meta(
            conn,
            event_key=ek,
            event_version=ever_str,
            event_spec_hash=esh,
            events_version=evs_ver,
            latest_specs=latest_specs,
            by_kv=by_kv,
            require_ledger=True,
        )
        if resolved is None:
            return False, f"上游引用事件 {ek}（{esh[:12]}）缺少匹配账本定义或哈希漂移"
        else:
            pass
        if not store._upstream_event_has_verified_dev_fdr(
            conn,
            event_spec_hash=esh,
            events_version=evs_ver,
            watermark_id=wm_id,
        ):
            return False, f"上游引用事件 {ek}（{esh[:12]}）未通过 Dev + FDR 校验"
        else:
            pass
        latest_ver = latest_versions.get(ek)
        if latest_ver is not None and str(latest_ver) != str(ever_str):
            return (
                False,
                f"上游引用事件 {ek} 版本已漂移（锁定 v{ever_str}，库内最新 v{latest_ver}）",
            )
        else:
            pass
    return True, None


def load_strategy_market_bundle(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    as_of: str | None = None,
    max_bar_date_exclusive: str | None = None,
    event_cutoff: str | None = None,
    require_event_ledger: bool = True,
    ctx: _StrategyReadContext | None = None,
) -> tuple[eng.MarketDataBundle, tr.DataTier, bool]:
    """Load point-in-time `MarketDataBundle` from SQLite without touching post-cutoff rows."""
    req_syms = sp.referenced_symbols(spec)
    bars_by_sym: dict[str, list[Bar]] = {}
    divs_by_sym: dict[str, dict[str, float]] = {}
    cov_by_sym: dict[str, tr.DividendCoverageWindow | None] = {}

    for sym in req_syms:
        raw_bars = ctx.get_bars(conn, sym) if ctx is not None else store.get_bars(conn, sym)
        filtered: list[Bar] = []
        for b in raw_bars:
            if (as_of is not None and b.date > as_of) or (
                max_bar_date_exclusive is not None and b.date >= max_bar_date_exclusive
            ):
                continue
            else:
                filtered.append(b)
        bars_by_sym[sym] = filtered

        if spec.return_basis == "total_return":
            raw_divs = (
                ctx.get_dividends(conn, sym, end_date=as_of)
                if ctx is not None
                else store.get_dividends(conn, sym, end_date=as_of)
            )
            divs_by_sym[sym] = {
                d: amt
                for d, amt in raw_divs
                if max_bar_date_exclusive is None or d < max_bar_date_exclusive
            }
            raw_cov = (
                ctx.get_dividend_coverage(conn, sym)
                if ctx is not None
                else store.get_dividend_coverage(conn, sym)
            )
            if raw_cov is None:
                cov_by_sym[sym] = None
            else:
                c_from, c_to, _ = raw_cov
                eff_to = c_to
                if as_of is not None and eff_to > as_of:
                    eff_to = as_of
                else:
                    pass
                if max_bar_date_exclusive is not None and eff_to >= max_bar_date_exclusive:
                    eff_to = (
                        date.fromisoformat(max_bar_date_exclusive)
                        .fromordinal(date.fromisoformat(max_bar_date_exclusive).toordinal() - 1)
                        .isoformat()
                    )
                else:
                    pass
                if c_from > eff_to:
                    cov_by_sym[sym] = None
                else:
                    cov_by_sym[sym] = tr.DividendCoverageWindow(
                        synced_from=c_from, synced_to=eff_to
                    )
        else:
            divs_by_sym[sym] = {}
            cov_by_sym[sym] = None

    us3m_fixings: list[tuple[str, float]] = []
    if spec.execution.cash_yield == "US3M":
        us3m_by_date: dict[str, float] = {}
        raw_us3m_series = (
            ctx.get_us3m_series(conn) if ctx is not None else store.get_series(conn, "US3M")
        )
        for d, v in raw_us3m_series:
            if (as_of is not None and d > as_of) or (
                max_bar_date_exclusive is not None and d >= max_bar_date_exclusive
            ):
                continue
            else:
                val = float(v)
                if math.isfinite(val):
                    us3m_by_date[d] = val
                else:
                    pass
        raw_us3m_bars = ctx.get_us3m_bars(conn) if ctx is not None else store.get_bars(conn, "US3M")
        for b in raw_us3m_bars:
            if (as_of is not None and b.date > as_of) or (
                max_bar_date_exclusive is not None and b.date >= max_bar_date_exclusive
            ):
                continue
            else:
                close_val = float(b.close)
                if math.isfinite(close_val):
                    us3m_by_date[b.date] = close_val
                else:
                    pass
        us3m_fixings = sorted(us3m_by_date.items())
    else:
        pass

    symbol_tiers, agg_tier, survivorship_unverified = resolve_universe_tiers_and_survivorship(
        conn, spec, ctx=ctx
    )

    # Resolve & causally evaluate any referenced upstream events strictly <= effective cutoff.
    event_timelines: dict[str, dict[str, str | None]] = {}
    event_metadata: dict[str, sp.EventOrthogonalityMeta] = {}
    ref_tuples = _collect_spec_event_ref_tuples(spec)
    if ref_tuples:
        common_dates_set: set[str] | None = None
        for sym in req_syms:
            s_dates = {b.date for b in bars_by_sym.get(sym, ())}
            if common_dates_set is None:
                common_dates_set = s_dates
            else:
                common_dates_set &= s_dates
        eval_cal = sorted(common_dates_set) if common_dates_set else []
        eff_ev_cut = event_cutoff if event_cutoff is not None else as_of
        if eff_ev_cut is not None:
            eval_cal = [d for d in eval_cal if d <= eff_ev_cut]
        else:
            pass

        latest_specs, _, by_kv = (
            ctx.get_latest_event_specs(conn)
            if ctx is not None
            else events_screen._latest_specs_and_versions(conn)
        )
        resolved_entries: list[
            tuple[str, ev.EventSpec, dict[str, ev.EventSpec], sp.EventOrthogonalityMeta]
        ] = []
        needed_readings: set[str] = set()
        for ek, ever_str, esh, evs_ver in ref_tuples:
            res = _resolve_event_spec_and_meta(
                conn,
                event_key=ek,
                event_version=ever_str,
                event_spec_hash=esh,
                events_version=evs_ver,
                latest_specs=latest_specs,
                by_kv=by_kv,
                require_ledger=require_event_ledger,
            )
            if res is None:
                continue
            else:
                ev_spec, sub_refs, meta = res
                event_metadata[ek] = meta
                resolved_entries.append((ek, ev_spec, sub_refs, meta))
                needed_readings.update(events_screen._collect_needed_readings(ev_spec, sub_refs))

        if resolved_entries and eval_cal:
            series_keys, _ = events_screen.catalog_keys()
            ev_inputs = events_screen.load_event_inputs(
                conn,
                needed_readings=frozenset(needed_readings),
                include_regime_channels=False,
            )
            # Physically truncate all upstream series & states strictly <= eff_ev_cut.
            if eff_ev_cut is not None:
                cut_series = {
                    k: [(d, v) for d, v in pts if d <= eff_ev_cut]
                    for k, pts in ev_inputs.series.items()
                }
                cut_states = {
                    k: [(d, st) for d, st in pts if d <= eff_ev_cut]
                    for k, pts in ev_inputs.states.items()
                }
            else:
                cut_series = ev_inputs.series
                cut_states = ev_inputs.states

            for ek, ev_spec, sub_refs, _ in resolved_entries:
                try:
                    statuses, _ = ev.evaluate_event_series(
                        ev_spec,
                        calendar=eval_cal,
                        series=cut_series,
                        states=cut_states,
                        cadences=ev_inputs.cadences,
                        avail_rules=ev_inputs.avail_rules,
                        eligible_series=series_keys,
                        state_members=ev_inputs.state_members,
                        referenced_events=sub_refs,
                        as_of=eff_ev_cut or eval_cal[-1],
                    )
                except ValueError:
                    continue
                event_timelines[ek] = {d: st for d, st in statuses}
        else:
            pass
    else:
        pass

    bundle = eng.MarketDataBundle(
        bars_by_symbol=bars_by_sym,
        dividends_by_symbol=divs_by_sym,
        coverage_by_symbol=cov_by_sym,
        us3m_fixings=tuple(us3m_fixings),
        event_timelines=event_timelines,
        event_metadata=event_metadata,
        symbol_data_tiers=symbol_tiers,
    )
    return bundle, agg_tier, survivorship_unverified


def _latest_common_bar_date(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    ctx: _StrategyReadContext | None = None,
) -> str | None:
    """Return latest common trading date across all referenced symbols of `spec`."""
    req_syms = sp.referenced_symbols(spec)
    common: set[str] | None = None
    for sym in req_syms:
        raw_bars = ctx.get_bars(conn, sym) if ctx is not None else store.get_bars(conn, sym)
        dates = {b.date for b in raw_bars}
        if common is None:
            common = dates
        else:
            common &= dates
    return max(common) if common else None


def _compute_dev_cutoff_from_bars(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    as_of: str | None = None,
    oos_start: str = verify_core.FINAL_OOS_START,
    ctx: _StrategyReadContext | None = None,
) -> tuple[str, int]:
    """Compute `(dev_scored_end, n_purge)` strictly from pre-OOS daily bars."""
    req_syms = sp.referenced_symbols(spec)
    bars_only: dict[str, list[Bar]] = {}
    for sym in req_syms:
        raw_bars = ctx.get_bars(conn, sym) if ctx is not None else store.get_bars(conn, sym)
        bars_only[sym] = [
            b for b in raw_bars if b.date < oos_start and (as_of is None or b.date <= as_of)
        ]
    mini_bundle = eng.MarketDataBundle(bars_by_symbol=bars_only)
    return sv.resolve_dev_scored_cutoff(spec, mini_bundle, oos_start=oos_start)


def _cached_dev_fingerprint(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    spec_hash: str,
    wm_id: int,
    ctx: _StrategyReadContext | None = None,
    db_path: str | None = None,
    db_stamp: memo.Stamp | None = None,
) -> tuple[str, str, str | None]:
    """Compute or retrieve immutable Dev `(dev_end, dev_fp, latest_common_date)`."""
    eff_path = memo._db_file(conn) if db_path is None else db_path
    cache_key: _DevFpCacheKey | None = None
    if eff_path:
        eff_stamp = memo._stamp(conn, eff_path) if db_stamp is None else db_stamp
        cache_key = (eff_path, eff_stamp, spec_hash, wm_id)
        with _DEV_FP_CACHE_LOCK:
            hit = _DEV_FP_CACHE.get(cache_key)
            if hit is not None:
                _DEV_FP_CACHE.move_to_end(cache_key)
                return hit
            else:
                pass
    else:
        pass

    latest_common = _latest_common_bar_date(conn, spec, ctx=ctx)
    dev_end, _ = _compute_dev_cutoff_from_bars(conn, spec, ctx=ctx)
    dev_bundle, _, _ = load_strategy_market_bundle(
        conn,
        spec,
        max_bar_date_exclusive=verify_core.FINAL_OOS_START,
        event_cutoff=dev_end,
        require_event_ledger=True,
        ctx=ctx,
    )
    dev_fp = sv.compute_strategy_data_fingerprint(
        spec,
        dev_bundle,
        oos_start=verify_core.FINAL_OOS_START,
        dev_end_date=dev_end,
    )
    result: _DevFpCacheVal = (dev_end, dev_fp, latest_common)
    if cache_key is not None:
        with _DEV_FP_CACHE_LOCK:
            _DEV_FP_CACHE[cache_key] = result
            _DEV_FP_CACHE.move_to_end(cache_key)
            while len(_DEV_FP_CACHE) > _DEV_FP_CACHE_MAX:
                _DEV_FP_CACHE.popitem(last=False)
    else:
        pass
    return result


# ---------------------------------------------------------------------------
# Single Shared `target_exposure/1` Builder (HTTP /signal & CLI `tb strategy signal`)
# ---------------------------------------------------------------------------


def _verdict_enum_dict(verdict: str) -> dict[str, str]:
    pair = VERDICT_ENUMS.get(verdict)
    if pair is None:
        return {"code": "error", "label": "执行异常"}
    else:
        return {"code": pair[0], "label": pair[1]}


def _oos_status_enum_dict(trial_row: sqlite3.Row) -> dict[str, str]:
    verdict = str(trial_row["verdict"])
    oos_pass = trial_row["oos_pass"]
    if oos_pass == 1:
        pair = OOS_STATUS_ENUMS["oos_pass"]
    elif verdict == "insufficient_oos":
        pair = OOS_STATUS_ENUMS["insufficient_oos"]
    elif verdict == "fail_oos":
        pair = OOS_STATUS_ENUMS["oos_fail"]
    else:
        pair = OOS_STATUS_ENUMS["not_evaluated"]
    return {"code": pair[0], "label": pair[1]}


def build_target_exposure_signal(
    conn: sqlite3.Connection,
    *,
    spec: sp.StrategySpec,
    strategy_row: sqlite3.Row | None,
    as_of: str | None,
    now: datetime,
) -> dict[str, Any]:
    """Build exact `target_exposure/1` dict shared byte-for-byte by HTTP & CLI."""
    validated_as_of = validate_optional_iso_day(as_of)
    spec_hash = spec.spec_hash()
    strategy_id_label = (
        f"{strategy_row['key']}_v{strategy_row['version']}"
        if strategy_row is not None
        else f"spec_{spec_hash[:12]}"
    )

    bundle, _, _ = load_strategy_market_bundle(
        conn,
        spec,
        as_of=validated_as_of,
        require_event_ledger=True,
    )
    snap = eng.evaluate_strategy_signal(spec, bundle, as_of=validated_as_of)

    chain_ok, _ = store.verify_strategy_trial_chain(conn)
    trial_payload: dict[str, Any] | None = None
    promoted_verified = False

    if chain_ok:
        prom_trial = store.find_promotable_strategy_trial(conn, spec_hash=spec_hash)
        trial_row = (
            prom_trial
            if prom_trial is not None
            else store.get_latest_strategy_trial_for_hash(conn, spec_hash)
        )
        head_hash = store.get_strategy_ledger_head_hash(conn)
        if trial_row is not None and head_hash is not None:
            refs_ok, _ = _check_upstream_events_not_drifted(conn, spec)
            promoted_verified = bool(
                strategy_row is not None
                and str(strategy_row["status"]) == "promoted"
                and prom_trial is not None
                and refs_ok
            )
            raw_peeks = int(trial_row["oos_peek_count"])
            peeks_clamped = max(0, min(verify_core.MAX_OOS_PEEKS_UNCONTAMINATED, raw_peeks))
            trial_payload = {
                "trial_id": int(trial_row["id"]),
                "ledger_head_hash": sp.format_sha256_prefixed(head_hash),
                "verdict_enum": _verdict_enum_dict(str(trial_row["verdict"])),
                "oos_status_enum": _oos_status_enum_dict(trial_row),
                "evidence_grade": (
                    str(trial_row["evidence_grade"])
                    if trial_row["evidence_grade"] is not None
                    else None
                ),
                "peeks_used": peeks_clamped,
                "promoted": promoted_verified,
                "promoted_at": (
                    str(strategy_row["updated_at"])
                    if promoted_verified and strategy_row is not None
                    else None
                ),
            }
        else:
            pass
    else:
        pass

    ref_day = (
        validated_as_of if validated_as_of is not None else now.astimezone(UTC).date().isoformat()
    )
    if snap.data_as_of is None:
        stale_flag = True
    else:
        stale_flag = is_date_stale(snap.data_as_of, ref_day, cadence="daily")

    if snap.complete:
        legs_out: list[dict[str, Any]] = []
        for leg in snap.legs:
            ref_stop_out: dict[str, Any] | None = None
            if leg.reference_stop is not None:
                rs = leg.reference_stop
                ref_stop_out = {
                    "type": rs.type,
                    "level_raw": float(rs.level_raw),
                    "hwm_raw": float(rs.hwm_raw),
                    "trigger_basis": rs.trigger_basis,
                    "price_basis_enum": {
                        "code": rs.price_basis_enum.code,
                        "label": rs.price_basis_enum.label,
                    },
                    "valid_for_session": rs.valid_for_session,
                    "atr_value": float(rs.atr_value),
                    "atr_window": int(rs.atr_window),
                    "k_atr": float(rs.k_atr),
                }
            else:
                pass
            legs_out.append(
                {
                    "symbol": leg.symbol,
                    "weight": float(leg.weight),
                    "prev_weight": (
                        float(leg.prev_weight) if leg.prev_weight is not None else None
                    ),
                    "state": {"code": leg.state.code, "label": leg.state.label},
                    "reason_codes": [
                        {"code": rc.code, "label": rc.label} for rc in leg.reason_codes
                    ],
                    "reference_stop": ref_stop_out,
                }
            )
        sleeve_exp_out: float | None = float(snap.sleeve_exposure or 0.0)
        prev_sleeve_out: float | None = (
            float(snap.prev_sleeve_exposure) if snap.prev_sleeve_exposure is not None else None
        )
        missing_out: list[dict[str, str]] = []
        data_hash_out: str | None = (
            sp.format_sha256_prefixed(snap.data_hash) if snap.data_hash is not None else None
        )
        data_as_of_out: str | None = snap.data_as_of
        signal_session_out: str | None = snap.signal_for_session
    else:
        legs_out = []
        sleeve_exp_out = None
        prev_sleeve_out = None
        missing_out = [{"code": m.code, "label": m.label} for m in snap.missing_reasons]
        if not missing_out:
            fallback = eng.MISSING_REASON_ENUMS["accounting_error"]
            missing_out = [{"code": fallback.code, "label": fallback.label}]
        else:
            pass
        data_hash_out = None
        data_as_of_out = None
        signal_session_out = None

    actionable_flag = bool(
        snap.complete
        and trial_payload is not None
        and trial_payload["promoted"] is True
        and not stale_flag
    )

    payload: dict[str, Any] = {
        "schema_version": "target_exposure/1",
        "producer": "tradingboard",
        "engine_version": snap.engine_version,
        "protocol_version": snap.protocol_version,
        "stability": "experimental",
        "strategy_id": strategy_id_label,
        "strategy_spec_hash": sp.format_sha256_prefixed(spec_hash),
        "data_hash": data_hash_out,
        "return_basis": snap.return_basis,
        "return_basis_enum": {
            "code": snap.return_basis_enum.code,
            "label": snap.return_basis_enum.label,
        },
        "data_as_of": data_as_of_out,
        "signal_for_session": signal_session_out,
        "signal_basis": "close",
        "fill_convention": snap.fill_convention,
        "stale": stale_flag,
        "complete": bool(snap.complete),
        "actionable": actionable_flag,
        "missing_reasons": missing_out,
        "sleeve_exposure": sleeve_exp_out,
        "prev_sleeve_exposure": prev_sleeve_out,
        "legs": legs_out,
        "trial": trial_payload,
        "cost_assumptions": {
            "commission_bps": float(spec.execution.commission_bps),
            "spread_bps": float(spec.execution.spread_bps),
            "slippage_bps": float(spec.execution.slippage_bps),
            "cash_yield": spec.execution.cash_yield,
        },
    }
    # Validate strict schema conformance before emitting across HTTP or CLI.
    TargetExposureSignalResponse.model_validate(payload)
    return payload


# ---------------------------------------------------------------------------
# Trial & Strategy Hydration Helpers
# ---------------------------------------------------------------------------


def _strategy_trial_row_to_model(row: sqlite3.Row) -> StrategyTrialModel:
    return StrategyTrialModel(
        id=int(row["id"]),
        created_at=str(row["created_at"]),
        engine_version=str(row["engine_version"]),
        protocol_version=str(row["protocol_version"]),
        spec_hash=str(row["spec_hash"]),
        hypothesis_family=str(row["hypothesis_family"]),
        objective_enum=row["objective_enum"],
        mode=row["mode"],
        actor=row["actor"],
        actor_id=str(row["actor_id"]) if row["actor_id"] is not None else None,
        strategy_id=int(row["strategy_id"]) if row["strategy_id"] is not None else None,
        data_fingerprint=str(row["data_fingerprint"]),
        data_tier=row["data_tier"],
        survivorship_unverified=bool(row["survivorship_unverified"]),
        dev_start=str(row["dev_start"]) if row["dev_start"] is not None else None,
        dev_end=str(row["dev_end"]) if row["dev_end"] is not None else None,
        oos_start=str(row["oos_start"]),
        oos_end=str(row["oos_end"]) if row["oos_end"] is not None else None,
        n_sessions_dev=int(row["n_sessions_dev"]) if row["n_sessions_dev"] is not None else None,
        n_sessions_oos=int(row["n_sessions_oos"]) if row["n_sessions_oos"] is not None else None,
        stat_obs=float(row["stat_obs"]) if row["stat_obs"] is not None else None,
        p_value=float(row["p_value"]) if row["p_value"] is not None else None,
        n_perm=int(row["n_perm"]) if row["n_perm"] is not None else None,
        perm_seed=str(row["perm_seed"]) if row["perm_seed"] is not None else None,
        is_first_for_hash=bool(row["is_first_for_hash"]),
        fdr_m=int(row["fdr_m"]) if row["fdr_m"] is not None else None,
        fdr_threshold=float(row["fdr_threshold"]) if row["fdr_threshold"] is not None else None,
        fdr_pass=bool(row["fdr_pass"]) if row["fdr_pass"] is not None else None,
        dev_pass=bool(row["dev_pass"]) if row["dev_pass"] is not None else None,
        oos_pass=bool(row["oos_pass"]) if row["oos_pass"] is not None else None,
        oos_peek_count=int(row["oos_peek_count"]),
        verdict=str(row["verdict"]),
        evidence_grade=str(row["evidence_grade"]) if row["evidence_grade"] is not None else None,
        lineage=json.loads(str(row["lineage_json"])),
        python_version=str(row["python_version"]),
        report=json.loads(str(row["report_json"])),
        prev_row_hash=str(row["prev_row_hash"]) if row["prev_row_hash"] is not None else None,
        row_hash=str(row["row_hash"]),
    )


def _try_strategy_trial_row_to_model(row: sqlite3.Row) -> StrategyTrialModel | None:
    try:
        model = _strategy_trial_row_to_model(row)
        if store.exceeds_json_depth(model.report) or store.exceeds_json_depth(model.lineage):
            return None
        else:
            pass
        return model
    except (ValueError, TypeError, RecursionError, json.JSONDecodeError, KeyError):
        return None


def _compute_current_strategy_fdr(
    conn: sqlite3.Connection,
    *,
    include_summaries: bool = True,
) -> tuple[verify_core.SimesBHFdrResult, list[StrategyFamilyFdrSummaryModel]]:
    rows = store.list_strategy_fdr_registered_trials(
        conn, protocol_version=sp.STRATEGY_PROTOCOL_VERSION
    )
    fdr_inputs = [
        verify_core.FdrTrialInput(
            spec_hash=str(r["spec_hash"]),
            hypothesis_family=str(r["hypothesis_family"]),
            p_value=float(r["p_value"]),
            is_first_for_hash=bool(r["is_first_for_hash"]),
        )
        for r in rows
    ]
    table = verify_core.evaluate_simes_bh_fdr(fdr_inputs, alpha=verify_core.FDR_ALPHA)
    if not include_summaries:
        return table, []
    else:
        pass
    summaries: list[StrategyFamilyFdrSummaryModel] = []
    for fam_res in sorted(
        table.families.values(), key=lambda item: (item.rank, item.hypothesis_family)
    ):
        peeks = store.get_strategy_family_combined_oos_peek_count(conn, fam_res.hypothesis_family)
        promoted_hash = store.get_promoted_strategy_spec_in_family(
            conn, fam_res.hypothesis_family, protocol_version=sp.STRATEGY_PROTOCOL_VERSION
        )
        summaries.append(
            StrategyFamilyFdrSummaryModel(
                hypothesis_family=fam_res.hypothesis_family,
                n_specs=fam_res.n_specs,
                simes_p=round(fam_res.simes_p, 6),
                rank=fam_res.rank,
                bh_threshold=round(fam_res.bh_threshold, 6),
                q_value=round(fam_res.q_value, 6),
                passed=fam_res.passed,
                oos_peek_count=peeks,
                oos_contaminated=peeks > verify_core.MAX_OOS_PEEKS_UNCONTAMINATED,
                promoted_spec_hash=promoted_hash,
            )
        )
    return table, summaries


def _safe_current_strategy_fdr(
    conn: sqlite3.Connection,
    *,
    chain_ok: bool,
    include_summaries: bool = True,
) -> tuple[verify_core.SimesBHFdrResult, list[StrategyFamilyFdrSummaryModel]]:
    empty = verify_core.SimesBHFdrResult(
        alpha=verify_core.FDR_ALPHA, m_families=0, passing_families=0, families={}, specs={}
    )
    if not chain_ok:
        return empty, []
    else:
        pass
    try:
        return _compute_current_strategy_fdr(conn, include_summaries=include_summaries)
    except ValueError:
        return empty, []


def _strategy_row_to_model(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    *,
    fdr_table: verify_core.SimesBHFdrResult,
    chain_ok: bool,
    now: datetime,
    ctx: _StrategyReadContext | None = None,
    db_path: str | None = None,
    db_stamp: memo.Stamp | None = None,
) -> StrategyRecordModel:
    raw_def_str = str(row["definition_json"])
    definition_obj: dict[str, Any] = json.loads(raw_def_str)
    parsed_spec = sp.parse_strategy_spec_json(raw_def_str)
    spec_hash = str(row["spec_hash"])
    _, data_tier, survivorship_unverified = resolve_universe_tiers_and_survivorship(
        conn, parsed_spec, ctx=ctx
    )

    if ctx is not None and ctx.latest_trials_by_hash is not None:
        latest_trial_row = ctx.latest_trials_by_hash.get(spec_hash)
    else:
        latest_trial_row = store.get_latest_strategy_trial_for_hash(conn, spec_hash)
    latest_trial_model = (
        _try_strategy_trial_row_to_model(latest_trial_row) if latest_trial_row is not None else None
    )
    if not chain_ok:
        prom_trial = None
    elif ctx is not None and ctx.promotable_trials_by_hash is not None:
        prom_trial = ctx.promotable_trials_by_hash.get(spec_hash)
    else:
        prom_trial = store.find_promotable_strategy_trial(conn, spec_hash=spec_hash)
    promotable_trial_id = int(prom_trial["id"]) if prom_trial is not None else None

    latest_report_obj: dict[str, Any] | None = None
    if row["latest_report_json"]:
        try:
            cand_rep = json.loads(str(row["latest_report_json"]))
            if isinstance(cand_rep, dict) and not store.exceeds_json_depth(cand_rep):
                latest_report_obj = cand_rep
            else:
                pass
        except json.JSONDecodeError:
            latest_report_obj = None
    else:
        pass

    # Derive hypothesis_family and promote eligibility safely without failing list endpoints.
    hypothesis_family: str | None = None
    promote_eligible = False
    promote_block_code: str | None = None
    promote_block_reason: str | None = None
    promote_recheck_after: str | None = None
    lineage_peeks_used = 0

    try:
        if ctx is not None:
            wm_id = ctx.get_event_watermark_id(conn)
        else:
            tail = conn.execute("SELECT id FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
            wm_id = int(tail["id"]) if tail is not None else 0
        _, resolved_refs, missing_ev = store.extract_and_resolve_spec_event_refs(
            conn, raw_def_str, watermark_id=wm_id
        )
        if not missing_ev:
            hypothesis_family = store._derive_expected_family_from_resolved_refs(
                parsed_spec, resolved_refs
            )
            try:
                _, dev_fp, latest_common = _cached_dev_fingerprint(
                    conn,
                    parsed_spec,
                    spec_hash=spec_hash,
                    wm_id=wm_id,
                    ctx=ctx,
                    db_path=db_path,
                    db_stamp=db_stamp,
                )
                current_as_of = latest_common or now.date().isoformat()
                elig = store.evaluate_strategy_promote_eligibility(
                    conn,
                    engine_version=sp.engine_version_for_spec(parsed_spec),
                    protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                    spec_hash=spec_hash,
                    spec_json=raw_def_str,
                    hypothesis_family=hypothesis_family,
                    data_fingerprint=dev_fp,
                    as_of=current_as_of,
                    data_tier=data_tier,
                    survivorship_unverified=survivorship_unverified,
                )
                promote_eligible = elig.eligible
                promote_block_code = elig.block_code
                promote_block_reason = elig.block_reason
                promote_recheck_after = elig.recheck_after
                lineage_peeks_used = elig.lineage_peeks_before
            except (ValueError, sp.StrategySpecError) as exc:
                promote_eligible = False
                promote_block_code = "insufficient_dev_data"
                promote_block_reason = f"当前库内 Dev 区间行情/数据未齐：{exc}"
                _, _, ev_peeks_fallback, _ = store._recompute_event_lineage_at_watermark(
                    conn, resolved_refs, wm_id
                )
                lineage_peeks_used = (
                    store.get_strategy_family_oos_peek_count(conn, hypothesis_family)
                    + ev_peeks_fallback
                )
        else:
            promote_eligible = False
            promote_block_code = "upstream_event_unverified_or_drifted"
            promote_block_reason = f"引用事件缺少账本记录：{', '.join(sorted(set(missing_ev)))}"
    except (ValueError, sp.StrategySpecError) as exc:
        promote_eligible = False
        promote_block_code = "spec_invalid"
        promote_block_reason = str(exc)

    live_fdr_passed: bool | None = None
    live_fdr_q: float | None = None
    if chain_ok:
        spec_fdr = fdr_table.specs.get(spec_hash)
        if spec_fdr is not None:
            live_fdr_passed = spec_fdr.passed
            fam_fdr = fdr_table.families.get(spec_fdr.hypothesis_family)
            live_fdr_q = fam_fdr.q_value if fam_fdr is not None else spec_fdr.within_family_q
        else:
            pass
    else:
        pass

    return StrategyRecordModel(
        id=int(row["id"]),
        key=str(row["key"]),
        version=int(row["version"]),
        spec_hash=spec_hash,
        status=row["status"],
        definition=definition_obj,
        objective_enum=parsed_spec.objective_enum,
        return_basis=parsed_spec.return_basis,
        data_tier=data_tier,
        survivorship_unverified=survivorship_unverified,
        hypothesis_family=hypothesis_family,
        promotable_trial_id=promotable_trial_id,
        latest_trial=latest_trial_model,
        latest_report=latest_report_obj,
        live_fdr_passed=live_fdr_passed,
        live_fdr_q=live_fdr_q,
        lineage_peeks_used=lineage_peeks_used,
        oos_peeks_remaining=max(0, verify_core.MAX_OOS_PEEKS_UNCONTAMINATED - lineage_peeks_used),
        promote_eligible=promote_eligible,
        promote_block_code=promote_block_code,
        promote_block_reason=promote_block_reason,
        promote_recheck_after=promote_recheck_after,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


# ---------------------------------------------------------------------------
# 6 HTTP Endpoints (`docs/modules/strategies.md` §5.1)
# ---------------------------------------------------------------------------


def _build_list_strategies(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    clean_key: str | None,
    status: StrategyStatus | None,
    include_archived: bool,
    limit: int,
) -> StrategyListResponse:
    chain_valid, chain_errors = store.verify_strategy_trial_chain(conn)
    fdr_table, _ = _safe_current_strategy_fdr(conn, chain_ok=chain_valid, include_summaries=False)
    rows = store.list_strategies(
        conn,
        key=clean_key,
        status=status,
        include_archived=include_archived,
        limit=limit,
    )
    ctx = _StrategyReadContext()
    db_path = memo._db_file(conn)
    db_stamp = memo._stamp(conn, db_path) if db_path else None
    wm_id = ctx.get_event_watermark_id(conn)
    if rows:
        ctx.preload_strategy_trials(
            conn,
            [str(r["spec_hash"]) for r in rows],
            chain_ok=chain_valid,
        )
        syms_to_preload: list[str] = []
        need_divs = False
        need_us3m = False
        with _DEV_FP_CACHE_LOCK:
            cached_keys = set(_DEV_FP_CACHE.keys()) if (db_path and db_stamp is not None) else set()
        for r in rows:
            try:
                ps = sp.parse_strategy_spec_json(str(r["definition_json"]))
            except (ValueError, sp.StrategySpecError):
                continue
            for u_sym in ps.universe.symbols:
                syms_to_preload.append(u_sym)
            sh = str(r["spec_hash"])
            is_cached = (
                db_path and db_stamp is not None and (db_path, db_stamp, sh, wm_id) in cached_keys
            )
            if not is_cached:
                syms_to_preload.extend(sp.referenced_symbols(ps))
                if ps.return_basis == "total_return":
                    need_divs = True
                else:
                    pass
                if ps.execution.cash_yield == "US3M":
                    need_us3m = True
                else:
                    pass
            else:
                pass
        if syms_to_preload or need_us3m:
            ctx.preload_symbols(
                conn,
                syms_to_preload,
                need_dividends=need_divs,
                need_us3m=need_us3m,
            )
        else:
            pass
    else:
        pass
    items = [
        _strategy_row_to_model(
            conn,
            r,
            fdr_table=fdr_table,
            chain_ok=chain_valid,
            now=now,
            ctx=ctx,
            db_path=db_path,
            db_stamp=db_stamp,
        )
        for r in rows
    ]
    return StrategyListResponse(
        engine_version=sp.STRATEGY_VERSION,
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        oos_start=verify_core.FINAL_OOS_START,
        chain_valid=chain_valid,
        chain_errors=chain_errors,
        fdr_m_families=fdr_table.m_families,
        fdr_passing_families=fdr_table.passing_families,
        items=items,
    )


@router.get(
    "/api/strategies",
    operation_id="listStrategies",
    response_model=StrategyListResponse,
)
def list_strategies_endpoint(
    conn: ReadConn,
    now: Now,
    key: Annotated[str | None, Query()] = None,
    status: Annotated[StrategyStatus | None, Query()] = None,
    include_archived: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    clean_key = key.strip() if key and key.strip() else None
    wm = _strategies_db_watermark(conn)
    cache_key = (
        f"strategies:list:k={clean_key or ''}:s={status or ''}:"
        f"arch={int(bool(include_archived))}:lim={limit}:"
        f"day={now.date().isoformat()}:wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"
    )

    def _build() -> StrategyListResponse:
        return _build_list_strategies(
            conn,
            now,
            clean_key=clean_key,
            status=status,
            include_archived=include_archived,
            limit=limit,
        )

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.post(
    "/api/strategies",
    status_code=201,
    operation_id="createStrategy",
    dependencies=[Depends(require_write_token)],
)
def create_strategy_endpoint(
    body: StrategyCreateRequest,
    conn: Conn,
    now: Now,
    request: Request,
) -> StrategyRecordModel:
    try:
        cleaned_key = _validate_strategy_key(body.key)
        parsed_spec = sp.parse_strategy_spec(_spec_input_to_raw_dict(body.spec))
    except (ValueError, sp.StrategySpecError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    spec_hash = parsed_spec.spec_hash()
    def_json = json.dumps(spec_to_full_dict(parsed_spec), ensure_ascii=False)

    if conn.in_transaction:
        conn.commit()
    else:
        pass

    clock_overridden = get_now in request.app.dependency_overrides
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)
        # Parameter edits create a new version and auto-unpublish any prior promoted row.
        store.unpublish_promoted_strategies_for_key(conn, cleaned_key, ts)
        saved = store.create_strategy_version(
            conn,
            key=cleaned_key,
            spec_hash=spec_hash,
            definition_json=def_json,
            created_at=ts,
            status="draft",
        )
        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except (ValueError, sp.StrategySpecError) as exc:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise HTTPException(status_code=409, detail=f"策略保存约束冲突：{exc}") from exc
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    _invalidate_strategy_caches(conn)
    chain_ok, _ = store.verify_strategy_trial_chain(conn)
    fdr_table, _ = _safe_current_strategy_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    return _strategy_row_to_model(
        conn, saved, fdr_table=fdr_table, chain_ok=chain_ok, now=now, ctx=_StrategyReadContext()
    )


@router.get("/api/strategies/trials", operation_id="listStrategyTrials")
def list_strategy_trials_endpoint(
    conn: ReadConn,
    spec_hash: Annotated[str | None, Query()] = None,
    hypothesis_family: Annotated[str | None, Query()] = None,
    protocol_version: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> StrategyTrialsListResponse:
    chain_valid, chain_errors = store.verify_strategy_trial_chain(conn)
    fdr_table, families = _safe_current_strategy_fdr(conn, chain_ok=chain_valid)
    ver_filter = (
        protocol_version.strip()
        if protocol_version is not None and protocol_version.strip()
        else sp.STRATEGY_PROTOCOL_VERSION
    )
    rows = store.list_strategy_trials(
        conn,
        spec_hash=spec_hash.strip() if spec_hash and spec_hash.strip() else None,
        hypothesis_family=(
            hypothesis_family.strip() if hypothesis_family and hypothesis_family.strip() else None
        ),
        protocol_version=ver_filter,
        limit=limit,
    )
    trials: list[StrategyTrialModel] = []
    for r in rows:
        model = _try_strategy_trial_row_to_model(r)
        if model is not None:
            trials.append(model)
        else:
            pass
    return StrategyTrialsListResponse(
        engine_version=sp.STRATEGY_VERSION,
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        oos_start=verify_core.FINAL_OOS_START,
        chain_valid=chain_valid,
        chain_errors=chain_errors,
        fdr_m_families=fdr_table.m_families,
        fdr_passing_families=fdr_table.passing_families,
        families=families,
        trials=trials,
    )


@router.post(
    "/api/strategies/trials",
    operation_id="runStrategyTrial",
    dependencies=[Depends(require_write_token)],
)
def run_strategy_trial_endpoint(
    body: StrategyTrialCreateRequest,
    conn: Conn,
    now: Now,
    request: Request,
) -> StrategyTrialResponse:
    if body.spec is None and body.strategy_id is None:
        raise HTTPException(status_code=422, detail="必须提供 spec 或 strategy_id 之一")
    else:
        pass

    explicit_actor = body.actor if "actor" in body.model_fields_set else None
    eff_actor = resolve_request_actor(request, explicit_actor=explicit_actor, default="human")
    eff_actor_id = (
        body.actor_id.strip()
        if body.actor_id and body.actor_id.strip()
        else ((request.headers.get("X-TB-Actor-Id") or "").strip() or None)
    )
    if body.mode == "promote_check":
        enforce_oos_peek_policy(eff_actor, action="strategies promote_check")
    else:
        pass

    if conn.in_transaction:
        conn.commit()
    else:
        pass

    clock_overridden = get_now in request.app.dependency_overrides
    updated_strategy_row: sqlite3.Row | None = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)

        strategy_row: sqlite3.Row | None = None
        if body.strategy_id is not None:
            strategy_row = store.get_strategy(conn, body.strategy_id)
            if strategy_row is None:
                raise HTTPException(status_code=404, detail=f"策略 #{body.strategy_id} 不存在")
            else:
                pass
        else:
            pass

        if body.spec is not None:
            validated_spec = sp.parse_strategy_spec(_spec_input_to_raw_dict(body.spec))
            if strategy_row is not None and validated_spec.spec_hash() != str(
                strategy_row["spec_hash"]
            ):
                raise ValueError("传入 spec 与 strategy_id 对应已存策略规格哈希不一致")
            else:
                pass
        else:
            assert strategy_row is not None
            validated_spec = sp.parse_strategy_spec_json(str(strategy_row["definition_json"]))

        spec_hash = validated_spec.spec_hash()
        spec_json_str = json.dumps(spec_to_full_dict(validated_spec), ensure_ascii=False)

        chain_ok, chain_errs = store.verify_strategy_trial_chain(conn)
        if not chain_ok:
            raise HTTPException(
                status_code=409,
                detail=f"策略试验账本哈希链异常，拒绝写入：{'；'.join(chain_errs[:3])}",
            )
        else:
            pass

        tail = conn.execute("SELECT id FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
        wm_id = int(tail["id"]) if tail is not None else 0
        _, resolved_refs, missing_ev = store.extract_and_resolve_spec_event_refs(
            conn, spec_json_str, watermark_id=wm_id
        )
        if missing_ev:
            raise HTTPException(
                status_code=409,
                detail=f"上游引用事件缺少账本记录：{', '.join(sorted(set(missing_ev)))}",
            )
        else:
            pass
        for ref in resolved_refs:
            if not store._upstream_event_has_verified_dev_fdr(
                conn,
                event_spec_hash=str(ref["event_spec_hash"]),
                events_version=str(ref["events_version"]),
                watermark_id=wm_id,
            ):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"上游引用事件 {ref['event_key']}（{str(ref['event_spec_hash'])[:12]}）"
                        "未通过 Dev + FDR 校验，禁止进入策略试验"
                    ),
                )
            else:
                pass
        if resolved_refs:
            latest_ev_specs, _, ev_by_kv = events_screen._latest_specs_and_versions(conn)
            for ek, ever_str, esh, evs_ver in _collect_spec_event_ref_tuples(validated_spec):
                if (
                    _resolve_event_spec_and_meta(
                        conn,
                        event_key=ek,
                        event_version=ever_str,
                        event_spec_hash=esh,
                        events_version=evs_ver,
                        latest_specs=latest_ev_specs,
                        by_kv=ev_by_kv,
                        require_ledger=True,
                    )
                    is None
                ):
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"上游引用事件 {ek}（{esh[:12]}）定义键不匹配或子事件哈希已漂移，"
                            "禁止进入策略试验"
                        ),
                    )
                else:
                    pass
        else:
            pass

        hypothesis_family = store._derive_expected_family_from_resolved_refs(
            validated_spec, resolved_refs
        )
        _, data_tier, survivorship_unverified = resolve_universe_tiers_and_survivorship(
            conn, validated_spec
        )

        # Physically isolate Dev evaluation strictly before FINAL_OOS_START (never reads OOS bars).
        dev_scored_end, _ = _compute_dev_cutoff_from_bars(conn, validated_spec)
        dev_bundle, _, _ = load_strategy_market_bundle(
            conn,
            validated_spec,
            max_bar_date_exclusive=verify_core.FINAL_OOS_START,
            event_cutoff=dev_scored_end,
            require_event_ledger=True,
        )
        dev_fingerprint = sv.compute_strategy_data_fingerprint(
            validated_spec,
            dev_bundle,
            oos_start=verify_core.FINAL_OOS_START,
            dev_end_date=dev_scored_end,
        )

        already_has_first = store.has_first_strategy_trial_for_hash(
            conn, spec_hash, protocol_version=sp.STRATEGY_PROTOCOL_VERSION
        )
        emp_sr_var, fam_strat_rows = store.get_strategy_family_empirical_sr_stats(
            conn, hypothesis_family, protocol_version=sp.STRATEGY_PROTOCOL_VERSION
        )

        fdr_m_col: int | None = None
        fdr_thr_col: float | None = None
        fdr_pass_col: int | None = None

        if body.mode == "promote_check":
            enforce_oos_peek_policy(eff_actor, action="strategies promote_check")
            lineage_guard = store.compute_strategy_lineage_snapshot(
                conn,
                spec_json=spec_json_str,
                hypothesis_family=hypothesis_family,
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                spec_hash=spec_hash,
                is_new_first_for_hash=False,
                oos_start=verify_core.FINAL_OOS_START,
                oos_scored_start=None,
            )
            peeks_before = int(lineage_guard["lineage_peeks_before"])
            if body.expected_peeks_used is not None and body.expected_peeks_used != peeks_before:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"OOS 偷看次数并发校验失败：预期 {body.expected_peeks_used}，"
                        f"当前策略谱系已消耗 {peeks_before} 次"
                    ),
                )
            else:
                pass
            current_market_as_of = _latest_common_bar_date(conn, validated_spec) or ts[:10]
            elig = store.evaluate_strategy_promote_eligibility(
                conn,
                engine_version=sp.engine_version_for_spec(validated_spec),
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                spec_hash=spec_hash,
                spec_json=spec_json_str,
                hypothesis_family=hypothesis_family,
                data_fingerprint=dev_fingerprint,
                as_of=current_market_as_of,
                data_tier=data_tier,
                survivorship_unverified=survivorship_unverified,
            )
            if not elig.eligible:
                raise HTTPException(
                    status_code=409,
                    detail=elig.block_reason or elig.block_code or "不满足策略晋升检验前置门控",
                )
            else:
                pass

            fdr_table, _ = _compute_current_strategy_fdr(conn, include_summaries=False)
            spec_fdr = fdr_table.specs.get(spec_hash)
            if spec_fdr is None:
                raise HTTPException(
                    status_code=409,
                    detail="当前规格缺少有效 Dev FDR 注册记录，请先运行 explore",
                )
            else:
                pass
            fdr_pass_bool = bool(spec_fdr.passed)
            fdr_m_col = fdr_table.m_families
            fdr_thr_col = spec_fdr.within_family_threshold
            fdr_pass_col = 1 if fdr_pass_bool else 0

            lineage_pre = store.compute_strategy_lineage_snapshot(
                conn,
                spec_json=spec_json_str,
                hypothesis_family=hypothesis_family,
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                spec_hash=spec_hash,
                is_new_first_for_hash=False,
                oos_start=verify_core.FINAL_OOS_START,
                oos_scored_start=None,
            )
            if fdr_pass_bool:
                # Only unseal post-OOS bars & event series AFTER G1-G4 and two-level FDR pass.
                eval_bundle, _, _ = load_strategy_market_bundle(
                    conn,
                    validated_spec,
                    as_of=None,
                    require_event_ledger=True,
                )
                peek_num = int(lineage_pre["lineage_peeks_before"]) + 1
            else:
                eval_bundle = dev_bundle
                peek_num = int(lineage_pre["lineage_peeks_before"])

            report = sv.validate_strategy(
                validated_spec,
                eval_bundle,
                mode="promote_check",
                oos_start=verify_core.FINAL_OOS_START,
                oos_peek_count=peek_num,
                fdr_pass=fdr_pass_bool,
                n_trials_lineage=int(lineage_pre["n_trials_lineage"]),
                empirical_sr_var=emp_sr_var,
                same_family_strategy_rows=fam_strat_rows,
                upstream_last_peek_oos_end=elig.fresh_tail_last_peek_oos_end,
                upstream_peek_end_unknown=False,
                survivorship_unverified=survivorship_unverified,
            )
            if report.dev_pass is not True:
                fdr_m_col = None
                fdr_thr_col = None
                fdr_pass_col = None
            else:
                pass
        else:
            lineage_pre = store.compute_strategy_lineage_snapshot(
                conn,
                spec_json=spec_json_str,
                hypothesis_family=hypothesis_family,
                protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
                spec_hash=spec_hash,
                is_new_first_for_hash=(not already_has_first),
                oos_start=verify_core.FINAL_OOS_START,
                oos_scored_start=None,
            )
            report = sv.validate_strategy(
                validated_spec,
                dev_bundle,
                mode="explore",
                oos_start=verify_core.FINAL_OOS_START,
                oos_peek_count=0,
                fdr_pass=None,
                n_trials_lineage=int(lineage_pre["n_trials_lineage"]),
                empirical_sr_var=emp_sr_var,
                same_family_strategy_rows=fam_strat_rows,
                survivorship_unverified=survivorship_unverified,
            )

        is_first_flag = 1 if (not already_has_first and report.p_family is not None) else 0
        eff_oos_scored_start = (
            report.oos.oos_scored_start
            if (report.oos is not None and report.oos.oos_scored_start is not None)
            else None
        )
        lineage_obj = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=spec_json_str,
            hypothesis_family=hypothesis_family,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=spec_hash,
            is_new_first_for_hash=(is_first_flag == 1),
            oos_start=verify_core.FINAL_OOS_START,
            oos_scored_start=eff_oos_scored_start,
        )
        consumed_peek = (
            body.mode == "promote_check" and report.dev_pass is True and report.fdr_pass is True
        )
        logged_oos_peeks = int(lineage_obj["lineage_peeks_before"]) + (1 if consumed_peek else 0)
        report_dict = report.to_dict()
        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

        trial_fields: dict[str, Any] = {
            "created_at": ts,
            "engine_version": report.engine_version,
            "protocol_version": report.protocol_version,
            "spec_hash": spec_hash,
            "spec_json": spec_json_str,
            "hypothesis_family": hypothesis_family,
            "objective_enum": validated_spec.objective_enum,
            "mode": body.mode,
            "actor": eff_actor,
            "actor_id": eff_actor_id,
            "strategy_id": int(strategy_row["id"]) if strategy_row is not None else None,
            "data_fingerprint": report.data_fingerprint,
            "data_tier": report.data_tier,
            "survivorship_unverified": 1 if report.survivorship_unverified else 0,
            "dev_start": report.dev_start,
            "dev_end": report.dev_end,
            "oos_start": report.oos_start,
            "oos_end": report.oos_end,
            "n_sessions_dev": report.n_sessions_dev,
            "n_sessions_oos": report.n_sessions_oos,
            "stat_obs": (
                float(report.stat_obs_stage_a)
                if report.stat_obs_stage_a is not None and math.isfinite(report.stat_obs_stage_a)
                else None
            ),
            "p_value": report.p_family,
            "n_perm": report.n_perm_total if report.n_perm_total > 0 else None,
            "perm_seed": report.perm_seed,
            "is_first_for_hash": is_first_flag,
            "fdr_m": fdr_m_col,
            "fdr_threshold": fdr_thr_col,
            "fdr_pass": fdr_pass_col,
            "dev_pass": (1 if report.dev_pass else 0) if report.dev_pass is not None else None,
            "oos_pass": (1 if report.oos_pass else 0) if report.oos_pass is not None else None,
            "oos_peek_count": logged_oos_peeks,
            "verdict": report.verdict,
            "evidence_grade": report.evidence_grade,
            "lineage_json": json.dumps(lineage_obj, ensure_ascii=False),
            "python_version": py_ver,
            "report_json": json.dumps(report_dict, ensure_ascii=False),
        }
        saved_trial = store.insert_strategy_trial(conn, fields=trial_fields)

        if strategy_row is not None:
            next_status = "backtested" if str(strategy_row["status"]) == "draft" else None
            updated_strategy_row = store.update_strategy_report(
                conn,
                int(strategy_row["id"]),
                json.dumps(report_dict, ensure_ascii=False),
                ts,
                status=next_status,
            )
        else:
            pass

        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except (ValueError, sp.StrategySpecError) as exc:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise HTTPException(status_code=409, detail=f"策略试验账本完整性约束拒收：{exc}") from exc
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    _invalidate_strategy_caches(conn)
    fdr_table_after, families_after = _safe_current_strategy_fdr(conn, chain_ok=True)
    fam_summary = next(
        (f for f in families_after if f.hypothesis_family == hypothesis_family), None
    )
    strat_model = (
        _strategy_row_to_model(
            conn,
            updated_strategy_row,
            fdr_table=fdr_table_after,
            chain_ok=True,
            now=now,
            ctx=_StrategyReadContext(),
        )
        if updated_strategy_row is not None
        else None
    )
    return StrategyTrialResponse(
        trial=_strategy_trial_row_to_model(saved_trial),
        strategy=strat_model,
        fdr_m_families=fdr_table_after.m_families,
        fdr_passing_families=fdr_table_after.passing_families,
        current_family_fdr=fam_summary,
    )


@router.post(
    "/api/strategies/{strategy_id}/promote",
    operation_id="promoteStrategy",
    dependencies=[Depends(require_write_token)],
)
def promote_strategy_endpoint(
    strategy_id: int,
    conn: Conn,
    now: Now,
    request: Request,
    actor: Annotated[StrategyActor | None, Query()] = None,
) -> StrategyRecordModel:
    eff_actor = resolve_request_actor(request, explicit_actor=actor, default="human")
    enforce_oos_peek_policy(eff_actor, action="strategies promote")
    if conn.in_transaction:
        conn.commit()
    else:
        pass

    clock_overridden = get_now in request.app.dependency_overrides
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)

        row = store.get_strategy(conn, strategy_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
        else:
            pass

        chain_ok, chain_errs = store.verify_strategy_trial_chain(conn)
        if not chain_ok:
            raise HTTPException(
                status_code=409,
                detail=f"策略账本哈希链异常，禁止晋升：{'；'.join(chain_errs[:3])}",
            )
        else:
            pass

        raw_def = str(row["definition_json"])
        spec_hash = str(row["spec_hash"])
        try:
            parsed_spec = sp.parse_strategy_spec_json(raw_def)
        except (ValueError, sp.StrategySpecError) as exc:
            raise HTTPException(status_code=409, detail=f"策略定义解析异常：{exc}") from exc
        if parsed_spec.spec_hash() != spec_hash:
            raise HTTPException(status_code=409, detail="策略定义哈希与 spec_hash 不一致")
        else:
            pass

        _, data_tier, survivorship_unverified = resolve_universe_tiers_and_survivorship(
            conn, parsed_spec
        )
        if data_tier != "tradeable_etf":
            raise HTTPException(
                status_code=409,
                detail=f"data_tier={data_tier} 不允许晋升（仅限 tradeable_etf）",
            )
        elif survivorship_unverified:
            raise HTTPException(
                status_code=409,
                detail="未核验幸存者偏差的标的池禁止晋升",
            )
        else:
            pass

        refs_ok, refs_err = _check_upstream_events_not_drifted(conn, parsed_spec)
        if not refs_ok:
            raise HTTPException(status_code=409, detail=refs_err or "上游引用事件未核验或已漂移")
        else:
            pass

        prom_trial = store.find_promotable_strategy_trial(conn, spec_hash=spec_hash)
        if prom_trial is None:
            raise HTTPException(
                status_code=409,
                detail=f"spec_hash {spec_hash[:12]} 缺少已核验的 promotable 账本记录，禁止晋升",
            )
        else:
            pass

        fam = str(prom_trial["hypothesis_family"])
        other_prom = conn.execute(
            "SELECT spec_hash FROM strategy_trials "
            "WHERE hypothesis_family = ? AND protocol_version = ? AND verdict = 'promotable' "
            "AND spec_hash != ? LIMIT 1",
            (fam, sp.STRATEGY_PROTOCOL_VERSION, spec_hash),
        ).fetchone()
        if other_prom is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"假设族「{fam}」已存在其他晋升规格 {str(other_prom['spec_hash'])[:12]}，"
                    "同族至多允许 1 个晋升规格"
                ),
            )
        else:
            pass

        # Ensure no other promoted row in `strategies` belongs to the same family.
        other_promoted_rows = list(
            conn.execute(
                "SELECT id, key, spec_hash FROM strategies "
                "WHERE status = 'promoted' AND spec_hash != ?",
                (spec_hash,),
            )
        )
        for orow in other_promoted_rows:
            otrial = store.find_promotable_strategy_trial(conn, spec_hash=str(orow["spec_hash"]))
            if otrial is not None and str(otrial["hypothesis_family"]) == fam:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"假设族「{fam}」已有其他已晋升策略 #{orow['id']}（{orow['key']}），"
                        "同族冲突禁止晋升"
                    ),
                )
            else:
                pass

        store.unpublish_promoted_strategies_for_key(
            conn, str(row["key"]), ts, exclude_id=strategy_id
        )
        updated = store.update_strategy_status(conn, strategy_id, "promoted", ts)
        assert updated is not None
        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except (ValueError, sqlite3.IntegrityError) as exc:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise HTTPException(status_code=409, detail=f"策略晋升被拒绝：{exc}") from exc
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    _invalidate_strategy_caches(conn)
    fdr_table, _ = _safe_current_strategy_fdr(conn, chain_ok=True, include_summaries=False)
    return _strategy_row_to_model(
        conn, updated, fdr_table=fdr_table, chain_ok=True, now=now, ctx=_StrategyReadContext()
    )


@router.post(
    "/api/strategies/{strategy_id}/unpublish",
    operation_id="unpublishStrategy",
    dependencies=[Depends(require_write_token)],
)
def unpublish_strategy_endpoint(
    strategy_id: int,
    conn: Conn,
    now: Now,
    request: Request,
) -> StrategyRecordModel:
    if conn.in_transaction:
        conn.commit()
    else:
        pass

    clock_overridden = get_now in request.app.dependency_overrides
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)
        row = store.get_strategy(conn, strategy_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
        else:
            pass
        updated = store.update_strategy_status(conn, strategy_id, "unpublished", ts)
        assert updated is not None
        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    _invalidate_strategy_caches(conn)
    chain_ok, _ = store.verify_strategy_trial_chain(conn)
    fdr_table, _ = _safe_current_strategy_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    return _strategy_row_to_model(
        conn, updated, fdr_table=fdr_table, chain_ok=chain_ok, now=now, ctx=_StrategyReadContext()
    )


@router.get("/api/strategies/{strategy_id}/signal", operation_id="getStrategySignal")
def get_strategy_signal_endpoint(
    strategy_id: int,
    conn: ReadConn,
    now: Now,
    as_of: Annotated[str | None, Query()] = None,
) -> TargetExposureSignalResponse:
    try:
        validated_as_of = validate_optional_iso_day(as_of)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    row = store.get_strategy(conn, strategy_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
    else:
        pass

    try:
        parsed_spec = sp.parse_strategy_spec_json(str(row["definition_json"]))
    except (ValueError, sp.StrategySpecError) as exc:
        raise HTTPException(status_code=422, detail=f"策略定义解析失败：{exc}") from exc

    payload = build_target_exposure_signal(
        conn,
        spec=parsed_spec,
        strategy_row=row,
        as_of=validated_as_of,
        now=now,
    )
    return TargetExposureSignalResponse.model_validate(payload)


def _build_get_strategy(
    conn: sqlite3.Connection,
    strategy_id: int,
    now: datetime,
) -> StrategyRecordModel:
    row = store.get_strategy(conn, strategy_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
    else:
        pass
    chain_ok, _ = store.verify_strategy_trial_chain(conn)
    fdr_table, _ = _safe_current_strategy_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    ctx = _StrategyReadContext()
    db_path = memo._db_file(conn)
    db_stamp = memo._stamp(conn, db_path) if db_path else None
    return _strategy_row_to_model(
        conn,
        row,
        fdr_table=fdr_table,
        chain_ok=chain_ok,
        now=now,
        ctx=ctx,
        db_path=db_path,
        db_stamp=db_stamp,
    )


@router.get(
    "/api/strategies/{strategy_id}",
    operation_id="getStrategy",
    response_model=StrategyRecordModel,
)
def get_strategy_endpoint(
    strategy_id: int,
    conn: ReadConn,
    now: Now,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """Fetch a single strategy version with live FDR, lineage peek count & promote eligibility."""
    wm = _strategies_db_watermark(conn)
    cache_key = (
        f"strategy:item:{strategy_id}:day={now.date().isoformat()}:"
        f"wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"
    )
    if request is not None:
        return memo.cached_response(
            request, conn, cache_key, lambda: _build_get_strategy(conn, strategy_id, now)
        )
    else:
        return memo.remember(conn, cache_key, lambda: _build_get_strategy(conn, strategy_id, now))


@router.post(
    "/api/strategies/{strategy_id}/archive",
    operation_id="archiveStrategy",
    dependencies=[Depends(require_write_token)],
)
def archive_strategy_endpoint(
    strategy_id: int,
    conn: Conn,
    now: Now,
    request: Request,
) -> StrategyRecordModel:
    """Soft-archive a non-promoted strategy without deleting rows (`trg_strategies_no_delete`)."""
    if conn.in_transaction:
        conn.commit()
    else:
        pass
    clock_overridden = get_now in request.app.dependency_overrides
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)
        row = store.get_strategy(conn, strategy_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"策略 #{strategy_id} 不存在")
        else:
            pass
        try:
            updated = store.archive_strategy(conn, strategy_id=strategy_id, updated_at=ts)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        assert updated is not None
        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    _invalidate_strategy_caches(conn)
    chain_ok, _ = store.verify_strategy_trial_chain(conn)
    fdr_table, _ = _safe_current_strategy_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    return _strategy_row_to_model(
        conn, updated, fdr_table=fdr_table, chain_ok=chain_ok, now=now, ctx=_StrategyReadContext()
    )
