"""TradingBoard v8.0 strategy helpers: Event lineage, pinned presets, and agent auth."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import Request

from app.deps import (
    _configured_tokens,
    _request_presents_agent_token,
)
from app.domain import portfolio_combiner as pc
from app.screens._strategies_models import (
    PinnedCombinerPresetModel,
    StrategyLineageEventRefModel,
    StrategyRecordModel,
)

_PRESET_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_MAX_PINNED_STRATEGY_IDS = 10


def _parse_event_version_int(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    elif isinstance(raw, int):
        return raw if raw > 0 else None
    elif isinstance(raw, str):
        cleaned = raw.strip().lower()
        if cleaned.startswith("v"):
            cleaned = cleaned[1:]
        else:
            pass
        if cleaned.isdigit():
            val = int(cleaned)
            return val if val > 0 else None
        else:
            return None
    else:
        return None


def _extract_event_refs_from_strategy_def(raw_def: Any) -> list[tuple[str, int | None]]:
    """Recursively extract `(event_key_lower, event_version_int)` from a strategy definition."""
    out: list[tuple[str, int | None]] = []
    seen: set[tuple[str, int | None]] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, Mapping):
            if node.get("kind") == "event_ref":
                ek_raw = node.get("event_key")
                if isinstance(ek_raw, str) and ek_raw.strip():
                    pair = (
                        ek_raw.strip().lower(),
                        _parse_event_version_int(node.get("event_version")),
                    )
                    if pair not in seen:
                        seen.add(pair)
                        out.append(pair)
                    else:
                        pass
                else:
                    pass
                exit_ref = node.get("exit_event_ref")
                if isinstance(exit_ref, Mapping):
                    ex_ek = exit_ref.get("event_key")
                    if isinstance(ex_ek, str) and ex_ek.strip():
                        ex_pair = (
                            ex_ek.strip().lower(),
                            _parse_event_version_int(exit_ref.get("event_version")),
                        )
                        if ex_pair not in seen:
                            seen.add(ex_pair)
                            out.append(ex_pair)
                        else:
                            pass
                    else:
                        pass
                else:
                    pass
            else:
                pass
            for val in node.values():
                if isinstance(val, (Mapping, list)):
                    _walk(val)
                else:
                    pass
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, (Mapping, list)):
                    _walk(item)
                else:
                    pass
        else:
            pass

    _walk(raw_def)
    return out


def _events_lineage_watermark(conn: sqlite3.Connection) -> tuple[int, str]:
    try:
        row = conn.execute("SELECT COUNT(*), COALESCE(MAX(updated_at), '') FROM events").fetchone()
    except sqlite3.OperationalError:
        return (0, "")
    if row is None:
        return (0, "")
    else:
        return (int(row[0]), str(row[1]))


def _attach_referenced_events(
    conn: sqlite3.Connection,
    records: Sequence[StrategyRecordModel],
) -> None:
    """Hydrate `referenced_events` in-place for strategy records (strictly additive)."""
    if not records:
        return
    else:
        pass
    try:
        ev_rows = conn.execute(
            "SELECT id, key, version, status, definition FROM events "
            "WHERE status != 'archived' "
            "ORDER BY key ASC, CASE status WHEN 'published' THEN 0 ELSE 1 END ASC, version DESC"
        ).fetchall()
    except sqlite3.OperationalError:
        ev_rows = []
    by_kv: dict[tuple[str, int], StrategyLineageEventRefModel] = {}
    by_key_preferred: dict[str, StrategyLineageEventRefModel] = {}
    for er in ev_rows:
        ek_raw = str(er["key"])
        ek_low = ek_raw.strip().lower()
        ev_ver = int(er["version"])
        ev_name = ek_raw
        try:
            ev_def = json.loads(str(er["definition"]))
            if isinstance(ev_def, Mapping):
                raw_nm = ev_def.get("name")
                if isinstance(raw_nm, str) and raw_nm.strip():
                    ev_name = raw_nm.strip()
                else:
                    pass
            else:
                pass
        except (ValueError, TypeError):
            pass
        ref = StrategyLineageEventRefModel(
            id=int(er["id"]),
            key=ek_raw,
            name=ev_name,
            status=str(er["status"]),
        )
        if (ek_low, ev_ver) not in by_kv:
            by_kv[(ek_low, ev_ver)] = ref
        else:
            pass
        if ek_low not in by_key_preferred:
            by_key_preferred[ek_low] = ref
        else:
            pass

    for rec in records:
        pairs = _extract_event_refs_from_strategy_def(rec.definition)
        refs: list[StrategyLineageEventRefModel] = []
        seen_ids: set[int] = set()
        for ek_low, ev_ver in pairs:
            matched: StrategyLineageEventRefModel | None = None
            if ev_ver is not None and (ek_low, ev_ver) in by_kv:
                matched = by_kv[(ek_low, ev_ver)]
            elif ek_low in by_key_preferred:
                matched = by_key_preferred[ek_low]
            else:
                matched = None
            if matched is not None and matched.id not in seen_ids:
                seen_ids.add(matched.id)
                refs.append(matched)
            else:
                pass
        refs.sort(key=lambda r: (r.key, r.id))
        rec.referenced_events = refs


def _validate_preset_key(raw: str) -> str:
    cleaned = raw.strip().lower()
    if not cleaned or _PRESET_KEY_RE.fullmatch(cleaned) is None:
        raise ValueError(
            f"preset_key 非法：{raw!r}（仅允许小写字母/数字开头，含 a-z0-9_.-，长度 1..64）"
        )
    else:
        return cleaned


def _pinned_preset_row_to_model(row: sqlite3.Row) -> PinnedCombinerPresetModel:
    try:
        raw_ids = json.loads(str(row["strategy_ids_json"]))
    except (ValueError, TypeError):
        raw_ids = []
    parsed_ids: list[int] = []
    if isinstance(raw_ids, list):
        for item in raw_ids:
            if isinstance(item, int) and not isinstance(item, bool) and item > 0:
                if item not in parsed_ids:
                    parsed_ids.append(item)
                else:
                    pass
            else:
                pass
    else:
        pass
    raw_weighting = str(row["weighting"])
    weighting: pc.WeightingMethod = (
        raw_weighting  # type: ignore[assignment]
        if raw_weighting in pc.VALID_WEIGHTING_METHODS
        else "equal_weight"
    )
    raw_rebalance = str(row["rebalance"])
    rebalance: pc.RebalanceFreq = (
        raw_rebalance  # type: ignore[assignment]
        if raw_rebalance in pc.VALID_REBALANCE_FREQS
        else "monthly"
    )
    raw_cw = int(row["cov_window"])
    eff_cw = max(60, min(504, raw_cw))
    return PinnedCombinerPresetModel(
        preset_key=str(row["preset_key"]),
        strategy_ids=parsed_ids,
        weighting=weighting,
        rebalance=rebalance,
        cov_window=eff_cw,
        actor=str(row["actor"]),
        updated_at=str(row["updated_at"]),
    )


def _request_is_agent_caller(request: Request | None) -> bool:
    if request is None:
        return False
    else:
        pass
    agent_tok, _, _ = _configured_tokens()
    if _request_presents_agent_token(request, agent_tok):
        return True
    else:
        pass
    if (request.headers.get("X-TB-Agent-Token") or "").strip():
        return True
    else:
        pass
    actor_hdr = (request.headers.get("X-TB-Actor") or "").strip().lower()
    return actor_hdr == "agent"
