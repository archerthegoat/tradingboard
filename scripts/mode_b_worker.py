#!/usr/bin/env python3
"""Version-controlled 7x24 Mode B Draft PR worker (`scripts/mode_b_worker.py`).

Implements the fail-closed Loop (a) worker contract (`docs/deployment.md §7`,
`docs/GOVERNANCE.md §5.5`) using Python 3.12 stdlib only (zero vendor SDKs, hardcoded
credentials, hostnames, IPs, App IDs, or local paths).

Controls: `PAUSE` circuit breaker -> `fcntl.flock` concurrency lock (`worker.lock`) ->
GitHub App 60-min JWT installation token minting (or fallback `GITHUB_TOKEN`) ->
UTC `DAILY_CAP_REACHED` & per-issue retry cap (`state.json`) -> Owner-ID-only `agent-ok`
polling (paginated issue events) -> `open_pr_exists` idempotency -> isolated `git worktree`
with shared read-only `.venv`/`node_modules` reuse -> secret-stripped runner env
(never exposing `GITHUB_TOKEN`/`GH_TOKEN`/`*_API_KEY`/`TB_*_TOKEN`/`TB_GITHUB_APP_*`) ->
local `make check` + `check_bot_pr_guard.py --force` preflight -> transient `chmod 700`
`GIT_ASKPASS` remote push (with orphan branch `--force-with-lease`) & Draft PR creation ->
bounded CI-failure & Owner-review `--fix-open-prs` auto-fix loop + `--sync-open-prs`.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import errno
import fcntl
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_OWNER_ID = 122831462
DEFAULT_REQUIRED_LABEL = "agent-ok"
PROPOSAL_LABEL = "agent-demand-proposal"
DEMAND_LANE_LABEL = "lane:demand"
LANE_HYGIENE = "hygiene"
LANE_DEMAND = "demand"
LANES: tuple[str, ...] = (LANE_HYGIENE, LANE_DEMAND)
DEFAULT_DAILY_CAP = 2
DEFAULT_LANE_CAP = 1
DEFAULT_MAX_RETRIES = 2
DEFAULT_MAX_FIX_ROUNDS = 2
DEFAULT_BASE_BRANCH = "main"
DEFAULT_CHECK_CMD = "make check"
DEFAULT_RUNNER_TIMEOUT_SEC = 1200
DEFAULT_AUDITOR_TIMEOUT_SEC = 300
DEFAULT_API_BASE = "https://api.github.com"
DEFAULT_MAX_API_PAGES = 10
UNIT_HEALTH_SCHEMA_VERSION = "tb.unit_health/1"

REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REMOTE_SLUG_RE = re.compile(r"github\.com[:/](?P<slug>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$")
AGENT_ISSUE_BRANCH_RE = re.compile(r"^agent/issue-(\d+)(?:[-/].*)?$", re.IGNORECASE)
PR_ISSUE_REF_RE = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)\b", re.IGNORECASE
)
NEXT_LINK_RE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')
CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

FAILED_CHECK_CONCLUSIONS: frozenset[str] = frozenset({"failure", "timed_out", "action_required"})
ACTIVE_CHECK_STATUSES: frozenset[str] = frozenset({"queued", "in_progress"})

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
        "TB_MODE_B_RUNNER_PASS_ENV",
    }
)
HARD_FORBIDDEN_ENV_PREFIXES: tuple[str, ...] = (
    "TB_GITHUB_APP_",
    "GIT_CONFIG_KEY_",
    "GIT_CONFIG_VALUE_",
)
DEFAULT_STRIPPED_ENV_SUFFIXES: tuple[str, ...] = (
    "_API_KEY",
    "_TOKEN",
    "_SECRET",
    "_SECRET_KEY",
    "_PRIVATE_KEY",
)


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
    lane_cap: int = DEFAULT_LANE_CAP
    max_retries: int = DEFAULT_MAX_RETRIES
    max_fix_rounds: int = DEFAULT_MAX_FIX_ROUNDS
    base_branch: str = DEFAULT_BASE_BRANCH
    runner_cmd: str = ""
    auditor_cmd: str = ""
    auditor_timeout_sec: int = DEFAULT_AUDITOR_TIMEOUT_SEC
    check_cmd: str = DEFAULT_CHECK_CMD
    runner_timeout_sec: int = DEFAULT_RUNNER_TIMEOUT_SEC
    dry_run: bool = False
    verify_label_actor: bool = True
    auto_fix_open_prs: bool = False
    trusted_proposal_bot_id: int | None = None
    guard_script: Path | None = None
    python_bin: str = sys.executable


def _utc_now(now_utc: datetime | None = None) -> datetime:
    if now_utc is None:
        return datetime.now(UTC)
    elif now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=UTC)
    else:
        return now_utc.astimezone(UTC)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def build_github_app_jwt(
    app_id: str,
    private_key_file: Path,
    *,
    now_utc: datetime | None = None,
) -> str:
    """Build an RS256 GitHub App JWT using stdlib + system `openssl` CLI."""
    clean_app_id = app_id.strip()
    if not clean_app_id:
        raise WorkerError("TB_GITHUB_APP_ID must not be empty")
    elif not private_key_file.is_file():
        raise WorkerError(f"GitHub App private key file not found: {private_key_file}")
    else:
        pass
    now_ts = int(_utc_now(now_utc).timestamp())
    header_b64 = _b64url(
        json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8")
    )
    payload_b64 = _b64url(
        json.dumps(
            {"iat": now_ts - 60, "exp": now_ts + 540, "iss": clean_app_id},
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    try:
        res = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", str(private_key_file)],
            input=signing_input,
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise WorkerError(f"openssl RS256 signing failed: {exc}") from exc
    if res.returncode != 0 or not res.stdout:
        detail = res.stderr.decode("utf-8", errors="replace").strip()[:200]
        raise WorkerError(f"openssl RS256 signing exited {res.returncode}: {detail}")
    else:
        return f"{header_b64}.{payload_b64}.{_b64url(res.stdout)}"


def mint_github_app_token(
    *,
    app_id: str,
    installation_id: str,
    private_key_file: Path,
    api_base: str = DEFAULT_API_BASE,
    now_utc: datetime | None = None,
    timeout: float = 20.0,
    opener: Any = None,
) -> str:
    """Exchange a short-lived GitHub App JWT for a 60-minute installation access token."""
    clean_inst = installation_id.strip()
    if not clean_inst.isdigit():
        raise WorkerError(f"TB_GITHUB_APP_INSTALLATION_ID must be numeric, got {installation_id!r}")
    else:
        pass
    jwt_token = build_github_app_jwt(app_id, private_key_file, now_utc=now_utc)
    url = f"{api_base.rstrip('/')}/app/installations/{clean_inst}/access_tokens"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "tradingboard-mode-b-worker",
        "Authorization": f"Bearer {jwt_token}",
        "Content-Type": "application/json; charset=utf-8",
    }
    req = urllib.request.Request(url, data=b"{}", headers=headers, method="POST")
    url_open = opener if opener is not None else urllib.request.urlopen
    try:
        with url_open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()[:240]
        raise WorkerError(f"GitHub App token mint HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, UnicodeDecodeError) as exc:
        raise WorkerError(f"GitHub App token mint failed: {exc}") from exc
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise WorkerError(f"invalid JSON from GitHub App token mint: {exc}") from exc
    tok = parsed.get("token") if isinstance(parsed, dict) else None
    if not isinstance(tok, str) or not tok.strip():
        raise WorkerError("GitHub App token mint response missing non-empty 'token'")
    else:
        return tok.strip()


def resolve_github_token(
    *,
    api_base: str = DEFAULT_API_BASE,
    env: Mapping[str, str] | None = None,
    now_utc: datetime | None = None,
    opener: Any = None,
) -> str:
    """Mint a GitHub App installation token when configured, else fall back to GITHUB_TOKEN."""
    source = env if env is not None else os.environ
    app_id = (source.get("TB_GITHUB_APP_ID") or "").strip()
    inst_id = (source.get("TB_GITHUB_APP_INSTALLATION_ID") or "").strip()
    key_file = (source.get("TB_GITHUB_APP_PRIVATE_KEY_FILE") or "").strip()
    if app_id or inst_id or key_file:
        if not (app_id and inst_id and key_file):
            raise WorkerError(
                "incomplete GitHub App config: set all of TB_GITHUB_APP_ID, "
                "TB_GITHUB_APP_INSTALLATION_ID, and TB_GITHUB_APP_PRIVATE_KEY_FILE"
            )
        else:
            return mint_github_app_token(
                app_id=app_id,
                installation_id=inst_id,
                private_key_file=Path(key_file),
                api_base=api_base,
                now_utc=now_utc,
                opener=opener,
            )
    else:
        return (source.get("GITHUB_TOKEN") or source.get("GH_TOKEN") or "").strip()


def _parse_next_link(link_header: str) -> str | None:
    if not link_header:
        return None
    else:
        match = NEXT_LINK_RE.search(link_header)
        return match.group(1) if match is not None else None


class GitHubClient:
    """Minimal stdlib GitHub REST client authenticated via externally minted or App token."""

    def __init__(
        self,
        token: str,
        *,
        api_base: str = DEFAULT_API_BASE,
        timeout: float = 20.0,
        opener: Any = None,
    ) -> None:
        if not token or not token.strip():
            raise WorkerError(
                "GITHUB_TOKEN (or GH_TOKEN / TB_GITHUB_APP_*) is required for GitHub API calls"
            )
        else:
            pass
        self._token = token.strip()
        self._api_base = api_base.rstrip("/")
        self._timeout = timeout
        self._opener = opener if opener is not None else urllib.request.urlopen

    @property
    def token(self) -> str:
        return self._token

    def _request_with_headers(
        self, method: str, path_or_url: str, payload: dict[str, Any] | None = None
    ) -> tuple[Any, dict[str, str]]:
        if path_or_url.startswith(("http://", "https://")):
            if not path_or_url.startswith(f"{self._api_base}/"):
                raise WorkerError(f"refusing off-origin GitHub API redirect URL: {path_or_url!r}")
            else:
                url = path_or_url
        else:
            url = f"{self._api_base}{path_or_url}"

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
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener(req, timeout=self._timeout) as resp:
                raw = resp.read().decode("utf-8")
                resp_headers = (
                    {str(k).lower(): str(v) for k, v in resp.headers.items()}
                    if getattr(resp, "headers", None) is not None
                    else {}
                )
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace").strip()[:240]
            raise WorkerError(
                f"GitHub API {method} {path_or_url} HTTP {exc.code}: {detail}"
            ) from exc
        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
            UnicodeDecodeError,
        ) as exc:
            raise WorkerError(f"GitHub API {method} {path_or_url} failed: {exc}") from exc
        try:
            return json.loads(raw), resp_headers
        except json.JSONDecodeError as exc:
            raise WorkerError(
                f"invalid JSON from GitHub API {method} {path_or_url}: {exc}"
            ) from exc

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        parsed, _ = self._request_with_headers(method, path, payload)
        return parsed

    def _request_paginated_list(
        self,
        path: str,
        label: str,
        *,
        max_pages: int = DEFAULT_MAX_API_PAGES,
        fail_on_truncate: bool = False,
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        next_target: str | None = path
        page_count = 0
        while next_target is not None and page_count < max_pages:
            res, resp_headers = self._request_with_headers("GET", next_target)
            if not isinstance(res, list):
                raise WorkerError(f"unexpected non-list response from GitHub {label} API")
            else:
                items.extend(item for item in res if isinstance(item, dict))
            next_target = _parse_next_link(resp_headers.get("link", ""))
            page_count += 1
        if fail_on_truncate and next_target is not None:
            raise WorkerError(
                f"GitHub {label} API pagination truncated after {max_pages} pages (fail-closed)"
            )
        else:
            pass
        return items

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
        return self._request_paginated_list(f"/repos/{repo_slug}/issues?{q}", "issues")

    def get_issue(self, repo_slug: str, issue_number: int) -> dict[str, Any]:
        res = self._request("GET", f"/repos/{repo_slug}/issues/{issue_number}")
        if not isinstance(res, dict):
            raise WorkerError(f"unexpected non-object response for issue #{issue_number}")
        else:
            return res

    def list_issue_events(self, repo_slug: str, issue_number: int) -> list[dict[str, Any]]:
        return self._request_paginated_list(
            f"/repos/{repo_slug}/issues/{issue_number}/events?per_page=100",
            f"issue #{issue_number} events",
            fail_on_truncate=True,
        )

    def list_open_pulls(self, repo_slug: str) -> list[dict[str, Any]]:
        return self._request_paginated_list(
            f"/repos/{repo_slug}/pulls?state=open&per_page=100", "pulls"
        )

    def list_commit_check_runs(self, repo_slug: str, sha: str) -> list[dict[str, Any]]:
        res = self._request("GET", f"/repos/{repo_slug}/commits/{sha}/check-runs?per_page=100")
        if isinstance(res, dict) and isinstance(res.get("check_runs"), list):
            return [item for item in res["check_runs"] if isinstance(item, dict)]
        else:
            raise WorkerError(f"unexpected check-runs payload for commit {sha}")

    def list_pr_review_comments(self, repo_slug: str, pr_number: int) -> list[dict[str, Any]]:
        return self._request_paginated_list(
            f"/repos/{repo_slug}/pulls/{pr_number}/comments?per_page=100",
            f"PR #{pr_number} comments",
        )

    def list_pr_reviews(self, repo_slug: str, pr_number: int) -> list[dict[str, Any]]:
        return self._request_paginated_list(
            f"/repos/{repo_slug}/pulls/{pr_number}/reviews?per_page=100",
            f"PR #{pr_number} reviews",
        )

    def create_draft_pr(
        self, repo_slug: str, *, title: str, head: str, base: str, body: str
    ) -> dict[str, Any]:
        res = self._request(
            "POST",
            f"/repos/{repo_slug}/pulls",
            payload={
                "title": title,
                "head": head,
                "base": base,
                "body": body,
                "draft": True,
            },
        )
        if not isinstance(res, dict):
            raise WorkerError("unexpected non-object response when opening Draft PR")
        else:
            return res

    def create_issue_comment(self, repo_slug: str, number: int, body: str) -> dict[str, Any]:
        res = self._request(
            "POST",
            f"/repos/{repo_slug}/issues/{number}/comments",
            payload={"body": body},
        )
        if not isinstance(res, dict):
            raise WorkerError(f"unexpected non-object response commenting on #{number}")
        else:
            return res


def _is_valid_owner_id(value: Any, owner_id: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value == owner_id


def _parse_optional_bot_id(raw: str | int | None) -> int | None:
    if raw is None:
        return None
    elif isinstance(raw, bool):
        raise WorkerError(f"invalid TB_TRUSTED_PROPOSAL_BOT_ID: {raw!r}")
    elif isinstance(raw, int):
        if raw > 0:
            return raw
        else:
            raise WorkerError(f"TB_TRUSTED_PROPOSAL_BOT_ID must be positive, got {raw!r}")
    else:
        text = raw.strip()
        if not text:
            return None
        elif not text.isdigit() or int(text) <= 0:
            raise WorkerError(f"invalid TB_TRUSTED_PROPOSAL_BOT_ID: {raw!r}")
        else:
            return int(text)


def _empty_lane_dispatches() -> dict[str, int]:
    return {LANE_HYGIENE: 0, LANE_DEMAND: 0}


def _normalize_lane_dispatches(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return _empty_lane_dispatches()
    else:
        return {lane: int(raw.get(lane) or 0) for lane in LANES}


def _sanitize_error_detail(text: str, token: str) -> str:
    clean = token.strip()
    if clean:
        return text.replace(clean, "***")
    else:
        return text


@contextlib.contextmanager
def _git_askpass_env(token: str) -> Iterator[dict[str, str] | None]:
    """Yield a transient git env with a `chmod 700` `GIT_ASKPASS` helper deleted on exit."""
    clean_token = token.strip()
    if not clean_token:
        yield None
        return
    else:
        pass
    fd, raw_path = tempfile.mkstemp(prefix="tb-git-askpass-", suffix=".sh")
    script_path = Path(raw_path)
    try:
        os.fchmod(fd, 0o700)
        script_body = (
            "#!/bin/sh\n"
            'case "$1" in\n'
            "  *[Uu]sername*) printf '%s\\n' 'x-access-token' ;;\n"
            "  *) printf '%s\\n' \"$TB_GIT_ASKPASS_TOKEN\" ;;\n"
            "esac\n"
        )
        os.write(fd, script_body.encode("ascii"))
    finally:
        os.close(fd)
    env = dict(os.environ)
    env["GIT_ASKPASS"] = str(script_path)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["TB_GIT_ASKPASS_TOKEN"] = clean_token
    try:
        yield env
    finally:
        script_path.unlink(missing_ok=True)


def _git(
    repo: Path,
    *args: str,
    check: bool = True,
    env: dict[str, str] | None = None,
    redact_token: str = "",
) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if check and res.returncode != 0:
        detail = _sanitize_error_detail((res.stderr or res.stdout).strip(), redact_token)
        raise WorkerError(f"git {' '.join(args)} failed: {detail}")
    else:
        return res


def _git_remote(
    repo: Path, token: str, *args: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run remote git operations (`fetch`/`push`/`ls-remote`) with transient `GIT_ASKPASS`."""
    with _git_askpass_env(token) as askpass_env:
        prefix = ("-c", "credential.helper=") if askpass_env is not None else ()
        return _git(
            repo,
            *prefix,
            *args,
            check=check,
            env=askpass_env,
            redact_token=token,
        )


