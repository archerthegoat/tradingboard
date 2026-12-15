"""Downstream read-only API & CLI contract snapshot tests (T1 / gate_infra).

Locks the read-only payload contract relied upon by external downstream consumers
(deterministic sentinels, public research feeds, and read-only observers):
- `GET /api/screens/market`
- `GET /api/screens/volatility`
- `GET /api/screens/breadth`
- `GET /api/screens/sectors`
- `GET /api/status`
- `tb snapshot market --format json`

Uses a 100% synthetic, offline disposable SQLite database containing only public market
benchmarks/indices/macro/sector ETFs (zero personal holdings, credentials, or local paths).
"""

from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, get_args

import pytest
from fastapi.testclient import TestClient

from app.cli import contracts as cli_contracts
from app.cli import main as cli_main
from app.cli import schemas as cli_schemas
from app.cli import warm as warm_cli
from app.cli.envelope import envelope as build_envelope
from app.data import fmp, longbridge, store
from app.db import connect
from app.deps import get_now
from app.domain import (
    breadth as breadth_domain,
)
from app.domain import (
    dossier as dossier_domain,
)
from app.domain import (
    events as events_domain,
)
from app.domain import (
    market as market_domain,
)
from app.domain import (
    momentum as momentum_domain,
)
from app.domain import (
    plumbing as plumbing_domain,
)
from app.domain import (
    positioning as positioning_domain,
)
from app.domain import (
    risk as risk_domain,
)
from app.domain import (
    rrg as rrg_domain,
)
from app.domain import (
    screener as screener_domain,
)
from app.domain import (
    sectors as sectors_domain,
)
from app.domain import (
    valuation as valuation_domain,
)
from app.domain import (
    volatility as volatility_domain,
)
from app.domain.bars import Bar
from app.main import app
from app.screens import breadth as breadth_screen_mod
from app.screens import market as market_screen_mod
from app.screens import memo

BACKEND_DIR = Path(__file__).resolve().parents[1]
CLI_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "cli_contracts"
CLI_PAYLOAD_FIXTURES_DIR = CLI_FIXTURES_DIR / "payloads"
NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)
SESSION_COUNT = 260


def _session_dates(n: int) -> list[str]:
    start = date(2025, 1, 1)
    return [(start + timedelta(days=i)).isoformat() for i in range(n)]


DAYS = _session_dates(SESSION_COUNT)
LAST_DAY = DAYS[-1]
PREV_DAY = DAYS[-2]


def _seed_bars(
    conn, symbol: str, kind: str, values: list[float], volume: float | None = 1_000_000.0
) -> None:
    store.upsert_instrument(conn, symbol, kind, None)
    bars = [
        Bar(d, v, v * 1.01, v * 0.99, v, volume)
        for d, v in zip(DAYS[-len(values) :], values, strict=True)
    ]
    store.upsert_bars(conn, symbol, bars, "synthetic", "2026-11-06T00:00:00+00:00")


def _seed_series(conn, key: str, values: list[float], source: str = "synthetic") -> None:
    points = list(zip(DAYS[-len(values) :], values, strict=True))
    store.upsert_series(conn, key, points, source, "2026-11-06T00:00:00+00:00")


@pytest.fixture
def contract_env(tmp_path: Path, monkeypatch) -> tuple[TestClient, Path]:
    db_path = tmp_path / "downstream-contract.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    memo.clear()

    conn = connect(db_path)
    try:
        # Public broad indices, volatility, credit, rates, and sector ETF benchmarks only.
        _seed_bars(conn, "SPX", "index", [100.0 + i for i in range(SESSION_COUNT)])
        _seed_bars(conn, "NDX", "index", [200.0 + 1.5 * i for i in range(SESSION_COUNT)])
        _seed_bars(conn, "RUT", "index", [50.0 + 0.2 * i for i in range(SESSION_COUNT)])
        _seed_bars(conn, "SPY", "etf", [100.0 + i for i in range(SESSION_COUNT)])
        _seed_bars(conn, "QQQ", "etf", [150.0 + 1.1 * i for i in range(SESSION_COUNT)])
        _seed_bars(conn, "IWM", "etf", [60.0 + 0.25 * i for i in range(SESSION_COUNT)])
        _seed_bars(conn, "RSP", "etf", [90.0 + 0.7 * i for i in range(SESSION_COUNT)])
        _seed_bars(conn, "VIX", "index", [15.0] * (SESSION_COUNT - 1) + [30.0], volume=None)
        _seed_bars(conn, "HYG", "etf", [80.0] * SESSION_COUNT)
        _seed_bars(conn, "IEF", "etf", [95.0] * SESSION_COUNT)
        _seed_bars(conn, "US10Y", "rate", [4.0] * (SESSION_COUNT - 1) + [4.25], volume=None)
        _seed_bars(conn, "US3M", "rate", [3.5] * SESSION_COUNT, volume=None)
        _seed_bars(conn, "XLK", "etf", [100.0] * (SESSION_COUNT - 5) + [110.0] * 5)
        _seed_bars(conn, "XLE", "etf", [100.0] * (SESSION_COUNT - 5) + [95.0] * 5)
        _seed_bars(conn, "XLY", "etf", [120.0 + 0.3 * i for i in range(SESSION_COUNT)])
        _seed_bars(conn, "XLP", "etf", [75.0 + 0.1 * i for i in range(SESSION_COUNT)])
        _seed_bars(conn, "XLU", "etf", [70.0 + 0.1 * i for i in range(SESSION_COUNT)])
        _seed_bars(conn, "SOXX", "etf", [180.0 + 0.8 * i for i in range(SESSION_COUNT)])
        _seed_bars(conn, "MTUM", "etf", [110.0 + 0.5 * i for i in range(SESSION_COUNT)])
        _seed_bars(conn, "USMV", "etf", [85.0 + 0.2 * i for i in range(SESSION_COUNT)])

        _seed_series(conn, "VIX3M", [20.0] * SESSION_COUNT, source="fred")
        _seed_series(conn, "HY_OAS", [3.25] * SESSION_COUNT, source="fred")
        _seed_series(conn, "US2Y", [3.75] * SESSION_COUNT, source="fred")
        _seed_series(conn, "CBOE_VIX9D", [14.5] * (SESSION_COUNT - 1) + [28.0], source="cboe")
        _seed_series(conn, "CBOE_VIX", [15.0] * (SESSION_COUNT - 1) + [30.0], source="cboe")
        _seed_series(conn, "CBOE_VIX3M", [20.0] * SESSION_COUNT, source="cboe")
        _seed_series(conn, "CBOE_VIX6M", [22.0] * SESSION_COUNT, source="cboe")
        _seed_series(conn, "CBOE_VXN", [19.0] * SESSION_COUNT, source="cboe")
        _seed_series(conn, "CBOE_SKEW", [135.0] * SESSION_COUNT, source="cboe")

        store.upsert_flow(
            conn,
            "SPY",
            longbridge.Flow(LAST_DAY, 500.0, 200.0, 100.0, 80.0, 50.0, 40.0),
            "2026-11-06T00:00:00+00:00",
        )
        store.upsert_flow(
            conn,
            "XLK",
            longbridge.Flow(LAST_DAY, 300.0, 100.0, 50.0, 40.0, 20.0, 10.0),
            "2026-11-06T00:00:00+00:00",
        )
        conn.commit()
    finally:
        conn.close()

    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as client:
        yield client, db_path
    app.dependency_overrides.clear()
    memo.clear()


