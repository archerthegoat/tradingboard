"""DB-backed Theme Taxonomy API (`GET /api/themes`, `PUT /api/themes/{symbol}/members`)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.data import longbridge, store
from app.data import themes as themes_data
from app.deps import Conn, Now, ReadConn, require_write_token
from app.domain.dossier import LOCAL_PATH_RE
from app.screens import memo
from app.universe import NON_STOCK_UNIVERSE, SectorAssetClass, ThemeMemberRole

router = APIRouter()


class ThemeMemberItem(BaseModel):
    symbol: str
    role: ThemeMemberRole
    note: str | None = None
    added_at: str | None = None


class ThemeDefinitionItem(BaseModel):
    symbol: str
    label: str
    asset_class: SectorAssetClass
    cluster: str
    description: str | None = None
    purity_note: str | None = None
    active: bool = True
    sort_order: int = 0
    updated_at: str | None = None
    members: list[ThemeMemberItem] = Field(default_factory=list)


class ThemesListResponse(BaseModel):
    themes: list[ThemeDefinitionItem]


class ThemeMemberInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    role: ThemeMemberRole
    note: str | None = None

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        sym = value.strip().upper()
        if not sym or longbridge.US_SYMBOL.match(sym) is None:
            raise ValueError(f"美股成员代码格式不正确：{value!r}")
        else:
            return sym

    @field_validator("note")
    @classmethod
    def validate_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        else:
            pass
        cleaned = " ".join(value.replace("\x00", "").split())
        if len(cleaned) > 300:
            raise ValueError("成员备注长度不能超过 300 字符")
        else:
            pass
        if LOCAL_PATH_RE.search(cleaned) is not None:
            raise ValueError("成员备注禁止包含本机路径")
        else:
            pass
        return cleaned or None


class UpdateThemeMembersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    members: list[ThemeMemberInput] = Field(..., min_length=1, max_length=60)
    purity_note: str | None = None

    @field_validator("purity_note")
    @classmethod
    def validate_purity_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        else:
            pass
        cleaned = " ".join(value.replace("\x00", "").split())
        if len(cleaned) > 400:
            raise ValueError("纯净度说明长度不能超过 400 字符")
        else:
            pass
        if LOCAL_PATH_RE.search(cleaned) is not None:
            raise ValueError("纯净度说明禁止包含本机路径")
        else:
            pass
        return cleaned or None


class UpdateThemeMembersResponse(BaseModel):
    symbol: str
    members: list[ThemeMemberItem]
    added_symbols: list[str]
    removed_symbols: list[str]
    generation: int


def _to_theme_item(rec: themes_data.ThemeDefinitionRecord) -> ThemeDefinitionItem:
    return ThemeDefinitionItem(
        symbol=rec.symbol,
        label=rec.label,
        asset_class=rec.asset_class,
        cluster=rec.cluster,
        description=rec.description,
        purity_note=rec.purity_note,
        active=rec.active,
        sort_order=rec.sort_order,
        updated_at=rec.updated_at or None,
        members=[
            ThemeMemberItem(
                symbol=m.member_symbol,
                role=m.role,
                note=m.note,
                added_at=m.added_at or None,
            )
            for m in rec.members
        ],
    )


@router.get("/api/themes", operation_id="listThemes", response_model=ThemesListResponse)
def list_themes(conn: ReadConn, request: Request = None) -> Any:  # type: ignore[assignment]
    """Return all active themes (`etf` and `basket`) with cluster, purity_note, and role members."""

    def _build() -> ThemesListResponse:
        records = themes_data.list_active_themes(conn)
        return ThemesListResponse(themes=[_to_theme_item(r) for r in records])

    if request is not None:
        return memo.cached_response(request, conn, "themes:list", _build)
    else:
        return memo.remember(conn, "themes:list", _build)


@router.put(
    "/api/themes/{symbol}/members",
    operation_id="updateThemeMembers",
    response_model=UpdateThemeMembersResponse,
    dependencies=[Depends(require_write_token)],
)
def update_theme_members(
    symbol: str,
    body: UpdateThemeMembersRequest,
    conn: Conn,
    now: Now,
) -> UpdateThemeMembersResponse:
    """Atomically replace a custom basket's 3-role members with global pure_play uniqueness."""
    target = symbol.strip().upper()
    now_iso = now.isoformat(timespec="seconds")

    seen: set[str] = set()
    index_count = 0
    pure_play_candidates: list[str] = []
    for item in body.members:
        if item.symbol in seen:
            raise HTTPException(400, f"成员代码重复：{item.symbol}")
        else:
            seen.add(item.symbol)
        if item.symbol in NON_STOCK_UNIVERSE:
            raise HTTPException(
                400, f"{item.symbol} 属于指数/ETF/自定义篮子/宏观代码，不能作为篮子成分股"
            )
        else:
            pass
        if item.role in ("pure_play", "supply_chain"):
            index_count += 1
        else:
            pass
        if item.role == "pure_play":
            pure_play_candidates.append(item.symbol)
        else:
            pass

    if index_count < 1:
        raise HTTPException(400, "自定义篮子至少需要 1 只 pure_play 或 supply_chain 指数成分股")
    else:
        pass

    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        themes_data.ensure_default_themes_seeded(conn, now_iso)
        existing_def = themes_data.get_theme_definition(conn, target)
        if existing_def is None:
            raise HTTPException(404, f"主题 {target} 不存在或未启用")
        else:
            pass
        if existing_def.asset_class != "basket":
            raise HTTPException(
                400, f"{target} 为官方 ETF，不支持手动编辑成分股（仅 custom basket 可编辑）"
            )
        else:
            pass

        active_theme_syms = {
            str(r["symbol"]).upper()
            for r in conn.execute("SELECT symbol FROM theme_definitions").fetchall()
        }
        for item in body.members:
            if item.symbol in active_theme_syms:
                raise HTTPException(400, f"{item.symbol} 是主题/ETF 代码，不能作为篮子成分股")
            else:
                pass
            inst_kind = store.instrument_kind(conn, item.symbol)
            if inst_kind is not None and inst_kind != "stock":
                raise HTTPException(
                    400, f"{item.symbol} 在库内类型为 {inst_kind}，篮子成员仅支持个股"
                )
            else:
                pass

        conflicts = themes_data.find_pure_play_conflicts(
            conn,
            excluding_theme=target,
            candidate_pure_plays=pure_play_candidates,
        )
        if conflicts:
            summary = "、".join(f"{msym}（已归属 {tsym}）" for msym, tsym in conflicts)
            raise HTTPException(
                409,
                f"pure_play 全局互斥冲突：{summary}；"
                "如需跨主题引用请改用 supply_chain 或 ecosystem_giant",
            )
        else:
            pass

        old_added_at = {m.member_symbol: m.added_at for m in existing_def.members}
        old_set = set(old_added_at)
        new_symbols = [m.symbol for m in body.members]
        new_set = set(new_symbols)
        added_symbols = [s for s in new_symbols if s not in old_set]
        removed_symbols = sorted(old_set - new_set)

        conn.execute("DELETE FROM theme_members WHERE theme_symbol = ?", (target,))
        rows_to_insert: list[tuple[str, str, str, str | None, str]] = []
        result_items: list[ThemeMemberItem] = []
        for item in body.members:
            ts = old_added_at.get(item.symbol) or now_iso
            rows_to_insert.append((target, item.symbol, item.role, item.note, ts))
            result_items.append(
                ThemeMemberItem(
                    symbol=item.symbol,
                    role=item.role,
                    note=item.note,
                    added_at=ts,
                )
            )
            if store.instrument(conn, item.symbol) is None:
                store.upsert_instrument(conn, item.symbol, "stock", None)
            else:
                pass
        conn.executemany(
            "INSERT INTO theme_members (theme_symbol, member_symbol, role, note, added_at) "
            "VALUES (?, ?, ?, ?, ?)",
            rows_to_insert,
        )
        if body.purity_note is not None:
            conn.execute(
                "UPDATE theme_definitions SET purity_note = ?, updated_at = ? WHERE symbol = ?",
                (body.purity_note, now_iso, target),
            )
        else:
            conn.execute(
                "UPDATE theme_definitions SET updated_at = ? WHERE symbol = ?",
                (now_iso, target),
            )
        # Purge stale materialized basket rows so next sectors/detail read reflects the edit.
        conn.execute("DELETE FROM basket_constituents WHERE basket = ?", (target,))
        conn.execute(
            "DELETE FROM daily_bars "
            "WHERE symbol = ? AND source IN ('basket', 'basket-v2:capped_cw')",
            (target,),
        )
        conn.execute("DELETE FROM meta WHERE key = ?", (f"basket_mcap_fallback:{target}",))
        gen = store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise

    memo.invalidate(conn, "sectors")
    memo.invalidate(conn, "sector")
    memo.invalidate(conn, "themes")
    memo.invalidate(conn, "search_index")
    memo.invalidate(conn, "momentum")
    return UpdateThemeMembersResponse(
        symbol=target,
        members=result_items,
        added_symbols=added_symbols,
        removed_symbols=removed_symbols,
        generation=gen,
    )
