#!/usr/bin/env python3
"""Fail-closed CI safety guard for automated bot and `agent/*` pull requests (`bot-path-guard`).

Identity & Mode B isolation contract (see `docs/GOVERNANCE.md §5.5`):
- Fail-closed by default: EVERY pull request is guarded unless it is explicitly exempted
  by `is_exempt_human_pr(...)` (same-repo non-`agent/*` branch where BOTH `pull_request.user`
  and webhook `sender` match the explicit numeric human owner allowlist with `type == "User"`
  and non-`[bot]` login). Missing, malformed, unknown, fork, bot, or machine-account metadata
  all fail closed into full guard enforcement.
- Remote Mode B workers (e.g. `gcp-dev`) MUST NEVER hold the repository owner's personal PAT
  or Admin credentials; they must authenticate via a dedicated least-privilege GitHub App
  (`<app>[bot]`, no `workflows:write`, no Admin) or isolated machine account + GitHub Ruleset
  restricting pushes to `agent/**`.

Uses `tier-map.yaml` (loaded from the authoritative base ref via `scripts/land.py`) as the
single source of truth for `gate_infra` and `T1` paths, and enforces on every guarded PR:
1. Branch restriction (`head_branch` MUST be under `agent/*`, backing the `agent/**` Ruleset).
2. Forbidden path blocking (`gate_infra`, `T1`, `backend/app/domain/**`, dependency files,
   and `docs/PRD.md`) inspecting BOTH old and new paths via `git -c core.quotePath=false diff
   --name-status -z`.
3. Anti-self-grading blocking (deleted/moved-out test files, modified verify skills/scripts,
   added skip/xfail/only/todo markers, and net test assertion decreases).
4. PR size limits (>8 changed files, >200 net added production lines, or >400 net added
   test lines, excluding auto-generated `openapi.json`, `frontend/src/api/schema.d.ts`,
   and non-Python golden fixtures under `backend/tests/fixtures/**` while keeping
   anti-self-grading and privacy hygiene enforced on every changed file).
5. Linked GitHub Issue provenance (numeric author ID == 122831462 and label `agent-ok`).

Uses Python stdlib only so CI runs fast with zero extra dependencies.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REQUIRED_OWNER_ID = 122831462
EXEMPT_HUMAN_OWNER_IDS: tuple[int, ...] = (REQUIRED_OWNER_ID,)
REQUIRED_ISSUE_LABEL = "agent-ok"
PROPOSAL_LABEL = "agent-demand-proposal"
DEFAULT_API_BASE = "https://api.github.com"
DEFAULT_MAX_EVENT_PAGES = 10
MAX_NET_ADDED_PROD_LINES = 200
MAX_NET_ADDED_TEST_LINES = 400
MAX_NET_ADDED_LINES = MAX_NET_ADDED_PROD_LINES
MAX_CHANGED_FILES = 8

DOMAIN_GUARD_PATTERNS: tuple[str, ...] = ("backend/app/domain/**",)
DEPENDENCY_FILE_PATTERNS: tuple[str, ...] = (
    "backend/pyproject.toml",
    "backend/uv.lock",
    "frontend/package.json",
    "frontend/package-lock.json",
)
PROTECTED_DOC_PATTERNS: tuple[str, ...] = ("docs/PRD.md",)
GENERATED_SCHEMA_PATTERNS: tuple[str, ...] = (
    "openapi.json",
    "frontend/src/api/schema.d.ts",
)
GOLDEN_FIXTURE_PATTERNS: tuple[str, ...] = ("backend/tests/fixtures/**",)
TEST_CAP_PATTERNS: tuple[str, ...] = (
    "backend/tests/**",
    "frontend/src/**/*.test.ts",
    "frontend/src/**/*.test.tsx",
    "frontend/src/**/*.spec.ts",
    "frontend/src/**/*.spec.tsx",
)
PRIVATE_TRACKED_PATH_RE = re.compile(
    r"(?:^|/)\.env(?:$|\.[^e])|^data/|^\.local/|^ibkr-sync/|^\.cursor/(?:permissions|sandbox)\.json$"
)
LOCAL_HOME_PATH_RE = re.compile(r"(?:/Users/|/home/)[A-Za-z0-9._-]+/")

BOT_SKIP_XFAIL_RE = re.compile(
    r"\bpytest\.mark\.(?:skip|skipif|xfail)\b"
    r"|\bpytest\.(?:skip|xfail)\s*\("
    r"|\bunittest\.skip(?:If|Unless)?\b"
    r"|\bunittest\.expectedFailure\b"
    r"|\b(?:it|test|describe)\.(?:skip|only|todo)\s*\("
    r"|\bx(?:it|test|describe)\s*\("
)
COMMENT_ONLY_LINE_RE = re.compile(r"^\s*(?:#|//)")

ISSUE_LINK_HASH_RE = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?|issue)\s*:?\s*"
    r"(?:(?P<slug>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+))?#(?P<num>\d+)\b",
    re.IGNORECASE,
)
ISSUE_LINK_URL_RE = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?|issue)\s*:?\s*"
    r"https://github\.com/(?P<slug>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/(?P<num>\d+)\b",
    re.IGNORECASE,
)
AGENT_BRANCH_ISSUE_RE = re.compile(r"^agent/issue-(\d+)(?:[-/].*)?$", re.IGNORECASE)
REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
NEXT_LINK_RE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')


class GuardError(RuntimeError):
    """Raised when the guard cannot reliably evaluate the PR (fail-closed)."""


@dataclass(frozen=True)
class ChangedEntry:
    status: str
    old_path: str
    new_path: str


@dataclass(frozen=True)
class NumstatEntry:
    added: int
    deleted: int
    binary: bool
    old_path: str
    new_path: str


def _load_land_module() -> Any:
    mod_name = "_tb_land_shared"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    else:
        pass
    land_path = Path(__file__).resolve().parent / "land.py"
    spec = importlib.util.spec_from_file_location(mod_name, land_path)
    if spec is None or spec.loader is None:
        raise GuardError(f"unable to load sibling land.py from {land_path}")
    else:
        pass
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and res.returncode != 0:
        detail = (res.stderr or res.stdout).strip()
        raise GuardError(f"git {' '.join(args)} failed: {detail}")
    else:
        pass
    return res


def _is_valid_numeric_id(value: Any) -> bool:
    """Return True iff `value` is a positive integer (explicitly rejecting booleans)."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_agent_branch(head_ref: str) -> bool:
    """Return True iff `head_ref` is a non-empty branch under `agent/*`."""
    norm = head_ref.strip().lower()
    return norm.startswith("agent/") and len(norm) > len("agent/")


