"""Declarative Strategy Specification (`strategy/1`) pure-stdlib parser & canonicalizer (v3.3-p2a).

Strictly pure Python (standard library + sibling `app.domain.*` only, zero Pydantic, zero I/O,
zero `pandas`/`numpy`, zero `adjclose`, `BARE_IF_LIMIT = 0`).

Serves as the single source of truth for closed `StrategySpec` validation; FastAPI route models
in `screens/strategies.py` (v3.3-p3) mirror this schema strictly for OpenAPI generation and still
delegate semantic validation to `parse_strategy_spec`.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from app.domain import calendar as cal
from app.domain import series_core as ev
from app.domain import total_return as tr
from app.domain import verify_core

STRATEGY_VERSION = "strategy-v1.0"
STRATEGY_VERSION_V2 = "strategy-v2.0"
STRATEGY_VERSION_V3 = "strategy-v3.0"
STRATEGY_PROTOCOL_VERSION = "strategy-proto-v1.2"
STRATEGY_PROTOCOL_VERSION_V1_3 = "strategy-proto-v1.3"
STRATEGY_PROTOCOL_VERSION_V1_4 = "strategy-proto-v1.4"
STRATEGY_PROTOCOL_VERSION_V1_5 = "strategy-proto-v1.5"
STRATEGY_PROTOCOL_VERSION_V1_6 = "strategy-proto-v1.6"
POOLED_V14_V15_PROTOCOL_VERSIONS = frozenset(
    {
        STRATEGY_PROTOCOL_VERSION_V1_4,
        STRATEGY_PROTOCOL_VERSION_V1_5,
    }
)
POOLED_V14_PLUS_PROTOCOL_VERSIONS = frozenset(
    {
        STRATEGY_PROTOCOL_VERSION_V1_4,
        STRATEGY_PROTOCOL_VERSION_V1_5,
        STRATEGY_PROTOCOL_VERSION_V1_6,
    }
)
LEGACY_STRATEGY_PROTOCOL_VERSIONS = frozenset({"strategy-proto-v1.0", "strategy-proto-v1.1"})
ACTIVE_WRITE_PROTOCOL_VERSIONS = frozenset(
    {
        STRATEGY_PROTOCOL_VERSION,
        STRATEGY_PROTOCOL_VERSION_V1_3,
        STRATEGY_PROTOCOL_VERSION_V1_5,
        STRATEGY_PROTOCOL_VERSION_V1_6,
    }
)
SUPPORTED_STRATEGY_PROTOCOL_VERSIONS = frozenset(
    {
        "strategy-proto-v1.0",
        "strategy-proto-v1.1",
        "strategy-proto-v1.2",
        "strategy-proto-v1.3",
        "strategy-proto-v1.4",
        "strategy-proto-v1.5",
        "strategy-proto-v1.6",
    }
)
STRATEGY_SCHEMA_VERSION = "strategy/1"
STRATEGY_SCHEMA_VERSION_V2 = "strategy/2"
STRATEGY_SCHEMA_VERSION_V3 = "strategy/3"
VALID_STRATEGY_SCHEMA_VERSIONS = frozenset(
    {STRATEGY_SCHEMA_VERSION, STRATEGY_SCHEMA_VERSION_V2, STRATEGY_SCHEMA_VERSION_V3}
)
DEFAULT_MAX_TOLERABLE_DD_FRAC = 0.25
MIN_TOLERABLE_DD_FRAC = 0.05
MAX_TOLERABLE_DD_FRAC = 0.80

MAX_SPEC_BYTES = 64 * 1024
MAX_UNIVERSE_SYMBOLS = 50
MIN_WINDOW = 2
MIN_COV_VOL_WINDOW = 20
MAX_WINDOW = 2520
MAX_TREE_DEPTH = 4
MAX_TREE_NODES = 16
MAX_EVENT_REFS = 2
MAX_FLOAT_DECIMALS = 10
MAX_BPS = 500.0
MIN_PERSIST_DAYS = 1
MAX_PERSIST_DAYS = 21
MAX_HOLD_OR_COOLDOWN_DAYS = 63
MAX_EVENT_HOLD_DAYS = 252
MIN_PCT_LOOKBACK = 20
MIN_EXIT_RANK_BUFFER = 1
MAX_EXIT_RANK_BUFFER = 20
MIN_SERIES_THRESHOLD = -10000.0
MAX_SERIES_THRESHOLD = 10000.0
MAX_SERIES_THRESHOLD_DECIMALS = 6

MACRO_SERIES_DEFAULT_AVAIL_RULES: Mapping[str, cal.AvailRule] = {
    "VIX": "t0",
    "VIX_RATIO": "t1",
    "VIX3M": "t1",
    "VIX9D": "t1",
    "VIX6M": "t1",
    "VXN": "t1",
    "SKEW": "t1",
    "MOVE": "t0",
    "HY_OAS": "t1",
    "BAA10Y": "t1",
    "AAA10Y": "t1",
    "BAA_AAA": "t1",
    "HYG_IEF": "t0",
    "SPX_CAPE": "monthly_next_15th",
    "SPX_ERP": "t1",
    "REAL10Y": "t1",
    "US3M": "t1",
    "US2Y": "t1",
    "US10Y": "t1",
    "US30Y": "t1",
    "CURVE": "t1",
    "CURVE_2Y": "t1",
    "DXY": "t0",
    "USDJPY": "t0",
    "GOLD": "t0",
    "SILVER": "t0",
    "COPPER": "t0",
    "WTI": "t1",
    "COPPER_GOLD": "t0",
    "RSP_EXCESS": "t0",
    "SMH_EXCESS": "t0",
    "XLK_EXCESS": "t0",
    "XLI_EXCESS": "t0",
    "DJI_EXCESS": "t0",
}
MACRO_SERIES_DEFAULT_CADENCES: Mapping[str, Literal["daily", "weekly", "monthly"]] = {
    key: ("monthly" if key == "SPX_CAPE" else "daily") for key in MACRO_SERIES_DEFAULT_AVAIL_RULES
}
ELIGIBLE_MACRO_SERIES_KEYS: frozenset[str] = frozenset(MACRO_SERIES_DEFAULT_AVAIL_RULES.keys())

EXPOSURE_GRID_STEPS = 20  # 0.05 increments in [0.0, 1.0]
RISK_BUDGET_STEPS = 4  # 0.25 increments in [0.25, 10.0]
REBALANCE_BAND_STEPS = 100  # 0.01 increments in [0.00, 0.25]
VALID_K_ATR = frozenset({1.5, 2.0, 2.5, 3.0, 3.5, 4.0})
VALID_TOP_K = frozenset({1, 2, 3, 4, 5, 8, 10, 15, 20, 25, 30, 40, 50})

SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{0,23}$")
EVENT_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_.\-]{0,63}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
LOCAL_PATH_RE = re.compile(r"(/Users/|/home/|[A-Za-z]:\\|\.local/)", re.IGNORECASE)
FORBIDDEN_ENGLISH_RE = re.compile(
    r"\b(buy|sell|order|orders|shares|qty|quantity|notional|account|broker|ibkr)\b",
    re.IGNORECASE,
)

ObjectiveEnum = Literal["risk_adjusted", "drawdown", "dip_buy"]
StrategyCategory = Literal[
    "event_composition",
    "trend_following",
    "volatility_managed",
    "cross_sectional",
    "dip_buy",
    "custom",
]
PrimitiveKind = Literal[
    "close_above_sma",
    "ema_cross",
    "tsmom",
    "donchian_breakout",
    "realized_vol",
    "atr",
    "drawdown_from_high",
    "rel_strength",
    "event_ref",
    "series_level",
    "series_percentile",
]
CompareOp = Literal["gt", "ge", "lt", "le"]
CombineOp = Literal["and", "or", "not", "k_of_n"]
RegimeMode = Literal["signal", "vote_ladder"]
SizingMode = Literal[
    "single_asset",
    "equal_weight",
    "inv_vol",
    "vol_target",
    "cov_vol_target",
    "atr_risk",
]
StopMode = Literal["none", "atr_trail", "fixed_dd_stop"]
ReentryPolicy = Literal["signal_on_after_cooldown"]
RebalanceCadence = Literal["daily", "weekly", "monthly"]

VALID_OBJECTIVES = frozenset({"risk_adjusted", "drawdown", "dip_buy"})
VALID_RETURN_BASES = frozenset({"total_return", "price_return_only"})
VALID_CATEGORIES = frozenset(
    {
        "event_composition",
        "trend_following",
        "volatility_managed",
        "cross_sectional",
        "dip_buy",
        "custom",
    }
)
VALID_PRIMITIVES = frozenset(
    {
        "close_above_sma",
        "ema_cross",
        "tsmom",
        "donchian_breakout",
        "realized_vol",
        "atr",
        "drawdown_from_high",
        "rel_strength",
        "event_ref",
        "series_level",
        "series_percentile",
    }
)
VALID_COMPARE_OPS = frozenset({"gt", "ge", "lt", "le"})
VALID_COMBINE_OPS = frozenset({"and", "or", "not", "k_of_n"})
VALID_REGIME_MODES = frozenset({"signal", "vote_ladder"})
VALID_SIZING_MODES = frozenset(
    {"single_asset", "equal_weight", "inv_vol", "vol_target", "cov_vol_target", "atr_risk"}
)
VALID_STOP_MODES = frozenset({"none", "atr_trail", "fixed_dd_stop"})
VALID_REENTRY_POLICIES = frozenset({"signal_on_after_cooldown"})
VALID_FILL_CONVENTIONS = frozenset({"next_open", "next_close"})
VALID_CASH_YIELDS = frozenset({"US3M", "none"})
VALID_REBALANCE_CADENCES = frozenset({"daily", "weekly", "monthly"})


class StrategySpecError(ValueError):
    """Fail-closed validation error for declarative `strategy/1` specifications."""


@dataclass(frozen=True)
class EventExitRef:
    """Merkle-locked upstream exit event reference inside an `event_ref` primitive."""

    event_key: str
    event_version: str
    event_spec_hash: str
    events_version: str


@dataclass(frozen=True)
class PrimitiveNode:
    """Leaf signal node referencing one of the 9 closed pure-Python primitives."""

    kind: PrimitiveKind
    symbol: str = ""
    window: int | None = None
    fast: int | None = None
    slow: int | None = None
    lookback: int | None = None
    skip_days: int | None = None
    entry_n: int | None = None
    exit_n: int | None = None
    op: CompareOp | None = None
    threshold_pct: int | None = None
    pct_lookback: int | None = None
    pct_threshold: float | None = None
    benchmark: str | None = None
    event_key: str | None = None
    event_version: str | None = None
    event_spec_hash: str | None = None
    events_version: str | None = None
    hold_days: int | None = None
    exit_event_ref: EventExitRef | None = None
    series_key: str | None = None
    threshold: float | None = None


@dataclass(frozen=True)
class CombineNode:
    """Boolean combinator over closed signal trees (zero fittable real weights)."""

    op: CombineOp
    children: tuple[SignalNode, ...]
    k: int | None = None


SignalNode = PrimitiveNode | CombineNode


@dataclass(frozen=True)
class UniverseSpec:
    """Canonical sorted tradeable universe (`1 <= N <= 50`)."""

    symbols: tuple[str, ...]


@dataclass(frozen=True)
class RegimeSpec:
    """Sleeve-level regime signal or equal-weight vote ladder driving exposure."""

    mode: RegimeMode
    signal: SignalNode | None
    votes: tuple[SignalNode, ...]
    exposure_ladder: tuple[float, ...]


@dataclass(frozen=True)
class SelectionSpec:
    """Optional per-leg eligibility filter, `rel_strength` top-k ranking, and v3 rank buffer."""

    filter_signal: SignalNode | None = None
    rank_by_rel_strength_benchmark: str | None = None
    rank_window: int | None = None
    top_k: int | None = None
    exit_rank_buffer: int | None = None


@dataclass(frozen=True)
class HysteresisSpec:
    """Debounce, minimum holding period, and post-stop cooldown controls."""

    persist_days: int = 1
    min_hold_days: int = 0
    cooldown_days: int = 0


@dataclass(frozen=True)
class SizingSpec:
    """Position sizing mode and clip-cap constraint (`sum(w) <= exposure <= 1.0`)."""

    mode: SizingMode
    max_single_weight: float = 1.0
    vol_window: int | None = None
    target_vol_pct: int | None = None
    atr_window: int | None = None
    k_atr: float | None = None
    risk_budget_pct: float | None = None


@dataclass(frozen=True)
class StopsSpec:
    """Deterministic stop-loss policy (`atr_trail` per-leg or `fixed_dd_stop` sleeve-level)."""

    mode: StopMode = "none"
    atr_window: int | None = None
    k_atr: float | None = None
    dd_threshold_pct: int | None = None
    reentry_policy: ReentryPolicy = "signal_on_after_cooldown"


@dataclass(frozen=True)
class ExecutionSpec:
    """Execution timing, cash yield, linear friction, v2 rebalance controls, and v3 defense slot."""

    fill_convention: tr.FillConvention = "next_open"
    cash_yield: tr.CashYieldMode = "US3M"
    commission_bps: float = 1.0
    spread_bps: float = 2.0
    slippage_bps: float = 3.0
    rebalance_cadence: RebalanceCadence = "daily"
    rebalance_band: float = 0.0
    defensive_asset: str | None = None


@dataclass(frozen=True)
class RiskLimitsSpec:
    """Optional worst-case drawdown tolerance limit (`(0.05, 0.80]` fraction, default `0.25`)."""

    max_tolerable_dd_pct: float | None = None


@dataclass(frozen=True)
class StrategySpec:
    """Validated closed declarative `strategy/1`, `strategy/2`, or `strategy/3` specification."""

    schema_version: str
    name: str
    description: str
    category: StrategyCategory
    objective_enum: ObjectiveEnum
    return_basis: tr.ReturnBasis
    universe: UniverseSpec
    regime: RegimeSpec
    selection: SelectionSpec
    hysteresis: HysteresisSpec
    sizing: SizingSpec
    stops: StopsSpec
    execution: ExecutionSpec
    risk_limits: RiskLimitsSpec | None = None

    @property
    def exposure_is_discrete_ladder(self) -> bool:
        """True iff N == 1 and `single_asset` (enables Spell-Shuffle Null 2 in v3.3-p2b)."""
        return len(self.universe.symbols) == 1 and self.sizing.mode == "single_asset"

    def semantic_dict(self) -> dict[str, Any]:
        return semantic_spec_dict(self)

    def spec_hash(self) -> str:
        """Bare 64-char lowercase SHA-256 hex digest of canonical semantic fields."""
        return canonical_strategy_spec_hash(self)

    def max_lookback_sessions(self) -> int:
        return max_lookback_sessions(self)

    def warmup_sessions(self) -> int:
        return warmup_sessions(self)

    def effective_embargo_sessions(self) -> int:
        return effective_embargo_sessions(self)

    def max_tolerable_dd_frac(self) -> float:
        return resolve_max_tolerable_dd_frac(self)


@dataclass(frozen=True)
class EventOrthogonalityMeta:
    """Upstream event metadata supplied to check strategy/event collinearity."""

    event_key: str
    category: str
    hypothesis_family: str
    reading_roots: frozenset[str]


@dataclass(frozen=True)
class CollinearEventWarning:
    """Non-fatal collinearity diagnostic emitted for `and` / `or` signal trees."""

    code: Literal["collinear_event_warning"]
    message: str
    sources: tuple[str, ...]
    shared_roots: tuple[str, ...]


@dataclass(frozen=True)
class PerturbableParam:
    """One numeric spec parameter eligible for `±20%` plateau perturbation in v3.3-p2b."""

    path: str
    base_value: int | float
    minus_20_value: int | float
    plus_20_value: int | float


def resolve_max_tolerable_dd_frac(spec: StrategySpec) -> float:
    """Return resolved worst-case tolerable drawdown fraction in `(0.05, 0.80]` (default 0.25)."""
    if spec.risk_limits is not None and spec.risk_limits.max_tolerable_dd_pct is not None:
        return float(spec.risk_limits.max_tolerable_dd_pct)
    else:
        return DEFAULT_MAX_TOLERABLE_DD_FRAC


def engine_version_for_spec(spec: StrategySpec) -> str:
    """Return engine version for `spec.schema_version` (`strategy-v1.0`/`v2.0`/`v3.0`)."""
    if spec.schema_version == STRATEGY_SCHEMA_VERSION_V3:
        return STRATEGY_VERSION_V3
    elif spec.schema_version == STRATEGY_SCHEMA_VERSION_V2:
        return STRATEGY_VERSION_V2
    elif spec.schema_version == STRATEGY_SCHEMA_VERSION:
        return STRATEGY_VERSION
    else:
        raise StrategySpecError(f"spec.schema_version: unsupported {spec.schema_version!r}")


def format_sha256_prefixed(hex_digest: str) -> str:
    """Single formatting choke point adding `sha256:` prefix to a bare 64-hex digest."""
    cleaned = hex_digest.strip().lower()
    if not HEX64_RE.match(cleaned):
        raise StrategySpecError(f"invalid bare sha256 hex digest: {hex_digest!r}")
    else:
        return f"sha256:{cleaned}"


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in pairs:
        if key in out:
            raise StrategySpecError(f"duplicate_json_key: {key!r}")
        else:
            out[key] = val
    return out


def _reject_non_finite_constant(token: str) -> Any:
    raise StrategySpecError(f"non_finite_json_constant: {token!r}")


def _parse_finite_float(token: str) -> float:
    val = float(token)
    if not math.isfinite(val):
        raise StrategySpecError(f"non_finite_json_float: {token!r}")
    else:
        return val


def _check_allowed_keys(raw: Mapping[str, Any], allowed: frozenset[str], ctx: str) -> None:
    if not isinstance(raw, Mapping):
        raise StrategySpecError(f"{ctx}: expected JSON object")
    else:
        pass
    extra = sorted(set(raw.keys()) - allowed)
    if extra:
        raise StrategySpecError(f"{ctx}: unknown key(s): {', '.join(extra)}")
    else:
        pass


def _require_str(raw: Mapping[str, Any], key: str, ctx: str, *, allow_empty: bool = False) -> str:
    val = raw.get(key)
    if not isinstance(val, str):
        raise StrategySpecError(f"{ctx}.{key}: expected string")
    else:
        pass
    cleaned = val.strip()
    if not allow_empty and not cleaned:
        raise StrategySpecError(f"{ctx}.{key}: must be non-empty")
    else:
        return cleaned


def _require_int(
    raw: Mapping[str, Any],
    key: str,
    ctx: str,
    *,
    min_val: int,
    max_val: int,
) -> int:
    val = raw.get(key)
    if isinstance(val, bool) or not isinstance(val, int):
        raise StrategySpecError(f"{ctx}.{key}: expected integer (bool rejected)")
    else:
        pass
    if val < min_val or val > max_val:
        raise StrategySpecError(f"{ctx}.{key}: {val} out of bounds [{min_val}, {max_val}]")
    else:
        return int(val)


def _require_float(
    raw: Mapping[str, Any],
    key: str,
    ctx: str,
    *,
    min_val: float,
    max_val: float,
) -> float:
    val = raw.get(key)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise StrategySpecError(f"{ctx}.{key}: expected finite number (bool rejected)")
    else:
        pass
    try:
        fval = float(val)
    except (OverflowError, ValueError) as exc:
        raise StrategySpecError(f"{ctx}.{key}: numeric overflow or invalid float") from exc
    if not math.isfinite(fval):
        raise StrategySpecError(f"{ctx}.{key}: must be finite")
    else:
        pass
    if round(fval, MAX_FLOAT_DECIMALS) != fval:
        raise StrategySpecError(
            f"{ctx}.{key}: float {fval!r} exceeds {MAX_FLOAT_DECIMALS} decimal places"
        )
    else:
        pass
    if fval < min_val or fval > max_val:
        raise StrategySpecError(f"{ctx}.{key}: {fval} out of bounds [{min_val}, {max_val}]")
    else:
        return fval


def _require_grid_float(
    val: Any,
    ctx: str,
    *,
    steps_per_unit: int,
    min_val: float,
    max_val: float,
    decimals: int,
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise StrategySpecError(f"{ctx}: expected finite number (bool rejected)")
    else:
        pass
    try:
        fval = float(val)
    except (OverflowError, ValueError) as exc:
        raise StrategySpecError(f"{ctx}: numeric overflow or invalid float") from exc
    if not math.isfinite(fval):
        raise StrategySpecError(f"{ctx}: must be finite")
    else:
        pass
    if round(fval, MAX_FLOAT_DECIMALS) != fval:
        raise StrategySpecError(f"{ctx}: float {fval!r} exceeds {MAX_FLOAT_DECIMALS} decimals")
    else:
        pass
    if fval < min_val - 1e-12 or fval > max_val + 1e-12:
        raise StrategySpecError(f"{ctx}: {fval} out of bounds [{min_val}, {max_val}]")
    else:
        pass
    scaled = fval * steps_per_unit
    nearest = round(scaled)
    if abs(scaled - nearest) > 1e-9:
        step = 1.0 / steps_per_unit
        raise StrategySpecError(f"{ctx}: {fval} must lie on coarse {step:g} grid")
    else:
        return round(nearest / steps_per_unit, decimals)


def _validate_symbol(raw_sym: Any, ctx: str, *, allow_leg_placeholder: bool = False) -> str:
    if not isinstance(raw_sym, str):
        raise StrategySpecError(f"{ctx}: expected symbol string")
    else:
        pass
    cleaned = raw_sym.strip()
    if allow_leg_placeholder and cleaned == "$leg":
        return "$leg"
    else:
        pass
    upper = cleaned.upper()
    if not SYMBOL_RE.match(upper):
        raise StrategySpecError(f"{ctx}: invalid symbol {raw_sym!r}")
    else:
        return upper


def _validate_bare_sha256(raw_hash: Any, ctx: str) -> str:
    if not isinstance(raw_hash, str):
        raise StrategySpecError(f"{ctx}: expected sha256 string")
    else:
        pass
    cleaned = raw_hash.strip().lower()
    if cleaned.startswith("sha256:"):
        cleaned = cleaned[len("sha256:") :]
    else:
        pass
    if not HEX64_RE.match(cleaned):
        raise StrategySpecError(f"{ctx}: expected 64-hex sha256 digest, got {raw_hash!r}")
    else:
        return cleaned


def _validate_display_text(text: str, field_name: str) -> str:
    if LOCAL_PATH_RE.search(text):
        raise StrategySpecError(
            f"{field_name}: local filesystem path forbidden in open-source spec"
        )
    else:
        pass
    for word in ev.FORBIDDEN_PROMPT_WORDS:
        if word in text:
            raise StrategySpecError(f"{field_name}: forbidden trading word {word!r}")
        else:
            pass
    m_en = FORBIDDEN_ENGLISH_RE.search(text)
    if m_en is not None:
        raise StrategySpecError(f"{field_name}: forbidden trading/account term {m_en.group(0)!r}")
    else:
        return text


def _parse_event_exit_ref(raw: Any, ctx: str) -> EventExitRef:
    _check_allowed_keys(
        raw,
        frozenset({"event_key", "event_version", "event_spec_hash", "events_version"}),
        ctx,
    )
    ek = _require_str(raw, "event_key", ctx).lower()
    if not EVENT_KEY_RE.match(ek):
        raise StrategySpecError(f"{ctx}.event_key: invalid event key {ek!r}")
    else:
        pass
    return EventExitRef(
        event_key=ek,
        event_version=_require_str(raw, "event_version", ctx),
        event_spec_hash=_validate_bare_sha256(raw.get("event_spec_hash"), f"{ctx}.event_spec_hash"),
        events_version=_require_str(raw, "events_version", ctx),
    )


def _parse_primitive_node(
    raw: Mapping[str, Any],
    ctx: str,
    *,
    allow_leg: bool,
    single_symbol: str | None,
    schema_version: str = STRATEGY_SCHEMA_VERSION,
) -> PrimitiveNode:
    kind_raw = raw.get("kind")
    if not isinstance(kind_raw, str) or kind_raw not in VALID_PRIMITIVES:
        raise StrategySpecError(f"{ctx}.kind: invalid primitive {kind_raw!r}")
    else:
        kind: PrimitiveKind = kind_raw  # type: ignore[assignment]

    def _resolve_sym(field_val: Any) -> str:
        sym = _validate_symbol(
            field_val,
            f"{ctx}.symbol",
            allow_leg_placeholder=True,
        )
        if sym == "$leg":
            if not allow_leg:
                if single_symbol is not None:
                    return single_symbol
                else:
                    raise StrategySpecError(
                        f"{ctx}.symbol: '$leg' is forbidden in multi-asset regime signals"
                    )
            else:
                return "$leg"
        else:
            return sym

    if kind == "close_above_sma":
        _check_allowed_keys(raw, frozenset({"type", "kind", "symbol", "window"}), ctx)
        return PrimitiveNode(
            kind=kind,
            symbol=_resolve_sym(raw.get("symbol")),
            window=_require_int(raw, "window", ctx, min_val=MIN_WINDOW, max_val=MAX_WINDOW),
        )
    elif kind == "ema_cross":
        _check_allowed_keys(raw, frozenset({"type", "kind", "symbol", "fast", "slow"}), ctx)
        fast = _require_int(raw, "fast", ctx, min_val=MIN_WINDOW, max_val=MAX_WINDOW)
        slow = _require_int(raw, "slow", ctx, min_val=MIN_WINDOW, max_val=MAX_WINDOW)
        if fast >= slow:
            raise StrategySpecError(f"{ctx}: ema_cross requires fast ({fast}) < slow ({slow})")
        else:
            return PrimitiveNode(
                kind=kind,
                symbol=_resolve_sym(raw.get("symbol")),
                fast=fast,
                slow=slow,
            )
    elif kind == "tsmom":
        _check_allowed_keys(
            raw, frozenset({"type", "kind", "symbol", "lookback", "skip_days"}), ctx
        )
        lookback = _require_int(raw, "lookback", ctx, min_val=MIN_WINDOW, max_val=MAX_WINDOW)
        skip_days = (
            _require_int(raw, "skip_days", ctx, min_val=0, max_val=lookback - 1)
            if "skip_days" in raw and raw["skip_days"] is not None
            else 0
        )
        return PrimitiveNode(
            kind=kind,
            symbol=_resolve_sym(raw.get("symbol")),
            lookback=lookback,
            skip_days=skip_days,
        )
    elif kind == "donchian_breakout":
        _check_allowed_keys(raw, frozenset({"type", "kind", "symbol", "entry_n", "exit_n"}), ctx)
        entry_n = _require_int(raw, "entry_n", ctx, min_val=MIN_WINDOW, max_val=MAX_WINDOW)
        exit_n = _require_int(raw, "exit_n", ctx, min_val=MIN_WINDOW, max_val=entry_n)
        return PrimitiveNode(
            kind=kind,
            symbol=_resolve_sym(raw.get("symbol")),
            entry_n=entry_n,
            exit_n=exit_n,
        )
    elif kind == "realized_vol":
        _check_allowed_keys(
            raw,
            frozenset(
                {
                    "type",
                    "kind",
                    "symbol",
                    "window",
                    "op",
                    "threshold_pct",
                    "pct_lookback",
                    "pct_threshold",
                }
            ),
            ctx,
        )
        window = _require_int(raw, "window", ctx, min_val=MIN_WINDOW, max_val=MAX_WINDOW)
        op_raw = raw.get("op")
        if not isinstance(op_raw, str) or op_raw not in VALID_COMPARE_OPS:
            raise StrategySpecError(f"{ctx}.op: invalid compare op {op_raw!r}")
        else:
            op: CompareOp = op_raw  # type: ignore[assignment]
        has_fixed = raw.get("threshold_pct") is not None
        has_pct = raw.get("pct_lookback") is not None or raw.get("pct_threshold") is not None
        if has_fixed == has_pct:
            raise StrategySpecError(
                f"{ctx}: realized_vol requires exactly one of threshold_pct OR "
                f"(pct_lookback, pct_threshold)"
            )
        else:
            pass
        if has_fixed:
            thr = _require_int(raw, "threshold_pct", ctx, min_val=5, max_val=100)
            return PrimitiveNode(
                kind=kind,
                symbol=_resolve_sym(raw.get("symbol")),
                window=window,
                op=op,
                threshold_pct=thr,
            )
        else:
            plb = _require_int(
                raw, "pct_lookback", ctx, min_val=MIN_PCT_LOOKBACK, max_val=MAX_WINDOW
            )
            pthr = _require_grid_float(
                raw.get("pct_threshold"),
                f"{ctx}.pct_threshold",
                steps_per_unit=EXPOSURE_GRID_STEPS,
                min_val=0.05,
                max_val=0.95,
                decimals=2,
            )
            return PrimitiveNode(
                kind=kind,
                symbol=_resolve_sym(raw.get("symbol")),
                window=window,
                op=op,
                pct_lookback=plb,
                pct_threshold=pthr,
            )
    elif kind == "atr":
        _check_allowed_keys(
            raw, frozenset({"type", "kind", "symbol", "window", "op", "threshold_pct"}), ctx
        )
        window = _require_int(raw, "window", ctx, min_val=MIN_WINDOW, max_val=MAX_WINDOW)
        op_raw = raw.get("op")
        if not isinstance(op_raw, str) or op_raw not in VALID_COMPARE_OPS:
            raise StrategySpecError(f"{ctx}.op: invalid compare op {op_raw!r}")
        else:
            op = op_raw  # type: ignore[assignment]
        thr = _require_int(raw, "threshold_pct", ctx, min_val=1, max_val=30)
        return PrimitiveNode(
            kind=kind,
            symbol=_resolve_sym(raw.get("symbol")),
            window=window,
            op=op,
            threshold_pct=thr,
        )
    elif kind == "drawdown_from_high":
        _check_allowed_keys(
            raw, frozenset({"type", "kind", "symbol", "window", "op", "threshold_pct"}), ctx
        )
        window = _require_int(raw, "window", ctx, min_val=MIN_WINDOW, max_val=MAX_WINDOW)
        op_raw = raw.get("op", "le")
        if not isinstance(op_raw, str) or op_raw not in VALID_COMPARE_OPS:
            raise StrategySpecError(f"{ctx}.op: invalid compare op {op_raw!r}")
        else:
            op = op_raw  # type: ignore[assignment]
        thr = _require_int(raw, "threshold_pct", ctx, min_val=-80, max_val=-1)
        return PrimitiveNode(
            kind=kind,
            symbol=_resolve_sym(raw.get("symbol")),
            window=window,
            op=op,
            threshold_pct=thr,
        )
    elif kind == "rel_strength":
        _check_allowed_keys(raw, frozenset({"type", "kind", "symbol", "benchmark", "window"}), ctx)
        window = _require_int(raw, "window", ctx, min_val=MIN_WINDOW, max_val=MAX_WINDOW)
        bench = _validate_symbol(raw.get("benchmark"), f"{ctx}.benchmark")
        sym = _resolve_sym(raw.get("symbol"))
        if sym == bench:
            raise StrategySpecError(f"{ctx}: rel_strength symbol and benchmark must differ")
        else:
            return PrimitiveNode(
                kind=kind,
                symbol=sym,
                benchmark=bench,
                window=window,
            )
    elif kind in {"series_level", "series_percentile"}:
        if schema_version != STRATEGY_SCHEMA_VERSION_V3:
            raise StrategySpecError(f"{ctx}.kind: {kind!r} requires schema_version='strategy/3'")
        else:
            pass
        sk_raw = _require_str(raw, "series_key", ctx).upper()
        inelig = ev.is_series_ineligible(sk_raw)
        if inelig is not None:
            raise StrategySpecError(
                f"{ctx}.series_key: ineligible macro series {sk_raw!r}: {inelig}"
            )
        else:
            pass
        if sk_raw not in ELIGIBLE_MACRO_SERIES_KEYS:
            raise StrategySpecError(
                f"{ctx}.series_key: unsupported macro series {sk_raw!r} "
                f"(not in eligible causal allowlist)"
            )
        else:
            pass
        op_raw = raw.get("op")
        if not isinstance(op_raw, str) or op_raw not in VALID_COMPARE_OPS:
            raise StrategySpecError(f"{ctx}.op: invalid compare op {op_raw!r}")
        else:
            op = op_raw  # type: ignore[assignment]
        if kind == "series_level":
            _check_allowed_keys(
                raw,
                frozenset({"type", "kind", "series_key", "op", "threshold"}),
                ctx,
            )
            thr_val = _require_float(
                raw,
                "threshold",
                ctx,
                min_val=MIN_SERIES_THRESHOLD,
                max_val=MAX_SERIES_THRESHOLD,
            )
            if round(thr_val, MAX_SERIES_THRESHOLD_DECIMALS) != thr_val:
                raise StrategySpecError(
                    f"{ctx}.threshold: float {thr_val!r} exceeds "
                    f"{MAX_SERIES_THRESHOLD_DECIMALS} decimal places"
                )
            else:
                pass
            if thr_val == 0.0:
                thr_val = 0.0
            else:
                pass
            return PrimitiveNode(
                kind="series_level",
                series_key=sk_raw,
                op=op,
                threshold=thr_val,
            )
        else:
            _check_allowed_keys(
                raw,
                frozenset({"type", "kind", "series_key", "op", "pct_lookback", "pct_threshold"}),
                ctx,
            )
            plb = _require_int(
                raw, "pct_lookback", ctx, min_val=MIN_PCT_LOOKBACK, max_val=MAX_WINDOW
            )
            pthr = _require_grid_float(
                raw.get("pct_threshold"),
                f"{ctx}.pct_threshold",
                steps_per_unit=EXPOSURE_GRID_STEPS,
                min_val=0.05,
                max_val=0.95,
                decimals=2,
            )
            return PrimitiveNode(
                kind="series_percentile",
                series_key=sk_raw,
                op=op,
                pct_lookback=plb,
                pct_threshold=pthr,
            )
    else:
        _check_allowed_keys(
            raw,
            frozenset(
                {
                    "type",
                    "kind",
                    "event_key",
                    "event_version",
                    "event_spec_hash",
                    "events_version",
                    "hold_days",
                    "exit_event_ref",
                }
            ),
            ctx,
        )
        ek = _require_str(raw, "event_key", ctx).lower()
        if not EVENT_KEY_RE.match(ek):
            raise StrategySpecError(f"{ctx}.event_key: invalid event key {ek!r}")
        else:
            pass
        exit_raw = raw.get("exit_event_ref")
        exit_ref = (
            _parse_event_exit_ref(exit_raw, f"{ctx}.exit_event_ref")
            if exit_raw is not None
            else None
        )
        if exit_ref is not None and exit_ref.event_key == ek:
            raise StrategySpecError(f"{ctx}.exit_event_ref: cannot match entry event_key {ek!r}")
        else:
            pass
        return PrimitiveNode(
            kind="event_ref",
            event_key=ek,
            event_version=_require_str(raw, "event_version", ctx),
            event_spec_hash=_validate_bare_sha256(
                raw.get("event_spec_hash"), f"{ctx}.event_spec_hash"
            ),
            events_version=_require_str(raw, "events_version", ctx),
            hold_days=_require_int(raw, "hold_days", ctx, min_val=1, max_val=MAX_EVENT_HOLD_DAYS),
            exit_event_ref=exit_ref,
        )


def _parse_signal_node(
    raw: Any,
    ctx: str,
    *,
    allow_leg: bool,
    single_symbol: str | None,
    depth: int,
    counter: list[int],
    schema_version: str = STRATEGY_SCHEMA_VERSION,
) -> SignalNode:
    if not isinstance(raw, Mapping):
        raise StrategySpecError(f"{ctx}: expected signal node object")
    else:
        pass
    if depth > MAX_TREE_DEPTH:
        raise StrategySpecError(f"{ctx}: signal tree depth exceeds {MAX_TREE_DEPTH}")
    else:
        pass
    counter[0] += 1
    if counter[0] > MAX_TREE_NODES:
        raise StrategySpecError(f"{ctx}: signal tree node count exceeds {MAX_TREE_NODES}")
    else:
        pass

    node_type = raw.get("type")
    if node_type == "primitive":
        return _parse_primitive_node(
            raw,
            ctx,
            allow_leg=allow_leg,
            single_symbol=single_symbol,
            schema_version=schema_version,
        )
    elif node_type == "combine":
        _check_allowed_keys(raw, frozenset({"type", "op", "children", "k"}), ctx)
        op_raw = raw.get("op")
        if not isinstance(op_raw, str) or op_raw not in VALID_COMBINE_OPS:
            raise StrategySpecError(f"{ctx}.op: invalid combine op {op_raw!r}")
        else:
            op: CombineOp = op_raw  # type: ignore[assignment]
        raw_children = raw.get("children")
        if not isinstance(raw_children, Sequence) or isinstance(raw_children, (str, bytes)):
            raise StrategySpecError(f"{ctx}.children: expected list of signal nodes")
        else:
            pass
        children = tuple(
            _parse_signal_node(
                c,
                f"{ctx}.children[{i}]",
                allow_leg=allow_leg,
                single_symbol=single_symbol,
                depth=depth + 1,
                counter=counter,
                schema_version=schema_version,
            )
            for i, c in enumerate(raw_children)
        )
        if op == "not":
            if len(children) != 1:
                raise StrategySpecError(f"{ctx}: 'not' combinator requires exactly 1 child")
            else:
                pass
            if raw.get("k") is not None:
                raise StrategySpecError(f"{ctx}.k: forbidden on 'not' combinator")
            else:
                return CombineNode(op=op, children=children, k=None)
        elif op == "k_of_n":
            if len(children) < 2:
                raise StrategySpecError(f"{ctx}: 'k_of_n' requires at least 2 children")
            else:
                pass
            k_val = _require_int(raw, "k", ctx, min_val=1, max_val=len(children))
            return CombineNode(op=op, children=children, k=k_val)
        else:
            if len(children) < 2:
                raise StrategySpecError(f"{ctx}: {op!r} requires at least 2 children")
            else:
                pass
            if raw.get("k") is not None:
                raise StrategySpecError(f"{ctx}.k: forbidden on {op!r} combinator")
            else:
                return CombineNode(op=op, children=children, k=None)
    else:
        raise StrategySpecError(f"{ctx}.type: expected 'primitive' or 'combine', got {node_type!r}")


def _collect_primitives(node: SignalNode | None) -> list[PrimitiveNode]:
    if node is None:
        return []
    elif isinstance(node, PrimitiveNode):
        return [node]
    else:
        out: list[PrimitiveNode] = []
        for child in node.children:
            out.extend(_collect_primitives(child))
        return out


def parse_strategy_spec(raw: Mapping[str, Any]) -> StrategySpec:
    """Parse and strictly validate a declarative `strategy/1` dictionary (fail-closed)."""
    _check_allowed_keys(
        raw,
        frozenset(
            {
                "schema_version",
                "name",
                "description",
                "category",
                "objective_enum",
                "return_basis",
                "universe",
                "regime",
                "selection",
                "hysteresis",
                "sizing",
                "stops",
                "execution",
                "risk_limits",
            }
        ),
        "spec",
    )
    schema_version = _require_str(raw, "schema_version", "spec")
    if schema_version not in VALID_STRATEGY_SCHEMA_VERSIONS:
        raise StrategySpecError(
            f"spec.schema_version: expected one of {sorted(VALID_STRATEGY_SCHEMA_VERSIONS)!r}, "
            f"got {schema_version!r}"
        )
    else:
        pass

    name = _validate_display_text(_require_str(raw, "name", "spec"), "spec.name")
    description = _validate_display_text(
        _require_str(raw, "description", "spec", allow_empty=True)
        if "description" in raw and raw["description"] is not None
        else "",
        "spec.description",
    )
    cat_raw = raw.get("category", "custom")
    if not isinstance(cat_raw, str) or cat_raw not in VALID_CATEGORIES:
        raise StrategySpecError(f"spec.category: invalid category {cat_raw!r}")
    else:
        category: StrategyCategory = cat_raw  # type: ignore[assignment]

    obj_raw = raw.get("objective_enum")
    if not isinstance(obj_raw, str) or obj_raw not in VALID_OBJECTIVES:
        raise StrategySpecError(f"spec.objective_enum: invalid objective {obj_raw!r}")
    else:
        objective_enum: ObjectiveEnum = obj_raw  # type: ignore[assignment]

    rb_raw = raw.get("return_basis")
    if not isinstance(rb_raw, str) or rb_raw not in VALID_RETURN_BASES:
        raise StrategySpecError(f"spec.return_basis: invalid return_basis {rb_raw!r}")
    else:
        return_basis: tr.ReturnBasis = rb_raw  # type: ignore[assignment]

    # Universe
    raw_u = raw.get("universe")
    _check_allowed_keys(raw_u, frozenset({"symbols"}), "spec.universe")  # type: ignore[arg-type]
    raw_syms = raw_u.get("symbols")  # type: ignore[union-attr]
    if not isinstance(raw_syms, Sequence) or isinstance(raw_syms, (str, bytes)):
        raise StrategySpecError("spec.universe.symbols: expected non-empty list of tickers")
    else:
        pass
    parsed_syms = [
        _validate_symbol(s, f"spec.universe.symbols[{i}]") for i, s in enumerate(raw_syms)
    ]
    if not parsed_syms or len(parsed_syms) > MAX_UNIVERSE_SYMBOLS:
        raise StrategySpecError(
            f"spec.universe.symbols: count {len(parsed_syms)} out of bounds "
            f"[1, {MAX_UNIVERSE_SYMBOLS}]"
        )
    else:
        pass
    if len(set(parsed_syms)) != len(parsed_syms):
        raise StrategySpecError("spec.universe.symbols: duplicate symbols forbidden")
    else:
        pass
    universe = UniverseSpec(symbols=tuple(sorted(parsed_syms)))
    single_sym = universe.symbols[0] if len(universe.symbols) == 1 else None

    # Regime
    raw_reg = raw.get("regime")
    _check_allowed_keys(
        raw_reg,  # type: ignore[arg-type]
        frozenset({"mode", "signal", "votes", "exposure_ladder"}),
        "spec.regime",
    )
    reg_mode_raw = raw_reg.get("mode", "signal")  # type: ignore[union-attr]
    if not isinstance(reg_mode_raw, str) or reg_mode_raw not in VALID_REGIME_MODES:
        raise StrategySpecError(f"spec.regime.mode: invalid mode {reg_mode_raw!r}")
    else:
        reg_mode: RegimeMode = reg_mode_raw  # type: ignore[assignment]

    raw_ladder = raw_reg.get("exposure_ladder")  # type: ignore[union-attr]
    if not isinstance(raw_ladder, Sequence) or isinstance(raw_ladder, (str, bytes)):
        raise StrategySpecError("spec.regime.exposure_ladder: expected list of numbers")
    else:
        pass
    ladder = tuple(
        _require_grid_float(
            v,
            f"spec.regime.exposure_ladder[{i}]",
            steps_per_unit=EXPOSURE_GRID_STEPS,
            min_val=0.0,
            max_val=1.0,
            decimals=2,
        )
        for i, v in enumerate(raw_ladder)
    )
    if len(set(ladder)) < 2:
        raise StrategySpecError(
            "spec.regime.exposure_ladder: must contain at least 2 distinct exposure levels"
        )
    else:
        pass

    reg_counter = [0]
    if reg_mode == "signal":
        if raw_reg.get("votes") not in (None, [], ()):  # type: ignore[union-attr]
            raise StrategySpecError("spec.regime.votes: forbidden when mode == 'signal'")
        else:
            pass
        reg_sig = _parse_signal_node(
            raw_reg.get("signal"),  # type: ignore[union-attr]
            "spec.regime.signal",
            allow_leg=False,
            single_symbol=single_sym,
            depth=1,
            counter=reg_counter,
            schema_version=schema_version,
        )
        if len(ladder) != 2:
            raise StrategySpecError(
                f"spec.regime.exposure_ladder: mode 'signal' requires length 2, got {len(ladder)}"
            )
        else:
            pass
        regime = RegimeSpec(mode="signal", signal=reg_sig, votes=(), exposure_ladder=ladder)
    else:
        if raw_reg.get("signal") is not None:  # type: ignore[union-attr]
            raise StrategySpecError("spec.regime.signal: forbidden when mode == 'vote_ladder'")
        else:
            pass
        raw_votes = raw_reg.get("votes")  # type: ignore[union-attr]
        if not isinstance(raw_votes, Sequence) or isinstance(raw_votes, (str, bytes)):
            raise StrategySpecError("spec.regime.votes: expected list of signal nodes")
        else:
            pass
        if len(raw_votes) < 2:
            raise StrategySpecError("spec.regime.votes: mode 'vote_ladder' requires >= 2 votes")
        else:
            pass
        votes = tuple(
            _parse_signal_node(
                v,
                f"spec.regime.votes[{i}]",
                allow_leg=False,
                single_symbol=single_sym,
                depth=1,
                counter=reg_counter,
                schema_version=schema_version,
            )
            for i, v in enumerate(raw_votes)
        )
        if len(ladder) != len(votes) + 1:
            raise StrategySpecError(
                f"spec.regime.exposure_ladder: mode 'vote_ladder' with {len(votes)} votes "
                f"requires ladder length {len(votes) + 1}, got {len(ladder)}"
            )
        else:
            pass
        regime = RegimeSpec(mode="vote_ladder", signal=None, votes=votes, exposure_ladder=ladder)

    # Selection (optional)
    raw_sel = raw.get("selection")
    if raw_sel is None:
        selection = SelectionSpec()
    else:
        if not isinstance(raw_sel, Mapping):
            raise StrategySpecError("spec.selection: expected JSON object")
        else:
            pass
        if schema_version != STRATEGY_SCHEMA_VERSION_V3:
            if "exit_rank_buffer" in raw_sel:
                raise StrategySpecError(
                    "spec.selection.exit_rank_buffer: requires schema_version='strategy/3'"
                )
            else:
                pass
            allowed_sel_keys = frozenset(
                {"filter_signal", "rank_by_rel_strength_benchmark", "rank_window", "top_k"}
            )
        else:
            allowed_sel_keys = frozenset(
                {
                    "filter_signal",
                    "rank_by_rel_strength_benchmark",
                    "rank_window",
                    "top_k",
                    "exit_rank_buffer",
                }
            )
        _check_allowed_keys(raw_sel, allowed_sel_keys, "spec.selection")
        sel_counter = [0]
        raw_filter = raw_sel.get("filter_signal")
        filter_sig = (
            _parse_signal_node(
                raw_filter,
                "spec.selection.filter_signal",
                allow_leg=True,
                single_symbol=single_sym,
                depth=1,
                counter=sel_counter,
                schema_version=schema_version,
            )
            if raw_filter is not None
            else None
        )
        raw_top_k = raw_sel.get("top_k")
        raw_bench = raw_sel.get("rank_by_rel_strength_benchmark")
        raw_rwin = raw_sel.get("rank_window")
        raw_buf = raw_sel.get("exit_rank_buffer")
        rank_fields = (raw_top_k is not None, raw_bench is not None, raw_rwin is not None)
        if any(rank_fields) and not all(rank_fields):
            raise StrategySpecError(
                "spec.selection: top_k, rank_by_rel_strength_benchmark, and rank_window "
                "must all be provided together"
            )
        else:
            pass
        if raw_buf is not None and not all(rank_fields):
            raise StrategySpecError(
                "spec.selection.exit_rank_buffer: requires top_k ranking to be configured"
            )
        else:
            pass
        if all(rank_fields):
            top_k = _require_int(
                raw_sel, "top_k", "spec.selection", min_val=1, max_val=len(universe.symbols)
            )
            if top_k not in VALID_TOP_K:
                raise StrategySpecError(
                    f"spec.selection.top_k: {top_k} not in closed set {sorted(VALID_TOP_K)}"
                )
            else:
                pass
            rank_bench = _validate_symbol(
                raw_bench, "spec.selection.rank_by_rel_strength_benchmark"
            )
            rank_window = _require_int(
                raw_sel, "rank_window", "spec.selection", min_val=MIN_WINDOW, max_val=MAX_WINDOW
            )
            exit_rank_buffer = (
                _require_int(
                    raw_sel,
                    "exit_rank_buffer",
                    "spec.selection",
                    min_val=MIN_EXIT_RANK_BUFFER,
                    max_val=MAX_EXIT_RANK_BUFFER,
                )
                if raw_buf is not None
                else None
            )
            selection = SelectionSpec(
                filter_signal=filter_sig,
                rank_by_rel_strength_benchmark=rank_bench,
                rank_window=rank_window,
                top_k=top_k,
                exit_rank_buffer=exit_rank_buffer,
            )
        else:
            selection = SelectionSpec(filter_signal=filter_sig)

    # Enforce global <= 2 event_ref cap across entire spec
    all_prims: list[PrimitiveNode] = []
    all_prims.extend(_collect_primitives(regime.signal))
    for vnode in regime.votes:
        all_prims.extend(_collect_primitives(vnode))
    all_prims.extend(_collect_primitives(selection.filter_signal))
    event_refs = [p for p in all_prims if p.kind == "event_ref"]
    if len(event_refs) > MAX_EVENT_REFS:
        raise StrategySpecError(
            f"spec: at most {MAX_EVENT_REFS} event_ref nodes allowed, got {len(event_refs)}"
        )
    else:
        pass
    distinct_ev_keys: set[str] = set()
    for er in event_refs:
        if er.event_key is not None:
            distinct_ev_keys.add(er.event_key)
        else:
            pass
        if er.exit_event_ref is not None:
            distinct_ev_keys.add(er.exit_event_ref.event_key)
        else:
            pass
    if len(distinct_ev_keys) > MAX_EVENT_REFS:
        raise StrategySpecError(
            f"spec: at most {MAX_EVENT_REFS} distinct referenced events (entry+exit) allowed, "
            f"got {len(distinct_ev_keys)}"
        )
    else:
        pass

    # Hysteresis (optional)
    raw_hyst = raw.get("hysteresis")
    if raw_hyst is None:
        hysteresis = HysteresisSpec()
    else:
        _check_allowed_keys(
            raw_hyst,
            frozenset({"persist_days", "min_hold_days", "cooldown_days"}),
            "spec.hysteresis",
        )
        persist_days = (
            _require_int(
                raw_hyst,
                "persist_days",
                "spec.hysteresis",
                min_val=MIN_PERSIST_DAYS,
                max_val=MAX_PERSIST_DAYS,
            )
            if "persist_days" in raw_hyst and raw_hyst["persist_days"] is not None
            else 1
        )
        min_hold_days = (
            _require_int(
                raw_hyst,
                "min_hold_days",
                "spec.hysteresis",
                min_val=0,
                max_val=MAX_HOLD_OR_COOLDOWN_DAYS,
            )
            if "min_hold_days" in raw_hyst and raw_hyst["min_hold_days"] is not None
            else 0
        )
        cooldown_days = (
            _require_int(
                raw_hyst,
                "cooldown_days",
                "spec.hysteresis",
                min_val=0,
                max_val=MAX_HOLD_OR_COOLDOWN_DAYS,
            )
            if "cooldown_days" in raw_hyst and raw_hyst["cooldown_days"] is not None
            else 0
        )
        hysteresis = HysteresisSpec(
            persist_days=persist_days,
            min_hold_days=min_hold_days,
            cooldown_days=cooldown_days,
        )

    # Sizing
    raw_sz = raw.get("sizing")
    _check_allowed_keys(
        raw_sz,  # type: ignore[arg-type]
        frozenset(
            {
                "mode",
                "max_single_weight",
                "vol_window",
                "target_vol_pct",
                "atr_window",
                "k_atr",
                "risk_budget_pct",
            }
        ),
        "spec.sizing",
    )
    sz_mode_raw = raw_sz.get("mode")  # type: ignore[union-attr]
    if not isinstance(sz_mode_raw, str) or sz_mode_raw not in VALID_SIZING_MODES:
        raise StrategySpecError(f"spec.sizing.mode: invalid mode {sz_mode_raw!r}")
    else:
        sz_mode: SizingMode = sz_mode_raw  # type: ignore[assignment]
    if sz_mode == "single_asset" and len(universe.symbols) != 1:
        raise StrategySpecError("spec.sizing.mode: 'single_asset' requires exactly 1 symbol")
    else:
        pass
    max_sw = (
        _require_grid_float(
            raw_sz.get("max_single_weight"),  # type: ignore[union-attr]
            "spec.sizing.max_single_weight",
            steps_per_unit=EXPOSURE_GRID_STEPS,
            min_val=0.05,
            max_val=1.0,
            decimals=2,
        )
        if "max_single_weight" in raw_sz and raw_sz["max_single_weight"] is not None  # type: ignore[operator,index]
        else 1.0
    )

    vol_window: int | None = None
    target_vol_pct: int | None = None
    sz_atr_window: int | None = None
    sz_k_atr: float | None = None
    risk_budget_pct: float | None = None

    if sz_mode in {"single_asset", "equal_weight"}:
        for unused in ("vol_window", "target_vol_pct", "atr_window", "k_atr", "risk_budget_pct"):
            if raw_sz.get(unused) is not None:  # type: ignore[union-attr]
                raise StrategySpecError(f"spec.sizing.{unused}: forbidden for mode {sz_mode!r}")
            else:
                pass
    elif sz_mode == "inv_vol":
        for unused in ("target_vol_pct", "atr_window", "k_atr", "risk_budget_pct"):
            if raw_sz.get(unused) is not None:  # type: ignore[union-attr]
                raise StrategySpecError(f"spec.sizing.{unused}: forbidden for mode 'inv_vol'")
            else:
                pass
        vol_window = _require_int(
            raw_sz,
            "vol_window",
            "spec.sizing",
            min_val=MIN_WINDOW,
            max_val=MAX_WINDOW,  # type: ignore[arg-type]
        )
    elif sz_mode == "vol_target":
        for unused in ("atr_window", "k_atr", "risk_budget_pct"):
            if raw_sz.get(unused) is not None:  # type: ignore[union-attr]
                raise StrategySpecError(f"spec.sizing.{unused}: forbidden for mode 'vol_target'")
            else:
                pass
        vol_window = _require_int(
            raw_sz,
            "vol_window",
            "spec.sizing",
            min_val=MIN_WINDOW,
            max_val=MAX_WINDOW,  # type: ignore[arg-type]
        )
        target_vol_pct = _require_int(
            raw_sz,
            "target_vol_pct",
            "spec.sizing",
            min_val=2,
            max_val=60,  # type: ignore[arg-type]
        )
    elif sz_mode == "cov_vol_target":
        if schema_version == STRATEGY_SCHEMA_VERSION:
            raise StrategySpecError(
                "spec.sizing.mode: 'cov_vol_target' requires schema_version='strategy/2'"
            )
        else:
            pass
        for unused in ("atr_window", "k_atr", "risk_budget_pct"):
            if raw_sz.get(unused) is not None:  # type: ignore[union-attr]
                raise StrategySpecError(
                    f"spec.sizing.{unused}: forbidden for mode 'cov_vol_target'"
                )
            else:
                pass
        vol_window = _require_int(
            raw_sz,
            "vol_window",
            "spec.sizing",
            min_val=MIN_COV_VOL_WINDOW,
            max_val=MAX_WINDOW,  # type: ignore[arg-type]
        )
        target_vol_pct = _require_int(
            raw_sz,
            "target_vol_pct",
            "spec.sizing",
            min_val=2,
            max_val=60,  # type: ignore[arg-type]
        )
    else:
        for unused in ("vol_window", "target_vol_pct"):
            if raw_sz.get(unused) is not None:  # type: ignore[union-attr]
                raise StrategySpecError(f"spec.sizing.{unused}: forbidden for mode 'atr_risk'")
            else:
                pass
        sz_atr_window = _require_int(
            raw_sz,
            "atr_window",
            "spec.sizing",
            min_val=MIN_WINDOW,
            max_val=MAX_WINDOW,  # type: ignore[arg-type]
        )
        k_val = _require_float(raw_sz, "k_atr", "spec.sizing", min_val=1.5, max_val=4.0)  # type: ignore[arg-type]
        if k_val not in VALID_K_ATR:
            raise StrategySpecError(
                f"spec.sizing.k_atr: {k_val} not in closed grid {sorted(VALID_K_ATR)}"
            )
        else:
            sz_k_atr = k_val
        risk_budget_pct = _require_grid_float(
            raw_sz.get("risk_budget_pct"),  # type: ignore[union-attr]
            "spec.sizing.risk_budget_pct",
            steps_per_unit=RISK_BUDGET_STEPS,
            min_val=0.25,
            max_val=10.0,
            decimals=2,
        )

    sizing = SizingSpec(
        mode=sz_mode,
        max_single_weight=max_sw,
        vol_window=vol_window,
        target_vol_pct=target_vol_pct,
        atr_window=sz_atr_window,
        k_atr=sz_k_atr,
        risk_budget_pct=risk_budget_pct,
    )

    # Stops (optional)
    raw_st = raw.get("stops")
    if raw_st is None:
        stops = StopsSpec()
    else:
        _check_allowed_keys(
            raw_st,
            frozenset({"mode", "atr_window", "k_atr", "dd_threshold_pct", "reentry_policy"}),
            "spec.stops",
        )
        st_mode_raw = raw_st.get("mode", "none")
        if not isinstance(st_mode_raw, str) or st_mode_raw not in VALID_STOP_MODES:
            raise StrategySpecError(f"spec.stops.mode: invalid stop mode {st_mode_raw!r}")
        else:
            st_mode: StopMode = st_mode_raw  # type: ignore[assignment]
        reentry_raw = raw_st.get("reentry_policy", "signal_on_after_cooldown")
        if not isinstance(reentry_raw, str) or reentry_raw not in VALID_REENTRY_POLICIES:
            raise StrategySpecError(f"spec.stops.reentry_policy: invalid {reentry_raw!r}")
        else:
            reentry_policy: ReentryPolicy = reentry_raw  # type: ignore[assignment]

        if st_mode == "none":
            for unused in ("atr_window", "k_atr", "dd_threshold_pct"):
                if raw_st.get(unused) is not None:
                    raise StrategySpecError(f"spec.stops.{unused}: forbidden for mode 'none'")
                else:
                    pass
            stops = StopsSpec(mode="none", reentry_policy=reentry_policy)
        elif st_mode == "atr_trail":
            if raw_st.get("dd_threshold_pct") is not None:
                raise StrategySpecError("spec.stops.dd_threshold_pct: forbidden for 'atr_trail'")
            else:
                pass
            st_atr_win = _require_int(
                raw_st, "atr_window", "spec.stops", min_val=MIN_WINDOW, max_val=MAX_WINDOW
            )
            st_k_atr = _require_float(raw_st, "k_atr", "spec.stops", min_val=1.5, max_val=4.0)
            if st_k_atr not in VALID_K_ATR:
                raise StrategySpecError(
                    f"spec.stops.k_atr: {st_k_atr} not in closed grid {sorted(VALID_K_ATR)}"
                )
            else:
                pass
            stops = StopsSpec(
                mode="atr_trail",
                atr_window=st_atr_win,
                k_atr=st_k_atr,
                reentry_policy=reentry_policy,
            )
        else:
            for unused in ("atr_window", "k_atr"):
                if raw_st.get(unused) is not None:
                    raise StrategySpecError(f"spec.stops.{unused}: forbidden for 'fixed_dd_stop'")
                else:
                    pass
            dd_thr = _require_int(raw_st, "dd_threshold_pct", "spec.stops", min_val=5, max_val=50)
            stops = StopsSpec(
                mode="fixed_dd_stop",
                dd_threshold_pct=dd_thr,
                reentry_policy=reentry_policy,
            )

    # Execution
    raw_ex = raw.get("execution")
    if raw_ex is None:
        execution = ExecutionSpec()
    else:
        if not isinstance(raw_ex, Mapping):
            raise StrategySpecError("spec.execution: expected JSON object")
        else:
            pass
        if schema_version == STRATEGY_SCHEMA_VERSION:
            for v2_key in ("rebalance_cadence", "rebalance_band"):
                if v2_key in raw_ex:
                    raise StrategySpecError(
                        f"spec.execution.{v2_key}: requires schema_version='strategy/2'"
                    )
                else:
                    pass
            if "defensive_asset" in raw_ex:
                raise StrategySpecError(
                    "spec.execution.defensive_asset: requires schema_version='strategy/3'"
                )
            else:
                pass
            allowed_ex_keys = frozenset(
                {
                    "fill_convention",
                    "cash_yield",
                    "commission_bps",
                    "spread_bps",
                    "slippage_bps",
                }
            )
        elif schema_version == STRATEGY_SCHEMA_VERSION_V2:
            if "defensive_asset" in raw_ex:
                raise StrategySpecError(
                    "spec.execution.defensive_asset: requires schema_version='strategy/3'"
                )
            else:
                pass
            allowed_ex_keys = frozenset(
                {
                    "fill_convention",
                    "cash_yield",
                    "commission_bps",
                    "spread_bps",
                    "slippage_bps",
                    "rebalance_cadence",
                    "rebalance_band",
                }
            )
        else:
            allowed_ex_keys = frozenset(
                {
                    "fill_convention",
                    "cash_yield",
                    "commission_bps",
                    "spread_bps",
                    "slippage_bps",
                    "rebalance_cadence",
                    "rebalance_band",
                    "defensive_asset",
                }
            )
        _check_allowed_keys(raw_ex, allowed_ex_keys, "spec.execution")
        fc_raw = raw_ex.get("fill_convention", "next_open")
        if not isinstance(fc_raw, str) or fc_raw not in VALID_FILL_CONVENTIONS:
            raise StrategySpecError(f"spec.execution.fill_convention: invalid {fc_raw!r}")
        else:
            fill_conv: tr.FillConvention = fc_raw  # type: ignore[assignment]
        cy_raw = raw_ex.get("cash_yield", "US3M")
        if not isinstance(cy_raw, str) or cy_raw not in VALID_CASH_YIELDS:
            raise StrategySpecError(f"spec.execution.cash_yield: invalid {cy_raw!r}")
        else:
            cash_yield: tr.CashYieldMode = cy_raw  # type: ignore[assignment]
        comm_bps = (
            _require_float(raw_ex, "commission_bps", "spec.execution", min_val=0.0, max_val=MAX_BPS)
            if "commission_bps" in raw_ex and raw_ex["commission_bps"] is not None
            else 1.0
        )
        spread_bps = (
            _require_float(raw_ex, "spread_bps", "spec.execution", min_val=0.0, max_val=MAX_BPS)
            if "spread_bps" in raw_ex and raw_ex["spread_bps"] is not None
            else 2.0
        )
        slip_bps = (
            _require_float(raw_ex, "slippage_bps", "spec.execution", min_val=0.0, max_val=MAX_BPS)
            if "slippage_bps" in raw_ex and raw_ex["slippage_bps"] is not None
            else 3.0
        )
        if schema_version in {STRATEGY_SCHEMA_VERSION_V2, STRATEGY_SCHEMA_VERSION_V3}:
            rc_raw = (
                raw_ex["rebalance_cadence"]
                if "rebalance_cadence" in raw_ex and raw_ex["rebalance_cadence"] is not None
                else "daily"
            )
            if not isinstance(rc_raw, str) or rc_raw not in VALID_REBALANCE_CADENCES:
                raise StrategySpecError(f"spec.execution.rebalance_cadence: invalid {rc_raw!r}")
            else:
                rebalance_cadence: RebalanceCadence = rc_raw  # type: ignore[assignment]
            rebalance_band = (
                _require_grid_float(
                    raw_ex.get("rebalance_band"),
                    "spec.execution.rebalance_band",
                    steps_per_unit=REBALANCE_BAND_STEPS,
                    min_val=0.0,
                    max_val=0.25,
                    decimals=2,
                )
                if "rebalance_band" in raw_ex and raw_ex["rebalance_band"] is not None
                else 0.0
            )
        else:
            rebalance_cadence = "daily"
            rebalance_band = 0.0
        if (
            schema_version == STRATEGY_SCHEMA_VERSION_V3
            and "defensive_asset" in raw_ex
            and raw_ex["defensive_asset"] is not None
        ):
            def_sym: str | None = _validate_symbol(
                raw_ex["defensive_asset"], "spec.execution.defensive_asset"
            )
            if def_sym in universe.symbols:
                raise StrategySpecError(
                    f"spec.execution.defensive_asset: {def_sym!r} must not appear in "
                    "universe.symbols"
                )
            else:
                pass
            def_inelig = ev.is_series_ineligible(def_sym)
            if def_inelig is not None:
                raise StrategySpecError(
                    f"spec.execution.defensive_asset: ineligible series {def_sym!r}: {def_inelig}"
                )
            else:
                pass
        else:
            def_sym = None
        execution = ExecutionSpec(
            fill_convention=fill_conv,
            cash_yield=cash_yield,
            commission_bps=comm_bps,
            spread_bps=spread_bps,
            slippage_bps=slip_bps,
            rebalance_cadence=rebalance_cadence,
            rebalance_band=rebalance_band,
            defensive_asset=def_sym,
        )

    if execution.cash_yield == "US3M" and return_basis != "total_return":
        raise StrategySpecError(
            "total_return_required_for_cash_yield: cash_yield='US3M' requires "
            "return_basis='total_return'"
        )
    else:
        pass

    # Optional risk_limits (`strategy-proto-v1.2`, allowed on both strategy/1 & strategy/2)
    raw_rl = raw.get("risk_limits")
    if raw_rl is None:
        risk_limits: RiskLimitsSpec | None = None
    else:
        _check_allowed_keys(raw_rl, frozenset({"max_tolerable_dd_pct"}), "spec.risk_limits")
        if "max_tolerable_dd_pct" in raw_rl and raw_rl["max_tolerable_dd_pct"] is not None:
            max_dd = _require_float(
                raw_rl,
                "max_tolerable_dd_pct",
                "spec.risk_limits",
                min_val=MIN_TOLERABLE_DD_FRAC,
                max_val=MAX_TOLERABLE_DD_FRAC,
            )
            if max_dd <= MIN_TOLERABLE_DD_FRAC:
                raise StrategySpecError(
                    f"spec.risk_limits.max_tolerable_dd_pct: {max_dd} must be strictly > "
                    f"{MIN_TOLERABLE_DD_FRAC} and <= {MAX_TOLERABLE_DD_FRAC}"
                )
            else:
                pass
            risk_limits = RiskLimitsSpec(max_tolerable_dd_pct=max_dd)
        else:
            risk_limits = None

    return StrategySpec(
        schema_version=schema_version,
        name=name,
        description=description,
        category=category,
        objective_enum=objective_enum,
        return_basis=return_basis,
        universe=universe,
        regime=regime,
        selection=selection,
        hysteresis=hysteresis,
        sizing=sizing,
        stops=stops,
        execution=execution,
        risk_limits=risk_limits,
    )


def parse_strategy_spec_json(raw: str | bytes) -> StrategySpec:
    """Parse a JSON string/bytes into `StrategySpec`, rejecting duplicates, NaN/Inf, >64 KiB."""
    if isinstance(raw, str):
        try:
            raw_bytes = raw.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise StrategySpecError(f"invalid_utf8: {exc}") from exc
    elif isinstance(raw, (bytes, bytearray)):
        raw_bytes = bytes(raw)
    else:
        raise StrategySpecError("spec: expected JSON str or bytes")
    if len(raw_bytes) > MAX_SPEC_BYTES:
        raise StrategySpecError(
            f"spec_too_large: {len(raw_bytes)} bytes exceeds {MAX_SPEC_BYTES} byte cap"
        )
    else:
        pass
    try:
        text = raw_bytes.decode("utf-8")
        parsed = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite_constant,
            parse_float=_parse_finite_float,
        )
    except StrategySpecError:
        raise
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        RecursionError,
        OverflowError,
        ValueError,
    ) as exc:
        raise StrategySpecError(f"invalid_json: {exc}") from exc
    if not isinstance(parsed, Mapping):
        raise StrategySpecError("spec: top-level JSON value must be an object")
    else:
        return parse_strategy_spec(parsed)


def _node_to_canonical_dict(node: SignalNode) -> dict[str, Any]:
    if isinstance(node, PrimitiveNode):
        base: dict[str, Any] = {"type": "primitive", "kind": node.kind}
        if node.kind == "close_above_sma":
            base["symbol"] = node.symbol
            base["window"] = int(node.window)  # type: ignore[arg-type]
        elif node.kind == "ema_cross":
            base["symbol"] = node.symbol
            base["fast"] = int(node.fast)  # type: ignore[arg-type]
            base["slow"] = int(node.slow)  # type: ignore[arg-type]
        elif node.kind == "tsmom":
            base["symbol"] = node.symbol
            base["lookback"] = int(node.lookback)  # type: ignore[arg-type]
            base["skip_days"] = int(node.skip_days or 0)
        elif node.kind == "donchian_breakout":
            base["symbol"] = node.symbol
            base["entry_n"] = int(node.entry_n)  # type: ignore[arg-type]
            base["exit_n"] = int(node.exit_n)  # type: ignore[arg-type]
        elif node.kind == "realized_vol":
            base["symbol"] = node.symbol
            base["window"] = int(node.window)  # type: ignore[arg-type]
            base["op"] = node.op
            base["threshold_pct"] = (
                int(node.threshold_pct) if node.threshold_pct is not None else None
            )
            base["pct_lookback"] = int(node.pct_lookback) if node.pct_lookback is not None else None
            base["pct_threshold"] = (
                float(node.pct_threshold) if node.pct_threshold is not None else None
            )
        elif node.kind in {"atr", "drawdown_from_high"}:
            base["symbol"] = node.symbol
            base["window"] = int(node.window)  # type: ignore[arg-type]
            base["op"] = node.op
            base["threshold_pct"] = int(node.threshold_pct)  # type: ignore[arg-type]
        elif node.kind == "rel_strength":
            base["symbol"] = node.symbol
            base["benchmark"] = node.benchmark
            base["window"] = int(node.window)  # type: ignore[arg-type]
        elif node.kind == "series_level":
            base["series_key"] = node.series_key
            base["op"] = node.op
            base["threshold"] = float(node.threshold)  # type: ignore[arg-type]
        elif node.kind == "series_percentile":
            base["series_key"] = node.series_key
            base["op"] = node.op
            base["pct_lookback"] = int(node.pct_lookback)  # type: ignore[arg-type]
            base["pct_threshold"] = float(node.pct_threshold)  # type: ignore[arg-type]
        else:
            base["event_key"] = node.event_key
            base["event_version"] = node.event_version
            base["event_spec_hash"] = node.event_spec_hash
            base["events_version"] = node.events_version
            base["hold_days"] = int(node.hold_days)  # type: ignore[arg-type]
            if node.exit_event_ref is not None:
                base["exit_event_ref"] = {
                    "event_key": node.exit_event_ref.event_key,
                    "event_version": node.exit_event_ref.event_version,
                    "event_spec_hash": node.exit_event_ref.event_spec_hash,
                    "events_version": node.exit_event_ref.events_version,
                }
            else:
                base["exit_event_ref"] = None
        return base
    else:
        child_dicts = [_node_to_canonical_dict(c) for c in node.children]
        if node.op in {"and", "or", "k_of_n"}:
            child_dicts.sort(
                key=lambda d: (
                    verify_core.canonical_spec_hash(d),
                    verify_core.canonical_json(d),
                )
            )
        else:
            pass
        return {
            "type": "combine",
            "op": node.op,
            "k": int(node.k) if node.k is not None else None,
            "children": child_dicts,
        }


def semantic_spec_dict(spec: StrategySpec) -> dict[str, Any]:
    """Build canonical, display-free semantic dictionary with all defaults materialized.

    Commutative children (`universe.symbols`, `and`, `or`, `k_of_n`, `vote_ladder.votes`) are
    sorted by canonical sub-hash so reordering never produces a different `spec_hash`.
    """
    vote_dicts = [_node_to_canonical_dict(v) for v in spec.regime.votes]
    if vote_dicts:
        vote_dicts.sort(
            key=lambda d: (
                verify_core.canonical_spec_hash(d),
                verify_core.canonical_json(d),
            )
        )
    else:
        pass

    exec_dict: dict[str, Any] = {
        "fill_convention": spec.execution.fill_convention,
        "cash_yield": spec.execution.cash_yield,
        "commission_bps": float(spec.execution.commission_bps),
        "spread_bps": float(spec.execution.spread_bps),
        "slippage_bps": float(spec.execution.slippage_bps),
    }
    if spec.schema_version in {STRATEGY_SCHEMA_VERSION_V2, STRATEGY_SCHEMA_VERSION_V3}:
        exec_dict["rebalance_cadence"] = spec.execution.rebalance_cadence
        exec_dict["rebalance_band"] = float(spec.execution.rebalance_band)
        if (
            spec.schema_version == STRATEGY_SCHEMA_VERSION_V3
            and spec.execution.defensive_asset is not None
        ):
            exec_dict["defensive_asset"] = spec.execution.defensive_asset
        else:
            pass
    else:
        pass

    sel_dict: dict[str, Any] = {
        "filter_signal": (
            _node_to_canonical_dict(spec.selection.filter_signal)
            if spec.selection.filter_signal is not None
            else None
        ),
        "rank_by_rel_strength_benchmark": spec.selection.rank_by_rel_strength_benchmark,
        "rank_window": (
            int(spec.selection.rank_window) if spec.selection.rank_window is not None else None
        ),
        "top_k": int(spec.selection.top_k) if spec.selection.top_k is not None else None,
    }
    if (
        spec.schema_version == STRATEGY_SCHEMA_VERSION_V3
        and spec.selection.exit_rank_buffer is not None
    ):
        sel_dict["exit_rank_buffer"] = int(spec.selection.exit_rank_buffer)
    else:
        pass

    out: dict[str, Any] = {
        "schema_version": spec.schema_version,
        "objective_enum": spec.objective_enum,
        "return_basis": spec.return_basis,
        "universe": {"symbols": list(sorted(spec.universe.symbols))},
        "regime": {
            "mode": spec.regime.mode,
            "signal": (
                _node_to_canonical_dict(spec.regime.signal)
                if spec.regime.signal is not None
                else None
            ),
            "votes": vote_dicts,
            "exposure_ladder": [float(x) for x in spec.regime.exposure_ladder],
        },
        "selection": sel_dict,
        "hysteresis": {
            "persist_days": int(spec.hysteresis.persist_days),
            "min_hold_days": int(spec.hysteresis.min_hold_days),
            "cooldown_days": int(spec.hysteresis.cooldown_days),
        },
        "sizing": {
            "mode": spec.sizing.mode,
            "max_single_weight": float(spec.sizing.max_single_weight),
            "vol_window": (
                int(spec.sizing.vol_window) if spec.sizing.vol_window is not None else None
            ),
            "target_vol_pct": (
                int(spec.sizing.target_vol_pct) if spec.sizing.target_vol_pct is not None else None
            ),
            "atr_window": (
                int(spec.sizing.atr_window) if spec.sizing.atr_window is not None else None
            ),
            "k_atr": float(spec.sizing.k_atr) if spec.sizing.k_atr is not None else None,
            "risk_budget_pct": (
                float(spec.sizing.risk_budget_pct)
                if spec.sizing.risk_budget_pct is not None
                else None
            ),
        },
        "stops": {
            "mode": spec.stops.mode,
            "atr_window": (
                int(spec.stops.atr_window) if spec.stops.atr_window is not None else None
            ),
            "k_atr": float(spec.stops.k_atr) if spec.stops.k_atr is not None else None,
            "dd_threshold_pct": (
                int(spec.stops.dd_threshold_pct)
                if spec.stops.dd_threshold_pct is not None
                else None
            ),
            "reentry_policy": spec.stops.reentry_policy,
        },
        "execution": exec_dict,
    }
    if spec.risk_limits is not None and spec.risk_limits.max_tolerable_dd_pct is not None:
        out["risk_limits"] = {
            "max_tolerable_dd_pct": float(spec.risk_limits.max_tolerable_dd_pct),
        }
    else:
        pass
    return out


def canonical_strategy_spec_hash(spec: StrategySpec) -> str:
    """Return bare 64-char lowercase SHA-256 hex digest of `spec`'s canonical semantic dict."""
    return verify_core.canonical_spec_hash(semantic_spec_dict(spec))


