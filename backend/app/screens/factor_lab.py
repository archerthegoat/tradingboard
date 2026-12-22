"""Read-only Stage-0 Factor Lab registry summary API (`oos_accessed=false`).

Reads `<state-root>/factor_registry.json` (`tb.loop_b.factor_registry/1`) strictly read-only,
blocks symlink escapes (including parent-sibling lookups when `base_dir.name == "inbox"`),
strips `mimic_returns`, sanitizes numeric fields, and links compiled strategies read-only
against SQLite `strategies` rows.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.deps import ReadConn
from app.domain import verify_core

router = APIRouter()

FACTOR_REGISTRY_ENV = "TB_FACTOR_REGISTRY_DIR"
RESEARCH_INBOX_ENV = "TB_RESEARCH_INBOX_DIR"
FACTOR_REGISTRY_FILENAME = "factor_registry.json"
DEFAULT_MAX_DAILY_CANDIDATES = 64
_MAX_REGISTRY_BYTES = 16 * 1024 * 1024

FactorFamily = Literal["trend", "vol_regime", "cross_sectional"]
FactorStatus = Literal["passed", "rejected"]
FACTOR_FAMILIES: tuple[FactorFamily, ...] = ("trend", "vol_regime", "cross_sectional")
_VALID_FAMILY_SET: frozenset[str] = frozenset(FACTOR_FAMILIES)
_COMPILED_DESC_PREFIX = "Compiled Stage-0"
_MAPPING_SPEC_HASH_KEYS: tuple[str, ...] = (
    "spec_hash",
    "strategy_spec_hash",
    "compiled_spec_hash",
)
_MAPPING_KEY_KEYS: tuple[str, ...] = (
    "strategy_key",
    "key",
    "compiled_strategy_key",
)
_MAPPING_ID_KEYS: tuple[str, ...] = (
    "strategy_id",
    "compiled_strategy_id",
)
_MAPPING_EXPR_HASH_KEYS: tuple[str, ...] = (
    "expression_hash",
    "expr_hash",
)


class FactorLabMetricsModel(BaseModel):
    rank_ic_mean: float | None = None
    rank_ic_ir: float | None = None
    ts_ic_mean: float | None = None
    lag1_autocorr: float | None = None
    max_corr_registry: float | None = None
    hac_alpha_t_stat: float | None = None
    failed_reasons: list[str] = Field(default_factory=list)


class FactorLabItemModel(BaseModel):
    expr_hash: str
    expression: str
    name: str
    family: FactorFamily
    economic_hypothesis: str
    status: FactorStatus
    screened_date: str | None = None
    metrics: FactorLabMetricsModel
    compiled_strategy_key: str | None = None
    compiled_strategy_id: int | None = None


class FactorLabFamilyCountModel(BaseModel):
    family: FactorFamily
    total: int
    passed: int
    rejected: int


class FactorLabResponse(BaseModel):
    configured: bool
    oos_accessed: Literal[False] = False
    dev_cutoff: str
    utc_date: str | None = None
    max_daily_candidates: int = DEFAULT_MAX_DAILY_CANDIDATES
    daily_screened_count: int = 0
    total_factors: int = 0
    passed_count: int = 0
    rejected_count: int = 0
    compiled_strategy_count: int = 0
    by_family: list[FactorLabFamilyCountModel]
    factors: list[FactorLabItemModel]


class _StrategyRef:
    __slots__ = ("id", "key", "spec_hash", "description", "def_text", "compiled_terms")

    def __init__(
        self,
        *,
        strategy_id: int,
        key: str,
        spec_hash: str,
        description: str,
        def_text: str,
        compiled_terms: frozenset[str],
    ) -> None:
        self.id = strategy_id
        self.key = key
        self.spec_hash = spec_hash
        self.description = description
        self.def_text = def_text
        self.compiled_terms = compiled_terms


def _zero_family_counts() -> list[FactorLabFamilyCountModel]:
    return [
        FactorLabFamilyCountModel(family=fam, total=0, passed=0, rejected=0)
        for fam in FACTOR_FAMILIES
    ]


def _empty_response(*, configured: bool) -> FactorLabResponse:
    return FactorLabResponse(
        configured=configured,
        oos_accessed=False,
        dev_cutoff=verify_core.FINAL_OOS_START,
        by_family=_zero_family_counts(),
        factors=[],
    )


def _finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    else:
        pass
    try:
        fval = float(val)
    except (TypeError, ValueError):
        return None
    return fval if math.isfinite(fval) else None


def _safe_int(val: Any, *, default: int, minimum: int) -> int:
    if val is None or isinstance(val, bool):
        return default
    else:
        pass
    if isinstance(val, int):
        return max(minimum, val)
    elif isinstance(val, float):
        if math.isfinite(val):
            return max(minimum, int(val))
        else:
            return default
    elif isinstance(val, str):
        try:
            return max(minimum, int(val.strip()))
        except ValueError:
            return default
    else:
        return default


def _normalize_family(raw: Any) -> FactorFamily:
    if isinstance(raw, str):
        cleaned = raw.strip().lower()
        if cleaned in _VALID_FAMILY_SET:
            return cleaned  # type: ignore[return-value]
        else:
            return "trend"
    else:
        return "trend"


def _normalize_expression_text(raw: Any) -> str:
    if isinstance(raw, str):
        return " ".join(raw.strip().split())
    else:
        return ""


def _resolve_registry_file(base_dir: Path) -> Path | None:
    """Resolve `factor_registry.json` safely with strict symlink-escape rejection."""
    if not base_dir.is_dir():
        return None
    else:
        pass

    candidate = base_dir / FACTOR_REGISTRY_FILENAME
    if candidate.is_symlink():
        return None
    else:
        pass

    try:
        resolved_base = base_dir.resolve()
        resolved_cand = candidate.resolve()
    except OSError:
        return None

    if resolved_cand.is_relative_to(resolved_base) and resolved_cand.is_file():
        return resolved_cand
    else:
        pass

    if candidate.exists():
        return None
    else:
        pass

    if base_dir.name == "inbox" and not base_dir.is_symlink():
        sibling = base_dir.parent / FACTOR_REGISTRY_FILENAME
        if sibling.is_symlink():
            return None
        else:
            pass
        try:
            resolved_parent = base_dir.parent.resolve()
            resolved_sib = sibling.resolve()
        except OSError:
            return None
        if resolved_sib.is_relative_to(resolved_parent) and resolved_sib.is_file():
            return resolved_sib
        else:
            return None
    else:
        return None


def _read_json_nofollow(path: Path) -> dict[str, Any] | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_REGISTRY_BYTES:
            return None
        else:
            pass
        with os.fdopen(fd, "rb", closefd=False) as fh:
            raw_bytes = fh.read(_MAX_REGISTRY_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)

    if len(raw_bytes) > _MAX_REGISTRY_BYTES:
        return None
    else:
        pass
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if isinstance(parsed, dict):
        return parsed
    else:
        return None


def _extract_compiled_terms(description: str) -> frozenset[str]:
    """Extract normalized factor terms from `Compiled Stage-0 ... (<fam>:<expr> + ...);`."""
    if _COMPILED_DESC_PREFIX not in description:
        return frozenset()
    else:
        pass
    start = description.find("(")
    if start < 0:
        return frozenset()
    else:
        pass
    semi = description.find(";", start + 1)
    clause_region = description[start + 1 : semi] if semi > start else description[start + 1 :]
    end = clause_region.rfind(")")
    inner = clause_region[:end] if end >= 0 else clause_region
    terms: set[str] = set()
    for part in inner.split(" + "):
        norm_part = _normalize_expression_text(part)
        if not norm_part:
            continue
        else:
            pass
        terms.add(norm_part)
        if ":" in norm_part:
            fam_prefix, expr_part = norm_part.split(":", 1)
            if fam_prefix.strip().lower() in _VALID_FAMILY_SET:
                norm_expr = _normalize_expression_text(expr_part)
                if norm_expr:
                    terms.add(norm_expr)
                else:
                    pass
            else:
                pass
        else:
            pass
    return frozenset(terms)


def _load_strategy_index(
    conn: sqlite3.Connection | None,
) -> tuple[
    dict[int, _StrategyRef],
    dict[str, _StrategyRef],
    dict[str, _StrategyRef],
    list[_StrategyRef],
]:
    if conn is None:
        return {}, {}, {}, []
    else:
        pass
    try:
        table_row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'strategies'"
        ).fetchone()
    except sqlite3.Error:
        return {}, {}, {}, []
    if table_row is None:
        return {}, {}, {}, []
    else:
        pass

    try:
        rows = list(
            conn.execute(
                "SELECT id, key, spec_hash, definition_json FROM strategies ORDER BY id DESC"
            )
        )
    except sqlite3.Error:
        return {}, {}, {}, []

    by_id: dict[int, _StrategyRef] = {}
    by_key: dict[str, _StrategyRef] = {}
    by_spec_hash: dict[str, _StrategyRef] = {}
    all_refs: list[_StrategyRef] = []

    for row in rows:
        sid = int(row[0])
        skey = str(row[1])
        shash = str(row[2])
        def_text = str(row[3]) if row[3] is not None else ""
        description = ""
        if def_text:
            try:
                def_obj = json.loads(def_text)
            except ValueError:
                def_obj = None
            if isinstance(def_obj, dict) and isinstance(def_obj.get("description"), str):
                description = def_obj["description"]
            else:
                pass
        else:
            pass
        ref = _StrategyRef(
            strategy_id=sid,
            key=skey,
            spec_hash=shash,
            description=description,
            def_text=def_text,
            compiled_terms=_extract_compiled_terms(description),
        )
        all_refs.append(ref)
        by_id[sid] = ref
        if skey not in by_key:
            by_key[skey] = ref
        else:
            pass
        if shash not in by_spec_hash:
            by_spec_hash[shash] = ref
        else:
            pass
    return by_id, by_key, by_spec_hash, all_refs


def _match_compiled_strategy(
    *,
    mapping: Mapping[str, Any],
    expr_hash: str,
    expression: str,
    family: FactorFamily,
    status: FactorStatus,
    compiled_hash_set: frozenset[str],
    by_id: dict[int, _StrategyRef],
    by_key: dict[str, _StrategyRef],
    by_spec_hash: dict[str, _StrategyRef],
    all_refs: list[_StrategyRef],
) -> _StrategyRef | None:
    for hk in _MAPPING_SPEC_HASH_KEYS:
        raw_h = mapping.get(hk)
        if isinstance(raw_h, str):
            ref = by_spec_hash.get(raw_h.strip())
            if ref is not None:
                return ref
            else:
                pass
        else:
            pass

    for kk in _MAPPING_KEY_KEYS:
        raw_k = mapping.get(kk)
        if isinstance(raw_k, str):
            ref = by_key.get(raw_k.strip())
            if ref is not None:
                return ref
            else:
                pass
        else:
            pass

    for ik in _MAPPING_ID_KEYS:
        raw_id = mapping.get(ik)
        if isinstance(raw_id, int) and not isinstance(raw_id, bool):
            ref = by_id.get(raw_id)
            if ref is not None:
                return ref
            else:
                pass
        else:
            pass

    hash_candidates: list[str] = []
    for ehk in _MAPPING_EXPR_HASH_KEYS:
        raw_eh = mapping.get(ehk)
        if isinstance(raw_eh, str) and len(raw_eh.strip()) >= 8:
            hash_candidates.append(raw_eh.strip())
        else:
            pass
    if status == "passed" and len(expr_hash) >= 8 and expr_hash not in hash_candidates:
        hash_candidates.append(expr_hash)
    else:
        pass

    prioritized_refs = [r for r in all_refs if r.spec_hash in compiled_hash_set]
    secondary_refs = [
        r
        for r in all_refs
        if r.spec_hash not in compiled_hash_set and _COMPILED_DESC_PREFIX in r.description
    ]
    search_groups = (
        (prioritized_refs, secondary_refs, all_refs)
        if any(hk in mapping for hk in _MAPPING_EXPR_HASH_KEYS)
        else (prioritized_refs, secondary_refs)
    )

    if hash_candidates:
        for group in search_groups:
            for ref in group:
                if ref.def_text and any(hc in ref.def_text for hc in hash_candidates):
                    return ref
                else:
                    pass
    else:
        pass

    if status == "passed" and expression:
        qualified_term = f"{family}:{expression}"
        for group in (prioritized_refs, secondary_refs):
            for ref in group:
                if qualified_term in ref.compiled_terms or expression in ref.compiled_terms:
                    return ref
                else:
                    pass
    else:
        pass
    return None


def _resolve_state_base_dir(state_root: Path | None) -> Path | None:
    if state_root is not None:
        return state_root
    else:
        pass
    raw_reg = str(os.environ.get(FACTOR_REGISTRY_ENV) or "").strip()
    if raw_reg:
        return Path(raw_reg)
    else:
        pass
    raw_inbox = str(os.environ.get(RESEARCH_INBOX_ENV) or "").strip()
    if raw_inbox:
        return Path(raw_inbox)
    else:
        return None


def read_factor_lab(
    conn: sqlite3.Connection | None,
    *,
    state_root: Path | None = None,
) -> FactorLabResponse:
    """Safely read `factor_registry.json` (`oos_accessed=false`, zero `mimic_returns`).

    `compiled_strategy_count` is `max(len(compiled_hashes), len(matched_ids))`, where
    `compiled_hashes` are distinct non-empty hashes in the registry's
    `compiled_strategy_hashes` list and `matched_ids` are distinct SQLite `strategies.id`
    values linked from registry entries.
    """
    base_dir = _resolve_state_base_dir(state_root)
    if base_dir is None:
        return _empty_response(configured=False)
    else:
        pass

    reg_path = _resolve_registry_file(base_dir)
    if reg_path is None:
        return _empty_response(configured=True)
    else:
        pass

    raw = _read_json_nofollow(reg_path)
    if raw is None:
        return _empty_response(configured=True)
    else:
        pass

    raw_utc = raw.get("utc_date")
    utc_date = raw_utc.strip() if isinstance(raw_utc, str) and raw_utc.strip() else None
    max_daily = _safe_int(
        raw.get("max_daily_candidates"),
        default=DEFAULT_MAX_DAILY_CANDIDATES,
        minimum=1,
    )
    daily_screened = _safe_int(raw.get("daily_screened_count"), default=0, minimum=0)

    raw_compiled = raw.get("compiled_strategy_hashes")
    compiled_hashes: list[str] = []
    if isinstance(raw_compiled, list):
        seen_compiled: set[str] = set()
        for item in raw_compiled:
            if isinstance(item, str):
                cleaned_h = item.strip()
                if cleaned_h and cleaned_h not in seen_compiled:
                    seen_compiled.add(cleaned_h)
                    compiled_hashes.append(cleaned_h)
                else:
                    pass
            else:
                pass
    else:
        pass
    compiled_hash_set = frozenset(compiled_hashes)

    by_id, by_key, by_spec_hash, all_refs = _load_strategy_index(conn)

    raw_factors = raw.get("factors")
    factor_items: list[FactorLabItemModel] = []
    family_totals: dict[FactorFamily, dict[str, int]] = {
        fam: {"total": 0, "passed": 0, "rejected": 0} for fam in FACTOR_FAMILIES
    }
    matched_ids: set[int] = set()
    passed_count = 0
    rejected_count = 0

    if isinstance(raw_factors, list):
        for entry in raw_factors:
            if not isinstance(entry, Mapping):
                continue
            else:
                pass
            expression = _normalize_expression_text(entry.get("expression"))
            raw_eh = entry.get("expr_hash")
            if isinstance(raw_eh, str) and raw_eh.strip():
                expr_hash = raw_eh.strip()
            elif expression:
                expr_hash = hashlib.sha256(expression.encode("utf-8")).hexdigest()
            else:
                expr_hash = ""

            raw_name = entry.get("name")
            if isinstance(raw_name, str) and raw_name.strip():
                name = raw_name.strip()
            elif expr_hash:
                name = f"factor_{expr_hash[:8]}"
            else:
                name = "factor"

            family = _normalize_family(entry.get("family"))
            raw_hyp = entry.get("economic_hypothesis")
            hypothesis = raw_hyp.strip() if isinstance(raw_hyp, str) else ""

            raw_status = entry.get("status")
            status: FactorStatus = (
                "passed"
                if isinstance(raw_status, str) and raw_status.strip().lower() == "passed"
                else "rejected"
            )
            raw_sd = entry.get("screened_date")
            screened_date = raw_sd.strip() if isinstance(raw_sd, str) and raw_sd.strip() else None

            raw_metrics = entry.get("metrics")
            metrics_map = raw_metrics if isinstance(raw_metrics, Mapping) else {}
            raw_failed = metrics_map.get("failed_reasons")
            failed_reasons = (
                [str(r).strip() for r in raw_failed if r is not None and str(r).strip()]
                if isinstance(raw_failed, list)
                else []
            )
            metrics = FactorLabMetricsModel(
                rank_ic_mean=_finite_float(metrics_map.get("rank_ic_mean")),
                rank_ic_ir=_finite_float(metrics_map.get("rank_ic_ir")),
                ts_ic_mean=_finite_float(metrics_map.get("ts_ic_mean")),
                lag1_autocorr=_finite_float(metrics_map.get("lag1_autocorr")),
                max_corr_registry=_finite_float(metrics_map.get("max_corr_registry")),
                hac_alpha_t_stat=_finite_float(metrics_map.get("hac_alpha_t_stat")),
                failed_reasons=failed_reasons,
            )

            raw_mapping = entry.get("strategy3_mapping")
            mapping = raw_mapping if isinstance(raw_mapping, Mapping) else {}
            matched_ref = _match_compiled_strategy(
                mapping=mapping,
                expr_hash=expr_hash,
                expression=expression,
                family=family,
                status=status,
                compiled_hash_set=compiled_hash_set,
                by_id=by_id,
                by_key=by_key,
                by_spec_hash=by_spec_hash,
                all_refs=all_refs,
            )
            compiled_key: str | None = None
            compiled_id: int | None = None
            if matched_ref is not None:
                compiled_key = matched_ref.key
                compiled_id = matched_ref.id
                matched_ids.add(matched_ref.id)
            else:
                pass

            family_totals[family]["total"] += 1
            if status == "passed":
                passed_count += 1
                family_totals[family]["passed"] += 1
            else:
                rejected_count += 1
                family_totals[family]["rejected"] += 1

            factor_items.append(
                FactorLabItemModel(
                    expr_hash=expr_hash,
                    expression=expression,
                    name=name,
                    family=family,
                    economic_hypothesis=hypothesis,
                    status=status,
                    screened_date=screened_date,
                    metrics=metrics,
                    compiled_strategy_key=compiled_key,
                    compiled_strategy_id=compiled_id,
                )
            )
    else:
        pass

    # Stable multi-key sort: passed first, |rank_ic_ir| desc, screened_date desc, name asc.
    factor_items.sort(key=lambda item: item.name)
    factor_items.sort(key=lambda item: item.screened_date or "", reverse=True)
    factor_items.sort(
        key=lambda item: (
            abs(item.metrics.rank_ic_ir) if item.metrics.rank_ic_ir is not None else 0.0
        ),
        reverse=True,
    )
    factor_items.sort(key=lambda item: 0 if item.status == "passed" else 1)

    by_family = [
        FactorLabFamilyCountModel(
            family=fam,
            total=family_totals[fam]["total"],
            passed=family_totals[fam]["passed"],
            rejected=family_totals[fam]["rejected"],
        )
        for fam in FACTOR_FAMILIES
    ]

    return FactorLabResponse(
        configured=True,
        oos_accessed=False,
        dev_cutoff=verify_core.FINAL_OOS_START,
        utc_date=utc_date,
        max_daily_candidates=max_daily,
        daily_screened_count=daily_screened,
        total_factors=len(factor_items),
        passed_count=passed_count,
        rejected_count=rejected_count,
        compiled_strategy_count=max(len(compiled_hashes), len(matched_ids)),
        by_family=by_family,
        factors=factor_items,
    )


@router.get(
    "/api/screens/factor-lab",
    operation_id="getFactorLab",
    response_model=FactorLabResponse,
)
def get_factor_lab(conn: ReadConn) -> FactorLabResponse:
    """Read-only Stage-0 Factor Lab registry summary (`oos_accessed=false`)."""
    return read_factor_lab(conn)