def _github_token_of(github: Any) -> str:
    raw = getattr(github, "token", "")
    return raw.strip() if isinstance(raw, str) else ""


def _push_agent_branch_for_new_pr(worktree_dir: Path, branch: str, token: str) -> None:
    """Push `agent/issue-<N>` cleanly, using `--force-with-lease` if an orphan branch exists."""
    if AGENT_ISSUE_BRANCH_RE.match(branch) is None:
        raise WorkerError(f"refusing to push non-agent branch {branch!r}")
    else:
        pass
    ls_res = _git_remote(
        worktree_dir,
        token,
        "ls-remote",
        "--heads",
        "origin",
        f"refs/heads/{branch}",
        check=False,
    )
    orphan_oid = ""
    if ls_res.returncode == 0:
        for line in ls_res.stdout.splitlines():
            parts = line.split("\t", 1)
            if len(parts) == 2 and parts[1].strip() == f"refs/heads/{branch}":
                orphan_oid = parts[0].strip()
                break
            else:
                pass
    else:
        pass

    if orphan_oid:
        _git_remote(
            worktree_dir,
            token,
            "push",
            f"--force-with-lease=refs/heads/{branch}:{orphan_oid}",
            "origin",
            f"HEAD:refs/heads/{branch}",
        )
    else:
        _git_remote(worktree_dir, token, "push", "origin", f"HEAD:refs/heads/{branch}")


def infer_repo_slug(repo_dir: Path) -> str:
    res = _git(repo_dir, "remote", "get-url", "origin", check=False)
    match = REMOTE_SLUG_RE.search(res.stdout.strip()) if res.returncode == 0 else None
    return match.group("slug") if match is not None else ""


def is_paused(state_dir: Path) -> bool:
    return (state_dir / "PAUSE").exists()


@contextlib.contextmanager
def _acquire_state_lock(state_dir: Path) -> Iterator[bool]:
    """Acquire non-blocking exclusive `fcntl.flock` on `<state_dir>/worker.lock`."""
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / "worker.lock"
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    locked = False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                locked = False
            else:
                raise WorkerError(f"failed to acquire state lock {lock_path}: {exc}") from exc
        yield locked
    finally:
        if locked:
            fcntl.flock(fd, fcntl.LOCK_UN)
        else:
            pass
        os.close(fd)


def load_state(state_dir: Path, today_utc: str) -> dict[str, Any]:
    state_path = state_dir / "state.json"
    if not state_path.exists():
        return {
            "utc_date": today_utc,
            "daily_dispatches": 0,
            "lane_dispatches": _empty_lane_dispatches(),
            "issue_failures": {},
            "pr_fix_state": {},
            "sync_conflict_notified": {},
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
        "lane_dispatches": _normalize_lane_dispatches(raw.get("lane_dispatches")),
        "issue_failures": dict(raw.get("issue_failures") or {}),
        "pr_fix_state": dict(raw.get("pr_fix_state") or {}),
        "sync_conflict_notified": dict(raw.get("sync_conflict_notified") or {}),
        "last_run_at": raw.get("last_run_at"),
        "last_status": str(raw.get("last_status") or "INIT"),
        "history": list(raw.get("history") or []),
    }
    if state["utc_date"] != today_utc:
        state["utc_date"] = today_utc
        state["daily_dispatches"] = 0
        state["lane_dispatches"] = _empty_lane_dispatches()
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
    """Return True iff the MOST recent labeled/unlabeled event is `labeled` by `owner_id`."""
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
        if lbl_name == required_label:
            latest_event_type = str(ev_type)
            actor = event.get("actor")
            latest_actor_id = actor.get("id") if isinstance(actor, dict) else None
        else:
            pass
    return latest_event_type == "labeled" and _is_valid_owner_id(latest_actor_id, owner_id)