def _primitive_lookback(node: PrimitiveNode) -> int:
    if node.kind == "close_above_sma":
        return int(node.window or 0) - 1
    elif node.kind == "ema_cross":
        return int(node.slow or 0) - 1
    elif node.kind == "tsmom":
        return int(node.lookback or 0)
    elif node.kind == "donchian_breakout":
        return int(node.entry_n or 0)
    elif node.kind == "realized_vol":
        base = int(node.window or 0)
        if node.pct_lookback is not None:
            return base + int(node.pct_lookback)
        else:
            return base
    elif node.kind == "atr":
        return int(node.window or 0)
    elif node.kind == "drawdown_from_high":
        return int(node.window or 0) - 1
    elif node.kind == "rel_strength":
        return int(node.window or 0)
    elif node.kind == "series_level":
        return 0
    elif node.kind == "series_percentile":
        return max(0, int(node.pct_lookback or 0) - 1)
    else:
        return int(node.hold_days or 0)


def max_lookback_sessions(spec: StrategySpec) -> int:
    """Maximum warmup lookback in trading sessions required across all spec components."""
    all_prims: list[PrimitiveNode] = []
    all_prims.extend(_collect_primitives(spec.regime.signal))
    for vnode in spec.regime.votes:
        all_prims.extend(_collect_primitives(vnode))
    all_prims.extend(_collect_primitives(spec.selection.filter_signal))

    candidates = [_primitive_lookback(p) for p in all_prims]
    if spec.selection.rank_window is not None:
        candidates.append(spec.selection.rank_window)
    else:
        pass
    if spec.sizing.vol_window is not None:
        candidates.append(spec.sizing.vol_window)
    else:
        pass
    if spec.sizing.atr_window is not None:
        candidates.append(spec.sizing.atr_window)
    else:
        pass
    if spec.stops.atr_window is not None:
        candidates.append(spec.stops.atr_window)
    else:
        pass
    return max(candidates) if candidates else 0


