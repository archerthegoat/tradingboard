"""SEC EDGAR public JSON API adapter (official US GAAP filings, zero API key required).

Fair-access compliance:
- Requires `SEC_USER_AGENT` from environment (e.g. `TradingBoard/2.4 contact@example.com`).
  Never hardcodes a personal email or identity in source control.
- Paces all requests through `EdgarRateLimiter` (default 8 req/s, safely under SEC's 10 req/s cap).
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from app.domain.edgar_facts import (
    CASH_AND_ST_CONCEPTS,
    CASH_CONCEPTS,
    COVER_PAGE_SHARES_CONCEPT,
    CURATED_CONCEPTS,
    CURATED_DEBT_CONCEPTS,
    DEBT_ZERO_VERIFIED_CONCEPT,
    DEI_CONCEPTS,
    EQUITY_CONCEPTS,
    FINANCIAL_BALANCE_CONCEPTS,
    FINANCIAL_INDICATOR_CONCEPTS,
    IFRS_20F_FORMS,
    LIABILITIES_CONCEPTS,
    SEC_FORMS,
    FinancialFact,
)

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
DATA_BASE_URL = "https://data.sec.gov"
DEFAULT_RATE_PER_SEC = 8.0
ALLOWED_UNITS = frozenset({"USD", "shares", "USD/shares"})
ALL_SEC_FORMS: frozenset[str] = SEC_FORMS | IFRS_20F_FORMS
COMMON_SHARES_FALLBACK_CONCEPT = "CommonStockSharesOutstanding"
NON_SEC_CIK = "NON_SEC"
NOT_APPLICABLE_FORM = "NOT_APPLICABLE"
_RAW_FINANCIAL_FILER_CONCEPTS: frozenset[str] = (
    FINANCIAL_INDICATOR_CONCEPTS | FINANCIAL_BALANCE_CONCEPTS
)
_RAW_CASH_ANCHOR_CONCEPTS: frozenset[str] = frozenset({*CASH_AND_ST_CONCEPTS, *CASH_CONCEPTS})
# Uncurated US-GAAP financial-debt/note/credit-line/finance-lease balance-sheet liabilities that
# fail-closed suppress `DebtZeroVerified = 0.0` (excludes ASC 842 operating lease liabilities,
# marketable debt-security investment assets, and undrawn credit-facility capacity disclosures).
_UNCURATED_DEBT_CONCEPTS: frozenset[str] = frozenset(
    {
        "DebtLongtermAndShorttermCombinedAmount",
        "NotesPayable",
        "NotesAndLoansPayable",
        "NotesAndLoansPayableCurrent",
        "NotesAndLoansPayableNoncurrent",
        "LoansPayable",
        "LoansPayableCurrent",
        "LoansPayableToBank",
        "LoansPayableToBankCurrent",
        "LongTermLoansFromBank",
        "LinesOfCreditCurrent",
        "LineOfCredit",
        "LongTermLineOfCredit",
        "RevolvingCreditFacility",
        "SecuredDebt",
        "SecuredDebtCurrent",
        "SecuredLongTermDebt",
        "UnsecuredDebt",
        "UnsecuredDebtCurrent",
        "UnsecuredLongTermDebt",
        "SubordinatedDebt",
        "SubordinatedLongTermDebt",
        "JuniorSubordinatedNotes",
        "JuniorSubordinatedDebentureOwedToUnconsolidatedSubsidiaryTrust",
        "SeniorNotes",
        "SeniorNotesCurrent",
        "MediumTermNotes",
        "ConvertibleSubordinatedDebt",
        "ConvertibleSubordinatedDebtCurrent",
        "ConvertibleSubordinatedDebtNoncurrent",
        "DebtInstrumentCarryingAmount",
        "LongTermDebtFairValue",
        "FinanceLeaseLiability",
        "FinanceLeaseLiabilityCurrent",
        "FinanceLeaseLiabilityNoncurrent",
        "CapitalLeaseObligations",
        "CapitalLeaseObligationsCurrent",
        "CapitalLeaseObligationsNoncurrent",
        "OtherBorrowings",
        "FederalHomeLoanBankAdvancesLongTerm",
        "FederalFundsPurchasedAndSecuritiesSoldUnderAgreementsToRepurchase",
        "SecuritiesSoldUnderAgreementsToRepurchase",
    }
)

# Ordered (priority-descending) `ifrs-full` tag -> canonical concept mapping (USD/shares only).
# Lower priority index wins if a filing reports multiple aliases on the same period & accession.
IFRS_CONCEPT_PRIORITY: tuple[tuple[str, str], ...] = (
    ("RevenueFromContractsWithCustomers", "RevenueFromContractWithCustomerExcludingAssessedTax"),
    ("Revenue", "Revenues"),
    ("CostOfSales", "CostOfRevenue"),
    ("GrossProfit", "GrossProfit"),
    ("ProfitLossFromOperatingActivities", "OperatingIncomeLoss"),
    ("ProfitLossAttributableToOwnersOfParent", "NetIncomeLoss"),
    ("ProfitLoss", "ProfitLoss"),
    ("CashFlowsFromUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivities"),
    (
        "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
        "PaymentsToAcquirePropertyPlantAndEquipment",
    ),
    (
        "PurchaseOfPropertyPlantAndEquipmentIntangibleAssetsOtherThanGoodwillInvestmentPropertyAndOtherNoncurrentAssets",
        "PaymentsToAcquirePropertyPlantAndEquipmentAndIntangibleAssets",
    ),
    ("EquityAttributableToOwnersOfParent", "StockholdersEquity"),
    ("Equity", "StockholdersEquity"),
    ("CashAndCashEquivalents", "CashAndCashEquivalentsAtCarryingValue"),
    ("TradeAndOtherCurrentReceivables", "AccountsReceivableNetCurrent"),
    ("NoncurrentBorrowings", "LongTermDebtNoncurrent"),
    ("CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings", "DebtCurrent"),
    ("AdjustedWeightedAverageShares", "WeightedAverageNumberOfDilutedSharesOutstanding"),
    ("WeightedAverageShares", "WeightedAverageNumberOfSharesOutstandingBasic"),
    ("NumberOfSharesOutstanding", COVER_PAGE_SHARES_CONCEPT),
    ("NumberOfSharesIssued", COVER_PAGE_SHARES_CONCEPT),
    ("DilutedEarningsLossPerShare", "EarningsPerShareDiluted"),
    ("BasicEarningsLossPerShare", "EarningsPerShareBasic"),
)
IFRS_TO_CANONICAL: dict[str, tuple[int, str]] = {
    tag: (idx, canon) for idx, (tag, canon) in enumerate(IFRS_CONCEPT_PRIORITY)
}


class SecConfigError(RuntimeError):
    """Raised when `SEC_USER_AGENT` is missing or invalid."""


@dataclass(frozen=True)
class SubmissionSummary:
    cik: str
    entity_name: str | None
    sic: str | None
    sic_description: str | None
    latest_form: str | None
    latest_accn: str | None
    latest_filed: str | None
    is_ifrs_20f: bool


def user_agent() -> str:
    """Read required `SEC_USER_AGENT` from environment; never fall back to a repo constant."""
    raw = os.environ.get("SEC_USER_AGENT", "").strip()
    if not raw or len(raw) < 5:
        raise SecConfigError(
            "未配置 SEC_USER_AGENT（SEC EDGAR 要求提供应用名与联系邮箱，"
            "如 'TradingBoard/2.4 you@example.com'）"
        )
    else:
        return raw


def is_configured() -> bool:
    raw = os.environ.get("SEC_USER_AGENT", "").strip()
    return len(raw) >= 5


def format_cik(raw: int | str) -> str:
    digits = "".join(ch for ch in str(raw).strip() if ch.isdigit())
    if not digits:
        raise ValueError(f"无效 SEC CIK: {raw!r}")
    else:
        return digits.zfill(10)


class EdgarRateLimiter:
    """Thread-safe pacing limiter staying strictly under SEC's 10 req/s fair-access limit."""

    def __init__(
        self,
        rate_per_sec: float = DEFAULT_RATE_PER_SEC,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if rate_per_sec <= 0 or rate_per_sec > 10.0:
            raise ValueError("SEC EDGAR rate_per_sec must be in (0, 10]")
        else:
            pass
        self.rate_per_sec = float(rate_per_sec)
        self._clock = clock
        self._sleeper = sleeper
        self._next_allowed = 0.0
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._next_allowed = 0.0

    def acquire(self) -> float:
        interval = 1.0 / self.rate_per_sec
        with self._lock:
            now = float(self._clock())
            if self._next_allowed <= now:
                wait = 0.0
                self._next_allowed = now + interval
            else:
                wait = self._next_allowed - now
                self._next_allowed = self._next_allowed + interval
        if wait > 0.0:
            self._sleeper(wait)
        else:
            pass
        return wait


RATE_LIMITER = EdgarRateLimiter()


def client(ua: str | None = None) -> httpx.Client:
    """Create an httpx client configured with the mandatory SEC `User-Agent` header."""
    resolved_ua = ua.strip() if ua is not None and ua.strip() else user_agent()
    return httpx.Client(
        base_url=DATA_BASE_URL,
        headers={
            "User-Agent": resolved_ua,
            "Accept": "application/json",
            "Accept-Encoding": "gzip, deflate",
        },
        timeout=30.0,
    )


def parse_company_tickers(payload: object) -> dict[str, tuple[str, str]]:
    """Parse SEC `company_tickers.json` into `{SYMBOL: (cik10, title)}`.

    Preserves shared CIKs (e.g. `GOOG` and `GOOGL` both map to Alphabet's CIK) and adds
    dot/hyphen share-class aliases (`BRK.B` <-> `BRK-B`).
    """
    if not isinstance(payload, dict):
        raise ValueError("SEC company_tickers returned non-object JSON")
    else:
        pass
    out: dict[str, tuple[str, str]] = {}
    for entry in payload.values():
        if not isinstance(entry, dict):
            continue
        else:
            pass
        ticker_raw = entry.get("ticker")
        cik_raw = entry.get("cik_str")
        title_raw = entry.get("title")
        if not isinstance(ticker_raw, str) or cik_raw is None:
            continue
        else:
            pass
        sym = ticker_raw.strip().upper()
        if not sym:
            continue
        else:
            pass
        try:
            cik10 = format_cik(cik_raw)
        except ValueError:
            continue
        title = str(title_raw).strip() if title_raw is not None else ""
        out[sym] = (cik10, title)
        if "-" in sym:
            dot_alias = sym.replace("-", ".")
            if dot_alias not in out:
                out[dot_alias] = (cik10, title)
            else:
                pass
        elif "." in sym:
            dash_alias = sym.replace(".", "-")
            if dash_alias not in out:
                out[dash_alias] = (cik10, title)
            else:
                pass
        else:
            pass
    return out


def fetch_company_tickers(
    http: httpx.Client, *, limiter: EdgarRateLimiter | None = None
) -> dict[str, tuple[str, str]]:
    bucket = RATE_LIMITER if limiter is None else limiter
    bucket.acquire()
    response = http.get(TICKERS_URL)
    response.raise_for_status()
    return parse_company_tickers(response.json())


def parse_submissions(payload: object, *, fallback_cik: str | None = None) -> SubmissionSummary:
    """Parse SEC `/submissions/CIK{cik10}.json` for latest 10-K/10-Q accession and 20-F status."""
    if not isinstance(payload, dict):
        raise ValueError("SEC submissions returned non-object JSON")
    else:
        pass
    raw_cik = payload.get("cik") or fallback_cik
    if raw_cik is None:
        raise ValueError("SEC submissions missing CIK")
    else:
        pass
    cik10 = format_cik(raw_cik)
    entity_name = str(payload.get("name")).strip() if payload.get("name") else None
    sic = str(payload.get("sic")).strip() if payload.get("sic") else None
    sic_desc = str(payload.get("sicDescription")).strip() if payload.get("sicDescription") else None

    filings = payload.get("filings") if isinstance(payload.get("filings"), dict) else {}
    recent = filings.get("recent") if isinstance(filings.get("recent"), dict) else {}
    forms = recent.get("form") if isinstance(recent.get("form"), list) else []
    accns = recent.get("accessionNumber") if isinstance(recent.get("accessionNumber"), list) else []
    filed_dates = recent.get("filingDate") if isinstance(recent.get("filingDate"), list) else []

    count = min(len(forms), len(accns), len(filed_dates))
    latest_us: tuple[str, str, str] | None = None
    latest_foreign: tuple[str, str, str] | None = None
    for idx in range(count):
        form = str(forms[idx]).strip().upper()
        accn = str(accns[idx]).strip()
        filed = str(filed_dates[idx]).strip()[:10]
        if not accn or len(filed) != 10:
            continue
        else:
            pass
        if form in SEC_FORMS:
            cand = (filed, accn, form)
            if latest_us is None or (cand[0], cand[1]) > (latest_us[0], latest_us[1]):
                latest_us = cand
            else:
                pass
        elif form in IFRS_20F_FORMS:
            cand = (filed, accn, form)
            if latest_foreign is None or (cand[0], cand[1]) > (
                latest_foreign[0],
                latest_foreign[1],
            ):
                latest_foreign = cand
            else:
                pass
        else:
            pass

    if latest_us is not None:
        return SubmissionSummary(
            cik=cik10,
            entity_name=entity_name,
            sic=sic,
            sic_description=sic_desc,
            latest_form=latest_us[2],
            latest_accn=latest_us[1],
            latest_filed=latest_us[0],
            is_ifrs_20f=False,
        )
    else:
        return SubmissionSummary(
            cik=cik10,
            entity_name=entity_name,
            sic=sic,
            sic_description=sic_desc,
            latest_form=latest_foreign[2] if latest_foreign is not None else None,
            latest_accn=latest_foreign[1] if latest_foreign is not None else None,
            latest_filed=latest_foreign[0] if latest_foreign is not None else None,
            is_ifrs_20f=latest_foreign is not None,
        )


def fetch_submissions(
    http: httpx.Client,
    cik: str,
    *,
    limiter: EdgarRateLimiter | None = None,
) -> SubmissionSummary:
    cik10 = format_cik(cik)
    bucket = RATE_LIMITER if limiter is None else limiter
    bucket.acquire()
    response = http.get(f"/submissions/CIK{cik10}.json")
    response.raise_for_status()
    return parse_submissions(response.json(), fallback_cik=cik10)


def _parse_instant_share_buckets(
    node: object,
) -> dict[tuple[str, str], tuple[float, str, str]]:
    """Parse instant `shares` rows grouped by `(end_date, accn)`, dropping multi-class buckets."""
    if not isinstance(node, dict):
        return {}
    else:
        pass
    units = node.get("units") if isinstance(node.get("units"), dict) else {}
    rows = units.get("shares")
    if not isinstance(rows, list):
        return {}
    else:
        pass
    buckets: dict[tuple[str, str], list[tuple[float, str, str]]] = {}
    for entry in rows:
        if not isinstance(entry, dict):
            continue
        else:
            pass
        form = str(entry.get("form") or "").strip().upper()
        if form not in ALL_SEC_FORMS:
            continue
        else:
            pass
        raw_val = entry.get("val")
        if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
            continue
        else:
            pass
        val = float(raw_val)
        if not math.isfinite(val):
            continue
        else:
            pass
        end_raw = str(entry.get("end") or "").strip()[:10]
        filed_raw = str(entry.get("filed") or "").strip()[:10]
        accn_raw = str(entry.get("accn") or "").strip()
        if len(end_raw) != 10 or len(filed_raw) != 10 or not accn_raw or end_raw > filed_raw:
            continue
        else:
            pass
        buckets.setdefault((end_raw, accn_raw), []).append((val, form, filed_raw))

    clean: dict[tuple[str, str], tuple[float, str, str]] = {}
    for bucket_key, bucket_entries in buckets.items():
        distinct_vals = {v for v, _, _ in bucket_entries}
        if len(distinct_vals) != 1:
            continue
        else:
            pass
        only_val = next(iter(distinct_vals))
        if only_val <= 0.0:
            continue
        else:
            pass
        _, best_form, best_filed = max(bucket_entries, key=lambda item: (item[2], item[1]))
        clean[bucket_key] = (only_val, best_form, best_filed)
    return clean


def _extract_taxonomy_facts(
    sym_upper: str,
    cik10: str,
    taxonomy: str,
    section: dict[str, object],
    *,
    concepts: frozenset[str],
    alias_map: dict[str, tuple[int, str]] | None = None,
) -> list[FinancialFact]:
    """Parse `us-gaap` or `ifrs-full` facts across `10-K/10-Q/20-F/40-F` (USD/shares only)."""
    out: list[FinancialFact] = []
    best_by_pk: dict[tuple[str, str, str, str, str], tuple[int, FinancialFact]] = {}
    direct_prio = (len(alias_map) + 1) if alias_map is not None else 0

    for raw_tag, node in section.items():
        if not isinstance(node, dict):
            continue
        else:
            pass
        if alias_map is not None:
            mapped = alias_map.get(raw_tag)
            if mapped is not None:
                prio, canon_concept = mapped
            elif raw_tag in concepts:
                prio, canon_concept = direct_prio, raw_tag
            else:
                continue
        else:
            prio, canon_concept = 0, raw_tag
        if canon_concept not in concepts:
            continue
        else:
            pass
        units = node.get("units") if isinstance(node.get("units"), dict) else {}
        for unit, rows in units.items():
            if unit not in ALLOWED_UNITS or not isinstance(rows, list):
                continue
            else:
                pass
            for entry in rows:
                if not isinstance(entry, dict):
                    continue
                else:
                    pass
                form = str(entry.get("form") or "").strip().upper()
                if form not in ALL_SEC_FORMS:
                    continue
                else:
                    pass
                raw_val = entry.get("val")
                if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                    continue
                else:
                    pass
                val = float(raw_val)
                if not math.isfinite(val):
                    continue
                else:
                    pass
                end_raw = str(entry.get("end") or "").strip()[:10]
                filed_raw = str(entry.get("filed") or "").strip()[:10]
                accn_raw = str(entry.get("accn") or "").strip()
                start_raw = str(entry.get("start") or "").strip()[:10]
                if len(end_raw) != 10 or len(filed_raw) != 10 or not accn_raw:
                    continue
                else:
                    pass
                start_norm = start_raw if len(start_raw) == 10 else ""
                fact = FinancialFact(
                    symbol=sym_upper,
                    cik=cik10,
                    taxonomy=taxonomy,
                    concept=canon_concept,
                    start_date=start_norm,
                    end_date=end_raw,
                    value=val,
                    unit=unit,
                    form=form,
                    accn=accn_raw,
                    filed=filed_raw,
                )
                if alias_map is None:
                    out.append(fact)
                else:
                    pk = (canon_concept, start_norm, end_raw, unit, accn_raw)
                    prev = best_by_pk.get(pk)
                    if (
                        prev is None
                        or prio < prev[0]
                        or (prio == prev[0] and fact.filed > prev[1].filed)
                    ):
                        best_by_pk[pk] = (prio, fact)
                    else:
                        pass
    if alias_map is None:
        return out
    else:
        return [item[1] for item in best_by_pk.values()]


def _has_valid_sec_numeric_entry(node: object) -> bool:
    if not isinstance(node, dict):
        return False
    else:
        pass
    units = node.get("units") if isinstance(node.get("units"), dict) else {}
    for unit, rows in units.items():
        if unit not in ALLOWED_UNITS or not isinstance(rows, list):
            continue
        else:
            pass
        for entry in rows:
            if not isinstance(entry, dict):
                continue
            else:
                pass
            form = str(entry.get("form") or "").strip().upper()
            if form not in ALL_SEC_FORMS:
                continue
            else:
                pass
            raw_val = entry.get("val")
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                continue
            else:
                pass
            if math.isfinite(float(raw_val)):
                return True
            else:
                pass
    return False


def _iter_instant_usd_sec_rows(
    node: object,
) -> list[tuple[str, str, float, str, str]]:
    """Yield `(end_date, accn, value, form, filed)` for valid US-GAAP instant USD rows."""
    if not isinstance(node, dict):
        return []
    else:
        pass
    units = node.get("units") if isinstance(node.get("units"), dict) else {}
    rows = units.get("USD")
    if not isinstance(rows, list):
        return []
    else:
        pass
    parsed: list[tuple[str, str, float, str, str]] = []
    for entry in rows:
        if not isinstance(entry, dict):
            continue
        else:
            pass
        form = str(entry.get("form") or "").strip().upper()
        if form not in SEC_FORMS:
            continue
        else:
            pass
        raw_val = entry.get("val")
        if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
            continue
        else:
            pass
        val = float(raw_val)
        if not math.isfinite(val):
            continue
        else:
            pass
        start_raw = str(entry.get("start") or "").strip()[:10]
        if len(start_raw) == 10:
            continue
        else:
            pass
        end_raw = str(entry.get("end") or "").strip()[:10]
        filed_raw = str(entry.get("filed") or "").strip()[:10]
        accn_raw = str(entry.get("accn") or "").strip()
        if len(end_raw) != 10 or len(filed_raw) != 10 or not accn_raw or end_raw > filed_raw:
            continue
        else:
            pass
        parsed.append((end_raw, accn_raw, val, form, filed_raw))
    return parsed


def _emit_verified_zero_debt_facts(
    sym_upper: str,
    cik10: str,
    us_gaap: dict[str, object],
    *,
    concepts: frozenset[str],
) -> list[FinancialFact]:
    """Emit `DebtZeroVerified = 0.0` strictly for complete non-financial zero-debt balance sheets.

    Fail-closed guards:
    - Never emits for financial/bank/insurer filers (`_RAW_FINANCIAL_FILER_CONCEPTS`).
    - Requires instant USD Equity + Liabilities + Cash on the exact same `(end_date, accn)`.
    - Never emits when any curated debt concept (extracted directly) or non-zero uncurated
      financial-debt/borrowing/note/finance-lease concept exists on `(end_date, accn)`.
      Operating lease liabilities (`OperatingLeaseLiability*`) are intentionally excluded.
    """
    if DEBT_ZERO_VERIFIED_CONCEPT not in concepts or not us_gaap:
        return []
    else:
        pass
    if any(_has_valid_sec_numeric_entry(us_gaap.get(tag)) for tag in _RAW_FINANCIAL_FILER_CONCEPTS):
        return []
    else:
        pass

    equity_buckets: dict[tuple[str, str], tuple[str, str]] = {}
    for tag in EQUITY_CONCEPTS:
        for end_raw, accn_raw, _val, form, filed_raw in _iter_instant_usd_sec_rows(
            us_gaap.get(tag)
        ):
            key = (end_raw, accn_raw)
            cand = (filed_raw, form)
            prev = equity_buckets.get(key)
            if prev is None or cand > prev:
                equity_buckets[key] = cand
            else:
                pass

    liab_buckets: dict[tuple[str, str], tuple[str, str]] = {}
    for tag in LIABILITIES_CONCEPTS:
        for end_raw, accn_raw, val, form, filed_raw in _iter_instant_usd_sec_rows(us_gaap.get(tag)):
            if val < 0.0:
                continue
            else:
                pass
            key = (end_raw, accn_raw)
            cand = (filed_raw, form)
            prev = liab_buckets.get(key)
            if prev is None or cand > prev:
                liab_buckets[key] = cand
            else:
                pass

    cash_buckets: dict[tuple[str, str], tuple[str, str]] = {}
    for tag in _RAW_CASH_ANCHOR_CONCEPTS:
        for end_raw, accn_raw, val, form, filed_raw in _iter_instant_usd_sec_rows(us_gaap.get(tag)):
            if val < 0.0:
                continue
            else:
                pass
            key = (end_raw, accn_raw)
            cand = (filed_raw, form)
            prev = cash_buckets.get(key)
            if prev is None or cand > prev:
                cash_buckets[key] = cand
            else:
                pass

    complete_keys = equity_buckets.keys() & liab_buckets.keys() & cash_buckets.keys()
    if not complete_keys:
        return []
    else:
        pass

    debt_blocked: set[tuple[str, str]] = set()
    for tag in CURATED_DEBT_CONCEPTS:
        for end_raw, accn_raw, val, _form, _filed_raw in _iter_instant_usd_sec_rows(
            us_gaap.get(tag)
        ):
            if tag in concepts or val != 0.0:
                debt_blocked.add((end_raw, accn_raw))
            else:
                pass
    for tag in _UNCURATED_DEBT_CONCEPTS:
        for end_raw, accn_raw, val, _form, _filed_raw in _iter_instant_usd_sec_rows(
            us_gaap.get(tag)
        ):
            if val != 0.0:
                debt_blocked.add((end_raw, accn_raw))
            else:
                pass

    verified: list[FinancialFact] = []
    for key in sorted(complete_keys):
        if key in debt_blocked:
            continue
        else:
            pass
        end_raw, accn_raw = key
        best_filed, best_form = max(equity_buckets[key], liab_buckets[key], cash_buckets[key])
        verified.append(
            FinancialFact(
                symbol=sym_upper,
                cik=cik10,
                taxonomy="us-gaap",
                concept=DEBT_ZERO_VERIFIED_CONCEPT,
                start_date="",
                end_date=end_raw,
                value=0.0,
                unit="USD",
                form=best_form,
                accn=accn_raw,
                filed=best_filed,
            )
        )
    return verified


def parse_company_facts(
    symbol: str,
    cik: str,
    payload: object,
    *,
    concepts: frozenset[str] = CURATED_CONCEPTS,
) -> list[FinancialFact]:
    """Parse SEC `/api/xbrl/companyfacts/CIK{cik10}.json` into curated `FinancialFact` rows.

    Supports US-GAAP `10-K/10-Q/20-F/40-F`, `ifrs-full` USD/shares `20-F/40-F`, `dei` cover-page
    shares (fail-closed on multi-class buckets), and `us-gaap:CommonStockSharesOutstanding`
    fallback for multi-class issuers when DEI cover-page shares are unavailable.
    """
    if not isinstance(payload, dict):
        raise ValueError("SEC companyfacts returned non-object JSON")
    else:
        pass
    cik10 = format_cik(cik)
    facts_root = payload.get("facts") if isinstance(payload.get("facts"), dict) else {}
    us_gaap = facts_root.get("us-gaap") if isinstance(facts_root.get("us-gaap"), dict) else {}
    ifrs_full = facts_root.get("ifrs-full") if isinstance(facts_root.get("ifrs-full"), dict) else {}
    dei = facts_root.get("dei") if isinstance(facts_root.get("dei"), dict) else {}
    sym_upper = symbol.strip().upper()

    out: list[FinancialFact] = _extract_taxonomy_facts(
        sym_upper, cik10, "us-gaap", us_gaap, concepts=concepts
    )
    out.extend(_emit_verified_zero_debt_facts(sym_upper, cik10, us_gaap, concepts=concepts))
    if ifrs_full:
        out.extend(
            _extract_taxonomy_facts(
                sym_upper,
                cik10,
                "ifrs-full",
                ifrs_full,
                concepts=concepts,
                alias_map=IFRS_TO_CANONICAL,
            )
        )
    else:
        pass

    # Parse curated `dei` instant cover-page concepts (e.g. `EntityCommonStockSharesOutstanding`).
    # Multi-class filings with >1 distinct value on the same `(end_date, accn)` drop fail-closed.
    dei_wanted = concepts & DEI_CONCEPTS
    dei_cover_accns: set[str] = set()
    for concept, node in dei.items():
        if concept not in dei_wanted:
            continue
        else:
            pass
        for (end_raw, accn_raw), (only_val, best_form, best_filed) in _parse_instant_share_buckets(
            node
        ).items():
            if concept == COVER_PAGE_SHARES_CONCEPT:
                dei_cover_accns.add(accn_raw)
            else:
                pass
            out.append(
                FinancialFact(
                    symbol=sym_upper,
                    cik=cik10,
                    taxonomy="dei",
                    concept=concept,
                    start_date="",
                    end_date=end_raw,
                    value=only_val,
                    unit="shares",
                    form=best_form,
                    accn=accn_raw,
                    filed=best_filed,
                )
            )

    # Multi-class issuer fallback (e.g. V, KKR, STZ): ingest unambiguous consolidated
    # `us-gaap:CommonStockSharesOutstanding` and expose as `us-gaap` cover-share fallback
    # strictly for accessions where `dei:EntityCommonStockSharesOutstanding` was absent/dropped.
    if (
        COMMON_SHARES_FALLBACK_CONCEPT in concepts or COVER_PAGE_SHARES_CONCEPT in concepts
    ) and COMMON_SHARES_FALLBACK_CONCEPT in us_gaap:
        common_buckets = _parse_instant_share_buckets(us_gaap.get(COMMON_SHARES_FALLBACK_CONCEPT))
        for (end_raw, accn_raw), (only_val, best_form, best_filed) in common_buckets.items():
            out.append(
                FinancialFact(
                    symbol=sym_upper,
                    cik=cik10,
                    taxonomy="us-gaap",
                    concept=COMMON_SHARES_FALLBACK_CONCEPT,
                    start_date="",
                    end_date=end_raw,
                    value=only_val,
                    unit="shares",
                    form=best_form,
                    accn=accn_raw,
                    filed=best_filed,
                )
            )
            if COVER_PAGE_SHARES_CONCEPT in concepts and accn_raw not in dei_cover_accns:
                out.append(
                    FinancialFact(
                        symbol=sym_upper,
                        cik=cik10,
                        taxonomy="us-gaap",
                        concept=COVER_PAGE_SHARES_CONCEPT,
                        start_date="",
                        end_date=end_raw,
                        value=only_val,
                        unit="shares",
                        form=best_form,
                        accn=accn_raw,
                        filed=best_filed,
                    )
                )
            else:
                pass
    else:
        pass
    return out


def fetch_company_facts(
    http: httpx.Client,
    symbol: str,
    cik: str,
    *,
    limiter: EdgarRateLimiter | None = None,
    concepts: frozenset[str] = CURATED_CONCEPTS,
) -> list[FinancialFact]:
    cik10 = format_cik(cik)
    bucket = RATE_LIMITER if limiter is None else limiter
    bucket.acquire()
    response = http.get(f"/api/xbrl/companyfacts/CIK{cik10}.json")
    response.raise_for_status()
    return parse_company_facts(symbol, cik10, response.json(), concepts=concepts)
