"""Wave D4 tests: zero-LLM deterministic dossier anti-hallucination & PIT grounding gate.

Covers:
1. Pure-domain `verify_dossier_grounding` & `compute_live_facts_hash` (all 4 hard invariants).
2. Stateless `POST /api/valuation/dossiers/{symbol}/verify-grounding` (ReadConn, token auth, PIT).
3. Hard server-side `422` gate on `PUT /api/valuation/dossiers/{symbol}` (zero bad writes).
4. Dual-transport CLI `tb valuation dossier verify-grounding` (`--db` read-only & `--api` HTTP).
5. Authoritative `.agents/skills/tradingboard-operator/SKILL.md` v5 contract & privacy checks.

100% synthetic symbols (`STOCK_D4`, `PEER_D4`, `PEER_OUT`); zero network I/O.
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db, deps
from app.cli import _parser
from app.cli import dossier as dossier_cli
from app.cli import main as cli_main
from app.cli.errors import EXIT_AUTH_REQUIRED, EXIT_OK, EXIT_VALIDATION
from app.cli.transport import ApiClient, resolve_runtime
from app.data import store
from app.deps import get_conn, get_now, get_read_conn
from app.domain import dossier as d
from app.domain.bars import Bar
from app.main import app
from app.screens import memo

FIXED_NOW = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
REPO_ROOT = Path(__file__).resolve().parents[2]


def _base_facts(symbol: str = "STOCK_D4", **overrides: Any) -> d.LiveFactsSnapshot:
    defaults: dict[str, Any] = {
        "symbol": symbol,
        "as_of": "2026-11-20",
        "price": 150.0,
        "shares": 1_000_000_000.0,
        "net_debt": -4_000_000_000.0,
        "discount_rate_pct": 9.5,
        "eps_fy1": 6.50,
        "eps_fy2": 7.80,
        "revenue_fy1": 24_000_000_000.0,
        "revenue_fy2": 28_000_000_000.0,
        "estimates_source": "yahoo",
        "ttm_pe": 25.0,
        "forward_pe_fy1": 23.08,
        "forward_pe_fy2": 19.23,
        "pe_percentile_5y": 65.0,
        "ev_ntm_sales": 6.08,
        "ev_sales_ttm": 6.50,
        "ev_ebitda_ttm": 18.5,
        "pb_now": 7.5,
        "fcf_yield_pct": 3.8,
        "gross_margin_ttm_pct": 60.0,
        "revenue_yoy_pct": 16.0,
        "fcf_margin_pct": 24.0,
        "rule_of_40": 40.0,
        "sbc_to_fcf_pct": 12.0,
        "cash_runway_months": None,
        "eps_rev_30d_direction": "上修",
        "eps_rev_90d_direction": None,
        "ps_now": 6.8,
        "market_cap": 150_000_000_000.0,
        "eps_ttm": 6.0,
        "revenue_ttm": 22_000_000_000.0,
        "capex_to_revenue_pct": 5.0,
        "revenue_cagr_3y_pct": 14.5,
    }
    defaults.update(overrides)
    return d.LiveFactsSnapshot(**defaults)


def _grounded_payload(symbol: str = "STOCK_D4", **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": "dossier/1",
        "symbol": symbol,
        "title": "D4 Synthetic Grounded Valuation Dossier",
        "source_label": "trading-assistant",
        "research_as_of": "2026-11-20",
        "review_by": "2027-02-15",
        "business_model": "growth",
        "thesis": {
            "summary": "Durable software-defined platform compounding gross profit.",
            "pillars": [
                {
                    "id": "P1",
                    "title": "Gross margin durability",
                    "detail": "Sustained software mix keeps TTM gross margin near 60%.",
                    "evidence": ["E1"],
                },
                {
                    "id": "P2",
                    "title": "Cash generation",
                    "detail": "Consistent FCF margin supports compounding.",
                    "evidence": ["E2"],
                },
            ],
            "variant_perception": "Operating leverage beats consensus FY2 EPS by 5%.",
        },
        "runway": {
            "horizon_months": 12,
            "drivers": [
                {
                    "metric": "gross_margin_pct",
                    "label": "TTM Gross Margin",
                    "current": 60.0,
                    "target": 62.5,
                    "unit": "%",
                    "by": "FY2027",
                    "evidence": ["E2"],
                },
                {
                    "metric": "fcf_margin_pct",
                    "label": "TTM FCF Margin",
                    "current": 24.0,
                    "target": 26.0,
                    "unit": "%",
                    "by": "FY2027",
                    "evidence": ["E2"],
                },
            ],
            "catalysts": [
                {
                    "window_start": "2027-01-20",
                    "window_end": "2027-01-31",
                    "label": "Q4 Earnings Release",
                    "skew": "binary",
                    "links": ["base", "bull"],
                    "evidence": ["E1"],
                }
            ],
        },
        "peers": {
            "basis": "forward_pe",
            "rows": [
                {
                    "symbol": "PEER_D4",
                    "role": "direct",
                    "rationale": "Direct tracked peer in TradingBoard.",
                    "authored_metrics": {
                        "gross_margin_ttm_pct": {
                            "value": 64.0,
                            "as_of": "2026-11-20",
                            "evidence": "E2",
                        },
                        "ev_sales": {
                            "value": 5.0,
                            "as_of": "2026-11-20",
                            "evidence": "E2",
                        },
                    },
                },
                {
                    "symbol": "PEER_OUT",
                    "role": "adjacent",
                    "rationale": "External peer not tracked in TradingBoard.",
                    "authored_metrics": {
                        "ev_sales": {
                            "value": 8.5,
                            "as_of": "2026-11-20",
                            "evidence": "E1",
                        }
                    },
                },
            ],
        },
        "valuation": {
            "method": "forward_pe",
            "target_horizon": "2027-11-30",
            "capital_structure": "live",
            "pinned": None,
            "scenarios": {
                "bear": {
                    "probability": 0.25,
                    "multiple": 16.0,
                    "driver_value": 6.5,
                    "driver_label": "FY2 EPS",
                    "narrative": "Bear slowdown case.",
                },
                "base": {
                    "probability": 0.50,
                    "multiple": 22.0,
                    "driver_value": 7.8,
                    "driver_label": "FY2 EPS",
                    "narrative": "Base execution case.",
                },
                "bull": {
                    "probability": 0.25,
                    "multiple": 26.0,
                    "driver_value": 8.8,
                    "driver_label": "FY2 EPS",
                    "narrative": "Bull acceleration case.",
                },
            },
        },
        "triggers": [
            {
                "id": "T1",
                "effect": "invalidate",
                "check": {
                    "kind": "metric",
                    "metric": "gross_margin_ttm_pct",
                    "op": "lt",
                    "value": 54.0,
                },
                "label": "TTM 毛利率跌破 54%",
                "review_note": "复核核心护城河与定价能力",
            }
        ],
        "evidence": [
            {
                "id": "E1",
                "kind": "filing",
                "title": "Synthetic FY2026 10-K",
                "publisher": "SEC EDGAR",
                "as_of": "2026-10-30",
                "url": "https://www.sec.gov/edgar/d4-10k",
            },
            {
                "id": "E2",
                "kind": "dataset",
                "title": "TradingBoard live valuation snapshot",
                "publisher": "tradingboard",
                "as_of": "2026-11-20",
            },
        ],
        "limitations": ["Synthetic D4 grounding test fixture."],
    }
    base.update(overrides)
    return base


def _seed_bars(
    conn,
    symbol: str,
    kind: str,
    start: date,
    count: int,
    price: float,
) -> None:
    store.upsert_instrument(conn, symbol, kind, f"{symbol} Corp")
    bars: list[Bar] = []
    cur = start
    while len(bars) < count:
        if cur.weekday() < 5:
            ds = cur.isoformat()
            bars.append(Bar(ds, price, price * 1.01, price * 0.99, price, 2_000_000.0))
        else:
            pass
        cur += timedelta(days=1)
    store.upsert_bars(conn, symbol, bars, "synthetic", "2026-11-20T00:00:00Z")


def _seed_stock_fundamentals_8q(
    conn,
    symbol: str,
    *,
    gross_margin: float = 0.60,
    fcf_margin: float | None = 0.24,
    eps_q: float = 1.50,
) -> None:
    profile = {
        "symbol": symbol,
        "companyName": f"{symbol} Corp",
        "sector": "Technology",
        "industry": "Software",
        "currency": "USD",
        "beta": 1.1,
        "isAdr": False,
    }
    q_dates = [
        "2026-09-30",
        "2026-06-30",
        "2026-03-31",
        "2025-12-31",
        "2025-09-30",
        "2025-06-30",
        "2025-03-31",
        "2024-12-31",
    ]
    quarters = []
    for idx, qdate in enumerate(q_dates):
        # YoY growth = 1.16x across 4 quarters
        rev = 5_800_000_000.0 if idx < 4 else 5_000_000_000.0
        fcf_val = rev * fcf_margin if fcf_margin is not None else -rev * 0.05
        quarters.append(
            {
                "date": qdate,
                "filingDate": qdate,
                "period": f"Q{(idx % 4) + 1}",
                "revenue": rev,
                "grossProfit": rev * gross_margin,
                "netIncome": eps_q * 1_000_000_000.0,
                "epsDiluted": eps_q,
                "weightedAverageShsOutDil": 1_000_000_000.0,
                "ebitda": rev * 0.30,
                "operatingCashFlow": rev * 0.28,
                "freeCashFlow": fcf_val,
                "capitalExpenditure": -rev * 0.04,
                "stockBasedCompensation": rev * 0.03,
                "cashAndShortTermInvestments": 10_000_000_000.0,
                "totalDebt": 6_000_000_000.0,
                "totalStockholdersEquity": 20_000_000_000.0,
                "netReceivables": rev * 0.15,
            }
        )
    fetched = "2026-11-20T00:00:00Z"
    store.put_fundamental(conn, symbol, "profile", [profile], fetched)
    store.put_fundamental(conn, symbol, "income_quarter", quarters, fetched)
    store.put_fundamental(conn, symbol, "cashflow_quarter", quarters, fetched)
    store.put_fundamental(conn, symbol, "balance_quarter", quarters, fetched)


@pytest.fixture
def d4_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for var in (
        deps.AGENT_TOKEN_ENV,
        deps.HUMAN_TOKEN_ENV,
        deps.LEGACY_WRITE_TOKEN_ENV,
        "TRADINGBOARD_API_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    deps._reset_legacy_write_token_warning()

    db_file = tmp_path / "d4_grounding.sqlite"
    db.reset_init_cache()
    memo.clear()
    conn = db.connect(db_file)
    _seed_bars(conn, "SPY", "etf", date(2026, 9, 25), 40, 580.0)
    _seed_bars(conn, "US10Y", "rate", date(2026, 9, 25), 40, 4.2)
    # STOCK_D4: price=150, EPS TTM=6.0 -> TTM PE=25.0, GM=60.0%, FCF margin=24.0%, Rev YoY=16.0%
    _seed_bars(conn, "STOCK_D4", "stock", date(2026, 9, 25), 40, 150.0)
    _seed_stock_fundamentals_8q(conn, "STOCK_D4", gross_margin=0.60, fcf_margin=0.24, eps_q=1.50)
    # PEER_D4: price=120, EPS TTM=6.0 -> TTM PE=20.0, GM=64.0%, FCF margin=20.0%
    _seed_bars(conn, "PEER_D4", "stock", date(2026, 9, 25), 40, 120.0)
    _seed_stock_fundamentals_8q(conn, "PEER_D4", gross_margin=0.64, fcf_margin=0.20, eps_q=1.50)
    # STOCK_NULL_METRIC: bars only -> fundamental metrics are all None
    _seed_bars(conn, "STOCK_NULL_METRIC", "stock", date(2026, 9, 25), 40, 88.0)
    store.bump_generation(conn)
    conn.commit()
    conn.close()

    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))

    def _override_conn():
        c = db.connect(db_file, readonly=False)
        try:
            yield c
        finally:
            c.close()

    def _override_read_conn():
        c = db.connect(db_file, readonly=True)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[get_conn] = _override_conn
    app.dependency_overrides[get_read_conn] = _override_read_conn
    app.dependency_overrides[get_now] = lambda: FIXED_NOW
    try:
        yield TestClient(app), db_file
    finally:
        app.dependency_overrides.clear()
        memo.clear()
        db.reset_init_cache()


# ---------------------------------------------------------------------------
# 1. Pure-Domain Deterministic Grounding Verifier Tests (ZERO I/O)
# ---------------------------------------------------------------------------


def test_domain_verify_grounding_passes_and_binds_deterministic_tb_data_hash():
    live = _base_facts("STOCK_D4")
    peer_live = _base_facts("PEER_D4", price=120.0, ev_sales_ttm=5.0, gross_margin_ttm_pct=64.0)
    expected_hash = d.compute_live_facts_hash(live)
    assert expected_hash is not None and len(expected_hash) == 64
    assert d.compute_live_facts_hash(live) == expected_hash
    assert d.compute_live_facts_hash(None) is None

    # Without tb_data_hash: canonical_content_dict omits tb_data_hash for v1 SHA-256 invariance.
    raw = _grounded_payload("STOCK_D4")
    norm, canon, sha = d.validate_dossier(d.parse_content_dict(raw), live_facts=live)
    assert "tb_data_hash" not in canon
    assert len(sha) == 64

    res = d.verify_dossier_grounding(norm, live, peer_facts={"PEER_D4": peer_live})
    assert res.ok is True
    assert res.symbol == "STOCK_D4"
    assert res.research_as_of == "2026-11-20"
    assert res.tb_data_hash == expected_hash
    assert res.checked_metrics == 4  # 2 runway drivers + 2 PEER_D4 metrics (PEER_OUT untracked)
    assert res.violations == ()

    # With matching tb_data_hash: passes and persists tb_data_hash in canonical JSON.
    raw_bound = _grounded_payload("STOCK_D4", tb_data_hash=expected_hash)
    norm_bound, canon_bound, _ = d.validate_dossier(
        d.parse_content_dict(raw_bound), live_facts=live
    )
    assert expected_hash in canon_bound
    res_bound = d.verify_dossier_grounding(norm_bound, live, peer_facts={"PEER_D4": peer_live})
    assert res_bound.ok is True
    assert res_bound.tb_data_hash == expected_hash

    # Invalid tb_data_hash syntax rejected in validate_dossier.
    bad_hash_payload = _grounded_payload("STOCK_D4", tb_data_hash="not-a-sha256")
    with pytest.raises(ValueError, match="tb_data_hash"):
        d.validate_dossier(d.parse_content_dict(bad_hash_payload), live_facts=live)


def test_domain_pit_evidence_future_date_blocked():
    live = _base_facts("STOCK_D4")
    peer_live = _base_facts("PEER_D4", price=120.0, ev_sales_ttm=5.0, gross_margin_ttm_pct=64.0)

    # 1. Evidence dated 1 day after research_as_of -> hard PIT violation.
    raw = _grounded_payload("STOCK_D4")
    raw["evidence"][0]["as_of"] = "2026-11-21"
    content = d.parse_content_dict(raw)
    res = d.verify_dossier_grounding(content, live, peer_facts={"PEER_D4": peer_live})
    assert res.ok is False
    codes = {v.code for v in res.violations}
    assert "pit_evidence_future_date" in codes
    pit_v = next(v for v in res.violations if v.code == "pit_evidence_future_date")
    assert pit_v.field == "evidence[0].as_of"
    assert pit_v.claimed == "2026-11-21"
    assert pit_v.observed == "2026-11-20"

    # 2. Peer authored_metrics dated after research_as_of -> hard PIT violation.
    raw_peer_pit = _grounded_payload("STOCK_D4")
    raw_peer_pit["peers"]["rows"][0]["authored_metrics"]["ev_sales"]["as_of"] = "2026-12-01"
    res_peer = d.verify_dossier_grounding(
        d.parse_content_dict(raw_peer_pit), live, peer_facts={"PEER_D4": peer_live}
    )
    assert res_peer.ok is False
    assert any(
        v.code == "pit_evidence_future_date" and "authored_metrics[ev_sales].as_of" in v.field
        for v in res_peer.violations
    )

    # 3. Pinned capital structure dated after research_as_of -> hard PIT violation.
    raw_pin_pit = _grounded_payload("STOCK_D4")
    raw_pin_pit["valuation"]["pinned"] = {
        "net_debt": -4e9,
        "shares": 1e9,
        "as_of": "2026-11-25",
    }
    res_pin = d.verify_dossier_grounding(
        d.parse_content_dict(raw_pin_pit), live, peer_facts={"PEER_D4": peer_live}
    )
    assert res_pin.ok is False
    assert any(
        v.code == "pit_evidence_future_date" and v.field == "valuation.pinned.as_of"
        for v in res_pin.violations
    )


def test_domain_empty_evidence_and_pillar_missing_evidence_blocked():
    live = _base_facts("STOCK_D4")
    peer_live = _base_facts("PEER_D4", price=120.0, ev_sales_ttm=5.0, gross_margin_ttm_pct=64.0)

    # 1. Completely empty evidence array -> empty_evidence + pillar_missing_evidence.
    raw_empty = _grounded_payload("STOCK_D4")
    raw_empty["evidence"] = []
    for pillar in raw_empty["thesis"]["pillars"]:
        pillar["evidence"] = []
    res_empty = d.verify_dossier_grounding(
        d.parse_content_dict(raw_empty), live, peer_facts={"PEER_D4": peer_live}
    )
    assert res_empty.ok is False
    codes_empty = [v.code for v in res_empty.violations]
    assert "empty_evidence" in codes_empty
    assert codes_empty.count("pillar_missing_evidence") == 2

    # 2. Non-empty evidence, but one core pillar cites [] -> pillar_missing_evidence.
    raw_missing_p2 = _grounded_payload("STOCK_D4")
    raw_missing_p2["thesis"]["pillars"][1]["evidence"] = []
    res_p2 = d.verify_dossier_grounding(
        d.parse_content_dict(raw_missing_p2), live, peer_facts={"PEER_D4": peer_live}
    )
    assert res_p2.ok is False
    assert len(res_p2.violations) == 1
    assert res_p2.violations[0].code == "pillar_missing_evidence"
    assert res_p2.violations[0].field == "thesis.pillars[1].evidence"


def test_domain_null_fact_fabricated_detection_and_external_source_rule():
    # Live facts has fcf_margin_pct=None and revenue_yoy_pct=None; PEER_D4 has ev_sales_ttm=None.
    live = _base_facts("STOCK_D4", fcf_margin_pct=None, revenue_yoy_pct=None)
    peer_live = _base_facts("PEER_D4", price=120.0, ev_sales_ttm=None, gross_margin_ttm_pct=64.0)

    # 1. Null-to-zero fabrication (0.0) is ALWAYS rejected even when citing an SEC filing!
    raw_zero = _grounded_payload("STOCK_D4")
    raw_zero["runway"]["drivers"][1]["current"] = 0.0
    raw_zero["runway"]["drivers"][1]["evidence"] = ["E1"]  # SEC EDGAR filing
    raw_zero["peers"]["rows"][0]["authored_metrics"]["ev_sales"]["value"] = 0.0
    raw_zero["peers"]["rows"][0]["authored_metrics"]["ev_sales"]["evidence"] = "E1"
    res_zero = d.verify_dossier_grounding(
        d.parse_content_dict(raw_zero), live, peer_facts={"PEER_D4": peer_live}
    )
    assert res_zero.ok is False
    null_fields = {v.field for v in res_zero.violations if v.code == "null_fact_fabricated"}
    assert "runway.drivers[1].current" in null_fields
    assert "peers.rows[0].authored_metrics[ev_sales].value" in null_fields

    # 2. Non-zero claim for a TB null metric citing only TB dataset ("E2") -> null_fact_fabricated!
    raw_tb_cite = _grounded_payload("STOCK_D4")
    # drivers[1] (fcf_margin_pct=24.0) & peer ev_sales=5.0 both cite "E2" (tradingboard)
    res_tb = d.verify_dossier_grounding(
        d.parse_content_dict(raw_tb_cite), live, peer_facts={"PEER_D4": peer_live}
    )
    assert res_tb.ok is False
    tb_null_fields = {v.field for v in res_tb.violations if v.code == "null_fact_fabricated"}
    assert tb_null_fields == {
        "runway.drivers[1].current",
        "peers.rows[0].authored_metrics[ev_sales].value",
    }

    # 3. Non-zero claim for a TB null metric citing an explicit non-TB SEC filing ("E1") -> PASS!
    raw_ext = _grounded_payload("STOCK_D4")
    raw_ext["runway"]["drivers"][1]["evidence"] = ["E1"]
    raw_ext["peers"]["rows"][0]["authored_metrics"]["ev_sales"]["evidence"] = "E1"
    res_ext = d.verify_dossier_grounding(
        d.parse_content_dict(raw_ext), live, peer_facts={"PEER_D4": peer_live}
    )
    assert res_ext.ok is True
    assert res_ext.violations == ()


def test_domain_numeric_tolerance_all_aliases_and_data_hash_mismatch():
    live = _base_facts("STOCK_D4", gross_margin_ttm_pct=60.0, fcf_margin_pct=24.0, eps_fy1=6.50)
    peer_live = _base_facts(
        "PEER_D4",
        price=120.0,
        ttm_pe=20.0,
        pb_now=8.0,
        ps_now=5.0,
        ev_sales_ttm=5.5,
        fcf_yield_pct=4.0,
        gross_margin_ttm_pct=64.0,
        revenue_cagr_3y_pct=15.0,
    )

    # Within 5% tolerance: 60.0 * 1.05 = 63.0 passes; 20.0 * 0.95 = 19.0 passes.
    raw_edge_ok = _grounded_payload("STOCK_D4")
    raw_edge_ok["runway"]["drivers"][0]["current"] = 63.0
    raw_edge_ok["runway"]["drivers"].append(
        {
            "metric": "eps",
            "label": "FY1 EPS",
            "current": 6.60,
            "target": 8.0,
            "unit": "$",
            "by": "FY2027",
            "evidence": ["E2"],
        }
    )
    raw_edge_ok["peers"]["rows"][0]["authored_metrics"] = {
        "pe": {"value": 19.0, "as_of": "2026-11-20", "evidence": "E2"},
        "pb": {"value": 8.2, "as_of": "2026-11-20", "evidence": "E2"},
        "ps": {"value": 5.1, "as_of": "2026-11-20", "evidence": "E2"},
        "ev_sales": {"value": 5.6, "as_of": "2026-11-20", "evidence": "E2"},
        "fcf_yield": {"value": 4.1, "as_of": "2026-11-20", "evidence": "E2"},
        "revenue_cagr_3y": {"value": 15.5, "as_of": "2026-11-20", "evidence": "E2"},
    }
    res_ok = d.verify_dossier_grounding(
        d.parse_content_dict(raw_edge_ok), live, peer_facts={"PEER_D4": peer_live}
    )
    assert res_ok.ok is True
    assert res_ok.checked_metrics == 9

    # Beyond 5% tolerance on driver & peer + wrong tb_data_hash -> 3 distinct violations!
    raw_bad = _grounded_payload("STOCK_D4", tb_data_hash="a" * 64)
    raw_bad["runway"]["drivers"][0]["current"] = 72.0  # +20% off from 60.0
    raw_bad["peers"]["rows"][0]["authored_metrics"]["ev_sales"]["value"] = 8.0  # +45% off from 5.5
    res_bad = d.verify_dossier_grounding(
        d.parse_content_dict(raw_bad), live, peer_facts={"PEER_D4": peer_live}
    )
    assert res_bad.ok is False
    by_field = {v.field: v for v in res_bad.violations}
    assert by_field["runway.drivers[0].current"].code == "numeric_fact_mismatch"
    assert by_field["runway.drivers[0].current"].observed == 60.0
    assert (
        by_field["peers.rows[0].authored_metrics[ev_sales].value"].code == "numeric_fact_mismatch"
    )
    assert by_field["peers.rows[0].authored_metrics[ev_sales].value"].observed == 5.5
    assert by_field["tb_data_hash"].code == "data_hash_mismatch"
    assert by_field["tb_data_hash"].observed == d.compute_live_facts_hash(live)


# ---------------------------------------------------------------------------
# 2. HTTP Endpoint & Hard Server-Side PUT 422 Gate Tests
# ---------------------------------------------------------------------------


def test_http_verify_grounding_stateless_and_agent_token_auth(
    d4_env, monkeypatch: pytest.MonkeyPatch
):
    client, db_file = d4_env
    payload = _grounded_payload("STOCK_D4")

    # Configure dual tokens: TB_AGENT_TOKEN must be accepted on verify-grounding; missing -> 401.
    monkeypatch.setenv("TB_AGENT_TOKEN", "d4-agent-secret")
    monkeypatch.setenv("TB_HUMAN_TOKEN", "d4-human-secret")
    assert (
        client.post("/api/valuation/dossiers/STOCK_D4/verify-grounding", json=payload).status_code
        == 401
    )
    assert (
        client.post(
            "/api/valuation/dossiers/STOCK_D4/verify-grounding",
            json=payload,
            headers={"X-TB-Agent-Token": "wrong-secret"},
        ).status_code
        == 401
    )

    agent_hdr = {"X-TB-Agent-Token": "d4-agent-secret"}
    # Path/body symbol mismatch -> 409.
    assert (
        client.post(
            "/api/valuation/dossiers/OTHER_SYM/verify-grounding",
            json=payload,
            headers=agent_hdr,
        ).status_code
        == 409
    )

    # Stateless ReadConn guarantee: DB bytes and generation strictly untouched.
    sha_before = hashlib.sha256(db_file.read_bytes()).hexdigest()
    conn = db.connect(db_file, readonly=True)
    gen_before = store.read_generation(conn)
    conn.close()

    res_ok = client.post(
        "/api/valuation/dossiers/STOCK_D4/verify-grounding",
        json=payload,
        headers=agent_hdr,
    )
    assert res_ok.status_code == 200, res_ok.text
    body_ok = res_ok.json()
    assert body_ok["ok"] is True
    assert body_ok["symbol"] == "STOCK_D4"
    assert body_ok["research_as_of"] == "2026-11-20"
    assert isinstance(body_ok["tb_data_hash"], str) and len(body_ok["tb_data_hash"]) == 64
    assert body_ok["checked_metrics"] == 4
    assert body_ok["violations"] == []

    # Ungrounded draft returns HTTP 200 with ok=False and structured violations.
    bad = copy.deepcopy(payload)
    bad["evidence"][0]["as_of"] = "2026-11-29"
    bad["runway"]["drivers"][0]["current"] = 75.0
    res_bad = client.post(
        "/api/valuation/dossiers/STOCK_D4/verify-grounding",
        json=bad,
        headers=agent_hdr,
    )
    assert res_bad.status_code == 200
    body_bad = res_bad.json()
    assert body_bad["ok"] is False
    bad_codes = {v["code"] for v in body_bad["violations"]}
    assert bad_codes == {"pit_evidence_future_date", "numeric_fact_mismatch"}

    # Confirm zero DB writes or generation bumps.
    conn = db.connect(db_file, readonly=True)
    assert store.read_generation(conn) == gen_before
    assert store.list_latest_dossiers(conn, include_archived=True) == []
    conn.close()
    assert hashlib.sha256(db_file.read_bytes()).hexdigest() == sha_before


def test_http_put_dossier_hard_422_gate_blocks_all_4_violations_and_accepts_grounded(d4_env):
    client, db_file = d4_env
    conn = db.connect(db_file, readonly=True)
    gen_before = store.read_generation(conn)
    conn.close()

    # 1. Future evidence.as_of -> 422 pit_evidence_future_date
    p_pit = _grounded_payload("STOCK_D4")
    p_pit["evidence"][0]["as_of"] = "2026-11-25"
    r_pit = client.put("/api/valuation/dossiers/STOCK_D4", json=p_pit)
    assert r_pit.status_code == 422
    assert r_pit.json()["detail"]["code"] == "dossier_grounding_failed"
    assert any(
        v["code"] == "pit_evidence_future_date" for v in r_pit.json()["detail"]["violations"]
    )

    # 2. Empty evidence -> 422 empty_evidence + pillar_missing_evidence
    p_empty = _grounded_payload("STOCK_D4")
    p_empty["evidence"] = []
    for p in p_empty["thesis"]["pillars"]:
        p["evidence"] = []
    for drv in p_empty["runway"]["drivers"]:
        drv["evidence"] = []
    for cat in p_empty["runway"]["catalysts"]:
        cat["evidence"] = []
    for peer in p_empty["peers"]["rows"]:
        for am in peer["authored_metrics"].values():
            am["evidence"] = None
    r_empty = client.put("/api/valuation/dossiers/STOCK_D4", json=p_empty)
    assert r_empty.status_code == 422
    empty_codes = {v["code"] for v in r_empty.json()["detail"]["violations"]}
    assert {"empty_evidence", "pillar_missing_evidence"} <= empty_codes

    # 3. Null-to-zero fabrication on STOCK_NULL_METRIC (fundamentals=None) -> 422
    p_null = _grounded_payload("STOCK_NULL_METRIC")
    p_null["runway"]["drivers"][0]["current"] = 0.0
    p_null["runway"]["drivers"][0]["evidence"] = ["E1"]
    p_null["runway"]["drivers"][1]["evidence"] = ["E1"]
    r_null = client.put("/api/valuation/dossiers/STOCK_NULL_METRIC", json=p_null)
    assert r_null.status_code == 422
    assert any(v["code"] == "null_fact_fabricated" for v in r_null.json()["detail"]["violations"])

    # 4. Numeric driver mismatch (>5%) & peer mismatch (>5%) -> 422 numeric_fact_mismatch
    p_num = _grounded_payload("STOCK_D4")
    p_num["runway"]["drivers"][0]["current"] = 85.0
    p_num["peers"]["rows"][0]["authored_metrics"]["ev_sales"]["value"] = 9.5
    r_num = client.put("/api/valuation/dossiers/STOCK_D4", json=p_num)
    assert r_num.status_code == 422
    num_fields = {
        v["field"]
        for v in r_num.json()["detail"]["violations"]
        if v["code"] == "numeric_fact_mismatch"
    }
    assert num_fields == {
        "runway.drivers[0].current",
        "peers.rows[0].authored_metrics[ev_sales].value",
    }

    # 5. Mismatched tb_data_hash -> 422 data_hash_mismatch
    p_hash = _grounded_payload("STOCK_D4", tb_data_hash="0" * 64)
    r_hash = client.put("/api/valuation/dossiers/STOCK_D4", json=p_hash)
    assert r_hash.status_code == 422
    assert any(v["code"] == "data_hash_mismatch" for v in r_hash.json()["detail"]["violations"])

    # ZERO rejected dossiers entered SQLite and generation never moved!
    conn = db.connect(db_file, readonly=True)
    assert store.list_latest_dossiers(conn, include_archived=True) == []
    assert store.read_generation(conn) == gen_before
    conn.close()

    # 6. Fetch authoritative tb_data_hash from verify-grounding and PUT grounded dossier -> 201!
    auth_hash = client.post(
        "/api/valuation/dossiers/STOCK_D4/verify-grounding",
        json=_grounded_payload("STOCK_D4"),
    ).json()["tb_data_hash"]
    grounded = _grounded_payload("STOCK_D4", tb_data_hash=auth_hash)
    r_ok = client.put("/api/valuation/dossiers/STOCK_D4", json=grounded)
    assert r_ok.status_code == 201, r_ok.text
    assert r_ok.json()["dossier"]["tb_data_hash"] == auth_hash

    # Idempotent re-PUT -> 200 with exact same version and tb_data_hash.
    r_idem = client.put("/api/valuation/dossiers/STOCK_D4", json=grounded)
    assert r_idem.status_code == 200
    assert r_idem.json()["dossier"]["version"] == 1
    assert r_idem.json()["dossier"]["tb_data_hash"] == auth_hash


# ---------------------------------------------------------------------------
# 3. CLI `tb valuation dossier verify-grounding` (--db & --api Dual Transport)
# ---------------------------------------------------------------------------


def test_cli_verify_grounding_db_mode_json_md_and_readonly_invariance(
    d4_env, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    _, db_file = d4_env
    sha_before = hashlib.sha256(db_file.read_bytes()).hexdigest()

    good_file = tmp_path / "good_dossier.json"
    good_file.write_text(json.dumps(_grounded_payload("STOCK_D4")), encoding="utf-8")

    # 1. Grounded dossier -> exit 0 (JSON)
    rc_ok = cli_main(
        [
            "valuation",
            "dossier",
            "verify-grounding",
            "--file",
            str(good_file),
            "--db",
            str(db_file),
        ],
        now=FIXED_NOW,
    )
    out_ok, err_ok = capsys.readouterr()
    assert rc_ok == EXIT_OK and err_ok == ""
    env_ok = json.loads(out_ok)
    assert env_ok["schema_version"] == "tb.valuation.dossier.verify_grounding/1"
    assert env_ok["envelope_version"] == "1.1"
    assert env_ok["ok"] is True
    assert env_ok["data"]["ok"] is True
    assert len(env_ok["data"]["tb_data_hash"]) == 64
    assert env_ok["data"]["violations"] == []

    # 2. Grounded dossier -> exit 0 (Markdown)
    rc_md_ok = cli_main(
        [
            "valuation",
            "dossier",
            "verify-grounding",
            "--file",
            str(good_file),
            "--db",
            str(db_file),
            "--format",
            "md",
        ],
        now=FIXED_NOW,
    )
    out_md_ok, err_md_ok = capsys.readouterr()
    assert rc_md_ok == EXIT_OK and err_md_ok == ""
    assert "通过（PASS）" in out_md_ok

    # 3. Ungrounded dossier -> exit 10 with structured JSON & Markdown violations report
    bad_payload = _grounded_payload("STOCK_D4")
    bad_payload["evidence"][0]["as_of"] = "2026-12-01"
    bad_payload["runway"]["drivers"][0]["current"] = 40.0
    bad_file = tmp_path / "bad_dossier.json"
    bad_file.write_text(json.dumps(bad_payload), encoding="utf-8")

    rc_bad = cli_main(
        ["valuation", "dossier", "verify-grounding", "--file", str(bad_file), "--db", str(db_file)],
        now=FIXED_NOW,
    )
    out_bad, err_bad = capsys.readouterr()
    assert rc_bad == EXIT_VALIDATION and err_bad == ""
    env_bad = json.loads(out_bad)
    assert env_bad["ok"] is False
    assert env_bad["data"]["ok"] is False
    bad_codes = {v["code"] for v in env_bad["data"]["violations"]}
    assert bad_codes == {"pit_evidence_future_date", "numeric_fact_mismatch"}

    rc_md_bad = cli_main(
        [
            "valuation",
            "dossier",
            "verify-grounding",
            "--file",
            str(bad_file),
            "--db",
            str(db_file),
            "--format",
            "md",
        ],
        now=FIXED_NOW,
    )
    out_md_bad, err_md_bad = capsys.readouterr()
    assert rc_md_bad == EXIT_VALIDATION and err_md_bad == ""
    assert "未通过（FAIL）" in out_md_bad
    assert "pit_evidence_future_date" in out_md_bad
    assert "numeric_fact_mismatch" in out_md_bad

    # Read-only DB byte invariance
    assert hashlib.sha256(db_file.read_bytes()).hexdigest() == sha_before


def test_cli_verify_grounding_api_mode_end_to_end(
    d4_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    _, db_file = d4_env
    monkeypatch.setenv("TB_AGENT_TOKEN", "d4-cli-agent-token")
    monkeypatch.setenv("TB_HUMAN_TOKEN", "d4-cli-human-token")
    monkeypatch.delenv("TRADINGBOARD_DB", raising=False)

    good_file = tmp_path / "api_good.json"
    good_file.write_text(json.dumps(_grounded_payload("STOCK_D4")), encoding="utf-8")
    bad_payload = _grounded_payload("STOCK_D4")
    bad_payload["runway"]["drivers"][0]["current"] = 99.0
    bad_file = tmp_path / "api_bad.json"
    bad_file.write_text(json.dumps(bad_payload), encoding="utf-8")

    # Route ApiClient directly to FastAPI TestClient transport (zero real sockets).
    real_test_client = TestClient(app)

    def _make_inprocess_client(runtime, api_client=None):
        if api_client is not None:
            return api_client
        else:
            tok_headers = runtime.resolve_write_headers(privileged=False)
            return ApiClient(
                runtime.api_base_url(),
                agent_token=tok_headers.get("X-TB-Agent-Token"),
                human_token=tok_headers.get("X-TB-Human-Token"),
                write_token=tok_headers.get("X-TB-Write-Token"),
                actor=runtime.resolve_effective_actor(privileged=False),
                actor_id=runtime.actor.id,
                client=real_test_client,
            )

    monkeypatch.setattr(dossier_cli, "_api_client_for", _make_inprocess_client)

    # 1. Grounded over --api with TB_AGENT_TOKEN -> exit 0
    rc_api_ok = cli_main(
        [
            "valuation",
            "dossier",
            "verify-grounding",
            "--file",
            str(good_file),
            "--api",
            "http://testserver",
        ],
        now=FIXED_NOW,
    )
    out_ok, err_ok = capsys.readouterr()
    assert rc_api_ok == EXIT_OK and err_ok == ""
    parsed_ok = json.loads(out_ok)
    assert parsed_ok["ok"] is True
    assert len(parsed_ok["data"]["tb_data_hash"]) == 64

    # 2. Ungrounded over --api -> exit 10 with structured violations
    rc_api_bad = cli_main(
        [
            "valuation",
            "dossier",
            "verify-grounding",
            "--file",
            str(bad_file),
            "--api",
            "http://testserver",
        ],
        now=FIXED_NOW,
    )
    out_bad, err_bad = capsys.readouterr()
    assert rc_api_bad == EXIT_VALIDATION and err_bad == ""
    parsed_bad = json.loads(out_bad)
    assert parsed_bad["ok"] is False
    assert parsed_bad["data"]["violations"][0]["code"] == "numeric_fact_mismatch"

    # 3. Missing agent token over --api -> exit 14 (auth_required)
    monkeypatch.setenv("TB_AGENT_TOKEN", "")
    # Server still requires TB_HUMAN_TOKEN configured above!
    ns_auth = _parser().parse_args(
        [
            "valuation",
            "dossier",
            "verify-grounding",
            "--file",
            str(good_file),
            "--api",
            "http://testserver",
            "--write-token-env",
            "MISSING_TOKEN_VAR",
        ]
    )
    rt_auth = resolve_runtime(ns_auth)
    inp_good = dossier_cli.load_dossier_input(good_file)
    with pytest.raises(Exception) as exc_info:
        dossier_cli.verify_grounding_dossier_cmd(
            inp_good,
            rt_auth,
            ns_auth,
            FIXED_NOW,
            api_client=ApiClient("http://testserver", client=real_test_client),
        )
    assert getattr(exc_info.value, "exit_code", None) == EXIT_AUTH_REQUIRED

    # DB stays strictly untouched even through API transport.
    assert db_file.is_file()


def test_http_verify_grounding_pit_as_of_and_cli_offline_without_db(
    d4_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    client, db_file = d4_env

    # Insert a later bar after 2026-11-20 that changes price & EV/Sales drastically;
    # querying verify-grounding with ?as_of=2026-11-20 must NOT see future bars!
    conn_w = db.connect(db_file, readonly=False)
    store.upsert_bars(
        conn_w,
        "PEER_D4",
        [Bar("2026-11-25", 240.0, 242.0, 238.0, 240.0, 2_000_000.0)],
        "synthetic",
        "2026-11-25T00:00:00Z",
    )
    store.bump_generation(conn_w)
    conn_w.commit()
    conn_w.close()
    memo.clear()

    payload = _grounded_payload("STOCK_D4")
    # Latest snapshot (2026-11-25) sees PEER_D4 doubled price -> EV/Sales ~10.0x vs claimed 5.0x!
    r_latest = client.post("/api/valuation/dossiers/STOCK_D4/verify-grounding", json=payload)
    assert r_latest.status_code == 200
    assert r_latest.json()["ok"] is False
    assert any(
        v["code"] == "numeric_fact_mismatch" and "authored_metrics[ev_sales]" in v["field"]
        for v in r_latest.json()["violations"]
    )

    # Point-in-time cutoff ?as_of=2026-11-20 ignores the 2026-11-25 bar and passes cleanly!
    r_pit = client.post(
        "/api/valuation/dossiers/STOCK_D4/verify-grounding",
        params={"as_of": "2026-11-20"},
        json=payload,
    )
    assert r_pit.status_code == 200
    assert r_pit.json()["ok"] is True

    # Offline CLI without DB still enforces PIT & non-empty evidence, and passes clean drafts.
    missing_db = tmp_path / "absent.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(missing_db))
    good_file = tmp_path / "offline_good.json"
    good_file.write_text(json.dumps(payload), encoding="utf-8")
    rc_off_ok = cli_main(
        ["valuation", "dossier", "verify-grounding", "--file", str(good_file)],
        now=FIXED_NOW,
    )
    out_off_ok, err_off_ok = capsys.readouterr()
    assert rc_off_ok == EXIT_OK and err_off_ok == ""
    env_off_ok = json.loads(out_off_ok)
    assert env_off_ok["ok"] is True
    assert env_off_ok["data"]["tb_data_hash"] is None
    assert any("离线" in w for w in env_off_ok["warnings"])
    assert not missing_db.exists()

    bad_pit = _grounded_payload("STOCK_D4")
    bad_pit["evidence"][0]["as_of"] = "2026-12-05"
    bad_file = tmp_path / "offline_pit_bad.json"
    bad_file.write_text(json.dumps(bad_pit), encoding="utf-8")
    rc_off_bad = cli_main(
        ["valuation", "dossier", "verify-grounding", "--file", str(bad_file)],
        now=FIXED_NOW,
    )
    out_off_bad, err_off_bad = capsys.readouterr()
    assert rc_off_bad == EXIT_VALIDATION and err_off_bad == ""
    assert json.loads(out_off_bad)["data"]["violations"][0]["code"] == "pit_evidence_future_date"
    assert not missing_db.exists()


# ---------------------------------------------------------------------------
# 4. Operator SKILL.md v5 Contract & Privacy Regression Guard
# ---------------------------------------------------------------------------


def test_operator_skill_v5_contract_accuracy_and_privacy_hygiene():
    skill_path = REPO_ROOT / ".agents" / "skills" / "tradingboard-operator" / "SKILL.md"
    text = skill_path.read_text(encoding="utf-8")

    # Authoritative v5 sections & commands present
    for required in (
        "TB_AGENT_TOKEN",
        "TB_HUMAN_TOKEN",
        "human_only",
        "tb valuation dossier verify-grounding",
        "crisis_2x_overweight",
        "max_tolerable_dd_pct",
        "MinTRL",
        "examples/strategies/",
        "Bridgewater",
        "Role 1",
        "Role 2",
        "Role 3",
        "--group bars",
    ):
        assert required in text, f"Missing required v5 contract phrase: {required!r}"

    # Stale/broken v4 example must be gone
    assert "--group daily_bars" not in text

    # Hard privacy check: zero local paths or personal broker leakage
    for forbidden in ("/Users/", "/home/", "IBKR", "ibkr", "持仓", "仓位"):
        assert forbidden not in text, f"Forbidden privacy/local token in SKILL.md: {forbidden!r}"