def warmup_sessions(spec: StrategySpec) -> int:
    """Backward indicator warmup sessions strictly applied at the start (`t0`) of scoring."""
    return max_lookback_sessions(spec)


def max_event_hold_sessions(spec: StrategySpec) -> int:
    """Maximum forward holding window (`hold_days`) across all referenced `event_ref` nodes."""
    all_prims: list[PrimitiveNode] = []
    all_prims.extend(_collect_primitives(spec.regime.signal))
    for vnode in spec.regime.votes:
        all_prims.extend(_collect_primitives(vnode))
    all_prims.extend(_collect_primitives(spec.selection.filter_signal))
    holds = [
        int(p.hold_days) for p in all_prims if p.kind == "event_ref" and p.hold_days is not None
    ]
    return max(holds) if holds else 0


def hysteresis_span_sessions(spec: StrategySpec) -> int:
    """Total forward state-persistence span from hysteresis (`persist + min_hold + cooldown`)."""
    return (
        spec.hysteresis.persist_days + spec.hysteresis.min_hold_days + spec.hysteresis.cooldown_days
    )


def cadence_sessions(spec: StrategySpec) -> int:
    """Forward rebalance cadence span in trading sessions (`daily=1`, `weekly=5`, `monthly=21`)."""
    if spec.execution.rebalance_cadence == "monthly":
        return 21
    elif spec.execution.rebalance_cadence == "weekly":
        return 5
    else:
        return 1


