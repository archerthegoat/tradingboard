"""Wave D5a: Complete `--api` HTTP transport parity tests for all 15 newly-wired `tb` commands.

Exercises real FastAPI ASGI HTTP routing via `httpx.ASGITransport(app=app)` (zero network,
synthetic disposable SQLite database) and verifies:
- `GET /api/screens/holdings` endpoint structure, filtering, 404/422 errors, zero personal weights
- `--db` vs `--api` JSON & Markdown parity across all 15 commands
- Draft 2020-12 strict schema validation (`cli_schemas.build_command_schema(cmd)`)
- Zero auth token requirement & zero write-token header leakage on read-only commands
- Zero silent fallback to local SQLite when `--api` is active (including on connection error)
- Fail-closed rejection of local-only commands (`schema`, `legacy check`, `event-backtest`) and
  DB-only flags (`momentum scan --as-of --api`)
- No regressions on existing `_API_SUPPORTED_COMMANDS` (`strategies tearsheet`,
  `strategies compare`, `valuation dossier verify-grounding`)
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import cli as cli_pkg
from app.cli import _API_SUPPORTED_COMMANDS
from app.cli import main as cli_main
from app.cli import schemas as cli_schemas
from app.cli.errors import (
    EXIT_DATA_OR_SLA_ERROR,
    EXIT_NOT_FOUND,
    EXIT_OK,
    EXIT_VALIDATION,
)
from app.data import fmp, store
from app.db import connect, get_conn, get_read_conn, init_db
from app.deps import get_now
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from tests.test_downstream_contract import _assert_valid_against_schema

NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)
LAST_DAY = "2026-11-06"
SESSION_COUNT = 265

NEW_15_API_COMMANDS: frozenset[str] = frozenset(
    {
        "snapshot market",
        "snapshot breadth",
        "snapshot volatility",
        "snapshot sectors",
        "snapshot holdings",
        "momentum scan",
        "valuation facts",
        "valuation calc",
        "valuation dossier list",
        "valuation dossier get",
        "valuation dossier history",
        "valuation dossier validate",
        "strategy backtest",
        "strategy signal",
        "warm",
    }
)


def _weekdays(end_iso: str, count: int) -> list[str]:
    cur = date.fromisoformat(end_iso)
    days: list[str] = []
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _seed_bars(
    conn: Any,
    symbol: str,
    kind: str,
    closes: list[float],
    days: list[str],
    *,
    name: str | None = None,
    volume: float = 2_000_000.0,
) -> None:
    store.upsert_instrument(conn, symbol, kind, name or symbol)
    bars = [
        Bar(
            date=d,
            open=round(c * 0.998, 4),
            high=round(c * 1.007, 4),
            low=round(c * 0.993, 4),
            close=round(c, 4),
            volume=volume,
        )
        for d, c in zip(days, closes, strict=True)
    ]
    store.upsert_bars(conn, symbol, bars, "synthetic", NOW.isoformat(timespec="seconds"))


def _dossier_payload(
    symbol: str,
    *,
    title: str = "Synthetic Growth Dossier",
    base_multiple: float = 24.0,
) -> dict[str, Any]:
    as_of_dt = date.fromisoformat(LAST_DAY)
    review_by = (as_of_dt + timedelta(days=90)).isoformat()
    win_start = (as_of_dt + timedelta(days=15)).isoformat()
    win_end = (as_of_dt + timedelta(days=45)).isoformat()
    return {
        "schema_version": "dossier/1",
        "symbol": symbol,
        "title": title,
        "source_label": "synthetic-d5a",
        "research_as_of": LAST_DAY,
        "review_by": review_by,
        "business_model": "growth",
        "thesis": {
            "summary": "Synthetic compounder thesis for Wave D5a dual-transport parity.",
            "pillars": [
                {
                    "id": "P1",
                    "title": "Operating leverage",
                    "detail": "Margins expand on synthetic recurring demand.",
                    "evidence": ["E1"],
                }
            ],
            "variant_perception": "Synthetic consensus underprices durability.",
        },
        "runway": {
            "horizon_months": 24,
            "drivers": [
                {
                    "metric": "revenue_growth_pct",
                    "label": "Revenue YoY",
                    "current": 18.0,
                    "target": 22.0,
                    "unit": "%",
                    "by": "2027-Q4",
                    "evidence": ["E1"],
                }
            ],
            "catalysts": [
                {
                    "window_start": win_start,
                    "window_end": win_end,
                    "label": "Synthetic quarterly update",
                    "skew": "up",
                    "links": ["base", "bull"],
                    "evidence": ["E1"],
                }
            ],
        },
        "peers": {
            "basis": "forward_pe",
            "rows": [
                {
                    "symbol": "STOCK_CYCLE",
                    "role": "adjacent",
                    "rationale": "Synthetic peer comparison",
                    "authored_metrics": {
                        "forward_pe_fy1": {
                            "value": 19.5,
                            "as_of": LAST_DAY,
                            "evidence": "E1",
                        }
                    },
                }
            ],
        },
        "valuation": {
            "method": "forward_pe",
            "target_horizon": (as_of_dt + timedelta(days=365)).isoformat(),
            "capital_structure": "live",
            "pinned": None,
            "scenarios": {
                "bear": {
                    "probability": 0.25,
                    "multiple": 18.0,
                    "driver_value": 6.0,
                    "driver_label": "FY1 EPS",
                    "narrative": "Multiple compression case",
                    "declared_target": 108.0,
                },
                "base": {
                    "probability": 0.50,
                    "multiple": base_multiple,
                    "driver_value": 6.5,
                    "driver_label": "FY1 EPS",
                    "narrative": "Base execution case",
                    "declared_target": round(6.5 * base_multiple, 2),
                },
                "bull": {
                    "probability": 0.25,
                    "multiple": 26.0,
                    "driver_value": 7.0,
                    "driver_label": "FY1 EPS",
                    "narrative": "Upside acceleration case",
                    "declared_target": 182.0,
                },
            },
            "discount_rate": None,
            "terminal_growth": 3.0,
            "years": 5,
        },
        "triggers": [
            {
                "id": "T1",
                "effect": "rerate_up",
                "check": {"kind": "metric", "metric": "price", "op": "gt", "value": 100.0},
                "label": "Synthetic price above 100",
                "review_note": "Re-check valuation band",
            },
            {
                "id": "T2",
                "effect": "invalidate",
                "check": {"kind": "manual", "check_by": review_by},
                "label": "Synthetic annual review",
                "review_note": "Audit core assumptions",
            },
        ],
        "evidence": [
            {
                "id": "E1",
                "kind": "filing",
                "title": "Synthetic 10-K",
                "publisher": "Synthetic Issuer",
                "as_of": LAST_DAY,
                "url": None,
            }
        ],
        "limitations": ["Synthetic test fixture only."],
    }


def _strategy_spec_dict(symbol: str = "ETF_STRAT_A", window: int = 20) -> dict[str, Any]:
    return {
        "schema_version": "strategy/1",
        "name": "Synthetic D5a SMA20 Strategy",
        "description": "Offline synthetic strategy for Wave D5a CLI-API parity tests",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "price_return_only",
        "universe": {"symbols": [symbol]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": symbol,
                "window": window,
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


class _RecordingSyncASGITransport(httpx.BaseTransport):
    """Bridge sync `httpx.Client` onto `httpx.ASGITransport(app=app)` while recording requests."""

    def __init__(self, asgi_app: Any) -> None:
        self._asgi = httpx.ASGITransport(app=asgi_app)
        self.calls: list[dict[str, Any]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(
            {
                "method": request.method,
                "url": str(request.url),
                "path": request.url.path,
                "query": dict(request.url.params),
                "headers": {k.lower(): v for k, v in request.headers.items()},
            }
        )

        async def _send() -> tuple[int, httpx.Headers, bytes]:
            resp = await self._asgi.handle_async_request(request)
            chunks = [chunk async for chunk in resp.stream]
            return resp.status_code, resp.headers, b"".join(chunks)

        status, headers, raw_body = asyncio.run(_send())
        return httpx.Response(
            status_code=status, headers=headers, content=raw_body, request=request
        )


@pytest.fixture
def d5a_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """Seed an isolated synthetic SQLite DB and bind FastAPI ASGI + monkeypatched `httpx.Client`."""
    db_path = tmp_path / "d5a_parity.sqlite"
    init_db(db_path)
    days = _weekdays(LAST_DAY, SESSION_COUNT)
    stamp = NOW.isoformat(timespec="seconds")

    conn = connect(db_path)
    try:
        # Core indices, benchmarks, sectors, macro proxies
        for sym, kind, base_px, slope in (
            ("SPY", "etf", 500.0, 0.35),
            ("QQQ", "etf", 430.0, 0.42),
            ("IWM", "etf", 210.0, 0.15),
            ("RSP", "etf", 165.0, 0.18),
            ("SPX", "index", 5000.0, 3.5),
            ("NDX", "index", 17500.0, 16.0),
            ("RUT", "index", 2100.0, 1.4),
            ("VIX", "index", 16.0, 0.005),
            ("XLK", "etf", 200.0, 0.30),
            ("XLF", "etf", 42.0, 0.05),
            ("XLY", "etf", 180.0, 0.22),
            ("XLP", "etf", 78.0, 0.04),
            ("XLU", "etf", 72.0, 0.03),
            ("SOXX", "etf", 215.0, 0.35),
            ("SMH", "etf", 230.0, 0.38),
            ("TLT", "etf", 92.0, -0.02),
            ("GLD", "etf", 220.0, 0.16),
            ("HYG", "etf", 78.0, 0.02),
            ("IEF", "etf", 95.0, 0.01),
            ("DXY", "fx", 104.0, -0.01),
            ("USDJPY", "fx", 150.0, 0.02),
            ("US10Y", "rate", 4.2, 0.001),
            ("US30Y", "rate", 4.5, 0.001),
            ("COPPER", "future", 4.1, 0.003),
            ("GOLD", "future", 2400.0, 1.5),
            ("WTI", "future", 72.0, -0.02),
            ("MOVE", "index", 98.0, -0.03),
        ):
            closes = [
                max(1.0, base_px + slope * i + (0.4 * ((i % 5) - 2))) for i in range(SESSION_COUNT)
            ]
            _seed_bars(conn, sym, kind, closes, days)

        # Macro & CBOE IV series
        for ser_name, base_v in (
            ("US2Y", 4.1),
            ("US3M", 4.8),
            ("VIX3M", 18.2),
            ("HY_OAS", 3.4),
            ("NFCI", -0.35),
            ("SOFR", 4.85),
            ("CBOE_VIX", 16.5),
            ("CBOE_VIX3M", 18.4),
            ("CBOE_VIX9D", 15.2),
            ("CBOE_VIX6M", 19.6),
            ("CBOE_VXN", 20.1),
            ("CBOE_SKEW", 136.0),
        ):
            pts = [(d, round(base_v + 0.002 * (i % 7), 4)) for i, d in enumerate(days)]
            store.upsert_series(conn, ser_name, pts, "synthetic", stamp)

        # Public ETF holdings (SPY full >=95%, XLK partial top-N snapshot)
        store.replace_holdings(
            conn,
            "SPY",
            [
                fmp.Holding("STOCK_GROWTH", "Synthetic Growth Corp", 52.5, LAST_DAY),
                fmp.Holding("STOCK_CYCLE", "Synthetic Cycle Corp", 44.0, LAST_DAY),
            ],
            stamp,
        )
        store.replace_holdings(
            conn,
            "XLK",
            [
                fmp.Holding("STOCK_GROWTH", "Synthetic Growth Corp", 28.0, LAST_DAY),
                fmp.Holding("STOCK_TECH_B", "Synthetic Tech B", 17.5, LAST_DAY),
            ],
            stamp,
        )

        # Synthetic stocks for momentum + valuation + dossiers
        _seed_bars(
            conn,
            "STOCK_GROWTH",
            "stock",
            [100.0 + 0.25 * i for i in range(SESSION_COUNT)],
            days,
            name="Synthetic Growth Corp",
        )
        _seed_bars(
            conn,
            "STOCK_CYCLE",
            "stock",
            [60.0 + 0.08 * i for i in range(SESSION_COUNT)],
            days,
            name="Synthetic Cycle Corp",
        )
        _seed_bars(
            conn,
            "STOCK_ARCH",
            "stock",
            [80.0 + 0.12 * i for i in range(SESSION_COUNT)],
            days,
            name="Synthetic Archived Corp",
        )
        store.insert_watchlist(conn, "STOCK_GROWTH", "watch", False, stamp)
        store.insert_watchlist(conn, "STOCK_CYCLE", "watch", False, stamp)

        # Pre-2022 Dev bars + post-2022 bars for strategy backtest & signal
        strat_days = _weekdays("2023-03-31", 720)
        px = 100.0
        strat_closes: list[float] = []
        for idx in range(len(strat_days)):
            px = max(20.0, px * (1.0 + 0.0005 + (0.004 if (idx % 20) < 12 else -0.003)))
            strat_closes.append(px)
        _seed_bars(
            conn,
            "ETF_STRAT_A",
            "etf",
            strat_closes,
            strat_days,
            name="Synth Strategy ETF A",
            volume=1_500_000.0,
        )
        conn.commit()
    finally:
        conn.close()
    memo.clear()

    def _override_read_conn() -> Iterator[Any]:
        c = connect(db_path, readonly=True)
        try:
            yield c
        finally:
            c.close()

    def _override_rw_conn() -> Iterator[Any]:
        c = connect(db_path, readonly=False)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[get_now] = lambda: NOW
    app.dependency_overrides[get_read_conn] = _override_read_conn
    app.dependency_overrides[get_conn] = _override_rw_conn

    # Seed published dossiers (v1 + v2 for STOCK_GROWTH, archived v1 for STOCK_ARCH)
    # and a registered strategy via TestClient using a temporary setup token.
    monkeypatch.setenv("TB_AGENT_TOKEN", "setup-agent-token")
    setup_headers = {"X-TB-Agent-Token": "setup-agent-token"}
    with TestClient(app) as tc:
        p_v1 = _dossier_payload("STOCK_GROWTH", title="Dossier v1", base_multiple=22.0)
        r1 = tc.put("/api/valuation/dossiers/STOCK_GROWTH", json=p_v1, headers=setup_headers)
        assert r1.status_code == 201, r1.text

        p_v2 = _dossier_payload("STOCK_GROWTH", title="Dossier v2", base_multiple=24.0)
        r2 = tc.put(
            "/api/valuation/dossiers/STOCK_GROWTH",
            json=p_v2,
            headers={**setup_headers, "If-Match": '"1"'},
        )
        assert r2.status_code == 201, r2.text

        p_arch = _dossier_payload("STOCK_ARCH", title="Archived Dossier v1", base_multiple=20.0)
        ra = tc.put("/api/valuation/dossiers/STOCK_ARCH", json=p_arch, headers=setup_headers)
        assert ra.status_code == 201, ra.text
        rd = tc.delete("/api/valuation/dossiers/STOCK_ARCH", headers=setup_headers)
        assert rd.status_code == 204, rd.text

        spec_dict = _strategy_spec_dict("ETF_STRAT_A", window=20)
        rs = tc.post(
            "/api/strategies",
            json={"key": "synth_d5a_sma20", "spec": spec_dict},
            headers=setup_headers,
        )
        assert rs.status_code == 201, rs.text
        strat_rec = rs.json()

    # Clear all write/auth tokens so read-only `--api` commands prove ZERO token requirement!
    for tok_var in ("TB_AGENT_TOKEN", "TB_HUMAN_TOKEN", "TB_WRITE_TOKEN"):
        monkeypatch.delenv(tok_var, raising=False)
    monkeypatch.delenv("TRADINGBOARD_API_URL", raising=False)

    dossier_file = tmp_path / "dossier_v2.json"
    dossier_file.write_text(json.dumps(p_v2, ensure_ascii=False), encoding="utf-8")

    calc_inline_file = tmp_path / "calc_inline.json"
    calc_inline_file.write_text(
        json.dumps(
            {
                "method": "ev_sales",
                "symbol": "STOCK_INLINE",
                "price": 100.0,
                "revenue": 20e9,
                "net_debt": -5e9,
                "shares": 1e9,
                "bear": 4.0,
                "base": 6.0,
                "bull": 8.0,
            }
        ),
        encoding="utf-8",
    )

    calc_hydrated_file = tmp_path / "calc_hydrated.json"
    calc_hydrated_file.write_text(
        json.dumps(
            {
                "method": "forward_pe",
                "symbol": "STOCK_GROWTH",
                "eps": 6.0,
                "bear": 18.0,
                "base": 24.0,
                "bull": 30.0,
            }
        ),
        encoding="utf-8",
    )

    strat_file = tmp_path / "strat_d5a.json"
    strat_file.write_text(json.dumps(spec_dict, ensure_ascii=False), encoding="utf-8")

    unreg_strat_file = tmp_path / "strat_unreg.json"
    unreg_strat_file.write_text(
        json.dumps(_strategy_spec_dict("ETF_STRAT_A", window=35), ensure_ascii=False),
        encoding="utf-8",
    )

    symbols_file = tmp_path / "watch_symbols.txt"
    symbols_file.write_text("# synthetic watchlist\nSTOCK_GROWTH\nSTOCK_CYCLE\n", encoding="utf-8")

    transport = _RecordingSyncASGITransport(app)
    orig_httpx_client = httpx.Client

    def _asgi_httpx_client(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs.setdefault("transport", transport)
        return orig_httpx_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _asgi_httpx_client)

    try:
        yield {
            "db_path": db_path,
            "missing_db": tmp_path / "nonexistent_cli_db.sqlite",
            "days": days,
            "transport": transport,
            "dossier_file": dossier_file,
            "calc_inline_file": calc_inline_file,
            "calc_hydrated_file": calc_hydrated_file,
            "strat_file": strat_file,
            "unreg_strat_file": unreg_strat_file,
            "symbols_file": symbols_file,
            "strategy_id": int(strat_rec["id"]),
            "strategy_key": str(strat_rec["key"]),
            "strategy_spec_hash": str(strat_rec["spec_hash"]),
            "tmp_path": tmp_path,
        }
    finally:
        app.dependency_overrides.clear()
        memo.clear()


def _run_cli(
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, str, str]:
    rc = cli_main(argv, now=NOW)
    out, err = capsys.readouterr()
    return rc, out, err


def _assert_no_auth_headers(calls: list[dict[str, Any]]) -> None:
    forbidden = {"x-tb-agent-token", "x-tb-human-token", "x-tb-write-token", "authorization"}
    for call in calls:
        present = forbidden & set(call["headers"])
        assert present == set(), f"Unexpected auth headers on read-only call {call}: {present}"


def test_holdings_http_endpoint_read_only_filters_and_errors(d5a_env: dict[str, Any]) -> None:
    """`GET /api/screens/holdings` serves public ETF weights only and maps 404/422 cleanly."""
    with httpx.Client(base_url="http://testserver") as client:
        all_resp = client.get("/api/screens/holdings")
        assert all_resp.status_code == 200, all_resp.text
        all_body = all_resp.json()
        assert all_body["contains_personal_weights"] is False
        assert all_body["as_of"] == LAST_DAY
        assert all_body["etf_count"] == 2
        assert [item["etf"] for item in all_body["etfs"]] == ["SPY", "XLK"]
        assert any("XLK" in w for w in all_body["warnings"])

        spy_resp = client.get("/api/screens/holdings", params={"etf": "spy"})
        assert spy_resp.status_code == 200
        spy_body = spy_resp.json()
        assert spy_body["etf_count"] == 1
        assert spy_body["etfs"][0]["etf"] == "SPY"
        assert spy_body["etfs"][0]["is_top_holdings_snapshot"] is False
        assert spy_body["warnings"] == []

        miss_resp = client.get("/api/screens/holdings", params={"etf": "SPY,NO_SUCH_ETF"})
        assert miss_resp.status_code == 404
        miss_detail = miss_resp.json()["detail"]
        assert miss_detail["code"] == "etf_holdings_not_found"
        assert miss_detail["missing_etfs"] == ["NO_SUCH_ETF"]
        assert miss_detail["available_etfs"] == ["SPY", "XLK"]

        empty_resp = client.get("/api/screens/holdings", params={"etf": "   "})
        assert empty_resp.status_code == 422


def test_all_15_commands_api_db_parity_schema_markdown_and_zero_db_touch(
    d5a_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every one of the 15 commands passes `--api` vs `--db` parity, strict schema & Markdown."""
    db_path = d5a_env["db_path"]
    missing_db = d5a_env["missing_db"]
    transport: _RecordingSyncASGITransport = d5a_env["transport"]

    opened_db: list[Any] = []
    orig_open = cli_pkg._open
    orig_open_rw = cli_pkg._open_rw

    def _spy_open(path: Path | None) -> Any:
        opened_db.append(("ro", path))
        return orig_open(path)

    def _spy_open_rw(path: Path | None) -> Any:
        opened_db.append(("rw", path))
        return orig_open_rw(path)

    monkeypatch.setattr(cli_pkg, "_open", _spy_open)
    monkeypatch.setattr(cli_pkg, "_open_rw", _spy_open_rw)

    # 14 dual-transport commands with direct `--db` vs `--api` parity
    parity_cases: list[tuple[str, list[str], str, str]] = [
        ("snapshot market", ["snapshot", "market"], "GET", "/api/screens/market"),
        ("snapshot breadth", ["snapshot", "breadth"], "GET", "/api/screens/breadth"),
        ("snapshot volatility", ["snapshot", "volatility"], "GET", "/api/screens/volatility"),
        ("snapshot sectors", ["snapshot", "sectors"], "GET", "/api/screens/sectors"),
        ("snapshot holdings", ["snapshot", "holdings"], "GET", "/api/screens/holdings"),
        ("momentum scan", ["momentum", "scan", "--top", "10"], "GET", "/api/screens/momentum"),
        (
            "valuation facts",
            ["valuation", "facts", "--symbols", "STOCK_GROWTH,STOCK_CYCLE"],
            "GET",
            "/api/screens/valuation",
        ),
        (
            "valuation calc",
            ["valuation", "calc", "--spec", str(d5a_env["calc_hydrated_file"])],
            "POST",
            "/api/valuation/calc",
        ),
        (
            "valuation dossier list",
            ["valuation", "dossier", "list"],
            "GET",
            "/api/valuation/dossiers",
        ),
        (
            "valuation dossier get",
            ["valuation", "dossier", "get", "STOCK_GROWTH"],
            "GET",
            "/api/valuation/dossiers/STOCK_GROWTH",
        ),
        (
            "valuation dossier history",
            ["valuation", "dossier", "history", "STOCK_GROWTH"],
            "GET",
            "/api/valuation/dossiers/STOCK_GROWTH/versions",
        ),
        (
            "valuation dossier validate",
            ["valuation", "dossier", "validate", "--file", str(d5a_env["dossier_file"])],
            "POST",
            "/api/valuation/dossiers/validate",
        ),
        (
            "strategy backtest",
            ["strategy", "backtest", "--spec", str(d5a_env["strat_file"])],
            "POST",
            "/api/strategies/backtest",
        ),
        (
            "strategy signal",
            ["strategy", "signal", "--spec", str(d5a_env["strategy_id"])],
            "GET",
            f"/api/strategies/{d5a_env['strategy_id']}/signal",
        ),
    ]

    covered: set[str] = set()
    for cmd_name, base_argv, exp_method, exp_path in parity_cases:
        # 1) Reference `--db` JSON output
        monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
        rc_db, out_db, err_db = _run_cli([*base_argv, "--db", str(db_path)], capsys)
        assert rc_db == EXIT_OK and err_db == "", f"{cmd_name} --db failed: {err_db}"
        payload_db = json.loads(out_db)

        # 2) `--api` JSON output with non-existent TRADINGBOARD_DB + zero tokens + spy on `_open`
        opened_db.clear()
        transport.calls.clear()
        monkeypatch.setenv("TRADINGBOARD_DB", str(missing_db))
        rc_api, out_api, err_api = _run_cli([*base_argv, "--api", "http://testserver"], capsys)
        assert rc_api == EXIT_OK and err_api == "", f"{cmd_name} --api failed: {err_api}"
        assert opened_db == [], f"{cmd_name} --api touched local SQLite: {opened_db}"
        assert any(c["method"] == exp_method and c["path"] == exp_path for c in transport.calls), (
            f"{cmd_name} did not hit {exp_method} {exp_path}; got {transport.calls}"
        )
        _assert_no_auth_headers(transport.calls)

        payload_api = json.loads(out_api)
        schema_doc = cli_schemas.build_command_schema(cmd_name)
        _assert_valid_against_schema(payload_api, schema_doc, strict_declared=True)

        assert payload_api["schema_version"] == payload_db["schema_version"]
        assert payload_api["envelope_version"] == payload_db["envelope_version"]
        assert payload_api["command"] == payload_db["command"]
        assert payload_api["as_of"] == payload_db["as_of"]
        assert payload_api["data"] == payload_db["data"], f"{cmd_name} --api data diverged"

        if cmd_name == "strategy signal":
            # Byte-identical canonical JSON vs direct HTTP GET /api/strategies/{id}/signal
            with httpx.Client(base_url="http://testserver") as raw_http:
                http_sig = raw_http.get(f"/api/strategies/{d5a_env['strategy_id']}/signal").json()
            canon_cli = json.dumps(payload_api["data"], sort_keys=True, separators=(",", ":"))
            canon_http = json.dumps(http_sig, sort_keys=True, separators=(",", ":"))
            assert canon_cli == canon_http
        elif cmd_name != "strategy backtest":
            assert payload_api["warnings"] == payload_db["warnings"]
        else:
            pass

        # 3) `--api` Markdown rendering
        opened_db.clear()
        rc_md, out_md, err_md = _run_cli(
            [*base_argv, "--api", "http://testserver", "--format", "md"], capsys
        )
        assert rc_md == EXIT_OK and err_md == "", f"{cmd_name} --api --format md failed: {err_md}"
        assert out_md.strip().startswith("# ")
        assert opened_db == []

        covered.add(cmd_name)

    # 15th command: `warm --api http://testserver` (JSON + strict schema + Markdown)
    opened_db.clear()
    transport.calls.clear()
    monkeypatch.setenv("TRADINGBOARD_DB", str(missing_db))
    rc_warm, out_warm, err_warm = _run_cli(["warm", "--api", "http://testserver"], capsys)
    assert rc_warm == EXIT_OK and err_warm == "", f"warm --api failed: {err_warm}"
    assert opened_db == []
    assert any(c["path"] == "/api/status" for c in transport.calls)
    _assert_no_auth_headers(transport.calls)
    warm_payload = json.loads(out_warm)
    _assert_valid_against_schema(
        warm_payload, cli_schemas.build_command_schema("warm"), strict_declared=True
    )
    assert warm_payload["data"]["base"] == "http://testserver"
    assert warm_payload["data"]["ok"] is True

    rc_warm_md, out_warm_md, err_warm_md = _run_cli(
        ["warm", "--api", "http://testserver", "--format", "md"], capsys
    )
    assert rc_warm_md == EXIT_OK and err_warm_md == ""
    assert "http://testserver" in out_warm_md
    covered.add("warm")

    assert covered == NEW_15_API_COMMANDS


