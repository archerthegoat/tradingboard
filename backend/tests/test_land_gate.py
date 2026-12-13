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


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test Bot")
    (repo / "tier-map.yaml").write_text((REPO_ROOT / "tier-map.yaml").read_text(), encoding="utf-8")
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


def _write_audit(repo: Path, branch: str, **overrides) -> Path:
    base_sha = _git(repo, "merge-base", "main", branch)
    head_sha = _git(repo, "rev-parse", branch)
    tree_sha = _git(repo, "rev-parse", f"{branch}^{{tree}}")
    patch_id8 = land.compute_patch_id8(repo, "main", branch)
    payload = {
        "branch": branch,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "tree_sha": tree_sha,
        "patch_id8": patch_id8,
        "author_model": "gemini-4-neon-xhigh",
        "auditor_model": "gemini-4-hydrogen-xhigh",
        "open_act_on": 0,
        "verify_rerun": True,
        "verdict": "PASS",
    }
    payload.update(overrides)
    out = repo.parent / f"audit-{branch.replace('/', '_')}.json"
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out


def test_tier_map_parses_and_classifies_paths():
    tmap = land.parse_tier_map(REPO_ROOT / "tier-map.yaml")
    assert tmap.default_tier == "T2"
    assert tmap.max_auto_lands_per_day == 5
    assert tmap.max_auto_lands_per_stage == 10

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
    assert land.classify_paths(["unmapped/new_file.txt"], tmap) == ("T2", False)


def test_anti_self_grading_escalates_assert_drop_skip_and_deleted_test(tmp_path):
    repo = _init_repo(tmp_path)

    # 1. Lowered assertion count
    _git(repo, "checkout", "-b", "feat/drop-assert", "main")
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "def test_ok():\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    _git(repo, "add", "backend/tests/test_sample.py")
    _git(repo, "commit", "-m", "test: drop assertion")
    reasons = land.detect_anti_self_grading(repo, "main", "feat/drop-assert")
    assert any("assertion count decreased" in r for r in reasons)

    # 2. Added pytest.mark.skip
    _git(repo, "checkout", "-b", "feat/add-skip", "main")
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "import pytest\n\n@pytest.mark.skip(reason='later')\n"
        "def test_ok():\n    assert 1 == 1\n    assert 2 == 2\n",
        encoding="utf-8",
    )
    _git(repo, "add", "backend/tests/test_sample.py")
    _git(repo, "commit", "-m", "test: add skip")
    reasons_skip = land.detect_anti_self_grading(repo, "main", "feat/add-skip")
    assert any("skip/xfail" in r for r in reasons_skip)

    # 3. Deleted test file
    _git(repo, "checkout", "-b", "feat/del-test", "main")
    (repo / "backend" / "tests" / "test_sample.py").unlink()
    _git(repo, "add", "-u")
    _git(repo, "commit", "-m", "test: delete file")
    reasons_del = land.detect_anti_self_grading(repo, "main", "feat/del-test")
    assert any("deleted test file" in r for r in reasons_del)


def test_audit_validation_rejects_mismatched_hash_same_model_and_unapproved_claude(tmp_path):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "feat/t2-ui", "main")
    (repo / "frontend" / "src").mkdir(parents=True)
    (repo / "frontend" / "src" / "Demo.tsx").write_text("export const x = 1\n", encoding="utf-8")
    _git(repo, "add", "frontend/src/Demo.tsx")
    _git(repo, "commit", "-m", "feat: demo")

    bad_patch = _write_audit(repo, "feat/t2-ui", patch_id8="00000000")
    with pytest.raises(land.GateError, match="patch_id8"):
        land.land_branch(repo, branch="feat/t2-ui", audit_path=bad_patch, dry_run=True)

    same_model = _write_audit(repo, "feat/t2-ui", auditor_model="gemini-4-neon-xhigh")
    with pytest.raises(land.GateError, match="heterogeneous audit"):
        land.land_branch(repo, branch="feat/t2-ui", audit_path=same_model, dry_run=True)

    claude_audit = _write_audit(repo, "feat/t2-ui", auditor_model="claude-opus-4")
    with pytest.raises(land.GateError, match="Claude model forbidden"):
        land.land_branch(repo, branch="feat/t2-ui", audit_path=claude_audit, dry_run=True)

    open_item = _write_audit(repo, "feat/t2-ui", open_act_on=1)
    with pytest.raises(land.GateError, match="open_act_on"):
        land.land_branch(repo, branch="feat/t2-ui", audit_path=open_item, dry_run=True)

    no_rerun = _write_audit(repo, "feat/t2-ui", verify_rerun=False)
    with pytest.raises(land.GateError, match="verify_rerun"):
        land.land_branch(repo, branch="feat/t2-ui", audit_path=no_rerun, dry_run=True)