def effective_embargo_sessions(spec: StrategySpec) -> int:
    """Causal forward embargo sessions for WF / Dev-OOS boundaries (`strategy-proto-v1.1`, G1).

    Decoupled from backward indicator `warmup_sessions` (which at `t < oos_start` never touches
    OOS): depends strictly on forward holding/persistence/cadence separation.
    """
    return max(
        verify_core.DEFAULT_EMBARGO_DAYS,
        max_event_hold_sessions(spec),
        hysteresis_span_sessions(spec),
        cadence_sessions(spec),
    )


def effective_embargo_sessions_for_protocol(
    spec: StrategySpec,
    protocol_version: str = STRATEGY_PROTOCOL_VERSION,
) -> int:
    """Protocol-versioned embargo helper for backward-compatible v1.0 / v1.1 / v1.2 replay."""
    if protocol_version == "strategy-proto-v1.0":
        return max(
            verify_core.DEFAULT_EMBARGO_DAYS,
            max_lookback_sessions(spec),
            hysteresis_span_sessions(spec),
        )
    elif protocol_version in (
        "strategy-proto-v1.1",
        "strategy-proto-v1.2",
        STRATEGY_PROTOCOL_VERSION_V1_3,
        STRATEGY_PROTOCOL_VERSION_V1_4,
        STRATEGY_PROTOCOL_VERSION_V1_5,
        STRATEGY_PROTOCOL_VERSION_V1_6,
    ):
        return effective_embargo_sessions(spec)
    else:
        raise StrategySpecError(f"unsupported protocol_version: {protocol_version!r}")


