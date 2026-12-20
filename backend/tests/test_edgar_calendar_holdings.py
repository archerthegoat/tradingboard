"""Offline tests for v2.4.2b: SEC EDGAR XBRL facts, Nasdaq earnings, free issuer ETF holdings,
opt-in Yahoo earningsTrend, valuation/freshness wiring, weekly CLI, and systemd weekly timer."""

from __future__ import annotations

import io
import stat
import subprocess
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.actions import refresh
from app.actions.watchlist import ensure_fixed
from app.data import edgar, freshness, holdings_free, nasdaq, store, yahoo
from app.db import MIGRATIONS, connect
from app.deps import get_now
from app.domain import edgar_facts as ef
from app.domain.bars import Bar
from app.main import app

REPO_ROOT = Path(__file__).resolve().parents[2]
REFRESH_SCRIPT = REPO_ROOT / "ops" / "systemd" / "refresh-job.sh"
WEEKLY_SERVICE_TMPL = REPO_ROOT / "ops" / "systemd" / "tradingboard-refresh-weekly.service.tmpl"
WEEKLY_TIMER = REPO_ROOT / "ops" / "systemd" / "tradingboard-refresh-weekly.timer"

# Friday 2026-11-06 10:00 New York -> latest completed session is 2026-11-05.
NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


def _fast_edgar_limiter() -> edgar.EdgarRateLimiter:
    return edgar.EdgarRateLimiter(rate_per_sec=10.0, clock=lambda: 0.0, sleeper=lambda _: None)


def _fast_yahoo_limiter() -> yahoo.YahooRateLimiter:
    return yahoo.YahooRateLimiter(
        rate_per_sec=1000.0, jitter_fraction=0.0, clock=lambda: 0.0, sleeper=lambda _: None
    )


def _fast_nasdaq_limiter() -> nasdaq.NasdaqRateLimiter:
    return nasdaq.NasdaqRateLimiter(rate_per_sec=1000.0, clock=lambda: 0.0, sleeper=lambda _: None)