def _str_field(mapping: dict[str, Any], key: str) -> str:
    val = mapping.get(key)
    return val if isinstance(val, str) else ""


def is_exempt_human_pr(
    *,
    head_ref: str,
    author_id: int | None,
    author_login: str,
    author_type: str,
    sender_id: int | None,
    sender_login: str,
    sender_type: str,
    head_repo_slug: str,
    repo_slug: str,
    exempt_human_ids: Sequence[int] | set[int] = EXEMPT_HUMAN_OWNER_IDS,
) -> tuple[bool, str]:
    """Fail-closed human exemption predicate: return `(True, reason)` ONLY for verified humans.

    Missing, malformed, unknown, bot, machine-account, cross-repo/fork, or `agent/*` PRs
    all return `(False, reason)` so the guard is enforced.
    """
    allowed_ids = {uid for uid in exempt_human_ids if _is_valid_numeric_id(uid)}
    if not allowed_ids:
        return False, "no explicitly exempted human owner IDs configured (fail-closed)"
    else:
        pass

    branch = head_ref.strip()
    if not branch:
        return False, "missing head branch ref (fail-closed)"
    elif branch.lower().startswith("agent/"):
        return False, f"branch {branch!r} is under agent/* and always guarded"
    else:
        pass

    norm_repo = repo_slug.strip().lower()
    norm_head_repo = head_repo_slug.strip().lower()
    if not norm_repo or not norm_head_repo:
        return False, "missing repository or head.repo slug (fail-closed)"
    elif norm_head_repo != norm_repo:
        return (
            False,
            f"cross-repository/fork PR ({norm_head_repo!r} != {norm_repo!r}) is always guarded",
        )
    else:
        pass

    if not _is_valid_numeric_id(author_id):
        return (
            False,
            f"missing or invalid PR author numeric ID {author_id!r} (fail-closed)",
        )
    elif author_id not in allowed_ids:
        return False, f"PR author ID {author_id} is not in explicit human allowlist"
    elif author_type.strip().lower() != "user":
        return False, f"PR author type {author_type!r} is not 'User'"
    elif not author_login.strip() or author_login.strip().lower().endswith("[bot]"):
        return False, f"PR author login {author_login!r} is empty or bot-suffixed"
    else:
        pass

    if not _is_valid_numeric_id(sender_id):
        return (
            False,
            f"missing or invalid event sender numeric ID {sender_id!r} (fail-closed)",
        )
    elif sender_id not in allowed_ids:
        return False, f"event sender ID {sender_id} is not in explicit human allowlist"
    elif sender_type.strip().lower() != "user":
        return False, f"event sender type {sender_type!r} is not 'User'"
    elif not sender_login.strip() or sender_login.strip().lower().endswith("[bot]"):
        return False, f"event sender login {sender_login!r} is empty or bot-suffixed"
    else:
        pass

    return (
        True,
        f"explicitly exempted human owner PR (author_id={author_id}, sender_id={sender_id})",
    )


def parse_name_status_z(raw: str) -> list[ChangedEntry]:
    """Parse NUL-delimited output of `git -c core.quotePath=false diff --name-status -z`."""
    tokens = raw.split("\x00")
    if tokens and tokens[-1] == "":
        tokens.pop()
    else:
        pass
    entries: list[ChangedEntry] = []
    idx = 0
    total = len(tokens)
    while idx < total:
        status = tokens[idx]
        idx += 1
        if not status:
            raise GuardError("malformed git diff --name-status -z output: empty status token")
        else:
            pass
        if status[0] in {"R", "C"}:
            if idx + 1 >= total:
                raise GuardError(
                    f"malformed git diff --name-status -z output: missing paths for {status!r}"
                )
            else:
                pass
            old_path = tokens[idx]
            new_path = tokens[idx + 1]
            idx += 2
            entries.append(ChangedEntry(status=status, old_path=old_path, new_path=new_path))
        else:
            if idx >= total:
                raise GuardError(
                    f"malformed git diff --name-status -z output: missing path for {status!r}"
                )
            else:
                pass
            path = tokens[idx]
            idx += 1
            entries.append(ChangedEntry(status=status, old_path=path, new_path=path))
    return entries


def parse_numstat_z(raw: str) -> list[NumstatEntry]:
    """Parse NUL-delimited output of `git -c core.quotePath=false diff --numstat -z`."""
    tokens = raw.split("\x00")
    if tokens and tokens[-1] == "":
        tokens.pop()
    else:
        pass
    entries: list[NumstatEntry] = []
    idx = 0
    total = len(tokens)
    while idx < total:
        header = tokens[idx]
        idx += 1
        parts = header.split("\t", 2)
        if len(parts) != 3:
            raise GuardError(f"malformed git diff --numstat -z record: {header!r}")
        else:
            pass
        added_raw, deleted_raw, path_field = parts
        if added_raw == "-" or deleted_raw == "-":
            added = 0
            deleted = 0
            binary = True
        else:
            try:
                added = int(added_raw)
                deleted = int(deleted_raw)
            except ValueError as exc:
                raise GuardError(
                    f"invalid numstat counts ({added_raw!r}, {deleted_raw!r})"
                ) from exc
            binary = False
        if path_field == "":
            # Rename or copy under `--numstat -z`: two following NUL-terminated paths.
            if idx + 1 >= total:
                raise GuardError("malformed git diff --numstat -z rename record: missing paths")
            else:
                pass
            old_path = tokens[idx]
            new_path = tokens[idx + 1]
            idx += 2
        else:
            old_path = path_field
            new_path = path_field
        entries.append(
            NumstatEntry(
                added=added,
                deleted=deleted,
                binary=binary,
                old_path=old_path,
                new_path=new_path,
            )
        )
    return entries