def test_t1_requires_human_hash_and_merges_no_ff_with_pre_tag(tmp_path):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "feat/t1-data", "main")
    (repo / "backend" / "app" / "data").mkdir(parents=True)
    (repo / "backend" / "app" / "data" / "cboe.py").write_text("X = 1\n", encoding="utf-8")
    _git(repo, "add", "backend/app/data/cboe.py")
    _git(repo, "commit", "-m", "feat: cboe")

    audit = _write_audit(repo, "feat/t1-data")
    pid8 = land.compute_patch_id8(repo, "main", "feat/t1-data")

    with pytest.raises(land.GateError, match="explicit human hash approval"):
        land.land_branch(
            repo,
            branch="feat/t1-data",
            audit_path=audit,
            check_cmd="true",
            smoke_cmd="true",
        )

    res = land.land_branch(
        repo,
        branch="feat/t1-data",
        audit_path=audit,
        approve_patch_id=pid8,
        check_cmd="true",
        smoke_cmd="true",
    )
    assert res["final_tier"] == "T1"
    assert res["pre_tag"] == "land/pre-1"
    assert "land/pre-1" in _git(repo, "tag", "-l")
    # Merge commit must have 2 parents (--no-ff).
    parents = _git(repo, "rev-list", "--parents", "-n", "1", "main").split()
    assert len(parents) == 3


