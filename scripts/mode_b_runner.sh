#!/usr/bin/env bash
# Provider-agnostic Mode B runner adapter for `scripts/mode_b_worker.py`.
#
# Wire into `<worker-state-dir>/worker.env` (chmod 600):
#   TB_MODE_B_RUNNER_CMD="<repo>/scripts/mode_b_runner.sh"
#   TB_AGENT_CLI_CMD="<non-interactive coding CLI command reading stdin or $TB_PROMPT_FILE>"
#   # Optional: allow ONLY the specific LLM provider key needed by TB_AGENT_CLI_CMD:
#   # TB_MODE_B_RUNNER_PASS_ENV="GEMINI_API_KEY"
#
# Environment injected by `scripts/mode_b_worker.py` (secret-stripped — zero GITHUB_TOKEN,
# GH_TOKEN, TB_*_TOKEN, TB_GITHUB_APP_*, or unapproved *_API_KEY):
#   TB_ISSUE_SPEC_FILE       Path to JSON issue spec {number, title, body, html_url}
#   TB_WORKTREE_DIR          Isolated git worktree path (also current working directory)
#   TB_ISSUE_NUMBER          GitHub issue number
#   TB_ISSUE_TITLE           GitHub issue title
#   TB_BRANCH_NAME           Target agent branch (`agent/issue-<N>`)
#   TB_REVIEW_FEEDBACK_FILE  Optional JSON with failed CI checks & Owner-only review feedback
#   TB_FIX_ROUND             Optional bounded auto-fix round index (1..max_fix_rounds)
#
# Security & execution contract:
# - Non-interactive only; fails closed if `TB_ISSUE_SPEC_FILE` or `TB_AGENT_CLI_CMD` is missing.
# - Embeds all Mode B hard guard limits (`<= 8` files, `<= 200` net prod LOC, `<= 400` net test
#   LOC, `BARE_IF_LIMIT = 0`, forbidden paths, anti-self-grading, privacy hygiene).
# - Passes the assembled prompt to `TB_AGENT_CLI_CMD` via BOTH stdin AND `$TB_PROMPT_FILE`
#   (and `$1`), then deletes the temporary prompt file automatically on exit.

set -euo pipefail

if [[ -z "${TB_ISSUE_SPEC_FILE:-}" || ! -f "${TB_ISSUE_SPEC_FILE}" ]]; then
  echo "mode_b_runner.sh: ERROR: TB_ISSUE_SPEC_FILE is missing or unreadable" >&2
  exit 2
fi

if [[ -z "${TB_AGENT_CLI_CMD:-}" ]]; then
  echo "mode_b_runner.sh: ERROR: TB_AGENT_CLI_CMD must be set in worker.env" >&2
  exit 2
fi

WORKTREE_DIR="${TB_WORKTREE_DIR:-$PWD}"
if [[ ! -d "${WORKTREE_DIR}" ]]; then
  echo "mode_b_runner.sh: ERROR: TB_WORKTREE_DIR does not exist: ${WORKTREE_DIR}" >&2
  exit 2
fi

PROMPT_FILE="$(mktemp "${TMPDIR:-/tmp}/tb-mode-b-prompt.XXXXXX")"
cleanup() {
  rm -f "${PROMPT_FILE}"
}
trap cleanup EXIT

format_issue_spec() {
  if command -v python3 >/dev/null 2>&1; then
    python3 - "${TB_ISSUE_SPEC_FILE}" <<'PY'
import json, sys
from pathlib import Path
raw = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
print(f"Issue: #{raw.get('number', '?')} — {raw.get('title', '')}")
if raw.get("html_url"):
    print(f"URL: {raw['html_url']}")
print("")
print(raw.get("body") or "(empty issue body)")
PY
  else
    cat "${TB_ISSUE_SPEC_FILE}"
  fi
}

