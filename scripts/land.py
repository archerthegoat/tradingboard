#!/usr/bin/env python3
"""Mechanical risk-tiered landing gate (`make land`) for TradingBoard.

Enforces `tier-map.yaml` mechanical tiering, anti-self-grading escalation,
heterogeneous blind audit binding (`patch-id8`, `base_sha`, `head_sha`, `tree_sha`),
T1 human hash-bound approval, T2/T3 autonomous rate caps, `git merge --no-ff` with
`land/pre-<n>` pre-land tags, and post-land smoke with automatic `git revert -m 1`
plus freeze lock on failure. Uses Python stdlib only.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

TIER_RANK = {"T3": 1, "T2": 2, "T1": 3}
RANK_TIER = {v: k for k, v in TIER_RANK.items()}

TEST_FILE_PATTERNS = (
    "backend/tests/**",
    "frontend/src/**/*.test.*",
    "frontend/src/**/*.spec.*",
)
VERIFY_SCENARIO_PATTERNS = (
    ".agents/skills/verify-*/**",
    "scripts/verify-smoke.sh",
)
SKIP_XFAIL_RE = re.compile(
    r"\bpytest\.mark\.(?:skip|skipif|xfail)\b"
    r"|\bpytest\.(?:skip|xfail)\s*\("
    r"|\bunittest\.skip(?:If|Unless)?\b"
    r"|\b(?:it|test|describe)\.skip\s*\("
    r"|\bx(?:it|test|describe)\s*\("
)
ASSERT_LINE_RE = re.compile(r"^\s*assert\b|\bexpect\s*\(")


class GateError(RuntimeError):
    """Raised when any mechanical landing gate fails."""


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile a POSIX glob pattern supporting `**`, `*`, and `?`."""
    out: list[str] = ["^"]
    i = 0
    n = len(pattern)
    while i < n:
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("/**", i):
            out.append("(?:/.*)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def matches_any(path: str, patterns: tuple[str, ...] | list[str]) -> bool:
    norm = path
    while norm.startswith("./"):
        norm = norm[2:]
    return any(_glob_to_regex(pat).match(norm) is not None for pat in patterns)


def max_tier(*tiers: str | None) -> str:
    rank = 1
    for t in tiers:
        if t is None:
            continue
        else:
            pass
        if t not in TIER_RANK:
            raise GateError(f"invalid tier: {t!r} (expected T1, T2, or T3)")
        else:
            pass
        if TIER_RANK[t] > rank:
            rank = TIER_RANK[t]
        else:
            pass
    return RANK_TIER[rank]


@dataclass(frozen=True)
class TierMap:
    default_tier: str
    max_auto_lands_per_day: int
    max_auto_lands_per_stage: int
    freeze_lock: str
    ledger: str
    gate_infra: tuple[str, ...]
    tiers: dict[str, tuple[str, ...]]


def _unquote_yaml_scalar(raw: str, lineno: int, source: str) -> str:
    val = raw.strip()
    if not val:
        raise GateError(f"empty value in {source} at line {lineno}")
    else:
        pass
    if val[0] in {"'", '"'}:
        quote = val[0]
        if len(val) < 2 or not val.endswith(quote):
            raise GateError(f"unterminated quote in {source} at line {lineno}: {raw!r}")
        else:
            pass
        inner = val[1:-1].strip()
        if not inner:
            raise GateError(f"empty quoted value in {source} at line {lineno}")
        else:
            pass
        return inner
    elif val[-1] in {"'", '"'}:
        raise GateError(f"unmatched trailing quote in {source} at line {lineno}: {raw!r}")
    else:
        return val


def parse_tier_map_text(text: str, source: str = "tier-map.yaml") -> TierMap:
    """Parse `tier-map.yaml` content (strict flat/nested YAML subset) using stdlib only."""
    default_tier = "T2"
    limits: dict[str, str] = {}
    gate_infra: list[str] = []
    tiers: dict[str, list[str]] = {"T1": [], "T2": [], "T3": []}

    section: str | None = None
    sub_tier: str | None = None
    for lineno, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        else:
            pass
        indent = len(raw) - len(raw.lstrip(" "))
        if indent == 0:
            sub_tier = None
            if ":" not in stripped:
                raise GateError(f"{source} syntax error at line {lineno}: {raw!r}")
            else:
                pass
            key, val = (p.strip() for p in stripped.split(":", 1))
            if key == "default_tier":
                default_tier = _unquote_yaml_scalar(val, lineno, source)
                section = None
            elif key in {"limits", "gate_infra", "tiers"}:
                section = key
            else:
                raise GateError(f"unknown top-level key in {source} line {lineno}: {key}")
        elif section == "limits" and indent == 2:
            if ":" not in stripped:
                raise GateError(f"malformed limits entry in {source} line {lineno}: {raw!r}")
            else:
                pass
            key, val = (p.strip() for p in stripped.split(":", 1))
            limits[key] = _unquote_yaml_scalar(val, lineno, source)
        elif section == "gate_infra" and indent == 2 and stripped.startswith("- "):
            gate_infra.append(_unquote_yaml_scalar(stripped[2:], lineno, source))
        elif section == "tiers" and indent == 2 and stripped.endswith(":"):
            sub_tier = _unquote_yaml_scalar(stripped[:-1], lineno, source)
            if sub_tier not in tiers:
                raise GateError(f"unknown tier in {source} line {lineno}: {sub_tier}")
            else:
                pass
        elif section == "tiers" and sub_tier and indent == 4 and stripped.startswith("- "):
            tiers[sub_tier].append(_unquote_yaml_scalar(stripped[2:], lineno, source))
        else:
            raise GateError(f"unexpected {source} entry at line {lineno}: {raw!r}")

    if default_tier not in TIER_RANK:
        raise GateError(f"invalid default_tier in {source}: {default_tier}")
    else:
        pass
    if not gate_infra:
        raise GateError(f"{source} must define non-empty gate_infra")
    else:
        pass
    try:
        max_per_day = int(limits.get("max_auto_lands_per_day", "5"))
        max_per_stage = int(limits.get("max_auto_lands_per_stage", "10"))
    except ValueError as exc:
        raise GateError(f"invalid integer in {source} limits: {exc}") from exc
    if max_per_day <= 0 or max_per_stage <= 0:
        raise GateError(
            f"limits in {source} must be positive integers "
            f"(day={max_per_day}, stage={max_per_stage})"
        )
    else:
        pass
    return TierMap(
        default_tier=default_tier,
        max_auto_lands_per_day=max_per_day,
        max_auto_lands_per_stage=max_per_stage,
        freeze_lock=limits.get("freeze_lock", ".git/land-freeze.lock"),
        ledger=limits.get("ledger", ".git/land-ledger.jsonl"),
        gate_infra=tuple(gate_infra),
        tiers={k: tuple(v) for k, v in tiers.items()},
    )


def parse_tier_map(path: Path) -> TierMap:
    """Parse `tier-map.yaml` from a file path using stdlib only."""
    if not path.is_file():
        raise GateError(f"tier-map not found: {path}")
    else:
        pass
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise GateError(f"unable to read tier-map {path}: {exc}") from exc
    return parse_tier_map_text(text, source=str(path))


def classify_paths(paths: list[str], tmap: TierMap) -> tuple[str, bool]:
    """Return `(path_tier, touches_gate_infra)` for the changed file list."""
    if not paths:
        raise GateError("no changed files between main and target branch")
    else:
        pass
    touches_gate = any(matches_any(p, tmap.gate_infra) for p in paths)
    if touches_gate:
        return "T1", True
    else:
        pass

    highest = "T3"
    for p in paths:
        if matches_any(p, tmap.tiers["T1"]):
            tier = "T1"
        elif matches_any(p, tmap.tiers["T2"]):
            tier = "T2"
        elif matches_any(p, tmap.tiers["T3"]):
            tier = "T3"
        else:
            tier = tmap.default_tier
        highest = max_tier(highest, tier)

    # Narrow downgrade: T1 path diff that ONLY adds/edits test files may be tiered T2.
    if highest == "T1" and all(matches_any(p, TEST_FILE_PATTERNS) for p in paths):
        highest = "T2"
    else:
        pass
    return highest, False


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and res.returncode != 0:
        detail = (res.stderr or res.stdout).strip()
        raise GateError(f"git {' '.join(args)} failed: {detail}")
    else:
        pass
    return res


def compute_patch_id8(repo: Path, base_ref: str, head_ref: str) -> str:
    diff_proc = _git(repo, "diff", f"{base_ref}..{head_ref}")
    pid_proc = subprocess.run(
        ["git", "patch-id", "--verbatim"],
        input=diff_proc.stdout,
        capture_output=True,
        text=True,
        check=False,
    )
    if pid_proc.returncode != 0 or not pid_proc.stdout.strip():
        raise GateError("unable to compute git patch-id --verbatim for branch diff")
    else:
        pass
    return pid_proc.stdout.strip().split()[0][:8]


def _collect_changed_paths(repo: Path, base_ref: str, head_ref: str) -> list[str]:
    """Collect all affected paths (both old and new for renames/copies) without path quoting."""
    ns_out = _git(
        repo,
        "-c",
        "core.quotePath=false",
        "diff",
        "--name-status",
        f"{base_ref}..{head_ref}",
    ).stdout.splitlines()
    seen: set[str] = set()
    paths: list[str] = []
    for line in ns_out:
        if not line.strip():
            continue
        else:
            pass
        parts = line.split("\t")
        for candidate in parts[1:]:
            if candidate and candidate not in seen:
                seen.add(candidate)
                paths.append(candidate)
            else:
                pass
    return paths


def detect_anti_self_grading(repo: Path, base_ref: str, head_ref: str) -> list[str]:
    """Return human-readable reasons if PR triggers anti-self-grading T1 escalation."""
    reasons: list[str] = []
    ns_out = _git(
        repo,
        "-c",
        "core.quotePath=false",
        "diff",
        "--name-status",
        f"{base_ref}..{head_ref}",
    ).stdout.splitlines()
    changed_test_files: list[str] = []
    for line in ns_out:
        if not line.strip():
            continue
        else:
            pass
        parts = line.split("\t")
        status = parts[0]
        file_path = parts[-1]
        old_path = parts[1] if len(parts) >= 2 else file_path
        if status.startswith("D") and matches_any(old_path, TEST_FILE_PATTERNS):
            reasons.append(f"deleted test file: {old_path}")
        elif (
            status.startswith("R")
            and matches_any(old_path, TEST_FILE_PATTERNS)
            and not matches_any(file_path, TEST_FILE_PATTERNS)
        ):
            reasons.append(f"deleted/moved test file out of test suite: {old_path} -> {file_path}")
        else:
            pass
        if matches_any(file_path, VERIFY_SCENARIO_PATTERNS) or matches_any(
            old_path, VERIFY_SCENARIO_PATTERNS
        ):
            reasons.append(f"modified verification skill/script: {file_path}")
        else:
            pass
        if not status.startswith("D") and matches_any(file_path, TEST_FILE_PATTERNS):
            changed_test_files.append(file_path)
            if status.startswith("R") and old_path != file_path:
                changed_test_files.append(old_path)
            else:
                pass
        else:
            pass

    if changed_test_files:
        dedup_tests = list(dict.fromkeys(changed_test_files))
        diff_text = _git(
            repo,
            "-c",
            "core.quotePath=false",
            "diff",
            "--no-renames",
            "--unified=0",
            f"{base_ref}..{head_ref}",
            "--",
            *dedup_tests,
        ).stdout
        added_asserts = 0
        removed_asserts = 0
        for line in diff_text.splitlines():
            if line.startswith("+++") or line.startswith("---"):
                continue
            elif line.startswith("+"):
                body = line[1:]
                if SKIP_XFAIL_RE.search(body):
                    reasons.append(f"added skip/xfail marker in tests: {body.strip()[:80]}")
                else:
                    pass
                if ASSERT_LINE_RE.search(body):
                    added_asserts += 1
                else:
                    pass
            elif line.startswith("-"):
                body = line[1:]
                if ASSERT_LINE_RE.search(body):
                    removed_asserts += 1
                else:
                    pass
            else:
                pass
        if added_asserts < removed_asserts:
            reasons.append(
                f"test assertion count decreased "
                f"(added={added_asserts} < removed={removed_asserts})"
            )
        else:
            pass
    else:
        pass
    return reasons


def validate_audit_record(
    audit_path: Path,
    *,
    branch: str,
    base_sha: str,
    head_sha: str,
    tree_sha: str,
    patch_id8: str,
) -> dict[str, Any]:
    if not audit_path.is_file():
        raise GateError(f"audit record file not found: {audit_path}")
    else:
        pass
    try:
        record = json.loads(audit_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GateError(f"unable to read/parse audit JSON ({audit_path}): {exc}") from exc
    if not isinstance(record, dict):
        raise GateError("audit record must be a JSON object")
    else:
        pass

    expected = {
        "branch": branch,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "tree_sha": tree_sha,
        "patch_id8": patch_id8,
    }
    for key, val in expected.items():
        if record.get(key) != val:
            raise GateError(
                f"audit record mismatch on `{key}`: expected {val!r}, got {record.get(key)!r}"
            )
        else:
            pass

    author_model = str(record.get("author_model") or "").strip()
    auditor_model = str(record.get("auditor_model") or "").strip()
    if not author_model or not auditor_model:
        raise GateError("audit record must specify non-empty author_model and auditor_model")
    else:
        pass
    if author_model.lower() == auditor_model.lower():
        raise GateError(
            f"heterogeneous audit required: auditor_model ({auditor_model}) == author_model"
        )
    else:
        pass
    claude_allowed = record.get("claude_explicitly_requested") is True
    if not claude_allowed and (
        "claude" in author_model.lower() or "claude" in auditor_model.lower()
    ):
        raise GateError(
            "Claude model forbidden unless `claude_explicitly_requested: true` is recorded"
        )
    else:
        pass

    open_act_on = record.get("open_act_on")
    if isinstance(open_act_on, bool) or open_act_on != 0:
        raise GateError(f"audit record must have open_act_on == 0, got {open_act_on!r}")
    else:
        pass
    if record.get("verify_rerun") is not True:
        raise GateError("audit record must have verify_rerun: true")
    else:
        pass
    if record.get("verdict") != "PASS":
        raise GateError(f"audit record verdict must be PASS, got {record.get('verdict')!r}")
    else:
        pass
    return record


def _read_ledger(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    else:
        pass
    try:
        raw_lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise GateError(f"unable to read land ledger ({path}): {exc}") from exc
    rows: list[dict[str, Any]] = []
    for lineno, line in enumerate(raw_lines, start=1):
        if line.strip():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                raise GateError(
                    f"corrupted land ledger JSON ({path} line {lineno}): {exc}"
                ) from exc
            if not isinstance(entry, dict):
                raise GateError(
                    f"corrupted land ledger ({path} line {lineno}): expected JSON object"
                )
            else:
                pass
            rows.append(entry)
        else:
            pass
    return rows


def check_rate_caps(ledger_path: Path, tmap: TierMap, stage: str, today_utc: str) -> None:
    stage_clean = stage.strip()
    if not stage_clean:
        raise GateError(
            "autonomous landing requires non-empty --stage <stage-id> "
            "(pass STAGE=<stage-id>) to enforce max_auto_lands_per_stage"
        )
    else:
        pass
    rows = [r for r in _read_ledger(ledger_path) if r.get("autonomous") is True]
    day_count = sum(1 for r in rows if r.get("date_utc") == today_utc)
    if day_count >= tmap.max_auto_lands_per_day:
        raise GateError(
            f"daily autonomous land cap reached ({day_count}/{tmap.max_auto_lands_per_day} "
            f"on {today_utc})"
        )
    else:
        pass
    stage_count = sum(1 for r in rows if r.get("stage") == stage_clean)
    if stage_count >= tmap.max_auto_lands_per_stage:
        raise GateError(
            f"stage autonomous land cap reached for `{stage_clean}` "
            f"({stage_count}/{tmap.max_auto_lands_per_stage})"
        )
    else:
        pass


def next_pre_land_tag(repo: Path) -> str:
    tags = _git(repo, "tag", "-l", "land/pre-*").stdout.splitlines()
    highest = 0
    for tag in tags:
        m = re.fullmatch(r"land/pre-(\d+)", tag.strip())
        if m:
            highest = max(highest, int(m.group(1)))
        else:
            pass
    return f"land/pre-{highest + 1}"


def _run_shell(repo: Path, command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=str(repo),
        shell=True,
        capture_output=True,
        text=True,
        check=False,
    )


def _load_authoritative_tier_map(repo: Path, tier_map_path: Path | None) -> TierMap:
    if tier_map_path is not None:
        return parse_tier_map(tier_map_path)
    else:
        pass
    res = _git(repo, "show", "main:tier-map.yaml", check=False)
    if res.returncode != 0:
        detail = (res.stderr or res.stdout).strip()
        raise GateError(
            "authoritative tier-map.yaml not found on main (`git show main:tier-map.yaml` "
            f"failed: {detail}); bootstrap gate infrastructure via human-approved merge first"
        )
    else:
        pass
    return parse_tier_map_text(res.stdout, source="main:tier-map.yaml")


def land_branch(
    repo: Path,
    *,
    branch: str,
    approve_patch_id: str | None = None,
    audit_path: Path | None = None,
    author_tier: str | None = None,
    stage: str = "",
    dry_run: bool = False,
    check_cmd: str = "make check",
    smoke_cmd: str = "make verify-smoke",
    tier_map_path: Path | None = None,
) -> dict[str, Any]:
    if not branch or branch in {"main", "master"}:
        raise GateError(f"invalid target branch for landing: {branch!r}")
    else:
        pass
    branch_ref = _git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", check=False)
    if branch_ref.returncode != 0:
        raise GateError(f"target branch must be a local branch under refs/heads/: {branch!r}")
    else:
        pass

    tmap = _load_authoritative_tier_map(repo, tier_map_path)
    freeze_path = repo / tmap.freeze_lock
    ledger_path = repo / tmap.ledger
    if freeze_path.exists():
        raise GateError(
            f"autonomous landing is FROZEN ({freeze_path} exists); investigate prior revert "
            "and remove freeze lock manually to thaw"
        )
    else:
        pass

    if _git(repo, "status", "--porcelain").stdout.strip():
        raise GateError("working tree is dirty; commit or clean changes before landing")
    else:
        pass

    main_sha = _git(repo, "rev-parse", "main").stdout.strip()
    head_sha = _git(repo, "rev-parse", branch).stdout.strip()
    base_sha = _git(repo, "merge-base", "main", branch).stdout.strip()
    if base_sha != main_sha:
        raise GateError(
            f"branch `{branch}` is behind main (merge-base={base_sha[:8]} != main={main_sha[:8]}); "
            "merge latest main and re-verify first"
        )
    else:
        pass
    if head_sha == main_sha:
        raise GateError(f"branch `{branch}` has no new commits ahead of main")
    else:
        pass

    tree_sha = _git(repo, "rev-parse", f"{branch}^{{tree}}").stdout.strip()
    patch_id8 = compute_patch_id8(repo, "main", branch)
    changed_files = _collect_changed_paths(repo, "main", branch)
    path_tier, touches_gate = classify_paths(changed_files, tmap)
    anti_reasons = detect_anti_self_grading(repo, "main", branch)
    anti_tier = "T1" if anti_reasons else "T3"

    audit_record: dict[str, Any] | None = None
    auditor_tier: str | None = None
    preliminary_tier = max_tier(path_tier, author_tier, anti_tier)
    if audit_path is not None or preliminary_tier in {"T1", "T2"}:
        if audit_path is None:
            raise GateError(f"{preliminary_tier} landing requires --audit <audit.json>")
        else:
            pass
        audit_record = validate_audit_record(
            audit_path,
            branch=branch,
            base_sha=base_sha,
            head_sha=head_sha,
            tree_sha=tree_sha,
            patch_id8=patch_id8,
        )
        auditor_tier = audit_record.get("auditor_tier")
    else:
        pass

    final_tier = max_tier(path_tier, author_tier, auditor_tier, anti_tier)
    if final_tier in {"T1", "T2"} and audit_record is None:
        raise GateError(f"{final_tier} landing requires a verified heterogeneous --audit record")
    else:
        pass

    approved_clean = approve_patch_id.strip() if approve_patch_id is not None else ""
    if approve_patch_id is not None and approved_clean != patch_id8:
        raise GateError(
            f"approval patch-id mismatch for `{branch}`: "
            f"expected {patch_id8!r}, got {approve_patch_id!r}"
        )
    else:
        pass
    if final_tier == "T1":
        if approved_clean != patch_id8:
            raise GateError(
                f"T1 branch requires explicit human hash approval: "
                f"`land {branch} {patch_id8}` (pass APPROVE={patch_id8})"
            )
        else:
            pass
        autonomous = False
    else:
        autonomous = approved_clean != patch_id8

    now = datetime.now(UTC)
    today_utc = now.date().isoformat()
    if autonomous:
        check_rate_caps(ledger_path, tmap, stage, today_utc)
    else:
        pass

    summary: dict[str, Any] = {
        "branch": branch,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "tree_sha": tree_sha,
        "patch_id8": patch_id8,
        "path_tier": path_tier,
        "final_tier": final_tier,
        "touches_gate_infra": touches_gate,
        "anti_self_grading_reasons": anti_reasons,
        "autonomous": autonomous,
        "changed_files": changed_files,
        "dry_run": dry_run,
    }
    if dry_run:
        return summary
    else:
        pass

    # Pre-land verification on the branch before mutating main.
    _git(repo, "checkout", branch)
    pre_check = _run_shell(repo, check_cmd)
    if pre_check.returncode != 0:
        raise GateError(
            f"pre-land check failed on {branch}:\n"
            f"{pre_check.stdout[-600:]}\n{pre_check.stderr[-600:]}"
        )
    else:
        pass
    if final_tier in {"T1", "T2"}:
        pre_smoke = _run_shell(repo, smoke_cmd)
        if pre_smoke.returncode != 0:
            raise GateError(
                f"pre-land verify-smoke failed on {branch}:\n"
                f"{pre_smoke.stdout[-600:]}\n{pre_smoke.stderr[-600:]}"
            )
        else:
            pass
    else:
        pass

    # Merge onto main with pre-land tag and strict --no-ff.
    _git(repo, "checkout", "main")
    pre_tag = next_pre_land_tag(repo)
    _git(repo, "tag", pre_tag, "main")
    _git(
        repo,
        "merge",
        "--no-ff",
        branch,
        "-m",
        f"Merge branch '{branch}' into main ({final_tier}, patch-id8: {patch_id8})",
    )
    merge_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Post-land smoke on main; auto-revert and freeze on ANY failure.
    post_err = ""
    post_check = _run_shell(repo, check_cmd)
    if post_check.returncode != 0:
        post_err = f"post-land check failed (rc={post_check.returncode})"
    elif final_tier in {"T1", "T2"}:
        post_smoke = _run_shell(repo, smoke_cmd)
        if post_smoke.returncode != 0:
            post_err = f"post-land verify-smoke failed (rc={post_smoke.returncode})"
        else:
            pass
    else:
        pass

    if post_err:
        freeze_payload: dict[str, Any] = {
            "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "branch": branch,
            "tier": final_tier,
            "patch_id8": patch_id8,
            "pre_tag": pre_tag,
            "failed_merge_sha": merge_sha,
            "revert_status": "in_progress",
            "revert_sha": None,
            "reason": post_err,
        }
        freeze_path.parent.mkdir(parents=True, exist_ok=True)
        freeze_path.write_text(json.dumps(freeze_payload, indent=2) + "\n", encoding="utf-8")

        rev = _git(repo, "revert", "--no-edit", "-m", "1", "HEAD", check=False)
        if rev.returncode != 0:
            detail = (rev.stderr or rev.stdout).strip()
            freeze_payload["revert_status"] = "revert_failed"
            freeze_payload["revert_error"] = detail
            freeze_path.write_text(json.dumps(freeze_payload, indent=2) + "\n", encoding="utf-8")
            raise GateError(
                f"{post_err}; auto-revert FAILED ({detail}) and landing is FROZEN at {freeze_path}"
            )
        else:
            pass

        revert_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
        freeze_payload["revert_status"] = "reverted"
        freeze_payload["revert_sha"] = revert_sha
        freeze_path.write_text(json.dumps(freeze_payload, indent=2) + "\n", encoding="utf-8")
        raise GateError(
            f"{post_err}; auto-reverted via `git revert -m 1` ({revert_sha[:8]}) and "
            f"froze landing at {freeze_path}"
        )
    else:
        pass

    ledger_entry = {
        "landed_at": now.isoformat(timespec="seconds"),
        "date_utc": today_utc,
        "stage": stage.strip(),
        "branch": branch,
        "tier": final_tier,
        "autonomous": autonomous,
        "patch_id8": patch_id8,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "tree_sha": tree_sha,
        "merge_sha": merge_sha,
        "pre_tag": pre_tag,
        "author_model": audit_record.get("author_model") if audit_record else None,
        "auditor_model": audit_record.get("auditor_model") if audit_record else None,
    }
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(ledger_entry, ensure_ascii=False) + "\n")

    summary["pre_tag"] = pre_tag
    summary["merge_sha"] = merge_sha
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--branch", required=True)
    parser.add_argument("--approve-patch-id", default=None)
    parser.add_argument("--audit", type=Path, default=None)
    parser.add_argument("--author-tier", choices=("T1", "T2", "T3"), default=None)
    parser.add_argument("--stage", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check-cmd", default="make check")
    parser.add_argument("--smoke-cmd", default="make verify-smoke")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = land_branch(
            args.repo.resolve(),
            branch=args.branch,
            approve_patch_id=args.approve_patch_id,
            audit_path=args.audit,
            author_tier=args.author_tier,
            stage=args.stage,
            dry_run=args.dry_run,
            check_cmd=args.check_cmd,
            smoke_cmd=args.smoke_cmd,
        )
    except GateError as exc:
        print(f"land: BLOCKED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
