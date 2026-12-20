"""Offline tests for v9.0 Single-Port Caddy Topology and Sidecar Installer/Deploy Automation.

Covers (`BARE_IF_LIMIT = 0`, 100% offline mocked shell sandboxes):
1. Caddyfile & hardened systemd unit templates (`Caddyfile.tmpl`, `tb-caddy-proxy.service.tmpl`,
   `tb-ai-sidecar.service.tmpl` `UV_CACHE_DIR` fix).
2. Idempotent `scripts/install-sidecar-linux.sh` (`--with-caddy`, chmod 700/600,
   strict `TB_AGENT_TOKEN`-only extraction, fail-closed rejection of privileged tokens).
3. Backwards-compatible `scripts/deploy-linux.sh` (`CORE_PORT=4202` behind active Caddy,
   post-Core Sidecar restart + `/ai/health` probe with non-fatal `deepseek_configured=false`
   warning and fatal crash check).
4. `Makefile` helper (`sidecar-install`).
5. AST `BARE_IF_LIMIT = 0` & hard open-source privacy hygiene gate.
"""

from __future__ import annotations

import ast
import os
import re
import stat
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install-sidecar-linux.sh"
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy-linux.sh"


def _write_exec(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# ---------------------------------------------------------------------------
# 1. Caddy & Hardened Systemd Templates
# ---------------------------------------------------------------------------


def test_caddy_and_systemd_templates_enforce_loopback_hardening_and_uv_cache():
    caddyfile = (REPO_ROOT / "ops" / "caddy" / "Caddyfile.tmpl").read_text(encoding="utf-8")
    caddy_svc = (REPO_ROOT / "ops" / "systemd" / "tb-caddy-proxy.service.tmpl").read_text(
        encoding="utf-8"
    )
    sidecar_svc = (REPO_ROOT / "ops" / "systemd" / "tb-ai-sidecar.service.tmpl").read_text(
        encoding="utf-8"
    )

    for tok in (
        "auto_https off",
        "admin off",
        "http://:4200",
        "bind 127.0.0.1",
        "handle /ai/*",
        "reverse_proxy 127.0.0.1:4201",
        "flush_interval -1",
        "reverse_proxy 127.0.0.1:__CORE_PORT__",
    ):
        assert tok in caddyfile, f"Missing {tok!r} in Caddyfile.tmpl"
    for forbidden in ("header_up", "Authorization", "X-TB-Human-Token", "X-TB-Agent-Token"):
        assert forbidden not in caddyfile

    for tok in (
        "NoNewPrivileges=true",
        "ProtectSystem=strict",
        "ProtectHome=read-only",
        "PrivateTmp=true",
        "MemoryMax=128M",
        "UMask=0077",
        "XDG_DATA_HOME=__STATE_DIR__/caddy/data",
        "caddy run --config __STATE_DIR__/Caddyfile --adapter caddyfile",
    ):
        assert tok in caddy_svc, f"Missing {tok!r} in tb-caddy-proxy.service.tmpl"

    for tok in (
        "Environment=UV_CACHE_DIR=__STATE_DIR__/uv-cache",
        "Environment=TB_API_URL=__TB_API_URL__",
        "ReadWritePaths=__STATE_DIR__",
        "ProtectSystem=strict",
        "ProtectHome=read-only",
        "NoNewPrivileges=true",
        "--host 127.0.0.1 --port 4201",
    ):
        assert tok in sidecar_svc, f"Missing {tok!r} in tb-ai-sidecar.service.tmpl"


# ---------------------------------------------------------------------------
# 2. Idempotent `scripts/install-sidecar-linux.sh` & Makefile Helpers
# ---------------------------------------------------------------------------


def test_install_sidecar_linux_sandbox_idempotency_and_token_isolation(tmp_path: Path):
    assert os.access(INSTALL_SCRIPT, os.X_OK)
    chk = subprocess.run(["/bin/bash", "-n", str(INSTALL_SCRIPT)], capture_output=True, text=True)
    assert chk.returncode == 0, chk.stderr

    state_dir = tmp_path / "sidecar-state"
    out_dir = tmp_path / "systemd-out"
    systemd_dir = tmp_path / "etc-systemd"
    systemd_dir.mkdir()
    # Pretend Core service is already installed so installer shifts Core off 4200 first.
    (systemd_dir / "tradingboard-server.service").write_text("[Unit]\n", encoding="utf-8")

    core_env = tmp_path / "core.env"
    core_env.write_text(
        "# Core secrets — ONLY TB_AGENT_TOKEN may be copied\n"
        'TB_AGENT_TOKEN="agent-safe-token-123"\n'
        'TB_HUMAN_TOKEN="human-secret-must-never-copy"\n'
        'TB_WRITE_TOKEN="legacy-write-must-never-copy"\n'
        'GITHUB_TOKEN="ghp-must-never-copy"\n'
        'MASSIVE_API_KEY="massive-must-never-copy"\n',
        encoding="utf-8",
    )

    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls_log = tmp_path / "install_calls.log"
    _write_exec(
        stubs / "systemctl",
        f'#!/usr/bin/env bash\necho "systemctl $*" >> "{calls_log}"\nexit 0\n',
    )
    _write_exec(
        stubs / "caddy",
        '#!/usr/bin/env bash\necho "v2.8.4"\nexit 0\n',
    )

    env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TB_REPO_ROOT": str(REPO_ROOT),
        "TB_SYSTEMD_OUT": str(out_dir),
        "TB_SYSTEMD_DIR": str(systemd_dir),
        "TB_CORE_ENV_FILE": str(core_env),
        "TB_SYSTEMCTL_BIN": str(stubs / "systemctl"),
        "TB_CADDY_BIN": str(stubs / "caddy"),
        "TB_USE_SUDO": "0",
    }

    res = subprocess.run(
        [
            "/bin/bash",
            str(INSTALL_SCRIPT),
            "--with-caddy",
            "--state-dir",
            str(state_dir),
            "--user",
            "tbuser",
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert "deepseek.key" in res.stdout
    assert "smtp.env" not in res.stdout

    # Directory permissions strictly 0700.
    for sub in (state_dir, state_dir / "cache", state_dir / "inbox", state_dir / "uv-cache"):
        assert sub.is_dir()
        assert stat.S_IMODE(sub.stat().st_mode) == 0o700

    # `sidecar.env` strictly 0600, contains ONLY TB_AGENT_TOKEN, zero privileged secrets!
    sc_env = state_dir / "sidecar.env"
    assert stat.S_IMODE(sc_env.stat().st_mode) == 0o600
    sc_env_text = sc_env.read_text(encoding="utf-8")
    assert "TB_AGENT_TOKEN=agent-safe-token-123" in sc_env_text
    for leaked in (
        "human-secret-must-never-copy",
        "legacy-write-must-never-copy",
        "ghp-must-never-copy",
        "massive-must-never-copy",
    ):
        assert leaked not in sc_env_text

    # Rendered units contain zero leftover placeholders and route Core on :4202.
    installed_sidecar = (systemd_dir / "tb-ai-sidecar.service").read_text(encoding="utf-8")
    installed_caddy = (systemd_dir / "tb-caddy-proxy.service").read_text(encoding="utf-8")
    installed_caddyfile = (state_dir / "Caddyfile").read_text(encoding="utf-8")
    dropin = (systemd_dir / "tradingboard-server.service.d" / "10-caddy-port.conf").read_text(
        encoding="utf-8"
    )
    for rendered in (installed_sidecar, installed_caddy, installed_caddyfile):
        assert "__USER__" not in rendered
        assert "__REPO__" not in rendered
        assert "__STATE_DIR__" not in rendered
        assert "__TB_API_URL__" not in rendered
        assert "__SIDECAR_URL__" not in rendered
        assert "__CORE_PORT__" not in rendered
        assert "__PATH__" not in rendered

    assert "Environment=TB_API_URL=http://127.0.0.1:4202" in installed_sidecar
    assert f"Environment=UV_CACHE_DIR={state_dir}/uv-cache" in installed_sidecar
    assert "reverse_proxy 127.0.0.1:4202" in installed_caddyfile
    assert "--port 4202" in dropin

    # Core restarted BEFORE Caddy is enabled/started so port 4200 does not collide!
    calls = calls_log.read_text(encoding="utf-8").splitlines()
    idx_reload = calls.index("systemctl daemon-reload")
    idx_core_restart = calls.index("systemctl restart tradingboard-server.service")
    idx_enable = next(i for i, c in enumerate(calls) if c.startswith("systemctl enable --now "))
    assert idx_reload < idx_core_restart < idx_enable
    assert "tb-ai-sidecar.service" in calls[idx_enable]
    assert "tb-caddy-proxy.service" in calls[idx_enable]
    assert "tb-daily-digest.timer" not in calls[idx_enable]

    # Idempotency: user edits to sidecar.env are preserved on second run.
    sc_env.write_text(sc_env_text + "# custom_user_comment\n", encoding="utf-8")
    res2 = subprocess.run(
        [
            "/bin/bash",
            str(INSTALL_SCRIPT),
            "--render-only",
            "--state-dir",
            str(state_dir),
            "--user",
            "tbuser",
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    assert res2.returncode == 0, res2.stderr
    assert "# custom_user_comment" in sc_env.read_text(encoding="utf-8")

    # Fail-closed if a forbidden token is ever placed into sidecar.env!
    sc_env.write_text(sc_env_text + "TB_HUMAN_TOKEN=oops-forbidden\n", encoding="utf-8")
    res_bad = subprocess.run(
        ["/bin/bash", str(INSTALL_SCRIPT), "--render-only", "--state-dir", str(state_dir)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_bad.returncode == 1
    assert "forbidden privileged token" in res_bad.stderr

    # Reject conflicting --with-caddy --core-port 4200.
    res_port = subprocess.run(
        ["/bin/bash", str(INSTALL_SCRIPT), "--with-caddy", "--core-port", "4200", "--render-only"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_port.returncode == 2
    assert "cannot be 4200" in res_port.stderr


def test_makefile_sidecar_install_target():
    res_install = subprocess.run(
        [
            "make",
            "-n",
            "-C",
            str(REPO_ROOT),
            "sidecar-install",
            "WITH_CADDY=1",
            "DRY_RUN=1",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "./scripts/install-sidecar-linux.sh" in res_install.stdout
    assert "--with-caddy" in res_install.stdout
    assert "--with-digest" not in res_install.stdout
    assert "--render-only" in res_install.stdout


# ---------------------------------------------------------------------------
# 3. `scripts/deploy-linux.sh` Caddy Port Detection & Sidecar Restart/Probe
# ---------------------------------------------------------------------------


def _make_v8_deploy_sandbox(
    tmp_path: Path,
    *,
    caddy_active: bool = False,
    sidecar_installed: bool = False,
    sidecar_health_body: str = '{"status":"ok","tb_reachable":true,"deepseek_configured":true}',
    sidecar_health_ok: bool = True,
) -> tuple[Path, dict[str, str]]:
    repo = tmp_path / "repo"
    (repo / "frontend").mkdir(parents=True)
    systemd_dir = tmp_path / "etc-systemd"
    systemd_dir.mkdir()
    if caddy_active:
        (systemd_dir / "tb-caddy-proxy.service").write_text("[Unit]\n", encoding="utf-8")
    else:
        pass
    if sidecar_installed:
        (systemd_dir / "tb-ai-sidecar.service").write_text("[Unit]\n", encoding="utf-8")
    else:
        pass

    log_file = tmp_path / "deploy_calls.log"
    stubs = tmp_path / "bin"
    stubs.mkdir()

    _write_exec(
        stubs / "git",
        f"""#!/usr/bin/env bash
echo "git $*" >> "{log_file}"
case "$1" in
  status) ;;
  rev-parse)
    if [ "$2" = "--abbrev-ref" ]; then echo "main"; else echo "abc1234"; fi
    ;;
esac
exit 0
""",
    )
    _write_exec(
        stubs / "systemctl",
        f"""#!/usr/bin/env bash
echo "systemctl $*" >> "{log_file}"
if [ "$1" = "is-active" ]; then
  if [ "$2" = "tb-caddy-proxy.service" ] && [ "{1 if caddy_active else 0}" -eq 1 ]; then
    echo "active"
    exit 0
  fi
  echo "inactive"
  exit 3
fi
if [ "$1" = "is-enabled" ]; then
  if [ "$2" = "tb-ai-sidecar.service" ] && [ "{1 if sidecar_installed else 0}" -eq 1 ]; then
    echo "enabled"
    exit 0
  fi
  exit 1
fi
exit 0
""",
    )
    _write_exec(stubs / "make", f'#!/usr/bin/env bash\necho "make $*" >> "{log_file}"\nexit 0\n')
    _write_exec(stubs / "npm", f'#!/usr/bin/env bash\necho "npm $*" >> "{log_file}"\nexit 0\n')
    _write_exec(
        stubs / "curl",
        f"""#!/usr/bin/env bash
echo "curl $*" >> "{log_file}"
for arg in "$@"; do
  case "$arg" in
    */ai/health)
      if [ "{1 if sidecar_health_ok else 0}" -eq 1 ]; then
        printf '%s' '{sidecar_health_body}'
        exit 0
      fi
      exit 7
      ;;
  esac
done
exit 0
""",
    )

    env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TB_REPO_ROOT": str(repo),
        "TB_SYSTEMD_DIR": str(systemd_dir),
        "TB_GIT_BIN": str(stubs / "git"),
        "TB_SYSTEMCTL_BIN": str(stubs / "systemctl"),
        "TB_MAKE_BIN": str(stubs / "make"),
        "TB_NPM_BIN": str(stubs / "npm"),
        "TB_CURL_BIN": str(stubs / "curl"),
        "TB_USE_SUDO": "0",
        "TB_SYNC_TIMERS": "0",
        "TB_SKIP_WARM": "1",
        "TB_HEALTH_RETRIES": "2",
        "TB_SIDECAR_HEALTH_RETRIES": "2",
        "TB_HEALTH_SLEEP": "0",
        "TB_REFRESH_WAIT_SECONDS": "0",
        "TB_REFRESH_POLL_SECONDS": "1",
    }
    return log_file, env


def test_deploy_linux_caddy_port_4202_and_sidecar_lifecycle(tmp_path: Path):
    # Case 1: Caddy active + Sidecar live with deepseek_configured=false -> non-fatal WARN + PASS.
    log_warn, env_warn = _make_v8_deploy_sandbox(
        tmp_path / "case_warn",
        caddy_active=True,
        sidecar_installed=True,
        sidecar_health_body='{"status":"degraded","tb_reachable":true,"deepseek_configured":false}',
        sidecar_health_ok=True,
    )
    res_warn = subprocess.run(
        ["/bin/bash", str(DEPLOY_SCRIPT)], env=env_warn, capture_output=True, text=True
    )
    assert res_warn.returncode == 0, res_warn.stderr
    assert "DEPLOY PASS:" in res_warn.stdout
    assert "deepseek_configured=false" in res_warn.stderr

    calls = log_warn.read_text(encoding="utf-8").splitlines()
    assert any("http://127.0.0.1:4202/api/screens/market" in c for c in calls)
    idx_core_probe = next(
        i for i, c in enumerate(calls) if "127.0.0.1:4202/api/screens/market" in c
    )
    idx_sc_restart = calls.index("systemctl restart tb-ai-sidecar.service")
    idx_sc_probe = next(i for i, c in enumerate(calls) if "127.0.0.1:4201/ai/health" in c)
    assert idx_core_probe < idx_sc_restart < idx_sc_probe

    # Case 2: Sidecar crashes after restart -> DEPLOY FAIL (exit 1).
    _log_fail, env_fail = _make_v8_deploy_sandbox(
        tmp_path / "case_fail",
        caddy_active=True,
        sidecar_installed=True,
        sidecar_health_ok=False,
    )
    res_fail = subprocess.run(
        ["/bin/bash", str(DEPLOY_SCRIPT)], env=env_fail, capture_output=True, text=True
    )
    assert res_fail.returncode == 1
    assert "DEPLOY FAIL: tb-ai-sidecar.service did not return HTTP 200" in res_fail.stderr

    # Case 3: No Caddy & no Sidecar -> 100% backwards-compatible on port 4200.
    log_legacy, env_legacy = _make_v8_deploy_sandbox(
        tmp_path / "case_legacy",
        caddy_active=False,
        sidecar_installed=False,
    )
    res_legacy = subprocess.run(
        ["/bin/bash", str(DEPLOY_SCRIPT)], env=env_legacy, capture_output=True, text=True
    )
    assert res_legacy.returncode == 0, res_legacy.stderr
    legacy_calls = log_legacy.read_text(encoding="utf-8").splitlines()
    assert any("http://127.0.0.1:4200/api/screens/market" in c for c in legacy_calls)
    assert not any("tb-ai-sidecar.service" in c for c in legacy_calls)


# ---------------------------------------------------------------------------
# 4. AST `BARE_IF_LIMIT = 0` & Hard Open-Source Privacy Hygiene Gate
# ---------------------------------------------------------------------------


def test_v8_notifier_and_ops_bare_if_zero_and_no_personal_leaks():
    py_files = (REPO_ROOT / "backend" / "tests" / "test_v8_notifier_and_ops.py",)
    for py_path in py_files:
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        bare_ifs = [
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse
        ]
        assert bare_ifs == [], f"Bare if found in {py_path} at lines {bare_ifs}"

    home_leak_re = re.compile(
        r"/[Uu]sers/[A-Za-z0-9._-]+/|/[Hh]ome/[A-Za-z0-9._-]+/|BEGIN RSA " + r"PRIVATE KEY"
    )
    owned_files = (
        *py_files,
        REPO_ROOT / "ops" / "caddy" / "Caddyfile.tmpl",
        REPO_ROOT / "ops" / "systemd" / "tb-caddy-proxy.service.tmpl",
        REPO_ROOT / "ops" / "systemd" / "tb-ai-sidecar.service.tmpl",
        REPO_ROOT / "scripts" / "install-sidecar-linux.sh",
        REPO_ROOT / "scripts" / "deploy-linux.sh",
        REPO_ROOT / "Makefile",
    )
    for path in owned_files:
        content = path.read_text(encoding="utf-8")
        assert home_leak_re.search(content) is None, f"Personal path/key leak found in {path}"
