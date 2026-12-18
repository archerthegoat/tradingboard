#!/usr/bin/env bash
# Idempotent Linux systemd installer for the TradingBoard Isolated DeepSeek Sidecar,
# optional Single-Port Loopback Caddy Reverse Proxy (`--with-caddy`), and optional
# Weekday Pre-Market SMTP/Gmail Digest Timer (`--with-digest`).
#
# Hard security & physical isolation invariants:
#   - Extracts ONLY `TB_AGENT_TOKEN` from Core `.env` into `chmod 600` `<state-dir>/sidecar.env`
#     when missing; NEVER copies `TB_HUMAN_TOKEN`, `TB_WRITE_TOKEN`, `GITHUB_TOKEN`, or `GH_TOKEN`.
#   - Refuses to proceed fail-closed if an existing `sidecar.env` contains privileged tokens.
#   - Creates state/cache/inbox/uv-cache directories with `chmod 700`.
#   - With `--with-caddy`, shifts Core to `127.0.0.1:4202` via systemd drop-in and binds Caddy
#     strictly to loopback `127.0.0.1:4200` (auto_https off, zero public ports, zero auth headers).
set -euo pipefail

REPO_ROOT="${TB_REPO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
STATE_DIR="${TB_SIDECAR_STATE_DIR:-/var/lib/tradingboard-sidecar}"
SYSTEMD_OUT="${TB_SYSTEMD_OUT:-$REPO_ROOT/data/systemd}"
SYSTEMD_DIR="${TB_SYSTEMD_DIR:-/etc/systemd/system}"
SYSTEMD_USER="${TB_SIDECAR_USER:-$(id -un)}"
CORE_ENV_FILE="${TB_CORE_ENV_FILE:-$REPO_ROOT/.env}"
SIDECAR_URL="${TB_SIDECAR_URL:-http://127.0.0.1:4201}"
USE_SUDO="${TB_USE_SUDO:-auto}"
SYSTEMCTL_BIN="${TB_SYSTEMCTL_BIN:-systemctl}"
CADDY_BIN="${TB_CADDY_BIN:-caddy}"

WITH_CADDY=0
WITH_DIGEST=0
RENDER_ONLY=0
CORE_PORT_ARG=""

