#!/usr/bin/env python3
"""Version-controlled 7x24 Mode B Draft PR worker (`scripts/mode_b_worker.py`).

Implements the fail-closed Loop (a) worker contract (`docs/deployment.md §7`,
`docs/GOVERNANCE.md §5.5`) using Python 3.12 stdlib only (zero vendor SDKs, hardcoded
credentials, hostnames, IPs, App IDs, or local paths).

Controls: `PAUSE` circuit breaker -> UTC `DAILY_CAP_REACHED` & per-issue retry cap
(`state.json`) -> Owner-ID-only `agent-ok` polling (`GITHUB_TOKEN`) -> `open_pr_exists`
idempotency -> isolated `git worktree` off `origin/main` -> pluggable runner
(`TB_MODE_B_RUNNER_CMD`) -> local `make check` + `check_bot_pr_guard.py --force`
preflight -> push `agent/issue-<N>` & open Draft PR -> optional `--sync-open-prs`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_OWNER_ID = 122831462
DEFAULT_REQUIRED_LABEL = "agent-ok"
DEFAULT_DAILY_CAP = 3
DEFAULT_MAX_RETRIES = 2
DEFAULT_BASE_BRANCH = "main"
DEFAULT_CHECK_CMD = "make check"
DEFAULT_RUNNER_TIMEOUT_SEC = 1200
DEFAULT_API_BASE = "https://api.github.com"

REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REMOTE_SLUG_RE = re.compile(r"github\.com[:/](?P<slug>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$")
AGENT_ISSUE_BRANCH_RE = re.compile(r"^agent/issue-(\d+)(?:[-/].*)?$", re.IGNORECASE)
PR_ISSUE_REF_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)\b", re.I)


class WorkerError(RuntimeError):
    """Raised when Mode B worker encounters a fail-closed operational error."""


@dataclass(frozen=True)
class WorkerConfig:
    repo_dir: Path
    state_dir: Path
    repo_slug: str
    owner_id: int = DEFAULT_OWNER_ID
    required_label: str = DEFAULT_REQUIRED_LABEL
    daily_cap: int = DEFAULT_DAILY_CAP
    max_retries: int = DEFAULT_MAX_RETRIES
    base_branch: str = DEFAULT_BASE_BRANCH
    runner_cmd: str = ""
    check_cmd: str = DEFAULT_CHECK_CMD
    runner_timeout_sec: int = DEFAULT_RUNNER_TIMEOUT_SEC
    dry_run: bool = False
    verify_label_actor: bool = True
    guard_script: Path | None = None
    python_bin: str = sys.executable


class GitHubClient:
    """Minimal stdlib GitHub REST client authenticated via externally minted token."""

    def __init__(
        self, token: str, *, api_base: str = DEFAULT_API_BASE, timeout: float = 20.0
    ) -> None:
        if not token or not token.strip():
            raise WorkerError("GITHUB_TOKEN (or GH_TOKEN) is required for GitHub API calls")
        else:
            pass
        self._token = token.strip()
        self._api_base = api_base.rstrip("/")
        self._timeout = timeout

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "tradingboard-mode-b-worker",
            "Authorization": f"Bearer {self._token}",
        }
        data: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
            data = json.dumps(payload).encode("utf-8")
        else:
            pass
        req = urllib.request.Request(
            f"{self._api_base}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace").strip()[:240]
            raise WorkerError(f"GitHub API {method} {path} HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, UnicodeDecodeError) as exc:
            raise WorkerError(f"GitHub API {method} {path} failed: {exc}") from exc
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise WorkerError(f"invalid JSON from GitHub API {method} {path}: {exc}") from exc

    def _request_list(self, path: str, label: str) -> list[dict[str, Any]]:
        res = self._request("GET", path)
        if not isinstance(res, list):
            raise WorkerError(f"unexpected non-list response from GitHub {label} API")
        else:
            return [item for item in res if isinstance(item, dict)]

    def list_open_issues(self, repo_slug: str, label: str) -> list[dict[str, Any]]:
        q = urllib.parse.urlencode(
            {
                "state": "open",
                "labels": label,
                "sort": "created",
                "direction": "asc",
                "per_page": 50,
            }
        )
        return self._request_list(f"/repos/{repo_slug}/issues?{q}", "issues")

    def list_issue_events(self, repo_slug: str, issue_number: int) -> list[dict[str, Any]]:
        return self._request_list(
            f"/repos/{repo_slug}/issues/{issue_number}/events?per_page=100",
            f"issue #{issue_number} events",
        )

    def list_open_pulls(self, repo_slug: str) -> list[dict[str, Any]]:
        return self._request_list(f"/repos/{repo_slug}/pulls?state=open&per_page=100", "pulls")

    def create_draft_pr(
        self, repo_slug: str, *, title: str, head: str, base: str, body: str
    ) -> dict[str, Any]:
        res = self._request(
            "POST",
            f"/repos/{repo_slug}/pulls",
            payload={"title": title, "head": head, "base": base, "body": body, "draft": True},
        )
        if not isinstance(res, dict):
            raise WorkerError("unexpected non-object response when opening Draft PR")
        else:
            return res


def _is_valid_owner_id(value: Any, owner_id: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value == owner_id


def _utc_now(now_utc: datetime | None = None) -> datetime:
    if now_utc is None:
        return datetime.now(UTC)
    elif now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=UTC)
    else:
        return now_utc.astimezone(UTC)


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False
    )
    if check and res.returncode != 0:
        raise WorkerError(f"git {' '.join(args)} failed: {(res.stderr or res.stdout).strip()}")
    else:
        return res


def infer_repo_slug(repo_dir: Path) -> str:
    res = _git(repo_dir, "remote", "get-url", "origin", check=False)
    match = REMOTE_SLUG_RE.search(res.stdout.strip()) if res.returncode == 0 else None
    return match.group("slug") if match is not None else ""


def is_paused(state_dir: Path) -> bool:
    return (state_dir / "PAUSE").exists()


def load_state(state_dir: Path, today_utc: str) -> dict[str, Any]:
    state_path = state_dir / "state.json"
    if not state_path.exists():
        return {
            "utc_date": today_utc,
            "daily_dispatches": 0,
            "issue_failures": {},
            "last_run_at": None,
            "last_status": "INIT",
            "history": [],
        }
    else:
        pass
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorkerError(f"corrupt state file {state_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise WorkerError(f"state file {state_path} must contain a JSON object")
    else:
        pass
    state: dict[str, Any] = {
        "utc_date": str(raw.get("utc_date") or today_utc),
        "daily_dispatches": int(raw.get("daily_dispatches") or 0),
        "issue_failures": dict(raw.get("issue_failures") or {}),
        "last_run_at": raw.get("last_run_at"),
        "last_status": str(raw.get("last_status") or "INIT"),
        "history": list(raw.get("history") or []),
    }
    if state["utc_date"] != today_utc:
        state["utc_date"] = today_utc
        state["daily_dispatches"] = 0
    else:
        pass
    return state


def save_state(state_dir: Path, state: dict[str, Any]) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    if isinstance(state.get("history"), list) and len(state["history"]) > 50:
        state["history"] = state["history"][-50:]
    else:
        pass
    tmp = state_dir / "state.json.tmp"
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, state_dir / "state.json")


def _open_pr_issue_numbers(open_pulls: list[dict[str, Any]]) -> set[int]:
    claimed: set[int] = set()
    for pr in open_pulls:
        head = pr.get("head")
        head_ref = head.get("ref") if isinstance(head, dict) else ""
        match = AGENT_ISSUE_BRANCH_RE.match(head_ref.strip()) if isinstance(head_ref, str) else None
        if match is not None:
            claimed.add(int(match.group(1)))
        else:
            pass
        body = pr.get("body")
        if isinstance(body, str):
            claimed.update(int(m.group(1)) for m in PR_ISSUE_REF_RE.finditer(body))
        else:
            pass
    return claimed


def _label_applied_by_owner(
    events: list[dict[str, Any]], *, required_label: str, owner_id: int
) -> bool:
    latest_actor_id: Any = None
    for event in events:
        lbl = event.get("label")
        lbl_name = lbl.get("name") if isinstance(lbl, dict) else None
        if event.get("event") == "labeled" and lbl_name == required_label:
            actor = event.get("actor")
            latest_actor_id = actor.get("id") if isinstance(actor, dict) else None
        else:
            pass
    return _is_valid_owner_id(latest_actor_id, owner_id)


def filter_eligible_issues(
    issues: list[dict[str, Any]],
    open_pulls: list[dict[str, Any]],
    state: dict[str, Any],
    cfg: WorkerConfig,
    github: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return `(eligible_issues, skipped)` enforcing Owner-ID, label actor, retry & PR guards."""
    claimed = _open_pr_issue_numbers(open_pulls)
    failures = state.get("issue_failures") if isinstance(state.get("issue_failures"), dict) else {}
    eligible: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for issue in sorted(issues, key=lambda item: int(item.get("number") or 0)):
        num = issue.get("number")
        user = issue.get("user")
        author_id = user.get("id") if isinstance(user, dict) else None
        labels_raw = issue.get("labels")
        label_names = (
            {
                lbl["name"]
                for lbl in labels_raw
                if isinstance(lbl, dict) and isinstance(lbl.get("name"), str)
            }
            if isinstance(labels_raw, list)
            else set()
        )
        if isinstance(num, bool) or not isinstance(num, int) or num <= 0:
            skipped.append({"issue_number": num, "reason": "invalid_issue_number"})
        elif "pull_request" in issue:
            skipped.append({"issue_number": num, "reason": "not_an_issue"})
        elif issue.get("state") != "open":
            skipped.append({"issue_number": num, "reason": "not_open"})
        elif not _is_valid_owner_id(author_id, cfg.owner_id):
            skipped.append({"issue_number": num, "reason": "author_not_owner"})
        elif cfg.required_label not in label_names:
            skipped.append({"issue_number": num, "reason": "missing_required_label"})
        elif cfg.verify_label_actor and not _label_applied_by_owner(
            github.list_issue_events(cfg.repo_slug, num),
            required_label=cfg.required_label,
            owner_id=cfg.owner_id,
        ):
            skipped.append({"issue_number": num, "reason": "label_actor_not_owner"})
        elif int(failures.get(str(num), 0)) >= cfg.max_retries:
            skipped.append({"issue_number": num, "reason": "retry_cap_reached"})
        elif num in claimed:
            skipped.append({"issue_number": num, "reason": "open_pr_exists"})
        else:
            eligible.append(issue)
    return eligible, skipped


