#!/usr/bin/python3 -IB
"""Canonical risk-tiered PR landing and fuse gate (Python 3.9+ stdlib only).

Enforces Fail-Closed tier-map.yaml v2 policy, anti-self-grading, AST T1-import
and stdlib-shadowing guards, Swarm-compatible heterogeneous blind audits,
T1 human hash-bound approval, T2/T3 autonomous rate caps, isolated worktree
pre-land verification + unmodified base-test replay, git merge --no-ff with
land/pre-<n> tags, and post-land auto-revert + freeze lock on failure.
"""
from __future__ import annotations

import argparse, ast, fcntl, fnmatch, json, os, re, shlex, shutil, subprocess, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TIER_RANK = {"T3": 1, "T2": 2, "T1": 3}
DEFAULT_DISALLOWED_AUDITORS = ("*-flash*", "*-fast*", "*-mini*", "*-lite*", "*-haiku*", "*-carbon*", "*-argon*", "gemini-pro-orchestrator")
TEST_FILE_PATTERNS = ("tests/**", "backend/tests/**", "frontend/src/**/*.test.*", "frontend/src/**/*.spec.*")
VERIFY_SCENARIO_PATTERNS = (".agents/skills/verify-*/**", "scripts/verify-*", "scripts/verify-*/**")
ASSERT_RE = re.compile(r"\bassert\b|self\.assert\w+|\bassertRaises\b|pytest\.raises\b|\bexpect\s*\(")
ASSERT_LINE_RE = re.compile(r"^\s*assert\b|\bexpect\s*\(|self\.assert\w+|\bassertRaises\b|pytest\.raises\b")
SKIP_RE = re.compile(
    r"pytest(?:\.mark)?\.(?:skip|skipif|xfail|importorskip)|unittest\.(?:skip|skipIf|skipUnless|expectedFailure|SkipTest)"
    r"|@(?:skip|skipIf|skipUnless|expectedFailure)\b|\.(?:skipTest|expectedFailure)\b|\bSkipTest\(|\bcollect_ignore\b"
    r"|__test__\s*=\s*False|\b(?:it|test|describe)\.skip\s*\(|\bx(?:it|test|describe)\s*\("
)
DIFF_FLAGS = (
    "-c", "core.quotePath=false", "-c", "core.attributesFile=/dev/null", "-c", "diff.noprefix=false",
    "-c", "diff.mnemonicPrefix=false", "-c", "color.ui=false", "-c", "diff.relative=false", "-c", "diff.orderFile=",
    "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--no-relative", "--text", "-U3",
    "--diff-algorithm=myers", "--no-indent-heuristic", "-O/dev/null", "--src-prefix=a/", "--dst-prefix=b/",
    "--no-renames", "--ignore-submodules=none",
)
MAKE_SCRUB = ("MAKEFLAGS", "GNUMAKEFLAGS", "MFLAGS", "MAKEOVERRIDES", "MAKELEVEL", "DRY_RUN", "BRANCH", "APPROVE", "STAGE", "PYTHONPATH")
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_STDLIB_DIR = Path(os.__file__).resolve().parent
STDLIB_MODS = (
    {p.stem for p in _STDLIB_DIR.iterdir() if p.suffix == ".py" or (p.is_dir() and (p / "__init__.py").is_file())}
    | ({p.name.split(".", 1)[0] for p in (_STDLIB_DIR / "lib-dynload").iterdir() if p.is_file()} if (_STDLIB_DIR / "lib-dynload").is_dir() else set())
    | set(sys.builtin_module_names) | set(getattr(sys, "stdlib_module_names", ()))
)

class GateError(RuntimeError):
    """Raised when mechanical gate parsing or validation fails."""

class TierMap:
    """Public library representation of tier-map.yaml (Python 3.9 exec_module-safe)."""
    __slots__ = ("default_tier", "max_auto_lands_per_day", "max_auto_lands_per_stage", "freeze_lock", "ledger", "gate_infra", "tiers", "raw")
    def __init__(self, *, default_tier: str, max_auto_lands_per_day: int, max_auto_lands_per_stage: int, freeze_lock: str, ledger: str, gate_infra: tuple[str, ...], tiers: dict[str, tuple[str, ...]], raw: dict[str, Any]) -> None:
        self.default_tier, self.max_auto_lands_per_day, self.max_auto_lands_per_stage = default_tier, max_auto_lands_per_day, max_auto_lands_per_stage
        self.freeze_lock, self.ledger, self.gate_infra, self.tiers, self.raw = freeze_lock, ledger, gate_infra, tiers, raw

