"""Tests for Stage-0 Factor CTA Compiler, `--mode factor-propose`, and `--factor-mining`."""

from __future__ import annotations

import ast
import importlib.util
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

import pytest

from app.domain import factor_screen as fs
from app.domain import strategy_spec as sp

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


compiler_mod = _load_module(
    "tb_test_factor_cta_compiler", REPO_ROOT / "ops" / "research" / "factor_cta_compiler.py"
)
agent_mod = _load_module(
    "tb_test_ds_agent_factors", REPO_ROOT / "ops" / "research" / "deepseek_research_agent.py"
)
runner_mod = _load_module(
    "tb_test_loop_b_factors", REPO_ROOT / "ops" / "research" / "loop_b_runner.py"
)


class _FakeHTTPResp:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._buf = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._buf

    def __enter__(self) -> _FakeHTTPResp:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _orth_series(phase: float, n: int = 120) -> list[float]:
    return [0.01 * math.sin(phase + 0.17 * i) for i in range(n)]


def test_compile_factors_to_strategy3_deterministic_and_schema_valid():
    surviving = [
        {
            "expr_hash": "1" * 64,
            "expression": "ema(16) - ema(64)",
            "name": "Dual EMA Trend",
            "family": "trend",
            "status": "passed",
            "mimic_returns": _orth_series(0.0),
        },
        {
            "expr_hash": "2" * 64,
            "expression": "vol(20)",
            "name": "Low Realized Vol",
            "family": "vol_regime",
            "status": "passed",
            "mimic_returns": _orth_series(math.pi / 2.0),
        },
        {
            "expr_hash": "3" * 64,
            "expression": "cs_rank(rs(126, SPY))",
            "name": "Sector RS Rank",
            "family": "cross_sectional",
            "status": "passed",
            "mimic_returns": [0.008 * math.cos(0.41 * i) for i in range(120)],
        },
    ]

    specs_a = compiler_mod.compile_factors_to_strategy3(
        surviving, max_combos=3, utc_date="2026-12-20"
    )
    specs_b = compiler_mod.compile_factors_to_strategy3(
        surviving, max_combos=3, utc_date="2026-12-20"
    )
    assert specs_a == specs_b
    assert len(specs_a) == 3

    for raw_spec in specs_a:
        parsed = sp.parse_strategy_spec(raw_spec)
        assert parsed.schema_version == "strategy/3"
        assert parsed.execution.fill_convention == "next_open"
        assert parsed.execution.rebalance_band == 0.05
        assert parsed.execution.rebalance_cadence in {"weekly", "monthly"}
        assert parsed.execution.defensive_asset in {"SHY", "IEF"}
        assert parsed.execution.defensive_asset not in parsed.universe.symbols
        assert parsed.sizing.mode in {"cov_vol_target", "vol_target", "inv_vol"}


def test_factor_registry_enforces_daily_64_cap(tmp_path: Path):
    reg_path = tmp_path / "factor_registry.json"
    reg = compiler_mod.load_factor_registry(reg_path, "2026-12-20")
    assert reg["schema_version"] == "tb.loop_b.factor_registry/1"
    assert compiler_mod.remaining_daily_budget(reg) == 64

    for idx in range(64):
        compiler_mod.record_screened_factor(
            reg,
            utc_date="2026-12-20",
            expression=f"roc({idx + 1})",
            name=f"roc_{idx + 1}",
            family="trend",
            economic_hypothesis="momentum hypothesis",
            strategy3_mapping={"role": "selection.filter_signal"},
            screen_result={"valid": True, "passed": False, "failed_reasons": ["ic_mag_ok"]},
        )
    assert reg["daily_screened_count"] == 64
    assert compiler_mod.remaining_daily_budget(reg) == 0

    with pytest.raises(compiler_mod.FactorCapExceededError):
        compiler_mod.record_screened_factor(
            reg,
            utc_date="2026-12-20",
            expression="roc(65)",
            name="roc_65",
            family="trend",
            economic_hypothesis="overflow",
            strategy3_mapping={},
            screen_result={"valid": True, "passed": False},
        )

    compiler_mod.save_factor_registry(reg_path, reg)
    # Next UTC day resets daily counter while retaining registry history.
    reg_next = compiler_mod.load_factor_registry(reg_path, "2026-12-21")
    assert reg_next["daily_screened_count"] == 0
    assert len(reg_next["factors"]) == 64


def test_deepseek_factor_propose_mode_filters_duplicates_and_bad_tokens(tmp_path: Path):
    key_file = tmp_path / "ds.key"
    key_file.write_text("sk-fake-unit-key\n", encoding="utf-8")
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "factor_registry.json").write_text(
        json.dumps(
            {
                "schema_version": "tb.loop_b.factor_registry/1",
                "utc_date": "2026-12-19",
                "daily_screened_count": 3,
                "max_daily_candidates": 64,
                "factors": [
                    {"expression": "roc(21)", "status": "rejected"},
                ],
            }
        ),
        encoding="utf-8",
    )

    payload = {
        "factors": [
            {
                "name": "Already Rejected",
                "expression": "roc(21)",
                "family": "trend",
                "economic_hypothesis": "dup test",
                "strategy3_mapping": {"role": "selection.filter_signal"},
            },
            {
                "name": "Unsafe Code",
                "expression": "__import__('os')",
                "family": "trend",
                "economic_hypothesis": "unsafe",
                "strategy3_mapping": {},
            },
            {
                "name": "EMA Trend Spread",
                "expression": "ema(16) - ema(64)",
                "family": "trend",
                "economic_hypothesis": "intermediate trend persistence",
                "strategy3_mapping": {"primitive": "ema_cross"},
            },
            {
                "name": "Vol Regime Filter",
                "expression": "ts_zscore(vol(20), 63)",
                "family": "vol_regime",
                "economic_hypothesis": "calm regimes support trend carry",
                "strategy3_mapping": {"primitive": "realized_vol"},
            },
            {
                "name": "CS RS Rank",
                "expression": "cs_rank(rs(126, SPY))",
                "family": "cross_sectional",
                "economic_hypothesis": "cross-asset relative strength rotation",
                "strategy3_mapping": {"role": "selection.rank_by_rel_strength_benchmark"},
            },
        ]
    }

    def _opener(req: Any, timeout: float = 120.0) -> _FakeHTTPResp:
        body = json.loads(req.data.decode("utf-8"))
        assert "roc(21)" in body["messages"][1]["content"]
        return _FakeHTTPResp(
            {
                "choices": [{"message": {"content": json.dumps(payload)}}],
                "usage": {"total_tokens": 300},
            }
        )

    res = agent_mod.run_factor_propose_mode(
        state_dir=state_dir,
        utc_date="2026-12-20",
        target_count=6,
        environ={"DEEPSEEK_KEY_FILE": str(key_file)},
        opener=_opener,
    )
    assert res["oos_accessed"] is False
    assert res["skipped_duplicates"] == 1
    assert res["rejected_count"] == 1
    assert res["accepted_count"] == 3
    assert (state_dir / "factor_proposals.json").is_file()


