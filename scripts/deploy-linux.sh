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
CADDY_SERVICE="${TB_CADDY_SERVICE:-tb-caddy-proxy.service}"
SIDECAR_SERVICE="${TB_SIDECAR_SERVICE:-tb-ai-sidecar.service}"
REFRESH_SERVICE="${TB_REFRESH_SERVICE:-tradingboard-refresh.service}"
REFRESH_CATCHUP_SERVICE="${TB_REFRESH_CATCHUP_SERVICE:-tradingboard-refresh-catchup.service}"
REFRESH_WEEKLY_SERVICE="${TB_REFRESH_WEEKLY_SERVICE:-tradingboard-refresh-weekly.service}"
REFRESH_SERVICES=(
  "$REFRESH_SERVICE"
  "$REFRESH_CATCHUP_SERVICE"
  "$REFRESH_WEEKLY_SERVICE"
)
SYSTEMD_OUT="${TB_SYSTEMD_OUT:-$REPO_ROOT/data/systemd}"
SYSTEMD_DIR="${TB_SYSTEMD_DIR:-/etc/systemd/system}"
SYSTEMD_USER="${TB_SYSTEMD_USER:-$(id -un)}"
SYNC_TIMERS="${TB_SYNC_TIMERS:-auto}"
CORE_PORT="${TB_CORE_PORT:-4200}"
HEALTH_URL="${TB_HEALTH_URL:-http://127.0.0.1:${CORE_PORT}/api/screens/market}"
HEALTH_RETRIES="${TB_HEALTH_RETRIES:-60}"
HEALTH_SLEEP="${TB_HEALTH_SLEEP:-1}"
HEALTH_TIMEOUT="${TB_HEALTH_TIMEOUT:-15}"
SIDECAR_HEALTH_URL="${TB_SIDECAR_HEALTH_URL:-http://127.0.0.1:4201/ai/health}"
SIDECAR_HEALTH_RETRIES="${TB_SIDECAR_HEALTH_RETRIES:-20}"
WARM_BASE="${TB_WARM_BASE:-http://127.0.0.1:${CORE_PORT}}"
WARM_TIMEOUT="${TB_WARM_TIMEOUT:-180}"
SKIP_WARM="${TB_SKIP_WARM:-0}"
REFRESH_WAIT_SECONDS="${TB_REFRESH_WAIT_SECONDS:-60}"
REFRESH_POLL_SECONDS="${TB_REFRESH_POLL_SECONDS:-2}"
USE_SUDO="${TB_USE_SUDO:-auto}"
DB_PATH="${TRADINGBOARD_DB:-$REPO_ROOT/data/tradingboard.sqlite}"
TB_BACKUP_MAX_KEEP="${TB_BACKUP_MAX_KEEP:-5}"
TB_BACKUP_MIN_FREE_MB="${TB_BACKUP_MIN_FREE_MB:-3072}"

GIT_BIN="${TB_GIT_BIN:-git}"
MAKE_BIN="${TB_MAKE_BIN:-make}"
NPM_BIN="${TB_NPM_BIN:-npm}"
CURL_BIN="${TB_CURL_BIN:-curl}"
SYSTEMCTL_BIN="${TB_SYSTEMCTL_BIN:-systemctl}"
UV_BIN="${TB_UV_BIN:-uv}"

for pair in \
  "TB_HEALTH_RETRIES:$HEALTH_RETRIES" \
  "TB_HEALTH_SLEEP:$HEALTH_SLEEP" \
  "TB_HEALTH_TIMEOUT:$HEALTH_TIMEOUT" \
  "TB_SIDECAR_HEALTH_RETRIES:$SIDECAR_HEALTH_RETRIES" \
  "TB_WARM_TIMEOUT:$WARM_TIMEOUT" \
  "TB_REFRESH_WAIT_SECONDS:$REFRESH_WAIT_SECONDS" \
  "TB_REFRESH_POLL_SECONDS:$REFRESH_POLL_SECONDS" \
  "TB_BACKUP_MAX_KEEP:$TB_BACKUP_MAX_KEEP" \
  "TB_BACKUP_MIN_FREE_MB:$TB_BACKUP_MIN_FREE_MB"
