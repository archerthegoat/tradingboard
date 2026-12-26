"""Watchlist writes, TradingView `plan+portfolio` sync, and alert triggers.

The index list is fixed in code; `portfolio`, `plan`, and legacy `watch` lists are editable
with strict zero-holding/zero-cost-basis guards (`extra='forbid'` & position-word lint).
"""

from __future__ import annotations

import math
import re
import sqlite3
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.data import store
from app.deps import Conn, Now, ReadConn, require_write_token
from app.domain import market as market_domain
from app.domain.dossier import (
    FORBIDDEN_POSITION_WORDS_ZH,
    FORBIDDEN_TEXT_REGEXES_EN,
    FORBIDDEN_TEXT_WORDS_ZH,
    LOCAL_PATH_RE,
)
from app.screens import memo
from app.universe import INDEX, INITIAL_WATCH, NON_STOCK_UNIVERSE, TRACKED

SYMBOL = re.compile(r"^[A-Z][A-Z0-9._\-]{0,23}$")
_KNOWN_ETF_SYMBOLS: frozenset[str] = frozenset(
    {sym for sym, _, kind in TRACKED if kind == "etf"}
    | {sym for sym, _ in market_domain.CROSS_ASSET_36_SPEC}
)
_NON_INVESTABLE_UNIVERSE: frozenset[str] = frozenset(NON_STOCK_UNIVERSE - _KNOWN_ETF_SYMBOLS)

TriggerMetric = Literal[
    "price",
    "pe_pct_5y",
    "ev_sales",
    "pb_now",
    "eps_rev_90d",
    "days_to_earnings",
    "ma200_pct",
    "dd_52w_pct",
    "ret_1d_pct",
]
TriggerOp = Literal["gt", "ge", "lt", "le"]
VALID_TRIGGER_METRICS: tuple[str, ...] = (
    "price",
    "pe_pct_5y",
    "ev_sales",
    "pb_now",
    "eps_rev_90d",
    "days_to_earnings",
    "ma200_pct",
    "dd_52w_pct",
    "ret_1d_pct",
)
VALID_TRIGGER_OPS: tuple[str, ...] = ("lt", "le", "gt", "ge")
MAX_TRIGGER_BATCH_SIZE = 30

router = APIRouter()


class AddRequest(BaseModel):
    symbol: str
    kind: Literal["stock", "etf"] = "stock"
    list: Literal["portfolio", "plan", "watch"] = "watch"
    holding: bool = False

    @field_validator("symbol")
    @classmethod
    def normalize(cls, value: str) -> str:
        value = value.strip().upper()
        if not SYMBOL.match(value):
            raise ValueError("代码格式不正确")
        else:
            pass
        return value

    @field_validator("holding")
    @classmethod
    def reject_holding_flag(cls, value: bool) -> bool:
        if value:
            raise ValueError("个人持仓标记（holding）已退役，TradingBoard 禁止写入个人持仓状态")
        else:
            return False


class UpdateRequest(BaseModel):
    holding: bool | None = None
    starred: bool | None = None

    @field_validator("holding")
    @classmethod
    def reject_holding_flag(cls, value: bool | None) -> bool | None:
        if value is True:
            raise ValueError("个人持仓标记（holding）已退役，TradingBoard 禁止写入个人持仓状态")
        else:
            return value


class AddResult(BaseModel):
    symbol: str
    has_bars: bool


WatchlistPruneBucket = Literal["portfolio", "plan", "watch"]