def test_market_screen_downstream_contract(contract_env):
    client, _ = contract_env
    res = client.get("/api/screens/market")
    assert res.status_code == 200
    body = res.json()

    assert {
        "as_of",
        "risk_version",
        "today",
        "summary",
        "event_prompts",
        "groups",
        "sectors",
        "charts",
        "positioning",
    } <= set(body)
    assert body["as_of"] == LAST_DAY

    env = body["today"]["environment"]
    assert {"conclusion", "level", "stance", "sentiment", "appetite", "concentration"} <= set(env)
    assert "cash_floor" not in env
    assert "tiers_version" not in env
    assert "sentence" not in env

    summary = body["summary"]
    assert {"conclusion", "previous_conclusion", "channels", "previous_date", "changes"} <= set(
        summary
    )
    assert summary["previous_date"] == PREV_DAY
    assert {"key", "name", "level", "note", "since", "duration_days"} <= set(summary["conclusion"])
    assert {"episode_stats_21", "episode_stats_63"} <= set(summary)
    assert [c["key"] for c in summary["channels"]] == ["trend", "volatility", "credit"]
    for ch in summary["channels"]:
        assert {"key", "title", "state", "readings"} <= set(ch)

    assert [g["key"] for g in body["groups"]] == [
        "equity",
        "sentiment",
        "concentration",
        "liquidity",
        "risk",
        "rates",
        "commodities",
    ]
    required_card_keys = {
        "key",
        "label",
        "note",
        "risk_off",
        "unit",
        "value",
        "as_of",
        "change_mode",
        "cadence",
        "change_1d",
        "change_1w",
        "change_1m",
        "sparkline",
        "state",
        "state_since",
        "trend",
    }
    by_key: dict[str, dict] = {}
    for group in body["groups"]:
        assert {"key", "title", "cards"} <= set(group)
        for card in group["cards"]:
            assert required_card_keys <= set(card)
            assert {"label", "vs_ma50", "vs_ma200", "drawdown"} <= set(card["trend"])
            by_key[card["key"]] = card

    spx = by_key["SPX"]
    assert spx["change_mode"] == "pct"
    assert spx["as_of"] == LAST_DAY
    assert spx["value"] == pytest.approx(359.0)
    assert by_key["VIX_RATIO"]["change_mode"] == "diff"
    assert by_key["US10Y"]["change_mode"] == "diff"
    assert by_key["HY_OAS"]["change_mode"] == "diff"

    assert len(body["sectors"]) == 11
    for sec in body["sectors"]:
        assert {"symbol", "label", "change_1w", "change_1m"} <= set(sec)
    assert {"note", "rows"} <= set(body["positioning"])
    assert [r["symbol"] for r in body["positioning"]["rows"]] == ["ES", "NQ", "GC", "ZN", "DX"]


def test_volatility_screen_downstream_contract(contract_env):
    client, _ = contract_env
    res = client.get("/api/screens/volatility")
    assert res.status_code == 200
    body = res.json()

    assert {
        "as_of",
        "volatility_version",
        "iv_curve",
        "gex",
        "credit_liquidity",
        "etf_flow_proxy",
    } <= set(body)
    assert body["as_of"] == LAST_DAY

    iv = body["iv_curve"]
    assert {"regime", "regime_note", "points", "ratios", "history"} <= set(iv)
    assert [p["key"] for p in iv["points"]] == ["VIX9D", "VIX", "VIX3M", "VIX6M", "VXN", "SKEW"]
    for pt in iv["points"]:
        assert {
            "key",
            "label",
            "source",
            "as_of",
            "value",
            "change_1d",
            "change_1w",
            "change_1m",
            "pct_1y",
            "pct_5y",
            "obs_count",
        } <= set(pt)

    assert [r["key"] for r in iv["ratios"]] == ["VIX9D_VIX", "VIX_VIX3M", "VIX3M_VIX6M"]
    for ratio in iv["ratios"]:
        assert {
            "key",
            "label",
            "as_of",
            "ratio",
            "spread",
            "inverted",
            "pct_1y",
            "pct_5y",
            "obs_count",
        } <= set(ratio)

    gex = body["gex"]
    assert {"available", "value", "as_of", "note"} <= set(gex)
    assert gex["available"] is False
    assert gex["value"] is None

    credit_by_key = {c["key"]: c for c in body["credit_liquidity"]}
    assert {"HY_OAS", "HYG_IEF", "US10Y", "CURVE_10Y_2Y"} <= set(credit_by_key)
    for card in body["credit_liquidity"]:
        assert {
            "key",
            "label",
            "unit",
            "source",
            "cadence",
            "change_mode",
            "as_of",
            "value",
            "change_1d",
            "change_1w",
            "change_1m",
            "pct_1y",
        } <= set(card)
    assert credit_by_key["HY_OAS"]["change_mode"] == "diff"
    assert credit_by_key["HYG_IEF"]["change_mode"] == "pct"

    flow = body["etf_flow_proxy"]
    assert {"flow_kind", "label", "disclaimer", "connected", "rows"} <= set(flow)
    assert flow["flow_kind"] == "block_active_flow_proxy"
    assert flow["connected"] is True
    assert [r["symbol"] for r in flow["rows"]] == ["SPY", "QQQ", "IWM", "RSP", "HYG", "TLT"]
    for row in flow["rows"]:
        assert {
            "symbol",
            "label",
            "flow_kind",
            "as_of",
            "large_in",
            "large_out",
            "large_net",
            "large_net_5d",
            "total_net",
            "large_share_pct",
            "sessions",
        } <= set(row)


def test_breadth_screen_downstream_contract(contract_env):
    client, _ = contract_env
    res = client.get("/api/screens/breadth")
    assert res.status_code == 200
    body = res.json()

    assert {
        "as_of",
        "breadth_version",
        "survivor_bias_warning",
        "internal",
        "history",
        "indices",
        "divergence_ratios",
        "offense_defense",
    } <= set(body)
    assert body["as_of"] == LAST_DAY
    assert isinstance(body["survivor_bias_warning"], str) and body["survivor_bias_warning"]

    internal = body["internal"]
    assert {
        "as_of",
        "coverage",
        "above_ema20_pct",
        "above_ma50_pct",
        "above_ma200_pct",
        "new_high_52w",
        "new_low_52w",
        "net_new_high_52w",
        "eligible_ema20",
        "eligible_ma50",
        "eligible_ma200",
        "eligible_52w",
        "survivor_bias_warning",
    } <= set(internal)
    cov = internal["coverage"]
    assert {"total", "aligned", "coverage_pct", "gate_pct", "gate_passed", "gate_reason"} <= set(
        cov
    )
    assert cov["gate_pct"] == 95.0
    assert cov["gate_passed"] is False
    assert internal["above_ma50_pct"] is None

    assert [item["symbol"] for item in body["indices"]] == ["SPY", "QQQ", "IWM", "RSP"]
    for item in body["indices"]:
        assert {
            "symbol",
            "label",
            "as_of",
            "close",
            "change_1d",
            "change_1w",
            "change_1m",
            "vs_ma50",
            "vs_ma200",
        } <= set(item)

    assert [r["key"] for r in body["divergence_ratios"]] == ["RSP_SPY", "QQQ_SPY", "RUT_NDX"]
    assert [r["key"] for r in body["offense_defense"]] == ["XLY_XLP", "XLK_XLU", "SOXX_SPY"]
    for ratio in [*body["divergence_ratios"], *body["offense_defense"]]:
        assert {
            "key",
            "label",
            "group",
            "as_of",
            "value",
            "change_1d",
            "change_1w",
            "change_1m",
            "above_ma50",
            "pct_1y",
            "sparkline",
        } <= set(ratio)


def test_sectors_screen_downstream_contract(contract_env):
    client, _ = contract_env
    res = client.get("/api/screens/sectors")
    assert res.status_code == 200
    body = res.json()

    assert {"as_of", "rrg_version", "flows_connected", "summary", "groups", "trails"} <= set(body)
    assert body["as_of"] == LAST_DAY
    assert body["flows_connected"] is True

    assert [c["key"] for c in body["summary"]] == ["OFF_DEF", "MTUM_USMV"]
    for card in body["summary"]:
        assert {"key", "label", "note", "change_1w", "above_ma50", "sparkline"} <= set(card)

    assert [g["key"] for g in body["groups"]] == ["xl", "themes", "styles"]
    required_row_keys = {
        "symbol",
        "label",
        "rel_1d",
        "rel_1w",
        "rel_1m",
        "rel_3m",
        "rel_6m",
        "trend",
        "drawdown",
        "rvol_1d",
        "rvol_5d",
        "large_net",
        "large_net_5d",
        "flow_date",
        "quadrant",
        "as_of",
        "gap",
    }
    for group in body["groups"]:
        assert {"key", "title", "computed", "rows"} <= set(group)
        for row in group["rows"]:
            assert required_row_keys <= set(row)


