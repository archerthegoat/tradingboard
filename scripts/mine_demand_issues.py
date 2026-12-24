#!/usr/bin/env python3
"""Read-only Mode B Demand Miner (`scripts/mine_demand_issues.py`).

Combines sanitized telemetry (`tb.telemetry.signals/1`) with static frontend UX/a11y/Vitest
coverage and safe Quant screen scans, invokes a secret-stripped read-only CLI (`agy` via
`TB_DEMAND_MINER_CLI_CMD` or `--candidates-file` offline), enforces mechanical fail-closed
safety bounds, deduplicates against ALL open+closed GitHub issues, and opens at most
1 proposal issue/day labeled ONLY `agent-demand-proposal` + `lane:demand` (NEVER `agent-ok`).
Pure Python 3.12 stdlib.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

PROPOSAL_SCHEMA_VERSION = "tb.demand_proposal/1"
TELEMETRY_SCHEMA_VERSION = "tb.telemetry.signals/1"
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
DEFAULT_MAX_TELEMETRY_AGE_HOURS = 84.0
DEFAULT_PROPOSAL_TTL_DAYS = 7
STALE_SUPERSEDED_LABEL = "stale-superseded"
MAX_PROPOSALS = 3
MAX_TARGET_FILES = 8
MAX_PROD_LOC = 200
MAX_TEST_LOC = 400
MAX_OPENED_PER_DAY = 1
DEFAULT_API_BASE = "https://api.github.com"
DEFAULT_MAX_PAGES = 20

PROPOSAL_LABELS: tuple[str, ...] = ("agent-demand-proposal", "lane:demand")
FORBIDDEN_LABELS: frozenset[str] = frozenset({"agent-ok"})
REQUIRED_PROPOSAL_FIELDS: tuple[str, ...] = (
    "demand_id",
    "signal_source",
    "title",
    "problem_evidence",
    "target_files",
    "acceptance_criteria",
    "estimated_prod_loc",
    "estimated_test_loc",
)

EXTRA_BLOCKED_PREFIXES: tuple[str, ...] = (
    "domain/",
    "data/",
    "sidecar/",
    "ops/",
    "backend/app/domain/",
    "backend/app/data/",
)
EXTRA_BLOCKED_EXACT: frozenset[str] = frozenset({"AGENTS.md", "docs/PRD.md", "tier-map.yaml"})
HARD_FORBIDDEN_ENV_KEYS: frozenset[str] = frozenset(
    {
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "GH_ENTERPRISE_TOKEN",
        "GITHUB_APP_PRIVATE_KEY",
        "TB_HUMAN_TOKEN",
        "TB_WRITE_TOKEN",
        "TB_AGENT_TOKEN",
        "TB_GIT_ASKPASS_TOKEN",
        "GIT_ASKPASS",
        "SSH_ASKPASS",
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_COUNT",
    }
)
STRIPPED_ENV_PREFIXES: tuple[str, ...] = (
    "TB_GITHUB_APP_",
    "GIT_CONFIG_KEY_",
    "GIT_CONFIG_VALUE_",
)
STRIPPED_ENV_SUFFIXES: tuple[str, ...] = (
    "_API_KEY",
    "_TOKEN",
    "_SECRET",
    "_SECRET_KEY",
    "_PRIVATE_KEY",
)

REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
DEMAND_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
MARKER_ID_RE = re.compile(r"mode-b-demand-id:\s*([A-Za-z0-9._-]+)")
MARKER_FP_RE = re.compile(r"mode-b-demand-fingerprint:\s*([^\s>]+)")
PROPOSAL_META_RE = re.compile(r"<!--\s*tb-proposal-meta:\s*(\{.*?\})\s*-->")
NEXT_LINK_RE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')
HOME_LEAK_RE = re.compile(r"(?:/Users/|/home/)[A-Za-z0-9._-]+/")
SECRET_LEAK_RE = re.compile(
    r"BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|\bsk-[A-Za-z0-9]{20,}|\bgh[pousr]_[A-Za-z0-9]{20,}"
)
FENCED_JSON_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
IMG_NO_ALT_RE = re.compile(r"<img\b(?![^>]*\balt=)[^>]*>", re.IGNORECASE)
DIV_ONCLICK_RE = re.compile(r"<(?:div|span)\b(?=[^>]*\bonClick=)(?![^>]*\brole=)[^>]*>")
BUTTON_NO_TYPE_RE = re.compile(r"<button\b(?![^>]*\btype=)[^>]*>")
SIGNAL_SOURCE_LINE_RE = re.compile(r"Signal source:\s*`?([a-z0-9_.:-]+)`?", re.IGNORECASE)
TARGET_FILE_LINE_RE = re.compile(r"^\s*-\s*`?([A-Za-z0-9_./-]+)`?\s*$")


class DemandMinerError(RuntimeError):
    """Raised when demand mining encounters an invalid or unsafe condition."""


def _load_sibling_module(mod_name: str, filename: str) -> Any:
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    else:
        pass
    target = Path(__file__).resolve().parent / filename
    spec = importlib.util.spec_from_file_location(mod_name, target)
    if spec is None or spec.loader is None:
        raise DemandMinerError(f"unable to load sibling module {target}")
    else:
        pass
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_guard_deps() -> tuple[Any, Any, Any]:
    land = _load_sibling_module("_tb_land_shared", "land.py")
    guard = _load_sibling_module("_tb_bot_pr_guard_shared", "check_bot_pr_guard.py")
    scanner = _load_sibling_module("_tb_scan_agent_issues_shared", "scan_agent_issues.py")
    return land, guard, scanner


def normalize_signal_source(raw: str) -> str:
    return re.sub(r"[^a-z0-9_.:-]+", "_", str(raw or "").strip().lower()).strip("_")


def normalize_target_path(raw: str) -> str:
    cleaned = str(raw or "").strip().replace("\\", "/")
    cleaned = cleaned.removeprefix("./")
    return posixpath.normpath(cleaned) if cleaned else ""


def parse_exclude_prefixes(
    raw_values: Sequence[str] | None = None,
    *,
    env_raw: str = "",
) -> tuple[str, ...]:
    """Validate and normalize repo-relative active-dev exclusion prefixes (fail-closed)."""
    tokens: list[str] = []
    if env_raw:
        tokens.extend(re.split(r"[,\n]", env_raw))
    else:
        pass
    if raw_values is None:
        pass
    elif isinstance(raw_values, bytes):
        raise DemandMinerError(f"invalid exclude prefix: {raw_values!r}")
    elif isinstance(raw_values, str):
        tokens.extend(raw_values.split(","))
    else:
        for item in raw_values:
            if isinstance(item, bytes):
                raise DemandMinerError(f"invalid exclude prefix: {item!r}")
            else:
                tokens.extend(str(item).split(","))
    normalized: set[str] = set()
    for raw_tok in tokens:
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_tok):
            raise DemandMinerError(f"invalid exclude prefix: {raw_tok!r}")
        else:
            pass
        tok = raw_tok.strip()
        if not tok:
            continue
        else:
            pass
        if (
            "\\" in tok
            or tok.startswith("/")
            or re.match(r"^[A-Za-z]:", tok)
            or any(ch in tok for ch in ("*", "?", "["))
            or ".." in tok.split("/")
        ):
            raise DemandMinerError(f"invalid exclude prefix: {tok!r}")
        else:
            pass
        norm = normalize_target_path(tok).rstrip("/")
        if not norm or norm.startswith(("/", "../")) or norm == "." or norm == "..":
            raise DemandMinerError(f"invalid exclude prefix: {tok!r}")
        else:
            normalized.add(norm)
    return tuple(sorted(normalized))


def _matches_excluded_prefix(norm_path: str, exclude_prefixes: Sequence[str]) -> str | None:
    """Match an exact file or directory prefix (avoid partial basename collisions)."""
    for excl in exclude_prefixes:
        if norm_path == excl or norm_path.startswith(f"{excl}/"):
            return excl
        else:
            pass
    return None


def compute_demand_hash(signal_source: str, target_files: list[str]) -> str:
    norm_src = normalize_signal_source(signal_source)
    norm_files = sorted(normalize_target_path(p) for p in target_files)
    digest = hashlib.sha256(f"{norm_src}|{','.join(norm_files)}".encode()).hexdigest()
    return digest[:16]


def compute_fingerprint(signal_source: str, target_files: list[str]) -> str:
    norm_src = normalize_signal_source(signal_source)
    norm_files = sorted(normalize_target_path(p) for p in target_files)
    return f"{norm_src}|{','.join(norm_files)}"


def load_telemetry(path: Path | None) -> dict[str, Any]:
    """Load sanitized `tb.telemetry.signals/1` JSON; missing optional file yields empty signals."""
    empty: dict[str, Any] = {
        "schema_version": TELEMETRY_SCHEMA_VERSION,
        "slow_endpoints": [],
        "coverage_gaps": {},
    }
    if path is None:
        return empty
    elif not path.is_file():
        print(
            f"mine-demand-issues: WARN: telemetry file not found: {path}",
            file=sys.stderr,
        )
        return empty
    else:
        pass
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DemandMinerError(f"invalid telemetry JSON ({path}): {exc}") from exc
    if not isinstance(parsed, dict) or parsed.get("schema_version") != TELEMETRY_SCHEMA_VERSION:
        raise DemandMinerError(
            f"telemetry file {path} must have schema_version {TELEMETRY_SCHEMA_VERSION!r}"
        )
    else:
        return parsed


def collect_static_signals(
    repo: Path,
    tmap: Any,
    land: Any,
    guard: Any,
    scanner: Any,
    *,
    exclude_prefixes: Sequence[str] = (),
) -> dict[str, Any]:
    """Scan bot-safe frontend UX/a11y/Vitest gaps and Quant screen test/TODO gaps."""
    excl = parse_exclude_prefixes(exclude_prefixes)
    tracked = scanner._git_ls_files(repo)
    safe_files = sorted(
        rel
        for rel in tracked
        if scanner._is_source_code_path(rel)
        and scanner.is_bot_safe_path(rel, tmap, land, guard)
        and rel not in scanner.HOT_FILE_LOCK_PATHS
        and _matches_excluded_prefix(normalize_target_path(rel), excl) is None
    )
    a11y_gaps: list[dict[str, Any]] = []
    fe_vitest_gaps: list[str] = []
    quant_screen_gaps: list[str] = []

    missing_tests = scanner._scan_missing_tests(repo, safe_files, tracked, tmap, land)
    for cand in missing_tests:
        if cand.path.startswith("frontend/src/"):
            fe_vitest_gaps.append(cand.path)
        elif cand.path.startswith("backend/app/screens/"):
            quant_screen_gaps.append(cand.path)
        else:
            pass

    for rel in safe_files:
        if not (rel.startswith("frontend/src/") and rel.endswith(".tsx")) or scanner._is_test_path(
            rel, land
        ):
            continue
        else:
            pass
        text = "\n".join(scanner._read_lines_safe(repo / rel))
        issues: list[str] = []
        if IMG_NO_ALT_RE.search(text):
            issues.append("img_missing_alt")
        else:
            pass
        if DIV_ONCLICK_RE.search(text):
            issues.append("clickable_div_missing_role")
        else:
            pass
        if BUTTON_NO_TYPE_RE.search(text):
            issues.append("button_missing_type")
        else:
            pass
        if issues:
            a11y_gaps.append({"path": rel, "signals": issues})
        else:
            pass

    return {
        "frontend_a11y_gaps": a11y_gaps[:20],
        "frontend_vitest_gaps": sorted(fe_vitest_gaps)[:20],
        "quant_screen_gaps": sorted(quant_screen_gaps)[:20],
    }


def _sanitized_cli_env(source_env: Mapping[str, str] | None = None) -> dict[str, str]:
    raw_env = source_env if source_env is not None else os.environ
    env: dict[str, str] = {}
    for key, val in raw_env.items():
        upper = key.upper()
        if (
            upper in HARD_FORBIDDEN_ENV_KEYS
            or any(upper.startswith(p) for p in STRIPPED_ENV_PREFIXES)
            or any(upper.endswith(s) for s in STRIPPED_ENV_SUFFIXES)
            or "PRIVATE_KEY" in upper
        ):
            continue
        else:
            env[key] = val
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["OMP_NUM_THREADS"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    return env


def _parse_proposals_json(raw_text: str) -> list[dict[str, Any]]:
    text = raw_text.strip()
    if not text:
        raise DemandMinerError("demand miner returned empty output")
    else:
        pass
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        fence = FENCED_JSON_RE.search(text)
        if fence is None:
            raise DemandMinerError("demand miner output is not valid JSON") from exc
        else:
            try:
                parsed = json.loads(fence.group(1))
            except json.JSONDecodeError as inner_exc:
                raise DemandMinerError(
                    f"invalid fenced JSON from demand miner: {inner_exc}"
                ) from inner_exc

    if isinstance(parsed, dict):
        sv = parsed.get("schema_version")
        if sv is not None and sv != PROPOSAL_SCHEMA_VERSION:
            raise DemandMinerError(
                f"unexpected proposal schema_version {sv!r} (expected {PROPOSAL_SCHEMA_VERSION!r})"
            )
        else:
            pass
        items = parsed.get("proposals")
        if not isinstance(items, list):
            raise DemandMinerError("proposal envelope JSON must contain a 'proposals' list")
        else:
            pass
    elif isinstance(parsed, list):
        items = parsed
    else:
        raise DemandMinerError("proposal JSON must be a list or envelope object")

    if len(items) > MAX_PROPOSALS:
        raise DemandMinerError(f"demand miner emitted {len(items)} proposals > cap {MAX_PROPOSALS}")
    else:
        return items


def inspect_telemetry_freshness(
    telemetry: dict[str, Any],
    *,
    now_utc: datetime | None = None,
    max_age_hours: float = DEFAULT_MAX_TELEMETRY_AGE_HOURS,
    file_requested: bool = False,
) -> dict[str, Any]:
    """Evaluate `generated_at` staleness without changing `load_telemetry`'s contract."""
    now = (now_utc if now_utc is not None else datetime.now(UTC)).astimezone(UTC)
    raw_ts = telemetry.get("generated_at")
    if not isinstance(raw_ts, str) or not raw_ts.strip():
        return {
            "generated_at": None,
            "age_hours": None,
            "max_age_hours": float(max_age_hours),
            "stale": bool(file_requested),
            "reason": "missing_generated_at" if file_requested else "not_requested",
        }
    else:
        pass
    try:
        parsed_ts = datetime.fromisoformat(raw_ts.strip())
        if parsed_ts.tzinfo is None:
            parsed_ts = parsed_ts.replace(tzinfo=UTC)
        else:
            parsed_ts = parsed_ts.astimezone(UTC)
    except ValueError:
        return {
            "generated_at": raw_ts,
            "age_hours": None,
            "max_age_hours": float(max_age_hours),
            "stale": bool(file_requested),
            "reason": "invalid_generated_at" if file_requested else "not_requested",
        }
    age_hours = round(max(0.0, (now - parsed_ts).total_seconds() / 3600.0), 2)
    is_stale = age_hours > float(max_age_hours)
    return {
        "generated_at": parsed_ts.isoformat(),
        "age_hours": age_hours,
        "max_age_hours": float(max_age_hours),
        "stale": is_stale,
        "reason": "stale" if is_stale else "fresh",
    }


