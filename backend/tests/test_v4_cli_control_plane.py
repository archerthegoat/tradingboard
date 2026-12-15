"""Wave 1B tests: v4 AI-Native CLI control plane infra, dual transport, uniform auth & privacy."""

from __future__ import annotations

import io
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import deps
from app.cli import control
from app.cli import main as cli_main
from app.cli.errors import (
    EXIT_AUTH_REQUIRED,
    EXIT_DATA_OR_SLA_ERROR,
    EXIT_INTERNAL,
    EXIT_LEDGER_CORRUPT,
    EXIT_NOT_FOUND,
    EXIT_OK,
    EXIT_QUANT_GATE_BLOCKED,
    EXIT_USAGE,
    EXIT_VALIDATION,
    EXIT_VERSION_CONFLICT,
    CliError,
    from_http_status,
    render_error,
)
from app.cli.transport import ApiClient, resolve_runtime
from app.data import store
from app.db import connect
from app.deps import get_now
from app.domain.bars import Bar
from app.main import app

NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


@pytest.fixture
def seeded_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "v4_cli.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    monkeypatch.delenv("TRADINGBOARD_API_URL", raising=False)
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    monkeypatch.delenv("TB_ACTOR", raising=False)
    monkeypatch.delenv("TB_ACTOR_ID", raising=False)
    conn = connect(db_path)
    try:
        store.upsert_instrument(conn, "SPY", "etf", "S&P 500 ETF")
        store.upsert_bars(
            conn,
            "SPY",
            [
                Bar("2026-11-04", 580.0, 582.0, 579.0, 581.0, 1_000_000.0),
                Bar("2026-11-05", 581.0, 585.0, 580.0, 584.0, 1_200_000.0),
            ],
            "synthetic",
            NOW.isoformat(timespec="seconds"),
        )
        store.replace_dividends(
            conn,
            "SPY",
            "2026-11-01",
            "2026-11-06",
            [("2026-11-05", 1.50)],
            "synthetic",
            NOW.isoformat(timespec="seconds"),
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


@pytest.fixture
def api_client(seeded_db: Path) -> TestClient:
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_semantic_exit_codes_and_tb_error_v1_envelope():
    mapping = [
        (400, EXIT_USAGE, "usage_error"),
        (401, EXIT_AUTH_REQUIRED, "auth_required"),
        (403, EXIT_AUTH_REQUIRED, "auth_required"),
        (404, EXIT_NOT_FOUND, "not_found"),
        (409, EXIT_QUANT_GATE_BLOCKED, "quant_gate_blocked"),
        (412, EXIT_VERSION_CONFLICT, "version_conflict"),
        (422, EXIT_VALIDATION, "validation_error"),
        (503, EXIT_DATA_OR_SLA_ERROR, "data_or_sla_error"),
        (500, EXIT_INTERNAL, "internal_error"),
    ]
    for status, expected_exit, expected_cat in mapping:
        exc = from_http_status(status, f"err-{status}", details={"k": status})
        assert exc.exit_code == expected_exit
        assert exc.category == expected_cat
        rendered = render_error(exc, command="events promote-check", output_format="json")
        body = json.loads(rendered)
        assert body["schema_version"] == "tb.error/1"
        assert body["envelope_version"] == "1.1"
        assert body["ok"] is False
        assert body["command"] == "events promote-check"
        assert body["error"]["http_status"] == status
        assert body["error"]["category"] == expected_cat
        assert body["error"]["details"] == {"k": status}

    ledger_exc = from_http_status(409, "试验账本哈希链异常", code="ledger_chain_corrupt")
    assert ledger_exc.exit_code == EXIT_LEDGER_CORRUPT
    assert ledger_exc.category == "ledger_corrupt"

    ledger_integrity_exc = from_http_status(409, "策略试验账本完整性约束拒收")
    assert ledger_integrity_exc.exit_code == EXIT_LEDGER_CORRUPT
    assert ledger_integrity_exc.category == "ledger_corrupt"

    compact = render_error(ledger_exc, command="ledger verify", output_format="json", compact=True)
    assert "\n" not in compact.strip()
    assert json.loads(compact)["error"]["code"] == "ledger_chain_corrupt"

    md_err = render_error(ledger_exc, command="ledger verify", output_format="md")
    assert md_err == "tb: error: 试验账本哈希链异常\n"


def test_global_flags_before_and_after_subcommand_and_conflicts(
    seeded_db: Path, capsys: pytest.CaptureFixture[str]
):
    # Global flags BEFORE subcommand
    rc = cli_main(
        [
            "--json",
            "--compact",
            "--dry-run",
            "--actor",
            "human",
            "--actor-id",
            "ops-1",
            "data",
            "status",
            "--db",
            str(seeded_db),
        ],
        now=NOW,
    )
    out, err = capsys.readouterr()
    assert rc == EXIT_OK and err == ""
    assert "\n" not in out.strip()
    body = json.loads(out)
    assert body["schema_version"] == "tb.data.status/1"
    assert body["envelope_version"] == "1.1"
    assert body["ok"] is True
    assert body["dry_run"] is True
    assert body["idempotent_replay"] is False
    assert body["actor"] == {"type": "human", "id": "ops-1"}
    assert body["db_generation"] == body["data"]["generation"]

    # Global flags AFTER subcommand
    rc2 = cli_main(
        [
            "data",
            "status",
            "--db",
            str(seeded_db),
            "--json",
            "--compact",
            "--actor",
            "agent",
            "--actor-id",
            "trading-assistant",
        ],
        now=NOW,
    )
    out2, err2 = capsys.readouterr()
    assert rc2 == EXIT_OK and err2 == ""
    body2 = json.loads(out2)
    assert body2["actor"] == {"type": "agent", "id": "trading-assistant"}
    assert body2["dry_run"] is False

    # Conflicting --json and --format md -> exit 10
    rc_c1 = cli_main(
        ["--json", "data", "status", "--format", "md", "--db", str(seeded_db)],
        now=NOW,
    )
    out_c1, err_c1 = capsys.readouterr()
    assert rc_c1 == EXIT_VALIDATION and out_c1 == ""
    assert "tb: error:" in err_c1

    # Conflicting --db and --api -> exit 10 with tb.error/1 JSON on stderr
    rc_c2 = cli_main(
        ["data", "status", "--db", str(seeded_db), "--api", "http://127.0.0.1:4299"],
        now=NOW,
    )
    out_c2, err_c2 = capsys.readouterr()
    assert rc_c2 == EXIT_VALIDATION and out_c2 == ""
    err_obj = json.loads(err_c2)
    assert err_obj["schema_version"] == "tb.error/1"
    assert err_obj["error"]["code"] == "conflicting_flags"

    # Invalid --write-token-env name -> exit 10
    rc_c3 = cli_main(
        ["data", "status", "--db", str(seeded_db), "--write-token-env", "bad-var!"],
        now=NOW,
    )
    out_c3, err_c3 = capsys.readouterr()
    assert rc_c3 == EXIT_VALIDATION and out_c3 == ""
    assert json.loads(err_c3)["error"]["code"] == "invalid_env_var_name"


def test_data_status_and_stale_dual_transport_db_and_api(
    seeded_db: Path, api_client: TestClient, capsys: pytest.CaptureFixture[str]
):
    # 1. Direct DB mode: data status (json + md)
    rc_db = cli_main(["data", "status", "--db", str(seeded_db)], now=NOW)
    out_db, err_db = capsys.readouterr()
    assert rc_db == EXIT_OK and err_db == ""
    body_db = json.loads(out_db)
    assert body_db["data"]["transport"] == "db"
    assert body_db["data"]["transport_enum"] == {"code": "db", "label": "直连只读 SQLite"}
    assert body_db["data"]["as_of"] == "2026-11-05"
    assert body_db["as_of"] == "2026-11-05"

    rc_md = cli_main(["data", "status", "--db", str(seeded_db), "--format", "md"], now=NOW)
    out_md, err_md = capsys.readouterr()
    assert rc_md == EXIT_OK and err_md == "" and "数据集分组新鲜度" in out_md

    # 2. HTTP API transport mode via injected offline TestClient
    from app.cli import _parser

    parsed_args = _parser().parse_args(["data", "status", "--api", "http://testserver"])
    runtime = resolve_runtime(parsed_args)
    client_adapter = ApiClient("http://testserver", client=api_client)
    as_of_api, data_api, _, gen_api = control.run_data_status(
        runtime, NOW, api_client=client_adapter
    )
    assert data_api["transport"] == "api"
    assert as_of_api == "2026-11-05"
    assert gen_api == body_db["data"]["generation"]
    assert (
        data_api["freshness"]["expected_session"]
        == body_db["data"]["freshness"]["expected_session"]
    )

    # 3. Direct DB & API mode: data stale with --group filter
    rc_st = cli_main(["data", "stale", "--group", "bars,macro", "--db", str(seeded_db)], now=NOW)
    out_st, err_st = capsys.readouterr()
    assert rc_st == EXIT_OK and err_st == ""
    st_body = json.loads(out_st)
    assert st_body["schema_version"] == "tb.data.stale/1"
    assert st_body["envelope_version"] == "1.1"
    assert st_body["data"]["group_filter"] == ["bars", "macro"]
    assert all(it["group"] in {"bars", "macro"} for it in st_body["data"]["items"])

    parsed_st = _parser().parse_args(
        ["data", "stale", "--group", "bars", "--api", "http://testserver"]
    )
    st_rt = resolve_runtime(parsed_st)
    _, st_api_data, _, _ = control.run_data_stale(st_rt, parsed_st, NOW, api_client=client_adapter)
    assert st_api_data["transport"] == "api"
    assert st_api_data["group_filter"] == ["bars"]
    assert all(it["group"] == "bars" for it in st_api_data["items"])

    # Invalid --group -> exit 10
    rc_bad_grp = cli_main(
        ["data", "stale", "--group", "unknown_grp", "--db", str(seeded_db)],
        now=NOW,
    )
    out_bg, err_bg = capsys.readouterr()
    assert rc_bad_grp == EXIT_VALIDATION and out_bg == ""
    assert json.loads(err_bg)["error"]["code"] == "invalid_freshness_group"


def test_ledger_verify_clean_vs_tampered_exits_21_and_dividend_sanity_exits_20(
    seeded_db: Path, api_client: TestClient, capsys: pytest.CaptureFixture[str]
):
    # 1. Clean DB -> exit 0
    rc_ok = cli_main(["ledger", "verify", "--db", str(seeded_db)], now=NOW)
    out_ok, err_ok = capsys.readouterr()
    assert rc_ok == EXIT_OK and err_ok == ""
    ok_body = json.loads(out_ok)
    assert ok_body["schema_version"] == "tb.ledger.verify/1"
    assert ok_body["envelope_version"] == "1.1"
    assert ok_body["data"]["all_valid"] is True
    assert ok_body["data"]["event_trials"]["valid"] is True
    assert ok_body["data"]["strategy_trials"]["valid"] is True
    assert ok_body["data"]["dividends"]["checked"] is True
    assert ok_body["data"]["dividends"]["sanity_ok"] is True
    assert ok_body["data"]["dividends"]["coverage_symbols"] == 1
    assert ok_body["data"]["dividends"]["dividend_rows"] == 1

    # Clean Markdown output
    rc_md = cli_main(["ledger", "verify", "--db", str(seeded_db), "--format", "md"], now=NOW)
    assert rc_md == EXIT_OK and "不可篡改账本与分红覆盖核验" in capsys.readouterr().out

    # 2. Clean API transport -> exit 0
    from app.cli import _parser

    parsed_lv = _parser().parse_args(["ledger", "verify", "--api", "http://testserver"])
    lv_rt = resolve_runtime(parsed_lv)
    client_adapter = ApiClient("http://testserver", client=api_client)
    _, lv_api_data, lv_api_warns, _ = control.run_ledger_verify(
        lv_rt, NOW, api_client=client_adapter
    )
    assert lv_api_data["transport"] == "api"
    assert lv_api_data["all_valid"] is True
    assert lv_api_data["dividends"]["checked"] is True
    assert lv_api_data["dividends"]["sanity_ok"] is True
    assert lv_api_data["dividends"]["coverage_symbols"] == 1
    assert lv_api_data["dividends"]["dividend_rows"] == 1
    assert lv_api_warns == []

    # 3. Tamper event_trials trigger -> MUST exit 21 with tb.error/1 JSON on stderr and empty stdout
    tampered_ev = seeded_db.with_name("tampered_event.sqlite")
    tampered_ev.write_bytes(seeded_db.read_bytes())
    conn_ev = sqlite3.connect(tampered_ev)
    try:
        conn_ev.execute("DROP TRIGGER trg_event_trials_no_delete")
        conn_ev.commit()
    finally:
        conn_ev.close()

    rc_ev = cli_main(["ledger", "verify", "--db", str(tampered_ev)], now=NOW)
    out_ev, err_ev = capsys.readouterr()
    assert rc_ev == EXIT_LEDGER_CORRUPT and out_ev == ""
    err_ev_obj = json.loads(err_ev)
    assert err_ev_obj["schema_version"] == "tb.error/1"
    assert err_ev_obj["error"]["code"] == "ledger_chain_corrupt"
    assert err_ev_obj["error"]["category"] == "ledger_corrupt"
    assert err_ev_obj["error"]["details"]["event_trials"]["valid"] is False

    # 3b. API transport ALSO fails with exit 21 when remote ledger reports chain_valid=False
    tampered_http = httpx.Client(
        base_url="http://tampered.test",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json=(
                    {
                        "chain_valid": False,
                        "chain_errors": ["缺少防篡改触发器：trg_event_trials_no_delete"],
                        "trials": [],
                    }
                    if req.url.path == "/api/events/trials"
                    else (
                        {"chain_valid": True, "chain_errors": [], "trials": []}
                        if req.url.path == "/api/strategies/trials"
                        else {"generation": 1, "as_of": "2026-11-05"}
                    )
                ),
            )
        ),
    )
    try:
        with pytest.raises(CliError) as api_corrupt_exc:
            control.run_ledger_verify(
                lv_rt, NOW, api_client=ApiClient("http://tampered.test", client=tampered_http)
            )
        assert api_corrupt_exc.value.exit_code == EXIT_LEDGER_CORRUPT
    finally:
        tampered_http.close()

    # 4. Tamper strategy_trials trigger -> MUST exit 21
    tampered_st = seeded_db.with_name("tampered_strategy.sqlite")
    tampered_st.write_bytes(seeded_db.read_bytes())
    conn_st = sqlite3.connect(tampered_st)
    try:
        conn_st.execute("DROP TRIGGER trg_strategy_trials_no_update")
        conn_st.commit()
    finally:
        conn_st.close()

    rc_st = cli_main(["ledger", "verify", "--db", str(tampered_st)], now=NOW)
    out_st, err_st = capsys.readouterr()
    assert rc_st == EXIT_LEDGER_CORRUPT and out_st == ""
    err_st_obj = json.loads(err_st)
    assert err_st_obj["error"]["details"]["strategy_trials"]["valid"] is False

    # 5. Orphan dividend row outside dividend_coverage -> MUST exit 20
    bad_div = seeded_db.with_name("bad_div.sqlite")
    bad_div.write_bytes(seeded_db.read_bytes())
    conn_div = sqlite3.connect(bad_div)
    try:
        conn_div.execute(
            "INSERT INTO dividends (symbol, ex_date, cash_amount, source, fetched_at) "
            "VALUES ('ORPHAN_ETF', '2026-11-05', 0.50, 'synthetic', '2026-11-06T00:00:00Z')"
        )
        conn_div.commit()
    finally:
        conn_div.close()

    rc_div = cli_main(["ledger", "verify", "--db", str(bad_div)], now=NOW)
    out_div, err_div = capsys.readouterr()
    assert rc_div == EXIT_DATA_OR_SLA_ERROR and out_div == ""
    assert json.loads(err_div)["error"]["code"] == "dividend_coverage_sanity_failed"


