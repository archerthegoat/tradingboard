"""Offline tests for Linux systemd templates, Makefile targets, refresh-job, and deploy script."""

import importlib.util
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy-linux.sh"
REFRESH_SCRIPT = REPO_ROOT / "ops" / "systemd" / "refresh-job.sh"


def _write_exec(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def test_systemd_templates_render_cleanly_with_loopback_and_managed_python(tmp_path):
    out_dir = tmp_path / "systemd-out"
    res = subprocess.run(
        [
            "make",
            "-C",
            str(REPO_ROOT),
            "systemd-render",
            f"SYSTEMD_OUT={out_dir}",
            "SYSTEMD_USER=tbuser",
            "SYSTEMD_PATH=/opt/uv/bin:/usr/local/bin:/usr/bin:/bin",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "rendered systemd units" in res.stdout

    server_unit = (out_dir / "tradingboard-server.service").read_text(encoding="utf-8")
    refresh_unit = (out_dir / "tradingboard-refresh.service").read_text(encoding="utf-8")
    refresh_timer = (out_dir / "tradingboard-refresh.timer").read_text(encoding="utf-8")

    for text in (server_unit, refresh_unit, refresh_timer):
        assert "__REPO__" not in text
        assert "__USER__" not in text
        assert "__PATH__" not in text

    assert "User=tbuser" in server_unit
    assert "Environment=UV_PYTHON_PREFERENCE=managed" in server_unit
    assert "Environment=LONGBRIDGE_REGION=global" in server_unit
    assert "Environment=OPENBLAS_NUM_THREADS=1" in server_unit
    assert "Environment=OMP_NUM_THREADS=1" in server_unit
    assert "Environment=MKL_NUM_THREADS=1" in server_unit
    assert f"EnvironmentFile=-{REPO_ROOT}/.env" in server_unit
    assert "--host 127.0.0.1 --port 4200" in server_unit
    assert "--timeout-keep-alive 75" in server_unit
    assert "--env-file" not in server_unit
    assert "Restart=always" in server_unit
    assert f"WorkingDirectory={REPO_ROOT}/backend" in server_unit

    assert "Type=oneshot" in refresh_unit
    assert "User=tbuser" in refresh_unit
    assert "Environment=UV_PYTHON_PREFERENCE=managed" in refresh_unit
    assert f"EnvironmentFile=-{REPO_ROOT}/.env" in refresh_unit
    assert f"ExecStart=/bin/bash {REPO_ROOT}/ops/systemd/refresh-job.sh" in refresh_unit

    assert "OnCalendar=Tue..Sat 07:00:00 Asia/Shanghai" in refresh_timer
    assert "Persistent=true" in refresh_timer
    assert "Unit=tradingboard-refresh.service" in refresh_timer


def test_scripts_bash_syntax_and_make_deploy_input_validation():
    for script in (DEPLOY_SCRIPT, REFRESH_SCRIPT):
        assert os.access(script, os.X_OK), f"{script} must be executable"
        chk = subprocess.run(["/bin/bash", "-n", str(script)], capture_output=True, text=True)
        assert chk.returncode == 0, chk.stderr

    # Missing TB_DEPLOY_HOST fails fast with exit 2 and usage hint.
    missing = subprocess.run(
        ["make", "-C", str(REPO_ROOT), "deploy"],
        capture_output=True,
        text=True,
        env={k: v for k, v in os.environ.items() if k != "TB_DEPLOY_HOST"},
    )
    assert missing.returncode != 0
    assert "TB_DEPLOY_HOST is required" in missing.stderr

    # Shell metacharacters in TB_DEPLOY_DIR are rejected before ssh runs.
    unsafe = subprocess.run(
        [
            "make",
            "-C",
            str(REPO_ROOT),
            "deploy",
            "TB_DEPLOY_HOST=example-vm",
            "TB_DEPLOY_DIR=bad;echo_pwned",
        ],
        capture_output=True,
        text=True,
    )
    assert unsafe.returncode != 0
    assert "unsafe characters" in unsafe.stderr


def _make_deploy_sandbox(
    tmp_path: Path,
    *,
    dirty: str = "",
    branch: str = "main",
    refresh_states: tuple[str, ...] = ("inactive",),
    make_fail: bool = False,
    npm_fail: bool = False,
    health_ok_after: int = 2,
    sudo_fail: bool = False,
) -> tuple[Path, Path, dict[str, str]]:
    repo = tmp_path / "repo"
    (repo / "frontend").mkdir(parents=True)
    log_file = tmp_path / "calls.log"
    stubs = tmp_path / "bin"
    stubs.mkdir()

    states_file = tmp_path / "refresh_states.txt"
    states_file.write_text("\n".join(refresh_states) + "\n", encoding="utf-8")

    _write_exec(
        stubs / "git",
        f"""#!/usr/bin/env bash
echo "git $*" >> "{log_file}"
case "$1" in
  status)
    printf '%s' "{dirty}"
    ;;
  rev-parse)
    if [ "$2" = "--abbrev-ref" ]; then
      echo "{branch}"
    else
      if [ -f "{tmp_path}/pulled" ]; then echo "new1234"; else echo "old0001"; fi
    fi
    ;;
  fetch)
    exit 0
    ;;
  pull)
    touch "{tmp_path}/pulled"
    exit 0
    ;;
esac
""",
    )
    # Simulate real systemd `is-active` exit semantics: `active`/`reloading` exit 0,
    # while `activating` (Type=oneshot running) and `inactive` both exit 3!
    _write_exec(
        stubs / "systemctl",
        f"""#!/usr/bin/env bash
echo "systemctl $*" >> "{log_file}"
if [ "$1" = "is-active" ]; then
  idx_file="{tmp_path}/sc_idx"
  idx=1
  if [ -f "$idx_file" ]; then idx=$(cat "$idx_file"); fi
  total=$(wc -l < "{states_file}" | tr -d ' ')
  pick=$idx
  if [ "$pick" -gt "$total" ]; then pick=$total; fi
  state=$(sed -n "${{pick}}p" "{states_file}")
  echo $((idx + 1)) > "$idx_file"
  echo "$state"
  case "$state" in
    active|reloading) exit 0 ;;
    *) exit 3 ;;
  esac
fi
exit 0
""",
    )
    _write_exec(
        stubs / "sudo",
        f"""#!/usr/bin/env bash
echo "sudo $*" >> "{log_file}"
if [ "{1 if sudo_fail else 0}" -eq 1 ]; then
  exit 1
fi
shift
exec "$@"
""",
    )
    _write_exec(
        stubs / "make",
        f"""#!/usr/bin/env bash
echo "make $* UV_PREF=$UV_PYTHON_PREFERENCE UV_FROZEN=$UV_FROZEN" >> "{log_file}"
exit {1 if make_fail else 0}
""",
    )
    _write_exec(
        stubs / "npm",
        f"""#!/usr/bin/env bash
echo "npm $*" >> "{log_file}"
exit {1 if npm_fail else 0}
""",
    )
    _write_exec(
        stubs / "curl",
        f"""#!/usr/bin/env bash
count_file="{tmp_path}/curl_count"
n=0
if [ -f "$count_file" ]; then n=$(cat "$count_file"); fi
n=$((n + 1))
echo "$n" > "$count_file"
echo "curl attempt=$n $*" >> "{log_file}"
if [ "{health_ok_after}" -gt 0 ] && [ "$n" -ge "{health_ok_after}" ]; then
  exit 0
fi
exit 22
""",
    )

    env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TB_REPO_ROOT": str(repo),
        "TB_GIT_BIN": str(stubs / "git"),
        "TB_SYSTEMCTL_BIN": str(stubs / "systemctl"),
        "TB_MAKE_BIN": str(stubs / "make"),
        "TB_NPM_BIN": str(stubs / "npm"),
        "TB_CURL_BIN": str(stubs / "curl"),
        "TB_USE_SUDO": "0",
        "TB_HEALTH_RETRIES": "3",
        "TB_HEALTH_SLEEP": "0",
        "TB_REFRESH_WAIT_SECONDS": "0",
        "TB_REFRESH_POLL_SECONDS": "1",
    }
    return repo, log_file, env


def test_deploy_linux_happy_path_runs_all_three_guardrails_in_order(tmp_path):
    _, log_file, env = _make_deploy_sandbox(tmp_path, health_ok_after=2)
    res = subprocess.run(["/bin/bash", str(DEPLOY_SCRIPT)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert "DEPLOY PASS: old0001 -> new1234" in res.stdout

    calls = log_file.read_text(encoding="utf-8").splitlines()
    assert any(c == "git fetch origin main" for c in calls)
    assert any(c == "git pull --ff-only origin main" for c in calls)
    assert any(c == "make install UV_PREF=managed UV_FROZEN=1" for c in calls)
    assert any(c == "npm run build" for c in calls)
    assert any(c == "systemctl restart tradingboard-server.service" for c in calls)
    # Build must strictly precede restart, and restart must precede health probe.
    idx_build = next(i for i, c in enumerate(calls) if c == "npm run build")
    idx_restart = next(
        i for i, c in enumerate(calls) if c == "systemctl restart tradingboard-server.service"
    )
    idx_curl = next(i for i, c in enumerate(calls) if c.startswith("curl "))
    assert idx_build < idx_restart < idx_curl


@pytest.mark.parametrize(
    ("kwargs", "expected_err"),
    [
        ({"dirty": " M backend/app/main.py\n"}, "working tree is not clean"),
        ({"branch": "feat/other"}, "expected 'main'"),
        # Real Type=oneshot prints `activating` and exits 3 while running!
        ({"refresh_states": ("activating",)}, "still active"),
        ({"refresh_states": ("active",)}, "still active"),
        # Timer fires during build: Guardrail 1 sees inactive, Guardrail 2 sees activating -> abort!
        ({"refresh_states": ("inactive", "activating")}, "still active"),
        ({"make_fail": True}, ""),
        ({"npm_fail": True}, ""),
    ],
)
def test_deploy_linux_never_restarts_server_when_guardrail_1_or_2_fails(
    tmp_path, kwargs, expected_err
):
    _, log_file, env = _make_deploy_sandbox(tmp_path, **kwargs)
    res = subprocess.run(["/bin/bash", str(DEPLOY_SCRIPT)], env=env, capture_output=True, text=True)
    assert res.returncode != 0
    if expected_err:
        assert expected_err in res.stderr
    else:
        pass
    calls = log_file.read_text(encoding="utf-8") if log_file.exists() else ""
    assert "systemctl restart" not in calls


def test_deploy_linux_waits_for_oneshot_activating_then_proceeds(tmp_path):
    """Wait while Type=oneshot is `activating` (exit 3), then deploy once `inactive`."""
    _, log_file, env = _make_deploy_sandbox(
        tmp_path,
        refresh_states=("activating", "inactive", "inactive"),
        health_ok_after=1,
    )
    env["TB_REFRESH_WAIT_SECONDS"] = "2"
    env["TB_REFRESH_POLL_SECONDS"] = "1"
    res = subprocess.run(["/bin/bash", str(DEPLOY_SCRIPT)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert "waiting for tradingboard-refresh.service" in res.stdout
    assert "DEPLOY PASS: old0001 -> new1234" in res.stdout
    calls = log_file.read_text(encoding="utf-8").splitlines()
    assert sum(1 for c in calls if c.startswith("systemctl is-active")) == 3


def test_deploy_linux_validates_numeric_env_and_non_interactive_sudo_failure(tmp_path):
    _, _, env = _make_deploy_sandbox(tmp_path, sudo_fail=True, health_ok_after=1)
    bad_retries = subprocess.run(
        ["/bin/bash", str(DEPLOY_SCRIPT)],
        env={**env, "TB_HEALTH_RETRIES": "0"},
        capture_output=True,
        text=True,
    )
    assert bad_retries.returncode == 2
    assert "TB_HEALTH_RETRIES must be >= 1" in bad_retries.stderr

    bad_poll = subprocess.run(
        ["/bin/bash", str(DEPLOY_SCRIPT)],
        env={**env, "TB_REFRESH_POLL_SECONDS": "0"},
        capture_output=True,
        text=True,
    )
    assert bad_poll.returncode == 2
    assert "TB_REFRESH_POLL_SECONDS must be >= 1" in bad_poll.stderr

    sudo_err = subprocess.run(
        ["/bin/bash", str(DEPLOY_SCRIPT)],
        env={**env, "TB_USE_SUDO": "1"},
        capture_output=True,
        text=True,
    )
    assert sudo_err.returncode == 1
    assert "passwordless sudo is not configured" in sudo_err.stderr


def test_deploy_linux_fails_clearly_when_post_restart_health_probe_never_returns_200(tmp_path):
    _, log_file, env = _make_deploy_sandbox(tmp_path, health_ok_after=0)
    res = subprocess.run(["/bin/bash", str(DEPLOY_SCRIPT)], env=env, capture_output=True, text=True)
    assert res.returncode == 1
    assert "DEPLOY FAIL" in res.stderr
    assert "did not return HTTP 200 after 3 attempts" in res.stderr
    calls = log_file.read_text(encoding="utf-8").splitlines()
    assert sum(1 for c in calls if c.startswith("curl ")) == 3


def test_refresh_job_chains_all_steps_preserves_rc_prunes_backups_and_uploads_gcs(tmp_path):
    repo = tmp_path / "repo"
    backups = repo / "data" / "backups"
    backups.mkdir(parents=True)
    old_bk = backups / "20260101-070000.sqlite"
    recent_bk = backups / "20261128-070000.sqlite"
    old_bk.write_bytes(b"old")
    recent_bk.write_bytes(b"recent")
    now_ts = time.time()
    os.utime(old_bk, (now_ts - 20 * 86400, now_ts - 20 * 86400))
    os.utime(recent_bk, (now_ts - 2 * 86400, now_ts - 2 * 86400))

    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls_log = tmp_path / "refresh_calls.log"
    _write_exec(
        stubs / "make",
        f"""#!/usr/bin/env bash
echo "make $*" >> "{calls_log}"
if [ "$1" = "refresh" ]; then
  exit 1
fi
if [ "$1" = "backup" ]; then
  printf 'fresh' > "{backups}/20261201-070000.sqlite"
fi
exit 0
""",
    )
    _write_exec(
        stubs / "gcloud",
        f"""#!/usr/bin/env bash
echo "gcloud $*" >> "{calls_log}"
exit 0
""",
    )

    log_file = repo / "data" / "logs" / "refresh.log"
    env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TB_REPO_ROOT": str(repo),
        "TB_REFRESH_LOG": str(log_file),
        "TB_MAKE_BIN": str(stubs / "make"),
        "TB_GCLOUD_BIN": str(stubs / "gcloud"),
        "TB_GCS_BACKUP_BUCKET": "gs://example-bucket/tradingboard/",
    }
    res = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)], env=env, capture_output=True, text=True
    )
    # Non-zero exit from `make refresh` is preserved; `make backup` is skipped on failed EOD.
    assert res.returncode == 1
    calls = calls_log.read_text(encoding="utf-8").splitlines()
    assert calls == [
        "make refresh",
        "make refresh-spx SOURCE=yahoo",
        f"gcloud storage cp {recent_bk} gs://example-bucket/tradingboard/",
    ]
    assert not old_bk.exists()
    assert recent_bk.exists()
    assert not (backups / "20261201-070000.sqlite").exists()
    log_text = log_file.read_text(encoding="utf-8")
    assert "WARN: make refresh exited with 1" in log_text
    assert "WARN: skipping make backup" in log_text


def test_refresh_job_rejects_bad_retention_and_handles_empty_backups_with_gcs(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls_log = tmp_path / "calls.log"
    _write_exec(
        stubs / "make",
        f'#!/usr/bin/env bash\necho "make $*" >> "{calls_log}"\nexit 0\n',
    )
    _write_exec(
        stubs / "gcloud",
        f'#!/usr/bin/env bash\necho "gcloud $*" >> "{calls_log}"\nexit 0\n',
    )
    base_env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TB_REPO_ROOT": str(repo),
        "TB_REFRESH_LOG": str(repo / "data" / "logs" / "refresh.log"),
        "TB_MAKE_BIN": str(stubs / "make"),
        "TB_GCLOUD_BIN": str(stubs / "gcloud"),
        "TB_GCS_BACKUP_BUCKET": "gs://example-bucket/tb",
    }

    bad_ret = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)],
        env={**base_env, "TB_BACKUP_RETENTION_DAYS": "abc"},
        capture_output=True,
        text=True,
    )
    assert bad_ret.returncode == 2
    assert "non-negative integer" in bad_ret.stderr

    empty_ok = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)],
        env=base_env,
        capture_output=True,
        text=True,
    )
    assert empty_ok.returncode == 0
    calls = calls_log.read_text(encoding="utf-8").splitlines()
    assert not any(c.startswith("gcloud ") for c in calls)