def _issue_label_names(issue: dict[str, Any]) -> set[str]:
    labels_raw = issue.get("labels")
    if isinstance(labels_raw, list):
        return {
            lbl["name"]
            for lbl in labels_raw
            if isinstance(lbl, dict) and isinstance(lbl.get("name"), str)
        }
    else:
        return set()


def _issue_lane(issue: dict[str, Any]) -> str:
    return LANE_DEMAND if DEMAND_LANE_LABEL in _issue_label_names(issue) else LANE_HYGIENE


def _authorize_issue(
    issue: dict[str, Any], cfg: WorkerConfig, github: Any
) -> tuple[bool, str, list[dict[str, Any]] | None]:
    """Enforce Owner-only or Mode 2B (trusted bot + proposal label + Owner agent-ok event)."""
    num = int(issue["number"])
    user = issue.get("user")
    author_id = user.get("id") if isinstance(user, dict) else None
    label_names = _issue_label_names(issue)
    trusted_bot_id = _parse_optional_bot_id(cfg.trusted_proposal_bot_id)
    is_owner = _is_valid_owner_id(author_id, cfg.owner_id)
    is_trusted_bot = trusted_bot_id is not None and _is_valid_owner_id(author_id, trusted_bot_id)

    if is_owner:
        if cfg.required_label not in label_names:
            return False, "missing_required_label", None
        elif cfg.verify_label_actor:
            events = github.list_issue_events(cfg.repo_slug, num)
            if not _label_applied_by_owner(
                events, required_label=cfg.required_label, owner_id=cfg.owner_id
            ):
                return False, "label_actor_not_owner", events
            else:
                return True, "ok", events
        else:
            return True, "ok", None
    elif is_trusted_bot:
        if PROPOSAL_LABEL not in label_names:
            return False, "missing_proposal_label", None
        elif cfg.required_label not in label_names:
            return False, "missing_required_label", None
        else:
            events = github.list_issue_events(cfg.repo_slug, num)
            if not _label_applied_by_owner(
                events, required_label=cfg.required_label, owner_id=cfg.owner_id
            ):
                return False, "label_actor_not_owner", events
            else:
                return True, "ok", events
    else:
        return False, "author_not_owner", None


