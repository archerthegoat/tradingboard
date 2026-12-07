#!/usr/bin/env bash
# Scheduled refresh runner invoked by tradingboard-refresh.service,
# tradingboard-refresh-catchup.service, and tradingboard-refresh-weekly.service.
# Default mode (`TB_REFRESH_MODE=eod`):
#   make refresh -> make refresh-spx SOURCE=yahoo ->
#   optional daily watchlist EDGAR check (when SEC_USER_AGENT is set) ->
#   make backup -> 14-day local backup pruning -> non-fatal tb warm -> optional GCS upload.
# Catch-up mode (`TB_REFRESH_MODE=catchup`):
#   uv run --project backend python -m scripts.refresh --catchup -> non-fatal tb warm.
# Weekly mode (`TB_REFRESH_MODE=weekly`):
#   uv run --project backend python -m scripts.refresh --weekly -> non-fatal tb warm.
set -uo pipefail

REPO_ROOT="${TB_REPO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
LOG_FILE="${TB_REFRESH_LOG:-$REPO_ROOT/data/logs/refresh.log}"
RETENTION_DAYS="${TB_BACKUP_RETENTION_DAYS:-14}"
REFRESH_MODE="${TB_REFRESH_MODE:-eod}"
SPX_SOURCE="${TB_SPX_SOURCE:-}"
MAKE_BIN="${TB_MAKE_BIN:-make}"
GCLOUD_BIN="${TB_GCLOUD_BIN:-gcloud}"
UV_BIN="${TB_UV_BIN:-uv}"