def fail(msg: str) -> None: print(f"LAND_BLOCKED: {msg}", file=sys.stderr); raise SystemExit(1)
def clean_git_env() -> dict[str, str]:
    return {**{k: v for k, v in os.environ.items() if not k.startswith(("GIT_CONFIG", "GIT_EXTERNAL_DIFF", "GIT_DIFF_OPTS"))}, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
def sh(cmd: list[str], cwd: Path, stdin_b: bytes | None = None, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, cwd=str(cwd), input=stdin_b, env=env, capture_output=True)
    if check and p.returncode != 0: fail(f"{' '.join(cmd)}: {(p.stderr or p.stdout).decode('utf-8', 'replace').strip()}")
    return p
def git(cwd: Path, *args: str, stdin_b: bytes | None = None, env: dict[str, str] | None = None) -> str:
    return sh(["git", "-C", str(cwd), *args], cwd, stdin_b=stdin_b, env=env).stdout.decode("utf-8", "replace")

def _strip_yaml_comment(raw: str) -> str:
    in_q, esc = None, False
    for i, ch in enumerate(raw):
        if esc: esc = False
        elif in_q == '"' and ch == "\\": esc = True
        elif ch in ('"', "'"): in_q = None if in_q == ch else (in_q or ch)
        elif ch == "#" and in_q is None and (i == 0 or raw[i - 1].isspace()): return raw[:i].rstrip()
    return raw.rstrip()

def _split_inline_list(inner: str) -> list[str]:
    parts, buf, in_q, esc = [], [], None, False
    for ch in inner:
        if esc: buf.append(ch); esc = False
        elif in_q == '"' and ch == "\\": buf.append(ch); esc = True
        elif ch in ('"', "'"): in_q = None if in_q == ch else (in_q or ch); buf.append(ch)
        elif ch == "," and in_q is None: parts.append("".join(buf).strip()); buf = []
        else: buf.append(ch)
    tail = "".join(buf).strip()
    return parts + ([tail] if tail else [])

def parse_scalar(raw: str) -> Any:
    r = raw.strip()
    if r.startswith("[") and r.endswith("]"):
        inner = r[1:-1].strip()
        return [parse_scalar(x) for x in _split_inline_list(inner)] if inner else []
    if len(r) >= 2 and r[0] == r[-1] and r[0] in ('"', "'"):
        if r[0] == '"':
            try: return json.loads(r)
            except json.JSONDecodeError: return r[1:-1]
        return r[1:-1]
    if r in ("true", "false"): return r == "true"
    if r in ("null", "~", "None"): return None
    return int(r) if re.fullmatch(r"-?\d+", r) and len(r) < 12 else r

def parse_yaml(text: str, *, raise_error: bool = False) -> dict[str, Any]:
    def _err(msg: str) -> None:
        if raise_error: raise GateError(msg)
        fail(msg)
    lines = [ln for ln in (_strip_yaml_comment(x) for x in text.splitlines()) if ln.strip()]
    root: dict[str, Any] = {}
    stack: list[tuple[int, dict[str, Any], str | None]] = [(-1, root, None)]
    for i, ln in enumerate(lines):
        ind, s = len(ln) - len(ln.lstrip(" ")), ln.strip()
        while len(stack) > 1 and ind <= stack[-1][0]: stack.pop()
        _, box, active = stack[-1]
        if s.startswith("- "):
            if active is None: _err(f"unexpected YAML list item: {s}")
            assert active is not None
            box[active] = (box[active] if isinstance(box.get(active), list) else []) + [parse_scalar(s[2:])]
            continue
        if ":" not in s: _err(f"malformed YAML line: {s}")
        k, v = (x.strip() for x in s.split(":", 1))
        if not k or k in box: _err(f"empty or duplicate YAML key: {k or s}")
        if v: box[k] = parse_scalar(v)
        elif i + 1 < len(lines) and (len(lines[i + 1]) - len(lines[i + 1].lstrip(" "))) > ind:
            if lines[i + 1].strip().startswith("- "): box[k] = []; stack.append((ind, box, k))
            else: box[k] = {}; stack.append((ind, box[k], None))
        else: box[k] = None
    return root

def _normalize_cfg(raw: dict[str, Any]) -> dict[str, Any]:
    d = lambda k: raw.get(k) if isinstance(raw.get(k), dict) else {}
    lim, rc, st, pol, cmd, aud, dw, nt = d("limits"), d("rate_cap"), d("state"), d("policy"), d("commands"), d("audit"), d("downgrade"), d("tiers")
    gi = raw.get("gate_infra_paths") if raw.get("gate_infra_paths") is not None else raw.get("gate_infra")
    t = lambda k: list((raw.get(k) if raw.get(k) is not None else nt.get(k)) or [])
    return {
        "schema_version": raw.get("schema_version", 1), "default_tier": raw.get("default_tier", "T1"),
        "policy": {"require_no_remote": pol.get("require_no_remote", True), "branch_base": pol.get("branch_base", "main"), "stage_regex": pol.get("stage_regex", r"^(?:stage[1-9]\d?|v[0-9]+(?:[._-][0-9A-Za-z]+)*)$"), "disallowed_code_branch_globs": list(pol.get("disallowed_code_branch_globs") or [])},
        "state": {
            "freeze_file": st.get("freeze_file") or raw.get("freeze_file") or lim.get("freeze_lock") or "private/land-freeze.json",
            "land_log": st.get("land_log") or raw.get("land_log") or lim.get("ledger") or "private/land-log.jsonl",
            "review_dir": st.get("review_dir") or raw.get("review_dir") or "private/reviews",
            "lock_file": st.get("lock_file") or "private/land.lock", "evidence_dir": st.get("evidence_dir") or "private/verify-evidence",
        },
        "commands": {"check": cmd.get("check", "make check"), "smoke": cmd.get("smoke", "make verify-smoke"), "test_runner": cmd.get("test_runner", "unittest_isolated"), "worktree_symlinks": list(cmd.get("worktree_symlinks") or [])},
        "audit": {"disallowed_auditor_patterns": list(aud.get("disallowed_auditor_patterns") or DEFAULT_DISALLOWED_AUDITORS)},
        "rate_cap": {"timezone": rc.get("timezone", "UTC"), "per_day": int(rc.get("per_day", lim.get("max_auto_lands_per_day", 5))), "per_stage": int(rc.get("per_stage", lim.get("max_auto_lands_per_stage", 10)))},
        "downgrade": {"tests_only_to_t2": bool(dw.get("tests_only_to_t2", True)), "tests_globs": list(dw.get("tests_globs") or ["tests/**"])},
        "main_drift_allowed_paths": list(raw.get("main_drift_allowed_paths") or []),
        "gate_infra_paths": list(gi or []), "T1": t("T1"), "T2": t("T2"), "T3": t("T3"),
    }

def matches_any(rel: str, globs: list[str] | tuple[str, ...] | None) -> bool:
    for pat in globs or []:
        tok = pat.replace("**/", "\x00DS\x00").replace("**", "\x00D\x00").replace("*", "\x00S\x00").replace("?", "\x00Q\x00")
        rx = re.escape(tok).replace("\x00DS\x00", "(?:.+/)?").replace("\x00D\x00", ".*").replace("\x00S\x00", "[^/]*").replace("\x00Q\x00", "[^/]")
        if re.fullmatch(rx, rel, re.IGNORECASE): return True
    return False

def parse_tier_map_text(text: str, source: str = "tier-map.yaml") -> TierMap:
    cfg = _normalize_cfg(parse_yaml(text, raise_error=True))
    dt = str(cfg["default_tier"])
    if dt not in TIER_RANK: raise GateError(f"invalid default_tier in {source}: {dt}")
    if not cfg["gate_infra_paths"]: raise GateError(f"{source} must define non-empty gate_infra_paths")
    return TierMap(
        default_tier=dt, max_auto_lands_per_day=cfg["rate_cap"]["per_day"],
        max_auto_lands_per_stage=cfg["rate_cap"]["per_stage"], freeze_lock=cfg["state"]["freeze_file"],
        ledger=cfg["state"]["land_log"], gate_infra=tuple(cfg["gate_infra_paths"]),
        tiers={k: tuple(cfg[k]) for k in ("T1", "T2", "T3")}, raw=cfg,
    )

def parse_tier_map(path: Path) -> TierMap:
    try: return parse_tier_map_text(path.read_text(encoding="utf-8"), source=str(path))
    except OSError as exc: raise GateError(f"unable to read tier-map ({path}): {exc}") from exc

def classify_paths(paths: list[str], tmap: TierMap) -> tuple[str, bool]:
    if not paths: raise GateError("no changed files to classify")
    if any(matches_any(p, tmap.gate_infra) for p in paths): return "T1", True
    highest = "T3"
    for p in paths:
        m = [t for t in ("T1", "T2", "T3") if matches_any(p, tmap.tiers[t])]
        tier = max(m, key=lambda t: TIER_RANK[t]) if m else tmap.default_tier
        if TIER_RANK[tier] > TIER_RANK[highest]: highest = tier
    dw = tmap.raw.get("downgrade", {})
    if highest == "T1" and dw.get("tests_only_to_t2") and all(matches_any(p, dw.get("tests_globs") or TEST_FILE_PATTERNS) for p in paths): highest = "T2"
    return highest, False

def state_root(root: Path) -> Path:
    c = Path(git(root, "rev-parse", "--git-common-dir").strip())
    c = (c if c.is_absolute() else (root / c)).resolve()
    return c.parent if c.name == ".git" else c

def write_private(path: Path, text: str, append: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if "private" in path.parts: os.chmod(path.parent, 0o700)
    with os.fdopen(os.open(str(path), os.O_WRONLY | os.O_CREAT | (os.O_APPEND if append else os.O_TRUNC), 0o600), "w", encoding="utf-8") as fh: fh.write(text)
    os.chmod(path, 0o600)

def changed_name_status(cwd: Path, rev_range: str) -> list[tuple[str, str]]:
    raw = sh(["git", "-C", str(cwd), *DIFF_FLAGS, "--name-status", "-z", rev_range], cwd, env=clean_git_env()).stdout
    if not raw: return []
    toks = raw.split(b"\x00")[:-1]
    if len(toks) % 2 != 0: fail("malformed NUL name-status output")
    out = [(toks[i].decode("utf-8", "replace")[:1], toks[i + 1].decode("utf-8", "replace")) for i in range(0, len(toks), 2)]
    if any(any(ord(c) < 32 or c in '"\\' for c in p) for _, p in out): fail("disallowed control/quote/backslash in changed path")
    return out

def is_test_path(rel: str, t_globs: list[str]) -> bool:
    return matches_any(rel, t_globs) or (Path(rel).name.startswith("test_") and rel.endswith(".py"))

def iter_diff_lines(diff_txt: str):
    cur, rem_l, add_l = "", 0, 0
    for ln in (diff_txt[:-1] if diff_txt.endswith("\n") else diff_txt).split("\n"):
        if rem_l > 0 or add_l > 0:
            if ln.startswith("+") and add_l > 0: add_l -= 1; yield cur, "+", ln[1:]
            elif ln.startswith("-") and rem_l > 0: rem_l -= 1; yield cur, "-", ln[1:]
            elif ln.startswith(" "): rem_l, add_l = max(0, rem_l - 1), max(0, add_l - 1)
            elif not ln.startswith("\\"):
                rem_l = add_l = 0
                if ln.startswith("diff --git "): cur = ""
            continue
        if ln.startswith("diff --git "): cur = ""
        elif ln.startswith(("--- a/", "+++ b/")): cur = ln[6:].rstrip("\t")
        elif (m := HUNK_RE.match(ln)): rem_l, add_l = int(m.group(2) or 1), int(m.group(4) or 1)

def detect_anti_self_grading(changed: list[tuple[str, str]], diff_txt: str, t_globs: list[str]) -> tuple[list[str], bool]:
    hits = [f"deleted test: {r}" for st, r in changed if st == "D" and is_test_path(r, t_globs)] + [f"edited verify: {r}" for _, r in changed if matches_any(r, VERIFY_SCENARIO_PATTERNS)]
    counts, has_rem = {}, False
    for cur, sign, body in iter_diff_lines(diff_txt):
        if sign == "-": has_rem = True
        if is_test_path(cur, t_globs):
            code, c = body.split("#", 1)[0], counts.setdefault(cur, [0, 0])
            if sign == "+":
                if SKIP_RE.search(code): hits.append(f"added skip/xfail in {cur}")
                c[0] += len(ASSERT_RE.findall(code))
            else: c[1] += len(ASSERT_RE.findall(code))
    return hits + [f"lowered asserts in {cur}: -{rem_a}/+{add_a}" for cur, (add_a, rem_a) in counts.items() if rem_a > add_a], has_rem

def is_t1_or_gate(rel: str, cfg: dict[str, Any]) -> bool:
    return matches_any(rel, cfg.get("gate_infra_paths")) or matches_any(rel, cfg.get("T1"))

def _scan_test_refs(rel: str, src: str, cfg: dict[str, Any], t1_files: set[str], t1_scripts: set[str], t1_stems: set[str]) -> tuple[list[str], list[str], bool]:
    if not rel.endswith(".py"):
        matched = sorted(p for p in t1_files if p in src) + sorted(f"scripts/{s}" for s in t1_scripts if s in src)
        return matched, [], any(matches_any(m, cfg.get("gate_infra_paths")) for m in matched)
    try: tree = ast.parse(src, filename=rel)
    except (SyntaxError, ValueError, RecursionError): return ["syntax_error"], [f"unparseable py: {rel}"], True
    cands, rel_dir = set(), Path(rel).parent.as_posix()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                base = a.name.replace(".", "/"); cands.update((f"{base}.py", f"scripts/{a.name.split('.')[0]}.py"))
                if f"{base}/__init__.py" in t1_files: cands.add(f"{base}/__init__.py")
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").replace(".", "/")
            if mod:
                cands.update((f"{mod}.py", f"scripts/{mod.split('/')[0]}.py"))
                if f"{mod}/__init__.py" in t1_files: cands.add(f"{mod}/__init__.py")
            for a in node.names:
                if a.name == "*": continue
                if mod: cands.add(f"{mod}/{a.name}.py")
                if node.level > 0 and rel_dir != ".": cands.add(f"{rel_dir}/{a.name}.py")
                if not mod or mod == "scripts": cands.add(f"scripts/{a.name}.py")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value.strip()
            if not val or len(val) > 200: continue
            norm = re.sub(r"^(?:\./)+", "", val)
            if norm in t1_files: cands.add(norm)
            elif norm in t1_scripts: cands.update(p for p in t1_files if p.startswith("scripts/") and Path(p).name == norm)
            elif "/" in val and any(val.endswith(f"/{f}") for f in t1_files): cands.update(f for f in t1_files if val.endswith(f"/{f}"))
            elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_-]+)*", norm):
                parts = norm.split(".")
                if parts[0] in t1_stems: cands.add(f"scripts/{parts[0]}.py")
                for i in range(1, len(parts) + 1):
                    pref = "/".join(parts[:i]); cands.add(f"{pref}.py")
                    if f"{pref}/__init__.py" in t1_files: cands.add(f"{pref}/__init__.py")
            elif re.fullmatch(r"scripts/[A-Za-z0-9_./-]+", norm):
                cands.add(norm if norm.endswith((".py", ".sh", ".mjs", ".js")) else f"{norm}.py")
    matched = sorted(c for c in cands if is_t1_or_gate(c, cfg))
    return matched, [], any(matches_any(m, cfg.get("gate_infra_paths")) for m in matched)

