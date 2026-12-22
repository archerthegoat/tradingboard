"""DB-backed editable theme taxonomy & 3-role exposure engine (`theme_definitions`/`theme_members`).

Falls back seamlessly to `app.universe` defaults whenever `theme_definitions` has not been seeded
yet (e.g., ephemeral in-memory test DBs), while never overwriting user edits once seeded.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from app.universe import (
    BASKET_LABELS,
    BASKET_PURITY_NOTES,
    BASKET_ROLE_MEMBERS,
    THEME_BASKET_SPECS,
    THEME_CLUSTERS,
    THEMES,
    TRACKED,
    SectorAssetClass,
    ThemeMemberRole,
)

_TRACKED_LABELS: dict[str, str] = {sym: label for sym, label, _ in TRACKED}
_SPEC_BY_SYMBOL = {spec.symbol: spec for spec in THEME_BASKET_SPECS}


@dataclass(frozen=True, slots=True)
class ThemeMemberRecord:
    theme_symbol: str
    member_symbol: str
    role: ThemeMemberRole
    note: str | None
    added_at: str


@dataclass(frozen=True, slots=True)
class ThemeDefinitionRecord:
    symbol: str
    label: str
    asset_class: SectorAssetClass
    cluster: str
    description: str | None
    purity_note: str | None
    active: bool
    sort_order: int
    updated_at: str
    members: tuple[ThemeMemberRecord, ...] = ()


def default_theme_records(now_iso: str = "") -> list[ThemeDefinitionRecord]:
    """Build canonical Sector Model v2 theme definitions + 3-role members from `app.universe`."""
    records: list[ThemeDefinitionRecord] = []
    for idx, sym in enumerate(THEMES):
        spec = _SPEC_BY_SYMBOL.get(sym)
        if spec is not None:
            members: list[ThemeMemberRecord] = []
            for role, group in (
                ("pure_play", spec.pure_play),
                ("supply_chain", spec.supply_chain),
                ("ecosystem_giant", spec.ecosystem_giant),
            ):
                for m_sym in group:
                    members.append(
                        ThemeMemberRecord(
                            theme_symbol=sym,
                            member_symbol=m_sym,
                            role=role,
                            note=None,
                            added_at=now_iso,
                        )
                    )
            records.append(
                ThemeDefinitionRecord(
                    symbol=sym,
                    label=spec.label,
                    asset_class="basket",
                    cluster=spec.cluster,
                    description=spec.description or None,
                    purity_note=spec.purity_note,
                    active=True,
                    sort_order=idx,
                    updated_at=now_iso,
                    members=tuple(members),
                )
            )
        else:
            records.append(
                ThemeDefinitionRecord(
                    symbol=sym,
                    label=_TRACKED_LABELS.get(sym, sym),
                    asset_class="etf",
                    cluster=THEME_CLUSTERS.get(sym, "cyclical_bio"),
                    description=None,
                    purity_note=None,
                    active=True,
                    sort_order=idx,
                    updated_at=now_iso,
                    members=(),
                )
            )
    return records


def _has_seeded_themes(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute("SELECT 1 FROM theme_definitions LIMIT 1").fetchone()
        return row is not None
    except sqlite3.OperationalError:
        return False


def ensure_default_themes_seeded(conn: sqlite3.Connection, now_iso: str) -> int:
    """Idempotently seed `theme_definitions` and `theme_members` when empty (never overwrites)."""
    if _has_seeded_themes(conn):
        return 0
    else:
        pass
    defaults = default_theme_records(now_iso)
    for rec in defaults:
        conn.execute(
            "INSERT OR IGNORE INTO theme_definitions ("
            "symbol, label, asset_class, cluster, description, purity_note, "
            "active, sort_order, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rec.symbol,
                rec.label,
                rec.asset_class,
                rec.cluster,
                rec.description,
                rec.purity_note,
                1 if rec.active else 0,
                rec.sort_order,
                rec.updated_at,
            ),
        )
        if rec.members:
            conn.executemany(
                "INSERT OR IGNORE INTO theme_members ("
                "theme_symbol, member_symbol, role, note, added_at"
                ") VALUES (?, ?, ?, ?, ?)",
                [
                    (m.theme_symbol, m.member_symbol, m.role, m.note, m.added_at)
                    for m in rec.members
                ],
            )
        else:
            pass
    return len(defaults)


def list_active_themes(conn: sqlite3.Connection) -> list[ThemeDefinitionRecord]:
    """Return active themes with role-tagged members (falls back to `universe.py` when unseeded)."""
    if not _has_seeded_themes(conn):
        return default_theme_records()
    else:
        pass
    def_rows = conn.execute(
        "SELECT symbol, label, asset_class, cluster, description, purity_note, "
        "active, sort_order, updated_at "
        "FROM theme_definitions WHERE active = 1 ORDER BY sort_order ASC, symbol ASC"
    ).fetchall()
    mem_rows = conn.execute(
        "SELECT tm.theme_symbol, tm.member_symbol, tm.role, tm.note, tm.added_at "
        "FROM theme_members tm "
        "JOIN theme_definitions td ON td.symbol = tm.theme_symbol "
        "WHERE td.active = 1 "
        "ORDER BY tm.rowid ASC"
    ).fetchall()
    members_by_theme: dict[str, list[ThemeMemberRecord]] = {}
    for row in mem_rows:
        t_sym = str(row["theme_symbol"])
        members_by_theme.setdefault(t_sym, []).append(
            ThemeMemberRecord(
                theme_symbol=t_sym,
                member_symbol=str(row["member_symbol"]),
                role=row["role"],
                note=str(row["note"]) if row["note"] is not None else None,
                added_at=str(row["added_at"]),
            )
        )
    out: list[ThemeDefinitionRecord] = []
    for row in def_rows:
        sym = str(row["symbol"])
        out.append(
            ThemeDefinitionRecord(
                symbol=sym,
                label=str(row["label"]),
                asset_class=row["asset_class"],
                cluster=str(row["cluster"]),
                description=str(row["description"]) if row["description"] is not None else None,
                purity_note=str(row["purity_note"]) if row["purity_note"] is not None else None,
                active=bool(row["active"]),
                sort_order=int(row["sort_order"]),
                updated_at=str(row["updated_at"]),
                members=tuple(members_by_theme.get(sym, ())),
            )
        )
    return out


def get_theme_definition(conn: sqlite3.Connection, symbol: str) -> ThemeDefinitionRecord | None:
    """Fetch a single active theme definition with members (falls back to `universe.py`)."""
    target = symbol.strip().upper()
    if not _has_seeded_themes(conn):
        for rec in default_theme_records():
            if rec.symbol == target:
                return rec
            else:
                pass
        return None
    else:
        pass
    row = conn.execute(
        "SELECT symbol, label, asset_class, cluster, description, purity_note, "
        "active, sort_order, updated_at "
        "FROM theme_definitions WHERE symbol = ? AND active = 1",
        (target,),
    ).fetchone()
    if row is None:
        return None
    else:
        pass
    mem_rows = conn.execute(
        "SELECT theme_symbol, member_symbol, role, note, added_at "
        "FROM theme_members WHERE theme_symbol = ? ORDER BY rowid ASC",
        (target,),
    ).fetchall()
    members = tuple(
        ThemeMemberRecord(
            theme_symbol=str(r["theme_symbol"]),
            member_symbol=str(r["member_symbol"]),
            role=r["role"],
            note=str(r["note"]) if r["note"] is not None else None,
            added_at=str(r["added_at"]),
        )
        for r in mem_rows
    )
    return ThemeDefinitionRecord(
        symbol=str(row["symbol"]),
        label=str(row["label"]),
        asset_class=row["asset_class"],
        cluster=str(row["cluster"]),
        description=str(row["description"]) if row["description"] is not None else None,
        purity_note=str(row["purity_note"]) if row["purity_note"] is not None else None,
        active=bool(row["active"]),
        sort_order=int(row["sort_order"]),
        updated_at=str(row["updated_at"]),
        members=members,
    )


def get_all_basket_members_by_role(
    conn: sqlite3.Connection,
) -> dict[str, dict[ThemeMemberRole, tuple[str, ...]]]:
    """Return `{basket_symbol: {'pure_play': ..., 'supply_chain': ..., 'ecosystem_giant': ...}}`."""
    if not _has_seeded_themes(conn):
        return {sym: dict(roles) for sym, roles in BASKET_ROLE_MEMBERS.items()}
    else:
        pass
    out: dict[str, dict[ThemeMemberRole, tuple[str, ...]]] = {}
    for rec in list_active_themes(conn):
        if rec.asset_class != "basket":
            continue
        else:
            pass
        pure: list[str] = []
        supply: list[str] = []
        giant: list[str] = []
        for m in rec.members:
            if m.role == "pure_play":
                pure.append(m.member_symbol)
            elif m.role == "supply_chain":
                supply.append(m.member_symbol)
            else:
                giant.append(m.member_symbol)
        out[rec.symbol] = {
            "pure_play": tuple(pure),
            "supply_chain": tuple(supply),
            "ecosystem_giant": tuple(giant),
        }
    return out


def get_basket_members_by_role(
    conn: sqlite3.Connection, symbol: str
) -> dict[ThemeMemberRole, tuple[str, ...]] | None:
    """Return 3-role member tuple dict for an active custom basket, or None for non-baskets."""
    target = symbol.strip().upper()
    if not _has_seeded_themes(conn):
        roles = BASKET_ROLE_MEMBERS.get(target)
        return dict(roles) if roles is not None else None
    else:
        pass
    rec = get_theme_definition(conn, target)
    if rec is None or rec.asset_class != "basket":
        return None
    else:
        pass
    pure: list[str] = []
    supply: list[str] = []
    giant: list[str] = []
    for m in rec.members:
        if m.role == "pure_play":
            pure.append(m.member_symbol)
        elif m.role == "supply_chain":
            supply.append(m.member_symbol)
        else:
            giant.append(m.member_symbol)
    return {
        "pure_play": tuple(pure),
        "supply_chain": tuple(supply),
        "ecosystem_giant": tuple(giant),
    }


def index_members_from_roles(roles: dict[ThemeMemberRole, tuple[str, ...]]) -> tuple[str, ...]:
    """Return index-participating members (`pure_play + supply_chain`), never `ecosystem_giant`."""
    return (*roles.get("pure_play", ()), *roles.get("supply_chain", ()))


def all_members_from_roles(roles: dict[ThemeMemberRole, tuple[str, ...]]) -> tuple[str, ...]:
    """Return all members across all 3 roles (`pure_play + supply_chain + ecosystem_giant`)."""
    return (
        *roles.get("pure_play", ()),
        *roles.get("supply_chain", ()),
        *roles.get("ecosystem_giant", ()),
    )


def role_lookup_from_roles(
    roles: dict[ThemeMemberRole, tuple[str, ...]],
) -> dict[str, ThemeMemberRole]:
    """Invert a basket's role-to-symbols mapping into `{member_symbol: role}`."""
    out: dict[str, ThemeMemberRole] = {}
    for role_key in ("pure_play", "supply_chain", "ecosystem_giant"):
        for sym in roles.get(role_key, ()):
            out[sym] = role_key  # type: ignore[assignment]
    return out


