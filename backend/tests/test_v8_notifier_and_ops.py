"""Offline tests for v8.0 Single-Port Caddy Topology, Sidecar Installer/Deploy Automation,
and 100% Stdlib Open-Source SMTP/Gmail Morning Digest & Real-Time Alert Notifier.

Covers (`BARE_IF_LIMIT = 0`, 100% offline mocked HTTP & SMTP):
1. Caddyfile & hardened systemd unit templates (`Caddyfile.tmpl`, `tb-caddy-proxy.service.tmpl`,
   `tb-ai-sidecar.service.tmpl` `UV_CACHE_DIR` fix, `tb-daily-digest.{service.tmpl,timer}`).
2. Idempotent `scripts/install-sidecar-linux.sh` (`--with-caddy`, `--with-digest`, chmod 700/600,
   strict `TB_AGENT_TOKEN`-only extraction, fail-closed rejection of privileged tokens).
3. Backwards-compatible `scripts/deploy-linux.sh` (`CORE_PORT=4202` behind active Caddy,
   post-Core Sidecar restart + `/ai/health` probe with non-fatal `deepseek_configured=false`
   warning and fatal crash check).
4. `Makefile` helpers (`sidecar-install` & `digest-dry-run`).
5. `sidecar/notifier.py`: stdlib-only imports, env isolation refusal (`TB_HUMAN_TOKEN`,
   `GITHUB_TOKEN`), `morning` digest (full + 404/DeepSeek-offline graceful fallbacks + STARTTLS
   and SSL), `alerts` mode 24h persistent hash deduplication, `--dry-run`, hard privacy wall
   blocking dollar/account/local-path/secret leaks, and `BARE_IF_LIMIT = 0` AST gate.
"""

from __future__ import annotations

import ast
import email
import email.policy
import gzip
import io
import json
import os
import re
import stat
import subprocess
import sys
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
else:
    pass

from sidecar import notifier  # noqa: E402

INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install-sidecar-linux.sh"
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy-linux.sh"


