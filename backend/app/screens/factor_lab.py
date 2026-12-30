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
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

import numpy as np
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.data import store
from app.deps import ReadConn
from app.domain import cs_factors as csf
from app.domain import verify_core
from app.universe import LEGACY_THEME_BASKETS, THEME_BASKET_SPECS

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


# ---------------------------------------------------------------------------
# v23 Cross-Sectional Factor Engine: DB Loaders, Compute, Forward Ledger & APIs
# ---------------------------------------------------------------------------

_SPX_SECTORS_PATH = Path(__file__).resolve().parents[1] / "data" / "spx_sectors.json"
_CS_LEDGER_TRIGGERS: tuple[str, ...] = (
    "trg_cs_forward_ledger_no_update",
    "trg_cs_forward_ledger_no_delete",
    "trg_cs_forward_ledger_append_only_insert",
)


class CsRankRowModel(BaseModel):
    symbol: str
    asset_class: Literal["etf", "stock", "basket"]
    sector: str
    raw: float | None = None
    z_sector_neutral: float | None = None
    rank_pct: float | None = None
    decile: int | None = None


class CsCrossSectionResponse(BaseModel):
    schema_version: Literal["tb.cs_ranks/1"] = "tb.cs_ranks/1"
    tier: csf.FactorTier
    factor: str
    as_of: str | None = None
    survivorship_status: str
    promotable: bool
    factors_included: list[str]
    count: int
    rows: list[CsRankRowModel]


class CsFactorEvalItemModel(BaseModel):
    factor_id: str
    family: str | None = None
    version: str | None = None
    sha256: str | None = None
    preregistered_at: str | None = None
    protocol: str
    split: str
    tier: csf.FactorTier
    survivorship_status: str
    promotable: bool
    n_dates: int
    median_n: float | None = None
    ic_mean: float | None = None
    ic_ir: float | None = None
    ic_hac_t: float | None = None
    mono_rho: float | None = None
    qspread_net_ann: float | None = None
    qspread_hac_t: float | None = None
    turnover: float | None = None
    decay63: float | None = None
    max_corr: float | None = None
    verdict: csf.FactorVerdict
    fail_reasons: list[str]
    data_sha: str
    denom_basis: str | None = None


class CsFactorEvalResponse(BaseModel):
    schema_version: Literal["tb.cs_factor_eval/1"] = "tb.cs_factor_eval/1"
    protocol: str = csf.FACTOR_PROTOCOL_V1
    oos_start: str = csf.DEV_OOS_START
    embargo_sessions: int = csf.EMBARGO_SESSIONS
    count: int
    items: list[CsFactorEvalItemModel]