do
  key="${pair%%:*}"
  val="${pair#*:}"
  if ! [[ "$val" =~ ^[0-9]+$ ]]; then
    echo "DEPLOY FAIL: $key must be a non-negative integer (got '$val')" >&2
    exit 2
  fi
done

if [ -n "${TB_CORE_PORT:-}" ]; then
  if ! [[ "$TB_CORE_PORT" =~ ^[0-9]+$ ]] || [ "$TB_CORE_PORT" -lt 1 ] || [ "$TB_CORE_PORT" -gt 65535 ]; then
    echo "DEPLOY FAIL: TB_CORE_PORT must be a valid TCP port (got '$TB_CORE_PORT')" >&2
    exit 2
  fi
fi

if [ "$HEALTH_RETRIES" -lt 1 ]; then
  echo "DEPLOY FAIL: TB_HEALTH_RETRIES must be >= 1" >&2
  exit 2
fi

if [ "$SIDECAR_HEALTH_RETRIES" -lt 1 ]; then
  echo "DEPLOY FAIL: TB_SIDECAR_HEALTH_RETRIES must be >= 1" >&2
  exit 2
fi

if [ "$HEALTH_TIMEOUT" -lt 1 ]; then
  echo "DEPLOY FAIL: TB_HEALTH_TIMEOUT must be >= 1" >&2
  exit 2
fi

if [ "$WARM_TIMEOUT" -lt 1 ]; then
  echo "DEPLOY FAIL: TB_WARM_TIMEOUT must be >= 1" >&2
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
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-1}"

is_refresh_active() {
  local states=""
  local line=""
  states="$("$SYSTEMCTL_BIN" is-active "${REFRESH_SERVICES[@]}" 2>/dev/null || true)"
  while IFS= read -r line; do
    case "$line" in
      active|activating|reloading|deactivating) return 0 ;;
    esac
  done <<< "$states"
  return 1
}

wait_for_refresh_idle() {
  local elapsed=0
  while is_refresh_active; do
    if [ "$elapsed" -ge "$REFRESH_WAIT_SECONDS" ]; then
      echo "DEPLOY FAIL: ${REFRESH_SERVICES[*]} is still active after ${REFRESH_WAIT_SECONDS}s; aborting to avoid DB/refresh contention" >&2
      exit 1
    fi
    echo "[deploy] waiting for ${REFRESH_SERVICES[*]} to finish (${elapsed}s/${REFRESH_WAIT_SECONDS}s)..."
    sleep "$REFRESH_POLL_SECONDS"
    elapsed=$((elapsed + REFRESH_POLL_SECONDS))
  done
}

run_privileged() {
  if [ "$USE_SUDO" = "0" ] || [ "$(id -u)" -eq 0 ]; then
    "$@"
  elif [ "$USE_SUDO" = "1" ] || [ ! -t 0 ]; then
    if ! sudo -n "$@"; then
      echo "DEPLOY FAIL: passwordless sudo is not configured for '$*' (see docs/deployment.md)" >&2
      exit 1
    fi
  else
    sudo "$@"
  fi
}

