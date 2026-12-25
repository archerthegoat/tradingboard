#!/usr/bin/env python3
"""DeepSeek R&D Agent for TradingBoard 7x24 Loop (b) (`--mode generate|critic`).

Pure Python 3.12 stdlib (`BARE_IF_LIMIT = 0`), zero secrets, zero OOS access:
- Reads DeepSeek API key from `DEEPSEEK_KEY_FILE` (preferred `chmod 600` file preserved by
  `ops/research/loop_b_runner.py::_scrubbed_agent_env`) or fallback `DEEPSEEK_API_KEY`.
- Supports configurable `DEEPSEEK_API_BASE` (default `https://api.deepseek.com`),
  `DEEPSEEK_FAST_MODEL` (default `deepseek-chat`), and `DEEPSEEK_DEEP_MODEL` (default
  `deepseek-reasoner`) for seamless DeepSeek V4 upgrades.
- `--mode generate` (`TB_RESEARCH_GENERATOR_CMD`): reads `$TB_QUEUE_DIR`, reference
  `examples/strategies/*.json`, and prior 7d `$TB_STATE_DIR/inbox/*.json` failure deltas,
  calls DeepSeek JSON mode to emit 3-5 bounded low-DOF `strategy/3` specs into
  `$TB_QUEUE_DIR/strategies/`.
- `--mode critic` (`TB_RESEARCH_CRITIC_CMD`): Role-3 zero-context falsifier reading
  `$TB_CRITIC_INPUT_JSON` (or stdin) with ZERO `TB_AGENT_TOKEN` / ZERO TradingBoard calls,
  calls DeepSeek deep model, and emits structured `{verdict, memo, fatal_flaws, ...}` JSON.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_API_BASE = "https://api.deepseek.com"
DEFAULT_FAST_MODEL = "deepseek-chat"
DEFAULT_DEEP_MODEL = "deepseek-reasoner"
DEFAULT_TIMEOUT = 120.0

_INBOX_FILE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}\.json$")
_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{0,23}$")
_LOCAL_PATH_RE = re.compile(r"(?:/[Uu]sers/|/[Hh]ome/|[A-Za-z]:\\|\.local/)")
_FORBIDDEN_WORDS_RE = re.compile(
    r"\b(buy|sell|order|orders|shares|qty|quantity|notional|account|broker|ibkr)\b",
    re.IGNORECASE,
)

_VALID_CATEGORIES: frozenset[str] = frozenset(
    {
        "event_composition",
        "trend_following",
        "volatility_managed",
        "cross_sectional",
        "dip_buy",
        "custom",
    }
)
_VALID_OBJECTIVES: frozenset[str] = frozenset({"risk_adjusted", "drawdown", "dip_buy"})
_VALID_RETURN_BASES: frozenset[str] = frozenset({"total_return", "price_return_only"})
_VALID_VERDICTS: frozenset[str] = frozenset(
    {"pass_with_caution", "caution", "reject_thesis", "reviewed"}
)
_VALID_FACTOR_FAMILIES: frozenset[str] = frozenset({"trend", "vol_regime", "cross_sectional"})
_MAX_FACTOR_AST_DEPTH = 4
_MAX_FACTOR_AST_NODES = 12
_PRICE_WINDOW_OPS: frozenset[str] = frozenset({"roc", "ema", "sma", "vol", "dd"})
_ALLOWED_FACTOR_OPS: frozenset[str] = _PRICE_WINDOW_OPS | {"rs", "ts_zscore", "cs_rank", "clip"}
_FORBIDDEN_EXPR_TOKENS_RE = re.compile(
    r"(__|import|lambda|exec|eval|open|getattr|setattr|delattr|globals|locals|\[|\])",
    re.IGNORECASE,
)

_FACTOR_PROPOSE_SYSTEM_PROMPT = (
    "You are an independent Stage-0 quantitative factor researcher for TradingBoard Loop (b). "
    "You work strictly on Dev hypotheses (`oos_accessed=false`). Emit ONLY valid JSON matching "
    '`{"factors": [<5 to 8 bounded causal factor objects>]}`.\n'
    "Closed algebraic grammar (max AST depth 4, max AST nodes 12, ZERO eval/Python):\n"
    "- Operators: `roc(w)`, `ema(w)`, `sma(w)`, `vol(w)`, `dd(w)`, `rs(w, bench)`, "
    "`ts_zscore(expr, w)`, `cs_rank(expr)`, `clip(expr, lo, hi)`, binary `+ - * /`.\n"
    "- Integer window bounds: `1 <= w <= 504` for `roc`, `2 <= w <= 504` otherwise.\n"
    "- `rs(w, bench)` benchmark rule: `bench` MUST be a benchmark ETF ticker symbol identifier "
    "or quoted string such as `'SPY'`, `'QQQ'`, `'IWM'`, or `'TLT'` "
    "(NEVER an integer window like `rs(63, 252)`).\n"
    "- Depth budget rule: EVERY unary/binary operator and function call adds +1 depth "
    "(root=1, max depth=4, max nodes=12). For example, "
    "`cs_rank(roc(126) / (vol(126) + 1)) - cs_rank(vol(21))` is depth 5 (INVALID); "
    "keep outer expressions flat like `cs_rank(roc(126) / vol(126))` (depth 3) or "
    "`-cs_rank(vol(21))` (depth 3).\n"
    "- Sign orientation rule: Stage-0 screening checks positive `rank_ic_ir >= 0.40` and "
    "positive `hac_alpha_t_stat > 1.5`. Whenever an economic hypothesis expects a negative "
    "relationship (e.g., lower volatility or shallower drawdown outperforms), orient the sign "
    "so higher factor score predicts higher forward returns.\n"
    "- Operator Unit & Sign Table (CRITICAL — do NOT mis-scale or invert):\n"
    "  * `roc(w)`: decimal fractional return (e.g., `0.10` = +10%).\n"
    "  * `ema(w)` / `sma(w)`: raw price level "
    "(use dimensionless ratio like `ema(21) / ema(126) - 1`).\n"
    "  * `vol(w)`: positive annualized PERCENTAGE (median ~16.2; NEVER write `/(vol(w) + 1)` — "
    "use `/ vol(w)` or `-(vol(21) / vol(126))`).\n"
    "  * `dd(w)`: NON-POSITIVE drawdown percentage in `[-100, 0]` "
    "(`0` = at high, `-20` = 20% off high; "
    "shallower drawdown = HIGHER `dd(w)`, so `+cs_rank(dd(126))` favors shallowest drawdowns and "
    "`-cs_rank(dd(126))` favors deepest crashes!).\n"
    "  * `rs(w, bench)`: relative strength ratio (`symbol / bench`).\n"
    '- Pre-registered full-history panels: optionally set `"panel"` to `"cross_asset_19"` '
    '(19 liquid ETFs) or `"sectors_9"` '
    "(9 full-history 2003-2022 SPDR sectors; no `XLC`, no single stocks).\n"
    "Each factor object MUST contain:\n"
    '- `"name"`: concise descriptive label (no trade-order verbs)\n'
    '- `"expression"`: valid expression in the closed grammar (<= 256 chars)\n'
    '- `"family"`: one of `"trend"`, `"vol_regime"`, `"cross_sectional"`\n'
    '- `"economic_hypothesis"`: concise economic mechanism & expected sign\n'
    '- `"strategy3_mapping"`: JSON object hinting how it lowers to strategy/3 primitives\n'
    "Do NOT repeat any expression already listed in prior accepted/rejected registry entries "
    "or mirror recently failed 7-day Loop (b) inbox ideas. Never include local paths or "
    "trade-order verbs (buy/sell/order/shares/account/broker)."
)

_REQUIRED_STRATEGY_KEYS: frozenset[str] = frozenset(
    {
        "schema_version",
        "name",
        "description",
        "category",
        "objective_enum",
        "return_basis",
        "universe",
        "regime",
        "sizing",
        "stops",
        "execution",
        "risk_limits",
    }
)

_GENERATOR_SYSTEM_PROMPT = (
    "You are an independent quantitative strategy hypothesis generator for TradingBoard Loop (b). "
    "You work strictly on Dev hypotheses (`oos_accessed=false`). Emit ONLY valid JSON matching "
    '`{"strategies": [<3 to 5 bounded low-DOF strategy/3 objects>]}`.\n'
    "Strict rules:\n"
    '1. Every strategy MUST use `schema_version: "strategy/3"`, `execution.fill_convention: '
    '"next_open"`, realistic transaction costs (`commission_bps >= 1.0`, `spread_bps >= 1.0`, '
    "`slippage_bps >= 1.0`), and `risk_limits.max_tolerable_dd_pct` in `[0.12, 0.30]`.\n"
    "2. Allowed exact enums (any other value fails `rc=10` validation):\n"
    "   - `primitive.kind`: `close_above_sma`, `ema_cross`, `tsmom`, `donchian_breakout`, "
    "`realized_vol`, `atr`, `drawdown_from_high`, `rel_strength`, `event_ref`, "
    "`series_level`, `series_percentile`.\n"
    "   - `op`: `gt`, `ge`, `lt`, `le`.\n"
    "   - `combine`: `and`, `or`, `not`, `k_of_n`.\n"
    "   - `sizing.mode`: `single_asset`, `equal_weight`, `inv_vol`, `vol_target`, "
    "`cov_vol_target`, `atr_risk`.\n"
    "   - `stops.mode`: `none`, `atr_trail`, `fixed_dd_stop`.\n"
    "   - `execution.rebalance_cadence`: `daily`, `weekly`, `monthly`.\n"
    "3. Keep degrees of freedom LOW (1-3 orthogonal primitives, clean liquid ETF universe like "
    "SPY, QQQ, IWM, TLT, IEF, SHY, GLD, XLB..XLY). Avoid over-parameterized curves.\n"
    "4. Learn from prior 7-day Stage-1/Stage-2 failure deltas: do NOT repeat already-tested "
    "spec names, diversify away from crowded `family_counts`, "
    "and fix any prior `validation_errors`.\n"
    "5. Never include trade-order verbs (buy/sell/order/shares/account/broker) or filesystem paths."
)

_CRITIC_SYSTEM_PROMPT = (
    "You are Role-3, a zero-context adversarial falsifier reviewing a TradingBoard Loop (b) "
    "promote-ready Dev candidate BEFORE any human unseals OOS. You have ZERO access to OOS or "
    "TradingBoard APIs. Be skeptical, concise, and mathematically concrete.\n"
    "You MUST output a single valid JSON object with keys:\n"
    '- `"verdict"`: one of `"pass_with_caution"`, `"caution"`, `"reject_thesis"`\n'
    '- `"memo"`: concise Chinese counter-thesis memo (<= 1200 chars) covering all 4 mandatory '
    "questions\n"
    '- `"fatal_flaws"`: JSON array of concrete failure modes or statistical red flags (empty list '
    "if none)\n"
    '- `"failure_regime"`: market regime where this hypothesis breaks down\n'
    '- `"crisis_tail_pain"`: crisis drawdown / tail-pain critique\n'
    '- `"pseudo_diversification"`: hidden factor overlap or beta disguise critique\n'
    '- `"observable_kill_switch"`: objective observable condition to retire the hypothesis'
)


class ResearchAgentError(RuntimeError):
    """Raised on configuration, validation, or DeepSeek upstream errors."""


def _canonical_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)


def resolve_deepseek_key(environ: dict[str, str] | None = None) -> str:
    """Resolve DeepSeek API key strictly from `DEEPSEEK_KEY_FILE` (preferred) or env fallback."""
    env = os.environ if environ is None else environ
    key_file_raw = str(env.get("DEEPSEEK_KEY_FILE") or "").strip()
    if key_file_raw:
        key_path = Path(key_file_raw)
        if not key_path.is_file():
            raise ResearchAgentError(f"DEEPSEEK_KEY_FILE not found: {key_file_raw}")
        else:
            pass
        for line in key_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                return stripped
            else:
                pass
        raise ResearchAgentError("DEEPSEEK_KEY_FILE is empty")
    else:
        pass
    raw_key = str(env.get("DEEPSEEK_API_KEY") or "").strip()
    if raw_key:
        return raw_key
    else:
        raise ResearchAgentError(
            "DeepSeek API key missing: configure DEEPSEEK_KEY_FILE (preferred) or DEEPSEEK_API_KEY"
        )


def _resolve_api_base(environ: dict[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    raw = str(env.get("DEEPSEEK_API_BASE") or DEFAULT_API_BASE).strip().rstrip("/")
    if not raw:
        return DEFAULT_API_BASE
    else:
        pass
    parsed = urllib.parse.urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if (scheme == "https" and bool(host)) or (
        scheme == "http" and host in ("127.0.0.1", "localhost", "::1")
    ):
        return raw
    else:
        raise ResearchAgentError(f"Unsafe DEEPSEEK_API_BASE: {raw!r}")


def _completions_url(api_base: str) -> str:
    base = api_base.rstrip("/")
    if base.endswith("/v1"):
        return f"{base}/chat/completions"
    else:
        return f"{base}/v1/chat/completions"


def call_deepseek_json(
    *,
    messages: list[dict[str, str]],
    model: str,
    api_key: str,
    api_base: str,
    use_json_format: bool = True,
    temperature: float | None = None,
    max_tokens: int = 4096,
    timeout: float = DEFAULT_TIMEOUT,
    opener: Callable[..., Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Call OpenAI-compatible DeepSeek `/v1/chat/completions` and return `(content, usage)`."""
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "max_tokens": max(256, int(max_tokens)),
    }
    if temperature is not None:
        body["temperature"] = float(temperature)
    else:
        pass
    if use_json_format:
        body["response_format"] = {"type": "json_object"}
    else:
        pass

    req = urllib.request.Request(
        _completions_url(api_base),
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "TradingBoard-LoopB-Agent/7.0",
        },
        method="POST",
    )
    open_fn = urllib.request.urlopen if opener is None else opener
    try:
        with open_fn(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise ResearchAgentError(f"DeepSeek HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise ResearchAgentError(f"DeepSeek transport error: {exc}") from exc

    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except ValueError as exc:
        raise ResearchAgentError(f"DeepSeek returned invalid JSON envelope: {exc}") from exc

    choices = parsed.get("choices") if isinstance(parsed, dict) else None
    if not isinstance(choices, list) or not choices:
        raise ResearchAgentError("DeepSeek response missing choices")
    else:
        pass
    first = choices[0] if isinstance(choices[0], dict) else {}
    msg = first.get("message") if isinstance(first.get("message"), dict) else {}
    content = str(msg.get("content") or "").strip()
    usage = parsed.get("usage") if isinstance(parsed.get("usage"), dict) else {}
    if not content:
        raise ResearchAgentError("DeepSeek returned empty completion content")
    else:
        return content, usage


def _extract_json_payload(raw_text: str) -> Any:
    """Parse JSON from raw completion text, tolerating optional markdown ```json fences."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 3 and lines[-1].strip() == "```":
            cleaned = "\n".join(lines[1:-1]).strip()
        else:
            pass
    else:
        pass
    try:
        return json.loads(cleaned)
    except ValueError:
        pass
    first_brace = cleaned.find("{")
    last_brace = cleaned.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        return json.loads(cleaned[first_brace : last_brace + 1])
    else:
        raise ResearchAgentError("DeepSeek completion did not contain a valid JSON object")


# ---------------------------------------------------------------------------
# Mode 1: Generator (`--mode generate`)
# ---------------------------------------------------------------------------


def load_example_strategies(examples_dir: Path, *, limit: int = 6) -> list[dict[str, Any]]:
    if not examples_dir.is_dir():
        return []
    else:
        pass
    loaded: list[dict[str, Any]] = []
    for path in sorted(examples_dir.glob("*.json"))[:limit]:
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(obj, dict) and obj.get("schema_version") == "strategy/3":
            loaded.append(obj)
        else:
            pass
    return loaded


def load_prior_inbox_deltas(state_dir: Path | None, *, days: int = 7) -> dict[str, Any]:
    """Summarize prior 7d Loop (b) inbox failure deltas & seen spec hashes."""
    summary: dict[str, Any] = {
        "days_loaded": 0,
        "seen_hashes": [],
        "prior_names": [],
        "family_counts": {},
        "stage1_rejections": [],
        "stage2_failures": [],
        "validation_errors": [],
        "recent_survivors": [],
    }
    if state_dir is None:
        return summary
    else:
        pass
    inbox_dir = state_dir / "inbox"
    if not inbox_dir.is_dir():
        return summary
    else:
        pass

    resolved_root = inbox_dir.resolve()
    files: list[Path] = []
    for entry in inbox_dir.iterdir():
        if not _INBOX_FILE_RE.match(entry.name):
            continue
        else:
            pass
        try:
            resolved_entry = entry.resolve()
        except OSError:
            continue
        if resolved_entry.is_relative_to(resolved_root) and resolved_entry.is_file():
            files.append(entry)
        else:
            pass

    files.sort(key=lambda p: p.name, reverse=True)
    seen_hashes: set[str] = set()
    prior_names: set[str] = set()
    family_counts: dict[str, int] = {}

    def _bump_family(qd_obj: dict[str, Any]) -> str:
        fam = str(qd_obj.get("hypothesis_family") or "").strip()
        if fam:
            family_counts[fam] = family_counts.get(fam, 0) + 1
        else:
            pass
        return fam

    for path in files[:days]:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        else:
            pass
        summary["days_loaded"] += 1
        utc_date = str(raw.get("utc_date") or path.stem)

        for item in raw.get("stage1_rejected") or []:
            if not isinstance(item, dict):
                continue
            else:
                pass
            if item.get("spec_hash"):
                seen_hashes.add(str(item["spec_hash"]))
            else:
                pass
            if item.get("name"):
                prior_names.add(str(item["name"]))
            else:
                pass
            qd = item.get("qualify_data") if isinstance(item.get("qualify_data"), dict) else {}
            fam = _bump_family(qd)
            pf = qd.get("prefilter") if isinstance(qd.get("prefilter"), dict) else {}
            reasons = pf.get("failed_reasons") or []
            obs = pf.get("observed") if isinstance(pf.get("observed"), dict) else {}
            if len(summary["stage1_rejections"]) < 20:
                summary["stage1_rejections"].append(
                    {
                        "date": utc_date,
                        "name": str(item.get("name") or item.get("file") or ""),
                        "hypothesis_family": fam,
                        "observed": {
                            "dev_sharpe_b": obs.get("dev_sharpe_b"),
                            "dev_max_dd_pct": obs.get("dev_max_dd_pct"),
                            "dev_active_ratio": obs.get("dev_active_ratio"),
                            "delta_mdd_pp": obs.get("delta_mdd_pp"),
                        },
                        "reasons": [str(r)[:180] for r in reasons],
                    }
                )
            else:
                pass

        for item in raw.get("stage2_failed") or []:
            if not isinstance(item, dict):
                continue
            else:
                pass
            if item.get("spec_hash"):
                seen_hashes.add(str(item["spec_hash"]))
            else:
                pass
            if item.get("name"):
                prior_names.add(str(item["name"]))
            else:
                pass
            qd = item.get("qualify_data") if isinstance(item.get("qualify_data"), dict) else {}
            fam = _bump_family(qd)
            s2 = qd.get("stage2") if isinstance(qd.get("stage2"), dict) else {}
            raw_gate_objs = [g for g in (qd.get("failing_gates") or []) if isinstance(g, dict)]
            gates = [str(g.get("code") or "") for g in raw_gate_objs if g.get("code")]
            raw_fail_reasons = (
                [str(r)[:200] for r in s2["fail_reasons"]]
                if isinstance(s2.get("fail_reasons"), list) and s2.get("fail_reasons")
                else [str(g.get("reason") or "")[:200] for g in raw_gate_objs if g.get("reason")]
            )
            if len(summary["stage2_failures"]) < 20:
                summary["stage2_failures"].append(
                    {
                        "date": utc_date,
                        "name": str(item.get("name") or item.get("file") or ""),
                        "hypothesis_family": fam,
                        "failing_gates": gates,
                        "fail_reasons": raw_fail_reasons,
                    }
                )
            else:
                pass

        for err in raw.get("errors") or []:
            if not isinstance(err, dict):
                continue
            else:
                pass
            if len(summary["validation_errors"]) < 15:
                summary["validation_errors"].append(
                    {
                        "date": utc_date,
                        "stage": str(err.get("stage") or ""),
                        "file": str(err.get("file") or ""),
                        "returncode": err.get("returncode"),
                        "error": str(err.get("error") or "")[:240],
                    }
                )
            else:
                pass

        for item in raw.get("survivors") or []:
            if not isinstance(item, dict):
                continue
            else:
                pass
            if item.get("spec_hash"):
                seen_hashes.add(str(item["spec_hash"]))
            else:
                pass
            if item.get("name"):
                prior_names.add(str(item["name"]))
            else:
                pass
            qd = item.get("qualify_data") if isinstance(item.get("qualify_data"), dict) else {}
            _bump_family(qd)
            if len(summary["recent_survivors"]) < 10:
                summary["recent_survivors"].append(
                    {"date": utc_date, "name": str(item.get("name") or item.get("file") or "")}
                )
            else:
                pass

    summary["family_counts"] = dict(sorted(family_counts.items()))
    summary["seen_hashes"] = sorted(seen_hashes)
    summary["prior_names"] = sorted(prior_names)
    return summary


def validate_generated_strategy_spec(spec: Any) -> tuple[bool, str]:
    """Fail-closed structural & hygiene validation for generated `strategy/3` specs."""
    if not isinstance(spec, dict):
        return False, "spec must be a JSON object"
    else:
        pass
    missing = sorted(_REQUIRED_STRATEGY_KEYS - set(spec.keys()))
    if missing:
        return False, f"missing required keys: {missing}"
    else:
        pass
    if spec.get("schema_version") != "strategy/3":
        return False, f"schema_version must be 'strategy/3' (got {spec.get('schema_version')!r})"
    else:
        pass
    if spec.get("category") not in _VALID_CATEGORIES:
        return False, f"invalid category: {spec.get('category')!r}"
    else:
        pass
    if spec.get("objective_enum") not in _VALID_OBJECTIVES:
        return False, f"invalid objective_enum: {spec.get('objective_enum')!r}"
    else:
        pass
    if spec.get("return_basis") not in _VALID_RETURN_BASES:
        return False, f"invalid return_basis: {spec.get('return_basis')!r}"
    else:
        pass

    name = str(spec.get("name") or "").strip()
    desc = str(spec.get("description") or "").strip()
    if not name or not desc:
        return False, "name and description must be non-empty"
    else:
        pass
    serialized = json.dumps(spec, ensure_ascii=False)
    if _LOCAL_PATH_RE.search(serialized):
        return False, "forbidden local path detected in spec"
    else:
        pass
    if _FORBIDDEN_WORDS_RE.search(f"{name} {desc}"):
        return False, "forbidden trade-order/account word in name/description"
    else:
        pass

    universe = spec.get("universe")
    if not isinstance(universe, dict) or not isinstance(universe.get("symbols"), list):
        return False, "universe.symbols must be a list"
    else:
        pass
    syms = universe["symbols"]
    if not syms or len(syms) > 20:
        return False, f"universe.symbols length {len(syms)} outside [1, 20]"
    else:
        pass
    for sym in syms:
        if not isinstance(sym, str) or not _SYMBOL_RE.match(sym.strip().upper()):
            return False, f"invalid universe symbol: {sym!r}"
        else:
            pass

    execution = spec.get("execution")
    if not isinstance(execution, dict):
        return False, "execution must be an object"
    else:
        pass
    if execution.get("fill_convention") != "next_open":
        return False, "execution.fill_convention must be 'next_open'"
    else:
        pass
    for cost_key in ("commission_bps", "spread_bps", "slippage_bps"):
        val = execution.get(cost_key)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            return False, f"execution.{cost_key} must be finite number"
        else:
            pass
        if float(val) < 0.5 or float(val) > 50.0:
            return False, f"execution.{cost_key} out of realistic bounds [0.5, 50.0]"
        else:
            pass

    risk_limits = spec.get("risk_limits")
    if not isinstance(risk_limits, dict):
        return False, "risk_limits must be an object"
    else:
        pass
    dd_lim = risk_limits.get("max_tolerable_dd_pct")
    if (
        isinstance(dd_lim, bool)
        or not isinstance(dd_lim, (int, float))
        or not math.isfinite(dd_lim)
        or float(dd_lim) < 0.05
        or float(dd_lim) > 0.50
    ):
        return False, f"risk_limits.max_tolerable_dd_pct out of bounds: {dd_lim!r}"
    else:
        pass

    if not isinstance(spec.get("regime"), dict) or not isinstance(spec.get("sizing"), dict):
        return False, "regime and sizing must be JSON objects"
    else:
        pass
    if not isinstance(spec.get("stops"), dict):
        return False, "stops must be a JSON object"
    else:
        pass

    backend_dir = Path(__file__).resolve().parents[2] / "backend"
    if backend_dir.is_dir() and str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))
    else:
        pass
    try:
        from app.domain import strategy_spec as _sp
    except ImportError:
        return True, "ok"
    try:
        _sp.parse_strategy_spec(spec)
    except (ValueError, _sp.StrategySpecError) as exc:
        return False, f"strategy_spec: {exc}"
    return True, "ok"


def run_generate_mode(
    *,
    queue_dir: Path,
    state_dir: Path | None,
    examples_dir: Path,
    utc_date: str,
    target_count: int = 4,
    model: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    dry_run: bool = False,
    max_repair_rounds: int = 1,
    environ: dict[str, str] | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Generate 3-5 bounded low-DOF `strategy/3` specs into `$TB_QUEUE_DIR/strategies/`."""
    env = os.environ if environ is None else environ
    api_key = resolve_deepseek_key(dict(env))
    api_base = _resolve_api_base(dict(env))
    chosen_model = (
        model.strip()
        if isinstance(model, str) and model.strip()
        else str(env.get("DEEPSEEK_FAST_MODEL") or DEFAULT_FAST_MODEL).strip() or DEFAULT_FAST_MODEL
    )
    clamped_count = max(3, min(5, int(target_count)))

    examples = load_example_strategies(examples_dir)
    prior_deltas = load_prior_inbox_deltas(state_dir, days=7)
    seen_hashes = set(prior_deltas["seen_hashes"])

    # Also collect existing queue spec hashes to prevent intra-queue duplicates.
    strategies_dir = queue_dir / "strategies"
    if strategies_dir.is_dir():
        for existing in sorted(strategies_dir.glob("*.json")):
            try:
                ex_obj = json.loads(existing.read_text(encoding="utf-8"))
                if isinstance(ex_obj, dict):
                    seen_hashes.add(_canonical_hash(ex_obj))
                else:
                    pass
            except (OSError, ValueError):
                continue
    else:
        pass

    user_prompt = (
        f"UTC Date: {utc_date}\n"
        f"Generate exactly {clamped_count} distinct, bounded, low-DOF `strategy/3` specs.\n\n"
        f"## Reference `strategy/3` Templates\n"
        f"{json.dumps(examples, ensure_ascii=False)}\n\n"
        f"## Prior 7-Day Loop (b) Failure Deltas & Tested Names\n"
        f"{json.dumps(prior_deltas, ensure_ascii=False)}\n\n"
        f'Return strictly JSON: {{"strategies": [ ...{clamped_count} strategy/3 objects... ]}}'
    )
    content, usage = call_deepseek_json(
        messages=[
            {"role": "system", "content": _GENERATOR_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        model=chosen_model,
        api_key=api_key,
        api_base=api_base,
        use_json_format=True,
        temperature=0.4,
        max_tokens=4096,
        timeout=timeout,
        opener=opener,
    )
    parsed = _extract_json_payload(content)
    raw_specs: list[Any]
    if isinstance(parsed, dict) and isinstance(parsed.get("strategies"), list):
        raw_specs = parsed["strategies"]
    elif isinstance(parsed, list):
        raw_specs = parsed
    else:
        raise ResearchAgentError("DeepSeek generator output missing 'strategies' list")

    written_files: list[str] = []
    rejected: list[dict[str, str]] = []
    rejected_details: list[dict[str, Any]] = []
    skipped_duplicates = 0

    def _process_candidates(items: list[Any], *, prefix: str = "") -> None:
        nonlocal skipped_duplicates
        for idx, candidate in enumerate(items, start=1):
            ok, reason = validate_generated_strategy_spec(candidate)
            if not ok:
                rejected.append({"index": f"{prefix}{idx}", "reason": reason})
                rejected_details.append({"candidate": candidate, "reason": reason})
                continue
            else:
                pass
            c_hash = _canonical_hash(candidate)
            if c_hash in seen_hashes:
                skipped_duplicates += 1
                continue
            else:
                seen_hashes.add(c_hash)
            safe_date = re.sub(r"[^0-9\-]", "", utc_date) or "unknown"
            fname = f"ds_{safe_date}_{len(written_files) + 1:02d}_{c_hash[:8]}.json"
            if not dry_run:
                _atomic_write_json(strategies_dir / fname, candidate)
            else:
                pass
            written_files.append(fname)

    _process_candidates(raw_specs[:clamped_count])

    repair_attempted = False
    if rejected_details and len(written_files) < clamped_count and max_repair_rounds > 0:
        repair_attempted = True
        need_n = min(len(rejected_details), clamped_count - len(written_files))
        repair_prompt = (
            f"Repair the following {need_n} rejected `strategy/3` candidate(s) so they pass "
            "`parse_strategy_spec` strictly. Fix ONLY the reported validation error(s) without "
            "changing the economic intent or introducing forbidden words/paths.\n\n"
            f"{json.dumps(rejected_details[:need_n], ensure_ascii=False)}\n\n"
            "Return strictly JSON: "
            f'{{"strategies": [ ...{need_n} repaired strategy/3 objects... ]}}'
        )
        try:
            rep_content, _ = call_deepseek_json(
                messages=[
                    {"role": "system", "content": _GENERATOR_SYSTEM_PROMPT},
                    {"role": "user", "content": repair_prompt},
                ],
                model=chosen_model,
                api_key=api_key,
                api_base=api_base,
                use_json_format=True,
                temperature=0.2,
                max_tokens=4096,
                timeout=timeout,
                opener=opener,
            )
            rep_parsed = _extract_json_payload(rep_content)
            rep_specs: list[Any] = (
                rep_parsed["strategies"]
                if isinstance(rep_parsed, dict) and isinstance(rep_parsed.get("strategies"), list)
                else (rep_parsed if isinstance(rep_parsed, list) else [])
            )
            rejected_details.clear()
            _process_candidates(rep_specs[:need_n], prefix="repair_")
        except (ResearchAgentError, StopIteration, RuntimeError, ValueError):
            pass
    else:
        pass

    return {
        "mode": "generate",
        "utc_date": utc_date,
        "model": chosen_model,
        "oos_accessed": False,
        "dry_run": dry_run,
        "examples_loaded": len(examples),
        "prior_days_loaded": prior_deltas["days_loaded"],
        "candidates_received": len(raw_specs),
        "repair_attempted": repair_attempted,
        "written_count": len(written_files),
        "skipped_duplicates": skipped_duplicates,
        "rejected_count": len(rejected),
        "rejected": rejected,
        "files": written_files,
        "usage": usage,
    }


# ---------------------------------------------------------------------------
# Mode 2: Role-3 Zero-Context Critic (`--mode critic`)
# ---------------------------------------------------------------------------


def run_critic_mode(
    *,
    critic_input_path: Path | None = None,
    stdin_text: str | None = None,
    model: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    environ: dict[str, str] | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Role-3 zero-context falsifier reading `$TB_CRITIC_INPUT_JSON` with ZERO TB token access."""
    env = os.environ if environ is None else environ
    # Fail-closed isolation check: Role-3 critic must never hold TB_AGENT_TOKEN or TB_HUMAN_TOKEN.
    if str(env.get("TB_AGENT_TOKEN") or "").strip():
        raise ResearchAgentError(
            "Role-3 critic isolation violation: TB_AGENT_TOKEN must be stripped before critic run"
        )
    else:
        pass
    if str(env.get("TB_HUMAN_TOKEN") or "").strip():
        raise ResearchAgentError(
            "Role-3 critic isolation violation: TB_HUMAN_TOKEN must never enter critic process"
        )
    else:
        pass

    api_key = resolve_deepseek_key(dict(env))
    api_base = _resolve_api_base(dict(env))
    chosen_model = (
        model.strip()
        if isinstance(model, str) and model.strip()
        else str(env.get("DEEPSEEK_DEEP_MODEL") or DEFAULT_DEEP_MODEL).strip() or DEFAULT_DEEP_MODEL
    )

    raw_input_text = ""
    env_input_path = str(env.get("TB_CRITIC_INPUT_JSON") or "").strip()
    if critic_input_path is not None:
        raw_input_text = critic_input_path.read_text(encoding="utf-8")
    elif env_input_path:
        raw_input_text = Path(env_input_path).read_text(encoding="utf-8")
    elif stdin_text is not None:
        raw_input_text = stdin_text
    else:
        raw_input_text = sys.stdin.read()

    if not raw_input_text.strip():
        raise ResearchAgentError("Critic input JSON is empty (set TB_CRITIC_INPUT_JSON or stdin)")
    else:
        pass
    try:
        critic_bundle = json.loads(raw_input_text)
    except ValueError as exc:
        raise ResearchAgentError(f"Invalid critic input JSON: {exc}") from exc
    if not isinstance(critic_bundle, dict):
        raise ResearchAgentError("Critic input JSON must be an object")
    else:
        pass

    user_prompt = (
        "Perform an independent zero-context Role-3 counter-thesis audit of this Dev-qualified "
        "candidate (OOS has NOT been unsealed).\n\n"
        f"{json.dumps(critic_bundle, ensure_ascii=False, indent=2)}"
    )
    content, usage = call_deepseek_json(
        messages=[
            {"role": "system", "content": _CRITIC_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        model=chosen_model,
        api_key=api_key,
        api_base=api_base,
        use_json_format=False,
        temperature=None,
        max_tokens=2048,
        timeout=timeout,
        opener=opener,
    )
    parsed = _extract_json_payload(content)
    if not isinstance(parsed, dict):
        raise ResearchAgentError("DeepSeek critic output must be a JSON object")
    else:
        pass

    verdict = str(parsed.get("verdict") or "caution").strip().lower()
    if verdict not in _VALID_VERDICTS:
        verdict = "caution"
    else:
        pass

    raw_flaws = parsed.get("fatal_flaws")
    fatal_flaws = (
        [str(x).strip() for x in raw_flaws if str(x).strip()][:12]
        if isinstance(raw_flaws, list)
        else []
    )
    memo = str(parsed.get("memo") or parsed.get("summary") or "").strip()
    if not memo:
        memo = "; ".join(fatal_flaws) if fatal_flaws else "Role-3 review completed."
    else:
        pass

    return {
        "verdict": verdict,
        "memo": memo[:2400],
        "fatal_flaws": fatal_flaws,
        "failure_regime": str(parsed.get("failure_regime") or ""),
        "crisis_tail_pain": str(parsed.get("crisis_tail_pain") or ""),
        "pseudo_diversification": str(parsed.get("pseudo_diversification") or ""),
        "observable_kill_switch": str(parsed.get("observable_kill_switch") or ""),
        "model": chosen_model,
        "oos_accessed": False,
        "usage": usage,
    }


# ---------------------------------------------------------------------------
# Mode 3: Stage-0 Factor Hypothesis Proposer (`--mode factor-propose`)
# ---------------------------------------------------------------------------


def load_factor_registry_summary(state_dir: Path | None) -> dict[str, Any]:
    """Summarize `<state-dir>/factor_registry.json` with numeric metrics & failure deltas."""
    summary: dict[str, Any] = {
        "exists": False,
        "daily_screened_count": 0,
        "max_daily_candidates": 64,
        "accepted_expressions": [],
        "rejected_expressions": [],
        "seen_expressions": [],
        "recent_results": [],
    }
    if state_dir is None:
        return summary
    else:
        pass
    reg_path = state_dir / "factor_registry.json"
    if not reg_path.is_file():
        return summary
    else:
        pass
    try:
        raw = json.loads(reg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return summary
    if not isinstance(raw, dict):
        return summary
    else:
        pass
    accepted: list[str] = []
    rejected: list[str] = []
    seen: list[str] = []
    recent_results: list[dict[str, Any]] = []
    for entry in raw.get("factors") or []:
        if not isinstance(entry, dict):
            continue
        else:
            pass
        expr = " ".join(str(entry.get("expression") or "").strip().split())
        if not expr:
            continue
        else:
            pass
        seen.append(expr)
        status = str(entry.get("status") or "rejected")
        if status == "passed":
            accepted.append(expr)
        else:
            rejected.append(expr)
        metrics = entry.get("metrics") if isinstance(entry.get("metrics"), dict) else {}
        recent_results.append(
            {
                "expression": expr,
                "family": str(entry.get("family") or ""),
                "status": status,
                "rank_ic_mean": metrics.get("rank_ic_mean"),
                "rank_ic_ir": metrics.get("rank_ic_ir"),
                "ts_ic_mean": metrics.get("ts_ic_mean"),
                "lag1_autocorr": metrics.get("lag1_autocorr"),
                "max_corr_registry": metrics.get("max_corr_registry"),
                "hac_alpha_t_stat": metrics.get("hac_alpha_t_stat"),
                "failed_reasons": [str(r)[:180] for r in (metrics.get("failed_reasons") or [])],
            }
        )
    summary["exists"] = True
    summary["daily_screened_count"] = max(0, int(raw.get("daily_screened_count") or 0))
    summary["max_daily_candidates"] = int(raw.get("max_daily_candidates") or 64)
    summary["accepted_expressions"] = accepted[-40:]
    summary["rejected_expressions"] = rejected[-80:]
    summary["seen_expressions"] = sorted(set(seen))
    summary["recent_results"] = recent_results[-30:]
    return summary


class _FactorASTError(ValueError):
    """Fail-closed error mirroring `factor_screen.parse_factor_expression`."""


def _validate_factor_ast(
    expr: str,
    *,
    max_depth: int = _MAX_FACTOR_AST_DEPTH,
    max_nodes: int = _MAX_FACTOR_AST_NODES,
) -> tuple[bool, str]:
    """Mirror `backend/app/domain/factor_screen.py::parse_factor_expression` in pure stdlib."""
    if not isinstance(expr, str):
        return False, "expression must be a string"
    else:
        pass
    cleaned = expr.strip()
    if not cleaned:
        return False, "expression must be non-empty"
    else:
        pass
    if len(cleaned) > 256:
        return False, f"expression length {len(cleaned)} exceeds 256 chars"
    else:
        pass
    try:
        parsed_tree = ast.parse(cleaned, mode="eval")
    except SyntaxError as exc:
        return False, f"factor expression syntax error: {exc.msg}"

    def _parse_const_number(node: ast.AST, ctx: str) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            if isinstance(node.value, bool):
                raise _FactorASTError(f"{ctx}: boolean literal forbidden")
            else:
                val = float(node.value)
                if math.isfinite(val):
                    return val
                else:
                    raise _FactorASTError(f"{ctx}: non-finite numeric literal")
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            inner = _parse_const_number(node.operand, ctx)
            return -inner if isinstance(node.op, ast.USub) else inner
        else:
            raise _FactorASTError(f"{ctx}: expected finite numeric constant")

    def _parse_window(node: ast.AST, ctx: str, *, min_val: int = 2) -> int:
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, int)
            and not isinstance(node.value, bool)
        ):
            w = int(node.value)
            if min_val <= w <= 504:
                return w
            else:
                raise _FactorASTError(f"{ctx}: window {w} outside [{min_val}, 504]")
        else:
            raise _FactorASTError(f"{ctx}: window must be an integer literal")

    def _parse_bench(node: ast.AST, ctx: str) -> str:
        if isinstance(node, ast.Name):
            sym = node.id.strip().upper()
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            sym = node.value.strip().upper()
        else:
            raise _FactorASTError(f"{ctx}: benchmark must be ticker identifier or string")
        if _SYMBOL_RE.match(sym):
            return sym
        else:
            raise _FactorASTError(f"{ctx}: invalid benchmark symbol {sym!r}")

    node_counter = [0]

    def _bump(depth: int) -> None:
        if depth > max_depth:
            raise _FactorASTError(f"AST depth exceeds max {max_depth}")
        else:
            pass
        node_counter[0] += 1
        if node_counter[0] > max_nodes:
            raise _FactorASTError(f"AST node count exceeds max {max_nodes}")
        else:
            pass

    def _visit(node: ast.AST, depth: int) -> None:
        _bump(depth)
        if isinstance(node, ast.Constant):
            _parse_const_number(node, "constant")
        elif isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, (ast.USub, ast.UAdd)):
                raise _FactorASTError(f"disallowed unary op: {type(node.op).__name__}")
            else:
                _visit(node.operand, depth + 1)
        elif isinstance(node, ast.BinOp):
            if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
                raise _FactorASTError(f"disallowed binary op: {type(node.op).__name__}")
            else:
                _visit(node.left, depth + 1)
                _visit(node.right, depth + 1)
        elif isinstance(node, ast.Call):
            if node.keywords:
                raise _FactorASTError("keyword arguments are not permitted")
            else:
                pass
            if not isinstance(node.func, ast.Name):
                raise _FactorASTError("only direct function calls are permitted")
            else:
                pass
            fn_name = node.func.id
            if fn_name not in _ALLOWED_FACTOR_OPS:
                raise _FactorASTError(f"disallowed operator {fn_name!r}")
            else:
                pass
            args = node.args
            if fn_name in _PRICE_WINDOW_OPS:
                if len(args) != 1:
                    raise _FactorASTError(f"{fn_name}(w) requires exactly 1 arg")
                else:
                    min_w = 1 if fn_name == "roc" else 2
                    _parse_window(args[0], fn_name, min_val=min_w)
            elif fn_name == "rs":
                if len(args) != 2:
                    raise _FactorASTError("rs(w, bench) requires exactly 2 args")
                else:
                    _parse_window(args[0], "rs", min_val=2)
                    _parse_bench(args[1], "rs.bench")
            elif fn_name == "ts_zscore":
                if len(args) != 2:
                    raise _FactorASTError("ts_zscore(expr, w) requires exactly 2 args")
                else:
                    _parse_window(args[1], "ts_zscore", min_val=2)
                    _visit(args[0], depth + 1)
            elif fn_name == "cs_rank":
                if len(args) != 1:
                    raise _FactorASTError("cs_rank(expr) requires exactly 1 arg")
                else:
                    _visit(args[0], depth + 1)
            else:
                if len(args) != 3:
                    raise _FactorASTError("clip(expr, lo, hi) requires exactly 3 args")
                else:
                    lo = _parse_const_number(args[1], "clip.lo")
                    hi = _parse_const_number(args[2], "clip.hi")
                    if lo >= hi:
                        raise _FactorASTError(f"clip requires lo ({lo}) < hi ({hi})")
                    else:
                        _visit(args[0], depth + 1)
        else:
            raise _FactorASTError(f"disallowed AST node: {type(node).__name__}")

    try:
        _visit(parsed_tree.body, 1)
    except _FactorASTError as exc:
        return False, str(exc)
    return True, "ok"


def validate_proposed_factor(item: Any) -> tuple[bool, str]:
    """Fail-closed validation for LLM-proposed Stage-0 causal factor hypotheses."""
    if not isinstance(item, dict):
        return False, "factor entry must be a JSON object"
    else:
        pass
    name = str(item.get("name") or "").strip()
    raw_expr = item.get("expression")
    if not isinstance(raw_expr, str):
        return False, "expression must be a string"
    else:
        expr = " ".join(raw_expr.strip().split())
    family = str(item.get("family") or "").strip().lower()
    hypothesis = str(item.get("economic_hypothesis") or "").strip()
    mapping = item.get("strategy3_mapping")

    if not name or not expr or not hypothesis:
        return False, "name, expression, and economic_hypothesis must be non-empty"
    else:
        pass
    if len(expr) > 256:
        return False, f"expression length {len(expr)} exceeds 256 chars"
    else:
        pass
    if family not in _VALID_FACTOR_FAMILIES:
        return False, f"invalid factor family: {family!r}"
    else:
        pass
    if not isinstance(mapping, dict):
        return False, "strategy3_mapping must be a JSON object"
    else:
        pass
    if _FORBIDDEN_EXPR_TOKENS_RE.search(expr):
        return False, "forbidden token in factor expression"
    else:
        pass
    serialized = json.dumps(item, ensure_ascii=False)
    if _LOCAL_PATH_RE.search(serialized):
        return False, "forbidden local path detected in factor proposal"
    else:
        pass
    if _FORBIDDEN_WORDS_RE.search(f"{name} {hypothesis}"):
        return False, "forbidden trade-order/account word in name/economic_hypothesis"
    else:
        pass
    return _validate_factor_ast(expr)


def run_factor_propose_mode(
    *,
    state_dir: Path | None,
    utc_date: str,
    target_count: int = 6,
    proposals_out: Path | None = None,
    model: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    dry_run: bool = False,
    environ: dict[str, str] | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Propose 5-8 bounded causal factor expressions conditioned on registry & 7d inbox."""
    env = os.environ if environ is None else environ
    api_key = resolve_deepseek_key(dict(env))
    api_base = _resolve_api_base(dict(env))
    chosen_model = (
        model.strip()
        if isinstance(model, str) and model.strip()
        else str(env.get("DEEPSEEK_FAST_MODEL") or DEFAULT_FAST_MODEL).strip() or DEFAULT_FAST_MODEL
    )
    clamped_count = max(5, min(8, int(target_count)))

    reg_summary = load_factor_registry_summary(state_dir)
    prior_deltas = load_prior_inbox_deltas(state_dir, days=7)
    seen_exprs = {" ".join(str(e).strip().split()).lower() for e in reg_summary["seen_expressions"]}

    user_prompt = (
        f"UTC Date: {utc_date}\n"
        f"Propose exactly {clamped_count} diverse, bounded, causal algebraic factor expressions "
        "spanning trend, vol_regime, and cross_sectional families.\n\n"
        f"## Prior Factor Registry (do NOT repeat these expressions)\n"
        f"{json.dumps(reg_summary, ensure_ascii=False)}\n\n"
        f"## Prior 7-Day Loop (b) Failure Deltas\n"
        f"{json.dumps(prior_deltas, ensure_ascii=False)}\n\n"
        f'Return strictly JSON: {{"factors": [ ...{clamped_count} factor objects... ]}}'
    )
    content, usage = call_deepseek_json(
        messages=[
            {"role": "system", "content": _FACTOR_PROPOSE_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        model=chosen_model,
        api_key=api_key,
        api_base=api_base,
        use_json_format=True,
        temperature=0.5,
        max_tokens=4096,
        timeout=timeout,
        opener=opener,
    )
    parsed = _extract_json_payload(content)
    if isinstance(parsed, dict) and isinstance(parsed.get("factors"), list):
        raw_factors: list[Any] = parsed["factors"]
    elif isinstance(parsed, list):
        raw_factors = parsed
    else:
        raise ResearchAgentError("DeepSeek factor-propose output missing 'factors' list")

    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []
    skipped_duplicates = 0

    for idx, candidate in enumerate(raw_factors[:clamped_count], start=1):
        ok, reason = validate_proposed_factor(candidate)
        if not ok:
            rejected.append({"index": str(idx), "reason": reason})
            continue
        else:
            pass
        norm_expr = " ".join(str(candidate["expression"]).strip().split())
        expr_key = norm_expr.lower()
        if expr_key in seen_exprs:
            skipped_duplicates += 1
            continue
        else:
            seen_exprs.add(expr_key)
        raw_panel = str(candidate.get("panel") or "").strip().lower()
        clean_panel = raw_panel if raw_panel in {"cross_asset_19", "sectors_9"} else None
        prop_entry: dict[str, Any] = {
            "name": str(candidate["name"]).strip(),
            "expression": norm_expr,
            "family": str(candidate["family"]).strip().lower(),
            "economic_hypothesis": str(candidate["economic_hypothesis"]).strip(),
            "strategy3_mapping": dict(candidate["strategy3_mapping"]),
        }
        if clean_panel is not None:
            prop_entry["panel"] = clean_panel
        else:
            pass
        accepted.append(prop_entry)

    out_path = proposals_out
    if out_path is None and state_dir is not None:
        out_path = state_dir / "factor_proposals.json"
    else:
        pass

    result_payload: dict[str, Any] = {
        "schema_version": "tb.loop_b.factor_proposals/1",
        "mode": "factor-propose",
        "utc_date": utc_date,
        "model": chosen_model,
        "oos_accessed": False,
        "dry_run": dry_run,
        "registry_seen_count": len(reg_summary["seen_expressions"]),
        "prior_days_loaded": prior_deltas["days_loaded"],
        "candidates_received": len(raw_factors),
        "accepted_count": len(accepted),
        "skipped_duplicates": skipped_duplicates,
        "rejected_count": len(rejected),
        "rejected": rejected,
        "factors": accepted,
        "proposals_path": str(out_path) if out_path is not None else None,
        "usage": usage,
    }
    if not dry_run and out_path is not None:
        _atomic_write_json(out_path, result_payload)
    else:
        pass
    return result_payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "TradingBoard Loop (b) DeepSeek R&D Agent (`--mode generate|critic|factor-propose`)."
        )
    )
    parser.add_argument(
        "--mode",
        required=True,
        choices=("generate", "critic", "factor-propose"),
        help=(
            "Agent role: generate strategy/3 candidates, run Role-3 critic, "
            "or propose Stage-0 factors."
        ),
    )
    parser.add_argument(
        "--queue-dir",
        default=None,
        help="Candidate queue directory (default: $TB_QUEUE_DIR)",
    )
    parser.add_argument(
        "--state-dir",
        default=None,
        help="Loop (b) state directory containing inbox/*.json (default: $TB_STATE_DIR)",
    )
    parser.add_argument(
        "--examples-dir",
        default=None,
        help="Reference examples/strategies directory (auto-detected from repo root if omitted)",
    )
    parser.add_argument(
        "--utc-date",
        default=None,
        help="UTC date YYYY-MM-DD (default: $TB_UTC_DATE or today UTC)",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=4,
        help="Candidate count (generate: 3..5; factor-propose: 5..8; default: 4)",
    )
    parser.add_argument(
        "--proposals-out",
        default=None,
        help=(
            "Optional output path for --mode factor-propose "
            "(default: $TB_STATE_DIR/factor_proposals.json)"
        ),
    )
    parser.add_argument(
        "--critic-input",
        default=None,
        help="Optional critic input JSON file path (default: $TB_CRITIC_INPUT_JSON or stdin)",
    )
    parser.add_argument("--model", default=None, help="Optional DeepSeek model override")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="HTTP timeout (s)")
    parser.add_argument("--dry-run", action="store_true", help="Do not write generated files")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.mode == "generate":
            q_raw = str(args.queue_dir or os.environ.get("TB_QUEUE_DIR") or "").strip()
            if not q_raw:
                raise ResearchAgentError(
                    "--queue-dir or $TB_QUEUE_DIR is required in generate mode"
                )
            else:
                pass
            s_raw = str(args.state_dir or os.environ.get("TB_STATE_DIR") or "").strip()
            ex_dir = (
                Path(args.examples_dir)
                if args.examples_dir
                else Path(__file__).resolve().parents[2] / "examples" / "strategies"
            )
            utc_date = (
                str(args.utc_date or os.environ.get("TB_UTC_DATE") or "").strip()
                or datetime.now(UTC).date().isoformat()
            )
            result = run_generate_mode(
                queue_dir=Path(q_raw),
                state_dir=Path(s_raw) if s_raw else None,
                examples_dir=ex_dir,
                utc_date=utc_date,
                target_count=args.count,
                model=args.model,
                timeout=args.timeout,
                dry_run=args.dry_run,
            )
        elif args.mode == "factor-propose":
            s_raw = str(args.state_dir or os.environ.get("TB_STATE_DIR") or "").strip()
            utc_date = (
                str(args.utc_date or os.environ.get("TB_UTC_DATE") or "").strip()
                or datetime.now(UTC).date().isoformat()
            )
            prop_count = args.count if args.count >= 5 else 6
            result = run_factor_propose_mode(
                state_dir=Path(s_raw) if s_raw else None,
                utc_date=utc_date,
                target_count=prop_count,
                proposals_out=Path(args.proposals_out) if args.proposals_out else None,
                model=args.model,
                timeout=args.timeout,
                dry_run=args.dry_run,
            )
        else:
            c_path = Path(args.critic_input) if args.critic_input else None
            result = run_critic_mode(
                critic_input_path=c_path,
                model=args.model,
                timeout=args.timeout,
            )
    except ResearchAgentError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
else:
    pass
