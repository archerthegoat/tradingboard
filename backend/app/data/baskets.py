"""Custom theme basket synthesis (`basket-v2` Capped-CW + whole-series EW fallback) and
write-side materialization into `instruments(kind='basket')` + `basket_constituents`."""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.data import store
from app.data import themes as themes_data
from app.data.fmp import Holding
from app.domain import baskets as domain_baskets
from app.domain import edgar_facts as ef
from app.domain import market, sectors
from app.domain import share_basis as sb
from app.domain.bars import Bar
from app.domain.market import Series
from app.universe import BASKET_LABELS, BASKET_MEMBERS, SECTOR_GROUPS, ThemeMemberRole

WeightingMode = Literal["capped_cw", "equal_weight_fallback"]
CoverageStatus = Literal["complete", "partial_mcap_fallback", "data_incomplete"]

# Require >= 1 trading year (252 sessions, matching `STRETCH_MIN_PCT_OBS`, covering 6M returns and
# 30-week weekly RRG) whenever EW history is at least that long, preventing a short Capped-CW tail
# from blanking 3M/6M returns, weekly RRG, or stretch percentile ranks.
MIN_CAPPED_CW_BARS = sectors.STRETCH_MIN_PCT_OBS
MIN_BAR_COVERAGE_RATIO = 0.70
MAX_TRAILING_FEED_LAG_SESSIONS = 5
BASKET_V2_SOURCE = "basket-v2:capped_cw"
BASKET_EW_SOURCE = "basket"
BASKET_MCAP_FALLBACK_META_PREFIX = "basket_mcap_fallback:"


@dataclass(frozen=True, slots=True)
class BuiltBasket:
    symbol: str
    bars: list[Bar]
    weighting_mode: WeightingMode
    latest_weights: dict[str, float]
    excluded_symbols: tuple[str, ...]
    has_segment_breaks: bool
    unverified_after_filing_members: tuple[str, ...] = ()
    configured_count: int = 0
    bar_coverage_count: int = 0
    bar_coverage_ratio: float = 0.0
    coverage_status: CoverageStatus = "complete"
    data_incomplete: bool = False
    mcap_fallback_members: tuple[str, ...] = ()


def get_basket_constituents(conn: sqlite3.Connection, basket: str) -> list[sqlite3.Row]:
    """Read stored constituent weights and roles for a custom basket from `basket_constituents`."""
    return conn.execute(
        "SELECT asset, name, weight, as_of, role FROM basket_constituents "
        "WHERE basket = ? ORDER BY weight DESC, asset ASC",
        (basket,),
    ).fetchall()


def _mcap_fallback_meta_key(symbol: str) -> str:
    return f"{BASKET_MCAP_FALLBACK_META_PREFIX}{symbol}"


def get_basket_mcap_fallback_members(
    conn: sqlite3.Connection,
    symbol: str,
) -> tuple[str, ...]:
    """Read persisted mcap-fallback member symbols for a materialized basket from `meta`."""
    row = conn.execute(
        "SELECT value FROM meta WHERE key = ?",
        (_mcap_fallback_meta_key(symbol),),
    ).fetchone()
    if row is None or not row[0]:
        return ()
    else:
        pass
    try:
        raw = json.loads(str(row[0]))
    except (TypeError, ValueError):
        return ()
    if isinstance(raw, list):
        return tuple(str(s) for s in raw if isinstance(s, str) and s)
    else:
        return ()


def get_basket_mcap_fallback_members_batch(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
) -> dict[str, tuple[str, ...]]:
    """Batch-read persisted mcap-fallback member symbols for materialized baskets from `meta`."""
    if not symbols:
        return {}
    else:
        pass
    keys = [_mcap_fallback_meta_key(sym) for sym in symbols]
    out: dict[str, tuple[str, ...]] = {}
    prefix_len = len(BASKET_MCAP_FALLBACK_META_PREFIX)
    for key, val in conn.execute(
        "SELECT key, value FROM meta WHERE key IN (SELECT DISTINCT value FROM json_each(?))",
        (json.dumps(keys),),
    ):
        sym = str(key)[prefix_len:]
        if not val:
            out[sym] = ()
            continue
        else:
            pass
        try:
            raw = json.loads(str(val))
        except (TypeError, ValueError):
            out[sym] = ()
            continue
        if isinstance(raw, list):
            out[sym] = tuple(str(s) for s in raw if isinstance(s, str) and s)
        else:
            out[sym] = ()
    return out