def referenced_event_keys(spec: StrategySpec) -> tuple[str, ...]:
    """Return sorted unique upstream event keys referenced across entry & exit event_refs."""
    all_prims: list[PrimitiveNode] = []
    all_prims.extend(_collect_primitives(spec.regime.signal))
    for vnode in spec.regime.votes:
        all_prims.extend(_collect_primitives(vnode))
    all_prims.extend(_collect_primitives(spec.selection.filter_signal))

    keys: set[str] = set()
    for p in all_prims:
        if p.kind == "event_ref" and p.event_key is not None:
            keys.add(p.event_key)
            if p.exit_event_ref is not None:
                keys.add(p.exit_event_ref.event_key)
            else:
                pass
        else:
            pass
    return tuple(sorted(keys))


def referenced_macro_series(spec: StrategySpec) -> tuple[str, ...]:
    """Return sorted unique causal macro series keys referenced by `series_*` primitives."""
    all_prims: list[PrimitiveNode] = []
    all_prims.extend(_collect_primitives(spec.regime.signal))
    for vnode in spec.regime.votes:
        all_prims.extend(_collect_primitives(vnode))
    all_prims.extend(_collect_primitives(spec.selection.filter_signal))

    keys: set[str] = set()
    for p in all_prims:
        if p.kind in {"series_level", "series_percentile"} and p.series_key is not None:
            keys.add(p.series_key)
        else:
            pass
    return tuple(sorted(keys))