def test_refresh_job_auto_selects_massive_source_when_key_present_and_catchup_timer_has_1315(
    tmp_path,
):
    repo = tmp_path / "repo"
    repo.mkdir()
    # MASSIVE_API_KEY set followed by an empty POLYGON_API_KEY= must still resolve massive.
    (repo / ".env").write_text(
        'MASSIVE_API_KEY="synthetic-key"\nPOLYGON_API_KEY=\n', encoding="utf-8"
    )
    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls_log = tmp_path / "calls.log"
    _write_exec(
        stubs / "make",
        f'#!/usr/bin/env bash\necho "make $*" >> "{calls_log}"\nexit 0\n',
    )
    res = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)],
        env={
            "PATH": f"{stubs}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "TB_REPO_ROOT": str(repo),
            "TB_REFRESH_LOG": str(repo / "data" / "logs" / "refresh.log"),
            "TB_MAKE_BIN": str(stubs / "make"),
            "TB_SKIP_WARM": "1",
        },
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    calls = calls_log.read_text(encoding="utf-8").splitlines()
    assert "make refresh-spx SOURCE=massive" in calls

    timer_text = (REPO_ROOT / "ops" / "systemd" / "tradingboard-refresh-catchup.timer").read_text(
        encoding="utf-8"
    )
    assert "OnCalendar=Tue..Sat 08:15:00 Asia/Shanghai" in timer_text
    assert "OnCalendar=Tue..Sat 13:15:00 Asia/Shanghai" in timer_text