def _make_ssga_xlsx(rows: list[list[object]]) -> bytes:
    """Build a valid minimal `.xlsx` workbook using only Python stdlib."""
    shared: list[str] = []
    shared_index: dict[str, int] = {}

    def _s_idx(text: str) -> int:
        if text not in shared_index:
            shared_index[text] = len(shared)
            shared.append(text)
        return shared_index[text]

    def _col_letter(idx: int) -> str:
        return chr(ord("A") + idx)

    sheet_rows: list[str] = []
    for r_i, row in enumerate(rows, start=1):
        cells: list[str] = []
        for c_i, val in enumerate(row):
            if val is None or val == "":
                continue
            ref = f"{_col_letter(c_i)}{r_i}"
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                cells.append(f'<c r="{ref}"><v>{val}</v></c>')
            else:
                idx = _s_idx(str(val))
                cells.append(f'<c r="{ref}" t="s"><v>{idx}</v></c>')
        sheet_rows.append(f'<row r="{r_i}">{"".join(cells)}</row>')

    ss_items = "".join(f"<si><t>{s}</t></si>" for s in shared)
    ss_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"{ss_items}</sst>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(sheet_rows)}</sheetData></worksheet>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sharedStrings.xml", ss_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def _fact(
    symbol: str,
    concept: str,
    start: str,
    end: str,
    value: float,
    *,
    unit: str = "USD",
    form: str = "10-Q",
    accn: str = "0001-25-000001",
    filed: str = "2025-05-01",
    cik: str = "0001045810",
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


def _sample_companyfacts_json() -> dict:
    """Multi-quarter US-GAAP `companyfacts` payload (Q1-Q3 + FY -> derived Q4 + YTD CF)."""
    # Fiscal year ending Jan 26, 2026 (NVDA-style January FYE, 52-week calendar!)
    # Q1: 2025-01-27..2025-04-27 (filed 2025-05-28)
    # Q2: 2025-04-28..2025-07-27 (filed 2025-08-27)
    # Q3: 2025-07-28..2025-10-26 (filed 2025-11-20)
    # FY: 2025-01-27..2026-01-25 (filed 2026-02-26) -> Q4 derived = FY - 9M!
    return {
        "cik": 1045810,
        "entityName": "SYNTHETIC CHIP CORP",
        "facts": {
            "us-gaap": {
                "RevenueFromContractWithCustomerExcludingAssessedTax": {
                    "units": {
                        "USD": [
                            {
                                "start": "2025-01-27",
                                "end": "2025-04-27",
                                "val": 10_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000010",
                                "filed": "2025-05-28",
                            },
                            {
                                "start": "2025-04-28",
                                "end": "2025-07-27",
                                "val": 11_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000020",
                                "filed": "2025-08-27",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2025-07-27",
                                "val": 21_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000020",
                                "filed": "2025-08-27",
                            },
                            {
                                "start": "2025-07-28",
                                "end": "2025-10-26",
                                "val": 12_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000030",
                                "filed": "2025-11-20",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2025-10-26",
                                "val": 33_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000030",
                                "filed": "2025-11-20",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2026-01-25",
                                "val": 46_000_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            },
                        ]
                    }
                },
                "CostOfGoodsAndServicesSold": {
                    "units": {
                        "USD": [
                            {
                                "start": "2025-01-27",
                                "end": "2025-04-27",
                                "val": 3_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000010",
                                "filed": "2025-05-28",
                            },
                            {
                                "start": "2025-04-28",
                                "end": "2025-07-27",
                                "val": 3_300_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000020",
                                "filed": "2025-08-27",
                            },
                            {
                                "start": "2025-07-28",
                                "end": "2025-10-26",
                                "val": 3_600_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000030",
                                "filed": "2025-11-20",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2025-10-26",
                                "val": 9_900_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000030",
                                "filed": "2025-11-20",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2026-01-25",
                                "val": 13_800_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            },
                        ]
                    }
                },
                "NetIncomeLoss": {
                    "units": {
                        "USD": [
                            {
                                "start": "2025-01-27",
                                "end": "2025-04-27",
                                "val": 4_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000010",
                                "filed": "2025-05-28",
                            },
                            {
                                "start": "2025-04-28",
                                "end": "2025-07-27",
                                "val": 4_500_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000020",
                                "filed": "2025-08-27",
                            },
                            {
                                "start": "2025-07-28",
                                "end": "2025-10-26",
                                "val": 5_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000030",
                                "filed": "2025-11-20",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2025-10-26",
                                "val": 13_500_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000030",
                                "filed": "2025-11-20",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2026-01-25",
                                "val": 19_500_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            },
                        ]
                    }
                },
                "WeightedAverageNumberOfDilutedSharesOutstanding": {
                    "units": {
                        "shares": [
                            {
                                "start": "2025-01-27",
                                "end": "2025-04-27",
                                "val": 2_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000010",
                                "filed": "2025-05-28",
                            },
                            {
                                "start": "2025-04-28",
                                "end": "2025-07-27",
                                "val": 2_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000020",
                                "filed": "2025-08-27",
                            },
                            {
                                "start": "2025-07-28",
                                "end": "2025-10-26",
                                "val": 2_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000030",
                                "filed": "2025-11-20",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2026-01-25",
                                "val": 2_000_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            },
                        ]
                    }
                },
                "EarningsPerShareDiluted": {
                    "units": {
                        "USD/shares": [
                            {
                                "start": "2025-01-27",
                                "end": "2025-04-27",
                                "val": 2.00,
                                "form": "10-Q",
                                "accn": "0001-25-000010",
                                "filed": "2025-05-28",
                            },
                            {
                                "start": "2025-04-28",
                                "end": "2025-07-27",
                                "val": 2.25,
                                "form": "10-Q",
                                "accn": "0001-25-000020",
                                "filed": "2025-08-27",
                            },
                            {
                                "start": "2025-07-28",
                                "end": "2025-10-26",
                                "val": 2.50,
                                "form": "10-Q",
                                "accn": "0001-25-000030",
                                "filed": "2025-11-20",
                            },
                            # Note: FY EPS deliberately 10.00 != 2.00+2.25+2.50+3.00 to prove we
                            # NEVER subtract EPS and instead derive Q4 EPS = Q4 NI / diluted shares!
                            {
                                "start": "2025-01-27",
                                "end": "2026-01-25",
                                "val": 10.00,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            },
                        ]
                    }
                },
                # Cash-flow statements in 10-Qs are YTD-only (Q1, 6M, 9M, FY)!
                "NetCashProvidedByUsedInOperatingActivities": {
                    "units": {
                        "USD": [
                            {
                                "start": "2025-01-27",
                                "end": "2025-04-27",
                                "val": 4_200_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000010",
                                "filed": "2025-05-28",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2025-07-27",
                                "val": 9_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000020",
                                "filed": "2025-08-27",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2025-10-26",
                                "val": 14_400_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000030",
                                "filed": "2025-11-20",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2026-01-25",
                                "val": 20_800_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            },
                        ]
                    }
                },
                "PaymentsToAcquirePropertyPlantAndEquipment": {
                    "units": {
                        "USD": [
                            {
                                "start": "2025-01-27",
                                "end": "2025-04-27",
                                "val": 500_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000010",
                                "filed": "2025-05-28",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2025-07-27",
                                "val": 1_100_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000020",
                                "filed": "2025-08-27",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2025-10-26",
                                "val": 1_800_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000030",
                                "filed": "2025-11-20",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2026-01-25",
                                "val": 2_600_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            },
                        ]
                    }
                },
                "ShareBasedCompensation": {
                    "units": {
                        "USD": [
                            {
                                "start": "2025-01-27",
                                "end": "2025-04-27",
                                "val": 400_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000010",
                                "filed": "2025-05-28",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2025-07-27",
                                "val": 820_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000020",
                                "filed": "2025-08-27",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2025-10-26",
                                "val": 1_260_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000030",
                                "filed": "2025-11-20",
                            },
                            {
                                "start": "2025-01-27",
                                "end": "2026-01-25",
                                "val": 1_720_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            },
                        ]
                    }
                },
                "StockholdersEquity": {
                    "units": {
                        "USD": [
                            {
                                "end": "2025-04-27",
                                "val": 40_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000010",
                                "filed": "2025-05-28",
                            },
                            {
                                "end": "2025-07-27",
                                "val": 43_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000020",
                                "filed": "2025-08-27",
                            },
                            {
                                "end": "2025-10-26",
                                "val": 46_000_000_000,
                                "form": "10-Q",
                                "accn": "0001-25-000030",
                                "filed": "2025-11-20",
                            },
                            {
                                "end": "2026-01-25",
                                "val": 50_000_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            },
                        ]
                    }
                },
                "CashAndCashEquivalentsAtCarryingValue": {
                    "units": {
                        "USD": [
                            {
                                "end": "2026-01-25",
                                "val": 12_000_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            }
                        ]
                    }
                },
                "ShortTermInvestments": {
                    "units": {
                        "USD": [
                            {
                                "end": "2026-01-25",
                                "val": 8_000_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            }
                        ]
                    }
                },
                "LongTermDebtNoncurrent": {
                    "units": {
                        "USD": [
                            {
                                "end": "2026-01-25",
                                "val": 9_000_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            }
                        ]
                    }
                },
                "DebtCurrent": {
                    "units": {
                        "USD": [
                            {
                                "end": "2026-01-25",
                                "val": 1_000_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            }
                        ]
                    }
                },
                "AccountsReceivableNetCurrent": {
                    "units": {
                        "USD": [
                            {
                                "end": "2026-01-25",
                                "val": 6_000_000_000,
                                "form": "10-K",
                                "accn": "0001-26-000040",
                                "filed": "2026-02-26",
                            }
                        ]
                    }
                },
            }
        },
    }


def test_migration_16_creates_edgar_tables_and_provenance_columns(tmp_path):
    db_file = tmp_path / "mig16.sqlite"
    conn = connect(db_file)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
        assert "financial_facts" in tables
        assert "edgar_submissions" in tables

        est_cols = {r[1] for r in conn.execute("PRAGMA table_info(estimate_snapshots)").fetchall()}
        assert "source" in est_cols

        earn_cols = {r[1] for r in conn.execute("PRAGMA table_info(earnings_calendar)").fetchall()}
        assert {"timing", "status", "source"} <= earn_cols
    finally:
        conn.close()


def test_edgar_xbrl_q4_ytd_differencing_jan_fye_and_derived_eps():
    payload = _sample_companyfacts_json()
    facts = edgar.parse_company_facts("STOCK_CHIP", "0001045810", payload)
    bundle = ef.facts_to_valuation_fundamentals(facts)

    inc = bundle.fundamentals["income_quarter"]
    cf = bundle.fundamentals["cashflow_quarter"]
    bs = bundle.fundamentals["balance_quarter"]

    assert [r["date"] for r in inc] == ["2025-04-27", "2025-07-27", "2025-10-26", "2026-01-25"]
    assert [r["period"] for r in inc] == ["Q1", "Q2", "Q3", "Q4"]
    # Q4 revenue = 46B - 33B = 13B; Q4 NI = 19.5B - 13.5B = 6B; grossProfit = rev - cost = 9.1B.
    assert inc[3]["revenue"] == pytest.approx(13_000_000_000)
    assert inc[3]["netIncome"] == pytest.approx(6_000_000_000)
    assert inc[3]["grossProfit"] == pytest.approx(9_100_000_000)
    # Q4 diluted EPS is derived as 6B / 2B = 3.00 (NEVER 10.00 - (2.00 + 2.25 + 2.50) = 3.25!).
    assert inc[3]["epsDiluted"] == pytest.approx(3.0)
    assert inc[3]["epsDerived"] is True
    assert inc[0]["epsDerived"] is False
    assert bundle.derived_eps_dates == ("2026-01-25",)
    assert any("derived" in lim for lim in bundle.limitations)
    assert bundle.facts_source_label == "10-K · filed 2026-02-26 · SEC"

    # Cash-flow YTD differencing: Q1=4.2B, Q2=9.0-4.2=4.8B, Q3=14.4-9.0=5.4B, Q4=20.8-14.4=6.4B.
    assert [r["operatingCashFlow"] for r in cf] == [
        pytest.approx(4_200_000_000),
        pytest.approx(4_800_000_000),
        pytest.approx(5_400_000_000),
        pytest.approx(6_400_000_000),
    ]
    # CapEx outflow normalized negative; FCF = OCF - |CapEx| (Q4: 6.4B - 0.8B = 5.6B).
    assert cf[3]["capitalExpenditure"] == pytest.approx(-800_000_000)
    assert cf[3]["freeCashFlow"] == pytest.approx(5_600_000_000)
    assert cf[3]["stockBasedCompensation"] == pytest.approx(460_000_000)

    # Balance sheet: cash + ST inv = 20B, totalDebt = 9B + 1B = 10B, netDebt = -10B.
    assert bs[-1]["cashAndShortTermInvestments"] == pytest.approx(20_000_000_000)
    assert bs[-1]["totalDebt"] == pytest.approx(10_000_000_000)
    assert bs[-1]["netDebt"] == pytest.approx(-10_000_000_000)


def test_edgar_point_in_time_restatements_preserve_original_filing_date():
    facts = [
        # Original Q1 2025 filing on 2025-05-01
        _fact(
            "STOCK_RST",
            "Revenues",
            "2025-01-01",
            "2025-03-31",
            100_000_000.0,
            form="10-Q",
            accn="0001-25-000001",
            filed="2025-05-01",
        ),
        # Restatement 10-Q/A on 2025-08-15 revising Q1 2025 revenue to 95M
        _fact(
            "STOCK_RST",
            "Revenues",
            "2025-01-01",
            "2025-03-31",
            95_000_000.0,
            form="10-Q/A",
            accn="0001-25-000002",
            filed="2025-08-15",
        ),
        # Comparative repeat in Q1 2026 10-Q (must not advance historical filingDate!)
        _fact(
            "STOCK_RST",
            "Revenues",
            "2025-01-01",
            "2025-03-31",
            95_000_000.0,
            form="10-Q",
            accn="0001-26-000001",
            filed="2026-05-01",
        ),
    ]

    before_restate = ef.facts_to_valuation_fundamentals(facts, as_of="2025-07-01")
    after_restate = ef.facts_to_valuation_fundamentals(facts, as_of="2025-09-01")
    latest = ef.facts_to_valuation_fundamentals(facts)

    assert before_restate.fundamentals["income_quarter"][0]["revenue"] == pytest.approx(
        100_000_000.0
    )
    assert before_restate.fundamentals["income_quarter"][0]["filingDate"] == "2025-05-01"

    assert after_restate.fundamentals["income_quarter"][0]["revenue"] == pytest.approx(95_000_000.0)
    assert after_restate.fundamentals["income_quarter"][0]["filingDate"] == "2025-05-01"

    assert latest.fundamentals["income_quarter"][0]["revenue"] == pytest.approx(95_000_000.0)
    assert latest.fundamentals["income_quarter"][0]["filingDate"] == "2025-05-01"


def test_edgar_bank_and_insurer_concept_fallback_chains_and_debt_no_double_count():
    # Bank with ASC 606 fee-only footnote tag coexisting with RevenuesNetOfInterestExpense:
    # must pick total bank revenue ($40B), NOT the partial ASC 606 fee subset ($4B)!
    bank_total_facts = [
        _fact(
            "STOCK_JPM",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "2025-01-01",
            "2025-03-31",
            4_000_000_000,
        ),
        _fact(
            "STOCK_JPM",
            "RevenuesNetOfInterestExpense",
            "2025-01-01",
            "2025-03-31",
            40_000_000_000,
        ),
        _fact("STOCK_JPM", "NetIncomeLoss", "2025-01-01", "2025-03-31", 12_000_000_000),
    ]
    bank_total = ef.facts_to_valuation_fundamentals(bank_total_facts, submission={"sic": "6021"})
    assert bank_total.fundamentals["income_quarter"][0]["revenue"] == pytest.approx(40_000_000_000)

    # Bank without RevenuesNetOfInterestExpense uses InterestIncomeExpenseNet + NoninterestIncome
    # even when ASC 606 footnote tag is also present on the same period!
    bank_facts = [
        _fact(
            "STOCK_BANK",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "2025-01-01",
            "2025-03-31",
            3_000_000_000,
        ),
        _fact("STOCK_BANK", "InterestIncomeExpenseNet", "2025-01-01", "2025-03-31", 12_000_000_000),
        _fact("STOCK_BANK", "NoninterestIncome", "2025-01-01", "2025-03-31", 8_000_000_000),
        _fact("STOCK_BANK", "NetIncomeLoss", "2025-01-01", "2025-03-31", 5_000_000_000),
        # Combined LongTermDebt + LongTermDebtCurrent + ShortTermBorrowings: must NOT double-count
        # LongTermDebtCurrent!
        _fact("STOCK_BANK", "LongTermDebt", "", "2025-03-31", 30_000_000_000),
        _fact("STOCK_BANK", "LongTermDebtCurrent", "", "2025-03-31", 5_000_000_000),
        _fact("STOCK_BANK", "ShortTermBorrowings", "", "2025-03-31", 4_000_000_000),
        _fact(
            "STOCK_BANK", "CashAndCashEquivalentsAtCarryingValue", "", "2025-03-31", 10_000_000_000
        ),
    ]
    bank_bundle = ef.facts_to_valuation_fundamentals(bank_facts)
    assert bank_bundle.fundamentals["income_quarter"][0]["revenue"] == pytest.approx(20_000_000_000)
    assert bank_bundle.fundamentals["balance_quarter"][0]["totalDebt"] == pytest.approx(
        34_000_000_000
    )

    # Separate LongTermDebtNoncurrent + LongTermDebtCurrent + CommercialPaper (no DebtCurrent)
    # must sum all three without dropping CommercialPaper!
    split_debt_facts = [
        _fact("STOCK_CP", "LongTermDebtNoncurrent", "", "2025-03-31", 20_000_000_000),
        _fact("STOCK_CP", "LongTermDebtCurrent", "", "2025-03-31", 3_000_000_000),
        _fact("STOCK_CP", "CommercialPaper", "", "2025-03-31", 2_000_000_000),
    ]
    cp_bundle = ef.facts_to_valuation_fundamentals(split_debt_facts)
    assert cp_bundle.fundamentals["balance_quarter"][0]["totalDebt"] == pytest.approx(
        25_000_000_000
    )

    # Insurer with coexisting ASC 606 fee tag picks PremiumsEarnedNet + NetInvestmentIncome!
    ins_facts = [
        _fact(
            "STOCK_INS",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "2025-01-01",
            "2025-03-31",
            500_000_000,
        ),
        _fact("STOCK_INS", "PremiumsEarnedNet", "2025-01-01", "2025-03-31", 9_000_000_000),
        _fact("STOCK_INS", "NetInvestmentIncome", "2025-01-01", "2025-03-31", 1_500_000_000),
    ]
    ins_bundle = ef.facts_to_valuation_fundamentals(ins_facts)
    # Composite insurer revenue (PremiumsEarnedNet + NetInvestmentIncome) must not be shadowed!
    assert ins_bundle.fundamentals["income_quarter"][0]["revenue"] == pytest.approx(10_500_000_000)

    # Non-cash supplemental `CapitalExpendituresIncurredButNotYetPaid` must NEVER enter CapEx/FCF!
    assert "CapitalExpendituresIncurredButNotYetPaid" not in ef.CAPEX_CONCEPTS
    assert "CapitalExpendituresIncurredButNotYetPaid" not in ef.CURATED_CONCEPTS
    noncash_capex_facts = [
        _fact(
            "STOCK_CAP",
            "NetCashProvidedByUsedInOperatingActivities",
            "2025-01-01",
            "2025-03-31",
            2_000_000_000,
        ),
        _fact(
            "STOCK_CAP",
            "CapitalExpendituresIncurredButNotYetPaid",
            "2025-01-01",
            "2025-03-31",
            300_000_000,
        ),
    ]
    cap_bundle = ef.facts_to_valuation_fundamentals(noncash_capex_facts)
    assert cap_bundle.fundamentals["cashflow_quarter"][0]["capitalExpenditure"] is None
    assert cap_bundle.fundamentals["cashflow_quarter"][0]["freeCashFlow"] is None


def test_edgar_ttm_reconciliation_within_1pct_and_flags_material_divergence():
    facts = edgar.parse_company_facts("STOCK_CHIP", "0001045810", _sample_companyfacts_json())
    bundle = ef.facts_to_valuation_fundamentals(facts)
    legacy_match = {
        "income_quarter": [
            {"date": "2025-04-27", "revenue": 10_050_000_000, "netIncome": 4_010_000_000},
            {"date": "2025-07-27", "revenue": 11_000_000_000, "netIncome": 4_500_000_000},
            {"date": "2025-10-26", "revenue": 12_000_000_000, "netIncome": 5_000_000_000},
            {"date": "2026-01-25", "revenue": 13_000_000_000, "netIncome": 6_000_000_000},
        ]
    }
    ok = ef.reconcile_ttm_against_legacy("STOCK_CHIP", bundle.fundamentals, legacy_match)
    assert ok.passed is True
    assert ok.aligned_period_end == "2026-01-25"
    assert abs(ok.revenue_diff_pct or 0.0) < 1.0
    assert abs(ok.net_income_diff_pct or 0.0) < 1.0

    legacy_bad = {
        "income_quarter": [
            {"date": "2025-04-27", "revenue": 10_000_000_000, "netIncome": 3_000_000_000},
            {"date": "2025-07-27", "revenue": 11_000_000_000, "netIncome": 4_500_000_000},
            {"date": "2025-10-26", "revenue": 12_000_000_000, "netIncome": 5_000_000_000},
            {"date": "2026-01-25", "revenue": 13_000_000_000, "netIncome": 6_000_000_000},
        ]
    }
    bad = ef.reconcile_ttm_against_legacy("STOCK_CHIP", bundle.fundamentals, legacy_bad)
    assert bad.passed is False
    assert bad.revenue_within_tolerance is True
    assert bad.net_income_within_tolerance is False
    assert bad.note and "TTM 净利润偏差" in bad.note


def test_edgar_ua_env_requirement_rate_limiter_shared_cik_and_accession_gating(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    with pytest.raises(edgar.SecConfigError):
        edgar.user_agent()

    with pytest.raises(ValueError):
        edgar.EdgarRateLimiter(rate_per_sec=11.0)

    sleeps: list[float] = []
    now_t = [0.0]

    def _sleep(sec: float) -> None:
        sleeps.append(sec)
        now_t[0] += sec

    limiter = edgar.EdgarRateLimiter(rate_per_sec=8.0, clock=lambda: now_t[0], sleeper=_sleep)
    assert limiter.acquire() == 0.0
    assert limiter.acquire() == pytest.approx(0.125)
    assert sleeps == [pytest.approx(0.125)]

    # Shared CIK (GOOG/GOOGL) + IFRS 20-F filer + accession gating.
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/company_tickers.json"):
            return httpx.Response(
                200,
                json={
                    "0": {"cik_str": 1652044, "ticker": "GOOGL", "title": "Alphabet Inc."},
                    "1": {"cik_str": 1652044, "ticker": "GOOG", "title": "Alphabet Inc."},
                    "2": {"cik_str": 1046179, "ticker": "STOCK_IFRS", "title": "Foreign ADR"},
                },
            )
        if request.url.path.endswith("/CIK0001652044.json") and "/submissions/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "cik": "0001652044",
                    "name": "Alphabet Inc.",
                    "sic": "7370",
                    "sicDescription": "Technology Services",
                    "filings": {
                        "recent": {
                            "form": ["8-K", "10-K"],
                            "accessionNumber": ["0001-26-000099", "0001-26-000040"],
                            "filingDate": ["2026-03-01", "2026-02-26"],
                        }
                    },
                },
            )
        if request.url.path.endswith("/CIK0001046179.json") and "/submissions/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "cik": "0001046179",
                    "name": "Foreign ADR Ltd",
                    "filings": {
                        "recent": {
                            "form": ["6-K", "20-F"],
                            "accessionNumber": ["0002-26-000002", "0002-26-000001"],
                            "filingDate": ["2026-05-01", "2026-04-15"],
                        }
                    },
                },
            )
        if "/companyfacts/CIK0001652044.json" in request.url.path:
            return httpx.Response(200, json=_sample_companyfacts_json())
        return httpx.Response(404)

    http = httpx.Client(
        base_url="https://data.sec.gov",
        headers={"User-Agent": "TradingBoardTest/2.4 test@example.invalid"},
        transport=httpx.MockTransport(handler),
    )
    conn = connect(tmp_path / "edgar.sqlite")
    try:
        res1 = refresh.refresh_fundamentals_edgar(
            conn,
            http,
            ["GOOGL", "GOOG", "STOCK_IFRS"],
            NOW,
            edgar_limiter=_fast_edgar_limiter(),
            enable_yahoo_estimates=False,
        )
        by_sym = {r.symbol: r for r in res1}
        assert by_sym["FUND_GOOGL"].status == "updated"
        assert by_sym["FUND_GOOG"].status == "updated"
        assert by_sym["FUND_STOCK_IFRS"].status == "unchanged"
        assert "20-F" in (by_sym["FUND_STOCK_IFRS"].message or "")
        # Shared CIK GOOGL/GOOG fetched companyfacts only ONCE!
        assert sum("/companyfacts/CIK0001652044.json" in p for p in calls) == 1
        assert len(store.get_financial_facts(conn, "GOOG")) == len(
            store.get_financial_facts(conn, "GOOGL")
        )
        assert bool(store.get_edgar_submission(conn, "STOCK_IFRS")["is_ifrs_20f"]) is True

        # Second run with identical accession makes ZERO companyfacts requests!
        calls.clear()
        res2 = refresh.refresh_fundamentals_edgar(
            conn,
            http,
            ["GOOGL"],
            NOW,
            edgar_limiter=_fast_edgar_limiter(),
            enable_yahoo_estimates=False,
        )
        assert res2[0].status == "unchanged"
        assert not any("/companyfacts/" in p for p in calls)
    finally:
        conn.close()