def _is_generated_schema_entry(old_path: str, new_path: str, land: Any) -> bool:
    return bool(
        land.matches_any(old_path, GENERATED_SCHEMA_PATTERNS)
        and land.matches_any(new_path, GENERATED_SCHEMA_PATTERNS)
    )


def _is_golden_fixture_entry(old_path: str, new_path: str, land: Any) -> bool:
    """Return True iff both paths are non-Python golden fixtures under backend/tests/fixtures/**."""
    if old_path.endswith(".py") or new_path.endswith(".py"):
        return False
    else:
        pass
    return bool(
        land.matches_any(old_path, GOLDEN_FIXTURE_PATTERNS)
        and land.matches_any(new_path, GOLDEN_FIXTURE_PATTERNS)
    )


def _is_size_excluded_entry(old_path: str, new_path: str, land: Any) -> bool:
    return _is_generated_schema_entry(old_path, new_path, land) or _is_golden_fixture_entry(
        old_path, new_path, land
    )


def _is_test_cap_entry(old_path: str, new_path: str, land: Any) -> bool:
    """Return True iff both old and new paths belong to test files (fail-closed to prod)."""
    return bool(
        land.matches_any(old_path, TEST_CAP_PATTERNS)
        and land.matches_any(new_path, TEST_CAP_PATTERNS)
    )


def _load_tier_map(repo: Path, base_ref: str, tier_map_path: Path | None, land: Any) -> Any:
    if tier_map_path is not None:
        try:
            return land.parse_tier_map(tier_map_path)
        except land.GateError as exc:
            raise GuardError(str(exc)) from exc
    else:
        pass
    res = _git(repo, "show", f"{base_ref}:tier-map.yaml", check=False)
    if res.returncode != 0:
        detail = (res.stderr or res.stdout).strip()
        raise GuardError(
            f"authoritative tier-map.yaml not found at {base_ref}:tier-map.yaml ({detail})"
        )
    else:
        pass
    try:
        return land.parse_tier_map_text(res.stdout, source=f"{base_ref}:tier-map.yaml")
    except land.GateError as exc:
        raise GuardError(str(exc)) from exc


def check_forbidden_paths(entries: list[ChangedEntry], tmap: Any, land: Any) -> list[str]:
    """Return violation reasons for any touched forbidden path (both old and new paths)."""
    violations: list[str] = []
    seen_msgs: set[str] = set()

    def _add(msg: str) -> None:
        if msg not in seen_msgs:
            seen_msgs.add(msg)
            violations.append(msg)
        else:
            pass

    for entry in entries:
        candidates = (
            [entry.old_path]
            if entry.old_path == entry.new_path
            else [entry.old_path, entry.new_path]
        )
        for path in candidates:
            if land.matches_any(path, tmap.gate_infra):
                _add(f"forbidden gate_infra path: {path}")
            elif land.matches_any(path, tmap.tiers["T1"]):
                _add(f"forbidden T1 path: {path}")
            elif land.matches_any(path, DOMAIN_GUARD_PATTERNS):
                _add(f"forbidden domain path: {path}")
            else:
                pass
            if land.matches_any(path, DEPENDENCY_FILE_PATTERNS):
                _add(f"forbidden dependency file: {path}")
            else:
                pass
            if land.matches_any(path, PROTECTED_DOC_PATTERNS):
                _add(f"forbidden protected doc: {path}")
            else:
                pass
    return violations


def check_anti_self_grading(
    repo: Path,
    diff_base: str,
    head_ref: str,
    entries: list[ChangedEntry],
    land: Any,
) -> list[str]:
    """Return violation reasons for deleted tests, skip/xfail additions, or assertion drops."""
    reasons: list[str] = []
    changed_test_files: list[str] = []

    for entry in entries:
        status = entry.status
        old_path = entry.old_path
        new_path = entry.new_path

        if status.startswith("D") and land.matches_any(old_path, land.TEST_FILE_PATTERNS):
            reasons.append(f"anti-self-grading: deleted test file: {old_path}")
        elif (
            status.startswith("R")
            and land.matches_any(old_path, land.TEST_FILE_PATTERNS)
            and not land.matches_any(new_path, land.TEST_FILE_PATTERNS)
        ):
            reasons.append(
                f"anti-self-grading: moved test file out of test suite: {old_path} -> {new_path}"
            )
        else:
            pass

        if land.matches_any(new_path, land.VERIFY_SCENARIO_PATTERNS) or land.matches_any(
            old_path, land.VERIFY_SCENARIO_PATTERNS
        ):
            reasons.append(f"anti-self-grading: modified verification skill/script: {new_path}")
        else:
            pass

        if not status.startswith("D") and land.matches_any(new_path, land.TEST_FILE_PATTERNS):
            changed_test_files.append(new_path)
            if status.startswith("R") and old_path != new_path:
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
            f"{diff_base}..{head_ref}",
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
                if BOT_SKIP_XFAIL_RE.search(body):
                    reasons.append(
                        f"anti-self-grading: added skip/xfail/only marker in tests: "
                        f"{body.strip()[:80]}"
                    )
                else:
                    pass
                if not COMMENT_ONLY_LINE_RE.match(body) and land.ASSERT_LINE_RE.search(body):
                    added_asserts += 1
                else:
                    pass
            elif line.startswith("-"):
                body = line[1:]
                if not COMMENT_ONLY_LINE_RE.match(body) and land.ASSERT_LINE_RE.search(body):
                    removed_asserts += 1
                else:
                    pass
            else:
                pass
        if added_asserts < removed_asserts:
            reasons.append(
                f"anti-self-grading: test assertion count decreased "
                f"(added={added_asserts} < removed={removed_asserts})"
            )
        else:
            pass
    else:
        pass
    return reasons