def detect_t1_test_imports(root: Path, base_sha: str, head_sha: str, changed: list[tuple[str, str]], cfg: dict[str, Any]) -> tuple[list[str], list[str], bool]:
    t_globs = cfg["downgrade"]["tests_globs"]
    tree_files = set(git(root, "ls-tree", "-r", "--name-only", head_sha).splitlines()) | set(git(root, "ls-tree", "-r", "--name-only", base_sha).splitlines())
    t1_files = {p for p in tree_files if p and is_t1_or_gate(p, cfg)}
    t1_scripts = {Path(p).name for p in t1_files if p.startswith("scripts/")}
    t1_stems, hits, parse_errs, imp_gate = {Path(s).stem for s in t1_scripts}, [], [], False
    for st, rel in changed:
        if not is_test_path(rel, t_globs) or is_t1_or_gate(rel, cfg): continue
        matched, errs, g_hit = [], [], False
        for rev in ([base_sha] if st != "A" else []) + ([head_sha] if st != "D" else []):
            if sh(["git", "-C", str(root), "cat-file", "-e", f"{rev}:{rel}"], root, check=False).returncode != 0: continue
            m, e, g = _scan_test_refs(rel, git(root, "show", f"{rev}:{rel}"), cfg, t1_files, t1_scripts, t1_stems)
            matched.extend(m); g_hit = g_hit or g
            if rev == head_sha: errs.extend(e)
        if matched: hits.append(f"{rel}->{sorted(set(matched))[0]}")
        if errs: parse_errs.extend(sorted(set(errs)))
        imp_gate = imp_gate or g_hit or bool(errs)
    return hits, parse_errs, imp_gate