def test_opt_in_yahoo_estimates_isolation_default_off_vs_on_and_valuation_api(
    tmp_path, monkeypatch
):
    db_file = tmp_path / "val_edgar.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.delenv("TB_ENABLE_YAHOO_ESTIMATES", raising=False)
    assert yahoo.estimates_enabled() is False

    conn = connect(db_file)
    try:
        ensure_fixed(conn, NOW)
        store.upsert_instrument(conn, "STOCK_CHIP", "stock", "Synthetic Chip Corp")
        store.insert_watchlist(conn, "STOCK_CHIP", "watch", False, NOW.isoformat())
        store.upsert_instrument(conn, "STOCK_IFRS", "stock", "Foreign ADR")
        store.insert_watchlist(conn, "STOCK_IFRS", "watch", False, NOW.isoformat())
        # Seed >= 520 daily sessions ending 2026-03-02 so STOCK_CHIP classifies as mature `growth`.
        bar_days: list[str] = []
        cur_d = date(2024, 1, 2)
        while cur_d <= date(2026, 3, 2):
            if cur_d.weekday() < 5:
                bar_days.append(cur_d.isoformat())
            cur_d += timedelta(days=1)
        store.upsert_bars(
            conn,
            "STOCK_CHIP",
            [Bar(d, 180.0, 182.0, 179.0, 180.0, 1e6) for d in bar_days],
            "yahoo",
            NOW.isoformat(),
        )
        store.upsert_bars(
            conn,
            "US10Y",
            [Bar("2026-03-02", 4.2, 4.2, 4.2, 4.2, None)],
            "yahoo",
            NOW.isoformat(),
        )
        # Seed SEC EDGAR facts directly (ZERO rows in legacy `fundamentals` table!).
        facts = edgar.parse_company_facts("STOCK_CHIP", "0001045810", _sample_companyfacts_json())
        store.upsert_financial_facts(conn, facts)
        store.upsert_edgar_submission(
            conn,
            symbol="STOCK_CHIP",
            cik="0001045810",
            entity_name="Synthetic Chip Corp",
            sic="3674",
            sic_description="Semiconductors",
            latest_form="10-K",
            latest_accn="0001-26-000040",
            latest_filed="2026-02-26",
            is_ifrs_20f=False,
            checked_at=NOW.isoformat(timespec="seconds"),
            facts_synced_accn="0001-26-000040",
            facts_synced_at=NOW.isoformat(timespec="seconds"),
        )
        store.upsert_edgar_submission(
            conn,
            symbol="STOCK_IFRS",
            cik="0001046179",
            entity_name="Foreign ADR",
            sic=None,
            sic_description=None,
            latest_form="20-F",
            latest_accn=None,
            latest_filed=None,
            is_ifrs_20f=True,
            checked_at=NOW.isoformat(timespec="seconds"),
        )
        conn.commit()
    finally:
        conn.close()

    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app) as client:
            # 1. Facts-only mode (TB_ENABLE_YAHOO_ESTIMATES=0, zero FMP fundamentals)
            body = client.get(
                "/api/screens/valuation", params={"symbols": "STOCK_CHIP,STOCK_IFRS"}
            ).json()
            by_sym = {r["symbol"]: r for r in body["rows"]}
            chip = by_sym["STOCK_CHIP"]
            assert chip["facts_source"] == "10-K · filed 2026-02-26 · SEC"
            assert chip["estimates_source"] is None
            assert chip["revenue_ttm"] == pytest.approx(46_000_000_000)
            assert chip["eps_ttm"] == pytest.approx(9.75)  # 2.00 + 2.25 + 2.50 + 3.00(derived)
            assert chip["ttm_pe"] == pytest.approx(round(180.0 / 9.75, 2))
            assert chip["eps_fy1"] is None
            assert any("TB_ENABLE_YAHOO_ESTIMATES=1" in lim for lim in chip["limitations"])

            ifrs = by_sym["STOCK_IFRS"]
            assert ifrs["facts_source"] == "20-F · IFRS（暂不支持）"
            assert any("20-F" in lim for lim in ifrs["limitations"])

            # 2. Opt-in Yahoo earningsTrend writes strictly to estimate_snapshots(source='yahoo')
            monkeypatch.setenv("TB_ENABLE_YAHOO_ESTIMATES", "1")
            assert yahoo.estimates_enabled() is True
            yahoo_trend_payload = {
                "quoteSummary": {
                    "result": [
                        {
                            "earningsTrend": {
                                "trend": [
                                    {
                                        "period": "0y",
                                        "endDate": "2027-01-31",
                                        "earningsEstimate": {
                                            "avg": {"raw": 12.0},
                                            "numberOfAnalysts": {"raw": 35},
                                        },
                                        "revenueEstimate": {"avg": {"raw": 58_000_000_000}},
                                        "epsTrend": {
                                            "current": {"raw": 12.0},
                                            "7daysAgo": {"raw": 11.8},
                                            "30daysAgo": {"raw": 11.0},
                                            "60daysAgo": {"raw": 10.5},
                                            "90daysAgo": {"raw": 10.0},
                                        },
                                    },
                                    {
                                        "period": "+1y",
                                        "endDate": "2028-01-31",
                                        "earningsEstimate": {"avg": {"raw": 14.5}},
                                        "revenueEstimate": {"avg": {"raw": 70_000_000_000}},
                                        "epsTrend": {"current": {"raw": 14.5}},
                                    },
                                ]
                            }
                        }
                    ]
                }
            }
            y_http = httpx.Client(
                base_url="https://yahoo.test",
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(200, json=yahoo_trend_payload)
                ),
            )
            e_http = httpx.Client(
                base_url="https://data.sec.gov",
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(
                        200,
                        json=(
                            {"0": {"cik_str": 1045810, "ticker": "STOCK_CHIP", "title": "Chip"}}
                            if req.url.path.endswith("company_tickers.json")
                            else {
                                "cik": "0001045810",
                                "name": "Synthetic Chip Corp",
                                "filings": {
                                    "recent": {
                                        "form": ["10-K"],
                                        "accessionNumber": ["0001-26-000040"],
                                        "filingDate": ["2026-02-26"],
                                    }
                                },
                            }
                        ),
                    )
                ),
            )
            c2 = connect(db_file)
            try:
                before_facts = len(store.get_financial_facts(c2, "STOCK_CHIP"))
                res_y = refresh.refresh_fundamentals_edgar(
                    c2,
                    e_http,
                    ["STOCK_CHIP"],
                    datetime(2026, 3, 2, 22, 0, tzinfo=UTC),
                    edgar_limiter=_fast_edgar_limiter(),
                    yahoo_http=y_http,
                    yahoo_limiter=_fast_yahoo_limiter(),
                )
                assert "Yahoo 非官方预期" in (res_y[0].message or "")
                # financial_facts table was NEVER modified by Yahoo estimates!
                assert len(store.get_financial_facts(c2, "STOCK_CHIP")) == before_facts
                snaps = store.get_estimate_snapshots(c2, "STOCK_CHIP")
                assert len(snaps) == 6  # 5 dates for 0y + 1 date for +1y
                assert all(s["source"] == "yahoo" for s in snaps)
            finally:
                c2.close()

            body2 = client.get("/api/screens/valuation", params={"symbols": "STOCK_CHIP"}).json()
            chip2 = body2["rows"][0]
            assert chip2["estimates_source"] == "yahoo · 非官方"
            assert chip2["eps_fy1"] == pytest.approx(12.0)
            assert chip2["eps_fy2"] == pytest.approx(14.5)
            assert chip2["forward_pe_fy1"] == pytest.approx(15.0)
            assert chip2["eps_revisions"]["rev_30d"]["direction"] == "上修"
            assert chip2["eps_revisions"]["rev_90d"]["direction"] == "上修"

            # 3. Point-in-time `as_of` truncation before Q4 10-K filing (2026-02-26) excludes Q4!
            pit = client.get(
                "/api/screens/valuation",
                params={"symbols": "STOCK_CHIP", "as_of": "2026-01-31"},
            ).json()["rows"][0]
            assert pit["data_date"] == "2025-10-26"
            assert pit["revenue_ttm"] is None  # only 3 quarters filed on or before 2026-01-31

            # 4. Yahoo earningsTrend HTTP 500 degrades gracefully without failing SEC EDGAR sync!
            y_fail_http = httpx.Client(
                base_url="https://yahoo.test",
                transport=httpx.MockTransport(lambda req: httpx.Response(500)),
            )
            c3 = connect(db_file)
            try:
                res_deg = refresh.refresh_fundamentals_edgar(
                    c3,
                    e_http,
                    ["STOCK_CHIP"],
                    datetime(2026, 3, 2, 22, 0, tzinfo=UTC),
                    edgar_limiter=_fast_edgar_limiter(),
                    yahoo_http=y_fail_http,
                    yahoo_limiter=_fast_yahoo_limiter(),
                )
                assert res_deg[0].status == "unchanged"
                assert "降级为纯财报事实" in (res_deg[0].message or "")
            finally:
                c3.close()
    finally:
        app.dependency_overrides.clear()


