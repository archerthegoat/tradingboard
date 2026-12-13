"""Unit tests for `tier-map.yaml`, `scripts/land.py`, and `verify-tradingboard` isolation guards."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


land = _load_module("tb_land_gate", REPO_ROOT / "scripts" / "land.py")
control_tb = _load_module(
    "tb_control_tb",
    REPO_ROOT / ".agents" / "skills" / "verify-tradingboard" / "scripts" / "control_tb.py",
)


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _init_repo(
    tmp_path: Path,
    *,
    check_cmd: str = "true",
    smoke_cmd: str = "true",
    extra_gitignore: str = "",
) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test Bot")
    tmap_text = (
        (REPO_ROOT / "tier-map.yaml")
        .read_text(encoding="utf-8")
        .replace('check: "make check"', f'check: "{check_cmd}"')
        .replace('smoke: "make verify-smoke"', f'smoke: "{smoke_cmd}"')
    )
    (repo / "tier-map.yaml").write_text(tmap_text, encoding="utf-8")
    (repo / "scripts").mkdir()
    shutil.copy2(REPO_ROOT / "scripts" / "land.py", repo / "scripts" / "land.py")
    if extra_gitignore:
        (repo / ".gitignore").write_text(extra_gitignore, encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / "note.md").write_text("base\n", encoding="utf-8")
    (repo / "backend" / "tests").mkdir(parents=True)
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "def test_ok():\n    assert 1 == 1\n    assert 2 == 2\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: init")
    return repo


def _branch_hashes(repo: Path, branch: str) -> dict[str, str]:
    base_sha = _git(repo, "merge-base", "main", branch)
    head_sha = _git(repo, "rev-parse", branch)
    tree_sha = _git(repo, "rev-parse", f"{branch}^{{tree}}")
    cenv = land.clean_git_env()
    diff_b = subprocess.run(
        ["git", "-C", str(repo), *land.DIFF_FLAGS, f"{base_sha}...{head_sha}"],
        capture_output=True,
        env=cenv,
        check=True,
    ).stdout
    pid_out = subprocess.run(
        ["git", "-C", str(repo), "patch-id", "--verbatim"],
        input=diff_b,
        capture_output=True,
        env=cenv,
        check=True,
    ).stdout.decode("utf-8", "replace")
    patch_id = pid_out.strip().split()[0]
    return {
        "branch": branch,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "tree_sha": tree_sha,
        "patch_id_verbatim": patch_id,
        "patch_id8": patch_id[:8],
    }


def _write_audit(repo: Path, branch: str, *, fmt: str = "json", **overrides) -> Path:
    hashes = _branch_hashes(repo, branch)
    payload = {
        "branch": branch,
        "base_sha": hashes["base_sha"],
        "head_sha": hashes["head_sha"],
        "tree_sha": hashes["tree_sha"],
        "patch_id_verbatim": hashes["patch_id_verbatim"],
        "patch_id8": hashes["patch_id8"],
        "author_model": "gemini-4-neon-xhigh",
        "auditor_model": "gemini-4-hydrogen-xhigh",
        "author_session": "author-sess-1",
        "auditor_session": "auditor-sess-2",
        "author_tier": "T2",
        "auditor_tier": "T2",
        "open_act_on": 0,
        "verify_rerun": True,
        "verdict": "PASS",
    }
    payload.update(overrides)
    stem = f"audit-{branch.replace('/', '_')}"
    if fmt == "md":
        out = repo.parent / f"{stem}.md"
        lines = ["---"]
        for k, v in payload.items():
            if isinstance(v, bool):
                lines.append(f"{k}: {'true' if v else 'false'}")
            elif v is None:
                lines.append(f"{k}: null")
            else:
                lines.append(f"{k}: {v}")
        lines.extend(["---", "", "# Audit Notes", ""])
        out.write_text("\n".join(lines), encoding="utf-8")
        return out
    out = repo.parent / f"{stem}.json"
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out


def _run_land(
    repo: Path,
    *,
    branch: str,
    stage: str = "v4-1",
    audit: Path | None = None,
    approve: str = "",
    author_tier: str = "",
    dry_run: bool = False,
) -> subprocess.CompletedProcess[str]:
    import sys

    cmd = [
        sys.executable,
        "-IB",
        str(repo / "scripts" / "land.py"),
        "--repo",
        str(repo),
        "--branch",
        branch,
        "--stage",
        stage,
    ]
    if audit is not None:
        cmd.extend(["--audit", str(audit)])
    if approve:
        cmd.extend(["--approve", approve])
    if author_tier:
        cmd.extend(["--author-tier", author_tier])
    if dry_run:
        cmd.append("--dry-run")
    return subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True, check=False)


def test_tier_map_parses_and_classifies_paths():
    tmap = land.parse_tier_map(REPO_ROOT / "tier-map.yaml")
    assert tmap.default_tier == "T1"
    assert tmap.max_auto_lands_per_day == 5
    assert tmap.max_auto_lands_per_stage == 10
    assert tmap.freeze_lock == ".git/land-freeze.lock"
    assert tmap.ledger == ".git/land-ledger.jsonl"
    assert tmap.raw["policy"]["require_no_remote"] is False
    assert tmap.raw["commands"]["test_runner"] == "external"
    assert tmap.raw["commands"]["worktree_symlinks"] == [
        "backend/.venv",
        "frontend/node_modules",
    ]
    assert "gemini-pro-orchestrator" in tmap.raw["audit"]["disallowed_auditor_patterns"]

    assert land.classify_paths(["tier-map.yaml"], tmap) == ("T1", True)
    assert land.classify_paths(["scripts/land.py"], tmap) == ("T1", True)
    assert land.classify_paths(["scripts/check_bot_pr_guard.py"], tmap) == ("T1", True)
    assert land.classify_paths(["scripts/check_workflows_yaml.mjs"], tmap) == ("T1", True)
    assert land.classify_paths(["scripts/check_workflows_yaml.test.mjs"], tmap) == ("T1", True)
    assert land.classify_paths([".agents/skills/verify-tradingboard/SKILL.md"], tmap) == (
        "T1",
        True,
    )
    assert land.classify_paths([".github/workflows/ci.yml"], tmap) == ("T1", True)
    assert land.classify_paths(["backend/tests/test_style.py"], tmap) == ("T1", True)
    assert land.classify_paths(["backend/tests/test_land_gate.py"], tmap) == ("T1", True)
    assert land.classify_paths(["backend/tests/test_bot_pr_guard.py"], tmap) == ("T1", True)
    assert land.classify_paths(["backend/tests/test_downstream_contract.py"], tmap) == (
        "T1",
        True,
    )
    assert land.classify_paths([".env.example"], tmap) == ("T1", False)
    assert land.classify_paths([".gitignore"], tmap) == ("T1", False)
    assert land.classify_paths(["backend/app/data/fmp.py"], tmap) == ("T1", False)
    assert land.classify_paths(["backend/app/domain/valuation.py"], tmap) == ("T1", False)
    assert land.classify_paths(["backend/app/domain/new_module.py"], tmap) == ("T1", False)
    assert land.classify_paths(["backend/app/domain/sub/new_module.py"], tmap) == ("T1", False)
    assert land.classify_paths(["frontend/src/App.tsx"], tmap) == ("T2", False)
    assert land.classify_paths(["backend/tests/test_refresh.py"], tmap) == ("T2", False)
    assert land.classify_paths(["docs/PRD.md"], tmap) == ("T3", False)
    assert land.classify_paths([".github/PULL_REQUEST_TEMPLATE.md"], tmap) == ("T3", False)
    assert land.classify_paths([".agents/skills/tradingboard-operator/SKILL.md"], tmap) == (
        "T3",
        False,
    )
    # Schema v2 fails closed to T1 on unmapped paths.
    assert land.classify_paths(["unmapped/new_file.txt"], tmap) == ("T1", False)


def test_anti_self_grading_escalates_assert_drop_skip_and_deleted_test(tmp_path):
    repo = _init_repo(tmp_path)
    t_globs = land.parse_tier_map(REPO_ROOT / "tier-map.yaml").raw["downgrade"]["tests_globs"]

    def _scan(branch: str) -> list[str]:
        changed = land.changed_name_status(repo, f"main...{branch}")
        diff_txt = subprocess.run(
            ["git", "-C", str(repo), *land.DIFF_FLAGS, f"main...{branch}"],
            capture_output=True,
            text=True,
            env=land.clean_git_env(),
            check=True,
        ).stdout
        hits, _ = land.detect_anti_self_grading(changed, diff_txt, t_globs)
        return hits

    # 1. Lowered assertion count
    _git(repo, "checkout", "-b", "feat/drop-assert", "main")
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "def test_ok():\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    _git(repo, "add", "backend/tests/test_sample.py")
    _git(repo, "commit", "-m", "test: drop assertion")
    assert any("lowered asserts" in r for r in _scan("feat/drop-assert"))

    # 2. Added pytest.mark.skip / pytestmark / parametrize xfail
    _git(repo, "checkout", "-b", "feat/add-skip", "main")
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "import pytest\n\n@pytest.mark.skip(reason='later')\n"
        "def test_ok():\n    assert 1 == 1\n    assert 2 == 2\n",
        encoding="utf-8",
    )
    _git(repo, "add", "backend/tests/test_sample.py")
    _git(repo, "commit", "-m", "test: add skip")
    assert any("skip/xfail" in r for r in _scan("feat/add-skip"))

    _git(repo, "checkout", "-b", "feat/pytestmark-skip", "main")
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "import pytest\n"
        "pytestmark = pytest.mark.skip(reason='bypass')\n"
        "def test_ok():\n    assert 1 == 1\n    assert 2 == 2\n",
        encoding="utf-8",
    )
    _git(repo, "add", "backend/tests/test_sample.py")
    _git(repo, "commit", "-m", "test: add pytestmark skip")
    assert any("skip/xfail" in r for r in _scan("feat/pytestmark-skip"))

    _git(repo, "checkout", "-b", "feat/param-xfail", "main")
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "import pytest\n"
        "@pytest.mark.parametrize('x', [pytest.param(1, marks=pytest.mark.xfail)])\n"
        "def test_ok(x):\n    assert x == 1\n    assert 2 == 2\n",
        encoding="utf-8",
    )
    _git(repo, "add", "backend/tests/test_sample.py")
    _git(repo, "commit", "-m", "test: add param xfail")
    assert any("skip/xfail" in r for r in _scan("feat/param-xfail"))

    # 3. Deleted test file and moved test file out of test suite (--no-renames reports D)
    _git(repo, "checkout", "-b", "feat/del-test", "main")
    (repo / "backend" / "tests" / "test_sample.py").unlink()
    _git(repo, "add", "-u")
    _git(repo, "commit", "-m", "test: delete file")
    assert any("deleted test" in r for r in _scan("feat/del-test"))

    _git(repo, "checkout", "-b", "feat/rename-test-out", "main")
    _git(repo, "mv", "backend/tests/test_sample.py", "docs/moved_sample.txt")
    _git(repo, "commit", "-m", "chore: move test out")
    assert any("deleted test" in r for r in _scan("feat/rename-test-out"))


def test_audit_validation_swarm_cross_model_and_disallowed_auditors(tmp_path):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "feat/t2-ui", "main")
    (repo / "frontend" / "src").mkdir(parents=True)
    (repo / "frontend" / "src" / "Demo.tsx").write_text("export const x = 1\n", encoding="utf-8")
    _git(repo, "add", "frontend/src/Demo.tsx")
    _git(repo, "commit", "-m", "feat: demo")
    _git(repo, "checkout", "main")

    # 1. Swarm cross-model Claude T2 audit passes autonomously (no T1 escalation).
    claude_json = _write_audit(repo, "feat/t2-ui", auditor_model="claude-sonnet-5-5-high")
    ok_claude = _run_land(repo, branch="feat/t2-ui", audit=claude_json, dry_run=True)
    assert ok_claude.returncode == 0, ok_claude.stderr
    summary_c = json.loads(ok_claude.stdout)
    assert summary_c["final_tier"] == "T2"
    assert summary_c["mode"] == "auto"

    # 2. Markdown frontmatter + Orchestrator (Neon) author audited by Hydrogen passes at T2.
    hydro_md = _write_audit(
        repo,
        "feat/t2-ui",
        fmt="md",
        author_model="gemini-pro-orchestrator-neon",
        auditor_model="gemini-4-hydrogen-xhigh",
    )
    ok_hydro = _run_land(repo, branch="feat/t2-ui", audit=hydro_md, dry_run=True)
    assert ok_hydro.returncode == 0, ok_hydro.stderr
    assert json.loads(ok_hydro.stdout)["final_tier"] == "T2"

    # 3. Mismatched patch_id, same model family, identical session, open_act_on, verify_rerun fail.
    bad_patch = _write_audit(repo, "feat/t2-ui", patch_id_verbatim="", patch_id8="00000000")
    r_bad_p = _run_land(repo, branch="feat/t2-ui", audit=bad_patch, dry_run=True)
    assert r_bad_p.returncode != 0 and "patch_id_verbatim" in r_bad_p.stderr

    same_fam = _write_audit(
        repo,
        "feat/t2-ui",
        author_model="gemini-pro-orchestrator-neon",
        auditor_model="gemini-4-neon-medium",
    )
    r_same = _run_land(repo, branch="feat/t2-ui", audit=same_fam, dry_run=True)
    assert r_same.returncode != 0 and "non-heterogeneous" in r_same.stderr

    same_sess = _write_audit(
        repo, "feat/t2-ui", author_session="same-id", auditor_session="same-id"
    )
    r_sess = _run_land(repo, branch="feat/t2-ui", audit=same_sess, dry_run=True)
    assert r_sess.returncode != 0 and "distinct auditor_session" in r_sess.stderr

    open_item = _write_audit(repo, "feat/t2-ui", open_act_on=1)
    r_open = _run_land(repo, branch="feat/t2-ui", audit=open_item, dry_run=True)
    assert r_open.returncode != 0 and "open_act_on" in r_open.stderr

    no_rerun = _write_audit(repo, "feat/t2-ui", verify_rerun=False)
    r_rerun = _run_land(repo, branch="feat/t2-ui", audit=no_rerun, dry_run=True)
    assert r_rerun.returncode != 0 and "verify_rerun" in r_rerun.stderr

    # 4. Disallowed lightweight/fast/carbon/argon/raw-orchestrator auditors fail closed.
    for bad_aud in (
        "gemini-3-flash",
        "Gemini 3 Flash",
        "gemini-pro-orchestrator",
        "gemini-4-carbon-high",
        "gemini-pro-orchestrator-argon",
        "claude-haiku-4-5",
        "gpt-5-mini",
    ):
        aud_p = _write_audit(repo, "feat/t2-ui", auditor_model=bad_aud)
        res = _run_land(repo, branch="feat/t2-ui", audit=aud_p, dry_run=True)
        assert res.returncode != 0, f"expected disallowed auditor rejection for {bad_aud}"
        assert "disallowed auditor" in res.stderr


def test_t1_requires_human_hash_and_merges_no_ff_with_pre_tag(tmp_path):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "feat/t1-data", "main")
    (repo / "backend" / "app" / "data").mkdir(parents=True)
    (repo / "backend" / "app" / "data" / "cboe.py").write_text("X = 1\n", encoding="utf-8")
    _git(repo, "add", "backend/app/data/cboe.py")
    _git(repo, "commit", "-m", "feat: cboe")
    _git(repo, "checkout", "main")

    audit = _write_audit(repo, "feat/t1-data", author_tier="T1", auditor_tier="T1")
    pid8 = _branch_hashes(repo, "feat/t1-data")["patch_id8"]

    no_approve = _run_land(repo, branch="feat/t1-data", audit=audit, dry_run=False)
    assert no_approve.returncode != 0 and f"--approve {pid8}" in no_approve.stderr

    res = _run_land(repo, branch="feat/t1-data", audit=audit, approve=pid8, dry_run=False)
    assert res.returncode == 0, res.stderr
    assert "LAND_PASS" in res.stdout
    assert "tier=T1" in res.stdout
    assert "pre_tag=land/pre-1" in res.stdout
    assert "land/pre-1" in _git(repo, "tag", "-l")
    # Merge commit must have 2 parents (--no-ff).
    parents = _git(repo, "rev-list", "--parents", "-n", "1", "main").split()
    assert len(parents) == 3
    ledger = repo / ".git" / "land-ledger.jsonl"
    assert ledger.is_file()
    row = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
    assert row["status"] == "LANDED" and row["mode"] == "human" and row["final_tier"] == "T1"


def test_post_land_smoke_failure_auto_reverts_and_freezes_subsequent_lands(tmp_path):
    # Pre-land check runs in detached worktree (HEAD == "HEAD"); post-land runs on main.
    check_cmd = (
        "python3 -c 'import subprocess,sys; "
        'b=subprocess.check_output(["git","rev-parse","--abbrev-ref","HEAD"],text=True).strip(); '
        'sys.exit(1 if b=="main" else 0)\''
    )
    repo = _init_repo(tmp_path, check_cmd=check_cmd)
    _git(repo, "checkout", "-b", "docs/bad-post", "main")
    (repo / "docs" / "note.md").write_text("updated\n", encoding="utf-8")
    _git(repo, "add", "docs/note.md")
    _git(repo, "commit", "-m", "docs: update")
    _git(repo, "checkout", "main")

    res = _run_land(repo, branch="docs/bad-post", stage="v4-0", dry_run=False)
    assert res.returncode != 0 and "auto-reverted" in res.stderr

    freeze_file = repo / ".git" / "land-freeze.lock"
    assert freeze_file.is_file()
    assert json.loads(freeze_file.read_text(encoding="utf-8"))["status"] == "REVERTED_AND_FROZEN"
    assert (repo / "docs" / "note.md").read_text(encoding="utf-8") == "base\n"
    assert _git(repo, "log", "-n", "1", "--pretty=%s", "main").startswith("Revert ")

    # Subsequent land must stay blocked while freeze lock exists.
    _git(repo, "checkout", "-b", "docs/next", "main")
    (repo / "docs" / "note2.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "docs/note2.md")
    _git(repo, "commit", "-m", "docs: next")
    _git(repo, "checkout", "main")
    res_frozen = _run_land(repo, branch="docs/next", stage="v4-0", dry_run=True)
    assert res_frozen.returncode != 0 and "frozen" in res_frozen.stderr


def test_rate_caps_count_both_v2_and_historical_v1_ledger_entries(tmp_path):
    from datetime import UTC, datetime

    repo = _init_repo(tmp_path)
    today = datetime.now(UTC).strftime("%Y-%m-%d")

    # Seed 4 historical TB v1 entries + 1 v2 entry for today -> 5/day cap reached.
    ledger = repo / ".git" / "land-ledger.jsonl"
    v1_rows = [
        json.dumps(
            {
                "date_utc": today,
                "stage": "v4-1",
                "autonomous": True,
                "branch": f"docs/v1-{i}",
            }
        )
        for i in range(4)
    ]
    v2_row = json.dumps(
        {
            "date": today,
            "stage": "v4-1",
            "mode": "auto",
            "status": "LANDED",
            "branch": "docs/v2-4",
        }
    )
    ledger.write_text("\n".join([*v1_rows, v2_row]) + "\n", encoding="utf-8")

    _git(repo, "checkout", "-b", "docs/cap-day", "main")
    (repo / "docs" / "f5.md").write_text("5\n", encoding="utf-8")
    _git(repo, "add", "docs/f5.md")
    _git(repo, "commit", "-m", "docs: 5")
    _git(repo, "checkout", "main")

    r_day = _run_land(repo, branch="docs/cap-day", stage="v4-1", dry_run=True)
    assert r_day.returncode != 0 and "rate cap" in r_day.stderr

    # Seed 10 historical v1 entries on past dates for stage v4-1 -> blocks v4-1, allows v4-2.
    stage_rows = [
        json.dumps(
            {
                "date_utc": f"2026-10-{10 + i:02d}",
                "stage": "v4-1",
                "autonomous": True,
                "branch": f"docs/old-{i}",
            }
        )
        for i in range(10)
    ]
    ledger.write_text("\n".join(stage_rows) + "\n", encoding="utf-8")
    r_stage_block = _run_land(repo, branch="docs/cap-day", stage="v4-1", dry_run=True)
    assert r_stage_block.returncode != 0 and "rate cap" in r_stage_block.stderr

    r_stage_ok = _run_land(repo, branch="docs/cap-day", stage="v4-2", dry_run=True)
    assert r_stage_ok.returncode == 0, r_stage_ok.stderr
    assert json.loads(r_stage_ok.stdout)["mode"] == "auto"

    # Invalid stage string must fail closed.
    r_bad_stage = _run_land(repo, branch="docs/cap-day", stage="bad stage!", dry_run=True)
    assert r_bad_stage.returncode != 0 and "--stage" in r_bad_stage.stderr


def test_worktree_symlinks_injects_ignored_deps_and_cleans_before_status(tmp_path):
    check_cmd = (
        "python3 -c 'from pathlib import Path; import sys; "
        'ok=Path("backend/.venv/marker").is_file() and '
        'Path("frontend/node_modules/marker").is_file(); '
        "sys.exit(0 if ok else 1)'"
    )
    repo = _init_repo(
        tmp_path,
        check_cmd=check_cmd,
        extra_gitignore=".venv/\nnode_modules/\n",
    )
    (repo / "backend" / ".venv").mkdir(parents=True)
    (repo / "backend" / ".venv" / "marker").write_text("ok\n", encoding="utf-8")
    (repo / "frontend" / "node_modules").mkdir(parents=True)
    (repo / "frontend" / "node_modules" / "marker").write_text("ok\n", encoding="utf-8")

    _git(repo, "checkout", "-b", "docs/wt-symlinks", "main")
    (repo / "docs" / "sym.md").write_text("symlinks work\n", encoding="utf-8")
    _git(repo, "add", "docs/sym.md")
    _git(repo, "commit", "-m", "docs: verify worktree symlinks")
    _git(repo, "checkout", "main")

    res = _run_land(repo, branch="docs/wt-symlinks", stage="v4-1", dry_run=False)
    assert res.returncode == 0, res.stderr
    assert "LAND_PASS" in res.stdout
    assert (repo / "docs" / "sym.md").read_text(encoding="utf-8") == "symlinks work\n"


def test_makefile_land_defaults_to_dry_run():
    dry_default = subprocess.run(
        ["make", "-n", "-C", str(REPO_ROOT), "land", "BRANCH=feat/demo"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "--dry-run" in dry_default

    live_override = subprocess.run(
        ["make", "-n", "-C", str(REPO_ROOT), "land", "BRANCH=feat/demo", "DRY_RUN=0"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "--dry-run" not in live_override


def test_verify_control_tb_refuses_port_4200_and_nested_evidence_dir(capsys):
    rc_port = control_tb.main(["launch", "--run-id", "guard-test", "--port", "4200"])
    assert rc_port == 1
    assert "4200" in capsys.readouterr().err

    rc_dir = control_tb.main(
        [
            "launch",
            "--run-id",
            "guard-test",
            "--port",
            "4299",
            "--evidence-dir",
            "/tmp/tb-verify-guard-test/inside",
        ]
    )
    assert rc_dir == 1
    assert "evidence-dir" in capsys.readouterr().err


def test_branch_modifying_tier_map_cannot_self_downgrade(tmp_path):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "feat/downgrade-tier-map", "main")
    (repo / "tier-map.yaml").write_text(
        "schema_version: 2\n"
        "default_tier: T3\n"
        "gate_infra_paths:\n"
        "  - nonexistent-only\n"
        "T1:\n"
        "  - nonexistent-t1\n"
        "T2:\n"
        "  - nonexistent-t2\n"
        "T3:\n"
        "  - tier-map.yaml\n",
        encoding="utf-8",
    )
    _git(repo, "add", "tier-map.yaml")
    _git(repo, "commit", "-m", "chore: attempt self-downgrade")
    _git(repo, "checkout", "main")

    # Classification MUST use main:tier-map.yaml -> T1 + audit required.
    no_audit = _run_land(repo, branch="feat/downgrade-tier-map", stage="v4-1", dry_run=True)
    assert no_audit.returncode != 0 and "missing blind audit" in no_audit.stderr

    audit = _write_audit(repo, "feat/downgrade-tier-map", author_tier="T1", auditor_tier="T1")
    pid8 = _branch_hashes(repo, "feat/downgrade-tier-map")["patch_id8"]
    ok = _run_land(
        repo,
        branch="feat/downgrade-tier-map",
        audit=audit,
        approve=pid8,
        stage="v4-1",
        dry_run=True,
    )
    assert ok.returncode == 0, ok.stderr
    summary = json.loads(ok.stdout)
    assert summary["final_tier"] == "T1"
    assert summary["path_tier"] == "T1"
    assert summary["mode"] == "human"


def test_malformed_tier_map_and_invalid_inputs_fail_closed(tmp_path):
    bad_colon = "default_tier: T1\nrate_cap:\n  per_day 5\ngate_infra_paths:\n  - Makefile\n"
    with pytest.raises(land.GateError, match="malformed YAML"):
        land.parse_tier_map_text(bad_colon)

    bad_tier = "default_tier: T9\ngate_infra_paths:\n  - Makefile\n"
    with pytest.raises(land.GateError, match="invalid default_tier"):
        land.parse_tier_map_text(bad_tier)

    no_gate = "default_tier: T1\ngate_infra_paths: []\n"
    with pytest.raises(land.GateError, match="non-empty gate_infra_paths"):
        land.parse_tier_map_text(no_gate)

    dup_key = "default_tier: T1\ndefault_tier: T2\ngate_infra_paths:\n  - Makefile\n"
    with pytest.raises(land.GateError, match="duplicate YAML key"):
        land.parse_tier_map_text(dup_key)

    quoted_ok = (
        'default_tier: "T1"\n'
        "gate_infra_paths:\n"
        '  - "tier-map.yaml"\n'
        "T1:\n"
        "  - 'backend/app/db.py'\n"
    )
    tmap = land.parse_tier_map_text(quoted_ok)
    assert land.classify_paths(["tier-map.yaml"], tmap) == ("T1", True)
    assert land.classify_paths(["backend/app/db.py"], tmap) == ("T1", False)

    # Non-branch ref HEAD and non-UTF-8/invalid JSON audit file fail closed.
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "docs/bin-audit", "main")
    (repo / "docs" / "ag.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "docs/ag.md")
    _git(repo, "commit", "-m", "docs: audit guard")
    _git(repo, "checkout", "main")

    r_head = _run_land(repo, branch="HEAD", stage="v4-1", dry_run=True)
    assert r_head.returncode != 0

    bad_audit = tmp_path / "binary-audit.json"
    bad_audit.write_text("{not-json", encoding="utf-8")
    r_bin = _run_land(repo, branch="docs/bin-audit", audit=bad_audit, stage="v4-1", dry_run=True)
    assert r_bin.returncode != 0 and "invalid audit JSON" in r_bin.stderr


def test_verify_control_tb_refuses_bad_run_id_and_prod_db_in_cli(tmp_path, capsys):
    assert control_tb.main(["cleanup", "--run-id", "../escape"]) == 1
    assert "invalid --run-id" in capsys.readouterr().err

    assert control_tb.main(["launch", "--run-id", "foo/bar", "--port", "4299"]) == 1
    assert "invalid --run-id" in capsys.readouterr().err

    run_id = f"cli-guard-{os.getpid()}"
    sdir = control_tb._state_dir(run_id)
    sdir.mkdir(parents=True, exist_ok=True)
    iso_db = tmp_path / "isolated.sqlite"
    iso_db.write_bytes(b"")
    (sdir / "state.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "pid": 0,
                "port": 4299,
                "url": "http://127.0.0.1:4299",
                "db_path": str(iso_db),
                "evidence_dir": str(tmp_path / "evidence"),
            }
        ),
        encoding="utf-8",
    )
    try:
        for bad_args in (
            ["--db", "data/tradingboard.sqlite"],
            ["--db=data/tradingboard.sqlite"],
            ["--db", "../data/tradingboard.sqlite"],
            ["--db", "/tmp/tradingboard.sqlite"],
            ["--db=data/other.sqlite"],
        ):
            rc = control_tb.main(["cli", "--run-id", run_id, "--", "snapshot", "market", *bad_args])
            assert rc == 1
            assert "refused non-isolated database path" in capsys.readouterr().err

        # pid <= 0 in state.json must be refused before os.killpg(0, ...)
        rc_clean = control_tb.main(["cleanup", "--run-id", run_id])
        assert rc_clean == 1
        assert "invalid pid" in capsys.readouterr().err
    finally:
        shutil.rmtree(sdir, ignore_errors=True)


def test_new_domain_module_and_downstream_contract_test_are_forced_t1(tmp_path):
    repo = _init_repo(tmp_path)

    # 1. Brand-new file under backend/app/domain/ MUST classify as T1 and block autonomous land.
    _git(repo, "checkout", "-b", "feat/new-domain", "main")
    (repo / "backend" / "app" / "domain").mkdir(parents=True)
    (repo / "backend" / "app" / "domain" / "new_module.py").write_text(
        "def calc(x: float) -> float:\n    return x * 2.0\n",
        encoding="utf-8",
    )
    _git(repo, "add", "backend/app/domain/new_module.py")
    _git(repo, "commit", "-m", "feat: add new domain module")
    _git(repo, "checkout", "main")

    audit_domain = _write_audit(repo, "feat/new-domain", author_tier="T1", auditor_tier="T1")
    pid8_domain = _branch_hashes(repo, "feat/new-domain")["patch_id8"]
    no_app = _run_land(
        repo, branch="feat/new-domain", audit=audit_domain, stage="v4-1", dry_run=True
    )
    assert no_app.returncode != 0 and f"--approve {pid8_domain}" in no_app.stderr

    ok_domain = _run_land(
        repo,
        branch="feat/new-domain",
        audit=audit_domain,
        approve=pid8_domain,
        stage="v4-1",
        dry_run=True,
    )
    assert ok_domain.returncode == 0, ok_domain.stderr
    summary_domain = json.loads(ok_domain.stdout)
    assert summary_domain["path_tier"] == "T1"
    assert summary_domain["final_tier"] == "T1"
    assert summary_domain["mode"] == "human"

    # 2. Editing backend/tests/test_downstream_contract.py alone MUST stay T1 (never T2 downgrade).
    _git(repo, "checkout", "-b", "test/edit-downstream-contract", "main")
    (repo / "backend" / "tests" / "test_downstream_contract.py").write_text(
        "def test_contract():\n    assert True\n",
        encoding="utf-8",
    )
    _git(repo, "add", "backend/tests/test_downstream_contract.py")
    _git(repo, "commit", "-m", "test: edit downstream contract")
    _git(repo, "checkout", "main")

    audit_contract = _write_audit(
        repo, "test/edit-downstream-contract", author_tier="T1", auditor_tier="T1"
    )
    pid8_contract = _branch_hashes(repo, "test/edit-downstream-contract")["patch_id8"]
    no_app_c = _run_land(
        repo,
        branch="test/edit-downstream-contract",
        audit=audit_contract,
        stage="v4-1",
        dry_run=True,
    )
    assert no_app_c.returncode != 0 and f"--approve {pid8_contract}" in no_app_c.stderr

    ok_contract = _run_land(
        repo,
        branch="test/edit-downstream-contract",
        audit=audit_contract,
        approve=pid8_contract,
        stage="v4-1",
        dry_run=True,
    )
    assert ok_contract.returncode == 0, ok_contract.stderr
    summary_contract = json.loads(ok_contract.stdout)
    assert summary_contract["final_tier"] == "T1"
    assert summary_contract["path_tier"] == "T1"
    assert summary_contract["mode"] == "human"


def _collect_cli_long_flags(parser: argparse.ArgumentParser) -> set[str]:
    flags: set[str] = set()
    for action in parser._actions:
        for opt in action.option_strings:
            if opt.startswith("--"):
                flags.add(opt)
            else:
                pass
        if isinstance(action, argparse._SubParsersAction):
            for sub in action.choices.values():
                flags.update(_collect_cli_long_flags(sub))
        else:
            pass
    return flags


def test_control_tb_known_full_flags_exact_parity_with_tb_cli_parser():
    """Guard against CLI flag drift between `app.cli._parser` and `control_tb.KNOWN_FULL_FLAGS`."""
    from app.cli import _parser

    actual_flags = _collect_cli_long_flags(_parser())
    missing = sorted(actual_flags - control_tb.KNOWN_FULL_FLAGS)
    extra = sorted(control_tb.KNOWN_FULL_FLAGS - actual_flags)
    assert missing == [], f"control_tb.KNOWN_FULL_FLAGS missing live tb CLI flags: {missing}"
    assert extra == [], f"control_tb.KNOWN_FULL_FLAGS contains stale/removed flags: {extra}"
    assert {
        "--require-positive-net-income",
        "--min-revenue-yoy",
        "--min-gross-margin",
        "--max-ttm-pe",
        "--spec",
        "--as-of",
    } <= control_tb.KNOWN_FULL_FLAGS


def test_control_tb_isolation_guards_paths_abbreviations_base_url_env_and_wal_digest(
    tmp_path, monkeypatch
):
    """Comprehensive proof of `control_tb.py` path, abbreviation, base-URL, env & WAL guards."""
    iso_file = tmp_path / "safe.json"
    iso_file.write_text("{}", encoding="utf-8")

    # 1. Every PATH_OPTION rejects data/ and tradingboard.sqlite (including -wal/-shm sidecars).
    for opt in sorted(control_tb.PATH_OPTIONS):
        for bad_val in (
            "data/tradingboard.sqlite",
            "../data/tradingboard.sqlite",
            "/tmp/tradingboard.sqlite",
            "/tmp/tradingboard.sqlite-wal",
            str(REPO_ROOT / "data" / "any.json"),
        ):
            with pytest.raises(ValueError, match="refused non-isolated database path"):
                control_tb._extract_db_args([opt, bad_val])
            with pytest.raises(ValueError, match="refused non-isolated database path"):
                control_tb._extract_db_args([f"{opt}={bad_val}"])

    # Missing value after path option and embedded '--' separator must fail closed.
    with pytest.raises(ValueError, match="requires a path argument"):
        control_tb._extract_db_args(["--db"])
    with pytest.raises(ValueError, match="embedded '--' separator"):
        control_tb._extract_db_args(["snapshot", "market", "--", "--db", str(iso_file)])

    # 2. Prefix abbreviations of PATH_OPTIONS are rejected; full known flags & isolated paths pass.
    for abbrev in ("--d", "--fi", "--sp", "--pa", "--wo", "--legacy-p", "--symbols-f"):
        with pytest.raises(ValueError, match="abbreviated path option"):
            control_tb._extract_db_args([abbrev, str(iso_file)])

    digested, has_db = control_tb._extract_db_args(
        [
            "momentum",
            "scan",
            "--db",
            str(iso_file),
            "--require-positive-net-income",
            "--min-revenue-yoy",
            "10",
            "--min-gross-margin",
            "30",
            "--max-ttm-pe",
            "40",
        ]
    )
    assert has_db is True
    assert digested == [iso_file.resolve()]

    # Strategy CLI `--spec` accepts IDs/keys and isolated spec files while blocking `data/`.
    strat_digested, strat_has_db = control_tb._extract_db_args(
        ["strategy", "signal", "--spec", "1", "--as-of", "2026-11-27", "--format", "json"]
    )
    assert strat_has_db is False
    assert strat_digested == []
    strat_key_digested, _ = control_tb._extract_db_args(
        ["strategy", "signal", "--spec", "synth_spy_sma50_tr", "--format", "json"]
    )
    assert strat_key_digested == []
    with pytest.raises(ValueError, match="refused non-isolated database path"):
        control_tb._extract_db_args(["strategy", "backtest", "--spec", "data/evil-spec.json"])
    with pytest.raises(ValueError, match="abbreviated path option"):
        control_tb._extract_db_args(["strategy", "backtest", "--sp", str(iso_file)])

    # 3. `--base` URL guard refuses 4200, non-loopback, wrong port, creds, missing port & abbrevs.
    expected = "http://127.0.0.1:4291"
    for bad_url in (
        "",
        "ftp://127.0.0.1:4291",
        "http://user:pass@127.0.0.1:4291",
        "http://example.com:4291",
        "http://127.0.0.1",
        "http://127.0.0.1:4200",
        "http://127.0.0.1:8000",
        "http://127.0.0.1:4292",
    ):
        with pytest.raises(ValueError):
            control_tb._extract_base_args(["warm", "--base", bad_url], expected_url=expected)
    with pytest.raises(ValueError, match="abbreviated --base option"):
        control_tb._extract_base_args(["warm", "--bas", expected], expected_url=expected)
    assert (
        control_tb._extract_base_args(["warm", "--base", expected], expected_url=expected) is True
    )
    assert (
        control_tb._extract_base_args(["warm", "--format", "json"], expected_url=expected) is False
    )

    # 3b. Unconditional URL guard & leading-flag-aware command detection in `_prepare_cli_args`.
    iso_db_path = tmp_path / "tb-verify-prep" / "verify.sqlite"
    with pytest.raises(ValueError):
        control_tb._prepare_cli_args(
            ["--json", "warm", "--base", "http://127.0.0.1:4200"],
            db_path=iso_db_path,
            isolated_url=expected,
        )
    with pytest.raises(ValueError):
        control_tb._prepare_cli_args(
            ["data", "status", "--api", "http://127.0.0.1:4200"],
            db_path=iso_db_path,
            isolated_url=expected,
        )
    with pytest.raises(ValueError, match="abbreviated --api option"):
        control_tb._prepare_cli_args(
            ["data", "status", "--ap=http://127.0.0.1:4200"],
            db_path=iso_db_path,
            isolated_url=expected,
        )
    prepared_warm, _ = control_tb._prepare_cli_args(
        ["--json", "warm"], db_path=iso_db_path, isolated_url=expected
    )
    assert "--base" in prepared_warm and expected in prepared_warm and "--db" not in prepared_warm
    prepared_api, _ = control_tb._prepare_cli_args(
        ["data", "status", "--api", expected], db_path=iso_db_path, isolated_url=expected
    )
    assert "--api" in prepared_api and "--db" not in prepared_api
    prepared_schema, _ = control_tb._prepare_cli_args(
        ["--compact", "schema", "list"], db_path=iso_db_path, isolated_url=expected
    )
    assert "--db" not in prepared_schema
    prepared_legacy, _ = control_tb._prepare_cli_args(
        ["--json", "legacy", "check"], db_path=iso_db_path, isolated_url=expected
    )
    assert "--db" not in prepared_legacy

    # 4. `_isolated_env` scrubs proxy vars, API keys, and Longbridge creds, and pins isolated DB.
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:8080")
    monkeypatch.setenv("https_proxy", "http://proxy.invalid:8080")
    monkeypatch.setenv("FMP_API_KEY", "secret-fmp")
    monkeypatch.setenv("SEC_USER_AGENT", "secret-ua")
    monkeypatch.setenv("LONGBRIDGE_APP_KEY", "secret-lb")
    monkeypatch.setenv("TRADINGBOARD_API_URL", "http://127.0.0.1:4200")
    monkeypatch.setenv("TRADINGBOARD_LEGACY_PANEL", "/tmp/some-legacy.xlsx")
    iso_db = tmp_path / "tb-verify-test" / "verify.sqlite"
    iso_db.parent.mkdir(parents=True, exist_ok=True)
    iso_db.write_bytes(b"sqlite-header")
    env = control_tb._isolated_env(iso_db)
    for k in control_tb.PROXY_ENV_KEYS:
        assert k not in env
    assert "LONGBRIDGE_APP_KEY" not in env
    assert env["FMP_API_KEY"] == ""
    assert env["TRADINGBOARD_API_URL"] == ""
    assert env["SEC_USER_AGENT"] == ""
    assert env["TRADINGBOARD_DB"] == str(iso_db)
    assert env["TRADINGBOARD_LEGACY_DIR"] == str(iso_db.parent / "absent-legacy")
    assert env["TRADINGBOARD_LEGACY_PANEL"] == ""
    assert env["NO_PROXY"] == "127.0.0.1,localhost,::1"

    # 5. `_db_state_digest` detects both main file and `-wal` sidecar mutations.
    d0 = control_tb._db_state_digest(iso_db)
    wal = Path(f"{iso_db}-wal")
    wal.write_bytes(b"wal-frame-1")
    d1 = control_tb._db_state_digest(iso_db)
    wal.write_bytes(b"wal-frame-2")
    d2 = control_tb._db_state_digest(iso_db)
    assert len({d0, d1, d2}) == 3


def test_control_tb_seed_supports_v33_strategy_total_return_and_fail_closed_signal(tmp_path):
    """Verify synthetic verification DB seeds SPY TR dividends, US3M, and strategy #1 cleanly."""
    from datetime import UTC, datetime

    from app.data import store
    from app.db import connect
    from app.domain import strategy_spec as sp
    from app.screens import strategies as strategies_screen

    db_path = tmp_path / "verify.sqlite"
    as_of = control_tb._seed_synthetic_db(db_path)
    assert as_of == "2026-11-27"

    conn = connect(db_path, readonly=True)
    try:
        spy_bars = store.get_bars(conn, "SPY")
        assert len(spy_bars) >= 1800
        assert spy_bars[0].date < "2020-01-01"
        assert spy_bars[-1].date == as_of

        cov = store.get_dividend_coverage(conn, "SPY")
        assert cov is not None
        assert cov[0] == spy_bars[0].date
        assert cov[1] == as_of
        assert len(store.get_dividends(conn, "SPY")) >= 25

        us3m_pts = store.get_series(conn, "US3M")
        assert len(us3m_pts) >= 1800
        assert us3m_pts[0][0] == spy_bars[0].date

        strat_row = store.get_strategy(conn, 1)
        assert strat_row is not None
        assert strat_row["key"] == "synth_spy_sma50_tr"
        parsed_spec = sp.parse_strategy_spec_json(str(strat_row["definition_json"]))
        assert parsed_spec.return_basis == "total_return"
        assert parsed_spec.execution.cash_yield == "US3M"

        now = datetime(2026, 11, 28, 0, 0, tzinfo=UTC)
        live_sig = strategies_screen.build_target_exposure_signal(
            conn, spec=parsed_spec, strategy_row=strat_row, as_of=None, now=now
        )
        assert live_sig["schema_version"] == "target_exposure/1"
        assert live_sig["complete"] is True
        assert live_sig["return_basis"] == "total_return"
        assert live_sig["sleeve_exposure"] == 1.0
        assert len(live_sig["legs"]) == 1
        assert live_sig["legs"][0]["symbol"] == "SPY"
        assert live_sig["legs"][0]["state"]["code"] == "active_full"
        ref_stop = live_sig["legs"][0]["reference_stop"]
        assert ref_stop is not None
        assert ref_stop["type"] == "atr_trail"
        assert ref_stop["price_basis_enum"]["code"] == "split_adj_div_unadj"
        assert ref_stop["valid_for_session"] == live_sig["signal_for_session"]

        fc_sig = strategies_screen.build_target_exposure_signal(
            conn, spec=parsed_spec, strategy_row=strat_row, as_of="2019-04-01", now=now
        )
        assert fc_sig["complete"] is False
        assert fc_sig["sleeve_exposure"] is None
        assert fc_sig["actionable"] is False
        assert len(fc_sig["missing_reasons"]) >= 1
    finally:
        conn.close()