def test_loop_b_factor_mining_offline_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    queue_dir = tmp_path / "queue"
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    cand_file = tmp_path / "proposals.json"
    cand_file.write_text(
        json.dumps(
            {
                "factors": [
                    {
                        "name": "EMA Trend",
                        "expression": "ema(16) - ema(64)",
                        "family": "trend",
                        "economic_hypothesis": "trend carry",
                        "strategy3_mapping": {"primitive": "ema_cross"},
                    },
                    {
                        "name": "Low Vol",
                        "expression": "vol(20)",
                        "family": "vol_regime",
                        "economic_hypothesis": "vol scaling",
                        "strategy3_mapping": {"primitive": "realized_vol"},
                    },
                    {
                        "name": "Rel Strength",
                        "expression": "cs_rank(rs(63, SPY))",
                        "family": "cross_sectional",
                        "economic_hypothesis": "momentum rotation",
                        "strategy3_mapping": {"role": "rank"},
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-loopb-tok")
    monkeypatch.setenv("TB_HUMAN_TOKEN", "human-should-be-stripped")

    mimic_map = {
        "ema(16) - ema(64)": _orth_series(0.0),
        "vol(20)": _orth_series(math.pi / 2.0),
        "cs_rank(rs(63, SPY))": [0.008 * math.cos(0.41 * i) for i in range(120)],
    }
    captured_auth: list[str | None] = []

    def _fake_http(req: Any, timeout: float = 60.0) -> _FakeHTTPResp:
        captured_auth.append(req.get_header("Authorization"))
        body = json.loads(req.data.decode("utf-8"))
        expr = body["expression"]
        return _FakeHTTPResp(
            {
                "schema_version": "tb.math.factor_screen/1",
                "oos_accessed": False,
                "dev_cutoff": "2022-12-01",
                "result": {
                    "valid": True,
                    "passed": True,
                    "rank_ic_mean": 0.05,
                    "rank_ic_ir": 0.80,
                    "ts_ic_mean": 0.04,
                    "lag1_autocorr": 0.90,
                    "max_corr_registry": 0.10,
                    "hac_alpha_t_stat": 2.1,
                    "failed_reasons": [],
                    "mimic_returns": mimic_map[expr],
                },
            }
        )

    fm_res = runner_mod._run_factor_mining_stage(
        queue_dir=queue_dir,
        state_dir=state_dir,
        utc_date="2026-12-20",
        api_url="http://127.0.0.1:4200",
        propose_cmd="",
        candidates_file=cand_file,
        timeout=60,
        dry_run=False,
        max_compiled=3,
        opener=_fake_http,
    )
    assert fm_res["oos_accessed"] is False
    assert fm_res["screened"] == 3
    assert fm_res["passed_new"] == 3
    assert fm_res["compiled"] == 3
    assert captured_auth == ["Bearer agent-loopb-tok"] * 3

    compiled_files = sorted((queue_dir / "strategies").glob("fm_*.json"))
    assert len(compiled_files) == 3
    for path in compiled_files:
        spec_obj = json.loads(path.read_text(encoding="utf-8"))
        parsed = sp.parse_strategy_spec(spec_obj)
        assert parsed.schema_version == "strategy/3"
        assert parsed.execution.fill_convention == "next_open"

    # Round-trip through Loop (b) `run_cycle` with stubbed `tb` CLI (no TB_HUMAN_TOKEN, <=5 budget).
    tb_stub = tmp_path / "tb_stub.py"
    tb_stub.write_text(
        "import json, os, sys\n"
        "assert 'TB_HUMAN_TOKEN' not in os.environ\n"
        "commit = '--commit' in sys.argv\n"
        "h = sys.argv[2][:8] + '0' * 56\n"
        "for a in sys.argv:\n"
        "    if a.startswith('--spec='):\n"
        "        import hashlib\n"
        "        h = hashlib.sha256(a.encode()).hexdigest()\n"
        "print(json.dumps({'data': {'spec_hash': h, 'ledger_touched': commit, "
        "'promote_ready': False, 'stage': 'dev_done', 'prefilter': {'passed': True, "
        "'observed': {'dev_sharpe_b': 0.7, 'dev_max_dd_pct': 12.0}}}}))\n",
        encoding="utf-8",
    )
    args = runner_mod.build_parser().parse_args(
        [
            "--queue-dir",
            str(queue_dir),
            "--state-dir",
            str(state_dir),
            "--api",
            "http://127.0.0.1:4200",
            "--tb-cmd",
            f"{sys.executable} {tb_stub}",
            "--max-daily-trials",
            "5",
            "--utc-date",
            "2026-12-20",
            "--once",
            "--json",
        ]
    )
    cycle_summary = runner_mod.run_cycle(args)
    assert cycle_summary["oos_accessed"] is False
    assert cycle_summary["counts"]["queued"] == 3
    assert cycle_summary["counts"]["stage1_passed"] == 3
    assert cycle_summary["counts"]["stage2_committed"] == 3
    assert cycle_summary["budget"]["used_after"] == 3
    assert cycle_summary["budget"]["max_daily_trials"] == 5

    # Cross-day dedup: identical surviving factors on next UTC date must emit identical spec hashes
    # (no utc_date baked into spec['name']) and skip re-queuing duplicates even after archiving.
    archived_files = [state_dir / "archive" / "2026-12-20" / p.name for p in compiled_files]
    assert all(p.is_file() for p in archived_files)
    assert list((queue_dir / "strategies").glob("fm_2026-12-20_*.json")) == []
    spec_day1 = json.loads(archived_files[0].read_text(encoding="utf-8"))
    assert "2026-12-20" not in spec_day1["name"]
    next_day_specs = compiler_mod.compile_factors_to_strategy3(
        [
            f
            for f in compiler_mod.load_factor_registry(
                state_dir / "factor_registry.json", "2026-12-21"
            )["factors"]
            if f["status"] == "passed"
        ],
        utc_date="2026-12-21",
        max_combos=3,
    )
    assert len(next_day_specs) == 3
    assert {compiler_mod._canonical_hash(s) for s in next_day_specs} == {
        compiler_mod._canonical_hash(json.loads(p.read_text(encoding="utf-8")))
        for p in archived_files
    }
    fm_day2 = runner_mod._run_factor_mining_stage(
        queue_dir=queue_dir,
        state_dir=state_dir,
        utc_date="2026-12-21",
        api_url="http://127.0.0.1:4200",
        propose_cmd="",
        candidates_file=cand_file,
        timeout=60,
        dry_run=False,
        max_compiled=3,
        opener=_fake_http,
    )
    assert fm_day2["compiled"] == 0
    assert list((queue_dir / "strategies").glob("fm_2026-12-21_*.json")) == []


def test_bare_if_zero_and_privacy_all_new_and_edited_files():
    checked_py = (
        REPO_ROOT / "ops" / "research" / "factor_cta_compiler.py",
        REPO_ROOT / "ops" / "research" / "deepseek_research_agent.py",
        REPO_ROOT / "ops" / "research" / "loop_b_runner.py",
        REPO_ROOT / "backend" / "app" / "domain" / "factor_screen.py",
        Path(__file__).resolve(),
    )
    for py_path in checked_py:
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        bare_ifs = [
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse
        ]
        assert bare_ifs == [], f"Bare if found in {py_path} at lines {bare_ifs}"

    home_re = re.compile(
        r"(?:^|[\s\"'=])(?:/[Uu]sers/|/[Hh]ome/)|BEGIN RSA " + r"PRIVATE KEY|sk-[A-Za-z0-9]{20,}"
    )
    for txt_path in (*checked_py, REPO_ROOT / "ops" / "systemd" / "tb-research-loop.service.tmpl"):
        assert home_re.search(txt_path.read_text(encoding="utf-8")) is None, txt_path


def test_factor_propose_validation_and_prompt_rs_and_sign_rules():
    prompt = agent_mod._FACTOR_PROPOSE_SYSTEM_PROMPT
    assert "rs(63, 252)" in prompt
    assert "'SPY'" in prompt
    assert "-(vol(21) / vol(126))" in prompt
    assert "rank_ic_ir >= 0.40" in prompt
    assert "hac_alpha_t_stat > 1.5" in prompt

    def _cand(expr: str) -> dict[str, Any]:
        return {
            "name": "Bounded Candidate",
            "expression": expr,
            "family": "cross_sectional",
            "economic_hypothesis": "test hypothesis",
            "strategy3_mapping": {"role": "rank"},
        }

    ok_bad_bench, msg_bad_bench = agent_mod.validate_proposed_factor(_cand("cs_rank(rs(63, 252))"))
    assert ok_bad_bench is False
    assert "benchmark" in msg_bad_bench.lower()

    ok_bad_kw, _ = agent_mod.validate_proposed_factor(_cand("rs(63, bench='SPY')"))
    assert ok_bad_kw is False

    ok_bad_win, _ = agent_mod.validate_proposed_factor(_cand("rs(1, 'SPY')"))
    assert ok_bad_win is False

    ok_bad_syntax, msg_bad_syntax = agent_mod.validate_proposed_factor(_cand("roc(63"))
    assert ok_bad_syntax is False
    assert "syntax" in msg_bad_syntax.lower()

    for valid_expr in (
        "cs_rank(rs(63, 'SPY'))",
        "cs_rank(rs(63, SPY))",
        "-(vol(21) / vol(126))",
    ):
        ok, reason = agent_mod.validate_proposed_factor(_cand(valid_expr))
        assert ok is True, f"{valid_expr!r} unexpectedly rejected: {reason}"

    # Real 2026-12-22 depth-5 proposals rejected client-side before hitting Core 422.
    for depth5_expr in (
        "cs_rank(roc(126) / (vol(126) + 1)) - cs_rank(vol(21))",
        "cs_rank(ema(21) / ema(63) - 1) - cs_rank(roc(126))",
    ):
        ok_d5, msg_d5 = agent_mod.validate_proposed_factor(_cand(depth5_expr))
        assert ok_d5 is False
        assert "AST depth exceeds max 4" in msg_d5

    # System prompt documents depth budget rule.
    assert "Depth budget rule:" in agent_mod._FACTOR_PROPOSE_SYSTEM_PROMPT
    assert "depth 5 (INVALID)" in agent_mod._FACTOR_PROPOSE_SYSTEM_PROMPT

    # Node cap (>12 nodes) rejection & explicit boundary/parity check vs frozen factor_screen.py.
    too_many_nodes = (
        "((roc(5) + roc(10)) + (roc(21) + roc(63))) + ((vol(5) + vol(10)) + (vol(21) + vol(63)))"
    )
    ok_nodes, msg_nodes = agent_mod.validate_proposed_factor(_cand(too_many_nodes))
    assert ok_nodes is False
    assert "AST node count exceeds max 12" in msg_nodes

    parity_cases = (
        "cs_rank(roc(126) / vol(63)) - cs_rank(vol(21))",
        "clip(ts_zscore(roc(21), 63), -2.5, 2.5)",
        "cs_rank(rs(63, 'SPY'))",
        "cs_rank(rs(63, SPY))",
        "-(vol(21) / vol(126))",
        "roc(1)",
        "ema(504)",
        "cs_rank(roc(126) / (vol(126) + 1)) - cs_rank(vol(21))",
        "cs_rank(ema(21) / ema(63) - 1) - cs_rank(roc(126))",
        too_many_nodes,
        "abs(roc(21))",
        "roc(0)",
        "ema(1)",
        "ema(505)",
        "clip(roc(21), 2.0, 1.0)",
        "~roc(21)",
        "roc(21) ** 2",
        "roc(21) + True",
        "cs_rank(roc(21), 2)",
        "rs(63, 252)",
    )
    for expr in parity_cases:
        agent_ok, agent_msg = agent_mod.validate_proposed_factor(_cand(expr))
        try:
            fs.parse_factor_expression(expr)
            fs_ok = True
        except fs.FactorExpressionError:
            fs_ok = False
        assert agent_ok is fs_ok, f"parity mismatch for {expr!r}: agent=({agent_ok}, {agent_msg!r})"

    # Standalone _validate_factor_ast strip/empty/length/type parity and non-string rejection.
    assert agent_mod._validate_factor_ast("  roc(21)  ")[0] is True
    assert agent_mod._validate_factor_ast("")[0] is False
    assert agent_mod._validate_factor_ast("roc(21) + " + "1" * 250)[0] is False
    assert agent_mod._validate_factor_ast(123)[0] is False  # type: ignore[arg-type]
    bad_type_cand = _cand("roc(21)")
    bad_type_cand["expression"] = 123
    assert agent_mod.validate_proposed_factor(bad_type_cand)[0] is False


def test_loop_b_status_and_exit_code_on_operational_stage1_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    queue_dir = tmp_path / "queue" / "strategies"
    queue_dir.mkdir(parents=True)
    state_dir_err = tmp_path / "state_err"
    state_dir_deg = tmp_path / "state_deg"

    spec_a = {
        "schema_version": "strategy/3",
        "name": "Alpha Test Strat",
        "universe": {"symbols": ["SPY"]},
        "regime": {"mode": "always_on"},
        "sizing": {"mode": "single_asset"},
    }
    spec_b = {
        "schema_version": "strategy/3",
        "name": "Beta Test Strat",
        "universe": {"symbols": ["QQQ"]},
        "regime": {"mode": "always_on"},
        "sizing": {"mode": "single_asset"},
    }
    (queue_dir / "a.json").write_text(json.dumps(spec_a), encoding="utf-8")
    (queue_dir / "b.json").write_text(json.dumps(spec_b), encoding="utf-8")

    # 1. All Stage-1 calls fail with operational rc=2 -> exit 1 & status=="error".
    tb_fail = tmp_path / "tb_fail.py"
    tb_fail.write_text(
        "import sys\nsys.stderr.write('uv read-only cache error\\n')\nsys.exit(2)\n",
        encoding="utf-8",
    )
    rc_err = runner_mod.main(
        [
            "--queue-dir",
            str(tmp_path / "queue"),
            "--state-dir",
            str(state_dir_err),
            "--api",
            "http://127.0.0.1:4200",
            "--tb-cmd",
            f"{sys.executable} {tb_fail}",
            "--utc-date",
            "2026-12-21",
            "--once",
        ]
    )
    out_err, _ = capsys.readouterr()
    assert rc_err == 1
    assert "status=error" in out_err
    assert "errors=2" in out_err
    inbox_err_json = json.loads(
        (state_dir_err / "inbox" / "2026-12-21.json").read_text(encoding="utf-8")
    )
    assert inbox_err_json["status"] == "error"
    assert len(inbox_err_json["errors"]) == 2
    inbox_err_md = (state_dir_err / "inbox" / "2026-12-21.md").read_text(encoding="utf-8")
    assert "## Errors" in inbox_err_md
    assert "uv read-only cache error" in inbox_err_md

    # 2. One Stage-1 passes/rejects and one fails with rc=2 -> exit 0 & status=="degraded".
    tb_mixed = tmp_path / "tb_mixed.py"
    tb_mixed.write_text(
        "import hashlib, json, sys\n"
        "spec_arg = [a for a in sys.argv if a.startswith('--spec=')][0]\n"
        "if spec_arg.endswith('b.json'):\n"
        "    sys.stderr.write('transient stage1 error\\n')\n"
        "    sys.exit(2)\n"
        "else:\n"
        "    h = hashlib.sha256(spec_arg.encode()).hexdigest()\n"
        "    print(json.dumps({'data': {'spec_hash': h, 'ledger_touched': False, "
        "'prefilter': {'passed': False, 'failed_reasons': ['sharpe']}}}))\n",
        encoding="utf-8",
    )
    rc_deg = runner_mod.main(
        [
            "--queue-dir",
            str(tmp_path / "queue"),
            "--state-dir",
            str(state_dir_deg),
            "--api",
            "http://127.0.0.1:4200",
            "--tb-cmd",
            f"{sys.executable} {tb_mixed}",
            "--utc-date",
            "2026-12-21",
            "--once",
            "--json",
        ]
    )
    out_deg, _ = capsys.readouterr()
    assert rc_deg == 0
    deg_summary = json.loads(out_deg)
    assert deg_summary["status"] == "degraded"
    assert deg_summary["counts"]["stage1_screened"] == 1
    assert deg_summary["counts"]["errors"] == 1


def test_research_loop_service_template_synced():
    svc = (REPO_ROOT / "ops" / "systemd" / "tb-research-loop.service.tmpl").read_text(
        encoding="utf-8"
    )
    assert "UV_CACHE_DIR=__STATE_DIR__/uv-cache" in svc
    assert "--factor-mining" in svc
    assert "--factor-propose-cmd" in svc
    assert "Environment=TB_RESEARCH_HEALTH_FILE=/var/lib/tb-health/loop_b.json" in svc
    assert "ReadWritePaths=__STATE_DIR__ -/var/lib/tb-health" in svc
    assert "ExecStartPre=/usr/bin/env mkdir -p __STATE_DIR__/uv-cache" in svc


def test_loop_b_merge_and_render_factor_mining_across_cycles(tmp_path: Path):
    inbox_json = tmp_path / "2026-12-22.json"

    def _base_summary(fm: dict[str, Any] | None, *, ts: str) -> dict[str, Any]:
        return {
            "schema_version": "tb.loop_b.run/1",
            "status": "ok",
            "utc_date": "2026-12-22",
            "generated_at": ts,
            "transport": "api:http://127.0.0.1:4202",
            "ui_base_url": "http://127.0.0.1:4200",
            "oos_accessed": False,
            "inbox_path": str(tmp_path / "2026-12-22.md"),
            "factor_mining": fm,
            "budget": {
                "max_daily_trials": 5,
                "used_before": 0,
                "used_after": 1,
                "reached": False,
            },
            "counts": {
                "queued": 2,
                "skipped_seen": 0,
                "invalid": 0,
                "stage1_screened": 1,
                "stage1_rejected": 1,
                "stage1_passed": 0,
                "stage2_committed": 0,
                "deferred_budget": 0,
                "promote_ready": 0,
                "errors": 0,
            },
            "survivors": [],
            "stage2_failed": [],
            "stage1_rejected": [],
            "deferred_budget": [],
            "errors": [],
        }

    # Cycle 1 with factor_mining populated.
    fm1 = {
        "invoked": True,
        "status": "ok",
        "oos_accessed": False,
        "propose": {"invoked": True, "returncode": 0},
        "candidates_loaded": 6,
        "skipped_seen": 1,
        "screened": 5,
        "passed_new": 1,
        "daily_screened_count": 5,
        "max_daily_candidates": 64,
        "total_survivors": 1,
        "compiled": 1,
        "queued_files": ["fm_2026-12-22_01_aaaa1111.json"],
        "errors": [{"expression": "bad(1)", "error": "syntax error"}],
    }
    merged1 = runner_mod.merge_daily_inbox_summary(
        inbox_json, _base_summary(fm1, ts="2026-12-22T01:00:00+00:00")
    )
    inbox_json.write_text(json.dumps(merged1), encoding="utf-8")

    # Cycle 2 with factor_mining populated (overlapping queued_files & error -> deduped).
    fm2 = {
        "invoked": True,
        "status": "daily_cap_reached",
        "oos_accessed": False,
        "propose": {"invoked": True, "returncode": 0},
        "candidates_loaded": 4,
        "skipped_seen": 0,
        "screened": 4,
        "passed_new": 0,
        "daily_screened_count": 9,
        "max_daily_candidates": 64,
        "total_survivors": 1,
        "compiled": 1,
        "queued_files": [
            "fm_2026-12-22_01_aaaa1111.json",
            "fm_2026-12-22_02_bbbb2222.json",
        ],
        "errors": [
            {"expression": "bad(1)", "error": "syntax error"},
            {"expression": "bad(2)", "error": "timeout"},
        ],
    }
    merged2 = runner_mod.merge_daily_inbox_summary(
        inbox_json, _base_summary(fm2, ts="2026-12-22T02:00:00+00:00")
    )
    inbox_json.write_text(json.dumps(merged2), encoding="utf-8")
    fm_out = merged2["factor_mining"]
    assert fm_out["invoked"] is True
    assert fm_out["status"] == "daily_cap_reached"
    assert fm_out["oos_accessed"] is False
    assert fm_out["candidates_loaded"] == 10
    assert fm_out["skipped_seen"] == 1
    assert fm_out["screened"] == 9
    assert fm_out["passed_new"] == 1
    assert fm_out["daily_screened_count"] == 9
    assert fm_out["max_daily_candidates"] == 64
    assert fm_out["total_survivors"] == 1
    assert fm_out["compiled"] == 2
    assert fm_out["queued_files"] == [
        "fm_2026-12-22_01_aaaa1111.json",
        "fm_2026-12-22_02_bbbb2222.json",
    ]
    assert len(fm_out["errors"]) == 2

    # Cycle 3 with factor_mining=None preserves prior summary intact.
    merged3 = runner_mod.merge_daily_inbox_summary(
        inbox_json, _base_summary(None, ts="2026-12-22T03:00:00+00:00")
    )
    assert merged3["factor_mining"] == fm_out

    # Stickiness: prev="daily_cap_reached" + cur="ok" stays "daily_cap_reached".
    fm_ok = dict(fm1, status="ok", queued_files=["\x01", "fm_2026-12-22_03_cccc3333.json"])
    sticky = runner_mod.merge_daily_inbox_summary(
        inbox_json, _base_summary(fm_ok, ts="2026-12-22T03:30:00+00:00")
    )
    assert sticky["factor_mining"]["status"] == "daily_cap_reached"

    # Non-skipped status preserved over skipped_no_api, and empty queued_files sums compiled.
    no_api_out = runner_mod._merge_factor_mining(
        {"invoked": True, "status": "ok", "compiled": 2, "queued_files": [], "errors": []},
        {
            "invoked": True,
            "status": "skipped_no_api",
            "compiled": 1,
            "queued_files": [],
            "errors": [],
        },
    )
    assert no_api_out is not None
    assert no_api_out["status"] == "ok"
    assert no_api_out["compiled"] == 3

    # prev=None -> cur=fm, and both None -> None.
    none_json = tmp_path / "2026-12-23.json"
    both_none = runner_mod.merge_daily_inbox_summary(
        none_json, _base_summary(None, ts="2026-12-23T01:00:00+00:00")
    )
    assert both_none["factor_mining"] is None
    none_json.write_text(json.dumps(both_none), encoding="utf-8")
    prev_none_cur_fm = runner_mod.merge_daily_inbox_summary(
        none_json, _base_summary(fm1, ts="2026-12-23T02:00:00+00:00")
    )
    assert prev_none_cur_fm["factor_mining"] == fm1

    md_merged3 = runner_mod.render_daily_inbox(merged3)
    assert "## Stage-0 Factor Mining Summary (Dev-Only, OOS Sealed)" in md_merged3
    assert "Daily Cap: `9/64`" in md_merged3
    assert "Screened: `9`" in md_merged3
    assert "Errors: `2`" in md_merged3

    md_with_fm = runner_mod.render_daily_inbox(sticky)
    assert "Daily Cap: `9/64`" in md_with_fm
    assert "Screened: `14`" in md_with_fm
    assert "Errors: `2`" in md_with_fm
    assert "fm_2026-12-22_01_aaaa1111.json" in md_with_fm
    assert "fm_2026-12-22_02_bbbb2222.json" in md_with_fm
    assert "fm_2026-12-22_03_cccc3333.json" in md_with_fm
    assert "``" not in md_with_fm

    md_without_fm = runner_mod.render_daily_inbox(
        _base_summary(None, ts="2026-12-22T04:00:00+00:00")
    )
    assert "## Stage-0 Factor Mining Summary" not in md_without_fm


def test_p3_window_5000_panels_hints_feedback_and_repair_retry(tmp_path: Path):
    import io

    agent_mod = _load_module(
        "tb_ds_agent_p3", REPO_ROOT / "ops" / "research" / "deepseek_research_agent.py"
    )
    compiler_mod = _load_module(
        "tb_compiler_p3", REPO_ROOT / "ops" / "research" / "factor_cta_compiler.py"
    )

    # 1. Operator unit & sign table present in factor-propose prompt.
    prompt_txt = agent_mod._FACTOR_PROPOSE_SYSTEM_PROMPT
    assert "vol(w)" in prompt_txt and "PERCENTAGE" in prompt_txt
    assert "dd(w)" in prompt_txt and "NON-POSITIVE" in prompt_txt
    assert "cross_asset_19" in prompt_txt and "sectors_9" in prompt_txt

    # 2. screen_factor_via_api explicitly sends window=5000 and pre-registered panel symbols.
    captured_bodies: list[dict[str, Any]] = []

    class _Resp:
        def __init__(self, payload: dict[str, Any]) -> None:
            self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

        def read(self) -> bytes:
            return self._buf.read()

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    def _opener(req, timeout=30.0):
        captured_bodies.append(json.loads(req.data.decode("utf-8")))
        return _Resp({"oos_accessed": False, "result": {"valid": True, "passed": False}})

    compiler_mod.screen_factor_via_api(
        api_url="http://127.0.0.1:4200",
        expression="cs_rank(dd(126))",
        name="Shallow DD",
        panel="sectors_9",
        opener=_opener,
    )
    assert captured_bodies[0]["window"] == 5000
    assert captured_bodies[0]["symbols"] == list(compiler_mod.PRE_REGISTERED_PANELS["sectors_9"])

    compiler_mod.screen_factor_via_api(
        api_url="http://127.0.0.1:4200",
        expression="cs_rank(ema(21) / ema(126) - 1)",
        name="EMA Ratio",
        panel="cross_asset_19",
        opener=_opener,
    )
    assert len(captured_bodies[1]["symbols"]) == 19

    # 3. compile_factors_to_strategy3 respects bounded strategy3_mapping hints.
    compiled = compiler_mod.compile_factors_to_strategy3(
        [
            {
                "expression": "-(vol(21) / vol(126))",
                "family": "vol_regime",
                "status": "passed",
                "strategy3_mapping": {
                    "op": "le",
                    "threshold_pct": 18,
                    "objective_enum": "drawdown",
                },
            },
            {
                "expression": "ema(21) / ema(126) - 1",
                "family": "trend",
                "status": "passed",
            },
        ],
        max_combos=1,
    )
    assert len(compiled) == 1
    assert compiled[0]["objective_enum"] == "drawdown"
    assert compiled[0]["regime"]["signal"]["op"] == "le"
    assert compiled[0]["regime"]["signal"]["threshold_pct"] == 18
    assert type(compiled[0]["regime"]["signal"]["threshold_pct"]) is int
    from app.domain import strategy_spec as sp

    sp.parse_strategy_spec(compiled[0])

    # 4. load_factor_registry_summary returns numeric metrics & failed_reasons.
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "factor_registry.json").write_text(
        json.dumps(
            {
                "daily_screened_count": 2,
                "max_daily_candidates": 64,
                "factors": [
                    {
                        "expression": "-cs_rank(dd(126))",
                        "family": "cross_sectional",
                        "status": "rejected",
                        "metrics": {
                            "rank_ic_mean": -0.02,
                            "rank_ic_ir": -0.35,
                            "hac_alpha_t_stat": -1.1,
                            "failed_reasons": ["hac_alpha_ok", "rank_ic_ir_low"],
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    reg_sum = agent_mod.load_factor_registry_summary(state_dir)
    assert len(reg_sum["recent_results"]) == 1
    assert reg_sum["recent_results"][0]["hac_alpha_t_stat"] == -1.1
    assert reg_sum["recent_results"][0]["failed_reasons"] == ["hac_alpha_ok", "rank_ic_ir_low"]

    # 5. load_prior_inbox_deltas returns observed, validation_errors, family_counts,
    #    and untruncated stage2 fail_reasons.
    inbox_dir = state_dir / "inbox"
    inbox_dir.mkdir()
    (inbox_dir / "2026-12-23.json").write_text(
        json.dumps(
            {
                "utc_date": "2026-12-23",
                "stage1_rejected": [
                    {
                        "name": "S1 Bad",
                        "spec_hash": "h1",
                        "qualify_data": {
                            "hypothesis_family": "EQUITY_SPX",
                            "prefilter": {
                                "observed": {
                                    "dev_sharpe_b": 0.1,
                                    "dev_max_dd_pct": 32.0,
                                    "dev_active_ratio": 0.5,
                                    "delta_mdd_pp": -2.0,
                                },
                                "failed_reasons": ["r1", "r2", "r3", "r4", "r5"],
                            },
                        },
                    }
                ],
                "stage2_failed": [
                    {
                        "name": "S2 Bad",
                        "spec_hash": "h2",
                        "qualify_data": {
                            "hypothesis_family": "EQUITY_SPX",
                            "stage2": {"fail_reasons": ["f1", "f2", "f3", "plateau_failed"]},
                            "failing_gates": [{"code": "dev_trial_failed", "reason": "failed"}],
                        },
                    }
                ],
                "errors": [
                    {
                        "stage": "stage1",
                        "file": "bad.json",
                        "returncode": 10,
                        "error": "unknown primitive",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    deltas = agent_mod.load_prior_inbox_deltas(state_dir, days=7)
    assert deltas["family_counts"] == {"EQUITY_SPX": 2}
    assert deltas["stage1_rejections"][0]["observed"]["dev_max_dd_pct"] == 32.0
    assert len(deltas["stage1_rejections"][0]["reasons"]) == 5
    assert "plateau_failed" in deltas["stage2_failures"][0]["fail_reasons"]
    assert deltas["validation_errors"][0]["returncode"] == 10

    # 6. Authoritative parse_strategy_spec blocks invalid primitive kind + 1-round repair recovers.
    bad_spec = {
        "schema_version": "strategy/3",
        "name": "Bad Primitive",
        "description": "Invalid primitive test",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "total_return",
        "universe": {"symbols": ["SPY"]},
        "regime": {
            "mode": "signal",
            "signal": {"type": "primitive", "kind": "macd_fake", "symbol": "SPY"},
            "exposure_ladder": [0.0, 1.0],
        },
        "sizing": {"mode": "single_asset"},
        "stops": {"mode": "none"},
        "execution": {
            "fill_convention": "next_open",
            "commission_bps": 1.0,
            "spread_bps": 2.0,
            "slippage_bps": 2.0,
        },
        "risk_limits": {"max_tolerable_dd_pct": 0.25},
    }
    ok_bad, reason_bad = agent_mod.validate_generated_strategy_spec(bad_spec)
    assert ok_bad is False
    assert "strategy_spec:" in reason_bad

    good_spec = json.loads(json.dumps(bad_spec))
    good_spec["name"] = "Repaired Trend"
    good_spec["regime"]["signal"] = {
        "type": "primitive",
        "kind": "close_above_sma",
        "symbol": "SPY",
        "window": 200,
    }
    good_spec["execution"]["cash_yield"] = "US3M"
    good_spec["execution"]["rebalance_cadence"] = "monthly"
    good_spec["execution"]["rebalance_band"] = 0.05
    assert agent_mod.validate_generated_strategy_spec(good_spec) == (True, "ok")

    call_idx = [0]

    def _repair_opener(_req, timeout=30.0):
        call_idx[0] += 1
        if call_idx[0] == 1:
            payload = {"strategies": [bad_spec, good_spec, dict(good_spec, name="Good Two")]}
        else:
            payload = {"strategies": [dict(good_spec, name="Good Repaired")]}
        return _Resp({"choices": [{"message": {"content": json.dumps(payload)}}], "usage": {}})

    queue_dir = tmp_path / "queue"
    gen_res = agent_mod.run_generate_mode(
        queue_dir=queue_dir,
        state_dir=state_dir,
        examples_dir=REPO_ROOT / "examples" / "strategies",
        utc_date="2026-12-24",
        target_count=3,
        max_repair_rounds=1,
        environ={"DEEPSEEK_API_KEY": "sk-test-synthetic"},
        opener=_repair_opener,
    )
    assert gen_res["repair_attempted"] is True
    assert call_idx[0] == 2
    assert gen_res["written_count"] == 3


def test_v19_compiler_xasset18_dates_none_corr_lossless_and_single_factor(tmp_path: Path):
    # 1. Pre-registered xasset18_2004 panel has exact 18 ETFs (no HYG/SLV/RSP/DBC).
    expected_18 = (
        "SPY",
        "QQQ",
        "IWM",
        "TLT",
        "IEF",
        "GLD",
        "EFA",
        "EEM",
        "SMH",
        "XLK",
        "XLF",
        "XLE",
        "XLV",
        "XLI",
        "XLP",
        "XLU",
        "XLB",
        "XLY",
    )
    assert compiler_mod.PRE_REGISTERED_PANELS["xasset18_2004"] == expected_18
    assert compiler_mod.MAX_STORED_MIMIC_RETURNS >= 5000

    # 2. Full 5000-session mimic_dates + mimic_returns preserved; None max_corr_registry preserved;
    #    panel & symbols recorded on registry entry.
    reg_path = tmp_path / "reg.json"
    reg = compiler_mod.load_factor_registry(reg_path, "2026-12-26")
    n_sessions = 4500
    dates_5k = [f"2005-{(i // 300) + 1:02d}-{(i % 28) + 1:02d}_{i:04d}" for i in range(n_sessions)]
    rets_5k = [0.001 * math.sin(0.05 * i) for i in range(n_sessions)]
    entry = compiler_mod.record_screened_factor(
        reg,
        utc_date="2026-12-26",
        expression="ema(21) / ema(126) - 1",
        name="EMA Trend 18",
        family="trend",
        economic_hypothesis="cross-asset trend",
        strategy3_mapping={},
        panel="xasset18_2004",
        screen_result={
            "valid": True,
            "passed": True,
            "max_corr_registry": None,
            "mimic_dates": dates_5k,
            "mimic_returns": rets_5k,
        },
    )
    assert len(entry["mimic_dates"]) == n_sessions
    assert len(entry["mimic_returns"]) == n_sessions
    assert entry["metrics"]["max_corr_registry"] is None
    assert entry["panel"] == "xasset18_2004"
    assert entry["symbols"] == list(expected_18)

    # 3. Date-aligned _pearson_corr_opt beats shifted tail-alignment; legacy fallback still works.
    base_dates = [f"2020-01-{i + 1:02d}" for i in range(30)]
    xs = [float(i) for i in range(30)]
    # Same series shifted by 5 days with matching dates -> corr == 1.0 by date, lower by tail!
    corr_aligned = compiler_mod._pearson_corr_opt(
        xs,
        xs[5:],
        x_dates=base_dates,
        y_dates=base_dates[5:],
    )
    assert corr_aligned is not None and corr_aligned > 0.999
    # Legacy fallback without mimic_dates still computes finite tail-aligned corr.
    corr_legacy = compiler_mod._pearson_corr_opt(
        _orth_series(0.0, 60),
        _orth_series(0.0, 60),
    )
    assert corr_legacy is not None and corr_legacy > 0.999
    # Date-aligned opposite series with overlapping dates is detected as correlated (>=0.70).
    assert (
        compiler_mod._combo_is_orthogonal(
            [
                {"mimic_dates": base_dates, "mimic_returns": xs},
                {"mimic_dates": base_dates[5:], "mimic_returns": xs[5:]},
            ]
        )
        is False
    )

    # 4. Lossless deterministic defaults (no idx % n rotation) & exact screened universe preserved.
    surv_3 = [
        {
            "expr_hash": "a" * 64,
            "expression": "ema(16) - ema(64)",
            "family": "trend",
            "status": "passed",
            "panel": "sectors_9",
            "symbols": list(compiler_mod.PRE_REGISTERED_PANELS["sectors_9"]),
        },
        {
            "expr_hash": "b" * 64,
            "expression": "vol(20)",
            "family": "vol_regime",
            "status": "passed",
            "panel": "sectors_9",
            "symbols": list(compiler_mod.PRE_REGISTERED_PANELS["sectors_9"]),
        },
        {
            "expr_hash": "c" * 64,
            "expression": "cs_rank(rs(126, SPY))",
            "family": "cross_sectional",
            "status": "passed",
            "panel": "sectors_9",
            "symbols": list(compiler_mod.PRE_REGISTERED_PANELS["sectors_9"]),
        },
    ]
    specs = compiler_mod.compile_factors_to_strategy3(surv_3, max_combos=3)
    assert len(specs) == 3
    for s in specs:
        assert s["sizing"]["mode"] == "inv_vol"
        assert s["execution"]["rebalance_cadence"] == "weekly"
        assert s["execution"]["defensive_asset"] == "IEF"
        assert "DBC" not in s["universe"]["symbols"]
        assert "EFA" not in s["universe"]["symbols"]
        assert set(s["universe"]["symbols"]) == set(compiler_mod.PRE_REGISTERED_PANELS["sectors_9"])
        sp.parse_strategy_spec(s)

    # 5. Single-factor compilation works for trend & vol_regime (no fake tsmom(126) on vol-only).
    single_trend = compiler_mod.compile_factors_to_strategy3([entry], max_combos=3)
    assert len(single_trend) == 1
    assert set(single_trend[0]["universe"]["symbols"]) == set(expected_18) - {"IEF"}
    sp.parse_strategy_spec(single_trend[0])

    single_vol = compiler_mod.compile_factors_to_strategy3(
        [
            {
                "expr_hash": "d" * 64,
                "expression": "vol(20)",
                "family": "vol_regime",
                "status": "passed",
                "panel": "sectors_9",
            }
        ],
        max_combos=3,
    )
    assert len(single_vol) == 1
    assert single_vol[0]["selection"] == {}
    sp.parse_strategy_spec(single_vol[0])

    # 6. Fail-closed skipping of unexpressible factors (F12 reversal diff, /vol, roc(5), ts_zscore,
    #    and lone cross_sectional without a regime partner).
    unexpressible = [
        {"expression": "cs_rank(roc(252)) - cs_rank(roc(5))", "family": "cross_sectional"},
        {"expression": "cs_rank(roc(126) / vol(63))", "family": "cross_sectional"},
        {"expression": "roc(5)", "family": "trend"},
        {"expression": "ts_zscore(vol(20), 63)", "family": "vol_regime"},
        {"expression": "cs_rank(rs(126, SPY))", "family": "cross_sectional"},
    ]
    comp_unexp, skipped = compiler_mod.compile_factors_with_diagnostics(unexpressible, max_combos=3)
    assert comp_unexp == []
    reasons = {item["expression"]: item["reason"] for item in skipped}
    assert reasons["cs_rank(roc(252)) - cs_rank(roc(5))"] == "unsupported_multi_horizon_cs"
    assert reasons["cs_rank(roc(126) / vol(63))"] == "unexpressible_vol_scaling"
    assert reasons["roc(5)"] == "unsupported_short_roc_window"
    assert reasons["ts_zscore(vol(20), 63)"] == "unsupported_op_ts_zscore"
    assert reasons["cs_rank(rs(126, SPY))"] == "cs_requires_regime_partner"

    # 7. Incompatible screened universes fail closed instead of inventing DBC/EFA.
    incomp, incomp_skipped = compiler_mod.compile_factors_with_diagnostics(
        [
            {
                "expression": "ema(16) - ema(64)",
                "family": "trend",
                "symbols": ["QQQ"],
            },
            {
                "expression": "vol(20)",
                "family": "vol_regime",
                "symbols": ["TLT"],
            },
        ],
        max_combos=3,
    )
    assert incomp == []
    assert any(s["reason"] == "incompatible_screened_universes" for s in incomp_skipped)