def test_nasdaq_earnings_calendar_window_parsing_and_error_preservation(tmp_path):
    queried_dates: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        day = request.url.params["date"]
        queried_dates.append(day)
        if day == "2026-11-10":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "rows": [
                            {"symbol": "STOCK_BMO", "time": "time-pre-market"},
                            {"symbol": "STOCK_AMC", "time": "time-after-hours"},
                            {"symbol": "STOCK_EST", "time": "time-not-supplied"},
                            {"symbol": "BRK.B", "time": "time-after-hours"},
                            {"symbol": "BF/B", "time": "time-pre-market"},
                        ]
                    }
                },
            )
        return httpx.Response(200, json={"data": {"rows": None}})

    http = httpx.Client(base_url="https://nasdaq.test", transport=httpx.MockTransport(handler))
    conn = connect(tmp_path / "nasdaq.sqlite")
    try:
        res = refresh.refresh_earnings_nasdaq(
            conn, http, NOW, days=21, limiter=_fast_nasdaq_limiter()
        )
        assert res.status == "updated"
        assert res.new_bars == 5
        # Strictly skips Saturdays and Sundays (~15-16 weekdays in a 21-day window).
        assert all(date.fromisoformat(d).weekday() < 5 for d in queried_dates)
        assert 14 <= len(queried_dates) <= 17

        details = {r["symbol"]: r for r in store.earnings_details(conn)}
        assert details["STOCK_BMO"] == {
            "symbol": "STOCK_BMO",
            "report_date": "2026-11-10",
            "timing": "BMO",
            "status": "confirmed",
            "source": "nasdaq",
        }
        assert details["STOCK_AMC"]["timing"] == "AMC"
        assert details["STOCK_AMC"]["status"] == "confirmed"
        assert details["STOCK_EST"]["timing"] is None
        assert details["STOCK_EST"]["status"] == "estimated"
        assert details["BRK-B"]["timing"] == "AMC"
        assert details["BF-B"]["timing"] == "BMO"

        # Failure preserves prior rows untouched!
        fail_http = httpx.Client(
            base_url="https://nasdaq.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(503)),
        )
        fail_res = refresh.refresh_earnings_nasdaq(
            conn, fail_http, NOW, days=5, limiter=_fast_nasdaq_limiter()
        )
        assert fail_res.status == "failed"
        assert len(store.earnings_details(conn)) == 5
    finally:
        conn.close()


