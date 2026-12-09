"""Strong-sector classification, universe assembly, and dual-tag assignment. Pure functions."""

from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from app.domain.rrg import Quadrant

STRONG_QUADRANTS = frozenset({"领先", "改善"})


@dataclass(frozen=True, slots=True)
class SectorStrength:
    symbol: str
    label: str
    quadrant: Quadrant | None
    trend: str
    rel_1m: float | None
    rel_3m: float | None


@dataclass(frozen=True, slots=True)
class SymbolTags:
    primary_sector: str | None
    theme_tags: tuple[str, ...]
    strong_xl: str | None
    strong_themes: tuple[str, ...]
    in_strong_xl: bool
    in_strong_theme: bool
    in_strong_sector: bool
    strong_sectors: tuple[str, ...]


def classify_strong_group(
    sectors: Sequence[SectorStrength], top_k: int = 3, min_rel_1m: float = 0.0
) -> tuple[str, ...]:
    """Rank one homogeneous group (XL or THEMES) and return at most top_k strong symbols.

    Excludes downtrends (trend == "下降"), requires rel_1m >= min_rel_1m, and requires
    RRG quadrant in {领先, 改善} (falling back to trend == "上升" when quadrant is None).
    """
    if top_k < 0:
        raise ValueError("top_k must be non-negative")
    else:
        pass
    if top_k == 0:
        return ()
    else:
        pass

    eligible: list[SectorStrength] = []
    for row in sectors:
        if row.rel_1m is None or row.rel_1m < min_rel_1m:
            continue
        else:
            pass
        if row.trend == "下降":
            continue
        else:
            pass
        if row.quadrant is not None:
            if row.quadrant in STRONG_QUADRANTS:
                eligible.append(row)
            else:
                pass
        else:
            if row.trend == "上升":
                eligible.append(row)
            else:
                pass

    eligible.sort(
        key=lambda r: (
            -(r.rel_1m if r.rel_1m is not None else float("-inf")),
            -(r.rel_3m if r.rel_3m is not None else float("-inf")),
            r.symbol,
        )
    )
    return tuple(row.symbol for row in eligible[:top_k])


def build_universe(
    spx_members: Sequence[str], basket_members: Mapping[str, Sequence[str]]
) -> tuple[str, ...]:
    """SPX members plus non-SPX tickers from custom theme baskets, in deterministic order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for symbol in spx_members:
        if symbol not in seen:
            seen.add(symbol)
            ordered.append(symbol)
        else:
            pass
    extras = sorted(
        {symbol for members in basket_members.values() for symbol in members if symbol not in seen}
    )
    ordered.extend(extras)
    return tuple(ordered)


def _canonical(symbol: str) -> str:
    return symbol.replace(".", "-")


def assign_tags(
    symbols: Sequence[str],
    xl_order: Sequence[str],
    theme_order: Sequence[str],
    xl_holdings: Mapping[str, Sequence[tuple[str, float]]],
    theme_holdings: Mapping[str, Sequence[tuple[str, float]]],
    basket_members: Mapping[str, Sequence[str]],
    strong_xl: AbstractSet[str],
    strong_themes: AbstractSet[str],
    gics_sectors: Mapping[str, str] | None = None,
) -> dict[str, SymbolTags]:
    """Map each symbol to its GICS XL primary sector (falling back to heaviest XL holding)
    and matching theme/basket tags, keeping strong XL and strong theme membership separated."""
    xl_rank = {etf: idx for idx, etf in enumerate(xl_order)}
    gics_lookup: dict[str, str] = {}
    if gics_sectors is not None:
        for asset, etf in gics_sectors.items():
            if etf in xl_rank:
                gics_lookup[_canonical(asset)] = etf
            else:
                pass
    else:
        pass

    best_xl: dict[str, tuple[float, int, str]] = {}
    for etf in xl_order:
        for asset, weight in xl_holdings.get(etf, ()):
            key = _canonical(asset)
            candidate = (weight, -xl_rank[etf], etf)
            prev = best_xl.get(key)
            if prev is None or candidate > prev:
                best_xl[key] = candidate
            else:
                pass

    theme_lookup: dict[str, set[str]] = {}
    for theme in theme_order:
        members: set[str] = set()
        for asset, _weight in theme_holdings.get(theme, ()):
            members.add(_canonical(asset))
        for asset in basket_members.get(theme, ()):
            members.add(_canonical(asset))
        for key in members:
            theme_lookup.setdefault(key, set()).add(theme)

    out: dict[str, SymbolTags] = {}
    for symbol in symbols:
        key = _canonical(symbol)
        gics_primary = gics_lookup.get(key)
        if gics_primary is not None:
            primary: str | None = gics_primary
        else:
            primary_entry = best_xl.get(key)
            primary = primary_entry[2] if primary_entry is not None else None
        raw_themes = theme_lookup.get(key, set())
        themes = tuple(t for t in theme_order if t in raw_themes)
        matched_xl = primary if primary is not None and primary in strong_xl else None
        matched_themes = tuple(t for t in themes if t in strong_themes)
        in_xl = matched_xl is not None
        in_theme = bool(matched_themes)
        combined = tuple(
            dict.fromkeys(((matched_xl,) if matched_xl is not None else ()) + matched_themes)
        )
        out[symbol] = SymbolTags(
            primary_sector=primary,
            theme_tags=themes,
            strong_xl=matched_xl,
            strong_themes=matched_themes,
            in_strong_xl=in_xl,
            in_strong_theme=in_theme,
            in_strong_sector=in_xl or in_theme,
            strong_sectors=combined,
        )
    return out
