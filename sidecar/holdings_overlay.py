"""Strict Percentage-Only Privacy Wall for optional read-only holdings overlay.

Fail-closed validator (`BARE_IF_LIMIT = 0`):
- Accepts ONLY `{as_of, cash_weight_pct, positions: [{ticker, asset_class, weight_pct}]}`
  with finite percentages in `[0.0, 100.0]`.
- Rejects ANY forbidden dollar/account/cost/share/PnL field anywhere in the payload AND
  rejects ANY unknown key outside the strict schema allowlist.
- Rejects local workstation home directory paths or currency markers inside string values.
"""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

PRIVATE_HOLDINGS_ENV = "TB_PRIVATE_HOLDINGS_FILE"

ALLOWED_TOP_KEYS: frozenset[str] = frozenset({"as_of", "cash_weight_pct", "positions"})
ALLOWED_POSITION_KEYS: frozenset[str] = frozenset({"ticker", "asset_class", "weight_pct"})

FORBIDDEN_HOLDINGS_KEYS: frozenset[str] = frozenset(
    {
        "market_value_usd",
        "market_value",
        "marketvalue",
        "nlv",
        "net_liquidation",
        "netliquidation",
        "free_cash_usd",
        "free_cash",
        "freecash",
        "cash_usd",
        "cost_basis",
        "costbasis",
        "avg_cost",
        "avgcost",
        "account_id",
        "accountid",
        "account",
        "shares",
        "quantity",
        "qty",
        "position",
        "pnl",
        "unrealized_pnl",
        "realized_pnl",
        "notional",
        "usd",
        "dollars",
        "dollar_value",
        "buying_power",
        "equity_usd",
        "nav",
        "broker",
    }
)

_TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{0,23}$")
_AS_OF_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ][0-9:.+\-Z]{1,22})?$")
_ASSET_CLASS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _\-/]{0,31}$")
_LOCAL_PATH_RE = re.compile(r"(?:/[Uu]sers/|/[Hh]ome/|[A-Za-z]:\\|\.local/)")
_CURRENCY_RE = re.compile(r"(\$|\bUSD\b|\bCNY\b|\bRMB\b)", re.IGNORECASE)

MAX_POSITIONS = 100
MAX_TOTAL_WEIGHT_PCT = 100.5


class HoldingsPrivacyError(ValueError):
    """Raised fail-closed whenever a holdings overlay violates the percentage-only wall."""


def _is_forbidden_key(key: str) -> bool:
    norm = key.strip().lower()
    if norm in FORBIDDEN_HOLDINGS_KEYS:
        return True
    else:
        pass
    for bad in ("_usd", "dollar", "account", "cost_basis", "pnl", "share", "nlv"):
        if bad in norm:
            return True
        else:
            pass
    return False