render_and_install_refresh_timers() {
  if [ "$SYNC_TIMERS" = "0" ]; then
    return 0
  fi
  local tmpl_dir="$REPO_ROOT/ops/systemd"
  if [ ! -d "$tmpl_dir" ]; then
    return 0
  fi
  local systemd_path="${TB_SYSTEMD_PATH:-$PATH}"
  mkdir -p "$SYSTEMD_OUT"
  local unit=""
  local rendered_services=()
  local rendered_timers=()
  for unit in \
    tradingboard-server \
    tradingboard-refresh \
    tradingboard-refresh-catchup \
    tradingboard-refresh-weekly
  do
    if [ -f "$tmpl_dir/${unit}.service.tmpl" ]; then
      sed -e "s#__REPO__#$REPO_ROOT#g" \
          -e "s#__USER__#$SYSTEMD_USER#g" \
          -e "s#__PATH__#$systemd_path#g" \
          "$tmpl_dir/${unit}.service.tmpl" > "$SYSTEMD_OUT/${unit}.service"
      rendered_services+=("${unit}.service")
    fi
    if [ -f "$tmpl_dir/${unit}.timer" ]; then
      cp "$tmpl_dir/${unit}.timer" "$SYSTEMD_OUT/${unit}.timer"
      rendered_timers+=("${unit}.timer")
    fi
  done

  if [ "${#rendered_services[@]}" -eq 0 ] && [ "${#rendered_timers[@]}" -eq 0 ]; then
    return 0
  fi
  if [ ! -d "$SYSTEMD_DIR" ]; then
    return 0
  fi
  if [ "$SYNC_TIMERS" != "1" ] && [ "$USE_SUDO" != "0" ] && [ "$(id -u)" -ne 0 ]; then
    if ! sudo -n true 2>/dev/null; then
      echo "[deploy] skipping systemd unit/timer install (no non-interactive sudo)"
      return 0
    fi
  fi
  echo "[deploy] installing TradingBoard systemd units into $SYSTEMD_DIR..."
  local file=""
  for file in "${rendered_services[@]}" "${rendered_timers[@]}"; do
    run_privileged install -m 0644 "$SYSTEMD_OUT/$file" "$SYSTEMD_DIR/$file"
  done
  run_privileged "$SYSTEMCTL_BIN" daemon-reload
  if [ "${#rendered_timers[@]}" -gt 0 ]; then
    run_privileged "$SYSTEMCTL_BIN" enable --now "${rendered_timers[@]}"
  fi
}

harden_sensitive_permissions() {
  local target=""
  for target in \
    "$REPO_ROOT/.env" \
    "$DB_PATH" \
    "${DB_PATH}-wal" \
    "${DB_PATH}-shm"
  do
    if [ -f "$target" ]; then
      chmod 600 "$target"
    fi
  done
}

restart_server() {
  run_privileged "$SYSTEMCTL_BIN" restart "$SERVER_SERVICE"
}

unit_file_exists() {
  local unit="$1"
  [ -f "$SYSTEMD_DIR/$unit" ]
}

is_unit_active() {
  local unit="$1"
  local st=""
  st="$("$SYSTEMCTL_BIN" is-active "$unit" 2>/dev/null || true)"
  [ "$st" = "active" ]
}

is_sidecar_installed_and_enabled() {
  if ! unit_file_exists "$SIDECAR_SERVICE"; then
    return 1
  fi
  if "$SYSTEMCTL_BIN" is-enabled "$SIDECAR_SERVICE" >/dev/null 2>&1; then
    return 0
  fi
  is_unit_active "$SIDECAR_SERVICE"
}

resolve_core_port_and_urls() {
  if [ -z "${TB_CORE_PORT:-}" ]; then
    if unit_file_exists "$CADDY_SERVICE" && is_unit_active "$CADDY_SERVICE"; then
      CORE_PORT="4202"
    else
      CORE_PORT="4200"
    fi
  else
    CORE_PORT="$TB_CORE_PORT"
  fi
  HEALTH_URL="${TB_HEALTH_URL:-http://127.0.0.1:${CORE_PORT}/api/screens/market}"
  WARM_BASE="${TB_WARM_BASE:-http://127.0.0.1:${CORE_PORT}}"
}