def _write_exec(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class _FakeHTTPResponse:
    def __init__(
        self,
        body: bytes | str | dict[str, Any] | list[Any],
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        if isinstance(body, (bytes, bytearray)):
            raw = bytes(body)
        elif isinstance(body, str):
            raw = body.encode("utf-8")
        else:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self._buf = io.BytesIO(raw)
        self.status = status
        self.headers = dict(headers or {})

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *_args: Any) -> bool:
        return False


class _MockSMTP:
    """In-memory mock supporting both `smtplib.SMTP` (STARTTLS) and `smtplib.SMTP_SSL`."""

    instances: list[_MockSMTP] = []

    def __init__(
        self,
        host: str,
        port: int,
        timeout: float = 20.0,
        context: Any = None,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.ssl_context = context
        self.ehlo_count = 0
        self.starttls_called = False
        self.login_args: tuple[str, str] | None = None
        self.sent_messages: list[Any] = []
        _MockSMTP.instances.append(self)

    def ehlo(self) -> tuple[int, bytes]:
        self.ehlo_count += 1
        return (250, b"ok")

    def starttls(self, *, context: Any = None) -> tuple[int, bytes]:
        self.starttls_called = True
        self.ssl_context = context
        return (220, b"ready")

    def login(self, user: str, password: str) -> tuple[int, bytes]:
        self.login_args = (user, password)
        return (235, b"authed")

    def send_message(self, msg: Any) -> dict[str, Any]:
        self.sent_messages.append(msg)
        return {}

    def __enter__(self) -> _MockSMTP:
        return self

    def __exit__(self, *_args: Any) -> bool:
        return False


def _sample_radar(*, trigger_note: str = "接近200日线支撑位") -> dict[str, Any]:
    return {
        "schema_version": "tb.radar/1",
        "as_of": "2026-12-18",
        "daily_verdict": {
            "posture_code": "cautious_defensive",
            "posture_label": "审慎防御",
            "headline": "信用利差温和走阔，优先严控回撤并观察期限结构修复。",
            "drivers": ["VIX 期限结构短暂倒挂", "纳指相对标普走弱"],
            "warning_banner": {
                "kind": "risk_warning",
                "title": "宏观波动风险预警",
                "detail": "高收益信用利差连续 3 日抬升",
                "event_keys": ["hy_oas_widening"],
                "count": 1,
            },
            "stress_score": 68,
            "combined_exposure_pct": 45.0,
        },
        "market_summary": {
            "as_of": "2026-12-18",
            "overall_state": "alert",
            "pillars": [
                {
                    "key": "trend_breadth",
                    "title": "趋势与广度",
                    "state": "alert",
                    "state_label": "警戒",
                    "summary": "SPX 跌破 20DMA，广度收窄至 48%",
                }
            ],
        },
        "warning_events": [
            {
                "event": {"key": "vix_spike", "name": "VIX 突破 25 警戒线"},
                "pattern_kind": "risk_warning",
            }
        ],
        "watchlist_alerts": [
            {
                "symbol": "NVDA",
                "list_bucket": "portfolio",
                "kind": "trigger_hit",
                "severity": "high",
                "title": "NVDA pe_pct_5y <= 25",
                "detail": trigger_note,
                "metric_value": 23.4,
                "as_of": "2026-12-18",
            }
        ],
    }


def _sample_market(
    *,
    state_code: str = "state_1_normal_hedge",
    vol_streak: str = "1/2",
    throttle_active: bool = True,
) -> dict[str, Any]:
    return {
        "as_of": "2026-12-18",
        "summary": {
            "conclusion": {
                "name": "警戒震荡",
                "level": "alert",
                "note": "趋势偏弱，保持防御姿态",
            }
        },
        "collateral_state": {
            "state_code": state_code,
            "label_zh": (
                "State 2 · 向心去杠杆警报"
                if state_code == "state_2_centripetal"
                else "State 1 · 常态对冲"
            ),
            "summary_zh": "股债相关性监测正常"
            if state_code != "state_2_centripetal"
            else "DXY 与 US10Y 齐升且 SPY/GLD 同跌，呈现向心流动性挤压。",
            "cashification_signals": (
                ["黄金与权益同步回撤", "30Y 美债久期承压"]
                if state_code == "state_2_centripetal"
                else []
            ),
        },
        "vol_term": {
            "term_state": "contango" if not throttle_active else "flat",
            "ratio": 0.962,
            "throttle_active": throttle_active,
            "contango_streak": 1,
            "unlock_required": 2,
            "streak_label": vol_streak,
            "summary_zh": f"连续贴水恢复进度 {vol_streak}，未满 2/2 保持节流。",
        },
    }


def _sample_pending(*, version: int = 2, symbol: str = "MSFT") -> dict[str, Any]:
    return {
        "items": [
            {
                "symbol": symbol,
                "version": version,
                "status": "pending_review",
                "title": f"{symbol} 云资本开支增量重估",
                "trigger_reason": "EPS 90日预期上修 >= 5%",
                "research_as_of": "2026-12-18",
                "content_sha256": f"sha-{symbol.lower()}-v{version}",
                "bear_target": 390.0,
                "base_target": 465.0,
                "bull_target": 520.0,
                "base_upside_pct": 14.2,
                "delta_summary": {
                    "verdict": "upgrade",
                    "summary": "上调云业务增速假设 1.5pp，基准目标位抬升。",
                },
                "critic": {
                    "verdict": "caution",
                    "memo": "需持续跟踪资本开支折旧对营业利润率的滞后压力。",
                },
            }
        ]
    }


def _sample_triggers() -> dict[str, Any]:
    return {
        "items": [
            {
                "id": 1,
                "symbol": "NVDA",
                "metric": "pe_pct_5y",
                "op": "<=",
                "value": 25.0,
                "note": "观察估值分位",
                "active": True,
                "created_at": "2026-12-01T00:00:00Z",
                "updated_at": "2026-12-18T00:00:00Z",
            },
            {
                "id": 2,
                "symbol": "AVGO",
                "metric": "ma200_pct",
                "op": "<=",
                "value": 0.0,
                "note": "回踩 200 日线",
                "active": True,
                "created_at": "2026-12-01T00:00:00Z",
                "updated_at": "2026-12-18T00:00:00Z",
            },
        ]
    }


def _sample_brief(*, brief_md: str | None = None) -> dict[str, Any]:
    content = (
        brief_md
        if brief_md is not None
        else (
            "## 盘前核心结论\n"
            "- 宏观处于审慎防御区，vol_term 尚未满足 2/2 放行。\n"
            "- 关注 NVDA 估值触发与 MSFT 待审增量研报。\n"
            "[tb_data_hash:abcdef012345]"
        )
    )
    return {
        "cached": False,
        "generation": 12,
        "as_of": "2026-12-18",
        "tb_data_hash": "abcdef0123456789",
        "citation": "[tb_data_hash:abcdef012345]",
        "model": "deepseek-chat",
        "generated_at": "2026-12-18T12:25:00+00:00",
        "brief_md": content,
        "holdings_overlay_active": False,
        "oos_accessed": False,
    }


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
    digest_svc = (REPO_ROOT / "ops" / "systemd" / "tb-daily-digest.service.tmpl").read_text(
        encoding="utf-8"
    )
    digest_tmr = (REPO_ROOT / "ops" / "systemd" / "tb-daily-digest.timer").read_text(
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

    for tok in (
        "Type=oneshot",
        "Environment=UV_CACHE_DIR=__STATE_DIR__/uv-cache",
        "EnvironmentFile=-__STATE_DIR__/sidecar.env",
        "EnvironmentFile=-__STATE_DIR__/smtp.env",
        "python -m sidecar.notifier --mode morning",
        "ProtectSystem=strict",
        "NoNewPrivileges=true",
        "ReadWritePaths=__STATE_DIR__",
    ):
        assert tok in digest_svc, f"Missing {tok!r} in tb-daily-digest.service.tmpl"

    assert "OnCalendar=Mon..Fri 12:30:00 UTC" in digest_tmr
    assert "Persistent=true" in digest_tmr
    assert "Unit=tb-daily-digest.service" in digest_tmr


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
            "--with-digest",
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
    assert "smtp.env" in res.stdout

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
    installed_digest = (systemd_dir / "tb-daily-digest.service").read_text(encoding="utf-8")
    installed_caddyfile = (state_dir / "Caddyfile").read_text(encoding="utf-8")
    dropin = (systemd_dir / "tradingboard-server.service.d" / "10-caddy-port.conf").read_text(
        encoding="utf-8"
    )
    for rendered in (installed_sidecar, installed_caddy, installed_digest, installed_caddyfile):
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
    assert "tb-daily-digest.timer" in calls[idx_enable]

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


def test_makefile_sidecar_install_and_digest_dry_run_targets():
    res_install = subprocess.run(
        [
            "make",
            "-n",
            "-C",
            str(REPO_ROOT),
            "sidecar-install",
            "WITH_CADDY=1",
            "WITH_DIGEST=1",
            "DRY_RUN=1",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "./scripts/install-sidecar-linux.sh" in res_install.stdout
    assert "--with-caddy" in res_install.stdout
    assert "--with-digest" in res_install.stdout
    assert "--render-only" in res_install.stdout

    res_digest = subprocess.run(
        ["make", "-n", "-C", str(REPO_ROOT), "digest-dry-run"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "python -m sidecar.notifier --mode morning --dry-run" in res_digest.stdout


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
# 4. `sidecar/notifier.py` — Morning Digest, Alerts Dedup, Dry-Run & Privacy Wall
# ---------------------------------------------------------------------------


def test_notifier_is_100_percent_stdlib_and_enforces_env_isolation():
    src = (REPO_ROOT / "sidecar" / "notifier.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported_roots.add(node.module.split(".")[0])
            else:
                pass
        else:
            pass
    stdlib_names = set(sys.stdlib_module_names)
    non_stdlib = sorted(imported_roots - stdlib_names)
    assert non_stdlib == [], f"sidecar/notifier.py must be 100% stdlib, found: {non_stdlib}"

    for bad_key in ("TB_HUMAN_TOKEN", "TB_WRITE_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        with pytest.raises(notifier.NotifierIsolationError, match=bad_key):
            notifier.run_notifier(
                mode="morning",
                dry_run=True,
                environ={bad_key: "forbidden-secret-val"},
            )


def test_notifier_morning_digest_starttls_full_render_and_html_escape(tmp_path: Path):
    _MockSMTP.instances.clear()
    pw_file = tmp_path / "smtp.pass"
    pw_file.write_text("# comment line\napp-pass-from-file\n", encoding="utf-8")

    requested: list[tuple[str, dict[str, str]]] = []
    radar_payload = _sample_radar(trigger_note="<script>alert(1)</script> 跌破估值下沿")
    gz_radar = gzip.compress(json.dumps(radar_payload, ensure_ascii=False).encode("utf-8"))

    def _opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        hdrs = {k.lower(): v for k, v in req.header_items()}
        requested.append((req.full_url, hdrs))
        if req.full_url.endswith("/api/screens/radar"):
            return _FakeHTTPResponse(gz_radar, headers={"Content-Encoding": "gzip"})
        elif req.full_url.endswith("/api/screens/market"):
            return _FakeHTTPResponse(_sample_market())
        elif req.full_url.endswith("/api/valuation/dossiers/pending"):
            return _FakeHTTPResponse(_sample_pending())
        elif req.full_url.endswith("/api/watchlist/triggers"):
            return _FakeHTTPResponse(_sample_triggers())
        elif req.full_url.endswith("/ai/morning-brief"):
            return _FakeHTTPResponse(_sample_brief())
        else:
            raise AssertionError(f"Unexpected URL: {req.full_url}")

    env = {
        "TB_AGENT_TOKEN": "agent-only-tok",
        "TB_SMTP_HOST": "smtp.gmail.com",
        "TB_SMTP_PORT": "587",
        "TB_SMTP_USER": "sender@example.com",
        "TB_SMTP_PASSWORD_FILE": str(pw_file),
        "TB_SMTP_PASSWORD": "fallback-should-not-be-used",
        "TB_NOTIFY_TO": "desk@example.com, backup@example.com",
        "TB_DASHBOARD_URL": "http://127.0.0.1:4200",
    }

    res = notifier.run_notifier(
        mode="morning",
        dry_run=False,
        tb_url="http://127.0.0.1:4202",
        sidecar_url="http://127.0.0.1:4201",
        environ=env,
        opener=_opener,
        smtp_factory=_MockSMTP,
        now=datetime(2026, 12, 18, 12, 30, tzinfo=UTC),
    )

    assert res["status"] == "sent"
    assert res["sent"] is True
    assert res["metadata"]["deepseek_brief_included"] is True
    assert res["metadata"]["fired_trigger_count"] == 1
    assert res["metadata"]["pending_dossier_count"] == 1

    # Verify X-TB-Agent-Token is sent ONLY to Core (/api/*) and never to Sidecar (/ai/*).
    core_reqs = [(u, h) for u, h in requested if "/api/" in u]
    sidecar_reqs = [(u, h) for u, h in requested if "/ai/" in u]
    assert len(core_reqs) == 4
    assert len(sidecar_reqs) == 1
    for _u, hdrs in core_reqs:
        assert hdrs.get("x-tb-agent-token") == "agent-only-tok"
    assert "x-tb-agent-token" not in sidecar_reqs[0][1]

    # Verify STARTTLS + TB_SMTP_PASSWORD_FILE precedence + multipart content.
    assert len(_MockSMTP.instances) == 1
    conn = _MockSMTP.instances[0]
    assert conn.host == "smtp.gmail.com"
    assert conn.port == 587
    assert conn.starttls_called is True
    assert conn.login_args == ("sender@example.com", "app-pass-from-file")
    assert len(conn.sent_messages) == 1

    msg = conn.sent_messages[0]
    parsed = email.message_from_bytes(msg.as_bytes(), policy=email.policy.default)
    assert "审慎防御" in parsed["Subject"]
    parts = {
        p.get_content_type(): p.get_payload(decode=True).decode("utf-8")
        for p in parsed.walk()
        if p.get_content_maintype() == "text"
    }
    assert "text/plain" in parts
    assert "text/html" in parts

    for expected in (
        "State 1",
        "1/2",
        "VIX 突破 25 警戒线",
        "NVDA",
        "MSFT",
        "465.00",
        "[tb_data_hash:abcdef012345]",
    ):
        assert expected in parts["text/plain"]
        assert expected in parts["text/html"]

    # Untrusted script tag MUST be escaped in HTML!
    assert "<script>" not in parts["text/html"]
    assert "&lt;script&gt;" in parts["text/html"]


def test_notifier_morning_graceful_404_deepseek_offline_ssl_and_dry_run():
    _MockSMTP.instances.clear()

    def _opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        if req.full_url.endswith("/api/screens/radar"):
            return _FakeHTTPResponse(_sample_radar())
        elif req.full_url.endswith("/api/screens/market"):
            return _FakeHTTPResponse(_sample_market())
        elif req.full_url.endswith("/api/valuation/dossiers/pending"):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)  # type: ignore[arg-type]
        elif req.full_url.endswith("/api/watchlist/triggers"):
            return _FakeHTTPResponse({"items": []})
        elif req.full_url.endswith("/ai/morning-brief"):
            raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, None)  # type: ignore[arg-type]
        else:
            raise AssertionError(f"Unexpected URL: {req.full_url}")

    # 1. Dry-run needs ZERO SMTP credentials and never opens SMTP.
    dry = notifier.run_notifier(
        mode="morning",
        dry_run=True,
        environ={},
        opener=_opener,
        smtp_factory=_MockSMTP,
    )
    assert dry["status"] == "dry_run"
    assert dry["sent"] is False
    assert dry["metadata"]["deepseek_brief_included"] is False
    assert dry["metadata"]["pending_dossier_count"] == 0
    assert "DeepSeek 侧车暂未就绪" in dry["text_body"]
    assert _MockSMTP.instances == []

    # 2. Port 465 uses implicit SSL (`SMTP_SSL` receives `context`, never calls `starttls()`).
    ssl_env = {
        "TB_SMTP_HOST": "smtp.example.org",
        "TB_SMTP_PORT": "465",
        "TB_SMTP_USER": "bot@example.org",
        "TB_SMTP_PASSWORD": "direct-password",
        "TB_NOTIFY_TO": "ops@example.org",
    }
    sent = notifier.run_notifier(
        mode="morning",
        dry_run=False,
        environ=ssl_env,
        opener=_opener,
        smtp_factory=_MockSMTP,
    )
    assert sent["sent"] is True
    assert sent["delivery"]["security"] == "ssl"
    assert len(_MockSMTP.instances) == 1
    assert _MockSMTP.instances[0].starttls_called is False
    assert _MockSMTP.instances[0].ssl_context is not None


def test_notifier_alerts_mode_24h_persistent_dedup_and_expiry(tmp_path: Path):
    _MockSMTP.instances.clear()
    state_file = tmp_path / "notifier_state.json"
    smtp_env = {
        "TB_SMTP_HOST": "smtp.gmail.com",
        "TB_SMTP_PORT": "587",
        "TB_SMTP_USER": "alerts@example.com",
        "TB_SMTP_PASSWORD": "app-password-xyz",
        "TB_NOTIFY_TO": "trader@example.com",
    }

    pending_version = {"v": 1}

    def _opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        if req.full_url.endswith("/api/screens/radar"):
            return _FakeHTTPResponse(_sample_radar())
        elif req.full_url.endswith("/api/screens/market"):
            return _FakeHTTPResponse(_sample_market(state_code="state_2_centripetal"))
        elif req.full_url.endswith("/api/valuation/dossiers/pending"):
            return _FakeHTTPResponse(_sample_pending(version=pending_version["v"]))
        elif req.full_url.endswith("/api/watchlist/triggers"):
            return _FakeHTTPResponse(_sample_triggers())
        else:
            raise AssertionError(f"Unexpected URL: {req.full_url}")

    t0 = datetime(2026, 12, 18, 14, 0, tzinfo=UTC)

    # Dry-run first: detects 3 alerts, sends 0 mail, does NOT write state_file!
    dry = notifier.run_notifier(
        mode="alerts",
        dry_run=True,
        state_file=state_file,
        environ={},
        opener=_opener,
        smtp_factory=_MockSMTP,
        now=t0,
    )
    assert dry["status"] == "dry_run"
    assert dry["new_alert_count"] == 3
    assert "STATE-2" in dry["subject"]
    assert not state_file.exists()
    assert _MockSMTP.instances == []

    # Run 1 at t0: sends 1 email covering all 3 alerts & persists chmod 600 state file.
    r1 = notifier.run_notifier(
        mode="alerts",
        dry_run=False,
        state_file=state_file,
        environ=smtp_env,
        opener=_opener,
        smtp_factory=_MockSMTP,
        now=t0,
    )
    assert r1["status"] == "sent"
    assert r1["new_alert_count"] == 3
    assert r1["suppressed_count"] == 0
    assert len(_MockSMTP.instances) == 1
    assert state_file.is_file()
    assert stat.S_IMODE(state_file.stat().st_mode) == 0o600

    # Run 2 at t0 + 2h: identical alerts -> 100% suppressed, ZERO SMTP connections!
    r2 = notifier.run_notifier(
        mode="alerts",
        dry_run=False,
        state_file=state_file,
        environ=smtp_env,
        opener=_opener,
        smtp_factory=_MockSMTP,
        now=t0 + timedelta(hours=2),
    )
    assert r2["status"] == "noop"
    assert r2["sent"] is False
    assert r2["new_alert_count"] == 0
    assert r2["suppressed_count"] == 3
    assert len(_MockSMTP.instances) == 1

    # Run 3 at t0 + 3h with a NEW dossier version v2 -> sends ONLY the 1 new alert!
    pending_version["v"] = 2
    r3 = notifier.run_notifier(
        mode="alerts",
        dry_run=False,
        state_file=state_file,
        environ=smtp_env,
        opener=_opener,
        smtp_factory=_MockSMTP,
        now=t0 + timedelta(hours=3),
    )
    assert r3["status"] == "sent"
    assert r3["new_alert_count"] == 1
    assert r3["suppressed_count"] == 2
    assert len(_MockSMTP.instances) == 2

    # Run 4 at t0 + 25h (24h window expired for t0 items) -> ongoing alerts re-fire cleanly!
    r4 = notifier.run_notifier(
        mode="alerts",
        dry_run=False,
        state_file=state_file,
        environ=smtp_env,
        opener=_opener,
        smtp_factory=_MockSMTP,
        now=t0 + timedelta(hours=25),
    )
    assert r4["status"] == "sent"
    # state_2 + nvda trigger expired after 24h; v2 sent at +3h is still active!
    assert r4["new_alert_count"] == 2
    assert r4["suppressed_count"] == 1
    assert len(_MockSMTP.instances) == 3


@pytest.mark.parametrize(
    ("label", "leaked_fragment"),
    [
        ("dollar_amount", "Portfolio equity is $250,000 today"),
        ("usd_amount", "Free cash balance 80,000 USD available"),
        ("portfolio_key", "Raw field market_value_usd leaked"),
        ("chinese_balance", "当前账户净值偏高"),
        ("ibkr_account", "Linked account U1234567 active"),
        ("macos_home_path", "Read from " + "/" + "Users" + "/alice/private/holdings.json"),
        ("linux_home_path", "Read from " + "/" + "home" + "/bob/.local/secrets"),
        ("system_path", "Loaded /var/lib/tradingboard-sidecar/deepseek.key"),
        ("api_key_leak", "Key " + "sk-" + "1234567890abcdefghijklmnop leaked"),
    ],
)
def test_notifier_privacy_wall_blocks_dollar_account_path_and_secret_leaks(
    tmp_path: Path, label: str, leaked_fragment: str
):
    _MockSMTP.instances.clear()
    state_file = tmp_path / f"state_{label}.json"

    def _opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        if req.full_url.endswith("/api/screens/radar"):
            return _FakeHTTPResponse(_sample_radar(trigger_note=leaked_fragment))
        elif req.full_url.endswith("/api/screens/market"):
            return _FakeHTTPResponse(_sample_market())
        elif req.full_url.endswith(("/api/valuation/dossiers/pending", "/api/watchlist/triggers")):
            return _FakeHTTPResponse({"items": []})
        elif req.full_url.endswith("/ai/morning-brief"):
            return _FakeHTTPResponse(_sample_brief())
        else:
            raise AssertionError(f"Unexpected URL: {req.full_url}")

    smtp_env = {
        "TB_SMTP_HOST": "smtp.gmail.com",
        "TB_SMTP_PORT": "587",
        "TB_SMTP_USER": "sender@example.com",
        "TB_SMTP_PASSWORD": "safe-password",
        "TB_NOTIFY_TO": "desk@example.com",
    }

    with pytest.raises(notifier.NotifierPrivacyError, match="privacy wall"):
        notifier.run_notifier(
            mode="morning",
            dry_run=False,
            environ=smtp_env,
            opener=_opener,
            smtp_factory=_MockSMTP,
        )
    assert _MockSMTP.instances == [], f"SMTP must NEVER be called on {label} leak"

    with pytest.raises(notifier.NotifierPrivacyError, match="privacy wall"):
        notifier.run_notifier(
            mode="alerts",
            dry_run=False,
            state_file=state_file,
            environ=smtp_env,
            opener=_opener,
            smtp_factory=_MockSMTP,
        )
    assert _MockSMTP.instances == []
    assert not state_file.exists(), "State file must not be written when privacy wall blocks send"


def test_notifier_cli_dry_run_json_and_error_exit(monkeypatch, capsys):
    def _fake_run(**kwargs: Any) -> dict[str, Any]:
        assert kwargs["mode"] == "morning"
        assert kwargs["dry_run"] is True
        return {
            "mode": "morning",
            "status": "dry_run",
            "sent": False,
            "subject": "[TradingBoard 盘前战情晨报] 2026-12-18",
            "text_body": "preview\n",
        }

    monkeypatch.setattr(notifier, "run_notifier", _fake_run)
    rc = notifier.main(["--mode", "morning", "--dry-run", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "dry_run"

    def _fail_run(**_kwargs: Any) -> dict[str, Any]:
        raise notifier.NotifierIsolationError("forbidden env")

    monkeypatch.setattr(notifier, "run_notifier", _fail_run)
    rc_err = notifier.main(["--mode", "alerts"])
    assert rc_err == 1
    assert "NotifierIsolationError" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# 5. AST `BARE_IF_LIMIT = 0` & Hard Open-Source Privacy Hygiene Gate
# ---------------------------------------------------------------------------


def test_v8_notifier_and_ops_bare_if_zero_and_no_personal_leaks():
    py_files = (
        REPO_ROOT / "sidecar" / "notifier.py",
        REPO_ROOT / "backend" / "tests" / "test_v8_notifier_and_ops.py",
    )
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
        REPO_ROOT / "ops" / "systemd" / "tb-daily-digest.service.tmpl",
        REPO_ROOT / "ops" / "systemd" / "tb-daily-digest.timer",
        REPO_ROOT / "scripts" / "install-sidecar-linux.sh",
        REPO_ROOT / "scripts" / "deploy-linux.sh",
        REPO_ROOT / "Makefile",
    )
    for path in owned_files:
        content = path.read_text(encoding="utf-8")
        assert home_leak_re.search(content) is None, f"Personal path/key leak found in {path}"