def filter_eligible_issues(
    issues: list[dict[str, Any]],
    open_pulls: list[dict[str, Any]],
    state: dict[str, Any],
    cfg: WorkerConfig,
    github: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return `(eligible_issues, skipped)` enforcing Mode 2B, lane caps, retry & PR guards."""
    claimed = _open_pr_issue_numbers(open_pulls)
    failures = state.get("issue_failures") if isinstance(state.get("issue_failures"), dict) else {}
    lane_dispatches = _normalize_lane_dispatches(state.get("lane_dispatches"))
    eligible: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for issue in sorted(issues, key=lambda item: int(item.get("number") or 0)):
        num = issue.get("number")
        if isinstance(num, bool) or not isinstance(num, int) or num <= 0:
            skipped.append({"issue_number": num, "reason": "invalid_issue_number"})
            continue
        elif "pull_request" in issue:
            skipped.append({"issue_number": num, "reason": "not_an_issue"})
            continue
        elif issue.get("state") != "open":
            skipped.append({"issue_number": num, "reason": "not_open"})
            continue
        else:
            pass
        auth_ok, auth_reason, _ = _authorize_issue(issue, cfg, github)
        lane = _issue_lane(issue)
        if not auth_ok:
            skipped.append({"issue_number": num, "reason": auth_reason})
        elif int(failures.get(str(num), 0)) >= cfg.max_retries:
            skipped.append({"issue_number": num, "reason": "retry_cap_reached"})
        elif num in claimed:
            skipped.append({"issue_number": num, "reason": "open_pr_exists"})
        elif lane_dispatches.get(lane, 0) >= cfg.lane_cap:
            skipped.append({"issue_number": num, "reason": "lane_cap_reached", "lane": lane})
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


def _wire_worktree_deps(repo_dir: Path, worktree_dir: Path) -> tuple[list[Path], dict[str, str]]:
    """Reuse main-repo `frontend/node_modules` and `backend/.venv` in a fresh worktree."""
    linked: list[Path] = []
    dep_env: dict[str, str] = {}

    main_nm = repo_dir / "frontend" / "node_modules"
    wt_fe = worktree_dir / "frontend"
    if main_nm.is_dir() and wt_fe.is_dir():
        wt_nm = wt_fe / "node_modules"
        if not wt_nm.exists() and not wt_nm.is_symlink():
            os.symlink(main_nm.resolve(), wt_nm)
            linked.append(wt_nm)
        else:
            pass
    else:
        pass

    main_venv = repo_dir / "backend" / ".venv"
    if main_venv.is_dir():
        resolved_venv = main_venv.resolve()
        dep_env["UV_PROJECT_ENVIRONMENT"] = str(resolved_venv)
        dep_env["UV_NO_SYNC"] = "1"
        wt_be = worktree_dir / "backend"
        if wt_be.is_dir():
            wt_venv = wt_be / ".venv"
            if not wt_venv.exists() and not wt_venv.is_symlink():
                os.symlink(resolved_venv, wt_venv)
                linked.append(wt_venv)
            else:
                pass
        else:
            pass
    else:
        pass
    return linked, dep_env


def _unlink_worktree_deps(linked_paths: list[Path]) -> None:
    """Remove only symlinks created by `_wire_worktree_deps` (never touching targets)."""
    for link_path in linked_paths:
        if link_path.is_symlink():
            link_path.unlink()
        else:
            pass
    linked_paths.clear()


def _remove_worktree(repo_dir: Path, worktree_dir: Path) -> None:
    for rel in (("frontend", "node_modules"), ("backend", ".venv")):
        candidate = worktree_dir.joinpath(*rel)
        if candidate.is_symlink():
            candidate.unlink()
        else:
            pass
    if worktree_dir.exists():
        _git(repo_dir, "worktree", "remove", "--force", str(worktree_dir), check=False)
    else:
        pass
    _git(repo_dir, "worktree", "prune", check=False)


def _is_forbidden_runner_env_key(key: str, *, pass_allowlist: set[str]) -> bool:
    upper = key.upper()
    if upper in HARD_FORBIDDEN_ENV_KEYS or any(
        upper.startswith(prefix) for prefix in HARD_FORBIDDEN_ENV_PREFIXES
    ):
        return True
    elif upper in pass_allowlist:
        return False
    else:
        return (
            any(upper.endswith(suffix) for suffix in DEFAULT_STRIPPED_ENV_SUFFIXES)
            or "PRIVATE_KEY" in upper
        )


def _sanitized_runner_env(
    *,
    issue: dict[str, Any],
    spec_file: Path,
    worktree_dir: Path,
    branch: str,
    extra_env: Mapping[str, str] | None = None,
    feedback_file: Path | None = None,
    fix_round: int | None = None,
    source_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    raw_env = source_env if source_env is not None else os.environ
    pass_raw = str(raw_env.get("TB_MODE_B_RUNNER_PASS_ENV") or "")
    pass_allowlist = {tok.strip().upper() for tok in pass_raw.split(",") if tok.strip()}
    env: dict[str, str] = {}
    for key, val in raw_env.items():
        if _is_forbidden_runner_env_key(key, pass_allowlist=pass_allowlist):
            continue
        else:
            env[key] = val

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
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    if feedback_file is not None:
        env["TB_REVIEW_FEEDBACK_FILE"] = str(feedback_file)
    else:
        env.pop("TB_REVIEW_FEEDBACK_FILE", None)
    if fix_round is not None:
        env["TB_FIX_ROUND"] = str(fix_round)
    else:
        env.pop("TB_FIX_ROUND", None)
    if extra_env:
        env.update(extra_env)
    else:
        pass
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


def _build_pr_body(
    issue: dict[str, Any],
    guard_report: dict[str, Any] | None,
    *,
    check_cmd: str = DEFAULT_CHECK_CMD,
) -> str:
    clean_check = check_cmd.strip()
    if clean_check:
        preflight_line = (
            f"- Passed local preflight (`{clean_check}` + `scripts/check_bot_pr_guard.py --force`)."
        )
    else:
        preflight_line = (
            "- Passed local preflight (`scripts/check_bot_pr_guard.py --force`; "
            "local check command omitted)."
        )
    lines = [
        f"Fixes #{issue['number']}",
        "",
        "## Mode B Automated Draft PR",
        "- Opened automatically by `scripts/mode_b_worker.py` in an isolated worktree.",
        preflight_line,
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


def _post_comment_best_effort(github: Any, repo_slug: str, number: int, body: str) -> bool:
    fn = getattr(github, "create_issue_comment", None)
    if not callable(fn):
        return False
    else:
        pass
    try:
        fn(repo_slug, number, body)
        return True
    except WorkerError:
        return False


def _sanitize_feedback_text(text: str, *, max_len: int = 1200) -> str:
    cleaned = CONTROL_CHAR_RE.sub("", text or "")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if len(cleaned) > max_len:
        return cleaned[:max_len].rstrip() + "..."
    else:
        return cleaned


def _collect_pr_actionable_feedback(
    *,
    cfg: WorkerConfig,
    github: Any,
    pr_num: int,
    head_sha: str,
    pr_record: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Inspect CI check-runs and Owner-only review feedback for an open Draft PR."""
    check_runs_fn = getattr(github, "list_commit_check_runs", None)
    comments_fn = getattr(github, "list_pr_review_comments", None)
    reviews_fn = getattr(github, "list_pr_reviews", None)

    check_runs = check_runs_fn(cfg.repo_slug, head_sha) if callable(check_runs_fn) else []
    raw_comments = comments_fn(cfg.repo_slug, pr_num) if callable(comments_fn) else []
    raw_reviews = reviews_fn(cfg.repo_slug, pr_num) if callable(reviews_fn) else []

    seen_comment_ids = {int(x) for x in pr_record.get("seen_comment_ids") or [] if str(x).isdigit()}
    seen_review_ids = {int(x) for x in pr_record.get("seen_review_ids") or [] if str(x).isdigit()}

    new_owner_comments: list[dict[str, Any]] = []
    for item in raw_comments:
        user = item.get("user")
        uid = user.get("id") if isinstance(user, dict) else None
        cid = item.get("id")
        body = _sanitize_feedback_text(str(item.get("body") or ""))
        if (
            _is_valid_owner_id(uid, cfg.owner_id)
            and isinstance(cid, int)
            and not isinstance(cid, bool)
            and cid not in seen_comment_ids
            and body
        ):
            new_owner_comments.append(
                {
                    "id": cid,
                    "path": str(item.get("path") or ""),
                    "line": item.get("line") or item.get("original_line"),
                    "body": body,
                }
            )
        else:
            pass

    new_owner_reviews: list[dict[str, Any]] = []
    for item in raw_reviews:
        user = item.get("user")
        uid = user.get("id") if isinstance(user, dict) else None
        rid = item.get("id")
        rstate = str(item.get("state") or "").upper()
        body = _sanitize_feedback_text(str(item.get("body") or ""))
        actionable_state = rstate == "CHANGES_REQUESTED" or (
            rstate not in {"APPROVED", "DISMISSED"} and bool(body)
        )
        if (
            _is_valid_owner_id(uid, cfg.owner_id)
            and isinstance(rid, int)
            and not isinstance(rid, bool)
            and rid not in seen_review_ids
            and actionable_state
        ):
            new_owner_reviews.append({"id": rid, "state": rstate, "body": body})
        else:
            pass

    ci_in_progress = any(
        str(cr.get("status") or "").lower() in ACTIVE_CHECK_STATUSES for cr in check_runs
    )
    failed_checks: list[dict[str, Any]] = []
    if str(pr_record.get("last_ci_head_sha") or "") != head_sha:
        for cr in check_runs:
            cstatus = str(cr.get("status") or "").lower()
            conclusion = str(cr.get("conclusion") or "").lower()
            if cstatus == "completed" and conclusion in FAILED_CHECK_CONCLUSIONS:
                output = cr.get("output") if isinstance(cr.get("output"), dict) else {}
                failed_checks.append(
                    {
                        "name": _sanitize_feedback_text(str(cr.get("name") or ""), max_len=120),
                        "conclusion": conclusion,
                        "title": _sanitize_feedback_text(
                            str(output.get("title") or ""), max_len=200
                        ),
                        "summary": _sanitize_feedback_text(
                            str(output.get("summary") or ""), max_len=1000
                        ),
                    }
                )
            else:
                pass
    else:
        pass

    payload = {
        "pr_number": pr_num,
        "head_sha": head_sha,
        "failed_checks": failed_checks,
        "owner_review_comments": new_owner_comments,
        "owner_reviews": new_owner_reviews,
    }
    if ci_in_progress and not new_owner_comments and not new_owner_reviews:
        return "ci_in_progress", payload
    elif failed_checks or new_owner_comments or new_owner_reviews:
        return "actionable", payload
    else:
        return "no_actionable_feedback", payload


def _sanitized_auditor_env(
    source_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Strip ALL tokens, API keys, and credentials before invoking the blind auditor CLI."""
    raw_env = source_env if source_env is not None else os.environ
    env: dict[str, str] = {}
    for key, val in raw_env.items():
        if _is_forbidden_runner_env_key(key, pass_allowlist=set()):
            continue
        else:
            env[key] = val
    env.update(
        {
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    return env


def _run_blind_auditor(
    *,
    cfg: WorkerConfig,
    worktree_dir: Path,
    base_remote: str,
    branch: str,
    issue: dict[str, Any],
    guard_report: dict[str, Any] | None,
    logs_dir: Path,
    log_path: Path,
    secret_token: str = "",
) -> str | None:
    """Run optional secret-stripped read-only blind 4D auditor hook on diff + guard report."""
    clean_cmd = cfg.auditor_cmd.strip()
    if not clean_cmd:
        return None
    else:
        pass
    num = int(issue["number"])
    diff_res = _git(worktree_dir, "diff", f"{base_remote}..HEAD", check=False)
    diff_text = diff_res.stdout if diff_res.returncode == 0 else ""
    diff_file = logs_dir / f"issue-{num}-audit-diff.patch"
    diff_file.write_text(diff_text, encoding="utf-8")
    guard_file = logs_dir / f"issue-{num}-audit-guard.json"
    guard_file.write_text(
        json.dumps(guard_report or {}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    prompt = (
        "Provide a concise read-only 4D blind audit scorecard (Correctness, Scope/Bounds, "
        "Security/Privacy, Tests) for this Draft PR diff and check_bot_pr_guard report.\n\n"
        f"Guard report:\n{json.dumps(guard_report or {}, indent=2, ensure_ascii=False)}\n\n"
        f"Git diff ({base_remote}..HEAD):\n{diff_text[:20000]}\n"
    )
    audit_env = _sanitized_auditor_env()
    audit_env.update(
        {
            "TB_ISSUE_NUMBER": str(num),
            "TB_BRANCH_NAME": branch,
            "TB_AUDIT_DIFF_FILE": str(diff_file),
            "TB_AUDIT_GUARD_FILE": str(guard_file),
        }
    )
    try:
        res = subprocess.run(
            shlex.split(clean_cmd),
            input=prompt,
            cwd=str(logs_dir),
            env=audit_env,
            capture_output=True,
            text=True,
            timeout=cfg.auditor_timeout_sec,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"\n=== blind_auditor ERROR: {exc} ===\n")
        return (
            "## Pre-PR Blind 4D Audit Scorecard (Advisory — Draft PR)\n\n"
            f"- Hook unavailable (`{type(exc).__name__}`). Human review required before merge.\n"
        )
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"\n=== blind_auditor (rc={res.returncode}) ===\n")
        if res.stdout:
            fh.write(res.stdout.rstrip("\n") + "\n")
        else:
            pass
    if res.returncode != 0:
        return (
            "## Pre-PR Blind 4D Audit Scorecard (Advisory — Draft PR)\n\n"
            f"- Hook exited with code `{res.returncode}`. Human review required before merge.\n"
        )
    else:
        body = _sanitize_error_detail(res.stdout or "", secret_token)
        body = _sanitize_feedback_text(body, max_len=6000)
        if not body:
            body = "_Auditor returned empty output._"
        else:
            pass
        return f"## Pre-PR Blind 4D Audit Scorecard (Advisory — Draft PR)\n\n{body}\n"


def _verify_linked_issue_for_fix(
    cfg: WorkerConfig, github: Any, issue_num: int
) -> dict[str, Any] | None:
    get_issue_fn = getattr(github, "get_issue", None)
    if callable(get_issue_fn):
        issue = get_issue_fn(cfg.repo_slug, issue_num)
    else:
        issues = github.list_open_issues(cfg.repo_slug, cfg.required_label)
        issue = next((it for it in issues if it.get("number") == issue_num), None)
    if not isinstance(issue, dict):
        return None
    else:
        pass
    auth_ok, _, _ = _authorize_issue(issue, cfg, github)
    return issue if auth_ok else None


def _write_guard_issue_fixture(
    guard_issue_file: Path, issue: dict[str, Any], cfg: WorkerConfig, github: Any
) -> None:
    num = int(issue["number"])
    payload = dict(issue)
    user = issue.get("user")
    author_id = user.get("id") if isinstance(user, dict) else None
    trusted_bot_id = _parse_optional_bot_id(cfg.trusted_proposal_bot_id)
    if trusted_bot_id is not None and _is_valid_owner_id(author_id, trusted_bot_id):
        payload["events"] = github.list_issue_events(cfg.repo_slug, num)
    else:
        pass
    guard_issue_file.write_text(json.dumps({str(num): payload}, indent=2) + "\n", encoding="utf-8")


def _run_preflight_guard(
    *,
    cfg: WorkerConfig,
    worktree_dir: Path,
    base_remote: str,
    branch: str,
    pr_body: str,
    guard_issue_file: Path,
    env: dict[str, str],
    log_path: Path,
) -> tuple[bool, dict[str, Any] | None]:
    guard_script = cfg.guard_script or (cfg.repo_dir / "scripts" / "check_bot_pr_guard.py")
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
        pr_body,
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
    trusted_bot_id = _parse_optional_bot_id(cfg.trusted_proposal_bot_id)
    if trusted_bot_id is not None:
        guard_argv.extend(["--trusted-proposal-bot-id", str(trusted_bot_id)])
    else:
        pass
    guard_res = _run_logged_cmd(
        guard_argv,
        cwd=worktree_dir,
        env=env,
        timeout_sec=120,
        log_path=log_path,
        header="bot_pr_guard",
    )
    if guard_res.returncode != 0:
        return False, None
    else:
        pass
    try:
        guard_report = json.loads(guard_res.stdout)
    except json.JSONDecodeError:
        guard_report = None
    return True, guard_report if isinstance(guard_report, dict) else None


def _execute_single_pr_fix(
    *,
    cfg: WorkerConfig,
    github: Any,
    now: datetime,
    ts_iso: str,
    state: dict[str, Any],
    pr_fix_state: dict[str, Any],
    pr_num: int,
    pr: dict[str, Any],
    head_ref: str,
    head_sha: str,
    issue_num: int,
    issue: dict[str, Any],
    pr_record: dict[str, Any],
    next_round: int,
    feedback: dict[str, Any],
    token: str,
) -> dict[str, Any]:
    pr_key = str(pr_num)
    seen_cids = sorted(
        {
            *(int(x) for x in pr_record.get("seen_comment_ids") or [] if str(x).isdigit()),
            *(int(c["id"]) for c in feedback["owner_review_comments"]),
        }
    )
    seen_rids = sorted(
        {
            *(int(x) for x in pr_record.get("seen_review_ids") or [] if str(x).isdigit()),
            *(int(r["id"]) for r in feedback["owner_reviews"]),
        }
    )
    ci_head_sha = (
        head_sha if feedback["failed_checks"] else str(pr_record.get("last_ci_head_sha") or "")
    )

    logs_dir = cfg.state_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"pr-{pr_num}-fix-r{next_round}-{now.strftime('%Y%m%dT%H%M%SZ')}.log"
    spec_file = logs_dir / f"pr-{pr_num}-issue-{issue_num}-input.json"
    spec_file.write_text(
        json.dumps(
            {
                "number": issue_num,
                "title": str(issue.get("title") or f"Resolve issue #{issue_num}"),
                "body": str(issue.get("body") or ""),
                "html_url": str(issue.get("html_url") or ""),
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    feedback_file = logs_dir / f"pr-{pr_num}-feedback-r{next_round}.json"
    feedback_file.write_text(
        json.dumps(feedback, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    guard_issue_file = logs_dir / f"pr-{pr_num}-guard.json"
    _write_guard_issue_fixture(guard_issue_file, issue, cfg, github)

    wt_dir = cfg.state_dir / "worktrees" / f"fix-pr-{pr_num}"
    wt_dir.parent.mkdir(parents=True, exist_ok=True)
    linked_deps: list[Path] = []
    base_remote = f"origin/{cfg.base_branch}"
    remote_head = f"origin/{head_ref}"

    def _record_fix_failure(reason: str) -> dict[str, Any]:
        pr_fix_state[pr_key] = {
            "rounds": next_round,
            "last_head_sha": head_sha,
            "last_ci_head_sha": ci_head_sha,
            "seen_comment_ids": seen_cids,
            "seen_review_ids": seen_rids,
            "last_status": "FIX_FAILED",
            "last_reason": reason,
        }
        state["last_run_at"] = ts_iso
        state["last_status"] = "FIX_FAILED"
        state["history"].append(
            {
                "timestamp": ts_iso,
                "pr_number": pr_num,
                "issue_number": issue_num,
                "branch": head_ref,
                "round": next_round,
                "status": "FIX_FAILED",
                "reason": reason,
            }
        )
        save_state(cfg.state_dir, state)
        _post_comment_best_effort(
            github,
            cfg.repo_slug,
            pr_num,
            f"Mode B auto-fix round {next_round}/{cfg.max_fix_rounds} stopped (`{reason}`). "
            "Human review required.",
        )
        return {
            "pr_number": pr_num,
            "branch": head_ref,
            "issue_number": issue_num,
            "round": next_round,
            "result": "fix_failed",
            "reason": reason,
            "log_file": str(log_path),
        }

    try:
        _git_remote(cfg.repo_dir, token, "fetch", "--prune", "origin", cfg.base_branch, head_ref)
        _remove_worktree(cfg.repo_dir, wt_dir)
        _git(cfg.repo_dir, "worktree", "add", "-B", head_ref, str(wt_dir), remote_head)
        linked_deps, dep_env = _wire_worktree_deps(cfg.repo_dir, wt_dir)

        env = _sanitized_runner_env(
            issue=issue,
            spec_file=spec_file,
            worktree_dir=wt_dir,
            branch=head_ref,
            extra_env=dep_env,
            feedback_file=feedback_file,
            fix_round=next_round,
        )
        runner_res = _run_logged_cmd(
            shlex.split(cfg.runner_cmd),
            cwd=wt_dir,
            env=env,
            timeout_sec=cfg.runner_timeout_sec,
            log_path=log_path,
            header=f"fix_runner_r{next_round}",
        )
        if runner_res.returncode != 0:
            return _record_fix_failure(f"runner_failed_rc_{runner_res.returncode}")
        else:
            pass

        _unlink_worktree_deps(linked_deps)
        if _git(wt_dir, "status", "--porcelain").stdout.strip():
            _git(wt_dir, "add", "-A")
            _git(
                wt_dir,
                *_git_identity_args(wt_dir),
                "commit",
                "-m",
                f"fix: address feedback on PR #{pr_num} (round {next_round})",
            )
        else:
            pass
        if int(_git(wt_dir, "rev-list", "--count", f"{remote_head}..HEAD").stdout) <= 0:
            return _record_fix_failure("no_changes_produced")
        else:
            pass

        if cfg.check_cmd.strip():
            linked_deps, dep_env = _wire_worktree_deps(cfg.repo_dir, wt_dir)
            check_env = _sanitized_runner_env(
                issue=issue,
                spec_file=spec_file,
                worktree_dir=wt_dir,
                branch=head_ref,
                extra_env=dep_env,
            )
            check_res = _run_logged_cmd(
                shlex.split(cfg.check_cmd),
                cwd=wt_dir,
                env=check_env,
                timeout_sec=cfg.runner_timeout_sec,
                log_path=log_path,
                header=f"fix_check_r{next_round}",
            )
            _unlink_worktree_deps(linked_deps)
            if check_res.returncode != 0:
                return _record_fix_failure(f"check_failed_rc_{check_res.returncode}")
            else:
                pass
        else:
            pass

        pr_body = str(pr.get("body") or f"Fixes #{issue_num}\n")
        guard_ok, guard_report = _run_preflight_guard(
            cfg=cfg,
            worktree_dir=wt_dir,
            base_remote=base_remote,
            branch=head_ref,
            pr_body=pr_body,
            guard_issue_file=guard_issue_file,
            env=env,
            log_path=log_path,
        )
        if not guard_ok:
            return _record_fix_failure("bot_pr_guard_blocked")
        else:
            pass

        _git_remote(wt_dir, token, "push", "origin", f"HEAD:refs/heads/{head_ref}")
        new_sha = _git(wt_dir, "rev-parse", "HEAD").stdout.strip()
    except WorkerError as exc:
        return _record_fix_failure(str(exc))
    finally:
        _unlink_worktree_deps(linked_deps)
        _remove_worktree(cfg.repo_dir, wt_dir)

    pr_fix_state[pr_key] = {
        "rounds": next_round,
        "last_head_sha": new_sha,
        "last_ci_head_sha": ci_head_sha,
        "seen_comment_ids": seen_cids,
        "seen_review_ids": seen_rids,
        "last_status": "FIXED",
    }
    state["last_run_at"] = ts_iso
    state["last_status"] = "PR_FIXED"
    entry = {
        "timestamp": ts_iso,
        "pr_number": pr_num,
        "issue_number": issue_num,
        "branch": head_ref,
        "round": next_round,
        "head_sha": new_sha,
        "status": "PR_FIXED",
    }
    state["history"].append(entry)
    save_state(cfg.state_dir, state)

    trigger_bits: list[str] = []
    if feedback["failed_checks"]:
        names = ", ".join(c["name"] for c in feedback["failed_checks"][:5])
        trigger_bits.append(f"failed CI ({names})")
    else:
        pass
    owner_fb_cnt = len(feedback["owner_review_comments"]) + len(feedback["owner_reviews"])
    if owner_fb_cnt:
        trigger_bits.append(f"{owner_fb_cnt} Owner review item(s)")
    else:
        pass
    budget_note = ""
    if isinstance(guard_report, dict):
        budget_note = (
            f" | guard budget: {guard_report.get('counted_file_count', '?')} files, "
            f"prod {guard_report.get('net_added_prod_lines', '?')} LOC, "
            f"test {guard_report.get('net_added_test_lines', '?')} LOC"
        )
    else:
        pass
    _post_comment_best_effort(
        github,
        cfg.repo_slug,
        pr_num,
        f"Mode B auto-fix round {next_round}/{cfg.max_fix_rounds} pushed `{new_sha[:10]}` "
        f"addressing {' + '.join(trigger_bits)}. Local preflight PASS{budget_note}.",
    )
    return {
        "pr_number": pr_num,
        "branch": head_ref,
        "issue_number": issue_num,
        "round": next_round,
        "head_sha": new_sha,
        "result": "fixed",
        "log_file": str(log_path),
    }


def _fix_open_prs_unlocked(
    cfg: WorkerConfig,
    github: Any,
    *,
    now: datetime,
    open_pulls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    today_utc, ts_iso = now.strftime("%Y-%m-%d"), now.isoformat()
    state = load_state(cfg.state_dir, today_utc)
    pr_fix_state: dict[str, Any] = state["pr_fix_state"]
    pulls = open_pulls if open_pulls is not None else github.list_open_pulls(cfg.repo_slug)
    token = _github_token_of(github)

    results: list[dict[str, Any]] = []
    candidate_prs: list[tuple[int, dict[str, Any], str, str, int]] = []
    for pr in pulls:
        base = pr.get("base") if isinstance(pr.get("base"), dict) else {}
        head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
        head_repo = head.get("repo") if isinstance(head.get("repo"), dict) else {}
        head_ref = str(head.get("ref") or "")
        head_sha = str(head.get("sha") or "").strip()
        head_slug = str(head_repo.get("full_name") or "").lower()
        pr_num = pr.get("number")
        branch_match = AGENT_ISSUE_BRANCH_RE.match(head_ref)
        if (
            pr.get("draft") is not True
            or not isinstance(pr_num, int)
            or isinstance(pr_num, bool)
            or str(base.get("ref") or "") != cfg.base_branch
            or branch_match is None
            or head_slug != cfg.repo_slug.lower()
            or not head_sha
        ):
            continue
        else:
            candidate_prs.append((pr_num, pr, head_ref, head_sha, int(branch_match.group(1))))

    candidate_prs.sort(key=lambda item: item[0])
    did_mutate = False

    for pr_num, pr, head_ref, head_sha, issue_num in candidate_prs:
        pr_key = str(pr_num)
        pr_record = dict(pr_fix_state.get(pr_key) or {})
        rounds_used = int(pr_record.get("rounds") or 0)
        if rounds_used >= cfg.max_fix_rounds:
            results.append(
                {
                    "pr_number": pr_num,
                    "branch": head_ref,
                    "issue_number": issue_num,
                    "result": "max_fix_rounds_reached",
                    "rounds": rounds_used,
                }
            )
            continue
        else:
            pass

        feedback_status, feedback = _collect_pr_actionable_feedback(
            cfg=cfg,
            github=github,
            pr_num=pr_num,
            head_sha=head_sha,
            pr_record=pr_record,
        )
        if feedback_status != "actionable":
            results.append(
                {
                    "pr_number": pr_num,
                    "branch": head_ref,
                    "issue_number": issue_num,
                    "result": feedback_status,
                }
            )
            continue
        else:
            pass

        if cfg.dry_run:
            results.append(
                {
                    "pr_number": pr_num,
                    "branch": head_ref,
                    "issue_number": issue_num,
                    "result": "needs_fix",
                    "failed_checks": len(feedback["failed_checks"]),
                    "owner_comments": len(feedback["owner_review_comments"]),
                    "owner_reviews": len(feedback["owner_reviews"]),
                }
            )
            continue
        elif not cfg.runner_cmd.strip():
            raise WorkerError("TB_MODE_B_RUNNER_CMD / --runner-cmd is required for --fix-open-prs")
        else:
            pass

        issue = _verify_linked_issue_for_fix(cfg, github, issue_num)
        if issue is None:
            results.append(
                {
                    "pr_number": pr_num,
                    "branch": head_ref,
                    "issue_number": issue_num,
                    "result": "issue_authorization_revoked",
                }
            )
            continue
        else:
            pass

        fix_item = _execute_single_pr_fix(
            cfg=cfg,
            github=github,
            now=now,
            ts_iso=ts_iso,
            state=state,
            pr_fix_state=pr_fix_state,
            pr_num=pr_num,
            pr=pr,
            head_ref=head_ref,
            head_sha=head_sha,
            issue_num=issue_num,
            issue=issue,
            pr_record=pr_record,
            next_round=rounds_used + 1,
            feedback=feedback,
            token=token,
        )
        results.append(fix_item)
        did_mutate = True
        break

    if any(r.get("result") == "fix_failed" for r in results):
        overall = "FAILED"
    elif any(r.get("result") == "fixed" for r in results):
        overall = "PR_FIXED"
    elif cfg.dry_run and any(r.get("result") == "needs_fix" for r in results):
        overall = "DRY_RUN"
    elif did_mutate:
        overall = "FIX_DONE"
    else:
        overall = "FIX_IDLE"
    return {"status": overall, "timestamp": ts_iso, "results": results}


def fix_open_prs(
    cfg: WorkerConfig, github: Any, *, now_utc: datetime | None = None
) -> dict[str, Any]:
    """Poll open `agent/issue-*` Draft PRs for CI failures or Owner review feedback and fix."""
    if not REPO_SLUG_RE.match(cfg.repo_slug.strip()):
        raise WorkerError(f"invalid repo slug: {cfg.repo_slug!r}")
    else:
        pass
    now = _utc_now(now_utc)
    ts_iso = now.isoformat()
    if is_paused(cfg.state_dir):
        return {
            "status": "PAUSED",
            "timestamp": ts_iso,
            "reason": str(cfg.state_dir / "PAUSE"),
        }
    else:
        pass
    with _acquire_state_lock(cfg.state_dir) as acquired:
        if not acquired:
            return {
                "status": "LOCKED",
                "timestamp": ts_iso,
                "lock_file": str(cfg.state_dir / "worker.lock"),
            }
        else:
            return _fix_open_prs_unlocked(cfg, github, now=now)


def _run_once_unlocked(cfg: WorkerConfig, github: Any, *, now: datetime) -> dict[str, Any]:
    today_utc, ts_iso = now.strftime("%Y-%m-%d"), now.isoformat()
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
        if cfg.auto_fix_open_prs:
            fix_report = _fix_open_prs_unlocked(cfg, github, now=now, open_pulls=open_pulls)
            if fix_report["status"] != "FIX_IDLE":
                if not cfg.dry_run:
                    latest_state = load_state(cfg.state_dir, today_utc)
                    latest_state["last_run_at"] = ts_iso
                    latest_state["last_status"] = str(fix_report["status"])
                    save_state(cfg.state_dir, latest_state)
                else:
                    pass
                return {**fix_report, "skipped": skipped}
            else:
                pass
        else:
            pass
        state["last_status"] = "IDLE"
        save_state(cfg.state_dir, state)
        return {"status": "IDLE", "timestamp": ts_iso, "skipped": skipped}
    else:
        pass

    issue = eligible[0]
    num = int(issue["number"])
    lane = _issue_lane(issue)
    branch = f"agent/issue-{num}"
    title = str(issue.get("title") or f"Resolve issue #{num}").strip()
    if cfg.dry_run:
        return {
            "status": "DRY_RUN",
            "timestamp": ts_iso,
            "issue_number": num,
            "lane": lane,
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
        "lane": lane,
    }
    spec_file.write_text(json.dumps(spec_payload, indent=2, ensure_ascii=False) + "\n", "utf-8")
    guard_issue_file = logs_dir / f"issue-{num}-guard.json"
    _write_guard_issue_fixture(guard_issue_file, issue, cfg, github)

    worktree_dir = cfg.state_dir / "worktrees" / f"issue-{num}"
    worktree_dir.parent.mkdir(parents=True, exist_ok=True)
    token = _github_token_of(github)
    linked_deps: list[Path] = []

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
        if cnt >= cfg.max_retries or reason == "bot_pr_guard_blocked":
            _post_comment_best_effort(
                github,
                cfg.repo_slug,
                num,
                f"Mode B worker failed closed (`{reason}`, attempt {cnt}/{cfg.max_retries}). "
                f"See host log `{log_path.name}`.",
            )
        else:
            pass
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
        _git_remote(cfg.repo_dir, token, "fetch", "--prune", "origin", cfg.base_branch)
        _remove_worktree(cfg.repo_dir, worktree_dir)
        _git(
            cfg.repo_dir,
            "worktree",
            "add",
            "-B",
            branch,
            str(worktree_dir),
            base_remote,
        )
        linked_deps, dep_env = _wire_worktree_deps(cfg.repo_dir, worktree_dir)

        env = _sanitized_runner_env(
            issue=issue,
            spec_file=spec_file,
            worktree_dir=worktree_dir,
            branch=branch,
            extra_env=dep_env,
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

        _unlink_worktree_deps(linked_deps)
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
            linked_deps, dep_env = _wire_worktree_deps(cfg.repo_dir, worktree_dir)
            check_env = _sanitized_runner_env(
                issue=issue,
                spec_file=spec_file,
                worktree_dir=worktree_dir,
                branch=branch,
                extra_env=dep_env,
            )
            check_res = _run_logged_cmd(
                shlex.split(cfg.check_cmd),
                cwd=worktree_dir,
                env=check_env,
                timeout_sec=cfg.runner_timeout_sec,
                log_path=log_path,
                header="check",
            )
            _unlink_worktree_deps(linked_deps)
            if check_res.returncode != 0:
                return _fail(f"check_failed_rc_{check_res.returncode}")
            else:
                pass
        else:
            pass

        guard_ok, guard_report = _run_preflight_guard(
            cfg=cfg,
            worktree_dir=worktree_dir,
            base_remote=base_remote,
            branch=branch,
            pr_body=_build_pr_body(issue, None, check_cmd=cfg.check_cmd),
            guard_issue_file=guard_issue_file,
            env=env,
            log_path=log_path,
        )
        if not guard_ok:
            return _fail("bot_pr_guard_blocked")
        else:
            pass

        audit_comment = _run_blind_auditor(
            cfg=cfg,
            worktree_dir=worktree_dir,
            base_remote=base_remote,
            branch=branch,
            issue=issue,
            guard_report=guard_report,
            logs_dir=logs_dir,
            log_path=log_path,
            secret_token=token,
        )
        _push_agent_branch_for_new_pr(worktree_dir, branch, token)
        pr_payload = github.create_draft_pr(
            cfg.repo_slug,
            title=f"[agent] #{num}: {title}",
            head=branch,
            base=cfg.base_branch,
            body=_build_pr_body(issue, guard_report, check_cmd=cfg.check_cmd),
        )
        pr_num = pr_payload.get("number")
        if audit_comment is not None and isinstance(pr_num, int) and not isinstance(pr_num, bool):
            _post_comment_best_effort(github, cfg.repo_slug, pr_num, audit_comment)
        else:
            pass
    except WorkerError as exc:
        return _fail(str(exc))
    finally:
        _unlink_worktree_deps(linked_deps)
        _remove_worktree(cfg.repo_dir, worktree_dir)

    state["daily_dispatches"] = int(state["daily_dispatches"]) + 1
    lane_counts = _normalize_lane_dispatches(state.get("lane_dispatches"))
    lane_counts[lane] = lane_counts.get(lane, 0) + 1
    state["lane_dispatches"] = lane_counts
    state["issue_failures"].pop(str(num), None)
    state["last_status"] = "PR_OPENED"
    entry = {
        "timestamp": ts_iso,
        "issue_number": num,
        "lane": lane,
        "branch": branch,
        "status": "PR_OPENED",
        "pr_number": pr_payload.get("number"),
        "pr_url": pr_payload.get("html_url"),
    }
    state["history"].append(entry)
    save_state(cfg.state_dir, state)
    return {**entry, "log_file": str(log_path)}


def run_once(cfg: WorkerConfig, github: Any, *, now_utc: datetime | None = None) -> dict[str, Any]:
    """Execute one Mode B poll/dispatch/preflight/Draft-PR cycle under `worker.lock`."""
    if not REPO_SLUG_RE.match(cfg.repo_slug.strip()):
        raise WorkerError(f"invalid repo slug: {cfg.repo_slug!r}")
    else:
        pass
    now = _utc_now(now_utc)
    ts_iso = now.isoformat()
    if is_paused(cfg.state_dir):
        return {
            "status": "PAUSED",
            "timestamp": ts_iso,
            "reason": str(cfg.state_dir / "PAUSE"),
        }
    else:
        pass
    with _acquire_state_lock(cfg.state_dir) as acquired:
        if not acquired:
            return {
                "status": "LOCKED",
                "timestamp": ts_iso,
                "lock_file": str(cfg.state_dir / "worker.lock"),
            }
        else:
            return _run_once_unlocked(cfg, github, now=now)


def write_unit_health(health_file: Path, payload: dict[str, Any]) -> None:
    """Atomically write `tb.unit_health/1` JSON (`0644`), preserving prior `last_ok_at`."""
    health_file.parent.mkdir(parents=True, exist_ok=True)
    merged = dict(payload)
    merged["schema_version"] = UNIT_HEALTH_SCHEMA_VERSION
    if merged.get("status") == "ok":
        merged["last_ok_at"] = merged.get("last_run_at")
    elif not merged.get("last_ok_at") and health_file.is_file():
        try:
            prev = json.loads(health_file.read_text(encoding="utf-8"))
            if isinstance(prev, dict) and prev.get("last_ok_at"):
                merged["last_ok_at"] = str(prev["last_ok_at"])
            else:
                pass
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass
    else:
        pass
    tmp = health_file.with_suffix(health_file.suffix + ".tmp")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, health_file)


def _hash_file_sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    else:
        return hashlib.sha256(path.read_bytes()).hexdigest()


def _lockfile_hashes(repo_dir: Path) -> dict[str, str]:
    return {
        "uv.lock": _hash_file_sha256(repo_dir / "backend" / "uv.lock"),
        "package-lock.json": _hash_file_sha256(repo_dir / "frontend" / "package-lock.json"),
    }


def _load_lockfile_hashes(state_dir: Path) -> dict[str, str]:
    lock_meta = state_dir / "locks.sha256"
    if not lock_meta.is_file():
        return {}
    else:
        pass
    try:
        parsed = json.loads(lock_meta.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    else:
        return {str(k): str(v) for k, v in parsed.items()}


def _save_lockfile_hashes(state_dir: Path, hashes: dict[str, str]) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    tmp = state_dir / "locks.sha256.tmp"
    tmp.write_text(json.dumps(hashes, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, state_dir / "locks.sha256")


def _stripped_subprocess_env(
    source_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    raw_env = source_env if source_env is not None else os.environ
    env: dict[str, str] = {}
    for key, val in raw_env.items():
        if _is_forbidden_runner_env_key(key, pass_allowlist=set()):
            continue
        else:
            env[key] = val
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["OMP_NUM_THREADS"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    return env


def sync_repo(
    cfg: WorkerConfig,
    github: Any | None = None,
    *,
    now_utc: datetime | None = None,
    health_file: Path | None = None,
) -> dict[str, Any]:
    """Fast-forward `cfg.repo_dir` to `origin/<base>` and hash-sync uv/npm lockfiles."""
    now = _utc_now(now_utc)
    ts_iso = now.isoformat()
    if is_paused(cfg.state_dir):
        if health_file is not None:
            write_unit_health(
                health_file,
                {
                    "unit": "tb-mode-b",
                    "status": "paused",
                    "exit_code": 0,
                    "last_run_at": ts_iso,
                    "summary": "paused via PAUSE file",
                    "error": None,
                    "action_needed_count": 0,
                },
            )
        else:
            pass
        return {
            "status": "PAUSED",
            "timestamp": ts_iso,
            "reason": str(cfg.state_dir / "PAUSE"),
        }
    else:
        pass

    with _acquire_state_lock(cfg.state_dir) as acquired:
        if not acquired:
            return {
                "status": "LOCKED",
                "timestamp": ts_iso,
                "lock_file": str(cfg.state_dir / "worker.lock"),
            }
        else:
            pass
        try:
            branch = _git(cfg.repo_dir, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
            if branch != cfg.base_branch:
                raise WorkerError(
                    f"refusing repo sync on branch {branch!r} (expected {cfg.base_branch!r})"
                )
            else:
                pass
            dirty = _git(cfg.repo_dir, "status", "--porcelain").stdout.strip()
            if dirty:
                raise WorkerError("refusing repo sync on dirty working tree")
            else:
                pass
            token = _github_token_of(github) if github is not None else ""
            before_sha = _git(cfg.repo_dir, "rev-parse", "HEAD").stdout.strip()
            if token:
                _git_remote(cfg.repo_dir, token, "fetch", "--prune", "origin", cfg.base_branch)
            else:
                _git(cfg.repo_dir, "fetch", "--prune", "origin", cfg.base_branch)
            _git(cfg.repo_dir, "merge", "--ff-only", f"origin/{cfg.base_branch}")
            after_sha = _git(cfg.repo_dir, "rev-parse", "HEAD").stdout.strip()

            prev_hashes = _load_lockfile_hashes(cfg.state_dir)
            cur_hashes = _lockfile_hashes(cfg.repo_dir)
            synced_deps: list[str] = []
            env = _stripped_subprocess_env()
            if not cfg.dry_run:
                uv_lock = cfg.repo_dir / "backend" / "uv.lock"
                venv_dir = cfg.repo_dir / "backend" / ".venv"
                if uv_lock.is_file() and (
                    cur_hashes["uv.lock"] != prev_hashes.get("uv.lock", "") or not venv_dir.is_dir()
                ):
                    res = subprocess.run(
                        [
                            "uv",
                            "sync",
                            "--project",
                            str(cfg.repo_dir / "backend"),
                            "--frozen",
                        ],
                        cwd=str(cfg.repo_dir),
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=600,
                        check=False,
                    )
                    if res.returncode != 0:
                        detail = (res.stderr or res.stdout).strip()[:240]
                        raise WorkerError(f"uv sync failed (rc={res.returncode}): {detail}")
                    else:
                        synced_deps.append("uv")
                else:
                    pass
                npm_lock = cfg.repo_dir / "frontend" / "package-lock.json"
                nm_dir = cfg.repo_dir / "frontend" / "node_modules"
                if npm_lock.is_file() and (
                    cur_hashes["package-lock.json"] != prev_hashes.get("package-lock.json", "")
                    or not nm_dir.is_dir()
                ):
                    res = subprocess.run(
                        [
                            "npm",
                            "--prefix",
                            str(cfg.repo_dir / "frontend"),
                            "ci",
                            "--no-audit",
                            "--no-fund",
                        ],
                        cwd=str(cfg.repo_dir),
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=600,
                        check=False,
                    )
                    if res.returncode != 0:
                        detail = (res.stderr or res.stdout).strip()[:240]
                        raise WorkerError(f"npm ci failed (rc={res.returncode}): {detail}")
                    else:
                        synced_deps.append("npm")
                else:
                    pass
                _save_lockfile_hashes(cfg.state_dir, cur_hashes)
            else:
                pass
        except (WorkerError, subprocess.TimeoutExpired, OSError) as exc:
            err_msg = str(exc)
            if health_file is not None:
                write_unit_health(
                    health_file,
                    {
                        "unit": "tb-mode-b",
                        "status": "failed",
                        "exit_code": 1,
                        "last_run_at": ts_iso,
                        "summary": "repo sync failed",
                        "error": err_msg[:240],
                        "action_needed_count": 1,
                    },
                )
            else:
                pass
            if isinstance(exc, WorkerError):
                raise
            else:
                raise WorkerError(f"repo sync failed: {err_msg}") from exc

        return {
            "status": "SYNC_REPO_DONE",
            "timestamp": ts_iso,
            "before_sha": before_sha,
            "after_sha": after_sha,
            "updated": before_sha != after_sha,
            "synced_deps": synced_deps,
        }


def _sync_open_prs_unlocked(cfg: WorkerConfig, github: Any, *, now: datetime) -> dict[str, Any]:
    today_utc, ts_iso = now.strftime("%Y-%m-%d"), now.isoformat()
    token = _github_token_of(github)
    state = load_state(cfg.state_dir, today_utc)
    notified: dict[str, str] = state["sync_conflict_notified"]
    state_dirty = False

    _git_remote(cfg.repo_dir, token, "fetch", "--prune", "origin")
    base_remote = f"origin/{cfg.base_branch}"
    base_sha = _git(cfg.repo_dir, "rev-parse", base_remote).stdout.strip()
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
        head_rev = _git(cfg.repo_dir, "rev-parse", "--verify", remote_head, check=False)
        if head_rev.returncode != 0:
            results.append(
                {
                    "pr_number": pr_num,
                    "branch": head_ref,
                    "result": "missing_remote_ref",
                }
            )
        elif (
            _git(
                cfg.repo_dir,
                "merge-base",
                "--is-ancestor",
                base_remote,
                remote_head,
                check=False,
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
                _git(
                    cfg.repo_dir,
                    "worktree",
                    "add",
                    "--detach",
                    str(wt_dir),
                    remote_head,
                )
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
                    conflict_key = f"{base_sha}:{head_rev.stdout.strip()}"
                    if (
                        isinstance(pr_num, int)
                        and not isinstance(pr_num, bool)
                        and notified.get(str(pr_num)) != conflict_key
                    ):
                        _post_comment_best_effort(
                            github,
                            cfg.repo_slug,
                            pr_num,
                            f"Mode B sync aborted due to merge conflict with "
                            f"`{cfg.base_branch}` (`{base_sha[:10]}`). Please resolve manually "
                            "or close/re-dispatch.",
                        )
                        notified[str(pr_num)] = conflict_key
                        state_dirty = True
                    else:
                        pass
                    results.append(
                        {
                            "pr_number": pr_num,
                            "branch": head_ref,
                            "result": "merge_conflict",
                        }
                    )
                else:
                    _git_remote(
                        wt_dir,
                        token,
                        "push",
                        "origin",
                        f"HEAD:refs/heads/{head_ref}",
                    )
                    results.append(
                        {
                            "pr_number": pr_num,
                            "branch": head_ref,
                            "result": "synced",
                        }
                    )
            finally:
                _remove_worktree(cfg.repo_dir, wt_dir)
    if state_dirty:
        save_state(cfg.state_dir, state)
    else:
        pass
    return {"status": "SYNC_DONE", "timestamp": ts_iso, "results": results}


def sync_open_prs(
    cfg: WorkerConfig, github: Any, *, now_utc: datetime | None = None
) -> dict[str, Any]:
    """Merge latest `origin/<base>` into stale open `agent/issue-*` Draft PRs when clean."""
    if not REPO_SLUG_RE.match(cfg.repo_slug.strip()):
        raise WorkerError(f"invalid repo slug: {cfg.repo_slug!r}")
    else:
        pass
    now = _utc_now(now_utc)
    ts_iso = now.isoformat()
    if is_paused(cfg.state_dir):
        return {
            "status": "PAUSED",
            "timestamp": ts_iso,
            "reason": str(cfg.state_dir / "PAUSE"),
        }
    else:
        pass

    with _acquire_state_lock(cfg.state_dir) as acquired:
        if not acquired:
            return {
                "status": "LOCKED",
                "timestamp": ts_iso,
                "lock_file": str(cfg.state_dir / "worker.lock"),
            }
        else:
            return _sync_open_prs_unlocked(cfg, github, now=now)


def _count_pending_proposals(cfg: WorkerConfig, github: Any) -> int:
    try:
        proposals = github.list_open_issues(cfg.repo_slug, PROPOSAL_LABEL)
    except (WorkerError, urllib.error.URLError, TimeoutError, OSError, ValueError):
        return 0
    pending = 0
    for item in proposals:
        if not isinstance(item, dict) or "pull_request" in item:
            continue
        else:
            pass
        labels = _issue_label_names(item)
        if cfg.required_label not in labels:
            pending += 1
        else:
            pass
    return pending


def run_cycle(
    cfg: WorkerConfig,
    github: Any,
    *,
    telemetry_file: Path | None = None,
    miner_cli_cmd: str = "",
    exclude_prefixes: tuple[str, ...] = (),
    health_file: Path | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Unified Mode B cycle: demand miner + stale GC -> PR sync -> dispatch/fix -> health."""
    if not REPO_SLUG_RE.match(cfg.repo_slug.strip()):
        raise WorkerError(f"invalid repo slug: {cfg.repo_slug!r}")
    else:
        pass
    now = _utc_now(now_utc)
    ts_iso = now.isoformat()
    if is_paused(cfg.state_dir):
        if health_file is not None:
            write_unit_health(
                health_file,
                {
                    "unit": "tb-mode-b",
                    "status": "paused",
                    "exit_code": 0,
                    "last_run_at": ts_iso,
                    "summary": "paused via PAUSE file",
                    "error": None,
                    "action_needed_count": 0,
                },
            )
        else:
            pass
        return {
            "status": "PAUSED",
            "timestamp": ts_iso,
            "reason": str(cfg.state_dir / "PAUSE"),
        }
    else:
        pass

    with _acquire_state_lock(cfg.state_dir) as acquired:
        if not acquired:
            return {
                "status": "LOCKED",
                "timestamp": ts_iso,
                "lock_file": str(cfg.state_dir / "worker.lock"),
            }
        else:
            pass

        repo_sha = ""
        rev = _git(cfg.repo_dir, "rev-parse", "--short", "HEAD", check=False)
        if rev.returncode == 0:
            repo_sha = rev.stdout.strip()
        else:
            pass

        miner_report: dict[str, Any] = {"status": "SKIPPED"}
        miner_error: str | None = None
        telemetry_stale = False
        miner_script = cfg.repo_dir / "scripts" / "mine_demand_issues.py"
        if miner_cli_cmd.strip() and miner_script.is_file():
            miner_cmd = [
                cfg.python_bin,
                str(miner_script),
                "--repo",
                str(cfg.repo_dir),
                "--repo-slug",
                cfg.repo_slug,
                "--gc-stale",
                "--post",
            ]
            if telemetry_file is not None:
                miner_cmd.extend(["--telemetry-file", str(telemetry_file)])
            else:
                pass
            if cfg.dry_run:
                miner_cmd.append("--dry-run")
            else:
                pass
            for excl in exclude_prefixes:
                miner_cmd.extend(["--exclude-prefix", excl])
            miner_env = dict(os.environ)
            miner_env["TB_DEMAND_MINER_CLI_CMD"] = miner_cli_cmd
            if exclude_prefixes:
                miner_env["TB_DEMAND_EXCLUDE_PREFIXES"] = ",".join(exclude_prefixes)
            else:
                pass
            try:
                miner_res = subprocess.run(
                    miner_cmd,
                    cwd=str(cfg.repo_dir),
                    env=miner_env,
                    capture_output=True,
                    text=True,
                    timeout=600,
                    check=False,
                )
                if miner_res.returncode != 0:
                    detail = (miner_res.stderr or miner_res.stdout).strip()[:240]
                    miner_error = f"miner exited {miner_res.returncode}: {detail}"
                    miner_report = {"status": "ERROR", "error": miner_error}
                    if "mutated repository working tree" in detail:
                        if health_file is not None:
                            write_unit_health(
                                health_file,
                                {
                                    "unit": "tb-mode-b",
                                    "status": "failed",
                                    "exit_code": 1,
                                    "last_run_at": ts_iso,
                                    "summary": f"miner=ERROR worker=ABORTED sha={repo_sha}",
                                    "error": miner_error,
                                    "action_needed_count": 1,
                                    "repo_sha": repo_sha,
                                    "telemetry_stale": False,
                                },
                            )
                        else:
                            pass
                        return {
                            "status": "FAILED",
                            "timestamp": ts_iso,
                            "repo_sha": repo_sha,
                            "reason": "miner_mutated_repo",
                            "miner": miner_report,
                        }
                    else:
                        pass
                else:
                    parsed_miner = json.loads(miner_res.stdout) if miner_res.stdout.strip() else {}
                    miner_report = (
                        parsed_miner if isinstance(parsed_miner, dict) else {"status": "OK"}
                    )
                    tf = miner_report.get("telemetry_freshness")
                    if isinstance(tf, dict) and tf.get("stale") is True:
                        telemetry_stale = True
                    else:
                        pass
            except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError) as exc:
                miner_error = str(exc)[:240]
                miner_report = {"status": "ERROR", "error": miner_error}
        else:
            pass

        sync_report: dict[str, Any] = _sync_open_prs_unlocked(cfg, github, now=now)
        cycle_cfg = WorkerConfig(
            **{
                **cfg.__dict__,
                "auto_fix_open_prs": True,
            }
        )
        worker_report = _run_once_unlocked(cycle_cfg, github, now=now)
        worker_status = str(worker_report.get("status") or "IDLE")
        pending_proposals = _count_pending_proposals(cfg, github)

        if worker_status == "FAILED":
            health_status = "failed"
            exit_code = 1
            overall_status = "FAILED"
            err_text = str(worker_report.get("reason") or "worker_failed")
        elif miner_error is not None or telemetry_stale:
            health_status = "degraded"
            exit_code = 0
            overall_status = "DEGRADED"
            err_text = miner_error if miner_error is not None else "telemetry_stale"
        else:
            health_status = "ok"
            exit_code = 0
            overall_status = worker_status
            err_text = None

        action_needed = pending_proposals + (1 if health_status in {"failed", "degraded"} else 0)
        if health_file is not None:
            write_unit_health(
                health_file,
                {
                    "unit": "tb-mode-b",
                    "status": health_status,
                    "exit_code": exit_code,
                    "last_run_at": ts_iso,
                    "summary": (
                        f"miner={miner_report.get('status')} "
                        f"sync={len(sync_report.get('results') or [])} "
                        f"worker={worker_status} sha={repo_sha}"
                    ),
                    "error": err_text,
                    "action_needed_count": action_needed,
                    "repo_sha": repo_sha,
                    "telemetry_stale": telemetry_stale,
                },
            )
        else:
            pass

        return {
            "status": overall_status,
            "timestamp": ts_iso,
            "repo_sha": repo_sha,
            "miner": miner_report,
            "sync_prs": sync_report,
            "worker": worker_report,
            "pending_proposals": pending_proposals,
        }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--once", action="store_true", help="Run a single poll/dispatch cycle")
    p.add_argument(
        "--sync-open-prs",
        action="store_true",
        help="Sync stale agent/issue-* Draft PRs",
    )
    p.add_argument(
        "--fix-open-prs",
        action="store_true",
        help="Poll open agent/issue-* Draft PRs for CI failures or Owner review feedback and fix",
    )
    p.add_argument(
        "--auto-fix-open-prs",
        action="store_true",
        default=os.environ.get("TB_MODE_B_AUTO_FIX_OPEN_PRS", "").strip().lower()
        in {"1", "true", "yes"},
        help="When --once finds no eligible new issue, run bounded --fix-open-prs pass",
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
        "--required-label",
        default=os.environ.get("TB_MODE_B_LABEL", DEFAULT_REQUIRED_LABEL),
    )
    p.add_argument(
        "--daily-cap",
        type=int,
        default=int(os.environ.get("TB_MODE_B_DAILY_CAP", str(DEFAULT_DAILY_CAP))),
    )
    p.add_argument(
        "--lane-cap",
        type=int,
        default=int(os.environ.get("TB_MODE_B_LANE_CAP", str(DEFAULT_LANE_CAP))),
    )
    p.add_argument(
        "--trusted-proposal-bot-id",
        default=os.environ.get("TB_TRUSTED_PROPOSAL_BOT_ID", ""),
        help="Optional numeric bot ID allowed under Mode 2B (default: disabled / Owner-only)",
    )
    p.add_argument("--auditor-cmd", default=os.environ.get("TB_MODE_B_AUDITOR_CMD", ""))
    p.add_argument(
        "--max-retries",
        type=int,
        default=int(os.environ.get("TB_MODE_B_MAX_RETRIES", str(DEFAULT_MAX_RETRIES))),
    )
    p.add_argument(
        "--max-fix-rounds",
        type=int,
        default=int(os.environ.get("TB_MODE_B_MAX_FIX_ROUNDS", str(DEFAULT_MAX_FIX_ROUNDS))),
    )
    p.add_argument("--base-branch", default=DEFAULT_BASE_BRANCH)
    p.add_argument("--runner-cmd", default=os.environ.get("TB_MODE_B_RUNNER_CMD", ""))
    p.add_argument("--check-cmd", default=os.environ.get("TB_MODE_B_CHECK_CMD", DEFAULT_CHECK_CMD))
    p.add_argument(
        "--sync-repo",
        action="store_true",
        help="Fast-forward repo_dir to origin/<base> and hash-sync uv/npm lockfiles",
    )
    p.add_argument(
        "--cycle",
        action="store_true",
        help="Run unified Mode B cycle (miner+GC -> PR sync -> dispatch/fix -> health)",
    )
    p.add_argument(
        "--telemetry-file",
        type=Path,
        default=None,
        help="Sanitized tb.telemetry.signals/1 JSON path for --cycle demand mining",
    )
    p.add_argument(
        "--miner-cli-cmd",
        default=os.environ.get("TB_DEMAND_MINER_CLI_CMD", ""),
        help="Read-only demand miner CLI command used by --cycle",
    )
    p.add_argument(
        "--exclude-prefix",
        action="append",
        default=None,
        help="Repo-relative active-dev prefix forwarded to demand miner during --cycle",
    )
    p.add_argument(
        "--health-file",
        type=Path,
        default=Path(os.environ["TB_MODE_B_HEALTH_FILE"])
        if os.environ.get("TB_MODE_B_HEALTH_FILE", "").strip()
        else None,
        help="Optional atomic 0644 tb.unit_health/1 JSON output path",
    )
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

        health_file = args.health_file.resolve() if args.health_file is not None else None
        cfg = WorkerConfig(
            repo_dir=repo_dir,
            state_dir=state_dir,
            repo_slug=args.repo_slug.strip() or infer_repo_slug(repo_dir),
            owner_id=args.owner_id,
            required_label=args.required_label,
            daily_cap=args.daily_cap,
            lane_cap=args.lane_cap,
            max_retries=args.max_retries,
            max_fix_rounds=args.max_fix_rounds,
            base_branch=args.base_branch,
            runner_cmd=args.runner_cmd,
            auditor_cmd=args.auditor_cmd,
            check_cmd=args.check_cmd,
            runner_timeout_sec=args.runner_timeout,
            dry_run=args.dry_run,
            auto_fix_open_prs=args.auto_fix_open_prs,
            trusted_proposal_bot_id=_parse_optional_bot_id(args.trusted_proposal_bot_id),
        )
        if is_paused(state_dir):
            report = {
                "status": "PAUSED",
                "timestamp": _utc_now().isoformat(),
                "reason": str(state_dir / "PAUSE"),
            }
            if health_file is not None:
                write_unit_health(
                    health_file,
                    {
                        "unit": "tb-mode-b",
                        "status": "paused",
                        "exit_code": 0,
                        "last_run_at": report["timestamp"],
                        "summary": "paused via PAUSE file",
                        "error": None,
                        "action_needed_count": 0,
                    },
                )
            else:
                pass
        elif args.sync_repo:
            token = ""
            try:
                token = resolve_github_token(api_base=args.api_base)
            except WorkerError:
                token = ""
            github_opt = GitHubClient(token, api_base=args.api_base) if token else None
            report = sync_repo(cfg, github_opt, health_file=health_file)
        else:
            token = resolve_github_token(api_base=args.api_base)
            github = GitHubClient(token, api_base=args.api_base)
            if args.cycle:
                excl_tokens: list[str] = []
                env_excl = os.environ.get("TB_DEMAND_EXCLUDE_PREFIXES", "")
                if env_excl:
                    excl_tokens.extend(re.split(r"[,\n]", env_excl))
                else:
                    pass
                if args.exclude_prefix:
                    for item in args.exclude_prefix:
                        excl_tokens.extend(str(item).split(","))
                else:
                    pass
                clean_excl = tuple(sorted({t.strip() for t in excl_tokens if t.strip()}))
                report = run_cycle(
                    cfg,
                    github,
                    telemetry_file=args.telemetry_file,
                    miner_cli_cmd=args.miner_cli_cmd,
                    exclude_prefixes=clean_excl,
                    health_file=health_file,
                )
            elif args.sync_open_prs:
                report = sync_open_prs(cfg, github)
            elif args.fix_open_prs:
                report = fix_open_prs(cfg, github)
            else:
                report = run_once(cfg, github)
    except WorkerError as exc:
        if args.cycle and health_file is not None:
            write_unit_health(
                health_file,
                {
                    "unit": "tb-mode-b",
                    "status": "failed",
                    "exit_code": 1,
                    "last_run_at": _utc_now().isoformat(),
                    "summary": "cycle aborted with WorkerError",
                    "error": str(exc)[:240],
                    "action_needed_count": 1,
                },
            )
        else:
            pass
        print(f"mode-b-worker: ERROR: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 1 if report.get("status") == "FAILED" else 0


if __name__ == "__main__":
    sys.exit(main())
else:
    pass