def referenced_symbols(spec: StrategySpec) -> tuple[str, ...]:
    """Return sorted unique concrete market symbols required to evaluate `spec`."""
    syms: set[str] = set(spec.universe.symbols)
    all_prims: list[PrimitiveNode] = []
    all_prims.extend(_collect_primitives(spec.regime.signal))
    for vnode in spec.regime.votes:
        all_prims.extend(_collect_primitives(vnode))
    all_prims.extend(_collect_primitives(spec.selection.filter_signal))

    for p in all_prims:
        if p.kind not in {"event_ref", "series_level", "series_percentile"}:
            if p.symbol and p.symbol != "$leg":
                syms.add(p.symbol)
            else:
                pass
            if p.benchmark is not None:
                syms.add(p.benchmark)
            else:
                pass
        else:
            pass
    if spec.selection.rank_by_rel_strength_benchmark is not None:
        syms.add(spec.selection.rank_by_rel_strength_benchmark)
    else:
        pass
    if spec.execution.defensive_asset is not None:
        syms.add(spec.execution.defensive_asset)
    else:
        pass
    return tuple(sorted(syms))


def _primitive_factor_roots(
    node: PrimitiveNode, universe_symbols: tuple[str, ...]
) -> frozenset[str]:
    if node.kind == "event_ref":
        return frozenset()
    elif node.kind in {"series_level", "series_percentile"}:
        if node.series_key is not None:
            return frozenset({ev.reading_root(node.series_key)})
        else:
            return frozenset()
    else:
        pass
    targets = universe_symbols if node.symbol == "$leg" else (node.symbol,)
    roots = {ev.reading_root(sym) for sym in targets if sym}
    if node.benchmark is not None:
        roots.add(ev.reading_root(node.benchmark))
    else:
        pass
    return frozenset(roots)