if [ -z "$SPX_SOURCE" ]; then
  has_massive_key=0
  if [ -n "${MASSIVE_API_KEY:-}" ] || [ -n "${POLYGON_API_KEY:-}" ]; then
    has_massive_key=1
  elif [ -f "$REPO_ROOT/.env" ]; then
    for key_name in MASSIVE_API_KEY POLYGON_API_KEY; do
      env_val=""
      env_val="$(grep -E "^[[:space:]]*${key_name}[[:space:]]*=" "$REPO_ROOT/.env" | tail -n 1 | cut -d= -f2- | sed -E 's/#.*$//; s/^[[:space:]]+//; s/[[:space:]]+$//; s/^["'\''](.*)["'\'']$/\1/' | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')"
      if [ -n "$env_val" ]; then
        has_massive_key=1
        break
      fi
    done
  fi
  if [ "$has_massive_key" -eq 1 ]; then
    SPX_SOURCE="massive"
  else
    SPX_SOURCE="yahoo"
  fi
fi

if ! [[ "$RETENTION_DAYS" =~ ^[0-9]+$ ]]; then
  echo "error: TB_BACKUP_RETENTION_DAYS must be a non-negative integer (got '$RETENTION_DAYS')" >&2
  exit 2
fi

if [ -d "$HOME/.local/bin" ]; then
  export PATH="$HOME/.local/bin:$PATH"
fi

export UV_PYTHON_PREFERENCE="${UV_PYTHON_PREFERENCE:-managed}"
export LONGBRIDGE_REGION="${LONGBRIDGE_REGION:-global}"

cd "$REPO_ROOT" || exit 1
mkdir -p "$(dirname "$LOG_FILE")" data/logs data/backups || exit 1

warm_cache() {
  if [ "${TB_SKIP_WARM:-0}" != "1" ]; then
    local warm_base="${TB_WARM_BASE:-http://127.0.0.1:4200}"
    if command -v "$UV_BIN" >/dev/null 2>&1; then
      local warm_rc=0
      "$UV_BIN" run --project "$REPO_ROOT/backend" tb warm --base "$warm_base" --format md || warm_rc=$?
      if [ "$warm_rc" -ne 0 ]; then
        echo "WARN: tb warm exited with $warm_rc (non-fatal)"
      fi
    else
      echo "WARN: $UV_BIN is unavailable; skipping post-refresh cache warm"
    fi
  fi
}

run_all() {
  local rc=0
  local step_rc=0

  echo "=== refresh-job start mode=$REFRESH_MODE $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="

  if [ "$REFRESH_MODE" = "catchup" ]; then
    "$UV_BIN" run --project "$REPO_ROOT/backend" python -m scripts.refresh --catchup || step_rc=$?
    if [ "$step_rc" -ne 0 ]; then
      echo "WARN: catchup refresh exited with $step_rc"
      rc=$step_rc
    fi
    warm_cache
    echo "=== refresh-job end mode=$REFRESH_MODE $(date -u +%Y-%m-%dT%H:%M:%SZ) rc=$rc ==="
    return "$rc"
  fi

  if [ "$REFRESH_MODE" = "weekly" ]; then
    "$UV_BIN" run --project "$REPO_ROOT/backend" python -m scripts.refresh --weekly || step_rc=$?
    if [ "$step_rc" -ne 0 ]; then
      echo "WARN: weekly refresh exited with $step_rc"
      rc=$step_rc
    fi
    warm_cache
    echo "=== refresh-job end mode=$REFRESH_MODE $(date -u +%Y-%m-%dT%H:%M:%SZ) rc=$rc ==="
    return "$rc"
  fi

  "$MAKE_BIN" refresh || step_rc=$?
  if [ "$step_rc" -ne 0 ]; then
    echo "WARN: make refresh exited with $step_rc"
    rc=$step_rc
  fi

  step_rc=0
  "$MAKE_BIN" refresh-spx SOURCE="$SPX_SOURCE" || step_rc=$?
  if [ "$step_rc" -ne 0 ]; then
    echo "WARN: make refresh-spx SOURCE=$SPX_SOURCE exited with $step_rc"
    rc=$step_rc
  fi

  local has_sec_ua=0
  if [ -n "${SEC_USER_AGENT:-}" ]; then
    has_sec_ua=1
  elif [ -f "$REPO_ROOT/.env" ]; then
    local env_ua=""
    env_ua="$(grep -E '^[[:space:]]*SEC_USER_AGENT[[:space:]]*=' "$REPO_ROOT/.env" | tail -n 1 | cut -d= -f2- | sed -E 's/#.*$//; s/^[[:space:]]+//; s/[[:space:]]+$//; s/^["'\''](.*)["'\'']$/\1/' | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')"
    if [ -n "$env_ua" ]; then
      has_sec_ua=1
    fi
  fi

  if [ "$has_sec_ua" -eq 1 ] && [ "${TB_SKIP_FUNDAMENTALS:-0}" != "1" ]; then
    step_rc=0
    "$MAKE_BIN" refresh-fundamentals || step_rc=$?
    if [ "$step_rc" -ne 0 ]; then
      echo "WARN: make refresh-fundamentals exited with $step_rc"
      rc=$step_rc
    fi
  else
    echo "INFO: SEC_USER_AGENT unset (or TB_SKIP_FUNDAMENTALS=1); skipping daily EDGAR watchlist check"
  fi

  step_rc=0
  "$MAKE_BIN" backup || step_rc=$?
  if [ "$step_rc" -ne 0 ]; then
    echo "WARN: make backup exited with $step_rc"
    rc=$step_rc
  fi

  find "$REPO_ROOT/data/backups" -maxdepth 1 -type f -name '*.sqlite' -mtime +"$RETENTION_DAYS" -delete || true

  warm_cache

  if [ -n "${TB_GCS_BACKUP_BUCKET:-}" ]; then
    shopt -s nullglob
    local backups=("$REPO_ROOT"/data/backups/*.sqlite)
    shopt -u nullglob
    local latest=""
    if [ "${#backups[@]}" -gt 0 ]; then
      latest="$(ls -1t "${backups[@]}" | head -n 1)"
    fi
    if [ -n "$latest" ] && command -v "$GCLOUD_BIN" >/dev/null 2>&1; then
      local bucket="${TB_GCS_BACKUP_BUCKET%/}"
      step_rc=0
      "$GCLOUD_BIN" storage cp "$latest" "$bucket/" || step_rc=$?
      if [ "$step_rc" -ne 0 ]; then
        echo "WARN: gcloud storage cp failed with $step_rc"
        rc=$step_rc
      fi
    elif [ -n "$latest" ]; then
      echo "WARN: TB_GCS_BACKUP_BUCKET is set but $GCLOUD_BIN is unavailable; skipping upload"
    fi
  fi

  echo "=== refresh-job end mode=$REFRESH_MODE $(date -u +%Y-%m-%dT%H:%M:%SZ) rc=$rc ==="
  return "$rc"
}

run_all >> "$LOG_FILE" 2>&1
