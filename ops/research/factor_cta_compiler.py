#!/usr/bin/env python3
"""Pure-stdlib Stage-0 Factor Registry & Deterministic `strategy/3` CTA Compiler.

Maintains `<state-dir>/factor_registry.json` (`tb.loop_b.factor_registry/1`) with a hard daily
screening cap (`<= 64` candidates/UTC day), screens bounded factor expressions strictly via
`POST /api/math/factor-screen` using `TB_AGENT_TOKEN` only (zero OOS, zero `TB_HUMAN_TOKEN`),
and deterministically lowers 2-3 surviving distinct-family orthogonal factors into valid
low-DOF `strategy/3` weekly/monthly CTA JSON specs.

Strict invariants: pure Python 3.12 stdlib, `BARE_IF_LIMIT = 0`, zero personal paths/secrets,
zero frozen `strategy-proto-v1.0..v1.2` modifications.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

REGISTRY_SCHEMA_VERSION = "tb.loop_b.factor_registry/1"
MAX_DAILY_FACTOR_CANDIDATES = 64
MAX_REGISTRY_FACTORS = 500
MAX_STORED_MIMIC_RETURNS = 10000
DEFAULT_SCREEN_WINDOW = 5000
DEFAULT_HTTP_TIMEOUT = 60.0
MAX_ORTH_CORR = 0.70

VALID_FAMILIES: tuple[str, ...] = ("trend", "vol_regime", "cross_sectional")
VALID_SIZING_MODES: tuple[str, ...] = ("cov_vol_target", "vol_target", "inv_vol")
VALID_CADENCES: tuple[str, ...] = ("weekly", "monthly")
VALID_DEFENSIVE_ASSETS: tuple[str, ...] = ("SHY", "IEF")
DEFAULT_SIZING_MODE = "inv_vol"
DEFAULT_CADENCE = "weekly"
DEFAULT_DEFENSIVE_ASSET = "IEF"
DEFAULT_CROSS_ASSET_UNIVERSE: tuple[str, ...] = (
    "DBC",
    "EFA",
    "GLD",
    "IEF",
    "QQQ",
    "SPY",
    "TLT",
)
DEFAULT_SECTOR_UNIVERSE: tuple[str, ...] = (
    "XLB",
    "XLE",
    "XLF",
    "XLI",
    "XLK",
    "XLP",
    "XLU",
    "XLV",
    "XLY",
)
PRE_REGISTERED_PANELS: dict[str, tuple[str, ...]] = {
    "cross_asset_19": (
        "SPY",
        "QQQ",
        "IWM",
        "RSP",
        "TLT",
        "IEF",
        "HYG",
        "GLD",
        "SLV",
        "XLK",
        "XLF",
        "XLE",
        "XLV",
        "XLI",
        "XLP",
        "XLU",
        "SMH",
        "EFA",
        "EEM",
    ),
    "xasset18_2004": (
        "SPY",
        "QQQ",
        "IWM",
        "TLT",
        "IEF",
        "GLD",
        "EFA",
        "EEM",
        "SMH",
        "XLK",
        "XLF",
        "XLE",
        "XLV",
        "XLI",
        "XLP",
        "XLU",
        "XLB",
        "XLY",
    ),
    "sectors_9": DEFAULT_SECTOR_UNIVERSE,
}
DEFAULT_SCREENED_FALLBACK_PANEL = "xasset18_2004"
VALID_TOP_K_SET: tuple[int, ...] = (1, 2, 3, 4, 5, 8, 10)
VALID_COMPARE_OPS: frozenset[str] = frozenset({"lt", "le", "gt", "ge"})
VALID_OBJECTIVES: frozenset[str] = frozenset({"risk_adjusted", "drawdown"})

_OP_WINDOW_RE = re.compile(r"\b(roc|ema|sma|vol|dd|ts_zscore)\s*\(\s*(\d+)\b")
_RS_RE = re.compile(r"\brs\s*\(\s*(\d+)\s*,\s*['\"]?([A-Za-z0-9._\-]{1,24})['\"]?\s*\)")
_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{0,23}$")
_LOCAL_PATH_RE = re.compile(r"(?:/[Uu]sers/|/[Hh]ome/|[A-Za-z]:\\|\.local/)")
_FORBIDDEN_WORDS_RE = re.compile(
    r"\b(buy|sell|order|orders|shares|qty|quantity|notional|account|broker|ibkr)\b",
    re.IGNORECASE,
)


class FactorCapExceededError(RuntimeError):
    """Raised when daily Stage-0 factor screening hits the `<= 64`/day hard cap."""


class FactorCompilerError(RuntimeError):
    """Raised on unsafe transport, invalid payload, or compiler invariant violation."""


def _canonical_hash(obj: Any) -> str:
    encoded = json.dumps(
        obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def normalize_expression(expr: str) -> str:
    return " ".join(str(expr or "").strip().split())


def expression_hash(expr: str) -> str:
    return hashlib.sha256(normalize_expression(expr).encode("utf-8")).hexdigest()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(tmp_path, path)


def _clamp_int(val: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(val)))


def _sanitize_label(raw: str, *, fallback: str, max_len: int = 80) -> str:
    cleaned = _FORBIDDEN_WORDS_RE.sub("", str(raw or ""))
    cleaned = _LOCAL_PATH_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.replace("|", " ").split()).strip()
    if not cleaned:
        return fallback
    else:
        return cleaned[:max_len]


def _pearson_corr_opt(
    xs: Sequence[float | None],
    ys: Sequence[float | None],
    *,
    x_dates: Sequence[str] | None = None,
    y_dates: Sequence[str] | None = None,
) -> float | None:
    pairs: list[tuple[float, float]] = []
    use_dates = (
        x_dates is not None
        and y_dates is not None
        and len(x_dates) == len(xs)
        and len(y_dates) == len(ys)
        and len(x_dates) > 0
    )
    if use_dates:
        assert x_dates is not None and y_dates is not None
        x_map = {str(d): v for d, v in zip(x_dates, xs, strict=True)}
        y_map = {str(d): v for d, v in zip(y_dates, ys, strict=True)}
        for dt in sorted(x_map.keys() & y_map.keys()):
            xv = x_map[dt]
            yv = y_map[dt]
            if (
                xv is not None
                and yv is not None
                and not isinstance(xv, bool)
                and not isinstance(yv, bool)
                and math.isfinite(float(xv))
                and math.isfinite(float(yv))
            ):
                pairs.append((float(xv), float(yv)))
            else:
                pass
    else:
        n_cmp = min(len(xs), len(ys))
        if n_cmp < 20:
            return None
        else:
            pass
        for xv, yv in zip(xs[-n_cmp:], ys[-n_cmp:], strict=True):
            if (
                xv is not None
                and yv is not None
                and not isinstance(xv, bool)
                and not isinstance(yv, bool)
                and math.isfinite(float(xv))
                and math.isfinite(float(yv))
            ):
                pairs.append((float(xv), float(yv)))
            else:
                pass
    if len(pairs) < 20:
        return None
    else:
        pass
    mx = math.fsum(p[0] for p in pairs) / len(pairs)
    my = math.fsum(p[1] for p in pairs) / len(pairs)
    num = 0.0
    vx = 0.0
    vy = 0.0
    for xv, yv in pairs:
        dx = xv - mx
        dy = yv - my
        num += dx * dy
        vx += dx * dx
        vy += dy * dy
    denom = math.sqrt(vx * vy)
    if denom <= 1e-12:
        return None
    else:
        return max(-1.0, min(1.0, num / denom))


# ---------------------------------------------------------------------------
# Factor Registry Management (`<state-dir>/factor_registry.json`)
# ---------------------------------------------------------------------------


def default_factor_registry(utc_date: str) -> dict[str, Any]:
    return {
        "schema_version": REGISTRY_SCHEMA_VERSION,
        "utc_date": utc_date,
        "max_daily_candidates": MAX_DAILY_FACTOR_CANDIDATES,
        "daily_screened_count": 0,
        "factors": [],
        "compiled_strategy_hashes": [],
    }


def load_factor_registry(registry_path: Path, utc_date: str) -> dict[str, Any]:
    """Load persisted factor registry; resets daily screening count on UTC rollover."""
    default_reg = default_factor_registry(utc_date)
    if not registry_path.is_file():
        return default_reg
    else:
        pass
    try:
        raw = json.loads(registry_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default_reg
    if not isinstance(raw, dict):
        return default_reg
    else:
        pass
    raw_factors = raw.get("factors")
    factors = (
        [f for f in raw_factors if isinstance(f, dict)]
        if isinstance(raw_factors, list)
        else []
    )
    raw_compiled = raw.get("compiled_strategy_hashes")
    compiled = (
        [str(h) for h in raw_compiled if str(h)]
        if isinstance(raw_compiled, list)
        else []
    )
    daily_count = (
        max(0, int(raw.get("daily_screened_count") or 0))
        if raw.get("utc_date") == utc_date
        else 0
    )
    return {
        "schema_version": REGISTRY_SCHEMA_VERSION,
        "utc_date": utc_date,
        "max_daily_candidates": MAX_DAILY_FACTOR_CANDIDATES,
        "daily_screened_count": min(daily_count, MAX_DAILY_FACTOR_CANDIDATES),
        "factors": factors[-MAX_REGISTRY_FACTORS:],
        "compiled_strategy_hashes": compiled[-MAX_REGISTRY_FACTORS:],
    }


def save_factor_registry(registry_path: Path, registry: dict[str, Any]) -> None:
    _atomic_write_json(registry_path, registry)


def remaining_daily_budget(registry: Mapping[str, Any]) -> int:
    cap = min(
        MAX_DAILY_FACTOR_CANDIDATES,
        int(registry.get("max_daily_candidates") or MAX_DAILY_FACTOR_CANDIDATES),
    )
    used = max(0, int(registry.get("daily_screened_count") or 0))
    return max(0, cap - used)


def registry_seen_hashes(registry: Mapping[str, Any]) -> set[str]:
    hashes: set[str] = set()
    for entry in registry.get("factors") or []:
        if isinstance(entry, Mapping):
            eh = entry.get("expr_hash") or (
                expression_hash(str(entry["expression"]))
                if entry.get("expression")
                else ""
            )
            if eh:
                hashes.add(str(eh))
            else:
                pass
        else:
            pass
    return hashes


def surviving_registry_returns(
    registry: Mapping[str, Any],
) -> dict[str, list[float | None]]:
    out: dict[str, list[float | None]] = {}
    for entry in registry.get("factors") or []:
        if not isinstance(entry, Mapping) or entry.get("status") != "passed":
            continue
        else:
            pass
        rets = entry.get("mimic_returns")
        eh = str(entry.get("expr_hash") or "")[:12]
        if eh and isinstance(rets, list) and len(rets) >= 20:
            out[eh] = [
                None
                if (v is None or isinstance(v, bool) or not math.isfinite(float(v)))
                else float(v)
                for v in rets
            ]
        else:
            pass
    return out


def _sanitize_symbols(raw_symbols: Sequence[str] | None) -> list[str]:
    if not raw_symbols:
        return []
    else:
        pass
    cleaned: list[str] = []
    seen: set[str] = set()
    for sym in raw_symbols:
        s = str(sym or "").strip().upper()
        if s and _SYMBOL_RE.match(s) and s not in seen:
            seen.add(s)
            cleaned.append(s)
        else:
            pass
    return cleaned


def _opt_finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    else:
        fval = float(val)
        return fval if math.isfinite(fval) else None


def record_screened_factor(
    registry: dict[str, Any],
    *,
    utc_date: str,
    expression: str,
    name: str,
    family: str,
    economic_hypothesis: str,
    strategy3_mapping: Mapping[str, Any] | None,
    screen_result: Mapping[str, Any],
    panel: str | None = None,
    symbols: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Record a screened factor candidate, strictly enforcing the `<= 64`/UTC day hard cap."""
    if registry.get("utc_date") != utc_date:
        registry["utc_date"] = utc_date
        registry["daily_screened_count"] = 0
    else:
        pass
    if remaining_daily_budget(registry) <= 0:
        raise FactorCapExceededError(
            f"Daily factor screening cap ({MAX_DAILY_FACTOR_CANDIDATES}) reached for {utc_date}"
        )
    else:
        pass

    norm_expr = normalize_expression(expression)
    e_hash = expression_hash(norm_expr)
    passed = bool(screen_result.get("passed")) and bool(screen_result.get("valid"))
    raw_mimic = screen_result.get("mimic_returns")
    raw_dates = screen_result.get("mimic_dates")
    mimic_trimmed = (
        [
            None
            if (v is None or isinstance(v, bool) or not math.isfinite(float(v)))
            else round(float(v), 8)
            for v in raw_mimic[-MAX_STORED_MIMIC_RETURNS:]
        ]
        if isinstance(raw_mimic, list)
        else []
    )
    if (
        isinstance(raw_dates, list)
        and isinstance(raw_mimic, list)
        and len(raw_dates) == len(raw_mimic)
        and len(raw_dates) > 0
    ):
        dates_trimmed = [str(d).strip() for d in raw_dates[-MAX_STORED_MIMIC_RETURNS:]]
    else:
        dates_trimmed = []

    raw_panel = panel if panel is not None else screen_result.get("panel")
    panel_str = str(raw_panel or "").strip().lower()
    clean_panel = panel_str if panel_str in PRE_REGISTERED_PANELS else None

    if symbols:
        clean_symbols = _sanitize_symbols(symbols)
    elif isinstance(screen_result.get("symbols"), list):
        clean_symbols = _sanitize_symbols(screen_result["symbols"])
    elif clean_panel is not None:
        clean_symbols = list(PRE_REGISTERED_PANELS[clean_panel])
    else:
        clean_symbols = []

    entry: dict[str, Any] = {
        "expr_hash": e_hash,
        "expression": norm_expr,
        "name": _sanitize_label(name, fallback=f"factor_{e_hash[:8]}"),
        "family": classify_factor_family(norm_expr, family),
        "economic_hypothesis": _sanitize_label(
            economic_hypothesis, fallback="dev_stage0_hypothesis", max_len=240
        ),
        "panel": clean_panel,
        "symbols": clean_symbols,
        "strategy3_mapping": dict(strategy3_mapping)
        if isinstance(strategy3_mapping, Mapping)
        else {},
        "status": "passed" if passed else "rejected",
        "screened_date": utc_date,
        "metrics": {
            "rank_ic_mean": screen_result.get("rank_ic_mean"),
            "rank_ic_ir": screen_result.get("rank_ic_ir"),
            "ts_ic_mean": screen_result.get("ts_ic_mean"),
            "lag1_autocorr": screen_result.get("lag1_autocorr"),
            "max_corr_registry": _opt_finite_float(
                screen_result.get("max_corr_registry")
            ),
            "hac_alpha_t_stat": screen_result.get("hac_alpha_t_stat"),
            "failed_reasons": list(screen_result.get("failed_reasons") or []),
        },
        "mimic_dates": dates_trimmed if passed else [],
        "mimic_returns": mimic_trimmed if passed else [],
    }
    registry["daily_screened_count"] = (
        int(registry.get("daily_screened_count") or 0) + 1
    )
    factors = list(registry.get("factors") or [])
    factors = [
        f for f in factors if isinstance(f, dict) and f.get("expr_hash") != e_hash
    ]
    factors.append(entry)
    registry["factors"] = factors[-MAX_REGISTRY_FACTORS:]
    return entry


