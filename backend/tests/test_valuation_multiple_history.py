"""Comprehensive offline tests for 5Y aggregate-basis valuation multiple history,
SEC EDGAR ASC 260 share-basis split alignment, TTM consecutive-quarter guards,
negative-denominator honesty, read-only caching, and dossier peer/review provenance.

100% synthetic symbols (`STOCK_GROWTH`, `STOCK_CYCLE`, `STOCK_SPLIT`, `STOCK_REV_SPLIT`,
`STOCK_LOSS`, `PEER_A`, `PEER_B`); zero network I/O and zero real holdings.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.data import store
from app.db import connect
from app.deps import get_now
from app.domain import dossier as d
from app.domain import edgar_facts as ef
from app.domain import share_basis as sb
from app.domain import valuation as v
from app.domain.bars import Bar
from app.main import app
from app.screens import memo

NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


def _weekdays(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _bars(dates: list[str], closes: list[float]) -> list[Bar]:
    return [Bar(day, c, c, c, c, 1_000_000.0) for day, c in zip(dates, closes, strict=True)]


def _fact(
    symbol: str,
    concept: str,
    start: str,
    end: str,
    value: float,
    *,
    unit: str = "USD",
    form: str = "10-Q",
    accn: str = "0001-24-000001",
    filed: str = "2024-05-01",
    cik: str = "0000000001",
) -> ef.FinancialFact:
    return ef.FinancialFact(
        symbol=symbol,
        cik=cik,
        taxonomy="us-gaap",
        concept=concept,
        start_date=start,
        end_date=end,
        value=value,
        unit=unit,
        form=form,
        accn=accn,
        filed=filed,
    )


def _dump(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


def _quarter_ranges(start_year: int, count: int) -> list[tuple[str, str, str]]:
    """Return `(period_start, period_end, original_filed)` for `count` consecutive quarters."""
    ends = (
        (3, 31),
        (6, 30),
        (9, 30),
        (12, 31),
    )
    out: list[tuple[str, str, str]] = []
    for idx in range(count):
        yr = start_year + idx // 4
        q_i = idx % 4
        em, ed = ends[q_i]
        end_dt = date(yr, em, ed)
        if q_i == 0:
            start_dt = date(yr, 1, 1)
        else:
            pm, pd = ends[q_i - 1]
            start_dt = date(yr, pm, pd) + timedelta(days=1)
        filed_dt = end_dt + timedelta(days=28)
        out.append((start_dt.isoformat(), end_dt.isoformat(), filed_dt.isoformat()))
    return out


def _build_split_edgar_facts(
    symbol: str,
    *,
    split_index: int = 12,
    split_ratio: float = 10.0,
    total_quarters: int = 20,
    base_shares: float = 1_000_000_000.0,
    rev_q: float = 10_000_000_000.0,
    ni_q: float = 2_500_000_000.0,
    equity: float = 40_000_000_000.0,
    total_debt: float = 10_000_000_000.0,
    cash: float = 20_000_000_000.0,
) -> tuple[list[ef.FinancialFact], list[tuple[str, str, str]]]:
    """Synthesize 20 quarters of SEC EDGAR facts with a split occurring before `split_index`.

    Quarters `0..split_index-1` are initially filed pre-split (`base_shares`).
    After the split, comparative quarters `split_index-4..split_index-1` are restated in multiple
    post-split 10-Q/10-K filings (simulating real ASC 260 comparative windows), while older
    quarters `0..split_index-5` are NEVER restated in EDGAR and remain at pre-split shares!
    """
    q_ranges = _quarter_ranges(2021, total_quarters)
    facts: list[ef.FinancialFact] = []
    for idx, (s_day, e_day, f_day) in enumerate(q_ranges):
        accn = f"0001-{idx:02d}-000010"
        form = "10-K" if idx % 4 == 3 else "10-Q"
        sh = base_shares if idx < split_index else base_shares * split_ratio
        eps = ni_q / sh
        facts.extend(
            [
                _fact(symbol, "Revenues", s_day, e_day, rev_q, form=form, accn=accn, filed=f_day),
                _fact(
                    symbol, "NetIncomeLoss", s_day, e_day, ni_q, form=form, accn=accn, filed=f_day
                ),
                _fact(
                    symbol,
                    "WeightedAverageNumberOfDilutedSharesOutstanding",
                    s_day,
                    e_day,
                    sh,
                    unit="shares",
                    form=form,
                    accn=accn,
                    filed=f_day,
                ),
                _fact(
                    symbol,
                    "EarningsPerShareDiluted",
                    s_day,
                    e_day,
                    eps,
                    unit="USD/shares",
                    form=form,
                    accn=accn,
                    filed=f_day,
                ),
                _fact(
                    symbol,
                    "StockholdersEquity",
                    "",
                    e_day,
                    equity,
                    form=form,
                    accn=accn,
                    filed=f_day,
                ),
                _fact(
                    symbol,
                    "LongTermDebtNoncurrent",
                    "",
                    e_day,
                    total_debt,
                    form=form,
                    accn=accn,
                    filed=f_day,
                ),
                _fact(
                    symbol,
                    "CashCashEquivalentsAndShortTermInvestments",
                    "",
                    e_day,
                    cash,
                    form=form,
                    accn=accn,
                    filed=f_day,
                ),
            ]
        )

        # Post-split filings restate prior-year comparative quarter (and prior-year Q-4 & Q-3
        # in the first post-split filing to simulate Q + YTD comparative restatements).
        if idx >= split_index and idx < split_index + 4:
            comp_idx = idx - 4
            cs, ce, _ = q_ranges[comp_idx]
            restated_sh = base_shares * split_ratio
            restated_eps = ni_q / restated_sh
            facts.extend(
                [
                    _fact(
                        symbol,
                        "WeightedAverageNumberOfDilutedSharesOutstanding",
                        cs,
                        ce,
                        restated_sh,
                        unit="shares",
                        form=form,
                        accn=accn,
                        filed=f_day,
                    ),
                    _fact(
                        symbol,
                        "EarningsPerShareDiluted",
                        cs,
                        ce,
                        restated_eps,
                        unit="USD/shares",
                        form=form,
                        accn=accn,
                        filed=f_day,
                    ),
                ]
            )
            # In the first post-split filing, also restate a second comparative period.
            if idx == split_index and comp_idx >= 1:
                cs2, ce2, _ = q_ranges[comp_idx - 1]
                facts.extend(
                    [
                        _fact(
                            symbol,
                            "WeightedAverageNumberOfDilutedSharesOutstanding",
                            cs2,
                            ce2,
                            restated_sh,
                            unit="shares",
                            form=form,
                            accn=accn,
                            filed=f_day,
                        ),
                        _fact(
                            symbol,
                            "EarningsPerShareDiluted",
                            cs2,
                            ce2,
                            restated_eps,
                            unit="USD/shares",
                            form=form,
                            accn=accn,
                            filed=f_day,
                        ),
                    ]
                )
    return facts, q_ranges


def test_share_basis_split_detection_edge_cases():
    # 1. 10:1 forward split restated across 4 sequential post-split filings collapses to ONE event.
    facts_10, q_ranges = _build_split_edgar_facts("STOCK_SPLIT", split_index=12, split_ratio=10.0)
    rep_10 = sb.infer_share_basis(facts_10, latest_bar_date=q_ranges[-1][2])
    assert rep_10.status == "verified"
    assert len(rep_10.events) == 1
    assert rep_10.events[0].ratio == pytest.approx(10.0)
    assert rep_10.events[0].ratio_label == "10:1"
    assert rep_10.events[0].known_from == q_ranges[12][2]
    assert sb.factor_for_filing(q_ranges[0][2], rep_10.events) == pytest.approx(10.0)
    assert sb.factor_for_filing(q_ranges[12][2], rep_10.events) == pytest.approx(1.0)

    # 2. Split after latest share-bearing filing surfaces `unverified_after_filing`.
    rep_unv = sb.infer_share_basis(facts_10, latest_bar_date="2026-06-01")
    assert rep_unv.status == "unverified_after_filing"
    assert rep_unv.last_share_filed == q_ranges[-1][2]

    # 3. 1:10 reverse split.
    facts_rev, _ = _build_split_edgar_facts(
        "STOCK_REV_SPLIT", split_index=12, split_ratio=0.1, base_shares=10_000_000_000.0
    )
    rep_rev = sb.infer_share_basis(facts_rev)
    assert len(rep_rev.events) == 1
    assert rep_rev.events[0].ratio == pytest.approx(0.1)
    assert rep_rev.events[0].ratio_label == "1:10"

    # 4. 3:2 split.
    facts_32, _ = _build_split_edgar_facts("STOCK_GROWTH", split_index=12, split_ratio=1.5)
    rep_32 = sb.infer_share_basis(facts_32)
    assert len(rep_32.events) == 1
    assert rep_32.events[0].ratio == pytest.approx(1.5)
    assert rep_32.events[0].ratio_label == "3:2"

    # 5. 1.6x M&A equity issuance (no prior restatement) MUST NOT be detected as split OR step-jump!
    q_mna = _quarter_ranges(2023, 8)
    mna_facts: list[ef.FinancialFact] = []
    mna_rows: list[dict[str, object]] = []
    for idx, (s_day, e_day, f_day) in enumerate(q_mna):
        sh = 1_000_000_000.0 if idx < 4 else 1_600_000_000.0
        mna_facts.append(
            _fact(
                "STOCK_GROWTH",
                "WeightedAverageNumberOfDilutedSharesOutstanding",
                s_day,
                e_day,
                sh,
                unit="shares",
                accn=f"MNA-{idx}",
                filed=f_day,
            )
        )
        mna_rows.append({"date": e_day, "weightedAverageShsOutDil": sh, "sharesBasisFactor": 1.0})
    rep_mna = sb.infer_share_basis(mna_facts)
    assert rep_mna.events == ()
    assert rep_mna.status == "verified"
    cutoff_mna, note_mna = sb.find_unexplained_step_jump_cutoff(mna_rows)
    assert cutoff_mna is None and note_mna is None

    # 6. 1.003 (0.3%) minor dilution correction restatement is ignored (< 1% noise band).
    minor_facts = [
        _fact(
            "STOCK_GROWTH",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2024-01-01",
            "2024-03-31",
            1_000_000_000.0,
            unit="shares",
            accn="A1",
            filed="2024-05-01",
        ),
        _fact(
            "STOCK_GROWTH",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2024-01-01",
            "2024-03-31",
            1_003_000_000.0,
            unit="shares",
            accn="A2",
            filed="2025-05-01",
        ),
    ]
    rep_minor = sb.infer_share_basis(minor_facts)
    assert rep_minor.status == "verified" and rep_minor.events == ()

    # 7. Conflicting 10-K/A restatement (shares ×2 but EPS unchanged) -> status='conflict'!
    conflict_facts = [
        _fact(
            "STOCK_GROWTH",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2024-01-01",
            "2024-03-31",
            1_000_000_000.0,
            unit="shares",
            accn="C1",
            filed="2024-05-01",
        ),
        _fact(
            "STOCK_GROWTH",
            "EarningsPerShareDiluted",
            "2024-01-01",
            "2024-03-31",
            2.0,
            unit="USD/shares",
            accn="C1",
            filed="2024-05-01",
        ),
        _fact(
            "STOCK_GROWTH",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2024-01-01",
            "2024-03-31",
            2_000_000_000.0,
            unit="shares",
            form="10-K/A",
            accn="C2",
            filed="2025-03-01",
        ),
        _fact(
            "STOCK_GROWTH",
            "EarningsPerShareDiluted",
            "2024-01-01",
            "2024-03-31",
            2.0,
            unit="USD/shares",
            form="10-K/A",
            accn="C2",
            filed="2025-03-01",
        ),
    ]
    rep_conflict = sb.infer_share_basis(conflict_facts)
    assert rep_conflict.status == "conflict"
    assert len(rep_conflict.conflict_notes) == 1
    assert rep_conflict.events == ()


def test_split_spanning_aggregate_history_eliminates_10x_distortion_and_checks_anti_lookahead():
    # 10:1 split in 2024: daily bars are retroactively split-adjusted to constant $20/sh across 5Y.
    # Post-split shares = 10B -> true Market Cap = $200B throughout!
    # TTM NI = 4 * 2.5B = $10B -> true PE = 20.0x across ALL 5 years (zero 10x step distortion)!
    # Equity = $40B -> true PB = 5.0x!
    # TTM Rev = 4 * 10B = $40B -> true PS = 5.0x!
    # Net Debt = 10B - 20B = -$10B -> EV = $190B -> true EV/Sales = 4.75x!
    facts, q_ranges = _build_split_edgar_facts("STOCK_SPLIT", split_index=12, split_ratio=10.0)
    dates = _weekdays(date(2021, 1, 4), 1300)
    bars = _bars(dates, [20.0] * len(dates))
    basis = sb.infer_share_basis(facts, latest_bar_date=dates[-1])
    bundle = ef.facts_to_valuation_fundamentals(facts, share_basis=basis)

    hist = v.build_multiple_history(
        symbol="STOCK_SPLIT",
        name="Split Synthetic Corp",
        bars=bars,
        fundamentals=bundle.fundamentals,
        share_basis=basis,
    )
    assert hist.version == "valuation_history/1"
    assert hist.share_basis.events[0].ratio_label == "10:1"
    assert hist.pe.stats.current == pytest.approx(20.0)
    assert hist.pe.stats.p20 == pytest.approx(20.0)
    assert hist.pe.stats.median == pytest.approx(20.0)
    assert hist.pe.stats.p80 == pytest.approx(20.0)
    assert hist.pb.stats.current == pytest.approx(5.0)
    assert hist.pb.stats.median == pytest.approx(5.0)
    assert hist.ps.stats.current == pytest.approx(5.0)
    assert hist.ps.stats.median == pytest.approx(5.0)
    assert hist.ev_sales.stats.current == pytest.approx(4.75)
    assert hist.ev_sales.stats.median == pytest.approx(4.75)
    # Honest independent quarters count (~17 TTM windows from 20 quarters, never ~1000).
    assert 15 <= hist.pe.stats.independent_quarters <= 18
    assert hist.pe.stats.sample_days >= 800
    assert len(hist.quarter_marks) >= 15

    # Strict point-in-time anti-lookahead: evaluating at pre-split `as_of` with vs without
    # extra future high-revenue filings yields identical results (only split ratio aligns units).
    pre_split_as_of = q_ranges[9][2]  # 2023 Q2 filed date (before split)
    bundle_pre = ef.facts_to_valuation_fundamentals(facts, as_of=pre_split_as_of, share_basis=basis)
    hist_pre_1 = v.build_multiple_history(
        symbol="STOCK_SPLIT",
        name="Split Synthetic Corp",
        bars=[b for b in bars if b.date <= pre_split_as_of],
        fundamentals=bundle_pre.fundamentals,
        as_of=pre_split_as_of,
        share_basis=basis,
    )
    extra_future_facts = [
        *facts,
        _fact(
            "STOCK_SPLIT",
            "Revenues",
            "2026-01-01",
            "2026-03-31",
            999_000_000_000.0,
            accn="9999-26-000001",
            filed="2026-05-01",
        ),
        _fact(
            "STOCK_SPLIT",
            "NetIncomeLoss",
            "2026-01-01",
            "2026-03-31",
            500_000_000_000.0,
            accn="9999-26-000001",
            filed="2026-05-01",
        ),
    ]
    bundle_pre_2 = ef.facts_to_valuation_fundamentals(
        extra_future_facts, as_of=pre_split_as_of, share_basis=basis
    )
    hist_pre_2 = v.build_multiple_history(
        symbol="STOCK_SPLIT",
        name="Split Synthetic Corp",
        bars=bars,
        fundamentals=bundle_pre_2.fundamentals,
        as_of=pre_split_as_of,
        share_basis=basis,
    )
    assert hist_pre_1 == hist_pre_2
    assert hist_pre_1.pe.stats.current == pytest.approx(20.0)


def test_negative_denominators_skipped_quarters_staleness_and_min_quarters_gate():
    dates = _weekdays(date(2022, 1, 3), 800)
    bars = _bars(dates, [50.0] * len(dates))
    q_ranges = _quarter_ranges(2022, 12)

    inc = []
    bs = []
    for idx, (s_day, e_day, f_day) in enumerate(q_ranges):
        # Negative NI in quarters 4..7, negative equity in quarters 6..9, negative EV in Q10..11
        ni = -1_000_000_000.0 if 4 <= idx <= 7 else 2_000_000_000.0
        eq = -5_000_000_000.0 if 6 <= idx <= 9 else 25_000_000_000.0
        # Market cap = 50 * 1B = 50B; netDebt = -60B -> EV = -10B <= 0 in final 2 quarters!
        nd = -60_000_000_000.0 if idx >= 10 else -5_000_000_000.0
        inc.append(
            {
                "date": e_day,
                "periodStart": s_day,
                "filingDate": f_day,
                "period": f"Q{(idx % 4) + 1}",
                "reportedCurrency": "USD",
                "revenue": 10_000_000_000.0,
                "netIncome": ni,
                "weightedAverageShsOutDil": 1_000_000_000.0,
                "sharesBasisFactor": 1.0,
            }
        )
        bs.append(
            {
                "date": e_day,
                "filingDate": f_day,
                "totalStockholdersEquity": eq,
                "netDebt": nd,
            }
        )

    hist = v.build_multiple_history(
        symbol="STOCK_LOSS",
        name="Loss Synthetic Corp",
        bars=bars,
        fundamentals={"income_quarter": inc, "balance_quarter": bs, "profile": []},
    )
    # Negative NI, negative equity, negative EV MUST return None (never clamped or 0).
    assert hist.pe.stats.na_reasons.non_positive_denominator > 0
    assert all(val is None or val > 0.0 for val in hist.pe.values)
    assert hist.pb.stats.na_reasons.non_positive_denominator > 0
    assert all(val is None or val > 0.0 for val in hist.pb.values)
    assert hist.ev_sales.stats.na_reasons.non_positive_denominator > 0
    assert hist.ev_sales.stats.current is None

    # Skipped-quarter TTM guard: removing Q5 breaks consecutive 4Q TTM around that gap.
    inc_skipped = [row for idx, row in enumerate(inc) if idx != 5]
    hist_skip = v.build_multiple_history(
        symbol="STOCK_LOSS",
        name="Loss Synthetic Corp",
        bars=bars,
        fundamentals={"income_quarter": inc_skipped, "balance_quarter": bs, "profile": []},
    )
    assert hist_skip.ps.stats.na_reasons.missing_data > hist.ps.stats.na_reasons.missing_data

    # Fewer than 8 independent quarters (even with >= 200 trading days) MUST NOT compute bands.
    short_dates = _weekdays(date(2024, 1, 2), 300)
    short_bars = _bars(short_dates, [50.0] * len(short_dates))
    short_inc = inc[:6]
    short_bs = bs[:6]
    hist_short = v.build_multiple_history(
        symbol="STOCK_LOSS",
        name="Loss Synthetic Corp",
        bars=short_bars,
        fundamentals={"income_quarter": short_inc, "balance_quarter": short_bs, "profile": []},
    )
    assert hist_short.ps.stats.independent_quarters < v.MIN_HISTORY_QUARTERS
    assert hist_short.ps.stats.p20 is None
    assert hist_short.ps.stats.median is None
    assert hist_short.ps.stats.p80 is None
    assert hist_short.ps.stats.percentile_5y is None

    # Staleness guard (> 210 days after last quarter end -> null with na_reasons.stale > 0).
    stale_bars = _bars(_weekdays(date(2024, 1, 2), 500), [50.0] * 500)
    hist_stale = v.build_multiple_history(
        symbol="STOCK_LOSS",
        name="Loss Synthetic Corp",
        bars=stale_bars,
        fundamentals={"income_quarter": inc[:4], "balance_quarter": bs[:4], "profile": []},
    )
    assert hist_stale.ps.stats.current is None
    assert hist_stale.ps.stats.na_reasons.stale > 0


def test_http_history_endpoint_parity_memo_etag_and_zero_db_writes(tmp_path, monkeypatch):
    db_path = tmp_path / "val_hist.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    memo.clear()

    facts, q_ranges = _build_split_edgar_facts("STOCK_GROWTH", split_index=12, split_ratio=10.0)
    dates = _weekdays(date(2021, 1, 4), 1300)
    closes = [15.0 + 0.01 * i for i in range(len(dates))]

    conn = connect(db_path)
    try:
        store.upsert_instrument(conn, "STOCK_GROWTH", "stock", "Growth Synthetic Corp")
        store.insert_watchlist(conn, "STOCK_GROWTH", "watch", False, "t")
        store.upsert_bars(conn, "STOCK_GROWTH", _bars(dates, closes), "yahoo", "t")
        store.upsert_financial_facts(conn, facts)
        store.upsert_edgar_submission(
            conn,
            symbol="STOCK_GROWTH",
            cik="0000000001",
            entity_name="Growth Synthetic Corp",
            sic="7372",
            sic_description="Software",
            latest_form="10-K",
            latest_accn="0001-19-000010",
            latest_filed=q_ranges[-1][2],
            is_ifrs_20f=False,
            checked_at=NOW.isoformat(timespec="seconds"),
            facts_synced_accn="0001-19-000010",
            facts_synced_at=NOW.isoformat(timespec="seconds"),
        )
        conn.commit()
    finally:
        conn.close()

    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app) as client:
            before = _dump(db_path)

            r_hist = client.get("/api/valuation/history/STOCK_GROWTH")
            assert r_hist.status_code == 200
            etag = r_hist.headers.get("etag")
            assert etag is not None
            body = r_hist.json()
            assert body["version"] == "valuation_history/1"
            assert body["symbol"] == "STOCK_GROWTH"
            assert len(body["dates"]) == len(body["pe"]["values"]) == v.HISTORY_DAYS
            assert body["pe"]["stats"]["independent_quarters"] >= 15
            assert body["share_basis"]["events"][0]["ratio_label"] == "10:1"

            # ETag 304 Not Modified via memo cache.
            r_304 = client.get(
                "/api/valuation/history/STOCK_GROWTH", headers={"If-None-Match": etag}
            )
            assert r_304.status_code == 304

            # Exact parity between `/api/screens/valuation` and `/api/valuation/history/{symbol}`!
            r_screen = client.get("/api/screens/valuation", params={"symbols": "STOCK_GROWTH"})
            assert r_screen.status_code == 200
            row = r_screen.json()["rows"][0]
            for metric_key, stats_key in (("pe", "pe_5y"), ("pb", "pb_5y"), ("ps", "ps_5y")):
                h_stats = body[metric_key]["stats"]
                s_stats = row[stats_key]
                for field in ("current", "p20", "median", "p80", "percentile_5y", "sample_days"):
                    assert s_stats[field] == h_stats[field], f"{metric_key}.{field} mismatch"
            assert row["ttm_pe"] == body["pe"]["stats"]["current"]
            assert row["pb_now"] == body["pb"]["stats"]["current"]
            assert row["ps_now"] == body["ps"]["stats"]["current"]
            assert row["ev_sales_ttm"] == body["ev_sales"]["stats"]["current"]

            # Invalid symbol or as_of -> 422
            assert client.get("/api/valuation/history/BAD!SYM").status_code == 422
            assert (
                client.get(
                    "/api/valuation/history/STOCK_GROWTH", params={"as_of": "bad"}
                ).status_code
                == 422
            )

            # Strictly zero SQLite writes on GET!
            assert _dump(db_path) == before
    finally:
        app.dependency_overrides.clear()
        memo.clear()


def test_dossier_peer_provenance_never_masks_live_loss_and_exposes_price_drifted():
    peer_in_tb_loss = d.LiveFactsSnapshot(
        symbol="PEER_A",
        as_of="2026-11-30",
        price=80.0,
        shares=1e9,
        net_debt=-2e9,
        discount_rate_pct=9.5,
        eps_fy1=None,
        eps_fy2=None,
        revenue_fy1=None,
        revenue_fy2=None,
        estimates_source=None,
        ttm_pe=None,  # Loss-making -> live N/A!
        forward_pe_fy1=None,  # Estimates disabled -> allowed to fall back to authored!
        forward_pe_fy2=None,
        pe_percentile_5y=None,
        ev_ntm_sales=None,
        ev_sales_ttm=4.2,
        ev_ebitda_ttm=None,
        pb_now=3.1,
        fcf_yield_pct=4.5,
        gross_margin_ttm_pct=58.0,
        revenue_yoy_pct=18.0,
        fcf_margin_pct=12.0,
        rule_of_40=30.0,
        sbc_to_fcf_pct=15.0,
        cash_runway_months=None,
        eps_rev_30d_direction=None,
        eps_rev_90d_direction=None,
        ps_now=4.4,
    )
    content = d.parse_content_dict(
        {
            "schema_version": "dossier/1",
            "symbol": "STOCK_GROWTH",
            "title": "Synthetic Peer Provenance Check",
            "source_label": "test",
            "research_as_of": "2026-11-01",
            "review_by": "2027-01-31",
            "business_model": "growth",
            "thesis": {
                "summary": "Synthetic thesis.",
                "pillars": [{"id": "P1", "title": "Moat", "detail": "Detail", "evidence": []}],
                "variant_perception": "Synthetic variant.",
            },
            "runway": {"horizon_months": 12, "drivers": [], "catalysts": []},
            "peers": {
                "basis": "forward_pe",
                "rows": [
                    {
                        "symbol": "PEER_A",
                        "role": "direct",
                        "rationale": "In-TB loss peer with stale authored TTM PE",
                        "authored_metrics": {
                            "ttm_pe": {"value": 22.0, "as_of": "2026-10-15"},
                            "forward_pe_fy1": {"value": 24.5, "as_of": "2026-10-15"},
                        },
                    },
                    {
                        "symbol": "PEER_B",
                        "role": "adjacent",
                        "rationale": "Off-TB peer with authored snapshot",
                        "authored_metrics": {
                            "forward_pe_fy1": {"value": 19.0, "as_of": "2026-10-20"},
                            "gross_margin_ttm_pct": {"value": 64.0, "as_of": "2026-10-20"},
                        },
                    },
                ],
            },
            "valuation": {
                "method": "forward_pe",
                "target_horizon": "2027-11-01",
                "capital_structure": "live",
                "pinned": None,
                "scenarios": {
                    "bear": {
                        "probability": 0.25,
                        "multiple": 15.0,
                        "driver_value": 5.0,
                        "driver_label": "FY2 EPS",
                        "narrative": "Bear",
                    },
                    "base": {
                        "probability": 0.50,
                        "multiple": 20.0,
                        "driver_value": 6.0,
                        "driver_label": "FY2 EPS",
                        "narrative": "Base",
                    },
                    "bull": {
                        "probability": 0.25,
                        "multiple": 25.0,
                        "driver_value": 7.0,
                        "driver_label": "FY2 EPS",
                        "narrative": "Bull",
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
                        "value": 45.0,
                    },
                    "label": "Margin floor",
                    "review_note": "Review margin thesis",
                }
            ],
            "evidence": [],
            "limitations": [],
        }
    )

    subject = replace(peer_in_tb_loss, symbol="STOCK_GROWTH", price=130.0, ttm_pe=25.0)
    ev = d.evaluate_dossier_live(
        content,
        subject,
        as_of="2026-11-30",
        earnings_since_research=False,
        price_at_publish=100.0,  # +30% >= 25% -> price_drifted=True
        peer_facts_map={"STOCK_GROWTH": subject, "PEER_A": peer_in_tb_loss},
    )
    assert ev.freshness.price_drifted is True
    assert ev.freshness.state == "review_due"

    p_a = ev.peers[0]
    assert p_a.in_tb is True
    assert p_a.metrics["fcf_yield_pct"] == pytest.approx(4.5)
    assert p_a.metrics["ps_now"] == pytest.approx(4.4)
    # Critical accounting rule: live None for GAAP `ttm_pe` MUST NOT be masked by authored 22.0!
    assert p_a.resolved_metrics["ttm_pe"].value is None
    assert p_a.resolved_metrics["ttm_pe"].source == "missing"
    # Estimate-dependent `forward_pe_fy1` when estimates_source is None MAY fall back to authored!
    assert p_a.resolved_metrics["forward_pe_fy1"].value == pytest.approx(24.5)
    assert p_a.resolved_metrics["forward_pe_fy1"].source == "authored"
    assert p_a.resolved_metrics["forward_pe_fy1"].as_of == "2026-10-15"
    # Live GAAP facts stay source="live" with live as_of!
    assert p_a.resolved_metrics["pb_now"].value == pytest.approx(3.1)
    assert p_a.resolved_metrics["pb_now"].source == "live"
    assert p_a.resolved_metrics["pb_now"].as_of == "2026-11-30"

    p_b = ev.peers[1]
    assert p_b.in_tb is False
    assert p_b.resolved_metrics["forward_pe_fy1"].value == pytest.approx(19.0)
    assert p_b.resolved_metrics["forward_pe_fy1"].source == "authored"
    assert p_b.resolved_metrics["forward_pe_fy1"].as_of == "2026-10-20"


def test_unexplained_step_jump_nulls_pre_jump_segment_and_adr_history_blocks_honestly():
    dates = _weekdays(date(2021, 1, 4), 1300)
    bars = _bars(dates, [25.0] * len(dates))
    q_ranges = _quarter_ranges(2021, 20)

    # Unexplained 10x share jump at Q12 with NO ASC 260 restatement (legacy FMP / stale 10-K/A)
    inc = []
    bs = []
    for idx, (s_day, e_day, f_day) in enumerate(q_ranges):
        sh = 1_000_000_000.0 if idx < 12 else 10_000_000_000.0
        inc.append(
            {
                "date": e_day,
                "periodStart": s_day,
                "filingDate": f_day,
                "period": f"Q{(idx % 4) + 1}",
                "reportedCurrency": "USD",
                "revenue": 10_000_000_000.0,
                "netIncome": 2_000_000_000.0,
                "weightedAverageShsOutDil": sh,
                "sharesBasisFactor": 1.0,
            }
        )
        bs.append(
            {
                "date": e_day,
                "filingDate": f_day,
                "totalStockholdersEquity": 40_000_000_000.0,
                "netDebt": -5_000_000_000.0,
            }
        )

    hist = v.build_multiple_history(
        symbol="STOCK_CYCLE",
        name="Step Jump Corp",
        bars=bars,
        fundamentals={"income_quarter": inc, "balance_quarter": bs, "profile": []},
    )
    # Pre-jump segment MUST be nulled as basis_unverified; post-jump segment stays intact!
    assert hist.pe.stats.na_reasons.basis_unverified > 0
    assert hist.pe.stats.current == pytest.approx(25.0 * 10e9 / 8e9, abs=0.02)
    assert any("未解释的股本阶跃" in lim for lim in hist.limitations)

    # Foreign ADR -> honestly returns all-null 5Y history with ADR limitation.
    hist_adr = v.build_multiple_history(
        symbol="STOCK_ADR",
        name="Synthetic ADR",
        bars=bars,
        fundamentals={
            "income_quarter": inc,
            "balance_quarter": bs,
            "profile": [{"currency": "TWD", "isAdr": True}],
        },
    )
    assert hist_adr.pe.stats.current is None
    assert hist_adr.pe.stats.na_reasons.basis_unverified == len(hist_adr.dates)
    assert any("ADR" in lim for lim in hist_adr.limitations)


def test_http_dossiers_list_exposes_price_drifted_boolean(tmp_path, monkeypatch):
    db_path = tmp_path / "dossier_drift.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    memo.clear()

    conn = connect(db_path)
    try:
        store.upsert_instrument(conn, "STOCK_GROWTH", "stock", "Growth Corp")
        store.upsert_bars(
            conn,
            "STOCK_GROWTH",
            [Bar("2026-11-05", 100.0, 100.0, 100.0, 100.0, 1e6)],
            "yahoo",
            "t",
        )
        conn.commit()
    finally:
        conn.close()

    payload = {
        "schema_version": "dossier/1",
        "symbol": "STOCK_GROWTH",
        "title": "Drift Queue Test",
        "source_label": "test",
        "research_as_of": "2026-11-01",
        "review_by": "2027-02-01",
        "business_model": "growth",
        "thesis": {
            "summary": "Synthetic growth thesis.",
            "pillars": [{"id": "P1", "title": "Moat", "detail": "Scale", "evidence": ["E1"]}],
            "variant_perception": "Synthetic edge.",
        },
        "runway": {"horizon_months": 12, "drivers": [], "catalysts": []},
        "peers": {"basis": "forward_pe", "rows": []},
        "valuation": {
            "method": "forward_pe",
            "target_horizon": "2027-11-01",
            "capital_structure": "live",
            "pinned": None,
            "scenarios": {
                "bear": {
                    "probability": 0.25,
                    "multiple": 15.0,
                    "driver_value": 5.0,
                    "driver_label": "FY2 EPS",
                    "narrative": "Bear",
                },
                "base": {
                    "probability": 0.50,
                    "multiple": 20.0,
                    "driver_value": 6.0,
                    "driver_label": "FY2 EPS",
                    "narrative": "Base",
                },
                "bull": {
                    "probability": 0.25,
                    "multiple": 25.0,
                    "driver_value": 7.0,
                    "driver_label": "FY2 EPS",
                    "narrative": "Bull",
                },
            },
        },
        "triggers": [
            {
                "id": "T1",
                "effect": "invalidate",
                "check": {"kind": "metric", "metric": "price", "op": "lt", "value": 50.0},
                "label": "Price floor",
                "review_note": "Review thesis",
            }
        ],
        "evidence": [
            {
                "id": "E1",
                "kind": "filing",
                "title": "Synthetic 10-K",
                "publisher": "SEC EDGAR",
                "as_of": "2026-10-30",
            }
        ],
        "limitations": [],
    }

    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app) as client:
            put_res = client.put("/api/valuation/dossiers/STOCK_GROWTH", json=payload)
            assert put_res.status_code == 201
            # Move price from 100 -> 130 (+30% >= 25%) to trigger price_drifted.
            conn = connect(db_path)
            try:
                store.upsert_bars(
                    conn,
                    "STOCK_GROWTH",
                    [Bar("2026-11-06", 130.0, 130.0, 130.0, 130.0, 1e6)],
                    "yahoo",
                    "t2",
                )
                store.bump_generation(conn)
                conn.commit()
            finally:
                conn.close()

            list_res = client.get("/api/valuation/dossiers")
            assert list_res.status_code == 200
            item = list_res.json()["items"][0]
            assert item["price_drifted"] is True
            assert item["price_drift_pct"] == pytest.approx(30.0)
            assert item["freshness_state"] == "review_due"
    finally:
        app.dependency_overrides.clear()
        memo.clear()


def test_share_basis_eps_penny_rounding_tolerance_and_rejection():
    """SEC $0.01 EPS rounding allows valid splits while real mismatches still conflict."""
    # 10:1 split where $1.74 / 10 = $0.174 rounds to $0.17 (ratio 10.235x, > 2% relative error).
    facts_10_penny = [
        _fact(
            "SYN_PENNY",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2023-01-01",
            "2023-03-31",
            2.5e9,
            unit="shares",
            accn="P1",
            filed="2023-05-01",
        ),
        _fact(
            "SYN_PENNY",
            "EarningsPerShareDiluted",
            "2023-01-01",
            "2023-03-31",
            1.74,
            unit="USD/shares",
            accn="P1",
            filed="2023-05-01",
        ),
        _fact(
            "SYN_PENNY",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2023-01-01",
            "2023-03-31",
            25.0e9,
            unit="shares",
            accn="P2",
            filed="2024-08-28",
        ),
        _fact(
            "SYN_PENNY",
            "EarningsPerShareDiluted",
            "2023-01-01",
            "2023-03-31",
            0.17,
            unit="USD/shares",
            accn="P2",
            filed="2024-08-28",
        ),
    ]
    rep_10 = sb.infer_share_basis(facts_10_penny, latest_bar_date="2024-08-28")
    assert rep_10.status == "verified"
    assert rep_10.conflict_cutoff_filed is None
    assert rep_10.conflict_notes == ()
    assert len(rep_10.events) == 1
    assert rep_10.events[0].ratio_label == "10:1"

    # 2:1 split where $0.27 / 2 = $0.135 rounds to $0.14 (ratio 1.929x).
    facts_2_penny = [
        _fact(
            "SYN_PENNY2",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2021-01-01",
            "2021-03-31",
            2.7e8,
            unit="shares",
            accn="M1",
            filed="2021-05-01",
        ),
        _fact(
            "SYN_PENNY2",
            "EarningsPerShareDiluted",
            "2021-01-01",
            "2021-03-31",
            0.27,
            unit="USD/shares",
            accn="M1",
            filed="2021-05-01",
        ),
        _fact(
            "SYN_PENNY2",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2021-01-01",
            "2021-03-31",
            5.4e8,
            unit="shares",
            accn="M2",
            filed="2021-11-04",
        ),
        _fact(
            "SYN_PENNY2",
            "EarningsPerShareDiluted",
            "2021-01-01",
            "2021-03-31",
            0.14,
            unit="USD/shares",
            accn="M2",
            filed="2021-11-04",
        ),
    ]
    rep_2 = sb.infer_share_basis(facts_2_penny, latest_bar_date="2021-11-04")
    assert rep_2.status == "verified"
    assert len(rep_2.events) == 1
    assert rep_2.events[0].ratio_label == "2:1"

    # 1:10 reverse split where $0.17 * 10 -> $1.74 (within $0.0055 * (1 + 10) = $0.0605).
    facts_rev_penny = [
        _fact(
            "SYN_REV",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2023-01-01",
            "2023-03-31",
            25.0e9,
            unit="shares",
            accn="R1",
            filed="2023-05-01",
        ),
        _fact(
            "SYN_REV",
            "EarningsPerShareDiluted",
            "2023-01-01",
            "2023-03-31",
            0.17,
            unit="USD/shares",
            accn="R1",
            filed="2023-05-01",
        ),
        _fact(
            "SYN_REV",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2023-01-01",
            "2023-03-31",
            2.5e9,
            unit="shares",
            accn="R2",
            filed="2024-05-01",
        ),
        _fact(
            "SYN_REV",
            "EarningsPerShareDiluted",
            "2023-01-01",
            "2023-03-31",
            1.74,
            unit="USD/shares",
            accn="R2",
            filed="2024-05-01",
        ),
    ]
    rep_rev = sb.infer_share_basis(facts_rev_penny, latest_bar_date="2024-05-01")
    assert rep_rev.status == "verified"
    assert len(rep_rev.events) == 1
    assert rep_rev.events[0].ratio_label == "1:10"

    # Bogus 2:1 restatement where small EPS stays unchanged ($0.06 -> $0.06) MUST still conflict.
    facts_bad_small = [
        _fact(
            "SYN_BAD",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2024-01-01",
            "2024-03-31",
            1.0e8,
            unit="shares",
            accn="B1",
            filed="2024-05-01",
        ),
        _fact(
            "SYN_BAD",
            "EarningsPerShareDiluted",
            "2024-01-01",
            "2024-03-31",
            0.06,
            unit="USD/shares",
            accn="B1",
            filed="2024-05-01",
        ),
        _fact(
            "SYN_BAD",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2024-01-01",
            "2024-03-31",
            2.0e8,
            unit="shares",
            accn="B2",
            filed="2025-05-01",
        ),
        _fact(
            "SYN_BAD",
            "EarningsPerShareDiluted",
            "2024-01-01",
            "2024-03-31",
            0.06,
            unit="USD/shares",
            accn="B2",
            filed="2025-05-01",
        ),
    ]
    rep_bad = sb.infer_share_basis(facts_bad_small)
    assert rep_bad.status == "conflict"
    assert rep_bad.conflict_cutoff_filed == "2025-05-01"


def test_share_basis_historical_conflict_cutoff_isolates_old_errors_across_consumers():
    """An early XBRL 0.001x/1000x conflict masks <= cutoff as N/A, keeping later filings valid."""
    from app.domain import screener as scr
    from app.domain import sector_fundamentals as sec_fund

    facts, q_ranges = _build_split_edgar_facts("SYN_CUT", split_index=12, split_ratio=10.0)
    # Inject a 2012 XBRL 0.001x scale-typo pair on an ancient quarter (filed 2012-08-22).
    cutoff_day = "2012-08-22"
    ancient_facts = [
        _fact(
            "SYN_CUT",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2011-04-01",
            "2011-06-30",
            1.0e9,
            unit="shares",
            accn="OLD-1",
            filed="2011-08-15",
        ),
        _fact(
            "SYN_CUT",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2011-04-01",
            "2011-06-30",
            1.0e6,
            unit="shares",
            accn="OLD-2",
            filed=cutoff_day,
        ),
        _fact(
            "SYN_CUT",
            "Revenues",
            "2011-04-01",
            "2011-06-30",
            1.0e9,
            unit="USD",
            accn="OLD-1",
            filed="2011-08-15",
        ),
        _fact(
            "SYN_CUT",
            "NetIncomeLoss",
            "2011-04-01",
            "2011-06-30",
            2.0e8,
            unit="USD",
            accn="OLD-1",
            filed="2011-08-15",
        ),
        _fact(
            "SYN_CUT",
            ef.COVER_PAGE_SHARES_CONCEPT,
            "",
            "2012-08-10",
            1.0e6,
            unit="shares",
            accn="OLD-2",
            filed=cutoff_day,
        ),
        _fact(
            "SYN_CUT",
            ef.COVER_PAGE_SHARES_CONCEPT,
            "",
            q_ranges[-1][1],
            10.0e9,
            unit="shares",
            accn="NEW-COVER",
            filed=q_ranges[-1][2],
        ),
    ]
    all_facts = ancient_facts + facts

    basis = sb.infer_share_basis(all_facts, latest_bar_date=q_ranges[-1][2])
    assert basis.status == "verified"
    assert basis.conflict_cutoff_filed == cutoff_day
    assert len(basis.conflict_notes) == 1
    assert len(basis.events) == 1
    assert basis.events[0].ratio_label == "10:1"
    assert sb.is_filing_blocked_by_conflict("2011-08-15", basis) is True
    assert sb.is_filing_blocked_by_conflict(cutoff_day, basis) is True
    assert sb.is_filing_blocked_by_conflict("2012-08-23", basis) is False

    # 1. Valuation history: clean 2021-2026 5Y window resolves PE=20.0x with zero 10x distortion.
    dates_5y = _weekdays(date(2021, 1, 4), 1300)
    bars_5y = _bars(dates_5y, [20.0] * len(dates_5y))
    bundle = ef.facts_to_valuation_fundamentals(all_facts, share_basis=basis)
    hist = v.build_multiple_history(
        symbol="SYN_CUT",
        name="Synthetic Cutoff Corp",
        bars=bars_5y,
        fundamentals=bundle.fundamentals,
        share_basis=basis,
    )
    assert hist.share_basis.status == "verified"
    assert hist.share_basis.conflict_cutoff_filed == cutoff_day
    valid_pe = [x for x in hist.pe.values if x is not None]
    assert len(valid_pe) > 800
    assert all(x == pytest.approx(20.0, abs=0.05) for x in valid_pe)

    # 1b. Valuation history window spanning the 2012 cutoff masks <= cutoff as basis_unverified.
    dates_old = _weekdays(date(2012, 8, 1), 30)
    bars_old = _bars(dates_old, [20.0] * len(dates_old))
    hist_old = v.build_multiple_history(
        symbol="SYN_CUT",
        name="Synthetic Cutoff Corp",
        bars=bars_old,
        fundamentals=bundle.fundamentals,
        share_basis=basis,
    )
    assert all(x is None for x in hist_old.pe.values)
    assert hist_old.pe.stats.na_reasons.basis_unverified == len(dates_old)
    assert any(cutoff_day in note for note in hist_old.limitations)

    # 2. Screener PIT: <= cutoff returns mcap=None (even with cover-page shares); later works.
    inputs = scr.SymbolFundamentalInputs(financial_facts=all_facts)
    pit_blocked = scr.resolve_pit_metrics(
        target_date="2012-09-01",
        close_at_date=20.0,
        bars_le_date=bars_old,
        inputs=inputs,
        share_basis=basis,
    )
    assert pit_blocked.market_cap is None

    pit_clean = scr.resolve_pit_metrics(
        target_date=dates_5y[-1],
        close_at_date=20.0,
        bars_le_date=bars_5y,
        inputs=inputs,
        share_basis=basis,
    )
    assert pit_clean.market_cap == pytest.approx(200.0e9, rel=1e-4)
    assert pit_clean.ttm_pe == pytest.approx(20.0, abs=0.1)

    # 3. Sector fundamentals: pre-cutoff days yield no PE, post-cutoff days yield exact PE=20.0x.
    cal_mixed = ["2012-08-30", dates_5y[-1]]
    bars_mixed = {
        "SYN_CUT": [
            Bar("2012-08-30", 20.0, 20.0, 20.0, 20.0, 1e6),
            Bar(dates_5y[-1], 20.0, 20.0, 20.0, 20.0, 1e6),
        ]
    }
    sec_res = sec_fund.compute_sector_fundamental_series(
        calendar=cal_mixed,
        constituents=("SYN_CUT",),
        bars_by_symbol=bars_mixed,
        facts_by_symbol={"SYN_CUT": all_facts},
        metrics=frozenset({"pe"}),
    )
    pe_by_day = dict(sec_res["pe"])
    assert "2012-08-30" not in pe_by_day
    assert pe_by_day[dates_5y[-1]] == pytest.approx(20.0, abs=0.1)