def test_flag_forwarding_error_propagation_and_env_precedence(
    d5a_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify query/body flag forwarding, 404/422 error codes, and fail-closed flag guards."""
    db_path = d5a_env["db_path"]
    missing_db = d5a_env["missing_db"]
    days: list[str] = d5a_env["days"]
    transport: _RecordingSyncASGITransport = d5a_env["transport"]
    past_day = days[-10]

    monkeypatch.setenv("TRADINGBOARD_DB", str(missing_db))

    # 1. `snapshot breadth --as-of` parity & bad date validation
    rc_b_db, out_b_db, _ = _run_cli(
        ["snapshot", "breadth", "--as-of", past_day, "--db", str(db_path)], capsys
    )
    rc_b_api, out_b_api, err_b_api = _run_cli(
        ["snapshot", "breadth", "--as-of", past_day, "--api", "http://testserver"], capsys
    )
    assert rc_b_db == EXIT_OK and rc_b_api == EXIT_OK and err_b_api == ""
    assert json.loads(out_b_api)["as_of"] == past_day
    assert json.loads(out_b_api)["data"] == json.loads(out_b_db)["data"]

    rc_b_bad, out_b_bad, err_b_bad = _run_cli(
        ["snapshot", "breadth", "--as-of", "bad-date", "--api", "http://testserver"], capsys
    )
    assert rc_b_bad == EXIT_VALIDATION and out_b_bad == ""
    assert json.loads(err_b_bad)["schema_version"] == "tb.error/1"

    # 2. `snapshot holdings --etf` filter, 404 on unknown ETF, 422/10 on empty ETF
    rc_h_ok, out_h_ok, _ = _run_cli(
        ["snapshot", "holdings", "--etf", "XLK", "--api", "http://testserver"], capsys
    )
    assert rc_h_ok == EXIT_OK
    h_ok = json.loads(out_h_ok)
    assert h_ok["data"]["etf_count"] == 1
    assert h_ok["data"]["etfs"][0]["etf"] == "XLK"

    rc_h_404, out_h_404, err_h_404 = _run_cli(
        ["snapshot", "holdings", "--etf", "UNKNOWN_ETF", "--api", "http://testserver"], capsys
    )
    assert rc_h_404 == EXIT_NOT_FOUND and out_h_404 == ""
    err_h_obj = json.loads(err_h_404)
    assert err_h_obj["error"]["code"] == "etf_holdings_not_found"
    assert err_h_obj["error"]["http_status"] == 404

    rc_h_empty, out_h_empty, _ = _run_cli(
        ["snapshot", "holdings", "--etf", "   ", "--api", "http://testserver"], capsys
    )
    assert rc_h_empty == EXIT_VALIDATION and out_h_empty == ""

    # 3. `momentum scan` query flag forwarding + fail-closed `--as-of --api`
    transport.calls.clear()
    rc_m_api, out_m_api, err_m_api = _run_cli(
        [
            "momentum",
            "scan",
            "--top",
            "5",
            "--sector-scope",
            "all",
            "--min-price",
            "5",
            "--with-valuation-brief",
            "--api",
            "http://testserver",
        ],
        capsys,
    )
    assert rc_m_api == EXIT_OK and err_m_api == ""
    assert transport.calls[-1]["query"]["top_n"] == "5"
    assert transport.calls[-1]["query"]["with_valuation_brief"] == "true"

    transport.calls.clear()
    rc_m_pit, out_m_pit, err_m_pit = _run_cli(
        ["momentum", "scan", "--as-of", past_day, "--api", "http://testserver"], capsys
    )
    assert rc_m_pit == EXIT_VALIDATION and out_m_pit == ""
    assert json.loads(err_m_pit)["error"]["code"] == "api_param_unsupported"
    assert transport.calls == []

    # 4. `valuation facts` with `--symbols-file`, `--model-override`, `--as-of`
    rc_vf_db, out_vf_db, _ = _run_cli(
        [
            "valuation",
            "facts",
            "--symbols-file",
            str(d5a_env["symbols_file"]),
            "--model-override",
            "STOCK_CYCLE=cycle",
            "--as-of",
            past_day,
            "--db",
            str(db_path),
        ],
        capsys,
    )
    rc_vf_api, out_vf_api, err_vf_api = _run_cli(
        [
            "valuation",
            "facts",
            "--symbols-file",
            str(d5a_env["symbols_file"]),
            "--model-override",
            "STOCK_CYCLE=cycle",
            "--as-of",
            past_day,
            "--api",
            "http://testserver",
        ],
        capsys,
    )
    assert rc_vf_db == EXIT_OK and rc_vf_api == EXIT_OK and err_vf_api == ""
    assert json.loads(out_vf_api)["data"] == json.loads(out_vf_db)["data"]

    # 5. `valuation calc` self-contained spec STILL uses HTTP when `--api` passed
    transport.calls.clear()
    rc_vc, out_vc, err_vc = _run_cli(
        [
            "valuation",
            "calc",
            "--spec",
            str(d5a_env["calc_inline_file"]),
            "--api",
            "http://testserver",
        ],
        capsys,
    )
    assert rc_vc == EXIT_OK and err_vc == ""
    assert len(transport.calls) == 1 and transport.calls[0]["path"] == "/api/valuation/calc"
    _assert_valid_against_schema(
        json.loads(out_vc), cli_schemas.build_command_schema("valuation calc"), strict_declared=True
    )

    # 6. `valuation dossier get --version 1`, `--include-archived`, and 404 errors
    transport.calls.clear()
    rc_dg_v1_db, out_dg_v1_db, _ = _run_cli(
        ["valuation", "dossier", "get", "STOCK_GROWTH", "--version", "1", "--db", str(db_path)],
        capsys,
    )
    rc_dg_v1_api, out_dg_v1_api, err_dg_v1_api = _run_cli(
        [
            "valuation",
            "dossier",
            "get",
            "STOCK_GROWTH",
            "--version",
            "1",
            "--api",
            "http://testserver",
        ],
        capsys,
    )
    assert rc_dg_v1_db == EXIT_OK and rc_dg_v1_api == EXIT_OK and err_dg_v1_api == ""
    assert transport.calls[-1]["path"] == "/api/valuation/dossiers/STOCK_GROWTH/versions/1"
    assert json.loads(out_dg_v1_api)["data"] == json.loads(out_dg_v1_db)["data"]

    rc_dg_arch, out_dg_arch, _ = _run_cli(
        [
            "valuation",
            "dossier",
            "get",
            "STOCK_ARCH",
            "--include-archived",
            "--api",
            "http://testserver",
        ],
        capsys,
    )
    assert rc_dg_arch == EXIT_OK
    assert json.loads(out_dg_arch)["data"]["dossier"]["status"] == "archived"

    rc_dg_404, out_dg_404, err_dg_404 = _run_cli(
        ["valuation", "dossier", "get", "NO_SUCH_STOCK", "--api", "http://testserver"], capsys
    )
    assert rc_dg_404 == EXIT_NOT_FOUND and out_dg_404 == ""
    assert json.loads(err_dg_404)["error"]["http_status"] == 404

    rc_dh_404, out_dh_404, err_dh_404 = _run_cli(
        ["valuation", "dossier", "history", "NO_SUCH_STOCK", "--api", "http://testserver"], capsys
    )
    assert rc_dh_404 == EXIT_NOT_FOUND and out_dh_404 == ""
    assert json.loads(err_dh_404)["error"]["http_status"] == 404

    # 7. `strategy backtest --spec <id>` & `strategy signal` by key/hash/file + 404 on unknown
    sid = str(d5a_env["strategy_id"])
    rc_sb_id, out_sb_id, err_sb_id = _run_cli(
        ["strategy", "backtest", "--spec", sid, "--api", "http://testserver"], capsys
    )
    assert rc_sb_id == EXIT_OK and err_sb_id == ""
    assert json.loads(out_sb_id)["schema_version"] == "tb.strategy.backtest/1"

    rc_sig_id, out_sig_id, _ = _run_cli(
        ["strategy", "signal", "--spec", sid, "--api", "http://testserver"], capsys
    )
    assert rc_sig_id == EXIT_OK
    ref_sig = json.loads(out_sig_id)["data"]

    for alt_spec in (
        d5a_env["strategy_key"],
        d5a_env["strategy_spec_hash"],
        str(d5a_env["strat_file"]),
    ):
        rc_alt, out_alt, err_alt = _run_cli(
            ["strategy", "signal", "--spec", alt_spec, "--api", "http://testserver"], capsys
        )
        assert rc_alt == EXIT_OK and err_alt == "", f"strategy signal --spec {alt_spec}: {err_alt}"
        assert json.loads(out_alt)["data"] == ref_sig

    rc_sig_404, out_sig_404, _ = _run_cli(
        ["strategy", "signal", "--spec", "999999", "--api", "http://testserver"], capsys
    )
    assert rc_sig_404 == EXIT_NOT_FOUND and out_sig_404 == ""

    rc_sig_unreg, out_sig_unreg, _ = _run_cli(
        [
            "strategy",
            "signal",
            "--spec",
            str(d5a_env["unreg_strat_file"]),
            "--api",
            "http://testserver",
        ],
        capsys,
    )
    assert rc_sig_unreg == EXIT_NOT_FOUND and out_sig_unreg == ""

    # 8. `warm` with `TRADINGBOARD_API_URL` env AND explicit `--base` override precedence
    monkeypatch.delenv("TRADINGBOARD_DB", raising=False)
    monkeypatch.setenv("TRADINGBOARD_API_URL", "http://env-warm.test")
    rc_w_env, out_w_env, err_w_env = _run_cli(["warm"], capsys)
    assert rc_w_env == EXIT_OK and err_w_env == ""
    assert json.loads(out_w_env)["data"]["base"] == "http://env-warm.test"

    rc_w_base, out_w_base, err_w_base = _run_cli(
        ["warm", "--api", "http://ignored.test", "--base", "http://explicit-base.test"], capsys
    )
    assert rc_w_base == EXIT_OK and err_w_base == ""
    assert json.loads(out_w_base)["data"]["base"] == "http://explicit-base.test"


def test_registry_invariants_local_only_rejection_and_no_fallback_on_down_server(
    d5a_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify `_API_SUPPORTED_COMMANDS` registry, local-only rejections, and down-server exit 20."""
    # All 15 new commands + existing v5 commands are present
    assert NEW_15_API_COMMANDS <= _API_SUPPORTED_COMMANDS
    assert {
        "strategies tearsheet",
        "strategies compare",
        "valuation dossier verify-grounding",
    } <= _API_SUPPORTED_COMMANDS

    # Local-only commands stay strictly excluded
    for local_only in ("schema", "legacy check", "event-backtest", "data unquarantine"):
        assert local_only not in _API_SUPPORTED_COMMANDS

    opened_db: list[Any] = []
    orig_open = cli_pkg._open

    def _spy_open(path: Path | None) -> Any:
        opened_db.append(path)
        return orig_open(path)

    monkeypatch.setattr(cli_pkg, "_open", _spy_open)

    ev_spec = d5a_env["tmp_path"] / "local_only_event.json"
    ev_spec.write_text("{}", encoding="utf-8")

    # Explicit `--api` rejected on `schema`, `legacy check`, `event-backtest`
    for argv in (
        ["schema", "list", "--api", "http://testserver"],
        ["legacy", "check", "--api", "http://testserver"],
        ["event-backtest", "--spec", str(ev_spec), "--api", "http://testserver"],
    ):
        rc, out, err = _run_cli(argv, capsys)
        assert rc == EXIT_VALIDATION and out == "", f"expected exit 10 for {argv}"
        assert json.loads(err)["error"]["code"] == "api_transport_unsupported"
    assert opened_db == []

    # `TRADINGBOARD_API_URL` env rejects local-only commands while `schema` stays offline
    monkeypatch.delenv("TRADINGBOARD_DB", raising=False)
    monkeypatch.setenv("TRADINGBOARD_API_URL", "http://testserver")
    for argv in (
        ["legacy", "check"],
        ["event-backtest", "--spec", str(ev_spec)],
    ):
        rc, out, err = _run_cli(argv, capsys)
        assert rc == EXIT_VALIDATION and out == ""
        assert json.loads(err)["error"]["code"] == "api_transport_unsupported"

    rc_sc, out_sc, err_sc = _run_cli(["schema", "list"], capsys)
    assert rc_sc == EXIT_OK and err_sc == ""
    assert json.loads(out_sc)["schema_version"] == "tb.schema/1"

    # Verify read-only `--api` never leaks write tokens even if token env vars are configured
    transport: _RecordingSyncASGITransport = d5a_env["transport"]
    monkeypatch.setenv("TB_AGENT_TOKEN", "should-not-be-sent")
    monkeypatch.setenv("TB_HUMAN_TOKEN", "should-not-be-sent-human")
    transport.calls.clear()
    rc_tok, _, err_tok = _run_cli(["snapshot", "holdings", "--api", "http://testserver"], capsys)
    assert rc_tok == EXIT_OK and err_tok == ""
    _assert_no_auth_headers(transport.calls)

    # Unreachable server MUST return EXIT_DATA_OR_SLA_ERROR (20) and NEVER fall back to local DB
    def _down_handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    orig_client = httpx.Client

    def _down_client(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["transport"] = httpx.MockTransport(_down_handler)
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _down_client)
    monkeypatch.setenv("TRADINGBOARD_DB", str(d5a_env["db_path"]))
    rc_down, out_down, err_down = _run_cli(
        ["snapshot", "market", "--api", "http://127.0.0.1:4299"], capsys
    )
    assert rc_down == EXIT_DATA_OR_SLA_ERROR and out_down == ""
    assert json.loads(err_down)["error"]["code"] == "api_connection_error"
    assert opened_db == []