def test_free_issuer_holdings_ssga_xlsx_ishares_csv_and_unsupported_honest_note(
    tmp_path, monkeypatch
):
    ssga_bytes = _make_ssga_xlsx(
        [
            ["Fund Name:", "Technology Select Sector SPDR Fund"],
            ["Holdings:", "As of 05-Nov-2026"],
            [],
            ["Name", "Ticker", "Identifier", "Weight"],
            ["Synthetic Alpha", "STKA", "0001", 51.5],
            ["Berkshire Class B", "BRK.B", "0002", 38.2],
            ["Foreign Semi", "SKHY.KS", "0003", 5.0],
            ["US Dollar", "CASH", "USD", 0.3],
            [],
            ["Disclaimer footnote"],
        ]
    )
    ishares_csv = (
        "\ufeffiShares Semiconductor ETF\n"
        'Fund Holdings as of,"Nov 05, 2026"\n'
        "\n"
        "Ticker,Name,Sector,Asset Class,Market Value,Weight (%)\n"
        'STKC,"Synthetic Semi",Technology,Equity,1000000,12.40\n'
        'USD,"US Dollar",Cash,Cash and/or Derivatives,50000,0.40\n'
        'STKD,"Synthetic Foundry",Technology,Equity,800000,9.80\n'
    )

    # Standalone pure-stdlib iShares CSV parser remains tested cleanly offline.
    parsed_ishares = holdings_free.parse_ishares_csv(ishares_csv)
    assert [(h.asset, h.as_of) for h in parsed_ishares] == [
        ("STKC", "2026-11-05"),
        ("STKD", "2026-11-05"),
    ]

    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        if "holdings-daily-us-en-xlk.xlsx" in str(request.url):
            return httpx.Response(200, content=ssga_bytes)
        if "holdings-daily-us-en-spy.xlsx" in str(request.url):
            return httpx.Response(200, content=ssga_bytes)
        return httpx.Response(404)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    db_file = tmp_path / "holdings.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    conn = connect(db_file)
    try:
        results = refresh.refresh_holdings_free(
            conn, http, ["XLK", "SPY", "SOXX", "IGV", "SMH", "QQQ"], NOW
        )
        by_sym = {r.symbol: r for r in results}
        assert by_sym["HOLDINGS_XLK"].status == "updated"
        assert by_sym["HOLDINGS_SPY"].status == "updated"
        # Unsupported issuers (e.g. SOXX) carry honest `暂无免费持仓源` label with zero HTTP calls;
        # SEC N-PORT-P ETFs (IGV/SMH/QQQ) make zero HTTP calls when SEC_USER_AGENT is unset.
        assert by_sym["SOXX"].status == "unchanged"
        assert holdings_free.UNSUPPORTED_HOLDINGS_LABEL in (by_sym["SOXX"].message or "")
        for nport_etf in ("IGV", "SMH", "QQQ"):
            assert by_sym[nport_etf].status == "unchanged"
            assert "SEC_USER_AGENT" in (by_sym[nport_etf].message or "")
        assert len(requested_urls) == 2

        xlk_h = store.get_holdings(conn, "XLK")
        assert [(r["asset"], r["as_of"]) for r in xlk_h] == [
            ("STKA", "2026-11-05"),
            ("BRK-B", "2026-11-05"),
            ("SKHY.KS", "2026-11-05"),
        ]
        spy_h = store.get_holdings(conn, "SPY")
        assert len(spy_h) == 3

        # Freshness ledger monitors supported SSGA holdings (SLA=10) and ignores unsupported ETFs.
        store.upsert_instrument(conn, "SPY", "etf", "SPY")
        store.upsert_bars(conn, "SPY", [Bar("2026-11-05", 500, 500, 500, 500, 1e6)], "yahoo", "t")
        conn.commit()
        snap = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        h_items = {it.key: it for it in snap.all_items if it.key.startswith("HOLDINGS_")}
        assert set(h_items) == {"HOLDINGS_XLK", "HOLDINGS_SPY"}
        assert h_items["HOLDINGS_XLK"].state == "ok"
        assert h_items["HOLDINGS_XLK"].sla_sessions == freshness.SLA_HOLDINGS_WEEKLY
    finally:
        conn.close()

    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app) as client:
            smh = client.get("/api/screens/sector", params={"symbol": "SMH"}).json()
            assert smh["holdings"] == []
            assert "N-PORT-P" in (smh["holdings_note"] or "")
            assert smh["holdings_source"] == "unavailable"
            igv = client.get("/api/screens/sector", params={"symbol": "IGV"}).json()
            assert igv["holdings"] == []
            assert "N-PORT-P" in (igv["holdings_note"] or "")
            xlk = client.get("/api/screens/sector", params={"symbol": "XLK"}).json()
            assert xlk["holdings_note"] is None
            assert xlk["holdings_source"] == "ssga_xlsx"
            assert len(xlk["holdings"]) == 3
    finally:
        app.dependency_overrides.clear()


def test_weekly_cli_reconcile_cli_and_systemd_weekly_timer_and_refresh_job(
    tmp_path, monkeypatch, capsys
):
    from scripts import refresh as refresh_script

    db_file = tmp_path / "weekly.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("FMP_API_KEY", "must-never-be-called")
    monkeypatch.setenv("SEC_USER_AGENT", "TradingBoardTest/2.4 test@example.invalid")
    monkeypatch.delenv("TB_ENABLE_YAHOO_ESTIMATES", raising=False)
    monkeypatch.setattr(refresh_script, "_now", lambda: NOW)
    monkeypatch.setattr(
        refresh_script.fmp,
        "client",
        lambda: (_ for _ in ()).throw(AssertionError("FMP must never run in weekly/EDGAR mode")),
    )
    monkeypatch.setattr(edgar, "RATE_LIMITER", _fast_edgar_limiter())

    ssga_bytes = _make_ssga_xlsx(
        [
            ["Holdings:", "As of 05-Nov-2026"],
            ["Name", "Ticker", "Weight"],
            ["Synthetic Alpha", "STKA", 85.0],
        ]
    )
    monkeypatch.setattr(
        refresh_script.holdings_free,
        "client",
        lambda: httpx.Client(
            transport=httpx.MockTransport(
                lambda req: (
                    httpx.Response(200, content=ssga_bytes)
                    if "ssga.com" in str(req.url)
                    else httpx.Response(
                        200,
                        text=(
                            'Fund Holdings as of,"Nov 05, 2026"\n'
                            "Ticker,Name,Weight (%)\n"
                            "STKA,Alpha,10.0\n"
                        ),
                    )
                )
            )
        ),
    )
    monkeypatch.setattr(
        refresh_script.cftc,
        "client",
        lambda: httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    json=[
                        {
                            "report_date_as_yyyy_mm_dd": "2026-11-03T00:00:00.000",
                            "noncomm_positions_long_all": "100000",
                            "noncomm_positions_short_all": "80000",
                        }
                    ],
                )
            )
        ),
    )
    real_edgar_client = refresh_script.edgar.client
    monkeypatch.setattr(
        refresh_script.edgar,
        "client",
        lambda: httpx.Client(
            base_url="https://data.sec.gov",
            transport=httpx.MockTransport(
                lambda req: (
                    httpx.Response(
                        200,
                        json={"0": {"cik_str": 1045810, "ticker": "STOCK_CHIP", "title": "Chip"}},
                    )
                    if req.url.path.endswith("company_tickers.json")
                    else (
                        httpx.Response(
                            200,
                            json={
                                "cik": "0001045810",
                                "name": "Synthetic Chip Corp",
                                "filings": {
                                    "recent": {
                                        "form": ["10-K"],
                                        "accessionNumber": ["0001-26-000040"],
                                        "filingDate": ["2026-02-26"],
                                    }
                                },
                            },
                        )
                        if "/submissions/" in req.url.path
                        else httpx.Response(200, json=_sample_companyfacts_json())
                    )
                )
            ),
        ),
    )

    monkeypatch.setattr(
        refresh_script.shiller,
        "client",
        lambda: httpx.Client(
            base_url="https://shiller.test",
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    text="Date,PE10\n2026-10-01,36.5\n",
                )
            ),
        ),
    )
    rc = refresh_script.main(["--weekly", "STOCK_CHIP"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "weekly (CFTC + issuer holdings + EDGAR)" in out

    # Seed matching legacy FMP snapshot and verify `--reconcile-edgar` returns 0.
    conn = connect(db_file)
    try:
        store.replace_fundamentals(
            conn,
            "STOCK_CHIP",
            {
                "income_quarter": [
                    {"date": "2025-04-27", "revenue": 10_000_000_000, "netIncome": 4_000_000_000},
                    {"date": "2025-07-27", "revenue": 11_000_000_000, "netIncome": 4_500_000_000},
                    {"date": "2025-10-26", "revenue": 12_000_000_000, "netIncome": 5_000_000_000},
                    {"date": "2026-01-25", "revenue": 13_000_000_000, "netIncome": 6_000_000_000},
                ]
            },
            NOW.isoformat(),
        )
        conn.commit()
    finally:
        conn.close()

    assert refresh_script.main(["--reconcile-edgar", "STOCK_CHIP"]) == 0
    assert "PASS" in capsys.readouterr().out

    # Missing SEC_USER_AGENT fails fast with exit 1 on `--fundamentals` (zero FMP fallback).
    monkeypatch.setattr(refresh_script.edgar, "client", real_edgar_client)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    assert refresh_script.main(["--fundamentals", "STOCK_CHIP"]) == 1
    assert "SEC_USER_AGENT" in capsys.readouterr().err

    # Verify weekly systemd template/timer & refresh-job.sh weekly + EOD SEC_USER_AGENT hooks.
    assert "OnCalendar=Sat 10:00:00 Asia/Shanghai" in WEEKLY_TIMER.read_text(encoding="utf-8")
    tmpl = WEEKLY_SERVICE_TMPL.read_text(encoding="utf-8")
    assert "Environment=TB_REFRESH_MODE=weekly" in tmpl
    assert "Environment=PATH=__PATH__" in tmpl

    repo = tmp_path / "ops_repo"
    repo.mkdir()
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    calls_log = tmp_path / "ops_calls.log"
    for tool in ("make", "uv"):
        p = stubs / tool
        p.write_text(f'#!/usr/bin/env bash\necho "{tool} $*" >> "{calls_log}"\nexit 0\n')
        p.chmod(p.stat().st_mode | stat.S_IXUSR)

    base_env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TB_REPO_ROOT": str(repo),
        "TB_REFRESH_LOG": str(repo / "data" / "logs" / "refresh.log"),
        "TB_MAKE_BIN": str(stubs / "make"),
        "TB_UV_BIN": str(stubs / "uv"),
    }
    res_weekly = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)],
        env={**base_env, "TB_REFRESH_MODE": "weekly"},
        capture_output=True,
        text=True,
    )
    assert res_weekly.returncode == 0
    weekly_calls = calls_log.read_text(encoding="utf-8").splitlines()
    assert any("python -m scripts.refresh --weekly" in c for c in weekly_calls)
    assert any("tb warm" in c for c in weekly_calls)

    # Empty quoted SEC_USER_AGENT="" in `.env` MUST NOT invoke `make refresh-fundamentals`!
    calls_log.write_text("", encoding="utf-8")
    (repo / ".env").write_text('SEC_USER_AGENT=""\n')
    res_empty_ua = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)],
        env=base_env,
        capture_output=True,
        text=True,
    )
    assert res_empty_ua.returncode == 0
    assert "make refresh-fundamentals" not in calls_log.read_text(encoding="utf-8").splitlines()

    # EOD mode with SEC_USER_AGENT in `.env` automatically chains `make refresh-fundamentals`!
    calls_log.write_text("", encoding="utf-8")
    (repo / ".env").write_text("SEC_USER_AGENT=TradingBoard/2.4 ops@example.invalid\n")
    res_eod = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)],
        env=base_env,
        capture_output=True,
        text=True,
    )
    assert res_eod.returncode == 0
    eod_calls = calls_log.read_text(encoding="utf-8").splitlines()
    assert "make refresh-fundamentals" in eod_calls
    assert (
        eod_calls.index("make refresh-spx SOURCE=yahoo")
        < eod_calls.index("make refresh-fundamentals")
        < eod_calls.index("make backup")
    )


