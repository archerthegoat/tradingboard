"""Offline tests for v3.0 PR-1: Shiller CAPE/ERP, AAA10Y/BAA_AAA, pure-domain point-in-time
sector/industry SEC fundamental aggregates, and backward-compatible `EventSpec.target_symbol`."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.actions.refresh import refresh_catchup, refresh_shiller
from app.cli import main as cli_main
from app.cli import schemas as cli_schemas
from app.data import fred, freshness, shiller, store
from app.db import connect
from app.deps import get_now
from app.domain import calendar as cal_domain
from app.domain import edgar_facts as ef
from app.domain import events as ev
from app.domain import events_validation as ev_val
from app.domain import sector_fundamentals as sec_fund
from app.domain.bars import Bar
from app.main import app
from app.screens import events as events_screen
from app.screens import memo

NOW = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)

SHILLER_SAMPLE_CSV = (
    "Date,SP500,Dividend,Earnings,Consumer Price Index,Long Interest Rate,"
    "Real Price,Real Dividend,Real Earnings,PE10\n"
    "1871-01-01,4.44,0.26,0.4,12.46,5.32,120.38,7.05,10.85,\n"
    "2026-08-01,7711.32,,,334.98,4.68,7779.45,,,41.09\n"
    "2026-09-01,7669.41,,,336.94,4.99,7692.16,,,40.34\n"
    "2026-10-01,7726.69,,,337.51,5.13,7736.50,,,40.27\n"
    "2026-11-01,7390.20,,,337.80,4.97,7393.33,,,38.37\n"
)


def _trading_days(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _quarter_facts(
    sym: str,
    quarters: list[tuple[str, str, str, float, float, float, float, float, float, float, float]],
    *,
    accn_prefix: str = "0001",
) -> list[ef.FinancialFact]:
    """Build synthetic SEC 10-Q facts.

    Tuple per quarter:
    `(start, end, filed, revenue, gross_profit, op_inc, da, net_income, shares, debt, equity)`
    with `cash = debt * 0.25 -> net_debt = debt * 0.75`.
    """
    facts: list[ef.FinancialFact] = []
    for idx, (s, e, f, rev, gp, op_i, da, ni, sh, debt, eq) in enumerate(quarters, start=1):
        accn = f"{accn_prefix}-{idx:06d}"
        cash = debt * 0.25
        for concept, val, unit, st in (
            ("Revenues", rev, "USD", s),
            ("GrossProfit", gp, "USD", s),
            ("OperatingIncomeLoss", op_i, "USD", s),
            ("DepreciationAndAmortization", da, "USD", s),
            ("NetIncomeLoss", ni, "USD", s),
            ("WeightedAverageNumberOfDilutedSharesOutstanding", sh, "shares", s),
            ("LongTermDebtNoncurrent", debt, "USD", ""),
            ("CashAndCashEquivalentsAtCarryingValue", cash, "USD", ""),
            ("StockholdersEquity", eq, "USD", ""),
        ):
            facts.append(
                ef.FinancialFact(
                    symbol=sym,
                    cik="0000000001",
                    taxonomy="us-gaap",
                    concept=concept,
                    start_date=st,
                    end_date=e,
                    value=val,
                    unit=unit,
                    form="10-Q",
                    accn=accn,
                    filed=f,
                )
            )
    return facts


# ---------------------------------------------------------------------------
# 1. Shiller CAPE parser, refresh idempotency, freshness, & monthly_next_15th
# ---------------------------------------------------------------------------


def test_shiller_parse_csv_and_refresh_idempotency_and_failure_preservation():
    pts = shiller.parse_csv(SHILLER_SAMPLE_CSV)
    assert pts == [
        ("2026-08-01", 41.09),
        ("2026-09-01", 40.34),
        ("2026-10-01", 40.27),
        ("2026-11-01", 38.37),
    ]

    with pytest.raises(ValueError, match="header|PE10"):
        shiller.parse_csv("<html>503 Service Unavailable</html>")
    with pytest.raises(ValueError, match="valid PE10"):
        shiller.parse_csv("Date,PE10\n2026-01-01,\n2026-02-01,-5.0\n")

    conn = connect(":memory:")
    try:
        # Pre-seed an older 1990 point that MUST survive append-only upsert.
        store.upsert_series(conn, shiller.SERIES_KEY, [("1990-01-01", 17.5)], "shiller", "t0")
        conn.commit()

        calls = 0

        def handler(_req: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, text=SHILLER_SAMPLE_CSV)

        with httpx.Client(
            base_url="https://shiller.test", transport=httpx.MockTransport(handler)
        ) as c:
            r1 = refresh_shiller(conn, c, NOW)
            assert len(r1) == 1
            assert (r1[0].symbol, r1[0].status, r1[0].new_bars) == ("SPX_CAPE", "updated", 4)
            assert calls == 1

            stored = store.get_series(conn, shiller.SERIES_KEY)
            assert stored[0] == ("1990-01-01", 17.5)
            assert stored[-1] == ("2026-11-01", 38.37)

            # Second call on 2026-12-07 skips HTTP (2026-11-01 >= expected 2026-10-01).
            r2 = refresh_shiller(conn, c, NOW)
            assert (r2[0].status, r2[0].new_bars, calls) == ("unchanged", 0, 1)

        # Network failure is non_blocking and preserves existing rows.
        with httpx.Client(
            base_url="https://shiller.test",
            transport=httpx.MockTransport(lambda _r: httpx.Response(503)),
        ) as bad_c:
            r_fail = refresh_shiller(conn, bad_c, NOW, force=True)
            assert r_fail[0].status == "failed"
            assert r_fail[0].non_blocking is True
            assert len(store.get_series(conn, shiller.SERIES_KEY)) == 5

        # Freshness evaluates SPX_CAPE as `ok` when >= expected monthly release.
        snap = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        sh_item = next(it for it in snap.all_items if it.key == "SPX_CAPE")
        assert sh_item.group == "macro"
        assert sh_item.state == "ok"
    finally:
        conn.close()


def test_monthly_next_15th_and_spx_erp_strict_zero_lookahead():
    # 2026-10-01 -> 2026-11-15 (Sunday) -> Monday 2026-11-16.
    assert cal_domain.available_on("2026-10-01", "monthly_next_15th") == "2026-11-16"
    assert cal_domain.available_on("2026-11-01", "monthly_next_15th") == "2026-12-15"
    assert cal_domain.available_on("2026-12-01", "monthly_next_15th") == "2027-01-15"
    assert cal_domain.expected_obs_date("2026-12-07", "monthly_next_15th") == "2026-10-01"
    assert cal_domain.expected_obs_date("2026-12-15", "monthly_next_15th") == "2026-11-01"

    cape_base = [
        ("2026-09-01", 25.0),  # avail 2026-10-15 -> earnings yield = 4.0%
        ("2026-10-01", 40.0),  # avail 2026-11-16 -> earnings yield = 2.5%
    ]
    real10y = [
        ("2026-11-12", 2.0),  # t1 avail 2026-11-13 -> sees only 2026-09-01 (4.0 - 2.0 = 2.0)
        ("2026-11-13", 2.0),  # t1 avail 2026-11-16 -> sees 2026-10-01 (2.5 - 2.0 = 0.5)
        ("2026-12-04", 1.8),  # t1 avail 2026-12-07 -> sees 2026-10-01 (2.5 - 1.8 = 0.7)
    ]
    erp_base = ev.compute_point_in_time_spx_erp(cape_base, real10y)
    assert erp_base == [
        ("2026-11-12", 2.0),
        ("2026-11-13", 0.5),
        ("2026-12-04", 0.7),
    ]

    # Mutating future 2026-11-01 and 2026-12-01 CAPE (not yet causally available on 2026-12-07)
    # MUST NOT alter a single ERP point <= 2026-12-04!
    cape_mutated = [*cape_base, ("2026-11-01", 99.0), ("2026-12-01", 5.0)]
    erp_mutated = ev.compute_point_in_time_spx_erp(cape_mutated, real10y)
    assert erp_mutated == erp_base

    # Live prompt freshness: 2026-10-01 is fresh on 2026-12-07; 2026-09-01 -> data_incomplete.
    spec = ev.EventSpec(
        key="cape_high",
        name="高估值警戒",
        rationale="CAPE 过高压缩长期真实回报",
        conditions=(ev.EventCondition(kind="value", reading="SPX_CAPE", op="ge", threshold=35.0),),
        gate=ev.GateConfig(),
        prompt_active="估值高位状态",
        prompt_inactive="估值正常状态",
    )
    live_ok = ev.evaluate_live_prompt(
        spec,
        as_of="2026-12-07",
        series={"SPX_CAPE": cape_mutated},
        cadences={"SPX_CAPE": "monthly"},
        avail_rules={"SPX_CAPE": "monthly_next_15th"},
    )
    assert live_ok.status == "triggered"
    assert live_ok.data_as_of == "2026-10-01"

    live_stale = ev.evaluate_live_prompt(
        spec,
        as_of="2026-12-07",
        series={"SPX_CAPE": [("2026-09-01", 40.0)]},
        cadences={"SPX_CAPE": "monthly"},
        avail_rules={"SPX_CAPE": "monthly_next_15th"},
    )
    assert live_stale.status == "data_incomplete"


def test_aaa10y_and_baa_aaa_registry_and_t1_causal_guard():
    assert "AAA10Y" in fred.SPECS
    assert fred.SPECS["AAA10Y"].events_eligible is True
    assert fred.SPECS["AAA10Y"].avail_rule == "t1"
    series_keys, _ = events_screen.catalog_keys()
    assert {"AAA10Y", "BAA_AAA", "SPX_CAPE", "SPX_ERP"} <= series_keys
    assert "SECTOR_PE:SMH" in series_keys
    assert "SECTOR_DEBT_EQUITY:SMH" in series_keys
    assert "SECTOR_NET_DEBT_EBITDA:SMH" in series_keys
    assert "SECTOR_GROSS_MARGIN:SMH" in series_keys


# ---------------------------------------------------------------------------
# 2. Pure-domain sector/industry SEC fundamental aggregates
# ---------------------------------------------------------------------------


def test_sector_fundamentals_exact_math_coverage_gate_and_zero_lookahead():
    # Build 4 quarters ending 2024-09-30 (filed 2024-11-01) for 10 synthetic semi stocks.
    q4_sched = [
        ("2023-10-01", "2023-12-31", "2024-02-01"),
        ("2024-01-01", "2024-03-31", "2024-05-01"),
        ("2024-04-01", "2024-06-30", "2024-08-01"),
        ("2024-07-01", "2024-09-30", "2024-11-01"),
    ]
    constituents = [f"SEMI{i:02d}" for i in range(1, 11)]
    cal = ["2024-10-31", "2024-11-01", "2024-11-04", "2025-06-02"]  # 2025-06-02 is >210d stale

    facts_by_sym: dict[str, list[ef.FinancialFact]] = {}
    bars_by_sym: dict[str, list[Bar]] = {}
    # Seed 7 out of 10 stocks (= exactly 70% coverage -> passes gate).
    # Each stock: quarterly rev=100, gp=60, op_inc=30, da=10 -> EBITDA=40, ni=25 -> TTM rev=400,
    # TTM gp=240, TTM EBITDA=160, TTM ni=100; shares=10, close=200 -> mcap=2000;
    # debt=400, cash=100 -> net_debt=300, equity=800.
    # Exact aggregates:
    #   PE = (7*2000) / (7*100) = 20.0
    #   Debt/Equity = (7*400) / (7*800) = 0.5
    #   NetDebt/EBITDA = (7*300) / (7*160) = 1.875
    #   GrossMargin = (7*240) / (7*400) * 100 = 60.0%
    for sym in constituents[:7]:
        rows = [
            (s, e, f, 100.0, 60.0, 30.0, 10.0, 25.0, 10.0, 400.0, 800.0) for s, e, f in q4_sched
        ]
        facts_by_sym[sym] = _quarter_facts(sym, rows)
        bars_by_sym[sym] = [Bar(d, 200.0, 202.0, 198.0, 200.0, 1_000_000.0) for d in cal]

    all_metrics = frozenset({"pe", "debt_equity", "net_debt_ebitda", "gross_margin"})
    res = sec_fund.compute_sector_fundamental_series(
        calendar=cal,
        constituents=constituents,
        bars_by_symbol=bars_by_sym,
        facts_by_symbol=facts_by_sym,
        metrics=all_metrics,
    )
    # 2024-10-31 has only 3Q (<4Q TTM) for income, while balance sheet has 3Q instant -> only DE ok?
    # Wait: on 2024-10-31 balance sheet Q3 (2024-06-30, filed 2024-08-01) is fresh -> DE emitted!
    # On 2024-11-01 & 2024-11-04 ALL 4 metrics emitted with exact values.
    # On 2025-06-02 (245 days after 2024-09-30 > 210d) ALL metrics drop out due to staleness!
    assert dict(res["pe"]) == {"2024-11-01": 20.0, "2024-11-04": 20.0}
    assert dict(res["debt_equity"]) == {"2024-10-31": 0.5, "2024-11-01": 0.5, "2024-11-04": 0.5}
    assert dict(res["net_debt_ebitda"]) == {"2024-11-01": 1.875, "2024-11-04": 1.875}
    assert dict(res["gross_margin"]) == {"2024-11-01": 60.0, "2024-11-04": 60.0}

    # Drop to 6/10 (= 60% < 70% gate) -> ZERO emitted points!
    below_gate = sec_fund.compute_sector_fundamental_series(
        calendar=cal,
        constituents=constituents,
        bars_by_symbol=bars_by_sym,
        facts_by_symbol={k: v for k, v in facts_by_sym.items() if k != "SEMI07"},
        metrics=all_metrics,
    )
    assert all(len(pts) == 0 for pts in below_gate.values())

    # Zero-lookahead mutation: append a massive future Q5 filed on 2025-02-01 (10x earnings & debt)
    # and verify every single point on/before 2024-11-04 is bit-for-bit unchanged!
    facts_with_future = {
        sym: [
            *flist,
            *_quarter_facts(
                sym,
                [
                    (
                        "2024-10-01",
                        "2024-12-31",
                        "2025-02-01",
                        1000.0,
                        900.0,
                        600.0,
                        50.0,
                        500.0,
                        10.0,
                        9000.0,
                        100.0,
                    )
                ],
                accn_prefix="0009",
            ),
        ]
        for sym, flist in facts_by_sym.items()
    }
    res_future = sec_fund.compute_sector_fundamental_series(
        calendar=[*cal, "2025-02-03"],
        constituents=constituents,
        bars_by_symbol={
            s: [*b, Bar("2025-02-03", 200.0, 202.0, 198.0, 200.0, 1_000_000.0)]
            for s, b in bars_by_sym.items()
        },
        facts_by_symbol=facts_with_future,
        metrics=all_metrics,
        as_of="2024-11-04",
    )
    assert res_future == res


def test_sector_fundamentals_negative_aggregate_denominator_and_split_invariance():
    q4_sched = [
        ("2023-10-01", "2023-12-31", "2024-02-01"),
        ("2024-01-01", "2024-03-31", "2024-05-01"),
        ("2024-04-01", "2024-06-30", "2024-08-01"),
        ("2024-07-01", "2024-09-30", "2024-11-01"),
    ]
    # Negative net income, negative equity, negative EBITDA -> PE, DE, NetDebt/EBITDA all omitted.
    loss_facts = {
        "L1": _quarter_facts(
            "L1",
            [
                (s, e, f, 100.0, 40.0, -30.0, 5.0, -20.0, 10.0, 500.0, -100.0)
                for s, e, f in q4_sched
            ],
        )
    }
    loss_bars = {"L1": [Bar("2024-11-01", 50.0, 51.0, 49.0, 50.0, 1_000_000.0)]}
    res_loss = sec_fund.compute_sector_fundamental_series(
        calendar=["2024-11-01"],
        constituents=["L1"],
        bars_by_symbol=loss_bars,
        facts_by_symbol=loss_facts,
        metrics=frozenset({"pe", "debt_equity", "net_debt_ebitda", "gross_margin"}),
    )
    assert res_loss["pe"] == []
    assert res_loss["debt_equity"] == []
    assert res_loss["net_debt_ebitda"] == []
    assert res_loss["gross_margin"] == [("2024-11-01", 40.0)]

    # ASC 260 4:1 split invariance: shares reported as 10 pre-split, restated to 40 in 2025
    # across 2 comparative periods -> split-adj close=50 -> mcap=50*40=2000 -> PE=20.0.
    split_facts = _quarter_facts(
        "S1",
        [(s, e, f, 100.0, 60.0, 30.0, 10.0, 25.0, 10.0, 400.0, 800.0) for s, e, f in q4_sched],
    )
    for s, e in (("2024-04-01", "2024-06-30"), ("2024-07-01", "2024-09-30")):
        split_facts.append(
            ef.FinancialFact(
                symbol="S1",
                cik="0000000001",
                taxonomy="us-gaap",
                concept="WeightedAverageNumberOfDilutedSharesOutstanding",
                start_date=s,
                end_date=e,
                value=40.0,
                unit="shares",
                form="10-Q",
                accn="0002-000001",
                filed="2025-05-01",
            )
        )
    split_bars = {"S1": [Bar("2024-11-01", 50.0, 51.0, 49.0, 50.0, 1_000_000.0)]}
    res_split = sec_fund.compute_sector_fundamental_series(
        calendar=["2024-11-01"],
        constituents=["S1"],
        bars_by_symbol=split_bars,
        facts_by_symbol={"S1": split_facts},
        metrics=frozenset({"pe"}),
    )
    assert res_split["pe"] == [("2024-11-01", 20.0)]


# ---------------------------------------------------------------------------
# 3. Backward-compatible EventSpec.target_symbol & end-to-end API/CLI
# ---------------------------------------------------------------------------


def test_event_spec_target_symbol_hash_compat_and_survivor_warning():
    base_spec = ev.EventSpec(
        key="vix_spike",
        name="VIX 飙升",
        rationale="恐慌冲击后均值回归",
        conditions=(ev.EventCondition(kind="value", reading="VIX", op="ge", threshold=25.0),),
        gate=ev.GateConfig(),
        prompt_active="恐慌高位",
        prompt_inactive="恐慌正常",
    )
    # Default target_symbol == "SPX" omits "target_symbol" from semantic_spec_dict (hash parity).
    sem_spx = ev.semantic_spec_dict(base_spec)
    assert "target_symbol" not in sem_spx
    legacy_hash = ev_val.canonical_spec_hash(sem_spx)
    assert ev.compute_spec_hash(base_spec) == legacy_hash

    smh_spec = ev.EventSpec(
        key="vix_spike",
        name="VIX 飙升",
        rationale="恐慌冲击后半导体反弹",
        conditions=base_spec.conditions,
        gate=base_spec.gate,
        prompt_active="恐慌高位",
        prompt_inactive="恐慌正常",
        target_symbol="smh",
    )
    validated_smh = ev.validate_spec(smh_spec, allowed_targets=frozenset({"SPX", "SMH"}))
    assert validated_smh.target_symbol == "SMH"
    assert ev.semantic_spec_dict(validated_smh)["target_symbol"] == "SMH"
    assert ev.compute_spec_hash(validated_smh) != legacy_hash

    # Plateau variants preserve target_symbol.
    variants = ev._build_plateau_specs(validated_smh)
    assert variants
    assert all(v[6].target_symbol == "SMH" for v in variants)

    # Unknown target rejected cleanly.
    with pytest.raises(ValueError, match="target_symbol"):
        ev.validate_spec(
            ev.EventSpec(
                key="bad_t",
                name="bad",
                rationale="r",
                conditions=base_spec.conditions,
                gate=base_spec.gate,
                prompt_active="有效",
                prompt_inactive="正常",
                target_symbol="NOT_A_TARGET",
            ),
            allowed_targets=frozenset({"SPX", "SMH"}),
        )

    # Backtesting a SECTOR_PE:* condition attaches SURVIVOR_BIAS_WARNING & target_symbol.
    days = _trading_days(date(2020, 1, 2), 180)
    smh_prices = [(d, 100.0 + i * 0.5) for i, d in enumerate(days)]
    spx_prices = [(d, 3000.0 - i * 1.0) for i, d in enumerate(days)]
    sector_pe = [(d, 35.0 if i < 60 else 20.0) for i, d in enumerate(days)]
    pe_spec = ev.EventSpec(
        key="smh_pe_high",
        name="半导体整体高PE",
        rationale="半导体估值极端高位",
        conditions=(
            ev.EventCondition(kind="value", reading="SECTOR_PE:SMH", op="ge", threshold=30.0),
        ),
        gate=ev.GateConfig(),
        prompt_active="半导体估值高位",
        prompt_inactive="半导体估值正常",
        target_symbol="SMH",
    )
    rep_smh = ev.backtest_event(
        pe_spec,
        benchmark_prices=smh_prices,
        series={"SECTOR_PE:SMH": sector_pe},
        as_of=days[-1],
    )
    assert rep_smh.target_symbol == "SMH"
    assert sec_fund.SURVIVOR_BIAS_WARNING in rep_smh.overfitting_warnings
    h63_smh = next(h for h in rep_smh.horizons if h.horizon_days == 63)
    assert (
        h63_smh.triggered.median_return_pct is not None and h63_smh.triggered.median_return_pct > 0
    )

    rep_spx = ev.backtest_event(
        ev.EventSpec(
            key="spx_pe_high",
            name="半导体高PE看标普",
            rationale="对照 SPX 基准",
            conditions=pe_spec.conditions,
            gate=pe_spec.gate,
            prompt_active="半导体估值高位",
            prompt_inactive="半导体估值正常",
            target_symbol="SPX",
        ),
        benchmark_prices=spx_prices,
        series={"SECTOR_PE:SMH": sector_pe},
        as_of=days[-1],
    )
    h63_spx = next(h for h in rep_spx.horizons if h.horizon_days == 63)
    assert (
        h63_spx.triggered.median_return_pct is not None and h63_spx.triggered.median_return_pct < 0
    )


def test_events_api_and_cli_support_target_symbol_and_sector_pe(
    tmp_path: Path, monkeypatch, capsys
):
    db_path = tmp_path / "events-v3.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    # Point SMH proxy to 2 synthetic US-GAAP stocks so coverage >= 70% is deterministic.
    monkeypatch.setattr(events_screen, "INDUSTRY_PROXY_MEMBERS", {"SMH": ("CHIP1", "CHIP2")})
    memo.clear()

    days = _trading_days(date(2020, 1, 2), 300)
    conn = connect(db_path)
    try:
        store.upsert_instrument(conn, "SPX", "index", "S&P 500")
        store.upsert_instrument(conn, "SMH", "etf", "Semiconductor")
        store.upsert_instrument(conn, "SPY", "etf", "SPY")
        store.upsert_instrument(conn, "VIX", "index", "VIX")
        store.upsert_bars(
            conn,
            "SPX",
            [
                Bar(d, 3000.0 - i * 0.5, 3005.0, 2995.0, 3000.0 - i * 0.5, 1e6)
                for i, d in enumerate(days)
            ],
            "synthetic",
            "t0",
        )
        store.upsert_bars(
            conn,
            "SMH",
            [
                Bar(d, 100.0 + i * 0.8, 101.0 + i * 0.8, 99.0 + i * 0.8, 100.0 + i * 0.8, 1e6)
                for i, d in enumerate(days)
            ],
            "synthetic",
            "t0",
        )
        store.upsert_bars(
            conn,
            "SPY",
            [Bar(d, 300.0, 301.0, 299.0, 300.0, 1e6) for d in days],
            "synthetic",
            "t0",
        )
        store.upsert_bars(
            conn,
            "VIX",
            [Bar(d, 20.0, 21.0, 19.0, 20.0, None) for d in days],
            "synthetic",
            "t0",
        )
        store.upsert_series(
            conn, "SPX_CAPE", [("2019-11-01", 30.0), ("2020-01-01", 32.0)], "shiller", "t0"
        )
        store.upsert_series(conn, "REAL10Y", [(d, 1.0) for d in days], "fred", "t0")
        store.upsert_series(conn, "BAA10Y", [(d, 2.2) for d in days], "fred", "t0")
        store.upsert_series(conn, "AAA10Y", [(d, 1.1) for d in days], "fred", "t0")

        q_sched = [
            ("2019-01-01", "2019-03-31", "2019-05-01"),
            ("2019-04-01", "2019-06-30", "2019-08-01"),
            ("2019-07-01", "2019-09-30", "2019-11-01"),
            ("2019-10-01", "2019-12-31", "2020-02-01"),
            ("2020-01-01", "2020-03-31", "2020-05-01"),
            ("2020-04-01", "2020-06-30", "2020-08-01"),
            ("2020-07-01", "2020-09-30", "2020-11-01"),
            ("2020-10-01", "2020-12-31", "2021-02-01"),
        ]
        for sym in ("CHIP1", "CHIP2"):
            store.upsert_instrument(conn, sym, "stock", sym)
            store.upsert_bars(
                conn,
                sym,
                [Bar(d, 250.0, 252.0, 248.0, 250.0, 1e6) for d in days],
                "synthetic",
                "t0",
            )
            store.upsert_financial_facts(
                conn,
                _quarter_facts(
                    sym,
                    [
                        (s, e, f, 100.0, 65.0, 30.0, 10.0, 25.0, 10.0, 400.0, 800.0)
                        for s, e, f in q_sched
                    ],
                ),
            )
        conn.commit()
    finally:
        conn.close()

    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app) as client:
            listing = client.get("/api/events").json()
            assert "SMH" in listing["allowed_targets"]
            cat_keys = {item["key"] for item in listing["catalog"]}
            assert {"SPX_CAPE", "SPX_ERP", "AAA10Y", "BAA_AAA", "SECTOR_PE:SMH"} <= cat_keys

            payload = {
                "key": "smh_pe_test",
                "name": "半导体 PE 与估值",
                "rationale": "验证板块基本面与目标标的 SMH 回测",
                "target_symbol": "SMH",
                "conditions": [
                    {"kind": "value", "reading": "SECTOR_PE:SMH", "op": "ge", "threshold": 20.0},
                    {"kind": "value", "reading": "BAA_AAA", "op": "ge", "threshold": 1.0},
                ],
                "prompt_active": "半导体估值扩张状态",
                "prompt_inactive": "半导体估值正常状态",
            }
            created = client.post("/api/events", json=payload)
            assert created.status_code == 200, created.text
            ev_id = created.json()["id"]
            assert created.json()["definition"]["target_symbol"] == "SMH"

            bt = client.post(f"/api/events/{ev_id}/backtest")
            assert bt.status_code == 200, bt.text
            bt_rep = bt.json()["report"]
            assert bt_rep["target_symbol"] == "SMH"
            assert bt_rep["protocol_v2"]["target_symbol"] == "SMH"
            assert sec_fund.SURVIVOR_BIAS_WARNING in bt_rep["overfitting_warnings"]
            # Forward return on SMH (rising +0.8/day) MUST be positive (SPX fell -0.5/day).
            h63 = next(h for h in bt_rep["horizons"] if h["horizon_days"] == 63)
            assert h63["triggered"]["sample_count"] > 0
            assert h63["triggered"]["median_return_pct"] > 0

            # Invalid target_symbol rejected with HTTP 422.
            bad = client.post(
                "/api/events", json={**payload, "key": "bad", "target_symbol": "NOPE"}
            )
            assert bad.status_code == 422
    finally:
        app.dependency_overrides.clear()

    # CLI `tb event-backtest --spec` with target_symbol="SMH" passes schema validation.
    spec_file = tmp_path / "smh_event.json"
    spec_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    code = cli_main(
        ["event-backtest", "--spec", str(spec_file), "--format", "json", "--db", str(db_path)],
        now=NOW,
    )
    out, err = capsys.readouterr()
    assert (code, err) == (0, "")
    cli_payload = json.loads(out)
    assert cli_payload["data"]["report"]["target_symbol"] == "SMH"
    assert cli_payload["data"]["protocol_v2"]["target_symbol"] == "SMH"
    schema = cli_schemas.build_command_schema("event-backtest")
    assert "target_symbol" in schema["properties"]["data"]["properties"]["report"]["properties"]


def test_screener_api_and_cli_new_v3_quality_filters(tmp_path: Path, monkeypatch, capsys):
    import app.screens.momentum as momentum_screen_mod

    db_path = tmp_path / "screener-v3.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    monkeypatch.setattr(momentum_screen_mod, "_spx_members", lambda: ["PROFITCO", "LOSSCO"])
    monkeypatch.setattr(momentum_screen_mod, "BASKET_MEMBERS", {})
    monkeypatch.setattr(
        momentum_screen_mod,
        "_spx_sectors",
        lambda: {"PROFITCO": "XLK", "LOSSCO": "XLK"},
    )
    memo.clear()

    days = _trading_days(date(2025, 1, 2), 270)
    as_of = days[-1]
    conn = connect(db_path)
    try:
        store.upsert_instrument(conn, "SPY", "etf", "SPY")
        store.upsert_bars(
            conn,
            "SPY",
            [Bar(d, 500.0, 502.0, 498.0, 500.0, 5_000_000.0) for d in days],
            "synthetic",
            "t0",
        )
        for sym in ("PROFITCO", "LOSSCO"):
            store.upsert_instrument(conn, sym, "stock", sym)
            bars = [
                Bar(
                    d,
                    60.0 + 40.0 * i / (len(days) - 1),
                    61.0 + 40.0 * i / (len(days) - 1),
                    59.0 + 40.0 * i / (len(days) - 1),
                    60.0 + 40.0 * i / (len(days) - 1),
                    1_000_000.0,
                )
                for i, d in enumerate(days)
            ]
            store.upsert_bars(conn, sym, bars, "synthetic", "t0")

        as_of_dt = date.fromisoformat(as_of)
        ends: list[date] = [as_of_dt - timedelta(days=40)]
        for _ in range(7):
            ends.append(ends[-1] - timedelta(days=91))
        ends.reverse()
        sched8 = [
            (
                (ends[0] - timedelta(days=90)).isoformat()
                if idx == 0
                else (ends[idx - 1] + timedelta(days=1)).isoformat(),
                e.isoformat(),
                (as_of_dt - timedelta(days=10)).isoformat()
                if idx == 7
                else (e + timedelta(days=25)).isoformat(),
            )
            for idx, e in enumerate(ends)
        ]
        # PROFITCO: rev +25% YoY, GM 60%, NI +4B, mcap 100B -> PE=25x; LOSSCO: NI -1B.
        for sym, ni_q in (("PROFITCO", 1.0e9), ("LOSSCO", -0.25e9)):
            facts: list[ef.FinancialFact] = []
            for idx, (s, e, f) in enumerate(sched8, start=1):
                rev = 2.0e9 if idx <= 4 else 2.5e9
                gp = rev * 0.60
                accn = f"0003-{idx:04d}"
                for concept, val, unit in (
                    ("Revenues", rev, "USD"),
                    ("GrossProfit", gp, "USD"),
                    ("NetIncomeLoss", ni_q, "USD"),
                    ("NetCashProvidedByUsedInOperatingActivities", 1.2e9, "USD"),
                    ("WeightedAverageNumberOfDilutedSharesOutstanding", 1.0e9, "shares"),
                ):
                    facts.append(
                        ef.FinancialFact(
                            symbol=sym,
                            cik="0000000001",
                            taxonomy="us-gaap",
                            concept=concept,
                            start_date=s,
                            end_date=e,
                            value=val,
                            unit=unit,
                            form="10-Q",
                            accn=accn,
                            filed=f,
                        )
                    )
            store.upsert_financial_facts(conn, facts)
        conn.commit()
    finally:
        conn.close()

    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app) as client:
            resp = client.get(
                "/api/screens/momentum",
                params={
                    "min_market_cap": 10e9,
                    "require_positive_ocf": "true",
                    "require_positive_net_income": "true",
                    "min_revenue_yoy_pct": 15.0,
                    "min_gross_margin_pct": 50.0,
                    "max_ttm_pe": 40.0,
                },
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert [c["symbol"] for c in body["candidates"]] == ["PROFITCO"]
            cand = body["candidates"][0]
            assert cand["ttm_pe"] == pytest.approx(25.0, abs=0.1)
            assert cand["revenue_yoy_pct"] == pytest.approx(25.0, abs=0.1)
            assert cand["gross_margin_pct"] == pytest.approx(60.0, abs=0.1)
            assert cand["ttm_net_income"] == pytest.approx(4e9, rel=1e-6)
    finally:
        app.dependency_overrides.clear()

    code = cli_main(
        [
            "momentum",
            "scan",
            "--min-market-cap",
            "10000000000",
            "--require-positive-ocf",
            "--require-positive-net-income",
            "--min-revenue-yoy",
            "15",
            "--min-gross-margin",
            "50",
            "--max-ttm-pe",
            "40",
            "--format",
            "json",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out, err = capsys.readouterr()
    assert (code, err) == (0, "")
    payload = json.loads(out)
    assert [c["symbol"] for c in payload["data"]["candidates"]] == ["PROFITCO"]
    assert payload["data"]["params"]["require_positive_net_income"] is True
    assert payload["data"]["params"]["max_ttm_pe"] == 40.0


def test_shiller_sla_non_blocking_record_errors_and_catchup_healing(tmp_path: Path):
    db_path = tmp_path / "shiller-sla.sqlite"
    conn = connect(db_path)
    try:
        dec16 = datetime(2026, 12, 16, 22, 0, tzinfo=UTC)
        days = _trading_days(date(2026, 9, 1), 80)
        days = [d for d in days if d <= "2026-12-16"]
        store.upsert_instrument(conn, "SPY", "etf", "SPY")
        store.upsert_bars(
            conn,
            "SPY",
            [Bar(d, 500.0, 501.0, 499.0, 500.0, 1e6) for d in days],
            "yahoo",
            "t0",
        )
        conn.commit()

        # 1. Failed Shiller fetch records source='shiller' & SLA_SHILLER_MONTHLY (65),
        # and NON_BLOCKING_SUPPLEMENTAL_KEYS keeps daily EOD has_sla_breach == False.
        fail_client = httpx.Client(
            base_url="https://shiller.test",
            transport=httpx.MockTransport(lambda req: httpx.Response(503, text="down")),
        )
        with fail_client as bad_c:
            r_fail = refresh_shiller(conn, bad_c, dec16)
        assert r_fail[0].status == "failed" and r_fail[0].non_blocking is True
        freshness.record_fetch_errors(conn, r_fail, dec16)
        conn.commit()
        rec = store.list_freshness(conn)[shiller.SERIES_KEY]
        assert rec["source"] == shiller.SOURCE
        assert rec["dataset_group"] == "macro"
        assert rec["sla_sessions"] == freshness.SLA_SHILLER_MONTHLY == 65
        snap_missing = freshness.evaluate_freshness(conn, dec16, include_spx=False)
        sh_item = next(it for it in snap_missing.all_items if it.key == shiller.SERIES_KEY)
        assert sh_item.state == "missing" and sh_item.source == shiller.SOURCE
        assert (
            freshness.has_sla_breach(
                snap_missing,
                check_groups=("macro",),
                exclude_keys=(
                    freshness.NON_BLOCKING_SUPPLEMENTAL_KEYS
                    | frozenset(it.key for it in snap_missing.stale if it.key != shiller.SERIES_KEY)
                ),
            )
            is False
        )

        # 2. Seeded SPX_CAPE as_of='2026-10-01' checked on 2026-12-16 (1 day after 15th):
        # lag_sessions (~53) <= SLA_SHILLER_MONTHLY (65) -> state == 'ok' (no false-positive stale).
        store.upsert_series(conn, shiller.SERIES_KEY, [("2026-10-01", 40.27)], shiller.SOURCE, "t0")
        conn.execute("DELETE FROM dataset_freshness WHERE dataset_key = ?", (shiller.SERIES_KEY,))
        conn.commit()
        snap_grace = freshness.evaluate_freshness(conn, dec16, include_spx=False)
        sh_grace = next(it for it in snap_grace.all_items if it.key == shiller.SERIES_KEY)
        assert sh_grace.state == "ok"
        assert sh_grace.lag_sessions is not None and sh_grace.lag_sessions <= 65

        # 3. `refresh_catchup` heals SPX_CAPE when behind expected monthly release (2026-11-01).
        ok_shiller = httpx.Client(
            base_url="https://shiller.test",
            transport=httpx.MockTransport(lambda req: httpx.Response(200, text=SHILLER_SAMPLE_CSV)),
        )
        with ok_shiller as sh_c:
            cu_res = refresh_catchup(
                conn,
                None,
                None,
                None,
                None,
                dec16,
                shiller_http=sh_c,
            )
        assert any(r.symbol == shiller.SERIES_KEY and r.status == "updated" for r in cu_res)
        assert store.get_series(conn, shiller.SERIES_KEY)[-1] == ("2026-11-01", 38.37)

        # 4. Stale SPX_CAPE (> 65 sessions old) is marked stale and healed by `refresh_catchup`.
        conn.execute("DELETE FROM series_points WHERE series = ?", (shiller.SERIES_KEY,))
        store.upsert_series(conn, shiller.SERIES_KEY, [("2026-06-01", 35.0)], shiller.SOURCE, "t0")
        conn.commit()
        snap_stale = freshness.evaluate_freshness(conn, dec16, include_spx=False)
        sh_stale = next(it for it in snap_stale.all_items if it.key == shiller.SERIES_KEY)
        assert sh_stale.state == "stale"
        with httpx.Client(
            base_url="https://shiller.test",
            transport=httpx.MockTransport(lambda req: httpx.Response(200, text=SHILLER_SAMPLE_CSV)),
        ) as sh_c2:
            cu_heal = refresh_catchup(conn, None, None, None, None, dec16, shiller_http=sh_c2)
        assert any(r.symbol == shiller.SERIES_KEY and r.status == "updated" for r in cu_heal)
        snap_healed = freshness.evaluate_freshness(conn, dec16, include_spx=False)
        sh_healed = next(it for it in snap_healed.all_items if it.key == shiller.SERIES_KEY)
        assert sh_healed.state == "ok" and sh_healed.as_of == "2026-11-01"
    finally:
        conn.close()


def test_custom_basket_target_symbol_and_live_target_freshness(tmp_path: Path):
    db_path = tmp_path / "basket-live.sqlite"
    conn = connect(db_path)
    try:
        days = _trading_days(date(2025, 1, 2), 90)
        as_of = days[-1]
        for sym, kind in (
            ("SPX", "index"),
            ("SPY", "etf"),
            ("VIX", "index"),
            ("MU", "stock"),
            ("WDC", "stock"),
            ("STX", "stock"),
            ("SMH", "etf"),
        ):
            store.upsert_instrument(conn, sym, kind, sym)
        store.upsert_bars(
            conn,
            "SPX",
            [Bar(d, 5000.0, 5010.0, 4990.0, 5000.0, 1e6) for d in days],
            "synthetic",
            "t0",
        )
        store.upsert_bars(
            conn,
            "SPY",
            [Bar(d, 500.0, 501.0, 499.0, 500.0, 1e6) for d in days],
            "synthetic",
            "t0",
        )
        store.upsert_bars(
            conn,
            "VIX",
            [Bar(d, 30.0, 31.0, 29.0, 30.0, None) for d in days],
            "synthetic",
            "t0",
        )
        # Seed MEM constituents WITHOUT calling materialize_baskets -> no daily_bars row for 'MEM'.
        for idx_m, mem_sym in enumerate(("MU", "WDC", "STX")):
            store.upsert_bars(
                conn,
                mem_sym,
                [
                    Bar(
                        d,
                        100.0 + i * (1.0 + idx_m * 0.2),
                        101.0 + i * (1.0 + idx_m * 0.2),
                        99.0 + i * (1.0 + idx_m * 0.2),
                        100.0 + i * (1.0 + idx_m * 0.2),
                        1e6,
                    )
                    for i, d in enumerate(days)
                ],
                "synthetic",
                "t0",
            )
        conn.commit()

        # 1. Custom basket target synthesizes from member bars; unloaded non-SPX target returns [].
        inputs_mem = events_screen.load_event_inputs(conn, target_symbol="MEM")
        mem_bench = inputs_mem.benchmark_for("MEM")
        assert len(mem_bench) == len(days)
        assert mem_bench[-1][1] > mem_bench[0][1]
        assert inputs_mem.benchmark_for("SMH") == []

        # 2. evaluate_live_prompt with as_of=None names target_symbol, not hardcoded SPX.
        smh_spec = ev.EventSpec(
            key="smh_vix_spike",
            name="半导体恐慌监测",
            rationale="VIX >= 25 时关注半导体",
            conditions=(ev.EventCondition(kind="value", reading="VIX", op="ge", threshold=25.0),),
            gate=ev.GateConfig(),
            prompt_active="半导体恐慌窗口触发",
            prompt_inactive="半导体恐慌未触发",
            target_symbol="SMH",
        )
        live_none = ev.evaluate_live_prompt(smh_spec, as_of=None, series={"VIX": []})
        assert live_none.status == "data_incomplete"
        assert live_none.lagging_readings == ("SMH(缺失)",)
        assert "SMH" in live_none.prompt

        # 3. Published SMH event with 0 SMH bars MUST evaluate as data_incomplete (never triggered).
        spec_dict = ev.spec_to_dict(smh_spec)
        spec_hash = ev.compute_spec_hash(smh_spec)
        ev_row = store.insert_event_version(
            conn,
            key=smh_spec.key,
            definition_json=json.dumps(spec_dict),
            updated_at="2026-01-01T00:00:00Z",
        )
        ev_id = int(ev_row["id"])
        store.save_event_backtest(
            conn,
            event_id=ev_id,
            report_json=json.dumps({"events_version": ev.EVENTS_VERSION, "horizons": []}),
            updated_at="2026-01-01T00:00:00Z",
        )
        store.set_event_status(
            conn,
            event_id=ev_id,
            status="published",
            updated_at="2026-01-01T00:00:00Z",
        )
        store.insert_event_trial(
            conn,
            fields={
                "created_at": "2026-01-01T00:00:00Z",
                "events_version": ev.EVENTS_VERSION,
                "spec_hash": spec_hash,
                "spec_json": json.dumps(spec_dict),
                "hypothesis_family": "volatility",
                "mode": "promote_check",
                "actor": "human",
                "actor_id": "test",
                "event_id": ev_id,
                "data_fingerprint": "fp-smh",
                "dev_start": days[0],
                "dev_end": days[40],
                "oos_start": days[41],
                "oos_end": days[-1],
                "primary_horizon": 63,
                "direction": 1,
                "n_episodes_dev": 12,
                "n_episodes_oos": 5,
                "stat_obs": 5.0,
                "p_value": 0.01,
                "n_perm": 200,
                "perm_seed": "42",
                "is_first_for_hash": 1,
                "fdr_m": 1,
                "fdr_threshold": ev_val.FDR_ALPHA,
                "fdr_pass": 1,
                "dev_pass": 1,
                "oos_pass": 1,
                "oos_peek_count": 1,
                "verdict": "promotable",
                "report_json": json.dumps(
                    {
                        "verdict": "promotable",
                        "spec_hash": spec_hash,
                        "mode": "promote_check",
                        "hypothesis_family": "volatility",
                    }
                ),
            },
        )
        conn.commit()
        assert store.verify_event_trial_chain(conn) == (True, [])

        prompts_missing = events_screen.evaluate_published_prompts(conn, as_of)
        assert len(prompts_missing) == 1
        assert prompts_missing[0].status == "data_incomplete"
        assert prompts_missing[0].triggered is False
        assert "SMH(缺失)" in prompts_missing[0].lagging_readings

        # Lagging SMH bars (stopped 5 days before as_of) -> data_incomplete with lagging date.
        lag_day = days[-6]
        store.upsert_bars(
            conn,
            "SMH",
            [Bar(d, 200.0, 201.0, 199.0, 200.0, 1e6) for d in days[:-5]],
            "synthetic",
            "t0",
        )
        conn.commit()
        prompts_lag = events_screen.evaluate_published_prompts(conn, as_of)
        assert prompts_lag[0].status == "data_incomplete"
        assert prompts_lag[0].triggered is False
        assert f"SMH({lag_day})" in prompts_lag[0].lagging_readings

        # Fresh SMH bar on as_of -> triggered == True.
        store.upsert_bars(
            conn,
            "SMH",
            [Bar(d, 200.0, 201.0, 199.0, 200.0, 1e6) for d in days[-5:]],
            "synthetic",
            "t0",
        )
        conn.commit()
        prompts_ok = events_screen.evaluate_published_prompts(conn, as_of)
        assert prompts_ok[0].status == "triggered"
        assert prompts_ok[0].triggered is True
    finally:
        conn.close()


def test_sector_fundamentals_suppresses_cover_shares_on_or_before_jump_cutoff():
    # Unexplained 2:1 step jump between Q3 (2025-03-31) and Q4 (2025-06-30), followed by Q5
    # without diluted shares, plus a cover-page share count dated on Q3 (<= jump_cutoff).
    q_rows = [
        (
            "2024-07-01",
            "2024-09-30",
            "2024-11-01",
            100.0,
            60.0,
            25.0,
            10.0,
            20.0,
            10.0,
            50.0,
            200.0,
        ),
        (
            "2024-10-01",
            "2024-12-31",
            "2025-02-01",
            100.0,
            60.0,
            25.0,
            10.0,
            20.0,
            10.0,
            50.0,
            200.0,
        ),
        (
            "2025-01-01",
            "2025-03-31",
            "2025-05-01",
            100.0,
            60.0,
            25.0,
            10.0,
            20.0,
            10.0,
            50.0,
            200.0,
        ),
        # Unexplained 2x share jump in Q4 (10 -> 20) without ASC 260 restatement!
        (
            "2025-04-01",
            "2025-06-30",
            "2025-08-01",
            100.0,
            60.0,
            25.0,
            10.0,
            20.0,
            20.0,
            50.0,
            200.0,
        ),
    ]
    facts = _quarter_facts("JMP1", q_rows)
    # Add Q5 income without diluted shares so q_end becomes None, plus a pre-jump cover share fact.
    facts.extend(
        [
            ef.FinancialFact(
                symbol="JMP1",
                cik="0000000001",
                taxonomy="us-gaap",
                concept="Revenues",
                start_date="2025-07-01",
                end_date="2025-09-30",
                value=100.0,
                unit="USD",
                form="10-Q",
                accn="0001-25-q5",
                filed="2025-11-01",
            ),
            ef.FinancialFact(
                symbol="JMP1",
                cik="0000000001",
                taxonomy="us-gaap",
                concept="NetIncomeLoss",
                start_date="2025-07-01",
                end_date="2025-09-30",
                value=25.0,
                unit="USD",
                form="10-Q",
                accn="0001-25-q5",
                filed="2025-11-01",
            ),
            ef.FinancialFact(
                symbol="JMP1",
                cik="0000000001",
                taxonomy="dei",
                concept="EntityCommonStockSharesOutstanding",
                start_date="",
                end_date="2025-03-31",
                value=10.0,
                unit="shares",
                form="10-Q",
                accn="0001-25-cover-pre",
                filed="2025-05-01",
            ),
        ]
    )
    cal = ["2025-11-10"]
    bars = {"JMP1": [Bar("2025-11-10", 50.0, 51.0, 49.0, 50.0, 1e6)]}
    res = sec_fund.compute_sector_fundamental_series(
        calendar=cal,
        constituents=("JMP1",),
        bars_by_symbol=bars,
        facts_by_symbol={"JMP1": facts},
        metrics=frozenset({"pe"}),
    )
    assert res["pe"] == []


def test_list_financial_facts_for_symbols_concept_filter_preserves_multi_taxonomy():
    conn = connect(":memory:")
    try:
        rows = [
            ef.FinancialFact(
                symbol="SYN1",
                cik="0000000001",
                taxonomy="us-gaap",
                concept="Revenues",
                start_date="2025-01-01",
                end_date="2025-03-31",
                value=100.0,
                unit="USD",
                form="10-Q",
                accn="0001-1",
                filed="2025-05-01",
            ),
            ef.FinancialFact(
                symbol="SYN1",
                cik="0000000001",
                taxonomy="us-gaap",
                concept="AccountsReceivableNetCurrent",
                start_date="",
                end_date="2025-03-31",
                value=25.0,
                unit="USD",
                form="10-Q",
                accn="0001-1",
                filed="2025-05-01",
            ),
            ef.FinancialFact(
                symbol="SYN1",
                cik="0000000001",
                taxonomy="dei",
                concept=ef.COVER_PAGE_SHARES_CONCEPT,
                start_date="",
                end_date="2025-03-31",
                value=10.0,
                unit="shares",
                form="10-Q",
                accn="0001-1",
                filed="2025-05-01",
            ),
        ]
        store.upsert_financial_facts(conn, rows)

        all_map = store.list_financial_facts_for_symbols(conn, ["SYN1"])
        assert len(all_map["SYN1"]) == 3

        filtered = store.list_financial_facts_for_symbols(
            conn, ["SYN1"], concepts=ef.SCREENER_PIT_CONCEPTS
        )
        assert {f.concept for f in filtered["SYN1"]} == {
            "Revenues",
            ef.COVER_PAGE_SHARES_CONCEPT,
        }
        assert {f.taxonomy for f in filtered["SYN1"]} == {"us-gaap", "dei"}
        assert store.list_financial_facts_for_symbols(conn, ["SYN1"], concepts=[]) == {}
    finally:
        conn.close()


def test_list_financial_facts_for_symbols_min_end_date_small_and_large_batches():
    conn = connect(":memory:")
    try:
        rows = [
            ef.FinancialFact(
                symbol="SYN0",
                cik="0000000001",
                taxonomy="us-gaap",
                concept="Revenues",
                start_date="2015-01-01",
                end_date="2015-12-31",
                value=10.0,
                unit="USD",
                form="10-K",
                accn="0001-old",
                filed="2016-02-01",
            ),
            ef.FinancialFact(
                symbol="SYN0",
                cik="0000000001",
                taxonomy="us-gaap",
                concept="Revenues",
                start_date="2025-01-01",
                end_date="2025-12-31",
                value=20.0,
                unit="USD",
                form="10-K",
                accn="0001-new",
                filed="2026-02-01",
            ),
        ]
        store.upsert_financial_facts(conn, rows)

        # Small batch (<= 50) with and without concepts
        s_all = store.list_financial_facts_for_symbols(conn, ["SYN0"], min_end_date="2022-01-01")
        assert [f.end_date for f in s_all["SYN0"]] == ["2025-12-31"]
        s_con = store.list_financial_facts_for_symbols(
            conn, ["SYN0"], concepts=["Revenues"], min_end_date="2022-01-01"
        )
        assert [f.end_date for f in s_con["SYN0"]] == ["2025-12-31"]

        # Large batch (> 50) with and without concepts
        big_syms = ["SYN0", *[f"PAD{i}" for i in range(60)]]
        b_all = store.list_financial_facts_for_symbols(conn, big_syms, min_end_date="2022-01-01")
        assert [f.end_date for f in b_all["SYN0"]] == ["2025-12-31"]
        b_con = store.list_financial_facts_for_symbols(
            conn, big_syms, concepts=["Revenues"], min_end_date="2022-01-01"
        )
        assert [f.end_date for f in b_con["SYN0"]] == ["2025-12-31"]
    finally:
        conn.close()


def test_incremental_sector_fundamentals_matches_single_and_full_across_restatements():
    # Two synthetic constituents with 5 quarters, a 10-Q/A restatement, and a 2:1 ASC 260 split.
    q_base = [
        ("2024-01-01", "2024-03-31", "2024-05-01", 100.0, 60.0, 25.0, 5.0, 20.0, 10.0, 40.0, 200.0),
        ("2024-04-01", "2024-06-30", "2024-08-01", 110.0, 66.0, 28.0, 5.0, 22.0, 10.0, 42.0, 210.0),
        ("2024-07-01", "2024-09-30", "2024-11-01", 120.0, 72.0, 30.0, 5.0, 24.0, 10.0, 44.0, 220.0),
        ("2024-10-01", "2024-12-31", "2025-02-01", 130.0, 78.0, 32.0, 5.0, 26.0, 10.0, 46.0, 230.0),
        ("2025-01-01", "2025-03-31", "2025-05-01", 140.0, 84.0, 35.0, 5.0, 28.0, 20.0, 48.0, 240.0),
    ]
    facts_a = _quarter_facts("EQA", q_base, accn_prefix="1001")
    # Add 2:1 ASC 260 share restatement for Q1 2024 filed with Q1 2025 + a 10-Q/A revenue amendment.
    facts_a.extend(
        [
            ef.FinancialFact(
                symbol="EQA",
                cik="0000000001",
                taxonomy="us-gaap",
                concept="WeightedAverageNumberOfDilutedSharesOutstanding",
                start_date="2024-01-01",
                end_date="2024-03-31",
                value=20.0,
                unit="shares",
                form="10-Q",
                accn="1001-000005",
                filed="2025-05-01",
            ),
            ef.FinancialFact(
                symbol="EQA",
                cik="0000000001",
                taxonomy="us-gaap",
                concept="Revenues",
                start_date="2024-10-01",
                end_date="2024-12-31",
                value=135.0,
                unit="USD",
                form="10-Q/A",
                accn="1001-000004A",
                filed="2025-03-15",
            ),
            ef.FinancialFact(
                symbol="EQA",
                cik="0000000001",
                taxonomy="dei",
                concept=ef.COVER_PAGE_SHARES_CONCEPT,
                start_date="",
                end_date="2025-04-20",
                value=20.0,
                unit="shares",
                form="10-Q",
                accn="1001-000005",
                filed="2025-05-01",
            ),
        ]
    )
    facts_b = _quarter_facts("EQB", q_base, accn_prefix="2001")
    cal = ["2025-02-10", "2025-03-20", "2025-05-10"]
    bars = {
        "EQA": [Bar(d, 50.0, 51.0, 49.0, 50.0, 1e6) for d in cal],
        "EQB": [Bar(d, 60.0, 61.0, 59.0, 60.0, 1e6) for d in cal],
    }

    joint = sec_fund.compute_sector_fundamental_series(
        calendar=cal,
        constituents=("EQA", "EQB"),
        bars_by_symbol=bars,
        facts_by_symbol={"EQA": facts_a, "EQB": facts_b},
        metrics=sec_fund.ALL_SECTOR_METRICS,
    )
    # Every single metric computed alone with narrowed `concepts_for_metrics` must match joint 100%.
    for metric in sec_fund.ALL_SECTOR_METRICS:
        narrow_concepts = sec_fund.concepts_for_metrics(frozenset({metric}))
        narrow_facts = {
            "EQA": [f for f in facts_a if f.concept in narrow_concepts],
            "EQB": [f for f in facts_b if f.concept in narrow_concepts],
        }
        single = sec_fund.compute_sector_fundamental_series(
            calendar=cal,
            constituents=("EQA", "EQB"),
            bars_by_symbol=bars,
            facts_by_symbol=narrow_facts,
            metrics=frozenset({metric}),
        )
        assert single[metric] == joint[metric]
        assert len(single[metric]) == 3

    # Verify the 2025-03-15 10-Q/A revenue restatement changed gross margin strictly on 2025-03-20,
    # never leaking backward to 2025-02-10.
    gm_by_day = dict(joint["gross_margin"])
    assert gm_by_day["2025-02-10"] != gm_by_day["2025-03-20"]


def test_events_sector_fundamental_cache_survives_generation_bump_and_invalidates_on_fact_edit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    db_path = tmp_path / "sec_cache.sqlite"
    conn = connect(db_path)
    events_screen.clear_sector_fundamental_cache()
    try:
        cal = _trading_days(date(2025, 1, 2), 60)
        spx_bars = [Bar(d, 5000.0, 5010.0, 4990.0, 5000.0, 1e8) for d in cal]
        mem_bars = [Bar(d, 100.0, 101.0, 99.0, 100.0, 1e6) for d in cal]
        store.upsert_instrument(conn, "SPX", "index", "S&P 500")
        store.upsert_instrument(conn, "SMH", "etf", "SMH")
        store.upsert_instrument(conn, "SYN_SEMI", "stock", "Synthetic Semi")
        store.upsert_bars(conn, "SPX", spx_bars, "synthetic", "t0")
        store.upsert_bars(conn, "SMH", mem_bars, "synthetic", "t0")
        store.upsert_bars(conn, "SYN_SEMI", mem_bars, "synthetic", "t0")
        q_rows = [
            (
                "2024-01-01",
                "2024-03-31",
                "2024-05-01",
                100.0,
                60.0,
                25.0,
                5.0,
                20.0,
                10.0,
                40.0,
                200.0,
            ),
            (
                "2024-04-01",
                "2024-06-30",
                "2024-08-01",
                100.0,
                60.0,
                25.0,
                5.0,
                20.0,
                10.0,
                40.0,
                200.0,
            ),
            (
                "2024-07-01",
                "2024-09-30",
                "2024-11-01",
                100.0,
                60.0,
                25.0,
                5.0,
                20.0,
                10.0,
                40.0,
                200.0,
            ),
            (
                "2024-10-01",
                "2024-12-31",
                "2025-01-01",
                100.0,
                60.0,
                25.0,
                5.0,
                20.0,
                10.0,
                40.0,
                200.0,
            ),
        ]
        store.upsert_financial_facts(conn, _quarter_facts("SYN_SEMI", q_rows))
        conn.commit()

        monkeypatch.setattr(
            events_screen, "_sector_fundamental_constituents", lambda _c, _g: ["SYN_SEMI"]
        )
        call_count = 0
        orig_compute = sec_fund.compute_sector_fundamental_series

        def counting_compute(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            return orig_compute(*args, **kwargs)

        monkeypatch.setattr(sec_fund, "compute_sector_fundamental_series", counting_compute)

        keys = frozenset({"SECTOR_PE:SMH", "SECTOR_DEBT_EQUITY:SMH"})
        inp1 = events_screen.load_event_inputs(conn, needed_readings=keys, target_symbol="SMH")
        assert call_count == 1
        assert inp1.series["SECTOR_PE:SMH"][-1][1] == pytest.approx(12.5, rel=1e-4)

        # Bumping meta.generation (e.g. POST /api/events/trials) MUST NOT evict sector cache.
        store.bump_generation(conn)
        conn.commit()
        inp2 = events_screen.load_event_inputs(conn, needed_readings=keys, target_symbol="SMH")
        assert call_count == 1
        assert inp2.series["SECTOR_PE:SMH"] == inp1.series["SECTOR_PE:SMH"]

        # Mutating an underlying SEC fact in-place MUST invalidate immediately via fingerprint.
        conn.execute(
            "UPDATE financial_facts SET value = 40.0 "
            "WHERE symbol = 'SYN_SEMI' AND concept_id = ("
            "SELECT concept_id FROM financial_concepts WHERE concept = 'NetIncomeLoss')"
        )
        conn.commit()
        inp3 = events_screen.load_event_inputs(conn, needed_readings=keys, target_symbol="SMH")
        assert call_count == 2
        assert inp3.series["SECTOR_PE:SMH"][-1][1] == pytest.approx(6.25, rel=1e-4)
    finally:
        events_screen.clear_sector_fundamental_cache()
        conn.close()