def get_basket_index_members_map(conn: sqlite3.Connection) -> dict[str, tuple[str, ...]]:
    """Return `{basket_symbol: index_members}` strictly excluding `ecosystem_giant`."""
    all_roles = get_all_basket_members_by_role(conn)
    return {sym: index_members_from_roles(roles) for sym, roles in all_roles.items()}


def get_basket_labels_map(conn: sqlite3.Connection) -> dict[str, str]:
    """Return `{basket_symbol: label}` from DB (fallback `BASKET_LABELS`)."""
    if not _has_seeded_themes(conn):
        return dict(BASKET_LABELS)
    else:
        pass
    rows = conn.execute(
        "SELECT symbol, label FROM theme_definitions WHERE active = 1 AND asset_class = 'basket'"
    ).fetchall()
    return {str(r["symbol"]): str(r["label"]) for r in rows}


def get_basket_purity_notes_map(conn: sqlite3.Connection) -> dict[str, str]:
    """Return `{basket_symbol: purity_note}` from DB (fallback `BASKET_PURITY_NOTES`)."""
    if not _has_seeded_themes(conn):
        return dict(BASKET_PURITY_NOTES)
    else:
        pass
    rows = conn.execute(
        "SELECT symbol, purity_note FROM theme_definitions "
        "WHERE active = 1 AND asset_class = 'basket' AND purity_note IS NOT NULL"
    ).fetchall()
    return {str(r["symbol"]): str(r["purity_note"]) for r in rows if str(r["purity_note"]).strip()}