def _node_factor_profile(
    node: SignalNode,
    universe_symbols: tuple[str, ...],
    event_metadata: Mapping[str, EventOrthogonalityMeta],
) -> tuple[list[EventOrthogonalityMeta], frozenset[str]]:
    prims = _collect_primitives(node)
    ev_metas: list[EventOrthogonalityMeta] = []
    prim_roots: set[str] = set()
    for p in prims:
        if p.kind == "event_ref" and p.event_key is not None:
            meta = event_metadata.get(p.event_key)
            if meta is None:
                raise StrategySpecError(f"missing_event_orthogonality_metadata: {p.event_key!r}")
            else:
                ev_metas.append(meta)
            if p.exit_event_ref is not None:
                ex_meta = event_metadata.get(p.exit_event_ref.event_key)
                if ex_meta is None:
                    raise StrategySpecError(
                        f"missing_event_orthogonality_metadata: {p.exit_event_ref.event_key!r}"
                    )
                else:
                    ev_metas.append(ex_meta)
            else:
                pass
        else:
            prim_roots.update(_primitive_factor_roots(p, universe_symbols))
    return ev_metas, frozenset(prim_roots)


def _events_are_orthogonal(a: EventOrthogonalityMeta, b: EventOrthogonalityMeta) -> bool:
    inp_a = ev.ConfluenceEventInput(
        event_id=1,
        key=a.event_key,
        name=a.event_key,
        category=a.category,  # type: ignore[arg-type]
        hypothesis_family=a.hypothesis_family,
        direction="worse",
        reading_roots=a.reading_roots,
        statuses={},
    )
    inp_b = ev.ConfluenceEventInput(
        event_id=2,
        key=b.event_key,
        name=b.event_key,
        category=b.category,  # type: ignore[arg-type]
        hypothesis_family=b.hypothesis_family,
        direction="worse",
        reading_roots=b.reading_roots,
        statuses={},
    )
    return ev.are_events_orthogonal(inp_a, inp_b)


def _check_group_collinearity(
    nodes: Sequence[SignalNode],
    *,
    is_vote_group: bool,
    group_ctx: str,
    universe_symbols: tuple[str, ...],
    event_metadata: Mapping[str, EventOrthogonalityMeta],
    warnings_out: list[CollinearEventWarning],
) -> None:
    profiles = [_node_factor_profile(n, universe_symbols, event_metadata) for n in nodes]
    for i in range(len(profiles)):
        ev_i, roots_i = profiles[i]
        for j in range(i + 1, len(profiles)):
            ev_j, roots_j = profiles[j]
            # 1) Pairwise event_ref vs event_ref across sibling branches
            for ma in ev_i:
                for mb in ev_j:
                    if not _events_are_orthogonal(ma, mb):
                        shared = tuple(sorted(ma.reading_roots & mb.reading_roots))
                        msg = (
                            f"{group_ctx}: collinear event_ref pair "
                            f"({ma.event_key}, {mb.event_key})"
                        )
                        if is_vote_group:
                            raise StrategySpecError(f"collinear_event_in_vote: {msg}")
                        else:
                            warnings_out.append(
                                CollinearEventWarning(
                                    code="collinear_event_warning",
                                    message=msg,
                                    sources=(ma.event_key, mb.event_key),
                                    shared_roots=shared,
                                )
                            )
                    else:
                        pass
            # 2) Event_ref vs strategy price primitive sharing factor root across sibling branches
            for ma in ev_i:
                overlap = ma.reading_roots & roots_j
                if overlap:
                    shared = tuple(sorted(overlap))
                    msg = (
                        f"{group_ctx}: event_ref {ma.event_key!r} overlaps strategy primitive "
                        f"factor root(s) {', '.join(shared)}"
                    )
                    if is_vote_group:
                        raise StrategySpecError(f"collinear_event_in_vote: {msg}")
                    else:
                        warnings_out.append(
                            CollinearEventWarning(
                                code="collinear_event_warning",
                                message=msg,
                                sources=(ma.event_key, "strategy_primitive"),
                                shared_roots=shared,
                            )
                        )
                else:
                    pass
            for mb in ev_j:
                overlap = mb.reading_roots & roots_i
                if overlap:
                    shared = tuple(sorted(overlap))
                    msg = (
                        f"{group_ctx}: event_ref {mb.event_key!r} overlaps strategy primitive "
                        f"factor root(s) {', '.join(shared)}"
                    )
                    if is_vote_group:
                        raise StrategySpecError(f"collinear_event_in_vote: {msg}")
                    else:
                        warnings_out.append(
                            CollinearEventWarning(
                                code="collinear_event_warning",
                                message=msg,
                                sources=(mb.event_key, "strategy_primitive"),
                                shared_roots=shared,
                            )
                        )
                else:
                    pass


def _walk_orthogonality(
    node: SignalNode | None,
    ctx: str,
    universe_symbols: tuple[str, ...],
    event_metadata: Mapping[str, EventOrthogonalityMeta],
    warnings_out: list[CollinearEventWarning],
) -> None:
    if node is None or isinstance(node, PrimitiveNode):
        return
    else:
        pass
    if node.op in {"and", "or", "k_of_n"}:
        _check_group_collinearity(
            node.children,
            is_vote_group=(node.op == "k_of_n"),
            group_ctx=f"{ctx}({node.op})",
            universe_symbols=universe_symbols,
            event_metadata=event_metadata,
            warnings_out=warnings_out,
        )
    else:
        pass
    for idx, child in enumerate(node.children):
        _walk_orthogonality(
            child, f"{ctx}.children[{idx}]", universe_symbols, event_metadata, warnings_out
        )


def check_strategy_orthogonality(
    spec: StrategySpec,
    event_metadata: Mapping[str, EventOrthogonalityMeta],
) -> tuple[CollinearEventWarning, ...]:
    """Validate event_ref orthogonality across `spec`.

    - Collinear event_refs (or event_ref overlapping a sibling strategy primitive factor root)
      inside `k_of_n` or `vote_ladder` raise `StrategySpecError("collinear_event_in_vote: ...")`.
    - Inside `and` / `or` trees, return `CollinearEventWarning` items.
    """
    warnings_out: list[CollinearEventWarning] = []
    if spec.regime.mode == "vote_ladder":
        _check_group_collinearity(
            spec.regime.votes,
            is_vote_group=True,
            group_ctx="regime.vote_ladder",
            universe_symbols=spec.universe.symbols,
            event_metadata=event_metadata,
            warnings_out=warnings_out,
        )
        for idx, vnode in enumerate(spec.regime.votes):
            _walk_orthogonality(
                vnode,
                f"regime.votes[{idx}]",
                spec.universe.symbols,
                event_metadata,
                warnings_out,
            )
    else:
        _walk_orthogonality(
            spec.regime.signal,
            "regime.signal",
            spec.universe.symbols,
            event_metadata,
            warnings_out,
        )
    _walk_orthogonality(
        spec.selection.filter_signal,
        "selection.filter_signal",
        spec.universe.symbols,
        event_metadata,
        warnings_out,
    )
    # Also check cross-section collinearity between regime and selection event_refs.
    if spec.selection.filter_signal is not None:
        reg_nodes: list[SignalNode] = (
            [spec.regime.signal] if spec.regime.signal is not None else list(spec.regime.votes)
        )
        reg_prims = [p for n in reg_nodes for p in _collect_primitives(n)]
        sel_prims = _collect_primitives(spec.selection.filter_signal)
        reg_evs = [p for p in reg_prims if p.kind == "event_ref" and p.event_key is not None]
        sel_evs = [p for p in sel_prims if p.kind == "event_ref" and p.event_key is not None]
        for ra in reg_evs:
            ma = event_metadata.get(ra.event_key or "")
            if ma is None:
                raise StrategySpecError(f"missing_event_orthogonality_metadata: {ra.event_key!r}")
            else:
                pass
            for sb in sel_evs:
                mb = event_metadata.get(sb.event_key or "")
                if mb is None:
                    raise StrategySpecError(
                        f"missing_event_orthogonality_metadata: {sb.event_key!r}"
                    )
                else:
                    pass
                if not _events_are_orthogonal(ma, mb):
                    shared = tuple(sorted(ma.reading_roots & mb.reading_roots))
                    warnings_out.append(
                        CollinearEventWarning(
                            code="collinear_event_warning",
                            message=(
                                f"regime/selection: collinear event_ref pair "
                                f"({ma.event_key}, {mb.event_key})"
                            ),
                            sources=(ma.event_key, mb.event_key),
                            shared_roots=shared,
                        )
                    )
                else:
                    pass
    else:
        pass
    return tuple(warnings_out)


def _perturb_int(val: int, min_val: int, max_val: int) -> tuple[int, int]:
    lo = max(min_val, min(max_val, round(val * 0.8)))
    hi = max(min_val, min(max_val, round(val * 1.2)))
    if lo == val and val > min_val:
        lo = val - 1
    else:
        pass
    if hi == val and val < max_val:
        hi = val + 1
    else:
        pass
    return lo, hi


