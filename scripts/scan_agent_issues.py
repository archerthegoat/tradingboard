#!/usr/bin/env python3
"""High-signal read-only tech-debt & test-gap scanner for Mode B (`scripts/scan_agent_issues.py`).

Scans git-tracked repository files strictly excluding all Mode B forbidden paths
(`gate_infra`, `T1`, `backend/app/domain/**`, dependency lockfiles, `docs/PRD.md`,
generated schemas, golden fixtures) and governance hot-file serial locks for concrete,
bounded T2/T3 candidate tasks ranked by surgical actionability:
1. `oxlint_warning` (94-99): concrete linter diagnostics with exact rule code & message.
2. `todo_shortcut_comment` (92-96): explicit developer `TODO`/`FIXME`/`shortcut:` notes.
3. `missing_unit_test` (80-88): bounded untested runtime modules verified via AST import
   scanning (excluding pure-type `*Types.ts`, 0-`def` Pydantic model files, and private
   `_*` submodules already covered through their public facade).
4. `large_file_refactor` (65-74, demoted): oversized safe modules ONLY when a cohesive,
   bounded AST pure-helper cluster (`>= 3` helpers, `30..180` LOC) is identified; excludes
   pure schema/dict files (`schemas.py`, `*_models.py`, `contracts.py`) and hot-file locks.

Read-only by default: emits a deterministic Markdown or JSON digest with copy-pasteable
1-click Owner `gh issue create` commands (Owner authorship is required for `agent-ok`
dispatch by both `mode_b_worker.py` and `check_bot_pr_guard.py`). Pure Python 3.12 stdlib.
"""

from __future__ import annotations

import argparse
import ast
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
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

LARGE_FILE_LOC_THRESHOLD = 600
MIN_TEST_GAP_LOC = 80
MIN_CLUSTER_FUNCS = 3
MIN_CLUSTER_LOC = 30
MAX_CLUSTER_LOC = 180
DEFAULT_LIMIT = 10
DEFAULT_DRAFT_LABELS: tuple[str, ...] = ("agent-candidate",)
FORBIDDEN_DRAFT_LABELS: frozenset[str] = frozenset({"agent-ok"})
DEFAULT_API_BASE = "https://api.github.com"

TODO_COMMENT_RE = re.compile(
    r"(?:#|//)\s*(TODO|FIXME|shortcut)\s*[:(]?\s*(.+?)\s*$",
    re.IGNORECASE,
)
REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REMOTE_SLUG_RE = re.compile(r"github\.com[:/](?P<slug>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$")

# Governance §4.3 hot-file serial locks — never target for autonomous Mode B refactors.
HOT_FILE_LOCK_PATHS: frozenset[str] = frozenset(
    {
        "backend/app/db.py",
        "backend/app/schema.sql",
        "backend/app/schema_latest.sql",
        "backend/app/main.py",
        "backend/app/data/store.py",
        "backend/app/cli/__init__.py",
        "openapi.json",
        "frontend/src/api/schema.d.ts",
        "backend/pyproject.toml",
    }
)
NON_REFACTOR_FILENAMES: frozenset[str] = frozenset(
    {"schemas.py", "contracts.py", "queries.ts", "types.ts", "types.tsx"}
)
SKIP_TEST_GAP_NAMES: frozenset[str] = frozenset(
    {
        "__init__.py",
        "__main__.py",
        "main.py",
        "main.tsx",
        "App.tsx",
        "index.ts",
        "index.tsx",
        "types.ts",
        "types.tsx",
        "vite-env.d.ts",
        "test-setup.ts",
    }
)

PY_IO_ARG_NAMES: frozenset[str] = frozenset(
    {"conn", "db", "session", "request", "client", "app", "router", "response"}
)
PY_MODEL_BASES: frozenset[str] = frozenset(
    {"BaseModel", "_StrictModel", "TypedDict", "Enum", "IntEnum", "StrEnum"}
)

TS_IMPORT_RE = re.compile(
    r"""(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"](?P<spec>[^'"]+)['"]"""
    r"""|import\(\s*['"](?P<dyn>[^'"]+)['"]\s*\)"""
)
TS_RUNTIME_DECL_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|const|let|var|class|enum)\b"
)
TS_HELPER_FN_RE = re.compile(
    r"^(?:export\s+)?(?:async\s+)?function\s+(?P<name>[a-z][A-Za-z0-9_]*)\s*\("
)
CAMEL_PREFIX_RE = re.compile(r"^([a-z]+)")

AUTHORSHIP_WARNING = (
    "WARNING: --create-draft opens issues under the caller's GitHub identity. "
    "Both scripts/mode_b_worker.py and scripts/check_bot_pr_guard.py require Owner authorship "
    "(issue.user.id == owner_id); issues created by a GitHub App [bot] or non-Owner token "
    "will be permanently rejected ('author_not_owner') even after applying 'agent-ok'. "
    "Prefer using the default read-only digest's 1-click Owner 'gh issue create' commands."
)


class ScannerError(RuntimeError):
    """Raised when the read-only issue scanner encounters an invalid state."""


@dataclass(frozen=True)
class IssueCandidate:
    id: str
    category: str
    path: str
    tier: str
    score: int
    title: str
    summary: str
    evidence: list[str]
    acceptance_criteria: list[str]
    draft_body: str
    owner_gh_command: str


@dataclass(frozen=True)
class HelperCluster:
    prefix: str
    functions: list[tuple[str, int, int, int]]
    total_loc: int