def _git_identity_args(repo: Path) -> list[str]:
    args: list[str] = []
    if not _git(repo, "config", "user.name", check=False).stdout.strip():
        args.extend(["-c", "user.name=tb-mode-b-worker"])
    else:
        pass
    if not _git(repo, "config", "user.email", check=False).stdout.strip():
        args.extend(["-c", "user.email=tb-mode-b-worker@users.noreply.github.com"])
    else:
        pass
    return args


def _remove_worktree(repo_dir: Path, worktree_dir: Path) -> None:
    if worktree_dir.exists():
        _git(repo_dir, "worktree", "remove", "--force", str(worktree_dir), check=False)
    else:
        pass
    _git(repo_dir, "worktree", "prune", check=False)


def _sanitized_runner_env(
    *, issue: dict[str, Any], spec_file: Path, worktree_dir: Path, branch: str
) -> dict[str, str]:
    env = dict(os.environ)
    for forbidden_key in ("TB_HUMAN_TOKEN", "TB_WRITE_TOKEN", "TB_AGENT_TOKEN"):
        env.pop(forbidden_key, None)
    env.update(
        {
            "TB_ISSUE_NUMBER": str(issue["number"]),
            "TB_ISSUE_TITLE": str(issue.get("title") or ""),
            "TB_ISSUE_URL": str(issue.get("html_url") or ""),
            "TB_ISSUE_SPEC_FILE": str(spec_file),
            "TB_WORKTREE_DIR": str(worktree_dir),
            "TB_BRANCH_NAME": branch,
            "UV_PYTHON_PREFERENCE": env.get("UV_PYTHON_PREFERENCE") or "managed",
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
        }
    )
    return env