def test_weekly_default_sweep_skips_skhy_and_corrupt_holdings_do_not_crash(tmp_path, monkeypatch):
    # 1. Corrupt HTTP 200 HTML/non-zip SSGA body & malformed XML must raise ValueError cleanly
    # and never crash the rest of refresh_holdings_free!
    with pytest.raises(ValueError, match="xlsx"):
        holdings_free.parse_ssga_xlsx(b"<html>Access Denied</html>")

    bad_xml_buf = io.BytesIO()
    with zipfile.ZipFile(bad_xml_buf, "w") as zf:
        zf.writestr("xl/worksheets/sheet1.xml", "<worksheet><broken")
    with pytest.raises(ValueError, match="XML"):
        holdings_free.parse_ssga_xlsx(bad_xml_buf.getvalue())

    good_ssga = _make_ssga_xlsx(
        [
            ["Holdings:", "As of 05-Nov-2026"],
            ["Name", "Ticker", "Weight"],
            ["Synthetic Alpha", "STKA", 84.5],
        ]
    )

    def h_handler(request: httpx.Request) -> httpx.Response:
        if "holdings-daily-us-en-xlk.xlsx" in str(request.url):
            return httpx.Response(200, content=b"<html>Cloudflare challenge</html>")
        return httpx.Response(200, content=good_ssga)

    conn = connect(tmp_path / "resilient_weekly.sqlite")
    try:
        ensure_fixed(conn, NOW)
        store.upsert_instrument(conn, "SPY", "etf", "SPY")
        store.upsert_bars(conn, "SPY", [Bar("2026-11-05", 500, 500, 500, 500, 1e6)], "yahoo", "t")
        h_http = httpx.Client(transport=httpx.MockTransport(h_handler))
        h_res = refresh.refresh_holdings_free(conn, h_http, ["XLK", "XBI"], NOW)
        by_h = {r.symbol: r for r in h_res}
        assert by_h["HOLDINGS_XLK"].status == "failed"
        assert by_h["HOLDINGS_XBI"].status == "updated"

        # Weekly timer jitter check: 2 days elapsed skips, while 6d 23h elapsed MUST refresh!
        same_wk = refresh.refresh_holdings_free(conn, h_http, ["XBI"], NOW + timedelta(days=2))
        assert same_wk[0].status == "unchanged"
        next_sat_early = refresh.refresh_holdings_free(
            conn, h_http, ["XBI"], NOW + timedelta(days=6, hours=23)
        )
        assert next_sat_early[0].status == "updated"

        # 2. Default `refresh_weekly(edgar_symbols=None)` skips SKHY and non-watchlist missing CIKs!
        monkeypatch.setattr(
            refresh, "spx_universe_symbols", lambda: ("STOCK_CHIP", "SKHY", "DELISTED_SPX")
        )
        e_http = httpx.Client(
            base_url="https://data.sec.gov",
            transport=httpx.MockTransport(
                lambda req: (
                    httpx.Response(
                        200,
                        json={"0": {"cik_str": 1045810, "ticker": "STOCK_CHIP", "title": "Chip"}},
                    )
                    if req.url.path.endswith("company_tickers.json")
                    else (
                        httpx.Response(
                            200,
                            json={
                                "cik": "0001045810",
                                "name": "Synthetic Chip Corp",
                                "filings": {
                                    "recent": {
                                        "form": ["10-K"],
                                        "accessionNumber": ["0001-26-000040"],
                                        "filingDate": ["2026-02-26"],
                                    }
                                },
                            },
                        )
                        if "/submissions/" in req.url.path
                        else httpx.Response(200, json=_sample_companyfacts_json())
                    )
                )
            ),
        )
        weekly_res = refresh.refresh_weekly(
            conn,
            None,
            None,
            e_http,
            NOW,
            edgar_limiter=_fast_edgar_limiter(),
            enable_yahoo_estimates=False,
        )
        by_w = {r.symbol: r for r in weekly_res}
        assert "FUND_SKHY" not in by_w
        assert by_w["FUND_STOCK_CHIP"].status == "updated"
        assert by_w["FUND_DELISTED_SPX"].status == "unchanged"
        assert not refresh.has_blocking_failure(weekly_res)

        # 3. Same-day companyfacts failure preserves last_error in evaluate_freshness at lag=0!
        store.upsert_instrument(conn, "STOCK_FAIL", "stock", "Fail Corp")
        store.insert_watchlist(conn, "STOCK_FAIL", "watch", False, NOW.isoformat())
        fail_e_http = httpx.Client(
            base_url="https://data.sec.gov",
            transport=httpx.MockTransport(
                lambda req: (
                    httpx.Response(
                        200,
                        json={"0": {"cik_str": 9999999, "ticker": "STOCK_FAIL", "title": "Fail"}},
                    )
                    if req.url.path.endswith("company_tickers.json")
                    else (
                        httpx.Response(
                            200,
                            json={
                                "cik": "0009999999",
                                "name": "Fail Corp",
                                "filings": {
                                    "recent": {
                                        "form": ["10-Q"],
                                        "accessionNumber": ["0009-26-000001"],
                                        "filingDate": ["2026-11-05"],
                                    }
                                },
                            },
                        )
                        if "/submissions/" in req.url.path
                        else httpx.Response(503)
                    )
                )
            ),
        )
        f_res = refresh.refresh_fundamentals_edgar(
            conn,
            fail_e_http,
            ["STOCK_FAIL"],
            NOW,
            edgar_limiter=_fast_edgar_limiter(),
            enable_yahoo_estimates=False,
        )
        assert f_res[0].status == "failed"
        freshness.record_fetch_errors(conn, f_res, NOW)
        snap = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        freshness.persist_freshness(conn, snap, NOW)
        conn.commit()
        rec = store.list_freshness(conn)["FUND_STOCK_FAIL"]
        assert rec["last_error"] is not None and "companyfacts" in str(rec["last_error"])
    finally:
        conn.close()


def _make_nport_xml(
    *,
    series_id: str,
    series_name: str,
    rep_pd_date: str | None = None,
    rep_pd_end: str | None = None,
    rep_pd_end_first: bool = False,
    securities: list[dict[str, str]],
) -> bytes:
    date_tags: list[str] = []
    end_tag = f"<repPdEnd>{rep_pd_end}</repPdEnd>" if rep_pd_end is not None else ""
    date_tag = f"<repPdDate>{rep_pd_date}</repPdDate>" if rep_pd_date is not None else ""
    if rep_pd_end_first:
        date_tags.extend([end_tag, date_tag])
    else:
        date_tags.extend([date_tag, end_tag])
    sec_xml_parts: list[str] = []
    for item in securities:
        id_parts: list[str] = []
        if "ticker" in item:
            id_parts.append(f"<ticker>{item['ticker']}</ticker>")
        if "cusip" in item:
            id_parts.append(f"<cusip>{item['cusip']}</cusip>")
        if "isin" in item:
            id_parts.append(f'<isin value="{item["isin"]}"/>')
        if "other_ticker" in item:
            id_parts.append(f'<other otherDesc="TICKER" value="{item["other_ticker"]}"/>')
        sec_xml_parts.append(
            "<invstOrSec>"
            f"<name>{item['name']}</name>"
            f"<identifiers>{''.join(id_parts)}</identifiers>"
            f"<pctVal>{item.get('pct_val', '10.0')}</pctVal>"
            f"<assetCat>{item.get('asset_cat', 'EC')}</assetCat>"
            "</invstOrSec>"
        )
    doc = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<edgarSubmission xmlns="http://www.sec.gov/edgar/nport">'
        "<formData>"
        "<genInfo>"
        f"<seriesId>{series_id}</seriesId>"
        f"<seriesName>{series_name}</seriesName>"
        f"{''.join(date_tags)}"
        "</genInfo>"
        f"<invstOrSecs>{''.join(sec_xml_parts)}</invstOrSecs>"
        "</formData>"
        "</edgarSubmission>"
    )
    return doc.encode("utf-8")


