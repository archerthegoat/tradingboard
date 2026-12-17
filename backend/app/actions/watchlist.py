"""Watchlist writes. The index list is fixed in code; the watch list is editable."""

import re
import sqlite3
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, field_validator

from app.data import store
from app.deps import Conn, Now, require_write_token
from app.screens import memo
from app.universe import INDEX, INITIAL_WATCH, NON_STOCK_UNIVERSE, TRACKED

SYMBOL = re.compile(r"^[A-Z][A-Z0-9._\-]{0,23}$")

router = APIRouter()


class AddRequest(BaseModel):
    symbol: str
    kind: Literal["stock", "etf"] = "stock"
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


@router.post(
    "/api/watchlist",
    operation_id="addToWatchlist",
    status_code=201,
    dependencies=[Depends(require_write_token)],
)
def add(body: AddRequest, conn: Conn, now: Now) -> AddResult:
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
        store.insert_watchlist(conn, body.symbol, "watch", False, now.isoformat(timespec="seconds"))
        store.bump_generation(conn)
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
    memo.invalidate(conn, "status")
    memo.invalidate(conn, "search_index")
    return AddResult(symbol=body.symbol, has_bars=store.has_bars(conn, body.symbol))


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
    store.bump_generation(conn)
    conn.commit()
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "watchlist")
    memo.invalidate(conn, "status")
    memo.invalidate(conn, "search_index")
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
    store.bump_generation(conn)
    conn.commit()
    memo.invalidate(conn, "valuation")
    memo.invalidate(conn, "watchlist")
    memo.invalidate(conn, "status")
    memo.invalidate(conn, "search_index")
    return Response(status_code=204)