# ---------------------------------------------------------------------------
# Factor Family & Parameter Extraction
# ---------------------------------------------------------------------------


def classify_factor_family(expression: str, hint: str | None = None) -> str:
    raw_hint = str(hint or "").strip().lower()
    if raw_hint in VALID_FAMILIES:
        return raw_hint
    elif raw_hint in {"volatility", "vol", "macro", "regime", "drawdown"}:
        return "vol_regime"
    elif raw_hint in {"relative_strength", "rs", "rank", "momentum_cs"}:
        return "cross_sectional"
    elif raw_hint in {"trend_following", "tsmom", "momentum"}:
        return "trend"
    else:
        pass
    low = expression.lower()
    if "cs_rank(" in low or "rs(" in low:
        return "cross_sectional"
    elif "vol(" in low or "dd(" in low:
        return "vol_regime"
    else:
        return "trend"


def extract_factor_params(expression: str) -> dict[str, Any]:
    windows_by_op: dict[str, list[int]] = {}
    for op_name, w_str in _OP_WINDOW_RE.findall(expression):
        windows_by_op.setdefault(op_name, []).append(int(w_str))
    rs_matches = _RS_RE.findall(expression)
    rs_window = int(rs_matches[0][0]) if rs_matches else None
    rs_bench = rs_matches[0][1].strip().upper() if rs_matches else "SPY"
    if not _SYMBOL_RE.match(rs_bench):
        rs_bench = "SPY"
    else:
        pass
    return {
        "windows_by_op": windows_by_op,
        "rs_window": rs_window,
        "rs_bench": rs_bench,
    }


