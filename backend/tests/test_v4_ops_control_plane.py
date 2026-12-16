"""Comprehensive Wave 4A tests: Full Agent Control Plane CLI/API, Gated OOS Policy & OpenAPI parity.

Covers:
1. Uniform `TB_WRITE_TOKEN` enforcement across ALL new mutating HTTP routes.
2. `TB_OOS_PEEK_POLICY` (`confirm` vs `human_only`) on HTTP & CLI
   (`promote-check`, `publish`, `promote`).
3. Atomic `expected_peeks_used` check inside `BEGIN IMMEDIATE` (HTTP 409 / CLI exit 12 on mismatch)
   and mandatory `--confirm-oos-peek` / `--confirm-publish` flags (CLI exit 10).
4. Full `tb data`, `tb watchlist` (`--holding` exit 10, `--if-not-exists`, `--if-exists`, `--sync`),
   `tb market sector`, `tb valuation history`, `tb valuation dossier {put,archive}`
   (`--if-match` exit 13, `--purge --confirm-purge`), `tb momentum scan` new flags parity,
   `tb events *`, and `tb strategies *`.
5. Byte-for-byte OpenAPI exact parity (`openapi.json` == `app.openapi()`).
"""

from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db, deps
from app.cli import _parser, ops_cmd
from app.cli import main as cli_main
from app.cli.errors import (
    EXIT_AUTH_REQUIRED,
    EXIT_NOT_FOUND,
    EXIT_OK,
    EXIT_QUANT_GATE_BLOCKED,
    EXIT_VALIDATION,
    EXIT_VERSION_CONFLICT,
)
from app.cli.transport import ApiClient, resolve_runtime
from app.data import store
from app.domain.bars import Bar
from app.main import app
from app.screens import memo

NOW = datetime(2026, 4, 20, 15, 0, tzinfo=UTC)
REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_bars(n: int, start: date, drift: float, amp: float, phase: int) -> list[Bar]:
    out: list[Bar] = []
    cur = start
    px = 100.0
    for i in range(n):
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        r = drift + math.sin((i + phase) * 0.19) * amp
        px = max(10.0, px * (1.0 + r))
        out.append(
            Bar(
                date=cur.isoformat(),
                open=round(px * 0.998, 4),
                high=round(px * 1.006, 4),
                low=round(px * 0.994, 4),
                close=round(px, 4),
                volume=2_000_000.0,
            )
        )
        cur += timedelta(days=1)
    return out


def _sample_dossier(symbol: str = "STOCK_OPS", title: str = "合成控制面研究档案") -> dict[str, Any]:
    return {
        "schema_version": "dossier/1",
        "symbol": symbol,
        "title": title,
        "source_label": "synthetic-ops-test",
        "research_as_of": "2026-04-18",
        "review_by": "2026-07-18",
        "business_model": "saas_capex",
        "thesis": {
            "summary": "合成测试研究结论",
            "pillars": [
                {
                    "id": "p1",
                    "title": "增长支柱",
                    "detail": "用于测试 CLI dossier put 与乐观锁",
                    "evidence": ["ev1"],
                }
            ],
            "variant_perception": "合成测试分歧点",
        },
        "runway": {
            "horizon_months": 24,
            "drivers": [
                {
                    "metric": "revenue",
                    "label": "营收规模",
                    "current": 20.0,
                    "target": 30.0,
                    "unit": "$",
                    "by": "2027-Q4",
                    "evidence": ["ev1"],
                }
            ],
            "catalysts": [],
        },
        "peers": {"basis": "ev_sales", "rows": []},
        "valuation": {
            "method": "ev_sales",
            "target_horizon": "2027-12-31",
            "capital_structure": "pinned",
            "pinned": {"net_debt": -5.0e9, "shares": 1.0e9, "as_of": "2026-04-18"},
            "scenarios": {
                "bear": {
                    "probability": 0.25,
                    "multiple": 4.0,
                    "driver_value": 20.0e9,
                    "driver_label": "营收",
                    "narrative": "悲观情景",
                },
                "base": {
                    "probability": 0.50,
                    "multiple": 6.0,
                    "driver_value": 25.0e9,
                    "driver_label": "营收",
                    "narrative": "基准情景",
                },
                "bull": {
                    "probability": 0.25,
                    "multiple": 8.0,
                    "driver_value": 30.0e9,
                    "driver_label": "营收",
                    "narrative": "乐观情景",
                },
            },
        },
        "triggers": [
            {
                "id": "t1",
                "effect": "invalidate",
                "check": {"kind": "manual", "check_by": "2026-07-18"},
                "label": "季度复盘",
                "review_note": "核查季报增速",
            }
        ],
        "evidence": [
            {
                "id": "ev1",
                "kind": "filing",
                "title": "合成季报",
                "publisher": "Synthetic SEC",
                "as_of": "2026-04-10",
            }
        ],
        "limitations": ["合成测试数据"],
    }