def set_basket_mcap_fallback_members(
    conn: sqlite3.Connection,
    symbol: str,
    members: Sequence[str],
) -> None:
    """Persist sorted mcap-fallback member list for a materialized basket in `meta`."""
    payload = json.dumps(sorted(set(members)))
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (_mcap_fallback_meta_key(symbol), payload),
    )


def replace_basket_constituents(
    conn: sqlite3.Connection,
    basket: str,
    holdings: Sequence[Holding],
    fetched_at: str,
    *,
    roles: Mapping[str, str] | None = None,
) -> None:
    """Persist custom basket weights & roles in `basket_constituents` (`etf_holdings` clean)."""
    role_map = roles if roles is not None else {}
    conn.execute("DELETE FROM basket_constituents WHERE basket = ?", (basket,))
    conn.execute("DELETE FROM etf_holdings WHERE etf = ?", (basket,))
    conn.executemany(
        "INSERT INTO basket_constituents (basket, asset, name, weight, as_of, fetched_at, role) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (
                basket,
                h.asset,
                h.name,
                h.weight,
                h.as_of,
                fetched_at,
                role_map.get(h.asset, "pure_play"),
            )
            for h in holdings
        ],
    )


def blend_missing_mcap_weights(
    active_members: Sequence[str],
    cw_weights: Mapping[str, float],
    *,
    min_cap: float = domain_baskets.MIN_CAP,
    cap_numerator: float = domain_baskets.CAP_NUMERATOR,
) -> tuple[dict[str, float], tuple[str, ...]]:
    """Assign fair equal-weight shares (`1 / N_active`) to active members lacking SEC PIT mcap.

    Preserves `sum(w) == 1.0`, `0 < w_i <= cap`, and exact relative proportions among known-mcap
    members so foreign/ADR members (`NBIS`, `SKHY`) or share-basis gaps (`DG`, `CRWD`) never render
    with `0.0%` weight when actively trading.
    """
    ordered_active = list(dict.fromkeys(active_members))
    n_active = len(ordered_active)
    if n_active == 0:
        return {}, ()
    else:
        pass

    known: dict[str, float] = {}
    missing: list[str] = []
    for sym in ordered_active:
        w = cw_weights.get(sym)
        if w is not None and math.isfinite(w) and w > 0.0:
            known[sym] = float(w)
        else:
            missing.append(sym)

    if not missing:
        tot = math.fsum(known.values())
        if tot > 0.0 and abs(tot - 1.0) > 1e-12:
            return {sym: w / tot for sym, w in known.items()}, ()
        else:
            return known, ()
    else:
        pass

    if not known:
        eq = 1.0 / n_active
        return {sym: eq for sym in ordered_active}, tuple(missing)
    else:
        pass

    cap = min(1.0, max(min_cap, cap_numerator / n_active))
    w_miss = min(cap, 1.0 / n_active)
    fixed: dict[str, float] = {sym: w_miss for sym in missing}
    remaining = max(0.0, 1.0 - w_miss * len(missing))

    free: dict[str, float] = dict(known)
    for _ in range(len(known) + 1):
        if not free:
            break
        else:
            pass
        tot_free = math.fsum(free.values())
        if tot_free <= 0.0:
            break
        else:
            pass
        over = [sym for sym, val in free.items() if remaining * (val / tot_free) > cap + 1e-15]
        if not over:
            for sym, val in free.items():
                fixed[sym] = remaining * (val / tot_free)
            free.clear()
            break
        else:
            for sym in over:
                fixed[sym] = cap
                remaining = max(0.0, remaining - cap)
                del free[sym]

    tot_all = math.fsum(fixed.values())
    if tot_all > 0.0 and abs(tot_all - 1.0) > 1e-12:
        fixed = {sym: w / tot_all for sym, w in fixed.items()}
    else:
        pass
    return fixed, tuple(missing)


