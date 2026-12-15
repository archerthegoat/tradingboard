#!/usr/bin/env python3
"""Read-only `tier-map.yaml` parser and classifier for TradingBoard CI (`bot-path-guard`)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

TIER_RANK = {"T3": 1, "T2": 2, "T1": 3}
TEST_FILE_PATTERNS = ("backend/tests/**", "frontend/src/**/*.test.*", "frontend/src/**/*.spec.*")
VERIFY_SCENARIO_PATTERNS = (".agents/skills/verify-*/**", "scripts/verify-smoke.sh")
ASSERT_LINE_RE = re.compile(r"^\s*assert\b|\bexpect\s*\(")
_GLOB_RE = re.compile(r"\*\*/|/\*\*|\*\*|\*|\?")
_GLOB_MAP = {"**/": "(?:.*/)?", "/**": "(?:/.*)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}


class GateError(RuntimeError):
    """Raised when `tier-map.yaml` parsing or path classification fails."""


@dataclass(frozen=True)
class TierMap:
    default_tier: str
    gate_infra: tuple[str, ...]
    tiers: dict[str, tuple[str, ...]]
    max_auto_lands_per_day: int = 5
    max_auto_lands_per_stage: int = 10
    freeze_lock: str = ".git/land-freeze.lock"
    ledger: str = ".git/land-ledger.jsonl"


def matches_any(path: str, patterns: tuple[str, ...] | list[str]) -> bool:
    norm = path
    while norm.startswith("./"):
        norm = norm[2:]
    for pat in patterns:
        parts = _GLOB_RE.split(pat)
        tokens = _GLOB_RE.findall(pat)
        rx = "".join(re.escape(parts[i]) + _GLOB_MAP[t] for i, t in enumerate(tokens))
        if re.fullmatch(rx + re.escape(parts[-1]), norm) is not None:
            return True
    return False


def _unquote(raw: str, lineno: int, source: str) -> str:
    val = raw.strip()
    if not val:
        raise GateError(f"empty value in {source} at line {lineno}")
    if val[0] in {"'", '"'}:
        if len(val) < 2 or not val.endswith(val[0]) or not val[1:-1].strip():
            raise GateError(f"invalid quoted value in {source} at line {lineno}: {raw!r}")
        return val[1:-1].strip()
    if val[-1] in {"'", '"'}:
        raise GateError(f"unmatched trailing quote in {source} at line {lineno}: {raw!r}")
    return val


def parse_tier_map_text(text: str, source: str = "tier-map.yaml") -> TierMap:
    """Parse `tier-map.yaml` (strict YAML subset, fail-closed) using stdlib only."""
    default_tier, limits, gate_infra = "T2", {}, []
    tiers: dict[str, list[str]] = {"T1": [], "T2": [], "T3": []}
    section: str | None = None
    sub_tier: str | None = None
    for lineno, raw in enumerate(text.splitlines(), start=1):
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent == 0 and ":" in s:
            sub_tier = None
            k, v = (p.strip() for p in s.split(":", 1))
            if k == "default_tier":
                default_tier, section = _unquote(v, lineno, source), None
            elif k in {"limits", "gate_infra", "tiers"}:
                section = k
            else:
                raise GateError(f"unknown key in {source} line {lineno}: {k}")
        elif section == "limits" and indent == 2 and ":" in s:
            k, v = (p.strip() for p in s.split(":", 1))
            limits[k] = _unquote(v, lineno, source)
        elif section == "gate_infra" and indent == 2 and s.startswith("- "):
            gate_infra.append(_unquote(s[2:], lineno, source))
        elif section == "tiers" and indent == 2 and s.endswith(":"):
            sub_tier = _unquote(s[:-1], lineno, source)
            if sub_tier not in tiers:
                raise GateError(f"unknown tier in {source} line {lineno}: {sub_tier}")
        elif section == "tiers" and sub_tier and indent == 4 and s.startswith("- "):
            tiers[sub_tier].append(_unquote(s[2:], lineno, source))
        else:
            raise GateError(f"unexpected {source} entry at line {lineno}: {raw!r}")
    if default_tier not in TIER_RANK or not gate_infra:
        raise GateError(f"invalid default_tier or empty gate_infra in {source}")
    try:
        max_day = int(limits.get("max_auto_lands_per_day", "5"))
        max_stage = int(limits.get("max_auto_lands_per_stage", "10"))
    except ValueError as exc:
        raise GateError(f"invalid integer in {source} limits: {exc}") from exc
    if max_day <= 0 or max_stage <= 0:
        raise GateError(f"limits in {source} must be positive integers")
    return TierMap(
        default_tier=default_tier,
        gate_infra=tuple(gate_infra),
        tiers={k: tuple(v) for k, v in tiers.items()},
        max_auto_lands_per_day=max_day,
        max_auto_lands_per_stage=max_stage,
        freeze_lock=limits.get("freeze_lock", ".git/land-freeze.lock"),
        ledger=limits.get("ledger", ".git/land-ledger.jsonl"),
    )


def parse_tier_map(path: Path) -> TierMap:
    if not path.is_file():
        raise GateError(f"tier-map not found: {path}")
    try:
        return parse_tier_map_text(path.read_text(encoding="utf-8"), source=str(path))
    except (OSError, UnicodeDecodeError) as exc:
        raise GateError(f"unable to read tier-map {path}: {exc}") from exc


def classify_paths(paths: list[str], tmap: TierMap) -> tuple[str, bool]:
    """Return `(path_tier, touches_gate_infra)` for a non-empty changed-file list."""
    if not paths:
        raise GateError("no changed files to classify")
    if any(matches_any(p, tmap.gate_infra) for p in paths):
        return "T1", True
    highest = "T3"
    for p in paths:
        tier = next((t for t in ("T1", "T2", "T3") if matches_any(p, tmap.tiers[t])), None)
        tier = tier or tmap.default_tier
        if TIER_RANK[tier] > TIER_RANK[highest]:
            highest = tier
    if highest == "T1" and all(matches_any(p, TEST_FILE_PATTERNS) for p in paths):
        highest = "T2"
    return highest, False
