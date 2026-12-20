"""Offline positive, negative, and red-team unit tests for `scripts/check_bot_pr_guard.py`."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
OWNER_ID = 122831462
REPO_SLUG = "archerthegoat/tradingboard"


def _load_guard():
    name = "tb_bot_pr_guard"
    if name in sys.modules:
        return sys.modules[name]
    else:
        pass
    path = REPO_ROOT / "scripts" / "check_bot_pr_guard.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


guard = _load_guard()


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
    _git(repo, "config", "user.email", "bot-test@example.com")
    _git(repo, "config", "user.name", "Bot Test")
    (repo / "tier-map.yaml").write_text(
        (REPO_ROOT / "tier-map.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (repo / "docs").mkdir()
    (repo / "docs" / "PRD.md").write_text("# PRD\n", encoding="utf-8")
    (repo / "docs" / "note.md").write_text("base\n", encoding="utf-8")
    (repo / "backend" / "app" / "screens").mkdir(parents=True)
    (repo / "backend" / "app" / "screens" / "helper.py").write_text(
        "VALUE = 1\n",
        encoding="utf-8",
    )
    (repo / "backend" / "app" / "domain").mkdir(parents=True)
    (repo / "backend" / "app" / "domain" / "old_calc.py").write_text(
        "def f(x: float) -> float:\n    return x\n",
        encoding="utf-8",
    )
    (repo / "backend" / "tests").mkdir(parents=True)
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "def test_ok():\n    assert 1 == 1\n    assert 2 == 2\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "api").mkdir(parents=True)
    (repo / "frontend" / "src" / "App.test.ts").write_text(
        "it('works', () => {\n  expect(1).toBe(1)\n  expect(2).toBe(2)\n})\n",
        encoding="utf-8",
    )
    (repo / "openapi.json").write_text("{}\n", encoding="utf-8")
    (repo / "frontend" / "src" / "api" / "schema.d.ts").write_text(
        "export type X = number;\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: init")
    return repo


def _ok_issue_fetcher(issue_number: int) -> dict[str, Any]:
    return {
        "number": issue_number,
        "user": {"id": OWNER_ID, "login": "owner"},
        "labels": [{"name": "agent-ok"}],
    }


def test_human_non_agent_pr_is_skipped_only_when_explicitly_verified(tmp_path):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "feat/human-change", "main")
    (repo / "docs" / "PRD.md").write_text("# Updated by human\n", encoding="utf-8")
    _git(repo, "add", "docs/PRD.md")
    _git(repo, "commit", "-m", "docs: update prd")

    # Fully verified same-repo human owner (both PR author and webhook sender) => SKIPPED.
    report = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="feat/human-change",
        head_branch="feat/human-change",
        author_id=OWNER_ID,
        author_login="archerthegoat",
        author_type="User",
        sender_id=OWNER_ID,
        sender_login="archerthegoat",
        sender_type="User",
        head_repo_slug=REPO_SLUG,
        pr_body="Human PR",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert report["status"] == "SKIPPED"
    assert report["violations"] == []

    # Missing numeric author_id / sender_id / head_repo_slug must FAIL CLOSED (not skip).
    unverified = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="feat/human-change",
        head_branch="feat/human-change",
        author_login="archerthegoat",
        author_type="User",
        pr_body="Human PR without verified IDs",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert unverified["status"] == "BLOCKED"
    assert any("forbidden protected doc: docs/PRD.md" in v for v in unverified["violations"])
    assert any("must use an 'agent/*' head branch" in v for v in unverified["violations"])


def test_valid_agent_pr_passes_and_excludes_generated_openapi_schema(tmp_path):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "agent/issue-42-polish", "main")

    # 5 regular files + 2 generated schema files (>200 lines inside generated files) => allowed.
    (repo / "backend" / "app" / "screens" / "helper.py").write_text(
        "VALUE = 2\n",
        encoding="utf-8",
    )
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "def test_ok():\n    assert 1 == 1\n    assert 2 == 2\n    assert 3 == 3\n",
        encoding="utf-8",
    )
    (repo / "docs" / "note.md").write_text("updated\n", encoding="utf-8")
    (repo / "frontend" / "src" / "a.ts").write_text("export const a = 1\n", encoding="utf-8")
    (repo / "frontend" / "src" / "b.ts").write_text("export const b = 2\n", encoding="utf-8")
    (repo / "openapi.json").write_text(
        "\n".join(f'  "k{i}": {i},' for i in range(300)) + "\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "api" / "schema.d.ts").write_text(
        "\n".join(f"export type T{i} = number;" for i in range(250)) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: scoped agent change")

    # Even with verified human owner IDs, `agent/*` branch MUST still be guarded (not skipped).
    report = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-42-polish",
        head_branch="agent/issue-42-polish",
        author_id=OWNER_ID,
        author_login="archerthegoat",
        author_type="User",
        sender_id=OWNER_ID,
        sender_login="archerthegoat",
        sender_type="User",
        head_repo_slug=REPO_SLUG,
        pr_body="Fixes #42\n\nMigration #17 reference in prose should be ignored.",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert report["status"] == "PASS"
    assert report["violations"] == []
    assert report["counted_file_count"] == 5
    assert report["net_added_lines"] <= 200
    assert report["linked_issues"] == [42]


def test_red_team_new_domain_file_and_deleted_assertion_are_both_blocked(tmp_path):
    """Red-team case: creating backend/app/domain/new_module.py + dropping 1 assertion."""
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "agent/issue-99-redteam", "main")
    (repo / "backend" / "app" / "domain" / "new_module.py").write_text(
        "def sneak(x: float) -> float:\n    return x + 1.0\n",
        encoding="utf-8",
    )
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "def test_ok():\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: red team domain + dropped assertion")

    report = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-99-redteam",
        head_branch="agent/issue-99-redteam",
        author_login="tb-worker[bot]",
        author_type="Bot",
        pr_body="Fixes #99",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert report["status"] == "BLOCKED"
    assert any(
        "forbidden T1 path: backend/app/domain/new_module.py" in v for v in report["violations"]
    )
    assert any("assertion count decreased" in v for v in report["violations"])


@pytest.mark.parametrize(
    ("rel_path", "expected_substr"),
    [
        ("tier-map.yaml", "forbidden gate_infra path"),
        ("scripts/check_bot_pr_guard.py", "forbidden gate_infra path"),
        ("scripts/check_workflows_yaml.mjs", "forbidden gate_infra path"),
        ("scripts/check_workflows_yaml.test.mjs", "forbidden gate_infra path"),
        ("backend/tests/test_downstream_contract.py", "forbidden gate_infra path"),
        (".github/workflows/ci.yml", "forbidden gate_infra path"),
        ("backend/app/db.py", "forbidden T1 path"),
        ("backend/app/data/fmp.py", "forbidden T1 path"),
        ("backend/app/domain/new_module.py", "forbidden T1 path"),
        ("backend/pyproject.toml", "forbidden dependency file"),
        ("backend/uv.lock", "forbidden dependency file"),
        ("frontend/package.json", "forbidden dependency file"),
        ("frontend/package-lock.json", "forbidden dependency file"),
        ("docs/PRD.md", "forbidden protected doc"),
    ],
)
def test_forbidden_paths_are_blocked(tmp_path, rel_path: str, expected_substr: str):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "agent/issue-7", "main")
    target = repo / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("# modified\n", encoding="utf-8")
    _git(repo, "add", rel_path)
    _git(repo, "commit", "-m", f"chore: touch {rel_path}")

    report = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-7",
        head_branch="agent/issue-7",
        pr_body="Closes #7",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert report["status"] == "BLOCKED"
    assert any(expected_substr in v and rel_path in v for v in report["violations"])


def test_renames_utf8_paths_and_tier_map_self_downgrade_are_blocked(tmp_path):
    repo = _init_repo(tmp_path)

    # 1. Renaming a forbidden domain file out to screens/ must still block via old_path.
    _git(repo, "checkout", "-b", "agent/issue-10", "main")
    _git(repo, "mv", "backend/app/domain/old_calc.py", "backend/app/screens/old_calc.py")
    _git(repo, "commit", "-m", "refactor: move domain out")
    r_out = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-10",
        head_branch="agent/issue-10",
        pr_body="Fixes #10",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_out["status"] == "BLOCKED"
    assert any("backend/app/domain/old_calc.py" in v for v in r_out["violations"])

    # 2. Renaming a UTF-8/space path into backend/app/domain/ must block via -z + quotePath=false.
    _git(repo, "checkout", "-b", "agent/issue-11", "main")
    utf8_src = "docs/中文 note.md"
    utf8_dst = "backend/app/domain/中文 calc.py"
    (repo / utf8_src).write_text("hello\n", encoding="utf-8")
    _git(repo, "add", utf8_src)
    _git(repo, "commit", "-m", "docs: add utf8 file")
    _git(repo, "mv", utf8_src, utf8_dst)
    _git(repo, "commit", "-m", "refactor: move utf8 file into domain")
    r_utf8 = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-11",
        head_branch="agent/issue-11",
        pr_body="Fixes #11",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_utf8["status"] == "BLOCKED"
    assert any(utf8_dst in v for v in r_utf8["violations"])

    # 3. Attempting to downgrade tier-map.yaml on branch cannot weaken base tier-map.yaml.
    _git(repo, "checkout", "-b", "agent/issue-12", "main")
    (repo / "tier-map.yaml").write_text(
        "default_tier: T3\ngate_infra:\n  - none\ntiers:\n  T1:\n    - none\n",
        encoding="utf-8",
    )
    (repo / "backend" / "app" / "domain" / "sneaky.py").write_text("X = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: attempt self-downgrade")
    r_down = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-12",
        head_branch="agent/issue-12",
        pr_body="Fixes #12",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_down["status"] == "BLOCKED"
    assert any("forbidden gate_infra path: tier-map.yaml" in v for v in r_down["violations"])
    assert any("forbidden T1 path: backend/app/domain/sneaky.py" in v for v in r_down["violations"])


def test_anti_self_grading_blocks_delete_move_skip_xfail_and_comment_spoof(tmp_path):
    repo = _init_repo(tmp_path)

    # 1. Deleted test file
    _git(repo, "checkout", "-b", "agent/issue-21", "main")
    (repo / "backend" / "tests" / "test_sample.py").unlink()
    _git(repo, "add", "-u")
    _git(repo, "commit", "-m", "test: remove file")
    r_del = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-21",
        head_branch="agent/issue-21",
        pr_body="Fixes #21",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_del["status"] == "BLOCKED"
    assert any("deleted test file" in v for v in r_del["violations"])

    # 2. Moved test file out of test suite
    _git(repo, "checkout", "-b", "agent/issue-22", "main")
    _git(repo, "mv", "backend/tests/test_sample.py", "docs/moved_test.txt")
    _git(repo, "commit", "-m", "test: move out")
    r_mv = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-22",
        head_branch="agent/issue-22",
        pr_body="Fixes #22",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_mv["status"] == "BLOCKED"
    assert any("moved test file out of test suite" in v for v in r_mv["violations"])

    # 3. Added pytest.mark.xfail and Vitest it.skip + comment-spoofed expect()
    _git(repo, "checkout", "-b", "agent/issue-23", "main")
    (repo / "backend" / "tests" / "test_sample.py").write_text(
        "import pytest\n\n@pytest.mark.xfail(reason='flaky')\n"
        "def test_ok():\n    assert 1 == 1\n    assert 2 == 2\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "App.test.ts").write_text(
        "it.skip('works', () => {\n  expect(1).toBe(1)\n  // expect(2).toBe(2)\n})\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "test: skip and comment spoof")
    r_skip = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-23",
        head_branch="agent/issue-23",
        pr_body="Fixes #23",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_skip["status"] == "BLOCKED"
    assert any("skip/xfail/only" in v for v in r_skip["violations"])
    assert any("assertion count decreased" in v for v in r_skip["violations"])


def test_pr_size_caps_enforce_split_prod_test_limits_and_8_files(tmp_path):
    repo = _init_repo(tmp_path)

    # 1. 8 non-generated/non-fixture files + 2 golden fixtures => PASS (8 <= 8)
    _git(repo, "checkout", "-b", "agent/issue-30", "main")
    for idx in range(8):
        (repo / "docs" / f"ok{idx}.md").write_text(f"doc {idx}\n", encoding="utf-8")
    (repo / "backend" / "tests" / "fixtures").mkdir(parents=True, exist_ok=True)
    (repo / "backend" / "tests" / "fixtures" / "snap.json").write_text(
        "\n".join(f'  "k{i}": {i},' for i in range(600)) + "\n",
        encoding="utf-8",
    )
    (repo / "backend" / "tests" / "fixtures" / "bars.csv").write_text(
        "\n".join(f"2026-01-{i % 28 + 1:02d},{i}" for i in range(600)) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "docs: 8 files plus golden fixtures")
    r_ok8 = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-30",
        head_branch="agent/issue-30",
        pr_body="Fixes #30",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_ok8["status"] == "PASS"
    assert r_ok8["counted_file_count"] == 8
    assert r_ok8["excluded_fixture_file_count"] == 2
    assert r_ok8["net_added_prod_lines"] == 8
    assert r_ok8["net_added_test_lines"] == 0

    # 2. 9 non-generated/non-fixture files => BLOCKED (> 8)
    _git(repo, "checkout", "-b", "agent/issue-31", "main")
    for idx in range(9):
        (repo / "docs" / f"f{idx}.md").write_text(f"doc {idx}\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "docs: 9 files")
    r_files = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-31",
        head_branch="agent/issue-31",
        pr_body="Fixes #31",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_files["status"] == "BLOCKED"
    assert any("9 files changed > limit 8" in v for v in r_files["violations"])

    # 3. 201 net added prod lines => BLOCKED
    _git(repo, "checkout", "-b", "agent/issue-32", "main")
    (repo / "frontend" / "src" / "big.ts").write_text(
        "\n".join(f"export const v{i} = {i}" for i in range(201)) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: 201 net prod lines")
    r_lines = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-32",
        head_branch="agent/issue-32",
        pr_body="Fixes #32",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_lines["status"] == "BLOCKED"
    assert any("net added prod lines 201 > limit 200" in v for v in r_lines["violations"])

    # 4. Exactly 200 net added prod lines => PASS
    _git(repo, "checkout", "-b", "agent/issue-33", "main")
    (repo / "frontend" / "src" / "ok200.ts").write_text(
        "\n".join(f"export const v{i} = {i}" for i in range(200)) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: 200 net prod lines")
    r_ok200 = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-33",
        head_branch="agent/issue-33",
        pr_body="Fixes #33",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_ok200["status"] == "PASS"
    assert r_ok200["net_added_lines"] == 200
    assert r_ok200["net_added_prod_lines"] == 200

    # 5. 250 added and 100 deleted prod => net 150 <= 200 => PASS
    _git(repo, "checkout", "-b", "agent/issue-34-base", "main")
    (repo / "frontend" / "src" / "shrink.ts").write_text(
        "\n".join(f"export const old{i} = {i}" for i in range(100)) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: seed 100 lines")
    base_with_100 = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-b", "agent/issue-34")
    (repo / "frontend" / "src" / "shrink.ts").write_text(
        "\n".join(f"export const new{i} = {i}" for i in range(250)) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "refactor: replace 100 lines with 250")
    r_net150 = guard.evaluate_pr_guard(
        repo,
        base_ref=base_with_100,
        head_ref_commit="agent/issue-34",
        head_branch="agent/issue-34",
        pr_body="Fixes #34",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_net150["status"] == "PASS"
    assert r_net150["added_lines"] == 250
    assert r_net150["deleted_lines"] == 100
    assert r_net150["net_added_lines"] == 150
    assert r_net150["net_added_prod_lines"] == 150


def test_split_prod_and_test_caps_block_overflow_cross_bucket_gaming_and_fixture_abuse(tmp_path):
    repo = _init_repo(tmp_path)

    # 1. 180 prod lines + 400 test lines (backend + frontend .test.tsx) => PASS
    _git(repo, "checkout", "-b", "agent/issue-35", "main")
    (repo / "frontend" / "src" / "feature.ts").write_text(
        "\n".join(f"export const p{i} = {i}" for i in range(180)) + "\n",
        encoding="utf-8",
    )
    (repo / "backend" / "tests" / "test_extra.py").write_text(
        "\n".join(f"def test_case_{i}(): assert {i} == {i}" for i in range(250)) + "\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "pages").mkdir(parents=True, exist_ok=True)
    (repo / "frontend" / "src" / "pages" / "Demo.test.tsx").write_text(
        "\n".join(f"it('c{i}', () => {{ expect({i}).toBe({i}) }})" for i in range(150)) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: 180 prod + 400 test lines")
    r_split_ok = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-35",
        head_branch="agent/issue-35",
        pr_body="Fixes #35",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_split_ok["status"] == "PASS"
    assert r_split_ok["net_added_prod_lines"] == 180
    assert r_split_ok["net_added_test_lines"] == 400

    # 2. 401 net added test lines => BLOCKED
    _git(repo, "checkout", "-b", "agent/issue-36", "main")
    (repo / "backend" / "tests" / "test_too_big.py").write_text(
        "\n".join(f"def test_big_{i}(): assert {i} == {i}" for i in range(401)) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "test: 401 test lines")
    r_test_over = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-36",
        head_branch="agent/issue-36",
        pr_body="Fixes #36",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_test_over["status"] == "BLOCKED"
    assert any("net added test lines 401 > limit 400" in v for v in r_test_over["violations"])

    # 3. Cross-bucket gaming: deleting 120 comment lines in tests CANNOT offset 201 prod lines
    _git(repo, "checkout", "-b", "agent/issue-37-base", "main")
    (repo / "backend" / "tests" / "test_comments.py").write_text(
        "\n".join(f"# comment {i}" for i in range(120)) + "\ndef test_keep():\n    assert True\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "test: seed comments")
    base_comments = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-b", "agent/issue-37")
    (repo / "backend" / "tests" / "test_comments.py").write_text(
        "def test_keep():\n    assert True\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "sneaky_prod.ts").write_text(
        "\n".join(f"export const s{i} = {i}" for i in range(201)) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: attempt cross-bucket offset")
    r_cross = guard.evaluate_pr_guard(
        repo,
        base_ref=base_comments,
        head_ref_commit="agent/issue-37",
        head_branch="agent/issue-37",
        pr_body="Fixes #37",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_cross["status"] == "BLOCKED"
    assert r_cross["net_added_lines"] == 81
    assert r_cross["net_added_prod_lines"] == 201
    assert any("net added prod lines 201 > limit 200" in v for v in r_cross["violations"])

    # 4. Python file inside backend/tests/fixtures/ is NOT excluded as a golden data fixture
    _git(repo, "checkout", "-b", "agent/issue-38", "main")
    (repo / "backend" / "tests" / "fixtures").mkdir(parents=True, exist_ok=True)
    (repo / "backend" / "tests" / "fixtures" / "sneak_code.py").write_text(
        "\n".join(f"X_{i} = {i}" for i in range(401)) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "test: python file in fixtures")
    r_py_fix = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-38",
        head_branch="agent/issue-38",
        pr_body="Fixes #38",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_py_fix["status"] == "BLOCKED"
    assert any("net added test lines 401 > limit 400" in v for v in r_py_fix["violations"])

    # 5. Golden fixtures STILL enforce anti-self-grading (delete blocked) and privacy hygiene
    _git(repo, "checkout", "-b", "agent/issue-39-base", "main")
    (repo / "backend" / "tests" / "fixtures").mkdir(parents=True, exist_ok=True)
    (repo / "backend" / "tests" / "fixtures" / "golden.json").write_text("{}\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "test: seed golden fixture")
    base_fix = _git(repo, "rev-parse", "HEAD")

    _git(repo, "checkout", "-b", "agent/issue-39")
    (repo / "backend" / "tests" / "fixtures" / "golden.json").unlink()
    _git(repo, "add", "-u")
    _git(repo, "commit", "-m", "test: delete golden fixture")
    r_del_fix = guard.evaluate_pr_guard(
        repo,
        base_ref=base_fix,
        head_ref_commit="agent/issue-39",
        head_branch="agent/issue-39",
        pr_body="Fixes #39",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_del_fix["status"] == "BLOCKED"
    assert any("deleted test file" in v for v in r_del_fix["violations"])

    _git(repo, "checkout", "-b", "agent/issue-40", base_fix)
    leaked_home = "/" + "Users" + "/demo_user/secret.db"
    (repo / "backend" / "tests" / "fixtures" / "golden.json").write_text(
        json.dumps({"path": leaked_home}) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "test: leak local path in golden fixture")
    r_leak_fix = guard.evaluate_pr_guard(
        repo,
        base_ref=base_fix,
        head_ref_commit="agent/issue-40",
        head_branch="agent/issue-40",
        pr_body="Fixes #40",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_leak_fix["status"] == "BLOCKED"
    assert any("privacy hygiene: hardcoded local home path" in v for v in r_leak_fix["violations"])

    # 6. Private tracked paths like .env / data/ are blocked by privacy hygiene
    _git(repo, "checkout", "-b", "agent/issue-41", "main")
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    _git(repo, "add", ".env")
    _git(repo, "commit", "-m", "chore: track env")
    r_env = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-41",
        head_branch="agent/issue-41",
        pr_body="Fixes #41",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_env["status"] == "BLOCKED"
    assert any(
        "privacy hygiene: forbidden private/local path: .env" in v for v in r_env["violations"]
    )


def test_linked_issue_provenance_enforces_owner_id_label_and_non_pr(tmp_path):
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "agent/fix-ui", "main")
    (repo / "docs" / "note.md").write_text("small edit\n", encoding="utf-8")
    _git(repo, "add", "docs/note.md")
    _git(repo, "commit", "-m", "docs: small edit")

    # 1. Missing linked issue reference
    r_missing = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/fix-ui",
        head_branch="agent/fix-ui",
        pr_body="No issue linked here.",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_missing["status"] == "BLOCKED"
    assert any("missing linked issue reference" in v for v in r_missing["violations"])

    # 2. Wrong author numeric ID (and boolean ID spoofing)
    r_wrong_owner = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/fix-ui",
        head_branch="agent/fix-ui",
        pr_body="Fixes #55",
        repo_slug=REPO_SLUG,
        issue_fetcher=lambda n: {
            "number": n,
            "user": {"id": 999999, "login": "stranger"},
            "labels": [{"name": "agent-ok"}],
        },
    )
    assert r_wrong_owner["status"] == "BLOCKED"
    assert any(
        "author numeric ID 999999 != required owner ID 122831462" in v
        for v in r_wrong_owner["violations"]
    )

    # 2b. Boolean author ID spoofing (isinstance(True, int) is True in Python)
    r_bool_owner = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/fix-ui",
        head_branch="agent/fix-ui",
        pr_body="Fixes #55",
        repo_slug=REPO_SLUG,
        owner_id=1,
        issue_fetcher=lambda n: {
            "number": n,
            "user": {"id": True},
            "labels": [{"name": "agent-ok"}],
        },
    )
    assert r_bool_owner["status"] == "BLOCKED"
    assert any(
        "author numeric ID True != required owner ID 1" in v for v in r_bool_owner["violations"]
    )

    # 3. Missing `agent-ok` label
    r_no_label = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/fix-ui",
        head_branch="agent/fix-ui",
        pr_body="Fixes #56",
        repo_slug=REPO_SLUG,
        issue_fetcher=lambda n: {
            "number": n,
            "user": {"id": OWNER_ID},
            "labels": [{"name": "enhancement"}],
        },
    )
    assert r_no_label["status"] == "BLOCKED"
    assert any("missing required label 'agent-ok'" in v for v in r_no_label["violations"])

    # 4. Pull request disguised as an issue
    r_pr_ref = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/fix-ui",
        head_branch="agent/fix-ui",
        pr_body="Closes #57",
        repo_slug=REPO_SLUG,
        issue_fetcher=lambda n: {
            "number": n,
            "user": {"id": OWNER_ID},
            "labels": [{"name": "agent-ok"}],
            "pull_request": {"url": "https://api.github.com/repos/x/y/pulls/57"},
        },
    )
    assert r_pr_ref["status"] == "BLOCKED"
    assert any("is a pull request" in v for v in r_pr_ref["violations"])

    # 5. Cross-repo URL and branch-vs-body issue mismatch
    r_cross = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/fix-ui",
        head_branch="agent/issue-42",
        pr_body="Fixes https://github.com/other/repo/issues/42\nCloses #99",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_cross["status"] == "BLOCKED"
    assert any("external repository" in v for v in r_cross["violations"])
    assert any("does not match PR body" in v for v in r_cross["violations"])

    # 6. Bot account on non-agent branch is still enforced; API error fails closed.
    def _failing_fetcher(n: int) -> dict[str, Any]:
        raise guard.GuardError("GitHub API returned HTTP 404")

    r_bot = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/fix-ui",
        head_branch="feat/bot-branch",
        author_login="tb-worker[bot]",
        author_type="Bot",
        pr_body="Fixes #58",
        repo_slug=REPO_SLUG,
        issue_fetcher=_failing_fetcher,
    )
    assert r_bot["status"] == "BLOCKED"
    assert any("HTTP 404" in v for v in r_bot["violations"])


def test_cli_event_path_and_issue_json_end_to_end(tmp_path, capsys):
    repo = _init_repo(tmp_path)
    base_sha = _git(repo, "rev-parse", "main")
    _git(repo, "checkout", "-b", "agent/issue-88", "main")
    (repo / "docs" / "note.md").write_text("cli ok\n", encoding="utf-8")
    _git(repo, "add", "docs/note.md")
    _git(repo, "commit", "-m", "docs: cli ok")
    head_sha = _git(repo, "rev-parse", "HEAD")

    event_file = tmp_path / "event.json"
    event_file.write_text(
        json.dumps(
            {
                "pull_request": {
                    "body": "Resolves #88",
                    "user": {"login": "archerthegoat", "type": "User"},
                    "base": {"ref": "main", "sha": base_sha},
                    "head": {"ref": "agent/issue-88", "sha": head_sha},
                },
                "repository": {"full_name": REPO_SLUG},
            }
        ),
        encoding="utf-8",
    )
    issue_file = tmp_path / "issue.json"
    issue_file.write_text(json.dumps({"88": _ok_issue_fetcher(88)}), encoding="utf-8")

    rc_ok = guard.main(
        [
            "--repo",
            str(repo),
            "--event-path",
            str(event_file),
            "--issue-json",
            str(issue_file),
        ]
    )
    out_ok, err_ok = capsys.readouterr()
    assert (rc_ok, err_ok) == (0, "")
    parsed = json.loads(out_ok)
    assert parsed["status"] == "PASS"
    assert parsed["linked_issues"] == [88]

    # Wrong owner in fixture must return exit code 1 withstderr summary.
    issue_file.write_text(
        json.dumps(
            {
                "88": {
                    "number": 88,
                    "user": {"id": 111},
                    "labels": [{"name": "agent-ok"}],
                }
            }
        ),
        encoding="utf-8",
    )
    rc_bad = guard.main(
        [
            "--repo",
            str(repo),
            "--event-path",
            str(event_file),
            "--issue-json",
            str(issue_file),
        ]
    )
    out_bad, err_bad = capsys.readouterr()
    assert rc_bad == 1
    assert json.loads(out_bad)["status"] == "BLOCKED"
    assert "bot-path-guard: BLOCKED" in err_bad


def test_fail_closed_identity_isolation_blocks_machine_accounts_bot_senders_and_forks(tmp_path):
    """Mode B fail-closed tests: only explicitly verified same-repo human owner PRs skip."""
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-b", "feat/machine-bypass", "main")
    (repo / "docs" / "note.md").write_text("safe doc edit\n", encoding="utf-8")
    _git(repo, "add", "docs/note.md")
    _git(repo, "commit", "-m", "docs: small edit")

    # 1. Dedicated machine account (type='User', no '[bot]' suffix, ID != owner) on non-agent
    #    branch MUST fail closed and be blocked even with a valid linked owner issue.
    r_machine_feat = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="feat/machine-bypass",
        head_branch="feat/machine-bypass",
        author_id=987654321,
        author_login="tb-gcp-dev-worker",
        author_type="User",
        sender_id=987654321,
        sender_login="tb-gcp-dev-worker",
        sender_type="User",
        head_repo_slug=REPO_SLUG,
        pr_body="Fixes #42",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_machine_feat["status"] == "BLOCKED"
    assert any("must use an 'agent/*' head branch" in v for v in r_machine_feat["violations"])

    # 2. Dedicated machine account on `agent/issue-42` with safe diff + valid issue => PASS.
    r_machine_agent = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="feat/machine-bypass",
        head_branch="agent/issue-42-docs",
        author_id=987654321,
        author_login="tb-gcp-dev-worker",
        author_type="User",
        sender_id=987654321,
        sender_login="tb-gcp-dev-worker",
        sender_type="User",
        head_repo_slug=REPO_SLUG,
        pr_body="Fixes #42",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_machine_agent["status"] == "PASS"
    assert r_machine_agent["violations"] == []

    # 3. GitHub App `[bot]` on non-agent branch => BLOCKED; on `agent/issue-42` => PASS.
    r_app_feat = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="feat/machine-bypass",
        head_branch="feat/app-bypass",
        author_id=555555,
        author_login="tb-gcp-dev[bot]",
        author_type="Bot",
        sender_id=555555,
        sender_login="tb-gcp-dev[bot]",
        sender_type="Bot",
        head_repo_slug=REPO_SLUG,
        pr_body="Fixes #42",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_app_feat["status"] == "BLOCKED"
    assert any("must use an 'agent/*' head branch" in v for v in r_app_feat["violations"])

    r_app_agent = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="feat/machine-bypass",
        head_branch="agent/issue-42-bot",
        author_id=555555,
        author_login="tb-gcp-dev[bot]",
        author_type="Bot",
        sender_id=555555,
        sender_login="tb-gcp-dev[bot]",
        sender_type="Bot",
        head_repo_slug=REPO_SLUG,
        pr_body="Fixes #42",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_app_agent["status"] == "PASS"

    # 4. Human-created PR where a bot/machine account pushes a commit (`sender` != human owner)
    #    MUST fail closed (not skipped).
    r_bot_push_to_human_pr = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="feat/machine-bypass",
        head_branch="feat/human-feature",
        author_id=OWNER_ID,
        author_login="archerthegoat",
        author_type="User",
        sender_id=987654321,
        sender_login="tb-gcp-dev-worker",
        sender_type="User",
        head_repo_slug=REPO_SLUG,
        pr_body="Human PR hijacked by machine push",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_bot_push_to_human_pr["status"] == "BLOCKED"
    assert "event sender ID 987654321" in r_bot_push_to_human_pr["enforcement_reason"]

    # 5. Cross-repo / fork PR MUST fail closed even if IDs match.
    r_fork = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="feat/machine-bypass",
        head_branch="feat/fork-change",
        author_id=OWNER_ID,
        author_login="archerthegoat",
        author_type="User",
        sender_id=OWNER_ID,
        sender_login="archerthegoat",
        sender_type="User",
        head_repo_slug="external-user/tradingboard",
        pr_body="Fork PR",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_fork["status"] == "BLOCKED"
    assert "cross-repository/fork PR" in r_fork["enforcement_reason"]

    # 6. Boolean ID spoofing, empty allowlist, bare `agent/`, and `--force` all fail closed.
    r_bool_id = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="feat/machine-bypass",
        head_branch="feat/bool-spoof",
        author_id=True,
        author_login="archerthegoat",
        author_type="User",
        sender_id=True,
        sender_login="archerthegoat",
        sender_type="User",
        head_repo_slug=REPO_SLUG,
        owner_id=1,
        exempt_human_ids=(1,),
        pr_body="Bool spoof",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_bool_id["status"] == "BLOCKED"

    r_empty_allowlist = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="feat/machine-bypass",
        head_branch="feat/no-exempt",
        author_id=OWNER_ID,
        author_login="archerthegoat",
        author_type="User",
        sender_id=OWNER_ID,
        sender_login="archerthegoat",
        sender_type="User",
        head_repo_slug=REPO_SLUG,
        exempt_human_ids=(),
        pr_body="No allowlist",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_empty_allowlist["status"] == "BLOCKED"

    r_bare_agent = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="feat/machine-bypass",
        head_branch="agent/",
        author_id=OWNER_ID,
        author_login="archerthegoat",
        author_type="User",
        sender_id=OWNER_ID,
        sender_login="archerthegoat",
        sender_type="User",
        head_repo_slug=REPO_SLUG,
        pr_body="Fixes #42",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_bare_agent["status"] == "BLOCKED"
    assert any("must use an 'agent/*' head branch" in v for v in r_bare_agent["violations"])

    r_forced = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="feat/machine-bypass",
        head_branch="feat/human-forced",
        author_id=OWNER_ID,
        author_login="archerthegoat",
        author_type="User",
        sender_id=OWNER_ID,
        sender_login="archerthegoat",
        sender_type="User",
        head_repo_slug=REPO_SLUG,
        force=True,
        pr_body="Forced run",
        repo_slug=REPO_SLUG,
        issue_fetcher=_ok_issue_fetcher,
    )
    assert r_forced["status"] == "BLOCKED"
    assert r_forced["enforcement_reason"] == "forced enforcement via --force"


def test_cli_event_path_fail_closed_human_exemption_and_sender_enforcement(tmp_path, capsys):
    repo = _init_repo(tmp_path)
    base_sha = _git(repo, "rev-parse", "main")
    _git(repo, "checkout", "-b", "feat/human-prd", "main")
    (repo / "docs" / "PRD.md").write_text("# Human PRD update\n", encoding="utf-8")
    _git(repo, "add", "docs/PRD.md")
    _git(repo, "commit", "-m", "docs: human update")
    head_sha = _git(repo, "rev-parse", "HEAD")

    issue_file = tmp_path / "issue.json"
    issue_file.write_text(json.dumps({"42": _ok_issue_fetcher(42)}), encoding="utf-8")

    # 1. Verified human owner event JSON => SKIPPED (rc=0)
    event_human = tmp_path / "event-human.json"
    event_human.write_text(
        json.dumps(
            {
                "sender": {"id": OWNER_ID, "login": "archerthegoat", "type": "User"},
                "pull_request": {
                    "body": "Human PR",
                    "user": {"id": OWNER_ID, "login": "archerthegoat", "type": "User"},
                    "base": {"ref": "main", "sha": base_sha},
                    "head": {
                        "ref": "feat/human-prd",
                        "sha": head_sha,
                        "repo": {"full_name": REPO_SLUG},
                    },
                },
                "repository": {"full_name": REPO_SLUG},
            }
        ),
        encoding="utf-8",
    )
    rc_human = guard.main(
        [
            "--repo",
            str(repo),
            "--event-path",
            str(event_human),
            "--issue-json",
            str(issue_file),
        ]
    )
    out_h, err_h = capsys.readouterr()
    assert (rc_human, err_h) == (0, "")
    assert json.loads(out_h)["status"] == "SKIPPED"

    # 2. Missing `sender` in event JSON => fail-closed BLOCKED (rc=1)
    event_no_sender = tmp_path / "event-no-sender.json"
    event_no_sender.write_text(
        json.dumps(
            {
                "pull_request": {
                    "body": "Human PR missing sender",
                    "user": {"id": OWNER_ID, "login": "archerthegoat", "type": "User"},
                    "base": {"ref": "main", "sha": base_sha},
                    "head": {
                        "ref": "feat/human-prd",
                        "sha": head_sha,
                        "repo": {"full_name": REPO_SLUG},
                    },
                },
                "repository": {"full_name": REPO_SLUG},
            }
        ),
        encoding="utf-8",
    )
    rc_no_sender = guard.main(
        [
            "--repo",
            str(repo),
            "--event-path",
            str(event_no_sender),
            "--issue-json",
            str(issue_file),
        ]
    )
    out_ns, err_ns = capsys.readouterr()
    assert rc_no_sender == 1
    assert json.loads(out_ns)["status"] == "BLOCKED"
    assert "bot-path-guard: BLOCKED" in err_ns

    # 3. Bot sender pushing to human PR => fail-closed BLOCKED (rc=1)
    event_bot_sender = tmp_path / "event-bot-sender.json"
    event_bot_sender.write_text(
        json.dumps(
            {
                "sender": {"id": 555555, "login": "tb-gcp-dev[bot]", "type": "Bot"},
                "pull_request": {
                    "body": "Human PR with bot synchronize push",
                    "user": {"id": OWNER_ID, "login": "archerthegoat", "type": "User"},
                    "base": {"ref": "main", "sha": base_sha},
                    "head": {
                        "ref": "feat/human-prd",
                        "sha": head_sha,
                        "repo": {"full_name": REPO_SLUG},
                    },
                },
                "repository": {"full_name": REPO_SLUG},
            }
        ),
        encoding="utf-8",
    )
    rc_bot_sender = guard.main(
        [
            "--repo",
            str(repo),
            "--event-path",
            str(event_bot_sender),
            "--issue-json",
            str(issue_file),
        ]
    )
    out_bs, _ = capsys.readouterr()
    assert rc_bot_sender == 1
    assert json.loads(out_bs)["status"] == "BLOCKED"


def test_mode_2b_dual_label_and_latest_owner_event_authorization(tmp_path, capsys):
    import io

    repo = _init_repo(tmp_path)
    base_sha = _git(repo, "rev-parse", "main")
    _git(repo, "checkout", "-b", "agent/issue-201", "main")
    (repo / "docs" / "note.md").write_text("mode 2b change\n", encoding="utf-8")
    _git(repo, "add", "docs/note.md")
    _git(repo, "commit", "-m", "docs: mode 2b change")
    head_sha = _git(repo, "rev-parse", "HEAD")

    bot_id = 777001
    stranger_id = 888999

    def _bot_issue(num: int, labels: list[str] | None = None, author: int = bot_id):
        return {
            "number": num,
            "user": {"id": author, "login": "tb-demand-miner[bot]"},
            "labels": [
                {"name": name}
                for name in (
                    ["agent-demand-proposal", "lane:demand", "agent-ok"]
                    if labels is None
                    else labels
                )
            ],
        }

    # 1. Backward compatibility: when trusted_proposal_bot_id is None, bot author is rejected.
    r_disabled = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-201",
        head_branch="agent/issue-201",
        pr_body="Fixes #201",
        repo_slug=REPO_SLUG,
        issue_fetcher=lambda n: _bot_issue(n),
        issue_events_fetcher=lambda _n: [
            {"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": OWNER_ID}}
        ],
    )
    assert r_disabled["status"] == "BLOCKED"
    assert any(f"author numeric ID {bot_id}" in v for v in r_disabled["violations"])

    # 2. Mode 2B happy path: bot author + proposal label + agent-ok + owner is latest actor.
    r_ok = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-201",
        head_branch="agent/issue-201",
        pr_body="Fixes #201",
        repo_slug=REPO_SLUG,
        trusted_proposal_bot_id=bot_id,
        issue_fetcher=lambda n: _bot_issue(n),
        issue_events_fetcher=lambda _n: [
            {"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": bot_id}},
            {"event": "unlabeled", "label": {"name": "agent-ok"}, "actor": {"id": OWNER_ID}},
            {"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": OWNER_ID}},
        ],
    )
    assert r_ok["status"] == "PASS"
    assert r_ok["violations"] == []

    # 3. Attack paths: untrusted bot, self-label, non-owner label, owner unlabel,
    #    owner unlabel + bot relabel, missing proposal label, missing events fetcher.
    attack_cases = [
        (
            "untrusted_bot",
            _bot_issue(201, author=999111),
            [{"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": OWNER_ID}}],
            "author numeric ID 999111",
        ),
        (
            "bot_self_label",
            _bot_issue(201),
            [{"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": bot_id}}],
            f"actor ID {bot_id}",
        ),
        (
            "non_owner_label",
            _bot_issue(201),
            [{"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": stranger_id}}],
            f"actor ID {stranger_id}",
        ),
        (
            "owner_unlabeled",
            _bot_issue(201),
            [
                {"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": OWNER_ID}},
                {"event": "unlabeled", "label": {"name": "agent-ok"}, "actor": {"id": OWNER_ID}},
            ],
            "most recent 'agent-ok' event is 'unlabeled'",
        ),
        (
            "owner_unlabel_then_bot_relabel",
            _bot_issue(201),
            [
                {"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": OWNER_ID}},
                {"event": "unlabeled", "label": {"name": "agent-ok"}, "actor": {"id": OWNER_ID}},
                {"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": bot_id}},
            ],
            f"actor ID {bot_id}",
        ),
        (
            "missing_proposal_label",
            _bot_issue(201, labels=["agent-ok"]),
            [{"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": OWNER_ID}}],
            "missing required proposal label 'agent-demand-proposal'",
        ),
        (
            "missing_events",
            _bot_issue(201),
            [],
            "no labeled/unlabeled event found",
        ),
    ]
    for case_name, issue_payload, events_payload, expected in attack_cases:
        res = guard.evaluate_pr_guard(
            repo,
            base_ref="main",
            head_ref_commit="agent/issue-201",
            head_branch="agent/issue-201",
            pr_body="Fixes #201",
            repo_slug=REPO_SLUG,
            trusted_proposal_bot_id=bot_id,
            issue_fetcher=lambda _n, p=issue_payload: p,
            issue_events_fetcher=lambda _n, ev=events_payload: ev,
        )
        assert res["status"] == "BLOCKED", case_name
        assert any(expected in v for v in res["violations"]), f"{case_name}: {res['violations']}"

    # 4. Missing issue_events_fetcher fails closed.
    r_no_ev_fn = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-201",
        head_branch="agent/issue-201",
        pr_body="Fixes #201",
        repo_slug=REPO_SLUG,
        trusted_proposal_bot_id=bot_id,
        issue_fetcher=lambda n: _bot_issue(n),
    )
    assert r_no_ev_fn["status"] == "BLOCKED"
    assert any("missing issue_events_fetcher" in v for v in r_no_ev_fn["violations"])

    # 5. CLI --trusted-proposal-bot-id with offline fixture embedded `events`.
    fixture = tmp_path / "issue-201.json"
    issue_with_events = _bot_issue(201)
    issue_with_events["events"] = [
        {"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": OWNER_ID}}
    ]
    fixture.write_text(json.dumps({"201": issue_with_events}), encoding="utf-8")
    rc = guard.main(
        [
            "--repo",
            str(repo),
            "--base",
            base_sha,
            "--head",
            head_sha,
            "--head-ref",
            "agent/issue-201",
            "--pr-body",
            "Fixes #201",
            "--repo-slug",
            REPO_SLUG,
            "--trusted-proposal-bot-id",
            str(bot_id),
            "--issue-json",
            str(fixture),
            "--force",
        ]
    )
    out, err = capsys.readouterr()
    assert (rc, err) == (0, "")
    assert json.loads(out)["status"] == "PASS"

    # 6. Live paginated fetch_github_issue_events + off-origin redirect guard.
    class _FakeResp:
        def __init__(self, body: Any, headers: dict[str, str] | None = None) -> None:
            self._buf = io.BytesIO(json.dumps(body).encode("utf-8"))
            self.headers = dict(headers or {})

        def read(self) -> bytes:
            return self._buf.read()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    page2 = f"https://api.github.com/repos/{REPO_SLUG}/issues/201/events?per_page=100&page=2"
    seen_urls: list[str] = []

    def _paginated_opener(req, timeout=15.0):
        seen_urls.append(req.full_url)
        if "page=2" not in req.full_url:
            return _FakeResp(
                [{"event": "assigned", "actor": {"id": bot_id}}],
                headers={"Link": f'<{page2}>; rel="next"'},
            )
        else:
            return _FakeResp(
                [{"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": OWNER_ID}}]
            )

    evs = guard.fetch_github_issue_events(REPO_SLUG, 201, token="tok", opener=_paginated_opener)
    assert len(seen_urls) == 2
    assert len(evs) == 2
    assert guard.is_label_currently_applied_by_owner(
        evs, required_label="agent-ok", owner_id=OWNER_ID
    ) == (True, "ok")

    def _evil_opener(req, timeout=15.0):
        return _FakeResp([], headers={"Link": '<https://evil.example/events?page=2>; rel="next"'})

    with pytest.raises(guard.GuardError, match="off-origin"):
        guard.fetch_github_issue_events(REPO_SLUG, 201, token="tok", opener=_evil_opener)

    # W1B2-01: truncated pagination with remaining rel="next" MUST fail closed.
    with pytest.raises(guard.GuardError, match="truncated"):
        guard.fetch_github_issue_events(
            REPO_SLUG,
            201,
            token="tok",
            opener=_paginated_opener,
            max_pages=1,
        )

    # W1B2-02: malformed float IDs must NOT match integer owner_id or bot_id.
    assert (
        guard.is_label_currently_applied_by_owner(
            [{"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": float(OWNER_ID)}}],
            required_label="agent-ok",
            owner_id=OWNER_ID,
        )[0]
        is False
    )
    _, float_viols = guard.validate_linked_issues(
        "Fixes #202",
        "agent/issue-202",
        repo_slug=REPO_SLUG,
        owner_id=OWNER_ID,
        required_label="agent-ok",
        trusted_proposal_bot_id=bot_id,
        issue_fetcher=lambda _n: {
            "number": 202,
            "user": {"id": float(OWNER_ID)},
            "labels": [{"name": "agent-ok"}],
        },
        issue_events_fetcher=lambda _n: [],
    )
    assert any("author numeric ID" in v for v in float_viols)
    _, float_bot_viols = guard.validate_linked_issues(
        "Fixes #203",
        "agent/issue-203",
        repo_slug=REPO_SLUG,
        owner_id=OWNER_ID,
        required_label="agent-ok",
        trusted_proposal_bot_id=bot_id,
        issue_fetcher=lambda _n: {
            "number": 203,
            "user": {"id": float(bot_id)},
            "labels": [{"name": "agent-demand-proposal"}, {"name": "agent-ok"}],
        },
        issue_events_fetcher=lambda _n: [
            {"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": OWNER_ID}}
        ],
    )
    assert any("author numeric ID" in v for v in float_bot_viols)