def test_tier_map_and_ci_workflow_protect_linux_ops_and_managed_python():
    spec = importlib.util.spec_from_file_location(
        "tb_land_ops_check", REPO_ROOT / "scripts" / "land.py"
    )
    assert spec is not None and spec.loader is not None
    land = importlib.util.module_from_spec(spec)
    sys.modules["tb_land_ops_check"] = land
    spec.loader.exec_module(land)

    tmap = land.parse_tier_map(REPO_ROOT / "tier-map.yaml")
    assert land.classify_paths(["ops/systemd/tradingboard-server.service.tmpl"], tmap) == (
        "T1",
        False,
    )
    assert land.classify_paths(["ops/systemd/refresh-job.sh"], tmap) == ("T1", False)
    assert land.classify_paths(["scripts/deploy-linux.sh"], tmap) == ("T1", False)
    assert land.classify_paths(["scripts/mode_b_preflight.sh"], tmap) == ("T1", True)
    assert land.classify_paths(["Makefile"], tmap) == ("T1", True)

    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "UV_PYTHON_PREFERENCE: managed" in ci_text
    assert "/home/[A-Za-z0-9._-]+/" in ci_text


def test_refresh_templates_readwrite_paths_and_health_heartbeat(tmp_path):
    import stat

    for tmpl_name in (
        "tradingboard-refresh.service.tmpl",
        "tradingboard-refresh-catchup.service.tmpl",
        "tradingboard-refresh-weekly.service.tmpl",
    ):
        text = (REPO_ROOT / "ops" / "systemd" / tmpl_name).read_text(encoding="utf-8")
        assert "Environment=TB_HEALTH_DIR=/var/lib/tb-health" in text
        assert "-/var/lib/tb-telemetry" in text
        assert "-/var/lib/tb-health" in text

    repo = tmp_path / "repo"
    (repo / "data" / "backups").mkdir(parents=True)
    health_dir = tmp_path / "health"
    health_dir.mkdir()
    tel_out = tmp_path / "signals.json"
    stubs = tmp_path / "bin"
    stubs.mkdir()
    _write_exec(stubs / "make", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(
        stubs / "uv",
        "#!/usr/bin/env bash\n"
        'if [[ "$*" == *"tb warm"* ]]; then\n'
        '  echo \'{"command":"warm","data":{"generation":7,"total_ms":123.4,'
        '"screens":[{"screen":"radar","path":"/api/screens/radar","ms":1234.5}]}}\'\n'
        "  exit 0\n"
        "fi\n"
        "exit 0\n",
    )
    res = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)],
        env={
            "PATH": f"{stubs}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "TB_REPO_ROOT": str(repo),
            "TB_REFRESH_LOG": str(repo / "data" / "logs" / "refresh.log"),
            "TB_MAKE_BIN": str(stubs / "make"),
            "TB_UV_BIN": str(stubs / "uv"),
            "TB_HEALTH_DIR": str(health_dir),
            "TB_TELEMETRY_EXPORT_PATH": str(tel_out),
            "TB_DB_PATH": str(tmp_path / "missing.sqlite"),
        },
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    health_file = health_dir / "refresh-eod.json"
    assert health_file.is_file()
    assert stat.S_IMODE(health_file.stat().st_mode) == 0o644
    hb = json.loads(health_file.read_text(encoding="utf-8"))
    assert hb["schema_version"] == "tb.unit_health/1"
    assert hb["unit"] == "tradingboard-refresh"
    assert hb["status"] == "ok"
    assert hb["exit_code"] == 0
    assert (repo / "data" / "logs" / "last-warm.json").is_file()