def check_privacy_hygiene(
    repo: Path,
    diff_base: str,
    head_ref: str,
    entries: list[ChangedEntry],
) -> list[str]:
    """Block private/local files and hardcoded local home paths across all changed files."""
    violations: list[str] = []
    seen_msgs: set[str] = set()
    scan_paths: list[str] = []

    def _add(msg: str) -> None:
        if msg not in seen_msgs:
            seen_msgs.add(msg)
            violations.append(msg)
        else:
            pass

    for entry in entries:
        if not entry.status.startswith("D"):
            if PRIVATE_TRACKED_PATH_RE.search(entry.new_path):
                _add(f"privacy hygiene: forbidden private/local path: {entry.new_path}")
            else:
                pass
            scan_paths.append(entry.new_path)
        else:
            pass

    if scan_paths:
        dedup_paths = list(dict.fromkeys(scan_paths))
        diff_text = _git(
            repo,
            "-c",
            "core.quotePath=false",
            "diff",
            "--no-renames",
            "--unified=0",
            f"{diff_base}..{head_ref}",
            "--",
            *dedup_paths,
        ).stdout
        current_file = "<unknown>"
        flagged_files: set[str] = set()
        for line in diff_text.splitlines():
            if line.startswith("+++ b/"):
                current_file = line[6:]
            elif line.startswith("+++") or line.startswith("---"):
                continue
            elif line.startswith("+"):
                body = line[1:]
                if current_file not in flagged_files and LOCAL_HOME_PATH_RE.search(body):
                    flagged_files.add(current_file)
                    _add(
                        f"privacy hygiene: hardcoded local home path in {current_file}: "
                        f"{body.strip()[:80]}"
                    )
                else:
                    pass
            else:
                pass
    else:
        pass
    return violations


def check_pr_size(
    entries: list[ChangedEntry],
    numstats: list[NumstatEntry],
    *,
    max_files: int,
    max_net_prod_lines: int = MAX_NET_ADDED_PROD_LINES,
    max_net_test_lines: int = MAX_NET_ADDED_TEST_LINES,
    max_net_lines: int | None = None,
    land: Any,
) -> tuple[dict[str, int], list[str]]:
    """Enforce max files and split net-added prod vs test LOC caps (excluding schema/fixtures)."""
    effective_prod_cap = max_net_lines if max_net_lines is not None else max_net_prod_lines
    counted_files = [
        e for e in entries if not _is_size_excluded_entry(e.old_path, e.new_path, land)
    ]
    excluded_fixture_files = [
        e for e in entries if _is_golden_fixture_entry(e.old_path, e.new_path, land)
    ]
    prod_added = 0
    prod_deleted = 0
    test_added = 0
    test_deleted = 0
    for stat in numstats:
        if _is_size_excluded_entry(stat.old_path, stat.new_path, land):
            continue
        elif _is_test_cap_entry(stat.old_path, stat.new_path, land):
            test_added += stat.added
            test_deleted += stat.deleted
        else:
            prod_added += stat.added
            prod_deleted += stat.deleted

    net_added_prod = prod_added - prod_deleted
    net_added_test = test_added - test_deleted
    added_lines = prod_added + test_added
    deleted_lines = prod_deleted + test_deleted
    net_added = added_lines - deleted_lines

    violations: list[str] = []
    if len(counted_files) > max_files:
        violations.append(
            f"oversized PR: {len(counted_files)} files changed > limit {max_files} "
            "(excluding generated OpenAPI/TS schema and golden fixtures)"
        )
    else:
        pass
    if net_added_prod > effective_prod_cap:
        violations.append(
            f"oversized PR: net added prod lines {net_added_prod} > limit {effective_prod_cap} "
            f"(added={prod_added}, deleted={prod_deleted}, "
            "excluding tests, generated OpenAPI/TS schema, and golden fixtures)"
        )
    else:
        pass
    if net_added_test > max_net_test_lines:
        violations.append(
            f"oversized PR: net added test lines {net_added_test} > limit {max_net_test_lines} "
            f"(added={test_added}, deleted={test_deleted}, excluding golden fixtures)"
        )
    else:
        pass
    metrics = {
        "counted_file_count": len(counted_files),
        "excluded_fixture_file_count": len(excluded_fixture_files),
        "added_lines": added_lines,
        "deleted_lines": deleted_lines,
        "net_added_lines": net_added,
        "prod_added_lines": prod_added,
        "prod_deleted_lines": prod_deleted,
        "net_added_prod_lines": net_added_prod,
        "test_added_lines": test_added,
        "test_deleted_lines": test_deleted,
        "net_added_test_lines": net_added_test,
    }
    return metrics, violations


def extract_linked_issues(
    pr_body: str,
    head_ref: str,
    *,
    repo_slug: str = "",
) -> tuple[list[int], list[str]]:
    """Extract linked issue numbers from PR body and `agent/issue-<n>` branch name."""
    body_issues: list[int] = []
    violations: list[str] = []
    norm_repo = repo_slug.strip().lower()

    for pattern in (ISSUE_LINK_HASH_RE, ISSUE_LINK_URL_RE):
        for match in pattern.finditer(pr_body or ""):
            slug = (match.group("slug") or "").strip().lower()
            num = int(match.group("num"))
            if slug and (not norm_repo or slug != norm_repo):
                violations.append(
                    f"linked issue #{num} points to external repository {slug!r} "
                    f"(expected {norm_repo or '<current-repo>'!r})"
                )
            else:
                if num not in body_issues:
                    body_issues.append(num)
                else:
                    pass

    branch_issue: int | None = None
    branch_match = AGENT_BRANCH_ISSUE_RE.match(head_ref.strip())
    if branch_match is not None:
        branch_issue = int(branch_match.group(1))
    else:
        pass

    combined: list[int] = list(body_issues)
    if branch_issue is not None:
        if body_issues and branch_issue not in body_issues:
            violations.append(
                f"branch {head_ref!r} references issue #{branch_issue}, "
                f"which does not match PR body linked issues {body_issues}"
            )
        else:
            pass
        if branch_issue not in combined:
            combined.append(branch_issue)
        else:
            pass
    else:
        pass

    if not combined and not violations:
        violations.append(
            "missing linked issue reference (expected e.g. 'Fixes #<n>' in PR body "
            "or 'agent/issue-<n>' branch name)"
        )
    else:
        pass
    return combined, violations