restart_and_probe_sidecar() {
  if ! is_sidecar_installed_and_enabled; then
    return 0
  fi
  echo "[deploy] restarting $SIDECAR_SERVICE..."
  run_privileged "$SYSTEMCTL_BIN" restart "$SIDECAR_SERVICE"

  local s_attempt=1
  local body=""
  while [ "$s_attempt" -le "$SIDECAR_HEALTH_RETRIES" ]; do
    if body="$("$CURL_BIN" -sf --max-time "$HEALTH_TIMEOUT" "$SIDECAR_HEALTH_URL" 2>/dev/null)"; then
      if printf '%s' "$body" | grep -qE '"deepseek_configured"[[:space:]]*:[[:space:]]*false'; then
        echo "[deploy] WARN: $SIDECAR_SERVICE is live ($SIDECAR_HEALTH_URL HTTP 200) but deepseek_configured=false (non-fatal; configure DEEPSEEK_KEY_FILE to enable LLM synthesis)" >&2
      fi
      if printf '%s' "$body" | grep -qE '"tb_reachable"[[:space:]]*:[[:space:]]*false'; then
        echo "[deploy] WARN: $SIDECAR_SERVICE reported tb_reachable=false (check TB_API_URL / TB_AGENT_TOKEN in sidecar.env)" >&2
      fi
      echo "[deploy] $SIDECAR_SERVICE healthy ($SIDECAR_HEALTH_URL HTTP 200 on attempt $s_attempt/$SIDECAR_HEALTH_RETRIES)"
      return 0
    fi
    if [ "$s_attempt" -lt "$SIDECAR_HEALTH_RETRIES" ]; then
      sleep "$HEALTH_SLEEP"
    fi
    s_attempt=$((s_attempt + 1))
  done

  echo "DEPLOY FAIL: $SIDECAR_SERVICE did not return HTTP 200 at $SIDECAR_HEALTH_URL after $SIDECAR_HEALTH_RETRIES attempts (check 'journalctl -u $SIDECAR_SERVICE -n 50')" >&2
  exit 1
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

# Ensure catchup & weekly refresh systemd units/timers are rendered and installed alongside daily.
render_and_install_refresh_timers

# Re-check refresh services in case a timer fired during dependency sync / build.
wait_for_refresh_idle

prune_backups() {
  local backup_dir="$REPO_ROOT/data/backups"
  if [ ! -d "$backup_dir" ]; then
    return 0
  fi
  shopt -s nullglob
  local existing=("$backup_dir"/*.sqlite)
  shopt -u nullglob
  if [ "${#existing[@]}" -gt "$TB_BACKUP_MAX_KEEP" ]; then
    local idx=0
    local f=""
    while IFS= read -r f; do
      if [ -z "$f" ]; then
        continue
      fi
      idx=$((idx + 1))
      if [ "$idx" -gt "$TB_BACKUP_MAX_KEEP" ]; then
        rm -f "$f" || true
      fi
    done < <(ls -1t "${existing[@]}" 2>/dev/null || true)
  fi
}

# --- Pre-restart backup, offline DB migration & sensitive file permission hardening ---
mkdir -p "$REPO_ROOT/data/backups"
free_mb="$(df -Pm "$REPO_ROOT/data" 2>/dev/null | awk 'NR==2 {print $4}' || true)"
if [[ "$free_mb" =~ ^[0-9]+$ ]] && [ "$free_mb" -lt "$TB_BACKUP_MIN_FREE_MB" ]; then
  echo "[deploy] WARN: skipping make backup due to low free disk (${free_mb}MB < ${TB_BACKUP_MIN_FREE_MB}MB)" >&2
else
  echo "[deploy] creating pre-migration SQLite backup..."
  "$MAKE_BIN" backup
fi
prune_backups

if [ -d "$REPO_ROOT/backend" ]; then
  if ! command -v "$UV_BIN" >/dev/null 2>&1; then
    echo "DEPLOY FAIL: '$UV_BIN' not found for offline database migration" >&2
    exit 1
  fi
  echo "[deploy] running offline database migration (init_db) before server restart..."
  (cd "$REPO_ROOT/backend" && "$UV_BIN" run python -c "from app.db import init_db; init_db()")
fi

harden_sensitive_permissions

# --- Guardrail 3: restart live service and verify HTTP 200 on loopback ---
resolve_core_port_and_urls
echo "[deploy] restarting $SERVER_SERVICE (core loopback port: $CORE_PORT)..."
restart_server

attempt=1
while [ "$attempt" -le "$HEALTH_RETRIES" ]; do
  if "$CURL_BIN" -sf --max-time "$HEALTH_TIMEOUT" "$HEALTH_URL" >/dev/null; then
    if [ "$SKIP_WARM" != "1" ] && [ -d "$REPO_ROOT/backend" ] && command -v "$UV_BIN" >/dev/null 2>&1; then
      echo "[deploy] warming live screen cache & persisting snapshots ($WARM_BASE)..."
      if ! (cd "$REPO_ROOT/backend" && "$UV_BIN" run tb warm --base "$WARM_BASE" --timeout "$WARM_TIMEOUT" --persist-snapshots --format json >/dev/null); then
        echo "[deploy] WARN: post-deploy tb warm failed or timed out (non-fatal; server is live)" >&2
      fi
    fi
    restart_and_probe_sidecar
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
