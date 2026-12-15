"""Unit tests for `tier-map.yaml`, `scripts/land.py` CI lib, and `verify-tradingboard` guards."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


land = _load_module("tb_land_gate", REPO_ROOT / "scripts" / "land.py")
control_tb = _load_module(
    "tb_control_tb",
    REPO_ROOT / ".agents" / "skills" / "verify-tradingboard" / "scripts" / "control_tb.py",
)


def test_tier_map_parses_and_classifies_paths():
    tmap = land.parse_tier_map(REPO_ROOT / "tier-map.yaml")
    assert tmap.default_tier == "T2"
    assert tmap.max_auto_lands_per_day == 5
    assert tmap.max_auto_lands_per_stage == 10

    assert land.classify_paths(["tier-map.yaml"], tmap) == ("T1", True)
    assert land.classify_paths(["scripts/land.py"], tmap) == ("T1", True)
    assert land.classify_paths(["scripts/check_bot_pr_guard.py"], tmap) == ("T1", True)
    assert land.classify_paths(["scripts/check_workflows_yaml.mjs"], tmap) == ("T1", True)
    assert land.classify_paths(["scripts/check_workflows_yaml.test.mjs"], tmap) == ("T1", True)
    assert land.classify_paths([".agents/skills/verify-tradingboard/SKILL.md"], tmap) == (
        "T1",
        True,
    )
    assert land.classify_paths([".github/workflows/ci.yml"], tmap) == ("T1", True)
    assert land.classify_paths(["backend/tests/test_style.py"], tmap) == ("T1", True)
    assert land.classify_paths(["backend/tests/test_land_gate.py"], tmap) == ("T1", True)
    assert land.classify_paths(["backend/tests/test_bot_pr_guard.py"], tmap) == ("T1", True)
    assert land.classify_paths(["backend/tests/test_downstream_contract.py"], tmap) == (
        "T1",
        True,
    )
    assert land.classify_paths([".env.example"], tmap) == ("T1", False)
    assert land.classify_paths([".gitignore"], tmap) == ("T1", False)
    assert land.classify_paths(["backend/app/data/fmp.py"], tmap) == ("T1", False)
    assert land.classify_paths(["backend/app/domain/valuation.py"], tmap) == ("T1", False)
    assert land.classify_paths(["backend/app/domain/new_module.py"], tmap) == ("T1", False)
    assert land.classify_paths(["backend/app/domain/sub/new_module.py"], tmap) == ("T1", False)
    assert land.classify_paths(["frontend/src/App.tsx"], tmap) == ("T2", False)
    assert land.classify_paths(["backend/tests/test_refresh.py"], tmap) == ("T2", False)
    assert land.classify_paths(["docs/PRD.md"], tmap) == ("T3", False)
    assert land.classify_paths([".github/PULL_REQUEST_TEMPLATE.md"], tmap) == ("T3", False)
    assert land.classify_paths([".agents/skills/tradingboard-operator/SKILL.md"], tmap) == (
        "T3",
        False,
    )
    assert land.classify_paths(["docs/PRD.md", "frontend/src/App.tsx"], tmap) == ("T2", False)
    assert land.classify_paths(["frontend/src/App.tsx", "backend/app/db.py"], tmap) == ("T1", False)


def test_malformed_tier_map_fails_closed_with_gate_error():
    bad_colon = "default_tier: T2\nlimits:\n  max_auto_lands_per_day 5\ngate_infra:\n  - Makefile\n"
    with pytest.raises(land.GateError, match="unexpected tier-map.yaml entry"):
        land.parse_tier_map_text(bad_colon)

    bad_int = (
        "default_tier: T2\nlimits:\n  max_auto_lands_per_day: nope\ngate_infra:\n  - Makefile\n"
    )
    with pytest.raises(land.GateError, match="invalid integer"):
        land.parse_tier_map_text(bad_int)

    bad_quote = 'default_tier: T2\ngate_infra:\n  - "tier-map.yaml\n'
    with pytest.raises(land.GateError, match="invalid quoted value"):
        land.parse_tier_map_text(bad_quote)

    quoted_ok = (
        'default_tier: "T2"\n'
        "gate_infra:\n"
        '  - "tier-map.yaml"\n'
        "tiers:\n"
        "  T1:\n"
        "    - 'backend/app/db.py'\n"
    )
    tmap = land.parse_tier_map_text(quoted_ok)
    assert land.classify_paths(["tier-map.yaml"], tmap) == ("T1", True)
    assert land.classify_paths(["backend/app/db.py"], tmap) == ("T1", False)


def test_verify_control_tb_refuses_port_4200_and_nested_evidence_dir(capsys):
    rc_port = control_tb.main(["launch", "--run-id", "guard-test", "--port", "4200"])
    assert rc_port == 1
    assert "4200" in capsys.readouterr().err

    rc_dir = control_tb.main(
        [
            "launch",
            "--run-id",
            "guard-test",
            "--port",
            "4299",
            "--evidence-dir",
            "/tmp/tb-verify-guard-test/inside",
        ]
    )
    assert rc_dir == 1
    assert "evidence-dir" in capsys.readouterr().err


def test_verify_control_tb_refuses_bad_run_id_and_prod_db_in_cli(tmp_path, capsys):
    assert control_tb.main(["cleanup", "--run-id", "../escape"]) == 1
    assert "invalid --run-id" in capsys.readouterr().err

    assert control_tb.main(["launch", "--run-id", "foo/bar", "--port", "4299"]) == 1
    assert "invalid --run-id" in capsys.readouterr().err

    run_id = f"cli-guard-{os.getpid()}"
    sdir = control_tb._state_dir(run_id)
    sdir.mkdir(parents=True, exist_ok=True)
    iso_db = tmp_path / "isolated.sqlite"
    iso_db.write_bytes(b"")
    (sdir / "state.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "pid": 0,
                "port": 4299,
                "url": "http://127.0.0.1:4299",
                "db_path": str(iso_db),
                "evidence_dir": str(tmp_path / "evidence"),
            }
        ),
        encoding="utf-8",
    )
    try:
        for bad_args in (
            ["--db", "data/tradingboard.sqlite"],
            ["--db=data/tradingboard.sqlite"],
            ["--db", "../data/tradingboard.sqlite"],
            ["--db", "/tmp/tradingboard.sqlite"],
            ["--db=data/other.sqlite"],
        ):
            rc = control_tb.main(["cli", "--run-id", run_id, "--", "snapshot", "market", *bad_args])
            assert rc == 1
            assert "refused non-isolated database path" in capsys.readouterr().err

        # pid <= 0 in state.json must be refused before os.killpg(0, ...)
        rc_clean = control_tb.main(["cleanup", "--run-id", run_id])
        assert rc_clean == 1
        assert "invalid pid" in capsys.readouterr().err
    finally:
        shutil.rmtree(sdir, ignore_errors=True)


def _collect_cli_long_flags(parser: argparse.ArgumentParser) -> set[str]:
    flags: set[str] = set()
    for action in parser._actions:
        for opt in action.option_strings:
            if opt.startswith("--"):
                flags.add(opt)
            else:
                pass
        if isinstance(action, argparse._SubParsersAction):
            for sub in action.choices.values():
                flags.update(_collect_cli_long_flags(sub))
        else:
            pass
    return flags


def test_control_tb_known_full_flags_exact_parity_with_tb_cli_parser():
    """Guard against CLI flag drift between `app.cli._parser` and `control_tb.KNOWN_FULL_FLAGS`."""
    from app.cli import _parser

    actual_flags = _collect_cli_long_flags(_parser())
    missing = sorted(actual_flags - control_tb.KNOWN_FULL_FLAGS)
    extra = sorted(control_tb.KNOWN_FULL_FLAGS - actual_flags)
    assert missing == [], f"control_tb.KNOWN_FULL_FLAGS missing live tb CLI flags: {missing}"
    assert extra == [], f"control_tb.KNOWN_FULL_FLAGS contains stale/removed flags: {extra}"
    assert {
        "--require-positive-net-income",
        "--min-revenue-yoy",
        "--min-gross-margin",
        "--max-ttm-pe",
        "--spec",
        "--as-of",
    } <= control_tb.KNOWN_FULL_FLAGS


def test_control_tb_isolation_guards_paths_abbreviations_base_url_env_and_wal_digest(
    tmp_path, monkeypatch
):
    """Comprehensive proof of `control_tb.py` path, abbreviation, base-URL, env & WAL guards."""
    iso_file = tmp_path / "safe.json"
    iso_file.write_text("{}", encoding="utf-8")

    # 1. Every PATH_OPTION rejects data/ and tradingboard.sqlite (including -wal/-shm sidecars).
    for opt in sorted(control_tb.PATH_OPTIONS):
        for bad_val in (
            "data/tradingboard.sqlite",
            "../data/tradingboard.sqlite",
            "/tmp/tradingboard.sqlite",
            "/tmp/tradingboard.sqlite-wal",
            str(REPO_ROOT / "data" / "any.json"),
        ):
            with pytest.raises(ValueError, match="refused non-isolated database path"):
                control_tb._extract_db_args([opt, bad_val])
            with pytest.raises(ValueError, match="refused non-isolated database path"):
                control_tb._extract_db_args([f"{opt}={bad_val}"])

    # Missing value after path option and embedded '--' separator must fail closed.
    with pytest.raises(ValueError, match="requires a path argument"):
        control_tb._extract_db_args(["--db"])
    with pytest.raises(ValueError, match="embedded '--' separator"):
        control_tb._extract_db_args(["snapshot", "market", "--", "--db", str(iso_file)])

    # 2. Prefix abbreviations of PATH_OPTIONS are rejected; full known flags & isolated paths pass.
    for abbrev in ("--d", "--fi", "--sp", "--pa", "--wo", "--legacy-p", "--symbols-f"):
        with pytest.raises(ValueError, match="abbreviated path option"):
            control_tb._extract_db_args([abbrev, str(iso_file)])

    digested, has_db = control_tb._extract_db_args(
        [
            "momentum",
            "scan",
            "--db",
            str(iso_file),
            "--require-positive-net-income",
            "--min-revenue-yoy",
            "10",
            "--min-gross-margin",
            "30",
            "--max-ttm-pe",
            "40",
        ]
    )
    assert has_db is True
    assert digested == [iso_file.resolve()]

    # Strategy CLI `--spec` accepts IDs/keys and isolated spec files while blocking `data/`.
    strat_digested, strat_has_db = control_tb._extract_db_args(
        ["strategy", "signal", "--spec", "1", "--as-of", "2026-11-27", "--format", "json"]
    )
    assert strat_has_db is False
    assert strat_digested == []
    strat_key_digested, _ = control_tb._extract_db_args(
        ["strategy", "signal", "--spec", "synth_spy_sma50_tr", "--format", "json"]
    )
    assert strat_key_digested == []
    with pytest.raises(ValueError, match="refused non-isolated database path"):
        control_tb._extract_db_args(["strategy", "backtest", "--spec", "data/evil-spec.json"])
    with pytest.raises(ValueError, match="abbreviated path option"):
        control_tb._extract_db_args(["strategy", "backtest", "--sp", str(iso_file)])

    # 3. `--base` URL guard refuses 4200, non-loopback, wrong port, creds, missing port & abbrevs.
    expected = "http://127.0.0.1:4291"
    for bad_url in (
        "",
        "ftp://127.0.0.1:4291",
        "http://user:pass@127.0.0.1:4291",
        "http://example.com:4291",
        "http://127.0.0.1",
        "http://127.0.0.1:4200",
        "http://127.0.0.1:8000",
        "http://127.0.0.1:4292",
    ):
        with pytest.raises(ValueError):
            control_tb._extract_base_args(["warm", "--base", bad_url], expected_url=expected)
    with pytest.raises(ValueError, match="abbreviated --base option"):
        control_tb._extract_base_args(["warm", "--bas", expected], expected_url=expected)
    assert (
        control_tb._extract_base_args(["warm", "--base", expected], expected_url=expected) is True
    )
    assert (
        control_tb._extract_base_args(["warm", "--format", "json"], expected_url=expected) is False
    )

    # 3b. Unconditional URL guard & leading-flag-aware command detection in `_prepare_cli_args`.
    iso_db_path = tmp_path / "tb-verify-prep" / "verify.sqlite"
    with pytest.raises(ValueError):
        control_tb._prepare_cli_args(
            ["--json", "warm", "--base", "http://127.0.0.1:4200"],
            db_path=iso_db_path,
            isolated_url=expected,
        )
    with pytest.raises(ValueError):
        control_tb._prepare_cli_args(
            ["data", "status", "--api", "http://127.0.0.1:4200"],
            db_path=iso_db_path,
            isolated_url=expected,
        )
    with pytest.raises(ValueError, match="abbreviated --api option"):
        control_tb._prepare_cli_args(
            ["data", "status", "--ap=http://127.0.0.1:4200"],
            db_path=iso_db_path,
            isolated_url=expected,
        )
    prepared_warm, _ = control_tb._prepare_cli_args(
        ["--json", "warm"], db_path=iso_db_path, isolated_url=expected
    )
    assert "--base" in prepared_warm and expected in prepared_warm and "--db" not in prepared_warm
    prepared_api, _ = control_tb._prepare_cli_args(
        ["data", "status", "--api", expected], db_path=iso_db_path, isolated_url=expected
    )
    assert "--api" in prepared_api and "--db" not in prepared_api
    prepared_schema, _ = control_tb._prepare_cli_args(
        ["--compact", "schema", "list"], db_path=iso_db_path, isolated_url=expected
    )
    assert "--db" not in prepared_schema
    prepared_legacy, _ = control_tb._prepare_cli_args(
        ["--json", "legacy", "check"], db_path=iso_db_path, isolated_url=expected
    )
    assert "--db" not in prepared_legacy

    # 4. `_isolated_env` scrubs proxy vars, API keys, and Longbridge creds, and pins isolated DB.
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:8080")
    monkeypatch.setenv("https_proxy", "http://proxy.invalid:8080")
    monkeypatch.setenv("FMP_API_KEY", "secret-fmp")
    monkeypatch.setenv("SEC_USER_AGENT", "secret-ua")
    monkeypatch.setenv("LONGBRIDGE_APP_KEY", "secret-lb")
    monkeypatch.setenv("TRADINGBOARD_API_URL", "http://127.0.0.1:4200")
    monkeypatch.setenv("TRADINGBOARD_LEGACY_PANEL", "/tmp/some-legacy.xlsx")
    iso_db = tmp_path / "tb-verify-test" / "verify.sqlite"
    iso_db.parent.mkdir(parents=True, exist_ok=True)
    iso_db.write_bytes(b"sqlite-header")
    env = control_tb._isolated_env(iso_db)
    for k in control_tb.PROXY_ENV_KEYS:
        assert k not in env
    assert "LONGBRIDGE_APP_KEY" not in env
    assert env["FMP_API_KEY"] == ""
    assert env["TRADINGBOARD_API_URL"] == ""
    assert env["SEC_USER_AGENT"] == ""
    assert env["TRADINGBOARD_DB"] == str(iso_db)
    assert env["TRADINGBOARD_LEGACY_DIR"] == str(iso_db.parent / "absent-legacy")
    assert env["TRADINGBOARD_LEGACY_PANEL"] == ""
    assert env["NO_PROXY"] == "127.0.0.1,localhost,::1"

    # 5. `_db_state_digest` detects both main file and `-wal` sidecar mutations.
    d0 = control_tb._db_state_digest(iso_db)
    wal = Path(f"{iso_db}-wal")
    wal.write_bytes(b"wal-frame-1")
    d1 = control_tb._db_state_digest(iso_db)
    wal.write_bytes(b"wal-frame-2")
    d2 = control_tb._db_state_digest(iso_db)
    assert len({d0, d1, d2}) == 3


def test_control_tb_seed_supports_v33_strategy_total_return_and_fail_closed_signal(tmp_path):
    """Verify synthetic verification DB seeds SPY TR dividends, US3M, and strategy #1 cleanly."""
    from datetime import UTC, datetime

    from app.data import store
    from app.db import connect
    from app.domain import strategy_spec as sp
    from app.screens import strategies as strategies_screen

    db_path = tmp_path / "verify.sqlite"
    as_of = control_tb._seed_synthetic_db(db_path)
    assert as_of == "2026-11-27"

    conn = connect(db_path, readonly=True)
    try:
        spy_bars = store.get_bars(conn, "SPY")
        assert len(spy_bars) >= 1800
        assert spy_bars[0].date < "2020-01-01"
        assert spy_bars[-1].date == as_of

        cov = store.get_dividend_coverage(conn, "SPY")
        assert cov is not None
        assert cov[0] == spy_bars[0].date
        assert cov[1] == as_of
        assert len(store.get_dividends(conn, "SPY")) >= 25

        us3m_pts = store.get_series(conn, "US3M")
        assert len(us3m_pts) >= 1800
        assert us3m_pts[0][0] == spy_bars[0].date

        strat_row = store.get_strategy(conn, 1)
        assert strat_row is not None
        assert strat_row["key"] == "synth_spy_sma50_tr"
        parsed_spec = sp.parse_strategy_spec_json(str(strat_row["definition_json"]))
        assert parsed_spec.return_basis == "total_return"
        assert parsed_spec.execution.cash_yield == "US3M"

        now = datetime(2026, 11, 28, 0, 0, tzinfo=UTC)
        live_sig = strategies_screen.build_target_exposure_signal(
            conn, spec=parsed_spec, strategy_row=strat_row, as_of=None, now=now
        )
        assert live_sig["schema_version"] == "target_exposure/1"
        assert live_sig["complete"] is True
        assert live_sig["return_basis"] == "total_return"
        assert live_sig["sleeve_exposure"] == 1.0
        assert len(live_sig["legs"]) == 1
        assert live_sig["legs"][0]["symbol"] == "SPY"
        assert live_sig["legs"][0]["state"]["code"] == "active_full"
        ref_stop = live_sig["legs"][0]["reference_stop"]
        assert ref_stop is not None
        assert ref_stop["type"] == "atr_trail"
        assert ref_stop["price_basis_enum"]["code"] == "split_adj_div_unadj"
        assert ref_stop["valid_for_session"] == live_sig["signal_for_session"]

        fc_sig = strategies_screen.build_target_exposure_signal(
            conn, spec=parsed_spec, strategy_row=strat_row, as_of="2019-04-01", now=now
        )
        assert fc_sig["complete"] is False
        assert fc_sig["sleeve_exposure"] is None
        assert fc_sig["actionable"] is False
        assert len(fc_sig["missing_reasons"]) >= 1
    finally:
        conn.close()
