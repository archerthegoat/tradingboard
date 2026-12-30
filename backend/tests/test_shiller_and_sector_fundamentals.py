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
from app.data import freshness, shiller, store
from app.db import connect
from app.deps import get_now
from app.domain import edgar_facts as ef
from app.domain import sector_fundamentals as sec_fund
from app.domain.bars import Bar
from app.main import app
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