def test_stdin_spec_dash_works_for_calc_and_empty_stdin_exits_10(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    calc_json = json.dumps(
        {
            "method": "ev_sales",
            "symbol": "STOCK_SAAS",
            "price": 100.0,
            "revenue": 20e9,
            "net_debt": -5e9,
            "shares": 1e9,
            "bear": 4.0,
            "base": 6.0,
            "bull": 8.0,
        }
    )
    monkeypatch.setattr("sys.stdin", io.StringIO(calc_json))
    rc = cli_main(["valuation", "calc", "--spec", "-"], now=NOW)
    out, err = capsys.readouterr()
    assert rc == EXIT_OK and err == ""
    body = json.loads(out)
    assert body["schema_version"] == "tb.valuation.calc/1"
    assert body["data"]["symbol"] == "STOCK_SAAS"

    monkeypatch.setattr("sys.stdin", io.StringIO("   "))
    rc_empty = cli_main(["valuation", "calc", "--spec", "-"], now=NOW)
    out_e, err_e = capsys.readouterr()
    assert rc_empty == EXIT_VALIDATION and out_e == ""
    assert json.loads(err_e)["error"]["code"] == "empty_stdin"


def test_uniform_write_token_across_all_mutating_http_routes(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    secret = "v4-super-secret-token"
    monkeypatch.setenv("TB_WRITE_TOKEN", secret)

    mutating_cases: list[tuple[str, str, dict[str, Any] | None]] = [
        ("POST", "/api/watchlist", {"symbol": "STOCK_SYNTH", "kind": "stock"}),
        ("PATCH", "/api/watchlist/STOCK_SYNTH", {"starred": True}),
        ("DELETE", "/api/watchlist/STOCK_SYNTH", None),
        ("POST", "/api/data/refresh", None),
        ("POST", "/api/data/refresh/symbols", {"symbols": ["STOCK_SYNTH"]}),
        ("POST", "/api/events", {}),
        ("POST", "/api/events/trials", {"hypothesis_family": "f"}),
        ("POST", "/api/events/999/backtest", None),
        ("POST", "/api/events/999/publish", None),
        ("POST", "/api/events/999/unpublish", None),
        ("POST", "/api/strategies", {}),
        ("POST", "/api/strategies/trials", {}),
        ("POST", "/api/strategies/999/promote", None),
        ("POST", "/api/strategies/999/unpublish", None),
        ("PUT", "/api/valuation/dossiers/STOCK_SYNTH", {}),
        ("DELETE", "/api/valuation/dossiers/STOCK_SYNTH", None),
    ]

    for method, path, body in mutating_cases:
        # 1) Missing token -> 401
        r_missing = api_client.request(method, path, json=body)
        assert r_missing.status_code == 401, f"{method} {path} did not enforce TB_WRITE_TOKEN"
        # 2) Wrong token -> 401
        r_wrong = api_client.request(method, path, json=body, headers={"X-TB-Write-Token": "wrong"})
        assert r_wrong.status_code == 401, f"{method} {path} accepted wrong token"

    # Valid X-TB-Write-Token and Bearer token both pass auth (non-401)
    r_ok_header = api_client.post(
        "/api/watchlist",
        json={"symbol": "STOCK_SYNTH", "kind": "stock"},
        headers={"X-TB-Write-Token": secret},
    )
    assert r_ok_header.status_code == 201

    r_ok_bearer = api_client.patch(
        "/api/watchlist/STOCK_SYNTH",
        json={"starred": True},
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert r_ok_bearer.status_code == 204

    r_ok_del = api_client.delete(
        "/api/watchlist/STOCK_SYNTH",
        headers={"X-TB-Write-Token": secret},
    )
    assert r_ok_del.status_code == 204

    # Pure read and stateless calc endpoints stay open without write token
    assert api_client.get("/api/status").status_code == 200
    assert (
        api_client.post(
            "/api/valuation/calc",
            json={
                "method": "ev_sales",
                "symbol": "STOCK_SAAS",
                "price": 100.0,
                "revenue": 20e9,
                "net_debt": -5e9,
                "shares": 1e9,
                "bear": 4.0,
                "base": 6.0,
                "bull": 8.0,
            },
        ).status_code
        == 200
    )


def test_watchlist_retires_holding_flag_and_get_deepseek_removed(api_client: TestClient):
    # Dead LLM dependency removed from app.deps
    assert not hasattr(deps, "get_deepseek")
    assert not hasattr(deps, "Deepseek")

    # POST /api/watchlist with holding=True -> HTTP 422
    r_add_holding = api_client.post(
        "/api/watchlist", json={"symbol": "STOCK_ALPHA", "kind": "stock", "holding": True}
    )
    assert r_add_holding.status_code == 422

    # POST without holding (or holding=False) succeeds with holding stored as 0
    r_add_ok = api_client.post("/api/watchlist", json={"symbol": "STOCK_ALPHA", "kind": "stock"})
    assert r_add_ok.status_code == 201

    # PATCH /api/watchlist/{symbol} with holding=True -> HTTP 422
    r_patch_holding = api_client.patch("/api/watchlist/STOCK_ALPHA", json={"holding": True})
    assert r_patch_holding.status_code == 422

    # PATCH with starred=True succeeds and keeps holding=False
    r_patch_star = api_client.patch("/api/watchlist/STOCK_ALPHA", json={"starred": True})
    assert r_patch_star.status_code == 204
    wl = api_client.get("/api/screens/watchlist").json()
    watch = next(lst["rows"] for lst in wl["lists"] if lst["key"] == "watch")
    assert [(r["symbol"], r["holding"], r["starred"]) for r in watch] == [
        ("STOCK_ALPHA", False, True)
    ]


def test_api_client_write_token_env_and_401_maps_to_exit_14(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("TB_WRITE_TOKEN", "expected-token")
    monkeypatch.setenv("CUSTOM_TOKEN_VAR", "expected-token")

    bad_client = ApiClient("http://testserver", write_token="wrong", client=api_client)
    with pytest.raises(CliError) as exc_info:
        bad_client.request_json("POST", "/api/watchlist", json_body={"symbol": "STOCK_BETA"})
    assert exc_info.value.exit_code == EXIT_AUTH_REQUIRED
    assert exc_info.value.http_status == 401

    good_client = ApiClient("http://testserver", write_token="expected-token", client=api_client)
    created = good_client.request_json("POST", "/api/watchlist", json_body={"symbol": "STOCK_BETA"})
    assert created == {"symbol": "STOCK_BETA", "has_bars": False}

    # Unreachable server maps to EXIT_DATA_OR_SLA_ERROR (20)
    def _boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    down_http = httpx.Client(base_url="http://down.test", transport=httpx.MockTransport(_boom))
    down_client = ApiClient("http://down.test", client=down_http)
    with pytest.raises(CliError) as down_exc:
        down_client.get_json("/api/status")
    assert down_exc.value.exit_code == EXIT_DATA_OR_SLA_ERROR
    down_http.close()


def test_api_transport_fails_closed_on_unsupported_commands_and_explicit_db_ignores_bad_api_env(
    seeded_db: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    from app import cli as cli_pkg

    opened: list[Any] = []
    orig_open = cli_pkg._open

    def _spy_open(path: Path | None):
        opened.append(path)
        return orig_open(path)

    monkeypatch.setattr(cli_pkg, "_open", _spy_open)

    # 1. Explicit --api on local-only event-backtest MUST fail closed with exit 10 and never open DB
    spec_file = seeded_db.parent / "dummy_event.json"
    spec_file.write_text("{}", encoding="utf-8")
    rc_ev = cli_main(
        ["event-backtest", "--spec", str(spec_file), "--api", "http://127.0.0.1:4299"], now=NOW
    )
    out_ev, err_ev = capsys.readouterr()
    assert rc_ev == EXIT_VALIDATION and out_ev == ""
    err_ev_obj = json.loads(err_ev)
    assert err_ev_obj["schema_version"] == "tb.error/1"
    assert err_ev_obj["error"]["code"] == "api_transport_unsupported"
    assert opened == []

    # 2. Explicit --api on local-only legacy check & schema MUST fail closed with exit 10
    rc_leg = cli_main(["legacy", "check", "--api", "http://127.0.0.1:4299"], now=NOW)
    out_leg, err_leg = capsys.readouterr()
    assert rc_leg == EXIT_VALIDATION and out_leg == ""
    assert json.loads(err_leg)["error"]["code"] == "api_transport_unsupported"

    rc_schema = cli_main(["schema", "list", "--api", "http://127.0.0.1:4299"], now=NOW)
    out_schema, err_schema = capsys.readouterr()
    assert rc_schema == EXIT_VALIDATION and out_schema == ""
    assert json.loads(err_schema)["error"]["code"] == "api_transport_unsupported"

    # 3. TRADINGBOARD_API_URL without TRADINGBOARD_DB / --db fails closed on local-only commands
    monkeypatch.delenv("TRADINGBOARD_DB", raising=False)
    monkeypatch.setenv("TRADINGBOARD_API_URL", "http://127.0.0.1:4299")
    rc_env = cli_main(["event-backtest", "--spec", str(spec_file)], now=NOW)
    out_env, err_env = capsys.readouterr()
    assert rc_env == EXIT_VALIDATION and out_env == ""
    assert json.loads(err_env)["error"]["code"] == "api_transport_unsupported"
    assert opened == []

    # 4. Stray invalid TRADINGBOARD_API_URL env MUST NOT break explicit --db calls
    monkeypatch.setenv("TRADINGBOARD_API_URL", "not-a-valid-url")
    rc_db = cli_main(["data", "status", "--db", str(seeded_db)], now=NOW)
    out_db, err_db = capsys.readouterr()
    assert rc_db == EXIT_OK and err_db == ""
    assert json.loads(out_db)["data"]["transport"] == "db"


def test_unhandled_exception_in_main_emits_structured_tb_error_v1(
    seeded_db: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    from app import cli as cli_pkg

    def _boom(*_args: Any, **_kwargs: Any):
        raise RuntimeError("simulated unexpected crash")

    monkeypatch.setattr(cli_pkg, "_run", _boom)

    rc = cli_main(["data", "status", "--db", str(seeded_db)], now=NOW)
    out, err = capsys.readouterr()
    assert rc == EXIT_INTERNAL and out == ""
    err_obj = json.loads(err)
    assert err_obj["schema_version"] == "tb.error/1"
    assert err_obj["envelope_version"] == "1.1"
    assert err_obj["ok"] is False
    assert err_obj["command"] == "data status"
    assert err_obj["error"]["category"] == "internal_error"
    assert err_obj["error"]["code"] == "unhandled_exception"
    assert "RuntimeError" in err_obj["error"]["message"]

    rc_md = cli_main(["data", "status", "--format", "md", "--db", str(seeded_db)], now=NOW)
    out_md, err_md = capsys.readouterr()
    assert rc_md == EXIT_INTERNAL and out_md == ""
    assert err_md.startswith("tb: error:") and "RuntimeError" in err_md