def _load_spx_sectors() -> dict[str, str]:
    try:
        raw = json.loads(_SPX_SECTORS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(raw, dict):
        return {str(k).strip().upper(): str(v).strip().upper() for k, v in raw.items() if k and v}
    else:
        return {}


def _configured_basket_symbols(conn: sqlite3.Connection) -> tuple[str, ...]:
    baskets: list[str] = [spec.symbol for spec in THEME_BASKET_SPECS]
    for legacy_sym in LEGACY_THEME_BASKETS:
        if legacy_sym not in baskets:
            baskets.append(legacy_sym)
        else:
            pass
    try:
        rows = conn.execute(
            "SELECT symbol FROM theme_definitions WHERE asset_class = 'basket' ORDER BY symbol"
        ).fetchall()
        for r in rows:
            sym = str(r[0]).strip().upper()
            if sym and sym not in baskets:
                baskets.append(sym)
            else:
                pass
    except sqlite3.OperationalError:
        pass
    return tuple(baskets)


def _load_close_panel(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
    *,
    as_of: str | None = None,
) -> tuple[list[str], list[str], np.ndarray]:
    """Load close-only `(T, N)` matrix from `daily_bars` (ZERO `adjclose`, single query)."""
    ordered_syms = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
    if not ordered_syms:
        return [], [], np.empty((0, 0), dtype=np.float64)
    else:
        pass
    params: list[object] = [json.dumps(ordered_syms)]
    date_clause = ""
    if as_of is not None:
        date_clause = " AND date <= ?"
        params.append(as_of[:10])
    else:
        pass
    cur = conn.cursor()
    cur.row_factory = None
    rows = cur.execute(
        "SELECT symbol, date, close FROM daily_bars "
        "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?))"
        f"{date_clause} ORDER BY date ASC, symbol ASC",
        params,
    ).fetchall()
    if not rows:
        return [], [], np.empty((0, 0), dtype=np.float64)
    else:
        pass

    sym_set_present: set[str] = set()
    date_set: set[str] = set()
    for sym, dt, close in rows:
        if close is None or isinstance(close, bool):
            continue
        else:
            pass
        fv = float(close)
        if math.isfinite(fv) and fv > 0.0:
            sym_set_present.add(str(sym))
            date_set.add(str(dt)[:10])
        else:
            pass

    eff_syms = [s for s in ordered_syms if s in sym_set_present]
    eff_dates = sorted(date_set)
    if not eff_syms or not eff_dates:
        return [], [], np.empty((0, 0), dtype=np.float64)
    else:
        pass

    d_idx = {d: i for i, d in enumerate(eff_dates)}
    s_idx = {s: j for j, s in enumerate(eff_syms)}
    mat = np.full((len(eff_dates), len(eff_syms)), np.nan, dtype=np.float64)
    for sym, dt, close in rows:
        if close is None or isinstance(close, bool):
            continue
        else:
            pass
        fv = float(close)
        if math.isfinite(fv) and fv > 0.0:
            si = s_idx.get(str(sym))
            di = d_idx.get(str(dt)[:10])
            if si is not None and di is not None:
                mat[di, si] = fv
            else:
                pass
        else:
            pass
    return eff_dates, eff_syms, mat


def _upsert_cs_factor_defs(conn: sqlite3.Connection) -> None:
    conn.executemany(
        "INSERT INTO cs_factor_defs "
        "(id, family, spec_json, tier, version, sha256, preregistered_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET "
        "family = excluded.family, spec_json = excluded.spec_json, tier = excluded.tier, "
        "version = excluded.version, sha256 = excluded.sha256, "
        "preregistered_at = excluded.preregistered_at",
        [
            (d.id, d.family, d.spec_json, d.tier, d.version, d.sha256, d.preregistered_at)
            for d in csf.CANONICAL_FACTOR_DEFS
        ],
    )


def _persist_cs_eval(conn: sqlite3.Connection, ev: csf.CsFactorEvalResult) -> None:
    # Enforce hard invariant even before SQLite CHECK constraint.
    if ev.tier == "B" and ev.verdict == "promoted":
        raise ValueError("INVARIANT_VIOLATION: Tier B cannot be promoted")
    else:
        pass
    conn.execute(
        "INSERT INTO cs_factor_eval "
        "(factor_id, protocol, split, tier, n_dates, median_n, ic_mean, ic_ir, ic_hac_t, "
        "mono_rho, qspread_net_ann, qspread_hac_t, turnover, decay63, max_corr, verdict, "
        "fail_json, data_sha, denom_basis) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(factor_id, protocol, split, tier) DO UPDATE SET "
        "n_dates = excluded.n_dates, median_n = excluded.median_n, ic_mean = excluded.ic_mean, "
        "ic_ir = excluded.ic_ir, ic_hac_t = excluded.ic_hac_t, mono_rho = excluded.mono_rho, "
        "qspread_net_ann = excluded.qspread_net_ann, qspread_hac_t = excluded.qspread_hac_t, "
        "turnover = excluded.turnover, decay63 = excluded.decay63, max_corr = excluded.max_corr, "
        "verdict = excluded.verdict, fail_json = excluded.fail_json, "
        "data_sha = excluded.data_sha, denom_basis = excluded.denom_basis",
        (
            ev.factor_id,
            ev.protocol,
            ev.split,
            ev.tier,
            ev.n_dates,
            ev.median_n,
            ev.ic_mean,
            ev.ic_ir,
            ev.ic_hac_t,
            ev.mono_rho,
            ev.qspread_net_ann,
            ev.qspread_hac_t,
            ev.turnover,
            ev.decay63,
            ev.max_corr,
            ev.verdict,
            json.dumps(list(ev.fail_reasons), ensure_ascii=False),
            ev.data_sha,
            ev.denom_basis,
        ),
    )


def _persist_cs_scores(conn: sqlite3.Connection, rows: Sequence[csf.CsScoreRow]) -> None:
    if not rows:
        return
    else:
        pass
    conn.executemany(
        "INSERT INTO cs_scores "
        "(as_of, tier, symbol, factor_id, raw, z_sector_neutral, rank_pct, decile) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(as_of, tier, symbol, factor_id) DO UPDATE SET "
        "raw = excluded.raw, z_sector_neutral = excluded.z_sector_neutral, "
        "rank_pct = excluded.rank_pct, decile = excluded.decile",
        [
            (
                r.as_of,
                r.tier,
                r.symbol,
                r.factor_id,
                r.raw,
                r.z_sector_neutral,
                r.rank_pct,
                r.decile,
            )
            for r in rows
        ],
    )


def _eval_and_score_tier(
    conn: sqlite3.Connection,
    tier: csf.FactorTier,
    *,
    as_of: str | None = None,
) -> tuple[list[csf.CsFactorEvalResult], list[csf.CsScoreRow], str | None]:
    """Compute Dev-only `factor-proto-v1` evals + latest live cross-section scores for a tier."""
    sector_map = _load_spx_sectors()
    if tier == "A":
        req_syms = list(csf.TIER_A_ETFS)
        dates, eff_syms, prices = _load_close_panel(conn, req_syms, as_of=as_of)
        if not dates or len(eff_syms) < 2:
            return [], [], None
        else:
            pass
        rets = csf.build_panel_returns(prices)
        sectors = [csf.TIER_A_SECTOR_GROUPS.get(s, "equity_sector") for s in eff_syms]
        spy_col = eff_syms.index("SPY") if "SPY" in eff_syms else None
        spy_rets = rets[:, spy_col] if spy_col is not None else None

        # Dev-only evaluation panel strictly `< FINAL_OOS_START` minus embargo.
        dev_indices = [i for i, d in enumerate(dates) if d < csf.DEV_OOS_START]
        dev_eval_idx = dev_indices[:: csf.TIER_A_REBALANCE_STEP] if dev_indices else []
        dev_mats, _ = csf.compute_cs_panel_factors(
            dates,
            eff_syms,
            prices,
            tier="A",
            sectors=sectors,
            date_indices=dev_eval_idx,
            returns_2d=rets,
        )
        # Scatter evaluated rebalance rows into full `(T, N)` signal matrices for proto v1.
        eval_results: list[csf.CsFactorEvalResult] = []
        accepted_sigs: dict[str, np.ndarray] = {}
        for fid in csf.FACTOR_IDS_TIER_A:
            _, z_sub = dev_mats[fid]
            sig_full = np.full((len(dates), len(eff_syms)), np.nan, dtype=np.float64)
            for row_i, d_i in enumerate(dev_eval_idx):
                sig_full[d_i] = z_sub[row_i]
            ev = csf.evaluate_cs_factor_proto_v1(
                fid,
                dates,
                eff_syms,
                sig_full,
                rets,
                tier="A",
                spy_returns=spy_rets,
                accepted_signals=accepted_sigs if accepted_sigs else None,
            )
            eval_results.append(ev)
            if ev.verdict == "promoted":
                accepted_sigs[fid] = sig_full
            else:
                pass

        # Live latest cross-section ranks (strictly causal <= latest session, zero OOS eval).
        live_idx = len(dates) - 1
        live_mats, _ = csf.compute_cs_panel_factors(
            dates,
            eff_syms,
            prices,
            tier="A",
            sectors=sectors,
            date_indices=[live_idx],
            returns_2d=rets,
        )
        score_rows = csf.score_cross_section_at_index(dates[live_idx], "A", eff_syms, live_mats, 0)
        return eval_results, score_rows, dates[live_idx]
    else:
        stock_rows = conn.execute(
            "SELECT DISTINCT symbol FROM instruments WHERE kind = 'stock' ORDER BY symbol"
        ).fetchall()
        stock_syms = [str(r[0]).strip().upper() for r in stock_rows if r[0]]
        basket_syms = list(_configured_basket_symbols(conn))
        all_req = list(dict.fromkeys([*stock_syms, *basket_syms, "SPY"]))
        dates, eff_syms, prices = _load_close_panel(conn, all_req, as_of=as_of)
        if not dates or len(eff_syms) < 2:
            return [], [], None
        else:
            pass
        rets = csf.build_panel_returns(prices)
        spy_col = eff_syms.index("SPY") if "SPY" in eff_syms else None
        spy_rets = rets[:, spy_col] if spy_col is not None else None

        basket_set = set(basket_syms)
        eff_stocks = [s for s in eff_syms if s in set(stock_syms) and s not in basket_set]
        eff_baskets = [s for s in eff_syms if s in basket_set]
        facts_map = (
            store.list_financial_facts_for_symbols(
                conn,
                eff_stocks,
                concepts=csf.ALL_CS_EDGAR_CONCEPTS,
            )
            if eff_stocks
            else {}
        )

        # Stock-only Dev evaluation panel (custom baskets excluded from eval median_n).
        eval_results = []
        stock_sectors = [sector_map.get(s, "UNMAPPED") for s in eff_stocks]
        if len(eff_stocks) >= 2:
            s_idx = [eff_syms.index(s) for s in eff_stocks]
            s_prices = prices[:, s_idx]
            s_rets = rets[:, s_idx]
            dev_indices = [i for i, d in enumerate(dates) if d < csf.DEV_OOS_START]
            dev_eval_idx = dev_indices[:: csf.TIER_B_REBALANCE_STEP] if dev_indices else []
            dev_mats, dom_basis = csf.compute_cs_panel_factors(
                dates,
                eff_stocks,
                s_prices,
                tier="B",
                sectors=stock_sectors,
                facts_by_symbol=facts_map,
                date_indices=dev_eval_idx,
                returns_2d=s_rets,
            )
            accepted_sigs = {}
            for fid in csf.FACTOR_IDS_TIER_B:
                _, z_sub = dev_mats[fid]
                sig_full = np.full((len(dates), len(eff_stocks)), np.nan, dtype=np.float64)
                for row_i, d_i in enumerate(dev_eval_idx):
                    sig_full[d_i] = z_sub[row_i]
                ev = csf.evaluate_cs_factor_proto_v1(
                    fid,
                    dates,
                    eff_stocks,
                    sig_full,
                    s_rets,
                    tier="B",
                    spy_returns=spy_rets,
                    accepted_signals=accepted_sigs if accepted_sigs else None,
                    denom_basis=dom_basis if fid == "F4_QUALITY" else None,
                )
                eval_results.append(ev)
                if ev.verdict == "diagnostic_pass":
                    accepted_sigs[fid] = sig_full
                else:
                    pass
        else:
            pass

        # Live latest ranks for Tier B stocks + custom baskets (baskets ranked separately on F1/F2).
        live_idx = len(dates) - 1
        live_as_of = dates[live_idx]
        score_rows = []
        if len(eff_stocks) >= 2:
            s_idx = [eff_syms.index(s) for s in eff_stocks]
            live_s_mats, _ = csf.compute_cs_panel_factors(
                dates,
                eff_stocks,
                prices[:, s_idx],
                tier="B",
                sectors=stock_sectors,
                facts_by_symbol=facts_map,
                date_indices=[live_idx],
                returns_2d=rets[:, s_idx],
            )
            score_rows.extend(
                csf.score_cross_section_at_index(live_as_of, "B", eff_stocks, live_s_mats, 0)
            )
        else:
            pass
        if len(eff_baskets) >= 2:
            b_idx = [eff_syms.index(s) for s in eff_baskets]
            b_sectors = ["basket"] * len(eff_baskets)
            live_b_mats, _ = csf.compute_cs_panel_factors(
                dates,
                eff_baskets,
                prices[:, b_idx],
                tier="B",
                sectors=b_sectors,
                facts_by_symbol=None,
                date_indices=[live_idx],
                returns_2d=rets[:, b_idx],
            )
            score_rows.extend(
                csf.score_cross_section_at_index(live_as_of, "B", eff_baskets, live_b_mats, 0)
            )
        else:
            pass
        return eval_results, score_rows, live_as_of


def compute_and_persist_cs_factors(
    conn: sqlite3.Connection,
    *,
    tier: Literal["A", "B", "all"] = "all",
    as_of: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Compute Dev-only `factor-proto-v1` evals + latest live scores and persist to SQLite."""
    targets: tuple[csf.FactorTier, ...] = ("A", "B") if tier == "all" else (tier,)
    all_evals: list[csf.CsFactorEvalResult] = []
    all_scores: list[csf.CsScoreRow] = []
    as_of_by_tier: dict[str, str | None] = {}

    for t_val in targets:
        evs, srows, t_as_of = _eval_and_score_tier(conn, t_val, as_of=as_of)
        all_evals.extend(evs)
        all_scores.extend(srows)
        as_of_by_tier[t_val] = t_as_of

    if not dry_run:
        _upsert_cs_factor_defs(conn)
        for ev in all_evals:
            _persist_cs_eval(conn, ev)
        _persist_cs_scores(conn, all_scores)
        conn.commit()
    else:
        pass

    latest_as_of = max((v for v in as_of_by_tier.values() if v is not None), default=None)
    return {
        "schema_version": "tb.cs_compute/1",
        "protocol": csf.FACTOR_PROTOCOL_V1,
        "engine_version": csf.CS_ENGINE_VERSION,
        "dry_run": dry_run,
        "oos_accessed": False,
        "as_of": latest_as_of,
        "as_of_by_tier": as_of_by_tier,
        "eval_count": len(all_evals),
        "score_rows": len(all_scores),
        "evals": [ev.to_dict() for ev in all_evals],
    }


def _compute_forward_ledger_row_hash(
    prev_row_hash: str | None,
    *,
    created_at: str,
    as_of: str,
    tier: str,
    factor_id: str,
    universe_count: int,
    top_decile_json: str,
    bottom_decile_json: str,
    payload_json: str,
) -> str:
    body = {
        "prev_row_hash": prev_row_hash,
        "created_at": created_at,
        "as_of": as_of,
        "tier": tier,
        "factor_id": factor_id,
        "universe_count": universe_count,
        "top_decile_json": top_decile_json,
        "bottom_decile_json": bottom_decile_json,
        "payload_json": payload_json,
    }
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def freeze_tier_b_forward_ledger(
    conn: sqlite3.Connection,
    *,
    factor_id: str = csf.COMPOSITE_ID,
    as_of: str | None = None,
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Append weekly Tier B top/bottom decile snapshot into hash-chained `cs_forward_ledger`."""
    norm_factor = csf.normalize_factor_id(factor_id)
    if as_of is None:
        latest_row = conn.execute(
            "SELECT MAX(as_of) FROM cs_scores WHERE tier = 'B' AND factor_id = ?",
            (norm_factor,),
        ).fetchone()
        eff_as_of = str(latest_row[0]) if (latest_row is not None and latest_row[0]) else None
    else:
        eff_as_of = as_of[:10]

    if eff_as_of is None:
        raise ValueError(f"missing Tier B cs_scores for factor {norm_factor!r}")
    else:
        pass

    existing = conn.execute(
        "SELECT id, as_of, tier, factor_id, universe_count, top_decile_json, "
        "bottom_decile_json, prev_row_hash, row_hash FROM cs_forward_ledger "
        "WHERE as_of = ? AND tier = 'B' AND factor_id = ?",
        (eff_as_of, norm_factor),
    ).fetchone()
    if existing is not None:
        return {
            "schema_version": "tb.cs_freeze_tier_b/1",
            "idempotent_replay": True,
            "dry_run": dry_run,
            "id": int(existing[0]),
            "as_of": str(existing[1]),
            "tier": "B",
            "factor_id": str(existing[3]),
            "universe_count": int(existing[4]),
            "top_decile": json.loads(str(existing[5])),
            "bottom_decile": json.loads(str(existing[6])),
            "prev_row_hash": str(existing[7]) if existing[7] is not None else None,
            "row_hash": str(existing[8]),
        }
    else:
        pass

    score_rows = conn.execute(
        "SELECT symbol, raw, z_sector_neutral, rank_pct, decile FROM cs_scores "
        "WHERE as_of = ? AND tier = 'B' AND factor_id = ? AND decile IS NOT NULL "
        "ORDER BY rank_pct DESC, symbol ASC",
        (eff_as_of, norm_factor),
    ).fetchall()
    if not score_rows:
        raise ValueError(f"no ranked Tier B scores found for {norm_factor!r} on {eff_as_of}")
    else:
        pass

    top_decile = sorted(str(r[0]) for r in score_rows if int(r[4]) == 10)
    bottom_decile = sorted(str(r[0]) for r in score_rows if int(r[4]) == 1)
    top_json = json.dumps(top_decile, separators=(",", ":"))
    bot_json = json.dumps(bottom_decile, separators=(",", ":"))
    payload_obj = {
        "survivorship_status": csf.TIER_B_SURVIVORSHIP_STATUS,
        "protocol": csf.FACTOR_PROTOCOL_V1,
        "engine_version": csf.CS_ENGINE_VERSION,
        "scored_rows": [
            {
                "symbol": str(r[0]),
                "z": float(r[2]) if r[2] is not None else None,
                "rank_pct": float(r[3]) if r[3] is not None else None,
                "decile": int(r[4]),
            }
            for r in score_rows
        ],
    }
    payload_json = json.dumps(payload_obj, sort_keys=True, separators=(",", ":"))
    head_row = conn.execute(
        "SELECT row_hash FROM cs_forward_ledger ORDER BY id DESC LIMIT 1"
    ).fetchone()
    prev_hash = str(head_row[0]) if head_row is not None else None
    ts = (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds")
    row_hash = _compute_forward_ledger_row_hash(
        prev_hash,
        created_at=ts,
        as_of=eff_as_of,
        tier="B",
        factor_id=norm_factor,
        universe_count=len(score_rows),
        top_decile_json=top_json,
        bottom_decile_json=bot_json,
        payload_json=payload_json,
    )

    if dry_run:
        return {
            "schema_version": "tb.cs_freeze_tier_b/1",
            "idempotent_replay": False,
            "dry_run": True,
            "id": None,
            "as_of": eff_as_of,
            "tier": "B",
            "factor_id": norm_factor,
            "universe_count": len(score_rows),
            "top_decile": top_decile,
            "bottom_decile": bottom_decile,
            "prev_row_hash": prev_hash,
            "row_hash": row_hash,
        }
    else:
        pass

    cur = conn.execute(
        "INSERT INTO cs_forward_ledger "
        "(created_at, as_of, tier, factor_id, universe_count, top_decile_json, "
        "bottom_decile_json, payload_json, prev_row_hash, row_hash) "
        "VALUES (?, ?, 'B', ?, ?, ?, ?, ?, ?, ?)",
        (
            ts,
            eff_as_of,
            norm_factor,
            len(score_rows),
            top_json,
            bot_json,
            payload_json,
            prev_hash,
            row_hash,
        ),
    )
    conn.commit()
    return {
        "schema_version": "tb.cs_freeze_tier_b/1",
        "idempotent_replay": False,
        "dry_run": False,
        "id": int(cur.lastrowid or 0),
        "as_of": eff_as_of,
        "tier": "B",
        "factor_id": norm_factor,
        "universe_count": len(score_rows),
        "top_decile": top_decile,
        "bottom_decile": bottom_decile,
        "prev_row_hash": prev_hash,
        "row_hash": row_hash,
    }


def verify_cs_forward_ledger_chain(conn: sqlite3.Connection) -> tuple[bool, list[str]]:
    """Verify triggers and SHA-256 hash-chain continuity for `cs_forward_ledger`."""
    errors: list[str] = []
    triggers = {
        str(r[0])
        for r in conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'trigger' AND tbl_name = 'cs_forward_ledger'"
        )
    }
    for req in _CS_LEDGER_TRIGGERS:
        if req not in triggers:
            errors.append(f"missing trigger: {req}")
        else:
            pass
    rows = conn.execute(
        "SELECT id, created_at, as_of, tier, factor_id, universe_count, top_decile_json, "
        "bottom_decile_json, payload_json, prev_row_hash, row_hash "
        "FROM cs_forward_ledger ORDER BY id ASC"
    ).fetchall()
    expected_prev: str | None = None
    for row in rows:
        rid = int(row[0])
        actual_prev = str(row[9]) if row[9] is not None else None
        if actual_prev != expected_prev:
            errors.append(f"cs_forward_ledger #{rid} prev_row_hash mismatch")
        else:
            pass
        recomputed = _compute_forward_ledger_row_hash(
            actual_prev,
            created_at=str(row[1]),
            as_of=str(row[2]),
            tier=str(row[3]),
            factor_id=str(row[4]),
            universe_count=int(row[5]),
            top_decile_json=str(row[6]),
            bottom_decile_json=str(row[7]),
            payload_json=str(row[8]),
        )
        actual_hash = str(row[10])
        if recomputed != actual_hash:
            errors.append(f"cs_forward_ledger #{rid} row_hash mismatch")
        else:
            pass
        expected_prev = actual_hash
    return len(errors) == 0, errors


def read_cross_section_ranks(
    conn: sqlite3.Connection,
    *,
    tier: csf.FactorTier = "A",
    factor: str = "composite",
    as_of: str | None = None,
) -> CsCrossSectionResponse:
    norm_factor = csf.normalize_factor_id(factor)
    surv = csf.TIER_A_SURVIVORSHIP_STATUS if tier == "A" else csf.TIER_B_SURVIVORSHIP_STATUS
    factors_inc = list(csf.FACTOR_IDS_TIER_A) if tier == "A" else list(csf.FACTOR_IDS_TIER_B)
    if norm_factor != csf.COMPOSITE_ID:
        factors_inc = [norm_factor]
    else:
        pass

    try:
        if as_of is None:
            row_dt = conn.execute(
                "SELECT MAX(as_of) FROM cs_scores WHERE tier = ? AND factor_id = ?",
                (tier, norm_factor),
            ).fetchone()
            eff_as_of = str(row_dt[0]) if (row_dt is not None and row_dt[0]) else None
        else:
            eff_as_of = as_of[:10]
    except sqlite3.OperationalError:
        return CsCrossSectionResponse(
            tier=tier,
            factor=norm_factor,
            as_of=None,
            survivorship_status=surv,
            promotable=(tier == "A"),
            factors_included=factors_inc,
            count=0,
            rows=[],
        )

    if eff_as_of is None:
        return CsCrossSectionResponse(
            tier=tier,
            factor=norm_factor,
            as_of=None,
            survivorship_status=surv,
            promotable=(tier == "A"),
            factors_included=factors_inc,
            count=0,
            rows=[],
        )
    else:
        pass

    sector_map = _load_spx_sectors()
    basket_set = set(_configured_basket_symbols(conn))
    raw_rows = conn.execute(
        "SELECT symbol, raw, z_sector_neutral, rank_pct, decile FROM cs_scores "
        "WHERE as_of = ? AND tier = ? AND factor_id = ? "
        "ORDER BY (rank_pct IS NULL) ASC, rank_pct DESC, symbol ASC",
        (eff_as_of, tier, norm_factor),
    ).fetchall()

    items: list[CsRankRowModel] = []
    for r in raw_rows:
        sym = str(r[0])
        if tier == "A":
            aclass: Literal["etf", "stock", "basket"] = "etf"
            sec = csf.TIER_A_SECTOR_GROUPS.get(sym, "equity_sector")
        elif sym in basket_set:
            aclass = "basket"
            sec = "basket"
        else:
            aclass = "stock"
            sec = sector_map.get(sym, "UNMAPPED")
        items.append(
            CsRankRowModel(
                symbol=sym,
                asset_class=aclass,
                sector=sec,
                raw=_finite_float(r[1]),
                z_sector_neutral=_finite_float(r[2]),
                rank_pct=_finite_float(r[3]),
                decile=int(r[4]) if r[4] is not None else None,
            )
        )

    return CsCrossSectionResponse(
        tier=tier,
        factor=norm_factor,
        as_of=eff_as_of,
        survivorship_status=surv,
        promotable=(tier == "A"),
        factors_included=factors_inc,
        count=len(items),
        rows=items,
    )


def read_cs_factor_evals(
    conn: sqlite3.Connection,
    *,
    tier: csf.FactorTier | None = None,
    protocol: str = csf.FACTOR_PROTOCOL_V1,
) -> CsFactorEvalResponse:
    params: list[object] = [protocol]
    where = "WHERE e.protocol = ?"
    if tier is not None:
        where += " AND e.tier = ?"
        params.append(tier)
    else:
        pass
    try:
        rows = conn.execute(
            "SELECT e.factor_id, d.family, d.version, d.sha256, d.preregistered_at, "
            "e.protocol, e.split, e.tier, e.n_dates, e.median_n, e.ic_mean, e.ic_ir, "
            "e.ic_hac_t, e.mono_rho, e.qspread_net_ann, e.qspread_hac_t, e.turnover, "
            "e.decay63, e.max_corr, e.verdict, e.fail_json, e.data_sha, e.denom_basis "
            "FROM cs_factor_eval AS e "
            "LEFT JOIN cs_factor_defs AS d ON d.id = e.factor_id "
            f"{where} ORDER BY e.tier ASC, e.factor_id ASC",
            params,
        ).fetchall()
    except sqlite3.OperationalError:
        return CsFactorEvalResponse(protocol=protocol, count=0, items=[])

    items: list[CsFactorEvalItemModel] = []
    for r in rows:
        t_val: csf.FactorTier = "A" if str(r[7]) == "A" else "B"
        surv = csf.TIER_A_SURVIVORSHIP_STATUS if t_val == "A" else csf.TIER_B_SURVIVORSHIP_STATUS
        raw_verdict = str(r[19])
        if t_val == "B" and raw_verdict == "promoted":
            eff_verdict: csf.FactorVerdict = "diagnostic_pass"
        elif raw_verdict in ("promoted", "diagnostic_pass", "fail", "insufficient_data"):
            eff_verdict = raw_verdict  # type: ignore[assignment]
        else:
            eff_verdict = "fail"
        try:
            fails = json.loads(str(r[20]))
            fail_list = [str(x) for x in fails] if isinstance(fails, list) else []
        except ValueError:
            fail_list = []
        items.append(
            CsFactorEvalItemModel(
                factor_id=str(r[0]),
                family=str(r[1]) if r[1] is not None else None,
                version=str(r[2]) if r[2] is not None else None,
                sha256=str(r[3]) if r[3] is not None else None,
                preregistered_at=str(r[4]) if r[4] is not None else None,
                protocol=str(r[5]),
                split=str(r[6]),
                tier=t_val,
                survivorship_status=surv,
                promotable=(t_val == "A"),
                n_dates=int(r[8]),
                median_n=_finite_float(r[9]),
                ic_mean=_finite_float(r[10]),
                ic_ir=_finite_float(r[11]),
                ic_hac_t=_finite_float(r[12]),
                mono_rho=_finite_float(r[13]),
                qspread_net_ann=_finite_float(r[14]),
                qspread_hac_t=_finite_float(r[15]),
                turnover=_finite_float(r[16]),
                decay63=_finite_float(r[17]),
                max_corr=_finite_float(r[18]),
                verdict=eff_verdict,
                fail_reasons=fail_list,
                data_sha=str(r[21]),
                denom_basis=str(r[22]) if r[22] is not None else None,
            )
        )
    return CsFactorEvalResponse(protocol=protocol, count=len(items), items=items)


@router.get(
    "/api/quant/cross-section",
    operation_id="getQuantCrossSection",
    response_model=CsCrossSectionResponse,
)
def get_quant_cross_section(
    conn: ReadConn,
    tier: Annotated[csf.FactorTier, Query()] = "A",
    factor: Annotated[str, Query(max_length=32)] = "composite",
    as_of: Annotated[str | None, Query(max_length=10)] = None,
) -> CsCrossSectionResponse:
    """Read-only latest cross-sectional factor ranks & sector-neutral z-scores."""
    try:
        return read_cross_section_ranks(conn, tier=tier, factor=factor, as_of=as_of)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/api/quant/factors",
    operation_id="getQuantFactors",
    response_model=CsFactorEvalResponse,
)
def get_quant_factors(
    conn: ReadConn,
    tier: Annotated[csf.FactorTier | None, Query()] = None,
    protocol: Annotated[str, Query(max_length=64)] = csf.FACTOR_PROTOCOL_V1,
) -> CsFactorEvalResponse:
    """Read-only `factor-proto-v1` evaluation table for canonical F1–F6 & screened factors."""
    return read_cs_factor_evals(conn, tier=tier, protocol=protocol)
