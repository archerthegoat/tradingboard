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

SCRIPT_SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
REPO_ROOT="${TB_REPO_ROOT:-$(cd "$(dirname "$SCRIPT_SELF")/../.." && pwd)}"
LOG_FILE="${TB_REFRESH_LOG:-$REPO_ROOT/data/logs/refresh.log}"
LOCK_FILE="${TB_REFRESH_LOCK:-$REPO_ROOT/data/logs/refresh.lock}"
LOCK_WAIT_SECONDS="${TB_REFRESH_LOCK_WAIT_SECONDS:-0}"
RETENTION_DAYS="${TB_BACKUP_RETENTION_DAYS:-14}"
TB_BACKUP_MAX_KEEP="${TB_BACKUP_MAX_KEEP:-5}"
TB_BACKUP_MIN_FREE_MB="${TB_BACKUP_MIN_FREE_MB:-3072}"
REFRESH_MODE="${TB_REFRESH_MODE:-eod}"
SPX_SOURCE="${TB_SPX_SOURCE:-}"
MAKE_BIN="${TB_MAKE_BIN:-make}"
GCLOUD_BIN="${TB_GCLOUD_BIN:-gcloud}"
UV_BIN="${TB_UV_BIN:-uv}"
FLOCK_BIN="${TB_FLOCK_BIN:-flock}"
PYTHON_BIN="${TB_PYTHON_BIN:-python3}"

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

if ! [[ "$TB_BACKUP_MAX_KEEP" =~ ^[0-9]+$ ]]; then
  echo "error: TB_BACKUP_MAX_KEEP must be a non-negative integer (got '$TB_BACKUP_MAX_KEEP')" >&2
  exit 2
fi

if ! [[ "$TB_BACKUP_MIN_FREE_MB" =~ ^[0-9]+$ ]]; then
  echo "error: TB_BACKUP_MIN_FREE_MB must be a non-negative integer (got '$TB_BACKUP_MIN_FREE_MB')" >&2
  exit 2
fi

if ! [[ "$LOCK_WAIT_SECONDS" =~ ^[0-9]+$ ]]; then
  echo "error: TB_REFRESH_LOCK_WAIT_SECONDS must be a non-negative integer (got '$LOCK_WAIT_SECONDS')" >&2
  exit 2
fi

if [ -d "$HOME/.local/bin" ]; then
  export PATH="$HOME/.local/bin:$PATH"
fi

export UV_PYTHON_PREFERENCE="${UV_PYTHON_PREFERENCE:-managed}"
export LONGBRIDGE_REGION="${LONGBRIDGE_REGION:-global}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-1}"

