#!/usr/bin/env bash
# Guarded Linux production deploy script for TradingBoard (systemd).
#
# Three safety guardrails:
#   1. Clean worktree + expected branch + refresh-service lock wait + fast-forward pull only.
#   2. Full dependency sync (`UV_PYTHON_PREFERENCE=managed`, `UV_FROZEN=1`) & frontend build
#      must succeed BEFORE restarting the live server service.
#   3. Post-restart loopback HTTP 200 health probe on `/api/screens/market` before `DEPLOY PASS`.
set -euo pipefail

REPO_ROOT="${TB_REPO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
DEPLOY_BRANCH="${TB_DEPLOY_BRANCH:-main}"
SERVER_SERVICE="${TB_SERVER_SERVICE:-tradingboard-server.service}"
REFRESH_SERVICE="${TB_REFRESH_SERVICE:-tradingboard-refresh.service}"
HEALTH_URL="${TB_HEALTH_URL:-http://127.0.0.1:4200/api/screens/market}"
HEALTH_RETRIES="${TB_HEALTH_RETRIES:-20}"
HEALTH_SLEEP="${TB_HEALTH_SLEEP:-1}"
REFRESH_WAIT_SECONDS="${TB_REFRESH_WAIT_SECONDS:-60}"
REFRESH_POLL_SECONDS="${TB_REFRESH_POLL_SECONDS:-2}"
USE_SUDO="${TB_USE_SUDO:-auto}"

GIT_BIN="${TB_GIT_BIN:-git}"
MAKE_BIN="${TB_MAKE_BIN:-make}"
NPM_BIN="${TB_NPM_BIN:-npm}"
CURL_BIN="${TB_CURL_BIN:-curl}"
SYSTEMCTL_BIN="${TB_SYSTEMCTL_BIN:-systemctl}"

for pair in \
  "TB_HEALTH_RETRIES:$HEALTH_RETRIES" \
  "TB_HEALTH_SLEEP:$HEALTH_SLEEP" \
  "TB_REFRESH_WAIT_SECONDS:$REFRESH_WAIT_SECONDS" \
  "TB_REFRESH_POLL_SECONDS:$REFRESH_POLL_SECONDS"
do
  key="${pair%%:*}"
  val="${pair#*:}"
  if ! [[ "$val" =~ ^[0-9]+$ ]]; then
    echo "DEPLOY FAIL: $key must be a non-negative integer (got '$val')" >&2
    exit 2
  fi
done

if [ "$HEALTH_RETRIES" -lt 1 ]; then
  echo "DEPLOY FAIL: TB_HEALTH_RETRIES must be >= 1" >&2
  exit 2
fi

if [ "$REFRESH_POLL_SECONDS" -lt 1 ]; then
  echo "DEPLOY FAIL: TB_REFRESH_POLL_SECONDS must be >= 1" >&2
  exit 2
fi

if ! command -v "$SYSTEMCTL_BIN" >/dev/null 2>&1; then
  echo "DEPLOY FAIL: '$SYSTEMCTL_BIN' not found (scripts/deploy-linux.sh requires a Linux systemd host)" >&2
  exit 1
fi

if [ -d "$HOME/.local/bin" ]; then
  export PATH="$HOME/.local/bin:$PATH"
fi

export UV_PYTHON_PREFERENCE="${UV_PYTHON_PREFERENCE:-managed}"
export UV_FROZEN="${UV_FROZEN:-1}"
export LONGBRIDGE_REGION="${LONGBRIDGE_REGION:-global}"

is_refresh_active() {
  local state=""
  state="$("$SYSTEMCTL_BIN" is-active "$REFRESH_SERVICE" 2>/dev/null || true)"
  case "$state" in
    active|activating|reloading|deactivating) return 0 ;;
    *) return 1 ;;
  esac
}

