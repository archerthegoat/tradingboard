"""Watchlist screen: portfolio, plan, legacy watch, and fixed index buckets."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app.data import store
from app.deps import ReadConn
from app.universe import INDEX

ListKey = Literal["portfolio", "plan", "watch", "index"]
Kind = Literal["stock", "etf", "index", "future", "rate", "fx"]
LIST_TITLES: dict[ListKey, str] = {
    "portfolio": "持仓 Portfolio",
    "plan": "待买计划 Plan",
    "watch": "旧观察池 Watch",
    "index": "基准指数 Index",
}
INDEX_ORDER = {symbol: i for i, (symbol, _, _) in enumerate(INDEX)}

router = APIRouter()


class WatchlistRow(BaseModel):
    symbol: str
    name: str | None
    kind: Kind
    holding: bool
    starred: bool
    editable: bool
    close: float | None
    change_pct: float | None
    as_of: str | None


class Watchlist(BaseModel):
    key: ListKey
    title: str
    rows: list[WatchlistRow]


class WatchlistScreen(BaseModel):
    lists: list[Watchlist]


@router.get("/api/screens/watchlist", operation_id="getWatchlistScreen")
def watchlist_screen(conn: ReadConn) -> WatchlistScreen:
    rows: dict[ListKey, list[WatchlistRow]] = {key: [] for key in LIST_TITLES}
    for r in store.watchlist_rows(conn):
        list_key = str(r["list"])
        if list_key not in rows:
            continue
        else:
            pass
        closes = store.last_closes(conn, r["symbol"])
        change = (closes[0][1] / closes[1][1] - 1) * 100 if len(closes) == 2 else None
        rows[list_key].append(  # type: ignore[index]
            WatchlistRow(
                symbol=r["symbol"],
                name=r["name"],
                kind=r["kind"],
                holding=bool(r["holding"]),
                starred=bool(r["starred"]),
                editable=list_key != "index",
                close=closes[0][1] if closes else None,
                change_pct=change,
                as_of=closes[0][0] if closes else None,
            )
        )
    rows["index"].sort(key=lambda row: INDEX_ORDER.get(row.symbol, len(INDEX_ORDER)))
    return WatchlistScreen(
        lists=[
            Watchlist(key=key, title=title, rows=rows[key]) for key, title in LIST_TITLES.items()
        ]
    )