def _load_sibling_module(mod_name: str, filename: str) -> Any:
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    else:
        pass
    target = Path(__file__).resolve().parent / filename
    spec = importlib.util.spec_from_file_location(mod_name, target)
    if spec is None or spec.loader is None:
        raise ScannerError(f"unable to load sibling module {target}")
    else:
        pass
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _git_ls_files(repo: Path) -> list[str]:
    res = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotePath=false", "ls-files", "-z"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        detail = (res.stderr or res.stdout).strip()
        raise ScannerError(f"git ls-files failed in {repo}: {detail}")
    else:
        pass
    return [tok for tok in res.stdout.split("\x00") if tok]


def _infer_repo_slug(repo: Path) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=False,
    )
    match = REMOTE_SLUG_RE.search(res.stdout.strip()) if res.returncode == 0 else None
    return match.group("slug") if match is not None else ""


def is_bot_safe_path(rel_path: str, tmap: Any, land: Any, guard: Any) -> bool:
    """Return True iff `rel_path` is strictly writable under Mode B `check_bot_pr_guard.py`."""
    blocked_groups = (
        tmap.gate_infra,
        tmap.tiers["T1"],
        guard.DOMAIN_GUARD_PATTERNS,
        guard.DEPENDENCY_FILE_PATTERNS,
        guard.PROTECTED_DOC_PATTERNS,
        guard.GENERATED_SCHEMA_PATTERNS,
        guard.GOLDEN_FIXTURE_PATTERNS,
    )
    return not any(land.matches_any(rel_path, patterns) for patterns in blocked_groups)


def _is_source_code_path(rel_path: str) -> bool:
    if rel_path.startswith("backend/app/") and rel_path.endswith(".py"):
        return True
    elif rel_path.startswith("frontend/src/") and rel_path.endswith((".ts", ".tsx")):
        return not rel_path.endswith(".d.ts")
    else:
        return False


def _is_test_path(rel_path: str, land: Any) -> bool:
    return bool(land.matches_any(rel_path, land.TEST_FILE_PATTERNS))


def _is_pure_type_ts_path(rel_path: str, lines: list[str]) -> bool:
    p = Path(rel_path)
    stem_lower = p.stem.lower()
    if p.name.endswith(".d.ts") or stem_lower == "types" or stem_lower.endswith("types"):
        return True
    else:
        pass
    has_runtime = any(TS_RUNTIME_DECL_RE.match(line) for line in lines)
    return not has_runtime


def _is_schema_or_model_py_path(rel_path: str) -> bool:
    p = Path(rel_path)
    return (
        p.name in NON_REFACTOR_FILENAMES
        or p.stem.endswith("_models")
        or p.stem.endswith("_schemas")
    )


def _parse_py_ast(path: Path) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError):
        return None


def _count_py_executable_defs(tree: ast.Module) -> int:
    """Count top-level functions and non-dunder methods on non-Pydantic/non-Enum classes."""
    count = 0
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            count += 1
        elif isinstance(node, ast.ClassDef):
            base_names = {
                base.id
                if isinstance(base, ast.Name)
                else (base.attr if isinstance(base, ast.Attribute) else "")
                for base in node.bases
            }
            if base_names & PY_MODEL_BASES:
                continue
            else:
                pass
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and not (
                    child.name.startswith("__") and child.name.endswith("__")
                ):
                    count += 1
                else:
                    pass
        else:
            pass
    return count


def _candidate_id(category: str, rel_path: str) -> str:
    digest = hashlib.sha256(f"{category}:{rel_path}".encode()).hexdigest()[:10]
    return f"cand-{digest}"


def _build_owner_gh_command(*, title: str, draft_body: str, repo_slug: str = "") -> str:
    repo_flag = f" --repo {shlex.quote(repo_slug)}" if REPO_SLUG_RE.match(repo_slug.strip()) else ""
    body_clean = draft_body.rstrip("\n")
    return (
        "# Run as repository Owner (append --label agent-ok to authorize immediate dispatch):\n"
        f"gh issue create{repo_flag} --title {shlex.quote(title)} "
        "--label agent-candidate --body-file - <<'TB_ISSUE_BODY'\n"
        f"{body_clean}\n"
        "TB_ISSUE_BODY"
    )


def _build_draft_body(
    *,
    cand_id: str,
    category: str,
    rel_path: str,
    summary: str,
    evidence: list[str],
    acceptance_criteria: list[str],
    target_files: list[str] | None = None,
) -> str:
    targets = target_files if target_files else [f"`{rel_path}` (plus corresponding unit tests)"]
    lines = [
        f"<!-- mode-b-scanner-id: {cand_id} -->",
        "### Goal",
        summary,
        "",
        "### Target Files",
    ]
    for item in targets:
        lines.append(f"- {item}")
    lines.extend(["", "### Evidence"])
    for item in evidence:
        lines.append(f"- {item}")
    lines.extend(["", "### Acceptance Criteria"])
    for item in acceptance_criteria:
        lines.append(f"- [ ] {item}")
    lines.extend(
        [
            "",
            "### Mode B Guard Bounds",
            "- Touch ONLY safe T2/T3 non-domain paths (`<= 8` files, `<= 200` net prod LOC, "
            "`<= 400` net test LOC) with `BARE_IF_LIMIT = 0`.",
            "- Do NOT modify `T1`, `gate_infra`, `backend/app/domain/**`, `docs/PRD.md`, or "
            "dependency lockfiles.",
            f"- Category: `{category}` | Issue MUST be authored by the repository Owner with "
            "`agent-ok` applied by the Owner.",
        ]
    )
    return "\n".join(lines) + "\n"