def get_theme_clusters_map(conn: sqlite3.Connection) -> dict[str, str]:
    """Return `{theme_symbol: cluster}` from DB (fallback `THEME_CLUSTERS`)."""
    if not _has_seeded_themes(conn):
        return dict(THEME_CLUSTERS)
    else:
        pass
    rows = conn.execute("SELECT symbol, cluster FROM theme_definitions WHERE active = 1").fetchall()
    return {str(r["symbol"]): str(r["cluster"]) for r in rows}


def find_pure_play_conflicts(
    conn: sqlite3.Connection,
    *,
    excluding_theme: str,
    candidate_pure_plays: Sequence[str],
) -> list[tuple[str, str]]:
    """Return sorted `(member_symbol, owning_theme_symbol)` pairs violating global uniqueness."""
    cleaned = sorted({s.strip().upper() for s in candidate_pure_plays if s.strip()})
    if not cleaned:
        return []
    else:
        pass
    rows = conn.execute(
        "SELECT tm.member_symbol, tm.theme_symbol "
        "FROM theme_members tm "
        "JOIN theme_definitions td ON td.symbol = tm.theme_symbol "
        "WHERE td.active = 1 "
        "  AND td.asset_class = 'basket' "
        "  AND tm.role = 'pure_play' "
        "  AND tm.theme_symbol != ? "
        "  AND tm.member_symbol IN (SELECT DISTINCT value FROM json_each(?)) "
        "ORDER BY tm.member_symbol ASC, tm.theme_symbol ASC",
        (excluding_theme.strip().upper(), json.dumps(cleaned)),
    ).fetchall()
    return [(str(r["member_symbol"]), str(r["theme_symbol"])) for r in rows]