def test_status_endpoint_downstream_contract(contract_env):
    client, _ = contract_env
    res = client.get("/api/status")
    assert res.status_code == 200
    body = res.json()

    assert {
        "generation",
        "as_of",
        "generated_at",
        "cache_entries",
        "cache_bytes",
        "freshness",
    } <= set(body)
    assert isinstance(body["generation"], int)
    assert body["as_of"] == LAST_DAY
    assert body["generated_at"] == "2026-11-06T15:00:00+00:00"

    freshness = body["freshness"]
    assert {
        "expected_session",
        "groups",
        "stale",
        "stale_total",
        "stale_truncated",
    } <= set(freshness)
    assert [g["key"] for g in freshness["groups"]] == [
        "bars",
        "macro",
        "iv",
        "positioning",
        "fundamentals",
    ]
    for grp in freshness["groups"]:
        assert {"key", "label", "fresh", "total", "state", "has_quarantined"} <= set(grp)
    for item in freshness["stale"]:
        assert {
            "key",
            "group",
            "as_of",
            "lag_sessions",
            "sla_sessions",
            "state",
            "source",
            "last_error",
        } <= set(item)


def test_cli_snapshot_market_json_downstream_contract(contract_env, capsys):
    client, db_path = contract_env
    http_market = client.get("/api/screens/market").json()

    code = cli_main(["snapshot", "market", "--format", "json", "--db", str(db_path)], now=NOW)
    out, err = capsys.readouterr()
    assert (code, err) == (0, "")
    payload = json.loads(out)

    assert set(payload) == {
        "schema_version",
        "envelope_version",
        "stability",
        "command",
        "as_of",
        "generated_at",
        "data",
        "warnings",
    }
    assert payload["schema_version"] == "tb.market/1"
    assert payload["envelope_version"] == "1.0"
    assert payload["stability"] == "stable"
    assert payload["command"] == "snapshot market"
    assert payload["as_of"] == LAST_DAY
    assert payload["generated_at"] == "2026-11-06T15:00:00+00:00"
    assert isinstance(payload["warnings"], list)

    data = payload["data"]
    assert {
        "risk_version",
        "environment",
        "summary",
        "event_prompts",
        "groups",
        "sectors",
        "positioning",
    } <= set(data)
    assert {k: v for k, v in data["environment"].items() if not k.endswith("_enum")} == http_market[
        "today"
    ]["environment"]
    assert data["environment"]["conclusion_enum"] == {"code": "vol_shock", "label": "情绪性波动"}
    assert data["environment"]["level_enum"] == {"code": "alert", "label": "警戒"}
    assert data["environment"]["stance_enum"] == {"code": "defensive", "label": "保持保守"}
    assert "cash_floor" not in data["environment"]
    assert data["summary"]["previous_date"] == PREV_DAY
    assert data["summary"]["previous_date"] == http_market["summary"]["previous_date"]

    groups_by_key = {g["key"]: g for g in data["groups"]}
    assert "equity" in groups_by_key
    spx = next(c for c in groups_by_key["equity"]["cards"] if c["key"] == "SPX")
    assert spx["change_mode"] == "pct"
    assert spx["as_of"] == LAST_DAY
    assert spx["value"] == pytest.approx(359.0)
    assert spx["state_enum"] == {"code": "normal", "label": "正常"}
    assert spx["trend"]["trend_enum"] == {"code": "uptrend", "label": "上升"}
    assert "sparkline" not in spx

    # Subprocess verification via installed `tb` entrypoint guarantees real CLI parity.
    tb_bin = Path(sys.executable).with_name("tb")
    assert tb_bin.is_file(), "run `uv sync` so the tb console script is installed"
    env = {**os.environ, "TRADINGBOARD_DB": str(db_path.with_name("unused.sqlite"))}
    proc = subprocess.run(
        [str(tb_bin), "snapshot", "market", "--format", "json", "--db", str(db_path)],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    proc_payload = json.loads(proc.stdout)
    assert set(proc_payload) == set(payload)
    assert proc_payload["schema_version"] == "tb.market/1"
    assert proc_payload["envelope_version"] == "1.0"
    assert proc_payload["stability"] == "stable"
    assert proc_payload["command"] == "snapshot market"
    assert proc_payload["as_of"] == LAST_DAY
    assert proc_payload["data"]["summary"]["previous_date"] == PREV_DAY
    _assert_valid_against_schema(proc_payload, cli_schemas.build_command_schema("snapshot market"))


def test_momentum_v5_screen_and_cli_downstream_contract(contract_env, monkeypatch):
    """Locks backward-compatible v4 fields AND additive v5 institutional screener / weekly_delta
    fields on both `GET /api/screens/momentum` and `tb momentum scan --format json`."""
    import app.screens.momentum as momentum_screen_mod

    client, db_path = contract_env
    synthetic_pool = ("STOCK_GROWTH", "STOCK_CYCLE", "STOCK_BIO_PRE")
    monkeypatch.setattr(momentum_screen_mod, "_spx_members", lambda: synthetic_pool)
    monkeypatch.setattr(momentum_screen_mod, "BASKET_MEMBERS", {})
    monkeypatch.setattr(
        momentum_screen_mod,
        "_spx_sectors",
        lambda: {
            "STOCK_GROWTH": "XLK",
            "STOCK_CYCLE": "XLE",
            "STOCK_BIO_PRE": "XLV",
        },
    )

    conn = connect(db_path)
    try:
        _seed_bars(
            conn,
            "STOCK_GROWTH",
            "stock",
            [100.0 * (1.003**i) for i in range(SESSION_COUNT)],
            volume=2_000_000.0,
        )
        _seed_bars(
            conn,
            "STOCK_CYCLE",
            "stock",
            [80.0 * (1.002**i) for i in range(SESSION_COUNT)],
            volume=2_000_000.0,
        )
        _seed_bars(
            conn,
            "STOCK_BIO_PRE",
            "stock",
            [60.0 * (1.001**i) for i in range(SESSION_COUNT)],
            volume=2_000_000.0,
        )
        conn.commit()
    finally:
        conn.close()
    memo.clear()

    res = client.get("/api/screens/momentum")
    assert res.status_code == 200
    body = res.json()

    # Legacy v4 contract fields MUST remain intact.
    assert {
        "version",
        "screener_version",
        "as_of",
        "sector_scope",
        "only_pullback",
        "sector",
        "params",
        "strong_xl",
        "strong_themes",
        "featured_picks",
        "streak_window_days",
        "sector_options",
        "coverage",
        "weekly_delta",
        "earnings_coverage",
        "warnings",
        "candidates",
    } <= set(body)
    assert body["version"] == "v4"
    assert body["screener_version"] == "v5"
    assert body["as_of"] == LAST_DAY

    # v5 additive coverage & fail-closed disclosure fields.
    assert {
        "universe_count",
        "evaluated_count",
        "excluded_by_market_cap",
        "excluded_by_vol_or_gap",
        "excluded_by_fundamental",
        "excluded_by_missing_data",
        "excluded_by_sector_or_subindustry",
        "excluded_by_sector_cap",
        "survivorship_bias_disclosed",
    } <= set(body["coverage"])
    assert body["coverage"]["survivorship_bias_disclosed"] is True

    # v5 additive params fields.
    assert {
        "min_adr20_pct",
        "min_market_cap",
        "max_ann_vol",
        "max_single_day_gap_pct",
        "max_atr_pct",
        "min_ttm_revenue",
        "require_positive_ocf",
        "exclude_sectors",
        "exclude_subindustries",
        "per_sector_cap",
        "delta_lookback_sessions",
        "with_valuation_brief",
    } <= set(body["params"])

    # v5 weekly_delta contract.
    wd = body["weekly_delta"]
    assert {
        "lookback_sessions",
        "as_of",
        "prior_as_of",
        "effective_top_n",
        "insufficient_history",
        "new_weekly_entrants",
        "sustained_leaders",
        "pullback_ready",
        "dropped_from_top",
    } <= set(wd)
    assert wd["lookback_sessions"] == 5
    assert wd["insufficient_history"] is False

    assert len(body["candidates"]) == 3
    for cand in body["candidates"]:
        assert {
            "symbol",
            "rank",
            "final_rank",
            "score",
            "adr20_pct",
            "atr14_pct",
            "ann_vol_63d",
            "max_single_day_gap_126d",
            "market_cap",
            "mcap_source",
            "ttm_revenue",
            "ttm_ocf",
            "subindustry",
            "weekly_status",
            "prior_rank",
            "valuation_brief",
        } <= set(cand)

    # Subprocess CLI contract parity for `tb momentum scan --format json`.
    tb_bin = Path(sys.executable).with_name("tb")
    assert tb_bin.is_file()
    env = {**os.environ, "TRADINGBOARD_DB": str(db_path.with_name("unused.sqlite"))}
    proc = subprocess.run(
        [str(tb_bin), "momentum", "scan", "--format", "json", "--db", str(db_path)],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    cli_payload = json.loads(proc.stdout)
    assert cli_payload["schema_version"] == "tb.momentum.scan/1"
    assert cli_payload["envelope_version"] == "1.0"
    assert cli_payload["stability"] == "experimental"
    assert cli_payload["command"] == "momentum scan"
    assert cli_payload["data"]["version"] == "v4"
    assert cli_payload["data"]["screener_version"] == "v5"
    assert "weekly_delta" in cli_payload["data"]
    assert cli_payload["data"]["coverage"]["survivorship_bias_disclosed"] is True
    _assert_valid_against_schema(cli_payload, cli_schemas.build_command_schema("momentum scan"))


# ---------------------------------------------------------------------------
# Draft 2020-12 JSON Schema validator helper (stdlib only, zero third-party deps)
# ---------------------------------------------------------------------------


def _json_type_matches(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    elif expected == "boolean":
        return isinstance(value, bool)
    elif expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    elif expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    elif expected == "string":
        return isinstance(value, str)
    elif expected == "array":
        return isinstance(value, list)
    elif expected == "object":
        return isinstance(value, dict)
    else:
        raise AssertionError(f"Unsupported schema type: {expected!r}")


def _resolve_ref(ref: str, root: dict[str, Any]) -> dict[str, Any]:
    assert ref.startswith("#/"), f"Only local JSON pointers supported, got {ref!r}"
    node: Any = root
    for token in ref[2:].split("/"):
        node = node[token]
    assert isinstance(node, dict)
    return node


def _validate_schema(
    instance: Any,
    schema: dict[str, Any],
    root: dict[str, Any],
    *,
    path: str = "$",
    strict_declared: bool = True,
) -> list[str]:
    errors: list[str] = []
    if "$ref" in schema:
        target = _resolve_ref(schema["$ref"], root)
        errors.extend(
            _validate_schema(instance, target, root, path=path, strict_declared=strict_declared)
        )
    else:
        pass

    if "anyOf" in schema:
        branch_errors = [
            _validate_schema(instance, sub, root, path=path, strict_declared=strict_declared)
            for sub in schema["anyOf"]
        ]
        if not any(len(errs) == 0 for errs in branch_errors):
            errors.append(f"{path}: failed all anyOf branches ({branch_errors[0][:2]})")
        else:
            pass
    else:
        pass

    if "type" in schema:
        raw_types = schema["type"]
        allowed = [raw_types] if isinstance(raw_types, str) else list(raw_types)
        if not any(_json_type_matches(instance, t) for t in allowed):
            errors.append(f"{path}: expected type {allowed}, got {type(instance).__name__}")
            return errors
        else:
            pass
    else:
        pass

    if "const" in schema:
        const_val = schema["const"]
        if instance != const_val or type(instance) is not type(const_val):
            errors.append(f"{path}: expected const {const_val!r}, got {instance!r}")
        else:
            pass
    else:
        pass

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: value {instance!r} not in enum {schema['enum']!r}")
    else:
        pass

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < int(schema["minLength"]):
            errors.append(f"{path}: string length < {schema['minLength']}")
        else:
            pass
        if "pattern" in schema and re.search(schema["pattern"], instance) is None:
            errors.append(f"{path}: string {instance!r} does not match {schema['pattern']!r}")
        else:
            pass
        if schema.get("format") == "date-time":
            try:
                datetime.fromisoformat(instance)
            except ValueError as exc:
                errors.append(f"{path}: invalid date-time {instance!r}: {exc}")
        else:
            pass
    else:
        pass

    if isinstance(instance, dict):
        for req_key in schema.get("required", []):
            if req_key not in instance:
                errors.append(f"{path}: missing required key {req_key!r}")
            else:
                pass
        props = schema.get("properties")
        addl = schema.get("additionalProperties", True)
        if isinstance(props, dict):
            for key, val in instance.items():
                if key in props:
                    errors.extend(
                        _validate_schema(
                            val,
                            props[key],
                            root,
                            path=f"{path}.{key}",
                            strict_declared=strict_declared,
                        )
                    )
                elif addl is False:
                    errors.append(f"{path}: forbidden additional property {key!r}")
                elif isinstance(addl, dict):
                    errors.extend(
                        _validate_schema(
                            val,
                            addl,
                            root,
                            path=f"{path}.{key}",
                            strict_declared=strict_declared,
                        )
                    )
                elif strict_declared:
                    errors.append(f"{path}: undocumented producer property {key!r}")
                else:
                    pass
        elif isinstance(addl, dict):
            for key, val in instance.items():
                errors.extend(
                    _validate_schema(
                        val,
                        addl,
                        root,
                        path=f"{path}.{key}",
                        strict_declared=strict_declared,
                    )
                )
        else:
            pass
    else:
        pass

    if isinstance(instance, list) and "items" in schema:
        item_schema = schema["items"]
        for idx, elem in enumerate(instance):
            errors.extend(
                _validate_schema(
                    elem,
                    item_schema,
                    root,
                    path=f"{path}[{idx}]",
                    strict_declared=strict_declared,
                )
            )
    else:
        pass

    return errors


def _assert_valid_against_schema(
    instance: Any, schema: dict[str, Any], *, strict_declared: bool = True
) -> None:
    errs = _validate_schema(instance, schema, schema, strict_declared=strict_declared)
    assert errs == [], "JSON Schema validation failed:\n" + "\n".join(errs[:20])


def _sample_synthetic_dossier_payload() -> dict[str, Any]:
    as_of_dt = date.fromisoformat(LAST_DAY)
    review_by = (as_of_dt + timedelta(days=90)).isoformat()
    win_start = (as_of_dt + timedelta(days=15)).isoformat()
    win_end = (as_of_dt + timedelta(days=45)).isoformat()
    return {
        "schema_version": "dossier/1",
        "symbol": "STOCK_GROWTH",
        "title": "Synthetic Growth Research Dossier",
        "source_label": "synthetic-contract",
        "research_as_of": LAST_DAY,
        "review_by": review_by,
        "business_model": "growth",
        "thesis": {
            "summary": "Synthetic compounder thesis for offline CLI contract verification.",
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
                    "multiple": 22.0,
                    "driver_value": 6.5,
                    "driver_label": "FY1 EPS",
                    "narrative": "Base execution case",
                    "declared_target": 143.0,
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


def test_tb_schema_cli_offline_catalog_aliases_and_markdown(tmp_path: Path, monkeypatch, capsys):
    """`tb schema` must work 100% offline with zero DB file, support aliases/list/md."""
    missing_db = tmp_path / "never-created.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(missing_db))

    # 1. `tb schema list` and `tb schema --list` return identical `tb.schema/1` catalog envelopes.
    assert cli_main(["schema", "list"], now=NOW) == 0
    out_list, err_list = capsys.readouterr()
    assert err_list == ""
    catalog = json.loads(out_list)
    assert catalog["schema_version"] == "tb.schema/1"
    assert catalog["envelope_version"] == "1.0"
    assert catalog["stability"] == "stable"
    assert catalog["command"] == "schema"
    assert catalog["as_of"] is None
    assert not missing_db.exists()
    _assert_valid_against_schema(catalog, cli_schemas.build_command_schema("schema"))

    assert cli_main(["schema", "--list"], now=NOW) == 0
    out_flag, _ = capsys.readouterr()
    assert json.loads(out_flag) == catalog

    by_cmd = {item["command"]: item for item in catalog["data"]["commands"]}
    assert set(by_cmd) == set(cli_contracts.COMMANDS)
    assert by_cmd["momentum scan"]["stability"] == "experimental"
    assert by_cmd["momentum scan"]["stability_enum"] == {
        "code": "experimental",
        "label": "实验契约",
    }
    assert by_cmd["event-backtest"]["stability"] == "experimental"
    assert by_cmd["snapshot market"]["stability"] == "stable"
    assert by_cmd["snapshot market"]["stability_enum"] == {"code": "stable", "label": "稳定契约"}

    # 2. Aliases, multi-token names, quoted full names, and schema_version IDs resolve identically.
    alias_groups = (
        (
            ["schema", "market"],
            ["schema", "snapshot", "market"],
            ["schema", "snapshot market"],
            ["schema", "tb.market/1"],
        ),
        (
            ["schema", "dossier", "list"],
            ["schema", "valuation", "dossier", "list"],
            ["schema", "valuation dossier list"],
        ),
        (["schema", "momentum"], ["schema", "momentum", "scan"], ["schema", "tb.momentum.scan/1"]),
        (["schema", "events"], ["schema", "event-backtest"]),
        (["schema", "schema"], ["schema", "tb.schema/1"]),
    )
    for group in alias_groups:
        docs = []
        for argv in group:
            assert cli_main(argv, now=NOW) == 0
            raw, err = capsys.readouterr()
            assert err == ""
            doc = json.loads(raw)
            assert doc["$schema"] == "https://json-schema.org/draft/2020-12/schema"
            assert "CodedLabel" in doc["$defs"]
            docs.append(doc)
        for doc in docs[1:]:
            assert doc == docs[0]

    # 3. Markdown output works for both list and individual schema.
    assert cli_main(["schema", "list", "--format", "md"], now=NOW) == 0
    md_list = capsys.readouterr().out
    assert "tb.market/1" in md_list and "tb.momentum.scan/1" in md_list

    assert cli_main(["schema", "market", "--format", "md"], now=NOW) == 0
    md_market = capsys.readouterr().out
    assert "tb.market/1" in md_market and "data.environment.stance" in md_market

    # 4. Error handling: empty -> exit 2; conflicting -> exit 10; unknown -> exit 11.
    assert cli_main(["schema"], now=NOW) == 2
    _, err_empty = capsys.readouterr()
    assert "usage:" in err_empty

    assert cli_main(["schema", "--list", "market"], now=NOW) == 10
    _, err_both = capsys.readouterr()
    assert json.loads(err_both)["schema_version"] == "tb.error/1"

    assert cli_main(["schema", "does-not-exist"], now=NOW) == 11
    _, err_unknown = capsys.readouterr()
    assert json.loads(err_unknown)["schema_version"] == "tb.error/1"
    assert not missing_db.exists()


def test_stable_cli_schemas_match_committed_golden_fixtures(capsys):
    """Every `stable` command's `tb schema <cmd>` MUST match its golden fixture byte-for-byte."""
    stable_contracts = [c for c in cli_contracts.COMMAND_LIST if c.stability == "stable"]
    assert len(stable_contracts) == 14

    expected_files = {c.fixture_name for c in stable_contracts}
    actual_files = {p.name for p in CLI_FIXTURES_DIR.glob("*.schema.json")}
    assert actual_files == expected_files

    for contract in stable_contracts:
        assert contract.fixture_name is not None
        fixture_path = CLI_FIXTURES_DIR / contract.fixture_name
        assert fixture_path.is_file(), f"Missing golden schema fixture: {fixture_path}"
        assert cli_main(["schema", contract.command], now=NOW) == 0
        emitted_text, err = capsys.readouterr()
        assert err == ""
        golden_text = fixture_path.read_text(encoding="utf-8")
        assert emitted_text == golden_text, (
            f"Stable CLI schema drifted for `{contract.command}` ({contract.schema_version}). "
            "Additive changes require updating the golden fixture and CONTRACT_CHANGELOG.md; "
            "breaking changes require bumping the major version (/2)."
        )
        doc = json.loads(emitted_text)
        assert doc["x-schema-version"] == contract.schema_version
        assert doc["x-envelope-version"] == "1.0"
        assert doc["x-stability"] == "stable"
        assert doc["x-command"] == contract.command
        assert "CodedLabel" in doc["$defs"]


def test_tb_market_schema_marks_overview_verdict_and_forward_stats_experimental():
    """`tb.market/1` explicitly annotates soon-to-be-redesigned Overview fields as experimental."""
    doc = cli_schemas.build_command_schema("snapshot market")
    assert doc["x-stability"] == "stable"
    data_props = doc["properties"]["data"]["properties"]

    env_props = data_props["environment"]["properties"]
    assert env_props["stance"].get("x-stability") == "experimental"
    assert env_props["stance_enum"].get("x-stability") == "experimental"
    # Objective risk level / channel readings remain stable (no experimental tag).
    assert "x-stability" not in env_props["level"]
    assert "x-stability" not in env_props["level_enum"]

    summary_props = data_props["summary"]["properties"]
    for field_name in (
        "sample_21",
        "median_return_21",
        "median_drawdown_21",
        "sample_63",
        "median_return_63",
        "median_drawdown_63",
    ):
        assert summary_props[field_name].get("x-stability") == "experimental", field_name
    assert "x-stability" not in summary_props["channels"]


def test_all_domain_and_screen_enums_map_deterministically_without_fallback():
    """Every domain/screen status, quadrant, trend, regime, or model maps deterministically."""
    code_re = re.compile(r"^[a-z][a-z0-9_]*$")
    for reg_name, mapping in cli_contracts.ENUM_REGISTRIES.items():
        assert mapping, f"Empty enum registry: {reg_name}"
        assert cli_contracts.coded(reg_name, None) is None
        with pytest.raises(ValueError):
            cli_contracts.coded(reg_name, "__unmapped_sentinel__")
        for raw, (code, label) in mapping.items():
            assert code_re.fullmatch(code), f"Non-ASCII snake_case code {code!r} in {reg_name}"
            assert isinstance(label, str) and len(label) >= 1
            assert cli_contracts.coded(reg_name, raw) == {"code": code, "label": label}

    # Risk states, all 64 (trend, vol, credit) conclusions, and stances.
    for st in get_args(risk_domain.State):
        assert cli_contracts.coded("risk_state", st) is not None
    for t, v, c in itertools.product(get_args(risk_domain.State), repeat=3):
        concl = risk_domain.conclude(t, v, c)
        assert cli_contracts.coded("risk_conclusion", concl.key) == cli_contracts.coded(
            "risk_conclusion", concl.name
        )
        assert cli_contracts.coded("risk_state", concl.level) is not None
        stance = market_screen_mod.STANCE_BY_CONCLUSION.get(concl.key)
        if stance is None:
            assert cli_contracts.coded("market_stance", stance) is None
        else:
            assert cli_contracts.coded("market_stance", stance) is not None

    # Market sentiment, appetite, concentration, trend.
    for s1, s2 in itertools.product((*get_args(risk_domain.State), None), repeat=2):
        assert cli_contracts.coded("market_sentiment", market_screen_mod._sentiment(s1, s2))
    for credit in (*get_args(risk_domain.State), None):
        assert cli_contracts.coded("market_appetite", market_screen_mod._appetite(credit))
    for excess in (None, -5.0, 0.0, 5.0):
        assert cli_contracts.coded("market_concentration", market_screen_mod._concentration(excess))
    for tr in (*get_args(market_domain.Trend.__annotations__["label"]), "—"):
        assert cli_contracts.coded("market_trend", tr) is not None

    # Exhaustive Literal checks across all domain modules.
    literal_checks: tuple[tuple[str, tuple[Any, ...]], ...] = (
        ("episode_stats_status", get_args(risk_domain.EpisodeStatus)),
        ("rrg_quadrant", get_args(rrg_domain.Quadrant)),
        ("positioning_crowd", get_args(positioning_domain.Crowd)),
        ("funding_state", get_args(plumbing_domain.FundingState)),
        ("plumbing_percentile_status", get_args(plumbing_domain.PercentileStatus)),
        ("plumbing_freshness_status", get_args(plumbing_domain.FreshnessStatus)),
        ("leverage_sign_state", get_args(plumbing_domain.LeverageSignState)),
        ("iv_curve_regime", get_args(volatility_domain.CurveRegime)),
        ("ratio_group", get_args(breadth_domain.RatioGroup)),
        ("stretch_null_reason", get_args(sectors_domain.NullReason)),
        ("business_model", get_args(valuation_domain.BusinessModel)),
        ("earnings_status", get_args(valuation_domain.EarningsStatus)),
        ("revision_direction", get_args(valuation_domain.RevisionDirection)),
        ("margin_trend", get_args(valuation_domain.MarginTrend)),
        ("calc_method", get_args(valuation_domain.CalcMethod)),
        ("scenario_case", get_args(dossier_domain.ScenarioCase)),
        ("dossier_status", get_args(dossier_domain.DossierStatus)),
        ("dossier_freshness_state", get_args(dossier_domain.FreshnessState)),
        ("dossier_trigger_effect", get_args(dossier_domain.TriggerEffect)),
        ("dossier_trigger_state", get_args(dossier_domain.TriggerState)),
        ("dossier_peer_role", get_args(dossier_domain.PeerRole)),
        ("dossier_peer_metric_source", get_args(dossier_domain.PeerMetricSource)),
        ("dossier_evidence_kind", get_args(dossier_domain.EvidenceKind)),
        ("dossier_capital_structure", get_args(dossier_domain.CapitalStructureMode)),
        ("dossier_catalyst_skew", get_args(dossier_domain.CatalystSkew)),
        ("sector_scope", get_args(momentum_domain.SectorScope)),
        ("momentum_trend_state", get_args(momentum_domain.TrendState)),
        ("earnings_status", get_args(momentum_domain.EarningsStatus)),
        ("weekly_status", get_args(momentum_domain.WeeklyStatus)),
        ("drop_reason", get_args(screener_domain.DropReason)),
        ("event_prompt_status", get_args(events_domain.LiveStatus)),
        ("event_control_mode", get_args(events_domain.ControlMode)),
        ("event_gate_metric", get_args(events_domain.GateMetric)),
        ("event_gate_direction", get_args(events_domain.GateDirection)),
    )
    for reg_name, values in literal_checks:
        assert values, f"No Literal values found for {reg_name}"
        for val in values:
            assert cli_contracts.coded(reg_name, val) is not None


def test_all_16_tb_commands_conform_to_emitted_json_schemas_and_subprocess_parity(
    contract_env, tmp_path: Path, monkeypatch
):
    """Run all 16 `tb` commands via subprocess (plus `warm` via TestClient) and validate every
    output strictly against its own `tb schema <cmd>` Draft 2020-12 schema."""
    client, db_path = contract_env

    # Seed synthetic ETF holdings + valuation stock + published dossier + Dev-window ETF for
    # 18-command CLI schema & subprocess parity coverage.
    conn = connect(db_path)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        store.replace_holdings(
            conn,
            "ETF_BROAD",
            [
                fmp.Holding("STOCK_GROWTH", "Synth Growth", 60.0, LAST_DAY),
                fmp.Holding("STOCK_CYCLE", "Synth Cycle", 40.0, LAST_DAY),
            ],
            stamp,
        )
        _seed_bars(
            conn,
            "STOCK_GROWTH",
            "stock",
            [100.0 + 0.2 * i for i in range(SESSION_COUNT)],
            volume=2_000_000.0,
        )
        store.insert_watchlist(conn, "STOCK_GROWTH", "watch", False, stamp)

        # Synthetic pre-2022 weekday bars for read-only `tb strategy backtest` / `signal`.
        store.upsert_instrument(conn, "ETF_STRAT_SYNTH", "etf", "Synth Strategy ETF")
        strat_bars: list[Bar] = []
        cur_d = date(2020, 1, 2)
        px = 100.0
        for idx in range(700):
            while cur_d.weekday() >= 5:
                cur_d += timedelta(days=1)
            px = max(20.0, px * (1.0 + 0.0005 + (0.004 if (idx % 20) < 12 else -0.003)))
            strat_bars.append(
                Bar(
                    date=cur_d.isoformat(),
                    open=round(px * 0.998, 4),
                    high=round(px * 1.006, 4),
                    low=round(px * 0.992, 4),
                    close=round(px, 4),
                    volume=1_500_000.0,
                )
            )
            cur_d += timedelta(days=1)
        store.upsert_bars(conn, "ETF_STRAT_SYNTH", strat_bars, "synthetic", stamp)
        conn.commit()
    finally:
        conn.close()
    memo.clear()

    dossier_payload = _sample_synthetic_dossier_payload()
    put_res = client.put("/api/valuation/dossiers/STOCK_GROWTH", json=dossier_payload)
    assert put_res.status_code == 201, put_res.text

    dossier_file = tmp_path / "dossier.json"
    dossier_file.write_text(json.dumps(dossier_payload, ensure_ascii=False), encoding="utf-8")

    calc_file = tmp_path / "calc.json"
    calc_file.write_text(
        json.dumps(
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
        ),
        encoding="utf-8",
    )

    event_file = tmp_path / "event.json"
    event_file.write_text(
        json.dumps(
            {
                "key": "contract_vix_check",
                "name": "合成波动事件",
                "rationale": "验证事件回测 CLI 实验契约",
                "conditions": [{"kind": "value", "reading": "VIX", "op": "ge", "threshold": 20.0}],
                "gate": {
                    "metric": "return",
                    "direction": "better",
                    "primary_horizon": 63,
                    "min_samples": 100,
                    "min_spread_pp": 1.5,
                },
                "prompt_active": "波动读数处于高位区间",
                "prompt_inactive": "波动读数处于平稳区间",
                "invalidation_conditions": ["样本不足"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    strategy_file = tmp_path / "strategy.json"
    strategy_file.write_text(
        json.dumps(
            {
                "schema_version": "strategy/1",
                "name": "合成趋势示例策略",
                "description": "离线契约测试用合成策略",
                "category": "trend_following",
                "objective_enum": "risk_adjusted",
                "return_basis": "price_return_only",
                "universe": {"symbols": ["ETF_STRAT_SYNTH"]},
                "regime": {
                    "mode": "signal",
                    "signal": {
                        "type": "primitive",
                        "kind": "close_above_sma",
                        "symbol": "ETF_STRAT_SYNTH",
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
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    absent_legacy = tmp_path / "absent-legacy"

    tb_bin = str(Path(sys.executable).with_name("tb"))
    sub_env = {**os.environ, "TRADINGBOARD_DB": str(db_path.with_name("unused.sqlite"))}

    subprocess_cases: tuple[tuple[str, list[str]], ...] = (
        ("snapshot market", ["snapshot", "market", "--db", str(db_path)]),
        ("snapshot breadth", ["snapshot", "breadth", "--db", str(db_path)]),
        ("snapshot volatility", ["snapshot", "volatility", "--db", str(db_path)]),
        ("snapshot sectors", ["snapshot", "sectors", "--db", str(db_path)]),
        ("snapshot holdings", ["snapshot", "holdings", "--db", str(db_path)]),
        (
            "valuation facts",
            ["valuation", "facts", "--symbols", "STOCK_GROWTH", "--db", str(db_path)],
        ),
        ("valuation calc", ["valuation", "calc", "--spec", str(calc_file)]),
        ("valuation dossier list", ["valuation", "dossier", "list", "--db", str(db_path)]),
        (
            "valuation dossier get",
            ["valuation", "dossier", "get", "STOCK_GROWTH", "--db", str(db_path)],
        ),
        (
            "valuation dossier history",
            ["valuation", "dossier", "history", "STOCK_GROWTH", "--db", str(db_path)],
        ),
        (
            "valuation dossier validate",
            ["valuation", "dossier", "validate", "--file", str(dossier_file), "--db", str(db_path)],
        ),
        ("legacy check", ["legacy", "check", "--dir", str(absent_legacy)]),
        ("momentum scan", ["momentum", "scan", "--db", str(db_path)]),
        ("event-backtest", ["event-backtest", "--spec", str(event_file), "--db", str(db_path)]),
        (
            "strategy backtest",
            ["strategy", "backtest", "--spec", str(strategy_file), "--db", str(db_path)],
        ),
        (
            "strategy signal",
            ["strategy", "signal", "--spec", str(strategy_file), "--db", str(db_path)],
        ),
        ("data status", ["data", "status", "--db", str(db_path)]),
        ("data stale", ["data", "stale", "--db", str(db_path)]),
        ("ledger verify", ["ledger", "verify", "--db", str(db_path)]),
        ("schema", ["schema", "list"]),
    )

    validated_commands: set[str] = set()
    for cmd_name, argv in subprocess_cases:
        schema_proc = subprocess.run(
            [tb_bin, "schema", cmd_name],
            cwd=BACKEND_DIR,
            env=sub_env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert schema_proc.returncode == 0, f"tb schema {cmd_name} failed: {schema_proc.stderr}"
        schema_doc = json.loads(schema_proc.stdout)

        run_proc = subprocess.run(
            [tb_bin, *argv, "--format", "json"],
            cwd=BACKEND_DIR,
            env=sub_env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert run_proc.returncode == 0, f"tb {argv} failed: {run_proc.stderr}"
        payload = json.loads(run_proc.stdout)
        _assert_valid_against_schema(payload, schema_doc, strict_declared=True)
        validated_commands.add(cmd_name)

    # 16th command: `warm` validated via offline FastAPI TestClient transport (zero real network).
    import argparse

    ns = argparse.Namespace(base="http://testserver", timeout=30.0, format="json")
    as_of, warm_data, warm_warnings, all_ok = warm_cli.run_warm(ns, client=client)
    assert all_ok is True
    warm_payload = build_envelope("warm", as_of, warm_data, warm_warnings, NOW)
    _assert_valid_against_schema(
        warm_payload, cli_schemas.build_command_schema("warm"), strict_declared=True
    )
    validated_commands.add("warm")

    # v4 experimental control-plane, math, and Monte Carlo commands validated against their
    # own `tb schema <cmd>` Draft 2020-12 contracts on an isolated copy of the synthetic DB.
    import contextlib
    import io
    import shutil

    v4_db = tmp_path / "v4_contract_copy.sqlite"
    shutil.copy2(db_path, v4_db)
    v4_conn = connect(v4_db)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        for sym, drift, phase in (("TLT", -0.0001, 3), ("GLD", 0.0002, 5), ("XLK", 0.0004, 7)):
            if not store.has_bars(v4_conn, sym):
                _seed_bars(
                    v4_conn,
                    sym,
                    "etf",
                    [
                        100.0 * ((1.0 + drift + 0.002 * (((i + phase) % 7) - 3) / 3.0) ** 1)
                        for i in range(SESSION_COUNT)
                    ],
                    volume=2_000_000.0,
                )
            else:
                pass
        v4_conn.commit()
    finally:
        v4_conn.close()

    monkeypatch.setenv("TB_HUMAN_TOKEN", "contract-human-token")

    def _run_v4_cli(cmd_name: str, argv: list[str]) -> dict[str, Any]:
        buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err_buf):
            rc = cli_main([*argv, "--format", "json"], now=NOW)
        assert rc == 0, f"v4 CLI `{cmd_name}` ({argv}) failed rc={rc}: {err_buf.getvalue()}"
        payload = json.loads(buf.getvalue())
        schema_doc = cli_schemas.build_command_schema(cmd_name)
        _assert_valid_against_schema(payload, schema_doc, strict_declared=True)
        validated_commands.add(cmd_name)
        return payload

    ev_created = _run_v4_cli(
        "events create",
        ["events", "create", "--spec", str(event_file), "--db", str(v4_db)],
    )
    ev_id = int(ev_created["data"]["id"])
    st_created = _run_v4_cli(
        "strategies create",
        [
            "strategies",
            "create",
            "--key",
            "synth_v4_contract",
            "--spec",
            str(strategy_file),
            "--db",
            str(v4_db),
        ],
    )
    st_id = int(st_created["data"]["id"])

    sim_a = _run_v4_cli(
        "simulate run",
        [
            "simulate",
            "run",
            "--strategy",
            str(st_id),
            "--method",
            "block_bootstrap",
            "--n-paths",
            "128",
            "--horizon",
            "63",
            "--save",
            "--db",
            str(v4_db),
        ],
    )
    sim_b = _run_v4_cli(
        "simulate run",
        [
            "simulate",
            "run",
            "--strategy",
            str(st_id),
            "--method",
            "cbb",
            "--n-paths",
            "128",
            "--horizon",
            "63",
            "--save",
            "--db",
            str(v4_db),
        ],
    )
    run_a = int(sim_a["data"]["id"])
    run_b = int(sim_b["data"]["id"])

    v4_cases: tuple[tuple[str, list[str]], ...] = (
        ("math metrics", ["math", "metrics", "--symbol", "SPY", "--db", str(v4_db)]),
        (
            "math factors",
            ["math", "factors", "--symbol", "QQQ", "--factors", "SPY,TLT", "--db", str(v4_db)],
        ),
        ("math vol", ["math", "vol", "--symbol", "SPY", "--no-fit-mle", "--db", str(v4_db)]),
        ("math cov", ["math", "cov", "--symbols", "SPY,QQQ,TLT", "--db", str(v4_db)]),
        ("math pca", ["math", "pca", "--symbols", "SPY,QQQ,TLT", "--db", str(v4_db)]),
        (
            "math stationarity",
            ["math", "stationarity", "--symbol", "SPY", "--use-returns", "--db", str(v4_db)],
        ),
        (
            "math regime-matrix",
            ["math", "regime-matrix", "--strategy", str(st_id), "--db", str(v4_db)],
        ),
        ("math cross-asset", ["math", "cross-asset", "--window", "126", "--db", str(v4_db)]),
        ("simulate list", ["simulate", "list", "--strategy", str(st_id), "--db", str(v4_db)]),
        ("simulate get", ["simulate", "get", str(run_a), "--db", str(v4_db)]),
        ("simulate compare", ["simulate", "compare", str(run_a), str(run_b), "--db", str(v4_db)]),
        ("data refresh", ["data", "refresh", "--dry-run", "--db", str(v4_db)]),
        (
            "data sync-symbols",
            ["data", "sync-symbols", "STOCK_GROWTH", "--dry-run", "--db", str(v4_db)],
        ),
        ("data sync-spx", ["data", "sync-spx", "--dry-run", "--db", str(v4_db)]),
        ("data catchup", ["data", "catchup", "--dry-run", "--db", str(v4_db)]),
        ("data sync-weekly", ["data", "sync-weekly", "--dry-run", "--db", str(v4_db)]),
        (
            "data sync-fundamentals",
            ["data", "sync-fundamentals", "--dry-run", "--db", str(v4_db)],
        ),
        ("data sync-dividends", ["data", "sync-dividends", "--dry-run", "--db", str(v4_db)]),
        ("data sync-flows", ["data", "sync-flows", "--dry-run", "--db", str(v4_db)]),
        ("watchlist list", ["watchlist", "list", "--db", str(v4_db)]),
        ("watchlist add", ["watchlist", "add", "STOCK_NEW", "--dry-run", "--db", str(v4_db)]),
        ("watchlist star", ["watchlist", "star", "STOCK_GROWTH", "--dry-run", "--db", str(v4_db)]),
        (
            "watchlist remove",
            ["watchlist", "remove", "STOCK_GROWTH", "--dry-run", "--db", str(v4_db)],
        ),
        ("market sector", ["market", "sector", "XLK", "--db", str(v4_db)]),
        ("valuation history", ["valuation", "history", "STOCK_GROWTH", "--db", str(v4_db)]),
        (
            "valuation dossier put",
            [
                "valuation",
                "dossier",
                "put",
                "STOCK_GROWTH",
                "--file",
                str(dossier_file),
                "--dry-run",
                "--db",
                str(v4_db),
            ],
        ),
        (
            "valuation dossier archive",
            [
                "valuation",
                "dossier",
                "archive",
                "STOCK_GROWTH",
                "--dry-run",
                "--db",
                str(v4_db),
            ],
        ),
        ("events catalog", ["events", "catalog", "--db", str(v4_db)]),
        ("events list", ["events", "list", "--db", str(v4_db)]),
        ("events get", ["events", "get", str(ev_id), "--db", str(v4_db)]),
        ("events radar", ["events", "radar", "--db", str(v4_db)]),
        ("events timeline", ["events", "timeline", str(ev_id), "--db", str(v4_db)]),
        ("events backtest", ["events", "backtest", str(ev_id), "--dry-run", "--db", str(v4_db)]),
        (
            "events explore",
            [
                "events",
                "explore",
                "--family",
                "contract_fam",
                "--event",
                str(ev_id),
                "--dry-run",
                "--db",
                str(v4_db),
            ],
        ),
        (
            "events promote-check",
            [
                "events",
                "promote-check",
                "--family",
                "contract_fam",
                "--event",
                str(ev_id),
                "--confirm-oos-peek",
                "--expected-peeks-used",
                "0",
                "--dry-run",
                "--db",
                str(v4_db),
            ],
        ),
        (
            "events publish",
            [
                "events",
                "publish",
                str(ev_id),
                "--confirm-publish",
                "--dry-run",
                "--db",
                str(v4_db),
            ],
        ),
        ("events unpublish", ["events", "unpublish", str(ev_id), "--dry-run", "--db", str(v4_db)]),
        ("events archive", ["events", "archive", str(ev_id), "--dry-run", "--db", str(v4_db)]),
        ("events trials", ["events", "trials", "--db", str(v4_db)]),
        ("strategies list", ["strategies", "list", "--db", str(v4_db)]),
        ("strategies get", ["strategies", "get", str(st_id), "--db", str(v4_db)]),
        (
            "strategies backtest",
            ["strategies", "backtest", "--spec", str(st_id), "--db", str(v4_db)],
        ),
        (
            "strategies explore",
            ["strategies", "explore", "--strategy", str(st_id), "--dry-run", "--db", str(v4_db)],
        ),
        (
            "strategies promote-check",
            [
                "strategies",
                "promote-check",
                "--strategy",
                str(st_id),
                "--confirm-oos-peek",
                "--expected-peeks-used",
                "0",
                "--dry-run",
                "--db",
                str(v4_db),
            ],
        ),
        (
            "strategies promote",
            [
                "strategies",
                "promote",
                str(st_id),
                "--confirm-publish",
                "--dry-run",
                "--db",
                str(v4_db),
            ],
        ),
        (
            "strategies unpublish",
            ["strategies", "unpublish", str(st_id), "--dry-run", "--db", str(v4_db)],
        ),
        (
            "strategies archive",
            ["strategies", "archive", str(st_id), "--dry-run", "--db", str(v4_db)],
        ),
        (
            "strategies signal",
            ["strategies", "signal", "--strategy", str(st_id), "--db", str(v4_db)],
        ),
        ("strategies trials", ["strategies", "trials", "--db", str(v4_db)]),
    )
    for cmd_name, argv in v4_cases:
        _run_v4_cli(cmd_name, argv)

    assert validated_commands == set(cli_contracts.COMMANDS)


def test_core_stable_cli_payloads_match_committed_golden_fixtures(
    contract_env, tmp_path: Path, monkeypatch, capsys
):
    """Core `stable` CLI payloads on deterministic synthetic data lock byte-for-byte against
    committed golden payload fixtures (zero personal holdings or local paths)."""
    _, db_path = contract_env
    synthetic_constituents = ("STOCK_ALPHA", "STOCK_BETA")
    monkeypatch.setattr(market_screen_mod, "_spx_members", lambda: list(synthetic_constituents))
    monkeypatch.setattr(breadth_screen_mod, "_spx_constituents", lambda: synthetic_constituents)

    conn = connect(db_path)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        _seed_bars(
            conn,
            "STOCK_ALPHA",
            "stock",
            [50.0 + 0.3 * i for i in range(SESSION_COUNT)],
            volume=1_500_000.0,
        )
        _seed_bars(
            conn,
            "STOCK_BETA",
            "stock",
            [80.0 + 0.1 * i for i in range(SESSION_COUNT)],
            volume=1_200_000.0,
        )
        store.replace_holdings(
            conn,
            "ETF_BROAD",
            [
                fmp.Holding("STOCK_ALPHA", "Synth Alpha", 60.0, LAST_DAY),
                fmp.Holding("STOCK_BETA", "Synth Beta", 40.0, LAST_DAY),
            ],
            stamp,
        )
        conn.commit()
    finally:
        conn.close()
    memo.clear()

    calc_spec = tmp_path / "golden-calc.json"
    calc_spec.write_text(
        json.dumps(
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
        ),
        encoding="utf-8",
    )

    cases: tuple[tuple[str, str, list[str]], ...] = (
        (
            "snapshot market",
            "tb.market.v1.payload.json",
            ["snapshot", "market", "--db", str(db_path)],
        ),
        (
            "snapshot breadth",
            "tb.breadth.v1.payload.json",
            ["snapshot", "breadth", "--db", str(db_path)],
        ),
        (
            "snapshot volatility",
            "tb.volatility.v1.payload.json",
            ["snapshot", "volatility", "--db", str(db_path)],
        ),
        (
            "snapshot sectors",
            "tb.sectors.v1.payload.json",
            ["snapshot", "sectors", "--db", str(db_path)],
        ),
        (
            "snapshot holdings",
            "tb.holdings.v1.payload.json",
            ["snapshot", "holdings", "--db", str(db_path)],
        ),
        (
            "valuation calc",
            "tb.valuation.calc.v1.payload.json",
            ["valuation", "calc", "--spec", str(calc_spec)],
        ),
        ("schema", "tb.schema.v1.payload.json", ["schema", "list"]),
    )

    for cmd_name, fixture_name, argv in cases:
        assert cli_main(argv, now=NOW) == 0
        out, err = capsys.readouterr()
        assert err == ""
        parsed = json.loads(out)
        _assert_valid_against_schema(
            parsed, cli_schemas.build_command_schema(cmd_name), strict_declared=True
        )
        fixture_path = CLI_PAYLOAD_FIXTURES_DIR / fixture_name
        assert fixture_path.is_file(), f"Missing golden payload fixture: {fixture_path}"
        assert out == fixture_path.read_text(encoding="utf-8"), (
            f"Golden payload drifted for `{cmd_name}` ({fixture_name})"
        )