def test_post_land_smoke_failure_auto_reverts_and_freezes_subsequent_lands(tmp_path):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "docs/bad-post", "main")
    (repo / "docs" / "note.md").write_text("updated\n", encoding="utf-8")
    _git(repo, "add", "docs/note.md")
    _git(repo, "commit", "-m", "docs: update")

    # Pre-land check passes on branch; post-land check fails on main.
    check_cmd = 'test "$(git rev-parse --abbrev-ref HEAD)" != "main"'
    with pytest.raises(land.GateError, match="auto-reverted"):
        land.land_branch(
            repo,
            branch="docs/bad-post",
            stage="TB-P0",
            check_cmd=check_cmd,
            smoke_cmd="true",
        )

    freeze_file = repo / ".git" / "land-freeze.lock"
    assert freeze_file.is_file()
    assert (repo / "docs" / "note.md").read_text(encoding="utf-8") == "base\n"
    assert _git(repo, "log", "-n", "1", "--pretty=%s", "main").startswith("Revert ")

    # Any subsequent land must stay blocked while freeze lock exists.
    _git(repo, "checkout", "-b", "docs/next", "main")
    (repo / "docs" / "note2.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "docs/note2.md")
    _git(repo, "commit", "-m", "docs: next")
    with pytest.raises(land.GateError, match="FROZEN"):
        land.land_branch(
            repo, branch="docs/next", stage="TB-P0", check_cmd="true", smoke_cmd="true"
        )


def test_autonomous_daily_rate_cap_blocks_sixth_land(tmp_path):
    repo = _init_repo(tmp_path)
    for idx in range(5):
        br = f"docs/cap-{idx}"
        _git(repo, "checkout", "-b", br, "main")
        (repo / "docs" / f"f{idx}.md").write_text(f"{idx}\n", encoding="utf-8")
        _git(repo, "add", f"docs/f{idx}.md")
        _git(repo, "commit", "-m", f"docs: {idx}")
        res = land.land_branch(
            repo,
            branch=br,
            stage="TB-P1",
            check_cmd="true",
            smoke_cmd="true",
        )
        assert res["autonomous"] is True

    _git(repo, "checkout", "-b", "docs/cap-5", "main")
    (repo / "docs" / "f5.md").write_text("5\n", encoding="utf-8")
    _git(repo, "add", "docs/f5.md")
    _git(repo, "commit", "-m", "docs: 5")
    with pytest.raises(land.GateError, match="daily autonomous land cap"):
        land.land_branch(
            repo,
            branch="docs/cap-5",
            stage="TB-P1",
            check_cmd="true",
            smoke_cmd="true",
        )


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
        "default_tier: T3\n"
        "limits:\n"
        "  max_auto_lands_per_day: 50\n"
        "  max_auto_lands_per_stage: 50\n"
        "gate_infra:\n"
        "  - nonexistent-only\n"
        "tiers:\n"
        "  T1:\n"
        "    - nonexistent-t1\n"
        "  T2:\n"
        "    - nonexistent-t2\n"
        "  T3:\n"
        "    - tier-map.yaml\n",
        encoding="utf-8",
    )
    _git(repo, "add", "tier-map.yaml")
    _git(repo, "commit", "-m", "chore: attempt self-downgrade")

    # Even while checked out on the branch, classification MUST use main:tier-map.yaml.
    with pytest.raises(land.GateError, match="T1 landing requires --audit"):
        land.land_branch(
            repo,
            branch="feat/downgrade-tier-map",
            stage="TB-P1",
            dry_run=True,
        )

    audit = _write_audit(repo, "feat/downgrade-tier-map")
    pid8 = land.compute_patch_id8(repo, "main", "feat/downgrade-tier-map")
    summary = land.land_branch(
        repo,
        branch="feat/downgrade-tier-map",
        audit_path=audit,
        approve_patch_id=pid8,
        dry_run=True,
    )
    assert summary["final_tier"] == "T1"
    assert summary["touches_gate_infra"] is True
    assert summary["autonomous"] is False


def test_anti_self_grading_catches_renamed_test_out_of_suite_and_non_decorator_skip(tmp_path):
    repo = _init_repo(tmp_path)

    _git(repo, "checkout", "-b", "feat/rename-test-out", "main")
    _git(repo, "mv", "backend/tests/test_sample.py", "docs/moved_sample.txt")
    _git(repo, "commit", "-m", "chore: move test out")
    reasons_mv = land.detect_anti_self_grading(repo, "main", "feat/rename-test-out")
    assert any("moved test file out of test suite" in r for r in reasons_mv)

    _git(repo, "checkout", "-b", "feat/pytestmark-skip", "main")
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "import pytest\n"
        "pytestmark = pytest.mark.skip(reason='bypass')\n"
        "def test_ok():\n    assert 1 == 1\n    assert 2 == 2\n",
        encoding="utf-8",
    )
    _git(repo, "add", "backend/tests/test_sample.py")
    _git(repo, "commit", "-m", "test: add pytestmark skip")
    reasons_pm = land.detect_anti_self_grading(repo, "main", "feat/pytestmark-skip")
    assert any("skip/xfail" in r for r in reasons_pm)

    _git(repo, "checkout", "-b", "feat/param-xfail", "main")
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "import pytest\n"
        "@pytest.mark.parametrize('x', [pytest.param(1, marks=pytest.mark.xfail)])\n"
        "def test_ok(x):\n    assert x == 1\n    assert 2 == 2\n",
        encoding="utf-8",
    )
    _git(repo, "add", "backend/tests/test_sample.py")
    _git(repo, "commit", "-m", "test: add param xfail")
    reasons_px = land.detect_anti_self_grading(repo, "main", "feat/param-xfail")
    assert any("skip/xfail" in r for r in reasons_px)