def count_non_test_diff_lines(diff_txt: str, t_globs: list[str]) -> int:
    return sum(1 for cur, _, _ in iter_diff_lines(diff_txt) if not is_test_path(cur, t_globs))

def classify_tier(changed: list[tuple[str, str]], cfg: dict[str, Any], sg: list[str], has_rem: bool, t1_imp: list[str] | None = None, imp_gate: bool = False) -> str:
    gate_touched, t1_test_touched, tiers, t_globs = imp_gate, False, [], cfg["downgrade"]["tests_globs"]
    for _, rel in changed:
        m = ["T1"] if matches_any(rel, cfg["gate_infra_paths"]) else []
        if matches_any(rel, t_globs) and not ((Path(rel).name.startswith("test_") and rel.endswith(".py")) or bool(re.search(r"\.(?:test|spec)\.[^./]+$", rel))): m.append("T1")
        if rel.endswith((".pyc", ".pyo", ".so", ".pyd")) or ((rel.endswith(".py") or not matches_any(rel, cfg["T3"])) and any(p.split(".", 1)[0] in STDLIB_MODS for p in Path(rel).parts)): m.append("T1")
        gate_touched = gate_touched or bool(m)
        if is_test_path(rel, t_globs) and matches_any(rel, cfg["T1"]): t1_test_touched = True
        m += [t for t in ("T1", "T2", "T3") if matches_any(rel, cfg[t])]
        tiers.append(max(m, key=lambda t: TIER_RANK[t]) if m else str(cfg["default_tier"]))
    if t1_imp: tiers.append("T1")
    pt, additive = max(tiers, key=lambda t: TIER_RANK[t]), all(st in ("A", "M") and matches_any(r, t_globs) for st, r in changed)
    if pt == "T1" and cfg["downgrade"]["tests_only_to_t2"] and not gate_touched and not t1_test_touched and not t1_imp and not sg and not has_rem and additive: pt = "T2"
    return "T1" if sg else pt

