"""v26 PR 1 regression tests: valuation data integrity & `/max` subtractions.

Covers all 4 live bug fixes with 100% synthetic tickers (`STOCK_CYBER`, `STOCK_NOTES`,
`STOCK_LEASE`, `STOCK_BANK`, `STOCK_PARTIAL`, `STOCK_UNCURATED_DEBT`, `STOCK_SPLIT`,
`STOCK_BAD_SPLIT`, `STOCK_SIGN_FLIP`, `STOCK_POOLING`, `STOCK_DCF`):
1. Convertible/note XBRL debt tags + verified zero-debt filers (`DebtZeroVerified`) with
   strict fail-closed guards for bank/financial filers, partial balance sheets, and
   non-zero uncurated debt liabilities (while excluding operating lease liabilities).
2. NI-adjusted EPS split crosscheck in `domain/share_basis.py` with ZERO tolerance loosening.
3. `ValuationCalcRequest` (`POST /api/valuation/calc`) default `bear_fcf_haircut = 0.85`.
4. `/max` dead valuation helper removal & unified `app.universe.load_spx_sectors()`.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import universe
from app.data import edgar
from app.domain import edgar_facts as ef
from app.domain import share_basis as sb
from app.domain import valuation as v
from app.domain.bars import Bar
from app.main import app
from app.screens import factor_lab, momentum, quick_fact, radar, sectors
from app.screens.valuation import ValuationCalcRequest


def _instant_usd(
    val: float,
    end: str,
    accn: str,
    filed: str,
    form: str = "10-Q",
) -> dict[str, object]:
    return {
        "end": end,
        "val": val,
        "accn": accn,
        "fy": int(end[:4]),
        "fp": "Q4" if form == "10-K" else "Q1",
        "form": form,
        "filed": filed,
    }


def _duration_row(
    val: float,
    start: str,
    end: str,
    accn: str,
    filed: str,
    form: str = "10-Q",
) -> dict[str, object]:
    return {
        "start": start,
        "end": end,
        "val": val,
        "accn": accn,
        "fy": int(end[:4]),
        "fp": "FY" if form == "10-K" else "Q1",
        "form": form,
        "filed": filed,
    }


def _companyfacts_payload(us_gaap: dict[str, dict[str, list[dict[str, object]]]]) -> dict:
    return {
        "cik": 999999,
        "entityName": "Synthetic Corp",
        "facts": {
            "us-gaap": {tag: {"units": units} for tag, units in us_gaap.items()},
        },
    }


def _trading_bars(count: int, close: float, end_day: date = date(2026, 9, 15)) -> list[Bar]:
    days: list[str] = []
    cur = end_day
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return [Bar(d, close, close, close, close, 1_000_000.0) for d in days]


def test_convertible_debt_payoff_and_verified_zero_debt_unlocks_ev_multiples() -> None:
    """`STOCK_CYBER` convertible notes in Q1-Q3 + full payoff in Q4 resolves debt & EV cleanly."""
    quarters = (
        ("2025-08-01", "2025-10-31", "0000999999-25-000011", "2025-11-25", "10-Q", 950e6),
        ("2025-11-01", "2026-01-31", "0000999999-26-000021", "2026-02-25", "10-Q", 500e6),
        ("2026-02-01", "2026-04-30", "0000999999-26-000031", "2026-05-25", "10-Q", 400e6),
        ("2026-05-01", "2026-07-31", "0000999999-26-000041", "2026-09-02", "10-K", None),
    )
    rev_rows: list[dict[str, object]] = []
    op_rows: list[dict[str, object]] = []
    da_rows: list[dict[str, object]] = []
    ni_rows: list[dict[str, object]] = []
    sh_rows: list[dict[str, object]] = []
    eps_rows: list[dict[str, object]] = []
    eq_rows: list[dict[str, object]] = []
    liab_eq_rows: list[dict[str, object]] = []
    cash_rows: list[dict[str, object]] = []
    st_inv_rows: list[dict[str, object]] = []
    op_lease_nc_rows: list[dict[str, object]] = []
    conv_cur_rows: list[dict[str, object]] = []

    for start, end, accn, filed, form, conv_debt in quarters:
        if form == "10-K":
            # Full-year flow rows so Q4 = FY - (Q1+Q2+Q3)
            fy_start = "2025-08-01"
            rev_rows.append(_duration_row(8.0e9, fy_start, end, accn, filed, form))
            op_rows.append(_duration_row(1.2e9, fy_start, end, accn, filed, form))
            da_rows.append(_duration_row(0.4e9, fy_start, end, accn, filed, form))
            ni_rows.append(_duration_row(1.0e9, fy_start, end, accn, filed, form))
            sh_rows.append(_duration_row(700e6, fy_start, end, accn, filed, form))
            eps_rows.append(_duration_row(1.43, fy_start, end, accn, filed, form))
        else:
            rev_rows.append(_duration_row(2.0e9, start, end, accn, filed, form))
            op_rows.append(_duration_row(0.3e9, start, end, accn, filed, form))
            da_rows.append(_duration_row(0.1e9, start, end, accn, filed, form))
            ni_rows.append(_duration_row(0.25e9, start, end, accn, filed, form))
            sh_rows.append(_duration_row(700e6, start, end, accn, filed, form))
            eps_rows.append(_duration_row(0.36, start, end, accn, filed, form))

        eq_rows.append(_instant_usd(5.5e9, end, accn, filed, form))
        liab_eq_rows.append(_instant_usd(20.0e9, end, accn, filed, form))
        cash_rows.append(_instant_usd(2.5e9, end, accn, filed, form))
        st_inv_rows.append(_instant_usd(4.5e9, end, accn, filed, form))
        # Operating lease liabilities must NOT double-count into debt or suppress zero-debt.
        op_lease_nc_rows.append(_instant_usd(0.35e9, end, accn, filed, form))
        if conv_debt is not None:
            conv_cur_rows.append(_instant_usd(conv_debt, end, accn, filed, form))
        else:
            pass

    payload = _companyfacts_payload(
        {
            "RevenueFromContractWithCustomerExcludingAssessedTax": {"USD": rev_rows},
            "OperatingIncomeLoss": {"USD": op_rows},
            "DepreciationDepletionAndAmortization": {"USD": da_rows},
            "NetIncomeLoss": {"USD": ni_rows},
            "WeightedAverageNumberOfDilutedSharesOutstanding": {"shares": sh_rows},
            "EarningsPerShareDiluted": {"USD/shares": eps_rows},
            "StockholdersEquity": {"USD": eq_rows},
            "LiabilitiesAndStockholdersEquity": {"USD": liab_eq_rows},
            "CashAndCashEquivalentsAtCarryingValue": {"USD": cash_rows},
            "AvailableForSaleSecuritiesDebtSecuritiesCurrent": {"USD": st_inv_rows},
            "OperatingLeaseLiabilityNoncurrent": {"USD": op_lease_nc_rows},
            "LineOfCreditFacilityMaximumBorrowingCapacity": {
                "USD": [
                    _instant_usd(400e6, "2026-07-31", "0000999999-26-000041", "2026-09-02", "10-K")
                ]
            },
            "ConvertibleDebtCurrent": {"USD": conv_cur_rows},
        }
    )

    facts = edgar.parse_company_facts("STOCK_CYBER", "0000999999", payload)
    zero_facts = [f for f in facts if f.concept == ef.DEBT_ZERO_VERIFIED_CONCEPT]
    assert [f.end_date for f in zero_facts] == ["2026-07-31"]
    assert zero_facts[0].value == 0.0

    bundle = ef.facts_to_valuation_fundamentals(facts)
    bs_by_date = {r["date"]: r for r in bundle.fundamentals["balance_quarter"]}
    assert bs_by_date["2025-10-31"]["totalDebt"] == pytest.approx(950e6)
    assert bs_by_date["2025-10-31"]["netDebt"] == pytest.approx(950e6 - 7.0e9)
    assert bs_by_date["2026-07-31"]["totalDebt"] == pytest.approx(0.0)
    assert bs_by_date["2026-07-31"]["netDebt"] == pytest.approx(-7.0e9)

    bars = _trading_bars(60, close=200.0)
    val = v.analyze_symbol(
        symbol="STOCK_CYBER",
        name="Synthetic Cyber Co",
        bars=bars,
        fundamentals=bundle.fundamentals,
        share_basis=bundle.share_basis,
    )
    # Market cap = 200 * 700M = 140B; net_debt = -7B -> EV = 133B; rev_ttm = 8B; ebitda_ttm = 1.6B
    assert val.net_debt == pytest.approx(-7.0e9)
    assert val.enterprise_value == pytest.approx(133.0e9)
    assert val.ev_sales_ttm == pytest.approx(133.0 / 8.0, abs=0.02)
    assert val.ev_ebitda_ttm == pytest.approx(133.0 / 1.6, abs=0.02)


@pytest.mark.parametrize(
    ("nc_tag", "cur_tag", "expected_total"),
    [
        ("ConvertibleDebtNoncurrent", "ConvertibleNotesPayableCurrent", 1.5e9),
        ("ConvertibleLongTermNotesPayable", "LongTermDebtAndCapitalLeaseObligationsCurrent", 1.5e9),
        ("LongTermNotesPayable", "NotesPayableCurrent", 1.5e9),
        ("SeniorLongTermNotes", "OtherShortTermBorrowings", 1.5e9),
        ("OtherLongTermDebtNoncurrent", None, 1.2e9),
        (None, "ConvertibleDebt", 1.1e9),
        (None, "ConvertibleNotesPayable", 1.1e9),
        (None, "OtherLongTermDebt", 1.1e9),
    ],
)
def test_expanded_convertible_and_note_debt_chains_resolve_cleanly(
    nc_tag: str | None,
    cur_tag: str | None,
    expected_total: float,
) -> None:
    end, accn, filed = "2026-06-30", "0000888888-26-000010", "2026-08-01"
    us_gaap: dict[str, dict[str, list[dict[str, object]]]] = {
        "StockholdersEquity": {"USD": [_instant_usd(4.0e9, end, accn, filed)]},
        "Liabilities": {"USD": [_instant_usd(3.0e9, end, accn, filed)]},
        "CashCashEquivalentsAndShortTermInvestments": {
            "USD": [_instant_usd(0.5e9, end, accn, filed)]
        },
    }
    if nc_tag is not None:
        us_gaap[nc_tag] = {"USD": [_instant_usd(1.2e9, end, accn, filed)]}
    else:
        pass
    if cur_tag is not None:
        val = 0.3e9 if nc_tag is not None else 1.1e9
        us_gaap[cur_tag] = {"USD": [_instant_usd(val, end, accn, filed)]}
    else:
        pass

    facts = edgar.parse_company_facts("STOCK_NOTES", "0000888888", _companyfacts_payload(us_gaap))
    assert not any(f.concept == ef.DEBT_ZERO_VERIFIED_CONCEPT for f in facts)
    bundle = ef.facts_to_valuation_fundamentals(facts)
    bs = bundle.fundamentals["balance_quarter"][0]
    assert bs["totalDebt"] == pytest.approx(expected_total)
    assert bs["netDebt"] == pytest.approx(expected_total - 0.5e9)


def test_debt_zero_verified_is_strictly_fail_closed_for_banks_partial_bs_and_uncurated_debt() -> (
    None
):
    end, accn, filed = "2026-06-30", "0000777777-26-000001", "2026-08-05"

    # 1) Bank filer (with Deposits / NetInterestIncome) NEVER receives DebtZeroVerified = 0.0.
    bank_payload = _companyfacts_payload(
        {
            "StockholdersEquity": {"USD": [_instant_usd(25e9, end, accn, filed)]},
            "Liabilities": {"USD": [_instant_usd(220e9, end, accn, filed)]},
            "CashAndCashEquivalentsAtCarryingValue": {
                "USD": [_instant_usd(18e9, end, accn, filed)]
            },
            "Deposits": {"USD": [_instant_usd(190e9, end, accn, filed)]},
            "InterestIncomeExpenseNet": {
                "USD": [_duration_row(2.4e9, "2026-04-01", end, accn, filed)]
            },
        }
    )
    bank_facts = edgar.parse_company_facts("STOCK_BANK", "0000777777", bank_payload)
    assert not any(f.concept == ef.DEBT_ZERO_VERIFIED_CONCEPT for f in bank_facts)
    bank_bundle = ef.facts_to_valuation_fundamentals(bank_facts)
    assert bank_bundle.fundamentals["balance_quarter"][0]["totalDebt"] is None
    assert bank_bundle.fundamentals["balance_quarter"][0]["netDebt"] is None

    # Domain defense-in-depth: SIC 6021 financial submission rejects manual DebtZeroVerified.
    manual_bank_facts = [
        *bank_facts,
        ef.FinancialFact(
            "STOCK_BANK",
            "0000777777",
            "us-gaap",
            ef.DEBT_ZERO_VERIFIED_CONCEPT,
            "",
            end,
            0.0,
            "USD",
            "10-Q",
            accn,
            filed,
        ),
    ]
    sic_bundle = ef.facts_to_valuation_fundamentals(
        [f for f in manual_bank_facts if f.concept != "InterestIncomeExpenseNet"],
        submission={"sic": "6021"},
    )
    assert sic_bundle.fundamentals["balance_quarter"][0]["totalDebt"] is None

    # 2) Incomplete balance sheets missing Liabilities, Equity, or Cash NEVER emit DebtZeroVerified.
    for missing_key in (
        "StockholdersEquity",
        "Liabilities",
        "CashAndCashEquivalentsAtCarryingValue",
    ):
        partial_gaap = {
            "StockholdersEquity": {"USD": [_instant_usd(4e9, end, accn, filed)]},
            "Liabilities": {"USD": [_instant_usd(1e9, end, accn, filed)]},
            "CashAndCashEquivalentsAtCarryingValue": {"USD": [_instant_usd(2e9, end, accn, filed)]},
        }
        partial_gaap.pop(missing_key)
        p_facts = edgar.parse_company_facts(
            "STOCK_PARTIAL", "0000666666", _companyfacts_payload(partial_gaap)
        )
        assert not any(f.concept == ef.DEBT_ZERO_VERIFIED_CONCEPT for f in p_facts)
        p_bundle = ef.facts_to_valuation_fundamentals(p_facts)
        if p_bundle.fundamentals.get("balance_quarter"):
            assert p_bundle.fundamentals["balance_quarter"][0]["totalDebt"] is None
            assert p_bundle.fundamentals["balance_quarter"][0]["netDebt"] is None
        else:
            pass

    # 3) Non-zero uncurated debt liability (`FinanceLeaseLiabilityNoncurrent`)
    #    blocks DebtZeroVerified fail-closed rather than misreporting 0 debt.
    uncurated_payload = _companyfacts_payload(
        {
            "StockholdersEquity": {"USD": [_instant_usd(4e9, end, accn, filed)]},
            "Liabilities": {"USD": [_instant_usd(1.5e9, end, accn, filed)]},
            "CashAndCashEquivalentsAtCarryingValue": {"USD": [_instant_usd(2e9, end, accn, filed)]},
            "FinanceLeaseLiabilityNoncurrent": {"USD": [_instant_usd(75e6, end, accn, filed)]},
        }
    )
    u_facts = edgar.parse_company_facts("STOCK_UNCURATED_DEBT", "0000555555", uncurated_payload)
    assert not any(f.concept == ef.DEBT_ZERO_VERIFIED_CONCEPT for f in u_facts)
    u_bundle = ef.facts_to_valuation_fundamentals(u_facts)
    assert u_bundle.fundamentals["balance_quarter"][0]["totalDebt"] is None

    # 4) Explicit debt added in a later restatement overrides an earlier DebtZeroVerified filing.
    restated_facts = [
        ef.FinancialFact(
            "STOCK_CYBER",
            "0000999999",
            "us-gaap",
            "StockholdersEquity",
            "",
            end,
            4e9,
            "USD",
            "10-K",
            accn,
            filed,
        ),
        ef.FinancialFact(
            "STOCK_CYBER",
            "0000999999",
            "us-gaap",
            "Liabilities",
            "",
            end,
            1e9,
            "USD",
            "10-K",
            accn,
            filed,
        ),
        ef.FinancialFact(
            "STOCK_CYBER",
            "0000999999",
            "us-gaap",
            "CashAndCashEquivalentsAtCarryingValue",
            "",
            end,
            2e9,
            "USD",
            "10-K",
            accn,
            filed,
        ),
        ef.FinancialFact(
            "STOCK_CYBER",
            "0000999999",
            "us-gaap",
            ef.DEBT_ZERO_VERIFIED_CONCEPT,
            "",
            end,
            0.0,
            "USD",
            "10-K",
            accn,
            filed,
        ),
        ef.FinancialFact(
            "STOCK_CYBER",
            "0000999999",
            "us-gaap",
            "LongTermNotesPayable",
            "",
            end,
            120e6,
            "USD",
            "10-K/A",
            "0000999999-26-000099",
            "2026-10-01",
        ),
    ]
    r_bundle = ef.facts_to_valuation_fundamentals(restated_facts)
    assert r_bundle.fundamentals["balance_quarter"][0]["totalDebt"] == pytest.approx(120e6)


def test_share_basis_ni_adjusted_eps_split_crosscheck_with_zero_tolerance_loosening() -> None:
    """Exact 4:1 split + NI restatement passes without loosening tolerances; false splits fail."""
    assert sb.EPS_CROSSCHECK_TOL == 0.02
    assert sb.EPS_PENNY_ROUNDING_HALF == 0.0055
    assert sb.NET_INCOME_CONCEPTS == ef.NET_INCOME_CONCEPTS

    def _mk_period(
        sym: str,
        start: str,
        end: str,
        old_accn: str,
        old_filed: str,
        new_accn: str,
        new_filed: str,
        *,
        sh_old: float,
        sh_new: float,
        eps_old: float,
        eps_new: float,
        ni_old: float | None,
        ni_new: float | None,
    ) -> list[ef.FinancialFact]:
        out = [
            ef.FinancialFact(
                sym,
                "0001",
                "us-gaap",
                "WeightedAverageNumberOfDilutedSharesOutstanding",
                start,
                end,
                sh_old,
                "shares",
                "10-Q",
                old_accn,
                old_filed,
            ),
            ef.FinancialFact(
                sym,
                "0001",
                "us-gaap",
                "WeightedAverageNumberOfDilutedSharesOutstanding",
                start,
                end,
                sh_new,
                "shares",
                "10-Q",
                new_accn,
                new_filed,
            ),
            ef.FinancialFact(
                sym,
                "0001",
                "us-gaap",
                "EarningsPerShareDiluted",
                start,
                end,
                eps_old,
                "USD/shares",
                "10-Q",
                old_accn,
                old_filed,
            ),
            ef.FinancialFact(
                sym,
                "0001",
                "us-gaap",
                "EarningsPerShareDiluted",
                start,
                end,
                eps_new,
                "USD/shares",
                "10-Q",
                new_accn,
                new_filed,
            ),
        ]
        if ni_old is not None:
            out.append(
                ef.FinancialFact(
                    sym,
                    "0001",
                    "us-gaap",
                    "NetIncomeLoss",
                    start,
                    end,
                    ni_old,
                    "USD",
                    "10-Q",
                    old_accn,
                    old_filed,
                )
            )
        else:
            pass
        if ni_new is not None:
            out.append(
                ef.FinancialFact(
                    sym,
                    "0001",
                    "us-gaap",
                    "NetIncomeLoss",
                    start,
                    end,
                    ni_new,
                    "USD",
                    "10-Q",
                    new_accn,
                    new_filed,
                )
            )
        else:
            pass
        return out

    # 1) Exact 4:1 split + -187.88M -> -174.42M NI restatement (EPS -0.75 -> -0.17, raw 4.412x)
    #    and -221.88M -> -201.19M (EPS -0.89 -> -0.20, raw 4.450x) verifies cleanly as 4:1.
    split_facts = [
        *_mk_period(
            "STOCK_SPLIT",
            "2025-02-01",
            "2025-04-30",
            "accn-25-q1",
            "2025-06-04",
            "accn-26-q1",
            "2026-06-04",
            sh_old=250.3e6,
            sh_new=1001.2e6,
            eps_old=-0.75,
            eps_new=-0.17,
            ni_old=-187.88e6,
            ni_new=-174.42e6,
        ),
        *_mk_period(
            "STOCK_SPLIT",
            "2025-05-01",
            "2025-07-31",
            "accn-25-q2",
            "2025-08-28",
            "accn-26-q2",
            "2026-08-28",
            sh_old=249.3e6,
            sh_new=997.2e6,
            eps_old=-0.89,
            eps_new=-0.20,
            ni_old=-221.88e6,
            ni_new=-201.19e6,
        ),
    ]
    rep = sb.infer_share_basis(split_facts)
    assert rep.status == "verified"
    assert rep.conflict_notes == ()
    assert len(rep.events) == 1
    assert rep.events[0].ratio == pytest.approx(4.0)
    assert rep.events[0].ratio_label == "4:1"

    # Single-period restatement also confirms via NI-adjusted EPS (`eps_confirmed = True`).
    rep_single = sb.infer_share_basis(split_facts[:6])
    assert rep_single.status == "verified"
    assert len(rep_single.events) == 1 and rep_single.events[0].ratio_label == "4:1"

    # 2) Mismatched share ratio (3:1 shares vs 4:1 NI-adjusted EPS) MUST fail `conflict`.
    bad_ratio_facts = _mk_period(
        "STOCK_BAD_SPLIT",
        "2025-02-01",
        "2025-04-30",
        "accn-old",
        "2025-06-04",
        "accn-new",
        "2026-06-04",
        sh_old=250.3e6,
        sh_new=750.9e6,
        eps_old=-0.75,
        eps_new=-0.17,
        ni_old=-187.88e6,
        ni_new=-174.42e6,
    )
    rep_bad = sb.infer_share_basis(bad_ratio_facts)
    assert rep_bad.status == "conflict"
    assert rep_bad.events == ()

    # 3) Sign-flip NI (`ni_old * ni_new <= 0`) MUST NOT bypass split validation.
    sign_flip_facts = _mk_period(
        "STOCK_SIGN_FLIP",
        "2025-02-01",
        "2025-04-30",
        "accn-old",
        "2025-06-04",
        "accn-new",
        "2026-06-04",
        sh_old=100e6,
        sh_new=400e6,
        eps_old=0.40,
        eps_new=0.10,
        ni_old=-40e6,
        ni_new=40e6,
    )
    rep_flip = sb.infer_share_basis(sign_flip_facts)
    assert rep_flip.status == "conflict"
    assert rep_flip.events == ()

    # 4) Common-control M&A pooling restatement (shares 2x, NI 2x, EPS unchanged 1.00 -> 1.00)
    #    MUST fail `conflict` rather than misclassifying an unsplit 1:1 EPS as a 2:1 stock split.
    pooling_facts = _mk_period(
        "STOCK_POOLING",
        "2025-02-01",
        "2025-04-30",
        "accn-old",
        "2025-06-04",
        "accn-new",
        "2026-06-04",
        sh_old=100e6,
        sh_new=200e6,
        eps_old=1.00,
        eps_new=1.00,
        ni_old=100e6,
        ni_new=200e6,
    )
    rep_pool = sb.infer_share_basis(pooling_facts)
    assert rep_pool.status == "conflict"
    assert rep_pool.events == ()


def test_faded_dcf_default_bear_fcf_haircut_succeeds_over_http_api() -> None:
    req = ValuationCalcRequest(method="faded_dcf", bear=5.0, base=10.0, bull=15.0)
    assert req.bear_fcf_haircut == pytest.approx(0.85)

    with TestClient(app) as client:
        resp = client.post(
            "/api/valuation/calc",
            json={
                "method": "faded_dcf",
                "symbol": "STOCK_DCF",
                "price": 100.0,
                "fcf": 5.0e9,
                "net_debt": -2.0e9,
                "shares": 1.0e9,
                "discount_rate": 10.0,
                "terminal_growth": 3.0,
                "bear": 5.0,
                "base": 10.0,
                "bull": 15.0,
            },
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    expected = v.calculate_scenarios(
        v.CalcSpec(
            method="faded_dcf",
            symbol="STOCK_DCF",
            price=100.0,
            fcf=5.0e9,
            net_debt=-2.0e9,
            shares=1.0e9,
            discount_rate=10.0,
            terminal_growth=3.0,
            bear=5.0,
            base=10.0,
            bull=15.0,
        )
    )
    assert [s["target_price"] for s in body["scenarios"]] == [
        s.target_price for s in expected.scenarios
    ]


def test_max_dead_valuation_helpers_removed_and_spx_sectors_loader_unified() -> None:
    for dead_fn in (
        "compute_quick_multiples",
        "history_stats",
        "cash_flow_path",
        "cash_flow_path_faded",
        "dcf_per_share",
    ):
        assert not hasattr(v, dead_fn)

    loaded = universe.load_spx_sectors()
    assert len(loaded) >= 500
    assert set(loaded.values()).issubset(universe.XL)

    # Returned map is a fresh defensive copy so caller mutation cannot poison the cache.
    loaded["SYNTH_MUTATION_TEST"] = "XLK"
    assert "SYNTH_MUTATION_TEST" not in universe.load_spx_sectors()

    # All 5 screens share `universe.load_spx_sectors` with zero local file-loader duplication.
    assert sectors._spx_sectors is universe.load_spx_sectors
    assert momentum._spx_sectors is universe.load_spx_sectors
    assert not hasattr(quick_fact, "_load_spx_sector_etfs")
    assert not hasattr(radar, "_load_spx_sector_map")
    assert not hasattr(factor_lab, "_load_spx_sectors")