def _closes(bars: list[Bar]) -> Series:
    return [(b.date, b.close) for b in bars]


def _truncate_bars(bars: list[Bar], as_of: str | None) -> list[Bar]:
    if as_of is None:
        return list(bars)
    else:
        cutoff = date.fromisoformat(as_of[:10])
        return [b for b in bars if date.fromisoformat(b.date[:10]) <= cutoff]


def _has_bar_on_day(bars: Sequence[Bar], target_day: str) -> bool:
    for bar in reversed(bars[-10:]):
        d = bar.date[:10]
        if d == target_day:
            return True
        elif d < target_day:
            return False
        else:
            pass
    return False


def full_membership_since(
    symbol: str,
    member_bars: Mapping[str, list[Bar]],
    basket_series: list[Bar],
    *,
    members: Sequence[str] | None = None,
) -> str | None:
    """Earliest date in `basket_series` on or after every index member has started trading.

    Returns `None` when `symbol` is not a custom basket, `basket_series` is empty, or any
    configured index member has zero visible bars (preventing partial-membership or
    future-informed rank histories).
    """
    eff_members = members if members is not None else BASKET_MEMBERS.get(symbol)
    if eff_members is None or not basket_series:
        return None
    else:
        pass
    first_dates: list[date] = []
    for name in eff_members:
        rows = member_bars.get(name) or []
        if not rows:
            return None
        else:
            first_dates.append(min(date.fromisoformat(b.date[:10]) for b in rows))
    if not first_dates:
        return None
    else:
        pass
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
    - Active members trading on the latest session whose SEC PIT shares are absent (e.g. foreign
      ADRs or share-basis gaps) receive fair equal-weight normalization (`1 / N_active`) instead of
      `0.0%` weight.
    - Enforces an explicit `<70%` bar-coverage health gate exposing `coverage_status` and
      `data_incomplete` instead of silent 0% ghost rows.
    """
    configured_count = len(members)
    truncated: dict[str, list[Bar]] = {
        name: _truncate_bars(member_bars.get(name, []), as_of) for name in members
    }
    parts = [truncated[name] for name in members if truncated[name]]
    if len(parts) < 2:
        cov_ratio = (len(parts) / configured_count) if configured_count > 0 else 0.0
        return BuiltBasket(
            symbol=symbol,
            bars=[],
            weighting_mode="equal_weight_fallback",
            latest_weights={},
            excluded_symbols=tuple(members),
            has_segment_breaks=False,
            configured_count=configured_count,
            bar_coverage_count=len(parts),
            bar_coverage_ratio=round(cov_ratio, 4),
            coverage_status="data_incomplete",
            data_incomplete=True,
        )
    else:
        pass

    closes = [_closes(part) for part in parts]
    ew_series = market.linked_basket(closes)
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
        ew_dates = [d for d, _ in ew_series]
        tail_dates = ew_dates[-MAX_TRAILING_FEED_LAG_SESSIONS:]
        member_date_sets = [{b.date for b in truncated[m]} for m in members]
        min_cov_members = max(2, math.ceil(configured_count * MIN_BAR_COVERAGE_RATIO - 1e-9))
        fresh_floor = ew_dates[-1]
        for day in reversed(tail_dates):
            if sum(1 for ds in member_date_sets if day in ds) >= min_cov_members:
                fresh_floor = day
                break
            else:
                pass
        ew_floor_len = sum(1 for d in ew_dates if d <= fresh_floor)
        min_needed = min(max(2, min_capped_cw_bars), max(2, ew_floor_len))
    else:
        min_needed = max(2, min_capped_cw_bars)
        fresh_floor = max_member_day

    if (
        len(latest_seg) >= 2
        and len(latest_seg) >= min_needed
        and latest_seg[-1].date >= fresh_floor
    ):
        cw_bars = [Bar(pt.date, pt.level, pt.level, pt.level, pt.level, None) for pt in latest_seg]
        latest_day = latest_seg[-1].date[:10]
        raw_cw_weights = dict(latest_seg[-1].weights)
        active_on_latest = [m for m in members if _has_bar_on_day(truncated[m], latest_day)]
        blended_weights, mcap_fallback = blend_missing_mcap_weights(
            active_on_latest, raw_cw_weights
        )
        bar_cov_count = len(active_on_latest)
        bar_cov_ratio = (bar_cov_count / configured_count) if configured_count > 0 else 0.0
        incomplete = bar_cov_ratio < MIN_BAR_COVERAGE_RATIO
        if incomplete:
            cov_status: CoverageStatus = "data_incomplete"
        elif mcap_fallback:
            cov_status = "partial_mcap_fallback"
        else:
            cov_status = "complete"
        still_excluded = tuple(
            s for s in latest_seg[-1].excluded_symbols if s not in blended_weights
        )
        weighted_set = set(raw_cw_weights)
        return BuiltBasket(
            symbol=symbol,
            bars=cw_bars,
            weighting_mode="capped_cw",
            latest_weights=blended_weights,
            excluded_symbols=still_excluded,
            has_segment_breaks=cw.has_segment_breaks,
            unverified_after_filing_members=tuple(
                m for m in unverified_members if m in weighted_set
            ),
            configured_count=configured_count,
            bar_coverage_count=bar_cov_count,
            bar_coverage_ratio=round(bar_cov_ratio, 4),
            coverage_status=cov_status,
            data_incomplete=incomplete,
            mcap_fallback_members=mcap_fallback,
        )
    else:
        ew_latest = ew_series[-1][0][:10] if ew_series else None
        active_on_latest = (
            [m for m in members if _has_bar_on_day(truncated[m], ew_latest)]
            if ew_latest is not None
            else []
        )
        bar_cov_count = len(active_on_latest)
        bar_cov_ratio = (bar_cov_count / configured_count) if configured_count > 0 else 0.0
        incomplete = (len(ew_series) < 2) or (bar_cov_ratio < MIN_BAR_COVERAGE_RATIO)
        cov_status = "data_incomplete" if incomplete else "complete"
        eq_w = 1.0 / len(members)
        return BuiltBasket(
            symbol=symbol,
            bars=[Bar(d, v, v, v, v, None) for d, v in ew_series],
            weighting_mode="equal_weight_fallback",
            latest_weights={m: eq_w for m in members},
            excluded_symbols=(),
            has_segment_breaks=cw.has_segment_breaks,
            unverified_after_filing_members=(),
            configured_count=configured_count,
            bar_coverage_count=bar_cov_count,
            bar_coverage_ratio=round(bar_cov_ratio, 4),
            coverage_status=cov_status,
            data_incomplete=incomplete,
            mcap_fallback_members=(),
        )


def build_basket(
    conn: sqlite3.Connection,
    symbol: str,
    as_of: str | None = None,
) -> BuiltBasket | None:
    """Compute a single custom basket series (`Capped-CW` or whole-series EW fallback).

    Synthesizes bars and computes bar coverage STRICTLY over `index_members`
    (`pure_play + supply_chain`), never `ecosystem_giant`. Returns `None` when `symbol`
    is a real instrument rather than a configured custom basket.
    """
    role_map = themes_data.get_basket_members_by_role(conn, symbol)
    if role_map is None:
        return None
    else:
        pass
    members = themes_data.index_members_from_roles(role_map)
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
    index_map = themes_data.get_basket_index_members_map(conn)
    needed = {name for s in symbols for name in index_map.get(s, (s,))}
    full_raw = {s: store.get_bars(conn, s) for s in needed}
    truncated_raw = {s: _truncate_bars(bars, as_of) for s, bars in full_raw.items()}

    basket_member_syms = sorted(
        {name for sym in symbols if sym in index_map for name in index_map[sym]}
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
        members = index_map.get(symbol)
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
    *,
    role_map: Mapping[ThemeMemberRole, tuple[str, ...]] | None = None,
) -> tuple[list[Holding], dict[str, ThemeMemberRole]]:
    eff_roles: dict[ThemeMemberRole, tuple[str, ...]]
    if role_map is not None:
        eff_roles = dict(role_map)
    else:
        loaded = themes_data.get_basket_members_by_role(conn, symbol)
        eff_roles = (
            loaded
            if loaded is not None
            else {
                "pure_play": BASKET_MEMBERS[symbol],
                "supply_chain": (),
                "ecosystem_giant": (),
            }
        )
    members = themes_data.index_members_from_roles(eff_roles)
    giants = eff_roles.get("ecosystem_giant", ())
    role_lookup = themes_data.role_lookup_from_roles(eff_roles)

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
        out_holdings = [holding for _, holding in rows]
    else:
        eq_weight = round(100.0 / len(members), 4) if members else 0.0
        out_holdings = [
            Holding(
                asset=name,
                name=store.instrument_name(conn, name),
                weight=eq_weight,
                as_of=as_of,
            )
            for name in members
        ]
    for g_sym in giants:
        out_holdings.append(
            Holding(
                asset=g_sym,
                name=store.instrument_name(conn, g_sym),
                weight=0.0,
                as_of=as_of,
            )
        )
    return out_holdings, role_lookup


def materialize_baskets(conn: sqlite3.Connection, fetched_at: str) -> int:
    """Persist custom basket bars (`kind='basket'`) and 3-role weights in `basket_constituents`."""
    all_roles = themes_data.get_all_basket_members_by_role(conn)
    labels_map = themes_data.get_basket_labels_map(conn)
    _, _, built_map = build_screen_baskets(conn)
    updated = 0
    for symbol, role_map in all_roles.items():
        built = built_map.get(symbol)
        if built is None or len(built.bars) < 2:
            continue
        else:
            pass
        series = built.bars
        source = BASKET_V2_SOURCE if built.weighting_mode == "capped_cw" else BASKET_EW_SOURCE
        as_of = series[-1].date
        desired, desired_roles = _desired_holdings(conn, symbol, built, as_of, role_map=role_map)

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

        inst_row = store.instrument(conn, symbol)
        kind_match = inst_row is not None and str(inst_row["kind"]) == "basket"
        stray_etf_rows = conn.execute(
            "SELECT 1 FROM etf_holdings WHERE etf = ? LIMIT 1", (symbol,)
        ).fetchone()

        stored_constituents = get_basket_constituents(conn, symbol)
        stored_weights = {str(h["asset"]): float(h["weight"]) for h in stored_constituents}
        stored_roles = {str(h["asset"]): str(h["role"]) for h in stored_constituents}
        desired_weights = {d.asset: d.weight for d in desired}
        holdings_match = (
            stray_etf_rows is None
            and set(stored_weights) == set(desired_weights)
            and stored_roles == desired_roles
            and all(abs(stored_weights[k] - desired_weights[k]) < 1e-4 for k in desired_weights)
        )

        desired_fallback = tuple(sorted(set(built.mcap_fallback_members)))
        desired_fallback_json = json.dumps(list(desired_fallback))
        stored_fallback_row = conn.execute(
            "SELECT value FROM meta WHERE key = ?",
            (_mcap_fallback_meta_key(symbol),),
        ).fetchone()
        fallback_match = (
            stored_fallback_row is not None and str(stored_fallback_row[0]) == desired_fallback_json
        )

        if bars_match and holdings_match and kind_match and fallback_match:
            continue
        else:
            pass
        store.upsert_instrument(
            conn, symbol, "basket", labels_map.get(symbol, BASKET_LABELS.get(symbol, symbol))
        )
        store.replace_bars(conn, symbol, series, source, fetched_at)
        replace_basket_constituents(conn, symbol, desired, fetched_at, roles=desired_roles)
        set_basket_mcap_fallback_members(conn, symbol, desired_fallback)
        updated += 1
    if updated > 0:
        store.bump_generation(conn)
        conn.commit()
    else:
        pass
    return updated