def model_slug(name: str) -> str: return re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
def model_family(name: str) -> str:
    fam = re.sub(r"(?:-(?:xhigh|high|medium|low|minimal|fast|thinking))+$", "", model_slug(name))
    return "gemini-4-neon" if fam == "gemini-pro-orchestrator-neon" else fam
def is_disallowed_auditor(raw_name: str, patterns: list[str] | tuple[str, ...]) -> bool:
    slug = model_slug(raw_name)
    return not slug or any(fnmatch.fnmatchcase(slug, pat.strip().lower()) for pat in patterns)

def _load_audit_record(rpath: Path) -> tuple[dict[str, Any], bool]:
    if not rpath.is_file(): fail(f"missing blind audit record: {rpath}")
    text = rpath.read_text(encoding="utf-8")
    if rpath.suffix.lower() == ".json" or text.lstrip().startswith("{"):
        try: obj = json.loads(text)
        except json.JSONDecodeError as exc: fail(f"invalid audit JSON in {rpath}: {exc}")
        if not isinstance(obj, dict): fail(f"audit JSON must be an object: {rpath}")
        return obj, True
    lines = text.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---" or "---" not in [x.strip() for x in lines[1:]]: fail(f"invalid frontmatter in {rpath}")
    return parse_yaml("\n".join(lines[1:next(i for i, ln in enumerate(lines[1:], 1) if ln.strip() == "---")])), False

def validate_review(rpath: Path, root: Path, hashes: dict[str, str], pt: str, sg: list[str], cfg: dict[str, Any], cli_author_tier: str | None = None) -> str:
    fm, is_json = _load_audit_record(rpath)
    for k in ("branch", "base_sha", "head_sha", "tree_sha"):
        if str(fm.get(k, "")).strip() != hashes[k]: fail(f"audit binding mismatch for {k}")
    pv, p8 = str(fm.get("patch_id_verbatim", "") or "").strip(), str(fm.get("patch_id8", "") or "").strip()
    if pv:
        if pv != hashes["patch_id_verbatim"] or (p8 and p8 != hashes["patch_id_verbatim"][:8]): fail("audit binding mismatch for patch_id_verbatim")
    elif not is_json or p8 != hashes["patch_id_verbatim"][:8]:
        fail("audit binding mismatch for patch_id_verbatim")
    raw_am, raw_um = str(fm.get("author_model", "") or ""), str(fm.get("auditor_model", "") or "")
    if is_disallowed_auditor(raw_um, cfg["audit"]["disallowed_auditor_patterns"]): fail(f"disallowed auditor model: {raw_um!r}")
    am, um = model_family(raw_am), model_family(raw_um)
    if not am or not um or am == um: fail(f"missing or non-heterogeneous model family ({am!r} vs {um!r})")
    s_norm = lambda v: str(v).strip() if isinstance(v, (str, int)) and not isinstance(v, bool) else ""
    aud_s, auth_s = s_norm(fm.get("auditor_session")), s_norm(fm.get("author_session"))
    if not aud_s or not auth_s or aud_s == auth_s or aud_s.lower() in ("null", "~", "none") or auth_s.lower() in ("null", "~", "none") or fm.get("verdict") not in ("PASS", "PASS+NOTES"):
        fail("audit requires distinct auditor_session, non-empty author_session, and PASS/PASS+NOTES verdict")
    if "auditor_log" in fm and fm["auditor_log"] is not None:
        lp = Path(str(fm["auditor_log"])); lp = lp if lp.is_absolute() else (root / lp)
        if not lp.is_file() or lp.stat().st_size == 0: fail(f"missing or empty auditor_log: {lp}")
    if type(fm.get("open_act_on")) is not int or fm.get("open_act_on") != 0 or fm.get("verify_rerun") is not True:
        fail("audit requires integer open_act_on: 0 and verify_rerun: true")
    at, ut = str(fm.get("author_tier", pt) or pt).strip(), str(fm.get("auditor_tier", "T1") or "T1").strip()
    if at not in TIER_RANK or ut not in TIER_RANK or (cli_author_tier and cli_author_tier not in TIER_RANK): fail(f"invalid audit tier: {at}, {ut}")
    return max([pt, at, ut, "T1" if sg else "T3"] + ([cli_author_tier] if cli_author_tier else []), key=lambda t: TIER_RANK[t])

def unittest_counts(target: Path, only: list[str] | None = None) -> tuple[int, int, set[str]]:
    if not (target / "tests").is_dir(): return 0, 0, set()
    env = {**{k: v for k, v in os.environ.items() if k not in MAKE_SCRUB}, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(target)}
    code = (
        "import importlib.util,io,json,os,sys,unittest\n_w,_d,_x=os.write,json.dumps,sys.exit\n"
        "fp,fd,tok=sys.argv[1:4];sys.argv[1:]=[]\nsp=importlib.util.spec_from_file_location(os.path.splitext(os.path.basename(fp))[0],fp)\n"
        "m=importlib.util.module_from_spec(sp);sys.modules[sp.name]=m;sp.loader.exec_module(m)\nif hasattr(m,'load_tests'):_x(2)\n"
        "class R(unittest.TextTestResult):\n def __init__(s,*a,**k):super().__init__(*a,**k);s.ok=[]\n def addSuccess(s,t):super().addSuccess(t);s.ok.append(t.id())\n"
        "r=unittest.TextTestRunner(stream=io.StringIO(),verbosity=0,resultclass=R).run(unittest.defaultTestLoader.loadTestsFromModule(m))\n"
        "if not r.wasSuccessful():_x(1)\nelse:_w(int(fd),_d([tok,r.testsRun,len(r.skipped)+len(r.expectedFailures),r.ok]).encode())"
    )
    tot_r, tot_s, ids = 0, 0, set()
    files = sorted((target / r for r in only if (target / r).is_file()) if only is not None else (target / "tests").rglob("test_*.py"))
    for p in files:
        r_fd, w_fd = os.pipe(); tok = os.urandom(8).hex()
        try:
            with tempfile.TemporaryFile() as ef:
                pr = subprocess.Popen([sys.executable, "-B", "-c", code, str(p), str(w_fd), tok], cwd=str(target), env=env, pass_fds=(w_fd,), stdout=subprocess.DEVNULL, stderr=ef)
                os.close(w_fd); w_fd = -1
                with os.fdopen(r_fd, "rb") as fh: r_fd = -1; buf = fh.read()
                rc = pr.wait(); ef.seek(0); err = ef.read().decode("utf-8", "replace").strip()
        finally:
            if w_fd >= 0: os.close(w_fd)
            if r_fd >= 0: os.close(r_fd)
        if rc != 0: fail(f"test failure in {p.name}: {err}")
        try: d = json.loads(buf.decode("utf-8"))
        except Exception: fail(f"missing/invalid test runner result for {p.name}")
        if not (isinstance(d, list) and len(d) == 4 and d[0] == tok): fail(f"spoofed/incomplete test result for {p.name}")
        tot_r += int(d[1]); tot_s += int(d[2]); rel = p.relative_to(target).as_posix()
        ids.update(f"{rel}::{tid}" for tid in d[3])
    return tot_r, tot_s, ids