usage() {
  cat <<'EOF'
Usage: scripts/install-sidecar-linux.sh [OPTIONS]

Options:
  --with-caddy        Also install loopback Caddy reverse proxy on 127.0.0.1:4200
                      (routes /ai/* -> :4201 unbuffered SSE, /* -> Core :4202)
  --with-digest       Also install weekday pre-market SMTP/Gmail digest service & timer
  --state-dir PATH    Sidecar state directory (default: /var/lib/tradingboard-sidecar)
  --core-port PORT    Core loopback port (default: 4202 with --with-caddy, else 4200)
  --user USER         Systemd service user (default: current user)
  --render-only       Render unit files and initialize state/env without calling systemctl
  --dry-run           Alias for --render-only
  -h, --help          Show this help message
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --with-caddy)
      WITH_CADDY=1
      shift
      ;;
    --with-digest)
      WITH_DIGEST=1
      shift
      ;;
    --state-dir)
      if [ $# -lt 2 ]; then
        echo "INSTALL FAIL: --state-dir requires a path argument" >&2
        exit 2
      fi
      STATE_DIR="$2"
      shift 2
      ;;
    --core-port)
      if [ $# -lt 2 ]; then
        echo "INSTALL FAIL: --core-port requires a port argument" >&2
        exit 2
      fi
      CORE_PORT_ARG="$2"
      shift 2
      ;;
    --user)
      if [ $# -lt 2 ]; then
        echo "INSTALL FAIL: --user requires a username argument" >&2
        exit 2
      fi
      SYSTEMD_USER="$2"
      shift 2
      ;;
    --render-only|--dry-run)
      RENDER_ONLY=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "INSTALL FAIL: unknown option '$1' (run with --help)" >&2
      exit 2
      ;;
  esac
done

if [ -n "$CORE_PORT_ARG" ]; then
  CORE_PORT="$CORE_PORT_ARG"
elif [ "$WITH_CADDY" -eq 1 ]; then
  CORE_PORT="${TB_CORE_PORT:-4202}"
else
  CORE_PORT="${TB_CORE_PORT:-4200}"
fi

if ! [[ "$CORE_PORT" =~ ^[0-9]+$ ]] || [ "$CORE_PORT" -lt 1 ] || [ "$CORE_PORT" -gt 65535 ]; then
  echo "INSTALL FAIL: --core-port must be an integer between 1 and 65535 (got '$CORE_PORT')" >&2
  exit 2
fi
if [ "$CORE_PORT" -eq 4201 ]; then
  echo "INSTALL FAIL: --core-port cannot be 4201 (reserved for tb-ai-sidecar.service)" >&2
  exit 2
fi
if [ "$WITH_CADDY" -eq 1 ] && [ "$CORE_PORT" -eq 4200 ]; then
  echo "INSTALL FAIL: --core-port cannot be 4200 when --with-caddy binds 127.0.0.1:4200 (use 4202)" >&2
  exit 2
fi
if [ -z "$STATE_DIR" ]; then
  echo "INSTALL FAIL: --state-dir must not be empty" >&2
  exit 2
fi

TB_API_URL_RESOLVED="${TB_API_URL:-http://127.0.0.1:${CORE_PORT}}"

if [ -d "$HOME/.local/bin" ]; then
  export PATH="$HOME/.local/bin:$PATH"
fi
SYSTEMD_PATH="${TB_SYSTEMD_PATH:-$PATH}"

run_privileged() {
  if [ "$USE_SUDO" = "0" ] || [ "$(id -u)" -eq 0 ]; then
    "$@"
  elif [ "$USE_SUDO" = "1" ] || [ ! -t 0 ]; then
    if ! sudo -n "$@"; then
      echo "INSTALL FAIL: passwordless sudo is not configured for '$*'" >&2
      exit 1
    fi
  else
    sudo "$@"
  fi
}

sed_escape() {
  printf '%s' "$1" | sed -e 's/[\\&#]/\\&/g'
}

ensure_state_dir() {
  local dir="$1"
  if [ -d "$dir" ]; then
    if [ -w "$dir" ]; then
      chmod 700 "$dir"
    else
      run_privileged chmod 700 "$dir"
    fi
    return 0
  fi

  local probe="$dir"
  while [ ! -e "$probe" ] && [ "$probe" != "/" ] && [ "$probe" != "." ]; do
    probe="$(dirname "$probe")"
  done
  if [ -w "$probe" ]; then
    mkdir -p "$dir"
    chmod 700 "$dir"
  else
    run_privileged install -d -m 0700 -o "$SYSTEMD_USER" "$dir"
  fi
}

extract_agent_token_from_env() {
  local env_file="$1"
  if [ ! -f "$env_file" ]; then
    return 0
  fi
  local line=""
  local val=""
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    line="${line#"${line%%[![:space:]]*}"}"
    case "$line" in
      ""|\#*) continue ;;
      export\ *)
        line="${line#export }"
        line="${line#"${line%%[![:space:]]*}"}"
        ;;
    esac
    # Strictly extract ONLY TB_AGENT_TOKEN — NEVER TB_HUMAN_TOKEN or TB_WRITE_TOKEN.
    case "$line" in
      TB_AGENT_TOKEN=*)
        val="${line#TB_AGENT_TOKEN=}"
        val="${val#"${val%%[![:space:]]*}"}"
        val="${val%"${val##*[![:space:]]}"}"
        if [[ "$val" == \"*\" && ${#val} -ge 2 ]]; then
          val="${val:1:${#val}-2}"
        elif [[ "$val" == \'*\' && ${#val} -ge 2 ]]; then
          val="${val:1:${#val}-2}"
        fi
        printf '%s' "$val"
        return 0
        ;;
    esac
  done < "$env_file"
}

assert_no_forbidden_env_keys() {
  local target_file="$1"
  local line=""
  local key=""
  local val=""
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    line="${line#"${line%%[![:space:]]*}"}"
    case "$line" in
      ""|\#*) continue ;;
      export\ *)
        line="${line#export }"
        line="${line#"${line%%[![:space:]]*}"}"
        ;;
    esac
    case "$line" in
      *=*)
        key="${line%%=*}"
        key="${key%"${key##*[![:space:]]}"}"
        val="${line#*=}"
        val="${val#"${val%%[![:space:]]*}"}"
        val="${val%"${val##*[![:space:]]}"}"
        case "$key" in
          TB_HUMAN_TOKEN|TB_WRITE_TOKEN|GITHUB_TOKEN|GH_TOKEN)
            if [ -n "$val" ] && [ "$val" != '""' ] && [ "$val" != "''" ]; then
              echo "INSTALL FAIL: forbidden privileged token '$key' found in $target_file; remove it immediately" >&2
              exit 1
            fi
            ;;
        esac
        ;;
    esac
  done < "$target_file"
}

write_state_file() {
  local dest="$1"
  local mode="$2"
  local tmp_src="$3"
  local parent=""
  parent="$(dirname "$dest")"
  if [ -w "$parent" ] && { [ ! -e "$dest" ] || [ -w "$dest" ]; }; then
    install -m "$mode" "$tmp_src" "$dest"
  else
    run_privileged install -m "$mode" -o "$SYSTEMD_USER" "$tmp_src" "$dest"
  fi
}

# 1. Create isolated state/cache/inbox/uv-cache directories (chmod 700).
echo "[sidecar-install] initializing state directories under $STATE_DIR (chmod 700)..."
ensure_state_dir "$STATE_DIR"
ensure_state_dir "$STATE_DIR/cache"
ensure_state_dir "$STATE_DIR/inbox"
ensure_state_dir "$STATE_DIR/uv-cache"
if [ "$WITH_CADDY" -eq 1 ]; then
  ensure_state_dir "$STATE_DIR/caddy"
  ensure_state_dir "$STATE_DIR/caddy/data"
  ensure_state_dir "$STATE_DIR/caddy/config"
fi

# 2. Initialize chmod 600 <state-dir>/sidecar.env if missing (ONLY TB_AGENT_TOKEN, never human/write tokens).
SIDECAR_ENV_FILE="$STATE_DIR/sidecar.env"
TMP_WORK="$(mktemp -d)"
trap 'rm -rf "$TMP_WORK"' EXIT

if [ -f "$SIDECAR_ENV_FILE" ]; then
  if [ -w "$SIDECAR_ENV_FILE" ]; then
    chmod 600 "$SIDECAR_ENV_FILE"
  else
    run_privileged chmod 600 "$SIDECAR_ENV_FILE"
  fi
  assert_no_forbidden_env_keys "$SIDECAR_ENV_FILE"
  echo "[sidecar-install] preserved existing $SIDECAR_ENV_FILE (verified free of privileged tokens)"
else
  AGENT_TOKEN="$(extract_agent_token_from_env "$CORE_ENV_FILE" || true)"
  (
    umask 077
    cat > "$TMP_WORK/sidecar.env" <<EOF
# TradingBoard Isolated Sidecar Environment (chmod 600)
# SECURITY: NEVER place TB_HUMAN_TOKEN, TB_WRITE_TOKEN, GITHUB_TOKEN, or GH_TOKEN here.
TB_AGENT_TOKEN=${AGENT_TOKEN}
DEEPSEEK_KEY_FILE=${STATE_DIR}/deepseek.key
TB_SIDECAR_CACHE_DIR=${STATE_DIR}/cache
TB_RESEARCH_INBOX_DIR=${STATE_DIR}/inbox
# Optional read-only percentage-only holdings overlay (NEVER dollar values or account IDs):
# TB_PRIVATE_HOLDINGS_FILE=${STATE_DIR}/holdings_weights.json
EOF
  )
  write_state_file "$SIDECAR_ENV_FILE" 0600 "$TMP_WORK/sidecar.env"
  if [ -n "$AGENT_TOKEN" ]; then
    echo "[sidecar-install] wrote $SIDECAR_ENV_FILE (chmod 600; extracted TB_AGENT_TOKEN only)"
  else
    echo "[sidecar-install] wrote $SIDECAR_ENV_FILE (chmod 600; TB_AGENT_TOKEN empty — set it if Core auth is enabled)"
  fi
fi

# 3. Render systemd templates (and optional Caddyfile / Core port drop-in).
mkdir -p "$SYSTEMD_OUT"
ESC_USER="$(sed_escape "$SYSTEMD_USER")"
ESC_REPO="$(sed_escape "$REPO_ROOT")"
ESC_STATE="$(sed_escape "$STATE_DIR")"
ESC_TB_URL="$(sed_escape "$TB_API_URL_RESOLVED")"
ESC_SIDECAR_URL="$(sed_escape "$SIDECAR_URL")"
ESC_PATH="$(sed_escape "$SYSTEMD_PATH")"
ESC_CORE_PORT="$(sed_escape "$CORE_PORT")"

SIDECAR_TMPL="$REPO_ROOT/ops/systemd/tb-ai-sidecar.service.tmpl"
if [ ! -f "$SIDECAR_TMPL" ]; then
  echo "INSTALL FAIL: missing template $SIDECAR_TMPL" >&2
  exit 1
fi
sed -e "s#__USER__#${ESC_USER}#g" \
    -e "s#__REPO__#${ESC_REPO}#g" \
    -e "s#__STATE_DIR__#${ESC_STATE}#g" \
    -e "s#__TB_API_URL__#${ESC_TB_URL}#g" \
    -e "s#__PATH__#${ESC_PATH}#g" \
    "$SIDECAR_TMPL" > "$SYSTEMD_OUT/tb-ai-sidecar.service"
echo "[sidecar-install] rendered $SYSTEMD_OUT/tb-ai-sidecar.service"

if [ "$WITH_CADDY" -eq 1 ]; then
  CADDYFILE_TMPL="$REPO_ROOT/ops/caddy/Caddyfile.tmpl"
  CADDY_SVC_TMPL="$REPO_ROOT/ops/systemd/tb-caddy-proxy.service.tmpl"
  if [ ! -f "$CADDYFILE_TMPL" ] || [ ! -f "$CADDY_SVC_TMPL" ]; then
    echo "INSTALL FAIL: missing Caddy templates under ops/caddy/ or ops/systemd/" >&2
    exit 1
  fi
  sed -e "s#__CORE_PORT__#${ESC_CORE_PORT}#g" \
      "$CADDYFILE_TMPL" > "$SYSTEMD_OUT/Caddyfile"
  write_state_file "$STATE_DIR/Caddyfile" 0640 "$SYSTEMD_OUT/Caddyfile"

  sed -e "s#__USER__#${ESC_USER}#g" \
      -e "s#__STATE_DIR__#${ESC_STATE}#g" \
      -e "s#__PATH__#${ESC_PATH}#g" \
      "$CADDY_SVC_TMPL" > "$SYSTEMD_OUT/tb-caddy-proxy.service"

  cat > "$SYSTEMD_OUT/tradingboard-server-caddy-port.conf" <<EOF
# Managed by scripts/install-sidecar-linux.sh --with-caddy
# Shifts TradingBoard Core to loopback 127.0.0.1:${CORE_PORT} behind tb-caddy-proxy.service (127.0.0.1:4200).
[Service]
ExecStart=
ExecStart=/usr/bin/env uv run uvicorn app.main:app --host 127.0.0.1 --port ${CORE_PORT} --timeout-keep-alive 75
EOF
  echo "[sidecar-install] rendered Caddyfile ($STATE_DIR/Caddyfile), tb-caddy-proxy.service, and Core port drop-in (:${CORE_PORT})"
fi

if [ "$WITH_DIGEST" -eq 1 ]; then
  DIGEST_SVC_TMPL="$REPO_ROOT/ops/systemd/tb-daily-digest.service.tmpl"
  DIGEST_TMR_SRC="$REPO_ROOT/ops/systemd/tb-daily-digest.timer"
  if [ ! -f "$DIGEST_SVC_TMPL" ] || [ ! -f "$DIGEST_TMR_SRC" ]; then
    echo "INSTALL FAIL: missing daily digest templates under ops/systemd/" >&2
    exit 1
  fi
  sed -e "s#__USER__#${ESC_USER}#g" \
      -e "s#__REPO__#${ESC_REPO}#g" \
      -e "s#__STATE_DIR__#${ESC_STATE}#g" \
      -e "s#__TB_API_URL__#${ESC_TB_URL}#g" \
      -e "s#__SIDECAR_URL__#${ESC_SIDECAR_URL}#g" \
      -e "s#__PATH__#${ESC_PATH}#g" \
      "$DIGEST_SVC_TMPL" > "$SYSTEMD_OUT/tb-daily-digest.service"
  cp "$DIGEST_TMR_SRC" "$SYSTEMD_OUT/tb-daily-digest.timer"
  echo "[sidecar-install] rendered tb-daily-digest.service and tb-daily-digest.timer"
fi

# 4. Install units into systemd & enable/start unless --render-only.
if [ "$RENDER_ONLY" -eq 1 ]; then
  echo "[sidecar-install] --render-only complete (skipped systemd install & service activation)"
else
  if ! command -v "$SYSTEMCTL_BIN" >/dev/null 2>&1; then
    echo "INSTALL FAIL: '$SYSTEMCTL_BIN' not found (Linux systemd required; pass --render-only to inspect rendered units)" >&2
    exit 1
  fi
  if [ "$WITH_CADDY" -eq 1 ] && ! command -v "$CADDY_BIN" >/dev/null 2>&1; then
    echo "INSTALL FAIL: '$CADDY_BIN' not found; install Caddy first (e.g. 'sudo apt-get update && sudo apt-get install -y caddy')" >&2
    exit 1
  fi

  run_privileged install -d -m 0755 "$SYSTEMD_DIR"
  run_privileged install -m 0644 "$SYSTEMD_OUT/tb-ai-sidecar.service" "$SYSTEMD_DIR/tb-ai-sidecar.service"

  ENABLE_UNITS=("tb-ai-sidecar.service")

  if [ "$WITH_CADDY" -eq 1 ]; then
    run_privileged install -m 0644 "$SYSTEMD_OUT/tb-caddy-proxy.service" "$SYSTEMD_DIR/tb-caddy-proxy.service"
    run_privileged install -d -m 0755 "$SYSTEMD_DIR/tradingboard-server.service.d"
    run_privileged install -m 0644 "$SYSTEMD_OUT/tradingboard-server-caddy-port.conf" \
      "$SYSTEMD_DIR/tradingboard-server.service.d/10-caddy-port.conf"
    ENABLE_UNITS+=("tb-caddy-proxy.service")
  fi

  if [ "$WITH_DIGEST" -eq 1 ]; then
    run_privileged install -m 0644 "$SYSTEMD_OUT/tb-daily-digest.service" "$SYSTEMD_DIR/tb-daily-digest.service"
    run_privileged install -m 0644 "$SYSTEMD_OUT/tb-daily-digest.timer" "$SYSTEMD_DIR/tb-daily-digest.timer"
    ENABLE_UNITS+=("tb-daily-digest.timer")
  fi

  run_privileged "$SYSTEMCTL_BIN" daemon-reload

  # Shift Core off 4200 onto CORE_PORT before starting Caddy on 127.0.0.1:4200.
  if [ "$WITH_CADDY" -eq 1 ] && [ -f "$SYSTEMD_DIR/tradingboard-server.service" ]; then
    echo "[sidecar-install] restarting tradingboard-server.service on 127.0.0.1:${CORE_PORT} before starting Caddy..."
    run_privileged "$SYSTEMCTL_BIN" restart tradingboard-server.service
  fi

  run_privileged "$SYSTEMCTL_BIN" enable --now "${ENABLE_UNITS[@]}"
  echo "[sidecar-install] installed and enabled: ${ENABLE_UNITS[*]}"
fi

# 5. Print exact 1-line next steps for DEEPSEEK_KEY_FILE and smtp.env.
echo ""
echo "Next step (1-line DeepSeek API key setup):"
echo "  (umask 077 && printf '%s\\n' '<YOUR_DEEPSEEK_API_KEY>' > '${STATE_DIR}/deepseek.key') && sudo systemctl restart tb-ai-sidecar.service"
echo ""
echo "Next step (1-line SMTP / Gmail App Password setup for smtp.env):"
echo "  (umask 077 && printf 'TB_SMTP_HOST=smtp.gmail.com\\nTB_SMTP_PORT=587\\nTB_SMTP_USER=sender@example.com\\nTB_SMTP_PASSWORD_FILE=${STATE_DIR}/smtp.pass\\nTB_NOTIFY_TO=recipient@example.com\\n' > '${STATE_DIR}/smtp.env' && printf '%s\\n' 'YOUR-APP-PASSWORD' > '${STATE_DIR}/smtp.pass')"