def test_nport_specs_rep_pd_date_precedence_and_future_as_of_rejection():
    expected_series = {
        "SMH": ("0001137360", "S000034411"),
        "IGV": ("0001100663", "S000004355"),
        "ITA": ("0001100663", "S000009423"),
        "IWM": ("0001100663", "S000004344"),
        "MTUM": ("0001100663", "S000040316"),
        "USMV": ("0001100663", "S000031838"),
        "QQQ": ("0001067839", "S000101292"),
        "RSP": ("0001209466", "S000060812"),
    }
    for etf, (cik, sid) in expected_series.items():
        spec = holdings_free.SEC_NPORT_SPECS[etf]
        assert (spec.cik, spec.series_id) == (cik, sid)

    # `repPdEnd` appearing BEFORE `repPdDate` must strictly return `repPdDate` (NOT `repPdEnd`).
    xml_both = _make_nport_xml(
        series_id="S000004355",
        series_name="iShares Expanded Tech-Software",
        rep_pd_end="2027-03-31",
        rep_pd_date="2026-09-30",
        rep_pd_end_first=True,
        securities=[{"name": "Synth Co", "ticker": "SYNA", "pct_val": "60.0"}],
    )
    sid, _, as_of = holdings_free.extract_nport_metadata(xml_both)
    assert sid == "S000004355"
    assert as_of == "2026-09-30"

    # Missing `repPdDate` falls back to `repPdEnd` when sane.
    xml_end_only = _make_nport_xml(
        series_id="S000004355",
        series_name="iShares Expanded Tech-Software",
        rep_pd_end="2026-09-30",
        securities=[{"name": "Synth Co", "ticker": "SYNA", "pct_val": "60.0"}],
    )
    assert holdings_free.extract_nport_metadata(xml_end_only)[2] == "2026-09-30"

    # Future FY-end (> today + 7d) is rejected; falls back to sane filing/fallback date.
    ref_today = date(2026, 11, 6)
    assert holdings_free._is_sane_as_of("2026-11-13", ref_today) is True
    assert holdings_free._is_sane_as_of("2026-11-14", ref_today) is False
    xml_future = _make_nport_xml(
        series_id="S000004355",
        series_name="iShares Expanded Tech-Software",
        rep_pd_date="2027-03-31",
        securities=[{"name": "Synth Co", "ticker": "SYNA", "pct_val": "60.0"}],
    )
    parsed_filing_fb = holdings_free.parse_sec_nport_xml(
        xml_future, filing_date="2026-10-28", fallback_as_of="2026-11-06", today=ref_today
    )
    assert [h.as_of for h in parsed_filing_fb] == ["2026-10-28"]
    parsed_arg_fb = holdings_free.parse_sec_nport_xml(
        xml_future, filing_date="2027-05-01", fallback_as_of="2026-11-06", today=ref_today
    )
    assert [h.as_of for h in parsed_arg_fb] == ["2026-11-06"]


def test_nport_efts_discovery_and_filings_files_fallback_with_cache():
    target_xml = _make_nport_xml(
        series_id="S000004355",
        series_name="iShares Expanded Tech-Software Sector ETF",
        rep_pd_date="2026-09-30",
        securities=[{"name": "MSFT CORP", "ticker": "MSFT", "pct_val": "80.0"}],
    )
    wrong_xml = _make_nport_xml(
        series_id="S000099999",
        series_name="Unrelated Trust Fund",
        rep_pd_date="2026-09-30",
        securities=[{"name": "OTHER", "ticker": "OTHR", "pct_val": "80.0"}],
    )

    # 1. EFTS primary O(1) discovery: skips wrong CIK, tries newest hit (wrong seriesId),
    # then verifies 2nd hit matches `S000004355`, never calling `/submissions/`.
    seen_efts: list[str] = []

    def efts_handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        seen_efts.append(url)
        if "efts.sec.gov/LATEST/search-index" in url:
            assert req.url.params["q"] == '"S000004355"'
            assert req.url.params["forms"] == "NPORT-P"
            return httpx.Response(
                200,
                json={
                    "hits": {
                        "hits": [
                            {
                                "_id": "0001-26-000999:primary_doc.xml",
                                "_source": {
                                    "ciks": ["0009999999"],
                                    "period_ending": "2026-10-31",
                                    "file_date": "2026-11-05",
                                },
                            },
                            {
                                "_id": "0001-26-000002:xslFormNPORT-P_X01/primary_doc.xml",
                                "_source": {
                                    "ciks": ["0001100663"],
                                    "period_ending": "2026-10-01",
                                    "file_date": "2026-10-30",
                                },
                            },
                            {
                                "_id": "0001-26-000001:primary_doc.xml",
                                "_source": {
                                    "ciks": ["0001100663"],
                                    "period_ending": "2026-09-30",
                                    "file_date": "2026-10-29",
                                },
                            },
                        ]
                    }
                },
            )
        elif "/000126000002/primary_doc.xml" in url:
            return httpx.Response(200, content=wrong_xml)
        elif "/000126000001/primary_doc.xml" in url:
            return httpx.Response(200, content=target_xml)
        else:
            raise AssertionError(f"Unexpected URL in EFTS happy path: {url}")

    e_http = httpx.Client(transport=httpx.MockTransport(efts_handler))
    try:
        res_efts = holdings_free.fetch_sec_nport_holdings(
            e_http,
            "IGV",
            today=date(2026, 11, 6),
            limiter=_fast_edgar_limiter(),
            mf_map={},
        )
        assert [(h.asset, h.weight, h.as_of) for h in res_efts] == [("MSFT", 80.0, "2026-09-30")]
        assert not any("/submissions/" in u for u in seen_efts)
    finally:
        e_http.close()

    # 2. Fallback to `filings.files` historical JSON chunk when EFTS returns 503.
    seen_fb: list[str] = []
    sub_cache: dict[str, dict[str, object]] = {}

    def fallback_handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        seen_fb.append(url)
        if "efts.sec.gov" in url:
            return httpx.Response(503)
        elif url.endswith("/submissions/CIK0001100663.json"):
            return httpx.Response(
                200,
                json={
                    "cik": "0001100663",
                    "filings": {
                        "recent": {
                            "form": ["NPORT-P"],
                            "accessionNumber": ["0002-26-000001"],
                            "primaryDocument": ["primary_doc.xml"],
                            "filingDate": ["2026-10-28"],
                        },
                        "files": [{"name": "CIK0001100663-submissions-001.json"}],
                    },
                },
            )
        elif url.endswith("/submissions/CIK0001100663-submissions-001.json"):
            return httpx.Response(
                200,
                json={
                    "form": ["NPORT-P"],
                    "accessionNumber": ["0002-26-000002"],
                    "primaryDocument": ["primary_doc.xml"],
                    "filingDate": ["2026-10-20"],
                },
            )
        elif "/000226000001/primary_doc.xml" in url:
            return httpx.Response(200, content=wrong_xml)
        elif "/000226000002/primary_doc.xml" in url:
            return httpx.Response(200, content=target_xml)
        else:
            return httpx.Response(404)

    fb_http = httpx.Client(transport=httpx.MockTransport(fallback_handler))
    try:
        res_fb = holdings_free.fetch_sec_nport_holdings(
            fb_http,
            "IGV",
            today=date(2026, 11, 6),
            limiter=_fast_edgar_limiter(),
            mf_map={},
            submissions_cache=sub_cache,
        )
        assert [h.asset for h in res_fb] == ["MSFT"]
        assert "file:CIK0001100663-submissions-001.json" in sub_cache
        # Second call reuses cached historical chunk (zero extra chunk GET).
        chunk_hits_before = sum("submissions-001.json" in u for u in seen_fb)
        holdings_free.fetch_sec_nport_holdings(
            fb_http,
            "IGV",
            today=date(2026, 11, 6),
            limiter=_fast_edgar_limiter(),
            mf_map={},
            submissions_cache=sub_cache,
        )
        chunk_hits_after = sum("submissions-001.json" in u for u in seen_fb)
        assert chunk_hits_before == 1
        assert chunk_hits_after == 1
    finally:
        fb_http.close()