def run_gates(target: Path, tier: str, ev_dir: Path, cfg: dict[str, Any]) -> tuple[bool, str]:
    ev = str(ev_dir)
    env = {**{k: v for k, v in os.environ.items() if k not in MAKE_SCRUB}, "PYTHONDONTWRITEBYTECODE": "1", "LAND_EVIDENCE_DIR": ev, "VERIFY_EVIDENCE_DIR": ev, "TA_EVIDENCE_DIR": ev}
    for cmd in [shlex.split(cfg["commands"]["check"])] + ([shlex.split(cfg["commands"]["smoke"])] if tier in ("T1", "T2") else []):
        p = sh(cmd, target, env=env, check=False)
        if p.returncode != 0: return False, f"{' '.join(cmd)} failed: {(p.stderr or p.stdout).decode('utf-8', 'replace').strip()}"
    return True, "OK"

def abort_merge_cleanup(root: Path, pre_tag: str, orig_branch: str, reason: str) -> None:
    sh(["git", "-C", str(root), "merge", "--abort"], root, check=False); sh(["git", "-C", str(root), "tag", "-d", pre_tag], root, check=False)
    if orig_branch and orig_branch != "HEAD": sh(["git", "-C", str(root), "checkout", orig_branch], root, check=False)
    fail(reason)

def record_freeze(freeze_p: Path, log_p: Path, payload: dict[str, Any]) -> None:
    write_private(freeze_p, json.dumps(payload, indent=2) + "\n"); write_private(log_p, json.dumps(payload) + "\n", append=True)

def _load_cfg_from_ref(root: Path, ref: str) -> dict[str, Any]:
    return _normalize_cfg(parse_yaml(git(root, "show", f"{ref}:tier-map.yaml")))

