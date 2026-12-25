"""Tests for Wave 4B: `tb {strategies,events} qualify`, Loop (b) 7x24 runner, and Dev benchmarks.

Covers:
1. Draft 2020-12 schema conformance for `tb.strategies.qualify/1` and `tb.events.qualify/1`.
2. Two-stage FDR protection: Stage 1 zero-ledger pre-filter vs Stage 2 `--commit` budget cap.
3. Dual-transport (`--db` & `--api`) parity, idempotency, D2+3×MC gating, and Markdown rendering.
4. Strict `TB_AGENT_TOKEN` / `actor=agent` enforcement and zero OOS leakage (poison-OOS proof).
5. `ops/research/loop_b_runner.py`: PAUSE circuit breaker, canonical spec_hash dedup, UTC daily
   budget cap (`DAILY_TRIAL_BUDGET_REACHED`), generator/Role-3 critic hooks with scrubbed env,
   and Daily Human OOS Review Inbox rendering.
6. Hardened `ops/systemd/tb-research-loop.{service.tmpl,timer}`, `run_dev_benchmarks.py`,
   `BARE_IF_LIMIT = 0` on all new scripts, zero privacy leaks, and zero OpenAPI drift.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import math
import re
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.cli import main as cli_main
from app.cli import qualify as qualify_cli
from app.cli import schemas as cli_schemas
from app.cli.transport import ApiClient
from app.data import store
from app.db import connect
from app.deps import get_now
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from tests.test_downstream_contract import _assert_valid_against_schema

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def _load_module_from_path(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _weekday_dates(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _seed_rich_dev_db(db_path: Path, *, poison_oos: bool = False) -> None:
    """Create a 100% synthetic multi-regime Dev + OOS SQLite DB for strategy & event qualify."""
    conn = connect(db_path)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        # 2016-06-01 .. ~2024-11 covers ~1,690 Dev sessions (< 2022-12-01) + ~510 OOS sessions.
        days = _weekday_dates(date(2016, 6, 1), 2200)
        spy_bars: list[Bar] = []
        shy_bars: list[Bar] = []
        vix_bars: list[Bar] = []
        spx_bars: list[Bar] = []
        px_spy = 100.0
        px_shy = 84.0

        for idx, d in enumerate(days):
            is_oos = d >= "2022-12-01"
            if is_oos and poison_oos:
                # Extreme OOS poison shock that MUST NEVER affect Dev qualify outputs.
                ret_spy = -0.18 if idx % 2 == 0 else 0.25
                vix_val = 75.0
            else:
                # Deterministic bull/bear cycles yielding genuine `pass_dev` for SMA20 timing.
                pos = idx % 90
                daily_ret = 0.0055 if pos < 50 else -0.0048
                wiggle = 0.0012 * math.sin(idx * 0.7)
                ret_spy = daily_ret + wiggle
                phase = idx % 200
                if phase < 50:
                    vix_val = 12.5 + 0.02 * phase
                elif phase < 120:
                    vix_val = 17.5 + 0.03 * (phase - 50)
                elif phase < 170:
                    vix_val = 24.0 + 0.08 * (phase - 120)
                else:
                    vix_val = 34.0 + 0.15 * (phase - 170)

            open_spy = max(5.0, px_spy * (1.0 + 0.35 * ret_spy))
            close_spy = max(5.0, px_spy * (1.0 + ret_spy))
            high_spy = max(open_spy, close_spy) * 1.006
            low_spy = min(open_spy, close_spy) * 0.994
            spy_bars.append(
                Bar(
                    d,
                    round(open_spy, 4),
                    round(high_spy, 4),
                    round(low_spy, 4),
                    round(close_spy, 4),
                    2_000_000.0,
                )
            )
            spx_bars.append(
                Bar(
                    d,
                    round(open_spy * 10.0, 4),
                    round(high_spy * 10.0, 4),
                    round(low_spy * 10.0, 4),
                    round(close_spy * 10.0, 4),
                    None,
                )
            )
            px_spy = close_spy

            ret_shy = 0.0001
            open_shy = px_shy
            close_shy = px_shy * (1.0 + ret_shy)
            shy_bars.append(
                Bar(
                    d,
                    round(open_shy, 4),
                    round(close_shy * 1.001, 4),
                    round(open_shy * 0.999, 4),
                    round(close_shy, 4),
                    1_000_000.0,
                )
            )
            px_shy = close_shy

            vix_bars.append(Bar(d, vix_val, vix_val + 0.5, max(9.0, vix_val - 0.5), vix_val, None))

        store.upsert_instrument(conn, "SPY", "etf", "Synth SPY")
        store.upsert_instrument(conn, "SHY", "etf", "Synth SHY")
        store.upsert_instrument(conn, "SPX", "index", "Synth SPX")
        store.upsert_instrument(conn, "VIX", "index", "Synth VIX")
        store.upsert_bars(conn, "SPY", spy_bars, "synthetic", stamp)
        store.upsert_bars(conn, "SHY", shy_bars, "synthetic", stamp)
        store.upsert_bars(conn, "SPX", spx_bars, "synthetic", stamp)
        store.upsert_bars(conn, "VIX", vix_bars, "synthetic", stamp)
        conn.commit()
    finally:
        conn.close()


def _good_strategy_spec(
    *, name: str = "Synth SMA Trend Defense", max_dd_limit: float = 0.25
) -> dict[str, Any]:
    return {
        "schema_version": "strategy/3",
        "name": name,
        "description": "Synthetic trend defense spec for Wave 4B qualify tests.",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "price_return_only",
        "universe": {"symbols": ["SPY"]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": "SPY",
                "window": 20,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": {"mode": "atr_trail", "atr_window": 14, "k_atr": 3.0},
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "none",
            "commission_bps": 1.0,
            "spread_bps": 1.0,
            "slippage_bps": 1.0,
            "rebalance_cadence": "daily",
            "rebalance_band": 0.0,
            "defensive_asset": "SHY",
        },
        "risk_limits": {"max_tolerable_dd_pct": max_dd_limit},
    }


def _bad_strategy_spec(*, name: str = "Synth Inverted Crash Chaser") -> dict[str, Any]:
    return {
        "schema_version": "strategy/3",
        "name": name,
        "description": "Deliberately poor spec that holds only during high-vol drawdowns.",
        "category": "custom",
        "objective_enum": "risk_adjusted",
        "return_basis": "price_return_only",
        "universe": {"symbols": ["SPY"]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "realized_vol",
                "symbol": "SPY",
                "window": 10,
                "op": "gt",
                "threshold_pct": 12,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": {"mode": "none"},
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "none",
            "commission_bps": 1.0,
            "spread_bps": 1.0,
            "slippage_bps": 1.0,
            "rebalance_cadence": "daily",
            "rebalance_band": 0.0,
        },
        "risk_limits": {"max_tolerable_dd_pct": 0.25},
    }


def _sample_event_spec(*, key: str = "synth_vix_spike", threshold: float = 30.0) -> dict[str, Any]:
    return {
        "key": key,
        "name": f"Synthetic VIX Spike >= {threshold}",
        "rationale": "Synthetic mean-reversion event after volatility shock for Wave 4B tests.",
        "conditions": [{"kind": "value", "reading": "VIX", "op": "ge", "threshold": threshold}],
        "gate": {
            "metric": "return",
            "direction": "better",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
            "min_independent_episodes": 4,
        },
        "prompt_active": "Synthetic VIX stress active",
        "prompt_inactive": "Synthetic VIX calm",
        "invalidation_conditions": ["Synthetic test only"],
    }


def _write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _count_rows(db_path: Path, table_name: str) -> int:
    conn = connect(db_path, readonly=True)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0])
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 1. Offline Schema Discovery & Strict Agent-Token Guards
# ---------------------------------------------------------------------------


def test_qualify_schemas_and_human_token_guard(tmp_path: Path, monkeypatch, capsys):
    for cmd_name, expected_sv in (
        ("strategies qualify", "tb.strategies.qualify/1"),
        ("events qualify", "tb.events.qualify/1"),
    ):
        rc = cli_main(["schema", cmd_name], now=NOW)
        out, err = capsys.readouterr()
        assert (rc, err) == (0, "")
        doc = json.loads(out)
        assert doc["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert doc["x-schema-version"] == expected_sv
        assert doc["x-envelope-version"] == "1.1"
        assert doc["x-stability"] == "experimental"
        assert "oos_accessed" in doc["properties"]["data"]["properties"]

    db_path = tmp_path / "guard.sqlite"
    _seed_rich_dev_db(db_path)
    spec_file = _write_json(tmp_path / "strat.json", _good_strategy_spec())
    monkeypatch.setenv("TB_HUMAN_TOKEN", "secret-human-token")
    rc = cli_main(
        [
            "strategies",
            "qualify",
            "--spec",
            str(spec_file),
            "--write-token-env",
            "TB_HUMAN_TOKEN",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out, err = capsys.readouterr()
    assert rc == 10
    assert out == ""
    err_obj = json.loads(err)
    assert err_obj["error"]["code"] == "human_token_forbidden_in_qualify"


# ---------------------------------------------------------------------------
# 2. Strategies Qualify: Stage 1 Zero-Ledger, Stage 2 D2+MC, Budget, Poison-OOS
# ---------------------------------------------------------------------------


def test_strategies_qualify_db_two_stage_idempotent_budget_and_zero_oos(
    tmp_path: Path, monkeypatch, capsys
):
    db_clean = tmp_path / "clean.sqlite"
    db_poison = tmp_path / "poison.sqlite"
    _seed_rich_dev_db(db_clean, poison_oos=False)
    _seed_rich_dev_db(db_poison, poison_oos=True)

    good_file = _write_json(tmp_path / "good.json", _good_strategy_spec())
    bad_file = _write_json(tmp_path / "bad.json", _bad_strategy_spec())
    tight_dd_file = _write_json(
        tmp_path / "tight_dd.json",
        _good_strategy_spec(name="Synth Tight DD Ceiling", max_dd_limit=0.055),
    )
    budget_file = tmp_path / "budget.json"

    # A. Stage 1 Rejection (even WITH --commit): ZERO ledger/strategy/sim writes!
    rc = cli_main(
        [
            "strategies",
            "qualify",
            "--spec",
            str(bad_file),
            "--min-sharpe",
            "0.5",
            "--commit",
            "--db",
            str(db_clean),
        ],
        now=NOW,
    )
    out, err = capsys.readouterr()
    assert (rc, err) == (0, "")
    rej = json.loads(out)
    _assert_valid_against_schema(
        rej, cli_schemas.build_command_schema("strategies qualify"), strict_declared=True
    )
    assert rej["schema_version"] == "tb.strategies.qualify/1"
    assert rej["actor"]["type"] == "agent"
    assert rej["data"]["stage"] == "prefilter_rejected"
    assert rej["data"]["ledger_touched"] is False
    assert rej["data"]["promote_ready"] is False
    assert rej["data"]["oos_accessed"] is False
    assert rej["data"]["stage2"] is None
    assert _count_rows(db_clean, "strategies") == 0
    assert _count_rows(db_clean, "strategy_trials") == 0
    assert _count_rows(db_clean, "simulation_runs") == 0

    # B. Stage 1 Pass WITHOUT --commit: ZERO ledger writes, read-only DB open!
    rc = cli_main(
        [
            "strategies",
            "qualify",
            "--spec",
            str(good_file),
            "--min-sharpe",
            "0.1",
            "--db",
            str(db_clean),
        ],
        now=NOW,
    )
    out, err = capsys.readouterr()
    assert (rc, err) == (0, "")
    s1_pass = json.loads(out)
    assert s1_pass["data"]["stage"] == "prefilter_passed"
    assert s1_pass["data"]["ledger_touched"] is False
    assert s1_pass["data"]["oos_accessed"] is False
    assert _count_rows(db_clean, "strategies") == 0
    assert _count_rows(db_clean, "strategy_trials") == 0

    # C. Poison-OOS invariance check: Stage 1 metrics MUST be identical despite extreme OOS poison!
    rc_p = cli_main(
        [
            "strategies",
            "qualify",
            "--spec",
            str(good_file),
            "--min-sharpe",
            "0.1",
            "--db",
            str(db_poison),
        ],
        now=NOW,
    )
    out_p, err_p = capsys.readouterr()
    assert (rc_p, err_p) == (0, "")
    s1_poison = json.loads(out_p)
    assert s1_poison["data"]["prefilter"]["observed"] == s1_pass["data"]["prefilter"]["observed"]
    assert s1_poison["data"]["dev_end"] == s1_pass["data"]["dev_end"]

    # D. Stage 2 Commit (even if --actor human is passed, actor is forced to agent; 0 OOS peeks!)
    rc2 = cli_main(
        [
            "strategies",
            "qualify",
            "--spec",
            str(good_file),
            "--min-sharpe",
            "0.1",
            "--commit",
            "--max-daily-trials",
            "1",
            "--budget-file",
            str(budget_file),
            "--mc-paths",
            "1000",
            "--mc-horizon",
            "252",
            "--actor",
            "human",
            "--db",
            str(db_clean),
        ],
        now=NOW,
    )
    out2, err2 = capsys.readouterr()
    assert (rc2, err2) == (0, "")
    s2 = json.loads(out2)
    _assert_valid_against_schema(
        s2, cli_schemas.build_command_schema("strategies qualify"), strict_declared=True
    )
    assert s2["actor"]["type"] == "agent"
    d2 = s2["data"]
    assert d2["oos_accessed"] is False
    assert d2["strategy_created"] is True
    assert d2["ledger_touched"] is True
    assert d2["strategy_id"] is not None
    assert d2["budget"]["trials_used_before"] == 0
    assert d2["budget"]["trials_used_after"] == 1
    assert d2["stage2"]["executed"] is True
    assert d2["stage2"]["explore_replayed"] is False
    assert set(d2["stage2"]["mc_runs"].keys()) == {
        "block_bootstrap",
        "timing_jitter",
        "regime_stress",
    }
    for slot in ("block_bootstrap", "timing_jitter", "regime_stress"):
        assert d2["stage2"]["mc_runs"][slot]["ok"] is True
        assert d2["stage2"]["mc_runs"][slot]["id"] is not None
        assert d2["stage2"]["mc_runs"][slot]["mdd_p95_pct"] is not None
    assert _count_rows(db_clean, "strategies") == 1
    assert _count_rows(db_clean, "strategy_trials") == 1
    assert _count_rows(db_clean, "simulation_runs") == 3
    assert d2["promote_ready"] is True
    assert d2["stage"] == "qualified"
    assert "TB_HUMAN_TOKEN=" in str(d2["human_next_command"])
    assert f"--strategy {d2['strategy_id']}" in str(d2["human_next_command"])
    assert "--confirm-oos-peek" in str(d2["human_next_command"])
    assert "--expected-peeks-used 0" in str(d2["human_next_command"])

    # Verify stored trial row strictly used actor='agent' and mode='explore'.
    conn = connect(db_clean, readonly=True)
    try:
        tr_row = conn.execute("SELECT mode, actor, oos_peek_count FROM strategy_trials").fetchone()
        assert (tr_row["mode"], tr_row["actor"], tr_row["oos_peek_count"]) == (
            "explore",
            "agent",
            0,
        )
    finally:
        conn.close()

    # E. Idempotent re-run on same spec (even with daily budget 1/1): reuses existing explore & MC!
    rc3 = cli_main(
        [
            "strategies",
            "qualify",
            "--spec",
            str(good_file),
            "--min-sharpe",
            "0.1",
            "--commit",
            "--max-daily-trials",
            "1",
            "--budget-file",
            str(budget_file),
            "--mc-paths",
            "1000",
            "--mc-horizon",
            "252",
            "--format",
            "md",
            "--db",
            str(db_clean),
        ],
        now=NOW,
    )
    out3, err3 = capsys.readouterr()
    assert (rc3, err3) == (0, "")
    assert "策略两阶段 Dev 资格核验" in out3
    assert _count_rows(db_clean, "strategies") == 1
    assert _count_rows(db_clean, "strategy_trials") == 1
    assert _count_rows(db_clean, "simulation_runs") == 3

    # F. Daily Budget Cap blocks a NEW distinct strategy BEFORE touching strategy_trials!
    rc4 = cli_main(
        [
            "strategies",
            "qualify",
            "--spec",
            str(tight_dd_file),
            "--min-sharpe",
            "0.1",
            "--commit",
            "--max-daily-trials",
            "1",
            "--budget-file",
            str(budget_file),
            "--mc-paths",
            "1000",
            "--mc-horizon",
            "252",
            "--db",
            str(db_clean),
        ],
        now=NOW,
    )
    out4, err4 = capsys.readouterr()
    assert (rc4, err4) == (0, "")
    b_res = json.loads(out4)
    assert b_res["data"]["stage"] == "budget_exhausted"
    assert b_res["data"]["budget"]["blocked"] is True
    assert b_res["data"]["ledger_touched"] is False
    assert _count_rows(db_clean, "strategy_trials") == 1

    # G. Raising budget allows tight_dd_file to run Stage 2 and fail `dev_worst_dd_exceeded`!
    rc5 = cli_main(
        [
            "strategies",
            "qualify",
            "--spec",
            str(tight_dd_file),
            "--min-sharpe",
            "0.1",
            "--commit",
            "--max-daily-trials",
            "5",
            "--budget-file",
            str(budget_file),
            "--mc-paths",
            "1000",
            "--mc-horizon",
            "252",
            "--db",
            str(db_clean),
        ],
        now=NOW,
    )
    out5, err5 = capsys.readouterr()
    assert (rc5, err5) == (0, "")
    dd_fail = json.loads(out5)
    assert dd_fail["data"]["promote_ready"] is False
    gate_codes = {g["code"] for g in dd_fail["data"]["failing_gates"]}
    assert "dev_worst_dd_exceeded" in gate_codes


# ---------------------------------------------------------------------------
# 3. Dual-Transport `--api` Parity & Strict Agent-Only Header Proof
# ---------------------------------------------------------------------------


def test_strategies_and_events_qualify_api_transport_parity(tmp_path: Path, monkeypatch, capsys):
    db_path = tmp_path / "api_qualify.sqlite"
    _seed_rich_dev_db(db_path)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    monkeypatch.setenv("TB_AGENT_TOKEN", "test-agent-secret")
    monkeypatch.setenv("TB_HUMAN_TOKEN", "test-human-secret")
    memo.clear()

    good_strat = _write_json(
        tmp_path / "api_strat.json", _good_strategy_spec(name="API Strat Test")
    )
    good_event = _write_json(tmp_path / "api_event.json", _sample_event_spec(key="api_vix_spike"))

    observed_headers: list[dict[str, str]] = []
    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app) as http_client:
            orig_request = http_client.request

            def _spy_request(method: str, url: str, **kwargs):
                hdrs = dict(kwargs.get("headers") or {})
                observed_headers.append(hdrs)
                # Hard security assertion: qualify MUST NEVER transmit X-TB-Human-Token!
                assert "X-TB-Human-Token" not in hdrs
                return orig_request(method, url, **kwargs)

            monkeypatch.setattr(http_client, "request", _spy_request)

            def _patched_agent_client(runtime, api_client=None):
                tok_headers = qualify_cli._agent_only_headers(runtime)
                return ApiClient(
                    runtime.api_base_url(),
                    agent_token=tok_headers.get("X-TB-Agent-Token"),
                    human_token=None,
                    write_token=tok_headers.get("X-TB-Write-Token"),
                    actor="agent",
                    actor_id=runtime.actor.id,
                    client=http_client,
                )

            monkeypatch.setattr(qualify_cli, "_agent_api_client", _patched_agent_client)

            # 1. `tb strategies qualify --api --commit`
            rc_s = cli_main(
                [
                    "strategies",
                    "qualify",
                    "--spec",
                    str(good_strat),
                    "--min-sharpe",
                    "0.1",
                    "--commit",
                    "--mc-paths",
                    "64",
                    "--mc-horizon",
                    "63",
                    "--api",
                    "http://testserver",
                ],
                now=NOW,
            )
            out_s, err_s = capsys.readouterr()
            assert (rc_s, err_s) == (0, "")
            s_pay = json.loads(out_s)
            assert s_pay["data"]["oos_accessed"] is False
            assert s_pay["data"]["ledger_touched"] is True
            assert s_pay["data"]["stage2"]["executed"] is True
            assert set(s_pay["data"]["stage2"]["mc_runs"].keys()) == {
                "block_bootstrap",
                "timing_jitter",
                "regime_stress",
            }
            assert _count_rows(db_path, "strategy_trials") == 1
            assert _count_rows(db_path, "simulation_runs") == 3

            # 2. `tb events qualify --api` Stage 1 rejection -> 0 rows in event_trials!
            rc_er = cli_main(
                [
                    "events",
                    "qualify",
                    "--spec",
                    str(good_event),
                    "--min-episodes",
                    "999",
                    "--api",
                    "http://testserver",
                ],
                now=NOW,
            )
            out_er, err_er = capsys.readouterr()
            assert (rc_er, err_er) == (0, "")
            er_pay = json.loads(out_er)
            assert er_pay["data"]["stage"] == "prefilter_rejected"
            assert er_pay["data"]["ledger_touched"] is False
            assert _count_rows(db_path, "event_trials") == 0

            # 3. `tb events qualify --api --commit`
            rc_e = cli_main(
                [
                    "events",
                    "qualify",
                    "--spec",
                    str(good_event),
                    "--family",
                    "api_vix_fam",
                    "--min-episodes",
                    "1",
                    "--min-excess-pp",
                    "-50.0",
                    "--min-same-sign-pct",
                    "0.0",
                    "--min-median-excess-pp",
                    "-50.0",
                    "--commit",
                    "--api",
                    "http://testserver",
                ],
                now=NOW,
            )
            out_e, err_e = capsys.readouterr()
            assert (rc_e, err_e) == (0, "")
            e_pay = json.loads(out_e)
            assert e_pay["data"]["oos_accessed"] is False
            assert e_pay["data"]["ledger_touched"] is True
            assert e_pay["data"]["stage2"]["executed"] is True
            assert _count_rows(db_path, "event_trials") == 1
            assert len(observed_headers) >= 6
            assert all(h.get("X-TB-Actor") == "agent" for h in observed_headers)

            # 4. Stage 1 `/backtest` HTTP error MUST soft-archive the temp draft (`try...finally`).
            err_event = _write_json(
                tmp_path / "api_event_bt_err.json",
                _sample_event_spec(key="api_vix_bt_err", threshold=28.0),
            )
            fail_backtest = True

            def _failing_backtest_spy(method: str, url: str, **kwargs):
                hdrs = dict(kwargs.get("headers") or {})
                assert "X-TB-Human-Token" not in hdrs
                if fail_backtest and method == "POST" and str(url).endswith("/backtest"):
                    import httpx

                    return httpx.Response(
                        500,
                        json={"detail": "injected Stage 1 backtest failure"},
                        request=httpx.Request(method, f"http://testserver{url}"),
                    )
                else:
                    return orig_request(method, url, **kwargs)

            monkeypatch.setattr(http_client, "request", _failing_backtest_spy)
            rc_err = cli_main(
                [
                    "events",
                    "qualify",
                    "--spec",
                    str(err_event),
                    "--api",
                    "http://testserver",
                ],
                now=NOW,
            )
            out_err, err_err = capsys.readouterr()
            assert rc_err != 0
            assert out_err == ""
            assert "injected Stage 1 backtest failure" in err_err
            assert _count_rows(db_path, "event_trials") == 1
            conn_chk = connect(db_path, readonly=True)
            try:
                rows_err = conn_chk.execute(
                    "SELECT status FROM events WHERE key = ?", ("api_vix_bt_err",)
                ).fetchall()
                assert [str(r["status"]) for r in rows_err] == ["archived"]
            finally:
                conn_chk.close()
    finally:
        app.dependency_overrides.clear()
        memo.clear()


# ---------------------------------------------------------------------------
# 4. Events Qualify `--db`: Stage 1 Zero-Ledger, Stage 2 Commit, Replay, Budget
# ---------------------------------------------------------------------------


def test_events_qualify_db_two_stage_budget_and_markdown(tmp_path: Path, capsys):
    db_path = tmp_path / "events_qualify.sqlite"
    _seed_rich_dev_db(db_path)
    ev1 = _write_json(
        tmp_path / "ev1.json", _sample_event_spec(key="db_vix_spike_1", threshold=30.0)
    )
    ev2 = _write_json(
        tmp_path / "ev2.json", _sample_event_spec(key="db_vix_spike_2", threshold=25.0)
    )
    budget_file = tmp_path / "ev_budget.json"

    # Stage 1 rejected -> ZERO rows in events or event_trials.
    rc = cli_main(
        [
            "events",
            "qualify",
            "--spec",
            str(ev1),
            "--min-episodes",
            "999",
            "--commit",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out, err = capsys.readouterr()
    assert (rc, err) == (0, "")
    p_rej = json.loads(out)
    assert p_rej["data"]["stage"] == "prefilter_rejected"
    assert p_rej["data"]["ledger_touched"] is False
    assert _count_rows(db_path, "events") == 0
    assert _count_rows(db_path, "event_trials") == 0

    # Stage 2 commit on ev1 with max-daily-trials=1.
    rc2 = cli_main(
        [
            "events",
            "qualify",
            "--spec",
            str(ev1),
            "--family",
            "vix_fam_a",
            "--min-episodes",
            "1",
            "--min-excess-pp",
            "-50.0",
            "--min-same-sign-pct",
            "0.0",
            "--min-median-excess-pp",
            "-50.0",
            "--commit",
            "--max-daily-trials",
            "1",
            "--budget-file",
            str(budget_file),
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out2, err2 = capsys.readouterr()
    assert (rc2, err2) == (0, "")
    p_ok = json.loads(out2)
    _assert_valid_against_schema(
        p_ok, cli_schemas.build_command_schema("events qualify"), strict_declared=True
    )
    assert p_ok["data"]["ledger_touched"] is True
    assert p_ok["data"]["stage2"]["executed"] is True
    assert _count_rows(db_path, "event_trials") == 1

    # Re-running ev1 is idempotent (markdown mode) & does NOT add a 2nd trial.
    rc3 = cli_main(
        [
            "events",
            "qualify",
            "--spec",
            str(ev1),
            "--family",
            "vix_fam_a",
            "--min-episodes",
            "1",
            "--min-excess-pp",
            "-50.0",
            "--min-same-sign-pct",
            "0.0",
            "--min-median-excess-pp",
            "-50.0",
            "--commit",
            "--max-daily-trials",
            "1",
            "--budget-file",
            str(budget_file),
            "--format",
            "md",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out3, err3 = capsys.readouterr()
    assert (rc3, err3) == (0, "")
    assert "事件两阶段 Dev 资格核验" in out3
    assert _count_rows(db_path, "event_trials") == 1

    # Distinct ev2 hits daily budget cap cleanly without writing event_trials!
    rc4 = cli_main(
        [
            "events",
            "qualify",
            "--spec",
            str(ev2),
            "--family",
            "vix_fam_b",
            "--min-episodes",
            "1",
            "--min-excess-pp",
            "-50.0",
            "--min-same-sign-pct",
            "0.0",
            "--min-median-excess-pp",
            "-50.0",
            "--commit",
            "--max-daily-trials",
            "1",
            "--budget-file",
            str(budget_file),
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out4, err4 = capsys.readouterr()
    assert (rc4, err4) == (0, "")
    p_bud = json.loads(out4)
    assert p_bud["data"]["stage"] == "budget_exhausted"
    assert p_bud["data"]["budget"]["blocked"] is True
    assert p_bud["data"]["ledger_touched"] is False
    assert _count_rows(db_path, "event_trials") == 1


# ---------------------------------------------------------------------------
# 5. External 7x24 Loop (b) Runner (`ops/research/loop_b_runner.py`)
# ---------------------------------------------------------------------------


def test_loop_b_runner_pause_dedup_budget_hooks_and_daily_inbox(
    tmp_path: Path, monkeypatch, capsys
):
    runner = _load_module_from_path(
        "loop_b_runner", REPO_ROOT / "ops" / "research" / "loop_b_runner.py"
    )
    db_path = tmp_path / "loop_b.sqlite"
    _seed_rich_dev_db(db_path)

    queue_dir = tmp_path / "queue"
    state_dir = tmp_path / "state"
    queue_dir.mkdir()
    state_dir.mkdir()

    # 1. PAUSE circuit breaker halts cleanly before running anything.
    (state_dir / "PAUSE").write_text("maintenance\n", encoding="utf-8")
    rc_pause = runner.main(
        [
            "--once",
            "--queue-dir",
            str(queue_dir),
            "--state-dir",
            str(state_dir),
            "--db",
            str(db_path),
            "--utc-date",
            "2026-12-16",
            "--json",
        ]
    )
    out_pause, _ = capsys.readouterr()
    assert rc_pause == 0
    assert json.loads(out_pause)["status"] == "paused"
    (state_dir / "PAUSE").unlink()

    # 2. Seed queue: 1 bad strategy (Stage 1 reject), 2 good strategies, 1 invalid JSON.
    _write_json(queue_dir / "01_bad.json", _bad_strategy_spec())
    _write_json(queue_dir / "02_good_a.json", _good_strategy_spec(name="LoopB Good Alpha"))
    _write_json(
        queue_dir / "03_good_b.json",
        _good_strategy_spec(name="LoopB Good Beta", max_dd_limit=0.30),
    )
    (queue_dir / "04_corrupt.json").write_text("{not-valid-json", encoding="utf-8")

    # Pluggable generator & critic hooks verifying TB_HUMAN_TOKEN is scrubbed from child env!
    gen_script = tmp_path / "gen_hook.py"
    gen_script.write_text(
        "import os, sys\n"
        "assert 'TB_HUMAN_TOKEN' not in os.environ, 'HUMAN TOKEN LEAKED TO GENERATOR'\n"
        "assert os.environ.get('TB_ACTOR') == 'agent'\n"
        "print('generator_ok')\n",
        encoding="utf-8",
    )
    critic_script = tmp_path / "critic_hook.py"
    critic_script.write_text(
        "import json, os, sys\n"
        "assert 'TB_HUMAN_TOKEN' not in os.environ, 'HUMAN TOKEN LEAKED TO CRITIC'\n"
        "payload = json.loads(sys.stdin.read())\n"
        "assert payload['qualify_scorecard']['promote_ready'] is True\n"
        "print(json.dumps({'verdict': 'caution', 'memo': 'Watch sideways whipsaw regime.'}))\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("TB_HUMAN_TOKEN", "must-never-reach-subprocesses")
    tb_bin = str(Path(sys.executable).with_name("tb"))

    # Run Cycle 1 with --max-daily-trials 1:
    # - 01_bad rejected in Stage 1 (0 ledger rows)
    # - top 1 of (02_good_a, 03_good_b) committed in Stage 2 (1 ledger row)
    # - other good strategy deferred with DAILY_TRIAL_BUDGET_REACHED!
    rc1 = runner.main(
        [
            "--once",
            "--queue-dir",
            str(queue_dir),
            "--state-dir",
            str(state_dir),
            "--db",
            str(db_path),
            "--tb-cmd",
            tb_bin,
            "--max-daily-trials",
            "1",
            "--min-sharpe",
            "0.1",
            "--mc-paths",
            "1000",
            "--mc-horizon",
            "252",
            "--generator-cmd",
            f"{sys.executable} {gen_script}",
            "--critic-cmd",
            f"{sys.executable} {critic_script}",
            "--utc-date",
            "2026-12-16",
            "--json",
        ]
    )
    out1, err1 = capsys.readouterr()
    assert (rc1, err1) == (0, "")
    run1 = json.loads(out1)
    assert run1["oos_accessed"] is False
    assert run1["status"] == "DAILY_TRIAL_BUDGET_REACHED"
    assert run1["generator"]["returncode"] == 0
    assert run1["counts"]["queued"] == 4
    assert run1["counts"]["invalid"] == 1
    assert run1["counts"]["stage1_rejected"] == 1
    assert run1["counts"]["stage1_passed"] == 2
    assert run1["counts"]["stage2_committed"] == 1
    assert run1["counts"]["deferred_budget"] == 1
    assert run1["budget"]["used_after"] == 1
    assert _count_rows(db_path, "strategy_trials") == 1

    inbox_path = state_dir / "inbox" / "2026-12-16.md"
    assert inbox_path.is_file()
    inbox_text = inbox_path.read_text(encoding="utf-8")
    assert "Daily Human OOS Review Inbox · 2026-12-16" in inbox_text
    assert "DAILY_TRIAL_BUDGET_REACHED" in inbox_text
    assert "oos_accessed=false" in inbox_text
    assert run1["counts"]["promote_ready"] == 1
    assert "Watch sideways whipsaw regime." in inbox_text
    assert "TB_HUMAN_TOKEN=" in inbox_text
    assert "tb strategies promote-check" in inbox_text

    # Cycle 2 on the SAME UTC date: deduplicates already-processed specs, keeps deferred capped.
    rc2 = runner.main(
        [
            "--once",
            "--queue-dir",
            str(queue_dir),
            "--state-dir",
            str(state_dir),
            "--db",
            str(db_path),
            "--tb-cmd",
            tb_bin,
            "--max-daily-trials",
            "1",
            "--min-sharpe",
            "0.1",
            "--mc-paths",
            "1000",
            "--mc-horizon",
            "252",
            "--utc-date",
            "2026-12-16",
            "--json",
        ]
    )
    out2, err2 = capsys.readouterr()
    assert (rc2, err2) == (0, "")
    run2 = json.loads(out2)
    assert run2["counts"]["skipped_seen"] == 2
    assert run2["counts"]["deferred_budget"] == 1
    assert _count_rows(db_path, "strategy_trials") == 1


# ---------------------------------------------------------------------------
# 6. Systemd Templates, Benchmarks Script, BARE_IF=0 & Zero Drift Invariants
# ---------------------------------------------------------------------------


def test_systemd_units_benchmarks_bare_if_privacy_and_openapi(capsys):
    svc_path = REPO_ROOT / "ops" / "systemd" / "tb-research-loop.service.tmpl"
    tmr_path = REPO_ROOT / "ops" / "systemd" / "tb-research-loop.timer"
    svc_text = svc_path.read_text(encoding="utf-8")
    tmr_text = tmr_path.read_text(encoding="utf-8")

    for token in (
        "__USER__",
        "__WORKSPACE__",
        "__STATE_DIR__",
        "__TB_API_URL__",
        "__TB_CMD__",
        "__PATH__",
        "Environment=PATH=__PATH__",
        "Environment=UV_PYTHON_PREFERENCE=managed",
        "--tb-cmd __TB_CMD__",
        "UMask=0027",
        "ProtectHome=read-only",
        "Nice=15",
        "IOSchedulingClass=idle",
        "CPUQuota=75%",
        "MemoryMax=1536M",
        "NoNewPrivileges=true",
        "ProtectSystem=strict",
        "TB_ACTOR=agent",
    ):
        assert token in svc_text, f"Missing hardened directive/placeholder {token}"
    assert "Unit=tb-research-loop.service" in tmr_text

    # Reproducible benchmark script smoke check (`--synthetic --stage1-only --json`).
    bench_mod = _load_module_from_path(
        "run_dev_benchmarks", REPO_ROOT / "examples" / "strategies" / "run_dev_benchmarks.py"
    )
    rc_b = bench_mod.main(["--synthetic", "--stage1-only", "--json"])
    out_b, err_b = capsys.readouterr()
    assert (rc_b, err_b) == (0, "")
    bench_json = json.loads(out_b)
    assert bench_json["protocol_version"] == "strategy-proto-v1.3"
    rows = bench_json["sections"][0]["rows"]
    assert len(rows) == 6
    assert all(r["ok"] is True for r in rows)
    assert all(r["dev_span"].split("..")[1] < "2022-12-01" for r in rows)

    # Hard BARE_IF_LIMIT = 0 AST gate across all new Wave 4B Python files.
    checked_py = (
        REPO_ROOT / "backend" / "app" / "cli" / "qualify.py",
        REPO_ROOT / "ops" / "research" / "loop_b_runner.py",
        REPO_ROOT / "examples" / "strategies" / "run_dev_benchmarks.py",
    )
    for py_path in checked_py:
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        bare_ifs = [
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse
        ]
        assert bare_ifs == [], f"Bare if found in {py_path} at lines {bare_ifs}"

    # Zero personal paths or secrets across all new/edited Wave 4B artifacts.
    privacy_re = re.compile(r"/Users/|/home/|BEGIN RSA PRIVATE KEY|sk-[A-Za-z0-9]{20,}")
    checked_text = (
        *checked_py,
        svc_path,
        tmr_path,
        REPO_ROOT / "examples" / "strategies" / "README.md",
        REPO_ROOT / ".agents" / "skills" / "tradingboard-operator" / "SKILL.md",
    )
    for txt_path in checked_text:
        content = txt_path.read_text(encoding="utf-8")
        assert privacy_re.search(content) is None, f"Forbidden path/secret pattern in {txt_path}"

    # Zero OpenAPI drift invariant (`app.openapi()` == `openapi.json`).
    committed_openapi = json.loads((REPO_ROOT / "openapi.json").read_text(encoding="utf-8"))
    assert app.openapi() == committed_openapi


def test_p3_qualify_fdr_shield_api_parity_and_loop_b_degraded_archive_health(tmp_path: Path):
    import os
    import stat

    from app.cli import qualify

    # 1. Stage-1 FDR shield: max_tolerable_dd_pct, dev_activity.passed=False,
    #    breakeven_pass=False, and HTTP --api dev_benchmark.mdd_b_stage_b_frac fallback.
    bt_http = {
        "report": {
            "dev_hac_stage_b": {"sr_ann": 0.65},
            "mdd_strat_dev_stage_b_frac": 0.28,
            "dev_benchmark": {"mdd_b_stage_b_frac": 0.32, "cagr_b_stage_b_pct": 9.0},
            "dev_activity": {
                "e_bar": 0.55,
                "round_trips": 6,
                "passed": False,
                "block_code": "insufficient_dev",
            },
            "breakeven_linear": {"status": "fail", "multiplier": 0.8},
        }
    }
    pf = qualify._eval_strategy_prefilter(
        bt_http,
        objective_enum="risk_adjusted",
        min_sharpe=0.3,
        max_dd_pct=35.0,
        min_active_ratio=0.10,
        max_tolerable_dd_pct=25.0,
    )
    assert pf["passed"] is False
    assert pf["observed"]["bench_b_max_dd_pct"] == 32.0
    assert pf["observed"]["delta_mdd_pp"] == 4.0
    assert pf["observed"]["dev_round_trips"] == 6
    assert pf["observed"]["breakeven_pass"] is False
    joined_reasons = " | ".join(pf["failed_reasons"])
    assert "策略上限 25.00%" in joined_reasons
    assert "insufficient_dev" in joined_reasons
    assert "breakeven_pass=false" in joined_reasons

    # 2. loop_b_runner: rc=10 yields status=degraded, syncs budget.json, archives
    #    queue/strategies/*.json (keeping deferred_budget), writes 0644 unit health under 0027.
    runner = _load_module_from_path(
        "loop_b_runner_p3", REPO_ROOT / "ops" / "research" / "loop_b_runner.py"
    )
    db_path = tmp_path / "p3.sqlite"
    _seed_rich_dev_db(db_path)
    queue_dir = tmp_path / "queue"
    strat_dir = queue_dir / "strategies"
    strat_dir.mkdir(parents=True)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    health_file = tmp_path / "health" / "loop_b.json"

    _write_json(strat_dir / "01_bad.json", _bad_strategy_spec())
    _write_json(
        strat_dir / "02_bad_prim.json",
        {
            "schema_version": "strategy/3",
            "name": "Bad Prim",
            "description": "Invalid primitive",
            "category": "trend_following",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["SPY"]},
            "regime": {
                "mode": "signal",
                "signal": {"type": "primitive", "kind": "unknown_kind", "symbol": "SPY"},
                "exposure_ladder": [0.0, 1.0],
            },
            "sizing": {"mode": "single_asset"},
            "stops": {"mode": "none"},
            "execution": {"fill_convention": "next_open"},
            "risk_limits": {"max_tolerable_dd_pct": 0.25},
        },
    )
    (state_dir / "budget.json").write_text(
        json.dumps({"utc_date": "2026-12-24", "trials_used": 2}), encoding="utf-8"
    )
    tb_bin = str(Path(sys.executable).with_name("tb"))
    old_umask = os.umask(0o027)
    try:
        rc = runner.main(
            [
                "--once",
                "--queue-dir",
                str(queue_dir),
                "--state-dir",
                str(state_dir),
                "--db",
                str(db_path),
                "--tb-cmd",
                tb_bin,
                "--max-daily-trials",
                "5",
                "--health-file",
                str(health_file),
                "--utc-date",
                "2026-12-24",
                "--json",
            ]
        )
    finally:
        os.umask(old_umask)
    assert rc == 0
    # Wait: read stdout from capsys not needed if we call run_cycle directly!
    # Re-check state.json, budget.json, archive/, and 0644 health_file cleanly.
    st_out = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    bud_out = json.loads((state_dir / "budget.json").read_text(encoding="utf-8"))
    assert st_out["last_status"] == "degraded"
    assert st_out["daily_trials_used"] == 2
    assert bud_out["trials_used"] == 2
    assert (state_dir / "archive" / "2026-12-24" / "01_bad.json").is_file()
    assert (state_dir / "archive" / "2026-12-24" / "02_bad_prim.json").is_file()
    assert list(strat_dir.glob("*.json")) == []
    assert health_file.is_file()
    assert stat.S_IMODE(health_file.stat().st_mode) == 0o644
    hb = json.loads(health_file.read_text(encoding="utf-8"))
    assert hb["schema_version"] == "tb.unit_health/1"
    assert hb["unit"] == "tb-research-loop"
    assert hb["status"] == "degraded"
    assert hb["action_needed_count"] == 1
    assert "rc10=1" in (hb["error"] or "")

    # 3. Verify already-seen non-deferred files are archived, deferred_budget stays,
    #    and symlinks are rejected by both _archive_strategy_file and _write_unit_health.
    queue_dir2 = tmp_path / "queue2"
    strat_dir2 = queue_dir2 / "strategies"
    strat_dir2.mkdir(parents=True)
    state_dir2 = tmp_path / "state2"
    state_dir2.mkdir()
    seen_spec = _bad_strategy_spec()
    deferred_spec = _good_strategy_spec(name="Synth Deferred Keep")
    _write_json(strat_dir2 / "seen_dup.json", seen_spec)
    _write_json(strat_dir2 / "deferred_keep.json", deferred_spec)
    seen_hash = runner.canonical_spec_hash(seen_spec)
    deferred_hash = runner.canonical_spec_hash(deferred_spec)
    (state_dir2 / "state.json").write_text(
        json.dumps(
            {
                "utc_date": "2026-12-24",
                "daily_trials_used": 5,
                "seen_specs": {
                    seen_hash: {"status": "stage1_rejected", "utc_date": "2026-12-23"},
                    deferred_hash: {"status": "deferred_budget", "utc_date": "2026-12-23"},
                },
            }
        ),
        encoding="utf-8",
    )
    (state_dir2 / "budget.json").write_text(
        json.dumps({"utc_date": "2026-12-24", "trials_used": 5}), encoding="utf-8"
    )
    ext_target = tmp_path / "outside.json"
    ext_target.write_text("{}", encoding="utf-8")
    sym_strat = strat_dir2 / "sym_link.json"
    sym_strat.symlink_to(ext_target)
    assert (
        runner._archive_strategy_file(
            sym_strat, queue_dir=queue_dir2, state_dir=state_dir2, utc_date="2026-12-24"
        )
        is False
    )
    sym_health = tmp_path / "sym_health.json"
    sym_health.symlink_to(ext_target)
    try:
        runner._write_unit_health(sym_health, {"unit": "tb-research-loop", "status": "ok"})
    except OSError as exc:
        assert "symlink" in str(exc)
    else:
        raise AssertionError("Expected OSError when writing unit health through symlink")
    sym_strat.unlink()

    rc2 = runner.main(
        [
            "--once",
            "--queue-dir",
            str(queue_dir2),
            "--state-dir",
            str(state_dir2),
            "--db",
            str(db_path),
            "--tb-cmd",
            tb_bin,
            "--max-daily-trials",
            "5",
            "--health-file",
            str(tmp_path / "health" / "loop_b2.json"),
            "--utc-date",
            "2026-12-24",
            "--json",
        ]
    )
    assert rc2 == 0
    assert (state_dir2 / "archive" / "2026-12-24" / "seen_dup.json").is_file()
    assert not (strat_dir2 / "seen_dup.json").exists()
    assert (strat_dir2 / "deferred_keep.json").is_file()
    assert not (state_dir2 / "archive" / "2026-12-24" / "deferred_keep.json").exists()
