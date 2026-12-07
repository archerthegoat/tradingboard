"""Pure-domain SEC EDGAR XBRL fact normalization and point-in-time valuation adapter.

Zero I/O, zero third-party libraries. Converts normalized SEC `financial_facts` rows
(keyed by `(start_date, end_date)` durations and `(accn, filed)` restatement versions)
into the quarterly statement dictionaries consumed by `domain/valuation.py`.

Key invariants:
- Period classification is driven strictly by `(start_date, end_date)` calendar duration
  (~90d quarter, ~180d 6M YTD, ~270d 9M YTD, ~365d FY), never by filing-level `fy`/`fp` tags,
  so January fiscal year-ends (e.g. NVDA) and 52/53-week years work identically.
- Restatements keep every `(accn, filed)` version; point-in-time queries filter `filed <= as_of`
  and take the latest `filed` (breaking ties by `accn`).
- YTD cash-flow/income differencing derives Q2 = 6M - Q1, Q3 = 9M - 6M, and Q4 = FY - 9M YTD
  (or FY - (Q1 + Q2 + Q3) when 9M YTD is absent).
- Q4 diluted EPS is NEVER derived by subtracting EPS values; when missing, it is derived as
  `Q4 net_income / diluted_shares` and explicitly flagged `epsDerived = True`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from app.domain.share_basis import ShareBasisReport, factor_for_filing, infer_share_basis

SEC_FORMS: frozenset[str] = frozenset({"10-K", "10-Q", "10-K/A", "10-Q/A"})
IFRS_20F_FORMS: frozenset[str] = frozenset({"20-F", "20-F/A"})

# Duration buckets in inclusive calendar days (handles 13/14-week quarters & 52/53-week years).
Q_DAYS_MIN = 70
Q_DAYS_MAX = 110
YTD6_DAYS_MIN = 155
YTD6_DAYS_MAX = 205
YTD9_DAYS_MIN = 245
YTD9_DAYS_MAX = 295
FY_DAYS_MIN = 340
FY_DAYS_MAX = 385
ANCHOR_TOLERANCE_DAYS = 5

# Concept fallback chains (priority order, including standard operating companies, banks, insurers).
REVENUE_CONCEPTS: tuple[str, ...] = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "Revenues",
    "SalesRevenueNet",
    "SalesRevenueGoodsNet",
    "SalesRevenueServicesNet",
    "TotalRevenuesAndOtherIncome",
    # Banks & diversified financials
    "RevenuesNetOfInterestExpense",
    # Insurers
    "InsuranceServicesRevenue",
)
# Financial institutions (SIC 6000-6499 or bank/insurer XBRL tags present): prioritize total
# bank/insurer revenue tags ahead of ASC 606 fee-only footnote disaggregations.
FINANCIAL_REVENUE_CONCEPTS: tuple[str, ...] = (
    "RevenuesNetOfInterestExpense",
    "Revenues",
    "TotalRevenuesAndOtherIncome",
    "InsuranceServicesRevenue",
)
FINANCIAL_INDICATOR_CONCEPTS: frozenset[str] = frozenset(
    {
        "RevenuesNetOfInterestExpense",
        "InterestIncomeExpenseNet",
        "NetInterestIncome",
        "PremiumsEarnedNet",
        "InsuranceServicesRevenue",
    }
)
# Composite revenue fallbacks for banks/insurers that omit a single total revenue tag.
REVENUE_COMPOSITE_PAIRS: tuple[tuple[str, str], ...] = (
    ("InterestIncomeExpenseNet", "NoninterestIncome"),
    ("NetInterestIncome", "NoninterestIncome"),
    ("PremiumsEarnedNet", "NetInvestmentIncome"),
)
# Last-resort revenue tag used only when neither total revenue nor composite pairs exist.
REVENUE_LAST_RESORT_CONCEPTS: tuple[str, ...] = ("PremiumsEarnedNet",)
COST_OF_REVENUE_CONCEPTS: tuple[str, ...] = (
    "CostOfGoodsAndServicesSold",
    "CostOfRevenue",
    "CostOfGoodsSold",
    "CostOfServices",
)
GROSS_PROFIT_CONCEPTS: tuple[str, ...] = ("GrossProfit",)
OPERATING_INCOME_CONCEPTS: tuple[str, ...] = ("OperatingIncomeLoss",)
DA_CONCEPTS: tuple[str, ...] = (
    "DepreciationDepletionAndAmortization",
    "DepreciationAndAmortization",
    "DepreciationAmortizationAndAccretionNet",
    "Depreciation",
)
NET_INCOME_CONCEPTS: tuple[str, ...] = (
    "NetIncomeLoss",
    "NetIncomeLossAvailableToCommonStockholdersBasic",
    "ProfitLoss",
)
DILUTED_SHARES_CONCEPTS: tuple[str, ...] = (
    "WeightedAverageNumberOfDilutedSharesOutstanding",
    "WeightedAverageNumberOfShareOutstandingBasicAndDiluted",
    "WeightedAverageNumberOfSharesOutstandingBasic",
)
DILUTED_EPS_CONCEPTS: tuple[str, ...] = (
    "EarningsPerShareDiluted",
    "EarningsPerShareBasicAndDiluted",
    "EarningsPerShareBasic",
)
OCF_CONCEPTS: tuple[str, ...] = (
    "NetCashProvidedByUsedInOperatingActivities",
    "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
)
# Cash-outflow CapEx tags ONLY (excludes non-cash supplemental accruals like
# `CapitalExpendituresIncurredButNotYetPaid`).
CAPEX_CONCEPTS: tuple[str, ...] = (
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
    "PaymentsToAcquirePropertyPlantAndEquipmentAndIntangibleAssets",
    "PaymentsForCapitalImprovements",
)
SBC_CONCEPTS: tuple[str, ...] = (
    "ShareBasedCompensation",
    "AllocatedShareBasedCompensationExpense",
)

# Balance-sheet instant concepts (`start_date == ""`).
EQUITY_CONCEPTS: tuple[str, ...] = (
    "StockholdersEquity",
    "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
)
CASH_AND_ST_CONCEPTS: tuple[str, ...] = ("CashCashEquivalentsAndShortTermInvestments",)
CASH_CONCEPTS: tuple[str, ...] = (
    "CashAndCashEquivalentsAtCarryingValue",
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    "Cash",
)
ST_INVESTMENTS_CONCEPTS: tuple[str, ...] = (
    "ShortTermInvestments",
    "MarketableSecuritiesCurrent",
    "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
)
RECEIVABLES_CONCEPTS: tuple[str, ...] = (
    "AccountsReceivableNetCurrent",
    "ReceivablesNetCurrent",
    "AccountsNotesAndLoansReceivableNetCurrent",
)
LT_DEBT_NONCURRENT_CONCEPTS: tuple[str, ...] = ("LongTermDebtNoncurrent",)
LT_DEBT_TOTAL_CONCEPTS: tuple[str, ...] = (
    "LongTermDebt",
    "LongTermDebtAndCapitalLeaseObligations",
)
DEBT_CURRENT_CONCEPTS: tuple[str, ...] = ("DebtCurrent",)
LT_DEBT_CURRENT_CONCEPTS: tuple[str, ...] = ("LongTermDebtCurrent",)
ST_DEBT_CONCEPTS: tuple[str, ...] = (
    "DebtCurrent",
    "LongTermDebtCurrent",
    "ShortTermBorrowings",
    "CommercialPaper",
)
# Used when combined `LongTermDebt` is present or to sum alongside `LongTermDebtCurrent`.
ST_ONLY_DEBT_CONCEPTS: tuple[str, ...] = (
    "ShortTermBorrowings",
    "CommercialPaper",
)
TOTAL_DEBT_FALLBACK_CONCEPTS: tuple[str, ...] = ("DebtAndCapitalLeaseObligations",)

CURATED_CONCEPTS: frozenset[str] = frozenset(
    {
        *REVENUE_CONCEPTS,
        *(c for pair in REVENUE_COMPOSITE_PAIRS for c in pair),
        *REVENUE_LAST_RESORT_CONCEPTS,
        *COST_OF_REVENUE_CONCEPTS,
        *GROSS_PROFIT_CONCEPTS,
        *OPERATING_INCOME_CONCEPTS,
        *DA_CONCEPTS,
        *NET_INCOME_CONCEPTS,
        *DILUTED_SHARES_CONCEPTS,
        *DILUTED_EPS_CONCEPTS,
        *OCF_CONCEPTS,
        *CAPEX_CONCEPTS,
        *SBC_CONCEPTS,
        *EQUITY_CONCEPTS,
        *CASH_AND_ST_CONCEPTS,
        *CASH_CONCEPTS,
        *ST_INVESTMENTS_CONCEPTS,
        *RECEIVABLES_CONCEPTS,
        *LT_DEBT_NONCURRENT_CONCEPTS,
        *LT_DEBT_TOTAL_CONCEPTS,
        *ST_DEBT_CONCEPTS,
        *TOTAL_DEBT_FALLBACK_CONCEPTS,
    }
)


@dataclass(frozen=True)
class FinancialFact:
    symbol: str
    cik: str
    taxonomy: str
    concept: str
    start_date: str
    end_date: str
    value: float
    unit: str
    form: str
    accn: str
    filed: str


@dataclass(frozen=True)
class _DurationPoint:
    start: date
    end: date
    value: float
    filed: str
    first_filed: str
    form: str
    derived: bool = False


@dataclass(frozen=True)
class _InstantPoint:
    end: date
    value: float
    filed: str
    first_filed: str
    form: str


@dataclass(frozen=True)
class EdgarValuationBundle:
    fundamentals: dict[str, list[dict[str, object]]]
    latest_form: str | None
    latest_filed: str | None
    latest_period_end: str | None
    derived_eps_dates: tuple[str, ...]
    facts_source_label: str | None
    limitations: tuple[str, ...]
    share_basis: ShareBasisReport | None = None


@dataclass(frozen=True)
class TtmReconciliationRow:
    symbol: str
    aligned_period_end: str | None
    edgar_revenue_ttm: float | None
    legacy_revenue_ttm: float | None
    revenue_diff_pct: float | None
    revenue_within_tolerance: bool | None
    edgar_net_income_ttm: float | None
    legacy_net_income_ttm: float | None
    net_income_diff_pct: float | None
    net_income_within_tolerance: bool | None
    passed: bool
    note: str | None


def _parse_iso(raw: str) -> date | None:
    if not raw or len(raw) < 10:
        return None
    else:
        pass
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _inclusive_days(start: date, end: date) -> int:
    return (end - start).days + 1


def _duration_bucket(days: int) -> str | None:
    if Q_DAYS_MIN <= days <= Q_DAYS_MAX:
        return "Q"
    elif YTD6_DAYS_MIN <= days <= YTD6_DAYS_MAX:
        return "YTD6"
    elif YTD9_DAYS_MIN <= days <= YTD9_DAYS_MAX:
        return "YTD9"
    elif FY_DAYS_MIN <= days <= FY_DAYS_MAX:
        return "FY"
    else:
        return None


def _resolve_latest_facts(
    facts: Sequence[FinancialFact],
    *,
    as_of: str | None = None,
) -> tuple[dict[tuple[str, str, str, str], FinancialFact], dict[tuple[str, str, str, str], str]]:
    """Filter `SEC_FORMS` & `filed <= as_of`; keep latest `(filed, accn)` and earliest `filed`."""
    resolved: dict[tuple[str, str, str, str], FinancialFact] = {}
    first_filed: dict[tuple[str, str, str, str], str] = {}
    for fact in facts:
        if fact.form not in SEC_FORMS:
            continue
        else:
            pass
        if not math.isfinite(fact.value):
            continue
        else:
            pass
        if as_of is not None and fact.filed > as_of:
            continue
        else:
            pass
        key = (fact.concept, fact.start_date, fact.end_date, fact.unit)
        prev = resolved.get(key)
        if prev is None or (fact.filed, fact.accn) > (prev.filed, prev.accn):
            resolved[key] = fact
        else:
            pass
        prev_first = first_filed.get(key)
        if prev_first is None or fact.filed < prev_first:
            first_filed[key] = fact.filed
        else:
            pass
    return resolved, first_filed


def _select_duration_series(
    resolved: Mapping[tuple[str, str, str, str], FinancialFact],
    first_filed_map: Mapping[tuple[str, str, str, str], str],
    concepts: Sequence[str],
    unit: str,
) -> dict[tuple[date, date], _DurationPoint]:
    """Pick the highest-priority concept per `(start_date, end_date)` interval."""
    rank_map = {name: idx for idx, name in enumerate(concepts)}
    best: dict[tuple[date, date], tuple[int, _DurationPoint]] = {}
    for key_tuple, fact in resolved.items():
        if fact.unit != unit or fact.concept not in rank_map or not fact.start_date:
            continue
        else:
            pass
        s_dt = _parse_iso(fact.start_date)
        e_dt = _parse_iso(fact.end_date)
        if s_dt is None or e_dt is None or e_dt < s_dt:
            continue
        else:
            pass
        if _duration_bucket(_inclusive_days(s_dt, e_dt)) is None:
            continue
        else:
            pass
        rank = rank_map[fact.concept]
        pt = _DurationPoint(
            start=s_dt,
            end=e_dt,
            value=float(fact.value),
            filed=fact.filed,
            first_filed=first_filed_map.get(key_tuple, fact.filed),
            form=fact.form,
            derived=False,
        )
        key = (s_dt, e_dt)
        prev = best.get(key)
        if prev is None or rank < prev[0]:
            best[key] = (rank, pt)
        else:
            pass
    return {k: v[1] for k, v in best.items()}


def _select_composite_duration_series(
    resolved: Mapping[tuple[str, str, str, str], FinancialFact],
    first_filed_map: Mapping[tuple[str, str, str, str], str],
    pairs: Sequence[tuple[str, str]],
    unit: str,
) -> dict[tuple[date, date], _DurationPoint]:
    """Sum `(concept_a, concept_b)` pairs on identical `(start, end)` intervals (banks/insurers)."""
    combined: dict[tuple[date, date], _DurationPoint] = {}
    for first_tag, second_tag in pairs:
        s1 = _select_duration_series(resolved, first_filed_map, (first_tag,), unit)
        s2 = _select_duration_series(resolved, first_filed_map, (second_tag,), unit)
        for key, pt1 in s1.items():
            if key in combined or key not in s2:
                continue
            else:
                pass
            pt2 = s2[key]
            combined[key] = _DurationPoint(
                start=pt1.start,
                end=pt1.end,
                value=pt1.value + pt2.value,
                filed=max(pt1.filed, pt2.filed),
                first_filed=max(pt1.first_filed, pt2.first_filed),
                form=pt1.form if pt1.filed >= pt2.filed else pt2.form,
                derived=True,
            )
    return combined


def _select_instant_series(
    resolved: Mapping[tuple[str, str, str, str], FinancialFact],
    first_filed_map: Mapping[tuple[str, str, str, str], str],
    concepts: Sequence[str],
    unit: str,
) -> dict[date, _InstantPoint]:
    """Pick highest-priority balance-sheet instant concept per `end_date`."""
    rank_map = {name: idx for idx, name in enumerate(concepts)}
    best: dict[date, tuple[int, _InstantPoint]] = {}
    for key_tuple, fact in resolved.items():
        if fact.unit != unit or fact.concept not in rank_map or fact.start_date != "":
            continue
        else:
            pass
        e_dt = _parse_iso(fact.end_date)
        if e_dt is None:
            continue
        else:
            pass
        rank = rank_map[fact.concept]
        pt = _InstantPoint(
            end=e_dt,
            value=float(fact.value),
            filed=fact.filed,
            first_filed=first_filed_map.get(key_tuple, fact.filed),
            form=fact.form,
        )
        prev = best.get(e_dt)
        if prev is None or rank < prev[0]:
            best[e_dt] = (rank, pt)
        else:
            pass
    return {k: v[1] for k, v in best.items()}


def _has_near_end(existing: Mapping[date, _DurationPoint], target_end: date) -> bool:
    return any(abs((end - target_end).days) <= ANCHOR_TOLERANCE_DAYS for end in existing)


def _find_matching_anchor(
    candidates: Sequence[_DurationPoint],
    fy_start: date,
    target_end: date,
) -> _DurationPoint | None:
    """Find a prior YTD/Q point sharing `fy_start` whose gap to `target_end` is ~1 quarter."""
    matches: list[tuple[int, _DurationPoint]] = []
    for pt in candidates:
        start_diff = abs((pt.start - fy_start).days)
        if start_diff > ANCHOR_TOLERANCE_DAYS:
            continue
        else:
            pass
        if pt.end >= target_end:
            continue
        else:
            pass
        gap_days = (target_end - pt.end).days
        if Q_DAYS_MIN <= gap_days <= Q_DAYS_MAX:
            matches.append((start_diff + abs(gap_days - 91), pt))
        else:
            pass
    if not matches:
        return None
    else:
        matches.sort(key=lambda item: item[0])
        return matches[0][1]


def _sum_three_quarters_in_fy(
    quarters: Sequence[_DurationPoint],
    fy_start: date,
    fy_end: date,
) -> tuple[float, date, str, str] | None:
    """When 9M YTD is absent, find non-overlapping Q1+Q2+Q3 inside `[fy_start, fy_end]`."""
    inside = [
        pt
        for pt in quarters
        if pt.start >= fy_start - timedelta(days=ANCHOR_TOLERANCE_DAYS)
        and pt.end < fy_end - timedelta(days=Q_DAYS_MIN - 1)
    ]
    inside.sort(key=lambda pt: pt.end)
    if len(inside) != 3:
        return None
    else:
        pass
    # Confirm consecutive coverage from fy_start through q3_end and ~1 quarter left to fy_end.
    if abs((inside[0].start - fy_start).days) > ANCHOR_TOLERANCE_DAYS:
        return None
    else:
        pass
    for idx in range(2):
        gap = (inside[idx + 1].start - inside[idx].end).days
        if gap < -2 or gap > 5:
            return None
        else:
            pass
    rem_days = (fy_end - inside[2].end).days
    if not (Q_DAYS_MIN <= rem_days <= Q_DAYS_MAX):
        return None
    else:
        pass
    total = sum(pt.value for pt in inside)
    latest_filed = max(pt.filed for pt in inside)
    first_filed = max(pt.first_filed for pt in inside)
    return total, inside[2].end, latest_filed, first_filed


def _build_quarterly_flow(
    points: Mapping[tuple[date, date], _DurationPoint],
) -> tuple[dict[date, _DurationPoint], dict[date, str]]:
    """Build standalone quarterly flow series via direct ~90d facts, YTD differencing, and Q4=FY-9M.

    Returns `(quarters_by_end_date, inferred_period_labels)`.
    """
    q_pts: list[_DurationPoint] = []
    ytd6_pts: list[_DurationPoint] = []
    ytd9_pts: list[_DurationPoint] = []
    fy_pts: list[_DurationPoint] = []
    for pt in points.values():
        bucket = _duration_bucket(_inclusive_days(pt.start, pt.end))
        if bucket == "Q":
            q_pts.append(pt)
        elif bucket == "YTD6":
            ytd6_pts.append(pt)
        elif bucket == "YTD9":
            ytd9_pts.append(pt)
        elif bucket == "FY":
            fy_pts.append(pt)
        else:
            pass

    quarters: dict[date, _DurationPoint] = {}
    labels: dict[date, str] = {}

    # 1. Direct ~90d quarterly facts first (never overwritten by derived estimates).
    for pt in sorted(q_pts, key=lambda p: (p.end, p.filed)):
        quarters[pt.end] = pt

    # Track fiscal-year anchors from YTD and FY facts so we can label Q1/Q2/Q3/Q4 reliably.
    fy_starts: set[date] = {pt.start for pt in [*ytd6_pts, *ytd9_pts, *fy_pts]}
    for pt in q_pts:
        if any(abs((pt.start - s).days) <= ANCHOR_TOLERANCE_DAYS for s in fy_starts):
            labels[pt.end] = "Q1"
        else:
            pass
    for pt in ytd6_pts:
        labels[pt.end] = "Q2"
    for pt in ytd9_pts:
        labels[pt.end] = "Q3"
    for pt in fy_pts:
        labels[pt.end] = "Q4"

    # 2. Derive Q2 = 6M YTD - Q1 when standalone Q2 is missing (e.g. cash-flow statements).
    for pt6 in sorted(ytd6_pts, key=lambda p: p.end):
        if _has_near_end(quarters, pt6.end):
            continue
        else:
            pass
        q1 = _find_matching_anchor(q_pts, pt6.start, pt6.end)
        if q1 is None:
            continue
        else:
            pass
        quarters[pt6.end] = _DurationPoint(
            start=q1.end + timedelta(days=1),
            end=pt6.end,
            value=pt6.value - q1.value,
            filed=max(pt6.filed, q1.filed),
            first_filed=max(pt6.first_filed, q1.first_filed),
            form=pt6.form,
            derived=True,
        )
        labels[pt6.end] = "Q2"

    # 3. Derive Q3 = 9M YTD - 6M YTD when standalone Q3 is missing.
    for pt9 in sorted(ytd9_pts, key=lambda p: p.end):
        if _has_near_end(quarters, pt9.end):
            continue
        else:
            pass
        ytd6 = _find_matching_anchor(ytd6_pts, pt9.start, pt9.end)
        if ytd6 is None:
            continue
        else:
            pass
        quarters[pt9.end] = _DurationPoint(
            start=ytd6.end + timedelta(days=1),
            end=pt9.end,
            value=pt9.value - ytd6.value,
            filed=max(pt9.filed, ytd6.filed),
            first_filed=max(pt9.first_filed, ytd6.first_filed),
            form=pt9.form,
            derived=True,
        )
        labels[pt9.end] = "Q3"

    # 4. Derive Q4 = FY - 9M YTD (or FY - (Q1+Q2+Q3) when 9M YTD is absent).
    for ptfy in sorted(fy_pts, key=lambda p: p.end):
        if _has_near_end(quarters, ptfy.end):
            continue
        else:
            pass
        ytd9 = _find_matching_anchor(ytd9_pts, ptfy.start, ptfy.end)
        if ytd9 is not None:
            quarters[ptfy.end] = _DurationPoint(
                start=ytd9.end + timedelta(days=1),
                end=ptfy.end,
                value=ptfy.value - ytd9.value,
                filed=max(ptfy.filed, ytd9.filed),
                first_filed=max(ptfy.first_filed, ytd9.first_filed),
                form=ptfy.form,
                derived=True,
            )
            labels[ptfy.end] = "Q4"
        else:
            three = _sum_three_quarters_in_fy(list(quarters.values()), ptfy.start, ptfy.end)
            if three is not None:
                sum_3q, q3_end, filed_3q, first_3q = three
                quarters[ptfy.end] = _DurationPoint(
                    start=q3_end + timedelta(days=1),
                    end=ptfy.end,
                    value=ptfy.value - sum_3q,
                    filed=max(ptfy.filed, filed_3q),
                    first_filed=max(ptfy.first_filed, first_3q),
                    form=ptfy.form,
                    derived=True,
                )
                labels[ptfy.end] = "Q4"
            else:
                pass

    return quarters, labels


def _nearest_point(series: Mapping[date, _DurationPoint], target: date) -> _DurationPoint | None:
    if target in series:
        return series[target]
    else:
        pass
    best: tuple[int, _DurationPoint] | None = None
    for end_dt, pt in series.items():
        diff = abs((end_dt - target).days)
        if diff <= ANCHOR_TOLERANCE_DAYS:
            if best is None or diff < best[0]:
                best = (diff, pt)
            else:
                pass
        else:
            pass
    return best[1] if best is not None else None


def _nearest_instant(series: Mapping[date, _InstantPoint], target: date) -> _InstantPoint | None:
    if target in series:
        return series[target]
    else:
        pass
    best: tuple[int, _InstantPoint] | None = None
    for end_dt, pt in series.items():
        diff = abs((end_dt - target).days)
        if diff <= ANCHOR_TOLERANCE_DAYS:
            if best is None or diff < best[0]:
                best = (diff, pt)
            else:
                pass
        else:
            pass
    return best[1] if best is not None else None


def _build_direct_only_quarters(
    points: Mapping[tuple[date, date], _DurationPoint],
) -> tuple[dict[date, _DurationPoint], dict[date, _DurationPoint]]:
    """Split weighted-average/per-share facts into `(direct_q, direct_fy)` without subtraction."""
    q_map: dict[date, _DurationPoint] = {}
    fy_map: dict[date, _DurationPoint] = {}
    for pt in sorted(points.values(), key=lambda p: (p.end, p.filed)):
        bucket = _duration_bucket(_inclusive_days(pt.start, pt.end))
        if bucket == "Q":
            q_map[pt.end] = pt
        elif bucket == "FY":
            fy_map[pt.end] = pt
        else:
            pass
    return q_map, fy_map


def _canonical_dates(date_sets: Sequence[Sequence[date]]) -> list[date]:
    """Deduplicate near-identical quarter end dates within `ANCHOR_TOLERANCE_DAYS`."""
    all_dates = sorted({d for seq in date_sets for d in seq})
    clustered: list[date] = []
    for d in all_dates:
        if clustered and abs((d - clustered[-1]).days) <= ANCHOR_TOLERANCE_DAYS:
            continue
        else:
            clustered.append(d)
    return clustered


def _infer_missing_labels(
    dates: Sequence[date],
    known_labels: dict[date, str],
) -> dict[date, str]:
    """Fill missing Q1..Q4 labels relative to known Q4 fiscal year ends."""
    out = dict(known_labels)
    q4_dates = sorted(d for d, lbl in out.items() if lbl == "Q4")
    if not q4_dates:
        return out
    else:
        pass
    cycle = ("Q1", "Q2", "Q3", "Q4")
    for d in dates:
        if d in out:
            continue
        else:
            pass
        prior_q4 = [q4 for q4 in q4_dates if q4 < d]
        if prior_q4:
            days_after = (d - prior_q4[-1]).days
            step = max(1, min(4, round(days_after / 91.25)))
            out[d] = cycle[step - 1]
        else:
            next_q4 = [q4 for q4 in q4_dates if q4 > d]
            if next_q4:
                days_before = (next_q4[0] - d).days
                steps_back = max(1, min(3, round(days_before / 91.25)))
                out[d] = cycle[3 - steps_back]
            else:
                pass
    return out


def _is_financial_filer(
    resolved: Mapping[tuple[str, str, str, str], FinancialFact],
    submission: Mapping[str, object] | None,
) -> bool:
    """Detect banks/insurers via SIC 6000-6499 or financial-industry XBRL revenue tags."""
    if submission is not None and submission.get("sic"):
        digits = "".join(ch for ch in str(submission["sic"]) if ch.isdigit())
        if len(digits) == 4 and 6000 <= int(digits) <= 6499:
            return True
        else:
            pass
    else:
        pass
    return any(fact.concept in FINANCIAL_INDICATOR_CONCEPTS for fact in resolved.values())


def facts_to_valuation_fundamentals(
    facts: Sequence[FinancialFact],
    *,
    as_of: str | None = None,
    submission: Mapping[str, object] | None = None,
    legacy_profile: Sequence[Mapping[str, object]] | None = None,
    estimates: Sequence[Mapping[str, object]] | None = None,
    price_target: Sequence[Mapping[str, object]] | None = None,
    share_basis: ShareBasisReport | None = None,
) -> EdgarValuationBundle:
    """Convert normalized SEC `financial_facts` rows into `domain/valuation.py` inputs."""
    basis = share_basis if share_basis is not None else infer_share_basis(facts)
    resolved, first_filed_map = _resolve_latest_facts(facts, as_of=as_of)
    if not resolved:
        return EdgarValuationBundle(
            fundamentals={},
            latest_form=None,
            latest_filed=None,
            latest_period_end=None,
            derived_eps_dates=(),
            facts_source_label=None,
            limitations=(),
            share_basis=basis,
        )
    else:
        pass

    # Income & cash-flow duration series.
    # For banks & insurers, ASC 606 tags often cover only non-interest/fee footnotes; prioritize
    # total financial-institution revenue and composite bank/insurer revenue first.
    rev_comp = _select_composite_duration_series(
        resolved, first_filed_map, REVENUE_COMPOSITE_PAIRS, "USD"
    )
    rev_last = _select_duration_series(
        resolved, first_filed_map, REVENUE_LAST_RESORT_CONCEPTS, "USD"
    )
    if _is_financial_filer(resolved, submission):
        rev_raw = _select_duration_series(
            resolved, first_filed_map, FINANCIAL_REVENUE_CONCEPTS, "USD"
        )
        for fallback_series in (
            rev_comp,
            rev_last,
            _select_duration_series(resolved, first_filed_map, REVENUE_CONCEPTS, "USD"),
        ):
            for key, pt in fallback_series.items():
                if key not in rev_raw:
                    rev_raw[key] = pt
                else:
                    pass
    else:
        rev_raw = _select_duration_series(resolved, first_filed_map, REVENUE_CONCEPTS, "USD")
        for fallback_series in (rev_comp, rev_last):
            for key, pt in fallback_series.items():
                if key not in rev_raw:
                    rev_raw[key] = pt
                else:
                    pass

    cost_raw = _select_duration_series(resolved, first_filed_map, COST_OF_REVENUE_CONCEPTS, "USD")
    gp_raw = _select_duration_series(resolved, first_filed_map, GROSS_PROFIT_CONCEPTS, "USD")
    opinc_raw = _select_duration_series(resolved, first_filed_map, OPERATING_INCOME_CONCEPTS, "USD")
    da_raw = _select_duration_series(resolved, first_filed_map, DA_CONCEPTS, "USD")
    ni_raw = _select_duration_series(resolved, first_filed_map, NET_INCOME_CONCEPTS, "USD")
    shares_raw = _select_duration_series(
        resolved, first_filed_map, DILUTED_SHARES_CONCEPTS, "shares"
    )
    eps_raw = _select_duration_series(resolved, first_filed_map, DILUTED_EPS_CONCEPTS, "USD/shares")
    ocf_raw = _select_duration_series(resolved, first_filed_map, OCF_CONCEPTS, "USD")
    capex_raw = _select_duration_series(resolved, first_filed_map, CAPEX_CONCEPTS, "USD")
    sbc_raw = _select_duration_series(resolved, first_filed_map, SBC_CONCEPTS, "USD")

    rev_q, rev_labels = _build_quarterly_flow(rev_raw)
    cost_q, _ = _build_quarterly_flow(cost_raw)
    gp_q, _ = _build_quarterly_flow(gp_raw)
    opinc_q, _ = _build_quarterly_flow(opinc_raw)
    da_q, _ = _build_quarterly_flow(da_raw)
    ni_q, ni_labels = _build_quarterly_flow(ni_raw)
    ocf_q, ocf_labels = _build_quarterly_flow(ocf_raw)
    capex_q, _ = _build_quarterly_flow(capex_raw)
    sbc_q, _ = _build_quarterly_flow(sbc_raw)

    # NEVER subtract diluted shares or diluted EPS!
    shares_q, shares_fy = _build_direct_only_quarters(shares_raw)
    eps_q, _ = _build_direct_only_quarters(eps_raw)

    # Balance-sheet instant series.
    equity_bs = _select_instant_series(resolved, first_filed_map, EQUITY_CONCEPTS, "USD")
    cash_st_bs = _select_instant_series(resolved, first_filed_map, CASH_AND_ST_CONCEPTS, "USD")
    cash_bs = _select_instant_series(resolved, first_filed_map, CASH_CONCEPTS, "USD")
    st_inv_bs = _select_instant_series(resolved, first_filed_map, ST_INVESTMENTS_CONCEPTS, "USD")
    ar_bs = _select_instant_series(resolved, first_filed_map, RECEIVABLES_CONCEPTS, "USD")
    lt_nc_bs = _select_instant_series(resolved, first_filed_map, LT_DEBT_NONCURRENT_CONCEPTS, "USD")
    lt_tot_bs = _select_instant_series(resolved, first_filed_map, LT_DEBT_TOTAL_CONCEPTS, "USD")
    debt_cur_bs = _select_instant_series(resolved, first_filed_map, DEBT_CURRENT_CONCEPTS, "USD")
    lt_cur_bs = _select_instant_series(resolved, first_filed_map, LT_DEBT_CURRENT_CONCEPTS, "USD")
    st_only_bs = _select_instant_series(resolved, first_filed_map, ST_ONLY_DEBT_CONCEPTS, "USD")
    tot_debt_bs = _select_instant_series(
        resolved, first_filed_map, TOTAL_DEBT_FALLBACK_CONCEPTS, "USD"
    )

    known_labels: dict[date, str] = {}
    for src_labels in (ocf_labels, ni_labels, rev_labels):
        known_labels.update(src_labels)

    income_dates = _canonical_dates([list(rev_q), list(ni_q), list(eps_q)])
    cf_dates = _canonical_dates([list(ocf_q), list(capex_q), list(sbc_q)])
    bs_dates = _canonical_dates(
        [list(equity_bs), list(cash_st_bs), list(cash_bs), list(lt_nc_bs), list(lt_tot_bs)]
    )
    all_period_dates = _canonical_dates([income_dates, cf_dates, bs_dates])
    labels = _infer_missing_labels(all_period_dates, known_labels)

    income_rows: list[dict[str, object]] = []
    derived_eps_dates: list[str] = []
    latest_filing_pair: tuple[str, str] | None = None

    def _track_filing(filed: str, form: str) -> None:
        nonlocal latest_filing_pair
        if latest_filing_pair is None or filed > latest_filing_pair[0]:
            latest_filing_pair = (filed, form)
        else:
            pass

    for d in income_dates:
        r_pt = _nearest_point(rev_q, d)
        c_pt = _nearest_point(cost_q, d)
        g_pt = _nearest_point(gp_q, d)
        op_pt = _nearest_point(opinc_q, d)
        da_pt = _nearest_point(da_q, d)
        n_pt = _nearest_point(ni_q, d)
        sh_pt = _nearest_point(shares_q, d) or _nearest_point(shares_fy, d)
        e_pt = _nearest_point(eps_q, d)

        gross_profit: float | None = None
        if g_pt is not None:
            gross_profit = g_pt.value
        elif r_pt is not None and c_pt is not None:
            gross_profit = r_pt.value - c_pt.value
        else:
            pass

        ebitda: float | None = None
        if op_pt is not None and da_pt is not None:
            ebitda = op_pt.value + da_pt.value
        else:
            pass

        eps_val: float | None = None
        eps_derived = False
        if e_pt is not None:
            eps_val = e_pt.value
        elif n_pt is not None and sh_pt is not None and sh_pt.value > 0.0:
            # Never subtract EPS; derive Q4 diluted EPS as NI / diluted shares.
            eps_val = round(n_pt.value / sh_pt.value, 4)
            eps_derived = True
            derived_eps_dates.append(d.isoformat())
        else:
            pass

        contributing = [
            pt for pt in (r_pt, c_pt, g_pt, op_pt, da_pt, n_pt, sh_pt, e_pt) if pt is not None
        ]
        if not contributing:
            continue
        else:
            pass
        best_pt = max(contributing, key=lambda p: p.filed)
        _track_filing(best_pt.filed, best_pt.form)
        orig_filed = max(p.first_filed for p in contributing)
        start_anchor = r_pt or n_pt or e_pt or sh_pt
        shares_filed = sh_pt.filed if sh_pt is not None else None
        shares_factor = (
            factor_for_filing(shares_filed, basis.events) if shares_filed is not None else 1.0
        )

        income_rows.append(
            {
                "date": d.isoformat(),
                "periodStart": start_anchor.start.isoformat() if start_anchor is not None else None,
                "filingDate": orig_filed,
                "period": labels.get(d),
                "reportedCurrency": "USD",
                "revenue": r_pt.value if r_pt is not None else None,
                "grossProfit": gross_profit,
                "ebitda": ebitda,
                "netIncome": n_pt.value if n_pt is not None else None,
                "epsDiluted": eps_val,
                "epsDerived": eps_derived,
                "weightedAverageShsOutDil": sh_pt.value if sh_pt is not None else None,
                "sharesFiled": shares_filed,
                "sharesBasisFactor": shares_factor,
            }
        )

    cashflow_rows: list[dict[str, object]] = []
    for d in cf_dates:
        o_pt = _nearest_point(ocf_q, d)
        cx_pt = _nearest_point(capex_q, d)
        sb_pt = _nearest_point(sbc_q, d)
        contributing = [pt for pt in (o_pt, cx_pt, sb_pt) if pt is not None]
        if not contributing:
            continue
        else:
            pass
        best_pt = max(contributing, key=lambda p: p.filed)
        _track_filing(best_pt.filed, best_pt.form)
        orig_filed = max(p.first_filed for p in contributing)

        capex_signed = -abs(cx_pt.value) if cx_pt is not None else None
        fcf: float | None = None
        if o_pt is not None and cx_pt is not None:
            fcf = o_pt.value - abs(cx_pt.value)
        else:
            pass

        cashflow_rows.append(
            {
                "date": d.isoformat(),
                "filingDate": orig_filed,
                "period": labels.get(d),
                "reportedCurrency": "USD",
                "operatingCashFlow": o_pt.value if o_pt is not None else None,
                "capitalExpenditure": capex_signed,
                "freeCashFlow": fcf,
                "stockBasedCompensation": sb_pt.value if sb_pt is not None else None,
            }
        )

    balance_rows: list[dict[str, object]] = []
    for d in bs_dates:
        eq_pt = _nearest_instant(equity_bs, d)
        cst_pt = _nearest_instant(cash_st_bs, d)
        ca_pt = _nearest_instant(cash_bs, d)
        sti_pt = _nearest_instant(st_inv_bs, d)
        ar_pt = _nearest_instant(ar_bs, d)
        lt_nc_pt = _nearest_instant(lt_nc_bs, d)
        lt_tot_pt = _nearest_instant(lt_tot_bs, d)
        debt_cur_pt = _nearest_instant(debt_cur_bs, d)
        lt_cur_pt = _nearest_instant(lt_cur_bs, d)
        st_only_pt = _nearest_instant(st_only_bs, d)
        tot_d_pt = _nearest_instant(tot_debt_bs, d)

        # Resolve current debt without omitting CommercialPaper/ShortTermBorrowings alongside
        # LongTermDebtCurrent when combined `DebtCurrent` is absent.
        if debt_cur_pt is not None:
            current_debt_val: float | None = debt_cur_pt.value
        elif lt_cur_pt is not None and st_only_pt is not None:
            current_debt_val = lt_cur_pt.value + st_only_pt.value
        elif lt_cur_pt is not None:
            current_debt_val = lt_cur_pt.value
        elif st_only_pt is not None:
            current_debt_val = st_only_pt.value
        else:
            current_debt_val = None

        cash_and_st: float | None = None
        if cst_pt is not None:
            cash_and_st = cst_pt.value
        elif ca_pt is not None and sti_pt is not None:
            cash_and_st = ca_pt.value + sti_pt.value
        elif ca_pt is not None:
            cash_and_st = ca_pt.value
        else:
            pass

        total_debt: float | None = None
        if lt_nc_pt is not None:
            total_debt = lt_nc_pt.value + (
                current_debt_val if current_debt_val is not None else 0.0
            )
        elif lt_tot_pt is not None:
            total_debt = lt_tot_pt.value + (
                st_only_pt.value if st_only_pt is not None and st_only_pt.value > 0 else 0.0
            )
        elif tot_d_pt is not None:
            total_debt = tot_d_pt.value
        elif current_debt_val is not None:
            total_debt = current_debt_val
        else:
            pass

        net_debt: float | None = None
        if total_debt is not None and cash_and_st is not None:
            net_debt = total_debt - cash_and_st
        else:
            pass

        contributing = [
            pt
            for pt in (
                eq_pt,
                cst_pt,
                ca_pt,
                sti_pt,
                ar_pt,
                lt_nc_pt,
                lt_tot_pt,
                debt_cur_pt,
                lt_cur_pt,
                st_only_pt,
                tot_d_pt,
            )
            if pt is not None
        ]
        if not contributing:
            continue
        else:
            pass
        best_pt = max(contributing, key=lambda p: p.filed)
        _track_filing(best_pt.filed, best_pt.form)
        orig_filed = max(p.first_filed for p in contributing)

        balance_rows.append(
            {
                "date": d.isoformat(),
                "filingDate": orig_filed,
                "period": labels.get(d),
                "reportedCurrency": "USD",
                "totalStockholdersEquity": eq_pt.value if eq_pt is not None else None,
                "totalDebt": total_debt,
                "cashAndShortTermInvestments": cash_and_st,
                "cashAndCashEquivalents": ca_pt.value if ca_pt is not None else cash_and_st,
                "netDebt": net_debt,
                "netReceivables": ar_pt.value if ar_pt is not None else None,
            }
        )

    profile_rows: list[dict[str, object]] = []
    if legacy_profile:
        profile_rows = [dict(legacy_profile[0])]
    elif submission is not None:
        sic_desc = submission.get("sic_description")
        entity_name = submission.get("entity_name")
        profile_rows = [
            {
                "companyName": str(entity_name) if entity_name else None,
                "sector": str(sic_desc) if sic_desc else None,
                "industry": str(sic_desc) if sic_desc else None,
                "currency": "USD",
                "isAdr": False,
            }
        ]
    else:
        profile_rows = [{"currency": "USD", "isAdr": False}]

    fundamentals_out: dict[str, list[dict[str, object]]] = {
        "income_quarter": income_rows,
        "cashflow_quarter": cashflow_rows,
        "balance_quarter": balance_rows,
        "profile": profile_rows,
        "estimates": [dict(e) for e in estimates] if estimates else [],
        "price_target": [dict(p) for p in price_target] if price_target else [],
    }

    latest_filed = latest_filing_pair[0] if latest_filing_pair is not None else None
    latest_form = latest_filing_pair[1] if latest_filing_pair is not None else None
    latest_period_end = income_rows[-1]["date"] if income_rows else None
    source_label = (
        f"{latest_form} · filed {latest_filed} · SEC"
        if latest_form is not None and latest_filed is not None
        else "SEC EDGAR"
    )

    limitations: list[str] = []
    recent_dates = {str(r["date"]) for r in income_rows[-4:]}
    recent_derived_eps = [d for d in derived_eps_dates if d in recent_dates]
    if recent_derived_eps:
        limitations.append(
            f"季度 {', '.join(recent_derived_eps)} 的稀释 EPS 由 Q4 净利润÷稀释股本推导（derived）"
        )
    else:
        pass

    return EdgarValuationBundle(
        fundamentals=fundamentals_out,
        latest_form=latest_form,
        latest_filed=latest_filed,
        latest_period_end=str(latest_period_end) if latest_period_end is not None else None,
        derived_eps_dates=tuple(derived_eps_dates),
        facts_source_label=source_label,
        limitations=tuple(limitations),
        share_basis=basis,
    )


def _ttm_metric_at_end(
    rows: Sequence[Mapping[str, object]],
    field: str,
    end_date: str,
) -> float | None:
    eligible = sorted(
        (r for r in rows if isinstance(r.get("date"), str) and str(r["date"])[:10] <= end_date),
        key=lambda r: str(r["date"])[:10],
    )
    if len(eligible) < 4:
        return None
    else:
        pass
    vals: list[float] = []
    for row in eligible[-4:]:
        raw = row.get(field)
        if not isinstance(raw, (int, float)) or isinstance(raw, bool):
            return None
        else:
            pass
        num = float(raw)
        if not math.isfinite(num):
            return None
        else:
            vals.append(num)
    return sum(vals)


def _pct_diff(edgar_val: float | None, legacy_val: float | None) -> float | None:
    if edgar_val is None or legacy_val is None:
        return None
    else:
        pass
    if abs(legacy_val) <= 1e-9:
        return 0.0 if abs(edgar_val) <= 1e-9 else None
    else:
        return round((edgar_val - legacy_val) / abs(legacy_val) * 100.0, 4)


def reconcile_ttm_against_legacy(
    symbol: str,
    edgar_fundamentals: Mapping[str, Sequence[Mapping[str, object]]],
    legacy_fundamentals: Mapping[str, Sequence[Mapping[str, object]]],
    *,
    as_of: str | None = None,
    tolerance_pct: float = 1.0,
) -> TtmReconciliationRow:
    """Compare EDGAR vs legacy FMP TTM revenue and net income on their latest overlapping period."""
    e_inc = list(edgar_fundamentals.get("income_quarter") or ())
    l_inc = list(legacy_fundamentals.get("income_quarter") or ())
    if as_of is not None:
        e_inc = [r for r in e_inc if str(r.get("date") or "")[:10] <= as_of]
        l_inc = [r for r in l_inc if str(r.get("date") or "")[:10] <= as_of]
    else:
        pass

    e_dates = sorted({str(r["date"])[:10] for r in e_inc if isinstance(r.get("date"), str)})
    l_dates = sorted({str(r["date"])[:10] for r in l_inc if isinstance(r.get("date"), str)})
    if len(e_dates) < 4 or len(l_dates) < 4:
        return TtmReconciliationRow(
            symbol=symbol,
            aligned_period_end=None,
            edgar_revenue_ttm=None,
            legacy_revenue_ttm=None,
            revenue_diff_pct=None,
            revenue_within_tolerance=None,
            edgar_net_income_ttm=None,
            legacy_net_income_ttm=None,
            net_income_diff_pct=None,
            net_income_within_tolerance=None,
            passed=False,
            note="EDGAR 或旧 FMP 季度样本不足 4 季，无法完成 TTM 对账",
        )
    else:
        pass

    # Match the latest period end present in both sets (within +-5 calendar days).
    aligned_e: str | None = None
    aligned_l: str | None = None
    for ed in reversed(e_dates):
        e_dt = _parse_iso(ed)
        if e_dt is None:
            continue
        else:
            pass
        for ld in reversed(l_dates):
            l_dt = _parse_iso(ld)
            if l_dt is not None and abs((e_dt - l_dt).days) <= ANCHOR_TOLERANCE_DAYS:
                aligned_e = ed
                aligned_l = ld
                break
            else:
                pass
        if aligned_e is not None:
            break
        else:
            pass

    if aligned_e is None or aligned_l is None:
        return TtmReconciliationRow(
            symbol=symbol,
            aligned_period_end=None,
            edgar_revenue_ttm=None,
            legacy_revenue_ttm=None,
            revenue_diff_pct=None,
            revenue_within_tolerance=None,
            edgar_net_income_ttm=None,
            legacy_net_income_ttm=None,
            net_income_diff_pct=None,
            net_income_within_tolerance=None,
            passed=False,
            note="EDGAR 与旧 FMP 财报截至日无重叠区间",
        )
    else:
        pass

    e_rev = _ttm_metric_at_end(e_inc, "revenue", aligned_e)
    l_rev = _ttm_metric_at_end(l_inc, "revenue", aligned_l)
    e_ni = _ttm_metric_at_end(e_inc, "netIncome", aligned_e)
    l_ni = _ttm_metric_at_end(l_inc, "netIncome", aligned_l)

    rev_diff = _pct_diff(e_rev, l_rev)
    ni_diff = _pct_diff(e_ni, l_ni)
    rev_ok = abs(rev_diff) <= tolerance_pct if rev_diff is not None else None
    ni_ok = abs(ni_diff) <= tolerance_pct if ni_diff is not None else None
    passed = bool(rev_ok is True and ni_ok is True)
    notes: list[str] = []
    if rev_ok is False:
        notes.append(f"TTM 营收偏差 {rev_diff:+.2f}% 超过 ±{tolerance_pct:.1f}%")
    else:
        pass
    if ni_ok is False:
        notes.append(f"TTM 净利润偏差 {ni_diff:+.2f}% 超过 ±{tolerance_pct:.1f}%")
    else:
        pass
    if rev_ok is None or ni_ok is None:
        notes.append("缺少完整 4 季营收或净利润数值")
    else:
        pass

    return TtmReconciliationRow(
        symbol=symbol,
        aligned_period_end=aligned_e,
        edgar_revenue_ttm=e_rev,
        legacy_revenue_ttm=l_rev,
        revenue_diff_pct=rev_diff,
        revenue_within_tolerance=rev_ok,
        edgar_net_income_ttm=e_ni,
        legacy_net_income_ttm=l_ni,
        net_income_diff_pct=ni_diff,
        net_income_within_tolerance=ni_ok,
        passed=passed,
        note="；".join(notes) if notes else None,
    )
