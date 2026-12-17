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
MAX_TOTAL_WEIGHT_PCT = 105.0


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
            raise HoldingsPrivacyError(f"Holdings overlay file not found: {path}")
        else:
            return None
    else:
        pass

    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HoldingsPrivacyError(f"Failed to read holdings overlay file: {exc}") from exc

    try:
        parsed = json.loads(content)
    except ValueError as exc:
        raise HoldingsPrivacyError(f"Holdings overlay is not valid JSON: {exc}") from exc

    return validate_holdings_weights(parsed)