class SyncWatchlistRequest(BaseModel):
    """Strict payload for `PUT /api/watchlist/sync` (rejects holding/shares/cost fields)."""

    model_config = ConfigDict(extra="forbid")

    plan: list[str] = Field(default_factory=list)
    portfolio: list[str] = Field(default_factory=list)
    watch: list[str] = Field(default_factory=list)
    prune: bool = False
    prune_watch: bool = False
    prune_buckets: list[WatchlistPruneBucket] | None = None

    @field_validator("plan", "portfolio", "watch")
    @classmethod
    def normalize_symbol_list(cls, items: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in items:
            sym = raw.strip().upper()
            if not sym:
                continue
            else:
                pass
            if not SYMBOL.match(sym):
                raise ValueError(f"代码格式不正确：{raw!r}")
            else:
                pass
            if sym not in seen:
                seen.add(sym)
                out.append(sym)
            else:
                pass
        return out

    @field_validator("prune_buckets")
    @classmethod
    def normalize_prune_buckets(
        cls, items: list[WatchlistPruneBucket] | None
    ) -> list[WatchlistPruneBucket] | None:
        if items is None:
            return None
        else:
            return list(dict.fromkeys(items))


class SyncWatchlistResponse(BaseModel):
    plan: list[str]
    portfolio: list[str]
    watch: list[str] = Field(default_factory=list)
    added: list[str]
    moved: list[str]
    pruned: list[str]
    generation: int
    watchlist_generation: int


def _lint_trigger_note(raw: str) -> str:
    cleaned = " ".join(raw.replace("\x00", "").split())
    if len(cleaned) > 300:
        raise ValueError("触发器备注长度不能超过 300 字符")
    else:
        pass
    if LOCAL_PATH_RE.search(cleaned) is not None:
        raise ValueError("触发器备注禁止包含本机绝对路径或 .local/ 路径")
    else:
        pass
    for word in FORBIDDEN_POSITION_WORDS_ZH:
        if word in cleaned:
            raise ValueError(f"触发器备注禁止包含个人持仓/指令词：{word!r}")
        else:
            pass
    for word in FORBIDDEN_TEXT_WORDS_ZH:
        if word in cleaned:
            raise ValueError(f"触发器备注禁止包含指令/持仓敏感词：{word!r}")
        else:
            pass
    for label, pattern in FORBIDDEN_TEXT_REGEXES_EN:
        if pattern.search(cleaned) is not None:
            raise ValueError(f"触发器备注禁止包含敏感词：{label!r}")
        else:
            pass
    return cleaned


class CreateTriggerRequest(BaseModel):
    """Strict payload for `POST /api/watchlist/triggers`."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    metric: TriggerMetric
    op: TriggerOp
    value: float
    note: str = ""

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        sym = value.strip().upper()
        if not SYMBOL.match(sym):
            raise ValueError("代码格式不正确")
        else:
            return sym

    @field_validator("value")
    @classmethod
    def validate_finite_value(cls, value: float) -> float:
        fval = float(value)
        if not math.isfinite(fval):
            raise ValueError("触发阈值必须为有限数值")
        else:
            return fval

    @field_validator("note")
    @classmethod
    def validate_note(cls, value: str) -> str:
        return _lint_trigger_note(value)


class WatchlistTriggerItem(BaseModel):
    id: int
    symbol: str
    metric: TriggerMetric
    op: TriggerOp
    value: float
    note: str
    active: bool
    created_at: str
    updated_at: str


class WatchlistTriggerListResponse(BaseModel):
    items: list[WatchlistTriggerItem]


class UpdateTriggerRequest(BaseModel):
    """Strict partial-update payload for `PATCH /api/watchlist/triggers/{trigger_id}`."""

    model_config = ConfigDict(extra="forbid")

    op: TriggerOp | None = None
    value: float | None = None
    note: str | None = None
    active: bool | None = None

    @field_validator("value")
    @classmethod
    def validate_finite_value(cls, value: float | None) -> float | None:
        if value is None:
            return None
        else:
            pass
        fval = float(value)
        if not math.isfinite(fval):
            raise ValueError("触发阈值必须为有限数值")
        else:
            return fval

    @field_validator("note")
    @classmethod
    def validate_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        else:
            return _lint_trigger_note(value)

    @model_validator(mode="after")
    def require_any_field(self) -> UpdateTriggerRequest:
        if self.op is None and self.value is None and self.note is None and self.active is None:
            raise ValueError("至少需要提供 op、value、note 或 active 中的一项")
        else:
            return self


class BatchCreateTriggersRequest(BaseModel):
    """Strict payload for `POST /api/watchlist/triggers/batch` (up to 30 triggers atomically)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    items: list[CreateTriggerRequest] = Field(
        ...,
        validation_alias=AliasChoices("items", "triggers"),
        min_length=1,
        max_length=MAX_TRIGGER_BATCH_SIZE,
    )


class WatchlistTriggerBatchResponse(BaseModel):
    items: list[WatchlistTriggerItem]
    created: int
    generation: int
    watchlist_generation: int


def _trigger_row_to_item(row: sqlite3.Row) -> WatchlistTriggerItem:
    return WatchlistTriggerItem(
        id=int(row["id"]),
        symbol=str(row["symbol"]),
        metric=row["metric"],
        op=row["op"],
        value=float(row["value"]),
        note=str(row["note"]),
        active=bool(row["active"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def ensure_fixed(conn: sqlite3.Connection, now: datetime) -> None:
    """Register the index list and the tracked dashboard/sector instruments."""
    added_at = now.isoformat(timespec="seconds")
    for symbol, name, kind in INDEX:
        store.upsert_instrument(conn, symbol, kind, name)
        store.insert_watchlist(conn, symbol, "index", False, added_at)
    for symbol, name, kind in TRACKED:
        store.upsert_instrument(conn, symbol, kind, name)
    conn.commit()


def seed_initial(conn: sqlite3.Connection, now: datetime) -> None:
    added_at = now.isoformat(timespec="seconds")
    for symbol, kind, holding in INITIAL_WATCH:
        if store.instrument(conn, symbol) is None:
            store.upsert_instrument(conn, symbol, kind, None)
        else:
            pass
        store.insert_watchlist(conn, symbol, "watch", holding, added_at)
    store.bump_generation(conn)
    conn.commit()


def tracked_symbols(conn: sqlite3.Connection) -> list[str]:
    listed = [r["symbol"] for r in store.watchlist_rows(conn)]
    return listed + [s for s, _, _ in TRACKED if s not in listed]


def resolve_sync_precedence(
    plan: list[str],
    portfolio: list[str],
) -> tuple[list[str], list[str]]:
    """Enforce `portfolio > plan` precedence with deduplicated deterministic order."""
    port_clean = list(dict.fromkeys(portfolio))
    port_set = set(port_clean)
    plan_clean = [sym for sym in dict.fromkeys(plan) if sym not in port_set]
    return plan_clean, port_clean


def resolve_sync_precedence_3(
    plan: list[str],
    portfolio: list[str],
    watch: list[str],
) -> tuple[list[str], list[str], list[str]]:
    """Enforce `portfolio > plan > watch` precedence with deduplicated deterministic order."""
    plan_clean, port_clean = resolve_sync_precedence(plan, portfolio)
    taken = set(port_clean) | set(plan_clean)
    watch_clean = [sym for sym in dict.fromkeys(watch) if sym not in taken]
    return plan_clean, port_clean, watch_clean


@router.post(
    "/api/watchlist",
    operation_id="addToWatchlist",
    status_code=201,
    dependencies=[Depends(require_write_token)],
)
def add(body: AddRequest, conn: Conn, now: Now) -> AddResult:
    target_list = body.list
    allow_etf = target_list in ("portfolio", "plan")
    if allow_etf:
        if body.symbol in _NON_INVESTABLE_UNIVERSE:
            raise HTTPException(409, f"{body.symbol} 属于指数/利率/外汇/期货标的，仅支持股票或 ETF")
        else:
            pass
    else:
        if body.kind != "stock":
            raise HTTPException(409, "观察池仅支持个股（kind='stock'），不支持 ETF 或指数")
        else:
            pass
        if body.symbol in NON_STOCK_UNIVERSE:
            raise HTTPException(409, f"{body.symbol} 属于指数/ETF/宏观标的，观察池仅支持个股")
        else:
            pass

    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        if store.watchlist_entry(conn, body.symbol) is not None:
            raise HTTPException(409, "已在名单中")
        else:
            pass
        existing_kind = store.instrument_kind(conn, body.symbol)
        if allow_etf:
            if existing_kind is not None and existing_kind not in ("stock", "etf"):
                raise HTTPException(
                    409,
                    f"{body.symbol} 在库内类型为 {existing_kind}，仅支持股票或 ETF",
                )
            else:
                pass
            if existing_kind is None:
                resolved_kind = (
                    "etf" if (body.kind == "etf" or body.symbol in _KNOWN_ETF_SYMBOLS) else "stock"
                )
                store.upsert_instrument(conn, body.symbol, resolved_kind, None)
            else:
                pass
        else:
            if existing_kind is not None and existing_kind != "stock":
                raise HTTPException(
                    409, f"{body.symbol} 在库内类型为 {existing_kind}，观察池仅支持个股"
                )
            else:
                pass
            if existing_kind is None:
                store.upsert_instrument(conn, body.symbol, "stock", None)
            else:
                pass
        store.insert_watchlist(
            conn, body.symbol, target_list, False, now.isoformat(timespec="seconds")
        )
        store.bump_watchlist_generation(conn)
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise HTTPException(409, "已在名单中") from exc
    except Exception:
        conn.rollback()
        raise
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "watchlist")
    memo.invalidate(conn, "screen_radar:wl")
    memo.invalidate(conn, "status")
    memo.invalidate(conn, "search_index")
    memo.invalidate(conn, "instruments_snapshot")
    return AddResult(symbol=body.symbol, has_bars=store.has_bars(conn, body.symbol))


@router.put(
    "/api/watchlist/sync",
    operation_id="syncWatchlist",
    response_model=SyncWatchlistResponse,
    dependencies=[Depends(require_write_token)],
)
def sync_watchlist(body: SyncWatchlistRequest, conn: Conn, now: Now) -> SyncWatchlistResponse:
    """Sync `portfolio`, `plan`, and `watch` lists with `portfolio > plan > watch` precedence."""
    plan_clean, port_clean, watch_clean = resolve_sync_precedence_3(
        body.plan, body.portfolio, body.watch
    )
    added_at = now.isoformat(timespec="seconds")

    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        added, moved, pruned = store.sync_watchlist_lists(
            conn,
            plan_symbols=plan_clean,
            portfolio_symbols=port_clean,
            watch_symbols=watch_clean,
            prune=body.prune,
            prune_watch=body.prune_watch,
            prune_buckets=body.prune_buckets,
            known_etf_symbols=_KNOWN_ETF_SYMBOLS,
            added_at=added_at,
        )
        store.set_meta(conn, "watchlist_synced_at", added_at)
        wl_gen = store.bump_watchlist_generation(conn)
        gen = store.read_generation(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "watchlist")
    memo.invalidate(conn, "screen_radar:wl")
    memo.invalidate(conn, "status")
    memo.invalidate(conn, "search_index")
    memo.invalidate(conn, "instruments_snapshot")
    return SyncWatchlistResponse(
        plan=plan_clean,
        portfolio=port_clean,
        watch=watch_clean,
        added=added,
        moved=moved,
        pruned=pruned,
        generation=gen,
        watchlist_generation=wl_gen,
    )


@router.get(
    "/api/watchlist/triggers",
    operation_id="listWatchlistTriggers",
    response_model=WatchlistTriggerListResponse,
)
def list_triggers(
    conn: ReadConn,
    symbol: str | None = None,
    active_only: bool = True,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """List persisted watchlist triggers (filterable by `symbol` and `active_only`)."""
    sym_norm = symbol.strip().upper() if symbol and symbol.strip() else ""
    cache_key = f"watchlist:triggers:sym={sym_norm}:act={int(active_only)}"

    def _build() -> WatchlistTriggerListResponse:
        rows = store.list_watchlist_triggers(
            conn,
            symbol=sym_norm or None,
            active_only=active_only,
        )
        return WatchlistTriggerListResponse(items=[_trigger_row_to_item(r) for r in rows])

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.post(
    "/api/watchlist/triggers",
    operation_id="createWatchlistTrigger",
    response_model=WatchlistTriggerItem,
    status_code=201,
    dependencies=[Depends(require_write_token)],
)
def create_trigger(body: CreateTriggerRequest, conn: Conn, now: Now) -> WatchlistTriggerItem:
    """Create a watchlist alert trigger (token-gated, privacy-linted)."""
    created_at = now.isoformat(timespec="seconds")
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        row = store.create_watchlist_trigger(
            conn,
            symbol=body.symbol,
            metric=body.metric,
            op=body.op,
            value=body.value,
            note=body.note,
            created_at=created_at,
        )
        store.bump_watchlist_generation(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    memo.invalidate(conn, "watchlist")
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "screen_radar:wl")
    memo.invalidate(conn, "status")
    return _trigger_row_to_item(row)


@router.post(
    "/api/watchlist/triggers/batch",
    operation_id="batchCreateWatchlistTriggers",
    response_model=WatchlistTriggerBatchResponse,
    status_code=201,
    dependencies=[Depends(require_write_token)],
)
def batch_create_triggers(
    body: BatchCreateTriggersRequest, conn: Conn, now: Now
) -> WatchlistTriggerBatchResponse:
    """Atomically create up to 30 watchlist alert triggers in a single transaction."""
    created_at = now.isoformat(timespec="seconds")
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        rows = store.create_watchlist_triggers_batch(
            conn,
            [
                {
                    "symbol": item.symbol,
                    "metric": item.metric,
                    "op": item.op,
                    "value": item.value,
                    "note": item.note,
                }
                for item in body.items
            ],
            created_at=created_at,
        )
        wl_gen = store.bump_watchlist_generation(conn)
        gen = store.read_generation(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    memo.invalidate(conn, "watchlist")
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "screen_radar:wl")
    memo.invalidate(conn, "status")
    items = [_trigger_row_to_item(r) for r in rows]
    return WatchlistTriggerBatchResponse(
        items=items,
        created=len(items),
        generation=gen,
        watchlist_generation=wl_gen,
    )


@router.patch(
    "/api/watchlist/triggers/{trigger_id}",
    operation_id="updateWatchlistTrigger",
    response_model=WatchlistTriggerItem,
    dependencies=[Depends(require_write_token)],
)
def update_trigger(
    trigger_id: int,
    body: UpdateTriggerRequest,
    conn: Conn,
    now: Now,
) -> WatchlistTriggerItem:
    """Partially update `op`, `value`, `note`, and/or `active` of a watchlist trigger."""
    updated_at = now.isoformat(timespec="seconds")
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        row = store.update_watchlist_trigger(
            conn,
            trigger_id,
            op=body.op,
            value=body.value,
            note=body.note,
            active=body.active,
            updated_at=updated_at,
        )
        if row is None:
            conn.rollback()
            raise HTTPException(404, f"触发器 #{trigger_id} 不存在")
        else:
            pass
        store.bump_watchlist_generation(conn)
        conn.commit()
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise
    memo.invalidate(conn, "watchlist")
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "screen_radar:wl")
    memo.invalidate(conn, "status")
    return _trigger_row_to_item(row)


@router.delete(
    "/api/watchlist/triggers/{trigger_id}",
    operation_id="deleteWatchlistTrigger",
    status_code=204,
    dependencies=[Depends(require_write_token)],
)
def delete_trigger(trigger_id: int, conn: Conn) -> Response:
    """Delete a watchlist alert trigger by ID (token-gated)."""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        deleted = store.delete_watchlist_trigger(conn, trigger_id)
        if not deleted:
            conn.rollback()
            raise HTTPException(404, f"触发器 #{trigger_id} 不存在")
        else:
            pass
        store.bump_watchlist_generation(conn)
        conn.commit()
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise
    memo.invalidate(conn, "watchlist")
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "screen_radar:wl")
    memo.invalidate(conn, "status")
    return Response(status_code=204)


@router.patch(
    "/api/watchlist/{symbol}",
    operation_id="updateWatchlist",
    status_code=204,
    dependencies=[Depends(require_write_token)],
)
def update(symbol: str, body: UpdateRequest, conn: Conn) -> Response:
    sym = symbol.strip().upper()
    entry = store.watchlist_entry(conn, sym)
    if entry is None:
        raise HTTPException(404, "不在名单中")
    else:
        pass
    # Personal `holding` mutation is retired in v4; only `starred` may be updated.
    store.update_watchlist(conn, sym, None, body.starred)
    store.bump_watchlist_generation(conn)
    conn.commit()
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "watchlist")
    memo.invalidate(conn, "screen_radar:wl")
    memo.invalidate(conn, "status")
    memo.invalidate(conn, "search_index")
    memo.invalidate(conn, "instruments_snapshot")
    return Response(status_code=204)


@router.delete(
    "/api/watchlist/{symbol}",
    operation_id="removeFromWatchlist",
    status_code=204,
    dependencies=[Depends(require_write_token)],
)
def remove(symbol: str, conn: Conn) -> Response:
    sym = symbol.strip().upper()
    entry = store.watchlist_entry(conn, sym)
    if entry is None:
        raise HTTPException(404, "不在名单中")
    else:
        pass
    if entry["list"] == "index":
        raise HTTPException(409, "指数名单中的标的不能删除")
    else:
        pass
    store.delete_watchlist(conn, sym)
    store.bump_watchlist_generation(conn)
    conn.commit()
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "watchlist")
    memo.invalidate(conn, "screen_radar:wl")
    memo.invalidate(conn, "status")
    memo.invalidate(conn, "search_index")
    memo.invalidate(conn, "instruments_snapshot")
    return Response(status_code=204)