def _git_status_snapshot(cwd: Path) -> str | None:
    if not (cwd / ".git").exists():
        return None
    else:
        pass
    res = subprocess.run(
        ["git", "-C", str(cwd), "status", "--porcelain"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res.returncode != 0:
        return None
    else:
        return res.stdout


def _resolve_head_sha(repo: Path) -> str:
    if not (repo / ".git").exists():
        return ""
    else:
        pass
    res = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    return res.stdout.strip() if res.returncode == 0 else ""


def _parse_iso_utc(raw_ts: Any) -> datetime | None:
    if not isinstance(raw_ts, str) or not raw_ts.strip():
        return None
    else:
        pass
    try:
        dt = datetime.fromisoformat(raw_ts.strip())
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    else:
        return dt.astimezone(UTC)


def invoke_demand_miner_cli(
    cli_cmd: str,
    prompt_payload: dict[str, Any],
    *,
    cwd: Path,
    timeout_sec: int = 180,
) -> list[dict[str, Any]]:
    """Invoke secret-stripped read-only CLI (`agy`) and parse `tb.demand_proposal/1` JSON."""
    clean_cmd = cli_cmd.strip()
    if not clean_cmd:
        raise DemandMinerError("TB_DEMAND_MINER_CLI_CMD (or --candidates-file) is required")
    else:
        pass
    excl_rule = ""
    if prompt_payload.get("excluded_active_dev_paths"):
        excl_rule = (
            "Never target any path listed under excluded_active_dev_paths "
            "(active in-flight development).\n"
        )
    else:
        pass
    prompt_text = (
        f"Synthesize at most {MAX_PROPOSALS} bounded Mode B proposals in JSON "
        f'envelope `{{"schema_version": "{PROPOSAL_SCHEMA_VERSION}", "proposals": [...]}}` '
        "with fields: demand_id, signal_source, title, problem_evidence, target_files, "
        "acceptance_criteria, estimated_prod_loc, estimated_test_loc.\n"
        f"HARD LIMITS: <= {MAX_TARGET_FILES} files, <= {MAX_PROD_LOC} prod LOC, "
        f"<= {MAX_TEST_LOC} test LOC. Never target T1, gate_infra, domain/, data/, sidecar/, "
        "ops/, AGENTS.md, or docs/PRD.md. "
        + excl_rule
        + "Return JSON only.\n\n"
        + json.dumps(prompt_payload, indent=2, ensure_ascii=False)
        + "\n"
    )
    status_before = _git_status_snapshot(cwd)
    try:
        res = subprocess.run(
            shlex.split(clean_cmd),
            input=prompt_text,
            cwd=str(cwd),
            env=_sanitized_cli_env(),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise DemandMinerError(f"demand miner CLI timed out after {timeout_sec}s") from exc
    except OSError as exc:
        raise DemandMinerError(f"demand miner CLI failed to launch: {exc}") from exc
    status_after = _git_status_snapshot(cwd)
    if status_before is not None and status_after is not None and status_after != status_before:
        raise DemandMinerError("demand miner CLI mutated repository working tree")
    else:
        pass
    if res.returncode != 0:
        detail = (res.stderr or res.stdout).strip()[:240]
        raise DemandMinerError(f"demand miner CLI exited {res.returncode}: {detail}")
    else:
        return _parse_proposals_json(res.stdout)


def _is_forbidden_target_path(
    raw_path: str,
    tmap: Any,
    land: Any,
    guard: Any,
    scanner: Any,
    *,
    exclude_prefixes: Sequence[str] = (),
) -> tuple[bool, str, str]:
    raw_str = str(raw_path or "")
    text = raw_str.strip()
    if not text or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_str) or "\\" in text:
        return True, "", f"invalid target path {raw_path!r}"
    elif text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        return True, "", f"absolute target path forbidden: {text}"
    elif any(ch in text for ch in ("*", "?", "[")):
        return True, "", f"glob target path forbidden: {text}"
    elif ".." in text.split("/"):
        return True, "", f"path traversal forbidden: {text}"
    else:
        pass
    norm = normalize_target_path(text)
    if not norm or norm.startswith(("/", "../")) or norm == "." or norm == "..":
        return True, norm, f"path traversal forbidden: {text}"
    else:
        pass
    excl = parse_exclude_prefixes(exclude_prefixes)
    matched_excl = _matches_excluded_prefix(norm, excl)
    if matched_excl is not None:
        return True, norm, f"excluded active-dev path ({matched_excl}): {norm}"
    elif norm in EXTRA_BLOCKED_EXACT or any(norm.startswith(p) for p in EXTRA_BLOCKED_PREFIXES):
        return True, norm, f"forbidden protected path: {norm}"
    elif norm in scanner.HOT_FILE_LOCK_PATHS:
        return True, norm, f"hot-file serial lock path: {norm}"
    elif guard.PRIVATE_TRACKED_PATH_RE.search(norm):
        return True, norm, f"private path forbidden: {norm}"
    elif not scanner.is_bot_safe_path(norm, tmap, land, guard):
        return True, norm, f"blocked by is_bot_safe_path: {norm}"
    else:
        return False, norm, ""


def _validate_single_proposal(
    raw: Any,
    tmap: Any,
    land: Any,
    guard: Any,
    scanner: Any,
    *,
    exclude_prefixes: Sequence[str] = (),
) -> tuple[dict[str, Any] | None, list[str]]:
    reasons: list[str] = []
    if not isinstance(raw, dict):
        return None, ["proposal must be a JSON object"]
    else:
        pass
    missing = [k for k in REQUIRED_PROPOSAL_FIELDS if k not in raw]
    if missing:
        return None, [f"missing required field(s): {missing}"]
    else:
        pass

    demand_id = str(raw.get("demand_id") or "").strip().lower()
    if not DEMAND_ID_RE.match(demand_id):
        reasons.append(f"invalid demand_id {raw.get('demand_id')!r}")
    else:
        pass
    signal_source = normalize_signal_source(str(raw.get("signal_source") or ""))
    if not signal_source:
        reasons.append("empty signal_source")
    else:
        pass
    title = str(raw.get("title") or "").strip()
    if not title or len(title) > 140:
        reasons.append("title must be 1..140 chars")
    else:
        pass

    raw_evidence = raw.get("problem_evidence")
    if isinstance(raw_evidence, str):
        evidence = [raw_evidence.strip()] if raw_evidence.strip() else []
    elif isinstance(raw_evidence, list):
        evidence = [str(item).strip() for item in raw_evidence if str(item).strip()]
    else:
        evidence = []
    if not evidence:
        reasons.append("empty problem_evidence")
    else:
        pass

    raw_criteria = raw.get("acceptance_criteria")
    if isinstance(raw_criteria, list):
        criteria = [str(item).strip() for item in raw_criteria if str(item).strip()]
    else:
        criteria = []
    if not criteria:
        reasons.append("empty acceptance_criteria")
    else:
        pass

    raw_targets = raw.get("target_files")
    norm_targets: list[str] = []
    if not isinstance(raw_targets, list) or not raw_targets:
        reasons.append("target_files must be a non-empty list")
    else:
        if len(raw_targets) > MAX_TARGET_FILES:
            reasons.append(f"too many target_files ({len(raw_targets)} > {MAX_TARGET_FILES})")
        else:
            pass
        for item in raw_targets:
            if not isinstance(item, str):
                reasons.append(f"non-string target file {item!r}")
                continue
            else:
                pass
            blocked, norm, msg = _is_forbidden_target_path(
                item, tmap, land, guard, scanner, exclude_prefixes=exclude_prefixes
            )
            if blocked:
                reasons.append(msg)
            elif norm not in norm_targets:
                norm_targets.append(norm)
            else:
                pass

    prod_loc = raw.get("estimated_prod_loc")
    test_loc = raw.get("estimated_test_loc")
    if isinstance(prod_loc, bool) or not isinstance(prod_loc, int) or prod_loc < 0:
        reasons.append(f"invalid estimated_prod_loc {prod_loc!r}")
    elif prod_loc > MAX_PROD_LOC:
        reasons.append(f"estimated_prod_loc {prod_loc} > {MAX_PROD_LOC}")
    else:
        pass
    if isinstance(test_loc, bool) or not isinstance(test_loc, int) or test_loc < 0:
        reasons.append(f"invalid estimated_test_loc {test_loc!r}")
    elif test_loc > MAX_TEST_LOC:
        reasons.append(f"estimated_test_loc {test_loc} > {MAX_TEST_LOC}")
    else:
        pass

    combined_text = "\n".join([title, *evidence, *criteria])
    if HOME_LEAK_RE.search(combined_text) or SECRET_LEAK_RE.search(combined_text):
        reasons.append("privacy/secret leak detected in proposal text")
    else:
        pass

    if reasons:
        return None, reasons
    else:
        demand_hash = compute_demand_hash(signal_source, norm_targets)
        fingerprint = compute_fingerprint(signal_source, norm_targets)
        return (
            {
                "demand_id": demand_id,
                "demand_hash": demand_hash,
                "fingerprint": fingerprint,
                "signal_source": signal_source,
                "title": title,
                "problem_evidence": evidence,
                "target_files": sorted(norm_targets),
                "acceptance_criteria": criteria,
                "estimated_prod_loc": prod_loc,
                "estimated_test_loc": test_loc,
            },
            [],
        )


def filter_proposals(
    raw_proposals: list[Any],
    tmap: Any,
    land: Any,
    guard: Any,
    scanner: Any,
    *,
    exclude_prefixes: Sequence[str] = (),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Apply mechanical fail-closed allowlist & budget gates to every proposal."""
    excl = parse_exclude_prefixes(exclude_prefixes)
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_fps: set[str] = set()
    for idx, raw in enumerate(raw_proposals):
        clean, reasons = _validate_single_proposal(
            raw, tmap, land, guard, scanner, exclude_prefixes=excl
        )
        if clean is None:
            rejected.append({"index": idx, "reasons": reasons})
        elif clean["fingerprint"] in seen_fps:
            rejected.append(
                {
                    "index": idx,
                    "demand_id": clean["demand_id"],
                    "reasons": [f"duplicate batch fingerprint {clean['fingerprint']}"],
                }
            )
        else:
            seen_fps.add(clean["fingerprint"])
            accepted.append(clean)
    return accepted, rejected


def _extract_issue_fingerprints(issue: dict[str, Any]) -> tuple[set[str], set[str]]:
    body = str(issue.get("body") or "")
    ids = set(MARKER_ID_RE.findall(body))
    fps = set(MARKER_FP_RE.findall(body))
    src_m = SIGNAL_SOURCE_LINE_RE.search(body)
    if src_m is not None:
        in_targets = False
        parsed_targets: list[str] = []
        for line in body.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("### target files"):
                in_targets = True
            elif in_targets and stripped.startswith("### "):
                break
            elif in_targets:
                tf_m = TARGET_FILE_LINE_RE.match(stripped)
                if tf_m is not None:
                    parsed_targets.append(normalize_target_path(tf_m.group(1)))
                else:
                    pass
            else:
                pass
        if parsed_targets:
            fps.add(compute_fingerprint(src_m.group(1), parsed_targets))
        else:
            pass
    else:
        pass
    return ids, fps


def _issue_label_names(issue: dict[str, Any]) -> set[str]:
    labels_raw = issue.get("labels")
    if not isinstance(labels_raw, list):
        return set()
    else:
        return {
            str(lbl["name"])
            for lbl in labels_raw
            if isinstance(lbl, dict) and isinstance(lbl.get("name"), str)
        }


def deduplicate_against_issues(
    accepted: list[dict[str, Any]],
    existing_issues: list[dict[str, Any]],
    *,
    today_utc: str,
    today_local: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """Dedup proposals against issues and count open proposals opened today."""
    known_ids: set[str] = set()
    known_fps: set[str] = set()
    opened_today = 0
    for issue in existing_issues:
        if not isinstance(issue, dict) or "pull_request" in issue:
            continue
        else:
            pass
        labels = _issue_label_names(issue)
        is_stale_closed = issue.get("state") == "closed" and STALE_SUPERSEDED_LABEL in labels
        ids, fps = _extract_issue_fingerprints(issue)
        if not is_stale_closed:
            known_ids.update(ids)
            known_fps.update(fps)
        else:
            pass
        created_raw = str(issue.get("created_at") or "")
        if (
            issue.get("state") == "open"
            and "agent-demand-proposal" in labels
            and STALE_SUPERSEDED_LABEL not in labels
        ):
            if today_local is not None:
                created_dt = _parse_iso_utc(created_raw)
                same_day = (
                    created_dt is not None
                    and created_dt.astimezone(SHANGHAI_TZ).strftime("%Y-%m-%d") == today_local
                )
            else:
                same_day = created_raw.startswith(today_utc)
            if same_day:
                opened_today += 1
            else:
                pass
        else:
            pass

    unique: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for prop in accepted:
        if prop["demand_hash"] in known_ids or prop["demand_id"] in known_ids:
            skipped.append({"demand_id": prop["demand_id"], "reason": "duplicate_demand_id"})
        elif prop["fingerprint"] in known_fps:
            skipped.append({"demand_id": prop["demand_id"], "reason": "duplicate_fingerprint"})
        else:
            unique.append(prop)
    return unique, skipped, opened_today


def render_proposal_body(
    proposal: dict[str, Any],
    *,
    base_sha: str = "",
    ttl_days: int = DEFAULT_PROPOSAL_TTL_DAYS,
) -> str:
    """Render structured GitHub issue body containing dedup/GC metadata and bounds."""
    clamped_ttl = max(1, min(30, int(ttl_days)))
    meta_json = json.dumps(
        {
            "base_sha": base_sha.strip(),
            "target_files": list(proposal["target_files"]),
            "ttl_days": clamped_ttl,
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    lines = [
        f"<!-- mode-b-demand-id: {proposal['demand_hash']} -->",
        f"<!-- mode-b-demand-fingerprint: {proposal['fingerprint']} -->",
        f"<!-- tb-proposal-meta: {meta_json} -->",
        f"Signal source: `{proposal['signal_source']}` | Demand ID: `{proposal['demand_id']}`",
        "",
        "### Problem Evidence",
    ]
    for item in proposal["problem_evidence"]:
        lines.append(f"- {item}")
    lines.extend(["", "### Target Files"])
    for rel in proposal["target_files"]:
        lines.append(f"- `{rel}`")
    lines.extend(["", "### Acceptance Criteria"])
    for item in proposal["acceptance_criteria"]:
        lines.append(f"- [ ] {item}")
    lines.extend(
        [
            "",
            "### Mode B Demand Proposal Bounds",
            f"- Estimated prod LOC: `{proposal['estimated_prod_loc']}` (<= {MAX_PROD_LOC})",
            f"- Estimated test LOC: `{proposal['estimated_test_loc']}` (<= {MAX_TEST_LOC})",
            f"- Files: `{len(proposal['target_files'])}` (<= {MAX_TARGET_FILES})",
            "- Authorization: **Owner review required** — manually apply `agent-ok` to dispatch.",
        ]
    )
    return "\n".join(lines) + "\n"


def _github_request_json(
    method: str,
    url: str,
    *,
    token: str,
    api_base: str,
    payload: dict[str, Any] | None = None,
    opener: Any = None,
) -> tuple[Any, dict[str, str]]:
    base = api_base.rstrip("/")
    if not url.startswith(f"{base}/"):
        raise DemandMinerError(f"refusing off-origin GitHub API URL: {url!r}")
    else:
        pass
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "tradingboard-demand-miner",
        "Authorization": f"Bearer {token.strip()}",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
        data = json.dumps(payload).encode("utf-8")
    else:
        pass
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    url_open = opener if opener is not None else urllib.request.urlopen
    try:
        with url_open(req, timeout=20.0) as resp:
            raw = resp.read().decode("utf-8")
            hdrs = (
                {str(k).lower(): str(v) for k, v in resp.headers.items()}
                if getattr(resp, "headers", None) is not None
                else {}
            )
    except (urllib.error.URLError, TimeoutError, OSError, UnicodeDecodeError) as exc:
        raise DemandMinerError(f"GitHub API {method} {url} failed: {exc}") from exc
    try:
        return json.loads(raw), hdrs
    except json.JSONDecodeError as exc:
        raise DemandMinerError(f"invalid JSON from GitHub API {method} {url}: {exc}") from exc


def list_all_github_issues(
    repo_slug: str,
    *,
    token: str,
    api_base: str = DEFAULT_API_BASE,
    opener: Any = None,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> list[dict[str, Any]]:
    """Fetch ALL open and closed GitHub issues via paginated REST API."""
    if not REPO_SLUG_RE.match(repo_slug.strip()):
        raise DemandMinerError(f"invalid repo slug: {repo_slug!r}")
    else:
        pass
    q = urllib.parse.urlencode({"state": "all", "per_page": 100})
    next_url: str | None = f"{api_base.rstrip('/')}/repos/{repo_slug}/issues?{q}"
    items: list[dict[str, Any]] = []
    pages = 0
    while next_url is not None and pages < max_pages:
        body, hdrs = _github_request_json(
            "GET", next_url, token=token, api_base=api_base, opener=opener
        )
        if not isinstance(body, list):
            raise DemandMinerError("unexpected non-list response from GitHub issues API")
        else:
            items.extend(x for x in body if isinstance(x, dict))
        m = NEXT_LINK_RE.search(hdrs.get("link", ""))
        next_url = m.group(1) if m is not None else None
        pages += 1
    if next_url is not None:
        raise DemandMinerError(f"GitHub issues pagination truncated at max_pages={max_pages}")
    else:
        return items


def _extract_proposal_meta(
    issue: dict[str, Any], default_ttl_days: int
) -> tuple[str, list[str], int]:
    body = str(issue.get("body") or "")
    base_sha = ""
    targets: list[str] = []
    ttl_days = max(1, min(30, int(default_ttl_days)))
    meta_m = PROPOSAL_META_RE.search(body)
    if meta_m is not None:
        try:
            meta = json.loads(meta_m.group(1))
        except json.JSONDecodeError:
            meta = {}
        if isinstance(meta, dict):
            raw_sha = meta.get("base_sha")
            if isinstance(raw_sha, str) and re.fullmatch(r"[0-9a-fA-F]{7,64}", raw_sha.strip()):
                base_sha = raw_sha.strip()
            else:
                pass
            raw_targets = meta.get("target_files")
            if isinstance(raw_targets, list):
                targets = [
                    normalize_target_path(str(x))
                    for x in raw_targets
                    if isinstance(x, str) and normalize_target_path(x)
                ]
            else:
                pass
            raw_ttl = meta.get("ttl_days")
            if isinstance(raw_ttl, int) and not isinstance(raw_ttl, bool):
                ttl_days = max(1, min(30, raw_ttl))
            else:
                pass
        else:
            pass
    else:
        pass
    if not targets:
        in_targets = False
        for line in body.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("### target files"):
                in_targets = True
            elif in_targets and stripped.startswith("### "):
                break
            elif in_targets:
                tf_m = TARGET_FILE_LINE_RE.match(stripped)
                if tf_m is not None:
                    norm = normalize_target_path(tf_m.group(1))
                    if norm:
                        targets.append(norm)
                    else:
                        pass
                else:
                    pass
            else:
                pass
    else:
        pass
    return base_sha, sorted(set(targets)), ttl_days


def _git_modified_targets(repo: Path, base_sha: str, target_files: list[str]) -> list[str]:
    if not base_sha or not target_files or not (repo / ".git").exists():
        return []
    else:
        pass
    cat = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", f"{base_sha}^{{commit}}"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if cat.returncode != 0:
        return []
    else:
        pass
    diff = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "diff",
            "--name-only",
            f"{base_sha}..HEAD",
            "--",
            *target_files,
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if diff.returncode != 0:
        return []
    else:
        return [ln.strip() for ln in diff.stdout.splitlines() if ln.strip()]


def gc_stale_proposals(
    repo: Path,
    existing_issues: list[dict[str, Any]],
    *,
    repo_slug: str,
    token: str,
    now_utc: datetime | None = None,
    dry_run: bool = False,
    default_ttl_days: int = DEFAULT_PROPOSAL_TTL_DAYS,
    api_base: str = DEFAULT_API_BASE,
    opener: Any = None,
) -> list[dict[str, Any]]:
    """Auto-close stale unapproved `agent-demand-proposal` issues (never touches `agent-ok`)."""
    now = (now_utc if now_utc is not None else datetime.now(UTC)).astimezone(UTC)
    closed: list[dict[str, Any]] = []
    for issue in existing_issues:
        if not isinstance(issue, dict) or "pull_request" in issue or issue.get("state") != "open":
            continue
        else:
            pass
        labels = _issue_label_names(issue)
        if "agent-demand-proposal" not in labels or "agent-ok" in labels:
            continue
        else:
            pass
        body = str(issue.get("body") or "")
        if PROPOSAL_META_RE.search(body) is None and MARKER_ID_RE.search(body) is None:
            continue
        else:
            pass
        num = issue.get("number")
        if isinstance(num, bool) or not isinstance(num, int) or num <= 0:
            continue
        else:
            pass
        base_sha, target_files, ttl_days = _extract_proposal_meta(issue, default_ttl_days)
        modified = _git_modified_targets(repo, base_sha, target_files)
        reason = ""
        if modified:
            reason = "target_files_modified_on_main"
        else:
            created_dt = _parse_iso_utc(issue.get("created_at"))
            if created_dt is not None and (now - created_dt) > timedelta(days=ttl_days):
                reason = "ttl_expired"
            else:
                pass
        if not reason:
            continue
        else:
            pass
        new_labels = sorted((labels | {STALE_SUPERSEDED_LABEL}) - FORBIDDEN_LABELS)
        record: dict[str, Any] = {
            "issue_number": num,
            "reason": reason,
            "modified_files": modified,
            "ttl_days": ttl_days,
            "dry_run": bool(dry_run),
        }
        if not dry_run:
            if not repo_slug.strip() or not token.strip():
                raise DemandMinerError("repo_slug and token are required to close stale proposals")
            else:
                pass
            if modified:
                files_md = ", ".join(f"`{p}`" for p in modified[:8])
                comment = (
                    f"Auto-closing stale unapproved demand proposal (`{reason}`): "
                    f"target file(s) modified on `main` since `{base_sha[:10]}` ({files_md}). "
                    f"Labeled `{STALE_SUPERSEDED_LABEL}`."
                )
            else:
                comment = (
                    f"Auto-closing stale unapproved demand proposal (`{reason}`): "
                    f"exceeded TTL of `{ttl_days}` day(s) without `agent-ok`. "
                    f"Labeled `{STALE_SUPERSEDED_LABEL}`."
                )
            base_url = f"{api_base.rstrip('/')}/repos/{repo_slug}/issues/{num}"
            _github_request_json(
                "POST",
                f"{base_url}/comments",
                token=token,
                api_base=api_base,
                payload={"body": comment},
                opener=opener,
            )
            _github_request_json(
                "PATCH",
                base_url,
                token=token,
                api_base=api_base,
                payload={"state": "closed", "labels": new_labels},
                opener=opener,
            )
            issue["state"] = "closed"
            issue["labels"] = [{"name": lbl} for lbl in new_labels]
        else:
            pass
        closed.append(record)
    return closed


def open_proposal_issue(
    proposal: dict[str, Any],
    *,
    repo_slug: str,
    token: str,
    labels: tuple[str, ...] = PROPOSAL_LABELS,
    base_sha: str = "",
    ttl_days: int = DEFAULT_PROPOSAL_TTL_DAYS,
    api_base: str = DEFAULT_API_BASE,
    opener: Any = None,
) -> dict[str, Any]:
    """Open one proposal issue labeled ONLY `agent-demand-proposal` + `lane:demand`."""
    forbidden = [lbl for lbl in labels if lbl.strip().lower() in FORBIDDEN_LABELS]
    if forbidden:
        raise DemandMinerError(f"refusing forbidden label(s): {forbidden}")
    else:
        pass
    url = f"{api_base.rstrip('/')}/repos/{repo_slug}/issues"
    res, _ = _github_request_json(
        "POST",
        url,
        token=token,
        api_base=api_base,
        payload={
            "title": f"[demand] {proposal['title']}",
            "body": render_proposal_body(proposal, base_sha=base_sha, ttl_days=ttl_days),
            "labels": list(labels),
        },
        opener=opener,
    )
    if not isinstance(res, dict):
        raise DemandMinerError("unexpected non-object response creating proposal issue")
    else:
        raw_labels = res.get("labels")
        if not isinstance(raw_labels, list):
            raise DemandMinerError(
                f"GitHub response missing valid labels list on issue #{res.get('number')}"
            )
        else:
            applied = _issue_label_names(res)
            forbidden_applied = [lbl for lbl in applied if lbl.strip().lower() in FORBIDDEN_LABELS]
            if forbidden_applied:
                raise DemandMinerError(
                    f"GitHub returned forbidden label(s) {sorted(forbidden_applied)} "
                    f"on issue #{res.get('number')}"
                )
            else:
                pass
            missing = [lbl for lbl in labels if lbl not in applied]
            if missing:
                raise DemandMinerError(
                    f"GitHub stripped requested label(s) {missing} on issue #{res.get('number')} "
                    "(verify GitHub App has issues:write permission)"
                )
            else:
                pass
        return {
            "demand_id": proposal["demand_id"],
            "demand_hash": proposal["demand_hash"],
            "issue_number": res.get("number"),
            "html_url": res.get("html_url"),
            "labels": sorted(applied),
        }


def run_miner(
    repo: Path,
    *,
    telemetry_file: Path | None = None,
    candidates_file: Path | None = None,
    existing_issues_file: Path | None = None,
    cli_cmd: str = "",
    repo_slug: str = "",
    token: str = "",
    post: bool = False,
    dry_run: bool = False,
    gc_stale: bool = False,
    max_telemetry_age_hours: float = DEFAULT_MAX_TELEMETRY_AGE_HOURS,
    api_base: str = DEFAULT_API_BASE,
    opener: Any = None,
    now_utc: datetime | None = None,
    exclude_prefixes: Sequence[str] = (),
) -> dict[str, Any]:
    """End-to-end demand mining pipeline; posts at most 1 proposal/day when `post=True`."""
    land, guard, scanner = _load_guard_deps()
    tmap = land.parse_tier_map(repo / "tier-map.yaml")
    effective_slug = repo_slug.strip() or scanner._infer_repo_slug(repo)
    now = (now_utc if now_utc is not None else datetime.now(UTC)).astimezone(UTC)
    today_utc = now.strftime("%Y-%m-%d")
    today_local = now.astimezone(SHANGHAI_TZ).strftime("%Y-%m-%d")
    excl = parse_exclude_prefixes(exclude_prefixes)
    head_sha = _resolve_head_sha(repo)

    telemetry = load_telemetry(telemetry_file)
    telemetry_freshness = inspect_telemetry_freshness(
        telemetry,
        now_utc=now,
        max_age_hours=max_telemetry_age_hours,
        file_requested=telemetry_file is not None,
    )
    if telemetry_freshness["stale"]:
        print(
            f"mine-demand-issues: WARN: telemetry stale ({telemetry_freshness['reason']}, "
            f"age_hours={telemetry_freshness['age_hours']})",
            file=sys.stderr,
        )
    else:
        pass
    static_signals = collect_static_signals(repo, tmap, land, guard, scanner, exclude_prefixes=excl)
    prompt_payload: dict[str, Any] = {
        "telemetry": telemetry,
        "telemetry_freshness": telemetry_freshness,
        "static_signals": static_signals,
    }
    if excl:
        prompt_payload["excluded_active_dev_paths"] = list(excl)
    else:
        pass
    if candidates_file is not None:
        raw_proposals = _parse_proposals_json(candidates_file.read_text(encoding="utf-8"))
    else:
        raw_proposals = invoke_demand_miner_cli(
            cli_cmd,
            prompt_payload,
            cwd=repo,
        )

    accepted, rejected = filter_proposals(
        raw_proposals, tmap, land, guard, scanner, exclude_prefixes=excl
    )
    existing_issues: list[dict[str, Any]] = []
    if existing_issues_file is not None:
        loaded = json.loads(existing_issues_file.read_text(encoding="utf-8"))
        if not isinstance(loaded, list):
            raise DemandMinerError("--existing-issues-file must contain a JSON list")
        else:
            existing_issues = loaded
    elif (post or gc_stale or token.strip()) and effective_slug and token.strip():
        existing_issues = list_all_github_issues(
            effective_slug, token=token, api_base=api_base, opener=opener
        )
    else:
        pass

    stale_closed: list[dict[str, Any]] = []
    if gc_stale and existing_issues:
        stale_closed = gc_stale_proposals(
            repo,
            existing_issues,
            repo_slug=effective_slug,
            token=token,
            now_utc=now,
            dry_run=(dry_run or not post),
            api_base=api_base,
            opener=opener,
        )
    else:
        pass

    unique, dedup_skipped, opened_today = deduplicate_against_issues(
        accepted, existing_issues, today_utc=today_utc, today_local=today_local
    )
    opened: list[dict[str, Any]] = []
    status = "DRY_RUN" if (dry_run or not post) else "NO_CANDIDATES"
    if opened_today >= MAX_OPENED_PER_DAY:
        status = "DAILY_CAP_REACHED"
    elif unique and post and not dry_run:
        if not effective_slug or not token.strip():
            raise DemandMinerError("repo_slug and GitHub token are required with --post")
        else:
            pass
        opened.append(
            open_proposal_issue(
                unique[0],
                repo_slug=effective_slug,
                token=token,
                base_sha=head_sha,
                api_base=api_base,
                opener=opener,
            )
        )
        status = "OPENED"
    else:
        pass

    return {
        "schema_version": PROPOSAL_SCHEMA_VERSION,
        "status": status,
        "utc_date": today_utc,
        "local_date": today_local,
        "opened_today": opened_today,
        "daily_cap": MAX_OPENED_PER_DAY,
        "labels": list(PROPOSAL_LABELS),
        "excluded_prefixes": list(excl),
        "telemetry_freshness": telemetry_freshness,
        "stale_closed": stale_closed,
        "raw_count": len(raw_proposals),
        "accepted_count": len(accepted),
        "rejected": rejected,
        "dedup_skipped": dedup_skipped,
        "would_open": unique[0]["demand_id"]
        if unique and opened_today < MAX_OPENED_PER_DAY
        else None,
        "opened": opened,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument("--telemetry-file", type=Path, default=None)
    p.add_argument("--candidates-file", type=Path, default=None)
    p.add_argument("--existing-issues-file", type=Path, default=None)
    p.add_argument("--cli-cmd", default=os.environ.get("TB_DEMAND_MINER_CLI_CMD", ""))
    p.add_argument("--repo-slug", default=os.environ.get("TB_MODE_B_REPO_SLUG", ""))
    p.add_argument("--api-base", default=DEFAULT_API_BASE)
    p.add_argument(
        "--exclude-prefix",
        action="append",
        default=None,
        help=(
            "Repo-relative file or directory prefix excluded for active in-flight development "
            "(repeatable; merges with TB_DEMAND_EXCLUDE_PREFIXES)"
        ),
    )
    p.add_argument(
        "--gc-stale",
        action="store_true",
        help="Auto-close stale unapproved agent-demand-proposal issues before opening new ones",
    )
    p.add_argument(
        "--max-telemetry-age-hours",
        type=float,
        default=DEFAULT_MAX_TELEMETRY_AGE_HOURS,
        help="Mark telemetry stale when generated_at exceeds this age in hours",
    )
    p.add_argument("--post", action="store_true", help="Open at most 1 proposal issue/day")
    p.add_argument("--dry-run", action="store_true", help="Never mutate GitHub")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        excl = parse_exclude_prefixes(
            args.exclude_prefix,
            env_raw=os.environ.get("TB_DEMAND_EXCLUDE_PREFIXES", ""),
        )
        token = ""
        if (args.post or args.gc_stale) and not args.dry_run:
            worker = _load_sibling_module("_tb_mode_b_worker_shared", "mode_b_worker.py")
            token = worker.resolve_github_token(api_base=args.api_base)
        else:
            pass
        report = run_miner(
            args.repo.resolve(),
            telemetry_file=args.telemetry_file,
            candidates_file=args.candidates_file,
            existing_issues_file=args.existing_issues_file,
            cli_cmd=args.cli_cmd,
            repo_slug=args.repo_slug,
            token=token,
            post=args.post,
            dry_run=args.dry_run,
            gc_stale=args.gc_stale,
            max_telemetry_age_hours=args.max_telemetry_age_hours,
            api_base=args.api_base,
            exclude_prefixes=excl,
        )
    except (DemandMinerError, OSError, json.JSONDecodeError) as exc:
        print(f"mine-demand-issues: ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
else:
    pass
