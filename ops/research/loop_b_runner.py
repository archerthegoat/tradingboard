#!/usr/bin/env python3
"""External isolated 7x24 Loop (b) research orchestrator & Daily Human OOS Review Inbox.

Pure Python 3.9+ stdlib (`BARE_IF_LIMIT = 0`), zero secrets, zero private specs, zero
backend LLM calls. Designed to run inside an external isolated research workspace and talk
to TradingBoard strictly via `TB_AGENT_TOKEN` + `--api` (or `--db` in offline tests).

Hard security & statistical-rigor invariants:
1. NEVER reads, forwards, or requires `TB_HUMAN_TOKEN`, `TB_WRITE_TOKEN`, `GITHUB_TOKEN`,
   `GH_TOKEN`, or `*_API_KEY` (explicitly stripped from child env; Role-3 critic subprocess
   additionally strips `TB_AGENT_TOKEN`).
2. NEVER calls `promote-check`, `promote`, `publish`, or `full_unsealed` (ZERO OOS access).
3. Two-stage FDR protection + optional Stage-0 vectorized grid/orthogonal sweep (`--grid-spec`):
   - Stage 0 (optional `--grid-spec`): expands parameter grid, screens in-process via
     `strategy_fast` (when `--db` is provided) with greedy correlation orthogonality filter,
     and queues only top orthogonal candidates.
   - Stage 1: runs zero-ledger `tb {strategies,events} qualify` pre-filter across queued specs
     (Protocol v2.1 event defaults `min_episodes=8`, `min_same_sign_pct=65%`,
     `min_median_excess_pp=0.0`; in-cycle `batch_seen` dedup by canonical & `tb` spec hash;
     non-retryable `rc=10` validation errors quarantined in `seen_specs`).
   - Stage 2: promotes only top Stage-1 survivors into `tb ... qualify --commit` up to a strict
     UTC daily ledger trial budget (`--max-daily-trials`, `DAILY_TRIAL_BUDGET_REACHED`).
4. Soft circuit breaker: touching `<state-dir>/PAUSE` halts new work cleanly without error.
5. Optional zero-context Role-3 counter-thesis hook (`TB_RESEARCH_CRITIC_CMD`, zero
   `TB_AGENT_TOKEN`) runs ONLY on `promote_ready == True` survivors, then merges into
   cumulative `<state-dir>/inbox/YYYY-MM-DD.{json,md}` (never clobbering earlier same-UTC-day
   survivors) with enriched Bench B / FDR / MC / Tearsheet URL context and shell-escaped
   human-only `TB_HUMAN_TOKEN` commands.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import importlib.util
import itertools
import json
import math
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_MAX_DAILY_TRIALS = 5
DEFAULT_MAX_PER_FAMILY = 2
DEFAULT_PROTOCOL_VERSION = "strategy-proto-v1.4"
MAX_DRAWDOWN_CAGR_GIVEUP_PP = 1.0
DEFAULT_MIN_SHARPE = 0.3
DEFAULT_MAX_DD_PCT = 35.0
DEFAULT_MIN_ACTIVE_RATIO = 0.10
DEFAULT_MIN_EPISODES = 8
DEFAULT_MIN_EXCESS_PP = 1.0
DEFAULT_MIN_SAME_SIGN_PCT = 65.0
DEFAULT_MIN_MEDIAN_EXCESS_PP = 0.0
DEFAULT_MC_PATHS = 2000
DEFAULT_MC_HORIZON = 252
DEFAULT_SUBPROCESS_TIMEOUT = 600
DEFAULT_UI_BASE_URL = "http://127.0.0.1:4200"
_TB_PROTOCOL_FLAG_SUPPORT: dict[tuple[str, ...], bool] = {}

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_EXPLICIT_SCRUB_ENV_KEYS = frozenset(
    {
        "TB_HUMAN_TOKEN",
        "TB_WRITE_TOKEN",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
    }
)
_EXPLICIT_ALLOW_ENV_KEYS = frozenset(
    {
        "DEEPSEEK_KEY_FILE",
        "DEEPSEEK_API_BASE",
        "DEEPSEEK_FAST_MODEL",
        "DEEPSEEK_DEEP_MODEL",
    }
)
_SCRUB_ENV_SUFFIXES = ("_API_KEY", "_SECRET", "_SECRET_KEY", "_ACCESS_TOKEN")


# ---------------------------------------------------------------------------
# Pure Helpers (Atomic JSON, Canonical Hashing, Scrubbed Env, Sanitization)
# ---------------------------------------------------------------------------


def canonical_spec_hash(payload: dict[str, Any]) -> str:
    """Deterministic SHA-256 fingerprint of a parsed JSON candidate specification."""
    encoded = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def detect_candidate_kind(payload: dict[str, Any], path: Path) -> str | None:
    """Classify candidate spec as `'strategy'` or `'event'` (fail-closed `None`)."""
    sv = payload.get("schema_version")
    is_strat_payload = (isinstance(sv, str) and sv.startswith("strategy/")) or (
        "universe" in payload and "regime" in payload and "sizing" in payload
    )
    if is_strat_payload:
        return "strategy"
    elif "conditions" in payload and "key" in payload and "prompt_active" in payload:
        return "event"
    elif "strategies" in path.parts:
        return "strategy"
    elif "events" in path.parts:
        return "event"
    else:
        return None


def _scrubbed_agent_env(
    extra: dict[str, str] | None = None,
    *,
    strip_agent_token: bool = False,
) -> dict[str, str]:
    """Build a child subprocess env stripping human/write/VCS/API credentials.

    Safely preserves `DEEPSEEK_KEY_FILE`, `DEEPSEEK_API_BASE`, `DEEPSEEK_FAST_MODEL`,
    and `DEEPSEEK_DEEP_MODEL` while strictly scrubbing `DEEPSEEK_API_KEY`, `TB_HUMAN_TOKEN`,
    `TB_WRITE_TOKEN`, `GITHUB_TOKEN`, `GH_TOKEN`, other `*_API_KEY`/`*_SECRET` vars, and
    (when `strip_agent_token=True` for Role-3 critic) `TB_AGENT_TOKEN`.
    """

    def _should_strip(key_upper: str) -> bool:
        if key_upper in _EXPLICIT_ALLOW_ENV_KEYS:
            return False
        else:
            return (
                key_upper in _EXPLICIT_SCRUB_ENV_KEYS
                or (strip_agent_token and key_upper == "TB_AGENT_TOKEN")
                or (
                    key_upper != "TB_AGENT_TOKEN"
                    and any(key_upper.endswith(sfx) for sfx in _SCRUB_ENV_SUFFIXES)
                )
            )

    env: dict[str, str] = {}
    for key, val in os.environ.items():
        if _should_strip(key.upper()):
            continue
        else:
            env[key] = val
    env["TB_ACTOR"] = "agent"
    env.setdefault("OPENBLAS_NUM_THREADS", "1")
    env.setdefault("OMP_NUM_THREADS", "1")
    env.setdefault("MKL_NUM_THREADS", "1")
    if extra is not None:
        for k, v in extra.items():
            if _should_strip(k.upper()):
                continue
            else:
                env[k] = v
    else:
        pass
    return env


def _sanitize_md_inline(raw: Any, *, max_len: int = 240) -> str:
    cleaned = (
        _CONTROL_CHAR_RE.sub("", str(raw or "")).replace("\r", " ").replace("\n", " ")
    )
    cleaned = cleaned.replace("```", "` ` `").strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1] + "…"
    else:
        return cleaned


def _sanitize_md_cell(raw: Any, *, max_len: int = 220) -> str:
    return _sanitize_md_inline(raw, max_len=max_len).replace("|", "\\|")


def _sanitize_md_lines(raw: Any, *, max_chars: int = 2400) -> list[str]:
    text = (
        _CONTROL_CHAR_RE.sub("", str(raw or ""))
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )
    text = text.replace("```", "` ` `").strip()
    if len(text) > max_chars:
        text = text[: max_chars - 1] + "…"
    else:
        pass
    if not text:
        return []
    else:
        return text.splitlines()


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def load_state(state_path: Path, utc_date: str) -> dict[str, Any]:
    """Load persisted runner state; resets daily counter automatically on UTC date rollover."""
    default_state: dict[str, Any] = {
        "schema_version": "tb.loop_b.state/1",
        "utc_date": utc_date,
        "daily_trials_used": 0,
        "seen_specs": {},
        "last_run_at": None,
        "last_status": None,
    }
    if not state_path.is_file():
        return default_state
    else:
        pass
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default_state
    if not isinstance(raw, dict):
        return default_state
    else:
        pass
    seen = raw.get("seen_specs")
    clean_seen = dict(seen) if isinstance(seen, dict) else {}
    daily_used = (
        int(raw.get("daily_trials_used") or 0) if raw.get("utc_date") == utc_date else 0
    )
    return {
        "schema_version": "tb.loop_b.state/1",
        "utc_date": utc_date,
        "daily_trials_used": max(0, daily_used),
        "seen_specs": clean_seen,
        "last_run_at": raw.get("last_run_at"),
        "last_status": raw.get("last_status"),
    }


def _discover_queue_files(queue_dir: Path) -> tuple[list[Path], list[dict[str, Any]]]:
    """Discover `*.json` specs strictly inside `queue_dir`, blocking symlink escapes."""
    if not queue_dir.is_dir():
        return [], []
    else:
        pass
    resolved_root = queue_dir.resolve()
    files: list[Path] = []
    skipped_errors: list[dict[str, Any]] = []
    for p in sorted(queue_dir.rglob("*.json")):
        if p.name.startswith("."):
            continue
        else:
            pass
        try:
            resolved_p = p.resolve()
        except OSError as exc:
            skipped_errors.append(
                {"file": p.name, "stage": "discover", "error": str(exc)}
            )
            continue
        if not resolved_p.is_relative_to(resolved_root):
            skipped_errors.append(
                {
                    "file": p.name,
                    "stage": "discover",
                    "error": "symlink escape outside queue_dir blocked",
                }
            )
            continue
        else:
            pass
        if resolved_p.is_file():
            files.append(p)
        else:
            pass
    return files, skipped_errors


def _extract_active_excess_metric_obj(metrics: Any) -> float | None:
    for attr in ("excess_ir_b", "stat_obs_stage_a", "dev_sharpe_b"):
        val = getattr(metrics, attr, None)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            fval = float(val)
            if math.isfinite(fval):
                return fval
            else:
                pass
        else:
            pass
    return None


def _extract_active_excess_metric_map(
    obs: dict[str, Any], data: dict[str, Any]
) -> float | None:
    for src, key in (
        (obs, "excess_ir_b"),
        (obs, "stat_obs_stage_a"),
        (data, "stat_obs_stage_a"),
        (obs, "dev_sharpe_b"),
    ):
        val = src.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            fval = float(val)
            if math.isfinite(fval):
                return fval
            else:
                pass
        else:
            pass
    return None


def _stage1_rank_key(kind: str, data: dict[str, Any]) -> tuple[float, float]:
    obs = (data.get("prefilter") or {}).get("observed") or {}
    thr = (data.get("prefilter") or {}).get("thresholds") or {}
    if kind == "strategy":
        obj_enum = str(thr.get("objective_enum") or "")
        if obj_enum == "drawdown":
            d_ulc = obs.get("delta_ulcer_pp")
            d_mdd = obs.get("delta_mdd_pp")
            u_val = float(d_ulc) if isinstance(d_ulc, (int, float)) else -1e9
            m_val = float(d_mdd) if isinstance(d_mdd, (int, float)) else -1e9
            return (u_val, m_val)
        else:
            active_metric = _extract_active_excess_metric_map(obs, data)
            mdd = obs.get("dev_max_dd_pct")
            s_val = active_metric if active_metric is not None else -1e9
            m_val = -float(mdd) if isinstance(mdd, (int, float)) else -1e9
            return (s_val, m_val)
    else:
        excess = obs.get("stat_obs_pp")
        eps = obs.get("n_episodes_dev")
        e_val = float(excess) if isinstance(excess, (int, float)) else -1e9
        n_val = float(eps) if isinstance(eps, (int, float)) else -1e9
        return (e_val, n_val)


def _candidate_family_bucket(rec: dict[str, Any]) -> str:
    qd = rec.get("qualify_data") or {}
    spec = rec.get("spec_payload") if isinstance(rec.get("spec_payload"), dict) else {}
    spec_sum = (
        qd.get("spec_summary") if isinstance(qd.get("spec_summary"), dict) else {}
    )
    thr = (qd.get("prefilter") or {}).get("thresholds") or {}
    obj = str(
        spec_sum.get("objective_enum")
        or thr.get("objective_enum")
        or spec.get("objective_enum")
        or ""
    ).strip()
    fam = str(qd.get("hypothesis_family") or "").strip()
    if fam:
        if obj and obj not in fam:
            return f"{obj}:{fam}"
        else:
            return fam
    elif rec.get("kind") == "strategy":
        cat = str(spec.get("category") or "custom").strip() or "custom"
        syms = sorted(
            str(s).strip().upper()
            for s in ((spec.get("universe") or {}).get("symbols") or [])
            if str(s).strip()
        )
        sym_sig = hashlib.sha256(",".join(syms).encode("utf-8")).hexdigest()[:8]
        return f"{obj or 'risk_adjusted'}:{cat}:{sym_sig}"
    else:
        ev_key = str(spec.get("key") or rec.get("file") or "event").strip()
        return f"event:{ev_key}"


def _fmt_num(val: Any, digits: int = 2, suffix: str = "") -> str:
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
        return "—"
    else:
        fval = float(val)
        if not math.isfinite(fval):
            return "—"
        else:
            return f"{fval:.{digits}f}{suffix}"


def _fmt_signed(val: Any, digits: int = 2, suffix: str = "") -> str:
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
        return "—"
    else:
        fval = float(val)
        if not math.isfinite(fval):
            return "—"
        else:
            return f"{fval:+.{digits}f}{suffix}"


def _resolve_ui_base_url(ui_url: str | None, api_url: str | None) -> str:
    if ui_url and ui_url.strip():
        return ui_url.strip().rstrip("/")
    elif api_url and api_url.strip():
        return api_url.strip().rstrip("/")
    else:
        return DEFAULT_UI_BASE_URL


# ---------------------------------------------------------------------------
# Stage-0 Optional Vectorized Grid / Orthogonal Sweep Helper (`--grid-spec`)
# ---------------------------------------------------------------------------


def _set_nested_value(obj: Any, dot_path: str, value: Any) -> None:
    """Set a dotted path (supporting dict keys and integer list indices) in-place."""
    parts = [p for p in dot_path.split(".") if p]
    if not parts:
        raise ValueError("grid parameter path cannot be empty")
    else:
        pass
    cur = obj
    for part in parts[:-1]:
        if isinstance(cur, list):
            idx = int(part)
            cur = cur[idx]
        elif isinstance(cur, dict):
            if part not in cur or not isinstance(cur[part], (dict, list)):
                cur[part] = {}
            else:
                pass
            cur = cur[part]
        else:
            raise ValueError(
                f"cannot traverse non-container at {part!r} in path {dot_path!r}"
            )
    last = parts[-1]
    if isinstance(cur, list):
        cur[int(last)] = value
    elif isinstance(cur, dict):
        cur[last] = value
    else:
        raise ValueError(
            f"cannot assign into non-container at {last!r} in path {dot_path!r}"
        )


def _pearson_corr(xs: list[float], ys: list[float]) -> float | None:
    n = min(len(xs), len(ys))
    if n < 10:
        return None
    else:
        pass
    x_slice = xs[-n:]
    y_slice = ys[-n:]
    mx = math.fsum(x_slice) / n
    my = math.fsum(y_slice) / n
    num = 0.0
    vx = 0.0
    vy = 0.0
    for xv, yv in zip(x_slice, y_slice, strict=True):
        dx = xv - mx
        dy = yv - my
        num += dx * dy
        vx += dx * dx
        vy += dy * dy
    denom = math.sqrt(vx * vy)
    if denom <= 1e-15:
        return None
    else:
        return max(-1.0, min(1.0, num / denom))


def _expand_grid_candidates(
    grid_cfg: dict[str, Any],
) -> tuple[str, list[dict[str, Any]], float, int]:
    base_spec = grid_cfg.get("base_spec")
    grid = grid_cfg.get("grid")
    if not isinstance(base_spec, dict) or not isinstance(grid, dict) or not grid:
        raise ValueError(
            "--grid-spec must contain dict fields 'base_spec' and non-empty 'grid'"
        )
    else:
        pass
    max_candidates = max(1, min(512, int(grid_cfg.get("max_candidates") or 64)))
    max_corr = float(
        grid_cfg.get("max_corr") if grid_cfg.get("max_corr") is not None else 0.85
    )
    top_k = max(1, int(grid_cfg.get("top_k") or 5))
    prefix = str(grid_cfg.get("prefix") or "grid").strip() or "grid"

    keys = sorted(str(k) for k in grid)
    val_lists: list[list[Any]] = []
    for k in keys:
        vals = grid[k]
        if not isinstance(vals, list) or not vals:
            raise ValueError(f"grid[{k!r}] must be a non-empty JSON list")
        else:
            val_lists.append(vals)

    base_name = str(base_spec.get("name") or prefix).strip() or prefix
    candidates: list[dict[str, Any]] = []
    for idx, combo in enumerate(itertools.product(*val_lists)):
        if idx >= max_candidates:
            break
        else:
            pass
        cand = copy.deepcopy(base_spec)
        tag_parts: list[str] = []
        for k, val in zip(keys, combo, strict=True):
            _set_nested_value(cand, k, val)
            short_k = k.split(".")[-1]
            tag_parts.append(f"{short_k}={val}")
        cand["name"] = f"{base_name} [{', '.join(tag_parts)}]"
        candidates.append(cand)
    return prefix, candidates, max_corr, top_k


def _record_stage0_audit_rows(
    db_path: Path,
    rows: list[tuple[str, str, str]],
) -> int:
    """Append Stage-0 rejections to `screening_audit` if writable (never strategy_trials)."""
    if not rows:
        return 0
    else:
        pass
    logged = 0
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")  # noqa: UP017
    audit_conn: sqlite3.Connection | None = None
    try:
        from app.data import store as tb_store

        audit_conn = sqlite3.connect(str(db_path))
        for family, spec_hash, reason in rows:
            try:
                inserted = tb_store.record_screening_audit(
                    audit_conn,
                    created_at=now_iso,
                    kind="strategy",
                    hypothesis_family=family,
                    spec_hash=spec_hash,
                    stage="stage0_grid_rejected",
                    reason=reason[:500],
                )
                if inserted:
                    logged += 1
                else:
                    pass
            except sqlite3.OperationalError:
                break
        audit_conn.commit()
    except (ImportError, sqlite3.OperationalError):
        pass
    finally:
        if audit_conn is not None:
            with contextlib.suppress(sqlite3.Error):
                audit_conn.close()
        else:
            pass
    return logged


def _run_stage0_grid_sweep(
    grid_spec_path: Path,
    *,
    queue_dir: Path,
    db_path: Path | None,
    args: argparse.Namespace,
) -> dict[str, Any]:
    """Expand `--grid-spec`, optionally run Stage-0 orthogonal sweep, and queue winners."""
    raw = json.loads(grid_spec_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("--grid-spec top-level JSON must be an object")
    else:
        pass
    prefix, candidates, max_corr, top_k = _expand_grid_candidates(raw)
    sweep_dir = queue_dir / "_grid_sweep"

    selected: list[dict[str, Any]] = []
    screened_in_process = False
    passed_stage0 = 0
    pruned_correlated = 0
    stage0_errors = 0
    stage0_audit_logged = 0
    stage0_rejections: list[tuple[str, str, str]] = []

    if db_path is not None and db_path.is_file():
        backend_dir = Path(__file__).resolve().parents[2] / "backend"
        if backend_dir.is_dir() and str(backend_dir) not in sys.path:
            sys.path.insert(0, str(backend_dir))
        else:
            pass
        try:
            from app.db import connect as tb_connect
            from app.domain import strategy_engine as eng
            from app.domain import strategy_fast as sf
            from app.domain import strategy_spec as sp
            from app.domain import strategy_validation as sv
            from app.domain import verify_core
            from app.screens import strategies as strategies_screen

            screened_in_process = True
            conn = tb_connect(db_path, readonly=True)
            try:
                bundle_cache: dict[Any, tuple[Any, eng.BundlePrepCache]] = {}
                scored: list[tuple[float, Any, dict[str, Any], list[float]]] = []
                for cand in candidates:
                    try:
                        parsed = sp.parse_strategy_spec(cand)
                        b_key = (
                            frozenset(sp.referenced_symbols(parsed)),
                            frozenset(sp.referenced_event_keys(parsed)),
                            frozenset(sp.referenced_macro_series(parsed)),
                            parsed.return_basis,
                            parsed.execution.cash_yield,
                        )
                        if b_key not in bundle_cache:
                            dev_bundle, _, _ = (
                                strategies_screen.load_strategy_market_bundle(
                                    conn,
                                    parsed,
                                    as_of=None,
                                    max_bar_date_exclusive=verify_core.FINAL_OOS_START,
                                    require_event_ledger=False,
                                )
                            )
                            bundle_cache[b_key] = (
                                dev_bundle,
                                eng.BundlePrepCache(dev_bundle),
                            )
                        else:
                            pass
                        bundle, pcache = bundle_cache[b_key]
                        m = sf.fast_screen_strategy_dev(
                            parsed,
                            bundle,
                            prep_cache=pcache,
                            include_returns=True,
                        )
                    except (ValueError, KeyError, TypeError):
                        stage0_errors += 1
                        continue
                    fam = sv.derive_strategy_hypothesis_family(parsed, {})
                    if not m.valid:
                        stage0_rejections.append(
                            (
                                fam,
                                parsed.spec_hash().lower(),
                                str(m.missing_reason or "invalid"),
                            )
                        )
                        continue
                    else:
                        pass
                    dd_ok = m.dev_max_dd_pct is not None and m.dev_max_dd_pct <= float(
                        args.max_dd_pct
                    )
                    act_ok = (
                        m.dev_active_ratio is not None
                        and m.dev_active_ratio >= float(args.min_active_ratio)
                    )
                    if parsed.objective_enum == "drawdown":
                        u_ok = m.delta_ulcer_pp is not None and m.delta_ulcer_pp > 0.0
                        m_ok = m.delta_mdd_pp is not None and m.delta_mdd_pp > 0.0
                        c_ok = (
                            m.cagr_giveup_pp is None
                            or m.cagr_giveup_pp <= MAX_DRAWDOWN_CAGR_GIVEUP_PP
                        )
                        perf_ok = (u_ok or m_ok) and c_ok
                        if m.delta_ulcer_pp is not None:
                            score = float(m.delta_ulcer_pp)
                        elif m.delta_mdd_pp is not None:
                            score = float(m.delta_mdd_pp)
                        else:
                            score = -1e9
                    else:
                        active_metric = _extract_active_excess_metric_obj(m)
                        perf_ok = active_metric is not None and active_metric >= float(
                            args.min_sharpe
                        )
                        score = active_metric if active_metric is not None else -1e9
                    if dd_ok and act_ok and perf_ok:
                        passed_stage0 += 1
                        scored.append((score, parsed, cand, list(m.stage_b_returns)))
                    else:
                        reasons: list[str] = []
                        if not dd_ok:
                            reasons.append("max_dd_pct")
                        else:
                            pass
                        if not act_ok:
                            reasons.append("min_active_ratio")
                        else:
                            pass
                        if not perf_ok:
                            reasons.append("perf_threshold")
                        else:
                            pass
                        stage0_rejections.append(
                            (
                                fam,
                                parsed.spec_hash().lower(),
                                ",".join(reasons) or "rejected",
                            )
                        )

                scored.sort(key=lambda item: (-item[0], str(item[2].get("name") or "")))
                kept_returns: list[list[float]] = []
                for _, parsed_c, cand, rets in scored:
                    if len(selected) >= top_k:
                        fam = sv.derive_strategy_hypothesis_family(parsed_c, {})
                        stage0_rejections.append(
                            (fam, parsed_c.spec_hash().lower(), "stage0_below_top_k")
                        )
                        continue
                    else:
                        pass
                    too_corr = False
                    if max_corr < 1.0 and rets:
                        for prev_rets in kept_returns:
                            corr = _pearson_corr(rets, prev_rets)
                            if corr is not None and abs(corr) > max_corr:
                                too_corr = True
                                break
                            else:
                                pass
                    else:
                        pass
                    if too_corr:
                        pruned_correlated += 1
                        fam = sv.derive_strategy_hypothesis_family(parsed_c, {})
                        stage0_rejections.append(
                            (fam, parsed_c.spec_hash().lower(), "stage0_correlated")
                        )
                        continue
                    else:
                        selected.append(cand)
                        kept_returns.append(rets)
            finally:
                conn.close()
            if not args.dry_run and stage0_rejections:
                stage0_audit_logged = _record_stage0_audit_rows(
                    db_path, stage0_rejections
                )
            else:
                pass
        except ImportError:
            screened_in_process = False
            selected = candidates[:top_k]
    else:
        selected = candidates[:top_k]

    queued_files: list[str] = []
    safe_prefix = re.sub(r"[^a-zA-Z0-9_-]+", "_", prefix).strip("_") or "grid"
    if not args.dry_run:
        sweep_dir.mkdir(parents=True, exist_ok=True)
        for idx, cand in enumerate(selected, start=1):
            c_hash = canonical_spec_hash(cand)
            fname = f"{safe_prefix}_{idx:03d}_{c_hash[:10]}.json"
            out_path = sweep_dir / fname
            _atomic_write_json(out_path, cand)
            queued_files.append(fname)
    else:
        for idx, cand in enumerate(selected, start=1):
            c_hash = canonical_spec_hash(cand)
            queued_files.append(f"{safe_prefix}_{idx:03d}_{c_hash[:10]}.json")

    return {
        "invoked": True,
        "grid_spec": str(grid_spec_path),
        "generated": len(candidates),
        "screened_in_process": screened_in_process,
        "passed_stage0": passed_stage0,
        "pruned_correlated": pruned_correlated,
        "stage0_errors": stage0_errors,
        "stage0_audit_logged": stage0_audit_logged,
        "queued_count": len(queued_files),
        "queued_files": queued_files,
    }


# ---------------------------------------------------------------------------
# Optional Stage-0 Factor Mining & CTA Compiler Hook (`--factor-mining`)
# ---------------------------------------------------------------------------


def _load_factor_compiler_module() -> Any:
    compiler_path = Path(__file__).resolve().parent / "factor_cta_compiler.py"
    spec = importlib.util.spec_from_file_location(
        "tb_factor_cta_compiler", compiler_path
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load factor compiler module from {compiler_path}")
    else:
        pass
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_unit_health(health_file: Path | None, payload: dict[str, Any]) -> None:
    """Atomically write `tb.unit_health/1` JSON (`0644`), preserving prior `last_ok_at`."""
    if health_file is None:
        return
    else:
        pass
    if health_file.is_symlink():
        raise OSError(f"refusing to write unit health through symlink: {health_file}")
    else:
        pass
    health_file.parent.mkdir(parents=True, exist_ok=True)
    merged = dict(payload)
    merged["schema_version"] = "tb.unit_health/1"
    if merged.get("status") == "ok":
        merged["last_ok_at"] = merged.get("last_run_at")
    elif not merged.get("last_ok_at") and health_file.is_file():
        try:
            prev = json.loads(health_file.read_text(encoding="utf-8"))
            if isinstance(prev, dict) and prev.get("last_ok_at"):
                merged["last_ok_at"] = str(prev["last_ok_at"])
            else:
                pass
        except (OSError, ValueError):
            pass
    else:
        pass
    tmp_path = health_file.with_suffix(f"{health_file.suffix}.tmp.{os.getpid()}")
    tmp_path.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.chmod(tmp_path, 0o644)
    os.replace(tmp_path, health_file)


def _read_budget_used(budget_path: Path, utc_date: str) -> int:
    if not budget_path.is_file():
        return 0
    else:
        pass
    try:
        raw = json.loads(budget_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if not isinstance(raw, dict) or raw.get("utc_date") != utc_date:
        return 0
    else:
        raw_used = raw.get("trials_used")
        if raw_used is None:
            raw_used = raw.get("used")
        else:
            pass
        if isinstance(raw_used, int) and not isinstance(raw_used, bool):
            return max(0, raw_used)
        else:
            return 0


def _sync_budget_file(budget_path: Path, *, utc_date: str, trials_used: int) -> None:
    payload: dict[str, Any] = {}
    if budget_path.is_file():
        try:
            raw = json.loads(budget_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("utc_date") == utc_date:
                payload = dict(raw)
            else:
                pass
        except (OSError, ValueError):
            payload = {}
    else:
        pass
    payload["utc_date"] = utc_date
    payload["trials_used"] = max(0, int(trials_used))
    _atomic_write_json(budget_path, payload)


def _archive_strategy_file(
    path: Path, *, queue_dir: Path, state_dir: Path, utc_date: str
) -> bool:
    """Move a processed file inside `queue_dir/strategies/` into `state_dir/archive/<date>/`."""
    if path.is_symlink():
        return False
    else:
        pass
    strategies_dir = (queue_dir / "strategies").resolve()
    try:
        resolved = path.resolve()
    except OSError:
        return False
    if not resolved.is_relative_to(strategies_dir) or not resolved.is_file():
        return False
    else:
        pass
    safe_date = re.sub(r"[^0-9\-]", "", utc_date) or "unknown"
    dest_dir = state_dir / "archive" / safe_date
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / path.name
    try:
        shutil.move(str(resolved), str(dest))
    except OSError:
        return False
    return True


def _run_factor_mining_stage(
    *,
    queue_dir: Path,
    state_dir: Path,
    utc_date: str,
    api_url: str | None,
    propose_cmd: str,
    candidates_file: Path | None,
    timeout: int,
    dry_run: bool,
    max_compiled: int = 3,
    opener: Any = None,
) -> dict[str, Any]:
    """Screen Stage-0 factor candidates over HTTP and compile survivors to `strategy/3`."""
    if not api_url:
        return {
            "invoked": True,
            "status": "skipped_no_api",
            "oos_accessed": False,
            "screened": 0,
            "passed": 0,
            "compiled": 0,
            "queued_files": [],
        }
    else:
        pass

    compiler = _load_factor_compiler_module()
    registry_path = state_dir / "factor_registry.json"
    registry = compiler.load_factor_registry(registry_path, utc_date)
    propose_info: dict[str, Any] | None = None

    if propose_cmd:
        propose_info = _run_generator_hook(
            propose_cmd,
            queue_dir=queue_dir,
            state_dir=state_dir,
            utc_date=utc_date,
            timeout=timeout,
        )
    else:
        pass

    source_file = (
        candidates_file
        if candidates_file is not None
        else (state_dir / "factor_proposals.json")
    )
    raw_candidates: list[dict[str, Any]] = []
    if source_file.is_file():
        try:
            loaded = json.loads(source_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            loaded = None
        if isinstance(loaded, dict) and isinstance(loaded.get("factors"), list):
            raw_candidates = [x for x in loaded["factors"] if isinstance(x, dict)]
        elif isinstance(loaded, list):
            raw_candidates = [x for x in loaded if isinstance(x, dict)]
        else:
            raw_candidates = []
    else:
        pass

    seen_hashes = compiler.registry_seen_hashes(registry)
    screened = 0
    passed_new = 0
    skipped_seen = 0
    cap_reached = False
    mining_errors: list[dict[str, str]] = []
    scrubbed_env = _scrubbed_agent_env()

    for item in raw_candidates:
        expr = compiler.normalize_expression(str(item.get("expression") or ""))
        if not expr:
            continue
        else:
            pass
        e_hash = compiler.expression_hash(expr)
        if e_hash in seen_hashes:
            skipped_seen += 1
            continue
        else:
            pass
        if compiler.remaining_daily_budget(registry) <= 0:
            cap_reached = True
            break
        else:
            pass
        name = str(item.get("name") or f"factor_{e_hash[:8]}")
        family = str(item.get("family") or "")
        hypothesis = str(item.get("economic_hypothesis") or "")
        mapping = (
            item.get("strategy3_mapping")
            if isinstance(item.get("strategy3_mapping"), dict)
            else {}
        )
        raw_panel = str(item.get("panel") or "").strip().lower()
        panel = raw_panel if raw_panel in compiler.PRE_REGISTERED_PANELS else None
        raw_syms = item.get("symbols")
        screen_symbols = (
            [str(s).strip().upper() for s in raw_syms if str(s).strip()]
            if isinstance(raw_syms, list) and raw_syms
            else (
                list(compiler.PRE_REGISTERED_PANELS[panel])
                if panel is not None
                else None
            )
        )
        try:
            resp = compiler.screen_factor_via_api(
                api_url=api_url,
                expression=expr,
                name=name,
                symbols=screen_symbols,
                panel=panel,
                window=compiler.DEFAULT_SCREEN_WINDOW,
                registry_returns=compiler.surviving_registry_returns(registry),
                timeout=float(min(timeout, 120)),
                environ=scrubbed_env,
                opener=opener,
            )
            resolved_syms = (
                screen_symbols
                if screen_symbols
                else (
                    resp.get("symbols")
                    if isinstance(resp.get("symbols"), list)
                    else None
                )
            )
            entry = compiler.record_screened_factor(
                registry,
                utc_date=utc_date,
                expression=expr,
                name=name,
                family=family,
                economic_hypothesis=hypothesis,
                strategy3_mapping=mapping,
                screen_result=resp["result"],
                panel=panel,
                symbols=resolved_syms,
            )
            seen_hashes.add(e_hash)
            screened += 1
            if entry.get("status") == "passed":
                passed_new += 1
            else:
                pass
        except compiler.FactorCapExceededError:
            cap_reached = True
            break
        except compiler.FactorCompilerError as exc:
            mining_errors.append({"expression": expr[:120], "error": str(exc)[:300]})

    survivors = [
        f
        for f in (registry.get("factors") or [])
        if isinstance(f, dict) and f.get("status") == "passed"
    ]
    compiled_specs = compiler.compile_factors_to_strategy3(
        survivors,
        max_combos=max_compiled,
        utc_date=utc_date,
    )
    existing_compiled = set(
        str(h) for h in (registry.get("compiled_strategy_hashes") or [])
    )
    strategies_dir = queue_dir / "strategies"
    safe_date = re.sub(r"[^0-9\-]", "", utc_date) or "unknown"
    queued_files: list[str] = []

    for idx, spec in enumerate(compiled_specs, start=1):
        s_hash = canonical_spec_hash(spec)
        if s_hash in existing_compiled:
            continue
        else:
            pass
        fname = f"fm_{safe_date}_{idx:02d}_{s_hash[:8]}.json"
        if not dry_run:
            _atomic_write_json(strategies_dir / fname, spec)
            existing_compiled.add(s_hash)
            registry.setdefault("compiled_strategy_hashes", []).append(s_hash)
        else:
            pass
        queued_files.append(fname)

    if not dry_run:
        compiler.save_factor_registry(registry_path, registry)
    else:
        pass

    return {
        "invoked": True,
        "status": "daily_cap_reached" if cap_reached else "ok",
        "oos_accessed": False,
        "propose": propose_info,
        "candidates_loaded": len(raw_candidates),
        "skipped_seen": skipped_seen,
        "screened": screened,
        "passed_new": passed_new,
        "daily_screened_count": int(registry.get("daily_screened_count") or 0),
        "max_daily_candidates": int(registry.get("max_daily_candidates") or 64),
        "total_survivors": len(survivors),
        "compiled": len(queued_files),
        "queued_files": queued_files,
        "errors": mining_errors,
    }


# ---------------------------------------------------------------------------
# Subprocess Invocations (`tb qualify`, optional Generator & Role-3 Critic)
# ---------------------------------------------------------------------------


def _run_generator_hook(
    cmd_str: str,
    *,
    queue_dir: Path,
    state_dir: Path,
    utc_date: str,
    timeout: int,
) -> dict[str, Any]:
    env = _scrubbed_agent_env(
        {
            "TB_QUEUE_DIR": str(queue_dir),
            "TB_STATE_DIR": str(state_dir),
            "TB_UTC_DATE": utc_date,
        }
    )
    argv = shlex.split(cmd_str)
    proc = subprocess.run(
        argv,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return {
        "invoked": True,
        "returncode": proc.returncode,
        "stdout_tail": proc.stdout.strip()[-400:],
        "stderr_tail": proc.stderr.strip()[-400:],
    }


def _tb_supports_protocol_flag(tb_prefix: list[str]) -> bool:
    cache_key = tuple(tb_prefix)
    if cache_key in _TB_PROTOCOL_FLAG_SUPPORT:
        return _TB_PROTOCOL_FLAG_SUPPORT[cache_key]
    else:
        pass
    supported = False
    try:
        proc = subprocess.run(
            [*tb_prefix, "strategies", "qualify", "--help"],
            env=_scrubbed_agent_env(),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        supported = proc.returncode == 0 and "--protocol-version" in proc.stdout
    except (OSError, subprocess.SubprocessError):
        supported = False
    _TB_PROTOCOL_FLAG_SUPPORT[cache_key] = supported
    return supported


def _invoke_tb_qualify(
    tb_prefix: list[str],
    *,
    kind: str,
    spec_path: Path,
    api_url: str | None,
    db_path: Path | None,
    commit: bool,
    max_daily_trials: int,
    budget_file: Path,
    args: argparse.Namespace,
) -> tuple[int, dict[str, Any] | None, str]:
    subcmd = "strategies" if kind == "strategy" else "events"
    argv: list[str] = [
        *tb_prefix,
        subcmd,
        "qualify",
        f"--spec={spec_path}",
        "--compact",
    ]
    if api_url is not None:
        argv.extend(["--api", api_url])
    elif db_path is not None:
        argv.extend(["--db", str(db_path)])
    else:
        pass

    if kind == "strategy":
        argv.extend(
            [
                "--min-sharpe",
                str(args.min_sharpe),
                "--max-dd-pct",
                str(args.max_dd_pct),
                "--min-active-ratio",
                str(args.min_active_ratio),
                "--mc-paths",
                str(args.mc_paths),
                "--mc-horizon",
                str(args.mc_horizon),
            ]
        )
        if commit and _tb_supports_protocol_flag(tb_prefix):
            proto_ver = str(
                getattr(args, "protocol_version", DEFAULT_PROTOCOL_VERSION)
            ).strip()
            if proto_ver:
                argv.extend(["--protocol-version", proto_ver])
            else:
                pass
        else:
            pass
    else:
        argv.extend(
            [
                "--min-episodes",
                str(args.min_episodes),
                "--min-excess-pp",
                str(args.min_excess_pp),
                "--min-same-sign-pct",
                str(args.min_same_sign_pct),
                "--min-median-excess-pp",
                str(args.min_median_excess_pp),
            ]
        )

    if getattr(args, "audit_screening", False) and not commit:
        argv.append("--audit-screening")
    else:
        pass

    if commit:
        argv.extend(
            [
                "--commit",
                "--max-daily-trials",
                str(max_daily_trials),
                "--budget-file",
                str(budget_file),
            ]
        )
    else:
        pass

    if args.dry_run:
        argv.append("--dry-run")
    else:
        pass

    proc = subprocess.run(
        argv,
        env=_scrubbed_agent_env(),
        capture_output=True,
        text=True,
        timeout=int(args.timeout),
        check=False,
    )
    parsed: dict[str, Any] | None = None
    if proc.stdout.strip():
        try:
            obj = json.loads(proc.stdout)
            if isinstance(obj, dict):
                parsed = obj
            else:
                pass
        except ValueError:
            parsed = None
    else:
        pass
    return proc.returncode, parsed, proc.stderr.strip()


def _run_role3_critic(
    cmd_str: str,
    *,
    kind: str,
    spec_path: Path,
    spec_payload: dict[str, Any],
    qualify_data: dict[str, Any],
    state_dir: Path,
    timeout: int,
) -> dict[str, Any]:
    """Invoke zero-context Role-3 counter-thesis critic (ZERO tokens) on promote_ready survivors."""
    critic_bundle = {
        "schema_version": "tb.loop_b.critic_input/1",
        "kind": kind,
        "spec_name": spec_payload.get("name"),
        "spec_file": spec_path.name,
        "spec": spec_payload,
        "qualify_scorecard": qualify_data,
        "mandatory_questions": [
            "failure_regime",
            "crisis_tail_pain",
            "pseudo_diversification",
            "observable_kill_switch",
        ],
    }
    input_json = json.dumps(critic_bundle, ensure_ascii=False, indent=2)
    tmp_in = state_dir / f".critic_in_{os.getpid()}.json"
    _atomic_write_text(tmp_in, input_json)
    try:
        env = _scrubbed_agent_env(
            {"TB_CRITIC_INPUT_JSON": str(tmp_in)},
            strip_agent_token=True,
        )
        argv = shlex.split(cmd_str)
        proc = subprocess.run(
            argv,
            input=input_json,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    finally:
        with contextlib.suppress(OSError):
            tmp_in.unlink(missing_ok=True)

    raw_out = proc.stdout.strip()
    if proc.returncode != 0:
        return {
            "invoked": True,
            "ok": False,
            "verdict": "error",
            "memo": proc.stderr.strip() or f"critic exited with code {proc.returncode}",
        }
    else:
        pass

    try:
        parsed = json.loads(raw_out)
        if isinstance(parsed, dict):
            return {
                "invoked": True,
                "ok": True,
                "verdict": str(parsed.get("verdict") or "reviewed"),
                "memo": str(
                    parsed.get("memo") or parsed.get("summary") or raw_out[:2400]
                ),
                "details": parsed,
            }
        else:
            pass
    except ValueError:
        pass

    return {
        "invoked": True,
        "ok": True,
        "verdict": "reviewed",
        "memo": raw_out[:2400] if raw_out else "(empty critic output)",
    }


# ---------------------------------------------------------------------------
# Same-UTC-Day Inbox Merge & Enriched Daily Human OOS Review Inbox Renderer
# ---------------------------------------------------------------------------


def _record_identity_key(rec: dict[str, Any]) -> str:
    tb_hash = str(rec.get("tb_spec_hash") or "").strip().lower()
    c_hash = str(rec.get("spec_hash") or "").strip().lower()
    kind = str(rec.get("kind") or "unknown")
    return f"{kind}:{tb_hash or c_hash or rec.get('file', '')}"


def _error_identity_key(err: dict[str, Any]) -> str:
    return (
        f"{err.get('file', '')}|{err.get('stage', '')}|"
        f"{err.get('spec_hash', '')}|{err.get('returncode', '')}"
    )


def _merge_records_by_key(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in existing:
        k = _record_identity_key(item)
        if k not in by_key:
            order.append(k)
        else:
            pass
        by_key[k] = item
    for item in incoming:
        k = _record_identity_key(item)
        if k not in by_key:
            order.append(k)
        else:
            pass
        by_key[k] = item
    return [by_key[k] for k in order]


def _merge_errors_by_key(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for err in existing:
        k = _error_identity_key(err)
        if k not in by_key:
            order.append(k)
        else:
            pass
        by_key[k] = err
    for err in incoming:
        k = _error_identity_key(err)
        if k not in by_key:
            order.append(k)
        else:
            pass
        by_key[k] = err
    return [by_key[k] for k in order]


def _merge_factor_mining(prev_fm: Any, cur_fm: Any) -> dict[str, Any] | None:
    """Merge Stage-0 factor mining summaries across same-UTC-day Loop (b) cycles."""
    prev_is_dict = isinstance(prev_fm, dict)
    cur_is_dict = isinstance(cur_fm, dict)
    if not prev_is_dict and not cur_is_dict:
        return None
    elif prev_is_dict and not cur_is_dict:
        return copy.deepcopy(prev_fm)
    elif cur_is_dict and not prev_is_dict:
        return copy.deepcopy(cur_fm)
    else:
        pass

    queued_files: list[str] = []
    seen_q: set[str] = set()
    for src in (prev_fm, cur_fm):
        raw_qf = src.get("queued_files")
        if not isinstance(raw_qf, list):
            continue
        else:
            pass
        for fname in raw_qf:
            fname_s = str(fname).strip()
            if fname_s and fname_s not in seen_q:
                seen_q.add(fname_s)
                queued_files.append(fname_s)
            else:
                pass

    merged_errors: list[dict[str, Any]] = []
    seen_err_keys: set[tuple[str, str]] = set()
    for src in (prev_fm, cur_fm):
        raw_errs = src.get("errors")
        if not isinstance(raw_errs, list):
            continue
        else:
            pass
        for err in raw_errs:
            if not isinstance(err, dict):
                continue
            else:
                pass
            ek = (str(err.get("expression") or ""), str(err.get("error") or ""))
            if ek not in seen_err_keys:
                seen_err_keys.add(ek)
                merged_errors.append(copy.deepcopy(err))
            else:
                pass

    prev_status = str(prev_fm.get("status") or "")
    cur_status = str(cur_fm.get("status") or "")
    if prev_status == "daily_cap_reached" or cur_status == "daily_cap_reached":
        status = "daily_cap_reached"
    elif (
        cur_status == "skipped_no_api"
        and prev_status
        and prev_status != "skipped_no_api"
    ):
        status = prev_status
    else:
        status = cur_status or prev_status or "ok"

    if cur_fm.get("propose") is not None:
        propose = copy.deepcopy(cur_fm["propose"])
    else:
        propose = copy.deepcopy(prev_fm.get("propose"))

    if queued_files:
        compiled = len(queued_files)
    else:
        compiled = int(prev_fm.get("compiled") or 0) + int(cur_fm.get("compiled") or 0)

    return {
        "invoked": bool(prev_fm.get("invoked")) or bool(cur_fm.get("invoked")),
        "status": status,
        "oos_accessed": bool(prev_fm.get("oos_accessed"))
        or bool(cur_fm.get("oos_accessed")),
        "propose": propose,
        "candidates_loaded": int(prev_fm.get("candidates_loaded") or 0)
        + int(cur_fm.get("candidates_loaded") or 0),
        "skipped_seen": int(prev_fm.get("skipped_seen") or 0)
        + int(cur_fm.get("skipped_seen") or 0),
        "screened": int(prev_fm.get("screened") or 0)
        + int(cur_fm.get("screened") or 0),
        "passed_new": int(prev_fm.get("passed_new") or 0)
        + int(cur_fm.get("passed_new") or 0),
        "daily_screened_count": max(
            int(prev_fm.get("daily_screened_count") or 0),
            int(cur_fm.get("daily_screened_count") or 0),
        ),
        "max_daily_candidates": int(
            cur_fm.get("max_daily_candidates")
            or prev_fm.get("max_daily_candidates")
            or 64
        ),
        "total_survivors": max(
            int(prev_fm.get("total_survivors") or 0),
            int(cur_fm.get("total_survivors") or 0),
        ),
        "compiled": compiled,
        "queued_files": queued_files,
        "errors": merged_errors,
    }


def merge_daily_inbox_summary(
    inbox_json_path: Path,
    current_summary: dict[str, Any],
) -> dict[str, Any]:
    """Merge current cycle results into cumulative same-UTC-day inbox state (never clobber)."""
    utc_date = current_summary["utc_date"]
    prev: dict[str, Any] | None = None
    if inbox_json_path.is_file():
        try:
            loaded = json.loads(inbox_json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and loaded.get("utc_date") == utc_date:
                prev = loaded
            else:
                pass
        except (OSError, ValueError):
            prev = None
    else:
        pass

    if prev is None:
        merged = copy.deepcopy(current_summary)
        merged["schema_version"] = "tb.loop_b.inbox_day/1"
        merged["run_count"] = 1
        return merged
    else:
        pass

    survivors = _merge_records_by_key(
        list(prev.get("survivors") or []),
        list(current_summary.get("survivors") or []),
    )
    stage2_failed = _merge_records_by_key(
        list(prev.get("stage2_failed") or []),
        list(current_summary.get("stage2_failed") or []),
    )
    stage1_rejected = _merge_records_by_key(
        list(prev.get("stage1_rejected") or []),
        list(current_summary.get("stage1_rejected") or []),
    )
    resolved_keys = {
        _record_identity_key(r) for r in (*survivors, *stage2_failed, *stage1_rejected)
    }
    raw_deferred = _merge_records_by_key(
        list(prev.get("deferred_budget") or []),
        list(current_summary.get("deferred_budget") or []),
    )
    deferred_budget = [
        r for r in raw_deferred if _record_identity_key(r) not in resolved_keys
    ]
    raw_deferred_div = _merge_records_by_key(
        list(prev.get("deferred_diversity") or []),
        list(current_summary.get("deferred_diversity") or []),
    )
    deferred_diversity = [
        r for r in raw_deferred_div if _record_identity_key(r) not in resolved_keys
    ]
    errors = _merge_errors_by_key(
        list(prev.get("errors") or []),
        list(current_summary.get("errors") or []),
    )

    prev_counts = prev.get("counts") or {}
    cur_counts = current_summary.get("counts") or {}
    prev_budget = prev.get("budget") or {}
    cur_budget = current_summary.get("budget") or {}

    return {
        "schema_version": "tb.loop_b.inbox_day/1",
        "run_count": int(prev.get("run_count") or 1) + 1,
        "status": current_summary["status"],
        "utc_date": utc_date,
        "generated_at": current_summary["generated_at"],
        "transport": current_summary["transport"],
        "ui_base_url": current_summary.get("ui_base_url") or prev.get("ui_base_url"),
        "oos_accessed": False,
        "inbox_path": current_summary["inbox_path"],
        "factor_mining": _merge_factor_mining(
            prev.get("factor_mining"), current_summary.get("factor_mining")
        ),
        "budget": {
            "max_daily_trials": int(cur_budget.get("max_daily_trials") or 0),
            "used_before": int(prev_budget.get("used_before") or 0),
            "used_after": max(
                int(prev_budget.get("used_after") or 0),
                int(cur_budget.get("used_after") or 0),
            ),
            "reached": bool(prev_budget.get("reached"))
            or bool(cur_budget.get("reached")),
        },
        "counts": {
            "queued": max(
                int(prev_counts.get("queued") or 0), int(cur_counts.get("queued") or 0)
            ),
            "skipped_seen": int(prev_counts.get("skipped_seen") or 0)
            + int(cur_counts.get("skipped_seen") or 0),
            "invalid": int(prev_counts.get("invalid") or 0)
            + int(cur_counts.get("invalid") or 0),
            "stage0_audit_logged": int(prev_counts.get("stage0_audit_logged") or 0)
            + int(cur_counts.get("stage0_audit_logged") or 0),
            "stage1_screened": int(prev_counts.get("stage1_screened") or 0)
            + int(cur_counts.get("stage1_screened") or 0),
            "stage1_rejected": len(stage1_rejected),
            "stage1_passed": int(prev_counts.get("stage1_passed") or 0)
            + int(cur_counts.get("stage1_passed") or 0),
            "stage2_committed": int(prev_counts.get("stage2_committed") or 0)
            + int(cur_counts.get("stage2_committed") or 0),
            "deferred_budget": len(deferred_budget),
            "deferred_diversity": len(deferred_diversity),
            "promote_ready": len(survivors),
            "errors": len(errors),
        },
        "survivors": survivors,
        "stage2_failed": stage2_failed,
        "stage1_rejected": stage1_rejected,
        "deferred_budget": deferred_budget,
        "deferred_diversity": deferred_diversity,
        "errors": errors,
    }


def _stage2_failure_numeric_delta(kind: str, qd: dict[str, Any]) -> str:
    s2 = qd.get("stage2") or {}
    parts: list[str] = []
    if kind == "strategy":
        p_val = s2.get("p_family")
        q_val = s2.get("fdr_q")
        worst_dd = s2.get("worst_mc_mdd_p95_pct")
        dd_lim = s2.get("max_tolerable_dd_pct")
        min_trl_s = s2.get("min_trl_sessions")
        n_dev = qd.get("n_sessions_dev")
        if p_val is not None:
            parts.append(f"p={_fmt_num(p_val, 4)}")
        else:
            pass
        if q_val is not None:
            parts.append(f"q={_fmt_num(q_val, 4)}")
        else:
            pass
        if worst_dd is not None and dd_lim is not None:
            delta_dd = float(worst_dd) - float(dd_lim)
            parts.append(
                f"MC_P95={_fmt_num(worst_dd, 1, '%')} vs {_fmt_num(dd_lim, 1, '%')} "
                f"({_fmt_signed(delta_dd, 1, 'pp')})"
            )
        else:
            pass
        if s2.get("min_trl_passed") is False and min_trl_s is not None and n_dev:
            parts.append(f"MinTRL={_fmt_num(min_trl_s, 0)}d > {n_dev}d")
        else:
            pass
    else:
        p_val = s2.get("p_value")
        q_val = s2.get("fdr_q")
        n_ep = s2.get("n_episodes_dev")
        stat_obs = s2.get("stat_obs_pp")
        if n_ep is not None:
            parts.append(f"N={n_ep}")
        else:
            pass
        if stat_obs is not None:
            parts.append(f"excess={_fmt_num(stat_obs, 2, 'pp')}")
        else:
            pass
        if p_val is not None:
            parts.append(f"p={_fmt_num(p_val, 4)}")
        else:
            pass
        if q_val is not None:
            parts.append(f"q={_fmt_num(q_val, 4)}")
        else:
            pass
    return "; ".join(parts) if parts else "—"


def render_daily_inbox(summary: dict[str, Any]) -> str:
    """Render enriched Daily Human OOS Review Inbox Markdown (`<state-dir>/inbox/YYYY-MM-DD.md`)."""
    utc_date = summary["utc_date"]
    counts = summary["counts"]
    budget = summary["budget"]
    transport = _sanitize_md_inline(summary["transport"])
    ui_base = _resolve_ui_base_url(summary.get("ui_base_url"), None)
    run_count = int(summary.get("run_count") or 1)
    lines: list[str] = [
        f"# Daily Human OOS Review Inbox · {utc_date}",
        "",
        "> **Strict Isolation Notice**: This digest was generated by automated Loop (b) using "
        "`TB_AGENT_TOKEN` only (`oos_accessed=false`). **Zero OOS data has been unsealed.**",
        "> **Anti-Cognitive-Surrender Order**: Inspect raw TradingBoard Tearsheet, crisis anatomy, "
        "MC fan/histograms, and `/market` cross-asset $N_{\\text{eff}}$ **before** reading the "
        "Role-3 counter-thesis memo or executing any `TB_HUMAN_TOKEN` command below.",
        "",
        "## Run Summary",
        "",
        f"- Generated (UTC): `{summary['generated_at']}` · Cycles merged today: `{run_count}`",
        f"- Transport: `{transport}` · Status: `{summary['status']}` · `oos_accessed=false`",
        f"- Daily Stage-2 Trial Budget (UTC): `{budget['used_after']}/{budget['max_daily_trials']}`"
        + (" (`DAILY_TRIAL_BUDGET_REACHED`)" if budget["reached"] else ""),
        f"- Queue Scanned: `{counts['queued']}` | Deduplicated: `{counts['skipped_seen']}` | "
        f"Invalid: `{counts['invalid']}` | Errors: `{counts.get('errors', 0)}`",
        f"- Stage-1 Screened: `{counts['stage1_screened']}` | "
        f"Stage-1 Rejected (0 ledger rows): `{counts['stage1_rejected']}` | "
        f"Stage-1 Passed: `{counts['stage1_passed']}`",
        f"- Stage-2 Committed: `{counts['stage2_committed']}` | "
        f"Deferred (Budget): `{counts['deferred_budget']}` | "
        f"**Promote-Ready Survivors**: `{counts['promote_ready']}`",
        "",
    ]

    fm = summary.get("factor_mining")
    if isinstance(fm, dict) and fm.get("invoked"):
        fm_status = _sanitize_md_inline(fm.get("status") or "ok", max_len=40)
        fm_daily = int(fm.get("daily_screened_count") or 0)
        fm_cap = int(fm.get("max_daily_candidates") or 64)
        fm_screened = int(fm.get("screened") or 0)
        fm_passed = int(fm.get("passed_new") or 0)
        fm_survivors = int(fm.get("total_survivors") or 0)
        fm_compiled = int(fm.get("compiled") or 0)
        fm_errors = len(fm.get("errors") or [])
        raw_qf = fm.get("queued_files")
        fm_queued: list[str] = []
        if isinstance(raw_qf, list):
            for name in raw_qf:
                cleaned = _sanitize_md_inline(name, max_len=80).replace("`", "")
                if cleaned:
                    fm_queued.append(cleaned)
                else:
                    pass
        else:
            pass
        lines.extend(
            [
                "## Stage-0 Factor Mining Summary (Dev-Only, OOS Sealed)",
                "",
                f"- Status: `{fm_status}` | Daily Cap: `{fm_daily}/{fm_cap}` | "
                f"Screened: `{fm_screened}` | Passed New: `{fm_passed}` | "
                f"Total Survivors: `{fm_survivors}` | Compiled: `{fm_compiled}` | "
                f"Errors: `{fm_errors}`",
            ]
        )
        if fm_queued:
            joined = ", ".join(f"`{name}`" for name in fm_queued)
            lines.append(f"- Queued Strategy Specs: {joined}")
        else:
            pass
        lines.append("")
    else:
        pass

    survivors: list[dict[str, Any]] = summary.get("survivors") or []
    lines.append("## Promote-Ready Survivors (Awaiting Human OOS Unseal)")
    lines.append("")
    if not survivors:
        lines.append("_No new `promote_ready=true` survivors in this run._")
        lines.append("")
    else:
        for item in survivors:
            qd = item["qualify_data"]
            kind = item["kind"]
            title = _sanitize_md_inline(
                item.get("name") or item.get("file") or "unnamed"
            )
            lines.append(f"### [{kind.upper()}] {title} (`{item['spec_hash'][:12]}`)")
            lines.append("")
            if kind == "strategy":
                s2 = qd.get("stage2") or {}
                obs = (qd.get("prefilter") or {}).get("observed") or {}
                spec_sum = qd.get("spec_summary") or {}
                strat_id = qd.get("strategy_id")
                tearsheet_url = (
                    f"{ui_base}/quant?tab=strategies&strategy={strat_id}"
                    if strat_id is not None
                    else f"{ui_base}/quant?tab=strategies"
                )
                worst_dd = _fmt_num(s2.get("worst_mc_mdd_p95_pct"), 2, "%")
                dd_lim = _fmt_num(s2.get("max_tolerable_dd_pct"), 2, "%")
                es95 = _fmt_num(s2.get("worst_mc_es_95_pct"), 2, "%")
                tuw_p95 = _fmt_num(s2.get("worst_mc_tuw_p95_sessions"), 0, "d")
                plateau_pct = (
                    _fmt_num(float(s2["plateau_pass_fraction"]) * 100.0, 1, "%")
                    if isinstance(s2.get("plateau_pass_fraction"), (int, float))
                    else "—"
                )
                u_sample = ", ".join(
                    str(x) for x in (spec_sum.get("universe_sample") or [])
                )
                spec_line = (
                    f"objective=`{spec_sum.get('objective_enum') or '—'}` · "
                    f"universe=`{spec_sum.get('universe_size') or '—'}`"
                    + (
                        f" ({_sanitize_md_inline(u_sample, max_len=64)})"
                        if u_sample
                        else ""
                    )
                    + f" · cadence=`{spec_sum.get('cadence') or '—'}` · "
                    f"sizing=`{spec_sum.get('sizing_mode') or '—'}` · "
                    f"regime=`{spec_sum.get('regime_mode') or '—'}`"
                )
                strat_key_clean = _sanitize_md_inline(qd.get("strategy_key"))
                fam_clean = _sanitize_md_inline(qd.get("hypothesis_family"))
                lines.extend(
                    [
                        f"- Strategy ID: `#{strat_id}` (`{strat_key_clean}`) · "
                        f"Tearsheet: [{tearsheet_url}]({tearsheet_url})",
                        f"- Spec Summary: {spec_line}",
                        f"- Dev Span: `{qd.get('dev_start')}` → `{qd.get('dev_end')}` "
                        f"({qd.get('n_sessions_dev')} sessions) · Family: `{fam_clean}`",
                        f"- Dev vs Bench B: CAGR `{_fmt_num(obs.get('dev_cagr_b_pct'), 2, '%')}` "
                        f"vs Bench B `{_fmt_num(obs.get('bench_b_cagr_pct'), 2, '%')}` "
                        f"(giveup `{_fmt_signed(obs.get('cagr_giveup_pp'), 2, ' pp')}`) · "
                        f"MaxDD `{_fmt_num(obs.get('dev_max_dd_pct'), 2, '%')}` "
                        f"(ΔMaxDD `{_fmt_signed(obs.get('delta_mdd_pp'), 2, ' pp')}` · "
                        f"ΔUlcer `{_fmt_signed(obs.get('delta_ulcer_pp'), 2, ' pp')}`) · "
                        f"HAC Sharpe `{_fmt_num(obs.get('dev_sharpe_b'), 3)}`",
                        f"- Statistical Rigor: `p_value={_fmt_num(s2.get('p_family'), 4)}` · "
                        f"`fdr_q={_fmt_num(s2.get('fdr_q'), 4)}` · `M={s2.get('fdr_m') or '—'}` · "
                        f"`DSR={_fmt_num(s2.get('dsr'), 3)}` · `Plateau={plateau_pct}` · "
                        f"`Turnover={_fmt_num(obs.get('dev_annualized_turnover'), 2, 'x/yr')}` · "
                        f"`Breakeven={_fmt_num(s2.get('breakeven_multiplier'), 2, 'x')}`",
                        f"- D2 Risk & Tail: `MinTRL={s2.get('min_trl_passed')}` · "
                        f"`regime_collapse={s2.get('regime_collapse_detected')}` · "
                        f"**Worst MC P95 MaxDD**: `{worst_dd}` (`{s2.get('worst_mc_engine')}`) "
                        f"vs limit `{dd_lim}` · `ES_95={es95}` · `TUW_P95={tuw_p95}`",
                    ]
                )
            else:
                s2 = qd.get("stage2") or {}
                obs = (qd.get("prefilter") or {}).get("observed") or {}
                ev_id = qd.get("event_id")
                ev_url = f"{ui_base}/quant?tab=events"
                lines.extend(
                    [
                        f"- Event ID: `#{ev_id}` (`{_sanitize_md_inline(qd.get('event_key'))}`) · "
                        f"Family: `{_sanitize_md_inline(qd.get('hypothesis_family'))}` · "
                        f"Workbench: [{ev_url}]({ev_url})",
                        f"- Dev Episodes: `{s2.get('n_episodes_dev')}` · "
                        f"Dev Excess Mean: `{_fmt_num(s2.get('stat_obs_pp'), 2, ' pp')}` · "
                        f"Same-Sign: `{_fmt_num(obs.get('same_sign_pct'), 1, '%')}` · "
                        f"Median Excess: `{_fmt_num(obs.get('median_excess_pp'), 2, ' pp')}`",
                        f"- Statistical Rigor: `p_value={_fmt_num(s2.get('p_value'), 4)}` · "
                        f"`fdr_q={_fmt_num(s2.get('fdr_q'), 4)}` · `M={s2.get('fdr_m') or '—'}`",
                    ]
                )

            critic = item.get("critic")
            if isinstance(critic, dict) and critic.get("invoked"):
                verdict_clean = _sanitize_md_inline(
                    critic.get("verdict") or "reviewed", max_len=40
                )
                lines.append(f"- Role-3 Counter-Thesis Verdict: **`{verdict_clean}`**")
                memo_lines = _sanitize_md_lines(critic.get("memo"))
                for mline in memo_lines:
                    lines.append(f"  > {mline}" if mline else "  >")
            else:
                lines.append(
                    "- Role-3 Counter-Thesis Verdict: _Not configured "
                    "(`TB_RESEARCH_CRITIC_CMD` unset); "
                    "run manual zero-context Role-3 review before OOS unseal._"
                )

            human_cmd = qd.get("human_next_command")
            lines.extend(
                ["", "**Human-Only OOS Unseal & Promotion Commands**:", "", "```bash"]
            )
            if human_cmd:
                lines.append(_sanitize_md_inline(human_cmd, max_len=600))
            else:
                pass
            if kind == "strategy" and qd.get("strategy_id") is not None:
                sid = qd["strategy_id"]
                lines.append("# Only AFTER promote-check passes OOS & human approves:")
                lines.append(
                    f"TB_HUMAN_TOKEN=<TB_HUMAN_TOKEN> tb strategies promote {sid} "
                    f"--confirm-publish{item.get('transport_suffix', '')}"
                )
            elif kind == "event" and qd.get("event_id") is not None:
                eid = qd["event_id"]
                lines.append("# Only AFTER promote-check passes OOS & human approves:")
                lines.append(
                    f"TB_HUMAN_TOKEN=<TB_HUMAN_TOKEN> tb events publish {eid} "
                    f"--confirm-publish{item.get('transport_suffix', '')}"
                )
            else:
                pass
            lines.extend(["```", ""])

    stage2_failed: list[dict[str, Any]] = summary.get("stage2_failed") or []
    if stage2_failed:
        lines.extend(
            [
                "## Stage-2 Qualification Failures",
                "",
                "| Kind | File | Spec Hash | Stage | Numeric Deltas | Failing Gates |",
                "|---|---|---|---|---|---|",
            ]
        )
        for item in stage2_failed:
            qd = item["qualify_data"]
            gates = (
                ", ".join(g.get("code", "") for g in (qd.get("failing_gates") or []))
                or "—"
            )
            deltas = _stage2_failure_numeric_delta(item["kind"], qd)
            lines.append(
                f"| {_sanitize_md_cell(item['kind'])} | `{_sanitize_md_cell(item['file'])}` | "
                f"`{item['spec_hash'][:12]}` | `{_sanitize_md_cell(qd.get('stage'))}` | "
                f"{_sanitize_md_cell(deltas)} | `{_sanitize_md_cell(gates)}` |"
            )
        lines.append("")
    else:
        pass

    stage1_rejected: list[dict[str, Any]] = summary.get("stage1_rejected") or []
    if stage1_rejected:
        lines.extend(
            [
                "## Stage-1 Zero-Ledger Rejections (0 FDR Cost)",
                "",
                "| Kind | File | Spec Hash | Reasons |",
                "|---|---|---|---|",
            ]
        )
        for item in stage1_rejected:
            qd = item["qualify_data"]
            reasons = (
                "; ".join((qd.get("prefilter") or {}).get("failed_reasons") or [])
                or "—"
            )
            lines.append(
                f"| {_sanitize_md_cell(item['kind'])} | `{_sanitize_md_cell(item['file'])}` | "
                f"`{item['spec_hash'][:12]}` | {_sanitize_md_cell(reasons)} |"
            )
        lines.append("")
    else:
        pass

    deferred: list[dict[str, Any]] = summary.get("deferred_budget") or []
    if deferred:
        lines.extend(
            [
                "## Deferred by Daily Trial Budget (`DAILY_TRIAL_BUDGET_REACHED`)",
                "",
                *(
                    f"- `{_sanitize_md_inline(item['file'])}` "
                    f"(`{item['kind']}`, `{item['spec_hash'][:12]}`)"
                    for item in deferred
                ),
                "",
            ]
        )
    else:
        pass

    deferred_div: list[dict[str, Any]] = summary.get("deferred_diversity") or []
    if deferred_div:
        lines.extend(
            [
                "## Deferred by Family Diversity Cap (`max_per_family`)",
                "",
                *(
                    f"- `{_sanitize_md_inline(item['file'])}` "
                    f"(`{item['kind']}`, `{item['spec_hash'][:12]}`)"
                    for item in deferred_div
                ),
                "",
            ]
        )
    else:
        pass

    err_items: list[dict[str, Any]] = summary.get("errors") or []
    if err_items:
        lines.extend(
            [
                "## Errors",
                "",
                "| File | Stage | Return Code | Error |",
                "|---|---|---|---|",
            ]
        )
        for err in err_items:
            rc_val = err.get("returncode")
            rc_str = str(rc_val) if rc_val is not None else "—"
            lines.append(
                f"| `{_sanitize_md_cell(err.get('file') or '—')}` | "
                f"`{_sanitize_md_cell(err.get('stage') or '—')}` | `{rc_str}` | "
                f"{_sanitize_md_cell(err.get('error') or '—')} |"
            )
        lines.append("")
    else:
        pass

    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Main Orchestration Cycle
# ---------------------------------------------------------------------------


def run_cycle(args: argparse.Namespace) -> dict[str, Any]:
    """Execute one complete 2-stage Loop (b) research cycle."""
    now_utc = datetime.now(timezone.utc)  # noqa: UP017
    utc_date = args.utc_date.strip() if args.utc_date else now_utc.date().isoformat()
    generated_at = now_utc.isoformat(timespec="seconds")

    queue_dir: Path = args.queue_dir
    state_dir: Path = args.state_dir
    state_dir.mkdir(parents=True, exist_ok=True)
    pause_file = state_dir / "PAUSE"
    state_path = state_dir / "state.json"
    budget_file = state_dir / "budget.json"
    inbox_path = state_dir / "inbox" / f"{utc_date}.md"
    inbox_json_path = state_dir / "inbox" / f"{utc_date}.json"

    if args.api and args.db:
        raise ValueError("--api and --db are mutually exclusive")
    else:
        pass

    transport_label = (
        f"api:{args.api}" if args.api else (f"db:{args.db}" if args.db else "default")
    )
    if args.api:
        transport_suffix = f" --api {shlex.quote(str(args.api))}"
    elif args.db:
        transport_suffix = f" --db {shlex.quote(str(args.db))}"
    else:
        transport_suffix = ""
    ui_base_url = _resolve_ui_base_url(getattr(args, "ui_url", None), args.api)

    state = load_state(state_path, utc_date)
    max_daily = int(args.max_daily_trials)
    raw_health = (
        getattr(args, "health_file", None)
        or os.environ.get("TB_RESEARCH_HEALTH_FILE", "").strip()
    )
    health_file = Path(raw_health) if raw_health else None

    if pause_file.exists():
        summary = {
            "schema_version": "tb.loop_b.run/1",
            "status": "paused",
            "utc_date": utc_date,
            "generated_at": generated_at,
            "transport": transport_label,
            "ui_base_url": ui_base_url,
            "oos_accessed": False,
            "pause_file": str(pause_file),
            "inbox_path": str(inbox_path),
            "budget": {
                "max_daily_trials": max_daily,
                "used_before": state["daily_trials_used"],
                "used_after": state["daily_trials_used"],
                "reached": state["daily_trials_used"] >= max_daily,
            },
            "counts": {
                "queued": 0,
                "skipped_seen": 0,
                "invalid": 0,
                "stage1_screened": 0,
                "stage1_rejected": 0,
                "stage1_passed": 0,
                "stage2_committed": 0,
                "deferred_budget": 0,
                "promote_ready": 0,
                "errors": 0,
            },
            "survivors": [],
            "stage2_failed": [],
            "stage1_rejected": [],
            "deferred_budget": [],
            "errors": [],
        }
        if not args.dry_run:
            _write_unit_health(
                health_file,
                {
                    "unit": "tb-research-loop",
                    "status": "paused",
                    "exit_code": 0,
                    "last_run_at": generated_at,
                    "summary": "paused via PAUSE file",
                    "error": None,
                    "action_needed_count": 0,
                },
            )
        else:
            pass
        return summary
    else:
        pass

    # Optional Stage-0 vectorized grid / orthogonal sweep (`--grid-spec`).
    grid_result: dict[str, Any] | None = None
    grid_spec_arg: Path | None = getattr(args, "grid_spec", None)
    if grid_spec_arg is not None:
        grid_result = _run_stage0_grid_sweep(
            grid_spec_arg,
            queue_dir=queue_dir,
            db_path=args.db,
            args=args,
        )
    else:
        pass

    # Optional Stage-0 RD-Agent factor screening & CTA compiler (`--factor-mining`).
    factor_mining_result: dict[str, Any] | None = None
    if getattr(args, "factor_mining", False):
        propose_cmd = (
            getattr(args, "factor_propose_cmd", None)
            or os.environ.get("TB_RESEARCH_FACTOR_PROPOSE_CMD", "").strip()
        )
        factor_mining_result = _run_factor_mining_stage(
            queue_dir=queue_dir,
            state_dir=state_dir,
            utc_date=utc_date,
            api_url=args.api,
            propose_cmd=propose_cmd,
            candidates_file=getattr(args, "factor_candidates_file", None),
            timeout=int(args.timeout),
            dry_run=bool(args.dry_run),
        )
    else:
        pass

    # Optional pluggable generator hook.
    generator_cmd = (
        args.generator_cmd or os.environ.get("TB_RESEARCH_GENERATOR_CMD", "").strip()
    )
    generator_result: dict[str, Any] | None = None
    if generator_cmd:
        generator_result = _run_generator_hook(
            generator_cmd,
            queue_dir=queue_dir,
            state_dir=state_dir,
            utc_date=utc_date,
            timeout=int(args.timeout),
        )
    else:
        pass

    critic_cmd = args.critic_cmd or os.environ.get("TB_RESEARCH_CRITIC_CMD", "").strip()
    tb_prefix = shlex.split(args.tb_cmd)
    queue_files, discover_errors = _discover_queue_files(queue_dir)

    skipped_seen = 0
    invalid_count = 0
    stage1_screened = 0
    stage1_passed_items: list[dict[str, Any]] = []
    stage1_rejected_items: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = list(discover_errors)

    seen_specs: dict[str, Any] = state["seen_specs"]
    batch_seen_hashes: set[str] = set()
    batch_seen_tb_hashes: set[str] = set()
    budget_used_disk = _read_budget_used(budget_file, utc_date)
    used_before = max(int(state["daily_trials_used"]), budget_used_disk)
    used_now = used_before
    archive_enabled = bool(getattr(args, "archive_processed", True))
    to_archive: list[Path] = []

    # Stage 1: Zero-ledger pre-filter across all unseen queued candidates (with in-cycle dedup!).
    for path in queue_files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            invalid_count += 1
            errors.append({"file": path.name, "stage": "parse", "error": str(exc)})
            to_archive.append(path)
            continue

        if not isinstance(payload, dict):
            invalid_count += 1
            errors.append(
                {
                    "file": path.name,
                    "stage": "parse",
                    "error": "top-level JSON must be object",
                }
            )
            to_archive.append(path)
            continue
        else:
            pass

        kind = detect_candidate_kind(payload, path)
        if kind is None:
            invalid_count += 1
            errors.append(
                {
                    "file": path.name,
                    "stage": "classify",
                    "error": "unrecognized spec kind",
                }
            )
            to_archive.append(path)
            continue
        else:
            pass

        c_hash = canonical_spec_hash(payload)
        if c_hash in batch_seen_hashes:
            skipped_seen += 1
            to_archive.append(path)
            continue
        else:
            batch_seen_hashes.add(c_hash)

        if not args.reprocess and c_hash in seen_specs:
            seen_entry = seen_specs[c_hash]
            prev_status = (
                seen_entry.get("status") if isinstance(seen_entry, dict) else None
            )
            if prev_status not in {"deferred_budget", "deferred_diversity"}:
                skipped_seen += 1
                to_archive.append(path)
                continue
            else:
                pass
        else:
            pass

        rc, env_obj, stderr_txt = _invoke_tb_qualify(
            tb_prefix,
            kind=kind,
            spec_path=path,
            api_url=args.api,
            db_path=args.db,
            commit=False,
            max_daily_trials=max_daily,
            budget_file=budget_file,
            args=args,
        )
        if (
            rc != 0
            or not isinstance(env_obj, dict)
            or not isinstance(env_obj.get("data"), dict)
        ):
            err_msg = stderr_txt or "invalid JSON envelope from tb qualify"
            errors.append(
                {
                    "file": path.name,
                    "kind": kind,
                    "spec_hash": c_hash,
                    "stage": "stage1",
                    "returncode": rc,
                    "error": err_msg,
                }
            )
            if rc == 10:
                seen_specs[c_hash] = {
                    "status": "validation_error",
                    "kind": kind,
                    "file": path.name,
                    "utc_date": utc_date,
                    "returncode": rc,
                    "error": err_msg[:300],
                    "ledger_touched": False,
                }
                to_archive.append(path)
            else:
                pass
            continue
        else:
            pass

        qdata = dict(env_obj["data"])
        tb_spec_hash = str(qdata.get("spec_hash") or c_hash).lower()
        if tb_spec_hash in batch_seen_tb_hashes:
            skipped_seen += 1
            continue
        else:
            batch_seen_tb_hashes.add(tb_spec_hash)

        stage1_screened += 1
        record = {
            "file": path.name,
            "path": path,
            "kind": kind,
            "name": str(payload.get("name") or payload.get("key") or path.stem),
            "spec_hash": c_hash,
            "tb_spec_hash": tb_spec_hash,
            "spec_payload": payload,
            "qualify_data": qdata,
            "transport_suffix": transport_suffix,
        }
        if (qdata.get("prefilter") or {}).get("passed") is True:
            stage1_passed_items.append(record)
        else:
            stage1_rejected_items.append(record)
            seen_specs[c_hash] = {
                "status": "prefilter_rejected",
                "kind": kind,
                "file": path.name,
                "utc_date": utc_date,
                "ledger_touched": False,
            }
            to_archive.append(path)

    # Rank Stage-1 survivors best-first before allocating scarce UTC daily Stage-2 trial budget.
    stage1_passed_items.sort(
        key=lambda rec: _stage1_rank_key(rec["kind"], rec["qualify_data"]),
        reverse=True,
    )

    survivors: list[dict[str, Any]] = []
    stage2_failed: list[dict[str, Any]] = []
    deferred_budget: list[dict[str, Any]] = []
    deferred_diversity: list[dict[str, Any]] = []
    family_committed_counts: dict[str, int] = {}
    max_per_family = int(getattr(args, "max_per_family", DEFAULT_MAX_PER_FAMILY))
    stage2_committed = 0
    budget_reached = used_now >= max_daily

    # Stage 2: Budget-capped D2 qualification (`--commit`) with family diversity cap.
    for rec in stage1_passed_items:
        fam_bucket = _candidate_family_bucket(rec)
        if (
            max_per_family > 0
            and family_committed_counts.get(fam_bucket, 0) >= max_per_family
        ):
            deferred_diversity.append(rec)
            seen_specs[rec["spec_hash"]] = {
                "status": "deferred_diversity",
                "kind": rec["kind"],
                "file": rec["file"],
                "family_bucket": fam_bucket,
                "utc_date": utc_date,
                "ledger_touched": False,
            }
            continue
        else:
            pass
        if used_now >= max_daily:
            budget_reached = True
            deferred_budget.append(rec)
            seen_specs[rec["spec_hash"]] = {
                "status": "deferred_budget",
                "kind": rec["kind"],
                "file": rec["file"],
                "utc_date": utc_date,
                "ledger_touched": False,
            }
            continue
        else:
            pass

        rc2, env2, err2 = _invoke_tb_qualify(
            tb_prefix,
            kind=rec["kind"],
            spec_path=rec["path"],
            api_url=args.api,
            db_path=args.db,
            commit=True,
            max_daily_trials=max_daily,
            budget_file=budget_file,
            args=args,
        )
        if (
            rc2 != 0
            or not isinstance(env2, dict)
            or not isinstance(env2.get("data"), dict)
        ):
            err_msg2 = err2 or "invalid JSON envelope from tb qualify --commit"
            errors.append(
                {
                    "file": rec["file"],
                    "kind": rec["kind"],
                    "spec_hash": rec["spec_hash"],
                    "stage": "stage2",
                    "returncode": rc2,
                    "error": err_msg2,
                }
            )
            if rc2 == 10:
                seen_specs[rec["spec_hash"]] = {
                    "status": "validation_error",
                    "kind": rec["kind"],
                    "file": rec["file"],
                    "utc_date": utc_date,
                    "returncode": rc2,
                    "error": err_msg2[:300],
                    "ledger_touched": False,
                }
                to_archive.append(rec["path"])
            else:
                pass
            continue
        else:
            pass

        qdata2 = dict(env2["data"])
        rec["qualify_data"] = qdata2

        if qdata2.get("stage") == "budget_exhausted" or (
            qdata2.get("budget") or {}
        ).get("blocked"):
            budget_reached = True
            used_now = max(used_now, max_daily)
            deferred_budget.append(rec)
            seen_specs[rec["spec_hash"]] = {
                "status": "deferred_budget",
                "kind": rec["kind"],
                "file": rec["file"],
                "utc_date": utc_date,
                "ledger_touched": False,
            }
            continue
        else:
            pass

        if qdata2.get("ledger_touched"):
            used_now += 1
        else:
            pass
        if not args.dry_run:
            stage2_committed += 1
        else:
            pass
        family_committed_counts[fam_bucket] = (
            family_committed_counts.get(fam_bucket, 0) + 1
        )

        if qdata2.get("promote_ready") is True:
            critic_res: dict[str, Any] | None = None
            if critic_cmd:
                critic_res = _run_role3_critic(
                    critic_cmd,
                    kind=rec["kind"],
                    spec_path=rec["path"],
                    spec_payload=rec["spec_payload"],
                    qualify_data=qdata2,
                    state_dir=state_dir,
                    timeout=int(args.timeout),
                )
            else:
                pass
            rec["critic"] = critic_res
            survivors.append(rec)
            seen_specs[rec["spec_hash"]] = {
                "status": "promote_ready",
                "kind": rec["kind"],
                "file": rec["file"],
                "utc_date": utc_date,
                "ledger_touched": bool(qdata2.get("ledger_touched")),
                "strategy_id": qdata2.get("strategy_id"),
                "event_id": qdata2.get("event_id"),
            }
            to_archive.append(rec["path"])
        else:
            stage2_failed.append(rec)
            seen_specs[rec["spec_hash"]] = {
                "status": str(qdata2.get("stage") or "qualification_failed"),
                "kind": rec["kind"],
                "file": rec["file"],
                "utc_date": utc_date,
                "ledger_touched": bool(qdata2.get("ledger_touched")),
            }
            to_archive.append(rec["path"])

    if used_now >= max_daily:
        budget_reached = True
    else:
        pass

    op_errors = [
        err
        for err in errors
        if err.get("stage") in {"stage1", "stage2"} and err.get("returncode") != 10
    ]
    rc10_errors = [err for err in errors if err.get("returncode") == 10]
    fm_errors = (factor_mining_result or {}).get("errors") or []
    fm_propose = (factor_mining_result or {}).get("propose")
    propose_failed = isinstance(fm_propose, dict) and fm_propose.get(
        "returncode"
    ) not in (None, 0)
    gen_failed = isinstance(generator_result, dict) and generator_result.get(
        "returncode"
    ) not in (
        None,
        0,
    )
    if op_errors and stage1_screened == 0 and stage2_committed == 0:
        status = "error"
    elif budget_reached and deferred_budget:
        status = "DAILY_TRIAL_BUDGET_REACHED"
    elif op_errors or rc10_errors or fm_errors or propose_failed or gen_failed:
        status = "degraded"
    else:
        status = "ok"
    state["daily_trials_used"] = used_now
    state["last_run_at"] = generated_at
    state["last_status"] = status
    archived_count = 0
    if not args.dry_run:
        _atomic_write_json(state_path, state)
        _sync_budget_file(budget_file, utc_date=utc_date, trials_used=used_now)
        if archive_enabled:
            for arc_path in to_archive:
                if _archive_strategy_file(
                    arc_path,
                    queue_dir=queue_dir,
                    state_dir=state_dir,
                    utc_date=utc_date,
                ):
                    archived_count += 1
                else:
                    pass
        else:
            pass
    else:
        pass

    def _public_rec(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "file": r["file"],
            "kind": r["kind"],
            "name": r["name"],
            "spec_hash": r["spec_hash"],
            "tb_spec_hash": r["tb_spec_hash"],
            "transport_suffix": r["transport_suffix"],
            "qualify_data": r["qualify_data"],
            "critic": r.get("critic"),
        }

    stage0_audit_logged = int((grid_result or {}).get("stage0_audit_logged") or 0)
    summary = {
        "schema_version": "tb.loop_b.run/1",
        "status": status,
        "utc_date": utc_date,
        "generated_at": generated_at,
        "transport": transport_label,
        "ui_base_url": ui_base_url,
        "protocol_version": str(
            getattr(args, "protocol_version", DEFAULT_PROTOCOL_VERSION)
        ),
        "oos_accessed": False,
        "inbox_path": str(inbox_path),
        "stage0_audit_logged": stage0_audit_logged,
        "grid_sweep": grid_result,
        "factor_mining": factor_mining_result,
        "generator": generator_result,
        "budget": {
            "max_daily_trials": max_daily,
            "used_before": used_before,
            "used_after": used_now,
            "reached": budget_reached,
        },
        "counts": {
            "queued": len(queue_files),
            "skipped_seen": skipped_seen,
            "invalid": invalid_count,
            "stage0_audit_logged": stage0_audit_logged,
            "stage1_screened": stage1_screened,
            "stage1_rejected": len(stage1_rejected_items),
            "stage1_passed": len(stage1_passed_items),
            "stage2_committed": stage2_committed,
            "deferred_budget": len(deferred_budget),
            "deferred_diversity": len(deferred_diversity),
            "promote_ready": len(survivors),
            "errors": len(errors),
            "archived": archived_count,
        },
        "survivors": [_public_rec(r) for r in survivors],
        "stage2_failed": [_public_rec(r) for r in stage2_failed],
        "stage1_rejected": [_public_rec(r) for r in stage1_rejected_items],
        "deferred_budget": [_public_rec(r) for r in deferred_budget],
        "deferred_diversity": [_public_rec(r) for r in deferred_diversity],
        "errors": errors,
    }

    if not args.dry_run:
        merged_inbox = merge_daily_inbox_summary(inbox_json_path, summary)
        inbox_md = render_daily_inbox(merged_inbox)
        _atomic_write_json(inbox_json_path, merged_inbox)
        _atomic_write_text(inbox_path, inbox_md)
        health_status = (
            "failed"
            if status == "error"
            else ("degraded" if status == "degraded" else "ok")
        )
        health_err: str | None = None
        if health_status in {"failed", "degraded"}:
            err_parts: list[str] = []
            if rc10_errors:
                err_parts.append(f"rc10={len(rc10_errors)}")
            else:
                pass
            if fm_errors:
                err_parts.append(f"fm_errors={len(fm_errors)}")
            else:
                pass
            if op_errors:
                err_parts.append(f"op_errors={len(op_errors)}")
            else:
                pass
            if propose_failed:
                err_parts.append("propose_failed")
            else:
                pass
            if gen_failed:
                err_parts.append("generator_failed")
            else:
                pass
            health_err = ", ".join(err_parts) if err_parts else status
        else:
            pass
        _write_unit_health(
            health_file,
            {
                "unit": "tb-research-loop",
                "status": health_status,
                "exit_code": 1 if health_status == "failed" else 0,
                "last_run_at": generated_at,
                "summary": (
                    f"status={status} s1={stage1_screened} s2={stage2_committed} "
                    f"survivors={len(survivors)} errors={len(errors)}"
                ),
                "error": health_err,
                "action_needed_count": len(survivors)
                + (1 if health_status in {"failed", "degraded"} else 0),
            },
        )
    else:
        pass
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="loop_b_runner",
        description=(
            "TradingBoard External 7x24 Loop (b) Research Orchestrator "
            "(strictly TB_AGENT_TOKEN / Dev-only, zero OOS access)."
        ),
    )
    parser.add_argument(
        "--queue-dir",
        type=Path,
        required=True,
        help="Directory holding candidate strategy/event JSON specifications",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        required=True,
        help=(
            "State directory storing PAUSE, state.json, budget.json, and inbox/YYYY-MM-DD.{json,md}"
        ),
    )
    parser.add_argument(
        "--api",
        default=None,
        help="TradingBoard HTTP API base URL (mutually exclusive with --db)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Direct SQLite DB path for offline/isolated tests (mutually exclusive with --api)",
    )
    parser.add_argument(
        "--ui-url",
        default=None,
        help="Optional TradingBoard Web UI base URL for clickable Tearsheet links in inbox",
    )
    parser.add_argument(
        "--tb-cmd",
        default="tb",
        help="Command prefix to execute TradingBoard CLI (default: 'tb')",
    )
    parser.add_argument(
        "--grid-spec",
        type=Path,
        default=None,
        help="Optional Stage-0 parameter-grid / orthogonal sweep JSON specification",
    )
    parser.add_argument(
        "--factor-mining",
        action="store_true",
        help=(
            "Run optional Stage-0 factor screening (/api/math/factor-screen) "
            "& CTA compiler before Stage 1"
        ),
    )
    parser.add_argument(
        "--factor-propose-cmd",
        default=None,
        help="Optional Stage-0 factor proposer command (overrides TB_RESEARCH_FACTOR_PROPOSE_CMD)",
    )
    parser.add_argument(
        "--factor-candidates-file",
        type=Path,
        default=None,
        help="Optional JSON file of factor proposals for offline/replay Stage-0 screening",
    )
    parser.add_argument(
        "--max-daily-trials",
        type=int,
        default=DEFAULT_MAX_DAILY_TRIALS,
        help=f"UTC daily Stage-2 ledger trial cap (default: {DEFAULT_MAX_DAILY_TRIALS})",
    )
    parser.add_argument(
        "--max-per-family",
        type=int,
        default=DEFAULT_MAX_PER_FAMILY,
        help=(
            f"Max Stage-2 commits per objective/family bucket per cycle "
            f"(default: {DEFAULT_MAX_PER_FAMILY}; 0 disables)"
        ),
    )
    parser.add_argument(
        "--protocol-version",
        default=DEFAULT_PROTOCOL_VERSION,
        help=(
            f"Target Stage-2 qualify protocol version when supported by tb CLI "
            f"(default: {DEFAULT_PROTOCOL_VERSION})"
        ),
    )
    parser.add_argument("--min-sharpe", type=float, default=DEFAULT_MIN_SHARPE)
    parser.add_argument("--max-dd-pct", type=float, default=DEFAULT_MAX_DD_PCT)
    parser.add_argument(
        "--min-active-ratio", type=float, default=DEFAULT_MIN_ACTIVE_RATIO
    )
    parser.add_argument("--min-episodes", type=int, default=DEFAULT_MIN_EPISODES)
    parser.add_argument("--min-excess-pp", type=float, default=DEFAULT_MIN_EXCESS_PP)
    parser.add_argument(
        "--min-same-sign-pct", type=float, default=DEFAULT_MIN_SAME_SIGN_PCT
    )
    parser.add_argument(
        "--min-median-excess-pp", type=float, default=DEFAULT_MIN_MEDIAN_EXCESS_PP
    )
    parser.add_argument("--mc-paths", type=int, default=DEFAULT_MC_PATHS)
    parser.add_argument("--mc-horizon", type=int, default=DEFAULT_MC_HORIZON)
    parser.add_argument(
        "--audit-screening",
        action="store_true",
        help="Forward --audit-screening to Stage-1 tb qualify to log censored p=1.0 rejections",
    )
    parser.add_argument(
        "--generator-cmd",
        default=None,
        help="Optional pluggable candidate generator command (overrides TB_RESEARCH_GENERATOR_CMD)",
    )
    parser.add_argument(
        "--critic-cmd",
        default=None,
        help="Optional zero-context Role-3 critic command (overrides TB_RESEARCH_CRITIC_CMD)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_SUBPROCESS_TIMEOUT,
        help=f"Subprocess timeout seconds (default: {DEFAULT_SUBPROCESS_TIMEOUT})",
    )
    parser.add_argument(
        "--utc-date",
        default=None,
        help="Optional deterministic UTC date YYYY-MM-DD override (for tests/replays)",
    )
    parser.add_argument(
        "--reprocess",
        action="store_true",
        help="Re-screen specs already recorded in state.json",
    )
    parser.add_argument(
        "--archive-processed",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Archive processed queue/strategies/*.json into state_dir/archive/<date>/",
    )
    parser.add_argument(
        "--health-file",
        type=Path,
        default=None,
        help="Optional atomic 0644 tb.unit_health/1 output path (env TB_RESEARCH_HEALTH_FILE)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Execute a single research cycle and exit (for systemd oneshot/timer)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview Stage-1/Stage-2 execution without mutating state.json, inbox, or DB",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit structured run summary JSON to stdout",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.max_daily_trials < 1:
        parser.error("--max-daily-trials must be >= 1")
    else:
        pass
    try:
        summary = run_cycle(args)
    except ValueError as exc:
        sys.stderr.write(f"loop_b_runner error: {exc}\n")
        return 2

    if args.json_output:
        sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    else:
        c = summary["counts"]
        b = summary["budget"]
        sys.stdout.write(
            f"[loop_b] status={summary['status']} utc={summary['utc_date']} "
            f"queued={c['queued']} s1_pass={c['stage1_passed']} s1_rej={c['stage1_rejected']} "
            f"s2_commit={c['stage2_committed']} promote_ready={c['promote_ready']} "
            f"errors={c['errors']} "
            f"budget={b['used_after']}/{b['max_daily_trials']} inbox={summary['inbox_path']}\n"
        )
    return 1 if summary["status"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
else:
    pass