def test_status_reads_automation_health_with_nofollow_stale_and_size_caps(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from app.screens import status as status_screen

    server_tmpl = (REPO_ROOT / "ops" / "systemd" / "tradingboard-server.service.tmpl").read_text(
        encoding="utf-8"
    )
    assert "Environment=TB_HEALTH_DIR=/var/lib/tb-health" in server_tmpl
    assert "ReadOnlyPaths=-/var/lib/tb-health -/var/lib/tradingboard-research" in server_tmpl

    hdir = tmp_path / "tb-health"
    sub = hdir / "mode-b"
    sub.mkdir(parents=True)
    # Valid daily ok within 36h, valid refresh ok aged 50h (<84h weekend gap),
    # daily ok aged 40h (>36h -> stale), failed unit, symlink file, oversized file.
    (hdir / "refresh-eod.json").write_text(
        json.dumps(
            {
                "schema_version": "tb.unit_health/1",
                "unit": "tradingboard-refresh",
                "status": "ok",
                "exit_code": 0,
                "last_run_at": "2026-12-22T06:00:00+00:00",
                "summary": "mode=eod rc=0",
                "action_needed_count": 0,
            }
        ),
        encoding="utf-8",
    )
    (sub / "mode_b.json").write_text(
        json.dumps(
            {
                "schema_version": "tb.unit_health/1",
                "unit": "tb-mode-b",
                "status": "failed",
                "exit_code": 1,
                "last_run_at": "2026-12-24T04:00:00+00:00",
                "error": "check_failed_rc_1",
                "action_needed_count": 2,
            }
        ),
        encoding="utf-8",
    )
    (hdir / "loop-b.json").write_text(
        json.dumps(
            {
                "schema_version": "tb.unit_health/1",
                "unit": "tb-research-loop",
                "status": "ok",
                "exit_code": 0,
                "last_run_at": "2026-12-22T10:00:00+00:00",
                "summary": "ok",
                "action_needed_count": 0,
            }
        ),
        encoding="utf-8",
    )
    # Weekly refresh ok aged 120h (<192h weekly cadence) must stay ok (NOT falsely stale).
    (hdir / "refresh-weekly.json").write_text(
        json.dumps(
            {
                "schema_version": "tb.unit_health/1",
                "unit": "tradingboard-refresh-weekly",
                "status": "ok",
                "exit_code": 0,
                "last_run_at": "2026-12-19T08:00:00+00:00",
                "summary": "mode=weekly rc=0",
                "action_needed_count": 0,
            }
        ),
        encoding="utf-8",
    )
    outside = tmp_path / "outside.json"
    outside.write_text(
        json.dumps(
            {
                "schema_version": "tb.unit_health/1",
                "unit": "evil-symlink",
                "status": "failed",
                "last_run_at": "2026-12-24T07:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    (hdir / "link.json").symlink_to(outside)
    (hdir / "huge.json").write_text("{" + (" " * 70000) + "}", encoding="utf-8")

    monkeypatch.setenv("TB_HEALTH_DIR", str(hdir))
    now = datetime(2026, 12, 24, 8, 0, tzinfo=UTC)
    items = status_screen._read_automation_health(now)
    by_unit = {it.unit: it for it in items}
    assert set(by_unit) == {
        "tb-mode-b",
        "tb-research-loop",
        "tradingboard-refresh",
        "tradingboard-refresh-weekly",
    }
    assert [it.unit for it in items] == [
        "tb-mode-b",
        "tb-research-loop",
        "tradingboard-refresh",
        "tradingboard-refresh-weekly",
    ]
    assert by_unit["tb-mode-b"].status == "failed"
    assert by_unit["tb-mode-b"].action_needed_count == 2
    assert by_unit["tb-research-loop"].status == "stale"
    assert by_unit["tb-research-loop"].action_needed_count == 1
    assert by_unit["tradingboard-refresh"].status == "ok"
    assert by_unit["tradingboard-refresh-weekly"].status == "ok"

    # Weekly refresh aged 200h (>192h) must promote to stale.
    (hdir / "refresh-weekly.json").write_text(
        json.dumps(
            {
                "schema_version": "tb.unit_health/1",
                "unit": "tradingboard-refresh-weekly",
                "status": "ok",
                "exit_code": 0,
                "last_run_at": "2026-12-16T00:00:00+00:00",
                "summary": "mode=weekly rc=0",
                "action_needed_count": 0,
            }
        ),
        encoding="utf-8",
    )
    items_stale_wk = status_screen._read_automation_health(now)
    wk_item = next(it for it in items_stale_wk if it.unit == "tradingboard-refresh-weekly")
    assert wk_item.status == "stale"
    assert wk_item.action_needed_count == 1
