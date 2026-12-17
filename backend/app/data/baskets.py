"""Custom theme basket synthesis (`basket-v2` Capped-CW + whole-series EW fallback) and
write-side materialization."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.data import store
from app.data.fmp import Holding
from app.domain import baskets as domain_baskets
from app.domain import edgar_facts as ef
from app.domain import market, sectors
from app.domain import share_basis as sb
from app.domain.bars import Bar
from app.domain.market import Series
from app.universe import BASKET_LABELS, BASKET_MEMBERS, SECTOR_GROUPS

WeightingMode = Literal["capped_cw", "equal_weight_fallback"]

# Require >= 1 trading year (252 sessions, matching `STRETCH_MIN_PCT_OBS`, covering 6M returns and
# 30-week weekly RRG) whenever EW history is at least that long, preventing a short Capped-CW tail
# from blanking 3M/6M returns, weekly RRG, or stretch percentile ranks.
MIN_CAPPED_CW_BARS = sectors.STRETCH_MIN_PCT_OBS
BASKET_V2_SOURCE = "basket-v2:capped_cw"
BASKET_EW_SOURCE = "basket"


@dataclass(frozen=True, slots=True)
class BuiltBasket:
    symbol: str
    bars: list[Bar]
    weighting_mode: WeightingMode
    latest_weights: dict[str, float]
    excluded_symbols: tuple[str, ...]
    has_segment_breaks: bool
    unverified_after_filing_members: tuple[str, ...] = ()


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


def build_basket_series(
    symbol: str,
    members: Sequence[str],
    member_bars: Mapping[str, list[Bar]],
    member_facts: Mapping[str, Sequence[ef.FinancialFact]],
    *,
    as_of: str | None = None,
    min_capped_cw_bars: int = MIN_CAPPED_CW_BARS,
) -> BuiltBasket:
    """Synthesize a custom basket via `basket-v2` `Capped-CW`, with whole-series EW fallback.

    - Uses the latest contiguous `Capped-CW` segment ONLY when it has `>= 2` bars, reaches the
      latest equal-weight trading session, and spans at least `min(min_capped_cw_bars, len(ew))`
      sessions (preventing short post-gap fragments from blanking 1M+ metrics or RRG).
    - Otherwise falls back at the whole-series level to equal-weight (`equal_weight_fallback`).
      Never stitches `Capped-CW` and equal-weight curves mid-series.
    """
    truncated: dict[str, list[Bar]] = {
        name: _truncate_bars(member_bars.get(name, []), as_of) for name in members
    }
    parts = [truncated[name] for name in members if truncated[name]]
    if len(parts) < 2:
        return BuiltBasket(
            symbol=symbol,
            bars=[],
            weighting_mode="equal_weight_fallback",
            latest_weights={},
            excluded_symbols=tuple(members),
            has_segment_breaks=False,
        )
    else:
        pass

    closes = [_closes(part) for part in parts]
    ew_series = market.linked_basket(closes) if symbol == "MEM" else market.basket(closes)
    max_member_day = max(part[-1].date for part in parts)

    mcaps_by_sym: dict[str, dict[str, float]] = {}
    unverified_members: list[str] = []
    for name in members:
        facts = member_facts.get(name) or ()
        trunc_bars = truncated[name]
        if facts and trunc_bars:
            latest_bar_day = trunc_bars[-1].date[:10]
            cutoff_day = as_of[:10] if as_of is not None else latest_bar_day
            pit_facts = [
                f for f in facts if f.filed and len(f.filed) >= 10 and f.filed[:10] <= cutoff_day
            ]
            pit_basis = sb.infer_share_basis(pit_facts, latest_bar_date=latest_bar_day)
            if pit_basis.status == "unverified_after_filing":
                unverified_members.append(name)
            else:
                pass
            mcaps_by_sym[name] = domain_baskets.daily_pit_mcap_series(
                trunc_bars,
                facts,
                as_of=as_of,
            )
        else:
            mcaps_by_sym[name] = {}

    cw = domain_baskets.capped_cw_series(
        truncated,
        mcaps_by_sym,
        as_of=as_of,
        used_total_mcap_fallback=True,
    )
    if cw.latest_segment_id is not None:
        latest_seg = [pt for pt in cw.points if pt.segment_id == cw.latest_segment_id]
    else:
        latest_seg = []

    if len(ew_series) >= 2:
        min_needed = min(max(2, min_capped_cw_bars), len(ew_series))
        fresh_floor = ew_series[-1][0]
    else:
        min_needed = max(2, min_capped_cw_bars)
        fresh_floor = max_member_day

    if (
        len(latest_seg) >= 2
        and len(latest_seg) >= min_needed
        and latest_seg[-1].date >= fresh_floor
    ):
        cw_bars = [Bar(pt.date, pt.level, pt.level, pt.level, pt.level, None) for pt in latest_seg]
        weighted_set = set(dict(latest_seg[-1].weights))
        return BuiltBasket(
            symbol=symbol,
            bars=cw_bars,
            weighting_mode="capped_cw",
            latest_weights=dict(latest_seg[-1].weights),
            excluded_symbols=latest_seg[-1].excluded_symbols,
            has_segment_breaks=cw.has_segment_breaks,
            unverified_after_filing_members=tuple(
                m for m in unverified_members if m in weighted_set
            ),
        )
    else:
        eq_w = 1.0 / len(members)
        return BuiltBasket(
            symbol=symbol,
            bars=[Bar(d, v, v, v, v, None) for d, v in ew_series],
            weighting_mode="equal_weight_fallback",
            latest_weights={m: eq_w for m in members},
            excluded_symbols=(),
            has_segment_breaks=cw.has_segment_breaks,
            unverified_after_filing_members=(),
        )


def build_basket(
    conn: sqlite3.Connection,
    symbol: str,
    as_of: str | None = None,
) -> BuiltBasket | None:
    """Compute a single custom basket series (`Capped-CW` or whole-series EW fallback).

    Returns `None` when `symbol` is a real instrument rather than a configured custom basket.
    """
    members = BASKET_MEMBERS.get(symbol)
    if members is None:
        return None
    else:
        pass
    raw_bars = {name: store.get_bars(conn, name) for name in members}
    facts_map = store.list_financial_facts_for_symbols(
        conn,
        list(members),
        concepts=domain_baskets.PIT_MCAP_SHARE_CONCEPTS,
    )
    return build_basket_series(symbol, members, raw_bars, facts_map, as_of=as_of)


def basket_bars(
    conn: sqlite3.Connection,
    symbol: str,
    as_of: str | None = None,
) -> list[Bar] | None:
    """Custom basket closes (`Capped-CW` with whole-series EW fallback). None for real ETFs."""
    built = build_basket(conn, symbol, as_of=as_of)
    if built is None:
        return None
    else:
        return built.bars


def build_screen_baskets(
    conn: sqlite3.Connection,
    as_of: str | None = None,
    *,
    preloaded_facts: Mapping[str, Sequence[ef.FinancialFact]] | None = None,
) -> tuple[dict[str, list[Bar]], dict[str, list[Bar]], dict[str, BuiltBasket]]:
    """Load daily bars for all sector-group instruments and synthesize custom baskets.

    Returns `(bars_by_symbol, truncated_raw_member_bars, built_baskets)`. Both `basket_bars` and
    `screen_bars` share the exact same `build_basket_series` path with zero lookahead.
    """
    symbols = list(dict.fromkeys(s for _, _, members in SECTOR_GROUPS for s in members))
    needed = {name for s in symbols for name in BASKET_MEMBERS.get(s, (s,))}
    full_raw = {s: store.get_bars(conn, s) for s in needed}
    truncated_raw = {s: _truncate_bars(bars, as_of) for s, bars in full_raw.items()}

    basket_member_syms = sorted(
        {name for sym in symbols if sym in BASKET_MEMBERS for name in BASKET_MEMBERS[sym]}
    )
    if not basket_member_syms:
        facts_map: dict[str, list[ef.FinancialFact]] = {}
    elif preloaded_facts is not None:
        share_concepts = domain_baskets.PIT_MCAP_SHARE_CONCEPTS
        facts_map = {}
        missing_members: list[str] = []
        for sym in basket_member_syms:
            if sym in preloaded_facts:
                facts_map[sym] = [f for f in preloaded_facts[sym] if f.concept in share_concepts]
            else:
                missing_members.append(sym)
        if missing_members:
            facts_map.update(
                store.list_financial_facts_for_symbols(
                    conn,
                    missing_members,
                    concepts=share_concepts,
                )
            )
        else:
            pass
    else:
        facts_map = store.list_financial_facts_for_symbols(
            conn,
            basket_member_syms,
            concepts=domain_baskets.PIT_MCAP_SHARE_CONCEPTS,
        )

    out: dict[str, list[Bar]] = {}
    built_map: dict[str, BuiltBasket] = {}
    for symbol in symbols:
        members = BASKET_MEMBERS.get(symbol)
        if members is None:
            out[symbol] = truncated_raw[symbol]
            continue
        else:
            pass
        built = build_basket_series(symbol, members, full_raw, facts_map, as_of=as_of)
        out[symbol] = built.bars
        built_map[symbol] = built
    return out, truncated_raw, built_map


def screen_bars(
    conn: sqlite3.Connection,
    as_of: str | None = None,
) -> tuple[dict[str, list[Bar]], dict[str, list[Bar]]]:
    """Load daily bars for all sector-group instruments and synthesize custom baskets."""
    bars, truncated_raw, _ = build_screen_baskets(conn, as_of=as_of)
    return bars, truncated_raw


def _desired_holdings(
    conn: sqlite3.Connection,
    symbol: str,
    built: BuiltBasket,
    as_of: str,
) -> list[Holding]:
    members = BASKET_MEMBERS[symbol]
    if built.weighting_mode == "capped_cw":
        rows = [
            (
                idx,
                Holding(
                    asset=name,
                    name=store.instrument_name(conn, name),
                    weight=round(built.latest_weights.get(name, 0.0) * 100.0, 4),
                    as_of=as_of,
                ),
            )
            for idx, name in enumerate(members)
        ]
        rows.sort(key=lambda item: (-item[1].weight, item[0]))
        return [holding for _, holding in rows]
    else:
        eq_weight = 100.0 / len(members)
        return [
            Holding(
                asset=name,
                name=store.instrument_name(conn, name),
                weight=eq_weight,
                as_of=as_of,
            )
            for name in members
        ]


def materialize_baskets(conn: sqlite3.Connection, fetched_at: str) -> int:
    """Persist custom basket bars and latest `Capped-CW` (or EW fallback) holdings."""
    _, _, built_map = build_screen_baskets(conn)
    updated = 0
    for symbol in BASKET_MEMBERS:
        built = built_map.get(symbol)
        if built is None or len(built.bars) < 2:
            continue
        else:
            pass
        series = built.bars
        source = BASKET_V2_SOURCE if built.weighting_mode == "capped_cw" else BASKET_EW_SOURCE
        as_of = series[-1].date
        desired = _desired_holdings(conn, symbol, built, as_of)

        stored_bars = store.get_bars(conn, symbol)
        source_row = conn.execute(
            "SELECT source FROM daily_bars WHERE symbol = ? ORDER BY date DESC LIMIT 1",
            (symbol,),
        ).fetchone()
        stored_source = str(source_row[0]) if source_row is not None else None
        bars_match = (
            stored_source == source
            and len(stored_bars) == len(series)
            and all(
                a.date == b.date and abs(a.close - b.close) < 1e-6
                for a, b in zip(stored_bars, series, strict=True)
            )
        )

        stored_holdings = store.get_holdings(conn, symbol)
        stored_weights = {h["asset"]: float(h["weight"]) for h in stored_holdings}
        desired_weights = {d.asset: d.weight for d in desired}
        holdings_match = set(stored_weights) == set(desired_weights) and all(
            abs(stored_weights[k] - desired_weights[k]) < 1e-4 for k in desired_weights
        )

        if bars_match and holdings_match:
            continue
        else:
            pass
        store.upsert_instrument(conn, symbol, "etf", BASKET_LABELS[symbol])
        store.replace_bars(conn, symbol, series, source, fetched_at)
        store.replace_holdings(conn, symbol, desired, fetched_at)
        updated += 1
    if updated > 0:
        store.bump_generation(conn)
        conn.commit()
    else:
        pass
    return updated