def _read_lines_safe(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []


def _collect_backend_ast_test_imports(repo: Path, all_tracked: list[str]) -> set[str]:
    """Parse `backend/tests/**/*.py` with AST to collect exact imported dotted module paths."""
    imported: set[str] = set()
    for rel in all_tracked:
        if not (rel.startswith("backend/tests/") and rel.endswith(".py")):
            continue
        else:
            pass
        tree = _parse_py_ast(repo / rel)
        if tree is None:
            continue
        else:
            pass
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod:
                    imported.add(mod)
                else:
                    pass
                for alias in node.names:
                    if mod and alias.name != "*":
                        imported.add(f"{mod}.{alias.name}")
                    else:
                        pass
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "import_module"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                imported.add(node.args[0].value)
            else:
                pass
    return imported


def _collect_backend_facade_covered_privates(
    repo: Path,
    all_tracked: list[str],
    imported_by_tests: set[str],
    backend_test_stems: set[str],
) -> set[str]:
    """Return dotted module paths of private `_*` modules re-exported by tested public facades."""
    covered_privates: set[str] = set()
    for rel in all_tracked:
        if not (rel.startswith("backend/app/") and rel.endswith(".py")):
            continue
        else:
            pass
        p = Path(rel)
        if p.stem.startswith("_"):
            continue
        else:
            pass
        facade_mod = rel.removeprefix("backend/").removesuffix(".py").replace("/", ".")
        pkg_mod = facade_mod.rsplit(".", 1)[0] if "." in facade_mod else ""
        facade_tested = (
            facade_mod in imported_by_tests
            or f"test_{p.stem}" in backend_test_stems
            or any(
                ts.startswith(f"test_{p.stem}_") or ts.endswith(f"_{p.stem}")
                for ts in backend_test_stems
            )
        )
        if not facade_tested:
            continue
        else:
            pass
        tree = _parse_py_ast(repo / rel)
        if tree is None:
            continue
        else:
            pass
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                target_mod = ""
                if node.level > 0 and pkg_mod:
                    target_mod = f"{pkg_mod}.{node.module}" if node.module else pkg_mod
                elif node.module:
                    target_mod = node.module
                else:
                    pass
                if target_mod and target_mod.rsplit(".", 1)[-1].startswith("_"):
                    covered_privates.add(target_mod)
                else:
                    pass
                for alias in node.names:
                    if target_mod and alias.name.startswith("_"):
                        covered_privates.add(f"{target_mod}.{alias.name}")
                    else:
                        pass
            else:
                pass
    return covered_privates


def _collect_frontend_test_imports(
    repo: Path, all_tracked: list[str], land: Any
) -> tuple[set[str], set[str]]:
    """Return `(resolved_repo_stems, imported_basenames)` referenced by frontend unit tests."""
    resolved_stems: set[str] = set()
    imported_names: set[str] = set()
    for rel in all_tracked:
        if not (rel.startswith("frontend/src/") and _is_test_path(rel, land)):
            continue
        else:
            pass
        parent_dir = posixpath.dirname(rel)
        text = "\n".join(_read_lines_safe(repo / rel))
        for match in TS_IMPORT_RE.finditer(text):
            spec = match.group("spec") or match.group("dyn") or ""
            if not spec:
                continue
            elif spec.startswith("@/"):
                joined = posixpath.normpath(f"frontend/src/{spec[2:]}")
            elif spec.startswith("."):
                joined = posixpath.normpath(posixpath.join(parent_dir, spec))
            else:
                continue
            stem = re.sub(r"\.(?:tsx?|jsx?|mjs|cjs)$", "", joined)
            resolved_stems.add(stem)
            imported_names.add(posixpath.basename(stem))
    return resolved_stems, imported_names


def _backend_module_has_test(
    *,
    rel: str,
    stem: str,
    clean_stem: str,
    mod_dotted: str,
    tracked_set: set[str],
    backend_test_stems: set[str],
    imported_by_tests: set[str],
    facade_covered_privates: set[str],
) -> bool:
    direct_test = f"backend/tests/test_{clean_stem}.py"
    alt_test = f"backend/tests/test_{stem}.py"
    if (
        direct_test in tracked_set
        or alt_test in tracked_set
        or mod_dotted in imported_by_tests
        or mod_dotted in facade_covered_privates
    ):
        return True
    else:
        pass
    # Match dedicated suite naming like `test_plumbing_domain_and_api.py` or `test_events_*.py`
    # when the test suite also imports the parent package or main CLI/screen router.
    return bool(
        len(clean_stem) >= 5
        and any(
            ts == f"test_{clean_stem}"
            or ts.startswith(f"test_{clean_stem}_")
            or ts.endswith(f"_{clean_stem}")
            or f"_{clean_stem}_" in ts
            for ts in backend_test_stems
        )
    )


def _scan_missing_tests(
    repo: Path,
    safe_source_files: list[str],
    all_tracked: list[str],
    tmap: Any,
    land: Any,
    *,
    repo_slug: str = "",
) -> list[IssueCandidate]:
    tracked_set = set(all_tracked)
    backend_test_stems = {
        Path(rel).stem
        for rel in all_tracked
        if rel.startswith("backend/tests/") and rel.endswith(".py")
    }
    imported_by_tests = _collect_backend_ast_test_imports(repo, all_tracked)
    facade_covered_privates = _collect_backend_facade_covered_privates(
        repo, all_tracked, imported_by_tests, backend_test_stems
    )
    fe_resolved_stems, _ = _collect_frontend_test_imports(repo, all_tracked, land)

    candidates: list[IssueCandidate] = []
    for rel in safe_source_files:
        if _is_test_path(rel, land) or rel in HOT_FILE_LOCK_PATHS:
            continue
        else:
            pass
        p = Path(rel)
        if p.name in SKIP_TEST_GAP_NAMES:
            continue
        else:
            pass
        lines = _read_lines_safe(repo / rel)
        loc = len(lines)
        if loc < MIN_TEST_GAP_LOC:
            continue
        else:
            pass

        has_test = False
        suggested_test = ""
        is_pure_logic = False
        if rel.startswith("frontend/src/"):
            if _is_pure_type_ts_path(rel, lines):
                continue
            else:
                pass
            stem = p.stem
            parent = p.parent.as_posix()
            rel_no_ext = f"{parent}/{stem}"
            siblings = (
                f"{parent}/{stem}.test.ts",
                f"{parent}/{stem}.test.tsx",
                f"{parent}/{stem}.spec.ts",
                f"{parent}/{stem}.spec.tsx",
            )
            if any(s in tracked_set for s in siblings) or rel_no_ext in fe_resolved_stems:
                has_test = True
            else:
                suggested_test = f"{parent}/{stem}.test.{p.suffix.lstrip('.')}"
                is_pure_logic = p.suffix == ".ts"
        elif rel.startswith("backend/app/"):
            if _is_schema_or_model_py_path(rel):
                continue
            else:
                pass
            tree = _parse_py_ast(repo / rel)
            if tree is None or _count_py_executable_defs(tree) == 0:
                continue
            else:
                pass
            stem = p.stem
            clean_stem = stem.lstrip("_") or stem
            mod_dotted = rel.removeprefix("backend/").removesuffix(".py").replace("/", ".")
            if _backend_module_has_test(
                rel=rel,
                stem=stem,
                clean_stem=clean_stem,
                mod_dotted=mod_dotted,
                tracked_set=tracked_set,
                backend_test_stems=backend_test_stems,
                imported_by_tests=imported_by_tests,
                facade_covered_privates=facade_covered_privates,
            ):
                has_test = True
            else:
                suggested_test = f"backend/tests/test_{clean_stem}.py"
                is_pure_logic = True
        else:
            continue

        if has_test:
            continue
        else:
            pass

        tier, _ = land.classify_paths([rel], tmap)
        if is_pure_logic and loc <= 400:
            score = 85 + min(3, loc // 100)
        elif loc <= 350:
            score = 82 + min(2, loc // 150)
        elif loc <= 700:
            score = 81
        else:
            score = 80

        cand_id = _candidate_id("missing_unit_test", rel)
        summary = (
            f"Add focused offline unit tests for `{rel}` ({loc} LOC), "
            f"which currently has no direct test coverage."
        )
        evidence = [
            f"Runtime module `{rel}` has {loc} LOC with no matching test import or "
            f"dedicated test file (`{suggested_test}`).",
            f"Classified as safe `{tier}` non-domain path under `tier-map.yaml`.",
        ]
        criteria = [
            f"Add deterministic offline unit tests in `{suggested_test}` (<= 400 net test LOC).",
            "Cover normal paths, empty/missing inputs, and boundary cases without weakening "
            "existing assertions.",
            "Pass `make check` and `scripts/check_bot_pr_guard.py --force`.",
        ]
        title = f"[agent-task] Add unit tests for {rel}"
        draft_body = _build_draft_body(
            cand_id=cand_id,
            category="missing_unit_test",
            rel_path=rel,
            summary=summary,
            evidence=evidence,
            acceptance_criteria=criteria,
            target_files=[f"`{suggested_test}` (new unit test file)", f"`{rel}` (read-only ref)"],
        )
        candidates.append(
            IssueCandidate(
                id=cand_id,
                category="missing_unit_test",
                path=rel,
                tier=tier,
                score=score,
                title=title,
                summary=summary,
                evidence=evidence,
                acceptance_criteria=criteria,
                draft_body=draft_body,
                owner_gh_command=_build_owner_gh_command(
                    title=title, draft_body=draft_body, repo_slug=repo_slug
                ),
            )
        )
    return candidates


def _find_py_pure_helper_cluster(path: Path) -> HelperCluster | None:
    """Identify a cohesive, bounded (`30..180` LOC) AST cluster of pure helper functions."""
    tree = _parse_py_ast(path)
    if tree is None:
        return None
    else:
        pass
    by_prefix: dict[str, list[tuple[str, int, int, int]]] = {}
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.decorator_list:
            continue
        else:
            pass
        arg_names = {a.arg for a in node.args.args + node.args.kwonlyargs}
        if arg_names & PY_IO_ARG_NAMES:
            continue
        else:
            pass
        end_line = node.end_lineno or node.lineno
        span = end_line - node.lineno + 1
        if span < 5 or span > 65:
            continue
        else:
            pass
        parts = node.name.lstrip("_").split("_")
        prefix = parts[0] if parts and len(parts[0]) >= 3 else ""
        if not prefix:
            continue
        else:
            pass
        by_prefix.setdefault(prefix, []).append((node.name, node.lineno, end_line, span))

    viable: list[HelperCluster] = []
    for prefix, funcs in sorted(by_prefix.items()):
        if len(funcs) < MIN_CLUSTER_FUNCS:
            continue
        else:
            pass
        selected: list[tuple[str, int, int, int]] = []
        total_loc = 0
        for item in funcs:
            if total_loc + item[3] <= MAX_CLUSTER_LOC:
                selected.append(item)
                total_loc += item[3]
            else:
                pass
        if len(selected) >= MIN_CLUSTER_FUNCS and total_loc >= MIN_CLUSTER_LOC:
            viable.append(HelperCluster(prefix=prefix, functions=selected, total_loc=total_loc))
        else:
            pass
    if not viable:
        return None
    else:
        viable.sort(key=lambda c: (-len(c.functions), -c.total_loc, c.prefix))
        return viable[0]


def _find_ts_pure_helper_cluster(lines: list[str]) -> HelperCluster | None:
    """Identify a cohesive, bounded (`30..180` LOC) cluster of top-level TS helper functions."""
    by_prefix: dict[str, list[tuple[str, int, int, int]]] = {}
    total_lines = len(lines)
    idx = 0
    while idx < total_lines:
        match = TS_HELPER_FN_RE.match(lines[idx])
        if match is None:
            idx += 1
            continue
        else:
            pass
        name = match.group("name")
        start_line = idx + 1
        brace_depth = 0
        saw_open = False
        end_idx = idx
        while end_idx < total_lines:
            line = lines[end_idx]
            opens = line.count("{")
            closes = line.count("}")
            if opens > 0:
                saw_open = True
            else:
                pass
            brace_depth += opens - closes
            if saw_open and brace_depth <= 0:
                break
            else:
                end_idx += 1
        span = end_idx - idx + 1
        idx = max(idx + 1, end_idx + 1)
        if not saw_open or span < 5 or span > 65:
            continue
        else:
            pass
        pref_m = CAMEL_PREFIX_RE.match(name)
        prefix = pref_m.group(1) if pref_m is not None and len(pref_m.group(1)) >= 3 else ""
        if prefix:
            by_prefix.setdefault(prefix, []).append((name, start_line, start_line + span - 1, span))
        else:
            pass

    viable: list[HelperCluster] = []
    for prefix, funcs in sorted(by_prefix.items()):
        if len(funcs) < MIN_CLUSTER_FUNCS:
            continue
        else:
            pass
        selected: list[tuple[str, int, int, int]] = []
        total_loc = 0
        for item in funcs:
            if total_loc + item[3] <= MAX_CLUSTER_LOC:
                selected.append(item)
                total_loc += item[3]
            else:
                pass
        if len(selected) >= MIN_CLUSTER_FUNCS and total_loc >= MIN_CLUSTER_LOC:
            viable.append(HelperCluster(prefix=prefix, functions=selected, total_loc=total_loc))
        else:
            pass
    if not viable:
        return None
    else:
        viable.sort(key=lambda c: (-len(c.functions), -c.total_loc, c.prefix))
        return viable[0]


def _scan_large_files(
    repo: Path,
    safe_source_files: list[str],
    tmap: Any,
    land: Any,
    *,
    threshold: int = LARGE_FILE_LOC_THRESHOLD,
    repo_slug: str = "",
) -> list[IssueCandidate]:
    candidates: list[IssueCandidate] = []
    for rel in safe_source_files:
        if _is_test_path(rel, land) or rel in HOT_FILE_LOCK_PATHS:
            continue
        else:
            pass
        p = Path(rel)
        if p.name in NON_REFACTOR_FILENAMES or _is_schema_or_model_py_path(rel):
            continue
        else:
            pass
        lines = _read_lines_safe(repo / rel)
        loc = len(lines)
        if loc <= threshold:
            continue
        else:
            pass

        cluster: HelperCluster | None = None
        suggested_helper = ""
        suggested_test = ""
        if rel.endswith(".py"):
            cluster = _find_py_pure_helper_cluster(repo / rel)
            if cluster is not None:
                clean_stem = p.stem.lstrip("_") or p.stem
                parent_str = p.parent.as_posix()
                suggested_helper = f"{parent_str}/_{clean_stem}_{cluster.prefix}_helpers.py"
                suggested_test = f"backend/tests/test_{clean_stem}_{cluster.prefix}_helpers.py"
            else:
                pass
        elif rel.endswith((".ts", ".tsx")):
            if _is_pure_type_ts_path(rel, lines):
                continue
            else:
                pass
            cluster = _find_ts_pure_helper_cluster(lines)
            if cluster is not None:
                suggested_helper = f"{p.parent.as_posix()}/{p.stem}_{cluster.prefix}Helpers.ts"
                suggested_test = f"{p.parent.as_posix()}/{p.stem}_{cluster.prefix}Helpers.test.ts"
            else:
                pass
        else:
            continue

        if cluster is None:
            continue
        else:
            pass

        tier, _ = land.classify_paths([rel], tmap)
        score = 65 + min(9, len(cluster.functions) * 2 + (loc - threshold) // 500)
        cand_id = _candidate_id("large_file_refactor", rel)
        fn_desc = ", ".join(f"`{name}` (L{s}-L{e})" for name, s, e, _ in cluster.functions[:6])
        summary = (
            f"Extract bounded `{cluster.prefix}*` pure helper cluster ({len(cluster.functions)} "
            f"functions, ~{cluster.total_loc} LOC) from `{rel}` ({loc} LOC) with zero behavior "
            "change."
        )
        evidence = [
            f"`{rel}` is {loc} LOC (exceeds {threshold} LOC threshold).",
            f"AST pure-helper cluster (`{cluster.prefix}*`, {len(cluster.functions)} functions, "
            f"~{cluster.total_loc} LOC): {fn_desc}.",
            f"Classified as safe `{tier}` non-domain path under `tier-map.yaml`.",
        ]
        criteria = [
            f"Extract ONLY the `{cluster.prefix}*` cluster ({fn_desc}) into `{suggested_helper}` "
            "and re-import in `{rel}` with zero behavior change (<= 200 net prod LOC).".format(
                rel=rel
            ),
            f"Add deterministic unit tests in `{suggested_test}` (<= 400 net test LOC).",
            "Pass `make check` and `scripts/check_bot_pr_guard.py --force`.",
        ]
        title = (
            f"[agent-task] Extract `{cluster.prefix}*` helpers ({cluster.total_loc} LOC) from {rel}"
        )
        draft_body = _build_draft_body(
            cand_id=cand_id,
            category="large_file_refactor",
            rel_path=rel,
            summary=summary,
            evidence=evidence,
            acceptance_criteria=criteria,
            target_files=[
                f"`{rel}` (remove extracted helpers and import from new module)",
                f"`{suggested_helper}` (new bounded pure-helper module)",
                f"`{suggested_test}` (new unit tests for extracted helpers)",
            ],
        )
        candidates.append(
            IssueCandidate(
                id=cand_id,
                category="large_file_refactor",
                path=rel,
                tier=tier,
                score=score,
                title=title,
                summary=summary,
                evidence=evidence,
                acceptance_criteria=criteria,
                draft_body=draft_body,
                owner_gh_command=_build_owner_gh_command(
                    title=title, draft_body=draft_body, repo_slug=repo_slug
                ),
            )
        )
    return candidates


def _scan_todo_shortcuts(
    repo: Path,
    safe_source_files: list[str],
    tmap: Any,
    land: Any,
    *,
    repo_slug: str = "",
) -> list[IssueCandidate]:
    candidates: list[IssueCandidate] = []
    for rel in safe_source_files:
        if _is_test_path(rel, land) or rel in HOT_FILE_LOCK_PATHS:
            continue
        else:
            pass
        lines = _read_lines_safe(repo / rel)
        hits: list[tuple[int, str, str]] = []
        for idx, line in enumerate(lines, start=1):
            match = TODO_COMMENT_RE.search(line)
            if match is not None:
                hits.append((idx, match.group(1).upper(), match.group(2).strip()[:100]))
            else:
                pass
        if not hits:
            continue
        else:
            pass
        tier, _ = land.classify_paths([rel], tmap)
        has_fixme = any(tag == "FIXME" for _, tag, _ in hits)
        score = 92 + (2 if has_fixme else 0) + min(2, len(hits) - 1)
        cand_id = _candidate_id("todo_shortcut_comment", rel)
        summary = (
            f"Resolve {len(hits)} tracked TODO/FIXME/shortcut annotation(s) in safe module `{rel}`."
        )
        evidence = [f"Line {ln} ({tag}): {msg}" for ln, tag, msg in hits[:5]]
        criteria = [
            f"Address or clean up the annotated item(s) in `{rel}` (<= 200 net prod LOC).",
            "Add targeted regression unit tests covering the resolved edge case(s).",
            "Pass `make check` and `scripts/check_bot_pr_guard.py --force`.",
        ]
        title = f"[agent-task] Resolve TODO/shortcut in {rel}"
        draft_body = _build_draft_body(
            cand_id=cand_id,
            category="todo_shortcut_comment",
            rel_path=rel,
            summary=summary,
            evidence=evidence,
            acceptance_criteria=criteria,
        )
        candidates.append(
            IssueCandidate(
                id=cand_id,
                category="todo_shortcut_comment",
                path=rel,
                tier=tier,
                score=score,
                title=title,
                summary=summary,
                evidence=evidence,
                acceptance_criteria=criteria,
                draft_body=draft_body,
                owner_gh_command=_build_owner_gh_command(
                    title=title, draft_body=draft_body, repo_slug=repo_slug
                ),
            )
        )
    return candidates


def parse_oxlint_json(
    raw_json: str,
    *,
    tmap: Any,
    land: Any,
    guard: Any,
    repo_slug: str = "",
) -> list[IssueCandidate]:
    """Parse `oxlint --format json` output into top-priority safe T2 issue candidates."""
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        return []
    if isinstance(parsed, dict) and isinstance(parsed.get("diagnostics"), list):
        diagnostics = parsed["diagnostics"]
    elif isinstance(parsed, list):
        diagnostics = parsed
    else:
        diagnostics = []

    by_file: dict[str, list[str]] = {}
    for diag in diagnostics:
        if not isinstance(diag, dict):
            continue
        else:
            pass
        raw_file = str(diag.get("filename") or diag.get("file") or "").strip()
        if not raw_file:
            continue
        else:
            pass
        norm = raw_file.lstrip("./")
        if not norm.startswith("frontend/"):
            norm = f"frontend/{norm}"
        else:
            pass
        if (
            not is_bot_safe_path(norm, tmap, land, guard)
            or _is_test_path(norm, land)
            or norm in HOT_FILE_LOCK_PATHS
        ):
            continue
        else:
            pass
        code = str(diag.get("code") or diag.get("ruleId") or "oxlint")
        msg = str(diag.get("message") or "").strip()[:100]
        by_file.setdefault(norm, []).append(f"[{code}] {msg}")

    candidates: list[IssueCandidate] = []
    for rel, items in sorted(by_file.items()):
        tier, _ = land.classify_paths([rel], tmap)
        score = 94 + min(5, len(items))
        cand_id = _candidate_id("oxlint_warning", rel)
        summary = f"Fix {len(items)} oxlint warning(s) in `{rel}` with zero behavioral regressions."
        criteria = [
            f"Eliminate reported oxlint diagnostics in `{rel}` (<= 200 net prod LOC).",
            "Keep all frontend Vitest suites passing with zero weakened assertions.",
            "Pass `make check` and `scripts/check_bot_pr_guard.py --force`.",
        ]
        title = f"[agent-task] Fix oxlint warnings in {rel}"
        draft_body = _build_draft_body(
            cand_id=cand_id,
            category="oxlint_warning",
            rel_path=rel,
            summary=summary,
            evidence=items[:5],
            acceptance_criteria=criteria,
        )
        candidates.append(
            IssueCandidate(
                id=cand_id,
                category="oxlint_warning",
                path=rel,
                tier=tier,
                score=score,
                title=title,
                summary=summary,
                evidence=items[:5],
                acceptance_criteria=criteria,
                draft_body=draft_body,
                owner_gh_command=_build_owner_gh_command(
                    title=title, draft_body=draft_body, repo_slug=repo_slug
                ),
            )
        )
    return candidates


def _scan_oxlint(
    repo: Path,
    *,
    tmap: Any,
    land: Any,
    guard: Any,
    skip_oxlint: bool,
    repo_slug: str = "",
) -> tuple[str, list[IssueCandidate]]:
    if skip_oxlint:
        return "skipped_flag", []
    else:
        pass
    oxlint_bin = repo / "frontend" / "node_modules" / ".bin" / "oxlint"
    if not oxlint_bin.is_file():
        return "skipped_not_installed", []
    else:
        pass
    try:
        res = subprocess.run(
            [str(oxlint_bin), "--format", "json", "src"],
            cwd=str(repo / "frontend"),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return "error", []
    if not res.stdout.strip():
        return "ran", []
    else:
        return "ran", parse_oxlint_json(
            res.stdout, tmap=tmap, land=land, guard=guard, repo_slug=repo_slug
        )


def _deduplicate_by_path(candidates: list[IssueCandidate]) -> tuple[list[IssueCandidate], int]:
    """Keep ONLY the highest-scoring candidate per file path across all categories."""
    ranked = sorted(candidates, key=lambda c: (-c.score, c.category, c.path))
    deduped: list[IssueCandidate] = []
    seen_paths: set[str] = set()
    dropped = 0
    for cand in ranked:
        if cand.path in seen_paths:
            dropped += 1
        else:
            seen_paths.add(cand.path)
            deduped.append(cand)
    return deduped, dropped


def scan_repository(
    repo: Path,
    *,
    limit: int = DEFAULT_LIMIT,
    large_file_loc: int = LARGE_FILE_LOC_THRESHOLD,
    skip_oxlint: bool = False,
    repo_slug: str = "",
) -> dict[str, Any]:
    """Scan `repo` read-only and return deduplicated high-signal bot-safe candidate issues."""
    land = _load_sibling_module("_tb_land_shared", "land.py")
    guard = _load_sibling_module("_tb_bot_pr_guard_shared", "check_bot_pr_guard.py")
    tmap = land.parse_tier_map(repo / "tier-map.yaml")
    effective_slug = repo_slug.strip() or _infer_repo_slug(repo)

    all_tracked = _git_ls_files(repo)
    safe_source_files = sorted(
        rel
        for rel in all_tracked
        if _is_source_code_path(rel) and is_bot_safe_path(rel, tmap, land, guard)
    )

    raw_candidates: list[IssueCandidate] = []
    oxlint_status, oxlint_candidates = _scan_oxlint(
        repo,
        tmap=tmap,
        land=land,
        guard=guard,
        skip_oxlint=skip_oxlint,
        repo_slug=effective_slug,
    )
    raw_candidates.extend(oxlint_candidates)
    raw_candidates.extend(
        _scan_todo_shortcuts(repo, safe_source_files, tmap, land, repo_slug=effective_slug)
    )
    raw_candidates.extend(
        _scan_missing_tests(
            repo, safe_source_files, all_tracked, tmap, land, repo_slug=effective_slug
        )
    )
    raw_candidates.extend(
        _scan_large_files(
            repo,
            safe_source_files,
            tmap,
            land,
            threshold=large_file_loc,
            repo_slug=effective_slug,
        )
    )

    candidates, dropped_duplicates = _deduplicate_by_path(raw_candidates)
    trimmed = candidates[: max(0, limit)]
    return {
        "schema_version": "tb.agent_issue_scan/1",
        "read_only": True,
        "total_tracked_files": len(all_tracked),
        "safe_source_files_scanned": len(safe_source_files),
        "oxlint_status": oxlint_status,
        "deduplicated_duplicates": dropped_duplicates,
        "total_candidates_found": len(candidates),
        "returned_candidates": len(trimmed),
        "candidates": [asdict(c) for c in trimmed],
    }


def render_markdown(report: dict[str, Any]) -> str:
    """Render candidate scan report as a high-signal Markdown digest with 1-click Owner commands."""
    cands = report.get("candidates") or []
    lines = [
        "# Mode B Candidate Issue Digest (Read-Only Scan)",
        "",
        f"- Safe T2/T3 source files scanned: **{report['safe_source_files_scanned']}** "
        f"(out of {report['total_tracked_files']} tracked files; `T1`/`gate_infra`/`domain/**` "
        "and hot-file serial locks strictly excluded)",
        f"- Total unique candidates found: **{report['total_candidates_found']}** "
        f"(showing top **{report['returned_candidates']}**) | "
        f"`oxlint`: `{report['oxlint_status']}`",
        "- Authorization contract: **Zero issues auto-created and zero `agent-ok` labels "
        "applied.** Mode B worker and `check_bot_pr_guard.py` require **Owner authorship** "
        "(`user.id == owner_id`) + Owner-applied `agent-ok` — copy-paste the 1-click Owner "
        "`gh issue create` command below from your own `gh`-authenticated terminal.",
        "",
    ]
    if not cands:
        lines.append("_No safe candidate issues detected._")
        return "\n".join(lines) + "\n"
    else:
        pass

    lines.extend(
        [
            "| Rank | Score | Category | Tier | Path | Summary |",
            "| ---: | ---: | --- | :---: | --- | --- |",
        ]
    )
    for idx, c in enumerate(cands, start=1):
        lines.append(
            f"| {idx} | {c['score']} | `{c['category']}` | `{c['tier']}` | "
            f"`{c['path']}` | {c['summary']} |"
        )
    lines.append("")
    lines.append("## Draft Issue Briefs & 1-Click Owner Commands")
    lines.append("")
    for idx, c in enumerate(cands, start=1):
        lines.append(f"### {idx}. {c['title']}")
        lines.append("")
        lines.append(c["draft_body"].rstrip())
        if c.get("owner_gh_command"):
            lines.extend(
                [
                    "",
                    "#### 1-Click Owner `gh issue create`",
                    "```bash",
                    str(c["owner_gh_command"]).rstrip(),
                    "```",
                ]
            )
        else:
            pass
        lines.append("")
    return "\n".join(lines)


def create_draft_issues(
    candidates: list[dict[str, Any]],
    *,
    repo_slug: str,
    token: str,
    max_drafts: int = 1,
    labels: tuple[str, ...] = DEFAULT_DRAFT_LABELS,
    api_base: str = DEFAULT_API_BASE,
    opener: Any = None,
) -> list[dict[str, Any]]:
    """Explicit opt-in draft issue creator (MUST run as Owner token). NEVER allows `agent-ok`."""
    if not REPO_SLUG_RE.match(repo_slug.strip()):
        raise ScannerError(f"invalid GitHub repo slug: {repo_slug!r}")
    else:
        pass
    if not token or not token.strip():
        raise ScannerError("GITHUB_TOKEN (or GH_TOKEN) is required with --create-draft")
    else:
        pass
    forbidden = [lbl for lbl in labels if lbl.strip().lower() in FORBIDDEN_DRAFT_LABELS]
    if forbidden:
        raise ScannerError(f"refusing to auto-apply forbidden authorization label(s): {forbidden}")
    else:
        pass

    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "tradingboard-agent-issue-scanner",
        "Authorization": f"Bearer {token.strip()}",
        "Content-Type": "application/json; charset=utf-8",
    }
    url_open = opener if opener is not None else urllib.request.urlopen

    def _call(method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            f"{api_base.rstrip('/')}{path}", data=data, headers=headers, method=method
        )
        try:
            with url_open(req, timeout=20.0) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise ScannerError(f"GitHub API {method} {path} failed: {exc}") from exc

    existing = _call("GET", f"/repos/{repo_slug}/issues?state=open&per_page=100")
    existing_bodies = "\n".join(
        str(item.get("body") or "") for item in existing if isinstance(item, dict)
    )
    existing_titles = {
        str(item.get("title") or "").strip() for item in existing if isinstance(item, dict)
    }

    created: list[dict[str, Any]] = []
    for cand in candidates:
        if len(created) >= max(0, max_drafts):
            break
        else:
            pass
        marker = f"mode-b-scanner-id: {cand['id']}"
        if marker in existing_bodies or cand["title"].strip() in existing_titles:
            continue
        else:
            pass
        res = _call(
            "POST",
            f"/repos/{repo_slug}/issues",
            payload={
                "title": cand["title"],
                "body": cand["draft_body"],
                "labels": list(labels),
            },
        )
        created.append(
            {
                "candidate_id": cand["id"],
                "issue_number": res.get("number") if isinstance(res, dict) else None,
                "html_url": res.get("html_url") if isinstance(res, dict) else None,
                "labels": list(labels),
            }
        )
    return created


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--format", choices=("md", "json"), default="md")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--large-file-loc", type=int, default=LARGE_FILE_LOC_THRESHOLD)
    parser.add_argument("--skip-oxlint", action="store_true")
    parser.add_argument(
        "--create-draft",
        action="store_true",
        help=(
            "Explicit opt-in: create draft GitHub issue(s) with ONLY 'agent-candidate' label. "
            "MUST be run with an Owner-authenticated token (issues authored by a GitHub App "
            "bot are permanently rejected by mode_b_worker.py & check_bot_pr_guard.py even "
            "after applying 'agent-ok'). Prefer the default digest's 'gh issue create' commands."
        ),
    )
    parser.add_argument("--max-drafts", type=int, default=1)
    parser.add_argument("--repo-slug", default=os.environ.get("TB_MODE_B_REPO_SLUG", ""))
    parser.add_argument("--api-base", default=DEFAULT_API_BASE)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = scan_repository(
            args.repo.resolve(),
            limit=args.limit,
            large_file_loc=args.large_file_loc,
            skip_oxlint=args.skip_oxlint,
            repo_slug=args.repo_slug,
        )
        if args.create_draft:
            print(f"scan-agent-issues: {AUTHORSHIP_WARNING}", file=sys.stderr)
            token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
            created = create_draft_issues(
                report["candidates"],
                repo_slug=args.repo_slug,
                token=token,
                max_drafts=args.max_drafts,
                api_base=args.api_base,
            )
            report["read_only"] = False
            report["authorship_warning"] = AUTHORSHIP_WARNING
            report["created_drafts"] = created
        else:
            pass
    except ScannerError as exc:
        print(f"scan-agent-issues: ERROR: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(render_markdown(report), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
else:
    pass