format_review_feedback() {
  local feedback_file="$1"
  if command -v python3 >/dev/null 2>&1; then
    python3 - "${feedback_file}" <<'PY'
import json, sys
from pathlib import Path
raw = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
failed = raw.get("failed_checks") or []
comments = raw.get("owner_review_comments") or []
reviews = raw.get("owner_reviews") or []
if failed:
    print("### Failed CI Check Runs")
    for item in failed:
        print(f"- [{item.get('conclusion', 'failure')}] {item.get('name', 'unknown')}: {item.get('title', '')}")
        if item.get("summary"):
            print(f"  Summary: {item['summary']}")
if comments:
    print("### Owner Inline Review Comments")
    for item in comments:
        loc = f"{item.get('path', '')}:{item.get('line', '')}".rstrip(":")
        print(f"- ({loc}) {item.get('body', '')}")
if reviews:
    print("### Owner Review Decisions")
    for item in reviews:
        print(f"- [{item.get('state', 'COMMENTED')}] {item.get('body', '')}")
PY
  else
    cat "${feedback_file}"
  fi
}

{
  cat <<EOF
You are running non-interactively as the TradingBoard Mode B Draft PR coding worker.
Work ONLY inside the isolated git worktree: ${WORKTREE_DIR}
Target branch: ${TB_BRANCH_NAME:-agent/issue-unknown}

## Hard Mode B Guard Limits (Violations Block Preflight & CI)
- File budget: <= 8 non-generated / non-fixture files changed.
- Line budget: <= 200 net added production LOC, <= 400 net added test LOC.
- Python style gate: BARE_IF_LIMIT = 0 — EVERY Python \`if\` / \`elif\` chain MUST end with an explicit \`else:\` branch (write \`else: pass\` when empty).
- Forbidden paths (NEVER edit): \`tier-map.yaml\` \`gate_infra\` & \`T1\`, \`backend/app/domain/**\`, dependency lockfiles (\`pyproject.toml\`, \`uv.lock\`, \`package.json\`, \`package-lock.json\`), \`docs/PRD.md\`, \`.github/workflows/**\`.
- Anti-self-grading (NEVER): do NOT delete/move tests, do NOT add \`skip\`/\`xfail\`/\`only\`/\`todo\`, do NOT decrease net test assertions.
- Privacy hygiene (NEVER): zero hardcoded local home directories, secrets, API keys, \`.env\`, \`.local/\`, or \`data/\`.
- Network & Git isolation: do NOT run \`git push\`, do NOT open/edit PRs, and do NOT call GitHub APIs; leave verified changes in the worktree so \`scripts/mode_b_worker.py\` can run preflight and push safely.

## Verification Requirement
- Run fast targeted checks ONLY for your touched files/modules before exiting with status 0:
  - Backend touches: \`cd backend && OPENBLAS_NUM_THREADS=1 uv run ruff check <touched_py> && uv run pytest tests/test_style.py <targeted_test_files> -q\`
  - Frontend touches: \`cd frontend && npx vitest run <targeted_test_files> && npx tsc --noEmit\`
- Do NOT run the full repository \`make check\` inside this runner: \`scripts/mode_b_worker.py\` runs the authoritative full \`make check\` once during preflight (avoiding redundant 2-vCPU peak contention).

## Authorized Issue Specification
EOF
  format_issue_spec

  if [[ -n "${TB_REVIEW_FEEDBACK_FILE:-}" && -f "${TB_REVIEW_FEEDBACK_FILE}" ]]; then
    cat <<EOF

## CI Failure & Owner Review Feedback (Auto-Fix Round ${TB_FIX_ROUND:-1})
Address ONLY the concrete failures and Owner review items below while staying within the Mode B diff and path budgets above.
EOF
    format_review_feedback "${TB_REVIEW_FEEDBACK_FILE}"
  fi
} > "${PROMPT_FILE}"

export TB_PROMPT_FILE="${PROMPT_FILE}"
export PYTEST_ADDOPTS="${PYTEST_ADDOPTS:--n 1}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-1}"
cd "${WORKTREE_DIR}"
bash -c "${TB_AGENT_CLI_CMD}" _ "${PROMPT_FILE}" < "${PROMPT_FILE}"
