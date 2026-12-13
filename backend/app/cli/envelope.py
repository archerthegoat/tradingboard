"""Standard output envelope shared by every `tb` command (docs/modules/cli.md)."""

import json
from datetime import UTC, date, datetime
from typing import Any

from app.cli.contracts import ENVELOPE_VERSION, enrich_payload, get_contract

# Calendar days a reading may trail the snapshot's as_of before it is called stale.
# shortcut: calendar days, not sessions; switch to a trading calendar once one exists.
STALE_DAYS = {"daily": 4, "weekly": 14}


def envelope(
    command: str,
    as_of: str | None,
    data: dict[str, Any],
    warnings: list[str],
    now: datetime,
    *,
    ok: bool = True,
    dry_run: bool = False,
    idempotent_replay: bool = False,
    db_generation: int | None = None,
    actor: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    contract = get_contract(command)
    enriched = enrich_payload(command, data)
    body: dict[str, Any] = {
        "schema_version": contract.schema_version,
        "envelope_version": contract.envelope_version,
        "stability": contract.stability,
        "command": command,
        "as_of": as_of,
        "generated_at": now.astimezone(UTC).isoformat(timespec="seconds"),
        "data": enriched,
        "warnings": warnings,
    }
    if contract.envelope_version != ENVELOPE_VERSION:
        body["ok"] = ok
        body["dry_run"] = dry_run
        body["idempotent_replay"] = idempotent_replay
        body["db_generation"] = db_generation
        body["actor"] = actor if actor is not None else {"type": "agent", "id": None}
    else:
        pass
    return body


def to_json(payload: dict[str, Any], *, compact: bool = False) -> str:
    if compact:
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    else:
        return json.dumps(payload, ensure_ascii=False, indent=2)


def lag_days(day: str, as_of: str) -> int:
    return (date.fromisoformat(as_of) - date.fromisoformat(day)).days


def is_stale(day: str | None, as_of: str | None, cadence: str = "daily") -> bool:
    """True when a dated value trails as_of by more than its cadence allows. Undated is not."""
    if day is None or as_of is None:
        return False
    else:
        return lag_days(day, as_of) > STALE_DAYS[cadence]


def joined(prefix: str, names: list[str]) -> list[str]:
    """One warning line listing every name, or nothing when the list is empty."""
    return [f"{prefix}：{'、'.join(names)}"] if names else []


def num(value: float | None, digits: int = 2, suffix: str = "") -> str:
    return "—" if value is None else f"{value:.{digits}f}{suffix}"


def text(value: object) -> str:
    return "—" if value is None or value == "" else str(value)


def table(headers: list[str], rows: list[list[str]]) -> list[str]:
    lines = [f"| {' | '.join(headers)} |", f"|{'---|' * len(headers)}"]
    return lines + [f"| {' | '.join(row)} |" for row in rows]


def markdown_header(title: str, payload: dict[str, Any]) -> list[str]:
    return [
        f"# {title} · {payload['as_of'] or '无数据'}",
        "",
        f"- 数据截止：{payload['as_of'] or '—'}（最新完整交易日）",
        f"- 生成时间：{payload['generated_at']}",
    ]


def markdown_warnings(warnings: list[str]) -> list[str]:
    return ["", "## 告警", "", *([f"- {w}" for w in warnings] or ["无"])]
