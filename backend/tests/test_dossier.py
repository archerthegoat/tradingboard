"""Tests for Valuation Research Dossier (`dossier/1`): pure domain, HTTP API, point-in-time
no-lookahead, privacy/position lint, and strictly read-only `tb valuation dossier` CLI.

100% synthetic symbols (`STOCK_GROWTH`, `STOCK_SAAS`, `PEER_A`, `PEER_B`); zero network I/O.
"""

from __future__ import annotations

import copy
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db
from app.cli import main as cli_main
from app.data import store
from app.deps import get_conn, get_now, get_read_conn
from app.domain import dossier as d
from app.domain.bars import Bar
from app.main import app
from app.screens import memo

FIXED_NOW = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)


def _sample_payload(symbol: str = "STOCK_GROWTH", **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": "dossier/1",
        "symbol": symbol,
        "title": "Synthetic Platform Growth Re-rating Dossier",
        "source_label": "trading-assistant",
        "research_as_of": "2026-11-20",
        "review_by": "2027-02-15",
        "business_model": "growth",
        "thesis": {
            "summary": "Multi-year recurring platform expansion with operating leverage.",
            "pillars": [
                {
                    "id": "P1",
                    "title": "Enterprise adoption",
                    "detail": "Large customer cohort expands net retention and barriers to entry.",
                    "evidence": ["E1"],
                },
                {
                    "id": "P2",
                    "title": "Gross margin durability",
                    "detail": "Competitive positioning sustains gross margin above 55%.",
                    "evidence": ["E1", "E2"],
                },
            ],
            "variant_perception": (
                "FY2 EPS projected at 8.20 vs street consensus on faster mix shift."
            ),
        },
        "runway": {
            "horizon_months": 12,
            "drivers": [
                {
                    "metric": "revenue_growth_pct",
                    "label": "Revenue YoY",
                    "current": 14.0,
                    "target": 18.0,
                    "unit": "%",
                    "by": "FY2027",
                    "evidence": ["E1"],
                }
            ],
            "catalysts": [
                {
                    "window_start": "2027-01-20",
                    "window_end": "2027-01-31",
                    "label": "Q4 Earnings & FY27 Guide",
                    "skew": "binary",
                    "links": ["base", "bull"],
                    "evidence": ["E2"],
                }
            ],
        },
        "peers": {
            "basis": "forward_pe",
            "rows": [
                {
                    "symbol": "PEER_A",
                    "role": "direct",
                    "rationale": "Direct platform peer in same enterprise tier.",
                    "authored_metrics": {
                        "forward_pe_fy1": {
                            "value": 24.5,
                            "as_of": "2026-11-20",
                            "evidence": "E1",
                        }
                    },
                },
                {
                    "symbol": "PEER_B",
                    "role": "adjacent",
                    "rationale": "Adjacent infrastructure peer not yet tracked in TB.",
                    "authored_metrics": {
                        "ev_ntm_sales": {
                            "value": 7.4,
                            "as_of": "2026-11-20",
                            "evidence": "E2",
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
                    "driver_value": 6.10,
                    "driver_label": "FY2 EPS",
                    "narrative": "Macro slowdown compresses growth and multiple to 16x.",
                    "declared_target": 97.60,
                },
                "base": {
                    "probability": 0.50,
                    "multiple": 21.0,
                    "driver_value": 8.20,
                    "driver_label": "FY2 EPS",
                    "narrative": "Steady enterprise execution supports 21x FY2 EPS.",
                },
                "bull": {
                    "probability": 0.25,
                    "multiple": 25.0,
                    "driver_value": 9.20,
                    "driver_label": "FY2 EPS",
                    "narrative": "Accelerated platform attach lifts EPS to 9.20 at 25x.",
                },
            },
        },
        "triggers": [
            {
                "id": "T1",
                "effect": "rerate_down",
                "check": {
                    "kind": "metric",
                    "metric": "forward_pe_fy1",
                    "op": "gt",
                    "value": 30.0,
                },
                "label": "前瞻 PE 超过 30x 过热区间",
                "review_note": "复核 Base 倍数假设是否透支",
            },
            {
                "id": "T2",
                "effect": "invalidate",
                "check": {
                    "kind": "metric",
                    "metric": "gross_margin_ttm_pct",
                    "op": "lt",
                    "value": 55.0,
                },
                "label": "TTM 毛利率跌破 55%",
                "review_note": "核心论点支柱 P2 失效，需重估商业模式",
            },
            {
                "id": "T3",
                "effect": "rerate_down",
                "check": {
                    "kind": "metric",
                    "metric": "eps_rev_90d_direction",
                    "op": "eq",
                    "value": "下修",
                },
                "label": "90 日一致预期 EPS 转为下修",
                "review_note": "复核前瞻盈利增长假设",
            },
            {
                "id": "T4",
                "effect": "rerate_up",
                "check": {
                    "kind": "manual",
                    "check_by": "2027-02-05",
                },
                "label": "下季毛利率指引达到 62% 以上",
                "review_note": "复核 Bull 情景盈利弹性",
            },
        ],
        "evidence": [
            {
                "id": "E1",
                "kind": "filing",
                "title": "Synthetic FY2026 10-K Annual Report",
                "publisher": "SEC EDGAR",
                "as_of": "2026-10-30",
                "url": "https://www.sec.gov/edgar/synthetic-10k",
            },
            {
                "id": "E2",
                "kind": "dataset",
                "title": "TradingBoard valuation facts snapshot",
                "publisher": "tradingboard",
                "as_of": "2026-11-20",
            },
        ],
        "limitations": ["FY2 EPS consensus estimates are unofficial and subject to revision."],
    }
    base.update(overrides)
    return base


def _facts_snapshot(symbol: str = "STOCK_GROWTH", **overrides: Any) -> d.LiveFactsSnapshot:
    defaults: dict[str, Any] = {
        "symbol": symbol,
        "as_of": "2026-12-01",
        "price": 142.30,
        "shares": 1_000_000_000.0,
        "net_debt": -5_000_000_000.0,
        "discount_rate_pct": 9.5,
        "eps_fy1": 6.80,
        "eps_fy2": 7.66,
        "revenue_fy1": 25_000_000_000.0,
        "revenue_fy2": 29_500_000_000.0,
        "estimates_source": "yahoo",
        "ttm_pe": 25.0,
        "forward_pe_fy1": 31.2,
        "forward_pe_fy2": 18.6,
        "pe_percentile_5y": 71.0,
        "ev_ntm_sales": 6.1,
        "ev_sales_ttm": 6.8,
        "ev_ebitda_ttm": 18.0,
        "pb_now": 8.2,
        "fcf_yield_pct": 3.4,
        "gross_margin_ttm_pct": 58.1,
        "revenue_yoy_pct": 15.2,
        "fcf_margin_pct": 22.0,
        "rule_of_40": 37.2,
        "sbc_to_fcf_pct": 14.0,
        "cash_runway_months": None,
        "eps_rev_30d_direction": "上修",
        "eps_rev_90d_direction": None,
    }
    defaults.update(overrides)
    return d.LiveFactsSnapshot(**defaults)


def _seed_bars(
    conn,
    symbol: str,
    kind: str,
    start: date,
    count: int,
    base_price: float,
    step: float = 0.0,
) -> list[str]:
    store.upsert_instrument(conn, symbol, kind, f"{symbol} Corp")
    bars: list[Bar] = []
    dates: list[str] = []
    cur = start
    idx = 0
    while len(bars) < count:
        if cur.weekday() < 5:
            px = round(base_price + idx * step, 2)
            ds = cur.isoformat()
            bars.append(Bar(ds, px, px * 1.01, px * 0.99, px, 2_000_000.0))
            dates.append(ds)
            idx += 1
        else:
            pass
        cur += timedelta(days=1)
    store.upsert_bars(conn, symbol, bars, "synthetic", "2026-12-01T00:00:00Z")
    return dates


def _seed_stock_fundamentals(conn, symbol: str, *, gross_margin: float = 0.58) -> None:
    profile = {
        "symbol": symbol,
        "companyName": f"{symbol} Corp",
        "sector": "Technology",
        "industry": "Software",
        "currency": "USD",
        "beta": 1.1,
        "isAdr": False,
    }
    quarters = []
    for idx, qdate in enumerate(
        ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30", "2025-06-30"]
    ):
        rev = 5_000_000_000.0 * (1.0 + 0.03 * (5 - idx))
        quarters.append(
            {
                "date": qdate,
                "filingDate": qdate,
                "period": f"Q{(idx % 4) + 1}",
                "revenue": rev,
                "grossProfit": rev * gross_margin,
                "netIncome": rev * 0.22,
                "epsDiluted": 1.65,
                "weightedAverageShsOutDil": 1_000_000_000.0,
                "ebitda": rev * 0.30,
                "operatingCashFlow": rev * 0.28,
                "freeCashFlow": rev * 0.24,
                "capitalExpenditure": -rev * 0.04,
                "stockBasedCompensation": rev * 0.03,
                "cashAndShortTermInvestments": 10_000_000_000.0,
                "totalDebt": 5_000_000_000.0,
                "totalStockholdersEquity": 20_000_000_000.0,
                "netReceivables": rev * 0.15,
            }
        )
    estimates = [
        {
            "date": "2026-12-31",
            "epsAvg": 6.80,
            "revenueAvg": 25_000_000_000.0,
            "numAnalystsEps": 20,
        },
        {
            "date": "2027-12-31",
            "epsAvg": 7.66,
            "revenueAvg": 29_500_000_000.0,
            "numAnalystsEps": 18,
        },
    ]
    fetched = "2026-11-20T00:00:00Z"
    store.put_fundamental(conn, symbol, "profile", [profile], fetched)
    store.put_fundamental(conn, symbol, "income_quarter", quarters, fetched)
    store.put_fundamental(conn, symbol, "cashflow_quarter", quarters, fetched)
    store.put_fundamental(conn, symbol, "balance_quarter", quarters, fetched)
    store.put_fundamental(conn, symbol, "analyst_estimates", estimates, fetched)


@pytest.fixture
def dossier_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_dossier.sqlite"
    db.reset_init_cache()
    memo.clear()
    conn = db.connect(db_file)
    _seed_bars(conn, "SPY", "etf", date(2026, 10, 1), 40, 580.0, 0.2)
    _seed_bars(conn, "US10Y", "rate", date(2026, 10, 1), 40, 4.2, 0.0)
    _seed_bars(conn, "STOCK_GROWTH", "stock", date(2026, 10, 1), 40, 142.30, 0.0)
    _seed_bars(conn, "PEER_A", "stock", date(2026, 10, 1), 40, 95.0, 0.0)
    _seed_stock_fundamentals(conn, "STOCK_GROWTH", gross_margin=0.58)
    _seed_stock_fundamentals(conn, "PEER_A", gross_margin=0.63)
    store.bump_generation(conn)
    conn.commit()
    conn.close()

    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)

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


def test_domain_golden_targets_triggers_freshness_and_peers():
    raw = _sample_payload()
    content, canonical_json, digest = d.validate_dossier(d.parse_content_dict(raw))
    assert len(digest) == 64
    assert len(canonical_json.encode("utf-8")) <= d.MAX_DOSSIER_BYTES

    facts = _facts_snapshot()
    peer_a = _facts_snapshot("PEER_A", price=95.0, forward_pe_fy1=24.0, gross_margin_ttm_pct=63.0)
    live = d.evaluate_dossier_live(
        content,
        facts,
        as_of="2026-12-01",
        earnings_since_research=True,
        price_at_publish=128.0,
        peer_facts_map={"PEER_A": peer_a},
    )

    # Golden hand-calculated targets: Bear 16*6.10=97.60, Base 21*8.20=172.20, Bull 25*9.20=230.00
    assert live.targets["bear"].target_price == 97.60
    assert live.targets["base"].target_price == 172.20
    assert live.targets["bull"].target_price == 230.00
    assert live.targets["bear"].declared_mismatch_pct == 0.0
    assert live.targets["base"].upside_pct == round((172.20 / 142.30 - 1.0) * 100.0, 2)
    # Prob weighted: 0.25*97.60 + 0.50*172.20 + 0.25*230.00 = 24.40 + 86.10 + 57.50 = 168.00
    assert live.prob_weighted.target_price == 168.00
    assert live.prob_weighted.upside_pct == round((168.00 / 142.30 - 1.0) * 100.0, 2)
    # Range position: (142.30 - 97.60) / (230.00 - 97.60) * 100 = 33.8%
    assert live.range_position_pct == 33.8
    # Consensus gap: FY2 EPS 8.20 vs 7.66 -> +7.05%
    assert live.consensus_gap is not None
    assert live.consensus_gap.consensus == 7.66
    assert live.consensus_gap.gap_pct == round((8.20 / 7.66 - 1.0) * 100.0, 2)
    assert "非官方" in live.consensus_gap.source

    # Triggers: T1 fired, T2 armed, T3 unknown (missing -> NOT armed), T4 manual
    by_id = {t.id: t for t in live.triggers}
    assert by_id["T1"].state == "fired"
    assert by_id["T1"].observed == 31.2
    assert by_id["T2"].state == "armed"
    assert by_id["T3"].state == "unknown"
    assert by_id["T3"].observed is None
    assert by_id["T4"].state == "manual"

    # Freshness: post-research earnings -> review_due; price drift +11.17%
    assert live.freshness.days_since_research == 11
    assert live.freshness.earnings_since_research is True
    assert live.freshness.review_overdue is False
    assert live.freshness.price_drift_pct == 11.17
    assert live.freshness.state == "review_due"

    # Peers: PEER_A in TB with live metrics, PEER_B not in TB with authored_metrics
    peers_by_sym = {p.symbol: p for p in live.peers}
    assert peers_by_sym["PEER_A"].in_tb is True
    assert peers_by_sym["PEER_A"].metrics["forward_pe_fy1"] == 24.0
    assert peers_by_sym["PEER_B"].in_tb is False
    assert peers_by_sym["PEER_B"].authored_metrics["ev_ntm_sales"].value == 7.4


def test_domain_ev_sales_pinned_and_faded_dcf_and_freshness_boundaries():
    # EV/Sales pinned capital structure + declared mismatch > 1% warning
    ev_raw = _sample_payload(symbol="STOCK_SAAS", business_model="saas_capex")
    ev_raw["valuation"] = {
        "method": "ev_sales",
        "target_horizon": "2027-11-30",
        "capital_structure": "pinned",
        "pinned": {"net_debt": -2_000_000_000.0, "shares": 100_000_000.0, "as_of": "2026-11-20"},
        "scenarios": {
            "bear": {
                "probability": 0.25,
                "multiple": 6.0,
                "driver_value": 1_000_000_000.0,
                "driver_label": "FY1 Revenue",
                "narrative": "Bear case 6x EV/Sales.",
                "declared_target": 85.0,  # Computed = (6B - (-2B)) / 100M = 80.0 -> 6.25% mismatch!
            },
            "base": {
                "probability": 0.50,
                "multiple": 9.0,
                "driver_value": 1_200_000_000.0,
                "driver_label": "FY1 Revenue",
                "narrative": "Base case 9x EV/Sales.",
            },
            "bull": {
                "probability": 0.25,
                "multiple": 12.0,
                "driver_value": 1_400_000_000.0,
                "driver_label": "FY1 Revenue",
                "narrative": "Bull case 12x EV/Sales.",
            },
        },
    }
    ev_content, _, _ = d.validate_dossier(d.parse_content_dict(ev_raw))
    ev_live = d.evaluate_dossier_live(
        ev_content,
        _facts_snapshot("STOCK_SAAS", price=210.0),
        as_of="2027-02-06",  # Past manual check_by=2027-02-05, before review_by=2027-02-15
        earnings_since_research=False,
        price_at_publish=150.0,  # +40% drift >= 25% -> review_due!
    )
    assert ev_live.targets["bear"].target_price == 80.0
    assert ev_live.targets["base"].target_price == 128.0
    assert ev_live.targets["bull"].target_price == 188.0
    assert ev_live.targets["bear"].declared_mismatch_pct == 6.25
    assert any("偏差" in w for w in ev_live.warnings)
    # Price 210 > bull 188 -> range_position_pct > 100%
    assert ev_live.range_position_pct is not None and ev_live.range_position_pct > 100.0
    assert ev_live.freshness.price_drifted is True
    assert ev_live.freshness.state == "review_due"
    t4 = next(t for t in ev_live.triggers if t.id == "T4")
    assert t4.state == "review_due"

    # Stale after > 180 days from research_as_of
    stale_live = d.evaluate_dossier_live(
        ev_content,
        _facts_snapshot("STOCK_SAAS", price=150.0),
        as_of="2027-05-25",
        earnings_since_research=False,
        price_at_publish=150.0,
    )
    assert stale_live.freshness.state == "stale"

    # Faded DCF pinned
    dcf_raw = _sample_payload(symbol="STOCK_GROWTH")
    dcf_raw["valuation"] = {
        "method": "faded_dcf",
        "target_horizon": "2027-11-30",
        "capital_structure": "pinned",
        "pinned": {"net_debt": 0.0, "shares": 100_000_000.0, "as_of": "2026-11-20"},
        "discount_rate": 10.0,
        "terminal_growth": 3.0,
        "years": 5,
        "scenarios": {
            "bear": {
                "probability": 0.25,
                "multiple": 5.0,
                "driver_value": 500_000_000.0,
                "driver_label": "TTM FCF",
                "narrative": "Bear 5% faded growth.",
            },
            "base": {
                "probability": 0.50,
                "multiple": 12.0,
                "driver_value": 500_000_000.0,
                "driver_label": "TTM FCF",
                "narrative": "Base 12% faded growth.",
            },
            "bull": {
                "probability": 0.25,
                "multiple": 20.0,
                "driver_value": 500_000_000.0,
                "driver_label": "TTM FCF",
                "narrative": "Bull 20% faded growth.",
            },
        },
    }
    dcf_content, _, _ = d.validate_dossier(d.parse_content_dict(dcf_raw))
    dcf_live = d.evaluate_dossier_live(
        dcf_content,
        _facts_snapshot("STOCK_GROWTH", price=100.0),
        as_of="2026-12-01",
        earnings_since_research=False,
        price_at_publish=100.0,
    )
    assert dcf_live.targets["bear"].target_price is not None
    assert dcf_live.targets["base"].target_price is not None
    assert dcf_live.targets["bull"].target_price is not None
    assert (
        dcf_live.targets["bear"].target_price
        < dcf_live.targets["base"].target_price
        < dcf_live.targets["bull"].target_price
    )


@pytest.mark.parametrize(
    ("mutator", "expected_msg"),
    [
        (
            lambda p: p["valuation"]["scenarios"]["bear"].update({"probability": 0.4}),
            "概率之和",
        ),
        (
            lambda p: p["valuation"]["scenarios"]["bear"].update(
                {"multiple": 30.0, "driver_value": 10.0}
            ),
            "单调递增",
        ),
        (
            lambda p: p.update({"review_by": "2027-07-01"}),
            "180 天",
        ),
        (
            lambda p: p["triggers"].__setitem__(1, {**p["triggers"][1], "effect": "rerate_down"}),
            "invalidate",
        ),
        (
            lambda p: p["evidence"][0].update({"url": "http://insecure.example.com/filing"}),
            "https://",
        ),
        (
            lambda p: p["thesis"]["pillars"][0].update({"evidence": ["E99"]}),
            "未定义的证据",
        ),
        (
            lambda p: p["thesis"].update({"summary": "当前持仓比例 15%，建议加仓。"}),
            "禁止的交易指令或个人仓位词",
        ),
        (
            lambda p: p["thesis"].update(
                {"variant_perception": "Personal stop_loss and ladder setup."}
            ),
            "禁止的交易指令或个人仓位词",
        ),
        (
            lambda p: p["triggers"][0].update({"review_note": "Trigger to buy immediately."}),
            "禁止的交易指令词",
        ),
        (
            lambda p: p["limitations"].append(
                "Stored in " + "/".join(["", "Users", "example", "private", "notes.md"])
            ),
            "本地路径",
        ),
        (
            lambda p: p["thesis"].update({"summary": "Tracks shares held and cost basis notes."}),
            "禁止的交易指令或个人仓位词",
        ),
        (
            lambda p: p["thesis"].update({"summary": "Review cost-basis before rerating."}),
            "禁止的交易指令或个人仓位词",
        ),
        (
            lambda p: p["peers"]["rows"][0]["authored_metrics"].__setitem__(
                "cost_basis", {"value": 100.0, "as_of": "2026-11-20"}
            ),
            "禁止的交易指令或个人仓位词",
        ),
        (
            lambda p: p["peers"]["rows"][0]["authored_metrics"].__setitem__(
                "持仓成本", {"value": 100.0, "as_of": "2026-11-20"}
            ),
            "禁止的交易指令或个人仓位词",
        ),
        (
            lambda p: p["evidence"][0].update({"id": "/Users/leak"}),
            "本地路径",
        ),
        (
            lambda p: p["triggers"][0].update({"id": "cost_basis"}),
            "禁止的交易指令或个人仓位词",
        ),
    ],
)
def test_domain_validation_and_privacy_lint_rejections(mutator, expected_msg: str):
    payload = _sample_payload()
    mutator(payload)
    with pytest.raises(ValueError, match=expected_msg):
        d.validate_dossier(d.parse_content_dict(payload))


def test_http_lifecycle_extra_forbid_if_match_idempotency_token_archive_and_pit(
    dossier_client, monkeypatch: pytest.MonkeyPatch
):
    client, db_file = dossier_client
    payload = _sample_payload()

    # 1. extra="forbid" rejects personal fields with 422
    bad_extra = copy.deepcopy(payload)
    bad_extra["holding"] = True
    assert client.post("/api/valuation/dossiers/validate", json=bad_extra).status_code == 422

    bad_nested = copy.deepcopy(payload)
    bad_nested["valuation"]["scenarios"]["base"]["ladder_price"] = 100.0
    assert client.post("/api/valuation/dossiers/validate", json=bad_nested).status_code == 422

    # 2. Stateless validate returns 200 without writing DB or bumping generation
    conn = db.connect(db_file, readonly=True)
    gen_before = store.read_generation(conn)
    conn.close()
    res_val = client.post("/api/valuation/dossiers/validate", json=payload)
    assert res_val.status_code == 200
    body_val = res_val.json()
    assert body_val["valid"] is True
    assert body_val["live"]["targets"]["base"]["target_price"] == 172.2
    conn = db.connect(db_file, readonly=True)
    assert store.read_generation(conn) == gen_before
    assert store.list_latest_dossiers(conn, include_archived=True) == []
    conn.close()

    # 3. Symbol mismatch & non-stock ETF/index -> 409
    assert client.put("/api/valuation/dossiers/OTHER_SYM", json=payload).status_code == 409
    etf_payload = _sample_payload(symbol="SPY")
    assert client.put("/api/valuation/dossiers/SPY", json=etf_payload).status_code == 409

    # 4. Optional TB_WRITE_TOKEN guard
    monkeypatch.setenv("TB_WRITE_TOKEN", "secret-test-token")
    assert client.put("/api/valuation/dossiers/STOCK_GROWTH", json=payload).status_code == 401
    assert (
        client.put(
            "/api/valuation/dossiers/STOCK_GROWTH",
            json=payload,
            headers={"X-TB-Write-Token": "wrong"},
        ).status_code
        == 401
    )

    # 5. Initial publish with If-Match: "0" + valid Bearer token -> 201 v1
    res_put1 = client.put(
        "/api/valuation/dossiers/STOCK_GROWTH",
        json=payload,
        headers={"If-Match": '"0"', "Authorization": "Bearer secret-test-token"},
    )
    assert res_put1.status_code == 201
    assert res_put1.headers["ETag"] == '"1"'
    v1 = res_put1.json()
    assert v1["dossier"]["version"] == 1
    assert v1["dossier"]["status"] == "active"
    assert v1["dossier"]["price_at_publish"] == 142.30

    conn = db.connect(db_file, readonly=True)
    gen_after_v1 = store.read_generation(conn)
    conn.close()
    assert gen_after_v1 == gen_before + 1

    # 6. Idempotent PUT with identical content -> 200 (still v1, generation unchanged)
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    res_idem = client.put(
        "/api/valuation/dossiers/STOCK_GROWTH",
        json=payload,
        headers={"If-Match": '"1"'},
    )
    assert res_idem.status_code == 200
    assert res_idem.json()["dossier"]["version"] == 1
    conn = db.connect(db_file, readonly=True)
    assert store.read_generation(conn) == gen_after_v1
    conn.close()

    # 7. Wrong If-Match -> 412
    updated = copy.deepcopy(payload)
    updated["title"] = "Updated Synthetic Growth Dossier v2"
    assert (
        client.put(
            "/api/valuation/dossiers/STOCK_GROWTH",
            json=updated,
            headers={"If-Match": '"99"'},
        ).status_code
        == 412
    )

    # 8. Valid update with If-Match: "1" -> 201 v2, v1 superseded
    res_put2 = client.put(
        "/api/valuation/dossiers/STOCK_GROWTH",
        json=updated,
        headers={"If-Match": '"1"'},
    )
    assert res_put2.status_code == 201
    assert res_put2.headers["ETag"] == '"2"'
    assert res_put2.json()["dossier"]["version"] == 2

    versions = client.get("/api/valuation/dossiers/STOCK_GROWTH/versions").json()["versions"]
    assert [(v["version"], v["status"]) for v in versions] == [(2, "active"), (1, "superseded")]
    assert client.get("/api/valuation/dossiers/STOCK_GROWTH/versions/1").status_code == 200

    # 9. List & state filters
    list_all = client.get("/api/valuation/dossiers").json()
    assert len(list_all["items"]) == 1
    assert list_all["items"][0]["symbol"] == "STOCK_GROWTH"
    assert list_all["items"][0]["version"] == 2
    assert client.get("/api/valuation/dossiers?state=invalid_token").status_code == 422

    # 10. Point-in-time no-lookahead: future bars/earnings after 2026-11-20 must not affect cutoff
    pit_before = client.get("/api/valuation/dossiers/STOCK_GROWTH?as_of=2026-11-20").json()
    conn_w = db.connect(db_file, readonly=False)
    store.upsert_bars(
        conn_w,
        "STOCK_GROWTH",
        [Bar("2026-11-25", 40.0, 41.0, 39.0, 40.0, 5_000_000.0)],
        "synthetic",
        "2026-11-25T00:00:00Z",
    )
    store.replace_earnings(
        conn_w,
        [("STOCK_GROWTH", "2026-11-24")],
        "2026-11-25T00:00:00Z",
        default_source="synthetic",
    )
    store.bump_generation(conn_w)
    conn_w.commit()
    conn_w.close()
    pit_after = client.get("/api/valuation/dossiers/STOCK_GROWTH?as_of=2026-11-20").json()
    assert pit_after["live"] == pit_before["live"]
    # While querying at 2026-11-25 reflects the post-research earnings & price crash honestly
    pit_future = client.get("/api/valuation/dossiers/STOCK_GROWTH?as_of=2026-11-25").json()
    assert pit_future["live"]["price"] == 40.0
    assert pit_future["live"]["freshness"]["earnings_since_research"] is True
    assert pit_future["live"]["freshness"]["state"] == "review_due"

    # 11. Soft archive preserves history; purge removes all versions
    assert client.delete("/api/valuation/dossiers/STOCK_GROWTH").status_code == 204
    assert client.get("/api/valuation/dossiers/STOCK_GROWTH").status_code == 404
    assert (
        client.get("/api/valuation/dossiers/STOCK_GROWTH?include_archived=true").status_code == 200
    )
    assert client.get("/api/valuation/dossiers").json()["items"] == []
    assert len(client.get("/api/valuation/dossiers?include_archived=true").json()["items"]) == 1
    assert len(client.get("/api/valuation/dossiers/STOCK_GROWTH/versions").json()["versions"]) == 2

    # Physical purge requires TB_HUMAN_TOKEN under default human_only policy (403 without token).
    assert client.delete("/api/valuation/dossiers/STOCK_GROWTH?purge=true").status_code == 403
    monkeypatch.setenv("TB_HUMAN_TOKEN", "dossier-purge-human-token")
    assert (
        client.delete(
            "/api/valuation/dossiers/STOCK_GROWTH?purge=true",
            headers={"X-TB-Human-Token": "dossier-purge-human-token"},
        ).status_code
        == 204
    )
    monkeypatch.delenv("TB_HUMAN_TOKEN", raising=False)
    assert client.get("/api/valuation/dossiers/STOCK_GROWTH/versions").status_code == 404


def test_readonly_cli_dossier_commands_preserve_db_sha256(
    dossier_client, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    client, db_file = dossier_client
    payload = _sample_payload()
    assert client.put("/api/valuation/dossiers/STOCK_GROWTH", json=payload).status_code == 201

    spec_file = tmp_path / "dossier.json"
    spec_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    sha_before = hashlib.sha256(db_file.read_bytes()).hexdigest()

    # list (json + md)
    assert cli_main(["valuation", "dossier", "list", "--db", str(db_file)], now=FIXED_NOW) == 0
    out_list = json.loads(capsys.readouterr().out)
    assert out_list["command"] == "valuation dossier list"
    assert len(out_list["data"]["items"]) == 1

    assert (
        cli_main(
            ["valuation", "dossier", "list", "--db", str(db_file), "--format", "md"],
            now=FIXED_NOW,
        )
        == 0
    )
    assert "STOCK_GROWTH" in capsys.readouterr().out

    # get (json + md)
    assert (
        cli_main(
            ["valuation", "dossier", "get", "STOCK_GROWTH", "--db", str(db_file)],
            now=FIXED_NOW,
        )
        == 0
    )
    out_get = json.loads(capsys.readouterr().out)
    assert out_get["command"] == "valuation dossier get"
    assert out_get["data"]["dossier"]["version"] == 1

    assert (
        cli_main(
            [
                "valuation",
                "dossier",
                "get",
                "STOCK_GROWTH",
                "--db",
                str(db_file),
                "--format",
                "md",
            ],
            now=FIXED_NOW,
        )
        == 0
    )
    assert "重定价 / 失效触发器" in capsys.readouterr().out

    # history (json + md)
    assert (
        cli_main(
            ["valuation", "dossier", "history", "STOCK_GROWTH", "--db", str(db_file)],
            now=FIXED_NOW,
        )
        == 0
    )
    out_hist = json.loads(capsys.readouterr().out)
    assert len(out_hist["data"]["versions"]) == 1

    assert (
        cli_main(
            [
                "valuation",
                "dossier",
                "history",
                "STOCK_GROWTH",
                "--db",
                str(db_file),
                "--format",
                "md",
            ],
            now=FIXED_NOW,
        )
        == 0
    )
    assert "v1" in capsys.readouterr().out

    # validate with DB & purely offline without DB
    assert (
        cli_main(
            [
                "valuation",
                "dossier",
                "validate",
                "--file",
                str(spec_file),
                "--db",
                str(db_file),
            ],
            now=FIXED_NOW,
        )
        == 0
    )
    out_val = json.loads(capsys.readouterr().out)
    assert out_val["data"]["valid"] is True
    assert out_val["data"]["live"]["price"] == 142.3

    assert (
        cli_main(
            ["valuation", "dossier", "validate", "--file", str(spec_file), "--format", "md"],
            now=FIXED_NOW,
        )
        == 0
    )
    assert "校验通过" in capsys.readouterr().out

    # Read-only invariant: DB file bytes strictly untouched!
    sha_after = hashlib.sha256(db_file.read_bytes()).hexdigest()
    assert sha_after == sha_before


def test_cli_validate_offline_without_db_and_64kb_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "does_not_exist.sqlite"))
    payload = _sample_payload()
    spec_file = tmp_path / "offline_dossier.json"
    spec_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    assert (
        cli_main(["valuation", "dossier", "validate", "--file", str(spec_file)], now=FIXED_NOW) == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["data"]["valid"] is True
    assert out["data"]["live"]["price"] is None
    assert not (tmp_path / "does_not_exist.sqlite").exists()

    # Enforce 64 KiB canonical JSON ceiling
    bloated = _sample_payload()
    bloated["evidence"] = [
        {
            "id": f"E{i}",
            "kind": "filing",
            "title": "X" * 200,
            "publisher": "Y" * 80,
            "as_of": "2026-10-30",
            "url": f"https://example.com/filing/{i}/" + ("a" * 1200),
        }
        for i in range(1, 50)
    ]
    with pytest.raises(ValueError, match="超过上限"):
        d.validate_dossier(d.parse_content_dict(bloated))


def test_untracked_stock_dossier_degrades_honestly_with_unknown_triggers(dossier_client):
    client, _ = dossier_client
    payload = _sample_payload(symbol="STOCK_UNTRACKED")
    res = client.put("/api/valuation/dossiers/STOCK_UNTRACKED", json=payload)
    assert res.status_code == 201
    body = res.json()
    assert body["dossier"]["price_at_publish"] is None
    assert body["live"]["price"] is None
    assert body["live"]["targets"]["base"]["target_price"] == 172.2
    assert body["live"]["targets"]["base"]["upside_pct"] is None
    assert any("收盘价" in w for w in body["live"]["warnings"])
    metric_triggers = [t for t in body["live"]["triggers"] if t["kind"] == "metric"]
    assert metric_triggers and all(t["state"] == "unknown" for t in metric_triggers)


def test_r1_audit_regressions_concurrent_put_consensus_gap_dcf_and_filters(dossier_client):
    client, db_file = dossier_client

    # 1. Non-stock macro/IV series rejected with 409 even when absent from instruments table
    assert (
        client.put(
            "/api/valuation/dossiers/VIX9D", json=_sample_payload(symbol="VIX9D")
        ).status_code
        == 409
    )
    assert (
        client.put(
            "/api/valuation/dossiers/HY_OAS", json=_sample_payload(symbol="HY_OAS")
        ).status_code
        == 409
    )

    # 2. Consensus gap: "FY2026 EPS" must match FY1 (6.80), not FY2, and must not duplicate 非官方
    fy26 = _sample_payload(symbol="STOCK_GROWTH")
    fy26["valuation"]["scenarios"]["base"]["driver_label"] = "FY2026 EPS"
    fy26_content, _, _ = d.validate_dossier(d.parse_content_dict(fy26))
    fy26_live = d.evaluate_dossier_live(
        fy26_content,
        _facts_snapshot("STOCK_GROWTH", estimates_source="yahoo · 非官方"),
        as_of="2026-12-01",
        earnings_since_research=False,
        price_at_publish=142.30,
    )
    assert fy26_live.consensus_gap is not None
    assert fy26_live.consensus_gap.consensus == 6.80
    assert fy26_live.consensus_gap.source == "yahoo · 非官方"

    # 3. Offline faded_dcf monotonicity rejects inverted driver_value even without live facts
    bad_dcf = _sample_payload(symbol="STOCK_GROWTH")
    bad_dcf["valuation"] = {
        "method": "faded_dcf",
        "target_horizon": "2027-11-30",
        "capital_structure": "live",
        "pinned": None,
        "scenarios": {
            "bear": {
                "probability": 0.25,
                "multiple": 5.0,
                "driver_value": 900.0,
                "driver_label": "FCF",
                "narrative": "Bear case.",
            },
            "base": {
                "probability": 0.50,
                "multiple": 10.0,
                "driver_value": 500.0,
                "driver_label": "FCF",
                "narrative": "Base case.",
            },
            "bull": {
                "probability": 0.25,
                "multiple": 15.0,
                "driver_value": 600.0,
                "driver_label": "FCF",
                "narrative": "Bull case.",
            },
        },
    }
    with pytest.raises(ValueError, match="基期 FCF"):
        d.validate_dossier(d.parse_content_dict(bad_dcf))

    # 4. state=fresh must NOT include a dossier with an overdue manual trigger
    manual_due = _sample_payload(symbol="STOCK_MANUAL")
    manual_due["triggers"][3]["check"]["check_by"] = "2026-11-25"
    assert client.put("/api/valuation/dossiers/STOCK_MANUAL", json=manual_due).status_code == 201
    fresh_list = client.get("/api/valuation/dossiers?state=fresh&as_of=2026-12-01").json()["items"]
    due_list = client.get("/api/valuation/dossiers?state=review_due&as_of=2026-12-01").json()[
        "items"
    ]
    assert all(it["symbol"] != "STOCK_MANUAL" for it in fresh_list)
    assert any(it["symbol"] == "STOCK_MANUAL" for it in due_list)

    # 5. Concurrent identical PUTs never create duplicate versions (one 201, rest 200 -> max v1)
    p1 = _sample_payload(symbol="STOCK_RACE")

    def _put_same(_: int) -> int:
        with TestClient(app) as tc:
            return tc.put("/api/valuation/dossiers/STOCK_RACE", json=p1).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        same_codes = list(pool.map(_put_same, range(4)))
    assert same_codes.count(201) == 1
    assert same_codes.count(200) == 3
    versions_after_same = client.get("/api/valuation/dossiers/STOCK_RACE/versions").json()[
        "versions"
    ]
    assert len(versions_after_same) == 1

    # 6. Concurrent conflicting PUTs with If-Match: "1": exactly one 201 (v2), rest 412 (no v3!)
    def _put_conflict(idx: int) -> int:
        mut = copy.deepcopy(p1)
        mut["title"] = f"Concurrent update {idx}"
        with TestClient(app) as tc:
            return tc.put(
                "/api/valuation/dossiers/STOCK_RACE",
                json=mut,
                headers={"If-Match": '"1"'},
            ).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        conflict_codes = list(pool.map(_put_conflict, range(4)))
    assert conflict_codes.count(201) == 1
    assert conflict_codes.count(412) == 3
    versions_after_conflict = client.get("/api/valuation/dossiers/STOCK_RACE/versions").json()[
        "versions"
    ]
    assert [(v["version"], v["status"]) for v in versions_after_conflict] == [
        (2, "active"),
        (1, "superseded"),
    ]
    # Verify partial unique index exists on disk
    conn = db.connect(db_file, readonly=True)
    idx_row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' "
        "AND name='idx_valuation_dossiers_one_active'"
    ).fetchone()
    conn.close()
    assert idx_row is not None
