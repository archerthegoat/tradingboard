"""Public ETF constituent holdings read-only snapshot screen (zero personal weights)."""

from __future__ import annotations

import sqlite3
from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.data import store
from app.deps import ReadConn
from app.universe import BASKET_MEMBERS, RETIRED_HOLDINGS_ETFS

router = APIRouter()


class HoldingsNotFoundError(LookupError):
    """Raised when one or more requested public ETF holdings snapshots are absent."""

    def __init__(self, message: str, *, missing: list[str], available: list[str]) -> None:
        super().__init__(message)
        self.message = message
        self.missing = list(missing)
        self.available = list(available)


class HoldingConstituentModel(BaseModel):
    asset: str
    name: str | None
    weight: float


class EtfHoldingsSnapshotModel(BaseModel):
    etf: str
    as_of: str | None
    fetched_at: str | None
    constituent_count: int
    weight_sum_pct: float
    is_top_holdings_snapshot: bool
    coverage_note: str
    holdings: list[HoldingConstituentModel]


class HoldingsScreen(BaseModel):
    as_of: str | None
    contains_personal_weights: bool = False
    etf_count: int
    etfs: list[EtfHoldingsSnapshotModel]
    warnings: list[str]


def _lag_days(day: str, as_of: str) -> int:
    return (date.fromisoformat(as_of) - date.fromisoformat(day)).days


def read_holdings_screen(
    conn: sqlite3.Connection,
    *,
    etf_filter: str | None = None,
) -> HoldingsScreen:
    """Read stored public ETF holdings snapshots on a read-only connection (no baskets/retired)."""
    excluded = frozenset(BASKET_MEMBERS) | frozenset(RETIRED_HOLDINGS_ETFS)
    stored = store.list_holding_etfs(conn)
    available = {
        etf: (cnt, as_of, fetched_at)
        for etf, cnt, as_of, fetched_at in stored
        if etf not in excluded
    }
    if etf_filter is not None and etf_filter.strip():
        requested = list(
            dict.fromkeys(part.strip().upper() for part in etf_filter.split(",") if part.strip())
        )
        missing = [sym for sym in requested if sym not in available]
        if missing:
            known = "、".join(sorted(available)) or "无"
            raise HoldingsNotFoundError(
                f"未找到公开 ETF 成分快照：{'、'.join(missing)}（已存公开 ETF：{known}）",
                missing=missing,
                available=sorted(available),
            )
        else:
            pass
        selected = requested
    elif etf_filter is not None:
        raise ValueError("--etf 参数不能为空")
    else:
        selected = sorted(available)

    items: list[EtfHoldingsSnapshotModel] = []
    for etf in selected:
        rows = store.get_holdings(conn, etf)
        _, snap_as_of, fetched_at = available[etf]
        weight_sum = round(sum(float(r["weight"]) for r in rows), 2)
        is_partial = weight_sum < 95.0
        note = (
            "仅含公开披露的前 N 大成分权重快照（非 100% 全量权重）"
            if is_partial
            else "公开成分权重汇总达到 95% 以上"
        )
        items.append(
            EtfHoldingsSnapshotModel(
                etf=etf,
                as_of=snap_as_of,
                fetched_at=fetched_at,
                constituent_count=len(rows),
                weight_sum_pct=weight_sum,
                is_top_holdings_snapshot=is_partial,
                coverage_note=note,
                holdings=[
                    HoldingConstituentModel(
                        asset=str(r["asset"]),
                        name=r["name"],
                        weight=round(float(r["weight"]), 4),
                    )
                    for r in rows
                ],
            )
        )

    dated = [item.as_of for item in items if item.as_of is not None]
    latest_as_of = max(dated) if dated else None
    warnings: list[str] = []
    if not items:
        warnings.append(
            "数据库暂无公开 ETF 成分快照"
            "（可用 `python -m scripts.refresh --weekly` 拉取免费发行商持仓）"
        )
    else:
        partial_etfs = [item.etf for item in items if item.is_top_holdings_snapshot]
        if partial_etfs:
            warnings.append(f"仅含公开前 N 大成分权重（非全量 100%）：{'、'.join(partial_etfs)}")
        else:
            pass
        if latest_as_of is not None:
            stale_etfs = [
                f"{item.etf}（截至 {item.as_of}）"
                for item in items
                if item.as_of is not None and _lag_days(item.as_of, latest_as_of) > 14
            ]
            if stale_etfs:
                warnings.append(
                    f"公开 ETF 成分快照相对最新快照滞后超过 14 天：{'、'.join(stale_etfs)}"
                )
            else:
                pass
        else:
            pass

    return HoldingsScreen(
        as_of=latest_as_of,
        contains_personal_weights=False,
        etf_count=len(items),
        etfs=items,
        warnings=warnings,
    )


@router.get(
    "/api/screens/holdings",
    operation_id="getHoldingsScreen",
    response_model=HoldingsScreen,
)
def get_holdings_screen(conn: ReadConn, etf: str | None = None) -> HoldingsScreen:
    try:
        return read_holdings_screen(conn, etf_filter=etf)
    except HoldingsNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "etf_holdings_not_found",
                "message": exc.message,
                "missing_etfs": exc.missing,
                "available_etfs": exc.available,
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