def _run_logged_cmd(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_sec: int,
    log_path: Path,
    header: str,
) -> subprocess.CompletedProcess[str]:
    try:
        res = subprocess.run(
            argv,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"\n=== {header} TIMEOUT ({timeout_sec}s) ===\n")
        raise WorkerError(f"{header} timed out after {timeout_sec}s") from exc
    except OSError as exc:
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"\n=== {header} EXEC ERROR: {exc} ===\n")
        raise WorkerError(f"{header} failed to launch: {exc}") from exc

    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"\n=== {header} (rc={res.returncode}) ===\n")
        if res.stdout:
            fh.write(res.stdout.rstrip("\n") + "\n")
        else:
            pass
        if res.stderr:
            fh.write("[stderr]\n" + res.stderr.rstrip("\n") + "\n")
        else:
            pass
    return res


def _build_pr_body(issue: dict[str, Any], guard_report: dict[str, Any] | None) -> str:
    lines = [
        f"Fixes #{issue['number']}",
        "",
        "## Mode B Automated Draft PR",
        "- Opened automatically by `scripts/mode_b_worker.py` in an isolated worktree.",
        "- Passed local preflight (`make check` + `scripts/check_bot_pr_guard.py --force`).",
    ]
    if isinstance(guard_report, dict):
        lines.append(
            f"- Preflight diff budget: {guard_report.get('counted_file_count', '?')} files, "
            f"prod net {guard_report.get('net_added_prod_lines', '?')} LOC, "
            f"test net {guard_report.get('net_added_test_lines', '?')} LOC."
        )
    else:
        pass
    lines.extend(
        [
            "",
            "## Human Review Checklist",
            "- [ ] Verify scope strictly matches the authorized `agent-ok` issue.",
            "- [ ] Confirm all required CI checks are green before marking Ready for Review.",
        ]
    )
    return "\n".join(lines) + "\n"


