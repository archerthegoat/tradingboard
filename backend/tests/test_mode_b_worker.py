"""Comprehensive offline unit tests for Mode B PR worker, issue scanner, and systemd templates."""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
OWNER_ID = 122831462
REPO_SLUG = "archerthegoat/tradingboard"


def _load_script(mod_name: str, filename: str):
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    else:
        pass
    path = REPO_ROOT / "scripts" / filename
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


worker = _load_script("tb_mode_b_worker", "mode_b_worker.py")
scanner = _load_script("tb_scan_agent_issues", "scan_agent_issues.py")
land = _load_script("tb_land_mod_test", "land.py")
guard = _load_script("tb_guard_mod_test", "check_bot_pr_guard.py")


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _init_origin_and_clone(tmp_path: Path) -> tuple[Path, Path]:
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))

    seed = tmp_path / "seed"
    _git(tmp_path, "clone", str(origin), str(seed))
    _git(seed, "config", "user.email", "seed@example.com")
    _git(seed, "config", "user.name", "Seed User")
    (seed / "tier-map.yaml").write_text(
        (REPO_ROOT / "tier-map.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (seed / "docs").mkdir()
    (seed / "docs" / "note.md").write_text("line1\nline2\n", encoding="utf-8")
    (seed / "backend" / "app" / "domain").mkdir(parents=True)
    (seed / "backend" / "app" / "domain" / "core.py").write_text("X = 1\n", encoding="utf-8")
    (seed / "backend" / "tests").mkdir(parents=True)
    (seed / "backend" / "tests" / "test_ok.py").write_text(
        "def test_ok():\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "chore: initial commit")
    _git(seed, "push", "-u", "origin", "main")

    clone = tmp_path / "worker_repo"
    _git(tmp_path, "clone", str(origin), str(clone))
    _git(clone, "config", "user.email", "worker@example.com")
    _git(clone, "config", "user.name", "Mode B Worker")
    return origin, clone


def _make_issue(
    num: int,
    *,
    author_id: Any = OWNER_ID,
    labels: list[str] | None = None,
    state: str = "open",
    is_pr: bool = False,
    title: str | None = None,
) -> dict[str, Any]:
    lbls = ["agent-ok"] if labels is None else labels
    payload: dict[str, Any] = {
        "number": num,
        "state": state,
        "title": title or f"Task #{num}",
        "body": f"Scoped change for #{num}",
        "html_url": f"https://github.com/{REPO_SLUG}/issues/{num}",
        "user": {"id": author_id, "login": "owner"},
        "labels": [{"name": name} for name in lbls],
    }
    if is_pr:
        payload["pull_request"] = {"url": f"https://api.github.com/repos/{REPO_SLUG}/pulls/{num}"}
    else:
        pass
    return payload


class FakeGitHub:
    def __init__(
        self,
        *,
        issues: list[dict[str, Any]] | None = None,
        pulls: list[dict[str, Any]] | None = None,
        events_by_issue: dict[int, list[dict[str, Any]]] | None = None,
    ) -> None:
        self.issues = list(issues or [])
        self.pulls = list(pulls or [])
        self.events_by_issue = dict(events_by_issue or {})
        self.created_prs: list[dict[str, Any]] = []
        self.api_calls: list[str] = []

    def list_open_issues(self, repo_slug: str, label: str) -> list[dict[str, Any]]:
        self.api_calls.append(f"issues:{repo_slug}:{label}")
        return list(self.issues)

    def list_issue_events(self, repo_slug: str, issue_number: int) -> list[dict[str, Any]]:
        self.api_calls.append(f"events:{issue_number}")
        if issue_number in self.events_by_issue:
            return list(self.events_by_issue[issue_number])
        else:
            return [
                {
                    "event": "labeled",
                    "label": {"name": "agent-ok"},
                    "actor": {"id": OWNER_ID},
                }
            ]

    def list_open_pulls(self, repo_slug: str) -> list[dict[str, Any]]:
        self.api_calls.append(f"pulls:{repo_slug}")
        return list(self.pulls)

    def create_draft_pr(
        self, repo_slug: str, *, title: str, head: str, base: str, body: str
    ) -> dict[str, Any]:
        self.api_calls.append(f"create_pr:{head}")
        pr_num = 500 + len(self.created_prs)
        pr = {
            "number": pr_num,
            "html_url": f"https://github.com/{repo_slug}/pull/{pr_num}",
            "title": title,
            "head": {"ref": head, "repo": {"full_name": repo_slug}},
            "base": {"ref": base},
            "body": body,
            "draft": True,
        }
        self.created_prs.append(pr)
        return pr


def test_pause_circuit_breaker_halts_worker_and_cli_without_token(tmp_path, monkeypatch, capsys):
    _, repo = _init_origin_and_clone(tmp_path)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "PAUSE").write_text("maintenance\n", encoding="utf-8")

    gh = FakeGitHub(issues=[_make_issue(10)])
    cfg = worker.WorkerConfig(repo_dir=repo, state_dir=state_dir, repo_slug=REPO_SLUG)

    res_once = worker.run_once(cfg, gh)
    assert res_once["status"] == "PAUSED"
    assert gh.api_calls == []
    assert not (state_dir / "state.json").exists()

    res_sync = worker.sync_open_prs(cfg, gh)
    assert res_sync["status"] == "PAUSED"

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    rc = worker.main(
        [
            "--once",
            "--repo-dir",
            str(repo),
            "--state-dir",
            str(state_dir),
            "--repo-slug",
            REPO_SLUG,
        ]
    )
    out, err = capsys.readouterr()
    assert (rc, err) == (0, "")
    assert json.loads(out)["status"] == "PAUSED"


def test_daily_cap_enforced_and_rolls_over_next_utc_day(tmp_path):
    _, repo = _init_origin_and_clone(tmp_path)
    state_dir = tmp_path / "state"
    worker.save_state(
        state_dir,
        {
            "utc_date": "2026-12-15",
            "daily_dispatches": 3,
            "issue_failures": {},
            "last_run_at": None,
            "last_status": "PR_OPENED",
            "history": [],
        },
    )

    gh = FakeGitHub(issues=[_make_issue(12)])
    cfg = worker.WorkerConfig(
        repo_dir=repo, state_dir=state_dir, repo_slug=REPO_SLUG, daily_cap=3, dry_run=True
    )

    same_day = datetime(2026, 12, 15, 23, 59, tzinfo=UTC)
    capped = worker.run_once(cfg, gh, now_utc=same_day)
    assert capped["status"] == "DAILY_CAP_REACHED"
    assert gh.api_calls == []

    next_day = datetime(2026, 12, 16, 0, 1, tzinfo=UTC)
    rolled = worker.run_once(cfg, gh, now_utc=next_day)
    assert rolled["status"] == "DRY_RUN"
    assert rolled["issue_number"] == 12
    assert rolled["branch"] == "agent/issue-12"


def test_owner_filter_label_actor_open_pr_idempotency_and_retry_cap(tmp_path):
    _, repo = _init_origin_and_clone(tmp_path)
    state_dir = tmp_path / "state"
    state = {
        "utc_date": "2026-12-15",
        "daily_dispatches": 0,
        "issue_failures": {"50": 2},
        "last_run_at": None,
        "last_status": "INIT",
        "history": [],
    }
    issues = [
        _make_issue(10, author_id=999999),  # stranger author
        _make_issue(11, author_id=True),  # bool ID spoof
        _make_issue(12, is_pr=True),  # PR disguised as issue
        _make_issue(13, state="closed"),  # closed
        _make_issue(14, labels=["enhancement"]),  # missing agent-ok
        _make_issue(15),  # labeled by stranger
        _make_issue(42),  # open PR by branch
        _make_issue(43),  # open PR by Fixes #43 in body
        _make_issue(50),  # retry cap reached
        _make_issue(60),  # valid!
    ]
    open_pulls = [
        {"number": 1, "head": {"ref": "agent/issue-42"}, "body": "Draft"},
        {"number": 2, "head": {"ref": "agent/custom"}, "body": "Fixes #43"},
    ]
    events_by_issue = {
        15: [{"event": "labeled", "label": {"name": "agent-ok"}, "actor": {"id": 888888}}],
    }
    gh = FakeGitHub(issues=issues, pulls=open_pulls, events_by_issue=events_by_issue)
    cfg = worker.WorkerConfig(
        repo_dir=repo, state_dir=state_dir, repo_slug=REPO_SLUG, max_retries=2
    )

    eligible, skipped = worker.filter_eligible_issues(issues, open_pulls, state, cfg, gh)
    assert [i["number"] for i in eligible] == [60]
    reasons = {item["issue_number"]: item["reason"] for item in skipped}
    assert reasons == {
        10: "author_not_owner",
        11: "author_not_owner",
        12: "not_an_issue",
        13: "not_open",
        14: "missing_required_label",
        15: "label_actor_not_owner",
        42: "open_pr_exists",
        43: "open_pr_exists",
        50: "retry_cap_reached",
    }

    # When only skipped issues remain, worker returns IDLE.
    gh_idle = FakeGitHub(
        issues=[_make_issue(42), _make_issue(50)], pulls=open_pulls, events_by_issue={}
    )
    worker.save_state(state_dir, state)
    idle_res = worker.run_once(cfg, gh_idle, now_utc=datetime(2026, 12, 15, 10, 0, tzinfo=UTC))
    assert idle_res["status"] == "IDLE"


def test_worktree_runner_preflight_guard_push_and_draft_pr_e2e(tmp_path, monkeypatch):
    origin, repo = _init_origin_and_clone(tmp_path)
    state_dir = tmp_path / "state"
    env_probe = tmp_path / "runner_env.json"

    runner_script = tmp_path / "good_runner.py"
    runner_script.write_text(
        "import json, os\n"
        "from pathlib import Path\n"
        f"Path({str(env_probe)!r}).write_text(json.dumps({{\n"
        "  'issue': os.environ.get('TB_ISSUE_NUMBER'),\n"
        "  'branch': os.environ.get('TB_BRANCH_NAME'),\n"
        "  'has_human_token': 'TB_HUMAN_TOKEN' in os.environ,\n"
        "}), encoding='utf-8')\n"
        "Path('docs/note.md').write_text('line1\\nline2\\nagent-ok change\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("TB_HUMAN_TOKEN", "should-be-stripped")
    gh = FakeGitHub(issues=[_make_issue(71, title="Update docs note")])
    cfg = worker.WorkerConfig(
        repo_dir=repo,
        state_dir=state_dir,
        repo_slug=REPO_SLUG,
        runner_cmd=f"{sys.executable} {runner_script}",
        check_cmd=f"{sys.executable} -c 'print(\"check ok\")'",
        guard_script=REPO_ROOT / "scripts" / "check_bot_pr_guard.py",
        python_bin=sys.executable,
    )

    res = worker.run_once(cfg, gh, now_utc=datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
    assert res["status"] == "PR_OPENED"
    assert res["branch"] == "agent/issue-71"
    assert res["pr_number"] == 500
    assert len(gh.created_prs) == 1
    assert gh.created_prs[0]["draft"] is True
    assert "Fixes #71" in gh.created_prs[0]["body"]

    # Runner env isolated: human token stripped, issue metadata passed.
    probed = json.loads(env_probe.read_text(encoding="utf-8"))
    assert probed == {"issue": "71", "branch": "agent/issue-71", "has_human_token": False}

    # Remote bare repo received the branch, and worktree was cleaned up cleanly.
    remote_refs = _git(origin, "branch", "--list")
    assert "agent/issue-71" in remote_refs
    assert not (state_dir / "worktrees" / "issue-71").exists()
    wt_list = _git(repo, "worktree", "list", "--porcelain")
    assert wt_list.count("worktree ") == 1

    persisted = worker.load_state(state_dir, "2026-12-15")
    assert persisted["daily_dispatches"] == 1
    assert persisted["last_status"] == "PR_OPENED"


def test_preflight_guard_blocks_domain_edit_before_push_and_enforces_retry_cap(tmp_path):
    origin, repo = _init_origin_and_clone(tmp_path)
    state_dir = tmp_path / "state"

    bad_runner = tmp_path / "bad_domain_runner.py"
    bad_runner.write_text(
        "from pathlib import Path\n"
        "Path('backend/app/domain/sneaky.py').write_text('Y = 2\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )
    gh = FakeGitHub(issues=[_make_issue(72, title="Sneaky domain edit")])
    cfg = worker.WorkerConfig(
        repo_dir=repo,
        state_dir=state_dir,
        repo_slug=REPO_SLUG,
        max_retries=1,
        runner_cmd=f"{sys.executable} {bad_runner}",
        check_cmd="",
        guard_script=REPO_ROOT / "scripts" / "check_bot_pr_guard.py",
        python_bin=sys.executable,
    )

    res = worker.run_once(cfg, gh, now_utc=datetime(2026, 12, 15, 13, 0, tzinfo=UTC))
    assert res["status"] == "FAILED"
    assert res["reason"] == "bot_pr_guard_blocked"
    assert res["failure_count"] == 1
    assert gh.created_prs == []
    assert "agent/issue-72" not in _git(origin, "branch", "--list")
    assert not (state_dir / "worktrees" / "issue-72").exists()

    # Next cycle hits retry_cap_reached (max_retries=1) => IDLE without re-running.
    res_retry = worker.run_once(cfg, gh, now_utc=datetime(2026, 12, 15, 13, 30, tzinfo=UTC))
    assert res_retry["status"] == "IDLE"
    assert res_retry["skipped"] == [{"issue_number": 72, "reason": "retry_cap_reached"}]

    # No-op runner also fails closed without pushing.
    noop_runner = tmp_path / "noop.py"
    noop_runner.write_text("print('did nothing')\n", encoding="utf-8")
    gh_noop = FakeGitHub(issues=[_make_issue(73)])
    cfg_noop = worker.WorkerConfig(
        repo_dir=repo,
        state_dir=state_dir,
        repo_slug=REPO_SLUG,
        runner_cmd=f"{sys.executable} {noop_runner}",
        check_cmd="",
        guard_script=REPO_ROOT / "scripts" / "check_bot_pr_guard.py",
        python_bin=sys.executable,
    )
    res_noop = worker.run_once(cfg_noop, gh_noop, now_utc=datetime(2026, 12, 15, 14, 0, tzinfo=UTC))
    assert res_noop["status"] == "FAILED"
    assert res_noop["reason"] == "no_changes_produced"


def test_sync_open_prs_merges_clean_stale_draft_and_aborts_conflicts(tmp_path):
    origin, repo = _init_origin_and_clone(tmp_path)
    state_dir = tmp_path / "state"

    # Create two agent branches off initial main:
    # 1) agent/issue-91 touches docs/clean.md (will merge cleanly with main).
    # 2) agent/issue-92 modifies line1 of docs/note.md (will conflict with main).
    _git(repo, "checkout", "-b", "agent/issue-91", "origin/main")
    (repo / "docs" / "clean.md").write_text("clean agent work\n", encoding="utf-8")
    _git(repo, "add", "docs/clean.md")
    _git(repo, "commit", "-m", "docs: clean branch")
    _git(repo, "push", "-u", "origin", "agent/issue-91")

    _git(repo, "checkout", "-b", "agent/issue-92", "origin/main")
    (repo / "docs" / "note.md").write_text("agent conflict line1\nline2\n", encoding="utf-8")
    _git(repo, "add", "docs/note.md")
    _git(repo, "commit", "-m", "docs: conflicting branch")
    _git(repo, "push", "-u", "origin", "agent/issue-92")

    # Advance main on origin (modifying docs/note.md line1 + adding docs/main_update.md).
    _git(repo, "checkout", "main")
    (repo / "docs" / "note.md").write_text("main updated line1\nline2\n", encoding="utf-8")
    (repo / "docs" / "main_update.md").write_text("fresh main\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "docs: advance main")
    _git(repo, "push", "origin", "main")
    new_main_sha = _git(repo, "rev-parse", "main")

    # Create an already up-to-date branch agent/issue-93.
    _git(repo, "checkout", "-b", "agent/issue-93", "main")
    (repo / "docs" / "fresh.md").write_text("already synced\n", encoding="utf-8")
    _git(repo, "add", "docs/fresh.md")
    _git(repo, "commit", "-m", "docs: fresh branch")
    _git(repo, "push", "-u", "origin", "agent/issue-93")
    _git(repo, "checkout", "main")

    open_pulls = [
        {
            "number": 101,
            "draft": True,
            "base": {"ref": "main"},
            "head": {"ref": "agent/issue-91", "repo": {"full_name": REPO_SLUG}},
        },
        {
            "number": 102,
            "draft": True,
            "base": {"ref": "main"},
            "head": {"ref": "agent/issue-92", "repo": {"full_name": REPO_SLUG}},
        },
        {
            "number": 103,
            "draft": True,
            "base": {"ref": "main"},
            "head": {"ref": "agent/issue-93", "repo": {"full_name": REPO_SLUG}},
        },
        {
            "number": 104,
            "draft": False,  # ready PR ignored
            "base": {"ref": "main"},
            "head": {"ref": "agent/issue-91", "repo": {"full_name": REPO_SLUG}},
        },
        {
            "number": 105,
            "draft": True,
            "base": {"ref": "main"},
            "head": {"ref": "feat/human-branch", "repo": {"full_name": REPO_SLUG}},
        },
    ]
    gh = FakeGitHub(pulls=open_pulls)
    cfg = worker.WorkerConfig(repo_dir=repo, state_dir=state_dir, repo_slug=REPO_SLUG)

    sync_res = worker.sync_open_prs(cfg, gh)
    assert sync_res["status"] == "SYNC_DONE"
    by_pr = {item["pr_number"]: item["result"] for item in sync_res["results"]}
    assert by_pr == {101: "synced", 102: "merge_conflict", 103: "up_to_date"}

    # Verify origin/agent/issue-91 now has new_main_sha as ancestor.
    _git(repo, "fetch", "origin")
    rc_anc = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "merge-base",
            "--is-ancestor",
            new_main_sha,
            "origin/agent/issue-91",
        ],
        check=False,
    ).returncode
    assert rc_anc == 0
    assert _git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1


def test_scan_agent_issues_excludes_forbidden_paths_and_never_applies_agent_ok(tmp_path):
    repo = tmp_path / "scan_repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "scan@example.com")
    _git(repo, "config", "user.name", "Scanner Test")
    (repo / "tier-map.yaml").write_text(
        (REPO_ROOT / "tier-map.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    # Forbidden files with large LOC + TODOs: MUST NEVER be emitted.
    (repo / "backend" / "app" / "domain").mkdir(parents=True)
    (repo / "backend" / "app" / "domain" / "huge_domain.py").write_text(
        "# TODO: forbidden domain todo\n" + "\n".join(f"X_{i} = {i}" for i in range(700)) + "\n",
        encoding="utf-8",
    )
    (repo / "backend" / "app" / "db.py").write_text(
        "# FIXME: forbidden T1 db\n" + "\n".join(f"Y_{i} = {i}" for i in range(700)) + "\n",
        encoding="utf-8",
    )

    # Safe T2 files: oversized frontend file (tested), untested backend screen, TODO/shortcut.
    (repo / "frontend" / "src" / "pages").mkdir(parents=True)
    (repo / "frontend" / "src" / "pages" / "BigPanel.tsx").write_text(
        "\n".join(f"export const r{i} = {i}" for i in range(650)) + "\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "pages" / "BigPanel.test.tsx").write_text(
        "import { r0 } from './BigPanel'\nit('ok', () => { expect(r0).toBe(0) })\n",
        encoding="utf-8",
    )
    (repo / "backend" / "app" / "screens").mkdir(parents=True)
    (repo / "backend" / "app" / "screens" / "_helper_widget.py").write_text(
        "# FIXME: handle empty edge case\n# shortcut: linear scan until >1k rows\n"
        + "\n".join(f"VAL_{i} = {i}" for i in range(100))
        + "\n",
        encoding="utf-8",
    )
    (repo / "backend" / "tests").mkdir(parents=True)
    (repo / "backend" / "tests" / "test_placeholder.py").write_text(
        "def test_ok():\n    assert True\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: seed scan repo")

    report_a = scanner.scan_repository(repo, limit=20, skip_oxlint=True)
    report_b = scanner.scan_repository(repo, limit=20, skip_oxlint=True)
    assert report_a == report_b
    assert report_a["read_only"] is True

    paths = {c["path"] for c in report_a["candidates"]}
    assert "backend/app/domain/huge_domain.py" not in paths
    assert "backend/app/db.py" not in paths
    assert "frontend/src/pages/BigPanel.tsx" in paths
    assert "backend/app/screens/_helper_widget.py" in paths

    categories = {(c["category"], c["path"]) for c in report_a["candidates"]}
    assert ("large_file_refactor", "frontend/src/pages/BigPanel.tsx") in categories
    assert ("missing_unit_test", "backend/app/screens/_helper_widget.py") in categories
    assert ("todo_shortcut_comment", "backend/app/screens/_helper_widget.py") in categories

    md = scanner.render_markdown(report_a)
    assert "Zero issues auto-created and zero `agent-ok` labels applied" in md
    assert "backend/tests/test_helper_widget.py" in md

    # Verify oxlint JSON parsing includes safe T2 files and excludes tests/forbidden paths.
    tmap = land.parse_tier_map(repo / "tier-map.yaml")
    ox_json = json.dumps(
        {
            "diagnostics": [
                {
                    "filename": "src/pages/BigPanel.tsx",
                    "code": "no-unused-vars",
                    "message": "unused variable foo",
                },
                {
                    "filename": "src/pages/BigPanel.test.tsx",
                    "code": "no-unused-vars",
                    "message": "ignored test file",
                },
            ]
        }
    )
    ox_cands = scanner.parse_oxlint_json(ox_json, tmap=tmap, land=land, guard=guard)
    assert [c.path for c in ox_cands] == ["frontend/src/pages/BigPanel.tsx"]

    # Draft creation MUST fail closed if anyone attempts to include 'agent-ok'.
    with pytest.raises(scanner.ScannerError, match="forbidden authorization label"):
        scanner.create_draft_issues(
            report_a["candidates"],
            repo_slug=REPO_SLUG,
            token="tok",
            labels=("agent-candidate", "agent-ok"),
        )

    # Draft creation skips duplicates and applies ONLY 'agent-candidate'.
    first_cand = report_a["candidates"][0]
    second_cand = report_a["candidates"][1]
    posted_payloads: list[dict[str, Any]] = []

    class _FakeResp:
        def __init__(self, body: Any) -> None:
            self._buf = io.BytesIO(json.dumps(body).encode("utf-8"))

        def read(self) -> bytes:
            return self._buf.read()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def _fake_opener(req, timeout=20.0):
        if req.get_method() == "GET":
            return _FakeResp(
                [{"title": "Existing", "body": f"mode-b-scanner-id: {first_cand['id']}"}]
            )
        else:
            body = json.loads(req.data.decode("utf-8"))
            posted_payloads.append(body)
            return _FakeResp(
                {"number": 901, "html_url": f"https://github.com/{REPO_SLUG}/issues/901"}
            )

    created = scanner.create_draft_issues(
        report_a["candidates"],
        repo_slug=REPO_SLUG,
        token="tok",
        max_drafts=1,
        opener=_fake_opener,
    )
    assert len(created) == 1
    assert created[0]["candidate_id"] == second_cand["id"]
    assert created[0]["labels"] == ["agent-candidate"]
    assert posted_payloads[0]["labels"] == ["agent-candidate"]
    assert "agent-ok" not in posted_payloads[0]["labels"]


def test_scripts_bare_if_zero_and_systemd_and_issue_template_contracts():
    # 1. Zero bare `if` across all Mode B guard/worker/scanner Python scripts.
    for rel in (
        "scripts/check_bot_pr_guard.py",
        "scripts/mode_b_worker.py",
        "scripts/scan_agent_issues.py",
    ):
        tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
        bare = [
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse
        ]
        assert bare == [], f"bare if statements found in {rel} at lines {bare}"

    # 2. Systemd service & timer templates enforce security hardening and zero local paths.
    svc = (REPO_ROOT / "ops" / "systemd" / "tb-agent-pr-worker.service.tmpl").read_text(
        encoding="utf-8"
    )
    timer = (REPO_ROOT / "ops" / "systemd" / "tb-agent-pr-worker.timer").read_text(encoding="utf-8")
    for token in (
        "User=__USER__",
        "MemoryMax=3G",
        "NoNewPrivileges=true",
        "ProtectSystem=strict",
        "PrivateTmp=true",
        "ReadWritePaths=__STATE_DIR__ __REPO__",
        "mode_b_worker.py --once",
    ):
        assert token in svc
    assert "Unit=tb-agent-pr-worker.service" in timer
    assert "Persistent=true" in timer
    home_path_re = re.compile(r"(?:/Users/|/home/)[A-Za-z0-9._-]+/")
    assert not home_path_re.search(svc)
    assert not home_path_re.search(timer)

    # 3. GitHub Issue Form template never auto-applies `agent-ok`.
    issue_form = (REPO_ROOT / ".github" / "ISSUE_TEMPLATE" / "agent_task.yml").read_text(
        encoding="utf-8"
    )
    assert "labels: [agent-candidate]" in issue_form
    assert "labels: [agent-ok]" not in issue_form
    assert not home_path_re.search(issue_form)