if [ -f "$REPO_ROOT/.env" ]; then
  for ds_key_name in DEEPSEEK_API_KEY DEEPSEEK_KEY_FILE DEEPSEEK_API_BASE; do
    if [ -z "${!ds_key_name:-}" ]; then
      ds_env_val="$(grep -E "^[[:space:]]*${ds_key_name}[[:space:]]*=" "$REPO_ROOT/.env" | tail -n 1 | cut -d= -f2- | sed -E 's/#.*$//; s/^[[:space:]]+//; s/[[:space:]]+$//; s/^["'\''](.*)["'\'']$/\1/' | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')"
      if [ -n "$ds_env_val" ]; then
        export "${ds_key_name}=${ds_env_val}"
      fi
    fi
  done
fi

cd "$REPO_ROOT" || exit 1
mkdir -p "$(dirname "$LOG_FILE")" "$(dirname "$LOCK_FILE")" data/logs data/backups || exit 1

if [ "${TB_REFRESH_LOCK_HELD:-0}" != "1" ]; then
  if command -v "$FLOCK_BIN" >/dev/null 2>&1; then
    exec 9>"$LOCK_FILE"
    flock_rc=0
    if [ "$LOCK_WAIT_SECONDS" -eq 0 ]; then
      "$FLOCK_BIN" -n 9 || flock_rc=$?
    else
      "$FLOCK_BIN" -w "$LOCK_WAIT_SECONDS" 9 || flock_rc=$?
    fi
    if [ "$flock_rc" -ne 0 ]; then
      echo "WARN: refresh lock busy ($LOCK_FILE); skipping overlapping mode=$REFRESH_MODE $(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$LOG_FILE"
      exit 0
    fi
    export TB_REFRESH_LOCK_HELD=1
  elif command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    exec "$PYTHON_BIN" - "$LOCK_FILE" "$LOCK_WAIT_SECONDS" "$LOG_FILE" "$REFRESH_MODE" "$SCRIPT_SELF" "$@" <<'PYEOF'
import fcntl, os, subprocess, sys, time
lock_path, wait_s, log_path, mode, script_path = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
extra_args = sys.argv[6:]
deadline = time.monotonic() + wait_s
fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
acquired = False
while True:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        acquired = True
        break
    except BlockingIOError:
        if time.monotonic() >= deadline:
            break
        time.sleep(0.1)
if not acquired:
    os.close(fd)
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(f"WARN: refresh lock busy ({lock_path}); skipping overlapping mode={mode}\n")
    sys.exit(0)
env = dict(os.environ)
env["TB_REFRESH_LOCK_HELD"] = "1"
res = subprocess.run(["/bin/bash", script_path, *extra_args], env=env, close_fds=False)
os.close(fd)
sys.exit(res.returncode)
PYEOF
  fi
fi

sync_dividends() {
  if [ "${TB_SKIP_DIVIDENDS:-0}" != "1" ]; then
    if command -v "$UV_BIN" >/dev/null 2>&1; then
      local div_rc=0
      "$UV_BIN" run --project "$REPO_ROOT/backend" python -m scripts.refresh --dividends || div_rc=$?
      if [ "$div_rc" -ne 0 ]; then
        echo "WARN: dividends sync exited with $div_rc (non-fatal; daily bars preserved)"
      fi
    else
      echo "WARN: $UV_BIN is unavailable; skipping post-bars dividends sync"
    fi
  fi
}

sync_macro_intel() {
  if [ "${TB_SKIP_MACRO_INTEL:-0}" != "1" ]; then
    if command -v "$UV_BIN" >/dev/null 2>&1; then
      local mi_rc=0
      "$UV_BIN" run --project "$REPO_ROOT/backend" python -m scripts.refresh --macro-intel || mi_rc=$?
      if [ "$mi_rc" -ne 0 ]; then
        echo "WARN: macro-intel sync exited with $mi_rc (non-fatal; core data preserved)"
      fi
    else
      echo "WARN: $UV_BIN is unavailable; skipping macro-intel supplemental sync"
    fi
  fi
}

warm_cache() {
  if [ "${TB_SKIP_WARM:-0}" != "1" ]; then
    local warm_base="${TB_WARM_BASE:-http://127.0.0.1:4200}"
    local warm_json_tmp="$REPO_ROOT/data/logs/last-warm.json.tmp"
    local warm_json_out="$REPO_ROOT/data/logs/last-warm.json"
    if command -v "$UV_BIN" >/dev/null 2>&1; then
      local warm_rc=0
      "$UV_BIN" run --project "$REPO_ROOT/backend" tb warm --base "$warm_base" --persist-snapshots --format json > "$warm_json_tmp" || warm_rc=$?
      if [ "$warm_rc" -eq 0 ] && [ -s "$warm_json_tmp" ]; then
        mv -f "$warm_json_tmp" "$warm_json_out"
        if command -v "$PYTHON_BIN" >/dev/null 2>&1; then
          "$PYTHON_BIN" - "$warm_json_out" <<'PYEOF' || echo "INFO: tb warm ok (json saved to last-warm.json)"
import json, sys
from pathlib import Path
try:
    payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    data = payload.get("data") if isinstance(payload, dict) else {}
    screens = data.get("screens") if isinstance(data, dict) else []
    total_ms = data.get("total_ms") if isinstance(data, dict) else None
    gen = data.get("generation") if isinstance(data, dict) else None
    print(f"INFO: tb warm ok gen={gen} screens={len(screens)} total_ms={total_ms}")
except Exception:
    print("INFO: tb warm ok (json saved to last-warm.json)")
PYEOF
        else
          echo "INFO: tb warm ok (json saved to last-warm.json)"
        fi
      else
        rm -f "$warm_json_tmp"
        echo "WARN: tb warm exited with $warm_rc (non-fatal)"
      fi
    else
      echo "WARN: $UV_BIN is unavailable; skipping post-refresh cache warm"
    fi
    curl -fsS --max-time 30 -X POST -H "Content-Type: application/json" -d '{}' "http://127.0.0.1:4201/ai/daily-brief/warm" >/dev/null 2>&1 || true
  fi
}

export_telemetry() {
  if [ -n "${TB_TELEMETRY_EXPORT_PATH:-}" ]; then
    if command -v "$PYTHON_BIN" >/dev/null 2>&1; then
      local tel_args=(
        "$REPO_ROOT/scripts/export_sanitized_telemetry.py"
        --db "${TB_DB_PATH:-$REPO_ROOT/data/tradingboard.sqlite}"
        --out "$TB_TELEMETRY_EXPORT_PATH"
      )
      if [ -f "$REPO_ROOT/data/logs/last-warm.json" ]; then
        tel_args+=(--latency-log "$REPO_ROOT/data/logs/last-warm.json")
      fi
      if [ -n "${TB_LATENCY_LOG_PATH:-}" ]; then
        tel_args+=(--latency-log "$TB_LATENCY_LOG_PATH")
      fi
      local tel_rc=0
      "$PYTHON_BIN" "${tel_args[@]}" || tel_rc=$?
      if [ "$tel_rc" -ne 0 ]; then
        echo "WARN: sanitized telemetry export exited with $tel_rc (non-fatal)"
      fi
    else
      echo "WARN: $PYTHON_BIN is unavailable; skipping sanitized telemetry export"
    fi
  fi
}

emit_health() {
  local final_rc="${1:-0}"
  local health_dir="${TB_HEALTH_DIR:-}"
  if [ -z "$health_dir" ] || [ ! -d "$health_dir" ] || [ ! -w "$health_dir" ]; then
    return 0
  fi
  if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    return 0
  fi
  local unit_name="tradingboard-refresh"
  if [ "$REFRESH_MODE" = "catchup" ]; then
    unit_name="tradingboard-refresh-catchup"
  elif [ "$REFRESH_MODE" = "weekly" ]; then
    unit_name="tradingboard-refresh-weekly"
  fi
  local out_file="$health_dir/refresh-${REFRESH_MODE}.json"
  "$PYTHON_BIN" - "$out_file" "$unit_name" "$REFRESH_MODE" "$final_rc" <<'PYEOF' || true
import json, os, sys
from datetime import datetime, timezone
from pathlib import Path

out_path = Path(sys.argv[1])
unit_name, mode, rc = sys.argv[2], sys.argv[3], int(sys.argv[4])
now_iso = datetime.now(timezone.utc).isoformat()
last_ok_at = now_iso if rc == 0 else None
if rc != 0 and out_path.is_file():
    try:
        prev = json.loads(out_path.read_text(encoding="utf-8"))
        if isinstance(prev, dict) and prev.get("last_ok_at"):
            last_ok_at = str(prev["last_ok_at"])
        else:
            pass
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        pass
else:
    pass
payload = {
    "schema_version": "tb.unit_health/1",
    "unit": unit_name,
    "status": "ok" if rc == 0 else "failed",
    "exit_code": rc,
    "last_run_at": now_iso,
    "last_ok_at": last_ok_at,
    "summary": f"mode={mode} rc={rc}",
    "error": None if rc == 0 else f"refresh mode={mode} exited with rc={rc}",
    "action_needed_count": 0 if rc == 0 else 1,
}
tmp = out_path.with_suffix(out_path.suffix + ".tmp")
tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
os.chmod(tmp, 0o644)
os.replace(tmp, out_path)
PYEOF
}

prune_backups() {
  local backup_dir="$REPO_ROOT/data/backups"
  if [ ! -d "$backup_dir" ]; then
    return 0
  fi
  find "$backup_dir" -maxdepth 1 -type f -name '*.sqlite' -mtime +"$RETENTION_DAYS" -delete || true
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
    sync_macro_intel
    warm_cache
    export_telemetry
    emit_health "$rc"
    echo "=== refresh-job end mode=$REFRESH_MODE $(date -u +%Y-%m-%dT%H:%M:%SZ) rc=$rc ==="
    return "$rc"
  fi

  if [ "$REFRESH_MODE" = "weekly" ]; then
    "$UV_BIN" run --project "$REPO_ROOT/backend" python -m scripts.refresh --weekly || step_rc=$?
    if [ "$step_rc" -ne 0 ]; then
      echo "WARN: weekly refresh exited with $step_rc"
      rc=$step_rc
    fi
    sync_macro_intel
    warm_cache
    export_telemetry
    emit_health "$rc"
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

  sync_dividends
  sync_macro_intel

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

  local db_file="${TB_DB_PATH:-$REPO_ROOT/data/tradingboard.sqlite}"
  local should_backup=0
  if [ "$rc" -eq 0 ]; then
    should_backup=1
  elif [ -f "$db_file" ]; then
    shopt -s nullglob
    local existing_bks=("$REPO_ROOT"/data/backups/*.sqlite)
    shopt -u nullglob
    if [ "${#existing_bks[@]}" -eq 0 ]; then
      should_backup=1
    else
      local newest_bk=""
      newest_bk="$(ls -1t "${existing_bks[@]}" 2>/dev/null | head -n 1)"
      if [ -n "$newest_bk" ] && [ "$db_file" -nt "$newest_bk" ]; then
        should_backup=1
      fi
    fi
  fi

  if [ "$should_backup" -eq 0 ]; then
    echo "WARN: skipping make backup because earlier EOD step failed (rc=$rc)"
  else
    local free_mb=""
    free_mb="$(df -Pm "$REPO_ROOT/data" 2>/dev/null | awk 'NR==2 {print $4}' || true)"
    if [[ "$free_mb" =~ ^[0-9]+$ ]] && [ "$free_mb" -lt "$TB_BACKUP_MIN_FREE_MB" ]; then
      echo "WARN: skipping make backup due to low free disk (${free_mb}MB < ${TB_BACKUP_MIN_FREE_MB}MB)"
    else
      step_rc=0
      "$MAKE_BIN" backup || step_rc=$?
      if [ "$step_rc" -ne 0 ]; then
        echo "WARN: make backup exited with $step_rc"
        rc=$step_rc
      fi
    fi
  fi

  prune_backups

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

  export_telemetry
  emit_health "$rc"

  echo "=== refresh-job end mode=$REFRESH_MODE $(date -u +%Y-%m-%dT%H:%M:%SZ) rc=$rc ==="
  return "$rc"
}

run_all >> "$LOG_FILE" 2>&1