def _sample_event_spec(key: str = "ops_vix_spike") -> dict[str, Any]:
    return {
        "key": key,
        "name": "控制面测试事件",
        "rationale": "验证 OOS 门控与事件生命周期 CLI",
        "conditions": [{"kind": "value", "reading": "VIX", "op": "ge", "threshold": 20.0}],
        "gate": {
            "metric": "return",
            "direction": "better",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
        },
        "prompt_active": "波动高位",
        "prompt_inactive": "波动平稳",
        "invalidation_conditions": ["样本不足"],
    }


def _sample_strategy_spec() -> dict[str, Any]:
    return {
        "schema_version": "strategy/1",
        "name": "控制面测试策略",
        "description": "验证策略 OOS 门控与全生命周期 CLI",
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
            "spread_bps": 2.0,
            "slippage_bps": 3.0,
        },
    }


@pytest.fixture()
def ops_env(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TB_AGENT_TOKEN", raising=False)
    monkeypatch.delenv("TB_HUMAN_TOKEN", raising=False)
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    monkeypatch.delenv("TB_OOS_PEEK_POLICY", raising=False)
    db_path = tmp_path / "v4_ops.sqlite"
    conn = db.connect(db_path)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        start_d = date(2019, 1, 2)
        n_bars = 1350
        for sym, kind, name, drift, amp, phase in (
            ("SPY", "etf", "S&P 500 ETF", 0.0005, 0.011, 1),
            ("XLK", "etf", "Tech ETF", 0.0007, 0.015, 2),
            ("SPX", "index", "S&P 500", 0.0005, 0.011, 1),
            ("STOCK_OPS", "stock", "Synth Ops Corp", 0.0006, 0.014, 4),
        ):
            store.upsert_instrument(conn, sym, kind, name)
            store.upsert_bars(
                conn, sym, _make_bars(n_bars, start_d, drift, amp, phase), "synthetic", stamp
            )
        store.upsert_instrument(conn, "VIX", "index", "VIX")
        vix_base = _make_bars(n_bars, start_d, 0.0, 0.02, 7)
        vix_bars = [
            Bar(
                date=b.date,
                open=round(16.0 + (idx % 14), 4),
                high=round(18.0 + (idx % 14), 4),
                low=round(15.0 + (idx % 14), 4),
                close=round(17.0 + (idx % 14), 4),
                volume=0.0,
            )
            for idx, b in enumerate(vix_base)
        ]
        store.upsert_bars(conn, "VIX", vix_bars, "synthetic", stamp)
        store.insert_watchlist(conn, "STOCK_OPS", "watch", False, stamp)
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    memo.clear()

    def _override_conn():
        c = db.connect(db_path)
        try:
            yield c
        finally:
            c.close()

    def _override_read_conn():
        c = db.connect(db_path, readonly=True)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[deps.get_conn] = _override_conn
    app.dependency_overrides[deps.get_read_conn] = _override_read_conn
    app.dependency_overrides[deps.get_now] = lambda: NOW
    client = TestClient(app)
    try:
        yield client, db_path
    finally:
        app.dependency_overrides.clear()
        memo.clear()


def test_uniform_write_token_guard_on_all_new_mutating_routes(ops_env, monkeypatch):
    """Every new Wave 4A mutating HTTP endpoint rejects missing/wrong token with 401."""
    client, _ = ops_env
    monkeypatch.setenv("TB_WRITE_TOKEN", "ops-write-secret")

    mutating_endpoints = (
        ("POST", "/api/data/refresh/spx", {}),
        ("POST", "/api/data/refresh/catchup", {}),
        ("POST", "/api/data/refresh/weekly", {}),
        ("POST", "/api/data/refresh/fundamentals", {}),
        ("POST", "/api/data/refresh/dividends", {}),
        ("POST", "/api/data/refresh/flows", {}),
        ("POST", "/api/events/1/archive", None),
        ("POST", "/api/strategies/1/archive", None),
        ("POST", "/api/simulations", {"strategy_id": 1, "method": "block_bootstrap"}),
    )
    for method, path, body in mutating_endpoints:
        res_missing = client.request(method, path, json=body)
        assert res_missing.status_code == 401, f"{method} {path} should require write token"
        res_wrong = client.request(
            method, path, json=body, headers={"X-TB-Write-Token": "wrong-token"}
        )
        assert res_wrong.status_code == 401, f"{method} {path} should reject invalid write token"


def test_gated_oos_peek_policy_and_atomic_expected_peeks_used(ops_env, monkeypatch, capsys):
    """Verify --confirm-oos-peek, --expected-peeks-used mismatch (409/exit 12), --confirm-publish,
    and TB_OOS_PEEK_POLICY (confirm vs human_only -> 403/exit 14 for agent)."""
    client, db_path = ops_env

    # Seed 1 event and 1 strategy.
    ev_id = int(client.post("/api/events", json=_sample_event_spec()).json()["id"])
    st_id = int(
        client.post(
            "/api/strategies", json={"key": "ops_oos_strat", "spec": _sample_strategy_spec()}
        ).json()["id"]
    )

    # 1. Missing --confirm-oos-peek -> exit 10
    rc_no_conf = cli_main(
        [
            "events",
            "promote-check",
            "--family",
            "ops_fam",
            "--event",
            str(ev_id),
            "--expected-peeks-used",
            "0",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    assert rc_no_conf == EXIT_VALIDATION
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "confirm_oos_peek_required"

    rc_st_no_conf = cli_main(
        [
            "strategies",
            "promote-check",
            "--strategy",
            str(st_id),
            "--expected-peeks-used",
            "0",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    assert rc_st_no_conf == EXIT_VALIDATION
    capsys.readouterr()

    # 2. Missing --expected-peeks-used -> exit 10
    rc_no_exp = cli_main(
        [
            "strategies",
            "promote-check",
            "--strategy",
            str(st_id),
            "--confirm-oos-peek",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    assert rc_no_exp == EXIT_VALIDATION
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "expected_peeks_used_required"

    # 3. Atomic expected_peeks_used mismatch inside BEGIN IMMEDIATE -> HTTP 409 & CLI exit 12!
    # Wave D1: privileged promote-check requires TB_HUMAN_TOKEN (human_only fail-closed default).
    human_tok = "ops-human-secret"
    monkeypatch.setenv("TB_HUMAN_TOKEN", human_tok)
    human_hdr = {"X-TB-Human-Token": human_tok}
    ev_mismatch_http = client.post(
        "/api/events/trials",
        json={
            "event_id": ev_id,
            "hypothesis_family": "ops_fam",
            "mode": "promote_check",
            "expected_peeks_used": 99,
            "actor": "human",
        },
        headers=human_hdr,
    )
    assert ev_mismatch_http.status_code == 409

    st_mismatch_http = client.post(
        "/api/strategies/trials",
        json={
            "strategy_id": st_id,
            "mode": "promote_check",
            "expected_peeks_used": 99,
            "actor": "human",
        },
        headers=human_hdr,
    )
    assert st_mismatch_http.status_code == 409

    rc_mismatch_cli = cli_main(
        [
            "strategies",
            "promote-check",
            "--strategy",
            str(st_id),
            "--confirm-oos-peek",
            "--expected-peeks-used",
            "99",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_mm, err_mm = capsys.readouterr()
    assert rc_mismatch_cli == EXIT_QUANT_GATE_BLOCKED and out_mm == ""
    assert json.loads(err_mm)["error"]["category"] == "quant_gate_blocked"
    monkeypatch.delenv("TB_HUMAN_TOKEN", raising=False)

    # 4. Missing --confirm-publish -> exit 10
    assert (
        cli_main(["events", "publish", str(ev_id), "--db", str(db_path)], now=NOW)
        == EXIT_VALIDATION
    )
    capsys.readouterr()
    assert (
        cli_main(["strategies", "promote", str(st_id), "--db", str(db_path)], now=NOW)
        == EXIT_VALIDATION
    )
    capsys.readouterr()

    # 5. TB_OOS_PEEK_POLICY=human_only rejects actor=agent with HTTP 403 / CLI exit 14!
    monkeypatch.setenv("TB_OOS_PEEK_POLICY", "human_only")

    assert (
        client.post(
            "/api/events/trials",
            json={
                "event_id": ev_id,
                "hypothesis_family": "ops_fam",
                "mode": "promote_check",
                "expected_peeks_used": 0,
                "actor": "agent",
            },
        ).status_code
        == 403
    )
    # Header X-TB-Actor: agent MUST also block even when body omits `actor` or sends `human`!
    assert (
        client.post(
            "/api/events/trials",
            json={
                "event_id": ev_id,
                "hypothesis_family": "ops_fam",
                "mode": "promote_check",
            },
            headers={"X-TB-Actor": "agent"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/events/trials",
            json={
                "event_id": ev_id,
                "hypothesis_family": "ops_fam",
                "mode": "promote_check",
                "actor": "human",
            },
            headers={"X-TB-Actor": "agent"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/strategies/trials",
            json={
                "strategy_id": st_id,
                "mode": "promote_check",
                "expected_peeks_used": 0,
                "actor": "agent",
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/strategies/trials",
            json={
                "strategy_id": st_id,
                "mode": "promote_check",
            },
            headers={"X-TB-Actor": "agent"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/strategies/trials",
            json={
                "strategy_id": st_id,
                "mode": "promote_check",
                "actor": "human",
            },
            headers={"X-TB-Actor": "agent"},
        ).status_code
        == 403
    )
    # Explore trials with X-TB-Actor: agent (body omitting actor) MUST persist actor="agent".
    ev_exp_hdr = client.post(
        "/api/events/trials",
        json={"event_id": ev_id, "hypothesis_family": "ops_fam", "mode": "explore"},
        headers={"X-TB-Actor": "agent", "X-TB-Actor-Id": "hdr-bot-1"},
    )
    assert ev_exp_hdr.status_code == 200, ev_exp_hdr.text
    assert ev_exp_hdr.json()["trial"]["actor"] == "agent"
    assert ev_exp_hdr.json()["trial"]["actor_id"] == "hdr-bot-1"

    st_exp_hdr = client.post(
        "/api/strategies/trials",
        json={"strategy_id": st_id, "mode": "explore"},
        headers={"X-TB-Actor": "agent", "X-TB-Actor-Id": "hdr-bot-2"},
    )
    assert st_exp_hdr.status_code == 200, st_exp_hdr.text
    assert st_exp_hdr.json()["trial"]["actor"] == "agent"
    assert st_exp_hdr.json()["trial"]["actor_id"] == "hdr-bot-2"
    assert (
        client.post(f"/api/events/{ev_id}/publish", headers={"X-TB-Actor": "agent"}).status_code
        == 403
    )
    assert (
        client.post(f"/api/strategies/{st_id}/promote", headers={"X-TB-Actor": "agent"}).status_code
        == 403
    )

    rc_agent_blocked = cli_main(
        [
            "strategies",
            "promote-check",
            "--strategy",
            str(st_id),
            "--confirm-oos-peek",
            "--expected-peeks-used",
            "0",
            "--actor",
            "agent",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_ab, err_ab = capsys.readouterr()
    assert rc_agent_blocked == EXIT_AUTH_REQUIRED and out_ab == ""
    assert json.loads(err_ab)["error"]["code"] == "oos_policy_human_only"

    # Under human_only, bare `--actor human` WITHOUT TB_HUMAN_TOKEN MUST fail closed (exit 14)!
    rc_bare_human_blocked = cli_main(
        [
            "strategies",
            "promote-check",
            "--strategy",
            str(st_id),
            "--confirm-oos-peek",
            "--expected-peeks-used",
            "0",
            "--actor",
            "human",
            "--dry-run",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_bh, err_bh = capsys.readouterr()
    assert rc_bare_human_blocked == EXIT_AUTH_REQUIRED and out_bh == ""
    assert json.loads(err_bh)["error"]["code"] == "oos_policy_human_only"

    # Under human_only, valid TB_HUMAN_TOKEN passes policy gate (reaches dry-run preview exit 0).
    monkeypatch.setenv("TB_HUMAN_TOKEN", human_tok)
    rc_human_ok = cli_main(
        [
            "strategies",
            "promote-check",
            "--strategy",
            str(st_id),
            "--confirm-oos-peek",
            "--expected-peeks-used",
            "0",
            "--actor",
            "human",
            "--dry-run",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    assert rc_human_ok == EXIT_OK
    capsys.readouterr()


def test_watchlist_sector_valuation_dossier_and_momentum_cli(
    ops_env, tmp_path: Path, capsys, monkeypatch
):
    """End-to-end tests for watchlist, sector, valuation history/dossier, and momentum flags."""
    _, db_path = ops_env

    # 1. Watchlist: --holding -> exit 10
    rc_hold = cli_main(
        ["watchlist", "add", "STOCK_NEW", "--holding", "--db", str(db_path)], now=NOW
    )
    out_h, err_h = capsys.readouterr()
    assert rc_hold == EXIT_VALIDATION and out_h == ""
    assert json.loads(err_h)["error"]["code"] == "holding_flag_retired"

    # Add -> idempotent replay with --if-not-exists -> conflict without it
    assert cli_main(["watchlist", "add", "STOCK_NEW", "--db", str(db_path)], now=NOW) == EXIT_OK
    add1 = json.loads(capsys.readouterr().out)
    assert add1["idempotent_replay"] is False and add1["data"]["symbol"] == "STOCK_NEW"

    assert (
        cli_main(
            ["watchlist", "add", "STOCK_NEW", "--if-not-exists", "--db", str(db_path)], now=NOW
        )
        == EXIT_OK
    )
    add2 = json.loads(capsys.readouterr().out)
    assert add2["idempotent_replay"] is True and add2["data"]["already_exists"] is True

    assert (
        cli_main(["watchlist", "add", "STOCK_NEW", "--db", str(db_path)], now=NOW)
        == EXIT_QUANT_GATE_BLOCKED
    )
    capsys.readouterr()

    # Star / unstar & list
    assert cli_main(["watchlist", "star", "STOCK_NEW", "--db", str(db_path)], now=NOW) == EXIT_OK
    assert json.loads(capsys.readouterr().out)["data"]["starred"] is True
    assert (
        cli_main(["watchlist", "star", "STOCK_NEW", "--off", "--db", str(db_path)], now=NOW)
        == EXIT_OK
    )
    assert json.loads(capsys.readouterr().out)["data"]["starred"] is False
    assert cli_main(["watchlist", "list", "--db", str(db_path)], now=NOW) == EXIT_OK
    wl_data = json.loads(capsys.readouterr().out)["data"]
    assert any(r["symbol"] == "STOCK_NEW" for lst in wl_data["lists"] for r in lst["rows"])

    # Remove -> idempotent replay with --if-exists -> 404 (exit 11) without it
    assert cli_main(["watchlist", "remove", "STOCK_NEW", "--db", str(db_path)], now=NOW) == EXIT_OK
    capsys.readouterr()
    assert (
        cli_main(["watchlist", "remove", "STOCK_NEW", "--if-exists", "--db", str(db_path)], now=NOW)
        == EXIT_OK
    )
    rm2 = json.loads(capsys.readouterr().out)
    assert rm2["idempotent_replay"] is True and rm2["data"]["not_found"] is True
    assert (
        cli_main(["watchlist", "remove", "STOCK_NEW", "--db", str(db_path)], now=NOW)
        == EXIT_NOT_FOUND
    )
    capsys.readouterr()

    # Watchlist add --sync chains /api/data/refresh/symbols cleanly over API transport
    calls: list[tuple[str, str]] = []

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path == "/api/watchlist":
            return httpx.Response(201, json={"symbol": "STOCK_SYNC", "has_bars": False})
        elif request.url.path == "/api/data/refresh/symbols":
            return httpx.Response(200, json={"results": [{"symbol": "STOCK_SYNC", "status": "ok"}]})
        else:
            return httpx.Response(200, json={"results": []})

    mock_http = httpx.Client(
        base_url="http://mock.test", transport=httpx.MockTransport(_mock_handler)
    )
    adapter = ApiClient("http://mock.test", client=mock_http)
    p_sync = _parser().parse_args(
        ["watchlist", "add", "STOCK_SYNC", "--sync", "--api", "http://mock.test"]
    )
    _, sync_data, _, _, _ = ops_cmd.run_watchlist_ops(
        "add", resolve_runtime(p_sync), p_sync, NOW, api_client=adapter
    )
    assert calls == [("POST", "/api/watchlist"), ("POST", "/api/data/refresh/symbols")]
    assert "sync" in sync_data

    # 2. Data sync commands over mocked API transport (all 8 actions)
    data_paths: list[str] = []

    def _data_mock(request: httpx.Request) -> httpx.Response:
        data_paths.append(request.url.path)
        return httpx.Response(200, json={"results": []})

    data_client = ApiClient(
        "http://mock.test",
        client=httpx.Client(base_url="http://mock.test", transport=httpx.MockTransport(_data_mock)),
    )
    data_cli_cases = (
        ("refresh", ["data", "refresh", "--api", "http://mock.test"], "/api/data/refresh"),
        (
            "sync-symbols",
            ["data", "sync-symbols", "STOCK_OPS", "--api", "http://mock.test"],
            "/api/data/refresh/symbols",
        ),
        ("sync-spx", ["data", "sync-spx", "--api", "http://mock.test"], "/api/data/refresh/spx"),
        ("catchup", ["data", "catchup", "--api", "http://mock.test"], "/api/data/refresh/catchup"),
        (
            "sync-weekly",
            ["data", "sync-weekly", "--api", "http://mock.test"],
            "/api/data/refresh/weekly",
        ),
        (
            "sync-fundamentals",
            ["data", "sync-fundamentals", "--api", "http://mock.test"],
            "/api/data/refresh/fundamentals",
        ),
        (
            "sync-dividends",
            ["data", "sync-dividends", "--api", "http://mock.test"],
            "/api/data/refresh/dividends",
        ),
        (
            "sync-flows",
            ["data", "sync-flows", "--api", "http://mock.test"],
            "/api/data/refresh/flows",
        ),
    )
    for kind, argv, expected_path in data_cli_cases:
        parsed = _parser().parse_args(argv)
        ops_cmd.run_data_ops(kind, resolve_runtime(parsed), parsed, NOW, api_client=data_client)
        assert data_paths[-1] == expected_path

    # Invalid Pydantic bounds on `tb data sync-spx` / `sync-flows` MUST exit 10 (never 1).
    for bad_argv in (
        ["data", "sync-spx", "--backfill-limit", "-1", "--db", str(db_path)],
        ["data", "sync-spx", "--backfill-limit", "-1", "--dry-run", "--db", str(db_path)],
        ["data", "sync-flows", "--workers", "99", "--db", str(db_path)],
        ["data", "sync-flows", "--workers", "99", "--dry-run", "--db", str(db_path)],
    ):
        rc_bad = cli_main(bad_argv, now=NOW)
        out_b, err_b = capsys.readouterr()
        assert rc_bad == EXIT_VALIDATION and out_b == ""
        assert json.loads(err_b)["error"]["category"] == "validation_error"

    # 3. Market sector (day & week + unknown -> exit 11)
    assert (
        cli_main(["market", "sector", "XLK", "--period", "week", "--db", str(db_path)], now=NOW)
        == EXIT_OK
    )
    assert json.loads(capsys.readouterr().out)["data"]["symbol"] == "XLK"
    assert (
        cli_main(["market", "sector", "NO_SUCH_SECTOR", "--db", str(db_path)], now=NOW)
        == EXIT_NOT_FOUND
    )
    capsys.readouterr()

    # 4. Valuation history & dossier put/archive (If-Match -> exit 13, purge guard -> exit 10)
    assert cli_main(["valuation", "history", "STOCK_OPS", "--db", str(db_path)], now=NOW) == EXIT_OK
    assert json.loads(capsys.readouterr().out)["data"]["symbol"] == "STOCK_OPS"

    d_file = tmp_path / "ops_dossier.json"
    d_file.write_text(
        json.dumps(_sample_dossier("STOCK_OPS"), ensure_ascii=False), encoding="utf-8"
    )

    # put -> v1
    assert (
        cli_main(
            [
                "valuation",
                "dossier",
                "put",
                "STOCK_OPS",
                "--file",
                str(d_file),
                "--db",
                str(db_path),
            ],
            now=NOW,
        )
        == EXIT_OK
    )
    put1 = json.loads(capsys.readouterr().out)
    assert put1["idempotent_replay"] is False and put1["data"]["dossier"]["version"] == 1

    # identical put -> idempotent_replay=True
    assert (
        cli_main(
            [
                "valuation",
                "dossier",
                "put",
                "STOCK_OPS",
                "--file",
                str(d_file),
                "--db",
                str(db_path),
            ],
            now=NOW,
        )
        == EXIT_OK
    )
    assert json.loads(capsys.readouterr().out)["idempotent_replay"] is True

    # stale If-Match -> exit 13 (version_conflict)
    d_file_v2 = tmp_path / "ops_dossier_v2.json"
    d_file_v2.write_text(
        json.dumps(_sample_dossier("STOCK_OPS", title="更新版研究档案"), ensure_ascii=False),
        encoding="utf-8",
    )
    rc_conflict = cli_main(
        [
            "valuation",
            "dossier",
            "put",
            "STOCK_OPS",
            "--file",
            str(d_file_v2),
            "--if-match",
            "99",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    assert rc_conflict == EXIT_VERSION_CONFLICT
    capsys.readouterr()

    # purge without --confirm-purge -> exit 10
    assert (
        cli_main(
            ["valuation", "dossier", "archive", "STOCK_OPS", "--purge", "--db", str(db_path)],
            now=NOW,
        )
        == EXIT_VALIDATION
    )
    capsys.readouterr()

    # soft archive succeeds unprivileged; physical purge requires TB_HUMAN_TOKEN (exit 14 without)
    assert (
        cli_main(["valuation", "dossier", "archive", "STOCK_OPS", "--db", str(db_path)], now=NOW)
        == EXIT_OK
    )
    capsys.readouterr()
    assert (
        cli_main(
            [
                "valuation",
                "dossier",
                "archive",
                "STOCK_OPS",
                "--purge",
                "--confirm-purge",
                "--db",
                str(db_path),
            ],
            now=NOW,
        )
        == EXIT_AUTH_REQUIRED
    )
    capsys.readouterr()
    monkeypatch.setenv("TB_HUMAN_TOKEN", "v4-ops-purge-human-token")
    assert (
        cli_main(
            [
                "valuation",
                "dossier",
                "archive",
                "STOCK_OPS",
                "--purge",
                "--confirm-purge",
                "--db",
                str(db_path),
            ],
            now=NOW,
        )
        == EXIT_OK
    )
    monkeypatch.delenv("TB_HUMAN_TOKEN", raising=False)
    capsys.readouterr()

    # 5. Momentum scan new flag parity (--streak-window, --pick-top-pool, --pick-count)
    rc_mom = cli_main(
        [
            "momentum",
            "scan",
            "--streak-window",
            "4",
            "--pick-top-pool",
            "20",
            "--pick-count",
            "3",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    assert rc_mom == EXIT_OK
    mom_out = json.loads(capsys.readouterr().out)
    assert mom_out["schema_version"] == "tb.momentum.scan/1"

    # 6. Events & Strategies full non-dry-run lifecycle via CLI
    ev_spec_path = tmp_path / "ops_ev.json"
    ev_spec_path.write_text(
        json.dumps(_sample_event_spec("ops_cli_ev"), ensure_ascii=False), encoding="utf-8"
    )
    st_spec_path = tmp_path / "ops_st.json"
    st_spec_path.write_text(
        json.dumps(_sample_strategy_spec(), ensure_ascii=False), encoding="utf-8"
    )

    assert cli_main(["events", "catalog", "--db", str(db_path)], now=NOW) == EXIT_OK
    capsys.readouterr()
    assert (
        cli_main(["events", "create", "--spec", str(ev_spec_path), "--db", str(db_path)], now=NOW)
        == EXIT_OK
    )
    ev_id = int(json.loads(capsys.readouterr().out)["data"]["id"])
    assert cli_main(["events", "get", str(ev_id), "--db", str(db_path)], now=NOW) == EXIT_OK
    capsys.readouterr()
    assert cli_main(["events", "backtest", str(ev_id), "--db", str(db_path)], now=NOW) == EXIT_OK
    capsys.readouterr()
    assert (
        cli_main(
            [
                "events",
                "explore",
                "--family",
                "ops_cli_fam",
                "--event",
                str(ev_id),
                "--db",
                str(db_path),
            ],
            now=NOW,
        )
        == EXIT_OK
    )
    capsys.readouterr()
    assert cli_main(["events", "trials", "--db", str(db_path)], now=NOW) == EXIT_OK
    assert len(json.loads(capsys.readouterr().out)["data"]["trials"]) >= 1
    assert cli_main(["events", "radar", "--db", str(db_path)], now=NOW) == EXIT_OK
    capsys.readouterr()
    assert cli_main(["events", "timeline", str(ev_id), "--db", str(db_path)], now=NOW) == EXIT_OK
    capsys.readouterr()
    assert cli_main(["events", "archive", str(ev_id), "--db", str(db_path)], now=NOW) == EXIT_OK
    assert json.loads(capsys.readouterr().out)["data"]["status"] == "archived"

    assert (
        cli_main(
            [
                "strategies",
                "create",
                "--key",
                "ops_cli_st",
                "--spec",
                str(st_spec_path),
                "--db",
                str(db_path),
            ],
            now=NOW,
        )
        == EXIT_OK
    )
    st_id = int(json.loads(capsys.readouterr().out)["data"]["id"])
    assert cli_main(["strategies", "get", str(st_id), "--db", str(db_path)], now=NOW) == EXIT_OK
    capsys.readouterr()
    assert (
        cli_main(["strategies", "backtest", "--spec", str(st_id), "--db", str(db_path)], now=NOW)
        == EXIT_OK
    )
    capsys.readouterr()
    assert (
        cli_main(["strategies", "explore", "--strategy", str(st_id), "--db", str(db_path)], now=NOW)
        == EXIT_OK
    )
    capsys.readouterr()
    assert cli_main(["strategies", "trials", "--db", str(db_path)], now=NOW) == EXIT_OK
    assert len(json.loads(capsys.readouterr().out)["data"]["trials"]) >= 1
    assert (
        cli_main(["strategies", "signal", "--strategy", str(st_id), "--db", str(db_path)], now=NOW)
        == EXIT_OK
    )
    assert json.loads(capsys.readouterr().out)["data"]["schema_version"] == "target_exposure/1"
    assert cli_main(["strategies", "archive", str(st_id), "--db", str(db_path)], now=NOW) == EXIT_OK
    assert json.loads(capsys.readouterr().out)["data"]["status"] == "archived"
    assert cli_main(["strategies", "list", "--db", str(db_path)], now=NOW) == EXIT_OK
    assert json.loads(capsys.readouterr().out)["data"]["items"] == []
    assert (
        cli_main(["strategies", "list", "--include-archived", "--db", str(db_path)], now=NOW)
        == EXIT_OK
    )
    assert [it["id"] for it in json.loads(capsys.readouterr().out)["data"]["items"]] == [st_id]


def test_openapi_json_exact_parity_and_v4_routes():
    """Committed `openapi.json` MUST match `app.openapi()` byte-for-byte and expose v4 routes."""
    openapi_file = REPO_ROOT / "openapi.json"
    assert openapi_file.is_file(), "Missing root openapi.json"
    live_schema = app.openapi()
    expected_text = json.dumps(live_schema, indent=2, ensure_ascii=False) + "\n"
    actual_text = openapi_file.read_text(encoding="utf-8")
    assert actual_text == expected_text, "openapi.json is out of sync with app.openapi()"

    paths = set(live_schema["paths"].keys())
    required_v4_paths = {
        "/api/ledger/verify",
        "/api/math/cross-asset-profile",
        "/api/math/regime-matrix",
        "/api/math/metrics",
        "/api/math/factors",
        "/api/math/vol",
        "/api/math/cov",
        "/api/math/pca",
        "/api/math/stationarity",
        "/api/simulations",
        "/api/simulations/compare",
        "/api/simulations/{run_id}",
        "/api/data/refresh/spx",
        "/api/data/refresh/catchup",
        "/api/data/refresh/weekly",
        "/api/data/refresh/fundamentals",
        "/api/data/refresh/dividends",
        "/api/data/refresh/flows",
        "/api/events/{event_id}",
        "/api/events/{event_id}/archive",
        "/api/strategies/{strategy_id}",
        "/api/strategies/{strategy_id}/archive",
    }
    missing = sorted(required_v4_paths - paths)
    assert missing == [], f"Missing Wave 4A OpenAPI paths: {missing}"


def test_operator_skill_markdown_cli_examples_all_parse():
    """Every `tb ...` CLI example in tradingboard-operator SKILL.md MUST parse with `_parser()`."""
    import re
    import shlex

    skill_path = REPO_ROOT / ".agents" / "skills" / "tradingboard-operator" / "SKILL.md"
    assert skill_path.is_file()
    text = skill_path.read_text(encoding="utf-8")
    parser = _parser()
    parsed_count = 0
    for block in re.findall(r"```bash\n(.*?)```", text, re.S):
        joined = re.sub(r"\\\n\s*", " ", block)
        for line in joined.splitlines():
            cleaned = line.split("#", 1)[0].strip()
            if cleaned.startswith("tb "):
                argv = shlex.split(cleaned)[1:]
                parser.parse_args(argv)
                parsed_count += 1
            else:
                pass
    assert parsed_count >= 50