def run_once(cfg: WorkerConfig, github: Any, *, now_utc: datetime | None = None) -> dict[str, Any]:
    """Execute one Mode B poll/dispatch/preflight/Draft-PR cycle."""
    if not REPO_SLUG_RE.match(cfg.repo_slug.strip()):
        raise WorkerError(f"invalid repo slug: {cfg.repo_slug!r}")
    else:
        pass
    now = _utc_now(now_utc)
    today_utc, ts_iso = now.strftime("%Y-%m-%d"), now.isoformat()
    if is_paused(cfg.state_dir):
        return {"status": "PAUSED", "timestamp": ts_iso, "reason": str(cfg.state_dir / "PAUSE")}
    else:
        pass

    state = load_state(cfg.state_dir, today_utc)
    state["last_run_at"] = ts_iso
    if state["daily_dispatches"] >= cfg.daily_cap:
        state["last_status"] = "DAILY_CAP_REACHED"
        save_state(cfg.state_dir, state)
        return {
            "status": "DAILY_CAP_REACHED",
            "timestamp": ts_iso,
            "utc_date": today_utc,
            "daily_dispatches": state["daily_dispatches"],
            "daily_cap": cfg.daily_cap,
        }
    else:
        pass

    issues = github.list_open_issues(cfg.repo_slug, cfg.required_label)
    open_pulls = github.list_open_pulls(cfg.repo_slug)
    eligible, skipped = filter_eligible_issues(issues, open_pulls, state, cfg, github)
    if not eligible:
        state["last_status"] = "IDLE"
        save_state(cfg.state_dir, state)
        return {"status": "IDLE", "timestamp": ts_iso, "skipped": skipped}
    else:
        pass

    issue = eligible[0]
    num = int(issue["number"])
    branch = f"agent/issue-{num}"
    title = str(issue.get("title") or f"Resolve issue #{num}").strip()
    if cfg.dry_run:
        return {
            "status": "DRY_RUN",
            "timestamp": ts_iso,
            "issue_number": num,
            "branch": branch,
            "title": title,
            "skipped": skipped,
        }
    elif not cfg.runner_cmd.strip():
        raise WorkerError("TB_MODE_B_RUNNER_CMD / --runner-cmd is required when not in --dry-run")
    else:
        pass

    logs_dir = cfg.state_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"issue-{num}-{now.strftime('%Y%m%dT%H%M%SZ')}.log"
    spec_file = logs_dir / f"issue-{num}-input.json"
    spec_payload = {
        "number": num,
        "title": title,
        "body": str(issue.get("body") or ""),
        "html_url": str(issue.get("html_url") or ""),
    }
    spec_file.write_text(json.dumps(spec_payload, indent=2, ensure_ascii=False) + "\n", "utf-8")
    guard_issue_file = logs_dir / f"issue-{num}-guard.json"
    guard_issue_file.write_text(json.dumps({str(num): issue}, indent=2) + "\n", encoding="utf-8")

    worktree_dir = cfg.state_dir / "worktrees" / f"issue-{num}"
    worktree_dir.parent.mkdir(parents=True, exist_ok=True)
    guard_script = cfg.guard_script or (Path(__file__).resolve().parent / "check_bot_pr_guard.py")

    def _fail(reason: str) -> dict[str, Any]:
        cnt = int(state["issue_failures"].get(str(num), 0)) + 1
        state["issue_failures"][str(num)] = cnt
        state["last_status"] = "FAILED"
        state["history"].append(
            {
                "timestamp": ts_iso,
                "issue_number": num,
                "branch": branch,
                "status": "FAILED",
                "reason": reason,
            }
        )
        save_state(cfg.state_dir, state)
        return {
            "status": "FAILED",
            "timestamp": ts_iso,
            "issue_number": num,
            "branch": branch,
            "reason": reason,
            "failure_count": cnt,
            "log_file": str(log_path),
        }

    try:
        base_remote = f"origin/{cfg.base_branch}"
        _git(cfg.repo_dir, "fetch", "--prune", "origin", cfg.base_branch)
        _remove_worktree(cfg.repo_dir, worktree_dir)
        _git(cfg.repo_dir, "worktree", "add", "-B", branch, str(worktree_dir), base_remote)

        env = _sanitized_runner_env(
            issue=issue, spec_file=spec_file, worktree_dir=worktree_dir, branch=branch
        )
        runner_res = _run_logged_cmd(
            shlex.split(cfg.runner_cmd),
            cwd=worktree_dir,
            env=env,
            timeout_sec=cfg.runner_timeout_sec,
            log_path=log_path,
            header="runner",
        )
        if runner_res.returncode != 0:
            return _fail(f"runner_failed_rc_{runner_res.returncode}")
        else:
            pass

        if _git(worktree_dir, "status", "--porcelain").stdout.strip():
            _git(worktree_dir, "add", "-A")
            _git(
                worktree_dir,
                *_git_identity_args(worktree_dir),
                "commit",
                "-m",
                f"feat: resolve issue #{num}",
            )
        else:
            pass
        if int(_git(worktree_dir, "rev-list", "--count", f"{base_remote}..HEAD").stdout) <= 0:
            return _fail("no_changes_produced")
        else:
            pass

        if cfg.check_cmd.strip():
            check_res = _run_logged_cmd(
                shlex.split(cfg.check_cmd),
                cwd=worktree_dir,
                env=env,
                timeout_sec=cfg.runner_timeout_sec,
                log_path=log_path,
                header="check",
            )
            if check_res.returncode != 0:
                return _fail(f"check_failed_rc_{check_res.returncode}")
            else:
                pass
        else:
            pass

        guard_argv = [
            cfg.python_bin,
            str(guard_script),
            "--repo",
            str(worktree_dir),
            "--base",
            base_remote,
            "--head",
            "HEAD",
            "--head-ref",
            branch,
            "--pr-body",
            _build_pr_body(issue, None),
            "--repo-slug",
            cfg.repo_slug,
            "--owner-id",
            str(cfg.owner_id),
            "--required-label",
            cfg.required_label,
            "--issue-json",
            str(guard_issue_file),
            "--force",
        ]
        guard_res = _run_logged_cmd(
            guard_argv,
            cwd=worktree_dir,
            env=env,
            timeout_sec=120,
            log_path=log_path,
            header="bot_pr_guard",
        )
        if guard_res.returncode != 0:
            return _fail("bot_pr_guard_blocked")
        else:
            pass
        try:
            guard_report = json.loads(guard_res.stdout)
        except json.JSONDecodeError:
            guard_report = None

        _git(worktree_dir, "push", "origin", f"HEAD:refs/heads/{branch}")
        pr_payload = github.create_draft_pr(
            cfg.repo_slug,
            title=f"[agent] #{num}: {title}",
            head=branch,
            base=cfg.base_branch,
            body=_build_pr_body(issue, guard_report),
        )
    except WorkerError as exc:
        return _fail(str(exc))
    finally:
        _remove_worktree(cfg.repo_dir, worktree_dir)

    state["daily_dispatches"] = int(state["daily_dispatches"]) + 1
    state["issue_failures"].pop(str(num), None)
    state["last_status"] = "PR_OPENED"
    entry = {
        "timestamp": ts_iso,
        "issue_number": num,
        "branch": branch,
        "status": "PR_OPENED",
        "pr_number": pr_payload.get("number"),
        "pr_url": pr_payload.get("html_url"),
    }
    state["history"].append(entry)
    save_state(cfg.state_dir, state)
    return {**entry, "log_file": str(log_path)}


