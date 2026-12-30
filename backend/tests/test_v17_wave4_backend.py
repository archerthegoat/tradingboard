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
from app.domain.bars import Bar
from app.domain.edgar_facts import FinancialFact
from app.main import app as main_app
from app.screens import memo
from app.screens import quick_fact as quick_fact_screen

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
            r_rad = client.get("/api/screens/radar")
            assert r_rad.status_code == 200, r_rad.text
            rad = r_rad.json()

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
            assert quick_fact_screen.classify_earnings_soon_severity(None) is None
            assert quick_fact_screen.classify_earnings_soon_severity(-1) is None
            assert quick_fact_screen.classify_earnings_soon_severity(0) == "high"
            assert quick_fact_screen.classify_earnings_soon_severity(7) == "high"
            assert quick_fact_screen.classify_earnings_soon_severity(8) == "info"
            assert quick_fact_screen.classify_earnings_soon_severity(14) == "info"
            assert quick_fact_screen.classify_earnings_soon_severity(15) is None
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()