def _perturb_k_atr(val: float) -> tuple[float, float]:
    ordered = sorted(VALID_K_ATR)
    idx = ordered.index(val)
    lo = ordered[max(0, idx - 1)]
    hi = ordered[min(len(ordered) - 1, idx + 1)]
    return lo, hi


def _perturb_rebalance_band(val: float) -> tuple[float, float]:
    steps = round(val * REBALANCE_BAND_STEPS)
    lo_s, hi_s = _perturb_int(steps, 1, 25)
    return round(lo_s / REBALANCE_BAND_STEPS, 2), round(hi_s / REBALANCE_BAND_STEPS, 2)


def _perturb_pct_threshold(val: float) -> tuple[float, float]:
    """Perturb `pct_threshold` by `±20%` on the 0.05 grid clamped to `[0.05, 0.95]`."""
    steps = round(val * EXPOSURE_GRID_STEPS)
    lo_s, hi_s = _perturb_int(steps, 1, EXPOSURE_GRID_STEPS - 1)
    return round(lo_s / EXPOSURE_GRID_STEPS, 2), round(hi_s / EXPOSURE_GRID_STEPS, 2)


def _perturb_series_threshold(val: float) -> tuple[float, float]:
    """Perturb non-zero `series_level.threshold` by `±20%` clamped to `[-10000, 10000]`."""
    lo = max(
        MIN_SERIES_THRESHOLD,
        min(MAX_SERIES_THRESHOLD, round(val * 0.8, MAX_SERIES_THRESHOLD_DECIMALS)),
    )
    hi = max(
        MIN_SERIES_THRESHOLD,
        min(MAX_SERIES_THRESHOLD, round(val * 1.2, MAX_SERIES_THRESHOLD_DECIMALS)),
    )
    return lo, hi


def _collect_node_perturbables(
    node: SignalNode | None,
    prefix: str,
    out: list[PerturbableParam],
) -> None:
    if node is None:
        return
    elif isinstance(node, CombineNode):
        for idx, child in enumerate(node.children):
            _collect_node_perturbables(child, f"{prefix}.children[{idx}]", out)
        return
    else:
        pass

    if node.window is not None:
        lo, hi = _perturb_int(node.window, MIN_WINDOW, MAX_WINDOW)
        out.append(PerturbableParam(f"{prefix}.window", node.window, lo, hi))
    else:
        pass
    if node.fast is not None and node.slow is not None:
        lo_f, hi_f = _perturb_int(node.fast, MIN_WINDOW, node.slow - 1)
        out.append(PerturbableParam(f"{prefix}.fast", node.fast, lo_f, hi_f))
        lo_s, hi_s = _perturb_int(node.slow, node.fast + 1, MAX_WINDOW)
        out.append(PerturbableParam(f"{prefix}.slow", node.slow, lo_s, hi_s))
    else:
        pass
    if node.lookback is not None:
        min_lb = max(MIN_WINDOW, (node.skip_days or 0) + 1)
        lo, hi = _perturb_int(node.lookback, min_lb, MAX_WINDOW)
        out.append(PerturbableParam(f"{prefix}.lookback", node.lookback, lo, hi))
    else:
        pass
    if node.entry_n is not None and node.exit_n is not None:
        lo_e, hi_e = _perturb_int(node.entry_n, node.exit_n, MAX_WINDOW)
        out.append(PerturbableParam(f"{prefix}.entry_n", node.entry_n, lo_e, hi_e))
        lo_x, hi_x = _perturb_int(node.exit_n, MIN_WINDOW, node.entry_n)
        out.append(PerturbableParam(f"{prefix}.exit_n", node.exit_n, lo_x, hi_x))
    else:
        pass
    if node.threshold_pct is not None:
        if node.kind == "drawdown_from_high":
            # Negative threshold: ±20% scales magnitude (e.g. -10 -> -8 / -12).
            mag = abs(node.threshold_pct)
            lo_m, hi_m = _perturb_int(mag, 1, 80)
            out.append(
                PerturbableParam(f"{prefix}.threshold_pct", node.threshold_pct, -lo_m, -hi_m)
            )
        elif node.kind == "realized_vol":
            lo, hi = _perturb_int(node.threshold_pct, 5, 100)
            out.append(PerturbableParam(f"{prefix}.threshold_pct", node.threshold_pct, lo, hi))
        else:
            lo, hi = _perturb_int(node.threshold_pct, 1, 30)
            out.append(PerturbableParam(f"{prefix}.threshold_pct", node.threshold_pct, lo, hi))
    else:
        pass
    if node.pct_lookback is not None:
        lo, hi = _perturb_int(node.pct_lookback, MIN_PCT_LOOKBACK, MAX_WINDOW)
        out.append(PerturbableParam(f"{prefix}.pct_lookback", node.pct_lookback, lo, hi))
    else:
        pass
    if node.pct_threshold is not None:
        lo_pt, hi_pt = _perturb_pct_threshold(node.pct_threshold)
        out.append(PerturbableParam(f"{prefix}.pct_threshold", node.pct_threshold, lo_pt, hi_pt))
    else:
        pass
    if node.threshold is not None and node.threshold != 0.0:
        lo_t, hi_t = _perturb_series_threshold(node.threshold)
        out.append(PerturbableParam(f"{prefix}.threshold", node.threshold, lo_t, hi_t))
    else:
        pass
    if node.hold_days is not None:
        lo, hi = _perturb_int(node.hold_days, 1, MAX_EVENT_HOLD_DAYS)
        out.append(PerturbableParam(f"{prefix}.hold_days", node.hold_days, lo, hi))
    else:
        pass


def perturbable_params(spec: StrategySpec) -> tuple[PerturbableParam, ...]:
    """Enumerate numeric parameters with deterministic `±20%` rounded/grid perturbations."""
    out: list[PerturbableParam] = []
    if spec.regime.signal is not None:
        _collect_node_perturbables(spec.regime.signal, "regime.signal", out)
    else:
        for idx, vnode in enumerate(spec.regime.votes):
            _collect_node_perturbables(vnode, f"regime.votes[{idx}]", out)
    if spec.selection.filter_signal is not None:
        _collect_node_perturbables(spec.selection.filter_signal, "selection.filter_signal", out)
    else:
        pass
    if spec.selection.rank_window is not None:
        lo, hi = _perturb_int(spec.selection.rank_window, MIN_WINDOW, MAX_WINDOW)
        out.append(PerturbableParam("selection.rank_window", spec.selection.rank_window, lo, hi))
    else:
        pass
    if spec.selection.exit_rank_buffer is not None:
        lo, hi = _perturb_int(
            spec.selection.exit_rank_buffer,
            MIN_EXIT_RANK_BUFFER,
            MAX_EXIT_RANK_BUFFER,
        )
        out.append(
            PerturbableParam(
                "selection.exit_rank_buffer",
                spec.selection.exit_rank_buffer,
                lo,
                hi,
            )
        )
    else:
        pass
    if spec.sizing.vol_window is not None:
        min_vw = MIN_COV_VOL_WINDOW if spec.sizing.mode == "cov_vol_target" else MIN_WINDOW
        lo, hi = _perturb_int(spec.sizing.vol_window, min_vw, MAX_WINDOW)
        out.append(PerturbableParam("sizing.vol_window", spec.sizing.vol_window, lo, hi))
    else:
        pass
    if spec.sizing.target_vol_pct is not None:
        lo, hi = _perturb_int(spec.sizing.target_vol_pct, 2, 60)
        out.append(PerturbableParam("sizing.target_vol_pct", spec.sizing.target_vol_pct, lo, hi))
    else:
        pass
    if spec.sizing.atr_window is not None:
        lo, hi = _perturb_int(spec.sizing.atr_window, MIN_WINDOW, MAX_WINDOW)
        out.append(PerturbableParam("sizing.atr_window", spec.sizing.atr_window, lo, hi))
    else:
        pass
    if spec.sizing.k_atr is not None:
        lo_k, hi_k = _perturb_k_atr(spec.sizing.k_atr)
        out.append(PerturbableParam("sizing.k_atr", spec.sizing.k_atr, lo_k, hi_k))
    else:
        pass
    if spec.stops.atr_window is not None:
        lo, hi = _perturb_int(spec.stops.atr_window, MIN_WINDOW, MAX_WINDOW)
        out.append(PerturbableParam("stops.atr_window", spec.stops.atr_window, lo, hi))
    else:
        pass
    if spec.stops.k_atr is not None:
        lo_k, hi_k = _perturb_k_atr(spec.stops.k_atr)
        out.append(PerturbableParam("stops.k_atr", spec.stops.k_atr, lo_k, hi_k))
    else:
        pass
    if spec.stops.dd_threshold_pct is not None:
        lo, hi = _perturb_int(spec.stops.dd_threshold_pct, 5, 50)
        out.append(PerturbableParam("stops.dd_threshold_pct", spec.stops.dd_threshold_pct, lo, hi))
    else:
        pass
    if (
        spec.schema_version in {STRATEGY_SCHEMA_VERSION_V2, STRATEGY_SCHEMA_VERSION_V3}
        and spec.execution.rebalance_band > 0.0
    ):
        lo_b, hi_b = _perturb_rebalance_band(spec.execution.rebalance_band)
        if lo_b != spec.execution.rebalance_band or hi_b != spec.execution.rebalance_band:
            out.append(
                PerturbableParam(
                    "execution.rebalance_band",
                    spec.execution.rebalance_band,
                    lo_b,
                    hi_b,
                )
            )
        else:
            pass
    else:
        pass
    return tuple(out)


__all__ = [
    "DEFAULT_MAX_TOLERABLE_DD_FRAC",
    "ELIGIBLE_MACRO_SERIES_KEYS",
    "EXPOSURE_GRID_STEPS",
    "ACTIVE_WRITE_PROTOCOL_VERSIONS",
    "LEGACY_STRATEGY_PROTOCOL_VERSIONS",
    "MACRO_SERIES_DEFAULT_AVAIL_RULES",
    "MACRO_SERIES_DEFAULT_CADENCES",
    "MAX_EVENT_REFS",
    "MAX_EXIT_RANK_BUFFER",
    "MAX_FLOAT_DECIMALS",
    "MAX_SERIES_THRESHOLD",
    "MAX_SERIES_THRESHOLD_DECIMALS",
    "MAX_SPEC_BYTES",
    "MAX_TOLERABLE_DD_FRAC",
    "MAX_TREE_DEPTH",
    "MAX_TREE_NODES",
    "MAX_UNIVERSE_SYMBOLS",
    "MAX_WINDOW",
    "MIN_COV_VOL_WINDOW",
    "MIN_EXIT_RANK_BUFFER",
    "MIN_SERIES_THRESHOLD",
    "MIN_TOLERABLE_DD_FRAC",
    "MIN_WINDOW",
    "POOLED_V14_PLUS_PROTOCOL_VERSIONS",
    "POOLED_V14_V15_PROTOCOL_VERSIONS",
    "REBALANCE_BAND_STEPS",
    "STRATEGY_PROTOCOL_VERSION",
    "STRATEGY_PROTOCOL_VERSION_V1_3",
    "STRATEGY_PROTOCOL_VERSION_V1_4",
    "STRATEGY_PROTOCOL_VERSION_V1_5",
    "STRATEGY_PROTOCOL_VERSION_V1_6",
    "STRATEGY_SCHEMA_VERSION",
    "STRATEGY_SCHEMA_VERSION_V2",
    "STRATEGY_SCHEMA_VERSION_V3",
    "STRATEGY_VERSION",
    "STRATEGY_VERSION_V2",
    "STRATEGY_VERSION_V3",
    "SUPPORTED_STRATEGY_PROTOCOL_VERSIONS",
    "VALID_CATEGORIES",
    "VALID_K_ATR",
    "VALID_OBJECTIVES",
    "VALID_PRIMITIVES",
    "VALID_REBALANCE_CADENCES",
    "VALID_SIZING_MODES",
    "VALID_STRATEGY_SCHEMA_VERSIONS",
    "VALID_TOP_K",
    "CollinearEventWarning",
    "CombineNode",
    "CombineOp",
    "CompareOp",
    "EventExitRef",
    "EventOrthogonalityMeta",
    "ExecutionSpec",
    "HysteresisSpec",
    "ObjectiveEnum",
    "PerturbableParam",
    "PrimitiveKind",
    "PrimitiveNode",
    "RebalanceCadence",
    "ReentryPolicy",
    "RegimeMode",
    "RegimeSpec",
    "RiskLimitsSpec",
    "SelectionSpec",
    "SignalNode",
    "SizingMode",
    "SizingSpec",
    "StopMode",
    "StopsSpec",
    "StrategyCategory",
    "StrategySpec",
    "StrategySpecError",
    "UniverseSpec",
    "cadence_sessions",
    "canonical_strategy_spec_hash",
    "check_strategy_orthogonality",
    "effective_embargo_sessions",
    "effective_embargo_sessions_for_protocol",
    "engine_version_for_spec",
    "format_sha256_prefixed",
    "hysteresis_span_sessions",
    "max_event_hold_sessions",
    "max_lookback_sessions",
    "parse_strategy_spec",
    "parse_strategy_spec_json",
    "perturbable_params",
    "referenced_event_keys",
    "referenced_macro_series",
    "referenced_symbols",
    "resolve_max_tolerable_dd_frac",
    "semantic_spec_dict",
    "warmup_sessions",
]