def run_locked(root: Path, sroot: Path, args: argparse.Namespace) -> int:
    if args.base != "main": fail("only --base main is permitted")
    main_sha, head_sha = git(root, "rev-parse", "--verify", f"refs/heads/{args.base}").strip(), git(root, "rev-parse", "--verify", f"refs/heads/{args.branch}").strip()
    has_policy = sh(["git", "-C", str(root), "cat-file", "-e", f"{main_sha}:tier-map.yaml"], root, check=False).returncode == 0
    has_gate = sh(["git", "-C", str(root), "cat-file", "-e", f"{main_sha}:scripts/land.py"], root, check=False).returncode == 0
    if has_gate and Path(__file__).read_bytes() != sh(["git", "-C", str(root), "show", f"{main_sha}:scripts/land.py"], root).stdout: fail("running scripts/land.py differs from main")
    if not (has_policy and has_gate) and not args.dry_run: fail("bootstrap gate/policy not yet landed on main; merge bootstrap PR manually")
    cfg = _load_cfg_from_ref(root, main_sha if has_policy else head_sha)
    if args.base != cfg["policy"]["branch_base"] or not re.fullmatch(cfg["policy"]["stage_regex"], args.stage): fail(f"only --base {cfg['policy']['branch_base']} and matching --stage are permitted")
    freeze_p, log_p, rev_dir = sroot / cfg["state"]["freeze_file"], sroot / cfg["state"]["land_log"], sroot / cfg["state"]["review_dir"]
    has_remote = bool(git(root, "remote").strip()) if cfg["policy"]["require_no_remote"] else False
    if freeze_p.is_file() or has_remote or git(root, "status", "--porcelain").strip() or args.branch == args.base: fail("frozen, dirty tree, remote set, or branch == base")
    merge_base = git(root, "merge-base", main_sha, head_sha).strip()
    if not merge_base or head_sha == merge_base: fail("empty diff or invalid merge-base")
    changed = changed_name_status(root, f"{merge_base}...{head_sha}") or fail("empty diff")
    bad_code_globs = cfg["policy"]["disallowed_code_branch_globs"]
    if bad_code_globs and args.branch.startswith(("feat/", "fix/", "chore/", "exp/")) and any(matches_any(p, bad_code_globs) for _, p in changed): fail("disallowed daily/log paths mixed into code PR branch")
    if main_sha != merge_base:
        drift, allowed = changed_name_status(root, f"{merge_base}..{main_sha}"), cfg["main_drift_allowed_paths"]
        if any(not matches_any(p, allowed) for _, p in drift) or not {p for _, p in drift}.isdisjoint({p for _, p in changed}): fail(f"{args.base} drifted on disallowed or overlapping paths; rebase required")
    cenv = clean_git_env()
    diff_b = sh(["git", "-C", str(root), *DIFF_FLAGS, f"{merge_base}...{head_sha}"], root, env=cenv).stdout
    pid_out = git(root, "patch-id", "--verbatim", stdin_b=diff_b, env=cenv).strip()
    patch_id = pid_out.split()[0] if pid_out else fail("empty patch-id")
    diff_txt, t_globs = diff_b.decode("utf-8", "replace"), cfg["downgrade"]["tests_globs"]
    sg, has_rem = detect_anti_self_grading(changed, diff_txt, t_globs)
    t1_imp, neut, imp_gate = detect_t1_test_imports(root, merge_base, head_sha, changed, cfg)
    sg = sorted(set(sg) | set(neut))
    pt = classify_tier(changed, cfg, sg, has_rem, t1_imp, imp_gate)
    if has_policy and sh(["git", "-C", str(root), "cat-file", "-e", f"{head_sha}:tier-map.yaml"], root, check=False).returncode == 0:
        hcfg = _load_cfg_from_ref(root, head_sha)
        h_imp, h_neut, h_gate = detect_t1_test_imports(root, merge_base, head_sha, changed, hcfg)
        t1_imp, sg = sorted(set(t1_imp) | set(h_imp)), sorted(set(sg) | set(h_neut))
        pt = max((pt, classify_tier(changed, hcfg, sg, has_rem, h_imp, h_gate)), key=lambda t: TIER_RANK[t])
    nt_lines = count_non_test_diff_lines(diff_txt, t_globs)
    hashes = {"branch": args.branch, "base_sha": merge_base, "head_sha": head_sha, "tree_sha": git(root, "rev-parse", f"{head_sha}^{{tree}}").strip(), "patch_id_verbatim": patch_id}
    if args.audit:
        ap_raw = Path(args.audit)
        audit_path = ap_raw if ap_raw.is_absolute() else ((root / ap_raw) if (root / ap_raw).is_file() else (sroot / ap_raw))
    else: audit_path = rev_dir / f"{args.branch.replace('/', '-')}.md"
    prelim = max((pt, args.author_tier or "T3"), key=lambda t: TIER_RANK[t])
    ft = "T3" if (prelim == "T3" and not args.audit) else validate_review(audit_path, sroot, hashes, pt, sg, cfg, args.author_tier)
    today, mode = datetime.now(timezone.utc).strftime("%Y-%m-%d"), ("human" if ft == "T1" else "auto")
    if mode == "auto" and log_p.is_file():
        caps = cfg["rate_cap"]
        auto = [r for r in (json.loads(ln) for ln in log_p.read_text(encoding="utf-8").splitlines() if ln.strip()) if (r.get("status") == "LANDED" and r.get("mode") == "auto") or (r.get("autonomous") is True and not r.get("revert_status") and not r.get("revert_sha"))]
        if sum(1 for r in auto if (r.get("date") or r.get("date_utc")) == today) >= caps["per_day"] or sum(1 for r in auto if r.get("stage") == args.stage) >= caps["per_stage"]: fail("autonomous rate cap reached")
    if ft == "T1" and (len(args.approve) != 8 or args.approve != patch_id[:8]): fail(f"T1 requires --approve {patch_id[:8]}")
    large_t1 = ft == "T1" and nt_lines > 300
    if args.dry_run:
        print(json.dumps({"status": "DRY_RUN_OK", "branch": args.branch, "final_tier": ft, "path_tier": pt, "mode": mode, "patch_id8": patch_id[:8], "head_sha": head_sha, "anti_self_grading": sg, "t1_test_imports": t1_imp, "non_test_diff_lines": nt_lines, "large_t1_warning": large_t1}))
        return 0
    ev_dir, wt = sroot / cfg["state"]["evidence_dir"], Path(tempfile.mkdtemp(prefix="land-wt-"))
    wt_base = Path(tempfile.mkdtemp(prefix="land-base-")) if (ft == "T2" and cfg["commands"]["test_runner"] == "unittest_isolated") else None
    try:
        sh(["git", "-C", str(root), "worktree", "add", "--detach", str(wt), head_sha], root)
        linked: list[Path] = []
        for rel in cfg["commands"]["worktree_symlinks"]:
            rp = Path(rel)
            if rp.is_absolute() or ".." in rp.parts: fail(f"unsafe worktree_symlink path: {rel}")
            src, dst = (sroot / rp), (wt / rp)
            probe = rel.rstrip("/") + ("/" if src.is_dir() else "")
            if src.exists() and not dst.exists() and sh(["git", "-C", str(wt), "ls-files", "--error-unmatch", "--", rel], wt, check=False).returncode != 0 and sh(["git", "-C", str(wt), "check-ignore", "-q", "--", probe], wt, check=False).returncode == 0:
                dst.parent.mkdir(parents=True, exist_ok=True); dst.symlink_to(src.resolve()); linked.append(dst)
        ok, msg = run_gates(wt, ft, ev_dir, cfg)
        for p in linked:
            if p.is_symlink(): p.unlink()
        if not ok: fail(f"pre-land worktree gate failed: {msg}")
        if git(wt, "status", "--porcelain").strip(): fail("pre-land gate dirtied worktree")
        if wt_base is not None:
            sh(["git", "-C", str(root), "worktree", "add", "--detach", str(wt_base), merge_base], root)
            b_r, b_s, b_ids = unittest_counts(wt_base); h_r, h_s, h_ids = unittest_counts(wt)
            if git(wt_base, "status", "--porcelain").strip() or git(wt, "status", "--porcelain").strip(): fail("unittest_counts dirtied worktree")
            if h_r < b_r or h_s > b_s or not b_ids.issubset(h_ids): fail(f"runtime test delta downgraded or dropped tests ({b_r}/{b_s} -> {h_r}/{h_s}, dropped={len(b_ids - h_ids)}); T1 human approval required")
            mod_tests = [r for st, r in changed if st in ("M", "T") and is_test_path(r, t_globs)]
            if mod_tests:
                sh(["git", "-C", str(wt), "checkout", merge_base, "--", *mod_tests], wt)
                _, _, m_ids = unittest_counts(wt, mod_tests)
                if git(wt, "ls-files", "--others", "--exclude-standard").strip(): fail("base-test replay dirtied worktree")
                if not {i for i in b_ids if i.split("::", 1)[0] in mod_tests}.issubset(m_ids): fail("unmodified base test regressed or skipped against head code; T1 human approval required")
    finally:
        for w in [wt] + ([wt_base] if wt_base else []):
            sh(["git", "-C", str(root), "worktree", "remove", "--force", str(w)], root, check=False); shutil.rmtree(w, ignore_errors=True)
    if git(root, "rev-parse", "--verify", f"refs/heads/{args.branch}").strip() != head_sha or git(root, "status", "--porcelain").strip(): fail("concurrent branch mutation or dirty workspace before merge")
    orig_branch = git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    sh(["git", "-C", str(root), "checkout", args.base], root)
    pre_tag = f"land/pre-{max([int(t.rsplit('-', 1)[-1]) for t in git(root, 'tag', '-l', 'land/pre-*').splitlines() if t.rsplit('-', 1)[-1].isdigit()], default=0) + 1}"
    sh(["git", "-C", str(root), "tag", "-a", pre_tag, "-m", f"pre-land {args.branch}"], root)
    if sh(["git", "-C", str(root), "merge", "--no-ff", "--no-commit", head_sha], root, check=False).returncode != 0: abort_merge_cleanup(root, pre_tag, orig_branch, f"merge conflict landing {head_sha[:8]}")
    st_pid = git(root, "patch-id", "--verbatim", stdin_b=sh(["git", "-C", str(root), *DIFF_FLAGS, "--cached", main_sha], root, env=cenv).stdout, env=cenv).strip().split()
    if not st_pid or st_pid[0] != patch_id: abort_merge_cleanup(root, pre_tag, orig_branch, "staged merge patch-id differs from audited patch_id; rebase required")
    c_proc = sh(["git", "-C", str(root), "commit", "-m", f"merge({ft}): land {args.branch}", "-m", f"Patch-ID: {patch_id}", "-m", f"Audited-SHA: {head_sha}"], root, check=False)
    if c_proc.returncode != 0: abort_merge_cleanup(root, pre_tag, orig_branch, f"merge commit failed: {(c_proc.stderr or c_proc.stdout).decode('utf-8', 'replace').strip()}")
    m_sha, ts = git(root, "rev-parse", "HEAD").strip(), datetime.now(timezone.utc).isoformat()
    ok, msg = run_gates(root, ft, ev_dir, cfg)
    if not ok:
        base_rec = {"timestamp": ts, "branch": args.branch, "tier": ft, "pre_tag": pre_tag, "failed_merge_sha": m_sha, "reason": msg}
        record_freeze(freeze_p, log_p, {**base_rec, "status": "REVERT_PENDING_FROZEN"})
        rev_p = sh(["git", "-C", str(root), "revert", "--no-edit", "-m", "1", "HEAD"], root, check=False)
        if rev_p.returncode == 0:
            r_sha = git(root, "rev-parse", "HEAD").strip(); record_freeze(freeze_p, log_p, {**base_rec, "revert_sha": r_sha, "status": "REVERTED_AND_FROZEN"})
            fail(f"post-land gate failed; auto-reverted ({r_sha[:8]}) and froze landing: {msg}")
        sh(["git", "-C", str(root), "revert", "--abort"], root, check=False)
        rev_err = (rev_p.stderr or rev_p.stdout).decode("utf-8", "replace").strip()
        record_freeze(freeze_p, log_p, {**base_rec, "revert_error": rev_err, "status": "REVERT_FAILED_AND_FROZEN"})
        fail(f"post-land gate failed AND auto-revert failed; landing FROZEN: {msg} | revert: {rev_err}")
    write_private(log_p, json.dumps({"timestamp": ts, "date": today, "timezone": "UTC", "stage": args.stage, "mode": mode, "branch": args.branch, "final_tier": ft, **hashes, "main_base_sha": main_sha, "pre_tag": pre_tag, "merge_sha": m_sha, "status": "LANDED"}) + "\n", append=True)
    print(f"LAND_PASS branch={args.branch} tier={ft} pre_tag={pre_tag} merge={m_sha[:8]} patch_id8={patch_id[:8]} non_test_diff_lines={nt_lines}" + (" LARGE_T1_WARN" if large_t1 else ""))
    return 0

