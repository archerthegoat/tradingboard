"""Unit tests for v19 `ops/research/loop_b_runner.py` prefilter, audit, protocol, & diversity."""

from __future__ import annotations

import ast
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_runner() -> Any:
    path = REPO_ROOT / "ops" / "research" / "loop_b_runner.py"
    spec = importlib.util.spec_from_file_location("tb_test_loop_b_runner_v19", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["tb_test_loop_b_runner_v19"] = mod
    spec.loader.exec_module(mod)
    return mod


runner = _load_runner()


def test_stage1_rank_prefers_active_excess_metric_over_raw_sharpe():
    cand_active = {
        "prefilter": {
            "thresholds": {"objective_enum": "risk_adjusted"},
            "observed": {
                "excess_ir_b": 0.45,
                "stat_obs_stage_a": 0.40,
                "dev_sharpe_b": 0.20,
                "dev_max_dd_pct": 14.0,
            },
        }
    }
    cand_raw = {
        "prefilter": {
            "thresholds": {"objective_enum": "risk_adjusted"},
            "observed": {
                "excess_ir_b": 0.10,
                "stat_obs_stage_a": 0.12,
                "dev_sharpe_b": 1.20,
                "dev_max_dd_pct": 10.0,
            },
        }
    }
    assert runner._stage1_rank_key("strategy", cand_active) > runner._stage1_rank_key(
        "strategy", cand_raw
    )
    assert (
        runner._extract_active_excess_metric_obj(
            SimpleNamespace(excess_ir_b=0.33, stat_obs_stage_a=0.22, dev_sharpe_b=0.99)
        )
        == 0.33
    )
    assert (
        runner._extract_active_excess_metric_obj(
            SimpleNamespace(stat_obs_stage_a=0.22, dev_sharpe_b=0.99)
        )
        == 0.22
    )
    assert runner._extract_active_excess_metric_obj(SimpleNamespace(dev_sharpe_b=0.55)) == 0.55


def test_stage0_drawdown_giveup_cap_is_1pp_and_audit_handles_rw_and_ro_db(tmp_path: Path):
    assert runner.MAX_DRAWDOWN_CAGR_GIVEUP_PP == 1.0
    assert runner.DEFAULT_PROTOCOL_VERSION == "strategy-proto-v1.4"
    assert runner.DEFAULT_MAX_PER_FAMILY == 2

    db_path = tmp_path / "audit.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE screening_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            kind TEXT NOT NULL,
            hypothesis_family TEXT NOT NULL,
            spec_hash TEXT NOT NULL,
            stage TEXT NOT NULL,
            reason TEXT,
            UNIQUE (kind, hypothesis_family, spec_hash)
        )
        """
    )
    conn.commit()
    conn.close()

    rows = [
        ("drawdown:EQUITY_SPX", "a" * 64, "perf_threshold"),
        ("drawdown:EQUITY_SPX", "b" * 64, "stage0_correlated"),
    ]
    logged_1 = runner._record_stage0_audit_rows(db_path, rows)
    logged_2 = runner._record_stage0_audit_rows(db_path, rows)
    assert logged_1 == 2
    assert logged_2 == 0  # idempotent INSERT OR IGNORE

    verify_conn = sqlite3.connect(str(db_path))
    cnt = verify_conn.execute(
        "SELECT COUNT(*) FROM screening_audit WHERE stage = 'stage0_grid_rejected'"
    ).fetchone()[0]
    tables = {
        r[0]
        for r in verify_conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    verify_conn.close()
    assert cnt == 2
    assert "strategy_trials" not in tables

    # Missing table / read-only DB fails silently without raising.
    ro_db = tmp_path / "no_audit_table.sqlite"
    ro_conn = sqlite3.connect(str(ro_db))
    ro_conn.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
    ro_conn.commit()
    ro_conn.close()
    assert runner._record_stage0_audit_rows(ro_db, rows) == 0


def test_loop_b_family_diversity_cap_and_protocol_flag_forwarding(tmp_path: Path):
    queue_dir = tmp_path / "queue" / "strategies"
    queue_dir.mkdir(parents=True)
    state_dir = tmp_path / "state"
    state_dir.mkdir()

    for idx in range(3):
        spec = {
            "schema_version": "strategy/3",
            "name": f"SPX Drawdown Variant {idx + 1}",
            "universe": {"symbols": ["SPY"]},
            "regime": {"mode": "signal"},
            "sizing": {"mode": "single_asset"},
            "objective_enum": "drawdown",
        }
        (queue_dir / f"spx_{idx + 1}.json").write_text(json.dumps(spec), encoding="utf-8")

    # Stub tb CLI that advertises --protocol-version on --help and records argv.
    argv_log = tmp_path / "argv.log"
    tb_stub = tmp_path / "tb_proto_stub.py"
    tb_stub.write_text(
        "import hashlib, json, sys\n"
        f"log_path = {str(argv_log)!r}\n"
        "if '--help' in sys.argv:\n"
        "    print('usage: tb strategies qualify [--protocol-version PROTO]')\n"
        "    raise SystemExit(0)\n"
        "with open(log_path, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "commit = '--commit' in sys.argv\n"
        "spec_arg = [a for a in sys.argv if a.startswith('--spec=')][0]\n"
        "h = hashlib.sha256(spec_arg.encode()).hexdigest()\n"
        "print(json.dumps({'data': {\n"
        "    'spec_hash': h,\n"
        "    'hypothesis_family': 'drawdown:EQUITY_SPX',\n"
        "    'ledger_touched': commit,\n"
        "    'promote_ready': False,\n"
        "    'stage': 'dev_done',\n"
        "    'prefilter': {\n"
        "        'passed': True,\n"
        "        'thresholds': {'objective_enum': 'drawdown'},\n"
        "        'observed': {'delta_ulcer_pp': 1.5, 'delta_mdd_pp': 2.0},\n"
        "    },\n"
        "}}))\n",
        encoding="utf-8",
    )

    args = runner.build_parser().parse_args(
        [
            "--queue-dir",
            str(tmp_path / "queue"),
            "--state-dir",
            str(state_dir),
            "--api",
            "http://127.0.0.1:4200",
            "--tb-cmd",
            f"{sys.executable} {tb_stub}",
            "--max-daily-trials",
            "5",
            "--max-per-family",
            "2",
            "--utc-date",
            "2026-12-26",
            "--once",
            "--json",
        ]
    )
    assert args.protocol_version == "strategy-proto-v1.4"
    summary = runner.run_cycle(args)
    assert summary["oos_accessed"] is False
    assert summary["protocol_version"] == "strategy-proto-v1.4"
    assert summary["counts"]["stage1_passed"] == 3
    assert summary["counts"]["stage2_committed"] == 2
    assert summary["counts"]["deferred_diversity"] == 1
    assert summary["counts"]["stage0_audit_logged"] == 0

    calls = [json.loads(line) for line in argv_log.read_text(encoding="utf-8").splitlines()]
    commit_calls = [c for c in calls if "--commit" in c]
    assert len(commit_calls) == 2
    for c in commit_calls:
        idx_flag = c.index("--protocol-version")
        assert c[idx_flag + 1] == "strategy-proto-v1.4"

    inbox_md = (state_dir / "inbox" / "2026-12-26.md").read_text(encoding="utf-8")
    assert "## Deferred by Family Diversity Cap (`max_per_family`)" in inbox_md

    # Verify BARE_IF_LIMIT = 0 on loop_b_runner.py and this test file.
    for py_path in (REPO_ROOT / "ops" / "research" / "loop_b_runner.py", Path(__file__).resolve()):
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        bare_ifs = [
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse
        ]
        assert bare_ifs == [], f"Bare if found in {py_path} at lines {bare_ifs}"