# ---------------------------------------------------------------------------
# Pure-Stdlib HTTP Screening Client (`TB_AGENT_TOKEN` only, zero OOS)
# ---------------------------------------------------------------------------


def _validate_api_url(api_url: str) -> str:
    cleaned = str(api_url or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if (scheme == "https" and bool(host)) or (
        scheme == "http" and host in ("127.0.0.1", "localhost", "::1")
    ):
        return cleaned
    else:
        raise FactorCompilerError(f"Unsafe TradingBoard API URL: {api_url!r}")


def screen_factor_via_api(
    *,
    api_url: str,
    expression: str,
    name: str,
    symbols: Sequence[str] | None = None,
    panel: str | None = None,
    window: int = DEFAULT_SCREEN_WINDOW,
    registry_returns: Mapping[str, Sequence[float | None]] | None = None,
    embargo_sessions: int = 21,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
    environ: Mapping[str, str] | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Call `POST /api/math/factor-screen` strictly using `TB_AGENT_TOKEN` (zero human token)."""
    base = _validate_api_url(api_url)
    env = os.environ if environ is None else environ
    agent_token = str(env.get("TB_AGENT_TOKEN") or "").strip()

    body: dict[str, Any] = {
        "expression": normalize_expression(expression),
        "name": _sanitize_label(name, fallback="candidate"),
        "window": max(80, min(5000, int(window))),
        "embargo_sessions": max(21, int(embargo_sessions)),
        "include_mimic_returns": True,
    }
    if symbols:
        body["symbols"] = [s.strip().upper() for s in symbols if s.strip()]
    elif panel and str(panel).strip().lower() in PRE_REGISTERED_PANELS:
        body["symbols"] = list(PRE_REGISTERED_PANELS[str(panel).strip().lower()])
    else:
        pass
    if registry_returns:
        body["registry_returns"] = {k: list(v) for k, v in registry_returns.items()}
    else:
        pass

    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-TB-Actor": "agent",
    }
    if agent_token:
        headers["Authorization"] = f"Bearer {agent_token}"
    else:
        pass

    req = urllib.request.Request(
        f"{base}/api/math/factor-screen",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    open_fn = urllib.request.urlopen if opener is None else opener
    try:
        with open_fn(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise FactorCompilerError(f"factor-screen HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise FactorCompilerError(f"factor-screen transport error: {exc}") from exc

    try:
        parsed = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise FactorCompilerError(f"Invalid factor-screen JSON: {exc}") from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get("result"), dict):
        raise FactorCompilerError("factor-screen response missing 'result' object")
    else:
        pass
    if parsed.get("oos_accessed") is not False:
        raise FactorCompilerError(
            "OOS seal violation: factor-screen did not report oos_accessed=false"
        )
    else:
        return parsed


# ---------------------------------------------------------------------------
# Deterministic Factor -> Low-DOF `strategy/3` CTA Compiler
# ---------------------------------------------------------------------------


def _build_trend_node(factor: Mapping[str, Any], *, symbol: str) -> dict[str, Any]:
    params = extract_factor_params(str(factor.get("expression") or ""))
    w_op = params["windows_by_op"]
    if "ema" in w_op:
        ws = sorted(set(_clamp_int(w, 2, 252) for w in w_op["ema"]))
        fast = ws[0] if len(ws) >= 2 else _clamp_int(ws[0], 5, 63)
        slow = (
            ws[-1]
            if (len(ws) >= 2 and ws[-1] > fast)
            else _clamp_int(fast * 3, fast + 5, 252)
        )
        if fast >= slow:
            fast = max(2, slow - 10)
        else:
            pass
        return {
            "type": "primitive",
            "kind": "ema_cross",
            "symbol": symbol,
            "fast": fast,
            "slow": slow,
        }
    elif "sma" in w_op:
        w = _clamp_int(w_op["sma"][0], 20, 252)
        return {
            "type": "primitive",
            "kind": "close_above_sma",
            "symbol": symbol,
            "window": w,
        }
    elif "roc" in w_op:
        lb = _clamp_int(w_op["roc"][0], 21, 252)
        return {
            "type": "primitive",
            "kind": "tsmom",
            "symbol": symbol,
            "lookback": lb,
            "skip_days": 0 if lb <= 63 else 21,
        }
    else:
        return {
            "type": "primitive",
            "kind": "tsmom",
            "symbol": symbol,
            "lookback": 126,
            "skip_days": 0,
        }


def _build_vol_regime_node(factor: Mapping[str, Any]) -> dict[str, Any]:
    expr_low = str(factor.get("expression") or "").lower()
    params = extract_factor_params(str(factor.get("expression") or ""))
    w_op = params["windows_by_op"]
    mapping = factor.get("strategy3_mapping")
    hint = mapping if isinstance(mapping, Mapping) else {}
    raw_op = str(hint.get("op") or "").strip().lower()
    raw_thresh = hint.get("threshold_pct")
    if "dd(" in expr_low and "vol(" not in expr_low:
        w = _clamp_int(w_op.get("dd", [63])[0], 20, 252)
        op = raw_op if raw_op in VALID_COMPARE_OPS else "gt"
        thresh = -15
        if isinstance(raw_thresh, (int, float)) and not isinstance(raw_thresh, bool):
            val = float(raw_thresh)
            if math.isfinite(val):
                cand = int(round(val))
                if -40 <= cand <= -3:
                    thresh = cand
                else:
                    pass
            else:
                pass
        else:
            pass
        return {
            "type": "primitive",
            "kind": "drawdown_from_high",
            "symbol": "SPY",
            "window": w,
            "op": op,
            "threshold_pct": thresh,
        }
    else:
        w = _clamp_int(w_op.get("vol", [20])[0], 10, 126)
        op = raw_op if raw_op in VALID_COMPARE_OPS else "lt"
        thresh = 25
        if isinstance(raw_thresh, (int, float)) and not isinstance(raw_thresh, bool):
            val = float(raw_thresh)
            if math.isfinite(val):
                cand = int(round(val))
                if 10 <= cand <= 60:
                    thresh = cand
                else:
                    pass
            else:
                pass
        else:
            pass
        return {
            "type": "primitive",
            "kind": "realized_vol",
            "symbol": "SPY",
            "window": w,
            "op": op,
            "threshold_pct": thresh,
        }


def _choose_top_k(n_universe: int) -> int:
    target = max(1, min(3, n_universe))
    eligible = [k for k in VALID_TOP_K_SET if k <= target]
    return eligible[-1] if eligible else 1


def _check_factor_lowerable(factor: Mapping[str, Any]) -> str | None:
    """Fail-closed faithfulness check for lowering a factor expression into `strategy/3`."""
    expr = normalize_expression(str(factor.get("expression") or ""))
    if not expr:
        return "empty_expression"
    else:
        pass
    low = expr.lower()
    fam = str(factor.get("family") or "")
    hint = (
        factor.get("strategy3_mapping")
        if isinstance(factor.get("strategy3_mapping"), Mapping)
        else {}
    )

    if "ts_zscore(" in low:
        return "unsupported_op_ts_zscore"
    elif "clip(" in low:
        return "unsupported_op_clip"
    else:
        pass

    if (
        "sizing_mode" in hint
        and str(hint["sizing_mode"]).strip().lower() not in VALID_SIZING_MODES
    ):
        return "invalid_sizing_mode_hint"
    elif (
        "cadence" in hint and str(hint["cadence"]).strip().lower() not in VALID_CADENCES
    ):
        return "invalid_cadence_hint"
    elif (
        "defensive_asset" in hint
        and str(hint["defensive_asset"]).strip().upper() not in VALID_DEFENSIVE_ASSETS
    ):
        return "invalid_defensive_asset_hint"
    else:
        pass

    params = extract_factor_params(expr)
    w_op = params["windows_by_op"]
    has_vol_div = bool(re.search(r"/\s*\(?\s*vol\s*\(", low))

    if fam == "trend":
        if has_vol_div:
            return "unexpressible_vol_scaling"
        elif any(tok in low for tok in ("vol(", "dd(", "cs_rank(", "rs(")):
            return "unsupported_mixed_operator"
        else:
            pass
        present_ops = [op for op in ("ema", "sma", "roc") if op in w_op]
        if len(present_ops) != 1:
            return (
                "unsupported_mixed_trend_ops"
                if len(present_ops) > 1
                else "unsupported_trend_expr"
            )
        else:
            pass
        op_name = present_ops[0]
        ws = w_op[op_name]
        if op_name == "ema":
            if len(set(ws)) < 2 or any(w < 2 or w > 252 for w in ws):
                return "unsupported_ema_windows"
            else:
                return None
        elif op_name == "sma":
            if len(set(ws)) != 1 or any(w < 20 or w > 252 for w in ws):
                return "unsupported_sma_windows"
            else:
                return None
        else:
            if len(ws) != 1:
                return "unsupported_multi_roc"
            elif ws[0] < 21 or ws[0] > 252:
                return "unsupported_short_roc_window"
            else:
                return None
    elif fam == "vol_regime":
        if any(tok in low for tok in ("cs_rank(", "rs(", "roc(", "ema(", "sma(")):
            return "unsupported_mixed_operator"
        elif "dd(" in low and "vol(" in low:
            return "unsupported_mixed_dd_vol"
        else:
            pass
        if "op" in hint and str(hint["op"]).strip().lower() not in VALID_COMPARE_OPS:
            return "invalid_op_hint"
        else:
            pass
        if "dd(" in low:
            dd_ws = w_op.get("dd", [])
            if len(dd_ws) != 1 or dd_ws[0] < 20 or dd_ws[0] > 252:
                return "unsupported_dd_window"
            else:
                pass
            if "threshold_pct" in hint:
                t_val = _opt_finite_float(hint["threshold_pct"])
                if t_val is None or not (-40 <= int(round(t_val)) <= -3):
                    return "invalid_threshold_hint"
                else:
                    return None
            else:
                return None
        elif "vol(" in low:
            vol_ws = w_op.get("vol", [])
            if not vol_ws or any(w < 10 or w > 126 for w in vol_ws):
                return "unsupported_vol_window"
            else:
                pass
            if len(vol_ws) > 1:
                has_explicit_op = (
                    str(hint.get("op") or "").strip().lower() in VALID_COMPARE_OPS
                )
                t_val = _opt_finite_float(hint.get("threshold_pct"))
                has_explicit_thresh = (
                    t_val is not None and 10 <= int(round(t_val)) <= 60
                )
                if not (has_explicit_op and has_explicit_thresh):
                    return "unsupported_vol_ratio_without_threshold"
                else:
                    pass
            else:
                pass
            if "threshold_pct" in hint:
                t_val = _opt_finite_float(hint["threshold_pct"])
                if t_val is None or not (10 <= int(round(t_val)) <= 60):
                    return "invalid_threshold_hint"
                else:
                    return None
            else:
                return None
        else:
            return "unsupported_vol_regime_expr"
    else:
        if has_vol_div:
            return "unexpressible_vol_scaling"
        elif any(tok in low for tok in ("vol(", "dd(", "ema(", "sma(")):
            return "unsupported_mixed_operator"
        elif re.search(r"^\s*-\s*cs_rank\b", low):
            return "unsupported_inverted_cs_rank"
        else:
            pass
        n_roc = len(re.findall(r"\broc\s*\(", low))
        n_rs = len(re.findall(r"\brs\s*\(", low))
        if n_roc > 0 and n_rs > 0:
            return "unsupported_mixed_cs_ops"
        elif n_roc > 1 or n_rs > 1:
            return "unsupported_multi_horizon_cs"
        elif n_roc == 0 and n_rs == 0:
            return "unsupported_cs_expr"
        elif n_roc == 1:
            roc_ws = w_op.get("roc", [])
            if not roc_ws or roc_ws[0] < 20 or roc_ws[0] > 252:
                return "unsupported_cs_window"
            else:
                return None
        else:
            rs_w = params["rs_window"]
            if rs_w is None or rs_w < 20 or rs_w > 252:
                return "unsupported_cs_window"
            else:
                return None


def _factor_screened_symbols(factor: Mapping[str, Any]) -> list[str]:
    raw_syms = factor.get("symbols")
    if isinstance(raw_syms, list) and raw_syms:
        cleaned = _sanitize_symbols(raw_syms)
        if cleaned:
            return cleaned
        else:
            pass
    else:
        pass
    raw_panel = str(factor.get("panel") or "").strip().lower()
    if raw_panel in PRE_REGISTERED_PANELS:
        return list(PRE_REGISTERED_PANELS[raw_panel])
    else:
        return []


def _combo_is_orthogonal(combo: Sequence[Mapping[str, Any]]) -> bool:
    for a, b in itertools.combinations(combo, 2):
        ra = a.get("mimic_returns")
        rb = b.get("mimic_returns")
        if (
            isinstance(ra, list)
            and isinstance(rb, list)
            and len(ra) >= 20
            and len(rb) >= 20
        ):
            da = (
                a.get("mimic_dates") if isinstance(a.get("mimic_dates"), list) else None
            )
            db = (
                b.get("mimic_dates") if isinstance(b.get("mimic_dates"), list) else None
            )
            corr = _pearson_corr_opt(ra, rb, x_dates=da, y_dates=db)
            if corr is not None and abs(corr) >= MAX_ORTH_CORR:
                return False
            else:
                pass
        else:
            pass
    return True


def _pick_mapping_str(
    combo: Sequence[Mapping[str, Any]],
    key: str,
    valid: Sequence[str] | frozenset[str],
    default: str,
    *,
    upper: bool = False,
) -> str:
    for f_item in combo:
        f_map = f_item.get("strategy3_mapping")
        if isinstance(f_map, Mapping):
            raw_val = str(f_map.get(key) or "").strip()
            norm_val = raw_val.upper() if upper else raw_val.lower()
            if norm_val in valid:
                return norm_val
            else:
                pass
        else:
            pass
    return default


def _pick_exposure_ladder(combo: Sequence[Mapping[str, Any]]) -> list[float]:
    for f_item in combo:
        f_map = f_item.get("strategy3_mapping")
        if isinstance(f_map, Mapping) and isinstance(
            f_map.get("exposure_ladder"), list
        ):
            raw = f_map["exposure_ladder"]
            if len(raw) == 2:
                vals: list[float] = []
                ok = True
                for item in raw:
                    fv = _opt_finite_float(item)
                    if fv is None or not (0.0 <= fv <= 1.0):
                        ok = False
                        break
                    else:
                        vals.append(round(fv, 2))
                if ok and vals[0] != vals[1]:
                    return vals
                else:
                    pass
            else:
                pass
        else:
            pass
    return [0.5, 1.0]


def compile_factors_with_diagnostics(
    surviving_factors: Sequence[Mapping[str, Any]],
    *,
    max_combos: int = 3,
    utc_date: str = "2026-01-01",
    universe: Sequence[str] | None = None,
    defensive_asset: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Compile 1-3 surviving orthogonal factors into `strategy/3` specs with skip diagnostics."""
    _ = utc_date
    if max_combos < 1:
        return [], []
    else:
        pass

    skipped: list[dict[str, str]] = []
    by_family: dict[str, list[dict[str, Any]]] = {fam: [] for fam in VALID_FAMILIES}
    for raw in surviving_factors:
        if not isinstance(raw, Mapping):
            continue
        else:
            pass
        if raw.get("status") not in (None, "passed"):
            continue
        else:
            pass
        expr = normalize_expression(str(raw.get("expression") or ""))
        if not expr:
            continue
        else:
            pass
        fam = classify_factor_family(expr, str(raw.get("family") or ""))
        entry = dict(raw)
        entry["expression"] = expr
        entry["family"] = fam
        reason = _check_factor_lowerable(entry)
        if reason is not None:
            skipped.append(
                {
                    "expr_hash": str(entry.get("expr_hash") or expression_hash(expr)),
                    "expression": expr,
                    "family": fam,
                    "reason": reason,
                }
            )
            continue
        else:
            pass
        by_family[fam].append(entry)

    # Stable deterministic ordering inside each family by expr_hash / expression.
    for fam in VALID_FAMILIES:
        by_family[fam].sort(
            key=lambda item: (str(item.get("expr_hash") or ""), item["expression"])
        )

    candidate_combos: list[tuple[dict[str, Any], ...]] = []
    trends = by_family["trend"]
    vols = by_family["vol_regime"]
    css = by_family["cross_sectional"]

    # Prefer 3-family orthogonal combos, then 2-family combos, then single-factor paths.
    for t_f, v_f, c_f in itertools.product(trends, vols, css):
        candidate_combos.append((t_f, v_f, c_f))
    for pair in (
        itertools.product(trends, vols),
        itertools.product(trends, css),
        itertools.product(vols, css),
    ):
        for combo_pair in pair:
            candidate_combos.append(combo_pair)
    for t_f in trends:
        candidate_combos.append((t_f,))
    for v_f in vols:
        candidate_combos.append((v_f,))
    for c_f in css:
        candidate_combos.append((c_f,))

    specs: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()
    explicit_universe = _sanitize_symbols(universe) if universe else []

    for combo in candidate_combos:
        if len(specs) >= max_combos:
            break
        else:
            pass
        if not _combo_is_orthogonal(combo):
            continue
        else:
            pass

        fam_map = {f["family"]: f for f in combo}
        has_cs = "cross_sectional" in fam_map
        has_vol = "vol_regime" in fam_map
        has_trend = "trend" in fam_map

        # Pure single cross-sectional factor cannot be compiled faithfully without inventing a gate.
        if has_cs and not has_vol and not has_trend:
            c_only = fam_map["cross_sectional"]
            skipped.append(
                {
                    "expr_hash": str(
                        c_only.get("expr_hash") or expression_hash(c_only["expression"])
                    ),
                    "expression": c_only["expression"],
                    "family": "cross_sectional",
                    "reason": "cs_requires_regime_partner",
                }
            )
            continue
        else:
            pass

        chosen_def = (
            defensive_asset.strip().upper()
            if (
                defensive_asset
                and defensive_asset.strip().upper() in VALID_DEFENSIVE_ASSETS
            )
            else _pick_mapping_str(
                combo,
                "defensive_asset",
                VALID_DEFENSIVE_ASSETS,
                DEFAULT_DEFENSIVE_ASSET,
                upper=True,
            )
        )
        if explicit_universe:
            base_u = list(explicit_universe)
        else:
            screened_sets = [
                set(syms) for f in combo if (syms := _factor_screened_symbols(f))
            ]
            if screened_sets:
                shared = set.intersection(*screened_sets)
                base_u = sorted(shared)
            else:
                base_u = list(PRE_REGISTERED_PANELS[DEFAULT_SCREENED_FALLBACK_PANEL])
        final_u = sorted({s for s in base_u if s != chosen_def})
        if len(final_u) < 2:
            skipped.append(
                {
                    "expr_hash": _canonical_hash([f["expression"] for f in combo]),
                    "expression": " + ".join(f["expression"] for f in combo),
                    "family": "+".join(f["family"] for f in combo),
                    "reason": "incompatible_screened_universes",
                }
            )
            continue
        else:
            pass

        # Regime & selection blocks (never invent unscreened filters; never use $leg in regime).
        filter_node: dict[str, Any] | None = None
        if has_vol and has_trend:
            regime_node = _build_vol_regime_node(fam_map["vol_regime"])
            filter_node = _build_trend_node(fam_map["trend"], symbol="$leg")
            category = "cross_sectional" if has_cs else "volatility_managed"
        elif has_vol:
            regime_node = _build_vol_regime_node(fam_map["vol_regime"])
            filter_node = None
            category = "cross_sectional" if has_cs else "volatility_managed"
        else:
            regime_node = _build_trend_node(fam_map["trend"], symbol="SPY")
            filter_node = _build_trend_node(fam_map["trend"], symbol="$leg")
            category = "cross_sectional" if has_cs else "trend_following"

        selection: dict[str, Any] = {}
        if filter_node is not None:
            selection["filter_signal"] = filter_node
        else:
            pass
        if has_cs:
            cs_params = extract_factor_params(fam_map["cross_sectional"]["expression"])
            cs_w = cs_params["rs_window"]
            if cs_w is None:
                cs_w = cs_params["windows_by_op"].get("roc", [126])[0]
            else:
                pass
            rank_bench = cs_params["rs_bench"]
            selection["rank_by_rel_strength_benchmark"] = rank_bench
            selection["rank_window"] = _clamp_int(cs_w, 20, 252)
            selection["top_k"] = _choose_top_k(len(final_u))
            selection["exit_rank_buffer"] = 2
        else:
            pass

        sizing_mode = _pick_mapping_str(
            combo, "sizing_mode", VALID_SIZING_MODES, DEFAULT_SIZING_MODE
        )
        if sizing_mode in ("cov_vol_target", "vol_target"):
            sizing: dict[str, Any] = {
                "mode": sizing_mode,
                "vol_window": 60,
                "target_vol_pct": 12,
                "max_single_weight": 0.35,
            }
        else:
            sizing = {
                "mode": "inv_vol",
                "vol_window": 60,
                "max_single_weight": 0.35,
            }

        cadence = _pick_mapping_str(combo, "cadence", VALID_CADENCES, DEFAULT_CADENCE)
        objective_enum = _pick_mapping_str(
            combo, "objective_enum", VALID_OBJECTIVES, "risk_adjusted"
        )
        exposure_ladder = _pick_exposure_ladder(combo)
        expr_tags = " + ".join(f"{f['family']}:{f['expression']}" for f in combo)
        combo_sig = _canonical_hash([f["expression"] for f in combo])[:8]
        spec: dict[str, Any] = {
            "schema_version": "strategy/3",
            "name": _sanitize_label(
                f"Factor CTA {combo_sig}",
                fallback=f"Factor CTA {combo_sig}",
            ),
            "description": _sanitize_label(
                f"Compiled Stage-0 orthogonal factor CTA ({expr_tags}); "
                f"Dev-only low-DOF template with {cadence} rebalance and {chosen_def} defense.",
                fallback="Compiled Stage-0 orthogonal factor CTA template.",
                max_len=240,
            ),
            "category": category,
            "objective_enum": objective_enum,
            "return_basis": "total_return",
            "universe": {"symbols": final_u},
            "regime": {
                "mode": "signal",
                "signal": regime_node,
                "exposure_ladder": exposure_ladder,
            },
            "selection": selection,
            "sizing": sizing,
            "stops": {"mode": "none"},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "US3M",
                "commission_bps": 1.0,
                "spread_bps": 2.0,
                "slippage_bps": 3.0,
                "rebalance_cadence": cadence,
                "rebalance_band": 0.05,
                "defensive_asset": chosen_def,
            },
            "risk_limits": {"max_tolerable_dd_pct": 0.25},
        }
        s_hash = _canonical_hash(spec)
        if s_hash not in seen_hashes:
            seen_hashes.add(s_hash)
            specs.append(spec)
        else:
            pass
    return specs, skipped


def compile_factors_to_strategy3(
    surviving_factors: Sequence[Mapping[str, Any]],
    *,
    max_combos: int = 3,
    utc_date: str = "2026-01-01",
    universe: Sequence[str] | None = None,
    defensive_asset: str | None = None,
) -> list[dict[str, Any]]:
    """Deterministically compile 1-3 surviving orthogonal factors into `strategy/3` specs."""
    specs, _ = compile_factors_with_diagnostics(
        surviving_factors,
        max_combos=max_combos,
        utc_date=utc_date,
        universe=universe,
        defensive_asset=defensive_asset,
    )
    return specs