def fetch_github_issue(
    repo_slug: str,
    issue_number: int,
    *,
    token: str | None = None,
    api_base: str = "https://api.github.com",
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Fetch a GitHub Issue payload via REST API using Python stdlib only."""
    slug = repo_slug.strip()
    if not REPO_SLUG_RE.match(slug):
        raise GuardError(f"invalid GitHub repository slug: {repo_slug!r}")
    else:
        pass
    url = f"{api_base.rstrip('/')}/repos/{slug}/issues/{issue_number}"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "tradingboard-bot-pr-guard",
    }
    if token and token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"
    else:
        pass
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise GuardError(f"GitHub API returned HTTP {exc.code} for issue #{issue_number}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, UnicodeDecodeError) as exc:
        raise GuardError(f"failed to fetch GitHub issue #{issue_number}: {exc}") from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GuardError(f"invalid JSON from GitHub API for issue #{issue_number}: {exc}") from exc
    if not isinstance(payload, dict):
        raise GuardError(f"unexpected non-object JSON for issue #{issue_number}")
    else:
        pass
    return payload


def _load_issue_fixture(path: Path) -> Callable[[int], dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GuardError(f"unable to read --issue-json ({path}): {exc}") from exc
    if not isinstance(raw, dict):
        raise GuardError(f"--issue-json ({path}) must contain a JSON object")
    else:
        pass

    def _lookup(issue_number: int) -> dict[str, Any]:
        key = str(issue_number)
        if key in raw and isinstance(raw[key], dict):
            return raw[key]
        elif "user" in raw or "labels" in raw or "number" in raw:
            num = raw.get("number")
            if num is None or num == issue_number:
                return raw
            else:
                raise GuardError(
                    f"issue #{issue_number} not found in {path} (fixture contains #{num})"
                )
        else:
            raise GuardError(f"issue #{issue_number} not found in {path}")

    return _lookup


def _parse_optional_bot_id(raw: str | int | None) -> int | None:
    if raw is None:
        return None
    elif isinstance(raw, bool):
        raise GuardError(f"invalid trusted proposal bot ID: {raw!r}")
    elif isinstance(raw, int):
        if raw > 0:
            return raw
        else:
            raise GuardError(f"trusted proposal bot ID must be positive, got {raw!r}")
    else:
        text = raw.strip()
        if not text:
            return None
        elif not text.isdigit() or int(text) <= 0:
            raise GuardError(f"invalid TB_TRUSTED_PROPOSAL_BOT_ID: {raw!r}")
        else:
            return int(text)


def is_label_currently_applied_by_owner(
    events: Sequence[dict[str, Any]], *, required_label: str, owner_id: int
) -> tuple[bool, str]:
    """Verify the MOST recent labeled/unlabeled event for `required_label` is labeled by owner."""
    latest_event_type: str | None = None
    latest_actor_id: Any = None
    for event in events:
        if not isinstance(event, dict):
            continue
        else:
            pass
        ev_type = event.get("event")
        if ev_type not in {"labeled", "unlabeled"}:
            continue
        else:
            pass
        lbl = event.get("label")
        lbl_name = lbl.get("name") if isinstance(lbl, dict) else None
        if lbl_name != required_label:
            continue
        else:
            pass
        latest_event_type = str(ev_type)
        actor = event.get("actor")
        latest_actor_id = actor.get("id") if isinstance(actor, dict) else None

    if latest_event_type is None:
        return False, f"no labeled/unlabeled event found for {required_label!r}"
    elif latest_event_type != "labeled":
        return (
            False,
            f"most recent {required_label!r} event is {latest_event_type!r}, not 'labeled'",
        )
    elif not _is_valid_numeric_id(latest_actor_id) or latest_actor_id != owner_id:
        return (
            False,
            (
                f"most recent {required_label!r} label actor ID {latest_actor_id!r} "
                f"!= required owner ID {owner_id}"
            ),
        )
    else:
        return True, "ok"


def fetch_github_issue_events(
    repo_slug: str,
    issue_number: int,
    *,
    token: str | None = None,
    api_base: str = DEFAULT_API_BASE,
    timeout: float = 15.0,
    opener: Any = None,
    max_pages: int = DEFAULT_MAX_EVENT_PAGES,
) -> list[dict[str, Any]]:
    """Fetch paginated GitHub Issue events via REST API with same-origin redirect guard."""
    slug = repo_slug.strip()
    if not REPO_SLUG_RE.match(slug):
        raise GuardError(f"invalid GitHub repository slug: {repo_slug!r}")
    else:
        pass
    base = api_base.rstrip("/")
    next_target: str | None = f"{base}/repos/{slug}/issues/{issue_number}/events?per_page=100"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "tradingboard-bot-pr-guard",
    }
    if token and token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"
    else:
        pass
    url_open = opener if opener is not None else urllib.request.urlopen
    events: list[dict[str, Any]] = []
    pages = 0
    while next_target is not None and pages < max_pages:
        if not next_target.startswith(f"{base}/"):
            raise GuardError(f"refusing off-origin GitHub events redirect URL: {next_target!r}")
        else:
            pass
        req = urllib.request.Request(next_target, headers=headers, method="GET")
        try:
            with url_open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                resp_headers = (
                    {str(k).lower(): str(v) for k, v in resp.headers.items()}
                    if getattr(resp, "headers", None) is not None
                    else {}
                )
        except urllib.error.HTTPError as exc:
            raise GuardError(
                f"GitHub API returned HTTP {exc.code} for issue #{issue_number} events"
            ) from exc
        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
            UnicodeDecodeError,
        ) as exc:
            raise GuardError(f"failed to fetch GitHub issue #{issue_number} events: {exc}") from exc
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise GuardError(
                f"invalid JSON from GitHub API for issue #{issue_number} events: {exc}"
            ) from exc
        if not isinstance(payload, list):
            raise GuardError(f"unexpected non-list JSON for issue #{issue_number} events")
        else:
            events.extend(item for item in payload if isinstance(item, dict))
        link_match = NEXT_LINK_RE.search(resp_headers.get("link", ""))
        next_target = link_match.group(1) if link_match is not None else None
        pages += 1
    if next_target is not None:
        raise GuardError(
            f"GitHub API pagination truncated for issue #{issue_number} events "
            f"after {max_pages} pages (fail-closed)"
        )
    else:
        pass
    return events


def _load_issue_events_fixture(path: Path) -> Callable[[int], list[dict[str, Any]]]:
    issue_lookup = _load_issue_fixture(path)

    def _lookup_events(issue_number: int) -> list[dict[str, Any]]:
        payload = issue_lookup(issue_number)
        events = payload.get("events")
        if not isinstance(events, list):
            raise GuardError(f"issue #{issue_number} missing 'events' list in fixture {path}")
        else:
            return [item for item in events if isinstance(item, dict)]

    return _lookup_events


def validate_linked_issues(
    pr_body: str,
    head_ref: str,
    *,
    repo_slug: str,
    owner_id: int,
    required_label: str,
    issue_fetcher: Callable[[int], dict[str, Any]],
    trusted_proposal_bot_id: int | None = None,
    issue_events_fetcher: Callable[[int], list[dict[str, Any]]] | None = None,
) -> tuple[list[int], list[str]]:
    """Validate linked issue provenance under Owner-only or Mode 2B dual-label + actor rules."""
    issue_numbers, violations = extract_linked_issues(pr_body, head_ref, repo_slug=repo_slug)
    bot_id = _parse_optional_bot_id(trusted_proposal_bot_id)
    for num in issue_numbers:
        try:
            payload = issue_fetcher(num)
        except GuardError as exc:
            violations.append(f"linked issue #{num} verification failed: {exc}")
            continue
        if "pull_request" in payload:
            violations.append(f"linked reference #{num} is a pull request, not an authorized issue")
            continue
        else:
            pass
        user = payload.get("user")
        author_id = user.get("id") if isinstance(user, dict) else None
        labels_raw = payload.get("labels")
        label_names: set[str] = set()
        if isinstance(labels_raw, list):
            for lbl in labels_raw:
                if isinstance(lbl, dict) and isinstance(lbl.get("name"), str):
                    label_names.add(lbl["name"])
                else:
                    pass
        else:
            pass

        is_owner = _is_valid_numeric_id(author_id) and author_id == owner_id
        is_trusted_bot = (
            bot_id is not None and _is_valid_numeric_id(author_id) and author_id == bot_id
        )
        if is_owner:
            if required_label not in label_names:
                violations.append(
                    f"linked issue #{num} missing required label {required_label!r} "
                    f"(found: {sorted(label_names)})"
                )
            else:
                pass
        elif is_trusted_bot:
            if PROPOSAL_LABEL not in label_names:
                violations.append(
                    f"linked Mode 2B issue #{num} missing required proposal label "
                    f"{PROPOSAL_LABEL!r} (found: {sorted(label_names)})"
                )
            else:
                pass
            if required_label not in label_names:
                violations.append(
                    f"linked issue #{num} missing required label {required_label!r} "
                    f"(found: {sorted(label_names)})"
                )
            else:
                pass
            if issue_events_fetcher is None:
                violations.append(
                    f"linked Mode 2B issue #{num} missing issue_events_fetcher to verify "
                    f"{required_label!r} actor (fail-closed)"
                )
            else:
                try:
                    events = issue_events_fetcher(num)
                except GuardError as exc:
                    violations.append(
                        f"linked Mode 2B issue #{num} events verification failed: {exc}"
                    )
                else:
                    actor_ok, actor_reason = is_label_currently_applied_by_owner(
                        events, required_label=required_label, owner_id=owner_id
                    )
                    if not actor_ok:
                        violations.append(f"linked Mode 2B issue #{num} rejected: {actor_reason}")
                    else:
                        pass
        else:
            violations.append(
                f"linked issue #{num} author numeric ID {author_id!r} != required owner ID "
                f"{owner_id}"
            )
            if required_label not in label_names:
                violations.append(
                    f"linked issue #{num} missing required label {required_label!r} "
                    f"(found: {sorted(label_names)})"
                )
            else:
                pass
    return issue_numbers, violations


def evaluate_pr_guard(
    repo: Path,
    *,
    base_ref: str,
    head_ref_commit: str,
    head_branch: str,
    author_id: int | None = None,
    author_login: str = "",
    author_type: str = "",
    sender_id: int | None = None,
    sender_login: str = "",
    sender_type: str = "",
    head_repo_slug: str = "",
    pr_body: str = "",
    repo_slug: str = "",
    owner_id: int = REQUIRED_OWNER_ID,
    exempt_human_ids: Sequence[int] | set[int] | None = None,
    required_label: str = REQUIRED_ISSUE_LABEL,
    max_files: int = MAX_CHANGED_FILES,
    max_net_lines: int | None = None,
    max_net_prod_lines: int = MAX_NET_ADDED_PROD_LINES,
    max_net_test_lines: int = MAX_NET_ADDED_TEST_LINES,
    force: bool = False,
    tier_map_path: Path | None = None,
    issue_fetcher: Callable[[int], dict[str, Any]] | None = None,
    trusted_proposal_bot_id: int | None = None,
    issue_events_fetcher: Callable[[int], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Evaluate all bot/agent PR guardrails (fail-closed) and return a structured verdict report."""
    effective_exempt_ids: Sequence[int] | set[int] = (
        (owner_id,) if exempt_human_ids is None else exempt_human_ids
    )
    if force:
        exempt = False
        decision_reason = "forced enforcement via --force"
    else:
        exempt, decision_reason = is_exempt_human_pr(
            head_ref=head_branch,
            author_id=author_id,
            author_login=author_login,
            author_type=author_type,
            sender_id=sender_id,
            sender_login=sender_login,
            sender_type=sender_type,
            head_repo_slug=head_repo_slug,
            repo_slug=repo_slug,
            exempt_human_ids=effective_exempt_ids,
        )
    if exempt:
        return {
            "status": "SKIPPED",
            "reason": decision_reason,
            "branch": head_branch,
            "author": author_login,
            "author_id": author_id,
            "author_type": author_type,
            "sender": sender_login,
            "sender_id": sender_id,
            "sender_type": sender_type,
            "head_repo_slug": head_repo_slug,
            "violations": [],
        }
    else:
        pass

    land = _load_land_module()
    tmap = _load_tier_map(repo, base_ref, tier_map_path, land)

    base_sha = _git(repo, "rev-parse", base_ref).stdout.strip()
    head_sha = _git(repo, "rev-parse", head_ref_commit).stdout.strip()
    diff_base = _git(repo, "merge-base", base_sha, head_sha).stdout.strip()

    ns_raw = _git(
        repo,
        "-c",
        "core.quotePath=false",
        "diff",
        "--name-status",
        "-z",
        f"{diff_base}..{head_sha}",
    ).stdout
    entries = parse_name_status_z(ns_raw)

    violations: list[str] = []
    if not _is_agent_branch(head_branch):
        violations.append(
            f"non-exempt PR must use an 'agent/*' head branch (got {head_branch!r}); "
            "bot/machine accounts are restricted to agent/**"
        )
    else:
        pass
    if not entries:
        violations.append("empty diff: no changed files between base and head")
    else:
        pass

    violations.extend(check_forbidden_paths(entries, tmap, land))
    violations.extend(check_anti_self_grading(repo, diff_base, head_sha, entries, land))
    violations.extend(check_privacy_hygiene(repo, diff_base, head_sha, entries))

    numstat_raw = _git(
        repo,
        "-c",
        "core.quotePath=false",
        "diff",
        "--numstat",
        "-z",
        f"{diff_base}..{head_sha}",
    ).stdout
    numstats = parse_numstat_z(numstat_raw)
    size_metrics, size_violations = check_pr_size(
        entries,
        numstats,
        max_files=max_files,
        max_net_prod_lines=max_net_prod_lines,
        max_net_test_lines=max_net_test_lines,
        max_net_lines=max_net_lines,
        land=land,
    )
    violations.extend(size_violations)

    if issue_fetcher is None:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")

        def _default_fetcher(num: int) -> dict[str, Any]:
            return fetch_github_issue(repo_slug, num, token=token)

        active_fetcher = _default_fetcher
        if issue_events_fetcher is None:

            def _default_events_fetcher(num: int) -> list[dict[str, Any]]:
                return fetch_github_issue_events(repo_slug, num, token=token)

            active_events_fetcher: Callable[[int], list[dict[str, Any]]] | None = (
                _default_events_fetcher
            )
        else:
            active_events_fetcher = issue_events_fetcher
    else:
        active_fetcher = issue_fetcher
        active_events_fetcher = issue_events_fetcher

    linked_issues, issue_violations = validate_linked_issues(
        pr_body,
        head_branch,
        repo_slug=repo_slug,
        owner_id=owner_id,
        required_label=required_label,
        issue_fetcher=active_fetcher,
        trusted_proposal_bot_id=trusted_proposal_bot_id,
        issue_events_fetcher=active_events_fetcher,
    )
    violations.extend(issue_violations)

    changed_paths = [
        e.new_path if e.old_path == e.new_path else f"{e.old_path} -> {e.new_path}" for e in entries
    ]
    return {
        "status": "BLOCKED" if violations else "PASS",
        "enforcement_reason": decision_reason,
        "branch": head_branch,
        "author": author_login,
        "author_id": author_id,
        "author_type": author_type,
        "sender": sender_login,
        "sender_id": sender_id,
        "sender_type": sender_type,
        "head_repo_slug": head_repo_slug,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "diff_base": diff_base,
        "changed_files": changed_paths,
        **size_metrics,
        "linked_issues": linked_issues,
        "violations": violations,
    }


def _load_event_metadata(event_path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(event_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GuardError(f"unable to read --event-path ({event_path}): {exc}") from exc
    if not isinstance(payload, dict):
        raise GuardError(f"--event-path ({event_path}) must be a JSON object")
    else:
        pass
    pr = payload.get("pull_request")
    if not isinstance(pr, dict):
        raise GuardError("GitHub event JSON missing `pull_request` object")
    else:
        pass
    base = pr.get("base") if isinstance(pr.get("base"), dict) else {}
    head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
    head_repo = head.get("repo") if isinstance(head.get("repo"), dict) else {}
    user = pr.get("user") if isinstance(pr.get("user"), dict) else {}
    sender = payload.get("sender") if isinstance(payload.get("sender"), dict) else {}
    repo = payload.get("repository") if isinstance(payload.get("repository"), dict) else {}
    raw_author_id = user.get("id")
    raw_sender_id = sender.get("id")
    return {
        "base": _str_field(base, "sha"),
        "head": _str_field(head, "sha"),
        "head_ref": _str_field(head, "ref"),
        "head_repo_slug": _str_field(head_repo, "full_name"),
        "author_id": raw_author_id if _is_valid_numeric_id(raw_author_id) else None,
        "author_login": _str_field(user, "login"),
        "author_type": _str_field(user, "type"),
        "sender_id": raw_sender_id if _is_valid_numeric_id(raw_sender_id) else None,
        "sender_login": _str_field(sender, "login"),
        "sender_type": _str_field(sender, "type"),
        "pr_body": _str_field(pr, "body"),
        "repo_slug": _str_field(repo, "full_name"),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--event-path", type=Path, default=None)
    parser.add_argument("--base", default=None, help="Base commit/ref (e.g. main or base SHA)")
    parser.add_argument("--head", default=None, help="Head commit/ref (e.g. HEAD or head SHA)")
    parser.add_argument("--head-ref", default=None, help="PR head branch name (e.g. agent/issue-1)")
    parser.add_argument("--head-repo-slug", default=None, help="PR head repository owner/repo slug")
    parser.add_argument("--author-id", type=int, default=None, help="PR author numeric GitHub ID")
    parser.add_argument("--author-login", default=None)
    parser.add_argument("--author-type", default=None)
    parser.add_argument(
        "--sender-id", type=int, default=None, help="Event sender numeric GitHub ID"
    )
    parser.add_argument("--sender-login", default=None)
    parser.add_argument("--sender-type", default=None)
    parser.add_argument("--pr-body", default=None)
    parser.add_argument("--repo-slug", default=None, help="GitHub owner/repo slug")
    parser.add_argument("--issue-json", type=Path, default=None, help="Offline issue JSON fixture")
    parser.add_argument("--tier-map", type=Path, default=None, help="Override tier-map.yaml path")
    parser.add_argument("--owner-id", type=int, default=REQUIRED_OWNER_ID)
    parser.add_argument(
        "--trusted-proposal-bot-id",
        default=os.environ.get("TB_TRUSTED_PROPOSAL_BOT_ID", ""),
        help="Optional numeric bot ID allowed under Mode 2B (default: disabled / Owner-only)",
    )
    parser.add_argument(
        "--exempt-human-id",
        dest="exempt_human_ids",
        action="append",
        type=int,
        default=None,
        help=(
            "Explicit numeric GitHub user ID exempted as a human owner on non-agent branches "
            "(repeatable; defaults to --owner-id)"
        ),
    )
    parser.add_argument("--required-label", default=REQUIRED_ISSUE_LABEL)
    parser.add_argument("--max-files", type=int, default=MAX_CHANGED_FILES)
    parser.add_argument(
        "--max-net-lines",
        type=int,
        default=None,
        help="Deprecated alias overriding --max-net-prod-lines",
    )
    parser.add_argument("--max-net-prod-lines", type=int, default=MAX_NET_ADDED_PROD_LINES)
    parser.add_argument("--max-net-test-lines", type=int, default=MAX_NET_ADDED_TEST_LINES)
    parser.add_argument(
        "--force", action="store_true", help="Always enforce regardless of identity"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        meta: dict[str, Any] = {}
        if args.event_path is not None:
            meta = _load_event_metadata(args.event_path)
        else:
            pass
        base_ref = args.base if args.base is not None else meta.get("base", "")
        head_commit = args.head if args.head is not None else meta.get("head", "")
        head_branch = args.head_ref if args.head_ref is not None else meta.get("head_ref", "")
        head_repo_slug = (
            args.head_repo_slug
            if args.head_repo_slug is not None
            else meta.get("head_repo_slug", "")
        )
        author_id = args.author_id if args.author_id is not None else meta.get("author_id")
        author_login = (
            args.author_login if args.author_login is not None else meta.get("author_login", "")
        )
        author_type = (
            args.author_type if args.author_type is not None else meta.get("author_type", "")
        )
        sender_id = args.sender_id if args.sender_id is not None else meta.get("sender_id")
        sender_login = (
            args.sender_login if args.sender_login is not None else meta.get("sender_login", "")
        )
        sender_type = (
            args.sender_type if args.sender_type is not None else meta.get("sender_type", "")
        )
        pr_body = args.pr_body if args.pr_body is not None else meta.get("pr_body", "")
        repo_slug = args.repo_slug if args.repo_slug is not None else meta.get("repo_slug", "")

        if not base_ref or not head_commit:
            raise GuardError("both --base and --head (or --event-path) are required")
        else:
            pass

        trusted_bot_id = _parse_optional_bot_id(args.trusted_proposal_bot_id)
        fetcher = _load_issue_fixture(args.issue_json) if args.issue_json is not None else None
        events_fetcher = (
            _load_issue_events_fixture(args.issue_json) if args.issue_json is not None else None
        )
        report = evaluate_pr_guard(
            args.repo.resolve(),
            base_ref=base_ref,
            head_ref_commit=head_commit,
            head_branch=head_branch,
            author_id=author_id,
            author_login=author_login,
            author_type=author_type,
            sender_id=sender_id,
            sender_login=sender_login,
            sender_type=sender_type,
            head_repo_slug=head_repo_slug,
            pr_body=pr_body,
            repo_slug=repo_slug,
            owner_id=args.owner_id,
            exempt_human_ids=args.exempt_human_ids,
            required_label=args.required_label,
            max_files=args.max_files,
            max_net_lines=args.max_net_lines,
            max_net_prod_lines=args.max_net_prod_lines,
            max_net_test_lines=args.max_net_test_lines,
            force=args.force,
            tier_map_path=args.tier_map,
            issue_fetcher=fetcher,
            trusted_proposal_bot_id=trusted_bot_id,
            issue_events_fetcher=events_fetcher,
        )
    except GuardError as exc:
        print(f"bot-path-guard: ERROR: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(report, indent=2, ensure_ascii=False))
    if report["status"] == "BLOCKED":
        print(
            f"bot-path-guard: BLOCKED ({len(report['violations'])} violation(s)):",
            file=sys.stderr,
        )
        for reason in report["violations"]:
            print(f"  - {reason}", file=sys.stderr)
        return 1
    else:
        return 0


if __name__ == "__main__":
    sys.exit(main())
else:
    pass