def _resolve_lock_path(root: Path, sroot: Path, base: str) -> Path:
    if sh(["git", "-C", str(root), "cat-file", "-e", f"refs/heads/{base}:tier-map.yaml"], root, check=False).returncode == 0:
        try: return sroot / _load_cfg_from_ref(root, f"refs/heads/{base}")["state"]["lock_file"]
        except (SystemExit, GateError): pass
    return sroot / "private" / "land.lock"

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Canonical risk-tiered PR landing gate (v2).")
    for opts, kw in ((("--repo",), {"default": ""}), (("--branch",), {"required": True}), (("--base",), {"default": "main"}), (("--approve", "--human-approve", "--approve-patch-id"), {"dest": "approve", "default": ""}), (("--stage",), {"default": "stage1"}), (("--audit",), {"default": ""}), (("--author-tier",), {"choices": ("T1", "T2", "T3"), "default": None}), (("--dry-run",), {"action": "store_true"})):
        ap.add_argument(*opts, **kw)
    args = ap.parse_args(argv)
    start = Path(args.repo).resolve() if args.repo else Path.cwd()
    root = Path(git(start, "rev-parse", "--show-toplevel").strip())
    sroot = state_root(root); lock_p = _resolve_lock_path(root, sroot, args.base)
    lock_p.parent.mkdir(parents=True, exist_ok=True)
    if "private" in lock_p.parts: os.chmod(lock_p.parent, 0o700)
    fd = os.open(str(lock_p), os.O_CREAT | os.O_RDWR, 0o600); os.chmod(lock_p, 0o600)
    try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError: os.close(fd); fail(f"another land process holds {lock_p}")
    try: return run_locked(root, sroot, args)
    finally: os.close(fd)

if __name__ == "__main__": raise SystemExit(main())