def sync_open_prs(
    cfg: WorkerConfig, github: Any, *, now_utc: datetime | None = None
) -> dict[str, Any]:
    """Merge latest `origin/<base>` into stale open `agent/issue-*` Draft PRs when clean."""
    if not REPO_SLUG_RE.match(cfg.repo_slug.strip()):
        raise WorkerError(f"invalid repo slug: {cfg.repo_slug!r}")
    else:
        pass
    ts_iso = _utc_now(now_utc).isoformat()
    if is_paused(cfg.state_dir):
        return {"status": "PAUSED", "timestamp": ts_iso, "reason": str(cfg.state_dir / "PAUSE")}
    else:
        pass

    _git(cfg.repo_dir, "fetch", "--prune", "origin")
    base_remote = f"origin/{cfg.base_branch}"
    results: list[dict[str, Any]] = []
    for pr in github.list_open_pulls(cfg.repo_slug):
        base = pr.get("base") if isinstance(pr.get("base"), dict) else {}
        head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
        head_repo = head.get("repo") if isinstance(head.get("repo"), dict) else {}
        head_ref = str(head.get("ref") or "")
        head_slug = str(head_repo.get("full_name") or "").lower()
        pr_num = pr.get("number")
        if (
            pr.get("draft") is not True
            or str(base.get("ref") or "") != cfg.base_branch
            or AGENT_ISSUE_BRANCH_RE.match(head_ref) is None
            or head_slug != cfg.repo_slug.lower()
        ):
            continue
        else:
            pass

        remote_head = f"origin/{head_ref}"
        if _git(cfg.repo_dir, "rev-parse", "--verify", remote_head, check=False).returncode != 0:
            results.append(
                {"pr_number": pr_num, "branch": head_ref, "result": "missing_remote_ref"}
            )
        elif (
            _git(
                cfg.repo_dir, "merge-base", "--is-ancestor", base_remote, remote_head, check=False
            ).returncode
            == 0
        ):
            results.append({"pr_number": pr_num, "branch": head_ref, "result": "up_to_date"})
        elif cfg.dry_run:
            results.append({"pr_number": pr_num, "branch": head_ref, "result": "needs_sync"})
        else:
            wt_dir = cfg.state_dir / "worktrees" / f"sync-pr-{pr_num}"
            wt_dir.parent.mkdir(parents=True, exist_ok=True)
            try:
                _remove_worktree(cfg.repo_dir, wt_dir)
                _git(cfg.repo_dir, "worktree", "add", "--detach", str(wt_dir), remote_head)
                merge_res = _git(
                    wt_dir,
                    *_git_identity_args(wt_dir),
                    "merge",
                    "--no-edit",
                    base_remote,
                    check=False,
                )
                if merge_res.returncode != 0:
                    _git(wt_dir, "merge", "--abort", check=False)
                    results.append(
                        {"pr_number": pr_num, "branch": head_ref, "result": "merge_conflict"}
                    )
                else:
                    _git(wt_dir, "push", "origin", f"HEAD:refs/heads/{head_ref}")
                    results.append({"pr_number": pr_num, "branch": head_ref, "result": "synced"})
            finally:
                _remove_worktree(cfg.repo_dir, wt_dir)
    return {"status": "SYNC_DONE", "timestamp": ts_iso, "results": results}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--once", action="store_true", help="Run a single poll/dispatch cycle")
    p.add_argument(
        "--sync-open-prs", action="store_true", help="Sync stale agent/issue-* Draft PRs"
    )
    p.add_argument("--dry-run", action="store_true", help="Inspect without mutating git or GitHub")
    p.add_argument("--repo-dir", type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument("--state-dir", type=Path, default=None)
    p.add_argument("--repo-slug", default=os.environ.get("TB_MODE_B_REPO_SLUG", ""))
    p.add_argument(
        "--owner-id",
        type=int,
        default=int(os.environ.get("TB_MODE_B_OWNER_ID", str(DEFAULT_OWNER_ID))),
    )
    p.add_argument(
        "--required-label", default=os.environ.get("TB_MODE_B_LABEL", DEFAULT_REQUIRED_LABEL)
    )
    p.add_argument(
        "--daily-cap",
        type=int,
        default=int(os.environ.get("TB_MODE_B_DAILY_CAP", str(DEFAULT_DAILY_CAP))),
    )
    p.add_argument(
        "--max-retries",
        type=int,
        default=int(os.environ.get("TB_MODE_B_MAX_RETRIES", str(DEFAULT_MAX_RETRIES))),
    )
    p.add_argument("--base-branch", default=DEFAULT_BASE_BRANCH)
    p.add_argument("--runner-cmd", default=os.environ.get("TB_MODE_B_RUNNER_CMD", ""))
    p.add_argument("--check-cmd", default=os.environ.get("TB_MODE_B_CHECK_CMD", DEFAULT_CHECK_CMD))
    p.add_argument("--runner-timeout", type=int, default=DEFAULT_RUNNER_TIMEOUT_SEC)
    p.add_argument("--api-base", default=DEFAULT_API_BASE)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        repo_dir = args.repo_dir.resolve()
        env_state = os.environ.get("TB_MODE_B_STATE_DIR", "").strip()
        if args.state_dir is not None:
            state_dir = args.state_dir.resolve()
        elif env_state:
            state_dir = Path(env_state).resolve()
        else:
            state_dir = (repo_dir / ".mode-b-state").resolve()

        cfg = WorkerConfig(
            repo_dir=repo_dir,
            state_dir=state_dir,
            repo_slug=args.repo_slug.strip() or infer_repo_slug(repo_dir),
            owner_id=args.owner_id,
            required_label=args.required_label,
            daily_cap=args.daily_cap,
            max_retries=args.max_retries,
            base_branch=args.base_branch,
            runner_cmd=args.runner_cmd,
            check_cmd=args.check_cmd,
            runner_timeout_sec=args.runner_timeout,
            dry_run=args.dry_run,
        )
        if is_paused(state_dir):
            report = {
                "status": "PAUSED",
                "timestamp": _utc_now().isoformat(),
                "reason": str(state_dir / "PAUSE"),
            }
        else:
            token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
            github = GitHubClient(token, api_base=args.api_base)
            report = sync_open_prs(cfg, github) if args.sync_open_prs else run_once(cfg, github)
    except WorkerError as exc:
        print(f"mode-b-worker: ERROR: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 1 if report.get("status") == "FAILED" else 0


if __name__ == "__main__":
    sys.exit(main())
else:
    pass