def test_autonomous_stage_required_and_stage_cap_blocks_eleventh_land(tmp_path):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "docs/no-stage", "main")
    (repo / "docs" / "ns.md").write_text("x\n", encoding="utf-8")
    _git(repo, "add", "docs/ns.md")
    _git(repo, "commit", "-m", "docs: no stage")

    with pytest.raises(land.GateError, match="requires non-empty --stage"):
        land.land_branch(repo, branch="docs/no-stage", dry_run=True)

    ledger = repo / ".git" / "land-ledger.jsonl"
    prior_rows = [
        json.dumps(
            {
                "date_utc": f"2026-10-{10 + i:02d}",
                "stage": "TB-P1",
                "autonomous": True,
                "branch": f"docs/old-{i}",
            }
        )
        for i in range(10)
    ]
    ledger.write_text("\n".join(prior_rows) + "\n", encoding="utf-8")

    with pytest.raises(land.GateError, match="stage autonomous land cap"):
        land.land_branch(repo, branch="docs/no-stage", stage="TB-P1", dry_run=True)

    ok = land.land_branch(repo, branch="docs/no-stage", stage="TB-P2", dry_run=True)
    assert ok["autonomous"] is True
    assert ok["final_tier"] == "T3"


def test_malformed_tier_map_and_corrupted_ledger_fail_closed_with_gate_error(tmp_path):
    bad_colon = "default_tier: T2\nlimits:\n  max_auto_lands_per_day 5\ngate_infra:\n  - Makefile\n"
    with pytest.raises(land.GateError, match="malformed limits"):
        land.parse_tier_map_text(bad_colon)

    bad_int = (
        "default_tier: T2\nlimits:\n  max_auto_lands_per_day: nope\ngate_infra:\n  - Makefile\n"
    )
    with pytest.raises(land.GateError, match="invalid integer"):
        land.parse_tier_map_text(bad_int)

    bad_quote = 'default_tier: T2\ngate_infra:\n  - "tier-map.yaml\n'
    with pytest.raises(land.GateError, match="unterminated quote"):
        land.parse_tier_map_text(bad_quote)

    quoted_ok = (
        'default_tier: "T2"\n'
        "gate_infra:\n"
        '  - "tier-map.yaml"\n'
        "tiers:\n"
        "  T1:\n"
        "    - 'backend/app/db.py'\n"
    )
    tmap = land.parse_tier_map_text(quoted_ok)
    assert land.classify_paths(["tier-map.yaml"], tmap) == ("T1", True)
    assert land.classify_paths(["backend/app/db.py"], tmap) == ("T1", False)

    corrupt_ledger = tmp_path / "ledger.jsonl"
    corrupt_ledger.write_text("{not-valid-json\n", encoding="utf-8")
    with pytest.raises(land.GateError, match="corrupted land ledger"):
        land.check_rate_caps(corrupt_ledger, tmap, "TB-P1", "2026-11-29")


def test_post_land_revert_failure_still_writes_freeze_lock(tmp_path, monkeypatch):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "docs/bad-revert", "main")
    (repo / "docs" / "note.md").write_text("broken\n", encoding="utf-8")
    _git(repo, "add", "docs/note.md")
    _git(repo, "commit", "-m", "docs: bad revert")

    real_git = land._git

    def fake_git(r: Path, *args: str, check: bool = True):
        if args and args[0] == "revert":
            return subprocess.CompletedProcess(
                args=["git", *args], returncode=1, stdout="", stderr="simulated revert conflict"
            )
        else:
            return real_git(r, *args, check=check)

    monkeypatch.setattr(land, "_git", fake_git)

    check_cmd = 'test "$(git rev-parse --abbrev-ref HEAD)" != "main"'
    with pytest.raises(land.GateError, match="auto-revert FAILED"):
        land.land_branch(
            repo,
            branch="docs/bad-revert",
            stage="TB-P1",
            check_cmd=check_cmd,
            smoke_cmd="true",
        )

    freeze_file = repo / ".git" / "land-freeze.lock"
    assert freeze_file.is_file()
    payload = json.loads(freeze_file.read_text(encoding="utf-8"))
    assert payload["revert_status"] == "revert_failed"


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


