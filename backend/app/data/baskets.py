"""Custom equal-weight tech basket bar computation and write-side materialization."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from datetime import date

from app.data import store
from app.data.fmp import Holding
from app.domain import market
from app.domain.bars import Bar
from app.domain.market import Series
from app.universe import BASKET_LABELS, BASKET_MEMBERS, SECTOR_GROUPS


def _closes(bars: list[Bar]) -> Series:
    return [(b.date, b.close) for b in bars]


def _truncate_bars(bars: list[Bar], as_of: str | None) -> list[Bar]:
    if as_of is None:
        return list(bars)
    else:
        cutoff = date.fromisoformat(as_of[:10])
        return [b for b in bars if date.fromisoformat(b.date[:10]) <= cutoff]


def full_membership_since(
    symbol: str,
    member_bars: Mapping[str, list[Bar]],
    basket_series: list[Bar],
) -> str | None:
    """Earliest date in `basket_series` on or after every configured member has started trading.

    Returns `None` when `symbol` is not a custom basket, `basket_series` is empty, or any
    configured member in `BASKET_MEMBERS[symbol]` has zero visible bars (preventing partial-
    membership or future-informed rank histories).
    """
    members = BASKET_MEMBERS.get(symbol)
    if members is None or not basket_series:
        return None
    else:
        pass
    first_dates: list[date] = []
    for name in members:
        rows = member_bars.get(name) or []
        if not rows:
            return None
        else:
            first_dates.append(min(date.fromisoformat(b.date[:10]) for b in rows))
    all_started = max(first_dates)
    for bar in basket_series:
        if date.fromisoformat(bar.date[:10]) >= all_started:
            return bar.date
        else:
            pass
    return None


def basket_bars(
    conn: sqlite3.Connection,
    symbol: str,
    as_of: str | None = None,
) -> list[Bar] | None:
    """Equal-weight closes for a custom basket. None when the symbol is a real instrument."""
    members = BASKET_MEMBERS.get(symbol)
    if members is None:
        return None
    else:
        pass
    parts: list[list[Bar]] = []
    for name in members:
        bars = _truncate_bars(store.get_bars(conn, name), as_of)
        if bars:
            parts.append(bars)
        else:
            pass
    if len(parts) < 2:
        return []
    else:
        pass
    closes = [_closes(part) for part in parts]
    series = market.linked_basket(closes) if symbol == "MEM" else market.basket(closes)
    return [Bar(d, v, v, v, v, None) for d, v in series]


def screen_bars(
    conn: sqlite3.Connection,
    as_of: str | None = None,
) -> tuple[dict[str, list[Bar]], dict[str, list[Bar]]]:
    """Load daily bars for all sector-group instruments and synthesize custom baskets.

    When `as_of` is given, member bars are strictly truncated `<= as_of` BEFORE calling
    `linked_basket`/`basket` so future IPOs or future sessions never leak into point-in-time
    basket history or rebase anchors.
    """
    symbols = [s for _, _, members in SECTOR_GROUPS for s in members]
    needed = {name for s in symbols for name in BASKET_MEMBERS.get(s, (s,))}
    raw = {s: _truncate_bars(store.get_bars(conn, s), as_of) for s in needed}
    out: dict[str, list[Bar]] = {}
    for symbol in symbols:
        members = BASKET_MEMBERS.get(symbol)
        if members is None:
            out[symbol] = raw[symbol]
            continue
        else:
            pass
        parts = [raw[name] for name in members if raw.get(name)]
        if len(parts) < 2:
            out[symbol] = []
            continue
        else:
            pass
        closes = [_closes(part) for part in parts]
        series = market.linked_basket(closes) if symbol == "MEM" else market.basket(closes)
        out[symbol] = [Bar(d, v, v, v, v, None) for d, v in series]
    return out, raw


def materialize_baskets(conn: sqlite3.Connection, fetched_at: str) -> int:
    """Persist custom equal-weight basket bars/holdings during write-side refresh workflows."""
    bars, _ = screen_bars(conn)
    updated = 0
    for symbol in BASKET_MEMBERS:
        series = bars.get(symbol) or []
        if len(series) < 2:
            continue
        else:
            pass
        stored = store.get_bars(conn, symbol)
        if len(stored) == len(series) and all(
            a.date == b.date and abs(a.close - b.close) < 1e-6
            for a, b in zip(stored, series, strict=True)
        ):
            continue
        else:
            pass
        store.upsert_instrument(conn, symbol, "etf", BASKET_LABELS[symbol])
        store.replace_bars(conn, symbol, series, "basket", fetched_at)
        weight = 100 / len(BASKET_MEMBERS[symbol])
        as_of = series[-1].date
        store.replace_holdings(
            conn,
            symbol,
            [Holding(name, None, weight, as_of) for name in BASKET_MEMBERS[symbol]],
            fetched_at,
        )
        updated += 1
    if updated > 0:
        store.bump_generation(conn)
        conn.commit()
    else:
        pass
    return updated