wait_for_refresh_idle() {
  local elapsed=0
  while is_refresh_active; do
    if [ "$elapsed" -ge "$REFRESH_WAIT_SECONDS" ]; then
      echo "DEPLOY FAIL: $REFRESH_SERVICE is still active after ${REFRESH_WAIT_SECONDS}s; aborting to avoid DB/refresh contention" >&2
      exit 1
    fi
    echo "[deploy] waiting for $REFRESH_SERVICE to finish (${elapsed}s/${REFRESH_WAIT_SECONDS}s)..."
    sleep "$REFRESH_POLL_SECONDS"
    elapsed=$((elapsed + REFRESH_POLL_SECONDS))
  done
}

restart_server() {
  if [ "$USE_SUDO" = "0" ] || [ "$(id -u)" -eq 0 ]; then
    "$SYSTEMCTL_BIN" restart "$SERVER_SERVICE"
  elif [ "$USE_SUDO" = "1" ] || [ ! -t 0 ]; then
    if ! sudo -n "$SYSTEMCTL_BIN" restart "$SERVER_SERVICE"; then
      echo "DEPLOY FAIL: passwordless sudo is not configured for '$SYSTEMCTL_BIN restart $SERVER_SERVICE' (see docs/deployment.md)" >&2
      exit 1
    fi
  else
    sudo "$SYSTEMCTL_BIN" restart "$SERVER_SERVICE"
  fi
}

cd "$REPO_ROOT"

# --- Guardrail 1: clean worktree, expected branch, refresh lock, fast-forward pull ---
dirty="$("$GIT_BIN" status --porcelain)"
if [ -n "$dirty" ]; then
  echo "DEPLOY FAIL: working tree is not clean; refusing to pull or restart:" >&2
  printf '%s\n' "$dirty" >&2
  exit 1
fi

cur_branch="$("$GIT_BIN" rev-parse --abbrev-ref HEAD)"
if [ "$cur_branch" != "$DEPLOY_BRANCH" ]; then
  echo "DEPLOY FAIL: checked out branch is '$cur_branch' (expected '$DEPLOY_BRANCH')" >&2
  exit 1
fi

wait_for_refresh_idle

prev_head="$("$GIT_BIN" rev-parse --short HEAD)"
echo "[deploy] fetching origin/$DEPLOY_BRANCH (current: $prev_head)..."
"$GIT_BIN" fetch origin "$DEPLOY_BRANCH"
"$GIT_BIN" pull --ff-only origin "$DEPLOY_BRANCH"
new_head="$("$GIT_BIN" rev-parse --short HEAD)"
echo "[deploy] synced $prev_head -> $new_head"

# --- Guardrail 2: build must completely succeed before restarting the live server ---
echo "[deploy] installing dependencies (UV_PYTHON_PREFERENCE=$UV_PYTHON_PREFERENCE, UV_FROZEN=$UV_FROZEN)..."
"$MAKE_BIN" install
echo "[deploy] building frontend production bundle..."
(cd "$REPO_ROOT/frontend" && "$NPM_BIN" run build)

# Re-check refresh service in case the timer fired during dependency sync / build.
wait_for_refresh_idle

# --- Guardrail 3: restart live service and verify HTTP 200 on loopback ---
echo "[deploy] restarting $SERVER_SERVICE..."
restart_server

attempt=1
while [ "$attempt" -le "$HEALTH_RETRIES" ]; do
  if "$CURL_BIN" -sf --max-time 5 "$HEALTH_URL" >/dev/null; then
    echo "DEPLOY PASS: $prev_head -> $new_head ($HEALTH_URL HTTP 200 on attempt $attempt/$HEALTH_RETRIES)"
    exit 0
  fi
  if [ "$attempt" -lt "$HEALTH_RETRIES" ]; then
    sleep "$HEALTH_SLEEP"
  fi
  attempt=$((attempt + 1))
done

echo "DEPLOY FAIL: $HEALTH_URL did not return HTTP 200 after $HEALTH_RETRIES attempts (check 'journalctl -u $SERVER_SERVICE -n 50' and data/logs/server.log)" >&2
exit 1
