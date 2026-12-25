"""Wave 4 backend unit & integration tests: `val-lite` v1 + unified watchlist alerts.

100% synthetic tickers & fixtures; zero private data; zero `adjclose`; `BARE_IF_LIMIT = 0`.
Covers:
(a) Universal primary multiple switch (`pe` when TTM diluted EPS > 0, else `ev_sales`).
(b) Strict point-in-time causality (`filed > as_of` excluded).
(c) Honest N/A (`ETF`, `20-F / IFRS ADR`, `> 210d` stale filing).
(d) Verdict agreement (`cheap` / `fair` / `rich`) vs `mixed` vs `na`.
(e) All 4 objective red flags (`margin_peak`, `high_leverage`, `neg_momentum`, `sbc_heavy`).
(f) Additive `/api/screens/valuation` & `/api/screens/radar` wiring + unified Chinese alerts &
    earnings-soon threshold (`<= 7d` high, `8..14d` info, `> 14d` omitted).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.actions import watchlist as watchlist_act
from app.data import store
from app.deps import get_now
from app.domain import val_lite as vl
from app.domain.bars import Bar
from app.domain.edgar_facts import FinancialFact
from app.main import app as main_app
from app.screens import memo
from app.screens import valuation as valuation_screen

NOW = datetime(2026, 12, 16, 21, 0, tzinfo=UTC)


def _trading_days(count: int, end_day: date = date(2026, 12, 16)) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _make_bars(days: list[str], closes: list[float]) -> list[Bar]:
    return [
        Bar(d, c * 0.99, c * 1.01, c * 0.98, c, 1_500_000.0)
        for d, c in zip(days, closes, strict=True)
    ]


def _make_quarterly_fundamentals(
    *,
    num_quarters: int = 20,
    end_year: int = 2026,
    end_q: int = 3,
    rev_fn: object | None = None,
    gm_fn: object | None = None,
    nm_fn: object | None = None,
    om_fn: object | None = None,
    eps_override: float | None = None,
    cfo_mult: float = 1.1,
    capex_abs: float = 1.0,
    sbc_abs: float = 0.5,
    total_debt: float = 10.0,
    cash: float = 20.0,
    shares: float = 10.0,
    filed_shift_days: int = 30,
    latest_filed_override: str | None = None,
    is_adr: bool = False,
) -> dict[str, list[dict[str, object]]]:
    """Generate deterministic contiguous quarterly statements ending at `(end_year, end_q)`."""
    pairs: list[tuple[int, int]] = []
    y, q = end_year, end_q
    for _ in range(num_quarters):
        pairs.append((y, q))
        q -= 1
        if q == 0:
            q = 4
            y -= 1
        else:
            pass
    pairs.reverse()

    income: list[dict[str, object]] = []
    cashflow: list[dict[str, object]] = []
    balance: list[dict[str, object]] = []
    for idx, (yr, qr) in enumerate(pairs):
        start_m = (qr - 1) * 3 + 1
        end_m = qr * 3
        end_day_num = 30 if end_m in (6, 9) else 31
        start_d = date(yr, start_m, 1)
        end_d = date(yr, end_m, end_day_num)
        filed_d = end_d + timedelta(days=filed_shift_days)
        if idx == num_quarters - 1 and latest_filed_override is not None:
            filed_str = latest_filed_override
        else:
            filed_str = filed_d.isoformat()

        rev = float(rev_fn(idx)) if callable(rev_fn) else 100.0  # type: ignore[misc]
        gm_frac = float(gm_fn(idx)) if callable(gm_fn) else 0.50  # type: ignore[misc]
        nm_frac = float(nm_fn(idx)) if callable(nm_fn) else 0.20  # type: ignore[misc]
        om_frac = float(om_fn(idx)) if callable(om_fn) else 0.25  # type: ignore[misc]
        ni = rev * nm_frac
        op = rev * om_frac
        gp = rev * gm_frac
        ebitda = op + 5.0
        eps = eps_override if eps_override is not None else ni / shares
        cfo = ni * cfo_mult if ni > 0.0 else -5.0
        capex = -abs(capex_abs)
        fcf = cfo - abs(capex_abs)

        income.append(
            {
                "date": end_d.isoformat(),
                "periodStart": start_d.isoformat(),
                "filingDate": filed_str,
                "period": f"Q{qr}",
                "reportedCurrency": "USD",
                "revenue": rev,
                "grossProfit": gp,
                "operatingIncome": op,
                "ebitda": ebitda,
                "netIncome": ni,
                "epsDiluted": eps,
                "weightedAverageShsOutDil": shares,
                "sharesSplitAdjusted": shares,
                "sharesFiled": filed_str,
            }
        )
        cashflow.append(
            {
                "date": end_d.isoformat(),
                "periodStart": start_d.isoformat(),
                "filingDate": filed_str,
                "period": f"Q{qr}",
                "operatingCashFlow": cfo,
                "capitalExpenditure": capex,
                "freeCashFlow": fcf,
                "stockBasedCompensation": sbc_abs,
            }
        )
        balance.append(
            {
                "date": end_d.isoformat(),
                "filingDate": filed_str,
                "period": f"Q{qr}",
                "totalStockholdersEquity": 200.0,
                "totalDebt": total_debt,
                "cashAndShortTermInvestments": cash,
                "netDebt": total_debt - cash,
            }
        )

    profile: list[dict[str, object]] = [{"currency": "USD", "isAdr": is_adr}]
    return {
        "profile": profile,
        "income_quarter": income,
        "cashflow_quarter": cashflow,
        "balance_quarter": balance,
    }


def _seed_edgar_stock(
    conn,
    symbol: str,
    *,
    end_year: int = 2026,
    q_rev: float = 20e9,
    q_ni: float = 6e9,
    shares: float = 2e9,
) -> None:
    facts: list[FinancialFact] = []
    concepts = [
        ("us-gaap", "Revenues", q_rev, "USD"),
        ("us-gaap", "NetIncomeLoss", q_ni, "USD"),
        ("us-gaap", "EarningsPerShareDiluted", q_ni / shares, "USD/shares"),
        ("us-gaap", "StockholdersEquity", 60e9, "USD"),
        ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding", shares, "shares"),
        ("us-gaap", "CashAndCashEquivalentsAtCarryingValue", 25e9, "USD"),
        ("us-gaap", "LongTermDebt", 8e9, "USD"),
        ("us-gaap", "OperatingIncomeLoss", q_ni * 1.15, "USD"),
        ("us-gaap", "NetCashProvidedByUsedInOperatingActivities", q_ni * 1.1, "USD"),
        ("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment", 1.2e9, "USD"),
        ("us-gaap", "GrossProfit", q_rev * 0.65, "USD"),
        ("us-gaap", "DepreciationDepletionAndAmortization", 0.5e9, "USD"),
        ("us-gaap", "ShareBasedCompensation", 0.6e9, "USD"),
        ("dei", "EntityCommonStockSharesOutstanding", shares, "shares"),
    ]
    for yr in range(end_year - 6, end_year + 1):
        for q in range(1, 5):
            if yr == end_year and q == 4:
                continue
            else:
                pass
            start_d = f"{yr}-{(q - 1) * 3 + 1:02d}-01"
            end_d = f"{yr}-{q * 3:02d}-28"
            filed_m = q * 3 + 1
            filed_y = yr if filed_m <= 12 else yr + 1
            filed_m = filed_m if filed_m <= 12 else 1
            filed = f"{filed_y}-{filed_m:02d}-15"
            accn = f"0009-{yr}-Q{q}"
            for tax, conc, val, unit in concepts:
                is_inst = conc in (
                    "StockholdersEquity",
                    "CashAndCashEquivalentsAtCarryingValue",
                    "LongTermDebt",
                    "EntityCommonStockSharesOutstanding",
                )
                facts.append(
                    FinancialFact(
                        symbol=symbol,
                        cik="0009990001",
                        taxonomy=tax,
                        concept=conc,
                        start_date="" if is_inst else start_d,
                        end_date=end_d,
                        value=val,
                        unit=unit,
                        form="10-Q",
                        accn=accn,
                        filed=filed,
                    )
                )
    store.upsert_financial_facts(conn, facts)
    store.upsert_edgar_submission(
        conn,
        symbol=symbol,
        cik="0009990001",
        entity_name=f"{symbol} Corp",
        sic="3674",
        sic_description="Semiconductors",
        latest_form="10-Q",
        latest_accn=f"0009-{end_year}-Q3",
        latest_filed=f"{end_year}-10-15",
        is_ifrs_20f=False,
        checked_at=NOW.isoformat(timespec="seconds"),
        facts_synced_accn=f"0009-{end_year}-Q3",
        facts_synced_at=NOW.isoformat(timespec="seconds"),
    )


def test_val_lite_primary_multiple_switches_pe_vs_ev_sales() -> None:
    days = _trading_days(1300)
    bars = _make_bars(days, [100.0] * len(days))

    f_prof = _make_quarterly_fundamentals(nm_fn=lambda _i: 0.20)
    res_pe = vl.compute_val_lite(
        bars=bars,
        fundamentals=f_prof,
        as_of=days[-1],
        us10y_pct=4.25,
        real10y_pct=1.8,
        spx_excess_cape_yield_pct=1.1,
        forward_eps=10.0,
    )
    assert res_pe.status == "ok"
    assert res_pe.primary_multiple_key == "pe"
    assert res_pe.primary_multiple == pytest.approx(12.5, abs=0.05)
    assert res_pe.forward_eps == 10.0
    assert res_pe.forward_pe == pytest.approx(10.0, abs=0.05)
    assert res_pe.normalized_ep_pct == pytest.approx(8.0, abs=0.05)
    assert res_pe.macro_rel_excess_yield_pct == pytest.approx((8.0 - 1.8) - 1.1, abs=0.05)

    f_loss = _make_quarterly_fundamentals(nm_fn=lambda _i: -0.05, om_fn=lambda _i: -0.10)
    res_ev = vl.compute_val_lite(
        bars=bars,
        fundamentals=f_loss,
        as_of=days[-1],
        us10y_pct=4.25,
        real10y_pct=1.8,
        spx_excess_cape_yield_pct=1.1,
    )
    assert res_ev.status == "ok"
    assert res_ev.primary_multiple_key == "ev_sales"
    # mcap = 100 * 10 = 1000, net_debt = 10 - 20 = -10 => EV = 990, rev_ttm = 400
    assert res_ev.primary_multiple == pytest.approx(990.0 / 400.0, abs=0.02)
    assert res_ev.forward_eps is None
    assert res_ev.forward_pe is None


def test_val_lite_strict_pit_excludes_future_filings() -> None:
    days = _trading_days(1300)
    bars = _make_bars(days, [100.0] * len(days))
    base_f = _make_quarterly_fundamentals(num_quarters=20, end_year=2026, end_q=3)

    res_before = vl.compute_val_lite(
        bars=bars,
        fundamentals=base_f,
        as_of="2026-12-16",
        us10y_pct=4.0,
        real10y_pct=1.5,
        spx_excess_cape_yield_pct=1.0,
    )

    # Append a huge Q4 2026 filing dated AFTER as_of (2027-01-25) -> MUST NOT leak!
    polluted_f = {k: list(rows) for k, rows in base_f.items()}
    polluted_f["income_quarter"].append(
        {
            **base_f["income_quarter"][-1],
            "date": "2026-12-31",
            "periodStart": "2026-10-01",
            "filingDate": "2027-01-25",
            "revenue": 99_999.0,
            "netIncome": 50_000.0,
            "epsDiluted": 5_000.0,
        }
    )
    polluted_f["cashflow_quarter"].append(
        {
            **base_f["cashflow_quarter"][-1],
            "date": "2026-12-31",
            "filingDate": "2027-01-25",
            "operatingCashFlow": 99_999.0,
        }
    )
    polluted_f["balance_quarter"].append(
        {
            **base_f["balance_quarter"][-1],
            "date": "2026-12-31",
            "filingDate": "2027-01-25",
            "netDebt": 99_999.0,
        }
    )
    res_after = vl.compute_val_lite(
        bars=bars,
        fundamentals=polluted_f,
        as_of="2026-12-16",
        us10y_pct=4.0,
        real10y_pct=1.5,
        spx_excess_cape_yield_pct=1.0,
    )
    assert res_after == res_before


def test_val_lite_honest_na_for_etf_ifrs_adr_and_stale_filing() -> None:
    days = _trading_days(260)
    bars = _make_bars(days, [100.0] * len(days))
    fresh_f = _make_quarterly_fundamentals(num_quarters=12, end_year=2026, end_q=3)

    res_etf = vl.compute_val_lite(bars=bars, fundamentals=fresh_f, instrument_type="etf")
    assert res_etf.status == "na"
    assert res_etf.verdict == "na"
    assert res_etf.na_reason is not None and "ETF" in res_etf.na_reason

    res_20f = vl.compute_val_lite(bars=bars, fundamentals=fresh_f, is_ifrs_20f=True)
    assert res_20f.status == "na"
    assert res_20f.verdict == "na"
    assert res_20f.na_reason is not None and "20-F" in res_20f.na_reason

    adr_f = _make_quarterly_fundamentals(num_quarters=12, end_year=2026, end_q=3, is_adr=True)
    res_adr = vl.compute_val_lite(bars=bars, fundamentals=adr_f)
    assert res_adr.status == "na"
    assert res_adr.verdict == "na"
    assert res_adr.na_reason is not None and "ADR" in res_adr.na_reason

    stale_f = _make_quarterly_fundamentals(
        num_quarters=12,
        end_year=2026,
        end_q=1,
        latest_filed_override="2026-04-01",
    )
    res_stale = vl.compute_val_lite(bars=bars, fundamentals=stale_f, as_of="2026-12-16")
    assert res_stale.status == "na"
    assert res_stale.verdict == "na"
    assert res_stale.filing_age_days is not None and res_stale.filing_age_days > 210
    assert res_stale.na_reason is not None and "210" in res_stale.na_reason


def test_val_lite_verdict_agreement_mixed_and_na() -> None:
    # Direct rule boundaries
    assert vl._classify_verdict(20.0, 0.8) == "cheap"
    assert vl._classify_verdict(25.0, 0.5) == "cheap"
    assert vl._classify_verdict(80.0, -0.8) == "rich"
    assert vl._classify_verdict(75.0, -0.5) == "rich"
    assert vl._classify_verdict(50.0, 0.0) == "fair"
    assert vl._classify_verdict(20.0, -0.2) == "mixed"
    assert vl._classify_verdict(80.0, 0.8) == "mixed"
    assert vl._classify_verdict(None, 1.0) == "na"
    assert vl._classify_verdict(15.0, None) == "na"

    # End-to-end cheap vs rich vs mixed on 5Y price series
    days = _trading_days(1300)
    f = _make_quarterly_fundamentals(num_quarters=24, end_year=2026, end_q=3)

    cheap_bars = _make_bars(days, [200.0] * (len(days) - 5) + [60.0] * 5)
    r_cheap = vl.compute_val_lite(
        bars=cheap_bars,
        fundamentals=f,
        as_of=days[-1],
        us10y_pct=4.0,
        real10y_pct=1.5,
        spx_excess_cape_yield_pct=1.0,
    )
    assert r_cheap.verdict == "cheap"
    assert r_cheap.verdict_label_zh == "便宜"

    rich_bars = _make_bars(days, [100.0] * (len(days) - 5) + [500.0] * 5)
    r_rich = vl.compute_val_lite(
        bars=rich_bars,
        fundamentals=f,
        as_of=days[-1],
        us10y_pct=4.0,
        real10y_pct=1.5,
        spx_excess_cape_yield_pct=1.0,
    )
    assert r_rich.verdict == "rich"
    assert r_rich.verdict_label_zh == "偏贵"

    # Low 5Y multiple percentile BUT macro excess strongly negative -> MUST be `mixed`!
    r_mixed = vl.compute_val_lite(
        bars=cheap_bars,
        fundamentals=f,
        as_of=days[-1],
        us10y_pct=5.5,
        real10y_pct=4.0,
        spx_excess_cape_yield_pct=15.0,
    )
    assert r_mixed.primary_multiple_pct_5y is not None and r_mixed.primary_multiple_pct_5y <= 25.0
    assert r_mixed.macro_rel_excess_yield_pct is not None and r_mixed.macro_rel_excess_yield_pct < 0
    assert r_mixed.verdict == "mixed"
    assert r_mixed.verdict_label_zh == "分歧"


def test_val_lite_all_four_red_flags() -> None:
    days = _trading_days(1300)
    bars = _make_bars(days, [100.0] * len(days))

    # Flag 1: margin_peak + Flag 4: sbc_heavy (high net/op margin at end, SBC > 20% FCF)
    f_peak_sbc = _make_quarterly_fundamentals(
        num_quarters=20,
        nm_fn=lambda i: 0.35 if i >= 16 else 0.12,
        om_fn=lambda i: 0.40 if i >= 16 else 0.15,
        cfo_mult=1.0,
        capex_abs=5.0,
        sbc_abs=15.0,
    )
    r1 = vl.compute_val_lite(bars=bars, fundamentals=f_peak_sbc, as_of=days[-1])
    codes_1 = {fl.code for fl in r1.red_flags}
    assert "margin_peak" in codes_1
    assert "sbc_heavy" in codes_1

    # Flag 2 (high_leverage via net_debt/EBITDA > 3.0) + Flag 3 (neg_momentum)
    f_lev_neg = _make_quarterly_fundamentals(
        num_quarters=20,
        rev_fn=lambda i: 80.0 if i >= 16 else 100.0,
        gm_fn=lambda i: 0.40 if i >= 16 else 0.55,
        nm_fn=lambda _i: 0.05,
        om_fn=lambda _i: 0.05,
        total_debt=500.0,
        cash=20.0,
    )
    r2 = vl.compute_val_lite(bars=bars, fundamentals=f_lev_neg, as_of=days[-1])
    codes_2 = {fl.code for fl in r2.red_flags}
    assert "high_leverage" in codes_2
    assert "neg_momentum" in codes_2

    # Flag 2 (high_leverage via cash_runway_quarters < 8 when EBITDA <= 0)
    f_runway = _make_quarterly_fundamentals(
        num_quarters=16,
        nm_fn=lambda _i: -0.20,
        om_fn=lambda _i: -0.25,
        capex_abs=1.0,
        total_debt=0.0,
        cash=15.0,  # quarterly burn ~ 6.0 -> runway ~ 2.5 quarters < 8
    )
    r3 = vl.compute_val_lite(bars=bars, fundamentals=f_runway, as_of=days[-1])
    assert r3.cash_runway_quarters is not None and r3.cash_runway_quarters < 8.0
    assert any(fl.code == "high_leverage" for fl in r3.red_flags)


def test_valuation_and_radar_additive_val_lite_and_unified_alerts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "w4.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW
    days = _trading_days(1350)
    stamp = NOW.isoformat(timespec="seconds")

    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        for sym, kind, closes in (
            ("SPY", "etf", [450.0 + i * 0.05 for i in range(len(days))]),
            ("SPX", "index", [4500.0 + i * 0.5 for i in range(len(days))]),
            ("US10Y", "rate", [4.25] * len(days)),
            ("STK_A", "stock", [100.0 + (i % 15) * 0.5 for i in range(len(days))]),
            ("STK_B", "stock", [100.0] * len(days)),
        ):
            store.upsert_instrument(conn, sym, kind, f"{sym} Name")
            store.upsert_bars(conn, sym, _make_bars(days, closes), "yahoo", stamp)

        _seed_edgar_stock(conn, "STK_A")
        _seed_edgar_stock(conn, "STK_B")
        store.insert_watchlist(conn, "STK_A", "portfolio", False, stamp)
        store.insert_watchlist(conn, "STK_B", "plan", False, stamp)
        store.insert_watchlist(conn, "SPY", "portfolio", False, stamp)

        # Macro series for macro_rel_excess_yield_pct
        store.upsert_series(conn, "REAL10Y", [(d, 1.75) for d in days[-40:]], "fred", stamp)
        store.upsert_series(
            conn,
            "SPX_CAPE",
            [("2026-10-01", 32.0), ("2026-11-01", 33.0)],
            "shiller",
            stamp,
        )

        # Earnings: STK_A in 5d -> high; STK_B in 10d -> info
        conn.executemany(
            "INSERT OR IGNORE INTO earnings_calendar (symbol, report_date, fetched_at) "
            "VALUES (?, ?, ?)",
            [
                ("STK_A", "2026-12-21", stamp),
                ("STK_B", "2026-12-26", stamp),
            ],
        )

        # Technical trigger that fires on STK_A (`ma200_pct lt 50`) -> clean Chinese title
        store.create_watchlist_trigger(
            conn,
            symbol="STK_A",
            metric="ma200_pct",
            op="lt",
            value=50.0,
            note="",
            created_at=stamp,
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            r_val = client.get("/api/screens/valuation?symbols=STK_A,SPY")
            assert r_val.status_code == 200, r_val.text
            rows_by_sym = {row["symbol"]: row for row in r_val.json()["rows"]}
            vl_a = rows_by_sym["STK_A"]["val_lite"]
            assert vl_a is not None
            assert vl_a["version"] == "v1"
            assert vl_a["status"] == "ok"
            assert vl_a["primary_multiple_key"] == "pe"
            assert vl_a["macro_rel_excess_yield_pct"] is not None
            assert rows_by_sym["SPY"]["val_lite"]["status"] == "na"
            assert "ETF" in rows_by_sym["SPY"]["val_lite"]["na_reason"]

            r_rad = client.get("/api/screens/radar")
            assert r_rad.status_code == 200, r_rad.text
            rad = r_rad.json()
            ov_by_sym = {row["symbol"]: row for row in rad["watchlist_overview"]}
            assert ov_by_sym["STK_A"]["val_lite"]["status"] == "ok"
            assert ov_by_sym["SPY"]["val_lite"]["status"] == "na"
            assert "ETF" in ov_by_sym["SPY"]["val_lite"]["na_reason"]

            # Unified earnings-soon severities: 5d -> high, 10d -> info
            earn_alerts = {
                a["symbol"]: a for a in rad["watchlist_alerts"] if a["kind"] == "earnings_soon"
            }
            assert earn_alerts["STK_A"]["severity"] == "high"
            assert earn_alerts["STK_B"]["severity"] == "info"

            # Trigger alert title MUST be clean Chinese with ZERO raw `ma200_pct lt` code!
            trig_alerts = [
                a
                for a in rad["watchlist_alerts"]
                if a["symbol"] == "STK_A" and a["kind"] == "trigger_hit"
            ]
            assert len(trig_alerts) == 1
            assert "MA200 偏离 < 50%" in trig_alerts[0]["title"]
            assert "ma200_pct" not in trig_alerts[0]["title"]
            assert " lt " not in trig_alerts[0]["title"]
            assert "ma200_pct" not in trig_alerts[0]["detail"]

            # Quick-fact parity with radar for STK_A
            r_qf = client.get("/api/screens/quick-fact/STK_A")
            assert r_qf.status_code == 200, r_qf.text
            qf_alerts = r_qf.json()["system_alerts"]
            qf_earn = next(a for a in qf_alerts if a["kind"] == "earnings_soon")
            assert qf_earn["severity"] == "high"
            qf_trig = next(a for a in qf_alerts if a["kind"] == "trigger_hit")
            assert qf_trig["title"] == trig_alerts[0]["title"]

            # Canonical helper unit check for boundary days
            assert valuation_screen.classify_earnings_soon_severity(None) is None
            assert valuation_screen.classify_earnings_soon_severity(-1) is None
            assert valuation_screen.classify_earnings_soon_severity(0) == "high"
            assert valuation_screen.classify_earnings_soon_severity(7) == "high"
            assert valuation_screen.classify_earnings_soon_severity(8) == "info"
            assert valuation_screen.classify_earnings_soon_severity(14) == "info"
            assert valuation_screen.classify_earnings_soon_severity(15) is None
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()