def test_nport_zero_ticker_resolution_company_tickers_local_db_and_dual_class_cusips():
    resolver = holdings_free.NportTickerResolver.build(
        company_tickers={
            "ACME-WT": ("0000000001", "Acme Systems Corp."),
            "ACME": ("0000000001", "Acme Systems Incorporated"),
            "LOW": ("0000000002", "LOWES COMPANIES, INC."),
            "JBHT": ("0000000003", "JB HUNT TRANSPORT SERVICES INC"),
            "T": ("0000000004", "AT & T INC."),
            "KLAC": ("0000000005", "KLA TENCOR CORPORATION"),
        },
        local_instruments={
            "LOCL": "Local Alpha Holdings Ltd.",
            "LOCL-P": "Local Alpha Holdings Ltd.",
        },
    )
    xml = _make_nport_xml(
        series_id="S000004355",
        series_name="iShares Expanded Tech-Software",
        rep_pd_date="2026-09-30",
        securities=[
            {"name": "Alphabet Inc", "cusip": "02079K305", "pct_val": "10.0"},
            {"name": "Alphabet Inc", "cusip": "02079K107", "pct_val": "8.0"},
            {"name": "Berkshire Hathaway", "cusip": "084670702", "pct_val": "7.0"},
            {"name": "Berkshire Hathaway", "cusip": "084670108", "pct_val": "6.0"},
            {"name": "Fox Corp", "cusip": "35137L105", "pct_val": "5.0"},
            {"name": "Fox Corp", "cusip": "35137L204", "pct_val": "4.0"},
            {"name": "News Corp", "cusip": "65249B109", "pct_val": "3.0"},
            {"name": "News Corp", "cusip": "65249B208", "pct_val": "2.0"},
            {"name": "Elastic NV", "isin": "NL0013056914", "pct_val": "6.0"},
            {"name": "Thomson Reuters", "isin": "CA8849038812", "pct_val": "6.0"},
            {"name": "Lowe's Companies, Inc. /NC/", "pct_val": "7.0"},
            {"name": "J. B. Hunt Transport Services, Inc.", "pct_val": "6.0"},
            {"name": "AT&amp;T Inc /DE/", "pct_val": "6.0"},
            {"name": "KLA-TENCOR CORP", "pct_val": "6.0"},
            {"name": "Acme Systems Ltd.", "pct_val": "6.0"},
            {"name": "Local Alpha Group", "pct_val": "1.0"},
            {"name": "Local Alpha Inc.", "pct_val": "6.0"},
        ],
    )
    parsed = holdings_free.parse_sec_nport_xml(xml, name_map=resolver, today=date(2026, 11, 6))
    assets = {h.asset for h in parsed}
    assert {
        "GOOGL",
        "GOOG",
        "BRK-B",
        "BRK-A",
        "FOXA",
        "FOX",
        "NWSA",
        "NWS",
        "ESTC",
        "TRI",
        "LOW",
        "JBHT",
        "T",
        "KLAC",
        "ACME",
        "LOCL",
    } <= assets
    assert "ACME-WT" not in assets
    assert "LOCL-P" not in assets


def test_holdings_overwrite_guards_block_bad_snapshots_and_allow_broken_recovery(tmp_path):
    conn = connect(tmp_path / "guards.sqlite")
    try:
        # Seed healthy prior snapshot for IGV (12 rows, 96% total weight).
        healthy = [
            holdings_free.Holding(f"H{i:02d}", f"Co {i:02d}", 8.0, "2026-09-30") for i in range(12)
        ]
        store.replace_holdings(conn, "IGV", healthy, "2026-10-01T00:00:00+00:00")
        conn.commit()

        ssga_dummy = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)))

        def _run_nport(xml_bytes: bytes, etf: str = "IGV") -> list[refresh.SymbolResult]:
            def handler(req: httpx.Request) -> httpx.Response:
                url = str(req.url)
                if "company_tickers_mf.json" in url:
                    return httpx.Response(
                        200, json={"fields": ["cik", "seriesId", "symbol"], "data": []}
                    )
                elif "company_tickers.json" in url:
                    return httpx.Response(200, json={})
                elif "efts.sec.gov" in url:
                    return httpx.Response(
                        200,
                        json={
                            "hits": {
                                "hits": [
                                    {
                                        "_id": "0003-26-000001:primary_doc.xml",
                                        "_source": {
                                            "ciks": ["0001100663"],
                                            "period_ending": "2026-10-31",
                                            "file_date": "2026-11-05",
                                        },
                                    }
                                ]
                            }
                        },
                    )
                elif "/primary_doc.xml" in url:
                    return httpx.Response(200, content=xml_bytes)
                else:
                    return httpx.Response(404)

            e_http = httpx.Client(transport=httpx.MockTransport(handler))
            try:
                return refresh.refresh_holdings_free(
                    conn,
                    ssga_dummy,
                    [etf],
                    NOW,
                    force=True,
                    edgar_http=e_http,
                    edgar_limiter=_fast_edgar_limiter(),
                )
            finally:
                e_http.close()

        try:
            # 1. Reject <50% total weight.
            low_weight_xml = _make_nport_xml(
                series_id="S000004355",
                series_name="iShares Expanded Tech-Software",
                rep_pd_date="2026-10-31",
                securities=[
                    {"name": f"Co {i:02d}", "ticker": f"L{i:02d}", "pct_val": "3.0"}
                    for i in range(12)
                ],
            )
            r_low = _run_nport(low_weight_xml)[0]
            assert r_low.status == "unchanged"
            assert r_low.non_blocking is True
            assert len(store.get_holdings(conn, "IGV")) == 12

            # 2. Reject >50% row-count drop (12 -> 5 rows, even with 90% weight).
            drop_xml = _make_nport_xml(
                series_id="S000004355",
                series_name="iShares Expanded Tech-Software",
                rep_pd_date="2026-10-31",
                securities=[
                    {"name": f"Co {i:02d}", "ticker": f"D{i:02d}", "pct_val": "18.0"}
                    for i in range(5)
                ],
            )
            r_drop = _run_nport(drop_xml)[0]
            assert r_drop.status == "unchanged"
            assert r_drop.non_blocking is True
            assert len(store.get_holdings(conn, "IGV")) == 12

            # 3. Reject future as_of > today + 7d even if returned directly from source.
            future_ssga = _make_ssga_xlsx(
                [
                    ["Holdings:", "As of 30-Nov-2026"],
                    ["Name", "Ticker", "Weight"],
                    ["Synth Alpha", "SYNA", 80.0],
                ]
            )
            ssga_future = httpx.Client(
                transport=httpx.MockTransport(lambda r: httpx.Response(200, content=future_ssga))
            )
            try:
                r_fut = refresh.refresh_holdings_free(conn, ssga_future, ["XLK"], NOW, force=True)[
                    0
                ]
                assert r_fut.status == "unchanged"
                assert r_fut.non_blocking is False
                assert store.get_holdings(conn, "XLK") == []
            finally:
                ssga_future.close()

            # 4. Allow recovery from broken `<50%` snapshot even with fewer rows.
            broken = [
                holdings_free.Holding(f"B{i:02d}", f"Old {i:02d}", 2.0, "2026-09-30")
                for i in range(12)
            ]
            store.replace_holdings(conn, "IGV", broken, "2026-10-01T00:00:00+00:00")
            conn.commit()
            r_heal = _run_nport(drop_xml)[0]
            assert r_heal.status == "updated"
            assert len(store.get_holdings(conn, "IGV")) == 5
        finally:
            ssga_dummy.close()
    finally:
        conn.close()


def test_w1a_audit_ticker_preference_dot_derivatives_and_tier2_resilience():
    # W1A-01: dot-alias derivatives (EF.WT, ACME.WT, BAC.PL, ABCDE.U) must land in tier 3,
    # and normalized share classes (BRK-B, ABCD-B) must land in tier 1.
    assert holdings_free._ticker_preference_key("ABCD-B")[0] == 1
    assert holdings_free._ticker_preference_key("BRK.B")[0] == 1
    for deriv in ("EF.WT", "ACME.WT", "ACME-WT", "BAC.PL", "ABCDE.U"):
        assert holdings_free._ticker_preference_key(deriv)[0] == 3, deriv
    assert holdings_free._ticker_preference_key("ABCD-B") < holdings_free._ticker_preference_key(
        "EF.WT"
    )
    assert holdings_free._ticker_preference_key("ACME") < holdings_free._ticker_preference_key(
        "ACME.WT"
    )

    resolver = holdings_free.NportTickerResolver.build(
        company_tickers={
            "EF.WT": ("0001000001", "Synthetic Multi Corp"),
            "ABCD-B": ("0001000002", "Synthetic Multi Corp"),
        }
    )
    assert resolver.resolve_name("Synthetic Multi Corp") == "ABCD-B"

    # W1A-02: Tier-2 submissions fallback skips 404 / malformed XML and matches the valid filing.
    valid_xml = _make_nport_xml(
        series_id="S000034411",
        series_name="VanEck Semiconductor ETF",
        rep_pd_date="2026-09-30",
        securities=[
            {"name": "NVIDIA Corp", "ticker": "NVDA", "pct_val": "20.0"},
            {"name": "Broadcom Inc", "ticker": "AVGO", "pct_val": "70.0"},
        ],
    )

    def _handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if "efts.sec.gov" in url:
            return httpx.Response(200, json={"hits": {"hits": []}})
        elif "submissions/CIK0001137360.json" in url:
            return httpx.Response(
                200,
                json={
                    "filings": {
                        "recent": {
                            "form": ["NPORT-P", "NPORT-P", "NPORT-P"],
                            "accessionNumber": [
                                "0001-26-000001",
                                "0001-26-000002",
                                "0001-26-000003",
                            ],
                            "filingDate": ["2026-11-01", "2026-10-30", "2026-10-28"],
                            "primaryDocument": [
                                "missing.xml",
                                "broken.xml",
                                "primary_doc.xml",
                            ],
                        },
                        "files": [],
                    }
                },
            )
        elif url.endswith("/missing.xml"):
            return httpx.Response(404)
        elif url.endswith("/broken.xml"):
            return httpx.Response(200, content=b"<not-closed-xml")
        elif url.endswith("/primary_doc.xml"):
            return httpx.Response(200, content=valid_xml)
        else:
            return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(_handler)) as http:
        rows = holdings_free.fetch_sec_nport_holdings(
            http,
            "SMH",
            today=date(2026, 11, 15),
            limiter=_fast_edgar_limiter(),
        )
    assert [r.asset for r in rows] == ["AVGO", "NVDA"]
    assert rows[0].as_of == "2026-09-30"