def test_invalid_approve_patch_id_non_branch_ref_and_binary_audit_fail_closed(tmp_path):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "docs/approve-guard", "main")
    (repo / "docs" / "ag.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "docs/ag.md")
    _git(repo, "commit", "-m", "docs: approve guard")

    # Passing an arbitrary APPROVE value on T3 must fail closed rather than bypassing rate caps.
    with pytest.raises(land.GateError, match="approval patch-id mismatch"):
        land.land_branch(
            repo,
            branch="docs/approve-guard",
            approve_patch_id="bypass",
            dry_run=True,
        )
    with pytest.raises(land.GateError, match="approval patch-id mismatch"):
        land.land_branch(
            repo,
            branch="docs/approve-guard",
            approve_patch_id="",
            dry_run=True,
        )

    # Matching patch-id8 is accepted as explicit human approval.
    pid8 = land.compute_patch_id8(repo, "main", "docs/approve-guard")
    approved = land.land_branch(
        repo,
        branch="docs/approve-guard",
        approve_patch_id=pid8,
        dry_run=True,
    )
    assert approved["autonomous"] is False
    assert approved["final_tier"] == "T3"

    # Non-local-branch refs like HEAD must be rejected before checkout/merge.
    with pytest.raises(land.GateError, match="must be a local branch"):
        land.land_branch(repo, branch="HEAD", stage="TB-P1", dry_run=True)

    # Non-UTF-8 binary audit file must raise GateError, not UnicodeDecodeError.
    bad_audit = tmp_path / "binary-audit.json"
    bad_audit.write_bytes(b"\xff\xfe\x00\x01")
    with pytest.raises(land.GateError, match="unable to read/parse audit JSON"):
        land.land_branch(
            repo,
            branch="docs/approve-guard",
            audit_path=bad_audit,
            stage="TB-P1",
            dry_run=True,
        )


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

    audit_domain = _write_audit(repo, "feat/new-domain")
    with pytest.raises(land.GateError, match="explicit human hash approval"):
        land.land_branch(
            repo,
            branch="feat/new-domain",
            audit_path=audit_domain,
            stage="v2.5",
            dry_run=True,
        )
    pid8_domain = land.compute_patch_id8(repo, "main", "feat/new-domain")
    summary_domain = land.land_branch(
        repo,
        branch="feat/new-domain",
        audit_path=audit_domain,
        approve_patch_id=pid8_domain,
        dry_run=True,
    )
    assert summary_domain["path_tier"] == "T1"
    assert summary_domain["final_tier"] == "T1"
    assert summary_domain["autonomous"] is False

    # 2. Editing backend/tests/test_downstream_contract.py alone MUST stay T1 (never T2 downgrade).
    _git(repo, "checkout", "-b", "test/edit-downstream-contract", "main")
    (repo / "backend" / "tests" / "test_downstream_contract.py").write_text(
        "def test_contract():\n    assert True\n",
        encoding="utf-8",
    )
    _git(repo, "add", "backend/tests/test_downstream_contract.py")
    _git(repo, "commit", "-m", "test: edit downstream contract")

    audit_contract = _write_audit(repo, "test/edit-downstream-contract")
    with pytest.raises(land.GateError, match="explicit human hash approval"):
        land.land_branch(
            repo,
            branch="test/edit-downstream-contract",
            audit_path=audit_contract,
            stage="v2.5",
            dry_run=True,
        )
    pid8_contract = land.compute_patch_id8(repo, "main", "test/edit-downstream-contract")
    summary_contract = land.land_branch(
        repo,
        branch="test/edit-downstream-contract",
        audit_path=audit_contract,
        approve_patch_id=pid8_contract,
        dry_run=True,
    )
    assert summary_contract["final_tier"] == "T1"
    assert summary_contract["touches_gate_infra"] is True
    assert summary_contract["autonomous"] is False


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