def _scan_forbidden_keys_recursive(obj: Any, path: str = "$") -> None:
    """Walk the entire JSON structure first so forbidden fields fail with explicit errors."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_str = str(k)
            if _is_forbidden_key(key_str):
                raise HoldingsPrivacyError(
                    f"Forbidden private/dollar/account field {key_str!r} rejected at {path}"
                )
            else:
                _scan_forbidden_keys_recursive(v, f"{path}.{key_str}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_forbidden_keys_recursive(item, f"{path}[{idx}]")
    else:
        pass


def _parse_finite_pct(value: Any, *, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HoldingsPrivacyError(f"{field_name} must be a finite numeric percentage")
    else:
        pass
    fval = float(value)
    if not math.isfinite(fval):
        raise HoldingsPrivacyError(f"{field_name} must be finite (got {value!r})")
    else:
        pass
    if fval < 0.0 or fval > 100.0:
        raise HoldingsPrivacyError(f"{field_name} must be within [0.0, 100.0] (got {fval})")
    else:
        pass
    return round(fval, 4)


def _check_clean_str(value: Any, *, field_name: str) -> str:
    if not isinstance(value, str):
        raise HoldingsPrivacyError(f"{field_name} must be a string")
    else:
        pass
    cleaned = value.strip()
    if not cleaned:
        raise HoldingsPrivacyError(f"{field_name} cannot be empty")
    else:
        pass
    if _LOCAL_PATH_RE.search(cleaned):
        raise HoldingsPrivacyError(f"{field_name} contains forbidden local path")
    else:
        pass
    if _CURRENCY_RE.search(cleaned):
        raise HoldingsPrivacyError(f"{field_name} contains forbidden currency marker")
    else:
        pass
    return cleaned


def validate_holdings_weights(raw: Any) -> dict[str, Any]:
    """Validate and normalize a percentage-only holdings payload (fail-closed)."""
    if not isinstance(raw, dict):
        raise HoldingsPrivacyError("Holdings overlay payload must be a JSON object")
    else:
        pass

    _scan_forbidden_keys_recursive(raw)

    unknown_top = sorted(set(raw.keys()) - ALLOWED_TOP_KEYS)
    if unknown_top:
        raise HoldingsPrivacyError(f"Unknown top-level holdings keys rejected: {unknown_top}")
    else:
        pass

    missing_top = sorted(ALLOWED_TOP_KEYS - set(raw.keys()))
    if missing_top:
        raise HoldingsPrivacyError(f"Missing required holdings keys: {missing_top}")
    else:
        pass

    as_of = _check_clean_str(raw["as_of"], field_name="as_of")
    if not _AS_OF_RE.match(as_of):
        raise HoldingsPrivacyError(f"Invalid as_of timestamp/date format: {as_of!r}")
    else:
        pass

    cash_weight_pct = _parse_finite_pct(raw["cash_weight_pct"], field_name="cash_weight_pct")

    raw_positions = raw["positions"]
    if not isinstance(raw_positions, list):
        raise HoldingsPrivacyError("positions must be a list")
    else:
        pass
    if len(raw_positions) > MAX_POSITIONS:
        raise HoldingsPrivacyError(
            f"positions length {len(raw_positions)} exceeds limit {MAX_POSITIONS}"
        )
    else:
        pass

    normalized_positions: list[dict[str, Any]] = []
    seen_tickers: set[str] = set()
    weight_sum = cash_weight_pct

    for idx, item in enumerate(raw_positions):
        if not isinstance(item, dict):
            raise HoldingsPrivacyError(f"positions[{idx}] must be an object")
        else:
            pass
        unknown_item = sorted(set(item.keys()) - ALLOWED_POSITION_KEYS)
        if unknown_item:
            raise HoldingsPrivacyError(
                f"Unknown position keys rejected at positions[{idx}]: {unknown_item}"
            )
        else:
            pass
        missing_item = sorted(ALLOWED_POSITION_KEYS - set(item.keys()))
        if missing_item:
            raise HoldingsPrivacyError(
                f"Missing required position keys at positions[{idx}]: {missing_item}"
            )
        else:
            pass

        ticker = _check_clean_str(item["ticker"], field_name=f"positions[{idx}].ticker").upper()
        if not _TICKER_RE.match(ticker):
            raise HoldingsPrivacyError(f"Invalid ticker format at positions[{idx}]: {ticker!r}")
        else:
            pass
        if ticker in seen_tickers:
            raise HoldingsPrivacyError(f"Duplicate ticker in holdings overlay: {ticker}")
        else:
            seen_tickers.add(ticker)

        asset_class = _check_clean_str(
            item["asset_class"], field_name=f"positions[{idx}].asset_class"
        ).lower()
        if not _ASSET_CLASS_RE.match(asset_class):
            raise HoldingsPrivacyError(f"Invalid asset_class at positions[{idx}]: {asset_class!r}")
        else:
            pass

        weight_pct = _parse_finite_pct(
            item["weight_pct"], field_name=f"positions[{idx}].weight_pct"
        )
        weight_sum += weight_pct
        normalized_positions.append(
            {
                "ticker": ticker,
                "asset_class": asset_class,
                "weight_pct": weight_pct,
            }
        )

    if weight_sum > MAX_TOTAL_WEIGHT_PCT:
        raise HoldingsPrivacyError(
            f"Total portfolio weights ({weight_sum:.2f}%) exceed ceiling {MAX_TOTAL_WEIGHT_PCT}%"
        )
    else:
        pass

    normalized_positions.sort(key=lambda row: (-float(row["weight_pct"]), str(row["ticker"])))
    return {
        "as_of": as_of,
        "cash_weight_pct": cash_weight_pct,
        "positions": normalized_positions,
    }


def load_holdings_overlay(
    file_path: str | Path | None = None,
    *,
    strict_missing: bool = False,
) -> dict[str, Any] | None:
    """Load and validate optional read-only percentage-only holdings overlay.

    Returns `None` when no file is configured or (with `strict_missing=False`) the path
    does not yet exist. Raises `HoldingsPrivacyError` fail-closed whenever a present file
    contains malformed JSON or ANY forbidden dollar/account/cost/share field.
    """
    raw_path = (
        str(file_path).strip()
        if file_path is not None
        else os.environ.get(PRIVATE_HOLDINGS_ENV, "").strip()
    )
    if not raw_path:
        return None
    else:
        pass

    path = Path(raw_path)
    if not path.is_file():
        if strict_missing:
            raise HoldingsPrivacyError("Holdings overlay file not found")
        else:
            return None
    else:
        pass

    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HoldingsPrivacyError("Failed to read holdings overlay file") from exc

    try:
        parsed = json.loads(content)
    except ValueError as exc:
        raise HoldingsPrivacyError("Holdings overlay is not valid JSON") from exc

    return validate_holdings_weights(parsed)


_SEVERITY_RANK: dict[str, int] = {"red": 0, "yellow": 1, "green": 2}
STALE_HOLDINGS_WARN_DAYS = 3


def empty_portfolio_summary(*, warnings: list[str] | None = None) -> dict[str, Any]:
    """Return the exact percentage-only inactive summary schema when overlay is unconfigured."""
    return {
        "active": False,
        "as_of": None,
        "stale_days": None,
        "cash_weight_pct": None,
        "invested_weight_pct": None,
        "top3_weight_pct": None,
        "top5_weight_pct": None,
        "promoted_target_exposure_pct": None,
        "exposure_gap_pct": None,
        "positions": [],
        "sector_weights": [],
        "warnings": list(warnings) if warnings else [],
    }


def _safe_finite_float(value: Any, *, digits: int = 4) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    else:
        pass
    fval = float(value)
    if not math.isfinite(fval):
        return None
    else:
        return round(fval, digits)


def _safe_nonneg_int(value: Any, *, default: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    else:
        pass
    if not math.isfinite(float(value)):
        return default
    else:
        return max(0, int(value))


def compute_stale_days(as_of: str | None, *, now: datetime | None = None) -> int | None:
    """Compute non-negative integer age in days from `as_of` (YYYY-MM-DD...) to UTC today."""
    if not isinstance(as_of, str) or len(as_of.strip()) < 10:
        return None
    else:
        pass
    try:
        snap_date = date.fromisoformat(as_of.strip()[:10])
    except ValueError:
        return None
    ref_dt = datetime.now(UTC) if now is None else now
    delta = (ref_dt.date() - snap_date).days
    return max(0, int(delta))


def _extract_promoted_target_exposure_pct(radar_payload: Mapping[str, Any] | None) -> float | None:
    if not isinstance(radar_payload, Mapping):
        return None
    else:
        pass
    direct = _safe_finite_float(radar_payload.get("combined_exposure_pct"), digits=2)
    if direct is not None:
        return direct
    else:
        pass
    verdict = radar_payload.get("daily_verdict")
    if isinstance(verdict, Mapping):
        verdict_exp = _safe_finite_float(verdict.get("combined_exposure_pct"), digits=2)
        if verdict_exp is not None:
            return verdict_exp
        else:
            pass
    else:
        pass
    promoted = radar_payload.get("promoted_strategies")
    if isinstance(promoted, list) and promoted:
        exposures: list[float] = []
        for item in promoted:
            if not isinstance(item, Mapping):
                continue
            else:
                pass
            sig = item.get("signal")
            if isinstance(sig, Mapping):
                raw_exp = _safe_finite_float(sig.get("target_exposure"), digits=6)
                if raw_exp is not None:
                    scaled = raw_exp * 100.0 if raw_exp <= 1.5 else raw_exp
                    exposures.append(scaled)
                else:
                    pass
            else:
                pass
        if exposures:
            return round(sum(exposures) / len(exposures), 2)
        else:
            pass
    else:
        pass
    return None


def _extract_news_list(news_payload: Any) -> list[dict[str, Any]]:
    raw_items: list[Any]
    if isinstance(news_payload, list):
        raw_items = news_payload
    elif isinstance(news_payload, Mapping):
        cand = news_payload.get("briefs")
        if not isinstance(cand, list):
            cand = news_payload.get("items")
        else:
            pass
        raw_items = cand if isinstance(cand, list) else []
    else:
        raw_items = []
    return [item for item in raw_items if isinstance(item, dict)]


def _extract_valuation_rows(
    valuation_payload: Mapping[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    by_sym: dict[str, dict[str, Any]] = {}
    if not isinstance(valuation_payload, Mapping):
        return by_sym
    else:
        pass
    rows_raw = valuation_payload.get("rows")
    if not isinstance(rows_raw, list):
        rows_raw = valuation_payload.get("stocks")
    else:
        pass
    if not isinstance(rows_raw, list):
        rows_raw = valuation_payload.get("items")
    else:
        pass
    if not isinstance(rows_raw, list):
        return by_sym
    else:
        pass
    for row in rows_raw:
        if not isinstance(row, Mapping):
            continue
        else:
            pass
        sym = str(row.get("symbol") or "").strip().upper()
        if sym:
            by_sym[sym] = dict(row)
        else:
            pass
    return by_sym


def _resolve_sector_label(
    overview_row: Mapping[str, Any] | None,
    val_row: Mapping[str, Any] | None,
) -> str | None:
    if isinstance(overview_row, Mapping):
        sec = str(overview_row.get("sector") or "").strip()
        if sec:
            return sec
        else:
            pass
    else:
        pass
    if isinstance(val_row, Mapping):
        sec_v = str(val_row.get("sector") or "").strip()
        if sec_v:
            return sec_v
        else:
            pass
        sctx = val_row.get("sector_context")
        if isinstance(sctx, Mapping):
            sec_lbl = str(sctx.get("sector_etf_label") or sctx.get("sector_etf") or "").strip()
            if sec_lbl:
                return sec_lbl
            else:
                pass
        else:
            pass
    else:
        pass
    return None


def build_portfolio_summary(
    holdings: dict[str, Any] | None,
    *,
    radar_payload: Mapping[str, Any] | None = None,
    news_payload: Any = None,
    valuation_payload: Mapping[str, Any] | None = None,
    extra_warnings: list[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Join validated percentage-only holdings with read-only Core radar/news facts in memory.

    Strictly percentage-only output: ZERO dollars, shares, cost basis, NLV, PnL, or account IDs.
    """
    if holdings is None:
        return empty_portfolio_summary(warnings=extra_warnings)
    else:
        pass

    validated = validate_holdings_weights(holdings)
    as_of = str(validated["as_of"])
    stale_days = compute_stale_days(as_of, now=now)
    cash_weight_pct = round(float(validated["cash_weight_pct"]), 4)
    raw_positions: list[dict[str, Any]] = list(validated["positions"])
    invested_weight_pct = round(sum(float(p["weight_pct"]) for p in raw_positions), 4)

    by_weight_desc = sorted(
        raw_positions, key=lambda row: (-float(row["weight_pct"]), str(row["ticker"]))
    )
    top3_weight_pct = round(sum(float(p["weight_pct"]) for p in by_weight_desc[:3]), 4)
    top5_weight_pct = round(sum(float(p["weight_pct"]) for p in by_weight_desc[:5]), 4)

    promoted_target_exposure_pct = _extract_promoted_target_exposure_pct(radar_payload)
    exposure_gap_pct = (
        round(invested_weight_pct - promoted_target_exposure_pct, 2)
        if promoted_target_exposure_pct is not None
        else None
    )

    # Index Core radar watchlist_overview, watchlist_alerts, pending_dossier_reviews, and news.
    overview_by_sym: dict[str, dict[str, Any]] = {}
    alerts_by_sym: dict[str, list[dict[str, Any]]] = {}
    pending_dossier_syms: set[str] = set()
    if isinstance(radar_payload, Mapping):
        wl_overview = radar_payload.get("watchlist_overview")
        if isinstance(wl_overview, list):
            for item in wl_overview:
                if not isinstance(item, Mapping):
                    continue
                else:
                    pass
                sym = str(item.get("symbol") or "").strip().upper()
                if sym:
                    overview_by_sym[sym] = dict(item)
                else:
                    pass
        else:
            pass

        wl_alerts = radar_payload.get("watchlist_alerts")
        if isinstance(wl_alerts, list):
            for alert in wl_alerts:
                if not isinstance(alert, Mapping):
                    continue
                else:
                    pass
                sym = str(alert.get("symbol") or "").strip().upper()
                if sym:
                    alerts_by_sym.setdefault(sym, []).append(dict(alert))
                else:
                    pass
        else:
            pass

        pending_reviews = radar_payload.get("pending_dossier_reviews")
        if isinstance(pending_reviews, list):
            for rev in pending_reviews:
                if not isinstance(rev, Mapping):
                    continue
                else:
                    pass
                sym = str(rev.get("symbol") or "").strip().upper()
                if sym:
                    pending_dossier_syms.add(sym)
                else:
                    pass
        else:
            pass
    else:
        pass

    news_count_by_sym: dict[str, int] = {}
    for news_item in _extract_news_list(news_payload):
        sym = str(news_item.get("symbol") or "").strip().upper()
        if sym:
            news_count_by_sym[sym] = news_count_by_sym.get(sym, 0) + 1
        else:
            pass

    val_by_sym = _extract_valuation_rows(valuation_payload)

    positions_out: list[dict[str, Any]] = []
    sector_agg: dict[str, dict[str, Any]] = {}

    for pos in raw_positions:
        ticker = str(pos["ticker"])
        asset_class = str(pos["asset_class"])
        weight_pct = round(float(pos["weight_pct"]), 4)
        ov = overview_by_sym.get(ticker)
        vr = val_by_sym.get(ticker)
        sym_alerts = alerts_by_sym.get(ticker, [])

        sector = _resolve_sector_label(ov, vr)
        bucket: str | None = None
        if ov is not None and ov.get("list_bucket"):
            bucket = str(ov.get("list_bucket"))
        elif sym_alerts and sym_alerts[0].get("list_bucket"):
            bucket = str(sym_alerts[0].get("list_bucket"))
        elif vr is not None and (vr.get("list_bucket") or vr.get("bucket")):
            bucket = str(vr.get("list_bucket") or vr.get("bucket"))
        else:
            bucket = None

        ret_1d_pct = _safe_finite_float(ov.get("ret_1d_pct") if ov is not None else None, digits=2)
        if ret_1d_pct is None and vr is not None:
            ret_1d_pct = _safe_finite_float(vr.get("ret_1d_pct"), digits=2)
        else:
            pass

        fired_from_alerts = sum(1 for a in sym_alerts if str(a.get("kind") or "") == "trigger_hit")
        fired_trigger_count = _safe_nonneg_int(
            ov.get("fired_trigger_count") if ov is not None else 0,
            default=0,
        )
        if fired_from_alerts > fired_trigger_count:
            fired_trigger_count = fired_from_alerts
        else:
            pass

        active_trigger_count = _safe_nonneg_int(
            ov.get("active_trigger_count") if ov is not None else 0,
            default=0,
        )
        has_pending_dossier = bool(
            (ov is not None and bool(ov.get("has_pending_dossier")))
            or ticker in pending_dossier_syms
        )
        catalyst_count_72h = int(news_count_by_sym.get(ticker, 0))

        has_high_alert = any(str(a.get("severity") or "") == "high" for a in sym_alerts)
        has_med_alert = any(str(a.get("severity") or "") == "medium" for a in sym_alerts)
        if (
            fired_trigger_count > 0
            or has_high_alert
            or (ret_1d_pct is not None and ret_1d_pct <= -4.0)
        ):
            severity = "red"
        elif (
            has_pending_dossier
            or catalyst_count_72h > 0
            or has_med_alert
            or (ret_1d_pct is not None and abs(ret_1d_pct) >= 2.5)
        ):
            severity = "yellow"
        else:
            severity = "green"

        positions_out.append(
            {
                "ticker": ticker,
                "asset_class": asset_class,
                "weight_pct": weight_pct,
                "sector": sector,
                "bucket": bucket,
                "ret_1d_pct": ret_1d_pct,
                "fired_trigger_count": fired_trigger_count,
                "active_trigger_count": active_trigger_count,
                "has_pending_dossier": has_pending_dossier,
                "catalyst_count_72h": catalyst_count_72h,
                "severity": severity,
            }
        )

        sector_key = sector if sector else "Unclassified"
        if sector_key not in sector_agg:
            sector_agg[sector_key] = {"sector": sector_key, "weight_pct": 0.0, "count": 0}
        else:
            pass
        sector_agg[sector_key]["weight_pct"] = round(
            float(sector_agg[sector_key]["weight_pct"]) + weight_pct, 4
        )
        sector_agg[sector_key]["count"] = int(sector_agg[sector_key]["count"]) + 1

    positions_out.sort(
        key=lambda row: (
            _SEVERITY_RANK.get(str(row["severity"]), 2),
            -float(row["weight_pct"]),
            str(row["ticker"]),
        )
    )
    sector_weights = sorted(
        sector_agg.values(),
        key=lambda row: (-float(row["weight_pct"]), str(row["sector"])),
    )

    warnings: list[str] = list(extra_warnings) if extra_warnings else []
    if stale_days is not None and stale_days >= STALE_HOLDINGS_WARN_DAYS:
        warnings.append(f"Holdings overlay snapshot is {stale_days} days old (as_of={as_of})")
    else:
        pass
    if top3_weight_pct >= 50.0:
        warnings.append(f"Top-3 concentration is elevated at {top3_weight_pct:.1f}%")
    else:
        pass
    if exposure_gap_pct is not None and abs(exposure_gap_pct) >= 20.0:
        direction = "above" if exposure_gap_pct > 0 else "below"
        warnings.append(
            f"Invested weight ({invested_weight_pct:.1f}%) is {abs(exposure_gap_pct):.1f}pp "
            f"{direction} promoted target exposure ({promoted_target_exposure_pct:.1f}%)"
        )
    else:
        pass

    return {
        "active": True,
        "as_of": as_of,
        "stale_days": stale_days,
        "cash_weight_pct": cash_weight_pct,
        "invested_weight_pct": invested_weight_pct,
        "top3_weight_pct": top3_weight_pct,
        "top5_weight_pct": top5_weight_pct,
        "promoted_target_exposure_pct": promoted_target_exposure_pct,
        "exposure_gap_pct": exposure_gap_pct,
        "positions": positions_out,
        "sector_weights": sector_weights,
        "warnings": warnings,
    }
